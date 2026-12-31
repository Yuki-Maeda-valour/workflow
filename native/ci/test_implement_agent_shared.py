#!/usr/bin/env python3
"""implement-agent と review-agent の変異の道具の共通の部品(agent_mutations.py)の自己検査(#582)。旧版も Rust も起動せず、
次を確かめる。
- `--shard` の組を全部足すと、元の一覧とちょうど同じになる(漏れも重なりも無い)。
- 検出に数えるのは、結果の違いが在るときだけ(時間切れと比較器の例外だけの不一致は数えない)。
- `--shard` か `--only` を付けた回は、合格の行も終了値 0 も出さない。
- 変異はコピーの中だけで当て、必ず元へ戻す。同じビルドの置き場を 2 つの回で使わない。
- 両側で確かめる変異(agent_shared_mutations.py)が、共用の名前の全部に在り、狙ったケースが在る。片方の側だけの検出は合格にしない。
- 共用の部品の写しが、各側のファイルへ戻っていない(わざと写しを足したソースでは不合格になる)。
- 比較器の、FIFO の `open` で待つかの見張りが、眠っている所を正しく見分ける。

    python3 -B -m unittest discover -s native/ci -p 'test_implement_agent_shared.py'
"""
import argparse
import contextlib
import dataclasses
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import agent_mutations as shared  # noqa: E402
import agent_shared_mutations as both  # noqa: E402
import check_implement_agent as check_args  # noqa: E402
import check_implement_agent_run as check_run  # noqa: E402
import check_review_agent as check_review  # noqa: E402
import check_review_agent_run as check_review_run  # noqa: E402
import implement_agent_mutations as implement  # noqa: E402
import review_agent_mutations as review  # noqa: E402

LISTS = {('implement', 'args'): 61, ('implement', 'run'): 59, ('review', 'args'): 42, ('review', 'run'): 56}
TOOLS = {'implement': implement, 'review': review}


def names(items):
    return [item['name'] for item in items]


def result_text(count, mismatches, real):
    return (f'P: 不一致のうち、結果の違いが在るケース: {real} 件\n' if real is not None else '') + (
        f'P: 部分実行(合格に数えない): {count} 件・不一致 {mismatches} 件\n')


def comparator_prints(text):
    return mock.patch.object(shared.subprocess, 'run', lambda *a, **k: subprocess.CompletedProcess(a, 1, text.encode(), b''))


class SelectionTest(unittest.TestCase):
    def test_the_number_of_mutations_is_fixed(self):
        for (tool, chosen), count in LISTS.items():
            with self.subTest(tool=tool, chosen=chosen):
                kind = TOOLS[tool].SETS[chosen]
                self.assertEqual((kind.expected, len(shared.load(kind))), (count, count))

    def test_all_shards_together_are_exactly_the_list(self):
        for tool, chosen in LISTS:
            items = shared.load(TOOLS[tool].SETS[chosen])
            for total in range(1, len(items) + 1):
                with self.subTest(tool=tool, chosen=chosen, total=total):
                    parts = [names(shared.select(items, part=(index, total))) for index in range(total)]
                    self.assertEqual(sorted(name for part in parts for name in part), sorted(names(items)))
                    self.assertLessEqual(max(map(len, parts)) - min(map(len, parts)), 1)

    def test_a_shard_without_mutations_is_an_error(self):
        items = shared.load(implement.SETS['args'])
        with self.assertRaises(SystemExit):
            shared.select(items, part=(len(items), len(items) + 1))

    def test_the_shard_argument(self):
        self.assertEqual([shared.shard(text) for text in ('0/1', '0/4', '3/4')], [(0, 1), (0, 4), (3, 4)])
        for text in ('4/4', '1/0', '0/0', '-1/4', '1', '1/4/2', 'a/b', '', ' 0/4', '0/4\n'):
            with self.subTest(text), self.assertRaises(argparse.ArgumentTypeError):
                shared.shard(text)

    def test_only_picks_a_symbol_or_the_head_of_a_name(self):
        items = [{'name': name} for name in ('r1-abc', 'r10-abc', 'r2-xyz', 'd-long-name', 'd-other')]
        for only, wanted in (('r1', ['r1-abc']), ('r1,r2', ['r1-abc', 'r2-xyz']), ('d', ['d-long-name', 'd-other']), ('d-long', ['d-long-name']),
                             ('d,d-long', ['d-long-name', 'd-other'])):
            with self.subTest(only):
                self.assertEqual(names(shared.select(items, only)), wanted)
        for only in ('r', 'r1,zz', '', 'd-none'):
            with self.subTest(only), self.assertRaises(SystemExit):
                shared.select(items, only)
        self.assertEqual(names(shared.select(items, 'r1,r2,d', (1, 2))), ['r2-xyz', 'd-other'])


