#!/usr/bin/env python3
"""S3I-C の比較器(check_implement_guard_compare.py)自身の検査。正しい例を先に通し、1 つずつを壊した結果をすべて
失敗と判定することを確かめる(違いの見落とし・境界の印の誤用・git の列の違い・記録の違い・元のリポジトリの変更・
件数と固定ファイルの違い・旧 selftest の包みの見落としの印)。旧版と Rust は起動しない(包みの検査だけ、偽の実行物を
bash で流す)。"""
import copy
import dataclasses
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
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
C = sys.modules.get('implement_guard_compare_subject') or load(HERE / 'check_implement_guard_compare.py',
                                                               'check_implement_guard_compare_under_test')

M = load(HERE / 'implement_guard_mutations.py', 'implement_guard_mutations_compare_under_test')

NORMAL = b'RESULT=normal\nREASON=none\nGIT_SKIPPED=no\n'


@dataclasses.dataclass
class FakeResult:
    code: int
    stdout: bytes = b''
    stderr: bytes = b''
    timed_out: bool = False


def launch(argv=(b'git', b'config', b'--list'), env=(b'PATH=/x',)):
    return {'argv': list(argv), 'env': list(env), 'cwd': b'/w'}


def raw(real):
    return {'argv': [b'git'], 'env': [b'GIT_DIR=/w/repo/.git' if real else b'GIT_DIR=/s/guard-A/.work-abcdef/g'], 'seq': 1}


def read(code, stdout=b'', stderr=b'', launches=(), records=(), copies=0, border=None):
    out = C.Read(types.SimpleNamespace(result=FakeResult(code, stdout, stderr)), list(launches), copies, border, (stdout, stderr))
    out.records = list(records)
    return out


def case(**kw):
    return C.Case('群', '件', None, (None, None), **kw)


def stopped(reason):
    skipped = b'yes'
    return b'RESULT=conflict\nREASON=' + reason.encode() + b'\nGIT_SKIPPED=' + skipped + b'\n'


