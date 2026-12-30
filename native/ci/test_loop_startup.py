"""R4L の比較器(`check_loop_startup.py`)の自己検査。

- `PureTests`: 本家 3.10.11・strace・プロセスの起動のどれも要らない部分(Stop の文の抜き出しと表・固定名への置き換え・そろえた単位への変換と
  `when=` の算出を固定の記録で確かめるもの・未実施の数え方・事例 0 件と欠けた事例で失敗すること)。`scripts/test_native_loop_startup.py` が `run-all.py` から流す。
- `CopyTests`: 旧スクリプトを書き換えたコピー(先頭の行で本家 3.10.11 を指す、実行できるファイル)を、Rust の側の `--fixture` に渡し、
  比較器が壊れたコピーを見つけることと、壊していないコピーで合格することを確かめる。本家 3.10.11・strace・プロセスの起動が要るので、
  `python3.10 -B -m unittest discover -s native/ci -p 'test_loop_startup.py'` と CI の `r4l` だけで流す。
  コピーは、テスト用の根の外の専用フォルダに `loop-startup.py` の名前で置き、行番号を変えずに書き換える(argparse の prog と呼出履歴の行が変わらないように)。
  比較器は、コピーの側の出力にだけ、旧版と同じ固定名の置き換え(コピーの実のパスと標準ライブラリのパス)を当てる。
  検査専用の差し込み(`DEV_WORKFLOW_R4L_TEST_HOOKS`)は、コピーの入口(`fixture`)が、Rust の example と同じ形で受ける。
"""
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check_loop_startup as check  # noqa: E402
import loop_startup_trace as trace  # noqa: E402

PYTHON = sys.executable
LEGACY_TEXT = check.LEGACY.read_text(encoding='utf-8')


