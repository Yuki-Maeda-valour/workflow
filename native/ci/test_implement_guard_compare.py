#!/usr/bin/env python3
"""S3I-C と S3I-C2 の比較器(check_implement_guard_compare.py)自身の検査。正しい例を先に通し、1 つずつを壊した結果を
すべて失敗と判定することを確かめる(CHANGE の行の欠け・BASE の値の取り違え・消した境界の印の終了値・git の列の違い・
足した objects の違い・途中の変更の外れ・記録の違い・元のリポジトリの変更・件数と固定ファイルの違い・旧 selftest の
包みの行き先)。旧版と Rust は起動しない(包みの検査だけ、偽の実行物を bash で流す)。"""
import dataclasses
import importlib.util
import json
import os
from pathlib import Path
import re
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

NORMAL = b'RESULT=normal\nWORKTREE_CHANGED=no\nGITMETA_CHANGED=no\n'
CHANGED = (b'RESULT=takeover\nWORKTREE_CHANGED=yes\nGITMETA_CHANGED=yes\nCHANGE=status\t?? x\n'
           b'CHANGE=untracked-changed\tu1.txt\nCHANGE=refs\t+ refs/heads/x 1\nBASE=u1.txt\tok\n')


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


def read(code, stdout=b'', stderr=b'', launches=(), records=(), copies=0):
    return C.Read(types.SimpleNamespace(result=FakeResult(code, stdout, stderr)), list(launches), copies, (stdout, stderr), list(records))


def case(**kw):
    return C.Case('群', '件', None, (None, None), **kw)


def stopped(reason):
    skipped = b'no' if reason == 'retake-failed' else b'yes'
    return b'RESULT=incomparable\nREASON=' + reason.encode() + b'\nGIT_SKIPPED=' + skipped + b'\n'


RETAKE = 'ERROR [retake-failed] 5 要素を取り直せない: write-tree が失敗した(rc=128): fatal: x\n'.encode()


class PairTests(unittest.TestCase):
    """judge_pair。"""

    def problems(self, old, new, sub='compare'):
        found = []
        C.judge_pair(old, new, sub, found)
        return found

    @staticmethod
    def pair(sub='compare'):
        """最後まで進んだ組。compare は、変化のある判定。"""
        def one():
            if sub == 'config-check':
                return read(0, b'CONFIG=same\nGIT_SKIPPED=no\n', b'', [launch()], [raw(False)])
            return read(31, CHANGED, b'NOTE: a\n', [launch(), launch((b'git', b'diff'))], [raw(False), raw(True)])
        return one(), one()

    def test_the_good_pairs_pass(self):
        for sub in C.SUBS:
            self.assertEqual(self.problems(*self.pair(sub), sub), [])
        for reason in (*C.CHECK_REASONS, 'retake-failed'):
            with self.subTest(reason=reason):
                self.assertEqual(self.problems(read(33, stopped(reason)), read(33, stopped(reason))), [])

    def test_a_missed_difference_is_a_failure(self):
        """旧版が照合の失敗で止まったのに、Rust が取り直しへ進んだ。"""
        for reason in C.CHECK_REASONS:
            for new in (read(0, NORMAL), read(31, CHANGED), read(33, stopped('retake-failed'), RETAKE)):
                with self.subTest(reason=reason, code=new.result.code):
                    self.assertTrue(self.problems(read(33, stopped(reason)), new))

    def test_the_retired_code_is_a_failure(self):
        """消した境界の印の終了値は、両側が同じでも、どのサブコマンドでも不合格。"""
        for sub in C.SUBS:
            for old in (read(0, NORMAL), read(C.RETIRED_CODE)):
                with self.subTest(sub=sub, old=old.result.code):
                    self.assertTrue(any('消した境界の印' in p for p in self.problems(old, read(C.RETIRED_CODE), sub)))

    def test_each_wrong_judgement_is_caught(self):
        changes = {
            'CHANGE の行の欠け': (b'CHANGE=untracked-changed\tu1.txt\n', b''),
            'CHANGE の行の並び': (b'CHANGE=status\t?? x\nCHANGE=untracked-changed\tu1.txt\n',
                             b'CHANGE=untracked-changed\tu1.txt\nCHANGE=status\t?? x\n'),
            'BASE の値の取り違え': (b'BASE=u1.txt\tok\n', b'BASE=u1.txt\tmissing\n'),
            'BASE の行の欠け': (b'BASE=u1.txt\tok\n', b''),
            'RESULT': (b'RESULT=takeover', b'RESULT=fallback'),
            '作業ツリーの欄': (b'WORKTREE_CHANGED=yes', b'WORKTREE_CHANGED=no'),
            '末尾の改行': (b'ok\n', b'ok'),
        }
        for label, (a, b) in changes.items():
            with self.subTest(label=label):
                self.assertEqual(CHANGED.count(a), 1)
                self.assertTrue(self.problems(read(31, CHANGED), read(31, CHANGED.replace(a, b))), f'{label} を見逃した')

    def test_each_broken_result_is_caught(self):
        changes = {
            '終了値': lambda n: setattr(n.result, 'code', 1),
            'stdout': lambda n: setattr(n, 'text', (b'x', n.text[1])),
            'stderr': lambda n: setattr(n, 'text', (n.text[0], b'x')),
            'git が足りない': lambda n: n.launches.pop(),
            'git が多い': lambda n: n.launches.append(launch()),
            'git の argv': lambda n: n.launches[0]['argv'].append(b'-x'),
            'git の環境': lambda n: n.launches[-1]['env'].append(b'X=1'),
            'git の cwd': lambda n: n.launches[0].__setitem__('cwd', b'/y'),
            'cp の起動': lambda n: setattr(n, 'copies', 1)}
        for sub in C.SUBS:
            for label, change in changes.items():
                with self.subTest(sub=sub, label=label):
                    old, new = self.pair(sub)
                    change(new)
                    self.assertTrue(self.problems(old, new, sub), f'{label} を見逃した')

    def test_the_old_reader_may_copy_only_in_development(self):
        old, new = self.pair()
        new.copies = 1
        with mock.patch.object(C, 'OLD_READER', True):
            self.assertEqual(self.problems(old, new), [])


