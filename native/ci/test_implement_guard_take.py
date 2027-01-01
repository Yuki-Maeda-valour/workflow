#!/usr/bin/env python3
"""S3I-B の比較器(check_implement_guard_take.py)自身の検査。正しい例を先に通し、1 つずつを壊した結果を
すべて失敗と判定することを確かめる(壊した入口・時間切れ・実行不能・0 件・消した境界の印の終了値・版の違う文・
許す FAIL の外れ・Rust を通った行の不足)。プロセスを起動する検査は、観測器の自己検査と、偽の実行物を
--fixture に渡す 1 件だけ。"""
import collections
import copy
import dataclasses
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


# 比較器の中から流すときは、比較器が渡した自分を使う(読み込み直さない)。単独で流すときだけ読み込む。
C = sys.modules.get('implement_guard_take_subject') or load(HERE / 'check_implement_guard_take.py',
                                                           'check_implement_guard_take_under_test')
M = load(HERE / 'implement_guard_mutations.py', 'implement_guard_mutations_under_test')


def record(seq, tool, argv, *, env=(b'PATH=/x', b'HOME=/h'), fds=None, blk=(), ign=(), umask=0o77, cwd=b'/w/repo'):
    return {'seq': seq, 'tool': tool, 'argv': list(argv), 'env': list(env), 'cwd': cwd, 'exe': b'/o/bin/' + tool.encode(),
            'fds': fds if fds is not None else {0: {'kind': 'chr', 'flags': 0o100000, 'pos': 0, 'target': b'/dev/null'},
                                                1: {'kind': 'fifo', 'flags': 1, 'pos': None, 'target': b'pipe:[1]'}},
            'sigblk': tuple(blk), 'sigign': tuple(ign), 'umask': umask}


@dataclasses.dataclass
class FakeResult:
    code: int
    stdout: bytes
    stderr: bytes
    timed_out: bool = False


def good_pair(world):
    base = os.fsencode(str(world.base))
    state_old = str(world.base / 'state/dev-workflow/guard-AAAAAA')
    state_new = str(world.base / 'state/dev-workflow/guard-BBBBBB')

    def run(state, pid, pipe):
        out = b'STATE_DIR=' + os.fsencode(state) + b'\nMANIFEST_SHA256=ab\nOWNER_MARK=yes\n'
        records = [
            record(1, 'git', [b'git', b'-C', base + b'/repo', b'rev-parse', b'--show-toplevel']),
            record(2, 'git', [b'git', b'-C', os.fsencode(state) + b'/.work/config-parse', b'config', b'--file',
                              base + b'/repo/.git/config', b'--no-includes', b'--null', b'--get', b'core.k'],
                   # 旧版は普通のパイプ、Rust は名前つきパイプ(#596)
                   fds={1: {'kind': 'fifo', 'flags': 1, 'pos': None, 'target': b'pipe:[1]'} if state == state_old else
                        {'kind': 'fifo', 'flags': 1 | C.LARGEFILE, 'pos': None,
                         'target': os.fsencode(state) + b'/.work/config-stream-1-%d' % pid}}),
            record(3, 'cp', [b'cp', b'-a', b'--', b'./u1', os.fsencode(state) + b'/files/u1'],
                   fds={3: {'kind': 'file', 'flags': 0o100000, 'pos': 3, 'target': os.fsencode(state) + b'/.work/untracked.z'}}),
        ]
        for r in records:
            for fd in r['fds'].values():
                fd['target'] = fd['target'].replace(b'pipe:[1]', b'pipe:[%d]' % pipe)
        tree = {b'manifest.tsv': (stat.S_IFREG, 0o600, b'T\t644\tab\t/w/t.md\n'), b'.': (stat.S_IFDIR, 0o700, b'')}
        mark = (0o600, 1, [b'version\t1', b'guard_dev\t<guard>', b'guard_ino\t<guard>', b'top\t2f'])
        return C.Run(FakeResult(0, out, b'NOTE: x\n'), pid, records, state, tree, mark, ids=[(b'1:2', b'<guard-id>')])
    _ = base
    return run(state_old, 101, 7), run(state_new, 202, 9)


class CompareTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        self.world = C.World(base, base / 'repo', base / 'home', base / 'state', base / 'repo', 'task/t.md')

    def tearDown(self):
        self.temp.cleanup()

    def problems(self, old, new):
        found = []
        C.compare_runs(old, new, self.world, found)
        return found

    def test_the_good_pair_passes(self):
        old, new = good_pair(self.world)
        self.assertEqual(self.problems(old, new), [])

    def test_only_the_large_file_bit_of_the_cpu_is_removed(self):
        # O_LARGEFILE の値は CPU で違う(x86_64 は 0o100000、arm64 は 0o400000)。その CPU の値だけを外す。
        for own, other in ((0o100000, 0o400000), (0o400000, 0o100000)):
            with self.subTest(own=oct(own)), mock.patch.object(C, 'LARGEFILE', own):
                old, new = good_pair(self.world)
                self.assertEqual(self.problems(old, new), [])
                new.records[1]['fds'][1]['flags'] = 1 | other
                self.assertTrue(self.problems(old, new))

    def mutate(self, change):
        old, new = good_pair(self.world)
        change(new)
        return self.problems(old, new)

    def test_each_broken_item_is_caught(self):
        cases = {
            'stdout の 1 行': lambda r: setattr(r, 'result', FakeResult(0, r.result.stdout.replace(b'ab', b'ac'), r.result.stderr)),
            '終了値': lambda r: setattr(r, 'result', FakeResult(1, r.result.stdout, r.result.stderr)),
            '版の違う文(stderr)': lambda r: setattr(r, 'result', FakeResult(0, r.result.stdout, b'NOTE: y\n')),
            '記録の 1 ファイル': lambda r: r.tree.__setitem__(b'manifest.tsv', (stat.S_IFREG, 0o600, b'T\t644\tac\t/w/t.md\n')),
            '記録の mode': lambda r: r.tree.__setitem__(b'manifest.tsv', (stat.S_IFREG, 0o644, b'T\t644\tab\t/w/t.md\n')),
            '記録のファイルが多い': lambda r: r.tree.__setitem__(b'extra', (stat.S_IFREG, 0o600, b'')),
            '印の 1 行': lambda r: r.mark[2].__setitem__(3, b'top\t30'),
            '印の guard の番号': lambda r: r.mark[2].__setitem__(1, b'guard_dev\t<other>'),
            '起動の argv': lambda r: r.records[0]['argv'].append(b'-x'),
            '起動の環境': lambda r: r.records[0]['env'].append(b'X=1'),
            '起動の fd の位置': lambda r: r.records[2]['fds'][3].__setitem__('pos', 4),
            '起動の fd の flags': lambda r: r.records[2]['fds'][3].__setitem__('flags', 0o100002),
            'git の出力先の種類': lambda r: r.records[1]['fds'][1].__setitem__('kind', 'file'),
            'git の出力先の開き方': lambda r: r.records[1]['fds'][1].__setitem__('flags', 0o102001),
            'git の出力先がほかの名前つきパイプ': lambda r: r.records[1]['fds'][1].__setitem__('target', b'/elsewhere/fifo'),
            'git の出力のほかの fd が名前つきパイプ': lambda r: r.records[1]['fds'].__setitem__(2, dict(r.records[1]['fds'][1])),
            '起動の止め': lambda r: r.records[0].__setitem__('sigblk', (10,)),
            '起動の無視': lambda r: r.records[0].__setitem__('sigign', (2,)),
            '起動の umask': lambda r: r.records[0].__setitem__('umask', 0o22),
            '起動の cwd': lambda r: r.records[0].__setitem__('cwd', b'/elsewhere'),
            'cp の起動が無い': lambda r: r.records.pop(),
            'ほかの道具の起動': lambda r: r.records.append(record(4, 'git', [b'git', b'version'])),
            'Rust の cp -L': lambda r: r.records.append(record(4, 'cp', [b'cp', b'-L', b'--', b'/a', b'/b'])),
        }
        for label, change in cases.items():
            with self.subTest(label=label):
                self.assertTrue(self.mutate(change), f'{label} を見逃した')

    def test_name_mapping_is_not_too_wide(self):
        # guard の 6 文字のほかの違いは伏せない(置き場の字面が違えば失敗)。
        old, new = good_pair(self.world)
        new.result = FakeResult(0, new.result.stdout.replace(b'/state/', b'/stat2/'), new.result.stderr)
        self.assertTrue(self.problems(old, new))
        # pipe の番号だけは伏せる。
        old, new = good_pair(self.world)
        self.assertEqual(self.problems(old, new), [])

    def test_fifo_pid_must_be_the_runs_pid(self):
        old, new = good_pair(self.world)
        new.pid = 999
        with self.assertRaises(C.Mismatch):
            C.normalize_launches(new.records, new, self.world)

    def test_epoch_values_are_checked_for_form(self):
        old, new = good_pair(self.world)
        new.records[0]['env'].append(b'EPOCHSECONDS=abc')
        with self.assertRaises(C.Mismatch):
            C.normalize_launches(new.records, new, self.world)

    def test_skipped_cp_l_is_counted_on_the_old_side(self):
        old, new = good_pair(self.world)
        sel = os.fsencode(old.state) + b'/.work/selector-1.git/HEAD'
        old.records.append(record(9, 'cp', [b'cp', b'-L', b'--', os.fsencode(str(self.world.base)) + b'/repo/.git/HEAD', sel]))
        found = []
        skipped = C.compare_runs(old, new, self.world, found)
        self.assertEqual((found, skipped), ([], 1))


