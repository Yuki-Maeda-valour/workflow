#!/usr/bin/env python3
"""check_r4h3.py 自身の検査。違いを見落とす形・件数の不足・逆向きの差・前提の外の誤った判定・子の失敗が、失敗になることを確かめる。

`check_r4h3.py` が、組の 1 つとして流す(単独では流さない。Rust の実行ファイルと一時フォルダを比較器から受け取るため)。
旧版の写しを 1 か所ずつ変えた物を見つけることは、比較器の組「壊した旧版」が確かめる。
"""
import contextlib
import copy
import itertools
import json
import os
from pathlib import Path
import re
import select
import signal
import sys
import threading
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
HOST_CHECK = ROOT / 'native/crates/cli/src/commands/host_check'

subject = None   # check_r4h3.py のモジュール
FIXTURE = None   # Rust の検査用の実行ファイル
WORK = None      # 比較器の一時フォルダの中の、この組のフォルダ
NUMBERS = itertools.count()

OK = (0, b'out\n', b'')
STOPPED = (20, b'', 'ERROR [host-check] 止めた\n'.encode())


class Base(unittest.TestCase):
    def setUp(self):
        self.folder = WORK / f'self-{next(NUMBERS)}'
        self.folder.mkdir()

    def checker(self, fixture=None, **values):
        return subject.Checker(fixture or FIXTURE, self.folder / f'c{next(NUMBERS)}', **values)

    def run_of(self, command='grants', name='場面', **values):
        return subject.Run(name, subject.command_args(command, '/none/environment.json', 'a' * 64), {}, None, **values)

    def fails(self, text, function, *args, **values):
        with self.assertRaisesRegex(subject.Mismatch, text):
            function(*args, **values)


class CountTests(Base):
    """件数の不足・0 件・多すぎは、どれも合格にしない。"""

    def full(self, mac=False):
        checker = self.checker()
        counts = {**subject.EXPECTED_COUNTS, **(subject.EXPECTED_COUNTS_MAC if mac else {}), 'C': len(subject.MAKERS) * subject.BLOCK * subject.BLOCKS}
        checker.counts.update({name: count for name, count in counts.items() if count})
        checker.excluded.update(subject.EXCLUDED_CASES)
        checker.approved.update(subject.APPROVED_CASES)
        checker.copies.update(subject.COPY_CASES)
        checker.not_run = list(subject.ODD_NAMES) if mac else []
        checker.scenes, checker.mutants = subject.OLD_TEST_SCENES, (subject.MUTANTS['always'], subject.MUTANTS['all'])
        return checker

    def test_expected_counts_pass(self):
        for mac in (False, True):
            with mock.patch.object(subject, 'MAC', mac):
                subject.check_counts(self.full(mac), 1)

    def test_every_count_is_checked(self):
        with mock.patch.object(subject, 'MAC', False):
            for field in ('counts', 'excluded', 'approved', 'copies'):
                for name in list(getattr(self.full(), field)):
                    for change in (-1, 1, None):
                        checker = self.full()
                        counter = getattr(checker, field)
                        if change is None:
                            del counter[name]
                        else:
                            counter[name] += change
                        with self.subTest(field=field, name=name, change=change):
                            self.fails('違う', subject.check_counts, checker, 1)
                checker = self.full()
                getattr(checker, field)['新しい種類'] += 1
                self.fails('違う', subject.check_counts, checker, 1)
            for change in ({'scenes': 0}, {'scenes': 52}, {'mutants': (0, 184)}, {'mutants': (55, 184)}, {'mutants': (56, 183)}, {'not_run': ['x']}):
                checker = self.full()
                vars(checker).update(change)
                with self.subTest(change=change):
                    self.fails('違う', subject.check_counts, checker, 1)
            self.fails('違う', subject.check_counts, self.full(), 2)
            self.fails('違う', subject.check_counts, self.full(), 1, 'all')

    def test_names_that_cannot_be_made_are_only_for_mac(self):
        with mock.patch.object(subject, 'MAC', False):
            self.fails('違う', subject.check_counts, self.full(True), 1)
        with mock.patch.object(subject, 'MAC', True):
            self.fails('違う', subject.check_counts, self.full(False), 1)

    def test_floors_and_raises(self):
        checker = self.checker()
        for op, floors in subject.FLOORS.items():
            checker.kinds['C', op].update(floors)
        subject.check_floors(checker, 1)
        self.fails('下限', subject.check_floors, checker, 2)
        op, floors = next(iter(subject.FLOORS.items()))
        checker.kinds['C', op][next(iter(floors))] -= 1
        self.fails('下限', subject.check_floors, checker, 1)
        sites = subject.raise_sites(subject.LEGACY.read_text(encoding='utf-8'))
        self.fails('', subject.check_raises, set(), sites)

    def test_at_least_forty_broken_copies_every_time(self):
        self.assertGreaterEqual(subject.MUTANTS['always'], 40)


