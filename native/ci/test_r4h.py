#!/usr/bin/env python3
"""R4H-1 比較器(check_r4h.py)自身の検査。差を入れた偽の実行物・未起動・時間切れを不合格にすることと、静的な検査を確かめる。

  python3 -B -m unittest discover -s native/ci -p 'test_r4h.py'

偽の実行物は、旧版を流してから結果を 1 か所だけ変える Python のスクリプト(Rust の実行物は使わない。入口は `TZ` を控える sh)。
"""
import dataclasses
import errno
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

subject = None
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def get_subject():
    global subject
    if subject is None:
        spec = importlib.util.spec_from_file_location('r4h_subject', HERE / 'check_r4h.py')
        subject = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = subject
        spec.loader.exec_module(subject)
    return subject


def result(code=0, out=b'', err=b'', timeout=False):
    return get_subject().RunResult(code, out, err, timeout)


def side(code=0, out=b'', err=b'', tree=None, pid=None, start=0.0, end=0.0):
    m = get_subject()
    return m.SideResult(result(code, out, err), tree if tree is not None else {b'.': ('directory', 0o700, None)}, pid, start, end, None, {})


def created_link_mode():
    """今作るリンクの権限の期待。`tree()` の読みとは別に、機械ごとに決める。Linux のリンクは、いつも 0o777。
    Mac のリンクは、作ったときの umask で決まる(0o777 & ~umask。CI の umask 022 なら 0o755)。"""
    if sys.platform.startswith('linux'):
        return 0o777
    if sys.platform == 'darwin':
        mask = os.umask(0o077)  # umask は、変えないと読めない。すぐ戻す(自己検査は比較の並びより前に、1 本で流れる)
        os.umask(mask)
        return 0o777 & ~mask
    raise AssertionError('リンクの権限の期待を決めていない機械: ' + sys.platform)


# ---------------------------------------------------------------- 部品

