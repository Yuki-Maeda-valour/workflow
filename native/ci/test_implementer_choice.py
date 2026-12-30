#!/usr/bin/env python3
"""R4K の比較器(check_implementer_choice.py)の自己検査。1 つだけ違う結果を渡し、比較器がそれぞれ不合格にすることを確かめる。

    python3 -B -m unittest discover -s native/ci -p 'test_implementer_choice.py'

比較器は、始めにこの検査を流す(飛ばした件も不合格)。
"""
import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check_implementer_choice as subject  # noqa: E402
import implementer_choice_mutations as mutations  # noqa: E402

inventory = subject.inventory
STORE = subject.STORE_NAME


def call(name='git', kind='tool', argv=(b'git', b'x'), **more):
    base = {'name': name, 'kind': kind, 'argv': list(argv), 'env': {b'A': b'1'}, 'cwd': b'/w', 'data': None, 'umask': 0o22,
            'signals': ['dfl'] * 64, 'mask': [], 'fds': [[0, 0, 'null'], [1, 0, 'fifo'], [2, 0, 'null']], 'pid': 5, 'sid': 5, 'pgid': 5, 'ppid': 4}
    return {**base, **more}


def grep(kind='main', data=b'a\0', **more):
    return call('grep', kind, (b'grep', b'-Eiz', b'--', b'x'), data=data, **more)


def inner(form=b'-Eqz', kind='null', first='fifo', **more):
    more = {'sid': 4, 'pgid': 4, **more}  # 親(正規表現の子)が、新しいセッションの先頭
    return call('grep', 'inner', (b'grep', form, b'--', b'x'), fds=[[0, 0, first], [1, 0, 'fifo'], [2, 0, kind]], **more)


def child(label, legacy):
    head = ([b'/py', b'-B'] if label == 'secret-profiles.py' else [b'bash']) + [os.fsencode(subject.SCRIPTS / label)] if legacy else [label.encode()]
    return {'label': label, 'argv_hex': [item.hex() for item in head + [b'--cwd', b'r']], 'env_hex': {b'A'.hex(): b'1'.hex()}, 'new_session': True}


def status(value='ask'):
    return json.dumps({'decision': value}).encode() + b'\n'


def result(**more):
    base = dict(rc=0, stdout=status(), stderr=b'', files={'': ('dir', 0o700), STORE: ('file', 0o600, 1, b'{}')}, calls=[call()], children=[], left=0)
    return subject.Result(**{**base, **more})


CASE = inventory.Case('long-x', 'long', ['status'])
SECRET = inventory.Case('secret-x', 'secret', ['secret-set'])