class JudgeTests(Base):
    """1 回の起動の、旧版と Rust の照らし方。"""

    def test_same_results_are_counted(self):
        checker = self.checker()
        for outcome in (OK, STOPPED):
            subject.judge_run(checker, 'x', self.run_of(), outcome, outcome)
        self.assertEqual(checker.counts, {'x': 2})
        self.assertEqual(checker.kinds['x', 'grants'], {'ok': 1, '止めた': 1})

    def test_any_difference_fails(self):
        checker = self.checker()
        for old, new in itertools.permutations([OK, STOPPED, (0, b'out', b''), (0, b'out\n', b'w'), (20, b'out\n', b''), (20, b'', STOPPED[2] + b'x')], 2):
            self.fails('が違う', subject.judge_run, checker, 'x', self.run_of(), old, new)
        self.assertFalse(checker.counts)

    def test_same_crash_is_not_a_match(self):
        for code in (1, 2, 99, 101, 134, -6, -9):
            self.fails('終了コード', subject.judge_run, self.checker(), 'x', self.run_of(), (code, b'', b''), (code, b'', b''))

    def test_marks_in_output(self):
        mark = subject.MARK.encode()
        for outcome in ((0, mark, b''), (20, b'', mark)):
            self.fails('値の印', subject.judge_run, self.checker(), 'x', self.run_of(), outcome, outcome)
        # パスと公開名を出す場面でも、許すのは標準出力だけ。
        subject.judge_run(self.checker(), 'x', self.run_of(shown=True), (0, mark, b''), (0, mark, b''))
        self.fails('値の印', subject.judge_run, self.checker(), 'x', self.run_of(shown=True), (20, b'', mark), (20, b'', mark))

    def test_function_rows(self):
        checker = self.checker()
        row = {'id': 0, 'op': 'fixed_host_policy', 'args': {}}
        checker.judge('x', row, {'id': 0, 'ok': 1, 'lines': []}, {'id': 0, 'ok': 1})
        for new in ({'id': 0, 'ok': 2}, {'id': 0, 'error': ['Stop', []]}, {'id': 0}, {'id': 0, 'ok': 1, 'more': 1}):
            self.fails('が違う', checker.judge, 'x', row, {'id': 0, 'ok': 1, 'lines': []}, new)

    def test_interrupt(self):
        trace = b'Traceback (most recent call last):\n  File "x"\nKeyboardInterrupt\n'
        good = (-signal.SIGINT, b'a', b'b\n' + trace)
        checker, run = self.checker(), self.run_of()
        subject.judge_interrupt(checker, 'x', run, good, good)
        self.assertEqual(checker.counts, {'x': 1})
        bad = ((130, b'a', b'b\n' + trace), (0, b'a', b'b\n' + trace), (-signal.SIGINT, b'', b'b\n' + trace), (-signal.SIGINT, b'a', trace), (-signal.SIGINT, b'a', b'b\n'), (-signal.SIGINT, b'a', b'b\n' + trace + b'x\n'),
               (-signal.SIGINT, b'a', b'b\n' + trace.replace(b'"x"', subject.MARK.encode())))
        for new in bad:
            self.fails('SIGINT', subject.judge_interrupt, checker, 'x', run, good, new)
        for old in bad[:2]:
            self.fails('SIGINT', subject.judge_interrupt, checker, 'x', run, old, good)

    def test_directory_as_stdin(self):
        fatal = lambda thread: (1, b'', b'Fatal Python error: x\n\nCurrent thread 0x%s (most recent call first):\n<no Python frame>\n' % thread)
        checker = self.checker()
        subject.judge_directory(checker, fatal(b'00007f0000000001'), fatal(b'00007f0000000002'))
        for old, new in ((fatal(b'00007f0000000001'), fatal(b'1')), (fatal(b'1'), fatal(b'1')), (OK, OK), (fatal(b'00007f0000000001'), (1, b'', b'')), (fatal(b'00007f0000000001'), (0, *fatal(b'00007f0000000001')[1:]))):
            self.fails('フォルダの fd 0', subject.judge_directory, checker, old, new)

    def test_changed_folder_fails(self):
        checker = self.checker()
        base = self.folder / 'bed'
        base.mkdir()
        checker.launch = lambda side, run: (base / 'left').write_text('x') and OK
        self.fails('フォルダを変えた', subject.compare_runs, checker, 'x', [base], [self.run_of()])


