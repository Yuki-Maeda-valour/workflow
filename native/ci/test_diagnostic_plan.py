"""R4D-4(#486)の比較器 check_diagnostic_plan.py の自己検査。違う結果・足りない件数・欠けた前提を合格にしない。

比較器が、比較の始めに `python3 -B test_diagnostic_plan.py` で流す。旧版も Rust も起動しない。
元の物の検査・環境の比べ方・道具の前提は、同じ関数を使う R4D-3b の自己検査(test_diagnostic_private.py)が確かめる。
"""
import base64
import contextlib
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
import check_diagnostic_plan as checker  # noqa: E402

FILE, MADE = '/s/profile.yml', '/s/next.json'
LATE = {'failure': ['time-limit', 20]}
RECORD = {'absent': False, 'sha256': 'x', 'metadata': {'ino': 1, 'mtime_ns': 2, 'ctime_ns': 3}}


def hexed(text): return text.encode('latin-1').hex()


def child(name, env):
    """偽の道具が書く 1 行。"""
    return checker.base.git_line(json.dumps({
        'argv': [hexed('/bin/' + name), hexed('-z')], 'env': [hexed(item) for item in env], 'cwd': hexed('/'), 'fds': [0, 1, 2],
        'stdin': hexed('a\n')}))


def raw():
    """駆動役が書く結果。"""
    return {
        'ops': [
            {'ok': {'len': 3, 'sha': 'x', 'text': '{}'}}, {'ok': {'sha': 'x', 'record': json.dumps(RECORD)}},
            {'rows': [{'ok': 'a'}, {'failure': ['schema', 2]}]}, {'failure': ['plan-binding', 22]}, {'internal': True},
            {'skipped': True}, {'os': 2}, {'ok': ['p', 'q']}, None,
            [{'n': 1, 'result': LATE, 'used': {}, 'clocks': 1, 'reader': 'r', 'tree': 't'},
             {'n': 2, 'result': {'ok': 'x'}, 'used': {'body': 1}, 'clocks': 1, 'reader': 'r', 'tree': 't'}]],
        'used': {'body': 5}, 'clocks': 7, 'children': [0, 1], 'pids': [12], 'debug': ['Internal'],
        'reader': {'files': ['%s 1 2 33188 5 100 200 aa' % hexed(FILE), '%s 1 2 33188 5 100 200 aa' % hexed(MADE)],
                   'dirs': [hexed('/s') + ' 1 2 16384'], 'missing': [hexed('/s/none')], 'sets': [hexed('/s') + ' 61,62'],
                   'owners': [hexed('/s') + ' 1000 22']}}


OUTCOMES = ['ok', 'ok', 'rows', 'plan-binding', 'internal', 'skipped', 'os:ENOENT', 'ok', None, 'sweep']
RULE = {'expect': OUTCOMES, 'rows': ['ok', 'schema'], 'sweeps': [2]}


def result(source=None, touched=(), produced=()):
    value = checker.normalize(copy.deepcopy(source or raw()), touched, produced)
    value.update(exit=0, output='', leftover=[], source=[], git=[child('git', [name + '=1' for name in checker.base.GIT_ENVIRONMENT])],
                 grep=[child('grep', checker.GREP_ENVIRONMENT)], tree={'temp': {'kind': 'directory', 'mode': 0o700, 'body': None}},
                 out={'./next.json': {'kind': 'file', 'mode': 0o600, 'body': 'x'}})
    return value


