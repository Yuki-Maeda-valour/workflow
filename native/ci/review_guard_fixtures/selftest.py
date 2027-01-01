"""R4V の比較器自身の検査。`check_review_guard.py` が、比較の前に必ず流す。

わざと変えた結果・件数 0・未起動・時間切れ・件数の違い・差し込みの空振り・期待と違う旧版の結果を、合格にしないことを確かめる。
"""
import collections
import contextlib
import copy
import dataclasses
import hashlib
import io
import json
import os
from pathlib import Path
import re
import tempfile
import time
import unittest
from unittest import mock

import check_workflow
import harness
import inject_actions
import r4v1_cases
import r4v3_cases
import receipts
import repos
from harness import Case, Mismatch, Result, Step, act, point

subject = None


def splits(thin, universal):
    """分ける数の表を、どの CPU でもこの数に替える。"""
    return mock.patch.object(subject, 'PART_SPLITS', {cpu: {'thin': thin, 'universal': universal} for cpu in ('x86_64', 'arm64')})


HEADER = b'Traceback (most recent call last):\n'
MIDDLE = b'  File "/x/review-guard.py", line 1, in main\n    y\n  File "/x/review-guard.py", line 2, in target\n    z\n'


def result(**changes):
    value = Result(2, b'', b'ERROR: a\n', {b'.': ('dir', 0o755, None), b'f': ('file', 0o644, b'x')}, [{'tool': b'git', 'arg': [b'git'], 'env': []}], [], None)
    return dataclasses.replace(value, **changes)


