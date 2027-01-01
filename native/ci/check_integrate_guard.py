#!/usr/bin/env python3
"""R4M(R4M-1 #605・R4M-2 #606)の比較器。旧版 `integrate-guard.py`・`secret-profiles.py` と、検査専用の入口 `integrate_guard_contract` を比べる。

使い方(リポジトリ直下。本家の CPython 3.10.11・PyYAML 6.0.3・root 以外・git・GNU の grep・bash 4.0 以上・C コンパイラ cc が要る):
  python3 -B native/ci/check_integrate_guard.py --fixture <integrate_guard_contract の絶対パス>
合格は、最後の行が `R4M: 合格` で終了 0 のときだけ。
Mac の CI は、OS で変わりうる件と各群の代表の一覧(`mac_cases.json`)だけを流す:
  --part mac      終了 0 で、最後の行は `R4M: 合格(Mac の一覧の <n> 件だけ。残り <n> 件は Linux で流す)`

絞り込み(合格の判定はしない。不一致が無ければ終了 2):
  --groups A,B    群で絞る
  --only <文字>   名前に含む件だけ(コンマで区切って複数。`=名前` は完全一致)
  --legacy-pair   Rust の代わりに旧版を 2 回流して比べる(比較器の自分の確かめ)
控えの作り直し(人が差を読んでから commit する): --write-expected(旧版の固定の期待。`--fixture` は要らない)

場面は `integrate_guard_fixtures/guard_cases.py`(群 F は `guard_f_cases.py`、群 K は `guard_edges.py`、まとめて流す引数は `guard_args_cases.py`)にある。
リポジトリを変える 3 コマンド(`merge`・`stage-resolved`・`commit`)の場面は `guard_merge_cases.py`・`guard_resolve_cases.py`・`guard_stop_cases.py` にある。
"""
import argparse
import collections
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import signal
import subprocess
import sys
import sysconfig
import time
import unittest

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / 'integrate_guard_fixtures'
sys.path.insert(0, str(FIXTURES))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import stages  # noqa: E402

import guard_args_cases  # noqa: E402
import guard_cases  # noqa: E402
import guard_edges  # noqa: E402
import guard_harness as harness  # noqa: E402
import guard_repos  # noqa: E402

GROUPS = tuple('ABCDEFGHIJLMNOP')              # 場面の群。深い入れ子の境目の群 K は `guard_edges.py`
EXPECTED = FIXTURES / 'expected.json'      # 旧版の固定の期待
LINES = FIXTURES / 'lines.json'            # 止まる行ごとの場面か、到達できない理由
TRACEBACKS = FIXTURES / 'tracebacks.json'  # 呼出履歴を出してよい件と、その関数
ACCEPTED = FIXTURES / 'accepted.json'      # 旧版が止まり、Rust が成功してよい件(道具・PyYAML の決定)
REFUSED = FIXTURES / 'refused.json'        # 旧版が成功し、Rust が止まってよい件と、その決定
COUNTS = FIXTURES / 'counts.json'          # 機種ごと・群ごとの件数
MAC_CASES = FIXTURES / 'mac_cases.json'    # Mac で流す件
STDLIB = HERE / 'r4h_fixtures/stdlib.json'
INNER_TIMEOUT = 40 * 60
LIMIT_ENV = 'R4M_COMPARISON_TIMEOUT'
SCRIPTS = {harness.LEGACY: harness.LEGACY_SHA256, harness.SECRET: harness.SECRET_SHA256}
SIGCHLD_COMMANDS = ('check', 'exclude', 'worktree', 'merge', 'stage-resolved', 'commit')


def load(path):
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}


# ---------------------------------------------------------------- 前提