class DetectionTest(unittest.TestCase):
    def test_only_a_difference_of_results_is_a_detection(self):
        self.assertIsNone(shared.survived('x', shared.Outcome(9, 3, 1, '')))
        self.assertIn('生き残った', shared.survived('x', shared.Outcome(9, 0, 0, '')))
        self.assertIn('検出に数えない', shared.survived('x', shared.Outcome(9, 3, 0, '')))

    def test_the_comparator_line_is_read_and_required(self):
        with comparator_prints(result_text(9, 3, 1)):
            outcome = shared.comparator('/c.py', '/x', 'g')
        self.assertEqual((outcome.count, outcome.mismatches, outcome.real), (9, 3, 1))
        with comparator_prints(result_text(9, 3, None)), self.assertRaises(AssertionError):
            shared.comparator('/c.py', '/x', 'g')

    def test_the_heads_of_the_implement_comparators(self):
        """比較器が今出す文の頭と、検出に数えない頭の一覧が合っている。"""
        timeout = check_args.compare_sides(None, None, *(mock.Mock(timed_out=late) for late in (False, True)))
        self.assertEqual(len(timeout), 1)
        with mock.patch.object(check_args, 'run_side', side_effect=RuntimeError('x')), tempfile.TemporaryDirectory() as folder:
            broken = check_args.run_case(check_args.group_arguments()[0], Path(folder) / 'c')[0]
        self.assertEqual(len(broken), 1)
        only = {'g/a': timeout, 'g/b': broken, 'g/c': []}
        self.assertEqual(check_args.differing(only), [])
        self.assertEqual(check_args.differing({**only, 'g/d': ['終了値: 旧版 0・Rust 1'], 'g/e': [*timeout, 'stderr が違う']}), ['g/d', 'g/e'])
        for text in (check_args.KEPT_OPENING, check_args.LEFT_WRITER):      # 時間でなく、眠っている所で見分けた違い。
            self.assertEqual(check_args.differing({**only, 'g/d': [text]}), ['g/d'])
            self.assertEqual(check_run.differing({**only, 'g/d': [text]}), ['g/d'])
            self.assertEqual(check_review.differing({**only, 'g/d': [text]}), ['g/d'])
        late = {**only, 'g/f': ["用意が最後まで間に合わない: ['x']"], 'g/h': ['流し直しても上限を超えた: x']}
        self.assertEqual(check_run.differing(late), [])
        self.assertEqual(check_run.differing({**late, 'g/i': [*late['g/f'], 'stdout が違う']}), ['g/i'])

    def test_the_heads_are_written_in_the_run_comparator(self):
        source = (HERE / 'check_implement_agent_run.py').read_text(encoding='utf-8')
        for head in check_run.NO_RESULT:
            if head != '時間切れ':      # この文は、共用の compare_sides が出す(上のテスト)。
                self.assertRegex(source, r"\[f'" + re.escape(head))

    def test_only_a_sleep_in_the_open_of_a_fifo_is_seen(self):
        """FIFO の open で眠るプロセスは真(Mac では、見分ける物が無いので偽)、ほかの所で眠るプロセスと終わったプロセスは偽。"""
        with tempfile.TemporaryDirectory() as folder:
            os.mkfifo(f'{folder}/fifo')
            for text, wanted in ((f'open({folder + "/fifo"!r})', check_args.LINUX), ('import time; time.sleep(60)', False), ('pass', False)):
                with self.subTest(text), mock.patch.object(check_args, 'TIMEOUT', 3):
                    process = subprocess.Popen([sys.executable, '-c', text])
                    try:
                        self.assertEqual(check_args.still_opening(process, 0.5), wanted)
                    finally:
                        process.kill()
                        process.wait()


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name)

        def small(base):
            (base / 'copy/native').mkdir(parents=True)
            (base / 'copy/a.rs').write_text('one two', encoding='utf-8')
            return base / 'copy'
        patch = mock.patch.object(shared, 'copy_native', small)
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_copy_is_restored_and_removed(self):
        with shared.Workspace(self.root) as space:
            path, base = space.copy / 'a.rs', space.base
            with self.assertRaises(ValueError), space.mutated({'file': 'a.rs', 'old': 'one', 'new': 'three'}):
                self.assertEqual(path.read_text(encoding='utf-8'), 'three two')
                raise ValueError
            self.assertEqual(path.read_text(encoding='utf-8'), 'one two')
            for old in ('none', 'o'):
                with self.subTest(old), self.assertRaises(AssertionError), space.mutated({'file': 'a.rs', 'old': old, 'new': 'x'}):
                    self.fail('当たる所が 1 か所でない変異を当てた')
        self.assertFalse(base.exists())

    def test_a_given_target_is_kept_and_not_shared(self):
        target = self.root / 'target'
        with shared.Workspace(self.root, target), self.assertRaises(SystemExit):
            with shared.Workspace(self.root, target):
                self.fail('使用中の置き場を使った')
        self.assertTrue(target.is_dir())
        self.assertEqual([path.name for path in self.root.iterdir()], ['target'])
        with shared.Workspace(self.root, target):
            pass

    def test_two_workspaces_are_separate(self):
        with shared.Workspace(self.root) as a, shared.Workspace(self.root) as z:
            self.assertNotEqual(a.copy, z.copy)
            self.assertNotEqual(a.target, z.target)

    def test_one_cargo_builds_both_examples(self):
        seen = []

        def cargo(args, **options):
            seen.append((args, options['cwd'], options['env']['CARGO_TARGET_DIR']))
            return mock.Mock(returncode=0)
        with shared.Workspace(self.root) as space, mock.patch.object(shared.subprocess, 'run', cargo):
            built = space.build('implement_agent_contract', 'review_agent_contract')
            self.assertEqual(built, [space.target / 'debug/examples' / name for name in ('implement_agent_contract', 'review_agent_contract')])
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][0][-4:], ['--example', 'implement_agent_contract', '--example', 'review_agent_contract'])
        self.assertEqual(seen[0][1:], (space.copy / 'native', str(space.target)))

    def test_the_target_is_outside_the_repository(self):
        self.assertEqual(shared.target_path('/x/target'), Path('/x/target'))
        for text in ('target', str(shared.ROOT), str(shared.ROOT / 'native/target')):
            with self.subTest(text), self.assertRaises(argparse.ArgumentTypeError):
                shared.target_path(text)