class Parts(unittest.TestCase):
    def setUp(self):
        self.m = get_subject()
        self.case = self.m.Case('x', 'A', [])

    def test_every_field_mutation_is_rejected(self):
        good = side(0, b'out\n', b'err\n', {b'.': ('directory', 0o700, None), b'p': ('file', 0o600, b'x')})
        self.m.compare_full(self.case, good, good)
        for change in (dict(code=1), dict(out=b'out!\n'), dict(err=b'err\n\n'), dict(tree={b'.': ('directory', 0o700, None), b'p': ('file', 0o644, b'x')}),
                       dict(tree={b'.': ('directory', 0o700, None), b'p': ('file', 0o600, b'y')}),
                       dict(tree={b'.': ('directory', 0o700, None), b'p': ('file', 0o600, b'x'), b'q': ('file', 0o600, b'')})):
            values = dict(code=0, out=b'out\n', err=b'err\n', tree=good.tree)
            values.update(change)
            with self.assertRaises(self.m.Mismatch, msg=str(change)):
                self.m.compare_full(self.case, good, side(**values))

    def test_pid_is_masked_only_when_it_is_the_run_pid(self):
        data = b"File exists: '.abc.json.123.tmp'"
        self.assertEqual(self.m.mask_pid(data, 123), b"File exists: '.abc.json.<pid>.tmp'")
        with self.assertRaises(self.m.Mismatch):
            self.m.mask_pid(data, 124)
        with self.assertRaises(self.m.Mismatch):
            self.m.mask_pid(data, None)
        self.assertEqual(self.m.mask_pid(b'no tmp', None), b'no tmp')
        a = side(20, b'', data, pid=123)
        b = side(20, b'', data.replace(b'123', b'456'), pid=456)
        self.m.compare_full(self.case, a, b)

    def test_signal_comparison_checks_the_ending_and_the_output_before(self):
        old = side(-2, b'out', b'ERROR x\nTraceback (most recent call last):\n  File "a", line 1\nKeyboardInterrupt\n')
        new = side(-2, b'out', b'ERROR x\nTraceback (most recent call last):\nKeyboardInterrupt\n')
        self.m.compare_signal(self.case, old, new)
        for bad in (side(-15, b'out', new.result.stderr), side(-2, b'outx', new.result.stderr), side(-2, b'out', b'Traceback (most recent call last):\nKeyboardInterrupt\n'),
                    side(-2, b'out', b'ERROR x\nTraceback (most recent call last):\nKeyboardInterrupt: x\n'), side(1, b'out', new.result.stderr)):
            with self.assertRaises(self.m.Mismatch):
                self.m.compare_signal(self.case, old, bad)

    def test_dates_are_checked_for_window_and_offset(self):
        proof = b'{"probe": {"date": "2026-11-27T09:00:00+0900"}}\n'
        tree = {b'.': ('directory', 0o700, None), b's/p.json': ('file', 0o600, proof)}
        at = 1795737600
        masked, zones = self.m.mask_dates(side(tree=tree, start=at, end=at))
        self.assertEqual(zones, [b'+0900'])
        self.assertIn(b'<date>', masked[b's/p.json'][2])
        with self.assertRaises(self.m.Mismatch):
            self.m.mask_dates(side(tree=tree, start=at + 10, end=at + 20))
        case = dataclasses.replace(self.case, check='date')
        other = {b'.': tree[b'.'], b's/p.json': ('file', 0o600, proof.replace(b'09:00:00+0900', b'01:00:00+0100'))}
        with self.assertRaises(self.m.Mismatch):
            self.m.compare_full(case, side(tree=tree, start=at, end=at), side(tree=other, start=at, end=at))

    def test_closed_descriptor_expectations(self):
        normal = result(2, b'', b'usage: host-check.py identity [-h] --host HOST\nhost-check.py identity: error: x\n')
        self.assertEqual(self.m.closed_expectation(normal, 2, 'usage'), (1, b'usage: host-check.py identity [-h] --host HOST\n', b''))
        self.assertEqual(self.m.closed_expectation(result(0, b'help\n'), 1, 'help'), (0, b'', b'help\n'))
        self.assertEqual(self.m.closed_expectation(result(20, b'', b'ERROR\n'), 2, 'stop'), (20, b'ERROR\n', b''))
        self.assertEqual(self.m.closed_expectation(result(0, b'{}\n'), 1, 'success'), (0, b'', b''))
        self.assertEqual(self.m.closed_expectation(result(0, b'{}\n'), 0, 'success'), (0, b'{}\n', b''))

    def test_python_requirements(self):
        with self.assertRaises(ValueError):
            self.m.python_requirements(version=(3, 10, 11), implementation='cpython', euid=0, check_stdlib=False)
        for version, implementation in (((3, 10, 12), 'cpython'), ((3, 11, 0), 'cpython'), ((3, 10, 11), 'pypy')):
            with self.assertRaises(ValueError):
                self.m.python_requirements(version=version, implementation=implementation, euid=1000, check_stdlib=False)
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'a.py').write_text('x')
            bad = self.m.stdlib_mismatches(folder, {'files': {'a.py': '0' * 64, 'missing.py': '0' * 64}})
            self.assertEqual(bad, ['a.py', 'missing.py'])

    def test_unknown_modules_fail(self):
        stdlib = '/py/lib/python3.10'
        expected = {'files': {'os.py': '0'}, 'extensions': {'posix': 'builtin'}, 'outside': ['_distutils_hack']}
        self.m.check_modules([['os', stdlib + '/os.py'], ['posix', None], ['_distutils_hack', '/py/lib/site-packages/_distutils_hack/__init__.py']],
                             expected, stdlib)
        for extra in (['json', stdlib + '/json/__init__.py'], ['_json', None], ['evil', '/elsewhere/evil.py']):
            with self.assertRaises(self.m.Mismatch, msg=str(extra)):
                self.m.check_modules([extra], expected, stdlib)

    def test_tree_records_kind_mode_content_and_unreadable(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder, 'r')
            (root / 'd').mkdir(parents=True)
            (root / 'f').write_bytes(b'x')
            (root / 'f').chmod(0o640)
            link_mode = created_link_mode()
            os.symlink('f', root / 'l')
            os.mkfifo(root / 'p')
            (root / 'u').mkdir()
            (root / 'u' / 'in').write_bytes(b'')
            (root / 'u').chmod(0)
            # PATH_MAX を超えるパスも、フォルダの fd から辿る。
            deep = root / 'd'
            fd = os.open(str(deep), os.O_RDONLY | os.O_DIRECTORY)
            for _ in range(25):
                name = 'x' * 200
                os.mkdir(name, dir_fd=fd)
                child = os.open(name, os.O_RDONLY | os.O_DIRECTORY, dir_fd=fd)
                os.close(fd)
                fd = child
            os.close(fd)
            value = self.m.tree(root)
            self.assertEqual(value[b'f'], ('file', 0o640, b'x'))
            self.assertEqual(value[b'l'], ('symlink', link_mode, b'f'))
            self.assertEqual(value[b'p'][0], 'fifo')
            self.assertEqual(value[b'u'], ('directory', 0, b'<unreadable>'))
            self.assertEqual(len([k for k in value if k.startswith(b'd/')]), 25)
            copy = Path(folder, 'c')
            (root / 'u').chmod(0o700)
            if sys.platform.startswith('linux'):
                self.assertIn(os.mkfifo, os.supports_dir_fd)  # Linux は、名前付きパイプも写すことを必ず確かめる
            if os.mkfifo not in os.supports_dir_fd:
                # mkfifoat を持たない Python では、`copy_tree` は名前付きパイプを写せない(テンプレートに名前付きパイプを置く場面は無い)。
                # CI の Mac arm64 の本家 3.10.11 がこれに当たると判断した。根拠は、公開の配布物 actions/python-versions 3.10.11 の arm64
                # (python.org の universal2)の pyconfig.h が `/* #undef HAVE_MKFIFOAT */`(x64 は `HAVE_MKFIFOAT 1`)であること。
                # CI ではまだこの道まで流れていない(未確認)。写せないことを確かめてから、名前付きパイプを除いて残りを写す。
                with self.assertRaises(NotImplementedError):
                    self.m.copy_tree(root, Path(folder, 'c-fifo'))
                self.m.remove(Path(folder, 'c-fifo'))
                (root / 'p').unlink()
            self.m.copy_tree(root, copy)
            self.assertEqual(self.m.tree(copy), self.m.tree(root))
            (root / 'u').chmod(0)
            self.m.remove(root)
            self.assertFalse(root.exists())

    def test_non_utf8_names_are_not_run_only_on_mac_with_eilseq_or_einval(self):
        def refuse(number):
            def make(path, mode):
                raise OSError(number, os.strerror(number), path)
            return make
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ):
            os.environ.pop(self.m.SIMULATE_EILSEQ, None)  # 模擬の回の自己検査でも、本当の動きを確かめる
            work = self.m.Work(folder)
            listed = self.m.Case('B-odd-name', 'B', [])
            for number in (errno.EILSEQ, errno.EINVAL):
                with self.assertRaises(self.m.NotRun) as caught:
                    self.m.check_name(listed, work, platform='darwin', make=refuse(number))
                got = caught.exception
                self.assertEqual((got.case, got.name, got.errno, got.simulated), ('B-odd-name', os.fsencode(self.m.ODD_HOST), number, False))
                self.assertIn(errno.errorcode[number], got.line())
            # ほかの errno と、Mac でない機械の拒否は、未実施にしない(そのまま失敗にする)。
            for platform, number in (('darwin', errno.EACCES), ('darwin', errno.ENAMETOOLONG), ('linux', errno.EILSEQ), ('linux', errno.EINVAL)):
                with self.assertRaises(OSError) as caught:
                    self.m.check_name(listed, work, platform=platform, make=refuse(number))
                self.assertEqual(caught.exception.errno, number)
            # 一覧の外の場面は、作ってみない(準備の失敗は、今までどおり失敗にする)。
            calls = []
            self.m.check_name(self.m.Case('B-elf', 'B', []), work, platform='darwin', make=lambda path, mode: calls.append(path))
            self.assertEqual(calls, [])
            if self.m.IS_LINUX:
                self.m.check_name(listed, work)  # Linux は作れる。作ったら消して、そのまま流す
                self.assertEqual(os.listdir(work.scratch), [])
            # 模擬: Mac が EILSEQ で拒んだことにする(名前は作らない)。1 のほかの値は止める。
            os.environ[self.m.SIMULATE_EILSEQ] = '1'
            with self.assertRaises(self.m.NotRun) as caught:
                self.m.check_name(listed, work)
            self.assertEqual((caught.exception.errno, caught.exception.simulated), (errno.EILSEQ, True))
            self.assertIn('模擬', caught.exception.line())
            self.assertEqual(os.listdir(work.scratch), [])
            os.environ[self.m.SIMULATE_EILSEQ] = 'yes'
            with self.assertRaises(ValueError):
                self.m.check_name(listed, work)

    def test_not_run_is_limited_to_the_fixed_list_and_keeps_the_fixed_counts(self):
        def item(case, number=errno.EILSEQ):
            return self.m.NotRun(case, b'x', number, False)
        listed = sorted(self.m.NON_UTF8_NAME_CASES)
        self.m.check_not_run([item(name) for name in listed], platform='darwin')
        self.m.check_not_run([], platform='linux')
        self.m.check_not_run([item('B-odd-name')], platform='linux', simulated=True)
        for items, platform in (([item('B-odd-name')], 'linux'), ([item('B-elf')], 'darwin'),
                                ([item('B-odd-name'), item('B-odd-name')], 'darwin'), ([item('B-odd-name', errno.EACCES)], 'darwin')):
            with self.assertRaises(AssertionError, msg=str(items)):
                self.m.check_not_run(items, platform=platform)
        # 固定の件数は「流した数 + 未実施の数」と比べる。未実施を数えないと止まる。
        cases = self.m.all_cases()
        normal = [name for name in listed if not name.startswith('F-approved-')]
        for machine in ('linux', 'mac'):
            ran, skipped, totals = self.m.counts_with_not_run([case for case in cases if case.name not in normal],
                                                              [item(name) for name in normal], cases, machine)
            self.m.check_counts(totals, machine)
            self.assertEqual(skipped, {'A': 0, 'B': 1, 'C': 0, 'D': 0, 'E': 1, 'F': 10})
            with self.assertRaises(AssertionError):
                self.m.check_counts(ran, machine)

    def test_the_stdlib_list_is_not_written_or_checked_with_not_run_cases(self):
        """標準ライブラリの一覧を作る・確かめる道は、未実施を捨てない。行を出して 0 以外で終わる(まねた回は 2・ほかは 1)。"""
        listed = self.m.Case('B-odd-name', 'B', [])
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ):
            os.environ[self.m.SIMULATE_EILSEQ] = '1'
            value, not_run = self.m.collect_stdlib([listed], Path(folder), None, 1)  # 準備の前に止まるので、実行物は要らない
        self.assertEqual([(item.case, item.errno) for item in not_run], [('B-odd-name', errno.EILSEQ)])
        self.assertEqual(value['files'], {})
        for items, simulated, code in ((not_run, True, 2), (not_run, False, 1), ([], True, 2), ([], False, None)):
            with mock.patch('sys.stdout', new_callable=io.StringIO) as out:
                self.assertEqual(self.m.stdlib_not_run_exit(items, simulated), code)
            printed = out.getvalue()
            self.assertEqual('B-odd-name' in printed, bool(items))
            self.assertEqual(printed == '', code is None)

    def test_the_fixed_list_names_the_cases_that_make_non_utf8_names(self):
        cases = {case.name: case for case in self.m.all_cases()}
        approved = {case.name: case for _, case, _ in self.m.approved_cases()}
        listed = self.m.NON_UTF8_NAME_CASES
        self.assertEqual(len(listed), 14)
        self.assertEqual(sorted(name for name in listed if name in approved), ['F-approved-locale-get', 'F-approved-locale-write'])
        for name, value in listed.items():
            case = cases.get(name) or approved.get(name)
            self.assertIsNotNone(case, name)
            self.assertIsNone(case.linux_only, name)  # Linux だけの場面は Mac で流さないので、一覧に入れない
            with self.assertRaises(UnicodeEncodeError):
                value.encode('utf-8')
        if not self.m.IS_LINUX:
            return  # Mac は名前を作れない(skip にすると比較器が自己検査を不合格にする)
        with tempfile.TemporaryDirectory() as folder:
            for name, value in sorted(listed.items()):
                case = cases.get(name) or approved.get(name)
                work = self.m.Work(Path(folder, name))
                case.setup(work)
                parts = set()
                for top in (work.inputs, work.template):
                    for rel in self.m.tree(top):
                        parts.update(rel.split(b'/'))
                args = [self.m.resolve(arg, work) for arg in case.args]
                passed = [arg for arg in args if isinstance(arg, str) and os.fsencode(arg).split(b'/')[-1] == os.fsencode(value)]
                self.assertTrue(os.fsencode(value) in parts or passed, name)  # 準備で作るか、流す途中で作る(置き場の引数)
                self.m.remove(work.root)

    def test_import_dates_are_checked_only_when_import_time_passed(self):
        """`check='import'` の回の日時の確かめは、`import time` の呼出履歴の行が無い回の新しい証明だけに当てる。"""
        case = dataclasses.replace(self.case, name='x-import', check='import')
        at = 1795737600  # 2026-11-27T00:00:00Z
        template = {b'.': ('directory', 0o700, None)}

        def made(date):
            return {b'.': ('directory', 0o700, None), b'store/p.json': ('file', 0o600, b'{"probe": {"date": "%s"}}\n' % date)}
        first, second = b'2026-11-27T00:00:00+0000', b'2026-11-27T00:00:01+0000'
        out = b'/s/store/p.json\n'
        with mock.patch.object(self.m, 'IMPORT_DATED', []) as dated:
            self.m.compare_full(case, side(0, out, b'', made(first), start=at, end=at), side(0, out, b'', made(second), start=at + 1, end=at + 1),
                                template)
            self.assertEqual(dated, ['x-import'])
            for bad in (b'2026-11-27T01:00:01+0100', b'2000-11-27T00:00:01+0000', b'2026-11-27 00:00:01+0000'):
                with self.assertRaises(self.m.Mismatch, msg=bad):
                    self.m.compare_full(case, side(0, out, b'', made(first), start=at, end=at),
                                        side(0, out, b'', made(bad), start=at + 1, end=at + 1), template)
            # 状態の元にある(新しく書いていない)証明の日時は照らさない(実行の間の外の日時でも、両方で同じなら通る)。違えば落ちる。
            kept = {b'store/old.json': ('file', 0o600, b'{"probe": {"date": "2020-01-01T00:00:00+0000"}}\n')}
            self.m.compare_full(case, side(0, out, b'', {**made(first), **kept}, start=at, end=at),
                                side(0, out, b'', {**made(second), **kept}, start=at + 1, end=at + 1), {**template, **kept})
            with self.assertRaises(self.m.Mismatch):
                self.m.compare_full(case, side(0, out, b'', made(first), start=at, end=at),
                                    side(0, out, b'', made(second), start=at + 1, end=at + 1), made(first))
            # `import time` で止まった回(呼出履歴の行がある)は、全バイトのまま(日時を照らさない)。
            legacy = str(self.m.LEGACY).encode()
            stopped = self.m.IMPORT_FAILURE.replace(b'"host-check.py"', b'"' + legacy + b'"')
            with self.assertRaises(self.m.Mismatch):
                self.m.compare_full(case, side(1, b'', stopped, made(first), start=at, end=at),
                                    side(1, b'', self.m.IMPORT_FAILURE, made(second), start=at + 1, end=at + 1), template)
            self.m.compare_full(case, side(1, b'', stopped, template), side(1, b'', self.m.IMPORT_FAILURE, template), template)
            # 状態の元を渡さない呼出しは、全バイトのまま。
            with self.assertRaises(self.m.Mismatch):
                self.m.compare_full(case, side(0, out, b'', made(first), start=at, end=at),
                                    side(0, out, b'', made(second), start=at + 1, end=at + 1))
            self.assertEqual(dated, ['x-import', 'x-import'])

    def test_tree_difference_shows_where_the_bodies_differ(self):
        body = b'{' + b'a' * 300 + b'X' + b'b' * 100 + b'}'
        other = body.replace(b'X', b'Y')
        text = self.m.tree_difference({b'p.json': ('file', 0o600, body)}, {b'p.json': ('file', 0o600, other)})
        self.assertIn('301 バイト目', text)
        self.assertIn(repr(body[221:381]), text)
        self.assertIn(repr(other[221:381]), text)
        # 中身がバイト列でない項目と、片方だけにある項目は、今までどおり先頭 200 文字だけを出す。
        self.assertNotIn('バイト目', self.m.tree_difference({b'd': ('directory', 0o700, None)}, {b'd': ('directory', 0o755, None)}))
        self.assertNotIn('バイト目', self.m.tree_difference({b'p': ('file', 0o600, b'x')}, {}))

    def test_counts_and_linux_only_list(self):
        cases = self.m.all_cases()
        self.assertEqual(self.m.check_linux_only(cases), len(self.m.EXPECTED_LINUX_ONLY))
        for machine in ('linux', 'mac'):
            self.m.check_counts(self.m.counts_of(cases, machine), machine)
            with self.assertRaises(AssertionError):
                self.m.check_counts(self.m.counts_of(cases[1:], machine), machine)
        with self.assertRaises(AssertionError):
            self.m.check_linux_only([c for c in cases if c.name != 'B-2gib'])
        for case in cases:
            if case.linux_only:
                self.assertTrue(case.linux_only.strip(), case.name)

    def test_mapping_covers_the_14_old_tests(self):
        names = [case.name for case in self.m.all_cases()]
        self.assertEqual(self.m.check_mapping(names), 14)
        with self.assertRaises(ValueError):
            self.m.check_mapping([n for n in names if n != 'B-same-ctime-only'])

    def test_the_import_frame_is_fixed_only_at_the_import_line(self):
        legacy = str(self.m.LEGACY).encode()
        old_err = (b'Traceback (most recent call last):\n  File "' + legacy + b'", line 31, in <module>\n    import time\n'
                   b'RuntimeError: invalid GMT offset\n')
        self.assertEqual(self.m.fixed_frame(old_err), self.m.IMPORT_FAILURE)
        self.assertEqual(self.m.fixed_frame(b'ERROR x\n'), b'ERROR x\n')
        for bad in (b'ERROR ' + legacy + b'\n', old_err + old_err, old_err.replace(b'line 31', b'line 32')):
            with self.assertRaises(self.m.Mismatch, msg=bad):
                self.m.fixed_frame(bad)
        case = dataclasses.replace(self.case, check='import')
        self.m.compare_full(case, side(1, b'', old_err), side(1, b'', self.m.IMPORT_FAILURE))
        for bad in (side(1, b'', old_err), side(1, b'', self.m.IMPORT_FAILURE.replace(b'RuntimeError', b'ValueError')),
                    side(0, b'', self.m.IMPORT_FAILURE), side(1, b'x', self.m.IMPORT_FAILURE)):
            with self.assertRaises(self.m.Mismatch):
                self.m.compare_full(case, side(1, b'', old_err), bad)

    def test_no_types_expectations(self):
        pristine = {b'.': ('directory', 0o700, None)}
        made = {**pristine, b'store': ('directory', 0o700, None)}
        rust = side(1, b'', self.m.IMPORT_FAILURE, pristine)
        self.assertEqual(self.m.check_no_types(side(-11, tree=pristine), rust, pristine), 'SIGSEGV')
        self.assertEqual(self.m.check_no_types(side(-6, tree=pristine), rust, pristine), 'SIGABRT')
        legacy = str(self.m.LEGACY).encode()
        old_one = side(1, b'', self.m.IMPORT_FAILURE.replace(b'"host-check.py"', b'"' + legacy + b'"'), pristine)
        self.assertEqual(self.m.check_no_types(old_one, rust, pristine), '終了 1(4 行が Rust と同じ)')
        self.assertEqual(self.m.check_no_types(side(1, b'', b'other\n', pristine), rust, pristine), '終了 1(文が違う)')
        for old in (side(0, tree=pristine), side(-11, b'out', tree=pristine), side(-11, tree=made)):
            with self.assertRaises(self.m.Mismatch):
                self.m.check_no_types(old, rust, pristine)
        for new in (side(0, b'{}\n', b'', pristine), side(1, b'', self.m.IMPORT_FAILURE + b'x', pristine),
                    side(1, b'', self.m.IMPORT_FAILURE, made), side(-11, tree=pristine)):
            with self.assertRaises(self.m.Mismatch):
                self.m.check_no_types(side(-11, tree=pristine), new, pristine)

    def test_out_of_table_months_are_checked_against_the_fixed_value(self):
        proof = b'{"probe": {"date": "2024-06-30T20:00:00-0400"}}\n'
        tree = {b'.': ('directory', 0o700, None), b'store/p.json': ('file', 0o600, proof)}
        self.m.check_out_of_table(side(0, tree=tree), '2024-06-30T20:00:00-0400')
        for bad, expected in ((side(0, tree=tree), '2024-06-30T19:00:00-0500'), (side(20, tree=tree), '2024-06-30T20:00:00-0400'),
                              (side(0), '2024-06-30T20:00:00-0400')):
            with self.assertRaises(self.m.Mismatch):
                self.m.check_out_of_table(bad, expected)
        self.assertEqual(len(self.m.OUT_OF_TABLE), 8)
        self.assertEqual(self.m.EXPECTED_NO_TYPES, len(self.m.no_type_cases(True)))

    def test_locale_case_runs_rust_under_the_case_locale_and_old_under_c_utf8(self):
        """S7: Rust は場面の地域設定(en_US.UTF-8)で流し、期待は LC_ALL=C.UTF-8 の旧版の結果。"""
        cases = {case.name: case for kind, case, _ in self.m.approved_cases() if kind == 'locale'}
        self.assertEqual(set(cases), {'F-approved-locale-get', 'F-approved-locale-write'})
        case = cases['F-approved-locale-get']
        out = b'/s/st\xff/p.json\n'
        failure = ("ERROR [host-check] 検査を完了できない(UnicodeEncodeError: 'utf-8' codec can't encode character "
                   "'\\udcff' in position 5: surrogates not allowed)\n").encode()
        with tempfile.TemporaryDirectory() as folder:
            work = self.m.Work(folder)
            for rust_out in (out, out + b'x'):
                calls = []

                def run(side_name, run_case, run_work, fixture):
                    locale = self.m.base_env(run_case, run_work)['LC_ALL']
                    calls.append((side_name, locale))
                    if side_name == 'rust':
                        return side(0, rust_out)
                    return side(20, b'', failure) if locale == 'en_US.UTF-8' else side(0, out)
                if rust_out == out:
                    self.m.approved_locale(case, work, None, run=run)
                else:
                    with self.assertRaises(self.m.Mismatch):
                        self.m.approved_locale(case, work, None, run=run)
                self.assertEqual(calls, [('old', 'en_US.UTF-8'), ('old', 'C.UTF-8'), ('rust', 'en_US.UTF-8')])

            def strict_rust(side_name, run_case, run_work, fixture):
                # Rust が場面の地域設定で旧版と同じく strict になったら落ちる。
                locale = self.m.base_env(run_case, run_work)['LC_ALL']
                return side(20, b'', failure) if locale == 'en_US.UTF-8' else side(0, out)
            with self.assertRaises(self.m.Mismatch):
                self.m.approved_locale(case, work, None, run=strict_rust)

    def test_startup_groups(self):
        self.assertEqual(self.m.classify_startup(result(-2)), (-2, False, '', ''))
        self.assertEqual(self.m.classify_startup(result(1, b'', b'Fatal Python error: init_import_site\nKeyboardInterrupt\n'))[3], 'KeyboardInterrupt')


