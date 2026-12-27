"""R4D-3b(#544)の比較器 check_diagnostic_private.py の自己検査。違う結果・足りない件数・欠けた前提を合格にしない。

比較器が、比較の始めに `python3 -B test_diagnostic_private.py` で流す。旧版のテスト
scripts/test_diagnostic_state.py とは別の物で、旧版も Rust も起動しない。
"""
import contextlib
import copy
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.dont_write_bytecode = True
import check_diagnostic_private as checker  # noqa: E402

ADDED = '__CF_USER_TEXT_ENCODING=0x1F5:0x0:0x0'
FILE = '/s/manifest.tsv'


def hexed(text):
    return text.encode('latin-1').hex()


def git_raw(extra=()):
    """偽の Git が書く 1 行。"""
    env = [name + '=1' for name in checker.GIT_ENVIRONMENT] + list(extra)
    return json.dumps({'argv': [hexed('/bin/git'), hexed('version')], 'env': [hexed(item) for item in env],
                       'cwd': hexed('/t/context-0/worktree'), 'fds': [0, 1, 2], 'stdin': hexed('a\n')})


def raw():
    """駆動役が書く結果。"""
    return {
        'ops': [
            {'ok': {'path': 's', 'cwd': 'w', 'binding': ['a', 'b'], 'contexts': [{'id': 0, 'wt': 'x'}],
                    'management': '{}', 'origin_sha': 'o', 'ancestors': [[0]]}},
            {'ok': {'paths': [hexed('/t/context-0')], 'env': [[hexed('HOME'), hexed('/h')]], 'safe': [hexed('-c')],
                    'width': 40, 'context': 0, 'odb': [hexed('/o1'), hexed('/o2')]}},
            {'ok': {'len': 3, 'sha': 'x', 'head': '00'}}, {'ok': '[]'}, {'failure': ['entry-binding', 22]}, {'os': 2},
            {'value': True}, {'unicode': True}, None,
            [{'n': 1, 'result': {'failure': ['time-limit', 20]}, 'used': {}, 'clocks': 1, 'reader': 'r', 'tree': 't'},
             {'n': 2, 'result': {'ok': 'x'}, 'used': {'body': 1}, 'clocks': 1, 'reader': 'r', 'tree': 't'}]],
        'contexts': [{'id': 0, 'wt': 'x'}], 'used': {'management_copy': 5}, 'clocks': 7, 'children': [0, -15], 'pids': [12],
        'reader': {'files': ['%s 1 2 33188 5 100 200 aa' % hexed(FILE)], 'dirs': [hexed('/s') + ' 1 2 16384'],
                   'missing': [hexed('/s/none')], 'sets': [hexed('/s') + ' 61,62'], 'owners': [hexed('/s') + ' 1000 22']}}


OUTCOMES = ['ok'] * 4 + ['entry-binding', 'os:ENOENT', 'value', 'unicode', None, 'sweep']
RULE = {'expect': OUTCOMES, 'sweeps': [2]}


def result(source=None, touched=()):
    value = checker.normalize(copy.deepcopy(source or raw()), touched)
    value.update(exit=0, output='', leftover=[], source=[], git=[checker.git_line(git_raw())],
                 tree={'temp': {'kind': 'directory', 'mode': 0o700, 'body': None}})
    return value


# 結果の欄ごとの、1 か所だけの違い。
CHANGES = {
    'ops': [None], 'contexts': None, 'used': {'management_copy': 6}, 'clocks': 8, 'children': [0, -9], 'reader': {},
    'exit': 1, 'output': 'x', 'tree': {'temp': {'kind': 'directory', 'mode': 0o755, 'body': None}}, 'git': [],
    'source': ['x'], 'leftover': ['子 1'],
}
STATE_CHANGES = {'path': 't', 'cwd': 'v', 'binding': ['a', 'c'], 'contexts': [], 'management': '[]', 'origin_sha': 'p',
                 'ancestors': [[]]}
