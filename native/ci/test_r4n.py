#!/usr/bin/env python3
"""R4N(#546)の比較器(check_r4n.py)自身の検査。

わざと違う結果(文・順・終了値・標準出力・偽の道具の呼出し・送り先)・固定期待と違う検査入口・止まる段の単位の
書き違い・0 件の群・標準エラーに出ない旧版の文・対応づけられない呼出履歴のパスを、比較器が合格にしないことを確かめる。
送らない代役の安全の確かめ(環境の設定だけの pushInsteadOf・ケースの環境の予約の名前・許可一覧に無い origin で
送りに届く形・本物の ssh を指す上書きで送りに届く形)が、旧版も Rust も起動せずに止めることも確かめる。

使い方(リポジトリの直下で): python3 -B native/ci/test_r4n.py
比較器(check_r4n.py)は、比べる前にこの検査を先に流す(subject に比較器のモジュールを入れる)。
"""
import hashlib
import importlib.util
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

# 比較器(check_r4n.py)を読み込むときに、__pycache__ を作らない(-B を付けずに流しても)。
sys.dont_write_bytecode = True
subject = None
HERE = Path(__file__).resolve().parent


def module():
    global subject
    if subject is None:
        spec = importlib.util.spec_from_file_location("check_r4n_under_test", HERE / "check_r4n.py")
        loaded = importlib.util.module_from_spec(spec)
        sys.modules["check_r4n_under_test"] = loaded
        spec.loader.exec_module(loaded)
        subject = loaded
    return subject


def result(code=2, stdout=b"", stderr=b"usage: publish-guard.py [-h]\npublish-guard.py: error: x\n", calls=(),
           state=None):
    m = module()
    return m.Result(code, stdout, stderr, list(calls), state or {"refs": "", "config": ""})


class CompareTests(unittest.TestCase):
    """旧版と Rust の結果の 1 か所だけを変えたものを、比較器が不合格にする。"""

    def case(self):
        m = module()
        return m.Case("t", "args", 1, [])

    def test_identical_results_pass(self):
        module().compare(self.case(), result(), result())

    def test_each_single_difference_fails(self):
        m = module()
        base = result(stdout=b"PUSH_ONLY\n", calls=[{"name": "gh", "args": ["70"], "pid": 1}])
        mutants = {
            "文": result(stdout=b"PUSH_ONLY\n", stderr=base.stderr.replace(b"x", b"y"), calls=base.calls),
            "終了値": result(code=1, stdout=b"PUSH_ONLY\n", calls=base.calls),
            "標準出力": result(stdout=b"PUSH_ONLY", calls=base.calls),
            "順": result(stdout=b"PUSH_ONLY\n", stderr=b"publish-guard.py: error: x\nusage: publish-guard.py [-h]\n",
                        calls=base.calls),
            "送る SHA(偽の道具の引数)": result(stdout=b"PUSH_ONLY\n", calls=[{"name": "gh", "args": ["71"], "pid": 1}]),
            "子を起動しない": result(stdout=b"PUSH_ONLY\n"),
            "環境": result(stdout=b"PUSH_ONLY\n", calls=[{"name": "gh", "args": ["70"], "env": ["41"], "pid": 1}]),
            "送り先": result(stdout=b"PUSH_ONLY\n", calls=base.calls, state={"refs": "refs/heads/task/x 1", "config": ""}),
        }
        for what, mutant in mutants.items():
            with self.subTest(what):
                with self.assertRaises(m.Failure):
                    m.compare(self.case(), base, mutant)

    def test_pid_of_fake_calls_is_not_compared(self):
        module().compare(self.case(), result(calls=[{"name": "gh", "pid": 1}]), result(calls=[{"name": "gh", "pid": 2}]))


