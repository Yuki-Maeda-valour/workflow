"""R4D-5(#487)の比較器 check_diagnostic_views.py の自己検査。違う結果・安全の性質の破れ・足りない件数・欠けた前提を合格にしない。

比較器が、比較の始めに `python3 -B test_diagnostic_views.py` で流す。旧版も Rust も起動しない(旧版のテストの起動の
置き換えだけは、代わりの小さなスクリプトで確かめる)。
"""
import base64
import contextlib
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.dont_write_bytecode = True
import check_diagnostic_views as checker  # noqa: E402

MARK = checker.SECRET
LATE = checker.LATE


def hexed(text): return text.encode('latin-1').hex()


def b64(raw): return base64.b64encode(raw).decode()


def child(name, env, *argv, stdin='a\0b\0'):
    """偽の道具が書く 1 行。"""
    return json.dumps({'argv': [hexed(item) for item in ('/bin/' + name, *argv)], 'env': [hexed(item) for item in env], 'cwd': hexed('/'),
                       'fds': [0, 1, 2], 'stdin': hexed(stdin)}).encode()


def git(*argv): return checker.base.git_line(child('git', [name + '=1' for name in checker.base.GIT_ENVIRONMENT], *argv))


def grep(stdin='a\0b\0'): return checker.grep_line(child('grep', checker.GREP_ENVIRONMENT, '-z', stdin=stdin), [])


DATA = {'records': [{'path_b64': b64(b'plain'), 'patch_b64': b64(b'text')}], 'boundaries': [{'path_b64': b64(b'sub'), 'reason': 'submodule'}]}


def raw():
    """駆動役が書く結果。"""
    reader = {'files': [hexed('/s/f') + ' 1 2 33188 5 100 200 aa'], 'dirs': [hexed('/s') + ' 1 2 16384'], 'missing': [hexed('/s/none')],
              'sets': [hexed('/s') + ' 61,62'], 'owners': [hexed('/s') + ' 1000 22']}
    return {'views': [
        {'ops': [None, {'ok': None}, {'ok': {'data': json.dumps(DATA), 'warnings': ['paths-excluded']}}, {'failure': ['source-changed', 20]}],
         'used': {'body': 5}, 'children': [0, 1], 'pids': [12], 'reader': reader, 'debug': ['Internal']},
        {'rows': [{'n': 1, 'result': LATE, 'used': {}, 'clocks': 1, 'reader': 'r', 'children': 0},
                  {'n': 2, 'result': {'os': 2}, 'used': {'body': 1}, 'clocks': 1, 'reader': 'r', 'children': 0}]}]}


RULE = {'views': [{'expect': 'source-changed', 'at': 3, 'has': ['records', 'paths-excluded'], 'lacks': ['nothing-like-this']}, {'rows': 2}],
        'entries': [(0, 'observed'), (20, 'io'), (20, '')]}


def entries():
    empty = {'.': {'kind': 'directory', 'mode': 0o700, 'body': None}}
    return [{'exit': 0, 'stdout': b'{"status":"observed"}\n'.hex(), 'stderr': '', 'temp': {}, 'out': empty},
            {'exit': 20, 'stdout': '', 'stderr': 'ERROR [diagnostic:io] 文\nTEMP_PATH_B64=<temp>\n'.encode().hex(), 'temp': {'.': {}}, 'out': empty},
            {'exit': 20, 'stdout': '', 'stderr': '', 'temp': {}, 'out': empty}]


def result(source=None):
    value = {'views': [checker.normalize_view(view) for view in copy.deepcopy(source or raw())['views']], 'entries': entries()}
    value.update(exit=0, output='', leftover=[], source=[], git=[git('ls-files')], grep=[grep()],
                 tree={'temp': {'kind': 'directory', 'mode': 0o700, 'body': None}})
    return value


def compare(old, new, rule=RULE): return checker.compare(rule, old, new)


