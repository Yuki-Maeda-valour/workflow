"""R4J(#498)の比較器 check_r4j.py の自己検査。わざと違う結果を返す偽の実装を、比べる欄ごとに比較器に通し、
すべて不合格になることを確かめる。

- 単体: 固定名の対応づけ・Current thread の形式・比べる欄・群の数え方・呼出しの記録の形・道具の起動の設定。
- 実際の子: r4j_probe.c と r4u_write_shim.c を一時フォルダで作り、旧版(この Python で動かす)と、旧版をそのまま
  動かす偽の検査対象(合格の対照)と、1 つの欄だけを変える偽の検査対象を比べる。変える欄は、終了値・信号での
  終わり方・標準出力の 1 バイト・標準エラーだけ・ファイルの mode・余分なファイル・入力ファイルの書き換え・
  呼出しの順・gh の argv・標準入力・子の環境(GH_PAGER を落とす)・子へ渡す fd(fd 3)・子の信号の mask
  (空にする)・作業ディレクトリ・残った子・時間切れ。群の流し忘れは、群の数え方で確かめる。
- 一時フォルダは成功でも失敗でも消す。0 件・skip・失敗のどれかがあれば、終了値 1 で終わる。
"""
from __future__ import annotations

import contextlib
import dataclasses
import errno
import io
import json
import os
import platform
import shutil
import signal
import stat
import subprocess
import sys
import sysconfig
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check_r4j as checker  # noqa: E402

LEGACY = os.fsencode(str(checker.LEGACY))
STDLIB = os.path.dirname(os.__file__)


def this_python():
    dirs = []
    for directory in (STDLIB, sysconfig.get_path("stdlib"), sysconfig.get_path("platstdlib")):
        for form in (directory, os.path.realpath(directory)):
            if form not in dirs:
                dirs.append(form)
    return checker.Python(sys.executable, platform.python_version(), tuple(dirs))


def frame(path, line=519, name="<module>"):
    return b'  File "' + path + b'", line ' + str(line).encode() + b", in " + name.encode()


def obs(exit=0, stdout=b"", stderr=b"", created=None, records=None, leftover=None):
    return checker.Observation("rust", exit, stdout, stderr, created or {}, records or [], leftover or [])


class NormalizerTests(unittest.TestCase):
    def setUp(self):
        self.norm = checker.Normalizer(this_python())

    def test_maps_legacy_and_stdlib_frames_only(self):
        stdlib = os.fsencode(os.path.join(STDLIB, "argparse.py"))
        data = b"Traceback (most recent call last):\n" + frame(LEGACY) + b"\n    sys.exit(main())\n" + \
            frame(stdlib, 1833, "parse_args") + b"\nOSError: x\n"
        self.assertEqual(b"Traceback (most recent call last):\n" + frame(b"issue-body.py") +
                         b"\n    sys.exit(main())\n" + frame(b"argparse.py", 1833, "parse_args") + b"\nOSError: x\n",
                         self.norm.map(data))

    def test_unknown_or_cut_frames_fail(self):
        for line in (frame(b"/tmp/other.py"), frame(os.fsencode(os.path.join(STDLIB, "logging/__init__.py"))),
                     frame(LEGACY + b"x"), b'  File "' + LEGACY + b'", line 5'):
            with self.subTest(line=line), self.assertRaises(checker.Failure):
                self.norm.map(line + b"\n")

    def test_text_that_is_not_at_a_line_start_is_kept(self):
        data = b"error: x  File \"" + LEGACY + b"\"\n"
        self.assertEqual(data, self.norm.map(data))

    def test_thread_value_is_checked_for_form_only(self):
        good = b"Fatal Python error: x\n\nCurrent thread 0x00007f0123456789 (most recent call first):\n"
        self.assertIn(b"0x<thread>", checker.mask_thread(good))
        for bad in (b"Fatal Python error: x\n", good.replace(b"0x00007f", b"0x7f"), good * 2):
            with self.subTest(bad=bad), self.assertRaises(checker.Failure):
                checker.mask_thread(bad)


class CompareTests(unittest.TestCase):
    def record(self, **change):
        base = {"name": "gh", "argv": [b"gh"], "cwd": b"/w", "env": [b"A=1"], "fds": [{"fd": 0}],
                "blocked": [], "ignored": [], "umask": 18, "fsize": [-1, -1], "stdin": {"kind": "chr"}}
        base.update(change)
        return base

    def test_each_field_is_compared(self):
        case = checker.Case("x", "args")
        good = obs(1, b"o", b"e", {"f": (0o100000, 0o600, b"x")}, [self.record()])
        checker.compare_obs(case, good, obs(1, b"o", b"e", {"f": (0o100000, 0o600, b"x")}, [self.record()]))
        wrong = [
            obs(2, b"o", b"e", good.created, good.records),
            obs(-15, b"o", b"e", good.created, good.records),
            obs(1, b"o!", b"e", good.created, good.records),
            obs(1, b"o", b"e!", good.created, good.records),
            obs(1, b"o", b"e", {"f": (0o100000, 0o644, b"x")}, good.records),
            obs(1, b"o", b"e", {**good.created, "g": (0o100000, 0o600, b"")}, good.records),
            obs(1, b"o", b"e", good.created, []),
            obs(1, b"o", b"e", good.created, [self.record(argv=[b"gh", b"x"])]),
            obs(1, b"o", b"e", good.created, [self.record(env=[b"A=2"])]),
            obs(1, b"o", b"e", good.created, [self.record(fds=[{"fd": 0}, {"fd": 3}])]),
            obs(1, b"o", b"e", good.created, [self.record(blocked=[10])]),
            obs(1, b"o", b"e", good.created, [self.record(cwd=b"/")]),
            obs(1, b"o", b"e", good.created, [self.record(stdin={"kind": "fifo", "data": b"x"})]),
            obs(1, b"o", b"e", good.created, [self.record(name="git")]),
            obs(1, b"o", b"e", good.created, good.records, [1234]),
        ]
        for value in wrong:
            with self.subTest(value=value), self.assertRaises(checker.Failure):
                checker.compare_obs(case, good, value)

    def test_environment_is_compared_as_a_multiset(self):
        record = {"name": "6768", "argv": [], "cwd": None, "env": ["423d32", "413d31"], "fds": [], "blocked": [],
                  "ignored": [], "umask": 18, "fsize": [-1, -1], "stdin": {"kind": "chr"}}
        first, _ = checker.normalize_record(record)
        second, _ = checker.normalize_record({**record, "env": ["413d31", "423d32"]})
        self.assertEqual(first, second)
        third, _ = checker.normalize_record({**record, "env": ["413d31", "413d31", "423d32"]})
        self.assertNotEqual(first, third)