class RunTest(unittest.TestCase):
    """道具の本体を、偽の比較器と偽のビルドで最後まで流す。"""

    def go(self, tool, args, outcomes, build=None):
        """outcomes は、変異の後の比較器の結果(変異の名前 → (件数, 不一致, 結果の違い)。無ければ見つける)。"""
        now = []

        @contextlib.contextmanager
        def mutated(_, item):
            now.append(item['name'])
            try:
                yield
            finally:
                now.pop()

        def compared(checker, fixture, group, case=None, repeat=None):
            return shared.Outcome(*(outcomes.get(now[0], (9, 2, 1)) if now else outcomes.get('before', (9, 0, 0))), 'tail')
        out, err = io.StringIO(), io.StringIO()
        with tempfile.NamedTemporaryFile() as fixture, contextlib.ExitStack() as stack:
            Path(fixture.name).chmod(0o700)
            for name, value in (('comparator', compared), ('copy_native', lambda base: base), ('check_host', lambda: None)):
                stack.enter_context(mock.patch.object(shared, name, value))
            stack.enter_context(mock.patch.object(shared.Workspace, 'mutated', mutated))
            stack.enter_context(mock.patch.object(shared.Workspace, 'build', build or (lambda _, example: ['/built'])))
            stack.enter_context(contextlib.redirect_stdout(out))
            stack.enter_context(contextlib.redirect_stderr(err))
            code = tool.main(['--fixture', fixture.name, *args])
        return code, out.getvalue().splitlines(), err.getvalue()

    def test_only_a_whole_run_is_a_pass(self):
        for (tool, chosen), count in LISTS.items():
            first = shared.load(TOOLS[tool].SETS[chosen])[0]['name']
            for args, wanted in (([], 0), (['--shard', '0/2'], 3), (['--shard', '0/1'], 3), (['--only', first], 3)):
                with self.subTest(tool=tool, chosen=chosen, args=args):
                    code, lines, _ = self.go(TOOLS[tool], ['--set', chosen, *args], {})
                    self.assertEqual(code, wanted)
                    self.assertEqual('合格: ' in lines[-1], wanted == 0)
                    self.assertIn(f'合格: {count} 件' if wanted == 0 else '部分実行(合格に数えない): ', lines[-1])

    def test_a_missed_mutation_fails_the_run(self):
        first = shared.load(implement.SETS['args'])[0]['name']
        for outcome, text in (((9, 0, 0), '生き残った'), ((9, 1, 0), '検出に数えない')):
            for args in ([], ['--only', first]):
                with self.subTest(outcome=outcome, args=args):
                    code, lines, errors = self.go(implement, args, {first: outcome})
                    self.assertEqual((code, lines[-1]), (1, f'{implement.PREFIX}: 不合格: 1 件'))
                    self.assertIn(text, errors)

    def test_a_bad_start_stops_the_run(self):
        for before in ((0, 0, 0), (9, 1, 0), (9, 1, 1)):
            with self.subTest(before):
                code, lines, errors = self.go(implement, ['--only', 'a'], {'before': before})
                self.assertEqual(code, 1)
                self.assertIn('変異の前の比較器が', errors)
                self.assertFalse([line for line in lines if '結果の違い' in line])

    def test_a_broken_build_is_one_failure_and_the_rest_go_on(self):
        calls = []

        def build(_, example):
            calls.append(example)
            if len(calls) == 1:
                raise AssertionError('変異のビルドが通らない: x')
            return ['/built']
        code, lines, errors = self.go(implement, ['--only', 'a,b'], {}, build)
        self.assertEqual((code, lines[-1], len(calls)), (1, f'{implement.PREFIX}: 不合格: 1 件', 2))
        self.assertIn('ビルドが通らない', errors)


