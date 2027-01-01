#!/usr/bin/env python3
"""S3I-A: 旧版 implement-guard.sh を基準の環境で動かし、比較器で同じ時点を作れない結果を固定期待に書く。

- 信号(道具の地点): 旧版が起動する道具(stat・sha256sum・mktemp・realpath・cmp・sed・rm・find・grep)の偽を
  PATH の先頭に置き、n 回目の起動で止める。偽は C で組んだ観測器(起動を数えて記録し、止める回なら止まった印を
  書いて解く印を待ち、本物を exec する。信号の扱いは変えない)。止まった所で TERM・INT・HUP を旧版の bash へ
  送り、偽を終わらせてから結果(終了値・stdout・stderr・`.work-*` の残り・記録と印の有無)を測る。地点は、
  数えるだけの 1 回目の起動で全部を数え上げる(漏れが無い)。
- 同じ手順を地点ごとに 6 回流す(止まったと確かめられなかった回は数えずに流し直す)。旧版どうしで揺れない
  地点は全部のバイトで 1 つの固定期待。揺れる地点は、見た結果と回数を全部書く。決定の表の「旧 bash の
  信号」の規則の 2 通り(罠が道具の直後に動いた結果と、次の組み込みの命令の後に動いた結果。Rust の単体テストが
  作って書き出す)のどれに当たるかを、見た結果ごとに書く。Rust の結果(道具の直後)が旧版で出ていなければ、
  30 回まで増やし、それでも出なければ失敗にする(止まって Issue に書く)。
- 照らし(--check)は、揺れない地点の固定期待の結果と、Rust の結果(規則の「道具の直後」)が今の測定にも出る
  ことを確かめる。固定期待で見ていない結果が新しく出たときは、旧版どうしの競り合いとして記録し、失敗にしない
  (Rust に許す結果は、固定期待で見た規則の結果のまま変えない)。
- 起こせない失敗: C で組んだ LD_PRELOAD の部品で、旧版の bash と道具の特定のパスへの open・mkdir・unlinkat・
  read・getdelim を失敗させて測る。
- 測れない地点は「未測定」と理由を書く(類推の期待で合格にしない)。

S3I-B #475(take): 道具のモックか LD_PRELOAD でしか起こせない take の失敗を旧版で起こし、
  native/ci/implement_guard_take_fixtures/expected_old_take.json に固定する(--write-take・--check-take)。
  Rust の単体テスト take_faults_match_the_measured_old_version が、同じ地点を差し込み点で起こして全バイトで照らす。
  道具の地点の信号(take が起動する道具の回ごと)は、地点の数が多く 60 分を超えるので、件数と時間の見積もりを
  出すだけにする(--estimate-take-signals。「未測定」として記録する)。

S3I-C #476・S3I-C2 #579(config-check・compare の全部): 道具の地点の信号・道具の失敗・root の行の 5 つの形を測り、
  native/ci/implement_guard_compare_fixtures/ に固定する(--write-compare・--check-compare。--rust-test-binary に、Rust の
  単体テストの実行物を渡す)。

使い方(手元の基準の容器。CI では流さない):
  1. 規則の 2 通りを書き出す: Rust の単体テスト
     `S3IA_EXPORT_RULE_OUTCOMES=<rules.json> cargo test --locked -p dev-workflow-cli --example
      implement_guard_contract signals_at_tool_points`
  2. python3 -B native/ci/implement_guard_measure.py --write <出力 JSON> --rules <rules.json>  # 固定期待を作る
  3. python3 -B native/ci/implement_guard_measure.py --check [<固定期待 JSON>]   # 今の旧版で測り直して照らす
     (値を省くと native/ci/implement_guard_fixtures/expected_old.json)
Python 3.10 系・root 以外・基準の容器(bash 5.2.21・coreutils 9.4)で流す。
"""
import argparse
import collections
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat as stat_module
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check_implement_guard as base  # noqa: E402

TOOLS = ('stat', 'sha256sum', 'mktemp', 'realpath', 'cmp', 'sed', 'rm', 'find', 'grep', 'python3')
REPEAT = 6
MAX_REPEAT = 30
RUST_REPEAT = 3

FAKE_C = r'''/* 偽の道具(測る道具の観測器)。自分の置き場所の count で起動を数え、calls に「名前<TAB>引数」を足す。
   block に書いた回なら ready を作り、release ができるまで待つ。そのあと本物(REAL)を同じ引数で exec する。
   信号の扱いと止め(mask)は変えない。旧版が起動する補助(diff-snapshot.sh)の中の起動は、数えずに本物を動かす。 */
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <time.h>
#include <unistd.h>

static long read_number(const char *path) {
    long value = -1;
    FILE *f = fopen(path, "r");
    if (f) { if (fscanf(f, "%ld", &value) != 1) value = -1; fclose(f); }
    return value;
}

/* 親が補助のスクリプトの bash か。 */
static int from_helper(void) {
    static char text[1 << 14];
    char path[64];
    snprintf(path, sizeof path, "/proc/%ld/cmdline", (long)getppid());
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return 0;
    ssize_t n = read(fd, text, sizeof text - 1);
    close(fd);
    for (ssize_t i = 0; i < n; i++) if (text[i] == 0) text[i] = ' ';
    return n > 0 && strstr(text, "/diff-snapshot.sh --git-env ") != NULL;
}

int main(int argc, char **argv) {
    char self[PATH_MAX], path[PATH_MAX + 32];
    if (from_helper()) { execv(REAL, argv); return 127; }
    ssize_t len = readlink("/proc/self/exe", self, sizeof self - 1);
    if (len <= 0) return 126;
    self[len] = 0;
    char *slash = strrchr(self, '/');
    if (!slash) return 126;
    *slash = 0;
    /* パイプラインでは偽が同時に動く。数えて calls に足すまでを排他にする(しないと数が戻る)。 */
    snprintf(path, sizeof path, "%s/lock", self);
    int lock = open(path, O_RDWR | O_CREAT | O_CLOEXEC, 0600);
    if (lock < 0 || flock(lock, LOCK_EX) != 0) return 126;
    snprintf(path, sizeof path, "%s/count", self);
    long n = read_number(path);
    n = n < 0 ? 1 : n + 1;
    FILE *f = fopen(path, "w");
    if (f) { fprintf(f, "%ld\n", n); fclose(f); }
    snprintf(path, sizeof path, "%s/calls", self);
    int fd = open(path, O_WRONLY | O_CREAT | O_APPEND, 0600);
    if (fd >= 0) {
        static char line[1 << 16];
        size_t used = (size_t)snprintf(line, sizeof line, "%s\t", TOOL);
        for (int i = 1; i < argc && used < sizeof line - 2; i++) {
            int w = snprintf(line + used, sizeof line - used - 1, "%s%s", i > 1 ? " " : "", argv[i]);
            if (w < 0) break;
            used += (size_t)w;
            if (used > sizeof line - 2) used = sizeof line - 2;
        }
        line[used++] = '\n';
        if (write(fd, line, used) < 0) {}
        close(fd);
    }
    close(lock);
    snprintf(path, sizeof path, "%s/block", self);
    if (read_number(path) == n) {
        snprintf(path, sizeof path, "%s/ready", self);
        fd = open(path, O_WRONLY | O_CREAT, 0600);
        if (fd >= 0) close(fd);
        snprintf(path, sizeof path, "%s/release", self);
        struct timespec pause = {0, 10 * 1000 * 1000};
        for (int i = 0; i < 12000 && access(path, F_OK) != 0; i++) nanosleep(&pause, NULL);
    }
    /* パスで起動された(旧版が realpath した python3 など)ときは、偽が無ければ渡ったはずの本物のパスを
       argv[0] にする(CPython は argv[0] から自分の置き場所を求める)。名前で起動されたときは、そのまま。 */
    if (strchr(argv[0], '/') != NULL) argv[0] = (char *)REAL;
    execv(REAL, argv);
    return 127;
}
'''

PRELOAD_C = r'''/* 旧版だけに故障を起こす部品。S3IA_FAIL=<操作>:<パスの一部>:<errno>。S3IA_FAIL_COMM があれば、
   その名前のプログラムの中だけで起こす。read は fd の指す先のパスで見分ける。 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

extern char *program_invocation_short_name;

static int match(const char *op, const char *path) {
    const char *spec = getenv("S3IA_FAIL");
    const char *comm = getenv("S3IA_FAIL_COMM");
    if (!spec || !path) return 0;
    if (comm && strcmp(comm, program_invocation_short_name) != 0) return 0;
    size_t oplen = strlen(op);
    if (strncmp(spec, op, oplen) != 0 || spec[oplen] != ':') return 0;
    const char *tail = spec + oplen + 1;
    const char *colon = strrchr(tail, ':');
    if (!colon) return 0;
    size_t n = (size_t)(colon - tail);
    char want[4096];
    if (n >= sizeof(want)) return 0;
    memcpy(want, tail, n);
    want[n] = 0;
    if (n && want[n - 1] == '$') {      /* 終わりの $: パスの最後の名前に含む物だけ(その中の物は数えない) */
        want[n - 1] = 0;
        const char *last = strrchr(path, '/');
        if (!strstr(last ? last + 1 : path, want)) return 0;
    } else if (!strstr(path, want)) return 0;
    errno = atoi(colon + 1);
    return 1;
}

int open(const char *path, int flags, ...) {
    static int (*real)(const char *, int, ...);
    if (!real) real = dlsym(RTLD_NEXT, "open");
    mode_t mode = 0;
    if (flags & O_CREAT) { va_list ap; va_start(ap, flags); mode = va_arg(ap, int); va_end(ap); }
    if (match("open", path)) return -1;
    return real(path, flags, mode);
}

int open64(const char *path, int flags, ...) {
    static int (*real)(const char *, int, ...);
    if (!real) real = dlsym(RTLD_NEXT, "open64");
    mode_t mode = 0;
    if (flags & O_CREAT) { va_list ap; va_start(ap, flags); mode = va_arg(ap, int); va_end(ap); }
    if (match("open", path)) return -1;
    return real(path, flags, mode);
}

int mkdir(const char *path, mode_t mode) {
    static int (*real)(const char *, mode_t);
    if (!real) real = dlsym(RTLD_NEXT, "mkdir");
    if (match("mkdir", path)) return -1;
    return real(path, mode);
}

int unlinkat(int dirfd, const char *path, int flags) {
    static int (*real)(int, const char *, int);
    if (!real) real = dlsym(RTLD_NEXT, "unlinkat");
    if (match((flags & AT_REMOVEDIR) ? "rmdir" : "unlink", path)) return -1;
    return real(dirfd, path, flags);
}

static int fd_matches(int fd) {
    char link[64], target[4096];
    int saved = errno;
    snprintf(link, sizeof link, "/proc/self/fd/%d", fd);
    ssize_t n = readlink(link, target, sizeof target - 1);
    errno = saved;
    if (n <= 0) return 0;
    target[n] = 0;
    return match("read", target);
}

ssize_t read(int fd, void *buf, size_t count) {
    static ssize_t (*real)(int, void *, size_t);
    if (!real) real = dlsym(RTLD_NEXT, "read");
    if (fd_matches(fd)) return -1;
    return real(fd, buf, count);
}

ssize_t __read_chk(int fd, void *buf, size_t count, size_t size) {
    static ssize_t (*real)(int, void *, size_t, size_t);
    if (!real) real = dlsym(RTLD_NEXT, "__read_chk");
    if (fd_matches(fd)) return -1;
    return real(fd, buf, count, size);
}

ssize_t getdelim(char **line, size_t *size, int delim, FILE *stream) {
    static ssize_t (*real)(char **, size_t *, int, FILE *);
    if (!real) real = dlsym(RTLD_NEXT, "getdelim");
    if (fd_matches(fileno(stream))) { stream->_flags |= 0x20; /* _IO_ERR_SEEN */ return -1; }
    return real(line, size, delim, stream);
}
'''

SIGNALS = (('TERM', signal.SIGTERM), ('INT', signal.SIGINT), ('HUP', signal.SIGHUP))
REPEAT = 6

def rust_points(sequence, world):
    """道具の起動の列を、Rust の差し込み点(名前・何回目)へ対応づける。Rust に地点が無い起動は None
    (python3 と同梱 helper の確かめは決定 D5)。"""
    counts = {}
    seen = {}
    out = []
    state = world.state
    for tool, args in sequence:
        seen[tool] = seen.get(tool, 0) + 1
        n = seen[tool]
        point = None
        if tool == 'stat':
            point = {f'-c %a -- /': 'resolve-stat', f'-c %a -- {state}': 'stat-mode-state',
                     f'-c %a -- {state}/taskmd-body': 'stat-mode-body', f'-c %d:%i -- {state}': 'stat-identity',
                     f'-c %s -- {state}/taskmd-body': 'stat-size-before'}.get(args, 'stat-size-after')
        elif tool == 'sha256sum':
            point = 'sha256-manifest' if n == 1 else 'sha256-body' if n == 11 else 'snapshot-digest'
        elif tool == 'mktemp':
            point = 'mktemp'
        elif tool == 'realpath':
            target = args[3:] if args.startswith('-- ') else args
            if target == str(world.repo):
                point = 'realpath-cwd'
            elif target == world.real or target.endswith('/task/t.md'):
                point = 'realpath-selected'
            elif os.path.basename(target) == 'cp':
                point = 'realpath-cp'
        elif tool == 'cmp':
            point = 'cmp-norm' if 'before.norm' in args else 'cmp-same'
        elif tool == 'sed':
            point = 'sed-before' if n == 1 else 'sed-after'
        elif tool == 'rm':
            if args == f'-rf -- {state}':
                point = 'rm-state'
            elif args.startswith(f'-rf -- {state}/.work-'):
                # EXIT の罠の cleanup_tmp の `rm -rf -- "$WORK"`(Rust は Shell::exit の後の地点)。
                point = 'rm-work'
            elif args.startswith('-f -- '):
                point = 'rm-mark'
        elif tool in ('find', 'grep'):
            point = tool
        if point == 'snapshot-digest':
            # Rust はスナップショットの全部を 1 つの地点で数える(旧版の sha256sum の何回目でも同じ地点)。
            out.append((point, 1))
        elif point is not None:
            counts[point] = counts.get(point, 0) + 1
            out.append((point, counts[point]))
        else:
            out.append((None, 0))
    return out


def build_fakes(root):
    """偽の道具を、道具ごとに C で組む(本物のパスを埋め込む)。"""
    out = Path(root) / 'fakebin'
    out.mkdir(parents=True, exist_ok=True)
    source = out / 'fake.c'
    source.write_text(FAKE_C)
    for tool in TOOLS:
        real = shutil.which(tool)
        if not real:
            continue
        done = subprocess.run([base.compiler(), '-O1', f'-DTOOL="{tool}"', f'-DREAL="{os.path.realpath(real)}"',
                               '-o', str(out / tool), str(source)], capture_output=True)
        if done.returncode:
            raise AssertionError('偽の道具を組めない: ' + done.stderr.decode(errors='replace'))
    return out


FAKEBIN = None


def fake_dir(root):
    """1 回の起動の偽の置き場(組んだ偽を写す。数える印と止める印はこの中に置く)。"""
    directory = Path(root) / 'fakes'
    if directory.exists():
        shutil.rmtree(directory)
    directory.mkdir(parents=True)
    for tool in TOOLS:
        built = FAKEBIN / tool
        if built.exists():
            shutil.copy2(built, directory / tool)
    return directory


def scenario_worlds():
    """測る流れ(サブコマンド・配置・argv)。"""
    def diff_same(world):
        return base.argv_for('taskmd-diff', world.values())

    def diff_checks(world):
        Path(world.real).write_bytes(b'# t\n- [x] one\n- [ ] two\nbody\n')
        return base.argv_for('taskmd-diff', world.values())

    def restore(world):
        Path(world.real).write_bytes(b'changed\n')
        return base.argv_for('restore-taskmd', world.values())

    def cleanup(world):
        return ['cleanup', '--state', world.state]

    return (('taskmd-diff same', diff_same), ('taskmd-diff checks-only', diff_checks),
            ('restore-taskmd', restore), ('cleanup', cleanup))


def settled(pid, deadline):
    """bash が子を待って落ち着いた(比較器の信号の件と同じ見分け方。理由は take の wait_settled)。"""
    take = take_module()
    try:
        take.wait_settled(pid, max(0, deadline - time.monotonic()))
    except take.Mismatch:
        return False
    return True