class CompareTest(unittest.TestCase):
    def rows(self, new, old=None, case=CASE, argv=(b'status',), any_level=False):
        return subject.compare(case, list(argv), old or result(), new, any_level=any_level)

    def refused(self, new, word, **more):
        rows = self.rows(new, **more)
        self.assertTrue(any(word in row for row in rows), rows)

    def test_equal_results_pass(self):
        self.assertEqual(self.rows(result()), [])

    def test_one_byte_of_output(self):
        self.refused(result(stdout=status()[:-1] + b' '), '標準出力')
        self.refused(result(stderr=b'x'), '標準エラー')
        self.refused(result(rc=20), '終了値')

    def test_files(self):
        base = result().files
        self.refused(result(files={**base, '/config/more': ('file', 0o600, 1, b'')}), '残ったファイル')
        self.refused(result(files={'': base['']}), '残ったファイル')
        self.refused(result(files={**base, STORE: ('file', 0o644, 1, b'{}')}), '残ったファイル')
        self.refused(result(files={**base, STORE: ('file', 0o600, 1, b'{ }')}), '残ったファイル')
        self.refused(result(files={**base, STORE: ('link', '/x')}), '残ったファイル')

    def test_extra_and_missing_calls(self):
        self.refused(result(calls=[call(), call()]), '起動の回数')
        self.refused(result(calls=[]), '起動の回数')
        for name in sorted(subject.FORBIDDEN):
            self.refused(result(calls=[call(), call(name)]), name)

    def test_every_field_of_a_call(self):
        changes = {'argv': [b'git', b'y'], 'env': {b'A': b'2'}, 'cwd': b'/v', 'data': b'', 'umask': 0, 'signals': ['ign'] + ['dfl'] * 63,
                   'mask': [2], 'fds': [[0, 0, 'null'], [1, 0, 'fifo']], 'sid': 4, 'pgid': 4}
        for key, value in changes.items():
            with self.subTest(key):
                self.refused(result(calls=[call(**{key: value})]), '回目の起動')

    def test_mac_only_env_is_the_only_env_that_is_ignored(self):
        extra = {b'A': b'1', b'__CF_USER_TEXT_ENCODING': b'0'}
        self.assertEqual(self.rows(result(), old=result(calls=[call(env=extra)])), [])
        self.refused(result(calls=[call(env={b'A': b'1', b'SHLVL': b'1'})]), 'env')

    def test_only_the_level_of_the_inner_grep_depends_on_the_bash_version(self):
        base = {b'A': b'1', b'_': b'/g', b'SHLVL': b'0', b'PWD': b'/w', b'OLDPWD': b'/v'}
        for form in (b'-Eqz', b'-Eiqz'):
            old, new = result(calls=[inner(form, env=base)]), result(calls=[inner(form, 'fifo', env={**base, b'SHLVL': b'1'})])
            self.refused(new, 'env', old=old)                                   # 基準の版: 完全な一致
            self.assertEqual(self.rows(new, old=old, any_level=True), [])       # ほかの版: SHLVL の値だけを外す
            for any_level in (False, True):
                for key in (b'_', b'PWD', b'OLDPWD', b'A', b'MORE'):
                    self.refused(result(calls=[inner(form, 'fifo', env={**base, key: b'x'})]), 'env', old=old, any_level=any_level)
                for key in base:
                    self.refused(result(calls=[inner(form, 'fifo', env={k: v for k, v in base.items() if k != key})]), 'env', old=old, any_level=any_level)
        # 本番の grep と git には広げない。
        other = {**base, b'SHLVL': b'1'}
        self.refused(result(calls=[call(env=other)]), 'env', old=result(calls=[call(env=base)]), any_level=True)
        self.refused(result(calls=[grep('probe', env=other), grep(env=other)]), 'env', old=result(calls=[grep(env=base)]), any_level=True)

    def test_only_the_kind_of_fd_2_of_the_inner_grep_is_admitted(self):
        for form in (b'-Eqz', b'-Eiqz'):
            old, new = result(calls=[inner(form)]), result(calls=[inner(form, 'fifo')])
            self.assertEqual(self.rows(new, old=old), [])
            # 決めた種類と違えば不合格(旧版がほかの文字デバイスのときも、Rust が /dev/null のときも)。
            self.refused(new, '決めた種類', old=result(calls=[inner(form, 'chr')]))
            self.refused(new, '決めた種類', old=result(calls=[inner(form, 'fifo')]))
            self.refused(result(calls=[inner(form, 'null')]), '決めた種類', old=old)
            self.refused(result(calls=[inner(form, 'reg')]), '決めた種類', old=old)
            self.refused(result(calls=[inner(form, 'fifo', first='null')]), 'fds', old=old)
            self.refused(result(calls=[inner(form, 'fifo', cwd=b'/v')]), 'cwd', old=old)
            admitted = inventory.Case('tools-x', 'tools', [], admit={'why': 'x', 'old': {}, 'new': {'rc': 20}})
            self.refused(result(rc=20, calls=[inner(form, 'null')]), '決めた種類', old=old, case=admitted)

    def test_fd_2_of_any_other_child_still_fails(self):
        pipe = [[0, 0, 'null'], [1, 0, 'fifo'], [2, 0, 'fifo']]
        self.refused(result(calls=[call(fds=pipe)]), 'fds')
        self.refused(result(calls=[inner(kind='null', data=None, sid=1), call(fds=pipe)]), 'fds', old=result(calls=[inner(), call()]))
        for kind in ('main', 'probe'):
            calls = [grep('probe'), grep()]
            calls[kind == 'main'] = grep(kind, fds=pipe)
            self.refused(result(calls=calls), '起動の形が、本番と違う', old=result(calls=[grep()]))
        self.refused(result(calls=[grep('probe', fds=pipe), grep(fds=pipe)]), 'fds', old=result(calls=[grep()]))

    def test_broken_pipe_is_admitted_only_for_the_two_cases_in_one_shape(self):
        argv = (b'secret-set',)
        head = [call(), inner()]
        old = result(rc=20, stdout=b'', stderr=b'x', calls=head + [inner(b'-Eiqz'), inner(b'-Eiqz'), grep()])
        fell = head[:1] + [inner(kind='fifo'), inner(b'-Eiqz', 'fifo')]
        good = dict(rc=20, stdout=b'', stderr=subject.BROKEN_PIPE, calls=fell)
        self.assertEqual(sorted(inventory.MAY_BREAK), [f'part-grep-noise-unread-Eiqz-short-exit-{code}' for code in (1, 2)])
        for name in sorted(inventory.MAY_BREAK):
            case = inventory.Case(name, 'part', ['secret-set'])
            self.assertEqual(self.rows(result(**good), old=old, case=case, argv=argv), [])
            for change, word in (({'stderr': subject.BROKEN_PIPE.replace(b'-13', b'-9')}, '標準エラー'), ({'stderr': subject.BROKEN_PIPE + b'x'}, '標準エラー'),
                                 ({'stdout': b'{}'}, '標準出力'), ({'rc': 1}, '終了値'), ({'files': {}}, '残ったファイル'),
                                 ({'calls': fell[:2]}, '最後の起動'), ({'calls': [call(cwd=b'/v'), *fell[1:]]}, 'cwd')):
                with self.subTest(name=name, change=change):
                    self.refused(result(**{**good, **change}), word, old=old, case=case, argv=argv)
        for name in ('part-grep-noise-unread-Eqz-short-exit-1', 'part-grep-noise-unread-Eiqz-1-mib-exit-1', 'part-grep-noise-Eiqz-short-exit-0', 'secret-x'):
            self.refused(result(**good), '標準エラー', old=old, case=inventory.Case(name, 'part', ['secret-set']), argv=argv)

    def flaky(self, name, **change):
        """旧版も揺れる件の Rust の結果(決まった形を 1 か所だけ変える)。"""
        children = [child(label, False) for label in subject.CHILD_LABELS]
        calls = [call(), inner(kind='fifo')] + [inner(b'-Eiqz', 'fifo')] * 5
        base = dict(rc=20, stdout=b'', stderr=subject.USAGE_ERROR, calls=calls, children=children)
        case = inventory.Case(name, 'part', ['secret-set'], uses='-Eiqz')
        return case, result(**{**base, **change})

    def flaky_rows(self, name, old=None, **change):
        case, new = self.flaky(name, **change)
        both = [child(label, True) for label in subject.CHILD_LABELS]
        old = result(**{**dict(rc=20, stdout=b'', stderr=b'x', calls=[call(), inner()] + [inner(b'-Eiqz')] * 9, children=both), **(old or {})})
        return subject.check_old(case, [b'secret-set'], old, None) + subject.compare(case, [b'secret-set'], old, new, clean=result().files)

    def test_the_two_cases_where_the_legacy_side_varies(self):
        short, long = 'part-grep-noise-unread-Eiqz-short-exit-0', 'part-grep-noise-unread-Eiqz-1-mib-exit-0'
        self.assertEqual(inventory.LEGACY_FLAKY, {short: True, long: False})
        self.assertFalse(inventory.MAY_BREAK & set(inventory.LEGACY_FLAKY))
        fell = {'stderr': subject.BROKEN_PIPE, 'calls': [call(), inner(kind='fifo'), inner(b'-Eiqz', 'fifo')]}
        six = [call(), inner(kind='fifo')] + [inner(b'-Eiqz', 'fifo')] * 5
        for name in (short, long):
            self.assertEqual(self.flaky_rows(name), [])
            self.assertEqual(self.flaky_rows(name, old={'rc': 0, 'stdout': b'{}', 'stderr': b''}), [])  # 旧版だけが成功する回
            for change, word in (({'rc': 0}, '終了 20'), ({'rc': 1}, '終了 20'), ({'stdout': b'{}'}, '終了 20'), ({'stderr': b'x'}, '決まった 1 行'),
                                 ({'stderr': subject.USAGE_ERROR + b'x'}, '決まった 1 行'), ({'calls': six[:-1]}, '起動の回数'), ({'calls': six + six[-1:]}, '起動の回数'),
                                 ({'files': {}}, '残ったファイル'), ({'files': {**result().files, '/x': ('file', 0o600, 1, b'')}}, '残ったファイル'),
                                 ({'stdout': status('external')}, 'external'), ({'calls': six + [call('bash')]}, 'bash'), ({'children': []}, '2 つの子'),
                                 ({'calls': six[:-1] + [inner(b'-Eiqz', 'null')]}, '決めた種類'), ({'left': 1}, '残った道具')):
                with self.subTest(name=name, change=change):
                    rows = self.flaky_rows(name, **change)
                    self.assertTrue(any(word in row for row in rows), rows)
            for change, word in (({'rc': 1}, '0 か 20 でない'), ({'rc': -13}, '0 か 20 でない'), ({'files': {}}, '残ったファイル')):
                self.assertTrue(any(word in row for row in self.flaky_rows(name, old=change)), change)
        self.assertTrue(any('決まった 1 行' in row for row in self.flaky_rows(long, **fell)))
        def starts(count, last=b'-Eiqz'):
            return {**fell, 'calls': [call(), inner(kind='fifo')] + [inner(b'-Eiqz', 'fifo')] * (count - 2) + [inner(last, 'fifo')] * (count > 1)}
        for count in range(2, 7):
            self.assertEqual(self.flaky_rows(short, **starts(count)), [])
            self.assertTrue(any('決まった 1 行' in row for row in self.flaky_rows(long, **starts(count))))
            self.assertTrue(any('最後の起動' in row for row in self.flaky_rows(short, **starts(count, b'-Eqz'))))
        for count in (1, 7):
            self.assertTrue(any('起動の回数' in row for row in self.flaky_rows(short, **starts(count))))
        # 名前の違う件には当たらない(旧版だけが成功する回・起動の回数の違いは、不合格のまま)。
        for name in ('part-grep-noise-unread-Eiqz-short-exit-1', 'part-grep-noise-unread-Eiqz-1-mib-exit-1', 'part-grep-noise-Eiqz-short-exit-0', 'part-grep-noise-unread-Eqz-short-exit-0'):
            self.assertTrue(any('起動の回数' in row for row in self.flaky_rows(name)))
            self.assertTrue(any('終了値' in row for row in self.flaky_rows(name, old={'rc': 0})))

    def test_the_two_cases_on_mac(self):
        for name in inventory.LEGACY_FLAKY:
            for change, good in (({}, True), ({'rc': 0}, False), ({'files': {}}, False), ({'left': 1}, False), ({'children': []}, False), ({'stderr': b'x'}, False)):
                case, new = self.flaky(name, **change)
                rows = subject.compare_fixed(case, [b'secret-set'], {'legacy_flaky': True, 'left': 0}, new, result().files)
                self.assertEqual(rows == [], good, rows)

    def test_the_aimed_call_must_happen(self):
        case = inventory.Case('part-x', 'part', [], uses='-Eiqz')
        self.refused(result(), '狙った起動', case=case)

    def test_left_processes(self):
        self.refused(result(left=1), '残った道具')
        self.assertEqual(self.rows(result(), old=result(left=1)), [])

    def test_becoming_external_fails_whatever_the_case(self):
        self.refused(result(stdout=status('external')), 'external')
        admitted = inventory.Case('tools-x', 'tools', [], admit={'why': 'x', 'old': {}, 'new': {}})
        self.refused(result(stdout=status('external')), 'external', case=admitted)
        both = result(stdout=status('external'))
        self.assertEqual(self.rows(both, old=both), [])

    def test_secret_set_success_after_a_legacy_failure(self):
        old, new = result(rc=20, stdout=b''), result(stdout=b'{}')
        self.refused(new, 'secret-set が失敗', old=old, case=SECRET, argv=(b'secret-set',))
        admit = {'why': 'x', 'old': {'rc': 20}, 'new': {'rc': 0, 'stdout': b'{}'}}
        case = inventory.Case('tools-x', 'tools', [], admit=admit)
        self.refused(new, 'secret-set が失敗', old=old, case=case, argv=(b'secret-set',))
        admit['secret_ok'] = True
        self.assertEqual(self.rows(new, old=old, case=case, argv=(b'secret-set',)), [])
        self.refused(result(stdout=b'{"count": 0}'), 'stdout が期待', old=old, case=case, argv=(b'secret-set',))

    def test_admitted_difference_must_exist_and_keep_files(self):
        case = inventory.Case('tools-x', 'tools', [], admit={'why': 'x', 'old': {'rc': 0}, 'new': {'rc': 0}})
        self.refused(result(), '違いが無い', case=case)
        case.admit['new'] = {'rc': 20, 'stderr_has': 'grep'}
        self.assertEqual(self.rows(result(rc=20, stderr=b'grep'), case=case), [])
        self.refused(result(rc=20, stderr=b'other'), 'stderr_has', case=case)
        self.refused(result(rc=20, stderr=b'grep', files={}), '残ったファイル', case=case)
        self.refused(result(rc=20, stderr=b'grep', calls=[call('bash')]), 'bash', case=case)

    def test_the_sigchld_case_has_no_difference_on_a_real_mac(self):
        self.assertEqual(inventory.DARWIN_SAME, {'runtime-sigchld-git-fails'})
        case = next(case for case in inventory.all_cases() if case.name in inventory.DARWIN_SAME)
        ignored = ['dfl'] * 64
        ignored[signal.SIGCHLD - 1] = 'ign'
        line = 'ERROR [implementer-choice] git rev-parse が失敗した(終了コード 128)\n'.encode()
        new = result(rc=20, stdout=b'', stderr=line)
        same = result(rc=20, stdout=b'', stderr=line, calls=[call(signals=ignored)])
        as_zero = result(rc=20, stdout=b'', stderr=b'x', calls=[call(signals=ignored)])  # 失敗した子を 0 と読んだ形
        with mock.patch.object(subject, 'REAL_MAC', True):
            self.assertEqual(self.rows(new, old=same, case=case), [])
            self.refused(new, '標準エラー', old=as_zero, case=case)
            for change, word in (({'rc': 0}, '終了値'), ({'stdout': b'x'}, '標準出力'), ({'files': {}}, '残ったファイル'), ({'calls': [call()] * 2}, '起動の回数'),
                                 ({'calls': [call(signals=list(ignored))]}, 'SIGCHLD の欄'), ({'left': 1}, '残った道具')):
                self.refused(result(**{**dict(rc=20, stdout=b'', stderr=line), **change}), word, old=same, case=case)
            other = result(rc=20, stdout=b'', stderr=b'x')  # 両方が同じでも、Rust の決めた文でなければ不合格
            self.refused(other, 'stderr_has', old=as_zero, case=case)
            named = copy.copy(case)
            named.name = 'runtime-sigchld-other'
            self.refused(new, '違いが無い', old=same, case=named)
        with mock.patch.object(subject, 'REAL_MAC', False):
            self.refused(new, '違いが無い', old=same, case=case)
            self.assertEqual(self.rows(new, old=as_zero, case=case), [])

    def test_the_system_grep_of_mac_has_one_fixed_result(self):
        case, clean = subject.system_grep_case(), result().files
        good = dict(stdout=inventory.secret_line(inventory.DECLARED, inventory.DECLARED_GLOBS), calls=[grep('probe'), grep()],
                    children=[child(label, False) for label in subject.CHILD_LABELS])
        fixed = json.loads(subject.EXPECTATIONS.read_text())['old']['secret-declared']
        self.assertEqual((fixed['rc'], fixed['stdout'].encode(), fixed['stderr']), (0, good['stdout'], ''))  # 旧版から作った集合と同じ

        def rows(case=case, **change):
            return subject.system_grep_rows(case, [b'secret-set'], result(**{**good, **change}), clean)
        self.assertEqual(rows(), [])
        for change in ({'rc': 20, 'stdout': b''}, {'rc': 20}, {'rc': 1}, {'stdout': b''}, {'stdout': inventory.secret_line([], inventory.DECLARED_GLOBS)},
                       {'stderr': b'x'}, {'left': 1}, {'files': {}}, {'calls': [grep()]}, {'calls': [call('bash')]}):
            with self.subTest(change):
                self.assertTrue(rows(**change))
        for children in ([], good['children'][:1], good['children'][1:]):
            with self.subTest(children=children):
                self.assertTrue(any('2 つの子の起動' in row for row in rows(children=children)))
        for calls in ([], [grep('probe')], [grep('probe'), grep(), grep()]):  # 起動なし・確かめだけ・本番 2 回
            with self.subTest(calls=len(calls)):
                self.assertTrue(any('本番の起動が、ちょうど 1 回でない' in row for row in rows(calls=calls)))
        strict = copy.copy(case)
        strict.admit = {**case.admit, 'secret_ok': False}
        self.assertTrue(any('失敗したのに' in row for row in rows(strict)))

    def test_probe(self):
        old = result(calls=[grep()])
        self.assertEqual(self.rows(result(calls=[grep('probe', b'p'), grep()]), old=old), [])
        self.refused(result(calls=[grep()]), 'grep の確かめ', old=old)
        self.refused(result(calls=[grep('probe'), grep('probe'), grep()]), 'grep の確かめ', old=old)
        self.refused(result(calls=[grep(), grep('probe')]), 'grep の確かめ', old=old)
        self.refused(result(calls=[grep('probe', env={b'A': b'2'}), grep()]), '起動の形が、本番と違う', old=old)
        self.assertEqual(self.rows(result(calls=[grep('probe')]), old=old), [])  # 確かめで止まった

    def test_children(self):
        labels = subject.CHILD_LABELS
        old = result(children=[child(label, True) for label in labels])
        self.assertEqual(self.rows(result(children=[child(label, False) for label in labels]), old=old), [])
        self.refused(result(children=[child(labels[0], False)]), '2 つの子', old=old)
        for key, value in (('new_session', False), ('env_hex', {}), ('argv_hex', [b'secret-profiles.py'.hex(), b'z'.hex()])):
            changed = [{**child(labels[0], False), key: value}, child(labels[1], False)]
            self.refused(result(children=changed), '2 つの子', old=old)
        with self.assertRaises(subject.Failure):
            subject.child_view({**child(labels[0], False), 'argv_hex': [b'/bin/x'.hex()]}, False)
        with self.assertRaises(subject.Failure):
            subject.child_view(child(labels[0], False), False, hooked=True)
        direct = inventory.Case('part-x', 'part', [], direct=True)
        self.assertEqual(self.rows(result(), old=old, case=direct), [])

    def test_the_inner_grep_must_be_in_the_session_of_its_parent(self):
        for form in (b'-Eqz', b'-Eiqz'):
            old = result(calls=[inner(form)])
            self.assertEqual(self.rows(result(calls=[inner(form, 'fifo')]), old=old), [])
            self.refused(result(calls=[inner(form, 'fifo', sid=3, pgid=3)]), 'in_parent_session', old=old)

    def test_ignored_sigchld(self):
        case = inventory.Case('runtime-x', 'runtime', [], launch={'ignore': ['SIGCHLD']})
        ignored = ['dfl'] * 64
        ignored[signal.SIGCHLD - 1] = 'ign'
        old = result(calls=[call(signals=ignored)])
        self.assertEqual(self.rows(result(), old=old, case=case), [])
        self.refused(result(calls=[call(signals=list(ignored))]), 'SIGCHLD の欄', old=old, case=case)
        self.refused(result(), 'signals', old=old)

    def test_interrupt_and_thread_views(self):
        case = inventory.Case('runtime-x', 'runtime', [], signal='SIGINT')
        self.assertEqual(self.rows(result(stderr=b'a\nb\nz\n'), old=result(stderr=b'a\nc\nz\n'), case=case), [])
        self.refused(result(stderr=b'a\nb\ny\n'), '標準エラー', old=result(stderr=b'a\nb\nz\n'), case=case)
        self.refused(result(stderr=b'a\nb\nz\n'), '標準エラー', old=result(stderr=b'a\nc\nz\n'))
        line = b'Current thread 0x%s (most recent call first):'
        self.assertEqual(self.rows(result(stderr=line % (b'1' * 16)), old=result(stderr=line % (b'2' * 16))), [])
        with self.assertRaises(subject.Failure):
            self.rows(result(stderr=line % b'12'))

    def test_fixed_expectation_for_mac(self):
        fixed = {'rc': 0, 'left': 0, 'stdout': '{}', 'stderr': '', 'children': list(subject.CHILD_LABELS)}
        good = result(stdout=b'{}', calls=[grep('probe'), grep()], children=[child(label, False) for label in subject.CHILD_LABELS])

        def rows(new, expected=fixed):
            return subject.compare_fixed(SECRET, [b'secret-set'], expected, new, result().files)
        self.assertEqual(rows(good), [])
        for change in ({'rc': 20}, {'stdout': b'{ }'}, {'stderr': b'x'}, {'children': []}, {'calls': [grep()]}, {'calls': [call('bash')]}):
            changed = copy.copy(good)
            for key, value in change.items():
                setattr(changed, key, value)
            self.assertTrue(rows(changed), change)
        self.assertTrue(any('失敗したのに' in row for row in rows(good, {**fixed, 'rc': 20})))
        fell = result(rc=20, stdout=b'', stderr=subject.BROKEN_PIPE, calls=[inner(b'-Eiqz', 'fifo')])
        self.assertTrue(rows(fell))
        case = inventory.Case(sorted(inventory.MAY_BREAK)[0], 'part', ['secret-set'])
        self.assertEqual(subject.compare_fixed(case, [b'secret-set'], fixed, fell, fell.files), [])
        self.assertTrue(subject.compare_fixed(case, [b'secret-set'], fixed, fell, {}))

    def test_every_path_on_mac_sees_files_and_left_processes(self):
        labels = subject.CHILD_LABELS
        good = result(stdout=b'{}', calls=[grep('probe'), grep()], children=[child(label, False) for label in labels])
        fell = result(rc=20, stdout=b'', stderr=subject.BROKEN_PIPE, calls=[inner(b'-Eiqz', 'fifo')])
        admitted = inventory.Case('tools-x', 'tools', ['secret-set'], admit={'why': 'x', 'old': {}, 'new': {'rc': 0}})
        broken = inventory.Case(sorted(inventory.MAY_BREAK)[0], 'part', ['secret-set'])
        fixed = {'rc': 0, 'left': 0, 'stdout': '{}', 'stderr': '', 'children': list(labels)}
        shapes = [(SECRET, fixed, good), (admitted, fixed, good), (broken, fixed, fell)]
        for name in inventory.LEGACY_FLAKY:
            case, new = self.flaky(name)
            shapes.append((case, {'legacy_flaky': True, 'left': 0}, new))
        clean = result().files
        for case, expected, new in shapes:
            def rows(**change):
                changed = copy.copy(new)
                for key, value in change.items():
                    setattr(changed, key, value)
                return subject.compare_fixed(case, [b'secret-set'], expected, changed, clean)
            with self.subTest(case.name):
                self.assertEqual(rows(), [])
                self.assertTrue(any('残ったファイル /x' in row for row in rows(files={**clean, '/x': ('file', 0o600, 1, b'')})))
                self.assertTrue(any('残った道具' in row for row in rows(left=1)))
                expected['left'] = 1  # 旧版と同じ数・少ない数なら通る
                self.assertEqual((rows(left=1), rows()), ([], []))
                expected['left'] = 0
                outside = [{**item, 'sid': 3} if subject.inner_grep(item) else item for item in new.calls]
                if outside != new.calls:
                    self.assertTrue(any('新しいセッションの中にいない' in row for row in rows(calls=outside)))
                if new.children:
                    self.assertTrue(any('起動の指定' in row for row in rows(children=[{**item, 'new_session': False} for item in new.children])))


