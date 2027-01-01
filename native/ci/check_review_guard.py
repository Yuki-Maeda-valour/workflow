#!/usr/bin/env python3
"""R4V(#590・#591・#592)の比較器。旧版 `review-guard.py` と、検査専用の入口 `review_guard_contract` を比べる。

使い方(リポジトリ直下。本家の CPython 3.10.11・root 以外・git・GNU の grep・bash・C コンパイラ cc。
Linux では、旧版の `run-checks` が使う pidfd のある 3.10.11 が要る。uv の 3.10.11 には無い):
  python3 -B native/ci/check_review_guard.py --fixture <review_guard_contract の絶対パス>
合格は、最後の行が `R4V: 合格` で終了 0 のときだけ。
Mac の CI は、実行ファイルの種類(thin = CPU ごと・universal = Mac 共通)で分けて流す(割り当ては、場面のファイルの `PARTS`):
  --part thin|universal   終了 0 で、最後の行は `R4V: 合格(thin の分だけ。残り <n> 件は universal のジョブ)` の形。2 つのジョブの両方がそろって全件になる。
                          比較器自身の検査(selftest.py)は thin だけが流す。一覧と件数の確かめは、どの回でも流す
  1 種類を何本に分けるかは、下の表 `PART_SPLITS` だけで決める。2 本以上にすると、`--part` の名前は thin-1・thin-2 の形になる

絞り込み(合格の判定はしない。不一致が無ければ終了 2):
  --groups A,B    群で絞る
  --only <文字>   名前に含む件だけ(コンマで区切って複数。`=名前` は完全一致)
  --legacy-pair   Rust の代わりに旧版を 2 回流して比べる(比較器の自分の確かめ)
控えの作り直し(人が差を読んでから commit する): --write-expected(旧版の固定の期待。`--fixture` は要らない)

場面は `review_guard_fixtures/r4v<番号>_cases.py` にある。単位ごとの件数は、それぞれの `EXPECTED_COUNTS` に固定する。
"""
import argparse
import collections
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import platform
import queue
import re
import signal
import subprocess
import sys
import sysconfig
import time
import unittest

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / 'review_guard_fixtures'
sys.path.insert(0, str(FIXTURES))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import stages  # noqa: E402

import args_cases  # noqa: E402
import harness  # noqa: E402
import r4v1_cases  # noqa: E402
import r4v2_cases  # noqa: E402
import r4v3_cases  # noqa: E402
import repos  # noqa: E402

UNITS = {'r4v1': r4v1_cases, 'r4v2': r4v2_cases, 'r4v3': r4v3_cases}
GROUPS = tuple('ABCDEFGHIJ')
EXPECTED = FIXTURES / 'expected'
LINES = FIXTURES / 'lines.json'
FIELDS = FIXTURES / 'fields.json'
TRACEBACKS = FIXTURES / 'tracebacks.json'
STDLIB = HERE / 'r4h_fixtures/stdlib.json'
# 内側の上限。Intel Mac の実測(run 52163656135)で遅い方の thin が 1,521 秒。その 1.5 倍の約 38 分(2,282 秒)より長い 40 分にした。
INNER_TIMEOUT = 40 * 60
LIMIT_ENV = 'R4V_COMPARISON_TIMEOUT'
PART_KINDS = ('thin', 'universal')  # 流す実行ファイルの種類(CPU ごと・Mac 共通)
# 1 種類の件を何本(何個のジョブ)に分けるか。数はこの表だけに書く(CI の `check_workflow.py` と `build.py` も、ここを読む。数を変えたら
# `native.yml` の行も合わせる)。Intel Mac の thin 2 本・universal 3 本は、2026-12-28 の管理担当の決定。1 なら名前は `thin`、2 以上なら `thin-1`〜`thin-<数>`。
# 行は CPU で選ぶ。Linux の x86_64 でも、Intel Mac の分け方を試せる。
PART_SPLITS = {'x86_64': {'thin': 2, 'universal': 3}, 'arm64': {'thin': 1, 'universal': 1}}
CPU = {'aarch64': 'arm64'}.get(platform.machine(), platform.machine())
SELF_CHECK_KIND = 'thin'         # 比較器自身の検査を流す種類(ほかの時間を短くするため、この種類の 1 本目だけで流す)
SHARED_GROUPS = ('A', 'B', 'J')  # 両方の種類で流すと決めた群


# ---------------------------------------------------------------- 前提

