#!/usr/bin/env python3
"""R4N(#546)の比較器(check_r4n.py)自身の検査。

わざと違う結果(文・順・終了値・標準出力・偽の道具の呼出し・送り先)・固定期待と違う検査入口・止まる段の単位の
書き違い・0 件の群・標準エラーに出ない旧版の文・対応づけられない呼出履歴のパスを、比較器が合格にしないことを確かめる。
送らない代役の安全の確かめ(環境の設定だけの pushInsteadOf・ケースの環境の予約の名前・許可一覧に無い origin で
送りに届く形・本物の ssh を指す上書きで送りに届く形)が、旧版も Rust も起動せずに止めることも確かめる。
並べて流す形(--jobs)は、件の欠け・重なり・子の失敗・子の異常終了を不合格にすることと、親か子が途中で止まっても
子・偽の道具・一時フォルダが残らないことを確かめる。

使い方(リポジトリの直下で): python3 -B native/ci/test_r4n.py
比較器(check_r4n.py)は、比べる前にこの検査を先に流す(subject に比較器のモジュールを入れる)。
"""
from collections import Counter
import contextlib
import errno
import hashlib
import io
import json
import importlib.util
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

# 比較器(check_r4n.py)を読み込むときに、__pycache__ を作らない(-B を付けずに流しても)。
sys.dont_write_bytecode = True
subject = None
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build  # noqa: E402
from check_r4u import this_python  # noqa: E402

# 自分を動かしている Python の本体。Mac の framework の Python では sys.executable は起動用のプログラムで、差し込みの変数が
# そこで消費され、替わった後の本体に効かない。
PYTHON = this_python()
# 偽の gh でない、どの機械にもある実行ファイル(/bin/true は Mac に無い)。
EXECUTABLE = "/bin/cat"


def module():
    global subject
    if subject is None:
        spec = importlib.util.spec_from_file_location("check_r4n_under_test", HERE / "check_r4n.py")
        loaded = importlib.util.module_from_spec(spec)
        sys.modules["check_r4n_under_test"] = loaded
        spec.loader.exec_module(loaded)
        subject = loaded
    return subject


# 信号を受ける時点で動きが変わる偽の親。子を起動して印を書き、印から window 秒の間に信号が届くと子を残して終わり、その後に
# 届くと子を止めて終わる(旧版の Popen の途中と、子の待ちの中のまね)。how が stop なら、印の後に自分を止める。
EARLY_PARENT = """
import json, os, signal, subprocess, sys, time
root, name, window, life, how = sys.argv[1:]
number = getattr(signal, name)
child = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(60)", root], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
with open(os.path.join(root, "procs", "child.json"), "w") as handle:
    json.dump({"pid": child.pid, "pgid": os.getpgid(child.pid), "role": "tool"}, handle)
def receive(received, frame):
    if time.monotonic() - written >= float(window):
        child.kill()
        child.wait()
    signal.signal(received, signal.SIG_DFL)
    os.kill(os.getpid(), received)
signal.signal(number, receive)
written = time.monotonic()
open(os.path.join(root, "marks", "mark"), "w").close()
if how == "stop":
    os.kill(os.getpid(), signal.SIGSTOP)
time.sleep(float(life))
"""


def build_silent_recorder(target):
    """何も記録せずに終了 1 する実行ファイルを作る(Mac は、system の `false` の写しの起動を止めることがある)。"""
    source = target.with_name("silent.c")
    source.write_text("int main(void) { return 1; }\n")
    subprocess.run(["cc", "-o", str(target), str(source)], check=True)
    source.unlink()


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

    def waited_runs(self, plans, bad=(), marked=(), **options):
        """旧版と Rust の待った時間の並びを渡して 1 件を流す。戻り値は、側ごとに流した回数と記録(不合格なら例外)。"""
        m = module()
        case = m.Case("wait", "sigint-git", 2, [], kind="signal", signal=("pid", "SIGINT"), last="KeyboardInterrupt",
                      **options)
        call = {"name": "git", "args": [arg.encode().hex() for arg in ("rev-parse", "--verify")]}
        used = {"old": 0, "rust": 0}

        class Ctx:
            notes = []

        def fake(ctx, case, side, env, argv, checked=None):
            used[side] += 1
            code = 1 if (side, used[side]) in bad else -2
            calls = [call, {"act": "finished"}] if (side, used[side]) in marked else [call]
            return m.Result(code, b"", b"KeyboardInterrupt\n", calls, {"refs": "", "config": ""},
                            waited=plans[side][used[side] - 1])
        with mock.patch.object(m, "execute_signal", fake), \
                mock.patch.object(m, "normalized", lambda ctx, case, side, value: value), \
                contextlib.redirect_stderr(io.StringIO()) as shown:
            try:
                m.run_signal_case(Ctx(), case, {}, [], {})
            except m.Failure as error:
                return used, str(error), shown.getvalue()
        return used, list(Ctx.notes), shown.getvalue()

    def test_a_different_wait_is_measured_again_on_both_sides(self):
        # 同じ区分なら 1 回だけ。
        self.assertEqual(self.waited_runs({"old": [0.3], "rust": [0.3]}), ({"old": 1, "rust": 1}, [], ""))
        # 1 回だけの遅れ(どちらの側でも): 両側を同じ回数だけ測り直して合格し、記録に出す。
        for plans in ({"old": [2.1, 0.3], "rust": [0.3, 0.3]}, {"old": [0.3, 0.3], "rust": [2.1, 0.3]}):
            with self.subTest(plans):
                used, notes, shown = self.waited_runs(plans)
                self.assertEqual(used, {"old": 2, "rust": 2})
                self.assertEqual(len(notes), 1)
                self.assertRegex(notes[0], r"^wait: 測り直し: .*2\.100 秒.*1/3 回目")
                self.assertIn(notes[0], shown)

    def test_a_lasting_difference_of_the_wait_is_refused(self):
        for plans in ({"old": [2.5] * 3, "rust": [0.3] * 3}, {"old": [0.3] * 3, "rust": [2.5] * 3}):
            with self.subTest(plans):
                used, message, _shown = self.waited_runs(plans)
                self.assertEqual(used, {"old": 3, "rust": 3})
                self.assertIn("3 回測ってもそろわない", message)
                self.assertIn("3/3 回目", message)

    def test_rust_that_does_not_wait_is_refused_at_once(self):
        for plans, count in (({"old": [0.3] * 3, "rust": [0.001, 0.3, 0.3]}, 1),
                             ({"old": [0.3] * 3, "rust": [2.5, 0.001, 0.3]}, 2)):
            with self.subTest(plans):
                used, message, _shown = self.waited_runs(plans)
                self.assertEqual(used, {"old": count, "rust": count})
                self.assertIn("Rust は待たずに終わった", message)
                self.assertEqual("測り直し" in message, count == 2)
        # SIGINT を無視して起動する件は、送るのが遅れると時間が短くなるので、測り直す。
        used, notes, _shown = self.waited_runs({"old": [0.6] * 3, "rust": [0.1, 0.6, 0.6]}, launch={"ignore_sigint": True})
        self.assertEqual((used, len(notes)), ({"old": 2, "rust": 2}, 1))

    def test_another_difference_while_measuring_again_is_refused(self):
        for bad in (("rust", 2), ("old", 2)):
            with self.subTest(bad):
                used, message, _shown = self.waited_runs({"old": [0.3] * 3, "rust": [2.5, 0.3, 0.3]}, bad=[bad])
                self.assertIsInstance(message, str)
                self.assertNotIn("そろわない", message)
                self.assertIn("wait: 測り直し: ", message)
                self.assertEqual(max(used.values()), 2)

    def test_a_tool_that_finished_before_a_late_kill_is_measured_again(self):
        # 親が終わるのが 1 回だけ遅れ、偽の道具が先に自分で終わった: 両側を測り直して合格し、記録に出す。
        for side, slow in (("rust", {"old": [0.3, 0.3], "rust": [1.6, 0.3]}), ("old", {"old": [1.6, 0.3], "rust": [0.3, 0.3]})):
            with self.subTest(side):
                used, notes, shown = self.waited_runs(slow, marked=[(side, 1)])
                self.assertEqual((used, len(notes)), ({"old": 2, "rust": 2}, 1))
                self.assertRegex(notes[0], r"^wait: 測り直し: 親が終わるのが遅れ.*1\.600 秒。1/3 回目")
                self.assertIn(notes[0], shown)
        # 2 つの理由の測り直しは、合わせて 3 回まで。
        plans = {"old": [0.3] * 4, "rust": [1.6, 2.5, 1.6, 0.3]}
        used, message, _shown = self.waited_runs(plans, marked=[("rust", 1), ("rust", 3)])
        self.assertEqual(used, {"old": 3, "rust": 3})
        self.assertIsInstance(message, str)
        # 待ちが長い実装は、続けて遅れるので不合格。
        used, message, _shown = self.waited_runs({"old": [0.3] * 3, "rust": [1.6] * 3}, marked=[("rust", n) for n in (1, 2, 3)])
        self.assertEqual(used, {"old": 3, "rust": 3})
        self.assertIsInstance(message, str)
        # 親が早く終わったのに印がある(時間で説明できない)か、ほかも違えば、測り直さない。
        for plans, bad in (({"old": [0.3], "rust": [0.3]}, []), ({"old": [0.3], "rust": [1.6]}, [("rust", 1)])):
            used, message, _shown = self.waited_runs(plans, marked=[("rust", 1)], bad=bad)
            self.assertEqual(used, {"old": 1, "rust": 1})
            self.assertIsInstance(message, str)

    def test_a_fake_tool_waits_for_the_news_of_the_signal(self):
        """偽の道具の until: 知らせのファイルができるまで終わらず、できた後は決めた長さだけ眠る。"""
        m = module()
        with tempfile.TemporaryDirectory(prefix="r4n-until-") as folder:
            root = Path(folder)
            (root / "logs").mkdir()
            (root / "procs").mkdir()
            start = m.FAKE_HELPER.index("def note(")
            code = m.FAKE_HELPER[start:m.FAKE_HELPER.index("PROCS = os.path")]
            helper = root / "helper.py"
            helper.write_text("import json, os, signal, sys, time\nPROCS = sys.argv[1]\n" + code
                              + "behave(sys.argv[2], os.getpid(), json.loads(sys.argv[3]))\n")
            mark = root / "mark"
            reply = {"mark": str(mark), "until": 60, "sleep": 0.3}
            process = subprocess.Popen([sys.executable, "-I", str(helper), str(root / "procs"), str(root / "logs" / "log"),
                                        json.dumps(reply)])
            try:
                deadline = time.monotonic() + 60
                while not mark.exists() and time.monotonic() < deadline:
                    time.sleep(0.005)
                time.sleep(1)       # 眠りより長く知らせないでも、終わらない
                self.assertIsNone(process.poll())
                told = time.monotonic()
                mark.with_name("mark.sent").touch()
                self.assertEqual(process.wait(timeout=60), 0)
                self.assertGreaterEqual(time.monotonic() - told, 0.3)
            finally:
                process.kill()
                process.wait()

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

    def test_mark_of_the_fake_gh_comes_after_its_stdin(self):
        m = module()
        case = m.replace(self.case(), state=None, unit=5, group="sigint-gh", git_calls=None, path="standard",
                         gh={"create": {"mark": "@MARK@", "sleep": 30, "catch_sigint": True}})
        call = dict(self.record(), name="gh")
        stdin = {"act": "stdin", "pid": 100, "data": ""}
        self.assertEqual(m.split_racy(case, "old", [call, stdin, self.mark()]), ([call, stdin], True))
        self.assertEqual(m.split_racy(case, "old", [call, stdin]), ([call, stdin], False))
        for calls in ([stdin, self.mark()], [call, dict(stdin, pid=101), self.mark()], [call, stdin, stdin, self.mark()]):
            with self.assertRaises(m.Failure):
                m.split_racy(case, "rust", calls)

    def test_group_twice_is_also_compared_by_range(self):
        good, without = [self.record(), self.mark()], [self.record()]
        self.run_plans(self.case(how="group2"), {"old": [good] * 3, "rust": [good, without, good]})

    def test_ordered_signal_cases_still_need_exact_calls(self):
        m = module()
        good = [self.record(), self.mark()]
        self.run_plans(self.case(how="pid", repeat=1), {"old": [good], "rust": [good]})
        for rust in ([self.record()], [self.record(), self.mark(), self.mark()]):
            with self.subTest(len(rust)):
                with self.assertRaises(m.Failure):
                    self.run_plans(self.case(how="pid", repeat=1), {"old": [good], "rust": [rust]})