class MaskTest(unittest.TestCase):
    def saved(self, when=100, sha=None, rc=0):
        raw = json.dumps({'approved_at': inventory.stamp(when)}).encode()
        out = json.dumps({'store_sha256': sha or subject.digest(raw)}).encode()
        return result(rc=rc, stdout=out, files={STORE: ('file', 0o600, 1, raw)})

    def test_only_the_time_and_its_hash_are_masked(self):
        left, right = self.saved(100), self.saved(101)
        for item in (left, right):
            subject.mask_time(item, 99, 102)
        self.assertEqual(left, right)
        self.assertIn(b'@NOW@', left.files[STORE][3])

    def test_a_wrong_hash_or_time_fails(self):
        for item in (self.saved(sha='0' * 64), self.saved(when=90), self.saved(when=110), self.saved(rc=20)):
            with self.assertRaises(subject.Failure):
                subject.mask_time(item, 99, 102)


class OldExpectationTest(unittest.TestCase):
    def test_old_result_must_match_both_expectations(self):
        case = inventory.Case('long-x', 'long', [], rc=0, has='ask')
        fixed = {'rc': 0, 'reason': None}
        self.assertEqual(subject.check_old(case, [b'status'], result(), fixed), [])
        self.assertTrue(subject.check_old(case, [b'status'], result(rc=20), fixed))
        self.assertTrue(subject.check_old(case, [b'status'], result(stdout=b'{}'), fixed))
        self.assertTrue(subject.check_old(case, [b'status'], result(), {'rc': 0, 'reason': 'x'}))


class InventoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = inventory.all_cases()
        subject.note_secret(cls.cases)
        cls.expected = json.loads(subject.EXPECTATIONS.read_text())

    def refused(self, cases, expected=None):
        with self.assertRaises(subject.Failure) as caught:
            subject.check_inventory(cases, expected or self.expected)
        return str(caught.exception)

    def test_current_list_is_the_fixed_list(self):
        subject.check_inventory(self.cases, self.expected)

    def test_an_empty_group(self):
        for group in inventory.GROUPS:
            with self.subTest(group):
                self.assertIn('0 件の群', self.refused([case for case in self.cases if case.group != group]))

    def test_dropped_renamed_or_repeated_case(self):
        self.refused(self.cases[1:])
        self.refused(self.cases + self.cases[:1])
        renamed = [copy.copy(case) for case in self.cases]
        renamed[0].name = 'args-other'
        self.refused(renamed)

    def test_new_admission_or_direct_case(self):
        changed = [copy.copy(case) for case in self.cases]
        changed[0].admit = {'why': 'x', 'old': {}, 'new': {}}
        self.assertIn('admitted', self.refused(changed))
        changed = [copy.copy(case) for case in self.cases]
        next(case for case in changed if case.group == 'secret').direct = True
        self.assertIn('direct_secret_set', self.refused(changed))

    def test_linux_runs_everything(self):
        with mock.patch.object(subject, 'MAC', False), mock.patch.object(subject.os.path, 'exists', return_value=True):
            self.assertEqual(subject.runnable(self.cases), (self.cases, []))
        with mock.patch.object(subject, 'MAC', False), mock.patch.object(subject.os.path, 'exists', return_value=False):
            with self.assertRaises(subject.Failure):
                subject.runnable(self.cases)


