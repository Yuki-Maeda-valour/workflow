#!/usr/bin/env python3
"""R4P-1(#601)専用の比較器。旧版 loop-permission.py の判定・応答・記録を、Rust の検査専用の入口と比べる。
`git`・`gh`・設定とスクリプトを比べるコマンドの細かい場面は、R4P-2 の `check_loop_permission_git.py` が受け持つ。

  <本家 CPython 3.10.11> -B native/ci/check_loop_permission.py --fixture <loop_permission_contract の絶対パス>
  <…> --fixture <…> --seed <数>          # 組 C を別の種で流す(ほかの組は流さない)。最後の行は `R4P(別の種): 不一致 0`
  <…> --fixture <…> --groups B,E [--count <数>]   # 一部だけを流す(合格に数えない。変異の確かめで使う)
  <…> --fixture <…> --as-darwin          # Mac の場面と件数を Linux で流す(模擬。終了 3)
  <…> --fixture <…> --legacy <旧版のパス>  # 別の置き場の旧版と比べる(プラグインと旧版のテストを含む木の中の物)
  <…> --measure                          # リンクの連なりと入れ子の境目を測り直して、表の形で出す(手動)

- 組: A 旧版のテストの `decide` の呼出しと例・B 手で選んだ場面・C 決まった種から作る場面・D 1 件ずつの起動・E 記録。
- 場面のコマンドの文字列は判定させるだけで、実行しない。場面は使い捨てのフォルダで流し、本物の無人ループの記録・状態・設定に
  触らない。判定が起動する `git` は、旧版と Rust のどちらも本当に動く。通信しない。
- 「旧版が deny・Rust が allow」「旧版が落ちて Rust が allow」「旧版が allow・Rust が deny」を別々に数える。どれか 1 件でもあれば
  不合格で、前の 2 つはほかの差より先に出す。
- 旧版が応答を出さずに落ちる入力は、Rust の決まった `deny` の応答・終了 0・空の標準エラー・記録なしと照らす。
- 比較の前に、比較器自身の検査(`test_loop_permission_native.py`)を必ず流す。
- 最後の行が `R4P: 合格` で終了 0 なら合格。
"""
import argparse
import ast
import calendar
import collections
import concurrent.futures
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import random
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import time
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FIXTURES = HERE / 'loop_permission_fixtures'
sys.path[:0] = [str(ROOT / 'scripts'), str(FIXTURES)]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import stages  # noqa: E402
from support_native import run_command  # noqa: E402
import fixed_cases  # noqa: E402
import random_cases  # noqa: E402
import world as scene  # noqa: E402

LEGACY = ROOT / 'plugins/dev-workflow/skills/ship-task/scripts/loop-permission.py'
LEGACY_SHA256 = '69ca6ec68006c16bc24dc8f8ff524518d80ed11fb87c09f0468a9283d27851b5'
# 旧版の木の中の、プラグインと旧版のテスト。`--legacy` を渡したら、その木の物に替える。
PLUGIN = ROOT / 'plugins/dev-workflow'
OLD_TESTS = {'A': 'test_loop_permission.py', 'T': 'test_loop_permission_tree.py'}
SHELL_TESTS = 'test_loop_permission_shell.py'
DRIVER = FIXTURES / 'driver.py'
LAUNCH = HERE / 'r4h_fixtures/launch.py'

IS_MAC = sys.platform == 'darwin'
# 比較器自身の検査と比較の合計の期限(秒)。
INNER_TIMEOUT = 1020
WORKERS = min(4, os.cpu_count() or 1)
SEED = 601
COUNTS_C = {'Linux': 120000, 'Mac': 12000}
CHUNK = 3000
SHUFFLED_C = 12000
MINIMUM_ALLOW = 0.25
NOW = 1798416000
NOTE = 'loop.sh の許可の仲介が拒否した。無人のイテレーションではもう一度実行せず(別の手段で回り込まず)、unattended-mode.md の許可の拒否(G1)に従う'
UNFINISHED = '判定を最後まで行えない'
LOADER_DENY = '環境の保持値との照合に失敗'
ENV = fixed_cases.ENV
# 旧版が標準入力を読む行(中止の信号の後の呼出しの履歴に出る)と、`/proc` で見られないときに、眠っている姿を続けて見る回数。
READING_LINE = b'raw = sys.stdin.buffer.read()'
STEADY = 10
SELF_CHECKS = 28

# 固定した件数(旧版の結果の種類と、組の内訳)。組 A は、旧版のテスト(`scripts/test_loop_permission*.py`)を変えると変わる。Mac の値は Linux の模擬(`--as-darwin`)で数えた。
EXPECTED = {
    'A(Linux)': {'allow': 2318, 'deny': 2516, 'tests': 106, 'rows': 2488, 'excluded': 27, 'skipped': 0, 'examples': 2346},
    'B(Linux)': {'allow': 1225, 'crash': 45, 'deny': 2140},
    'C(Linux)': {'allow': 44288, 'deny': 75712},
    'D(Linux)': {'allow': 241, 'crash': 62, 'deny': 460, 'hidden': 10, 'interrupt': 3, 'panic': 3, 'protected-check': 72, '代表': 650, '境目': 76, '中身の数': 2, '時刻': 17, '標準入出力': 22, '閉じた標準の fd': 14, '消えた作業フォルダ': 3, 'PATH なし': 3, '中止の信号': 3, '--is-protected': 72, '異常終了': 3},
    'E(Linux)': {'allow': 43, 'deny': 47, 'single': 7, '書かれる': 48, '書かれない': 42, '1 件ずつ': 7},
    'A(Mac)': {'allow': 2310, 'deny': 2479, 'tests': 103, 'rows': 2443, 'excluded': 26, 'skipped': 0, 'examples': 2346},
    'B(Mac)': {'allow': 1225, 'crash': 45, 'deny': 2140},
    'C(Mac)': {'allow': 4458, 'deny': 7542},
    'D(Mac)': {'allow': 117, 'bad-zone': 4, 'crash': 27, 'deny': 81, 'hidden': 6, 'interrupt': 3, 'panic': 3, 'protected-check': 72, '代表': 119, '境目': 76, '中身の数': 2, '時刻': 17, '標準入出力': 16, '閉じた標準の fd': 14, '消えた作業フォルダ': 3, 'PATH なし': 2, '中止の信号': 3, '--is-protected': 72, '異常終了': 3},
    'E(Mac)': {'allow': 42, 'deny': 46, 'single': 7, '書かれる': 46, '書かれない': 42, '1 件ずつ': 7},
}

FIXTURE = None
DEADLINE = None


class Mismatch(Exception):
    """旧版と Rust の結果か、固定した件数が違う。"""


def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------- 前提

def python_requirements(*, version=None, implementation=None, euid=None):
    version = tuple(sys.version_info[:3]) if version is None else version
    implementation = sys.implementation.name if implementation is None else implementation
    euid = os.geteuid() if euid is None else euid
    if implementation != 'cpython' or version != (3, 10, 11):
        raise RuntimeError(f'本家の CPython 3.10.11 が要る(今は {implementation} {version})')
    if euid == 0:
        raise RuntimeError('root 以外の通常の利用者で流す')


def legacy_requirements(path=None):
    if hashlib.sha256((path or LEGACY).read_bytes()).hexdigest() != LEGACY_SHA256:
        raise RuntimeError('旧版 loop-permission.py の SHA-256 が固定した値と違う')


def use_legacy(path):
    """旧版の置き場を決める。プラグインと旧版のテストも、同じ木の物を使う。"""
    global LEGACY, PLUGIN
    path = path.resolve()
    legacy_requirements(path)
    LEGACY, PLUGIN = path, path.parents[3]


def fixture_path(text):
    path = Path(text)
    if not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
        raise RuntimeError('--fixture は今回ビルドした loop_permission_contract の絶対パスで指定する')
    return path


def remaining(limit=600):
    """1 回の起動に渡す秒数。全体の期限を過ぎたら止める。"""
    if DEADLINE is None:
        return limit
    left = DEADLINE - time.monotonic()
    if left <= 0:
        raise Mismatch(f'比較の期限 {INNER_TIMEOUT} 秒を過ぎた')
    return min(limit, left)


def run(argv, *, cwd, env, data=None):
    result = run_command(argv, cwd=cwd, env=env, input=data, timeout=remaining())
    if result.timed_out:
        raise Mismatch(f'時間切れ: {argv[:4]}')
    return result


# ---------------------------------------------------------------- 結果の読み方

def response(behavior, message=None):
    decision = {'behavior': behavior}
    if message is not None:
        decision['message'] = f'{message}。{NOTE}'
    return (json.dumps({'hookSpecificOutput': {'hookEventName': 'PermissionRequest', 'decision': decision}}, ensure_ascii=False) + '\n').encode()


def verdict(reply):
    """`crash`・`allow`・`deny`・`broken`。応答の形は全バイトで比べるので、ここでは種類だけを読む。"""
    if reply.get('crash'):
        return 'crash'
    try:
        behavior = json.loads(bytes.fromhex(reply['stdout']))['hookSpecificOutput']['decision']['behavior']
    except (ValueError, KeyError, TypeError):
        return 'broken'
    return behavior if behavior in ('allow', 'deny') else 'broken'


def expected_reply(old):
    """旧版の結果から、Rust が返すはずの結果を作る。応答の前に落ちる入力だけを読み替える。"""
    if verdict(old) == 'crash':
        return {'exit': 0, 'stdout': response('deny', UNFINISHED).hex(), 'stderr': '', 'record': None}
    return {name: old[name] for name in ('exit', 'stdout', 'stderr', 'record')}