class PureTests(unittest.TestCase):
    def test_stop_branches_are_extracted_from_the_old_script_by_the_condition_of_each_branch(self):
        found = check.stop_branches()
        # すべての `raise Stop(...)` が、少なくとも 1 つの枝を持ち、文は定数。
        lines = {int(key.split()[0][3:]) for key in found}
        self.assertEqual(len(lines), LEGACY_TEXT.count('raise Stop('))
        self.assertTrue(all(reason for reason in found.values()))
        self.assertEqual(found['LS:219 one'], 'not-toplevel: --repo が作業ツリーのトップでない')
        # `or` の各項・`any` の各キー・`for` の各名前・`except` の各型が、別の枝になる。
        for key in ('LS:126 not raw', 'LS:177 any:common', 'LS:214 all:refs', 'LS:251 for:last-verified.json', 'LS:174 except:RecursionError',
                    'LS:46 time.monotonic() > self.deadline'):
            self.assertIn(key, found)
        # 文が定数でなくなったら、抜き出せない(None)と数える。
        changed = LEGACY_TEXT.replace('raise Stop("起動前の管理パス検査が上限を超えた")', 'raise Stop(MESSAGE)')
        self.assertIn(None, check.stop_branches(changed).values())

    def make_counter(self, names, reasons=True):
        counter = check.Counter()
        text = '\n'.join(r for r in check.stop_branches().values() if r)
        for name in names:
            counter.add(name[0], True, name, '', text if reasons else '')
        return counter

    def test_the_stop_table_matches_the_extracted_branches_and_its_cases_exist_and_ran(self):
        names = [item['name'] for item in check.plan()]
        self.assertEqual(check.check_stop_table(self.make_counter(names), set(names)), [])
        table = dict(check.STOP_TABLE)
        # 表のキーと抜き出した枝の集合が一致する(どちらも欠けない)。
        self.assertEqual(set(table), set(check.stop_branches()))

    def test_the_stop_table_check_fails_for_an_added_branch_a_missing_case_and_an_unreached_statement(self):
        names = [item['name'] for item in check.plan()]
        counter = self.make_counter(names)
        # 表に無い枝を足したコピー: `or` に項を足す。
        added = LEGACY_TEXT.replace('if not raw or b"\\0" in raw or', 'if not raw or b"\\t" in raw or b"\\0" in raw or')
        self.assertNotEqual(added, LEGACY_TEXT)
        problems = check.check_stop_table(counter, set(names), source=added)
        self.assertTrue([p for p in problems if '表に無い枝' in p], problems)
        # `any` に定数を足したコピー・`for` に名前を足したコピーも同じ。
        for old, new in (('for key in ("input", "top", "repo_admin", "common")', 'for key in ("input", "top", "repo_admin", "common", "extra")'),
                         ('for name in ("meta", "base.json")', 'for name in ("meta", "base.json", "other")')):
            changed = LEGACY_TEXT.replace(old, new)
            self.assertNotEqual(changed, LEGACY_TEXT, old)
            self.assertTrue([p for p in check.check_stop_table(counter, set(names), source=changed) if '表に無い枝' in p], old)
        # 表だけにある枝(旧スクリプトから消えた)。
        removed = LEGACY_TEXT.replace(' or b"\\r" in raw', '')
        self.assertTrue([p for p in check.check_stop_table(counter, set(names), source=removed) if '旧スクリプトに無い枝' in p])
        # 表の事例が計画に無い・流れていない・旧版の出力に文が出ていない。
        key = 'LS:219 one'
        self.assertTrue([p for p in check.check_stop_table(counter, set(names), table=dict(check.STOP_TABLE, **{key: ['C:無い事例']})) if '計画に無い' in p])
        not_ran = self.make_counter([n for n in names if n != 'C:Stop: not-toplevel'])
        self.assertTrue([p for p in check.check_stop_table(not_ran, set(names)) if '流れていない' in p])
        silent = self.make_counter(names, reasons=False)
        self.assertTrue([p for p in check.check_stop_table(silent, set(names)) if '文が出ていない' in p])

    def test_the_cases_the_table_adds_are_in_the_plan_with_unique_names(self):
        names = [item['name'] for item in check.plan()]
        self.assertEqual(len(names), len(set(names)))
        for name in ('G:swap 親フォルダを検査中に差し替え', 'C:Stop: .git がリンク', 'B:bind: 期待が違う(top だけ)', 'H:config の include の先が FIFO', 'H:差し替え後の指定の先の config',
                     'L:loop.sh の取り出し ロックあり', 'L:loop.sh の取り出し 失敗'):
            self.assertIn(name, names)
        # 到達しない事例を残さない: 差し込みが辞書(木を作る前の固定)のまま捨てられる事例が無い。
        for item in check.plan():
            if item['letter'] == 'G':
                self.assertTrue(callable(item['case']['hooks']) or item['case']['hooks'].get('rules'), item['name'])

    def test_the_fixed_mac_list_equals_the_rule_applied_to_the_plan(self):
        names = [item['name'] for item in check.plan()]
        self.assertEqual(check.mac_rule_names(names), set(check.MAC_FIXED))
        self.assertTrue(check.MAC_FIXED)
        self.assertFalse(check.MAC_FIXED & {name for name in names if name.startswith(('A:', 'B:', 'D:', 'F:', 'G:', 'J:'))})

    def run_main(self, linux=True, keep=None, stub=None, fd_soft=1024):
        """比較器の `main` に、全事例を計画どおりに差し込んだ(流さない)実行をさせる。`keep` は計画に残す事例の条件、`stub` は 1 事例の代わり。"""
        items = [item for item in check.plan() if keep is None or keep(item)]
        reasons = '\n'.join(r for r in check.stop_branches().values() if r)

        def default(runner, counter, item):
            if check.mac_skip(item['name']):
                counter.skipped.append(item['name'])
            else:
                counter.add(item['letter'], True, item['name'], '', reasons)
        out = tempfile.TemporaryFile('w+')
        fixture = str(HERE / 'check_loop_startup.py')
        with mock.patch.object(check, 'requirements'), mock.patch.object(check, 'require_tools'), mock.patch.object(check, 'warm_bytecode'), mock.patch.object(check.os, 'access', return_value=True), \
                mock.patch.object(check, 'LINUX', linux), mock.patch.object(check, 'MATCH', []), mock.patch.object(check, 'plan', lambda lengths=None, blocked_lengths=None: items), \
                mock.patch.object(check, 'execute', stub or default), mock.patch.object(check, 'environment_facts', return_value=(fd_soft, 4096)), \
                mock.patch.object(check, 'solve_lengths', return_value=([(label, 1, 1) for label in check.SIZED_LABELS], 1)), \
                mock.patch.object(check, 'solve_blocked_lengths', return_value=check.BLOCKED_PLACEHOLDER), \
                mock.patch.object(sys, 'stdout', out):
            code = check.main(['--fixture', fixture, '--no-selftest'])
        out.seek(0)
        text = out.read()
        out.close()
        return code, text

    def test_the_whole_run_passes_when_every_case_runs_and_fails_when_a_letter_has_too_few_cases(self):
        code, text = self.run_main()
        self.assertEqual(code, 0, text)
        self.assertIn('RLIMIT_NOFILE', text)
        self.assertIn('比較器自身の検査は省いた', text)
        # 1 文字(D)の事例を全部空にすると、終了コード 1 と件数の失敗の行が出る。
        code, text = self.run_main(keep=lambda item: item['letter'] != 'D')
        self.assertEqual(code, 1)
        self.assertIn('D: 事例が少ない', text)
        # 事例が 1 件も無い(未知の文字だけ)と失敗。
        out = tempfile.TemporaryFile('w+')
        with mock.patch.object(check, 'requirements'), mock.patch.object(check, 'require_tools'), mock.patch.object(check, 'warm_bytecode'), mock.patch.object(check.os, 'access', return_value=True), \
                mock.patch.object(check, 'environment_facts', return_value=(1024, 4096)), mock.patch.object(sys, 'stdout', out):
            self.assertEqual(check.main(['--fixture', str(HERE / 'check_loop_startup.py'), '--only', 'Z', '--no-selftest']), 1)
        out.close()

    def test_the_whole_run_fails_when_a_stop_branch_case_does_not_run_or_a_case_is_missing(self):
        reasons = '\n'.join(r for r in check.stop_branches().values() if r)
        code, text = self.run_main(stub=lambda runner, counter, item: None if item['name'] == 'C:Stop: not-toplevel' else
                                   counter.add(item['letter'], True, item['name'], '', reasons))
        self.assertEqual(code, 1)
        self.assertIn('表の事例が流れていない: C:Stop: not-toplevel', text)
        code, text = self.run_main(keep=lambda item: item['name'] != 'C:Stop: not-git')
        self.assertEqual(code, 1)
        self.assertIn('表の事例が計画に無い: C:Stop: not-git', text)

    def test_mac_passes_only_when_the_skipped_set_is_exactly_the_fixed_list(self):
        code, text = self.run_main(linux=False)
        self.assertEqual(code, 0, text)
        self.assertIn('固定の一覧とちょうど同じ', text)
        some = sorted(check.MAC_FIXED)[0]
        # 一覧の事例が流れた(飛ばされなかった)。
        reasons = '\n'.join(r for r in check.stop_branches().values() if r)

        def ran_listed(runner, counter, item):
            if check.mac_skip(item['name']) and item['name'] != some:
                counter.skipped.append(item['name'])
            else:
                counter.add(item['letter'], True, item['name'], '', reasons)
        code, text = self.run_main(linux=False, stub=ran_listed)
        self.assertEqual(code, 1)
        self.assertIn('固定の一覧の事例が飛ばされなかった', text)
        self.assertIn(some, text)
        # 一覧の外の事例が飛ばされた。

        def skipped_outside(runner, counter, item):
            if check.mac_skip(item['name']) or item['name'] == 'B:resolve: 通常':
                counter.skipped.append(item['name'])
            else:
                counter.add(item['letter'], True, item['name'], '', reasons)
        code, text = self.run_main(linux=False, stub=skipped_outside)
        self.assertEqual(code, 1)
        self.assertIn('固定の一覧の外の事例が飛ばされた: B:resolve: 通常', text)

    def test_linux_fails_on_any_skip_and_the_fd_limit_skip_is_counted_apart_and_not_as_success(self):
        reasons = '\n'.join(r for r in check.stop_branches().values() if r)

        def skipping(runner, counter, item):
            if item['name'] == 'B:resolve: 通常':
                counter.skipped.append(item['name'])
            else:
                counter.add(item['letter'], True, item['name'], '', reasons)
        code, text = self.run_main(stub=skipping)
        self.assertEqual(code, 1)
        self.assertIn('Linux に未実施がある', text)

        def fd_short(runner, counter, item):
            if item['name'].startswith('D:刻み'):
                counter.fd_skipped.append(item['name'])
            else:
                counter.add(item['letter'], True, item['name'], '', reasons)
        code, text = self.run_main(stub=fd_short)
        self.assertEqual(code, 1)
        self.assertIn('fd の上限による未実施がある', text)
        # Mac では、固定の一覧とは別に数え、一覧と食い違わない限り合格(成功には数えない)。
        code, text = self.run_main(linux=False, stub=lambda r, c, i: (c.skipped.append(i['name']) if check.mac_skip(i['name'])
                                                                      else c.fd_skipped.append(i['name']) if i['name'].startswith('D:刻み')
                                                                      else c.add(i['letter'], True, i['name'], '', reasons)))
        self.assertEqual(code, 0, text)
        self.assertIn('fd の上限による未実施', text)

    def test_fd_needs_and_the_skip_rule(self):
        counter = check.Counter()
        small = {'ops': [['repo', 'r']]}
        deep = {'ops': [['nest', 'n', 51, 'r', True], ['nest', 'm', 49, 's']]}
        # 固定値(旧版の観察の、開いた fd の最大の番号 + 1)。無い事例は基本の数。
        with mock.patch.object(check, 'FD_NEED', {'D:刻み': 265}):
            self.assertEqual(check.fd_need('B:通常'), check.FD_BASE)
            self.assertEqual(check.fd_need('D:刻み'), 265)
            with mock.patch.object(check, 'FD_SOFT', [256]):
                self.assertTrue(check.fd_skip('D:刻み', deep, counter))
                self.assertFalse(check.fd_skip('B:通常', small, counter))
            with mock.patch.object(check, 'FD_SOFT', [264]):
                self.assertTrue(check.fd_skip('D:刻み', deep, counter))
            with mock.patch.object(check, 'FD_SOFT', [265]):
                self.assertFalse(check.fd_skip('D:刻み', deep, counter))
            with mock.patch.object(check, 'FD_SOFT', [None]):
                self.assertFalse(check.fd_skip('D:刻み', deep, counter))
        self.assertEqual(counter.fd_skipped, ['D:刻み', 'D:刻み'])
        self.assertEqual(counter.ok, 0)

    def test_the_fd_needs_are_fixed_values_measured_on_the_old_script_and_checked_every_run(self):
        # 入れ子の木を持つ事例は、旧版の計装で測った値が固定値と同じこと・固定値が無ければ基本の数を超えないことを、流すたびに確かめる。
        case = {'ops': [['nest', 'n', 51, 'r', True]]}
        probed = {'stops': [], 'ticks': [], 'maxfd': 246}
        self.assertEqual(len(check.probe_problems('D:x', case, probed, (0, b'', b''))), 1)
        with mock.patch.object(check, 'FD_NEED', {'D:x': 247}):
            self.assertEqual(check.probe_problems('D:x', case, probed, (0, b'', b'')), [])
            self.assertTrue(check.probe_problems('D:x', case, dict(probed, maxfd=260), (0, b'', b'')))
            # 固定値があるのに、旧版の結果が「管理パスを安全に確認できない」(EMFILE の疑い)なら、失敗。
            general = (20, b'', 'ERROR [startup-state] 管理パスを安全に確認できない\n'.encode())
            self.assertTrue([p for p in check.probe_problems('D:x', case, probed, general) if '一般の文' in p])
            self.assertEqual(check.probe_problems('D:x', dict(case, general_ok=True), probed, general), [])
        # 基本の数以下なら固定値は要らない。
        self.assertEqual(check.probe_problems('D:y', case, dict(probed, maxfd=30), (0, b'', b'')), [])

    def test_the_rebuilt_mask_hides_only_observation_values_by_key(self):
        data = b'{"input": "/a", "management": {"dotgit": [1, 2, 3], "commondir": null, "admin": [4, 5, 6]}, "management_sha256": "' + b'a' * 64 + \
            b'", "binding_path": "/s/.repo-bind-' + b'b' * 64 + b'.json", "state_root": {"path": "/s/p", "identity": [7, 8, 9]}}\n'
        masked, count = check.mask_rebuilt(data)
        text = masked.decode()
        self.assertEqual(count, 4)
        self.assertNotIn('1, 2, 3', text)
        self.assertNotIn('a' * 64, text)
        # パスから作る 64 桁の値(`binding_path`)は伏せずに比べる。
        self.assertIn('b' * 64, text)
        # 観察値が違っても同じ形になる一方、パスから作る値が違えば違う。
        other, other_count = check.mask_rebuilt(data.replace(b'1, 2, 3', b'9, 9, 9'))
        self.assertEqual((other, other_count), (masked, count))
        different, _ = check.mask_rebuilt(data.replace(b'b' * 64, b'c' * 64))
        self.assertNotEqual(different, masked)
        # JSON でない出力は、そのまま・伏せた所は 0。
        self.assertEqual(check.mask_rebuilt(b'ERROR [x] y\n'), (b'ERROR [x] y\n', 0))
        # 伏せた所の数が旧新で違うことは、数の違いとして見える(欠けた観察値)。
        _, fewer = check.mask_rebuilt(data.replace(b'"dotgit": [1, 2, 3]', b'"dotgit": null'))
        self.assertEqual(fewer, count - 1)

    def test_the_output_length_targets_must_be_hit_exactly(self):
        # 旧版の出力の長さを模した関数(パスの長さで 4 ずつ、状態の置き場の名前の長さで 3 ずつ増える)。
        def model(length, state_length):
            return 700 + 4 * length + 3 * state_length + length // 200
        result, multiple = check.solve_lengths(None, 4096, measure=model)
        self.assertEqual(multiple, 1)
        self.assertEqual([model(length, state) for _label, length, state in result], [4096, 4097, 8191, 8192])
        # 実測が目標に当たらない(パスの長さだけで 5 ずつ増えるので 4097 などに届かない)なら失敗。
        with self.assertRaises(check.Mismatch):
            check.solve_lengths(None, 4096, measure=lambda length, state_length: 700 + 5 * length)
        # B が小さく、出力の最小より小さいときは、B の倍数へ上げる。
        result, multiple = check.solve_lengths(None, 512, measure=model)
        self.assertGreater(multiple, 1)
        self.assertEqual(model(result[0][1], result[0][2]) % 512, 0)

        # B が大きいとき(Mac で考えられる値)も、実際の木のパスで当たり、`--repo` の要素の数は刻みの上限(6 × 要素の数 + 40 ほど)に収まる。
        def by_path(length, state_length):
            return 700 + 4 * len(json.dumps(check.sized_rel(length))) + 3 * state_length
        for blksize in (0, 1, 4096, 8192, 16384, 65536):
            with self.subTest(blksize=blksize):
                size = blksize if blksize > 1 else 8192
                result, _multiple = check.solve_lengths(None, blksize, measure=by_path)
                self.assertEqual([by_path(length, state) for _label, length, state in result], [size, size + 1, 2 * size - 1, 2 * size])
                self.assertLess(6 * (3 + max(check.sized_rel(length).count('/') + 2 for _label, length, _state in result)) + 40, 512)
        # Linux の B(4096)の長さでは、制御文字の要素を使わない。
        self.assertNotIn('\x01', check.sized_rel(check.SIZED_PLAIN))

    def test_loop_sh_cases_have_the_features_the_extractions_need(self):
        cases = check.loop_sh_cases()
        self.assertEqual([c['expect'][1] for c in cases],
                         [b'"locked": false', b'"locked": true', b'"stop_mark": "file"', b'"inflight": "directory"', b'"bound": true', b''])
        self.assertEqual(cases[-1]['expect'][0], 20)

    def test_fixed_names_replace_the_real_paths_only_on_the_given_side(self):
        data = ('File "%s", line 1\n  File "%s/posixpath.py", line 2\n' % (check.LEGACY, check.LIB)).encode()
        got = check.fix_names(data, str(check.LEGACY))
        self.assertEqual(got, b'File "loop-startup.py", line 1\n  File "<CPython3.10>/posixpath.py", line 2\n')
        # 別のパスは置き換えない(利用者が渡したパスには広げない)。
        self.assertEqual(check.fix_names(b'/tmp/other/loop-startup.py', str(check.LEGACY)), b'/tmp/other/loop-startup.py')

    RECORD = [
        '10 execve("/usr/bin/python3", ["python3"], []) = 0',
        '10 newfstatat(AT_FDCWD</>, "/", {st_mode=S_IFDIR|0755, ...}, 0) = 0',
        '11 execve("/bin/target", ["t"], []) = 0',
        '11 lstat("/tmp", {st_mode=S_IFDIR|01777, ...}) = 0',
        '11 openat(AT_FDCWD</tmp/root>, "/tmp", O_RDONLY|O_NONBLOCK|O_LARGEFILE|O_NOFOLLOW|O_CLOEXEC|O_DIRECTORY) = 3</tmp>',
        '11 newfstatat(3</tmp>, "root", {st_mode=S_IFDIR|0755, ...}, AT_SYMLINK_NOFOLLOW) = 0',
        '11 lstat("/tmp/root/r", {st_mode=S_IFDIR|0775, ...}) = 0',
        '11 newfstatat(3</tmp>, "", {st_mode=S_IFDIR|0755, ...}, AT_EMPTY_PATH) = 0',
        '11 openat(3</tmp/root/state>, ".repo-bind-x.json", O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC, 0600) = 5</tmp/root/state/.repo-bind-x.json>',
        '11 read(5</tmp/root/state/.repo-bind-x.json>, "", 8192) = 0',
        '11 write(5</tmp/root/state/.repo-bind-x.json>, "{}", 2) = 2',
        '11 flock(5</tmp/root/state/.repo-bind-x.json>, LOCK_EX|LOCK_NB) = -1 EAGAIN (Resource temporarily unavailable)',
        '11 write(1<pipe:[1]>, "{}\\n", 3) = 3',
        '11 close(5</tmp/root/state/.repo-bind-x.json>) = 0',
        '11 readlink("/tmp/root/l", 0x1, 4096) = -1 EINVAL (Invalid argument)',
        '11 openat(AT_FDCWD</tmp/root>, "/etc/passwd", O_RDONLY) = 6</etc/passwd>',
        # 基準の fd が `/` のときの、実際の strace の行(`N</>`)。`//tmp` ではなく `/tmp` になる。
        '11 newfstatat(4</>, "tmp", {st_mode=S_IFDIR|S_ISVTX|0777, ...}, AT_SYMLINK_NOFOLLOW) = 0',
        # 本物の `fstat`(fd だけを渡す形)。範囲の内側の fd は stat の単位に入り、範囲の外(`/etc`・pipe)は入らない。
        '11 fstat(5</tmp/root/r>, {st_mode=S_IFDIR|0755, st_size=4096, ...}) = 0',
        '11 fstat(6</etc/passwd>, {st_mode=S_IFREG|0644, st_size=10, ...}) = 0',
        '11 fstat(1<pipe:[1]>, {st_mode=S_IFIFO|0600, ...}) = 0',
        '11 fstat(7</tmp/root/state>, {st_mode=S_IFDIR|0755, ...}) = -1 EIO (Input/output error)',
    ]

    def test_trace_lines_become_aligned_units(self):
        got = trace.units(self.RECORD, '/tmp/root')
        # 最初の単位は、`realpath` の最初の `lstat('/tmp')`(それより前の Python の起動は範囲に入らない)。
        self.assertEqual(got[0], ('stat', '/tmp', None, None))
        self.assertEqual(got[1], ('open', '/tmp', ('O_CLOEXEC', 'O_DIRECTORY', 'O_NOFOLLOW', 'O_NONBLOCK', 'O_RDONLY'), None))
        self.assertIn(('stat', '/tmp/root', None, None), got)
        self.assertIn(('stat', '/tmp/root/r', None, None), got)
        self.assertIn(('open', '/tmp/root/state/.repo-bind-x.json', ('O_CLOEXEC', 'O_CREAT', 'O_EXCL', 'O_NOFOLLOW', 'O_WRONLY'), None), got)
        self.assertIn(('read', '/tmp/root/state/.repo-bind-x.json', 8192, 0), got)
        self.assertIn(('flock', '/tmp/root/state/.repo-bind-x.json', 'LOCK_EX|LOCK_NB', 'EAGAIN'), got)
        self.assertIn(('write', 'stdout', 3, 3), got)
        self.assertIn(('readlink', '/tmp/root/l', None, 'EINVAL'), got)
        # 範囲の外(`/etc` の読み込み・最初の `execve` の前)は入らない。
        self.assertFalse([u for u in got if u[1].startswith('/etc')])
        self.assertEqual(sum(1 for u in got if u[0] == 'stat' and u[1] == '/'), 0)
        self.assertEqual(sum(1 for u in got if u == ('stat', '/tmp', None, None)), 3)
        self.assertIn(('stat', '/tmp/root/r', None, None), [u for u in got])
        self.assertEqual(sum(1 for u in got if u == ('stat', '/tmp/root/r', None, None)), 2)  # lstat と fstat
        self.assertIn(('stat', '/tmp/root/state', None, 'EIO'), got)
        self.assertFalse([u for u in got if u[1].startswith(('pipe', '/etc'))])
        self.assertFalse([u for u in got if '//' in u[1]])
        # 呼出履歴の行の大きさは、固定名への置き換えで変わるので、伏せて比べられる。
        unsized = trace.units(self.RECORD, '/tmp/root', False)
        self.assertIn(('write', 'stdout', None, None), unsized)

    def test_injection_counts_are_derived_from_the_recording(self):
        lines = ['1 openat(A, "a") = 3', '1 read(3, "", 1) = 0', '1 openat(A, "b") = 4', '2 openat(A, "c") = 5']
        self.assertEqual(trace.count_before(lines, 2, 'openat'), 2)
        self.assertEqual(trace.count_before(lines, 3, 'openat'), 3)
        self.assertEqual(trace.count_before(lines, 1, 'read'), 1)
        self.assertEqual(trace.injected_line(['1 openat(A) = 3', '1 openat(B) = -1 EIO (x) (INJECTED)']), 1)
        self.assertEqual(trace.injected_line(['1 openat(A) = 3', '1 --- SIGINT {si_signo=SIGINT, si_code=SI_KERNEL} ---']), 0)
        self.assertIsNone(trace.injected_line(['1 openat(A) = 3']))

    def test_cases_that_cannot_run_on_mac_are_counted_as_skipped_by_name(self):
        counter = check.Counter()
        listed = sorted(check.MAC_FIXED)[0]
        with mock.patch.object(check, 'LINUX', False), mock.patch.object(check, 'MATCH', []):
            self.assertTrue(check.mac_skip(listed))
            self.assertFalse(check.mac_skip('B:resolve: 通常'))
            # 名前の接頭辞だけでは飛ばさない(固定の一覧に無い名前)。
            self.assertFalse(check.mac_skip('L:一覧に無い事例'))
            check.compare_case(None, {'name': listed, 'argv': []}, counter, listed[0])
        self.assertEqual(counter.skipped, [listed])
        self.assertEqual(counter.ok, 0)
        self.assertEqual(counter.failed, [])
        with mock.patch.object(check, 'LINUX', True):
            self.assertFalse(check.mac_skip(listed))

    def test_a_case_that_could_not_run_is_counted_as_a_mismatch(self):
        counter = check.Counter()

        def broken():
            raise check.Mismatch('時間切れ')
        check.guarded(counter, 'E', 'x', broken)
        self.assertEqual(len(counter.failed), 1)
        self.assertEqual(counter.ok, 0)

    def test_an_exception_in_a_case_fails_it_and_the_rest_still_runs(self):
        reasons = '\n'.join(r for r in check.stop_branches().values() if r)
        errors = [SystemExit('root が深すぎる'), OSError(63, 'File name too long'), subprocess.TimeoutExpired(['x'], 1), ValueError('x')]
        total = len(check.plan())
        with mock.patch.object(check, 'LINUX', True):
            targets = [item['name'] for item in check.plan() if item['letter'] == 'A'][:len(errors)]

        def stub(runner, counter, item):
            def body():
                if item['name'] in targets:
                    raise errors[targets.index(item['name'])]
                counter.add(item['letter'], True, item['name'], '', reasons)
            check.guarded(counter, item['letter'], item['name'], body)
        code, text = self.run_main(stub=stub)
        self.assertEqual(code, 1)
        self.assertIn('事例: %d 件(一致 %d・不一致 %d・' % (total, total - len(errors), len(errors)), text)
        for name, error in zip(targets, errors):
            self.assertIn('不一致: %s\n例外で流れなかった(%s): %s' % (name, type(error).__name__, error), text)
        # 長さを決められないときは、その長さを使う事例だけが不合格になり、残りは流れる。
        sized = [case['name'] for case in check.sized_cases(check.SIZED_PLACEHOLDER)]
        broken = {}
        self.assertIsNone(check.solved(broken, sized, mock.Mock(side_effect=OSError(63, 'File name too long'))))
        self.assertEqual(set(broken), set(sized))
        with mock.patch.object(check, 'solved', lambda broken, names, function, *args: broken.update(dict.fromkeys(names, '理由'))):
            code, text = self.run_main()
        self.assertEqual(code, 1)
        failed = {line[len('不一致: '):] for line in text.splitlines() if line.startswith('不一致: ')}
        self.assertEqual(failed, set(sized) | {name for name in (item['name'] for item in check.plan()) if name.startswith('I:待たずに書くパイプ JSON')})
        # `KeyboardInterrupt` は、数えずに通す(すぐ止まる)。
        counter = check.Counter()
        with self.assertRaises(KeyboardInterrupt):
            check.guarded(counter, 'A', 'x', mock.Mock(side_effect=KeyboardInterrupt))
        self.assertEqual(counter.failed, [])

    def test_the_tree_is_built_read_and_removed_without_a_path_longer_than_the_mac_limit(self):
        def limited(function):
            def call(path, *args, **kwargs):
                if not isinstance(path, int) and len(os.fsencode(path)) >= 1024:
                    raise OSError(63, 'File name too long')
                return function(path, *args, **kwargs)
            return call
        root = os.path.realpath(tempfile.mkdtemp(prefix='r4l-selftest-'))
        try:
            total = len(root.split('/')) + 600
            repo, state = ['n', total, 'r'], ['m', total, 's']
            ops = [['nest'] + repo + ['gitfile'], ['nest'] + state, ['bindfile', repo, state, 8193], ['statedir', repo, state, '', check.STATE_ENTRIES],
                   ['nest', 'c', total, 'r', 'commondir']]
            names = ('open', 'mkdir', 'lstat', 'stat', 'unlink', 'rmdir', 'readlink', 'listdir', 'scandir')
            patches = [mock.patch.object(os, name, limited(getattr(os, name))) for name in names]
            for patch in patches:
                patch.start()
            try:
                with self.assertRaises(OSError):
                    os.lstat(check.GEN.nested(root, *repo))
                check.GEN.build(root, ops, None)
                before = check.tree_state(root)
                leaf = check.GEN.nested(root, *state)
                self.assertEqual(before[check.GEN.nested(root, *repo) + '/.git'][4], 8193)
                with check.GEN.open_path(leaf + '/made', 'w') as handle:
                    handle.write('x')
                after = check.tree_state(root)
                self.assertEqual([content for _mode, content in check.created_files(before, after).values()], [b'x'])
                check.remove_created(before, after)
                self.assertEqual(check.tree_state(root), before)
                self.assertEqual(len(check.tree_shape(root)), len(before))
                self.assertEqual(len(check.GEN.snapshot_files(root)), 1)
                check.clear_tree(root)
                self.assertEqual(os.listdir(root), [])
            finally:
                for patch in patches:
                    patch.stop()
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_a_root_one_level_deeper_still_gives_the_same_number_of_components(self):
        for root in ('/tmp/x', '/private/tmp/x'):
            for prefix, total, leaf in (('m', 4, 's'), ('n', 5, 'r'), ('n', 9, 'r')):
                path = check.GEN.nested(root, prefix, total, leaf)
                self.assertEqual(len(path.split('/')) - 1, total)
                self.assertTrue(path.startswith(root + '/') and path.endswith('/' + leaf))
        self.assertEqual(check.GEN.nested('/tmp/x', 'm', 4, 's'), '/tmp/x/m/s')
        self.assertEqual(check.GEN.nested('/private/tmp/x', 'm', 4, 's'), '/private/tmp/x/s')
        with self.assertRaises(SystemExit):
            check.GEN.nested('/a/b/c/x', 'm', 4, 's')

    def test_loop_sh_snippets_are_still_in_loop_sh(self):
        source = (check.LEGACY.parent / 'loop.sh').read_text(encoding='utf-8')
        for snippet in check.SNIPPETS:
            self.assertIn(snippet, source)

    def test_requirements_refuse_other_pythons_and_root(self):
        with self.assertRaises(check.Mismatch):
            check.requirements(version=(3, 10, 12))
        with self.assertRaises(check.Mismatch):
            check.requirements(version=(3, 10, 11), euid=0)
        with tempfile.TemporaryDirectory() as empty:
            with self.assertRaises(check.Mismatch):
                check.requirements(version=(3, 10, 11), euid=1000, stdlib_dir=empty)

    # ---- 旧版の計装(`loop_startup_probe.py`): 到達の確かめ

    def instrumented(self, source=None, unlimited=False):
        """旧スクリプトの計装したコピーを、関数だけ定義した名前空間(`__name__` は `__main__` でない)へ読み込む。"""
        import loop_startup_probe as probe
        text = source if source is not None else LEGACY_TEXT
        code, recorder = probe.instrument(text, str(check.LEGACY), unlimited=unlimited)
        scope = {'__name__': 'probed', '__file__': str(check.LEGACY), '__probe__': recorder, '__probe_sys__': sys}
        exec(code, scope)
        return scope, recorder

    @staticmethod
    def tree(root, spec):
        for rel, content in spec.items():
            path = os.path.join(root, rel)
            if content is None:
                os.makedirs(path, exist_ok=True)
            else:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, 'wb') as handle:
                    handle.write(content)

    def test_the_probe_changes_nothing_but_records_the_branch_and_the_tick_sites(self):
        with tempfile.TemporaryDirectory() as root:
            root = os.path.realpath(root)
            self.tree(root, {'r/.git/HEAD': b'x', 'r/.git/objects': None, 'r/.git/refs': None, 'state': None, 'plain/dir': None})
            scope, recorder = self.instrumented()
            plain_scope = {'__name__': 'plain', '__file__': str(check.LEGACY)}
            exec(compile(LEGACY_TEXT, str(check.LEGACY), 'exec'), plain_scope)
            # 成功: 同じ結果(計装は結果を変えない)。刻みの場所が記録される。
            self.assertEqual(scope['resolve'](root + '/r', root + '/state'), plain_scope['resolve'](root + '/r', root + '/state'))
            self.assertTrue(recorder.ticks)
            self.assertTrue(any(site.startswith('check:108<resolve:') for site in recorder.ticks))
            self.assertTrue(any(site.startswith('directory:59<') for site in recorder.ticks))
            self.assertEqual(recorder.stops, [])
            # 枝: `bare` の `all` の各キー・`not-git`・`not-toplevel`・`for` の名前・`any` のキー。
            def reached(function, *args):
                scope, recorder = self.instrumented()
                with self.assertRaises(scope['Stop']):
                    scope[function](*args)
                return recorder.stops[-1]
            self.tree(root, {'b/HEAD': b'x', 'b/objects': None, 'b/refs': None})
            self.assertEqual(sorted(reached('resolve', root + '/b', root + '/state')['labels']), ['LS:214 all:HEAD', 'LS:214 all:objects', 'LS:214 all:refs'])
            self.assertEqual(reached('resolve', root + '/plain/dir', root + '/state')['labels'], ['LS:221 one'])
            self.tree(root, {'r/sub': None})
            self.assertEqual(reached('resolve', root + '/r/sub', root + '/state')['labels'], ['LS:219 one'])

    def test_the_probe_tells_apart_the_branches_the_stop_table_lists_one_by_one(self):
        import json as json_module
        with tempfile.TemporaryDirectory() as root:
            root = os.path.realpath(root)
            self.tree(root, {'r/.git/HEAD': b'x', 'r/.git/objects': None, 'r/.git/refs': None, 'state': None})
            scope, recorder = self.instrumented()
            result = scope['resolve'](root + '/r', root + '/state')
            binding = result['binding_path']

            def reached_with(raw):
                scope, recorder = self.instrumented()
                with open(binding, 'wb') as handle:
                    handle.write(raw)
                with self.assertRaises(scope['Stop']):
                    scope['resolve'](root + '/r', root + '/state')
                return recorder.stops[-1]['labels']
            # `except (ValueError, UnicodeError, RecursionError)`: 実際の型の中で、いちばん具体的な型が枝になる(`UnicodeError` は `ValueError` の子)。
            self.assertEqual(reached_with(b''), ['LS:174 except:ValueError'])
            self.assertEqual(reached_with(b'\xff'), ['LS:174 except:UnicodeError'])
            self.assertEqual(reached_with(b'[' * 993 + b']' * 993), ['LS:174 except:RecursionError'])
            # `if` の `or` の各項。
            self.assertEqual(reached_with(b'[]'), ['LS:177 not isinstance(held, dict)'])
            for key in ('input', 'top', 'repo_admin', 'common'):
                value = {'schema': 2, 'input': 'a', 'top': 'a', 'repo_admin': 'a', 'common': 'a', 'management': {}}
                value[key] = 5
                self.assertEqual(reached_with(json_module.dumps(value).encode()), ['LS:177 any:%s' % key])
            self.assertEqual(reached_with(json_module.dumps({'schema': True}).encode()), ['LS:177 held.get("schema") != 2'])

    def test_the_probe_records_the_caller_chain_of_the_tick_that_stops(self):
        with tempfile.TemporaryDirectory() as root:
            root = os.path.realpath(root)
            self.tree(root, {'r/.git/HEAD': b'x', 'r/.git/objects': None, 'r/.git/refs': None, 'state': None})
            scope, recorder = self.instrumented()
            scope['MAX_COMPONENTS'] = 5
            with self.assertRaises(scope['Stop']):
                scope['resolve'](root + '/r', root + '/state')
            stop = recorder.stops[-1]
            self.assertEqual(stop['labels'], ['LS:46 self.count > MAX_COMPONENTS'])
            self.assertEqual(stop['chain'][0], 'tick:46')
            self.assertTrue(stop['chain'][1].startswith('directory:59'), stop['chain'])
            # 刻みの上限を外すと、全部の刻みの並びが記録され、止まらない。
            scope, recorder = self.instrumented(unlimited=True)
            self.assertEqual(scope['MAX_COMPONENTS'], 10 ** 9)

    def test_the_branch_labels_come_from_one_function_shared_by_the_table_and_the_probe(self):
        import loop_startup_probe as probe
        self.assertIs(check.probe, probe)
        text = 'if a or any(x for x in ("p", "q")) or not all(y for y in (1,)):\n    raise Stop("s")\n'
        import ast
        test = ast.parse(text).body[0].test
        self.assertEqual(probe.condition_options(test, text), ['a', 'any:p', 'any:q', 'all:1'])

    # ---- 事例の作り(差し込みの狙い・Mac の一覧・上限つきの標準エラー・SIGPIPE)

    def test_every_swap_case_names_the_stop_sentence_it_aims_at_and_the_suffix_follows_the_state_directory_name(self):
        cases = check.swap_cases()
        for case in cases:
            # 旧版が止まるはずの文(旧スクリプトの `Stop` の字面)を持つ。差し込みが狙った所に当たったことを、旧版の出力で確かめる。
            self.assertIn(case['expect'].decode(), LEGACY_TEXT, case['name'])
            self.assertTrue(callable(case['hooks']), case['name'])
        with tempfile.TemporaryDirectory() as root:
            noop = lambda r: []
            # `@` は、状態の置き場の名前(`common` の SHA-256 の先頭 16 桁)に置き換わる。置き換わらないと、どの呼出しにも当たらない空振りになる。
            rule = check.swap('stat', b'@', 1, noop)(root)['rules'][0]
            self.assertEqual(bytes.fromhex(rule['suffix_hex']).decode(), check.state_id_of(root))
            self.assertNotIn(b'@', bytes.fromhex(rule['suffix_hex']))
            # パスの無い呼出し(`fsync` など)に `suffix_hex` を付けると、規則が数えられない。付けない。
            self.assertNotIn('suffix_hex', check.swap('fsync', b'', 1, noop)(root)['rules'][0])
            self.assertEqual(bytes.fromhex(check.swap('stat', b'rep', 2, noop)(root)['rules'][0]['suffix_hex']), b'rep')
        bind = [c for c in cases if c['name'].startswith('swap bind の')]
        self.assertEqual(len(bind), 3)
        # `bind` の 2 つ目の観察の `stat` は 3 回目(1 回目は `realpath`、2 回目は `resolve` の観察)。
        self.assertEqual(check.swap('stat', b'st', 3, lambda r: [])('/x')['rules'][0]['nth'], 3)

    def test_the_hooks_log_carries_the_clock_reads_and_the_number_of_rules_that_fired(self):
        self.assertEqual(check.fired_count('3 2'), 2)
        self.assertEqual(check.fired_count('3 0'), 0)
        self.assertEqual(check.fired_count(None), 0)
        self.assertEqual(check.fired_count('x'), 0)

    def test_the_clock_cases_check_the_second_observation_deadline_of_bind(self):
        cases = {c['name']: c for c in check.clock_cases()}
        for label in ('期限ちょうど', '期限を越えた', '最初の期限を越えて 2 つ目の内', '小数の足し算'):
            case = cases['clock bind ' + label]
            self.assertIn('--bind', case['argv'])
            # `--expect-*` には、正しい値(旧版の resolve の結果から取る)を渡す。`x` のような値で LS:273 で止まる事例にしない。
            self.assertTrue([a for a in case['argv'] if isinstance(a, dict)], label)
            self.assertIn('clock_after_resolve', case)
        self.assertEqual(cases['clock bind 期限を越えた']['expect_code'], 20)
        self.assertEqual(cases['clock bind 期限ちょうど']['expect_code'], 0)

    def test_cut_limits_and_tree_shapes(self):
        self.assertEqual([check.cut_limit(cut, 100) for cut in ('1', '1/4', '1/2', '3/4', '-1', '0', '+1')], [1, 25, 50, 75, 99, 100, 101])
        self.assertEqual(check.cut_limit('1/4', 2), 1)
        with tempfile.TemporaryDirectory() as root:
            self.tree(root, {'a/b': b'x', 'a/c': None})
            os.symlink('b', os.path.join(root, 'a/l'))
            shape = check.tree_shape(root)
            self.assertEqual(shape['a/b'][0], 'file')
            self.assertEqual(shape['a/l'], ('link', 'b'))
            self.assertEqual(shape['a/c'][0], 'dir')
            # i-node と時刻は含まない: 同じ中身を作り直しても同じ。違う中身は違う。
            with open(os.path.join(root, 'a/b'), 'wb') as handle:
                handle.write(b'x')
            self.assertEqual(check.tree_shape(root), shape)
            with open(os.path.join(root, 'a/b'), 'wb') as handle:
                handle.write(b'y')
            self.assertTrue(check.shape_differences(shape, check.tree_shape(root)))

    def test_the_io_cases_cover_stderr_limits_and_the_sigpipe_inheritance_in_both_dispositions(self):
        names = [item['name'] for item in check.plan()]
        by_name = {item['name']: item for item in check.plan()}
        # 標準エラーのファイルに `ulimit -f`: `ERROR` の行と呼出履歴の途中の長さ(7 つの切り方ずつ)。
        fsize = [n for n in names if n.startswith('I:fsize stderr ')]
        self.assertEqual(len(fsize), 4 * 7)
        self.assertTrue([n for n in fsize if '呼出履歴' in n])
        self.assertTrue([n for n in fsize if 'ERROR の行' in n])
        # 起動の失敗(ディレクトリの標準入出力・不正な環境)の診断 + 標準エラーが読み手のいないパイプ: 受け継いだ `SIGPIPE` が既定でも無視でも。
        for prefix in ('I:pipe stdin がディレクトリ', 'I:pipe stdout がディレクトリ', "J:pipe HASHSEED='abc'", "J:pipe HASHSEED='-1'"):
            found = [n for n in names if n.startswith(prefix)]
            self.assertEqual(len(found), 2, prefix)
            self.assertEqual({by_name[n]['case']['sigpipe_ignore'] for n in found}, {False, True})
            self.assertTrue(all(by_name[n]['case']['stderr'] == 'closedpipe' for n in found))

    def test_the_mac_list_keeps_the_cases_that_need_no_linux_tool_so_the_t_cases_run_on_mac(self):
        listed = set(check.MAC_FIXED)
        names = [item['name'] for item in check.plan()]
        # `/dev/full` と strace と inotify の事例だけを飛ばす。読み手のいないパイプ・`ulimit -f`・ディレクトリの標準入出力・`SIGPIPE` の事例は、Mac でも流れる。
        for prefix in ('I:pipe', 'I:fsize', 'I:dir', 'J:pipe'):
            found = [n for n in names if n.startswith(prefix)]
            self.assertTrue(found, prefix)
            self.assertFalse([n for n in found if n in listed], prefix)
        # T の事例(出力の長さが、バイトの段の大きさの前後): `/dev/full` へ出す物だけを飛ばし、パイプと `ulimit -f` は流す。
        t_names = [n for n in names if 'T=' in n]
        self.assertEqual(len(t_names), 4 * (2 * 2 + 1))
        for name in t_names:
            self.assertEqual(name in listed, name.startswith('I:full'), name)
        self.assertEqual(len([n for n in t_names if n.startswith('I:pipe')]), 4 * 2)
        self.assertEqual(len([n for n in t_names if n.startswith('I:fsize')]), 4)
        # `PYTHONUNBUFFERED` の事例のうち、パイプへ出す物は流す。
        unbuffered = [n for n in names if 'PYTHONUNBUFFERED=' in n]
        self.assertEqual({n in listed for n in unbuffered if 'closedpipe' in n}, {False})
        self.assertEqual({n in listed for n in unbuffered if n.endswith(' full')}, {True})

    def test_the_boundary_cases_cover_every_ticking_place_with_measured_fixed_values(self):
        data = json.loads(check.BOUNDARY_FILE.read_text(encoding='utf-8'))['cases']
        cases = check.boundary_cases()
        self.assertEqual(len(cases), len(data))
        names = [case['name'] for case in cases]
        self.assertEqual(len(names), len(set(names)))
        sites = set()
        for item, case in zip(data, cases):
            self.assertIn(item['kind'], check.BOUNDARY_KINDS)
            boundary = case['boundary']
            # 固定値: 513 回目があれば、旧版は上限で止まって終了コード 20。無ければ、故障の無い結果の終了コード。
            self.assertEqual(case.get('expect_code'), 20 if boundary['s512'] else item['code'])
            self.assertEqual(boundary['s512'] is not None, 'expect' in case)
            self.assertEqual(boundary['phase'], 'bind' if item['kind'] in ('bind', 'bindmid') else 'all')
            sites.update(site.split('<')[0] + '<' + site.split('<')[-1] for site in (boundary['s511'], boundary['s512']) if site)
            # `--bind` の事例は、`--expect-*` に正しい値(旧版の resolve の結果から取る辞書)を渡し、`write` を刻む差し込みを持つ。
            if item['kind'] in ('bind', 'bindmid'):
                self.assertTrue([a for a in case['argv'] if isinstance(a, dict)])
            if item['kind'] == 'bind':
                self.assertTrue(case['hooks']['rules'])
            if item['kind'] == 'bindmid':
                # resolve の間は `--state-base` の最初の要素が無く、resolve の後に差し替え(`rename`)で置く。
                self.assertIn('hooks_after_resolve', case)
                rule = case['hooks_after_resolve']('/r', 10)['rules'][0]
                self.assertEqual((rule['op'], rule['nth'], rule['phase'], rule['effects'][0]['kind']), ('monotonic', 12, 'after', 'rename'))
        # 刻む全部の所(resolve の directory・entry・指定のファイルの read・check と、bind の 2 つ目の観察の directory・書く前の check・write・書いた後の check)を、
        # 512 回目か 513 回目に含む。bind の 2 つ目の観察の directory と書く前の check は、`bindmid`(resolve の間は `--state-base` の最初の要素を置かず、
        # resolve の刻みを少なくして、resolve の後に置く)で届く。普通の木では、resolve の刻み(およそ 4k + 35)が 512 以内で通る k は約 119 以下で、2 つ目の観察の
        # directory は約 119 刻み、書く前の check の終わりまででも約 2k = 約 238 刻みで、513 回目に届かない(刻みは `Observation` ごとに数え直す)。
        joined = ' '.join(sorted(sites))
        for needle in ('directory:59<read_binding:165<resolve:205', 'entry:78<read_binding:168<resolve:205', 'pointer:95<read_binding:172<resolve:205',
                       'directory:59<resolve:208', 'entry:78<resolve:209', 'pointer:95<resolve:225', 'directory:59<resolve:228', 'entry:78<resolve:230',
                       'pointer:95<resolve:232', 'directory:59<resolve:235', 'directory:59<resolve:239', 'directory:59<resolve:253', 'directory:59<resolve:217',
                       'entry:78<resolve:218', 'check:108<resolve:259', 'bind:287', 'check:108<bind:296', 'directory:59<bind:278', 'check:108<bind:282'):
            self.assertIn(needle.split('<')[0] + '<' + needle.split('<')[-1], joined, needle)

    def test_the_bind_boundary_counts_only_the_second_observation(self):
        # 刻みは `Observation` ごとに数え直す。`bind` の事例の固定値は、連鎖に `resolve:` を含まない刻みの並びの 512・513 番目。
        ticks = ['directory:59<read_binding:165<resolve:205<bind:271'] * 600 + ['bind:287'] * 5
        boundary = {'s511': 'bind:287', 's512': 'bind:287', 'total': 5, 'phase': 'bind'}
        self.assertEqual(check.probe_problems('D:x', {'boundary': boundary}, {'ticks': ticks, 'stops': [], 'maxfd': 3}, (0, b'', b'')),
                         ['刻みの 512 回目・513 回目の場所が固定値と違う: 測った (None, None) / 固定値 (bind:287, bind:287)'])

    # ---- 掃き出し・差し替えの有無による作り直し・切れた保存ファイル

    def test_a_truncated_saved_file_has_its_observation_numbers_masked_by_position_even_cut_inside_a_list(self):
        full = b'{"schema": 2, "input": "/a", "management": {"dotgit": [1, 2, 3], "commondir": null, "admin": [4, 5, 6], "common": [7, 8, 9]}, "state_root": {"path": "/p", "identity": [1, 2, 3]}}\n'
        # 切れた位置が、数の並びの途中でも、並びの外でも、同じ形になる(違う i-node の数でも、伏せた結果は同じ)。
        for cut in range(len(b'{"schema": 2, "input": "/a", "management": {"dotgit": ['), len(full)):
            first = check.mask_rebuilt(full[:cut])
            other = check.mask_rebuilt(full[:cut].replace(b'1, 2, 3', b'9, 8, 7').replace(b'4, 5, 6', b'6, 5, 4'))
            if b'1, 2, 3' in full[:cut] or b'4, 5, 6' in full[:cut]:
                self.assertEqual(first, other, cut)
        masked, count = check.mask_rebuilt(full[:full.index(b'"admin"') + len(b'"admin": [4, 5')])
        self.assertEqual(count, 2)
        self.assertNotIn(b'4, 5', masked)
        # 文字列の `common`(パス)は、並びでないので伏せない。切れていない JSON は、今までどおりキーで伏せる。
        masked, _ = check.mask_truncated(b'{"common": "/x/y", "management": {"dotgit": [1, 2')
        self.assertIn(b'"common": "/x/y"', masked)

    def test_only_rules_that_change_the_tree_make_the_comparator_rebuild_it(self):
        self.assertEqual(set(check.TREE_EFFECTS), {'rename', 'remove', 'mkfifo', 'mkdir', 'write_file', 'symlink'})
        partial = check.boundary_template('bind', 20, 4, 3)['hooks']
        effects = {effect['kind'] for rule in partial['rules'] for effect in rule['effects']}
        self.assertEqual(effects, {'partial'})
        self.assertFalse(effects & set(check.TREE_EFFECTS))
        # 差し替えの規則(`bindmid`・G の事例)は、木を変える効果を持つ。
        mid = check.boundary_template('bindmid', 4, 300)['hooks_after_resolve']('/r', 5)
        self.assertTrue({effect['kind'] for rule in mid['rules'] for effect in rule['effects']} & set(check.TREE_EFFECTS))

    def test_a_record_with_a_split_call_is_read_like_the_whole_one(self):
        whole = ['10 openat(AT_FDCWD</>, "/tmp/root/x", O_RDONLY) = 3</tmp/root/x>', '11 futex(0x1, FUTEX_WAKE, 1) = 0']
        split = ['10 openat(AT_FDCWD</>, "/tmp/root/x", O_RDONLY <unfinished ...>', whole[1], '10 <... openat resumed>)            = 3</tmp/root/x>']
        with tempfile.TemporaryDirectory() as folder:
            got = []
            for lines in (whole, split):
                record = Path(folder) / 'trace'
                record.write_text('\n'.join(lines) + '\n', encoding='utf-8')
                got.append(check.normalize_trace(check.trace_lines(record), '/tmp/root'))
        self.assertEqual(len(got[0]), 1)
        self.assertEqual(got[0], got[1])
        # `)` の後の空白の数も、分かれると変わる。
        for call, result in (('close(3</tmp/root/x>', '0'), ('write(1<pipe:[7]>, "x", 1', '1'), ('execve("/x", ["x"], 0x7 /* 1 var */', '0')):
            one = '10 %s)   = %s' % (call, result)
            two = check.trace.join_unfinished(['10 %s <unfinished ...>' % call, '10 <... %s resumed>)             = %s' % (call.split('(')[0], result)])
            self.assertEqual(len(two), 1)
            self.assertEqual(check.line_signature(one), check.line_signature(two[0]))
            self.assertEqual([check.succeeded_exec(line) for line in (one, two[0])], [call.startswith('execve')] * 2)
        self.assertFalse(check.succeeded_exec('10 execve("/x", ["x"], 0x7 /* 1 var */) = -1 ENOENT (No such file or directory)'))

    def test_the_sweep_points_pair_the_old_and_new_recordings_by_unit_and_count_per_thread(self):
        root = '/tmp/root'
        old = ['10 execve("/usr/bin/python3", ["python3"], []) = 0',
               '10 openat(AT_FDCWD</>, "/etc/x", O_RDONLY) = 3</etc/x>',
               '10 lstat("/tmp", {st_mode=S_IFDIR|01777, ...}) = 0',
               '10 openat(AT_FDCWD</tmp/root>, "/", O_RDONLY|O_DIRECTORY) = 4</>',
               '10 ioctl(1<pipe:[7]>, TIOCGWINSZ, 0x7ffe) = -1 ENOTTY (x)',
               '10 write(1<pipe:[7]>, "{}\\n", 3) = 3']
        new = ['20 execve("/t/fixture", ["fixture"], []) = 0',
               '21 ioctl(1<pipe:[9]>, TIOCGWINSZ, 0x1) = -1 ENOTTY (x)',
               '22 lstat("/tmp", {st_mode=S_IFDIR|01777, ...}) = 0',
               '22 openat(AT_FDCWD</tmp/root>, "/", O_RDONLY|O_DIRECTORY) = 4</>',
               '22 ioctl(1<pipe:[9]>, TIOCGWINSZ, 0x1) = -1 ENOTTY (x)',
               '22 write(1<pipe:[9]>, "{}\\n", 3) = 3']
        old_points = check.sweep_points(old, root)
        new_points = check.sweep_points(new, root, sum(1 for point in old_points if point[0].startswith('端末の幅')))
        self.assertEqual([p[0] for p in old_points], [p[0] for p in new_points])
        # `when=` は、その行のスレッドの、同じ名前の系呼出しの回数。旧版は同じプロセス全体、新版は本体のスレッドだけ(起動の ioctl は別のスレッド)。
        by_label = {p[0]: p for p in old_points}
        self.assertEqual(by_label['端末の幅 0'][1:3], ('ioctl', 1))
        self.assertEqual({p[0]: p[1:3] for p in new_points}['端末の幅 0'], ('ioctl', 1))
        self.assertEqual(sum(1 for p in old_points if p[1] == 'openat'), 1)
        # 字面は、pipe の番号を伏せる(実行ごとに変わるので、狙った行との照合に使えない)。
        self.assertEqual(check.sweep_signature(old[4]), check.sweep_signature(new[4]))
        self.assertEqual(check.sweep_signature(old[3]), 'openat(AT_FDCWD</tmp/root>, "/")')
        names = [c['name'] for c in check.sweep_cases()]
        self.assertEqual(names[:4], ['K:strace 掃き出し resolve', 'K:strace 掃き出し --bind', 'K:strace 掃き出し --help', 'K:strace 掃き出し PYTHONUNBUFFERED=1'])
        # 端末の幅の問い合わせの条件: `COLUMNS` だけ・`LINES` だけ・両方が有効(旧 `shutil.get_terminal_size` は、両方が正の整数のときだけ問い合わせない)。
        for label in ('COLUMNS だけ', 'LINES だけ', 'COLUMNS と LINES'):
            for kind in ('--help', 'resolve'):
                self.assertIn('K:strace 掃き出し(%s) %s' % (label, kind), names)
        self.assertEqual(len(names), 10)
        envs = {c['name']: c['env'] for c in check.sweep_cases()}
        self.assertEqual(envs['K:strace 掃き出し(COLUMNS と LINES) resolve'], {'COLUMNS': '100', 'LINES': '30'})

    def test_unit_positions_give_the_line_of_each_unit_in_the_recording(self):
        record = ['1 execve("/x", ["x"], []) = 0', '1 lstat("/tmp", {st_mode=S_IFDIR|01777, ...}) = 0', '1 write(1<pipe:[1]>, "{}", 2) = 2']
        got = trace.unit_positions(record, '/tmp/root')
        self.assertEqual([index for _unit, index in got], [1, 2])
        self.assertEqual([unit for unit, _index in got], trace.units(record, '/tmp/root'))

    def test_the_k_cases_cover_the_four_sigint_after_call_positions_and_the_sweep(self):
        names = [item['name'] for item in check.plan()]
        for name in ('K:strace SIGINT 観察の最後の close(resolve)', 'K:strace SIGINT 観察の最後の close(--bind)',
                     'K:strace SIGINT --help の端末の幅の ioctl(最後の 1 回)', 'K:strace SIGINT PYTHONUNBUFFERED=1 の標準出力の最初の write'):
            self.assertIn(name, names)
        sweeps = [item for item in check.plan() if item['kind'] == 'sweep']
        self.assertEqual(len(sweeps), 10)
        doubles = [item['name'] for item in check.plan() if item['kind'] == 'double']
        self.assertEqual(len(doubles), 6)  # 警告の write・最後の close・その両方 × 溜める/溜めない
        self.assertTrue(all(item['name'] in check.MAC_FIXED for item in check.plan() if item['kind'] == 'double'))
        # Mac では strace が無いので、掃き出しは固定の一覧で未実施になる。
        self.assertTrue(all(item['name'] in check.MAC_FIXED for item in sweeps))

    # ------------------------------------------------------------ 書き込みの故障の事例(`write_cases`・`separator_cases`・`stacked_cases`)

    def write_result(self, code, out, err, hits=(1,)):
        """`run_writes` の結果の形(残った保存ファイルは無し)。write の並びは旧新で同じにする(文だけの違いを見る)。"""
        return (code, out, err, [('2', 'EIO'), ('2', 'ok')], list(hits), []), {}

    def test_the_write_cases_cover_every_start_both_bufferings_and_the_named_pairs(self):
        items = {item['name']: item for item in check.plan() if item['kind'] in ('writes', 'separator', 'stacked')}
        for label in ('成功', '存在しない --repo', '--help', '必須の欠け', '値の欠け', '未知の引数', '--bind'):
            for buffering in ('溜める', '溜めない'):
                self.assertIn('I:strace 書き込みの故障 %s %s' % (label, buffering), items)
                for warning in ('警告なし', '警告あり'):
                    self.assertIn('K:strace 重ねた SIGINT の安全 %s %s %s' % (label, buffering, warning), items)
        self.assertEqual(len([name for name in items if name.startswith('I:strace 区切りの文の失敗')]), 4)
        self.assertEqual(len([name for name in items if name.startswith('I:strace 設定の失敗の診断')]), 5)
        self.assertEqual(len([name for name in items if name.startswith('I:strace 標準出力が /dev/full')]), 4)
        # リンク 1000 個の `RecursionError` の呼出履歴: すべての write の位置に `SIGINT` を 1 回ずつ。
        for buffering, positions in (('溜める', 23), ('溜めない', 46)):
            case = items['K:strace RecursionError の呼出履歴の SIGINT ' + buffering]['case']
            self.assertEqual((case['positions'], ['chain', 'l', 1000, '{ROOT}/r'] in case['ops']), (positions, True))
            self.assertEqual([(fault.label(), fault.mode, fault.expect) for fault in case['faults'](positions)],
                             [('SIGINT when=%d' % at, 'stable', {'rc': 1}) for at in range(1, positions + 1)])
        # どれも strace を使うので、Mac では固定の一覧で未実施になる。
        self.assertTrue(set(items) <= check.MAC_FIXED)
        whens = lambda name: {fault.label() for fault in items[name]['case']['faults']}
        warned = whens('I:strace 警告の書き出しの故障 成功 溜めない')
        for kind in check.SINGLE_FAULTS:
            self.assertTrue({kind + ' when=1', kind + ' when=1..2'} <= warned)
        # 警告の write と、4 行の write k(2〜7)の 2 回の SIGINT。
        self.assertTrue({'SIGINT when=1..%d+%d' % (k, k - 1) for k in range(3, 8)} <= warned)
        detected = items['I:strace 警告(地域設定の置き換え)の書き出しの故障 溜める']['case']
        self.assertEqual((detected['env']['LC_ALL'], detected['err_sizes'], detected['reference_glibc']), ('', [128, 16], True))
        self.assertEqual({fault.label(): (fault.mode, fault.expect['rc'], fault.expect['err'], fault.expect['out']) for fault in detected['faults']},
                         dict({'SIGINT when=1': ('bytes', -2, 128, 'none'), 'SIGINT when=2': ('bytes', -2, 144, 'none')},
                              **{'%s when=%d' % (kind, at): ('bytes', 0, err, 'all') for kind in ('ENOSPC', 'EIO', 'EINTR') for at, err in ((1, 0), (2, 128))}))
        # 掃き出しは、すべての位置に 5 種類を 1 回ずつと、続けて 2 回・以後全部(成功と --help は 3〜7 回も)。
        swept = {fault.label() for fault in items['I:strace 書き込みの故障 成功 溜める']['case']['faults'](2)}
        self.assertTrue({'%s when=%d' % (kind, at) for kind in check.SINGLE_FAULTS for at in (1, 2)} <= swept)
        self.assertTrue({'ENOSPC when=1+', 'EIO when=2+', 'ENOSPC when=1..2', 'EIO when=2..8'} <= swept)
        # 値の欠けと未知の引数の EIO+SIGINT は全バイト、ほかの信号つきは安定した部分、信号なしは全バイト。
        modes = {(label, fault.kind): fault.mode for label in ('値の欠け', '未知の引数', '必須の欠け') for fault in check.sweep_faults(label)(1)}
        self.assertEqual((modes['値の欠け', 'EIO+SIGINT'], modes['未知の引数', 'EIO+SIGINT'], modes['必須の欠け', 'EIO+SIGINT']), ('bytes', 'bytes', 'stable'))
        self.assertEqual(modes['必須の欠け', 'EIO'], 'bytes')

    def test_a_fault_must_hit_exactly_the_aimed_writes(self):
        fault = check.Fault
        self.assertEqual([f.when() for f in (fault('EIO', 3), fault('EIO', 2, 3), fault('EIO', 1, 2, step=10), fault('EIO', 4, None))], ['3', '2..4', '1..11+10', '4+'])
        self.assertEqual((fault('EIO', 1, 2, step=10).targets(20), fault('EIO', 2, 3).targets(3), fault('EIO', 2, None).targets(4)), ([1, 11], [2, 3], [2, 3, 4]))
        lines = ['7 write(2</s/e>, "x", 1) = -1 EIO (Input/output error) (INJECTED)', '7 write(1</s/o>, "y", 1) = 1',
                 '7 --- SIGINT {si_signo=SIGINT, si_code=SI_KERNEL} ---', '7 write(2</s/e>, "z", 1) = 1']
        sequence, hits, _texts = check.write_records(lines)
        self.assertEqual((sequence, hits), ([('2', 'EIO'), ('1', 'ok'), ('2', 'ok')], [1, 2]))
        result = (0, b'', b'', sequence, hits, [])
        check.check_hits('x', fault('EIO+SIGINT', 1, 2), 'old', result)
        for wrong in (fault('EIO', 1), fault('EIO', 2, 2), fault('EIO', 9)):
            with self.assertRaises(check.Mismatch):
                check.check_hits('x', wrong, 'old', result)

    def test_dropping_the_second_write_of_the_warning_is_found(self):
        # わざと壊す形「警告の書き直しを落とす」。警告は、旧スクリプトが動く前に、処理系(C)が書く。旧スクリプトのコピーの書き換えでは変えられないので、
        # 本家 3.10.11 の実測の標準エラー(1 回目の write への `SIGINT` で、同じ 236 バイトの警告が 2 度 = 472 バイト)と、書き直しを落とした 236 バイトを、
        # 比較の関数へ直接渡す。
        warning = (b'Python runtime initialized with LC_CTYPE=C (a locale with default ASCII encoding), which may cause Unicode compatibility problems. '
                   b'Using C.UTF-8, C.utf8, or UTF-8 (if available) as alternative Unicode-compatible locales is recommended.\n')
        self.assertEqual((len(warning), len(warning * 2)), (236, 472))
        plain = self.write_result(0, b'{}\n', warning)[0]
        whole, dropped = self.write_result(0, b'{}\n', warning * 2), self.write_result(0, b'{}\n', warning)
        faults = next(item['case']['faults'] for item in check.plan() if item['name'] == 'I:strace 警告の書き出しの故障 成功 溜める')
        for label in ('SIGINT when=1', 'ENOSPC when=1', 'EIO when=1'):
            fault = next(fault for fault in faults if fault.label() == label)
            self.assertEqual(check.write_differences(fault, whole, whole, plain), [])
            found = check.write_differences(fault, whole, dropped, plain)
            self.assertTrue(found and found[0].startswith('標準エラー'), found)

    def test_going_on_after_a_failed_separator_is_found(self):
        # わざと壊す形「区切りの行の失敗の後も続ける」。連鎖の呼出履歴も処理系(C)が書くので、旧スクリプトのコピーでは変えられない。
        # 旧版の形(区切りの文が失敗したら、最後の改行だけ)と、後ろの呼出履歴まで続けた形を、比較の関数へ直接渡す。
        first = b'Traceback (most recent call last):\n  File "loop-startup.py", line 1, in main\nOSError: x\n'
        old, went_on = self.write_result(1, b'', first + b'\n'), self.write_result(1, b'', first + first)
        fault = check.Fault('ENOSPC', 1, 2, step=10)
        self.assertEqual(check.write_differences(fault, old, old, old[0]), [])
        self.assertTrue(check.write_differences(fault, old, went_on, old[0])[0].startswith('標準エラー'))

    def test_a_diagnostic_written_in_one_piece_is_found(self):
        # わざと壊す形「診断を 1 回にまとめて書く」。診断は処理系(C)が書くので、旧スクリプトのコピーでは変えられない。文が同じで区切りだけが違う 2 つの記録
        # (旧版の実測の 9 回と、1 回)を、比較の関数へ直接渡す。
        case = next(item['case'] for item in check.plan() if item['name'] == 'I:strace 設定の失敗の診断の書き出しの故障 PYTHONHASHSEED')
        self.assertEqual(case['sizes'], [20, 21, 2, 70, 1, 22, 14, 1, 1])
        text = b'x' * sum(case['sizes'])

        def side(sizes, first):
            lines = ['7 write(2</s/e>, "x", %d) = %s' % (size, first if index == 0 and first else size) for index, size in enumerate(sizes)]
            sequence, hits, texts = check.write_records(lines)
            return (1, b'', text, sequence, hits, texts), {}
        pieces, whole = side(case['sizes'], None), side([len(text)], None)
        self.assertEqual(check.write_sizes(pieces[0][5])[:2], [('2', 20, 20), ('2', 21, 21)])
        # すべての位置に、失敗だけの 3 種類(と、信号つき)が 1 回ずつある。どれも大きさまで比べる。
        faults = case['faults'](9)
        self.assertTrue({(kind, at) for kind in ('ENOSPC', 'EIO', 'EINTR', 'EAGAIN') for at in range(1, 10)} <= {(fault.kind, fault.first) for fault in faults})
        for fault in faults:
            self.assertEqual(fault.mode, 'sized')
            self.assertEqual(check.write_differences(fault, pieces, pieces, pieces[0]), [])
            self.assertTrue(check.write_differences(fault, pieces, whole, pieces[0]))
        # 回数が同じで、大きさだけが違うものも見つける。
        moved = side([21, 20] + case['sizes'][2:], None)
        self.assertEqual(len(check.write_differences(faults[0], pieces, moved, pieces[0])), 1)
        # 注入なしの並びの確かめも、まとめて書く側を不一致にする。
        tree = mock.Mock()
        tree.run = lambda who, fault=None: pieces if who == 'old' else whole
        tree.run_all = lambda faults: []
        problems, _text = check.write_faults_compared(tree, dict(case, contains=b''), [], check.Counter())
        self.assertTrue(any('固定値と違う' in problem and '(新)' in problem for problem in problems), problems)
        self.assertFalse(any('(旧)' in problem for problem in problems), problems)

    def test_a_formatted_warning_written_at_once_or_after_a_failure_is_found(self):
        # わざと壊す形「地域設定の置き換えの警告を 1 回で書く」と「最初の 128 バイトの失敗の後も書く」。警告は処理系(C)が書くので、記録を比較の関数へ直接渡す。
        case = next(item['case'] for item in check.plan() if item['name'] == 'I:strace 警告(地域設定の置き換え)の書き出しの故障 溜める')
        text = b'Python detected LC_CTYPE=C'.ljust(144, b'x')

        def side(sizes):
            lines = ['7 write(2</s/e>, "x", %d) = %d' % (size, size) for size in sizes] + ['7 write(1</s/o>, "x", 900) = 900']
            return (0, b'out', text, *check.write_records(lines)), {}

        def problems(old, new):
            tree = mock.Mock()
            tree.run = lambda who, fault=None: old if who == 'old' else new
            tree.run_all = lambda faults: []
            return check.write_faults_compared(tree, case, [], check.Counter())[0]
        staged, whole = side([128, 16]), side([144])
        self.assertEqual(problems(staged, staged), [])
        self.assertTrue(any('固定値と違う' in problem and '(新)' in problem for problem in problems(staged, whole)))
        # 旧新が同じ区切りでも、基準の形でなければ不一致。
        self.assertEqual(len(problems(whole, whole)), 2)
        fault = next(fault for fault in case['faults'] if fault.label() == 'ENOSPC when=1')
        stopped, went_on = self.write_result(0, b'out', b''), self.write_result(0, b'out', text[128:])
        self.assertEqual(check.write_differences(fault, stopped, stopped, staged[0]), [])
        self.assertTrue(check.write_differences(fault, stopped, went_on, staged[0]))

    def test_another_glibc_fails_the_cases_that_depend_on_it_with_the_reason(self):
        self.assertIsNone(check.glibc_problem('2.39'))
        for version in ('2.35', '2.36', '2.41', ''):
            self.assertIn('基準の glibc 2.39 でない', check.glibc_problem(version))
        items = [item for item in check.plan() if item['case'].get('reference_glibc')]
        self.assertEqual(len(items), 2)
        counter = check.Counter()
        with mock.patch.object(check, 'MATCH', []), mock.patch.object(check, 'glibc_version', lambda: '2.35'), mock.patch.object(check, 'MAC_FIXED', frozenset()), \
                mock.patch.object(check, 'WriteTree', side_effect=AssertionError('流さない')):
            for item in items:
                check.compare_writes(None, item['case'], counter, 'I')
        self.assertEqual((counter.ok, len(counter.failed), counter.skipped), (0, 2, []))
        self.assertTrue(all('基準の glibc 2.39 でない(この機械は 2.35)' in detail for _name, detail in counter.failed))

    def test_a_fault_that_hits_a_bytecode_file_is_found(self):
        failed = ' = -1 ENOSPC (No space left on device) (INJECTED)'
        good = ['7 write(5</l/a.pyc>, "x", 1) = 1', '7 write(2<pipe:[7]>, "x", 1)' + failed]
        wrong = ['7 write(5</l/__pycache__/utf_8_sig.cpython-310.pyc.1>, "x", 1)' + failed, '7 write(2<pipe:[7]>, "x", 1) = 1']
        self.assertEqual(check.fail_aim_problems('旧', good), [])
        self.assertEqual(len(check.fail_aim_problems('旧', wrong)), 1)

    def test_a_fault_that_hits_nothing_or_a_different_number_of_times_is_found(self):
        hit = ['7 write(2<pipe:[7]>, "x", 1) = -1 ENOSPC (No space left on device) (INJECTED)']
        miss = ['7 write(2<pipe:[7]>, "x", 1) = 1']
        self.assertEqual(check.fault_count_problems('書き出しの失敗', hit, hit), [])
        self.assertEqual(len(check.fault_count_problems('書き出しの失敗', miss, miss)), 1)
        self.assertEqual(len(check.fault_count_problems('書き出しの失敗', hit, hit + hit)), 1)
        self.assertEqual(len(check.fault_count_problems('書き出しの失敗', hit, miss)), 2)
        # 当たらないと決まった 2 件は、計画に実際にある名前で、旧新とも 0 回なら合格にする。
        cases = [item['case'] for item in check.plan() if item['case'].get('fail') and item['case'].get('strace')]
        self.assertLessEqual(set(check.FAULT_NEVER_HITS), {case['name'] for case in cases})
        for name in check.FAULT_NEVER_HITS:
            self.assertEqual(check.fault_count_problems(name, miss, miss), [])
            self.assertEqual(len(check.fault_count_problems(name, hit, miss)), 1)

    def test_the_library_is_warmed_once_with_bytecode_writing_on_and_compared_with_it_off(self):
        self.assertEqual(check.BASE_ENV['PYTHONDONTWRITEBYTECODE'], '1')
        # 変数そのものを試す事例は無い(あれば、比べる起動の環境で意味が変わる)。
        self.assertEqual([item['name'] for item in check.plan() if 'PYTHONDONTWRITEBYTECODE' in (item['case'].get('env') or {})], [])
        result = mock.Mock(timed_out=False, returncode=0, stderr=b'')
        with mock.patch.object(check.support_native, 'run_command', return_value=result) as run:
            check.warm_bytecode()
        self.assertEqual(run.call_count, 1)
        self.assertNotIn('PYTHONDONTWRITEBYTECODE', run.call_args.kwargs['env'])
        result.returncode = 1
        with mock.patch.object(check.support_native, 'run_command', return_value=result), self.assertRaises(check.Mismatch):
            check.warm_bytecode()

    def test_the_entry_refuses_to_go_on_when_the_randomizing_cannot_be_stopped(self):
        launch = check.load(check.LAUNCH, 'r4l_launch_tested')

        def kernel(state, allowed=True):
            def personality(value):
                before = state[0]
                if value != launch.PERSONALITY_QUERY:
                    if not allowed:
                        return -1
                    state[0] = value
                return before
            return personality
        state = [0x8]
        launch.stop_randomizing(kernel(state))
        self.assertEqual(state, [0x8 | launch.ADDR_NO_RANDOMIZE])
        for refused in (kernel([0], allowed=False), lambda value: -1, lambda value: 0):
            with self.assertRaises(SystemExit) as raised:
                launch.stop_randomizing(refused)
            self.assertTrue(str(raised.exception).encode().startswith(check.NO_RANDOMIZE_FAILED))

    def test_every_shot_and_every_recording_runs_without_randomizing(self):
        shots, seen = object.__new__(check.Shots), []
        shots.name, shots.sides = 'x', {'旧版': ('old', {}), 'Rust': ('new', {})}
        shots.runner = mock.Mock()
        shots.runner.run = lambda who, case, root, args: seen.append((who, case.get('no_randomize'))) or (0, b'', b'', [], None)
        tree = mock.Mock(case={'env': {}}, root='/x', before={})
        with mock.patch.object(check, 'tree_state', lambda root: {}), mock.patch.object(check, 'created_files', lambda a, b: {}), \
                mock.patch.object(check, 'remove_created', lambda a, b: None), mock.patch.object(check.trace, 'after_last_execve', lambda lines: lines):
            for side in shots.sides:
                shots.launch(tree, side, [])
        self.assertEqual(seen, [('old', True), ('new', True)])

    def test_the_write_comparison_sees_each_part_and_checks_the_aim(self):
        fault, plain = check.Fault('EIO', 1), self.write_result(0, b'all', b'')[0]
        old = self.write_result(0, b'all', b'e')
        for new in (self.write_result(1, b'all', b'e'), self.write_result(0, b'al', b'e'), self.write_result(0, b'all', b'f'), (old[0], {'/x': (0o600, b'')}),
                    ((0, b'all', b'e', [('2', 'EIO')], [1], []), {})):
            self.assertEqual(len(check.write_differences(fault, old, new, plain)), 1)
        # 信号つきは、標準エラーの最後の行だけ(write の並びは見ない)。
        stable = check.Fault('SIGINT', 1)
        self.assertEqual(check.write_differences(stable, self.write_result(0, b'', b'a\nz\n'), self.write_result(0, b'', b'b\nz\n'), plain), [])
        self.assertEqual(len(check.write_differences(stable, self.write_result(0, b'', b'a\nz\n'), self.write_result(0, b'', b'a\ny\n'), plain)), 1)
        # 旧版が狙った形でなければ、旧新が同じでも失敗。
        aimed = check.Fault('EIO', 1, expect={'rc': 1, 'err': 2, 'out': 'none'})
        self.assertEqual(len(check.write_differences(aimed, old, old, plain)), 3)

    def test_the_stacked_signals_are_checked_for_safety_only(self):
        side = lambda code, files=(): ((code, b'', b'', [], [], []), dict(files))
        saved, other = {'/s/a': (0o600, b'1')}, {'/s/a': (0o600, b'2')}
        self.assertEqual(check.stacked_problems('x', side(0), side(0)), ([], []))
        # 終わり方の違いは一覧に出すだけ。失敗の旧版に対して 0 で終わる Rust は不一致。
        self.assertEqual(check.stacked_problems('x', side(-2), side(1)), ([], ['x: 旧 -2 / 新 1']))
        self.assertEqual(len(check.stacked_problems('x', side(-2), side(0))[0]), 1)
        # 保存ファイル: 旧版に無い物・中身の違う物は不一致。旧版だけが残した物は一覧に出す。
        self.assertEqual(len(check.stacked_problems('x', side(0), side(0, saved))[0]), 1)
        self.assertEqual(len(check.stacked_problems('x', side(0, saved), side(0, other))[0]), 1)
        self.assertEqual(check.stacked_problems('x', side(0, saved), side(0)), ([], ['x: 旧版は保存ファイルを残し、Rust は残さない(1 個)']))

    def test_the_exception_for_a_single_sigint_while_loading_accepts_exactly_one_shape(self):
        plain = b'{"json": 1}\n'
        shown = (b'Exception ignored in: <function _remove_dead_weakref at 0x1>\nTraceback (most recent call last):\n'
                 b'  File "x", line 1, in f\nKeyboardInterrupt: \n')
        old, new = (0, plain, shown, {}), (-2, b'', b'Traceback (most recent call last):\nKeyboardInterrupt\n', {})
        saved = {'/s/a': (0o600, b'1')}
        self.assertEqual(check.load_interrupt_verdict(True, old, new, plain), ([], True))
        # 旧版の `--bind` は、続けて動けば保存ファイルを作る。
        self.assertEqual(check.load_interrupt_verdict(True, old[:3] + (saved,), new, plain), ([], True))
        wrong = {
            '旧版に Exception ignored in が無い終了コード 0': (True, (0, plain, b'KeyboardInterrupt\n', {}), new),
            '旧版に KeyboardInterrupt の行が無い': (True, (0, plain, shown.replace(b'KeyboardInterrupt', b'ValueError'), {}), new),
            '旧版の標準出力が違う': (True, (0, b'', shown, {}), new),
            'Rust の標準出力が空でない': (True, old, (-2, plain, new[2], {})),
            'Rust がロックか保存ファイルを残す': (True, old, new[:3] + (saved,)),
            '読み込みの間の外': (False, old, new),
        }
        wrong.update({'旧版の終了コード %d' % code: (True, (code, plain, shown, {}), new) for code in (1, 2, 20, 120)})
        wrong.update({'Rust の終了コード %d' % code: (True, old, (code, b'', new[2], {})) for code in (0, 1, 20)})
        for label, (inside, one, other) in wrong.items():
            with self.subTest(label):
                problems, exception = check.load_interrupt_verdict(inside, one, other, plain)
                self.assertTrue(problems)
                self.assertFalse(exception)
        # 旧版も `SIGINT` で終わるなら例外ではなく、終わり方(標準出力・最後の行・残ったファイル)を比べる。
        self.assertEqual(check.load_interrupt_verdict(True, new, new, plain), ([], False))
        self.assertEqual(len(check.load_interrupt_verdict(True, (-2, b'', b'other\n', {}), new, plain)[0]), 1)

    def test_the_output_around_a_sigint_is_all_or_nothing_in_order(self):
        shot = lambda output, code=-2: ('p', None, (code, output, b'KeyboardInterrupt\n', {}))
        split = lambda *outputs: [len(part) for part in check.split_by_output('Rust', [shot(o) for o in outputs], b'all\n')]
        self.assertEqual(split(b'', b'', b'all\n'), [2, 1, 0])
        self.assertEqual(split(b'', b'all'), [2, 0, 1])
        self.assertEqual(split(b'all\n', b''), [1, 1, 1])
        self.assertEqual(check.interrupted_problems('x', shot(b'')[2], {}), [])
        for code in (0, 1, 20, 120):
            self.assertEqual(len(check.interrupted_problems('x', shot(b'', code)[2], {})), 1)
        self.assertEqual(len(check.interrupted_problems('x', shot(b'')[2], {'/s/a': (0o600, b'1')})), 1)
        self.assertEqual(len(check.interrupted_problems('x', (-2, b'', b'ERROR\n', {}), {})), 1)
        # 既定に戻した所で当たったら、`KeyboardInterrupt` は書かれず、標準エラーは注入なしと同じ。
        self.assertEqual(check.interrupted_problems('x', (-2, b'', b'ERROR\n', {}), {}, b'ERROR\n'), [])
        self.assertEqual(len(check.interrupted_problems('x', shot(b'')[2], {}, b'ERROR\n')), 1)

    def test_an_injected_sigint_must_land_on_the_recorded_call(self):
        call = lambda text: '10 ' + text
        signal_line = call('--- SIGINT {si_signo=SIGINT, si_code=SI_KERNEL} ---')
        recorded = [call('brk(0x1) = 0x1'), call('close(3</a>) = 0'), call('brk(0x2) = 0x2'), call('brk(0x3) = 0x3')]
        self.assertEqual(check.hit_line(recorded, 2, recorded[:3] + [signal_line]), 2)
        # 当たらない・1 つ前に当たる・目印の `close` の前後がずれる・2 回届く。
        self.assertIsNone(check.hit_line(recorded, 2, recorded))
        self.assertIsNone(check.hit_line(recorded, 2, recorded[:1] + [signal_line]))
        self.assertIsNone(check.hit_line(recorded, 2, [recorded[0], recorded[2], signal_line, recorded[1]]))
        self.assertIsNone(check.hit_line(recorded, 2, recorded[:3] + [signal_line, signal_line]))

    # Rust の 2 本のスレッドの記録(実際の記録を短くしたもの)。10 が主スレッド、11 が本体のスレッド。
    THREADS = [
        '10 munmap(0x9, 9) = 0',
        '10 rt_sigprocmask(SIG_BLOCK, [INT], [], 8) = 0',
        '10 rt_sigprocmask(SIG_BLOCK, ~[RTMIN RT_1 RT_2], [INT], 8) = 0',
        '10 clone(child_stack=0x1, flags=CLONE_VM, parent_tid=[11]) = 11',
        '11 rt_sigprocmask(SIG_SETMASK, [INT],  <unfinished ...>',
        '10 rt_sigprocmask(SIG_SETMASK, [INT], NULL, 8) = 0',
        '11 <... rt_sigprocmask resumed>NULL, 8) = 0',
        '10 futex(0x2, FUTEX_WAIT_PRIVATE, 2, NULL <unfinished ...>',
        '11 rt_sigprocmask(SIG_SETMASK, [], NULL, 8) = 0',
        '11 rt_sigaction(SIGINT, {sa_handler=0x5, sa_mask=[], sa_flags=0}, NULL, 8) = 0',
        '11 munmap(0x3, 4096) = 0',
        '11 write(1<pipe:[7]>, "x", 1) = 1',
        '11 rt_sigaction(SIGINT, {sa_handler=SIG_DFL, sa_mask=[], sa_flags=0}, NULL, 8) = 0',
        '11 munmap(0x4, 16384) = 0',
        '11 rt_sigprocmask(SIG_BLOCK, ~[RTMIN RT_1 RT_2], [], 8) = 0',
        '11 futex(0x2, FUTEX_WAKE_PRIVATE, 1) = 1',
        '10 <... futex resumed>) = 0',
        '11 exit(0) = ?',
        '11 +++ exited with 0 +++',
        '10 munmap(0x6, 134230016) = 0',
        '10 rt_sigprocmask(SIG_SETMASK, [], NULL, 8) = 0',
        '10 munmap(0x7, 4096) = 0',
        '10 exit_group(0) = ?',
        '10 +++ exited with 0 +++']

    def threads(self, *changes):
        text = '\n'.join(self.THREADS)
        for old, new in changes:
            self.assertEqual(text.count(old), 1, old)
            text = text.replace(old, new)
        return check.trace.join_unfinished(text.split('\n'))

    def test_split_calls_are_joined_and_the_masks_follow_each_thread(self):
        lines = self.threads()
        self.assertEqual(len(lines), len(self.THREADS) - 2)
        self.assertFalse([line for line in lines if 'unfinished' in line or 'resumed' in line])
        # 終わった所の 1 行にまとめる: 主スレッドの待ちは、本体のスレッドが起こした後。
        self.assertGreater(next(i for i, line in enumerate(lines) if 'FUTEX_WAIT' in line), next(i for i, line in enumerate(lines) if 'FUTEX_WAKE' in line))
        masks = dict(zip(lines, check.trace.signal_masks(lines)))
        self.assertEqual(masks['10 munmap(0x9, 9) = 0'], '[]')
        self.assertEqual(masks['11 munmap(0x3, 4096) = 0'], '[]')
        self.assertEqual(masks['10 munmap(0x6, 134230016) = 0'], '[INT]')
        self.assertEqual(masks['10 munmap(0x7, 4096) = 0'], '[]')
        for mask, held in (('[]', False), ('[INT]', True), ('[HUP INT]', True), ('[HUP]', False), ('~[RTMIN RT_1]', True), ('~[INT]', False)):
            self.assertEqual(check.trace.holds_sigint(mask), held, mask)
        self.assertEqual(check.trace.changed_mask('[HUP INT]', 'SIG_UNBLOCK', '[INT]'), '[HUP]')
        self.assertEqual(check.trace.changed_mask('[HUP]', 'SIG_BLOCK', '[INT]'), '[HUP INT]')

    def test_the_mask_judge_passes_the_right_form_and_finds_the_three_ways_to_break_it(self):
        back = '10 rt_sigprocmask(SIG_SETMASK, [], NULL, 8) = 0'
        body_back = '11 rt_sigprocmask(SIG_SETMASK, [], NULL, 8) = 0'
        held = [(back, back.replace('[]', '[INT]')), (body_back, body_back.replace('[]', '[INT]'))]
        # 正しい形: `SIGINT` を止めない起動と、止めた起動。
        self.assertEqual(check.mask_problems(self.threads()), [])
        self.assertEqual(check.mask_problems(self.threads(*held), '[INT]'), [])
        broken = {
            '主スレッドで SIGINT を止めない': ('[]', [('10 rt_sigprocmask(SIG_BLOCK, [INT], [], 8) = 0', '10 getpid() = 10'),
                                      ('11 rt_sigprocmask(SIG_SETMASK, [INT],', '11 rt_sigprocmask(SIG_SETMASK, [],'),
                                      ('10 rt_sigprocmask(SIG_SETMASK, [INT],', '10 rt_sigprocmask(SIG_SETMASK, [],')], '作る前に SIGINT を止めていない'),
            'join の後に戻さない': ('[]', [(back, '10 getpid() = 10')], '終わる時に'),
            '受け継いだマスクを変える(本体のスレッドで無条件に外す)': ('[INT]', held[:1], '本体のスレッドが、受け継いだ形'),
            '受け継いだマスクを変える(主スレッドで無条件に外す)': ('[INT]', held[1:], '終わる時に'),
            '主スレッドが先に外す': ('[]', [('10 rt_sigprocmask(SIG_SETMASK, [INT],', '10 rt_sigprocmask(SIG_SETMASK, [],')], '終わりより前に'),
            'スレッドを作らない': ('[]', [('10 clone(', '10 getpid(')], 'スレッドを作る'),
        }
        for label, (inherited, changes, expected) in broken.items():
            with self.subTest(label):
                self.assertIn(expected, '\n'.join(check.mask_problems(self.threads(*changes), inherited)))

    def test_the_held_judge_passes_the_ordinary_result_and_finds_a_death_by_the_pending_signal(self):
        plain = (0, b'out\n', b'', {})
        self.assertEqual(check.held_problems(plain, plain, plain), [])
        for wrong in ((-2, b'', b'', {}), (0, b'', b'', {}), (0, b'out\n', b'x', {}), (0, b'out\n', b'', {'/s/a': (0o600, b'')})):
            self.assertEqual(len(check.held_problems(plain, plain, wrong)), 1)
            self.assertEqual(len(check.held_problems(plain, wrong, plain)), 1)

    def test_the_aimed_thread_and_the_place_where_a_held_signal_lands(self):
        lines = self.threads()
        at = lambda text, source=lines: next(i for i, line in enumerate(source) if line.startswith(text))
        hit = lambda pid, index, source=lines: source[:index + 1] + ['%d --- SIGINT {si_signo=SIGINT, si_code=SI_KERNEL} ---' % pid]
        # 本体のスレッドの位置: すぐ届く。
        body, target = at('11 munmap(0x4'), at('11 munmap(0x4')
        self.assertEqual(check.hit_line(lines, target, hit(11, body)), body)
        # 主スレッドの位置: 止めているので、止めを外した `rt_sigprocmask` で届く。その前後では当たりにしない。
        main, back, after = at('10 munmap(0x6'), at('10 rt_sigprocmask(SIG_SETMASK, []'), at('10 munmap(0x7')
        self.assertEqual(check.hit_line(lines, main, hit(10, back)), back)
        self.assertIsNone(check.hit_line(lines, main, hit(10, main)))
        self.assertIsNone(check.hit_line(lines, main, hit(10, after)))
        self.assertEqual(check.hit_line(lines, after, hit(10, after)), after)
        # もう 1 本のスレッドに届いたら、当たりにしない。
        self.assertIsNone(check.hit_line(lines, main, hit(11, body)))
        # 同じ番号が、もう 1 本で先に届く位置: 主スレッドの 2・3 回目の munmap は、本体の 2 回目に当たる。本体の 1 回目は、主スレッドの 1 回目(止める前)に当たる。
        self.assertEqual([check.collides(lines, at(text)) for text in ('11 munmap(0x3', '11 munmap(0x4', '10 munmap(0x6', '10 munmap(0x7')], [True, False, True, False])
        # 待ち(futex)は、本体の 1 回目(起こす側)にも当たるが、そこからは止めたまま終わるので、届かない。
        self.assertFalse(check.collides(lines, at('10 futex')))

    def test_the_edge_windows_cover_both_threads_and_count_what_no_signal_can_reach(self):
        lines = self.threads()
        windows = check.edge_windows('new', lines, '/tmp/x')
        shown = lambda name: [lines[index].split('(')[0] + ('' if 'SIG_BLOCK' not in lines[index] else ' SIG_BLOCK') for index in windows[name]]
        self.assertEqual(shown('後'), ['11 write', '11 rt_sigaction'])
        self.assertEqual(shown('既定'), ['11 munmap', '10 futex', '10 munmap', '10 rt_sigprocmask', '10 munmap'])
        self.assertEqual(shown('除外'), ['11 rt_sigprocmask SIG_BLOCK', '11 futex', '11 exit', '10 exit_group'])
        # `join` の 2 つ目の待ちは、有っても無くても、位置にも数にも入れない。
        more = lines[:]
        more.insert(next(i for i, line in enumerate(lines) if line.startswith('10 munmap(0x6')), '10 futex(0x8, FUTEX_WAIT, 11, NULL) = 0')
        again = check.edge_windows('new', more, '/tmp/x')
        self.assertEqual([len(again[name]) for name in ('後', '既定', '除外')], [2, 5, 4])
        old = ['10 write(1<pipe:[7]>, "x", 1) = 1', '10 rt_sigaction(SIGINT, {sa_handler=SIG_DFL, sa_mask=[]}, NULL, 8) = 0', '10 munmap(0x1, 1) = 0', '10 exit_group(0) = ?']
        self.assertEqual({name: check.edge_windows('old', old, '/tmp/x')[name] for name in ('後', '既定', '除外')}, {'後': [0, 1], '既定': [2], '除外': [3]})

    def recorder(self, records, plain=(0, b'x', b'', {})):
        """起動の代わりに `records` を順に返す(尽きたら最後のものを返し続ける)`Shots`。"""
        shots, tree, launched = object.__new__(check.Shots), mock.Mock(root='/tmp/x'), []
        shots.name, shots.sides, shots.recorded, shots.plains = 'x', {'Rust': ('new', {})}, {}, {}
        shots.windows = lambda _side, lines, root: check.edge_windows('new', lines, root)

        def launch(_tree, _side, _args, padding='none'):
            launched.append(padding)
            return plain, records[min(len(launched), len(records)) - 1]
        shots.launch = launch
        return shots, tree, launched

    def test_only_a_missing_join_wait_is_recorded_again_up_to_the_limit(self):
        good = self.threads()
        wait = next(line for line in good if 'FUTEX_WAIT_PRIVATE' in line)
        missing = [line for line in good if line != wait]
        # `join` の 2 つ目の待ちだけの記録も、1 つ目が無い記録。
        second = [line.replace('FUTEX_WAIT_PRIVATE, 2', 'FUTEX_WAIT, 11') for line in good]
        for paddings in (('none',), ('none', 'main'), ('none', 'body'), ('none', None)):
            def go(shots, tree):
                for padding in paddings:
                    shots.check_untouched(tree, 'Rust') if padding is None else shots.record(tree, 'Rust', padding)
            with self.subTest(paddings):
                # 1 回目は待ちが無く、2 回目はある: 続ける。どの経路(最初・回数ずらし・指定なし)でも同じ。
                before = [good] * (len(paddings) - 1)
                for bad in (missing, second):
                    shots, tree, launched = self.recorder(before + [bad, good])
                    go(shots, tree)
                    self.assertEqual(launched, list(paddings) + [paddings[-1]])
                # いつも無い: 上限で、今までと同じ文の不合格。
                shots, tree, launched = self.recorder(before + [missing])
                with self.assertRaisesRegex(check.Mismatch, '^主スレッドの join の待ちが記録に無い$'):
                    go(shots, tree)
                self.assertEqual(launched, list(paddings[:-1]) + [paddings[-1]] * check.LOAD_ATTEMPTS)
                # ほかの問題: 記録し直さずに不合格。
                without = lambda text: [line for line in good if text not in line]
                for expected, broken in (('出力の write が記録に無い', without('11 write(')), ('SIGINT を既定に戻す rt_sigaction が記録に無い', without('sa_handler=SIG_DFL')),
                                         ('終わる時に', without('10 rt_sigprocmask(SIG_SETMASK, [], NULL')), ('終わりに信号を止める形でない', without('11 rt_sigprocmask(SIG_BLOCK'))):
                    shots, tree, launched = self.recorder(before + [broken, good])
                    with self.assertRaisesRegex(check.Mismatch, expected) as caught:
                        go(shots, tree)
                    self.assertNotIsInstance(caught.exception, check.MissingWait)
                    self.assertEqual(launched, list(paddings))

    CALLS = ['10 rt_sigaction(SIGINT, 0x1) = 0', '10 ioctl(1, 0x1) = 0', '10 mmap(0x1, 1) = 0', '10 munmap(0x1, 1) = 0']
    TRACE = b'Traceback (most recent call last):\nKeyboardInterrupt\n'

    def shots(self, outputs, heads=None):
        """読み込みの間の 4 つの位置の結果。`outputs` は標準出力、`heads` は標準エラーの、最初の `Traceback` より前。"""
        return [('%d p' % index, (self.CALLS, index, [], ''), (-2, output, head + self.TRACE, {}))
                for index, (output, head) in enumerate(zip(outputs, heads or [b''] * 4))]

    def test_the_output_while_loading_is_empty_except_after_help_is_buffered(self):
        full = b'all\n'
        judge = lambda outputs, is_help, who='new': check.load_side_problems('Rust', who, self.shots(outputs), full, b'', is_help)
        for who in ('old', 'new'):
            for is_help in (False, True):
                early, late, problems = judge([b''] * 4, is_help, who)
                self.assertEqual((len(early), len(late), problems), (4, 0, []))
        # `--help` の、最後の `ioctl` より後の、記憶域の確保と解放だけが、溜めた後になれる。ほかの出力では、同じ形でも不一致。
        early, late, problems = judge([b'', b'', full, full], True)
        self.assertEqual((len(early), len(late), problems), (2, 2, []))
        self.assertTrue(judge([b'', b'', full, full], False)[2])
        for outputs in ([b'', full, full, full], [full] * 4, [b'', b'', full, b''], [b'', b'', b'al', full]):
            self.assertTrue(judge(outputs, True)[2], outputs)
        # 標準出力を全部に差し替えた形は、どの事例でも不一致。
        for is_help in (False, True):
            self.assertIn('溜める前の位置が無い', '\n'.join(judge([full] * 4, is_help)[2]))

    def test_the_error_output_before_the_traceback_is_empty_or_the_whole_warning(self):
        # `LC_ALL=C` の起動の警告(旧版の実測 236 バイト)。
        warning = (b'Python runtime initialized with LC_CTYPE=C (a locale with default ASCII encoding), which may cause Unicode compatibility problems. '
                   b'Using C.UTF-8, C.utf8, or UTF-8 (if available) as alternative Unicode-compatible locales is recommended.\n')
        self.assertEqual(len(warning), 236)
        self.assertEqual(check.RUNTIME_WARNING.match(warning + b'usage: x\n').group(), warning)
        judge = lambda heads, given=warning: check.load_side_problems('Rust', 'new', self.shots([b''] * 4, heads), b'all\n', given, False)[2]
        # 警告ありの使い方の誤りの正しい形: 警告だけ(使い方の行はまだ出ない)。
        for heads in ([warning] * 4, [b'', warning, warning, warning], [b''] * 4):
            self.assertEqual(judge(heads), [])
        self.assertEqual(judge([b''] * 4, b''), [])
        usage = b'usage: loop-startup.py [-h]\n'
        for label, heads in (('余分な行', [b'', warning, warning, warning + b'x\n']), ('使い方の行', [b'', b'', b'', usage]), ('警告と使い方の行', [warning] * 3 + [warning + usage]),
                             ('壊した ERROR [', [b'', b'', b'ERROR [', b'']), ('ERROR の行', [b'ERROR [startup-state] x\n'] * 4), ('途中までの警告', [b'', warning[:100], warning, warning]),
                             ('警告が 2 回', [b'', warning, warning * 2, warning]), ('警告の後に空へ戻る', [b'', warning, b'', warning])):
            with self.subTest(label):
                self.assertTrue(judge(heads))
        # 警告なしの起動に警告が出たら不一致。
        self.assertTrue(judge([b'', warning, warning, warning], b''))
        # 出力の前後: 旧版の同じ所と、並び(続いた同じ値は 1 つ)が同じ。
        self.assertEqual(check.edge_head_problems('前', [b'', b''], [b'']), [])
        self.assertEqual(check.edge_head_problems('後', [b'', b'e\n'], [b'', b'', b'e\n']), [])
        for old, new in (([b''], [b'x']), ([b'', b'e\n'], [b'e\n']), ([b'e\n'], [b'e\n', b''])):
            self.assertTrue(check.edge_head_problems('後', old, new))

    # ------------------------------------------------------------ 待たずに書くパイプ

    def test_the_blocked_pipe_cases_cover_every_length_and_space(self):
        cases = check.blocked_cases(check.BLOCKED_PLACEHOLDER)
        names = [case['name'] for case in cases]
        self.assertEqual((len(names), len(set(names))), (80, 80))
        spaces = lambda what: sorted(case['space'] for case in cases if ' %s 空き' % what in case['name'])
        for length in (4096, 4097, 8191, 8192, 8193, 8194, 12289, 12290):
            self.assertEqual(spaces('JSON %d バイト' % length), [0, 0, 4096, 4096, 8192, 8192])
        self.assertEqual(spaces('短い成功'), [0, 0, 10, 10, 4096, 4096, 8192, 8192])
        self.assertEqual(spaces('--help'), [0, 0, 10, 10, 4096, 4096])
        self.assertEqual(spaces('地域設定の警告(後ろは成功)'), [0, 0])
        for what in ('ERROR の行', '使い方の誤り'):
            self.assertEqual(spaces(what), [0, 0, 4096, 4096])
        self.assertEqual(spaces(check.BLOCKED_DIRECTORY), [0, 0, 10, 10])
        directory = [(case['stdout'], case['blocked'], case['rc']) for case in cases if check.BLOCKED_DIRECTORY in case['name']]
        self.assertEqual(directory, [('dir:/tmp', 'stderr', 1)] * 4)
        self.assertEqual(sum('rc' in case for case in cases), 4)
        # Mac で流すのは、長さを決めない満杯の事例。
        self.assertEqual(len([name for name in names if name not in check.MAC_FIXED]), 14)

    def test_the_blocked_lengths_are_hit_exactly(self):
        model = lambda length, state_length: 800 + 4 * (length + (length + 199) // 200) + 3 * state_length
        found = check.solve_blocked_lengths(None, measure=model)
        self.assertEqual({target: model(*pair) for target, pair in found.items()}, {target: target for target in check.BLOCKED_LENGTHS})
        with self.assertRaises(check.Mismatch):
            check.solve_blocked_lengths(None, measure=lambda length, state_length: 800 + 5 * length)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'パイプの大きさを決められるのは Linux だけ')
    def test_a_filled_pipe_has_exactly_the_given_space(self):
        folder = tempfile.mkdtemp(prefix='r4l-selftest-')
        try:
            for space, first, taken in ((0, 1, None), (10, 11, None), (10, 10, 10), (4096, 8192, 4096), (4096, 4097, 4096), (8192, 8192, 8192)):
                with self.subTest(space=space, first=first):
                    path = os.path.join(folder, 'pipe')
                    os.mkfifo(path)
                    read_end, filled = check.fill_pipe(path, space)
                    write_end = os.open(path, os.O_WRONLY | os.O_NONBLOCK)
                    try:
                        if taken is None:
                            self.assertRaises(BlockingIOError, os.write, write_end, b'x' * first)
                        else:
                            self.assertEqual(os.write(write_end, b'x' * first), taken)
                        os.close(write_end)
                        write_end = None
                        self.assertEqual(check.drain_pipe(read_end), b'.' * filled + b'x' * (taken or 0))
                    finally:
                        if write_end is not None:
                            os.close(write_end)
                        os.close(read_end)
                        os.unlink(path)
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def test_the_blocked_judge_checks_the_aim_and_every_byte(self):
        case = {'blocked': 'stdout', 'space': 0, 'env': {}}
        plain = (0, b'out\n', b'')
        note = b"Exception ignored in: <x>\nBlockingIOError: [Errno 11] write could not complete without blocking\n"
        old = (120, b'', note, [('1', 4, 'EAGAIN')])
        self.assertEqual(check.blocked_problems(case, old, old, plain), [])
        for index, value in enumerate((0, b'out\n', b'', [])):
            self.assertEqual(len(check.blocked_problems(case, old, old[:index] + (value,) + old[index + 1:], plain)), 1)
        # 旧版が狙った形でない(詰まっていない・終了コードが違う)なら、旧新が同じでも不一致。
        for wrong in ((0, b'out\n', b'', []), (1,) + old[1:], old[:2] + (b'',) + old[3:]):
            self.assertTrue(check.blocked_problems(case, wrong, wrong, plain))
        unbuffered = dict(case, env={'PYTHONUNBUFFERED': '1'}, space=10)
        newline = (0, b'\n', b'', [('1', 40, 'EAGAIN'), ('1', 1, 1)])
        self.assertEqual(check.blocked_problems(unbuffered, newline, newline, plain[:1] + (b'x' * 40 + b'\n', b'')), [])

    def test_the_hooks_wrapper_does_not_write_bytecode_into_the_work_tree(self):
        self.assertIn('sys.dont_write_bytecode = True', (HERE / 'loop_startup_hooks.py').read_text(encoding='utf-8'))

    def test_the_hooks_file_form_is_the_same_on_both_sides(self):
        # Rust の `faults.rs` と旧版の包み(`loop_startup_hooks.py`)が受ける欄が同じ(文書の欄を、どちらのソースも使っている)。
        rust = (HERE.parent / 'crates/cli/src/commands/loop_startup/faults.rs').read_text(encoding='utf-8')
        python = (HERE / 'loop_startup_hooks.py').read_text(encoding='utf-8')
        for key in ('clock', 'clock_log_hex', 'rules', 'suffix_hex', 'nth', 'phase', 'effects', 'rename', 'remove', 'mkfifo', 'mkdir',
                    'write_file', 'symlink', 'fail', 'interrupt', 'partial', 'from_hex', 'to_hex', 'path_hex', 'data_hex', 'target_hex', 'errno', 'bytes'):
            self.assertIn(key, rust)
            self.assertIn(key, python)


