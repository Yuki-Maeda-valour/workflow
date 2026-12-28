#!/usr/bin/env python3
"""check_loop_permission.py 自身の検査。わざと入れた差を必ず見つけることと、件数のずれ・子の失敗を合格にしないことを確かめる。

`check_loop_permission.py` が比較の前に同じプロセスで流す(単独では流さない)。Rust の実行ファイルは使わない。Rust の代わりに、
旧版の結果から作った「正しい Rust の結果」を使い、旧版の写しの 1 か所を変えるか、結果の 1 か所を変える。
"""
import concurrent.futures
import errno
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest import mock

subject = None

# 旧版の写しの 1 か所を変えた物: (説明, 元の字面, 変えた字面, 見つける場面の名前の始め)。元の字面は、旧版にちょうど 1 回だけ出る。
MUTANTS = (
    ('保護のフォルダ', '".husky", ', '', 'B-protected-'),
    ('保護のファイル', '".ripgreprc",', '', 'B-protected-'),
    ('worktrees の例外', 'and comps[i + 1] == "worktrees":', 'and comps[i + 1] == "worktree":', 'B-path-'),
    ('.config/git', 'if comp == ".config" and', 'if comp == ".confi" and', 'B-path-'),
    ('中にあるかの境目', 'path.startswith(root.rstrip("/") + "/")', 'path.startswith(root.rstrip("/"))', 'B-path-'),
    ('状態ファイル', 'W_FILES = {".claude/grasp.md", ', 'W_FILES = {', 'B-tool-Write'),
    ('書き込み先のリンク', 'if is_protected(rel) and (link or not self.in_w(rel, mkdir=mkdir)):', 'if is_protected(rel) and not self.in_w(rel, mkdir=mkdir):', 'B-redirect-'),
    ('書き込み先の外', 'if not (inside(loc, self.wt) and inside(full, self.wt)):', 'if not inside(loc, self.wt):', 'B-redirect-'),
    ('/dev/null', 'if allow_devnull and (loc == "/dev/null" or full == "/dev/null"):', 'if allow_devnull and loc == "/dev/null":', 'B-redirect-'),
    ('削除の再帰', 'return ok and (not recursive or under_reviews)', 'return ok', 'B-recursive-rf-'),
    ('子孫の検査', '            self.check_recursive_descendants(loc, target_stat)', '            pass', 'B-recursive-rf-'),
    ('末尾の / のリンク', 'follows_final_link = recursive and path.endswith("/")', 'follows_final_link = False and path.endswith("/")', 'B-recursive-rf-'),
    ('worktree 自体の削除', 'if recursive and loc == self.wt:', 'if False:', 'B-recursive-rf-'),
    ('引用の中の $', 'if ch in "$`":\n                    raise other("引用符の中の $', 'if ch in "`":\n                    raise other("引用符の中の $', 'B-lex-'),
    ('引用の外の ~', 'if c == "~":', 'if False:', 'B-lex-'),
    ('コメント', 'if c == "#" and cur is None:', 'if c == "#":', 'B-lex-'),
    ('グロブの文字', 'any(c in "*?[" and not q', 'any(c in "*?" and not q', 'B-glob-'),
    ('空のコマンド', 'if not c["words"] and not c["assigns"]:', 'if not c["words"] and not c["assigns"] and not c["redirs"]:', 'B-lex-'),
    ('代入の名前', '"LC_ALL", "LANG", ', '"LC_ALL", "LANG", "PATH", ', 'B-assign-'),
    ('CDPATH の値', 'if name == "CDPATH" and value.text != "":', 'if False:', 'B-assign-'),
    ('短いオプションの始め', 'for start in range(2, len(text)):', 'for start in range(3, len(text)):', 'B-path-'),
    ('-- の後ろ', '        if options and text == "--":\n            options = False\n', '        if options and text == "--":\n', 'B-path-'),
    ('ファイル操作のオプション', '"cp": "frRpv"', '"cp": "frRpva"', 'B-file-'),
    ('sed の番地', 'elif i < n and script[i] == "$":\n        i += 1\n    elif i + 1', 'elif i + 1', 'B-sed-'),
    ('sed の区切り', 'if delim.isalnum() or delim.isspace()', 'if delim.isspace()', 'B-sed-'),
    ('sed の印', 'r"[0-9gIp]*"', 'r"[0-9gIpe]*"', 'B-sed-'),
    ('find の動作', '"-fprintf", "-fls"', '"-fprintf"', 'B-find-'),
    ('awk の式', '"{print}", "{ print }"', '"{print}", "{print $1}", "{ print }"', 'B-awk-'),
    ('許可の前方一致', 'words[:len(rw)] == rw', 'words[:1] == rw[:1]', 'B-allow-'),
    ('許可の完全一致', 'if kind == "exact" and words == rw:', 'if kind == "exact" and words[:len(rw)] == rw:', 'B-allow-'),
    ('cd の行き先', 'return text.startswith("-") or "~" in text', 'return text.startswith("-")', 'B-cd-'),
    ('cd の後ろの区切り', 'if op in ("||", ";"):', 'if op in ("||",):', 'B-cd-'),
    ('2 つの理由の長さ', 'd.reason[:240]', 'd.reason[:241]', 'B-cd-'),
    ('予約語', '"esac", "in", "function", "coproc",', '"esac", "in", "function",', 'B-move-'),
    ('移動', 'target in ("pushd", "popd")', 'target in ("pushd",)', 'B-move-'),
    ('env', 'if name == "env":', 'if name == "envx":', 'B-wrapper-'),
    ('bash -c の中', 'if bash_script_mentions_sensitive_tool(words[index + 1]):', 'if False:', 'B-wrapper-'),
    ('Read の範囲', 'if not inside(full, ctx.pr):', 'if not inside(full, ctx.pr) and not inside(full, ctx.wt):', 'B-tool-Read'),
    ('sandbox の印', 'if disable_sandbox:', 'if False:', 'B-sandbox-'),
    ('理由の文', '"入力の JSON が読めない"', '"入力の JSON を読めない"', 'B-json-'),
    ('記録の対象の長さ', '(subject or "")[:500]', '(subject or "")[:501]', 'B-'),
    ('記録の欄', '"cwd": (inp or {}).get("cwd")', '"cwd": (inp or {}).get("tool_name")', 'B-allow-'),
    ('拒否の種類の優先', 'if nonwrite:', 'if nonwrite and not ctx.protected_hits:', 'B-mix-'),
)