def requirements(*, version=None, implementation=None, euid=None, pidfd=None):
    version = tuple(sys.version_info[:3]) if version is None else version
    implementation = sys.implementation.name if implementation is None else implementation
    if (os.geteuid() if euid is None else euid) == 0:
        raise ValueError('R4V の比較は root 以外で実行してください')
    if implementation != 'cpython' or tuple(version) != (3, 10, 11):
        raise ValueError('R4V の比較は本家の CPython 3.10.11 で実行してください')
    if pidfd is None:
        pidfd = hasattr(os, 'pidfd_open') and hasattr(signal, 'pidfd_send_signal')
    if harness.IS_LINUX and not pidfd:
        # 旧版の `run-checks` が pidfd を使う。uv の 3.10.11 には無い(作り方は docs/testing.md の「R4Qの比較」)。
        raise ValueError('R4V の比較は pidfd のある CPython 3.10.11 で実行してください')
    folder = Path(sysconfig.get_paths()['stdlib'])
    for name, value in json.loads(STDLIB.read_text(encoding='utf-8'))['files'].items():
        if hashlib.sha256((folder / name).read_bytes()).hexdigest() != value:
            raise ValueError(f'標準ライブラリが本家の 3.10.11 と違う: {name}')
    if hashlib.sha256(harness.LEGACY.read_bytes()).hexdigest() != harness.LEGACY_SHA256:
        raise ValueError('旧版 review-guard.py の SHA-256 が違う')


def fixture_path(value):
    path = Path(value)
    if not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError('--fixture は、今回ビルドした review_guard_contract の絶対パスで指定してください')
    return path


# ---------------------------------------------------------------- 場面と固定の一覧

def load_units(machine=None):
    """(単位の名前, 場面) の一覧。Mac だけの期待は、この機種の形に替える。名前の重なりは止める。"""
    out = [(unit, case.on(machine or harness.MACHINE)) for unit, module in UNITS.items() for case in module.cases()]
    names = [case.name for _, case in out]
    double = [name for name, count in collections.Counter(names).items() if count > 1]
    if double:
        raise AssertionError(f'場面の名前が重なっている: {double[:5]}')
    for _, case in out:
        if case.group not in GROUPS or not case.steps:
            raise AssertionError(f'群か起動の無い場面: {case.name}')
    return out


def load_expected():
    out = {}
    for unit in UNITS:
        path = EXPECTED / (unit + '.json')
        if path.exists():
            out.update(json.loads(path.read_text(encoding='utf-8')))
    return out


def check_tracebacks(units):
    """捕まえない例外の呼出履歴を認める件の一覧(R4V-1 の単位の判断。2026-12-27)。"""
    actual = {case.name: step.traceback for _, case in units for step in case.steps if step.traceback}
    wanted = json.loads(TRACEBACKS.read_text(encoding='utf-8'))
    if actual != wanted:
        raise AssertionError(f'呼出履歴を認める件が、固定の一覧と違う: 余分 {sorted(set(actual) - set(wanted))[:5]}・不足 {sorted(set(wanted) - set(actual))[:5]}')
    return len(actual)


def check_awaiting(units, machine):
    """部品の修正待ちの差は、名前の一覧にある件だけ。Mac では両版とも止まるので、1 件も無い。"""
    wanted = set(r4v1_cases.AWAITING_S3D_FIX) if machine == 'linux' else set()
    actual = {case.name for _, case in units for step in case.steps if step.check == 'awaiting'}
    if actual != wanted:
        raise AssertionError(f'部品の修正待ちの件が、AWAITING_S3D_FIX と違う: {sorted(actual ^ wanted)}')
    return len(actual)


def check_mac_only(units):
    """Mac だけの期待を持つ件は、名前の一覧にある件だけ。"""
    actual = {case.name for _, case in units if case.mac is not None}
    wanted = set(r4v1_cases.MAC_ONLY) | r4v3_cases.MAC_ONLY
    if actual != wanted:
        raise AssertionError(f'Mac だけの期待を持つ件が、MAC_ONLY と違う: {sorted(actual ^ wanted)}')
    marked = {case.name for machine in ('linux', 'mac') for _, case in load_units(machine) for step in case.steps if step.encoding_line is not None}
    if marked != r4v3_cases.MAC_ONLY or any(step.encoding_line is not None for _, case in load_units('linux') for step in case.steps):
        raise AssertionError(f'少なく伏せる差を認める件が、一覧と違う: {sorted(marked)}')
    return len(actual)


def guard_lines():
    """旧版の 1〜950 行の `raise GuardError` の行。"""
    lines = harness.LEGACY.read_text(encoding='utf-8').split('\n')[:950]
    return [index + 1 for index, line in enumerate(lines) if re.search(r'\braise GuardError\(', line)]