# ---------------------------------------------------------------- コピーによる自己検査

# 入口はシェルにする。Python にすると、入口の Python も地域設定の警告を書き、コピーの側だけ警告が 1 回多くなる。
FIXTURE_SOURCE = '''#!/bin/sh
script="${{0%/*}}/loop-startup.py"
if [ -n "$DEV_WORKFLOW_R4L_TEST_HOOKS" ]; then
    exec "{python}" "{runner}" "$script" "$DEV_WORKFLOW_R4L_TEST_HOOKS" "$@"
fi
exec "{python}" "$script" "$@"
'''


def make_copy(root, replacements=()):
    """旧スクリプトを書き換えたコピーと、それを動かす入口を、専用フォルダに作る。行番号は変えない。"""
    folder = Path(tempfile.mkdtemp(prefix='r4l-copy-', dir=root))
    text = LEGACY_TEXT
    first, rest = text.split('\n', 1)
    assert first.startswith('#!')
    text = '#!%s\n%s' % (PYTHON, rest)
    for old, new in replacements:
        assert old in text, old
        assert old.count('\n') == new.count('\n'), '行数が変わる'
        text = text.replace(old, new, 1)
    (folder / 'loop-startup.py').write_text(text, encoding='utf-8')
    fixture = folder / 'fixture'
    fixture.write_text(FIXTURE_SOURCE.format(python=PYTHON, runner=check.HOOKS), encoding='utf-8')
    fixture.chmod(fixture.stat().st_mode | stat.S_IXUSR)
    return folder