def requirements(*, version=None, implementation=None, euid=None, yaml_version=None):
    version = tuple(sys.version_info[:3]) if version is None else version
    implementation = sys.implementation.name if implementation is None else implementation
    if (os.geteuid() if euid is None else euid) == 0:
        raise ValueError('R4M の比較は root 以外で実行してください')
    if implementation != 'cpython' or tuple(version) != (3, 10, 11):
        raise ValueError('R4M の比較は本家の CPython 3.10.11 で実行してください')
    if yaml_version is None:
        try:
            import yaml
            yaml_version = yaml.__version__
        except ImportError:
            yaml_version = 'なし'
    if yaml_version != '6.0.3':
        raise ValueError(f'R4M の比較は PyYAML 6.0.3 で実行してください(今は {yaml_version})')
    folder = Path(sysconfig.get_paths()['stdlib'])
    for name, value in load(STDLIB)['files'].items():
        if hashlib.sha256((folder / name).read_bytes()).hexdigest() != value:
            raise ValueError(f'標準ライブラリが本家の 3.10.11 と違う: {name}')
    for path, value in SCRIPTS.items():
        if hashlib.sha256(path.read_bytes()).hexdigest() != value:
            raise ValueError(f'旧版 {path.name} の SHA-256 が違う')


def fixture_path(value):
    path = Path(value)
    if not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError('--fixture は、今回ビルドした integrate_guard_contract の絶対パスで指定してください')
    return path


# ---------------------------------------------------------------- 場面と固定の一覧

def load_cases(machine=None):
    """この機種の形にした場面の一覧。"""
    out = [case.on(machine or harness.MACHINE) for case in guard_cases.cases()]
    double = [name for name, count in collections.Counter([case.name for case in out] + [item[0] for item in arguments() + guard_edges.cases()]).items() if count > 1]
    if double:
        raise AssertionError(f'場面の名前が重なっている: {double[:5]}')
    for case in out:
        if case.group not in GROUPS or not case.steps:
            raise AssertionError(f'群か起動の無い場面: {case.name}')
    return out


def arguments():
    """群 A のまとめて流す分: (名前, プログラム, argv, COLUMNS, 最適化)。"""
    return guard_args_cases.cases()


def runs_on(case, machine):
    return machine == 'linux' or not case.linux_only


def in_part(name, part, table=None):
    return part is None or name in (load(MAC_CASES) if table is None else table)


def difference(label, actual, wanted):
    if actual != wanted:
        actual, wanted = (dict.fromkeys(value) if isinstance(value, set) else value for value in (actual, wanted))
        changed = [name for name in actual if name in wanted and actual[name] != wanted[name]]
        raise AssertionError(f'{label}: 余分 {sorted(set(actual) - set(wanted))[:5]}・不足 {sorted(set(wanted) - set(actual))[:5]}・違い {changed[:5]}')


def check_tracebacks(cases):
    """呼出履歴を認める件の一覧。"""
    actual = {case.name: step.traceback for case in cases for step in case.steps if step.traceback}
    difference('呼出履歴を認める件が、固定の一覧と違う', actual, load(TRACEBACKS))
    return len(actual)


def check_accepted(cases, expected):
    """旧版が止まり Rust が成功してよい件の一覧。決定の名前と、旧版の両方の終了値(道具の無い配置・ふつうの配置)を固定する。"""
    actual = {case.name: {'decision': step.accept, 'old': [item['exit'] for item in expected.get(case.name, ())]} for case in cases for step in case.steps if step.accept}
    difference('旧版だけが止まってよい件が、固定の一覧と違う', actual, load(ACCEPTED))
    for name, item in actual.items():
        if len(item['old']) != 2 or item['old'][0] == 0 or item['old'][1] != 0:
            raise AssertionError(f'{name}: 道具があれば旧版も成功する件ではない: {item["old"]}')
    return actual


def raise_lines(path):
    """旧版の、止まる行の番号。`integrate-guard.py` は、外部コマンドの起動(89 行)から後の全部。"""
    lines = path.read_text(encoding='utf-8').split('\n')
    if path == harness.LEGACY:
        return [number for number in range(88, len(lines) + 1) if re.search(r'\bfail\(|\braise (?!SystemExit)\w|\braise$|\bparser\.error\(', lines[number - 1]) and not lines[number - 1].lstrip().startswith(('def ', '"""'))]
    return [number for number, line in enumerate(lines, 1) if re.search(r'\braise (?!SystemExit)\w|\breturn 2\b', line)]