class PairTests(unittest.TestCase):
    """judge_pair と judge_boundary。"""

    def problems(self, old, new, sub='compare', **kw):
        found = []
        try:
            C.judge_pair(old, new, sub, case(**kw), found)
        except C.Mismatch as error:
            found.append(str(error))
        return found

    def border_pair(self):
        """照合が同じ compare: 旧版は隔離した git 1 回の後、元のリポジトリへの git で止まった。"""
        old = read(0, NORMAL, b'', [launch()], [raw(False), raw(True)], border=C.Border(b'NOTE: a\n', 1))
        return old, read(C.BOUNDARY, b'', b'NOTE: a\n' + C.BOUNDARY_LINE, [launch()], [raw(False)])

    def test_the_good_pairs_pass(self):
        same = b'CONFIG=same\nGIT_SKIPPED=no\n'
        self.assertEqual(self.problems(read(0, same), read(0, same), 'config-check'), [])
        self.assertEqual(self.problems(read(33, stopped('hooks-changed')), read(33, stopped('hooks-changed'))), [])
        self.assertEqual(self.problems(*self.border_pair()), [])

    def test_a_missed_difference_is_a_failure(self):
        for reason in C.CHECK_REASONS:
            with self.subTest(reason=reason):
                old = read(33, stopped(reason))
                found = self.problems(old, read(C.BOUNDARY, b'', C.BOUNDARY_LINE))
                self.assertEqual(len(found), 1)
                self.assertIn('見落とし', found[0])

    def test_boundary_misuse_is_a_failure(self):
        same = b'CONFIG=same\nGIT_SKIPPED=no\n'
        self.assertTrue(self.problems(read(0, same), read(C.BOUNDARY, b'', C.BOUNDARY_LINE), 'config-check'))
        # 両側が 99 でも、config-check の境界の印は不合格
        self.assertTrue(self.problems(read(C.BOUNDARY), read(C.BOUNDARY), 'config-check'))
        # 旧版が引数の検査などで止まった(RESULT が無い)のに 99
        self.assertTrue(self.problems(read(2, b'', b'ERROR [args] x\n'), read(C.BOUNDARY, b'', C.BOUNDARY_LINE)))
        # 旧版が元のリポジトリの git まで進まず、retake-failed でもない
        self.assertTrue(self.problems(read(0, NORMAL), read(C.BOUNDARY, b'', C.BOUNDARY_LINE)))
        # 旧版の retake-failed でも、元のリポジトリへの git があるのに止まった所が無い
        old = read(33, stopped('retake-failed'), b'ERROR [retake-failed] x\n', records=[raw(True)])
        self.assertTrue(self.problems(old, read(C.BOUNDARY, b'', C.BOUNDARY_LINE)))

    def test_retake_failed_before_the_first_git(self):
        old = read(33, stopped('retake-failed'), b'NOTE: a\nafter\nERROR [retake-failed] x\n')
        new = read(C.BOUNDARY, b'', b'NOTE: a\n' + C.BOUNDARY_LINE)
        self.assertEqual(self.problems(old, new, border_text=b'after\n'), [])
        self.assertTrue(self.problems(old, new))                                    # 境界の後の文を固定期待に書いていない
        self.assertTrue(self.problems(old, new, border_text=b'other\n'))
        old = read(33, stopped('retake-failed'), b'NOTE: a\nafter\nERROR [other] x\n')
        self.assertTrue(self.problems(old, new, border_text=b'after\n'))

    def test_each_broken_boundary_is_caught(self):
        changes = {
            'stdout に書いた': lambda n: setattr(n.result, 'stdout', NORMAL),
            '印が無い': lambda n: setattr(n, 'text', (b'', b'NOTE: a\n')),
            '前の段の印': lambda n: setattr(n, 'text', (b'', b'NOTE: a\nERROR [s3i-a-boundary] x\n')),
            '印が 2 つ': lambda n: setattr(n, 'text', (b'', b'NOTE: a\n' + C.BOUNDARY_LINE * 2)),
            '印の後に文': lambda n: setattr(n, 'text', (b'', b'NOTE: a\n' + C.BOUNDARY_LINE + b'x\n')),
            '境界までの stderr': lambda n: setattr(n, 'text', (b'', b'NOTE: b\n' + C.BOUNDARY_LINE)),
            '境界までの stderr が無い': lambda n: setattr(n, 'text', (b'', C.BOUNDARY_LINE)),
            'git が足りない': lambda n: n.launches.pop(),
            'git が多い': lambda n: n.launches.append(launch()),
            'git の argv': lambda n: n.launches[0]['argv'].append(b'-x'),
            'git の環境': lambda n: n.launches[0]['env'].append(b'X=1'),
            'git の cwd': lambda n: n.launches[0].__setitem__('cwd', b'/y'),
            'cp を起動した': lambda n: setattr(n, 'copies', 1),
        }
        for label, change in changes.items():
            with self.subTest(label=label):
                old, new = self.border_pair()
                change(new)
                self.assertTrue(self.problems(old, new), f'{label} を見逃した')

    def test_each_broken_result_is_caught(self):
        for sub in C.SUBS:
            for label, change in {
                    '終了値': lambda n: setattr(n.result, 'code', 1),
                    'stdout': lambda n: setattr(n, 'text', (b'x', n.text[1])),
                    'stderr': lambda n: setattr(n, 'text', (n.text[0], b'x')),
                    'git の起動': lambda n: n.launches.append(launch()),
                    'cp の起動': lambda n: setattr(n, 'copies', 2)}.items():
                with self.subTest(sub=sub, label=label):
                    old = read(33, stopped('hooks-changed'), b'ERROR x\n')
                    new = copy.deepcopy(old)
                    self.assertEqual(self.problems(old, new, sub), [])
                    change(new)
                    self.assertTrue(self.problems(old, new, sub), f'{label} を見逃した')

    def test_the_boundary_line_is_the_new_one(self):
        self.assertEqual(C.BOUNDARY_LINE, C.A.BOUNDARY_LINE)
        self.assertIn(b'[s3i-c-boundary]', C.BOUNDARY_LINE)