class RunnerTests(unittest.TestCase):
    def test_time_out_is_a_failure(self):
        temp = tempfile.TemporaryDirectory()
        base = Path(temp.name)
        world = C.World(base, base / 'repo', base / 'home', base / 'state', base, 't.md')
        observer = mock.Mock()
        observer.records.return_value = []
        result = C.A.Result(-9, b'', b'', True, 1.0)
        with mock.patch.object(C.A, 'launch', return_value=result), mock.patch.object(C, 'FIXTURE', Path('/x')):
            with self.assertRaises(C.Mismatch):
                C.run_take(world, False, observer, env_entries=[])
        temp.cleanup()

    def test_fixture_path_is_validated(self):
        with tempfile.TemporaryDirectory() as temp:
            plain = Path(temp) / 'plain'
            plain.write_text('x')
            for value in ('', 'relative/path', str(Path(temp) / 'missing'), str(plain), temp):
                with self.subTest(value=value), self.assertRaises((ValueError, SystemExit, OSError)):
                    C.A.fixture_path(value)

    def test_zero_cases_is_a_failure(self):
        # 比べた件数が 0 なら失敗(group を空にした実行)。
        with tempfile.TemporaryDirectory() as temp:
            fake = Path(temp) / 'fixture'
            fake.write_text('#!/bin/sh\nexit 0\n')
            fake.chmod(0o755)
            with mock.patch.object(C, 'check_sources'), mock.patch.object(C.A, 'work_root', return_value=Path(temp) / 'root'), \
                    mock.patch.object(C.A, 'Tools'), mock.patch.object(C.A, 'find_bash4', return_value='/bin/bash'), \
                    mock.patch.object(C.A, 'baseline', return_value={}), mock.patch.object(C, 'check_case_lists', return_value=[]), \
                    mock.patch.object(C, 'run_launch_set'), mock.patch.object(C, 'run_self_tests'), \
                    mock.patch('builtins.print'), \
                    mock.patch.object(C.sys, 'version_info', (3, 10, 11)):
                (Path(temp) / 'root').mkdir()
                self.assertEqual(C.main(['--fixture', str(fake), '--group', 'なし', '--skip-selftest']), 1)

    def test_the_retired_code_is_a_failure(self):
        # 比べるケースで Rust が、消した境界の印の終了値(99)を返したら、終了値の違いで失敗になる。
        base = Path(tempfile.mkdtemp())
        world = C.World(base, base, base, base, base, 't.md')
        old, new = good_pair(world)
        new.result = FakeResult(C.RETIRED_CODE, b'', b'')
        found = []
        C.compare_runs(old, new, world, found)
        self.assertTrue(found)

    def test_the_readers_are_compared_with_the_old_version(self):
        # 相互読みの config-check と compare: 終了値・stdout・stderr の違い・99・狙いと違う終わり方は、どれも失敗。
        for (sub, extra), code in C.READER_CODES.items():
            good = FakeResult(code, b'RESULT=x\nCHANGE=refs\ty\n', b'NOTE: x\n')
            with self.subTest(sub=sub, extra=extra):
                C.judge_reader(sub, extra, good, FakeResult(code, good.stdout, good.stderr))
                for label, old, new in (
                        ('終了値', good, FakeResult(code + 1, good.stdout, good.stderr)),
                        ('CHANGE の行の欠け', good, FakeResult(code, b'RESULT=x\n', good.stderr)),
                        ('stderr', good, FakeResult(code, good.stdout, b'')),
                        ('両側が 99', FakeResult(C.RETIRED_CODE, b'', b''), FakeResult(C.RETIRED_CODE, b'', b'')),
                        ('両側が狙いと違う', FakeResult(33, b'', b''), FakeResult(33, b'', b''))):
                    with self.subTest(label=label), self.assertRaises(C.Mismatch):
                        C.judge_reader(sub, extra, old, new)
        # Rust の読み手の件は、必ずこの表のどれかで旧版と比べる
        self.assertEqual({(sub, extra) for _, legacy, sub, extra in C.READERS if not legacy and sub in ('config-check', 'compare')},
                         set(C.READER_CODES))


class SelfTestCallTests(unittest.TestCase):
    """比較器が、どの範囲でも自分の検査を流し、失敗と 0 件を問題に、省いた件を未実施にすること。"""

    def main(self, *args):
        with tempfile.TemporaryDirectory() as temp:
            fake = Path(temp) / 'fixture'
            fake.write_text('#!/bin/sh\nexit 0\n')
            fake.chmod(0o755)
            (Path(temp) / 'root').mkdir()
            kept = C.FIXTURE, C.BASH, C.REQUIRE_STRACE, C.A.FIXTURE, C.A.BASH, C.A.TOOLS
            try:
                with mock.patch.object(C, 'check_sources'), mock.patch.object(C, 'run_self_tests') as own, \
                        mock.patch.object(C.A, 'work_root', return_value=Path(temp) / 'root'), \
                        mock.patch.object(C.A, 'Tools'), mock.patch.object(C.A, 'find_bash4', return_value='/bin/bash'), \
                        mock.patch.object(C.A, 'baseline', return_value={}), mock.patch.object(C, 'collect_groups', return_value={}), \
                        mock.patch.object(C, 'check_case_lists', return_value=[]), mock.patch.object(C, 'run_selftests'), \
                        mock.patch.object(C, 'run_launch_set', side_effect=self.one), \
                        mock.patch.object(C, 'run_signed', side_effect=self.one), \
                        mock.patch.dict(os.environ, {'S3IB_SIMULATE_NO_BASH4': ''}), \
                        mock.patch('builtins.print'), mock.patch.object(C.sys, 'version_info', (3, 10, 11)):
                    own.side_effect = self.own
                    code = C.main(['--fixture', str(fake), '--group', '起動するもの', *args])
                    return own.call_count, code
            finally:
                C.FIXTURE, C.BASH, C.REQUIRE_STRACE, C.A.FIXTURE, C.A.BASH, C.A.TOOLS = kept

    @staticmethod
    def one(root, outcome):
        outcome.count += 1

    own = None

    def test_every_scope_runs_the_self_tests_once(self):
        for scope in ('full', 'mac', 'signed'):
            with self.subTest(scope=scope):
                self.own = None
                self.assertEqual(self.main('--scope', scope), (1, 3))       # 3: --group の絞り込み(問題は無い)
                self.own = lambda problems, not_run: problems.append('比較器の自己検査が通らない')
                self.assertEqual(self.main('--scope', scope), (1, 1))

    def run_file(self, body):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'test_small.py'
            path.write_text('import sys, unittest\nC = sys.modules["implement_guard_take_subject"]\n'
                            'class T(unittest.TestCase):\n' + body)
            problems, not_run = [], []
            with mock.patch('builtins.print'), open(os.devnull, 'w') as sink, mock.patch.object(C.sys, 'stderr', sink):
                C.run_self_tests(problems, not_run, path)
        return problems, not_run

    def test_failures_and_no_tests_are_problems_and_skips_are_reported(self):
        self.assertEqual(self.run_file('    def test_a(self): pass\n'), ([], []))
        self.assertEqual(len(self.run_file('    def test_a(self): self.fail()\n')[0]), 1)
        self.assertEqual(len(self.run_file('    def test_a(self): raise ValueError\n')[0]), 1)
        self.assertEqual(len(self.run_file('    x = 1\n')[0]), 1)
        problems, not_run = self.run_file('    def test_a(self): pass\n    def test_b(self): self.skipTest("理由")\n')
        self.assertEqual((problems, not_run), ([], ['比較器の自己検査 test_b: 理由']))
        self.assertEqual(len(self.run_file('    def test_b(self): self.skipTest("理由")\n')[0]), 1)   # 全部を省いた

    def test_the_subject_is_shared_and_its_values_are_restored(self):
        with mock.patch.object(C, 'FIXTURE', '前の値'), mock.patch.object(C, 'SITE_HITS', {'take-01-git'}):
            found = self.run_file('    def test_a(self):\n        C.FIXTURE = 1\n        C.SITE_HITS.add("take-02-git")\n')
            self.assertEqual(found, ([], []))
            self.assertEqual((C.FIXTURE, C.SITE_HITS), ('前の値', {'take-01-git'}))


class ProductForm(unittest.TestCase):
    """D3(#626): 製品の形(--product)では、take と読み手と包みの起動の先頭に、コマンドの名前が付くこと。"""

    def test_take_and_the_readers_put_the_command_name_first(self):
        base = Path('/x')
        world = C.World(base, base, base, base, base, 't.md')
        observer = mock.Mock()
        observer.records.return_value = []
        for prefix in ((), ('implement-guard',)):
            result = C.A.Result(0, b'', b'', False, 1.0)
            want = [name.encode() for name in prefix]
            with self.subTest(prefix=prefix), mock.patch.object(C.A, 'PREFIX', prefix), mock.patch.object(C, 'FIXTURE', base), \
                    mock.patch.object(C.A, 'launch', return_value=result) as launched:
                C.run_reader(world, False, ['cleanup'], [])
                self.assertEqual(launched.call_args.args[:3], (base, '/x', want + [b'cleanup']))
                try:
                    C.run_take(world, False, observer, env_entries=[])
                except (C.Mismatch, OSError):
                    pass        # 起動の後の確かめは、この件では見ない
                self.assertEqual(launched.call_args.args[2][:len(want) + 1], want + [b'take'])

    def test_the_wrapper_starts_the_product_with_its_command_name(self):
        with tempfile.TemporaryDirectory() as temp:
            target, wrapper = Path(temp) / 'dev-workflow', Path(temp) / 'wrapper.sh'
            target.write_text('#!/bin/sh\nprintf "<%s>" "$@"\n')
            target.chmod(0o755)
            with mock.patch.object(C.A, 'PREFIX', ('implement-guard',)):
                C.write_wrapper(wrapper, target, Path(temp) / 'log')
            done = subprocess.run(['bash', str(wrapper), 'take', 'a b'], capture_output=True)
        self.assertEqual((done.returncode, done.stdout), (0, b'<implement-guard><take><a b>'))