class ShortLimitTests(unittest.TestCase):
    """短い上限の件: 上限が比べる所の前に切れた回だけ、両側を延ばして流し直す(#623)。"""

    def flow(self, name, *rounds):
        """rounds は、回ごとの (旧版, Rust) の (終了値, 呼ばれた偽物, 秒数[, 残った子])。戻り値は (流した上限の並び, 結果か Failure の文, 記録)。"""
        case = next(case for case in checker.timeout_cases() if case.id == name)
        plan, limits = iter([side for pair in rounds for side in pair]), []

        def side(ctx, root, now, kind):
            limits.append(now.limits)
            exit, names, seconds, *left = next(plan)
            made = obs(exit, records=[{"name": item} for item in names], leftover=left)
            made.kind, made.seconds = kind, seconds
            return made
        context = types.SimpleNamespace(new_case_root=lambda: None, shim_works=True)
        shown = io.StringIO()
        with patch.object(checker, "run_side", side), patch.object(checker, "observe", lambda ctx, case, value: value), \
                contextlib.redirect_stderr(shown):
            try:
                result = checker.run_case(context, dataclasses.replace(case, shim=None))
            except checker.Failure as error:
                result = str(error)
        return limits, result, shown.getvalue()

    GOOD, LATE = (1, ("git", "gh"), 1.6), (1, ("git",), 1.6)

    def test_a_limit_that_ends_before_the_tool_is_flowed_again_on_both_sides(self):
        for pair in ((self.LATE, self.GOOD), (self.GOOD, self.LATE)):
            limits, result, shown = self.flow("timeout-gh-sleep", pair, (self.GOOD, self.GOOD))
            self.assertEqual((limits, result), (["1.5,0.8"] * 2 + ["3.0,1.6"] * 2, ""))
            self.assertIn("timeout-gh-sleep: 測り直し: ", shown)
            self.assertIn("(1/3 回目)", shown)
        done, late = (0, ("git", "ssh", "gh"), 0.3), (1, ("git", "ssh"), 0.9)
        self.assertEqual(self.flow("timeout-both-quick", (done, late), (done, done))[:2],
                         (["1.5,0.8"] * 2 + ["3.0,1.6"] * 2, ""))

    def test_an_ssh_that_is_stopped_before_its_record_uses_the_ssh_limit(self):
        # 偽の ssh が記録を書く前に、0.8 秒の上限が切れた: 記録は git で終わり、gh の上限(1.5 秒)より早く終わる。
        for name in ("timeout-ssh-sleep", "timeout-both-quick"):
            late, good = (1, ("git",), 1.1), ((0, ("git", "ssh", "gh"), 0.3) if name.endswith("quick") else (1, ("git", "ssh"), 0.9))
            self.assertEqual(self.flow(name, (good, late), (good, good))[:2], (["1.5,0.8"] * 2 + ["3.0,1.6"] * 2, ""), name)
            # ssh の上限より早い終わりと、続けて届かない実装は不合格。
            limits, result, _ = self.flow(name, (good, (1, ("git",), 0.7)))
            self.assertEqual((len(limits), bool(result)), (2, True), name)
            self.assertIn("3 回とも", self.flow(name, *[(good, (1, ("git",), seconds)) for seconds in (1.1, 1.9, 2.7)])[1])

    def test_a_lasting_delay_is_refused(self):
        limits, result, _ = self.flow("timeout-gh-sleep", *[(self.GOOD, (1, ("git",), seconds)) for seconds in (1.6, 3.1, 4.6)])
        self.assertEqual(limits, ["1.5,0.8"] * 2 + ["3.0,1.6"] * 2 + ["4.5,2.4"] * 2)
        self.assertIn("3 回とも", result)

    def test_other_differences_are_refused_at_once(self):
        # 値の違い・上限より早い終わりは、流し直さない。
        for bad in ((2, ("git", "gh"), 1.6), (1, ("git",), 1.0)):
            limits, result, _ = self.flow("timeout-gh-sleep", (self.GOOD, bad))
            self.assertEqual(len(limits), 2)
            self.assertIn("timeout-gh-sleep: ", result)

    def test_a_child_left_in_a_late_round_is_refused_at_once(self):
        # 遅れた回でも、子が残れば後始末の誤り: 流し直さない。
        for pair in ((self.LATE + (77,), self.GOOD), (self.GOOD, self.LATE + (77,))):
            limits, result, shown = self.flow("timeout-gh-sleep", pair, (self.GOOD, self.GOOD))
            self.assertEqual((len(limits), shown), (2, ""))
            self.assertIn("終わった後に子が残った", result)

    def test_scales_keep_the_form_and_the_order_of_the_limits(self):
        for case in checker.timeout_cases():
            if case.reaches is None:
                self.assertEqual(case.id, "timeout-accept-just-inside")
                continue
            for scale in checker.LIMIT_SCALES:
                now = checker.scaled(case, scale)
                limits = [float(part) for part in now.limits.split(",")]
                self.assertEqual([part.partition(".")[1] for part in now.limits.split(",")],
                                 [part.partition(".")[1] for part in case.limits.split(",")])
                for name, state in now.fakes.items():
                    limit = limits[name == "ssh"]
                    for item in state["responses"]:
                        for key in ("sleep", "hold", "close"):
                            if key in item:
                                self.assertGreater(item[key], limit + 1)
                                self.assertLess(item[key] - limit, checker.LEFTOVER_WAIT)


class UnitThreeTests(unittest.TestCase):
    def test_unit_four_groups_are_required(self):
        counts = checker.check_cases(checker.all_cases())
        for group in ("snapshot", "execution", "history"):
            self.assertIn(group, checker.REQUIRED_GROUPS)
            self.assertGreater(counts[group], 0, group)
        fetch = [case.id for case in checker.all_cases() if case.id.startswith("json-depth-fetch-")]
        self.assertEqual(3, len({case_id.split("-")[3] for case_id in fetch}), fetch[:3])

    def test_new_groups_are_required(self):
        for group in ("child", "origin", "preflight", "timeout", "timeout-real", "timeout-limits", "sigint"):
            self.assertIn(group, checker.REQUIRED_GROUPS)
        counts = checker.check_cases(checker.all_cases())
        for group in ("child", "origin", "preflight", "timeout", "timeout-real", "timeout-limits", "sigint"):
            self.assertGreater(counts[group], 0, group)
        self.assertEqual(6, counts["timeout-limits"])

    def test_legacy_copy_replaces_only_the_two_lines(self):
        temp = Path(tempfile.mkdtemp(prefix="r4j-copy-"))
        try:
            norm = checker.Normalizer(this_python())
            path = checker.make_legacy_copy(temp, "1.500,0.250", norm)
            self.assertEqual(temp / "skills/do-task/scripts/issue-body.py", path)
            for name, source in checker.LEGACY_FILES.items():
                copy = temp / "skills" / source.relative_to(checker.SKILLS)
                old = source.read_text(encoding="utf-8").split("\n")
                new = copy.read_text(encoding="utf-8").split("\n")
                self.assertEqual(len(old), len(new), name)
                changed = [(index + 1, b) for index, (a, b) in enumerate(zip(old, new)) if a != b]
                expected = {"issue-body.py": [(24, "TIMEOUT = 1.500")],
                            "origin-repo.py": [(20, "SSH_TIMEOUT = 0.250")]}.get(name, [])
                self.assertEqual(expected, changed, name)
                self.assertEqual(name.encode(), norm.fixed(os.fsencode(str(copy))))
            checker.make_legacy_copy(temp / "b", "2.000,1", norm)
            text = (temp / "b/skills/do-task/scripts/issue-body.py").read_text(encoding="utf-8")
            self.assertIn("\nTIMEOUT = 2\n", text)
        finally:
            shutil.rmtree(temp)

    def test_python_literal(self):
        self.assertEqual(["2", "1.5", "0.250", "7", "59.999"],
                         [checker.python_literal(x) for x in ("2.000", "1.5", "0.250", "7", "59.999")])

    def test_sigint_compares_the_first_and_last_lines_only(self):
        case = checker.Case("x", "sigint", compare="sigint")
        good = b"Traceback (most recent call last):\n  File \"a\", line 1, in b\nKeyboardInterrupt\n"
        other = b"Traceback (most recent call last):\n  File \"c\", line 9, in d\n    x\nKeyboardInterrupt\n"
        checker.compare_obs(case, obs(-2, b"", good), obs(-2, b"", other))
        for wrong in (b"", good[:-1], good.replace(b"KeyboardInterrupt", b"KeyError"), b"x\n" + good):
            with self.subTest(wrong=wrong), self.assertRaises(checker.Failure):
                checker.compare_obs(case, obs(-2, b"", good), obs(-2, b"", wrong))
        with self.assertRaises(checker.Failure):
            checker.compare_obs(case, obs(-2, b"", good), obs(1, b"", good))
        with self.assertRaises(checker.Failure):
            checker.compare_obs(case, obs(-2, b"o", good), obs(-2, b"", good))

    def test_leftover_counts_and_durations_are_compared(self):
        case = checker.Case("x", "sigint", leftover_ok=True)
        checker.compare_obs(case, obs(-15, leftover=[1, 2]), obs(-15, leftover=[3, 4]))
        with self.assertRaises(checker.Failure):
            checker.compare_obs(case, obs(-15, leftover=[1, 2]), obs(-15, leftover=[3]))
        with self.assertRaises(checker.Failure):
            checker.compare_obs(checker.Case("y", "sigint"), obs(-15, leftover=[1]), obs(-15, leftover=[1]))
        timed = checker.Case("z", "timeout-real", duration=(60, 80))
        fast, slow = obs(1), obs(1)
        fast.seconds, slow.seconds = 61.0, 81.0
        checker.compare_obs(timed, fast, fast)
        with self.assertRaises(checker.Failure):
            checker.compare_obs(timed, fast, slow)

    def test_root_mark_is_replaced(self):
        root = Path("/r")
        case = checker.Case("x", "child", env={"PATH": b"<root>/a:<root>/b"}, rawenv=("A=<root>",))
        self.assertEqual(b"/r/a:/r/b", checker.child_env(root, case)[b"PATH"])
        self.assertEqual(["--rawenv", b"A=/r"], checker.launch_args(case, root)[-2:])