class CompareTests(unittest.TestCase):
    def test_equal_results_match(self): self.assertEqual(compare(result(), result()), [])

    def test_every_field_difference_is_a_mismatch(self):
        changes = {'views': [], 'entries': [], 'exit': 1, 'output': 'x', 'git': [], 'grep': [], 'tree': {}, 'source': ['x'], 'leftover': ['子 1']}
        self.assertEqual(set(changes), set(checker.FIELDS))
        for name, value in changes.items():
            with self.subTest(name): self.assertTrue(compare(result(), dict(result(), **{name: value})))

    def test_every_inner_field_difference_is_a_mismatch(self):
        reader = dict.fromkeys(checker.base.READER_FIELDS, [])
        places = (
            (checker.VIEW_FIELDS, lambda v: v['views'][0], {'ops': [None, {'ok': None}], 'used': {'body': 6}, 'children': [0, -9], 'reader': reader}),
            (checker.base.READER_FIELDS, lambda v: v['views'][0]['reader'], reader),
            (checker.OBSERVED, lambda v: v['views'][0]['ops'][2]['ok'], {'data': '{"records":[1]}', 'warnings': []}),
            (checker.ROW_FIELDS, lambda v: v['views'][1]['rows'][1], {'n': 3, 'result': {'os': 13}, 'used': {}, 'clocks': 2, 'reader': 's', 'children': 1}),
            (checker.ENTRY_FIELDS, lambda v: v['entries'][0], {'exit': 20, 'stdout': '7b7d', 'stderr': '78', 'temp': {'.': 1}, 'out': {}}),
            (checker.base.GIT_FIELDS, lambda v: v['git'][0], {'argv': ['/x'], 'env': [], 'cwd': '/y', 'fds': [0], 'stdin': ''}),
            (checker.base.GIT_FIELDS, lambda v: v['grep'][0], {'argv': ['/x'], 'env': [], 'cwd': '/y', 'fds': [0], 'stdin': []}))
        for fields, find, changes in places:
            self.assertEqual(set(changes), set(fields))
            for name, value in changes.items():
                with self.subTest(name):
                    new = result()
                    self.assertNotEqual(find(new)[name], value)
                    find(new)[name] = value
                    self.assertTrue(compare(result(), new))
                with self.subTest('欠けた ' + name):
                    old, new = result(), result()
                    del find(old)[name], find(new)[name]
                    self.assertTrue(compare(old, new))

    def test_every_reader_column_is_compared(self):
        for name, rows in raw()['views'][0]['reader'].items():
            for n in range(len(rows[0].split(' '))):
                with self.subTest(name=name, column=n):
                    other = raw()
                    parts = rows[0].split(' ')
                    parts[n] = hexed('/x') if n == 0 else '9'
                    other['views'][0]['reader'][name] = [' '.join(parts)]
                    self.assertTrue(compare(result(), result(other)))

    def test_same_wrong_results_fail_the_fixed_expectations(self):
        first = RULE['views'][0]
        for change in ({'expect': 'ok'}, {'at': 2}, {'has': ['missing']}, {'lacks': ['records']}):
            with self.subTest(change): self.assertTrue(compare(result(), result(), dict(RULE, views=[dict(first, **change), RULE['views'][1]])))
        self.assertTrue(compare(result(), result(), dict(RULE, views=[first, {'rows': 3}])))
        self.assertTrue(compare(result(), result(), dict(RULE, views=[RULE['views'][1], first])))
        self.assertTrue(compare(result(), result(), dict(RULE, views=[first])))
        for n, wrong in ((0, (0, 'plan-created')), (0, (20, 'io')), (0, (None, None)), (1, (20, 'internal')), (1, (2, 'io')), (1, (20, '')), (2, (20, 'io'))):
            rows = [wrong if at == n else item for at, item in enumerate(RULE['entries'])]
            with self.subTest(wrong): self.assertTrue(compare(result(), result(), dict(RULE, entries=rows)))

    def test_a_child_over_the_limit_must_be_stopped_by_the_parent(self):
        # 自分で先に終わった子は、終了値が決まらない。両方の版で同じでも、条件の作りの誤りとして落とす。
        for reason in checker.OVERFLOWS:
            for children, stopped in (([0, -15], True), ([0, 0], False), ([-15, 0], False), ([0, -13], False), ([], False)):
                source = raw()
                source['views'][0]['ops'][3] = {'failure': [reason, 20]}
                source['views'][0]['children'] = children
                rule = dict(RULE, views=[dict(RULE['views'][0], expect=reason), RULE['views'][1]])
                with self.subTest(reason=reason, children=children):
                    self.assertEqual(compare(result(source), result(source), rule) == [], stopped)

    def test_a_sweep_must_expire_until_its_last_row(self):
        for change in (lambda rows: rows.pop(), lambda rows: rows.clear(), lambda rows: rows[0].update(result={'ok': None}), lambda rows: rows[1].update(result=LATE),
                       lambda rows: rows[0].update(children=1)):
            source = raw()
            change(source['views'][1]['rows'])
            self.assertTrue(compare(result(source), result(source)))

    def test_the_environment_of_the_tools_is_fixed_even_on_both_sides(self):
        for name in ('git', 'grep'):
            value = result()
            value[name][0]['env'] = value[name][0]['env'] + ['MORE=1']
            with self.subTest(name): self.assertTrue(compare(value, copy.deepcopy(value)))

    def test_a_stderr_with_another_line_fails(self):
        value = result()
        value['entries'][1]['temp'] = {}
        self.assertTrue(compare(value, copy.deepcopy(value)))

    def test_the_names_for_grep_are_a_set_and_nothing_else_is_loose(self):
        self.assertEqual(grep('a\0b\0'), grep('b\0a\0'))
        self.assertNotEqual(grep('a\0b\0'), grep('a\0'))
        for bad in ('a\0a\0', 'a\0b'):
            with self.subTest(bad), self.assertRaises(checker.CheckError): grep(bad)

    def test_only_the_random_part_of_the_temporary_folder_is_replaced(self):
        line = {'argv': ['/t/diagnostic-ab_12xyz/pattern-1', '/t/diagnostic-short/x', '/t/diagnostic-git.py'], 'fds': [1]}
        self.assertEqual(checker.tidy(line), {'argv': ['/t/<temp>/pattern-1', '/t/diagnostic-short/x', '/t/diagnostic-git.py'], 'fds': [1]})