class CompareTest(unittest.TestCase):
    def refuse(self, step, old, new, before=None):
        with self.assertRaises(Mismatch):
            harness.compare(step, old, new, before or old.tree)

    def test_same_passes_and_each_change_is_refused(self):
        step = Step([])
        harness.compare(step, result(), result(), {})
        for changes in (dict(code=1), dict(out=b'x'), dict(err=b'ERROR: b\n'), dict(tree={b'.': ('dir', 0o755, None)}), dict(tree={b'.': ('dir', 0o755, None), b'f': ('file', 0o600, b'x')}),
                        dict(tree={b'.': ('dir', 0o755, None), b'f': ('file', 0o644, b'y')}), dict(calls=[]), dict(calls=[{'tool': b'git', 'arg': [b'git', b'x'], 'env': []}]),
                        dict(calls=[{'tool': b'git', 'arg': [b'git'], 'env': [b'A=1']}]), dict(log=[{'id': 'a'}]), dict(leftover=b'x')):
            self.refuse(step, result(), result(**changes))

    def test_signal_needs_both_to_die_by_sigint(self):
        step = Step([], check='signal', traceback='target')
        good = dict(code=-2, err=HEADER + MIDDLE + b'KeyboardInterrupt\n')
        rust = dict(code=-2, err=HEADER + b'KeyboardInterrupt\n')
        harness.compare(step, result(**good), result(**rust), {})
        self.refuse(step, result(**good), result(code=2))
        self.refuse(step, result(**dict(good, code=1)), result(**dict(rust, code=1)))
        self.refuse(step, result(**good), result(**dict(rust, err=b'note\n' + rust['err'])))

    def test_traceback_rules(self):
        step = Step([], traceback='target')
        chained = b'\nDuring handling of the above exception, another exception occurred:\n\n'
        old = HEADER + MIDDLE + b'OSError: a\n' + chained + HEADER + MIDDLE + b'RuntimeError: loop\n'
        new = HEADER + b'OSError: a\n' + chained + HEADER + b'RuntimeError: loop\n'
        harness.compare(step, result(code=1, err=old), result(code=1, err=new), {})
        # 最後の行だけ・区切りだけを変えた物と、一覧の外の件。
        self.refuse(step, result(code=1, err=old), result(code=1, err=new.replace(b'loop', b'other')))
        self.refuse(step, result(code=1, err=old), result(code=1, err=new.replace(b'During handling of the above exception, another exception occurred:',
                                                                                 b'The above exception was the direct cause of the following exception:')))
        self.refuse(Step([]), result(code=1, err=old), result(code=1, err=new))
        # 狙いの関数が無い・Rust に余分な行がある・Rust だけ、旧版だけの呼出履歴。
        self.refuse(Step([], traceback='elsewhere'), result(code=1, err=old), result(code=1, err=new))
        self.refuse(step, result(code=1, err=old), result(code=1, err=old))
        self.refuse(step, result(), result())
        self.refuse(Step([]), result(), result(err=new))

    def test_exception_ignored_is_compared_in_full(self):
        text = b"Exception ignored in: <_io.TextIOWrapper name='<stdout>' mode='w' encoding='utf-8'>\nBrokenPipeError: [Errno 32] Broken pipe\n"
        harness.compare(Step([]), result(err=text), result(err=text), {})
        self.refuse(Step([]), result(err=text), result(err=text.replace(b'stdout', b'stderr')))

    def test_stops_refuses_output_files_and_success(self):
        step, tree = Step([], check='stops'), result().tree
        harness.compare(step, result(), result(err=b'other text\n'), tree)
        for changes in (dict(code=0), dict(code=-9), dict(code=1), dict(calls=[]), dict(out=b'x'), dict(tree={**tree, b'new': ('file', 0o600, b'')})):
            self.refuse(step, result(), result(**changes), tree)
            self.refuse(step, result(**changes), result(), tree)

    def test_fixed_rust_expectation(self):
        rust = {'exit': 99, 'out': b'', 'err': rb'ERROR \[x\]\n', 'made': []}
        step, tree = Step([], check='differ', rust=rust), result().tree
        harness.compare(step, result(), result(code=99, err=b'ERROR [x]\n'), tree)
        for changes in (dict(code=2), dict(out=b'a'), dict(err=b'ERROR [x]\nmore\n'), dict(tree={**tree, b'new': ('file', 0o600, b'')}), dict(tree={b'.': tree[b'.']})):
            self.refuse(step, result(), result(**dict(dict(code=99, err=b'ERROR [x]\n'), **changes)), tree)
        with self.assertRaises(ValueError):
            harness.check_fixed({'exit': 0}, result(), {})

    def test_value_after_the_run_is_compared(self):
        """`after` の値が片方だけ違えば、どの比べ方でも不合格。`differ` は固定の期待と照らし、期待の書き忘れも不合格。"""
        tree = result().tree
        look = lambda w: None
        a, b = {'left': ['clean']}, {'left': []}
        for check in ('same', 'stops'):
            step = Step([], check=check, after=look)
            harness.compare(step, result(after=a), result(after=a), tree)
            self.refuse(step, result(after=a), result(after=b), tree)
            self.refuse(step, result(after=a), result(), tree)
        rust = {'exit': 99, 'out': b'', 'err': b'x\n', 'made': []}
        new = dict(code=99, err=b'x\n')
        fixed = Step([], check='differ', after=look, rust={**rust, 'after': a})
        harness.compare(fixed, result(after=b), result(after=a, **new), tree)
        self.refuse(fixed, result(after=a), result(after=b, **new), tree)
        with self.assertRaises(ValueError):
            harness.compare(dataclasses.replace(fixed, rust=rust), result(after=a), result(after=a, **new), tree)
        with self.assertRaises(ValueError):
            harness.compare(dataclasses.replace(fixed, after=None), result(), result(**new), tree)

    def test_texts_compares_all_but_the_message(self):
        step, tree = Step([], check='texts', rust={'err': rb'ERROR: fixed\n'}), result().tree
        good = dict(err=b'ERROR: fixed\n')
        harness.compare(step, result(), result(**good), tree)
        for changes in (dict(code=1), dict(out=b'x'), dict(err=b'ERROR: a\n'), dict(err=b'fixed\n'), dict(tree={b'.': tree[b'.']}), dict(calls=[])):
            self.refuse(step, result(), result(**dict(good, **changes)))
        self.refuse(step, result(err=b'a\n'), result(**good))
        self.refuse(step, result(code=0), result(code=0, **good))

    def test_awaiting_asks_to_remove_the_mark(self):
        step, tree = Step([], check='awaiting', rust={'exit': 2, 'out': b'', 'err': b'ERROR: x\n', 'made': []}), result().tree
        old = result(code=0, out=b'STATE\n', err=b'', tree={**tree, b'new': ('file', 0o600, b'')})
        harness.compare(step, old, result(err=b'ERROR: x\n'), tree)
        with self.assertRaisesRegex(Mismatch, '印を外し'):
            harness.compare(step, old, old, tree)
        for changes in (dict(code=1), dict(out=b'x'), dict(err=b'ERROR: y\n'), dict(tree=old.tree)):
            self.refuse(step, old, result(**dict(dict(err=b'ERROR: x\n'), **changes)), tree)
        self.refuse(step, result(code=2, out=b'STATE\n', tree=old.tree), result(err=b'ERROR: x\n'), tree)
        self.refuse(step, result(code=0, out=b'STATE\n'), result(err=b'ERROR: x\n'), tree)

    def test_awaiting_list_is_exact(self):
        for machine, number in (('linux', 0), ('mac', 0)):
            units = subject.load_units(machine)
            self.assertEqual(subject.check_awaiting(units, machine), number)
            with self.assertRaises(AssertionError):
                subject.check_awaiting(units + [('r4v1', Case('new', 'B', [Step([], check='awaiting')]))], machine)

    def test_expectation_of_the_legacy_result(self):
        wanted = {'exit': 2, 'out': [], 'err': 'a', 'type': 'GuardError', 'line': 5, 'fields': [], 'made': []}
        harness.check_expectation(dict(wanted), wanted, 0)
        for key, value in (('exit', 0), ('type', None), ('line', 6), ('fields', ['index'])):
            with self.assertRaises(Mismatch):
                harness.check_expectation(dict(wanted, **{key: value}), wanted, 0)
        with self.assertRaises(Mismatch):
            harness.check_expectation(wanted, None, 0)

    def test_temporary_name_is_masked_only_in_the_exact_shape(self):
        good = b'state/.review-guard-' + b'0a' * 12
        self.assertEqual(list(harness.mask_names({good: 1})), [b'state/.review-guard-<hex24>'])
        for bad in (good[:-1], good + b'0', good.upper()):
            self.assertEqual(list(harness.mask_names({bad: 1})), [bad])

    def test_race_kinds(self):
        """時点を決めない SIGINT: 認めた種類だけを通し、壊れた記録・残った一時ファイル・ほかの終わり方を拒む。"""
        kind = harness.race_kind
        root, folder, full, empty = ('dir', 0o755, None), ('dir', 0o700, None), ('file', 0o600, b'{}\n'), ('file', 0o600, b'')
        before = {b'.': root}
        spoken = HEADER + b'KeyboardInterrupt\n'
        normal = result(code=0, out=b'A=1\nB=2\n', err=b'', tree={b'.': root, b'start': folder, b'start/start.json': full})
        cut = dataclasses.replace(normal, code=-2, out=b'', err=spoken, tree=before)
        self.assertEqual(kind('new', normal, before, normal), harness.FINISHED)
        for changes in ({}, {'err': b''}, {'tree': {b'.': root, b'start': folder}}, {'tree': {b'.': root, b'start': folder, b'start/start.json': empty}},
                        {'tree': normal.tree, 'out': b'A=1\n'}, {'tree': normal.tree, 'out': normal.out, 'err': b''}):
            self.assertEqual(kind('new', dataclasses.replace(cut, **changes), before, normal), harness.SIGNALED, changes)
        temporary = {b'.': root, b'start': folder, b'start/.review-guard-<hex24>': empty}
        self.assertEqual(kind('old', dataclasses.replace(cut, tree=temporary), before, normal), harness.LEFT)
        dropped = dataclasses.replace(normal, err=b'Exception ignored in: <x>\nKeyboardInterrupt: \n')
        self.assertEqual(kind('old', dropped, before, normal), harness.DROPPED)
        starting = dataclasses.replace(cut, code=1, err=b'KeyboardInterrupt\n')
        self.assertEqual(kind('old', starting, before, normal), harness.STARTING)
        text = 'ERROR: state manifestを安全に読めない: [Errno 9] Bad file descriptor\n'.encode()
        twice = dataclasses.replace(cut, code=2, err=text)
        for tree in (before, temporary, normal.tree, {b'.': root, b'start': folder, b'start/start.json': empty}):
            self.assertEqual(kind('old', dataclasses.replace(twice, tree=tree), before, normal), harness.TWICE)
        for side, wrong in (('new', dataclasses.replace(cut, tree=temporary)), ('new', dropped), ('new', starting), ('new', twice),
                            ('old', dataclasses.replace(twice, err=text.replace(b'[Errno 9] Bad file descriptor', b'[Errno 5] Input/output error'))),
                            ('old', dataclasses.replace(twice, err=text[7:])), ('old', dataclasses.replace(twice, err=text[:-1] + b' x\n')),
                            ('old', dataclasses.replace(twice, err=text + text)), ('old', dataclasses.replace(twice, err=b'x\n' + text)), ('old', dataclasses.replace(twice, err=text[:-1])),
                            ('old', dataclasses.replace(twice, out=b'A=1\n')), ('old', dataclasses.replace(twice, code=1)),
                            ('old', dataclasses.replace(twice, tree={b'.': root, b'start': folder, b'start/start.json': ('file', 0o600, b'{')})),
                            ('old', dataclasses.replace(starting, err=b'  File "/x/review-guard.py", line 1\nKeyboardInterrupt\n')),
                            ('new', dataclasses.replace(cut, tree={b'.': root, b'start': folder, b'start/start.json': ('file', 0o600, b'{')})),
                            ('new', dataclasses.replace(cut, tree={b'.': root, b'start': folder, b'start/start.json': ('file', 0o644, b'')})),
                            ('new', dataclasses.replace(cut, tree={b'.': root, b'other': empty})), ('new', dataclasses.replace(cut, tree={})),
                            ('new', dataclasses.replace(cut, tree={b'.': root, b'start': folder}, err=b'')), ('new', dataclasses.replace(cut, out=b'x')),
                            ('new', dataclasses.replace(cut, err=HEADER + b'  File "x"\nKeyboardInterrupt\n')), ('new', dataclasses.replace(cut, code=2)),
                            ('new', dataclasses.replace(cut, code=-9)), ('new', dataclasses.replace(cut, code=0)), ('new', dataclasses.replace(normal, tree=before)),
                            ('new', dataclasses.replace(normal, out=b'')), ('new', dataclasses.replace(normal, code=1))):
            with self.assertRaises(Mismatch, msg=repr((side, wrong))):
                kind(side, wrong, before, normal)
        # `run-checks` の種類。受領書が空のままでよいのは、成功の行を出す前に信号で終わったときだけ。
        kind, after = r4v3_cases.race_kind, {'left': [], 'alive': []}
        normal = result(code=0, out=b'CHECKS_SHA256=1\n', err=b'', tree={b'.': root, b'checks.json': full}, after=after)
        cut = dataclasses.replace(normal, code=-2, err=spoken)
        nothing, blank = before, {b'.': root, b'checks.json': empty}
        twice = dataclasses.replace(cut, code=2, out=b'', err=text)
        for side, changes, wanted in (('new', {}, r4v3_cases.WROTE), ('new', {'out': b''}, r4v3_cases.WROTE), ('new', {'out': b'', 'tree': blank}, r4v3_cases.WROTE), ('new', {'err': b''}, r4v3_cases.WROTE),
                                      ('new', {'out': b'', 'tree': nothing}, harness.SIGNALED)):
            self.assertEqual(kind(side, dataclasses.replace(cut, **changes), before, normal), wanted, changes)
        for tree in (nothing, normal.tree):
            self.assertEqual(kind('old', dataclasses.replace(twice, tree=tree), before, normal), harness.TWICE)
        for side, wrong in (*((side, dataclasses.replace(cut, tree=tree, out=out)) for side in ('old', 'new') for tree in (blank, nothing) for out in (normal.out, b'CHECKS')),
                            ('old', dataclasses.replace(twice, tree=blank)), ('new', twice), ('new', dataclasses.replace(cut, tree=blank, out=b'', err=b''))):
            with self.assertRaises(Mismatch, msg=repr((side, wrong))):
                kind(side, wrong, before, normal)

    def test_race_kind_of_the_precheck_folder(self):
        """事前検査の一時フォルダが残る種類は、`tmp.<10 字>` のフォルダ 1 つだけで、ほかに何も無いときだけ。両版で同じ。"""
        kind, name = r4v3_cases.race_kind, 'tmp.Ab3dEf7h1J'
        root, full = ('dir', 0o755, None), ('file', 0o600, b'{}\n')
        before = {b'.': root}
        normal = result(code=0, out=b'CHECKS_SHA256=1\n', err=b'', tree={b'.': root, b'checks.json': full}, after={'left': [], 'alive': [], 'more': []})
        after = {'left': [name], 'alive': [], 'more': [name]}
        cut = dataclasses.replace(normal, code=-2, out=b'', err=HEADER + b'KeyboardInterrupt\n', tree=before, after=after)
        both = [name, 'tmp.0123456789']
        for side in ('old', 'new'):
            self.assertEqual(kind(side, cut, before, normal), r4v3_cases.PRECHECK_LEFT)
            for changes in (*({'after': {**after, **more}} for more in (
                    {'left': both, 'more': both}, {'left': [name, 'review-guard-clean-<8>'], 'more': [name]}, {'left': ['tmp.short'], 'more': ['tmp.short']}, {'left': [name + 'x'], 'more': [name + 'x']},
                    {'left': ['other'], 'more': ['other']}, {'more': []}, {'alive': ['main']})),  # `more` が空なら、フォルダではない(ファイルかリンク)
                    {'tree': normal.tree}, {'tree': {b'.': root, b'checks.json': ('file', 0o600, b'')}}, {'tree': {b'.': root, b'repo/a': full}}, {'tree': {}},
                    {'code': 0}, {'code': 2}, {'code': -9}, {'out': normal.out}, {'err': b''}, {'err': b'KeyboardInterrupt\n'}):
                with self.assertRaises(Mismatch, msg=repr((side, changes))):
                    kind(side, dataclasses.replace(cut, **changes), before, normal)

    def test_race_kind_needs_the_two_fixed_lines_of_rust(self):
        """`run-checks` を SIGINT で切ったとき、Rust のエラー出力は決まった 2 行だけ。旧版の呼出履歴の行は、Rust では不合格。"""
        kind, name = r4v3_cases.race_kind, 'tmp.Ab3dEf7h1J'
        before = {b'.': ('dir', 0o755, None)}
        whole = {**before, b'checks.json': ('file', 0o600, b'{}\n')}
        nothing, folder = {'left': [], 'alive': [], 'more': []}, {'left': [name], 'alive': [], 'more': [name]}
        normal = result(code=0, out=b'CHECKS_SHA256=1\n', err=b'', tree=whole, after=nothing)
        fixed = HEADER + b'KeyboardInterrupt\n'
        for wanted, changes in ((r4v3_cases.PRECHECK_LEFT, {'tree': before, 'after': folder}), (r4v3_cases.WROTE, {}), (harness.SIGNALED, {'tree': before})):
            cut = dataclasses.replace(normal, code=-2, out=b'', err=fixed, **changes)
            for side in ('old', 'new'):
                self.assertEqual(kind(side, cut, before, normal), wanted)
            for err in (HEADER + b'  File "x", line 1\nKeyboardInterrupt\n', b'x\n' + fixed, fixed + b'KeyboardInterrupt\n'):
                more = dataclasses.replace(cut, err=err)
                self.assertEqual(kind('old', more, before, normal), wanted)
                with self.assertRaises(Mismatch, msg=repr((wanted, err))):
                    kind('new', more, before, normal)

    def test_race_kind_of_the_monitor_on_mac(self):
        """監督が信号の準備の前に終わった形の、Mac だけの文。ほかの条件は 1 つも緩めない。両版で同じ。"""
        kind = r4v3_cases.race_kind
        root, full = ('dir', 0o755, None), ('file', 0o600, b'{}\n')
        before = {b'.': root}
        normal = result(code=0, out=b'CHECKS_SHA256=1\n', err=b'', tree={b'.': root, b'checks.json': full}, after={'left': [], 'alive': [], 'more': []})
        names = ['review-guard-checks-abcd_123', 'review-guard-clean-abcd_123']
        places = f'; 検証用コピーを保持: /t/{names[1]}; 診断: /t/{names[0]}\n'
        text = 'ERROR: 品質プロセスの回収を確認できない: [Errno 1] Operation not permitted'
        after = {'left': names, 'alive': [], 'more': names}
        cut = dataclasses.replace(normal, code=2, out=b'', err=(text + places).encode(), tree=before, after=after)
        for side in ('old', 'new'):
            with mock.patch.object(r4v3_cases, 'IS_LINUX', False):
                self.assertEqual(kind(side, cut, before, normal), r4v3_cases.KILLED)
                for changes in ({'code': 0}, {'code': 1}, {'code': -2}, {'out': b'x'}, {'tree': normal.tree}, {'tree': {**before, b'checks.json': ('file', 0o600, b'')}}, {'tree': {**before, b'a': full}},
                                {'after': {**after, 'left': names[:1]}}, {'after': {**after, 'left': names[1:]}}, {'after': {**after, 'left': []}}, {'after': {**after, 'left': [*names, 'other']}}, {'after': {**after, 'alive': ['main']}},
                                {'err': (text + '\n').encode()}, {'err': ('x' + text + places).encode()}, {'err': (text + places + 'x').encode()}, {'err': (text.replace('1]', '3]') + places).encode()}):
                    with self.assertRaises(Mismatch, msg=repr((side, changes))):
                        kind(side, dataclasses.replace(cut, **changes), before, normal)
            with mock.patch.object(r4v3_cases, 'IS_LINUX', True), self.assertRaises(Mismatch):
                kind(side, cut, before, normal)

    def test_folders_left_ignores_files_and_links(self):
        with tempfile.TemporaryDirectory() as base:
            place = Path(base) / 'tmp'
            (place / 'folder').mkdir(parents=True)
            (place / 'file').touch()
            (place / 'link').symlink_to(place / 'folder')
            self.assertEqual(r4v3_cases.folders_left(mock.Mock(**{'slot.aux': Path(base)})), ['folder'])

    def test_sigchld_is_fixed(self):
        check = harness.check_sigchld
        usual = result(sigchld={'git': 'default'}, precheck_sigchld=('default',))
        ignored = result(sigchld={'git': 'ignore'}, precheck_sigchld=('ignore',))
        fixed = Step([], sigchld={'old': {'git': 'ignore'}, 'new': {'git': 'default'}})
        check(Step([]), usual, usual)
        check(fixed, ignored, usual)
        for step, old, new in ((Step([]), ignored, usual), (Step([]), usual, ignored), (fixed, usual, usual), (fixed, ignored, ignored),
                               (fixed, ignored, dataclasses.replace(usual, sigchld={})), (fixed, ignored, dataclasses.replace(usual, precheck_sigchld=('ignore',)))):
            with self.assertRaisesRegex(Mismatch, 'SIGCHLD'):
                check(step, old, new)

    def test_layout_compares_with_the_usual_legacy(self):
        before = {b'.': ('dir', 0o755, None)}
        call = lambda path: [{'tool': b'git', 'arg': [b'git'], 'env': [b'A=1', b'PATH=' + path]}]
        old = result(tree=before)
        usual = result(code=0, out=b'S\n', err=b'', calls=call(b'/a'))
        step = Step([], check='layout', layout='no-bash', reference=0)
        check = harness.compare_layout
        check(step, old, dataclasses.replace(usual, calls=call(b'/b')), usual, before)
        check(dataclasses.replace(step, reference=2), old, old, old, before)
        for step_, a, b, c in ((step, old, old, usual), (step, old, dataclasses.replace(usual, tree=before), usual), (step, old, dataclasses.replace(usual, calls=[]), usual),
                               (step, usual, usual, usual), (step, result(), usual, usual), (step, old, old, old), (dataclasses.replace(step, reference=2), old, usual, usual),
                               (dataclasses.replace(step, reference=2), old, usual, old)):
            with self.assertRaises(Mismatch):
                check(step_, a, b, c, before)

    def test_broken_call_log_is_refused(self):
        with self.assertRaises((Mismatch, ValueError)):
            harness.parse_calls(b'tool 3\ngit\nppid 1\n1\n', 1)