def check_lines(cases, expected):
    """止まる行の全部に、そこで止まった場面か、到達できない理由がある。"""
    table = load(LINES)
    program = {case.name: case.steps[0].program or harness.LEGACY.name for case in cases}
    hits = collections.defaultdict(set)
    kinds = collections.defaultdict(set)
    for name, steps in expected.items():
        for item in steps:
            hits[program[name], item['line']].add(name)
            kinds[program[name], item['type']].add(name)
    reached = unreachable = 0
    for path in SCRIPTS:
        lines, own = raise_lines(path), table.get(path.name, {})
        if sorted(int(key) for key in own) != lines:
            raise AssertionError(f'{path.name}: 止まる行の一覧が、旧版と違う: {sorted(set(lines) ^ set(map(int, own)))}')
        for key, value in own.items():
            seen = hits[path.name, int(key)]
            if 'indirect' in value:
                # 同じファイルの中で捕まえて言い直す行と、`return` の行。行の番号は残らないので、場面があることと理由だけを確かめる。
                if not value['indirect'] or not value['cases'] or set(value['cases']) - set(expected):
                    raise AssertionError(f'{path.name} の {key} 行: 場面か理由が無い')
                reached += 1
            elif 'unreachable' in value:
                if not value['unreachable'] or seen or value.get('cases'):
                    raise AssertionError(f'{path.name} の {key} 行: 到達できないと書いた行の理由が無いか、場面が届いた: {sorted(seen)[:3]}')
                unreachable += 1
            else:
                if not value['cases'] or set(value['cases']) - seen:
                    raise AssertionError(f'{path.name} の {key} 行: この行で止まる場面が無い: {sorted(set(value["cases"]) - seen)[:3]}')
                reached += 1
        for kind, names in table['other'].get(path.name, {}).items():
            if not names or set(names) - kinds[path.name, kind]:
                raise AssertionError(f'{path.name} の {kind}: 場面が、この型で main へ届いていない: {sorted(set(names) - kinds[path.name, kind])[:3]}')
    return reached, unreachable


def counts_of(cases, items, machine, part=None):
    names = load(MAC_CASES)
    out = collections.Counter(case.group for case in cases if runs_on(case, machine) and in_part(case.name, part, names))
    out['A'] += sum(1 for item in items if in_part(item[0], part, names))
    out[guard_edges.GROUP] = sum(1 for case in guard_edges.cases() if in_part(case[0], part, names))
    return dict(sorted(out.items()))


def check_counts(cases, items, machine):
    """機種ごと・流し方ごとの、群ごとの件数。"""
    wanted = load(COUNTS)
    actual = {'all': counts_of(cases, items, machine), 'mac-part': counts_of(cases, items, machine, 'mac')}
    if not cases or not all(sum(value.values()) for value in actual.values()):
        raise AssertionError('比べる場面が 0 件')
    if actual != wanted.get(machine):
        raise AssertionError(f'場面の件数が、固定の値と違う({machine}): 実際 {json.dumps(actual)}・固定 {json.dumps(wanted.get(machine))}')
    return actual


def check_mac_cases(cases, items):
    """Mac の一覧: 無い名前を含まず、全部の群と、SIGCHLD を無視した 6 コマンドを含む。"""
    names = load(MAC_CASES)
    known = {case.name: case for case in cases}
    outside = [name for name in names if name not in known and name not in {item[0] for item in items + guard_edges.cases()} or name in known and known[name].linux_only]
    if outside or len(set(names)) != len(names):
        raise AssertionError(f'Mac の一覧に、無い件か、Mac で流せない件か、重なりがある: {outside[:5]}')
    if {known[name].group for name in names if name in known} != set(GROUPS) or not any(name.startswith(guard_edges.GROUP + '-') for name in names):
        raise AssertionError('Mac の一覧に、場面の無い群がある')
    ignoring = {name for name, case in known.items() if any(isinstance(step.launch, dict) and step.launch.get('sigchld') == 'ignore' for step in case.steps) and not case.linux_only}
    if ignoring - set(names):
        raise AssertionError(f'Mac の一覧に、SIGCHLD を無視した件が足りない: {sorted(ignoring - set(names))[:5]}')
    for command in SIGCHLD_COMMANDS:
        if not any(name in ignoring and any(step.command == command for step in known[name].steps) for name in names):
            raise AssertionError(f'Mac の一覧に、SIGCHLD を無視した {command} が無い')


