#!/usr/bin/env python3
"""R4X-4 の比較器(check_review_agent.py)と変異の枠(review_agent_mutations.py)の自己検査。旧版も Rust も起動せず、比べ方の
誤り・ケースの欠け・印の付け忘れで不合格になることを確かめる。観測用の包みだけは cc で組んで起動する。

    python3 -B -m unittest discover -s native/ci -p 'test_review_agent.py'

Mac の経路の模擬は、R4X4_TEST_FIXTURE に今回ビルドした review_agent_contract の絶対パスを渡したときだけ流す(基準の容器)。
"""
import base64
import contextlib
import copy
import dataclasses
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock
import zlib

HERE = Path(__file__).resolve().parent


def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


check = load('check_review_agent')
mutations = load('review_agent_mutations')
shared = mutations.shared
base = check.base

OLD_PATH = str(check.OLD).encode()
SCHEMA_CAT = {'point': b'schema-cat', 'argv': [b'cat'], 'env': []}
WORK = {'work': ('directory', 0o755, None)}
CWD_LOST = b'error retrieving current directory: getcwd: cannot access parent directories: No such file or directory\n'


def side(returncode=0, stdout=b'', stderr=b'', legacy=True, records=None, marks=None, tree=None, prompt=None, initial=None):
    """1 つの側。旧版には、104 行の cat の起動の記録を 1 つ入れる。"""
    tree = dict(WORK) if tree is None else tree
    records = dict(records or {})
    if legacy:
        records['cat'] = [dict(SCHEMA_CAT), *records.get('cat', [])]
    return check.Side(returncode, stdout, stderr, tree, records, marks or [], 100, False,
                      dict(tree if initial is None else initial), prompt=prompt)


def rust(*args, **kw):
    return side(*args, legacy=False, **kw)


def boundary(legacy, stderr=b'', extra=None, inside=None, prompt=b'text'):
    """境界に届いて止められた側。旧版の木には、空の help.txt を持つ一時フォルダがある。"""
    tree = {**WORK, **(extra or {})}
    if legacy:
        tree['tmp/tmp.Ab12Cd34Ef'] = ('directory', 0o700, None)
        tree.update({f'tmp/tmp.Ab12Cd34Ef/{name}': value for name, value in (inside or {'help.txt': ('file', 0o600, b'')}).items()})
    value = side(-signal.SIGKILL, stderr=stderr, legacy=legacy, tree=tree, initial=WORK, prompt=prompt)
    value.at_boundary = True
    return value


def timeouts(*argvs, **change):
    """timeout の起動の記録(親は側の pid 100)。argv を書かなければ、456 行の確かめの 1 回。"""
    return {'timeout': [{'point': b'timeout', 'argv': list(argv), 'env': [b'A=1'], 'cwd': b'/w', 'fd0': b'file', 'fd1': b'char', 'fd2': b'char',
                         'ppid': b'100', **change} for argv in argvs or (check.TIMEOUT_CHECK,)]}


def case(**kw):
    return check.Case(**{**dict(group='g', label='l', args=list(check.D)), **kw})


class Base(unittest.TestCase):
    def setUp(self):
        base.BACK = base.Back(bash={}, libc={})
        self.addCleanup(setattr, base, 'BACK', None)
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)

    def compare(self, c, old, new, **kw):
        return check.compare_sides(c, self.root, copy.deepcopy(old), copy.deepcopy(new), **kw)

    def assertSame(self, found):
        self.assertEqual(found, [])

    def assertFound(self, text, found):
        self.assertTrue(any(text in problem for problem in found), found)