def check_lines(expected):
    """群 D の行の一覧: 1〜950 行の 81 個の全部に、止まった場面か、到達できない理由がある。"""
    table = json.loads(LINES.read_text(encoding='utf-8'))
    lines = guard_lines()
    if len(lines) != 81 or sorted(int(key) for key in table['guard']) != lines:
        raise AssertionError('止まる行の一覧が、旧版の 81 行と違う')
    unreachable = 0
    for key, value in table['guard'].items():
        if 'unreachable' in value:
            if value.get('cases') or not value['unreachable']:
                raise AssertionError(f'{key} 行: 到達できない理由と場面の両方がある')
            unreachable += 1
            continue
        for name in value['cases']:
            if not any(item['line'] == int(key) and item['type'] == 'GuardError' and item['exit'] == 2 for item in expected.get(name, ())):
                raise AssertionError(f'{key} 行: 場面 {name} が、この行で止まっていない')
        if not value['cases']:
            raise AssertionError(f'{key} 行: 場面が無い')
    hit = {str(item['line']) for steps in expected.values() for item in steps if item['type'] == 'GuardError' and item['line'] and item['line'] <= 950}
    missing = {key for key, value in table['guard'].items() if 'unreachable' in value} & hit
    if missing:
        raise AssertionError(f'到達できないと書いた行に、場面が届いた: {sorted(missing)}')
    for key, names in table['other'].items():
        for name in names:
            if not any(item['type'] == key for item in expected.get(name, ())) or not names:
                raise AssertionError(f'{key}: 場面 {name} が、この型で main へ届いていない')
    return len(lines) - unreachable, unreachable


def check_fields(expected):
    """`observation` の 17 欄のそれぞれに、その欄が変わる場面がある。作れない欄は理由を書く。"""
    table = json.loads(FIELDS.read_text(encoding='utf-8'))
    source = harness.LEGACY.read_text(encoding='utf-8')
    block = source[source.index('def observation('):source.index('def binding(')]
    keys = re.findall(r'"([a-z0-9_]+)"', block)
    if len(keys) != 17 or sorted(keys) != sorted(table):
        raise AssertionError('observation の欄の一覧が、旧版の 17 欄と違う')
    for key, value in table.items():
        if 'impossible' in value:
            if any(key in item['fields'] for steps in expected.values() for item in steps):
                raise AssertionError(f'{key}: 作れないと書いた欄が、場面で変わった')
            continue
        for name in value['cases']:
            if not any(key in item['fields'] for item in expected.get(name, ())):
                raise AssertionError(f'{key}: 場面 {name} で、この欄が変わっていない')
        if not value['cases']:
            raise AssertionError(f'{key}: 場面が無い')
    return len(keys)


def batch_cases():
    """群 A のまとめて流す分: (名前, argv, COLUMNS, 最適化)。"""
    normal = [(name, argv, columns, False) for name, argv, columns in args_cases.cases()]
    return normal + [(name.replace('A-', 'A-O2-', 1), argv, columns, True) for name, argv, columns, _ in normal
                     if name.startswith('A-help-') and columns in (None, '40') or name.startswith('A-top-')]


def counts_of(units, machine):
    """単位ごと・群ごとの、流す件数。"""
    out = {unit: collections.Counter() for unit in UNITS}
    for unit, case in units:
        if machine == 'linux' or not case.linux_only:
            out[unit][case.group] += 1
    out['r4v1']['A'] += len(batch_cases())
    return {unit: dict(sorted(counter.items())) for unit, counter in out.items()}


def expected_counts(machine):
    return {unit: dict(sorted(module.EXPECTED_COUNTS[machine].items())) for unit, module in UNITS.items()}


def check_counts(actual, machine):
    if not any(sum(groups.values()) for groups in actual.values()):
        raise AssertionError('比べた場面が 0 件')
    if actual != expected_counts(machine):
        raise AssertionError(f'場面の件数が、固定の値と違う({machine}): 実際 {actual}・固定 {expected_counts(machine)}')


# ---------------------------------------------------------------- Mac のジョブへの分け方

def part_names(kind=None):
    """この CPU の、1 種類(省けば全部の種類)の part の名前。"""
    if any(set(row) != set(PART_KINDS) or any(type(number) is not int or number < 1 for number in row.values()) for row in PART_SPLITS.values()):
        raise AssertionError(f'PART_SPLITS の種類か数が正しくない: {PART_SPLITS}')
    if CPU not in PART_SPLITS:
        raise AssertionError(f'PART_SPLITS に無い CPU: {CPU}')
    return [name if total == 1 else f'{name}-{number + 1}' for name in PART_KINDS if kind in (None, name)
            for total in (PART_SPLITS[CPU][name],) for number in range(total)]


def self_check_part():
    return part_names(SELF_CHECK_KIND)[0]


def split_number(kind, name, total):
    """件が何本目に入るか(0 から)。種類と件の名前だけで決めるので、場面を足しても、ほかの件の行き先は変わらない。

    自己検査を流す 1 本目は、その分だけ長くなる。時間をならすため、1 本目の 4 件に 1 件ほどを 2 本目へ回す。"""
    rest, number = divmod(int(hashlib.sha256(name.encode('utf-8', 'surrogateescape')).hexdigest(), 16), total)
    return 1 if kind == SELF_CHECK_KIND and total > 1 and number == 0 and rest % 4 == 0 else number


