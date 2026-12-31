#!/usr/bin/env python3
"""R4X-5 の比較器(check_review_agent_run.py)の自己検査。Rust も旧版も起動しない。比べ方の誤りで比較器が不合格になることと、
件の一覧・期待のファイル・分けた組のまとめ方を確かめる。

    python3 -B -m unittest discover -s native/ci -p 'test_review_agent_run.py'
"""
import contextlib
import copy
import dataclasses
import io
import json
import locale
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
import check_review_agent_run as check  # noqa: E402
import agent_mutations as shared  # noqa: E402
import review_agent_mutations as mutations  # noqa: E402

base, run, rev = check.base, check.run, check.rev
LOG = base.FIRST_LOG
LEAD = base.LOG_LEAD
MAIN, TIMEOUT_PID, RUNNER_PID, JQ_PID = 100, 200, 300, 400
ANSWER = b'{"verdict": "APPROVED"}\n'


def case(**kw):
    values = dict(group='g', label='l', args=list(check.VALID), env={'LC_ALL': 'C'})
    values.update(kw)
    return check.ReviewCase(**values)


def record(**kw):
    values = {'point': b'run', 'argv': [b'codex', b'exec', b'--sandbox', b'read-only', b'hello'], 'env': [b'HOME=/h', b'LC_ALL=C'], 'cwd': b'/w',
              'fds': [b'0 char r /dev/null', b'1 file w /s/raw.txt'], 'sigs': b'ignored: blocked:', 'pid': b'%d' % RUNNER_PID, 'ppid': b'%d' % TIMEOUT_PID,
              'pgid': b'%d' % TIMEOUT_PID, 'sid': b'%d' % MAIN, 'at': b'10000000000', 'index': b'1'}
    return {**values, **kw}


def tool(point, pid=TIMEOUT_PID, **kw):
    values = {'point': point, 'argv': [point], 'env': [b'HOME=/h'], 'cwd': b'/w', 'pid': b'%d' % pid, 'ppid': b'%d' % MAIN, 'fd0': b'file', 'fd1': b'file',
              'fd2': b'file', 'ignored': b'0', 'blocked': b'0', 'fds': []}
    return {**values, **kw}


def launched(**kw):
    """ランナーと timeout の 1 組の記録に、ほかの道具を足したもの。"""
    return {'codex': [record()], 'timeout': [tool(b'timeout')], **kw}


def side(c=None, legacy=True, code=0, stdout=ANSWER, stderr=b'', log=b'log\n', left=(), records=None, waits=(), marks=(), files=None):
    """作った観測の値の 1 つの側。"""
    c = c or case()
    found = check.Run(c, legacy, None if legacy else [])
    found.legacy, found.given = legacy, [b'HOME=/h', b'LC_ALL=C']
    found.launched, found.exited, found.left, found.wait_lines = 9.0, 11.0, list(left), list(waits)
    found.step = len(c.plan)
    found.marks = {(kind, stage): None for kind in ('ready', 'term', 'bye', 'killed') for stage in ('help', 'subhelp', 'probe', 'run')}
    records = launched() if records is None else records
    if legacy:      # 旧版だけが起動する、スキーマを読む `cat`
        records = {**records, 'cat': [tool(b'schema-cat', 90, argv=[b'cat']), *records.get('cat', [])]}
    found.runners = dict(enumerate(records.get('codex', []), 1))
    found.known = {RUNNER_PID: ('codex:run', None)}
    first = {'work': ('directory', 0o755, None)}
    tree = {**first, LOG: ('file', 0o644, log), **(files or {})}
    pids = tuple(int(r['pid']) for items in records.values() for r in items)
    return base.Side(code, stdout, stderr, tree, records, list(marks), MAIN, False, first, False, (9, 11), (None, None), None, pids, found)


class Base(unittest.TestCase):
    def setUp(self):
        base.BACK = base.Back(bash={}, libc={})
        self.addCleanup(setattr, base, 'BACK', None)
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.use(case())

    def use(self, c):
        check.CURRENT = c
        self.addCleanup(setattr, check, 'CURRENT', None)
        return c

    def compare(self, old, rust, c=None):
        return base.compare_sides(self.use(c or case()), self.root, old, rust, None, check.compare_tools)

    def assertFound(self, problems, word):
        self.assertTrue(any(word in item for item in problems), (word, problems))


class CompareTest(Base):
    def test_equal_sides_have_no_problem(self):
        self.assertEqual(self.compare(side(), side(legacy=False)), [])

    def test_every_difference_is_found(self):
        for label, kw in {'終了値': {'code': 8}, 'stdout': {'stdout': b'{"verdict": "APPROVEE"}\n'}, 'stderr': {'stderr': b'x\n'}, 'ログが 1 バイト違う': {'log': b'loh\n'},
                          '残るファイル': {'files': {'tmp/x': ('file', 0o644, b'')}}, '5 秒の待ち': {'waits': [(5, 1)]}, '残った子': {'left': ['孫:setsid']}}.items():
            self.assertTrue(self.compare(side(), side(legacy=False, **kw)), label)
        one, two = ['孫:setsid'], ['孫:setsid', '孫:setsid']
        self.assertFound(self.compare(side(left=one), side(legacy=False, left=two)), '残ったプロセス')

    def test_runner_differences_are_found(self):
        good = record()
        for label, kw in {'本文が 1 バイト違う': {'argv': [*good['argv'][:-1], b'hellp']}, '読み取り専用の値が違う': {'argv': [*good['argv'][:3], b'workspace-write', b'hello']},
                          '読み取り専用のフラグが落ちる': {'argv': [*good['argv'][:2], b'hello']}, '-- が落ちる': {'argv': [*good['argv'], b'--']}, 'fd 7 が渡る': {'fds': [*good['fds'], b'7 file w /w/x']},
                          '環境が増える': {'env': [*good['env'], b'x=y']}, 'timeout を通らない': {'ppid': b'%d' % MAIN}}.items():
            self.assertFound(self.compare(side(), side(legacy=False, records=launched(codex=[record(**kw)]))), 'ランナー')
            self.assertTrue(label)
        self.assertFound(self.compare(side(), side(legacy=False, records=launched(codex=[]))), 'ランナー の起動の回数')

    def test_tools_that_rust_must_not_launch_are_found(self):
        for name in check.NEVER:
            records = launched(**{name: [tool(name.encode(), 500)]})
            self.assertFound(self.compare(side(records=copy.deepcopy(records)), side(legacy=False, records=records)), f'Rust が {name} を起動した')
        for name in ('mktemp', 'rm'):
            records = launched(**{name: [tool(name.encode(), 500)]})
            self.assertFound(self.compare(side(records=copy.deepcopy(records)), side(legacy=False, records=records)), f'Rust が {name} を起動した')

    def test_the_mark_of_python_is_found(self):
        (self.root / 'stop').mkdir()
        (self.root / 'stop/python3-launched').write_text('')
        self.assertFound(self.compare(side(), side(legacy=False)), 'python3 が起動された印')

    def test_jq_differences_are_found(self):
        c = case(python=None)

        def with_jq(*items, legacy=False, **kw):
            return side(c, legacy, records=launched(jq=[tool(b'jq', JQ_PID + n, argv=[b'jq', *argv], **kw) for n, argv in enumerate(items)]))
        good = with_jq([b'-s', b'x'], [b'-r', b'y'], legacy=True)
        self.assertEqual(self.compare(good, with_jq([b'-s', b'x'], [b'-r', b'y']), c), [])
        self.assertFound(self.compare(good, with_jq([b'-s', b'z'], [b'-r', b'y']), c), '1 回目の jq の argv')
        self.assertFound(self.compare(good, with_jq([b'-r', b'y'], [b'-s', b'x']), c), '1 回目の jq の argv')
        self.assertFound(self.compare(good, with_jq([b'-s', b'x']), c), 'jq の起動の回数')
        self.assertFound(self.compare(good, with_jq([b'-s', b'x'], [b'-r', b'y'], fd0=b'char'), c), 'jq の fd0')
        self.assertFound(self.compare(good, with_jq([b'-s', b'x'], [b'-r', b'y'], ppid=b'1'), c), 'jq の parent')
        self.assertFound(self.compare(good, with_jq([b'-s', b'x'], [b'-r', b'y'], fds=[b'7 file w /x']), c), 'jq の fds')

    def test_a_missing_launch_record_is_a_plain_problem(self):
        self.assertFound(run.differences('x', {}, tool(b'grep')), '片方に同じ起動が無い')


