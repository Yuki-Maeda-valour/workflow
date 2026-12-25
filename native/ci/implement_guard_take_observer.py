#!/usr/bin/env python3
"""S3I-B: git と cp の起動の観測器(C で組む小さな実行物)。

- 観測器は、記録してから本物の git か cp を、同じ argv と環境で exec する。PATH の先頭のフォルダに
  `git` と `cp` の名前で置く(R4R の `check_r4r.py` の `make_stub` と同じく C で組む)。
- 記録する物: argv0・argv・環境の並び(生のバイト)・exec されたパス・cwd・fd 0〜255 の種類と flags
  (`F_GETFL`)と位置(`lseek` の `SEEK_CUR`)と指す先・信号の止め・無視・処理・RLIMIT・umask・
  プロセスグループ・セッション・親の pid。
- 設定はファイルで渡す(環境変数を足すと、子の環境の比べ方が乱れる)。置き場のフォルダは組む時に
  埋め込む。`<置き場>/stop` に、止める回の番号(全部の起動を通した 1 からの番号)を 1 行に 1 つ書くと、
  その回では `<置き場>/stopped-<番号>` に pid を書いてから、`<置き場>/release-<番号>` が出来るまで待つ。
- 記録は `<置き場>/log/<番号>` に 1 回 1 ファイル。番号は `<置き場>/counter` を flock して数える。
"""
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