def unmeasured():
    """Mac の旧版の実測がまだ無い件。"""
    return sorted(case.name for case in guard_cases.cases() if case.mac is not None and case.mac.get('wanted') == harness.UNMEASURED)


def check_not_run(not_run, cases):
    """未実施は、Mac の、UTF-8 でない名前の場面だけ。Linux では認めない。"""
    if not_run and sys.platform != 'darwin':
        raise AssertionError(f'Mac でないのに未実施がある: {not_run[:3]}')
    outside = sorted({name for name, _ in not_run} - {case.name for case in cases if case.odd_names})
    if outside:
        raise AssertionError(f'未実施の一覧の外の未実施: {outside}')


# ---------------------------------------------------------------- 実行

def legacy_batch(items, optimized):
    env = {'PATH': harness.tool_path(), 'LC_ALL': 'C.UTF-8', **({'PYTHONOPTIMIZE': '2'} if optimized else {})}
    done = subprocess.run([harness.PY, '-B', str(FIXTURES / 'guard_args_batch.py'), str(harness.LEGACY)], env=env, stdout=subprocess.PIPE, check=True,
                          input=json.dumps([{'program': program, 'argv': argv, 'columns': columns} for _, program, argv, columns, _ in items]).encode())
    return json.loads(done.stdout)


def run_argument(item, wanted, fixture):
    """1 件の引数を Rust で流し、旧版のまとめた結果と比べる。戻り値は不一致の文(無ければ None)。"""
    _, program, argv, columns, optimized = item
    env = {'PATH': harness.tool_path(), 'LC_ALL': 'C.UTF-8', 'R4M_CONTRACT_ARGS': '1', **({'PYTHONOPTIMIZE': '2'} if optimized else {})}
    if columns is not None:
        env['COLUMNS'] = columns
    first = program if program == harness.PROGRAM else str(fixture)
    done = subprocess.run([first, *(os.fsencode(a) for a in argv)], executable=str(fixture), env={os.fsencode(k): os.fsencode(v) for k, v in env.items()},
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd='/', timeout=60)
    old = (wanted['exit'], wanted['out'].encode('utf-8', 'surrogateescape'), wanted['err'].encode('utf-8', 'backslashreplace'))
    new = (done.returncode, done.stdout, done.stderr)
    return None if old == new else f'旧 {old!r:.500} / Rust {new!r:.500}'


def run_arguments(items, fixture, jobs, deadline):
    """戻り値: (比べた件数, 不一致)。`fixture` が None なら、旧版の結果を作るだけ。"""
    pairs = []
    for optimized in (False, True):
        part = [item for item in items if item[4] == optimized]
        if part:
            results = legacy_batch(part, optimized)
            if len(results) != len(part):
                raise AssertionError('まとめて流した旧版の結果の数が違う')
            pairs += zip(part, results)
    failures = []
    if fixture is None:
        return len(pairs), failures
    with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
        for done, ((item, _), problem) in enumerate(zip(pairs, pool.map(lambda pair: run_argument(*pair, fixture), pairs)), 1):
            if problem:
                failures.append((item[0], problem))
                print(f'R4M: 不一致: {item[0]}: {problem}')
            if time.monotonic() > deadline:
                pool.shutdown(wait=False, cancel_futures=True)
                raise AssertionError(f'比較器の内側の上限を超えた(まとめて流す引数 {done}/{len(pairs)} 件)')
    return len(pairs), failures