class SignalTests(unittest.TestCase):
    """judge_signal: 信号を送った旧版と Rust の終わり方。"""

    def problems(self, old, new, sub, ignored):
        found = []
        C.judge_pair(old, new, sub, found)
        C.judge_signal(C.Signals('清潔', sub, C.signal.SIGTERM, (1, 0), ignored), old, new, found)
        return found

    def pair(self, ignored):
        def one():
            return read(0, NORMAL, b'', [launch()]) if ignored else read(20, b'', b'', [launch()])
        return one(), one()

    def test_the_good_pairs_pass(self):
        for sub in C.SUBS:
            for ignored in (False, True):
                with self.subTest(sub=sub, ignored=ignored):
                    self.assertEqual(self.problems(*self.pair(ignored), sub, ignored), [])

    def test_the_way_to_end_is_fixed(self):
        """両側が同じでも、信号が効かなかった・無視した信号で止まった・途中で終わったのに stdout へ書いた件は不合格。"""
        for sub in C.SUBS:
            for ignored in (False, True):
                with self.subTest(sub=sub, ignored=ignored):
                    self.assertEqual(len(self.problems(*self.pair(not ignored), sub, ignored)), 2 if ignored else 4)
        for text in (NORMAL, CHANGED, b'CONFIG=same\nGIT_SKIPPED=no\n', b'\n'):
            with self.subTest(text=text):
                self.assertEqual(len(self.problems(read(20, text), read(20, text), 'compare', False)), 2)

    def test_only_one_side_is_wrong(self):
        for side in (0, 1):
            pair = list(self.pair(False))
            pair[side] = read(0, NORMAL, b'', [launch()])
            self.assertTrue(self.problems(*pair, 'compare', False))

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
                    checks, retakes = C.SIGNAL_POINTS[name]
                    self.assertEqual(C.SIGNAL_POINTS[name.removesuffix('・system の設定なし')], (checks + 1, retakes))

    def test_only_the_old_reader_is_waited_for(self):
        """旧版には落ち着いてから、Rust には止めた直後に送る。"""
        order = []

        def once(_world, _watch, _record, legacy, _sub, _env, during=None, **_kw):
            if during is not None:
                order.append('旧版' if legacy else 'Rust')
                during(types.SimpleNamespace(pid=77))
            return read(20, b'', b'', [launch()], records=[raw(False)])
        case = C.Signals('清潔', 'config-check', C.signal.SIGINT, (1, 0))
        with mock.patch.object(C, 'prepare', return_value=(None, [C.Record(s, '', '', '') for s in 'OR'], {})), mock.patch.object(C, 'read_once', side_effect=once), \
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
        wrong = C.self_config('repo/.git/config')
        new = [({}, C.SELF_SAME, True), ({}, wrong, True)]
        without = {'GIT_CONFIG_NOSYSTEM': '1'}
        old = [('止まる', False), (without, C.SELF_SAME, True), (without, wrong, True)]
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
    CHECK, COMPARE = C.SELF_SAME
    STOP = C.stopped_compare('hooks-changed', 'x')
    STOP_TEXT = STOP[3].encode()

    def problem(self, code, stdout, stderr=b'', want=CHECK, records=(), sub='config-check', copies=0, **kw):
        try:
            C.judge_expected(read(code, stdout, stderr, records=records, copies=copies), sub, *want, **kw)
        except C.Mismatch as error:
            return str(error)
        return ''

    def test_the_good_results_pass(self):
        git, both = [raw(False)], [raw(False), raw(True)]
        check, compare = self.CHECK[3].encode(), self.COMPARE[3].encode()
        self.assertEqual(self.problem(0, check, records=git), '')
        self.assertEqual(self.problem(0, check, observed=False), '')
        self.assertEqual(self.problem(33, self.STOP_TEXT, self.HOOKS, self.STOP, sub='compare'), '')
        self.assertEqual(self.problem(0, compare, b'', self.COMPARE, both, 'compare'), '')

    def test_each_wrong_result_is_caught(self):
        git, both, stop = [raw(False)], [raw(False), raw(True)], {'want': self.STOP, 'sub': 'compare'}
        check, good = self.CHECK[3].encode(), {'want': self.COMPARE, 'sub': 'compare'}
        compare = self.COMPARE[3].encode()
        for label, args, kw in (
                ('0 の stdout が空', (0, b''), {'records': git}),
                ('0 の stdout に余分な行', (0, check + b'X=1\n'), {'records': git}),
                ('0 の GIT_SKIPPED', (0, check.replace(b'=no', b'=yes')), {'records': git}),
                ('0 で git を起動しない', (0, check), {}),
                ('stderr に書いた', (0, check, b'x\n'), {'records': git}),
                ('cp を起動した', (0, check), {'records': git, 'copies': 1}),
                ('config-check が元のリポジトリへ git', (0, check), {'records': both}),
                ('compare が元のリポジトリへ git を起動しない', (0, compare), {'records': git, **good}),
                ('compare が隔離した git だけの数を起動した', (0, compare), {**good}),
                ('compare の判定に余分な CHANGE', (0, compare + b'CHANGE=refs\tx\n'), {'records': both, **good}),
                ('消した境界の印', (C.RETIRED_CODE, compare), {'records': both, **good}),
                ('33 の GIT_SKIPPED が no', (33, self.STOP_TEXT.replace(b'SKIPPED=yes', b'SKIPPED=no'), self.HOOKS), stop),
                ('33 の CHANGE の行が無い', (33, self.STOP_TEXT.split(b'CHANGE=')[0], self.HOOKS), stop),
                ('観測器が無くても stdout を見る', (33, b'REASON=hooks-changed\nGIT_SKIPPED=no\n', self.HOOKS), {'observed': False, **stop}),
                ('33 の REASON', (33, self.STOP_TEXT.replace(b'hooks-', b'config-'), self.HOOKS), stop),
                ('33 の stderr が無い', (33, self.STOP_TEXT), stop),
                ('33 の stderr の名前', (33, self.STOP_TEXT, b'ERROR [config-changed] x\n'), stop),
                ('33 で git を起動した', (33, self.STOP_TEXT, self.HOOKS), {'records': git, **stop})):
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
        self.assertEqual(C.verdict(read(0, NORMAL), 'compare'), C.named(run_rc='0'))
        self.assertEqual(C.verdict(read(0, NORMAL), 'compare'), 'normal 作業ツリー=no git メタ=no 変化=[]')
        self.assertEqual(C.verdict(read(31, CHANGED), 'compare'),
                         C.named('status', 'untracked-changed', 'refs', base=('ok',)))
        self.assertEqual(C.verdict(read(33, stopped('retake-failed'), RETAKE), 'compare'), C.failed('write-tree が失敗した(rc=128)'))
        for text in (b'', RETAKE * 2, b'ERROR [other] x\n'):
            with self.subTest(text=text), self.assertRaises(C.Mismatch):
                C.verdict(read(33, stopped('retake-failed'), text), 'compare')
        # RESULT と終了値が合わない・RESULT が無い・config-check の判定
        for code, text, sub in ((31, NORMAL, 'compare'), (0, CHANGED, 'compare'), (20, b'', 'compare'), (0, b'', 'compare'),
                                (2, b'', 'config-check'), (0, NORMAL, 'config-check'), (0, b'CONFIG=same\n', 'config-check')):
            with self.subTest(code=code, text=text, sub=sub):
                self.assertEqual(C.verdict(read(code, text), sub), f'rc {code}')

    def test_the_target_names_follow_the_old_table(self):
        self.assertEqual(C.named(), 'fallback 作業ツリー=no git メタ=no 変化=[]')
        self.assertEqual(C.named('refs'), 'takeover 作業ツリー=no git メタ=yes 変化=[refs]')
        self.assertEqual(C.named('status', 'status', run_rc='00'), 'normal 作業ツリー=yes git メタ=no 変化=[status status]')
        with self.assertRaises(AssertionError):
            C.named('知らない分類')

    def test_the_expected_names(self):
        retake = C.failed('x')
        self.assertTrue(C.expected_name(None, 'rc 1'))
        for name in (C.named(), C.named('refs'), C.named(run_rc='0'), retake):
            self.assertTrue(C.expected_name(C.PASSED, name))
            self.assertTrue(C.expected_name(name, name))
        for want, name in ((C.PASSED, 'hooks-changed/yes'), (C.PASSED, 'rc 0'), (C.named('refs'), C.named('stash')),
                           (C.named('status', base=('ok',)), C.named('status', base=('missing',))), (retake, C.failed('y'))):
            with self.subTest(want=want, name=name):
                self.assertFalse(C.expected_name(want, name))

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

        def once(world, watch, record, legacy, sub, env, *, run_rc='0', **_kw):
            if touch and (legacy or subs == ('compare',)) and not done:
                done.append(touch(record))
            return make(sub)[0 if legacy else 1]
        now = C.Case('群', '件', None, want, subs=subs, **kw)
        with mock.patch.object(C, 'prepare', return_value=(self.world, self.records, {})), \
                mock.patch.object(C, 'read_once', side_effect=once), \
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

    def test_each_run_rc_has_its_own_target(self):
        good = (None, (C.named(run_rc='0'), C.named(run_rc='0')))
        outcome = self.run_with(good, lambda _sub: (read(0, NORMAL), read(0, NORMAL)), subs=('compare',), rcs=('0', '00'))
        self.assertEqual((outcome.cases, outcome.reads), (1, 4))
        self.assertEqual(outcome.verdicts[0][2], (None, *good[1]))
        with self.assertRaisesRegex(C.Mismatch, '--run-rc 1: 旧版の結果が狙いと違う'):
            self.run_with((None, (C.named(run_rc='0'), C.named())), lambda _sub: (read(0, NORMAL), read(0, NORMAL)),
                          subs=('compare',), rcs=('0', '1'))
        with self.assertRaises(AssertionError):
            self.run_with((None, (C.PASSED,)), self.hooks, subs=('compare',), rcs=('0', '1'))

    def grown(self, sides):
        """compare が objects を足す件。sides は、足す読み手(旧版は True)と足す名前。"""
        objects, times = self.base / 'repo/.git/objects', []

        def once(world, watch, record, legacy, sub, env, **_kw):
            times.append(legacy)
            for name in sides.get(legacy, ()):
                target = objects / name
                target.parent.mkdir(exist_ok=True)
                target.write_text('')
            return read(0, NORMAL)
        case = C.Case('群', '件', None, (None, C.PASSED), subs=('compare',), grows=True)
        with mock.patch.object(C, 'prepare', return_value=(self.world, self.records, {})), \
                mock.patch.object(C, 'read_once', side_effect=once):
            C.run_quad(case, self.base, None, C.Outcome())
        self.assertEqual(times, [False, True] * 2)              # Rust が先(旧版の足した物に助けられない)
        self.assertEqual(sorted(p.name for p in objects.rglob('*')), ['ab'])        # 読むたびに元へ戻す

    def test_the_added_objects_are_compared(self):
        self.grown({True: ['cd/1', 'ab/2'], False: ['ab/2', 'cd/1']})
        for label, sides in (('Rust が足さない', {True: ['cd/1']}), ('Rust だけが足す', {False: ['cd/1']}),
                             ('名前が違う', {True: ['cd/1'], False: ['cd/2']}), ('どちらも足さない', {})):
            with self.subTest(label=label), self.assertRaisesRegex(C.Mismatch, 'objects'):
                self.grown(sides)

    def test_lost_objects_are_a_failure(self):
        lost = self.base / 'repo/.git/objects/ab/00'
        lost.write_text('')
        with self.assertRaisesRegex(C.Mismatch, 'objects'):
            self.run_with((None, C.PASSED), lambda _sub: (read(0, NORMAL), read(0, NORMAL)), lambda _r: lost.unlink(),
                          subs=('compare',))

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
        one = C.Outcome(reads=4, cases=1, verdicts=[('群', '件', ('same', C.named()))])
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

    def test_every_new_case_has_a_target(self):
        """群 L〜P と H 出力の compare の件は、旧版の結果の名前を件ごとに狙う(狙いの無い件を残さない)。"""
        loose = [c.group + '/' + c.label for c, runner in C.full_cases() if runner is C.run_quad and c.group[0] in 'LMNOP'
                 and any(want is None for _, _, want in C.steps_of(c))]
        self.assertEqual(loose, [])

    def test_the_fixed_list_is_the_same_on_every_machine(self):
        """Linux の形でも Mac の形でも、件の一覧が固定と同じこと(Mac の範囲でもこの自己検査を流す)。"""
        fixed = C.fixed_json('case_lists.json')['lists']
        for linux, system in ((True, 'linux'), (False, 'darwin')):
            with self.subTest(system=system), mock.patch.object(C.sys, 'platform', system), \
                    mock.patch.object(C, 'LINUX', linux), mock.patch.object(C.T, 'LINUX', linux), \
                    mock.patch.object(C.A, 'LINUX', linux):
                self.assertEqual(C.case_lists(), fixed)

    def test_the_measured_points_are_fixed(self):
        """旧版の測定の固定期待: 信号は地点ごとに TERM・INT・HUP の 3 つ・道具の失敗と記録の形の数が決めた値であること。"""
        def read(name):
            return json.loads((C.FIXTURES / name).read_text(encoding='utf-8'))
        rows = read('expected_old_compare_signals.json')['signals']
        points = [tuple(r[k] for k in ('layout', 'sub', 'scenario', 'tool', 'line', 'rust_point', 'occurrence')) for r in rows]
        self.assertEqual((len(rows), len(set(points))), (843, 281))
        self.assertEqual([r['signal'] for r in rows], ['TERM', 'INT', 'HUP'] * 281)
        self.assertTrue(all(r['stable'] for r in rows))
        faults = read('expected_old_compare.json')
        self.assertEqual([len(faults[k]) for k in ('faults', 'held_work', 'roots')], [45, 33, 10])

    def test_every_check_reason_is_seen(self):
        """旧版の照合の失敗の REASON 6 つが、固定した結果の一覧に在ること。"""
        text = json.dumps(C.fixed_json('verdicts.json'), ensure_ascii=False)
        for reason in (*C.CHECK_REASONS, 'retake-failed'):
            self.assertIn(reason, text)

    def test_every_change_and_base_is_seen(self):
        """CHANGE の分類のすべてと BASE の値と RESULT が、固定した結果の一覧に在ること。"""
        names = [n for row in C.fixed_json('verdicts.json').values() for n in row if n and n.split(' ')[0] in C.RESULT_CODES]
        self.assertEqual({n.split(' ')[0] for n in names}, set(C.RESULT_CODES))
        seen = {word for n in names for word in n.split('変化=[')[1].split(']')[0].split()}
        self.assertEqual(seen, {*C.WORKTREE_CLASSES, *C.GITMETA_CLASSES})
        bases = {word for n in names if '退避=[' in n for word in n.split('退避=[')[1].rstrip(']').split()}
        self.assertEqual(bases, {'ok', 'unverified'})