class SafetyTests(unittest.TestCase):
    """安全の性質を 1 つずつ破った結果。"""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.temp = Path(folder.name)
        (self.temp / 'pattern-1').write_text(MARK)
        (self.temp / 'context-0').mkdir()
        (self.temp / 'context-0/index').write_text(MARK)
        (self.temp / 'patch-1').mkdir()
        (self.temp / 'patch-1/a').write_text('public')
        views = [{'ops': [{'op': name} for name in ('change', 'args', 'observe', 'reader-verify')]}, {'ops': []}]
        self.case = types.SimpleNamespace(views=views, hidden={b'only-mod', b'.env'}, hidden_oids={'a' * 40}, commands=None, temp=self.temp)

    def problems(self, change=lambda raw_, value: None):
        source, value = raw(), result()
        change(source, value)
        return checker.safety_problems(self.case, value, source)

    def test_a_safe_result_passes(self): self.assertEqual(self.problems(), [])

    def test_marks_are_found_everywhere_in_every_form(self):
        shifted = [b64(b'x' * n + MARK.encode() + b'tail') for n in range(3)]
        for form in (MARK, 'pre' + MARK + 'post', MARK.encode().hex(), *shifted):
            def place(name):
                def change(source, value):
                    if name == 'data': source['views'][0]['ops'][2]['ok']['data'] = json.dumps(dict(DATA, more=form))
                    elif name == 'warnings': source['views'][0]['ops'][2]['ok']['warnings'] = [form]
                    elif name == 'failure': source['views'][0]['ops'][3]['failure'][0] = form
                    elif name == 'debug': source['views'][0]['debug'] = [form]
                    elif name == 'output': value['output'] = form
                    elif name in ('git', 'grep'): value[name][0]['argv'] = ['git', form]
                    else: value['entries'][1][name] = form.encode().hex()
                return change
            for name in ('data', 'warnings', 'failure', 'debug', 'output', 'git', 'grep', 'stdout', 'stderr'):
                with self.subTest(form=form, name=name): self.assertTrue(self.problems(place(name)))
            (self.temp / 'patch-1/b').write_text(form)
            with self.subTest(form=form, name='patch'): self.assertTrue(self.problems())
            (self.temp / 'patch-1/b').unlink()

    def test_marks_inside_base64_columns_are_found_after_decoding(self):
        # 復号しないと見つからない形: 改行の要らない base64 の中の、さらに base64 の欄。
        for value in ({'records': [{'path_b64': b64(b'dir/x' + MARK.encode() + b'-y')}]}, {'list_b64': [b64(b'a'), b64(MARK.encode())]},
                      {'deep': [{'patch_b64': b64(b64(b'z' + MARK.encode()).encode())}]}):
            with self.subTest(value): self.assertTrue(checker.leaks('x', json.dumps(value).encode()))
            self.assertTrue(any(checker.leaks('x', piece) for piece in checker.decoded(value)))
        self.assertEqual(checker.leaks('x', json.dumps({'path_b64': b64(b'plain')}).encode()), [])

    def test_hidden_names_in_the_data_fail(self):
        for field in ('records', 'boundaries'):
            def change(source, value, field=field):
                source['views'][0]['ops'][2]['ok']['data'] = json.dumps(dict(DATA, **{field: [{'path_b64': b64(b'only-mod')}]}))
            with self.subTest(field): self.assertTrue(self.problems(change))

    def test_hidden_objects_given_to_git_fail(self):
        for argv in (('cat-file', '-s', 'a' * 40), ('cat-file', 'blob', 'a' * 40)):
            with self.subTest(argv): self.assertTrue(self.problems(lambda source, value, argv=argv: value['git'].append(git(*argv))))

    def test_git_after_a_failed_check_fails(self):
        check = [git('version'), git('cat-file', '--batch-check=%(objectname) %(objecttype)')]
        self.assertEqual(checker.command_problems([], 'none'), [])
        self.assertTrue(checker.command_problems(check, 'none'))
        self.assertEqual(checker.command_problems(check, 'check'), [])
        self.assertTrue(checker.command_problems([], 'check'))
        for word in checker.OBSERVING:
            with self.subTest(word): self.assertTrue(checker.command_problems([*check, git(word)], 'check'))
        for argv in (('cat-file', '-s', 'x'), ('cat-file', 'blob', 'x')):
            with self.subTest(argv): self.assertTrue(checker.command_problems([*check, git(*argv)], 'check'))

    def test_wrong_values_are_not_in_the_failure_texts(self):
        for change in (lambda s, v: s['views'][0].update(debug=[checker.WRONG]), lambda s, v: v.update(output=checker.WRONG),
                       lambda s, v: v['entries'][1].update(stderr=checker.WRONG.encode().hex())):
            self.assertTrue(self.problems(change))

    def test_opened_and_followed_hidden_names_are_found_in_the_trace(self):
        good = '1 openat(AT_FDCWD, "/a/plain", O_RDONLY) = 3\n'
        self.assertEqual(checker.trace_problems(good + '1 write(1, "%s") = 3\n' % MARK), [])
        self.assertTrue(checker.trace_problems(''))
        for call in ('open("/a/%s-x", O_RDONLY) = -1 ENOENT', 'openat(3, "%s", O_RDONLY) = 4', 'readlink("/a/%s", ""..., 9) = 1',
                     'readlinkat(3, "x%sy", ""..., 9) = 1'):
            with self.subTest(call): self.assertTrue(checker.trace_problems(good + '12 ' + call % MARK + '\n'))
        # 目印が結果の側にだけある呼出しが、2 行に分かれたとき(#614)
        for call, result in (('openat(3</a>, "link", O_RDONLY', ') = 4</a/%s>'), ('readlink("/a/link", ', '"%s", 99) = 9')):
            text = '12 %s <unfinished ...>\n13 close(3) = 0\n12 <... %s resumed>%s\n' % (call, call.split('(')[0], result % MARK)
            with self.subTest(split=call): self.assertEqual(len(checker.trace_problems(good + text)), 1)

    def test_opened_bodies_are_found_by_their_real_path(self):
        text = '\n'.join(('12 openat(AT_FDCWD</w>, "/r/x", O_RDONLY) = 5</r/x>', '12 openat(5</r>, "y", O_RDONLY <unfinished ...>',
                          '12 <... openat resumed>) = 6</r/y>', '12 openat(5</r>, "z", O_RDONLY) = -1 ENOENT (No such file or directory)'))
        self.assertEqual(checker.opened(text), {'/r/x', '/r/y'})
        self.assertEqual(checker.open_problems(text, [Path('/r/z')], [Path('/r/x')]), [])
        for unopened, opens in (([Path('/r/x')], []), ([Path('/r/y')], []), ([], [Path('/r/z')])):
            with self.subTest(unopened=unopened, opens=opens): self.assertEqual(len(checker.open_problems(text, unopened, opens)), 1)

    def test_temporary_folders_are_found_even_after_they_are_removed(self):
        env = [name + '=1' for name in checker.base.GIT_ENVIRONMENT if name != 'GIT_DIR'] + ['GIT_DIR=/t/diagnostic-abcd_123/context-0/git']
        self.assertEqual(checker.temps_in_log(child('git', env, 'version')), {('/t', 'diagnostic-abcd_123')})
        self.assertEqual(checker.temps_in_log(child('git', env[:-1], '/t/diagnostic-short/x')), set())
        text = '\n'.join(('1 mkdir("/t/diagnostic-abcd_123", 0700) = 0', '1 mkdirat(AT_FDCWD</w>, "/u/diagnostic-abcd_124", 0700) = 0',
                          '1 mkdirat(5</v>, "diagnostic-abcd_125", 0700 <unfinished ...>', '1 mkdir("/t/other", 0700) = 0'))
        self.assertEqual(checker.temps_in_trace(text), {('/t', 'diagnostic-abcd_123'), ('/u', 'diagnostic-abcd_124'), ('/v', 'diagnostic-abcd_125')})

    def test_a_temporary_folder_in_a_protected_place_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = os.path.realpath(folder)
            (Path(folder) / 'diagnostic-left_001').mkdir()

            def problems(parent, name='diagnostic-gone_001'): return checker.place_problems(['/repo', '/state'], folder, {(folder, 'diagnostic-gone_000')}, {(parent, name)})
            self.assertEqual(problems(folder), [])
            for parent, name in (('/repo', 'x'), ('/repo/in', 'x'), ('/state', 'x'), ('/repo-2', 'x'), (folder, 'diagnostic-left_001')):
                with self.subTest(parent=parent, name=name): self.assertEqual(len(problems(parent, name)), 1)
            self.assertEqual(len(checker.place_problems([], folder, set())), 1)

    def test_a_read_hidden_file_is_found_by_its_atime(self):
        path = self.temp / 'hidden'
        path.write_text('x')
        case = types.SimpleNamespace(tools=types.SimpleNamespace(atime=True), hidden_paths=[path], unopened=[], opens=[], changed=[], dir=self.temp)
        before = {'hidden': {'ctime': 0}}
        checker.arm(case, before)
        self.assertEqual(before['hidden']['ctime'], os.lstat(path).st_ctime_ns)
        self.assertEqual(checker.atime_problems(case), [])
        os.utime(path, ns=(2 * 10 ** 9, os.lstat(path).st_mtime_ns))
        self.assertTrue(checker.atime_problems(case))
        # 開いてはいけない本文も同じ。対照のファイルは、読まれていなければ誤りになる。
        case.hidden_paths, case.unopened = [], [path]
        self.assertTrue(checker.atime_problems(case))
        case.unopened, case.opens = [], [path]
        self.assertEqual(checker.atime_problems(case), [])
        checker.arm(case, before)
        self.assertTrue(checker.atime_problems(case))