class RerunTests(unittest.TestCase):
    """SIGINT を 2 回送る 5 件の測り直し(#597): 標準エラーの形だけが理由の回を上限まで測り直し、ほかの違いは隠さない。"""

    LIB = "/py/lib/python3.10"
    START = b"Traceback (most recent call last):\n"
    # 旧版の「ふつう」の形(呼出履歴が 1 つ)と、呼出履歴が 2 つ続く形(1 つ目は、例外を捕まえた subprocess.py の段から始まる)。
    OLD = START + f"""  File "{LIB}/subprocess.py", line 505, in run
    stdout, stderr = process.communicate(input, timeout=timeout)
KeyboardInterrupt
""".encode()
    FIRST = START + f"""  File "{LIB}/subprocess.py", line 1154, in communicate
    stdout, stderr = self._communicate(input, endtime, timeout)
KeyboardInterrupt
""".encode()
    TWO = FIRST + b"\nDuring handling of the above exception, another exception occurred:\n\n" + OLD
    RUST = START + b'  File "publish-guard.py", line 397, in <module>\nKeyboardInterrupt\n'
    SHUTDOWN = f"""Exception ignored in: <module 'threading' from '{LIB}/threading.py'>
Traceback (most recent call last):
  File "{LIB}/threading.py", line 1547, in _shutdown
    _main_thread._stop()
KeyboardInterrupt:\x20
""".encode()
    # 実物の「途中で切れた」形: 先頭からの一部分の後に、改行が 1 つ付く(1 文字も書けなかった回は改行だけ)。
    CUT, RUST_CUT = OLD[:40] + b"\n", RUST[:40] + b"\n"
    # 途中の文字が抜けた形(「ふつう」の条件は満たす)。
    LOST, RUST_LOST = OLD.replace(b"in run\n", b"in run"), RUST.replace(b", line 397", b"")
    GROUP, ONCE = "sigint-child-group2", "sigint-git-rev-parse-twice"
    STATE = {"signals": ["dfl"], "mask": [], "fds": [[0, 0, "chr"]]}

    def case(self, name=GROUP, **changes):
        m = module()
        how = {self.GROUP: "group2", self.ONCE: "pid2"}.get(name, "pid2")
        return m.replace(m.Case(name, "sigint-git", 2, [], path="fake-git", state={"rev-parse": {"mark": "@MARK@"}},
                                kind="signal", signal=(how, "SIGINT"), repeat=20 if name == self.GROUP else 1,
                                last="KeyboardInterrupt", git_calls=("rev-parse",)), **changes)

    def one(self, stderr, **changes):
        """1 回の実行の結果(changes は、標準エラーのほかの欄だけを変える)。"""
        call = {"name": "git", "pid": 1, "state": self.STATE,
                "args": [arg.encode().hex() for arg in ("-C", "d", "rev-parse", "--verify", "x")]}
        return module().replace(result(code=-2, stderr=stderr, calls=[call]), **changes)

    def run_plans(self, case, old=(), rust=()):
        """旧版と Rust の結果を old・rust の順に返し、尽きたら「ふつう」の形を返す(run_case の全体を流す)。
        戻り値は、流した回数(側ごと)と記録の行と、不合格の文(合格なら None)。"""
        m = module()
        plans = {"old": list(old), "rust": list(rust)}
        counts = Counter()

        def fake(ctx, case, side, env, argv, checked):
            counts[side] += 1
            step = plans[side].pop(0) if plans[side] else {"old": self.OLD, "rust": self.RUST}[side]
            if isinstance(step, BaseException):
                raise step
            return self.one(step) if isinstance(step, bytes) else step
        ctx = types.SimpleNamespace(notes=[], python=types.SimpleNamespace(dirs=(self.LIB,)))
        names = {(self.LIB + "/subprocess.py").encode(): b"subprocess.py"}
        failure = None
        with mock.patch.multiple(m, execute_signal=fake, prepare_world=lambda *a: None, safety=lambda *a: {},
                                 case_env=lambda *a: {}, case_marks=lambda *a: {}, path_map=lambda ctx: names):
            try:
                m.run_case(ctx, case)
            except m.Failure as error:
                failure = str(error)
        return counts, ctx.notes, failure

    def counted(self, case, old, rust):
        limits = module().RERUN_LIMITS[case.name]
        return f"{case.name}: 測り直した回数 旧版 {old} 回(上限 {limits['old']} 回)・Rust {rust} 回(上限 {limits['rust']} 回)"

    def refused(self, case, message, old=(), rust=()):
        """不合格になり、その文に message と、側ごとの回数の行がある。"""
        counts, notes, failure = self.run_plans(case, old, rust)
        self.assertIsNotNone(failure, "合格になった")
        self.assertIn(message, failure)
        self.assertIn(f"{case.name}: 測り直した回数 旧版 ", failure)
        return counts, failure

    def test_forms_are_read_in_the_order_of_the_table(self):
        m = module()
        paths = (self.LIB + "/threading.py",)
        for label, data, normals, form in (
                ("呼出履歴が 1 つ", self.OLD, [self.OLD, self.TWO], m.FORM_NORMAL),
                ("呼出履歴が 2 つ", self.TWO, [self.OLD, self.TWO], m.FORM_NORMAL),
                ("終了の処理", self.OLD + self.SHUTDOWN, [self.TWO, self.OLD], m.FORM_SHUTDOWN),
                ("2 つの後の終了の処理", self.TWO + self.SHUTDOWN, [self.TWO], m.FORM_SHUTDOWN),
                ("終了の処理の内包表記の段", self.OLD + self.SHUTDOWN.replace(b"_shutdown", b"<listcomp>"), [self.OLD], m.FORM_SHUTDOWN),
                ("前の部分を照らす相手が無い終了の処理", self.OLD + self.SHUTDOWN, [], m.FORM_OTHER),
                ("前の部分が「ふつう」の回と違う終了の処理", self.TWO + self.SHUTDOWN, [self.OLD], m.FORM_OTHER),
                ("前の部分が切れた終了の処理", self.CUT + self.SHUTDOWN, [self.OLD], m.FORM_OTHER),
                ("改行だけ", b"\n", [self.OLD], m.FORM_CUT), ("行の途中", self.OLD[:60] + b"\n", [self.OLD], m.FORM_CUT),
                ("行の終わり", self.START + b"\n", [self.OLD], m.FORM_CUT),
                ("最後の文字だけが無い", self.OLD[:-2] + b"\n", [self.OLD], m.FORM_CUT),
                ("最後の改行だけを欠いた一部分と改行(全文と同じ)", self.OLD[:-1] + b"\n", [self.OLD], m.FORM_NORMAL),
                ("空", b"", [self.OLD], m.FORM_OTHER), ("改行の無い一部分", self.OLD[:60], [self.OLD], m.FORM_OTHER),
                ("行の終わりの改行までで切れた", self.START, [self.OLD], m.FORM_CUT),
                ("最後の改行だけが無い", self.OLD[:-1], [self.OLD], m.FORM_OTHER),
                ("全文と余分な改行", self.OLD + b"\n", [self.OLD], m.FORM_OTHER),
                ("一部分と余分な改行 2 つ", self.OLD[:60] + b"\n\n", [self.OLD], m.FORM_OTHER),
                ("1 つ目の最後の行で切れた", self.FIRST, [self.OLD, self.TWO], m.FORM_CUT),
                ("1 つ目の行の終わりで切れた", self.FIRST + b"\n", [self.OLD, self.TWO], m.FORM_CUT),
                ("2 つ目の途中の行の終わりで切れた", self.FIRST + b"\nDuring handling of the above exception, another exception "
                 b"occurred:\n\n", [self.OLD, self.TWO], m.FORM_CUT),
                ("一番多い全文が呼出履歴 1 つの回なら、2 つの回の一部分は当たらない", self.FIRST + b"\n",
                 [self.TWO, self.OLD, self.OLD], m.FORM_OTHER),
                ("抜けた回の一部分", self.LOST[:-5] + b"\n", [self.LOST, self.OLD, self.OLD], m.FORM_OTHER),
                ("照らす相手が無い", self.FIRST, [self.FIRST], m.FORM_NORMAL),
                ("照らす相手が無い空", b"", [], m.FORM_OTHER),
                ("途中の行が違う", self.OLD[:60] + b"x", [self.OLD], m.FORM_OTHER),
                ("終了の処理だけ", self.SHUTDOWN, [self.OLD], m.FORM_OTHER),
                ("終了の処理が途中で切れた", (self.OLD + self.SHUTDOWN)[:-3], [self.OLD], m.FORM_OTHER),
                ("終了の処理の後に別の文", self.OLD + self.SHUTDOWN + b"x\n", [self.OLD], m.FORM_OTHER),
                ("ほかのモジュール", self.OLD + self.SHUTDOWN.replace(b"'threading'", b"'queue'"), [], m.FORM_OTHER),
                ("ほかのパス", self.OLD + self.SHUTDOWN.replace(self.LIB.encode(), b"/other"), [], m.FORM_OTHER),
                ("ほかのファイルの段", self.OLD + self.SHUTDOWN.replace(b'threading.py", line', b'queue.py", line'), [],
                 m.FORM_OTHER)):
            with self.subTest(label):
                self.assertEqual(m.stderr_form(data, normals, paths), form)

    def test_rust_cut_every_time_fails(self):
        case = self.case()
        counts, failure = self.refused(case, "測り直しの上限 5 回", rust=[self.RUST_CUT] * 30)
        self.assertEqual(counts, {"old": 20, "rust": 6})
        self.assertIn(self.counted(case, 0, 5), failure)
        self.assertEqual(failure.count(f"Rustの標準エラーの全文 {self.RUST_CUT!r}"), 6)

    def test_rust_text_that_is_not_a_prefix_fails(self):
        for text in (b"", self.RUST[:40], self.RUST[:-1], self.RUST + b"\n", self.RUST[:40] + b"x\n", self.RUST + b"x\n", b"thread 'main' panicked\n", self.OLD[:80]):
            with self.subTest(text):
                counts, failure = self.refused(self.case(), "測り直してよい形でない", rust=[text])
                self.assertEqual(counts, {"old": 20, "rust": 21})
                self.assertIn(f"Rustの標準エラーの全文 {text!r}", failure)

    def test_differences_other_than_stderr_are_never_measured_again(self):
        call = self.one(b"").calls[0]
        changes = {"終了値": (dict(code=1), "SIGINT による終わりでない"), "標準出力": (dict(stdout=b"x"), "標準出力が空でない"),
                   "呼出しの並び": (dict(calls=[]), "偽の git の呼出しが期待と違う"),
                   "呼出しの中身": (dict(calls=[dict(call, env=["41"])]), "偽の道具の呼出しが違う"),
                   "送り先": (dict(state={"refs": "x", "config": ""}), "送り先の ref か作業ツリーの設定が違う"),
                   "残る子": (dict(residue=["tool"]), "の範囲に無い")}
        for name in (self.GROUP, self.ONCE):
            for side, cut in (("old", self.CUT), ("rust", self.RUST_CUT)):
                if (name, side) == (self.ONCE, "rust"):
                    continue  # 測り直さない側(test_only_the_listed_cases_and_sides_are_measured_again)
                for what, (change, message) in changes.items():
                    with self.subTest(what, name=name, side=side):
                        case = self.case(name)
                        _, failure = self.refused(case, message, **{side: [self.one(cut, **change)]})
                        self.assertIn(repr(cut), failure)

    def test_residue_of_measured_again_runs_does_not_widen_the_range(self):
        cut = self.one(self.CUT, residue=["tool"])
        self.refused(self.case(), "の範囲に無い", old=[cut], rust=[self.one(self.RUST, residue=["tool"])])
        normal = self.one(self.OLD, residue=["tool"])
        self.assertIsNone(self.run_plans(self.case(), [cut, normal], [self.one(self.RUST_CUT, residue=["tool"])])[2])

    def test_old_cut_runs_within_the_limit_pass_and_are_recorded(self):
        for name, limit in ((self.GROUP, 5), (self.ONCE, 1)):
            case = self.case(name)
            for times in {1, limit}:
                with self.subTest(name, times=times):
                    counts, notes, failure = self.run_plans(case, [b"\n"] * times)
                    self.assertIsNone(failure)
                    self.assertEqual(counts, {"old": case.repeat + times, "rust": case.repeat})
                    self.assertIn(self.counted(case, times, 0), notes)
                    self.assertEqual(sum(note.endswith("旧版の標準エラーの全文 b'\\n'") for note in notes), times)
            with self.subTest(name, times=limit + 1):
                counts, failure = self.refused(case, f"測り直しの上限 {limit} 回", [b"\n"] * (limit + 1))
                self.assertEqual(counts, {"old": limit + 1})
                self.assertIn(self.counted(case, limit, 0), failure)

    def test_old_text_outside_the_forms_fails(self):
        for name in (self.GROUP, self.ONCE):
            for label, text in (("改行の無い一部分", self.OLD[:40]), ("空", b""), ("全文と余分な改行", self.OLD + b"\n"),
                                ("前の部分が違う終了の処理", self.TWO + self.SHUTDOWN),
                                ("前の部分が切れた終了の処理", self.CUT + self.SHUTDOWN)):
                with self.subTest(label, name=name):
                    case = self.case(name)
                    counts, failure = self.refused(case, "測り直してよい形でない", [text])
                    self.assertEqual(counts, {"old": case.repeat + 1})
                    self.assertIn(f"旧版の標準エラーの全文 {text!r}", failure)
        # 前の部分は、集めた「ふつう」の回のどれかの全文と同じならよい(1 つ目の回とは限らない)。
        self.assertIsNone(self.run_plans(self.case(), [self.TWO + self.SHUTDOWN, self.OLD, self.TWO])[2])

    def test_shutdown_form_is_measured_again_only_for_the_old_version(self):
        for name in (self.GROUP, self.ONCE):
            with self.subTest(name):
                case, text = self.case(name), self.OLD + self.SHUTDOWN
                counts, notes, failure = self.run_plans(case, [text])
                self.assertIsNone(failure)
                self.assertEqual(counts, {"old": case.repeat + 1, "rust": case.repeat})
                self.assertIn(self.counted(case, 1, 0), notes)
                self.assertTrue(any(repr(text) in note for note in notes))
                counts, failure = self.refused(case, "「終了の処理」の形", rust=[self.RUST + self.SHUTDOWN])
                self.assertEqual(counts["rust"], 1)
                self.assertIn(repr(self.RUST + self.SHUTDOWN), failure)
                self.refused(case, "測り直してよい形でない", [text + b"unknown\n"])

    def test_cut_around_the_end_of_the_first_traceback_is_counted(self):
        # 1 つ目の呼出履歴の直後で切れた回は、「ふつう」に見えても、そろった後に見分け直して数える(足りない分を流す)。
        case = self.case()
        counts, notes, failure = self.run_plans(case, [self.FIRST, *[self.TWO] * 19, self.FIRST + b"\n"])
        self.assertIsNone(failure)
        self.assertEqual(counts, {"old": 22, "rust": 20})
        self.assertIn(self.counted(case, 2, 0), notes)
        for text in (self.FIRST, self.FIRST + b"\n"):
            self.assertTrue(any(note.endswith(repr(text)) for note in notes))
        # 見分け直して増えた分も、上限に数える。
        counts, failure = self.refused(case, "測り直しの上限 5 回", [self.FIRST] * 6 + [self.TWO] * 14)
        self.assertEqual(counts, {"old": 20})
        self.assertEqual(failure.count(repr(self.FIRST)), 6)

    def test_cut_is_checked_against_the_most_common_normal_text(self):
        base = module().cut_base
        for normals, expected in (([], None), ([self.LOST, self.OLD, self.OLD], self.OLD),
                                  ([self.TWO, self.OLD, self.OLD], self.OLD), ([self.OLD, self.TWO], self.TWO),
                                  ([b"ab", b"cd"], b"ab"), ([b"cd", b"ab"], b"cd")):
            with self.subTest(normals):
                self.assertEqual(base(normals), expected)
        # 1 回目が途中の文字の抜けた回でも、正しい全文の一部分は測り直し、抜けた回の一部分は不合格にする。
        for side, normal, lost in (("old", self.OLD, self.LOST), ("rust", self.RUST, self.RUST_LOST)):
            with self.subTest(side):
                case, good, bad = self.case(), normal[:-5] + b"\n", lost[:-5] + b"\n"
                counts, notes, failure = self.run_plans(case, **{side: [lost, good]})
                self.assertIsNone(failure)
                self.assertEqual(counts, {"old": 20, "rust": 20, side: 21})
                self.assertTrue(any(note.endswith(repr(good)) for note in notes))
                self.refused(case, "測り直してよい形でない", **{side: [lost, bad]})

    def test_only_the_listed_cases_and_sides_are_measured_again(self):
        m = module()
        known = {case.name: case for case in m.all_cases()}
        self.assertEqual({name: (known[name].signal, known[name].repeat, limits) for name, limits in m.RERUN_LIMITS.items()}, {
            "sigint-child-group2": (("group2", "SIGINT"), 20, {"old": 5, "rust": 5}),
            **{f"sigint-{name}-twice": (("pid2", "SIGINT"), 1, {"old": 1, "rust": 0})
               for name in ("git-rev-parse", "git-cat-file", "gh-create", "gh-api")}})
        # 2 回送る件のうち、当てないのは確かめの子だけへ送る 1 件(ほかに 2 回送る件が増えたら、当てるかを決める)。
        self.assertEqual([name for name, case in known.items() if case.signal and case.signal[0].endswith("2")
                          and name not in m.RERUN_LIMITS], ["sigint-child-to-child-twice"])
        for name, signal_to, repeat in (("sigint-git-rev-parse", "pid", 1), ("sigint-child-group", "group", 20),
                                        ("sigint-child-to-child-twice", "child2", 1), ("other", "pid2", 1)):
            for text in (b"\n", self.CUT, self.OLD + self.SHUTDOWN):
                with self.subTest(name, text=text):
                    case = self.case(name, signal=(signal_to, "SIGINT"), repeat=repeat)
                    counts, notes, failure = self.run_plans(case, [text])
                    self.assertIsNotNone(failure)
                    self.assertLessEqual(counts["old"], repeat)
                    self.assertFalse(any("測り直し" in line for line in [failure, *notes]))
        for text in (b"\n", self.RUST_CUT):
            counts, failure = self.refused(self.case(self.ONCE), "測り直しの上限 0 回", rust=[text])
            self.assertEqual(counts, {"old": 1, "rust": 1})
            self.assertIn(f"Rustの標準エラーの全文 {text!r}", failure)

    def test_failures_of_every_kind_show_the_counts_and_the_texts(self):
        m = module()
        case = self.case()
        for label, step, message in (("終了値", self.one(self.OLD, code=1), "SIGINT による終わりでない"),
                                     ("ほかの例外", OSError("わざと"), "わざと"),
                                     ("起動の不合格", m.Failure("待ちに入らない"), "待ちに入らない")):
            with self.subTest(label):
                _, failure = self.refused(case, message, [b"\n", step])
                self.assertIn(self.counted(case, 1, 0), failure)
                self.assertIn("旧版の標準エラーの全文 b'\\n'", failure)
        # 止められた回は、止められたまま伝える(不合格の種類を変えない)。
        with self.assertRaises(m.Stopped) as caught:
            self.run_plans(case, [b"\n", m.Stopped("SIGTERM")])
        self.assertIn(self.counted(case, 1, 0), str(caught.exception))

    def test_failures_caused_by_stderr_show_the_whole_text(self):
        m = module()
        case = self.case("sigint-git-rev-parse", signal=("pid", "SIGINT"))
        for text in (self.OLD + self.SHUTDOWN, self.OLD[:60], b"x\n"):  # normalize_old の 2 つと、check_last
            with self.subTest(text):
                self.assertIn(f"旧版の標準エラーの全文 {text!r}", self.run_plans(case, [text])[2])
        failure = self.run_plans(case, rust=[b"x\n"])[2]
        self.assertIn("Rustの標準エラーの全文 b'x\\n'", failure)
        self.assertIn("旧版の標準エラーの全文 ", failure)
        with self.assertRaises(m.Failure) as caught:
            m.compare(m.Case("t", "args", 1, []), result(stderr=b"a" * 500), result(stderr=b"a" * 499 + b"b"))
        self.assertIn(repr(b"a" * 500), str(caught.exception))

    def test_counts_are_recorded_even_when_nothing_was_measured_again(self):
        for name in (self.GROUP, self.ONCE):
            case = self.case(name)
            _, notes, failure = self.run_plans(case)
            self.assertIsNone(failure)
            self.assertIn(self.counted(case, 0, 0), notes)

    def test_counts_are_shown_when_another_case_fails_without_jobs(self):
        """分けずに流す形(--jobs 1)でも、別のケースが落ちたら、流し終えた件の回数と全文を出す。"""
        m = module()
        line, text = f"{self.ONCE}: 測り直した回数 旧版 1 回", f"{self.ONCE}: 測り直しの候補 1 回目: 全文"

        def run_case(ctx, case):
            if case.name == "bad":
                raise m.Failure("わざと落とした")
            ctx.notes += [line, text, f"{self.ONCE}: ほかの記録"]
            return result()
        shown = io.StringIO()
        with mock.patch.object(m, "run_case", run_case), contextlib.redirect_stdout(shown), \
                self.assertRaisesRegex(m.Failure, "わざと落とした"):
            m.run_here(types.SimpleNamespace(notes=[]), [self.case(self.ONCE), m.Case("bad", "args", 1, [])])
        self.assertEqual(shown.getvalue(), f"記録: {line}\n記録: {text}\n")

    def test_runs_with_one_and_two_tracebacks_are_both_normal(self):
        counts, notes, failure = self.run_plans(self.case(), [self.OLD, self.TWO] * 10)
        self.assertIsNone(failure)
        self.assertEqual(counts, {"old": 20, "rust": 20})
        self.assertIn(self.counted(self.case(), 0, 0), notes)


    def test_a_broken_case_does_not_stop_the_rest(self):
        """落ちたケースを控えて残りを流し、最後に全部の理由で不合格にする。多すぎるときだけ、途中で止める。"""
        m = module()

        def run_case(ctx, case):
            ran.append(case.name)
            if case.name.startswith("bad"):
                raise m.Failure(f"{case.name}: 違う")

        for names, kept in ((["bad1", "a", "bad2", "b"], 4), ([f"bad{number}" for number in range(m.FAILURES_KEPT + 3)], m.FAILURES_KEPT)):
            ran, done = [], []
            with self.subTest(names=len(names)), mock.patch.object(m, "run_case", run_case):
                with self.assertRaises(m.Failure) as caught:
                    m.run_cases(types.SimpleNamespace(notes=[]), [m.Case(name, "args", 1, []) for name in names], done)
                self.assertEqual(ran, names[:kept])
                self.assertEqual([run.name for run in done], [name for name in ran if not name.startswith("bad")])
                for name in ran:
                    self.assertEqual(f"{name}: 違う" in str(caught.exception), name.startswith("bad"))
                self.assertEqual("残りを流さない" in str(caught.exception), kept < len(names))
        # 途中で止められても、先に落ちたケースの理由が呼ぶ側に残る。
        for stop in (m.Stopped("上限"), ValueError("x")):
            reasons = []
            with self.subTest(stop=stop), mock.patch.object(m, "run_case", side_effect=[m.Failure("bad1: 違う"), stop]):
                with self.assertRaises(type(stop)):
                    m.run_cases(types.SimpleNamespace(notes=[]), [m.Case(name, "args", 1, []) for name in ("bad1", "b")], [], reasons)
                self.assertEqual(reasons, ["bad1: 違う"])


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
        trace = (b'Traceback (most recent call last):\n  File "publish-guard.py", line 397, in <module>\n'
                 b'    raise SystemExit(main())\n  File "publish-guard.py", line 166, in local_checked_sha\n'
                 b'    x\n  File "publish-guard.py", line 134, in git\n    y\nValueError: v\n')
        # いちばん内側の、補助(git)でない旧版の行(:166 は local_checked_sha)の単位。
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
            m.verify_unit(None, case, {}, [], result(), {})

    def on(self, mac):
        """この機械に関わらず、Mac か Linux のケースの一覧にする。"""
        m = module()
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(m, "MAC", mac))
        stack.enter_context(mock.patch.object(m, "LINUX", not mac))
        return stack

    def test_only_dev_full_cases_are_unavailable_and_only_on_the_mac(self):
        """未実施の件数を固定する: Linux は 1,405 件のすべてを流し、Mac は 1,383 件を流して 21 件を未実施にする。"""
        m = module()
        with self.on(mac=False), mock.patch.object(os.path, "exists", return_value=True):
            linux = m.all_cases()
            self.assertEqual(m.split_unavailable(linux), (linux, []))
        self.assertEqual(len(linux), 1405)
        with self.on(mac=True):
            mac = m.all_cases()
            cases, skipped = m.split_unavailable(mac)
        # Mac には 1 つの引数の長さの上限が無いので、そのケースは始めから作らない。
        self.assertEqual({case.name for case in linux} ^ {case.name for case in mac}, {"url-int-e2big"})
        self.assertEqual((len(cases), len(skipped)), (1383, 21))
        self.assertTrue(all("devfull" in (case.stdout, case.stderr) for case in skipped))
        self.assertFalse(any("devfull" in (case.stdin, case.stdout, case.stderr) for case in cases))
        self.assertEqual(Counter(case.group for case in skipped), {"help": 2, "output": 6, "pushonly": 10, "pr": 3})
        # 書けない出力の確かめは、読み手を閉じた pipe のケースが、同じ 4 つの群に残る。
        broken = Counter(case.group for case in cases if "broken" in (case.stdout, case.stderr))
        self.assertEqual(sum(broken.values()), 15)
        self.assertEqual(set(broken), {"help", "output", "pushonly", "pr"})
        m.check_groups(Counter(case.group for case in cases), 6)

    def test_linux_without_dev_full_fails(self):
        m = module()
        with self.on(mac=False), mock.patch.object(os.path, "exists", return_value=False):
            with self.assertRaisesRegex(m.Failure, "/dev/full が無い"):
                m.split_unavailable(m.all_cases())
            plain = [m.Case("a", "args", 1, []), m.Case("b", "output", 1, [], stdout="broken")]
            self.assertEqual(m.split_unavailable(plain), (plain, []))

    def test_unavailable_cases_are_shown_and_not_counted(self):
        m = module()
        case = m.Case("x-devfull", "output", 1, [], stderr="devfull")
        out = io.StringIO()
        args = ["--binary", "/bin/sh", "--old-python", "x", "--jobs", "1"]
        with contextlib.redirect_stdout(out), mock.patch.object(m, "run_self_tests"), \
                mock.patch.object(m, "enter_netns", return_value="x"), \
                mock.patch.object(m.git_env_standin, "simulated", return_value=False), \
                mock.patch.object(m, "compare_all", return_value=(5, 1)):
            m.report_unavailable([case])
            self.assertEqual(m.main(args), 0)
        lines = out.getvalue().splitlines()
        self.assertEqual(lines[0], "未実施: x-devfull(群 output): /dev/full が無い")
        self.assertIn("5 件・未実施 1 件(成功に数えない)・", lines[-1])
        # 流せるケースが 1 件も無い回(--only で未実施のケースだけを選んだ回)は不合格。
        with contextlib.redirect_stdout(out), self.assertRaises(m.Failure):
            m.report([], [], [], 1, "x-devfull")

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

    def test_message_list_is_fixed_at_35(self):
        m = module()
        source = (m.SCRIPTS / "publish-guard.py").read_text()
        self.assertEqual(len(m.legacy_messages(source)), 35)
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
                if case.unit in (2, 3, 4, 5):
                    self.assertIsNotNone(case.last)
                if case.path in m.FAKE_GIT_PATHS:
                    self.assertTrue(case.git_calls)
        # 偽の git を使うのに git_calls が無いケースは、ケースの一覧を作る所で止める。
        saved = m.unit2_cases
        try:
            m.unit2_cases = lambda: [m.Case("x", "child", 2, [], path="fake-git", last="x")]
            with self.assertRaises(m.Failure):
                m.all_cases()
            # 単位 4 のケース(と単位 4 の群のケース)は、送ったか(sent)を持つ。
            for group, unit in (("decode", 4), ("push", 5), ("pushonly", 2)):
                m.unit2_cases = lambda: [m.Case("x", group, unit, [], last="x")]
                with self.assertRaises(m.Failure):
                    m.all_cases()
        finally:
            m.unit2_cases = saved

    def test_sent_is_checked_on_each_side(self):
        """送ったかの確かめは、旧版と Rust が同じ形で送らない・ほかの物を送る実行でも、不合格にする。"""
        m = module()
        sha, other = "a" * 40, "b" * 40
        argv = ["--dir", "d", "--sha", sha, "--branch", "task/x", "--config-digest", "c", "--push-only"]
        connect = {"name": "git-remote-https", "act": "command", "line": b"connect git-receive-pack\n".hex()}
        ssh = {"act": "ssh-connect"}
        old = f"refs/heads/main {other}\n"

        def check(sent, refs, calls, start=old):
            case = m.Case("t", "push", 4, [], sent=sent)
            made = result(code=0, calls=calls, state={"refs": refs})
            made.start_refs = start
            m.check_sent(case, argv, made, "old")
        good = old + f"refs/heads/task/x {sha}\n"
        check((True, 2), good, [connect, {"act": "command", "line": b"capabilities\n".hex()}, connect])
        check((True, 2), good, [ssh, ssh])
        check((True, 2), good, [ssh, ssh], start=old + f"refs/heads/task/x {other}\n")
        check((False, 1), old, [ssh])
        # 名前に U+2028 を含む枝の行を分けない。
        check((False, 0), f"refs/heads/a\u2028b {sha}\n", [], start=f"refs/heads/a\u2028b {sha}\n")
        for what, sent, refs, calls in (
                ("送っていない", (True, 2), old, [connect, connect]),
                ("違う SHA", (True, 2), old + f"refs/heads/task/x {other}\n", [connect, connect]),
                ("違う枝", (True, 2), old + f"refs/heads/task/y {sha}\n", [connect, connect]),
                ("タグも送った", (True, 2), good + f"refs/tags/v1 {other}\n", [connect, connect]),
                ("ほかの枝を消した", (True, 2), f"refs/heads/task/x {sha}\n", [connect, connect]),
                ("送った", (False, 1), good, [connect]),
                ("つないだ回数が足りない", (True, 2), good, [connect]),
                ("つないだ回数が多い", (True, 2), good, [connect, connect, connect]),
                ("gh を起動した", (True, 2), good, [connect, connect, {"name": "gh"}]),
                ("PATH の gh を起動した", (True, 2), good, [connect, connect, {"name": "path-gh"}])):
            with self.subTest(what):
                with self.assertRaises(m.Failure):
                    check(sent, refs, calls)
        with self.assertRaises(m.Failure):
            check(None, good, [connect, connect])
        m.check_sent(m.Case("t", "child", 2, []), argv, result(), "old")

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
            m.verify_unit(None, case, {}, [], result(code=1, stderr="Git の公開前後の照合または送信が失敗した\n".encode()), {})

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
            data = (f'Traceback (most recent call last):\n  File "{tree}/publish-guard.py", line 397, in <module>\n'
                    '    raise SystemExit(main())\n  File "/stdlib/argparse.py", line 2573, in _print_message\n'
                    '    file.write(message)\nOSError: x\n').encode()
            self.assertEqual(m.normalize_old(ctx, case, data),
                             b'Traceback (most recent call last):\n  File "publish-guard.py", line 397, in <module>\n'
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
        cls.addClassCleanup(shutil.rmtree, cls.temp, ignore_errors=True)  # 準備が途中で落ちても残さない
        cls.ctx = module().build_world(cls.temp, "/nonexistent-r4n-binary")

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

    def test_marks_do_not_depend_on_what_the_previous_case_left(self):
        m = module()
        case = m.Case("t", "pr", 5, ["@DIGEST@"])
        first = m.case_marks(self.ctx, case)
        m.git(self.ctx, "-C", str(self.ctx.work), "config", f"branch.{m.BRANCH}.remote", "left")
        self.assertEqual(m.case_marks(self.ctx, case), first)

    def test_e2big_searches_start_nothing_before_the_safety_check(self):
        """大きさを探す実行も、安全の確かめの後。断る入力では、旧版も何もしないスクリプトも 1 回も起動しない。"""
        m = module()
        saved = m.run_command
        started = []

        def recorded(argv, **options):
            if any("publish-guard" in os.fsdecode(item) for item in argv):
                started.append(argv)
            return saved(argv, **options)
        try:
            m.run_command = recorded
            for kind in ("e2big", "e2big-gh"):
                for name, argv, env, reason in (
                        ("本物の gh", ["--gh", sys.executable], {}, "偽の gh でない"),
                        ("許可一覧に無い origin", ["--repo", "github.com/o/r"],
                         {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "url.https://example.invalid/.pushInsteadOf",
                          "GIT_CONFIG_VALUE_0": "https://github.com/"}, "許可一覧に無い")):
                    with self.subTest(kind=kind, name=name):
                        case = m.Case("big", "pr", 5, self.argv(*argv), env, kind=kind, sent=(True, 2), last="")
                        self.assertIn(reason, self.refused(case))
                        self.assertEqual(started, [])
        finally:
            m.run_command = saved

    def test_nothing_starts_without_the_result_of_the_safety_check(self):
        m = module()
        case = m.Case("unchecked", "args", 2, self.argv())
        for start in (self.saved, m.execute_signal):
            with self.assertRaisesRegex(m.Failure, "安全の確かめ"):
                start(self.ctx, m.replace(case, signal=("pid", "SIGINT")), "old", {}, case.argv, None)

    def test_the_e2big_search_does_not_try_the_edge_twice(self):
        """境目の大きさは 2 回目に別の結果になるとして、選ぶ大きさが git だけの落ちる範囲の真ん中のあたりになること。"""
        m = module()
        edge = 2_000_000
        case = next(case for case in m.all_cases() if case.name == "child-e2big")

        def search(width):
            tried = []

            def execute(_ctx, _case, _side, env, _argv, _checked):
                total = sum(len(value) for name, value in env.items() if name.startswith("BIG_ENV_"))
                tried.append(total)
                if total >= edge + width:
                    raise OSError(7, "E2BIG")
                child = total > edge or (total == edge and tried.count(edge) == 1)
                return mock.Mock(stderr=((case.last if child else "別の行") + "\n").encode())

            with mock.patch.object(m, "execute", execute):
                env = m.e2big_padding(None, case, {}, [], None)
            return sum(len(value) for value in env.values())

        chosen = search(1000)
        self.assertTrue(edge + 400 < chosen < edge + 600, chosen)
        for width in (0, m.E2BIG_EDGE, m.E2BIG_WIDTH):      # 範囲が無いときと狭いときは、今までどおり不合格
            with self.subTest(width=width), self.assertRaises(m.Failure):
                search(width)

    def test_e2big_runs_use_the_checked_state_and_check_the_final_environment(self):
        """探す実行へ確かめた状態を渡し、探した後に、足した環境でもう一度確かめる。"""
        m = module()
        steps = []
        saved = m.safety, m.e2big_padding, m.e2big_gh_padding, m.execute
        try:
            m.safety = lambda ctx, case, env, argv: steps.append(("safety", "BIG_ENV_0" in env)) or {"d": len(steps)}

            def search(ctx, case, env, argv, checked):
                steps.append(("search", checked))
                m.git(ctx, "-C", str(ctx.work), "config", "r4n.left", "x")
                return {"BIG_ENV_0": "x"}
            m.e2big_padding = m.e2big_gh_padding = search

            def execute(ctx, case, side, env, argv, checked, fault=...):
                steps.append(("execute", checked, "BIG_ENV_0" in env, m.world_state(ctx) == m.initial_state(ctx)))
                raise m.Failure("ここまで")
            m.execute = execute
            for kind in ("e2big", "e2big-gh"):
                steps.clear()
                with self.assertRaisesRegex(m.Failure, "ここまで"):
                    m.run_case(self.ctx, m.Case("big", "pr", 5, self.argv(), kind=kind, sent=(True, 2), last=""))
                self.assertEqual(steps, [("safety", False), ("search", {"d": 1}), ("safety", True),
                                         ("execute", {"d": 3}, True, True)])
        finally:
            m.safety, m.e2big_padding, m.e2big_gh_padding, m.execute = saved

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
        for gh in (["--g", EXECUTABLE], ["--gh=" + EXECUTABLE], ["--gh", "x", "--g", EXECUTABLE]):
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
        for argv in (["--gh", EXECUTABLE, *self.argv()[:-2], "--zzz"], ["--g=" + EXECUTABLE, "--zzz"],
                     ["--gh", EXECUTABLE]):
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
        self.refused(m.Case("no-path-gh", "child", 2, local + ["--gh", EXECUTABLE], path="none",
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

    def run_fake(self, path, args, state=None, ssh_state=None):
        m = module()
        self.ctx.fakes.clear()
        if state is not None:
            self.ctx.fakes.git_state.write_text(json.dumps(state))
        if ssh_state is not None:
            self.ctx.fakes.ssh_state.write_text(json.dumps(ssh_state))
        try:
            # sh の子として起動する(偽の道具は、起動したものを片付けの記録に残すことがある。比較器自身を残さない)。
            # 後ろに exit を置く。Mac の /bin/sh(bash)は、最後の命令を子にせず自分が替わり、偽の道具の親が比較器になる。
            return m.run_command(["/bin/sh", "-c", '"$0" "$@"; exit $?', str(path), *args], cwd=str(self.temp),
                                 env=dict(self.ctx.base_env), timeout=60)
        finally:
            self.ctx.fakes.clear()
            m.residue(self.ctx)

    def test_fake_git_replies_by_the_longest_prefix_and_the_caller(self):
        """偽の git の応答の選び方: 長い前方一致・呼んだ側の印(parent: か child:)・末尾の $ は全体の一致だけ。"""
        fake = Path(self.ctx.fakes.paths["fake-git"]) / "git"
        state = {"child:remote$": {"stdout": b"A\n".hex()}, "child:remote": {"stdout": b"B\n".hex()},
                 "parent:remote get-url": {"stdout": b"C\n".hex()}, "remote get-url": {"stdout": b"D\n".hex()}}
        child = ["-C", str(self.temp), "-c", "core.fsmonitor="]
        parent = ["-C", str(self.temp), "-c", "core.quotePath=false", "-c", "commit.gpgSign=false"]
        for args, expected in ((child + ["remote"], b"A\n"), (child + ["remote", "show"], b"B\n"),
                               (child + ["remote", "get-url", "--all", "origin"], b"D\n"),
                               (parent + ["remote", "get-url", "--push"], b"C\n"), (parent + ["remote"], None)):
            with self.subTest(args=args[4:], parent="core.quotePath=false" in args):
                done = self.run_fake(fake, args, state)
                if expected is None:
                    # 応答が無ければ本物の git へ替わる(作業ツリーでないので失敗する)。
                    self.assertNotEqual(done.returncode, 0)
                else:
                    self.assertEqual((done.returncode, done.stdout), (0, expected))

    def test_fake_ssh_answers_g_from_its_state(self):
        m = module()
        args = ["-G", "--", "git@github.com"]
        done = self.run_fake(self.ctx.fakes.ssh, args)
        self.assertEqual((done.returncode, done.stdout), (0, m.SSH_G_TEXT.encode()))
        done = self.run_fake(self.ctx.fakes.ssh, args, ssh_state={"G": {"stdout": b"x\n".hex(), "code": 3}})
        self.assertEqual((done.returncode, done.stdout), (3, b"x\n"))
        done = self.run_fake(self.ctx.fakes.ssh, args, ssh_state={"G": {"code": 0}})
        self.assertEqual(done.stdout, m.SSH_G_TEXT.encode())

    def test_fake_remote_answers_the_first_and_second_connection_from_its_state(self):
        """偽の git-remote-https の応答の選び方: つないだ回数(自分の記録で数える)で選び、code があればつながない。"""
        m = module()
        state = {"1": {"stderr": b"\xff".hex(), "code": 7}, "2": {"code": 9}}
        self.ctx.fakes.clear()
        self.ctx.fakes.remote_state.write_text(json.dumps(state))
        try:
            for code, stderr in ((7, b"\xff"), (9, b"")):
                done = m.run_command([str(self.ctx.fakes.remote), "origin", m.HTTPS_URL], cwd=str(self.temp),
                                     env=dict(self.ctx.base_env), input=b"capabilities\nconnect git-receive-pack\n",
                                     timeout=60)
                self.assertEqual((done.returncode, done.stdout, done.stderr), (code, b"connect\n\n", stderr))
        finally:
            self.ctx.fakes.clear()
        self.assertFalse(self.ctx.fakes.remote_state.exists())
        self.assertEqual(m.world_state(self.ctx), self.ctx.initial)

    def test_repeated_names_reach_the_child_in_order_and_only_for_one_name(self):
        m = module()
        name = "DEV_WORKFLOW_LOOP_ITER"
        saved = self.ctx.binary
        self.ctx.binary = shutil.which("env")
        try:
            case = m.Case("repeat", "tracking", 4, [], repeat_env=((name, ""), (name, "3")))
            env = m.case_env(self.ctx, case)
            done = self.saved(self.ctx, case, "rust", env, [], {})
            lines = [line for line in done.stdout.decode().splitlines() if line.startswith(name)]
            self.assertEqual(lines, [name + "=", name + "=3"])
            for bad, extra in (((("PATH", "/bin"),), {}), (((name, "1"), ("GIT_SSH", "x")), {}),
                               (((name, "1"),), {name: "2"})):
                with self.subTest(bad):
                    refused = m.Case("repeat-bad", "tracking", 4, [], repeat_env=bad, env=extra)
                    with self.assertRaises(m.Failure):
                        self.saved(self.ctx, refused, "rust", m.case_env(self.ctx, refused), [], {})
        finally:
            self.ctx.binary = saved

    def test_worlds_start_from_the_same_state_every_time(self):
        """送り先・設定・ref は、ケースと側ごとに同じ状態から始まる(準備が置く枝の object ID も同じ)。"""
        m = module()
        case = m.Case("restore", "push", 4, ["--dir=@CASE@", "--sha=@HEAD@"], world=m.add_commit,
                      prepare=m.seed_bare(ahead=True))
        try:
            marks = m.case_marks(self.ctx, case)
            path = Path(marks["@CASE@"])
            self.assertNotEqual(marks["@HEAD@"], self.ctx.sha)
            m.prepare_world(self.ctx, case)
            first = m.world_state(self.ctx)
            self.assertIn("refs/heads/task/x ", first["refs"])
            self.assertEqual(first["case"], self.ctx.case_initial["case"])
            for tree in (path, self.ctx.work):
                m.git(self.ctx, "-C", str(tree), "config", "branch.task/x.remote", "origin")
                m.git(self.ctx, "-C", str(tree), "update-ref", "refs/remotes/origin/new", "HEAD")
            m.git(self.ctx, "-C", str(path), "update-ref", "refs/heads/task/x", self.ctx.sha)
            m.git(self.ctx, "-C", str(self.ctx.bare), "update-ref", "-d", "refs/heads/task/x")
            self.assertNotEqual(m.world_state(self.ctx), first)
            m.prepare_world(self.ctx, case)
            self.assertEqual(m.world_state(self.ctx), first)
        finally:
            self.ctx.case_dir, self.ctx.case_initial = None, {}
            m.restore_world(self.ctx)

    def test_config_lock_must_make_git_config_fail(self):
        m = module()
        path = m.case_world(self.ctx, m.Case("lock", "tracking", 4, [], world=m.config_lock))
        self.assertTrue((path / ".git" / "config.lock").exists())
        saved = m.run_command
        try:
            m.run_command = lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, b"", b"")
            with self.assertRaises(m.Failure):
                m.config_lock(self.ctx, path)
        finally:
            m.run_command = saved

    def test_residue_is_counted_now_and_later(self):
        """残る物は、直後と後の 2 回数える(後の回までに終わった物は、後の回に数えない)。数えた後に片付ける。"""
        m = module()
        # 記録は別の名前に書いてから置く(途中まで書いた記録を読まない)。残り時間は、2 つの記録がそろってから数える。
        # 直後の回は 1 件に 1 秒ずつ見るので最長 2 秒かかる。短い子は 4 秒で終わり、後の回は 5 秒より後に見る。
        script = ("import json, os, sys, time; path = os.path.join(sys.argv[2], '%d.json' % os.getpid())\n"
                  "with open(path + '.new', 'w') as out:\n"
                  "    out.write(json.dumps({'pid': os.getpid(), 'pgid': os.getpgid(0), 'role': 'tool'}))\n"
                  "os.replace(path + '.new', path)\n"
                  "deadline = time.monotonic() + 60\n"
                  "while sum(name.endswith('.json') for name in os.listdir(sys.argv[2])) < 2 and "
                  "time.monotonic() < deadline:\n    time.sleep(0.02)\n"
                  "time.sleep(float(sys.argv[1]))\n")
        for item in self.ctx.fakes.procs.iterdir():
            item.unlink()
        # sh の背景の子にして、親(sh)が先に終わる(終わった物は init が回収する。ゾンビを数えない)。
        command = f'"{sys.executable}" -I -c "{script}" 4 "{self.ctx.fakes.procs}" & ' \
                  f'"{sys.executable}" -I -c "{script}" 30 "{self.ctx.fakes.procs}" &'
        subprocess.run(["sh", "-c", command], check=True)
        deadline = time.monotonic() + 60
        while len(list(self.ctx.fakes.procs.glob("*.json"))) < 2 and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(m.residue_counts(self.ctx, later=5), (("tool", "tool"), ("tool",)))
        self.assertEqual(list(self.ctx.fakes.procs.iterdir()), [])
        self.assertTrue(m.has_residue(((), ("tool",))))
        self.assertFalse(m.has_residue(((), ())))
        self.assertTrue(m.has_residue(["tool"]))
        self.assertFalse(m.has_residue([]))

    def test_helper_outputs_must_match_the_legacy_scripts(self):
        """確かめの子の出力そのものの比べ方: 同じなら通り、標準出力の 1 バイト・成否・Rust の標準エラーで落ちる。"""
        m = module()
        saved = m.helper_outputs
        try:
            for change in (None, "stdout", "code", "stderr"):
                def fake(ctx, script, args, env, change=change):
                    old = (0, b'{"origin": true}\n', b"")
                    rust = {"stdout": (0, b'{"origin": false}\n', b""), "code": (2, old[1], b""),
                            "stderr": (0, old[1], b"x")}.get(change, old)
                    return old, rust
                m.helper_outputs = fake
                with self.subTest(change):
                    if change is None:
                        m.check_helpers(self.ctx)
                    else:
                        with self.assertRaises(m.Failure):
                            m.check_helpers(self.ctx)
        finally:
            m.helper_outputs = saved

    def test_layout_trees_break_only_the_named_part(self):
        m = module()
        base = m.legacy_tree(self.temp)
        names = {variant: sorted(path.name for path in m.layout_tree(self.temp, variant, base).iterdir())
                 for variant in m.LAYOUTS}
        self.assertEqual(names["missing-origin"], ["git-config-digest.py", "publish-guard.py"])
        self.assertEqual(names["missing-digest"], ["origin-repo.py", "publish-guard.py"])
        self.assertEqual(names["symlink"], ["publish-guard.py"])
        symlink = m.layout_tree(self.temp, "symlink", base) / "publish-guard.py"
        self.assertTrue(symlink.is_symlink())
        for variant, expected in (("origin-list", b"[]\n"), ("origin-text", b"not json\n")):
            tree = m.layout_tree(self.temp, variant, base)
            done = m.run_command([sys.executable, "-I", str(tree / "origin-repo.py")], cwd=str(self.temp),
                                 env=dict(self.ctx.base_env), timeout=60)
            self.assertEqual(done.stdout, expected)
            self.assertEqual((tree / "git-config-digest.py").read_bytes(), (base / "git-config-digest.py").read_bytes())
        with self.assertRaises(m.Failure):
            m.layout_tree(self.temp, "unknown", base)

    def test_fakes_check_fails_when_the_recorder_does_not_run(self):
        """記録係を、何も記録せずに終了 1 する実行ファイルへ替えると、起動の前の自己検査が止める。"""
        m = module()
        recorder = self.ctx.fakes.bin.parent / "fakes" / "r4n_state_probe"
        backup = recorder.with_name("r4n_state_probe.saved")
        shutil.copy2(recorder, backup)
        try:
            build_silent_recorder(recorder)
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
elif mode == "unsent":
    subprocess.run([{git!r}, "-C", {bare!r}, "update-ref", "-d", "refs/heads/task/x"], check=True)
elif mode == "extra-ref":
    subprocess.run([{git!r}, "-C", {bare!r}, "update-ref", "refs/heads/extra", "refs/heads/task/x"], check=True)
elif mode == "config":
    directory = [arg for arg in sys.argv[1:] if arg.startswith("--dir=")][0][6:]
    subprocess.run([{git!r}, "-C", directory, "config", "branch.task/x.merge", "x"], check=True)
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
        cls.addClassCleanup(shutil.rmtree, cls.temp, ignore_errors=True)  # 準備が途中で落ちても残さない
        cls.ctx = m.build_world(cls.temp, None)
        base = os.path.dirname(os.__file__)
        cls.ctx.python = m.OldPython(PYTHON, os.path.realpath(PYTHON), base,
                                     tuple(dict.fromkeys((base, os.path.realpath(base)))))
        old = m.legacy_tree(cls.temp) / "publish-guard.py"
        cls.wrappers = {}
        for mode in ("same", "text", "exit", "stdout", "stderr", "order", "unsent", "extra-ref", "config"):
            path = cls.temp / f"wrapper-{mode}"
            path.write_text(WRAPPER.format(python=PYTHON, mode=mode, old=str(old), git=cls.ctx.real_git,
                                           bare=str(cls.ctx.bare)))
            path.chmod(0o755)
            cls.wrappers[mode] = str(path)
        cls.cases = {case.name: case for case in m.all_cases()}

    def run_with(self, mode, name):
        self.ctx.binary = self.wrappers[mode]
        module().run_case(self.ctx, self.cases[name])

    def test_unchanged_wrapper_passes(self):
        for name in ("help-plain", "args-error-none", "args-accepted-prefix", "origin-https-other-repo",
                     "digest-mismatch", "pushonly-basic", "tracking-merge-failed", "push-rejected-diverged-scp"):
            with self.subTest(name):
                self.run_with("same", name)

    def test_existing_tests_pass_with_the_same_output_and_fail_with_a_broken_entry(self):
        """群 existing: 旧版のままの包みは通り、標準出力か終了値を変えた包みと、何もせず終わる入口は不合格になる。"""
        m = module()
        case = self.cases["existing-test-publish-guard"]
        self.ctx.binary = self.wrappers["same"]
        self.assertIsNone(m.run_case(self.ctx, case))
        silent = self.temp / "wrapper-silent"
        silent.write_text("#!/bin/sh\nexit 0\n")
        silent.chmod(0o755)
        for binary in (self.wrappers["stdout"], self.wrappers["exit"], str(silent)):
            with self.subTest(binary):
                self.ctx.binary = binary
                with self.assertRaises(m.Failure) as caught:
                    m.run_case(self.ctx, case)
                self.assertIn("落ちたテスト", str(caught.exception))

    def existing_module(self, count, extra="", body="        subprocess.run(['python3', str(GUARD)], check=True)\n"):
        """GUARD を起動するだけの、小さなテストのモジュールを作る。"""
        path = self.temp / "test_small_existing.py"
        path.write_text("import os, subprocess, unittest\nGUARD = '/missing'\nclass Small(unittest.TestCase):\n    pass\n"
                        + "".join(f"    def test_{index}(self):\n{body}" for index in range(count)) + extra)
        return path

    def test_existing_needs_exactly_21_tests_that_launch_the_entry(self):
        m = module()
        entry = self.temp / "wrapper-true"
        entry.write_text("#!/bin/sh\nexit 0\n")
        entry.chmod(0o755)
        self.ctx.binary = str(entry)
        m.run_existing(self.ctx, self.existing_module(22))
        launch = "        subprocess.run(['python3', str(GUARD)], check=True)\n"
        outside = "    @classmethod\n    def setUpClass(cls):\n" + launch
        broken = {
            "1 件少ない": ((21,), "流したテストが 21 件"),
            "1 件多い": ((23,), "流したテストが 23 件"),
            "0 件": ((0,), "流したテストが 0 件"),
            "起動しないテスト": ((21, "    def test_idle(self):\n        pass\n"), "起動したテストが 21 件"),
            "起動しないテストの余り": ((22, "    def test_idle(self):\n        pass\n"), "流したテストが 23 件"),
            "skip": ((21, "    def test_skip(self):\n" + launch + "        self.skipTest('x')\n"), "飛ばしたテスト 1 件"),
            "失敗の予期": ((21, "    @unittest.expectedFailure\n    def test_bad(self):\n" + launch
                       + "        self.fail()\n"), "失敗を予期したテスト 1 件"),
            "予期しない成功": ((21, "    @unittest.expectedFailure\n    def test_good(self):\n" + launch), "予期しない成功 1 件"),
            "テストの外の起動": ((22, outside), "テストの外での GUARD の起動 1 件"),
            "落ちるテスト": ((21, "    def test_bad(self):\n" + launch + "        self.fail()\n"), "落ちたテスト"),
            "読み込めないモジュール": ((22, "raise RuntimeError\n"), "流し終えられない"),
            "途中で終わる": ((22, "    def test_z(self):\n        os._exit(0)\n"), "流し終えられない"),
            "本物の外への道具": ((22, "", launch + "        subprocess.run(['ssh', '-G', 'x'], check=False)\n"), "偽の ssh"),
        }
        for what, (given, message) in broken.items():
            with self.subTest(what):
                with self.assertRaises(m.Failure) as caught:
                    m.run_existing(self.ctx, self.existing_module(*given))
                self.assertIn(message, str(caught.exception))

    def test_each_single_change_fails(self):
        m = module()
        for mode, name in (("text", "args-error-none"), ("exit", "args-accepted-prefix"), ("stdout", "help-plain"),
                           ("stderr", "help-plain"), ("order", "args-error-none"), ("stderr", "origin-https-other-repo"),
                           ("exit", "digest-mismatch"), ("unsent", "pushonly-basic"), ("extra-ref", "pushonly-basic"),
                           ("stdout", "pushonly-basic"), ("config", "tracking-merge-failed")):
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
            build_silent_recorder(recorder)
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


# 並べて流す形の試験の台本。`run_jobs`(親)か `--worker`(子)を、本物の check_r4n.py の関数で流す。子の比較の場は、
# PipelineTests と同じく比較器を動かす Python を旧版の側に使う(本家 3.10.11 が無い単独の実行でも流せるように)。
JOBS_SCRIPT = """
import importlib.util, json, os, signal, sys, time
from pathlib import Path
spec = importlib.util.spec_from_file_location("check_r4n_jobs", {checker!r})
m = importlib.util.module_from_spec(spec)
sys.modules["check_r4n_jobs"] = m
spec.loader.exec_module(m)
mode, root, names = sys.argv[1], Path(sys.argv[2]), sys.argv[3].split(",")

def build(temp, binary, old_python):
    ctx = m.build_world(temp, binary)
    base = os.path.dirname(os.__file__)
    ctx.python = m.OldPython({python!r}, os.path.realpath({python!r}), base,
                             tuple(dict.fromkeys((base, os.path.realpath(base)))))
    old = m.legacy_tree(temp) / "publish-guard.py"
    wrapper = temp / "wrapper"
    wrapper.write_text("#!" + {python!r} + " -I\\nimport os, sys\\nos.execv(" + repr({python!r}) + ", ["
                       + repr({python!r}) + ", " + repr(str(old)) + ", *sys.argv[1:]])\\n")
    wrapper.chmod(0o755)
    ctx.binary = str(wrapper)
    return ctx

m.build_context = build
if "--worker" in sys.argv:
    path = sys.argv[sys.argv.index("--worker") + 1]
    job = json.loads(Path(path).read_text())
    if mode == "crash" and path.endswith("job-1.json"):
        os._exit(7)
    if mode == "killed" and path.endswith("job-1.json"):
        os.kill(os.getpid(), signal.SIGKILL)
    if mode == "raise" and path.endswith("job-1.json"):
        m.run_case = lambda ctx, case: 1 // 0
    if mode == "failure" and path.endswith("job-1.json"):
        def refuse(ctx, case):
            raise m.Failure("わざと落とした")
        m.run_case = refuse
    code = m.run_worker(path, None, None)
    if mode in ("missing", "duplicate", "unreadable", "exit") and path.endswith("job-1.json"):
        result = Path(job["result"])
        data = json.loads(result.read_text())
        if mode == "missing":
            data["runs"].pop()
        elif mode == "duplicate":
            data["runs"].append(data["runs"][0])
        result.write_text("{{" if mode == "unreadable" else json.dumps(data))
        code = 3 if mode == "exit" else code
    sys.exit(code)
known = {{case.name: case for case in m.all_cases()}}
cases = [known[name] for name in names]
command = [sys.executable, "-B", os.path.abspath(sys.argv[0]), mode, str(root), sys.argv[3]]
try:
    with m.StopGuard() as guard:
        try:
            runs = m.run_jobs(root, cases, 2, command)
            print(json.dumps([run.name for run in runs]))
        finally:
            guard.close()
            m.shutil.rmtree(root, ignore_errors=True)
except m.Failure as error:
    sys.exit(f"不合格: {{error}}")
except m.Stopped as error:
    sys.exit(f"止められた: {{error}}")
"""


class JobsTests(unittest.TestCase):
    """並べて流す形(--jobs): 配り方・まとめ方と、途中で止まったときの片付け。"""

    NAMES = ("args-error-none", "help-plain", "args-accepted-prefix")

    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="r4n-jobs-"))
        self.addCleanup(shutil.rmtree, self.temp, ignore_errors=True)  # 準備が途中で落ちても残さない
        self.script = self.temp / "jobs.py"
        self.script.write_text(JOBS_SCRIPT.format(checker=str(HERE / "check_r4n.py"), python=PYTHON))
        self.root = self.temp / "root"
        self.root.mkdir()

    def tearDown(self):
        m = module()
        for procs in self.temp.glob("root/w*/procs"):
            m.support_proc.cleanup(procs.parent, records=sorted(procs.glob("*.json")))

    def argv(self, mode, names=NAMES):
        return [sys.executable, "-B", str(self.script), mode, str(self.root), ",".join(names)]

    def run_mode(self, mode):
        return module().run_command(self.argv(mode), cwd=str(self.temp), timeout=120)

    def test_assign_gives_every_case_once_and_heavy_cases_first(self):
        m = module()
        cases = m.all_cases()
        for jobs in (1, 2, 6, 7):
            with self.subTest(jobs):
                parts = m.assign(cases, jobs)
                self.assertEqual(len(parts), jobs)
                self.assertEqual(sorted(case.name for part in parts for case in part),
                                 sorted(case.name for case in cases))
                loads = [sum(map(m.case_weight, part)) for part in parts]
                heaviest = max(map(m.case_weight, cases))
                self.assertLessEqual(max(loads), max(heaviest, sum(loads) / jobs) + heaviest / 10)
                self.assertTrue(all(part == sorted(part, key=m.case_weight, reverse=True) for part in parts))
        self.assertEqual(len(m.assign(cases[:2], 6)), 2)

    def test_worker_limits_are_reached_before_the_limit_of_the_comparison(self):
        """子の比較器は、比較の上限(build.py の R4N_TIMEOUT)より先に自分の上限で止まり、片付ける。自己検査と準備の見込みは 10 分。"""
        m = module()
        cases = m.all_cases()
        self.assertEqual(build.R4N_MAX_JOBS, 4)
        for jobs in (3, 4):  # CI の機械の CPU の数(Mac arm64 は 3、ほかは 4)
            with self.subTest(jobs):
                limit = max(map(m.worker_limit, m.assign(cases, jobs)))
                self.assertLessEqual(10 * 60 + limit + m.WORKER_GRACE, build.R4N_TIMEOUT)

    def test_existing_is_one_case_that_only_one_worker_runs(self):
        """群 existing は 1 件で、分けて流しても 1 つの子だけが流す。流れなければ、まとめた後に 0 件の群で落ちる。"""
        m = module()
        cases = m.all_cases()
        found = [case.name for case in cases if case.group == "existing"]
        self.assertEqual(found, ["existing-test-publish-guard"])
        self.assertEqual((m.EXISTING_COUNT, m.EXISTING_TESTS), (22, m.ROOT / "scripts" / "test_publish_guard.py"))
        for jobs in (1, 2, 3, 4, 6):
            self.assertEqual([case.name for part in m.assign(cases, jobs) for case in part if case.group == "existing"],
                             found)
        counts = {group: 1 for groups in m.UNIT_GROUPS.values() for group in groups}
        m.check_groups(counts, 6)
        with self.assertRaises(m.Failure):
            m.check_groups(dict(counts, existing=0), 6)
        self.assertNotIn("existing", [case.group for case in m.select(cases, 5, None)])

    def merged(self, change=None, *, part=("b",), returncode=0, timed_out=False, text=None):
        """2 つの子(a・c と b)の結果を作り、2 つ目の子だけを変えてまとめる。"""
        m = module()
        cases = [m.Case(name, "args", 1, []) for name in ("a", "b", "c")]
        rows = [[self.row("a"), self.row("c")], [self.row(name) for name in part]]
        outcomes = []
        for index, row in enumerate(rows):
            path = self.temp / f"result-{index}.json"
            data = {"failure": None, "runs": row}
            if index and change:
                change(data)
            done = types.SimpleNamespace(returncode=returncode if index else 0, stdout=b"", stderr=b"x",
                                         timed_out=bool(index) and timed_out)
            path.write_text(text if index and text is not None else json.dumps(data))
            outcomes.append((done, path))
        return [run.name for run in m.merge_jobs(cases, [[cases[0], cases[2]], [cases[1]]], outcomes)]

    @staticmethod
    def row(name):
        return {"name": name, "seconds": 0.5, "stderr": None, "notes": []}

    def test_merge_keeps_the_order_and_refuses_missing_duplicate_and_broken_results(self):
        m = module()
        self.assertEqual(self.merged(), ["a", "b", "c"])
        broken = {
            "欠け": (dict(part=()), "流れていないケースが 1 件"),
            "同じ子の中の重なり": (dict(part=("b", "b")), "余分に流れたケースが 1 件"),
            "ほかの子との重なり": (dict(part=("b", "a")), "余分に流れたケースが 1 件"),
            "入れ替わり": (dict(part=("a",)), "流れていないケースが 1 件"),
            "選んでいないケース": (dict(part=("b", "z")), "余分に流れたケースが 1 件"),
            "子の失敗": (dict(change=lambda data: data.update(failure="わざと")), "わざと"),
            "失敗の形の違い": (dict(change=lambda data: data.update(failure=1)), "結果を読めない"),
            "失敗の欄が無い": (dict(change=lambda data: data.pop("failure")), "結果を読めない"),
            "異常終了": (dict(returncode=3), "異常終了"),
            "信号で終了": (dict(returncode=-9), "異常終了"),
            "時間切れ": (dict(timed_out=True), "時間切れ"),
            "読めない結果": (dict(text="{"), "結果を読めない"),
            "形の違う結果": (dict(text='{"failure": null, "runs": [1]}'), "結果を読めない"),
        }
        for what, (options, message) in broken.items():
            with self.subTest(what):
                with self.assertRaises(m.Failure) as caught:
                    self.merged(options.pop("change", None), **options)
                self.assertIn(message, str(caught.exception))

    def test_merge_shows_the_reruns_of_finished_cases_when_another_case_fails(self):
        """別のケースが落ちた子でも、ほかの子でも、流し終えた 2 回送る件の測り直しの回数と全文を、不合格の文に出す。"""
        m = module()
        name = "sigint-gh-api-twice"
        notes = [f"{name}: 測り直した回数 旧版 1 回", f"{name}: 測り直しの候補 1 回目: 全文", f"{name}: ほかの記録"]

        def change(data):
            data.update(failure="わざと", runs=[dict(self.row(name), notes=notes)])
        with self.assertRaises(m.Failure) as caught:
            self.merged(change)
        for line in ("わざと", *(f"記録: {note}" for note in notes[:2])):
            self.assertIn(line, str(caught.exception))
        self.assertNotIn("ほかの記録", str(caught.exception))

    def test_worker_passes_the_finished_reruns_even_after_an_unexpected_exception(self):
        """子の中で、決めた形でない例外が起きても、流し終えた件の回数と全文が親の不合格の文に出る。"""
        heavy, name = "timeout-real-git", "sigint-gh-api-twice"
        self.script.write_text(self.script.read_text().replace(
            "m.build_context = build\n", "m.build_context = build\ndef run_case(ctx, case):\n"
            f"    if case.name not in {(heavy, name)!r}:\n        return 1 // 0\n"
            "    ctx.notes.append(case.name + ': 測り直した回数 わざと')\nm.run_case = run_case\n"))
        # 重い件から順に配るので、2 つ目の子が name を流し終えた後に、同じ子の help-plain で例外が起きる。
        done = module().run_command(self.argv("same", (heavy, name, "help-plain")), cwd=str(self.temp), timeout=120)
        self.assertEqual(done.returncode, 1, done.stderr)
        for word in ("ZeroDivisionError", f"記録: {name}: 測り直した回数 わざと"):
            self.assertIn(word, done.stderr.decode())

    def test_report_checks_groups_and_messages_after_merging(self):
        """0 件の群と、文の網羅の欠けは、まとめた後の全体で不合格にする。"""
        m = module()
        cases = [m.Case(group, group, 1, []) for group in m.UNIT_GROUPS[1]]
        runs = [m.CaseRun(case.name, 0.1, "--dir がディレクトリでない\n".encode(), []) for case in cases]
        with open(os.devnull, "w") as null, contextlib.redirect_stdout(null):
            self.assertEqual(m.report(cases, runs, [], 1, None), len(cases))
            with self.assertRaises(m.Failure):
                m.report(cases, runs[1:], [], 1, None)
            with self.assertRaises(m.Failure):
                m.report(cases, [m.replace(run, stderr=b"") for run in runs], [], 1, None)
            with self.assertRaises(m.Failure):
                m.report(cases, [], [], 1, "args")

    def test_workers_run_every_case_and_leave_nothing(self):
        done = self.run_mode("same")
        self.assertEqual((done.returncode, done.stderr), (0, b""))
        self.assertEqual(json.loads(done.stdout), list(self.NAMES))
        self.assertFalse(self.root.exists())

    def test_worker_failures_fail_the_run(self):
        for mode, message in (("missing", "流れていないケースが 1 件"), ("duplicate", "余分に流れたケースが 1 件"),
                              ("failure", "わざと落とした"), ("exit", "異常終了"), ("unreadable", "結果を読めない"),
                              ("crash", "終了 7"), ("killed", "終了 -9"), ("raise", "ZeroDivisionError")):
            with self.subTest(mode):
                self.root.mkdir(exist_ok=True)
                done = self.run_mode(mode)
                self.assertEqual(done.returncode, 1, done.stderr)
                self.assertIn(message, done.stderr.decode())
                self.assertFalse(self.root.exists())

    def stopped_midway(self, number):
        """偽の git が 31.5 秒眠るケースを 2 つの子で流し、両方が待ちに入った後に、親へ信号を送る。
        記録は、偽の git 2 つと、その 1 つを起動した確かめの子(ここでは旧版の子の Python)の 3 つ。"""
        m = module()
        process = subprocess.Popen(self.argv("same", ("timeout-real-git", "timeout-real-child-whole")), cwd=str(self.temp),
                                   start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE)
        try:
            deadline = time.monotonic() + 60
            pids = set()
            while len(pids) < 3 and time.monotonic() < deadline and process.poll() is None:
                pids = {value[0] for value in map(m.support_proc.read_record, self.root.glob("w*/procs/*.json")) if value}
                time.sleep(0.02)
            self.assertEqual(len(pids), 3, "2 つの子の偽の git と、確かめの子の記録がそろわない")
            workers = self.children(process.pid)
            self.assertEqual(len(workers), 2)
            os.kill(process.pid, number)
            stderr = process.communicate(timeout=60)[1]
        finally:
            m.support_proc.cleanup(self.temp, children=[process])
            process.stdout.close()
            process.stderr.close()
        for pid in sorted(pids | workers):
            self.assertTrue(m.support_proc.wait_absent(pid), f"{pid} が残った")
        deadline = time.monotonic() + 30
        while self.root.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(self.root.exists(), "親の一時フォルダが残った")
        return process.returncode, stderr.decode()

    @staticmethod
    def children(parent):
        found = subprocess.run(["ps", "-A", "-o", "pid=,ppid="], stdout=subprocess.PIPE, check=True, text=True).stdout
        return {int(pid) for pid, ppid in map(str.split, found.splitlines()) if int(ppid) == parent}

    def test_stopping_the_parent_stops_the_workers_and_cleans_up(self):
        for number in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(number.name):
                self.root.mkdir(exist_ok=True)
                code, stderr = self.stopped_midway(number)
                self.assertEqual((code, stderr), (1, f"止められた: {number.name}\n"))

    def test_killing_the_parent_stops_the_workers_and_cleans_up(self):
        self.assertEqual(self.stopped_midway(signal.SIGKILL)[0], -signal.SIGKILL)

    def test_worker_stops_at_its_time_limit(self):
        m = module()
        result = self.root / "result.json"
        spec = self.root / "job.json"
        spec.write_text(json.dumps({"root": str(self.root), "temp": str(self.root / "w0"), "stop": str(self.root / "stop"),
                                    "result": str(result), "parent": os.getpid(), "limit": 5,
                                    "cases": ["help-plain"]}))
        # 比較の代わりに 60 秒眠る形にして、上限(5 秒)に当てる。
        self.script.write_text(self.script.read_text().replace(
            "m.build_context = build\n", "m.build_context = build\nm.run_case = lambda ctx, case: time.sleep(60)\n"))
        done = m.run_command([*self.argv("same"), "--worker", str(spec)], cwd=str(self.temp), timeout=60)
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn("時間の上限(5 秒)", json.loads(result.read_text())["failure"])
        self.assertFalse((self.root / "w0").exists())