class FixedTests(unittest.TestCase):
    """群 timeout-limits の固定期待と違う検査入口を、比較器が不合格にする。"""

    def test_fixed_expectation_mismatches_fail(self):
        m = module()
        message = (m.LIMITS_MESSAGE + "\n").encode()
        case = m.Case("t", "timeout-limits", 1, [], kind="fixed",
                      expect={"code": 2, "stdout": b"", "stderr": message})
        m.expected_fixed(case, result(code=2, stderr=message))
        for what, mutant in {
            "終了値": result(code=1, stderr=message),
            "標準出力": result(code=2, stdout=b"x", stderr=message),
            "文": result(code=2, stderr=message[:-2] + b"\n"),
            "改行なし": result(code=2, stderr=message[:-1]),
            "子の起動": result(code=2, stderr=message, calls=[{"name": "gh"}]),
        }.items():
            with self.subTest(what):
                with self.assertRaises(m.Failure):
                    m.expected_fixed(case, mutant)

    def test_message_matches_the_rust_source(self):
        m = module()
        source = (HERE.parent / "crates/cli/src/commands/publish_guard/mod.rs").read_text()
        self.assertIn(m.LIMITS_MESSAGE, source.replace('"\n    "', ""))
        fault = (HERE.parent / "crates/cli/src/commands/publish_guard/fault.rs").read_text()
        self.assertIn(f'pub const MESSAGE: &str = "{m.FAULT_MESSAGE}";', fault)


class UnitAndGroupTests(unittest.TestCase):
    """止まる段の単位・群の件数・旧版の文の網羅・選び方の確かめ。"""

    def test_classify_reads_the_stop_unit(self):
        m = module()
        self.assertEqual(m.classify(result()), {1})
        self.assertEqual(m.classify(result(code=0, stdout=b"usage: publish-guard.py [-h]\n", stderr=b"")), {1})
        self.assertEqual(m.classify(result(code=2, stderr="--dir がディレクトリでない\n".encode())), {1})
        self.assertEqual(m.classify(result(code=1, stderr="固定ブランチ名の形でない\n".encode())), {2})
        self.assertEqual(m.classify(result(code=1, stderr="外部コマンドが時間切れ\n".encode())), {2, 3, 4, 5})
        self.assertEqual(m.classify(result(code=0, stdout=b"PUSH_ONLY\n", stderr=b"")), {4})
        self.assertEqual(m.classify(result(code=1, stderr=b"???\n")), set())
        trace = (b'Traceback (most recent call last):\n  File "publish-guard.py", line 329, in <module>\n'
                 b'    raise SystemExit(main())\n  File "publish-guard.py", line 100, in local_checked_sha\n'
                 b'    x\nValueError: v\n')
        self.assertEqual(m.classify(result(code=1, stderr=trace)), set())

    def test_wrong_stop_unit_fails(self):
        m = module()
        case = m.Case("t", "args", 2, [])
        with self.assertRaises(m.Failure):
            m.verify_unit(None, case, {}, [], result())

    def test_empty_required_group_fails(self):
        m = module()
        counts = {group: 1 for group in m.UNIT_GROUPS[1]}
        m.check_groups(counts, 1)
        for group in m.UNIT_GROUPS[1]:
            with self.subTest(group):
                with self.assertRaises(m.Failure):
                    m.check_groups(dict(counts, **{group: 0}), 1)
        with self.assertRaises(m.Failure):
            m.check_groups(counts, 2)

    def test_uncovered_message_fails(self):
        m = module()
        m.check_coverage(["--dir がディレクトリでない\n".encode()], 1)
        with self.assertRaises(m.Failure):
            m.check_coverage([b"usage: x\n"], 1)
        with self.assertRaises(m.Failure):
            m.check_coverage(["--dir がディレクトリでない\n".encode()], 2)
        # 最後の行で照らす(途中の行や、文を含む別の行は数えない)。
        for stderr in ("--dir がディレクトリでない\nTraceback\n", "x --dir がディレクトリでない\n",
                       "--dir がディレクトリでないです\n"):
            with self.subTest(stderr):
                with self.assertRaises(m.Failure):
                    m.check_coverage([stderr.encode()], 1)
        self.assertTrue(m.message_covered(("作成済み PR ", " を照合できない"), "作成済み PR https://x を照合できない\n".encode()))
        self.assertFalse(m.message_covered(("作成済み PR ", " を照合できない"), "作成済み PR  を照合できない\n".encode()))

    def test_message_list_is_fixed_at_33(self):
        m = module()
        source = (m.SCRIPTS / "publish-guard.py").read_text()
        self.assertEqual(len(m.legacy_messages(source)), 33)
        m.check_messages(source)
        with self.assertRaises(m.Failure):
            m.check_messages(source + '\n\ndef extra():\n    raise Failed("新しい文")\n')
        with self.assertRaises(m.Failure):
            m.check_messages(source.replace('raise Failed("PR を作成できない")', 'raise Failed("PR を作れない")'))

    def test_only_and_through_unit_select_cases(self):
        m = module()
        cases = [m.Case("a", "args", 1, []), m.Case("b", "local", 2, [])]
        self.assertEqual([case.name for case in m.select(cases, 1, None)], ["a"])
        self.assertEqual([case.name for case in m.select(cases, 6, "b")], ["b"])
        with self.assertRaises(m.Failure):
            m.select(cases, 6, "c")

    def test_cases_are_unique_and_belong_to_known_groups(self):
        m = module()
        cases = m.all_cases()
        self.assertEqual(len({case.name for case in cases}), len(cases))
        for group in m.UNIT_GROUPS[1]:
            self.assertTrue(any(case.group == group and case.unit == 1 for case in cases), group)


