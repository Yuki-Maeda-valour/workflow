#!/usr/bin/env python3
"""R4P-2(#602)専用の比較器。旧版 loop-permission.py の `git`・`gh`・環境の照合の判定を、Rust の検査専用の入口と比べる。

  <本家 CPython 3.10.11> -B native/ci/check_loop_permission_git.py --fixture <loop_permission_contract の絶対パス>
  <…> --fixture <…> --seed <数>                    # 組 G7 を別の種で流す(ほかの組は流さない)
  <…> --fixture <…> --groups G1,G4 [--count <数>]  # 一部だけを流す(合格に数えない。変異の確かめで使う)
  <…> --fixture <…> --as-darwin                    # Mac の件数を Linux で流す(模擬。終了 3)

- 組: G1 副コマンドとオプション・G2 書き込みの対象・G3 偽の `git`・G4 push・G5 `gh` とレビュー入力・G6 環境の照合・
  G7 決まった種から作る場面・G8 1 件ずつの起動と中止の信号とリンクの連なり。
- 場面のコマンドの文字列は判定させるだけで、実行しない。場面は使い捨ての Git のリポジトリで流す。通信しない。本物の無人ループの
  記録・状態・設定に触らない。
- 判定が起動する `git` は、旧版と Rust のどちらも本当に動く。組 G3 では偽の `git` に替え、引数・環境・標準入出力・起動の回数も比べる。
- 結果の読み方と起動の部品は、R4P-1 の `check_loop_permission.py` の物を使う。
- 最後の行が `R4P-2: 合格` で終了 0 なら合格。
"""
import argparse
import ast
import collections
import concurrent.futures
import copy
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / 'loop_permission_git_fixtures'
sys.path[:0] = [str(HERE), str(FIXTURES)]
import check_loop_permission as base  # noqa: E402
import git_cases  # noqa: E402
import git_random  # noqa: E402
import git_world  # noqa: E402

Mismatch, CATEGORIES, ENV = base.Mismatch, base.CATEGORIES, base.ENV
LEGACY_SHA256 = 'ed438f38f4dbca20f420432c4ea097a38aa8561feac22cff4fb7e59a7c6ac9bb'
SOURCES = base.ROOT / 'native/crates/cli/src/commands/loop_permission'
GROUPS = ('G1', 'G2', 'G3', 'G4', 'G5', 'G6', 'G7', 'G8')
SEED = 602
COUNTS = {'Linux': 24000, 'Mac': 3000}
# Mac では、起動の遅い組を代表だけにする(何件ごとに 1 件を取るか。遅い件は全部)。
STRIDE = {'G2': 5, 'G3': 3, 'G4': 2}
WORKERS = 4
INNER_TIMEOUT = 420
SELF_CHECKS = 12
# 固定した件数(旧版の結果の種類)。Mac の値は Linux の模擬(`--as-darwin`)で数えた。
EXPECTED = {
    'Linux': {'G1': {'allow': 1100, 'deny': 10641}, 'G2': {'allow': 3523, 'deny': 7541}, 'G3': {'allow': 104, 'deny': 164}, 'G4': {'allow': 49, 'deny': 195}, 'G5': {'allow': 92, 'deny': 306}, 'G6': {'allow': 51, 'deny': 205}, 'G7': {'allow': 7181, 'deny': 16819}, 'G8': {'allow': 63, 'crash': 25, 'deny': 313, 'interrupt': 4}},
    'Mac': {'G1': {'allow': 1094, 'cased': 13, 'deny': 10634}, 'G2': {'allow': 669, 'cased': 6, 'deny': 1538}, 'G3': {'allow': 40, 'deny': 55}, 'G4': {'allow': 23, 'deny': 100}, 'G5': {'allow': 92, 'cased': 6, 'deny': 300}, 'G6': {'allow': 51, 'deny': 205}, 'G7': {'allow': 884, 'deny': 2116}, 'G8': {'allow': 62, 'crash': 25, 'deny': 103, 'interrupt': 4}},
}
# この単位の関数の `raise` のうち、`main` から届かない行。字面で探す(ちょうど 1 か所ずつ)。
UNREACHABLE = {
    'raise other("Git -C のグロブを受け付けない")': '引用の外のグロブは、コマンドの検査の始めに拒否する',
    'raise other("reviews の入力にグロブ")': '同上',
    'raise other("Git の作業フォルダが worktree の外")': '入力の作業フォルダと `-C` の行き先は、先に worktree の中に限る',
    "raise other('環境の控えが読取前に変わった')": '判定の途中でファイルが替わったときだけに通る',
}


