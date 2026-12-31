#!/usr/bin/env python3
"""R4D-2b(#541): 診断の子の監督・一時フォルダと道具の確かめ・後始末・応答の送出の、旧版と Rust の比較器。

製品の入口ではない。Rust の検査 native/crates/cli/tests/diagnostic_supervise.rs が `--r4d2b-compare` で起動する。

使い方:
  --native <Rust の駆動役のパス> [--only <組か条件の名前の始まり>]
      自己検査(test_diagnostic_supervise.py)を流した後、1 つの条件ごとに、旧版と Rust の駆動役を別のプロセスで
      起動して結果を比べる。最後に `R4D-2b の比較: 入力 <件数> 件・不一致 0 件・<秒> 秒` を出して終了値 0。
      --only は手元で一部だけを流すとき用で、要約の行を出さない(合格とは数えない)。
  --legacy-driver <条件の JSON> <結果の JSON>
      この比較器が `python3 -I -B` で起動する。旧版の Runtime で 1 つの条件を実行し、結果を書く。

前提: Python 3.10 系・root 以外・C コンパイラ `cc`。欠ければ失敗にする(飛ばさない)。

作る物は、専用の一時フォルダ 1 つの中だけに置く。`/tmp` などの候補を試す条件で駆動役が作った一時フォルダだけは
外にできるので、結果に書かれたパスを確かめてから、そのパスだけを消す。
"""
import sys

# 旧版の駆動役は `-I` で動く。scripts/ の補助を読み込まないよう、駆動役の道では標準ライブラリだけを使う。
import errno
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import signal
import stat
import time

ROOT = Path(__file__).resolve().parents[2]
LEGACY = ROOT / 'plugins/dev-workflow/skills/do-task/scripts/diagnostic-runtime.py'
LEGACY_WRITER = ROOT / 'plugins/dev-workflow/skills/do-task/scripts/diagnostic-output.py'
MIB = 1024 * 1024
INLINE = 65536
STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)