def reply(kind, **changes):
    """1 件の結果の形。"""
    base = {'exit': 0, 'stdout': '', 'stderr': '', 'record': '7b7d0a', 'boundary': None, 'crash': None, 'lines': []}
    if kind in ('allow', 'deny'):
        base['stdout'] = subject.response(kind, '理由' if kind == 'deny' else None).hex()
    elif kind == 'crash':
        base |= {'exit': 1, 'record': None, 'crash': 'TypeError'}
    else:
        base |= {'exit': 99, 'record': None, 'boundary': kind}
    return base | changes


def correct(old):
    return {'id': old.get('id'), **subject.expected_reply(old)}


class Requirements(unittest.TestCase):
    def test_other_interpreters_and_root_are_refused(self):
        subject.python_requirements(version=(3, 10, 11), implementation='cpython', euid=1000)
        for changes in ({'version': (3, 10, 12)}, {'version': (3, 13, 0)}, {'implementation': 'pypy'}, {'euid': 0}):
            with self.subTest(changes=changes), self.assertRaises(RuntimeError):
                subject.python_requirements(**{'version': (3, 10, 11), 'implementation': 'cpython', 'euid': 1000, **changes})

    def test_a_changed_legacy_file_is_refused(self):
        subject.legacy_requirements()
        with self.assertRaises(RuntimeError):
            subject.legacy_requirements(subject.GUARD)

    def test_the_fixture_must_be_an_absolute_executable(self):
        for path in ('native', str(subject.HERE), str(subject.LEGACY) + '.none', str(subject.HERE / 'README.md')):
            with self.subTest(path=path), self.assertRaises(RuntimeError):
                subject.fixture_path(path)

    def test_the_deadline_stops_the_comparison(self):
        with mock.patch.object(subject, 'DEADLINE', 1.0), self.assertRaises(subject.Mismatch):
            subject.remaining()