class NormalizeTest(Base):
    TRACE = (b'Traceback (most recent call last):\n  File "<stdin>", line 68, in <module>\n    x\n%s: words\n')

    def test_the_library_path_becomes_a_fixed_name(self):
        text = f'  File "{check.LIBRARY}/json/decoder.py", line 337, in decode\n'.encode()
        self.assertEqual(base.normalize_old(text), b'  File "json/decoder.py", line 337, in decode\n')

    def test_only_the_admitted_texts_are_dropped(self):
        write, read = self.TRACE % b'PermissionError', self.TRACE % b'RecursionError'
        self.assertEqual(base.normalize_old(write + read), write + read, '印の無い件では何も外さない')
        self.use(case(trace='書き込み'))
        self.assertEqual(base.normalize_old(b'a\n' + write + read + b'z\n'), b'a\n' + read + b'z\n')
        self.use(case(trace='中断'))
        aborted = 'ERROR [aborted] x\n'.encode()
        self.assertEqual(base.normalize_old(b'a\n' + read + b'Terminated\n' + aborted), b'a\n' + aborted)
        self.assertEqual(base.normalize_old(b'Terminated\n'), b'Terminated\n', '中止の行の前だけを外す')


class RunCaseTest(Base):
    def run_case(self, c, make):
        calls = []

        def one(now_case, root, legacy, left=None):
            calls.append((now_case, legacy))
            check.CURRENT = now_case
            return make(now_case, legacy)
        with mock.patch.object(run, 'one_side', one), mock.patch.object(run, 'fixed_entry', lambda *_: 'x'), \
                mock.patch.object(check, 'flow_side', lambda now_case, root, legacy, left=None, forced=False: one(now_case, root, 'forced' if forced else legacy)):
            return check.run_case(c, self.root / 'case'), calls

    def test_late_runs_never_pass(self):
        c = case(deadline='run', ladder=(3, 6, 12))
        result, calls = self.run_case(c, lambda now_case, legacy: side(now_case, bool(legacy), code=9, stdout=b''))
        self.assertTrue(result.problems)
        self.assertEqual((result.late, [now_case.limit for now_case, _ in calls]), (3, [3, 6, 12]))

    def test_output_with_a_stopped_end_is_found(self):
        result, _ = self.run_case(case(), lambda now_case, legacy: side(now_case, bool(legacy), code=10))
        self.assertFound(result.problems, 'なのに stdout が空でない')
        result, _ = self.run_case(case(), lambda now_case, legacy: side(now_case, bool(legacy), code=10, stdout=b''))
        self.assertEqual(result.problems, [])
        done = '**結果**: OK(正規化済み)\n'.encode()
        result, _ = self.run_case(case(), lambda now_case, legacy: side(now_case, bool(legacy), code=143, log=LEAD + done))
        self.assertEqual(result.problems, [], '最後の出力の後の信号')

    def test_the_old_script_must_end_as_the_case_aims(self):
        result, _ = self.run_case(case(code=0), lambda now_case, legacy: side(now_case, bool(legacy), code=8, stdout=b''))
        self.assertFound(result.problems, 'ケースの狙った 0 でない')

    def test_the_forced_utf8_side_is_used_only_with_a_proper_own_end(self):
        c = case(utf8=True)
        python = launched(python3=[tool(b'normalize', 500)])
        own = {'code': 10, 'stdout': b'', 'stderr': b'ERROR [parse-failed] x\n'}

        def make(kw):
            return lambda now_case, legacy: side(now_case, bool(legacy), records=python if legacy else None, **(kw if legacy is True else {}))
        result, calls = self.run_case(c, make(own))
        self.assertEqual((result.problems, result.utf8, result.split), ([], True, True))
        self.assertEqual([legacy for _, legacy in calls], [True, 'forced', False])
        result, _ = self.run_case(c, make({}))
        self.assertEqual((result.problems, result.utf8, result.split), ([], True, False))
        result, _ = self.run_case(c, make({'stdout': b'other\n'}))
        self.assertFound(result.problems, '件の環境のままの旧版が')

    def test_a_broken_python_must_stop_only_the_old_script(self):
        c = case(python='終了値1')

        def make(broken):
            def one(now_case, legacy):
                return broken if legacy and now_case.python != 'real' else side(now_case, bool(legacy))
            return one
        stopped = side(c, code=10, stdout=b'', stderr=check.BROKEN_TEXTS['終了値1'])
        result, calls = self.run_case(c, make(stopped))
        self.assertEqual((result.problems, len(calls)), ([], 3))
        result, _ = self.run_case(c, make(side(c)))
        self.assertFound(result.problems, '動かない python3 の旧版の終わり方が違う')

    def test_a_clean_up_notice_must_be_fixed(self):
        c = case(dying=run.Dying('rm', 'KILL'))
        line = b'review-agent.sh: line 113: <pid> %-24s' % b'Killed'
        old, rust = (line.replace(b'<pid>', b'  300') + text + b'\n' for text in (b'exit "$code"', check.RM_COMMAND))
        fixed = {'cases': {c.name: ['stderr', (line + b'exit "$code"').decode()]}}

        def once(fixed, ours):
            def make(now_case, legacy):
                found = side(now_case, bool(legacy), stderr=old if legacy else ours)
                found.run.died, found.run.root = 1, self.root
                found.masked = base.mask_side(now_case, self.root, found)
                return found
            with mock.patch.object(check, 'load_json', lambda path: fixed):
                return self.run_case(c, make)[0]
        result = once(fixed, rust)
        self.assertEqual((result.problems, result.noticed), ([], '後始末の rm'))
        self.assertFound(once({}, rust).problems, '固定と違う')
        self.assertFound(once(fixed, rust.replace(b'113', b'114')).problems, '1 つでない')
        self.assertFound(once(fixed, b'').problems, '1 つでない')

    def admitted_ends(self):
        """認めた差の形ごとの (ケース, 旧版の 1 回目の終わり方, 2 回目からの旧版と Rust に共通の値, Rust の stderr, 知らせの固定)。"""
        stopped = {'code': 10, 'stdout': b'', 'stderr': b'ERROR [parse-failed] x\n'}
        for name in check.BROKEN:
            yield f'動かない python3: {name}', case(python=name), {**stopped, 'stderr': check.BROKEN_TEXTS[name]}, {}, b'', {}
        yield 'python3 の子だけを C.UTF-8 にした旧版', case(utf8=True), stopped, {'python': True}, b'', {}
        iso = case(env=rev.loc(LC_ALL='iso1'), python=None)
        yield 'C の旧版', iso, {'code': 1, 'stdout': b'', 'stderr': b'x: line 273: y: unbound variable\n'}, {'iso': iso}, b'', {}
        trace = b'Traceback (most recent call last):\n  File "<stdin>", line 68, in <module>\n    x\nKeyboardInterrupt\n'
        yield '旧版の python3 だけの文', case(trace='中断'), {'stderr': trace}, {}, b'', {}
        c = case(dying=run.Dying('rm', 'KILL'))
        line = b'review-agent.sh: line 113: <pid> %-24s' % b'Killed'
        texts = [line.replace(b'<pid>', b'  300') + text + b'\n' for text in (b'exit "$code"', check.RM_COMMAND)]
        yield '後始末の rm の知らせの行', c, {'stderr': texts[0]}, {}, texts[1], {'cases': {c.name: ['stderr', (line + b'exit "$code"').decode()]}}

    def test_an_admitted_difference_never_hides_another_difference_of_rust(self):
        changes = {'終了値': {'code': 12}, 'stdout': {'stdout': ANSWER + b'x\n'}, 'stderr': {'stderr': b'other\n'}, 'ファイルの残り': {'log': b'other\n'},
                   'ランナー': {'argv': [b'codex', b'exec', b'hello']}, '残ったプロセス': {'left': ['孫:setsid']}}
        for label, c, first, common, stderr, notices in self.admitted_ends():
            own = [e for e in base.case_entries(c, self.root, True) if e.startswith((b'LC_ALL=', b'LOCPATH='))] if common.get('iso') else []

            def once(change):
                change, calls = dict(change), []
                argv = {'argv': change.pop('argv')} if 'argv' in change else {}

                def make(now_case, legacy):
                    calls.append(legacy)
                    records = launched(codex=[record(env=[b'HOME=/h', *(own or [b'LC_ALL=C'])], **(argv if not legacy else {}))],
                                       timeout=[tool(b'timeout', env=[b'HOME=/h', *own])],
                                       **({'python3': [tool(b'normalize', 500)]} if common.get('python') and legacy else {}))
                    values = {'records': records, **(first if len(calls) == 1 else {}), **({} if legacy else {'stderr': stderr, **change})}
                    found = side(now_case, bool(legacy), **values)
                    found.run.root, found.run.died = self.root, 1 if c.dying else found.run.died
                    if own:
                        found.run.given = [b'HOME=/h', *own]
                    found.masked = base.mask_side(now_case, self.root, found)
                    return found
                with mock.patch.object(check, 'load_json', lambda path: notices):
                    result, _ = self.run_case(c, make)
                self.assertEqual(calls[-1], False, 'Rust を流した')
                return result.problems
            with self.subTest(label):
                self.assertEqual(once({}), [])
                for word, change in changes.items():
                    with self.subTest(word):
                        self.assertFound(once(change), '知らせの行が 1 つでない' if word == 'stderr' and c.dying else word)