class CompareTest(Base):
    def test_equal_sides_have_no_problem(self):
        self.assertSame(self.compare(case(), side(2, stderr=b'x\n'), rust(2, stderr=b'x\n')))

    def test_every_field_difference_is_found(self):
        self.assertFound('終了値', self.compare(case(), side(2), rust(20)))
        self.assertFound('stderr', self.compare(case(), side(2, stderr=b'a\n'), rust(2, stderr=b'b\n')))
        self.assertFound('stdout', self.compare(case(), side(stdout=b'a'), rust()))
        self.assertFound('ファイルの残り', self.compare(case(), side(), rust(tree={'work': ('directory', 0o700, None)}, initial=WORK)))
        self.assertFound('ファイルの残り', self.compare(case(), side(), rust(tree={**WORK, 'work/x': ('file', 0o644, b'')}, initial=WORK)))

    def differs(self, *sides):
        """不合格になるか(英語へ戻せない行は、`run_case` が不合格にする)。"""
        try:
            return self.compare(*sides)
        except base.Mismatch as error:
            return [str(error)]

    @mock.patch.object(check, 'MAC_NAMES', False)
    def test_only_the_old_side_may_show_the_warning_after_the_usage(self):
        """消えた cwd の使い方の誤り(#613): 旧版だけ、警告が使い方の文の直後に回った形を認める。ほかの形と、Rust の側は認めない。
        Mac では、作業フォルダが消えた件を流さないので、Linux の形で確かめる。"""
        gone = case(cwd='GONE')
        warning = b'job-working-directory: ' + CWD_LOST
        start = b'shell-init: ' + CWD_LOST + warning
        head, usage = start + 'ERROR [usage] --runner に値が必要です\n'.encode(), check.USAGE
        first, late = head + warning + usage, head + usage + warning
        self.assertEqual(self.compare(gone, side(2, stderr=first), rust(2, stderr=first)), [])
        self.assertEqual(self.compare(gone, side(2, stderr=late), rust(2, stderr=first)), [])
        cut = usage.index(b'\n', len(usage) // 2) + 1
        wrong = {'欠けた': head + usage, '前と後の 2 回': first + warning, '後に 2 回': late + warning,
                 '前に 2 回': head + warning + warning + usage,
                 '途中の行の間': head + usage[:cut] + warning + usage[cut:],
                 '途中の行の中': head + usage[:cut - 3] + warning + usage[cut - 3:],
                 '文の中身が違う': head + usage.replace(b'CLI', b'cli', 1) + warning,
                 '文の最後の行が無い': head + usage[:usage.rindex(b'\n', 0, -1) + 1] + warning,
                 '警告の中身が違う': head + usage + warning.replace(b'getcwd', b'getwd'),
                 '警告の後に続きがある': late + b'x\n', '警告の改行が無い': late[:-1],
                 'ERROR の行が無い': start + usage + warning}
        for name, text in wrong.items():
            with self.subTest(side='旧版', form=name):
                self.assertTrue(self.differs(gone, side(2, stderr=text), rust(2, stderr=first)))
        for name, text in {**wrong, '後に回った': late}.items():
            for old in (first, late):
                with self.subTest(side='Rust', form=name, old=old == late):
                    self.assertTrue(self.differs(gone, side(2, stderr=old), rust(2, stderr=text)))
        self.assertTrue(self.differs(gone, side(3, stderr=late), rust(2, stderr=first)))
        self.assertTrue(self.differs(case(), side(2, stderr=late), rust(2, stderr=first)))
        two = [side(2, stderr=text) for text in (first, late)]
        for one in two:
            one.masked = check.mask_side(gone, self.root, one)
        self.assertSame([p for p in check.compare_old(gone, self.root, *two) if 'stderr' in p])

    def test_timeout_is_a_failure(self):
        slow = side()
        slow.timed_out = True
        self.assertFound('時間切れ', self.compare(case(), slow, rust()))

    def test_one_byte_of_the_prompt_is_found(self):
        text = '本文\n'.encode() * 3000
        self.assertSame(self.compare(case(), side(prompt=text), rust(prompt=text)))
        for at in (0, len(text) // 2, len(text) - 1):
            wrong = text[:at] + bytes([text[at] ^ 1]) + text[at + 1:]
            self.assertFound('組み立てた本文', self.compare(case(), side(prompt=text), rust(prompt=wrong)))
        self.assertFound('組み立てた本文', self.compare(case(), side(prompt=text), rust(prompt=text + b'\n')))

    def test_missing_prompt_copy_is_a_failure(self):
        self.assertFound('写しが無い', self.compare(case(), side(prompt=b'x'), rust()))
        self.assertFound('写しが無い', self.compare(case(), side(prompt=b''), rust()))
        self.assertFound('Rust だけが', self.compare(case(), side(), rust(prompt=b'x')))

    def test_schema_cat_is_required_once(self):
        # 104 行の cat は地点に数えず、記録に 1 回だけ在ることを確かめる。
        twice = side(records={'cat': [dict(SCHEMA_CAT)]})
        self.assertFound('104 行の cat', self.compare(case(), twice, rust()))
        none = side()
        none.records = {}
        self.assertFound('104 行の cat', self.compare(case(), none, rust()))
        # Rust は 104 行の分の cat を起動しない。
        self.assertFound('Rust が cat を起動した', self.compare(case(), side(), rust(records={'cat': [dict(SCHEMA_CAT, ppid=b'100')]})))

    def test_forbidden_tools_are_found(self):
        for tool in ('mkdir', 'date', 'wc', 'cut', 'mktemp', 'python3', 'runner'):
            started = rust(records={tool: [{'argv': [tool.encode()], 'env': [], 'ppid': b'100'}]})
            self.assertFound(f'Rust が {tool} を起動した', self.compare(case(), side(), started))

    def test_unknown_old_launch_is_found(self):
        odd = side(records={'date': [{'point': b'unknown', 'argv': [b'date', b'+%x'], 'env': []}]})
        self.assertFound('決まった形でない', self.compare(case(), odd, rust()))

    def test_stop_point_mismatch_is_found(self):
        c = case(stop=('wc', 'TERM'))
        records = {'wc': [{'point': b'wc', 'argv': [b'wc', b'-c'], 'env': []}]}
        stopped = side(-15, records=records, marks=['stop-wc'])
        self.assertSame(self.compare(c, stopped, rust(-15, marks=['stop-wc'])))
        self.assertFound('止めた地点', self.compare(c, stopped, rust(-15, marks=['stop-date'])))
        self.assertFound('止めた地点', self.compare(c, stopped, rust(-15)))
        self.assertFound('起動の記録が旧版に無い', self.compare(c, side(-15, marks=['stop-wc'], records={'date': [
            {'point': b'date', 'argv': [b'date'], 'env': []}]}), rust(-15, marks=['stop-wc'])))

    def test_tree_at_the_stop_point_is_compared(self):
        c = case(stop=('wc', 'TERM'))
        old, new = side(-15, marks=['stop-wc'], records={'wc': [{'point': b'wc', 'argv': [b'wc', b'-c'], 'env': []}]}), rust(-15, marks=['stop-wc'])
        old.stop_tree, new.stop_tree = dict(WORK), {**WORK, 'work/early': ('file', 0o644, b'')}
        self.assertFound('止めた時の木', self.compare(c, old, new))
        new.stop_tree = dict(WORK)
        self.assertSame(self.compare(c, old, new))

    def test_expectations_and_premises_are_applied(self):
        self.assertFound('ケースの前提', self.compare(case(needs=('wc',)), side(), rust()))
        wrong = case(expect=check.expect_code(3))
        found = self.compare(wrong, side(), rust())
        self.assertFound('旧版:', found)
        self.assertFound('Rust:', found)


class BoundaryTest(Base):
    def test_equal_boundaries(self):
        note = 'NOTE: ログ: x\n'.encode()
        self.assertSame(self.compare(case(args=list(check.VALID)), boundary(True, note), boundary(False, note)))

    def test_one_line_at_the_boundary_is_found(self):
        c, note = case(args=list(check.VALID)), 'NOTE: ログ: x\n'.encode()
        self.assertFound('stderr', self.compare(c, boundary(True, note), boundary(False)))
        self.assertFound('stderr', self.compare(c, boundary(True, note), boundary(False, note.replace(b'x', b'y'))))
        self.assertFound('stderr', self.compare(c, boundary(True), boundary(False, note)))
        printed = boundary(False)
        printed.stdout = b'x'
        self.assertFound('stdout', self.compare(c, boundary(True), printed))
        self.assertFound('組み立てた本文', self.compare(c, boundary(True), boundary(False, prompt=b'other')))

    def test_only_one_side_at_the_boundary_is_found(self):
        c = case(args=list(check.VALID))
        self.assertFound('境界に届いたか', self.compare(c, side(2), boundary(False)))
        self.assertFound('境界に届いたか', self.compare(c, boundary(True), rust(2)))
        self.assertFound('終了値', self.compare(c, side(0), rust(99)))

    def test_the_tree_at_the_boundary(self):
        c = case(args=list(check.VALID))
        extra = {'work/log.md': ('file', 0o644, b'log\n'), 'work/l': ('symlink', 0o777, b'a')}
        self.assertSame(self.compare(c, boundary(True, extra=extra), boundary(False, extra=extra)))
        for label, wrong in (('ログへ 1 行足した', {**extra, 'work/log.md': ('file', 0o644, b'log\nmore\n')}),
                             ('リンク先が変わった', {**extra, 'work/l': ('symlink', 0o777, b'b')}),
                             ('ファイルが 1 つ増えた', {**extra, 'work/new': ('file', 0o644, b'')}),
                             ('1 つ減った', {'work/log.md': extra['work/log.md']})):
            with self.subTest(label):
                self.assertFound('ファイルの残り', self.compare(c, boundary(True, extra=extra), boundary(False, extra=wrong)))

    def test_the_timeout_check_is_compared(self):
        def run(ours, theirs, args=check.VALID, **kw):
            old, new = boundary(True), boundary(False)
            if '--dry-run' in args:
                old, new = side(), rust()
            old.records.update(ours)
            new.records.update(theirs)
            return self.compare(case(args=list(args)), old, new, **kw)
        help_run = [b'timeout', b'-k', b'5', b'20', b'codex', b'--help']
        self.assertSame(run(timeouts(check.TIMEOUT_CHECK, help_run), timeouts()))
        self.assertFound('確かめの回数', run(timeouts(), {}))
        self.assertFound('確かめの回数', run({}, timeouts()))
        self.assertFound('確かめの回数', run(timeouts(), timeouts(check.TIMEOUT_CHECK, check.TIMEOUT_CHECK)))
        self.assertFound('確かめの形でない', run(timeouts(), timeouts(help_run)))
        for key in ('cwd', 'fd0', 'fd1', 'fd2'):
            self.assertFound(f'timeout の {key}', run(timeouts(), timeouts(**{key: b'other'})))
        self.assertFound('子の環境', run(timeouts(), timeouts(env=[b'A=2'])))
        self.assertFound('親が Rust でない', run(timeouts(), timeouts(ppid=b'7')))
        # `--dry-run` では、Rust は流さない。
        self.assertSame(run(timeouts(), {}, check.D))
        self.assertFound('--dry-run で timeout', run(timeouts(), timeouts(), check.D))
        # 旧版の記録が無い Mac では、回数と argv だけを見る。
        self.assertSame(run({}, timeouts(), measured=True))
        self.assertFound('2 回', run({}, timeouts(check.TIMEOUT_CHECK, check.TIMEOUT_CHECK), measured=True))

    def test_the_boundary_expectation_wants_no_runner(self):
        self.assertEqual(check.expect_boundary(boundary(False), self.root, False), [])
        launched = boundary(False)
        launched.records['runner'] = [{'argv': [b'codex']}]
        self.assertFound('ランナーを起動した', check.expect_boundary(launched, self.root, False))
        self.assertFound('届いていない', check.expect_boundary(rust(), self.root, False))

    def test_only_one_empty_temporary_folder_is_removed(self):
        c = case(args=list(check.VALID))
        self.assertFound('中身が、空の', self.compare(c, boundary(True, inside={'help.txt': ('file', 0o600, b'x')}), boundary(False)))
        self.assertFound('中身が、空の', self.compare(c, boundary(True, inside={'probe.txt': ('file', 0o600, b'')}), boundary(False)))
        second = {'tmp/tmp.ZZZZZZZZZZ': ('directory', 0o700, None)}
        self.assertFound('ちょうど 1 つでない', self.compare(c, boundary(True, extra=second), boundary(False)))
        self.assertTrue(self.compare(c, boundary(True), boundary(False, extra=second)))
        none = boundary(True)
        none.tree = dict(WORK)
        self.assertFound('ちょうど 1 つでない', self.compare(c, none, boundary(False)))
        # 既定表に無いランナーは、プローブの 2 つのファイル。
        unknown = case(args=['--runner', 'x', *check.VALID[2:]])
        probe = {'probe.txt': ('file', 0o600, b''), 'probe.err': ('file', 0o600, b'')}
        self.assertSame(self.compare(unknown, boundary(True, inside=probe), boundary(False)))


class IsoTest(Base):
    def line(self, number, name, tail=b'\xe3'):
        return OLD_PATH + b': line %d: ' % number + name + tail + b': unbound variable\n'

    def test_only_two_lines_are_accepted(self):
        c = case(env=check.loc(LC_ALL='iso1'))
        for number, name in ((273, b'oe_code'), (713, b'pd_real')):
            self.assertTrue(check.iso_failure(c, side(1, stderr=self.line(number, name))))
        self.assertFalse(check.iso_failure(c, side(20, stderr=b'ERROR [prompt] x\n')))
        bad = ((c, side(1, stderr=self.line(284, b'oe_code'))), (c, side(1, stderr=self.line(273, b'pd_real'))),
               (c, side(2, stderr=self.line(273, b'oe_code'))), (c, side(1, stderr=self.line(273, b'oe_code', b''))),
               (c, side(1, stderr=self.line(273, b'oe_code') * 2)), (case(env={'LC_ALL': 'C'}), side(1, stderr=self.line(273, b'oe_code'))),
               (case(env=check.loc(LC_ALL='eucjp')), side(1, stderr=self.line(713, b'pd_real'))))
        for number, (item, old) in enumerate(bad):
            with self.subTest(number), self.assertRaises(check.Mismatch):
                check.iso_failure(item, old)

    def test_result_is_compared_with_the_c_side(self):
        c = case(env=check.loc(LC_ALL='iso1'))
        old, plain = side(1, stderr=self.line(273, b'oe_code')), side(20, stderr=b'ERROR [read] x\n')
        self.assertSame(self.compare(c, old, rust(20, stderr=b'ERROR [read] x\n'), plain=plain))
        self.assertTrue(self.compare(c, old, rust(1, stderr=b'ERROR [read] x\n'), plain=plain))
        self.assertTrue(self.compare(c, old, rust(20, stderr=b'ERROR [read] y\n'), plain=plain))
        self.assertEqual(check.in_c_locale(c).env, {'LC_ALL': 'C'})


    def test_the_cd_line_comes_from_the_iso_side(self):
        # 787 行の cd の行だけは ISO-8859 の旧版と、残りは C の旧版と、全バイトで比べる。
        c = case(env=check.loc(LC_ALL='iso1'))
        cd = OLD_PATH + b': line 787: cd: %s: Not a directory\n'
        failure, error = self.line(713, b'pd_real'), b'ERROR [log] x\n'
        old, plain = side(1, stderr=b'NOTE a\n' + cd % b'\xe3' + failure), side(20, stderr=b'NOTE a\n' + cd % b"$'\\343'" + error)
        shown = check.old_text(c, dataclasses.replace(old, masked=check.mask_side(c, self.root, old))).partition(b'NOTE a\n')[2].split(b'\n')[0] + b'\n'
        good = b'NOTE a\n' + shown + error
        self.assertSame(self.compare(c, old, rust(20, stderr=good), plain=plain))
        for wrong in (good.replace(b'\xe3', b"$'\\343'"), good.replace(b'NOTE a', b'NOTE b'), good.replace(b'[log]', b'[xxx]'), b'NOTE a\n' + error):
            self.assertFound('stderr', self.compare(c, old, rust(20, stderr=wrong), plain=plain))
        fixed = lambda name: check.FIXED_NAME + b': line 787: cd: ' + name + b': x\n'  # noqa: E731
        stop = self.line(713, b'pd_real')
        self.assertEqual(check.iso_text(b'a\n' + fixed(b'I') + stop, b'a\n' + fixed(b'C') + b'rest\n'), b'a\n' + fixed(b'I') + b'rest\n')
        for own, other in ((b'a\n' + fixed(b'I') + stop, b'a\nrest\n'), (b'a\n' + stop, b'a\n' + fixed(b'C')), (b'b\n' + stop, b'a\nrest\n'),
                           (fixed(b'I') * 2 + stop, fixed(b'C') * 2), (b'a\n', b'a\n')):
            with self.subTest(own), self.assertRaises(check.Mismatch):
                check.iso_text(own, other)


class AdmittedTest(Base):
    """認めた差(管理担当の決定 2026-12-26)が、決まった形より広がらないこと。"""

    def tcvn(self, name, key='tcvn'):
        return case(group='動かさない文字コード', label=f'tcvn-443行より前[{name}]', env=check.loc(LC_ALL=key))

    def test_only_0x01_is_removed_in_the_seven_cases(self):
        c, text = self.tcvn('時間'), b'ERROR [usage] a\x01b\n'
        good = text.replace(b'\x01', b'')
        self.assertSame(self.compare(c, side(2, stderr=text), rust(2, stderr=good)))
        for wrong in (text, good.replace(b'b', b'\x02'), good + b'\n', good.replace(b'ERROR', b'NOTE')):
            self.assertFound('stderr', self.compare(c, side(2, stderr=text), rust(2, stderr=wrong)))
        self.assertFound('終了値', self.compare(c, side(2, stderr=text), rust(3, stderr=good)))
        self.assertFound('0x01 が無い', self.compare(c, side(2, stderr=good), rust(2, stderr=good)))
        # 一覧の外のケースと、ほかの文字コードでは除かない。
        for other in (self.tcvn('プロンプトが無い'), dataclasses.replace(c, group='引数'), self.tcvn('時間', 'cutf8')):
            self.assertTrue(self.compare(other, side(2, stderr=text), rust(2, stderr=good)), other.name)

    def test_the_whole_script_is_accepted_only_in_two_cases(self):
        lines = check.OLD.read_bytes().splitlines(True)
        whole, first = b''.join(lines[1:-1]), b'ERROR [usage] a\x01b\n'
        good = b'ERROR [usage] ab\n' + check.USAGE
        for name in ('値なし', '不明な引数'):
            c = self.tcvn(name)
            self.assertSame(self.compare(c, side(2, stderr=first + whole), rust(2, stderr=good)))
            for wrong in (whole[:-1], whole + lines[-1], whole.replace(b'#', b'%', 1), check.USAGE):
                self.assertFound('前提が成り立たない', self.compare(c, side(2, stderr=first + wrong), rust(2, stderr=good)))
            for wrong in (good[:-1], good + b'\n', good.replace(b'ab', b'ac'), b'ERROR [usage] ab\n' + whole, b'ERROR [usage] ab\n'):
                self.assertFound('stderr', self.compare(c, side(2, stderr=first + whole), rust(2, stderr=wrong)))
        self.assertFound('stderr', self.compare(self.tcvn('時間'), side(2, stderr=first + whole), rust(2, stderr=good)))

    def test_the_numbers_of_admitted_cases_are_fixed(self):
        self.addCleanup(check.every_case.cache_clear)
        for name, value in (('SOH_CASES', check.SOH_CASES[1:]), ('SOH_CASES', (*check.SOH_CASES[1:], '無い件')),
                            ('WHOLE_USAGE_CASES', check.WHOLE_USAGE_CASES[1:]), ('WHOLE_USAGE_CASES', (*check.WHOLE_USAGE_CASES, check.SOH_CASES[3]))):
            check.every_case.cache_clear()
            with self.subTest(name), mock.patch.object(check, name, value), self.assertRaises(AssertionError):
                check.every_case()

    def launch(self, tool, c, old_env, rust_env, inherited):
        record = {'point': tool.encode(), 'argv': [tool.encode(), b'x'], 'cwd': b'/', 'ppid': b'100'}
        problems = []
        with mock.patch.object(check, 'LINENO_LEFT_OUT', []) as left:
            check.compare_launch(tool, {**record, 'env': old_env}, {**record, 'env': rust_env}, 100, inherited, problems, c)
        return problems, left

    def test_lineno_is_left_out_only_under_the_three_conditions(self):
        c = case(env=check.loc(LC_ALL='iso1'))
        both = {b'LINENO': b'9', b'RUNNER': b'x'}
        old, new = [b'LINENO=373', b'X=1'], [b'LINENO=9', b'X=1']
        for tool in ('dirname', 'basename'):
            for wrong in (new, [b'X=1']):
                problems, left = self.launch(tool, c, old, wrong, both)
                self.assertEqual(problems, [])
                self.assertEqual(len(left), 1)     # 外した件は、値と有無を記録に残す
        # LINENO のほかの違いは不合格。
        for wrong in ([b'LINENO=9', b'X=2'], [b'LINENO=9'], [*new, b'RUNNER=y']):
            self.assertFound('子の環境', self.launch('dirname', c, old, wrong, both)[0])
        # 条件の 1 つでも欠ければ、LINENO の違いは不合格。
        for tool, item, inherited in (
                ('dirname', case(env=check.loc(LC_ALL='cutf8')), both), ('dirname', case(env={'LC_ALL': 'C'}), both),
                ('cat', c, both), ('wc', c, both), ('date', c, both),
                ('dirname', c, {b'LINENO': b'9'}), ('dirname', c, {b'LINENO': b'9', b'OTHER': b'x'}), ('dirname', c, {b'RUNNER': b'x'})):
            problems, left = self.launch(tool, item, old, new, inherited)
            self.assertFound('子の環境', problems)
            self.assertEqual(left, [])


    def test_the_list_of_lineno_cases_is_fixed(self):
        kept = [('子の環境/a', 'dirname(dirname)', '1', '2'), ('子の環境/b', 'basename(basename)', '1', '2')]
        with mock.patch.object(check, 'LINENO_LEFT_OUT', list(kept)) as left:
            with mock.patch.object(check, 'LINENO_FIXED', check.lineno_list()):
                self.assertEqual(check.check_lineno_left_out(), [])
                left.reverse()
                self.assertEqual(check.check_lineno_left_out(), [])     # 並びの順には依らない
                for wrong in ([], kept[:1], [*kept, kept[0]], [kept[0], ('子の環境/c', *kept[1][1:])], [kept[0], (kept[1][0], 'basename(bin-basename)', '1', '2')]):
                    left[:] = wrong
                    self.assertFound('一覧が固定と違う', check.check_lineno_left_out())
        self.assertEqual(check.LINENO_FIXED[0], 36)
        self.assertRegex(check.LINENO_FIXED[1], '^[0-9a-f]{64}$')


# 旧版と比べない形(管理担当の決定 2026-12-26)と、旧版と比べる近い形: (地域設定, --command・--readonly-flag の値, --log-file の値, 起動した場所)。
TWICE, TWICE_EUC = b'x\xe3\\\x81\\\x81\x82', b'x\x8f\\\xa2\\\xa2\xaf'      # 1 字が逆斜線を 2 回またぐ並び
LEFT_OUT = (
    ('cutf8', TWICE, None, 'work'), ('cutf8', b'x\xf0\\\x9f\\\x9f\x98\x80', None, 'work'), ('cutf8', None, TWICE + b'/x.md', 'work'),
    ('cutf8', None, b'l/x.md', os.fsdecode(TWICE)), ('eucjp', None, TWICE_EUC + b'/x.md', 'work'), ('eucjp', None, b'l/x.md', os.fsdecode(TWICE_EUC)),
    ('cutf8', b'\\\xe3\\', None, 'work'), ('cutf8', None, b'\\\xe3\\/x.md', 'work'), ('cutf8', None, b'l/\\\xe3\\/m/x.md', 'work'),
    ('cutf8', None, b'\xe3\\/m/x.md', 'work'), ('cutf8', None, b'l/\xe3\\/m/x.md', 'work'), ('cutf8', None, b'@R/o/\xe3\\/m/x.md', 'work'),
    ('cutf8', None, b'l/x.md', '\\\udce3\\'), ('cutf8', None, b'l/x.md', '\udce3\\'),
    ('eucjp', None, b'\\\xc6\\/x.md', 'work'), ('eucjp', None, b'\xc6\\/m/x.md', 'work'), ('eucjp', None, b'l/x.md', '\udcc6\\'))
COMPARED = (
    ('cutf8', b'\\\xe3\x81\\', None, 'work'), ('cutf8', None, b'\\\xe3\x81\\/x.md', 'work'), ('cutf8', b'x\xe3\\\x80\x81', None, 'work'),
    ('cutf8', None, b'x\xe3\\\x80\x81/x.md', 'work'), ('eucjp', TWICE_EUC, None, 'work'), ('C', TWICE, None, 'work'), ('iso1', None, TWICE + b'/x.md', 'work'),
    ('cutf8', b'x\xe3\\\x81\\\x82', None, 'work'), ('cutf8', None, b'l/' + TWICE + b'.md', 'work'),
    ('cutf8', '\\あ\\'.encode(), None, 'work'), ('cutf8', b'\xe3\\', None, 'work'), ('cutf8', b'\\\xe3', None, 'work'), ('cutf8', b'\\a\\', None, 'work'),
    ('cutf8', None, 'あ\\/m/x.md'.encode(), 'work'), ('cutf8', None, '\\あ\\/x.md'.encode(), 'work'),      # 切れていない字の直後の逆斜線
    ('cutf8', None, b'\xe3/m/x.md', 'work'), ('cutf8', None, b'l/\\\xe3/m/x.md', 'work'), ('cutf8', None, b'\\\xe3/x.md', 'work'),   # 切れた字の後が /
    ('cutf8', None, b'\xe3\\/x.md', 'work'), ('cutf8', None, b'l/\xe3\\/x.md', 'work'),                      # 最後の階層の、切れた字 + 逆斜線
    ('cutf8', None, b'a\xe3\\/m/x.md', 'work'), ('cutf8', None, b'l/\\\xe3\\.md', 'work'), ('cutf8', None, b'l\\/m/x.md', 'work'),
    ('cutf8', None, None, '\\\udce3\\'), ('cutf8', None, b'@R/o/x.md', '\\\udce3\\'), ('cutf8', None, b'\\\xc6/x.md', 'work'),
    ('C', b'\\\xe3\\', None, 'work'), ('C', None, b'\\\xe3\\/x.md', 'work'), ('iso1', None, b'\\\xe3\\/x.md', 'work'),
    ('eucjp', b'\\\xc6\\', None, 'work'), ('eucjp', None, b'\xc6\\/x.md', 'work'), ('eucjp', None, b'\xa4\xa2\\/m/x.md', 'work'),
    ('eucjp', None, b'\xc6/m/x.md', 'work'))


def wrong_forms():
    """比べる・比べないの分け方が、決めた形と違う物。"""
    def made(key, value, log, cwd):
        args = check.over(b'foo ' + value, value) if value else list(check.D)
        return case(args=args + (['--log-file', log] if log else []), env=check.loc(LC_ALL=key), cwd=cwd)
    return [form for want, forms in ((True, LEFT_OUT), (False, COMPARED)) for form in forms if check.cut_backslash(made(*form)) != want]


class CutTest(Base):
    """1 バイトで切れた字と逆斜線の並び。"""

    def kept(self):
        plain = case(args=[*check.D, '--log-file', b'QZA/x.md'], env=check.loc(LC_ALL='cutf8'))
        return case(args=[*check.D, '--log-file', b'\\\xe3\\/x.md'], env=plain.env, label='並び', kept=True, twin=(plain, b'\\\xe3\\'))

    def result(self, name, legacy=True, **kw):
        name = os.fsdecode(name)
        tree = {**WORK, f'work/{name}': ('directory', 0o755, None), f'work/{name}/x.md': ('file', 0o644, b'log ' + os.fsencode(name) + b'\n')}
        value = side(0, stdout=b'foo\n', stderr='NOTE: ログ: '.encode() + os.fsencode(name) + b'/x.md\n', legacy=legacy,
                     **{**dict(tree=tree, initial=WORK, prompt=b'text'), **kw})
        value.masked = check.mask_side(self.kept(), self.root, value)
        return value

    def test_the_forms_are_exactly_the_decided_ones(self):
        self.assertEqual(wrong_forms(), [])

    def test_wider_conditions_are_found(self):
        def both(table, pattern):
            return {key: re.compile(pattern.replace(b'LEAD', lead)) for key, lead in check.CUT_LEAD.items()}
        wider = (('CUT_BETWEEN', rb'LEAD\\'), ('CUT_BETWEEN', rb'\\LEAD'), ('CUT_BETWEEN', rb'\\[^/]*\\'), ('CUT_BETWEEN', rb'\\LEAD[\\/]'),
                 ('CUT_FIRST', rb'/LEAD\\'), ('CUT_FIRST', rb'LEAD\\[^/]*/'), ('CUT_FIRST', rb'/LEAD[^/]*/'), ('CUT_FIRST', rb'\\[^/]*/'),
                 ('CUT_BETWEEN', rb'(?!)'), ('CUT_FIRST', rb'(?!)'))
        for name, pattern in wider:
            with self.subTest(name, pattern=pattern), mock.patch.object(check, name, both(name, pattern)):
                self.assertTrue(wrong_forms())
        for changed in (lambda *_: False, lambda *_: True):
            with mock.patch.object(check, 'crosses_twice', changed):
                self.assertTrue(wrong_forms())
        # 文字コードの範囲を広げても見つかる。
        for more in ({'ISO-8859-1': rb'[\xc2-\xf4]'}, {'ASCII': rb'[\xc2-\xf4]'}):
            changed = {**check.CUT_LEAD, **more}
            with self.subTest(more), mock.patch.object(check, 'CUT_LEAD', changed), \
                    mock.patch.object(check, 'CUT_BETWEEN', {k: re.compile(rb'\\' + v + rb'\\') for k, v in changed.items()}), \
                    mock.patch.object(check, 'CUT_FIRST', {k: re.compile(rb'/' + v + rb'\\[^/]*/') for k, v in changed.items()}):
                self.assertTrue(wrong_forms())
        for option in (b'--cwd', b'--prompt-file'):
            # ほかの引数の値は見ない。
            args = [*check.D, '--log-file', 'x.md', option.decode(), b'\\\xe3\\']
            self.assertFalse(check.cut_backslash(case(args=args, env=check.loc(LC_ALL='cutf8'))))

    def test_a_character_across_two_backslashes(self):
        # 旧版の値が決まらない形と、旧版が渡した値か決まった値を使う形(2026-12-26 に、表示・ログの置き場・本文の 3 か所を 12 回ずつ測った)。
        found = ('78 E3 5C 81 5C 81 82', '78 F0 5C 9F 5C 9F 98 80', '78 E0 5C A0 5C A0 80', '78 E3 5C 81 5C 5C 81 82', '78 E3 5C 5C 81 5C 81 82',
                 '78 E3 5C 81 5C 81 5C 81 82', '78 F0 5C 9F 98 5C 9F 98 80', '78 F0 9F 5C 98 5C 98 80', '78 E3 5C 81 5C 81 82 7A 5C 7A')
        fixed = ('5C E3 81 5C', '78 E3 5C 80 81', '78 E3 81 5C 82', '78 F0 5C 9F 98 80', '78 E3 5C 81 5C', '78 E3 5C 81 5C 7A', '78 E3 5C 81 5C 82',
                 '78 F0 5C 9F 5C 98 80', '78 F0 5C 9F 5C 98 5C 80', '78 F0 9F 5C 98 5C 80', '78 E3 5C 81 5C 81 82 E3', '78 E3 5C 81 5C 81 82 FF')
        for want, forms in ((True, found), (False, fixed)):
            for form in forms:
                self.assertEqual(check.crosses_twice(bytes.fromhex(form), 'UTF-8'), want, form)
        self.assertTrue(check.crosses_twice(TWICE_EUC, 'EUC-JP'))
        self.assertFalse(check.crosses_twice(b'x\xa4\\\xa2', 'EUC-JP'))

    def test_kept_cases_are_only_the_forms(self):
        kept = [c for c in check.every_case() if c.kept]
        self.assertEqual({c.group for c in kept}, {'値の読み方', 'プロンプトの組み立て'})
        for c in kept:
            self.assertTrue((check.cut_backslash if c.group == '値の読み方' else check.cut_prompt)(c), c.name)
        missed = [c.name for c in check.every_case() if not c.kept and not c.fixed and (check.cut_backslash(c) or check.cut_prompt(c))]
        self.assertEqual(missed, [])
        self.assertEqual({c.name for c in kept}, set(check.load_expected()))

    def wrong_prompts(self):
        """本文の比べる・比べないの分け方が、決めた形と違う物。"""
        block, form, long = check.SCHEMA, b'\\\xe3\\', b'y' * 5000
        out = ((b'x' + form + block, 'cutf8'), (b'x' + form + b'\n\n' + block + b' \n', 'cutf8'), (b'\xe3\\ y' + block, 'cutf8'), (long + form + block, 'jautf8'),
               (b'\xe3\\' + b'y' * 4094 + block, 'cutf8'), (b'h' * 600 + b'\xe3\\' + b'y' * 4094 + block, 'cutf8'), (b'x' + form + block + b'\n\n' + block, 'cutf8'))
        out += ((TWICE + block, 'cutf8'), (b'h' * 600 + b'\xe3\\\x81\\\x81\x82' + b'y' * 4090 + block, 'cutf8'))       # 1 字が逆斜線を 2 回またぐ
        compared = ((b'\\\xe3\x81\\' + block, 'cutf8'), (TWICE, 'cutf8'), (TWICE + long + block, 'cutf8'), (TWICE_EUC + block, 'eucjp'),
                    (b'h' * 600 + b'\xe3\\\x81\\\x81\x82' + b'y' * 4091 + block, 'cutf8'), (b'x\xe3\\\x81\\\x82' + block, 'cutf8'),
                    (b'x' + form, 'cutf8'), (b'x' + form + block + b'z', 'cutf8'), (b'x' + form + block[:-1], 'cutf8'), (block + form, 'cutf8'),       # 末尾にブロックが無い
                    (b'x' + form + long + block, 'cutf8'), (b'h' * 600 + b'\xe3\\' + b'y' * 4095 + block, 'cutf8'),                                 # 窓の外
                    (b'x\xe3\\\x80\x81' + block, 'cutf8'), (b'x\xe3\\yz' + block, 'cutf8'), (b'x\\\xe3y' + block, 'cutf8'), (b'\\\xe3' + block, 'cutf8'),
                    ('x\\あ\\'.encode() + block, 'cutf8'), (b'\\\xff\\' + block, 'cutf8'), (b'x' + block, 'cutf8'),
                    (b'x' + form + block, 'C'), (b'x' + form + block, 'iso1'), (b'x' + form + block, 'eucjp'), (b'x\\\xa4\\' + block, 'eucjp'))
        return [(data[:20], key) for want, forms in ((True, out), (False, compared)) for data, key in forms
                if check.cut_prompt(case(setup=check.layout(prompt=data), env=check.loc(LC_ALL=key))) != want]

    def test_only_the_decided_prompts_are_left_out(self):
        self.assertEqual(self.wrong_prompts(), [])
        lead = check.CUT_LEAD['UTF-8']
        for pattern in (lead + rb'\\', rb'\\' + lead, rb'\\' + lead + rb'\\', rb'(?:^|\\)[\x80-\xff]\\', rb'\\', rb'(?!)'):
            with self.subTest(pattern), mock.patch.object(check, 'CUT_ALONE', re.compile(pattern)):
                self.assertTrue(self.wrong_prompts())
        with mock.patch.object(check, 'crosses_twice', lambda *_: False):
            self.assertTrue(self.wrong_prompts())
        for changed in (lambda data: data.decode('utf-8', 'surrogateescape'), lambda data: data.decode('utf-8', 'surrogateescape')[-4096:]):
            with mock.patch.object(check, 'prompt_window', changed):     # 窓を広げる・狭める変異
                self.assertTrue(self.wrong_prompts())

    def test_the_whole_body_and_the_note_are_compared(self):
        body, block = b'x\\\xe3\\\n\n', check.SCHEMA
        good = body + b'\n\n' + block

        def found(prompt, note=check.NOTE_REMOVED):
            log = {'l.md': ('file', 0o644, base.LOG_LEAD + b'\n' + note.encode() + b'\n')}
            return check.expect_body(body, check.NOTE_REMOVED)(side(prompt=prompt, tree=log), None, False)
        self.assertEqual(found(good), [])
        for wrong in (good.replace(b'\xe3', b''), good.replace(b'\xe3', b'\xe4'), good + b' ', good[1:], body + block + b'\n\n' + block, b'\n\n' + block, b'', None):
            self.assertFound('本文が期待と違う', found(wrong))
        self.assertFound('の行が無い', found(good, check.NOTE_ADDED))
        # 固定した期待で確かめる件でも、ケースの期待を Rust に当てる。
        c = dataclasses.replace(self.kept(), expect=lambda *a: ['本文が違う'])
        raw = b'\\\xe3\\'
        want = {c.name: check.kept_outcome(c, self.root, self.result(raw), legacy=True)}
        self.assertEqual(check.kept_problems(c, self.root, self.result(raw, False), want), ['Rust: 本文が違う'])

    def test_prompts_across_a_backslash_are_in_the_cases(self):
        cases = {c.label: c for c in check.every_case() if c.group == 'プロンプトの組み立て'}
        self.assertEqual(sum('[逆斜線をまたぐ ' in label for label in cases), 45)
        self.assertEqual(sum('[ランダム逆斜線' in label for label in cases), 24 * len(check.PROMPT_LOCALES))
        self.assertEqual(sum(label.startswith('値の決まらない並び[') for label in cases), 53)
        self.assertEqual(sum(c.kept for c in cases.values()), 36)
        self.assertFalse(any(c.kept for label, c in cases.items() if '逆斜線' in label))
        samples = check.random_backslashes(24, 'r4x4-backslash-cutf8')
        self.assertFalse(any(check.undecided(data) for data in samples))
        crossed = [data for data in samples if re.search(rb'\xe3\\\x81\x82|\xc3\\\xa9', data) and data.rstrip().endswith(check.SCHEMA)]
        self.assertGreaterEqual(len(crossed), 5)
        self.assertTrue(check.undecided(b'\xe3\\a'))
        self.assertTrue(check.undecided(b'x\\\xe3\\a'))
        self.assertFalse(check.undecided(b'x\xe3\\\x80\x81'))

    def test_every_field_is_compared_with_the_fixed_expectation(self):
        c, raw = self.kept(), b'\\\xe3\\'
        want = {c.name: check.kept_outcome(c, self.root, dataclasses.replace(check.back_to_raw(self.result(b'QZA'), raw),
                                                                                masked=self.result(raw).masked), legacy=True)}
        self.assertSame(check.kept_problems(c, self.root, self.result(raw, False), want))
        self.assertFound('固定した期待が無い', check.kept_problems(c, self.root, self.result(raw, False), {}))
        good = self.result(raw, False)
        for text, change in (('returncode', {'returncode': 2}), ('stdout', {'stdout': b'x\n'}), ('stderr', {'stderr': good.stderr + b'x\n'}),
                             ('prompt', {'prompt': b'other'}), ('marks', {'marks': ['stop-date']}),
                             ('tree', {'tree': {**good.tree, 'work/more': ('file', 0o644, b'')}}),
                             ('tree', {'tree': {**good.tree, 'work/a': ('directory', 0o755, None)}}),
                             ('tree', {'tree': {k: v for k, v in good.tree.items() if not k.endswith('.md')}}),
                             ('tree', {'tree': {k.replace('\udce3', '\udce4'): v for k, v in good.tree.items()}}),
                             ('道具を起動した', {'records': {'date': [{'argv': [b'date'], 'env': []}]}}),
                             ('道具を起動した', {'records': {'dirname': [{'argv': [b'dirname', b'x'], 'env': []}]}})):
            value = dataclasses.replace(good, masked=None, **change)
            value.masked = check.mask_side(c, self.root, value)
            with self.subTest(text, change=list(change)):
                self.assertFound(text, check.kept_problems(c, self.root, value, want))
        good.timed_out = True
        self.assertFound('時間切れ', check.kept_problems(c, self.root, good, want))

    def test_a_kept_case_may_launch_only_one_timeout_check(self):
        raw, dry = b'\\\xe3\\', self.kept()
        c = dataclasses.replace(dry, args=[*check.VALID, *dry.args[len(check.D):]])
        self.assertEqual((c.dry_run, dry.dry_run), (False, True))
        want = {c.name: check.kept_outcome(c, self.root, self.result(raw), legacy=True)}

        def run(records, c=c, reached=True, real=('timeout',)):
            value = self.result(raw, False, records=records)
            value.at_boundary = reached
            fixed = {c.name: {**want[c.name], 'returncode': '境界' if reached else want[c.name]['returncode']}}
            with mock.patch.object(check, 'TOOLS', mock.Mock(real=dict.fromkeys(real))):
                return check.kept_problems(c, self.root, value, fixed)
        self.assertSame(run(timeouts()))
        self.assertSame(run({}, reached=False))
        self.assertSame(run({}, real=()))
        self.assertFound('確かめを流さずに', run({}))
        self.assertFound('確かめの形でない', run(timeouts([b'timeout', b'-k', b'5', b'20', b'codex', b'--help'])))
        self.assertFound('2 回', run(timeouts(check.TIMEOUT_CHECK, check.TIMEOUT_CHECK)))
        self.assertSame(run({}, dry, reached=False))
        self.assertFound('--dry-run で timeout', run(timeouts(), dry, reached=False))
        self.assertFound('道具を起動した', run({**timeouts(), 'runner': [{'argv': [b'codex'], 'env': []}]}))
        self.assertFound('道具を起動した', run({**timeouts(), 'date': [{'argv': [b'date'], 'env': []}]}))

    def test_the_plain_name_and_the_form_differ_only_in_the_name(self):
        c, raw = self.kept(), b'\\\xe3\\'
        want = {c.name: check.kept_outcome(c, self.root, self.result(raw), legacy=True)}
        self.assertSame(check.mirror_problems(case(), self.root, self.result(b'QZA'), c, want))
        self.assertTrue(check.mirror_problems(case(), self.root, self.result(b'QZA'), c, {}))
        for change in ({'returncode': 6}, {'stderr': b'ERROR\n'}, {'stdout': b''}, {'tree': dict(WORK)}):
            old = dataclasses.replace(self.result(b'QZA'), **change)
            self.assertTrue(check.mirror_problems(case(), self.root, old, c, want), change)

    def test_every_check_of_the_log_place_has_a_plain_mirror(self):
        mirrored = [kept.name for c in check.every_case() for kept in c.mirrors]
        self.assertEqual(sorted(mirrored), sorted(c.name for c in check.every_case() if check.CUT_CHECK in c.name))
        for word in ('途中がsymlink', '途中がファイル', '途中に書けない', '既存のエントリ[symlink]', '開く前に外のファイルのsymlink', '作る前にsymlink'):
            for key in ('5C E3 5C v/m]', '5C C6 5C v/m]'):
                self.assertTrue(any(key in name and word in name for name in mirrored), (key, word))

    def test_the_old_side_that_hits_a_limit_is_a_failure(self):
        c = case(bounded=True)
        self.assertSame(check.limit_problems(c, side(2)))
        for old in (side(-signal.SIGXCPU), side(128 + signal.SIGXCPU), side(-signal.SIGKILL), side(2, stderr=b'x: cannot allocate 9 bytes\n')):
            self.assertFound('上限に当たった', check.limit_problems(c, old))
        slow = side()
        slow.timed_out = True
        self.assertFound('上限に当たった', check.limit_problems(c, slow))
        self.assertTrue(all(c.bounded for c in check.every_case() if '/ランダム' in c.name))

    def test_a_cut_character_before_a_newline_is_in_the_cases(self):
        cases = {c.label: c for c in check.every_case() if c.label.startswith('切れた字と改行[')}
        self.assertEqual(len(cases), 6)
        self.assertFalse(any(c.kept for c in cases.values()))
        shown = check.expect_shown(b'foo', b'\xe3', b'--ro')
        good = 'foo '.encode() + b'\xe3 --ro ' + '<プロンプト>\n'.encode()
        log = {'l.md': ('file', 0o644, base.LOG_LEAD + '\n- 解決後のコマンド: `'.encode() + good[:-1] + b'`\n')}
        self.assertEqual(shown(side(stdout=good, tree=log), None, True), [])
        self.assertTrue(shown(side(stdout=good.replace(b' --ro', b''), tree=log), None, True))
        self.assertTrue(shown(side(stdout=good, tree={'l.md': ('file', 0o644, log['l.md'][2].replace(b' --ro', b''))}), None, True))


class CodesetTest(Base):
    def stopped(self, c, **kw):
        value = rust(**{**dict(returncode=check.CODESET_CODE, stderr=check.codeset_line(c.fixed)), **kw})
        value.masked = check.mask_side(c, self.root, value)
        return value

    def test_fixed_expectation(self):
        c = case(env=check.loc(LC_ALL='gbk'), fixed='GBK')
        self.assertSame(check.fixed_problems(c, self.root, self.stopped(c)))
        self.assertFound('終了値が 20 でない', check.fixed_problems(c, self.root, self.stopped(c, returncode=0)))
        self.assertFound('stderr', check.fixed_problems(c, self.root, self.stopped(c, stderr=check.codeset_line('SHIFT_JIS'))))
        self.assertFound('stderr', check.fixed_problems(c, self.root, self.stopped(c, stderr=check.codeset_line('GBK') * 2)))
        self.assertFound('stdout', check.fixed_problems(c, self.root, self.stopped(c, stdout=b'x')))
        self.assertFound('ファイルの残り', check.fixed_problems(c, self.root, self.stopped(
            c, tree={**WORK, 'work/.claude': ('directory', 0o755, None)}, initial=WORK)))
        for tool in ('dirname', 'basename', 'cat', 'runner'):
            launched = {tool: [{'argv': [tool.encode()], 'env': []}]}
            self.assertFound('先へ進んだ', check.fixed_problems(c, self.root, self.stopped(c, records=launched)))
        self.assertFound('先へ進んだ', check.fixed_problems(c, self.root, self.stopped(c, prompt=b'')))
        slow = self.stopped(c)
        slow.timed_out = True
        self.assertFound('時間切れ', check.fixed_problems(c, self.root, slow))

    def test_tools_before_the_stop_line(self):
        # --log-file があるときだけ、373・374 行の 1 回ずつがある。
        c = case(args=[*check.D, '--log-file', 'x/l.md'], env=check.loc(LC_ALL='gbk'), fixed='GBK')
        place = os.path.realpath(self.root / 'work').encode()
        early = {tool: [{'argv': [tool.encode(), b'x/l.md'], 'cwd': place, 'env': []}] for tool in ('dirname', 'basename')}
        self.assertSame(check.fixed_problems(c, self.root, self.stopped(c, records=early)))
        self.assertFound('先へ進んだ', check.fixed_problems(c, self.root, self.stopped(c)))
        self.assertFound('先へ進んだ', check.fixed_problems(c, self.root, self.stopped(c, records={**early, 'basename': early['basename'] * 2})))
        # 1 回ずつでも、argv か場所が旧版の 373・374 行と違えば不合格。
        for tool in early:
            for change in ({'argv': [tool.encode()]}, {'argv': [tool.encode(), b'x/m.md']}, {'argv': [tool.encode(), b'--', b'x/l.md']},
                           {'argv': [b'other', b'x/l.md']}, {'argv': [tool.encode(), b'x/l.md', b'x']}, {'cwd': b'/'}, {'cwd': b''}):
                wrong = {**early, tool: [{**early[tool][0], **change}]}
                with self.subTest(tool, change=change):
                    self.assertFound(f'止まる前の {tool} の argv か場所', check.fixed_problems(c, self.root, self.stopped(c, records=wrong)))
        rooted = case(args=[*check.D, '--log-file', '@R/l.md'], env=c.env, fixed='GBK')
        good = {tool: [{'argv': [tool.encode(), str(self.root).encode() + b'/l.md'], 'cwd': place, 'env': []}] for tool in early}
        self.assertSame(check.fixed_problems(rooted, self.root, self.stopped(rooted, records=good)))

    def test_broken_data_has_its_own_line(self):
        c = case(env={'LOCPATH': '@LOCBAD-空のCTYPE', 'LC_ALL': 'ja_JP'}, fixed='broken')
        line = base.bash_text.UNUSABLE_TEXT.encode()
        self.assertIn('地域設定のデータが壊れている'.encode(), line)
        self.assertSame(check.fixed_problems(c, self.root, self.stopped(c, stderr=line)))
        for wrong in (check.codeset_line(''), check.codeset_line('EUC-JP'), line * 2, line[:-1], b'', line + b'x\n'):
            self.assertFound('stderr', check.fixed_problems(c, self.root, self.stopped(c, stderr=wrong)))
        # 名前の読めた、動かさない文字コードでは、この文を受けない。
        gbk = case(env=check.loc(LC_ALL='gbk'), fixed='GBK')
        self.assertFound('stderr', check.fixed_problems(gbk, self.root, self.stopped(gbk, stderr=line)))

    def test_warning_is_accepted_only_for_refused_names(self):
        warning = b'bash: warning: setlocale: LC_ALL: cannot change locale (%s)\n'
        foo = case(env={'LOCPATH': '@LOCDIR', 'LC_ALL': 'zh_CN.foo'}, fixed='GBK')
        self.assertSame(check.fixed_problems(foo, self.root, self.stopped(foo, stderr=warning % b'zh_CN.foo' + check.codeset_line('GBK'))))
        gbk = case(env={'LOCPATH': '@LOCDIR', 'LC_ALL': 'zh_CN.GBK'}, fixed='GBK')
        self.assertFound('stderr', check.fixed_problems(gbk, self.root, self.stopped(gbk, stderr=warning % b'zh_CN.GBK' + check.codeset_line('GBK'))))

    def test_folder_and_broken_locales_are_in_the_cases(self):
        cases = {c.name: c for c in check.every_case()}
        fixed = {name: c.fixed for name, c in cases.items() if 'フォルダの形[' in name}
        for name, want in (('zh_CN.CP936', 'GBK'), ('zh_CN.GBK', 'GBK'), ('zh_CN.foo', 'GBK'), ('zh_CN.UTF-8', None), ('ja_JP.eucJP', None),
                           ('en_US.ISO-8859-1', None), ('en_US.latin1', None)):
            found = {value for key, value in fixed.items() if f'[DIR-{name}]' in key}
            self.assertEqual(found, {want}, name)
        for kind in check.BROKEN_DATA:
            self.assertEqual({value for key, value in fixed.items() if f'[BAD-{kind}-' in key}, {'broken'}, kind)


class SourceTest(unittest.TestCase):
    def test_stop_lines_match_the_old_script(self):
        check.check_sources(rust=False)
        for changed in (dict(check.POINT_LINES, wc=((852, 'wc -c'),)), dict(check.POINT_LINES, cat=((104, 'cat "$PROMPT_FILE"'),))):
            with mock.patch.object(check, 'POINT_LINES', changed), self.assertRaises(AssertionError):
                check.check_sources(rust=False)
        with mock.patch.object(check, 'OLD_SHA256', '0' * 64), self.assertRaises(AssertionError):
            check.check_sources(rust=False)

    def test_every_stop_point_has_a_line(self):
        used = {c.point.removesuffix('-before') if c.point not in check.POINT_LINES else c.point
                for c in check.every_case() if c.stop}
        self.assertEqual(used - set(check.POINT_LINES) - {'boundary'}, set())
        for point, (_, lines) in check.FUNCTION_POINTS.items():
            self.assertEqual(tuple(number for number, _ in check.POINT_LINES[point]), lines)

    def test_usage_and_schema_are_cut_from_the_old_script(self):
        self.assertTrue(check.USAGE.startswith(b'#'))
        self.assertNotIn(b'end usage', check.USAGE)
        self.assertNotIn(b'SCHEMA_EOF', check.SCHEMA)
        self.assertFalse(check.SCHEMA.endswith(b'\n'))
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(check, 'SOURCES', Path(folder)):
            (Path(folder) / 'usage.txt').write_bytes(check.USAGE)
            (Path(folder) / 'schema.txt').write_bytes(check.SCHEMA)
            check.check_sources()
            (Path(folder) / 'schema.txt').write_bytes(check.SCHEMA[:-1])
            with self.assertRaises(AssertionError):
                check.check_sources()

    def test_base_comparator_is_a_private_copy(self):
        # 値を差し替えるのは、この比較器だけの写し。check_implement_agent.py の値は変わらない。
        other = load('check_implement_agent')
        self.assertIsNot(other, base)
        self.assertEqual(other.OLD.name, 'implement-agent.sh')
        self.assertEqual(base.OLD.name, 'review-agent.sh')


class ObserverTest(Base):
    """観測用の包みを組んで、偽の道具の前に置いて起動する。"""

    def place(self, *names, stop='none', nth=1, order='', flags=(), more=()):
        for folder in ('bin', 'log', 'points', 'stop', 'real'):
            (self.root / folder).mkdir()
        observer = self.root / 'observer'
        subprocess.run(['cc', '-O2', '-Werror=unused-function', '-Werror=unused-variable', *flags, '-o', str(observer), str(check.FIXTURES / 'observer.c')], check=True,
                       capture_output=True)
        lines = [f'log={self.root}/log', f'stop={stop}', f'nth={nth}', f'stopdir={self.root}/stop', f'prompt={self.root}/prompt', *more]
        for name in names:
            shutil.copy(observer, self.root / 'bin' / name)
            real = self.root / 'real' / name
            real.write_text('#!/bin/sh\necho "$0"\n[ $# -gt 0 ] || /bin/cat\n[ "$1" != -c ] || /bin/cat\n')
            real.chmod(0o755)
            lines.append(f'real.{name}={real}')
        shutil.copy(observer, self.root / 'bin/codex')
        (self.root / 'conf').write_text('\n'.join(lines + ([f'order.basename={order}'] if order else [])) + '\n')
        os.mkfifo(self.root / 'stop/fifo')

    def start(self, name, *args, data=b''):
        process = subprocess.Popen([str(self.root / 'bin' / name), *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        process.stdin.write(data)
        process.stdin.close()
        process.stdin = None
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    def marks(self):
        return sorted(path.name for path in (self.root / 'stop').iterdir() if path.name != 'fifo')

    def points(self):
        return sorted(path.name for path in (self.root / 'points').iterdir())

    def wait_mark(self, name):
        deadline = time.monotonic() + 20
        while name not in self.marks():
            self.assertLess(time.monotonic(), deadline, f'{name} が書かれない')
            time.sleep(0.01)

    def release(self):
        fifo = os.open(self.root / 'stop/fifo', os.O_RDWR)
        self.addCleanup(os.close, fifo)
        os.write(fifo, b'x')

    def test_cat_without_arguments_is_not_a_point(self):
        self.place('cat', stop='cat')
        out, _ = self.start('cat', data=b'schema').communicate(timeout=20)
        self.assertIn(b'schema', out)
        self.assertEqual((self.marks(), self.points()), ([], ['schema-cat.1']))
        process = self.start('cat', '/x/p.md')
        self.wait_mark('stop-cat')
        self.assertIsNone(process.poll())
        self.release()
        process.communicate(timeout=20)
        self.assertEqual(self.points(), ['cat.1', 'schema-cat.1'])

    def test_cut_and_basename_share_one_count(self):
        self.place('cut', 'basename', stop='bin-basename', nth=3, order='basename,bin-basename')
        for name, args in (('basename', ['a']), ('basename', ['b']), ('cut', ['-c1-60'])):
            self.start(name, *args, data=b'').communicate(timeout=20)
        self.assertEqual(self.marks(), [])
        self.assertEqual(self.points(), ['basename.1', 'bin-basename.1', 'bin-basename.2'])
        process = self.start('basename', 'c')
        self.wait_mark('stop-bin-basename')
        self.release()
        process.communicate(timeout=20)

    def test_wc_input_is_copied(self):
        self.place('wc')
        text = bytes(range(256)) * 600
        out, _ = self.start('wc', '-c', data=text).communicate(timeout=20)
        self.assertEqual((self.root / 'prompt').read_bytes(), text)
        self.assertTrue(out.endswith(text))

    def shown(self, more=(), flags=('-DOBSERVER_MAC',)):
        """Mac 用に組んだ包みの下の、cut が受けた LC_ALL と、mktemp が受けた引数。"""
        self.place('cut', 'mktemp', flags=flags, more=more)
        for name, text in (('cut', 'echo "$LC_ALL"'), ('mktemp', 'echo "$*"')):
            (self.root / 'real' / name).write_text(f'#!/bin/sh\n{text}\n')
        env = {'PATH': '/usr/bin:/bin', 'LC_ALL': 'xx_YY', 'TMPDIR': '/t'}
        calls = (('cut', '-c1-60'), ('mktemp', '-d'), ('mktemp', '/a.XXXXXX'), ('mktemp', '-d', '/a.XXXXXX'))
        return [subprocess.run([str(self.root / 'bin' / name), *args], env=env, capture_output=True, stdin=subprocess.DEVNULL, timeout=20).stdout.decode().strip()
                for name, *args in calls]

    def test_the_mac_wrapper_fixes_cut_and_mktemp(self):
        self.assertEqual(self.shown(), ['C', '-d /t/tmp.XXXXXXXXXX', '/a.XXXXXX', '-d /a.XXXXXX'])

    def test_the_mac_wrapper_leaves_the_real_cut(self):
        self.assertEqual(self.shown(('cut=real',))[0], 'xx_YY')

    @unittest.skipIf(sys.platform == 'darwin', 'Linux の包みの確かめ')
    def test_the_linux_wrapper_changes_nothing(self):
        self.assertEqual(self.shown(flags=()), ['xx_YY', '-d', '/a.XXXXXX', '-d /a.XXXXXX'])

    def test_runner_stops_at_the_boundary(self):
        self.place('cat')
        process = self.start('codex', '--help')
        self.wait_mark('stop-boundary')
        self.assertIsNone(process.poll())


class MarkTest(unittest.TestCase):
    """mac_measured の印。"""

    def test_no_case_forgets_the_mark(self):
        self.assertEqual(check.missing_marks(check.every_case()), [])

    def test_forgotten_mark_is_found(self):
        marked = [c for c in check.every_case() if c.measured]
        self.assertGreater(len(marked), 100)
        for group in {c.group for c in marked}:
            one = next(c for c in marked if c.group == group)
            self.assertEqual(check.missing_marks([dataclasses.replace(one, measured=False)]), [one.name], group)

        def forgetful():
            return [dataclasses.replace(c, measured=False) for c in check.group_quote()]
        check.every_case.cache_clear()
        self.addCleanup(check.every_case.cache_clear)
        with mock.patch.object(check, 'GROUPS', (forgetful,)), self.assertRaisesRegex(AssertionError, 'mac_measured'):
            check.every_case()

    def test_non_ascii_words_in_other_groups_need_the_mark(self):
        utf8 = check.loc(LC_ALL='cutf8')
        self.assertTrue(check.needs_mark(case(args=[*check.D, '--target', 'あ'], env=utf8)))
        self.assertTrue(check.needs_mark(case(env={**utf8, 'X': b'\xe9'})))
        self.assertFalse(check.needs_mark(case(args=[*check.D, '--target', 'あ'], env={'LC_ALL': 'C'})))
        self.assertFalse(check.needs_mark(case(env=utf8)))

    def test_only_three_exceptions(self):
        # 印を付けない物: 動かさない文字コード(終了値 20)と、固定した期待で確かめる件(逆斜線と切れた字)と、ISO-8859 系の中止の信号だけ。
        for c in check.every_case():
            if c.group in check.MEASURED_GROUPS and not c.measured:
                signal_case = c.group == 'ISO-8859 系の失敗' and c.stop is not None and c.stop[1] is not None
                self.assertTrue(c.fixed or c.kept or signal_case, c.name)
        self.assertTrue(any(c.group == 'ISO-8859 系の失敗' and not c.measured for c in check.every_case()))
        self.assertTrue(any(c.group == '文字コードの決め方' and c.fixed == 'GBK' for c in check.every_case()))


class MacFixedTest(Base):
    def entry(self, c, old):
        old.masked = check.mask_side(c, self.root, old)
        return check.mac_fixed_entry(c, self.root, old)

    def tree(self, where):
        return {**WORK, 'work/l.md': ('file', 0o644, b'log ' + str(where).encode() + b'\n')}

    def test_one_place_in_the_tree_is_found(self):
        c = case()
        entry = self.entry(c, side(0, stdout=b'x', tree=self.tree(self.root), initial=WORK, prompt=str(self.root).encode() + b'/p'))
        self.assertIsInstance(entry, dict)
        self.assertNotIn(str(self.root), json.dumps(entry))
        mac = Path('/private/var/folders/mac-root-longer')

        def compared(files, prompt=str(mac).encode() + b'/p', stdout=b'x', code=0, records=None):
            value = rust(code, stdout=stdout, tree=files, initial=WORK, prompt=prompt, records=records)
            value.masked = check.mask_side(c, mac, value)
            return check.compare_fixed(c, mac, entry, value)

        good = self.tree(mac)
        self.assertSame(compared(good))
        self.assertTrue(compared({**good, 'work/l.md': ('file', 0o644, b'log\n')}))
        self.assertTrue(compared({**good, 'work/l.md': ('file', 0o600, good['work/l.md'][2])}))
        self.assertTrue(compared({**good, 'work/more': ('file', 0o644, b'')}))
        self.assertTrue(compared(dict(WORK)))
        self.assertFound('組み立てた本文', [str(compared(good, prompt=b'other'))])
        self.assertTrue(compared(good, prompt=None))
        self.assertTrue(compared(good, stdout=b'y'))
        self.assertTrue(compared(good, code=2))
        self.assertTrue(compared(good, records={'cat': [{'argv': [b'cat'], 'env': [], 'ppid': b'100'}]}))

    def test_measured_prompt_is_compared_byte_by_byte(self):
        c = case(measured=True)
        text = b'\xe3\x81 body'
        entry = self.entry(c, side(0, prompt=text))
        entry['prompt'] = base64.b64encode(zlib.compress(text)).decode()
        for got, same in ((text, True), (text + b' ', False), (None, False)):
            value = rust(0, prompt=got)
            value.masked = check.mask_side(c, self.root, value)
            self.assertEqual(check.compare_fixed(c, self.root, entry, value) == [], same)

    @contextlib.contextmanager
    def names_of(self, mac):
        """Linux か Mac の字面で流す。Mac の EUC-JP で道具を起動するのは、旧版が 437 行より前に止まる件(euc_early)だけなので、このケースを足す。"""
        admitted = {**check.MAC_ADMITTED, 'euc_early': [*check.MAC_ADMITTED['euc_early'], case().name]}
        with mock.patch.object(check, 'MAC_NAMES', mac), mock.patch.object(check, 'MAC_ADMITTED', admitted), self.subTest(mac=mac):
            yield

    def test_launches_on_the_mac_are_compared(self):
        for mac in (False, True):
            with self.names_of(mac):
                self.launches_are_compared()

    def launches_are_compared(self):
        # 道具を起動する地域設定では、回数と argv を、測った期待の記録と比べる。
        c = case(measured=True, env=check.loc(LC_ALL='eucjp'), args=[*check.D, '--log-file', '@R/l.md'])
        self.assertTrue(check.tools_launched(c))
        log = str(self.root).encode() + b'/l.md'

        def items(*argvs, **kw):
            return [{'argv': list(argv), 'env': [], 'ppid': b'100', **kw} for argv in argvs]
        good = {'dirname': items([b'dirname', log]), 'basename': items([b'basename', log], [b'basename', b'codex'])}
        old = side(0, records=good)
        entry = self.entry(c, old)
        entry['launched'] = {tool: check.launched_argv(self.root, old.records.get(tool, [])) for tool in ('dirname', 'basename', 'cat')}
        self.assertEqual(entry['launched']['cat'], [])    # 104 行の cat は数えない
        self.assertNotIn(str(self.root), json.dumps(entry))

        def compared(records, entry=entry, **kw):
            value = rust(0, records=records, **kw)
            value.masked = check.mask_side(c, self.root, value)
            return check.compare_fixed(c, self.root, entry, value)
        self.assertSame(compared(good))
        for tool, wrong in (('dirname', []), ('basename', []), ('basename', good['basename'][:1]), ('dirname', good['dirname'] * 2)):
            self.assertFound(f'{tool} の起動の回数', compared({**good, tool: wrong}))
        for wrong in ([b'dirname', b'--', log], [b'dirname', b'/x'], [b'dirname'], [b'x', log]):
            self.assertFound('dirname の argv', compared({**good, 'dirname': items(wrong)}))
        self.assertFound('basename の argv', compared({**good, 'basename': good['basename'][::-1]}))
        self.assertFound('Rust が cat を起動した', compared({**good, 'cat': items([b'cat', b'x'])}))
        # 記録の無い期待では合格にしない。
        self.assertFound('起動の記録が無い', compared(good, {k: v for k, v in entry.items() if k != 'launched'}))
        # cat の文が出る件では、cat の 1 回も数える。
        noisy = {**entry, 'stderr': 'cat: x: y\n', 'launched': {**entry['launched'], 'cat': [['cat', 'x']]}}
        self.assertSame(compared({**good, 'cat': items([b'cat', b'x'])}, noisy, stderr=b'cat: x: y\n'))
        self.assertFound('cat の起動の回数', compared(good, noisy, stderr=b'cat: x: y\n'))

    def test_launches_are_recorded_when_measured(self):
        for mac in (False, True):
            with self.names_of(mac):
                self.launches_are_recorded()

    def launches_are_recorded(self):
        c = case(measured=True, env=check.loc(LC_ALL='eucjp'))
        value = side(0, records={'basename': [{'point': b'bin-basename', 'argv': [b'basename', b'codex'], 'env': []}]})
        value.masked = check.mask_side(c, self.root, value)
        with mock.patch.object(check, 'run_side', lambda *a, **k: copy.deepcopy(value)):
            self.assertEqual(check.measured_entry(c, self.root)['launched'], {'dirname': [], 'basename': [['basename', 'codex']], 'cat': []})
            self.assertNotIn('launched', check.measured_entry(case(measured=True, env=check.loc(LC_ALL='cutf8')), self.root))

    def test_results_that_depend_on_the_machine_are_not_fixed(self):
        slash = side(20, records={'dirname': [{'argv': [b'dirname', b'//a'], 'env': []}]})
        self.assertIn('dirname', self.entry(case(), slash))
        self.assertIn('errno', self.entry(case(), side(1, stderr=b'x: No such file or directory\n')))

    def test_an_empty_measured_file_never_passes(self):
        # 測るまでは空の形。空のままの Mac の比較は不合格。
        marked = [c for c in check.every_case() if c.measured][:3]
        self.assertFound('測った期待が無い', check.check_measured_names(marked, {}))
        entries = {c.name: {} for c in marked}
        self.assertSame(check.check_measured_names(marked, entries))
        self.assertFound('違う', check.check_measured_names(marked, {**entries, 'x/y': {}}))
        self.assertFound('違う', check.check_measured_names(marked, dict(list(entries.items())[1:])))
        data = json.loads(check.MAC_MEASURED.read_text(encoding='utf-8'))
        self.assertEqual(set(data), {'about', 'bash', 'translations', 'cases'})
        self.assertEqual(set(data['bash']), set(data['cases']))
        for name, record in data['bash'].items():
            self.assertIsNone(check.bash_text.bash_record_problem(record), name)
        names = {c.name for c in check.all_cases('mac') if c.measured}
        self.assertEqual(set(data['cases']), {'arm64', 'x86_64'})
        self.assertEqual({name: type(found) for name, found in data['translations'].items()}, dict.fromkeys(data['cases'], bool))
        for name, cases in data['cases'].items():
            self.assertEqual(set(cases), names, name)

    def test_stale_mac_fixed_is_found(self):
        fixed = json.loads(check.MAC_FIXED.read_text(encoding='utf-8'))
        names = {*fixed['cases'], *fixed['unperformed']}
        with mock.patch.dict(check.MAC_OLD, {**fixed['cases'], **fixed['unperformed']}, clear=True):
            self.assertSame(check.check_mac_fixed(names))
            one = next(iter(fixed['cases']))
            check.MAC_OLD[one] = dict(fixed['cases'][one], returncode=77)
            self.assertFound('今の旧版の結果と違う', check.check_mac_fixed(names))
            del check.MAC_OLD[one]
            self.assertFound('集められない', check.check_mac_fixed(names))


class ListTest(unittest.TestCase):
    """ケースの一覧・Mac の範囲・段。"""

    def test_names_are_unique_and_lists_match(self):
        self.assertEqual(check.check_case_lists(), [])
        names = [c.name for c in check.every_case()]
        self.assertEqual(len(names), len(set(names)))

    def test_missing_case_is_found(self):
        cases = check.every_case()
        for group in {c.group for c in cases}:
            gone = next(c for c in cases if c.group == group)
            with mock.patch.object(check, 'every_case', lambda: [c for c in cases if c is not gone]):
                self.assertTrue(check.check_case_lists(), group)

    def test_mac_scope_is_complete(self):
        # 範囲 mac のケースは、固定期待・測った期待・動かさない文字コードのどれか 1 つで比べる。流さないケースは一覧と理由にある。
        listed = json.loads(check.MAC_UNPERFORMED.read_text(encoding='utf-8'))['cases']
        mac = {c.name: c for c in check.all_cases('mac')}
        self.assertFalse(set(mac) & set(listed))
        self.assertEqual(len(mac) + len(listed), len(check.every_case()))
        self.assertTrue(all(len(reason) > 5 for reason in listed.values()))
        data = json.loads(check.MAC_FIXED.read_text(encoding='utf-8'))
        self.assertFalse(set(data['cases']) & set(data['unperformed']))
        self.assertEqual(set(data['cases']) | set(data['unperformed']), {n for n, c in mac.items() if not c.measured and not c.alone})
        self.assertEqual(check.check_mac_groups(mac.values()), [])
        for group in check.MAC_GROUPS:
            rest = [c for c in mac.values() if c.group != group]
            self.assertTrue(check.check_mac_groups(rest), group)

    def test_static_reasons_agree_with_the_list(self):
        listed = check.load_mac_list()
        for c in check.every_case():
            reason = check.static_mac_reason(c)
            if reason:
                self.assertEqual(listed.get(c.name), reason)

    def test_required_mac_inputs_run_on_the_mac(self):
        names = [c.name for c in check.all_cases('mac') if c.group == '文字コードの決め方']
        for value in ('LC_ALL=UTF-8', 'LANG=UTF-8', 'LC_CTYPE=UTF-8', 'LANG=@{eucjp}'):
            self.assertTrue(any(value in name for name in names), value)
        reads = [c for c in check.all_cases('mac') if c.group == '値の読み方']
        for first in range(0xF8, 0xFE):
            self.assertTrue(any(re.search(bytes([first]) + b'\n', b''.join(check.b(a) for a in c.args)) for c in reads), hex(first))

    def test_control_bytes_are_in_the_read_values(self):
        for c in (b'\x01', b'\x7f'):
            self.assertTrue(any(c in check.b(value) for _, value in check.READ_VALUES))
        self.assertTrue(any(b'\x7f' in b''.join(check.b(a) for a in c.args) for c in check.all_cases('mac') if c.group == '値の読み方'))

    def test_the_two_seds_of_usage_are_put_in_pipe_order(self):
        def item(argv, fd0, fd1):
            return {'argv': [a.encode() for a in argv], 'fd0': fd0.encode(), 'fd1': fd1.encode(), 'fd2': b'file'}
        first, last = item(['sed', '-n', 'x'], 'file', 'fifo'), item(['sed', '$d'], 'fifo', 'file')
        other = [item(['mkdir', '--', 'b'], 'fifo', 'file'), item(['mkdir', '--', 'a'], 'file', 'file')]
        seen = []
        for seds in ([first, last], [last, first]):
            side = SimpleNamespace(records={'sed': seds, 'mkdir': other}, at_boundary=False, returncode=2, prompt=None,
                                   masked=SimpleNamespace(tree={}, problems=[], stdout=b'', stderr=b''))
            with mock.patch.object(check, 'tree_changes', lambda *a: {}):
                seen.append(check.observation(side, Path('/nowhere'))['records'])
        self.assertEqual(seen[0], seen[1])
        self.assertEqual([r['argv'][1] for r in seen[0]['sed']], ['-n', '$d'])
        self.assertEqual([r['argv'][2] for r in seen[0]['mkdir']], ['b', 'a'])   # ほかの道具の順は変えない

    def test_closed_descriptors_without_a_rust_side_fail(self):
        # 起動時に閉じた fd の固定期待は、旧版と Rust のそれぞれに要る。null のままなら不合格。
        labels = {c.label: c for c in check.closed_cases()}
        observed = {'returncode': 0}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'closed.json'

            def run(rust_side):
                path.write_text(json.dumps({'cases': {label: {'old': observed, 'rust': rust_side} for label in labels}}))
                with mock.patch.object(check, 'CLOSED_FDS', path), mock.patch.object(check, 'run_side', lambda *a, **k: None), \
                        mock.patch.object(check, 'observation', lambda *a: dict(observed)):
                    return check.run_closed_stage(Path(folder), 2)
            self.assertEqual(run(observed), (len(labels), []))
            self.assertEqual(len(run(None)[1]), len(labels))
            self.assertEqual(len(run({'returncode': 1})[1]), len(labels))
        fixed = json.loads(check.CLOSED_FDS.read_text(encoding='utf-8'))['cases']
        self.assertEqual(set(fixed), set(labels))
        self.assertTrue(all(sides['old'] for sides in fixed.values()))
        # 置き場所で変わる字面(リポジトリの場所)を持たない。
        text = check.CLOSED_FDS.read_text(encoding='utf-8')
        self.assertNotIn('/do-task/scripts', text)
        self.assertNotIn(str(check.ROOT), text)
        self.assertIn('@OLD', text)

    def test_final_line(self):
        self.assertEqual(check.final_line(10, 0, 0), (0, '合格: 10 件(未実施 0 件)'))
        self.assertEqual(check.final_line(10, 1, 0)[0], 1)
        self.assertEqual(check.final_line(0, 0, 0)[0], 1)
        self.assertEqual(check.final_line(10, 0, 1)[0], 1)
        self.assertEqual(check.final_line(10, 0, 1, 'mac')[0], 0)

    def test_fixture_must_be_an_absolute_executable(self):
        for value in (None, '', 'relative', '/none/such', '/etc/passwd'):
            with self.subTest(value), self.assertRaises(ValueError):
                check.fixture_path(value)


class MacAdmittedTest(Base):
    """Mac だけで認めた差(名前と件数を固定した件)。Mac の字面の処理を、MAC_NAMES を真にして確かめる。"""

    @classmethod
    def setUpClass(cls):
        cls.cases = {c.name: c for c in check.every_case()}

    def setUp(self):
        super().setUp()
        for patch in (mock.patch.object(check, 'MAC_NAMES', True), mock.patch.dict(check.TRANSLATIONS, {'found': True}, clear=True)):
            patch.start()
            self.addCleanup(patch.stop)

    def masked(self, c, value):
        value.masked = check.mask_side(c, self.root, value)
        return value

    def entry(self, c, old, **more):
        return {**check.outcome(c, self.root, self.masked(c, old)), **more}

    def names(self, *path):
        found = check.MAC_ADMITTED
        for key in path:
            found = found[key]
        return list(found)

    def unbound(self, line):
        name = {'273': b'oe_code', '713': b'pd_real'}[line]
        return OLD_PATH + b': line %s: ' % line.encode() + name + b'\xe3: unbound variable\n'

    def test_linux_is_not_changed(self):
        name = self.names('unbound', '273')[0]
        with mock.patch.object(check, 'MAC_NAMES', False):
            for c in self.cases.values():
                self.assertIsNone(check.mac_unbound_line(c))
                self.assertIsNone(check.mac_euc_kind(c))
            with self.assertRaises(check.Mismatch):
                check.iso_failure(self.cases[name], side(1, stderr=self.unbound('273')))
            euc = case(env=check.loc(LC_ALL='eucjp'))
            self.assertFalse(check.mac_syntax_error(euc, side(2, stderr=check.SYNTAX_ERROR)))

    def test_codesets_follow_the_mac_rule(self):
        # 使う地域設定 → (bash の文字コード, 道具の文字コード)。
        for env, want in ((check.loc(LC_ALL='eucjp'), ('EUC-JP', 'EUC-JP')), (check.loc(LANG='cutf8'), ('UTF-8', 'UTF-8')), ({}, ('UTF-8', 'ASCII')),
                          ({'LC_ALL': 'C'}, ('ASCII', 'ASCII')), ({'LC_ALL': 'C.utf8'}, ('UTF-8', 'ASCII')),
                          ({'LC_CTYPE': 'xx_YY', **check.loc(LANG='eucjp')}, ('EUC-JP', 'ASCII')),
                          ({'LC_CTYPE': 'UTF-8', **check.loc(LANG='eucjp')}, ('UTF-8', 'UTF-8'))):
            c = case(env=env)
            self.assertEqual((check.mac_codeset(c), check.mac_tool_codeset(c)), want, env)
            self.assertEqual(check.used_codeset(c), want[0])
            self.assertEqual(check.tools_launched(c), want[1] == 'EUC-JP')

    def test_the_admitted_lists_are_fixed(self):
        cases = check.all_cases('mac')
        self.assertSame(check.check_mac_admitted(cases))
        for change, text in ((lambda d: d['unbound']['273'].pop(), '件数が固定と違う'), (lambda d: d['translated'].append('無い/件'), '件が無い'),
                             (lambda d: d['euc_runs'].popitem(), '件数が固定と違う'), (lambda d: d['euc_early'].append(d['euc_usage'][0]), '件数が固定と違う'),
                             (lambda d: d['euc_early'].__setitem__(0, d['translated'][0]), 'EUC-JP でない件'),
                             (lambda d: d['descriptor'].__setitem__(0, d['translated'][0]), 'LC_ALL=C.utf8 の件の一覧'),
                             (lambda d: d['unsupported'].__setitem__(0, d['translated'][0]), 'Mac でだけ動かさない'),
                             (lambda d: d['unbound']['713'].__setitem__(0, d['euc_usage'][0]), 'Mac の UTF-8 でない')):
            data = copy.deepcopy(check.MAC_ADMITTED)
            change(data)
            with mock.patch.object(check, 'MAC_ADMITTED', data):
                self.assertFound(text, check.check_mac_admitted(cases))
        c = next(c for c in cases if c.fixed)
        self.assertFound('動かさない文字コードの期待', check.check_mac_admitted([*cases, dataclasses.replace(c, label='x', env={'LC_ALL': 'C'})]))

    # ---- unbound variable の 26 件 ----

    def test_unbound_is_accepted_only_in_the_listed_cases(self):
        for line, other in (('273', '713'), ('713', '273')):
            c = self.cases[self.names('unbound', line)[0]]
            self.assertTrue(check.iso_failure(c, side(1, stderr=self.unbound(line))))
            for wrong in (side(1, stderr=self.unbound(other)), side(2, stderr=self.unbound(line)), side(0), side(20, stderr=b'ERROR [prompt] x\n')):
                with self.assertRaises(check.Mismatch):
                    check.iso_failure(c, wrong)
            # 一覧の外の UTF-8 の件。
            with self.assertRaises(check.Mismatch):
                check.iso_failure(dataclasses.replace(c, label='一覧に無い件'), side(1, stderr=self.unbound(line)))
        self.assertTrue(check.iso_failure(case(env=check.loc(LC_ALL='iso1')), side(1, stderr=self.unbound('273'))))

    def test_rust_must_stop_where_the_old_side_is_unbound(self):
        for line, code in (('273', 20), ('713', 2)):
            c = self.cases[self.names('unbound', line)[0]]
            marks = [f'stop-{c.point}'] if c.stop else []
            plain = self.entry(c, side(code, marks=marks, stderr=b'ERROR [x] y\n'))
            own = self.entry(c, side(1, marks=marks, stderr=self.unbound(line)), failed_line=int(line), **({'plain': {**plain, 'stderr_codeset': 'C'}} if line == '713' else {}))

            def compared(value, own=own, expected={c.name: plain}, c=c, marks=marks):  # noqa: B006
                value.marks = list(marks)
                return check.unbound_problems(c, self.root, own, self.masked(c, value), expected)
            self.assertSame(compared(rust(code, stderr=b'ERROR [x] y\n')))
            for wrong in (0, 99, 1, 5):
                self.assertFound('止まらない', compared(rust(wrong, stderr=b'ERROR [x] y\n')))
            self.assertFound('止まらない', compared(boundary(False)))
            self.assertFound('stderr', compared(rust(code, stderr=b'ERROR [x] z\n')))
            self.assertTrue(compared(rust(code, stderr=b'ERROR [x] y\n', tree={**WORK, 'more': ('file', 0o644, b'')}, initial=WORK)))
            self.assertFound('決まった', compared(rust(code, stderr=b'ERROR [x] y\n'), {**own, 'failed_line': 284}))
            missing = {name: value for name, value in own.items() if name != 'plain'}
            self.assertFound('比べる相手', compared(rust(code, stderr=b'ERROR [x] y\n'), missing, {}))
            # 比べる入口(compare_fixed)が、この扱いへ入ること。
            with mock.patch.object(check, 'load_unbound', lambda: {c.name: plain}):
                self.assertFound('止まらない', check.compare_fixed(c, self.root, own, self.masked(c, rust(0, stderr=b'ERROR [x] y\n'))))

    def test_the_fixed_result_of_line_273_is_checked(self):
        saved = check.load_unbound()
        self.assertEqual(set(saved), set(self.names('unbound', '273')))
        self.assertEqual({entry['returncode'] for entry in saved.values()}, {20})
        old = {name: entry for name, entry in saved.items() if name not in check.MAC_UNBOUND_SAME}
        self.assertSame(check.check_unbound_fixed(old))
        first = sorted(old)[0]
        self.assertFound('集められない', check.check_unbound_fixed({name: entry for name, entry in old.items() if name != first}))
        self.assertFound('違う', check.check_unbound_fixed({**old, first: {**old[first], 'stdout': 'x'}}))
        self.assertFound('違う', check.check_unbound_fixed({**old, first: '旧版の結果を取れない'}))
        changed = {**old, first: {**old[first], 'returncode': 0}}
        with mock.patch.object(check, 'load_unbound', lambda: check.unbound_entries(changed)):
            self.assertFound('違う', check.check_unbound_fixed(changed))

    # ---- EUC-JP ----

    def euc(self, kind):
        if kind == 'stops':
            return next(c for c in self.cases.values() if c.measured and check.mac_euc_kind(c) == 'stops' and b'--log-file' not in c.args)
        return self.cases[self.names(f'euc_{kind}')[0]]

    def stopped(self, c, code=20, name='eucJP', **kw):
        return self.masked(c, rust(code, stderr=check.codeset_line(name), **kw))

    def test_the_syntax_error_is_the_only_accepted_shape(self):
        c = self.euc('stops')
        texts = [OLD_PATH + line[len(check.FIXED_NAME):] for line in check.SYNTAX_LINES]
        self.assertEqual(len(texts), 3)
        for text in texts:
            self.assertTrue(check.mac_syntax_error(c, side(2, stderr=text)))
            self.assertSame(check.euc_old_problems(c, side(2, stderr=text)))
            self.assertEqual(check.old_text(c, self.masked(c, side(2, stderr=text))), check.SYNTAX_ERROR)
        self.assertFalse(check.mac_syntax_error(case(env=check.loc(LC_ALL='cutf8')), side(2, stderr=texts[0])))
        for wrong in (side(1, stderr=texts[0]), side(2, stdout=b'x', stderr=texts[0]), side(2, stderr=texts[0].replace(b'437', b'436')),
                      side(2, stderr=texts[0] + b'x\n'), side(0)):
            self.assertFalse(check.mac_syntax_error(c, wrong))
            self.assertFound('437 行の構文エラー', check.euc_old_problems(c, wrong))

    def test_rust_must_stop_in_euc_jp(self):
        syntax = side(2, stderr=OLD_PATH + check.SYNTAX_LINES[0][len(check.FIXED_NAME):])
        for kind, old in (('stops', syntax), ('runs', side(0, stdout=b'x\n'))):
            c = self.euc(kind)
            self.assertEqual(check.mac_euc_kind(c), kind)
            entry = self.entry(c, copy.deepcopy(old))

            def compared(value, entry=entry, c=c):
                return check.compare_fixed(c, self.root, entry, value)
            self.assertSame(compared(self.stopped(c)))
            self.assertFound('進んだ', compared(self.stopped(c, 0)))
            self.assertFound('進んだ', compared(self.masked(c, boundary(False))))
            for wrong in (self.stopped(c, 2), self.stopped(c, stdout=b'x'), self.stopped(c, tree={**WORK, 'more': ('file', 0o644, b'')}, initial=WORK)):
                self.assertTrue(compared(wrong))
            # 止まる文の名前は、データの名前(eucJP)。
            for name in ('EUC-JP', 'eucjp', 'GBK'):
                self.assertFound('stderr', compared(self.stopped(c, name=name)))
            self.assertTrue(compared(self.stopped(c), {**entry, 'returncode': 5}))
        c = self.euc('stops')
        entry = self.entry(c, copy.deepcopy(syntax))
        self.assertFound('木を変えたか', check.compare_fixed(c, self.root, {**entry, 'tree': {'work/x': ['file', 0o644, '']}}, self.stopped(c)))
        self.assertFound('止め所に届いた', check.compare_fixed(c, self.root, {**entry, 'marks': ['stop-x']}, self.stopped(c)))

    def test_the_seven_running_cases_are_measured_as_zero(self):
        self.assertEqual(set(check.MAC_ADMITTED['euc_runs'].values()), {0})
        broken = side(2, stderr=OLD_PATH + check.SYNTAX_LINES[0][len(check.FIXED_NAME):])
        for kind in ('runs', 'usage', 'early'):
            self.assertFound('構文エラーにならないはず', check.euc_old_problems(self.euc(kind), broken))
        self.assertFound('実測の 0 と違う', check.euc_old_problems(self.euc('runs'), side(5)))

    def test_the_two_usage_cases(self):
        c = self.euc('usage')
        old = side(20, stderr=check.EUC_USAGE_OLD)
        entry = self.entry(c, old)
        want = 'ERROR [usage] --runner に値が必要です\n'.encode() + check.USAGE

        def compared(entry=entry, code=2, stderr=want, **kw):
            return check.compare_fixed(c, self.root, entry, self.masked(c, rust(code, stderr=stderr, **kw)))
        self.assertSame(compared())
        for code in (0, 20, 99):
            self.assertFound('固定した期待', compared(code=code))
        self.assertFound('固定した期待', compared(stderr=want[:-1]))
        self.assertFound('固定した期待', compared(stdout=b'x'))
        self.assertFound('固定した期待', compared(records={'cat': [{'argv': [b'cat'], 'env': []}]}))
        self.assertFound('ファイルの残り', compared(tree={**WORK, 'more': ('file', 0o644, b'')}, initial=WORK))
        self.assertFound('sed の失敗', compared({**entry, 'returncode': 2}))
        self.assertFound('sed の失敗', compared({**entry, 'stderr': 'x\n'}))

    def test_early_cases_are_compared_with_the_old_side(self):
        c = self.euc('early')
        entry = self.entry(c, side(2, stderr=b'ERROR [log] x\n'), launched={'dirname': [], 'basename': [], 'cat': []})
        self.assertSame(check.compare_fixed(c, self.root, entry, self.masked(c, rust(2, stderr=b'ERROR [log] x\n'))))
        self.assertTrue(check.compare_fixed(c, self.root, entry, self.stopped(c)))

    def test_a_codeset_refused_only_on_the_mac(self):
        c = self.cases[self.names('unsupported')[0]]
        self.assertEqual((check.mac_codeset(c), c.fixed), ('GBK', None))
        entry = self.entry(c, side(2, stderr=b'x\n'))
        self.assertSame(check.compare_fixed(c, self.root, entry, self.stopped(c, name='GBK')))
        for wrong in (rust(0), rust(2, stderr=b'x\n')):
            self.assertTrue(check.compare_fixed(c, self.root, entry, self.masked(c, wrong)))

    # ---- 字面だけの差 ----

    def test_translated_lines_are_turned_back_only_in_the_listed_cases(self):
        c = self.cases[self.names('translated')[0]]
        self.assertNotIn(c.name, check.MAC_ADMITTED['descriptor'])
        name = OLD_PATH + b': '
        nul = name + b'line 817: warning: command substitution: ignored null byte in input\n'
        shown = {name + '行 817: 警告: コマンド代入: 入力のヌルバイトを無視しました\n'.encode(): nul,
                 name + 'ligne 817: avertissement :substitution de commande: octet nul ignoré en entrée\n'.encode(): nul,
                 name + '347 行: x\n'.encode(): name + b'line 347: x\n', name + b'ligne 780 : x\n': name + b'line 780: x\n',
                 'bash: 警告: setlocale: LC_ALL: cannot change locale (x)\n'.encode(): b'bash: warning: setlocale: LC_ALL: cannot change locale (x)\n',
                 name + '行 243: 警告: setlocale: LC_ALL: cannot change locale (x)\n'.encode():
                     name + b'line 243: warning: setlocale: LC_ALL: cannot change locale (x)\n'}
        for text, want in shown.items():
            self.assertEqual(check.mac_english(c, text), want.replace(name, check.FIXED_NAME + b': '))
            with self.assertRaises(check.Mismatch):     # 一覧の外の件の訳
                check.mac_english(case(), text)
            # 訳のデータが無い機械では、一覧の件でも訳は出ない。英語の行は、そのまま比べる。
            with mock.patch.dict(check.TRANSLATIONS, {'found': False}):
                with self.assertRaises(check.Mismatch):
                    check.mac_english(c, text)
                self.assertEqual(check.mac_english(c, want), want.replace(name, check.FIXED_NAME + b': '))
            with mock.patch.dict(check.TRANSLATIONS, clear=True), self.assertRaisesRegex(check.Mismatch, '分からない'):
                check.mac_english(c, text)
        for text in (b'', nul, name + '行 818: 警告: コマンド代入: 入力のヌルバイトを無視しました\n'.encode(), name + '347 行目: x\n'.encode()):
            with self.assertRaises(check.Mismatch):     # 一覧の件で訳が出ない・決まった形でない訳
                check.mac_english(c, text)
        self.assertEqual(check.mac_english(case(), nul), nul.replace(name, check.FIXED_NAME + b': '))

    def test_the_translations_are_probed_with_the_same_failure(self):
        shown = b'bash: line 1: [: x: integer expression expected\n'
        ja = 'bash: 1 行: [: x: integer expression expected\n'.encode()     # 実測の訳は、行番号の所だけ

        def probed(second, first=shown, code=2):
            texts = {'C': first, 'ja_JP.UTF-8': second}
            with mock.patch.object(check.subprocess, 'run', lambda argv, env, **kw: subprocess.CompletedProcess(argv, code, b'', texts[env['LC_ALL']])):
                return check.probe_translations()
        self.assertIs(probed(ja), True)
        self.assertIs(probed(shown), False)
        for wrong in ({'second': b''}, {'second': b'bash: warning: setlocale: LC_ALL: cannot change locale (ja_JP.UTF-8)\n' + shown},
                      {'second': shown, 'first': b''}, {'second': ja, 'code': 0}):
            with self.subTest(wrong), self.assertRaises(check.Mismatch):
                probed(**wrong)
        with mock.patch.object(check, 'MAC_NAMES', False):
            self.assertIs(check.probe_translations(), False)

    def test_the_translations_are_kept_with_the_measured_results(self):
        path = self.root / 'measured.json'
        for found in (True, False):
            path.write_text(json.dumps({'about': 'x', 'translations': {'他の機種': True}, 'cases': {}}), encoding='utf-8')
            with mock.patch.object(check, 'probe_translations', lambda found=found: found), \
                 mock.patch.object(check, 'measured_entry', lambda c, root: {'found': check.TRANSLATIONS['found']}):
                check.write_measured([case(measured=True)], self.root, 1, path)
            self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['translations'], {'他の機種': True, check.machine(): found})
            check.TRANSLATIONS.clear()
            self.assertEqual(check.load_measured(path), {'g/l': {'found': found}})
            self.assertEqual(check.TRANSLATIONS, {'found': found})
        # 有無の書かれていない測った期待では、一覧の件を合格にしない。
        path.write_text(json.dumps({'about': 'x', 'cases': {check.machine(): {}}}), encoding='utf-8')
        check.load_measured(path)
        self.assertEqual(check.TRANSLATIONS, {})

    def test_the_expectation_of_line_273_is_for_rust(self):
        # 期待(終了値 20)を持つ 273 行の件。旧版は 273 行で落ちるので、期待は Rust と、固定した旧版の結果に当てる。
        names = [name for name in self.names('unbound', '273') if self.cases[name].expect]
        self.assertEqual(names, ['値の読み方/完了条件13-行527', '値の読み方/行443'])
        for name in names:
            c = self.cases[name]
            old = self.masked(c, side(1, stderr=self.unbound('273')))
            self.assertSame(check.compare_old(c, self.root, old, copy.deepcopy(old)))
            for wrong in (side(20, stderr=b'x\n'), side(1, stderr=self.unbound('713'))):
                with self.assertRaises(check.Mismatch):
                    check.compare_old(c, self.root, self.masked(c, wrong), copy.deepcopy(self.masked(c, wrong)))
            entry = self.entry(c, old, failed_line=273)
            good = f'ERROR [internal] 予期しない失敗(終了コード 1・行 {name[-3:]})\n'.encode()
            saved = self.entry(c, side(20, stderr=good))

            def compared(value, c=c, entry=entry, saved=saved):
                with mock.patch.object(check, 'load_unbound', lambda: {c.name: saved}):
                    return check.compare_fixed(c, self.root, entry, self.masked(c, value))
            self.assertSame(compared(rust(20, stderr=good)))
            self.assertFound('Rust: 終了値が 20 でない', compared(rust(0, stderr=good)))
            self.assertFound('Rust: stderr に', compared(rust(20, stderr=b'x\n')))
            # 期待を持つほかの件では、旧版にも当てる。
            other = dataclasses.replace(c, label='一覧に無い件')
            self.assertFound('終了値が 20 でない', check.compare_old(other, self.root, self.masked(other, side(5)), self.masked(other, side(5))))

    def test_the_end_of_the_c_utf8_warning(self):
        c = self.cases[next(name for name in self.names('descriptor') if name not in check.MAC_ADMITTED['translated'])]
        line = b'bash: warning: setlocale: LC_ALL: cannot change locale (C.utf8): '
        old, new = line + b'Bad file descriptor\n', line + b'No such file or directory\n'
        self.assertEqual(check.mac_english(c, old), new)
        for item, text in ((case(), old), (c, new), (c, b'')):
            with self.assertRaises(check.Mismatch):
                check.mac_english(item, text)
        other = line.replace(b'C.utf8', b'xx_YY') + b'Bad file descriptor\n'
        self.assertEqual(check.mac_english(case(), other), other)

    # ---- 測る口 ----

    def test_measured_cases_are_written_even_when_one_fails(self):
        cases = [dataclasses.replace(case(measured=True), label=label) for label in ('a', 'b', 'c')]

        def entry(c, root):
            if c.label == 'b':
                raise check.Mismatch('測れない理由')
            return {'label': c.label}
        path = self.root / 'measured.json'
        path.write_text(json.dumps({'about': 'x', 'cases': {'他の機種': {'y': 1}}}), encoding='utf-8')
        with mock.patch.object(check, 'measured_entry', entry), mock.patch.object(check, 'probe_translations', lambda: False):
            count, problems = check.write_measured(cases, self.root, 1, path)
        self.assertEqual(count, 2)
        self.assertEqual(problems, ['g/b: 測れない理由'])
        written = json.loads(path.read_text(encoding='utf-8'))['cases']
        self.assertEqual(written, {'他の機種': {'y': 1}, check.machine(): {'g/a': {'label': 'a'}, 'g/c': {'label': 'c'}}})
        # 足りない期待は、比較の側が不合格にする。
        self.assertFound('違う', check.check_measured_names(cases, written[check.machine()]))

    def test_the_mac_comparison_starts_only_with_a_linked_bash(self):
        good = {'version': '5.2.21(1)-release', 'libintl': '/opt/homebrew/opt/gettext/lib/libintl.8.dylib'}
        path = self.root / 'measured.json'
        with mock.patch.object(check, 'measured_entry', lambda c, root: {}), mock.patch.object(check, 'probe_translations', lambda: False):
            path.write_text(json.dumps({'about': 'x', 'cases': {}}), encoding='utf-8')
            check.write_measured([case(measured=True)], self.root, 1, path, good)
        self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['bash'], {check.machine(): good})
        check.check_measured_bash(path)
        for wrong in ({}, {'bash': {}}, {'bash': {'他の機種': good}}, {'bash': {check.machine(): dict(good, libintl='/usr/lib/libiconv.2.dylib')}},
                      {'bash': {check.machine(): None}}):
            path.write_text(json.dumps(wrong), encoding='utf-8')
            with self.subTest(wrong), self.assertRaisesRegex(AssertionError, 'つながった bash'):
                check.check_measured_bash(path)
        # 入口: 記録が無ければ 1 件も流さず、つながっていない bash では測らない。
        started = mock.Mock(side_effect=RuntimeError('始めた'))
        with mock.patch.multiple(check, MAC_NAMES=True, LINUX=False, work_root=started, check_sources=lambda **k: None, check_mac_locales=started,
                                 fixture_path=lambda value: value):
            # 測った期待に記録の在る機種でも同じ形になるように、記録の無い機種の名前にする。
            with mock.patch.object(check, 'machine', lambda: '記録の無い機種'), self.assertRaisesRegex(AssertionError, 'つながった bash'):
                check.main(['--fixture', 'x', '--scope', 'mac'])
            # つながった bash を渡しても、比べる相手は期待なので、期待の記録を先に確かめる。
            with mock.patch.object(check, 'machine', lambda: '記録の無い機種'), \
                 mock.patch.object(check.bash_text, 'mac_bash_record', return_value=good), self.assertRaisesRegex(AssertionError, 'つながった bash'):
                check.main(['--fixture', 'x', '--scope', 'mac', '--bash', '/bin/sh'])
            with mock.patch.object(check.bash_text, 'mac_bash_record', side_effect=check.bash_text.Failure('つながっていない')), \
                 self.assertRaisesRegex(AssertionError, 'つながっていない'):
                check.main(['--bash', '/bin/sh', '--write-mac-measured', str(path)])
        started.assert_not_called()

    def test_the_measured_old_side_must_have_the_decided_ending(self):
        c = self.euc('stops')
        for old, good in ((side(2, stderr=OLD_PATH + check.SYNTAX_LINES[0][len(check.FIXED_NAME):]), True), (side(20, stderr=b'x\n'), False)):
            with mock.patch.object(check, 'run_side', lambda *a, old=old, **k: self.masked(c, copy.deepcopy(old))), \
                 mock.patch.object(check, 'compare_old', lambda *a: []):
                if good:
                    self.assertNotIn('launched', check.measured_entry(c, self.root))
                else:
                    with self.assertRaisesRegex(check.Mismatch, '437'):
                        check.measured_entry(c, self.root)

    def test_line_273_has_no_c_side(self):
        for line in ('273', '713'):
            c = self.cases[self.names('unbound', line)[0]]
            value = self.masked(c, side(1, stderr=self.unbound(line)))
            with mock.patch.object(check, 'run_side', lambda *a, **k: copy.deepcopy(value)), mock.patch.object(check, 'compare_old', lambda *a: []):
                found = check.measured_entry(c, self.root)
            self.assertEqual((found['failed_line'], 'plain' in found), (int(line), line == '713'))

    def test_rust_alone_never_goes_on_in_the_unbound_measure(self):
        for old, new, wrong in ((1, 0, True), (20, 0, True), (2, '境界', True), (0, 0, False), ('境界', '境界', False), (1, 20, False), (20, 5, False)):
            self.assertEqual(check.rust_alone_goes(old, new), wrong, (old, new))
        path = self.root / 'unbound.json'

        def measured(old, new, drop=0):
            def one(c, root, legacy, **kw):
                return self.masked(c, copy.deepcopy(old if legacy else new))
            every = [c for c in check.every_case() if check.mac_unbound_line(c)][drop:]
            out = io.StringIO()
            with mock.patch.object(check, 'run_side', one), mock.patch.object(check, 'every_case', lambda: every), \
                 mock.patch.object(check, 'bash_version', lambda: '5.3'), contextlib.redirect_stdout(out):
                return check.measure_unbound(self.root, 2, path), out.getvalue()
        found, out = measured(side(1), rust(20))
        self.assertSame(found)
        self.assertIn('終わり方の組: 旧版 1・Rust 20: 26 件', out)
        saved = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual((saved['bash'], len(saved['cases'])), ('5.3', 26))
        self.assertEqual(len([p for p in measured(side(1), rust(0))[0] if 'Rust だけが進んだ' in p]), 26)
        self.assertFound('26 でない', measured(side(1), rust(20), drop=1)[0])
        slow = side(1)
        slow.timed_out = True
        self.assertFound('時間切れ', measured(slow, rust(20))[0])

    def test_the_accepted_differences_of_the_real_cut(self):
        c = case()

        def kind(fixed, real):
            return check.real_cut_kind(c, self.masked(c, fixed), self.masked(c, real))[0]
        log = '- a\n- 解決後のコマンド: %s\n- b\n'.encode()

        def done(stdout=b'shown a\n', stderr=b'NOTE\n', text=log % b'a', code=0, **kw):
            return side(code, stdout=stdout, stderr=stderr, tree={**WORK, 'work/l.md': ('file', 0o644, text)}, initial=WORK, **kw)
        self.assertEqual(kind(done(), done()), '同じ')
        self.assertEqual(kind(done(), done(stdout=b'shown b\n')), '表示')
        failed = side(20, stderr=b'NOTE\n' + check.CUT_ERROR + b'ERROR [internal] x\n')
        self.assertEqual(kind(done(), failed), '旧版の異常終了')
        for name, other in (('終了値', done(code=2)), ('stderr', done(stderr=b'NOTE 2\n')), ('本文', done(prompt=b'x')), ('表示の行の数', done(stdout=b'a\nb\n')),
                            ('ログのほかの行', done(text=(log % b'a').replace(b'- b', b'- c'))), ('木', side(0, stdout=b'shown a\n', stderr=b'NOTE\n')),
                            ('ランナー', done(records={'runner': [{'argv': [b'codex', b'x'], 'env': []}]})),
                            ('失敗したのに進む', done(stderr=b'NOTE\n' + check.CUT_ERROR)), ('失敗の前が違う', side(20, stderr=b'OTHER\n' + check.CUT_ERROR))):
            self.assertEqual(kind(done(), other), '別の差', name)
        slow = done()
        slow.timed_out = True
        self.assertEqual(kind(done(), slow), '別の差')

    def test_the_real_cut_must_show_both_differences(self):
        # 差の種類が 0 件のとき(本物の cut が動いていないなど)と、別の差が在るときは、問題にする。
        targets = check.real_cut_targets(check.all_cases('mac'))
        self.assertTrue(targets)
        long, short = (case(args=[*check.D, '--command', value]) for value in ('x' * 61, 'x' * 60))
        self.assertEqual(check.real_cut_targets([long, short]), [long])
        self.assertEqual(len(check.real_cut_targets([case(args=[*check.D, '--command', b'a \xe3'])])), 1)
        cut = {'cut': [{'argv': [b'cut', b'-c1-60'], 'env': []}]}

        def measured(kinds):
            cases = [dataclasses.replace(long, label=str(number)) for number in range(len(kinds))]
            one = lambda c, root, legacy, **kw: self.masked(c, side(records=copy.deepcopy(cut)) if legacy else rust(stderr=b'\xe3'))  # noqa: E731
            with mock.patch.object(check, 'run_side', one), mock.patch.object(check, 'real_cut_kind', lambda c, *a: (kinds[int(c.label)], None)), \
                 mock.patch.object(check, 'bash_version', lambda: '5.2.21'), contextlib.redirect_stdout(io.StringIO()):
                return check.measure_real_cut(cases, self.root, 1, self.root / 'cut.json')
        self.assertSame(measured(['表示', '旧版の異常終了', '同じ']))
        self.assertEqual(len(json.loads((self.root / 'cut.json').read_text(encoding='utf-8'))['cases']), 3)
        self.assertFound('表示 の件が 0 件', measured(['旧版の異常終了']))
        self.assertFound('旧版の異常終了 の件が 0 件', measured(['表示']))
        self.assertFound('認める差のほか', measured(['表示', '旧版の異常終了', '別の差']))

    def test_the_same_stdbuf_is_used_on_every_machine(self):
        found = [c for c in check.every_case() if c.group == '判定 2' and any(b'stdbuf' in (v if isinstance(v, bytes) else str(v).encode()) for v in c.args)]
        self.assertEqual(len(found), 2)
        for c in found:
            self.assertIn('stdbuf', c.runners)


class MutationTest(unittest.TestCase):
    def test_groups_and_required_items(self):
        self.assertEqual(set(mutations.GROUPS), {c.group for c in check.every_case()})
        items = shared.load(mutations.SETS['args'])
        self.assertEqual({item['group'] for item in items}, set(mutations.GROUPS))
        self.assertEqual(len(mutations.REQUIRED), 27)

    def test_every_old_text_is_in_its_file_exactly_once(self):
        items = shared.load(mutations.SETS['args'])
        self.assertEqual(len(items), 42)
        for item in items:
            with self.subTest(item['name']):
                self.assertEqual((mutations.ROOT / item['file']).read_text(encoding='utf-8').count(item['old']), 1)

    def test_timeouts_alone_are_not_a_detection(self):
        slow, broken = ['時間切れ(旧版 False・Rust True)'], ['比較器の例外: x']
        limit = check.limit_problems(case(bounded=True), side(-signal.SIGXCPU))
        only = {'g/a': slow, 'g/b': broken, 'g/c': limit, 'g/d': ['時間切れ(Rust)'], 'g/e': []}
        self.assertEqual(check.differing(only), [])
        self.assertEqual(check.differing({**only, 'g/f': ['終了値: 旧版 0・Rust 1'], 'g/g': [*slow, 'stderr が違う']}), ['g/f', 'g/g'])

        def output(text):
            return mock.patch.object(shared.subprocess, 'run', lambda *a, **k: subprocess.CompletedProcess(a, 1, text.encode(), b''))
        line = 'R4X-4: 部分実行(合格に数えない): 9 件・不一致 3 件\n'
        with output('R4X-4: 不一致のうち、結果の違いが在るケース: 0 件\n' + line):
            outcome = shared.comparator(mutations.CHECKER, '/x', 'g')
        self.assertEqual((outcome.count, outcome.mismatches, outcome.real), (9, 3, 0))
        self.assertIn('検出に数えない', shared.survived('x', outcome))
        with output(line), self.assertRaises(AssertionError):
            shared.comparator(mutations.CHECKER, '/x', 'g')

    def test_unwritten_mutations_never_pass(self):
        items = shared.load(mutations.SETS['args'])
        out = io.StringIO()
        with mock.patch.object(shared, 'load', lambda _: [dict(items[0], old=None, new=None)]), contextlib.redirect_stdout(out):
            self.assertEqual(mutations.main([]), 1)
        self.assertIn('未完成', out.getvalue())

    def test_a_missing_or_broken_item_is_found(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'mutations'

            def fresh():
                shutil.rmtree(target, ignore_errors=True)
                shutil.copytree(mutations.MUTATIONS, target)
            fresh()
            self.assertEqual(len(shared.load(mutations.SETS['args'], target)), mutations.EXPECTED)
            first = sorted(target.glob('*.json'))[0]
            first.unlink()
            with self.assertRaises(SystemExit):
                shared.load(mutations.SETS['args'], target)
            for change in ({'required': None}, {'group': '無い群'}, {'name': 'other'}, {'old': 'x'}, {'old': 'x', 'new': 'x'}, {'more': 1}):
                fresh()
                first.write_text(json.dumps({**json.loads(first.read_text(encoding='utf-8')), 'old': None, 'new': None, **change}), encoding='utf-8')
                with self.subTest(change), self.assertRaises(SystemExit):
                    shared.load(mutations.SETS['args'], target)


@unittest.skipUnless(os.environ.get('R4X4_TEST_FIXTURE'), 'R4X4_TEST_FIXTURE が無い(本体ができてから、基準の容器で流す)')
class SimulationTest(unittest.TestCase):
    def test_mac_route(self):
        """Mac の経路の模擬。先に旧版を測って、測った期待を作る。"""
        env = dict(os.environ, R4X4_SIMULATE_MAC='1')
        with tempfile.TemporaryDirectory() as folder:
            measured = str(Path(folder) / 'measured.json')
            command = [sys.executable, '-B', str(HERE / 'check_review_agent.py')]
            done = subprocess.run([*command, '--write-mac-measured', measured, '--bash', shutil.which('bash')], stdin=subprocess.DEVNULL,
                                  capture_output=True, env=env, timeout=1800)
            self.assertEqual(done.returncode, 3, done.stdout.decode('utf-8', 'replace')[-3000:])
            fixture = ['--fixture', os.environ['R4X4_TEST_FIXTURE']]
            done = subprocess.run([*command, *fixture, '--mac-measured', measured], stdin=subprocess.DEVNULL, capture_output=True, env=env,
                                  timeout=1800)
            text = done.stdout.decode('utf-8', 'replace')
            self.assertEqual(done.returncode, 3, text[-3000:])
            self.assertRegex(text.splitlines()[-2], r'^合格: [1-9][0-9]* 件\(未実施 [0-9]+ 件\)$')
            # 測った期待が空のままなら、その 1 つの理由だけで不合格。
            empty = Path(folder) / 'empty.json'
            empty.write_text(json.dumps({'about': '', 'cases': {}}), encoding='utf-8')
            done = subprocess.run([*command, *fixture, '--mac-measured', str(empty)], stdin=subprocess.DEVNULL, capture_output=True, env=env,
                                  timeout=1800)
            text = done.stdout.decode('utf-8', 'replace')
            self.assertEqual(done.returncode, 1, text[-3000:])
            self.assertEqual(len(re.findall('^R4X-4: 不一致: ', text, re.M)), 1, text[-3000:])
            self.assertIn('測った期待が無い', text)


if __name__ == '__main__':
    unittest.main()