def part_of(unit, group, name):
    module = UNITS.get(unit)
    if module is None or group not in module.PARTS:
        raise AssertionError(f'分け方の表に無い単位か群: {unit} の {group}({name})')
    value = module.PART_OVERRIDES.get(name, module.PARTS[group])
    if value not in (*PART_KINDS, 'both'):
        raise AssertionError(f'知らない分け方: {unit} の {group}({name}): {value!r}')
    return value


def in_part(unit, group, name, part):
    if part is None:
        return True
    if part not in part_names():
        raise AssertionError(f'知らない part: {part}(この CPU では {"・".join(part_names())})')
    kind = part.split('-')[0]
    names = part_names(kind)
    return part_of(unit, group, name) in (kind, 'both') and names[split_number(kind, name, len(names))] == part


def everything(units, machine):
    """(単位, 群, 名前) の全件。まとめて流す引数も数える。"""
    return ([(unit, case.group, case.name) for unit, case in units if machine == 'linux' or not case.linux_only]
            + [('r4v1', 'A', item[0]) for item in batch_cases()])


def succeeding(case, expected):
    """この件で、Rust がふつうに成功するコマンド(旧版と全部を比べて一致する、終了 0 の start・take・seal)。"""
    out = set()
    for step, item in zip(case.steps, expected.get(case.name, ())):
        if step.check != 'same' or step.new_by != 'new' or item['exit'] != 0 or not item['out']:
            continue
        if item['out'][0].startswith('START_SHA256='):
            out.add('start')
        elif item['out'][0].startswith('STATE='):
            out.add('take' if 'state' in item['made'] else 'seal')
    return out


def check_parts(units, machine, expected):
    """1 種類の中の本は、重なりが無く、合わせるとその種類の全件になる。2 つの種類を合わせると全件と同じで、重なりは決めた群だけ。
    どの本にも、3 コマンドがふつうに成功する件がある。"""
    names = {name for _, _, name in everything(units, 'linux')}
    for unit, module in UNITS.items():
        if set(module.PARTS) != set(module.EXPECTED_COUNTS[machine]):
            raise AssertionError(f'{unit}: 分け方の表の群が、場面の群と違う: {sorted(set(module.PARTS) ^ set(module.EXPECTED_COUNTS[machine]))}')
        if set(module.PART_OVERRIDES) - names:
            raise AssertionError(f'{unit}: 分け方の上書きに、無い件の名前がある: {sorted(set(module.PART_OVERRIDES) - names)[:3]}')
    items = everything(units, machine)
    picked = {part: [item for item in items if in_part(*item, part)] for part in part_names()}
    kinds = {}
    for kind in PART_KINDS:
        names = part_names(kind)
        kinds[kind] = [item for part in names for item in picked[part]]
        double = [item for item, number in collections.Counter(kinds[kind]).items() if number > 1]
        if double:
            raise AssertionError(f'{kind} の中で、同じ件を 2 回流す: {double[:3]}')
        wrong = set(kinds[kind]) ^ {item for item in items if part_of(*item) in (kind, 'both')}
        if wrong:
            raise AssertionError(f'{kind} の本を合わせても、この種類の全件と同じにならない: {sorted(wrong)[:3]}')
        for number, part in enumerate(names):
            moved = [item for item in picked[part] if split_number(kind, item[2], len(names)) != number]
            if moved:
                raise AssertionError(f'{part}: 名前で決まる本と違う本に入っている: {moved[:3]}')
    if set().union(*kinds.values()) != set(items):
        raise AssertionError('全部の part を合わせても、全件にならない')
    both = set(kinds['thin']) & set(kinds['universal'])
    if both != {item for item in items if item[1] in SHARED_GROUPS}:
        raise AssertionError(f'両方で流す件が、決めた群と違う: {sorted(both ^ {item for item in items if item[1] in SHARED_GROUPS})[:3]}')
    for part in picked:
        done = set().union(*(succeeding(case, expected) for unit, case in units if in_part(unit, case.group, case.name, part) and (machine == 'linux' or not case.linux_only)))
        if done != {'start', 'take', 'seal'}:
            raise AssertionError(f'{part}: ふつうに成功する件が無いコマンドがある: {sorted({"start", "take", "seal"} - done)}')
    for kind in PART_KINDS:
        actual = dict(collections.Counter(unit for unit, _, _ in kinds[kind]))
        wanted = {unit: module.EXPECTED_PART_COUNTS[machine][kind] for unit, module in UNITS.items()}
        if actual != wanted:
            raise AssertionError(f'{kind} の件数が、固定の値と違う({machine}): 実際 {actual}・固定 {wanted}')
    return {part: len(items) for part, items in picked.items()}


def part_sizes(units, machine):
    """この CPU の全部の本の件数の 1 行。偏りに気づくための記録で、合否には使わない。"""
    scenes = [(unit, case.group, case.name) for unit, case in units if machine == 'linux' or not case.linux_only]
    arguments = [('r4v1', 'A', item[0]) for item in batch_cases()]
    shown = []
    for part in part_names():
        numbers = [sum(in_part(*item, part) for item in items) for items in (scenes, arguments)]
        shown.append(f'{part} {sum(numbers)}(場面 {numbers[0]} + 引数 {numbers[1]})')
    return f'R4V: 本ごとの件数({CPU}・{machine}): ' + '・'.join(shown)