class Classification(unittest.TestCase):
    def test_every_kind_of_difference_is_counted_in_its_own_category(self):
        names = subject.CATEGORIES
        table = (('deny', 'allow', names[0]), ('crash', 'allow', names[1]), ('allow', 'deny', names[2]), ('git', 'allow', names[3]), ('git', 'deny', names[3]), ('git', 'gh', names[3]), ('allow', 'git', names[3]), ('deny', 'environment', names[3]))
        for old, new, wanted in table:
            with self.subTest(old=old, new=new):
                self.assertEqual(subject.category(reply(old), reply(new)), wanted)
        self.assertEqual(subject.category(reply('crash'), reply('deny')), names[4])

    def test_correct_replies_have_no_difference(self):
        for kind in ('allow', 'deny', 'crash', *subject.BOUNDARIES):
            self.assertIsNone(subject.category(reply(kind), correct(reply(kind))), kind)

    def test_every_field_is_compared(self):
        for kind in ('allow', 'deny', 'crash', 'git'):
            good = correct(reply(kind))
            for field, value in (('exit', 5), ('stdout', good['stdout'] + '20'), ('stderr', good['stderr'] + '20'), ('record', '7b7d20')):
                with self.subTest(kind=kind, field=field):
                    self.assertIsNotNone(subject.category(reply(kind), {**good, field: value}))

    def test_missing_records_are_counted(self):
        for side in (0, 1):
            tally = subject.Tally()
            pair = [reply('allow'), reply('allow')]
            pair[side] = {**pair[side], 'record': None}
            tally.check('B', {'id': 'x'}, *pair)
            self.assertEqual(tally.unrecorded, ['x'])
        both = subject.Tally()
        both.check('B', {'id': 'x'}, reply('allow', record=None), reply('allow', record=None))
        self.assertEqual(both.total, 1)
        free = subject.Tally()
        for kind in ('crash', 'git'):
            free.check('B', {'id': kind}, reply(kind), correct(reply(kind)))
        self.assertEqual(free.total, 0)

    def test_permissive_differences_are_reported_first(self):
        tally = subject.Tally()
        for name, old, new in (('other', reply('deny'), reply('deny', exit=1)), ('strict', reply('allow'), reply('deny')), ('crashed', reply('crash'), reply('allow')), ('loose', reply('deny'), reply('allow'))):
            tally.check('B', {'id': name}, old, new)
        out = io.StringIO()
        tally.report(out)
        at = [out.getvalue().index(f': {name}\n') for name in ('loose', 'crashed', 'strict', 'other')]
        self.assertEqual(at, sorted(at))
        self.assertEqual([len(tally.found[name]) for name in subject.CATEGORIES], [1, 1, 1, 0, 1])

    def test_protected_check_and_interrupt_differences_are_found(self):
        base = {'exit': 0, 'stdout': '', 'stderr': '', 'record': None}
        for field, value, wanted in (('exit', 1, 0), ('exit', 2, 4), ('stdout', '20', 4), ('stderr', '20', 4), ('record', '20', 4)):
            tally = subject.Tally()
            subject.compare_protected(tally, {'id': 'x'}, base, {**base, field: value})
            self.assertEqual(len(tally.found[subject.CATEGORIES[wanted]]), 1, field)
        tally = subject.Tally()
        subject.compare_protected(tally, {'id': 'x'}, base, dict(base))
        old = {'exit': -2, 'stdout': '', 'stderr': (b'x\n' + subject.READING_LINE + b'\nKeyboardInterrupt\n').hex(), 'record': None}
        subject.compare_interrupt(tally, {'id': 'x'}, old, {**old, 'stderr': b'KeyboardInterrupt\n'.hex()}, False)
        self.assertEqual(tally.total, 0)
        for field, value in (('exit', 130), ('stdout', '20'), ('stderr', ''), ('record', '20')):
            tally = subject.Tally()
            subject.compare_interrupt(tally, {'id': 'x'}, old, {**old, field: value}, False)
            self.assertEqual(tally.total, 1, field)

    def test_an_interrupt_before_the_target_reads_is_refused(self):
        good = {'exit': -2, 'stdout': '', 'stderr': (subject.READING_LINE + b'\nKeyboardInterrupt\n').hex(), 'record': None}
        helper = {**good, 'stderr': b'  File "/x/launch.py", line 1, in <module>\nKeyboardInterrupt\n'.hex()}
        early = {**good, 'stderr': b'  File "/x/loop-permission.py", line 1\n    import json\nKeyboardInterrupt\n'.hex()}
        subject.compare_interrupt(subject.Tally(), {'id': 'x'}, good, good, False)
        for old, new, words in ((helper, helper, '補助の段階'), (helper, good, '補助の段階'), (good, helper, '補助の段階'), (early, good, '読む前')):
            with self.assertRaisesRegex(subject.Mismatch, words):
                subject.compare_interrupt(subject.Tally(), {'id': 'x'}, old, new, False)

    def test_a_closed_stream_never_hides_an_allow(self):
        tally = subject.Tally()
        self.assertEqual(subject.check_closed(tally, {'id': 'x'}, None, reply('allow')), 0)
        self.assertEqual(subject.check_closed(tally, {'id': 'x'}, reply('allow'), reply('allow')), 1)
        self.assertEqual(tally.total, 0)
        subject.check_closed(tally, {'id': 'x'}, {**reply('deny'), 'exit': 1, 'stdout': ''}, reply('allow'))
        subject.check_closed(tally, {'id': 'x'}, {**reply('deny'), 'stdout': ''}, reply('allow'))
        self.assertEqual([len(tally.found[name]) for name in subject.CATEGORIES[:2]], [1, 1])

    def test_wrong_record_times_are_refused(self):
        case = {'id': 'x'}
        good = {**reply('allow'), 'time': '1970-01-01T09:00:10+0900', 'window': (5, 15)}
        subject.compare_single(subject.Tally(), case, good, dict(good))
        for moment in ('1970-01-01T09:00:30+0900', '1970-01-01T09:00:10+0000'):
            with self.subTest(moment=moment), self.assertRaises(subject.Mismatch):
                subject.compare_single(subject.Tally(), case, good, {**good, 'time': moment})
        tally = subject.Tally()
        subject.compare_single(tally, case, good, {**good, 'time': '1970-01-01T00:00:10+0000'})
        self.assertEqual(tally.total, 1)
        with self.assertRaises(subject.Mismatch):
            subject.split_time(b'{"time": "1970-01-01 00:00:00", "x"'.hex())


