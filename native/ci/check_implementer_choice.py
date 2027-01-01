#!/usr/bin/env python3
"""R4K(#588)の比較器: 旧 `implementer-choice.py` と、Rust の検査専用の入口 `implementer_choice_contract` を比べる。

    python3.10 -B native/ci/check_implementer_choice.py --fixture <implementer_choice_contract の絶対パス>

- 自分を動かした Python(本家 CPython 3.10.11 と PyYAML 6.0.3)で旧版を動かす。版が違う・root・`cc` が無いときは失敗にする。
- 1 件ごとに、同じリポジトリと同じパスを旧版 → Rust の順に使う。間に、設定の置き場(`area`)だけを作り直す。
- 比べる物: 終了値・標準出力・標準エラー・残ったファイル・起動した道具(git・grep)と 2 つの子の記録・残った子の数。
- 件は `implementer_choice_fixtures/cases.py`、固定期待は同じフォルダの `cases.json`(旧版から `--write-expectations` で作る)。
- 認めた差は `Case.admit` を持つ件だけで、旧版と Rust の期待を 1 件ずつ持つ。
  本物の Mac では、`DARWIN_SAME` の件に差が無いので、普通の件と同じ全部の一致を求める。
- 利用者の本物の保存ファイルは、始めと終わりに `lstat` するだけで、中身は読まない。変わっていれば不合格にする。
- Mac では、`secret-set` を固定期待と比べる(bash 4 以上と GNU の grep が無いため)。`grep` は `fake_grep.py` を使う。
  `R4K_SIMULATE_MAC=1` は Linux でこの経路を流す(合格でも終了 3)。
- `--measure-real-grep <回数>` は、比べずに、本物の `grep` で SIGPIPE が起きないことを測る(終了 3 が、0 回だったとき)。
- 旧版を動かす bash が基準の版(5.2.21)でない Linux では、ほかに違いが無くても、全件の比較を不合格にする。
- 最後の行は `合格: <N> 件(未実施 <M> 件)`(終了 0)か、`不合格: …`(終了 1)。
"""
import argparse
import ast
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import resource
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
FIXTURES = HERE / 'implementer_choice_fixtures'
sys.path[:0] = [str(ROOT / 'scripts'), str(HERE), str(FIXTURES)]
import cases as inventory  # noqa: E402
from check_r4n import STDLIB_SHA256  # noqa: E402
from check_r4u import direct_executable  # noqa: E402
import support_proc  # noqa: E402

SCRIPTS = ROOT / 'plugins/dev-workflow/skills/do-task/scripts'
LEGACY = SCRIPTS / 'implementer-choice.py'
LEGACY_SHA256 = {
    'implementer-choice.py': '1d5ae653a25e7345932532c483aae2219a86518cdb2c0dc7a94159d42c2c45fb',
    'secret-profiles.py': '5f0b2dbb4ebbe48bbbab45745b666b29f3e76700c914efbbf598baf453b45794',
    'diff-snapshot.sh': 'fb5cd51906780495d0af7bb87a187c4b90cd10df8fdb94712d46607f9538414e',
}
EXPECTATIONS = FIXTURES / 'cases.json'
REAL_MAC = sys.platform == 'darwin'
SIMULATED = os.environ.get('R4K_SIMULATE_MAC') == '1' and not REAL_MAC
MAC = REAL_MAC or SIMULATED
HOOKS_ENV = 'DEV_WORKFLOW_R4K_TEST_HOOKS'
TOOLS = ('git', 'grep', 'bash', 'python3', 'sh')
FORBIDDEN = {'bash', 'python3', 'sh'}
CHILD_LABELS = ('secret-profiles.py', 'diff-snapshot.sh')
# Python が Mac でだけ子の環境に足す変数(2026-11-12 02:41 の決定)。
MAC_ONLY_ENV = {b'__CF_USER_TEXT_ENCODING'}
# 中の grep の `SHLVL` は bash の版で変わる。Rust は基準の版に合わせてある(2026-11-12 00:35 の決定)。
BASE_BASH = '5.2.21'
SIGNAL_DELAY = 0.5  # `SIGINT` を、道具が動き始めた印から待つ秒数(起動の途中に届く競り合いは比べない)
SYSTEM_GREP_CASE = 'tools-mac-system-grep'
FILE_LINE = re.compile(rb'^  File "([^"\n]*)", line (\d+), in ([^\n]*)$', re.M)
THREAD = re.compile(rb'Current thread 0x([0-9a-f]+) \(most recent call first\):')
TEMPORARY = re.compile(r'^\.implementer-choice\.json\.(\d+)\.tmp$')
USAGE_ERROR = 'ERROR [implementer-choice] 機密の glob を正規表現にできない(diff-snapshot.sh の終了コード 2)\n'.encode()
FLAKY_STARTS = 6  # 旧版も揺れる 2 件で、Rust が終了コード 2 で止まる回の、中の grep の起動の回数(型の確かめ 1 回と、5 本のパス)
# 同じ件の短い文の側で、Rust が -13 で落ちる回の起動の回数(2026-12-27 の決定)。型の確かめ 1 回の後、5 本のパスのどの書き込みで落ちるかで変わる。
FLAKY_BROKEN_STARTS = frozenset(range(2, 7))
BROKEN_PIPE = 'ERROR [implementer-choice] 機密の glob を正規表現にできない(diff-snapshot.sh の終了コード -13)\n'.encode()
SMALL = 400  # 固定期待に字面で置く長さの上限(超える物は SHA-256 と長さ)


class Failure(Exception):
    """比較の不合格(skip にしない)。"""


@dataclass
class Result:
    rc: int
    stdout: bytes
    stderr: bytes
    files: dict = field(default_factory=dict)
    calls: list = field(default_factory=list)      # 記録係の記録(起動の順)
    children: list = field(default_factory=list)   # 2 つの子の起動の記録
    left: int = 0                                  # 終わった後も動いていた道具の数


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


# ---------------------------------------------------------------- 前提

def check_python():
    if os.geteuid() == 0:
        raise Failure('root では流さない(権限の件が比べられない)')
    if platform.python_version() != '3.10.11' or platform.python_implementation() != 'CPython':
        raise Failure(f'旧版を動かす Python は本家 CPython 3.10.11 にする(実際は {platform.python_version()})')
    base = os.path.dirname(os.__file__)
    wrong = [name for name, value in STDLIB_SHA256.items() if digest(Path(base, name).read_bytes()) != value]
    if wrong:
        raise Failure(f'標準ライブラリが本家 3.10.11 と違う: {wrong}')
    try:
        import yaml
    except ImportError:
        raise Failure('PyYAML が無い(requirements-dev.txt を入れる)') from None
    if yaml.__version__ != '6.0.3':
        raise Failure(f'PyYAML は 6.0.3 にする(実際は {yaml.__version__})')


def check_legacy(folder=SCRIPTS):
    for name, value in LEGACY_SHA256.items():
        if digest((folder / name).read_bytes()) != value:
            raise Failure(f'旧版の {name} の SHA-256 が、固定した値と違う')


def check_sources(crates=ROOT / 'native/crates', legacy=LEGACY):
    """差し込みの名前が検査専用の入口だけにあることと、ランナーの一覧が旧版と同じことを、字面で確かめる。"""
    names = {str(path.relative_to(crates)) for path in crates.rglob('*.rs') if b'DEV_WORKFLOW_R4K' in path.read_bytes()}
    if names != {'cli/examples/implementer_choice_contract.rs'}:
        raise Failure(f'差し込みの名前を持つファイルが、検査専用の入口だけでない: {sorted(names)}')
    old = None
    for node in ast.parse(legacy.read_bytes()).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], 'id', '') == 'RUNNER_CONFIG_DIRS':
            old = ast.literal_eval(node.value)
    found = []
    for path in sorted((crates / 'cli/src/commands/implementer_choice').rglob('*.rs')):
        found += re.findall(r'RUNNER_CONFIG_DIRS\s*:[^=]*=\s*&?\[(.*?)\]\s*;', path.read_text(), re.S)
    new = [{name: tuple(re.findall(r'"([^"]*)"', values)) for name, values in re.findall(r'\(\s*"([^"]*)"\s*,\s*&?\[(.*?)\]', text, re.S)}
           for text in found]
    if old is None or new != [old]:
        raise Failure(f'RUNNER_CONFIG_DIRS が旧版と違う: 旧版 {old}・Rust {new}')