PRIVATE_CHANGES = {'paths': ['/t'], 'env': ['HOME=/i'], 'safe': [], 'width': 64, 'context': 1, 'odb': ['/o2', '/o1']}
READER_CHANGES = {'files': [], 'dirs': [], 'missing': [], 'sets': [], 'owners': []}
GIT_CHANGES = {'argv': ['/bin/git'], 'env': [], 'cwd': '/', 'fds': [0, 1, 2, 3], 'stdin': ''}
SWEEP_CHANGES = {'n': 3, 'result': {'ok': 'y'}, 'used': {}, 'clocks': 2, 'reader': 's', 'tree': 'u'}


class CompareTests(unittest.TestCase):
    def assert_differs(self, old, new, rule=RULE):
        self.assertTrue(checker.compare(rule, old, new))

    def test_equal_results_match(self):
        self.assertEqual(checker.compare(RULE, result(), result(), result()), [])

    def test_every_field_difference_is_a_mismatch(self):
        self.assertEqual(set(CHANGES), set(checker.FIELDS))
        for name, value in CHANGES.items():
            for side in (0, 1):
                pair = [result(), result()]
                self.assertNotEqual(pair[side][name], value, name)
                pair[side][name] = value
                with self.subTest(name=name, side=side):
                    self.assertTrue(checker.differences('x', *pair))
                    self.assert_differs(*pair)

    def test_every_inner_field_difference_is_a_mismatch(self):
        groups = ((STATE_CHANGES, checker.STATE_FIELDS, lambda v: v['ops'][0]['ok']),
                  (PRIVATE_CHANGES, checker.PRIVATE_FIELDS, lambda v: v['ops'][1]['ok']),
                  (READER_CHANGES, checker.READER_FIELDS, lambda v: v['reader']),
                  (GIT_CHANGES, checker.GIT_FIELDS, lambda v: v['git'][0]),
                  (SWEEP_CHANGES, checker.SWEEP_FIELDS, lambda v: v['ops'][9][1]))
        for changes, fields, place in groups:
            self.assertEqual(set(changes), set(fields))
            for name, value in changes.items():
                other = result()
                self.assertNotEqual(place(other)[name], value, name)
                place(other)[name] = value
                with self.subTest(name=name):
                    self.assertTrue(checker.differences('x', result(), other))
                    self.assert_differs(result(), other)
                    self.assert_differs(other, result())
                # 両版で同じ欄が欠けても、合格にしない。
                old, new = result(), result()
                del place(old)[name], place(new)[name]
                with self.subTest(missing=name):
                    self.assert_differs(old, new)

    def test_every_operation_result_difference_is_a_mismatch(self):
        for index, value in ((2, {'ok': {'len': 4, 'sha': 'x', 'head': '00'}}), (2, {'ok': {'len': 3, 'sha': 'y', 'head': '00'}}),
                             (2, {'ok': {'len': 3, 'sha': 'x', 'head': '01'}}), (3, {'ok': '[1]'}), (3, {'ok': None}),
                             (4, {'failure': ['entry-binding', 23]}), (4, {'failure': ['state-binding', 22]}), (5, {'os': 13}),
                             (6, {'unicode': True}), (7, {'value': True}), (8, {'ok': None})):
            other = result()
            other['ops'][index] = value
            with self.subTest(index=index, value=value): self.assert_differs(result(), other, {'sweeps': [2]})

    def test_every_item_of_the_reader_records_is_compared(self):
        for name, row in (('files', '%s 1 2 33188 5 100 200 bb'), ('files', '%s 1 2 33188 5 100 201 aa'),
                          ('files', '%s 1 2 33188 5 101 200 aa'), ('files', '%s 1 3 33188 5 100 200 aa')):
            source = raw()
            source['reader'][name] = [row % hexed(FILE)]
            with self.subTest(row=row): self.assert_differs(result(), result(source))
        for name, row in (('dirs', '/s 1 3 16384'), ('sets', '/s 61'), ('owners', '/s 1000 23')):
            other = result()
            other['reader'][name] = [row]
            with self.subTest(row=row): self.assert_differs(result(), other)

    def test_only_the_ctime_of_touched_files_is_left_out(self):
        for column, same in ((6, True), (5, False), (4, False), (7, False), (2, False)):
            source = raw()
            cells = source['reader']['files'][0].split(' ')
            cells[column] = '999'
            source['reader']['files'] = [' '.join(cells)]
            with self.subTest(column=column):
                self.assertEqual(checker.compare(RULE, result(touched=[FILE]), result(source, [FILE])) == [], same)
                self.assert_differs(result(touched=['/s']), result(source, ['/s']))

    def test_missing_and_extra_fields_are_mismatches_even_on_both_sides(self):
        for name in checker.FIELDS:
            old, new = result(), result()
            del old[name], new[name]
            with self.subTest(name=name): self.assert_differs(old, new)
        old, new = result(), result()
        old['more'] = new['more'] = 1
        self.assert_differs(old, new)

    def test_types_are_compared(self):
        other = result()
        other['exit'] = False
        self.assertTrue(checker.differences('x', result(), other))

    def test_same_wrong_results_fail_the_fixed_expectations(self):
        for change in ({'expect': 'ok'}, {'expect': 'state-schema'}, {'expect': OUTCOMES[:-1]}, {'expect': ['ok'] * 10},
                       {'sweeps': []}, {'sweeps': [3]}, {'sweeps': [2, 2]}):
            with self.subTest(change=change): self.assert_differs(result(), result(), dict(RULE, **change))
        for expect in ('entry-binding', 'x|entry-binding', None):
            self.assertEqual(checker.compare(dict(RULE, expect=expect), result(), result()), [])
        old, new = result(), result()
        for value in (old, new): value['ops'][9][0]['result'] = {'failure': ['interrupted', 20]}
        self.assert_differs(old, new)

    def test_a_repeated_run_that_never_expires_again_fails_even_on_both_sides(self):
        expired = {'failure': ['time-limit', 20]}
        for results, good in (([expired, expired, {'os': 2}], True), ([expired, {'os': 2}, {'os': 2}], False),
                              ([expired, expired, expired], False)):
            old, new = result(), result()
            for value in (old, new): value['ops'][9] = [dict(value['ops'][9][0], n=n, result=one) for n, one in enumerate(results)]
            with self.subTest(results=results): self.assertEqual(checker.compare(RULE, old, new) == [], good)

    def test_bad_ends_fail_even_on_both_sides(self):
        for name in ('exit', 'output', 'source', 'leftover'):
            old, new = result(), result()
            old[name], new[name] = copy.deepcopy(CHANGES[name]), copy.deepcopy(CHANGES[name])
            with self.subTest(name=name): self.assert_differs(old, new)

    def test_the_legacy_result_without_the_fixed_order_is_compared(self):
        for name in ('ops', 'contexts', 'exit', 'output', 'source', 'leftover'):
            plain = result()
            plain[name] = CHANGES[name]
            with self.subTest(name=name): self.assertTrue(checker.compare(RULE, result(), result(), plain))
        # 順で変わる量と記録は、比べない。
        for name in ('used', 'reader', 'clocks'):
            plain = result()
            plain[name] = CHANGES[name]
            self.assertEqual(checker.compare(RULE, result(), result(), plain), [])


