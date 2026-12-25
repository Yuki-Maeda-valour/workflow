#!/usr/bin/env python3
"""R4H-3(#549)専用の比較器。旧版 host-check.py を変えず、移した関数を、同じ入力・同じ呼び出しの深さで直接比べる。

  <本家 CPython 3.10.11> -B native/ci/check_r4h3.py --fixture <r4h_contract の絶対パス> [--seed <数>] [--scale <倍率>]

- 旧版の側は `r4h_fixtures/r4h3_driver.py`(この比較器を動かす Python で動かす)、Rust の側は `r4h_contract` の部品の検査
  (`R4H_CONTRACT_PARTS=3`)。返す値と、例外の型と文を、加工せずに比べる。
- 今ある組は、控えの読みと reader の接続・マニフェストの検査・方針と init の縮約の関数の分。
  - 組 A: 旧テスト(`scripts/test_host_check.py`)の 3 つのクラスが、移した関数を直接呼ぶときの入力
    (`r4h_fixtures/r4h3_cases.json`。ここでは読むだけ。旧テストを変えたら、手元で `--record` を付けて作り直す)。
    同じファイルに、3 つのクラスの全部のテストの名前を「関数の比較」「コマンドの場面」「対象外」(理由つき)に割り当てた
    一覧がある。残りの関数とコマンドの比較を作った後で割り当てる名前は「未割り当て(Phase 2)」に置き、件数を出す。
    どこにも無い名前・2 か所にある名前・旧テストに無い名前は、失敗にする。
  - 組 B: 手で選んだ境目。旧版のこの範囲の `raise` を、行の番号ごとに 1 回以上通す(通せない行は `UNREACHABLE`)。
  - 組 C: 種から作る入力。関数ごとに、成功と失敗の種類の件数の下限(`FLOORS`)を確かめる。`--scale` で増やせる。
  - 組 D: 入れ子の深さの境目。旧版で最後に通る段を測り、1 段手前から 8 段先までと、結果が変わらなくなるまでを比べる。
  - 組 E: `load_state` と `verified_*` を、旧版の `bootstrap` が作った控えで直接比べる。環境を変える場面は、旧版の結果
    (値を返すか、どの理由か)も固定の表と照らす(場面の作り方が壊れて、何も変わらなくなったことを見つけるため)。
  - 組 F: 失敗の理由の 3 つの対応表の全部の行と、表に無い文。旧版には、その文の例外を出すコピーをハッシュ値をそろえて渡し、
    Rust は対応表の関数を呼ぶ。reader の戻りの形の確かめ(`checked_components`)も、値を返すコピーで同じように比べる。
- 比較の前提の外は、コピーの中身が移植元の `environment-guard.py` と違い、かつ `guard_sha256` と渡すハッシュ値が、書き換えた後の
  値にそろっている入力だけ。実際のハッシュ値で判定し、件数と理由を `EXCLUDED_CASES` と照らす。通常の件数に数えない。
  この入力では、Rust の結果が、コピーを変えない控えの結果と(返す値の全部で)一致し、コピーの中の目印の処理が、旧版でだけ
  動くことを確かめる。
- 組ごとの件数を固定する。0 件・不足・子の失敗・時間切れは合格にしない。最後の行が `R4H-3(部品): 合格` で終了 0 なら合格。
"""
import argparse
import ast
import collections
import concurrent.futures
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import random
import shutil
import signal
import sys
import tempfile
import time
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from support_native import run_command  # noqa: E402

SCRIPTS = ROOT / 'plugins/dev-workflow/skills/ship-task/scripts'
LEGACY = SCRIPTS / 'host-check.py'
GUARD = SCRIPTS / 'environment-guard.py'
LEGACY_SHA256 = {
    LEGACY: '7e89c17323e6c40401c02545cf75a1bda6d98a7cf4861194de26ef048c3f909f',
    GUARD: '5770210377a1c5ef79effbcbf8f5f0678946f14ad9f75143fd1c219daf64d796',
}
CASES_JSON = HERE / 'r4h_fixtures/r4h3_cases.json'
OLD_TESTS = ROOT / 'scripts/test_host_check.py'
DRIVER = HERE / 'r4h_fixtures/r4h3_driver.py'
S2E_COMMANDS = HERE / 's2e_commands.py'
WORKERS = min(4, os.cpu_count() or 1)
SEED = 549
BLOCK = 500          # 組 C の 1 つの塊の件数(関数 1 つにつき)
BLOCKS = 3           # `--scale 1` のときの、関数 1 つの塊の数
INNER_TIMEOUT = 20 * 60
CHILD_TIMEOUT = 10 * 60
# 値に混ぜる印。失敗の文に出たら、旧版と同じでも失敗にする。
MARK = 'SECRET_R4H3'
KIB = 1024
MIB = 1024 * KIB
MAX_TEXT = 4 * MIB
MAX_STATE = 64 * MIB


class Mismatch(AssertionError):
    pass


def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


driver = load_module(DRIVER, 'r4h3_driver')
points, text, value_out = driver.points, driver.text, driver.value_out


# ---------------------------------------------------------------- 前提

def python_requirements():
    if os.geteuid() == 0:
        raise ValueError('R4H-3 比較は root 以外で実行してください')
    if sys.implementation.name != 'cpython' or sys.version_info[:3] != (3, 10, 11):
        raise ValueError('R4H-3 比較は本家の CPython 3.10.11 で実行してください')


def legacy_requirements():
    for path, expected in LEGACY_SHA256.items():
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f'旧版 {path.name} の SHA-256 が違う')


def fixture_path(value):
    path = Path(value)
    if not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError('検査入口は、実行できる通常ファイルの絶対パスで指定してください')
    return path


# ---------------------------------------------------------------- 2 つの側を流す

def base_env(home):
    """2 つの側に渡す環境。利用者の設定を読まない。"""
    return {'PATH': os.environ.get('PATH', os.defpath), 'HOME': str(home), 'XDG_CONFIG_HOME': str(home) + '/.config',
            'GIT_CONFIG_NOSYSTEM': '1', 'LC_ALL': 'C.UTF-8' if sys.platform.startswith('linux') else 'en_US.UTF-8'}


def show(value, limit=400):
    line = json.dumps(value, ensure_ascii=True)
    return line if len(line) <= limit else line[:limit] + f'…({len(line)} 文字)'


def classify(row, reply):
    """結果の種類。旧版が投げた `raise` は行の番号、そのほかは型の名前。"""
    if 'error' in reply:
        kind = reply['error'][0]
        return f'{kind}@{reply["lines"][0]}' if kind in ('Stop', 'Unclear') and reply['lines'] else kind
    if row['op'] in ('manifest_paths_ok', 'workflow_hook_exemptions', 'held_reference', 'manifest_reference', 'policy_digest'):
        return 'ok' if reply['ok'] else 'ok(空)'
    return 'ok'


class Checker:
    """行を 2 つの側に流し、違いを失敗にし、件数を数える。"""

    def __init__(self, fixture, work, legacy=LEGACY):
        self.fixture, self.work, self.legacy = fixture, work, legacy
        self.deadline = time.monotonic() + INNER_TIMEOUT
        self.home = work / 'home'
        self.home.mkdir()
        self.counts = collections.Counter()
        self.kinds = collections.defaultdict(collections.Counter)
        self.lines = set()
        self.excluded = collections.Counter()

    def child(self, argv, env, raw=None):
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise Mismatch('比較の全体の時間の上限に当たった')
        run = run_command(argv, cwd=str(self.work), env=env, input=raw, timeout=min(left, CHILD_TIMEOUT))
        if run.timed_out or run.returncode != 0 or run.stderr:
            raise Mismatch(f'子が失敗した: 終了 {run.returncode}・時間切れ {run.timed_out}・{run.stderr[-2000:]!r}')
        return run.stdout

    def side(self, argv, env, rows):
        raw = b''.join(json.dumps(row, separators=(',', ':')).encode() + b'\n' for row in rows)
        replies = [json.loads(line) for line in self.child(argv, env, raw).splitlines()]
        if [reply['id'] for reply in replies] != [row['id'] for row in rows]:
            raise Mismatch('結果の行の数か順が、入力と違う')
        return replies

    def old_argv(self, *extra):
        return [sys.executable, '-I', '-B', str(DRIVER), str(self.legacy), *extra]

    def old_side(self, rows, env=None):
        ready = [{'id': row['id'], **row.get('legacy', {'op': row['op'], 'args': row['args']})} for row in rows]
        return self.side(self.old_argv(), env or base_env(self.home), ready)

    def new_side(self, rows, env=None):
        ready = [driver.expand({'id': row['id'], 'op': row['op'], 'args': row['args']}) for row in rows]
        return self.side([str(self.fixture)], {**(env or base_env(self.home)), 'R4H_CONTRACT_PARTS': '3'}, ready)

    def spread(self, rows, env=None, *, sides, workers=WORKERS):
        """`rows` を `workers` 個のプロセスに 1 行おきに配り(重い行の偏りを減らすため)、側ごとの結果を元の順で返す。"""
        rows = [dict(row, id=index) for index, row in enumerate(rows)]
        chunks = [rows[start::workers] for start in range(min(workers, len(rows)))]
        with concurrent.futures.ThreadPoolExecutor(max(1, len(chunks) * len(sides))) as pool:
            jobs = [[pool.submit(side, chunk, env) for chunk in chunks] for side in sides]
            found = []
            for parts in jobs:
                replies = [None] * len(rows)
                for start, job in enumerate(parts):
                    replies[start::workers] = job.result()
                found.append(replies)
        return rows, *found

    def old_replies(self, rows, env=None):
        return self.spread(rows, env, sides=(self.old_side,))[1]

    def pairs(self, rows, env=None, workers=WORKERS):
        """`rows`(`op`・`args`、あれば `legacy`)を両方の側に流し、(行, 旧版の結果, Rust の結果) を返す。"""
        return list(zip(*self.spread(rows, env, sides=(self.old_side, self.new_side), workers=workers)))

    def outside(self, row):
        """比較の前提の外か。書き換えたコピーのハッシュ値が、控えと渡す値の両方にそろっているかで決める。"""
        if row['op'] not in STATE_OPS[1:]:
            return False
        state, expected = (driver.value_in(row['args'][name]) for name in ('state', 'expected'))
        try:
            files = Path(state), Path(state).parent / 'environment-guard.py'
            if not all(path.is_file() for path in files):  # FIFO を開いて止まらないように、先に種類を見る
                return False
            raw = files[0].read_bytes()
            if hex_of(raw) != expected:
                return False
            copy = hex_of(files[1].read_bytes())
            return copy != LEGACY_SHA256[GUARD] and copy == json.loads(raw)['guard_sha256']
        except (OSError, ValueError, TypeError, KeyError):
            return False

    def judge(self, group, row, old, new):
        """1 件の旧版と Rust を照らして数える。"""
        self.lines.update(old.get('lines', ()))
        outcome = {name: old[name] for name in ('ok', 'error') if name in old}
        if group == 'E' and self.outside(row):
            raise Mismatch(f'比較の前提の外の入力を、ふつうの比較に混ぜた: {show(row)}')
        if outcome != {name: item for name, item in new.items() if name != 'id'}:
            raise Mismatch(f'組 {group} の {row["op"]} が違う\n入力 {show(row, 3000)}\n旧版 {show(old)}\nRust {show(new)}')
        if 'error' in new and MARK in text(new['error'][1]):
            raise Mismatch(f'組 {group} の {row["op"]} の失敗の文に、値の印が出た: {show(row)}')
        self.counts[group] += 1
        self.kinds[group, row['op']][classify(row, old)] += 1

    def compare(self, group, rows, env=None):
        found = self.pairs(rows, env)
        for item in found:
            self.judge(group, *item)
        return found


def case(op, **args):
    return {'op': op, 'args': args}


# ---------------------------------------------------------------- 入力の部品

def part(relative, raw, *, root='/r', kind='plugin', **values):
    """部品の 1 つ。`raw` は文字列かバイト列。"""
    key = values.pop('key', None) or f'component:{kind}:{root}/{relative}'
    held = values.pop('held', None)
    item = {'key': points(key), 'kind': points(kind), 'root': points(root), 'relative': points(relative),
            'path': points(f'{root}/{relative}'), 'raw': (raw if isinstance(raw, bytes) else raw.encode('utf-8', 'surrogatepass')).hex()}
    item.update({name: value_out(value) for name, value in values.items()})
    if held is not None:
        item['held_directories'] = list(map(points, held))
    return item


PLUGIN_JSON = '.claude-plugin/plugin.json'
EMPTY_JSON = ('null', '{}', '[]', '""')
RESERVED = ('checkup', 'design', 'doctor', 'plugin-authoring')
HEX_A, HEX_B = 'a' * 64, 'b' * 64


def definition(primary, kind='personal-skill', alias=None, public=True, model=True, plugin=None, loader='skill', sha=HEX_A):
    optional = lambda value: None if value is None else points(value)
    return {'primary': points(primary), 'alias': optional(alias), 'kind': points(kind), 'loader': points(loader),
            'path': points('/r/' + 'x'), 'public': public, 'model': model, 'plugin': optional(plugin), 'content_sha256': points(sha)}


def namespace(definitions=(), routes=(), lookup=(), invocation=(), model=(), public=()):
    names = lambda values: list(map(points, values))
    return {'definitions': list(definitions), 'routes': [[points(name), points(target), user, by_model] for name, target, user, by_model in routes],
            'lookup_names': names(lookup), 'invocation_names': names(invocation), 'model_invocation_names': names(model), 'public_names': names(public)}


# ---------------------------------------------------------------- 組 A