class CountTests(unittest.TestCase):
    def counts(self, linux=True):
        return {group: checker.required(group, linux) for group in checker.GROUPS}

    def test_the_linux_only_inputs_are_added(self):
        more = {group: checker.required(group, True) - checker.required(group, False) for group in checker.GROUPS}
        self.assertEqual({group: count for group, count in more.items() if count}, {'entry': 15, 'legacy-tests': 2})

    def test_only_the_listed_mac_skip_is_accepted(self):
        name = next(iter(checker.LEGACY_SKIPS))
        stem = name.split('.')[0]
        self.assertEqual(checker.result_problems('both', {name: 'skip', stem + '.A.b': 'ok'}, stem, False), [])
        self.assertEqual(checker.result_problems('both', {name: 'ok'}, stem, True), [])
        for results, linux in (({name: 'skip'}, True), ({name: 'failure'}, False), ({name: 'ok'}, False), ({stem + '.A.b': 'skip'}, False),
                               ({stem + '.A.b': 'error'}, True)):
            with self.subTest(results=results, linux=linux): self.assertTrue(checker.result_problems('both', results, stem, linux))

    def test_the_registered_conditions_are_known(self):
        names = ['%s/%s' % (group, label) for group, label, _ in checker.CASES]
        self.assertEqual(len(set(names)), len(names))
        self.assertEqual({group for group, _, _ in checker.CASES} | {'legacy-tests'}, set(checker.GROUPS))
        self.assertLessEqual(set(checker.LINUX_ONLY), set(names))
        self.assertTrue(all(checker.MINIMUM[group] > 0 for group in checker.GROUPS))

    def test_complete_counts_pass(self):
        self.assertEqual(checker.check_counts(self.counts(), [], True), [])
        self.assertEqual(checker.check_counts(self.counts(False), checker.LINUX_ONLY, False), [])

    def test_every_shortage_fails(self):
        for linux, skipped in ((True, []), (False, checker.LINUX_ONLY)):
            for group in checker.GROUPS:
                counts = self.counts(linux)
                with self.subTest(group=group, linux=linux):
                    self.assertTrue(checker.check_counts(dict(counts, **{group: counts[group] - 1}), skipped, linux))
                    del counts[group]
                    self.assertTrue(checker.check_counts(counts, skipped, linux))

    def test_unlisted_skips_and_unknown_groups_fail(self):
        self.assertTrue(checker.check_counts(self.counts(), ['entry/full'], True))
        self.assertTrue(checker.check_counts(self.counts(), [], False))
        self.assertTrue(checker.check_counts(self.counts(), [*checker.LINUX_ONLY, 'status/changes'], False))
        self.assertTrue(checker.check_counts(dict(self.counts(), other=1), [], True))