class EnvironmentTests(unittest.TestCase):
    def line(self, *extra): return dict(result(), git=[checker.git_line(git_raw(extra))])

    def test_extra_and_missing_variables_fail_even_on_both_sides(self):
        for extra in (['LANG=C'], ['PATH=1']):
            self.assertTrue(checker.compare(RULE, self.line(*extra), self.line(*extra)))
            self.assertTrue(checker.compare(RULE, result(), self.line(*extra)))

    def test_only_the_mac_variable_is_removed_and_only_on_mac(self):
        for linux in (True, False):
            with mock.patch.object(checker, 'LINUX', linux), self.subTest(linux=linux):
                self.assertEqual(bool(checker.compare(RULE, self.line(ADDED), result())), linux)
                self.assertTrue(checker.compare(RULE, self.line('X' + ADDED), result()))
        added = []
        with mock.patch.object(checker, 'LINUX', False): checker.git_line(git_raw([ADDED]), added)
        self.assertEqual(added, ['0x1F5:0x0:0x0'])

    def test_values_of_other_variables_are_not_printed(self):
        for pair in ((result(), self.line('TOKEN=hidden-value')), (self.line('TOKEN=hidden-value'), result()),
                     (self.line('TOKEN=hidden-value'), self.line('TOKEN=hidden-other')),
                     (result(), dict(self.line('TOKEN=hidden-value'), git=[self.line('TOKEN=hidden-value')['git'][0]] * 2))):
            text = '\n'.join(checker.compare(RULE, *pair))
            self.assertIn('TOKEN', text)
            self.assertNotIn('hidden', text)
        other = result()
        other['ops'][1]['ok']['env'] = ['HOME=/seen', 'TOKEN=hidden-value']
        text = '\n'.join(checker.compare(RULE, result(), other))
        self.assertIn('HOME=/seen', text)
        self.assertNotIn('hidden', text)