class LoadTest(unittest.TestCase):
    def test_a_broken_implement_list_is_found(self):
        """review 側の一覧の壊し方は test_review_agent.py が確かめる。"""
        kind = implement.SETS['run']
        items = shared.load(kind)
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder)

            def write(change):
                for index, item in enumerate(items):
                    (target / f'{item["name"]}.json').write_text(json.dumps({**item, **(change if index == 0 else {})}), encoding='utf-8')
            write({})
            self.assertEqual(shared.load(kind, target), items)
            for change in ({'more': 1}, {'group': '無い群'}, {'name': 'other'}, {'old': ''}, {'old': None}, {'new': items[0]['old']}):
                write(change)
                with self.subTest(change), self.assertRaises(SystemExit):
                    shared.load(kind, target)
            write({})
            with self.assertRaises(SystemExit):
                shared.load(dataclasses.replace(kind, optional=frozenset({'case'})), target)
            (target / f'{items[0]["name"]}.json').unlink()
            with self.assertRaises(SystemExit):
                shared.load(kind, target)


class SharedListTest(unittest.TestCase):
    """両側で確かめる変異の一覧。"""

    def test_every_shared_name_has_a_mutation(self):
        items = both.load()
        self.assertEqual({name for item in items for name in (item['function'], *item['covers'])}, {name for names in both.NAMES.values() for name in names})
        self.assertEqual([item['name'] for item in items if 'exception' in item], ['s-default-world'])

    def test_every_mutation_hits_one_place(self):
        kinds = [kind for sets in TOOLS.values() for kind in sets.SETS.values()]
        for item in (*both.load(), *(item for kind in kinds for item in shared.load(kind))):
            with self.subTest(item['name']):
                self.assertEqual((shared.ROOT / item['file']).read_text(encoding='utf-8').count(item['old']), 1)

    def test_the_aimed_cases_exist(self):
        checkers = {('implement', 'args'): check_args, ('implement', 'run'): check_run, ('review', 'args'): check_review, ('review', 'run'): check_review_run}
        cases = {}
        for key, checker in checkers.items():
            for group in checker.GROUPS:
                for case in group():
                    cases.setdefault((*key, case.group), []).append(case.name)
        self.assertEqual({key: sorted({group for *at, group in cases if tuple(at) == key}) for key in checkers},
                         {key: sorted(TOOLS[key[0]].SETS[key[1]].groups) for key in checkers})
        aims = [(side, item[side]['set'], item[side]['group'], item[side].get('case', ''), item['name']) for item in both.load() for side in both.SIDES if item[side]]
        aims += [(*key, item['group'], item.get('case') or '', item['name']) for key in checkers for item in shared.load(TOOLS[key[0]].SETS[key[1]])]
        for side, kind, group, case, name in aims:
            with self.subTest(name, side=side):
                self.assertTrue(any(case in found for found in cases[side, kind, group]), case)

    def test_a_broken_list_is_found(self):
        items = both.load()
        plain, odd = (next(item for item in items if ('exception' in item) == wanted) for wanted in (False, True))
        bad = {'side': None, 'reason': 'x'}
        changes = [(plain, change) for change in (
            {'more': 1}, {'name': 'other'}, {'old': ''}, {'new': plain['old']}, {'function': '無い名前'}, {'covers': ['無い名前']},
            {'file': f'{both.PLACE}/args.rs'}, {'review': None}, {'implement': {'set': 'args', 'group': '無い群'}}, {'implement': {'set': '無い組', 'group': '引数'}},
            {'implement': {**plain['implement'], 'more': 1}}, {'exception': bad}, {'review': None, 'exception': {'reason': '', 'tests': {'review': 'x'}}})]
        changes += [(odd, change) for change in ({'exception': bad}, {'exception': {**odd['exception'], 'tests': {'review': 'x'}}})]
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder)

            def write(item, change):
                (target / f'{item["name"]}.json').write_text(json.dumps({**item, **change}), encoding='utf-8')
            for item in items:
                write(item, {})
            self.assertEqual(both.load(target), items)
            for item, change in changes:
                write(item, change)
                with self.subTest(change), self.assertRaises(SystemExit):
                    both.load(target)
                write(item, {})
            (target / f'{odd["name"]}.json').unlink()
            with self.assertRaises(SystemExit):
                both.load(target)

    def go(self, args, found=(9, 2, 1), side=None, tests=lambda now: not now):
        """偽の比較器・ビルド・単体テストで流す。found は、変異の後の side の結果(ほかは見つける)。"""
        now = []

        @contextlib.contextmanager
        def mutated(_, item):
            now.append(item['name'])
            yield
            now.pop()

        def compared(at, target, fixture):
            return shared.Outcome(*((9, 0, 0) if not now else found if at == side else (9, 2, 1)), 'tail')
        out = io.StringIO()
        with tempfile.NamedTemporaryFile() as fixture, contextlib.ExitStack() as stack:
            Path(fixture.name).chmod(0o700)
            for place, name, value in ((both, 'compare', compared), (both, 'unit_test', lambda *_: tests(now)), (shared, 'copy_native', lambda base: base),
                                       (shared, 'check_host', lambda: None), (shared.Workspace, 'mutated', mutated),
                                       (shared.Workspace, 'build', lambda _, *examples: examples)):
                stack.enter_context(mock.patch.object(place, name, value))
            stack.enter_context(contextlib.redirect_stdout(out))
            stack.enter_context(contextlib.redirect_stderr(out))
            return both.main(['--implement', fixture.name, '--review', fixture.name, *args]), out.getvalue()

    def test_both_sides_must_find_it(self):
        self.assertEqual(self.go([])[0], 0)
        self.assertEqual(self.go(['--shard', '0/2'])[0], 3)
        for side in both.SIDES:
            for found in ((9, 0, 0), (9, 1, 0)):
                with self.subTest(side=side, found=found):
                    code, text = self.go(['--only', 'a-quote'], found, side)
                    self.assertEqual(code, 1)
                    self.assertIn(f'a-quote-open({side})', text)

    def test_the_unit_test_of_an_exception_must_fail(self):
        self.assertEqual(self.go(['--only', 's-default'])[0], 3)
        for tests, text in ((lambda now: True, '落ちない'), (lambda now: False, '変異の前の単体テスト')):
            code, printed = self.go(['--only', 's-default'], tests=tests)
            self.assertEqual(code, 1)
            self.assertIn(text, printed)