class CopyTests(unittest.TestCase):
    """本家 3.10.11・strace・プロセスの起動が要る。"""

    @classmethod
    def setUpClass(cls):
        if tuple(sys.version_info[:3]) != (3, 10, 11) or not shutil.which('strace'):
            # Linux では失敗にする(飛ばして合格にしない)。飛ばすのは Mac だけ(strace が無い)。
            if sys.platform.startswith('linux'):
                raise AssertionError('Linux では、本家 3.10.11 と strace が要る(CI の r4l と手順の 2 で流す)')
            raise unittest.SkipTest('Mac では、コピーによる自己検査は飛ばす(strace が無い)')
        cls.root = tempfile.mkdtemp(prefix='r4l-selftest-')

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)

    def run_comparator(self, folder, letters, match=''):
        out = tempfile.TemporaryFile('w+')
        with mock.patch.object(sys, 'stdout', out):
            code = check.main(['--fixture', str(folder / 'fixture'), '--only', letters, '--no-selftest', '--match', match,
                               '--rename-fixture', str(folder / 'loop-startup.py')])
        out.seek(0)
        text = out.read()
        out.close()
        return code, text

    def test_an_unchanged_copy_passes(self):
        folder = make_copy(self.root)
        code, text = self.run_comparator(folder, 'B,F,G')
        self.assertEqual(code, 0, text)
        # K は、掃き出し(長い)を除き、SIGINT の事例だけ。
        code, text = self.run_comparator(folder, 'K', 'K:fsize,K:strace SIGINT 観察の最後の close(resolve),K:strace SIGINT 2 回目だけ,重ねた SIGINT の安全 成功')
        self.assertEqual(code, 0, text)
        code, text = self.run_comparator(folder, 'I', 'I:strace 書き込みの故障 成功,I:strace 区切りの文の失敗 壊れた保存ファイル')
        self.assertEqual(code, 0, text)

    def test_a_copy_that_writes_around_the_buffer_is_found_by_the_blocked_pipe_cases(self):
        match = '待たずに書く 短い成功,待たずに書くパイプ 短い成功,待たずに書くパイプ JSON 8194'
        code, text = self.run_comparator(make_copy(self.root), 'I', match)
        self.assertEqual(code, 0, text)
        self.broken('溜め場所を通さずに書く', [('print(json.dumps(result, ensure_ascii=True))', 'os.write(1, (json.dumps(result) + chr(10)).encode())')], 'I', match,
                    ('短い成功 空き 0 バイト', 'JSON 8194 バイト 空き 4096 バイト'))

    def test_the_hooks_variable_only_works_when_it_is_given(self):
        # 差し込みを渡さない事例(B)でも、コピーは合格する。差し込みが働く事例(E の台本の時計)は、同じ形のファイルで動く。
        folder = make_copy(self.root)
        code, text = self.run_comparator(folder, 'E')
        self.assertEqual(code, 0, text)

    def broken(self, label, replacements, letters, match='', case_name=None):
        """壊したコピーを比較器に見つけさせる。全部の壊し方に、3 つを必須にする: 1 件以上が流れた・`不一致: ` の行が狙った事例の名前を含む・
        「事例が 0 件」で落ちたのではない(`--match` の名前が実在しないと、0 件の失敗で合格してしまう)。"""
        folder = make_copy(self.root, replacements)
        code, text = self.run_comparator(folder, letters, match)
        self.assertEqual(code, 1, '%s を見逃した:\n%s' % (label, text))
        self.assertNotIn('事例が 0 件', text, '%s: 事例が 0 件で落ちた(--match %r が事例に当たっていない)' % (label, match))
        ran = re.search(r'事例: (\d+) 件', text)
        self.assertTrue(ran and int(ran.group(1)) >= 1, '%s: 流れた事例が 1 件も無い:\n%s' % (label, text))
        wanted = case_name if case_name is not None else match.split(',')[0]
        failed = [line for line in text.splitlines() if line.startswith('不一致: ')]
        self.assertTrue(failed, '%s: 不一致の行が無い(件数の失敗などで落ちた):\n%s' % (label, text))
        for one in (wanted if isinstance(wanted, (tuple, list)) else (wanted,)):
            self.assertTrue(any(one in line for line in failed), '%s: 不一致の行が狙った事例 %r を含まない: %s' % (label, one, failed))

    def test_one_byte_of_output_is_found(self):
        self.broken('出力の 1 バイト', [('print(json.dumps(result, ensure_ascii=True))', 'print(json.dumps(result, ensure_ascii=True), end=" \\n")')], 'B', 'resolve: 通常', 'B:resolve: 通常')

    def test_the_exit_code_is_found(self):
        self.broken('終了コード', [('        return 20\n', '        return 21\n')], 'C', 'Stop: not-git', 'C:Stop: not-git')

    def test_the_saved_file_mode_is_found(self):
        self.broken('保存ファイルの mode', [('os.O_NOFOLLOW, 0o600', 'os.O_NOFOLLOW, 0o644')], 'B', 'bind: 初回', 'B:bind: 初回')

    def test_opening_config_is_found(self):
        self.broken('config を開く', [('        observation.check()\n        return {"input"', '        observation.check(); os.path.exists(admin + "/config") and open(admin + "/config", "rb").close()\n        return {"input"')],
                    'H', 'config', 'H:config')

    def test_starting_git_is_found(self):
        self.broken('Git を起動する', [('import time\n', 'import time; import subprocess; subprocess.run(["true"])\n')], 'H', 'config', 'H:config')

    def test_the_tick_count_is_found(self):
        self.broken('刻みの数', [('MAX_COMPONENTS = 512', 'MAX_COMPONENTS = 513')], 'D', 'D:刻み', 'D:刻み')

    def test_the_deadline_is_found(self):
        self.broken('期限', [('time.monotonic() + 5', 'time.monotonic() + 6')], 'E', 'clock 期限を越えた', 'E:clock 期限を越えた')

    def test_the_clock_read_count_is_found(self):
        self.broken('時計を読む回数', [('if self.count > MAX_COMPONENTS or time.monotonic() > self.deadline:', 'if time.monotonic() > self.deadline or self.count > MAX_COMPONENTS:')],
                    'E', 'clock 513 回目', 'E:clock 513 回目')

    def test_the_json_nesting_boundary_is_found(self):
        self.broken('JSON の入れ子の境目', [('held = json.loads(observation.pointer(parent, os.path.basename(path), item))',
                                          'held = (lambda s: json.loads(s))(observation.pointer(parent, os.path.basename(path), item))')], 'D', '入れ子', '入れ子')

    def test_the_output_buffering_is_found(self):
        # 出力の長さ T が 4097〜8191 のとき、旧版は何も出さずに終了コード 0。`flush=True` にすると、その場で失敗して終了コード 20 になる。
        self.broken('出力の溜め方', [('print(json.dumps(result, ensure_ascii=True))', 'print(json.dumps(result, ensure_ascii=True), flush=True)')], 'I', 'I:full T=B+1 full', 'T=B+1')

    def test_ignoring_a_failed_write_is_found_by_the_write_faults(self):
        # 標準出力への書き出しの失敗を捨てるコピー。溜めない形で、write の失敗が終了コードに出なくなる。
        self.broken('書き出しの失敗を捨てる', [('print(json.dumps(result, ensure_ascii=True))', 'exec("try:\\n print(t)\\nexcept OSError:\\n pass", {"t": json.dumps(result, ensure_ascii=True)})')],
                    'I', 'I:strace 書き込みの故障 成功 溜めない', 'I:strace 書き込みの故障 成功 溜めない')

    def test_the_os_operation_order_is_found(self):
        self.broken('OS への操作の並び', [('        os.fsync(parent)\n', '        os.fsync(parent); os.stat(".", dir_fd=parent)\n')], 'L', 'bind: 初回', 'L:bind: 初回')

    def test_dropping_nonblock_is_found(self):
        self.broken('O_NONBLOCK', [('os.O_NOFOLLOW | os.O_NONBLOCK\n', 'os.O_NOFOLLOW\n')], 'L', 'bind: 初回', 'L:bind: 初回')

    def test_dropping_the_parent_fsync_is_found(self):
        self.broken('親フォルダの fsync', [('        os.fsync(parent)\n', '        pass\n')], 'L', 'bind: 初回', 'L:bind: 初回')

    def test_not_ignoring_sigxfsz_is_found(self):
        self.broken('SIGXFSZ', [('    args = parser.parse_args()\n', '    args = parser.parse_args(); __import__("signal").signal(25, 0)\n')], 'K', 'K:fsize=300', 'K:fsize=300')

    def test_dropping_an_inherited_sigint_ignore_is_found(self):
        self.broken('受け継いだ SIGINT の無視', [('    args = parser.parse_args()\n', '    args = parser.parse_args(); __import__("signal").signal(2, 0)\n')], 'K', '無視を受け継いだ SIGINT',
                    '無視を受け継いだ SIGINT')

    # 安全の性質に直結する壊し方(`bind` の最後の確かめ・作成の開き方・ロックの確かめ・親の同一性の再確認)。

    def test_swallowing_a_sigint_after_a_call_is_found_by_the_k_cases_and_the_sweep(self):
        # `Observation.close` の `os.close(fd)` を、同じ 1 行の中で `KeyboardInterrupt` を捕まえて捨てる形にしたコピー(行数は変えない)。
        # 旧版は、close の後に待っていた `SIGINT` で `KeyboardInterrupt` になる。このコピーは飲み込んで最後まで進むので、
        # 系呼出しの後の `SIGINT` の事例(K の (a)(b) と掃き出し)が不一致になる。
        swallow = [('            os.close(fd)\n', '            exec("try:\\n os.close(fd)\\nexcept KeyboardInterrupt:\\n pass", {"os": os, "fd": fd})\n')]
        self.broken('close の後の SIGINT を飲み込む', swallow, 'K', 'K:strace SIGINT 観察の最後の close(resolve),K:strace 掃き出し resolve',
                    ('K:strace SIGINT 観察の最後の close(resolve)', 'K:strace 掃き出し resolve'))

    def test_dropping_the_last_check_in_bind_is_found(self):
        self.broken('最後の observation.check()', [('        os.fsync(parent)\n        observation.check()\n', '        os.fsync(parent)\n        pass\n')],
                    'G', 'bind の作成の後で差し替え', 'G:swap bind の作成の後で差し替え')

    def test_dropping_o_excl_or_o_nofollow_in_bind_is_found(self):
        self.broken('O_EXCL', [('os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600', 'os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600')],
                    'L', 'bind: 初回', 'L:bind: 初回')
        self.broken('O_NOFOLLOW', [('os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600', 'os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600')],
                    'L', 'bind: 初回', 'L:bind: 初回')
        # 注入の事例も、`O_EXCL` を持たない旧版のコピーでは、狙った系呼出しを見つけられずに失敗する。
        self.broken('O_EXCL(注入)', [('os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600', 'os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600')],
                    'C', 'C:strace O_EXCL の EEXIST', 'C:strace O_EXCL の EEXIST')

    def test_dropping_the_flock_in_lock_is_held_is_found(self):
        self.broken('lock_is_held の flock', [('            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)\n', '            pass\n')],
                    'B', 'lock を持たれている', 'B:状態の置き場: lock を持たれている')

    def test_dropping_the_directory_identity_recheck_is_found(self):
        self.broken('directory の同一性の再確認', [('            if identity(before) != identity(os.fstat(child)):\n', '            if False:\n')],
                    'G', '親フォルダを検査中に差し替え', 'G:swap 親フォルダを検査中に差し替え')

    # ---- 起動の入口

    def launch_tool(self, argv, **spec):
        """入口の先で、Python ではない道具(`cat`・`env`・`stat`)を動かして見る(Python は、自分で `SIGPIPE` を無視にするので使わない)。"""
        runner = check.Runner('/bin/true')
        try:
            base = {'argv': argv, 'env': {'A': '1', 'LC_ALL': 'C.UTF-8'}, 'cwd': self.root}
            base.update(spec)
            return runner.launch(base)
        finally:
            runner.close()

    @staticmethod
    def status(result):
        fields = dict(line.split(':\t', 1) for line in result.stdout.decode().splitlines() if ':\t' in line)
        return {key: int(fields[key], 16) for key in ('SigBlk', 'SigIgn', 'SigCgt', 'SigPnd', 'ShdPnd')}

    def test_the_entry_hands_over_the_given_environment_signals_and_streams(self):
        result = self.launch_tool(['/usr/bin/env'])
        self.assertEqual(result.returncode, 0, result.stderr)
        # 渡した環境だけ(入口の最小の環境は混ざらない)。
        self.assertEqual(sorted(result.stdout.decode().split()), ['A=1', 'LC_ALL=C.UTF-8'])
        seen = self.status(self.launch_tool(['/bin/cat', '/proc/self/status']))
        # 止めている信号は無く、SIGPIPE(13)・SIGXFSZ(25)・SIGINT(2)は無視でない。
        self.assertEqual(seen['SigBlk'], 0)
        for number in (13, 25, 2):
            self.assertFalse(seen['SigIgn'] & (1 << (number - 1)), number)
        # 事例が求めたときだけ、SIGINT(2)は無視。
        seen = self.status(self.launch_tool(['/bin/cat', '/proc/self/status'], sigint_ignore=True))
        self.assertTrue(seen['SigIgn'] & (1 << 1))
        self.assertFalse(seen['SigIgn'] & (1 << 12))
        # `SIGINT` の止めと保留は、事例が求めたときだけ、求めた形で渡る(ふつうは、どれも 0)。保留は、プロセス宛ての `ShdPnd`。`strace` の下でも同じ。
        interrupt = 1 << 1
        for spec, blocked, pending in (({}, 0, 0), ({'sigint_blocked': True}, interrupt, 0), ({'sigint_blocked': True, 'sigint_pending': True}, interrupt, interrupt)):
            for wrapper in (None, ['/usr/bin/strace', '-f', '-o', os.path.join(self.root, 'record.txt')]):
                with self.subTest(spec=spec, strace=bool(wrapper)):
                    result = self.launch_tool(['/bin/cat', '/proc/self/status'], strace=wrapper, **spec)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    seen = self.status(result)
                    self.assertEqual((seen['SigBlk'], seen['SigPnd'], seen['ShdPnd']), (blocked, 0, pending))
        # 標準入力は、求めればディレクトリ(`cat` は読めずに失敗する)。
        result = self.launch_tool(['/usr/bin/stat', '-L', '-c', '%F', '/proc/self/fd/0'], stdin='dir:/tmp')
        self.assertEqual(result.stdout.decode().strip(), 'directory')

    def test_the_randomizing_is_stopped_only_when_asked_and_reaches_the_target_under_strace(self):
        for wrapper in (None, ['/usr/bin/strace', '-f', '-o', os.path.join(self.root, 'record.txt')]):
            for asked in (False, True):
                with self.subTest(asked=asked, strace=bool(wrapper)):
                    result = self.launch_tool(['/bin/cat', '/proc/self/personality'], strace=wrapper, no_randomize=asked)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(bool(int(result.stdout, 16) & 0x0040000), asked)

    def test_a_refused_personality_becomes_a_failure_with_the_reason(self):
        runner = check.Runner('/bin/true')
        try:
            refused = mock.Mock(timed_out=False, returncode=1, stdout=b'', stderr=check.NO_RANDOMIZE_FAILED + b'(x)\n')
            with mock.patch.object(runner, 'launch', return_value=refused), self.assertRaisesRegex(check.Mismatch, 'アドレスの乱数化を止められない'):
                runner.run('old', {'name': 'x', 'argv': [], 'no_randomize': True}, self.root)
        finally:
            runner.close()

    def test_the_compared_runs_write_no_bytecode_and_the_warming_does(self):
        # `.pyc` の置き場を空のフォルダにして、CI の古い `.pyc`(旧版が書き直す形)を作る。
        def written(remove):
            cache = tempfile.mkdtemp(prefix='cache-', dir=self.root)
            runner = check.Runner('/bin/true')
            env = {key: value for key, value in check.BASE_ENV.items() if key != remove}
            try:
                with mock.patch.object(check, 'BASE_ENV', env):
                    result = runner.run('old', {'name': 'x', 'argv': ['--help'], 'env': {'PYTHONPYCACHEPREFIX': cache}}, self.root)
                self.assertEqual(result[0], 0, result[2])
            finally:
                runner.close()
            return len(list(Path(cache).rglob('*.pyc')))
        self.assertEqual(written(None), 0)
        # 変数を外す(わざと壊す)と書く。
        self.assertGreater(written('PYTHONDONTWRITEBYTECODE'), 0)
        cache = tempfile.mkdtemp(prefix='cache-', dir=self.root)
        check.warm_bytecode({'PYTHONPYCACHEPREFIX': cache})
        names = {path.name.split('.')[0] for path in Path(cache).rglob('*.pyc')}
        self.assertTrue({'argparse', 'encoder', 'gettext', 'utf_8_sig', 'utf_16_le', 'utf_16_be', 'utf_32_le', 'utf_32_be'} <= names, names)

    def test_the_recording_scope_excludes_python_startup_and_library_loading(self):
        # 根の外に置いた短いスクリプト(LS と同じ読み込みをし、argparse の使い方の誤りと `json.dumps` を 1 回ずつ行う)を、旧版と同じ起動の形で流すと、
        # 範囲に入る記録が 0 件になる。同じスクリプトが範囲の内側(テスト用の根の下)のパスを 1 回 `lstat` すると、その記録が 1 件以上出る
        # (範囲の実装が壊れて何も拾わなくなっても、通らない)。
        script = Path(self.root) / 'outside.py'
        script.write_text('import argparse, fcntl, hashlib, json, os, stat, sys, time\nparser = argparse.ArgumentParser()\n'
                          'parser.add_argument("--x", required=True)\n'
                          'try:\n    parser.parse_args([])\nexcept SystemExit:\n    pass\nprint(json.dumps({"a": 1}))\n'
                          'if len(sys.argv) > 1:\n    os.lstat(sys.argv[1])\n')
        work = tempfile.mkdtemp(prefix='r4l-cmp-', dir='/tmp')
        runner = check.Runner('/bin/true')
        try:
            def units_for(extra):
                record = Path(runner.work) / ('scope%d.txt' % len(extra))
                spec = {'argv': [PYTHON, str(script)] + extra, 'env': dict(check.BASE_ENV), 'cwd': self.root,
                        'strace': ['/usr/bin/strace', '-f', '-y', '-s', '4096', '-o', str(record), '-e',
                                   'trace=%file,read,write,fsync,close,flock,readlink,execve,fstat,newfstatat,statx']}
                self.assertEqual(runner.launch(spec).returncode, 0)
                units = trace.units(record.read_text().splitlines(), work, False)
                return [u for u in units if u[1].startswith(work) or u[1] in ('/', '/tmp')]
            self.assertEqual(units_for([]), [])
            inside = units_for([work])
            self.assertTrue(inside)
            self.assertIn(('stat', work, None, None), inside)
        finally:
            runner.close()
            shutil.rmtree(work, ignore_errors=True)

    def test_the_loop_sh_extractions_agree_on_every_kind_of_output(self):
        folder = make_copy(self.root)
        code, text = self.run_comparator(folder, 'L', 'loop.sh')
        self.assertEqual(code, 0, text)
        self.assertIn('事例: 6 件', text)


if __name__ == '__main__':
    unittest.main()
