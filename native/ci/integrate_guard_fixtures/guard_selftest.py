"""R4M の比較器自身の検査。`check_integrate_guard.py` が、比較の前に必ず流す。

わざと変えた結果・件数 0・一覧に無い件・印を変えた index・`diff` の 1 組の不足・差し込みの空振りを、合格にしないことを確かめる。
R4V の部品をそのまま使う所(木の写し・起動の記録・差し込みの動作)の検査は、R4V の `selftest.py` にある。
"""
import contextlib
import copy
import dataclasses
import hashlib
import io
import json
import os
from pathlib import Path
import signal
import struct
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
UNMEASURED = []  # Mac の期待がまだ無い件。今は無い


def result(**changes):
    value = Result(1, b'{}\n', b'a\n', {**ROOT, b'f': ('file', 0o644, b'x')}, [call(b'status')], [], None)
    return dataclasses.replace(value, **changes)


def call(*words, tool=b'git'):
    return {'tool': tool, 'arg': [tool, *words], 'env': []}


def index_of(*names):
    """中身の無い項目だけの index(版 2)。"""
    data = b'DIRC' + struct.pack('>II', 2, len(names))
    for name in names:
        row = bytes(24) + struct.pack('>I', 0o100644) + bytes(32) + struct.pack('>H', len(name)) + name
        data += row + bytes(8 - len(row) % 8)
    return data + hashlib.sha1(data).digest()


