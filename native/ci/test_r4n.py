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

    def test_child_environment_is_compared_as_a_set_but_values_still_count(self):
        m = module()
        env = [b"A=1".hex(), b"B=2".hex()]
        m.compare(self.case(), result(calls=[{"name": "git", "env": env}]),
                  result(calls=[{"name": "git", "env": list(reversed(env))}]))
        with self.assertRaises(m.Failure):
            m.compare(self.case(), result(calls=[{"name": "git", "env": env}]),
                      result(calls=[{"name": "git", "env": [b"A=1".hex(), b"B=3".hex()]}]))
        with self.assertRaises(m.Failure):
            m.compare(self.case(), result(calls=[{"name": "git", "env": env}]),
                      result(calls=[{"name": "git", "env": env + [b"C=4".hex()]}]))

    def test_residue_and_signal_views_are_compared(self):
        m = module()
        with self.assertRaises(m.Failure):
            m.compare(self.case(), result(), m.replace(result(), residue=["tool"]))
        sigint = m.Case("t", "sigint-git", 2, [], kind="signal", signal=("pid", "SIGINT"))
        first = result(code=-2, stderr=b"Traceback (most recent call last):\n  a\nKeyboardInterrupt\n")
        # SIGINT は最初の行と最後の行だけを比べる(途中の段は比べない)。
        m.compare(sigint, first, result(code=-2, stderr=b"Traceback (most recent call last):\n  b\n  c\nKeyboardInterrupt\n"))
        for other in (result(code=1, stderr=first.stderr), result(code=-2, stderr=b"Traceback (most recent call last):\nx\n")):
            with self.subTest(other):
                with self.assertRaises(m.Failure):
                    m.compare(sigint, first, other)
        sigterm = m.Case("t", "sigterm-git", 2, [], kind="signal", signal=("pid", "SIGTERM"))
        with self.assertRaises(m.Failure):
            m.compare(sigterm, result(code=-15, stderr=b"a\nb\n"), result(code=-15, stderr=b"a\nc\nb\n"))

    def test_child_records_must_carry_the_recorded_state(self):
        m = module()
        case = m.Case("child-x", "child", 2, [])
        good = {"name": "git", "args": [], "state": {"signals": ["dfl"], "mask": [], "fds": [[0, 0, "chr"]]}}
        m.require_recorded_state(case, result(calls=[good, {"act": "finished"}]))
        for state in (None, {}, {"signals": [], "mask": [], "fds": [[0, 0, "chr"]]},
                      {"signals": ["dfl"], "mask": None, "fds": [[0, 0, "chr"]]},
                      {"signals": ["dfl"], "mask": [], "fds": []}):
            with self.subTest(state):
                with self.assertRaises(m.Failure):
                    m.require_recorded_state(case, result(calls=[dict(good, state=state)]))

    def test_sigint_wait_is_classified_loosely(self):
        m = module()
        self.assertEqual(m.waited_class(0.1), "0.24 秒未満")
        self.assertEqual(m.waited_class(0.26), "0.24〜2 秒")
        self.assertEqual(m.waited_class(2.0), "2 秒より長い")

    def test_group_signal_runs_must_stay_within_the_legacy_residue(self):
        m = module()
        case = m.Case("group", "sigint-git", 2, [], kind="signal", signal=("group", "SIGINT"), repeat=3,
                      last="KeyboardInterrupt")
        call = {"name": "git", "args": [arg.encode().hex() for arg in ("rev-parse", "--verify")]}
        plans = {"old": [[], ["tool"], []], "rust": [[], [], ["tool"]]}

        class Ctx:
            notes = []
        saved = m.execute_signal, m.normalized
        try:
            def fake(ctx, case, side, env, argv, checked=None):
                return m.Result(-2, b"", b"KeyboardInterrupt\n", [call], {"refs": "", "config": ""},
                                residue=plans[side].pop(0))
            m.execute_signal = fake
            m.normalized = lambda ctx, case, side, value: value
            m.run_signal_case(Ctx(), case, {}, [], {})
            plans = {"old": [[], [], []], "rust": [[], ["tool"], []]}
            with self.assertRaises(m.Failure):
                m.run_signal_case(Ctx(), case, {}, [], {})
        finally:
            m.execute_signal, m.normalized = saved