class LeftoverTests(unittest.TestCase):
    """終わった後の置き場に残った物を見つけること(作りかけの記録・.work・印)。"""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.world = C.World(base, base / 'repo', base / 'home', base / 'state', base / 'repo', 't.md')
        self.place = base / 'state/dev-workflow'
        self.place.mkdir(parents=True, mode=0o700)

    def judge(self, code, change=None, **kw):
        runs = []
        for change_now in (None, change):
            if change_now is not None:
                change_now()
            run = C.Run(FakeResult(code, b'', b''), 1, [], '', {}, None)
            run.places = C.place_entries(self.world)
            runs.append(run)
        problems = []
        C.judge_places(*runs, problems, **kw)
        return problems

    def test_an_empty_place_passes(self):
        self.assertEqual(self.judge(30), [])

    def test_each_leftover_is_a_failure(self):
        for name, make in {'guard-AbC123': Path.mkdir, 'owner-AbC123': Path.touch, 'other': Path.touch}.items():
            with self.subTest(name=name):
                path = self.place / name
                self.assertEqual(len(self.judge(20, lambda path=path, make=make: make(path))), 2)
                # 両側に同じ物が残っても、失敗した終わり方なら失敗(両側の「残った」の 2 件)
                self.assertEqual(len(self.judge(20)), 2)
                self.assertEqual(self.judge(0), [])
                path.rmdir() if path.is_dir() else path.unlink()

    def test_a_work_folder_a_mode_and_the_home_place_are_seen(self):
        guard = self.place / 'guard-AbC123'
        guard.mkdir()
        self.assertEqual(len(self.judge(0, (guard / '.work').mkdir)), 1)
        self.assertEqual(len(self.judge(0, lambda: guard.chmod(0o500))), 1)
        guard.chmod(0o700)
        self.assertEqual(len(self.judge(0, (self.world.home / '.local/state/dev-workflow').mkdir)
                             if (self.world.home / '.local/state').mkdir(parents=True) is None else []), 1)

    def test_every_place_of_the_old_script_is_seen(self):
        places = C.state_places(self.world)
        self.assertEqual(places, (self.place, self.world.home / '.local/state/dev-workflow',
                                  self.world.home / '.cache/dev-workflow'))
        third = places[2]
        third.mkdir(parents=True)
        self.assertEqual(self.judge(20), [])                 # 空の置き場だけなら残りではない
        found = self.judge(20, (third / 'guard-AbC123').mkdir)
        self.assertEqual(len(found), 2)                      # 旧版との違いと、Rust の側の残り
        self.assertIn('Rustが失敗した', found[1])

    def test_only_the_six_characters_are_hidden(self):
        (self.place / 'guard-AbC123').mkdir()
        (self.place / 'owner-AbC1234').touch()
        self.assertEqual([entry[1] for entry in C.place_entries(self.world)], [b'.', b'guard-<name>', b'owner-AbC1234'])