EMPTY = index_of()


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

    def test_a_different_origin_child_is_refused(self):
        """origin の確かめの子が起動した git の、引数・環境・数・順の違い。"""
        by = lambda *words, tool=b'git': {**call(*words, tool=tool), 'by': harness.ORIGIN.encode()}
        items = [call(b'config'), by(b'remote'), by(b'remote', b'get-url'), by(b'-G', b'x', tool=b'ssh'), call(b'fetch')]
        step = Step([], command='merge')
        tree = {**ROOT, INDEX: ('file', 0o644, EMPTY)}
        harness.compare(step, result(calls=items, tree=tree), result(calls=list(items), tree=tree), tree)
        for calls in (items[:2] + items[3:], [*items[:2], by(b'remote', b'get-url', b'--push'), *items[3:]], [items[0], items[2], items[1], *items[3:]], items[:3] + items[4:], [items[0], call(b'remote'), *items[2:]],
                      [*items[:3], by(b'-G', b'y', tool=b'ssh'), items[4]], [items[0], dict(items[1], env=[b'A=1']), *items[2:]], [*items, items[1]]):
            self.refuse(step, result(calls=items, tree=tree), result(calls=calls, tree=tree), tree)

    def test_a_fetch_without_the_origin_child_is_refused(self):
        by, fetch, step = {**call(b'remote'), 'by': harness.ORIGIN.encode()}, call(b'-C', b'/x', b'fetch'), Step([], command='merge')
        harness.check_origin(step, [by] * harness.ORIGIN_CALLS + [fetch], 'new')
        harness.check_origin(step, [by], 'new')
        harness.check_origin(dataclasses.replace(step, origin_stub='exit 0\n'), [fetch], 'new')
        for calls in ([fetch], [by] * (harness.ORIGIN_CALLS - 1) + [fetch]):
            with self.assertRaisesRegex(Mismatch, '起動が足りない'):
                harness.check_origin(step, calls, 'new')

    def test_the_left_index_and_files_are_fixed(self):
        """結果の差を認めた件でも、両版の残った index と、Rust が変えた物を、固定の期待と照らす。"""
        plain = {**ROOT, INDEX: ('file', 0o644, EMPTY), b'repo/a': ('file', 0o644, b'x')}
        moved = {**plain, INDEX: ('file', 0o644, index_of(b'a'))}
        rust = {'exit': 1, 'out': b'', 'err': b'E\n', 'made': [os.fsdecode(INDEX), 'repo/.git/objects/<object>']}
        step = Step([], command='commit', check='differ', rust=rust, rows={'old': {}, 'new': {'a': [0]}})
        added = {**moved, b'repo/.git/objects/' + b'a' * 2 + b'/' + b'b' * 38: ('file', 0o444, b'o')}
        old, new = result(code=0, tree=plain), result(code=1, out=b'', err=b'E\n', tree=added)
        harness.compare(step, old, new, plain)
        for one, two, text in ((dataclasses.replace(old, tree=moved), new, 'index'), (old, dataclasses.replace(new, tree={**added, INDEX: plain[INDEX]}), 'index'), (old, dataclasses.replace(new, tree=moved), '変えたファイル'),
                               (old, dataclasses.replace(new, tree={**added, b'repo/a': ('file', 0o644, b'y')}), '変えたファイル')):
            self.refuse(step, one, two, plain, text)

    def test_a_missing_tool_may_leave_only_what_was_fetched(self):
        index = {INDEX: ('file', 0o644, EMPTY)}
        tree = {**ROOT, **index}
        fetched = {**tree, b'repo/.git/objects/aa': ('dir', 0o755, None), b'repo/.git/refs/remotes/origin/main': ('file', 0o644, b'1')}
        usual = result(code=0, err=b'', tree=fetched)
        step = Step([], command='merge', check='layout', reference=0)
        harness.compare_layout(step, result(tree=fetched), usual, usual, tree)
        for name in (b'repo/.git/MERGE_HEAD', b'repo/.git/refs/heads/task/x', b'repo/.git/logs/HEAD', b'repo/.git/ORIG_HEAD', b'repo/new'):
            with self.assertRaisesRegex(Mismatch, '何も変えずに'):
                harness.compare_layout(step, result(tree={**fetched, name: ('file', 0o644, b'1')}), usual, usual, tree)
        with self.assertRaisesRegex(Mismatch, '何も変えずに'):
            harness.compare_layout(dataclasses.replace(step, command='commit'), result(tree=fetched), usual, usual, tree)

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

    def test_the_boundary_exit_never_passes(self):
        """終了 99 は、両版で同じでも、固定の期待に書いてあっても、不合格になる。"""
        rust = {'exit': 99, 'out': b'', 'err': b'E\n', 'made': []}
        for step, old in ((Step([]), 99), (Step([], check='differ', rust=rust), 1), (Step([], check='awaiting', rust=rust), 0)):
            self.refuse(step, result(code=old), result(code=99, out=b'', err=b'E\n'), text='99')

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

    def run_writer(self, step, template, fixture=None, record=None):
        record = {} if record is None else record
        case = Case('x', 'M', [step], template)
        if not record:
            harness.run_case(case, self.slot, None, {}, record)
        harness.run_case(case, self.slot, fixture, record)
        return record['x'][0]

    def test_a_changed_state_after_a_merge_is_refused(self):
        """MERGE_HEAD・参照・参照の記録・object・途中の状態のファイル・index の 1 つでも違えば、不合格になる。"""
        step = Step(lambda w: w.merge(), command='merge', raw=True, calls=False)
        record = {}
        run = lambda more: self.run_writer(step, 'conflict', self.fake(f'{self.legacy}; code=$?; {more}; exit $code\n'), record)
        self.assertEqual(run(':')['exit'], 3)
        git = '/usr/bin/git -C repo'
        for more in ('rm repo/.git/MERGE_HEAD', 'echo >> repo/.git/MERGE_HEAD', 'echo x >> repo/.git/MERGE_MSG', 'rm repo/.git/MERGE_MODE', f'{git} update-ref refs/heads/new HEAD', 'echo x >> repo/.git/logs/HEAD', 'rm repo/.git/ORIG_HEAD',
                     f'echo late | {git} hash-object -w --stdin > /dev/null', f'{git} update-index --force-remove f.txt', ': > repo/.git/index.lock', 'echo x >> repo/f.txt', f'{git} update-ref refs/remotes/origin/main HEAD'):
            with self.assertRaisesRegex(Mismatch, '木|index', msg=more):
                run(more)

    def test_a_stop_that_misses_its_moment_is_refused(self):
        stop = harness.Stop(' merge -s ort --no-ff ', 'after', 'exit', 1, True, status=1)
        step = lambda **changes: Step(lambda w: w.merge(), command='merge', stops=(dataclasses.replace(stop, **changes),))
        self.assertEqual(self.run_writer(step(), 'conflict')['exit'], 3)
        for changes in (dict(words=' no-such-word '), dict(n=2), dict(merging=False), dict(tip='base'), dict(status=0), dict(when='before'), dict(status=None)):
            with self.assertRaisesRegex(Mismatch, '狙いの時点に届いていない', msg=changes):
                self.run_writer(step(**changes), 'conflict')

    def test_a_child_signal_that_misses_the_precheck_is_refused(self):
        """事前検査の子だけへ送る信号は、届かない・2 回目が無い・ほかの子へ届いた・起動の前と 1 バイトでも違う・Linux でない、のどれでも不合格になる。"""
        step = lambda words=' rev-parse ', n=1, number=signal.SIGINT, **kw: Step(lambda w: w.merge(), command='merge', child_signal=(words, n, number), **{'untouched': True, **kw})
        # Linux の外では、送り先を選べないので、起動の前に断る。
        with mock.patch.object(harness, 'IS_LINUX', False), self.assertRaisesRegex(Mismatch, 'Linux だけで使う'):
            self.run_writer(step(), 'merge')
        if not harness.IS_LINUX:
            return
        for n in (1, 2):
            self.assertEqual(self.run_writer(step(n=n), 'merge')['exit'], 1)
        # 信号 0 は何も届けない。本体は最後まで進むので、中継が結果を変えないことも確かめる。
        plain = self.run_writer(Step(lambda w: w.merge(), command='merge'), 'merge')
        self.assertEqual(self.run_writer(step(number=0, untouched=False), 'merge'), plain)
        self.assertEqual(plain['exit'], 0)
        for missed in (step(' no-such-word '), step(n=99), step(' remote get-url ', untouched=False)):
            with self.assertRaisesRegex(Mismatch, 'old: 信号が、事前検査の子へ 1 回だけ届いていない', msg=missed):
                self.run_writer(missed, 'merge')
        with self.assertRaisesRegex(Mismatch, 'old: 起動の前のバイト列のまま残っていない'):
            self.run_writer(step(number=0), 'merge')
        self.slot.load('merge')
        with self.assertRaisesRegex(Mismatch, 'new: 信号が、事前検査の子へ 1 回だけ届いていない'):
            harness.run_side('new', step(), self.slot.work, self.fake('exit 1\n'))

    def test_a_rule_that_misses_its_count_is_refused(self):
        """包みの規則は、狙いの回数に届かなければ、両版が同じ結果でも不合格になる。"""
        rule = subject.guard_cases.rule
        step = lambda *rules: Step(lambda w: w.merge(), command='merge', rules=list(rules))
        self.assertEqual(self.run_writer(step(rule('git', 1, ' config ', 'exit', '128')), 'merge')['exit'], 1)
        for missed in (rule('git', 1, ' no-such-word ', 'exit', '1'), rule('git', 99, ' config ', 'exit', '1'), rule('grep', 99, '', 'exit', '1')):
            with self.assertRaisesRegex(Mismatch, 'old: 包みの規則が、狙いの回数に届いていない', msg=missed):
                self.run_writer(step(missed), 'merge')
        self.slot.load('merge')
        with self.assertRaisesRegex(Mismatch, 'new: 包みの規則が、狙いの回数に届いていない'):
            harness.run_side('new', step(rule('git', 1, ' config ', 'exit', '1')), self.slot.work, self.fake('exit 0\n'))

    def test_the_origin_child_is_recorded(self):
        self.slot.load('merge')
        remote = harness.run_side('old', Step(lambda w: w.merge(), command='merge'), self.slot.work, None)
        asked = [item for item in remote.calls if item.get('by') == harness.ORIGIN.encode()]
        self.assertEqual((remote.code, remote.origins, len(asked)), (0, len(asked), len(asked)))
        self.assertGreaterEqual(len(asked), harness.ORIGIN_CALLS)

    def test_the_relay_changes_nothing(self):
        """中継を通した先の信号の扱い・止めている信号・環境が、直に起動したときと同じ。"""
        with tempfile.TemporaryDirectory(prefix='r4m-self-') as folder:
            show, relay = Path(folder) / 'show', Path(folder) / 'git'
            self.slot.tools.compile(harness.HERE / 'guard_relay.c', show, 'x', '', '-DSHOW')
            self.slot.tools.compile(harness.HERE / 'guard_relay.c', relay, str(show), '')
            spec = Path(folder) / 'spec'
            spec.write_text(harness.relay_lines(Step([])), encoding='utf-8')
            env = {'A': '1', 'R4M_RELAY': str(spec), 'R4M_RELAY_MAIN': str(os.getpid()), 'LC_ALL': 'C'}

            def change():
                signal.signal(signal.SIGINT, signal.SIG_IGN)
                signal.signal(signal.SIGCHLD, signal.SIG_IGN)
                signal.pthread_sigmask(signal.SIG_BLOCK, [signal.SIGTERM])
            for prepare in (None, change):
                one, two = (subprocess.run([str(path), 'status'], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, preexec_fn=prepare, check=True).stdout for path in (show, relay))
                self.assertEqual(one, two)
                self.assertIn(b'2 ignore 0\n' if prepare else b'2 default 0\n', one)
                self.assertIn(b'\nA=1\n', one)

    def test_an_unexpected_legacy_result_is_refused(self):
        case, record = Case('x', 'C', [Step(lambda w: w.check(dir=w.home), command='check')], 'merged'), {}
        harness.run_case(case, self.slot, None, {}, record)
        self.assertEqual((record['x'][0]['type'], record['x'][0]['line']), ('Stop', 189))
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
        """Mac だけの期待 37 件(流す前に固定した 36 件と、実測の後に足した 1 件): Mac をまねた旧版の結果と一致し、違う結果は、両版の結果を出して不合格になる。

        未測定の件があれば、期待がまだ無いので、ここでは数えない(`test_mac_list` が、一覧を固定する)。"""
        waiting = set(subject.unmeasured())
        cases = [case.on('mac') for case in subject.guard_cases.cases() if case.mac is not None and case.name not in waiting]
        self.assertEqual([sum(case.name.startswith(start) for case in cases) for start in ('B-sigchld-', 'I-cwd-', 'I-long-output-300-pipe-closed', '')], [24, 12, 1, 37])
        if not harness.IS_LINUX:
            return  # Mac では、本物の結果を比較の本体が照らす
        passed = []
        for case in cases:
            harness.run_case(self.like_the_mac(case), self.slot, None, {})
            # まねない起動は Linux の結果になる。期待に合わせ直さず、不合格になる。
            try:
                harness.run_case(case, self.slot, None, {})
                passed.append(case.name)
            except Mismatch as error:
                self.assertRegex(str(error), '(?s)固定の期待と違う.*旧版: 終了 .*Rust: 終了 ')
            for key, value in case.wanted[0].items():
                with self.assertRaisesRegex(Mismatch, '固定の期待と違う: ' + key):
                    harness.check_expectation({**case.wanted[0], key: 'x'}, case.wanted[0], 0, own=True)
        self.assertEqual(passed, ['B-sigchld-commit-missing', 'B-sigchld-stage-resolved', 'B-sigchld-commit'])  # Linux でも Mac でも、同じ結果になる件
        # 旧版が期待どおりでも、Rust が違えば不合格になる。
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
        broken = {name: [dict(item, line=1) if item['line'] == 923 else item for item in steps] for name, steps in self.expected.items()}
        self.refuse(subject.check_lines, self.cases, broken, text='923 行')
        # 到達できないと書いた行に、場面が届いた。
        name = next(case.name for case in self.cases if case.steps[0].program and len(self.expected[case.name]) == 1)
        self.refuse(subject.check_lines, self.cases, {**self.expected, name: [dict(self.expected[name][0], line=78)]}, text='78 行')
        table = subject.load(subject.LINES)
        for change in (lambda t: t[harness.LEGACY.name].pop('923'), lambda t: t[PROGRAM].update({'1': {'cases': []}}), lambda t: t[PROGRAM].update({'78': {'unreachable': ''}}), lambda t: t[PROGRAM].update({'216': {'indirect': 'x', 'cases': []}}),
                       lambda t: t[harness.LEGACY.name].update({'110': {'cases': []}}), lambda t: t[harness.LEGACY.name].update({'110': {'unreachable': 'x'}}), lambda t: t['other'][PROGRAM].update({'NoSuchError': ['F-profile']})):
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
        # 部品の修正待ちの件は、今は 0 件(#593 は直った)。Mac の側は test_mac_list が見る。印を足すときは、ここも直す。
        self.assertEqual([case.name for case in self.cases for step in case.steps if step.check == 'awaiting'], [])
        self.assertFalse([name for name, reason in subject.load(subject.REFUSED).items() if '修正待ち' in reason])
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
        # Mac だけの期待は、固定してある。
        waiting = subject.unmeasured()
        self.assertEqual(waiting, UNMEASURED)
        self.assertLessEqual(set(waiting), set(names))
        self.assertTrue(all(set(case.wanted[0]) == {'exit', 'out', 'err', 'type', 'line', 'made'} for case in cases if case.mac is not None and case.name not in waiting))
        self.assertFalse([case.name for case in self.cases if case.wanted])
        self.assertEqual([case.name for case in cases for step in case.steps if step.check == 'awaiting'], [])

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