class SignalTests(unittest.TestCase):
    """judge_signal: 信号を送った旧版と Rust の結果・git の列・境界の印。"""
    SAME = b'CONFIG=same\nGIT_SKIPPED=no\n'

    def problems(self, old, new, sub, ignored):
        found = []
        try:
            C.judge_signal(C.Signals('清潔', sub, C.signal.SIGTERM, 1, ignored), old, new, found)
        except C.Mismatch as error:
            found.append(str(error))
        return found

    def pair(self, sub, ignored):
        if not ignored:
            return read(20, b'', b'', [launch()]), read(20, b'', b'', [launch()])
        if sub == 'config-check':
            return read(0, self.SAME, b'', [launch()]), read(0, self.SAME, b'', [launch()])
        return PairTests().border_pair()

    def test_the_good_pairs_pass(self):
        for sub in C.SUBS:
            for ignored in (False, True):
                with self.subTest(sub=sub, ignored=ignored):
                    self.assertEqual(self.problems(*self.pair(sub, ignored), sub, ignored), [])

    def test_a_missed_difference_is_a_failure(self):
        """無視した compare で Rust が 99 のとき、旧版が照合の失敗で止まっていれば見落とし。"""
        for reason in C.CHECK_REASONS:
            with self.subTest(reason=reason):
                new = self.pair('compare', True)[1]
                found = self.problems(read(33, stopped(reason), b'NOTE: a\n', [launch()]), new, 'compare', True)
                self.assertIn('見落とし', found[0])

    def test_each_difference_is_caught(self):
        changes = {
            '終了値': lambda n: setattr(n.result, 'code', 1),
            'stderr': lambda n: setattr(n, 'text', (n.text[0], b'x' + n.text[1])),
            'git が足りない': lambda n: n.launches.pop(),
            'git が多い': lambda n: n.launches.append(launch()),
            'git の argv': lambda n: n.launches[0]['argv'].append(b'-x'),
            'git の環境': lambda n: n.launches[0]['env'].append(b'X=1'),
        }
        for sub in C.SUBS:
            for ignored in (False, True):
                for label, change in changes.items():
                    with self.subTest(sub=sub, ignored=ignored, label=label):
                        old, new = self.pair(sub, ignored)
                        change(new)
                        self.assertTrue(self.problems(old, new, sub, ignored), f'{label} を見逃した')

    def test_the_way_to_end_is_fixed(self):
        """両側が同じでも、信号が効かなかった・無視した信号で止まった件は不合格。"""
        for sub in C.SUBS:
            for ignored in (False, True):
                with self.subTest(sub=sub, ignored=ignored):
                    self.assertTrue(self.problems(*self.pair(sub, not ignored), sub, ignored))


    def test_the_system_config_is_in_the_layout(self):
        """機械の /etc/gitconfig を読まない。system の設定がある配置と無い配置の組がそろっている。"""
        self.assertEqual(set(C.SIGNAL_LAYOUTS), set(C.SIGNAL_POINTS))
        for name, build in C.SIGNAL_LAYOUTS.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temp:
                world = build(Path(temp).resolve())
                self.assertEqual(world.env['GIT_CONFIG_SYSTEM'], str(world.base / 'system.cfg'))
                self.assertIn(world.env.get('GIT_CONFIG_NOSYSTEM'), (None, 'false'))     # 読ませない指定が無い
                without = name.endswith('・system の設定なし')
                self.assertEqual((world.base / 'system.cfg').exists(), not without)
                if without:      # 設定があると、地点がちょうど 1 つ増える
                    self.assertEqual(C.SIGNAL_POINTS[name.removesuffix('・system の設定なし')], C.SIGNAL_POINTS[name] + 1)

    def test_only_the_old_reader_is_waited_for(self):
        """旧版には落ち着いてから、Rust には止めた直後に送る。"""
        order = []
        real = dict(raw(False), seq=1)

        def once(_world, _watch, _record, legacy, _sub, _env, during=None, **_kw):
            if during is not None:
                order.append('旧版' if legacy else 'Rust')
                during(types.SimpleNamespace(pid=77))
            return read(20, b'', b'', [launch()], records=[real])
        case = C.Signals('清潔', 'config-check', C.signal.SIGINT, 1)
        with mock.patch.object(C, 'prepare', return_value=(None, [None, None], {})), mock.patch.object(C, 'read_once', side_effect=once), \
                mock.patch.object(C, 'surroundings', return_value=({}, set())), \
                mock.patch.object(C.T.support_proc, 'wait_state', return_value=(False, 'S')), \
                mock.patch.object(C.T, 'wait_settled', side_effect=lambda _pid: order.append('待つ')), \
                mock.patch.object(C.os, 'kill', side_effect=lambda *_: order.append('送る')):
            C.run_signals(case, None, mock.Mock(), C.Outcome())
        self.assertEqual(order, ['Rust', '送る', '旧版', '待つ', '送る'])


class SystemGitTests(unittest.TestCase):
    """標準の git の件: 期待は版だけで分け、どちらの道でも数を固定する。"""

    def run_with(self, version, refuse=None, count=2, code=0):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'git'
            path.write_text(f'#!/bin/sh\necho "{version}"\nexit {code}\n')
            path.chmod(0o755)
            outcome, seen = C.Outcome(), []

            def self_case(_root, outcome, name, _build, _change, extra, wants, system_git=''):
                seen.append((extra, wants, system_git == str(path)))
                outcome.cases += count

            def refused(_root, outcome, _git, legacy):
                seen.append(('止まる', legacy))
                if refuse:
                    raise refuse
                outcome.cases += 1
            with mock.patch.object(C, 'self_case', side_effect=self_case), mock.patch.object(C, 'check_refused', side_effect=refused), \
                    mock.patch('builtins.print') as shown:
                C.run_system_git(temp, outcome, str(path))
            self.assertIn(version, shown.call_args_list[0].args[0])
            return outcome, seen

    def test_the_version_selects_the_way(self):
        new = [({}, C.SELF_SAME, True), ({}, C.SELF_CONFIG, True)]
        without = {'GIT_CONFIG_NOSYSTEM': '1'}
        old = [('止まる', False), (without, C.SELF_SAME, True), (without, C.SELF_CONFIG, True)]
        for version, want in (('git version 2.42.0', new), ('git version 2.55.0', new), ('git version 3.0.1', new),
                              ('git version 2.41.9', old), ('git version 2.39.5 (Apple Git-154)', old)):
            with self.subTest(version=version):
                outcome, seen = self.run_with(version)
                self.assertEqual((seen, outcome.cases, outcome.failures), (want, 4 if want is new else 5, []))

    def test_an_unreadable_version_is_a_failure(self):
        for version, code in (('xcrun: error', 0), ('git version 2.55.0', 1), ('', 0)):
            with self.subTest(version=version, code=code), self.assertRaises(C.Mismatch):
                self.run_with(version, code=code)

    def test_missing_checks_and_a_wrong_stop_are_failures(self):
        for version in ('git version 2.55.0', 'git version 2.39.5'):
            self.assertTrue(self.run_with(version, count=1)[0].failures)
        with self.assertRaises(C.Mismatch):
            self.run_with('git version 2.39.5', refuse=C.Mismatch('古いのに止まらない'))

    def test_the_stop_is_compared_in_full(self):
        want = C.fixed_json('old_git.json')['take']
        self.assertEqual((want['code'], want['left']), (20, []))
        changes = {'code': 0, 'stdout': 'x', 'stderr': want['stderr'][:-1], 'left': ['guard-aaaaaa']}
        for key in (None, *changes):
            have = dict(want, **({key: changes[key]} if key else {}))
            outcome = C.Outcome()
            with self.subTest(key=key), mock.patch.object(C, 'refused_take', return_value=have):
                if key is None:
                    C.check_refused('', outcome, '', False)
                    self.assertEqual(outcome.cases, 1)
                else:
                    with self.assertRaisesRegex(C.Mismatch, '固定期待と違う'):
                        C.check_refused('', outcome, '', False)

    def test_the_failure_is_readable_and_whole(self):
        text = '設定の出典\n' * 200
        shown = C.readable(text.encode() + b'\xff')
        self.assertEqual(shown.count('設定の出典'), 200)
        self.assertIn('\\xff', shown)