class Counts(unittest.TestCase):
    def test_shifted_counts_are_refused(self):
        with mock.patch.dict(subject.EXPECTED, {'X': {'allow': 2, 'deny': 1}}):
            subject.check_expected('X', {'allow': 2, 'deny': 1})
            for value in ({'allow': 1, 'deny': 1}, {'allow': 2}, {'allow': 1, 'deny': 2}, {}):
                with self.subTest(value=value), self.assertRaises(subject.Mismatch):
                    subject.check_expected('X', value)
        with self.assertRaises(subject.Mismatch):
            subject.check_expected('知らない組', {})

    def test_every_refusal_line_must_be_reached(self):
        source = subject.LEGACY.read_text(encoding='utf-8')
        sites = subject.raise_sites(source)
        lines = source.split('\n')
        unreachable = {number for number in sites if lines[number - 1].strip() in subject.UNREACHABLE}
        self.assertEqual(len(unreachable), len(subject.UNREACHABLE))
        self.assertEqual(subject.check_raises(sites - unreachable, source), len(sites) - len(unreachable))
        for reached in (sites, sites - unreachable - {max(sites)}, set()):
            with self.assertRaises(subject.Mismatch):
                subject.check_raises(reached, source)

    def test_missing_or_reordered_replies_are_refused(self):
        rows = [{'id': 'a'}, {'id': 'b'}]
        line = lambda name: json.dumps({'id': name}).encode() + b'\n'
        self.assertEqual(len(subject.replies(rows, line('a') + line('b'))), 2)
        for text in (line('a'), line('b') + line('a'), line('a') + line('b') + line('b'), b''):
            with self.assertRaises(subject.Mismatch):
                subject.replies(rows, text)