def group_numbers(items):
    numbers = collections.Counter(group for _, group, _ in items)
    return '・'.join(f'{group} {numbers[group]}' for group in GROUPS if numbers[group]) or 'なし'


def check_not_run(not_run, units):
    """未実施は、Mac の、UTF-8 でない名前の場面だけ。Linux では認めない。"""
    if not_run and sys.platform != 'darwin':
        raise AssertionError(f'Mac でないのに未実施がある: {not_run[:3]}')
    allowed = {case.name for _, case in units if case.odd_names}
    outside = sorted(name for name, _ in not_run if name not in allowed)
    if outside:
        raise AssertionError(f'未実施の一覧の外の未実施: {outside}')


# ---------------------------------------------------------------- 実行

def legacy_batch(cases, optimized):
    env = {'PATH': harness.tool_path(), 'LC_ALL': 'C.UTF-8'}
    if optimized:
        env['PYTHONOPTIMIZE'] = '2'
    done = subprocess.run([harness.PY, '-B', str(FIXTURES / 'args_batch.py'), str(harness.LEGACY)], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True,
                          input=json.dumps([{'argv': argv, 'columns': columns} for _, argv, columns, _ in cases]).encode())
    return json.loads(done.stdout)


def run_argument(item, wanted, fixture):
    """1 件の引数を Rust で流し、旧版のまとめた結果と比べる。戻り値は不一致の文(無ければ None)。"""
    name, argv, columns, optimized = item
    env = {'PATH': harness.tool_path(), 'LC_ALL': 'C.UTF-8', 'R4V_CONTRACT_ARGS': '1'}
    if columns is not None:
        env['COLUMNS'] = columns
    if optimized:
        env['PYTHONOPTIMIZE'] = '2'
    done = subprocess.run([str(fixture), *[os.fsencode(a) for a in argv]], env={os.fsencode(k): os.fsencode(v) for k, v in env.items()}, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd='/', timeout=60)
    old = (wanted['exit'], wanted['out'].encode('utf-8', 'surrogateescape'), wanted['err'].encode('utf-8', 'backslashreplace'))
    new = (done.returncode, done.stdout, done.stderr)
    return None if old == new else f'旧 {old!r:.500} / Rust {new!r:.500}'


def run_arguments(cases, fixture, jobs, deadline):
    failures, done = [], 0
    wanted = []
    for optimized in (False, True):
        part = [item for item in cases if item[3] == optimized]
        if part:
            results = legacy_batch(part, optimized)
            if len(results) != len(part):
                raise AssertionError('まとめて流した旧版の結果の数が違う')
            wanted += list(zip(part, results))
    if fixture is None:
        return len(wanted), []
    with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
        for (item, _), problem in zip(wanted, pool.map(lambda pair: run_argument(pair[0], pair[1], fixture), wanted)):
            done += 1
            if problem:
                failures.append((item[0], problem))
                print(f'R4V: 不一致: {item[0]}: {problem}')
            if time.monotonic() > deadline:
                pool.shutdown(wait=False, cancel_futures=True)
                print(f'R4V: 途中の群: A のまとめて流す引数 {done}/{len(wanted)} 件(ほかの群は始めていない)', flush=True)
                raise AssertionError('比較器の内側の上限を超えた')
    return done, failures


class Progress:
    """群ごとの、終わった件数と時間(各件の秒の和)。"""

    def __init__(self, cases):
        self.total = collections.Counter(case.group for case in cases)
        self.done, self.seconds = collections.Counter(), collections.Counter()
        self.running = {}  # 途中の件の名前 → 始めた時刻
        self.started = time.monotonic()

    def finish(self, case, seconds):
        self.done[case.group] += 1
        self.seconds[case.group] += seconds
        if self.done[case.group] == self.total[case.group]:
            print(f'R4V: 群 {case.group} を流し終えた: {self.total[case.group]} 件・{self.seconds[case.group]:.1f} 秒(各件の秒の和)・始めてから {time.monotonic() - self.started:.1f} 秒')

    def groups(self):
        return '・'.join(f'{group} {self.seconds[group]:.1f}' for group in GROUPS if self.done[group])

    def report(self, failures, not_run):
        """上限に当たったときの途中経過。途中の件が終わるのを待たずに出す。"""
        now, running = time.monotonic(), sorted(self.running.items(), key=lambda item: item[1])
        full = [group for group in GROUPS if self.total[group] and self.done[group] == self.total[group]]
        print(f'R4V: 上限に当たった。終わった件 {sum(self.done.values())}/{sum(self.total.values())}・不一致 {len(failures)} 件(上に出した)・未実施 {len(not_run)} 件')
        print('R4V: 流し終えた群: ' + ('・'.join(f'{group} {self.total[group]} 件' for group in full) or 'なし'))
        print('R4V: 途中の群: ' + ('・'.join(f'{group} {self.done[group]}/{self.total[group]} 件' for group in GROUPS if self.total[group] and group not in full) or 'なし'))
        print('R4V: 途中の件: ' + ('・'.join(f'{name}({now - begun:.1f} 秒)' for name, begun in running) or 'なし'))
        print(f'R4V: 群ごとの時間(各件の秒の和。終わった件だけ): {self.groups() or "なし"}', flush=True)