# ---------------------------------------------------------------- 偽の実行物

# 偽の実行物の入口(sh)。場面の `TZ` は、偽の実行物の Python 自身の `import time` を止めうる(壊れた時刻帯の場面)ので、
# 控えてから UTC で起動し、旧版へは元の値を渡す。
FAKE_ENTRY = '''#!/bin/sh
if [ "${{TZ+x}}" = x ]; then R4H_FAKE_TZ="$TZ"; export R4H_FAKE_TZ; fi
TZ=UTC exec {python} -IB {script} "$@"
'''

# 偽の実行物の入口で、次の秒の境目の 50 ミリ秒後まで眠る行(CPU は回さない)。旧版の回と偽の実行物の回の書き込みが、必ず
# 別の秒になる。場面の `TZ` が眠る Python の `import time` を止めないよう、`TZ=UTC` で起動する。
NEXT_SECOND = "TZ=UTC {python} -I -c 'import time; time.sleep(1.05 - time.time() % 1)'"

FAKE = '''import os, re, subprocess, sys
WRAP, LEGACY, MUTATION = {wrap!r}, {legacy!r}, {mutation!r}
wrapped = any(key.startswith('R4H_CONTRACT_') for key in os.environ)
argv = [{python!r}, '-I', '-B'] + ([WRAP] if wrapped else []) + [LEGACY] + sys.argv[1:]
env = dict(os.environ)
if 'R4H_FAKE_TZ' in env:
    env['TZ'] = env.pop('R4H_FAKE_TZ')
else:
    env.pop('TZ', None)
done = subprocess.run(argv, capture_output=True, env=env)
out, err, code = done.stdout, done.stderr, done.returncode
# Rust と同じく、`import time` の呼出履歴の旧スクリプトのパスを固定名にする。
err = err.replace(('File "%s"' % LEGACY).encode(), b'File "host-check.py"')
store = None
for i, arg in enumerate(sys.argv):
    if arg == '--store' and i + 1 < len(sys.argv):
        store = sys.argv[i + 1]
if MUTATION == 'byte' and out:
    out = out[:-2] + bytes([out[-2] ^ 1]) + out[-1:]
elif MUTATION == 'code':
    code = code + 1
elif MUTATION == 'lastline':
    err = err.replace(b'RuntimeError', b'ValueError')
elif MUTATION == 'mode' and store:
    for name in os.listdir(store):
        if name.endswith('.json'):
            os.chmod(os.path.join(store, name), 0o644)
elif MUTATION == 'zone' and store:
    for name in os.listdir(store):
        if name.endswith('.json'):
            path = os.path.join(store, name)
            data = open(path, 'rb').read()
            open(path, 'wb').write(re.sub(rb'[+-][0-9]{{4}}"', b'+0100"', data))
elif MUTATION == 'leftover' and store:
    open(os.path.join(store, '.left.%d.tmp' % os.getpid()), 'wb').close()
elif MUTATION in ('datefmt', 'datepast') and store:
    # 証明の日時の形式を崩す(日付と時刻の間の T を空白に)か、年を 2000 にする(実行の間の外)。
    pattern, replace = ((rb'("date": "[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}})T', rb'\\1 ') if MUTATION == 'datefmt'
                        else (rb'"date": "[0-9]{{4}}', b'"date": "2000'))
    for name in os.listdir(store):
        if name.endswith('.json'):
            path = os.path.join(store, name)
            data = open(path, 'rb').read()
            open(path, 'wb').write(re.sub(pattern, replace, data))
elif MUTATION == 'sleep':
    import time
    time.sleep(30)
sys.stdout.buffer.write(out)
sys.stderr.buffer.write(err)
sys.exit(code if code >= 0 else 128 - code)
'''