class HoldTest(Base):
    """グループへの信号が届く時に、両方の側に子が居ること。"""

    def test_every_group_signal_at_a_cat_has_a_way_to_hold_the_child(self):
        found = [c for c in check.group_nothing() + check.group_middle() if c.stop and c.stop[1] and c.stop_group and c.point in ('block-cat', 'norm-cat', 'out-cat')]
        self.assertEqual(len(found), 15)
        self.assertEqual({(c.point, c.hold) for c in found}, {('block-cat', 'open'), ('out-cat', 'write'), ('norm-cat', 'fork')})
        self.assertLessEqual({c.hold for c in found}, set(check.HOLDS))

    def test_the_signal_is_moved_to_the_held_child(self):
        for hold, legacy, stop in (('open', True, ('block-cat', None)), ('write', False, ('out-cat', None)), ('fork', True, ('norm-cat', 'TERM')), ('fork', False, ('norm-cat', None))):
            placed = check.placed_stop(case(stop=(stop[0], 'TERM'), stop_group=True, hold=hold), legacy)
            self.assertEqual((placed.stop, placed.swap is not None), (stop, hold == 'fork' and not legacy))
        for legacy, point in ((True, 'norm-cat'), (False, 'norm-cat-child')):
            self.assertEqual(check.placed_stop(case(stop=('norm-cat', 'TERM')), legacy).stop, (point, 'TERM'))
        self.assertEqual(check.placed_stop(case(stop=('norm-cat', None)), False).stop, ('norm-cat', None))

    def test_a_signal_that_was_never_sent_is_an_error(self):
        found = side(case(stop=('out-cat', None), hold='write', hold_signal='TERM'))
        with mock.patch.object(run.Run, 'before_mask'), self.assertRaisesRegex(AssertionError, 'グループへ信号を送れなかった'):
            found.run.before_mask(found)

    def test_the_dying_last_cat_leaves_the_cat_without_arguments_alone(self):
        found = [c for c in check.group_notices() if c.dying and c.dying.tool == 'cat']
        self.assertEqual({c.dying.guard for c in found}, {check.LAST_CAT})


class ShownLineTest(Base):
    """`LINENO` と変数 1 つを受け継ぐ件。"""

    def test_the_cases_cover_the_chosen_names_and_leave_out_the_unstable_ones(self):
        cases = check.group_lines()
        names = {name for found in check.SHOWN_LINES.values() for name in found}
        self.assertEqual((len(cases), len({c.name for c in cases})), (34, 34))
        self.assertLessEqual({'PIN_LABEL', 'pd_seg', 'pd_child', 'ol_path', 'LOG_FILE', 'rt_secs', 'rt_rc', 'CHILD_PID', 'kt_pid', 'rc', 'help_rc', 'TMP_DIR', 'PR_VAL', 'PR_SRC'}, names)
        self.assertLessEqual(names, set(check.script_variables()))
        self.assertNotIn('rt_pid', names, '道 2 の rt_pid は、混んだ回に旧版の側で揺れる')
        self.assertFalse([c.name for c in cases if c.deadline], '経過時間で見分ける時間切れの後は、秒の境目で揺れる')
        self.assertTrue(all(c.env['LINENO'] == 'x' for c in cases))


def usable_locale(name):
    """その名前の地域設定が、この機械で使えるか。"""
    now = locale.setlocale(locale.LC_CTYPE)
    try:
        locale.setlocale(locale.LC_CTYPE, name)
    except locale.Error:
        return False
    finally:
        locale.setlocale(locale.LC_CTYPE, now)
    return True


def machine_locale():
    """(表の鍵, この機械に在る名前)。1 つも無ければ、飛ばさずに不合格にする。"""
    for key in ('iso1', *rev.LOCALES):
        name = rev.expand('@{%s}' % key, Path('/r')).decode()
        if usable_locale(name):
            return key, name
    raise AssertionError('この機械に、表の地域設定が 1 つも無い')