def legacy_source(path):
    return Path(path).read_text(encoding='utf-8')


# ---------------------------------------------------------------- 流し方

class Batches:
    """場面を小分けにして、旧版と Rust を並べて流す。`FAKE_GIT_LOG` を持つ件は、起動の記録も集める。"""

    def __init__(self, world, native=None):
        self.world, self.native, self.serial = world, native, 0

    def rows(self, cases, side, turn):
        out = []
        for index, case in enumerate(cases):
            item = base.row(case, f'{self.world.logs}/{side}{turn}-{index}')
            if 'FAKE_GIT_PLAN' in case['env']:
                item['env']['FAKE_GIT_LOG'] = base.encoded(self.fake_log(side, turn, index))
            out.append(item)
        return out

    def fake_log(self, side, turn, index):
        return f'{self.world.logs}/fake-{side}{turn}-{index}'

    def __call__(self, cases, workers=WORKERS):
        if not cases:
            return [], []
        self.serial += 1
        turn, start = self.serial, self.world.start
        sides = {'o': base.legacy_batch, 'n': self.native or base.rust_batch}
        # 重い件が 1 つの組に固まらないように、飛び飛びに分ける。
        parts = [range(at, len(cases), workers) for at in range(min(workers, len(cases)))]
        rows = {side: self.rows(cases, side, turn) for side in sides}
        jobs = [(side, part) for part in parts for side in sides]
        found = {side: [None] * len(cases) for side in sides}
        with concurrent.futures.ThreadPoolExecutor(workers * 2) as pool:
            for (side, part), replies in zip(jobs, pool.map(lambda job: sides[job[0]]([rows[job[0]][index] for index in job[1]], start), jobs)):
                for index, reply in zip(part, replies):
                    found[side][index] = {**reply, 'started': self.started(cases[index], side, turn, index)}
        return found['o'], found['n']

    def started(self, case, side, turn, index):
        if 'FAKE_GIT_PLAN' not in case['env']:
            return []
        path = Path(self.fake_log(side, turn, index))
        if not path.exists():
            return []
        out = [json.loads(line) for line in path.read_text().splitlines()]
        path.unlink()
        # 記録のパスは側ごとに違う。渡した値のまま届いたことを見てから、同じ字面にする。
        log = [base.encoded(ENV['log']), base.encoded(f'{self.world.logs}/{side}{turn}-{index}')]
        for item in out:
            item['env'] = sorted([log[0], ''] if pair == log else pair for pair in item['env'])
        return out


def started_difference(old, new):
    """起動の記録の、違う所だけを読める形にする。"""
    show = lambda value: bytes.fromhex(value).decode('utf-8', 'backslashreplace')
    if len(old) != len(new):
        return {'count': len(old)}, {'count': len(new)}
    out = {}, {}
    for number, pair in enumerate(zip(old, new)):
        for key in pair[0]:
            if pair[0][key] != pair[1][key]:
                for side, item, other in zip(out, pair, reversed(pair)):
                    value = item[key]
                    if key == 'env':
                        value = [f'{show(name)}={show(text)}' for name, text in value if [name, text] not in other[key]]
                    elif key == 'argv':
                        value = [show(word) for word in value]
                    side[f'{number}-{key}'] = value
    return out


# 大文字と小文字だけが違う名前を見る場面の字面。Mac のファイルシステムは区別しないのが標準なので、判定が Linux と違いうる。
CASED = (b'place/b9', b'case.txt', b'/Reviews')


def is_cased(case):
    """Mac で、`allow`・`deny` の数を固定しない場面か。旧版との比べは、ほかの場面と同じに行う。"""
    return base.IS_MAC and any(text in case['stdin'] for text in CASED)


def compare(tally, group, cases, old, new):
    for case, one, two in zip(cases, old, new):
        tally.check(group, case, one, two, count_as='cased' if is_cased(case) else None)
        if one['started'] != two['started']:
            tally.add(CATEGORIES[4], {**case, 'id': case['id'] + '(起動した git)'}, *started_difference(one['started'], two['started']))


