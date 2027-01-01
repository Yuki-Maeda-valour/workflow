#!/usr/bin/env python3
"""`check_d3.py` と `check_d3_mutations.py` の部品の自己検査(製品を起動しない)。"""
import contextlib
import io
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest import mock

import check_d3 as D3
import check_d3_mutations as MUTATIONS

ROOT = Path(__file__).resolve().parents[2]


class ProductForm(unittest.TestCase):
    def test_missing_product_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            plain = Path(folder) / 'plain'
            plain.write_text('x')
            for value in (None, '', 'relative/path', str(Path(folder) / 'none'), str(plain), folder):
                environ = {} if value is None else {D3.PRODUCT_VARIABLE: value}
                with self.subTest(value=value), self.assertRaises(ValueError):
                    D3.product_path(environ)
            plain.chmod(0o755)
            self.assertEqual(D3.product_path({D3.PRODUCT_VARIABLE: str(plain)}), plain)

    def test_artifact_follows_the_entry(self):
        rows = {('Linux', 'x86_64'): 'linux-x86_64', ('Linux', 'aarch64'): 'linux-arm64', ('Darwin', 'x86_64'): 'macos-universal',
                ('Darwin', 'arm64'): 'macos-universal'}
        for (system, machine), name in rows.items():
            self.assertEqual(D3.artifact(system, machine), f'{name}/dev-workflow')
        with self.assertRaises(ValueError):
            D3.artifact('Linux', 'riscv64')

    def test_install_rebuilds_the_checksums_the_entry_accepts(self):
        with tempfile.TemporaryDirectory() as folder:
            product = Path(folder) / 'product'
            product.write_bytes(b'#!/bin/sh\n')
            target = Path(folder) / 'copy'
            D3.install(ROOT / 'plugins/dev-workflow', target, product)
            bundle = target / 'bin/dev-workflow'
            lines = (bundle / 'SHA256SUMS').read_text().splitlines()
            self.assertEqual([line[66:] for line in lines], list(D3.ARTIFACTS))
            self.assertEqual((bundle / 'SHA256SUMS').stat().st_size, 278)
            self.assertEqual({line[66:]: line[:64] for line in lines}, {name: D3.sha256(bundle / name) for name in D3.ARTIFACTS})
            self.assertEqual((bundle / D3.artifact()).read_bytes(), b'#!/bin/sh\n')
            self.assertEqual(stat.S_IMODE((bundle / D3.artifact()).stat().st_mode), 0o755)


class Masks(unittest.TestCase):
    def test_only_random_parts_are_masked(self):
        value = b'/s/dev-workflow/guard-Ab1234/.work-Zz9999/x /t/tmp.0123456789/i /o/.diff-snapshot.abcdef/o config-stream-3-77'
        self.assertEqual(D3.mask(value), b'/s/dev-workflow/guard-<six>/.work-<random>/x /t/tmp.<random>/i '
                                         b'/o/.diff-snapshot.<random>/o config-stream-3-<pid>')
        for same in (b'/s/guard-Ab1234', b'/s/dev-workflow/guard-Ab12345', b'/t/tmp.ab', b'GIT_DIR=/r/.git'):
            self.assertEqual(D3.mask(same), same)

    def test_generated_line_is_checked_before_masking(self):
        now = D3.datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        self.assertEqual(D3.generated(f'- 生成日時: {now}\nx\n'.encode()), '- 生成日時: <time>\nx\n'.encode())
        for text in ('2001-01-01 00:00:00', now + ' x', ''):
            with self.subTest(text=text), self.assertRaises(D3.Mismatch):
                D3.generated(f'- 生成日時: {text}\n'.encode())

    def test_script_name_prefix_is_the_only_part_dropped(self):
        self.assertEqual(D3.SELF.sub(rb'\1', b'/a b/c/diff-snapshot.sh: line 3: x\n/a/other.sh: line 3\n'),
                         b'diff-snapshot.sh: line 3: x\n/a/other.sh: line 3\n')

    def test_directory_messages_are_the_only_lines_dropped(self):
        gone = b'shell-init: error retrieving current directory: getcwd: x\nsh: 0: getcwd() failed: y\n'
        self.assertEqual(D3.own_lines(gone + b'ERROR [x] y\n'), [b'ERROR [x] y\n'])