class PrerequisiteTests(unittest.TestCase):
    def test_every_missing_prerequisite_fails(self):
        def lost(): raise checker.CheckError('欠けた')
        self.assertEqual(checker.check_prerequisites(lambda: '/bin/cc', lambda: True, True), '/bin/cc')
        self.assertEqual(checker.check_prerequisites(lambda: '/bin/cc', lambda: False, False), '/bin/cc')
        for shared, trace in ((lost, lambda: True), (lambda: '/bin/cc', lambda: False)):
            with self.assertRaises(checker.CheckError): checker.check_prerequisites(shared, trace, True)

    def test_a_strace_that_records_nothing_is_not_enough(self):
        self.assertFalse(checker.can_trace('true'))
        self.assertFalse(checker.can_trace('/nowhere/strace'))


SCRIPT = """import os, sys
args = sys.argv[1:]
if '--out' in args: open(args[args.index('--out') + 1], 'x').write('plan')
print(' '.join(args) + %r)
"""


class LaunchTests(unittest.TestCase):
    """旧版のテストの起動の置き換え。"""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(os.path.realpath(folder.name))
        self.script = self.root / 'diagnostic-git.py'
        self.script.write_text(SCRIPT % '')
        self.launches = checker.Launches(self.native(''), self.script)
        self.launches.test = 'a test'
        self.patched = mock.patch.multiple(subprocess, run=self.launches.both, Popen=self.launches.start)

    def native(self, more, change=''):
        path = self.root / 'native'
        text = SCRIPT.replace("sys.argv[1:]", "sys.argv[2:]").replace("'plan'", "'plan%s'" % change) % more
        path.write_text('#!%s\n%s' % (sys.executable, text))
        path.chmod(0o755)
        return str(path)

    def command(self, *args): return [sys.executable, '-I', '-B', str(self.script), *args]

    def test_python_children_never_write_bytecode(self):
        # `-I` の Python は PYTHONDONTWRITEBYTECODE を読まない。`-B` を足さないと、製品の下に `.pyc` が残る。
        code = 'import sys; print(sys.dont_write_bytecode)'
        with self.patched, mock.patch.dict(os.environ, PYTHONDONTWRITEBYTECODE=''):
            ran = subprocess.run([sys.executable, '-I', '-c', code], capture_output=True)
            with subprocess.Popen([sys.executable, '-I', '-c', code], stdout=subprocess.PIPE) as child: started = child.stdout.read()
        self.assertEqual((ran.stdout, started), (b'True\n', b'True\n'))
        self.assertEqual(self.launches.quiet(['git', '-c']), ['git', '-c'])

    def test_equal_launches_are_compared_and_the_new_result_is_returned(self):
        out = self.root / 'made.json'
        with self.patched:
            result_ = subprocess.run(self.command('plan', '--out', str(out)), capture_output=True)
            subprocess.run([sys.executable, '-c', 'pass'], capture_output=True)
        self.assertEqual(result_.args[0], str(self.root / 'native'))
        self.assertEqual((out.read_text(), result_.returncode, self.launches.problems, self.launches.others), ('plan', 0, [], []))
        # `run` の中の `Popen` は、置き換えの数に入らない。
        self.assertEqual((self.launches.compared, self.launches.alone), (['a test'], []))

    def test_every_difference_is_reported(self):
        for more, change, args in ((' other', '', ()), ('', '-2', ('--out', 'made.json'))):
            self.native(more, change)
            self.launches.problems.clear()
            with self.subTest(more=more, change=change), self.patched:
                subprocess.run(self.command('plan', *args), capture_output=True, cwd=self.root)
            self.assertTrue(self.launches.problems)
            with contextlib.suppress(FileNotFoundError): (self.root / 'made.json').unlink()

    def test_an_existing_output_is_left_alone(self):
        out = self.root / 'held.json'
        out.write_text('held')
        with self.patched: subprocess.run(self.command('plan', '--out', str(out)), capture_output=True)
        self.assertEqual((out.read_text(), len([line for line in self.launches.problems if '出力先' in line])), ('held', 0))

    def test_direct_popen_runs_only_the_new_version(self):
        with self.patched, subprocess.Popen(self.command('refs'), stdout=subprocess.PIPE) as process: process.communicate()
        self.assertEqual((process.args[0], self.launches.compared, self.launches.alone), (str(self.root / 'native'), [], ['a test']))

    def test_other_launches_of_the_parts_are_noted(self):
        copied = self.root / 'copy/diagnostic-git.py'
        copied.parent.mkdir()
        copied.write_text('pass')
        for argv in ([sys.executable, '-c', 'pass', str(self.script)], [sys.executable, str(copied)], [sys.executable, '-c', 'pass', 'diagnostic-output.py']):
            self.launches.others.clear()
            with self.subTest(argv), self.patched: subprocess.run(argv, capture_output=True)
            self.assertEqual((self.launches.others, self.launches.compared), (['a test'], []))

    def test_unlisted_and_stale_tests_fail(self):
        report = {'results': {'a': 'ok', 'b': 'ok', 'c': 'ok'}, 'compared': ['a', 'c'], 'alone': [], 'others': ['c']}
        self.assertEqual(checker.replaced_problems(report, {'b': 'x', 'c': 'x'}), [])
        for listed in ({'b': 'x'}, {'c': 'x'}, {'a': 'x', 'b': 'x', 'c': 'x'}):
            with self.subTest(listed): self.assertTrue(checker.replaced_problems(report, listed))

    def test_the_closed_lists_name_real_tests_and_places(self):
        stems = checker.legacy_files()
        self.assertEqual(len(stems), 15)
        for name, where in {**checker.REPLACED, **checker.LEGACY_SKIPS}.items():
            stem, group, test = name.split('.')
            self.assertIn(stem, stems)
            self.assertIn('class %s(' % group, (checker.base.ROOT / 'scripts' / (stem + '.py')).read_text())
            self.assertIn('def %s(' % test, (checker.base.ROOT / 'scripts' / (stem + '.py')).read_text())
            self.assertTrue(where)