def table_group(tally, batches, world, group, cases):
    """手で選んだ場面の組。前後で場面のフォルダが変わらないことも見る。"""
    names = [case['id'] for case in cases]
    if len(names) != len(set(names)):
        raise Mismatch(f'組 {group} の名前が重なる')
    slow = [case for case in cases if case.get('slow')]
    quick = [case for case in cases if not case.get('slow')]
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        waiting = pool.submit(batches.__class__(world, batches.native), slow, max(1, len(slow)))
        batches.serial += 1000
        old, new = batches(quick)
        late_old, late_new = waiting.result()
    compare(tally, group, quick, old, new)
    compare(tally, group, slow, late_old, late_new)
    return quick, old


def random_group(tally, batches, world, legacy, seed, count):
    size = 8000
    for start in range(0, count, size):
        cases = git_random.generate(world, legacy, seed, min(size, count - start), start)
        compare(tally, 'G7', cases, *batches(cases))
    seen = tally.verdicts['G7']
    if seen['allow'] < count * 0.2 or seen['crash']:
        raise Mismatch(f'組 G7 の内訳が偏っている: {dict(seen)}')


def thinned(cases, step):
    """`step` 件ごとに 1 件。時間切れなどの遅い件は、どれも残す。"""
    return [case for index, case in enumerate(cases) if index % step == 0 or case.get('slow')]


# ---------------------------------------------------------------- 組 G8

def representatives(chosen):
    """組と、結果の理由の始めの部分ごとに、最初の 1 件。"""
    out = {}
    for cases, old in chosen:
        for case, reply in zip(cases, old):
            if is_cased(case):
                continue
            reason = json.loads(bytes.fromhex(reply['record']))['reason'][:24] if reply['record'] else base.verdict(reply)
            out.setdefault((case['id'].split('-')[0], base.verdict(reply), reason), case)
    return list(out.values())


CHAINS = {
    'folder': 'git -C chain/d{n} status', 'folder-second': 'git -C sub -C ../chain/d{n} status', 'path': 'git add chain/d{n}/a.txt', 'move': 'git mv safe.txt chain/d{n}/x', 'output': 'git format-patch -1 -o chain/d{n}/x', 'joined': 'git format-patch -1 -ochain/d{n}/x', 'operand': 'git format-patch -1 -- ./chain/l{n}', 'words': 'git -C sub log -- ../chain/l{n}',
    'input': 'git commit -F chain/r{n}/msg.md', 'hub': git_cases.CREATE + ' < chain/r{n}/msg.md', 'script': 'bash {wt}/chain/p{n}/skills/do-task/scripts/diff-snapshot.sh', 'place': 'bash {pr}/skills/do-task/scripts/diff-snapshot.sh --cwd chain/d{n}',
}
CHAIN_STEPS = (1, 40, 41)
DEEP_STEPS = (1, 980, 983, 984, 985, 986, 1300)


def chains(world, legacy):
    out = git_cases.Cases(world, legacy, 'G8')
    for name, text in CHAINS.items():
        for step in CHAIN_STEPS:
            out.add(f'chain-{name}-{step}', text.replace('{n}', str(step)))
    for step in DEEP_STEPS:
        # 作業フォルダとプラグインの場所は、1 段ずつの検査を通らない。
        for name, text in {'status': 'git status', 'add': 'git add safe.txt', 'folder': 'git -C sub status', 'gh': 'gh auth status', 'script': 'bash {pr}/skills/do-task/scripts/diff-snapshot.sh'}.items():
            out.add(f'chain-cwd-{name}-{step}', text, cwd=f'chain/w{step}')
            out.add(f'chain-plugin-{name}-{step}', text, plugin=str(world.wt / f'chain/p{step}'))
    return out.rows