COMMANDS = shared.ROOT / 'native/crates/cli/src/commands'
SIDE_FILES = frozenset({'args.rs', 'mod.rs', 'state.rs', 'record.rs', 'judge.rs', 'sites.rs', 'execute.rs', 'tests.rs', 'tests/run.rs'})
LONG = 10      # この行数から、中身が同じ関数を写しと見なす。
ITEM = re.compile(r'( *)(?:pub(?:\([^)]*\))? )?(?:(?:const|async|unsafe|extern "C") )*(fn|const|static|struct|enum|type) (?:mut )?(\w+)')
IMPL = re.compile(r'( *)impl(?:<[^>]*>)? (?:.* for )?(\w+)')


def ends(line, indent, word, first):
    """定義の終わりの行か。複数行の引数の並びの終わり(`) -> … {`)は、終わりに数えない。"""
    line = line.rstrip()
    if first:
        return line.endswith((';', '}'))
    return line.startswith(indent + '}') or line.endswith(';') and (word != 'fn' or line.startswith(indent + ')'))


def definitions(text):
    """rustfmt の形のソースの定義の一覧: (型::名前, 種類, 行の並び)。字下げで、囲む `impl` と定義の終わりを決める。"""
    lines, found, inside = text.split('\n'), [], []
    for index, line in enumerate(lines):
        while inside and line.startswith(inside[-1][0] + '}') and len(line) - len(line.lstrip()) == len(inside[-1][0]):
            inside.pop()
        kind = IMPL.match(line)
        if kind and line.rstrip().endswith('{'):
            inside.append(kind.groups())
            continue
        item = ITEM.match(line)
        if not item:
            continue
        indent, word, name = item.groups()
        end = index
        while end < len(lines) - 1 and not ends(lines[end], indent, word, end == index):
            end += 1
        found.append((f'{inside[-1][1]}::{name}' if inside and len(indent) > len(inside[-1][0]) else name, word, lines[index:end + 1]))
    return found