def real_store_places(environ=None):
    environ = os.environ if environ is None else environ
    xdg = environ.get('XDG_CONFIG_HOME', '')
    base = Path(xdg if xdg.startswith('/') else Path(environ.get('HOME') or os.path.expanduser('~')) / '.config')
    return base / 'dev-workflow', base / 'dev-workflow' / inventory.STORE


def look(places):
    """有無・番号・大きさ・時刻だけを見る(中身は読まない)。"""
    seen = []
    for path in places:
        try:
            info = os.lstat(path)
            seen.append((info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns))
        except OSError as error:
            seen.append(type(error).__name__)
    return seen


# ---------------------------------------------------------------- 件の一覧と固定期待

def inventory_facts(cases):
    groups = {}
    for group in inventory.GROUPS:
        names = [case.name for case in cases if case.group == group]
        groups[group] = {'count': len(names), 'names_sha256': digest('\n'.join(names).encode())}
    return {
        'total': len(cases), 'groups': groups,
        'admitted': {case.name: case.admit['why'] for case in cases if case.admit},
        'direct_secret_set': sorted(case.name for case in cases if case.direct and secret_set(case)),
        'may_break': sorted(case.name for case in cases if case.name in inventory.MAY_BREAK),
        'legacy_flaky': sorted(case.name for case in cases if case.name in inventory.LEGACY_FLAKY),
        'darwin_same': sorted(case.name for case in cases if case.name in inventory.DARWIN_SAME and case.admit and not secret_set(case)),
        'mac_not_run': {case.name: sorted(case.needs) for case in cases if case.needs},
        'simulated_not_run': {SYSTEM_GREP_CASE: ['system-grep']},  # 模擬には、Mac に元からある grep が無い
    }


def check_inventory(cases, expected):
    facts = inventory_facts(cases)
    empty = [name for name, value in facts['groups'].items() if not value['count']]
    if empty:
        raise Failure(f'0 件の群がある: {empty}')
    for key, value in facts.items():
        if value != expected.get(key):
            raise Failure(f'件の一覧が固定期待と違う({key})')
    if set(expected.get('old', ())) != {case.name for case in cases}:
        raise Failure('固定期待の件の名前が、一覧と違う')


def secret_set(case):
    return case.group in ('secret', 'tools') or case.name in SECRET_NAMES


SECRET_NAMES = set()


def note_secret(cases):
    """`part`・`runtime` の件のうち `secret-set` を流す物の名前を控える(引数を作らずに、関数の名前で見分ける)。"""
    for case in cases:
        if callable(case.argv) and case.argv.__name__ == 'secret':
            SECRET_NAMES.add(case.name)


# ---------------------------------------------------------------- 1 回の起動