def run_old(world, argv, fakes, extra_env=None, during=None, timeout=60):
    env = [b'PATH=' + os.fsencode(f'{fakes}:{os.environ.get("PATH", "")}') if fakes else
           b'PATH=' + os.fsencode(os.environ.get('PATH', '')),
           b'HOME=' + os.fsencode(world.home), b'XDG_STATE_HOME=' + os.fsencode(world.xdg)]
    for key, value in (extra_env or {}).items():
        env.append(f'{key}={value}'.encode())
    bash = shutil.which('bash')
    result = base.launch(bash, 'bash', [str(base.OLD), *argv], env, cwd=world.repo, during=during, timeout=timeout)
    return base.normalize(result, True)


def outcome(world, result):
    work = []
    if os.path.isdir(world.state):
        work = sorted(n for n in os.listdir(world.state) if n.startswith('.work-'))
    mark = os.path.join(os.path.dirname(world.state), 'owner-fixed')
    def place(data):
        text = data.decode('utf-8', 'surrogateescape').replace(world.state, '<state>')
        return text.replace(os.path.dirname(world.state), '<parent>').replace(str(world.base), '<base>')

    return {
        'rc': result.code,
        'stdout': place(result.stdout),
        'stderr': place(result.stderr),
        'work_left': len(work),
        'state_exists': os.path.isdir(world.state),
        'mark_exists': os.path.lexists(mark),
        'timed_out': result.timed_out,
    }


def shown_args(args, probe_world):
    shown = args.replace(probe_world.state, '<state>').replace(str(probe_world.base), '<base>')
    shown = shown.replace(str(base.ROOT), '<root>').replace(os.path.dirname(str(probe_world.base)), '<work>')
    # 印の device・inode は機械ごとに違い、`.work-` の後ろ 6 文字は実行ごとに違うので伏せる。
    shown = re.sub(r'(guard_(?:dev|ino)\t)[0-9]+', r'\1<n>', shown)
    return re.sub(r'(\.work-)[A-Za-z0-9]{6}', r'\1XXXXXX', shown)


def attempt(root, make_argv, index, number):
    """1 回流す。止まったと確かめて信号を送れた回だけ結果を返す(確かめられなければ None)。"""
    world = base.make_world(Path(root) / 'w')
    fakes = fake_dir(root)
    (fakes / 'block').write_text(str(index))
    argv = make_argv(world)

    def during(process):
        # 混んだ機械でも待てるように、偽が自分で解ける時間(120 秒)と同じだけ待つ。
        deadline = time.monotonic() + 120
        while not (fakes / 'ready').exists():
            if process.poll() is not None or time.monotonic() > deadline:
                return
            time.sleep(0.01)
        # 旧版の bash が道具を exec した(プロセスが偽そのもの)なら、bash の地点ではない。
        try:
            if os.path.dirname(os.readlink(f'/proc/{process.pid}/exe')) == str(fakes):
                (fakes / 'execed').write_text('')
                (fakes / 'release').write_text('')
                return
        except OSError:
            pass
        # 旧版の bash が子を待つ所(パイプの読み取りか waitpid)で止まったことを確かめてから送る。
        if not settled(process.pid, deadline):
            (fakes / 'unsettled').write_text('')
            (fakes / 'release').write_text('')
            return
        os.kill(process.pid, number)
        (fakes / 'sent').write_text('')
        time.sleep(0.3)
        (fakes / 'release').write_text('')

    result = run_old(world, argv, fakes, during=during, timeout=300)
    if (fakes / 'execed').exists():
        return 'execed'
    # 止まったと確かめて信号を送った回だけを数える(期限切れ・確かめられない回は流し直す)。
    if not (fakes / 'sent').exists() or result.timed_out:
        return None
    return outcome(world, result)


def key_of(item):
    return json.dumps(item, sort_keys=True, ensure_ascii=False)


def observe(root, make_argv, index, number, want=None):
    """6 回(want が出なければ 30 回まで)流し、見た結果ごとの回数を返す。"""
    counts = collections.Counter()
    items = {}
    runs = retries = 0
    execed = 0
    while runs < REPEAT or (want is not None and key_of(want) not in counts and runs < MAX_REPEAT):
        got = attempt(root, make_argv, index, number)
        if got == 'execed':
            # 旧版の bash が偽を exec した(bash の地点ではない)。続くなら地点の数え方の誤り。
            execed += 1
            if execed >= 3:
                raise AssertionError(f'{index} 番目の起動は、旧版の bash が exec した道具で、bash の地点ではない')
            got = None
        if got is None:
            retries += 1
            if retries > 3 * MAX_REPEAT:
                raise AssertionError(f'{index} 番目の起動で、止まったと確かめられない回が多すぎる')
            continue
        runs += 1
        counts[key_of(got)] += 1
        items[key_of(got)] = got
    return counts, items, runs, retries


def label_of(item, rule):
    if rule is None:
        return None
    if item == rule['tool']:
        return 'tool'
    if rule.get('next_builtin') is not None and item == rule['next_builtin']:
        return 'next-builtin'
    return 'outside-rule'


def measure_signals(root, rules):
    """rules: {「流れ<TAB>何回目の起動<TAB>信号」: {'tool': …, 'next_builtin': …}}(Rust の地点の分)。"""
    records = []
    problems = []
    for label, make_argv in scenario_worlds():
        probe_world = base.make_world(Path(root) / 'probe')
        fakes = fake_dir(root)
        run_old(probe_world, make_argv(probe_world), fakes)
        calls = (fakes / 'calls').read_text().splitlines() if (fakes / 'calls').exists() else []
        sequence = [tuple((line.split('\t', 1) + [''])[:2]) for line in calls]
        mapped = rust_points(sequence, probe_world)
        for index, (tool, args) in enumerate(sequence, start=1):
            point, occurrence = mapped[index - 1]
            if tool == 'python3' and ' restore --source ' in f' {args}':
                # 旧版の最後の exec(旧 helper)。この後のプロセスは旧 helper の Python で、bash の地点ではない
                # (UNMEASURED に理由を書く。旧 helper の中の信号は R4R の比較のとおり)。
                continue
            for name, number in SIGNALS:
                key = f'{label}\t{index}\t{name}'
                rule = None
                if point is not None:
                    if key not in rules:
                        raise AssertionError(f'規則の 2 通りが無い(Rust の単体テストで書き出し直す): {key}')
                    rule = rules[key]
                counts, items, runs, retries = observe(root, make_argv, index, number,
                                                       rule['tool'] if rule else None)
                outcomes = []
                for item_key in sorted(counts):
                    item = dict(items[item_key])
                    item['count'] = counts[item_key]
                    item['rule'] = label_of(items[item_key], rule)
                    outcomes.append(item)
                record = {'scenario': label, 'call': index, 'tool': tool, 'args': shown_args(args, probe_world),
                          'signal': name, 'rust_point': point, 'occurrence': occurrence, 'runs': runs,
                          'retries': retries, 'stable': len(outcomes) == 1, 'outcomes': outcomes}
                if rule is not None:
                    record['rule'] = rule
                    if key_of(rule['tool']) not in counts:
                        problems.append(f'{key}: Rust の結果(罠が道具の直後)が、旧版の {runs} 回の測定で出ない')
                records.append(record)
            print(f'S3I-A 測定: {label} の {index}/{len(sequence)} 番目の起動', flush=True)
    return records, problems


def build_preload(root):
    source = Path(root) / 'preload.c'
    source.write_text(PRELOAD_C)
    library = Path(root) / 'preload.so'
    done = subprocess.run([base.compiler(), '-shared', '-fPIC', '-O1', '-o', str(library), str(source), '-ldl'],
                          capture_output=True)
    if done.returncode:
        raise AssertionError('LD_PRELOAD の部品を組めない: ' + done.stderr.decode(errors='replace'))
    return library


FAULTS = (
    # (名前, 流れ, S3IA_FAIL, Rust の差し込み点, errno, 起こすプログラム〈S3IA_FAIL_COMM。None は全部〉)
    ('mktemp の mkdir が EACCES', 'taskmd-diff same', 'mkdir:.work-', 'mktemp', 13, None),
    ('mktemp の mkdir が ENOSPC', 'taskmd-diff same', 'mkdir:.work-', 'mktemp', 28, None),
    ('rm の unlink が EIO', 'cleanup', 'unlink:manifest.tsv', 'rm-unlink', 5, None),
    ('rm の rmdir が EBUSY', 'cleanup', 'rmdir:snapshot', 'rm-rmdir', 16, None),
    ('印の rm が EIO', 'cleanup', 'unlink:owner-fixed', 'rm-mark', 5, None),
    ('load_meta の 4-meta.txt の read が EIO', 'taskmd-diff same', 'read:/snapshot/4-meta.txt', 'read', 5, 'bash'),
    ('load_meta の taskmd.txt の read が EIO', 'taskmd-diff same', 'read:/snapshot/taskmd.txt', 'read', 5, 'bash'),
    ('T 行の read が EIO(taskmd-diff)', 'taskmd-diff same', 'read:/manifest.tsv', 'read', 5, 'bash'),
    ('T 行の read が EIO(restore-taskmd)', 'restore-taskmd', 'read:/manifest.tsv', 'read', 5, 'bash'),
    ('sed の読み取りが EIO(退避した本文)', 'taskmd-diff checks-only', 'read:/taskmd-body', 'read-sed', 5, 'sed'),
    ('sed の読み取りが EIO(タスク本文)', 'taskmd-diff checks-only', 'read:/task/t.md', 'read-sed', 5, 'sed'),
    ('cmp の読み取りが EIO(退避した本文)', 'taskmd-diff same', 'read:/taskmd-body', 'read-cmp', 5, 'cmp'),
    ('cmp の読み取りが EIO(タスク本文)', 'taskmd-diff same', 'read:/task/t.md', 'read-cmp', 5, 'cmp'),
)
# 測らない地点(類推の期待で合格にしない)。
UNMEASURED = (
    ('exec </dev/null の失敗', 'ここでは測らない。比較器の「/dev/null を開けない起動」(利用者の名前空間で /dev/null を'
     '開けないファイルに差し替える)で、旧版と Rust を直接比べる。名前空間を作れない機械では、比較器が未実施と記録する'),
    ('checks-only の cmp(before.norm と after.norm)の読み取りの EIO', 'Rust に同じ地点が無い。Rust は 00:35 の決定で'
     '正規化した中間のファイルを作らず、値で比べるので、そのファイルの読み取りが無い'),
    ('restore-taskmd の旧 helper の exec(python3 -I -B restore-taskmd.py restore …)', '旧版の bash は exec で旧 helper に'
     '置き換わるので、bash の罠の地点ではない。exec の後の信号は旧 helper の Python が受け、R4R の比較のとおり'),
)


def measure_faults(root):
    library = build_preload(root)
    scenarios = dict(scenario_worlds())
    records = []
    for name, label, fail, point, errno_value, comm in FAULTS:
        world = base.make_world(Path(root) / 'w')
        argv = scenarios[label](world)
        extra = {'LD_PRELOAD': str(library), 'S3IA_FAIL': f'{fail}:{errno_value}'}
        if comm:
            extra['S3IA_FAIL_COMM'] = comm
        result = run_old(world, argv, None, extra_env=extra)
        record = {'fault': name, 'scenario': label, 'point': point, 'errno': errno_value, 'spec': fail,
                  'comm': comm}
        record.update(outcome(world, result))
        records.append(record)
    return records


# ---- S3I-B #475: take の故障(道具のモックか LD_PRELOAD でしか起こせない場面) ----