class ShimTests(unittest.TestCase):
    """故障の共有ライブラリが、Rust の R4N_FAULT と同じ形だけを受け、違う形を止めること。"""

    @classmethod
    def setUpClass(cls):
        cls.temp = Path(tempfile.mkdtemp(prefix="r4n-shim-"))
        cls.addClassCleanup(shutil.rmtree, cls.temp, ignore_errors=True)  # 準備が途中で落ちても残さない
        cls.shim = module().build_shim(cls.temp)

    def run_python(self, rule, code="import sys; sys.exit(0)"):
        m = module()
        env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", m.PRELOAD: str(self.shim),
               "R4N_SHIM_EXE": os.path.realpath(PYTHON), "R4N_SHIM_RULE": rule}
        return m.run_command([PYTHON, "-I", "-c", code], cwd=str(self.temp), env=env, timeout=60)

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
               "R4N_SHIM_EXE": os.path.realpath(PYTHON), "R4N_SHIM_RULE": "read:eio:1"}
        done = m.run_command([PYTHON, "-I", "-c", code, str(target)], cwd=str(self.temp), env=env, timeout=60)
        self.assertEqual(done.stderr.decode(), "['ok', 'ok', 5]")

    def test_environment_is_cleaned_and_other_executables_are_left_alone(self):
        m = module()
        code = "import json, os, sys; sys.stderr.write(json.dumps(sorted(os.environ)))"
        done = self.run_python("write1:budget:0", code)
        self.assertFalse(set(m.SHIM_KEYS) & set(__import__("json").loads(done.stderr)))
        env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", m.PRELOAD: str(self.shim), "R4N_SHIM_EXE": "/nonexistent",
               "R4N_SHIM_RULE": "write1:budget:0"}
        done = m.run_command([PYTHON, "-I", "-c", "import os; os.write(1, b'x'); print(sorted(os.environ))"],
                             cwd=str(self.temp), env=env, timeout=60)
        self.assertEqual(done.returncode, 0)
        self.assertTrue(done.stdout.startswith(b"x"))
        self.assertIn(b"R4N_SHIM_RULE", done.stdout)