# 結果の欄ごとの、1 か所だけの違い。
CHANGES = {
    'ops': [None], 'used': {'body': 6}, 'clocks': 8, 'children': [0, -9], 'reader': {}, 'exit': 1, 'output': 'x', 'git': [], 'grep': [],
    'tree': {'temp': {'kind': 'directory', 'mode': 0o755, 'body': None}}, 'source': ['x'], 'leftover': ['子 1'],
    'out': {'./next.json': {'kind': 'file', 'mode': 0o644, 'body': 'x'}},
}
INNER = (({'len': 4, 'sha': 'y', 'text': '[]'}, checker.PLAN_FIELDS, lambda v: v['ops'][0]['ok']),
         ({'sha': 'y', 'record': '{}'}, checker.CURRENT_FIELDS, lambda v: v['ops'][1]['ok']),
         (dict.fromkeys(('files', 'dirs', 'missing', 'sets', 'owners'), []), checker.base.READER_FIELDS, lambda v: v['reader']),
         ({'argv': ['/x'], 'env': [], 'cwd': '/y', 'fds': [0], 'stdin': ''}, checker.base.GIT_FIELDS, lambda v: v['git'][0]),
         ({'argv': ['/x'], 'env': [], 'cwd': '/y', 'fds': [0], 'stdin': ''}, checker.base.GIT_FIELDS, lambda v: v['grep'][0]),
         ({'n': 3, 'result': {'ok': 'y'}, 'used': {}, 'clocks': 2, 'reader': 's', 'tree': 'u'}, checker.base.SWEEP_FIELDS,
          lambda v: v['ops'][9][1]))