class SourceTests(unittest.TestCase):
    """元の物の検査。"""

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='r4d3b-self-')
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / 'work'
        self.objects = self.root / 'objects/aa'
        self.objects.mkdir(parents=True)
        self.file, self.object = self.root / 'file', self.objects / 'object'
        for path in (self.file, self.object):
            path.write_text('body')
            os.utime(path, ns=(10 ** 18, 10 ** 18))
        self.before = self.take()

    def take(self): return checker.snapshot([self.root, self.root / 'objects'], times=True)

    def changed(self, **options): return checker.source_changes(self.before, self.take(), **options)

    def test_unchanged_trees_match(self): self.assertEqual(self.changed(), [])

    def test_changes_are_found_with_and_without_the_sparse_exception(self):
        def rewrite(path): path.write_text('BODY')

        def restamp(path): os.utime(path, ns=(10 ** 18, 10 ** 18 + 1))
        for name, change, sparse_same in (
                ('中身', rewrite, False), ('時刻', restamp, True), ('権限', lambda path: path.chmod(0o600), False),
                ('消えた', Path.unlink, False), ('増えた', lambda path: (path.parent / 'new').write_text(''), False),
                ('種類', lambda path: (path.unlink(), path.symlink_to('x')), False)):
            for sparse in ((), ('work/objects', 'objects')):
                with self.subTest(name=name, sparse=sparse):
                    self.setUp()
                    self.object.chmod(0o644)
                    self.before = self.take()
                    change(self.object)
                    self.assertEqual(self.changed(sparse=sparse) == [], bool(sparse) and sparse_same)

    def test_the_sparse_exception_is_only_for_files_below_the_objects(self):
        for name in ('file', 'objects'):
            self.setUp()
            os.utime(getattr(self, name), ns=(1, 1))
            self.assertTrue(self.changed(sparse=('work/objects', 'objects')))

    def test_renamed_and_restored_paths_allow_only_their_times(self):
        def swing():
            # ctime の刻みより長く待つ。
            time.sleep(.05)
            os.rename(self.file, self.root / 'away')
            os.rename(self.root / 'away', self.file)
        swing()
        self.assertTrue(self.changed())
        self.assertEqual(self.changed(touched=('work/file',)), [])
        self.file.write_text('BODY')
        self.assertTrue(self.changed(touched=('work/file',)))

    def test_every_item_of_the_tree_is_compared_without_times(self):
        before = checker.snapshot([self.root], times=False)
        self.assertEqual(set(before['./file']), {'kind', 'mode', 'body'})
        os.utime(self.file, ns=(1, 1))
        self.assertEqual(checker.snapshot([self.root], times=False), before)
        for change in (lambda: self.file.write_text('BODY'), lambda: self.file.chmod(0o600), self.file.unlink):
            change()
            after = checker.snapshot([self.root], times=False)
            self.assertNotEqual(after, before)
            before = after