class Gather(unittest.TestCase):
    def make(self, **values):
        d = object.__new__(D3.D3)
        vars(d).update(problems=[], bash=D3.BASELINE_BASH, **values)
        return d

    def test_every_difference_is_kept_and_fails_the_group(self):
        d = self.make()
        d.settle()
        for text in ('一つ目', '二つ目'):
            with d.gather():
                raise D3.Mismatch(text)
        with self.assertRaisesRegex(D3.Mismatch, '(?s)2 件.*一つ目.*二つ目'):
            d.settle()
        with self.assertRaises(KeyError), d.gather():
            raise KeyError('違いでない失敗は隠さない')

    def test_only_the_mac_variable_of_the_old_python_is_dropped_against_rust(self):
        row = {'環境': [b'A=1', b'__CF_USER_TEXT_ENCODING=0x1F5:0x0:0x0'], '起動した番号が親': True}
        run = D3.Run(0, b'', b'', 1, children=[row])
        for system, parent, old, kept in (('darwin', False, True, 1), ('darwin', False, False, 2), ('darwin', True, True, 2), ('linux', False, True, 2)):
            with self.subTest(system=system, parent=parent, old=old), mock.patch.object(D3.sys, 'platform', system):
                self.assertEqual(len(self.make().children(run, parent, old=old)[0]['環境']), kept)

    def test_state_is_found_only_when_there_is_one(self):
        with tempfile.TemporaryDirectory() as folder:
            d = self.make(world=mock.Mock(base=Path(folder)))
            self.assertEqual(d.made_state(), '')
            for name, found in (('guard-other', ''), ('guard-Ab1234', 'guard-Ab1234'), ('guard-Cd5678', '')):
                (Path(folder) / 'xdg/dev-workflow' / name).mkdir(parents=True)
                self.assertEqual(d.made_state(), found)


class Parallel(unittest.TestCase):
    def test_shards_take_every_scene_exactly_once(self):
        for count in {1, *D3.SHARDS.values()}:
            taken = []
            for index in range(count):
                d = D3.D3.__new__(D3.D3)
                d.shard, d.unit = (index, count), 0
                taken += [unit for unit in range(37) if d.mine()]
            self.assertEqual(sorted(taken), list(range(37)))

    def run_parallel(self, outcomes, expected):
        """子の代わりに、決めた終了値と件数を返す物を流す。"""
        started = []

        class Child:
            def __init__(self, argv, **_):
                name, part = argv[argv.index('--only') + 1], argv[argv.index('--shard') + 1]
                started.append((name, part))
                self.returncode, count = outcomes.get((name, part), (3, 1))
                Path(argv[argv.index('--counts') + 1]).write_text(D3.json.dumps({name: count}))

            def poll(self):
                return self.returncode
        out = io.StringIO()
        with tempfile.NamedTemporaryFile() as product, mock.patch.object(D3.subprocess, 'Popen', Child), \
                mock.patch.object(D3, 'EXPECTED', expected), contextlib.redirect_stdout(out):
            try:
                result = D3.parallel(3, Path(product.name), D3.sha256(product.name))
            except D3.Mismatch as error:
                result = str(error)
        return result, started, out.getvalue()

    def test_every_part_runs_even_after_a_failure(self):
        whole = {name: D3.SHARDS.get(name, 1) for name in D3.GROUPS}
        parts = {(name, f'{index}/{count}') for name, count in whole.items() for index in range(count)}
        result, started, out = self.run_parallel({}, whole)
        self.assertEqual((result, set(started), len(started)), (0, parts, len(parts)))
        self.assertIn('D3: 合格\n', out)
        for code in (0, 1, -9):     # 絞った子は 3 で終わる。0 も合格にしない
            with self.subTest(code=code):
                result, started, out = self.run_parallel({('e1', '0/2'): (code, 1)}, whole)
                self.assertIn('落ちた組: e1 1/2', result)
                self.assertEqual(set(started), parts)
                self.assertNotIn('D3: 合格', out)
        result, _, out = self.run_parallel({('e3', '1/4'): (3, 2)}, whole)
        self.assertIn('件数が決めた数と違う', result)
        self.assertNotIn('D3: 合格', out)

    def test_parallel_refuses_narrowing(self):
        for argv in (['--parallel', '--only', 'e1'], ['--parallel', '--shard', '0/2'], ['--parallel', '--jobs', '0'],
                     ['--shard', '0/2'], ['--only', 'e2', '--shard', '0/2'], ['--only', 'e1', '--shard', '2/2']):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                D3.main(argv)