class Unit5Tests(unittest.TestCase):
    """単位 5 の部品(偽の gh の応答・送った後の確かめ・本文の故障の差し込みの確かめ・固定期待)が、違いを合格にしない。"""

    SHA = "a" * 40

    def context(self, temp=None):
        return types.SimpleNamespace(sha=self.SHA, temp=temp, work=temp, base_env={"PATH": "/usr/bin:/bin"})

    def gh_call(self, *args):
        return {"name": "gh", "pid": 1, "args": [arg.encode().hex() for arg in args]}

    def test_replies_are_written_as_bytes_with_the_sha(self):
        m = module()
        case = m.Case("t", "pr", 5, [], gh={"create": {"text": "x@SHA@\n", "code": 3}, "api": {"text": b"\xff"}})
        self.assertEqual(m.gh_replies(self.context(), case),
                         {"create": {"code": 3, "stdout": f"x{self.SHA}\n".encode().hex()}, "api": {"stdout": "ff"}})
        self.assertEqual(m.gh_replies(self.context(), m.replace(case, gh=None)), {})

    def test_views_change_one_field(self):
        m = module()
        self.assertEqual(m.pr_view({"head.repo.owner.login": "x"})["base"]["repo"]["owner"]["login"], "o")
        self.assertNotIn("ref", m.pr_view({"head.ref": m.DROP})["head"])

    def sent_run(self, refs, calls):
        """送った後の 1 回の結果(送る前の送り先は空。つないだ記録は 2 回)。"""
        connect = {"name": "git-remote-https", "act": "command", "line": b"connect git-receive-pack\n".hex()}
        made = result(code=-2, stderr=b"KeyboardInterrupt\n", calls=[connect, connect, *calls], state={"refs": refs})
        made.start_refs, made.waited = "", 0.3
        return made

    def test_gh_is_only_create_then_api(self):
        m = module()
        argv = ["--dir", "d", "--sha", self.SHA, "--branch", m.BRANCH, "--config-digest", "c"]
        create, api = self.gh_call("pr", "create"), self.gh_call("api", "x")
        good = f"refs/heads/{m.BRANCH} {self.SHA}\n"
        case = m.Case("t", "pr", 5, [], sent=(True, 2), gh={"create": {}})
        for calls in ([], [create], [create, api]):
            m.check_side(self.context(), case, argv, self.sent_run(good, calls), "old")
        for calls in ([api], [create, create], [create, api, api], [create, api, self.gh_call("pr", "close")]):
            with self.subTest(calls=len(calls)), self.assertRaises(m.Failure):
                m.check_side(self.context(), case, argv, self.sent_run(good, calls), "old")
        # 応答の無いケースでは、gh を起動しない。
        with self.assertRaisesRegex(m.Failure, "gh を起動した"):
            m.check_side(self.context(), m.replace(case, gh=None), argv, self.sent_run(good, [create]), "old")

        def refuse(ctx, case, result, side):
            raise m.Failure("ケースの確かめ")
        with self.assertRaisesRegex(m.Failure, "ケースの確かめ"):
            m.check_side(self.context(), m.replace(case, check=refuse), argv, self.sent_run(good, [create]), "old")

    def test_signal_runs_are_checked_against_sent_on_each_side(self):
        m = module()
        argv = ["--dir", "d", "--sha", self.SHA, "--branch", m.BRANCH, "--config-digest", "c"]
        case = m.Case("t", "sigint-gh", 5, [], sent=(True, 2), gh={"create": {}}, kind="signal",
                      signal=("pid", "SIGINT"), last="KeyboardInterrupt")
        state = {"signals": ["dfl"], "mask": [], "fds": [[0, 0, "chr"]]}
        good = f"refs/heads/{m.BRANCH} {self.SHA}\n"
        saved = m.execute_signal, m.normalized
        try:
            m.normalized = lambda ctx, case, side, value: value
            for wrong in (None, "old", "rust"):
                m.execute_signal = lambda ctx, case, side, env, argv, checked=None: self.sent_run(
                    "" if side == wrong else good, [dict(self.gh_call("pr", "create"), state=state)])
                context = types.SimpleNamespace(notes=[])
                with self.subTest(wrong):
                    if wrong is None:
                        m.run_signal_case(context, case, {}, argv, {})
                        continue
                    with self.assertRaisesRegex(m.Failure, f"t/{wrong}: 送り先の ref が期待と違う"):
                        m.run_signal_case(context, case, {}, argv, {})
        finally:
            m.execute_signal, m.normalized = saved

    def test_stdin_of_create_must_be_the_body(self):
        m = module()
        case = m.Case("t", "pr", 5, [])
        check = m.check_body(b"abc")
        check(None, case, result(calls=[{"act": "stdin", "pid": 1, "data": b"abc".hex()}]), "old")
        for calls in ([], [{"act": "stdin", "pid": 1, "data": b"abd".hex()}],
                      [{"act": "stdin", "pid": 1, "data": b"abc".hex()}] * 2):
            with self.assertRaises(m.Failure):
                check(None, case, result(calls=calls), "old")

    def test_output_stays_visible_with_read_faults(self):
        m = module()
        for fault, expected in ((None, True), ("read:eio:1", True), ("fstat:eio:2,read:change:1", True),
                                ("write1:budget:0", False), ("read:eio:1,write2:budget:0", False)):
            with self.subTest(fault):
                self.assertEqual(m.visible(m.Case("t", "body", 5, [], fault=fault)), expected)

    def test_stopped_tells_a_stop_from_an_end(self):
        m = module()
        for code, stops in (("import os, signal; os.kill(os.getpid(), signal.SIGSTOP)", True), ("raise SystemExit(3)", False)):
            process = subprocess.Popen([sys.executable, "-I", "-c", code])
            try:
                deadline = time.monotonic() + 60
                seen = False
                while not seen and process.returncode is None and time.monotonic() < deadline:
                    seen = m.stopped(process)
                    time.sleep(0.005)
                self.assertEqual((seen, process.returncode), (stops, None if stops else 3))
            finally:
                if process.returncode is None:
                    process.kill()
                    process.wait()

    def run_group2(self, m, temp, killpg):
        """印を書いて SIGINT で終わる子へ、execute_signal の group2 で 2 回送る。killpg と sys.platform を差し替える。"""
        (temp / "marks").mkdir()
        code = ("import signal, sys, time; signal.signal(signal.SIGINT, signal.SIG_DFL); "
                "open(sys.argv[1], 'w').close(); time.sleep(60)")
        command = [sys.executable, "-I", "-c", code, str(temp / "marks" / "mark")]
        ctx = types.SimpleNamespace(temp=temp, fakes=types.SimpleNamespace(read=lambda: []))
        case = m.Case("t", "t", 3, [], signal=("group2", "SIGINT"))
        with mock.patch.object(m, "launch_parts", return_value=(command, dict(os.environ), [])), \
                mock.patch.object(m, "world_state", return_value=None), mock.patch.object(m, "residue", return_value=[]), \
                mock.patch.object(os, "killpg", killpg), mock.patch.object(sys, "platform", "darwin"):
            return m.execute_signal(ctx, case, "rust", {}, [], None)

    def test_second_group_signal_survives_the_mac_eperm_of_a_finished_group(self):
        # Mac(XNU)の規則のまね: 回収前の終了済みだけの群には EPERM、回収した後は ESRCH を返す。群にいるのは直接の子だけ。
        m = module()
        real, calls = os.killpg, []

        def killpg(pgid, number):
            if not calls:
                calls.append("sent")
                return real(pgid, number)
            deadline = time.monotonic() + 30
            while (state := m.support_proc.process_state(pgid)) not in ("Z", None) and time.monotonic() < deadline:
                time.sleep(0.005)
            calls.append("ESRCH" if state is None else "EPERM")
            raise ProcessLookupError(errno.ESRCH, "") if state is None else PermissionError(errno.EPERM, "")
        with tempfile.TemporaryDirectory(prefix="r4n-group2-") as folder:
            result = self.run_group2(m, Path(folder), killpg)
        self.assertEqual(calls, ["sent", "EPERM", "ESRCH"])
        self.assertEqual(result.code, -signal.SIGINT)

    def test_first_group_signal_to_a_missing_group_fails(self):
        def killpg(pgid, number):
            raise ProcessLookupError(errno.ESRCH, "")
        with tempfile.TemporaryDirectory(prefix="r4n-group2-") as folder, self.assertRaises(ProcessLookupError):
            self.run_group2(module(), Path(folder), killpg)

    def signaled_early(self, window, delay=None, *, name="SIGINT", how="pid", life=60):
        """偽の親(EARLY_PARENT)へ execute_signal で信号を送り、早く届いて子が残ったかを返す。delay は待ちの秒数の差し替え。"""
        m = module()
        with tempfile.TemporaryDirectory(prefix="r4n-delay-") as folder:
            temp = Path(folder)
            (temp / "marks").mkdir()
            (temp / "procs").mkdir()
            command = [PYTHON, "-I", "-c", EARLY_PARENT, folder, name, str(window), str(life), how]
            ctx = types.SimpleNamespace(temp=temp, fakes=types.SimpleNamespace(read=lambda: [], procs=temp / "procs"))
            case = m.Case("t", "t", 2, [], signal=(how, name))
            try:
                with mock.patch.object(m, "launch_parts", return_value=(command, dict(os.environ), [])), \
                        mock.patch.object(m, "world_state", return_value=None), \
                        mock.patch.object(m, "SIGNAL_DELAY", m.SIGNAL_DELAY if delay is None else delay):
                    done = m.execute_signal(ctx, case, "old", {}, [], None)
            finally:
                m.support_proc.cleanup(temp, records=sorted((temp / "procs").glob("*.json")))
        self.assertEqual(done.code, -m.SIGNALS[name], done.stderr)
        self.assertIn(done.residue, ([], ["tool"]))
        return bool(done.residue)

    def test_sigint_is_sent_after_the_wait_has_begun(self):
        # 印の直後(旧版の Popen の途中のまね)に届くと、偽の親は子を残す。決まった秒数だけ待って送れば残らない。
        self.assertFalse(self.signaled_early(0.2))
        # 待ちを 0 にすると残る(検査が、早く送る版を見分けることの確かめ。区切りは、混んだ機械でも越えない長さにする)。
        self.assertTrue(self.signaled_early(5, 0))

    def test_sigterm_and_stop_are_sent_without_the_delay(self):
        # 待つ版なら、区切りの 5 秒を過ぎてから届くので、子が残らない。
        for how, name in (("pid", "SIGTERM"), ("stop", "SIGTERM"), ("stop", "SIGINT")):
            with self.subTest(how=how, name=name):
                self.assertTrue(self.signaled_early(5, 8, name=name, how=how))

    def test_a_parent_that_ends_before_the_signal_fails(self):
        with self.assertRaisesRegex(module().Failure, "信号を送る前に、試す処理が終わった"):
            self.signaled_early(5, 3, life=1)

    def test_short_sleeps_leave_the_decided_time_after_the_signal(self):
        """眠りの短い 7 件は、信号を送った知らせ(until)の後に、決めた長さ(ignored は 1 秒、gh の create の ignored だけ
        0.5 秒、finish は 1.5 秒)だけ眠る。ほかの件は、知らせを待たずに 30 秒眠る。"""
        m = module()
        self.assertEqual(m.SIGNAL_DELAY, 0.5)
        found = {}
        for case in m.all_cases():
            if case.signal is None or case.signal[1] != "SIGINT":
                continue
            tables = [table for table in (case.state, case.ssh_state, case.gh) if table]
            replies = [reply for table in tables for reply in table.values()
                       if isinstance(reply, dict) and "mark" in reply]
            self.assertEqual(len(replies), 1, case.name)
            if replies[0]["sleep"] != 30:
                found[case.name] = replies[0]["sleep"]
            self.assertEqual(replies[0].get("until"), None if replies[0]["sleep"] == 30 else 60, case.name)
        ignored = ("sigint-git-ignored", "sigint-gh-api-ignored")
        finish = ("sigint-git-rev-parse-finish", "sigint-git-cat-file-finish", "sigint-gh-create-finish",
                  "sigint-gh-api-finish")
        self.assertEqual(found, {"sigint-gh-create-ignored": 0.5,
                                 **{name: 1 for name in ignored},
                                 **{name: 1.5 for name in finish}})

    def test_body_faults_that_do_not_work_fail(self):
        m = module()
        with tempfile.TemporaryDirectory(prefix="r4n-body-") as folder:
            temp = Path(folder)
            ctx = self.context(temp)
            ctx.python = types.SimpleNamespace(path=PYTHON, real=os.path.realpath(PYTHON))
            ctx.shim = m.build_shim(temp)
            m.check_body_shim(ctx)
            shutil.rmtree(temp / "body-probe")
            saved = m.shim_env
            try:
                m.shim_env = lambda ctx, rule: {}
                with self.assertRaisesRegex(m.Failure, "read:eio:1 が旧版の Python に効かない"):
                    m.check_body_shim(ctx)
                shutil.rmtree(temp / "body-probe")
                m.shim_env = lambda ctx, rule: {} if "pause" in rule else saved(ctx, rule)
                with self.assertRaisesRegex(m.Failure, "read:pause:2 が旧版の Python に効かない"):
                    m.check_body_shim(ctx)
            finally:
                m.shim_env = saved

    def test_fixtures_must_equal_the_regenerated_values(self):
        m = module()
        texts = {name: path.read_text(encoding="utf-8") for name, path in m.UNIT5_FIXTURES.items()}
        given = {name: json.loads(text) for name, text in texts.items()}
        for name, value in given.items():
            self.assertEqual(m.unit5_fixture_text(value), texts[name])  # 字面も決まった形
        saved = m.make_unit5_fixtures
        ctx = types.SimpleNamespace(python=types.SimpleNamespace(path="x"))
        try:
            m.make_unit5_fixtures = lambda path, value: value
            m.check_unit5_fixtures(ctx)
            for name, key in (("unicode", "digit"), ("url", "cases"), ("json", "nests")):
                def changed(path, value, name=name, key=key):
                    value[name][key].pop()
                    return value
                m.make_unit5_fixtures = changed
                with self.subTest(name), self.assertRaisesRegex(m.Failure, f"{name}.json"):
                    m.check_unit5_fixtures(ctx)
        finally:
            m.make_unit5_fixtures = saved

    def test_the_groups_hold_what_the_design_lists(self):
        m = module()
        cases = m.unit5_cases()
        for group in m.UNIT_GROUPS[5]:
            self.assertTrue(any(case.group == group for case in cases), group)
        self.assertEqual({case.unit for case in cases}, {5})
        nfkc = [case for case in cases if case.name.startswith("url-nfkc-")]
        self.assertEqual(len(nfkc), 19)
        repeats = {case.name: case.repeat for case in cases if case.signal and case.signal[0] == "group"}
        self.assertEqual(repeats, {"sigint-gh-group-default": 20, "sigint-gh-group-catching": 20})


if __name__ == "__main__":
    module()
    unittest.main(verbosity=2)