def pattern(length):
    """決めた並びの中身(Rust の駆動役・探り役と同じ)。"""
    return (bytes(range(251)) * (length // 251 + 1))[:length]


# ================================================================ 旧版の駆動役

def legacy_driver(case_path, report_path):
    import resource
    import types
    case = json.loads(Path(case_path).read_text())
    spec = importlib.util.spec_from_file_location('r4d2b_legacy_runtime', LEGACY)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)

    limits = dict(m.LIMITS)
    limits.update(case['limits'])
    now, clocks, sleeps, signals = [0.0], [], [], []
    clock = None
    if case['clock'] is not None:
        now[0] = case['clock']['start']

        until = case['clock'].get('until')

        def clock():
            value = now[0]
            if until is None or value < until:
                clocks.append(value)
                now[0] = value + case['clock']['step']
            return value

        def fake_sleep(seconds):
            if until is None or now[0] < until: sleeps.append(seconds)
            # 本物の子を止める間は、本当に休む(終わりを待てるように)。
            else: time.sleep(seconds)
            now[0] += seconds
        m.time = types.SimpleNamespace(monotonic=time.monotonic, sleep=fake_sleep)
    runtime = m.Runtime(m.Budget(clock=clock, seconds=case['seconds'], limits=limits))
    if case['protected']:
        runtime.protected_roots = [bytes.fromhex(p) for p in case['protected']]
    if case['temp'] is not None:
        runtime.temp = bytes.fromhex(case['temp'])
    masks = []

    class FakeChild:
        def __init__(self, op):
            self.op, self.returncode = op, None

        def poll(self):
            if self.returncode is None and self.op['ends_at'] is not None and now[0] >= self.op['ends_at']:
                self.returncode = self.op['code']
            return self.returncode

        def send(self, name):
            # 旧 Popen.send_signal と同じく、送る前に終わりを確かめる。
            if self.poll() is not None:
                return
            signals.append([name, now[0]])
            if self.op['ends_on'] == name:
                self.returncode = self.op['code']

        def terminate(self): self.send('TERM')
        def kill(self): self.send('KILL')

        def wait(self):
            if self.returncode is None:
                raise AssertionError('終わっていない子を待った')
            return self.returncode

    def blocked():
        current = signal.pthread_sigmask(signal.SIG_BLOCK, [])
        return [number in current for number in STOP_SIGNALS]

    def run_process(op):
        options = {}
        if op['env'] is not None:
            options['env'] = {bytes.fromhex(k): bytes.fromhex(v) for k, v in op['env']}
        if op['cwd'] is not None: options['cwd'] = bytes.fromhex(op['cwd'])
        if op['timeout'] is not None: options['timeout'] = op['timeout']
        if op['kind'] is not None: options['output_kind'] = op['kind']
        if op['limit'] is not None: options['output_limit'] = op['limit']
        code, out = runtime.process([bytes.fromhex(a) for a in op['argv']], pattern(op['input']), **options)
        value = {'rc': code, 'len': len(out), 'sha': hashlib.sha256(out).hexdigest()}
        if len(out) <= INLINE: value['hex'] = out.hex()
        return value

    def run_check(_):
        runtime.check_runtime()
        return {'mode': stat.S_IMODE(os.lstat(runtime.temp).st_mode), 'names': len(os.listdir(runtime.temp)),
                'git': os.fsencode(runtime.git).hex(), 'grep': os.fsencode(runtime.grep).hex()}

    def run_cleanup(op):
        if op['rmdir_error'] is None:
            return runtime.cleanup()
        original = os.rmdir

        def broken(_path):
            raise OSError(op['rmdir_error'], 'fixture')
        os.rmdir = broken
        try: return runtime.cleanup()
        finally: os.rmdir = original

    def run_emit(op):
        writer = str(LEGACY_WRITER)
        python, original, check = sys.executable, signal.pthread_sigmask, runtime.budget.check
        if op['writer'] is not None:
            sys.executable = os.fsdecode(bytes.fromhex(op['writer']['exe']))
            writer = os.fsdecode(bytes.fromhex(op['writer']['role']))
        phase = op['phase']

        def recorded():
            masks.append(blocked_original())
            check()

        def blocked_original():
            current = original(signal.SIG_BLOCK, [])
            return [number in current for number in STOP_SIGNALS]

        def mask(how, numbers):
            if how == signal.SIG_BLOCK:
                if phase == 'before': runtime.stop()
                if phase == 'block-error': raise OSError(errno.EINVAL, 'fixture')
            value = original(how, numbers)
            if how == signal.SIG_SETMASK:
                if phase == 'after': runtime.stop()
                if phase == 'restore-error': raise OSError(errno.EINVAL, 'fixture')
            return value
        old = resource.getrlimit(resource.RLIMIT_FSIZE)
        runtime.budget.check = recorded
        if phase is not None: signal.pthread_sigmask = mask
        try:
            if op['fsize'] is not None:
                resource.setrlimit(resource.RLIMIT_FSIZE, (op['fsize'], old[1]))
            return runtime.emit(pattern(op['size']), op['code'], writer)
        finally:
            resource.setrlimit(resource.RLIMIT_FSIZE, old)
            signal.pthread_sigmask = original
            runtime.budget.check = check
            sys.executable = python

    results, code = [], 0
    for op in case['ops']:
        name = op['op']
        if name == 'fake':
            runtime.children.append(FakeChild(op)); results.append(None); continue
        if name == 'set_clock':
            now[0] = op['time']; results.append(None); continue
        if name == 'stop':
            runtime.stop(); results.append(None); continue
        if name == 'vanish':
            os.chdir(bytes.fromhex(op['path'])); os.rmdir(bytes.fromhex(op['path'])); results.append(None); continue
        call = {'process': run_process, 'check_runtime': run_check, 'cleanup': run_cleanup, 'emit': run_emit,
                'reap': lambda value: runtime.reap(runtime.children[value['child']])}[name]
        try:
            value = {'ok': call(op)}
            if name == 'emit': code = value['ok']
        except m.Failure as error: value = {'failure': [error.reason, error.code]}
        except OSError as error: value = {'os': error.errno}
        except ValueError: value = {'nul': True}
        results.append(value)
    fake = case['clock'] is not None
    Path(report_path).write_text(json.dumps({
        'ops': results,
        'pids': [p.pid for p in runtime.children if not isinstance(p, FakeChild)],
        'children': [p.poll() for p in runtime.children],
        'unreaped': runtime.unreaped, 'output_started': runtime.output_started,
        'used': {k: v for k, v in runtime.budget.used.items() if v},
        'temp': None if runtime.temp is None else runtime.temp.hex(),
        'temp_exists': runtime.temp is not None and os.path.isdir(runtime.temp),
        'sleeps': sleeps if fake else None, 'clocks': clocks if fake else None,
        'signals': signals if fake else None,
        'mask_commit': masks[-1] if masks else None,
        'mask_before': any(any(row) for row in masks[:-1]) if masks else None,
        'mask_after': blocked(), 'dirs': [p.hex() for p in runtime.reader.dirs]}))
    return code


if __name__ == '__main__' and sys.argv[1:2] == ['--legacy-driver']:
    sys.exit(legacy_driver(*sys.argv[2:]))


# ================================================================ 比較器

import argparse  # noqa: E402
from collections import defaultdict  # noqa: E402
from concurrent.futures import ThreadPoolExecutor  # noqa: E402
import pty  # noqa: E402
import select  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402

if str(ROOT / 'scripts') not in sys.path:
    # 末尾に足す。先頭に足すと、同じ名前のテストの読み込み先を変えてしまう。
    sys.path.append(str(ROOT / 'scripts'))
import support_proc  # noqa: E402
from support_native import run_command, snapshot_tree  # noqa: E402

LINUX = sys.platform.startswith('linux')
# macOS は、fd に書いただけで F_GETFL に 0x10000 を立てる(利用者が設定する値ではない)。両方から除く。
WRITTEN_FLAG = 0 if LINUX else 0x10000
# 旧 Python が Mac で子の環境へ足す変数。これだけを比較から外す(2026-11-12 02:41 の決定)。
ADDED = '__CF_USER_TEXT_ENCODING='
WORKERS = 4
TEMP_NAME = re.compile(r'diagnostic-[a-z0-9_]{8}(?![a-z0-9_])')
TEMP_FIXED = 'diagnostic-<8 文字>'
SELFTEST = Path(__file__).with_name('test_diagnostic_supervise.py')
PROBE_SOURCE = Path(__file__).with_name('r4d2b_probe.c')
DEFAULT_SECONDS = 90

GROUPS = ('spawn', 'spawn-error', 'io', 'limits', 'deadline', 'signals', 'reap-clock', 'cleanup',
          'runtime-tmp', 'runtime-tools', 'emit', 'writer')
# 組ごとの件数の下限(両 OS に共通の件数)と、Linux だけで作れる条件の件数。割れば失敗にする。
MINIMUM = {'spawn': 23, 'spawn-error': 11, 'io': 18, 'limits': 11, 'deadline': 32, 'signals': 7, 'reap-clock': 9,
           'cleanup': 13, 'runtime-tmp': 23, 'runtime-tools': 19, 'emit': 58, 'writer': 25}
LINUX_ONLY = {'spawn': 0, 'runtime-tmp': 1, 'emit': 2, 'writer': 1}

# 駆動役が書く欄(pids は残りの確かめだけに使い、比べない)。
DRIVER_FIELDS = ('ops', 'children', 'unreaped', 'output_started', 'used', 'temp', 'temp_exists', 'sleeps', 'clocks',
                 'signals', 'mask_commit', 'mask_before', 'mask_after', 'dirs')
# 比較器が外から見る欄。
OUTSIDE_FIELDS = ('exit', 'stdout_len', 'stdout_sha', 'stderr_len', 'stderr_sha', 'received', 'flags', 'tree',
                  'in_time', 'leftover', 'records')
FIELDS = DRIVER_FIELDS + OUTSIDE_FIELDS
# 探り役が書く項目。
PROBE_FIELDS = ('argv', 'env', 'cwd', 'fds', 'stdio', 'handlers', 'mask', 'same_group', 'same_session', 'umask')


class CheckError(Exception):
    """比較器の失敗。メッセージを標準エラーへ出して終了値 1 にする。"""


# ---------------------------------------------------------------- 前提

def check_prerequisites(version=None, euid=None, compiler=None):
    """Python 3.10 系・root 以外・cc。欠ければ CheckError(飛ばさない)。使う cc のパスを返す。"""
    version = sys.version_info[:2] if version is None else version
    euid = os.geteuid() if euid is None else euid
    compiler = shutil.which('cc') if compiler is None else compiler
    problems = []
    if tuple(version) != (3, 10):
        problems.append('Python 3.10 系が要る(今は %d.%d)' % tuple(version))
    if euid == 0:
        problems.append('root 以外の利用者で動かす必要がある(権限の検査が意味を失う)')
    if not compiler:
        problems.append('C コンパイラ cc が要る')
    if problems:
        raise CheckError('R4D-2b の前提が満たされない: ' + ' / '.join(problems))
    return compiler


def check_counts(counts, linux=LINUX):
    """組ごとの件数の下限。足りない組の説明を返す(空なら合格)。"""
    problems = []
    for group in GROUPS:
        need = MINIMUM[group] + (LINUX_ONLY.get(group, 0) if linux else 0)
        if counts.get(group, 0) < need:
            problems.append('組 %s の件数が足りない: %d 件(下限 %d 件)' % (group, counts.get(group, 0), need))
    problems += ['知らない組: %s' % group for group in counts if group not in GROUPS]
    return problems


# ---------------------------------------------------------------- 結果の整え方と比べ方

def fixed_names(text):
    """一時フォルダの、毎回変わる 8 文字を決めた字面にする。形が違う名前は置き換わらず、不一致になる。"""
    return TEMP_NAME.sub(TEMP_FIXED, text)


def path_text(value):
    return None if value is None else fixed_names(bytes.fromhex(value).decode('latin-1'))


def probe_state(raw, added=None):
    """探り役の 1 行。環境は、並びを除いた項目の集まり(重複は残す)にする。Mac で外した値は added に足す。"""
    state = json.loads(raw)
    env = [bytes.fromhex(item).decode('latin-1') for item in state['env']]
    if not LINUX:
        if added is not None: added += [item[len(ADDED):] for item in env if item.startswith(ADDED)]
        env = [item for item in env if not item.startswith(ADDED)]
    state['env'] = sorted(env)
    state['cwd'] = path_text(state['cwd'])
    return state


def added_bytes(raw):
    """探り役の出力のうち、probe_state が外す項目が占めるバイト数(引用符と、余る区切りのカンマを含む)。"""
    if LINUX: return 0
    items = re.search(rb'"env":\[([^\]]*)\]', raw)[1]
    kept = [item for item in items.split(b',')
            if not bytes.fromhex(item.strip(b'"').decode()).startswith(ADDED.encode())]
    return len(items) - len(b','.join(kept))


def normalize(raw, *, state=False, added=None):
    """駆動役の結果を、比べる形にする。"""
    value = dict(raw)
    value.pop('pids', None)
    ops = []
    for result in value['ops']:
        inner = result.get('ok') if isinstance(result, dict) else None
        if isinstance(inner, dict):
            inner = dict(inner)
            if state and 'hex' in inner:
                output = bytes.fromhex(inner['hex'])
                inner = {'rc': inner['rc'], 'state': probe_state(output, added)}
                extra = added_bytes(output)
                # 外した項目の分は、読んだ量からも引く。
                if extra: value['used'] = dict(value['used'], git_output=value['used']['git_output'] - extra)
            for name in ('git', 'grep'):
                if name in inner: inner[name] = path_text(inner[name])
            result = {'ok': inner}
        ops.append(result)
    value['ops'] = ops
    value['temp'] = path_text(value['temp'])
    value['dirs'] = [path_text(item) for item in value['dirs']]
    return value


def outcomes(ops):
    """操作ごとの結果の短い形(`ok`・理由・`os:<errno の名前>`・`nul`。返す物の無い操作は None)。"""
    out = []
    for result in ops or ():
        if result is None: out.append(None)
        elif 'ok' in result: out.append('ok')
        elif 'failure' in result: out.append(result['failure'][0])
        elif 'os' in result: out.append('os:' + errno.errorcode.get(result['os'], str(result['os'])))
        else: out.append('nul')
    return out


def differences(path, old, new):
    if isinstance(old, dict) and isinstance(new, dict):
        out = []
        for key in sorted(old.keys() | new.keys()):
            if key not in old or key not in new: out.append('%s.%s: 片方に無い' % (path, key))
            else: out += differences('%s.%s' % (path, key), old[key], new[key])
        return out
    if type(old) is type(new) and old == new:
        return []
    return ['%s: 旧版 %s / Rust %s' % (path, short(old), short(new))]


def short(value):
    text = json.dumps(value, ensure_ascii=False, default=repr)
    return text if len(text) <= 400 else text[:400] + '…'


def compare(rule, old, new):
    """2 つの結果の違いの説明の並びを返す(空なら一致)。

    rule: expect(欄 → 両版に求める値。`outcomes` は操作の結果の短い形・`state` は探り役の項目・
    `records` は外で受けた探り役の状態ごとの項目)と、
    either(取りうる結果の並び。欄 → 値の組。順序を決められない条件で、両版ともどれか 1 つに当たることだけを求める)。
    """
    problems = []
    either = rule.get('either') or []
    loose = set(either[0]) if either else set()
    for side, value in (('旧版', old), ('Rust', new)):
        if set(value) != set(FIELDS):
            problems.append('%s: 結果の欄が違う: %s' % (side, sorted(set(value) ^ set(FIELDS))))
            continue
        if value['in_time'] is not True:
            problems.append('%s: 実時間の上限を超えた' % side)
        if value['leftover'] != []:
            problems.append('%s: プロセスが残った: %s' % (side, value['leftover']))
        for name, (before, after) in value['flags'].items():
            if before != after:
                problems.append('%s: 渡した fd の旗が変わった(%s): %o → %o' % (side, name, before, after))
        found = dict(value, outcomes=outcomes(value['ops']))
        states = [r['ok']['state'] for r in value['ops'] or () if isinstance(r, dict)
                  and isinstance(r.get('ok'), dict) and 'state' in r['ok']]
        for state in states + value['records']:
            if set(state) != set(PROBE_FIELDS):
                problems.append('%s: 探り役の項目が違う: %s' % (side, sorted(set(state) ^ set(PROBE_FIELDS))))
        for name, want in (rule.get('expect') or {}).items():
            if name == 'state':
                if not states or any(state.get(key) != item for state in states for key, item in want.items()):
                    problems.append('%s: 探り役の状態が %s でない: %s' % (side, short(want), short(states)))
            elif name == 'records':
                if (len(value['records']) != len(want) or any(
                        state.get(key) != item for state, items in zip(value['records'], want)
                        for key, item in items.items())):
                    problems.append('%s: 受けた状態が %s でない: %s' % (side, short(want), short(value['records'])))
            elif found[name] != want:
                problems.append('%s: %s が %s でない: %s' % (side, name, short(want), short(found[name])))
        if either and not any(all(found[name] == item for name, item in option.items()) for option in either):
            problems.append('%s: 取りうる結果のどれでもない: %s' % (side, short({n: found[n] for n in loose})))
    if not problems or set(old) == set(new) == set(FIELDS):
        # either で見る欄だけを外す。outcomes を見る条件では、元の ops も外す。
        skip = loose | ({'ops'} if 'outcomes' in loose else set())
        for name in FIELDS:
            if name not in skip:
                problems += differences(name, old[name], new[name])
    return problems


# ---------------------------------------------------------------- 条件

def hexed(value):
    return os.fsencode(value).hex()


class Case:
    """1 つの条件。両版は同じパスの同じ初期状態で、旧版 → Rust の順に流す。"""

    def __init__(self, tools, group, name):
        self.tools, self.group, self.name = tools, group, '%s/%s' % (group, name)
        self.dir = tools.cases / group / name
        self.setup = lambda: None
        self.seconds, self.limits, self.clock = 300.0, {}, None
        self.protected, self.temp, self.ops = [], None, []
        self.path = b'/usr/bin:/bin'
        self.env = [b'LANG=C.UTF-8']
        self.launch, self.cwd, self.umask = [], None, None
        self.sinks = {}                 # 'stdout'・'stderr' → file・full・tty・nonblock・jammed
        self.trigger = None             # (送出先, 'close' か信号)。4096 バイト以上を読んだ後に行う
        self.on_file = None             # (パス, 信号)。ファイルができた後に送る
        self.partial = None             # 届く量が毎回変わる送出先(先頭が応答と同じことだけを見る)
        self.reopen = []                # 残った物を読む前に、権限を戻すフォルダ
        self.left_unreadable = False    # Mac で、一時フォルダに読めない link と probe が残る
        self.count_only = False         # 残った物の名前を見ず、数だけを比べる
        self.state = False              # process の出力が探り役の状態
        self.state_sink = None          # 探り役が状態を 1 行書く送出先
        self.state_log = None           # 探り役が状態を 1 行ずつ足すファイル
        self.added = defaultdict(list)  # 旧版か Rust か → 環境から外した値。条件ごとに持ち、スレッドで共有しない
        self.rule = {}
        self.max_seconds = DEFAULT_SECONDS
        self.short_budget = False       # 予算が短く、子の起動の前に切れうる(run_case が、その回だけ流し直す)
        # 書く役だけを流す条件(組 writer)
        self.writer_args = None
        self.feed, self.feed_after = 0, None

    def expect(self, *results, **fields):
        want = self.rule.setdefault('expect', {})
        if results: want['outcomes'] = list(results)
        want.update(fields)
        return self

    def process(self, *argv, input=0, env=None, cwd=None, timeout=None, kind=None, limit=None):
        self.ops.append({'op': 'process', 'argv': [hexed(a) for a in argv], 'input': input,
                         'env': None if env is None else [[hexed(k), hexed(v)] for k, v in env],
                         'cwd': None if cwd is None else hexed(cwd), 'timeout': timeout, 'kind': kind, 'limit': limit})
        return self

    def child(self, *actions, **options):
        return self.process(self.tools.probe, 'child', *map(str, actions), **options)

    def op(self, name, **fields):
        self.ops.append(dict({'op': name}, **fields))
        return self

    def cleanup(self, rmdir_error=None):
        return self.op('cleanup', rmdir_error=rmdir_error)

    def fake(self, ends_at=None, ends_on=None, code=0):
        return self.op('fake', ends_at=ends_at, ends_on=ends_on, code=code)

    def emit(self, size, code=0, phase=None, fsize=None, writer=None):
        custom = None if writer is None else {'exe': hexed(writer[0]), 'role': hexed(writer[1])}
        return self.op('emit', size=size, code=code, phase=phase, fsize=fsize, writer=custom)

    def spec(self):
        return {'seconds': self.seconds, 'limits': self.limits, 'clock': self.clock,
                'protected': [hexed(p) for p in self.protected],
                'temp': None if self.temp is None else hexed(self.temp), 'ops': self.ops}

    def entries(self):
        return ([] if self.path is None else [b'PATH=' + os.fsencode(self.path)]) + self.env


def executable(path, text, mode=0o755):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(mode)


GNU_GREP = "#!/bin/sh\nif [ \"$1\" = --version ]; then echo 'grep (GNU grep) 3.7'; exit 0; fi\nexit 1\n"


def make_tools(folder, grep=GNU_GREP):
    executable(folder / 'git', '#!/bin/sh\nexit 0\n')
    if grep is not None:
        executable(folder / 'grep', grep)


def build_cases(tools):
    cases = []

    def case(group, name):
        cases.append(Case(tools, group, name))
        return cases[-1]

    # ------------------------------------------------ spawn
    def spawned(name, *extra, **options):
        c = case('spawn', name).child('state', *extra, **options)
        c.state = True
        return c.expect('ok', state={'fds': [0, 1, 2]}, children=[0])

    spawned('env-given', env=[('A', '1'), ('LC_ALL', 'C'), ('EMPTY', ''), (b'\xff', b'\xfe')])
    spawned('env-empty', env=[])
    c = spawned('cwd-given', cwd=tools.cases / 'spawn/cwd-given/given')
    c.temp = c.dir / 'temp'
    c.setup = lambda c=c: [(c.dir / n).mkdir() for n in ('given', 'temp')]
    c.expect(state={'cwd': str(c.dir / 'given'), 'fds': [0, 1, 2]})
    c = spawned('cwd-temp')
    c.temp = c.dir / 'temp'
    c.setup = lambda c=c: (c.dir / 'temp').mkdir()
    c.expect(state={'cwd': str(c.dir / 'temp'), 'fds': [0, 1, 2]})
    c = spawned('cwd-empty-falls-back-to-temp', cwd='')
    c.temp = c.dir / 'temp'
    c.setup = lambda c=c: (c.dir / 'temp').mkdir()
    c.expect(state={'cwd': str(c.dir / 'temp'), 'fds': [0, 1, 2]})
    c = spawned('cwd-inherited')
    c.expect(state={'cwd': str(c.dir), 'fds': [0, 1, 2]})
    spawned('arguments', '', 'a b', b'\xff\xfe', '日本語')
    for name, env in (('lc-all', [b'LC_ALL=C.UTF-8', b'LANG=C']), ('lc-all-c', [b'LC_ALL=C']),
                      ('lc-all-empty', [b'LC_ALL=', b'LANG=C']), ('lc-ctype', [b'LC_CTYPE=C.UTF-8', b'LANG=C']),
                      ('lc-ctype-c', [b'LC_CTYPE=C', b'LANG=C.UTF-8']), ('lang-missing', []), ('lang-c', [b'LANG=C']),
                      ('lang-posix', [b'LANG=POSIX']), ('lang-utf8', [b'LANG=C.UTF-8'])):
        spawned('locale-' + name).env = env
    spawned('env-raw').env = [b'LANG=C.UTF-8', b'A=1', b'NOEQUAL', b'A=2', b'=empty-name', b'B=\xff']
    spawned('env-raw-coerced').env = [b'A=1', b'NOEQUAL', b'A=2', b'LANG=C']
    spawned('extra-descriptors').launch = ['--fd', '7', '--fd', '77', '--fd', '200']
    spawned('ignored-signals').launch = [x for n in (*STOP_SIGNALS, signal.SIGUSR2, signal.SIGQUIT)
                                         for x in ('--ignore', str(int(n)))]
    spawned('ignored-write-signals').launch = [x for n in (signal.SIGPIPE, signal.SIGXFSZ)
                                               for x in ('--ignore', str(int(n)))]
    spawned('blocked-signals').launch = [x for n in (signal.SIGTERM, signal.SIGUSR1, signal.SIGCHLD)
                                         for x in ('--block', str(int(n)))]
    spawned('umask').umask = 0o027

    # ------------------------------------------------ spawn-error
    def refused(name, result, *argv, **options):
        c = case('spawn-error', name)
        c.setup = lambda: [(c.dir / 'plain').write_text('x'), executable(c.dir / 'broken', 'no format\n')]
        c.process(*(a(c.dir) if callable(a) else a for a in argv),
                  **{k: v(c.dir) if callable(v) else v for k, v in options.items()})
        return c.expect(result, children=[], used={})

    probe = tools.probe
    refused('missing', 'os:ENOENT', lambda d: d / 'missing')
    refused('not-executable', 'os:EACCES', lambda d: d / 'plain')
    refused('bad-format', 'os:ENOEXEC', lambda d: d / 'broken')
    refused('directory', 'os:EACCES', lambda d: d)
    refused('through-a-file', 'os:ENOTDIR', lambda d: d / 'plain/x')
    refused('cwd-missing', 'os:ENOENT', probe, 'child', 'exit', '0', cwd=lambda d: d / 'missing')
    refused('cwd-file', 'os:ENOTDIR', probe, 'child', 'exit', '0', cwd=lambda d: d / 'plain')
    refused('nul-argument', 'nul', probe, 'child', 'a\0b')
    refused('nul-cwd', 'nul', probe, 'child', 'exit', '0', cwd='/tmp\0x')
    refused('nul-environment', 'nul', probe, 'child', 'exit', '0', env=[('A', 'x\0y')])
    refused('equal-in-environment-name', 'nul', probe, 'child', 'exit', '0', env=[('A=B', 'x')])

    # ------------------------------------------------ io
    for size in (0, 1, 65536, 65537, MIB):
        case('io', 'echo-%d' % size).child('cat', input=size).expect('ok', children=[0], used={
            'git_output': size} if size else {})
    case('io', 'input-not-read').child('close', 0, 'out', 5, 'exit', 0, input=MIB).expect('ok', children=[0])
    case('io', 'input-not-read-exit').child('exit', 3, input=MIB).expect('ok', children=[3])
    case('io', 'output-closed-first').child('close', 1, 'close', 2, 'drain', 'exit', 4, input=MIB).expect(
        'ok', children=[4], used={})
    case('io', 'both-outputs').child('out', 3000, 'err', 2000, 'exit', 0).expect(
        'ok', used={'git_output': 3000, 'stderr': 2000})
    case('io', 'other-kind').child('out', 3000, kind='management_output').expect('ok', used={'management_output': 3000})
    case('io', 'late-end').child('out', 10, 'close', 1, 'close', 2, 'close', 0, 'sleep', 150, 'exit', 6).expect(
        'ok', children=[6])
    for code in (0, 1, 255):
        case('io', 'exit-%d' % code).child('exit', code).expect('ok', children=[code])
    for number in (signal.SIGTERM, signal.SIGKILL, signal.SIGUSR1):
        case('io', 'killed-%d' % number).child('out', 3, 'kill', int(number)).expect('ok', children=[-number])
    c = case('io', 'lost-child').child('out', 3, 'exit', 5).expect('ok')
    c.launch = ['--ignore', str(int(signal.SIGCHLD))]
    # 回収できない子(ECHILD)は終了値 0 になる。Mac で同じになるかは OS が決めるので、両版が同じことだけを見る。
    if LINUX: c.expect(children=[0])

    # ------------------------------------------------ limits
    def limited(name, limits, *actions, **options):
        c = case('limits', name).child(*actions, **options)
        c.limits = limits
        return c

    small = {'git_output': 16, 'stderr': 16, 'management_output': 16}
    for name, action, kind in (('git-output', 'out', None), ('stderr', 'err', None),
                               ('management-output', 'out', 'management_output')):
        key = {'git-output': 'git_output', 'stderr': 'stderr'}.get(name, kind)
        limited(name + '-exact', small, action, 16, 'exit', 0, kind=kind).expect('ok', children=[0], used={key: 16})
        # 子は書いた後も終わらない。だから、止めた子の終了値は必ず TERM の番号になる。
        limited(name + '-over', small, action, 17, 'pause', kind=kind).expect(
            key + '-limit', children=[-15], used={key: 17})
    limited('output-limit-exact', {}, 'out', 16, 'exit', 0, limit=16).expect('ok', children=[0])
    limited('output-limit-over', {}, 'out', 17, 'pause', limit=16).expect('output-limit', children=[-15],
                                                                      used={'git_output': 17})
    limited('output-limit-zero', {}, 'out', 1, 'pause', limit=0).expect('output-limit', children=[-15])
    # 量の上限は、出力の上限より先に比べる。
    limited('kind-before-output-limit', small, 'out', 17, 'pause', limit=16).expect('git_output-limit', children=[-15])
    # 監督する側は、1 つ目の量で上限を超えると、読み口を閉じてから TERM を送る。その間に 2 つ目を書いても、
    # SIGPIPE で終わらない書き方にする。だから、終了値は必ず TERM の番号になる。
    c = limited('both-over', small, 'out-until-closed', 17, 'err-until-closed', 17, 'pause').expect(children=[-15])
    c.rule['either'] = [{'outcomes': ['git_output-limit'], 'used': {'git_output': 17}},
                        {'outcomes': ['stderr-limit'], 'used': {'stderr': 17}}]

    # ------------------------------------------------ deadline
    def timed(name, seconds, result, *actions, **options):
        c = case('deadline', name)
        c.seconds, c.max_seconds = seconds, 60
        c.temp = c.dir / 'temp'
        c.setup = lambda: (c.dir / 'temp').mkdir()
        c.child(*actions, **options).cleanup()
        return c.expect(result, 'ok', unreaped=False, temp=None)

    timed('expired', 0.0, 'time-limit', 'exit', 0).expect(children=[])
    c = case('deadline', 'stopped').op('stop').child('exit', 0).expect(None, 'interrupted', children=[])
    for index in range(20):
        # 1 回の待ち(0.05 秒)の区切りから離した、端数のある期限。待ちを切り捨てると、期限の直前で空回りする。
        c = timed('budget-%02d' % index, round(0.38 + index * 0.00097, 5), 'time-limit', 'pause')
        c.expect(children=[-15]).short_budget = True
    timed('child', 300.0, 'child-time-limit', 'pause', timeout=0.3).expect(children=[-15])
    timed('child-zero', 300.0, 'child-time-limit', 'pause', timeout=0).expect(children=[-15])
    timed('child-pipes-closed', 300.0, 'child-time-limit', 'close', 0, 'close', 1, 'close', 2, 'pause',
          timeout=1.0).expect(children=[-15])
    c = timed('budget-pipes-closed', 1.0, 'time-limit', 'close', 0, 'close', 1, 'close', 2, 'pause')
    c.expect(children=[-15]).short_budget = True
    # 子の終わりを待つ間は、予算と子の期限を続けて見る。間で期限を過ぎると、旧版でも理由が分かれる。
    del c.rule['expect']['outcomes']
    c.rule['either'] = [{'outcomes': ['time-limit', 'ok']}, {'outcomes': ['child-time-limit', 'ok']}]
    timed('term-ignored', 300.0, 'child-time-limit', 'ignore', 15, 'pause', timeout=2.0).expect(children=[-9])
    # TERM を無視したことを、出力で確かめてから止める(負荷に左右されない)。
    c = timed('term-ignored-after-output', 300.0, 'git_output-limit', 'ignore', 15, 'out', 17, 'pause')
    c.limits = {'git_output': 16}
    c.expect(children=[-9])
    # 失敗のときは、パイプを全部閉じてから回収する。この子は TERM では終わらず、標準入力の終わりを見て 7 で終わる。
    # 閉じる前に回収すると、KILL(-9)になる。
    c = timed('pipes-closed-before-reap', 300.0, 'git_output-limit', 'ignore', 15, 'out', 17, 'drain', 'exit', 7, input=MIB)
    c.limits = {'git_output': 16}
    c.expect(children=[7])
    # 秒数を省いた子の期限(30 秒)。差し込んだ時計は、呼ぶたびに 1 秒進み、`until` で止まる。起動の後の時刻は
    # 2 秒なので、期限は 32 秒になる。32 秒で止めれば期限切れ、31 秒で止めれば子が自分で終わるまで続く。
    c = case('deadline', 'default-timeout-reached').child('pause')
    c.clock, c.max_seconds = {'start': 0.0, 'step': 1.0, 'until': 32.0}, 60
    c.expect('child-time-limit', children=[-15], unreaped=False, sleeps=[])
    c = case('deadline', 'default-timeout-not-reached').child('sleep', 3000, 'exit', 0)
    c.clock, c.max_seconds = {'start': 0.0, 'step': 1.0, 'until': 31.0}, 60
    c.expect('ok', children=[0], sleeps=[])
    c = timed('large-input-not-read', 300.0, 'child-time-limit', 'pause', input=MIB, timeout=0.3)
    c.expect(children=[-15])

    # ------------------------------------------------ signals
    def signalled(name, number, *before):
        c = case('signals', name)
        ready = c.dir / 'ready'
        c.child(*before, 'ready', ready, 'pause').on_file = (ready, number)
        return c.expect('interrupted', children=[-15], unreaped=False)

    for number in STOP_SIGNALS:
        text = signal.Signals(number).name.lower()
        signalled(text, number)
        signalled(text + '-ignored-at-start', number).launch = ['--ignore', str(int(number))]
    signalled('pipes-closed', signal.SIGTERM, 'close', 0, 'close', 1, 'close', 2)

    # ------------------------------------------------ reap-clock
    def clocked(name, step=0.0, start=0.0):
        c = case('reap-clock', name)
        c.clock = {'start': start, 'step': step}
        return c

    late = 'child-unreaped'
    clocked('once').fake().op('reap', child=0).expect(None, late, unreaped=True, children=[None])
    clocked('twice').fake().op('reap', child=0).op('reap', child=0).expect(None, late, late)
    clocked('two-children').fake().fake().op('reap', child=0).op('reap', child=1).expect(None, None, late, late)
    clocked('later-second').fake().fake().op('reap', child=0).op('set_clock', time=100.0).op('reap', child=1).expect(
        None, None, late, None, late)
    clocked('already-ended').fake(ends_at=0.0, code=3).op('reap', child=0).expect(None, 'ok', signals=[], sleeps=[])
    clocked('ends-before-kill', start=1000.1).fake(ends_at=1003.0, code=-15).op('reap', child=0).expect(
        None, 'ok', unreaped=False)
    clocked('ends-on-term').fake(ends_on='TERM', code=-15).op('reap', child=0).expect(None, 'ok', sleeps=[])
    clocked('ends-on-kill').fake(ends_on='KILL', code=-9).op('reap', child=0).expect(None, 'ok', children=[-9])
    clocked('ends-after-kill', step=0.001).fake(ends_at=7.0, code=-9).op('reap', child=0).expect(None, 'ok')

    # ------------------------------------------------ cleanup
    def cleaned(name, make=None, clock=None):
        c = case('cleanup', name)
        c.temp, c.clock = c.dir / 'owned', clock

        def setup():
            c.temp.mkdir()
            (c.dir / 'outside').mkdir()
            (c.dir / 'outside/file').write_text('keep')
            if make: make(c.temp)
        c.setup = setup
        return c

    def nested(root):
        (root / 'a/b/c').mkdir(parents=True)
        for name in ('f', 'a/f', 'a/b/f', 'a/b/c/f', '.hidden', 'a/\udcff' if LINUX else 'a/x'):
            (root / name).write_text('x')

    def links(root):
        (root / 'dir').symlink_to(root.parent / 'outside', target_is_directory=True)
        (root / 'file').symlink_to(root.parent / 'outside/file')
        (root / 'gone').symlink_to('missing')

    def unreadable(root):
        (root / 'closed').mkdir()
        (root / 'closed/file').write_text('x')
        (root / 'closed').chmod(0)

    def read_only(root):
        (root / 'fixed').mkdir()
        (root / 'fixed/file').write_text('x')
        (root / 'fixed').chmod(0o555)

    still = {'start': 0.0, 'step': 0.0}
    cleaned('empty').cleanup().expect('ok', temp=None)
    cleaned('nested', nested).cleanup().expect('ok', temp=None)
    cleaned('links', links).cleanup().expect('ok', temp=None)
    cleaned('fifo', lambda root: os.mkfifo(root / 'pipe')).cleanup().expect('ok', temp=None)
    c = cleaned('unreadable', unreadable).cleanup().expect('os:EACCES', temp_exists=True)
    c.reopen = [c.temp / 'closed']
    cleaned('read-only', read_only).cleanup().expect('os:EACCES', temp_exists=True)
    c = cleaned('rmdir-fails', nested, still).cleanup(errno.EIO).op('set_clock', time=6.0).cleanup()
    c.expect('os:EIO', None, 'cleanup-time-limit', temp_exists=True)
    # 1 回目の期限の内なら、2 回目で消せる。
    c = cleaned('second-try', nested, still).cleanup(errno.EIO).op('set_clock', time=4.0).cleanup()
    c.expect('os:EIO', None, 'ok', temp=None)
    c = cleaned('clock-runs', lambda root: [(root / ('f%d' % i)).write_text('x') for i in range(10)],
                {'start': 0.0, 'step': 1.0}).cleanup().expect('cleanup-time-limit', temp_exists=True)
    c.count_only = True
    cleaned('unreaped-child', nested, still).fake().cleanup().cleanup().expect(
        None, 'child-unreaped', 'child-unreaped', temp_exists=True, unreaped=True)
    cleaned('child-ends', nested, still).fake(ends_on='TERM', code=-15).cleanup().expect(None, 'ok', temp=None)
    cleaned('twice', nested).cleanup().cleanup().expect('ok', 'ok', temp=None)
    c = cleaned('already-gone').cleanup().expect('os:ENOENT', temp_exists=False)
    c.temp = c.dir / 'never-made'
    c.setup = lambda: None

    # ------------------------------------------------ runtime-tmp
    def temporary(name, *results, make=None, **env):
        c = case('runtime-tmp', name).op('check_runtime')
        c.path = c.dir / 'tools'

        def setup():
            make_tools(c.dir / 'tools')
            for folder in ('one', 'two', 'three', 'root/in', 'root-next'):
                (c.dir / folder).mkdir(parents=True)
            if make: make(c.dir)
        c.setup = setup
        c.env = [b'LANG=C.UTF-8'] + [os.fsencode(k) + b'=' + (v if isinstance(v, bytes) else os.fsencode(
            v if isinstance(v, str) else c.dir / v[0])) for k, v in env.items()]
        return c.expect(*(results or ('ok',)))

    def chosen(c, parent):
        return c.expect(temp=str(parent) + '/' + TEMP_FIXED, temp_exists=True, children=[1, 0])

    c = chosen(temporary('default'), os.path.realpath('/tmp'))
    c = temporary('first', TMPDIR=('one',), TEMP=('two',), TMP=('three',)); chosen(c, c.dir / 'one')
    c = temporary('empty', TMPDIR='', TEMP='', TMP=('three',)); chosen(c, c.dir / 'three')
    c = temporary('all-empty', TMPDIR='', TEMP='', TMP=''); chosen(c, os.path.realpath('/tmp'))
    c = temporary('missing', TMPDIR=('none',), TEMP=('two',)); chosen(c, c.dir / 'two')
    c = temporary('not-writable', TMPDIR=('one',), TMP=('three',), make=lambda d: (d / 'one').chmod(0o555))
    chosen(c, c.dir / 'three')
    c = temporary('not-searchable', TMPDIR=('one/in',), TMP=('three',),
                  make=lambda d: [(d / 'one/in').mkdir(), (d / 'one').chmod(0)])
    chosen(c, c.dir / 'three').reopen = [c.dir / 'one']
    c = temporary('file', TMPDIR=('plain',), TEMP=('two',), make=lambda d: (d / 'plain').write_text('x'))
    chosen(c, c.dir / 'two')
    c = temporary('link', TMPDIR=('link',), make=lambda d: (d / 'link').symlink_to('one')); chosen(c, c.dir / 'one')
    c = temporary('link-loop', TMPDIR=('loop',), TEMP=('two',), make=lambda d: (d / 'loop').symlink_to('loop'))
    chosen(c, c.dir / 'two')
    c = temporary('relative', TMPDIR='one/../two'); chosen(c, c.dir / 'two')
    c = temporary('untidy', TMPDIR=b'/' + os.fsencode(tools.cases) + b'//runtime-tmp/./untidy/one/')
    chosen(c, c.dir / 'one')
    c = temporary('protected-inside', TMPDIR=('root/in',), TEMP=('root-next',)); chosen(c, c.dir / 'root-next')
    c.protected = [c.dir / 'root']
    c = temporary('protected-same', TMPDIR=('root',), TEMP=('two',)); chosen(c, c.dir / 'two')
    c.protected = [c.dir / 'three', c.dir / 'root']
    c = temporary('protected-through-links', TMPDIR=('to-in',), TEMP=('two',),
                  make=lambda d: [(d / 'to-in').symlink_to('root/in'), (d / 'to-root').symlink_to('root')])
    chosen(c, c.dir / 'two').protected = [c.dir / 'to-root']
    c = temporary('protected-everywhere', 'runtime-unavailable', TMPDIR=('one',)).expect(temp=None, children=[])
    c.protected = ['/']
    c = temporary('protected-nul', 'nul', TMPDIR=('one',)).expect(temp=None)
    c.protected = ['/a\0b']
    c = temporary('vanished-cwd', None, 'os:ENOENT', TMPDIR='one', make=lambda d: (d / 'gone').mkdir())
    c.ops.insert(0, {'op': 'vanish', 'path': hexed(c.dir / 'gone')})
    c.expect(temp=None)
    c = temporary('umask-0777', TMPDIR=('one',)); chosen(c, c.dir / 'one').umask = 0o777
    if not LINUX:
        # Mac は link の権限にも umask を当てるので、readlink が EACCES になり、link と probe が残る。
        c.expect('os:EACCES', children=[]).left_unreadable = True
    c = temporary('expired', 'time-limit', TMPDIR=('one',)).expect(temp=None, children=[])
    c.seconds = 0.0
    c = temporary('stopped', None, 'interrupted', TMPDIR=('one',)).expect(temp=None, children=[])
    c.ops.insert(0, {'op': 'stop'})
    c = temporary('expired-with-empty', 'time-limit', TMPDIR='').expect(temp=None)
    c.seconds = 0.0
    c = temporary('then-cleanup', 'ok', 'ok', TMPDIR=('one',)).cleanup().expect(temp=None)
    if LINUX:
        # APFS は、UTF-8 でない名前を作れない。
        c = temporary('not-utf8', make=lambda d: (d / '\udcff').mkdir())
        c.env = [b'LANG=C.UTF-8', b'TMPDIR=' + os.fsencode(c.dir) + b'/\xff']
        c.expect(temp=os.fsencode(c.dir).decode('latin-1') + '/\xff/' + TEMP_FIXED, temp_exists=True)

    # ------------------------------------------------ runtime-tools
    def tooled(name, *results, path=('tools',), make=None, grep=GNU_GREP):
        c = case('runtime-tools', name).op('check_runtime')
        c.path = path if path is None or isinstance(path, bytes) else b':'.join(os.fsencode(c.dir / p) for p in path)

        def setup():
            make_tools(c.dir / 'tools', grep)
            (c.dir / 'tmp').mkdir()
            if make: make(c.dir)
        c.setup = setup
        c.env = [b'LANG=C.UTF-8', b'TMPDIR=' + os.fsencode(c.dir / 'tmp')]
        return c.expect(*(results or ('ok',))) if results != (None,) else c

    unavailable = 'runtime-unavailable'
    # 本物の道具。Mac の grep は GNU でないので、両版が同じことだけを見る。
    for name, path in (('system', b'/usr/bin:/bin'), ('path-missing', None)):
        c = tooled(name, None, path=path)
        if LINUX: c.expect('ok', children=[1, 0])
    tooled('scripts').expect(children=[1, 0])
    tooled('path-empty', unavailable, path=b'').expect(children=[])
    c = tooled('empty-element', path=b'/nonexistent:')
    c.cwd = c.dir / 'tools'
    c = tooled('relative-element', path=b'missing:tools:tools')
    tooled('directory-named-git', path=('first', 'tools'), make=lambda d: (d / 'first/git').mkdir(parents=True))
    tooled('git-not-executable', path=('first', 'tools'),
           make=lambda d: executable(d / 'first/git', '#!/bin/sh\n', 0o644))
    tooled('git-link', path=('first', 'tools'), make=lambda d: [
        (d / 'first').mkdir(), (d / 'first/git').symlink_to('../tools/git'), (d / 'first/grep').symlink_to('none')])
    tooled('git-missing', unavailable, make=lambda d: (d / 'tools/git').unlink()).expect(children=[])
    tooled('grep-missing', unavailable, grep=None).expect(children=[])
    tooled('grep-not-gnu', unavailable, grep=GNU_GREP.replace('(GNU grep)', '(BSD grep, GNU compatible)')).expect(
        children=[1, 0])
    tooled('grep-gnu-on-second-line', unavailable, grep=GNU_GREP.replace("echo '", "echo first; echo '"))
    tooled('grep-status-2', unavailable, grep='#!/bin/sh\nexit 2\n').expect(children=[2])
    tooled('grep-status-0', grep=GNU_GREP.replace('exit 1', 'exit 0')).expect(children=[0, 0])
    tooled('grep-killed', unavailable, grep='#!/bin/sh\nkill -9 $$\n').expect(children=[-9])
    tooled('grep-version-fails', unavailable, grep=GNU_GREP.replace('exit 0', 'exit 1')).expect(children=[1, 1])
    # grep へ渡す引数・環境・作業場所と、fd や信号の扱い。grep の代わりに探り役を置き、受けた状態を比べる。
    c = tooled('grep-invocation', make=lambda d: shutil.copy2(tools.probe, d / 'tools/grep')).expect(children=[1, 0])
    c.state_log = c.dir / 'tools/grep.log'
    c.expect(records=[{'argv': [hexed(c.dir / 'tools/grep'), *map(hexed, options)],
                       'env': ['LC_ALL=C', 'PATH=/bin:/usr/bin'], 'cwd': str(c.dir / 'tmp') + '/' + TEMP_FIXED,
                       'fds': [0, 1, 2]} for options in (('-E', '-z', '-f', '/dev/null'), ('--version',))])
    tooled('grep-bad-format', 'os:ENOEXEC', grep='no format\n').expect(children=[])

    # ------------------------------------------------ emit
    def sent(name, size, code=0, result=None, **options):
        c = case('emit', name).emit(size, code, **options)
        want = code if result is None else result
        c.expect('ok', exit=want, output_started=True, unreaped=False, mask_before=False, mask_after=[False] * 3)
        return c

    def stream(code):
        return 'stderr' if code else 'stdout'

    def whole(c, size, code=0):
        """応答の全部が、決めた送出先だけに届く。"""
        other = {'stdout': 'stderr', 'stderr': 'stdout'}[stream(code)]
        return c.expect(children=[0], mask_commit=[True] * 3, **{
            stream(code) + '_len': size, stream(code) + '_sha': hashlib.sha256(pattern(size)).hexdigest(),
            other + '_len': 0})

    nothing = {'stdout_len': 0, 'stderr_len': 0}
    for size in (0, 1, 65536, 65537, 10 * MIB):
        whole(sent('pipe-%d' % size, size), size)
    for size in (1, 65536, MIB):
        whole(sent('pipe-%d-code-22' % size, size, 22), size, 22).expect(used={'stderr': size} if size else {})
    c = whole(sent('file-280mib', 280 * MIB), 280 * MIB)
    c.seconds, c.max_seconds, c.sinks = 60.0, 150, {'stdout': 'file'}
    for code in (0, 22):
        tail = '-code-%d' % code
        whole(sent('file' + tail, 5000, code), 5000, code).sinks = {stream(code): 'file'}
        # 端末は改行を変えるので、中身は両版が同じことだけを見る。
        sent('tty' + tail, 100, code).expect(children=[0]).sinks = {stream(code): 'tty'}
        whole(sent('nonblocking' + tail, MIB, code), MIB, code).sinks = {stream(code): 'nonblock'}
        c = sent('jammed' + tail, 100, code, 20).expect(children=[-15], mask_commit=[False] * 3)
        c.seconds, c.sinks, c.max_seconds = 2.0, {stream(code): 'jammed'}, 60
        c = sent('closed-midway' + tail, MIB if code else 4 * MIB, code, 20).expect(children=[20], received=True)
        c.partial, c.trigger = stream(code), (stream(code), 'close')
        c = sent('file-size-limit' + tail, 4096, code, 20, fsize=1024)
        c.expect(children=[20], **{stream(code) + '_len': 1024}).sinks = {stream(code): 'file'}
        if LINUX:
            c = sent('device-full' + tail, 100, code, 20).expect(children=[20])
            c.sinks = {stream(code): 'full'}
        # 期限切れでも、終了値が 0 でなければ、予算を確かめる前に量を足す。
        c = sent('expired' + tail, 100, code, 20).expect(children=[], used={'stderr': 100} if code else {}, **nothing)
        c.seconds = 0.0
        c = sent('stopped' + tail, 100, code, 20).expect(None, 'ok', children=[], used={'stderr': 100} if code else {},
                                                         **nothing)
        c.ops.insert(0, {'op': 'stop'})
        for phase, result in (('before', 20), ('block-error', 20), ('after', code), ('restore-error', code)):
            c = sent('commit-%s%s' % (phase, tail), 100, code, result, phase=phase)
            c.expect(children=[0], mask_commit=[phase != 'block-error'] * 3, **{stream(code) + '_len': 100})
        c = sent('twice' + tail, 100, code).emit(50, code).expect('ok', 'ok', exit=20, children=[0])
        c.expect(**{stream(code) + '_len': 100})
        sent('writer-missing' + tail, 100, code, 20, writer=('/nonexistent/r4d2b', 'x')).expect(children=[], **nothing)
        plain = tools.root / 'plain'
        sent('writer-not-executable' + tail, 100, code, 20, writer=(plain, 'x')).expect(children=[], **nothing)
        sent('writer-fails' + tail, 100, code, 20, writer=(probe, 'drain:3')).expect(children=[3], **nothing)
        # 応答はパイプの容量より大きくする(小さいと、子が終わる時点で結果が分かれる)。1MiB ちょうどは
        # stderr の量の上限と同じなので、上限には先に当たらない。
        sent('writer-does-not-read' + tail, MIB, code, 20, writer=(probe, 'noread:0')).expect(children=[0], **nothing)
    # 書く役が、環境・作業場所・送出先・信号の扱い・mask を受け継ぎ、余分な fd を受け継がないこと。
    def inherited(name, code=0, **fields):
        c = sent('writer-state-' + name, 100, code, writer=(probe, 'state')).expect(children=[0])
        c.state_sink = stream(code)
        return c.expect(**{'stderr_len' if code == 0 else 'stdout_len': 0}, records=[dict({
            'argv': [hexed(a) for a in (probe, '-I', '-B', 'state', stream(code))], 'cwd': str(c.dir),
            'fds': [0, 1, 2]}, **fields)])

    for code in (0, 22):
        c = inherited('environment-code-%d' % code, code, env=sorted(
            ['PATH=/usr/bin:/bin', 'LANG=C.UTF-8', 'A=1', 'NOEQUAL', 'A=2', '=empty-name', 'B=\xff']))
        c.env = [b'LANG=C.UTF-8', b'A=1', b'NOEQUAL', b'A=2', b'=empty-name', b'B=\xff']
    inherited('locale', env=sorted(['PATH=/usr/bin:/bin', 'LANG=C', 'LC_CTYPE=C.UTF-8'])).env = [b'LANG=C']
    # 一時フォルダがあっても、作業場所は起動した側のままにする。
    c = inherited('temp')
    c.temp = c.dir / 'temp'
    c.setup = lambda c=c: (c.dir / 'temp').mkdir()
    inherited('descriptors').launch = ['--fd', '7', '--fd', '77', '--fd', '200']
    c = inherited('signals', mask=sorted((int(signal.SIGUSR1), int(signal.SIGCHLD))))
    c.launch = [x for n in (*STOP_SIGNALS, signal.SIGUSR2, signal.SIGQUIT, signal.SIGPIPE, signal.SIGXFSZ)
                for x in ('--ignore', str(int(n)))] + [x for n in (signal.SIGUSR1, signal.SIGCHLD)
                                                       for x in ('--block', str(int(n)))]
    whole(sent('writer-status-0', 100, writer=(probe, 'drain:0')), 0)
    sent('stderr-limit', MIB + 1, 22, 20).expect(children=[], mask_before=None, used={'stderr': MIB + 1}, **nothing)
    whole(sent('stdout-ignores-stderr-limit', MIB + 1), MIB + 1).expect(used={})
    for number in STOP_SIGNALS:
        c = sent('signal-' + signal.Signals(number).name.lower(), 4 * MIB, 0, 20)
        c.expect(children=[-15], received=True, stderr_len=0, mask_commit=[False] * 3)
        c.partial, c.trigger = 'stdout', ('stdout', number)
    c = sent('signal-code-22', MIB, 22, 20).expect(children=[-15], received=True, stdout_len=0)
    c.partial, c.trigger = 'stderr', ('stderr', signal.SIGTERM)
    c = sent('then-cleanup', 100).cleanup().expect('ok', 'ok', temp=None, children=[0])
    c.temp = c.dir / 'temp'
    c.setup = lambda c=c: (c.dir / 'temp').mkdir()
    c = whole(sent('after-process', 100), 100).expect('ok', 'ok', children=[0, 0])
    c.child('exit', 0)
    c.ops.reverse()

    # ------------------------------------------------ writer
    def written(name, *args, feed=0, exit=0):
        c = case('writer', name)
        c.writer_args, c.feed = args, feed
        return c.expect(exit=exit)

    for name, args in (('no-argument', ()), ('unknown', ('stdin',)), ('empty', ('',)),
                       ('two-arguments', ('stdout', 'stdout'))):
        written('argument-' + name, *args, feed=10, exit=20).expect(**nothing)
    for name in ('stdout', 'stderr'):
        for size in (0, 1, 65537, MIB):
            other = 'stdout' if name == 'stderr' else 'stderr'
            written('%s-%d' % (name, size), name, feed=size).expect(**{name + '_len': size, other + '_len': 0})
        written(name + '-nonblocking', name, feed=MIB).expect(**{name + '_len': MIB}).sinks = {name: 'nonblock'}
        c = written(name + '-closed-midway', name, feed=4 * MIB, exit=20).expect(received=True)
        c.partial, c.trigger = name, (name, 'close')
        c = written(name + '-file-size-limit', name, feed=4096, exit=20).expect(**{name + '_len': 1024})
        c.sinks, c.launch = {name: 'file'}, ['--fsize', '1024']
    for number, code in ((signal.SIGINT, 20), (signal.SIGTERM, -15), (signal.SIGHUP, -1)):
        c = written(signal.Signals(number).name.lower(), 'stdout', feed=4096, exit=code)
        c.expect(stdout_len=4096, stderr_len=0)
        c.trigger, c.feed_after = ('stdout', number), 'never'
    c = written('sigint-ignored', 'stdout', feed=4096).expect(stdout_len=8192, stderr_len=0)
    c.trigger, c.feed_after, c.launch = ('stdout', signal.SIGINT), 'rest', ['--ignore', str(int(signal.SIGINT))]
    c = written('regular-file', 'stdout', feed=70000).expect(stdout_len=70000)
    c.sinks = {'stdout': 'file'}
    c = written('tty', 'stdout', feed=100)
    c.sinks = {'stdout': 'tty'}
    c = written('locale-c', 'stdout', feed=300).expect(stdout_len=300)
    c.env = [b'LC_ALL=C']
    if LINUX:
        written('device-full', 'stdout', feed=100, exit=20).sinks = {'stdout': 'full'}
    return cases


# ---------------------------------------------------------------- 実行

class Tools:
    """専用の一時フォルダと、探り役・2 つの駆動役の起動の引数。"""

    def __init__(self, root, native, compiler):
        self.root = Path(root)
        self.cases, self.meta = self.root / 'c', self.root / 'm'
        self.cases.mkdir()
        self.meta.mkdir()
        self.probe = self.root / 'probe'
        built = run_command([compiler, '-Wall', '-Wextra', '-Werror', '-O1', '-o', str(self.probe), str(PROBE_SOURCE)],
                            cwd=self.root, timeout=120)
        if built.returncode != 0:
            raise CheckError('探り役を組めない: ' + built.stderr.decode('utf-8', 'replace'))
        (self.root / 'plain').write_text('x')
        python = [sys.executable, '-I', '-B']
        self.drivers = {'legacy': python + [str(Path(__file__).resolve()), '--legacy-driver'],
                        'native': [str(native), '--driver']}
        self.writers = {'legacy': python + [str(LEGACY_WRITER)], 'native': [str(native), '--writer']}


def remove_tree(path):
    """読めないフォルダも含めて消す(リンクは辿らない)。"""
    if not os.path.lexists(path): return
    for folder, names, _ in os.walk(path):
        for name in names:
            item = os.path.join(folder, name)
            if not os.path.islink(item): os.chmod(item, 0o700)
    shutil.rmtree(path)


class Sink:
    """駆動役へ渡す送出先 1 つ。書く側の fd を最後まで持ち、旗を前後で比べる。"""

    def __init__(self, kind, path):
        self.kind, self.path, self.data, self.read_fd = kind, path, bytearray(), None
        if kind == 'file':
            self.fd = os.open(path, os.O_CREAT | os.O_TRUNC | os.O_WRONLY | os.O_CLOEXEC, 0o600)
        elif kind == 'full':
            self.fd = os.open('/dev/full', os.O_WRONLY | os.O_CLOEXEC)
        elif kind == 'tty':
            self.read_fd, self.fd = pty.openpty()
        else:
            self.read_fd, self.fd = os.pipe()
            os.set_blocking(self.read_fd, False)
            if kind in ('nonblock', 'jammed'): os.set_blocking(self.fd, False)
            if kind == 'jammed':
                try:
                    while True: os.write(self.fd, b'f' * 4096)
                except BlockingIOError: os.set_blocking(self.fd, True)
        # nonblock は、書く側が一度詰まるまで読まない(EAGAIN を必ず起こす)。jammed と tty は終わるまで読まない。
        self.hold = kind in ('nonblock', 'jammed', 'tty')
        self.before = self.flags()

    def flags(self):
        return fcntl.fcntl(self.fd, fcntl.F_GETFL) & ~WRITTEN_FLAG

    def pump(self):
        """読める分を読む。読めたら真。"""
        if self.read_fd is None or self.kind == 'tty': return False
        try: block = os.read(self.read_fd, 1 << 18)
        except BlockingIOError: return False
        self.data += block
        return bool(block)

    def close_reader(self):
        os.close(self.read_fd)
        self.read_fd = None

    def finish(self):
        """終わった後に残りを読み切る。"""
        if self.kind == 'tty':
            read = support_proc.read_until_marker(self.read_fd, self.fd, lambda: True, prefix=b'r4d2b-end-',
                                                  select_wait=.1, marker_timeout=30)
            if read.reason is not None: raise CheckError('端末を読み切れない: %s' % (read,))
            self.data += read.data
        while self.pump(): pass

    def digest(self):
        if self.kind == 'file':
            hasher, size = hashlib.sha256(), 0
            with open(self.path, 'rb') as handle:
                for block in iter(lambda: handle.read(MIB), b''):
                    hasher.update(block)
                    size += len(block)
            return size, hasher.hexdigest()
        return len(self.data), hashlib.sha256(self.data).hexdigest()

    def close(self):
        if self.read_fd is not None: self.close_reader()
        os.close(self.fd)
        if self.kind == 'file': os.unlink(self.path)


class Feeder:
    """書く役の標準入力。`after` が 'rest' なら、操作の後に続きを同じ量だけ渡して閉じる。'never' なら閉じない。"""

    def __init__(self, size, after):
        self.child_fd, self.fd = os.pipe()
        os.set_blocking(self.fd, False)
        self.data, self.after = memoryview(pattern(size)), after

    def pump(self, acted):
        if self.fd is None: return False
        if self.data:
            try: count = os.write(self.fd, self.data[:65536])
            except BlockingIOError: return False
            except BrokenPipeError:
                self.close()
                return False
            self.data = self.data[count:]
            return True
        if self.after == 'rest' and acted:
            self.data, self.after = memoryview(pattern(4096)), None
        elif self.after is None:
            self.close()
        return False

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


def execute(case, argv, side):
    """駆動役か書く役を 1 回流し、外から見た欄を返す。"""
    sinks = {name: Sink(case.sinks.get(name, 'pipe'), case.tools.meta / ('%s.%s.%s' % (case.key, side, name)))
             for name in ('stdout', 'stderr')}
    feeder = Feeder(case.feed, case.feed_after) if case.writer_args is not None else None
    options = {} if case.umask is None else {'umask': case.umask}
    process, acted, timed_out = None, False, False
    try:
        started = time.monotonic()
        process = subprocess.Popen(argv, cwd=case.cwd or case.dir, env={}, start_new_session=True,
                                   stdin=feeder.child_fd if feeder else subprocess.DEVNULL,
                                   stdout=sinks['stdout'].fd, stderr=sinks['stderr'].fd, **options)
        if feeder: os.close(feeder.child_fd)
        while process.poll() is None:
            if time.monotonic() - started > case.max_seconds + 30:
                timed_out = True
                break
            busy = feeder.pump(acted) if feeder else False
            for sink in sinks.values():
                if sink.kind == 'nonblock' and sink.hold and not select.select([], [sink.fd], [], 0)[1]:
                    sink.hold = False
                if not sink.hold: busy = sink.pump() or busy
            if case.trigger and not acted and len(sinks[case.trigger[0]].data) >= 4096:
                sink, action = sinks[case.trigger[0]], case.trigger[1]
                acted = True
                if action == 'close':
                    sink.close_reader()
                else:
                    os.kill(process.pid, action)
                    # 信号の後に読み続けると、止まる前に送り終わりうる。
                    sink.hold = case.partial is not None
            if case.on_file and not acted and os.path.exists(case.on_file[0]):
                os.kill(process.pid, case.on_file[1])
                acted = True
            if not busy: time.sleep(.002)
        elapsed = time.monotonic() - started
        leftover = [] if not timed_out else ['時間切れ']
        if timed_out: stop_group(process)
        gone, seen = group_ended(process.pid)
        if not gone:
            leftover.append('群 %d: %s' % (process.pid, seen))
            stop_group(process)
        for sink in sinks.values(): sink.finish()
        if (case.trigger or case.on_file) and not acted: leftover.append('操作を行わずに終わった')
        value = {'exit': process.returncode, 'in_time': elapsed <= case.max_seconds, 'leftover': leftover,
                 'received': None, 'records': [],
                 'flags': {name: [sink.before, sink.flags()] for name, sink in sinks.items()}}
        for name, sink in sinks.items():
            value[name + '_len'], value[name + '_sha'] = sink.digest()
            if case.partial == name:
                data = bytes(sink.data)
                value['received'] = len(data) >= 4096 and data == pattern(len(data))
                value[name + '_len'] = value[name + '_sha'] = None
            if case.state_sink == name:
                # 環境の並びは比べないので、中身は状態として比べる。
                value['records'] = [probe_state(line, case.added[side]) for line in bytes(sink.data).splitlines()]
                value[name + '_len'] = value[name + '_sha'] = None
        return value
    finally:
        if process is not None and process.poll() is None: stop_group(process)
        if feeder: feeder.close()
        for sink in sinks.values(): sink.close()


def stop_group(process):
    """自分が作った群だけを止め、直接の子を回収する。"""
    try: support_proc.signal_group(process.pid, signal.SIGKILL, reap=process.poll)
    except ProcessLookupError: pass
    process.wait(timeout=30)


def group_ended(pgid, timeout=10):
    """駆動役が終わった後、その群に何も残らないか。孤児の回収は OS が行うので、短い間だけ待つ。"""
    deadline = time.monotonic() + timeout
    while True:
        gone, seen = support_proc.group_gone(pgid)
        if gone or time.monotonic() >= deadline: return gone, seen
        time.sleep(.01)


def remove_outside_temp(case, raw):
    """候補 /tmp などに作られた一時フォルダを、パスと中身を確かめてから消す。"""
    if raw['temp'] is None: return
    path = os.fsdecode(bytes.fromhex(raw['temp']))
    if os.path.commonpath((path, str(case.dir))) == str(case.dir): return
    info = os.lstat(path)
    if (os.path.dirname(path) not in {os.path.realpath(p) for p in ('/tmp', '/var/tmp', '/usr/tmp')}
            or not TEMP_NAME.fullmatch(os.path.basename(path)) or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.geteuid()):
        raise CheckError('知らない場所の一時フォルダ: %r' % path)
    os.rmdir(path)


def reopen_left(case, raw):
    """一時フォルダに残った link と probe だけを読めるようにし、元の権限(相対パス → 権限)を返す。リンクは辿らない。"""
    folder = Path(os.fsdecode(bytes.fromhex(raw['temp'] or '')))
    if (folder.parent != case.dir / 'one' or not TEMP_NAME.fullmatch(folder.name)
            or not stat.S_ISDIR(os.lstat(folder).st_mode)):
        raise CheckError('知らない場所の一時フォルダ: %r' % str(folder))
    modes = {}
    for name, right_kind in (('link', stat.S_ISLNK), ('probe', stat.S_ISREG)):
        item = folder / name
        if not os.path.lexists(item):
            raise CheckError('%s が残っていない(操作の結果 %s)' % (name, outcomes(raw['ops'])))
        mode = os.lstat(item).st_mode
        if not right_kind(mode): raise CheckError('%s の種類が違う: %o' % (name, mode))
        modes[item.relative_to(case.dir).as_posix()] = stat.S_IMODE(mode)
        os.chmod(item, 0o600, follow_symlinks=False)
    return modes


def run_side(case, side):
    tools, modes = case.tools, {}
    remove_tree(case.dir)
    case.dir.mkdir(parents=True)
    case.setup()
    environment = tools.meta / (case.key + '.env')
    environment.write_bytes(b''.join(item + b'\0' for item in case.entries()))
    launch = [str(tools.probe), 'launch', '--env', str(environment), *case.launch, '--']
    if case.writer_args is not None:
        raw = dict.fromkeys(DRIVER_FIELDS)
        value = execute(case, launch + tools.writers[side] + list(case.writer_args), side)
    else:
        spec, report = (tools.meta / ('%s.%s.%s' % (case.key, side, name)) for name in ('case', 'result'))
        spec.write_text(json.dumps(case.spec()))
        # umask 0777 の条件でも読めるよう、先に作っておく(駆動役は上書きする)。
        report.write_bytes(b'')
        value = execute(case, launch + tools.drivers[side] + [str(spec), str(report)], side)
        text = report.read_text()
        if not text:
            raise CheckError('%s の駆動役が結果を書かずに終わった(終了値 %s)' % (side, value['exit']))
        raw = json.loads(text)
        value['leftover'] += ['子 %d' % pid for pid in raw['pids'] if not support_proc.wait_absent(pid, timeout=10)]
        remove_outside_temp(case, raw)
        if case.left_unreadable: modes = reopen_left(case, raw)
        raw = normalize(raw, state=case.state, added=case.added[side])
    for folder in case.reopen: os.chmod(folder, 0o700)
    if case.state_log is not None and case.state_log.exists():
        value['records'] = [probe_state(line, case.added[side])
                            for line in case.state_log.read_bytes().splitlines()]
        # 一時フォルダの名前を含むので、木としては比べない。
        case.state_log.unlink()
    tree = snapshot_tree(case.dir)
    for name, mode in modes.items(): tree[name]['mode'] = mode
    tree = {fixed_names(name): item for name, item in tree.items()}
    value['tree'] = sorted(item['kind'] for item in tree.values()) if case.count_only else tree
    value.update(raw)
    remove_tree(case.dir)
    return value


ATTEMPTS = 3


def unstarted(case, old, new):
    """予算が子の起動の前に切れた版の並び。ほかの欄に違いがあれば、空にする(流し直さずに不合格にする)。"""
    if not case.short_budget: return []
    sides = [label for label, value in (('旧版', old), ('Rust', new)) if value['children'] == []]
    want = case.rule['expect']['children']
    filled = [dict(value, children=want) if value['children'] == [] else value for value in (old, new)]
    return sides if sides and not compare(case.rule, *filled) else []


def run_case(case):
    started = time.monotonic()
    case.key = case.name.replace('/', '.')
    try:
        for number in range(1, ATTEMPTS + 1):
            old, new = run_side(case, 'legacy'), run_side(case, 'native')
            problems = compare(case.rule, old, new)
            sides = unstarted(case, old, new) if problems else []
            if not sides or number == ATTEMPTS: break
            # 機械の一時的な遅れで、予算が子の起動の前に切れた回だけ、両版を流し直す(#618)。
            print('流し直し %s: %s の予算が、子の起動の前に切れた(%d/%d 回目)' % (case.name, '・'.join(sides), number, ATTEMPTS),
                  file=sys.stderr, flush=True)
    except (CheckError, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        problems = ['流せなかった: %s: %s' % (type(error).__name__, error)]
    return case, problems, time.monotonic() - started


def added_line(cases):
    """環境の比較から外した変数の、回数と値の種類の 1 行。要約の行とは違う頭にする(build.py が要約の行を数える)。"""
    parts = []
    for side, label in (('legacy', '旧版'), ('native', 'Rust')):
        values = [value for case in cases for value in case.added[side]]
        parts.append('%s %d 回(値 %s)' % (label, len(values), short(sorted(set(values))) if values else 'なし'))
    return 'R4D-2b で比較から外した %s: %s' % (ADDED[:-1], '・'.join(parts))


def run_selftest():
    """比較器の自己検査。1 件も流れないか、1 件でも落ちれば失敗。"""
    result = run_command([sys.executable, '-B', str(SELFTEST)], cwd=ROOT, timeout=300)
    text = result.stderr.decode('utf-8', 'replace')
    ran = re.search(r'^Ran ([0-9]+) tests? in ', text, re.MULTILINE)
    if result.returncode != 0 or not ran or int(ran[1]) == 0 or not re.search(r'^OK$', text, re.MULTILINE):
        raise CheckError('比較器の自己検査が通らない:\n' + text)
    print('R4D-2b の自己検査: %s 件合格' % ran[1], flush=True)


def run_all(native, only):
    started = time.monotonic()
    compiler = check_prerequisites()
    native = Path(native).resolve(strict=True)
    if only is None: run_selftest()
    root = os.path.realpath(tempfile.mkdtemp(prefix='r4d2b-'))
    mismatched, spent = 0, dict.fromkeys(GROUPS, 0.0)
    try:
        cases = build_cases(Tools(root, native, compiler))
        names = [case.name for case in cases]
        if len(set(names)) != len(names): raise CheckError('同じ名前の条件がある')
        if only is not None: cases = [case for case in cases if case.name.startswith(only)]
        counts = {}
        for case in cases: counts[case.group] = counts.get(case.group, 0) + 1
        with ThreadPoolExecutor(WORKERS) as pool:
            for case, problems, seconds in pool.map(run_case, cases):
                spent[case.group] += seconds
                if problems:
                    mismatched += 1
                    print('不一致 %s:\n  %s' % (case.name, '\n  '.join(problems)), file=sys.stderr, flush=True)
        for group in GROUPS:
            if group in counts:
                print('R4D-2b の組 %s: %d 件・のべ %.1f 秒' % (group, counts[group], spent[group]), flush=True)
        if not LINUX: print(added_line(cases), flush=True)
        shortage = check_counts(counts) if only is None else []
        for problem in shortage: print(problem, file=sys.stderr, flush=True)
    finally:
        remove_tree(root)
    seconds = time.monotonic() - started
    if only is not None:
        print('R4D-2b の一部だけを流した: %d 件・不一致 %d 件・%.1f 秒' % (len(cases), mismatched, seconds))
        return 0 if cases and not mismatched else 1
    print('R4D-2b の比較: 入力 %d 件・不一致 %d 件・%.1f 秒' % (len(cases), mismatched, seconds), flush=True)
    return 1 if mismatched or shortage else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--native', required=True)
    parser.add_argument('--only')
    args = parser.parse_args(argv)
    try:
        return run_all(args.native, args.only)
    except CheckError as error:
        print('ERROR: %s' % error, file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