CATEGORIES = ('旧版が deny・Rust が allow', '旧版が落ちて Rust が allow', '旧版が allow・Rust が deny', 'そのほかの差')


def category(old, new):
    """違いの種類。違わなければ `None`。"""
    before, after = verdict(old), verdict(new)
    if before == 'deny' and after == 'allow':
        return CATEGORIES[0]
    if before == 'crash' and after == 'allow':
        return CATEGORIES[1]
    if before == 'allow' and after == 'deny':
        return CATEGORIES[2]
    wanted = expected_reply(old)
    return None if all(new.get(name) == value for name, value in wanted.items()) else CATEGORIES[-1]


def readable(value):
    if isinstance(value, dict):
        return {name: readable(item) for name, item in value.items() if name not in ('lines', 'id')}
    if isinstance(value, str) and value and re.fullmatch('(?:[0-9a-f]{2})+', value):
        return bytes.fromhex(value).decode('utf-8', 'backslashreplace')
    return value


class Tally:
    """違いを種類ごとに集める。"""

    def __init__(self):
        self.found = {name: [] for name in CATEGORIES}
        self.verdicts = collections.defaultdict(collections.Counter)
        self.lines = set()
        self.unrecorded = []

    def check(self, group, case, old, new, *, record_free=False, count_as=None):
        kind = verdict(old)
        self.verdicts[group][count_as or kind] += 1
        self.lines |= set(old.get('lines', ()))
        name = category(old, new)
        if name:
            self.found[name].append((case, old, new))
        if not record_free and kind in ('allow', 'deny') and (old['record'] is None or new['record'] is None):
            self.unrecorded.append(case['id'])

    def add(self, name, case, old, new):
        self.found[name].append((case, old, new))

    @property
    def total(self):
        return sum(map(len, self.found.values())) + len(self.unrecorded)

    def report(self, stream=sys.stdout, limit=12):
        """許しすぎる側の違いを先に出す。"""
        for name in CATEGORIES:
            for case, old, new in self.found[name][:limit]:
                print(f'R4P: {name}: {case["id"]}\n  入力: {readable(case.get("stdin", b"").hex()) if isinstance(case.get("stdin", b""), bytes) else case.get("stdin")}\n'
                      f'  環境: { {key: value for key, value in case.get("env", {}).items() if key != "TZ"} }\n  旧版: {readable(old)}\n  Rust: {readable(new)}', file=stream)
            if len(self.found[name]) > limit:
                print(f'R4P: {name}: ほかに {len(self.found[name]) - limit} 件', file=stream)
        if self.unrecorded:
            print(f'R4P: 記録が 1 行も無い: {len(self.unrecorded)} 件 {self.unrecorded[:limit]}', file=stream)

    def summary(self):
        return '・'.join(f'{name} {len(self.found[name])} 件' for name in CATEGORIES) + f'・記録の行が無い {len(self.unrecorded)} 件'


# ---------------------------------------------------------------- 繰り返しの形

def encoded(value):
    return (value if isinstance(value, bytes) else os.fsencode(value)).hex()


def row(case, log):
    env = dict(case['env'])
    if log is not None:
        env[ENV['log']] = log
    return {'id': case['id'], 'env': {name: encoded(value) for name, value in env.items()}, 'stdin': case['stdin'].hex()}


def legacy_batch(rows, cwd, source=None, keep=False):
    argv = [sys.executable, '-I', '-B', str(DRIVER), 'batch', str(source or LEGACY), str(NOW)]
    data = ''.join(json.dumps({**item, 'keep': True} if keep else item) + '\n' for item in rows).encode()
    result = run(argv, cwd=cwd, env={'TZ': fixed_cases.TZ, 'LANG': 'C.UTF-8'}, data=data)
    if result.returncode or result.stderr:
        raise Mismatch(f'旧版を動かす側が失敗した: {result.stderr.decode(errors="replace")[-1500:]}')
    return replies(rows, result.stdout)


def rust_batch(rows, cwd, keep=False):
    env = {'TZ': fixed_cases.TZ, 'LOOP_PERMISSION_CONTRACT_BATCH': '1', 'LOOP_PERMISSION_CONTRACT_NOW': str(NOW)}
    result = run([str(FIXTURE)], cwd=cwd, env=env, data=''.join(json.dumps(item) + '\n' for item in rows).encode())
    if result.returncode or result.stderr:
        raise Mismatch(f'検査専用の入口が失敗した: 終了 {result.returncode} {result.stderr.decode(errors="replace")[-1500:]}')
    out = replies(rows, result.stdout)
    if not keep:
        for item, reply in zip(rows, out):
            # 記録は、書かれたファイルの中身で比べる。入口が返す控えも、同じ中身でなければならない。
            written = take_record(bytes.fromhex(item['env'][ENV['log']]))
            if written != reply['record']:
                raise Mismatch(f'{item["id"]}: 記録の控えと、書かれたファイルの中身が違う: {readable(reply["record"])!r} / {readable(written)!r}')
    return out


def replies(rows, stdout):
    out = [json.loads(line) for line in stdout.splitlines()]
    if [reply.get('id') for reply in out] != [item['id'] for item in rows]:
        raise Mismatch(f'返った行の数か順が違う: {len(out)} 行(渡したのは {len(rows)} 行)')
    return out


def take_record(path):
    try:
        with open(path, 'rb') as handle:
            raw = handle.read()
        os.unlink(path)
    except OSError:
        return None
    return raw.hex()