class SelftestJudgeTests(unittest.TestCase):
    def results(self, rust_fail=None, launches=3):
        old = [('B1', [('PASS', 'B1', 'a'), ('PASS', 'B1', 'b')], 0)]
        lines = [('PASS', 'B1', 'a'), ('PASS', 'B1', 'b')]
        if rust_fail:
            lines[1] = ('FAIL', 'B1', rust_fail)
        return old, [('B1', lines, launches)]

    def test_allowed_fail_outside_the_list_is_a_failure(self):
        old, rust = self.results(rust_fail='b')
        _, _, problems = C.A.judge_selftest(old, rust, set(), 1)
        self.assertTrue(problems)
        _, _, problems = C.A.judge_selftest(old, rust, {('B1', 'b')}, 1)
        self.assertEqual(problems, [])

    def test_allowed_entry_that_passes_is_a_failure(self):
        old, rust = self.results()
        _, _, problems = C.A.judge_selftest(old, rust, {('B1', 'b')}, 1)
        self.assertTrue(problems)

    def test_volatile_names_in_a_line_match_the_allowed_entry(self):
        line = 'x(stdout に行が無い: P={}/tmp.{}/p5/t.md)'
        allowed = {('B1', line.format('<TMP>', '<XXXXXXXXXX>'))}
        env = {'HOME': '/h', 'TMPDIR': '/var/t'}
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop('XDG_STATE_HOME', None)
            for prefix, name in (('/tmp', 'D8HymHNSyt'), ('/var/t', 'a1B2c3D4e5')):
                old, rust = self.results(rust_fail=line.format(prefix, name))
                _, _, problems = C.A.judge_selftest(old, rust, allowed, 1)
                self.assertEqual(problems, [])
            old, rust = self.results(rust_fail=line.format('/tmp', 'short'))
            _, _, problems = C.A.judge_selftest(old, rust, allowed, 1)
            self.assertTrue(problems)
            state = 'S=/h/.local/state/dev-workflow/selftest-guard-{}/dev-workflow/guard-p2dir'
            allowed = {('B1', state.format('<XXXXXX>').replace('/h/.local/state', '<STATE>'))}
            old, rust = self.results(rust_fail=state.format('NqD75H'))
            _, _, problems = C.A.judge_selftest(old, rust, allowed, 1)
            self.assertEqual(problems, [])

    def test_volatile_replacement_does_not_touch_other_text(self):
        # mktemp の名前と HOME の下の状態の置き場・一時フォルダのパスだけを置き換える。
        env = {'HOME': '/h', 'TMPDIR': '/var/t'}
        key = C.A.selftest_text_key
        for text in ('P=/other/tmp.abcdefghij/x', 'S=/x/dev-workflow/selftest-guard-abcdef/y',
                     'P=/tmp/tmp.abc/x', 'tmp.abcdefghij を消した', 'S=/h/.local/state/dev-workflow/guard-abcdef/'):
            self.assertEqual(key(text, env), text)
        self.assertEqual(key('P=/var/t/tmp.abcdefghij/x', env), 'P=<TMP>/tmp.<XXXXXXXXXX>/x')
        self.assertEqual(key('S=/h/.local/state/dev-workflow/selftest-guard-abcdef/y', env),
                         'S=<STATE>/dev-workflow/selftest-guard-<XXXXXX>/y')

    def test_too_few_rust_lines_is_a_failure(self):
        old, rust = self.results(launches=3)
        _, _, problems = C.A.judge_selftest(old, rust, set(), 99)
        self.assertTrue(problems)

    def test_fixed_lists_are_checked(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'x.json'
            path.write_text(json.dumps({'count': 2, 'sha256': '0', 'items': ['a']}))
            with self.assertRaises(AssertionError):
                C.load_fixed_json(path, 'x')

    def test_fixed_files_match_the_pins_in_the_comparator(self):
        for name, pin in C.FIXED_PINS.items():
            C.load_fixed_json(C.FIXTURES / name, name, pin)
        self.assertEqual(len(C.script_names()), C.SCRIPT_NAMES_FIXED[0])
        data = json.loads((C.FIXTURES / 'selftest_allowed.json').read_bytes())
        self.assertEqual({e['case'] for e in data['items']}, {'P4', 'M23', 'M24'})
        # 1 行を足して、ファイルの中の件数と sha256 も合わせても、比較器の中の固定で落ちる
        data['items'].append({'case': 'B1', 'line': 'x', 'reason': 'y'})
        body = json.dumps(data['items'], ensure_ascii=False, sort_keys=True).encode()
        data['count'] = len(data['items'])
        data['sha256'] = hashlib.sha256(body).hexdigest()
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'selftest_allowed.json'
            path.write_text(json.dumps(data, ensure_ascii=False))
            with self.assertRaises(AssertionError):
                C.load_fixed_json(path, 'selftest_allowed.json', C.FIXED_PINS['selftest_allowed.json'])

    def test_case_list_change_is_a_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            fixed = Path(temp) / 'case_lists.json'
            now = C.case_lists('full')
            changed = copy.deepcopy(now)
            first = next(iter(changed))
            changed[first]['count'] += 1
            fixed.write_text(json.dumps({'full': changed}))
            with mock.patch.object(C, 'CASE_LISTS', fixed):
                self.assertTrue(C.check_case_lists('full'))
            fixed.write_text(json.dumps({'full': now}))
            with mock.patch.object(C, 'CASE_LISTS', fixed):
                self.assertEqual(C.check_case_lists('full'), [])


class AllowedWatchTests(unittest.TestCase):
    """許す FAIL の一覧の行ごとに、その挙動を見張る先(Rust の単体テスト・固定期待の項目・比較器の群やケース・
    わざと壊したコピー)が書かれ、実在すること。"""
    RUST_TESTS = (C.ROOT / 'native/crates/cli/src/commands/implement_guard/take_tests.rs',
                  C.ROOT / 'native/crates/cli/src/commands/implement_guard/tests.rs')

    def resolve(self, spec):
        kind, _, rest = spec.partition(':')
        if kind == 'rust-test':
            return any(f'fn {rest}(' in path.read_text(encoding='utf-8') for path in self.RUST_TESTS)
        if kind == 'expected':
            name, section, cond = rest.split(':', 2)
            field, value = cond.split('=', 1)
            data = json.loads((C.FIXTURES / name).read_text(encoding='utf-8'))
            return any(item.get(field) == value for item in data[section])
        if kind == 'group':
            return rest in C.collect_groups('full') or rest in ('起動するもの', '旧 selftest')
        if kind == 'case':
            group, label = rest.split(':', 1)
            return any(c.label == label for c in C.collect_groups('full').get(group, ([], None))[0])
        if kind == 'mutation':
            return (C.HERE / 'implement_guard_fixtures/mutations' / f'{rest}.patch').exists()
        return False

    def test_every_allowed_line_names_a_watch_that_exists(self):
        take = json.loads((C.FIXTURES / 'selftest_allowed.json').read_text(encoding='utf-8'))['items']
        s3ia = json.loads((C.HERE / 'implement_guard_fixtures/selftest_allowed.json').read_text(encoding='utf-8'))
        # take の一覧の全部と、S3I-B #475 で足した S3I-A の一覧の行(P2・P3・P5・P6・P8・P9)に見張りが要る
        needed = take + [e for e in s3ia if e['case'] in ('P2', 'P3', 'P5', 'P6', 'P8', 'P9')]
        self.assertEqual(len(needed), 10 + 57)
        for entry in needed:
            with self.subTest(case=entry['case'], line=entry['line'][:40]):
                self.assertTrue(entry.get('watch'), '見張りが無い')
                for spec in entry['watch']:
                    self.assertTrue(self.resolve(spec), f'見張りが無い: {spec}')

    def test_a_missing_watch_is_found(self):
        self.assertFalse(self.resolve('rust-test:no_such_test'))
        self.assertFalse(self.resolve('expected:expected_old_take.json:faults:fault=無い故障'))
        self.assertFalse(self.resolve('mutation:t-nothing'))
        self.assertFalse(self.resolve('case:子の環境:無いケース'))


class LaunchSiteTests(unittest.TestCase):
    def test_table_matches_the_old_script_and_the_pin(self):
        self.assertEqual(len(C.load_launch_sites()), C.LAUNCH_SITES_PIN[0])

    def test_a_line_without_the_tool_is_rejected(self):
        lines = C.OLD.read_text(encoding='utf-8').split('\n')
        lines[2155 - 1] = '  : 書き換えた行'
        with self.assertRaises(AssertionError):
            C.load_launch_sites('\n'.join(lines))

    def test_known_launches_hit_and_unknown_ones_fail(self):
        pre = [b'git', b'--no-pager', b'--no-replace-objects', b'-c', b'core.fsmonitor=']
        self.assertEqual(C.sites_of('git', pre + [b'write-tree']), ['take-19-git'])
        self.assertEqual(C.sites_of('cp', [b'cp', b'-L', b'--', b'$BASE/repo/.git/HEAD',
                                           b'$BASE/state/dev-workflow/<guard>/.work/selector-1.git/HEAD']),
                         ['take-29-cp'])
        self.assertEqual(C.sites_of('cp', [b'cp', b'-a', b'--', b'./a\nb', b'$BASE/s/<guard>/files/a\nb']),
                         ['take-30-cp'])
        with self.assertRaises(C.Mismatch):
            C.check_site('git', pre + [b'gc'])
        with self.assertRaises(C.Mismatch):
            C.check_site('cp', [b'cp', b'-r', b'--', b'a', b'b'])


class DirectChildrenTests(unittest.TestCase):
    """strace の記録から Rust の入口の直接の子を読み、git と cp のほかの起動と、子の無い記録を失敗にすること。"""
    ALLOWED = {'git': b'/o/git', 'cp': b'/o/cp'}
    HEAD = b'10 execve("/x/fixture", ["fixture"], 0x7f /* 5 vars */) = 0\n'
    GIT = (b'10 clone(child_stack=NULL, flags=CLONE_CHILD_CLEARTID|SIGCHLD, child_tidptr=0x7f) = 11\n'
           b'11 execve("/o/git", ["git", "version"], 0x7f /* 5 vars */) = 0\n')
    # 分かれた行(ほかの pid の行がはさまった記録)
    CP = (b'10 clone(child_stack=NULL, flags=SIGCHLD <unfinished ...>\n'
          b'12 execve("/o/cp", ["cp", "-a"], 0x7f /* 5 vars */ <unfinished ...>\n'
          b'10 <... clone resumed>, child_tidptr=0x7f) = 12\n'
          b'12 <... execve resumed>)          = 0\n')

    def judge(self, trace):
        return C.judge_children(trace, self.ALLOWED)

    def test_git_and_cp_pass_and_split_lines_are_read(self):
        trace = self.HEAD + self.GIT + self.CP
        self.assertEqual(C.direct_children(trace), [(11, b'/o/git'), (12, b'/o/cp')])
        self.assertEqual(self.judge(trace), [])

    def test_exit_126_is_read_from_a_split_line(self):
        self.assertTrue(C.exited_126(['11 exit_group(126)  = ?'], '11'))
        self.assertTrue(C.exited_126(['11 exit_group(126 <unfinished ...>', '12 exit_group(0) = ?', '11 <... exit_group resumed>) = ?'], '11'))
        for line in ('11 exit_group(1260) = ?', '11 exit_group(12 <unfinished ...>', '12 exit_group(126) = ?', '11 write(2, "exit_group(126)", 15) = 15'):
            self.assertFalse(C.exited_126([line], '11'), line)

    def test_grandchildren_are_not_counted(self):
        # git が起動する道具(git の子)は、Rust の入口の直接の子ではない。
        inner = (b'11 clone(child_stack=NULL, flags=SIGCHLD) = 20\n'
                 b'20 execve("/usr/lib/git-core/git", ["git"], 0x7f /* 5 vars */) = 0\n')
        self.assertEqual(self.judge(self.HEAD + self.GIT + inner + self.CP), [])

    def test_another_program_is_a_failure(self):
        for call in (b'clone(flags=SIGCHLD)', b'clone3({flags=0}, 88)', b'fork()', b'vfork()'):
            other = b'10 ' + call + b' = 13\n13 execve("/usr/bin/stat", ["stat"], 0x7f /* 5 vars */) = 0\n'
            with self.subTest(call=call):
                found = self.judge(self.HEAD + self.GIT + self.CP + other)
                self.assertEqual(len(found), 1)
                self.assertIn('/usr/bin/stat', found[0])

    def test_the_program_that_started_is_judged(self):
        # PATH を順に試した失敗(ENOENT)は数えず、始まった物で判定する。何も始まらなかった子も失敗。
        tried = b'10 vfork() = 13\n13 execve("/a/git", ["git"], 0x7f) = -1 ENOENT (No such file or directory)\n'
        ok = tried + b'13 execve("/o/git", ["git"], 0x7f) = 0\n'
        self.assertEqual(self.judge(self.HEAD + ok + self.CP), [])
        self.assertTrue(self.judge(self.HEAD + self.GIT + self.CP + tried))

    def test_no_children_and_a_missing_tool_are_failures(self):
        self.assertTrue(self.judge(b''))
        self.assertTrue(self.judge(self.HEAD))
        self.assertEqual(self.judge(self.HEAD + self.GIT), ['Rust の入口の子に cp が無い'])
        self.assertEqual(self.judge(self.HEAD + self.CP), ['Rust の入口の子に git が無い'])


class CleanupTests(unittest.TestCase):
    """パイプを持ったまま残る孫がいても、時間切れと during の例外の後始末が期限の中で戻ること。"""
    LIMIT = 10              # 孫は 300 秒残る。後始末が孫を待つと、この秒数を超える(記録にかかった時間は引いて比べる)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.pid_file = self.base / 'grandchild'
        self.fake = self.base / 'fake'
        # 番号は、孫が sleep を起動し終わって(コマンドの名前が変わって)から出す。fork の直後は、まだ sh のまま。
        self.fake.write_text(f'#!/bin/sh\nsleep 300 &\necho $! > {self.pid_file}.part\n'
                             'until case $(ps -o comm= -p $!) in *sleep) ;; *) false ;; esac; do sleep .01; done\n'
                             f'mv {self.pid_file}.part {self.pid_file}\necho started\nwait\n')
        self.fake.chmod(0o755)
        self.recording = 0.0
        report = C.hang_report.report

        def timed(pgid):
            started = time.monotonic()
            try:
                return report(pgid)
            finally:
                self.recording += time.monotonic() - started
        for patch in (mock.patch.object(C.A, 'TOOLS', C.A.Tools(self.base / 'tools')),
                      mock.patch.object(C.hang_report, 'report', timed),
                      mock.patch.object(C, 'FIXTURE', self.fake)):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(self.stop_grandchild)

    def stop_grandchild(self):
        if self.pid_file.exists():
            try:
                os.kill(int(self.pid_file.read_text()), C.signal.SIGKILL)
            except ProcessLookupError:
                pass

    def wait_grandchild(self, _process=None):
        deadline = time.monotonic() + 30
        while not self.pid_file.exists():
            self.assertLess(time.monotonic(), deadline, '偽の実行物が孫を起動しない')
            time.sleep(.01)
        return int(self.pid_file.read_text())

    def take(self, **kw):
        world = C.World(self.base, self.base, self.base, self.base, self.base, 't.md')
        observer = mock.Mock(spec=C.OBS.Observer)
        observer.records.return_value = [{'argv': [b'git', b'old']}, {'argv': [b'git', b'config', b'--list']},
                                         {'argv': [b'cp', b'-a', b'\xff']}, {'argv': [b'git', b'ls-tree']}]
        return C.run_take(world, False, observer, env_entries=[b'PATH=/usr/bin:/bin'], **kw)

    def assert_group_is_gone(self):
        gone, state = C.support_proc.wait_state(self.wait_grandchild(), lambda s: s in C.support_proc.DEAD_STATES, 5)
        self.assertTrue(gone, f'孫が残った({state})')

    def test_time_out_with_a_grandchild_returns(self):
        started = time.monotonic()
        with self.assertRaisesRegex(C.Mismatch, '時間切れ') as caught:
            self.take(timeout=2, during=self.wait_grandchild)   # 孫を確かめた後から、上限を数える(#623)
        # どこで止まったかが、不合格の文に残る(#589)。止める前に控えるので、take と孫の両方が見える。
        text = str(caught.exception)
        self.assertIn('sleep 300', text)
        self.assertRegex(text, rf'(?m)^{self.wait_grandchild()} ')
        self.assertIn('観測器が受けた起動: 4 回。最後の 3 回:\ngit config --list\ncp -a \\xff\ngit ls-tree', text)
        self.assertLess(time.monotonic() - started - self.recording, 2 + self.LIMIT)
        self.assertLess(self.recording, C.hang_report.TOTAL + self.LIMIT)
        self.assert_group_is_gone()
        # 記録の道具が期限で終わらないときは、kill が拒まれても(root で動く sudo の子)、効かなくても、期限で戻る。
        kill = C.subprocess.Popen.kill
        for effect, words in (('効く', '1 秒で終わらない)'), ('拒まれる', '止める権限も無い'), ('効かない', '止めても終わらない')):
            children = []

            def killed(child, effect=effect, children=children):
                children.append(child)
                if effect == '拒まれる':
                    raise PermissionError(1, 'Operation not permitted')
                if effect == '効く':
                    kill(child)
            with self.subTest(effect=effect), mock.patch.object(C.subprocess.Popen, 'kill', killed):
                started = time.monotonic()
                self.assertIn(words, C.hang_report.run(['sleep', '30'], timeout=1))
                self.assertLess(time.monotonic() - started, self.LIMIT)
            for child in children:
                kill(child)
                child.wait()
        # 1 つの項目が例外を投げても、プロセスの一覧と、ほかの項目は残る。
        def broken():
            raise OSError(39, 'Directory not empty')
        child = C.subprocess.Popen(['sleep', '30'], start_new_session=True)
        try:
            with mock.patch.object(C.hang_report, 'tasks_for', lambda _pid: [('落ちる項目', broken), ('ほかの項目', lambda: '残る')]):
                text = C.hang_report.report(child.pid)
        finally:
            child.kill()
            child.wait()
        for words in ('sleep 30', '(集められない: OSError: [Errno 39] Directory not empty)', '残る'):
            self.assertIn(words, text)
        # 群がもう無いときは、関係のないプロセスの行を出さない。
        self.assertRegex(C.hang_report.report(child.pid), r'\A止まった群 .*\n\(群のプロセスが見えない\)\n\(記録に .* 秒\)\Z')
        # compare の比較器の観測器(git と cp を別々に数える)では、両方の起動を書く。
        watch = types.SimpleNamespace(records=lambda: [{'argv': [b'git', b'log']}], copies=lambda: [{'argv': [b'cp', b'-a']}])
        self.assertEqual(C.last_launches(watch), '観測器が受けた git の起動: 1 回。最後の 1 回:\ngit log\n'
                                                 '観測器が受けた cp の起動: 1 回。最後の 1 回:\ncp -a')

    def test_during_error_with_a_grandchild_returns(self):
        # ObserverError は、目的の起動を待っても来ないときに観測器が投げる。
        for kind in (C.Mismatch, C.OBS.ObserverError):
            with self.subTest(kind=kind.__name__):
                self.pid_file.unlink(missing_ok=True)
                self.recording = 0.0

                def during(_process, kind=kind):
                    self.wait_grandchild()
                    raise kind('途中の失敗')
                started = time.monotonic()
                with self.assertRaisesRegex(kind, '途中の失敗') as caught:
                    self.take(during=during)
                self.assertIn('sleep 300', str(caught.exception))
                self.assertLess(time.monotonic() - started - self.recording, 30 + self.LIMIT)
                self.assert_group_is_gone()

    def test_s3ia_launch_without_a_group_returns(self):
        # S3I-A の起動(新しいセッションを作らず、止め方を渡さない)も、孫のパイプを待ち続けない。出た分は受ける。
        for during, error in ((self.wait_grandchild, None), (self.fail_after_grandchild, C.Mismatch)):
            with self.subTest(during=during), mock.patch.object(C.A, 'STOP_WAIT', 1):
                if self.pid_file.exists():
                    self.pid_file.unlink()
                started = time.monotonic()
                args = (self.fake, str(self.fake), [], [b'PATH=/usr/bin:/bin'])
                if error is None:
                    result = C.A.launch(*args, cwd=str(self.base), timeout=2, during=during)
                    self.assertTrue(result.timed_out)
                    self.assertEqual(result.stdout, b'started\n')
                else:
                    with self.assertRaises(error):
                        C.A.launch(*args, cwd=str(self.base), during=during)
                self.assertLess(time.monotonic() - started, 2 + self.LIMIT)
                self.stop_grandchild()

    def fail_after_grandchild(self, _process):
        self.wait_grandchild()
        raise C.Mismatch('途中の失敗')


class RestoreCheckTests(unittest.TestCase):
    def test_each_cp_accepts_only_its_own_result(self):
        # GNU の cp は本文を戻す。BSD の cp(Mac の標準)は決まった応答で止まり、本文を変えない。
        good = (types.SimpleNamespace(code=0, stdout=b'x', stderr=b''), C.TASK_TEXT)
        stop = (types.SimpleNamespace(code=33, stdout=C.BSD_CP_STOP, stderr=b''), b'changed\n')
        C.check_restored(*good, False)
        C.check_restored(*stop, True)
        touched = (stop[0], b'')
        other = (types.SimpleNamespace(code=33, stdout=C.BSD_CP_STOP.replace(b'none', b'task', 1), stderr=b''), stop[1])
        for result, bsd_cp in ((good, True), (stop, False), (touched, True), (other, True)):
            with self.subTest(bsd_cp=bsd_cp, code=result[0].code), self.assertRaises(C.Mismatch):
                C.check_restored(*result, bsd_cp)


class SettledTests(unittest.TestCase):
    """旧版の bash が道具の終わりを待つ所に落ち着いてから、信号を送ること。"""

    @staticmethod
    def pictures(*values):
        left = list(values)
        return lambda _pid: left.pop(0) if len(left) > 1 else left[0]

    def test_the_same_picture_must_continue(self):
        a, b = (('1', '0'), frozenset({2})), (('2', '0'), frozenset({3}))
        seen = []
        source = self.pictures(a, a, a, b, None, b, b, a, a, a, a)

        def picture(pid):
            seen.append(source(pid))
            return seen[-1]
        C.wait_settled(1, 10, picture)
        self.assertEqual(len(seen), 11)         # 途中で変わった姿と、動いているとき(None)から数え直す

    def test_a_shell_that_keeps_moving_is_a_failure(self):
        for source in (self.pictures(None), lambda _pid, count=iter(range(10 ** 9)): ((next(count),), frozenset({2}))):
            with self.assertRaises(C.Mismatch):
                C.wait_settled(1, .1, source)

    def test_a_real_shell(self):
        if not C.LINUX:         # 信号の群は Linux だけで流す
            return
        for script, settles in (('sleep 30; :', True), ('while :; do :; done', False), ('while :; do sleep 0.002; done', False)):
            process = subprocess.Popen(['bash', '-c', script], stdin=subprocess.DEVNULL, start_new_session=True)
            try:
                with self.subTest(script=script):
                    if settles:
                        C.wait_settled(process.pid, 30)
                    else:
                        with self.assertRaises(C.Mismatch):
                            C.wait_settled(process.pid, .3)
            finally:
                os.killpg(process.pid, C.signal.SIGKILL)
                process.wait()

    def test_the_signal_is_sent_after_the_old_shell_settles(self):
        order = []
        with tempfile.TemporaryDirectory() as temp:
            site = C.site_id(1)

            def run(_world, legacy, _observer, during=None, **_kw):
                during(mock.Mock(pid=77))
                raise C.Mismatch('ここまで') if not legacy else StopIteration
            case = C.Case('信号', 'x', lambda base: C.World(base, base, base, base, base, 't.md'),
                          check=(C.signal.SIGINT, site, '清潔'))
            for sides in ({True: {site: 1}, False: {site: 1}},):
                with mock.patch.object(C, 'probe_launches', return_value=sides), mock.patch.object(C, 'make_observer'), \
                        mock.patch.object(C, 'side_env', return_value=[]), mock.patch.object(C, 'run_take', side_effect=run), \
                        mock.patch.object(C.support_proc, 'process_state', return_value='S'), \
                        mock.patch.object(C.support_proc, 'wait_state', return_value=(False, 'S')), \
                        mock.patch.object(C, 'wait_settled', side_effect=lambda pid: order.append(('待つ', pid))), \
                        mock.patch.object(C.os, 'kill', side_effect=lambda pid, sig: order.append(('送る', pid, sig))):
                    C.run_signal(case, Path(temp), C.Outcome())
        self.assertEqual(order, [('待つ', 77), ('送る', 77, C.signal.SIGINT)])


class SignalPointTests(unittest.TestCase):
    def test_every_launched_site_is_a_point_or_has_a_reason(self):
        points = {C.site_id(n) for _, sites in C.SIGNAL_LAYOUTS.values() for n in sites}
        table = {site['id'] for site, _ in C.load_launch_sites()}
        self.assertEqual(table - points, {'take-08-git', 'take-20-git', 'take-23-git', 'take-27-git', 'take-29-cp', 'take-32-git'})
        self.assertEqual(points - table, set())
        cases = C.group_signal()
        self.assertEqual(len(cases), 3 * sum(len(sites) + 1 for _, sites in C.SIGNAL_LAYOUTS.values()))
        self.assertEqual(len({c.label for c in cases}), len(cases))

    def test_stop_number_is_written_before_the_launch(self):
        # 止める回を起動の後に書くと、1 番目の起動が先に通り過ぎて、60 秒待っても止まらない。
        seen = []
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            observer = C.OBS.Observer(root / 'obs', tools=())
            site = C.site_id(1)

            def launch(*_args, **_kw):
                stop = observer.dir / 'stop'
                seen.append(stop.read_text() if stop.exists() else None)
                raise C.Mismatch('ここまで')
            case = C.Case('信号', 'x', lambda base: C.World(base, base, base, base, base, 't.md'),
                          check=(C.signal.SIGHUP, site, '清潔'))
            outcome = C.Outcome()
            with mock.patch.object(C, 'probe_launches', return_value={True: {site: 1}, False: {site: 1}}), \
                    mock.patch.object(C, 'make_observer', return_value=observer), \
                    mock.patch.object(C, 'side_env', return_value=[]), \
                    mock.patch.object(C.A, 'launch', side_effect=launch):
                C.run_signal(case, root, outcome)
        self.assertEqual(seen, ['1\n'], outcome.failures)

    def test_side_by_side_keeps_the_order_and_the_counts(self):
        active, most, lock = [0], [0], threading.Lock()

        def runner(case, root, outcome):
            with lock:
                active[0] += 1
                most[0] = max(most[0], active[0])
            time.sleep(.02 if case % 2 else .001)
            with lock:
                active[0] -= 1
            if case % 3:
                outcome.count += 1
            else:
                outcome.failures.append(f'{case}')
        outcome = C.Outcome()
        C.run_side_by_side(range(20), runner, '/', outcome)
        self.assertEqual(outcome.count, 13)
        self.assertEqual(outcome.failures, ['0', '3', '6', '9', '12', '15', '18'])
        self.assertLessEqual(most[0], C.SIGNAL_JOBS)


class StraceNeedTests(unittest.TestCase):
    def run_without_strace(self, require):
        outcome = C.Outcome()
        case = next(c for c in C.group_failure() if c.strace)
        with mock.patch.dict(C._STRACE, {'works': False}), mock.patch.object(C, 'REQUIRE_STRACE', require):
            C.run_case(case, '/nonexistent', outcome)
        return outcome

    def test_missing_strace_is_not_counted_as_a_pass(self):
        outcome = self.run_without_strace(False)
        self.assertEqual((outcome.count, len(outcome.failures), len(outcome.not_run)), (0, 0, 1))
        outcome = self.run_without_strace(True)
        self.assertEqual((outcome.count, len(outcome.failures), len(outcome.not_run)), (0, 1, 0))


class MutationJudgeTests(unittest.TestCase):
    NAME = 'implement_guard::take_tests::take_faults_match_the_measured_old_version'
    FAILED = (f'test implement_guard::tests::other ... ok\ntest {NAME} ... FAILED\n\n'
              'test result: FAILED. 54 passed; 1 failed; 0 ignored\n')

    def test_only_the_named_failure_counts(self):
        failed = M.failed_tests(101, self.FAILED, '')
        self.assertEqual(failed, [self.NAME])
        self.assertEqual(M.unit_test_problems('t-mark', (self.NAME,), failed), [])
        # ほかのテストが落ちただけ・全部が通ったときは、生き残り
        other = M.failed_tests(101, self.FAILED.replace(self.NAME, 'implement_guard::tests::other2'), '')
        self.assertTrue(M.unit_test_problems('t-mark', (self.NAME,), other))
        self.assertEqual(M.failed_tests(0, 'test a ... ok\n\ntest result: ok. 1 passed\n', ''), [])
        self.assertTrue(M.unit_test_problems('t-mark', (self.NAME,), []))

    def test_a_compile_error_is_a_broken_mutation(self):
        with self.assertRaisesRegex(AssertionError, '変異の誤り'):
            M.failed_tests(101, '', 'error[E0425]: cannot find value `x`\nerror: could not compile\n')
        with self.assertRaises(AssertionError):     # 途中で落ちた(結果の行が合わない)
            M.failed_tests(101, 'test a ... ok\n\ntest result: ok. 1 passed\n', 'signal: 6')

    def test_every_take_mutation_has_a_watch_that_exists(self):
        self.assertEqual({p.name[:-len('.patch')] for p in M.MUTATIONS.glob('t-*.patch')}, set(M.TAKE_TARGETS))
        source = (C.ROOT / 'native/crates/cli/src/commands/implement_guard/take_tests.rs').read_text(encoding='utf-8')
        for name, (groups, ids, tests) in M.TAKE_TARGETS.items():
            with self.subTest(name=name):
                self.assertTrue(groups or ids or tests)
                self.assertLessEqual(set(groups), {*C.collect_groups('full'), '途中'})     # 「途中」は、件の一覧をファイルに持つ
                for test in tests:
                    module, _, function = test.rpartition('::')
                    self.assertEqual(module, 'implement_guard::take_tests')
                    self.assertIn(f'fn {function}(', source)


class UnwritableTests(unittest.TestCase):
    NAME = 'guard-<n>/.work/config-stream-1-<pid>'

    def judge(self, old, new, **changed):
        base = {'rc': 1, 'out': b''}
        return C.UNWRITABLE.judge_point({**base, 'files': old}, {**base, 'files': new, **changed})

    def test_only_the_kind_of_the_stream_is_aligned(self):
        fifo = {self.NAME: ('fifo', 0o600, b'')}
        for data in (b'', b'12\n'):
            self.assertEqual(self.judge({self.NAME: ('file', 0o600, data)}, fifo), (1, {}, []))
        # 権限が違う・種類が逆・名前が違う物は、そろえない
        self.assertEqual(self.judge({self.NAME: ('file', 0o644, b'')}, fifo)[:2], (0, {self.NAME: ['file', 'fifo']}))
        self.assertEqual(self.judge(fifo, {self.NAME: ('file', 0o600, b'')})[:2], (0, {self.NAME: ['fifo', 'file']}))
        for name in (self.NAME + '-over', self.NAME + '-rc', 'guard-<n>/.work/config-keys.z'):
            self.assertEqual(self.judge({name: ('file', 0o600, b'')}, {name: ('fifo', 0o600, b'')})[0], 0)

    def test_settings_left_in_the_stream_are_a_problem(self):
        aligned, _, problems = self.judge({self.NAME: ('file', 0o600, b'core.bare\n')}, {self.NAME: ('fifo', 0o600, b'')})
        self.assertEqual((aligned, len(problems)), (0, 1))

    def test_result_difference_is_a_problem(self):
        self.assertEqual(len(self.judge({}, {}, rc=0)[2]), 1)
        self.assertEqual(len(self.judge({}, {}, out=b'x')[2]), 1)

    def test_a_side_that_did_not_reach_the_git_is_a_problem(self):
        for old, new, count in ((True, True, 0), (True, False, 1), (False, True, 1), (False, False, 2)):
            self.assertEqual(len(C.UNWRITABLE.missed('compare', 7, {'hit': old}, {'hit': new})), count)

    def test_fixed_table_rejects_a_missing_or_changed_point(self):
        want = json.loads((C.FIXTURES / 'unwritable.json').read_text())['subs']
        self.assertEqual({s: sum(p['stream'] > 0 for p in v['points']) for s, v in want.items()},
                         {'take': 7, 'config-check': 4, 'compare': 4})
        self.assertEqual({s: (v['gits'], len(v['points'])) for s, v in want.items()},
                         {'take': ([36, 36], 36), 'config-check': ([6, 6], 6), 'compare': ([25, 25], 25)})
        for sub, table in want.items():
            self.assertEqual(C.UNWRITABLE.judge_fixed(sub, table, table), [])
            less = copy.deepcopy(table)
            less['points'].pop()
            changed = copy.deepcopy(table)
            changed['points'][-1]['rest']['x'] = ['file', None]
            for got in (less, changed, {**table, 'gits': [1, 1]}):
                self.assertEqual(len(C.UNWRITABLE.judge_fixed(sub, got, table)), 1)


class MidwayTests(unittest.TestCase):
    """群「途中」: 固定した件の一覧の形と、違いを不合格にすること。"""
    M = C.MIDWAY

    def cases(self):
        return json.loads((C.FIXTURES / 'midway.json').read_text())['cases']

    @staticmethod
    def ran(code=20, out=b'', err=b'line 386: x\n', places=()):
        return types.SimpleNamespace(result=C.A.Result(code, out, err, False, 0.0), places=list(places))

    def judge(self, new, got=None, twin=None, **case):
        """twin は、`rust` のある件で比べる旧版の結果。呼ばれ方は self.asked に残す。"""
        fixed = {'git': 'x HEAD', 'rc': 20, 'lines': [386]}
        self.asked = []

        def once(*args, **kw):
            self.asked.append((args, kw))
            return twin
        old, lane = self.ran(), types.SimpleNamespace(world=None, plain=twin, once=once)

        def compare(a, b, _world, problems):
            problems += [] if a.result == b.result else ['違う']
        T = types.SimpleNamespace(compare_runs=compare)
        return self.M.judge(T, lane, {'at': 3, 'what': 'gone .work/config-before-1', **fixed, **case}, old, got or fixed, new)

    def test_the_fixed_table_covers_every_promised_kind(self):
        cases = self.cases()
        count = collections.Counter((c['sub'], c['layout'], c['what'].split(' ')[0]) for c in cases)
        self.assertEqual(len(cases), 506)
        self.assertEqual({sub: sum(n for (s, *_), n in count.items() if s == sub) for sub in self.M.SUBS},
                         {'take': 276, 'config-check': 128, 'compare': 102})
        # KILL は、起動の全部の回で流す
        for sub, gits in (('take', 53), ('config-check', 11)):
            self.assertEqual([c['at'] for c in cases if (c['sub'], c['layout'], c['what']) == (sub, 'every', 'KILL')], [*range(1, gits + 1)])
            for word in self.M.SIGNALS:
                self.assertGreaterEqual(count[sub, 'every', word], 4, (sub, word))
            self.assertEqual(count[sub, 'every', 'hold'], {'take': 12, 'config-check': 6}[sub])
        # git に渡す環境の組を読み直して止まる道: 文を出す所(行 1414・1423)と、捨てる所の両方
        for sub in ('take', 'compare'):
            stops = {(c['what'].split(' ')[0], tuple(c['lines'])) for c in cases
                     if c['sub'] == sub and c['what'].endswith(f' {self.M.GUARD_ENV}') and c['rc'] == 1}
            self.assertEqual(stops, {('gone', (1414, 1425)), ('dir', (1423, 1425)), ('gone', ()), ('dir', ())}, sub)
        keys = [(c['sub'], c['layout'], c['at'], c['what'], c.get('also')) for c in cases]
        self.assertEqual(len(set(keys)), len(keys))

    def test_only_the_things_in_memory_and_the_endless_ones_differ(self):
        for case in self.cases():
            link = case['what'].split(' ')[0] in self.M.LINKS
            self.assertEqual('rust' in case, link or self.M.IN_MEMORY.match(case['what']) is not None, case)
            if self.M.paired_link(case):        # 旧版にリンクを置く回は流さない。固定するのは Rust の終了値だけ
                self.assertEqual(set(case), {'sub', 'layout', 'at', 'what', 'also', 'rust'})
                continue
            self.assertEqual(case['rc'] is None, link and case['what'].endswith(self.M.ENDLESS), case)
            if 'rust' in case and case['rc'] == 0:          # 書けなくても、旧版は文を出して続ける
                self.assertRegex(case['what'], r'^(?:dir|closed) \.work/(?:config-plan-record|hooks\.list)$')
            if link:
                self.assertIn(case['what'].split(' ')[1], (*self.M.LINKED, f'.work/{self.M.OVER}'))
            elif 'rust' in case and 'also' not in case:
                self.assertEqual(case['rust'], 0)
        for name in ('.work/config-before-1', '.work/config-after-12', '.work/hooks.list', '.work/config-plan-record'):
            self.assertTrue(self.M.IN_MEMORY.match(f'gone {name}'))
        for name in ('.work/config-keys.z', '.work/stage.z', 'snapshot/config-plan-record', '.work/config-before-1x'):
            self.assertIsNone(self.M.IN_MEMORY.match(f'gone {name}'))

    def test_the_number_of_the_same_line_is_not_fixed_only_where_it_follows_the_depth(self):
        # 固定した一覧で、数を固定しないのは 5 件だけ。旧版は 0 で終わり、出るのは行 1571 だけ
        found = [case for case in self.cases() if self.M.STEPPED.match(case['what'])]
        self.assertEqual([(c['sub'], c['at'], c['what'].split(' ')[0]) for c in found],
                         [('config-check', 8, 'dir'), ('config-check', 9, 'dir'), ('config-check', 9, 'closed'), ('compare', 8, 'dir'), ('compare', 9, 'dir')])
        for case in found:
            self.assertEqual((case['rc'], case['lines'], case['rust']), (0, [1571], 0))
        line, other = b'x: line 1571: y\n', b'x: line 386: y\n'

        def problems(err, what='dir .work/config-plan-record'):
            old, plain = self.ran(0, err=err), self.ran(0, err=b'')
            lane = types.SimpleNamespace(once=lambda *_, **__: old, plain=plain, world=None)
            old.records = [{'argv': [b'git', b'x', b'HEAD']}]
            old, got = self.M.Lane.outcome(lane, 1, what)
            T = types.SimpleNamespace(compare_runs=lambda *_: None)
            return self.M.judge(T, lane, {'at': 1, 'what': what, 'git': 'x HEAD', 'rc': 0, 'lines': [1571], 'rust': 0}, old, got, plain)
        for count in (1, 12, 17, 96):
            self.assertEqual(problems(line * count), [])
        for err in (b'', other, line * 17 + other, other + line):        # 1 回も出ない・ほかの行が混ざる
            self.assertEqual(len(problems(err)), 1, err)
        # ほかの物では、数の違いも見つける
        self.assertEqual(problems(line, 'dir .work/hooks.list'), [])
        self.assertEqual(len(problems(line * 2, 'dir .work/hooks.list')), 1)

    def test_a_link_to_the_standard_input_is_the_null_device(self):
        # 値は、同じ所に /dev/null へのリンクを置いた旧版と同じ。HEAD の確認用の値が空なら止まり、ほかの物が空なら 0
        for name, codes in (('context-0-head', {'take': 20, 'config-check': 33, 'compare': 33}), (self.M.OVER, {'compare': 0}),
                            ('config-keys.z', dict.fromkeys(self.M.SUBS, 0)), ('module-paths.z', dict.fromkeys(self.M.SUBS, 0))):
            found = [case for case in self.cases() if case['what'].endswith(f' .work/{name}') and case['what'].split(' ')[0] in self.M.LINKS
                     and 'also' not in case]
            self.assertEqual(collections.Counter(case['sub'] for case in found), dict.fromkeys(codes, 1 if name == self.M.OVER else 2))
            self.assertEqual({case['sub']: case['rust'] for case in found}, codes)

    def test_a_real_change_is_still_found_with_a_link(self):
        # compare は、変化を見つけて 31 で止まる。HEAD の確認用の値が空の件は、変化が無いときと同じ値で止まる
        cases, every = self.cases(), tuple(self.M.REAL)
        self.assertEqual(every, ('config', 'file', 'subconfig', 'subfile'))
        plain = [case for case in cases if case['what'].split(' ')[0] in self.M.LINKS and 'also' not in case]
        want = {}
        for case in plain:
            head = case['what'].endswith('/context-0-head')
            for also in every:
                if head or case['sub'] == 'compare' and also != 'subconfig':
                    want[case['sub'], case['at'], case['what'], also] = case['rust'] if head else 31
        found = {(case['sub'], case['at'], case['what'], case['also']): case['rust'] for case in cases if self.M.paired_link(case)}
        self.assertEqual(found, want)
        self.assertEqual(collections.Counter(sub for sub, *_ in found), {'take': 8, 'config-check': 8, 'compare': 23})
        self.assertEqual(collections.Counter(found.values()), {20: 8, 33: 16, 31: 15})

    def test_everything_in_memory_is_replaced_somewhere(self):
        found = collections.defaultdict(set)
        for case in self.cases():
            if self.M.IN_MEMORY.match(case['what']) and 'also' not in case:
                word, name = case['what'].split(' ')
                found[re.sub(r'-\d+$', '', name.removeprefix('.work/'))].add((case['sub'], word))
        every = {(sub, word) for sub in self.M.SUBS for word in ('gone', 'dir', 'empty', 'null')}
        self.assertLessEqual(every, found['config-before'])
        self.assertLessEqual({(sub, word) for sub in self.M.SUBS for word in ('closed', 'null')}, found['config-stream'])
        self.assertLessEqual({(sub, word) for sub in self.M.SUBS for word in ('dir', 'null')}, found['config-stream-rc'])
        self.assertLessEqual({('config-check', 'dir'), ('compare', 'dir')}, found['config-plan-record'])
        # 書いた後には替えられないので、先にフォルダを置いた物
        for name in ('hooks.list', 'untracked.sel.z'):
            self.assertLessEqual({('take', 'dir'), ('compare', 'dir')}, found[name])
        for name in ('fsmeta.old2', 'fsmeta.new2'):
            self.assertEqual(found[name], {('compare', 'dir')})
        # 次の git の時点では、旧版が読み終えている。config-after だけを替えても、旧版の結果は変わらない。本当の変化と組み合わせた件だけがある
        self.assertEqual({case['sub'] for case in self.cases() if case['what'] == 'gone .work/config-after-1'}, {'compare'})

    def test_a_real_change_is_still_found_without_the_temporary_file(self):
        real = [case for case in self.cases() if 'also' in case and not self.M.paired_link(case)]
        # どの sub でも、設定の変化を見つけて旧版と同じ値で止まる件がある(compare は、追跡中のファイルの変化も)
        for sub, also, code in (('take', 'config', 20), ('config-check', 'config', 33), ('compare', 'config', 33),
                                ('compare', 'file', 31)):
            self.assertIn(code, [case['rust'] for case in real if (case['sub'], case['also']) == (sub, also)], (sub, also))
        # 照合が済んだ後の変化は、両版とも対象の外
        self.assertEqual(collections.Counter(case['sub'] for case in real if case['rust'] == 0), {'take': 3, 'config-check': 3})
        self.assertTrue(all(case['rc'] != 0 for case in real))

    def test_the_promised_failures_are_there(self):
        # 差 3: git が 4 つの信号で終わる件。行 1728 の git は、罠の無い副シェルなので、HUP でも行番号が付く
        cases = self.cases()
        for sub in ('take', 'config-check'):
            self.assertLessEqual({'KILL', 'SEGV', 'TERM', 'HUP'}, {case['what'] for case in cases if case['sub'] == sub})
        for word in ('HUP', 'SEGV'):
            self.assertTrue([case for case in cases if case['what'] == word and 1728 in case['lines']], word)
        # 差 4: sha256 の対象を開けない件(config-check は implement_guard_measure.py で測った 1 件)
        self.assertTrue([case for case in cases if case['sub'] == 'take' and 386 in case.get('lines', ())])
        faults = json.loads((HERE / 'implement_guard_compare_fixtures/expected_old_compare.json').read_text())['faults']
        self.assertIn('implement-guard.sh: line 386: <base>/repo/.gitmodules: Permission denied\n',
                      [case['outcome']['stderr'] for case in faults if case['sub'] == 'config-check'])

    def test_rust_gets_the_foreign_thing_too(self):
        # メモリに持つ物では、Rust がまだ作っていないことを確かめてから、同じ物を置く。在れば失敗にする
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp) / 'dev-workflow/guard-a/.work'
            work.mkdir(parents=True)
            world = types.SimpleNamespace(xdg=Path(temp))
            self.M.act('gone .work/hooks.list', world, 0, 0, True)
            self.assertEqual(list(work.iterdir()), [])
            self.M.act('dir .work/hooks.list', world, 0, 0, True)
            self.assertTrue((work / 'hooks.list').is_dir())
            with self.assertRaisesRegex(RuntimeError, 'Rust がこのファイルを作った'):
                self.M.act('dir .work/hooks.list', world, 0, 0, True)

    def test_a_difference_is_a_problem(self):
        self.assertEqual(self.judge(self.ran()), [])
        for new in (self.ran(0), self.ran(err=b''), self.ran(out=b'x'), self.ran(places=[(0, b'x')])):
            self.assertEqual(len(self.judge(new)), 1)
        for got in ({'git': 'y', 'rc': 20, 'lines': [386]}, {'git': 'x HEAD', 'rc': 0, 'lines': [386]}, {'git': 'x HEAD', 'rc': 20, 'lines': []}):
            self.assertIn('固定と違う', self.judge(self.ran(), got)[0])

    def test_rust_is_compared_with_the_promised_old_run(self):
        same = self.ran(0, b'RESULT=normal\n', b'')
        for case, asked in (({}, []), ({'also': 'config'}, [((True, 3), {'also': 'config'})]),
                            ({'what': 'fd0 .work/config-keys.z'}, [((True, 3, 'null .work/config-keys.z'), {'also': None})]),
                            ({'what': 'fd0 .work/config-keys.z', 'also': 'file'}, [((True, 3, 'null .work/config-keys.z'), {'also': 'file'})]),
                            ({'what': 'fd0 .work/config-stream-over'}, [((True, 3, 'null .work/config-stream-over'), {'also': None})])):
            with self.subTest(case=case):
                self.assertEqual(self.judge(same, twin=same, rust=0, **case), [])
                self.assertEqual(self.asked, asked)
                for new in (self.ran(), self.ran(0, b'RESULT=takeover\n', b''), self.ran(0, b'RESULT=normal\n', b'x')):
                    self.assertEqual(len(self.judge(new, twin=same, rust=0, **case)), 1)
        # 比べる旧版が、固定と違う値で終わる
        self.assertIn('固定と違う', self.judge(same, twin=same, rust=33)[0])

    def test_a_real_change_is_put_back(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'a.txt'
            path.write_bytes(b'c\n')
            before = path.stat()
            lane = types.SimpleNamespace(world=types.SimpleNamespace(repo=Path(temp)), seen=[], real_argv=[])

            def once(_legacy, _at, _what, _absent, _timeout, _argv, real):
                real()
                lane.seen.append(path.read_bytes())
                raise RuntimeError('途中の失敗でも戻す')
            lane._once = once
            with self.assertRaises(RuntimeError):
                self.M.Lane.once(lane, True, 1, also='file')
            after = path.stat()
            self.assertEqual((lane.seen, path.read_bytes(), after.st_ino, after.st_mtime_ns),
                             ([b'c\nz\n'], b'c\n', before.st_ino, before.st_mtime_ns))

    def test_an_action_that_hits_nothing_is_an_error(self):
        with tempfile.TemporaryDirectory() as temp:
            world = types.SimpleNamespace(xdg=Path(temp))
            work = Path(temp) / 'dev-workflow/guard-A/.work-abcdef'
            work.mkdir(parents=True)
            (work / 'a').write_text('x')
            for what, absent in (('gone .work/none', False), ('gone snapshot/a', False), ('gone .work/a', True)):
                with self.subTest(what=what), self.assertRaises((RuntimeError, FileNotFoundError)):
                    self.M.act(what, world, 0, 0, absent)
            self.M.act('gone .work/none', world, 0, 0, True)
            self.M.act('stdin .work/a', world, 0, 0)
            self.assertEqual(os.readlink(work / 'a'), '/dev/stdin')

    def test_the_chunks_keep_every_case(self):
        cases = self.cases()
        parts = self.M.chunks(cases)
        self.assertEqual(sum(len(items) for *_, items in parts), len(cases))
        self.assertTrue(all(0 < len(items) <= self.M.LANE_CASES for *_, items in parts))


class PreparationGitTests(unittest.TestCase):
    def test_the_layouts_never_start_maintenance(self):
        # 配置の commit の後に裏の手入れが始まると、配置を消すのとぶつかる(#600)。指定の無い commit では始まることも見る
        with tempfile.TemporaryDirectory() as temp:
            C.git(temp, 'init', '-q', '.')
            for quiet, started in ((C.support_git.QUIET, False), (('-c', 'maintenance.autoDetach=false'), True)):
                trace = Path(temp) / f'trace-{started}'
                with self.subTest(quiet=quiet), mock.patch.object(C.support_git, 'QUIET', quiet):
                    C.git(temp, 'commit', '-q', '--allow-empty', '-m', 'x', env={'GIT_TRACE': str(trace), 'GIT_CONFIG_GLOBAL': os.devnull})
                    text = trace.read_text()
                    self.assertIn('built-in: git commit', text)
                    self.assertEqual('maintenance run' in text or 'gc --auto' in text, started)


class ObserverTests(unittest.TestCase):
    def test_observer_self_test(self):
        if not sys.platform.startswith(('linux', 'darwin')):
            self.skipTest('Linux と Mac だけ')
        with tempfile.TemporaryDirectory() as temp:
            self.assertEqual(C.OBS.self_test(temp), 2)

    def test_stopped_launch_ends_at_the_release_deadline(self):
        # 解放を書かれないまま期限を過ぎた観測器は、本物を起動せずに 125 で終わる(残らない)。
        if not sys.platform.startswith(('linux', 'darwin')):
            self.skipTest('Linux と Mac だけ')
        with tempfile.TemporaryDirectory() as temp:
            obs = C.OBS.Observer(Path(temp) / 'obs', tools=('git',), release_wait=1)
            obs.stop_at(1)
            started = time.monotonic()
            done = subprocess.run([str(obs.bin / 'git'), '--version'], capture_output=True, timeout=30)
            self.assertEqual(done.returncode, 125)
            self.assertIn(b'observer: release timed out', done.stderr)
            self.assertEqual(done.stdout, b'')
            self.assertGreaterEqual(time.monotonic() - started, 1)
            self.assertLess(time.monotonic() - started, 10)
            self.assertIsNotNone(obs.stopped(1))

    def test_broken_observer_record_is_rejected(self):
        with self.assertRaises(C.OBS.ObserverError):
            C.OBS.parse(b'seq\t1\ntool\tgit\nbogus\t1\n')


if __name__ == '__main__':
    unittest.main()