class FixedTest(Base):
    """Mac の固定期待の、機械に依らない形。"""

    ENTRY = {'stdout': '', 'stderr': '', 'run': {'runners': [{'env': ['A=1']}]}}

    def portable(self, c, **kw):
        with mock.patch.object(base, 'EUCJP', Path('/w/locales')):
            return check.portable(c, Path('/r'), {**copy.deepcopy(self.ENTRY), **kw})

    def restored(self, entry, stdout, given=(), c=None):
        rust = mock.Mock()
        rust.masked.stdout, rust.run.given = stdout, list(given)
        with mock.patch.object(base, 'EUCJP', Path('/w/locales')):
            return check.restored(c or case(), Path('/r'), entry, rust)

    def test_a_long_output_is_compared_by_every_byte(self):
        text = b'x' * check.LARGE + b'\xff/r/y'
        entry = self.portable(case(), stdout=base.to_fixed_text(text, Path('/r')))
        self.assertEqual(set(entry['stdout']), {'length', 'sha256', 'head'})
        found, problems = self.restored(entry, text)
        self.assertEqual((found['stdout'], problems), (base.to_fixed_text(text, Path('/r')), []))
        for changed in ({'length': entry['stdout']['length'] + 1}, {'sha256': '0' * 64}):
            wrong = {**entry, 'stdout': {**entry['stdout'], **changed}}
            self.assertFound(self.restored(wrong, text)[1], 'stdout が固定期待と違う')
        for other in (text[:-1] + b'z', text + b'z', text[:-1], b''):
            self.assertFound(self.restored(entry, other)[1], 'stdout が固定期待と違う')

    def test_a_short_output_is_kept_whole(self):
        self.assertEqual(self.portable(case(), stdout='a' * check.LARGE)['stdout'], 'a' * check.LARGE)

    def test_values_of_this_machine_are_not_kept(self):
        self.assert_the_locale_is_not_kept(*machine_locale())

    def test_the_locale_is_chosen_from_the_names_of_the_machine(self):
        for mac, name in ((True, 'en_US.ISO8859-1'), (False, 'en_US.ISO-8859-1')):
            with self.subTest(name), mock.patch.object(rev, 'MAC_NAMES', mac), mock.patch(f'{__name__}.usable_locale', name.__eq__):
                self.assertEqual(machine_locale(), ('iso1', name))
                self.assert_the_locale_is_not_kept(*machine_locale())
        with mock.patch(f'{__name__}.usable_locale', 'ja_JP.eucJP'.__eq__):
            self.assertEqual(machine_locale(), ('eucjp', 'ja_JP.eucJP'))
        with mock.patch(f'{__name__}.usable_locale', lambda name: False), self.assertRaisesRegex(AssertionError, '1 つも無い'):
            machine_locale()

    def assert_the_locale_is_not_kept(self, key, name):
        other = f'{name}-other'      # 戻す機械では、違う名前になる
        c = case(env=rev.loc(LC_ALL=key))
        trace = f'  File "{check.LIBRARY}/json/decoder.py", line 337\n'
        entry = self.portable(c, stderr=trace, run={'runners': [{'env': ['A=1', f'LC_ALL={name}', 'LOCPATH=/w/locales']}]})
        self.assertEqual((entry['stderr'], entry['run']['runners'][0]['env']), ('  File "json/decoder.py", line 337\n', ['A=1', 'LC_ALL=@{%s}' % key, 'LOCPATH=@LOC']))
        mac = self.restored(entry, b'', (b'A=1', f'LC_ALL={other}'.encode()), c)[0]
        self.assertEqual(mac['run']['runners'][0]['env'], ['A=1', f'LC_ALL={other}'])

    def test_the_fixed_file_has_no_path_of_the_machine_and_no_long_text(self):
        text = check.MAC_FIXED.read_text(encoding='utf-8')
        self.assertFalse(re.findall(r'/locales\b|lib/python3|/home/[a-z]+/', text))
        data = json.loads(text)
        self.assertEqual([name for name, entry in data['cases'].items() if max(len(entry[key]) for key in ('stdout', 'stderr')) > check.LARGE], [])
        self.assertEqual(text, check.by_item(data) + '\n')


    def test_the_list_of_the_fixed_file_is_the_list_of_the_cases(self):
        cases, data = check.all_cases(), check.load_json(check.MAC_FIXED)
        self.assertEqual(sorted(c.name for c in cases), sorted([*data['cases'], *data['itself'], *data['rust_only'], *data['unperformed']]))
        self.assertEqual(data['rust_only'], check.rust_only(cases))
        for c in cases:
            if c.road == 1 or c.eucjp:
                self.assertIn(c.name, data['unperformed'])
            elif c.only:
                self.assertIn(c.name, data['rust_only'])
        first, second = (next(c for c in cases if c.only and c.road == road) for road in (1, 2))
        self.assertEqual(check.entries_of([first, second], {}), {first.name: check.static_reason(first)})


class RetryTest(Base):
    """やり直しで期限が延びた回と、最初の期限で作った固定期待の比べ方(#620)。"""

    def flow(self, late=0, expected=None, shown=lambda limit: limit, logged=lambda limit: limit, late_side=False, stage='run', old_only=0):
        """始めの late 回だけ、late_side の側(既定は Rust)の後始末の子が 20 ミリ秒生きて止められた形で流す。
        old_only は、旧版だけを流す回数(2 回目の流しからは、やり直しが起きない)。"""
        settled = []

        def one(now_case, root, legacy, left=None, forced=False):
            check.CURRENT, limit = now_case, now_case.limit
            slow = legacy is late_side and limit in (3, 6, 12)[:late] and not settled
            settled.extend([1] if old_only and not slow else [])
            say, log = (shown(limit), logged(limit)) if not legacy else (limit, limit)
            what = 'が本実行で' if stage == 'run' else 'がプローブに'
            times = f'プローブ 60 秒 / 本実行 {log}' if stage == 'run' else f'プローブ {log} 秒 / 本実行 1800'
            value = side(now_case, legacy, code=9, stdout=b'', waits=[*[(1, 1)] * limit, (run.GRACE, 1)],
                         stderr=f"ERROR [{stage}-timeout] ランナー 'codex' {what} {say} 秒以内に終わらない\n".encode(),
                         log=base.LOG_LEAD + f'\n- タイムアウト: {times} 秒(TERM → 5 秒 → KILL)\n'.encode(),
                         records={'codex': [record(point=stage.encode(), ppid=b'%d' % MAIN)]})
            value.run.marks.update({('ready', stage): 9.5, ('term', stage): 9.1 + limit, ('killed', stage): 0.02 if slow else None})
            value.run.ended, value.run.exited = {RUNNER_PID: 14.1 + limit}, 14.2 + limit
            value.initial = {'work': value.tree['work']}
            value.masked = base.mask_side(now_case, root, value)
            return value
        with mock.patch.object(run, 'one_side', one), mock.patch.object(check, 'flow_side', one):
            if old_only:
                return check.old_case(self.use(case(road=2, deadline=stage, ladder=(3, 6, 12))), self.root / 'case', old_only)
            return check.run_case(self.use(case(road=2, deadline=stage, ladder=(3, 6, 12))), self.root / 'case', expected)

    def test_a_retry_does_not_change_the_fixed_result(self):
        for stage in ('probe', 'run'):
            with self.subTest(stage=stage):
                first = self.flow(stage=stage)
                self.assertEqual(first.problems, [])
                self.assertIsInstance(first.entry, dict, first.entry)
                fixed = json.loads(json.dumps(first.entry))
                for late in (0, 1, 2):
                    for late_side in (False, True):
                        again = self.flow(late, late_side=late_side, stage=stage)
                        self.assertEqual((again.problems, again.late, again.entry), ([], late, first.entry))
                    result = self.flow(late, fixed, stage=stage)
                    self.assertEqual((result.problems, result.late), ([], late))
                    for wrong in (lambda limit: 3 if limit > 3 else 6, lambda limit: limit + 1, lambda limit: 60):
                        for place in ('shown', 'logged'):
                            self.assertTrue(self.flow(late, fixed, stage=stage, **{place: wrong}).problems, (late, place))
                self.assertFound(self.flow(3, fixed, stage=stage).problems, '用意が最後まで間に合わない')

    def test_the_old_side_alone_gives_the_same_fixed_result_after_a_retry(self):
        for stage in ('probe', 'run'):
            with self.subTest(stage=stage):
                first = self.flow(stage=stage, late_side=True, old_only=2)
                self.assertEqual((first.problems, first.late), ([], 0))
                self.assertIsInstance(first.entry, dict, first.entry)
                for late in (1, 2):
                    again = self.flow(late, late_side=True, stage=stage, old_only=2)
                    self.assertEqual((again.problems, again.late, again.entry), ([], late, first.entry))


class SenderTest(Base):
    """信号を送る側の見回りが止まった回だけを、やり直すこと(#622。測り方は test_implement_agent_run.py が見る)。"""

    def flow(self, *rounds):
        turn = iter(rounds)

        def one(now_case, root, legacy, left=None, forced=False):
            check.CURRENT, looks = now_case, None if legacy else next(turn)
            value = side(now_case, legacy, code=143 if looks is None else 10, stdout=b'')
            value.run.sent = [10.0] if looks is None else []
            if looks is not None:
                value.run.step, value.run.looks, value.run.exited, value.run.lived = 0, looks, 11.1, 11.8
                value.run.marks.update({('ready', 'run'): 9.5, ('bye', 'run'): 11.0})
            value.initial = {'work': value.tree['work']}
            value.masked = base.mask_side(now_case, root, value)
            return value
        with mock.patch.object(run, 'one_side', one), mock.patch.object(check, 'flow_side', one):
            result = check.run_case(self.use(case(road=2, plan=(('tick:run', 'TERM', False),))), self.root / 'case')
        return result.late, result.problems

    def test_a_stalled_sender_is_tried_again_and_an_early_end_is_not(self):
        stalled, steady = [9.4, 9.52, 11.1], [9.0 + 0.04 * count for count in range(60)]
        self.assertEqual(self.flow(stalled, None), (1, []))
        for rounds, late in (((steady,), 0), ((stalled, steady), 1)):
            found = self.flow(*rounds)
            self.assertEqual(found[0], late)
            self.assertFound(found[1], 'Rust だけが早く終わった')