def children_of(pid):
    done = subprocess.run(['ps', '-ax', '-o', 'pid=,ppid='], stdout=subprocess.PIPE, timeout=30, check=True)
    pairs = [tuple(map(int, line.split())) for line in done.stdout.splitlines()]
    return [child for child, parent in pairs if parent == pid]


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def interrupt(launcher, side, case):
    """判定が子の終わりを待っている間に、中止の信号を送る。子が残らないことも見る。"""
    log = launcher.folder / f'interrupt-{side}-{case["id"]}'
    env = {**case['env'], 'FAKE_GIT_LOG': str(log)}
    command, record = launcher.spec(side, launcher.argv(side), env)
    with subprocess.Popen(command, cwd=launcher.world.start, env={'LANG': 'C.UTF-8'}, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True) as child:
        try:
            child.stdin.write(case['stdin'])
            child.stdin.close()
            deadline = time.monotonic() + 30
            # 待たせる子の記録まで待つ。その前の、すぐ終わる子の記録で信号を送ると、待っていない時点になる。
            while not log.exists() or log.read_bytes().count(b'\n') < case['started']:
                if time.monotonic() > deadline or child.poll() is not None:
                    raise Mismatch(f'{case["id"]}({side}): 子が起動しない')
                time.sleep(0.01)
            below = children_of(child.pid)
            os.kill(child.pid, signal.SIGINT)
            code = child.wait(timeout=20)
            stdout, stderr = child.stdout.read(), child.stderr.read()
        finally:
            if child.poll() is None:
                child.kill()
    left = [pid for pid in below if alive(pid)]
    return {'exit': code, 'stdout': stdout.hex(), 'last': stderr.decode(errors='replace').splitlines()[-1:], 'record': base.take_record(record), 'children': len(below), 'left': len(left)}


def interrupts(world, legacy):
    out = git_cases.Cases(world, legacy, 'G8')
    path = f'{world.bin / "fake"}:{world.env["PATH"]}'
    for name in ('index', 'tree'):
        out.add(f'interrupt-{name}', 'git add safe.txt', PATH=path, FAKE_GIT_PLAN=json.dumps({name: {'sleep': 2.5}}))
    out.add('interrupt-config', 'git -C sub format-patch -1', PATH=path, FAKE_GIT_PLAN=json.dumps({'config': {'sleep': 2.5}}))
    # origin の確かめの子が、偽の `git` を待っている間。
    push = git_cases.push_words(legacy.SAFE_PUSH_PREFIX, '--no-follow-tags', '--recurse-submodules=no', 'origin', f'{git_cases.REF}:{git_cases.REF}')
    out.add('interrupt-origin', push, PATH=path, FAKE_GIT_PLAN=json.dumps({'other': {'sleep': 2.5}}))
    for case in out.rows:
        case['started'] = 2 if case['id'].endswith('interrupt-tree') else 1
    return out.rows


def lanes(launcher, count):
    """1 件ごとの起動の置き場。並べて流しても、記録の番号を取り合わない。"""
    out = []
    for _ in range(count):
        launcher.serial += 1
        lane = base.Launcher(launcher.world)
        lane.folder = launcher.folder / f'lane-{launcher.serial}'
        lane.folder.mkdir()
        out.append(lane)
    return out


def single_group(tally, world, legacy, chosen):
    launcher = base.Launcher(world)
    cases = representatives(chosen)
    if base.IS_MAC:
        cases = cases[::3]
    # 旧版の再帰の上限は、包む側の深さで変わる。リンクの連なりの件は、本物の hook の形(固定の読み込み器)で起動して比べる。
    base.PLUGIN, kept = world.pr, base.PLUGIN
    try:
        hook = base.Hook(launcher)
    finally:
        base.PLUGIN = kept

    def pair(work):
        case, lane = work
        if '-chain-' in case['id']:
            held = copy.copy(hook)
            held.launcher = lane
            return held(case), lane('native', case)
        return lane('legacy', plain(case)), lane('native', plain(case))
    cases += chains(world, legacy)
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        replies = list(pool.map(pair, zip(cases, lanes(launcher, len(cases)))))
    for case, (old, new) in zip(cases, replies):
        base.compare_single(tally, case, old, new, group='G8')
    for case in interrupts(world, legacy):
        old, new = interrupt(launcher, 'legacy', case), interrupt(launcher, 'native', case)
        if old['exit'] != -signal.SIGINT or old['stdout'] or old['record'] or not old['children']:
            raise Mismatch(f'{case["id"]}: 旧版が信号で終わらない: {old}')
        tally.verdicts['G8']['interrupt'] += 1
        if new['left'] or any(old[name] != new[name] for name in ('exit', 'stdout', 'record', 'last')):
            tally.add(CATEGORIES[4], case, old, new)


