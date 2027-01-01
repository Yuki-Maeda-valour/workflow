"""R4P-2(#602)の比較器自身の検査。`check_loop_permission_git.py` が最初に流す(`subject` は比較器)。"""
import contextlib
import io
import json
import os
import subprocess
import sys
import types
import unittest

subject = None


def reply(behavior, *, started=(), **change):
    record = json.dumps({'decision': behavior, 'reason': 'x', 'kind': 'other'}).encode().hex()
    out = subject.base.response(behavior, 'x' if behavior == 'deny' else None).hex()
    return {'exit': 0, 'stdout': out, 'stderr': '', 'record': record, 'started': list(started), **change}


class ComparatorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scene = subject.Scene(subject.base.LEGACY)
        cls.world = cls.scene.__enter__()
        cls.addClassCleanup(cls.scene.__exit__)
        cls.legacy = subject.base.load_module(subject.base.LEGACY, 'r4p2_test_legacy')

    def compared(self, old, new):
        tally = subject.base.Tally()
        subject.compare(tally, 'G1', [{'id': 'x', 'env': {}, 'stdin': b''}], [old], [new])
        return {name for name, items in tally.found.items() if items}

    def cases(self, *commands, **env):
        out = subject.git_cases.Cases(self.world, self.legacy, 'T')
        for index, command in enumerate(commands):
            out.add(str(index), command, **env)
        return out.rows

    def test_each_kind_of_difference_is_found(self):
        kinds = subject.CATEGORIES
        self.assertEqual(self.compared(reply('deny'), reply('deny')), set())
        self.assertEqual(self.compared(reply('deny'), reply('allow')), {kinds[0]})
        self.assertEqual(self.compared(reply('deny', crash='ValueError'), reply('allow')), {kinds[1]})
        self.assertEqual(self.compared(reply('allow'), reply('deny')), {kinds[2]})
        self.assertEqual(self.compared(reply('deny'), reply('deny', stderr='00')), {kinds[-1]})

    def test_a_difference_in_started_tools_is_found(self):
        row = {'argv': ['61'], 'env': [['41', '31']], 'cwd': '/', 'stdin': [True, '0o20000']}
        for change in ([], [row, row], [{**row, 'argv': ['62']}], [{**row, 'env': [['41', '32']]}], [{**row, 'cwd': '/x'}], [{**row, 'stdin': [False, '0o20000']}]):
            self.assertEqual(self.compared(reply('allow', started=[row]), reply('allow', started=change)), {subject.CATEGORIES[-1]}, change)
        old, new = subject.started_difference([row], [{**row, 'env': [['41', '32']]}])
        self.assertEqual((old, new), ({'0-env': ['A=1']}, {'0-env': ['A=2']}))

    def test_the_legacy_side_really_starts_the_fake_tool(self):
        path = f'{self.world.bin / "fake"}:{self.world.env["PATH"]}'
        plan = json.dumps(subject.git_cases.answers()['both'])
        cases = self.cases('git add safe.txt', 'git status', PATH=path, FAKE_GIT_PLAN=plan)
        quiet = lambda rows, cwd: [{'id': row['id'], **{key: value for key, value in reply('allow').items() if key != 'started'}} for row in rows]
        old, new = subject.Batches(self.world, native=quiet)(cases)
        self.assertEqual([len(item['started']) for item in old], [2, 1])
        self.assertEqual([len(item['started']) for item in new], [0, 0])
        first = [bytes.fromhex(word).decode() for word in old[0]['started'][0]['argv']]
        self.assertEqual((first[:2], first[-4:]), (['-C', str(self.world.wt)], ['--stage', '-z', '--', 'safe.txt']))
        self.assertIn(['GIT_NO_LAZY_FETCH'.encode().hex(), b'1'.hex()], old[0]['started'][0]['env'])
        tally = subject.base.Tally()
        subject.compare(tally, 'T', cases, old, new)
        self.assertEqual(len([item for item in tally.found[subject.CATEGORIES[-1]] if '起動した git' in item[0]['id']]), 2)

    def test_the_fake_tool_follows_the_plan(self):
        log = self.world.base / 'fake-check'
        self.addCleanup(lambda: log.exists() and log.unlink())
        plan = {'index': {'out': b'a\0b'.hex(), 'exit': 3}, 'tree': {'kill': 'SIGTERM'}}
        run = lambda word: subprocess.run([str(self.world.bin / 'fake/git'), 'x', word], env={'FAKE_GIT_LOG': str(log), 'FAKE_GIT_PLAN': json.dumps(plan), 'B': '2'}, stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
        self.assertEqual([(done.returncode, done.stdout) for done in map(run, ('ls-files', 'ls-tree', 'status'))], [(3, b'a\0b'), (-15, b''), (0, b'')])
        rows = [json.loads(line) for line in log.read_text().splitlines()]
        self.assertEqual([bytes.fromhex(word) for word in rows[0]['argv']], [b'x', b'ls-files'])
        self.assertIn([b'B'.hex(), b'2'.hex()], rows[0]['env'])
        self.assertEqual((len(rows), rows[0]['stdin'][0], rows[0]['extra']), (3, True, []))

    def test_unreached_lines_are_reported(self):
        source = 'def check_git(x):\n    if x:\n        raise other("a")\n    raise other("b")\n\n\ndef elsewhere():\n    raise other("c")\n'
        self.assertEqual(subject.base.raise_sites(source, git=True), {3, 4})
        self.assertEqual(subject.base.raise_sites(source), {8})
        kept, subject.UNREACHABLE = subject.UNREACHABLE, {}
        self.addCleanup(setattr, subject, 'UNREACHABLE', kept)
        self.assertEqual(subject.check_raises({3, 4}, source), 2)
        with self.assertRaisesRegex(subject.Mismatch, '4: raise'):
            subject.check_raises({3}, source)
        subject.UNREACHABLE = {'raise other("b")': 'x'}
        self.assertEqual(subject.check_raises({3}, source), 1)
        with self.assertRaisesRegex(subject.Mismatch, '4: raise'):
            subject.check_raises({3, 4}, source)
        subject.UNREACHABLE = {'raise other("z")': 'x'}
        with self.assertRaisesRegex(subject.Mismatch, 'ちょうど 1 か所'):
            subject.check_raises({3, 4}, source)

    def test_the_held_text_must_be_the_same(self):
        legacy = types.SimpleNamespace(ENVIRONMENT_LOADER='a\n"b"\n')
        subject.held_text('x r##"a\n"b"\n"## y', legacy)
        for source in ('x r##"a\n"b"\n\n"## y', 'x', 'r##"a\n"b"\n"## r##""##'):
            with self.assertRaises(subject.Mismatch):
                subject.held_text(source, legacy)

    def test_names_are_not_repeated(self):
        cases = self.cases('git status', 'git status')
        cases[1]['id'] = cases[0]['id']
        with self.assertRaisesRegex(subject.Mismatch, '重なる'):
            subject.table_group(subject.base.Tally(), subject.Batches(self.world), self.world, 'T', cases)

    def test_random_cases_depend_only_on_the_seed(self):
        make = lambda seed, start=0: [case['stdin'] for case in subject.git_random.generate(self.world, self.legacy, seed, 200, start)]
        self.assertEqual(make(1), make(1))
        self.assertNotEqual(make(1), make(2))
        self.assertNotEqual(make(1), make(1, 200))

    def test_tables_cover_the_words_of_the_legacy(self):
        text = '\n'.join(json.loads(case['stdin'])['tool_input']['command'] for case in subject.git_cases.options(self.world, self.legacy))
        for word in (*self.legacy.GIT_READ_COMMANDS, *self.legacy.GIT_DIRECT_STATE_COMMANDS):
            self.assertIn(f'git {word} --stat', text)
        for word in (*self.legacy.SAFE_GIT_CONFIGS, *self.legacy.SAFE_GIT_GLOBALS):
            self.assertIn(word, text)

    def test_a_running_child_is_seen(self):
        with subprocess.Popen([sys.executable, '-I', '-S', '-c', 'input()'], stdin=subprocess.PIPE) as child:
            self.assertIn(child.pid, subject.children_of(os.getpid()))
            self.assertTrue(subject.alive(child.pid))
            child.communicate(b'\n', timeout=30)
        self.assertFalse(subject.alive(child.pid))

    def test_another_legacy_file_is_refused(self):
        other = self.world.pr / 'skills/ship-task/scripts/origin-repo.py'
        with self.assertRaisesRegex(RuntimeError, 'SHA-256'):
            subject.base.legacy_requirements(other)

    def test_partial_runs_do_not_mix(self):
        self.assertEqual(subject.settings(['--fixture', 'x']).chosen, set(subject.GROUPS))
        self.assertEqual(subject.settings(['--fixture', 'x', '--seed', '1']).chosen, {'G7'})
        self.assertEqual(subject.settings(['--fixture', 'x', '--groups', 'G1,G4']).chosen, {'G1', 'G4'})
        for extra in (['--count', '1'], ['--seed', '1', '--groups', 'G1'], ['--groups', 'G9'], ['--seed', '1', '--count', '0']):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                subject.settings(['--fixture', 'x', *extra])