class UnitSixTests(unittest.TestCase):
    def report(self, **change):
        base = {"ran": 96, "failures": [], "errors": [], "skipped": 0, "unexpected": 0,
                "used": [f"t{i}" for i in range(91)]}
        base.update(change)
        return base

    def test_existing_needs_exactly_91_tests_through_the_replaced_script_and_no_failure(self):
        self.assertIn("91 件", checker.check_existing_report(self.report()))
        for change in ({"used": [f"t{i}" for i in range(90)]}, {"used": [f"t{i}" for i in range(92)]},
                       {"used": []}, {"failures": ["x"]}, {"errors": ["x"]}, {"skipped": 1}, {"unexpected": 1}):
            with self.subTest(change=change), self.assertRaises(checker.Failure):
                checker.check_existing_report(self.report(**change))

    def test_existing_group_is_required_and_points_at_the_unchanged_tests(self):
        self.assertIn("existing", checker.REQUIRED_GROUPS)
        self.assertEqual(1, checker.check_cases(checker.all_cases())["existing"])
        self.assertTrue(checker.EXISTING_TESTS.is_file())
        self.assertEqual(91, checker.EXISTING_COUNT)
        self.assertIn("@RUST@", checker.EXISTING_WRAPPER)


class BasicCaseTests(unittest.TestCase):
    """完了条件 3 の snapshot-basic の項目を、出力ごとに確かめる。"""

    def good(self):
        value = {"version": 1, "repo": "github.com/example/project", "issue": 320, "title": "設計",
                 "history_checked": True, "body_sha256": "0" * 64, "task_digest": None, "line_count": 7,
                 "author": "operator", "author_is_bot": False, "editor": "operator",
                 "last_edited_at": checker.SNAP_TIME, "viewer": "operator",
                 "edits": [{"editor": "operator", "edited_at": checker.SNAP_TIME}]}
        return value

    def obs(self, value=None, text=None, exit=0, created=None, calls=None):
        stdout = (text if text is not None else json.dumps(value or self.good(), ensure_ascii=False) + "\n").encode()
        mode = 0o600 & ~checker._UMASK
        created = created or {"o.json": (0o100000, mode, b"{}"),
                              "b.md": (0o100000, mode, checker.CHECK_BODY.encode())}
        calls = checker.BASIC_GH if calls is None else calls
        records = [{"name": "gh", "argv": [b"gh", *call]} for call in calls]
        return checker.Observation("rust", exit, stdout, b"", created, records, [])

    def test_good_output_passes_and_the_case_exists(self):
        checker.check_basic(self.obs())
        self.assertIn(checker.BASIC_CASE, {case.id for case in checker.all_cases()})
        self.assertEqual(checker.BASIC_TIME, checker.SNAP_TIME)
        source = (checker.ROOT / "scripts/test_issue_body.py").read_text(encoding="utf-8")
        self.assertIn("BODY = " + json.dumps(checker.CHECK_BODY, ensure_ascii=False), source)

    def test_each_item_is_checked(self):
        swapped = self.good()
        reordered = {"repo": swapped.pop("repo"), **swapped}
        with_body = {**self.good(), "body": "x"}
        mode = 0o600 & ~checker._UMASK
        wrong = [
            self.obs(reordered), self.obs(with_body), self.obs({**self.good(), "repo": "x/y/z"}),
            self.obs({**self.good(), "history_checked": 1}), self.obs({**self.good(), "editor": "other"}),
            self.obs({**self.good(), "last_edited_at": "x"}), self.obs({**self.good(), "edits": []}),
            self.obs(exit=1), self.obs(text=json.dumps(self.good()) + "\n\n"), self.obs(text="x\n"),
            self.obs(created={"o.json": (0o100000, mode, b"{}")}),
            self.obs(created={"o.json": (0o100000, 0o644, b"{}"), "b.md": (0o100000, mode, checker.CHECK_BODY.encode())}),
            self.obs(created={"o.json": (0o100000, mode, b"{}"), "b.md": (0o100000, mode, b"x")}),
            self.obs(calls=checker.BASIC_GH[::-1]), self.obs(calls=checker.BASIC_GH[:2]),
        ]
        for value in wrong:
            with self.subTest(value=value), self.assertRaises(checker.Failure):
                checker.check_basic(value)