class ApprovedTests(Base):
    """認めた差は、固定の一覧だけ。逆向きの差と、一覧に無い差は失敗にする。"""

    def yaml(self, new, without, crossed=False, command='grants'):
        checker = self.checker()
        subject.judge_no_yaml(checker, self.run_of(command), new, without, crossed)
        return dict(checker.approved)

    def test_no_yaml(self):
        on, off = (0, b'files=1 yaml=on\n', b''), (0, b'files=1 yaml=off\n', b'')
        refused = (20, b'', (subject.PREFIX + subject.CROSS_REFUSAL).encode())
        self.assertEqual(self.yaml(on, off), {'PyYAML が無い旧版: `yaml=on` と `yaml=off`': 1})
        self.assertEqual(self.yaml(refused, off, True), {'PyYAML が無い旧版: 照らし合わせが止める入力': 1})
        self.assertEqual(self.yaml(refused, refused), {})
        self.assertEqual(self.yaml(OK, OK, command='component-policy'), {})
        # 逆向き: PyYAML が無い旧版だけが止める。
        for command in subject.COMMANDS:
            self.fails('逆向き', self.yaml, on, refused, command=command)
        # 一覧に無い差。
        wrong = [(off, on, False, 'grants'), (on, (0, b'files=2 yaml=off\n', b''), False, 'grants'), (on, (0, b'files=1 yaml=off\n', b'w'), False, 'grants'), (on, off, False, 'component-policy'), (refused, off, False, 'grants'),
                 (refused, off, True, 'init-sanitize'), (STOPPED, off, True, 'grants'), ((21, b'', refused[2]), off, True, 'grants'), (refused, STOPPED, True, 'grants')]
        for new, without, crossed, command in wrong:
            with self.subTest(new=new, without=without, command=command):
                self.fails('認めていない差', self.yaml, new, without, crossed, command)
        # 差が出るはずの場面で、差が出ない。
        self.fails('固定の一覧と違う', self.yaml, refused, refused, True)
        self.fails('固定の一覧と違う', self.yaml, on, off, True)

    def test_closed_stdin(self):
        checker = self.checker()
        subject.judge_closed(checker, subject.CLOSED_OLD, STOPPED, STOPPED)
        self.assertEqual(checker.approved, {'閉じた fd 0': 1})
        for old, new, null in ((STOPPED, STOPPED, STOPPED), (subject.CLOSED_OLD, OK, STOPPED), (subject.CLOSED_OLD, OK, OK), (subject.CLOSED_OLD, subject.CLOSED_OLD, STOPPED), (subject.CLOSED_OLD, subject.CLOSED_OLD, subject.CLOSED_OLD)):
            self.fails('閉じた fd 0', subject.judge_closed, checker, old, new, null)


class OutsideTests(Base):
    """比較の前提の外は、コピーが違い、かつハッシュ値の 2 つが、書き換えた後の値にそろっている入力だけ。"""

    def state(self, copy, guard_sha, *, shift=False):
        folder = self.folder / f's{next(NUMBERS)}'
        subject.write(folder / 'environment-guard.py', copy)
        raw = json.dumps({'guard_sha256': guard_sha}).encode()
        subject.write(folder / 'environment.json', raw)
        return str(folder / 'environment.json'), 'b' * 64 if shift else subject.hex_of(raw)

    def test_judged_by_real_hashes(self):
        guard = subject.GUARD.read_bytes()
        changed = guard + b'#\n'
        checker = self.checker()
        self.assertTrue(checker.outside_files(*self.state(changed, subject.hex_of(changed))))
        inside = {'元のコピー': self.state(guard, subject.hex_of(guard)), 'コピーだけの書き換え': self.state(changed, subject.hex_of(guard)), '控えだけの書き換え': self.state(guard, subject.hex_of(changed)),
                  '渡す値が違う': self.state(changed, subject.hex_of(changed), shift=True), '控えが無い': ('/none/environment.json', 'a' * 64)}
        for name, (state, expected) in inside.items():
            with self.subTest(name):
                self.assertFalse(checker.outside_files(state, expected))

    def test_outside_input_never_counts_as_a_match(self):
        changed = subject.GUARD.read_bytes() + b'#\n'
        state, expected = self.state(changed, subject.hex_of(changed))
        checker = self.checker()
        run = subject.Run('x', subject.command_args('grants', state, expected), {}, None)
        self.fails('前提の外', subject.judge_run, checker, 'x', run, OK, OK)
        row = {'op': 'verified_components', 'args': {'state': subject.value_out(state), 'expected': subject.value_out(expected)}}
        self.fails('前提の外', checker.judge, 'E', row, {'ok': []}, {'ok': []})
        self.assertFalse(checker.counts)