class CompareTests(unittest.TestCase):
    def assert_differs(self, old, new, rule=RULE): self.assertTrue(checker.compare(rule, old, new))

    def test_equal_results_match(self): self.assertEqual(checker.compare(RULE, result(), result()), [])

    def test_every_field_difference_is_a_mismatch(self):
        self.assertEqual(set(CHANGES), set(checker.FIELDS))
        for name, value in CHANGES.items():
            for side in (0, 1):
                pair = [result(), result()]
                self.assertNotEqual(pair[side][name], value, name)
                pair[side][name] = value
                with self.subTest(name=name, side=side):
                    self.assertTrue(checker.base.differences('x', *pair))
                    self.assert_differs(*pair)

    def test_every_inner_field_difference_is_a_mismatch(self):
        for changes, fields, place in INNER:
            self.assertEqual(set(changes), set(fields))
            for name, value in changes.items():
                other = result()
                self.assertNotEqual(place(other)[name], value, name)
                place(other)[name] = value
                with self.subTest(name=name):
                    self.assertTrue(checker.base.differences('x', result(), other))
                    self.assert_differs(result(), other)
                    self.assert_differs(other, result())
                # 両版で同じ欄が欠けても、合格にしない。
                old, new = result(), result()
                del place(old)[name], place(new)[name]
                with self.subTest(missing=name): self.assert_differs(old, new)

    def test_every_operation_result_difference_is_a_mismatch(self):
        for index, value in ((2, {'rows': [{'ok': 'b'}, {'failure': ['schema', 2]}]}), (2, {'rows': [{'ok': 'a'}]}),
                             (2, {'rows': [{'ok': 'a'}, {'failure': ['schema', 22]}]}), (3, {'failure': ['plan-binding', 23]}),
                             (3, {'failure': ['schema', 22]}), (4, {'skipped': True}), (5, {'internal': True}), (6, {'os': 13}),
                             (7, {'ok': ['p', 'r']}), (8, {'ok': None})):
            other = result()
            other['ops'][index] = value
            with self.subTest(index=index, value=value): self.assertTrue(checker.base.differences('x', result(), other))

    def test_missing_and_extra_fields_are_mismatches_even_on_both_sides(self):
        for name in checker.FIELDS:
            old, new = result(), result()
            del old[name], new[name]
            with self.subTest(name=name): self.assert_differs(old, new)
        old, new = result(), result()
        old['more'] = new['more'] = 1
        self.assert_differs(old, new)

    def test_bad_ends_fail_even_on_both_sides(self):
        for name in ('exit', 'output', 'source', 'leftover'):
            old, new = result(), result()
            old[name], new[name] = copy.deepcopy(CHANGES[name]), copy.deepcopy(CHANGES[name])
            with self.subTest(name=name): self.assert_differs(old, new)

    def test_same_wrong_results_fail_the_fixed_expectations(self):
        for change in ({'expect': 'ok'}, {'expect': 'schema'}, {'expect': OUTCOMES[:-1]}, {'expect': ['ok'] * 10}, {'sweeps': []},
                       {'sweeps': [3]}, {'sweeps': [2, 2]}, {'rows': ['ok']}, {'rows': ['ok', 'ok']}, {'rows': ['ok', 'schema', None]},
                       {'rows': ['x|y', 'schema']}):
            with self.subTest(change=change): self.assert_differs(result(), result(), dict(RULE, **change))
        for change in ({'expect': 'plan-binding'}, {'expect': 'x|plan-binding'}, {'expect': None}, {'rows': [None, 'x|schema']}):
            self.assertEqual(checker.compare(dict(RULE, **change), result(), result()), [])

    def test_a_repeated_run_that_never_expires_again_fails_even_on_both_sides(self):
        for results, good in (([LATE, LATE, {'os': 2}], True), ([LATE, {'os': 2}, {'os': 2}], False), ([LATE, LATE, LATE], False),
                              ([{'os': 2}, LATE, {'os': 2}], False)):
            old, new = result(), result()
            for value in (old, new): value['ops'][9] = [dict(value['ops'][9][0], n=n, result=one) for n, one in enumerate(results)]
            with self.subTest(results=results): self.assertEqual(checker.compare(RULE, old, new) == [], good)

    def test_the_environment_of_the_tools_is_fixed_even_on_both_sides(self):
        for name, env in (('git', ['PATH=1']), ('grep', []), ('grep', [*checker.GREP_ENVIRONMENT, 'LANG=C']),
                          ('grep', ['LC_ALL=C', 'PATH=/usr/bin'])):
            old, new = result(), result()
            old[name] = new[name] = [child(name, env)]
            with self.subTest(name=name, env=env): self.assert_differs(old, new)

    def test_only_the_written_columns_of_touched_and_produced_files_are_left_out(self):
        for option, index, path, loose in (('touched', 0, FILE, {6}), ('produced', 1, MADE, {2, 5, 6})):
            for column in range(1, 8):
                source = raw()
                cells = source['reader']['files'][index].split(' ')
                cells[column] = '999'
                source['reader']['files'][index] = ' '.join(cells)
                with self.subTest(option=option, column=column):
                    pair = [result(**{option: [path]}), result(source, **{option: [path]})]
                    self.assertEqual(checker.compare(RULE, *pair) == [], column in loose)
                    self.assert_differs(result(**{option: ['/s']}), result(source, **{option: ['/s']}))

    def test_only_the_ctime_of_the_current_profile_is_left_out(self):
        for name, same in (('ctime_ns', True), ('mtime_ns', False), ('ino', False)):
            source = raw()
            record = copy.deepcopy(RECORD)
            record['metadata'][name] = 9
            source['ops'][1]['ok']['record'] = json.dumps(record)
            with self.subTest(name=name):
                self.assertEqual(checker.compare(RULE, result(touched=[FILE]), result(source, [FILE])) == [], same)
                self.assert_differs(result(), result(source))

    def test_missing_and_mixed_globs_of_a_policy_fail_even_on_both_sides(self):
        want = {'worktree': ['r'], 'management': ['m']}

        def made(*policies):
            text = json.dumps({'policies': [{'root_kind': kind, 'globs': globs} for kind, globs in policies]})
            source = raw()
            source['ops'][0]['ok']['text'] = text
            return result(source)
        root, inner = ('worktree', checker.DEFAULTS + ['r']), ('management', checker.DEFAULTS + ['m'])
        rule = dict(RULE, globs=want)
        self.assertEqual(checker.compare(rule, made(root, inner), made(root, inner)), [])
        for name, policies in (('足りない', (root, ('management', checker.DEFAULTS))), ('方針が無い', (root,)),
                               ('根の指定が混ざる', (root, ('management', checker.DEFAULTS + ['r', 'm']))),
                               ('根へ混ざる', (('worktree', checker.DEFAULTS + ['r', 'm']), inner)),
                               ('既定が無い', (root, ('management', ['m'])))):
            with self.subTest(name=name): self.assert_differs(made(*policies), made(*policies), rule)
        # 計画が 1 つも無い結果も、合格にしない。
        self.assert_differs(result(), result(), rule)

    def test_the_entry_results_are_fixed(self):
        def entry(code, out, err): return {'exit': code, 'stdout': out.encode().hex(), 'stderr': err.encode().hex()}
        good, bad = json.dumps({'status': 'plan-created'}), 'ERROR [diagnostic:schema] x\n'
        for want, value, same in (((0, 'plan-created'), entry(0, good, ''), True), ((0, 'plan-extended'), entry(0, good, ''), False),
                                  ((0, 'plan-created'), entry(0, good, 'x'), False), ((2, 'schema'), entry(2, '', bad), True),
                                  ((2, 'schema'), entry(20, '', bad), False), ((2, 'hash'), entry(2, '', bad), False),
                                  ((2, 'schema'), entry(2, 'x', bad), False), ((2, 'schema'), entry(2, '', bad * 2), False)):
            with self.subTest(want=want, value=value): self.assertEqual(checker.cli_problems(want, value) == [], same)