OLD_CLASSES = ('ComponentPolicyTests', 'GrantsTests', 'DirectAllowTests')
ASSIGNED, UNASSIGNED = ('関数の比較', 'コマンドの場面', '対象外'), '未割り当て(Phase 2)'


def recorded_component(item):
    """旧テストの部品。比べる関数が読まない `key`・`path` は、無ければ空にする。"""
    out = {name: points(item.get(name, '')) for name in driver.COMPONENT_TEXTS}
    out['raw'] = item['raw'].hex()
    out.update({name: value_out(item[name]) for name in driver.COMPONENT_VALUES if name in item})
    return out


def recorded_space(space):
    """名前空間。定義の `path` は、比べる関数の結果に出ないので、一時フォルダのパスを残さないように名前だけにする。"""
    definitions = [definition(item['primary'], item['kind'], item['alias'], item['public'], item['model'], item['plugin'], item['loader'], item['content_sha256']) for item in space['definitions']]
    for found, item in zip(definitions, space['definitions']):
        found['path'] = points('/' + os.path.basename(item['path']))
    routes = [(name, route['target'], route['user'], route['model']) for name, route in space['invocation_routes'].items()]
    return namespace(definitions, routes, space['lookup_names'], space['invocation_names'], space['model_invocation_names'], space['public_names'])


def recorded_off(policy):
    names = sorted(policy['skillOverrides'])
    if policy != driver.fixed_in(list(map(points, names))) or not set(names) <= set(RESERVED):
        raise ValueError('旧テストの固定の方針が、`fixed_host_policy` の作れる形でない')
    return list(map(points, names))


# 旧テストが直接呼ぶ、移した関数 → 記録する引数。
RECORDED = {
    'workflow_hook_exemptions': lambda expanded: {'components': list(map(recorded_component, expanded)), 'depth': 4},
    'marketplace_security': lambda component: {'raw': component['raw'].hex(), 'entry': value_out(component['entry']), 'depth': 5},
    'strict_plugin_mcp': lambda components: {'components': list(map(recorded_component, components)), 'depth': 4},
    'fixed_host_policy': lambda space: {'namespace': recorded_space(space)},
    'policy_digest': lambda component, space, policy, allow=None: {
        'component': value_out(component), 'namespace': recorded_space(space), 'off': recorded_off(policy), 'direct_allow': value_out(allow), 'depth': 4},
    'assert_fixed_policy': lambda settings, policy: {'settings': value_out(settings), 'off': recorded_off(policy)},
    'apply_user_skill_off': lambda space, settings: {'namespace': recorded_space(space), 'settings': value_out(settings)},
    # 2 つのハッシュ値は、一時フォルダのパスで毎回変わり、そのまま出力に写るだけなので、固定の値にする。
    'component_policy_output': lambda policy: {
        'component': value_out(HEX_A), 'policy': points(HEX_B), 'namespace': recorded_space(policy['namespace']), 'off': recorded_off(policy['fixed'])},
    'sanitize_init': lambda raw, public: {'raw': raw.hex(), 'public': list(map(points, public)), 'depth': 3},
    'sanitize_supervisor': lambda raw, public: {'raw': raw.hex(), 'public': list(map(points, public)), 'depth': 2},
}
# 直接呼ばれるが、記録しない関数: 名前 → 理由。
NOT_RECORDED = {'verified_host_settings': '引数が一時フォルダの控えのパスなので、記録しても動かせない。組 E が、控えを作って比べる'}


def old_test_calls(source):
    """3 つのクラスのテストの名前 → 直接呼ぶ `HC` の関数の名前の集合。"""
    found = {}
    for cls in ast.parse(source).body:
        for test in cls.body if isinstance(cls, ast.ClassDef) and cls.name in OLD_CLASSES else ():
            if isinstance(test, ast.FunctionDef) and test.name.startswith('test'):
                found[f'{cls.name}.{test.name}'] = {node.func.attr for node in ast.walk(test) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                                                    and isinstance(node.func.value, ast.Name) and node.func.value.id == 'HC'}
    return found


def check_old_tests(book, calls):
    """旧テストの名前の一覧と、記録した名前の確かめ。一覧ごとの件数を返す。"""
    if set(book['tests']) != {*ASSIGNED, UNASSIGNED}:
        raise Mismatch(f'旧テストの一覧の見出しが違う: {sorted(book["tests"])}')
    names = [name for group in book['tests'].values() for name in group]
    doubled = sorted(name for name, count in collections.Counter(names).items() if count > 1)
    if doubled or set(names) != set(calls):
        raise Mismatch(f'旧テストの割り当てが違う: 一覧に無い名前 {sorted(set(calls) - set(names))}・旧テストに無い名前 {sorted(set(names) - set(calls))}・重なった名前 {doubled}')
    for name in book['tests']['関数の比較']:
        if not calls[name] or not calls[name] <= set(RECORDED):
            raise Mismatch(f'「関数の比較」のテストが、比べていない関数を呼ぶ: {name}: {sorted(calls[name] - set(RECORDED))}')
    empty = [name for group in ('コマンドの場面', '対象外') for name, note in dict(book['tests'][group]).items() if not note]
    if empty:
        raise Mismatch(f'場面の名前か理由が空の割り当て: {empty}')
    wanted = {(name, op) for name, ops in calls.items() for op in ops & set(RECORDED)}
    recorded = {(row['test'], row['op']) for row in book['cases']}
    if wanted != recorded:
        raise Mismatch(f'旧テストの記録が古い(`--record` で作り直す): 足りない {sorted(wanted - recorded)}・余る {sorted(recorded - wanted)}')
    return {group: len(items) for group, items in book['tests'].items()}


def record_cases():
    """旧テストを流し、テストのファイルから直接呼んだ、移した関数の引数を記録する。割り当ての一覧は変えない。"""
    module, cases, current = load_module(OLD_TESTS, 'r4h3_old_tests'), [], []

    def recording(op, original):
        def called(*args, **kwargs):
            if sys._getframe(1).f_code.co_filename == str(OLD_TESTS):
                row = case(op, **RECORDED[op](*args, **kwargs))
                if row not in current:
                    current.append(row)
            return original(*args, **kwargs)
        return called
    for op in RECORDED:
        setattr(module.HC, op, recording(op, getattr(module.HC, op)))
    for name, ops in old_test_calls(OLD_TESTS.read_text(encoding='utf-8')).items():
        if not ops & set(RECORDED):
            continue
        current.clear()
        cls, method = name.split('.')
        result = unittest.TestResult()
        getattr(module, cls)(method).run(result)
        if not result.wasSuccessful() or result.skipped or not current:
            raise Mismatch(f'旧テスト {name} を記録できない: {result.errors}{result.failures}{result.skipped}')
        cases += [{'test': name, **row} for row in current]
    book = json.loads(CASES_JSON.read_text(encoding='utf-8'))
    lines = ',\n'.join('  ' + json.dumps(row, separators=(',', ':')) for row in cases)
    head = json.dumps({name: item for name, item in book.items() if name != 'cases'}, ensure_ascii=False, indent=1)
    CASES_JSON.write_text(f'{head[:-2]},\n "cases": [\n{lines}\n ]\n}}\n', encoding='utf-8')
    return len(cases)


def group_a(checker):
    book = json.loads(CASES_JSON.read_text(encoding='utf-8'))
    counts = check_old_tests(book, old_test_calls(OLD_TESTS.read_text(encoding='utf-8')))
    print('旧テストの割り当て: ' + '・'.join(f'{name} {count}' for name, count in counts.items()))
    checker.compare('A', [{'op': row['op'], 'args': row['args']} for row in book['cases']])


# ---------------------------------------------------------------- 組 B

# 場面を足しても通せない `raise`(行の番号 → 理由)。
UNREACHABLE = {}
# 組 B・E・F で通す旧版の関数。ほかの関数の `raise` は、その関数を移す単位の比較が受け持つ。
COVERED_FUNCTIONS = (
    'load_state', 'verified_host_settings', 'strict_json', 'verified_components', 'verified_component_digest', 'held_reference',
    'assert_fixed_policy', 'apply_user_skill_off', 'manifest_reference', 'manifest_security', 'strict_plugin_mcp', 'sanitize_init',
    'sanitize_supervisor', 'read_bounded_stdin', 'marketplace_security', 'digest_value')


def raise_sites(source):
    tree = ast.parse(source)
    functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    return {node.lineno for name in COVERED_FUNCTIONS for node in ast.walk(functions[name]) if isinstance(node, ast.Raise) and node.exc is not None}


def check_raises(lines, sites):
    missing, extra = sites - lines - set(UNREACHABLE), set(UNREACHABLE) & lines
    if missing or extra or set(UNREACHABLE) - sites:
        raise Mismatch(f'旧版の raise の網羅が違う: 通らない行 {sorted(missing)}・通らないはずの行 {sorted(extra)}')


JSON_TEXTS = (
    '', ' ', '{}', '[]', 'null', 'true', '0', '-0', '1.0', '1e400', '-1e400', '1E-400', '0.1', '1e16', '123456789012345678901234567890', '01', '1.', '.5', '+1', '-',
    'NaN', 'Infinity', '-Infinity', 'nan', 'tru', '"a', '"\\', '"\\u12', '"\\ud800"', '"\\udc00\\ud800"', '"\\ud83d\\ude00"', '"\\uD83D\\u0041"',
    '"\\x"', '"\x01"', '"\x7f\x80"', '"\t"', '{"a":1,"a":2}', '{"a":{"b":1,"b":2}}', '[{"b":1,"b":1}] x', '{"a":1,"\\u0061":2}', '{"a" 1}', '{"a":}', '{"a":1,}', '{,}', '{a:1}',
    '{"a":1', '[1,]', '[1 2]', '[1', '[,', '[] []', '\ufeff{}', '\x0b1', '\xa01', '\u30001', ' \t\r\n1 \n', '1' * 4300, '1' * 4301, '-' + '1' * 4301, '1' * 4301 + '.0', '[' + '1' * 4301,
    '{"k":' + '1' * 4301 + '}', '"\ud800"', '"\u2028"', '{"":0,"":1}', '{"é":0,"é":1}', '{"é":0,"e\u0301":1}', '1_0', '0x1', 'null x', '{"__proto__":1}', '/**/1', "{'a':1}",
)
JSON_BYTES = (b'\xff', b'"\xff"', b'\xef\xbb\xbf{}', b'\xff\xfe{\x00}\x00', b'\xfe\xff\x00{\x00}', b'{\x00}\x00', b'\x00{\x00}', b'1\x00\x00\x00', b'\x00\x00\x001',
              b'\xff\xfe\x00\x001\x00\x00\x00', b'\x00\x00\xfe\xff\x00\x00\x001', b'\x00', b'\x00\x00', b'\x00\x00\x00\x00', b'1\x00', b'\x001', b'{\x00}', b'"\xed\xa0\x80"', b'"\xf4\x90\x80\x80"',
              b'"\xc0\x80"', b'"\xe3\x81"', b'"\\ud800\xed\xb0\x80"', b'[\x00\x00\x00]', b'"\x00\xd8"\x00')
LABELS = ('plugin.json', 'component manifest', 'component hooks', 'plugin MCP', 'marketplace.json', 'init', 'supervisor')
PATHS = ('', '.', './', './/', './.', '..', '../x', 'x/..', 'x/../y', './x', '././x', './/x', '/x', '//x', './/../x', 'x', 'x/', 'x//', 'x/y', 'x/y/', '..x', 'x..', 'a\\b', '\\', 'a\x00b', '...', './...',
         'x/./y', '~/x', '$X', 'é', '\ud800', 'x ', ' x', './hooks/hooks.json', 'hooks/hooks.json')
NOT_TEXTS = (None, True, False, 0, 1, 1.5, b'x', {}, {'a': 'x'}, [], [''], ['x'], ['x', ''], ['x', '/y'], ['x', 1], ['x', None], [['x']], ['x', './y'], ['..', 1], [1, '..'], [True])


def json_rows():
    for raw in [item.encode('utf-8', 'surrogatepass') for item in JSON_TEXTS] + list(JSON_BYTES):
        for label in LABELS:
            yield case('strict_json', raw=raw.hex(), label=points(label), depth=4)


def name_rows():
    for name in ('', 'a', 'Hooks', 'ho-oks', 'HO__OKS-', '-_', 'mcpServers', 'MCP_SERVERS', 'İ', 'ı', 'ſ', 'K', 'ΑΣ', 'Σ', 'ΑΣΑ', 'Α-Σ_', 'ß', 'ẞ', 'Ⅷ', '\ud800', '\U00010400', 'ǅ', 'a\nb', '－＿'):
        for depth in (3, 7, 100):
            yield case('normalized_yaml_key', value=points(name), depth=depth)
    for value in (*PATHS, *NOT_TEXTS):
        yield case('manifest_paths_ok', value=value_out(value), depth=5)
    yield case('constants')
    yield case('scan_lower')


def reference_rows():
    parts = [part('x', '1', held=['', 'd', 'd/e', 'x']), part('x/y', '2'), part('d/f', '3', root='/s', held=['q']), part('hooks/hooks.json', '{}'), part('x', '4'), part('.', '5', root='/r'),
             part('sub/' + PLUGIN_JSON, '{}'), part('sub/x', '6'), part(PLUGIN_JSON, '{}')]
    for source in (*PATHS, 'd', 'd/', './d/e', 'q', 'hooks', 'd/f', 'sub', *NOT_TEXTS):
        for root in ('/r', '/s', '/t'):
            for directory in (False, True):
                yield case('held_reference', components=parts, root=points(root), source=value_out(source), directory=directory, depth=5)
        for item in (6, 8, 0):
            yield case('manifest_reference', components=parts, item=item, reference=value_out(source), depth=5)