class Batches:
    """場面を小分けにして、旧版と Rust を並べて流す。記録のファイルは、側と件ごとに別にする。"""

    def __init__(self, world, native=None, source=None):
        self.world = world
        self.source = source
        self.native = native
        self.serial = 0
        # 機械を起動した後の最初の `git` は、判定の時間の上限(3 秒)より長くかかる機械がある。上限の外で先に 1 回動かす。
        if run(['git', '--version'], cwd=world.start, env={'PATH': fixed_cases.PATH}).returncode:
            raise Mismatch('git を起動できない')

    def __call__(self, cases):
        self.serial += 1
        turn = self.serial
        old_rows = [row(case, f'{self.world.logs}/o{turn}-{index}') for index, case in enumerate(cases)]
        new_rows = [row(case, f'{self.world.logs}/n{turn}-{index}') for index, case in enumerate(cases)]
        native = self.native or (lambda rows: rust_batch(rows, self.world.start))
        size = max(1, min(CHUNK, -(-len(cases) // WORKERS)))
        parts = range(0, len(cases), size)
        with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
            old = pool.map(lambda at: legacy_batch(old_rows[at:at + size], self.world.start, self.source), parts)
            old = [reply for part in old for reply in part]
            new = [reply for part in pool.map(lambda at: native(new_rows[at:at + size]), parts) for reply in part]
        return old, new


def shuffled(batches, cases, old, new):
    """件の順を入れ替えてもう 1 回流し、どちらの側も同じ結果になることを見る。"""
    order = list(range(len(cases)))
    random.Random(f'{SEED}-shuffle').shuffle(order)
    again_old, again_new = batches([cases[index] for index in order])
    for index, second_old, second_new in zip(order, again_old, again_new):
        for side, first, second in (('旧版', old[index], second_old), ('Rust', new[index], second_new)):
            if second != first:
                raise Mismatch(f'{cases[index]["id"]}: 件の順を入れ替えると{side}の結果が変わる(前の件の状態が残っているか、子の git が時間切れ): {readable(first)} / {readable(second)}')
    return len(order)


# ---------------------------------------------------------------- 組 A

def group_a(tally, batches, world, native=None):
    counts = collections.Counter()
    env = {name: value for name, value in os.environ.items() if not name.startswith(('DEV_WORKFLOW_', 'LOOP_PERMISSION_', 'GIT_'))} | {'LANG': 'C.UTF-8', 'TZ': 'UTC'}
    for mark, name in OLD_TESTS.items():
        work = world.base / f'old-tests/{mark}'
        work.mkdir(parents=True)
        argv = [sys.executable, '-B', str(DRIVER), 'tests', str(LEGACY), str(old_test(name)), str(FIXTURE or ''), str(work), str(NOW), *(['--as-darwin'] if IS_MAC else [])]
        result = run(argv, cwd=work, env={**env, 'TMPDIR': str(work)})
        if result.returncode:
            raise Mismatch(f'旧版のテストを流せない: {result.stderr.decode(errors="replace")[-1500:]}')
        data = json.loads(result.stdout)
        if data['failures']:
            raise Mismatch(f'旧版のテストが落ちた: {data["failures"][:3]}')
        for item in data['rows']:
            old, new = old_test_replies(item, native)
            tally.check('A', {'id': f'{mark}-{item["id"]} {item["test"]}', 'stdin': json.dumps(item['input'], ensure_ascii=False)}, old, new, record_free=True)
            if new['record'] is None:
                tally.unrecorded.append(item['id'])
        counts.update(tests=data['tests'], rows=len(data['rows']), excluded=len(data['excluded']), skipped=data['skipped'])
    cases = shell_cases(world)
    for case, old, new in zip(cases, *batches(cases)):
        tally.check('A', case, old, new)
    return {**counts, 'examples': len(cases)}


def old_test(name):
    return LEGACY.parents[5] / 'scripts' / name


def shell_cases(world):
    """シェルの読み方のテストの例。判定だけを比べ、シェルでは実行しない(実行して比べるのは、そのテスト自身)。"""
    module = load_module(old_test(SHELL_TESTS), 'loop_permission_shell_examples')
    build = fixed_cases.Builder(world)
    for index, text in enumerate([form.format(c=char) for form in module.FORMS for char in module.CHARS] + list(module.FIXED)):
        build.bash(f'shell-{index}', text, allow=json.dumps(fixed_cases.ALL))
    return [{**case, 'id': 'A' + case['id'][1:]} for case in build.cases]


def old_test_replies(item, native=None):
    """旧版の戻り値から、応答と記録の形を作って比べる(記録の時刻は、渡した時刻)。"""
    behavior, kind, reason, subject = item['legacy']
    entry = {'time': time.strftime('%Y-%m-%dT%H:%M:%S+0000', time.gmtime(NOW)), 'tool_name': item['input'].get('tool_name'), 'cwd': item['input'].get('cwd'), 'decision': behavior, 'kind': kind, 'reason': reason, 'subject': subject}
    old = {'exit': 0, 'stdout': response(behavior, reason if behavior == 'deny' else None).hex(), 'stderr': '', 'record': (json.dumps(entry, ensure_ascii=False) + '\n').encode().hex()}
    if native is not None:
        return old, native(old)
    reply = item['native']
    lines = reply['stdout'].splitlines()
    if reply['exit'] or reply['stderr'] or len(lines) != 1:
        raise Mismatch(f'{item["id"]}: 検査専用の入口が失敗した: {reply}')
    new = json.loads(lines[0])
    if new['record'] != reply['record']:
        raise Mismatch(f'{item["id"]}: 記録の控えと、書かれたファイルの中身が違う')
    return old, new


# ---------------------------------------------------------------- 旧版の拒否の行

# `raise` の行は、2 本の比較器が重ならず、漏れもなく受け持つ。ここにある関数は R4P-2 の `check_loop_permission_git.py`、残りは
# すべてこの比較器。
GIT_FUNCTIONS = ('environment_command', 'check_script_places', 'check_patch_links')
GIT_PREFIXES = ('git_', 'read_git_', 'check_git', '_check_git', 'check_gh', 'review_')
# この比較器の範囲で、場面が通さない行。字面で探す(ちょうど 1 か所ずつ)。
UNREACHABLE = {
    'raise other(f"中身の検査が上限({TREE_SECONDS:g} 秒)を超える")': '15 秒かかる場面は作らない。旧版のテストと Rust の単体検査(上限の値と、時間の判定の関数。関数を呼ぶ所は見ない)が見る',
    'raise other("HOME が無いので ~ を解けない")': '引用の外の ~ は tokenize が先に拒否するので、`tilde` は真にならない',
    'raise other(f"~ の形を解けない: {word[:100]}")': '同上',
}


def raise_sites(source, git=False):
    """受け持つ `raise` の文の行。`git` が真なら R4P-2 の範囲。"""
    tree = ast.parse(source)
    lines = lambda node: {item.lineno for item in ast.walk(node) if isinstance(item, ast.Raise)}
    of_git = set().union(*(lines(top) for top in tree.body if isinstance(top, ast.FunctionDef) and (top.name in GIT_FUNCTIONS or top.name.startswith(GIT_PREFIXES))))
    return of_git if git else lines(tree) - of_git


def check_raises(reached, source, unreachable=None, git=False):
    """受け持つ拒否の行の全部を 1 回以上通す。届かない行は、理由つきの表とちょうど同じ。"""
    lines = source.split('\n')
    wanted = raise_sites(source, git)
    known = set()
    for text in UNREACHABLE if unreachable is None else unreachable:
        found = [number for number, line in enumerate(lines, 1) if line.strip() == text]
        if len(found) != 1:
            raise Mismatch(f'届かない行の字面が、旧版にちょうど 1 か所に無い: {text}')
        known.add(found[0])
    missed = wanted - reached
    if missed != known:
        raise Mismatch('拒否の行の網羅が違う: ' + '・'.join(f'{number}: {lines[number - 1].strip()[:90]}' for number in sorted(missed ^ known)))
    return len(wanted) - len(known)


# ---------------------------------------------------------------- 組 B・C

def group_b(tally, batches, world):
    cases = fixed_cases.cases(world)
    before = scene.snapshot(world.base, skip=('/logs', '/old-tests'))
    old, new = batches(cases)
    for case, one, two in zip(cases, old, new):
        tally.check('B', case, one, two)
    if scene.snapshot(world.base, skip=('/logs', '/old-tests')) != before:
        raise Mismatch('組 B の判定の前後で、場面のフォルダが変わった')
    crashed = {case['id'] for case, reply in zip(cases, old) if verdict(reply) == 'crash'}
    marked = {case['id'] for case in cases if case['id'].startswith('B-crash-')}
    if crashed != marked:
        raise Mismatch(f'旧版が落ちる場面の印が違う: {sorted(crashed ^ marked)[:8]}')
    count = shuffled(batches, cases, old, new)
    return cases, old, new, count


def group_c(tally, batches, world, seed, count, shuffle=True):
    moved = 0
    for start in range(0, count, SHUFFLED_C):
        cases = random_cases.generate(world, seed, min(SHUFFLED_C, count - start), start)
        old, new = batches(cases)
        for case, one, two in zip(cases, old, new):
            tally.check('C', case, one, two)
        if start == 0 and shuffle:
            moved = shuffled(batches, cases, old, new)
    seen = tally.verdicts['C']
    if seen['allow'] < count * MINIMUM_ALLOW:
        raise Mismatch(f'組 C の allow が {MINIMUM_ALLOW:.0%} に届かない: {seen["allow"]} / {count}')
    if seen['crash']:
        raise Mismatch(f'組 C に、旧版が落ちる場面がある: {seen["crash"]} 件')
    return moved


# ---------------------------------------------------------------- 組 D: 1 件ずつの起動

TIME_FIELD = re.compile(rb'\A\{"time": "([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}[+-][0-9]{4})", ')


def split_time(record):
    """記録の行の時刻と、時刻を除いた残り。"""
    if record is None:
        return None, None
    raw = bytes.fromhex(record)
    match = TIME_FIELD.match(raw)
    if not match:
        raise Mismatch(f'記録の時刻の形が違う: {raw[:80]!r}')
    return match.group(1).decode(), raw[match.end():].hex()


class Launcher:
    """旧版か Rust を、同じ補助(`launch.py`)を通して 1 件だけ起動する。"""

    def __init__(self, world, legacy=None):
        self.world = world
        self.legacy = legacy or LEGACY
        self.serial = 0
        self.folder = world.base / 'launch'
        self.folder.mkdir(exist_ok=True)

    def argv(self, side, args=(), isolated=True):
        if side == 'native':
            return [str(FIXTURE), *args]
        return [sys.executable, *(['-I'] if isolated else []), '-B', str(self.legacy), *args]

    def spec(self, side, argv, env, launch=None, log=True):
        self.serial += 1
        number = self.serial
        path = self.folder / f'{number}.log'
        values = {name: value for name, value in env.items() if value is not None}
        if log:
            values[ENV['log']] = str(path)
        cwd = str(self.world.start)
        spec = {'argv': argv, 'env': values, 'cwd': cwd, 'core': 0, **(launch or {})}
        if spec.get('remove_cwd'):
            spec['cwd'] = str(self.folder / f'{number}.gone')
        spec = json.loads(json.dumps(spec, default=os.fsdecode))
        file = self.folder / f'{number}.json'
        file.write_text(json.dumps(spec), encoding='utf-8')
        return [sys.executable, '-I', '-B', str(LAUNCH), str(file)], path

    def __call__(self, side, case, *, args=(), launch=None, extra=None, argv=None, isolated=True):
        command, log = self.spec(side, argv or self.argv(side, args, isolated), {**case['env'], **(extra or {})}, launch)
        started = int(time.time())
        result = run(command, cwd=self.world.start, env={'LANG': 'C.UTF-8'}, data=case['stdin'])
        moment, record = split_time(take_record(log))
        return {'exit': result.returncode, 'stdout': result.stdout.hex(), 'stderr': result.stderr.hex(), 'record': record, 'time': moment, 'window': (started, int(time.time()) + 1)}


def section(case_id):
    """場面の節の名前(番号と、細かい形を落とす)。"""
    name = re.sub(r'(?:-[0-9]+)+$', '', case_id.removeprefix('B-'))
    return name


def outcome(reply):
    kind = verdict(reply)
    if kind == 'deny' and reply['record'] is not None:
        return 'deny-' + str(json.loads(bytes.fromhex(reply['record']))['kind'])
    return kind


# 許す種類ごとの代表(Linux と Mac の両方で流す)。
ALLOWED = ('echo a', 'npm ci', 'npm test a', 'CDPATH= cd -P -- sub && pwd -P', 'CDPATH= cd -P -- {pr} && pwd -P', 'CDPATH= cd -P -- sub && echo a', 'CDPATH= cd -P -- sub && echo a; echo b', 'mkdir a', 'touch a', 'tee a', 'rmdir empty', 'rm safe.txt', 'rm -rf ordinary', 'rm -rf dir-link/', 'cp safe.txt b', 'mv safe.txt b', 'sed -n 1p safe.txt',
           "sed s/a/b/g safe.txt", 'sed -i s/a/b/ safe.txt', 'find . -name x', "awk '{print}' safe.txt", 'export LANG=C', 'LC_ALL=C', 'echo a > o', 'echo a > .claude/reviews/x', 'echo a > /dev/null', 'echo a 2>&1', 'cat < safe.txt', 'cat {pr}/skills/x.md', 'command -v git', 'builtin echo a', 'cat safe-link', 'rm one', 'echo a | tee o', 'cat -- -safe')


def allowed_cases(world):
    build = fixed_cases.Builder(world)
    for index, text in enumerate(ALLOWED):
        build.bash(f'allowed-{index}', text)
    for tool, key, path in (('Write', 'file_path', '.claude/reviews/x'), ('Edit', 'file_path', '.claude/grasp.md'), ('NotebookEdit', 'notebook_path', '.claude/reviews/n'), ('Read', 'file_path', f'{world.pr}/skills/x.md'), ('Grep', 'path', str(world.pr))):
        build.call(f'allowed-{tool}', tool, {key: path})
    return build.cases


def representatives(cases, old):
    """組 B の節と結果の種類ごとに、最初の 1 件。Mac では、節の名前の始めの部分ごとに 1 件。"""
    chosen = {}
    for case, reply in zip(cases, old):
        kind = outcome(reply)
        name = section(case['id'])
        if IS_MAC:
            name = name.split('-')[0]
        chosen.setdefault((name, kind), case)
    return list({case['id']: case for case in chosen.values()}.values())


CRASHES = ('B-crash-name-high-allow', 'B-crash-cwd-low-allow', 'B-crash-subject-last-allow', 'B-crash-name-high-deny', 'B-crash-nested-list', 'B-crash-nested-map', 'B-crash-nested-allow', 'B-crash-allow-list-words-prefix-one', 'B-crash-allow-list-words-prefix-true', 'B-crash-allow-list-words-prefix-float',
           'B-crash-allow-list-order-fall-first', 'B-crash-chain-worktree', 'B-crash-chain-cwd')


def compare_single(tally, case, old, new, *, group='D', clock=True, count_as=None):
    """1 件ずつの起動の結果を照らす。時刻は、除いた残りを全バイトで比べ、実際の時刻の間にあることを別に見る。"""
    if old['exit'] == 1 and not old['stdout']:
        old = {**old, 'crash': 'uncaught'}
    tally.check(group, case, old, new, count_as=count_as)
    for side in (old, new):
        if side['time'] is not None and clock:
            moment = calendar.timegm(time.strptime(side['time'][:19], '%Y-%m-%dT%H:%M:%S'))
            sign = -1 if side['time'][19] == '-' else 1
            moment -= sign * (int(side['time'][20:22]) * 3600 + int(side['time'][22:24]) * 60)
            if not side['window'][0] <= moment <= side['window'][1]:
                raise Mismatch(f'{case["id"]}: 記録の時刻が、起動の始めと終わりの間に無い: {side["time"]} {side["window"]}')
    if old['time'] is not None and new['time'] is not None and old['time'][19:] != new['time'][19:]:
        tally.add(CATEGORIES[-1], case, {'time': old['time']}, {'time': new['time']})


# 本物の hook の形(固定の読み込み器 → 使い捨てのコピー)の入れ子の境目。(入力の段, 許可リストの段)
NEST_LIMITS = {'tool_input': 986, 'tool_name': 986, 'allow': 985}
# 作業フォルダとプラグインの場所を解く経路は、深いリンクの連なりで旧版が落ちる。最後に通る段。
CHAIN_LIMITS = {'worktree': 984, 'plugin': 984, 'cwd': 985, 'both-cwd': 985}
# 残りの経路は、この段を超えると、決まった理由で拒否する。
LINK_STEPS = 40
LINK_REASON = 'リンクが多すぎて行き先を決められない'


def nest_case(world, where, count, square):
    junk = fixed_cases.nested(count, square)
    build = fixed_cases.Builder(world)
    text = json.dumps({'tool_name': 'Bash', 'tool_input': {'command': 'echo a'}, 'cwd': str(world.wt)})
    name = f'nest-{where}-{"list" if square else "map"}-{count}'
    if where == 'tool_input':
        build.add(name, text.replace('"echo a"', f'"echo a", "x": {junk}').encode())
    elif where == 'tool_name':
        build.add(name, text.replace('"Bash"', junk).encode())
    else:
        build.add(name, text.encode(), allow='[{"kind":"all","x":' + junk + '}]')
    return build.cases[0]


CHAIN_ROUTES = {
    'worktree': (None, None, {'worktree': '{wt}/chain/w{n}'}),
    'plugin': (None, None, {'plugin': '{wt}/chain/p{n}'}),
    'cwd': ('echo a', 'chain/w{n}', {}),
    'path': ('cat ./chain/l{n}', None, {}),
    'path-parent': ('cat chain/d{n}/x.txt', None, {}),
    'path-up': ('cat chain/d{n}/..', None, {}),
    'command': ('./chain/l{n} a', None, {}),
    'long-option': ('cat --x=./chain/l{n}', None, {}),
    'short-option': ('cat -ol{n}', 'chain', {}),
    'assign': ('LANG=./chain/l{n} echo a', None, {}),
    'export': ('export LANG=./chain/l{n}', None, {}),
    'touch': ('touch chain/l{n}', None, {}),
    'mkdir': ('mkdir chain/d{n}/new', None, {}),
    'rm': ('rm chain/l{n}', None, {}),
    'rm-tree': ('rm -rf chain/d{n}/', None, {}),
    'copy-from': ('cp chain/l{n} out', None, {}),
    'copy-to': ('cp safe.txt chain/l{n}', None, {}),
    'move-from': ('mv chain/l{n} out', None, {}),
    'redirect-out': ('echo a > chain/l{n}', None, {}),
    'redirect-in': ('cat < chain/l{n}', None, {}),
    'sed-read': ('sed p ./chain/l{n}', None, {}),
    'sed-write': ('sed -i p ./chain/l{n}', None, {}),
    'cd-form': ('CDPATH= cd -P -- chain/d{n} && pwd -P', None, {}),
    'cd-prefix': ('CDPATH= cd -P -- chain/d{n} && echo a', None, {}),
    'cd-prefix-path': ('CDPATH= cd -P -- sub && cat ../chain/l{n}', None, {}),
    'both-first': ('CDPATH= cd -P -- sub && cat ../chain/l{n}; echo a', None, {}),
    'both-second': ('CDPATH= cd -P -- sub && echo a; touch chain/l{n}', None, {}),
    'both-cwd': ('CDPATH= cd -P -- {wt}/sub && echo a; echo a', 'chain/w{n}', {}),
    'write': ('Write', 'file_path', 'chain/l{n}'),
    'write-parent': ('Write', 'file_path', 'chain/w{n}/.claude/reviews/x'),
    'read': ('Read', 'file_path', 'chain/p{n}/skills/x.md'),
    'glob-cwd': ('Glob', 'path', None),
}


def chain_case(world, route, count):
    build = fixed_cases.Builder(world)
    fill = lambda text: build.fill(text.replace('{n}', str(count)))
    first, second, third = CHAIN_ROUTES[route]
    name = f'chain-{route}-{count}'
    if first in ('Write', 'Read'):
        build.call(name, first, {second: fill(third)})
    elif first == 'Glob':
        build.call(name, first, {}, fill('{wt}/chain/p{n}'))
    else:
        cwd = None if second is None else str(world.wt / fill(second))
        build.bash(name, fill(first or 'echo a'), cwd, **{key: fill(value) for key, value in third.items()})
    return build.cases[0]


def bootstrap_argv(launcher):
    """旧 `environment-guard.py` を動かす引数の始め。Mac の `/etc` はリンクで、素の旧版は控えを作れないので、既定の監視先だけを
    実パスへ置き換えた旧版で控える(`check_r4h3.py` と同じ。控えの中のコピーは元のまま)。"""
    guard = LEGACY.with_name('environment-guard.py')
    if not IS_MAC:
        return [sys.executable, '-I', '-B', str(guard)]
    module = load_module(HERE / 's2e_commands.py', 's2e_commands')
    if sys.platform == 'darwin':
        real = os.path.realpath('/etc')
    else:
        # 模擬では、代わりの空のフォルダ。
        real = str(launcher.folder / 'etc')
        os.mkdir(real)
    wrapper = launcher.folder / 'bootstrap.py'
    wrapper.write_text(module.OLD_PATCHED.replace(module.REAL_ETC_LINE, f'real = {real!r}'), encoding='utf-8')
    return [sys.executable, '-I', '-B', str(wrapper), str(guard)]


class Hook:
    """本物の `environment-guard.py bootstrap` で使い捨てのコピーを作り、固定の読み込み器を通して旧版を起動する。"""

    def __init__(self, launcher):
        self.launcher = launcher
        world = launcher.world
        self.home = world.base / 'hook-home'
        self.home.mkdir()
        output = world.base / 'hook-copy'
        env = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': str(self.home), 'LANG': 'C.UTF-8'}
        result = run([*bootstrap_argv(launcher), 'bootstrap', '--root', str(PLUGIN), '--output', str(output)], cwd=world.start, env=env)
        if result.returncode:
            raise Mismatch(f'環境の控えを作れない: {result.stderr.decode(errors="replace")[-800:]}')
        held = json.loads(result.stdout)
        source = LEGACY.read_text(encoding='utf-8')
        loader = next(ast.literal_eval(node.value) for node in ast.parse(source).body if isinstance(node, ast.Assign) and getattr(node.targets[0], 'id', '') == 'ENVIRONMENT_LOADER')
        self.argv = [sys.executable, '-I', '-B', '-c', loader, held['guard_sha256'], held['guard'], 'hook', '--state', held['state'], '--expect-sha256', held['sha256'], '--path', 'skills/ship-task/scripts/loop-permission.py']

    def __call__(self, case):
        reply = self.launcher('legacy', case, argv=self.argv, extra={'HOME': str(self.home), 'PATH': os.environ.get('PATH', '/usr/bin:/bin')})
        if bytes.fromhex(reply['stdout']) and json.loads(bytes.fromhex(reply['stdout']))['hookSpecificOutput']['decision'].get('message') == LOADER_DENY:
            # 読み込み器が、旧版の失敗を捕まえて返した応答。
            return {**reply, 'crash': 'loader'}
        return reply

    def limit(self, make, low=1, high=1200):
        """旧版が落ちず、リンクの段の上限でも拒否しない最大の段。"""
        while low < high:
            middle = (low + high + 1) // 2
            if stopped(self(make(middle))):
                high = middle - 1
            else:
                low = middle
        return low


def stopped(reply):
    """段の数で止まった形: `crash`・`links`。止まっていなければ `None`。"""
    if verdict(reply) == 'crash':
        return 'crash'
    return 'links' if f'"reason": "{LINK_REASON}' in bytes.fromhex(reply['record'] or '').decode('utf-8', 'replace') else None


def measure(launcher):
    hook = Hook(launcher)
    world = launcher.world
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        nests = [(where, square) for where in NEST_LIMITS for square in (True, False)]
        for (where, square), limit in zip(nests, pool.map(lambda item: hook.limit(lambda n: nest_case(world, item[0], n, item[1])), nests)):
            print(f'入れ子 {where} {"[]" if square else "{}"}: {limit}')
        limits = dict(zip(CHAIN_ROUTES, pool.map(lambda route: hook.limit(lambda n: chain_case(world, route, n)), CHAIN_ROUTES)))
    print('CHAIN_LIMITS = ' + repr({route: limit for route, limit in limits.items() if route in CHAIN_LIMITS}))
    print('LINK_STEPS = ' + repr({limit for route, limit in limits.items() if route not in CHAIN_LIMITS}))


def limit_pairs(world):
    """(場面, 旧版の止まり方)。境目の最後の段と次の段。"""
    out = []
    for where, limit in NEST_LIMITS.items():
        for square in (True, False):
            out += [(nest_case(world, where, limit, square), None), (nest_case(world, where, limit + 1, square), 'crash')]
    for route in CHAIN_ROUTES:
        limit = CHAIN_LIMITS.get(route, LINK_STEPS)
        out += [(chain_case(world, route, limit), None), (chain_case(world, route, limit + 1), 'crash' if route in CHAIN_LIMITS else 'links')]
    return out


def plain_case(world, name, command='echo a', **env):
    build = fixed_cases.Builder(world)
    build.bash(name, command, **env)
    return build.cases[0]


TIMEZONES = ('UTC', 'JST-9', 'XXX+5:30', 'Asia/Tokyo', ':Asia/Tokyo', 'America/St_Johns', 'America/New_York', 'EST5EDT,M3.2.0,M11.1.0', 'Foo', '', None, 'Asia/Nope')


def timezone_file(offset, name):
    """型が 1 つだけの版 1 の TZif。"""
    import struct
    return b'TZif' + b'\0' * 16 + struct.pack('>6i', 0, 0, 0, 0, 1, len(name)) + struct.pack('>iBB', offset, 0, 0) + name


BAD_ZONES = {'name': (3600, b'\xff\xfeX\0'), 'offset': (172801, b'ONE\0'), 'offset-minus': (-172801, b'ONE\0')}
GOOD_ZONES = {'offset-last': (172800, b'ONE\0'), 'name-utf8': (3600, 'é日\0'.encode())}

# 標準入出力の異常: (名前, 付け替え, 標準入力が旧版の失敗になるか)
STREAMS = (('stdin-closed', {'stdin': 'close'}), ('stdin-directory', {'stdin': 'dir'}), ('stdin-null', {'stdin': 'null'}), ('stdout-closed', {'stdout': 'close'}), ('stdout-pipe', {'stdout': 'pipe-closed'}), ('stderr-closed', {'stderr': 'close'}), ('stderr-pipe', {'stderr': 'pipe-closed'}),
           ('all-closed', {'stdin': 'close', 'stdout': 'close', 'stderr': 'close'}), )
# `/dev/full` は Linux だけにある。
FULL_STREAMS = (('stdout-full', {'stdout': 'full'}), ('stderr-full', {'stderr': 'full'}), ('stdout-stderr-full', {'stdout': 'full', 'stderr': 'full'}))

PROTECTED_ARGS = (('.git',), ('.git/x',), ('a/.git',), ('a',), ('',), ('.claude',), ('.claude/worktrees',), ('.claude/worktrees/x',), ('.claude/worktrees/.git',), ('.claude/reviews',), ('.claude/x/worktrees',), ('.config/git',), ('.config/git/x',), ('.config',), ('.config/other',), ('x/.npmrc',), ('.npmrc/x',), ('lefthook.yml',), ('/.git/',), ('//.git',), ('a//.config//git',), ('.GIT',), ('.git ',), ('./.git',), ('doc/tasks',),
                  (b'\xff/.git',), (b'\xff',), ('日本/.claude',), (), ('a', 'b'), ('.git', 'x'), ('--is-protected',), ('a\n',))


def single_cases(tally, launcher, cases, old):
    """1 件ずつの起動で比べる場面のうち、繰り返しの形でも流せる物。"""
    by_id = {case['id']: case for case in cases}
    chosen = {case['id']: case for case in [*representatives(cases, old), *(by_id[name] for name in CRASHES), *allowed_cases(launcher.world)]}
    return list(chosen.values())


def launch_pair(launcher, case, **options):
    return launcher('legacy', case, **options), launcher('native', case, **options)


def without_time(reply):
    _, record = split_time(reply['record'])
    return {**{name: reply[name] for name in ('exit', 'stdout', 'stderr')}, 'record': record}


def group_d(tally, batches, world, cases, old):
    counts = collections.Counter()
    launcher = Launcher(world)
    before = scene.snapshot(world.base, skip=('/logs', '/old-tests', '/launch'))
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        # 1. 代表・許す種類・落ちる入力
        chosen = single_cases(tally, launcher, cases, old)
        batch_old, batch_new = batches(chosen)
        for index, (one, two) in enumerate(pool.map(lambda case: launch_pair(launcher, case), chosen)):
            case = chosen[index]
            counts['代表'] += 1
            compare_single(tally, case, {'time': None, 'crash': None, **one}, two, clock=False)
            # 繰り返しの形と、1 件ずつの起動が同じ結果になる。
            if verdict(batch_old[index]) in ('allow', 'deny') and without_time(batch_old[index]) != {name: one[name] for name in ('exit', 'stdout', 'stderr', 'record')}:
                raise Mismatch(f'{case["id"]}: 旧版の 1 件ずつの起動と繰り返しの形の結果が違う: {readable(one)} / {readable(batch_old[index])}')
            if (verdict(batch_old[index]) == 'crash') != (one['exit'] == 1 and not one['stdout']):
                raise Mismatch(f'{case["id"]}: 旧版が落ちるかが、1 件ずつの起動と繰り返しの形で違う')
            if without_time(batch_new[index]) != {name: two[name] for name in ('exit', 'stdout', 'stderr', 'record')}:
                tally.add(CATEGORIES[-1], {**case, 'id': case['id'] + '(Rust の繰り返しの形と 1 件ずつの起動)'}, batch_new[index], two)
        # 2. 境目(本物の hook の形)
        hook = Hook(launcher)
        pairs = limit_pairs(world)
        for (case, how), (one, two) in zip(pairs, pool.map(lambda item: (hook(item[0]), launcher('native', item[0])), pairs)):
            counts['境目'] += 1
            if stopped(one) != how:
                raise Mismatch(f'{case["id"]}: 旧版の境目が、固定した段と違う')
            compare_single(tally, case, one, two, clock=False)
        # 中身の数の上限ちょうどと、1 つ上。繰り返しの形では行の記録が遅いので、1 件ずつの起動だけで見る。
        many = [(plain_case(world, f'items-{name}', text), wanted) for name, text, wanted in (('last', f'cp -r {world.pr}/many new', 'allow'), ('over', f'cp -r {world.pr}/single {world.pr}/many sub', 'deny'))]
        for (case, wanted), (one, two) in zip(many, pool.map(lambda item: launch_pair(launcher, item[0]), many)):
            counts['中身の数'] += 1
            if verdict(one) != wanted:
                raise Mismatch(f'{case["id"]}: 旧版の答えが、決めた形と違う: {readable(one)}')
            compare_single(tally, case, one, two)
        # 3. 時刻と時刻帯
        zones = world.base / 'launch'
        for name, (offset, label) in {**BAD_ZONES, **GOOD_ZONES}.items():
            (zones / f'zone-{name}').write_bytes(timezone_file(offset, label))
        times = [plain_case(world, f'time-{index}', TZ=zone) for index, zone in enumerate(TIMEZONES)] + [plain_case(world, f'time-file-{name}', TZ=str(zones / f'zone-{name}')) for name in (*BAD_ZONES, *GOOD_ZONES)]
        for case, (one, two) in zip(times, pool.map(lambda case: launch_pair(launcher, case), times)):
            counts['時刻'] += 1
            name = case['id'].removeprefix('B-time-file-')
            bad = name in BAD_ZONES
            # ちょうど 48 時間のずれを Mac の libc が使うかは、確かめていない。Mac では、誤りのファイルと同じ扱いにする。
            loose = bad or name == 'offset-last'
            if loose and sys.platform == 'darwin':
                # Mac の libc は、この形のファイルを使わずに通ることがある(`check_r4h.py` と同じ)。結果は同じように照らす。
                print(f'R4P: {case["id"]}: 旧版の終了値 {one["exit"]}')
            elif (one['exit'] == 1) != bad:
                raise Mismatch(f'{case["id"]}: 旧版が時刻帯で落ちるかが、決めた形と違う: {readable(one)}')
            compare_single(tally, case, one, two, count_as='bad-zone' if loose and IS_MAC else None)
        # 4. 標準入出力の異常。閉じた標準の fd は、`/dev/null` を渡した旧版と比べる(#400 の 2026-11-12 08:55 の決定)。
        streams = [(plain_case(world, f'stream-{name}-{shape}', text), launch) for name, launch in STREAMS + (() if IS_MAC else FULL_STREAMS) for shape, text in (('allow', 'echo a'), ('deny', 'cat ../x'))]

        def stream(item):
            case, launch = item
            return launch_closed(launcher, case, launch)
        for (case, launch), (one, two, raw) in zip(streams, pool.map(stream, streams)):
            counts['標準入出力'] += 1
            counts['閉じた標準の fd'] += check_closed(tally, case, raw, two)
            compare_stream(tally, case, launch, one, two)
        # 5. 消えた作業フォルダ
        gone = [plain_case(world, f'gone-{name}', worktree=value, plugin=other) for name, value, other in (('worktree', 'x', str(world.pr)), ('plugin', str(world.wt), 'x'), ('neither', str(world.wt), str(world.pr)))]
        for case, (one, two) in zip(gone, pool.map(lambda case: launch_pair(launcher, case, launch={'remove_cwd': True}), gone)):
            counts['消えた作業フォルダ'] += 1
            if (one['exit'] == 1) != ('neither' not in case['id']):
                raise Mismatch(f'{case["id"]}: 旧版が落ちるかが、決めた形と違う')
            compare_single(tally, case, one, two, clock=False)
        # 6. PATH の無い環境。`git` の件は、数の読めない `GIT_CONFIG_COUNT` で git がいつも失敗するので、起動が遅くて時間切れになっても答えは同じ。
        bare = [(plain_case(world, 'no-path-allow', PATH=None), 'allow'), (plain_case(world, 'no-path-git', 'git status', allow=json.dumps(fixed_cases.ALL), PATH=None, GIT_CONFIG_COUNT='x'), 'deny')]
        if not IS_MAC:
            # git が見つかって動くと `allow` になる件。Mac の `/usr/bin/git` は、最初の起動が遅いので入れない。
            bare.append((plain_case(world, 'no-path-git-runs', 'git status', allow=json.dumps(fixed_cases.ALL), PATH=None), 'allow'))
        for (case, wanted), (one, two) in zip(bare, pool.map(lambda item: launch_pair(launcher, item[0]), bare)):
            counts['PATH なし'] += 1
            if 'PATH' in case['env'] or verdict(one) != wanted:
                raise Mismatch(f'{case["id"]}: 旧版の答えが、決めた形と違う: {readable(one)}')
            compare_single(tally, case, one, two)
        # 7. 中止の信号
        for name, lead, ignore in (('empty', b'', False), ('part', b'{"tool_name": "Bash"', False), ('ignored', None, True)):
            case = plain_case(world, f'interrupt-{name}')
            one, two = (interrupted(launcher, side, case, lead, ignore) for side in ('legacy', 'native'))
            counts['中止の信号'] += 1
            tally.verdicts['D']['interrupt'] += 1
            compare_interrupt(tally, case, one, two, ignore)
        # 8. --is-protected
        protected = protected_cases(world, launcher)
        for case, (one, two, raw) in zip(protected, pool.map(lambda item: launch_closed(launcher, item, item['launch'], args=item['args'], isolated=False), protected)):
            counts['--is-protected'] += 1
            counts['閉じた標準の fd'] += raw is not None
            tally.verdicts['D']['protected-check'] += 1
            compare_protected(tally, case, one, two)
        # 9. わざと起こす異常終了
        for point, args in (('decide', ()), ('record', ()), ('is-protected', ('--is-protected', '.git'))):
            case = plain_case(world, f'panic-{point}')
            reply = launcher('native', case, args=args, extra={'LOOP_PERMISSION_CONTRACT_PANIC': point})
            wanted = {'exit': 101, 'stdout': '', 'stderr': '', 'record': None} if args else {'exit': 0, 'stdout': response('deny', UNFINISHED).hex(), 'stderr': '', 'record': None}
            counts['異常終了'] += 1
            tally.verdicts['D']['panic'] += 1
            if any(reply[name] != value for name, value in wanted.items()):
                tally.add(CATEGORIES[1] if verdict(reply) == 'allow' else CATEGORIES[-1], case, wanted, reply)
    if scene.snapshot(world.base, skip=('/logs', '/old-tests', '/launch', '/hook-home', '/hook-copy')) != before:
        raise Mismatch('組 D の判定の前後で、場面のフォルダが変わった')
    return dict(counts)


def launch_closed(launcher, case, launch, **options):
    """(比べる旧版, Rust, 閉じたまま起動した旧版)。閉じる fd が無ければ、3 つ目は `None`。"""
    opened = {key: 'null' if mode == 'close' else mode for key, mode in launch.items()}
    raw = launcher('legacy', case, launch=launch, **options) if opened != launch else None
    return launcher('legacy', case, launch=opened, **options), launcher('native', case, launch=launch, **options), raw


def check_closed(tally, case, raw, new):
    """閉じたまま起動した旧版が `allow` の応答を出さないのに、Rust が出す件を見落とさない。"""
    if raw is None:
        return 0
    if verdict(new) == 'allow' and verdict(raw) != 'allow':
        tally.add(CATEGORIES[1] if raw['exit'] else CATEGORIES[0], {**case, 'id': case['id'] + '(閉じたままの旧版)'}, raw, new)
    return 1


def compare_stream(tally, case, launch, old, new):
    """標準入出力の異常。標準出力を付け替えた件は応答が見えないので、終了値・標準エラー・記録で比べる。"""
    if launch.get('stdout') and old['record'] is not None:
        tally.verdicts['D']['hidden'] += 1
        same = all(old[name] == new[name] for name in ('exit', 'stdout', 'stderr', 'record'))
        if not same:
            tally.add(CATEGORIES[-1], case, old, new)
        return
    compare_single(tally, case, old, new, clock=False)


def process_state(pid, proc):
    """(引数の列か、1 行につないだ引数, 状態の 1 文字, fd 0 の読み取りで待っているか〈見られなければ None〉)。終わっていれば None。"""
    if not proc:
        shown = subprocess.run(['ps', '-ww', '-o', 'state=', '-o', 'command=', '-p', str(pid)], env={'LANG': 'C.UTF-8', 'PATH': '/usr/bin:/bin'}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, timeout=30).stdout
        state, _, command = os.fsdecode(shown).strip().partition(' ')
        return (command.strip(), state[:1], None) if state else None
    try:
        words = Path(f'/proc/{pid}/cmdline').read_bytes().split(b'\0')[:-1]
        state = Path(f'/proc/{pid}/stat').read_text().rpartition(')')[2].split()[0]
    except (FileNotFoundError, ProcessLookupError):
        return None
    number = {'x86_64': '0', 'aarch64': '63'}.get(os.uname().machine)
    try:
        reading = Path(f'/proc/{pid}/syscall').read_text().split()[:2] == [number, '0x0'] if number else None
    except OSError:
        reading = None
    return [os.fsdecode(word) for word in words], state, reading


def wait_reading(child, target, read_end, name, *, limit=60, proc=sys.platform == 'linux'):
    """`child` が補助から `target` に替わり、書いた分を読み終えて、標準入力の続きを待つまで待つ。期限を過ぎたら `Mismatch`。

    Linux は、fd 0 の `read` で待っていることを `/proc` で見る。見られない所(Mac)は、続けて `STEADY` 回、同じ姿で眠っていることを見る。
    """
    deadline, steady, seen = time.monotonic() + limit, 0, None
    while time.monotonic() < deadline:
        if child.poll() is not None:
            raise Mismatch(f'{name}: 信号の前に終わった(終了 {child.returncode})')
        seen = process_state(child.pid, proc)
        left = struct.unpack('i', fcntl.ioctl(read_end, termios.FIONREAD, struct.pack('i', 0)))[0]
        if seen and left == 0:
            command, state, reading = seen
            # Mac の Python は、起動した後に実行ファイルのパスだけが替わることがあるので、終わりの引数で見る。
            replaced = command == target if proc else command.endswith(' '.join(target[1:]) or target[0])
            asleep = replaced and state in ('S', 'I') and reading is not False
            if asleep and reading:
                return
            steady = steady + 1 if asleep else 0
            if steady >= STEADY:
                return
        else:
            steady = 0
        time.sleep(0.02)
    raise Mismatch(f'{name}: 標準入力を読んで待つ所まで {limit} 秒で進まない: {seen}')


def interrupted(launcher, side, case, lead, ignore):
    """標準入力を読んで待っていることを確かめてから、中止の信号を送る。"""
    target = launcher.argv(side)
    command, log = launcher.spec(side, target, case['env'], {'sigint': 'ignore'} if ignore else None)
    # Mac では、パイプに残った量が読む側でしか見えないので、読む側もこちらで持つ。
    read_end, write_end = os.pipe()
    try:
        with subprocess.Popen(command, cwd=launcher.world.start, env={'LANG': 'C.UTF-8'}, stdin=read_end, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True) as child:
            try:
                if lead:
                    os.write(write_end, lead)
                wait_reading(child, target, read_end, f'{case["id"]}({side})')
                os.kill(child.pid, signal.SIGINT)
                if ignore:
                    # `kill` が戻った時には、信号は捨てられたか、相手に届いている。その後に書くので、読み取りは必ず信号の後になる。
                    with open(write_end, 'wb', closefd=False) as stream:
                        stream.write(case['stdin'])
                    os.close(write_end)
                    write_end = None
                # 無視しない場面は、信号だけで終わることを見るので、終わるまで標準入力を閉じない。
                stdout, stderr = child.communicate(timeout=60)
            finally:
                if child.poll() is None:
                    child.kill()
    finally:
        os.close(read_end)
        if write_end is not None:
            os.close(write_end)
    moment, record = split_time(take_record(log))
    return {'exit': child.returncode, 'stdout': stdout.hex(), 'stderr': stderr.hex(), 'record': record, 'time': moment}


def compare_interrupt(tally, case, old, new, ignore):
    for side, reply in (('旧版', old), ('Rust', new)):
        if LAUNCH.name.encode() in bytes.fromhex(reply['stderr']):
            raise Mismatch(f'{case["id"]}: 起動の補助の段階で信号が届いた({side}): {readable(reply)}')
    if ignore:
        same = all(old[name] == new[name] for name in ('exit', 'stdout', 'stderr', 'record')) and old['exit'] == 0 and old['record'] is not None
    else:
        last = lambda reply: bytes.fromhex(reply['stderr']).splitlines()[-1:]
        if old['exit'] != -signal.SIGINT or old['stdout'] or old['record']:
            raise Mismatch(f'{case["id"]}: 旧版が信号で終わらない: {readable(old)}')
        if READING_LINE not in bytes.fromhex(old['stderr']):
            raise Mismatch(f'{case["id"]}: 旧版が標準入力を読む前に信号が届いた: {readable(old)}')
        # 呼出しの履歴の途中の行は、旧版のソースの行なので比べない。
        same = all(old[name] == new[name] for name in ('exit', 'stdout', 'record')) and last(old) == last(new) == [b'KeyboardInterrupt']
    if not same:
        tally.add(CATEGORIES[-1], case, old, new)


def protected_cases(world, launcher):
    out = []

    def add(name, args, env=None, launch=None):
        values = {'TZ': fixed_cases.TZ, 'LANG': 'C.UTF-8', **(env or {})}
        out.append({'id': f'D-protected-{name}', 'env': values, 'stdin': b'', 'args': ['--is-protected', *map(os.fsdecode, args)], 'launch': launch or {}})
    for index, args in enumerate(PROTECTED_ARGS):
        add(str(index), args)
    for index, value in enumerate(('', 'random', '0', '1', '4294967295', '4294967296', 'x', '-1', ' 1', '1 ', '+1')):
        add(f'seed-{index}', ('.git',), {'PYTHONHASHSEED': value})
    for index, value in enumerate(('', '0', '640', '639', '4300', 'x', '-1', ' 640', '640 ', '99999999999')):
        add(f'digits-{index}', ('.git',), {'PYTHONINTMAXSTRDIGITS': value})
    add('seed-digits', ('.git',), {'PYTHONHASHSEED': 'x', 'PYTHONINTMAXSTRDIGITS': 'x'})
    for key in ('stdin', 'stdout', 'stderr'):
        for mode in ('dir', 'close'):
            add(f'{key}-{mode}', ('.git',), launch={key: mode})
            add(f'{key}-{mode}-usage', (), launch={key: mode})
    for name in (*BAD_ZONES, *GOOD_ZONES):
        add(f'zone-{name}', ('.git',), {'TZ': str(launcher.folder / f'zone-{name}')})
    return out


def compare_protected(tally, case, old, new):
    """起動の失敗の診断は、スレッドの番号と、旧版のスクリプト・標準ライブラリのパスだけを読み替えて全バイトで比べる。"""
    def text(reply):
        raw = bytes.fromhex(reply['stderr'])
        raw = re.sub(rb'thread 0x[0-9a-f]{16}', b'thread 0x', raw)
        raw = raw.replace(os.fsencode(str(LEGACY)), b'loop-permission.py')
        return re.sub(rb'File "/[^"\n]*/lib/python3\.10/', b'File "', raw)
    if any(old[name] != new[name] for name in ('exit', 'stdout', 'record')) or text(old) != text(new):
        # 0 は「保護パスの下」なので、下の物を下でないと答える側を先に出す。
        tally.add(CATEGORIES[0] if old['exit'] == 0 and new['exit'] == 1 else CATEGORIES[-1], case, old, new)


# ---------------------------------------------------------------- 組 E: 記録

LIMIT = 1048576


def record_specs():
    """(名前, フォルダを作る関数, 記録のパスを返す関数, 書かれるか)。関数は、側ごとのフォルダを受け取る。"""
    def file(name, data=b'', mode=0o600):
        def make(folder, _):
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            os.chmod(path, mode)
        return make

    def sized(gap):
        # 足した後の大きさが、上限からちょうど `gap` だけ離れる。
        def make(folder, line):
            with open(folder / 'log', 'wb') as handle:
                handle.truncate(LIMIT - line + gap)
        return make

    def folder(name, mode=0o700):
        def make(base, _):
            path = base / name
            path.mkdir(parents=True)
            os.chmod(path, mode)
        return make

    def link(target, name):
        def make(base, _):
            (base / 'real').mkdir()
            (base / 'file').write_bytes(b'')
            os.symlink(target, base / name)
        return make

    def fifo(base, _):
        os.mkfifo(base / 'log')
    at = lambda name: lambda base: f'{base}/{name}'
    slashes = lambda count: lambda base: '/' * (count - 1) + f'{base}/log'
    up = lambda base: os.path.relpath(base / 'log', base.parents[2] / 'start')
    nothing = lambda base, _: None
    rows = [
        ('new', nothing, at('log'), True), ('empty', file('log'), at('log'), True), ('more', file('log', b'x\n'), at('log'), True), ('no-newline', file('log', b'x'), at('log'), True), ('mode', file('log', b'', 0o644), at('log'), True), ('mode-all', file('log', b'', 0o777), at('log'), True),
        ('size-under', sized(-1), at('log'), True), ('size-equal', sized(0), at('log'), True), ('size-over', sized(1), at('log'), False), ('size-full', file('log', b'x' * LIMIT), at('log'), False), ('size-huge', file('log', b'x' * (LIMIT + 1)), at('log'), False),
        ('up', nothing, at('missing/../log'), True), ('up-twice', nothing, at('a/b/../../log'), True), ('dot', nothing, at('./log'), True), ('double', nothing, at('/log'), True), ('trailing', nothing, at('log/'), True), ('trailing-dot', nothing, at('log/.'), True), ('trailing-file', file('log'), at('log//'), True),
        ('two-slashes', nothing, slashes(2), False), ('three-slashes', nothing, slashes(3), True), ('four-slashes', nothing, slashes(4), True), ('relative', nothing, up, True), ('relative-dot', nothing, lambda base: './' + up(base), True),
        ('root', nothing, lambda base: '/', False), ('current', nothing, lambda base: '.', False), ('missing-parent', nothing, at('missing/log'), False), ('file-parent', file('file'), at('file/log'), False), ('folder', folder('log'), at('log'), False),
        ('link', link('file', 'log'), at('log'), False), ('link-dangling', link('none', 'log'), at('log'), False), ('link-parent', link('real', 'way'), at('way/log'), False), ('link-parent-up', link('real', 'way'), at('way/../log'), True),
        ('fifo', fifo, at('log'), False), ('device', nothing, lambda base: '/dev/null', False), ('read-only', file('log', b'', 0o400), at('log'), False), ('write-only', file('log', b'', 0o200), at('log'), True), ('closed-parent', folder('d', 0o500), at('d/log'), False),
        ('no-enter', folder('d', 0o600), at('d/log'), False), ('no-list', folder('d', 0o300), at('d/log'), False), ('name-last', nothing, at('n' * 255), True), ('name-over', nothing, at('n' * 256), False), ('space', nothing, at('a b\n日本'), True), ('none', nothing, lambda base: None, False), ('blank', nothing, lambda base: '', False),
    ]
    if not IS_MAC:
        rows.append(('bytes', nothing, lambda base: os.fsencode(base) + b'/\xff\xe3', True))
    return rows


def flat(root):
    """中身・権限・種類だけの一覧(番号は側ごとに違うので除く)。"""
    return {name: item if isinstance(item, str) else (item[0], item[1], item[3]) for name, item in scene.snapshot(root).items()}


def group_e(tally, world, native=None):
    """記録のフォルダを側ごとに同じ形で作り、流した後のフォルダの全部を比べる。"""
    base = world.base / 'records'
    base.mkdir()
    before = scene.snapshot(world.base, skip=('/logs', '/old-tests', '/launch', '/records', '/hook-home', '/hook-copy'))
    commands = (('allow', 'echo a'), ('deny', 'cat ../日本/é'))
    line = {}
    for name, text in commands:
        probe = legacy_batch([row(plain_case(world, 'length', text), f'{world.logs}/length')], world.start)[0]
        line[name] = len(bytes.fromhex(probe['record']))
    made, written = [], 0
    for name, make, place, writes in record_specs():
        for shape, text in commands:
            sides = []
            for side in ('old', 'new'):
                folder = base / f'{name}-{shape}' / side
                folder.mkdir(parents=True)
                make(folder, line[shape])
                sides.append((folder, place(folder)))
            made.append((plain_case(world, f'record-{name}-{shape}', text), sides, writes))
    before_new = [flat(sides[1][0]) for _, sides, _ in made]
    old = legacy_batch([row(case, sides[0][1]) for case, sides, _ in made], world.start, keep=True)
    rows = [row(case, sides[1][1]) for case, sides, _ in made]
    new = native(rows) if native else rust_batch(rows, world.start, keep=True)
    for (case, sides, writes), start, one, two in zip(made, before_new, old, new):
        trees = [flat(folder) for folder, _ in sides]
        # 旧版の側は控えを返さないので、入口の控えは、ファイルに足された分と別に照らす。
        tally.check('E', case, {**one, 'record': None}, {**two, 'record': None}, record_free=True)
        if trees[0] != trees[1]:
            tally.add(CATEGORIES[-1], {**case, 'id': case['id'] + '(ファイル)'}, tail(trees[0]), tail(trees[1]))
        if (trees[0] != start) != writes:
            raise Mismatch(f'{case["id"]}: 旧版が記録を書くかが、決めた形と違う')
        if (two['record'] is not None) != writes:
            tally.add(CATEGORIES[-1], {**case, 'id': case['id'] + '(記録の控え)'}, {'writes': writes}, two)
        written += writes
    singles = record_singles(tally, world, base, native) if native is None else 0
    for path in base.rglob('d'):
        os.chmod(path, 0o700)
    if scene.snapshot(world.base, skip=('/logs', '/old-tests', '/launch', '/records', '/hook-home', '/hook-copy')) != before:
        raise Mismatch('組 E の判定の前後で、場面のフォルダが変わった')
    return {'書かれる': written, '書かれない': len(made) - written, '1 件ずつ': singles}


def tail(tree):
    return {name: value if isinstance(value, str) or not isinstance(value[2], bytes) else (value[0], value[1], value[2][-400:]) for name, value in tree.items()}


def record_singles(tally, world, base, native):
    """プロセスの状態で決まる記録: 権限のマスクと、ファイルの大きさの上限(途中までの書き込み)。"""
    launcher = Launcher(world)
    count = 0
    for name, launch in (('mask-0', {'umask': 0}), ('mask-077', {'umask': 0o77}), ('mask-0777', {'umask': 0o777}), ('size-0', {'fsize': 0}), ('size-10', {'fsize': 10}), ('size-60', {'fsize': 60}), ('size-4096', {'fsize': 4096})):
        case = plain_case(world, f'record-single-{name}')
        sides = []
        for side in ('legacy', 'native'):
            folder = base / name / side
            folder.mkdir(parents=True)
            command, _ = launcher.spec(side, launcher.argv(side), {**case['env'], ENV['log']: str(folder / 'log')}, launch, log=False)
            result = run(command, cwd=world.start, env={'LANG': 'C.UTF-8'}, data=case['stdin'])
            path = folder / 'log'
            mode = os.lstat(path).st_mode
            os.chmod(path, 0o600)
            raw = path.read_bytes()
            # 時刻は起動ごとに違うので、時刻の欄を除いて比べる(途中で切れた行は、長さで比べる)。
            sides.append({'exit': result.returncode, 'stdout': result.stdout.hex(), 'stderr': result.stderr.hex(), 'mode': mode, 'length': len(raw), 'rest': raw[36:].hex()})
        count += 1
        tally.verdicts['E']['single'] += 1
        if sides[0] != sides[1]:
            tally.add(CATEGORIES[-1], case, *sides)
    return count


# ---------------------------------------------------------------- 流す

def check_expected(name, value):
    """固定した件数と照らす。"""
    wanted = EXPECTED.get(name)
    if wanted != value:
        raise Mismatch(f'{name} の件数が固定した値と違う: {value}(固定 {wanted})')


def run_self_checks():
    module = load_module(HERE / 'test_loop_permission_native.py', 'loop_permission_comparator_tests')
    module.subject = sys.modules[__name__]
    result = unittest.TextTestRunner(stream=sys.stderr, verbosity=1).run(unittest.defaultTestLoader.loadTestsFromModule(module))
    if not result.wasSuccessful() or result.testsRun != SELF_CHECKS:
        raise Mismatch(f'比較器自身の検査が通らない(失敗 {len(result.failures)}・エラー {len(result.errors)}・件数 {result.testsRun}。決まりは {SELF_CHECKS} 件)')
    if result.skipped:
        raise Mismatch('比較器自身の検査に skip がある')
    return result.testsRun


def counts_text(counter):
    return '・'.join(f'{name} {counter[name]}' for name in sorted(counter))


class Scene:
    """使い捨ての場面。終わったら、自分が作ったフォルダだけを消す。"""

    def __enter__(self):
        self.folder = tempfile.mkdtemp(prefix='r4p-')
        self.world = scene.World(Path(self.folder) / 'w')
        return self.world

    def __exit__(self, *_):
        for path in self.world.base.glob('records/*/*/d'):
            os.chmod(path, 0o700)
        self.world.close()
        os.rmdir(self.folder)


def main(argv=None):
    global FIXTURE, DEADLINE, IS_MAC
    parser = argparse.ArgumentParser(description='R4P-1 の比較器')
    parser.add_argument('--fixture')
    parser.add_argument('--legacy', type=Path, default=LEGACY, help='旧版の置き場(SHA-256 が固定した値と同じ物だけを使う)')
    parser.add_argument('--seed', type=int)
    parser.add_argument('--count', type=int, help='組 C の件数(--seed か --groups のときだけ)')
    parser.add_argument('--groups', help='一部の組だけを流す(例: B,E)。合格に数えない')
    parser.add_argument('--measure', action='store_true')
    parser.add_argument('--as-darwin', action='store_true', help='Mac の場面と件数を Linux で流す(模擬。合格に数えず、終了 3)')
    args = parser.parse_args(argv)
    partial = args.groups is not None
    if (args.count is not None and args.seed is None and not partial) or (args.count or 1) < 1 or (args.seed is not None and partial):
        parser.error('--count は 1 以上で、--seed か --groups と一緒に使う。--seed と --groups は一緒に使わない')
    groups = set(args.groups.split(',')) if partial else {'C'} if args.seed is not None else set('ABCDE')
    if groups - set('ABCDE'):
        parser.error('--groups は A・B・C・D・E の組の名前を , で区切る')
    python_requirements()
    use_legacy(args.legacy)
    simulated = args.as_darwin and not IS_MAC
    IS_MAC = IS_MAC or args.as_darwin
    system = 'Mac' if IS_MAC else 'Linux'
    started = time.monotonic()
    if args.measure:
        with Scene() as world:
            measure(Launcher(world))
        return 0
    if not args.fixture:
        parser.error('--fixture が要る')
    FIXTURE = fixture_path(args.fixture)
    fixed = args.seed is None and not partial
    DEADLINE = started + INNER_TIMEOUT if fixed else None
    seed = SEED if args.seed is None else args.seed
    count = args.count or COUNTS_C[system]
    steps = stages.Stages('R4P', Mismatch)
    checks = 0 if partial else steps.run('自己検査', run_self_checks, 0)
    laps = [('自己検査', time.monotonic() - started)]
    tally, details = Tally(), {}
    with Scene() as world:
        batches = Batches(world)

        def lap(name):
            laps.append((name, time.monotonic() - started - sum(seconds for _, seconds in laps)))
        if 'A' in groups:
            details['A'] = group_a(tally, batches, world)
            lap('A')
        if groups & set('BD'):
            cases, old, _, details['B'] = group_b(tally, batches, world)
            lap('B')
        if 'C' in groups:
            details['C'] = group_c(tally, batches, world, seed, count, shuffle=not partial)
            lap('C')
        if 'D' in groups:
            details['D'] = group_d(tally, batches, world, cases, old)
            lap('D')
        if 'E' in groups:
            details['E'] = group_e(tally, world)
            lap('E')
        if fixed and not tally.total:
            reached = check_raises(tally.lines, LEGACY.read_text(encoding='utf-8'))
    tally.report()
    if partial:
        compared = sum(sum(counter.values()) for counter in tally.verdicts.values())
        print(f'R4P: 部分実行(合格に数えない): 組 {args.groups}・{compared} 件・不一致 {tally.total} 件')
        return 1 if tally.total else 0
    for name in sorted(tally.verdicts):
        print(f'R4P: 組 {name}: {sum(tally.verdicts[name].values())} 件({counts_text(tally.verdicts[name])})' + (f' 内訳 {details[name]}' if isinstance(details.get(name), dict) else ''))
    if 'C' in groups:
        seen = tally.verdicts['C']
        print(f'R4P: 組 C の種 {seed}・allow の割合 {seen["allow"] / count:.1%}')
    print(f'R4P: 件の順を入れ替えた件 B {details.get("B", 0)}・C {details.get("C", 0)}')
    if 'D' in groups:
        print(f'R4P: 閉じた標準の fd {details["D"]["閉じた標準の fd"]} 件(`/dev/null` を渡した旧版と比べた)')
    print(f'R4P: {tally.summary()}')
    if tally.total:
        steps.failed.append(f'不一致 {tally.total} 件')
    steps.finish()
    if fixed:
        for name in 'ABCDE':
            check_expected(f'{name}({system})', {**tally.verdicts[name], **(details[name] if isinstance(details[name], dict) else {})})
        print(f'R4P: 旧版の拒否の行 {reached} か所を通した(届かない {len(UNREACHABLE)} か所は理由つき)・比較器自身の検査 {checks} 件')
    print(f'R4P: 時間 {time.monotonic() - started:.1f} 秒(' + '・'.join(f'{name} {seconds:.1f}' for name, seconds in laps) + ')')
    if simulated and fixed:
        print('R4P: Mac の模擬の合格(合格に数えない)')
        return 3
    print('R4P: 合格' if fixed else 'R4P(別の種): 不一致 0')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (Mismatch, RuntimeError) as error:
        print(f'R4P: 不合格: {error}')
        sys.exit(1)