def plan(*policies): return {'policies': [dict({'context_id': 0, 'sources': [1], 'globs': ['.env'], 'eres': ['e']}, **one) for one in policies]}


class SafetyTests(unittest.TestCase):
    """安全の性質を 1 つずつ破った結果で落ちるか。"""

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='r4d4-self-')
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.case = checker.PlanCase(mock.Mock(), 'publish', 'x', None)
        for name in ('temp', 'out', 'plans'):
            (self.root / name).mkdir(mode=0o700)
            setattr(self.case, name, self.root / name)
        self.file = self.case.out / 'next.json'
        self.file.write_bytes(b'{}')
        self.file.chmod(0o600)
        self.given = self.case.plans / 'plan.json'
        self.given.write_text(json.dumps(plan({}, {'context_id': 1})))
        self.case.ops = [{'op': 'extend', 'given': str(self.given), 'globs': [], 'eres': []}, {'op': 'publish'}]

    def value(self, made=None, published=None):
        text = json.dumps(made or plan({'globs': ['.env', 'b']}, {'context_id': 1, 'sources': [1, 2]}))
        ops = [{'ok': {'len': len(text), 'sha': 'x', 'text': text}},
               published or {'ok': [os.fsencode(self.file).hex(), hashlib.sha256(b'{}').hexdigest()]}]
        return {'ops': ops, 'output': '', 'git': [], 'grep': []}, {'ops': ops, 'debug': []}

    def problems(self, value=None, raw=None, created=('./next.json',)):
        whole = self.value()
        return checker.safety_problems(self.case, value or whole[0], raw or whole[1], list(created))

    def test_a_safe_result_passes(self): self.assertEqual(self.problems(), [])

    def test_lost_and_reordered_exclusions_fail(self):
        second = {'context_id': 1}
        for name, made in (('方針', plan({})), ('方針の番号', plan({}, {})), ('glob', plan({'globs': []}, second)),
                           ('glob の置き換え', plan({'globs': ['b', '.env']}, second)), ('ERE', plan({'eres': ['f']}, second)),
                           ('出典', plan({}, dict(second, sources=[2, 1])))):
            with self.subTest(name=name): self.assertTrue(self.problems(*self.value(made)))
        whole = self.value()
        whole[0]['ops'][0]['ok']['text'] = None
        self.assertTrue(self.problems(*whole))

    def test_dropped_arguments_fail(self):
        for globs, eres, good in ((['a'], ['b'], True), (['a', 'x'], [], False), ([], ['x'], False)):
            self.case.ops[0] = {'op': 'prepare', 'given': None, 'globs': globs, 'eres': eres}
            with self.subTest(globs=globs, eres=eres):
                self.assertEqual(self.problems(*self.value(plan({'globs': ['.env', 'a'], 'eres': ['b']}))) == [], good)
        # 引き継いだ方針に在るだけでは、足したことにならない。
        self.case.ops[0] = {'op': 'prepare', 'given': str(self.given), 'globs': [], 'eres': ['e']}
        self.assertTrue(self.problems(*self.value(plan({}, {'context_id': 1}, {'eres': []}))))

    def test_wrong_published_files_fail(self):
        for name, change in (('権限', lambda: self.file.chmod(0o644)), ('親の権限', lambda: self.case.out.chmod(0o755)),
                             ('中身', lambda: self.file.write_bytes(b'[]')),
                             ('リンク', lambda: (self.file.rename(self.case.out / 'x'), self.file.symlink_to('x')))):
            self.setUp()
            change()
            with self.subTest(name=name): self.assertTrue(self.problems())

    def test_files_left_after_a_failure_fail(self):
        failed = self.value(published={'failure': ['out-exists', 2]})
        self.assertTrue(self.problems(*failed))
        self.assertEqual(self.problems(*failed, created=()), [])
        self.assertTrue(self.problems(created=()))
        # 作った後の失敗を調べる条件だけが、残った物を許す。
        self.case.partial = True
        self.assertEqual(self.problems(*failed), [])

    def test_entry_results_are_checked_too(self):
        answer = {'status': 'plan-created', 'plan_path_b64': base64.b64encode(os.fsencode(self.file)).decode(),
                  'plan_sha256': hashlib.sha256(b'{}').hexdigest()}
        self.case.ops = [{'op': 'command'}]
        ops = [{'ok': {'exit': 0, 'stdout': json.dumps(answer).encode().hex(), 'stderr': ''}}]
        value = {'ops': ops, 'output': '', 'git': [], 'grep': []}, {'ops': ops, 'debug': []}
        self.assertEqual(self.problems(*value), [])
        self.file.chmod(0o644)
        self.assertTrue(self.problems(*value))

    def test_marks_are_found_everywhere_in_every_form(self):
        for shift in range(6):
            text = 'x' * shift + checker.SECRET + 'yz'
            for form in (text, text.encode().hex(), base64.b64encode(text.encode()).decode()):
                for place in ('temp', 'out', 'ops', 'git', 'grep', 'output'):
                    self.setUp()
                    value, raw = self.value()
                    if place in ('temp', 'out'): (getattr(self.case, place) / 'found').write_text(form)
                    elif place == 'ops': raw = dict(raw, more=form)
                    else: value[place] = form if place == 'output' else [{'stdin': form}]
                    with self.subTest(place=place, form=form): self.assertTrue(self.problems(value, raw))

    def test_wrong_values_are_not_in_the_failure_texts(self):
        value, raw = self.value()
        self.assertTrue(self.problems(value, dict(raw, debug=['Stop(%s)' % checker.WRONG])))
        # 正しい指定として渡した値は、計画や子への入力には在ってよい。
        self.assertEqual(self.problems(dict(value, grep=[{'stdin': checker.WRONG}]), raw), [])
        self.case.ops = [{'op': 'command'}]
        ops = [{'ok': {'exit': 2, 'stdout': '', 'stderr': checker.WRONG.encode().hex()}}]
        self.assertTrue(self.problems(dict(value, ops=ops), dict(raw, ops=[]), created=()))