def bash_version(path):
    """旧版を動かす bash の版(`BASH_VERSINFO` の始めの 3 つ)。取れなければ失敗にする。"""
    try:
        done = subprocess.run([path, '-c', 'printf "%s.%s.%s" "${BASH_VERSINFO[0]}" "${BASH_VERSINFO[1]}" "${BASH_VERSINFO[2]}"'],
                              env={'LC_ALL': 'C', 'PATH': '/usr/bin:/bin'}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Failure(f'bash の版を取れない({path}): {type(error).__name__}') from None
    if done.returncode or not re.fullmatch(rb'[0-9]+\.[0-9]+\.[0-9]+', done.stdout):
        raise Failure(f'bash の版を取れない({path}): 終了 {done.returncode}・{done.stdout[:80]!r}')
    return done.stdout.decode()


class Bench:
    """全部の件で共有する物(作業の場所・記録係・ひな形のリポジトリ)。"""

    def __init__(self, base, fixture, self_compare=False):
        self.base, self.fixture, self.self_compare = Path(base), fixture, self_compare
        import sysconfig
        self.python = direct_executable(sys.executable, sys.base_prefix, sysconfig.get_config_var('PYTHONFRAMEWORK') or '', REAL_MAC)
        cc = shutil.which('cc')
        if cc is None:
            raise Failure('C のコンパイラ cc が無い')
        self.recorder = self.base / 'recorder'
        done = subprocess.run([cc, '-O1', '-Wall', '-Wextra', '-Werror', '-o', str(self.recorder), str(FIXTURES / 'recorder.c')],
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if done.returncode:
            raise Failure(f'記録係を組めない: {done.stdout[-600:]!r}')
        self.real = {name: shutil.which(name) for name in TOOLS}
        lost = [name for name, path in self.real.items() if path is None]
        if lost:
            raise Failure(f'道具が無い: {lost}')
        self.real['python3'] = self.python
        self.system_grep = self.real['grep']
        # 旧版どうしの比較と、旧版の `secret-set` を流さない Mac では、版に依る違いが出ない。
        self.bash = None if MAC or self_compare else bash_version(self.real['bash'])
        self.any_level = self.bash is not None and self.bash != BASE_BASH
        self.fake_grep = self.base / 'fake-grep'
        self.fake_grep.write_text(f'#!{self.python} -IB\n' + (FIXTURES / 'fake_grep.py').read_text())
        self.fake_grep.chmod(0o755)
        if MAC:
            self.real['grep'] = str(self.fake_grep)
        self.template = self.base / 'template'
        world = inventory.World(self.base, self.template, self.real['git'])
        world.git(self.base, 'init', '-q', '--template=', str(self.template))
        (self.template / 'base.md').write_text('x\n')
        world.git(self.template, 'add', 'base.md')
        world.git(self.template, 'commit', '-qm', 'base')
        self.dirs = sorted({os.path.dirname(os.__file__), os.path.realpath(os.path.dirname(os.__file__))}, key=len, reverse=True)

    def world(self, case):
        root = self.base / 'case' / case.name
        root.mkdir(parents=True)
        world = inventory.World(root, self.template, self.real['git'])
        world.note['grep'] = self.real['grep']
        (world.shim / 'bin').mkdir(parents=True)
        for name in TOOLS:
            if name not in case.path_only:
                os.link(self.recorder, world.shim / 'bin' / name)
        world.sync.mkdir()
        if case.world:
            case.world(world)
        return world


def base_env(world):
    return {'PATH': f'{world.shim}/bin:/usr/bin:/bin', 'LC_ALL': 'C', 'HOME': str(world.home), 'XDG_CONFIG_HOME': str(world.config),
            'TMPDIR': str(world.tmp), 'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull,
            'GIT_CEILING_DIRECTORIES': str(world.root)}


def case_env(case, world):
    env = base_env(world)
    extra = case.env(world) if callable(case.env) else case.env
    for key, value in (extra or {}).items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    return {os.fsencode(key): os.fsencode(value) for key, value in env.items()}


def reset_shim(world):
    for name in ('log.jsonl', 'failed'):
        (world.shim / name).unlink(missing_ok=True)
    for item in world.shim.glob('stdin.*'):
        item.unlink()
    procs = world.shim / 'procs'
    if procs.exists():
        shutil.rmtree(procs)
    procs.mkdir()
    for item in world.sync.iterdir():
        item.unlink()


def write_conf(bench, case, world, rules):
    lines = [f'real\t{name}\t{path}' for name, path in bench.real.items()]
    lines.append('stdin\t' + ('pass' if case.pass_stdin else 'record'))
    lines += ['\t'.join(('rule', *rule)) for rule in rules]
    (world.shim / 'conf').write_text('\n'.join(lines) + '\n')


def snapshot(root):
    """残ったファイル(種類・権限・中身・リンクの数)。一時ファイルの名前の番号は固定名にする。読めない物は、控えてから開けて読む。"""
    seen = {}

    def visit(path, name):
        info = os.lstat(path)
        mode = stat.S_IMODE(info.st_mode)
        if stat.S_ISLNK(info.st_mode):
            seen[name] = ('link', os.readlink(path))
        elif stat.S_ISDIR(info.st_mode):
            seen[name] = ('dir', mode)
            os.chmod(path, 0o700)
            for item in sorted(os.listdir(path)):
                text = os.fsdecode(item)
                found = TEMPORARY.match(text)
                visit(os.path.join(path, item), f'{name}/.{inventory.STORE}.@PID@.tmp' if found and found.group(1) != '1' else f'{name}/{text}')
        elif stat.S_ISREG(info.st_mode):
            if not info.st_mode & 0o400:
                os.chmod(path, 0o600)
            with open(path, 'rb') as handle:
                seen[name] = ('file', mode, info.st_nlink, handle.read())
        else:
            seen[name] = ('other', stat.S_IFMT(info.st_mode), mode)
    visit(os.fsencode(root), '')
    return seen


def fingerprint(root, skip):
    """準備した物(リポジトリなど)が変わらないことの確かめ(権限を変えずに見る)。"""
    seen = {}
    for folder, names, files in os.walk(os.fsencode(root)):
        if folder == os.fsencode(root):
            names[:] = [name for name in names if os.fsdecode(name) not in skip]
        for name in names + files:
            path = os.path.join(folder, name)
            try:
                info = os.lstat(path)
            except PermissionError:
                continue
            seen[path] = (info.st_ino, info.st_mode, info.st_size if not stat.S_ISDIR(info.st_mode) else 0, info.st_mtime_ns)
    return seen


def read_calls(world):
    path = world.shim / 'log.jsonl'
    if (world.shim / 'failed').exists():
        raise Failure('記録係が失敗した: ' + (world.shim / 'failed').read_text()[:300])
    calls = []
    for line in path.read_text().splitlines() if path.exists() else ():
        call = json.loads(line)
        env = {}
        for item in call['env']:
            key, _, value = bytes.fromhex(item).partition(b'=')
            env[key] = value
        call['env'] = env
        call['argv'] = [bytes.fromhex(item) for item in call['argv']]
        call['cwd'] = bytes.fromhex(call['cwd'])
        call['data'] = (world.shim / call['stdin']).read_bytes() if call['stdin'] else None
        calls.append(call)
    return calls


def read_children(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def settle(world, calls):
    """動き続ける道具を数えてから、自分の物だけを止める。戻り値は、止めるまで動いていた数。"""
    records = sorted((world.shim / 'procs').glob('*.json'))
    # 群ごと止められた物が消えるまでの短い間は、残ったと数えない。1 秒で消えなくても、終わる途中の物だけなら待つ(#623)。
    started = time.monotonic()
    while True:
        running = [(path, value[0]) for path in records if (value := support_proc.read_record(path)) and support_proc.owned(world.root, *value)]
        spent = time.monotonic() - started
        if not running or spent > 20 or spent > 1 and not all(support_proc.ending(pid) for _, pid in running):
            break
        time.sleep(0.02)
    if running and support_proc.cleanup(world.root, records=[path for path, _ in running]):
        raise Failure('動き続ける道具を止められない')
    # 道具を起動した子(旧版の Python・bash など)が、記録を書き終えて消えるまで待つ。
    for call in calls:
        for pid in (call['pid'], call['ppid']):
            if pid > 1 and not support_proc.wait_absent(pid, 20) and pid != os.getpid():
                raise Failure(f'道具か、その親の番号 {pid} が残っている')
    return len(running)


def run_side(bench, case, world, side, argv):
    """片側を 1 回流す。side は 'old' か 'new'。argv が None なら、件の引数を作る。戻り値は (引数, Result, 始め, 終わり)。"""
    world.reset()
    if case.place:
        case.place(world)
    reset_shim(world)
    made = [os.fsencode(item) for item in (case.argv(world) if callable(case.argv) else case.argv)]
    if argv is not None and made != argv:
        raise Failure('置き場を作り直すと、引数が変わる(件の作り方の誤り)')
    legacy = side == 'old' or bench.self_compare
    env = case_env(case, world)
    if b'DEV_WORKFLOW_R4K' in b'\0'.join(env):
        raise Failure('件の環境に、差し込みの名前がある')
    hooks = dict(case.hooks or {})
    children = world.sync / 'children.jsonl'
    if not case.direct:
        if made[:1] == [b'secret-set']:
            hooks['record'] = str(children)
        if case.stop:
            hooks['stop'] = {'at': case.stop, 'ready': str(world.sync / 'ready'), 'go': str(world.sync / 'go')}
    elif case.stop:
        raise Failure('起動器なしの件は、途中で止められない')
    command = [bench.fixture]
    if legacy:
        command = [bench.python, '-B', str(LEGACY)]
        hooks.pop('child_hooks', None)
    if hooks and not (legacy and case.direct):
        path = world.sync / 'hooks.json'
        path.write_text(json.dumps(hooks))
        if legacy:
            command = [bench.python, '-B', str(FIXTURES / 'legacy_hooks.py'), str(LEGACY), str(path)]
        else:
            env[HOOKS_ENV.encode()] = os.fsencode(path)
    command = [os.fsencode(item) for item in command] + made
    if case.launch:
        spec = {'argv': [item.hex() for item in command], 'env': {key.hex(): value.hex() for key, value in env.items()}, **case.launch}
        if legacy:
            # 閉じた標準の fd は、`/dev/null` を渡した旧版と比べる(2026-11-12 08:55 の決定)。
            spec['redirect'] = {fd: 'null' if target == 'closed' else target for fd, target in case.launch.get('redirect', {}).items()}
        path = world.sync / 'launch.json'
        path.write_text(json.dumps(spec))
        command, env = [bench.python, '-I', '-B', str(FIXTURES / 'launch.py'), str(path)], {}
    cwd = case.cwd(world) if case.cwd else world.root
    start = int(time.time())
    process = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        if case.stop:
            wait_for(process, world.sync / 'ready', f'止める点 {case.stop} を通らない')
            if case.act == 'kill':
                process.kill()
            else:
                case.act(world)
                (world.sync / 'go').write_text('')
        if case.signal:
            wait_for(process, world.shim / 'procs', '道具が動き続ける形にならない', lambda path: any(path.glob('*.json')))
            number = getattr(signal, case.signal)
            if number == signal.SIGINT:
                time.sleep(SIGNAL_DELAY)
            if process.poll() is not None:
                raise Failure('信号を送る前に終わった')
            process.send_signal(number)
        stdout, stderr = process.communicate(timeout=case.timeout)
    except subprocess.TimeoutExpired:
        raise Failure(f'{case.timeout} 秒で終わらない({side})') from None
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()
    end = int(time.time())
    calls = read_calls(world)
    left = settle(world, calls)
    calls = read_calls(world)
    undo = world.note.pop('undo', None)
    if undo:
        undo()
    return made, Result(process.returncode, stdout, stderr, snapshot(world.area), calls, read_children(children), left), start, end


def wait_for(process, path, message, ready=Path.exists):
    deadline = time.monotonic() + 40
    while not ready(path):
        if process.poll() is not None or time.monotonic() > deadline:
            raise Failure(f'{message}(終了 {process.returncode})')
        time.sleep(0.003)


# ---------------------------------------------------------------- 正規化と比べ方

def normalize_trace(bench, data):
    """旧版の呼出履歴の `File` 欄を固定名にする(2026-11-11 17:58・21:35 の決定)。"""
    names = {os.fsencode(LEGACY): b'implementer-choice.py'}
    for folder in bench.dirs:
        for name in STDLIB_SHA256:
            names[os.fsencode(os.path.join(folder, name))] = os.path.basename(name).encode()

    def replace(found):
        if found.group(1) not in names:
            raise Failure(f'旧版の呼出履歴に、固定名の無いパスがある: {found.group(1)!r}')
        return b'  File "%s", line %s, in %s' % (names[found.group(1)], found.group(2), found.group(3))
    return FILE_LINE.sub(replace, data)


def mask_thread(data):
    """`Current thread` の値は、位置と 16 桁の形だけを比べる(2026-11-11 17:45 の決定)。"""
    for found in THREAD.finditer(data):
        if len(found.group(1)) != 16:
            raise Failure('Current thread の値が 16 桁でない')
    return THREAD.sub(b'Current thread 0x@ (most recent call first):', data)


STORE_NAME = '/config/dev-workflow/' + inventory.STORE


def mask_time(result, start, end):
    """時刻を与えない件: 保存した今の時刻と、それで変わる `store_sha256` だけを伏せる。伏せる前に、実物と同じことを確かめる。"""
    entry = result.files.get(STORE_NAME)
    if result.rc != 0 or entry is None:
        raise Failure('時刻を与えない件が保存していない')
    raw = entry[3]
    if json.loads(result.stdout)['store_sha256'] != digest(raw):
        raise Failure('store_sha256 が、残った保存ファイルの値と違う')
    stamps = {inventory.stamp(second).encode() for second in range(start, end + 1)}
    dates = re.findall(rb'"approved_at": "([^"]*)"', raw)
    if sum(date in stamps for date in dates) != 1:
        raise Failure('今の時刻の承認が、始めから終わりの間にちょうど 1 つない')
    for date in stamps:
        raw = raw.replace(date, b'@NOW@')
    result.files[STORE_NAME] = (*entry[:3], raw)
    result.stdout = result.stdout.replace(digest(entry[3]).encode(), b'@SHA@')


def interrupt_view(case, data):
    """`SIGINT` の標準エラーは、最初の行と最後の行だけを比べる(2026-11-11 22:31 の決定)。"""
    if case.signal != 'SIGINT' or not data:
        return data
    lines = data.rstrip(b'\n').split(b'\n')
    return lines[0] + b'\n' + lines[-1]


def call_view(call):
    env = {key: value for key, value in call['env'].items() if key not in MAC_ONLY_ENV}
    return {'name': call['name'], 'argv': call['argv'], 'env': env, 'cwd': call['cwd'], 'data': call['data'], 'umask': call['umask'], 'signals': call['signals'],
            'mask': call['mask'], 'fds': call['fds'], 'leader': [call['sid'] == call['pid'], call['pgid'] == call['pid']],
            # 2 つの子(型を集める子・正規表現の子)の中の git と grep は、親である子の新しいセッションの中にいる。
            'in_parent_session': (call['name'] == 'git' or inner_grep(call)) and call['sid'] == call['ppid']}


def child_view(child, legacy, hooked=False):
    argv = [bytes.fromhex(item) for item in child['argv_hex']]
    label = child['label']
    if legacy:
        head = {'secret-profiles.py': 3, 'diff-snapshot.sh': 2}[label]
        if argv[head - 1] != os.fsencode(SCRIPTS / label):
            raise Failure(f'旧版の子の形が違う: {argv[:3]}')
        argv = argv[head:]
    else:
        if argv[:1] != [label.encode()]:
            raise Failure(f'Rust の子の名前(argv[0])が違う: {argv[:1]}')
        argv = argv[1:]
    env = {key: value for key, value in child['env_hex'].items() if bytes.fromhex(key) not in MAC_ONLY_ENV}
    if hooked and env.pop(f'{HOOKS_ENV}_CHILD'.encode().hex(), None) is None:
        raise Failure('子へ差し込みを渡す件なのに、子の環境にその名前が無い')
    return {'label': label, 'argv': argv, 'env': env, 'new_session': child['new_session']}


def drop_probe(calls):
    """Rust の呼び出しから、名指しした `grep` の確かめ 1 回を外す。本番の直前に、本番と同じ形でちょうど 1 回あることを求める。"""
    mains = [index for index, call in enumerate(calls) if call['kind'] in ('main', 'main-pass')]
    probes = [index for index, call in enumerate(calls) if call['kind'] in ('probe', 'probe-pass')]
    if not mains and not probes:
        return calls, []
    problems = []
    if len(probes) != 1 or len(mains) > 1 or (mains and probes[0] + 1 != mains[0]):
        problems.append(f'grep の確かめが、本番の直前にちょうど 1 回でない(確かめ {len(probes)}・本番 {len(mains)})')
    elif mains:
        probe, main = (call_view(calls[index]) for index in (probes[0], mains[0]))
        probe['data'] = main['data'] = None
        if probe != main:
            problems.append('grep の確かめの起動の形が、本番と違う')
    return [call for index, call in enumerate(calls) if index not in probes], problems


def inner_grep(call):
    """正規表現の子の中の `grep -Eqz`・`-Eiqz` か(最上位の `grep -Eiz` と git には広げない)。"""
    return call['name'] == 'grep' and call['kind'] == 'inner' and call['argv'][1:2] in ([b'-Eqz'], [b'-Eiqz'])


def inner_stderr(calls, side, kind):
    """認めた差(2026-12-27 の決定): 正規表現の子の中の grep の fd 2 は、旧版が `/dev/null`、Rust がパイプ。毎回確かめる。

    原因は、S3D(#472)の共通部品が、中の grep の標準エラーを自分で受け取ること。外すのは、この fd 2 の種類だけ。
    """
    rows = []
    for index, call in enumerate(calls):
        if inner_grep(call) and [item for item in call['fds'] if item[0] == 2] != [[2, 0, kind]]:
            rows.append(f'{side}の中の grep({index + 1} 回目の起動)の fd 2 が、決めた種類 {kind} でない: {call["fds"]}')
    return rows


def child_sessions(new):
    """旧版を流さないときの、Rust の 2 つの子のセッションの確かめ(起動の指定の記録と、中の grep からの実測)。"""
    rows = [f'2 つの子の {child["label"]} の起動の指定が、新しいセッションでない' for child in new.children if child['new_session'] is not True]
    return rows + [f'Rust の中の grep({index + 1} 回目の起動)が、正規表現の子の新しいセッションの中にいない'
                   for index, call in enumerate(new.calls) if inner_grep(call) and not call_view(call)['in_parent_session']]


def without_admitted(call, view, any_level=False):
    """中の grep だけ、fd 2 の種類と、基準の版でない bash のときの `SHLVL` の値を伏せる(`SHLVL` の有無は比べる)。"""
    if not inner_grep(call):
        return view
    env = {key: b'@' if any_level and key == b'SHLVL' else value for key, value in view['env'].items()}
    return {**view, 'env': env, 'fds': [[2, 0, '@'] if item[0] == 2 else item for item in view['fds']]}


def broken_pipe(case, argv, result):
    """認めた差(2026-12-27 の決定)の形か: 名前を固定した 2 件で、終了 20・標準出力が空・標準エラーが決まった 1 行とバイトで一致。

    原因は、S3D(#472)の共通部品が SIGPIPE を既定の動きへ戻すこと。`grep` が標準入力を読まずに終わると、子が書き込みで落ちる。
    """
    return case.name in inventory.MAY_BREAK and argv[:1] == [b'secret-set'] and (result.rc, result.stdout, result.stderr) == (20, b'', BROKEN_PIPE)


def flaky_rust(case, new):
    """旧版も揺れる 2 件の Rust の側: 終了 20・標準出力が空・決まった 1 行・決まった起動の回数(ファイルは呼び出し元が見る)。"""
    rows = []
    if (new.rc, new.stdout) != (20, b''):
        rows.append(f'旧版も揺れる件で、Rust が終了 20・空の標準出力でない(終了 {new.rc}・{new.stdout[:200]!r})')
    inner = [call for call in new.calls if inner_grep(call)]
    if new.stderr == USAGE_ERROR:
        good = {FLAKY_STARTS}
    elif new.stderr == BROKEN_PIPE and inventory.LEGACY_FLAKY[case.name]:
        good = FLAKY_BROKEN_STARTS
        rows += broken_calls(new.calls, new.calls)[1]
    else:
        return rows + [f'旧版も揺れる件で、Rust の標準エラーが決まった 1 行でない: {new.stderr[:300]!r}']
    if len(inner) not in good:
        rows.append(f'旧版も揺れる件で、Rust の中の grep の起動の回数 {len(inner)} が、決めた値 {sorted(good)} でない({"-13" if new.stderr == BROKEN_PIPE else "終了コード 2"} の回)')
    return rows


def broken_calls(old_calls, new_calls):
    """落ちるまでの起動は、旧版の始めの部分と同じで、最後が `grep -Eiqz` であること(比べるのは、呼び出し元)。"""
    if not new_calls or len(new_calls) > len(old_calls) or not inner_grep(new_calls[-1]) or new_calls[-1]['argv'][1] != b'-Eiqz':
        return old_calls, ['SIGPIPE で落ちた件の最後の起動が、中の grep -Eiqz でない']
    return old_calls[:len(new_calls)], []


def decision(data):
    try:
        value = json.loads(data)
    except ValueError:
        return None
    return value.get('decision') if isinstance(value, dict) else None


def difference(name, old, new):
    if isinstance(old, bytes) and isinstance(new, bytes):
        at = next((index for index, pair in enumerate(zip(old, new)) if pair[0] != pair[1]), min(len(old), len(new)))
        return f'{name} が違う({at} バイト目から): 旧版 {old[max(0, at - 60):at + 160]!r} / Rust {new[max(0, at - 60):at + 160]!r}'
    return f'{name} が違う: 旧版 {str(old)[:500]} / Rust {str(new)[:500]}'


def files_difference(old, new):
    rows = []
    for name in sorted(set(old) | set(new)):
        if old.get(name) != new.get(name):
            show = [str(value)[:300] for value in (old.get(name, '無い'), new.get(name, '無い'))]
            rows.append(f'残ったファイル {name or "."} が違う: 旧版 {show[0]} / Rust {show[1]}')
    return rows


def matches(expected, result):
    """認めた差の期待と、実際の結果の食い違い。"""
    rows = []
    for key, value in expected.items():
        if key == 'rc':
            good = result.rc == value
        elif key in ('stdout', 'stderr'):
            good = getattr(result, key) == value
        else:
            good = value.encode() in getattr(result, key[:-len('_has')])
        if not good:
            rows.append(f'{key} が期待 {value!r} と違う(終了 {result.rc}・{result.stdout[:160]!r}・{result.stderr[:200]!r})')
    return rows


def safety(case, argv, old_rc, old_decision, new):
    """差の種類に関係なく守る 2 つの決まり。"""
    rows = []
    if decision(new.stdout) == 'external' and old_decision != 'external':
        rows.append('旧版が external でないのに Rust が external')
    if argv[:1] == [b'secret-set'] and old_rc != 0 and new.rc == 0 and not (case.admit or {}).get('secret_ok'):
        rows.append('旧版の secret-set が失敗したのに Rust が成功')
    return rows


def rust_calls(calls):
    used = sorted({call['name'] for call in calls if call['name'] in FORBIDDEN})
    return [f'Rust が {used} を起動した'] if used else []


def compare(case, argv, old, new, legacy_twice=False, clean=None, any_level=False):
    """正規化した 2 つの結果を比べ、違いの一覧を返す(空なら合格)。clean は、流す前の置き場(旧版も揺れる 2 件で使う)。

    any_level は、旧版の bash が基準の版でなく、中の grep の `SHLVL` を比べないとき。
    """
    flaky = case.name in inventory.LEGACY_FLAKY
    if flaky and legacy_twice:
        return check_old(case, argv, new, None)
    rows = safety(case, argv, old.rc, decision(old.stdout), new)
    old_calls = old.calls if legacy_twice else [call for call in old.calls if call['name'] not in FORBIDDEN]
    new_calls = new.calls
    if not legacy_twice:
        rows += rust_calls(new.calls)
        new_calls, problems = drop_probe(new.calls)
        rows += problems
        # 確かめの時点で止まる `grep`(動き続ける・失敗する)では、本番まで進まない。その件は、旧版の本番も外す。
        if not any(call['kind'].startswith('main') for call in new_calls) and any(call['kind'].startswith('probe') for call in new.calls):
            old_calls = [call for call in old_calls if not call['kind'].startswith('main')]
    rows += files_difference(clean, old.files) if flaky else files_difference(old.files, new.files)
    if not legacy_twice:
        rows += inner_stderr(old.calls, '旧版', 'null') + inner_stderr(new.calls, 'Rust', 'fifo')
    if case.uses:
        for side, calls in (('旧版', old.calls), ('Rust', new.calls)):
            if not any(case.uses.encode() in call['argv'] for call in calls):
                rows.append(f'{side}が、狙った起動({case.uses})をしていない')
    if new.left > old.left:
        rows.append(f'残った道具が旧版より多い: 旧版 {old.left}・Rust {new.left}')
    if case.admit and not legacy_twice:
        rows += ['認めた差の Rust の' + row for row in matches(case.admit['new'], new)]
    if case.admit and not legacy_twice and not (REAL_MAC and case.name in inventory.DARWIN_SAME):
        rows += ['認めた差の旧版の' + row for row in matches(case.admit['old'], old)]
        if (old.rc, old.stdout, old.stderr) == (new.rc, new.stdout, new.stderr):
            rows.append('認めた差の件なのに、違いが無い')
        return rows
    if flaky:
        return rows + files_difference(clean, new.files) + flaky_rust(case, new) + children_difference(case, old, new)
    broken = not legacy_twice and broken_pipe(case, argv, new)
    if broken:
        old_calls, problems = broken_calls(old_calls, new_calls)
        rows += problems
    if old.rc != new.rc and not broken:
        rows.append(difference('終了値', old.rc, new.rc))
    for name in () if broken else ('stdout', 'stderr'):
        left, right = (mask_thread(interrupt_view(case, getattr(side, name)) if name == 'stderr' else getattr(side, name)) for side in (old, new))
        if left != right:
            rows.append(difference({'stdout': '標準出力', 'stderr': '標準エラー'}[name], left, right))
    if len(old_calls) != len(new_calls):
        names = [[(call['name'], call['kind'], *call['argv'][-3:]) for call in calls] for calls in (old_calls, new_calls)]
        rows.append(difference('起動の回数', *names))
    ignored = 'SIGCHLD' in (case.launch or {}).get('ignore', ()) and not legacy_twice
    for index, (left, right) in enumerate(zip(old_calls, new_calls)):
        left, right = call_view(left), call_view(right)
        if not legacy_twice:
            left, right = without_admitted(old_calls[index], left, any_level), without_admitted(new_calls[index], right, any_level)
        if ignored:
            at = signal.SIGCHLD - 1
            if (left['signals'][at], right['signals'][at]) != ('ign', 'dfl'):
                rows.append(f'{index + 1} 回目の起動の SIGCHLD の欄が、旧版は無視・Rust は既定でない')
            left['signals'][at] = right['signals'][at] = '@'
        for key in left:
            if left[key] != right[key]:
                rows.append(difference(f'{index + 1} 回目の起動({left["name"]})の {key}', left[key], right[key]))
    return rows + children_difference(case, old, new, legacy_twice)


def children_difference(case, old, new, legacy_twice=False):
    if case.direct:
        return []
    left, right = [child_view(item, True) for item in old.children], [
        child_view(item, legacy_twice, not legacy_twice and bool((case.hooks or {}).get('child_hooks'))) for item in new.children]
    return [difference('2 つの子の起動の記録', left, right)] if left != right else []


def record_old(case, argv, old):
    """固定期待に残す、旧版の結果。`secret-set` は出力の全部(作業の場所のパスは出ない)。"""
    if case.name in inventory.LEGACY_FLAKY:
        return {'legacy_flaky': True, 'left': old.left}
    value = {'rc': old.rc}
    if argv[:1] == [b'secret-set']:
        value['left'] = old.left
        for name in ('stdout', 'stderr'):
            data = getattr(old, name)
            if case.signal == 'SIGINT' and name == 'stderr':
                data = interrupt_view(case, data)
            value[name] = data.decode('utf-8', 'backslashreplace') if len(data) <= SMALL else {'sha256': digest(data), 'size': len(data)}
        if old.children or not case.direct:
            value['children'] = [item['label'] for item in old.children]
    else:
        try:
            value['reason'] = json.loads(old.stdout).get('reason')
        except ValueError:
            pass
    return value


def check_old(case, argv, old, expected):
    rows = []
    if case.name in inventory.LEGACY_FLAKY and old.rc not in (0, 20):
        rows.append(f'揺れると認めた件で、旧版の終了値が 0 か 20 でない(実際は {old.rc}・{old.stderr[-300:]!r})')
    if case.rc is not None and old.rc != case.rc:
        rows.append(f'旧版の終了値が、手で書いた期待 {case.rc} と違う(実際は {old.rc}・{old.stderr[-300:]!r})')
    if case.has and case.has.encode() not in old.stdout + old.stderr:
        rows.append(f'旧版の出力に、手で書いた期待 {case.has!r} が無い({(old.stdout + old.stderr)[-300:]!r})')
    if expected is not None and record_old(case, argv, old) != expected:
        rows.append(f'旧版の結果が、固定期待と違う: 期待 {str(expected)[:300]} / 実際 {str(record_old(case, argv, old))[:300]}')
    return rows


def compare_fixed(case, argv, expected, new, clean):
    """Mac の `secret-set`: 旧版を流さず、Linux で旧版から取った固定期待と比べる。clean は、流す前の置き場。

    どの件でも、置き場が流す前と同じで、残った道具が旧版より多くないことを求める(旧版が置き場を変えないことは、Linux で確かめる)。
    """
    rows = safety(case, argv, expected.get('rc', 20), None, new) + rust_calls(new.calls) + drop_probe(new.calls)[1]
    rows += inner_stderr(new.calls, 'Rust', 'fifo') + child_sessions(new) + files_difference(clean, new.files)
    if new.left > expected['left']:
        rows.append(f'残った道具が旧版より多い: 旧版 {expected["left"]}・Rust {new.left}')
    if case.admit:
        return rows + ['認めた差の Rust の' + row for row in matches(case.admit['new'], new)]
    if case.name in inventory.LEGACY_FLAKY:
        labels = [item['label'] for item in new.children]
        return rows + flaky_rust(case, new) + ([difference('2 つの子の起動', list(CHILD_LABELS), labels)] if labels != list(CHILD_LABELS) else [])
    if broken_pipe(case, argv, new):
        return rows + broken_calls(new.calls, new.calls)[1]
    actual = record_old(case, argv, new)
    for key in ('rc', 'stdout', 'stderr', 'children'):
        if actual.get(key) != expected.get(key):
            rows.append(difference(f'固定期待の {key}', expected.get(key), actual.get(key)))
    return rows


# ---------------------------------------------------------------- 1 件

def pristine(case, world):
    """流す前の置き場の中身(`run_side` と同じ作り方で作る)。"""
    world.reset()
    if case.place:
        case.place(world)
    seen = snapshot(world.area)
    undo = world.note.pop('undo', None)
    if undo:
        undo()
    return seen


def run_case(bench, case, expected, collect=None):
    world = bench.world(case)
    if callable(case.rules):
        rules = case.rules(world)
    else:
        rules = case.rules
    write_conf(bench, case, world, rules)
    before = fingerprint(world.root, {'area', 'shim', 'sync'})
    masked = case.name in inventory.REAL_TIME
    fixed = MAC and secret_set(case)
    argv = None
    rows = []
    old = clean = None
    if secret_set(case):
        clean = pristine(case, world)
    if not fixed:
        argv, old, start, end = run_side(bench, case, world, 'old', None)
        if fingerprint(world.root, {'area', 'shim', 'sync'}) != before and case.group != 'race':
            rows.append('旧版が、設定の置き場のほかを変えた')
        old.stderr = normalize_trace(bench, old.stderr)
        rows += check_old(case, argv, old, expected if collect is None else None)
        if clean is not None and case.name not in inventory.LEGACY_FLAKY:  # 揺れる 2 件は compare が見る
            rows += ['旧版の secret-set が置き場を変えた: ' + row for row in files_difference(clean, old.files)]
        if collect is not None:
            collect[case.name] = record_old(case, argv, old)
        if masked:
            mask_time(old, start, end)
    if collect is None or bench.fixture:
        argv, new, start, end = run_side(bench, case, world, 'new', argv)
        if fingerprint(world.root, {'area', 'shim', 'sync'}) != before and case.group != 'race':
            rows.append('Rust が、設定の置き場のほかを変えた')
        if bench.self_compare:
            new.stderr = normalize_trace(bench, new.stderr)
        if masked:
            mask_time(new, start, end)
        rows += compare_fixed(case, argv, expected, new, clean) if fixed else compare(case, argv, old, new, bench.self_compare, clean, bench.any_level)
        if old is not None and secret_set(case) and case.group == 'secret':
            rows += check_fake_grep(bench, old)
    inventory.wipe(world.root)
    return rows


def check_fake_grep(bench, old):
    """Mac で使う代わりの `grep` が、本物と同じ答えを返すことを、旧版の本番の起動と同じ引数・入力で確かめる。"""
    rows = []
    for call in old.calls:
        if call['kind'] != 'main' or MAC:
            continue
        answers = []
        for path in (bench.system_grep, str(bench.fake_grep)):
            done = subprocess.run([path, *call['argv'][1:]], input=call['data'], env={'LC_ALL': 'C', 'PATH': '/usr/bin:/bin'},
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            answers.append((done.returncode, done.stdout))
        if answers[0] != answers[1]:
            rows.append(difference('代わりの grep の答え', *map(str, answers)))
    return rows


def system_grep_case():
    """Mac に元からある `grep` の件。旧版は bash 3.2 で終了 20 になるので、名前で決めた例外(`secret_ok`)にする。

    2026-12-27 に実機(BSD grep 2.6.0)で確かめたとおり、終了 0 で、正しい集合だけを受ける。
    """
    return inventory.Case(SYSTEM_GREP_CASE, 'tools', lambda w: ['secret-set', '--cwd', w.repo], world=inventory.declared_world, admit={
        'why': 'bash 3.2', 'old': {'rc': 20, 'stdout': b''}, 'secret_ok': True,
        'new': {'rc': 0, 'stdout': inventory.secret_line(inventory.DECLARED, inventory.DECLARED_GLOBS), 'stderr': b''}})


# その件の、旧版の結果(bash 3.2 の終了 20。道具は残らない)。
SYSTEM_GREP_OLD = {'rc': 20, 'left': 0}


def system_grep_rows(case, argv, new, clean):
    """元からある `grep` の件の違い。差を認めた件の道は、2 つの子の起動と本番の `grep` の有無を見ないので、ここで足す。"""
    rows = compare_fixed(case, argv, SYSTEM_GREP_OLD, new, clean)
    labels = [item['label'] for item in new.children]
    if labels != list(CHILD_LABELS):
        rows.append(difference('2 つの子の起動', list(CHILD_LABELS), labels))
    mains = sum(call['name'] == 'grep' and call['kind'].startswith('main') for call in new.calls)
    if mains != 1:  # 直前の確かめ 1 回は、`drop_probe` が見る
        rows.append(f'元からある grep の本番の起動が、ちょうど 1 回でない({mains} 回)')
    return rows


def system_grep(bench):
    """Mac に元からある `grep` で `secret-set` を流し、違いの一覧を返す(模擬では、その機械の `grep` で同じ道を流す)。"""
    case = system_grep_case()
    world = bench.world(case)
    clean = pristine(case, world)
    kept = bench.real['grep']
    bench.real['grep'] = bench.system_grep
    try:
        write_conf(bench, case, world, ())
    finally:
        bench.real['grep'] = kept
    argv, new, _, _ = run_side(bench, case, world, 'new', None)
    inventory.wipe(world.root)
    print(f'記録(元からある grep {bench.system_grep}): 終了 {new.rc}・標準出力 {new.stdout!r}・標準エラー {new.stderr!r}')
    return system_grep_rows(case, argv, new, clean)


# ---------------------------------------------------------------- 本物の grep の測定

# 正規表現の子が `grep -Eiqz` へ渡すパスは、`diff-snapshot.sh` の `REP_PATHS`(Rust は `ere.rs` の `REPRESENTATIVE`)の 5 本だけで、
# 当たらなくなるまで順に渡す。いちばん短いのは `x`(1 バイト)、いちばん長いのは `src/app.ts`(10 バイト。ここでの入力の上限)。
REPRESENTATIVE = (b'x', b'a/b/c.ts', b'.claude/x', b'src/app.ts', b'README.md')
# (組の名前, 狙うパス, 当たるか, 型, その型の `grep -Eiqz` が 1 回の `secret-set` で受け取るパスの数)
MEASURED = (
    ('当たる・最短', b'x', True, 'x', 2),
    ('当たる・最長', b'src/app.ts', True, '*', 5),
    ('当たらない・最短', b'x', False, 'zz', 1),
    ('当たらない・最長', b'src/app.ts', False, '?', 4),
)


def check_measured(calls, ere_of, target, hit, count, grep):
    """記録した起動から、狙ったパスが狙った答えになることを確かめる(同じ正規表現への `-Eiqz` の数と、本物の `grep` の答え)。"""
    seen = [call for call in calls if inner_grep(call) and call['argv'][1] == b'-Eiqz' and call['argv'][3] == ere_of]
    if len(seen) != count or REPRESENTATIVE.index(target) >= count:
        raise Failure(f'測定の型の起動が {count} 回でない(実際は {len(seen)} 回)')
    done = subprocess.run([grep, '-Eiqz', '--', ere_of], input=target, env={'LC_ALL': 'C'})
    if done.returncode != (0 if hit else 1):
        raise Failure(f'測定の型の答えが、狙いと違う(終了 {done.returncode})')


def measure(bench, times, load, jobs):
    """本物の `grep` で、4 つの組の `secret-set` を `times` 回ずつ流し、SIGPIPE で落ちた回数を数える。"""
    version = subprocess.run([bench.system_grep, '--version'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT).stdout.decode(errors='replace').splitlines()[:1]
    print(f'grep: {bench.system_grep}({"".join(version)})・負荷 {load} 本・並列 {jobs}')
    bench.real['grep'] = bench.system_grep
    ready, broken, odd, control = [], 0, 0, 0
    for index, (label, target, hit, glob, count) in enumerate(MEASURED):
        def prepare(w, glob=glob):
            w.newrepo()
            w.files(['.env', 'a.txt'])
            w.profile(f'secret_paths: ["{glob}"]\n')
        case = inventory.Case(f'measure-{index}', 'part', lambda w: ['secret-set', '--cwd', w.repo], world=prepare)
        world = bench.world(case)
        write_conf(bench, case, world, ())
        argv, seen, _, _ = run_side(bench, case, world, 'new', None)
        ere = {'x': b'(^|/)x($|/)', '*': b'(^|/)[^/]*($|/)', 'zz': b'(^|/)zz($|/)', '?': b'(^|/)[^/]($|/)'}[glob]
        check_measured(seen.calls, ere, target, hit, count, bench.system_grep)
        env = case_env(case, world)
        env[b'PATH'] = os.path.dirname(bench.system_grep).encode() + b':/usr/bin:/bin'  # 記録係を通さず、本物を直に起動する
        world.reset()
        expected = None
        if not MAC:
            done = subprocess.run([bench.python, '-B', str(LEGACY), *argv], cwd=world.root, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            expected = (done.returncode, done.stdout, done.stderr)
        starts = sum(inner_grep(call) and call['argv'][1] == b'-Eiqz' for call in seen.calls)
        ready.append((label, target, glob, world, [bench.fixture, *argv], env, expected, starts))
    # 対照: 標準入力を読まずに終わる偽物を、同じ負荷で流す。これが 1 回も落ちなければ、測定に感度が無い。
    case = inventory.Case('measure-control', 'part', lambda w: ['secret-set', '--cwd', w.repo], world=inventory.env_world)
    world = bench.world(case)
    write_conf(bench, case, world, (('grep', 'arg=-Eiqz', 'noise', '40', '1'),))
    argv, _, _, _ = run_side(bench, case, world, 'new', None)
    world.reset()
    ready.append((None, b'', '', world, [bench.fixture, *argv], case_env(case, world), None, 0))
    burners = []
    try:
        for _ in range(load):
            burners.append(subprocess.Popen([bench.python, '-IS', '-c', 'while True: pass'], stdin=subprocess.DEVNULL))

        def one(item):
            _, _, _, world, command, env, _, _ = item
            done = subprocess.run(command, cwd=world.root, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
            return done.returncode, done.stdout, done.stderr
        began = time.monotonic()
        with ThreadPoolExecutor(jobs) as pool:
            results = list(pool.map(one, [item for _ in range(times) for item in ready]))
        spent = time.monotonic() - began
        if any(process.poll() is not None for process in burners):
            raise Failure('負荷のプロセスが、途中で終わった')
    finally:
        for process in burners:
            process.kill()
            process.wait()
    for index, (label, target, glob, _, _, _, expected, starts) in enumerate(ready):
        mine = results[index::len(ready)]
        fell = sum(b'-13' in stderr for _, _, stderr in mine)
        if label is None:
            control = fell
            print(f'対照(標準入力を読まずに終わる偽物): {len(mine)} 回・-13 は {fell} 回')
            continue
        shapes = Counter(mine)
        other = sum(item != expected for item in mine) if expected else len(shapes) - 1
        broken, odd = broken + fell, odd + other
        print(f'測定: {label}(パス {target.decode()}・{len(target)} バイト・型 {glob}・1 回に grep -Eiqz {starts} 回): {len(mine)} 回・-13 は {fell} 回・'
              f'{"旧版と違う" if expected else "多い形と違う"}結果 {other}')
        for (code, _, stderr), number in shapes.most_common(4):
            print(f'  {number} 回: 終了 {code}・標準エラー {stderr.decode(errors="replace").strip()!r}')
    print(f'測定の時間: {spent:.0f} 秒')
    if broken or odd:
        raise Failure(f'本物の grep で、-13 が {broken} 回・ほかの違いが {odd}')
    if not control and not REAL_MAC:
        raise Failure('対照の偽物でも -13 が 0 回で、測定に感度が無い(負荷を増やす)')
    return 3, f'測定だけ: {times * len(MEASURED)} 回で -13 は 0 回(合格ではない)'


# ---------------------------------------------------------------- 入口

def run_self_tests():
    spec = importlib.util.spec_from_file_location('r4k_comparator_tests', HERE / 'test_implementer_choice.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules['r4k_comparator_tests'] = module
    spec.loader.exec_module(module)
    module.subject = sys.modules[__name__]
    suite = unittest.defaultTestLoader.loadTestsFromModule(module)
    if not suite.countTestCases():
        raise Failure('自己検査が 0 件')
    result = unittest.TextTestRunner(stream=sys.stderr, verbosity=1).run(suite)
    if not result.wasSuccessful() or result.skipped:
        raise Failure('比較器の自己検査が通らない(skip も不合格)')


def workplace(environ=None):
    """作業の場所の親(旧版が `/tmp` と `$TMPDIR` の下を断るので、その外)。"""
    environ = os.environ if environ is None else environ
    base = environ.get('RUNNER_TEMP') if environ.get('GITHUB_ACTIONS') == 'true' else None
    base = Path(base) if base else Path.home() / '.cache/workflow-test-r4k'
    base = Path(os.path.realpath(base))
    if under(base, os.path.realpath('/tmp')):
        raise Failure('作業の場所が /tmp の下になる')
    base.mkdir(parents=True, exist_ok=True)
    return base


def under(path, base):
    return str(path) == base or str(path).startswith(base + '/')


def runnable(cases):
    """(流す件, 未実施の件)。Linux では、無い物があれば不合格にする。"""
    if MAC:
        return [case for case in cases if not case.needs], [case for case in cases if case.needs]
    if not os.path.exists('/dev/full'):
        raise Failure('/dev/full が無い')
    return cases, []


def run_all(bench, cases, expected, jobs, collect=None):
    failures, times, lock = {}, Counter(), threading.Lock()
    stop = threading.Event()

    def one(case):
        if stop.is_set():
            return
        began = time.monotonic()
        try:
            rows = run_case(bench, case, None if expected is None else expected['old'][case.name], collect)
        except Failure as error:
            rows = [str(error)]
        except Exception as error:  # 比較器の誤りも、その件の不合格にする
            rows = [f'比較器の中の誤り: {type(error).__name__}: {error}']
        with lock:
            times[case.group] += time.monotonic() - began
            if rows:
                failures[case.name] = rows
                if len(failures) > bench.limit:
                    stop.set()
    with ThreadPoolExecutor(jobs) as pool:
        list(pool.map(one, cases))
    return failures, times


def main(argv=None):
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument('--fixture', help='implementer_choice_contract の絶対パス')
    parser.add_argument('-j', '--jobs', type=int, default=min(os.cpu_count() or 1, 4))
    parser.add_argument('--only', action='append', help='名前がこの字で始まる件だけを流す(合格の行は出さない)')
    parser.add_argument('--max-failures', type=int, default=10 ** 6)
    parser.add_argument('--self-compare', action='store_true', help='Rust の代わりに旧版をもう 1 回流す(比較器の作業用)')
    parser.add_argument('--write-expectations', action='store_true', help='旧版だけを流して固定期待を作る')
    parser.add_argument('--measure-real-grep', type=int, metavar='<回数>', help='本物の grep で secret-set を組ごとにこの回数流し、SIGPIPE で落ちた数を数えるだけにする')
    parser.add_argument('--load', type=int, default=8, help='測定の間の負荷のプロセスの数')
    options = parser.parse_args(argv)
    places = real_store_places()
    began, seen = time.monotonic(), look(places)
    # 途中で止められても、自分の作業の場所を片付けてから終わる。
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        code = check(options)
        if look(places) != seen:
            raise Failure('利用者の本物の保存ファイルの場所が変わった')
    except Failure as error:
        print(f'不合格: {error}')
        return 1
    print(f'時間: {time.monotonic() - began:.0f} 秒', file=sys.stderr)
    if code is not None:
        print(code[1])
        return code[0]
    return 1


def check(options):
    check_python()
    check_legacy()
    cases = inventory.all_cases()
    note_secret(cases)
    partial = bool(options.only) or options.self_compare or bool(options.measure_real_grep)
    expected = None
    if not options.write_expectations:
        expected = json.loads(EXPECTATIONS.read_text())
        check_inventory(cases, expected)
        if not options.self_compare:
            if not options.fixture or not os.path.isabs(options.fixture) or not os.access(options.fixture, os.X_OK):
                raise Failure('--fixture に、実行できる implementer_choice_contract の絶対パスを渡す')
            check_sources()
        if not partial:
            run_self_tests()
    # 記録係が fd を 1 つずつ見るので、受け継がせる上限を普通の大きさにそろえる。
    _, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    resource.setrlimit(resource.RLIMIT_NOFILE, (1024 if hard == resource.RLIM_INFINITY else min(1024, hard), hard))
    chosen, not_run = runnable(cases)
    if options.only:
        chosen = [case for case in chosen if case.name.startswith(tuple(options.only))]
        if not chosen:
            raise Failure('--only に当たる件が無い')
    base = Path(tempfile.mkdtemp(prefix='run-', dir=workplace()))
    try:
        bench = Bench(base, None if options.write_expectations else options.fixture, options.self_compare)
        if options.measure_real_grep:
            return measure(bench, options.measure_real_grep, options.load, options.jobs)
        bench.limit = options.max_failures
        collect = {} if options.write_expectations else None
        failures, times = run_all(bench, chosen, expected, options.jobs, collect)
        extra = 0
        if MAC and not options.only:
            began = time.monotonic()
            rows = system_grep(bench)
            times['tools'] += time.monotonic() - began
            if rows:
                failures[SYSTEM_GREP_CASE] = rows
            extra = 1
    finally:
        inventory.wipe(base)
    return finish(options, bench, cases, chosen, not_run, expected, failures, times, collect, extra, partial)


def finish(options, bench, cases, chosen, not_run, expected, failures, times, collect, extra, partial):
    """結果を出して、終わり方を決める。`(終了値, 最後の行)` を返すか、`Failure` を投げる。

    extra は、元からある `grep` の件を流した数。本物の Mac では流した件に数え、模擬では未実施に数える。
    """
    ran = len(chosen) + (extra if REAL_MAC else 0)
    for name, rows in failures.items():
        for row in rows:
            print(f'違い: {name}: {row}')
    counts = Counter(case.group for case in chosen)
    counts['tools'] += extra if REAL_MAC else 0
    print('群: ' + '・'.join(f'{group} {counts[group]} 件({times[group]:.0f} 秒)' for group in inventory.GROUPS if counts[group]))
    if bench.any_level and not options.write_expectations:
        print(f'bash {bench.bash}: 中の grep の SHLVL は比べていない(基準は {BASE_BASH})')
    if failures:
        raise Failure(f'{len(failures)} 件が違う(流した件 {ran}): {"・".join(list(failures)[:12])}')
    if options.write_expectations:
        if options.only or MAC:
            raise Failure('固定期待は、Linux で全部の件から作る')
        facts = inventory_facts(cases)
        facts['old'] = dict(sorted(collect.items()))
        EXPECTATIONS.write_text(json.dumps(facts, ensure_ascii=False, indent=1) + '\n')
        return 3, f'固定期待を書いた: {len(collect)} 件(合格ではない)'
    if partial:
        return 3, f'一部だけの確かめ: {ran} 件に違いは無い(合格ではない)'
    if len(chosen) + len(not_run) != expected['total']:
        raise Failure('流した件と未実施の件の和が、固定した件数と違う')
    if extra != (1 if MAC else 0):
        raise Failure(f'{SYSTEM_GREP_CASE} を流していないか、Mac でないのに流した')
    reasons = {**(expected['mac_not_run'] if MAC else {}), **(expected['simulated_not_run'] if SIMULATED else {})}
    names = sorted([case.name for case in not_run] + ([SYSTEM_GREP_CASE] if SIMULATED else []))
    if names != sorted(reasons):
        raise Failure('未実施の件の名前が、固定した一覧と違う')
    for name in names:
        print(f'未実施: {name}({"・".join(reasons[name])})')
    if bench.any_level:  # 基準と違う版の機械では、比べ残しがあるので合格にしない(2026-11-12 00:35 の決定)
        raise Failure(f'bash {bench.bash} では中の grep の SHLVL を比べられない(基準は {BASE_BASH}。ほかの違いは無い: {ran} 件)')
    return (3 if SIMULATED else 0), f'{"模擬の" if SIMULATED else ""}合格: {ran} 件(未実施 {len(names)} 件)'


if __name__ == '__main__':
    sys.exit(main())