def plain(case):
    """1 件ずつの起動では、偽の `git` の記録を使わない(答えだけを使う)。"""
    if 'FAKE_GIT_PLAN' not in case['env']:
        return case
    return {**case, 'env': {**case['env'], 'FAKE_GIT_LOG': '/dev/null'}}


# ---------------------------------------------------------------- ソースの照らし

def held_text(source, legacy):
    """環境の照合の固定の本文が、旧版の値と同じか。Rust の生の文字列をそのまま読む。"""
    opening, closing = 'r##"', '"##'
    if source.count(opening) != 1:
        raise Mismatch('固定の本文が、Rust のソースにちょうど 1 つ無い')
    start = source.index(opening) + len(opening)
    if source[start:source.index(closing, start)] != legacy.ENVIRONMENT_LOADER:
        raise Mismatch('環境の照合の固定の本文が、旧版と違う')


def raise_sites(source):
    """R4P-2 が受け持つ関数の `raise` の文の行。"""
    out = set()
    names = ('environment_command', 'check_script_places')
    for top in ast.parse(source).body:
        if isinstance(top, ast.FunctionDef) and (top.name in names or top.name.startswith(('git_', 'check_git', '_check_git', 'check_gh', 'review_'))):
            out |= {node.lineno for node in ast.walk(top) if isinstance(node, ast.Raise)}
    return out


def check_raises(reached, source):
    lines = source.split('\n')
    known = set()
    for text in UNREACHABLE:
        found = [number for number, line in enumerate(lines, 1) if line.strip() == text]
        if len(found) != 1:
            raise Mismatch(f'届かない行の字面が、旧版にちょうど 1 か所に無い: {text}')
        known.add(found[0])
    missed = raise_sites(source) - reached
    if missed != known:
        raise Mismatch('拒否の行の網羅が違う: ' + '・'.join(f'{number}: {lines[number - 1].strip()[:90]}' for number in sorted(missed ^ known)))
    return len(raise_sites(source)) - len(known)


# ---------------------------------------------------------------- 流す

def run_self_checks():
    module = base.load_module(HERE / 'test_loop_permission_git_native.py', 'loop_permission_git_comparator_tests')
    module.subject = sys.modules[__name__]
    result = unittest.TextTestRunner(stream=sys.stderr, verbosity=1).run(unittest.defaultTestLoader.loadTestsFromModule(module))
    if not result.wasSuccessful() or result.testsRun != SELF_CHECKS or result.skipped:
        raise Mismatch(f'比較器自身の検査が通らない(失敗 {len(result.failures)}・エラー {len(result.errors)}・skip {len(result.skipped)}・件数 {result.testsRun}。決まりは {SELF_CHECKS} 件)')
    return result.testsRun


class Scene:
    """使い捨ての場面。終わったら、自分が作ったフォルダだけを消す。"""

    def __init__(self, legacy):
        self.legacy = legacy

    def __enter__(self):
        self.folder = tempfile.mkdtemp(prefix='r4p2-')
        self.world = git_world.GitWorld(Path(self.folder) / 'w', base.PLUGIN, self.legacy)
        return self.world

    def __exit__(self, *_):
        self.world.close()
        os.rmdir(self.folder)


TABLES = {'G1': git_cases.options, 'G2': git_cases.pathspecs, 'G3': git_cases.fakes, 'G4': git_cases.pushes, 'G5': git_cases.hub, 'G6': git_cases.environments}


def settings(argv):
    parser = argparse.ArgumentParser(description='R4P-2 の比較器')
    parser.add_argument('--fixture', required=True)
    parser.add_argument('--legacy', type=Path, default=base.LEGACY, help='旧版の置き場(どこに置いても、SHA-256 が固定した値と同じ物だけを使う)')
    parser.add_argument('--seed', type=int)
    parser.add_argument('--count', type=int, help='組 G7 の件数(--seed か --groups のときだけ)')
    parser.add_argument('--groups', help='一部の組だけを流す(例: G1,G4)。合格に数えない')
    parser.add_argument('--as-darwin', action='store_true', help='Mac の件数を Linux で流す(模擬。合格に数えず、終了 3)')
    args = parser.parse_args(argv)
    counted = args.count is not None
    if (counted and (args.count < 1 or (args.seed is None and args.groups is None))) or (args.seed is not None and args.groups):
        parser.error('--count は 1 以上で、--seed か --groups と一緒に使う。--seed と --groups は一緒に使わない')
    args.chosen = set(args.groups.split(',')) if args.groups else {'G7'} if args.seed is not None else set(GROUPS)
    if args.chosen - set(GROUPS):
        parser.error(f'--groups は {"・".join(GROUPS)} を , で区切る')
    return args