def run_all(cases, fixture, jobs, deadline, *, record=None, stats=None, base=None, progress=None, label='不一致'):
    """戻り値: (終わった名前と秒, 不一致, 未実施)。不一致は、見つけたときに 1 件 1 行で出す。"""
    expected = load_expected()
    done, failures, not_run = [], [], []
    progress = progress or Progress(cases)
    with harness.temporary_base() as folder:
        root = Path(os.path.realpath(base or folder))
        tools = harness.Tools(root)
        slots = queue.Queue()
        for number in range(jobs):
            slots.put(harness.Slot(root, number, tools, repos.templates()))

        def one(case):
            slot = slots.get()
            begun = progress.running[case.name] = time.monotonic()
            problem = skipped = None
            try:
                harness.run_case(case, slot, fixture, expected, record, stats)
            except harness.NotRun as error:
                skipped = str(error)
            except Exception as error:  # 場面の準備の失敗も、不一致として数える
                problem = str(error) if isinstance(error, harness.Mismatch) else f'{type(error).__name__}: {error}'
            finally:
                del progress.running[case.name]
                slots.put(slot)
            return time.monotonic() - begun, problem, skipped
        try:
            with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
                # 群の順に流す(途中で止まったときに、流し終えた群が分かるように)。
                pending = {pool.submit(one, case): case for case in sorted(cases, key=lambda case: GROUPS.index(case.group))}
                while pending:
                    finished, _ = concurrent.futures.wait(pending, timeout=max(0, deadline - time.monotonic()), return_when=concurrent.futures.FIRST_COMPLETED)
                    for future in finished:
                        case = pending.pop(future)
                        seconds, problem, skipped = future.result()
                        if problem is not None:
                            failures.append((case.name, problem))
                            print(f'R4V: {label}: {case.name}: {problem}')
                        elif skipped is not None:
                            not_run.append((case.name, skipped))
                        else:
                            done.append((case.name, seconds))
                        progress.finish(case, seconds)
                    if time.monotonic() > deadline:
                        for left in pending:
                            left.cancel()
                        progress.report(failures, not_run)
                        raise AssertionError('比較器の内側の上限を超えた')
        finally:
            # 書けないフォルダが残っていても、一時フォルダの片付けで落ちないようにする。
            for item in list(root.iterdir()):
                harness.remove(item)
    return done, failures, not_run


def self_checks():
    import selftest
    selftest.subject = sys.modules[__name__]
    result = unittest.TextTestRunner(stream=sys.stderr, verbosity=1).run(unittest.defaultTestLoader.loadTestsFromModule(selftest))
    if not result.wasSuccessful() or result.testsRun == 0 or result.skipped:
        raise AssertionError(f'比較器自身の検査が通らない(失敗 {len(result.failures)}・エラー {len(result.errors)}・飛ばした {len(result.skipped)}・件数 {result.testsRun})')
    return result.testsRun


def startup_checks(units, machine):
    """場面の一覧・固定の一覧・件数・分け方の確かめ。自己検査を流さない part でも、比べる前に必ず流す。"""
    expected = load_expected()
    names = {case.name for _, case in units}
    if set(expected) != names:
        raise AssertionError(f'固定の期待の件が、場面と違う: 余分 {sorted(set(expected) - names)[:3]}・不足 {sorted(names - set(expected))[:3]}')
    reached, unreachable = check_lines(expected)
    fields = check_fields(expected)
    tracebacks = check_tracebacks(units)
    awaiting = check_awaiting(units, machine)
    check_mac_only(units)
    part_totals = check_parts(units, machine, expected)
    counts = counts_of(units, machine)
    check_counts(counts, machine)
    summary = f'止まる行 80 のうち場面のある行 {reached}・到達できない行 {unreachable}・observation の欄 {fields}・呼出履歴を認める件 {tracebacks}'
    return counts, part_totals, awaiting, summary


def chosen(groups, names, group, name):
    """絞り込み。`names` の要素は、名前に含む文字か、`=<名前>`(完全一致)。"""
    return group in groups and (names is None or any(part[1:] == name if part.startswith('=') else part in name for part in names))