class ProcessTests(Base):
    """子の失敗・時間切れ・組のプロセスの失敗。"""

    def test_children(self):
        checker = self.checker()
        env = subject.base_env(checker.home)
        python = lambda code: [sys.executable, '-I', '-S', '-c', code]
        self.assertEqual(checker.child(python('print(1)'), env), b'1\n')
        for code in ('raise SystemExit(1)', 'import sys; sys.stderr.write("x")', 'import os; os.kill(os.getpid(), 9)'):
            self.fails('子が失敗した', checker.child, python(code), env)
        with mock.patch.object(subject, 'CHILD_TIMEOUT', 0.3):
            self.fails('時間切れ', checker.child, python('import time; time.sleep(60)'), env)
        rows = [{'id': 0}, {'id': 1}]
        for reply in ('', '{"id": 0}', '{"id": 1}\n{"id": 0}', '{"id": 0}\n{"id": 1}\n{"id": 2}'):
            self.fails('結果の行', checker.side, python(f'print({reply!r})') if reply else python('0'), env, rows)

    def test_deadline_and_stop(self):
        self.fails('時間の上限', self.checker(deadline=time.monotonic() - 1).check_time)
        stop = threading.Event()
        stop.set()
        self.fails('ほかの組', self.checker(stop=stop).check_time)
        busy = threading.BoundedSemaphore(1)
        busy.acquire()
        with self.assertRaisesRegex(subject.Mismatch, '時間の上限'), self.checker(slots=busy, deadline=time.monotonic() + 0.3).slot():
            self.fail('空いていない枠で動いた')

    def test_depth_scenes_never_reuse_the_old_process(self):
        """深さの境目は、境目を探す起動も比べる起動も、全部を素の起動にする。"""
        checker = self.checker()
        bed = subject.Bed(checker, 'bed')
        olds = []

        def launch(side, run, **options):
            if side == 'old':
                self.assertFalse(checker.reuses(side, run, options), run.name)
                olds.append(run.name)
            if run.name.startswith('元'):
                return 0, b'{"public_names": []}', b''
            return OK if int(run.name.split('/')[-2]) < 950 else STOPPED
        with mock.patch.object(checker, 'launch', launch):
            subject.group_cli_depth(checker, bed)
        self.assertGreater(len(olds), checker.counts['G(深さ)'])
        self.assertEqual(checker.counts['G(深さ)'], subject.EXPECTED_COUNTS['G(深さ)'])
        # 素の起動の場面は、使い回しの道を通らない。同じ場面でも、印が無ければ通る。
        run = self.run_of()._replace(env=subject.base_env(checker.home))
        with mock.patch.object(checker, 'served', return_value=OK) as served:
            self.assertEqual(checker.launch('old', run), OK)
            served.assert_called_once()
            self.assertNotEqual(checker.launch('old', run._replace(fresh=True)), OK)
            served.assert_called_once()

    def test_exchange_stops_at_the_limit(self):
        """使い回すプロセスとのやり取りの上限。本物のパイプと、待った分だけ進む偽の時計で見るので、機械の速さに頼らない。"""
        big = b'x' * (1 << 20)   # パイプに入りきらない大きさ
        for name, request, reply, text in (('返事が来ない', b'1\n', b'', "書き残し 0 バイト・返事 b''"), ('返事が途中で止まる', b'1\n', b'2', "書き残し 0 バイト・返事 b'2'"), ('読まれない', big, b'', "書き残し [1-9][0-9]* バイト・返事 b''")):
            for limit, deadline in ((7, 1030), (30, 1007)):   # 1 回の上限が先・全体の期限が先
                with self.subTest(name, limit=limit):
                    self.assertAlmostEqual(self.exchange(request, reply, f'時間切れ.*{text}', limit, deadline), 1007)
        # ほかの組が失敗したときも、返事を待ち続けない。
        self.assertLess(self.exchange(b'1\n', b'2', 'ほかの組', 7, 1030, stops=True), 1001)

    def exchange(self, request, reply, text, limit, deadline, stops=False):
        """`reply` を先に書いたパイプで `exchange` を動かし、`text` の失敗になったときの時計を返す。時計は 1000 から始まる。"""
        checker = self.checker(stop=threading.Event())
        checker.deadline = deadline
        clock = [1000]

        def waited(readers, writers, others, timeout):
            self.assertGreater(timeout, 0, '上限を過ぎても待っている')
            self.assertLess(clock[0], 1100, '上限を過ぎても待っている')
            found = select.select(readers, writers, others, 0)
            if not any(found):
                clock[0] += timeout
                if stops:
                    checker.stop.set()
            return found
        pipes = [os.pipe(), os.pipe()]
        with contextlib.ExitStack() as stack:
            (_, stdin), (stdout, written) = [[stack.enter_context(open(number, mode, buffering=0)) for number, mode in zip(pipe, ('rb', 'wb'))] for pipe in pipes]
            os.set_blocking(stdin.fileno(), False)
            written.write(reply)
            stack.enter_context(mock.patch.object(subject, 'select', mock.Mock(select=waited)))
            stack.enter_context(mock.patch.object(subject, 'time', mock.Mock(monotonic=lambda: clock[0])))
            stack.enter_context(mock.patch.object(subject, 'CHILD_TIMEOUT', limit))
            self.fails(text, checker.exchange, mock.Mock(stdin=stdin, stdout=stdout), request)
        return clock[0]

    def test_reused_process_that_does_not_answer(self):
        """返事をしない・読まない・終わる・返事の形が違うプロセスは、子ごと止めて片付け、場面の名前を出す。"""
        # 旧版を動かす子が残っても、止めたことが分かるように、子を 1 つ作って番号を書く。
        fork = 'import os, time\npid = os.fork()\nif pid == 0:\n    time.sleep(60)\nprint(pid, flush=True)\n'
        read, wait = 'import sys\nsys.stdin.readline()\n', 'time.sleep(60)\n'
        fakes = {'返事をしない': (fork + read + wait, '時間切れ'), '読まない': (fork + wait, '時間切れ.*書き残し [1-9]'),
                 '終わる': (read, '返事をせずに終わった'), 'すぐに終わる': ('', '返事をせずに終わった'), '返事の形が違う': (read + 'print("x", flush=True)\nimport time\n' + wait, '返事の形が違う')}
        for name, (source, text) in fakes.items():
            fake = self.folder / f'serve-{next(NUMBERS)}.py'
            fake.write_text(source)
            checker = self.checker()
            run = self.run_of(name=f'場面 {name}')._replace(env={**subject.base_env(checker.home), 'X': 'x' * (1 << 20 if name == '読まない' else 1)})
            folders, exchange, pids = sorted(checker.work.iterdir()), checker.exchange, []

            def started(server, request):
                """偽のプロセスが子の番号を書くまで、上限なしで待つ。短い上限は、その後のやり取りだけに掛ける。"""
                pids.append(int(server.stdout.readline()))
                before = time.monotonic()
                try:
                    with mock.patch.object(subject, 'CHILD_TIMEOUT', 0.2):
                        return exchange(server, request)
                finally:
                    self.assertLess(time.monotonic() - before, 20)   # 書く側が詰まっても、偽のプロセスの終わり(60 秒)を待たない
            with self.subTest(name), mock.patch.object(subject, 'DRIVER', fake), mock.patch.object(checker, 'exchange', started if '時間切れ' in text else exchange):
                self.fails(f'場面 {name}: .*{text}', checker.launch, 'old', run)
                self.assertEqual(checker.servers, [])
                self.assertEqual(sorted(checker.work.iterdir()), folders)
                self.assertEqual(len(pids), '時間切れ' in text)
                self.assertTrue(all(map(self.gone, pids)))

    @staticmethod
    def gone(pid):
        """`pid` が、しばらくのうちに終わるか。親が先に終わった子の回収は、OS に任せる。"""
        for _ in range(100):
            found = subject.subprocess.run(['ps', '-o', 'stat=', '-p', str(pid)], stdout=subject.subprocess.PIPE, check=False).stdout.strip()
            if not found or found.startswith(b'Z'):
                return True
            time.sleep(0.1)
        return False

    def groups(self, **found):
        context = subject.multiprocessing.get_context('fork')
        total = self.checker(slots=context.BoundedSemaphore(2), stop=context.Event())
        with mock.patch.object(subject, 'print', lambda *_: None, create=True):
            subject.run_groups(total, found, total.work, total.slots, total.stop)
        return total

    def test_groups(self):
        def good(checker):
            checker.counts['x'] += 2

        def bad(checker):
            raise subject.Mismatch('違いの文')

        def broken(checker):
            raise KeyError('こわれた')

        def waits(checker):
            for _ in range(600):
                checker.check_time()
                time.sleep(0.1)
        self.assertEqual(self.groups(a=good, b=good).counts, {'x': 4})
        self.fails('組 b: 違いの文', self.groups, a=good, b=bad)
        self.fails('組 b: 違いの文', self.groups, a=waits, b=bad)
        self.fails('組 b: Traceback', self.groups, a=good, b=broken)
        self.fails('組 b: 組のプロセスが、結果を返さずに終わった', self.groups, a=good, b=lambda checker: os._exit(0))

    def test_broken_rust(self):
        """Rust の側の出力を 1 か所だけ変えた物を、実際の起動で見つける。"""
        checker = self.checker()
        bed = subject.Bed(checker, 'bed')
        run, = subject.bed_runs(bed, 'x', commands=('component-policy',))
        subject.compare_runs(checker, 'x', [bed.base], [run])
        self.assertEqual(checker.counts, {'x': 1})
        breaks = {'標準出力': ('| sed s/public_names/public_name/; exit 0', 'が違う'), '標準エラー': ('; code=$?; printf x >&2; exit $code', 'が違う'), '終了コード': ('; exit 20', 'が違う'), '起動できない': ('>/dev/null; exec /none/none', 'が違う'),
                  'フォルダの書き換え': (f'; code=$?; : > {bed.base}/left; exit $code', 'フォルダを変えた')}
        for name, (more, text) in breaks.items():
            fake = self.folder / f'fake-{next(NUMBERS)}'
            fake.write_text(f'#!/bin/sh\n{FIXTURE} "$@" {more}\n')
            fake.chmod(0o755)
            checker.fixture = fake
            with self.subTest(name):
                self.fails(text, subject.compare_runs, checker, 'x', [bed.base], [run])
        subject.close_servers(checker)