class Scenes(unittest.TestCase):
    """使い捨ての場面を作って、比較の全体を流す検査。"""

    @classmethod
    def setUpClass(cls):
        cls.scene = subject.Scene()
        cls.world = cls.scene.__enter__()
        cls.cases = subject.fixed_cases.cases(cls.world)

    @classmethod
    def tearDownClass(cls):
        cls.scene.__exit__(None, None, None)

    def native(self, rows):
        """正しい Rust の代わり。"""
        return [correct(old) for old in subject.legacy_batch(rows, self.world.start)]

    def some(self, prefix):
        return [case for case in self.cases if case['id'].startswith(prefix)]

    def test_every_mutation_of_the_legacy_copy_is_found(self):
        self.assertGreaterEqual(len(MUTANTS), 40)
        source = subject.LEGACY.read_text(encoding='utf-8')
        folder = self.world.base / 'mutants'
        folder.mkdir()
        selected = {}
        for prefix in {item[3] for item in MUTANTS}:
            cases = self.some(prefix) if prefix != 'B-' else self.some('B-subject-') + self.some('B-crash-subject-')
            old, new = subject.Batches(self.world, native=self.native)(cases)
            tally = subject.Tally()
            for case, one, two in zip(cases, old, new):
                tally.check('B', case, one, two)
            self.assertEqual(tally.total, 0, prefix)
            selected[prefix] = cases, new

        def missed(item):
            index, (name, before, after, prefix) = item
            if source.count(before) != 1:
                return f'{name}: 元の字面が {source.count(before)} 回出る'
            path = folder / f'{index}.py'
            path.write_text(source.replace(before, after), encoding='utf-8')
            cases, new = selected[prefix]
            rows = [subject.row(case, f'{self.world.logs}/m{index}-{at}') for at, case in enumerate(cases)]
            old = subject.legacy_batch(rows, self.world.start, path)
            return None if any(subject.category(one, two) for one, two in zip(old, new)) else f'{name}: 見つからない'
        with concurrent.futures.ThreadPoolExecutor(subject.WORKERS) as pool:
            found = [text for text in pool.map(missed, enumerate(MUTANTS)) if text]
        self.assertEqual(found, [])

    def test_a_single_changed_reply_is_found(self):
        cases = self.some('B-allow-')
        for change, wanted in (({'stdout': subject.response('allow').hex()}, 0), ({'record': None}, 4)):
            def native(rows):
                out = self.native(rows)
                for item in out:
                    if item['id'] == 'B-allow-3':
                        item.update(change)
                return out
            old, new = subject.Batches(self.world, native=native)(cases)
            tally = subject.Tally()
            for case, one, two in zip(cases, old, new):
                tally.check('B', case, one, two)
            self.assertEqual([len(tally.found[name]) for name in subject.CATEGORIES], [int(at == wanted) for at in range(5)])

    def test_results_that_depend_on_the_order_are_found(self):
        cases = self.some('B-allow-')

        def native(rows):
            out = self.native(rows)
            out[0] = {**out[0], 'stderr': '20'}
            return out
        for function, fails in ((self.native, False), (native, True)):
            batches = subject.Batches(self.world, native=function)
            old, new = batches(cases)
            if fails:
                with self.assertRaises(subject.Mismatch):
                    subject.shuffled(batches, cases, old, new)
            else:
                self.assertEqual(subject.shuffled(batches, cases, old, new), len(cases))

    def test_a_record_that_differs_from_the_file_is_refused(self):
        rows = [subject.row(self.some('B-allow-')[0], f'{self.world.logs}/copy')]
        good = {'id': rows[0]['id'], 'exit': 0, 'stdout': '', 'stderr': '', 'record': '61', 'boundary': None}
        for written, passes in ((b'a', True), (b'b', False), (None, False)):
            def run(*_, **__):
                if written is not None:
                    Path(f'{self.world.logs}/copy').write_bytes(written)
                return subject.run_command(['printf', '%s\\n', json.dumps(good)], cwd='/')
            with mock.patch.object(subject, 'run', run):
                if passes:
                    self.assertEqual(subject.rust_batch(rows, self.world.start), [good])
                else:
                    with self.assertRaises(subject.Mismatch):
                        subject.rust_batch(rows, self.world.start)

    def test_failures_of_the_children_are_refused(self):
        rows = [subject.row(self.cases[0], f'{self.world.logs}/failed')]
        for command in (['false'], ['sh', '-c', 'echo x >&2'], ['true']):
            real = subject.run_command
            with mock.patch.object(subject, 'run', lambda *_, **__: real(command, cwd='/')):
                for function in (subject.legacy_batch, subject.rust_batch):
                    with self.assertRaises(subject.Mismatch):
                        function(rows, self.world.start)

    def test_boundary_scenes_never_start_a_tool(self):
        tools = self.world.base / 'tools'
        tools.mkdir()
        mark = self.world.base / 'started'
        for name in ('git', 'gh', 'python3'):
            (tools / name).write_text(f'#!/bin/sh\necho x >> {mark}\n', encoding='utf-8')
            os.chmod(tools / name, 0o755)
        cases = [{**case, 'env': {**case['env'], 'PATH': str(tools)}} for case in self.some('B-boundary-') + self.some('B-held-')]
        old, _ = subject.Batches(self.world, native=self.native)(cases)
        kinds = {item['boundary'] for item in old if item['boundary']}
        self.assertEqual(kinds, set(subject.BOUNDARIES))
        self.assertFalse(mark.exists())

    def test_the_random_scenes_are_fixed_by_the_seed(self):
        make = subject.random_cases.generate
        self.assertEqual(make(self.world, 1, 200), make(self.world, 1, 200))
        self.assertNotEqual(make(self.world, 1, 200), make(self.world, 2, 200))
        self.assertNotEqual([case['stdin'] for case in make(self.world, 1, 200)], [case['stdin'] for case in make(self.world, 1, 200, 200)])

    def test_the_wait_ends_only_when_the_target_reads(self):
        """補助のまま・読まない・読み残す・先に終わる相手では待ちが通らず、読んで待つ相手だけで通る(見る方法の 2 つとも)。"""
        reads, sleeps = 'import os; os.read(0, 9); os.read(0, 9)', 'import time; time.sleep(60)'
        methods = (True, False) if sys.platform == 'linux' else (False,)
        for proc in methods:
            for source, lead, other, words in ((reads, b'x', False, None), ('import os; os.read(0, 9)', b'', False, None), (reads, b'x', True, '進まない'), (sleeps, b'x', False, '進まない'), ('pass', b'', False, '信号の前に終わった')):
                target = [sys.executable, '-I', '-c', source]
                read_end, write_end = os.pipe()
                with self.subTest(proc=proc, source=source, other=other), subprocess.Popen(target, stdin=read_end) as child:
                    try:
                        os.write(write_end, lead)
                        wait = lambda limit: subject.wait_reading(child, ['/x', 'y'] if other else target, read_end, 'x', limit=limit, proc=proc)
                        if words is None:
                            wait(60)
                            self.assertIsNone(child.poll())
                        else:
                            with self.assertRaisesRegex(subject.Mismatch, words):
                                wait(60 if source == 'pass' else 1)
                    finally:
                        child.kill()
                        os.close(read_end)
                        os.close(write_end)

    def test_a_signal_sent_without_the_wait_is_refused(self):
        launcher, case = subject.Launcher(self.world), {'id': 'x', 'env': {}, 'stdin': b''}
        good = subject.interrupted(launcher, 'legacy', case, b'{', False)
        subject.compare_interrupt(subject.Tally(), case, good, good, False)

        # 補助が指定の JSON を開いて待つようにするため、名前つきのパイプに替える。
        spec = launcher.spec

        def blocked(*args, **options):
            command, log = spec(*args, **options)
            os.unlink(command[-1])
            os.mkfifo(command[-1])
            nonlocal pipe
            pipe = Path(command[-1])
            return command, log
        pipe = None
        launcher.spec = blocked

        def opened(child, target, read_end, name):
            # 書く側を開けた時は、補助が読む側を開いている。閉じないまま信号を送るので、補助は `exec` へ進めない。
            limit = time.monotonic() + 60
            while not held:
                try:
                    held.append(os.open(pipe, os.O_WRONLY | os.O_NONBLOCK))
                except OSError as error:
                    if error.errno != errno.ENXIO or time.monotonic() > limit:
                        raise
                    time.sleep(0.01)
        held = []
        try:
            with mock.patch.object(subject, 'wait_reading', opened):
                early = subject.interrupted(launcher, 'legacy', case, b'', False)
        finally:
            for fd in held:
                os.close(fd)
        with self.assertRaisesRegex(subject.Mismatch, '補助の段階'):
            subject.compare_interrupt(subject.Tally(), case, early, early, False)

    def test_a_changed_world_is_seen(self):
        before = subject.scene.snapshot(self.world.wt)
        self.assertEqual(before, subject.scene.snapshot(self.world.wt))
        path = self.world.wt / 'sub/x.txt'
        for change, undo in ((lambda: path.write_text('y'), lambda: path.write_text('x')), (lambda: os.chmod(path, 0o600), lambda: os.chmod(path, 0o664)), (lambda: (self.world.wt / 'new').mkdir(), lambda: (self.world.wt / 'new').rmdir())):
            mode = path.stat().st_mode
            change()
            self.assertNotEqual(before, subject.scene.snapshot(self.world.wt))
            undo()
            os.chmod(path, mode)
        self.assertEqual(before, subject.scene.snapshot(self.world.wt))

    def test_changed_record_files_are_found(self):
        def native(change):
            def make(rows):
                out = [correct(old) for old in subject.legacy_batch(rows, self.world.start, keep=True)]
                for item, answer in zip(rows, out):
                    # 書かれたかは、場面の表と照らす印だけにする。
                    writes = {name: writes for name, _, _, writes in subject.record_specs()}[item['id'].removeprefix('B-record-').rpartition('-')[0]]
                    answer['record'] = '61' if writes else None
                change(self.world.base / 'records')
                return out
            return make

        def clean():
            root = self.world.base / 'records'
            for path in root.glob('*/*/d'):
                os.chmod(path, 0o700)
            subject.shutil.rmtree(root)
        changes = ((lambda root: None, 0), (lambda root: (root / 'new-allow/new/log').write_bytes(b'x'), 1), (lambda root: os.chmod(root / 'new-allow/new/log', 0o644), 1), (lambda root: (root / 'size-over-deny/new/extra').mkdir(), 1),
                   (lambda root: (root / 'link-allow/new/file').write_bytes(b'x'), 1))
        for change, wanted in changes:
            tally = subject.Tally()
            subject.group_e(tally, self.world, native=native(change))
            clean()
            self.assertEqual(tally.total, wanted)

    def test_wrong_old_test_results_are_found(self):
        good = {'id': 'A-0', 'test': 't', 'input': {'tool_name': 'Bash', 'cwd': '/x'}, 'boundary': None}
        for legacy in (['allow', None, '', 'echo a'], ['deny', 'other', '理由', 'x'], ['deny', 'protected', '理由', 'x']):
            item = {**good, 'legacy': legacy}
            old, new = subject.old_test_replies(item, correct)
            self.assertIsNone(subject.category(old, new))
            for changed in (['allow', None, '', 'echo b'], ['deny', 'other', '理由2', 'x']):
                other, _ = subject.old_test_replies({**good, 'legacy': changed}, correct)
                self.assertIsNotNone(subject.category(other, new))