class FixedSideTest(Base):
    """固定期待のファイルを通した旧版の記録が、値も型も元のまま戻ること。"""

    def jq(self, ppid=MAIN, **kw):
        return tool(b'jq:1', JQ_PID, argv=[b'jq', b'-s', b'x\xe3'], ppid=b'%d' % ppid, fds=[b'0 file r /s/raw.txt', b'1 file w /s/picked.json'], **kw)

    def ends(self, old_parent=MAIN, rust_parent=MAIN):
        """(旧版の側, JSON を通して戻した旧版の側, Rust の側)。"""
        c = self.use(case(group='偽の jq', road=2, python=None, jq=((0, b''),)))
        old, rust = (side(c, legacy, left=['孫:setsid'], waits=[(run.GRACE, 1)], records={'codex': [record(ppid=b'%d' % MAIN)], 'jq': [self.jq(parent)]})
                     for legacy, parent in ((True, old_parent), (False, rust_parent)))
        for item in (old, rust):
            item.masked = base.mask_side(c, self.root, item)
        entry = run.fixed_entry(c, self.root, old)
        self.assertIsInstance(entry, dict, entry)
        return c, old, run.fixed_side(json.loads(json.dumps(entry)), self.root, rust), rust

    def assertSameTypes(self, a, z, where=''):
        self.assertIs(type(a), type(z), (where, a, z))
        if isinstance(a, dict):
            self.assertEqual(set(a), set(z), where)
            for key in a:
                self.assertSameTypes(a[key], z[key], f'{where}/{key}')
        elif isinstance(a, list):
            self.assertEqual(len(a), len(z), where)
            for index, (one, two) in enumerate(zip(a, z)):
                self.assertSameTypes(one, two, f'{where}/{index}')
        else:
            self.assertEqual(a, z, where)

    def test_the_record_comes_back_with_the_same_types(self):
        for parent, name in ((MAIN, 'main'), (RUNNER_PID, 'other')):
            _, old, back, _ = self.ends(parent)
            wanted = {**run.summary(old, [], '旧版'), 'timeouts': [], 'greps': [], 'texts': []}
            self.assertEqual([item['parent'] for item in wanted['jq']], [name])
            self.assertTrue(wanted['runners'] and wanted['left'] and wanted['graces'])
            self.assertSameTypes(wanted, back.run.fixed)

    def test_only_a_different_parent_is_a_difference(self):
        for old, rust in ((MAIN, MAIN), (RUNNER_PID, RUNNER_PID), (MAIN, RUNNER_PID), (RUNNER_PID, MAIN)):
            c, _, back, now = self.ends(old, rust)
            found = [item for item in base.compare_sides(c, self.root, back, now, None, check.compare_tools) if 'jq' in item]
            with self.subTest((old, rust)):
                names = ['main' if pid == MAIN else 'other' for pid in (old, rust)]
                self.assertEqual(found, [] if old == rust else [f'1 回目の jq の parent: 旧版 {names[0]!r}・Rust {names[1]!r}'])


class OnlyTest(Base):
    """手で決めた期待と、Rust の結果の比べ方。"""

    def setUp(self):
        super().setUp()
        self.c = case(only=True, group=check.MADE)
        (self.root / 'work/other').mkdir(parents=True)
        for name, data in check.TARGET.items():
            (self.root / name).write_bytes(data)
            os.utime(self.root / name, (check.OLD_TIME, check.OLD_TIME))

    def problems(self, want=None, **kw):
        values = {'code': 10, 'stdout': b'', 'stderr': b'ERROR x\n', 'log': LEAD + b'log\n', **kw}

        def one(now_case, root, legacy, left=None):
            found = side(now_case, False, **values)
            found.masked = base.mask_side(now_case, root, found)
            return found
        wanted = want or {'returncode': 10, 'stdout': '', 'stderr': 'ERROR x\n', 'log': LEAD.decode() + 'log\n', 'changed': {}, 'jq': 0}
        with mock.patch.object(run, 'one_side', one), mock.patch.object(check, 'load_json', lambda path: {'cases': {self.c.name: wanted}}):
            return check.run_only(self.c, self.root)

    def test_the_fixed_end_passes(self):
        self.assertEqual(self.problems(), [])

    def test_every_difference_is_found(self):
        for label, kw in {'returncode': {'code': 0}, 'stdout': {'stdout': ANSWER}, 'stderr': {'stderr': b''}, 'log': {'log': LEAD + b'lo\n'}, 'changed': {'files': {'work/x': ('file', 0o644, b'')}},
                          'jq': {'records': launched(jq=[tool(b'jq')])}}.items():
            self.assertFound(self.problems(**kw), f'{label} が、手で決めた期待と違う')
        self.assertFound(self.problems(left=['codex:run']), '残ったプロセス')
        self.assertFound(self.problems(records=launched(python3=[tool(b'x')])), '起動してはいけない道具')

    def test_a_touched_target_is_found(self):
        target = self.root / 'work/target.txt'
        target.write_bytes(b'keep\n')
        self.assertFound(self.problems(), '置いた先のファイルが変わった')
        target.unlink()
        self.assertFound(self.problems(), '置いた先のファイルが消えた')