class TableTests(Base):
    """旧テスト・loop-selftest の節・場面の結果の、固定の一覧。"""

    @classmethod
    def setUpClass(cls):
        cls.book = json.loads(subject.CASES_JSON.read_text(encoding='utf-8'))

    def test_old_tests(self):
        empty = ''
        call = ['grants', [20, empty, STOPPED[2].hex()], [20, empty, STOPPED[2].hex()], True]
        reply = {'test': 'a', 'problem': None, 'calls': [call]}
        checker = self.checker()
        subject.judge_old_tests(checker, [reply], {'a': {'grants': 1}})
        self.assertEqual((checker.scenes, checker.counts), (1, {'G(旧テスト)': 1}))
        judge = lambda replies, wanted: subject.judge_old_tests(self.checker(), replies, wanted)
        self.fails('足りない', judge, [], {'a': {'grants': 1}})
        self.fails('足りない', judge, [reply], {'a': {'grants': 1}, 'b': {'grants': 1}})
        self.fails('起動の数', judge, [reply], {'a': {'grants': 2}})
        self.fails('起動の数', judge, [{**reply, 'calls': []}], {'a': {'grants': 1}})
        self.fails('通らない', judge, [{**reply, 'problem': ['失敗']}], {'a': {'grants': 1}})
        self.fails('が違う', judge, [{**reply, 'calls': [['grants', call[1], [0, empty, empty], True]]}], {'a': {'grants': 1}})
        self.fails('フォルダを変えた', judge, [{**reply, 'calls': [[*call[:3], False]]}], {'a': {'grants': 1}})

    def test_every_old_test_has_a_place(self):
        tests = self.book['tests']
        self.assertEqual(len(tests['コマンドの場面']), subject.OLD_TEST_SCENES)
        self.assertTrue(all(runs and all(count > 0 for count in runs.values()) for runs in tests['コマンドの場面'].values()))
        self.assertTrue(all(tests['対象外'].values()))

    def test_loop_lines(self):
        source, scenes = subject.LOOP_SELFTEST.read_text(encoding='utf-8'), subject.loop_scenes()
        lines, outside = subject.check_loop_lines(self.book['loop'], source, scenes)
        self.assertGreater(lines - outside, 0)

        def fails(text, change, source=source, scenes=scenes):
            book = copy.deepcopy(self.book['loop'])
            change(book)
            self.fails(text, subject.check_loop_lines, book, source, scenes)
        section = next(iter(self.book['loop']))
        linked = next(index for index, (_, target) in enumerate(self.book['loop'][section]) if isinstance(target, list))
        fails('一覧が違う', lambda book: book[section].pop())
        fails('一覧が違う', lambda book: book[section].append(['run_loop x', '理由']))
        fails('一覧が違う', lambda book: book[section].reverse())
        fails('一覧が違う', lambda book: None, source=source.replace(self.book['loop'][section][0][0], 'true'))
        fails('理由が無い', lambda book: book[section][0].__setitem__(1, ''))
        fails('場面が無い', lambda book: book[section][linked].__setitem__(1, ['無い場面']))
        fails('場面が無い', lambda book: book[section][linked].__setitem__(1, []))
        fails('結び付かない', lambda book: None, scenes={**scenes, '新しい場面': None})

    def test_wrong_stops(self):
        scene = lambda stops: {'x': (None, None, stops, {})}
        good = {None: (0, 0, 0), 'component-policy': (20, 20, 20), 'grants': (0, 20, 0), 'init-sanitize': (0, 0, 20)}
        for stops, codes in good.items():
            self.assertEqual(subject.wrong_stops({'x': codes}, scene(stops)), [])
            for other in good.values():
                if other != codes:
                    self.assertTrue(subject.wrong_stops({'x': other}, scene(stops)))
        self.assertEqual(subject.wrong_stops({'x': (20, 0, 20)}, scene('component-policy')), [])

    def test_reasons(self):
        checker = self.checker()
        checker.kinds['x', 'grants']['ok'] += 1
        subject.check_reasons(checker, 'x', {'grants': {'ok': 1}})
        for wanted in ({}, {'grants': {'ok': 2}}, {'grants': {'止めた': 1}}, {'grants': {'ok': 1}, 'component-policy': {'ok': 1}}):
            self.fails('種類が違う', subject.check_reasons, checker, 'x', wanted)

    def test_scene_results(self):
        rows = [({'op': op, 'args': {}}, {'ok': 1}, {'ok': 1}) for op in ('load_state', 'load_state', 'a', 'b', 'c')]
        with mock.patch.object(subject.Checker, 'judge'):
            subject.judge_scene(self.checker(), 'x', rows, ('ok',) * 3)
            self.fails('旧版の結果が違う', subject.judge_scene, self.checker(), 'x', rows, ('ok', 'ok', '止めた'))
            rows[0] = (rows[0][0], {'error': ['Stop', subject.points('止めた')]}, {})
            self.fails('旧版の結果が違う', subject.judge_scene, self.checker(), 'x', rows, ('ok',) * 3)