C_SOURCE = r'''/* S3I-B の観測器。OBS_DIR・OBS_TOOL・OBS_REAL は組む時に -D で渡す。 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <time.h>
#include <unistd.h>
#ifdef __APPLE__
#include <mach-o/dyld.h>
#include <sys/param.h>
#endif

extern char **environ;

static char buf[1 << 20];
static size_t used;

static void put(const char *s) {
    size_t n = strlen(s);
    if (used + n < sizeof buf) { memcpy(buf + used, s, n); used += n; }
}
static void puthex(const unsigned char *s, size_t n) {
    static const char digits[] = "0123456789abcdef";
    for (size_t i = 0; i < n && used + 2 < sizeof buf; i++) {
        buf[used++] = digits[s[i] >> 4];
        buf[used++] = digits[s[i] & 15];
    }
}
static void putnum(long long v) { char t[32]; snprintf(t, sizeof t, "%lld", v); put(t); }
static void putline(const char *key, const char *value, size_t n) {
    put(key); put("\t"); puthex((const unsigned char *)value, n); put("\n");
}

static const char *kind_of(mode_t m) {
    if (S_ISREG(m)) return "file";
    if (S_ISDIR(m)) return "dir";
    if (S_ISFIFO(m)) return "fifo";
    if (S_ISCHR(m)) return "chr";
    if (S_ISSOCK(m)) return "sock";
    if (S_ISLNK(m)) return "link";
    if (S_ISBLK(m)) return "blk";
    return "other";
}

static long next_seq(void) {
    int fd = open(OBS_DIR "/counter", O_RDWR | O_CREAT | O_CLOEXEC, 0600);
    if (fd < 0) return -1;
    if (flock(fd, LOCK_EX) != 0) { close(fd); return -1; }
    char t[32] = {0};
    ssize_t n = pread(fd, t, sizeof t - 1, 0);
    long seq = (n > 0) ? strtol(t, NULL, 10) : 0;
    seq += 1;
    int m = snprintf(t, sizeof t, "%ld\n", seq);
    if (ftruncate(fd, 0) != 0 || pwrite(fd, t, (size_t)m, 0) != m) seq = -1;
    flock(fd, LOCK_UN);
    close(fd);
    return seq;
}

static int should_stop(long seq) {
    int fd = open(OBS_DIR "/stop", O_RDONLY | O_CLOEXEC);
    if (fd < 0) return 0;
    char t[4096];
    ssize_t n = read(fd, t, sizeof t - 1);
    close(fd);
    if (n <= 0) return 0;
    t[n] = 0;
    char *p = t;
    while (*p) {
        char *e;
        long v = strtol(p, &e, 10);
        if (e == p) { p++; continue; }
        if (v == seq) return 1;
        p = e;
    }
    return 0;
}

int main(int argc, char **argv) {
    long seq = next_seq();
    put("seq\t"); putnum(seq); put("\n");
    put("tool\t" OBS_TOOL "\n");
    put("pid\t"); putnum(getpid()); put("\n");
    put("ppid\t"); putnum(getppid()); put("\n");
    put("pgid\t"); putnum(getpgrp()); put("\n");
    put("sid\t"); putnum(getsid(0)); put("\n");
    {
        mode_t old = umask(0);
        umask(old);
        char t[16]; snprintf(t, sizeof t, "%04o", (unsigned)old); put("umask\t"); put(t); put("\n");
    }
    {
        char exe[4096];
        ssize_t n = -1;
#ifdef __APPLE__
        uint32_t size = sizeof exe;
        if (_NSGetExecutablePath(exe, &size) == 0) n = (ssize_t)strlen(exe);
#else
        n = readlink("/proc/self/exe", exe, sizeof exe);
#endif
        if (n >= 0) putline("exe", exe, (size_t)n);
    }
    for (int i = 0; i < argc; i++) putline("argv", argv[i], strlen(argv[i]));
    for (char **e = environ; *e; e++) putline("env", *e, strlen(*e));
    {
        char cwd[4096];
        if (getcwd(cwd, sizeof cwd)) putline("cwd", cwd, strlen(cwd));
        else { put("cwd-error\t"); putnum(errno); put("\n"); }
    }
    for (int fd = 0; fd < 256; fd++) {
        int fdflags = fcntl(fd, F_GETFD);
        if (fdflags < 0) continue;
        int flags = fcntl(fd, F_GETFL);
        struct stat st;
        const char *kind = fstat(fd, &st) == 0 ? kind_of(st.st_mode) : "unknown";
        off_t pos = lseek(fd, 0, SEEK_CUR);
        char target[4096];
        ssize_t n = -1;
#ifdef __APPLE__
        if (fcntl(fd, F_GETPATH, target) != -1) n = (ssize_t)strlen(target);
#else
        char link[64];
        snprintf(link, sizeof link, "/proc/self/fd/%d", fd);
        n = readlink(link, target, sizeof target);
#endif
        put("fd\t"); putnum(fd); put("\t"); put(kind); put("\t");
        { char t[16]; snprintf(t, sizeof t, "%o", (unsigned)flags); put(t); }
        put("\t");
        if (pos < 0) put("-"); else putnum((long long)pos);
        put("\t");
        if (n >= 0) puthex((const unsigned char *)target, (size_t)n); else put("-");
        put("\n");
    }
    {
        sigset_t blocked;
        sigprocmask(SIG_BLOCK, NULL, &blocked);
        put("sigblk\t");
        int first = 1;
        for (int s = 1; s < NSIG; s++) {
            if (sigismember(&blocked, s) == 1) { if (!first) put(","); putnum(s); first = 0; }
        }
        put("\n");
        put("sigign\t");
        first = 1;
        for (int s = 1; s < NSIG; s++) {
            struct sigaction sa;
            if (sigaction(s, NULL, &sa) == 0 && sa.sa_handler == SIG_IGN) {
                if (!first) put(","); putnum(s); first = 0;
            }
        }
        put("\n");
        put("sigcgt\t");
        first = 1;
        for (int s = 1; s < NSIG; s++) {
            struct sigaction sa;
            if (sigaction(s, NULL, &sa) == 0 && sa.sa_handler != SIG_IGN && sa.sa_handler != SIG_DFL) {
                if (!first) put(","); putnum(s); first = 0;
            }
        }
        put("\n");
    }
    {
        static const struct { const char *name; int resource; } limits[] = {
            {"fsize", RLIMIT_FSIZE}, {"nofile", RLIMIT_NOFILE}, {"core", RLIMIT_CORE},
            {"stack", RLIMIT_STACK}, {"cpu", RLIMIT_CPU}, {"data", RLIMIT_DATA},
        };
        for (size_t i = 0; i < sizeof limits / sizeof limits[0]; i++) {
            struct rlimit r;
            if (getrlimit(limits[i].resource, &r) == 0) {
                put("rlimit\t"); put(limits[i].name); put("\t");
                if (r.rlim_cur == RLIM_INFINITY) put("inf"); else putnum((long long)r.rlim_cur);
                put("\t");
                if (r.rlim_max == RLIM_INFINITY) put("inf"); else putnum((long long)r.rlim_max);
                put("\n");
            }
        }
    }
    {
        char path[4096];
        snprintf(path, sizeof path, OBS_DIR "/log/%ld", seq);
        char tmp[4200];
        snprintf(tmp, sizeof tmp, "%s.part", path);
        int fd = open(tmp, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0600);
        if (fd >= 0) {
            size_t done = 0;
            while (done < used) {
                ssize_t n = write(fd, buf + done, used - done);
                if (n <= 0) { if (n < 0 && errno == EINTR) continue; break; }
                done += (size_t)n;
            }
            close(fd);
            rename(tmp, path);
        }
    }
    if (should_stop(seq)) {
        char path[4096], release[4096];
        snprintf(path, sizeof path, OBS_DIR "/stopped-%ld", seq);
        snprintf(release, sizeof release, OBS_DIR "/release-%ld", seq);
        int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0600);
        if (fd >= 0) {
            char t[32];
            int m = snprintf(t, sizeof t, "%ld\n", (long)getpid());
            if (write(fd, t, (size_t)m) != m) { /* 印の中身は確かめに使わない */ }
            close(fd);
        }
        /* 解放を待つ期限(OBS_RELEASE_WAIT 秒。比較器が落ちて解放を書かなくても残らない)。期限を過ぎたら、本物を
           起動せずに失敗で終わる(終了値 125。比較器は時間切れとして失敗にする)。 */
        struct timespec start;
        clock_gettime(CLOCK_MONOTONIC, &start);
        for (;;) {
            struct stat st;
            if (stat(release, &st) == 0) break;
            struct timespec now;
            clock_gettime(CLOCK_MONOTONIC, &now);
            long long waited = (long long)(now.tv_sec - start.tv_sec) * 1000000000LL + (now.tv_nsec - start.tv_nsec);
            if (waited >= (long long)OBS_RELEASE_WAIT * 1000000000LL) {
                static const char late[] = "observer: release timed out\n";
                if (write(2, late, sizeof late - 1) < 0) { /* 何もしない */ }
                _exit(125);
            }
            struct timespec ts = {0, 5 * 1000 * 1000};
            nanosleep(&ts, NULL);
        }
    }
    execve(OBS_REAL, argv, environ);
    {
        static const char msg[] = "observer: exec failed\n";
        if (write(2, msg, sizeof msg - 1) < 0) { /* 何もしない */ }
    }
    return 127;
}
'''