class KeptTest(Base):
    """旧版と比べない「引き継ぎ」の件の確かめ方。"""

    BODY, STDERR = b'body \xe3\\', b'NOTE: x\n'

    def problems(self, args=('--command', b'foo --ro x\xe3\\ {prompt}', '--readonly-flag', '--ro'), records=None, files=None, log=LEAD + b'start\nend\n', mode=0o644, start=None):
        c = self.use(case(only=True, args=[*(('--runner', 'x') if args else ('--runner', 'codex')), *args, *check.VALID[2:]]))
        if records is None:
            records = [record(point=point, argv=argv) for point, argv in check.kept_argv(c, self.BODY).items()]
        found = side(c, False, stdout=json.dumps(check.CHANGES).encode(), stderr=self.STDERR, log=log, records={'codex': records}, files=files)
        found.tree[LOG] = ('file', mode, log)
        found.masked = base.mask_side(c, self.root, found)
        text = found.masked.texts[LOG]
        digest = lambda data: check.hashlib.sha256(data).hexdigest()
        want = {'prompt': {'length': len(self.BODY), 'sha256': digest(self.BODY)}, 'stderr': self.STDERR.decode(),
                'tree': {LOG: ['file', 0o644, digest(start or text[:text.index(b'end\n')])]}}
        with mock.patch.object(rev, 'load_expected', lambda: {c.name: want}):
            return check.kept_expect(c)(found, self.root, False)

    def argvs(self, **change):
        good = {'probe': [b'foo', b'--ro', b'x\xe3\\', check.PROBE_TEXT], 'run': [b'foo', b'--ro', b'x\xe3\\', self.BODY]}
        return [record(point=point.encode(), argv=argv) for point, argv in {**good, **change}.items() if argv]

    def test_the_wanted_end_passes(self):
        self.assertEqual(self.problems(), [])
        self.assertEqual(self.problems(records=self.argvs()), [])
        self.assertEqual(self.problems(args=()), [])
        table = [record(point=b'help', argv=[b'codex', b'--help']), *(record(point=point, argv=[b'codex', b'exec', b'--sandbox', b'read-only', body])
                                                                    for point, body in ((b'probe', check.PROBE_TEXT), (b'run', self.BODY)))]
        self.assertEqual(self.problems(args=(), records=table), [])
        self.assertFound(self.problems(args=(), records=table[1:]), '起動の並びか引数が期待と違う')

    def test_the_flag_of_the_case_is_wanted(self):
        c = case(args=['--runner', 'x', '--command', b'foo \xe3\\ {prompt}', '--readonly-flag', b'\xe3\\'])
        self.assertEqual(check.kept_argv(c, b'B')[b'run'], [b'foo', b'\xe3\\', b'B'])
        c = case(args=['--runner', 'x', '--command', 'foo --ro', '--readonly-flag', '--ro'])
        self.assertEqual(check.kept_argv(c, b'B')[b'run'], [b'foo', b'--ro', b'B'])

    def test_every_difference_of_the_launches_is_found(self):
        word = '起動の並びか引数が期待と違う'
        for label, change in {'本実行のフラグが無い': {'run': [b'foo', b'x\xe3\\', self.BODY]}, 'プローブのフラグが無い': {'probe': [b'foo', b'x\xe3\\', check.PROBE_TEXT]},
                              'フラグの値が違う': {'run': [b'foo', b'--rw', b'x\xe3\\', self.BODY]}, '並びの 1 バイトが落ちる': {'run': [b'foo', b'--ro', b'x\xe3', self.BODY]},
                              '引数が増える': {'run': [b'foo', b'--ro', b'x\xe3\\', self.BODY, b'z']}, 'プローブをしない': {'probe': None}}.items():
            with self.subTest(label):
                self.assertFound(self.problems(records=self.argvs(**change)), word)
        self.assertFound(self.problems(records=[*self.argvs(), self.argvs()[-1]]), word)
        self.assertFound(self.problems(records=self.argvs(run=[b'foo', b'--ro', b'x\xe3\\', b'other'])), '期待した本文が無い')

    def test_every_remnant_is_found(self):
        for name, value in {'tmp/tmp.abc': ('directory', 0o700, None), 'tmp/tmp.abc/raw.txt': ('file', 0o600, b'x'), 'work/x': ('file', 0o644, b''),
                            'work/.claude/reviews/second.md': ('file', 0o644, b'')}.items():
            with self.subTest(name):
                self.assertFound(self.problems(files={name: value}), '残った物が期待と違う')
        self.assertFound(self.problems(mode=0o600), '残った物が期待と違う')

    def test_another_start_of_the_log_is_found(self):
        self.assertFound(self.problems(start=b'other\n'), '起動の前の期待と違う')


class ToolTest(Base):
    """旧版に渡す本物の道具(Linux の awk は、基準の mawk)。"""

    def setUp(self):
        super().setUp()
        self.root = Path(os.path.realpath(self.root))
        self.mawk = self.program('mawk')

    def program(self, name):
        path = self.root / name
        path.write_text('#!/bin/sh\n')
        path.chmod(0o755)
        return path

    def use_mawk(self, linux=True, path=None):
        return mock.patch.multiple(check, LINUX_REAL=linux, MAWK=str(path or self.mawk))

    def test_the_awk_of_linux_is_mawk_whatever_the_name_awk_points_to(self):
        with mock.patch.object(base, 'real_tool', lambda name: f'/usr/bin/{name}'):
            with self.use_mawk():
                self.assertEqual((check.real_tool('awk'), check.real_tool('sed')), (str(self.mawk), '/usr/bin/sed'))
            with self.use_mawk(linux=False):
                self.assertEqual(check.real_tool('awk'), '/usr/bin/awk', 'Mac は、その機械の awk')
        self.assertEqual(check.MAWK, '/usr/bin/mawk')

    def test_no_other_awk_takes_the_place_of_mawk(self):
        gawk = self.program('gawk')
        with self.use_mawk(path=self.root / 'none'), self.assertRaisesRegex(AssertionError, '基準の awk が無い'):
            check.real_tool('awk')
        self.mawk.chmod(0o644)
        with self.use_mawk(), self.assertRaisesRegex(AssertionError, '基準の awk が無い'):
            check.real_tool('awk')
        self.mawk.unlink()
        self.mawk.symlink_to(gawk)
        with self.use_mawk(), self.assertRaisesRegex(AssertionError, '基準の awk が mawk でない'):
            check.real_tool('awk')

    def test_the_old_script_is_given_mawk(self):
        found = check.Run(case(), True)
        with self.use_mawk(), mock.patch.object(check.subprocess, 'run', return_value=mock.Mock(returncode=0)):
            tools = check.Tools(self.root / 'tools')
            for name in ('observer', 'runner'):
                (self.root / 'tools' / name).write_text('')
            with mock.patch.object(base, 'TOOLS', tools):
                found.prepare(self.root / 'case')
        self.assertIn(f'real.awk={self.mawk}', (self.root / 'case/obs/conf').read_text(encoding='utf-8').splitlines())
        self.assertEqual(os.readlink(self.root / 'case/obs/nt/awk'), str(self.mawk))
        with self.use_mawk(path=self.root / 'none'), mock.patch.object(check.subprocess, 'run', return_value=mock.Mock(returncode=0)), \
                self.assertRaisesRegex(AssertionError, '基準の awk が無い'):
            check.Tools(self.root / 'other')

    def test_every_other_version_is_found(self):
        good = {'jq': check.JQ_VERSION, 'libjq1': check.JQ_VERSION, 'mawk': check.MAWK_VERSION}

        def problems(versions):
            text = ''.join(f'{name} {version}\n' for name, version in versions.items())
            with mock.patch.object(check.subprocess, 'run', return_value=mock.Mock(stdout=text)):
                return check.check_versions()
        self.assertEqual(problems(good), [])
        for name in good:
            self.assertFound(problems({**good, name: '1.0'}), f'{name} の版が基準と違う')
            self.assertFound(problems({key: value for key, value in good.items() if key != name}), f'{name} の版が基準と違う')
            self.assertFound(problems({**good, name: ''}), f'{name} の版が基準と違う')


class PythonLaunchTest(Base):
    """旧版の python3 の起動の形。決まった 3 つの形のほかは unknown(比較器が不合格にする)。"""

    def test_a_missing_flag_is_found(self):
        source = self.root / 'point.c'
        source.write_text(f'#define main observer_main\n#include "{check.FIXTURES}/observer.c"\n#undef main\n'
                          'int main(int argc, char **argv) { puts(review_point("python3", 1, argc, argv)); return 0; }\n', encoding='utf-8')
        program = self.root / 'python3'
        subprocess.run(['cc', '-o', str(program), str(source)], check=True, capture_output=True)
        for args, point in ((['-I', '-B', '-', 'a', 'b'], 'normalize'), (['-I', '-B', '-c', 'x', 'a'], 'norm-written'), (['-I', '-S', '-c', 'x'], 'swap-check'),
                            (['-', 'a'], 'unknown'), (['-I', '-', 'a'], 'unknown'), (['-B', '-', 'a'], 'unknown'), (['-c', 'x'], 'unknown'),
                            (['-I', '-c', 'x'], 'unknown'), (['-B', '-c', 'x'], 'unknown'), (['-B', '-I', '-'], 'unknown'), ([], 'unknown')):
            with self.subTest(args=args):
                self.assertEqual(subprocess.run([str(program), *args], check=True, capture_output=True, text=True).stdout.strip(), point)