def manifest_rows():
    files = [part('hooks/a.json', '{"hooks": {}}'), part('hooks/b.json', '{"hooks": {"x": 1}}'), part('hooks/c.json', '{'), part('hooks/two.json', '{}'), part('hooks/two.json', '{}'),
             *[part(f'hooks/e{index}.json', raw) for index, raw in enumerate((*EMPTY_JSON, '0', 'false', '0.0', '{"hooks": []}', '{"hooks": null}', '{"hooks": {}, "x": 1}', '{"Hooks": {}}', '{"a":1,"a":2}'))],
             part('sub/hooks/a.json', '[]')]
    values = ['null', '{}', '[]', '""', '0', '0.0', 'false', 'true', '1', '{"x": 1}', '[1]', '["./hooks/a.json", 1]', '[[]]', '[null]', '[""]', '"/x"', '"../x"', '"./no.json"', '["./no.json"]',
              *[f'"./hooks/{name}.json"' for name in ('a', 'b', 'c', 'two', *[f'e{index}' for index in range(12)])], '["hooks/a.json", "./hooks/b.json"]', '["hooks/a.json", "hooks/a.json"]', '["hooks/a.json/"]']
    for relative in (PLUGIN_JSON, 'sub/' + PLUGIN_JSON):
        for value in values:
            for form in ('{"hooks": %s}', '{"Ho_oks": %s, "modules": 1}', '{"x": [{"-hooks": %s}]}', '{"modules": %s}', '{"Mod-ules": %s, "hooks": 3}', '{"mcpServers": %s}', '%s', '[%s, {"hooks": 1}]'):
                yield case('manifest_security', components=[part(relative, form % value), *files], item=0, depth=4)
    for raw in (b'', b'\xff', b'{"a":1,"a":1}', b'{"hooks":[],"hooks":[]}', '{"ＨＯＯＫＳ": 1}'.encode(), '{"hookſ": 1}'.encode(), '{"mcpServerſ": 1, "modules": {"hooks": 0}}'.encode()):
        yield case('manifest_security', components=[part(PLUGIN_JSON, raw)], item=0, depth=4)


def mcp_rows():
    files = [part('m.json', '{}'), part('n.json', '{"mcpServers": {"s": {"command": "x"}}}'), part('loop.json', '"./loop.json"'), part('p.json', '["./m.json"]'), part('q.json', '["./p.json", "./m.json"]'),
             part('bad.json', '{'), part('num.json', '7'), part('two.json', '{}'), part('two.json', '{}'), part('dup.json', '{"a":{},"a":{}}')]
    values = ['null', '{}', '[]', '""', '0', '0.0', 'false', 'true', '1', '1.5', '"m.json"', '"/m.json"', '"./../m.json"', '"./"', '"./."', '[1]', '["./m.json", null]', '["./m.json", "./m.json"]',
              *[f'"./{name}.json"' for name in ('m', 'n', 'loop', 'p', 'q', 'bad', 'num', 'two', 'dup', 'none')], '["./p.json", "./m.json"]', '{"s": 1}', '{"s": null}', '{"s": {}}', '{"s": []}',
              '{"s": {"source": "./m.json"}}', '{"s": {"source": null}}', '{"s": {"source": 1, "config": 2}}', '{"s": {"config": "./n.json", "source": "./m.json"}}', '{"s": {"config": "./m.json", "source": "./m.json"}}',
              '{"s": {"config": "x"}}', '{"mcpServers": null}', '{"mcpServers": {"mcpServers": {"s": 1}}}', '{"mcpServers": {}, "s": {}}', '{"mcpServers": 3, "s": {}}', '{"a": {}, "b": {"source": "./m.json"}, "c": 4}']
    for value in values:
        yield case('strict_plugin_mcp', components=[part(PLUGIN_JSON, '{"mcpServers": %s}' % value), *files], depth=4)
        yield case('strict_plugin_mcp', components=[*files, part('.mcp.json', value)], depth=4)
        yield case('strict_plugin_mcp', components=[part('sub/' + PLUGIN_JSON, '{}'), part('sub/.mcp.json', value), part('sub/m.json', '{}'), *files], depth=4)
        yield case('strict_plugin_mcp', components=[part(PLUGIN_JSON, '{}'), part('.mcp.json', value), part('.mcp.json', '"./m.json"'), *files], depth=4)
    for raw in ('null', '[]', '1', '"x"', 'true', '{', '{"mcpServers": 1, "mcpServers": 1}', '{"MCPSERVERS": 1}'):
        yield case('strict_plugin_mcp', components=[part(PLUGIN_JSON, raw), *files], depth=4)
        yield case('strict_plugin_mcp', components=[part('a/b/' + PLUGIN_JSON, raw), *files], depth=4)
        yield case('strict_plugin_mcp', components=[part('a/x.claude-plugin/plugin.json', raw), *files], depth=4)
        yield case('strict_plugin_mcp', components=[part('SKILL.md', raw, kind='personal-skill'), part(PLUGIN_JSON, '{}', kind='personal-skill', root='/p')], depth=4)
    yield case('strict_plugin_mcp', components=[], depth=4)


def market_rows():
    entry = lambda **values: {'plugin': 'p@m', 'entry': {'name': 'p', **values}}
    dumped = lambda *items: json.dumps({'plugins': list(items)}).encode()
    row = lambda raw, selected: case('marketplace_security', raw=(raw if isinstance(raw, bytes) else raw.encode()).hex(), entry=value_out(selected), depth=5)
    base = entry()
    for raw in ('', '{', 'null', '[]', '{}', '{"plugins": null}', '{"plugins": {}}', '{"plugins": []}', '{"plugins": [], "plugins": []}', '{"plugins": [1, null, {"name": "p"}, []]}', '{"plugins": [{"name": "p"}, {"name": "p"}]}'):
        for selected in ([base], [], None, 'x', {}, [base, base]):
            yield row(raw, selected)
    good = dumped(base['entry'])
    for selected in ([1], [None], [{}], [{'plugin': 'p@m'}], [{'plugin': 1, 'entry': {}}], [{'plugin': 'p@m', 'entry': []}], [dict(base, x=1)], [base, 1], [base, dict(base, plugin='q@m')], [dict(base, entry={})]):
        yield row(good, selected)
    for source in (*PATHS, *NOT_TEXTS[:6], *NOT_TEXTS[7:]):
        if source != '\ud800':
            yield row(dumped(entry(source=source)['entry']), [entry(source=source)])
    for name in ('strict', 'hooks', 'modules', 'Hooks', 'mcpServers'):
        for value in (None, True, False, 0, 0.0, 1, '', 'x', '/x', './x', [], [''], ['x'], ['x', '../y'], [1], {}, {'a': 1}):
            yield row(dumped(entry(**{name: value})['entry']), [entry(**{name: value})])
            yield row(dumped(entry(**{name: value}, strict=1, source='/x')['entry']) if name != 'strict' else good, [entry(**{name: value})])
    for raw, value in (('1.0', 1), ('1', 1.0), ('1e2', 100.0), ('-0', 0), ('-0.0', -0.0), ('-0.0', 0.0), ('"\\u00e9"', 'é'), ('"\\ud83d\\ude00"', '\U0001f600'), ('"\\ud800"', '\ud800'), ('1e400', float('inf')), ('NaN', float('nan')), ('true', 1),
                       ('{"b": 1, "a": 2}', {'a': 2, 'b': 1}), ('[1, 2]', [2, 1]), ('1e-7', 1e-07), ('12345678901234567890', 12345678901234567890), ('"\\u007f\\u0000/"', '\x7f\x00/')):
        yield row('{"plugins": [{"z": %s}]}' % raw, [{'plugin': 'p@m', 'entry': {'z': value}}])


def exemption_rows():
    hooks, same = bytes.fromhex(driver.HOOKS_HEX), '{"name": "dev-workflow"}'
    own = [part(PLUGIN_JSON, same, source='workflow'), part('hooks/hooks.json', hooks, source='workflow'), part('hooks/x.sh', 'x', source='workflow')]
    twin = lambda root='/s', manifest=same, script='x', name='hooks/hooks.json', body=hooks, **values: [
        part(PLUGIN_JSON, manifest, root=root, **values), part(name, body, root=root, **values), part('hooks/x.sh', script, root=root, **values)]
    sets = [[], own, own[:1], own[1:], own + twin(), own + twin(script='y'), own + twin(source='skill-folder-plugin'), own + twin(source=None), own + twin(source={'a': 1}), own + twin(source='workflow'), own + twin(kind='personal-skill'),
            own + twin(name='hooks/Hooks.json'), own + twin(body=hooks + b'\n'), own + twin()[1:], own + twin() + twin()[:1], own + twin() + [part('hooks/extra', '', root='/s')], own + twin() + [part('hooksx', '', root='/s')],
            [own[0], part('hooks/hooks.json', '{}', source='workflow'), *twin()], twin(), own + twin(root='/r/skills'), [dict(item, kind=points('personal-skill')) for item in own] + twin()]
    sets += [own + twin(manifest=raw) for raw in ('', '{', '[]', 'null', '"dev-workflow"', '{}', '{"name": 1}', '{"name": "Dev-workflow"}', '{"name": "dev-workflow", "name": "dev-workflow"}', '{"name": "x", "z": {"name": "dev-workflow"}}')]
    sets += [own + twin() + twin(root='/t') + twin(root='/u', script='z')]
    for components in sets:
        yield case('workflow_hook_exemptions', components=components, depth=4)


def policy_rows(module):
    reserved = sorted(module.NATIVE_RESERVED)
    kinds = ('personal-skill', 'enterprise-skill', 'personal-command', 'enterprise-agent', 'plugin', 'plugin-skill', 'personal', 'enterprise', 'enterprise-', 'x-personal-')
    spaces = [namespace()]
    for name in (*reserved, 'other', 'Checkup'):
        for kind in kinds:
            spaces.append(namespace([definition(name, kind)]))
        spaces.append(namespace([definition('zz', alias=name)], lookup=[name]))
        spaces.append(namespace([definition('zz', alias=name)]))
        spaces.append(namespace([definition('zz', 'plugin', alias=name)], lookup=[name]))
    spaces.append(namespace([definition('zz', alias='')], lookup=['']))
    spaces.append(namespace([definition(name) for name in reserved]))
    for item in spaces:
        yield case('fixed_host_policy', namespace=item)
    full = namespace([definition('é', alias='b', plugin='p@m', public=False), definition('\ud800', 'plugin', loader='command', model=False, sha=HEX_B), definition('B')],
                     [('é', 'é', True, False), ('b', 'é', False, True), ('\ud800', '\ud800', True, True), ('Z', 'Z', False, False)], ['b', 'a', 'a'], ['z', 'é'], ['\U0001f600'], ['\x7f"\\'])
    for space in (namespace(), full):
        for component in (HEX_A, HEX_A.upper(), HEX_A[:-1], HEX_A + 'a', HEX_A + '\n', '', 'g' * 64, None, 1, True, b'a' * 64, [], {}, 'é' * 64):
            yield case('policy_digest', component=value_out(component), namespace=space, off=[], direct_allow=None, depth=4)
        for allow in (None, [], {}, {'rules': ['Read', 'é', '\ud800'], 'n': 1, 'x': None}, [1.5, True, -0.0, 10 ** 30], {'b': {'z': 1, 'a': [{}]}, 'a': ''}):
            for off in ([], reserved, reserved[1:3]):
                yield case('policy_digest', component=value_out(HEX_A), namespace=space, off=list(map(points, off)), direct_allow=value_out(allow), depth=4)
        for off in ([], reserved):
            yield case('component_policy_output', component=value_out(HEX_A), policy=points(HEX_B), namespace=space, off=list(map(points, off)))
    off = list(map(points, ('checkup', 'design')))
    sources = [None, {}, [], 0, '', 'x', True, {'x': 1}]
    sources += [{key: value} for key in ('disableBundledSkills', 'syncClaudeAiSkills', 'syncClaudeAiPlugins', 'disablebundledskills') for value in (True, False, None, 0, 1, 1.0, 'true', [], {})]
    sources += [{'skillOverrides': value} for value in (None, [], 'x', 0, {}, {'checkup': 'off'}, {'checkup': 'on'}, {'design': 'off', 'checkup': None}, {'design': 'name-only', 'checkup': 'on'}, {'x': 'on'}, {'x': MARK}, {'design': ['off']},
                                                         {'x': 'off', 'y': 'on', 'b': 'off'}, {'b': 'off', 'é': 'on'}, {'x': None}, {'x': 1.0}, {'x': 'OFF'}, {'x': {}}, {'': 'off'})]
    sources += [{'syncClaudeAiSkills': True, 'disableBundledSkills': False}, {'syncClaudeAiPlugins': True, 'skillOverrides': 1}]
    settings = [None, [], 0, 'x', {}, {'managed': []}, {'managed': [None, {}]}, {'managed': None}, {'managed': 0}, {'managed': 'ab'}, {'managed': ''}, {'managed': {}}, {'managed': {'user': 1}}, {'managed': True}, {'managed': 1.5}, {'managed': b'ab'}]
    for source in sources:
        settings += [{'user': source}, {'cache': source}, {'managed': [{}, source]}, {'user': {'skillOverrides': {'design': 'on'}}, 'cache': source}]
    for value in settings:
        yield case('assert_fixed_policy', settings=value_out(value), off=off)
        if isinstance(value, dict):
            yield case('apply_user_skill_off', namespace=full, settings=value_out(value))