class CountTests(unittest.TestCase):
    def registered(self, linux):
        counts = {}
        for group, label, _ in checker.CASES:
            if linux or '%s/%s' % (group, label) not in checker.LINUX_ONLY: counts[group] = counts.get(group, 0) + 1
        return counts

    def test_the_registered_conditions_satisfy_the_minimum(self):
        names = ['%s/%s' % (group, label) for group, label, _ in checker.CASES]
        self.assertEqual(len(set(names)), len(names))
        self.assertLessEqual(set(checker.LINUX_ONLY), set(names))
        self.assertEqual(set(checker.MINIMUM), set(checker.GROUPS))
        self.assertEqual(len(checker.GROUPS), 10)
        self.assertEqual(checker.check_counts(self.registered(True), (), True), [])
        self.assertEqual(checker.check_counts(self.registered(False), checker.LINUX_ONLY, False), [])

    def test_every_shortage_fails(self):
        for linux, skipped in ((True, ()), (False, checker.LINUX_ONLY)):
            for group in checker.GROUPS:
                self.assertGreater(checker.MINIMUM[group], 0)
                counts = self.registered(linux)
                counts[group] -= 1
                self.assertTrue(checker.check_counts(counts, skipped, linux), group)
                del counts[group]
                self.assertTrue(checker.check_counts(counts, skipped, linux), group)

    def test_unlisted_skips_and_unknown_groups_fail(self):
        for linux, skipped in ((True, checker.LINUX_ONLY), (False, ()), (False, checker.LINUX_ONLY[:1]),
                               (False, checker.LINUX_ONLY + ('bind/files',))):
            self.assertTrue(checker.check_counts(self.registered(linux), skipped, linux))
        self.assertTrue(checker.check_counts(dict(self.registered(True), other=1), (), True))


class PrerequisiteTests(unittest.TestCase):
    def check(self, *, linux=True, missing=(), old=(), **options):
        def tool(argv, _pattern):
            return (1, 0) if argv[0] in old else None if argv[0] in missing else (9, 0)
        return checker.check_prerequisites(**dict({'version': (3, 10), 'euid': 1000}, **options), linux=linux, tool=tool,
                                           which=lambda name: None if name in missing else '/bin/' + name)

    def test_complete_prerequisites_pass(self):
        self.assertEqual(self.check(), '/bin/cc')
        self.assertEqual(self.check(linux=False), '/bin/cc')
        # GNU の道具が要るのは Mac だけ。
        self.assertEqual(self.check(missing=('stat', 'find', 'grep')), '/bin/cc')

    def test_every_missing_prerequisite_fails(self):
        for options in ({'version': (3, 11)}, {'version': (3, 9)}, {'euid': 0}, {'missing': ('cc',)}, {'missing': ('bash',)},
                        {'missing': ('git',)}, {'old': ('bash',)}, {'old': ('git',)},
                        *({'missing': (name,), 'linux': False} for name in ('stat', 'find', 'grep'))):
            with self.subTest(options=options), self.assertRaises(checker.CheckError): self.check(**options)

    def test_only_the_displays_of_the_gnu_tools_pass(self):
        # 道具の表示だけをまねて、版を読む所と正規表現は本物を通す。
        gnu = {'stat': 'stat (GNU coreutils) 9.4', 'find': 'find (GNU findutils) 4.9.0', 'grep': 'grep (GNU grep) 3.11'}
        folder = tempfile.TemporaryDirectory(prefix='r4d3b-self-')
        self.addCleanup(folder.cleanup)

        def check(displays):
            for name, text in displays.items():
                path = Path(folder.name) / name
                path.write_text("#!/bin/sh\necho '%s'\n" % text)
                path.chmod(0o700)
            with mock.patch.dict(os.environ, PATH='%s:%s' % (folder.name, os.environ['PATH'])):
                return checker.check_prerequisites((3, 10), 1000, linux=False)

        self.assertTrue(check(gnu))
        for name, text in (('grep', 'grep (BSD grep, GNU compatible) 2.6.0-FreeBSD'), ('grep', 'grep (GNU grep)'),
                           ('stat', 'stat 9.4'), ('find', 'find GNU 4.9.0')):
            with self.subTest(text=text), self.assertRaisesRegex(checker.CheckError, 'GNU の %s が要る$' % name):
                check(dict(gnu, **{name: text}))


