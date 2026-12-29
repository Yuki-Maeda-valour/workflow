"""R4M の比較器自身の検査。`check_integrate_guard.py` が、比較の前に必ず流す。

わざと変えた結果・件数 0・一覧に無い件・印を変えた index・`diff` の 1 組の不足・差し込みの空振りを、合格にしないことを確かめる。
R4V の部品をそのまま使う所(木の写し・起動の記録・差し込みの動作)の検査は、R4V の `selftest.py` にある。
"""
import contextlib
import copy
import dataclasses
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest import mock

import guard_harness as harness
import guard_repos
from guard_harness import INDEX, PROGRAM, Case, Mismatch, Result, Step, act, point

subject = None
HEADER = b'Traceback (most recent call last):\n'
MIDDLE = b'  File "/x/integrate-guard.py", line 1, in main\n    y\n'
ROOT = {b'.': ('dir', 0o755, None)}


def result(**changes):
    value = Result(1, b'{}\n', b'a\n', {**ROOT, b'f': ('file', 0o644, b'x')}, [call(b'status')], [], None)
    return dataclasses.replace(value, **changes)


def call(*words, tool=b'git'):
    return {'tool': tool, 'arg': [tool, *words], 'env': []}


def pair(name):
    return [call(b'diff', b'--text', b'a', b'b', b'--', name), call(b'diff', b'--text', b'c', b'd', b'--', name)]