def sanitize_rows():
    longest = 'a' * 200
    names = ('a', 'A', 'a:b', 'a-b_c.d', '', ' ', 'a b', 'é', 'a\n', '-a', ':a', '.a', 'a:', '1', '\ud800', longest, '日本', 'a/b', 'a@b')
    skills = [[], ['a'], ['a', 'b'], ['b', 'a'], ['a', 'a'], [1], [None], ['a', 1], [['a']], None, 'a', {}, {'a': 1}, *[[name] for name in names]]
    publics = [[], ['a'], ['a', 'b'], ['a', 'a'], [longest]]
    for value in skills:
        for public in publics:
            yield case('sanitize_init', raw=json.dumps({'type': 'init', 'skills': value}).encode().hex(), public=list(map(points, public)), depth=3)
            stream = [{'type': 'init', 'skills': value}, {'type': 'result', 'is_error': False}]
            yield case('sanitize_supervisor', raw=json.dumps(stream).encode().hex(), public=list(map(points, public)), depth=2)
    for raw in ('', '{', 'null', '[]', '1', '"x"', '{}', '{"type": "init"}', '{"skills": []}', '{"type": "init", "skills": [], "subtype": 5}', '{"type": "init", "skills": [], "x": 1}', '{"type": "Init", "skills": []}',
                '{"type": ["init"], "skills": []}', '{"type": "init", "type": "init", "skills": []}', '{"type": "init", "skills": ["a", "a "]}', '{"type": "init", "skills": ["%s"]}' % MARK):
        for public in publics[:2]:
            yield case('sanitize_init', raw=raw.encode().hex(), public=list(map(points, public)), depth=3)
            yield case('sanitize_supervisor', raw=raw.encode().hex(), public=list(map(points, public)), depth=2)
    init = {'type': 'system', 'subtype': 'init', 'skills': ['a'], 'cwd': MARK, 'session_id': MARK}
    write = {'tool_name': 'Write', 'tool_input': {'file_path': '/x', 'content': MARK}, 'tool_use_id': MARK}
    denials = [None, {}, 'x', [], [write], [write, write], [dict(write, tool_name='Edit')], [dict(write, tool_name=1)], [{}], [1], [dict(write, tool_input=[])], [dict(write, tool_input={})], [dict(write, tool_input={'file_path': 1})],
               [dict(write, tool_name='Read', tool_input={}), write], [dict(write, tool_name='Read', tool_input=None)], [dict(write, tool_input={'file_path': 'é\ud800'})], [write, 1]]
    streams = [[init, {'type': 'result', 'is_error': True, 'permission_denials': value}] for value in denials]
    streams += [[init, {'type': 'result', **extra}] for extra in ({}, {'is_error': None}, {'is_error': 0}, {'is_error': 'x'}, {'is_error': False, 'result': MARK, 'total_cost_usd': 1.5})]
    result = {'type': 'result', 'is_error': False}
    streams += [[init], [result], [init, init, result], [init, result, result], [init, result, 1], [init, result, None], [result, init], [init, {'type': 'assistant'}, {'type': None}, {}, result], [dict(init, subtype='x'), result],
                [dict(init, subtype='x'), init, result], [{'type': 'init', 'subtype': 'x', 'skills': ['a'], 'z': 1}, result], [{'type': 'system', 'subtype': 'init'}, result], [dict(init, type=['system']), result], [[init], result]]
    for stream in streams:
        yield case('sanitize_supervisor', raw=json.dumps(stream).encode().hex(), public=[points('a')], depth=2)
    for value in (init, result, dict(init, is_error=True)):
        yield case('sanitize_supervisor', raw=json.dumps(value).encode().hex(), public=[points('a')], depth=2)


# 小さい入力での、呼ぶ側のフレームの深さの掃引(失敗の文は、上限に当たった所の種類で変わる)。入力の入れ子で深い所から呼ばれる
# 関数だけを見る。いつも決まった浅い所から呼ばれる関数は、入れ子の深い入力を組 D で見る。
# 符号化ごとの JSON(文字の誤りを含む)。1 つの符号化を初めて使うときだけ、モジュールの読み込みで深くなる。
SWEEP_BYTES = tuple('1'.encode(name) for name in ('utf-16', 'utf-16-le', 'utf-16-be', 'utf-32', 'utf-32-le', 'utf-32-be')) + (b'\xff', b'"\xff"', b'"\xed\xa0\x80"', b'\xff\xfe1', b'\x00\xd81\x00', b'1\x00\x00\x00\x01', b'\xef\xbb\xbf"\xff"', b'1\x001') + tuple(
    '"\ud800"'.encode(name, 'surrogatepass') for name in ('utf-8-sig', 'utf-16', 'utf-16-le', 'utf-16-be', 'utf-32', 'utf-32-le', 'utf-32-be'))
SWEEP = range(955, 1000)


def sweep_rows():
    parts = [part(PLUGIN_JSON, '{"hooks": "./h.json", "x": [{"b": 0}], "mcpServers": {"s": {"source": "./m.json"}}}'), part('h.json', '{"hooks": {}}'), part('m.json', '{}'), part('.mcp.json', '{}')]
    for depth in SWEEP:
        for raw in ('1', '[]', '{}', '{"a": [1]}', '{"a":1,"a":1}', '{', '1.5', '"x"', 'x', '[1, {"a": "b"}]', '\ufeff1'):
            yield case('strict_json', raw=raw.encode().hex(), label=points('init'), depth=depth)
        for raw in SWEEP_BYTES:
            yield case('strict_json', raw=raw.hex(), label=points('init'), depth=depth)
        for name in ('hooks', 'A-b', ''):
            yield case('normalized_yaml_key', value=points(name), depth=depth)
        for value in ('x', ['x', 'y'], [], 1, '..', ['x', 1]):
            yield case('manifest_paths_ok', value=value_out(value), depth=depth)
        for source in ('h.json', './no', '../x', 1, './'):
            for directory in (False, True):
                yield case('held_reference', components=parts, root=points('/r'), source=value_out(source), directory=directory, depth=depth)
            yield case('manifest_reference', components=parts, item=0, reference=value_out(source), depth=depth)


FEEDS = ('wait-empty', 'wait-part', 'write-only', 'file:0', 'file:1', f'file:{MAX_TEXT}', f'file:{MAX_TEXT + 1}', f'file:{MAX_TEXT + 70000}', 'pipe:0:1', 'pipe:10:3', f'pipe:{MAX_TEXT}:65536', f'pipe:{MAX_TEXT + 1}:65536', 'pipe:200000:7777')


def stdin_cases(checker):
    """`read_bounded_stdin` を、fd 0 の形を変えて比べる。"""
    env = base_env(checker.home)

    def both(form):
        launch = [sys.executable, '-I', '-B', str(DRIVER), 'feed', form]
        return (json.loads(checker.child([*launch, *checker.old_argv('stdin')], env)),
                json.loads(checker.child([*launch, str(checker.fixture), 'stdin'], {**env, 'R4H_CONTRACT_PARTS': '3'})))
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        results = list(pool.map(both, FEEDS))
    for form, (old, new) in zip(FEEDS, results):
        checker.judge('B', {'op': 'read_bounded_stdin', 'args': {'form': form}}, old, new)


def first_codec_cases(checker):
    """符号化を、その処理の中で初めて使う場面。モジュールの読み込みは 1 回だけなので、深さごとに別のプロセスで比べる。"""
    sets = [[case('strict_json', raw='1'.encode(name).hex(), label=points('init'), depth=depth) for name in ('utf-8-sig', 'utf-16-le', 'utf-16-be', 'utf-32-le', 'utf-32-be')]
            for depth in range(980, 1000)]
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        for found in pool.map(lambda rows: checker.pairs(rows, workers=1), sets):
            for item in found:
                checker.judge('B', *item)


def group_b(checker, module):
    rows = [*json_rows(), *name_rows(), *reference_rows(), *manifest_rows(), *mcp_rows(), *market_rows(), *exemption_rows(), *policy_rows(module), *sanitize_rows(), *sweep_rows()]
    checker.compare('B', rows)
    first_codec_cases(checker)
    stdin_cases(checker)


# ---------------------------------------------------------------- 組 C

NAMES = ('a', 'b', 'hooks', 'Hooks', 'ho-oks', 'HO_OKS', 'modules', 'Mod-ules', 'mcpServers', 'name', 'skills', 'İ', 'hookſ', 'é', '\ud800', '日本', 's', 'source', 'config', '', MARK)
FILES = ('hooks/hooks.json', 'h.json', 'm.json', 'n.json', '.mcp.json', 'sub/m.json', 'sub/h.json', 'sub/.mcp.json', 'x', 'd/e')
REFERENCES = ('./m.json', './n.json', './h.json', 'h.json', 'hooks/hooks.json', './hooks/hooks.json', './x', 'd/e', './m.json', './m.json', './sub/m.json', '../x', '/x', './none', '', 'd', './', '.\\x')
LEAVES = ('null', 'true', 'false', '0', '1', '-1.5', '1e5', '""', '"x"', '{}', '[]', '"é"', '"\\ud800"', '"%s"' % MARK)
CODES = (0, 9, 10, 0x20, 0x22, 0x2d, 0x5c, 0x5f, 0x41, 0x5a, 0x61, 0x7f, 0x80, 0xdf, 0xe9, 0x130, 0x131, 0x17f, 0x3a3, 0x3c3, 0x212a, 0x2028, 0x3042, 0xd800, 0xdfff, 0xff28, 0xffff, 0x10400, 0x1f600)
SKILL_NAMES = ('a', 'b', 'c', 'p:a', 'p:b', *RESERVED, 'x-y', 'A', 'é', 'a b', '')


def random_text(rng, longest=8):
    return ''.join(chr(rng.choice(CODES) if rng.random() < 0.8 else rng.randrange(0x110000)) for _ in range(rng.randrange(longest)))


def random_name(rng):
    return rng.choice(NAMES) if rng.random() < 0.9 else random_text(rng, 4)


def quoted(rng, value):
    line = json.dumps(value, ensure_ascii=rng.random() < 0.5 or any(0xd800 <= ord(char) < 0xe000 for char in value))
    return line


def random_json(rng, depth=3, leaves=LEAVES, names=random_name):
    """JSON の字面。名前の重複もまれに入る。"""
    if depth == 0 or rng.random() < 0.35:
        return rng.choice(leaves)
    space = rng.choice(('', '', ' ', '\n'))
    if rng.random() < 0.4:
        return '[' + (',' + space).join(random_json(rng, depth - 1, leaves, names) for _ in range(rng.randrange(4))) + ']'
    items = {}
    for _ in range(rng.randrange(4)):
        items[names(rng)] = random_json(rng, depth - 1, leaves, names)
    pairs = [quoted(rng, name) + ':' + space + value for name, value in items.items()]
    if pairs and rng.random() < 0.02:
        pairs.append(pairs[0])
    return '{' + (',' + space).join(pairs) + '}'


def broken(rng, line, chance=0.03):
    """まれに 1 文字を変えるか、別の符号化にする。"""
    raw = line.encode('utf-8', 'surrogatepass')
    if rng.random() >= chance or not raw:
        return raw
    index = rng.randrange(len(raw))
    return rng.choice((raw[:index] + raw[index + 1:], raw[:index] + bytes([rng.randrange(256)]) + raw[index:], raw[:index], raw + b' x', b'\xef\xbb\xbf' + raw, line.encode('utf-16', 'surrogatepass'),
                       line.encode('utf-32-be', 'surrogatepass'), line.encode('utf-16-le', 'surrogatepass')))


def random_value(rng, depth=2):
    """任意の型の値。"""
    kind = rng.randrange(11 if depth else 8)
    if kind < 3:
        return rng.choice((None, True, False))
    if kind == 3:
        return rng.choice((0, 1, -1, 3, 10 ** 20))
    if kind == 4:
        return rng.choice((0.0, 1.0, -0.5, 1e22))
    if kind < 8:
        return rng.choice(('', 'x', 'off', 'on', './x', random_text(rng)))
    if kind < 10:
        return [random_value(rng, depth - 1) for _ in range(rng.randrange(3))]
    return {random_name(rng): random_value(rng, depth - 1) for _ in range(rng.randrange(3))}


def random_path(rng):
    return ''.join(rng.choice(('.', '..', '/', './', 'x', 'd', 'h.json', '\\', '\x00', 'é', '...')) for _ in range(rng.choice((1, 1, 2, 3, 4)))) if rng.random() < 0.5 else rng.choice(REFERENCES)


def random_parts(rng, manifest, contents):
    """同じ root のマニフェストと、参照先のファイル。同じ相対パスの重なりもまれに入る。"""
    root = rng.choice(('/r', '/r', '/s'))
    prefix = 'sub/' if rng.random() < 0.15 else ''
    parts = [part(prefix + PLUGIN_JSON, broken(rng, manifest), root=root)]
    chosen = [name for name in FILES if rng.random() < 0.8]
    if rng.random() < 0.08:
        chosen.append(rng.choice(FILES))
    for name in chosen:
        parts.append(part(name, broken(rng, contents(rng), 0.01), root=root if rng.random() < 0.95 else '/other', kind=rng.choice(('plugin', 'plugin', 'plugin', 'personal-skill'))))
    if rng.random() < 0.1:
        parts.append(part(PLUGIN_JSON, '{}', root='/other'))
    order = list(range(len(parts)))
    rng.shuffle(order)
    return [parts[index] for index in order], order.index(0)