class RunTests(unittest.TestCase):
    """流し方。駆動役の代わりに、決まった結果を使う。"""

    def run_all(self, problems=(), only='bind', linux=True):
        def run_case(numbered):
            case = numbered[1]
            case.added['legacy'].append('0x0:0x1:0xE')
            return case, list(problems), 0.0
        out, home = io.StringIO(), tempfile.TemporaryDirectory(prefix='r4d3b-self-')
        self.addCleanup(home.cleanup)
        with mock.patch.multiple(checker, LINUX=linux, Tools=mock.Mock(), run_case=run_case, run_selftest=lambda: None,
                                 check_prerequisites=lambda: 'cc'), \
                mock.patch.object(checker.Path, 'home', lambda: Path(home.name)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = checker.run_all(sys.executable, only)
        self.assertEqual(os.listdir(home.name), [])
        return code, out.getvalue().splitlines()

    def test_only_a_complete_run_prints_the_summary(self):
        code, lines = self.run_all(only=None)
        self.assertEqual(code, 0)
        self.assertRegex(lines[-1], r'^R4D-3b の比較: 入力 %d 件・不一致 0 件・[0-9.]+ 秒$' % len(checker.CASES))
        self.assertEqual(sum(line.startswith('R4D-3b の組 ') for line in lines), 10)
        code, lines = self.run_all()
        self.assertEqual(code, 0)
        self.assertFalse([line for line in lines if line.startswith('R4D-3b の比較: ')])

    def test_mismatches_and_empty_selections_fail(self):
        self.assertEqual(self.run_all(['x'], only=None)[0], 1)
        self.assertEqual(self.run_all(['x'])[0], 1)
        self.assertEqual(self.run_all(only='none')[0], 1)

    def test_a_shortage_fails(self):
        with mock.patch.object(checker, 'CASES', checker.CASES[1:]):
            self.assertEqual(self.run_all(only=None)[0], 1)

    def test_the_removed_values_are_printed_only_on_mac(self):
        for linux in (True, False):
            code, lines = self.run_all(only=None, linux=linux)
            self.assertEqual(code, 0)
            found = [line for line in lines if '__CF_USER_TEXT_ENCODING' in line]
            count = len(checker.CASES) - len(checker.LINUX_ONLY)
            self.assertEqual(found, [] if linux else [
                'R4D-3b で比較から外した __CF_USER_TEXT_ENCODING: 旧版 %d 回(値 ["0x0:0x1:0xE"])・Rust 0 回(値 なし)' % count])

    def test_leftover_processes_are_found_and_stopped(self):
        folder = tempfile.TemporaryDirectory(prefix='r4d3b-self-')
        self.addCleanup(folder.cleanup)
        case = checker.Case(mock.Mock(), 'bind', 'x', None)
        case.dir = Path(folder.name)
        script = 'import os,sys,time\nif os.fork()==0: time.sleep(60)\nprint(sorted(os.environ))\nsys.exit(3)'
        with mock.patch.object(checker, 'group_ended', lambda pgid: checker.support_proc.group_gone(pgid)):
            code, output, leftover = checker.execute(case, [sys.executable, '-I', '-c', script], 'x')
        self.assertEqual((code, len(leftover)), (3, 1))
        self.assertNotIn('HOME', output)
        code, _, leftover = checker.execute(case, [sys.executable, '-I', '-c', ''], 'x')
        self.assertEqual((code, leftover), (0, []))

    def test_the_trees_of_the_repeated_runs_are_added_to_their_rows(self):
        folder = tempfile.TemporaryDirectory(prefix='r4d3b-self-')
        self.addCleanup(folder.cleanup)
        case = checker.Case(mock.Mock(), 'deadline', 'x', None)
        case.temp = Path(folder.name) / 'temp'
        for name in ('1', '2/a', 'other'): (case.temp / name).mkdir(parents=True)
        case.ops = [{'op': 'sweep', 'fresh': True}, {'op': 'sweep', 'fresh': False}]
        value = {'ops': [[{'n': 1}, {'n': 2}], [{'n': 1}]]}
        with self.assertRaises(checker.CheckError): checker.row_trees(case, copy.deepcopy(value))
        (case.temp / 'other').rmdir()
        self.assertEqual(set(checker.row_trees(case, value)), {'.'})
        first, second = (row['tree'] for row in value['ops'][0])
        self.assertNotEqual(first, second)
        self.assertIsNone(value['ops'][1][0]['tree'])


if __name__ == '__main__':
    unittest.main()