class ExpectedTests(unittest.TestCase):
    """judge_expected: 旧版の無い Mac の件の照らし。"""

    HOOKS = 'ERROR [hooks-changed] 違う\n'.encode()

    def problem(self, code, stdout, stderr=b'', want=(0, '', True), records=(), sub='config-check', **kw):
        try:
            C.judge_expected(read(code, stdout, stderr, records=records), sub, *want, **kw)
        except C.Mismatch as error:
            return str(error)
        return ''

    def test_the_good_results_pass(self):
        git = [raw(False)]
        self.assertEqual(self.problem(0, b'CONFIG=same\nGIT_SKIPPED=no\n', records=git), '')
        self.assertEqual(self.problem(0, b'CONFIG=same\nGIT_SKIPPED=no\n', observed=False), '')
        self.assertEqual(self.problem(33, stopped('hooks-changed'), self.HOOKS, (33, 'hooks-changed', False), sub='compare'), '')
        self.assertEqual(self.problem(C.BOUNDARY, b'', C.BOUNDARY_LINE, (C.BOUNDARY, '', True), git, 'compare'), '')

    def test_each_wrong_result_is_caught(self):
        git, stop = [raw(False)], (33, 'hooks-changed', False)
        for label, args, kw in (
                ('0 の stdout が空', (0, b''), {'records': git}),
                ('0 の stdout に余分な行', (0, b'CONFIG=same\nGIT_SKIPPED=no\nX=1\n'), {'records': git}),
                ('0 の GIT_SKIPPED', (0, b'CONFIG=same\nGIT_SKIPPED=yes\n'), {'records': git}),
                ('0 で git を起動しない', (0, b'CONFIG=same\nGIT_SKIPPED=no\n'), {}),
                ('stderr に書いた', (0, b'CONFIG=same\nGIT_SKIPPED=no\n', b'x\n'), {'records': git}),
                ('33 の GIT_SKIPPED が no', (33, stopped('hooks-changed').replace(b'=yes', b'=no'), self.HOOKS), {'want': stop}),
                ('33 の GIT_SKIPPED が無い', (33, b'REASON=hooks-changed\n', self.HOOKS), {'want': stop}),
                ('観測器が無くても GIT_SKIPPED を見る', (33, b'REASON=hooks-changed\nGIT_SKIPPED=no\n', self.HOOKS),
                 {'want': stop, 'observed': False}),
                ('33 の REASON', (33, stopped('config-changed'), self.HOOKS), {'want': stop}),
                ('33 の stderr が無い', (33, stopped('hooks-changed')), {'want': stop}),
                ('33 の stderr の名前', (33, stopped('hooks-changed'), b'ERROR [config-changed] x\n'), {'want': stop}),
                ('33 で git を起動した', (33, stopped('hooks-changed'), self.HOOKS), {'want': stop, 'records': git}),
                ('元のリポジトリへの git', (0, b'CONFIG=same\nGIT_SKIPPED=no\n'), {'records': [raw(True)]})):
            with self.subTest(label=label):
                self.assertTrue(self.problem(*args, **kw), f'{label} を見逃した')