class NormalizeTests(unittest.TestCase):
    """呼出履歴の File 欄の固定名と、Current thread の値の扱い。"""

    class Ctx:
        def __init__(self, temp):
            self.temp = temp
            self.python = module().OldPython("/p", "/p", "/stdlib", ("/stdlib",))

    def test_known_paths_become_fixed_names_and_unknown_paths_fail(self):
        m = module()
        with tempfile.TemporaryDirectory(prefix="r4n-test-") as temp:
            temp = Path(temp)
            tree = m.legacy_tree(temp)
            ctx = self.Ctx(temp)
            case = m.Case("t", "args", 1, [])
            data = (f'Traceback (most recent call last):\n  File "{tree}/publish-guard.py", line 329, in <module>\n'
                    '    raise SystemExit(main())\n  File "/stdlib/argparse.py", line 2573, in _print_message\n'
                    '    file.write(message)\nOSError: x\n').encode()
            self.assertEqual(m.normalize_old(ctx, case, data),
                             b'Traceback (most recent call last):\n  File "publish-guard.py", line 329, in <module>\n'
                             b'    raise SystemExit(main())\n  File "argparse.py", line 2573, in _print_message\n'
                             b'    file.write(message)\nOSError: x\n')
            with self.assertRaises(m.Failure):
                m.normalize_old(ctx, case, b'  File "/elsewhere/publish-guard.py", line 1, in main\n')
            with self.assertRaises(m.Failure):
                m.normalize_old(ctx, case, f'  File "{tree}/publish-gu'.encode())

    def test_thread_value_is_masked_only_in_the_fixed_form(self):
        m = module()
        case = m.Case("t", "startup", 1, [])
        line = b"Current thread 0x00007f0000000001 (most recent call first):\n"
        self.assertEqual(m.mask_thread(case, "x", line), m.mask_thread(case, "x", line.replace(b"01 (", b"02 (")))
        with self.assertRaises(m.Failure):
            m.mask_thread(case, "x", b"Current thread 0x1 (most recent call first):\n")

    def test_legacy_copies_replace_only_the_four_limit_lines(self):
        m = module()
        with tempfile.TemporaryDirectory(prefix="r4n-test-") as temp:
            tree = m.legacy_tree(Path(temp), ("1", "2.5", "3", "4"))
            for name in m.LEGACY_NAMES:
                original = (m.SCRIPTS / name).read_text().splitlines()
                copy = (tree / name).read_text().splitlines()
                self.assertEqual(len(original), len(copy))
                changed = [index + 1 for index, (a, b) in enumerate(zip(original, copy)) if a != b]
                self.assertEqual(changed, [number for number, _, _ in m.TIMEOUT_LINES.get(name, ())], name)
            self.assertIn("GH_TIMEOUT = 2.5", (tree / "publish-guard.py").read_text())