class RacyMarkTests(unittest.TestCase):
    """群全体へ送る SIGINT(順序を決めない)の、競り合いで有無が決まる印(act=sigint)の範囲の比べ方。"""

    STATE = {"signals": ["dfl"], "mask": [], "fds": [[0, 0, "chr"]]}

    def record(self, pid=100, sub="rev-parse"):
        return {"name": "git", "pid": pid, "state": self.STATE,
                "args": [arg.encode().hex() for arg in ("-C", "d", "-c", "a=b", sub, "--verify", "x")]}

    def mark(self, pid=100):
        return {"act": "sigint", "pid": pid}

    def case(self, catching=True, how="group", repeat=3):
        m = module()
        reply = {"mark": "@MARK@", "sleep": 30, **({"catch_sigint": True} if catching else {})}
        return m.Case("racy", "sigint-git", 2, [], path="fake-git", state={"rev-parse": reply}, kind="signal",
                      signal=(how, "SIGINT"), repeat=repeat, last="KeyboardInterrupt", git_calls=("rev-parse",))

    def run_plans(self, case, plans):
        m = module()

        class Ctx:
            notes = []
        saved = m.execute_signal, m.normalized
        try:
            def fake(ctx, case, side, env, argv, checked=None):
                return m.Result(-2, b"", b"KeyboardInterrupt\n", plans[side].pop(0), {"refs": "", "config": ""},
                                waited=0.3)
            m.execute_signal = fake
            m.normalized = lambda ctx, case, side, value: value
            m.run_signal_case(Ctx(), case, {}, [], {})
        finally:
            m.execute_signal, m.normalized = saved
        return Ctx.notes

    def test_presence_of_the_mark_alone_may_differ(self):
        with_mark, without = [self.record(), self.mark()], [self.record()]
        notes = self.run_plans(self.case(), {"old": [with_mark, with_mark, with_mark],
                                             "rust": [with_mark, without, with_mark]})
        self.assertIn("racy: SIGINT の印(act=sigint)があった回 旧版 3/3・Rust 2/3 (競り合いで有無が決まる印。06:58 の決定)",
                      notes)
        # 旧版の回で一度も出なかった形でも、印なしは競り合いの結果として起こりうるので範囲に入る。
        self.run_plans(self.case(), {"old": [with_mark] * 3, "rust": [without] * 3})
        self.run_plans(self.case(), {"old": [without] * 3, "rust": [with_mark, without, with_mark]})
        # pid は実行ごとに変わる(同じ回の呼出しと印の pid が同じならよい)。
        self.run_plans(self.case(), {"old": [[self.record(7), self.mark(7)]] * 3,
                                     "rust": [[self.record(8), self.mark(8)]] * 3})

    def test_forms_outside_the_legacy_range_fail(self):
        m = module()
        good = [self.record(), self.mark()]
        for name, rust in (("信号の前の呼出しが欠ける", [self.mark()]),
                           ("印が 2 回", [self.record(), self.mark(), self.mark()]),
                           ("印が呼出しより前", [self.mark(), self.record()]),
                           ("印の pid が違う", [self.record(100), self.mark(101)]),
                           ("印の中身が違う", [self.record(), dict(self.mark(), extra=1)]),
                           ("呼出しが違う", [self.record(sub="cat-file"), self.mark()]),
                           ("呼出しが増える", [self.record(), self.mark(), self.record(101)])):
            with self.subTest(name):
                with self.assertRaises(m.Failure):
                    self.run_plans(self.case(), {"old": [good] * 3, "rust": [good, rust, good]})
        # SIGINT を捕まえない偽の git では、印は起こりえない(旧版・Rust のどちらに出ても不合格)。
        for plans in ({"old": [[self.record()]] * 3, "rust": [[self.record()], good, [self.record()]]},
                      {"old": [[self.record()], good, [self.record()]], "rust": [[self.record()]] * 3}):
            with self.subTest(catching=False):
                with self.assertRaises(m.Failure):
                    self.run_plans(self.case(catching=False), plans)

    def test_ordered_signal_cases_still_need_exact_calls(self):
        m = module()
        good = [self.record(), self.mark()]
        self.run_plans(self.case(how="pid", repeat=1), {"old": [good], "rust": [good]})
        for rust in ([self.record()], [self.record(), self.mark(), self.mark()]):
            with self.subTest(len(rust)):
                with self.assertRaises(m.Failure):
                    self.run_plans(self.case(how="pid", repeat=1), {"old": [good], "rust": [rust]})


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
                 b'    x\n  File "publish-guard.py", line 68, in git\n    y\nValueError: v\n')
        # いちばん内側の、補助(git)でない旧版の行(:100 は local_checked_sha)の単位。
        self.assertEqual(m.classify(result(code=1, stderr=trace)), {2})
        elsewhere = b'Traceback (most recent call last):\n  File "x.py", line 3, in f\n    y\nValueError: v\n'
        self.assertEqual(m.classify(result(code=1, stderr=elsewhere)), set())
        # 文が単位を 1 つに決めないときは、偽の git の最後の呼出しで決める。
        call = {"name": "git", "args": [arg.encode().hex() for arg in ("-C", "d", "-c", "x=y", "push", "origin")]}
        self.assertEqual(m.classify(result(code=1, stderr="外部コマンドが時間切れ\n".encode(), calls=[call])), {4})

    def test_git_calls_decide_the_unit(self):
        m = module()
        def call(*args):
            return {"name": "git", "args": [arg.encode().hex() for arg in ("-C", "d", "-c", "a=b", *args)]}
        self.assertEqual(m.calls_unit([call("rev-parse", "--verify", "--quiet", "refs/heads/x")]), 2)
        self.assertEqual(m.calls_unit([call("rev-parse", "--verify"), call("cat-file", "-e", "x")]), 2)
        self.assertEqual(m.calls_unit([call("rev-parse", "--path-format=absolute", "--git-dir")]), 3)
        self.assertEqual(m.calls_unit([call("remote", "get-url", "--push", "--all", "origin")]), 3)
        self.assertEqual(m.calls_unit([call("push", "origin", "x")]), 4)
        self.assertEqual(m.calls_unit([call("config", "--local", "--replace-all", "branch.x.remote", "origin")]), 4)
        self.assertIsNone(m.calls_unit([{"name": "gh", "args": []}]))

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

    def test_unit2_cases_carry_their_ending_and_git_calls(self):
        m = module()
        for case in m.all_cases():
            with self.subTest(case.name):
                if case.unit == 2:
                    self.assertIsNotNone(case.last)
                if case.path in m.FAKE_GIT_PATHS:
                    self.assertTrue(case.git_calls)
        # 偽の git を使うのに git_calls が無いケースは、ケースの一覧を作る所で止める。
        saved = m.unit2_cases
        try:
            m.unit2_cases = lambda: [m.Case("x", "child", 2, [], path="fake-git", last="x")]
            with self.assertRaises(m.Failure):
                m.all_cases()
        finally:
            m.unit2_cases = saved

    def test_ending_must_match_the_whole_last_line(self):
        m = module()
        case = m.Case("t", "child", 2, [], last="PR 公開に必要な固定値が無い")
        m.check_last(case, result(code=1, stderr="x\nPR 公開に必要な固定値が無い\n".encode()))
        for stderr in ("Git の公開前後の照合または送信が失敗した\n", "PR 公開に必要な固定値が無い\nx\n",
                       "PR 公開に必要な固定値が無いです\n", ""):
            with self.subTest(stderr):
                with self.assertRaises(m.Failure):
                    m.check_last(case, result(code=1, stderr=stderr.encode()))
        with self.assertRaises(m.Failure):
            m.check_last(m.Case("t", "child", 2, []), result(code=1, stderr=b"x\n"))
        # 単位 1 のケースは、止まる段の単位で照らす(最後の行を持たなくてよい)。
        m.check_last(m.Case("t", "args", 1, []), result())
        # verify_unit も、止まる段の単位が合っていても最後の行が違えば止める(Git の文は単位 2 にも当たる)。
        with self.assertRaises(m.Failure):
            m.verify_unit(None, case, {}, [], result(code=1, stderr="Git の公開前後の照合または送信が失敗した\n".encode()))

    def test_fake_git_cases_need_the_expected_git_calls_on_both_sides(self):
        m = module()
        case = m.Case("t", "child", 2, [], path="fake-git", last="x", git_calls=("rev-parse", "cat-file"))
        state = {"signals": ["dfl"], "mask": [], "fds": [[0, 0, "chr"]]}

        def call(*args, **extra):
            return dict({"name": "git", "args": [arg.encode().hex() for arg in ("-C", "d", "-c", "a=b", *args)],
                         "state": state}, **extra)
        good = [call("rev-parse", "--verify"), {"act": "note"}, call("cat-file", "-e", "x")]
        m.check_git_calls(case, result(calls=good), "old")
        for calls in ([], [call("rev-parse", "--verify")], [call("cat-file", "-e"), call("rev-parse", "--verify")],
                      [*good, call("push")], [call("rev-parse", "--verify"), call("cat-file", "-e", state={})]):
            with self.subTest(calls=len(calls)):
                with self.assertRaises(m.Failure):
                    m.check_git_calls(case, result(calls=calls), "rust")
        with self.assertRaises(m.Failure):
            m.check_git_calls(m.Case("t", "child", 2, [], path="search"), result(calls=good), "old")
        # 偽の git を使わないケースは、git_calls が無ければ照らさない。
        m.check_git_calls(m.Case("t", "child", 2, [], path="no-git"), result(), "old")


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

    def test_path_free_cases_must_use_a_local_only_origin(self):
        m = module()
        argv = ["--dir", "@WORK@", "--sha", "@SHA@", "--branch", "task/x", "--config-digest", "c", "--repo", ""]
        self.refused(m.Case("no-path", "child", 2, argv, path="none"))
        self.refused(m.Case("no-path-https", "child", 2, argv, path="none", send_guard={"path_free": True}))
        local = [a.replace("@WORK@", "@WORK_LOCAL@") for a in argv]
        # 既定の gh を /bin:/usr/bin で探さないよう、--gh に偽の gh を明示で渡すか push-only にする。
        self.refused(m.Case("no-path-default-gh", "child", 2, local, path="none", send_guard={"path_free": True}))
        self.refused(m.Case("no-path-gh-name", "child", 2, local + ["--gh", "gh"], path="none",
                            send_guard={"path_free": True}))
        self.refused(m.Case("no-path-gh-later", "child", 2, local + ["--gh", "@GH@", "--gh", "gh"], path="none",
                            send_guard={"path_free": True}))
        for extra in (["--gh", "@GH@"], ["--g=@GH@"], ["--push-only"]):
            with self.subTest(extra):
                ok = m.Case("no-path-local", "child", 2, local + extra, path="none", send_guard={"path_free": True})
                m.safety(self.ctx, ok, m.case_env(self.ctx, ok), [m.resolve(self.ctx, a) for a in ok.argv])
        # PATH の無いケースでも、--gh に渡した本物の実行ファイルは止める。
        self.refused(m.Case("no-path-gh", "child", 2, local + ["--gh", "/bin/true"], path="none",
                            send_guard={"path_free": True}))

    def test_comparator_made_launch_failures_are_allowed_as_gh(self):
        m = module()
        for fake in self.ctx.fakes.launch_fakes:
            with self.subTest(fake):
                case = m.Case("launch-gh", "pr", 5, self.argv("--gh", fake))
                m.safety(self.ctx, case, m.case_env(self.ctx, case), [m.resolve(self.ctx, a) for a in case.argv])
        copied = self.temp / "copied-no-shebang"
        shutil.copy(self.ctx.fakes.launch_fakes[0], copied)
        self.refused(m.Case("copied-gh", "pr", 5, self.argv("--gh", str(copied))))

    def test_path_variants_keep_the_fake_gh_and_ssh(self):
        m = module()
        for name in self.ctx.fakes.paths:
            with self.subTest(name):
                case = m.Case("variant", "child", 2, self.argv(), path=name)
                m.safety(self.ctx, case, m.case_env(self.ctx, case), [m.resolve(self.ctx, a) for a in case.argv])
        with self.assertRaises(m.Failure):
            m.case_env(self.ctx, m.Case("unknown", "child", 2, [], path="nowhere"))

    def test_variables_outside_the_allowed_set_are_refused(self):
        m = module()
        for name in ("PYTHONPATH", "PYTHONWARNINGS", "GIT_ASKPASS", "SSH_ASKPASS", "LD_PRELOAD"):
            with self.subTest(name):
                self.refused(m.Case("env", "args", 1, ["-h"], env={name: "x"}))

    def test_fakes_refuse_unexpected_urls_services_and_commands(self):
        module().check_fakes(self.ctx)

    def test_fakes_check_fails_when_the_recorder_does_not_run(self):
        """記録係を、何も記録せずに終了 1 する実行ファイルへ替えると、起動の前の自己検査が止める。"""
        m = module()
        recorder = self.ctx.fakes.bin.parent / "fakes" / "r4n_state_probe"
        backup = recorder.with_name("r4n_state_probe.saved")
        shutil.copy2(recorder, backup)
        try:
            shutil.copy2(os.path.realpath(shutil.which("false")), recorder)
            with self.assertRaises(m.Failure) as caught:
                m.check_fakes(self.ctx)
            self.assertIn("偽の git", str(caught.exception))
        finally:
            os.replace(backup, recorder)
        m.check_fakes(self.ctx)

    def test_recorder_failure_leaves_a_mark_that_fails_the_comparator(self):
        """記録係が失敗する(記録のファイルを開けずに終了 125)と、印のファイルが残り、記録を読む所で止める。"""
        m = module()
        marker = self.ctx.fakes.recorder_failed
        broken = self.temp / "broken-tool"
        m.write_fake(broken, self.ctx.fakes.bin.parent / "fakes" / "r4n-fake.py", self.temp / "missing-dir" / "x.jsonl",
                     "broken", "git")
        try:
            done = m.run_command([str(broken), "--version"], cwd=str(self.temp), env=dict(self.ctx.base_env),
                                 timeout=60)
            self.assertEqual(done.returncode, 125)
            self.assertTrue(marker.exists())
            with self.assertRaises(m.Failure) as caught:
                self.ctx.fakes.read()
            self.assertIn("記録のファイルを開けない", str(caught.exception))
            self.ctx.fakes.clear()
            with self.assertRaises(m.Failure):
                self.ctx.fakes.read()
        finally:
            marker.unlink(missing_ok=True)
        self.ctx.fakes.read()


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

    # 記録係を壊したときに、呼出し 0 件・最後の行が Git の文のまま合格していたケース(ITER 6 の実測)。
    RECORDER_CASES = ("child-record", "child-search", "decode-rev-parse-stdout-ff", "decode-cat-file-stderr-middle",
                      "timeout-git-rev-parse-sleeper", "timeout-git-cat-file-holder")

    def test_fake_git_cases_pass_with_a_working_recorder(self):
        # 包みの側の標準エラーは固定名にしないので、呼出履歴の無い 2 件で確かめる(壊したときの対照)。
        for name in ("child-record", "child-search"):
            with self.subTest(name):
                self.run_with("same", name)

    def test_fake_git_cases_fail_when_the_recorder_does_not_run(self):
        m = module()
        recorder = self.temp / "fakes" / "r4n_state_probe"
        backup = recorder.with_name("r4n_state_probe.saved")
        shutil.copy2(recorder, backup)
        saved = m.check_git_calls
        try:
            shutil.copy2(os.path.realpath(shutil.which("false")), recorder)
            for name in self.RECORDER_CASES:
                with self.subTest(name):
                    with self.assertRaises(m.Failure) as caught:
                        self.run_with("same", name)
                    self.assertIn("偽の git の呼出しが期待と違う", str(caught.exception))
            # git の呼出しの照らしを外しても、意図した終わり方(最後の行)の照らしが止める。
            m.check_git_calls = lambda case, result, side: None
            for name in self.RECORDER_CASES:
                with self.subTest(name, only="last"):
                    with self.assertRaises(m.Failure) as caught:
                        self.run_with("same", name)
                    self.assertIn("最後の行", str(caught.exception))
        finally:
            m.check_git_calls = saved
            os.replace(backup, recorder)

    def test_recorder_failure_in_a_case_fails_the_comparator(self):
        m = module()
        config = Path(self.ctx.fakes.paths["fake-git"]) / "git.r4n-config"
        saved = config.read_text()
        lines = saved.split("\n")
        lines[1] = str(self.temp / "missing-dir" / "git.jsonl")
        config.write_text("\n".join(lines))
        try:
            with self.assertRaises(m.Failure) as caught:
                self.run_with("same", "child-record")
            self.assertIn("記録係(r4n_state_probe)が失敗した", str(caught.exception))
        finally:
            config.write_text(saved)
            self.ctx.fakes.recorder_failed.unlink(missing_ok=True)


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