class GuardTest(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix='r4k-self-'))
        self.addCleanup(shutil.rmtree, self.temp)

    def test_legacy_hash(self):
        for name in subject.LEGACY_SHA256:
            shutil.copy(subject.SCRIPTS / name, self.temp / name)
        subject.check_legacy(self.temp)
        for name in subject.LEGACY_SHA256:
            raw = (self.temp / name).read_bytes()
            (self.temp / name).write_bytes(raw + b'\n')
            with self.assertRaises(subject.Failure):
                subject.check_legacy(self.temp)
            (self.temp / name).write_bytes(raw)

    def test_python(self):
        with mock.patch.object(subject.os, 'geteuid', return_value=0), self.assertRaises(subject.Failure):
            subject.check_python()
        with mock.patch.object(subject.platform, 'python_version', return_value='3.10.12'), self.assertRaises(subject.Failure):
            subject.check_python()

    def test_bash_version(self):
        self.assertRegex(subject.bash_version(shutil.which('bash')), r'^[0-9]+\.[0-9]+\.[0-9]+$')
        for name, body in (('fails', 'exit 1'), ('empty', 'exit 0'), ('word', 'printf x.y.z'), ('fails-late', 'printf 5.2.21; exit 1'), ('more', 'printf 5.2.21x')):
            path = self.temp / name
            path.write_text('#!/bin/sh\n' + body + '\n')
            path.chmod(0o755)
            with self.subTest(name), self.assertRaises(subject.Failure):
                subject.bash_version(str(path))
        with self.assertRaises(subject.Failure):
            subject.bash_version(str(self.temp / 'absent'))

    def sources(self, hooks=(), table='pub const RUNNER_CONFIG_DIRS: &[(&str, &[&str])] = &[("codex", &[".codex"])];'):
        crates = Path(tempfile.mkdtemp(dir=self.temp))
        for name in ('cli/examples/implementer_choice_contract.rs', *hooks):
            path = crates / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('"DEV_WORKFLOW_R4K_TEST_HOOKS"')
        path = crates / 'cli/src/commands/implementer_choice/repo.rs'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(table + (path.read_text() if path.exists() else ''))
        return crates

    def test_hook_name_and_runner_table(self):
        subject.check_sources(self.sources())
        with self.assertRaises(subject.Failure):
            subject.check_sources(self.sources(hooks=('cli/src/commands/implementer_choice/repo.rs',)))
        for table in ('', '= &[("codex", &[])];', '= &[("codex", &[".codex", ".x"])];', '= &[("codex", &[".codex"]), ("claude", &[])];'):
            with self.subTest(table), self.assertRaises(subject.Failure):
                subject.check_sources(self.sources(table='RUNNER_CONFIG_DIRS: X ' + table))

    def test_changed_real_store_fails(self):
        home = {'HOME': str(self.temp)}
        folder, store = subject.real_store_places(home)
        self.assertEqual(store, self.temp / '.config/dev-workflow/implementer-choice.json')
        before = subject.look((folder, store))
        self.assertEqual(before, subject.look((folder, store)))
        folder.mkdir(parents=True)
        self.assertNotEqual(before, subject.look((folder, store)))
        store.write_text('{}')
        before = subject.look((folder, store))
        os.utime(store, (1, 1))
        self.assertNotEqual(before, subject.look((folder, store)))

        def touch(options):
            store.write_text('{ }')
            return 0, '合格: 1 件(未実施 0 件)'
        out = io.StringIO()
        with mock.patch.object(subject, 'real_store_places', return_value=(folder, store)), mock.patch.object(subject, 'check', touch), \
                mock.patch.object(subject.signal, 'signal'), redirect_stdout(out), mock.patch.object(sys, 'stderr', io.StringIO()):
            self.assertEqual(subject.main([]), 1)
        self.assertEqual(out.getvalue().splitlines()[-1], '不合格: 利用者の本物の保存ファイルの場所が変わった')

    def test_snapshot_sees_kinds_modes_and_hides_only_the_pid(self):
        (self.temp / '.implementer-choice.json.123.tmp').write_text('x')
        (self.temp / 'shut').mkdir(mode=0)
        (self.temp / 'link').symlink_to('shut')
        os.mkfifo(self.temp / 'pipe')
        seen = subject.snapshot(self.temp)
        self.assertEqual({name for name in seen}, {'', '/.implementer-choice.json.@PID@.tmp', '/shut', '/link', '/pipe'})
        self.assertEqual(seen['/shut'], ('dir', 0))
        self.assertEqual(seen['/link'][0], 'link')

    def test_workplace_is_outside_tmp(self):
        with self.assertRaises(subject.Failure):
            subject.workplace({'GITHUB_ACTIONS': 'true', 'RUNNER_TEMP': '/tmp/x'})