class Tables(unittest.TestCase):
    def test_scenes_cover_every_command_with_success_and_stop(self):
        scenes = D3.scenes()
        self.assertEqual(len({s.name for s in scenes}), len(scenes))
        codes = {}
        for scene in scenes:
            codes.setdefault(scene.command, set()).add(scene.code)
        self.assertEqual(codes['implement-guard'], {0, 2, 30, 31, 32, 33, 34})
        self.assertEqual(codes['diff-snapshot'], {0, 2, 4, 20, 22})

    def test_counts_follow_the_tables(self):
        scenes = D3.scenes()
        self.assertEqual(D3.EXPECTED['e1'], len(scenes) * 2)
        self.assertEqual(D3.EXPECTED['e2'], sum(not s.entry_only for s in scenes) + 2 * len(D3.GONE))
        self.assertEqual(D3.EXPECTED['e3'], 10 * len(D3.CLOSED) * 3 + 2 * (len(D3.CLOSED) - 1) + 1
                         + sum(not s.entry_only for s in scenes) - 9 + 3 * 2 * 4)
        self.assertEqual(D3.EXPECTED['yaml'], len(D3.PROFILES))
        self.assertEqual(list(D3.EXPECTED), list(D3.GROUPS))
        self.assertEqual(len(D3.CLOSED), 7)

    def test_the_old_names_are_the_names_the_entry_uses_now(self):
        text = (ROOT / 'plugins/dev-workflow' / MUTATIONS.LAUNCH).read_text()
        used = set(D3.re.findall(r'\bdwl_([a-z_]+)=', text)) | set(D3.re.findall(r'for dwl_([a-z_]+) in', text))
        self.assertEqual(used, set(D3.ENTRY_NAMES))
        self.assertEqual(set(D3.re.findall(r'^dwl_([a-z_]+)\(\)', text, D3.re.M)), set(D3.ENTRY_FUNCTIONS))


class Partial(unittest.TestCase):
    """一部だけの実行と、件数の違いを、合格にしない。"""

    def run_main(self, argv, counts, groups=None):
        class Fake(D3.D3):
            def __init__(self, *_):
                self.groups, self.problems, self.bash = {}, [], D3.BASELINE_BASH

        def group(name):
            return lambda d: d.groups.update({name: counts[name]}) if counts[name] else None
        out, err = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(D3, 'D3', Fake), \
                mock.patch.object(D3, 'GROUPS', {name: group(name) for name in D3.GROUPS}), \
                mock.patch.object(D3, 'product_path', lambda: Path('/bin/sh')), \
                mock.patch.object(Path, 'home', lambda: Path(folder)), \
                mock.patch.dict(os.environ), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            os.environ.pop(D3.ENGINE, None)
            return D3.main(argv), out.getvalue()

    def test_full_run_passes_only_with_the_fixed_counts(self):
        code, text = self.run_main([], D3.EXPECTED)
        self.assertEqual(code, 0)
        self.assertTrue(text.endswith('D3: 合格\n'))
        for name in D3.EXPECTED:
            for count in (0, D3.EXPECTED[name] - 1):
                with self.subTest(name=name, count=count), self.assertRaises(D3.Mismatch):
                    self.run_main([], {**D3.EXPECTED, name: count})

    def test_partial_runs_are_not_a_pass(self):
        for argv in (['--only', 'e1'], ['--plugin', '/none']):
            code, text = self.run_main(argv, D3.EXPECTED)
            self.assertEqual(code, 3)
            self.assertNotIn('D3: 合格', text)


class Mutations(unittest.TestCase):
    def test_every_anchor_is_found_in_the_current_source(self):
        for name, (path, change, group, _) in MUTATIONS.MUTATIONS.items():
            with self.subTest(name=name):
                source = ROOT / 'plugins/dev-workflow' / path if path == MUTATIONS.LAUNCH else ROOT / path
                before = source.read_text()
                self.assertNotEqual(change(before), before)
                self.assertIn(group, D3.GROUPS)
                with self.assertRaises(AssertionError):
                    change('')


if __name__ == '__main__':
    unittest.main()
