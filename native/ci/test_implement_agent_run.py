#!/usr/bin/env python3
"""R4X-3 の比較器(check_implement_agent_run.py)の自己検査。Rust は起動しない。比べ方の誤りで比較器が不合格になることと、
時間の比べ方が、遅い機械で落ちないことを確かめる。旧版は、`kill_tree` の関数だけを切り出して流す。

    python3 -B -m unittest discover -s native/ci -p 'test_implement_agent_run.py'
"""
import collections
import copy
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
import check_implement_agent_run as check  # noqa: E402
import implement_agent_mutations as mutations  # noqa: E402

base = check.base
LOG = 'work/x.md'
MAIN, TIMEOUT_PID, RUNNER_PID = 100, 200, 300
OLD_PATH = str(base.OLD).encode()


def case(**kw):
    values = dict(group='g', label='l', args=list(base.VALID), env={'LC_ALL': 'C'})
    values.update(kw)
    return check.RunCase(**values)


def record(stage='run', pid=RUNNER_PID, ppid=TIMEOUT_PID, **kw):
    values = {'point': stage.encode(), 'argv': [b'codex', b'exec', b'--sandbox', b'workspace-write', b'hello'],
              'env': [b'HOME=/h', b'LC_ALL=C'], 'cwd': b'/w', 'fds': [b'0 char r /dev/null', b'1 file w /s/raw.txt'],
              'sigs': b'ignored: blocked:', 'pid': b'%d' % pid, 'ppid': b'%d' % ppid, 'pgid': b'%d' % ppid, 'sid': b'%d' % MAIN,
              'at': b'10000000000', 'index': b'1'}
    values.update(kw)
    return values


def tool(point, **kw):
    values = {'point': point, 'argv': [b'timeout', b'-k', b'5', b'60', b'codex'], 'env': [b'HOME=/h'], 'cwd': b'/w',
              'pid': b'%d' % TIMEOUT_PID, 'ppid': b'%d' % MAIN, 'fd0': b'char', 'fd1': b'file', 'fd2': b'file', 'ignored': b'0',
              'blocked': b'0', 'fds': []}
    values.update(kw)
    return values


def side(c=None, legacy=True, code=0, stdout=b'RAW\n', stderr=b'', log=b'log\n', left=(), records=None, marks=None, waits=(),
         launched=9.0, exited=11.0, ended=None, sent=()):
    """作った観測の値の 1 つの側。時刻は秒。"""
    c = c or case()
    run = check.Run(c, None if legacy else [])
    run.legacy = legacy
    run.given = [b'HOME=/h', b'LC_ALL=C']
    run.launched, run.exited, run.left, run.wait_lines, run.sent = launched, exited, list(left), list(waits), list(sent)
    run.step = len(c.plan)
    run.marks = {(kind, stage): None for kind in ('ready', 'term', 'bye', 'killed') for stage in ('help', 'subhelp', 'probe', 'run')}
    run.marks.update(marks or {})
    records = records if records is not None else {'codex': [record()], 'timeout': [tool(b'timeout')]}
    run.runners = dict(enumerate(records.get('codex', []), 1))
    run.known = {RUNNER_PID: ('codex:run', None)}
    run.ended = dict(ended or {})
    tree = {'work': ('directory', 0o755, None), LOG: ('file', 0o644, log)}
    return base.Side(code, stdout, stderr, tree, records, [], MAIN, False, dict(tree), False, (9, 11), (None, None), None,
                     (RUNNER_PID, TIMEOUT_PID), run)


class CompareTest(unittest.TestCase):
    def setUp(self):
        base.BACK = base.Back(bash={}, libc={})
        self.addCleanup(setattr, base, 'BACK', None)
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)

    def compare(self, old, rust, c=None):
        return base.compare_sides(c or case(), self.root, old, rust, None, check.compare_tools)

    def test_equal_sides_have_no_problem(self):
        self.assertEqual(self.compare(side(), side(legacy=False)), [])

    def test_every_difference_is_found(self):
        self.assertTrue(self.compare(side(), side(code=8)))
        self.assertTrue(self.compare(side(), side(stdout=b'RAX\n')))
        self.assertTrue(self.compare(side(), side(stderr=b'x\n')))
        self.assertTrue(self.compare(side(), side(log=b'loh\n')), 'ログが 1 バイト違う')
        self.assertTrue(self.compare(side(waits=[(5, 1)]), side()), '5 秒の待ちが無い')

    def test_runner_record_differences_are_found(self):
        def changed(**kw):
            return side(records={'codex': [record(**kw)], 'timeout': [tool(b'timeout')]})
        good = record()
        for label, kw in {'fd 7 が渡る': {'fds': [*good['fds'], b'7 file w /w/x.md']},
                          'argv が 1 バイト違う': {'argv': [*good['argv'][:-1], b'hellp']},
                          'argv の切れた字が落ちる': {'argv': [*good['argv'][:-1], b'hello\xe3']},
                          '環境が増える': {'env': [*good['env'], b'ap_out=x']}, 'cwd が違う': {'cwd': b'/other'},
                          '信号の扱いが違う': {'sigs': b'ignored: PIPE blocked:'}, 'グループが違う': {'pgid': b'%d' % RUNNER_PID},
                          'timeout を通らない': {'ppid': MAIN, 'pgid': b'%d' % TIMEOUT_PID}}.items():
            self.assertTrue(self.compare(side(), changed(**kw)), label)
        self.assertTrue(self.compare(side(), side(records={'codex': [], 'timeout': [tool(b'timeout')]})), 'ランナーを起動しない')
        two = {'codex': [record(), record()], 'timeout': [tool(b'timeout')]}
        self.assertTrue(self.compare(side(), side(records=two)), '2 回起動する')
        self.assertTrue(self.compare(side(), side(records={'codex': [record()]})), 'timeout を起動しない')

    def test_changing_values_are_checked_before_masking(self):
        def with_env(value, name=b'CHILD_PID'):
            return side(records={'codex': [record(env=[b'HOME=/h', b'LC_ALL=C', name + b'=' + value])],
                                 'timeout': [tool(b'timeout')]})
        self.assertEqual(self.compare(with_env(b'200'), with_env(b'300')), [])
        self.assertTrue(self.compare(with_env(b'200'), with_env(b'999')), '記録に無い番号')
        self.assertEqual(self.compare(with_env(b'9', b'rt_start'), with_env(b'11', b'rt_start')), [])
        self.assertTrue(self.compare(with_env(b'9', b'rt_start'), with_env(b'12', b'rt_start')), '終わりより後の時刻')

    def test_extra_processes_left_behind_are_found(self):
        self.assertEqual(self.compare(side(left=['孫:setsid']), side(left=['孫:setsid'])), [])
        self.assertEqual(self.compare(side(left=['孫:setsid']), side()), [], 'Rust の方が少ないのは認める')
        self.assertTrue(self.compare(side(left=['孫:setsid']), side(left=['孫:setsid', 'codex:run'])))
        self.assertTrue(self.compare(side(left=['孫:setsid']), side(left=['孫:setsid', '孫:setsid'])))

    def test_tools_that_rust_must_not_launch_are_found(self):
        for name in ('sleep', 'pkill', 'date', 'tr', 'cut', 'cat', 'wc'):
            records = {'codex': [record()], 'timeout': [tool(b'timeout')], name: [tool(b'x', argv=[name.encode()])]}
            old = side(records=copy.deepcopy(records))
            self.assertTrue(self.compare(old, side(records=records)), name)

    def test_help_grep_must_run_only_beside_other_characters(self):
        def with_grep():
            return side(records={'codex': [record()], 'timeout': [tool(b'timeout')],
                                 'grep': [tool(b'help-grep', argv=[b'grep', b'-qw', b'--', b'--sandbox'])]})
        needed = case(rust_grep=True)
        self.assertEqual(self.compare(with_grep(), with_grep(), needed), [])
        self.assertTrue(self.compare(with_grep(), side(), needed), 'grep を起動せずに決めた')
        self.assertEqual(self.compare(with_grep(), side()), [])
        self.assertTrue(self.compare(with_grep(), with_grep()), '要らない grep を起動した')

    def test_cut_character_does_not_join_lines(self):
        """切れた字の直後の改行で行を分けない読み方は、ログのモデルの行の違いとして見つかる。"""
        right, joined = '- モデル: m-1\n'.encode(), '- モデル: 未確認\n'.encode()
        self.assertTrue(self.compare(side(log=right), side(log=joined)))