class FakeExecutables(unittest.TestCase):
    """差を入れた偽の実行物で、比較が落ちること(と、差を入れない偽の実行物では通ること)。"""

    def setUp(self):
        self.m = get_subject()
        self.folder = tempfile.TemporaryDirectory(prefix='r4h-self-')
        self.base = Path(os.path.realpath(self.folder.name))
        self.cases = {case.name: case for case in self.m.all_cases()}

    def tearDown(self):
        self.m.remove(self.base)
        self.folder.cleanup()

    def fake(self, mutation, *, next_second=False):
        script = self.base / f'fake-{mutation}.py'
        script.write_text(FAKE.format(python=sys.executable, wrap=str(self.m.WRAP), legacy=str(self.m.LEGACY), mutation=mutation))
        path = self.base / (f'fake-{mutation}' + ('-next-second' if next_second else ''))
        entry = FAKE_ENTRY.format(python=sys.executable, script=script)
        if next_second:
            lines = entry.split('\n')
            entry = '\n'.join(lines[:2] + [NEXT_SECOND.format(python=sys.executable)] + lines[2:])
        path.write_text(entry)
        path.chmod(0o755)
        return path

    def run_with(self, name, mutation, **change):
        case = dataclasses.replace(self.cases[name], **change)
        return self.m.run_case(case, self.base / 'runs', self.fake(mutation))

    def test_an_unchanged_fake_passes(self):
        for name in ('B-elf', 'C-get-missing', 'E-time-UTC-1795737600', 'D-ok', 'E-import-off-p172801-identity',
                     'E-import-name-bad-write', 'E-rule-EST5EDT,M0.1.0,M11.1.0-1719792000'):
            with self.subTest(name=name):
                self.run_with(name, 'none')

    def import_passing(self, tz):
        """`import time` を通る時刻帯のファイルで書く `check='import'` の場面(Mac で `IMPORT_FILES` の書き込みが通ったときの形)。"""
        return dataclasses.replace(self.cases['E-import-name-bad-write'], name=f'self-import-passing-{tz}-write',
                                   env={'TZ': lambda w, n=tz: w.i('tz/' + n)})

    def test_an_import_passing_write_across_a_second_passes(self):
        """`import time` を通った回の新しい証明の日時は、秒の境目をまたいでも、形式・実行の間・時差を確かめて通る。"""
        case = self.import_passing('name-utf8')
        with mock.patch.object(self.m, 'IMPORT_DATED', []) as dated:
            old, new = self.m.run_case(case, self.base / 'runs', self.fake('none', next_second=True))
        self.assertEqual(dated, [case.name])
        dates = []
        for result in (old, new):
            bodies = [body for name, (kind, _, body) in result.tree.items() if name.endswith(b'.json')]
            self.assertEqual(len(bodies), 1)
            dates.append(re.search(rb'"date": "([^"]+)"', bodies[0])[1])
        self.assertNotEqual(dates[0], dates[1])  # 本当に別の秒に書いた(またいだ)

    def test_import_passing_date_changes_fail(self):
        """`import time` を通った回でも、時差・日時の形式・実行の間の外を変えた偽の実行物は落ちる。"""
        for tz, mutation in (('off-p172800', 'zone'), ('name-utf8', 'datefmt'), ('name-utf8', 'datepast')):
            with self.subTest(tz=tz, mutation=mutation), self.assertRaises(self.m.Mismatch):
                self.m.run_case(self.import_passing(tz), self.base / 'runs', self.fake(mutation))

    def test_each_mutation_fails(self):
        for name, mutation in (('B-elf', 'byte'), ('C-get-missing', 'code'), ('E-time-UTC-1795737600', 'mode'),
                               ('E-time-Asia/Tokyo-1795737600', 'zone'), ('E-time-UTC-1795737600', 'leftover'),
                               ('E-import-off-p172801-help', 'lastline'), ('E-rule-EST5EDT,M13.1.0,M11.1.0-1782864000', 'zone')):
            with self.subTest(name=name, mutation=mutation), self.assertRaises(self.m.Mismatch):
                self.run_with(name, mutation)

    def test_a_timeout_is_not_a_pass(self):
        with self.assertRaises(self.m.Mismatch):
            self.run_with('B-elf', 'sleep', timeout=2)

    def test_a_missing_fixture_is_not_a_pass(self):
        with self.assertRaises(OSError):
            self.m.run_case(self.cases['B-elf'], self.base / 'runs', self.base / 'nonexistent')
        with self.assertRaises(ValueError):
            self.m.fixture_path('relative')