def run_edges(cases, fixture, jobs, deadline):
    """群 K を流す。戻り値: (流した件数, 不一致)。"""
    failures = []
    if not cases:
        return 0, failures
    begun = time.monotonic()
    with harness.temporary_base() as folder, concurrent.futures.ThreadPoolExecutor(jobs) as pool:
        rooms = queue.Queue()
        for number in range(jobs):
            rooms.put(guard_edges.Room(Path(os.path.realpath(folder)) / f'k{number}', fixture))

        def one(case):
            if time.monotonic() > deadline:
                raise AssertionError('比較器の内側の上限を超えた(群 K)')
            room = rooms.get()
            try:
                return guard_edges.run_case(case, room)
            finally:
                rooms.put(room)
        for case, problem in zip(cases, pool.map(one, cases)):
            if problem:
                failures.append((case[0], problem))
                print(f'R4M: 不一致: {case[0]}: {problem}')
    print(f'R4M: 群 {guard_edges.GROUP} を流し終えた: {len(cases)} 件・{time.monotonic() - begun:.1f} 秒')
    return len(cases), failures


class Outcome:
    """流した結果。"""

    def __init__(self, cases):
        self.done, self.failures, self.not_run, self.stats = [], [], [], []
        self.left = collections.Counter(case.group for case in cases)
        self.seconds = collections.Counter()
        self.running = {}  # 途中の件の名前 → 始めた時刻
        self.total = len(cases)

    def finish(self, case, seconds):
        self.left[case.group] -= 1
        self.seconds[case.group] += seconds
        if not self.left[case.group]:
            print(f'R4M: 群 {case.group} を流し終えた: {self.seconds[case.group]:.1f} 秒(各件の秒の和)')

    def report(self):
        now = time.monotonic()
        print(f'R4M: 上限に当たった。終わった件 {self.total - sum(self.left.values())}/{self.total}・不一致 {len(self.failures)} 件(上に出した)')
        print('R4M: 残りの群: ' + '・'.join(f'{group} {number} 件' for group, number in sorted(self.left.items()) if number))
        print('R4M: 途中の件: ' + ('・'.join(f'{name}({now - begun:.1f} 秒)' for name, begun in sorted(self.running.items(), key=lambda item: item[1])) or 'なし'), flush=True)


def run_all(cases, fixture, jobs, deadline, *, record=None, expected=None, label='不一致'):
    expected = load(EXPECTED) if expected is None else expected
    outcome = Outcome(cases)
    with harness.temporary_base() as folder:
        root = Path(os.path.realpath(folder))
        tools, slots = harness.Tools(root), queue.Queue()
        for number in range(jobs):
            slots.put(harness.Slot(root, number, tools, guard_repos.templates()))

        def one(case):
            slot = slots.get()
            begun = outcome.running[case.name] = time.monotonic()
            problem = skipped = None
            try:
                harness.run_case(case, slot, fixture, expected, record, outcome.stats)
            except harness.NotRun as error:
                skipped = str(error)
            except Exception as error:  # 場面の準備の失敗も、不一致として数える
                problem = str(error) if isinstance(error, harness.Mismatch) else f'{type(error).__name__}: {error}'
            finally:
                del outcome.running[case.name]
                slots.put(slot)
            return time.monotonic() - begun, problem, skipped
        try:
            with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
                pending = {pool.submit(one, case): case for case in sorted(cases, key=lambda case: case.group)}
                while pending:
                    finished, _ = concurrent.futures.wait(pending, timeout=max(0, deadline - time.monotonic()), return_when=concurrent.futures.FIRST_COMPLETED)
                    for future in finished:
                        case = pending.pop(future)
                        seconds, problem, skipped = future.result()
                        if problem is not None:
                            outcome.failures.append((case.name, problem))
                            print(f'R4M: {label}: {case.name}: {problem}')
                        elif skipped is not None:
                            outcome.not_run.append((case.name, skipped))
                        else:
                            outcome.done.append((case.name, seconds))
                        outcome.finish(case, seconds)
                    if pending and time.monotonic() > deadline:
                        for left in pending:
                            left.cancel()
                        outcome.report()
                        raise AssertionError('比較器の内側の上限を超えた')
        finally:
            # 書けないフォルダが残っていても、一時フォルダの片付けで落ちないようにする。
            for item in list(root.iterdir()):
                harness.remove(item)
    return outcome