class RecordTests(unittest.TestCase):
    """旧版の記録と Rust の記録の 4 通りと、名前づけ・隔離の見分け。"""

    def reads(self):
        return {(side, legacy): read(0, b'CONFIG=same\nGIT_SKIPPED=no\n', b'', [launch()])
                for side in 'OR' for legacy in (True, False)}

    def test_records_must_read_the_same(self):
        found = []
        C.judge_records(self.reads(), 'config-check', found)
        self.assertEqual(found, [])
        for legacy in (True, False):
            for label, change in {'結果': lambda r: setattr(r.result, 'code', 33),
                                  '文': lambda r: setattr(r, 'text', (b'', b'')),
                                  'git の列': lambda r: r.launches[0]['argv'].append(b'x')}.items():
                with self.subTest(legacy=legacy, label=label):
                    reads, found = self.reads(), []
                    change(reads['R', legacy])
                    C.judge_records(reads, 'config-check', found)
                    self.assertEqual(len(found), 1)

    def test_verdict_names(self):
        self.assertEqual(C.verdict(read(0, b'CONFIG=same\nGIT_SKIPPED=no\n'), 'config-check'), 'same')
        for reason in C.CHECK_REASONS:
            for sub in C.SUBS:
                self.assertEqual(C.verdict(read(33, stopped(reason)), sub), f'{reason}/yes')
        self.assertEqual(C.verdict(read(0, NORMAL, records=[raw(True)]), 'compare'), 'border')
        self.assertEqual(C.verdict(read(33, stopped('retake-failed')), 'compare'), 'border0')
        self.assertEqual(C.verdict(read(0, NORMAL, records=[raw(False)]), 'compare'), 'none/git 0 回')
        self.assertEqual(C.verdict(read(2), 'config-check'), 'rc 2')

    def test_only_a_work_folder_is_isolated(self):
        self.assertTrue(C.isolated(raw(False)))
        self.assertFalse(C.isolated(raw(True)))
        self.assertFalse(C.isolated({'argv': [b'git'], 'env': [b'PATH=/x']}))

    def test_only_the_six_characters_are_hidden(self):
        self.assertEqual(C.mask_work(b'/a/.work-AbC123/x'), b'/a/.work-<name>/x')
        self.assertEqual(C.mask_work(b'/a/.work-Ab/x'), b'/a/.work-Ab/x')


class QuadTests(unittest.TestCase):
    """run_quad が、読み手の前後の変化・狙いとの違い・GIT_SKIPPED=yes の git を見つけること(起動は差し替える)。"""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        place = self.base / 'state'
        (self.base / 'home').mkdir()
        (self.base / 'repo/.git/objects/ab').mkdir(parents=True)
        (self.base / 'repo/a').write_text('a')
        self.records = []
        for side in 'OR':
            state = place / f'guard-{side * 6}'
            state.mkdir(parents=True)
            (state / 'manifest.tsv').write_text('x')
            self.records.append(C.Record(side, str(state), 'm', 's'))
        self.world = C.T.World(self.base, self.base / 'repo', self.base / 'home', place, self.base / 'repo', 't.md')

    def run_with(self, want, make, touch=None, subs=C.SUBS, **kw):
        outcome = C.Outcome()
        done = []

        def pair(world, watch, record, sub, env, _case):
            if touch and not done:
                done.append(touch(record))
            old, new = make(sub)
            return old, new
        now = C.Case('群', '件', None, want, subs=subs, **kw)
        with mock.patch.object(C, 'prepare', return_value=(self.world, self.records, {})), \
                mock.patch.object(C, 'read_pair', side_effect=pair), \
                mock.patch.object(C, 'trace_reader'), mock.patch.object(C.T, 'strace_works', return_value=True):
            C.run_quad(now, self.base, None, outcome)
        return outcome

    @staticmethod
    def hooks(_sub):
        return read(33, stopped('hooks-changed')), read(33, stopped('hooks-changed'))

    WANT = ('hooks-changed/yes', 'hooks-changed/yes')

    def test_the_good_case_is_counted(self):
        outcome = self.run_with(self.WANT, self.hooks)
        self.assertEqual((outcome.cases, outcome.reads, outcome.skipped, outcome.traced),
                         (1, 4, {'config-check': 2, 'compare': 2}, 2))
        self.assertEqual(outcome.verdicts, [('群', '件', self.WANT)])

    def test_a_wrong_target_is_a_failure(self):
        with self.assertRaises(C.Mismatch):
            self.run_with(('same', 'hooks-changed/yes'), self.hooks)

    def test_the_old_reason_after_the_boundary_is_checked(self):
        """境界の後の旧版の REASON を狙った件は、その値でなければ不合格(境界までの比べは通る)。"""
        def make(reason):
            def one(_sub):
                old, new = PairTests().border_pair()
                old.result.stdout = b'RESULT=x\nREASON=' + reason + b'\nGIT_SKIPPED=no\n'
                return old, new
            return one
        want = {'subs': ('compare',), 'old_reason': 'retake-failed'}
        self.assertEqual(self.run_with((None, 'border'), make(b'retake-failed'), **want).cases, 1)
        with self.assertRaisesRegex(C.Mismatch, '狙いと違う'):
            self.run_with((None, 'border'), make(b'none'), **want)

    def test_git_after_a_stop_is_a_failure(self):
        """いちばん大事な性質: 照合で止まったら、git を 1 回も起動しない(両側が同じ数だけ起動しても不合格)。"""
        def one(_sub):
            return read(33, stopped('hooks-changed'), records=[raw(True)]), read(33, stopped('hooks-changed'), records=[raw(True)])
        with self.assertRaisesRegex(C.Mismatch, 'GIT_SKIPPED=yes'):
            self.run_with(self.WANT, one)

    def test_each_change_by_the_reader_is_a_failure(self):
        repo = self.base / 'repo'
        changes = {
            '.work が残った': lambda r: Path(r.state, '.work-abcdef').mkdir(),
            '記録の中身': lambda r: Path(r.state, 'manifest.tsv').write_text('y'),
            '記録のファイルを消した': lambda r: Path(r.state, 'manifest.tsv').unlink(),
            '置き場に物が残った': lambda r: Path(r.state).with_name('guard-ZZZZZZ').mkdir(),
            'HOME に書いた': lambda r: (self.base / 'home/x').write_text(''),
            '元のリポジトリの中身': lambda r: (repo / 'a').write_text('b'),
            '元のリポジトリの mode': lambda r: (repo / 'a').chmod(0o600 if (repo / 'a').stat().st_mode & 0o77 else 0o644),
            '元のリポジトリの新しいファイル': lambda r: (repo / '.git/index.lock').write_text(''),
            'config-check が objects を足した': lambda r: (repo / '.git/objects/ab/cd').write_text(''),
        }
        for label, change in changes.items():
            with self.subTest(label=label), self.assertRaises(C.Mismatch):
                self.run_with(self.WANT, self.hooks, change)
            shutil.rmtree(self.base / 'state')
            for record in self.records:
                Path(record.state).mkdir(parents=True)
                Path(record.state, 'manifest.tsv').write_text('x')