class ExistingCountTests(unittest.TestCase):
    def test_runs_in_set_up_count_for_that_test_and_runs_outside_tests_are_reported(self):
        temp = Path(tempfile.mkdtemp(prefix="r4j-existing-"))
        try:
            wrapper = temp / "wrapper.py"
            wrapper.write_text("")
            (temp / "test_issue_body.py").write_text(
                "import unittest\nfrom pathlib import Path\nSCRIPT = Path('/missing')\n"
                "def run_python(script, *args, **kwargs):\n    return None\n"
                "class A(unittest.TestCase):\n"
                "    def setUp(self):\n        run_python(str(SCRIPT))\n"
                "    def test_in_set_up(self):\n        pass\n"
                "class B(unittest.TestCase):\n"
                "    @classmethod\n    def setUpClass(cls):\n        run_python(str(SCRIPT))\n"
                "    def test_after_class_set_up(self):\n        pass\n"
                "    def test_no_run(self):\n        pass\n", encoding="utf-8")
            report = temp / "report.json"
            done = checker.support_native.run_command(
                [sys.executable, "-B", "-c", checker.EXISTING_DRIVER, str(temp), str(wrapper), str(report)],
                cwd=temp, env={"PATH": os.defpath, "PYTHONDONTWRITEBYTECODE": "1"}, timeout=60)
            self.assertEqual(0, done.returncode, done.stderr)
            value = json.loads(report.read_text())
            self.assertEqual(["test_issue_body.A.test_in_set_up"], value["used"])
            self.assertEqual(1, value["outside"])
            with self.assertRaises(checker.Failure) as caught:
                checker.check_existing_report({**value, "used": [f"t{i}" for i in range(91)]})
            self.assertIn("テストの外", str(caught.exception))
        finally:
            shutil.rmtree(temp)


class CaseListTests(unittest.TestCase):
    def test_missing_group_and_duplicates_fail(self):
        # 必須の群のどれか 1 つでも 0 件なら失敗(群ごとに 1 つずつ外して確かめる)。
        full = [checker.Case(f"id-{group}", group) for group in checker.REQUIRED_GROUPS]
        checker.check_cases(full)
        for index, group in enumerate(checker.REQUIRED_GROUPS):
            with self.subTest(group=group), self.assertRaises(checker.Failure):
                checker.check_cases(full[:index] + full[index + 1:])
        with self.assertRaises(checker.Failure):
            checker.check_cases(full + [checker.Case("id-args", "args")])
        with self.assertRaises(checker.Failure):
            checker.check_cases(full + [checker.Case("other", "unknown-group")])
        # 記録だけの件は、群の件数に数えない。
        last = checker.REQUIRED_GROUPS[-1]
        with self.assertRaises(checker.Failure):
            checker.check_cases(full[:-1] + [checker.Case(f"id-{last}", last, record_only="x")])

    def test_final_status_needs_a_match_in_every_group(self):
        def outcome(group, status, detail=""):
            return checker.Outcome(checker.Case(group + status, group), status, detail)
        good = [outcome(group, "ok") for group in checker.REQUIRED_GROUPS]
        self.assertTrue(checker.final_status(good)[0])
        self.assertFalse(checker.final_status(good[1:])[0])
        self.assertFalse(checker.final_status(good + [outcome("args", "fail")])[0])
        skip = outcome("args", "skip", checker.SKIP_DEVFULL)
        self.assertEqual(checker.MAC, checker.final_status(good + [skip])[0])
        self.assertFalse(checker.final_status(good + [outcome("args", "skip", "ほかの理由")])[0])

    def test_real_case_list_is_well_formed(self):
        counts = checker.check_cases(checker.all_cases())
        for group in checker.REQUIRED_GROUPS:
            self.assertGreater(counts[group], 0, group)

    def test_empty_selection_fails(self):
        # --only に合う件が 0 件なら、準備の前に失敗する(合格 0 件で終わらせない)。
        with self.assertRaises(checker.Failure):
            checker.select_cases(["no-such-case-"])
        self.assertTrue(checker.select_cases(["args-none"]))
        self.assertFalse(checker.final_status([])[0])
        self.assertFalse(checker.final_status([], ())[0])

    def test_equals_form(self):
        self.assertEqual(["--dir=d", "--for-execution", "--issue=3"],
                         checker.equals_form(["--dir", "d", "--for-execution", "--issue", "3"]))


class UnitTwoTests(unittest.TestCase):
    def test_values_fixture_mismatch_fails(self):
        # 作り直した固定期待と保存した固定期待が 1 項目でも違えば不合格(作り直しは偽の値で置き換える)。
        saved = json.loads(checker.VALUES_FIXTURE.read_text(encoding="ascii"))
        with patch.object(checker, "values_fixture", lambda python: json.dumps(saved)):
            self.assertEqual(len(saved), checker.check_values_fixture(this_python()))
        changed = dict(saved, lower_ascii=[])
        with patch.object(checker, "values_fixture", lambda python: json.dumps(changed)), \
                self.assertRaises(checker.Failure):
            checker.check_values_fixture(this_python())

    def test_make_input_kinds_and_mac_non_utf8_skip(self):
        with tempfile.TemporaryDirectory() as temp:
            base = os.fsencode(temp)
            checker.make_input(base + b"/d", {"kind": "dir"})
            checker.make_input(base + b"/f", {"kind": "fifo"})
            checker.make_input(base + b"/l", {"kind": "symlink", "target": "x"})
            checker.make_input(base + b"/m", {"kind": "file", "data": b"x", "mode": 0})
            checker.make_input(base + b"/sub/b", b"y")
            state = checker.snapshot(temp)
            self.assertEqual(stat.S_IFIFO, state["f"][0])
            self.assertEqual(b"x", os.readlink(os.path.join(base, b"l")))
            self.assertEqual(("読めない", 1), state["m"][2])
            self.assertEqual(0, state["m"][1])
            with self.assertRaises(checker.Failure):
                checker.make_input(base + b"/z", {"kind": "socket"})

            def refuse(*args, **kwargs):
                raise OSError(errno.EILSEQ, "Illegal byte sequence")
            with patch.object(checker, "MAC", True), patch("builtins.open", refuse), \
                    self.assertRaises(checker.Skip) as caught:
                checker.make_input(base + b"/n\xff", b"x")
            self.assertEqual(checker.SKIP_NON_UTF8, str(caught.exception))
            # UTF-8 の名前の失敗は、Mac でも未実施にしない。
            with patch.object(checker, "MAC", True), patch("builtins.open", refuse), \
                    self.assertRaises(OSError):
                checker.make_input(base + b"/ok", b"x")
            os.chmod(os.path.join(base, b"m"), 0o600)

    def test_snapshot_doc_drop_and_change(self):
        value = checker.snapshot_doc("x\n", version=2, editor=checker.DROP)
        self.assertEqual(2, value["version"])
        self.assertNotIn("editor", value)
        self.assertEqual(checker.body_sha("x\n"), value["body_sha256"])
        self.assertIsNone(value["task_digest"])
        self.assertEqual(14, len(value))

    def test_rebuilding_with_made_snapshots_keeps_the_same_ids(self):
        made = checker.stand_in_snapshots()
        selected = checker.select_cases(["checkbox-made-"])
        self.assertEqual([case.id for case in selected], [case.id for case in checker.rebuild_cases(selected, made)])
        full = checker.all_cases()
        self.assertEqual(len(full), len(checker.rebuild_cases(full, made)))

        original = checker.all_cases

        def shifted(made=None):
            # 作り直すと 1 件の ID がずれる一覧(合格にしてはいけない)。
            cases = original(made)
            return [checker.dataclasses.replace(cases[0], id=cases[0].id + "-shifted"), *cases[1:]]
        with patch.object(checker, "all_cases", shifted), self.assertRaises(checker.Failure):
            checker.rebuild_cases(full, made)
        # 一覧に同じ ID が 2 つできたときも失敗。
        def doubled(made=None):
            cases = original(made)
            return cases + [cases[0]]
        with patch.object(checker, "all_cases", doubled), self.assertRaises(checker.Failure) as caught:
            checker.rebuild_cases(full, made)
        self.assertIn(f"重なった ID ['{full[0].id}']", str(caught.exception))

    def test_new_groups_are_required(self):
        for group in ("checkbox", "snapshot-file", "json-depth"):
            self.assertIn(group, checker.REQUIRED_GROUPS)