TAKE_EXPECTED = HERE / 'implement_guard_take_fixtures' / 'expected_old_take.json'
TAKE_FAULTS = (
    # (名前, 配置, 旧版の起こし方, Rust の差し込み点, errno, 差し込み点の副作用)
    ('link が失敗する', 'clean', ('fake', 'link'), 'fail:link', 5, ''),
    ('書いた印の stat が失敗する', 'clean', ('fake', 'stat-mark'), 'fail:stat:mark-verify', 5, ''),
    ('od が失敗する(TOP の 16 進)', 'clean', ('fake', 'od-first'), 'fail:od:hex_top', 5, ''),
    ('印の一時ファイルの chmod が失敗する', 'clean', ('fake', 'chmod-mark'), 'fail:chmod-mark', 5, ''),
    ('印の一時ファイルを消せない', 'clean', ('fake', 'rm-mark-temp'), 'fail:rm-mark-temp', 5, ''),
    ('印の名前にフォルダ', 'clean', ('fixedtmp', 'dir'), 'fail:stat:owner-guard', 0, 'dir'),
    ('印の名前にリンク', 'clean', ('fixedtmp', 'link'), 'fail:stat:owner-guard', 0, 'link'),
    ('罠の中の rm の rmdir が EACCES(.work)', 'unmerged', ('preload', 'rmdir:.work$', 'rm'), 'fail:rm-rmdir:.work', 13, ''),
    ('リダイレクトが開けない(stage.z)', 'clean', ('preload', 'open:/.work/stage.z', 'bash'), 'fail:open:ls-files-stage',
     13, ''),
    # 4-meta.txt の config-digest の (読めない): config_file_digest(2020 行)の sha256sum だけを失敗させる。旧版の
    # sha256sum は標準入力から読むので、bash -x で 2020 行から呼ばれた回を数えて、その回の偽だけが失敗する。
    ('config の sha256 が失敗する(config-digest)', 'clean', ('nth', 'sha256sum@2020'), 'fail:sha256:config-digest', 5, ''),
    # ダイジェストの失敗(設計の「罠と失敗の場所」): man_sha は :386 → :2727、snap_sha は(読めないファイルなら :386 →)
    # :682 → :2728 の ERR の文。sha256sum の失敗は偽の sha256sum、通常でない物は、終わりの rm -rf "$WORK" の偽が
    # snapshot に FIFO を置く(Rust は rm-work-end の地点の差し込みで同じ物を置く)。
    ('manifest の sha256 が失敗する', 'clean', ('nth', 'sha256sum@2726'), 'fail:sha256:manifest', 5, ''),
    ('snapshot のファイルの sha256 が失敗する', 'clean', ('fake', 'sha-snapshot'), 'fail:sha256:snapshot', 5, ''),
    ('snapshot に通常でない物がある', 'clean', ('fake', 'rm-fifo'), 'rm-work-end', 0, 'fifo'),
    # candidate_row(:1571)の追記の失敗: 旧版は bash の文を出して `return 0` で続ける。記録の n 回目の書き込みの
    # open だけを ENOSPC にする(n は bash -x で、最初の :1571 の追記までの記録の書き込みを数えて決める)。
    ('設定の記録の追記が ENOSPC(candidate_row)', 'clean', ('nthopen', 'config-origins.txt@1571'),
     'fail:open:config-record', 28, ''),
    # 読み取りの一覧を開けない: config-keys.z(:1823 の `done 3<`。ループの失敗は `||` の中なので無視して進む)と
    # untracked.raw.z(:2248 の `done 3<`。続く sort の < も開けず「一覧を並べ替えられない」)。読む open だけを失敗。
    ('config-keys.z を読めない', 'include と includeIf', ('readfail', 'config-keys.z'), 'fail:open:config-keys#0', 13, ''),
    ('untracked.raw.z を読めない', 'clean', ('readfail', 'untracked.raw.z'), 'fail:open:untracked-raw#0', 13, ''),
    # fork の失敗: bash は `fork: <文>` を出して 254 で終わる(EXIT の罠は動く)。EAGAIN は 1・2・4・8 秒待って 4 回
    # 試し直す。親の bash が決めたパスを書き込みで開いた直後の fork だけを、決めた回数だけ失敗させる。
    ('上限つきの読み取りの書き手の fork が ENOMEM', 'clean', ('fork', 'config-keys.z@1'), 'fail:fork:bounded-writer', 12, ''),
    ('上限つきの読み取りの書き手の fork が EAGAIN のまま', 'clean', ('fork', 'config-keys.z@5'), 'fail:fork:bounded-writer#0',
     11, ''),
    ('上限つきの読み取りの書き手の fork が 1 回だけ EAGAIN', 'clean', ('fork', 'config-keys.z@1'), 'fail:fork:bounded-writer',
     11, ''),
    ('前景の git(ls-files -o)の fork が ENOMEM', 'clean', ('fork', '6-contexts.txt@1'), 'fail:fork:ls-files-other', 12, ''),
)
FORK_C = r'''/* 測定だけの部品: 親の bash が S3IB_FORK_AFTER を含むパスを書き込みで開いた後の fork を、S3IB_FORK_TIMES 回だけ
   S3IB_FORK_ERRNO で失敗させる。最初に失敗させるとき、直前に作った子の pid を S3IB_FORK_LAST に書く。 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
static int left = -1;
static long last;
static void arm(const char *path, int flags) {
    const char *want = getenv("S3IB_FORK_AFTER"), *times = getenv("S3IB_FORK_TIMES");
    if (left == -1 && want && times && path && strstr(path, want) && (flags & O_WRONLY)) left = atoi(times);
}
#define WRAP(name) \
int name(const char *path, int flags, ...) { \
    static int (*real)(const char *, int, ...); \
    if (!real) real = dlsym(RTLD_NEXT, #name); \
    mode_t mode = 0; \
    if (flags & O_CREAT) { va_list ap; va_start(ap, flags); mode = va_arg(ap, int); va_end(ap); } \
    arm(path, flags); \
    return real(path, flags, mode); \
}
WRAP(open)
WRAP(open64)
pid_t fork(void) {
    static pid_t (*real)(void);
    if (!real) real = dlsym(RTLD_NEXT, "fork");
    if (left > 0) {
        FILE *f = fopen(getenv("S3IB_FORK_LAST"), "w");
        if (f) { fprintf(f, "%ld", last); fclose(f); }
        left--;
        errno = atoi(getenv("S3IB_FORK_ERRNO"));
        return -1;
    }
    pid_t pid = real();
    if (pid > 0) last = pid;
    return pid;
}
'''
NO_RECORD = re.compile(rb'No record of process (\d+)')
NTH_OPEN_C = r'''/* 測定だけの部品: S3IB_NTH_PATH を含むパスを書き込みで開く n 回目(S3IB_NTH)だけを S3IB_NTH_ERRNO で
   失敗させる。数は S3IB_NTH_FILE に置く(親と子で共有)。 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static int hit(const char *path, int flags) {
    const char *want = getenv("S3IB_NTH_PATH"), *file = getenv("S3IB_NTH_FILE"), *nth = getenv("S3IB_NTH");
    const char *mode = getenv("S3IB_NTH_MODE");
    int reading = mode && strcmp(mode, "read") == 0;
    if (!want || !file || !nth || !path || !strstr(path, want)) return 0;
    const char *comm = getenv("S3IB_NTH_COMM");
    if (comm) {
        char name[64] = {0};
        FILE *c = fopen("/proc/self/comm", "r");
        if (!c) return 0;
        if (!fgets(name, sizeof name, c)) name[0] = 0;
        fclose(c);
        name[strcspn(name, "\n")] = 0;
        if (strcmp(name, comm) != 0) return 0;
    }
    if (reading ? (flags & (O_WRONLY | O_RDWR)) != 0 : (flags & (O_WRONLY | O_RDWR)) == 0) return 0;
    if (atol(nth) == 0) return 1;
    long n = 0;
    FILE *f = fopen(file, "r");
    if (f) { if (fscanf(f, "%ld", &n) != 1) n = 0; fclose(f); }
    n += 1;
    f = fopen(file, "w");
    if (f) { fprintf(f, "%ld\n", n); fclose(f); }
    return n == atol(nth);
}
#define WRAP(name, ...) \
int name(const char *path, int flags, ...) { \
    static int (*real)(const char *, int, ...); \
    if (!real) real = dlsym(RTLD_NEXT, #name); \
    mode_t mode = 0; \
    if (flags & O_CREAT) { va_list ap; va_start(ap, flags); mode = va_arg(ap, int); va_end(ap); } \
    if (hit(path, flags)) { errno = atoi(getenv("S3IB_NTH_ERRNO")); return -1; } \
    return real(path, flags, mode); \
}
WRAP(open)
WRAP(open64)
int openat(int dir, const char *path, int flags, ...) {
    static int (*real)(int, const char *, int, ...);
    if (!real) real = dlsym(RTLD_NEXT, "openat");
    mode_t mode = 0;
    if (flags & O_CREAT) { va_list ap; va_start(ap, flags); mode = va_arg(ap, int); va_end(ap); }
    if (hit(path, flags)) { errno = atoi(getenv("S3IB_NTH_ERRNO")); return -1; }
    return real(dir, path, flags, mode);
}
'''
RECORD_WRITE_LINES = (1941, 1945, 1949, 1954, 1101, 1571)
TAKE_UNMEASURED = (
    ('道具の地点の信号の 2 回目からの回', '2026-11-27 の決定で、旧版の行ごとに最初の 1 回だけを測る'
     '(--write-take-signals。expected_old_take_signals.json)。git と退避の cp の地点の信号は、比較器の群「信号」で'
     '旧版と Rust を直接比べる'),
    ('起こせない読み取りの失敗(EIO)', 'take の旧版の bash が読むのは、記録の中の一時ファイル(stage.z・untracked.z・'
     'config-keys.z など)と設定の本文で、LD_PRELOAD で EIO にすると git や cp の側も同じファイルを読むため、'
     '失敗の地点が 1 つに決まらない'),
)
FAKE_TOOLS = {
    'link': '#!/bin/sh\nexit 1\n',
    'stat-mark': '#!/bin/sh\nfor a; do case "$a" in */.work/*) ;; */owner-*)\n'
                 '  if [ ! -e "{dir}/stat-done" ]; then : > "{dir}/stat-done"; exit 1; fi ;; esac; done\nexec "{real}" "$@"\n',
    'od-first': '#!/bin/sh\nif [ ! -e "{dir}/od-done" ]; then : > "{dir}/od-done"; exit 1; fi\nexec "{real}" "$@"\n',
    'chmod-mark': '#!/bin/sh\nfor a; do case "$a" in */.work/owner-mark) exit 1 ;; esac; done\nexec "{real}" "$@"\n',
    'rm-mark-temp': '#!/bin/sh\nfor a; do case "$a" in */.work/owner-mark) exit 1 ;; esac; done\nexec "{real}" "$@"\n',
    # sha256_file(`sha256sum <"$1"`)の標準入力が snapshot のファイルのときだけ失敗する(sha256_stdin のパイプは通す)
    'sha-snapshot': '#!/bin/sh\ncase "$(readlink /proc/self/fd/0)" in */snapshot/*) exit 1 ;; esac\nexec "{real}" "$@"\n',
    'rm-fifo': '#!/bin/sh\nfor a; do last="$a"; done\ncase "$1 $last" in "-rf "*/.work)\n'
               '  mkfifo "${last%/.work}/snapshot/zz-fifo" ;; esac\nexec "{real}" "$@"\n',
    'fixedtmp': '#!/bin/sh\nfor a; do last="$a"; done\ncase "$last" in */guard-XXXXXX)\n'
                '  d="${last%XXXXXX}fixedA"; mkdir -m 700 "$d" || exit 1; printf "%s\\n" "$d"; exit 0 ;; esac\n'
                'exec "{real}" "$@"\n',
}
FAKE_REAL = {'link': 'link', 'stat-mark': 'stat', 'od-first': 'od', 'chmod-mark': 'chmod', 'rm-mark-temp': 'rm', 'rm-fifo': 'rm', 'sha-snapshot': 'sha256sum',
             'fixedtmp': 'mktemp'}


def take_module():
    import check_implement_guard_take as take  # noqa: PLC0415 - 測るときだけ読む
    return take


def normalize_take_text(data, bases):
    """旧版と Rust の take の出力を照らす形にする(配置のパス・記録と印の名前・sha256 の値)。"""
    text = data.decode('utf-8', 'surrogateescape')
    for value in sorted({str(b) for b in bases} | {os.path.realpath(str(b)) for b in bases}, key=len, reverse=True):
        text = text.replace(value, '<base>')
    text = re.sub(r'guard-[A-Za-z0-9]{6}', 'guard-<id>', text)
    text = re.sub(r'owner-[A-Za-z0-9]{6}', 'owner-<id>', text)
    return re.sub(r'(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])', '<sha>', text)


def take_outcome(world, code, out, err, meta=False):
    place = Path(world.xdg) / 'dev-workflow'
    names = sorted(os.listdir(place)) if place.is_dir() else []
    record = {'rc': code, 'stdout': normalize_take_text(out, [world.base]),
              'stderr': normalize_take_text(err, [world.base]),
              'states': sum(1 for n in names if n.startswith('guard-')),
              'marks': sum(1 for n in names if n.startswith('owner-'))}
    if meta:
        state = [line.split('=', 1)[1] for line in out.decode('utf-8', 'surrogateescape').splitlines()
                 if line.startswith('STATE_DIR=')]
        record['meta'] = normalize_record((Path(state[0]) / 'snapshot/4-meta.txt').read_bytes(), world.base) if state else ''
    return record


def nth_call(world, env, tool, line):
    """bash -x で、旧版の tool が line 行の関数呼び出しの中で何回目に起動されたかを数える。"""
    trace = Path(world.base) / 'nth.trace'
    old_take(world, env, xtrace=trace)
    count = 0
    caller = None
    for text in trace.read_text(errors='replace').splitlines():
        m = re.match(r'^\++(\d+): (\S+)', text)
        if not m:
            continue
        if int(m.group(1)) == line:
            caller = line
        if os.path.basename(m.group(2)) == tool:
            count += 1
            if caller == line:
                return count
    raise AssertionError(f'{line} 行から {tool} が起動されない')


def measure_take_faults(root):
    take = take_module()
    library = build_preload(root)
    layouts = {'clean': take.layout_clean, 'unmerged': take.layout_unmerged, 'include と includeIf': take.layout_include}
    records = []
    for name, layout, how, point, errno_value, side in TAKE_FAULTS:
        kind, spec = how[:2]
        case_root = Path(root) / 'take-fault'
        if case_root.exists():
            base.make_writable(case_root)
            shutil.rmtree(case_root)
        case_root.mkdir()
        world = layouts[layout](case_root / 'w')
        fakes = case_root / 'fakes'
        fakes.mkdir()
        env = {'HOME': str(world.home), 'XDG_STATE_HOME': str(world.xdg), 'LANG': 'C.UTF-8',
               'PATH': os.environ.get('PATH', '/usr/bin:/bin')}
        tool = spec if kind == 'fake' else 'fixedtmp' if kind == 'fixedtmp' else None
        if tool:
            real = shutil.which(FAKE_REAL[tool])
            target = fakes / FAKE_REAL[tool]
            target.write_text(FAKE_TOOLS[tool].replace('{dir}', str(fakes)).replace('{real}', real or '/nonexistent'))
            target.chmod(0o755)
            env['PATH'] = f'{fakes}:{env["PATH"]}'
        if kind == 'fixedtmp':
            place = Path(world.xdg) / 'dev-workflow'
            place.mkdir(mode=0o700)
            entry = place / 'owner-fixedA'
            if spec == 'dir':
                entry.mkdir()
            else:
                entry.symlink_to('none')
        if kind == 'nth':
            # 4-meta.txt も照らすので、git の版で変わる hooks の見本は消す(Rust の単体テストも消す)
            drop_hooks(world)
            tool_name, line = spec.split('@')
            probe = take_module().layout_clean(fresh(case_root / 'probe') / 'w')
            drop_hooks(probe)
            n = nth_call(probe, dict(env, HOME=str(probe.home), XDG_STATE_HOME=str(probe.xdg)), tool_name, int(line))
            real = shutil.which(tool_name)
            target = fakes / tool_name
            target.write_text(f'#!/bin/sh\nn=$(cat "{fakes}/n" 2>/dev/null || echo 0); n=$((n + 1)); echo "$n" > "{fakes}/n"\n'
                              f'[ "$n" -eq {n} ] && exit 1\nexec "{real}" "$@"\n')
            target.chmod(0o755)
            env['PATH'] = f'{fakes}:{env["PATH"]}'
        if kind == 'readfail':
            source = case_root / 'nth.c'
            source.write_text(NTH_OPEN_C)
            library = case_root / 'nth.so'
            subprocess.run([base.compiler(), '-shared', '-fPIC', '-O1', '-o', str(library), str(source), '-ldl'], check=True)
            env.update({'LD_PRELOAD': str(library), 'S3IB_NTH_PATH': spec, 'S3IB_NTH': '0', 'S3IB_NTH_MODE': 'read',
                        'S3IB_NTH_FILE': str(case_root / 'nth.count'), 'S3IB_NTH_ERRNO': str(errno_value)})
        if kind == 'nthopen':
            name, line = spec.split('@')
            probe = take_module().layout_clean(fresh(case_root / 'probe') / 'w')
            trace = case_root / 'probe' / 'trace'
            old_take(probe, dict(env, HOME=str(probe.home), XDG_STATE_HOME=str(probe.xdg)), xtrace=trace)
            nth = 0
            for text in trace.read_text(errors='replace').splitlines():
                m = re.match(r'^\++(\d+): ', text)
                if m and int(m.group(1)) in RECORD_WRITE_LINES:
                    nth += 1
                    if int(m.group(1)) == int(line):
                        break
            source = case_root / 'nth.c'
            source.write_text(NTH_OPEN_C)
            library = case_root / 'nth.so'
            subprocess.run([base.compiler(), '-shared', '-fPIC', '-O1', '-o', str(library), str(source), '-ldl'], check=True)
            env.update({'LD_PRELOAD': str(library), 'S3IB_NTH_PATH': name, 'S3IB_NTH': str(nth),
                        'S3IB_NTH_FILE': str(case_root / 'nth.count'), 'S3IB_NTH_ERRNO': str(errno_value)})
            point = f'{point}#{nth}'
        if kind == 'fork':
            path, times = spec.split('@')
            source = case_root / 'fork.c'
            source.write_text(FORK_C)
            fork_library = case_root / 'fork.so'
            subprocess.run([base.compiler(), '-shared', '-fPIC', '-O1', '-o', str(fork_library), str(source), '-ldl'],
                           check=True)
            env.update({'LD_PRELOAD': str(fork_library), 'S3IB_FORK_AFTER': path, 'S3IB_FORK_TIMES': times,
                        'S3IB_FORK_ERRNO': str(errno_value), 'S3IB_FORK_LAST': str(case_root / 'fork.last')})
        if kind == 'preload':
            env.update({'LD_PRELOAD': str(library), 'S3IA_FAIL': f'{spec}:{errno_value}', 'S3IA_FAIL_COMM': how[2]})
        done = subprocess.run([shutil.which('bash'), str(base.OLD), 'take', '--cwd', str(world.cwd), '--task-md', world.task],
                              env=env, cwd=str(world.cwd), capture_output=True, stdin=subprocess.DEVNULL, timeout=300)
        record = {'fault': name, 'layout': layout, 'old': f'{kind}:{spec}', 'point': point, 'errno': errno_value,
                  'side': side}
        # bash の文の先頭の呼出名は、Rust と同じ固定名にする(S3I-A の normalize と同じ)
        err = done.stderr.replace(str(base.OLD).encode() + b': line ', b'implement-guard.sh: line ')
        if kind == 'fork':
            # 実行ごとに変わる pid は、直前に作った子の pid と同じことを確かめてから伏せる(06:58 の決定)
            err = err.replace(str(base.OLD).encode() + b': fork: ', b'implement-guard.sh: fork: ')
            want = (case_root / 'fork.last').read_bytes()
            if any(pid != want for pid in NO_RECORD.findall(err)):
                raise AssertionError(f'{name}: 文の pid が直前の子 {want!r} と違う: {err!r}')
            err = NO_RECORD.sub(b'No record of process <pid>', err)
        record.update(take_outcome(world, done.returncode, done.stdout, err, meta=kind == 'nth'))
        records.append(record)
        base.make_writable(case_root)
        shutil.rmtree(case_root)
    return {'schema': 1, 'base_versions': {'bash': '5.2.21', 'git': '2.43.0', 'coreutils': '9.4'},
            'faults': records, 'unmeasured': [{'point': p, 'reason': r} for p, r in TAKE_UNMEASURED]}


# 記録の書き手(Task 2.4b・2.5 の完了の目安): 固定の配置で旧版の take が書いた記録のファイルを、配置のパス・
# 番号(dev:ino)・sha256 の値と、配置より上のフォルダの node の行を置き換えた形で固定する。git の版で変わる
# hooks の見本は消してから流す(.git/hooks と下のリポジトリの hooks)。
TAKE_RECORD_LAYOUTS = ('清潔', 'HEAD 無し', 'include と includeIf', 'リンクを通る include', '下のリポジトリと .gitmodules',
                       'リンクと下のリポジトリと FIFO の未追跡', '読めない未追跡と mode 444', 'detached と hooks がファイル')