class SafetyTests(unittest.TestCase):
    """送らない代役の安全の確かめは、旧版も Rust も起動する前に止める。"""

    @classmethod
    def setUpClass(cls):
        cls.temp = Path(tempfile.mkdtemp(prefix="r4n-safety-"))
        cls.ctx = module().build_world(cls.temp, "/nonexistent-r4n-binary")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.temp, ignore_errors=True)

    def setUp(self):
        self.launched = []
        m = module()
        self.saved = m.execute
        m.execute = lambda *args, **kwargs: self.launched.append(args) or self.fail("起動した")

    def tearDown(self):
        module().execute = self.saved

    def refused(self, case):
        m = module()
        with self.assertRaises(m.Failure) as caught:
            m.run_case(self.ctx, case)
        self.assertEqual(self.launched, [])
        return str(caught.exception)

    def argv(self, *extra):
        return ["--dir", "@WORK@", "--sha", "@SHA@", "--branch", "task/x", "--config-digest", "sha256:" + "0" * 64,
                *extra]

    def digest(self, url):
        return "sha256:" + hashlib.sha256(url.encode()).hexdigest()

    def test_push_instead_of_from_the_environment_alone_is_refused(self):
        m = module()
        env = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "url.https://example.com/.pushInsteadOf",
               "GIT_CONFIG_VALUE_0": "https://github.com/"}
        case = m.Case("push-instead-of", "origin", 3, self.argv("--repo", "github.com/o/r"), env=env)
        self.assertIn("許可一覧に無い", self.refused(case))

    def test_reserved_names_in_the_case_environment_are_refused(self):
        m = module()
        for name in m.RESERVED:
            with self.subTest(name):
                case = m.Case("reserved", "args", 1, ["-h"], env={name: "1"})
                self.refused(case)
                with self.assertRaises(m.Failure):
                    m.safety(self.ctx, case, dict(self.ctx.base_env, **{name: "1"}), ["-h"])
        case = m.Case("rust-only", "args", 1, ["-h"], rust_env={"R4N_FAULT": "write1:budget:0"})
        self.refused(case)

    def test_origin_outside_the_allow_list_must_stop_before_sending(self):
        m = module()
        other = self.temp / "other-work"
        if not other.exists():
            shutil.copytree(self.ctx.work, other, symlinks=True)
            m.git(self.ctx, "-C", str(other), "remote", "set-url", "origin", "https://example.com/o/r.git")
        argv = ["--dir", str(other), "--sha", "@SHA@", "--branch", "task/x", "--config-digest", "sha256:" + "0" * 64]
        self.refused(m.Case("pr-reaches-send", "origin", 3, argv + ["--repo", "example.com/o/r"]))
        self.refused(m.Case("pr-guard-matches", "origin", 3, argv + ["--repo", "example.com/o/r"],
                            send_guard={"repo": "example.com/o/r"}))
        self.refused(m.Case("push-only-true-digest", "origin", 3,
                            argv + ["--push-only", "--push-url-digest", self.digest("https://example.com/o/r.git")],
                            send_guard={"push_url_digest": self.digest("https://example.com/o/r.git")}))
        # 送る前で必ず止まる形は、起動の前の確かめを通る(起動の代わりの lambda が失敗にする)。
        stopped = m.Case("pr-guard-differs", "origin", 3, argv + ["--repo", "github.com/o/r"],
                         send_guard={"repo": "github.com/o/r"})
        m.safety(self.ctx, stopped, m.case_env(self.ctx, stopped), [m.resolve(self.ctx, a) for a in stopped.argv])

    def test_real_ssh_override_must_stop_before_sending(self):
        m = module()
        real = shutil.which("ssh") or "/usr/bin/ssh"
        for env in ({"GIT_SSH_COMMAND": real}, {"GIT_SSH": real}):
            with self.subTest(env):
                self.refused(m.Case("ssh-override", "origin", 3, self.argv("--repo", "github.com/o/r"), env=env))
                self.refused(m.Case("ssh-override-true-digest", "origin", 3,
                                    self.argv("--push-only", "--push-url-digest", self.digest(m.HTTPS_URL)), env=env,
                                    send_guard={"push_url_digest": self.digest(m.HTTPS_URL)}))
                stopped = m.Case("ssh-override-wrong-digest", "origin", 3,
                                 self.argv("--push-only", "--push-url-digest", "sha256:" + "1" * 64), env=env,
                                 send_guard={"push_url_digest": "sha256:" + "1" * 64})
                m.safety(self.ctx, stopped, m.case_env(self.ctx, stopped),
                         [m.resolve(self.ctx, a) for a in stopped.argv])

    def test_real_tools_on_the_path_are_refused(self):
        m = module()
        fake_bin = self.temp / "other-bin"
        fake_bin.mkdir(exist_ok=True)
        tool = fake_bin / "gh"
        tool.write_text("#!/bin/sh\nexit 0\n")
        tool.chmod(0o755)
        case = m.Case("real-gh", "args", 1, ["-h"])
        env = dict(self.ctx.base_env, PATH=f"{fake_bin}:{self.ctx.fakes.bin}")
        with self.assertRaises(m.Failure):
            m.safety(self.ctx, case, env, ["-h"])
        argv = [m.resolve(self.ctx, a) for a in self.argv("--gh", str(tool))]
        case = m.Case("real-gh-arg", "args", 1, argv)
        with self.assertRaises(m.Failure):
            m.safety(self.ctx, case, dict(self.ctx.base_env), argv)
        # -h が先に help を出して終わる形(旧版は argparse で止まる)でも、--gh になりうる値は確かめる。
        with self.assertRaises(m.Failure):
            m.safety(self.ctx, case, dict(self.ctx.base_env), ["-h", "--gh", str(tool)])
        with self.assertRaises(m.Failure):
            m.safety(self.ctx, case, dict(self.ctx.base_env, GIT_EXEC_PATH=str(fake_bin)), ["-h"])

    def other_work(self, name, url):
        m = module()
        other = self.temp / name
        if not other.exists():
            shutil.copytree(self.ctx.work, other, symlinks=True)
            m.git(self.ctx, "-C", str(other), "remote", "set-url", "origin", url)
        return other

    def test_relative_dir_is_resolved_from_the_child_working_directory(self):
        m = module()
        self.other_work("relative-work", "https://example.com/o/r.git")
        for value in ("relative-work", "./relative-work", "relative-work/"):
            with self.subTest(value):
                argv = ["--dir", value, "--sha", "@SHA@", "--branch", "task/x", "--config-digest", "sha256:" + "0" * 64,
                        "--repo", "example.com/o/r"]
                self.assertIn("許可一覧に無い", self.refused(m.Case("relative-dir", "origin", 3, argv)))
        gh = self.temp / "relative-gh"
        gh.write_text("#!/bin/sh\nexit 0\n")
        gh.chmod(0o755)
        for value in ("./relative-gh", "../" + self.temp.name + "/relative-gh"):
            with self.subTest(value):
                self.refused(m.Case("relative-gh", "args", 1, self.argv("--gh", value)))

    def test_option_abbreviations_are_read_like_argparse(self):
        m = module()
        self.other_work("abbrev-work", "https://example.com/o/r.git")
        base = ["--di", str(self.temp / "abbrev-work"), "--sh", "@SHA@", "--br", "task/x", "--conf", "sha256:" + "0" * 64]
        true = self.digest("https://example.com/o/r.git")
        for extra in (["--push-o", "--push-url-digest", true], ["--push-only", "--push-url", true],
                      ["--push-o", "--push-url=" + true], ["--push-url-digest", "sha256:" + "1" * 64, "--push-o",
                                                          "--push-url-d", true]):
            with self.subTest(extra):
                self.refused(m.Case("abbrev-push-only", "origin", 3, base + extra, send_guard={"push_url_digest": true}))
        self.refused(m.Case("abbrev-repo", "origin", 3, base + ["--rep", "example.com/o/r"],
                            send_guard={"repo": "example.com/o/r"}))
        self.refused(m.Case("abbrev-repo-repeat", "origin", 3, base + ["--repo", "github.com/o/r", "--rep",
                                                                      "example.com/o/r"],
                            send_guard={"repo": "github.com/o/r"}))
        for gh in (["--g", "/bin/true"], ["--gh=/bin/true"], ["--gh", "x", "--g", "/bin/true"]):
            with self.subTest(gh):
                self.refused(m.Case("abbrev-gh", "args", 1, self.argv(*gh)))
        self.assertIsNone(m.effective_args(["--p"]))
        self.assertIsNone(m.effective_args(["-h"]))
        self.assertIsNone(m.effective_args(self.argv("--zzz")))
        self.assertEqual(m.effective_args(["--di", "a", "--sh=b", "--br", "c", "--conf", "d", "--g", "e"]).gh, "e")

    def test_argparse_failures_do_not_skip_the_dir_and_gh_checks(self):
        m = module()
        outside = self.other_work("argparse-work", "https://example.com/x/y.git")
        tail = ["--sha", "@SHA@", "--branch", "task/x", "--config-digest", "sha256:" + "0" * 64]
        for argv in (["--dir", str(outside), *tail, "--zzz"], ["--di=" + str(outside), *tail, "--p"],
                     ["--dir", str(outside), *tail, "-h"], ["--dir", str(outside)],
                     ["--dir", "@WORK@", *tail, "--d", "argparse-work", "--zzz"]):
            with self.subTest(argv):
                self.assertIsNone(m.effective_args([m.resolve(self.ctx, a) for a in argv]))
                self.assertIn("許可一覧に無い", self.refused(m.Case("argparse-dir", "args", 1, argv)))
        for argv in (["--gh", "/bin/true", *self.argv()[:-2], "--zzz"], ["--g=/bin/true", "--zzz"],
                     ["--gh", "/bin/true"]):
            with self.subTest(argv):
                self.refused(m.Case("argparse-gh", "args", 1, argv))
        # 許可一覧の中の origin と偽の gh なら、argparse で止まる形は確かめを通る(起動の代わりの lambda が失敗にする)。
        ok = m.Case("argparse-ok", "args", 1, ["--dir", "@WORK@", "--gh", "@GH@", *tail, "--zzz"])
        m.safety(self.ctx, ok, m.case_env(self.ctx, ok), [m.resolve(self.ctx, a) for a in ok.argv])

    def test_unreadable_origin_must_stop_before_sending(self):
        m = module()
        plain = self.temp / "not-a-repo"
        plain.mkdir(exist_ok=True)
        argv = ["--dir", str(plain), "--sha", "@SHA@", "--branch", "task/x", "--config-digest", "sha256:" + "0" * 64]
        self.assertIn("読めない", self.refused(m.Case("not-a-repo", "local", 2, argv + ["--repo", "github.com/o/r"])))
        stopped = m.Case("not-a-repo-guard", "local", 2, argv + ["--repo", "github.com/o/r"],
                         send_guard={"repo": "github.com/o/r"})
        m.safety(self.ctx, stopped, m.case_env(self.ctx, stopped), [m.resolve(self.ctx, a) for a in stopped.argv])

    def test_config_changed_after_the_check_is_refused_before_launch(self):
        m = module()
        case = m.Case("changed", "args", 2, self.argv())
        env = m.case_env(self.ctx, case)
        argv = [m.resolve(self.ctx, a) for a in case.argv]
        checked = m.safety(self.ctx, case, env, argv)
        self.assertEqual(list(checked), [str(self.ctx.work)])
        with self.assertRaises(m.Failure):
            self.saved(self.ctx, case, "old", env, argv, {str(self.ctx.work): "0" * 64})
        self.assertEqual(self.launched, [])

    def test_variables_outside_the_allowed_set_are_refused(self):
        m = module()
        for name in ("PYTHONPATH", "PYTHONWARNINGS", "GIT_ASKPASS", "SSH_ASKPASS", "LD_PRELOAD"):
            with self.subTest(name):
                self.refused(m.Case("env", "args", 1, ["-h"], env={name: "x"}))

    def test_fakes_refuse_unexpected_urls_services_and_commands(self):
        module().check_fakes(self.ctx)