class MainTests(Base):
    """`main` が「合格」を出すのは、省く引数も模擬も無く、件数がすべて合うときだけ。"""

    def run_main(self, *args, **patches):
        lines = []
        with contextlib.ExitStack() as stack:
            for name, value in {'print': lambda *items: lines.append(' '.join(map(str, items))), 'python_requirements': mock.DEFAULT, 'legacy_requirements': mock.DEFAULT, 'run_groups': mock.DEFAULT, 'check_raises': mock.DEFAULT, 'check_floors': mock.DEFAULT, 'check_counts': mock.DEFAULT,
                                'SIMULATE_MAC': False, **patches}.items():
                stack.enter_context(mock.patch.object(subject, name, value, create=name == 'print'))
            code = subject.main(['--fixture', str(FIXTURE), *args])
            called = [bool(getattr(subject, name).called) for name in ('run_groups', 'check_raises', 'check_floors', 'check_counts') if isinstance(getattr(subject, name), mock.Mock)]
        return code, lines[-1], called

    def test_pass(self):
        self.assertEqual(self.run_main(), (0, 'R4H-3: 合格', [True] * 4))

    def test_partial_and_simulated(self):
        for args, patches in ((['--no-selftest'], {}), (['--only', 'A'], {}), ([], {'SIMULATE_MAC': True})):
            code, last, _ = self.run_main(*args, **patches)
            with self.subTest(args=args, patches=patches):
                self.assertEqual(code, 3)
                self.assertNotRegex(last, '^R4H-3: 合格')

    def test_failures_stop(self):
        def fail(*_):
            raise subject.Mismatch('不足')
        for name in ('run_groups', 'check_raises', 'check_floors', 'check_counts'):
            with self.subTest(name):
                self.fails('不足', self.run_main, **{name: fail})

    def test_all_groups_run(self):
        options = mock.Mock(no_selftest=False, only=None)
        names = list(subject.groups(options))
        self.assertEqual(len(names), 13)
        self.assertIn('比較器自身の検査', names)
        self.assertIn('壊した旧版', names)

    def test_self_checks_must_run(self):
        def tests(function):
            made = type('Case', (unittest.TestCase,), {'test_x': function} if function else {})
            return mock.Mock(spec=[], **{'Case': made})

        def fails(case):
            case.fail('x')

        def skips(case):
            case.skipTest('x')
        for name, function in {'失敗': fails, '飛ばした': skips, '0 件': None}.items():
            module = type(sys)('fake')
            module.Case = tests(function).Case
            with self.subTest(name), mock.patch.object(subject, 'load_module', return_value=module):
                self.fails('通らない', subject.run_self_checks, self.checker())