class GawkTest(Base):
    """`--awk gawk` の検査(gawk の旧版の字が壊れる 2 件)。"""

    WANT = {'correct': ANSWER.decode(), 'gawk': '{"verdict": "\ufffd"}\n'}
    BROKEN = WANT['gawk'].encode()

    def setUp(self):
        super().setUp()
        self.names = sorted(check.load_json(check.GAWK_CASES)['cases'])

    def problems(self, mawk=None, gawk=None, rust=None):
        def made(legacy, stdout, kw):      # ログには、stdout と同じ JSON も写る
            values = {'stdout': stdout, **(kw or {})}
            return side(legacy=legacy, **{'log': LEAD + values['stdout'] + b'end\n', **values})
        return check.gawk_problems(self.use(case()), self.root, made(True, ANSWER, mawk), made(True, self.BROKEN, gawk), made(False, ANSWER, rust), self.WANT)

    def test_the_fixed_break_passes_and_every_other_result_fails(self):
        self.assertEqual(self.problems(), [])
        self.assertFound(self.problems(gawk={'stdout': ANSWER}), '認めた差が消えた')
        for text in (b'', self.BROKEN[:-1], ANSWER + b'x'):
            self.assertFound(self.problems(gawk={'stdout': text}), '壊れ方が、決まった形と違う')
        # Rust が壊れたら、gawk の旧版と同じ壊れ方でも、mawk の旧版も同じに壊れても不合格。
        self.assertFound(self.problems(rust={'stdout': self.BROKEN}), 'mawk の旧版と Rust: stdout')
        self.assertFound(self.problems(rust={'stdout': self.BROKEN}, mawk={'stdout': self.BROKEN}), '決まった正しい字でない')

    def test_only_the_letters_may_differ(self):
        for log in (LEAD + ANSWER + b'end\n', LEAD + self.BROKEN * 2 + b'end\n'):
            self.assertFound(self.problems(gawk={'log': log}), 'ログに、壊れた JSON が 1 つでない')
        for label, kw in {'終了値': {'code': 10}, 'stderr': {'stderr': b'x\n'}, '残るファイル': {'files': {'tmp/x': ('file', 0o644, b'')}},
                          'ランナー': {'records': launched(codex=[])}, 'jq': {'records': launched(jq=[tool(b'jq', JQ_PID)])}}.items():
            with self.subTest(label):
                self.assertFound(self.problems(gawk=kw), 'gawk の旧版と Rust(壊れた字のほか): ')
                self.assertFound(self.problems(rust=kw), 'mawk の旧版と Rust: ')
        self.assertFound(self.problems(gawk={'log': LEAD + b'x' + self.BROKEN + b'end\n'}), 'gawk の旧版と Rust(壊れた字のほか): ')
        late = side(stdout=self.BROKEN)
        late.timed_out = True
        found = check.gawk_problems(self.use(case()), self.root, side(), late, side(legacy=False), self.WANT)
        self.assertFound(found, '時間切れ(gawk の旧版)')

    def test_the_fixed_file_has_the_two_cases_and_a_real_difference(self):
        self.assertEqual(self.names, ['地域設定/フェンスの前後に日本語-jq[eucJP]', '地域設定/日本語の指摘-jq[eucJP]'])
        for name, want in check.load_json(check.GAWK_CASES)['cases'].items():
            self.assertEqual(json.loads(want['correct']), check.CHANGES, name)
            broken = json.loads(want['gawk'])
            self.assertNotEqual(broken, check.CHANGES, name)
            self.assertIn('\ufffd', want['gawk'], name)

    def check(self, wanted=None, found=(), problems=()):
        """(終了値, 出力)。found は、流した件ごとの問題。"""
        wanted = check.load_json(check.GAWK_CASES)['cases'] if wanted is None else wanted
        real, output = check.load_json, io.StringIO()
        with mock.patch.object(check, 'load_json', lambda path: {'cases': wanted} if path == check.GAWK_CASES else real(path)), \
                mock.patch.object(check, 'gawk_case', side_effect=lambda c, root, want: list(found)) as ran, contextlib.redirect_stdout(output):
            code = check.gawk_check([c for c in check.all_cases() if c.group == '地域設定'], self.root, list(problems))
        self.ran = [call.args[0].name for call in ran.call_args_list]
        return code, output.getvalue()

    def test_two_cases_are_run_and_any_other_count_fails(self):
        code, text = self.check()
        self.assertEqual((code, text.splitlines()[-1], self.ran), (0, '合格(gawk): 2 件(不一致 0 件)', self.names))
        fixed = check.load_json(check.GAWK_CASES)['cases']
        one = {self.names[0]: fixed[self.names[0]]}
        for wanted in ({}, one, {**one, '無い件': self.WANT}, {**fixed, '地域設定/見つからない-jq[eucJP]': self.WANT}):
            code, text = self.check(wanted)
            self.assertEqual(code, 1)
            self.assertIn('2 件でない', text)
        for kw in ({'found': ['x']}, {'problems': ['gawk の版が基準と違う']}):
            code, text = self.check(**kw)
            self.assertEqual(code, 1)
            self.assertTrue(text.splitlines()[-1].startswith('不合格(gawk): '), text)

    def test_a_missing_or_other_gawk_is_a_failure(self):
        other = self.root / 'other'
        for path in (self.root / 'none', other):
            if path == other:
                (self.root / 'busybox').write_text('')
                (self.root / 'busybox').chmod(0o755)
                other.symlink_to(self.root / 'busybox')
            with mock.patch.multiple(check, MAWK=os.path.realpath('/bin/sh'), GAWK=str(path)), \
                    mock.patch.object(base, 'TOOLS', mock.Mock(real={})), mock.patch.object(run, 'one_side', side_effect=AssertionError('流した')):
                self.assertFound(check.gawk_case(self.use(case()), self.root / 'case', self.WANT), '基準の awk が')
        versions = {'jq': check.JQ_VERSION, 'libjq1': check.JQ_VERSION, 'mawk': check.MAWK_VERSION}
        for found, count in (({}, 1), ({'gawk': '1:5.1.0-1'}, 1), ({'gawk': check.GAWK_VERSION}, 0)):
            text = ''.join(f'{name} {version}\n' for name, version in {**versions, **found}.items())
            with mock.patch.object(check.subprocess, 'run', return_value=mock.Mock(stdout=text)):
                self.assertEqual(len(check.check_versions('gawk')), count)
                self.assertEqual(check.check_versions(), [], 'ふだんの比較は gawk を見ない')

    def test_the_two_old_sides_get_their_own_awk(self):
        given = []

        def one_side(c, root, legacy, left=None):
            given.append((legacy, base.TOOLS.real['awk']))
            text = self.BROKEN if legacy and base.TOOLS.real['awk'] == '/g' else ANSWER
            return side(legacy=legacy, stdout=text, log=LEAD + text)
        with mock.patch.multiple(check, MAWK='/m', GAWK='/g'), mock.patch.object(check, 'fixed_awk', lambda path, name: path), \
                mock.patch.object(base, 'TOOLS', mock.Mock(real={'awk': '/m'})), mock.patch.object(run, 'one_side', one_side), \
                mock.patch.object(run, 'lateness', return_value=None):
            self.assertEqual(check.gawk_case(self.use(case()), self.root / 'case', self.WANT), [])
            self.assertEqual(base.TOOLS.real['awk'], '/m')
        self.assertEqual([item for item in given if item[0]], [(True, '/m'), (True, '/g')])

    def test_the_entry_is_not_mixed_with_the_others(self):
        for extra in (['--groups', '地域設定'], ['--case', 'x'], ['--scope', 'mac'], ['--old-only', '1'], ['--merge', 'x'], ['--shard', '0/2', '--result', 'x']):
            with self.assertRaisesRegex(ValueError, '--awk'), mock.patch.object(check.sys, 'version_info', (3, 10, 11)):
                check.main(['--fixture', '/x', '--awk', 'gawk', *extra])
        with mock.patch.object(check, 'SIMULATE_MAC', True), self.assertRaisesRegex(ValueError, '--awk'), \
                mock.patch.object(check.sys, 'version_info', (3, 10, 11)):
            check.main(['--fixture', '/x', '--awk', 'gawk'])