def hooks_leaf(rng):
    references = [rng.choice(REFERENCES[:7] if rng.random() < 0.8 else REFERENCES) for _ in range(rng.randrange(1, 3))]
    return rng.choice(('null', '{}', '[]', '""', json.dumps(references[0]), json.dumps(references), json.dumps(references[0]), rng.choice(LEAVES)))


def manifest_text(rng):
    items = {}
    for _ in range(rng.randrange(1, 5)):
        name = random_name(rng)
        plain = name.replace('-', '').replace('_', '').lower()
        items[name] = hooks_leaf(rng) if plain == 'hooks' else rng.choice(('null', '{}', '[]', '""', '""', '1', '{"a": 1}')) if plain == 'modules' and rng.random() < 0.9 else random_json(
            rng, 2, LEAVES, lambda inner: inner.choice(NAMES if inner.random() < 0.3 else ('a', 'b', 'é', 's')))
    return '{' + ','.join(f'{quoted(rng, name)}: {value}' for name, value in items.items()) + '}'


def hooks_contents(rng):
    return rng.choice(('{}', '[]', 'null', '{"hooks": {}}', '{"hooks": []}', '{"hooks": {}}', '{"hooks": {}}', '{"hooks": []}', '{}', '[]', '""', '{"hooks": {"x": 1}}', '0', '{'))


def mcp_text(rng, depth=2):
    pick = rng.random()
    if pick < 0.3:
        return rng.choice(('null', '{}', '[]'))
    if pick < 0.5:
        return json.dumps(rng.choice(REFERENCES if rng.random() < 0.2 else REFERENCES[:3]))
    if pick < 0.6:
        return json.dumps([rng.choice(REFERENCES[:3]) for _ in range(rng.randrange(3))])
    if pick < 0.75 and depth:
        return '{"mcpServers": %s}' % mcp_text(rng, depth - 1)
    if pick < 0.95:
        servers = {}
        for name in rng.sample(('a', 'b', 'mcpServers', 'é'), rng.randrange(1, 4)):
            servers[name] = {key: rng.choice(REFERENCES[:3]) if key in ('source', 'config') and rng.random() < 0.9 else 1 for key in ('command', 'source', 'config') if rng.random() < 0.3}
        return json.dumps(servers)
    return rng.choice(LEAVES)


def random_space(rng):
    pick = lambda count: [rng.choice(SKILL_NAMES) for _ in range(rng.randrange(count))]
    definitions, seen = [], set()
    for _ in range(rng.randrange(5)):
        name = rng.choice(SKILL_NAMES) if rng.random() < 0.7 else random_text(rng, 4)
        if name in seen:
            continue
        seen.add(name)
        definitions.append(definition(name, rng.choice(('personal-skill', 'enterprise-command', 'personal-command', 'plugin', 'plugin-skill')), rng.choice((None, '', *SKILL_NAMES)), rng.random() < 0.5, rng.random() < 0.5,
                                      rng.choice((None, 'p@m', 'é')), rng.choice(('skill', 'command')), rng.choice((HEX_A, HEX_B))))
    routes = {name: (name, rng.choice(SKILL_NAMES), rng.random() < 0.5, rng.random() < 0.5) for name in pick(6)}
    return namespace(definitions, routes.values(), pick(5), pick(5), pick(5), pick(5))


def random_off(rng):
    """`off` にする名前。`fixed_host_policy` が作れる、既知の名前の組(名前の順)だけ。"""
    return [points(name) for name in RESERVED if rng.random() < 0.6]


def random_settings(rng):
    def source():
        found = {}
        for key in ('disableBundledSkills', 'syncClaudeAiSkills', 'syncClaudeAiPlugins'):
            if rng.random() < 0.12:
                found[key] = (key == 'disableBundledSkills') if rng.random() < 0.8 else random_value(rng, 1)
        if rng.random() < 0.6:
            found['skillOverrides'] = {rng.choice(SKILL_NAMES): 'off' if rng.random() < 0.75 else 'on' if rng.random() < 0.85 else random_value(rng, 1) for _ in range(rng.randrange(4))} if rng.random() < 0.95 else random_value(rng)
        return found if rng.random() < 0.95 else random_value(rng)
    settings = {'managed': [source() for _ in range(rng.randrange(3))]} if rng.random() < 0.95 else {'managed': random_value(rng)}
    for name in ('user', 'cache'):
        if rng.random() < 0.7:
            settings[name] = source()
    return settings if rng.random() < 0.97 else random_value(rng)


def make_strict_json(rng):
    return case('strict_json', raw=broken(rng, random_json(rng, 4), 0.35).hex(), label=points(rng.choice(LABELS)), depth=4)


def make_name(rng):
    return case('normalized_yaml_key', value=points(random_name(rng) + random_text(rng, 10)), depth=5)


def make_paths(rng):
    value = random_path(rng) if rng.random() < 0.4 else [random_path(rng) if rng.random() < 0.95 else random_value(rng, 0) for _ in range(rng.randrange(4))] if rng.random() < 0.9 else random_value(rng)
    return case('manifest_paths_ok', value=value_out(value), depth=5)


def make_held(rng):
    parts = [part(rng.choice(FILES), 'x', root=rng.choice(('/r', '/r', '/s')), held=rng.sample(('', 'd', 'sub', 'x', 'hooks', 'q'), rng.randrange(4))) for _ in range(rng.randrange(1, 7))]
    source = rng.choice(('./', '')) + rng.choice((*FILES, 'sub', 'hooks/', 'd', 'x')) if rng.random() < 0.6 else random_path(rng) if rng.random() < 0.93 else random_value(rng)
    return case('held_reference', components=parts, root=points(rng.choice(('/r', '/s'))), source=value_out(source), directory=rng.random() < 0.6, depth=5)


def make_reference(rng):
    parts, item = random_parts(rng, '{}', lambda _: 'x')
    return case('manifest_reference', components=parts, item=item, reference=value_out(random_path(rng) if rng.random() < 0.8 else rng.choice(FILES) if rng.random() < 0.8 else random_value(rng)), depth=5)


def make_manifest(rng):
    parts, item = random_parts(rng, manifest_text(rng), hooks_contents)
    return case('manifest_security', components=parts, item=item, depth=4)


def make_mcp(rng):
    parts, _ = random_parts(rng, '{"mcpServers": %s, "name": "p"}' % mcp_text(rng) if rng.random() < 0.97 else random_json(rng, 2), mcp_text)
    return case('strict_plugin_mcp', components=parts, depth=4)


def make_market(rng):
    known = []
    for name in rng.sample(('p', 'q', 's', 't'), rng.randrange(1, 4)):
        entry = {'name': name}
        for key, good in (('source', './x'), ('strict', True), ('hooks', []), ('modules', ''), ('hooks', './h.json')):
            if rng.random() < 0.3:
                entry[key] = good if rng.random() < 0.93 else random_value(rng)
        if rng.random() < 0.4:
            entry[random_name(rng)] = random_value(rng)
        known.append(entry)
    selected = [{'plugin': f'{entry["name"]}@m', 'entry': dict(sorted(entry.items(), reverse=rng.random() < 0.5))} for entry in known if rng.random() < 0.7]
    pick = rng.random()
    if pick < 0.04:
        known.append(rng.choice(known))
    elif pick < 0.08:
        known.pop()
    elif pick < 0.12 and selected:
        selected.append(rng.choice((selected[0], random_value(rng), {'plugin': 'z@m', 'entry': random_value(rng)})))
    elif pick < 0.15:
        known.append(random_value(rng))
    registry = {'name': 'm', 'plugins': known if rng.random() < 0.98 else random_value(rng)}
    raw = broken(rng, json.dumps(registry, ensure_ascii=True, indent=rng.choice((None, 1))))
    return case('marketplace_security', raw=raw.hex(), entry=value_out(selected if rng.random() < 0.97 else random_value(rng)), depth=5)


def make_exemption(rng):
    hooks, parts = bytes.fromhex(driver.HOOKS_HEX), []
    for index in range(rng.randrange(1, 4)):
        root, source = '/' + 'rst'[index], 'workflow' if index == 0 and rng.random() < 0.95 or rng.random() < 0.03 else rng.choice((None, 'user', 'skill-folder-plugin'))
        values = {'root': root, 'source': source, 'kind': 'plugin' if rng.random() < 0.97 else 'personal-skill'}
        manifest = '{"name": "dev-workflow"}' if rng.random() < 0.7 else rng.choice(('{"name": "x"}', '[]', '{', '{"name": "dev-workflow", "z": %s}' % random_json(rng, 2)))
        parts.append(part(PLUGIN_JSON, manifest, **values))
        for name, body in (('hooks/hooks.json', hooks), ('hooks/t.sh', b'x'), ('skills/a/SKILL.md', b'y')):
            if rng.random() < 0.96:
                parts.append(part(name, body if rng.random() < 0.95 else body + b' ', **values))
        if rng.random() < 0.05:
            parts.append(part(rng.choice((PLUGIN_JSON, 'hooks/new')), rng.choice(('{}', manifest)), **values))
    rng.shuffle(parts)
    return case('workflow_hook_exemptions', components=parts, depth=4)


def make_fixed(rng):
    return case('fixed_host_policy', namespace=random_space(rng))


def make_digest(rng):
    component = ''.join(rng.choice('0123456789abcdef') for _ in range(64)) if rng.random() < 0.95 else rng.choice((HEX_A[1:], HEX_A.upper(), None, 1))
    return case('policy_digest', component=value_out(component), namespace=random_space(rng), off=random_off(rng), direct_allow=value_out(random_value(rng, 3)), depth=4)


def make_assert(rng):
    return case('assert_fixed_policy', settings=value_out(random_settings(rng)), off=random_off(rng))


def make_off(rng):
    settings = random_settings(rng)
    return case('apply_user_skill_off', namespace=random_space(rng), settings=value_out(settings if isinstance(settings, dict) else {}))


def make_output(rng):
    return case('component_policy_output', component=value_out(HEX_A), policy=points(HEX_B), namespace=random_space(rng), off=random_off(rng))


def random_skills(rng):
    names = rng.sample(('a', 'b', 'c', 'p:a', 'p:b', 'x-y'), rng.randrange(4))
    public = list(names) if rng.random() < 0.9 else names[1:]
    rng.shuffle(public)
    if rng.random() < 0.08:
        names.append(rng.choice((*names, '', 'a b', 1, None, MARK + '!')))
    return names if rng.random() < 0.97 else random_value(rng), list(map(points, public))


def make_init(rng):
    skills, public = random_skills(rng)
    value = {'type': 'init' if rng.random() < 0.97 else random_value(rng), 'skills': skills}
    if rng.random() < 0.3:
        value['subtype' if rng.random() < 0.9 else random_name(rng)] = random_value(rng)
    return case('sanitize_init', raw=broken(rng, json.dumps(value)).hex(), public=public, depth=3)


def make_supervisor(rng):
    skills, public = random_skills(rng)
    init = {'type': 'init', 'skills': skills} if rng.random() < 0.5 else {'type': 'system', 'subtype': 'init', 'skills': skills, 'cwd': MARK}
    result = {'type': 'result', 'is_error': rng.random() < 0.5 if rng.random() < 0.96 else random_value(rng)}
    if rng.random() < 0.6:
        denial = lambda: {'tool_name': rng.choice(('Write', 'Write', 'Edit')) if rng.random() < 0.96 else random_value(rng), 'tool_input': {'file_path': '/x' + random_text(rng, 3), 'content': MARK} if rng.random() < 0.9 else rng.choice(({}, {'command': 'ls'}, {'file_path': 1}, random_value(rng)))}
        result['permission_denials'] = [denial() if rng.random() < 0.97 else random_value(rng) for _ in range(rng.randrange(4))] if rng.random() < 0.97 else random_value(rng)
    stream = [init, result, *({'type': rng.choice(('assistant', 'user', None, 'system'))} for _ in range(rng.randrange(3)))]
    if rng.random() < 0.06:
        stream.append(rng.choice((init, result, random_value(rng))))
    rng.shuffle(stream)
    return case('sanitize_supervisor', raw=broken(rng, json.dumps(stream if rng.random() < 0.98 else stream[0])).hex(), public=public, depth=2)


MAKERS = (make_strict_json, make_name, make_paths, make_held, make_reference, make_manifest, make_mcp, make_market, make_exemption, make_fixed, make_digest, make_assert, make_off, make_output, make_init, make_supervisor)
# 組 C の関数ごとの、結果の種類(`classify`)の件数の下限(`--scale 1`。倍率に比べて増やす)。
FLOORS = {
    'apply_user_skill_off': {'Stop@1623': 100, 'TypeError': 8, 'ok': 766},
    'assert_fixed_policy': {'Stop@1596': 12, 'Stop@1601': 78, 'Stop@1604': 104, 'Stop@1608': 34, 'Stop@1611': 37, 'TypeError': 10, 'ok': 564},
    'component_policy_output': {'ok': 900},
    'fixed_host_policy': {'ok': 900},
    'held_reference': {'Unclear@1376': 133, 'Unclear@1384': 604, 'ok': 109, 'ok(空)': 28},
    'manifest_paths_ok': {'ok': 532, 'ok(空)': 357},
    'manifest_reference': {'Unclear@1376': 31, 'Unclear@1384': 325, 'Unclear@1799': 271, 'ok': 253},
    'manifest_security': {'Unclear@1124': 6, 'Unclear@1132': 8, 'Unclear@1384': 58, 'Unclear@1815': 49, 'Unclear@1822': 7, 'Unclear@1830': 75, 'ok': 634},
    'marketplace_security': {'Unclear@1132': 1, 'Unclear@1997': 151, 'Unclear@2002': 10, 'Unclear@2008': 45, 'Unclear@2011': 11, 'Unclear@2013': 10, 'Unclear@2018': 48, 'ok': 554},
    'normalized_yaml_key': {'ok': 900},
    'policy_digest': {'Stop@310': 37, 'ok': 855},
    'sanitize_init': {'Stop@1903': 11, 'Stop@1905': 48, 'Stop@1910': 57, 'Stop@1913': 58, 'Unclear@1132': 2, 'ok': 685},
    'sanitize_supervisor': {'Stop@1905': 8, 'Stop@1910': 66, 'Stop@1913': 47, 'Stop@1922': 6, 'Stop@1927': 55, 'Stop@1932': 9, 'Stop@1936': 2, 'Stop@1941': 52, 'Unclear@1132': 1, 'ok': 579},
    'strict_json': {'Unclear@1124': 7, 'Unclear@1132': 124, 'ok': 727},
    'strict_plugin_mcp': {'AttributeError': 3, 'Unclear@1132': 6, 'Unclear@1376': 1, 'Unclear@1384': 205, 'Unclear@1866': 11, 'Unclear@1871': 42, 'Unclear@1874': 243, 'Unclear@1878': 1, 'ok': 331},
    'workflow_hook_exemptions': {'ok': 595, 'ok(空)': 280},
}