class CompareTest(unittest.TestCase):
    def refuse(self, step, old, new, before=None, text=None):
        with self.assertRaisesRegex(Mismatch, text or ''):
            harness.compare(step, old, new, old.tree if before is None else before)

    def test_same_passes_and_each_change_is_refused(self):
        step = Step([])
        harness.compare(step, result(), result(), {})
        for changes in (dict(code=0), dict(out=b'x'), dict(err=b'b\n'), dict(tree=ROOT), dict(tree={**ROOT, b'f': ('file', 0o600, b'x')}), dict(tree={**ROOT, b'f': ('file', 0o644, b'y')}), dict(calls=[]),
                        dict(calls=[call(b'log')]), dict(calls=[dict(call(b'status'), env=[b'A=1'])]), dict(log=[{'id': 'a'}]), dict(leftover=b'x'), dict(opened=[{'site': 'read_entry:open', 'subject': 'f'}])):
            self.refuse(step, result(), result(**changes))

    def test_diff_pairs_may_come_in_any_order_but_not_incomplete(self):
        a, b, last = pair(b'a'), pair(b'b'), [call(b'status')]
        step = Step([])
        harness.compare(step, result(calls=a + b + last), result(calls=b + a + last), {})
        for calls in (a + last, a + b[:1] + last, a + b + b + last, [a[0], b[0], a[1], b[1]] + last, a[::-1] + b + last, last + a + b, a + pair(b'c') + last):
            self.refuse(step, result(calls=a + b + last), result(calls=calls))

    def test_secret_names_must_not_be_opened(self):
        opened = [{'site': 'read_entry:open', 'subject': '.env'}]
        harness.compare(Step([]), result(opened=opened), result(opened=opened), {})
        self.refuse(Step([], unopened=('.env',)), result(opened=opened), result(opened=opened), text='開いてはいけない')

    def test_only_the_line_added_by_the_mac_is_ignored(self):
        """2026-11-12 02:41 の決定: Mac の旧 Python が子の環境へ足す 1 行だけを、旧版の控えから外す。"""
        line = lambda value: harness.ADDED + b'=' + value + b'\n'
        note = lambda more=b'', name=b'child-ere', head=b'A=1\n', **kw: result(tree={**ROOT, name: ('file', 0o644, head + more + b'/x\n')}, **kw)
        uid = b'0x%X' % os.getuid()
        good, step = line(uid + b':0x0:0x0'), Step([])
        with mock.patch.object(harness, 'IS_LINUX', False):
            for name in (b'child-precheck', b'child-secret', b'child-ere'):
                harness.compare(step, note(good, name), note(name=name), {})
            harness.compare(step, note(line(uid + b':0x1:0xE')), note(), {})
            harness.compare(step, note(), note(), {})
            harness.compare(step, note(good, given=True), note(good, given=True), {})
            for value in (uid + b':0x0', uid + b':0x0:0x0:0x0', uid + b':0:0', uid + b':0x0:0x0 ', b'0x%X:0x0:0x0' % (os.getuid() + 1), b'0x0%X:0x0:0x0' % os.getuid(), b'%d:0x0:0x0' % os.getuid(), b''):
                self.refuse(step, note(line(value)), note(), text='木')
            for old, new in ((note(good + good), note()), (note(good, given=True), note(given=True)), (note(good, name=b'other'), note(name=b'other')), (note(b'B=2\n'), note()), (note(b'X' + good), note()),
                             (note(good + b'B=2\n'), note()), (note(good, head=b'A=2\n'), note()), (note(good), note(code=0))):
                self.refuse(step, old, new)
            # Rust の控えにもあるときは、外さずに全バイトで比べる。
            harness.compare(step, note(good), note(good), {})
            other = line(uid + b':0x0:0x1')
            for old, new in ((note(), note(good)), (note(good), note(other)), (note(other), note(good)), (note(good), note(good + good)), (note(good + good), note(good)), (note(good + b'B=2\n'), note(b'B=2\n' + good))):
                self.refuse(step, old, new, text='木')
            # 控えごとに決める。片方の控えの Rust の行は、ほかの控えに影響しない。
            pair = lambda ere, secret: result(tree={**note(ere).tree, **note(secret, b'child-secret').tree})
            harness.compare(step, pair(good, good), pair(good, b''), {})
            self.refuse(step, pair(good, b''), pair(b'', good), text='木')
        with mock.patch.object(harness, 'IS_LINUX', True):
            self.refuse(step, note(good), note(), text='木')

    def test_boundary_starts_nothing(self):
        rust = {'exit': 99, 'out': b'', 'err': b'E\n', 'made': []}
        step, good = Step([], check='differ', boundary=True, rust=rust), dict(code=99, out=b'', err=b'E\n', calls=[])
        tree = result().tree
        harness.compare(step, result(), result(**good), tree)
        for changes in (dict(calls=[call(b'status')]), dict(precheck_calls=1), dict(opened=[{'site': 'x', 'subject': 'f'}]), dict(code=1), dict(out=b'x'), dict(err=b'F\n'), dict(tree=ROOT)):
            self.refuse(step, result(), result(**dict(good, **changes)), tree)

    def test_awaiting_asks_to_remove_the_mark(self):
        rust = {'exit': 1, 'out': b'no\n', 'err': b'E\n', 'made': []}
        step, tree = Step([], check='awaiting', rust=rust), result().tree
        old, new = result(code=0, err=b''), result(out=b'no\n', err=b'E\n')
        harness.compare(step, old, new, tree)
        self.refuse(step, old, old, tree, '印')
        for a, b in ((old, result(out=b'no\n', err=b'F\n')), (old, dataclasses.replace(new, code=2)), (old, dataclasses.replace(new, tree=ROOT)), (dataclasses.replace(old, code=1), new), (dataclasses.replace(old, err=b'x'), new)):
            self.refuse(step, a, b, tree)

    def test_tracebacks_are_only_for_the_list(self):
        old, new = HEADER + MIDDLE + b'OSError: a\n', HEADER + b'OSError: a\n'
        harness.compare(Step([], traceback='main'), result(err=old), result(err=new), {})
        self.refuse(Step([]), result(err=old), result(err=new))
        self.refuse(Step([], traceback='other'), result(err=old), result(err=new))
        self.refuse(Step([], traceback='main'), result(err=old), result(err=new.replace(b'a\n', b'b\n')))
        self.refuse(Step([], traceback='main'), result(err=old), result(err=old))

    def test_layout_compares_with_the_usual_legacy(self):
        tree = {**ROOT, INDEX: ('file', 0o644, b'i')}
        step, old, usual = Step([], check='layout', reference=0), result(tree=tree), result(code=0, err=b'', tree=tree)
        harness.compare_layout(step, old, usual, usual, tree)
        for a, b, c in ((usual, usual, usual), (old, old, usual), (old, dataclasses.replace(usual, calls=[]), usual), (old, usual, old), (dataclasses.replace(old, tree={**tree, b'x': ('file', 0o644, b'')}), usual, usual)):
            with self.assertRaises(Mismatch):
                harness.compare_layout(step, a, b, c, tree)

    def test_sigchld_is_fixed(self):
        check, usual = harness.base.check_sigchld, result(sigchld={'git': 'default'})
        ignored, fixed = result(sigchld={'git': 'ignore'}), Step([], sigchld={'old': {'git': 'ignore'}, 'new': {'git': 'default'}})
        check(Step([]), usual, usual)
        check(fixed, ignored, usual)
        for step, old, new in ((Step([]), ignored, usual), (Step([]), usual, ignored), (fixed, usual, usual), (fixed, ignored, ignored)):
            with self.assertRaisesRegex(Mismatch, 'SIGCHLD'):
                check(step, old, new)

    def test_race_kinds(self):
        """時点を決めない SIGINT: 認めた種類だけを通す。"""
        base, step = harness.base, Step([], command='worktree')
        kind = lambda side, value, normal: harness.race_kind(side, value, normal, step)
        normal = result(code=0, err=b'')
        cut = result(code=-2, out=b'', err=HEADER + b'KeyboardInterrupt\n')
        hidden = result(code=1, err=harness.HIDDEN_TEXTS[0])
        self.assertEqual(kind('new', normal, normal), base.FINISHED)
        self.assertEqual([kind('new', cut, normal), kind('new', dataclasses.replace(cut, err=b''), normal)], [base.SIGNALED] * 2)
        self.assertEqual(kind('old', dataclasses.replace(cut, code=1, err=b'KeyboardInterrupt\n'), normal), base.STARTING)
        self.assertEqual(kind('old', dataclasses.replace(normal, err=b'Exception ignored in: <x>\nKeyboardInterrupt: \n'), normal), base.DROPPED)
        self.assertEqual(kind('old', hidden, normal), harness.HIDDEN)
        for side, value in (('new', hidden), ('old', dataclasses.replace(hidden, err=b'other\n')), ('new', dataclasses.replace(cut, tree=ROOT)), ('new', dataclasses.replace(cut, out=b'x')), ('new', dataclasses.replace(cut, code=1)),
                            ('new', dataclasses.replace(cut, code=0)), ('new', dataclasses.replace(cut, err=b'note\n' + cut.err)), ('new', dataclasses.replace(normal, out=b'')), ('old', dataclasses.replace(cut, code=-9))):
            with self.assertRaises(Mismatch, msg=repr((side, value))):
                kind(side, value, normal)

    def test_an_unmeasured_case_never_passes(self):
        with self.assertRaisesRegex(Mismatch, '未測定'):
            harness.check_expectation({'exit': 0}, harness.UNMEASURED, 0, own=True)

    def test_an_unmeasured_case_is_listed(self):
        case = Case('x', 'B', [Step([])], mac={'wanted': harness.UNMEASURED})
        with mock.patch.object(subject.guard_cases, 'cases', lambda: [case, dataclasses.replace(case, name='y', mac=None)]):
            self.assertEqual(subject.unmeasured(), ['x'])