def count_passed(stats, accepted, wanted):
    """旧版が 0 以外で終わり Rust が 0 で終わった件を、決定で認めた件と、ほかに分ける。`wanted` は、流した件のうち認めた一覧にある名前。"""
    seen = {name for name, _, old, new in stats if old.code != 0 and new.code == 0}
    allowed, others = seen & set(accepted), seen - set(accepted)
    if others:
        raise AssertionError(f'旧版が拒否して Rust が成功した、一覧に無い件がある: {sorted(others)[:5]}')
    if allowed != wanted:
        raise AssertionError(f'旧版が拒否して Rust が成功する件が、固定の一覧と違う: {sorted(allowed ^ wanted)[:5]}')
    return len(allowed), len(others)


def one_sided(failures):
    """不一致のうち、片方だけが成功した件の数: (旧版が拒否して Rust が成功, 旧版が成功して Rust が拒否)。"""
    codes = [re.search(r'終了値: 旧 (-?\d+) / Rust (-?\d+)', problem) for _, problem in failures]
    pairs = [(int(found[1]) == 0, int(found[2]) == 0) for found in codes if found]
    return pairs.count((False, True)), pairs.count((True, False))


def count_refused(stats, refused, cases):
    """旧版が成功して Rust が拒否した件を、決定で認めた一覧と照らす。Mac の期待が別にある件は、起きなくてもよい。"""
    seen = {name for name, _, old, new in stats if old.code == 0 and new.code != 0}
    if seen - set(refused):
        raise AssertionError(f'旧版が成功して Rust が拒否した、一覧に無い件がある: {sorted(seen - set(refused))[:5]}')
    missing = {case.name for case in cases if case.mac is None} & {name for name, *_ in stats} & set(refused) - seen
    if missing:
        raise AssertionError(f'旧版が成功して Rust が拒否する件が、固定の一覧と違う: {sorted(missing)[:5]}')
    return len(seen)


def print_one_sided(passed, waiting, failures):
    accepted, refused = one_sided(failures)
    print(f'R4M: 旧版が拒否して Rust が成功した件: 決定で認めた件 {passed}・ほか {accepted}')
    print(f'R4M: 旧版が成功して Rust が拒否した件: 決定で認めた件 {waiting}・ほか {refused}')


def self_checks():
    import guard_selftest
    guard_selftest.subject = sys.modules[__name__]
    result = unittest.TextTestRunner(stream=sys.stderr, verbosity=1).run(unittest.defaultTestLoader.loadTestsFromModule(guard_selftest))
    if not result.wasSuccessful() or result.testsRun == 0 or result.skipped:
        raise AssertionError(f'比較器自身の検査が通らない(失敗 {len(result.failures)}・エラー {len(result.errors)}・飛ばした {len(result.skipped)}・件数 {result.testsRun})')
    return result.testsRun


def startup_checks(cases, items, machine):
    """場面の一覧・固定の一覧・件数の確かめ。比べる前に、どの流し方でも必ず流す。"""
    expected = load(EXPECTED)
    difference('固定の期待の件が、場面と違う', {case.name for case in cases}, set(expected))
    reached, unreachable = check_lines(cases, expected)
    tracebacks = check_tracebacks(cases)
    accepted = check_accepted(cases, expected)
    check_mac_cases(cases, items)
    counts = check_counts(cases, items, machine)
    print(f'R4M: 止まる行のうち場面のある行 {reached}・到達できない行 {unreachable}・呼出履歴を認める件 {tracebacks}・旧版だけが止まってよい件 {len(accepted)}')
    return counts, accepted


def chosen(groups, names, group, name):
    """絞り込み。`names` の要素は、名前に含む文字か、`=<名前>`(完全一致)。"""
    return group in groups and (names is None or any(part[1:] == name if part.startswith('=') else part in name for part in names))