class ObserverError(AssertionError):
    """観測器を組めない・記録の形が違う。"""


def c_string(value):
    text = os.fsencode(value)
    out = '"'
    for byte in text:
        if byte in (0x22, 0x5c):
            out += '\\' + chr(byte)
        elif 0x20 <= byte < 0x7f:
            out += chr(byte)
        else:
            out += '\\%03o' % byte
    return out + '"'


# 止めた起動が解放を待つ期限(秒)。比較器の 1 件の時間切れ(take は 120 秒)より長くする。
RELEASE_WAIT = 300


def compiler():
    found = shutil.which('cc')
    if found is None:
        raise ObserverError('C コンパイラ cc が無い(観測器を組めない)')
    return found


def real_tool(name, path=None):
    """観測器が exec する本物の道具(観測器の置き場のほかの PATH から探す)。"""
    found = shutil.which(name, path=path)
    if found is None:
        raise ObserverError(f'{name} が PATH に無い')
    return os.path.realpath(found)


class Observer:
    """PATH の先頭に置く観測器の一式。"""

    def __init__(self, directory, tools=('git', 'cp'), real=None, release_wait=RELEASE_WAIT):
        self.dir = Path(directory)
        self.bin = self.dir / 'bin'
        self.log = self.dir / 'log'
        self.bin.mkdir(parents=True, exist_ok=True)
        self.log.mkdir(exist_ok=True)
        self.tools = tuple(tools)
        real = dict(real or {})
        source = self.dir / 'observer.c'
        source.write_text(C_SOURCE)
        for tool in self.tools:
            target = real.get(tool) or real_tool(tool)
            out = self.bin / tool
            built = subprocess.run(
                [compiler(), '-O1', '-o', str(out), f'-DOBS_DIR={c_string(str(self.dir))}',
                 f'-DOBS_TOOL={c_string(tool)}', f'-DOBS_REAL={c_string(target)}',
                 f'-DOBS_RELEASE_WAIT={int(release_wait)}', str(source)],
                capture_output=True)
            if built.returncode:
                raise ObserverError(f'観測器({tool})を組めない: ' + built.stderr.decode(errors='replace'))
            out.chmod(0o755)
        self.reset()

    def reset(self):
        """記録・番号・止める回・印を消す(組んだ実行物は残す)。"""
        for path in list(self.log.iterdir()):
            path.unlink()
        for name in ('counter', 'stop'):
            with_path = self.dir / name
            if with_path.exists():
                with_path.unlink()
        for path in self.dir.iterdir():
            if path.name.startswith(('stopped-', 'release-')):
                path.unlink()

    def path_with(self, rest):
        """観測器を先頭に置いた PATH。"""
        return str(self.bin) + (':' + rest if rest else '')

    def stop_at(self, *numbers):
        (self.dir / 'stop').write_text(''.join(f'{n}\n' for n in numbers))

    def stopped(self, number):
        marker = self.dir / f'stopped-{number}'
        if not marker.exists():
            return None
        text = marker.read_text().strip()
        return int(text) if text.isdigit() else None

    def wait_stopped(self, number, timeout=60.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            pid = self.stopped(number)
            if pid is not None:
                return pid
            time.sleep(0.005)
        raise ObserverError(f'観測器が {timeout} 秒の間に {number} 回目で止まらなかった')

    def release(self, number):
        (self.dir / f'release-{number}').write_text('')

    def records(self):
        found = []
        for path in self.log.iterdir():
            if path.name.endswith('.part'):
                continue
            found.append(parse(path.read_bytes()))
        found.sort(key=lambda r: r['seq'])
        return found


def unhex(value):
    return bytes.fromhex(value) if value != '-' else None


def parse(data):
    """観測器の 1 回の記録 → dict。"""
    record = {'argv': [], 'env': [], 'fds': {}, 'rlimit': {}}
    for line in data.decode('ascii').splitlines():
        key, _, value = line.partition('\t')
        if key == 'seq':
            record['seq'] = int(value)
        elif key in ('tool',):
            record[key] = value
        elif key in ('pid', 'ppid', 'pgid', 'sid'):
            record[key] = int(value)
        elif key == 'umask':
            record['umask'] = int(value, 8)
        elif key in ('exe', 'cwd'):
            record[key] = unhex(value)
        elif key == 'cwd-error':
            record['cwd'] = ('error', int(value))
        elif key == 'argv':
            record['argv'].append(unhex(value) or b'')
        elif key == 'env':
            record['env'].append(unhex(value) or b'')
        elif key == 'fd':
            fd, kind, flags, pos, target = value.split('\t')
            record['fds'][int(fd)] = {'kind': kind, 'flags': int(flags, 8),
                                      'pos': None if pos == '-' else int(pos), 'target': unhex(target)}
        elif key in ('sigblk', 'sigign', 'sigcgt'):
            record[key] = tuple(int(part) for part in value.split(',') if part)
        elif key == 'rlimit':
            name, cur, cap = value.split('\t')
            record['rlimit'][name] = (cur, cap)
        else:
            raise ObserverError(f'観測器の記録の形が違う: {key!r}')
    if 'seq' not in record or 'tool' not in record:
        raise ObserverError('観測器の記録に番号か道具の名前が無い')
    return record


def env_map(record):
    """環境の並び → {名前: 値}(同じ名前は後の値。名前の無い項目は捨てる)。"""
    out = {}
    for entry in record['env']:
        name, eq, value = entry.partition(b'=')
        if eq and name:
            out[name] = value
    return out


SELF_TEST_SCRIPT = r'''
set -eu
exec 3<"$1"
while IFS= read -r -d '' f <&3; do
  git --version >/dev/null
done
exec 3<&-
'''


def self_test(base):
    """観測器の自己検査: fd 3 を開いた bash のループから起動した記録が実際の値と合い、止めと解放が期限内に
    動く。合わなければ ObserverError。"""
    base = Path(base)
    obs = Observer(base / 'observer', tools=('git',))
    data = base / 'list.z'
    data.write_bytes(b'one\0two\0')
    env = {'PATH': obs.path_with(os.environ.get('PATH', '')), 'LC_ALL': 'C', 'OBSERVER_PROBE': 'x'}
    done = subprocess.run(['bash', '-c', SELF_TEST_SCRIPT, 'bash', str(data)], env=env, cwd=str(base),
                          stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    if done.returncode:
        raise ObserverError('自己検査の bash が失敗した: ' + done.stderr.decode(errors='replace'))
    records = obs.records()
    if [r['seq'] for r in records] != [1, 2]:
        raise ObserverError(f'自己検査の記録の数が違う: {[r["seq"] for r in records]}')
    for index, record in enumerate(records):
        fd3 = record['fds'].get(3)
        expected = (4, 8)[index]
        if fd3 is None or fd3['kind'] != 'file' or fd3['pos'] != expected or fd3['flags'] & 3 != os.O_RDONLY:
            raise ObserverError(f'自己検査の fd 3 が実際の値と合わない: {fd3}')
        if fd3['target'] is not None and sys.platform.startswith('linux') and fd3['target'] != os.fsencode(data):
            raise ObserverError(f'自己検査の fd 3 の指す先が違う: {fd3["target"]!r}')
        if record['argv'] != [b'git', b'--version']:
            raise ObserverError(f'自己検査の argv が違う: {record["argv"]!r}')
        if env_map(record).get(b'OBSERVER_PROBE') != b'x':
            raise ObserverError('自己検査の環境が違う')
        if record['exe'] is not None and os.path.realpath(record['exe']) != os.fsencode(os.path.realpath(obs.bin / 'git')):
            raise ObserverError(f'自己検査の exec されたパスが違う: {record["exe"]!r}')
    # 止めと解放。
    obs.reset()
    obs.stop_at(1)
    started = time.monotonic()
    child = subprocess.Popen(['git', '--version'], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE)
    try:
        pid = obs.wait_stopped(1, timeout=30)
        if pid != child.pid:
            raise ObserverError('止まった印の pid が子と違う')
        if child.poll() is not None:
            raise ObserverError('止める回で子が待たずに終わった')
        obs.release(1)
        out, _ = child.communicate(timeout=30)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()
    if child.returncode != 0 or not out.startswith(b'git version'):
        raise ObserverError('解放した後の子が本物の git の結果を返さない')
    if time.monotonic() - started > 30:
        raise ObserverError('止めと解放が期限内に動かない')
    return len(records)


def main(argv):
    import tempfile
    with tempfile.TemporaryDirectory(prefix='take-observer-') as base:
        count = self_test(base)
    print(f'観測器の自己検査: 合格({count} 件の起動を記録した)')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