class FixedTests(unittest.TestCase):
    """件数・旧版の結果の名前・固定ファイルの照らし。"""

    def outcomes(self):
        one = C.Outcome(reads=4, cases=1, verdicts=[('群', '件', ('same', 'border'))])
        return [(case(), one)]

    def problems(self, outcomes, groups=None, verdicts=None, lists=None):
        good = self.outcomes()
        fixed = {'groups': groups or C.summary(good), 'lists': {'x': 1}}
        found = []
        with mock.patch.object(C, 'case_lists', return_value=lists or {'x': 1}):
            C.check_fixed_counts(outcomes, fixed, verdicts or C.verdict_map(good), found)
        return found

    def test_the_same_counts_pass(self):
        self.assertEqual(self.problems(self.outcomes()), [])

    def test_missing_or_changed_counts_are_failures(self):
        self.assertTrue(self.problems([]))
        for name, value in (('reads', 3), ('cases', 0), ('skipped', {'config-check': 1, 'compare': 0})):
            with self.subTest(name=name):
                now = self.outcomes()
                setattr(now[0][1], name, value)
                self.assertTrue(self.problems(now))
        now = self.outcomes()
        now[0][1].verdicts = [('群', '件', ('same', 'hooks-changed/yes'))]
        self.assertTrue(self.problems(now))
        self.assertTrue(self.problems(self.outcomes(), lists={'x': 2}))

    def test_every_fixed_file_is_pinned(self):
        for name, pin in C.FIXED_PINS.items():
            with self.subTest(name=name):
                self.assertRegex(pin, r'\A[0-9a-f]{64}\Z')
                self.assertTrue(C.fixed_json(name))
                with mock.patch.dict(C.FIXED_PINS, {name: '0' * 64}), self.assertRaises((AssertionError, SystemExit, C.Mismatch)):
                    C.fixed_json(name)

    def test_the_fixed_list_has_every_group(self):
        fixed = C.fixed_json('case_lists.json')
        self.assertTrue(fixed['groups'])
        self.assertEqual(fixed['lists'], C.case_lists())
        for name, row in fixed['groups'].items():
            self.assertGreater(row['cases'], 0, name)
        total = {s: sum(r['skipped'][s] for r in fixed['groups'].values()) for s in C.SUBS}
        self.assertTrue(all(total.values()))        # 群 G(git が 0 回で止まる件)が両方のコマンドにある

    def test_the_fixed_list_is_the_same_on_every_machine(self):
        """Linux の形でも Mac の形でも、件の一覧が固定と同じこと(Mac の範囲でもこの自己検査を流す)。"""
        fixed = C.fixed_json('case_lists.json')['lists']
        for linux, system in ((True, 'linux'), (False, 'darwin')):
            with self.subTest(system=system), mock.patch.object(C.sys, 'platform', system), \
                    mock.patch.object(C, 'LINUX', linux), mock.patch.object(C.T, 'LINUX', linux), \
                    mock.patch.object(C.A, 'LINUX', linux):
                self.assertEqual(C.case_lists(), fixed)

    def test_every_check_reason_is_seen(self):
        """旧版の照合の失敗の REASON 6 つが、固定した結果の一覧に在ること。"""
        text = json.dumps(C.fixed_json('verdicts.json'), ensure_ascii=False)
        for reason in C.CHECK_REASONS:
            self.assertIn(reason, text)