# manifest の行の種類(T・f・l・u・o)と、4-meta.txt の特殊な値((HEAD 無し)・(detached)・hooks の (無し) と
# (ディレクトリでない)・config.worktree の (無し))を含む。(読めない)・(計算できない) は、git が設定を読めなくなるか
# 書き込みの失敗でしか起こせないので、配置に入れない。
TAKE_RECORD_FILES = ('snapshot/4-meta.txt', 'snapshot/config-origins.txt', 'snapshot/config-contexts.txt', 'manifest.tsv')


def normalize_record(data, world_base):
    text = data.decode('utf-8', 'surrogateescape')
    bases = {str(world_base), os.path.realpath(str(world_base))}
    out = []
    for line in text.split('\n'):
        if line.startswith('node\t'):
            parts = line.split('\t')
            if not any(parts[-1] == b or parts[-1].startswith(b + '/') for b in bases):
                continue    # 配置より上のフォルダ(置き場の深さで数が変わる)
            parts[2] = '<id>'
            line = '\t'.join(parts)
        out.append(line)
    text = normalize_take_text('\n'.join(out).encode('utf-8', 'surrogateescape'), [world_base])
    # commit の番号は .gitmodules の url(配置のパス)で変わる
    return re.sub(r'(?<![0-9a-f])[0-9a-f]{40}(?![0-9a-f])', '<oid>', text)


def drop_hooks(world):
    for hooks in [Path(world.repo) / '.git/hooks', *sorted((Path(world.repo) / '.git/modules').glob('*/hooks'))]:
        if hooks.is_dir():
            shutil.rmtree(hooks)


def measure_take_records(root):
    take = take_module()
    records = []
    for label in TAKE_RECORD_LAYOUTS:
        case_root = Path(root) / 'take-record'
        if case_root.exists():
            base.make_writable(case_root)
            shutil.rmtree(case_root)
        case_root.mkdir()
        if label == 'detached と hooks がファイル':
            world = take.layout_clean(case_root / 'w')
            subprocess.run(['git', 'checkout', '-q', '--detach'], cwd=str(world.repo), check=True, capture_output=True)
            shutil.rmtree(world.repo / '.git/hooks')
            (world.repo / '.git/hooks').write_bytes(b'x\n')
        else:
            world = take.RECORD_LAYOUTS[label](case_root / 'w')
            drop_hooks(world)
        # /etc/gitconfig の有無は機械で違うので、system の設定は読ませない(Rust の単体テストも同じ環境)。
        env = {'HOME': str(world.home), 'XDG_STATE_HOME': str(world.xdg), 'LANG': 'C.UTF-8', 'GIT_CONFIG_NOSYSTEM': '1',
               'PATH': os.environ.get('PATH', '/usr/bin:/bin')}
        done = subprocess.run([shutil.which('bash'), str(base.OLD), 'take', '--cwd', str(world.cwd), '--task-md', world.task],
                              env=env, cwd=str(world.cwd), capture_output=True, stdin=subprocess.DEVNULL, timeout=300)
        if done.returncode != 0:
            raise AssertionError(f'{label}: 旧版の take が終了値 {done.returncode}: {done.stderr[-300:]!r}')
        state = [line.split('=', 1)[1] for line in done.stdout.decode().splitlines() if line.startswith('STATE_DIR=')][0]
        files = {name: normalize_record((Path(state) / name).read_bytes(), world.base) for name in TAKE_RECORD_FILES}
        records.append({'layout': label, 'files': files})
        base.make_writable(case_root)
        shutil.rmtree(case_root)
    return records


# ---- S3I-B #475: take の道具の地点の信号(2026-11-27 の決定: 旧版の行ごとに最初の 1 回) ----
#
# 代表の 2 配置(include も下のリポジトリも無い・include と下のリポジトリ)で、旧版が起動する道具(git と退避の
# cp -a を除く。selector の cp -L は含む)の回を、旧版の行ごとに最初の 1 回だけ止め、TERM・INT・HUP を送って
# 結果を 6 回測る。Rust の結果(差し込み点の名前と何回目で同じ地点を起こす)が出なければ 30 回まで増やす。
# 旧版の起動の行は bash -x の LINENO、Rust の地点は take_child の log から、道具の種類の並びで対応づける。
# hooks の見本は git の版で数が変わるので、決まった 2 つに差し替え、system の設定は読ませない。

TAKE_SIGNAL_TOOLS = ('stat', 'mkdir', 'chmod', 'sha256sum', 'od', 'tr', 'link', 'rm', 'cp', 'cat', 'dd',
                     'mktemp', 'realpath', 'sort', 'find', 'cmp')
TAKE_POINT_CLASS = {'link': ('link',), 'stat': ('stat', 'resolve-stat'), 'sha256sum': ('sha256', 'snapshot-digest'),
                    'od': ('od:',), 'tr': ('od:',), 'find': ('find', 'sort'), 'sort': ('find', 'sort'),
                    'dd': ('dd-',), 'rm': ('rm-',), 'realpath': ('realpath',), 'mkdir': ('mkdir',),
                    'chmod': ('chmod',), 'mktemp': ('mktemp',), 'cmp': ('cmp',),
                    'cat': ('cat',), 'cp': ('cp-L',)}
TAKE_SIGNAL_EXPECTED = HERE / 'implement_guard_take_fixtures' / 'expected_old_take_signals.json'


def fixed_hooks(world):
    for hooks in [Path(world.repo) / '.git/hooks', *sorted((Path(world.repo) / '.git/modules').glob('*/hooks'))]:
        if hooks.is_dir():
            shutil.rmtree(hooks)
            hooks.mkdir()
            (hooks / 'pre-commit').write_bytes(b'#!/bin/sh\nexit 0\n')
            (hooks / 'pre-commit').chmod(0o755)
            (hooks / 'post-update.sample').write_bytes(b'#!/bin/sh\n')
            (hooks / 'post-update.sample').chmod(0o644)


def signal_layouts(take):
    def include_sub(base_dir):
        w = take.layout_submodule(base_dir)
        with open(w.repo / '.git/config', 'ab') as f:
            f.write(b'[include]\n\tpath = ' + os.fsencode(w.base / 'inc.cfg') + b'\n')
        (w.base / 'inc.cfg').write_bytes(b'[core]\n\tabbrev = 12\n')
        return w

    def made(build):
        def make(base_dir):
            w = build(base_dir)
            fixed_hooks(w)
            return w
        return make
    return (('include も下のリポジトリも無い', made(take.layout_clean)), ('include と下のリポジトリ', made(include_sub)))


def signal_env(world, extra=None):
    env = {'HOME': str(world.home), 'XDG_STATE_HOME': str(world.xdg), 'LANG': 'C.UTF-8', 'GIT_CONFIG_NOSYSTEM': '1',
           'PATH': os.environ.get('PATH', '/usr/bin:/bin')}
    env.update(extra or {})
    return env


def fresh(directory):
    if directory.exists():
        base.make_writable(directory)
        shutil.rmtree(directory)
    directory.mkdir(parents=True)
    return directory