class FinishTest(unittest.TestCase):
    """基準の版と違う bash の機械で、全件の比較を合格にしないこと(2026-11-12 00:35 の決定)。"""

    def run_main(self, bash, failures=None, partial=False):
        bench = types.SimpleNamespace(bash=bash, any_level=bash is not None and bash != subject.BASE_BASH)
        options = types.SimpleNamespace(write_expectations=False, only=['long'] if partial else None)
        expected, times = {'total': 1, 'mac_not_run': {}}, subject.Counter()
        def check(_):
            return subject.finish(options, bench, [CASE], [CASE], [], expected, failures or {}, times, None, 0, partial)
        kept = signal.getsignal(signal.SIGTERM)
        self.addCleanup(signal.signal, signal.SIGTERM, kept)
        out = io.StringIO()
        with mock.patch.object(subject, 'check', check), mock.patch.object(subject, 'real_store_places', lambda: []), \
                mock.patch.object(subject, 'MAC', False), mock.patch.object(subject, 'SIMULATED', False), mock.patch.object(subject, 'REAL_MAC', False), \
                redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = subject.main([])
        return code, out.getvalue()

    def last(self, text):
        return text.splitlines()[-1]

    def test_the_base_version_passes(self):
        code, text = self.run_main('5.2.21')
        self.assertEqual((code, self.last(text)), (0, '合格: 1 件(未実施 0 件)'))
        self.assertNotIn('SHLVL', text)

    def test_any_other_version_never_passes(self):
        for bash in ('5.1.16', '5.2.15', '5.3.0'):
            code, text = self.run_main(bash)
            self.assertEqual((code, self.last(text)),
                             (1, f'不合格: bash {bash} では中の grep の SHLVL を比べられない(基準は 5.2.21。ほかの違いは無い: 1 件)'))
            self.assertNotIn('\n合格', '\n' + text)
            code, text = self.run_main(bash, partial=True)
            self.assertEqual((code, self.last(text)), (3, '一部だけの確かめ: 1 件に違いは無い(合格ではない)'))

    def test_the_counts_on_a_real_and_a_simulated_mac(self):
        needs = inventory.Case('runtime-x', 'runtime', [], needs=('devfull',))
        expected = {'total': 2, 'mac_not_run': {'runtime-x': ['devfull']}, 'simulated_not_run': {subject.SYSTEM_GREP_CASE: ['system-grep']}}
        bench, options = types.SimpleNamespace(bash=None, any_level=False), types.SimpleNamespace(write_expectations=False, only=None)

        def finish(real, extra=1, failures=None, not_run=(needs,)):
            out = io.StringIO()
            with mock.patch.object(subject, 'MAC', True), mock.patch.object(subject, 'REAL_MAC', real), mock.patch.object(subject, 'SIMULATED', not real), redirect_stdout(out):
                done = subject.finish(options, bench, [CASE, needs], [CASE], list(not_run), expected, failures or {}, subject.Counter(), None, extra, False)
            return done, out.getvalue()
        done, text = finish(True)
        self.assertEqual(done, (0, '合格: 2 件(未実施 1 件)'))
        self.assertIn('tools 1 件', text)
        self.assertNotIn(f'未実施: {subject.SYSTEM_GREP_CASE}', text)
        done, text = finish(False)
        self.assertEqual(done, (3, '模擬の合格: 1 件(未実施 2 件)'))
        self.assertIn(f'未実施: {subject.SYSTEM_GREP_CASE}(system-grep)', text)
        for real in (True, False):
            for change in ({'extra': 0}, {'failures': {subject.SYSTEM_GREP_CASE: ['x']}}, {'not_run': ()}):
                with self.subTest(real=real, change=change), self.assertRaises(subject.Failure):
                    finish(real, **change)

    def test_a_real_difference_is_shown_as_before(self):
        for bash in ('5.2.21', '5.1.16'):
            code, text = self.run_main(bash, {CASE.name: ['終了値が違う']})
            self.assertEqual((code, self.last(text)), (1, f'不合格: 1 件が違う(流した件 1): {CASE.name}'))
            self.assertIn(f'違い: {CASE.name}: 終了値が違う', text)

    def test_the_version_failure_is_not_a_found_mutation(self):
        self.assertEqual(mutations.differences(*self.run_main('5.1.16')), [])
        self.assertEqual(mutations.differences(*self.run_main('5.1.16', partial=True)), [])
        self.assertEqual(mutations.differences(*self.run_main('5.1.16', {CASE.name: ['比較器の中の誤り: x']})), [])
        for bash in ('5.2.21', '5.1.16'):
            self.assertEqual(mutations.differences(*self.run_main(bash, {CASE.name: ['終了値が違う']}, partial=True)), [f'違い: {CASE.name}: 終了値が違う'])