# ---------------------------------------------------------------- 起動の補助と包み

class Launcher(unittest.TestCase):
    def setUp(self):
        self.m = get_subject()
        self.folder = tempfile.TemporaryDirectory(prefix='r4h-self-')
        self.base = Path(os.path.realpath(self.folder.name))

    def tearDown(self):
        self.m.remove(self.base)
        self.folder.cleanup()

    def test_the_child_receives_exactly_the_comparator_environment(self):
        work = self.m.Work(self.base / 'env')
        case = self.m.Case('env', 'F', [], env={'R4H_X': 'é\udcff', 'LC_ALL': None}, launch={})
        env = self.m.base_env(case, work)
        spec = {'argv': ['/usr/bin/env'], 'env': env, 'pid_file': str(work.scratch / 'pid')}
        path = work.scratch / 'spec.json'
        path.write_text(json.dumps(self.m.encode_json(spec)), encoding='utf-8')
        done = self.m.run_command([sys.executable, '-I', '-B', str(self.m.LAUNCH), str(path)], cwd=work.root, env={'PATH': '/usr/bin:/bin'})
        self.assertEqual(done.returncode, 0, done.stderr)
        got = dict(line.split(b'=', 1) for line in done.stdout.split(b'\n') if line)
        self.assertEqual(got, {os.fsencode(k): os.fsencode(v) for k, v in env.items()})
        self.assertEqual(int((work.scratch / 'pid').read_text()) > 0, True)

    def test_the_core_limit_reaches_the_child(self):
        work = self.m.Work(self.base / 'core')
        spec = {'argv': [sys.executable, '-I', '-c', 'import resource; print(resource.getrlimit(resource.RLIMIT_CORE)[0])'],
                'env': {'PATH': '/usr/bin:/bin'}, 'core': 0}
        path = work.scratch / 'spec.json'
        path.write_text(json.dumps(spec), encoding='utf-8')
        done = self.m.run_command([sys.executable, '-I', '-B', str(self.m.LAUNCH), str(path)], cwd=work.root, env={'PATH': '/usr/bin:/bin'})
        self.assertEqual((done.returncode, done.stdout), (0, b'0\n'), done.stderr)

    def test_exec_failure_is_reported(self):
        work = self.m.Work(self.base / 'exec')
        case = self.m.Case('exec', 'F', [], launch={})
        with self.assertRaises(self.m.Mismatch):
            self.m.run_side('rust', case, work, self.base / 'nonexistent-binary')

    def test_wrapper_without_injection_equals_the_plain_start(self):
        cases = {case.name: case for case in self.m.all_cases()}
        for name in self.m.PARITY_CASES:
            with self.subTest(name=name):
                case = cases[name]
                if case.check == 'full' and name.startswith('E-'):
                    case = dataclasses.replace(case, check='date')
                self.m.wrap_parity(case, self.base)

    def test_a_sender_that_keeps_the_write_end_stops_at_its_limit(self):
        if not self.m.IS_LINUX:
            return  # 起動の途中の SIGINT の場面は Linux だけ(skip にすると比較器が自己検査を不合格にする)
        work = self.m.startup_work(self.base)
        before = self.m.tree(work.inputs)
        outcome, sent, gone = self.m.startup_run('old', work, sys.executable, 0, keep_write_end=True, absent_timeout=15)
        self.assertEqual(sent, 'timeout')
        with self.assertRaises(self.m.Mismatch):
            self.m.check_startup_outcome('old', 0, outcome, sent, gone, before, work)