class RunTest(unittest.TestCase):
    """本物の旧版と、まねの Rust(シェルのスクリプト)で、1 件の流れを確かめる。"""

    @classmethod
    def setUpClass(cls):
        cls.folder = harness.temporary_base()
        cls.addClassCleanup(cls.folder.cleanup)  # 準備の途中で失敗しても、置き場を残さない
        base = Path(os.path.realpath(cls.folder.name))
        cls.slot = harness.Slot(base, 0, harness.Tools(base), repos.templates())
        cls.base = base

    @classmethod
    def tearDownClass(cls):
        for item in list(cls.base.iterdir()):
            harness.remove(item)
        cls.folder.cleanup()

    def fake(self, text):
        path = self.base / 'fake'
        path.write_text('#!/bin/sh\n' + text)
        path.chmod(0o755)
        return path

    def run_case(self, case, fixture=None):
        record = {}
        harness.run_case(case, self.slot, None, {}, record)
        harness.run_case(case, self.slot, fixture, record)
        return record[case.name]

    def test_legacy_against_itself(self):
        got = self.run_case(Case('x', 'C', [Step(lambda w: w.start()), Step(lambda w: w.take()), Step(lambda w: w.seal())]))
        self.assertEqual([item['exit'] for item in got], [0, 0, 0])
        self.assertEqual(got[0]['made'], ['start', 'start/start.json'])

    def test_a_missing_record_names_the_side_and_its_result(self):
        """1 回目の起動が記録を作らないとき、どちらの版か・終了値・標準エラーが、不一致の文に出る(#629)。"""
        steps = [Step(lambda w: w.start(exclude=(harness.EXCLUDE, '(')), raw=True), Step(lambda w: w.take())]
        with self.assertRaises(Mismatch) as caught:
            harness.run_case(Case('x', 'C', steps), self.slot, None, {}, {})
        for text in ('旧版: 2 回目の起動を組めない: FileNotFoundError', '1 回目の起動の結果: 終了 2・', "標準エラー 'ERROR: "):
            self.assertIn(text, str(caught.exception))
        done = type('Done', (), {'code': 3, 'out': b'o', 'err': b'e'})
        self.assertEqual(harness.cannot_go_on('new', [(None, done)], ValueError('x')),
                         "Rust: 2 回目の起動を組めない: ValueError: x。1 回目の起動の結果: 終了 3・標準出力 'o'・標準エラー 'e'")
        self.assertEqual(harness.cannot_go_on('new', [], ValueError('x')), 'Rust: 1 回目の起動を組めない: ValueError: x')

    def test_random_names_never_match_an_exclusion(self):
        """`a{2,}` を渡す `C-patterns` が、置き場の名前では落ちない。`aa` の入る名前では、旧版が止まる(#629)。"""
        case = next(case for case in r4v1_cases.cases() if case.name == 'C-patterns')
        with mock.patch.object(harness.tempfile, '_get_candidate_names', lambda: iter(['k14waajf', 'aazju6x0'])):
            with harness.temporary_base() as folder:
                self.assertRegex(Path(folder).name, r'\Ar4v-[0-9]{8}\Z')
                self.assertEqual(os.stat(folder).st_mode & 0o777, 0o700)
                base = Path(os.path.realpath(folder))
                harness.run_case(case, harness.Slot(base, 0, harness.Tools(base), repos.templates()), None, {}, {})
                bad = base / 'r4v-k14waajf'
                bad.mkdir()
                with self.assertRaisesRegex(Mismatch, '旧版: 2 回目の起動を組めない.*終了 2・.*機密除外が ignore 規則 を隠す'):
                    harness.run_case(case, harness.Slot(bad, 0, harness.Tools(bad), repos.templates()), None, {}, {})
            self.assertFalse(os.path.lexists(folder))

    def test_a_taken_name_is_not_reused(self):
        with harness.temporary_base() as parent, mock.patch.object(harness.random.SystemRandom, 'randrange', side_effect=[5, 5, 7]):
            with harness.temporary_base(parent) as one, harness.temporary_base(parent) as two:
                self.assertEqual([Path(one).name, Path(two).name], ['r4v-00000005', 'r4v-00000007'])

    def test_wrapped_and_plain_legacy_agree(self):
        case = Case('x', 'C', [Step(lambda w: w.start(), raw=True), Step(lambda w: w.take()), Step(lambda w: w.seal(), raw=True)], template='full')
        plain = Case('y', 'C', [dataclasses.replace(step, raw=not step.raw) for step in case.steps], template='full')
        a, b = self.run_case(case), self.run_case(plain)
        for one, two in zip(a, b):
            self.assertEqual((one['exit'], one['out'], one['made']), (two['exit'], two['out'], two['made']))

    def test_a_program_that_does_nothing_is_refused(self):
        case = Case('x', 'C', [Step(lambda w: w.start())])
        with self.assertRaises(Mismatch):
            self.run_case(case, self.fake('exit 0\n'))

    def test_a_mutated_record_is_refused(self):
        script = f'"{harness.PY}" -B "{harness.LEGACY}" "$@" || exit $?\nchmod 0644 start/start.json\n'
        with self.assertRaisesRegex(Mismatch, '木'):
            self.run_case(Case('x', 'C', [Step(lambda w: w.start(), raw=True, calls=False)]), self.fake(script))

    def test_calls_of_a_grandchild_are_not_counted(self):
        script = f'"{harness.PY}" -B "{harness.LEGACY}" "$@"\nexit $?\n'
        with self.assertRaisesRegex(Mismatch, '起動の数が違う'):
            self.run_case(Case('x', 'C', [Step(lambda w: w.start(), raw=True)]), self.fake(script))

    def test_an_injection_that_never_happens_is_refused(self):
        for spec in (point('current', 'before', 9, act('sigint')), point('no-such-site', 'before', 1, act('sigint')),
                     point('read_regular', 'before', 1, act('sigint'), subject='/nowhere')):
            with self.assertRaisesRegex(Mismatch, 'ちょうど 1 回'):
                harness.run_case(Case('x', 'C', [Step(lambda w: w.start(), at=[spec])]), self.slot, None, {}, {})

    def test_an_injection_only_in_one_version_is_refused(self):
        case = Case('x', 'E', [Step(lambda w: w.start(), at=lambda w: [point('current', 'before', 1, act('utime', w.review, mtime_ns=5))])])
        with self.assertRaisesRegex(Mismatch, 'ちょうど 1 回'):
            self.run_case(case, self.fake(f'exec "{harness.PY}" -B "{harness.LEGACY}" "$@"\n'))

    def test_a_failing_action_is_refused(self):
        case = Case('x', 'E', [Step(lambda w: w.start(), at=lambda w: [point('current', 'before', 1, act('remove', w.root / 'none'))])])
        with self.assertRaisesRegex(Mismatch, '差し込みが失敗'):
            harness.run_case(case, self.slot, None, {}, {})

    def test_an_unexpected_legacy_result_is_refused(self):
        case = Case('x', 'D', [Step(lambda w: w.start(task=False))])
        record = {}
        harness.run_case(case, self.slot, None, {}, record)
        self.assertEqual((record['x'][0]['type'], record['x'][0]['line']), ('GuardError', 814))
        wrong = copy.deepcopy(record)
        wrong['x'][0]['line'] = 1
        with self.assertRaisesRegex(Mismatch, '固定の期待と違う'):
            harness.run_case(case, self.slot, None, wrong)
        with self.assertRaisesRegex(Mismatch, '期待の数'):
            harness.run_case(case, self.slot, None, {})

    def test_mac_expectation_of_a_child_failure(self):
        """`B-sigchld-*` の Mac の期待(文と行)は、旧版が子の失敗を受け取ったときの物と同じ。SIGCHLD を無視しない起動で確かめる。"""
        for _, case in subject.load_units('mac'):
            if case.name in r4v1_cases.MAC_ONLY and case.name.startswith('B-sigchld-'):
                step = dataclasses.replace(case.steps[0], launch=None, sigchld=None)
                harness.run_case(dataclasses.replace(case, steps=[step]), self.slot, None, {})
                wrong = [dict(case.wanted[0], err='ERROR: x\n')]
                with self.assertRaisesRegex(Mismatch, '固定の期待と違う: err'):
                    harness.run_case(dataclasses.replace(case, steps=[step], wanted=wrong), self.slot, None, {})

    def test_a_wrong_expectation_shows_both_outputs(self):
        case = Case('x', 'D', [Step(lambda w: w.start(task=False))])
        wrong = [{'exit': 0, 'out': [], 'err': '', 'type': None, 'line': None, 'fields': [], 'made': []}]
        with self.assertRaisesRegex(Mismatch, r"実際 2・期待 0。例外 GuardError・814 行・変わった物 \[\]。旧版: 終了 2・標準出力 b''・標準エラー b'ERROR: .* / Rust: 終了 7・標準出力 b'out\\n'・標準エラー b'err\\n'"):
            harness.run_case(case, self.slot, self.fake('echo out; echo err >&2; exit 7\n'), {'x': wrong})

    def test_a_changed_record_shows_the_fields(self):
        """記録の中身が違えば、違う欄だけを出す。"""
        script = f'echo late > repo/late\nexec "{harness.PY}" -B "{harness.LEGACY}" "$@"\n'
        with self.assertRaisesRegex(Mismatch, r"start/start.json の worktree: 旧 \[\] / Rust \[.*'path': 'late'"):
            self.run_case(Case('x', 'E', [Step(lambda w: w.start(), raw=True, calls=False)]), self.fake(script))

    def test_a_text_that_varies_is_one_of_the_list(self):
        texts = (b'ERROR: a\n', b'ERROR: b\n')
        step = Step([], check='stops', either=texts)
        tree = result().tree
        for new in texts:
            harness.compare(step, result(), result(err=new), tree)
        with self.assertRaisesRegex(Mismatch, 'どれでもない'):
            harness.compare(step, result(), result(err=b'ERROR: c\n'), tree)
        work = self.load()
        self.assertEqual({harness.expectation(step, result(err=text), tree, work)['err'] for text in texts}, {'ERROR: a\n'})
        with self.assertRaisesRegex(Mismatch, 'どれでもない'):
            harness.expectation(step, result(err=b'ERROR: c\n'), tree, work)

    def test_a_first_name_depends_on_the_order_of_the_folder(self):
        """固定の期待は、フォルダに残った名前のどれかだけを認める。文の形は固定で、旧版と Rust の文は、名前が違えば不一致になる。"""
        text = lambda name: b"ERROR: [Errno 13] Permission denied: '" + name + b"'\n"
        value = lambda err, **kw: result(err=err, after={'more': ['.git', 'a']}, **kw)
        step, tree, work = Step([], first=True), result().tree, self.load()

        def check(old):
            harness.check_expectation(harness.expectation(step, old, tree, work), wanted, 0, own=True)

        wanted = harness.expectation(step, value(text(b'a')), tree, work)
        self.assertEqual(wanted['err'], text(b'<first>').decode())
        check(value(text(b'.git')))
        for wrong in (text(b'b'), text(b'<first>'), text(b'sub/a'), text(b''), text(b'a')[:-1], text(b'a')[:-2], b'ERROR: a\n', b"a'\n", b''):
            with self.subTest(wrong), self.assertRaisesRegex(Mismatch, 'フォルダに残った名前'):
                check(value(wrong))
        for wrong in (text(b'a') * 2, b'x\n' + text(b'a'), text(b'a').replace(b'13', b'1'), b"'a'\n"):
            with self.subTest(wrong), self.assertRaisesRegex(Mismatch, '固定の期待と違う: err'):
                check(value(wrong))
        with self.assertRaisesRegex(Mismatch, '固定の期待と違う: exit'):
            check(value(text(b'a'), code=1))
        harness.compare(step, value(text(b'a')), value(text(b'a')), tree)
        with self.assertRaises(Mismatch):
            harness.compare(step, value(text(b'a')), value(text(b'.git')), tree)

    def test_time_limit_and_missing_program(self):
        case = Case('x', 'C', [Step(['x'], timeout=1, calls=False, stub='sleep 0\n')])
        with self.assertRaisesRegex(Mismatch, '時間切れ'):
            harness.run_side('new', case.steps[0], self.load(), self.fake('exec sleep 30\n'))
        with self.assertRaises(OSError):
            harness.run_side('new', Step(['x']), self.load(), self.base / 'missing')
        with self.assertRaisesRegex(Mismatch, '起動の補助'):
            harness.run_side('new', Step(['x'], launch={}), self.load(), self.base / 'missing')

    def test_an_interrupted_run_leaves_no_child(self):
        # 子を残して終わる起動。群ごと止めるので、パイプを持ったままの孫を待たずに戻る。前景は `exec` で sleep そのものにする
        # (sh の `wait` は、SIGINT のときの終了値が bash の版で違う)。信号は、孫が `up` を書き、前景が印を書いた後に送る。
        alive = self.base / 'alive'
        os.mkfifo(alive)
        reader, mark, blocks = os.open(alive, os.O_RDONLY | os.O_NONBLOCK), self.base / 'mark', []

        def started():
            try:
                blocks.extend(filter(None, [os.read(reader, 100)]))
            except BlockingIOError:
                pass
            return blocks and mark.exists()
        try:
            begun = time.monotonic()
            got = harness.run_side('new', Step(['x'], interrupt=0.1, started=started, calls=False), self.load(),
                                   self.fake(f'(echo up; exec sleep 30) 3> "{alive}" >&3 &\nsleep 30 &\n: > "{mark}"\nexec sleep 30\n'))
            self.assertEqual(got.code, -2)
            self.assertLess(time.monotonic() - begun, 15)
            # 孫が動いていて、もう終わっていること。生きていれば書く側が開いたままで、読みは BlockingIOError になる。止めた孫が
            # fd を閉じ終わるまでの間だけ待つ(上限の 10 秒は、孫の寿命の 30 秒より短い)。
            limit = time.monotonic() + 10
            while b'' not in blocks:
                try:
                    blocks.append(os.read(reader, 100))
                except BlockingIOError:
                    self.assertLess(time.monotonic(), limit, '孫が生き残っている')
                    time.sleep(0.01)
            self.assertEqual(blocks, [b'up\n', b''])
        finally:
            os.close(reader)
        trapped = self.base / 'trapped'
        with self.assertRaisesRegex(Mismatch, '終わらない'):
            harness.run_side('new', Step(['x'], interrupt=0, started=trapped.exists, timeout=5, calls=False), self.load(),
                             self.fake(f"trap '' INT\n: > '{trapped}'\nexec sleep 30\n"))
        with self.assertRaisesRegex(Mismatch, '決めた所まで進まない'):
            harness.run_side('new', Step(['x'], interrupt=0, started=lambda: False, timeout=5, calls=False), self.load(), self.fake('exit 0\n'))

    def test_a_short_limit_is_stretched_only_when_the_chosen_child_did_not_run(self):
        """上限に当たるはずの子が動いた回は、結果が違っても流し直さない。動いていない回だけ、3 回まで流し直す(#623)。"""
        step = Step(['x'], rules=['git\t2\t\tsleep\t20'], contract={'CHILD_TIMEOUT': 1, 'MAX_FILE_BYTES': 9}, reach=True)
        work = self.load()

        def drive(counts):
            seen, fresh = [], []

            def side(name, given, _work, _fixture):
                seen.append(given.contract)
                fired = work.slot.aux / 'rules.1'
                fired.parent.mkdir(exist_ok=True)
                fired.write_bytes(b'.' * counts[len(seen) - 1])
                return result(code=len(seen), calls=[{'env': [b'A=1', b'R4V_CONTRACT_CHILD_TIMEOUT=%d' % given.contract['CHILD_TIMEOUT']]}])
            with mock.patch.object(harness, 'run_side', side), contextlib.redirect_stderr(io.StringIO()) as err:
                got = harness.run_reaching('new', step, work, None, lambda: fresh.append(1))
            self.assertEqual(err.getvalue().count('測り直し'), len(fresh))
            self.assertEqual(got.calls, [{'env': [b'A=1', b'R4V_CONTRACT_CHILD_TIMEOUT=1']}])
            return got.code, [one['CHILD_TIMEOUT'] for one in seen], {one['MAX_FILE_BYTES'] for one in seen}, len(fresh)
        self.assertEqual(drive([2]), (1, [1], {9}, 0))
        self.assertEqual(drive([1, 2]), (2, [1, 2], {9}, 1))
        self.assertEqual(drive([0, 1, 0]), (3, [1, 2, 3], {9}, 2))

    def test_a_change_after_one_version_is_refused(self):
        """`after` は、両方の版で、起動の後・木を読む前に 1 回ずつ動く。片方だけが残した物を見つける。"""
        seen = []

        def look(w):
            seen.append(sorted(os.listdir(w.root / 'start')))
            return sorted(os.listdir(w.slot.aux / 'tmp'))
        case = Case('x', 'C', [Step(lambda w: w.start(), raw=True, calls=False, after=look)])
        self.run_case(case)
        self.assertEqual(seen, [['start.json']] * 4)
        script = f'"{harness.PY}" -B "{harness.LEGACY}" "$@" || exit $?\nmkdir "$TMPDIR/left"\n'
        with self.assertRaisesRegex(Mismatch, '起動の後に調べた値が違う'):
            self.run_case(case, self.fake(script))

    def test_a_race_uses_the_kinds_of_the_case(self):
        """`kinds` があれば、それで分ける。並びに無い結果は不合格。"""
        def only_finished(side, got, before, normal):
            if got.code != 0:
                raise Mismatch('並びに無い')
            return 'x'
        case = Case('x', 'I', [Step(lambda w: w.start(), raw=True, calls=False)], races=2)
        with self.assertRaisesRegex(Mismatch, '時点を決めない SIGINT の 1 回目: 並びに無い'):
            self.run_case(dataclasses.replace(case, kinds=only_finished))
        self.run_case(dataclasses.replace(case, kinds=lambda *_: 'x'))
        self.assertEqual(harness.RACES.pop('x'), {'old': {'x': 2}, 'new': {'x': 2}})

    def test_a_race_with_a_broken_record_is_refused(self):
        # 信号を送らない 2 回(場面の比較と、長さの測り)は、ふつうに終わる。3 回目からは、信号が届くまで終わらない。
        # 長さの測りだけが機械の都合で長くかかると、そこから決めた時点が 3 回目からの終わりより後になり、壊れた記録を書かないため。
        ran = self.base / 'ran'
        ran.write_text('')
        script = (f'trap "mkdir -p -m 700 start; echo x > start/start.json; trap - INT; kill -INT $$" INT\n'
                  f'if [ "$(wc -l < "{ran}")" -ge 2 ]; then sleep 30 & wait; exit 9; fi\n'
                  f'echo >> "{ran}"\n"{harness.PY}" -B "{harness.LEGACY}" "$@"\n')
        case = Case('x', 'I', [Step(lambda w: w.start(), raw=True, calls=False)], races=3)
        with self.assertRaisesRegex(Mismatch, "SIGINT の [123] 回目: SIGINT の後に、正しくない物が残った: b'start/start.json'"):
            self.run_case(case, self.fake(script))

    def load(self):
        self.slot.load('mini')
        return self.slot.work

    def test_secret_values_in_output_are_refused(self):
        case = Case('x', 'E', [Step(lambda w: w.start(task=False))], hidden=lambda w: ['task MD'.encode()])
        with self.assertRaisesRegex(Mismatch, '出してはいけない'):
            harness.run_case(case, self.slot, None, {}, {})

    def test_a_locked_file_is_locked_at_the_start_and_read_afterwards(self):
        work = self.load()
        got = harness.run_side('old', Step(lambda w: w.start(), lock=(('repo/source.txt', 0),)), work, None)
        self.assertEqual((got.code, got.tree[b'repo/source.txt']), (2, ('file', 0, b'base\n')))

    def test_clone_keeps_modes_and_times(self):
        work = self.load()
        for name in ('.git/index', 'source.txt', '.'):
            a, b = (os.lstat(root / 'repo' / name) for root in (self.slot.cache / 'mini', work.root))
            self.assertEqual((a.st_mode, a.st_mtime_ns), (b.st_mode, b.st_mtime_ns))
        self.assertEqual(harness.tree(self.slot.cache / 'mini'), harness.tree(work.root))