class FrameTests(unittest.TestCase):
    """段の表の照らし: 行の字面と、その行をいちばん内側で囲む関数。"""

    def test_frame_needs_the_innermost_function(self):
        m = module()
        with tempfile.TemporaryDirectory(prefix="r4n-frame-") as temp:
            path = Path(temp) / "x.py"
            path.write_text("def outer():\n    def inner():\n        return 1\n    return inner\nprint(1)\n")
            files = {"x.py": path}
            m.check_frame({"file": "x.py", "line": 3, "function": "inner", "source": "return 1"}, files)
            m.check_frame({"file": "x.py", "line": 5, "function": "<module>", "source": "print(1)"}, files)
            for frame in ({"file": "x.py", "line": 3, "function": "outer", "source": "return 1"},
                          {"file": "x.py", "line": 4, "function": "inner", "source": "return inner"},
                          {"file": "x.py", "line": 5, "function": "outer", "source": "print(1)"},
                          {"file": "x.py", "line": 3, "function": "inner", "source": "return 2"},
                          {"file": "y.py", "line": 3, "function": "inner", "source": "return 1"}):
                with self.subTest(frame):
                    with self.assertRaises(m.Failure):
                        m.check_frame(frame, files)


WRAPPER = """#!{python} -I
import subprocess, sys
mode = {mode!r}
done = subprocess.run([{python!r}, {old!r}, *sys.argv[1:]], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out, err, code = done.stdout, done.stderr, done.returncode
if mode == "text":
    err = err.replace(b"e", b"E", 1)
elif mode == "exit":
    code += 1
elif mode == "stdout":
    out += b"x"
elif mode == "stderr":
    err += b"\\n"
elif mode == "order":
    err = b"\\n".join(reversed(err.split(b"\\n")))
sys.stdout.buffer.write(out)
sys.stdout.buffer.flush()
sys.stderr.buffer.write(err)
sys.stderr.buffer.flush()
sys.exit(code)
"""