def old_take(world, env, during=None, timeout=300, xtrace=None):
    argv = [shutil.which('bash')] + (['-x'] if xtrace else []) + [str(base.OLD), 'take', '--cwd', str(world.cwd),
                                                                   '--task-md', world.task]
    if xtrace:
        fd = os.open(xtrace, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        env = dict(env, PS4='+${LINENO}: ', BASH_XTRACEFD='9')
        try:
            done = subprocess.run(argv, env=env, cwd=str(world.cwd), capture_output=True, stdin=subprocess.DEVNULL,
                                  timeout=timeout, preexec_fn=lambda: os.dup2(fd, 9), close_fds=False)
        finally:
            os.close(fd)
        return done.returncode, done.stdout, done.stderr
    entries = [f'{k}={v}'.encode() for k, v in env.items()]
    result = base.launch(shutil.which('bash'), 'bash', [str(base.OLD), 'take', '--cwd', str(world.cwd), '--task-md',
                                                         world.task], entries, cwd=world.cwd, during=during,
                         timeout=timeout)
    result = base.normalize(result, True)
    return result.code, result.stdout, result.stderr, result.timed_out


def rust_child(binary, world, point, number, side, root):
    spec = Path(root) / 'child.spec'
    out, err = Path(root) / 'child.out', Path(root) / 'child.err'
    spec.write_text('\n'.join([point, str(int(number)), side, str(out), str(err), str(world.cwd), world.task,
                               str(Path(world.xdg) / 'dev-workflow')]))
    env = signal_env(world, {'S3IB_TAKE_CHILD': str(spec)})
    done = subprocess.run([binary, '--exact', 'implement_guard::take_tests::take_child', '--nocapture', '--test-threads=1'],
                          env=env, cwd=str(world.cwd), capture_output=True, stdin=subprocess.DEVNULL, timeout=300)
    return done.returncode, out.read_bytes() if out.exists() else b'', err.read_bytes() if err.exists() else b''


def own_folder(tool, args):
    """旧版だけが起動する、自分のスクリプトのフォルダを求める realpath か(Rust には地点が無い)。"""
    return tool == 'realpath' and args.strip() == f'-- {os.path.dirname(base.OLD)}'


def align_points(trace_seq, rust_names):
    """旧版の道具の起動(bash -x の並び)を Rust の差し込み点(名前・何回目)へ対応づける。git の地点と失敗の
    差し込み点は数えない。パイプの 2 つ(od と tr・find と sort)は 1 つの地点、snapshot のダイジェストの
    sha256sum の全部は 1 つの地点。退避の cp -a は Rust も起動するので地点にしない(None)。"""
    # mkfifo は Rust だけにある地点(旧版は普通のパイプを使う。#596)。git-env は、旧版では env の起動なので、compare で測る
    rust = [n for n in rust_names if not n.startswith(('fail:', 'git:')) and n not in ('mkfifo', 'git-env')]
    out, counts, j = [], collections.Counter(), 0
    last, pair, digest = None, False, None
    for tool, line, args in trace_seq:
        if tool == 'cp' and args.startswith(' -a') or own_folder(tool, args):
            out.append(None)
            continue
        if tool in ('od', 'tr', 'find', 'sort') and pair and last and last[0].startswith(('od:', 'find')):
            out.append(last)
            pair = False
            continue
        if tool == 'sha256sum' and digest is not None:
            out.append(digest)
            continue
        if j >= len(rust) or not rust[j].startswith(TAKE_POINT_CLASS[tool]):
            raise AssertionError(f'旧版の {tool}({line} 行)に対応する Rust の差し込み点が無い: {rust[j:j + 3]}')
        name = rust[j]
        j += 1
        counts[name] += 1
        last = (name, counts[name])
        pair = tool in ('od', 'tr', 'find', 'sort')
        if name == 'snapshot-digest':
            digest = last
        out.append(last)
    if j != len(rust):
        raise AssertionError(f'Rust の差し込み点が余った: {rust[j:j + 5]}')
    return out


def fake_path(root, tools=TAKE_SIGNAL_TOOLS):
    """道具ごとの偽の置き場(数える印と止める印は道具ごと。パイプの 2 つの起動の順が揺れても、道具の何回目かは
    揺れない)を PATH の先頭に並べた値。"""
    dirs = []
    for tool in tools:
        directory = Path(root) / 'fakes' / tool
        dirs.append(str(directory))
    return ':'.join(dirs + [os.environ.get('PATH', '')])


def signal_sites(root, label, build, binary):
    """配置の地点(旧版の行ごとに最初の 1 回): (道具, 行, 引数, 道具の何回目の起動, Rust の地点, 何回目)。"""
    fresh(Path(root) / 'fakes')
    for tool in TAKE_SIGNAL_TOOLS:
        (Path(root) / 'fakes' / tool).mkdir()
        shutil.copy2(FAKEBIN / tool, Path(root) / 'fakes' / tool / tool)
    world = build(fresh(Path(root) / 'probe') / 'w')
    env = signal_env(world, {'PATH': fake_path(root)})
    trace = Path(root) / 'trace'
    old_take(world, env, xtrace=trace)
    calls = []
    for tool in TAKE_SIGNAL_TOOLS:
        log = Path(root) / 'fakes' / tool / 'calls'
        calls += [tuple((line.split('\t', 1) + [''])[:2]) for line in (log.read_text().splitlines() if log.exists() else [])]
    trace_seq = []
    for line in trace.read_text(errors='replace').splitlines():
        m = re.match(r'^\++(\d+): (\S+)(.*)$', line)
        if m and os.path.basename(m.group(2)) in TAKE_SIGNAL_TOOLS:
            trace_seq.append((os.path.basename(m.group(2)), int(m.group(1)), m.group(3)))
    per_tool = collections.defaultdict(list)
    for tool, _ in calls:
        per_tool[tool].append(len(per_tool[tool]) + 1)
    trace_counts = collections.Counter(t for t, _, _ in trace_seq)
    if {t: len(v) for t, v in per_tool.items()} != dict(trace_counts):
        raise AssertionError(f'{label}: 偽の道具の起動の数と bash -x の数が違う: {dict(trace_counts)}')
    log = Path(root) / 'points.log'
    if log.exists():
        log.unlink()
    rust_world = build(fresh(Path(root) / 'rust') / 'w')
    rust_child(binary, rust_world, 'none', 0, f'log:{log}', root)
    mapped = align_points(trace_seq, log.read_text().splitlines())
    seen_k = collections.Counter()
    sites, done_lines = [], set()
    for (tool, line, args), point in zip(trace_seq, mapped):
        seen_k[tool] += 1
        call = per_tool[tool][seen_k[tool] - 1]
        if point is None or (tool, line) in done_lines:
            continue
        done_lines.add((tool, line))
        sites.append((tool, line, normalize_take_text(args.strip().encode(), [world.base]), call, point[0], point[1]))
    del per_tool
    return sites


def signal_attempt(root, build, tool, call, number):
    """1 回流す。止まったと確かめて信号を送れた回だけ結果を返す(確かめられなければ None)。"""
    for name_dir in TAKE_SIGNAL_TOOLS:
        for name in ('count', 'calls', 'ready', 'release', 'block'):
            target = Path(root) / 'fakes' / name_dir / name
            if target.exists():
                target.unlink()
    fakes = Path(root) / 'fakes' / tool
    for name in ('sent', 'unsettled'):
        if (fakes / name).exists():
            (fakes / name).unlink()
    (fakes / 'block').write_text(str(call))
    world = build(fresh(Path(root) / 'run') / 'w')
    env = signal_env(world, {'PATH': fake_path(root)})

    def during(process):
        deadline = time.monotonic() + 120
        while not (fakes / 'ready').exists():
            if process.poll() is not None or time.monotonic() > deadline:
                return
            time.sleep(0.01)
        if not settled(process.pid, deadline):
            (fakes / 'unsettled').write_text('')
            (fakes / 'release').write_text('')
            return
        os.kill(process.pid, number)
        (fakes / 'sent').write_text('')
        time.sleep(0.3)
        (fakes / 'release').write_text('')

    code, out, err, timed_out = old_take(world, env, during=during)
    if not (fakes / 'sent').exists() or timed_out:
        return None
    return take_outcome(world, code, out, err)


def measure_take_signals(root, binary):
    global FAKEBIN
    take = take_module()
    FAKEBIN = Path(root) / 'fakebin-take'
    fresh(FAKEBIN)
    source = FAKEBIN / 'fake.c'
    source.write_text(FAKE_C)
    for tool in TAKE_SIGNAL_TOOLS:
        real = shutil.which(tool)
        done = subprocess.run([base.compiler(), '-O1', f'-DTOOL="{tool}"', f'-DREAL="{os.path.realpath(real)}"', '-o',
                               str(FAKEBIN / tool), str(source)], capture_output=True)
        if done.returncode:
            raise AssertionError('偽の道具を組めない: ' + done.stderr.decode(errors='replace'))
    records, problems = [], []
    for label, build in signal_layouts(take):
        sites = signal_sites(root, label, build, binary)
        for tool, line, args, call, point, occurrence in sites:
            for name, number in SIGNALS:
                rust_world = build(fresh(Path(root) / 'rust') / 'w')
                code, out, err = rust_child(binary, rust_world, f'{point}#{occurrence}', number, 'signal', root)
                want = take_outcome(rust_world, code, out, err)
                counts, items, runs, retries = collections.Counter(), {}, 0, 0
                while runs < REPEAT or (key_of(want) not in counts and runs < MAX_REPEAT):
                    got = signal_attempt(root, build, tool, call, number)
                    if got is None:
                        retries += 1
                        if retries > 3 * MAX_REPEAT:
                            raise AssertionError(f'{label} {tool} {line} 行: 止まったと確かめられない回が多すぎる')
                        continue
                    runs += 1
                    counts[key_of(got)] += 1
                    items[key_of(got)] = got
                outcomes = [dict(items[k], count=counts[k]) for k in sorted(counts)]
                record = {'layout': label, 'tool': tool, 'line': line, 'args': args, 'call': call,
                          'rust_point': point, 'occurrence': occurrence, 'signal': name, 'runs': runs,
                          'retries': retries, 'stable': len(outcomes) == 1, 'outcomes': outcomes,
                          'rust_seen': key_of(want) in counts}
                if not record['rust_seen']:
                    problems.append(f'{label} {tool} {line} 行 {name}: Rust の結果が旧版の {runs} 回の測定で出ない: '
                                    f'{want}')
                records.append(record)
                print(f'S3I-B 測定: {label} {tool} {line} 行 {name}: {runs} 回・結果 {len(outcomes)} 通り'
                      f'{"" if record["rust_seen"] else "・Rust の結果が出ない"}', flush=True)
    return {'schema': 1, 'base_versions': {'bash': '5.2.21', 'git': '2.43.0', 'coreutils': '9.4'},
            'repeat': REPEAT, 'max_repeat': MAX_REPEAT, 'signals': records}, problems


# 上限つきの読み取りの境目(Task 2.4a): 旧版の bounded_config_stdout を、関数だけを取り出して bash で呼ぶ。
# 書き手は `git cat-file blob <長さ n の blob>`(mode effective)。dd の失敗は偽の dd(何も読まずに終了値 1)。
TAKE_BOUNDED_CASES = (
    # (上限, 書き手の長さ, 旧版の起こし方, Rust の差し込み点)
    (10, 0, '', ''), (10, 10, '', ''), (10, 11, '', ''), (10, 9, '', ''), (10, 300000, '', ''),
    (65536, 65536, '', ''), (65536, 65537, '', ''), (65537, 65536, '', ''), (200000, 300000, '', ''),
    (10, 5, 'dd', 'fail:dd-read'), (100000, 300000, 'dd', 'fail:dd-read'),
    # 書き手のサブシェルが FIFO を開いた後に `2>/dev/null` を開けない(EIO): 子は文を出して 1 で終わり、読み口は EOF
    (10, 5, 'devnull', 'fail:open:bounded-writer'),
)
BOUNDED_SCRIPT = r"""set -u
old="$1" out="$2" limit="$3" oid="$4"
source <(sed -n '/^stat_size() {/,/^}/p; /^bounded_config_stdout() {/,/^}/p' "$old")
eval "$(sed -n '/^GIT_PRE=(/,/^)/p' "$old")"
STAT_FLAVOR=gnu WORK="$(dirname "$out")" CONFIG_PARSE_SEQ=1 TOP="$PWD"
rc=0; bounded_config_stdout "$out" "$limit" effective cat-file blob "$oid" || rc=$?
printf '%s %s %s' "$rc" "$BOUNDED_SIZE" "$(stat -c %s -- "$out")"
"""


def measure_take_bounded(root):
    take = take_module()
    records = []
    for limit, n, old_fault, rust_fault in TAKE_BOUNDED_CASES:
        case_root = fresh(Path(root) / 'take-bounded')
        world = take.layout_clean(case_root / 'w')
        blob = case_root / 'blob'
        blob.write_bytes(b'x' * n)
        oid = subprocess.run(['git', 'hash-object', '-w', str(blob)], cwd=str(world.repo), capture_output=True,
                             check=True).stdout.decode().strip()
        work = case_root / 'work'
        work.mkdir()
        env = dict(os.environ)
        if old_fault == 'devnull':
            source = case_root / 'nth.c'
            source.write_text(NTH_OPEN_C)
            library = case_root / 'nth.so'
            subprocess.run([base.compiler(), '-shared', '-fPIC', '-O1', '-o', str(library), str(source), '-ldl'], check=True)
            env.update({'LD_PRELOAD': str(library), 'S3IB_NTH_PATH': '/dev/null', 'S3IB_NTH': '1', 'S3IB_NTH_COMM': 'bash',
                        # 読み手も同時に /dev/null を書き込みで開くので、書き手の `</dev/null` だけを数える
                        'S3IB_NTH_MODE': 'read', 'S3IB_NTH_FILE': str(case_root / 'nth.count'), 'S3IB_NTH_ERRNO': '5'})
        if old_fault == 'dd':
            fakes = case_root / 'fakes'
            fakes.mkdir()
            (fakes / 'dd').write_text('#!/bin/sh\nexit 1\n')
            (fakes / 'dd').chmod(0o755)
            env['PATH'] = f'{fakes}:{env.get("PATH", "")}'
        done = subprocess.run([shutil.which('bash'), '-c', BOUNDED_SCRIPT, 'bounded', str(base.OLD), str(work / 'out'),
                               str(limit), oid], cwd=str(world.repo), env=env, capture_output=True, timeout=120)
        rc, size, length = (done.stdout.decode().split(' ') + ['', '', ''])[:3]
        left = [n for n in os.listdir(work) if n.startswith('config-stream-')]
        if left:
            raise AssertionError(f'旧版の bounded_config_stdout が FIFO を残した: {left}')
        records.append({'limit': limit, 'n': n, 'old_fault': old_fault, 'rust_fault': rust_fault, 'rc': int(rc),
                        'bounded_size': size, 'out_len': int(length),
                        # 関数だけを取り出して流すので、bash の文の「<名前>: line <行>: 」は取り出した写しの行になる。
                        # 先頭のそれを外して比べる(Rust の単体テストは、行が旧版の 1743 行であることも確かめる)。
                        'stderr': re.sub(r'(?m)^[^\n]*?: line \d+: ', '',
                                         done.stderr.decode('utf-8', 'surrogateescape').replace(str(work), '<work>'))})
    return records


# selector のコピーの木(Task 2.4c): 旧版の selector_copy_tree・selector_prepare を、関数だけを取り出して bash で
# 呼ぶ。木の全部(種類・mode・中身の sha256。index は種類と mode だけ)と、返す値・SELECT_COPY_BYTES を固定する。
SELECTOR_SCRIPT = r"""set -u
umask 022
old="$1" mode="$2" src="$3" dst="$4" preset="$5" gd="$6" common="$7"
source <(sed -n '/^config_target_size() {/,/^}/p; /^selector_charge_copy() {/,/^}/p; /^selector_copy_file() {/,/^}/p;
  /^selector_copy_tree() {/,/^}/p; /^write_generated_config() {/,/^}/p; /^selector_prepare() {/,/^}/p' "$old")
STAT_FLAVOR=gnu CONFIG_LIMIT=$((200 * 1024 * 1024)) CONFIG_FILE_LIMIT=$((16 * 1024 * 1024))
SELECT_COPY_BYTES="$preset" SELECT_SEQ=0 SELECT_GENERATED=0 WORK="$dst" TOP="$PWD"
CTX_GD=("$gd") CTX_COMMON=("$common") CTX_FORMAT=(sha1) CTX_REFS=(files)
unset GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES
rc=0
if [ "$mode" = tree ]; then selector_copy_tree "$src" "$dst/tree" 0 || rc=$?; else selector_prepare 0 || rc=$?; fi
printf '%s %s' "$rc" "$SELECT_COPY_BYTES"
"""
SELECTOR_CASES = ('深さ 40', '深さ 41', '予算の残りちょうど', '予算の残り + 1', '読めない元', '壊れたリンク',
                  'リンクを通る元', 'gd と common が違う worktree')
SELECTOR_TREE_SIZE = 14   # 予算の境目の木(a 5 バイト・.h 3 バイト・..x 2 バイト・sub/b 4 バイト)


def selector_source(case_root, label):
    """配置を作り、(mode, src, gd, common, preset) を返す(Rust の単体テストの selector_source と同じ)。"""
    take = take_module()
    src = case_root / 'src'
    limit = 200 * 1024 * 1024
    if label.startswith('深さ'):
        depth = 40 if label == '深さ 40' else 41
        leaf = src
        for i in range(1, depth + 1):
            leaf = leaf / f'd{i}'
        leaf.mkdir(parents=True)
        (leaf / 'x').write_bytes(b'x\n')
        return 'tree', src, '', '', 0
    if label.startswith('予算'):
        (src / 'sub').mkdir(parents=True)
        for name, body in (('a', b'aaaaa'), ('.h', b'hhh'), ('..x', b'xx'), ('sub/b', b'bbbb')):
            (src / name).write_bytes(body)
        preset = limit - SELECTOR_TREE_SIZE + (0 if label == '予算の残りちょうど' else 1)
        return 'tree', src, '', '', preset
    if label == '読めない元':
        src.mkdir()
        (src / 'a').write_bytes(b'a\n')
        (src / 'z').write_bytes(b'z\n')
        (src / 'z').chmod(0)
        return 'tree', src, '', '', 0
    if label == '壊れたリンク':
        src.mkdir()
        (src / 'a').write_bytes(b'a\n')
        (src / 'b').symlink_to('none')
        return 'tree', src, '', '', 0
    if label == 'リンクを通る元':
        (case_root / 'real/inner').mkdir(parents=True)
        (case_root / 'real/inner/f').write_bytes(b'f\n')
        (case_root / 'real/g').write_bytes(b'g\n')
        src.mkdir()
        (src / 'dir').symlink_to('../real')
        (src / 'file').symlink_to('../real/g')
        return 'tree', src, '', '', 0
    world = take.layout_worktree(case_root / 'w')
    gd = os.path.realpath(subprocess.run(['git', 'rev-parse', '--absolute-git-dir'], cwd=str(world.cwd),
                                         capture_output=True, check=True).stdout.decode().strip())
    common = os.path.realpath(str(world.repo / '.git'))
    return 'prepare', Path(world.cwd), gd, common, 0


def tree_listing(root_dir):
    out = []
    if not root_dir.exists():
        return out
    for current, dirs, files in os.walk(root_dir):
        dirs.sort()
        for name in sorted(dirs) + sorted(files):
            full = Path(current) / name
            rel = str(full.relative_to(root_dir))
            st = full.lstat()
            kind = 'd' if stat_module.S_ISDIR(st.st_mode) else 'l' if stat_module.S_ISLNK(st.st_mode) else 'f'
            body = ''
            if kind == 'f':
                body = '<index>' if name == 'index' else hashlib.sha256(full.read_bytes()).hexdigest()
            out.append([rel, kind, '%o' % stat_module.S_IMODE(st.st_mode), body])
    return out


def measure_take_selector(root):
    records = []
    for label in SELECTOR_CASES:
        case_root = fresh(Path(root) / 'take-selector')
        mode, src, gd, common, preset = selector_source(case_root, label)
        dst = case_root / 'dst'
        dst.mkdir()
        done = subprocess.run([shutil.which('bash'), '-c', SELECTOR_SCRIPT, 'selector', str(base.OLD), mode, str(src),
                               str(dst), str(preset), gd, common], cwd=str(src), capture_output=True, timeout=120,
                              env=dict(os.environ, LC_ALL='C'))
        rc, total = (done.stdout.decode().split(' ') + ['', ''])[:2]
        records.append({'case': label, 'rc': int(rc), 'select_copy_bytes': int(total) - preset,
                        'stderr': normalize_take_text(done.stderr, [case_root]), 'tree': tree_listing(dst)})
        base.make_writable(case_root)
    return records


def estimate_take_signals(root):
    """道具の地点の数(代表の 2 つの配置で、旧版が起動する git と cp のほかの道具の回数)と時間の見積もり。"""
    take = take_module()
    counts = {}
    for label, layout in (('include も下のリポジトリも無い', take.layout_clean), ('include と下のリポジトリ', None)):
        case_root = Path(root) / 'take-estimate'
        if case_root.exists():
            base.make_writable(case_root)
            shutil.rmtree(case_root)
        case_root.mkdir()
        if layout is None:
            world = take.layout_submodule(case_root / 'w')
            with open(world.repo / '.git/config', 'ab') as f:
                f.write(b'[include]\n\tpath = ' + os.fsencode(world.base / 'inc.cfg') + b'\n')
            (world.base / 'inc.cfg').write_bytes(b'[core]\n\tabbrev = 12\n')
        else:
            world = layout(case_root / 'w')
        trace = case_root / 'trace'
        fd = os.open(trace, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        env = {'HOME': str(world.home), 'XDG_STATE_HOME': str(world.xdg), 'LANG': 'C.UTF-8',
               'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'PS4': '+${LINENO}: ', 'BASH_XTRACEFD': '9'}
        try:
            start = time.monotonic()
            subprocess.run([shutil.which('bash'), '-x', str(base.OLD), 'take', '--cwd', str(world.cwd), '--task-md', world.task],
                           env=env, cwd=str(world.cwd), capture_output=True, stdin=subprocess.DEVNULL, timeout=300,
                           preexec_fn=lambda: os.dup2(fd, 9), close_fds=False)
            seconds = time.monotonic() - start
        finally:
            os.close(fd)
        tools = collections.Counter()
        sites = set()
        for line in trace.read_text(errors='replace').splitlines():
            m = re.match(r'^\++(\d+): (\S+)', line)
            if m and m.group(2) in ('stat', 'mkdir', 'chmod', 'sha256sum', 'od', 'tr', 'link', 'rm', 'cp', 'cat', 'dd',
                                    'mkfifo', 'mktemp', 'realpath', 'sort', 'sed', 'find', 'grep', 'cmp', 'mv', 'ln', 'head'):
                tools[m.group(2)] += 1
                sites.add((m.group(2), m.group(1)))
        counts[label] = (sum(tools.values()), dict(tools), seconds, len(sites))
        base.make_writable(case_root)
        shutil.rmtree(case_root)
    return counts


def measure(root, rules):
    global FAKEBIN
    missing = base.baseline()
    if missing:
        raise AssertionError(f'基準の版と違う道具がある(測らない): {missing}')
    base.TOOLS = base.Tools(Path(root) / 'tools')
    FAKEBIN = build_fakes(root)
    signals, problems = measure_signals(root, rules)
    data = {
        'about': '旧版の測定の固定期待(implement_guard_measure.py)。信号の地点は、同じ手順を repeat 回(Rust の結果が'
                 '出なければ max_repeat 回まで)流した結果と回数。rule は決定の表の「旧 bash の信号」の規則の 2 通り'
                 '(Rust の単体テストが rust_repeat 回ずつ作る)。outcomes の rule は、見た結果が規則のどれに当たるか。',
        'old_sha256': base.OLD_SHA256,
        'repeat': REPEAT,
        'max_repeat': MAX_REPEAT,
        'rust_repeat': RUST_REPEAT,
        'signals': signals,
        'faults': measure_faults(root),
        'unmeasured': [{'point': point, 'reason': reason} for point, reason in UNMEASURED],
    }
    return data, problems


def plain(item):
    return {k: v for k, v in item.items() if k not in ('count', 'rule')}


def compare_measurement(fixed, data, notes=None):
    """固定期待と今の測定を照らす。失敗にするのは次のとき:
    - 故障・未測定の一覧・測った地点の集合・地点(道具・引数・Rust の地点・何回目)・規則の 2 通りが違う。
    - 揺れない地点で、固定期待の 1 つの結果が今の測定に出ない(旧版の動きが変わった)。
    - Rust の地点で、Rust の結果(規則の「道具の直後」)が 30 回までに出ない(測る側の observe が確かめる)。
    固定期待で見ていない結果が新しく出たときは、旧版どうしの競り合い(22:35・06:58 の決定の「実行ごとに変わる
    出力」)として notes に書き、失敗にしない。規則の 2 通りかどうかも書く(Rust に許すのは、固定期待で見た規則の
    結果だけのまま)。"""
    problems = []
    notes = [] if notes is None else notes
    if fixed.get('faults') != data.get('faults'):
        problems.append('故障の結果が違う')
    if fixed.get('unmeasured') != data.get('unmeasured'):
        problems.append('未測定の一覧が違う')
    old = {(r['scenario'], r['call'], r['signal']): r for r in fixed.get('signals', [])}
    new = {(r['scenario'], r['call'], r['signal']): r for r in data.get('signals', [])}
    if set(old) != set(new):
        problems.append('測った地点の集合が違う')
    for key in sorted(set(old) & set(new)):
        a, b = old[key], new[key]
        if (a['tool'], a['args'], a['rust_point'], a['occurrence'], a.get('rule')) != \
                (b['tool'], b['args'], b['rust_point'], b['occurrence'], b.get('rule')):
            problems.append(f'{key}: 地点か規則の 2 通りが違う')
            continue
        seen = [plain(o) for o in a['outcomes']]
        now = [plain(o) for o in b['outcomes']]
        rule = a.get('rule') or {}
        allowed = [item for item in (rule.get('tool'), rule.get('next_builtin')) if item is not None]
        if a['stable'] and seen[0] not in now:
            problems.append(f'{key}: 揺れない地点の固定期待の結果が、今の {b["runs"]} 回の測定に出ない: {now}')
        for item in now:
            if item in seen:
                continue
            kind = '規則の 2 通りの 1 つ' if item in allowed else ('規則の外' if rule else 'Rust の地点でない')
            count = next(o['count'] for o in b['outcomes'] if plain(o) == item)
            notes.append(f'{key}: 固定期待で見ていない結果を {b["runs"]} 回のうち {count} 回見た({kind}。'
                         f'旧版どうしの競り合い): rc {item["rc"]}・stdout {item["stdout"][:40]!r}')
    return problems


# ---- S3I-C #476: config-check と compare(取り直しの前まで)の、旧版だけが起動する道具の地点 ----
#
# 信号: S3I-B と同じ 2 配置で、旧版の行ごとに最初の 1 回だけ道具を止め、TERM・INT・HUP を送って 6 回測る(Rust の
# 結果が出なければ 30 回まで)。compare は、取り直し(retake_elements)の前までの行だけを測る。hooks の違いの場面は、
# 同じ場面の無い行(hooks の違いで初めて通る行)だけを足す。記録は旧版の take で 1 回だけ作り、読み手を何度も流す。
# 道具の失敗: 同じ対応づけで、決めた地点の道具だけを失敗させる。root の行の 5 つの形も、ここで測って固定する。

COMPARE_FIXTURES = HERE / 'implement_guard_compare_fixtures'
COMPARE_EXPECTED = COMPARE_FIXTURES / 'expected_old_compare.json'
COMPARE_SIGNAL_EXPECTED = COMPARE_FIXTURES / 'expected_old_compare_signals.json'
COMPARE_CHILD = 'implement_guard::verify_tests::reader_child'
COMPARE_POINT_CLASS = dict(TAKE_POINT_CLASS, sha256sum=('sha256',), cat=('cat',), stat=('stat', 'resolve-stat'),
                           find=('find-hooks',), sort=('find-hooks', 'sort'), tr=('tr-', 'head-tr'), head=('head-tr',),
                           readlink=('readlink',), env=('git:', 'git-env'), git=('git:',))
# 取り直し(retake_elements)から後だけで地点にする道具。前の起動は、何回目かだけを数える。env は、git と、
# git に渡す環境を作る補助の起動の道具で、Rust は git をそのまま起動する。だから Rust の側は、その git の地点(補助は git-env)で
# 信号を起こす。
COMPARE_LATE_TOOLS = ('readlink', 'head', 'env')
COMPARE_SIGNAL_TOOLS = TAKE_SIGNAL_TOOLS + COMPARE_LATE_TOOLS
COMPARE_SCENES = (('config-check', 'same'), ('compare', 'same'), ('compare', 'hooks'), ('compare', 'worktree'),
                  ('compare', 'gitmeta'), ('compare', 'midway'), ('compare', 'unreadable'))
# 取り直しから後を、途中の地点から測る場面(そこから前は、変化がまだ結果に入らず、場面 same と worktree で測る)
LATE_FROM = {'gitmeta': 'cmp-fsmeta2', 'midway': 'cmp-fsmeta2', 'unreadable': 'head-tr'}
COMPARE_JOBS = 6
COMPARE_FAULTS = (
    # (名前, サブコマンド, 場面, 旧版の起こし方, Rust の差し込み点, errno)
    # 起こし方: ('nth', Rust の道具の地点の名前) はその地点の最初の回の道具だけを、何も出さずに終了値 1 で終わらせる。
    # ('preload', 操作, 道具) は LD_PRELOAD で道具のシステムコールだけを失敗させる(道具の文も旧版のまま出る)。
    ('作業用のフォルダの mktemp が EACCES', 'config-check', 'same', ('preload', 'mkdir:.work-', 'mktemp'), 'fail:mktemp', 13),
    ('作業用のフォルダの mktemp が EACCES', 'compare', 'same', ('preload', 'mkdir:.work-', 'mktemp'), 'fail:mktemp', 13),
    ('終わりの rm の rmdir が EACCES(同じ)', 'config-check', 'same', ('preload', 'rmdir:.work-$', 'rm'),
     'fail:rm-rmdir:.work-*#0', 13),
    ('終わりの rm の rmdir が EACCES(hooks の違い)', 'compare', 'hooks', ('preload', 'rmdir:.work-$', 'rm'),
     'fail:rm-rmdir:.work-*#0', 13),
    ('候補の stat が失敗する', 'config-check', 'same', ('nth', 'stat-identity:candidate'), 'fail:stat:candidate', 5),
    ('候補の sha256sum が失敗する', 'config-check', 'same', ('nth', 'sha256:candidate'), 'fail:sha256:candidate', 5),
    ('解析の前の sha256sum が失敗する', 'config-check', 'same', ('nth', 'sha256:parse-before'), 'fail:sha256:parse-before', 5),
    ('解析の後の sha256sum が失敗する', 'config-check', 'same', ('nth', 'sha256:parse-after'), 'fail:sha256:parse-after', 5),
    ('設定の sha256sum が失敗する', 'compare', 'same', ('nth', 'sha256:config-digest'), 'fail:sha256:config-digest', 5),
    ('hooks のファイルの sha256sum が失敗する', 'compare', 'same', ('nth', 'sha256:hook'), 'fail:sha256:hook', 5),
    ('hooks のファイルの stat が失敗する', 'compare', 'same', ('nth', 'stat-mode:hook'), 'fail:stat:hook', 5),
    ('dd が失敗する', 'config-check', 'same', ('nth', 'dd-read'), 'fail:dd-read', 5),
    # hooks の find は、エラーの文を /dev/null へ捨て、一覧が空になる。Rust の差し込み点は無い(フォルダを読めない
    # 場面と同じ結果で、比較器の群 D の「hooks のフォルダが読めなくなる」が旧版と直接比べる)
    ('hooks の find が失敗する', 'compare', 'same', ('nth', 'find-hooks'), '', 0),
    # 取り直しから後(S3I-C2)。名前の後ろの #2 は、その地点の 2 回目(1 回目は取り直しの前の照合)
    ('取り直しの置き場の mkdir が EACCES', 'compare', 'same', ('preload', 'mkdir:/new', 'mkdir'), 'fail:mkdir:new', 13),
    ('取り直しの一覧の sort が失敗する', 'compare', 'same', ('nth', 'sort'), 'fail:sort', 5),
    ('取り直しの hooks の sha256sum が失敗する', 'compare', 'same', ('nth', 'sha256:hook#3'), 'fail:sha256:hook#3', 5),
    ('取り直しの hooks の stat が失敗する', 'compare', 'same', ('nth', 'stat-mode:hook#3'), 'fail:stat:hook#3', 5),
    ('取り直しの設定の sha256sum が失敗する', 'compare', 'same', ('nth', 'sha256:config-digest#2'), 'fail:sha256:config-digest#2', 5),
    ('差分の cmp が読めない', 'compare', 'same', ('preload', 'read:snapshot/1-diff.bin', 'cmp'), 'fail:read-cmp:1-diff.bin', 5),
    ('一覧の cmp が読めない', 'compare', 'same', ('preload', 'read:snapshot/2-status.z', 'cmp'), 'fail:read-cmp:2-status.z', 5),
    ('下のリポジトリの cmp が読めない', 'compare', 'same', ('preload', 'read:snapshot/6-contexts.txt', 'cmp'),
     'fail:read-cmp:6-contexts.txt', 5),
    ('stash の cmp が読めない', 'compare', 'same', ('preload', 'read:snapshot/5-stash.txt', 'cmp'), 'fail:read-cmp:5-stash.txt', 5),
    ('新しい差分の sha256sum が失敗する', 'compare', 'worktree', ('nth', 'sha256:new-diff'), 'fail:sha256:new-diff', 5),
    ('新しい一覧の sha256sum が失敗する', 'compare', 'worktree', ('nth', 'sha256:new-status'), 'fail:sha256:new-status', 5),
    ('未追跡のファイルの stat が失敗する', 'compare', 'same', ('nth', 'stat-mode:row'), 'fail:stat:row', 5),
    ('未追跡のファイルの sha256sum が失敗する', 'compare', 'same', ('nth', 'sha256:row'), 'fail:sha256:row', 5),
    ('退避のコピーの stat が失敗する', 'compare', 'worktree', ('nth', 'stat-mode:backup'), 'fail:stat:backup', 5),
    ('退避のコピーの sha256sum が失敗する', 'compare', 'worktree', ('nth', 'sha256:backup'), 'fail:sha256:backup', 5),
    ('タスク本文の stat が失敗する', 'compare', 'worktree', ('nth', 'stat-mode:taskmd-now'), 'fail:stat:taskmd-now', 5),
    ('タスク本文の sha256sum が失敗する', 'compare', 'worktree', ('nth', 'sha256:taskmd-now'), 'fail:sha256:taskmd-now', 5),
    ('表示の tr が失敗する', 'compare', 'gitmeta', ('nth', 'tr-sanitize'), 'fail:tr:sanitize', 5),
    ('終わりの rm の rmdir が EACCES(変化あり)', 'compare', 'worktree', ('preload', 'rmdir:.work-$', 'rm'), 'fail:rm-rmdir:.work-*#0', 13),
    # Rust は fsmeta.old2 と fsmeta.new2 をファイルにせずメモリに持つので、差し込み点が無い。旧版の結果だけを固定する
    ('hooks と設定の 2 回目の cmp が読めない', 'compare', 'same', ('preload', 'read:/fsmeta.old2', 'cmp'), '', 5),
    ('リンクの readlink が失敗する', 'compare', 'worktree', ('nth', 'readlink'), 'fail:readlink', 5),
    ('使い捨ての index の rm が失敗する', 'compare', 'same', ('nth', 'rm-index-tmp'), 'fail:rm-index-tmp', 5),
    ('取り直しの hooks の find が失敗する', 'compare', 'same', ('nth', 'find-hooks#2'), 'fail:find-hooks#2', 5),
    ('取り直しの hooks の cat が失敗する', 'compare', 'same', ('nth', 'cat-hooks#2'), 'fail:cat-hooks#2', 5),
    ('git の文の head が失敗する', 'compare', 'unreadable', ('nth', 'head-tr'), 'fail:head-tr', 5),
    ('タスク本文の退避の stat が失敗する', 'compare', 'worktree', ('nth', 'stat-mode-body'), 'fail:stat:body', 5),
    ('タスク本文の退避の sha256sum が失敗する', 'compare', 'worktree', ('nth', 'sha256-body'), 'fail:sha256:body', 5),
)
# 下のリポジトリのある配置だけで起こせる失敗(同じ形)
COMPARE_CONTEXT_FAULTS = (
    # config-check が sha256 の対象を開けない形。直前の確かめから git の起動が無いので、比較器の偽の git では作れない。
    # 同じファイルを前にも開き、そこでは文を捨てる。loud-open は、文が出る最初の回の open だけを失敗させる
    ('.gitmodules を sha256 のために開けない', 'config-check', 'same', ('preload', 'loud-open:/.gitmodules', 'bash'),
     'fail:sha256-open:module-file', 13),
    ('下のリポジトリの index の sha256sum が失敗する', 'compare', 'same', ('nth', 'sha256:context-stage'), 'fail:sha256:context-stage', 5),
    ('下のリポジトリの git の env が失敗する', 'compare', 'same', ('nth', 'git:context-diff'), 'fail:git:context-diff', 1),
    ('下のリポジトリの差分の sha256sum が失敗する', 'compare', 'same', ('nth', 'sha256:context-diff'), 'fail:sha256:context-diff', 5),
    ('新しい下のリポジトリの状態の sha256sum が失敗する', 'compare', 'worktree', ('nth', 'sha256:new-contexts'), 'fail:sha256:new-contexts', 5),
)
# `.work-*` の中に消せない物(書けないフォルダの中のファイル)があるとき。終わりの 3 つの道(ふつうの終わり・罠の信号・
# 終わりの信号)を、本物の rm の失敗で測る。(サブコマンド, 場面, 途中の Rust の地点)。旧版と Rust のどちらも、途中の
# 地点で同じ物を置く。
HELD_WORK = (('taskmd-diff', 'same', 'cmp-same'), ('config-check', 'same', 'sha256:parse-before'),
             ('compare', 'hooks', 'sha256:hook'))
HELD_SIGNALS = (*SIGNALS, ('USR1', signal.SIGUSR1), ('ALRM', signal.SIGALRM))
HELD_ENDS = (('normal', (('', 0),)), ('middle', HELD_SIGNALS), ('exit', HELD_SIGNALS))
ROOT_PAIRS = ('08:08', '5:5', '0:0:0', '010:010', '18446744073709551616:18446744073709551616')


def before_worktree(world, git):
    """タスク本文は無視されたファイルにする(未追跡の一覧に出ず、T 行だけで比べる道を通す)。"""
    (world.repo / 'ln').symlink_to('a.txt')
    with open(world.repo / '.git/info/exclude', 'ab') as f:
        f.write(b'/task/\n')


def after_worktree(world, git):
    """追跡中のファイル・退避のある未追跡のファイルの変更と削除・リンクの行き先・タスク本文・下のリポジトリの変化。"""
    (world.repo / 'a.txt').write_bytes(b'changed\n')
    (world.repo / 'u1.txt').write_bytes(b'changed\n')
    (world.repo / 'u2.txt').unlink()
    (world.repo / 'ln').unlink()
    (world.repo / 'ln').symlink_to('u1.txt')
    (world.repo / 'task/t.md').write_bytes(b'changed\n')
    if (world.repo / 'sub').exists():
        (world.repo / 'sub/x').write_bytes(b'changed\n')


def stash(world, git, text):
    kept = (world.repo / 'a.txt').read_bytes()
    (world.repo / 'a.txt').write_bytes(text)
    git(world.repo, 'stash', '-q')
    (world.repo / 'a.txt').write_bytes(kept)


def before_gitmeta(world, git):
    git(world.repo, 'branch', 'gone')
    stash(world, git, b'one\n')


def after_gitmeta(world, git):
    """refs の追加と削除・stash の追加と削除。"""
    git(world.repo, 'branch', '-q', '-D', 'gone')
    git(world.repo, 'branch', 'added')
    git(world.repo, 'stash', 'drop', '-q')
    stash(world, git, b'two\n')


def after_hooks(world, git):
    added = Path(world.repo) / '.git/hooks/added'
    added.write_bytes(b'x\n')
    added.chmod(0o755)


def after_unreadable(world, git):
    """diff が失敗する(git の文を head と tr に通す道)。"""
    (world.repo / 'a.txt').write_bytes(b'changed\n')
    (world.repo / 'a.txt').chmod(0)


# 場面 → (take の前の変更, take の後の変更)
HELD_SCENES = {'same': (None, None), 'hooks': (None, after_hooks), 'worktree': (before_worktree, after_worktree),
               'gitmeta': (before_gitmeta, after_gitmeta), 'midway': (None, None), 'unreadable': (None, after_unreadable)}
# 場面 midway: 元のリポジトリへの最初の git の直前に hooks のファイルを変える(検査と取り直しの間の変化)。
MIDWAY_GIT = """#!/bin/sh
case "${{GIT_DIR-}}" in
  */.work-*) ;;
  *) [ -e '{mark}' ] || {{ : > '{mark}'; printf 'x\\n' >> '{hook}'; }} ;;
esac
exec '{git}' "$@"
"""


class Held:
    """旧版の take で作った記録と、読み手を流すための配置。"""

    def __init__(self, root, build, scene):
        self.root = Path(root)
        self.world = build(fresh(self.root / 'held') / 'w')
        git = take_module().git
        before, after = HELD_SCENES[scene]
        if before is not None:
            before(self.world, git)
        self.env = signal_env(self.world)
        self.midway = None
        code, out, err, _ = old_take(self.world, self.env)
        if code != 0:
            raise AssertionError(f'旧版の take が終了値 {code}: {err!r}')
        fields = dict(line.split('=', 1) for line in out.decode().splitlines() if '=' in line)
        self.state, self.man, self.snap = (fields[k] for k in ('STATE_DIR', 'MANIFEST_SHA256', 'SNAPSHOT_SHA256'))
        if after is not None:
            after(self.world, git)
        if scene == 'midway':
            wrapper, hook = self.root / 'midway', Path(self.world.repo) / '.git/hooks/pre-commit'
            fresh(wrapper)
            self.midway = (wrapper / 'mark', hook, hook.read_bytes())
            (wrapper / 'git').write_text(MIDWAY_GIT.format(mark=self.midway[0], hook=hook, git=shutil.which('git')))
            (wrapper / 'git').chmod(0o755)

    def full_env(self, extra=None):
        env = {**self.env, **(extra or {})}
        if self.midway:
            env['PATH'] = f'{self.midway[0].parent}:{env["PATH"]}'
        return env

    def restore(self):
        """場面 midway の途中の変化を元へ戻す(次の流しが同じ状態から始まるように)。"""
        if self.midway and self.midway[0].exists():
            self.midway[1].write_bytes(self.midway[2])
            self.midway[0].unlink()

    def argv(self, sub):
        out = [sub, '--cwd', str(self.world.cwd), '--state', self.state, '--manifest-sha256', self.man,
               '--snapshot-sha256', self.snap]
        return out + (['--run-rc', '0'] if sub == 'compare' else [])

    def work(self):
        return sorted(n for n in os.listdir(self.state) if n.startswith('.work-'))

    def outcome(self, code, out, err):
        """結果。残った `.work-*` は数えてから消す(次の流しが同じ状態から始まるように)。"""
        self.restore()
        left = self.work()
        for name in left:
            base.make_writable(Path(self.state) / name)
            shutil.rmtree(Path(self.state) / name)

        def text(data):
            data = re.sub(rb'(config-stream-\d+-)\d+', rb'\1<pid>', data)
            return re.sub(r'\.work-[A-Za-z0-9]{6}', '.work-<name>', normalize_take_text(data, [self.world.base]))
        return {'rc': code, 'stdout': text(out), 'stderr': text(err), 'work': len(left)}

    def old(self, sub, env=None, during=None):
        entries = [f'{k}={v}'.encode() for k, v in self.full_env(env).items()]
        got = base.launch(shutil.which('bash'), 'bash', [str(base.OLD), *self.argv(sub)], entries, cwd=self.world.cwd,
                          during=during, timeout=300)
        got = base.normalize(got, True)
        if got.timed_out:
            raise AssertionError(f'旧版の {sub} が時間切れ')
        return got.code, got.stdout, got.stderr

    def trace(self, sub, env):
        """bash -x の (道具, 行, 引数, 取り直しから後か) の並び。取り直しから後は git の起動も入れる。取り直しの前の、後だけで
        地点にする道具は、何回目かを数えるために入れる(地点にしない)。"""
        path = self.root / 'trace'
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            subprocess.run([shutil.which('bash'), '-x', str(base.OLD), *self.argv(sub)],
                           env=dict(self.full_env(env), PS4='+${LINENO}: ', BASH_XTRACEFD='9'), cwd=str(self.world.cwd),
                           capture_output=True, stdin=subprocess.DEVNULL, timeout=300,
                           preexec_fn=lambda: os.dup2(fd, 9), close_fds=False)
        finally:
            os.close(fd)
        out, late = [], False
        for line in path.read_text(errors='replace').splitlines():
            m = re.match(r'^\++(\d+): (\S+)(.*)$', line)
            if not m:
                continue
            tool = os.path.basename(m.group(2))
            if tool == 'retake_elements':
                late = True
            elif tool in COMPARE_SIGNAL_TOOLS or late and tool == 'git':
                out.append((tool, int(m.group(1)), m.group(3), late))
        return out

    def rust(self, binary, sub, point, number, side):
        spec, out, err = (self.root / name for name in ('child.spec', 'child.out', 'child.err'))
        for path in (out, err):
            if path.exists():
                path.unlink()
        spec.write_text('\n'.join([point, str(int(number)), side, str(out), str(err), sub, str(self.world.cwd), self.state,
                                   self.man, self.snap]))
        done = subprocess.run([binary, '--exact', COMPARE_CHILD, '--nocapture', '--test-threads=1'],
                              env=dict(self.full_env(), S3IC_READER_CHILD=str(spec)), cwd=str(self.world.cwd), capture_output=True,
                              stdin=subprocess.DEVNULL, timeout=300)
        if not out.exists():
            raise AssertionError(f'Rust の子が動かない: {done.stdout[-500:]!r}')
        return done.returncode, out.read_bytes(), err.read_bytes()


def align_compare_points(trace_seq, rust_names):
    """旧版の道具の起動の並びを Rust の差し込み点(名前・何回目)へ対応づける(地点にしない起動は None)。パイプの find と
    sort、head と tr はそれぞれ 1 つの地点、snapshot のダイジェストの sha256sum のまとまりは 1 つの地点。取り直しから後は、
    git の起動も 1 つずつ突き合わせ、env は次の git の地点にする。どちらかが余れば失敗にする。"""
    # mkfifo は Rust だけにある地点(旧版は普通のパイプを使う。#596)
    rust, late = [], False
    for name in rust_names:
        late = late or name == 'mkdir:new'
        if not name.startswith('fail:') and name != 'mkfifo' and (late or not name.startswith('git:')):
            rust.append(name)
    out, counts, at = [], collections.Counter(), 0
    last, pair, digest, digest_line = None, '', False, None
    for tool, line, args, late in trace_seq:
        if own_folder(tool, args):
            out.append(None)
            continue
        if tool == 'git' or tool in COMPARE_LATE_TOOLS and not late:
            if tool == 'git' and late:
                if at >= len(rust) or not rust[at].startswith('git:'):
                    raise AssertionError(f'旧版の git({line} 行)に対応する Rust の差し込み点が無い: {rust[at:at + 3]}')
                counts[rust[at]] += 1
                at += 1
            out.append(None)
            continue
        if tool == pair:
            out.append(last)
            pair = ''
            continue
        if tool == 'sha256sum' and digest:
            if at < len(rust) and rust[at].startswith('sha256') and line != digest_line:
                digest = False
            else:
                out.append(last)
                continue
        digest = False
        if at >= len(rust) or not rust[at].startswith(COMPARE_POINT_CLASS[tool]) and not (
                tool == 'sha256sum' and rust[at] == 'snapshot-digest'):
            raise AssertionError(f'旧版の {tool}({line} 行)に対応する Rust の差し込み点が無い: {rust[at:at + 3]}')
        name = rust[at]
        at += 1
        counts[name] += 1
        last = (name, counts[name])
        pair = {'find-hooks': {'find': 'sort', 'sort': 'find'}, 'head-tr': {'head': 'tr', 'tr': 'head'}}.get(name, {}).get(tool, '')
        if name == 'snapshot-digest':
            digest, digest_line = True, line
        out.append(last)
    if at != len(rust):
        raise AssertionError(f'Rust の差し込み点が余った: {rust[at:at + 5]}')
    return out


def compare_fakes(root):
    fresh(Path(root) / 'fakes')
    for tool in COMPARE_SIGNAL_TOOLS:
        (Path(root) / 'fakes' / tool).mkdir()
        shutil.copy2(FAKEBIN / tool, Path(root) / 'fakes' / tool / tool)
    return {'PATH': fake_path(root, COMPARE_SIGNAL_TOOLS)}


def clear_fakes(root):
    for tool in COMPARE_SIGNAL_TOOLS:
        for name in ('count', 'calls', 'ready', 'release', 'block'):
            target = Path(root) / 'fakes' / tool / name
            if target.exists():
                target.unlink()


def compare_sites(held, root, sub, binary):
    """(道具, 行, 引数, 道具の何回目の起動, 取り直しから後か, Rust の地点, 何回目) を、起動の順に全部。"""
    env = compare_fakes(root)
    seq = held.trace(sub, env)
    log = Path(root) / 'points.log'
    if log.exists():
        log.unlink()
    held.outcome(0, b'', b'')
    held.rust(binary, sub, 'none', 0, f'log:{log}')
    held.outcome(0, b'', b'')
    points = align_compare_points(seq, log.read_text().splitlines())
    counts = collections.Counter()
    out = []
    for (tool, line, args, late), point in zip(seq, points):
        counts[tool] += 1
        if point is None:
            continue
        text = re.sub(r'\.work-[A-Za-z0-9]{6}', '.work-<name>', normalize_take_text(args.strip().encode(), [held.world.base]))
        text = text.replace(os.path.dirname(base.OLD), '<scripts>')
        out.append((tool, line, text, counts[tool], late, *point))
    return out


def compare_attempt(held, root, sub, tool, call, number, hold=False):
    """1 回流す。止まったと確かめて信号を送れた回だけ結果を返す。hold なら、止めている間に `.work-*` の中へ消せない
    物を置く(number が 0 なら信号は送らない)。"""
    clear_fakes(root)
    fakes = Path(root) / 'fakes' / tool
    (fakes / 'block').write_text(str(call))
    sent = [False]

    def during(process):
        deadline = time.monotonic() + 120
        while not (fakes / 'ready').exists():
            if process.poll() is not None or time.monotonic() > deadline:
                return
            time.sleep(0.005)
        if settled(process.pid, deadline):
            if hold:
                hold_work(held.state)
            if number:
                os.kill(process.pid, number)
            sent[0] = True
            time.sleep(0.2)
        (fakes / 'release').write_text('')
    code, out, err = held.old(sub, {'PATH': fake_path(root, COMPARE_SIGNAL_TOOLS)}, during)
    got = held.outcome(code, out, err)
    return got if sent[0] else None


def unsafe_end(sub, point, outcome):
    """信号で終わった結果の、守る性質: 終了値は必ず 20。終わりの片付けの rm の前の地点では、合格に見える行を出さない
    (片付けの rm の地点だけは、旧版どおり、結果の行を出した後に 20 で終わる)。"""
    out = [] if outcome['rc'] == 20 else [f'終了値が 20 でない: {outcome["rc"]}']
    if point != 'rm-work' and outcome['stdout']:
        out.append(f'途中で終わったのに stdout に書いた: {outcome["stdout"]}')
    if point == 'rm-work' and sub == 'compare' and 'RESULT=' not in outcome['stdout']:
        out.append('終わりの片付けの前に、結果の行が出ていない')
    return out


def measure_compare_site(root, build, scene, sub, layout, site, binary):
    """1 つの地点の 3 つの信号。"""
    held = Held(root, build, scene)
    compare_fakes(root)
    tool, line, args, call, late, point, occurrence = site
    records, problems = [], []
    for name, number in SIGNALS:
        want = held.outcome(*held.rust(binary, sub, f'{point}#{occurrence}', number, 'signal'))
        counts, items, runs, retries = collections.Counter(), {}, 0, 0
        while runs < REPEAT or (key_of(want) not in counts and runs < MAX_REPEAT):
            got = compare_attempt(held, root, sub, tool, call, number)
            if got is None:
                retries += 1
                if retries > 3 * MAX_REPEAT:
                    raise AssertionError(f'{layout} {sub} {tool} {line} 行: 止まったと確かめられない回が多すぎる')
                continue
            runs += 1
            counts[key_of(got)] += 1
            items[key_of(got)] = got
        if key_of(want) not in counts:
            problems.append(f'{layout} {sub} {scene} {tool} {line} 行 {name}: Rust の結果が旧版の {runs} 回の測定で出ない: '
                            f'{want} / 旧版 {list(items.values())}')
        outcomes = [dict(items[k], count=counts[k]) for k in sorted(counts)]
        problems += [f'{layout} {sub} {scene} {tool} {line} 行 {name}: {p}' for o in outcomes for p in unsafe_end(sub, point, o)]
        records.append({'layout': layout, 'sub': sub, 'scenario': scene, 'tool': tool, 'line': line, 'args': args, 'call': call,
                        'rust_point': point, 'occurrence': occurrence, 'signal': name, 'runs': runs,
                        'stable': len(outcomes) == 1, 'outcomes': outcomes})
    return records, problems


def hold_work(state):
    """`.work-*` の中に、rm が消せない物を置く(Rust の単体テストの hold_work と同じ形)。"""
    for name in os.listdir(state):
        if name.startswith('.work-'):
            place = Path(state) / name / 'zz'
            place.mkdir()
            (place / 'q').write_bytes(b'')
            place.chmod(0o500)


def held_sites(held, root, sub, middle, binary):
    """途中の地点と、終わりの rm の (道具, 道具の何回目の起動)。"""
    if sub != 'taskmd-diff':
        sites = compare_sites(held, root, sub, binary)
        return [next((s[0], s[3]) for s in sites if (s[5], s[6]) == (name, 1)) for name in (middle, 'rm-work')]
    seq = held.trace(sub, compare_fakes(root))       # 道具の並びが短いので、名前で決める(cmp と rm は 1 回ずつ)
    if [t for t, *_ in seq if t in ('cmp', 'rm')] != ['cmp', 'rm']:
        raise AssertionError(f'taskmd-diff の道具の並びが違う: {seq}')
    return [('cmp', 1), ('rm', 1)]


def measure_held_work(root, build, layout, binary):
    """旧版の 1 件ごとに REPEAT 回流し、結果が 1 つに決まることと、Rust が同じことを確かめる。"""
    records, problems = [], []
    for sub, scene, middle in HELD_WORK:
        place = fresh(Path(root) / 'held-work')
        held = Held(place, build, scene)
        first, last = held_sites(held, place, sub, middle, binary)
        for end, signals in HELD_ENDS:
            tool, call = last if end == 'exit' else first
            for name, number in signals:
                counts, runs = collections.Counter(), 0
                while runs < REPEAT:
                    got = compare_attempt(held, place, sub, tool, call, number, hold=True)
                    if got is None:
                        raise AssertionError(f'{sub} {end} {name}: 旧版が止まったと確かめられない')
                    counts[key_of(got)] += 1
                    runs += 1
                label = f'消せない .work({sub}・{end}・{name or "信号なし"})'
                if len(counts) != 1:
                    problems.append(f'{label}: 旧版の結果が揺れた: {dict(counts)}')
                point = 'rm-work' if end == 'exit' else middle if number else ''
                rust = held.outcome(*held.rust(binary, sub, point, number, f'hold:{middle}'))
                if rust != got:
                    problems.append(f'{label}: 旧版 {got} / Rust {rust}')
                records.append({'layout': layout, 'sub': sub, 'scenario': scene, 'end': end, 'signal': name,
                                'signal_number': int(number), 'tool': tool, 'call': call, 'hold': middle, 'point': point,
                                'runs': runs, 'outcome': got})
        base.make_writable(place)
    return records, problems


def compare_prepare(root):
    global FAKEBIN
    missing = base.baseline()
    if missing:
        raise AssertionError(f'基準の版と違う道具がある(測らない): {missing}')
    base.TOOLS = base.Tools(Path(root) / 'tools')
    FAKEBIN = fresh(Path(root) / 'fakebin-compare')
    source = FAKEBIN / 'fake.c'
    source.write_text(FAKE_C)
    for tool in COMPARE_SIGNAL_TOOLS:
        subprocess.run([base.compiler(), '-O1', f'-DTOOL="{tool}"', f'-DREAL="{os.path.realpath(shutil.which(tool))}"', '-o',
                        str(FAKEBIN / tool), str(source)], check=True, capture_output=True)


def measure_compare_signals(root, binary, jobs):
    take = take_module()
    work = []
    for layout, build in signal_layouts(take):
        lines = set()
        for sub, scene in COMPARE_SCENES:
            place = fresh(Path(root) / 'sites')
            held = Held(place, build, scene)
            started = False
            for site in compare_sites(held, place, sub, binary):
                # 旧版の行ごとに最初の 1 回。取り直しから後は、補助の関数の行が重なるので、場面と
                # Rust の地点の名前ごとに最初の 1 回を測る
                key = (sub, scene, site[0], site[5]) if site[4] else (sub, '', site[0], site[1])
                started = started or LATE_FROM.get(scene, site[5]) == site[5]
                if (started or not site[4]) and key not in lines:
                    lines.add(key)
                    work.append((build, scene, sub, layout, site))
            base.make_writable(place)
    print(f'S3I-C 測定: 信号の地点 {len(work)} 個', flush=True)

    def one(item):
        index, (build, scene, sub, layout, site) = item
        place = fresh(Path(root) / f'site-{index:04d}')
        try:
            return measure_compare_site(place, build, scene, sub, layout, site, binary)
        finally:
            base.make_writable(place)
            shutil.rmtree(place, ignore_errors=True)
    records, problems = [], []
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        for got, bad in pool.map(one, enumerate(work)):
            records += got
            problems += bad
    return {'schema': 1, 'base_versions': {'bash': '5.2.21', 'git': '2.43.0', 'coreutils': '9.4'}, 'repeat': REPEAT,
            'max_repeat': MAX_REPEAT, 'signals': records}, problems


def loud_open(held, place, sub, how, errno_value):
    """旧版が、失敗の文(行 386)を出す最初の回の open だけを失敗させる環境。"""
    source, library, count = place / 'nth.c', place / 'nth.so', place / 'nth.count'
    source.write_text(NTH_OPEN_C)
    subprocess.run([base.compiler(), '-shared', '-fPIC', '-O1', '-o', str(library), str(source), '-ldl'], check=True)
    for nth in range(1, 30):
        env = {'LD_PRELOAD': str(library), 'S3IB_NTH_PATH': how[1].partition(':')[2], 'S3IB_NTH': str(nth), 'S3IB_NTH_COMM': how[2],
               'S3IB_NTH_MODE': 'read', 'S3IB_NTH_FILE': str(count), 'S3IB_NTH_ERRNO': str(errno_value)}
        count.unlink(missing_ok=True)
        got = held.outcome(*held.old(sub, env))
        count.unlink(missing_ok=True)
        if ' line 386: ' in got['stderr']:
            return env
    raise AssertionError(f'{sub}: 行 386 の文を出す open が無い')


def measure_compare_faults(root, binary):
    take = take_module()
    library = build_preload(root)
    layouts = signal_layouts(take)
    records, problems = [], []
    for (layout, build), (name, sub, scene, how, point, errno_value) in [
            *((layouts[0], fault) for fault in COMPARE_FAULTS), *((layouts[1], fault) for fault in COMPARE_CONTEXT_FAULTS)]:
        place = fresh(Path(root) / 'fault')
        held = Held(place, build, scene)
        env = {}
        if how[1].startswith('loud-open:'):
            env = loud_open(held, place, sub, how, errno_value)
        elif how[0] == 'preload':
            env = {'LD_PRELOAD': str(library), 'S3IA_FAIL': f'{how[1]}:{errno_value}', 'S3IA_FAIL_COMM': how[2]}
        else:
            wanted, _, number = how[1].partition('#')
            site = next(s for s in compare_sites(held, place, sub, binary) if (s[5], s[6]) == (wanted, int(number or 1)))
            fakes = fresh(place / 'fail')
            target = fakes / site[0]
            # パイプラインでは同じ道具が同時に動くので、数えるのを排他にする。補助(diff-snapshot.sh)の中の起動は、FAKE_C と同じく数えない
            target.write_text(f'#!/bin/sh\ncase "$("{shutil.which("tr")}" "\\0" " " <"/proc/$PPID/cmdline")" in *"/diff-snapshot.sh --git-env "*) '
                              f'exec "{shutil.which(site[0])}" "$@" ;; esac\n'
                              f'exec 9>"{fakes}/lock"; "{shutil.which("flock")}" 9\n'
                              f'n=$("{shutil.which("cat")}" "{fakes}/n" 2>/dev/null || echo 0); n=$((n + 1)); echo "$n" > "{fakes}/n"; exec 9>&-\n'
                              f'[ "$n" -eq {site[3]} ] && exit 1\nexec "{shutil.which(site[0])}" "$@"\n')
            target.chmod(0o755)
            env = {'PATH': f'{fakes}:{os.environ.get("PATH", "")}'}
        got = held.outcome(*held.old(sub, env))
        record = {'fault': name, 'layout': layout, 'sub': sub, 'scenario': scene, 'old': ':'.join(how), 'point': point,
                  'errno': errno_value, 'outcome': got}
        records.append(record)
        if point:
            rust = held.outcome(*held.rust(binary, sub, point, errno_value, ''))
            if rust != got:
                problems.append(f'{name}({sub}): 旧版 {got} / Rust {rust}')
        base.make_writable(place)
    layout, build = layouts[0]
    held_work, bad = measure_held_work(root, build, layout, binary)
    problems += bad
    roots = []
    for pair in ROOT_PAIRS:
        held = Held(fresh(Path(root) / 'fault'), build, 'same')
        path = Path(held.state) / 'snapshot/config-contexts.txt'
        path.write_bytes(re.sub(rb'^root\t[^\t]*\t', b'root\t' + pair.encode() + b'\t', path.read_bytes(), count=1, flags=re.M))
        held.snap = base.snapshot_digest(held.state)
        for sub in ('config-check', 'compare'):
            roots.append({'pair': pair, 'sub': sub, 'outcome': held.outcome(*held.old(sub))})
    return {'schema': 1, 'base_versions': {'bash': '5.2.21', 'git': '2.43.0', 'coreutils': '9.4'}, 'faults': records,
            'held_work': held_work, 'roots': roots}, problems


def check_compare_signals(fixed, data):
    def key(r):
        return r['layout'], r['sub'], r['scenario'], r['tool'], r['line'], r['rust_point'], r['occurrence'], r['signal']
    # 照合と取り直しで、同じ行の同じ地点を 1 回ずつ測る物がある(find-hooks など)。何回目かも名前に入れる
    old, new = {key(r): r for r in fixed['signals']}, {key(r): r for r in data['signals']}
    if len(old) != len(fixed['signals']) or len(new) != len(data['signals']):
        raise AssertionError('同じ名前の地点が 2 つある')
    problems = ['測った地点の集合が違う'] if set(old) != set(new) else []
    for name in sorted(set(old) & set(new)):
        a, b = old[name], new[name]
        # 記録のダイジェストは、まとめの sha256sum と、ファイルごとの sha256sum がパイプラインで同時に動く。何回目の
        # 起動になるかは競合で変わるので、この地点だけは回数を照らさない(Rust の地点と結果は照らす)。
        fields = ('rust_point', 'occurrence') if a['rust_point'] == 'snapshot-digest' else ('call', 'rust_point', 'occurrence')
        if [a[f] for f in fields] != [b[f] for f in fields]:
            problems.append(f'{name}: 地点が違う: 固定 {[a[f] for f in fields]} / 今 {[b[f] for f in fields]}')
        now = [plain(o) for o in b['outcomes']]
        if a['stable'] and plain(a['outcomes'][0]) not in now:
            problems.append(f'{name}: 揺れない地点の固定期待の結果が、今の測定に出ない')
    return problems


def main_compare(args, started):
    if not args.rust_test_binary:
        raise ValueError('--rust-test-binary が要る')
    root = base.work_root()
    binary = os.path.realpath(args.rust_test_binary)
    try:
        compare_prepare(root)
        faults, problems = measure_compare_faults(root, binary)
        signals = None
        if not args.faults_only:
            signals, bad = measure_compare_signals(root, binary, args.jobs)
            problems += bad
    finally:
        base.make_writable(root)
        shutil.rmtree(root, ignore_errors=True)
    if args.write_compare:
        out = Path(args.write_compare)
        out.mkdir(parents=True, exist_ok=True)
        for name, data in ((COMPARE_EXPECTED.name, faults), (COMPARE_SIGNAL_EXPECTED.name, signals)):
            if data is not None:
                (out / name).write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    else:
        if json.loads(COMPARE_EXPECTED.read_text(encoding='utf-8')) != faults:
            problems.append('道具の失敗か、消せない .work か、root の行の結果が固定期待と違う')
        if signals is not None:
            problems += check_compare_signals(json.loads(COMPARE_SIGNAL_EXPECTED.read_text(encoding='utf-8')), signals)
    for problem in problems:
        print(f'S3I-C 測定: 不合格: {problem}', file=sys.stderr)
    count = len(signals['signals']) if signals else 0
    unstable = sum(not r['stable'] for r in signals['signals']) if signals else 0
    print(f'S3I-C 測定: 道具の失敗 {len(faults["faults"])} 件・消せない .work {len(faults["held_work"])} 件・root の行 {len(faults["roots"])} 件・信号 {count} 件(揺れた {unstable} 件)・'
          f'問題 {len(problems)} 件・{time.monotonic() - started:.0f} 秒')
    if problems:
        return 1
    return 3 if args.faults_only else 0


def rules_of(path):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    return data['points']


def main(argv=None):
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--write')
    group.add_argument('--write-take', help='S3I-B: take の故障の固定期待を書く')
    group.add_argument('--check-take', nargs='?', const=str(TAKE_EXPECTED),
                       help='S3I-B: take の故障を旧版で測り直して固定期待と照らす')
    group.add_argument('--write-take-signals', help='S3I-B: take の道具の地点の信号の固定期待を書く')
    group.add_argument('--check-take-signals', nargs='?', const=str(TAKE_SIGNAL_EXPECTED),
                       help='S3I-B: take の道具の地点の信号を測り直して固定期待と照らす')
    parser.add_argument('--rust-test-binary', help='S3I-B: take の信号の測定で使う Rust の単体テストの実行物'
                        '(cargo test --example implement_guard_contract --no-run の出力)')
    group.add_argument('--write-compare', metavar='フォルダ', help='S3I-C: config-check と compare の道具の失敗と信号の固定期待を書く')
    group.add_argument('--check-compare', action='store_true', help='S3I-C: 同じ物を旧版で測り直して固定期待と照らす')
    parser.add_argument('--faults-only', action='store_true', help='S3I-C: 開発用。信号を測らない(終了値 3)')
    parser.add_argument('--jobs', type=int, default=COMPARE_JOBS, help='S3I-C: 同時に測る地点の数')
    group.add_argument('--estimate-take-signals', action='store_true',
                       help='S3I-B: take の道具の地点の数と、信号の測定の時間の見積もりを出す')
    group.add_argument('--check', nargs='?', const=str(HERE / 'implement_guard_fixtures' / 'expected_old.json'),
                       help='固定期待(省くと native/ci/implement_guard_fixtures/expected_old.json)')
    parser.add_argument('--rules', help='--write のとき: Rust の単体テストが書き出した規則の 2 通り')
    parser.add_argument('--out', help='--check のとき: 測り直した結果を書く(照らしの記録)')
    args = parser.parse_args(argv)
    if sys.version_info[:2] != (3, 10) or os.geteuid() == 0:
        raise ValueError('Python 3.10 系・root 以外で流してください')
    if args.write and not args.rules:
        raise ValueError('--write には --rules が要る')
    base.check_sources()
    started = time.monotonic()
    if args.write_compare or args.check_compare:
        return main_compare(args, started)
    if args.write_take or args.check_take or args.estimate_take_signals:
        return main_take(args, started)
    if args.write_take_signals or args.check_take_signals:
        return main_take_signals(args, started)
    if args.write:
        rules = rules_of(args.rules)
    else:
        fixed = json.loads(Path(args.check).read_text(encoding='utf-8'))
        rules = {f"{r['scenario']}\t{r['call']}\t{r['signal']}": r['rule'] for r in fixed['signals'] if 'rule' in r}
    root = base.work_root()
    try:
        data, problems = measure(root, rules)
    finally:
        base.make_writable(root)
        shutil.rmtree(root, ignore_errors=True)
    seconds = time.monotonic() - started
    unstable = sum(1 for r in data['signals'] if not r['stable'])
    runs = sum(r['runs'] for r in data['signals'])
    if args.write:
        text = json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + '\n'
        Path(args.write).write_text(text, encoding='utf-8')
        print(f'S3I-A 測定: 信号 {len(data["signals"])} 地点(揺れた {unstable} 地点・旧版を流した {runs} 回)・'
              f'故障 {len(data["faults"])} 件・未測定 {len(data["unmeasured"])} 件・{seconds:.0f} 秒')
    else:
        if args.out:
            Path(args.out).write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + '\n',
                                      encoding='utf-8')
        notes = []
        problems += compare_measurement(fixed, data, notes)
        for note in notes:
            print(f'S3I-A 測定: 記録: {note}')
    if problems:
        for problem in problems:
            print(f'S3I-A 測定: 不合格: {problem}', file=sys.stderr)
        print('S3I-A 測定: 止まって Issue に書く(旧版の測定が規則か固定期待と合わない)', file=sys.stderr)
        return 1
    if args.check:
        print(f'S3I-A 測定: 固定期待と一致した(信号 {len(data["signals"])} 地点・揺れた {unstable} 地点・'
              f'旧版を流した {runs} 回・{seconds:.0f} 秒)')
    return 0


def main_take(args, started):
    missing = base.baseline()
    if missing:
        raise AssertionError(f'基準の版と違う道具がある(測らない): {missing}')
    root = base.work_root()
    try:
        if args.estimate_take_signals:
            counts = estimate_take_signals(root)
            for label, (total, tools, seconds, sites) in counts.items():
                runs = total * len(SIGNALS) * REPEAT
                reduced = sites * len(SIGNALS) * REPEAT
                print(f'S3I-B 測定: 道具の地点の見積もり({label}): 道具の起動 {total} 回 {tools}・1 回 {seconds:.1f} 秒・'
                      f'信号 3 種 × {REPEAT} 回で {runs} 回・約 {runs * seconds / 60:.0f} 分。旧版の行ごとに最初の 1 回'
                      f'だけにすると {sites} 地点・{reduced} 回・約 {reduced * seconds / 60:.0f} 分')
            return 0
        data = measure_take_faults(root)
        data['records'] = measure_take_records(root)
        data['bounded'] = measure_take_bounded(root)
        data['selector'] = measure_take_selector(root)
    finally:
        base.make_writable(root)
        shutil.rmtree(root, ignore_errors=True)
    seconds = time.monotonic() - started
    if args.write_take:
        Path(args.write_take).write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + '\n',
                                         encoding='utf-8')
        print(f'S3I-B 測定: take の故障 {len(data["faults"])} 件・記録の配置 {len(data["records"])} 件・'
              f'未測定 {len(data["unmeasured"])} 件・{seconds:.0f} 秒')
        return 0
    fixed = json.loads(Path(args.check_take).read_text(encoding='utf-8'))
    problems = [f'{a["fault"]}: 固定期待 {a} / 今 {b}' for a, b in zip(fixed['faults'], data['faults']) if a != b]
    problems += [f'記録 {a["layout"]}: 固定期待と違う' for a, b in zip(fixed.get('records', []), data['records']) if a != b]
    if fixed.get('selector') != data['selector']:
        problems.append('selector のコピーの木が固定期待と違う')
    if fixed.get('bounded') != data['bounded']:
        problems.append(f'上限つきの読み取りの境目が固定期待と違う: {data["bounded"]}')
    if len(fixed['faults']) != len(data['faults']):
        problems.append(f'件数が違う: 固定 {len(fixed["faults"])} / 今 {len(data["faults"])}')
    for problem in problems:
        print(f'S3I-B 測定: 不合格: {problem}', file=sys.stderr)
    if problems:
        return 1
    print(f'S3I-B 測定: take の故障の固定期待と一致した({len(data["faults"])} 件・{seconds:.0f} 秒)')
    return 0


def main_take_signals(args, started):
    if not args.rust_test_binary:
        raise ValueError('--rust-test-binary が要る')
    missing = base.baseline()
    if missing:
        raise AssertionError(f'基準の版と違う道具がある(測らない): {missing}')
    root = base.work_root()
    try:
        base.TOOLS = base.Tools(Path(root) / 'tools')
        data, problems = measure_take_signals(root, os.path.realpath(args.rust_test_binary))
    finally:
        base.make_writable(root)
        shutil.rmtree(root, ignore_errors=True)
    seconds = time.monotonic() - started
    runs = sum(r['runs'] for r in data['signals'])
    unstable = sum(1 for r in data['signals'] if not r['stable'])
    if args.check_take_signals:
        fixed = json.loads(Path(args.check_take_signals).read_text(encoding='utf-8'))
        old = {(r['layout'], r['tool'], r['line'], r['signal']): r for r in fixed['signals']}
        new = {(r['layout'], r['tool'], r['line'], r['signal']): r for r in data['signals']}
        if set(old) != set(new):
            problems.append('測った地点の集合が違う')
        for key in sorted(set(old) & set(new)):
            a, b = old[key], new[key]
            if (a['call'], a['rust_point'], a['occurrence']) != (b['call'], b['rust_point'], b['occurrence']):
                problems.append(f'{key}: 地点が違う')
            seen = [plain(o) for o in a['outcomes']]
            if a['stable'] and seen[0] not in [plain(o) for o in b['outcomes']]:
                problems.append(f'{key}: 揺れない地点の固定期待の結果が、今の測定に出ない')
    else:
        Path(args.write_take_signals).write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + '\n',
                                                 encoding='utf-8')
    for problem in problems:
        print(f'S3I-B 測定: 不合格: {problem}', file=sys.stderr)
    print(f'S3I-B 測定: take の道具の地点の信号 {len(data["signals"])} 件(揺れた {unstable} 件・旧版を流した {runs} 回)・'
          f'{seconds:.0f} 秒')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