class RunTest(unittest.TestCase):
    """本物の旧版と、まねの Rust(シェルのスクリプト)で、1 件の流れを確かめる。"""

    @classmethod
    def setUpClass(cls):
        cls.folder = harness.temporary_base()
        cls.base = Path(os.path.realpath(cls.folder.name))
        cls.slot = harness.Slot(cls.base, 0, harness.Tools(cls.base), guard_repos.templates())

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

    def run_case(self, step, fixture=None, **kw):
        case, record = Case('x', 'C', [step] if isinstance(step, Step) else step, 'merged', **kw), {}
        harness.run_case(case, self.slot, None, {}, record)
        harness.run_case(case, self.slot, fixture, record)
        return record['x']

    legacy = property(lambda self: f'"{harness.PY}" -B "{harness.LEGACY}" "$@"')
    check = staticmethod(lambda **kw: Step(lambda w: w.check(), command='check', **kw))
    worktree = staticmethod(lambda **kw: Step(lambda w: w.worktree(), command='worktree', **kw))

    def test_legacy_against_itself(self):
        for steps in ([self.check(), self.check()], [self.worktree(), self.worktree()], [Step(lambda w: w.secrets(), program=PROGRAM)]):
            self.assertEqual({item['exit'] for item in self.run_case(steps)}, {0})

    def test_wrapped_and_plain_legacy_agree(self):
        for step in (self.check(), self.worktree(), Step(lambda w: w.secrets(), program=PROGRAM), Step(lambda w: w.check(dir=w.home), command='check')):
            one, two = (self.run_case(dataclasses.replace(step, raw=raw))[0] for raw in (False, True))
            for key in ('exit', 'out', 'err', 'made'):
                self.assertEqual(one[key], two[key])

    def test_wrong_programs_are_refused(self):
        for text, script in (('終了値|標準出力', 'exit 0\n'), ('木', self.legacy + '; code=$?; echo > repo/late; exit $code\n'), ('起動の数が違う', self.legacy + '\nexit $?\n')):
            with self.assertRaisesRegex(Mismatch, text):
                self.run_case(self.check(raw=True, calls=text != '木'), self.fake(script))

    def test_a_changed_index_is_refused(self):
        """時刻の控えだけの違いは通し、印・拡張の違いは拒む。"""
        run = lambda more, step: self.run_case(step, self.fake(f'{self.legacy}; code=$?; {more}; exit $code\n'))
        run('/usr/bin/git -C repo update-index --refresh > /dev/null', self.worktree(raw=True, calls=False))
        for more in ('/usr/bin/git -C repo update-index --assume-unchanged a.txt', '/usr/bin/git -C repo update-index --skip-worktree a.txt', '/usr/bin/git -C repo update-index --split-index', '/usr/bin/git -C repo update-index --chmod=+x a.txt',
                     '/usr/bin/git -C repo update-index --force-remove a.txt', '/usr/bin/git -C repo update-index --untracked-cache --force-untracked-cache'):
            with self.assertRaises(Mismatch, msg=more):
                run(more, self.worktree(raw=True, calls=False))
        # `check` は、index のバイト列が 1 つも変わってはいけない。
        with self.assertRaisesRegex(Mismatch, 'index'):
            run('printf x >> repo/.git/index', self.check(raw=True, calls=False))

    def test_index_reader_agrees_with_git(self):
        self.slot.load('merged')
        work = self.slot.work
        work.git('update-index', '--assume-unchanged', 'a.txt')
        work.git('update-index', '--skip-worktree', 'f.txt')
        _, entries, _ = harness.read_index((work.repo / '.git/index').read_bytes())
        shown = [line.split(b'\t', 1) for line in work.git('ls-files', '--stage', '-v', '-z').split(b'\0') if line]
        self.assertEqual([(name, int(head.split()[1], 8), head.split()[2].decode(), int(head.split()[3])) for head, name in shown], [(entry[3], entry[0], entry[1], entry[2]) for entry in entries])
        marks = {entry[3]: entry[4:] for entry in entries}
        self.assertEqual((marks[b'a.txt'][0], bool(marks[b'f.txt'][1]), marks[b'run.sh']), (True, True, (False, 0)))
        for broken in (b'DIRC' + bytes(20), b'XXXX' + bytes(30), (work.repo / '.git/index').read_bytes()[:-1]):
            with self.assertRaises((Mismatch, ValueError)):
                harness.read_index(broken)

    def test_an_injection_that_never_happens_is_refused(self):
        for spec in (point('run', 'before', 99, act('sigint')), point('no-such-site', 'before', 1, act('sigint')), point('read_entry:open', 'before', 1, act('sigint'), subject='nowhere')):
            with self.assertRaisesRegex(Mismatch, 'ちょうど 1 回'):
                self.run_case(self.worktree(at=[spec]))
        # 片方の版だけで起きた差し込み。
        with self.assertRaisesRegex(Mismatch, 'ちょうど 1 回'):
            self.run_case(self.check(at=lambda w: [point('emit', 'before', 1, act('utime', w.repo, mtime_ns=5))]), self.fake('exec ' + self.legacy + '\n'))

    def test_an_unexpected_legacy_result_is_refused(self):
        case, record = Case('x', 'C', [Step(lambda w: w.check(dir=w.home), command='check')], 'merged'), {}
        harness.run_case(case, self.slot, None, {}, record)
        self.assertEqual((record['x'][0]['type'], record['x'][0]['line']), ('Stop', 126))
        changes = {'line': 1, 'exit': 0, 'type': None, 'err': 'x', 'out': [], 'made': ['x']}
        self.assertEqual((set(record['x'][0]), set(harness.base.PORTABLE)), (set(changes), {'exit', 'type', 'line'}))
        # Mac で照らさない残りの欄(出力と変わった物)は、旧版と Rust の全バイトの比べ(`compare`)が補う(結果の差を認めた `differ` の件を除く)。
        for key in changes if harness.IS_LINUX else harness.base.PORTABLE:
            value, wrong = changes[key], copy.deepcopy(record)
            wrong['x'][0][key] = value
            with self.assertRaisesRegex(Mismatch, '固定の期待と違う'):
                harness.run_case(case, self.slot, None, wrong)
        with self.assertRaisesRegex(Mismatch, '期待の数'):
            harness.run_case(case, self.slot, None, {})

    def like_the_mac(self, case):
        """Mac の形の件を、Linux で同じ結果になる起動に替えた物。

        - `B-sigchld-*`: 旧版が本当の終了値を受け取る起動(無視しない)。
        - `I-cwd-*`: `getcwd` が失敗する起動(今のフォルダを消す)。親の権限の件も、同じフォルダを消して代える。
        - `I-long-output-*`: 1 行がパイプの `st_blksize` に収まる件数(100 個で 2,356 バイト)。
        """
        if case.name.startswith('I-long-output-'):
            return dataclasses.replace(case, setup=lambda w: [w.write(f'repo/many/file-{number:06d}', '') for number in range(100)] and None)
        if case.name.startswith('B-sigchld-'):
            changes = dict(launch=None, sigchld=None)
        else:
            changes = dict(launch=lambda w: {'cwd': str(w.root / 'closed'), 'remove_cwd': True})
        twin = {item.name: item for item in subject.guard_cases.cases()}[case.name.replace('-parent', '')]
        return dataclasses.replace(case, setup=twin.setup, steps=[dataclasses.replace(case.steps[0], **changes)])

    def test_foretold_mac_results(self):
        """Mac だけの期待 19 件(見込み 18 件と、Intel Mac の実測 1 件): Mac をまねた旧版の結果と一致し、違う結果は、両版の結果を出して不合格になる。"""
        cases = [case.on('mac') for case in subject.guard_cases.cases() if case.mac is not None]
        self.assertEqual([sum(case.name.startswith(start) for case in cases) for start in ('B-sigchld-', 'I-cwd-', 'I-long-output-300-pipe-closed', '')], [12, 6, 1, 19])
        if not harness.IS_LINUX:
            return  # Mac では、本物の結果を比較の本体が照らす
        passed = []
        for case in cases:
            harness.run_case(self.like_the_mac(case), self.slot, None, {})
            # まねない起動は Linux の結果になる。見込みに合わせ直さず、不合格になる。
            try:
                harness.run_case(case, self.slot, None, {})
                passed.append(case.name)
            except Mismatch as error:
                self.assertRegex(str(error), '(?s)固定の期待と違う.*旧版: 終了 .*Rust: 終了 ')
            for key, value in case.wanted[0].items():
                with self.assertRaisesRegex(Mismatch, '固定の期待と違う: ' + key):
                    harness.check_expectation({**case.wanted[0], key: 'x'}, case.wanted[0], 0, own=True)
        self.assertEqual(passed, ['B-sigchld-commit-missing'])  # Linux でも Mac でも、同じ文で止まる件
        # 旧版が見込みどおりでも、Rust が違えば不合格になる。
        with self.assertRaisesRegex(Mismatch, '終了値: 旧 1 / Rust 0'):
            harness.run_case(self.like_the_mac([case for case in cases if case.name.startswith('I-cwd-')][-1]), self.slot, self.fake('exit 0\n'), {})

    def test_time_limit(self):
        self.slot.load('merged')
        with self.assertRaisesRegex(Mismatch, '時間切れ'):
            harness.run_side('new', Step(['x'], timeout=1, calls=False), self.slot.work, self.fake('exec sleep 30\n'))

    def test_secret_values_in_output_are_refused(self):
        with self.assertRaisesRegex(Mismatch, '出してはいけない'):
            self.run_case(self.check(), hidden=lambda w: [b'match'])


class TableTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases, cls.items, cls.expected = subject.load_cases('linux'), subject.arguments(), subject.load(subject.EXPECTED)

    def refuse(self, call, *args, text=''):
        with self.assertRaisesRegex(AssertionError, text):
            call(*args)

    def patched(self, name, value):
        """固定の一覧 `name` の中身を `value` に替える。"""
        load = subject.load
        return mock.patch.object(subject, 'load', lambda path: value if path == getattr(subject, name) else load(path))

    def test_requirements(self):
        subject.requirements()
        for changes in (dict(version=(3, 10, 12)), dict(version=(3, 11, 11)), dict(implementation='pypy'), dict(euid=0), dict(yaml_version='6.0.2'), dict(yaml_version='なし')):
            with self.assertRaises(ValueError):
                subject.requirements(**changes)
        for path in ('relative', str(harness.LEGACY.parent)):
            with self.assertRaises(ValueError):
                subject.fixture_path(path)

    def test_counts(self):
        for machine in ('linux', 'mac'):
            subject.check_counts(subject.load_cases(machine), self.items, machine)
        self.refuse(subject.check_counts, self.cases[1:], self.items, 'linux', text='固定の値と違う')
        self.refuse(subject.check_counts, self.cases, self.items[1:], 'linux', text='固定の値と違う')
        self.refuse(subject.check_counts, [], [], 'linux', text='0 件')

    def test_lines_refuse_a_wrong_line_and_a_reached_line(self):
        subject.check_lines(self.cases, self.expected)
        broken = {name: [dict(item, line=1) if item['line'] == 839 else item for item in steps] for name, steps in self.expected.items()}
        self.refuse(subject.check_lines, self.cases, broken, text='839 行')
        name = 'C-match'
        self.refuse(subject.check_lines, self.cases, {**self.expected, name: [dict(self.expected[name][0], line=180)]}, text='180 行')
        table = subject.load(subject.LINES)
        for change in (lambda t: t[harness.LEGACY.name].pop('839'), lambda t: t[PROGRAM].update({'1': {'cases': []}}), lambda t: t[PROGRAM].update({'78': {'unreachable': ''}}), lambda t: t[PROGRAM].update({'216': {'indirect': 'x', 'cases': []}}),
                       lambda t: t[harness.LEGACY.name].update({'110': {'cases': []}}), lambda t: t['other'][PROGRAM].update({'NoSuchError': ['F-profile']})):
            other = copy.deepcopy(table)
            change(other)
            with self.patched('LINES', other):
                self.refuse(subject.check_lines, self.cases, self.expected)

    def test_lists_refuse_extra_and_missing_cases(self):
        subject.check_tracebacks(self.cases)
        self.refuse(subject.check_tracebacks, self.cases + [Case('new', 'D', [Step([], traceback='main')])])
        self.refuse(subject.check_tracebacks, [case for case in self.cases if case.name != 'F-cwd-long'])
        accepted = subject.check_accepted(self.cases, self.expected)
        self.refuse(subject.check_accepted, self.cases + [Case('new', 'D', [Step([], accept='x')])], self.expected)
        name = next(iter(accepted))
        self.refuse(subject.check_accepted, [case for case in self.cases if case.name != name], self.expected)
        self.refuse(subject.check_accepted, self.cases, {**self.expected, name: [dict(item, exit=0) for item in self.expected[name]]})

    def test_a_success_that_the_legacy_refused_is_counted(self):
        old, new = result(code=1), result(code=0)
        count = subject.count_passed
        self.assertEqual(count([('a', 0, old, new), ('b', 0, new, new), ('c', 0, old, old), ('d', 0, new, old)], {'a': 1}, {'a'}), (1, 0))
        self.refuse(count, [('a', 0, old, new)], {}, set(), text='一覧に無い')
        self.refuse(count, [('a', 0, old, old)], {'a': 1}, {'a'}, text='固定の一覧と違う')
        self.refuse(count, [('a', 0, result(code=-2), new)], {}, set(), text='一覧に無い')

    def test_a_refusal_that_the_legacy_accepted_is_counted(self):
        old, new = result(code=0), result(code=1)
        count, cases = subject.count_refused, [Case('a', 'B', [Step([])])]
        self.assertEqual(count([('a', 0, old, new), ('b', 0, old, old), ('c', 0, new, new)], {'a': 'x'}, cases), 1)
        self.refuse(count, [('a', 0, old, new)], {}, cases, text='一覧に無い')
        self.refuse(count, [('a', 0, old, old)], {'a': 'x'}, cases, text='固定の一覧と違う')
        names = set(subject.load(subject.REFUSED))
        self.assertLessEqual(names, {case.name for case in self.cases})
        self.assertLessEqual({case.name for case in self.cases for step in case.steps if step.check == 'awaiting'}, names)
        problems = [('a', '終了値: 旧 20 / Rust 0; x'), ('b', '1 回目: 終了値: 旧 0 / Rust 20'), ('c', '終了値: 旧 1 / Rust 2'), ('d', '標準出力: x')]
        self.assertEqual(subject.one_sided(problems), (1, 1))

    def test_nesting_edges(self):
        edges = subject.guard_edges
        cases = edges.cases()
        self.assertEqual(len(cases), len(edges.ENTRIES) * len(edges.SHAPES) * 2 + len(edges.NOT_READ))
        case = next(case for case in cases if case[0] == 'K-component-current-dashes-at')
        with tempfile.TemporaryDirectory(prefix='r4m-self-') as folder:
            fake = Path(folder) / 'fake'
            fake.write_text('#!/bin/sh\nexit 20\n')
            fake.chmod(0o755)
            room = edges.Room(Path(folder) / 'k', fake)
            self.assertIn('終了値: 旧 0 / Rust 20', edges.run_case(case, room))
            self.assertIn('固定の期待と違う', edges.run_case((*case[:3], case[3] + 1, 'ok'), room))
            self.assertIn('固定の期待と違う', edges.run_case((*case[:4], 'unreadable'), room))
            room.fixture = None
            self.assertIsNone(edges.run_case(case, room))

    def test_mac_list(self):
        names, cases = subject.load(subject.MAC_CASES), subject.load_cases('mac')
        subject.check_mac_cases(cases, self.items)
        for broken in (names + ['none'], names + names[:1], [name for name in names if not name.startswith('J-')], [name for name in names if name != 'B-sigchld-worktree'], names + ['I-cwd-removed-check']):
            with self.patched('MAC_CASES', broken):
                self.refuse(subject.check_mac_cases, cases, self.items)
        self.assertTrue(subject.in_part('x', None) and subject.in_part('C-match', 'mac') and not subject.in_part('x', 'mac'))
        # Mac だけの期待は、見込みを固定してある。期待の決まっていない件は無い。
        self.assertEqual(subject.unmeasured(), [])
        self.assertTrue(all(set(case.wanted[0]) == {'exit', 'out', 'err', 'type', 'line', 'made'} for case in cases if case.mac is not None))
        self.assertFalse([case.name for case in self.cases if case.wanted])
        self.assertEqual({case.name for case in self.cases for step in case.steps if step.check == 'awaiting'} & {case.name for case in cases for step in case.steps if step.check == 'awaiting'}, set())

    def test_not_run_is_only_for_the_mac(self):
        subject.check_not_run([], [])
        self.refuse(subject.check_not_run, [('odd', 'x')], [Case('odd', 'C', [Step([])], odd_names=harness.IS_LINUX)])

    def test_choice_of_cases(self):
        self.assertTrue(subject.chosen('BC', None, 'C', 'C-mini') and subject.chosen('C', ['x', 'min'], 'C', 'C-mini-two') and subject.chosen('C', ['=C-mini'], 'C', 'C-mini'))
        for groups, names, name in (('B', None, 'C-mini'), ('C', ['=C-mini'], 'C-mini-two'), ('C', ['x'], 'C-mini')):
            self.assertFalse(subject.chosen(groups, names, 'C', name))
        with tempfile.TemporaryDirectory(prefix='r4m-self-') as folder, mock.patch.object(subject, 'EXPECTED', Path(folder) / 'expected.json'):
            with self.assertRaisesRegex(ValueError, '0 件'):
                subject.write_expected(self.cases, 1, ['=none'], 'C', time.monotonic() + 60)
            self.assertFalse(subject.EXPECTED.exists())

    def test_arguments_refuse_a_changed_result(self):
        with tempfile.TemporaryDirectory(prefix='r4m-self-') as folder:
            fake = Path(folder) / 'fake'
            fake.write_text(f'#!/bin/sh\nexec "{harness.PY}" -B "{harness.LEGACY}" "$@"\n')
            fake.chmod(0o755)
            item = ('A-x', harness.LEGACY.name, ['check', '-h'], '70', False)
            wanted, = subject.legacy_batch([item], False)
            self.assertIsNone(subject.run_argument(item, wanted, fake))
            for changes in (dict(exit=2), dict(out='x'), dict(err='x')):
                self.assertIsNotNone(subject.run_argument(item, dict(wanted, **changes), fake))
            fake.write_text('#!/bin/sh\nexit 1\n')
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(len(subject.run_arguments([item], fake, 1, time.monotonic() + 60)[1]), 1)
                self.refuse(subject.run_arguments, [item], fake, 1, time.monotonic() - 1, text='内側の上限')

    def test_inner_limit_shows_what_is_running(self):
        case = lambda name: Case(name, 'C', [Step(lambda w: w.check(), command='check', stub='exec sleep 2\n')], 'merged')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.refuse(lambda: subject.run_all([case('C-one'), case('C-two')], None, 1, time.monotonic() - 1, expected={}), text='内側の上限')
        self.assertIn('R4M: 上限に当たった。終わった件 0/2', out.getvalue())

    def test_a_difference_stops_the_pass(self):
        """1 件でも不一致があれば、合格を出さない。"""
        with tempfile.TemporaryDirectory(prefix='r4m-self-') as folder:
            fake = Path(folder) / 'fake'
            fake.write_text('#!/bin/sh\nexit 1\n')
            fake.chmod(0o755)
            done = subprocess.run([harness.PY, '-B', str(subject.HERE / 'check_integrate_guard.py'), '--fixture', str(fake), '--only', '=C-match'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(done.returncode, 1)
        self.assertIn('不一致 1 件', done.stdout.decode())
        self.assertNotIn('合格\n', done.stdout.decode())

    def test_expected_file_has_no_path_of_this_machine(self):
        text = json.dumps(self.expected, ensure_ascii=False)
        for word in (os.path.expanduser('~'), str(harness.base.ROOT), '/tmp/r4m-'):
            self.assertNotIn(word, text)