class ListTest(Base):
    @classmethod
    def setUpClass(cls):
        cls.cases = check.all_cases()

    def test_the_lists_are_fixed(self):
        self.assertEqual(check.check_lists(self.cases), [])
        self.assertFound(check.check_lists(self.cases[1:]), 'ケースの一覧が固定と違う')
        self.assertFound(check.check_lists([c for c in self.cases if c.group != check.MADE]), 'rust_expected.json')

    def test_every_hand_made_end_is_also_checked_on_mac(self):
        wanted = check.load_json(check.RUST_EXPECTED)['cases']
        made = {c.name: c for c in self.cases if c.name in wanted}
        plain = [name for name in made if not name.endswith(check.SECOND_ROAD)]
        self.assertEqual((len(plain), len(check.rust_only(self.cases))), (127, 127))
        for name in plain:
            first, second, second_case = wanted[name], wanted[name + check.SECOND_ROAD], made[name + check.SECOND_ROAD]
            self.assertEqual((made[name].road, second_case.road, check.static_reason(second_case)), (1, 2, None), name)
            self.assertEqual((made[name].stop, made[name].acts), (second_case.stop, second_case.acts), name)
            # 違うのは、偽の jq が残す標準入力の写しだけ。
            extra = [f'work/jq-stdin-{n}' for n in range(1, second['jq'] + 1)]
            self.assertEqual({**second, 'changed': {key: value for key, value in second['changed'].items() if key not in extra}}, first, name)
            self.assertLessEqual(set(extra), set(second['changed']), name)
            self.assertEqual(isinstance(second_case.jq, tuple), second_case.python is None, name)

    def test_inherited_names_are_the_ones_that_reach_the_boundary(self):
        names = check.inherited_names()
        self.assertEqual((len(names['cases']), len(names['kept'])), (162, 37))
        self.assertFalse(set(names['cases']) & set(names['kept']))

    def test_broken_pythons_are_only_on_the_old_side(self):
        self.assertEqual(sorted({c.python for c in self.cases if c.python in check.BROKEN}), sorted(check.BROKEN))

    def test_every_expected_end_is_a_stop_without_output(self):
        for name, want in check.load_json(check.RUST_EXPECTED)['cases'].items():
            self.assertEqual((want['returncode'], want['stdout']), (10, ''), name)
            self.assertEqual(want['stderr'].count('ERROR [parse-failed]'), 1, name)
            self.assertIn('**結果**: ERROR [parse-failed] ', want['log'].splitlines()[-1], name)

    def test_mac_never_gets_a_case_without_a_reason(self):
        for c in self.cases:
            if c.road != 2 or c.python in check.BROKEN or c.python is None and c.jq is True:
                self.assertIsInstance(check.static_reason(c), str, c.name)


class MergeTest(Base):
    def parts(self, change=lambda parts: None):
        cases = [case(label=str(n)) for n in range(4)]
        item = {'problems': [], 'path': '0 run', 'accepted': False, 'utf8': False, 'split': False, 'trace': None, 'noticed': None, 'late': 0, 'kinds': [], 'entry': '道 1', 'note': None, 'seconds': 1.0}
        parts = [{'index': i, 'total': 2, 'fixture': 'f', 'inputs': check.inputs_sha256('f'), 'problems': [], 'records': {c.name: copy.deepcopy(item) for c in cases[i::2]}} for i in (0, 1)]
        change(parts)
        paths = []
        for n, part in enumerate(parts):
            paths.append(self.root / f'{n}.json')
            check.write_json(paths[-1], part)
        shown = io.StringIO()
        with mock.patch.object(check, 'check_lists', lambda _: []), mock.patch.object(check, 'whole_problems', lambda *_: []), contextlib.redirect_stdout(shown):
            return check.merge(paths, cases, 0.0), shown.getvalue()

    def test_all_parts_give_the_final_line(self):
        code, shown = self.parts()
        self.assertEqual((code, shown.splitlines()[-1]), (0, '合格: 4 件(未実施 0 件)'))

    def test_a_problem_in_a_part_fails(self):
        code, shown = self.parts(lambda parts: next(iter(parts[1]['records'].values()))['problems'].append('違う'))
        self.assertEqual((code, shown.splitlines()[-1]), (1, '不合格: 1 件の不一致(4 件中)'))

    def test_missing_mixed_or_repeated_parts_are_refused(self):
        def drop(parts):
            parts.pop()

        def lose(parts):
            parts[0]['records'].popitem()

        def repeat(parts):
            parts[1]['records'].update(parts[0]['records'])

        def mix(parts):
            parts[1]['inputs'] = 'x'

        def old(parts):
            for part in parts:
                part['inputs'] = 'x'
        for change in (drop, lose, repeat, mix, old):
            with self.assertRaises(ValueError, msg=change.__name__):
                self.parts(change)

    def test_a_partial_run_is_never_a_pass(self):
        c = case()
        item = dataclasses.replace(check.Result([]), path='0 run')
        for problems, code in (([], 3), (['違う'], 1)):
            item.problems = problems
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(check.finish([c], {c.name: check.record_of(item)}, [], [], 'full', 0.0, partial=True), code)

    def test_timeouts_alone_are_not_a_detection(self):
        only = {'g/a': ['時間切れ(旧版 False・Rust True)'], 'g/b': ['比較器の例外: x'], 'g/c': ["用意が最後まで間に合わない: ['x']"], 'g/d': ['流し直しても上限を超えた: x']}
        self.assertEqual(check.differing(only), [])
        self.assertEqual(check.differing({**only, 'g/e': [*only['g/a'], 'stderr が違う']}), ['g/e'])
        c = case()
        item = dataclasses.replace(check.Result([]), path='0 run')
        item.problems = ['stderr が違う']
        shown = io.StringIO()
        with contextlib.redirect_stdout(shown):
            check.finish([c], {c.name: check.record_of(item)}, [], [], 'full', 0.0, partial=True)
        with mock.patch.object(shared.subprocess, 'run', lambda args, **_: mock.Mock(stdout=shown.getvalue().encode(), stderr=b'', args=args)):
            outcome = shared.comparator(mutations.RUN_CHECKER, '/x', 'g', 'l')
        self.assertEqual((outcome.count, outcome.mismatches, outcome.real), (1, 1, 1))


class MutationTest(unittest.TestCase):
    """review_agent_mutations.py の `--set run` の一覧。"""

    def setUp(self):
        self.items = shared.load(mutations.SETS['run'])

    def test_the_list_covers_every_group_and_every_required_item(self):
        self.assertEqual(set(mutations.RUN_GROUPS), set(check.load_json(check.CASE_LISTS)))
        self.assertEqual((len(self.items), len(mutations.RUN_REQUIRED)), (56, 40))

    def test_every_filter_names_a_case(self):
        names = [c.name for c in check.all_cases()]
        for item in self.items:
            with self.subTest(item['name']):
                self.assertTrue([name for name in names if name.startswith(item['group'] + '/') and (item['case'] or '') in name])

    def test_every_old_text_is_in_its_file_exactly_once(self):
        self.assertEqual(shared.unwritten(self.items), [])
        for item in self.items:
            with self.subTest(item['name']):
                self.assertEqual((mutations.ROOT / item['file']).read_text(encoding='utf-8').count(item['old']), 1)

    def test_the_filter_and_the_checker_are_passed_on(self):
        seen = []

        def one(args, **_):
            seen.append(args)
            return mock.Mock(stdout='不一致のうち、結果の違いが在るケース: 0 件\n部分実行(合格に数えない): 2 件・不一致 0 件\n'.encode(), stderr=b'')
        with mock.patch.object(shared.subprocess, 'run', one):
            shared.comparator(mutations.RUN_CHECKER, '/x', 'g', '2回目')
            shared.comparator(mutations.CHECKER, '/x', 'g')
        self.assertEqual([args[2:] for args in seen], [[str(mutations.RUN_CHECKER), '--fixture', '/x', '--groups=g', '--case=2回目'],
                                                       [str(mutations.CHECKER), '--fixture', '/x', '--groups=g']])


if __name__ == '__main__':
    unittest.main()