class PipelineTests(unittest.TestCase):
    """わざと違う偽の検査入口を、execute → normalize_old → mask_thread → compare の流れ(run_case)で通す。

    偽の検査入口は、旧版を起動して、その出力の 1 か所だけを変える包み。旧版の側は、比較器を動かす Python
    (sys.executable)で代える(本家 3.10.11 が無い単独の実行でも流せるように)。
    """

    @classmethod
    def setUpClass(cls):
        m = module()
        cls.temp = Path(tempfile.mkdtemp(prefix="r4n-pipeline-"))
        cls.ctx = m.build_world(cls.temp, None)
        base = os.path.dirname(os.__file__)
        cls.ctx.python = m.OldPython(sys.executable, os.path.realpath(sys.executable), base,
                                     tuple(dict.fromkeys((base, os.path.realpath(base)))))
        old = m.legacy_tree(cls.temp) / "publish-guard.py"
        cls.wrappers = {}
        for mode in ("same", "text", "exit", "stdout", "stderr", "order"):
            path = cls.temp / f"wrapper-{mode}"
            path.write_text(WRAPPER.format(python=sys.executable, mode=mode, old=str(old)))
            path.chmod(0o755)
            cls.wrappers[mode] = str(path)
        cls.cases = {case.name: case for case in m.all_cases()}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.temp, ignore_errors=True)

    def run_with(self, mode, name):
        self.ctx.binary = self.wrappers[mode]
        module().run_case(self.ctx, self.cases[name])

    def test_unchanged_wrapper_passes(self):
        for name in ("help-plain", "args-error-none", "args-accepted-prefix"):
            with self.subTest(name):
                self.run_with("same", name)

    def test_each_single_change_fails(self):
        m = module()
        for mode, name in (("text", "args-error-none"), ("exit", "args-accepted-prefix"), ("stdout", "help-plain"),
                           ("stderr", "help-plain"), ("order", "args-error-none")):
            with self.subTest(mode=mode, case=name):
                with self.assertRaises(m.Failure):
                    self.run_with(mode, name)