class SelftestWrapperTests(unittest.TestCase):
    """旧 selftest の包み: config-check は Rust・compare は先に Rust で 99 なら旧版・見落としは印つきで落とす。"""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def script(self, name, code, out='', err=''):
        path = self.root / name
        path.write_text(f'#!/usr/bin/env bash\nprintf "%s" "{out}"\nprintf "%s" "{err}" >&2\nexit {code}\n')
        path.chmod(0o755)
        return path

    def run_wrapper(self, sub, rust, old):
        directory = self.root / f'wrap-{len(list(self.root.iterdir()))}'
        with mock.patch.object(C, 'OLD', old):
            wrapper, paths = C.write_wrapper(directory, rust)
        done = subprocess.run(['bash', str(wrapper), sub], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
        log = paths['log'].read_text() if paths['log'].exists() else ''
        missed = paths['missed'].read_text() if paths['missed'].exists() else ''
        return done.returncode, done.stdout, done.stderr, log, missed

    def test_routes(self):
        rust, old = self.script('rust', 7, 'R', 'r'), self.script('old', 5, 'O', 'o')
        self.assertEqual(self.run_wrapper('config-check', rust, old), (7, 'R', 'r', 'config-check\n', ''))
        self.assertEqual(self.run_wrapper('compare', rust, old), (7, 'R', 'r', 'compare\n', ''))
        self.assertEqual(self.run_wrapper('take', rust, old), (5, 'O', 'o', '', ''))
        rust = self.script('rust99', C.BOUNDARY, '', 'mark')
        self.assertEqual(self.run_wrapper('compare', rust, old), (5, 'O', 'o', 'compare\n', ''))
        self.assertEqual(self.run_wrapper('config-check', rust, old)[0], C.BOUNDARY)     # 旧版へは回さない

    def test_a_missed_difference_has_its_own_code_and_mark(self):
        rust = self.script('rust', C.BOUNDARY)
        for reason in C.CHECK_REASONS:
            with self.subTest(reason=reason):
                old = self.script('old', 33, f'RESULT=conflict\nREASON={reason}\n')
                code, out, err, _, missed = self.run_wrapper('compare', rust, old)
                self.assertEqual((code, out, missed), (C.MISSED_CODE, '', reason + '\n'))
                self.assertIn(C.MISSED_MARK, err)

    def run_all(self, got, missed=(), allowed=(), least=1):
        """1 つの ID の結果を差し替えて run_selftests を流す。got は Rust 流しの行。"""
        def once(case_id, _root, rust):
            return ((case_id, got if rust else [('PASS', case_id, '行')], 1 if rust else 0), list(missed) if rust else [])
        outcome = C.Outcome()
        with mock.patch.object(C, 'selftest_once', side_effect=once), mock.patch('builtins.print'), \
                mock.patch.object(C, 'fixed_json', return_value={'items': [{'case': c, 'line': t} for c, t in allowed]}), \
                mock.patch.object(C.A, 'judge_selftest', side_effect=lambda old, rust, allow, least: (
                    1, 0, [t for _, lines, _ in rust for v, c, t in lines if v == 'FAIL' and (c, t) not in allow])):
            C.run_selftests(str(self.root), outcome, 1, ('A',))
        return outcome

    def test_a_missed_difference_cannot_be_allowed(self):
        self.assertEqual(self.run_all([('PASS', 'A', '行')]).failures, [])
        self.assertEqual(self.run_all([('FAIL', 'A', '行')], allowed=[('A', '行')]).failures, [])
        self.assertTrue(self.run_all([('FAIL', 'A', '行')]).failures)
        found = self.run_all([('FAIL', 'A', '行')], missed=['hooks-changed'], allowed=[('A', '行')])
        self.assertEqual((len(found.failures), found.cases), (1, 0))
        self.assertIn('見落とし', found.failures[0])

    def test_the_allowed_list_has_reasons_and_a_floor(self):
        data = C.fixed_json('selftest_allowed.json')
        self.assertEqual(data['count'], len(data['items']))
        self.assertTrue(all(item['reason'] and item['case'] in ('M23', 'M24') for item in data['items']))
        self.assertGreater(C.SELFTEST_MIN_RUST_LINES, 1000)


class SelfTestCallTests(unittest.TestCase):
    def run_file(self, body):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'test_small.py'
            path.write_text('import sys, unittest\nC = sys.modules["implement_guard_compare_subject"]\n'
                            'class T(unittest.TestCase):\n' + body)
            problems, not_run = [], []
            kept = sys.modules.pop(C.SUBJECT, None)
            try:
                with mock.patch('builtins.print'), open(os.devnull, 'w') as sink, mock.patch.object(C.sys, 'stderr', sink):
                    C.run_self_tests(problems, not_run, path)
            finally:
                if kept is not None:
                    sys.modules[C.SUBJECT] = kept
        return problems, not_run

    def test_failures_and_no_tests_are_problems(self):
        self.assertEqual(self.run_file('    def test_a(self): pass\n'), ([], []))
        self.assertEqual(len(self.run_file('    def test_a(self): self.fail()\n')[0]), 1)
        self.assertEqual(len(self.run_file('    x = 1\n')[0]), 1)
        self.assertEqual(len(self.run_file('    def test_b(self): self.skipTest("理由")\n')[0]), 1)

    def test_values_are_restored(self):
        with mock.patch.object(C.T, 'FIXTURE', '前の値'), mock.patch.object(C, 'OLD_READER', False):
            self.assertEqual(self.run_file('    def test_a(self):\n        C.T.FIXTURE = 1\n        C.OLD_READER = True\n'), ([], []))
            self.assertEqual((C.T.FIXTURE, C.OLD_READER), ('前の値', False))


class MainTests(unittest.TestCase):
    """main の判定: 数の違い・0 件・開発用の指定。"""

    def main(self, *args, count=C.SIGNED_COUNT, failure=None):
        def signed(_root, outcome):
            outcome.cases += count
            outcome.failures += [failure] if failure else []
        with tempfile.TemporaryDirectory() as temp:
            fake = Path(temp) / 'fixture'
            fake.write_text('#!/bin/sh\nexit 0\n')
            fake.chmod(0o755)
            (Path(temp) / 'root').mkdir()
            kept = C.T.FIXTURE, C.A.FIXTURE, C.T.BASH, C.A.BASH, C.A.TOOLS, C.REQUIRE_STRACE, C.OLD_READER, C.T.REQUIRE_STRACE
            try:
                with mock.patch.object(C.T, 'check_sources'), mock.patch.object(C, 'run_self_tests'), \
                        mock.patch.object(C.A, 'work_root', return_value=Path(temp) / 'root'), \
                        mock.patch.object(C.A, 'Tools'), mock.patch.object(C.A, 'find_bash4', return_value=None), \
                        mock.patch.object(C, 'run_signed', side_effect=signed), mock.patch('builtins.print'):
                    return C.main(['--fixture', str(fake), '--scope', 'signed', *args])
            finally:
                (C.T.FIXTURE, C.A.FIXTURE, C.T.BASH, C.A.BASH, C.A.TOOLS, C.REQUIRE_STRACE, C.OLD_READER,
                 C.T.REQUIRE_STRACE) = kept

    def test_codes(self):
        self.assertEqual(self.main(), 0)
        self.assertEqual(self.main(count=C.SIGNED_COUNT - 1), 1)
        self.assertEqual(self.main(count=0), 1)
        self.assertEqual(self.main(failure='x'), 1)
        self.assertEqual(self.main('--skip-self-tests'), 3)
        self.assertEqual(self.main('--group', '無い群'), 1)        # 比べた件数が 0


class MutationTests(unittest.TestCase):
    """変異の表と、比較器の結果の読み方。"""

    def test_every_patch_has_a_watcher(self):
        self.assertEqual({p.name[:-len('.patch')] for p in M.MUTATIONS.glob('c-*.patch')}, set(M.COMPARE_TARGETS))
        self.assertEqual(len(M.COMPARE_TARGETS), 9)
        groups = {c.group for c, _ in C.full_cases()}
        for name, (prefixes, ids) in M.COMPARE_TARGETS.items():
            with self.subTest(name=name):
                self.assertTrue(prefixes)
                for prefix in prefixes:
                    self.assertEqual(len([g for g in groups if g.startswith(prefix)]), 1)
                self.assertLessEqual(set(ids), set(C.SELFTEST_IDS))
        for name in ('c-hooks-skip', 'c-config-skip'):      # この 2 つは旧 selftest の流しでも落ちること
            self.assertTrue(M.COMPARE_TARGETS[name][1])

    def test_the_result_line_is_read(self):
        line = 'S3I-C: 群 D hooks の違い: 20 件・組 104・失敗 6 件・いちばん長い件 3.1 秒\n'
        self.assertEqual(M.compare_failures('D ', line, ''), 6)
        for text in ('', line.replace('群 D', '群 E'), line + 'strace が使えない(--require-strace)\n',
                     line + '  異常: D/x: Rustの take が失敗した(1)\n'):
            with self.subTest(text=text), self.assertRaises(AssertionError):
                M.compare_failures('D ', text, '')


class ScriptNameTests(unittest.TestCase):
    def test_the_list_of_names_is_fixed(self):
        names = C.script_names()
        self.assertEqual(len(names), C.SCRIPT_NAMES_FIXED[0])
        with mock.patch.object(C, 'SCRIPT_NAMES_FIXED', (len(names), '0' * 64)), self.assertRaises(Exception):
            C.script_names()


if __name__ == '__main__':
    unittest.main()