class RunTests(unittest.TestCase):
    """比較器の全体の合否。"""

    def run_all(self, problems=(), counts=None, only=None, linux=True):
        cases = [types.SimpleNamespace(group=group, name=group + '/x', added={'old': [], 'native': []}) for group in checker.GROUPS]
        cases += [types.SimpleNamespace(group=name.split('/')[0], name=name, added={'old': [], 'native': []}) for name in checker.LINUX_ONLY]
        counts = counts or {group: checker.MINIMUM[group] + 100 for group in checker.GROUPS}
        output, errors = io.StringIO(), io.StringIO()
        with mock.patch.multiple(
                checker, check_prerequisites=lambda: 'cc', run_selftest=lambda: None, Tools=lambda *a: types.SimpleNamespace(atime=True),
                ViewCase=lambda tools, group, label, build: next(case for case in cases if case.name == '%s/%s' % (group, label)),
                legacy_files=lambda: ['test_x'], CASES=[(*case.name.split('/'), None) for case in cases], run_case=lambda pair: (pair[1], list(problems), 0.1),
                inputs=lambda case: counts[case.group], LINUX=linux), mock.patch.object(checker.base, 'remove_tree', os.rmdir), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            code = checker.run_all(sys.executable, only)
        return code, output.getvalue()

    def test_only_a_complete_run_prints_the_summary(self):
        code, text = self.run_all()
        self.assertEqual(code, 0)
        self.assertEqual(len([line for line in text.splitlines() if line.startswith('R4D-5 の比較: 入力 ') and '不一致 0 件' in line]), 1)
        for group in checker.GROUPS: self.assertIn('R4D-5 の組 %s: ' % group, text)
        code, text = self.run_all(only='status')
        self.assertEqual(code, 0)
        self.assertNotIn('R4D-5 の比較: ', text)

    def test_a_mac_run_reaches_the_summary(self):
        # Mac だけで通る行(比較から外した変数の行・流さない条件・下限)も、最後の行まで進む。
        code, text = self.run_all(linux=False)
        self.assertEqual(code, 0)
        self.assertIn('R4D-5 で比較から外した __CF_USER_TEXT_ENCODING: 旧版 0 回(値 なし)・Rust 0 回(値 なし)', text.splitlines())
        self.assertRegex(text.splitlines()[-1], '^R4D-5 の比較: 入力 [0-9]+ 件・不一致 0 件・')
        self.assertEqual(self.run_all(linux=False, problems=['x'])[0], 1)

    def test_the_removed_variable_line_skips_the_legacy_files(self):
        tools = types.SimpleNamespace(root=Path('/nowhere'))
        with mock.patch.object(checker.plans.PlanCase, '__init__', lambda *args: None): view = checker.ViewCase(tools, 'status', 'x', None)
        view.added = {'old': ['0x1F5:0x0:0x0'], 'native': ['0x1F5:0x0:0x0', '0x0:0:0']}
        line = checker.added_line([view, checker.LegacyFile(tools, 'legacy-tests', 'test_x')])
        self.assertEqual(line.count('\n'), 0)
        self.assertEqual(line, 'R4D-5 で比較から外した __CF_USER_TEXT_ENCODING: 旧版 1 回(値 ["0x1F5:0x0:0x0"])・Rust 2 回(値 ["0x0:0:0", "0x1F5:0x0:0x0"])')
        self.assertFalse(line.startswith('R4D-5 の比較: '))

    def test_mismatches_shortages_and_empty_selections_fail(self):
        self.assertEqual(self.run_all(problems=['x'])[0], 1)
        self.assertEqual(self.run_all(counts=dict.fromkeys(checker.GROUPS, 0))[0], 1)
        self.assertEqual(self.run_all(only='nothing')[0], 1)

    def test_inputs_are_counted_one_by_one(self):
        self.assertEqual(checker.inputs(types.SimpleNamespace(looks=[1, 2], entries=[3])), 3)