def body(lines, name):
    """比べる中身: コメントの行・空白・関数の名前を除く。"""
    kept = [line.strip() for line in lines if line.strip() and not line.strip().startswith('//')]
    return len(kept), re.sub(r'\s+', '', re.sub(rf'^.*?\bfn {name}\b', '', ' '.join(kept), count=1))


def returned_copies(commands):
    """共用の部品の写しが戻っている所と、分類の無いファイルの一覧(無ければ空)。"""
    problems, bodies = [], {}
    names = {name for listed in both.NAMES.values() for name in listed}
    mod = (commands / 'review_agent/mod.rs').read_text(encoding='utf-8')
    common = set(re.findall(r'#\[path = "\.\./implement_agent/([^"]+)"\]', mod))
    for side in ('implement_agent', 'review_agent'):
        for path in sorted((commands / side).rglob('*.rs')):
            name = path.relative_to(commands / side).as_posix()
            own = side == 'review_agent' or name in SIDE_FILES
            if not own and name not in common or own and side == 'implement_agent' and name in common:
                problems.append(f'{side}/{name}: 各側のファイルか、両側が読むファイルかの分類が無い')
            for item, word, lines in definitions(path.read_text(encoding='utf-8')):
                if own and item in names:
                    problems.append(f'{side}/{name}: 共用のファイルだけに在るべき {item} が在る')
                if word == 'fn':
                    count, text = body(lines, item.split('::')[-1])
                    if count >= LONG:
                        bodies.setdefault(text, []).append(f'{side}/{name}: {item}')
    return problems + [f'中身が同じ {LONG} 行以上の関数が 2 か所に在る: {places}' for places in bodies.values() if len(places) > 1]