class FakeGrepTest(unittest.TestCase):
    def test_answers(self):
        data = b'.env\0a/.ENV\0.envx\0keys/a/b\0a\nb/.env\0'
        ere = b'(^|/)\\.env$|(^|/)keys/.*$'
        spec = importlib.util.spec_from_file_location('r4k_fake_grep', subject.FIXTURES / 'fake_grep.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.matches(ere, data, True), [b'.env', b'a/.ENV', b'keys/a/b', b'a\nb/.env'])
        self.assertEqual(module.matches(ere, data, False), [b'.env', b'keys/a/b', b'a\nb/.env'])


class HooksTest(unittest.TestCase):
    def test_unknown_hook_is_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            for spec in ({'more': 1}, {'stop': {'at': 'x', 'ready': 'r', 'go': 'g'}}, {'fail': {'at': 'store-read', 'errno': 5}}, []):
                path = Path(temp) / 'hooks.json'
                path.write_text(json.dumps(spec))
                done = subprocess.run([sys.executable, '-B', str(subject.FIXTURES / 'legacy_hooks.py'), str(subject.LEGACY), str(path), 'status'],
                                      env={'HOME': temp, 'XDG_CONFIG_HOME': temp}, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                self.assertEqual((done.returncode, done.stdout), (97, b''), spec)


if __name__ == '__main__':
    unittest.main()