class LogOnStdoutTest(unittest.TestCase):
    """ログの中身が標準出力へ出るケース: 実行日時は、範囲を確かめてから伏せる。"""

    def masked(self, date, tail=b'x\n'):
        found = side(stdout=base.LOG_LEAD + '\n\n- 実行日時: '.encode() + date + b'\n' + tail)
        with mock.patch.object(base, 'real_dates', return_value={b'2026-12-27 04:06:39', b'2026-12-27 04:06:40'}):
            return base.mask_side(case(), Path('/r'), found)

    def test_only_a_date_in_the_range_is_masked(self):
        first, second = self.masked(b'2026-12-27 04:06:39'), self.masked(b'2026-12-27 04:06:40')
        self.assertEqual((first.stdout, first.problems, second.problems), (second.stdout, [], []))
        self.assertNotEqual(first.stdout, self.masked(b'2026-12-27 04:06:39', b'y\n').stdout)
        self.assertTrue(self.masked(b'2026-12-27 04:06:41').problems)


class LeftTest(unittest.TestCase):
    """本体が終わった後の、代わりの子の生死(本物の子を 1 つ残す)。"""

    def test_a_remaining_worker_is_found_and_stopped(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        (root / 'obs/log').mkdir(parents=True)
        (root / 'stop').mkdir()
        shell = subprocess.Popen(['sh', '-c', 'sleep 60 >/dev/null & echo $!'], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 start_new_session=True)
        worker = int(shell.communicate()[0])
        run = check.Run(case(settle=0.1), [])
        run.root, run.launched = root, check.now()
        # 2 行目は、番号を使い回した別のプロセスの代わり(この本体のセッションに居ない)。
        (root / 'stop/waits').write_text(f'5 {worker}\n1 {os.getpid()}\n')
        try:
            self.assertTrue(run.finish(shell, {}))
            self.assertEqual(run.left, ['代わり:5'])
        finally:
            run.close()
        self.assertTrue(base.wait_gone([worker], 10), '片付けで止まらない')
        self.assertEqual(run.nappers(), [])

    def test_a_worker_left_only_by_rust_is_a_difference(self):
        old, rust = side(), side(legacy=False, left=['代わり:5'])
        problems = []
        check.compare_tools(case(), Path('/none'), old, rust, set(), problems)
        self.assertTrue(problems)
        problems = []
        check.compare_tools(case(), Path('/none'), old, side(legacy=False), set(), problems)
        self.assertEqual(problems, [])


class TimeTest(unittest.TestCase):
    """道 1・期限 3 秒。前の段が 10.0 秒に終わり、用意の印は 10.5 秒。"""

    def setUp(self):
        self.case = case(deadline='run', ladder=(3, 6, 12)).at(3)

    def side(self, ready=10.5, term=13.1, end=18.2, exited=18.3, **kw):
        probe = record('probe', pid=250, ppid=240)
        return side(self.case, records={'codex': [probe, record()]}, ended={RUNNER_PID: end}, exited=exited, code=9,
                    marks={('bye', 'probe'): 10.0, ('ready', 'run'): ready, ('term', 'run'): term}, **kw)

    def test_good_times_pass(self):
        value = self.side()
        self.assertIsNone(check.lateness(self.case, value))
        self.assertEqual(check.early_problems(self.case, value, 'Rust'), [])
        self.assertEqual(check.slowness(self.case, value, value), [])

    def test_slow_start_is_not_a_failure(self):
        # 用意が期限のすぐ手前まで遅れても、上限は用意の印から数えるので落ちない。
        value = self.side(ready=12.9, term=13.4, end=18.5, exited=20.5)
        self.assertIsNone(check.lateness(self.case, value))
        self.assertEqual(check.slowness(self.case, value, value), [])

    def test_missing_or_late_ready_mark_is_not_counted(self):
        for ready in (None, 13.0, 14.0):
            self.assertIsNotNone(check.lateness(self.case, self.side(ready=ready)), ready)
        self.assertIsNotNone(check.lateness(case(), side(code=9)), '期限を試さないケースが、期限で止まった')
        self.assertIsNone(check.lateness(case(code124=True), side(code=9)))
        planned = case(plan=(('ready:run', 'TERM', False),))
        unsent = side(planned)
        unsent.run.step = 0
        self.assertIsNotNone(check.lateness(planned, unsent), '信号を送る前に終わった')

    def test_a_killed_clean_up_child_is_a_race_only_when_it_lived_long(self):
        for legacy, lived, late in ((True, 0.001, True), (False, 0.030, True), (False, 0.002, False)):
            value = self.side(legacy=legacy)
            value.run.marks[('killed', 'run')] = lived
            self.assertEqual(check.lateness(self.case, value) is not None, late, (legacy, lived))

    def test_early_stop_and_short_grace_are_found(self):
        self.assertTrue(check.early_problems(self.case, self.side(term=12.5), 'Rust'), '期限より前の TERM')
        self.assertTrue(check.early_problems(self.case, self.side(end=15.0), 'Rust'), '5 秒の猶予が無い')

    def test_running_past_the_limit_is_found(self):
        value = self.side(end=24.0, exited=24.1)
        self.assertTrue(check.slowness(self.case, value, value), '期限を過ぎて走った')
        self.assertTrue(check.slowness(self.case, self.side(), self.side(exited=30.0)), '本体が終わらない')

    def test_road_2_counts_the_waits(self):
        road = check.dataclasses.replace(self.case, road=2)
        value = self.side(waits=[(1, 1), (1, 2), (1, 3), (5, 4)])
        self.assertEqual(check.early_problems(road, value, 'Rust'), [])
        value.run.wait_lines = [(1, 1), (1, 2), (5, 4)]
        self.assertTrue(check.early_problems(road, value, 'Rust'))
        # 前の段の待ちは数えない。ランナーを見つけた後の待ちが、期限の回数を超えたら不合格にする。
        for before, waits, bad in ((1, 4, False), (0, 4, True), (1, 7, True)):
            value.run.naps_before, value.run.wait_lines = before, [(1, pid) for pid in range(waits)] + [(5, 9)]
            self.assertEqual(bool(check.early_problems(road, value, 'Rust')), bad, (before, waits))

    def test_a_child_must_end_by_term(self):
        for end, bad in ((13.2, False), (18.1, True), (None, True)):
            value = self.side()
            value.run.known = {RUNNER_PID: ('codex:run', None), 400: ('孫:setpgid', None)}
            value.run.ended[400] = end
            self.assertEqual(bool(check.expect_child_term(value, Path('/none'), False)), bad, end)

    def test_wait_after_the_last_signal(self):
        planned = case(plan=(('ready:run', 'TERM', False),))
        slow, fast = side(planned, exited=15.1, sent=[10.0]), side(planned, exited=10.3, sent=[10.0])
        self.assertTrue(check.short_problems(planned, slow, fast), '旧版は 5 秒を待ち、Rust は待たない')
        self.assertTrue(check.slowness(planned, fast, slow), 'Rust だけが 5 秒を待つ')
        self.assertEqual(check.short_problems(planned, slow, slow) + check.slowness(planned, slow, slow), [])


class MemoryTest(unittest.TestCase):
    """大きい入力のケース: Rust の本体の常駐メモリの最大。"""

    @unittest.skipUnless(sys.platform.startswith('linux'), '/proc の VmHWM は Linux だけにある')
    def test_the_peak_is_measured_after_the_exec(self):
        with subprocess.Popen(['sleep', '30']) as process:
            try:
                found = check.peak_memory(process.pid)
            finally:
                process.kill()
        # 起動した側(この Python)の大きさは入らない。
        self.assertTrue(0 < found < check.peak_memory(os.getpid()) and found < check.PEAK, found)
        self.assertIsNone(check.peak_memory(process.pid))

    def test_a_large_or_missing_peak_is_a_failure(self):
        run = check.Run(case(peak=check.PEAK), [])
        with mock.patch.object(check, 'LINUX', True):
            for peak, count in ((check.PEAK, 0), (check.PEAK + 1, 1), (check.BIG, 1), (None, 1)):
                run.peak = peak
                self.assertEqual(len(check.memory_problems(run.case, run)), count, peak)
            self.assertEqual(check.memory_problems(case(), run), [])

    def test_every_case_that_may_grow_has_a_file_limit(self):
        cases = check.group_same_file() + check.group_big()
        self.assertTrue(cases)
        for item in cases:
            self.assertIn('--fsize', check.Run(item).options(Path('/r')), item.name)
        self.assertGreater(check.BIG, check.PEAK)


class RunCaseBase(unittest.TestCase):
    """run_case の流れ(1 つの側の代わりに、作った観測の値を返す)。"""

    def setUp(self):
        base.BACK = base.Back(bash={}, libc={})
        self.addCleanup(setattr, base, 'BACK', None)
        self.root = Path(tempfile.mkdtemp()) / 'case'
        self.addCleanup(shutil.rmtree, self.root.parent, True)

    def run_case(self, c, make):
        calls = []

        def one(now_case, root, legacy, left=None):
            calls.append((now_case, legacy))
            return make(now_case, legacy)
        with mock.patch.object(check, 'one_side', one), mock.patch.object(check, 'fixed_entry', lambda *_: 'x'):
            return check.run_case(c, self.root), calls


class RunCaseTest(RunCaseBase):
    def test_late_runs_are_repeated_and_never_pass(self):
        c = case(deadline='run', ladder=(3, 6, 12))

        def late(now_case, legacy):
            return side(now_case, legacy, code=9)      # 用意の印が無い
        result, calls = self.run_case(c, late)
        self.assertTrue(result.problems)
        self.assertEqual((result.late, [call[0].limit for call in calls]), (3, [3, 6, 12]))

        def late_once(now_case, legacy):
            ready = None if now_case.limit == 3 else 9.5
            term = 9.0 + now_case.limit + 0.1
            return side(now_case, legacy, code=9, marks={('ready', 'run'): ready, ('term', 'run'): term},
                        ended={RUNNER_PID: term + 5}, exited=term + 5.1)
        result, _ = self.run_case(c, late_once)
        self.assertEqual((result.problems, result.late, list(result.slower)), ([], 1, []))

    def test_only_rust_ending_before_the_signal_is_a_failure(self):
        # Rust の側だけが、用意も期限も待たずに終わった回は、「間に合わない回」としてやり直さず、不合格にする。
        c = case(plan=(('ready:run', 'TERM', False),))

        def make(now_case, legacy, late=None):
            value = side(now_case, legacy, code=143 if legacy else 0, sent=[10.0] if legacy else [])
            if not legacy:
                value.run.step, value.run.late = 0, late
            return value
        result, calls = self.run_case(c, make)
        self.assertEqual((result.late, len(calls)), (0, 2))
        self.assertEqual(len(result.problems), 1)
        self.assertIn('Rust だけが早く終わった', result.problems[0])
        # 信号を送る側が遅れた回は、不合格にせずにやり直し、側と理由の種類を残す。
        result, calls = self.run_case(c, lambda now_case, legacy: make(now_case, legacy, '1 回目の 5 秒の待ちの間に、信号を送れなかった'))
        self.assertEqual((result.late, len(calls)), (3, 6))
        self.assertEqual(result.kinds, ['Rust: N 回目の N 秒の待ちの間に、信号を送れなかった'] * 3)
        self.assertNotIn('Rust だけが早く終わった', result.problems[0])

    def sender(self, rounds, when='tick:run', bye=11.0, exited=11.1, lived=11.8, term=None, road=2):
        """信号を送る前に Rust が終わった回を流す。rounds は、回ごとの見回りの時刻の並び(None の回は、信号が届く)。用意の印は 9.5 秒。"""
        c, turn = case(road=road, plan=((when, 'TERM', False),)), iter(rounds)

        def make(now_case, legacy):
            looks = None if legacy else next(turn)
            value = side(now_case, legacy, code=143 if looks is None else 0, sent=[10.0] if looks is None else [],
                         marks={('ready', 'run'): 9.5, ('bye', 'run'): None if looks is None else bye})
            if looks is not None:
                value.run.step, value.run.looks, value.run.exited, value.run.lived = 0, looks, exited, lived
                value.run.marks[('term', 'run')] = term
            return value
        result, _ = self.run_case(c, make)
        return result.late, result.problems

    STEADY = [9.0 + 0.04 * count for count in range(60)]      # 見回りが止まらなかった回
    STALLED = [9.4, 9.52, 11.1]                               # 用意の印を見た後、1.5 秒止まった回

    def test_only_a_stalled_sender_is_tried_again(self):
        self.assertEqual(self.sender([self.STALLED, None]), (1, []))
        self.assertEqual(self.sender([[9.4, 9.52, 10.0, 10.45, 11.1], None]), (1, []), '最後の窓(0.5 秒)を逃した')
        late, problems = self.sender([self.STALLED] * 3)
        self.assertEqual((late, len(problems)), (3, 1))
        self.assertIn('最後まで間に合わない', problems[0])
        self.assertIn('見回りが 1.48 秒止まり、送れる窓を逃した', problems[0])

    def test_rust_ending_early_is_still_a_failure(self):
        # 短い遅れが何度もあって合計が長い回も、やり直さない。ランナーが自分で終わっていない回は、止まっていてもやり直さない。
        short = [9.5 + 0.3 * count for count in range(6)]
        for label, looks, bye in (('見回りは止まっていない', self.STEADY, 11.0), ('窓より短い遅れだけ', short, 11.0),
                                  ('ランナーが残っている', self.STALLED, None), ('窓が無い', self.STALLED, 10.4)):
            late, problems = self.sender([looks], bye=bye)
            self.assertEqual((late, len(problems)), (0, 1), label)
            self.assertIn('Rust だけが早く終わった', problems[0], label)

    def test_a_stall_is_no_excuse_when_rust_did_not_wait(self):
        # 見回りが止まると、本体の終わりに気づくのも遅れる。本体が待っていた証拠は、最後の待ちの印である。
        for label, more in (('最後の待ちが、ランナーの終わりより前に終わった', {'lived': 10.9}), ('待ちの印が無い', {'lived': None}),
                            ('本体が、ランナーを TERM で止めた', {'term': 10.9}),
                            ('道 1 でも、TERM で止めた', {'term': 10.9, 'when': 'ready:run', 'road': 1})):
            late, problems = self.sender([self.STALLED], **more)
            self.assertEqual((late, len(problems)), (0, 1), label)
            self.assertIn('Rust だけが早く終わった', problems[0], label)

    def test_a_missed_window_counts_only_when_no_other_was_seen(self):
        # 3 秒走るランナー(用意 9.5 秒・終わり 12.5 秒)では、窓が 1 秒ごとに来る。
        late = {'bye': 12.5, 'exited': 12.6, 'lived': 13.2}
        first = [9.52] + [10.22 + 0.04 * count for count in range(60)]
        self.assertEqual(self.sender([first], **late)[0], 0, '最初の窓だけを逃し、後の窓を見ていた')
        self.assertEqual(self.sender([[9.5 + 0.04 * count for count in range(45)]], **late)[0], 0, '後の窓だけを逃し、前の窓を見ていた')
        every = [9.52, 10.15, 10.8, 11.45, 12.1]
        self.assertEqual(self.sender([every, None], **late), (1, []), '窓より長い止まりが続いた')
        self.assertEqual(self.sender([[9.52, 10.1, 10.65, 11.2, 11.75, 12.3]], **late)[0], 0, '止まりは、どれも窓より短い')

    def test_a_stall_does_not_hide_rust_ending_early(self):
        late, problems = self.sender([self.STALLED, self.STEADY])
        self.assertEqual((late, len(problems)), (1, 1))
        self.assertIn('Rust だけが早く終わった', problems[0])

    def test_a_ready_signal_can_be_sent_until_the_runner_ends(self):
        self.assertEqual(self.sender([[9.4, 11.1], None], 'ready:run', road=1, lived=None), (1, []))
        self.assertEqual(self.sender([[9.4, 9.8]], 'tick:run', exited=9.8)[0], 0, '本体が、ランナーより先に終わった')
        self.assertEqual(self.sender([[9.4, 10.9, 11.1]], 'ready:run', road=1, lived=None)[0], 0, '1 度でも見ていれば、送れたはずである')

    def test_the_sender_records_every_look(self):
        run = check.Run(case(road=2, plan=(('tick:run', 'TERM', False),)), [])
        process = mock.Mock(pid=MAIN)
        with mock.patch.object(run, 'scan'), mock.patch.object(run, 'reached', return_value=False), \
                mock.patch.object(check, 'now', side_effect=[1.0, 2.5]):
            run.tick(process)
            run.tick(process)
        self.assertEqual(run.looks, [1.0, 2.5])

    def test_the_last_mark_tells_how_long_rust_lived(self):
        process = mock.Mock(pid=MAIN)
        for waits, found in ((([(0, 7), (1, 8)], 0.4), 10.6 + check.NAP_SLACK), (([(1, 7), (0, 8)], 0.4), 9.6), (([], 0.0), None)):
            run = check.Run(case(road=2), [])
            with mock.patch.object(check, 'now', return_value=10.0), mock.patch.object(run, 'waits', return_value=waits), \
                    mock.patch.object(run, 'let_go', side_effect=StopIteration), self.assertRaises(StopIteration):
                run.finish(process, {})
            self.assertEqual(run.lived and round(run.lived, 6), found)

    def test_only_rust_stopped_by_an_unexpected_limit_is_a_failure(self):
        def make(now_case, legacy):
            return side(now_case, legacy, code=0 if legacy else 9, marks={('ready', 'run'): 9.5})
        result, calls = self.run_case(case(), make)
        self.assertEqual((result.late, len(calls)), (0, 2))
        self.assertIn('Rust だけが早く終わった', ''.join(result.problems))

    UNBOUND = OLD_PATH + b': line %d: oe_code\xe3: unbound variable\n'

    def iso(self, line=290, code=1, rust_left=(), rust_code=20, plain_code=20):
        c = case(env={'LOCPATH': '/l', 'LC_ALL': 'en_US.ISO-8859-1'}, eucjp=True)

        def make(now_case, legacy):
            if legacy and now_case.env['LC_ALL'] == 'C':
                return side(now_case, True, code=plain_code)
            if legacy:
                return side(now_case, True, code=code, stderr=self.UNBOUND % line)
            value = side(now_case, False, code=rust_code, left=rust_left)
            for item in value.records['codex']:
                item['env'] = [b'HOME=/h', b'LC_ALL=en_US.ISO-8859-1']
            return value
        return self.run_case(c, make)[0]

    def test_the_accepted_stop_at_line_290(self):
        result = self.iso()
        self.assertEqual((result.problems, result.accepted), ([], True))
        for label, kw in {'行の番号が 290 でない': {'line': 291}, '終了値が 1 でない': {'code': 2}}.items():
            result = self.iso(**kw)
            self.assertTrue(result.problems, label)
            self.assertFalse(result.accepted, label)
        self.assertTrue(self.iso(rust_code=1).problems, 'Rust が C の旧版と違う')
        self.assertTrue(self.iso(rust_left=['codex:run']).problems, '残った物が 1 つ多い')

    def test_leftovers_must_be_equal_for_the_accepted_stop(self):
        self.assertEqual(check.left_problems(['a'], ['a']), [])
        self.assertTrue(check.left_problems(['a'], []))
        self.assertTrue(check.left_problems([], ['a']))

    def test_the_accepted_count_is_fixed(self):
        self.assertEqual(check.accepted_problems(check.ACCEPTED_290), [])
        self.assertTrue(check.accepted_problems(check.ACCEPTED_290 - 1))
        self.assertTrue(check.accepted_problems(check.ACCEPTED_290 + 1))
        cases = [c for c in check.group_charsets() if c.label.startswith('想定外の失敗')
                 and 'ISO-8859-' in c.label and 'ISO-8859-3]' not in c.label]
        self.assertEqual(len(cases), check.ACCEPTED_290)


class NoticeTest(RunCaseBase):
    """道具が信号で死んだときの知らせの行(認めた差は、行の番号と命令の字面だけ)。"""

    OLD, RUST = check.notice_line(149, 'KILL', b'exit 0'), check.notice_line(150, 'KILL', check.RM_RUST)

    def stderr_run(self, old=(OLD,), rust=(RUST,), rust_code=0, tail=b'', where='stderr', extra=(), died=(1, 1), mode=0o644):
        want = [b'E\n' + line + b'\n' for line in (self.OLD, self.RUST)] if where == 'raw.err' else [self.OLD, self.RUST]
        c = case(notice=check.Notice('rm-何も消さない', *want, where), dying=check.Dying('rm', 'KILL'))

        def make(now_case, legacy):
            lines = b''.join(line + b'\n' for line in (old if legacy else rust))
            value = side(now_case, legacy, code=0 if legacy else rust_code)
            value.run.died = died[0 if legacy else 1]
            if where == 'raw.err':      # Run.before_mask が番号を伏せた後の形
                value.tree['home/dev-workflow/implement-abcdef/raw.err'] = (
                    'file', 0o600 if legacy else 0o600 & mode, b'E\n' + lines + (b'' if legacy else tail))
            else:
                text = lines.replace(b'<pid>', b'%5d' % TIMEOUT_PID) + (b'' if legacy else tail)
                value.stderr = text.replace(b'implement-agent.sh', OLD_PATH) if legacy else text
            if not legacy:
                value.tree.update(dict(extra))
            return value
        return self.run_case(c, make)[0]

    def test_the_fixed_lines_pass_and_are_counted(self):
        for where in ('stderr', 'raw.err'):
            result = self.stderr_run(where=where)
            self.assertEqual((result.problems, result.noticed), ([], 'rm-何も消さない'), where)

    def test_any_other_difference_is_found(self):
        other = check.notice_line(150, 'KILL', b'cat "$RAW_OUT"')
        for where in ('stderr', 'raw.err'):
            for label, kw in {
                    'Rust の行が無い': {'rust': ()}, '旧版の行が無い': {'old': ()}, 'Rust が旧版と同じ': {'rust': (self.OLD,)},
                    'Rust の字面が違う': {'rust': (other,)}, '旧版の字面が違う': {'old': (other,)}, '行が 2 つ': {'rust': (self.RUST,) * 2},
                    'ほかの行が増える': {'tail': b'x\n'}, '終了値が違う': {'rust_code': 1}, 'ファイルが 1 つ多い': {'extra': [('y', ('file', 0o644, b''))]},
                    '死んだ回数が違う': {'died': (1, 0)}, '1 回も死なない': {'died': (0, 0)}}.items():
                self.assertTrue(self.stderr_run(where=where, **kw).problems, f'{where}: {label}')
        self.assertTrue(self.stderr_run(where='raw.err', mode=0o400).problems, '残った raw.err の権限')

    def test_the_counts_are_fixed(self):
        cases = [c for c in check.all_cases() if c.notice]
        self.assertEqual(dict(collections.Counter(c.notice.kind for c in cases)), check.ACCEPTED_NOTICES)
        self.assertTrue(all(c.group == '知らせの行' for c in cases))
        self.assertEqual(check.noticed_problems(dict(check.ACCEPTED_NOTICES)), [])
        for kind in check.ACCEPTED_NOTICES:
            for step in (-1, 1):
                self.assertTrue(check.noticed_problems({**check.ACCEPTED_NOTICES, kind: check.ACCEPTED_NOTICES[kind] + step}))

    def test_a_line_only_on_one_side_is_found_without_a_fixed_difference(self):
        """行の有無が違う形は、認めた差に入れていない(中止の INT の後など)。"""
        for name in ('rmの間の信号-正常(本実行)[INT]-道1', 'rmの間の信号-中止INT[INT]-道2', '中止の後のrm-すぐ止まる[INT]-道2',
                     'catの間の中止の後のrm-out-cat[INT]', 'rmが送る信号-中止TERM[TERM]-道1', 'grepの間の信号-語[INT]'):
            found = [c for c in check.all_cases() if c.label == name]
            self.assertEqual([(c.notice, c.dying is not None) for c in found], [(None, True)], name)
        c = case(dying=check.Dying('rm', 'KILL'))

        def make(shown):
            def one(now_case, legacy):
                value = side(now_case, legacy)
                value.run.died = 1
                line = self.OLD if legacy else self.RUST
                value.stderr = (line.replace(b'<pid>', b'%5d' % TIMEOUT_PID) + b'\n') if shown[0 if legacy else 1] else b''
                value.stderr = value.stderr.replace(b'implement-agent.sh', OLD_PATH) if legacy else value.stderr
                return value
            return one
        for shown in ((True, False), (False, True)):
            result = self.run_case(c, make(shown))[0]
            self.assertTrue(result.problems, shown)
            self.assertEqual(tuple(result.shown), shown)
        result = self.run_case(c, make((False, False)))[0]
        self.assertEqual((result.problems, tuple(result.shown)), ([], (False, False)))

    def test_expanded_values_in_a_notice_are_found(self):
        def rust(command):
            return side(legacy=False, stderr=check.notice_line(150, 'XFSZ', command, True).replace(b'<pid>', b'  300') + b'\n')
        self.assertEqual(check.notice_problems(rust(check.RM_RUST)), [])
        for command in (b'rm -rf "/home/x"', b'cat "$RAW_OUT" himitsu-prompt', b'himitsu-env', b''):
            self.assertTrue(check.notice_problems(rust(command)), command)
        logged = side(legacy=False, log=b'x\n' + check.notice_line(526, 'KILL', b'codex himitsu') + b'\n')
        self.assertTrue(check.notice_problems(logged))

    def test_the_command_texts_are_written_in_the_old_script(self):
        """bash の書き直し(空白・`1>&9`・`7>&-` の前の空白)を除くと、どの字面も旧版の本文に在る。"""
        def plain(text):
            return re.sub(rb'\s+', b'', text).replace(b'1>&9', b'>&9').replace(b'>/dev/null2>&1', b'>/dev/null2>&1')
        source = plain(base.OLD.read_bytes())
        for command in check.NOTICE_COMMANDS:
            self.assertIn(plain(command), source, command)


class TruncatedTest(unittest.TestCase):
    """値の中の切れた字: Rust だけを、固定した期待値と比べる。"""

    VALUE = b'x\\\xe3\\y'

    def side(self, folder, note=None, before=(), code=0, log=b'log\n', stderr=None):
        value = side(legacy=False, code=code)
        value.run.root = Path('/r')
        note = folder if note is None else note
        value.stderr = 'NOTE: ログ: /r/D/'.encode() + note + b'/log.md\n' if stderr is None else stderr
        initial = {(b'D/' + name + b'/log.md').decode('utf-8', 'surrogateescape'): ('file', 0o644, 'b') for name in before}
        made = {(b'D/' + folder + b'/log.md').decode('utf-8', 'surrogateescape'): ('file', 0o644, log)}
        value.masked = base.Masked(value.stdout, value.stderr, {**initial, **made}, initial, [], [])
        return value

    def problems(self, taken=None, **kw):
        folder = kw.pop('folder', self.VALUE + b'/in')
        return check.truncated_problems(self.VALUE, taken, self.side(folder, **kw), self.side(b'x\\z/in'))

    def test_one_value_is_used_everywhere(self):
        self.assertEqual(self.problems(), [])
        self.assertEqual(self.problems('cut', before=(b'x\\',)), [])

    def test_differences_are_found(self):
        self.assertTrue(self.problems(folder=b'x\\'), '切れた名前の場所に作る')
        self.assertTrue(self.problems(note=b'x\\'), 'NOTE の場所が違う')
        self.assertTrue(self.problems(log=b'other\n'), 'ログの中身が違う')
        self.assertTrue(self.problems(code=2), '終了値が違う')
        self.assertTrue(self.problems('given', before=(self.VALUE + b'/in',)), '先に在るのに止まらない')
        self.assertTrue(self.problems('cut'), '先に在ったファイルが無い')


class ListTest(unittest.TestCase):
    def test_case_lists_are_fixed(self):
        cases = check.all_cases()
        fixed = json.loads(check.CASE_LISTS.read_text(encoding='utf-8'))
        self.assertEqual(check.case_lists(cases), fixed)
        self.assertNotEqual(check.case_lists(cases[1:]), fixed)

    def test_every_case_is_fixed_or_listed_for_mac(self):
        data = check.load_fixed()
        names = {c.name for c in check.all_cases()}
        parts = [set(data[key]) for key in ('cases', 'itself', 'unperformed')]
        self.assertEqual(set().union(*parts), names)
        self.assertEqual(sum(map(len, parts)), len(names))
        self.assertEqual([len(part) for part in parts], [501, check.MAC_LOG_COUNT, 2944])
        self.assertTrue(all(reason for reason in data['unperformed'].values()))

    def test_a_changed_fixed_result_is_found(self):
        data = check.load_fixed()
        itself = {name: {**entry, 'itself': True} for name, entry in data['itself'].items()}
        packed = {**data['cases'], **itself, **data['unperformed']}
        self.assertEqual(check.check_fixed(packed), [])
        name = sorted(data['cases'])[0]
        changed = json.loads(json.dumps(data['cases'][name]))
        changed['returncode'] = 99
        self.assertTrue(check.check_fixed({**packed, name: changed}))
        self.assertTrue(check.check_fixed({k: v for k, v in packed.items() if k != name}))
        self.assertTrue(check.check_fixed({**packed, **data['itself']}), 'Mac だけの差が、ふつうの合格に数えられる')
        self.assertTrue(check.check_fixed({**packed, name: {**data['cases'][name], 'itself': True}}), '認めた形が増える')

    def test_rust_is_compared_with_the_fixed_result(self):
        """Mac の経路: 固定期待から作った旧版の側と違えば不合格。"""
        base.BACK = base.Back(bash={}, libc={})
        self.addCleanup(setattr, base, 'BACK', None)
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        c = case(road=2)
        records = {'codex': [record(ppid=MAIN, pgid=b'%d' % RUNNER_PID)]}
        old = side(c, records=copy.deepcopy(records))
        old.masked = base.mask_side(c, root, old)
        entry = check.fixed_entry(c, root, old)
        self.assertIsInstance(entry, dict)
        entry = json.loads(json.dumps(entry))

        def compare(rust):
            rust.masked = base.mask_side(c, root, rust)
            return base.compare_sides(c, root, check.fixed_side(entry, root, rust), rust, None, check.compare_tools)
        self.assertEqual(compare(side(c, False, records=copy.deepcopy(records))), [])
        self.assertTrue(compare(side(c, False, records=copy.deepcopy(records), code=1)))
        self.assertTrue(compare(side(c, False, records=copy.deepcopy(records), left=['codex:run'])))
        records['codex'][0]['fds'].append(b'7 file w /x')
        self.assertTrue(compare(side(c, False, records=records)))


class RetryTest(unittest.TestCase):
    """やり直しで期限が延びた回と、最初の期限で作った固定期待の比べ方(#620)。"""

    def setUp(self):
        base.BACK = base.Back(bash={}, libc={})
        self.addCleanup(setattr, base, 'BACK', None)
        self.root = Path(tempfile.mkdtemp()) / 'case'
        self.addCleanup(shutil.rmtree, self.root.parent, True)

    def flow(self, late=0, expected=None, shown=lambda limit: limit, logged=lambda limit: limit, late_side=False, stage='run', old_only=False):
        """始めの late 回だけ、late_side の側(既定は Rust)の後始末の子が 20 ミリ秒生きて止められた形で流す。"""
        def one(now_case, root, legacy, left=None):
            limit, start = now_case.limit, 9.0
            slow = legacy is late_side and limit in (3, 6, 12)[:late]
            say, log = (shown(limit), logged(limit)) if not legacy else (limit, limit)
            what = 'が本実行で' if stage == 'run' else 'がプローブに'
            times = f'プローブ 60 秒 / 本実行 {log}' if stage == 'run' else f'プローブ {log} 秒 / 本実行 1800'
            value = side(now_case, legacy, code=9, stdout=b'', waits=[*[(1, 1)] * limit, (check.GRACE, 1)],
                         stderr=f"ERROR [{stage}-timeout] ランナー 'codex' {what} {say} 秒以内に終わらない\n".encode(),
                         log=base.LOG_LEAD + f'\n- タイムアウト: ヘルプ照合 20 秒 / {times} 秒(TERM → 5 秒 → KILL)\n'.encode(),
                         records={'codex': [record(stage, ppid=MAIN, pgid=b'%d' % RUNNER_PID)]},
                         marks={('ready', stage): 9.5, ('term', stage): start + limit + 0.1, ('killed', stage): 0.02 if slow else None},
                         ended={RUNNER_PID: start + limit + 5.1}, exited=start + limit + 5.2)
            value.initial = {'work': value.tree['work']}
            value.masked = base.mask_side(now_case, root, value)
            return value
        with mock.patch.object(check, 'one_side', one):
            if old_only:
                return check.old_once(case(road=2, deadline=stage, ladder=(3, 6, 12)), self.root)
            return check.run_case(case(road=2, deadline=stage, ladder=(3, 6, 12)), self.root, expected)

    def test_the_old_side_alone_does_not_waver_with_the_retries(self):
        for stage in ('probe', 'run'):
            with self.subTest(stage=stage):
                value, _ = self.flow(late_side=True, stage=stage, old_only=True)
                self.assertIsNotNone(value)
                for late in (1, 2):
                    self.assertEqual(self.flow(late, late_side=True, stage=stage, old_only=True), (value, late))

    def test_the_fixed_result_does_not_depend_on_the_retries(self):
        for stage in ('probe', 'run'):
            with self.subTest(stage=stage):
                first = self.flow(stage=stage)
                self.assertEqual(first.problems, [])
                self.assertIsInstance(first.entry, dict, first.entry)
                for late in (1, 2):
                    for late_side in (False, True):      # 旧版の側がやり直しの理由になる回もある
                        again = self.flow(late, late_side=late_side, stage=stage)
                        self.assertEqual((again.problems, again.late, again.entry), ([], late, first.entry))

    def test_rust_passes_after_a_retry_and_a_wrong_number_is_found(self):
        for stage in ('probe', 'run'):
            with self.subTest(stage=stage):
                fixed = json.loads(json.dumps(self.flow(stage=stage).entry))
                for late in (0, 1, 2):
                    result = self.flow(late, fixed, stage=stage)
                    self.assertEqual((result.problems, result.late), ([], late))
                    for wrong in (lambda limit: 3 if limit > 3 else 6, lambda limit: limit + 1, lambda limit: 60):
                        for place in ('shown', 'logged'):
                            self.assertTrue(self.flow(late, fixed, stage=stage, **{place: wrong}).problems, (late, place))
                self.assertIn('用意が最後まで間に合わない', self.flow(3, fixed, stage=stage).problems[0])


class MacTest(unittest.TestCase):
    """Mac の実機(2026-12-27)で見つけた比較器の誤りと、認めた Mac だけの差の守り。"""

    LINES = [b"rm: cannot remove '/r/%s': Permission denied\n" % name for name in (b'raw.txt', b'probe.err', b'help.txt')]

    def masked(self, log):
        found = side(log=log)
        return base.mask_side(case(), Path('/r'), found)

    def test_only_the_order_of_the_removed_names_is_free(self):
        """`rm` の失敗の行は、フォルダを読む順に出る。並びだけが違えば同じ、行が 1 つでも違えば違う。"""
        first, second = self.masked(b'E\n' + b''.join(self.LINES)), self.masked(b'E\n' + b''.join(self.LINES[::-1]))
        self.assertNotEqual(first.tree, second.tree, 'Linux の比べ方は、並びも比べる')
        self.assertEqual(first.removals, second.removals)
        for lines in (self.LINES[:2], self.LINES + self.LINES[:1], [*self.LINES[:2], self.LINES[2].replace(b'help', b'hell')]):
            self.assertNotEqual(first.removals, self.masked(b'E\n' + b''.join(lines)).removals)
        self.assertNotEqual(first.removals, self.masked(b''.join(self.LINES) + b'E\n').removals, '前後の行の位置')
        self.assertEqual(self.masked(b'E\n' + self.LINES[0]).removals, {})

    def test_the_fixed_result_and_rust_use_the_same_order(self):
        c = case(road=2)
        records = {'codex': [record(ppid=MAIN, pgid=b'%d' % RUNNER_PID)]}
        root = Path('/r')

        def made(lines, legacy):
            found = side(c, legacy, records=copy.deepcopy(records), log=b''.join(lines))
            found.initial = {'work': found.tree['work']}
            found.masked = base.mask_side(c, root, found)
            return found
        with mock.patch.object(base, 'BACK', base.Back(bash={}, libc={})):
            entry = json.loads(json.dumps(check.fixed_entry(c, root, made(self.LINES, True))))
            for lines, same in ((self.LINES[::-1], True), (self.LINES[:2], False)):
                rust = made(lines, False)
                old = check.fixed_side(entry, root, rust)
                check.sort_fixed_removals(rust)
                self.assertEqual(old.masked.tree == rust.masked.tree, same)

    def test_a_difference_shows_the_small_file(self):
        with mock.patch.object(base, 'BACK', base.Back(bash={}, libc={})):
            found = base.compare_sides(case(), Path('/r'), side(log=b'abc\n'), side(legacy=False, log=b'abd\n'), None, check.compare_tools)
            self.assertTrue(any("b'abc\\n'" in item and "b'abd\\n'" in item for item in found), found)
            large = base.compare_sides(case(), Path('/r'), side(), side(legacy=False, log=b'x' * (base.SMALL + 1)), None, check.compare_tools)
            self.assertFalse(any('xxxx' in item for item in large))

    def test_the_old_script_never_runs_on_mac_for_the_same_file(self):
        same = [c for c in [*check.all_cases(), *check.mac_same_cases()] if c.group in check.SAME_FILE_GROUPS]
        self.assertEqual(len(same), 58 + check.MAC_SAME_COUNT)
        # ほかの群に、保護領域の出力のファイルを link に替える台本が紛れていないこと。
        linked = re.compile(r'\bln\b.*(raw|probe)\.(txt|err)')
        others = [c for c in check.all_cases() if c.group not in check.SAME_FILE_GROUPS]
        self.assertEqual([c.name for c in others if any(linked.search(text) for text in (c.acts or {}).values())], [])
        self.assertTrue(all(any(linked.search(text) for text in c.acts.values()) for c in same))
        with mock.patch.object(check, 'flow_side', side_effect=AssertionError('流した')) as flow:
            for c in same:
                for patch in (mock.patch.object(base, 'LINUX', False), mock.patch.object(sys, 'platform', 'darwin')):
                    with patch, self.assertRaisesRegex(AssertionError, 'Mac で旧版を流してはいけない'):
                        check.one_side(c, Path('/r'), True)
                with mock.patch.object(base, 'LINUX', True), mock.patch.object(sys, 'platform', 'linux'), \
                        self.assertRaisesRegex(AssertionError, '上限の無い'):
                    check.check_legacy_allowed(check.dataclasses.replace(c, cap=None))
            self.assertEqual(flow.call_count, 0)

    def test_the_cases_that_write_to_the_log_are_fixed(self):
        names = {f'同じファイル/{name}をログのsymlinkに-失敗-道2' for name in ('raw.txt', 'raw.err', 'probe.txt', 'probe.err')}
        names |= {f'同じファイル/raw.txtをログの{how}に-中止-道2' for how in check.LINKS}
        self.assertEqual(set(check.load_fixed()['itself']), names)
        for c in check.all_cases():
            if c.name in names:
                self.assertIs(c.expect, check.kept_log)
        lead = base.LOG_LEAD
        self.assertEqual(check.kept_log(side(log=lead + b'x\n'), None, True), [])
        for log in (b'', b'x\n', lead + b'x\n' + lead + b'x\n'):
            self.assertTrue(check.kept_log(side(log=log), None, False), 'ログの中身が失われたか、重なった')

    @unittest.skipUnless(shutil.which('cc'), 'cc が要る')
    def test_a_cat_onto_itself_is_recorded(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ('obs/bin', 'obs/log', 'obs/points', 'stop'):
                (root / name).mkdir(parents=True)
            subprocess.run(['cc', '-O2', '-w', '-o', str(root / 'obs/bin/cat'), str(base.FIXTURES / 'observer.c')], check=True)
            (root / 'obs/conf').write_text(f'real.cat={shutil.which("true")}\nlog={root}/obs/log\nstop=none\nnth=1\nstopdir={root}/stop\n')
            (root / 'a').write_text('a\n')
            (root / 'b').write_text('a\n')
            (root / 'empty').write_text('')
            (root / 'link').symlink_to('a')
            os.link(root / 'a', root / 'hard')
            for index, (source, target, same) in enumerate((('a', 'a', True), ('link', 'a', True), ('hard', 'a', True), ('b', 'a', False),
                                                            ('empty', 'empty', False)), 1):
                with open(root / target, 'ab') as output:
                    subprocess.run([str(root / 'obs/bin/cat'), source], cwd=root, stdout=output, check=True)
                found = base.read_record(root / f'obs/log/cat.{index}')
                self.assertEqual(check.copies_onto_itself(side(records={'cat': [found]})), same, (source, target))

    def test_the_mac_only_cases_are_fixed(self):
        data = check.load_fixed(check.MAC_SAME_FILE)
        cases = check.mac_same_cases()
        self.assertEqual(sorted(c.name for c in cases), data['names'])
        self.assertEqual((len(cases), data['count'], sorted(data['cases'])), (12, 12, data['names']))
        self.assertFalse({c.name for c in cases} & {c.name for c in check.all_cases()})
        for c in cases:
            entry = data['cases'][c.name]
            quiet = {'中止': 143, 'プローブの失敗': 6, '想定外の失敗': 20}.get(c.name.split('-')[-2])
            self.assertEqual(entry['returncode'], quiet or 20)
            self.assertEqual('input file is output file' in entry['stderr'], quiet is None, '文を捨てる 3 か所だけ、文が出ない')
            content = b'hello\n' if '位置0' in c.name else check.FULL_STDOUT
            self.assertEqual(entry['stdout'].encode(), content)
            self.assertEqual(c.expect(side(stdout=content), None, False), [])
            for lost in (b'', content[:-1], content + content):
                self.assertTrue(c.expect(side(stdout=lost), None, False), '生出力の中身が変わった')
        with mock.patch.object(check, 'in_lanes', side_effect=AssertionError('流した')), \
                mock.patch.object(check, 'mac_same_cases', return_value=cases[1:]):
            self.assertEqual(check.run_mac_same(Path('/r'), 1, 1, False)[1], len(cases) - 1, '件が減ったら、流さずに不合格')

    @unittest.skipUnless(shutil.which('cc'), 'cc が要る')
    def test_the_runner_finds_its_folder_through_a_relative_link(self):
        """Mac は、起動に使われたパスをそのまま返す。相対の symlink で起動しても、偽のランナーが設定を見つけること。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ('obs/bin', 'obs/log', 'obs/act', 'stop', 'work/rel'):
                (root / name).mkdir(parents=True)
            subprocess.run(['cc', '-O2', '-w', '-DOBSERVER_TEST_EXE', '-o', str(root / 'obs/bin/codex'),
                            str(check.FIXTURES / 'runner.c')], check=True)
            (root / 'obs/conf').write_text(f'log={root}/obs/log\nstop=none\nnth=1\nstopdir={root}/stop\n')
            (root / 'work/rel/codex').symlink_to(root / 'obs/bin/codex')
            for given, code in (('rel/codex', 0), (str(root / 'work/rel/codex'), 0), ('rel/none', 125)):
                done = subprocess.run(['rel/codex', '--help'], cwd=root / 'work', capture_output=True, timeout=30,
                                      env={'OBSERVER_TEST_EXE': given})
                self.assertEqual(done.returncode, code, (given, done.stderr))
                self.assertEqual(b'--sandbox' in done.stdout, code == 0)
            # この機械の本物の経路(Mac の自己検査では、_NSGetExecutablePath を通る)。
            subprocess.run(['cc', '-O2', '-w', '-o', str(root / 'obs/bin/codex'), str(check.FIXTURES / 'runner.c')], check=True)
            done = subprocess.run(['rel/codex', '--help'], cwd=root / 'work', capture_output=True, timeout=30)
            self.assertEqual((done.returncode, b'--sandbox' in done.stdout), (0, True), done.stderr)


class MutationListTest(unittest.TestCase):
    def test_every_older_mutation_still_applies_to_exactly_one_place(self):
        # R4X-1・R4X-2 の変異も、Rust を直した後に字面が古いまま残っていないこと(変異は手元だけで流すので、ここで早く見つける)。
        folder, _, expected, groups, _ = mutations.SETS['args']
        for item in mutations.load(folder, expected, groups):
            with self.subTest(name=item['name']):
                self.assertEqual((mutations.ROOT / item['file']).read_text(encoding='utf-8').count(item['old']), 1)

    def test_every_mutation_applies_once_and_aims_at_cases(self):
        """変異の数と群、置き換える字面が 1 か所だけに在ること、狙ったケースが在ることを、組み立てずに確かめる。"""
        folder, _, expected, groups, _ = mutations.SETS['run']
        items = mutations.load(folder, expected, groups)
        cases = check.all_cases()
        self.assertEqual({c.group for c in cases}, set(groups))
        for item in items:
            with self.subTest(name=item['name']):
                source = (mutations.ROOT / item['file']).read_text(encoding='utf-8')
                self.assertEqual(source.count(item['old']), 1)
                self.assertNotEqual(item['old'], item['new'])
                self.assertTrue([c for c in cases if c.group == item['group'] and item.get('case', '') in c.name])


class KillTreeTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which('cc') and shutil.which('bash') and shutil.which('pkill'), 'cc・bash・pkill が要る')
    def test_one_kill_tree_leaves_one_mark(self):
        """旧版の `kill_tree` を 1 回流すと、5 秒の待ちの印が 1 つだけ増える。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ('obs/bin', 'obs/log', 'obs/points', 'stop'):
                (root / name).mkdir(parents=True)
            subprocess.run(['cc', '-O2', '-w', '-o', str(root / 'obs/bin/sleep'),
                            str(base.FIXTURES / 'observer.c')], check=True)
            (root / 'obs/conf').write_text(f'real.sleep={shutil.which("sleep")}\nlog={root}/obs/log\nstop=none\nnth=1\n'
                                           f'stopdir={root}/stop\n')
            body = re.search(r'^kill_tree\(\) \{.*?^\}$', base.OLD.read_text(encoding='utf-8'), re.S | re.M).group(0)
            script = f'KILL_GRACE=5\n{body}\nset -m\n/bin/sleep 60 &\nkill_tree $!\n'
            subprocess.run(['bash', '-c', script], check=False, capture_output=True, timeout=60,
                           env={'PATH': f'{root}/obs/bin:{os.environ["PATH"]}'})
            lines = (root / 'stop/waits').read_text().splitlines()
            self.assertEqual([line.split()[0] for line in lines], ['5'])


if __name__ == '__main__':
    unittest.main()