def write_expected(units, jobs, names, groups):
    record = {}
    selected = [case for _, case in units if chosen(groups, names, case.group, case.name)]
    if not selected:
        raise ValueError('選んだ件が 0 件なので、固定の期待を書かない')
    if not harness.IS_LINUX:
        raise ValueError('固定の期待は Linux で作る')
    _, failures, not_run = run_all(selected, None, jobs, time.monotonic() + INNER_TIMEOUT, record=record, label='旧版どうしの不一致')
    EXPECTED.mkdir(exist_ok=True)
    previous = load_expected() if names is not None or len(groups) < len(GROUPS) else {}
    previous.update(record)
    for unit in UNITS:
        own = {case.name: previous[case.name] for name, case in units if name == unit and case.name in previous}
        (EXPECTED / (unit + '.json')).write_text('{\n' + ',\n'.join(
            json.dumps(name, ensure_ascii=False) + ': ' + json.dumps(own[name], ensure_ascii=False, sort_keys=True) for name in sorted(own)) + '\n}\n', encoding='utf-8')
    print(f'R4V: 固定の期待を書いた: {len(record)} 件・旧版どうしの不一致 {len(failures)} 件・未実施 {len(not_run)} 件(合格の判定はしない)')
    return 1 if failures or not_run else 2


def print_races():
    """時点を決めない SIGINT の、種類ごとの回数(記録だけ。合否には使わない)。"""
    for name, counts in sorted(harness.RACES.items()):
        print(f'R4V: 時点を決めない SIGINT の結果: {name}: ' + ' / '.join(
            f'{label} ' + '・'.join(f'{kind} {number}' for kind, number in sorted(counts[side].items())) for side, label in (('old', '旧版'), ('new', 'Rust'))))