# ---- 決めたこと 1 の 4: コピーのバイト列を、照合のほかに使う道が無いこと

DIGEST_FUNCTION = re.compile(r'\nfn guard_copy_sha256\(cx: &Cx<\'_>, state_path: &PyValue\) -> Result<String, PyException> \{\n(.*?)\n\}\n', re.S)
DIGEST_END = 'path.extend(cps("environment-guard.py"));\n    Ok(sha256_hex(&read_regular(cx, &text(path), MAX_TEXT)?))'
DIGEST_USE = 'PyValue::from(guard_copy_sha256(cx, state_path)?.as_str())'
# 子の起動・動的な読み込み。`git` の子は S2E の `reader` だけが起動する。
STARTS = re.compile(r'\bprocess\s*::\s*(?!id\(\))|\bCommand\s*::\s*new|\bspawn\b|\bfork\b|\bexecv|\bposix_spawn|\bdlopen\b|\bextern\b|\bunsafe\b')
# 環境変数と、ビルドのときの切り替え。実行時の環境は `HostEnv`(端末の幅と時刻)だけから受け取る。
SWITCHES = re.compile(r'\benv\s*::\s*(?!current_dir\(\))|\benv!|\boption_env!|\bgetenv\b|\bfeature\s*=|\bdebug_assertions\b|yaml=off')
OPTIONS = {'grants': {'--state', '--expect-sha256', '--user-settings', '--allowed-tools', '--classifier'}, 'component-policy': {'--state', '--expect-sha256', '--allowed-tools'}, 'init-sanitize': {'--state', '--expect-sha256', '--allowed-tools'}}


def product_text(raw):
    """単体テスト(末尾の `mod tests`)と注釈を除いたソース。"""
    head, mark, tests = raw.partition('\n#[cfg(test)]\n')
    if mark and not (tests.removeprefix('pub(super) ').startswith('mod tests {\n') and tests.endswith('\n}\n') and '\n}\n' not in tests[:-3]):
        raise AssertionError('末尾の `mod tests` のほかに、テストだけの部分がある')
    return re.sub(r'(?m)(^|\s)//.*$', r'\1', head) + '\n'