def write_expected(cases, jobs, names, groups, deadline):
    selected = [case for case in cases if chosen(groups, names, case.group, case.name)]
    if not selected:
        raise ValueError('選んだ件が 0 件なので、固定の期待を書かない')
    if not harness.IS_LINUX:
        raise ValueError('固定の期待は Linux で作る')
    record = {}
    outcome = run_all(selected, None, jobs, deadline, record=record, label='旧版どうしの不一致')
    failed = {name for name, _ in outcome.failures}
    kept = {**load(EXPECTED), **{name: value for name, value in record.items() if name not in failed}}
    rows = [json.dumps(case.name, ensure_ascii=False) + ': ' + json.dumps(kept[case.name], ensure_ascii=False, sort_keys=True) for case in cases if case.name in kept]
    data = ('{\n' + ',\n'.join(sorted(rows)) + '\n}\n').encode()  # 書く前に符号にする。書けない文字で、今の一覧を失わない
    EXPECTED.write_bytes(data)
    print(f'R4M: 固定の期待を書いた: {len(record) - len(failed & set(record))} 件・旧版どうしの不一致 {len(failed)} 件・未実施 {len(outcome.not_run)} 件(合格の判定はしない)')
    return 1 if failed or outcome.not_run else 2


def print_details(cases, outcome, machine, slowest):
    for name, counts in sorted(harness.RACES.items()):
        print(f'R4M: 時点を決めない SIGINT の結果: {name}: ' + ' / '.join(
            f'{label} ' + '・'.join(f'{kind} {number}' for kind, number in sorted(counts[side].items())) for side, label in (('old', '旧版'), ('new', 'Rust'))))
    if machine == 'mac':
        only = {case.name for case in cases if case.mac is not None}
        for name, _, old, new in sorted(outcome.stats, key=lambda item: item[:2]):
            if name in only:
                print(f'R4M: Mac の実測: {name}: {harness.base.outputs(old, new)}')
            kept, other = harness.without_added(old, new).tree, harness.added_lines(new)
            for note, lines in sorted(harness.added_lines(old).items()):
                how = '旧版から外した' if kept[note] != old.tree[note] else '両方にあり、外さずに比べた' if lines and other.get(note) else 'どちらにも無い' if not lines and not other.get(note) else '外していない'
                print(f'R4M: 子の控えの {harness.ADDED.decode()}: {name}: {note.decode()}: {how}。旧版 {lines}・Rust {other.get(note)}')
    for name, seconds in sorted(outcome.done, key=lambda item: -item[1])[:slowest]:
        print(f'R4M: {seconds:.2f} 秒 {name}')


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--fixture')
    parser.add_argument('--part', choices=('mac',))
    parser.add_argument('--groups')
    parser.add_argument('--only')
    parser.add_argument('--legacy-pair', action='store_true')
    parser.add_argument('--write-expected', action='store_true')
    parser.add_argument('--jobs', type=int, default=min(4, os.cpu_count() or 1))
    parser.add_argument('--slowest', type=int, default=0)
    args = parser.parse_args(argv)
    # 外から止められても、それまでの行が残り、UTF-8 でない名前の不一致も出せるように
    sys.stdout.reconfigure(line_buffering=True, errors='backslashreplace')
    os.umask(0o022)  # 原本の権限を、流す人の umask に依らせない
    signal.signal(signal.SIGINT, signal.default_int_handler)  # 背景の起動で無視になっていても、子へ既定で渡す
    started = time.monotonic()
    deadline = started + float(os.environ.get(LIMIT_ENV, INNER_TIMEOUT))
    requirements()
    harness.tool_requirements()
    machine = harness.MACHINE
    cases, items = load_cases(), arguments()
    names = args.only.split(',') if args.only else None
    groups = args.groups.split(',') if args.groups else GROUPS
    if set(groups) - {*GROUPS, guard_edges.GROUP}:
        raise ValueError('知らない群: ' + args.groups)
    narrowed = bool(args.groups or names or args.legacy_pair)
    if args.part and (narrowed or args.write_expected):
        raise ValueError('--part は、ほかの絞り込みと一緒に使わない')
    if args.write_expected:
        return write_expected(cases, args.jobs, names, groups, deadline)
    if bool(args.fixture) == args.legacy_pair:
        raise ValueError('--fixture か --legacy-pair の、どちらか 1 つを指定してください')
    fixture = fixture_path(args.fixture) if args.fixture else None
    table = load(MAC_CASES)
    selected = [case for case in cases if runs_on(case, machine) and chosen(groups, names, case.group, case.name) and in_part(case.name, args.part, table)]
    batch = [item for item in items if chosen(groups, names, 'A', item[0]) and in_part(item[0], args.part, table)]
    edges = [case for case in guard_edges.cases() if (not args.groups or guard_edges.GROUP in groups) and chosen(guard_edges.GROUP, names, guard_edges.GROUP, case[0])
             and in_part(case[0], args.part, table)]
    if narrowed:
        count, failures = run_arguments(batch, fixture, args.jobs, deadline) if batch else (0, [])
        outcome = run_all(selected, fixture, args.jobs, deadline)
        edge_count, edge_failures = run_edges(edges, fixture, args.jobs, deadline)
        failures += outcome.failures + edge_failures
        print_details(selected, outcome, machine, args.slowest)
        if fixture is not None:
            seen = {name for name, *_ in outcome.stats}
            passed, _ = count_passed(outcome.stats, load(ACCEPTED), seen & set(load(ACCEPTED)))
            print_one_sided(passed, count_refused(outcome.stats, load(REFUSED), selected), failures)
        total = len(selected) + count + edge_count
        print(f'R4M: 部分実行(合格に数えない): {total} 件・不一致 {len(failures)} 件・未実施 {len(outcome.not_run)} 件・{time.monotonic() - started:.1f} 秒')
        return 1 if failures or not total else 2
    counts, accepted = startup_checks(cases, items, machine)
    steps = stages.Stages('R4M')
    checks = steps.run('自己検査', self_checks, 0)
    print(f'R4M: 自己検査 {checks} 件・{time.monotonic() - started:.1f} 秒・内側の上限 {deadline - started:.0f} 秒')
    print(f'R4M: 場面 {len(selected)} 件とまとめて流す引数 {len(batch)} 件と境目 {len(edges)} 件を流す(並び {args.jobs}・{machine})', flush=True)
    count, failures = run_arguments(batch, fixture, args.jobs, deadline)
    print(f'R4M: まとめて流す引数を流し終えた: {count} 件・始めてから {time.monotonic() - started:.1f} 秒')
    outcome = run_all(selected, fixture, args.jobs, deadline)
    edge_count, edge_failures = run_edges(edges, fixture, args.jobs, deadline)
    failures += outcome.failures + edge_failures
    print_details(selected, outcome, machine, args.slowest)
    for name in unmeasured():
        print(f'R4M: Mac で未測定: {name}')
    if failures:
        accepted, refused = one_sided(failures)
        steps.failed.append(f'不一致が {len(failures)} 件ある(旧版が拒否して Rust が成功した件 {accepted}・旧版が成功して Rust が拒否した件 {refused})')
    steps.finish()
    check_not_run(outcome.not_run, cases)
    own = counts['mac-part' if args.part else 'all']
    if count + edge_count + len(outcome.done) + len(outcome.not_run) != sum(own.values()):
        raise AssertionError('流した件数が、固定の件数と違う')
    passed, _ = count_passed(outcome.stats, accepted, set(accepted) & {case.name for case in selected})
    for name, reason in sorted(outcome.not_run):
        print(f'R4M: 未実施: {name}。理由: {reason}')
    for case in cases:
        if not runs_on(case, machine):
            print(f'R4M: この機種では流さない: {case.name}。理由: {case.linux_only}')
    by_check = collections.Counter(step.check for case in selected for step in case.steps)
    print('R4M: 群ごとの件数 ' + '・'.join(f'{group} {number}' for group, number in own.items()) + f'(計 {sum(own.values())})')
    print('R4M: 起動の比べ方 ' + '・'.join(f'{key} {value}' for key, value in sorted(by_check.items())))
    print_one_sided(passed, count_refused(outcome.stats, load(REFUSED), selected), failures)
    print(f'R4M: 所要時間 {time.monotonic() - started:.1f} 秒')
    if args.part:
        print(f'R4M: 合格(Mac の一覧の {sum(own.values())} 件だけ。残り {sum(counts["all"].values()) - sum(own.values())} 件は Linux で流す)')
    else:
        print('R4M: 合格')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (AssertionError, ValueError, OSError, subprocess.SubprocessError) as error:
        print(f'R4M: 不合格: {error}', file=sys.stderr)
        sys.exit(1)