def print_mac_only(units, stats):
    """Mac だけの期待を持つ件の一覧。Mac では、両版の実測の全部も出す(期待を決め直せるように)。"""
    names = sorted(case.name for _, case in units if case.mac is not None)
    print(f'R4V: Mac だけの期待を持つ件 {len(names)}: ' + '・'.join(names))
    if harness.IS_LINUX:
        return
    for name, index, old, new in sorted(stats, key=lambda item: item[:2]):
        if name in names:
            print(f'R4V: Mac の実測: {name}: {harness.outputs(old, new)}')


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--fixture')
    parser.add_argument('--part', choices=part_names())
    parser.add_argument('--groups')
    parser.add_argument('--only')
    parser.add_argument('--legacy-pair', action='store_true')
    parser.add_argument('--write-expected', action='store_true')
    parser.add_argument('--jobs', type=int, default=min(4, os.cpu_count() or 1))
    parser.add_argument('--slowest', type=int, default=0)
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(line_buffering=True)  # 外から止められても、それまでの行が残るように
    os.umask(0o022)  # 原本の権限を、流す人の umask に依らせない
    signal.signal(signal.SIGINT, signal.default_int_handler)  # 背景の起動で無視になっていても、子へ既定で渡す
    started = time.monotonic()
    deadline = started + float(os.environ.get(LIMIT_ENV, INNER_TIMEOUT))
    requirements()
    harness.tool_requirements()
    units = load_units()
    names = args.only.split(',') if args.only else None
    if set(args.groups.split(',') if args.groups else ()) - set(GROUPS):
        raise ValueError('知らない群: ' + args.groups)
    if args.part and (args.groups or names or args.legacy_pair or args.write_expected):
        raise ValueError('--part は、ほかの絞り込みと一緒に使わない')
    if args.write_expected:
        return write_expected(units, args.jobs, names, args.groups.split(',') if args.groups else GROUPS)
    if bool(args.fixture) == args.legacy_pair:
        raise ValueError('--fixture か --legacy-pair の、どちらか 1 つを指定してください')
    fixture = fixture_path(args.fixture) if args.fixture else None
    machine = harness.MACHINE
    usable = [(unit, case) for unit, case in units if machine == 'linux' or not case.linux_only]
    limit = deadline - started
    partial = bool(args.groups or names or args.legacy_pair)
    groups = args.groups.split(',') if args.groups else GROUPS
    selected = [case for unit, case in usable if chosen(groups, names, case.group, case.name) and in_part(unit, case.group, case.name, args.part)]
    arguments = [item for item in batch_cases() if chosen(groups, names, 'A', item[0]) and in_part('r4v1', 'A', item[0], args.part)]
    progress = Progress(selected)
    print(part_sizes(units, machine))
    if partial:
        stats = []
        argument_count, argument_failures = run_arguments(arguments, fixture, args.jobs, deadline) if arguments else (0, [])
        done, failures, not_run = run_all(selected, fixture, args.jobs, deadline, stats=stats, progress=progress) if selected else ([], [], [])
        failures += argument_failures
        for name, seconds in sorted(done, key=lambda item: -item[1])[:args.slowest]:
            print(f'R4V: {seconds:.2f} 秒 {name}')
        print_races()
        if any(case.mac is not None for case in selected):
            print_mac_only(units, stats)
        total = len(selected) + argument_count
        print(f'R4V: 部分実行(合格に数えない): {total} 件・不一致 {len(failures)} 件・未実施 {len(not_run)} 件・{time.monotonic() - started:.1f} 秒')
        return 1 if failures or not total else 2
    steps = stages.Stages('R4V')
    if args.part in (None, self_check_part()):
        checks = steps.run('自己検査', self_checks, 0)
        print(f'R4V: 自己検査 {checks} 件・{time.monotonic() - started:.1f} 秒・内側の上限 {limit:.0f} 秒')
        checked = f'自己検査 {checks}'
    else:
        checked = f'自己検査は {self_check_part()} のジョブ'
        print(f'R4V: 自己検査は流していない。{self_check_part()} のジョブに任せた(一覧と件数の確かめは流す)。内側の上限 {limit:.0f} 秒')
    counts, part_totals, awaiting, summary = startup_checks(units, machine)
    others = []
    if args.part:
        items = everything(units, machine)
        others = [item for item in items if not in_part(*item, args.part)]
        other = '・'.join(name for name in part_names() if name != args.part)
        print(f'R4V: {args.part} の分だけを流す。流す群: {group_numbers([item for item in items if in_part(*item, args.part)])}')
        print(f'R4V: {other} のジョブに任せる群: {group_numbers(others)}({len(others)} 件)')
        if len(selected) + len(arguments) != part_totals[args.part] or part_totals[args.part] + len(others) != len(items):
            raise AssertionError('選んだ件数が、この part の件数と違う')
    print(f'R4V: 場面 {len(selected)} 件とまとめて流す引数 {len(arguments)} 件を流す(並び {args.jobs}・{machine})', flush=True)
    stats = []
    argument_count, failures = run_arguments(arguments, fixture, args.jobs, deadline)
    argument_seconds = time.monotonic() - started
    print(f'R4V: 群 A のまとめて流す引数を流し終えた: {argument_count} 件・始めてから {argument_seconds:.1f} 秒')
    done, case_failures, not_run = run_all(selected, fixture, args.jobs, deadline, stats=stats, progress=progress)
    failures += case_failures
    print(f'R4V: 群ごとの時間(各件の秒の和。並び {args.jobs}。A は、まとめて流す引数を除く): {progress.groups()}')
    if failures:
        print_mac_only(units, stats)
        steps.failed.append(f'不一致 {len(failures)} 件')
    steps.finish()
    check_not_run(not_run, units)
    if argument_count != len(arguments) or len(done) + len(not_run) != len(selected):
        raise AssertionError('流した件数が、選んだ件数と違う')
    by_check = collections.Counter(step.check for case in selected for step in case.steps)
    print('R4V: 全件の、群ごとの件数 ' + '・'.join(f'{group} {sum(counts[unit].get(group, 0) for unit in UNITS)}' for group in GROUPS))
    for unit in UNITS:
        print(f'R4V:   {unit}: ' + '・'.join(f'{group} {number}' for group, number in counts[unit].items()))
    print(f'R4V: {summary}・{checked}')
    print('R4V: 起動の比べ方 ' + '・'.join(f'{key} {value}' for key, value in sorted(by_check.items())))
    print(f'R4V: 事前検査の中の git と grep の起動の数(比べない): 旧版 {sum(old.precheck_calls for _, _, old, _ in stats)}・Rust {sum(new.precheck_calls for _, _, _, new in stats)}')
    ways = collections.Counter(tuple((*sorted(set(side.sigchld.values())), *(f'事前検査の中 {how}' for how in side.precheck_sigchld)) for side in (old, new)) for _, _, old, new in stats)
    for (old, new), number in sorted(ways.items()):
        print(f'R4V: 子へ渡った SIGCHLD の扱い: 旧版 {"/".join(old) or "起動なし"}・Rust {"/".join(new) or "起動なし"}: {number} 回')
    print_races()
    print_mac_only(units, stats)
    for name, issue in sorted(r4v1_cases.AWAITING_S3D_FIX.items()) if awaiting else ():
        print(f'R4V: 部品の修正待ちの差({issue} が直ったら、ふつうの比べへ戻す): {name}')
    for name, reason in sorted(not_run):
        print(f'R4V: 未実施: {name}。理由: {reason}')
    for _, case in units:
        if case.linux_only and machine != 'linux':
            print(f'R4V: この機種では流さない: {case.name}。理由: {case.linux_only}')
    for name, seconds in sorted(done, key=lambda item: -item[1])[:args.slowest]:
        print(f'R4V: {seconds:.2f} 秒 {name}')
    print(f'R4V: 所要時間 引数まで {argument_seconds:.1f} 秒・全体 {time.monotonic() - started:.1f} 秒')
    if args.part:
        print(f'R4V: 合格({args.part} の分だけ。残り {len(others)} 件は {other} のジョブ)')
        return 0
    print('R4V: 合格')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (AssertionError, ValueError, OSError, subprocess.SubprocessError) as error:
        print(f'R4V: 不合格: {error}', file=sys.stderr)
        sys.exit(1)