class FrameTableTests(unittest.TestCase):
    def test_rows_are_checked_for_range_source_and_function(self):
        python = this_python()
        good = [["issue-body.py", 519, "<module>", "    sys.exit(main())"],
                ["issue-body.py", 467, "positive", "        raise argparse.ArgumentTypeError(\"Issue 番号は正の整数\")"],
                ["issue-body.py", 501, "main", "    args = parser.parse_args()"]]
        self.assertEqual(3, checker.check_frame_table(python, good))
        lines = checker.source_lines(checker.LEGACY)
        wrong = [
            [["issue-body.py", 0, "<module>", lines[-1]]],
            [["issue-body.py", -1, "<module>", lines[-1]]],
            [["issue-body.py", len(lines) + 1, "<module>", ""]],
            [["issue-body.py", 10 ** 6, "<module>", ""]],
            [["issue-body.py", True, "<module>", lines[0]]],
            [["issue-body.py", 519, "main", "    sys.exit(main())"]],
            [["issue-body.py", 467, "main", good[1][3]]],
            [["issue-body.py", 519, "<module>", "sys.exit(main())"]],
            [["other.py", 1, "<module>", ""]],
            [],
        ]
        for table in wrong:
            with self.subTest(table=table), self.assertRaises(checker.Failure):
                checker.check_frame_table(python, table)

    def test_function_at_takes_the_innermost_function(self):
        import ast
        tree = ast.parse("x = 1\nclass A:\n    def f(self):\n        def g():\n            return 1\n        return g\n")
        self.assertEqual(["<module>", "<module>", "f", "g", "g", "f"],
                         [checker.function_at(tree, line) for line in range(1, 7)])


GH_VIEW = {"name": "project", "isPrivate": True, "viewerPermission": "ADMIN"}
BODY = "# 設計\n\n- [ ] a\n"
GRAPHQL = {"data": {"repository": {"issue": {
    "number": 320, "title": "設計", "body": BODY, "author": {"login": "operator"},
    "editor": {"login": "operator"}, "lastEditedAt": "2026-01-02T03:04:05Z",
    "userContentEdits": {"nodes": [{"editor": {"login": "operator"}, "editedAt": "2026-01-02T03:04:05Z"}],
                         "pageInfo": {"hasNextPage": False, "endCursor": None}}}}}}


def gh_state():
    def body(value):
        return json.dumps(value, ensure_ascii=False).encode()
    return {"responses": [
        checker.response(["repo", "view"], body(GH_VIEW), mode="prefix"),
        checker.response(["issue", "view"], body({"number": 320, "title": "設計", "body": BODY,
                                                  "author": {"login": "operator"}}), mode="prefix"),
        checker.response(["api", "user"], body({"login": "operator"}), mode="prefix"),
        checker.response(["api", "graphql"], body(GRAPHQL), mode="prefix"),
        checker.response(["sleepy"], sleep=30),
    ]}


def preflight(case_id, **extra):
    return checker.Case(case_id, "args", ["preflight", "--dir", "."], fakes={"git": checker.git_origin(),
                                                                             "gh": gh_state()}, **extra)


def snapshot(case_id, **extra):
    return checker.Case(case_id, "args", ["snapshot", "--dir", ".", "--issue", "320", "--out", "o.json",
                                          "--body-out", "b.md"],
                        fakes={"git": checker.git_origin(), "gh": gh_state()},
                        files={"input.txt": b"input\n"}, **extra)


def arg_error(case_id, **extra):
    return checker.Case(case_id, "args", ["snapshot", "--issue", "0"], **extra)


# 旧版を runpy で動かし、MODE で 1 つの欄だけを変える偽の検査対象。
PATCH = r'''
import os, runpy, signal, subprocess, sys, time
MODE = @MODE@
# sys.argv は ['-c', <この写しのパス(コマンド行の目印)>, <旧版>, <引数…>]。
sys.argv = sys.argv[2:]
real_run = subprocess.run
held = {}


def patched(args, **kw):
    limits = os.environ.get("R4J_TEST_LIMITS")
    if limits and MODE != "limits-ignored" and args and args[0] in ("gh", "ssh"):
        # 検査の入口の短い時間(旧版の写しと同じく、小数の部分が 0 だけなら整数)。
        seconds = limits.split(",")[0 if args[0] == "gh" else 1]
        whole, _, fraction = seconds.partition(".")
        kw["timeout"] = int(whole) if not fraction.strip("0") else float(seconds)
    if args and args[0] == "git" and MODE == "git-env":
        kw["env"] = dict(os.environ, EXTRA="1")
    if args and args[0] == "ssh" and MODE == "ssh-skipped":
        raise subprocess.TimeoutExpired(args, 1)
    if MODE == "sigint-swallow":
        try:
            return real_run(args, **kw)
        except KeyboardInterrupt:
            sys.exit(3)
    if args and args[0] == "gh":
        if MODE == "gh-pager":
            env = dict(kw["env"])
            env.pop("GH_PAGER")
            kw["env"] = env
        elif MODE == "gh-argv":
            args = list(args) + ["--extra"]
        elif MODE == "gh-stdin":
            kw.pop("stdin", None)
            kw["input"] = b"x"
        elif MODE == "gh-fd3":
            kw["close_fds"] = False
        elif MODE == "gh-mask":
            kw["preexec_fn"] = lambda: signal.pthread_sigmask(signal.SIG_SETMASK, [])
        elif MODE == "gh-cwd":
            kw["cwd"] = "/"
        elif MODE == "leftover":
            subprocess.Popen(["gh", "sleepy"], env=kw["env"], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif MODE == "order" and "gh" in held:
            return held.pop("gh")
    if args and args[0] == "git" and MODE == "order" and "done" not in held:
        held["done"] = True
        env = dict(os.environ, GH_PROMPT_DISABLED="1", GH_PAGER="cat")
        held["gh"] = real_run(["gh", "repo", "view", "github.com/example/project", "--json",
                               "name,isPrivate,viewerPermission"], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, timeout=60, check=False)
    return real_run(args, **kw)


subprocess.run = patched
if MODE == "sleep":
    time.sleep(600)
if MODE == "sleep-unrecorded":
    # 記録しない孫(偽物でない)が、標準エラーのパイプを持ち続けたまま止まる。孫の pid を作業のフォルダに書く。
    child = subprocess.Popen(["/bin/sleep", "600"], stdin=subprocess.DEVNULL)
    with open("unrecorded.pid", "w") as stream:
        stream.write(str(child.pid))
    time.sleep(600)
if MODE == "sleep-child":
    # 標準エラーのパイプを持ち続ける孫(記録する偽物)を残したまま止まる。
    subprocess.Popen(["gh", "sleepy"], stdin=subprocess.DEVNULL)
    time.sleep(600)
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
except SystemExit as exc:
    code = exc.code
    if MODE == "exit":
        sys.exit((code or 0) + 1)
    if MODE == "stdout":
        sys.stdout.write("x")
    if MODE == "stderr":
        sys.stderr.write("x")
    if MODE == "signal":
        sys.stdout.flush()
        sys.stderr.flush()
        os.kill(os.getpid(), signal.SIGTERM)
    if MODE == "extra-file":
        with open("extra.txt", "w") as stream:
            stream.write("x")
    if MODE == "mode":
        os.chmod("o.json", 0o644)
    if MODE == "input":
        with open("input.txt", "r+") as stream:
            stream.write("I")
    raise
'''


class LiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = Path(tempfile.mkdtemp(prefix="r4j-selftest-"))
        try:
            cls.probe, cls.shim = checker.build_tools(cls.temp)
        except BaseException:
            shutil.rmtree(cls.temp)
            raise

    @classmethod
    def tearDownClass(cls):
        checker.restore_and_remove(cls.temp)

    def fixture(self, mode):
        path = self.temp / f"fixture-{mode}"
        if not path.exists():
            shutil.copy2(self.probe, path)
            code = PATCH.replace("@MODE@", repr(mode))
            # 写しのパスをコマンド行に残す(比較器が群を止めるときの目印。起動した実行物のパスで確かめるため)。
            head = [os.fsencode(sys.executable), b"-B", b"-c", code.encode(), os.fsencode(str(path)), LEGACY]
            (self.temp / f"fixture-{mode}.argv").write_bytes(b"\0".join(head) + b"\0")
        return path

    def context(self, mode):
        cases = Path(tempfile.mkdtemp(prefix="cases-", dir=self.temp))
        return checker.Context(this_python(), self.fixture(mode), self.probe, self.shim, cases)

    def test_identity_fixture_passes(self):
        body = checker.CHECK_BODY
        for case in (arg_error("control-args"), preflight("control-preflight"), snapshot("control-snapshot"),
                     checker.check_case("control-check", "checkbox", body, body.replace("- [ ] 変更する",
                                                                                     "- [x] 変更する")),
                     checker.check_case("control-check-stop", "checkbox", body, body + "x\n"),
                     checker.check_case("control-check-fifo", "snapshot-file", body, body,
                                        files={"p.json": {"kind": "fifo"}},
                                        argv=["check-checkboxes", "--snapshot", "p.json", "--body-file", "b.md",
                                              "--expect-body-sha256", checker.body_sha(body)]),
                     preflight("control-fd3", fd3=True, block=(signal.SIGUSR1,)),
                     preflight("control-shim", shim="fd=1,nth=1,action=short,bytes=3"),
                     checker.Case("control-help", "help", ["-h"], stdout="pty", pty_columns=60)):
            with self.subTest(case=case.id):
                self.assertEqual("", checker.run_case(self.context("none"), case))

    def test_snapshot_control_writes_the_expected_files(self):
        ctx = self.context("none")
        root = ctx.new_case_root()
        result = checker.run_side(ctx, root, snapshot("control-files"), "legacy")
        self.assertEqual(0, result.exit, result.stderr)
        self.assertEqual({"o.json", "b.md"}, set(result.created))
        mask = os.umask(0o022)
        os.umask(mask)
        self.assertEqual({0o600 & ~mask}, {result.created[name][1] for name in ("o.json", "b.md")})
        self.assertEqual(["git"] * 5 + ["gh"] * 3, [record["name"] for record in result.records])

    def expect_failure(self, mode, case, *words):
        ctx = self.context(mode)
        with self.assertRaises(checker.Failure) as caught:
            checker.run_case(ctx, case)
        message = str(caught.exception)
        for word in words:
            self.assertIn(word, message, message)

    def test_exit_code(self):
        self.expect_failure("exit", arg_error("bad-exit"), "終了値")

    def test_signal(self):
        self.expect_failure("signal", arg_error("bad-signal"), "終了値")

    def test_one_stdout_byte(self):
        self.expect_failure("stdout", preflight("bad-stdout"), "標準出力")

    def test_stderr_only(self):
        self.expect_failure("stderr", arg_error("bad-stderr"), "標準エラー")

    def test_file_mode(self):
        self.expect_failure("mode", snapshot("bad-mode"), "作ったファイル")

    def test_extra_file(self):
        self.expect_failure("extra-file", arg_error("bad-extra"), "作ったファイル")

    def test_input_rewritten(self):
        self.expect_failure("input", snapshot("bad-input"), "入力のファイルが変わった")

    def test_call_order(self):
        self.expect_failure("order", preflight("bad-order"), "1 回目の呼出し")

    def test_gh_argv(self):
        self.expect_failure("gh-argv", preflight("bad-argv"), "argv")

    def test_stdin(self):
        self.expect_failure("gh-stdin", preflight("bad-stdin"), "stdin")

    def test_child_environment(self):
        self.expect_failure("gh-pager", preflight("bad-env"), "env")

    def test_child_fd(self):
        self.expect_failure("gh-fd3", preflight("bad-fd3", fd3=True), "fds")

    def test_child_signal_mask(self):
        self.expect_failure("gh-mask", preflight("bad-mask", block=(signal.SIGUSR1,)), "blocked")

    def test_child_working_directory(self):
        self.expect_failure("gh-cwd", preflight("bad-cwd"), "cwd")

    def test_leftover_child(self):
        self.expect_failure("leftover", preflight("bad-leftover"), "残った")

    def test_timeout(self):
        # 終わらない偽の検査対象の側だけを流す(旧版の速さに依らない)。
        ctx = self.context("sleep")
        root = ctx.new_case_root()
        with self.assertRaises(checker.Failure) as caught:
            checker.run_side(ctx, root, arg_error("bad-timeout", timeout=3), "rust")
        self.assertIn("/Rust: 時間切れ", str(caught.exception))
        self.assertNotIn("止めても残った", str(caught.exception))

    def test_timeout_stops_children_holding_the_pipes(self):
        # 時間切れで、パイプを持ち続ける孫(記録した偽物)も止まり、群が残らない(パイプと疑似端末の両方)。
        for stdout in ("pipe", "pty"):
            with self.subTest(stdout=stdout):
                ctx = self.context("sleep-child")
                root = ctx.new_case_root()
                case = preflight(f"bad-timeout-child-{stdout}", timeout=3, stdout=stdout, pty_columns=80)
                with self.assertRaises(checker.Failure) as caught:
                    checker.run_side(ctx, root, case, "rust")
                self.assertIn("/Rust: 時間切れ", str(caught.exception))
                self.assertNotIn("止めても残った", str(caught.exception))
                records, _ = checker.load_records(root / "records")
                self.assertEqual(1, len(records))
                checker.support_proc.assert_absent_now(records[0]["pid"])

    def test_timeout_stops_the_whole_group(self):
        # 時間切れで、記録しない孫も群ごと止まる(疑似端末は support_proc.cleanup の groups、パイプは run_command)。
        for stdout in ("pipe", "pty"):
            with self.subTest(stdout=stdout):
                ctx = self.context("sleep-unrecorded")
                root = ctx.new_case_root()
                case = arg_error(f"bad-timeout-unrecorded-{stdout}", timeout=3, stdout=stdout, pty_columns=80)
                with self.assertRaises(checker.Failure) as caught:
                    checker.run_side(ctx, root, case, "rust")
                self.assertIn("/Rust: 時間切れ", str(caught.exception))
                self.assertNotIn("止めても残った", str(caught.exception))
                pid = int((root / "work" / "unrecorded.pid").read_text())
                checker.support_proc.assert_absent_now(pid)
                self.assertEqual([], checker.load_records(root / "records")[0])

    def test_shim_not_working_is_skipped_only_after_the_probe_says_so(self):
        # 試しの書込みで効かないと分かったときだけ、流す前に閉じた一覧の 3 の未実施にする。
        ctx = self.context("none")
        ctx.shim_works = False
        case = arg_error("shim-skip", shim="fd=2,nth=1,action=fail,errno=28")
        with self.assertRaises(checker.Skip) as caught:
            checker.run_case(ctx, case)
        self.assertEqual(checker.SKIP_NO_SHIM, str(caught.exception))
        self.assertFalse(any(ctx.temp.iterdir()))

    def test_shim_without_records_fails_even_on_mac(self):
        # 効くと分かった後(または試していないとき)に記録が 0 回なら、Mac でも不合格(未実施に逃がさない)。
        empty = self.empty_library()
        for mac in (False, True):
            with self.subTest(mac=mac), patch.object(checker, "MAC", mac):
                ctx = self.context("none")
                ctx.shim = empty
                ctx.shim_works = True
                with self.assertRaises(checker.Failure) as caught:
                    checker.run_case(ctx, arg_error(f"shim-empty-{mac}", shim="fd=2,nth=1,action=fail,errno=28"))
                self.assertIn("効かない", str(caught.exception))

    def test_probe_shim_decides_by_the_trial(self):
        ctx = self.context("none")
        line = checker.probe_shim(ctx)
        self.assertTrue(ctx.shim_works, line)
        self.assertIn("(効く)", line)
        empty = self.empty_library()
        with patch.object(checker, "MAC", False):
            ctx = self.context("none")
            ctx.shim = empty
            with self.assertRaises(checker.Failure):
                checker.probe_shim(ctx)
        with patch.object(checker, "MAC", True):
            ctx = self.context("none")
            ctx.shim = empty
            line = checker.probe_shim(ctx)
            self.assertFalse(ctx.shim_works)
            self.assertIn(checker.SKIP_NO_SHIM, line)

    def empty_library(self):
        path = self.temp / ("empty.dylib" if checker.MAC else "empty.so")
        if not path.exists():
            source = self.temp / "empty.c"
            source.write_text("int r4j_empty_library;\n")
            built = checker.compile_tool(self.temp, source, path.name, True)
            self.assertEqual(path, built)
        return path

    def test_unit_three_identity_passes(self):
        cases = {case.id: case for case in checker.all_cases()}
        for case_id in ("child-env-duplicate", "child-gh-not-executable", "origin-ssh-ok", "origin-git-fails-2",
                        "preflight-name-kelvin", "timeout-gh-sleep", "sigint-gh-long", "sigint-sigterm-gh"):
            # 入れ子の上限の件は、写しの段(runpy と差し替えの関数)だけ上限が浅くなるので、ここでは流さない。
            with self.subTest(case=case_id):
                checker.run_case(self.context("none"), cases[case_id])

    def test_unit_three_deviants_fail(self):
        cases = {case.id: case for case in checker.all_cases()}
        self.expect_failure("git-env", cases["child-fd3"], "env")
        self.expect_failure("limits-ignored", cases["timeout-gh-sleep"], "終了値")
        self.expect_failure("ssh-skipped", cases["origin-ssh-ok"], "呼出しの数")
        self.expect_failure("sigint-swallow", cases["sigint-gh-long"], "終了値")
        self.expect_failure("none", cases["timeout-limits-zero"], "終了値")

    def test_signal_without_the_record_fails(self):
        case = checker.Case("no-ssh", "sigint", checker.PREFLIGHT, signal_at=("ssh", signal.SIGINT),
                            fakes={"git": checker.git_origin(), "gh": checker.gh_permission()})
        self.expect_failure("none", case, "信号を送れなかった")

    PARENT_ONLY = (
        "import os, subprocess, sys\n"
        "stop = '停止'.encode()\n"
        "pid = os.fork()\n"
        "if pid == 0:\n"
        "    try:\n"
        "        os.write(2, stop + b' child\\n')\n"
        "        os._exit(0)\n"
        "    except OSError:\n"
        "        os._exit(1)\n"
        "_, status = os.waitpid(pid, 0)\n"
        "print('child-ok' if status == 0 else 'child-failed')\n"
        "try:\n"
        "    subprocess.run(['/nonexistent/r4j'])\n"
        "except FileNotFoundError:\n"
        "    print('spawn-FileNotFoundError')\n"
        "except subprocess.SubprocessError as exc:\n"
        "    print('spawn-' + type(exc).__name__)\n"
        "for _ in range(2):\n"
        "    try:\n"
        "        os.write(2, stop + b' parent\\n')\n"
        "        print('parent-ok')\n"
        "    except OSError as exc:\n"
        "        print('parent-errno-%d' % exc.errno)\n"
    )

    def test_parent_shim_fails_only_in_the_parent(self):
        # 子(fork と、旧版の subprocess が使う vfork の子)の書込みは失敗させない。親の最初の 1 回だけを失敗させる。
        ctx = self.context("none")
        root = ctx.new_case_root()
        case = checker.Case("pshim", "child", pshim=checker.STOP_PSHIM)
        checker.prepare(root, case, ctx)
        shutil.copy2(ctx.pshim, root / "ctl" / "pshim.so")
        launch = [str(ctx.probe), "launch", *checker.launch_args(case, root), "--", sys.executable, "-I", "-B", "-c",
                  self.PARENT_ONLY]
        done = checker.support_native.run_command(launch, cwd=root / "work", env=checker.child_env(root, case),
                                                  timeout=30)
        self.assertEqual(0, done.returncode, done.stderr)
        self.assertEqual(b"child-ok\nspawn-FileNotFoundError\nparent-errno-5\nparent-ok\n", done.stdout, done.stderr)
        self.assertEqual("停止 child\n停止 parent\n".encode(), done.stderr)
        log = (root / "ctl" / "pshim.log").read_bytes().split(b"\n")
        self.assertEqual(1, log.count(b"f"), log)

    def test_parent_shim_cases_compare_the_whole_chain(self):
        # 親だけの差し込みで、子の起動の失敗の後の「停止:」の書込みが失敗し、例外の連鎖が出る(旧版)。
        cases = {case.id: case for case in checker.all_cases()}
        ctx = self.context("none")
        result = checker.run_side(ctx, ctx.new_case_root(), cases["child-gh-missing-ptrace"], "legacy")
        text = ctx.norm.map(result.stderr)
        self.assertIn(b"FileNotFoundError: [Errno 2] No such file or directory: 'gh'", text)
        self.assertNotIn(b"SubprocessError", text)
        self.assertTrue(text.endswith(b"OSError: [Errno 5] Input/output error\n"), text)
        self.assertEqual((result.pshim_records or (0, 0))[1], 1)
        ptrace = [case_id for case_id in cases if case_id.endswith("-ptrace")]
        self.assertEqual(9, len(ptrace), ptrace)

    def test_fake_parent_shim_without_effect_fails(self):
        empty = self.empty_library()
        cases = {case.id: case for case in checker.all_cases()}
        for mac in (False, True):
            with self.subTest(mac=mac), patch.object(checker, "MAC", mac):
                ctx = self.context("none")
                ctx.pshim = empty
                ctx.pshim_works = True
                with self.assertRaises(checker.Failure) as caught:
                    checker.run_case(ctx, cases["child-gh-missing-ptrace"])
                self.assertIn("効かない", str(caught.exception))

    def test_parent_shim_not_working_is_skipped_only_after_the_probe_says_so(self):
        ctx = self.context("none")
        ctx.pshim_works = False
        cases = {case.id: case for case in checker.all_cases()}
        with self.assertRaises(checker.Skip) as caught:
            checker.run_case(ctx, cases["child-git-missing-ptrace"])
        self.assertEqual(checker.SKIP_NO_SHIM, str(caught.exception))

    def test_probe_parent_shim_decides_by_the_trial(self):
        ctx = self.context("none")
        line = checker.probe_parent_shim(ctx)
        self.assertTrue(ctx.pshim_works, line)
        self.assertIn("(効く)", line)
        empty = self.empty_library()
        with patch.object(checker, "MAC", False):
            ctx = self.context("none")
            ctx.pshim = empty
            with self.assertRaises(checker.Failure):
                checker.probe_parent_shim(ctx)
        with patch.object(checker, "MAC", True):
            ctx = self.context("none")
            ctx.pshim = empty
            line = checker.probe_parent_shim(ctx)
            self.assertFalse(ctx.pshim_works)
            self.assertIn(checker.SKIP_NO_SHIM, line)

    def test_running_child_is_false_once_the_child_has_exited(self):
        # 信号を送る前の確かめ: 終わった子(回収前)と、自分の子でない pid には送らない。
        self.assertFalse(checker.running_child(os.getpid()))
        proc = subprocess.Popen(["sleep", "5"], stdin=subprocess.DEVNULL)
        try:
            self.assertTrue(checker.running_child(proc.pid))
        finally:
            proc.kill()
        if hasattr(os, "waitid"):
            while os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOWAIT | os.WNOHANG) is None:
                time.sleep(0.01)
        else:
            # Mac(os.waitid が無い): 回収する前のゾンビになるのを待つ(ps の状態が Z)。
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                done = checker.support_native.run_command(["ps", "-o", "stat=", "-p", str(proc.pid)], cwd="/",
                                                          timeout=10)
                if done.stdout.strip().startswith(b"Z"):
                    break
                time.sleep(0.05)
        self.assertFalse(checker.running_child(proc.pid))
        proc.wait()
        self.assertFalse(checker.running_child(proc.pid))

    def test_probe_removes_the_working_directory(self):
        # --rmdir-cwd: 試す処理は、作業ディレクトリが消えた状態で始まる(getcwd が失敗する)。
        ctx = self.context("none")
        root = ctx.new_case_root()
        case = checker.Case("rmdir", "snapshot", rmdir_cwd=True)
        checker.prepare(root, case, ctx)
        launch = [str(ctx.probe), "launch", *checker.launch_args(case, root), "--", sys.executable, "-I", "-B", "-c",
                  "import os\ntry:\n    os.getcwd()\nexcept FileNotFoundError:\n    print('gone')\n"]
        done = checker.support_native.run_command(launch, cwd=root / "work", env=checker.child_env(root, case),
                                                  timeout=30)
        self.assertEqual((0, b"gone\n"), (done.returncode, done.stdout), done.stderr)
        self.assertFalse((root / "work").exists())

    def test_recorder_raises_its_file_size_limit_after_recording(self):
        # --rlimit-fsize は柔らかい上限だけを変える。記録の道具は、元の値を記録してから上げ、記録を書ける。
        ctx = self.context("none")
        root = ctx.new_case_root()
        case = checker.Case("fsize", "snapshot", rlimit_fsize=10,
                            fakes={"gh": {"responses": [checker.response(["x"], b"ok")]}})
        checker.prepare(root, case, ctx)
        launch = [str(ctx.probe), "launch", *checker.launch_args(case, root), "--", str(root / "bin" / "gh"), "x"]
        done = checker.support_native.run_command(launch, cwd=root / "work", env=checker.child_env(root, case),
                                                  timeout=30)
        self.assertEqual((0, b"ok"), (done.returncode, done.stdout), done.stderr)
        records, _ = checker.load_records(root / "records")
        self.assertEqual(10, records[0]["fsize"][0])

    def test_root_mark_in_arguments(self):
        cases = {case.id: case for case in checker.all_cases()}
        ctx = self.context("none")
        result = checker.run_side(ctx, ctx.new_case_root(), cases["snapshot-same-absolute"], "legacy")
        self.assertEqual(1, result.exit)
        self.assertEqual("停止: 本文と控えの出力先が同じ\n".encode(), result.stderr)
        self.assertEqual({}, result.created)

    def test_probe_passes_raw_environment_entries(self):
        ctx = self.context("none")
        root = ctx.new_case_root()
        case = checker.Case("raw", "child", rawenv=("A=1", "A=2", "=x", "noequals"),
                            fakes={"gh": {"responses": [checker.response(["x"], b"ok")]}})
        checker.prepare(root, case, ctx)
        launch = [str(ctx.probe), "launch", *checker.launch_args(case, root), "--", str(root / "bin" / "gh"), "x"]
        done = checker.support_native.run_command(launch, cwd=root / "work",
                                                  env=checker.child_env(root, case), timeout=30)
        self.assertEqual((0, b"ok"), (done.returncode, done.stdout), done.stderr)
        records, _ = checker.load_records(root / "records")
        env = [bytes.fromhex(item) for item in records[0]["env"]]
        self.assertEqual([b"A=1", b"A=2", b"=x", b"noequals"], env[-4:])

    def test_probe_sets_the_requested_state(self):
        ctx = self.context("none")
        root = ctx.new_case_root()
        case = checker.Case("probe", "args", fd3=True, block=(signal.SIGUSR1,), rlimit_fsize=4096,
                            signals={signal.SIGPIPE: "ignore"}, fakes={"gh": {"responses": [
                                checker.response(["x"], b"ok")]}})
        checker.prepare(root, case, ctx)
        launch = [str(ctx.probe), "launch", *checker.launch_args(case, root), "--", str(root / "bin" / "gh"), "x"]
        done = checker.support_native.run_command(launch, cwd=root / "work",
                                                  env=checker.child_env(root, case), timeout=30)
        self.assertEqual((0, b"ok"), (done.returncode, done.stdout), done.stderr)
        records, _ = checker.load_records(root / "records")
        record, _ = checker.normalize_record(records[0])
        self.assertEqual([0, 1, 2, 3], [fd["fd"] for fd in record["fds"]])
        self.assertEqual([signal.SIGUSR1], record["blocked"])
        self.assertIn(signal.SIGPIPE, record["ignored"])
        import resource
        hard = resource.getrlimit(resource.RLIMIT_FSIZE)[1]
        self.assertEqual([4096, -1 if hard == resource.RLIM_INFINITY else hard], record["fsize"])
        self.assertEqual([os.fsencode(str(root / "bin" / "gh")), b"x"], record["argv"])
        self.assertEqual(os.fsencode(os.path.realpath(root / "work")), record["cwd"])


def main():
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.testsRun == 0 or result.skipped or not result.wasSuccessful():
        print("R4J の比較器の自己検査: 不合格")
        return 1
    print(f"R4J の比較器の自己検査: 合格({result.testsRun} 件)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