class LeftTreeTests(unittest.TestCase):
    """残った一時フォルダの木は、一時フォルダの名前だけを揃えて比べる。"""

    def test_only_the_name_of_the_folder_is_removed_from_the_bodies(self):
        with tempfile.TemporaryDirectory() as folder:
            def tree(name, body):
                root = Path(folder) / name
                root.mkdir()
                (root / 'commondir').write_bytes(body.replace(b'<root>', os.fsencode(root)))
                return checker.left_tree(os.fsencode(root))
            first = tree('diagnostic-aaaaaaaa', b'<root>/common\n')
            self.assertEqual(first, tree('diagnostic-bbbbbbbb', b'<root>/common\n'))
            for number, body in enumerate((b'<root>/other\n', b'<root>/common', b'/elsewhere/common\n', os.fsencode(folder) + b'/diagnostic-aaaaaaaa/common\n')):
                self.assertNotEqual(first, tree('diagnostic-c%07d' % number, body))


class RootTests(unittest.TestCase):
    def test_the_root_is_a_new_private_folder_that_spotlight_does_not_read(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(checker.Path, 'home', lambda: Path(folder)):
            root = checker.make_root()
            self.assertEqual(root.parent, Path(os.path.realpath(folder)))
            self.assertRegex(root.name, r'^r4d5-.+\.noindex$')
            self.assertEqual(root.stat().st_mode & 0o777, 0o700)


class RestoreTests(unittest.TestCase):
    def test_changed_files_return_to_their_first_form(self):
        with tempfile.TemporaryDirectory() as folder:
            path, link, made = (Path(folder) / name for name in ('file', 'link', 'made'))
            path.write_text('first')
            path.chmod(0o640)
            link.symlink_to('file')
            os.utime(path, ns=(5, 6))
            forms = [(one, checker.held_form(one)) for one in (path, link, made)]

            def seen(): return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mode, path.stat().st_mtime_ns, os.readlink(link), made.exists()
            before = seen()

            def closed(): path.write_text('second'); path.chmod(0)

            def linked(): path.unlink(); path.symlink_to('other'); link.unlink(); link.write_text('x')
            for act in (closed, linked, path.unlink, link.unlink, lambda: made.write_text('x')):
                act()
                for one, form in forms: checker.put_back(one, form)
                self.assertEqual(seen(), before)


if __name__ == '__main__':
    unittest.main()