class CountTests(unittest.TestCase):
    def counts(self, linux):
        return {group: count + (sum(name.startswith(group + '/') for name in checker.LINUX_ONLY) if linux else 0)
                for group, count in checker.MINIMUM.items()}

    def test_the_registered_conditions_are_known(self):
        names = ['%s/%s' % (group, label) for group, label, _ in checker.CASES]
        self.assertEqual(len(set(names)), len(names))
        self.assertLessEqual(set(checker.LINUX_ONLY), set(names))
        self.assertEqual({group for group, _, _ in checker.CASES}, set(checker.GROUPS))
        self.assertEqual(set(checker.MINIMUM), set(checker.GROUPS))
        self.assertEqual(len(checker.GROUPS), 13)

    def test_every_shortage_fails(self):
        for linux, skipped in ((True, ()), (False, checker.LINUX_ONLY)):
            self.assertEqual(checker.check_counts(self.counts(linux), skipped, linux), [])
            for group in checker.GROUPS:
                self.assertGreater(checker.MINIMUM[group], 0)
                counts = self.counts(linux)
                counts[group] -= 1
                self.assertTrue(checker.check_counts(counts, skipped, linux), group)
                del counts[group]
                self.assertTrue(checker.check_counts(counts, skipped, linux), group)

    def test_unlisted_skips_and_unknown_groups_fail(self):
        for linux, skipped in ((True, checker.LINUX_ONLY), (False, ()), (False, checker.LINUX_ONLY + ('args/shapes',))):
            self.assertTrue(checker.check_counts(self.counts(linux), skipped, linux))
        self.assertTrue(checker.check_counts(dict(self.counts(True), other=1), (), True))