def group_c(checker, seed, scale):
    """関数ごとに `BLOCK` 件の塊を作る。塊の中身は、種・関数・塊の番号だけで決まる。"""
    rows = []
    for block in range(BLOCKS * scale):
        for maker in MAKERS:
            rng = random.Random(f'{seed}:{maker.__name__}:{block}')
            rows += [maker(rng) for _ in range(BLOCK)]
        if (block + 1) % 3 == 0:
            checker.compare('C', rows)
            rows = []
    checker.compare('C', rows) if rows else None


def check_floors(checker, scale):
    short = []
    for op, floors in FLOORS.items():
        found = checker.kinds['C', op]
        short += [f'{op} の {kind}: {found[kind]}(下限 {floor * scale})' for kind, floor in floors.items() if found[kind] < floor * scale]
    if short:
        raise Mismatch('組 C の結果の種類の件数が足りない: ' + '・'.join(short))


# ---------------------------------------------------------------- 組 D

AHEAD = 8            # 最後に通る段より先に、必ず比べる段の数
DEEPEST = 1100       # どの場面も、この段までに必ず再帰の上限に当たる
STEADY = 8           # 続けて同じ結果なら、もう変わらないとみなす段の数


def recursed(reply):
    return reply.get('error', [None])[0] == 'RecursionError' or text(reply.get('error', [None, []])[1]) in DEEP_FALLBACKS


# 深い控えで reader の側が上限に当たると、`verified_*` は固定の理由に置き換える。
DEEP_FALLBACKS = ('host-settings の reader を検査できない', 'component の保持 reader を検査できない', 'component の digest を検査できない')