class ReturnedCopyTest(unittest.TestCase):
    def test_no_copy_has_returned(self):
        self.assertEqual(returned_copies(COMMANDS), [])

    def test_the_shared_names_are_defined_where_the_list_says(self):
        for name, listed in both.NAMES.items():
            found = {item for item, _, _ in definitions((COMMANDS / 'implement_agent' / name).read_text(encoding='utf-8'))}
            with self.subTest(name):
                self.assertEqual(set(listed) - found, set())

    def test_every_function_of_the_common_files_is_listed(self):
        """`common_` のファイルへ足した関数に、変異の書き忘れが無い。まとめる前から共用だった関数(#582 の対象の外)は、ここに書く。"""
        older = {'common_run.rs': {'text', 'grep', 'enter', 'leave', 'make_unique', 'WordSearch::new', 'WordSearch::feed', 'WordSearch::kept',
                                   'WordSearch::end', 'WordSearch::scan', 'WordSearch::wants_more'}}
        for path in sorted((COMMANDS / 'implement_agent').glob('common_*.rs')):
            if path.name == 'common_tests.rs':
                continue
            found = {item for item, word, _ in definitions(path.read_text(encoding='utf-8')) if word == 'fn'}
            with self.subTest(path.name):
                self.assertEqual(found - set(both.NAMES[path.name]), older.get(path.name, set()))

    def test_a_returned_copy_is_found(self):
        long = 'fn {}(a: i32) -> i32 {{\n' + ''.join(f'    let a = a + {n};\n' for n in range(LONG)) + '    a\n}}\n'
        with tempfile.TemporaryDirectory() as folder:
            commands = Path(folder)
            for side in ('implement_agent', 'review_agent'):
                shutil.copytree(COMMANDS / side, commands / side)
            self.assertEqual(returned_copies(commands), [])
            for place, text, wanted in (
                    ('review_agent/args.rs', 'pub(super) fn usage(shell: &mut Shell) {}\n', 'usage が在る'),
                    ('implement_agent/tests/run.rs', 'mod more {\n    fn strerror() -> i32 {\n        1\n    }\n}\n', 'strerror が在る'),
                    ('review_agent/normalize/jq.rs', "const fn notice(site: Site, command: &'static [u8]) -> Notice {\n    todo!()\n}\n", 'notice が在る'),
                    ('implement_agent/mod.rs', 'impl World {\n    pub fn home(&self) -> Option<&[u8]> {\n        None\n    }\n}\n', 'World::home が在る'),
                    ('review_agent/mod.rs', 'impl Default for World {\n    fn default() -> Self {\n        todo!()\n    }\n}\n', 'World::default が在る'),
                    ('review_agent/sites.rs', 'const TOOL_TEXT: &[u8] = b"";\n', 'TOOL_TEXT が在る'),
                    ('review_agent/state.rs', long.format('one') + long.format('two'), '中身が同じ'),
                    ('implement_agent/new_part.rs', 'fn one() {}\n', '分類が無い')):
                path = commands / place
                before = path.read_text(encoding='utf-8') if path.exists() else None
                path.write_text((before or '') + text, encoding='utf-8')
                with self.subTest(place, wanted=wanted):
                    found = returned_copies(commands)
                    self.assertEqual(len(found), 1, found)
                    self.assertIn(wanted, found[0])
                path.unlink() if before is None else path.write_text(before, encoding='utf-8')
            # 同じ名前でも、型が違えば別の物(`Args` の `default` など)。
            path = commands / 'review_agent/args.rs'
            path.write_text(path.read_text(encoding='utf-8') + 'impl More {\n    fn home(&self) {}\n    fn default() -> Self {\n        todo!()\n    }\n}\n', encoding='utf-8')
            self.assertEqual(returned_copies(commands), [])


if __name__ == '__main__':
    unittest.main()