class ShimTests(unittest.TestCase):
    """故障の共有ライブラリが、Rust の R4N_FAULT と同じ形だけを受け、違う形を止めること。"""

    @classmethod
    def setUpClass(cls):
        cls.temp = Path(tempfile.mkdtemp(prefix="r4n-shim-"))
        cls.shim = module().build_shim(cls.temp)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.temp, ignore_errors=True)

    def run_python(self, rule, code="import sys; sys.exit(0)"):
        m = module()
        env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", m.PRELOAD: str(self.shim),
               "R4N_SHIM_EXE": os.path.realpath(sys.executable), "R4N_SHIM_RULE": rule}
        return m.run_command([sys.executable, "-I", "-c", code], cwd=str(self.temp), env=env, timeout=60)

    def test_rule_grammar_matches_the_rust_parser(self):
        for good in ("write1:budget:0", "write2:cut-first:1", "write2:short-fail:30", "read:eio:1", "read:change:3",
                     "read:pause:2", "fstat:eio:1", "write1:budget:0,read:pause:2"):
            with self.subTest(good):
                self.assertEqual(self.run_python(good).returncode, 0)
        for bad in ("write1", "write1:budget", "write1:budget:1:2", "write3:budget:1", "read:budget:1",
                    "write1:eio:1", "fstat:change:1", "write1:cut-first:0", "read:eio:0", "write1:budget:01",
                    "write1:budget:-1", "write1:budget:1,write1:cut-first:2", "write1:budget:1,"):
            with self.subTest(bad):
                done = self.run_python(bad)
                self.assertEqual(done.returncode, 97)

    def test_write_rules_cut_and_fail_like_the_rust_wrapper(self):
        code = ("import os, sys\nout = []\nfor data in (b'abcdef', b'ghij', b'kl'):\n    try:\n"
                "        out.append(os.write(1, data))\n    except OSError as e:\n        out.append(-e.errno)\n"
                "sys.stderr.write(repr(out))\n")
        expected = {"write1:budget:7": "[6, 1, -28]", "write1:cut-first:2": "[2, 4, 2]",
                    "write1:short-fail:2": "[2, -28, -28]", "write1:short-fail:9": "[6, 4, 2]",
                    "write1:budget:0": "[-28, -28, -28]"}
        for rule, want in expected.items():
            with self.subTest(rule):
                done = self.run_python(rule, code)
                self.assertEqual(done.stderr.decode(), want)

    def test_body_fd_is_forgotten_after_close_and_dup2(self):
        code = ("import os, sys\nflags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW\n"
                "def try_read(fd):\n    try:\n        os.read(fd, 1)\n        return 'ok'\n"
                "    except OSError as e:\n        return e.errno\n"
                "out = []\nfd = os.open(sys.argv[1], flags)\nos.close(fd)\nr, w = os.pipe()\nos.write(w, b'x')\n"
                "os.dup2(r, fd)\nout.append(try_read(fd))\n"
                "body = os.open(sys.argv[1], flags)\nnull = os.open(os.devnull, os.O_RDONLY)\nos.dup2(null, body)\n"
                "out.append(try_read(body))\nparent = os.open(os.path.dirname(sys.argv[1]), os.O_RDONLY)\n"
                "body = os.open(os.path.basename(sys.argv[1]), flags, dir_fd=parent)\nout.append(try_read(body))\n"
                "sys.stderr.write(repr(out))\n")
        target = self.temp / "body.md"
        target.write_text("本文\n")
        m = module()
        env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", m.PRELOAD: str(self.shim),
               "R4N_SHIM_EXE": os.path.realpath(sys.executable), "R4N_SHIM_RULE": "read:eio:1"}
        done = m.run_command([sys.executable, "-I", "-c", code, str(target)], cwd=str(self.temp), env=env, timeout=60)
        self.assertEqual(done.stderr.decode(), "['ok', 'ok', 5]")

    def test_environment_is_cleaned_and_other_executables_are_left_alone(self):
        m = module()
        code = "import json, os, sys; sys.stderr.write(json.dumps(sorted(os.environ)))"
        done = self.run_python("write1:budget:0", code)
        self.assertFalse(set(m.SHIM_KEYS) & set(__import__("json").loads(done.stderr)))
        env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", m.PRELOAD: str(self.shim), "R4N_SHIM_EXE": "/nonexistent",
               "R4N_SHIM_RULE": "write1:budget:0"}
        done = m.run_command([sys.executable, "-I", "-c", "import os; os.write(1, b'x'); print(sorted(os.environ))"],
                             cwd=str(self.temp), env=env, timeout=60)
        self.assertEqual(done.returncode, 0)
        self.assertTrue(done.stdout.startswith(b"x"))
        self.assertIn(b"R4N_SHIM_RULE", done.stdout)


if __name__ == "__main__":
    module()
    unittest.main(verbosity=2)