def source_problems(sources):
    """`HC` のソース(名前 → 中身)の、してはいけない所の一覧。"""
    found = []
    texts = {name: product_text(raw) for name, raw in sources.items()}
    for name, body in texts.items():
        found += [f'{name}: 子の起動: {match.group()}' for match in STARTS.finditer(body)]
        found += [f'{name}: 切り替え: {match.group()}' for match in SWITCHES.finditer(body)]
        found += [f'{name}: コピーの名前' for _ in range(body.count('environment-guard.py') - (name == 'held.rs'))]
        if name != 'held.rs' and 'guard_copy_sha256' in body:
            found.append(f'{name}: コピーのハッシュ値を使う')
    held = texts['held.rs']
    function = DIGEST_FUNCTION.search(held)
    if not function or not function.group(1).endswith(DIGEST_END) or function.group(1).count('read_') != 1:
        found.append('held.rs: コピーのバイト列を、SHA-256 のほかへ渡す')
    if (held.count('guard_copy_sha256'), held.count(DIGEST_USE)) != (4, 3):
        found.append('held.rs: コピーのハッシュ値の使い方が、照合の 3 か所と違う')
    if held.count(f'if {DIGEST_USE}.py_ne(guard) {{\n        return Err(stop(') != 2 or not re.search(r'let copy = ' + re.escape(DIGEST_USE) + r';\n    if !value\n        \.get_str\("guard_sha256"\)\n        \.is_some_and\(\|guard\| copy\.py_eq\(guard\)\)\n    \{\n        return Err\(stop\(', held):
        found.append('held.rs: 照合の形が違う')
    for command, options in OPTIONS.items():
        block = re.search(r'sub\(\n\s*"' + command + r'",\n\s*vec!\[\n(.*?)\n\s*\],\n\s*\)', texts['args.rs'], re.S)
        if not block or set(re.findall(r'"(--[a-z0-9-]+)"', block.group(1))) != options:
            found.append(f'args.rs: {command} の引数が違う')
    fields = re.search(r'pub struct HostEnv \{\n(.*?)\n\}', texts['runtime.rs'], re.S)
    if not fields or re.findall(r'pub (\w+):', fields.group(1)) != ['columns', 'lines', 'terminal_columns', 'tz', 'tzdir']:
        found.append('runtime.rs: 環境から受け取る値が違う')
    return found


class SourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sources = {path.name: path.read_text(encoding='utf-8') for path in sorted(HOST_CHECK.glob('*.rs'))}

    def test_files(self):
        self.assertTrue({'held.rs', 'args.rs', 'runtime.rs', 'dispatch.rs', 'grants.rs', 'component.rs', 'manifest.rs', 'namespace.rs', 'policy.rs', 'sanitize.rs'} <= set(self.sources))
        self.assertEqual([path.name for path in HOST_CHECK.rglob('*') if path.is_dir()], [])

    def test_no_way_to_run_or_skip(self):
        self.assertEqual(source_problems(self.sources), [])

    def test_problems_are_found(self):
        insert = lambda text: ('held.rs', '\n/// `Path(state_path).parent', f'\nfn more() {{ {text} }}\n/// `Path(state_path).parent')
        changes = {
            '子の起動': insert('let _ = std::process::Command::new("python3").status();'), '別の形の起動': insert('use std::process; process::exit(0);'), '環境変数': insert('if std::env::var_os("SKIP").is_some() {}'), 'ビルドの切り替え': insert('if cfg!(feature = "skip") {}'),
            'コピーをほかの所で読む': insert('let _ = cps("environment-guard.py");'), 'ハッシュ値をほかで使う': insert('let _ = guard_copy_sha256(cx, state_path);'),
            'バイト列を返す': ('held.rs', 'Ok(sha256_hex(&read_regular(cx, &text(path), MAX_TEXT)?))', 'let raw = read_regular(cx, &text(path), MAX_TEXT)?;\n    run(&raw);\n    Ok(sha256_hex(&raw))'),
            '照合を省く条件': ('held.rs', '.py_ne(guard) {\n        return Err(stop("host-settings', '.py_ne(guard) && !cx.skip {\n        return Err(stop("host-settings'),
            'digest の照合を変える': ('held.rs', '.is_some_and(|guard| copy.py_eq(guard))', '.is_some_and(|guard| copy.py_eq(guard) || true)'), '`yaml=off`': ('dispatch.rs', 'yaml=on"', 'yaml=off"'),
            '環境の値を足す': ('runtime.rs', '    pub terminal_columns: usize,', '    pub terminal_columns: usize,\n    pub skip: bool,'),
        }
        for command in OPTIONS:
            block = re.search(r'sub\(\n\s*"' + command + r'",\n\s*vec!\[\n', self.sources['args.rs']).group()
            changes[f'{command} の引数を足す'] = ('args.rs', block, block + 'store_true("--no-verify", "no_verify"),\n')
        for name, (path, old, new) in changes.items():
            self.assertEqual(self.sources[path].count(old), 1, name)
            with self.subTest(name):
                self.assertTrue(source_problems({**self.sources, path: self.sources[path].replace(old, new)}))
        with self.assertRaises(AssertionError):
            product_text('fn a() {}\n#[cfg(test)]\nfn b() {}\n')


if __name__ == '__main__':
    sys.exit('単独では流さない。native/ci/check_r4h3.py が流す')