class TableTest(unittest.TestCase):
    def test_requirements(self):
        subject.requirements()
        for changes in (dict(version=(3, 10, 12)), dict(version=(3, 11, 11)), dict(implementation='pypy'), dict(euid=0)):
            with self.assertRaises(ValueError):
                subject.requirements(**changes)
        with self.assertRaises(ValueError):
            subject.fixture_path('relative')
        with self.assertRaises(ValueError):
            subject.fixture_path(str(harness.LEGACY.parent))

    def test_counts(self):
        good = subject.expected_counts('linux')
        subject.check_counts(good, 'linux')
        less = copy.deepcopy(good)
        less['r4v1']['C'] -= 1
        for bad in (less, {unit: {} for unit in good}):
            with self.assertRaises(AssertionError):
                subject.check_counts(bad, 'linux')

    def test_choice_of_cases(self):
        """絞り込みは、ふつうの比較と期待の作り直しで同じ。0 件なら、期待を書かない。"""
        self.assertTrue(subject.chosen('BC', None, 'C', 'C-mini'))
        self.assertTrue(subject.chosen('C', ['x', 'min'], 'C', 'C-mini-two'))
        self.assertTrue(subject.chosen('C', ['=C-mini'], 'C', 'C-mini'))
        for groups, names, name in (('B', None, 'C-mini'), ('C', ['=C-mini'], 'C-mini-two'), ('C', ['=C-min'], 'C-mini'), ('C', ['x'], 'C-mini')):
            self.assertFalse(subject.chosen(groups, names, 'C', name))
        units = [('r4v1', Case('C-mini', 'C', [Step([])]))]
        saved, called = (subject.run_all, subject.EXPECTED), []
        with tempfile.TemporaryDirectory(prefix='r4v-') as folder:
            subject.EXPECTED = Path(folder) / 'expected'
            subject.run_all = lambda selected, *rest, record, **more: (called.append([case.name for case in selected]), record.update({'C-mini': []}), ([], [], []))[2]
            try:
                for names, groups in ((['=C-min'], 'C'), (['none'], 'C'), (None, 'B')):
                    with self.assertRaisesRegex(ValueError, '0 件'):
                        subject.write_expected(units, 1, names, groups)
                self.assertFalse(subject.EXPECTED.exists() or called)
                if harness.IS_LINUX:
                    with contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(subject.write_expected(units, 1, ['=C-mini'], 'C'), 2)
                    self.assertEqual(called, [['C-mini']])
            finally:
                subject.run_all, subject.EXPECTED = saved

    def test_not_run_is_only_for_the_mac(self):
        subject.check_not_run([], [])
        with self.assertRaises(AssertionError):
            subject.check_not_run([('C-odd-names', 'x')], [('r4v1', Case('C-odd-names', 'C', [Step([])], odd_names=True))] if harness.IS_LINUX else [])

    def test_line_table_refuses_a_wrong_line(self):
        expected = subject.load_expected()
        subject.check_lines(expected)
        broken = copy.deepcopy(expected)
        broken['D-no-task'][0]['line'] = 1
        with self.assertRaises(AssertionError):
            subject.check_lines(broken)

    def test_field_table_refuses_a_missing_field(self):
        expected = subject.load_expected()
        subject.check_fields(expected)
        broken = {name: [dict(item, fields=[]) for item in steps] for name, steps in expected.items()}
        with self.assertRaises(AssertionError):
            subject.check_fields(broken)

    def test_traceback_list_refuses_an_extra_case(self):
        units = subject.load_units()
        subject.check_tracebacks(units)
        with self.assertRaises(AssertionError):
            subject.check_tracebacks(units + [('r4v1', Case('new', 'D', [Step([], traceback='main')]))])

    def test_arguments_refuse_a_changed_result(self):
        cases = [('A-x', ['start', '-h'], None, False)]
        wanted = subject.legacy_batch(cases, False)
        with tempfile.TemporaryDirectory(prefix='r4v-self-') as folder:
            fake = Path(folder) / 'fake'
            fake.write_text(f'#!/bin/sh\nexec "{harness.PY}" -B "{harness.LEGACY}" "$@"\n')
            fake.chmod(0o755)
            self.assertIsNone(subject.run_argument(cases[0], wanted[0], fake))
            self.assertIsNotNone(subject.run_argument(cases[0], dict(wanted[0], exit=2), fake))
            self.assertIsNotNone(subject.run_argument(cases[0], dict(wanted[0], out='x'), fake))

    def test_inner_limit_stops_the_run(self):
        with tempfile.TemporaryDirectory(prefix='r4v-self-') as folder:
            fake = Path(folder) / 'fake'
            fake.write_text('#!/bin/sh\nexit 1\n')
            fake.chmod(0o755)
            with self.assertRaisesRegex(AssertionError, '内側の上限'), contextlib.redirect_stdout(io.StringIO()):
                subject.run_arguments([('A-x', ['start', '-h'], None, False)], fake, 1, time.monotonic() - 1)
        with self.assertRaisesRegex(AssertionError, '内側の上限'), contextlib.redirect_stdout(io.StringIO()):
            subject.run_all([Case('D-no-task', 'D', [Step(lambda w: w.start(task=False))])], None, 1, time.monotonic() - 1, record={})

    def quiet(self, call, *args, **kw):
        """標準出力を集めて流す。戻り値は (例外の文か None, 出力)。"""
        out, error = io.StringIO(), None
        with contextlib.redirect_stdout(out):
            try:
                call(*args, **kw)
            except AssertionError as problem:
                error = str(problem)
        return error, out.getvalue()

    def test_time_limit_shows_what_is_finished_and_what_is_running(self):
        """上限に当たったら、途中の件の終わりを待たずに、そこまでの結果を出す。"""
        quick = Case('D-quick', 'D', [Step(lambda w: w.start(task=False))])
        left = Case('F-left', 'F', [Step(lambda w: w.start(task=False))])
        begun = time.monotonic()
        self.quiet(subject.run_all, [quick], None, 1, begun + 300)
        limit = 2 + 3 * (time.monotonic() - begun)  # 遅い機械でも、上限までに `D-quick` が終わる長さ
        slow = Case('E-slow', 'E', [Step(lambda w: w.start(), stub=f'exec sleep {limit + 1:.1f}\n')])
        begun, shown = time.monotonic(), []
        report = subject.Progress.report
        subject.Progress.report = lambda self, *rest: (shown.append(time.monotonic() - begun), report(self, *rest))[1]
        try:
            # `D-quick` は、照らす期待が無いので不一致になる。
            error, text = self.quiet(subject.run_all, [left, slow, quick], None, 1, begun + limit)
        finally:
            subject.Progress.report = report
        self.assertIn('内側の上限', error)
        self.assertLess(shown[0], time.monotonic() - begun - 0.3)
        for line in ('R4V: 不一致: D-quick: ', 'R4V: 群 D を流し終えた: 1 件・', 'R4V: 上限に当たった。終わった件 1/3・不一致 1 件', 'R4V: 流し終えた群: D 1 件\n',
                     'R4V: 途中の群: E 0/1 件・F 0/1 件\n', 'R4V: 途中の件: E-slow(', 'R4V: 群ごとの時間(各件の秒の和。終わった件だけ): D '):
            self.assertIn(line, text)

    def test_parts_cover_everything_once(self):
        units, expected = {machine: subject.load_units(machine) for machine in ('linux', 'mac')}, subject.load_expected()
        for machine in units:
            totals = subject.check_parts(units[machine], machine, expected)
            shared = sum(1 for item in subject.everything(units[machine], machine) if item[1] in subject.SHARED_GROUPS)
            self.assertEqual(sum(totals.values()) - shared, len(subject.everything(units[machine], machine)))
            for cpu in subject.PART_SPLITS:  # 今の表の、どの CPU の行でも
                with mock.patch.object(subject, 'CPU', cpu):
                    subject.check_parts(units[machine], machine, expected)
        cases = units['linux']
        with splits(1, 1):
            self.assertEqual({part: subject.in_part('r4v1', 'E', 'E-walk-late-file', part) for part in (None, 'thin', 'universal')}, {None: True, 'thin': True, 'universal': False})

        def refused(pattern, unit='r4v1', table=None, overrides=None, more=()):
            module = subject.UNITS[unit]
            saved = module.PARTS, module.PART_OVERRIDES
            module.PARTS, module.PART_OVERRIDES = table or saved[0], overrides or saved[1]
            try:
                with self.assertRaisesRegex(AssertionError, pattern):
                    subject.check_parts(cases + list(more), 'linux', expected)
            finally:
                module.PARTS, module.PART_OVERRIDES = saved
        table = r4v1_cases.PARTS
        refused('場面の群と違う', table={key: value for key, value in table.items() if key != 'G'})  # 割り当てを 1 つ外す
        refused('場面の群と違う', table={**table, 'J': 'both'})
        refused('知らない分け方', table={**table, 'G': 'none'})
        refused('決めた群と違う', table={**table, 'G': 'both'})
        refused('決めた群と違う', table={**table, 'B': 'thin'})
        refused('無い件の名前', overrides={'G-no-such-case': 'thin'})
        refused('決めた群と違う', overrides={'E-walk-late-file': 'both'})
        refused('固定の値と違う', overrides={'E-walk-late-file': 'universal'})
        refused('固定の値と違う', unit='r4v2', table={**subject.UNITS['r4v2'].PARTS, 'F': 'thin'})
        refused('固定の値と違う', more=[('r4v1', Case('G-new', 'G', [Step([])]))])
        refused('表に無い単位か群', more=[('r4v4', Case('G-new', 'G', [Step([])]))])
        refused('表に無い単位か群', more=[('r4v3', Case('A-new', 'A', [Step([])]))])
        # ふつうに成功する件が無い part。
        nothing = {name: [dict(item, exit=1) for item in steps] if name[0] not in 'DFGHI' else steps for name, steps in expected.items()}
        with splits(1, 1), self.assertRaisesRegex(AssertionError, 'thin: ふつうに成功する件が無い'):
            subject.check_parts(cases, 'linux', nothing)

    def test_split_parts(self):
        """1 種類を 2 本・3 本に分けても、重なりと抜けが無い。本の間の重なり・抜け・入れ替わりは不合格。"""
        expected, units = subject.load_expected(), {machine: subject.load_units(machine) for machine in ('linux', 'mac')}
        whole = {}
        for machine in units:
            with splits(1, 1):
                self.assertEqual(subject.part_names(), ['thin', 'universal'])
                whole[machine] = subject.check_parts(units[machine], machine, expected)
                self.assertEqual(list(whole[machine]), ['thin', 'universal'])
        real, name = subject.in_part, 'E-walk-late-file'
        for total in (2, 3):
            with splits(total, total):
                self.assertEqual(subject.part_names('thin'), [f'thin-{number + 1}' for number in range(total)])
                for machine in units:
                    totals = subject.check_parts(units[machine], machine, expected)
                    self.assertEqual({kind: sum(totals[part] for part in subject.part_names(kind)) for kind in subject.PART_KINDS}, whole[machine])
                home = f'thin-{subject.split_number("thin", name, total) + 1}'
                other = next(part for part in subject.part_names('thin') if part != home)
                for pattern, change in (('同じ件を 2 回流す', {other: True}), ('全件と同じにならない', {home: False}), ('違う本に入っている', {home: False, other: True}),
                                        ('全件と同じにならない', {'universal-1': True})):
                    broken = lambda unit, group, item, part: change[part] if item == name and part in change else real(unit, group, item, part)
                    with mock.patch.object(subject, 'in_part', broken), self.assertRaisesRegex(AssertionError, pattern):
                        subject.check_parts(units['linux'], 'linux', expected)
                # 1 本だけ、ふつうに成功する件が無い。
                last = subject.part_names('thin')[-1]
                own = {case.name for unit, case in units['linux'] if real(unit, case.group, case.name, last)}
                failing = {case: [dict(item, exit=1) for item in steps] if case in own else steps for case, steps in expected.items()}
                with self.assertRaisesRegex(AssertionError, f'{last}: ふつうに成功する件が無い'):
                    subject.check_parts(units['linux'], 'linux', failing)
                for unknown in ('thin', 'universal', 'thin-0', f'thin-{total + 1}', 'both'):
                    with self.assertRaisesRegex(AssertionError, '知らない part'):
                        subject.in_part('r4v1', 'E', name, unknown)
        # 行き先は、件の名前の sha256 だけで決まる(固定の値)。
        self.assertEqual([[subject.split_number('universal', item, total) for total in (1, 2, 3)] for item in (name, 'I-race-sigint-run-checks', 'F-plan-sha-empty')], [[0, 0, 0], [0, 1, 1], [0, 0, 1]])
        # 自己検査を流す thin の 1 本目からは、4 件に 1 件ほどが 2 本目へ回る。ほかの行き先は変わらない。
        names = {item[2] for item in subject.everything(units['mac'], 'mac') if subject.part_of(*item) in ('thin', 'both')}
        for total in (1, 2, 3):
            pairs = [(subject.split_number('universal', item, total), subject.split_number('thin', item, total)) for item in names]
            first, moved = sum(plain == 0 for plain, _ in pairs), pairs.count((0, 1))
            self.assertTrue(all(plain == thin or (plain, thin) == (0, 1) for plain, thin in pairs))
            self.assertTrue(first * 0.2 < moved < first * 0.3 if total > 1 else moved == 0, (total, first, moved))
        # CI の行の検査が表から作る本の名前は、比較器が受け付ける名前と同じ。
        for job, kind in check_workflow.R4V_KINDS.items():
            for platform, cpu in check_workflow.R4V_CPUS.items():
                with mock.patch.object(subject, 'CPU', cpu):
                    self.assertEqual(check_workflow.r4v_parts(job, platform), subject.part_names(kind))
        # CPU ごとに、別の数にできる。
        with mock.patch.object(subject, 'PART_SPLITS', {'x86_64': {'thin': 2, 'universal': 1}, 'arm64': {'thin': 1, 'universal': 1}}):
            for cpu, names in (('x86_64', ['thin-1', 'thin-2', 'universal']), ('arm64', ['thin', 'universal'])):
                with mock.patch.object(subject, 'CPU', cpu):
                    self.assertEqual((subject.part_names(), subject.self_check_part()), (names, names[0]))
                    self.assertEqual(list(subject.check_parts(units['mac'], 'mac', expected)), names)
        for row in ({'thin': 0, 'universal': 1}, {'thin': True, 'universal': 1}, {'thin': 1}):
            with mock.patch.object(subject, 'PART_SPLITS', {'x86_64': row, 'arm64': row}), self.assertRaisesRegex(AssertionError, 'PART_SPLITS の種類か数'):
                subject.part_names()
        with mock.patch.object(subject, 'CPU', 'riscv64'), self.assertRaisesRegex(AssertionError, 'PART_SPLITS に無い CPU'):
            subject.part_names()

    def check_sizes(self, text, names):
        shown = [line for line in text.splitlines() if line.startswith('R4V: 本ごとの件数')]
        self.assertEqual(len(shown), 1)
        rows = re.findall(r'([a-z0-9-]+) (\d+)\(場面 (\d+) \+ 引数 (\d+)\)', shown[0])
        self.assertEqual([row[0] for row in rows], names)
        items = subject.everything(subject.load_units(), harness.MACHINE)
        for name, total, scenes, arguments in rows:
            self.assertEqual(int(total), sum(subject.in_part(*item, name) for item in items))
            self.assertEqual(int(scenes) + int(arguments), int(total))
        batch = len(subject.batch_cases())
        for kind in subject.PART_KINDS:
            self.assertEqual(sum(int(row[3]) for row in rows if row[0].split('-')[0] == kind), batch)

    def test_split_part_output(self):
        """自己検査は thin の 1 本目だけが流す。最後の行と「任せる」の行は、残りの本を全部並べる。無い名前は引数の誤り。"""
        def run(*more, code=0):
            called, out = [], io.TextIOWrapper(io.BytesIO(), encoding='utf-8')
            with mock.patch.object(subject, 'self_checks', lambda: called.append(1) or 48), mock.patch.object(subject, 'run_arguments', lambda cases, *_: (len(cases), [])), \
                    mock.patch.object(subject, 'run_all', lambda cases, *_, **__: ([(case.name, 0.0) for case in cases], [], [])), contextlib.redirect_stdout(out):
                self.assertEqual(subject.main(['--fixture', harness.PY, *more]), code)
            out.flush()
            return len(called), out.buffer.getvalue().decode()
        for numbers in ((1, 1), (2, 1), (2, 3)):
            with splits(*numbers):
                names = subject.part_names()
                for part in names:
                    called, text = run('--part', part)
                    rest = '・'.join(name for name in names if name != part)
                    self.assertEqual(called, int(part == names[0]))
                    self.assertEqual(f'R4V: 自己検査は流していない。{names[0]} のジョブに任せた' in text, part != names[0])
                    self.assertIn(f'R4V: {rest} のジョブに任せる群: ', text)
                    self.check_sizes(text, names)
                    self.assertRegex(text.splitlines()[-1], rf'^R4V: 合格\({part} の分だけ。残り [1-9][0-9]* 件は {rest} のジョブ\)$')
                # 本ごとの件数の行は、分けない全件でも、1 件だけの部分実行でも、1 回だけ同じ形で出る。
                self.check_sizes(run()[1], names)
                self.check_sizes(run('--only', '=B-monitor-help', code=2)[1], names)
                for unknown in ('thin-9', 'both', *(kind for kind in subject.PART_KINDS if kind not in names)):
                    with contextlib.redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit) as caught:
                        subject.main(['--fixture', harness.PY, '--part', unknown])
                    self.assertEqual(caught.exception.code, 2)
                    self.assertIn('invalid choice', error.getvalue())

    def test_self_checks_run_only_in_one_part(self):
        """`universal` は自己検査を呼ばず、その旨を出す。一覧と件数の確かめは、どの part でも比べる前に落ちる。"""
        class Started(Exception):
            """一覧の確かめを通り、比べ始めた。"""

        def begin(*args):
            raise Started

        def run(*more):
            """戻り値: (自己検査を呼んだ回数, 止まった例外, 出力)。"""
            called, out = [], io.TextIOWrapper(io.BytesIO(), encoding='utf-8')
            with mock.patch.object(subject, 'self_checks', lambda: called.append(1) or 48), mock.patch.object(subject, 'run_arguments', begin), \
                    contextlib.redirect_stdout(out), self.assertRaises((Started, AssertionError)) as caught:
                subject.main(['--fixture', harness.PY, *more])
            out.flush()
            return len(called), caught.exception, out.buffer.getvalue().decode()
        one = splits(1, 1)
        one.start()
        self.addCleanup(one.stop)
        for more, number in (((), 1), (('--part', 'thin'), 1), (('--part', 'universal'), 0)):
            called, error, text = run(*more)
            self.assertEqual((called, type(error)), (number, Started), more)
            self.assertEqual('R4V: 自己検査 48 件・' in text, number == 1)
            self.assertEqual('R4V: 自己検査は流していない。thin のジョブに任せた' in text, number == 0)
            self.assertNotIn('合格', text)
        last, first = subject.UNITS['r4v3'], subject.UNITS['r4v1']
        cases = last.cases()
        extra = lambda name, group: mock.patch.object(last, 'cases', lambda: [*cases, Case(name, group, [Step([])])])
        fewer = copy.deepcopy(first.EXPECTED_COUNTS)
        fewer[harness.MACHINE]['G'] -= 1
        parts = copy.deepcopy(first.EXPECTED_PART_COUNTS)
        parts[harness.MACHINE]['universal'] -= 1
        for change, pattern in ((extra(cases[0].name, 'J'), '名前が重なっている'), (extra('A-forgotten', 'A'), '表に無い単位か群'), (extra('J-forgotten', 'J'), '場面と違う'),
                                (mock.patch.object(first, 'PARTS', {key: value for key, value in first.PARTS.items() if key != 'C'}), '表に無い単位か群'),
                                (mock.patch.object(first, 'PARTS', {**first.PARTS, 'G': 'both'}), '決めた群と違う'),
                                (mock.patch.object(first, 'PART_OVERRIDES', {'G-take-dot': 'thin'}), '固定の値と違う'),
                                (mock.patch.object(first, 'EXPECTED_COUNTS', fewer), '件数が、固定の値と違う'),
                                (mock.patch.object(first, 'EXPECTED_PART_COUNTS', parts), 'universal の件数が、固定の値と違う')):
            with change:
                called, error, _ = run('--part', 'universal')
            self.assertEqual((called, type(error)), (0, AssertionError), pattern)
            self.assertRegex(str(error), pattern)

    def test_mac_only_cases(self):
        """Mac だけの期待は、一覧の名前の件だけに、Mac だけで効く。部品の修正待ちの印は Mac では 1 件も認めない。"""
        linux, mac = ({case.name: case for _, case in subject.load_units(machine)} for machine in ('linux', 'mac'))
        self.assertEqual(sorted(name for name in linux if repr(linux[name].steps[0].check) != repr(mac[name].steps[0].check) or linux[name].steps[0].rust != mac[name].steps[0].rust
                                or linux[name].steps[0].encoding_line != mac[name].steps[0].encoding_line or mac[name].wanted), sorted({*r4v1_cases.MAC_ONLY, *r4v3_cases.MAC_ONLY}))
        self.assertFalse([case.name for case in linux.values() if case.wanted])
        self.assertEqual((subject.check_awaiting(subject.load_units('linux'), 'linux'), subject.check_awaiting(subject.load_units('mac'), 'mac')), (0, 0))
        # 待つ印を付けた合成の件を足した一覧は、Mac で拒む。
        waiting = Case('new', 'B', [Step([], check='awaiting')])
        with self.assertRaises(AssertionError):
            subject.check_awaiting(subject.load_units('linux') + [('r4v1', waiting)], 'mac')
        extra = Case('new', 'B', [Step([])], mac={'step': {'check': 'texts'}})
        with self.assertRaises(AssertionError):
            subject.check_mac_only(subject.load_units() + [('r4v1', extra)])
        for broken in ({}, {'other': 1}):
            with self.assertRaises(ValueError):
                dataclasses.replace(extra, mac=broken).on('mac')

    def test_encoding_line_is_the_only_allowed_difference(self):
        shown = harness.ENCODING_NAME + b'=0x%X:0x0:0x0' % os.getuid()
        sha = lambda raw: hashlib.sha256(raw).hexdigest().encode()
        size = 8 + len(shown) + 1

        def side(line, before=b'A=1\n', more=b'', forged=None, total=size, raw=None):
            kept = before + (b'' if line is None else line + b'\n') + b'Z=1\n'
            record = b'{"file": "checks.json.0.stdout", "kept_from_byte": 0, "sha256": "' + (forged or sha(kept)) + b'", "total_bytes": %d}' % total + b', "stdout_sha256": "' + (sha(b'%d' % total) if raw is None else raw) + b'"' + more
            return Result(0, b'CHECKS_SHA256=' + sha(record) + b'\n', b'', {b'checks.json': ('file', 0o600, record), b'checks.json.0.stdout': ('file', 0o600, kept)}, [], [], None)
        step = Step([], calls=False, encoding_line='checks.json.0.stdout')
        old = side(harness.ENCODING_MASKED)
        name = harness.ENCODING_NAME + b'='
        more = {'more': b' '}, {'forged': b'0' * 64}, {'before': b'A=2\n'}, {'before': b'A=1\nB=1\n'}
        # Intel は値の行がちょうど 1 行、Apple は 0 行。もう一方の形は、どちらの CPU でも不一致にする。
        for cpu, good, wrong in (('x86_64', side(shown), [side(None), side(None, total=8), side(shown, total=8), side(shown + b' '), side(name + b'0x1F5:0x0'), side(name + b'0x1F5:0x0:zz')]),
                                 ('arm64', side(None, total=8), [side(shown), side(shown, total=8), side(None), side(None, total=7), side(None, total=9), side(None, total=8, raw=sha(b'%d' % size)), side(None, total=8, raw=b'x'),
                                                                  side(None, total=8, more=b', "stdout_sha256": "' + sha(b'8') + b'"')])):
            line, total = (shown, size) if cpu == 'x86_64' else (None, 8)
            wrong += [old, side(b'B=1', total=total), side(shown + b'\n' + shown, total=total), side(name, total=total), *(side(line, total=total, **changes) for changes in more),
                      dataclasses.replace(good, out=old.out), dataclasses.replace(good, code=2), dataclasses.replace(good, tree={})]
            with mock.patch.object(harness.platform, 'machine', lambda cpu=cpu: cpu):
                harness.compare(step, old, good, {})
                with self.assertRaises(Mismatch):
                    harness.compare(dataclasses.replace(step, encoding_line=None), old, good, {})
                for new in wrong:
                    with self.assertRaises(Mismatch, msg=repr((cpu, new))):
                        harness.compare(step, old, new, {})
                for broken in (side(shown), side(None), side(b'B=1'), side(harness.ENCODING_MASKED + b'\n' + harness.ENCODING_MASKED)):
                    with self.assertRaises(Mismatch, msg=repr((cpu, broken))):
                        harness.compare(step, broken, good, {})
        with mock.patch.object(harness.platform, 'machine', lambda: 'other'), self.assertRaises(ValueError):
            harness.compare(step, old, side(shown), {})

    def test_raw_output_of_the_encoding_line(self):
        with tempfile.TemporaryDirectory(prefix='r4v-self-') as folder:
            root = Path(folder)
            env = {'HOME': '/h', 'TMPDIR': folder, 'R4V_CONTRACT_TEMP_NAMES': '["clean_01", "check_01"]'}
            line = f'{harness.ENCODING_NAME.decode()}={harness.encoding_value()}\n'
            raw = f'HOME=/h\n{line}{os.path.realpath(folder)}/review-guard-clean-clean_01\n'
            kept = f'HOME=<環境変数 HOME>\n{harness.ENCODING_MASKED.decode()}\n<検証用コピー>\n'

            def check(kept, raw, **more):
                (root / 'checks.json.0.stdout').write_text(kept, encoding='utf-8')
                noted = {'total_bytes': len(raw.encode()), 'kept_from_byte': 0, **more}
                (root / 'checks.json').write_text(json.dumps({'results': [{'stdout_sha256': hashlib.sha256(raw.encode()).hexdigest(), 'kept_output': {'stdout': noted}}]}), encoding='utf-8')
                harness.check_raw_output('checks.json.0.stdout', 'x', env, root)
            check(kept, raw)
            check(kept.replace(harness.ENCODING_MASKED.decode() + '\n', ''), raw.replace(line, ''))
            for wrong in ((kept, raw.replace(line, '')), (kept.replace(harness.ENCODING_MASKED.decode() + '\n', ''), raw), (kept, raw + 'x'), (kept, raw.replace('/h', '/i'))):
                with self.assertRaises(Mismatch):
                    check(*wrong)
            for more in ({'total_bytes': 1}, {'kept_from_byte': 1}):
                with self.assertRaises(Mismatch):
                    check(kept, raw, **more)

    def test_receipt_samples(self):
        self.assertEqual(sorted(path.stem for path in receipts.FOLDER.glob('*.json')), sorted(receipts.NAMES))
        values = {'review_binding_sha256': 'b' * 64, 'plan_sha256': 'a' * 64, 'sha256': '0' * 64, 'recovery_method': 'm', 'recovery_scope': 's'}
        filled = receipts.fill(receipts.load('success')['receipt'], values)
        good = dict(binding='b' * 64, plan_sha256='a' * 64, files='/')
        receipts.check_shape('success', receipts.encode(filled), **good)
        for change in (lambda v: v.pop('kind'), lambda v: v.update(clean_checkout=1), lambda v: v['results'][0].update(exit_code=False), lambda v: v['results'].pop(),
                       lambda v: v['results'][0].update(extra=1), lambda v: v.update(review_binding_sha256='c' * 64)):
            broken = copy.deepcopy(filled)
            change(broken)
            with self.assertRaises(AssertionError):
                receipts.check_shape('success', receipts.encode(broken), **good)
        with self.assertRaises(AssertionError):
            receipts.check_shape('success', json.dumps(filled).encode(), **good)

    def test_actions_and_fingerprints(self):
        with tempfile.TemporaryDirectory(prefix='r4v-self-') as folder:
            path = os.path.join(folder, 'a')
            seen = [inject_actions.fingerprint(path)]
            for action in (act('write', path, data='x'), act('append', path, data='y'), act('chmod', path, mode=0o600), act('remove', path), act('mkfifo', path)):
                inject_actions.perform(action)
                seen.append(inject_actions.fingerprint(path))
            self.assertEqual(len(set(seen)), 5)
            self.assertEqual(collections.Counter(seen)['absent'], 2)
            with self.assertRaises(ValueError):
                inject_actions.perform({'action': 'unknown'})