def last_passing(checker, scenes, env=None, within=(1, DEEPEST)):
    """場面ごとに、旧版が再帰の上限に当たらない最後の段。全場面をまとめて、`within` の範囲を 12 等分ずつ狭める。"""
    ranges = {name: within for name in scenes}
    ends = [row(count) for row in scenes.values() for count in within]
    replies = checker.old_replies(ends, env)
    for index, name in enumerate(scenes):
        if recursed(replies[2 * index]) or not recursed(replies[2 * index + 1]):
            raise Mismatch(f'組 D の {name} に、通る側と失敗の側の両方が無い')
    while any(high - low > 1 for low, high in ranges.values()):
        asked = [(name, low + (high - low) * step // 12) for name, (low, high) in ranges.items() if high - low > 1 for step in range(1, 12)]
        asked = list(dict.fromkeys((name, count) for name, count in asked if ranges[name][0] < count < ranges[name][1]))
        replies = checker.old_replies([scenes[name](count) for name, count in asked], env)
        for (name, count), reply in zip(asked, replies):
            low, high = ranges[name]
            ranges[name] = (low, min(high, count)) if recursed(reply) else (max(low, count), high)
    return {name: low for name, (low, _) in ranges.items()}


def compare_depths(checker, scenes, env=None, within=(1, DEEPEST)):
    """境目の 1 段手前から `AHEAD` 段先までを比べる。結果が変わり続ける場面は、`STEADY` 段続けて同じになるまで延ばす。"""
    passing = last_passing(checker, scenes, env, within)
    pending = {name: (last - 1, last + AHEAD) for name, last in passing.items()}
    tails = collections.defaultdict(list)
    sides = collections.defaultdict(set)
    while pending:
        asked = [(name, count) for name, (first, last) in pending.items() for count in range(max(first, 0), last + 1)]
        for (name, count), (_, old, _) in zip(asked, checker.compare('D', [scenes[name](count) for name, count in asked], env)):
            sides[name].add(recursed(old))
            tails[name].append(json.dumps(old.get('error', old.get('ok'))))
        pending = {name: (last + 1, last + STEADY) for name, (_, last) in pending.items() if len(set(tails[name][-STEADY:])) > 1 and last < DEEPEST}
    if any(found != {True, False} for found in sides.values()):
        raise Mismatch('組 D の場面に、通る側と失敗の側の両方が無い')
    return passing


def group_d(checker, bed):
    scenes = {}
    for name in driver.DEEP:
        for shape in driver.SHAPES[:1] if name in driver.ONE_SHAPE else driver.SHAPES:
            op = driver.DEEP[name][0]
            scenes[f'{name}/{shape}'] = lambda count, op=op, name=name, shape=shape: case(op, deep=[name, shape, count])
    compare_depths(checker, scenes)
    # 控えの JSON の中の深さ。余分な項目として足すので、reader の照合の結果は変わらない。
    def states(ops, depths):
        return {f'{op}/{shape}/{depth}': lambda count, op=op, shape=shape, depth=depth: bed.deep_state(op, shape, count, depth)
                for op in ops for shape in driver.SHAPES for depth in depths}
    loaded = compare_depths(checker, states(STATE_OPS[:1], (3, 4)), bed.env).values()
    # `verified_*` は、1 件ごとに環境の全部を照らすので重い。先に `load_state` を通るので、その境目の近くだけを探す
    # (範囲の両端が、通る側と失敗の側かは確かめる)。
    compare_depths(checker, states(STATE_OPS[1:], (3,)), bed.env, (min(loaded) - 60, max(loaded) + 1))


# ---------------------------------------------------------------- 組 E

STATE_OPS = ('load_state', 'verified_host_settings', 'verified_components', 'verified_component_digest')


def write(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw if isinstance(raw, bytes) else raw.encode())


def hex_of(raw):
    return hashlib.sha256(raw).hexdigest()


class Bed:
    """旧版の `bootstrap` が控えた、利用者の環境の 1 つ。"""

    def __init__(self, checker, name, prepare=None):
        self.checker, self.base = checker, checker.work / name
        self.home, self.plugin, self.market, self.managed = self.base / 'home', self.base / 'plugin', self.base / 'market', self.base / 'managed'
        self.config = self.home / '.claude'
        self.env = base_env(self.home)
        self.build()
        if prepare:
            prepare(self)
        run = json.loads(checker.child(self.bootstrap(), self.env))
        self.state, self.sha = Path(run['state']), run['sha256']
        self.value = json.loads(self.state.read_bytes())
        self.guard = self.state.parent / 'environment-guard.py'
        if self.guard.read_bytes() != GUARD.read_bytes() or self.value['guard_sha256'] != LEGACY_SHA256[GUARD]:
            raise Mismatch('控えのコピーが移植元と違う')
        self.variants = 0

    def build(self):
        skill = '---\nname: %s\ndescription: x\n---\n本文\n'
        write(self.plugin / PLUGIN_JSON, '{"name": "dev-workflow"}')
        write(self.plugin / 'hooks/hooks.json', bytes.fromhex(driver.HOOKS_HEX))
        write(self.plugin / 'skills/a/SKILL.md', skill % 'a')
        write(self.plugin / 'skills/a/references/x.md', 'x')
        write(self.plugin / 'commands/c.md', 'c')
        write(self.plugin / 'agents/g.md', '---\nname: g\ndescription: x\n---\n')
        write(self.config / 'settings.json', json.dumps({'permissions': {'allow': ['Read']}, 'skillOverrides': {'b': 'off'}, 'env': {'A': MARK}}))
        write(self.config / 'skills/s/SKILL.md', skill % 's')
        write(self.base / 'linked/SKILL.md', skill % 'linked')
        (self.config / 'skills/link').symlink_to(self.base / 'linked')
        write(self.config / 'commands/d/e.md', 'e')
        write(self.config / 'agents/h.md', '---\nname: h\ndescription: x\n---\n')
        installed = self.config / 'plugins/cache/p'
        entry = {'name': 'p', 'source': './plugins/p', 'strict': True}
        for root in (installed, self.market / 'plugins/p'):
            write(root / PLUGIN_JSON, '{"name": "p"}')
            write(root / 'skills/q/SKILL.md', skill % 'q')
            (root / 'empty').mkdir()
        write(self.market / '.claude-plugin/marketplace.json', json.dumps({'name': 'm', 'plugins': [entry]}))
        write(self.config / 'plugins/known_marketplaces.json', json.dumps({'m': {'installLocation': str(self.market)}}))
        write(self.config / 'plugins/installed_plugins.json', json.dumps({'version': 2, 'plugins': {'p@m': [{'installPath': str(installed), 'scope': 'user'}]}}))
        write(self.base / 'inventory.json', json.dumps([{'id': 'p@m', 'installPath': str(installed), 'scope': 'user', 'enabled': True}]))
        write(self.managed / 'managed-settings.json', '{"skillOverrides": {"z": "on"}}')
        write(self.managed / 'managed-settings.d/10.json', '{"disableBundledSkills": true}')
        write(self.managed / '.claude/skills/m/SKILL.md', skill % 'm')
        write(self.home / '.gitconfig', f'[user]\n\tname = x\n[include]\n\tpath = {self.home}/more.cfg\n')
        write(self.home / 'more.cfg', '[core]\n\tpager = cat\n')

    def bootstrap(self):
        args = ['bootstrap', '--root', str(self.plugin), '--output', str(self.base / 'held'), '--inventory', str(self.base / 'inventory.json'), '--managed-dir', str(self.managed)]
        if sys.platform == 'darwin':
            # Mac の `/etc` はリンクなので、既定の監視先だけを実パスへ置き換えた旧版で控える(コピーは元のまま)。
            wrapper = self.base / 'bootstrap.py'
            wrapper.write_text(load_module(S2E_COMMANDS, 's2e_commands').OLD_PATCHED, encoding='utf-8')
            return [sys.executable, '-I', '-B', str(wrapper), str(GUARD), *args]
        return [sys.executable, '-I', '-B', str(GUARD), *args]

    def rows(self, state=None, expected=None, ops=STATE_OPS):
        state = value_out(str(self.state) if state is None else state)
        expected = value_out(self.sha if expected is None else expected)
        return [case(op, state=state, expected=expected, depth=depth) for op in ops for depth in ((3, 4) if op == 'load_state' else (3,))]

    def variant(self, raw, copy=None, place=None):
        """控えの中身とコピーだけを替えた、別のフォルダの控え。`raw` は、バイト列か、控えの値を書き換える関数。"""
        self.variants += 1
        folder = self.base / f'v{self.variants}'
        folder.mkdir()
        if callable(raw):
            value = json.loads(self.state.read_bytes())
            raw = raw(value) or value
            raw = json.dumps(raw).encode()
        write(folder / 'environment.json', raw)
        target = folder / 'environment-guard.py'
        if place:
            place(target)
        else:
            write(target, GUARD.read_bytes() if copy is None else copy)
        return folder / 'environment.json', hex_of(raw)

    def variant_rows(self, *args, ops=STATE_OPS, **values):
        state, sha = self.variant(*args, **values)
        return self.rows(str(state), sha, ops)

    def deep_state(self, op, shape, count, depth):
        folder = self.base / f'deep-{shape}-{count}'
        state = folder / 'environment.json'
        if not folder.exists():
            raw = self.state.read_bytes().rstrip()
            write(state, raw[:-1] + b', "z": ' + driver.nested_json(shape, count, '0').encode() + b'}')
            write(folder / 'environment-guard.py', self.guard.read_bytes())
        return case(op, state=value_out(str(state)), expected=value_out(hex_of(state.read_bytes())), depth=depth)


def state_texts(value):
    """`load_state` の境目の、控えの中身。"""
    small = lambda **values: json.dumps({'version': 3, 'entries': {}, 'host_settings': [], 'guard_sha256': LEGACY_SHA256[GUARD], **values}).encode()
    yield from (b'', b'{', b'[]', b'null', b'3', b'{}', b'\xff', b'\xef\xbb\xbf{}', small(), small(version=3.0), small(version='3'), small(version=True), small(version=None), small(version=2), small(entries=[]), small(entries=None),
                small(z='1'), small(z=10 ** 30), small(z=float('nan')), small(z=1e400), small(z='\ud800'), small().decode().encode('utf-16'), small().decode().encode('utf-32-le'), small()[:-1], small() + b' x', small() + b' \n',
                b'{"version": 2, "version": 3, "entries": [], "entries": {}}', b'{"version": 3}', b'{"entries": {}}', b'{"version": 3, "entries": {}, "z": ' + b'1' * 4301 + b'}', b'{"version": 3, "entries": {"a": 1, "a": 2}}',
                b'{"version": 3e0, "entries": {}}', json.dumps(value, ensure_ascii=False, indent=1).encode())


def without(*names):
    def change(value):
        for name in names:
            del value[name]
    return change


def having(**values):
    return lambda value: value.update(values)


def premise_rows(bed):
    """環境を変えずに、控え・コピー・引数だけを変える場面。"""
    guard = GUARD.read_bytes()
    pad = lambda size: guard + b'#' * (size - len(guard) - 1) + b'\n'
    yield from bed.rows()
    # 渡すハッシュ値と、控えのパス
    for expected in (None, '', 0, 1, [], b'', b'a' * 64, bed.sha.upper(), bed.sha[:-1], bed.sha + '0', bed.sha + '\n', ' ' + bed.sha, HEX_A, [bed.sha], {'a': 1}, 1.5, True):
        yield from [case(op, state=value_out(str(bed.state)), expected=value_out(expected), depth=3) for op in STATE_OPS]
    folder = str(bed.state.parent)
    (bed.base / 'state-link').symlink_to(bed.state)
    (bed.base / 'folder-link').symlink_to(bed.state.parent)
    os.mkfifo(bed.base / 'state-fifo')
    write(bed.base / 'locked', bed.state.read_bytes())
    (bed.base / 'locked').chmod(0)
    for path in ('', 'environment.json', './environment.json', folder, folder + '/', folder + '/none.json', folder + '//environment.json', '/' + str(bed.state), str(bed.state) + '/', folder + '/../held/environment.json', folder + '/./environment.json',
                 str(bed.base / 'state-link'), str(bed.base / 'folder-link/environment.json'), str(bed.base / 'state-fifo'), str(bed.base / 'locked'), folder + '/a\x00b', folder + '/\ud800', '/', '/dev/null', '/proc/self/mem/x', None, 1, b'/x', [], folder + '/' + 'n' * 256):
        yield from [case(op, state=value_out(path), expected=value_out(bed.sha), depth=3) for op in STATE_OPS]
    # 控えの中身
    for raw in state_texts(bed.value):
        yield from bed.variant_rows(raw)
    exact = bed.state.read_bytes()
    yield from bed.variant_rows(exact + b' ' * (MAX_STATE - len(exact)))
    yield from bed.variant_rows(exact + b' ' * (MAX_STATE + 1 - len(exact)))
    for name in ('guard_sha256', 'host_settings', 'specs', 'root', 'copy', 'inventory'):
        yield from bed.variant_rows(without(name))
        for item in (None, 1, True, [], {}, '', 'x', [1], ['x'], {'a': 'b'}):
            yield from bed.variant_rows(having(**{name: item}))
    yield from bed.variant_rows(without('guard_sha256', 'host_settings'))
    for item in (HEX_A, HEX_A[1:], HEX_A + 'a', LEGACY_SHA256[GUARD].upper(), LEGACY_SHA256[GUARD] + '\n', 'g' * 64, [LEGACY_SHA256[GUARD]], 1.5):
        yield from bed.variant_rows(having(guard_sha256=item))
        yield from bed.variant_rows(having(guard_sha256=item, host_settings=None))
    # コピーだけの書き換え
    for copy in (b'', guard + b'\n', guard[:-1], guard.replace(b'host-settings', b'host-Settings', 1), b'x' * MAX_TEXT, pad(MAX_TEXT), pad(MAX_TEXT + 1)):
        yield from bed.variant_rows(having(), copy)
    locked = lambda target: (write(target, guard), target.chmod(0))
    for place in (lambda target: None, lambda target: target.symlink_to(bed.guard), lambda target: target.symlink_to('none'), os.mkfifo, lambda target: target.mkdir(), locked):
        yield from bed.variant_rows(having(), place=place)


# 前提の外の場面の件数(3 つの呼び出しずつ)。
EXCLUDED_CASES = {'コピーの末尾に注釈を足して 4 MiB ちょうどにした': 3, 'コピーの末尾に、目印を書く処理を足した': 3, 'コピーを、目印を書いて別の値を返す物に替えた': 3, 'コピーを 4 MiB より大きくした': 3}
TOO_LARGE = '読み取りの上限を超える'


def outcome_of(reply):
    return {name: reply[name] for name in ('ok', 'error') if name in reply}


def outside_cases(checker, bed, normal):
    """比較の前提の外: コピーと、控えの `guard_sha256` と、渡すハッシュ値を、そろえて書き換えた入力。

    Rust はコピーを実行しないので、コピーを変えない控えの結果 `normal` と、全部の値で一致する(3 つの戻りには、控えの
    パスも `guard_sha256` も入らない)。旧版は書き換えたコピーを実行するので、目印ができ、返す値はコピーが決める。
    """
    guard = GUARD.read_bytes()
    note = lambda name: f"open({str(bed.base / 'mark')!r}, 'a').write({name!r} + chr(10))"
    values = {'read_host_settings': "{'user': None}", 'read_components': '[]', 'component_policy_digest': repr(HEX_B)}
    fake = ''.join(f'def {name}(state, expected):\n    {note(name)}\n    return {value}\n' for name, value in values.items()).encode()
    faked = [{'ok': value_out({'user': None})}, {'ok': []}, {'ok': points(HEX_B)}]
    too_large = None
    for (reason, copy, old_wanted, marks) in zip(EXCLUDED_CASES, (
            guard + b'#' * (MAX_TEXT - len(guard) - 1) + b'\n', guard + note('loaded').encode() + b'\n', fake, guard + b'#' * (MAX_TEXT + 1 - len(guard))),
            (normal, normal, faked, too_large), ([], ['loaded'] * 3, sorted(values), [])):
        state, sha = bed.variant(having(guard_sha256=hex_of(copy)), copy)
        rows = [dict(row, id=index) for index, row in enumerate(bed.rows(str(state), sha, STATE_OPS[1:]))]
        if not all(map(checker.outside, rows)):
            raise Mismatch(f'前提の外の場面が、前提の外と判定されない: {reason}')
        mark = bed.base / 'mark'
        new = list(map(outcome_of, checker.new_side(rows, bed.env)))
        if mark.exists():
            raise Mismatch(f'Rust が、書き換えたコピーを実行した: {reason}')
        old = list(map(outcome_of, checker.old_side(rows, bed.env)))
        found = sorted(mark.read_text().split()) if mark.exists() else []
        mark.unlink(missing_ok=True)
        if found != marks:
            raise Mismatch(f'旧版での目印が違う: {reason}: {found}')
        if old_wanted is None:
            # 上限を超えたコピーは、ハッシュ値を見る前に、どちらも同じ文で拒む。
            matched = new == old and all(reply.get('error', [None])[0] == 'Stop' and TOO_LARGE in text(reply['error'][1]) for reply in new)
        else:
            matched = new == normal and old == old_wanted
        if not matched:
            raise Mismatch(f'前提の外の結果が違う: {reason}\n旧版 {show(old)}\nRust {show(new)}\n元の控え {show(normal)}')
        checker.excluded[reason] += len(rows)


def relink(path, target):
    path.unlink()
    path.symlink_to(target)


def replace_with(path, make):
    path.unlink()
    make(path)


def swap_link(bed):
    write(bed.base / 'other/SKILL.md', (bed.base / 'linked/SKILL.md').read_bytes())
    relink(bed.config / 'skills/link', bed.base / 'other')


def set_settings(**values):
    return lambda bed: write(bed.config / 'settings.json', json.dumps(values))


# 照合のときだけ変える環境変数: 名前 → (変数, 旧版の 3 つの呼び出しの結果)。
ENVIRONMENTS = {
    '照合のときの HOME': (lambda bed: {'HOME': str(bed.base)}, ('ok', 'ok', 'ok')),
    '照合のときの CLAUDE_CONFIG_DIR(同じ)': (lambda bed: {'CLAUDE_CONFIG_DIR': str(bed.config)}, ('ok', 'ok', 'ok')),
    '照合のときの CLAUDE_CONFIG_DIR(別)': (lambda bed: {'CLAUDE_CONFIG_DIR': '/none'}, ('ok', 'ok', 'ok')),
    '照合のときの CLAUDE_CONFIG_DIR(相対)': (lambda bed: {'CLAUDE_CONFIG_DIR': 'x'}, ('ok', 'ok', 'ok')),
    '照合のときの XDG_CONFIG_HOME': (lambda bed: {'XDG_CONFIG_HOME': '/none'}, ('ok', 'ok', 'ok')),
    '照合のときの GIT_CONFIG_GLOBAL': (lambda bed: {'GIT_CONFIG_GLOBAL': '/none'}, ('ok', 'ok', 'ok')),
    '照合のときの PATH': (lambda bed: {'PATH': '/none'}, ('host-settings の reader を検査できない', 'ok', 'ok')),
}
# 控えた後の環境の変更: 名前 → (変え方, 旧版の 3 つの呼び出しの結果)。
CHANGES = {
    '設定の中身': (set_settings(a=1), ('配布物または利用者の設定の内容が変わった', 'ok', 'ok')),
    '設定を消す': (lambda bed: (bed.config / 'settings.json').unlink(), ('配布物または利用者の設定の内容が変わった', 'ok', 'ok')),
    '設定の権限': (lambda bed: (bed.config / 'settings.json').chmod(0o600), ('配布物または利用者の設定の内容が変わった', 'ok', 'ok')),
    '設定を同じ中身で置き換え': (lambda bed: write(bed.config / 'settings.json', (bed.config / 'settings.json').read_bytes()), ('ok', 'ok', 'ok')),
    '設定をリンクに': (lambda bed: replace_with(bed.config / 'settings.json', lambda path: path.symlink_to(bed.home / 'more.cfg')), ('host-settings の reader を検査できない', 'ok', 'ok')),
    '設定をフォルダに': (lambda bed: replace_with(bed.config / 'settings.json', lambda path: path.mkdir()), ('host-settings の reader を検査できない', 'ok', 'ok')),
    '管理者の設定': (lambda bed: write(bed.managed / 'managed-settings.json', '{}'), ('配布物または利用者の設定の内容が変わった', 'ok', 'ok')),
    '管理者の設定の分割を足す': (lambda bed: write(bed.managed / 'managed-settings.d/20.json', '{}'), ('配布物または利用者の設定の内容が変わった', 'ok', 'ok')),
    '管理者の設定の分割を消す': (lambda bed: (bed.managed / 'managed-settings.d/10.json').unlink(), ('配布物または利用者の設定の内容が変わった', 'ok', 'ok')),
    '導入リンクの先': (swap_link, ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    '導入リンクを消す': (lambda bed: (bed.config / 'skills/link').unlink(), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    '導入リンクの対象の中身': (lambda bed: write(bed.base / 'linked/SKILL.md', 'x'), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    '導入リンクの対象に足す': (lambda bed: write(bed.base / 'linked/new.md', 'x'), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    '導入リンクの対象を消す': (lambda bed: shutil.rmtree(bed.base / 'linked'), ('host-settings の reader を検査できない', 'component の保持 reader を検査できない', 'ok')),
    'skill の本文': (lambda bed: write(bed.config / 'skills/s/SKILL.md', 'x'), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    'skill の本文の 1 バイト': (lambda bed: write(bed.config / 'skills/s/SKILL.md', (bed.config / 'skills/s/SKILL.md').read_bytes().replace(b's', b't', 1)), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    'skill を足す': (lambda bed: write(bed.config / 'skills/new/SKILL.md', 'x'), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    'skill を消す': (lambda bed: shutil.rmtree(bed.config / 'skills/s'), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    'skill を FIFO に': (lambda bed: replace_with(bed.config / 'skills/s/SKILL.md', os.mkfifo), ('host-settings の reader を検査できない', 'component の保持 reader を検査できない', 'ok')),
    'skill の権限を外す': (lambda bed: (bed.config / 'skills/s/SKILL.md').chmod(0), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    'command の本文': (lambda bed: write(bed.config / 'commands/d/e.md', 'x'), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    'agent を足す': (lambda bed: write(bed.config / 'agents/i.md', 'x'), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    '配布物の本文': (lambda bed: write(bed.plugin / 'skills/a/SKILL.md', 'x'), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    '配布物の hook': (lambda bed: write(bed.plugin / 'hooks/hooks.json', '{}'), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    '配布物を消す': (lambda bed: shutil.rmtree(bed.plugin), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    '導入した plugin の本文': (lambda bed: write(bed.config / 'plugins/cache/p/skills/q/SKILL.md', 'x'), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    '導入の一覧': (lambda bed: write(bed.config / 'plugins/installed_plugins.json', '{}'), ('配布物または利用者の設定の内容が変わった', 'ok', 'ok')),
    'marketplace の一覧': (lambda bed: write(bed.market / '.claude-plugin/marketplace.json', '{}'), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    'marketplace の元の本文': (lambda bed: write(bed.market / 'plugins/p/skills/q/SKILL.md', 'x'), ('控えた時から component の実体が変わった', 'component の保持 reader を検査できない', 'ok')),
    'Git の設定': (lambda bed: write(bed.home / '.gitconfig', '[user]\n\tname = y\n'), ('host-settings の reader を検査できない', 'ok', 'ok')),
    'Git の include の先': (lambda bed: write(bed.home / 'more.cfg', '[core]\n\tpager = less\n'), ('host-settings の reader を検査できない', 'ok', 'ok')),
    'Git の include の先を消す': (lambda bed: (bed.home / 'more.cfg').unlink(), ('host-settings の reader を検査できない', 'ok', 'ok')),
    '監視しないファイル': (lambda bed: write(bed.home / 'unrelated', 'x'), ('ok', 'ok', 'ok')),
    '保持した配布物の写し': (lambda bed: write(bed.state.parent / 'plugin/skills/a/SKILL.md', 'x'), ('host-settings の reader を検査できない', 'ok', 'ok')),
}
# 控える前の環境の違い: 名前 → (変え方, 旧版の 3 つの呼び出しの結果)。
PREPARED = {
    'hook を止める設定': (set_settings(disableAllHooks=True), ('hooks-disabled', 'ok', 'ok')),
    '設定の env の置き換え': (set_settings(env={'CLAUDE_CONFIG_DIR': '/x'}), ('host-settings', 'ok', 'ok')),
    '設定が JSON でない': (lambda bed: write(bed.config / 'settings.json', '{'), ('host-settings', 'ok', 'ok')),
    '設定の名前の重複': (lambda bed: write(bed.config / 'settings.json', '{"a": 1, "a": 2}'), ('host-settings', 'ok', 'ok')),
    '設定が列': (lambda bed: write(bed.config / 'settings.json', '[]'), ('host-settings', 'ok', 'ok')),
    '設定が無い': (lambda bed: (bed.config / 'settings.json').unlink(), ('ok', 'ok', 'ok')),
    '設定に印と単独のサロゲート': (set_settings(skillOverrides={MARK: 'on', 'é\ud800': 'off'}, n=[1.5, -0.0, 10 ** 25, None, True]), ('ok', 'ok', 'ok')),
    '管理者の設定が壊れている': (lambda bed: write(bed.managed / 'managed-settings.d/10.json', '{'), ('host-settings', 'ok', 'ok')),
    '読めない文字の skill': (lambda bed: write(bed.config / 'skills/s/SKILL.md', b'\xff\x00'), ('ok', 'ok', 'ok')),
}


def tree_marks(base):
    """フォルダの下の、名前・種類・権限・実体・リンクの先・中身。場面の作り方が、実際に何かを変えたかを見る。"""
    found = set()
    for folder, folders, files in os.walk(base):
        for name in (*folders, *files):
            path = Path(folder, name)
            info = path.lstat()
            body = os.readlink(path) if path.is_symlink() else hex_of(path.read_bytes()) if path.is_file() and info.st_mode & 0o400 else ''
            found.add((str(path), info.st_mode, info.st_ino, info.st_mtime_ns, body))
    return found


def changed_tree(bed, change, name):
    before = tree_marks(bed.base)
    change(bed)
    if tree_marks(bed.base) == before:
        raise Mismatch(f'組 E の場面が、環境を何も変えていない: {name}')


def scene_results(checker, scene):
    """環境の場面 1 つ。控えを作り、変え、2 つの側に流す。プロセスは、どちらの側も 1 つずつ。"""
    index, name, prepare, change, extra = scene
    bed = Bed(checker, f'scene-{index}', prepare and (lambda bed: changed_tree(bed, prepare, name)))
    if change:
        changed_tree(bed, change, name)
    return checker.pairs(bed.rows(), {**bed.env, **extra(bed)}, workers=1)


def judge_scene(checker, name, found, wanted):
    results = []
    for row, old, new in found:
        checker.judge('E', row, old, new)
        results.append('ok' if 'ok' in old else ': '.join([old['error'][0], text(old['error'][1])]).removeprefix('Stop: '))
    # `load_state` の 2 行は、どの場面でも通る(環境は見ないため)。
    if results[:2] != ['ok', 'ok'] or tuple(results[2:]) != wanted:
        raise Mismatch(f'組 E の場面の、旧版の結果が違う: {name}: {results}(期待 {wanted})')


def group_e(checker, bed):
    normal = checker.compare('E', bed.rows(ops=STATE_OPS[1:]), bed.env)
    normal = [outcome_of(old) for _, old, _ in normal]
    if any('ok' not in reply for reply in normal):
        raise Mismatch('組 E の元の控えが、旧版で通らない')
    checker.compare('E', list(premise_rows(bed)), bed.env)
    outside_cases(checker, bed, normal)
    nothing = lambda bed: {}
    scenes = [(name, None, None, extra, wanted) for name, (extra, wanted) in ENVIRONMENTS.items()]
    scenes += [(name, None, change, nothing, wanted) for name, (change, wanted) in CHANGES.items()]
    scenes += [(name, prepare, None, nothing, wanted) for name, (prepare, wanted) in PREPARED.items()]
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        results = pool.map(lambda item: scene_results(checker, (item[0], *item[1][:4])), enumerate(scenes))
        for (name, *_, wanted), found in zip(scenes, results):
            judge_scene(checker, name, found, wanted)
    if checker.excluded != EXCLUDED_CASES:
        raise Mismatch(f'比較の前提の外の件数が違う: {dict(checker.excluded)}')


# ---------------------------------------------------------------- 組 F

def fixed_tables(source):
    """旧版の `verified_*` の中の対応表(`fixed`)の、元の文の列。"""
    tables = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.FunctionDef) and node.name in STATE_OPS:
            tables[node.name] = [ast.literal_eval(item.value) for item in ast.walk(node) if isinstance(item, ast.Assign) and getattr(item.targets[0], 'id', None) == 'fixed']
    host, components = tables['verified_host_settings'], tables['verified_components']
    if (len(host), len(components), len(tables['verified_component_digest'])) != (1, 1, 0) or (len(host[0]), len(components[0])) != (18, 3):
        raise Mismatch('旧版の対応表の形が違う')
    return host[0], components[0]


REASON_OPS = {'verified_host_settings': ('read_host_settings', 'host_settings_reason'), 'verified_components': ('read_components', 'components_reason'),
              'verified_component_digest': ('component_policy_digest', 'component_digest_reason')}


def reply_rows(bed, copy, detail, ops=REASON_OPS, entries=None):
    """旧版は `copy` を持つ控えで `verified_*` を、Rust は対応表の関数を呼ぶ行。"""
    state, sha = bed.variant(json.dumps({'version': 3, 'entries': entries or {}, 'host_settings': [], 'guard_sha256': hex_of(copy)}).encode(), copy)
    for op in ops:
        yield {**case(REASON_OPS[op][1], detail=points(detail)), 'legacy': case(op, state=value_out(str(state)), expected=value_out(sha), depth=3)}


def raising(expression):
    return ''.join(f'def {name}(state, expected):\n    raise {expression}\n' for name, _ in REASON_OPS.values()).encode()


def reason_rows(bed):
    host, components = fixed_tables(LEGACY.read_text(encoding='utf-8'))
    known = list(dict.fromkeys([*host, *components]))
    others = ['', ' ', 'x', MARK, '/home/x/' + MARK, 'Host-settings', 'host-settings ', ' host-settings', 'host-settings\n', 'é\ud800', 'component', 'host-config-path: x', known[0][:-1], known[0] + '。', 'reader', *{*host.values(), *components.values()} - {*known}]
    for detail in (*known, *sorted(others)):
        yield from reply_rows(bed, raising(f'RuntimeError({detail!a})'), detail)
    for expression, detail in (('KeyError("host-settings")', "'host-settings'"), ('OSError(2, "x", "/y")', "[Errno 2] x: '/y'"), ('ValueError()', ''), ('ValueError("host-settings", 1)', "('host-settings', 1)"), ('RecursionError("hooks-disabled")', 'hooks-disabled'),
                               ('type("Stop", (Exception,), {})("host-settings")', 'host-settings'), ('RuntimeError("x") from ValueError("host-settings")', 'x')):
        yield from reply_rows(bed, raising(expression), detail)
    for copy in (b'', b'read_host_settings = read_components = component_policy_digest = 1\n', b'(', b'raise ValueError("host-settings-x")\n', b'\x00', b'\xff'):
        yield from reply_rows(bed, copy, 'reader')


def shape_rows(bed):
    """reader の戻りの形の確かめと、`held_directories`。旧版は値を返すコピー、Rust は `checked_components`。"""
    good = {'key': 'component:plugin:/r/a', 'kind': 'plugin', 'root': '/r', 'relative': 'a', 'path': '/r/a', 'raw': b'x\xff'}
    entries = {'component:plugin:/r': ['directory', 493], 'component:plugin:/r/d': ['directory'], 'component:plugin:/r//e/': ['directory'], 'component:plugin:/r/f': ['file'], 'component:plugin:/rx': ['directory'], 'component:plugin:/r/g': 'directory',
               'component:plugin:/r/h': [], 'component:plugin:/r/i': None, 'component:plugin:/r/k': ['x', 'directory'], 'component:plugin:/r/l': ['file', 'x', 'directory'], 'component:plugin:/r/\ud800': ['directory'], 'component:plugin:/': ['directory'], 'component:personal-skill:/r/z': ['directory'], 'plugin/d': ['directory'], 'component:plugin:/r/j': [['directory']]}
    second = dict(good, key='component:plugin:/r/b', relative='b')
    results = [None, {}, 'x', 1, [], [good], [good, good], [good, second], [good, dict(second, kind='personal-skill', key='component:personal-skill:x')], [1], [None], [{}], [good, 1], [dict(good, x=1)], [{**good, 1: 2}]]
    results += [[{key: value for key, value in good.items() if key != name}] for name in good]
    results += [[dict(good, **{name: value})] for name in good for value in (None, 1, b'x', 'x', '', [], {}, True)]
    results += [[dict(good, kind=kind, key=f'component:{kind}:x')] for kind in ('personal-skill', 'enterprise-skill', 'personal-command', 'enterprise-command', 'personal-agent', 'enterprise-agent', 'marketplace-manifest', 'personal', 'Plugin', '')]
    results += [[dict(good, **{name: value})] for name in ('source', 'plugin', 'entry') for value in (None, 'x', '', {'a': [1]}, [None], 1, True, 1.5, b'x')]
    results += [[dict(good, root=root)] for root in ('r', '/', '//r', '/r/', '/rx', '/r/d', '')] + [[dict(good, path=path)] for path in ('r', '/', '//')] + [[dict(good, key=key)] for key in ('component:plugin:', 'component:plugin', 'Component:plugin:/r')]
    for result in results:
        for held in (entries, {}):
            copy = b'def read_components(state, expected): return ' + ascii(result).encode() + b'\n'
            row, = reply_rows(bed, copy, '', ('verified_components',), held)
            yield {**row, **case('checked_components', result=value_out(result), entries=value_out(held))}


def group_f(checker, bed):
    checker.compare('F(対応表)', list(reason_rows(bed)), bed.env)
    checker.compare('F(戻りの形)', list(shape_rows(bed)), bed.env)


# ---------------------------------------------------------------- 全体

# 組ごとの件数(組 C は `--scale` に比べて増える)。組 D は、旧版で測った境目で決まる。
EXPECTED_COUNTS = {'A': 120, 'B': 6313, 'D': 2144, 'E': 1081, 'F(対応表)': 156, 'F(戻りの形)': 238}


def check_counts(counts, scale):
    expected = {**EXPECTED_COUNTS, 'C': len(MAKERS) * BLOCK * BLOCKS * scale}
    if dict(counts) != expected:
        raise Mismatch(f'組ごとの件数が、固定した値と違う: {dict(counts)}(期待 {expected})')


def main(argv=None):
    parser = argparse.ArgumentParser(description='R4H-3 の関数の比較')
    parser.add_argument('--fixture')
    parser.add_argument('--record', action='store_true', help='旧テストの入力(組 A)を記録し直す。手元だけで使う')
    parser.add_argument('--seed', type=int, default=SEED)
    parser.add_argument('--scale', type=int, default=1)
    options = parser.parse_args(argv)
    if options.scale < 1:
        parser.error('--scale は 1 以上')
    sys.stdout.reconfigure(encoding='utf-8', errors='backslashreplace', line_buffering=True)
    # 止められたときも、一時フォルダを片付ける。
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    # 場面のファイルの権限を、呼び出し元の設定で変えない。
    os.umask(0o022)
    started = time.monotonic()
    python_requirements()
    legacy_requirements()
    if options.record:
        print(f'記録した件数: {record_cases()}')
        return 0
    fixture = fixture_path(options.fixture or '')
    module = driver.load_legacy(LEGACY)
    # 親のフォルダのリンクを通らない実パスにする(旧版は、途中のリンクを拒む)。
    work = Path(tempfile.mkdtemp(prefix='r4h3-')).resolve()
    try:
        checker = Checker(fixture, work)
        bed = Bed(checker, 'bed')
        for name, group in (('A', lambda: group_a(checker)), ('B', lambda: group_b(checker, module)), ('D', lambda: group_d(checker, bed)), ('E', lambda: group_e(checker, bed)), ('F', lambda: group_f(checker, bed)),
                            ('C', lambda: group_c(checker, options.seed, options.scale))):
            before = time.monotonic()
            group()
            print(f'組 {name}: {sum(count for key, count in checker.counts.items() if key[0] == name)} 件一致 / {time.monotonic() - before:.1f} 秒')
        for op, kinds in sorted((op, kinds) for (group, op), kinds in checker.kinds.items() if group == 'C'):
            print(f'組 C の {op}: ' + '・'.join(f'{kind} {count}' for kind, count in sorted(kinds.items())))
        check_raises(checker.lines, raise_sites(LEGACY.read_text(encoding='utf-8')))
        check_floors(checker, options.scale)
        check_counts(checker.counts, options.scale)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print('組ごとの件数: ' + '・'.join(f'{name} {count}' for name, count in sorted(checker.counts.items())))
    print('比較の前提の外: ' + '・'.join(f'{reason} {count}' for reason, count in checker.excluded.items()))
    print(f'種 {options.seed}・倍率 {options.scale}・合計 {sum(checker.counts.values())} 件・不一致 0・{time.monotonic() - started:.1f} 秒')
    print('R4H-3(部品): 合格')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (Mismatch, ValueError) as error:
        print(f'R4H-3(部品): 不合格: {error}', file=sys.stderr)
        sys.exit(1)