# ---------------------------------------------------------------- 静的な検査

class Static(unittest.TestCase):
    """差し込みを製品の経路で有効にできないこと。"""

    def sources(self, folder):
        return [path for path in (ROOT / folder).rglob('*.rs')]

    def test_contract_names_only_in_the_contract_entry(self):
        entry = ROOT / 'native/crates/cli/examples/r4h_contract.rs'
        found = [path for path in self.sources('native/crates') if 'R4H_CONTRACT_' in path.read_text(encoding='utf-8') and path != entry]
        self.assertEqual(found, [])
        self.assertIn('R4H_CONTRACT_', entry.read_text(encoding='utf-8'))

    def test_no_environment_reads_in_the_parts(self):
        pattern = re.compile(r'env::var')
        paths = self.sources('native/crates/cli/src/commands/host_check') + [ROOT / 'native/crates/platform/src/r4h.rs']
        self.assertGreater(len(paths), 5)
        for path in paths:
            self.assertIsNone(pattern.search(path.read_text(encoding='utf-8')), str(path))

    def test_the_product_registry_does_not_name_r4h(self):
        for rel in ('native/crates/cli/src/commands/mod.rs', 'native/crates/cli/src/main.rs'):
            text = (ROOT / rel).read_text(encoding='utf-8')
            for word in ('host_check', 'host-check', 'r4h'):
                self.assertNotIn(word, text, rel)


if __name__ == '__main__':
    unittest.main()