class PrerequisiteTests(unittest.TestCase):
    def check(self, version='6.0.3', digits=4300, shared=lambda: '/bin/cc'):
        return checker.check_prerequisites(shared, lambda: (version, digits))

    def test_complete_prerequisites_pass(self): self.assertEqual(self.check(), '/bin/cc')

    def test_every_missing_prerequisite_fails(self):
        def failing(): raise checker.CheckError('x')
        for options in ({'version': None}, {'version': '6.0.2'}, {'digits': 0}, {'digits': None}, {'shared': failing}):
            with self.subTest(options=options), self.assertRaises(checker.CheckError): self.check(**options)

    def test_the_version_is_read_by_the_same_python_as_the_legacy_driver(self):
        with mock.patch.object(checker.base, 'run_command') as run:
            run.return_value = mock.Mock(returncode=0, stdout=b'["6.0.3", 4300]')
            self.assertEqual(checker.yaml_version(), ('6.0.3', 4300))
            self.assertEqual(run.call_args.args[0][:3], [sys.executable, '-I', '-B'])
            run.return_value = mock.Mock(returncode=1)
            self.assertEqual(checker.yaml_version(), (None, None))


class RunTests(unittest.TestCase):
    """流し方。駆動役の代わりに、決まった結果を使う。"""

    def run_all(self, problems=(), only='args', linux=True, minimum=1):
        def run_case(numbered): return numbered[1], list(problems), 0.0
        out, home = io.StringIO(), tempfile.TemporaryDirectory(prefix='r4d4-self-')
        self.addCleanup(home.cleanup)
        with mock.patch.multiple(checker, LINUX=linux, Tools=mock.Mock(), run_case=run_case, run_selftest=lambda: None,
                                 check_prerequisites=lambda: 'cc', MINIMUM=dict.fromkeys(checker.GROUPS, minimum)), \
                mock.patch.object(checker.Path, 'home', lambda: Path(home.name)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = checker.run_all(sys.executable, only)
        self.assertEqual(os.listdir(home.name), [])
        return code, out.getvalue().splitlines()

    def test_only_a_complete_run_prints_the_summary(self):
        for linux in (True, False):
            code, lines = self.run_all(only=None, linux=linux)
            self.assertEqual(code, 0)
            count = len(checker.CASES) - (0 if linux else len(checker.LINUX_ONLY))
            self.assertRegex(lines[-1], r'^R4D-4 の比較: 入力 %d 件・不一致 0 件・[0-9.]+ 秒$' % count)
            self.assertEqual(sum(line.startswith('R4D-4 の組 ') for line in lines), 13)
        code, lines = self.run_all()
        self.assertEqual(code, 0)
        self.assertFalse([line for line in lines if line.startswith('R4D-4 の比較: ')])

    def test_mismatches_shortages_and_empty_selections_fail(self):
        self.assertEqual(self.run_all(['x'], only=None)[0], 1)
        self.assertEqual(self.run_all(['x'])[0], 1)
        self.assertEqual(self.run_all(only='none')[0], 1)
        self.assertEqual(self.run_all(only=None, minimum=10 ** 6)[0], 1)

    def test_inputs_are_counted_one_by_one(self):
        case = checker.PlanCase(mock.Mock(), 'args', 'x', None)
        self.assertEqual(checker.inputs(case), 1)
        case.rows('parse', [('a', None), ('b', 'ok')])
        case.rows('parse', [('c', None)])
        self.assertEqual((checker.inputs(case), case.rule['rows']), (3, [None, 'ok', None]))

    def test_only_new_files_are_moved_after_each_side(self):
        folder = tempfile.TemporaryDirectory(prefix='r4d4-self-')
        self.addCleanup(folder.cleanup)
        case = checker.PlanCase(mock.Mock(), 'publish', 'x', None)
        case.dir, case.out = Path(folder.name), Path(folder.name) / 'out'
        (case.out / '1').mkdir(parents=True)
        (case.out / 'held').write_text('held')
        before = checker.base.snapshot([case.out], times=True)
        for side in ('legacy', 'native'):
            for name in ('1/plan.json', 'plan.json'): (case.out / name).write_text(side)
            self.assertEqual(len(checker.move_created(case, side, before)), 2)
            self.assertEqual(sorted(path.name for path in case.out.rglob('*')), ['1', 'held'])


if __name__ == '__main__':
    unittest.main()