class SelftestWrapperTests(unittest.TestCase):
    """旧 selftest の包み: 決めたサブコマンドは Rust だけ・ほかは旧版だけへ渡す。"""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def script(self, name, code, out='', err=''):
        path = self.root / name
        path.write_text(f'#!/usr/bin/env bash\nprintf "%s" "{out}"\nprintf "%s" "{err}" >&2\nexit {code}\n')
        path.chmod(0o755)
        return path

    def run_wrapper(self, sub, rust, old, subs=C.SUBS):
        directory = self.root / f'wrap-{len(list(self.root.iterdir()))}'
        with mock.patch.object(C, 'OLD', old):
            wrapper, log = C.write_wrapper(directory, rust, subs)
        done = subprocess.run(['bash', str(wrapper), sub], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
        return done.returncode, done.stdout, done.stderr, log.read_text() if log.exists() else ''

    def test_routes(self):
        rust, old = self.script('rust', 7, 'R', 'r'), self.script('old', 5, 'O', 'o')
        for sub in C.SUBS:
            self.assertEqual(self.run_wrapper(sub, rust, old), (7, 'R', 'r', sub + '\n'))
        self.assertEqual(self.run_wrapper('take', rust, old), (5, 'O', 'o', ''))
        # 変異 c-hooks-skip・c-config-skip と r- の包み: compare だけ Rust
        self.assertEqual(self.run_wrapper('compare', rust, old, ('compare',)), (7, 'R', 'r', 'compare\n'))
        self.assertEqual(self.run_wrapper('config-check', rust, old, ('compare',)), (5, 'O', 'o', ''))

    def test_no_result_goes_back_to_the_old_version(self):
        """Rust がどの終了値(消した境界の印・起動の失敗を含む)で終わっても、旧版へ回さない。"""
        old = self.script('old', 0, 'O')
        for code in (C.RETIRED_CODE, 20, 33, 127):
            for sub in C.SUBS:
                with self.subTest(code=code, sub=sub):
                    self.assertEqual(self.run_wrapper(sub, self.script(f'rust{code}', code), old), (code, '', '', sub + '\n'))
        # 無いファイルを起動したときの終了値は、包みを動かす bash の版で違う(3.2 は 126・4.4 以降は 127)。同じ bash で測る。
        missing = self.root / '無い'
        failed = subprocess.run(['bash', '-c', 'exec "$1"', 'bash', str(missing)], capture_output=True, timeout=60).returncode
        self.assertIn(failed, (126, 127))
        code, out, _, log = self.run_wrapper('compare', missing, old)
        self.assertEqual((code, out, log), (failed, '', 'compare\n'))

    def run_all(self, got, allowed=()):
        """1 つの ID の結果を差し替えて run_selftests を流す。got は Rust 流しの行。"""
        def once(case_id, _root, rust):
            return (case_id, got if rust else [('PASS', case_id, '行')], 1 if rust else 0)
        outcome = C.Outcome()
        with mock.patch.object(C, 'selftest_once', side_effect=once), mock.patch('builtins.print'), \
                mock.patch.object(C, 'fixed_json', return_value={'items': [{'case': c, 'line': t} for c, t in allowed]}), \
                mock.patch.object(C.A, 'judge_selftest', side_effect=lambda old, rust, allow, least: (
                    1, 0, [t for _, lines, _ in rust for v, c, t in lines if v == 'FAIL' and (c, t) not in allow])):
            C.run_selftests(str(self.root), outcome, 1, ('A',))
        return outcome

    def test_only_the_allowed_lines_may_fail(self):
        self.assertEqual(self.run_all([('PASS', 'A', '行')]).failures, [])
        self.assertEqual(self.run_all([('FAIL', 'A', '行')], allowed=[('A', '行')]).failures, [])
        found = self.run_all([('FAIL', 'A', '行')])
        self.assertEqual((len(found.failures), found.cases), (1, 0))

    def test_the_allowed_list_has_reasons_and_a_floor(self):
        data = C.fixed_json('selftest_allowed.json')
        self.assertEqual((data['count'], len(data['items'])), (6, 6))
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

    def main(self, *args, count=C.SIGNED_COUNT, marks=2, failure=None):
        def no_mark(_root, outcome):
            outcome.cases += marks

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
                        mock.patch.object(C, 'run_signed', side_effect=signed), mock.patch('builtins.print'), \
                        mock.patch.object(C, 'run_no_mark', side_effect=no_mark):
                    return C.main(['--fixture', str(fake), '--scope', 'signed', *args])
            finally:
                (C.T.FIXTURE, C.A.FIXTURE, C.T.BASH, C.A.BASH, C.A.TOOLS, C.REQUIRE_STRACE, C.OLD_READER,
                 C.T.REQUIRE_STRACE) = kept

    def test_codes(self):
        self.assertEqual(self.main(), 0)
        self.assertEqual(self.main(count=C.SIGNED_COUNT - 1), 1)
        self.assertEqual(self.main(count=0), 1)
        self.assertEqual(self.main(marks=1), 1)
        self.assertEqual(self.main(failure='x'), 1)
        self.assertEqual(self.main('--skip-self-tests'), 3)
        self.assertEqual(self.main('--group', '無い群'), 1)        # 比べた件数が 0


class ProductForm(unittest.TestCase):
    """D3(#626): 製品の形(--product)で流さない群の件数と、書き出しの拒否。"""

    def test_the_count_left_to_the_entry_is_fixed(self):
        self.assertEqual(len(C.CLOSED_SETS) * len(C.CLOSED_SCENARIOS), 24)
        self.assertEqual(len(C.fixed_json('closed_fds.json')['cases']), 24)

    def test_the_fixed_values_are_not_written_from_the_product(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / 'dev-workflow'
            target.write_text('#!/bin/sh\n')
            target.chmod(0o755)
            with mock.patch.dict(os.environ, {C.A.PRODUCT_VARIABLE: str(target)}), mock.patch.object(C.T, 'check_sources'), \
                    mock.patch.object(C.T, 'FIXTURE', None), mock.patch.object(C.A, 'FIXTURE', None), mock.patch.object(C.A, 'PREFIX', ()), \
                    mock.patch.object(C, 'REQUIRE_STRACE', False), mock.patch.object(C.T, 'REQUIRE_STRACE', False), \
                    mock.patch.object(C, 'OLD_READER', False), mock.patch.object(C.sys, 'version_info', (3, 10, 11)), \
                    self.assertRaisesRegex(SystemExit, '--write-fixed'):
                C.main(['--product', '--write-fixed', temp])

    def test_the_wrapper_starts_the_product_with_its_command_name(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / 'dev-workflow'
            target.write_text('#!/bin/sh\nprintf "<%s>" "$@"\n')
            target.chmod(0o755)
            for prefix, want in (((), b'<compare><a b>'), (('implement-guard',), b'<implement-guard><compare><a b>')):
                with self.subTest(prefix=prefix), mock.patch.object(C.A, 'PREFIX', prefix):
                    path, _ = C.write_wrapper(Path(temp) / f'w{len(prefix)}', target)
                    done = subprocess.run(['bash', str(path), 'compare', 'a b'], capture_output=True)
                self.assertEqual((done.returncode, done.stdout), (0, want))


class RetiredMarkTests(unittest.TestCase):
    """消した境界の印の文字が、実行物とソースに残っていれば不合格。"""

    def run_with(self, binary, source, count=10):
        with tempfile.TemporaryDirectory() as temp:
            fixture, sources = Path(temp) / 'fixture', Path(temp) / 'src/sub'
            fixture.write_bytes(binary)
            sources.mkdir(parents=True)
            for i in range(count):
                (sources / f'{i}.rs').write_bytes(source if i == count - 1 else b'fn a() {}\n')
            outcome = C.Outcome()
            with mock.patch.object(C.T, 'FIXTURE', str(fixture)), mock.patch.object(C, 'IG_SOURCES', sources.parent):
                C.run_no_mark('', outcome)
        return outcome.cases, len(outcome.failures)

    def test_the_mark_is_searched_in_both(self):
        self.assertEqual(self.run_with(b'\x7fELF', b''), (2, 0))
        self.assertEqual(self.run_with(b'\x7fELF[s3i-c-boundary]\0', b''), (1, 1))
        self.assertEqual(self.run_with(b'\x7fELF', b'"ERROR [s3i-c-boundary] x"'), (1, 1))
        with self.assertRaises(C.Mismatch):
            self.run_with(b'', b'', count=1)


class MidwayTests(unittest.TestCase):
    """読みの途中の変更: 止める git の番号と、狙った所で止まったこと・元へ戻すこと。"""

    @staticmethod
    def records(*kinds):
        return [dict(raw(kind), seq=i + 1) for i, kind in enumerate(kinds)]

    def test_the_stop_is_the_first_real_git_or_the_one_before(self):
        for kinds, at, want in (((False, False, True, True), 'first', 3), ((False, False, True, True), 'last', 2)):
            with mock.patch.object(C, 'read_once', return_value=read(0, records=self.records(*kinds))):
                self.assertEqual(C.stop_number(None, None, None, 'compare', {}, at), want)
        for kinds in ((), (False,), (True, True)):
            with mock.patch.object(C, 'read_once', return_value=read(0, records=self.records(*kinds))), self.assertRaises(C.Mismatch):
                C.stop_number(None, None, None, 'compare', {}, 'first')

    def test_the_change_is_undone_and_the_place_is_checked(self):
        for at, number, good in (('first', 2, True), ('last', 2, False), ('last', 1, True), ('first', 1, False), ('first', 9, False)):
            done, watch = [], mock.Mock()

            def once(*_args, during=None, **_kw):
                during(mock.Mock())
                return read(0, records=self.records(False, True))
            midway = C.Midway(at, lambda _w: done.append('変える'), lambda _w: done.append('戻す'))
            with self.subTest(at=at, number=number), mock.patch.object(C, 'read_once', side_effect=once):
                if good:
                    C.read_midway(None, watch, None, True, 'compare', {}, midway, number)
                else:
                    with self.assertRaises(C.Mismatch):
                        C.read_midway(None, watch, None, True, 'compare', {}, midway, number)
                self.assertEqual(done, ['変える', '戻す'])
                watch.git.release.assert_called_once_with(number)

    def test_a_reader_that_ends_early_is_a_failure(self):
        watch = mock.Mock()
        watch.git.stopped.return_value = None
        done = []
        with self.assertRaises(C.Mismatch):
            C.midway_during(watch, 1, done.append)(types.SimpleNamespace(poll=lambda: 0))
        self.assertEqual(done, [])
        watch.git.release.assert_called_once_with(1)


class KilledGitTests(unittest.TestCase):
    """信号で終わる git: 止める場所・信号の送り先・知らせの行の番号の伏せ方。"""
    NOTICE = b'implement-guard.sh: line 2070: %5d Killed                  git x > "$WORK/a" 2> "$WORK/b"\nERROR [retake-failed] y\n'

    def test_the_site_is_found_by_words(self):
        records = [dict(raw(real), seq=i + 1, argv=argv) for i, (real, argv) in enumerate((
            (False, [b'git', b'ls-files', b'-s']), (True, [b'git', b'ls-files', b'-s']), (True, [b'git', b'diff']), (True, [b'git', b'diff'])))]
        with mock.patch.object(C, 'read_once', return_value=read(0, records=records)):
            for site, want in ((C.Site((b'ls-files', b'-s')), 2), (C.Site((b'ls-files',), 0, True), 1), (C.Site((b'diff',), 1), 4),
                               (C.Site((b'diff',), -2), 3), (C.Site((b'diff',), 2), None), (C.Site((b'diff',), -3), None),
                               (C.Site((b'diff',), 0, True), None)):
                with self.subTest(site=site):
                    if want is None:
                        with self.assertRaises(C.Mismatch):
                            C.stop_number(None, None, None, 'compare', {}, site)
                    else:
                        self.assertEqual(C.stop_number(None, None, None, 'compare', {}, site), want)

    def test_only_the_number_of_the_killed_git_is_hidden(self):
        for pid in (7, 1234, 99999, 1234567):
            text = C.M.mask_notice(self.NOTICE % pid, pid)
            self.assertIn(b'line 2070: <pid> Killed                  git x', text)
            self.assertEqual(C.M.mask_notice(self.NOTICE % (pid + 1), pid), self.NOTICE % (pid + 1))      # ほかの番号は残る
        self.assertEqual(C.M.mask_notice(b'a: line 1: 12 Killed x\n', 12), b'a: line 1: 12 Killed x\n')        # 幅が違う
        self.assertEqual(C.M.mask_notice(b'x    12 Killed\n', 12), b'x    12 Killed\n')

    def killed(self, stderr, stopped=4321, words=(b'diff',)):
        records = [dict(raw(True), seq=1, argv=[b'git', b'diff'], pid=4321)]
        watch = mock.Mock()
        watch.git.stopped.return_value = stopped

        def once(*_args, during=None, **_kw):
            during(mock.Mock())
            return read(33, b'', stderr, records=records)
        with mock.patch.object(C, 'read_once', side_effect=once), mock.patch.object(C.os, 'kill') as kill:
            got = C.read_midway(None, watch, None, True, 'compare', {}, C.Midway(C.Site(words), 9), 1)
        kill.assert_called_once_with(stopped, 9)
        watch.git.release.assert_called_once_with(1)
        return got

    def test_the_signal_goes_to_the_stopped_git(self):
        self.assertIn(b'<pid> Killed', self.killed(self.NOTICE % 4321).text[1])
        self.assertIn(b' 4322 Killed', self.killed(self.NOTICE % 4322).text[1])
        for change in ({'stopped': 4322}, {'words': (b'status',)}):       # 記録した子の番号と違う・狙った git でない
            with self.subTest(change=change), self.assertRaises(C.Mismatch):
                self.killed(self.NOTICE % 4321, **change)

    def test_a_missing_or_different_notice_is_a_failure(self):
        good = self.killed(self.NOTICE % 4321)
        for other in (b'ERROR [retake-failed] y\n', self.NOTICE % 4322, (self.NOTICE % 4321).replace(b'2070', b'2071'),
                      (self.NOTICE % 4321).replace(b'Killed     ', b'Terminated ')):
            problems = []
            C.judge_pair(good, self.killed(other), 'compare', problems)
            self.assertTrue(problems, other)
        problems = []
        C.judge_pair(good, self.killed(self.NOTICE % 4321), 'compare', problems)
        self.assertEqual(problems, [])

    def test_every_site_is_killed_and_the_signals_cover_the_forms(self):
        labels = [c.label for c in C.group_killed()]
        self.assertEqual(len(labels), len(set(labels)))
        self.assertEqual(sum(label.startswith('KILL: ') for label in labels), 33)
        for word in ('TERM', 'HUP', 'INT', 'PIPE', 'SEGV(core の上限 0)', 'SEGV(core の上限 1)'):
            for name in ('ls-files -s', 'symbolic-ref', '下の diff', '下の空ツリーの hash-object'):
                self.assertIn(f'{word}: {name}', labels)


class ExtraLineTests(unittest.TestCase):
    """認める差(EXTRA_STDERR): 決めた件の、stderr の後ろの決まった 1 行だけを許すこと。"""
    LINE = b'sha256sum: -: Input/output error\n'

    def test_only_one_case_has_the_line(self):
        self.assertEqual(C.EXTRA_STDERR, {C.SELF_MEM: self.LINE})
        self.assertEqual([(c.group, c.label) for c, _ in C.full_cases() if (c.group, c.label) in C.EXTRA_STDERR or '認める差' in c.label],
                         [C.SELF_MEM])

    def failures(self, key, new_err, old_err=b'', new_out=NORMAL, code=0):
        """run_quad を、起動だけ差し替えて最後まで流す。不合格の文(合格なら None)。"""
        def once(_world, _watch, _record, legacy, *_args, **_kw):
            return read(0, NORMAL, old_err) if legacy else read(code, new_out, new_err)
        records = [C.Record(side, '/s/guard-A', '', '') for side in 'OR']
        one = C.Case(*key, None, (None, None), subs=('compare',))
        with mock.patch.object(C, 'read_once', side_effect=once), mock.patch.object(C, 'prepare', return_value=(None, records, {})), \
                mock.patch.object(C, 'surroundings', return_value=({}, set())), mock.patch.object(C, 'restore_objects'):
            try:
                C.run_quad(one, None, None, C.Outcome())
            except C.Mismatch as error:
                return str(error)
        return None

    def test_the_line_is_allowed_exactly_once_and_only_there(self):
        other = (C.SELF_MEM[0], 'ほかの件')
        self.assertIsNone(self.failures(C.SELF_MEM, self.LINE))
        self.assertIsNone(self.failures(C.SELF_MEM, b'x\n' + self.LINE, b'x\n'))
        self.assertIsNone(self.failures(other, b''))
        for name, args in (('1 行が無い', (C.SELF_MEM, b'')), ('2 行ある', (C.SELF_MEM, self.LINE * 2)), ('別の件', (other, self.LINE)),
                           ('別の群の同じ名前', (('群', C.SELF_MEM[1]), self.LINE)), ('旧版にも出た', (C.SELF_MEM, self.LINE, self.LINE)),
                           ('前に出た', (C.SELF_MEM, self.LINE + b'x\n', b'x\n')), ('字面が違う', (C.SELF_MEM, self.LINE.replace(b'-', b'x'))),
                           ('stdout も違う', (C.SELF_MEM, self.LINE, b'', CHANGED)), ('終了値も違う', (C.SELF_MEM, self.LINE, b'', NORMAL, 33))):
            with self.subTest(name=name):
                self.assertIsNotNone(self.failures(*args))


class ShownPidTests(unittest.TestCase):
    """CHANGE の行に git 自身の番号が出る件: 伏せるのは、止めた git の番号だけ。"""
    ROW = b'RESULT=normal\nCHANGE=config\t/proc/%d/mem\nCHANGE=refs\t/proc/7/mem\n'

    def test_only_one_case_hides_the_number(self):
        shown = [(c.group, c.label) for c, _ in C.full_cases() if getattr(c, 'midway', None) is not None and c.midway.shows_pid]
        self.assertEqual(shown, [C.SELF_PID])

    def test_only_the_observed_number_is_hidden(self):
        self.assertEqual(C.mask_shown(self.ROW % 41, 41), b'RESULT=normal\nCHANGE=config\t/proc/<pid>/mem\nCHANGE=refs\t/proc/7/mem\n')
        for text in (self.ROW % 42, self.ROW % 411, b'RESULT=normal\n', self.ROW % 41 * 2, (self.ROW % 41).replace(b'CHANGE=config', b'CHANGE=head'),
                     (self.ROW % 41).replace(b'41/mem', b'41/maps')):
            with self.subTest(text=text), self.assertRaises(C.Mismatch):
                C.mask_shown(text, 41)

    def shown(self, stdout, shows_pid):
        watch = mock.Mock()
        watch.git.stopped.return_value = 41

        def once(*_args, during=None, **_kw):
            during(mock.Mock())
            return read(0, stdout, records=[dict(raw(True), argv=[b'git', b'x'], pid=41)])
        with mock.patch.object(C, 'read_once', side_effect=once):
            return C.read_midway(None, watch, None, True, 'compare', {},
                                 C.Midway(C.Site((b'x',)), lambda _w: None, lambda _w: None, shows_pid), 1).text[0]

    def test_the_other_cases_keep_the_number(self):
        self.assertIn(b'/proc/<pid>/mem', self.shown(self.ROW % 41, True))
        self.assertEqual(self.shown(self.ROW % 41, False), self.ROW % 41)
        with self.assertRaises(C.Mismatch):
            self.shown(self.ROW % 42, True)


class NewInWorkTests(unittest.TestCase):
    """作業フォルダに、まだ無い名前の物を先に作る変更。"""

    def test_the_name_must_be_new_and_the_folder_the_only_one(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp) / 'dev-workflow/guard-a/.work-abcdef'
            work.mkdir(parents=True)
            world = types.SimpleNamespace(xdg=Path(temp))
            C.new_in_work('x', Path.mkdir)(world)
            self.assertTrue((work / 'x').is_dir())
            (work / 'y').symlink_to('/nowhere')
            for name in ('x', 'y'):         # もう在る(切れたリンクも)
                with self.assertRaises(C.Mismatch):
                    C.new_in_work(name, Path.mkdir)(world)
            work.with_name('.work-ghijkl').mkdir()
            with self.assertRaises(C.Mismatch):
                C.new_in_work('z', Path.mkdir)(world)


class SpecialFileTests(unittest.TestCase):
    """比較の前提の外の件(run_special): 旧版の結果にかかわらず、Rust が 33 で、固定した形で止まることだけを合格にする。"""
    STOP = C.SPECIAL_STDOUT.replace('<base>', '/b').encode()
    OLD = b'RESULT=normal\nWORKTREE_CHANGED=no\nGITMETA_CHANGED=yes\nCHANGE=config\t/proc/5/mem\n'
    OLD_31 = OLD.replace(b'normal', b'takeover')
    PASS_32 = NORMAL.replace(b'normal', b'fallback')

    WORK_STOP = C.SPECIAL_WORK_STDOUT.encode()
    WORK_OLD = b'RESULT=normal\nWORKTREE_CHANGED=yes\nGITMETA_CHANGED=no\nCHANGE=submodule\tx\n'
    WORK = 8        # 作業ファイルの件の最初の位置

    @staticmethod
    def wrote(target=b'/proc/41/mem'):
        return dict(launch(), fds={1: ('file', 32769, 0, target)})

    def rust(self, code=33, stdout=STOP, stderr=b'', records=(raw(False),) * 4, **kw):
        return read(code, stdout, stderr, [self.wrote()], [dict(r, ppid=41) for r in records], **kw)

    def work(self, code=33, stdout=WORK_STOP, stderr=C.SPECIAL_WORK_STDERR, records=(raw(True),) * 43, **kw):
        return self.rust(code, stdout, stderr, records, **kw)

    def failures(self, new, case=None, stops=False, old=None, number=None, second=None, added=(set(), set())):
        """run_special を、起動だけ差し替えて流す。(不合格の文〈合格なら None〉, 記録の行)。second は、記録 R の Rust の結果。
        added は、(Rust, 旧版)が足した objects。"""
        case = case or C.group_special()[3 if stops else 0]
        records = [C.Record(side, '/s/guard-A', '', '') for side in 'OR']

        def once(_world, _watch, record, legacy, *_args, run_rc, **_kw):
            if not legacy:
                one = second if second and record.side == 'R' else new
                return dataclasses.replace(one, launches=[dict(x) for x in one.launches])
            if old or stops:
                return dataclasses.replace(old or self.rust(), launches=[self.wrote()])
            text = self.WORK_OLD if case.retakes else self.OLD
            if case.opened:
                text = NORMAL
            code, word = (0, b'normal') if run_rc == '0' else (32, b'fallback') if case.opened else (31, b'takeover')
            # 旧版の番号は Rust と違う。伏せない件では、同じ番号にそろえておく
            pid = 52 if case.opened else 41
            return read(code, text.replace(b'normal', word), launches=[self.wrote(b'/proc/%d/mem' % pid)], records=[dict(raw(True), ppid=pid)])
        outcome, turns = C.Outcome(), iter([({}, set())] + [({}, one) for one in added] * 4)
        world = types.SimpleNamespace(base=Path('/b'))
        with mock.patch.object(C, 'prepare', return_value=(world, records, {})), mock.patch.object(C, 'read_midway', side_effect=once), \
                mock.patch.object(C, 'stop_number', return_value=number or case.number), \
                mock.patch.object(C, 'surroundings', side_effect=lambda *_: next(turns)), mock.patch.object(C, 'restore_objects'):
            try:
                C.run_special(case, None, None, outcome)
            except C.Mismatch as error:
                return str(error), outcome
        return None, outcome

    def test_the_stopped_rust_passes_whatever_the_old_one_does(self):
        for stops in (False, True):
            error, outcome = self.failures(self.rust(), stops=stops)
            self.assertIsNone(error)
            self.assertEqual((outcome.cases, outcome.reads, len(outcome.notes)), (1, 0, 2))
            self.assertEqual(['旧版 33' in note for note in outcome.notes], [stops] * 2)

    def test_a_rust_that_goes_through_is_a_failure(self):
        """旧版と全く同じ結果でも、Rust が 0・31・32 で終われば不合格。旧版が止まった時点なら、逆の形と知らせる。"""
        for new in (self.rust(0, self.OLD), self.rust(31, self.OLD_31), self.rust(32, self.PASS_32), self.rust(0, NORMAL), self.rust(0, self.STOP)):
            for stops in (False, True):
                with self.subTest(code=new.result.code, stops=stops):
                    error, _ = self.failures(new, stops=stops)
                    self.assertIn('止まらずに通った', error)
                    self.assertEqual('逆の形' in error, stops)
        self.assertIsNotNone(self.failures(self.rust(), second=self.rust(0, self.OLD))[0])      # 記録 R だけが通った

    def test_another_stop_is_a_failure(self):
        for name, new in (('hooks-changed', self.rust(stdout=self.STOP.replace(b'config-changed', b'hooks-changed'))),
                          ('retake-failed', self.rust(stdout=stopped('retake-failed'), stderr=RETAKE)),
                          ('GIT_SKIPPED', self.rust(stdout=self.STOP.replace(b'SKIPPED=no', b'SKIPPED=yes'))),
                          ('CHANGE の行', self.rust(stdout=self.STOP.replace(b'.gitmodules', b'x'))),
                          ('ほかの終了値', self.rust(20)), ('stderr', self.rust(stderr=b'x\n')), ('cp', self.rust(copies=1)),
                          ('差し替えの git まで進まない', self.rust(records=())), ('元のリポジトリへの git', self.rust(records=(raw(False), raw(True)))),
                          ('差し替えの前の git', dataclasses.replace(self.rust(), launches=[dict(self.wrote(), argv=[b'git', b'x'])]))):
            with self.subTest(name=name):
                self.assertIsNotNone(self.failures(new)[0])

    def test_the_work_files_have_their_own_fixed_stop(self):
        for case in C.group_special()[self.WORK:]:
            with self.subTest(case=case.label):
                error, outcome = self.failures(self.work(), case)
                self.assertIsNone(error)
                self.assertEqual((outcome.cases, outcome.reads, len(outcome.notes)), (1, 0, 2))
                self.assertIsNone(self.failures(self.work(), case, added=({'a'}, {'a'}))[0])        # 両方が同じ objects を足す
                self.assertIn('objects', self.failures(self.work(), case, added=({'a'}, set()))[0])
                self.assertIn('objects', self.failures(self.work(), case, added=(set(), {'a'}))[0])
                for code, text in ((0, self.WORK_OLD), (31, self.WORK_OLD.replace(b'normal', b'takeover')), (32, self.PASS_32), (0, NORMAL)):
                    self.assertIn('止まらずに通った', self.failures(self.work(code, text, b''), case)[0])
                self.assertIn('逆の形', self.failures(self.work(0, self.WORK_OLD, b''), case, old=self.work())[0])
                for new in (self.rust(records=(raw(True),) * 43), self.work(stderr=RETAKE), self.work(stderr=b''), self.work(20),
                            self.work(stderr=C.SPECIAL_WORK_STDERR.replace(b'sha256sum: -: Input/output error\n', b'')),
                            self.work(copies=1), self.work(records=(raw(True),) * (case.number - 1))):
                    self.assertIsNotNone(self.failures(new, case)[0])
        self.assertIsNotNone(self.failures(self.work())[0])     # 設定ファイルの件に、作業ファイルの止まり方を当てた形
        with self.assertRaises(C.Mismatch):                     # 設定ファイルの件では、Rust は objects を足せない
            C.check_surroundings(({}, set()), ({}, {'a'}), 'Rust')
        self.assertIn('objects', self.failures(self.rust(), added=({'a'}, {'a'}))[0])

    def test_only_the_observed_opener_is_hidden_and_only_in_two_cases(self):
        opened = [c for c, _ in C.full_cases() if getattr(c, 'opened', False)]
        self.assertEqual([c.label for c in opened], [f'15 回目の git(rev-parse HEAD)の途中で、まだ書いていない作業ファイルの {work} が '
                                                     '/proc/self/mem へのリンクに変わる' for work in ('context-status.z', 'context-diff.bin')])

        def masked(*targets, fd=1):
            one = read(0, launches=[dict(launch(), fds={fd: ('file', 1, 0, target)}) for target in targets],
                       records=[dict(raw(True), ppid=41)] * len(targets))
            C.mask_opened(one)
            return [x['fds'][fd][3] for x in one.launches]
        self.assertEqual(masked(b'/proc/41/mem', b'/proc/42/mem', b'/x'), [b'/proc/<pid>/mem', b'/proc/42/mem', b'/x'])
        for targets, fd in (((b'/proc/42/mem',), 1), ((b'/proc/411/mem',), 1), ((b'/proc/41/maps',), 1), ((b'/x',), 1), ((), 1),
                            ((b'/proc/41/mem',) * 2, 1), ((b'/proc/41/mem',), 2)):
            with self.subTest(targets=targets, fd=fd), self.assertRaises(C.Mismatch):
                masked(*targets, fd=fd)
        # ほかの件では伏せない: 番号が違えば、前提の外の件でも直接比べる件でも不合格
        other, new = C.group_special()[self.WORK], self.work()
        new.launches = [self.wrote(b'/proc/42/mem')]
        self.assertIn('fds', self.failures(new, other)[0])
        self.assertIsNone(self.failures(self.work(), other)[0])
        problems = []
        C.judge_pair(read(0, NORMAL, launches=[self.wrote()]), read(0, NORMAL, launches=[self.wrote(b'/proc/42/mem')]), 'compare', problems)
        self.assertTrue(problems)

    def test_the_old_result_and_the_place_are_fixed(self):
        self.assertIn('狙いと違う', self.failures(self.rust(), old=self.rust())[0])        # 差し替えが当たらない・時点がずれた
        self.assertIn('回目でない', self.failures(self.rust(), number=5)[0])

    def test_no_other_case_is_outside_the_comparison(self):
        """前提の外に置くのは 14 件だけ(設定ファイル 8・下のリポジトリの作業ファイル 6)。同じ形の違いが別の件に出たら、run_quad が不合格にする。"""
        special = [c for c, runner in C.full_cases() if runner is C.run_special or c.group == C.SPECIAL or isinstance(c, C.Special)]
        self.assertEqual([c.label for c in special], [c.label for c in C.group_special()])
        self.assertEqual([c.number for c in special], [1, 2, 3, 4] * 2 + [43, 42, 19, 19, 15, 15])
        self.assertEqual([c.retakes for c in special], [False] * 8 + [True] * 6)
        self.assertEqual({c.rust[0] for c in special if c.retakes}, {C.KILLED_CONTEXTS})
        for key in ((C.SELF_MEM[0], 'ほかの件'), C.SELF_MEM, C.SELF_PID, (C.SPECIAL, special[0].label), (C.SPECIAL, special[-1].label)):
            for old, new in ((read(0, self.OLD), self.rust()), (read(31, self.OLD_31), self.rust()), (read(0, self.WORK_OLD), self.work())):
                with self.subTest(key=key, old=old.result.code):
                    records = [C.Record(side, '/s/guard-A', '', '') for side in 'OR']
                    with mock.patch.object(C, 'read_once', side_effect=lambda _w, _o, _r, legacy, *_a, old=old, new=new, **_k: old if legacy else new), \
                            mock.patch.object(C, 'prepare', return_value=(None, records, {})), \
                            mock.patch.object(C, 'surroundings', return_value=({}, set())), mock.patch.object(C, 'restore_objects'), \
                            self.assertRaises(C.Mismatch):
                        C.run_quad(C.Case(*key, None, (None, None), subs=('compare',)), None, None, C.Outcome())


class ChildTests(unittest.TestCase):
    """群「L 起動するもの」: 子の種類と、Rust の結果の名前の両方を見ること。"""

    def run_one(self, stdout=NORMAL, code=0, bad=(), want=None):
        outcome = C.Outcome()
        case = dataclasses.replace(C.group_children()[0], **({'want': (None, want)} if want else {}))
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            (base / 'trace').write_bytes(b'')
            world = types.SimpleNamespace(cwd=base, base=base)
            with mock.patch.object(C.T, 'strace_works', return_value=True), mock.patch.object(C, 'reader_argv', return_value=[]), \
                    mock.patch.object(C, 'prepare', return_value=(world, [None, None], [])), \
                    mock.patch.object(C.shutil, 'which', return_value='/bin/true'), \
                    mock.patch.object(C.T, 'judge_children', return_value=list(bad)), \
                    mock.patch.object(C.A, 'launch', return_value=FakeResult(code, stdout, b'')):
                C.run_child(case, base, mock.MagicMock(), outcome)
        return outcome.cases, len(outcome.failures)

    def test_the_result_is_checked(self):
        self.assertEqual(self.run_one(), (1, 0))
        for change in ({'stdout': CHANGED, 'code': 31}, {'stdout': b''}, {'code': 33}, {'bad': ('cp を exec した',)},
                       {'stdout': NORMAL.replace(b'GITMETA_CHANGED=no', b'GITMETA_CHANGED=yes') + b'CHANGE=head\ta -> b\n'},
                       {'want': C.group_children()[1].want[1]}):
            with self.subTest(change=change):
                self.assertEqual(self.run_one(**change), (0, 1))

    def test_every_class_is_in_the_second_case(self):
        want = C.group_children()[1].want[1]
        changes = set(want.split('変化=[')[1].split(']')[0].split())
        self.assertEqual(changes, {*C.WORKTREE_CLASSES, *C.GITMETA_CLASSES} - {'hooks', 'config'})


class BudgetNameTests(unittest.TestCase):
    def test_the_names_of_the_chain(self):
        self.assertEqual([C.budget_name(n) for n in ('same', 'config-changed/yes', C.named(run_rc='0'), C.named(), C.failed('x'))],
                         ['same', 'config-changed/yes', 'normal', 'fallback', C.RETAKE])
        self.assertEqual(C.once_in_a_row(['a', 'b', 'b', 'a']), ['a', 'b', 'a'])

    def test_the_key_tells_the_place_of_the_failure(self):
        one = read(33, stopped('retake-failed'), RETAKE, records=[raw(False), raw(True)])
        two = read(33, stopped('retake-failed'), RETAKE, records=[raw(False), raw(True), raw(True)])
        self.assertNotEqual(C.budget_key(one, 'compare'), C.budget_key(two, 'compare'))


class EvenBaseTests(unittest.TestCase):
    def test_every_home_gives_the_same_length_and_a_long_one_is_refused(self):
        for home in ('/home/runner', '/home/' + 'x' * 74):
            made = C.even_base(Path(home) / 's3ia-check-12345678/c0001')
            self.assertEqual(len(str(made)), C.BUDGET_PATH)
        with self.assertRaises(AssertionError):
            C.even_base(Path('/' + 'x' * (C.BUDGET_PATH - 2)))


class SplitBudgetTests(unittest.TestCase):
    def test_the_ranges_cover_everything(self):
        """範囲を分けた予算の件が、1 から 1,600 万までを隙間なく見ること(端は前後の件の両方で見る)。"""
        rows = {}
        for case in C.group_budget() + C.group_retake_budget():
            self.assertTrue(set(case.chains) <= set(C.SUBS))
            if re.search(r': compare \d/4\Z', case.label):
                rows.setdefault(case.label[:-3], []).append((case.low, case.high))
        self.assertEqual(len(rows), 2)
        for label, ranges in rows.items():
            with self.subTest(label=label):
                self.assertEqual((ranges[0][0], ranges[-1][1], len(ranges)), (1, 16_000_000, 4))
                self.assertEqual([high for _, high in ranges[:-1]], [low for low, _ in ranges[1:]])


class MeasureAlignTests(unittest.TestCase):
    """旧版の道具の並びと Rust の差し込み点の対応づけ(implement_guard_measure.py の align_compare_points)。"""

    @classmethod
    def setUpClass(cls):
        cls.G = load(HERE / 'implement_guard_measure.py', 'implement_guard_measure_compare_under_test')

    TRACE = [('env', 1, '', False), ('cmp', 2, '', False), ('mkdir', 3, '', True), ('git', 4, '', True), ('env', 5, '', True),
             ('head', 6, '', True), ('tr', 6, '', True), ('sort', 7, '', True), ('rm', 8, '', True)]
    RUST = ['git:probe', 'cmp-fsmeta', 'mkdir:new', 'git:rev-parse', 'git:context-diff', 'head-tr', 'fail:sort', 'sort', 'rm-work']

    def test_the_good_lists_are_aligned(self):
        self.assertEqual(self.G.align_compare_points(self.TRACE, self.RUST), [
            None, ('cmp-fsmeta', 1), ('mkdir:new', 1), None, ('git:context-diff', 1), ('head-tr', 1), ('head-tr', 1), ('sort', 1),
            ('rm-work', 1)])

    def test_a_missing_or_extra_point_is_a_failure(self):
        for i in range(1, len(self.RUST)):
            if self.RUST[i].startswith('fail:'):
                continue
            with self.subTest(lost=self.RUST[i]), self.assertRaises(AssertionError):
                self.G.align_compare_points(self.TRACE, self.RUST[:i] + self.RUST[i + 1:])
        for i in range(2, len(self.TRACE)):
            if self.TRACE[i][0] in ('head', 'tr'):        # パイプの 2 つは 1 つの地点(並びは揺れる)
                continue
            with self.subTest(lost=self.TRACE[i]), self.assertRaises(AssertionError):
                self.G.align_compare_points(self.TRACE[:i] + self.TRACE[i + 1:], self.RUST)

    def test_the_unsafe_ends_are_found(self):
        good = {'rc': 20, 'stdout': '', 'stderr': '', 'work': 0}
        self.assertEqual(self.G.unsafe_end('compare', 'cmp-diff', good), [])
        self.assertEqual(self.G.unsafe_end('compare', 'rm-work', dict(good, stdout='RESULT=normal\n')), [])
        for point, change in (('cmp-diff', {'stdout': 'RESULT=normal\n'}), ('cmp-diff', {'rc': 0}), ('rm-work', {}),
                              ('rm-work', {'rc': 0, 'stdout': 'RESULT=normal\n'})):
            with self.subTest(point=point, change=change):
                self.assertTrue(self.G.unsafe_end('compare', point, dict(good, **change)))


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
        self.assertEqual({p.name[:-len('.patch')] for p in M.MUTATIONS.glob('r-*.patch')}, set(M.RETAKE_TARGETS))
        self.assertEqual(len(M.RETAKE_TARGETS), 16)
        for name, prefixes in M.RETAKE_TARGETS.items():
            self.assertEqual([len([g for g in groups if g.startswith(p)]) for p in prefixes], [1], name)
        self.assertEqual({p for prefixes in M.RETAKE_TARGETS.values() for p in prefixes},
                         {'L 判定', 'M ', 'N ', 'O 取り直しの失敗', 'P '})        # L〜P のどの群も、変異を 1 つ以上見張る
        self.assertEqual(M.EXPECTED, 4 + len(M.TAKE_TARGETS) + len(M.COMPARE_TARGETS) + len(M.RETAKE_TARGETS))
        self.assertEqual(len(list(M.MUTATIONS.glob('*.patch'))), M.EXPECTED)
        for name in ('c-hooks-skip', 'c-config-skip'):      # この 2 つは旧 selftest の流しでも落ちること
            self.assertTrue(M.COMPARE_TARGETS[name][1])

    def test_the_result_line_is_read(self):
        line = 'S3I-C: 群 D hooks の違い: 20 件・組 104・失敗 6 件・いちばん長い件 3.1 秒\n'
        self.assertEqual(M.compare_failures('D ', line, ''), 6)
        for text in ('', line.replace('群 D', '群 E'), line + 'strace が使えない(--require-strace)\n',
                     line + '  異常: D/x: Rustの take が失敗した(1)\n'):
            with self.subTest(text=text), self.assertRaises(AssertionError):
                M.compare_failures('D ', text, '')


    def test_only_a_wrong_read_kills_a_retake_mutation(self):
        """r- の変異: compare の読みの違いだけを数える。準備の失敗が混じれば変異の誤り。"""
        def text(*rows):
            return ''.join([f'S3I-C: 群 M 変化: 20 件・組 104・失敗 {len(rows)} 件・いちばん長い件 3.1 秒\n',
                            *(f'  異常: M 変化/x: Mismatch: {row}\n' for row in rows)])
        good = ('compare(記録 O): stdout: 旧版 a / Rust b', 'compare --run-rc 143(記録 R): 終了値: 旧版 31 / Rust 32',
                'Rustの compare(記録 O)が元のリポジトリを変えた: x')
        self.assertEqual(M.retake_failures('M ', text(*good), ''), 3)
        self.assertEqual(M.retake_failures('M ', text(), ''), 0)
        # 群を絞っても流れる reftable の件: 数えるのは狙った群だけで、行は全部の群の失敗と合うこと
        extra = '\nS3I-C: 群 E 使用先の違い(reftable): 2 件・組 12・失敗 1 件・いちばん長い件 5.1 秒\n'
        row = '  異常: E 使用先の違い(reftable)/x: Mismatch: compare(記録 O): stdout: 違う\n'
        self.assertEqual(M.retake_failures('M ', text(*good) + extra + row, ''), 3)
        with self.assertRaises(AssertionError):
            M.retake_failures('M ', text(*good) + extra, '')
        for bad in ('旧版の take と Rust の take の記録が違う(S3I-B の比較器で調べる)', 'Rustの take が失敗した(1)',
                    'config-check(記録 O): 終了値', 'compare: 旧版の結果が狙いと違う(狙い x / 今 y)', 'TimeoutExpired'):
            for rows in ((bad,), (*good, bad)):
                with self.subTest(rows=rows), self.assertRaises(AssertionError):
                    M.retake_failures('M ', text(*rows), '')
        with self.assertRaises(AssertionError):         # 失敗の数と行の数が合わない
            M.retake_failures('M ', text(good[0]).replace('失敗 1 件', '失敗 2 件'), '')

    def test_the_mutation_selftest_sends_only_compare_to_rust(self):
        """c-hooks-skip・c-config-skip の旧 selftest: compare だけを Rust へ渡し、許す一覧の外の不合格を返す。"""
        with tempfile.TemporaryDirectory() as temp:
            calls = []

            def once(case_id, _root, rust, subs=C.SUBS):
                calls.append((case_id, rust, subs if rust else None))
                return case_id, [('FAIL' if rust else 'PASS', case_id, '行')], 1 if rust else 0
            fake = types.SimpleNamespace(T=types.SimpleNamespace(FIXTURE=None), selftest_once=once, A=C.A,
                                         fixed_json=lambda _name: {'items': []})
            with mock.patch.object(M, 'load_module', return_value=fake):
                self.assertTrue(M.compare_selftest_problems(Path(temp), '/fx', Path(temp), ('D3', 'G')))
            self.assertEqual(calls, [('D3', False, None), ('G', False, None), ('D3', True, ('compare',)), ('G', True, ('compare',))])

    def test_only_a_fail_of_rust_outside_the_list_is_a_detection(self):
        """旧版流しの不合格・行の数の違い・Rust の起動 0 回・並びの違いは、検出に数えず変異の誤りにする。"""
        def row(case_id, launches, *verdicts):
            return case_id, [(v, case_id, f'行{i}') for i, v in enumerate(verdicts)], launches
        key = C.A.selftest_text_key
        old, rust = [row('D3', 0, 'PASS', 'PASS')], [row('D3', 1, 'PASS', 'FAIL')]
        self.assertEqual(M.selftest_detections(old, rust, set(), key), ['D3: 行1'])
        self.assertEqual(M.selftest_detections(old, rust, {('D3', '行1')}, key), [])
        self.assertEqual(M.selftest_detections(old, [row('D3', 1, 'PASS', 'PASS')], set(), key), [])
        for name, one, two in (('旧版流しの不合格', [row('D3', 0, 'PASS', 'FAIL')], rust), ('行の数の違い', old, [row('D3', 1, 'FAIL')]),
                               ('行が 0', [row('D3', 0)], [row('D3', 1)]), ('Rust の起動 0 回', old, [row('D3', 0, 'PASS', 'FAIL')]),
                               ('並びの違い', old, [row('G', 1, 'PASS', 'FAIL')]), ('ケースの数の違い', old, rust * 2), ('ケースが無い', [], [])):
            with self.subTest(name=name), self.assertRaises(AssertionError):
                M.selftest_detections(one, two, set(), key)


class ScriptNameTests(unittest.TestCase):
    def test_the_list_of_names_is_fixed(self):
        names = C.script_names()
        self.assertEqual(len(names), C.SCRIPT_NAMES_FIXED[0])
        with mock.patch.object(C, 'SCRIPT_NAMES_FIXED', (len(names), '0' * 64)), self.assertRaises(Exception):
            C.script_names()


class PreparationGitTests(unittest.TestCase):
    """配置と変更の git が、commit の後に手入れを起こさないこと(#600)。"""

    def test_the_layouts_and_the_changes_never_start_maintenance(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            world = C.T.new_world(base / 'change')
            for name, prepare in (('new_world', lambda: C.T.new_world(base / 'new')),
                                  ('layout_sha256', lambda: C.layout_sha256(base / 'sha256')),
                                  ('run_git', lambda: C.run_git('commit', '-q', '--allow-empty', '-m', 'x')(world))):
                with self.subTest(name=name):
                    C.support_git.assert_quiet(self, prepare)


if __name__ == '__main__':
    unittest.main()