# 比較器が書く置き場。判定の前後の照らしから外す。
SKIP = ('/logs', '/launch', '/hook-home', '/hook-copy')


def main(argv=None):
    args = settings(argv)
    base.python_requirements()
    base.LEGACY, base.LEGACY_SHA256 = args.legacy.resolve(), LEGACY_SHA256
    base.legacy_requirements(base.LEGACY)
    source = legacy_source(base.LEGACY)
    legacy = base.load_module(base.LEGACY, 'r4p2_legacy')
    simulated = args.as_darwin and not base.IS_MAC
    base.IS_MAC = base.IS_MAC or args.as_darwin
    system = 'Mac' if base.IS_MAC else 'Linux'
    base.FIXTURE, base.DRIVER = base.fixture_path(args.fixture), FIXTURES / 'git_driver.py'
    started = time.monotonic()
    partial, fixed = args.groups is not None, args.seed is None and args.groups is None
    base.DEADLINE = started + INNER_TIMEOUT if fixed else None
    checks = run_self_checks() if fixed else 0
    held_text((SOURCES / 'environment.rs').read_text(encoding='utf-8'), legacy)
    laps, tally, chosen = [('自己検査', time.monotonic() - started)], base.Tally(), []
    with Scene(base.LEGACY) as world:
        batches = Batches(world)

        def lap(name):
            laps.append((name, time.monotonic() - started - sum(seconds for _, seconds in laps)))
        lap('場面')
        tables = {name: make(world, legacy) for name, make in TABLES.items() if name in args.chosen or 'G8' in args.chosen}
        # 組 G4 の偽の `git` の件も、起動の記録を取る。
        before = base.scene.snapshot(world.base, skip=SKIP)
        for name, cases in tables.items():
            chosen.append(table_group(tally, batches, world, name, thinned(cases, STRIDE.get(name, 1)) if base.IS_MAC else cases))
            lap(name)
        if 'G7' in args.chosen:
            random_group(tally, batches, world, legacy, SEED if args.seed is None else args.seed, args.count or COUNTS[system])
            lap('G7')
        if 'G8' in args.chosen:
            single_group(tally, world, legacy, chosen)
            lap('G8')
        if base.scene.snapshot(world.base, skip=SKIP) != before:
            raise Mismatch('判定の前後で、場面のフォルダが変わった')
        if world.mark.exists():
            raise Mismatch(f'起動してはならない道具が動いた: {world.mark.read_text().split()}')
    tally.report()
    total = sum(sum(counter.values()) for counter in tally.verdicts.values())
    for name in sorted(tally.verdicts):
        print(f'R4P-2: 組 {name}: {sum(tally.verdicts[name].values())} 件({base.counts_text(tally.verdicts[name])})')
    print(f'R4P-2: {tally.summary()}')
    print(f'R4P-2: 時間 {time.monotonic() - started:.1f} 秒(' + '・'.join(f'{name} {seconds:.1f}' for name, seconds in laps) + ')')
    if partial:
        print(f'R4P-2: 部分実行(合格に数えない): 組 {args.groups}・{total} 件・不一致 {tally.total} 件')
        return 1 if tally.total else 0
    if tally.total:
        raise Mismatch(f'不一致 {tally.total} 件')
    if fixed:
        print(f'R4P-2: 旧版の拒否の行 {check_raises(tally.lines, source)} か所を通した(届かない {len(UNREACHABLE)} か所は理由つき)・比較器自身の検査 {checks} 件')
        found = {name: dict(tally.verdicts[name]) for name in GROUPS}
        if EXPECTED.get(system) != found:
            raise Mismatch(f'{system} の件数が固定した値と違う: {found}(固定 {EXPECTED.get(system)})')
    if simulated and fixed:
        print('R4P-2: Mac の模擬の合格(合格に数えない)')
        return 3
    print('R4P-2: 合格' if fixed else 'R4P-2(別の種): 不一致 0')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (Mismatch, RuntimeError) as error:
        print(f'R4P-2: 不合格: {error}')
        sys.exit(1)
