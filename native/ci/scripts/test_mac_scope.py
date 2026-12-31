"""配布しない PR で流す Mac の比較を選ぶ仕組み(#630)のテスト。ネットワークは使わない。"""

import collections
import contextlib
import copy
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import check_workflow
import mac_scope
import mac_scope_deps as deps
import mac_scope_form as form
import make_dist
import source_input_hash as source_hash


ROOT = source_hash.ROOT
TABLE = make_dist.read_json(ROOT / mac_scope.TABLE)
SCOPED = make_dist.read_json(ROOT / mac_scope.NATIVE)
KNOWN = deps.mac_operations(SCOPED)
COMPARISONS = {deps.comparison_of(operation) for operation in KNOWN}
R4E = "native/ci/check_r4e.py"
REPOSITORY = "owner/repository"


class Repository:
    """今の追跡ファイルを 1 つの commit に入れた、一時の git リポジトリ。変えた中身の commit を、作業ツリーを使わずに作る。"""

    def __init__(self):
        self.folder = tempfile.TemporaryDirectory(prefix="mac-scope-test-")
        self.root = Path(self.folder.name) / "repository"
        self.root.mkdir()
        self.git("init", "-q")
        self.files = {}
        names = [name for name in source_hash.git(ROOT, "ls-files", "-z").decode().split("\0") if name]
        names += [name for name in (mac_scope.TABLE, "native/ci/mac_scope.py", "native/ci/mac_scope_deps.py",
                                    "native/ci/mac_scope_form.py") if name not in names]
        for name in names:
            path = ROOT / name
            if name.startswith(("native/", "scripts/", ".github/")) and path.is_file() and not path.is_symlink():
                self.files[name] = path.read_bytes()
        self.files["plugins/dev-workflow/bin/x"] = b"x\n"
        # 旧版のテストが `diagnostic-*.py` の形で探すファイル。
        self.files["plugins/dev-workflow/skills/do-task/scripts/diagnostic-git.py"] = b"x = 1\n"
        self.files["README.md"] = b"readme\n"
        records = []
        for name, data in self.files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            records.append(name)
        self.git("add", "-f", "--pathspec-from-file=-", "--pathspec-file-nul", data="\0".join(records).encode())
        self.base = self.commit({})

    def git(self, *arguments, data=b"", index=None):
        environment = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
                       "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
        if index is not None:
            environment["GIT_INDEX_FILE"] = str(index)
        return subprocess.run([*source_hash.SAFE_GIT_PREFIX, *arguments], cwd=self.root, env=environment, input=data, check=True,
                              stdout=subprocess.PIPE, timeout=120).stdout.decode().strip()

    def commit(self, changes, base=None):
        """base(既定は最初の commit)のファイルを changes(パス → 中身。None は削除)に替えた commit。"""
        index = Path(self.folder.name) / "index"
        with contextlib.suppress(FileNotFoundError):
            index.unlink()
        base = base or getattr(self, "base", None)
        if base is None:
            tree = self.git("write-tree")
        else:
            self.git("read-tree", base, index=index)
            for name, data in changes.items():
                if data is None:
                    self.git("update-index", "--force-remove", "--", name, index=index)
                else:
                    blob = self.git("hash-object", "-w", "--stdin", data=data)
                    self.git("update-index", "--add", "--cacheinfo", f"100644,{blob},{name}", index=index)
            tree = self.git("write-tree", index=index)
        return self.git("commit-tree", tree, *(["-p", base] if base else []), "-m", "t")

    def text(self, name):
        return self.files[name].decode("utf-8")

    def edited(self, name, *pairs):
        text = self.text(name)
        for old, new in pairs:
            if text.count(old) < 1:
                raise AssertionError(f"{name} に {old!r} がありません")
            text = text.replace(old, new, 1)
        return {name: text.encode()}


REPO = None


def setUpModule():
    global REPO
    REPO = Repository()


def tearDownModule():
    REPO.folder.cleanup()


def table_bytes(change):
    table = copy.deepcopy(TABLE)
    change(table)
    return {mac_scope.TABLE: mac_scope.rendered(table).encode()}


def fake_plan(*comparisons):
    return mac_scope.Plan("0" * 40, [], {name: ["x"] for name in comparisons})


class PlanCase(unittest.TestCase):
    def decide(self, changes, base_changes=None):
        base = REPO.commit(base_changes) if base_changes else REPO.base
        return mac_scope.decide(REPO.root, base, REPO.commit(changes, base))

    def assert_full(self, plan, reason):
        self.assertTrue(plan.full, plan.comparisons)
        self.assertTrue(any(reason in item for item in plan.full), plan.full)
        outputs = mac_scope.outputs_for(plan, SCOPED)
        self.assertEqual(set(outputs["operations"]), KNOWN)
        self.assertEqual(set(outputs["jobs"]), set(mac_scope.scoped_jobs(SCOPED)))

    def assert_chosen(self, plan, *comparisons):
        self.assertEqual(plan.full, [])
        self.assertEqual(set(plan.comparisons), set(comparisons))


class PlanTests(PlanCase):
    """設計の 1 節: 流す範囲。"""

    def test_a_comparison_file_runs_only_that_comparison(self):
        plan = self.decide(REPO.edited(R4E, ("\n", "\n# x\n")))
        self.assert_chosen(plan, "r4e")
        outputs = mac_scope.outputs_for(plan, SCOPED)
        self.assertEqual(outputs["operations"], ["r4e", "r4e-universal"])
        self.assertEqual(outputs["base"], REPO.base)
        self.assertFalse({"mac-tools", "distribution"} & set(outputs["jobs"]))
        self.assertTrue(outputs["jobs"])

    def test_documents_run_nothing_on_the_mac(self):
        plan = self.decide({"README.md": b"changed\n"})
        self.assert_chosen(plan)
        self.assertEqual({key: value for key, value in mac_scope.outputs_for(plan, SCOPED).items() if key != "base"},
                         {"operations": [], "jobs": []})

    def test_distributed_and_fixed_files_run_everything(self):
        for name in ("plugins/dev-workflow/bin/x", "plugins/new", ".claude-plugin/marketplace.json", "setup.sh", "native/Cargo.lock",
                     "native/crates/cli/Cargo.toml", "native/rust-toolchain.toml", "native/.cargo/config.toml", "requirements-dev.txt",
                     "native/crates/core/src/budget.rs", "scripts/validate.py", "native/ci/mac_tools.py"):
            with self.subTest(name=name):
                self.assert_full(self.decide({name: b"changed\n"}), name)
        self.assert_full(self.decide({"plugins/dev-workflow/bin/x": None}), "plugins/dev-workflow/bin/x")

    def test_the_mechanism_itself_runs_everything(self):
        for name in ("mac_scope.py", "mac_scope_deps.py", "mac_scope_form.py", "mac_scope_new.py"):
            with self.subTest(name=name):
                self.assert_full(self.decide({"native/ci/" + name: b"broken ("}), name)

    def test_a_file_without_a_row_runs_everything(self):
        self.assert_full(self.decide({"native/ci/brand_new.py": b"x = 1\n"}), "表に行が無い: native/ci/brand_new.py")
        # 流す比較が空の行は、名前が完全に同じときだけ当たる。
        self.assertEqual(TABLE["rows"]["README.md"]["run"], [])
        self.assert_full(self.decide({"README.md.bak": b"x\n"}), "表に行が無い")
        self.assert_chosen(self.decide({"docs/brand_new.md": b"x\n"}))

    def test_renames_count_both_names(self):
        moved = {R4E: None, "native/ci/check_r4g_moved.py": REPO.files[R4E]}
        base, head = REPO.base, REPO.commit(moved)
        self.assertEqual(set(mac_scope.changed_files(REPO.root, base, head)),
                         {(R4E, True, False), ("native/ci/check_r4g_moved.py", False, True)})

    def test_main_without_the_table_runs_everything(self):
        base = REPO.commit({mac_scope.TABLE: None})
        plan = mac_scope.decide(REPO.root, base, REPO.commit({mac_scope.TABLE: REPO.files[mac_scope.TABLE]}, base))
        self.assert_full(plan, "main に表が無い")

    def test_shared_parts_list_the_comparisons_that_do_not_run(self):
        name = "native/crates/platform/src/environment_guard.rs"
        plan = self.decide(REPO.edited(name, ("\n", "\n// x\n")))
        self.assert_chosen(plan, *TABLE["rows"][name]["run"])
        self.assertEqual(plan.unmatched_uses, [(name, TABLE["rows"][name]["not_run"])])
        summary = mac_scope.plan_summary(plan, mac_scope.outputs_for(plan, SCOPED), SCOPED, "1" * 40)
        self.assertIn("見落としうる所", summary)
        self.assertIn("&#95;".join(["environment", "guard.rs"]), summary)

    def test_events_that_are_not_a_plain_pull_request_run_everything(self):
        def event(ref="main", repository=REPOSITORY):
            path = Path(REPO.folder.name) / "event.json"
            head = {"repo": {"full_name": repository} if repository else None}
            path.write_text(json.dumps({"pull_request": {"base": {"ref": ref, "sha": "f" * 40}, "head": head}}))
            return {"GITHUB_EVENT_NAME": "pull_request", "GITHUB_REPOSITORY": REPOSITORY, "GITHUB_EVENT_PATH": str(path)}

        for environment, reason in ((lambda: {"GITHUB_EVENT_NAME": "push"}, "push"),
                                    (lambda: {"GITHUB_EVENT_NAME": "workflow_dispatch"}, "workflow_dispatch"), (dict, "不明"),
                                    (lambda: event(ref="other"), "main でない"), (lambda: event(repository="fork/x"), "別のリポジトリ"),
                                    (lambda: event(repository=None), "別のリポジトリ")):
            with self.subTest(reason=reason), mock.patch.object(mac_scope, "fetch_main") as fetch:
                self.assert_full(mac_scope.decide_in_actions(REPO.root, environment()), reason)
                fetch.assert_not_called()
        with mock.patch.object(mac_scope, "fetch_main", return_value=None):
            self.assert_full(mac_scope.decide_in_actions(REPO.root, event()), "main を取れない")
        # 比べるのは取ってきた main で、出来事の記録の base.sha ではない。
        with mock.patch.object(mac_scope, "fetch_main", return_value=REPO.base), mock.patch.object(mac_scope, "decide") as decide:
            mac_scope.decide_in_actions(REPO.root, event())
        self.assertEqual(decide.call_args.args[1], REPO.base)

    def test_the_main_branch_is_fetched_without_credentials_and_retried(self):
        calls = []

        def fetch(command, **options):
            calls.append((command, options))
            if len(calls) < 3:
                return subprocess.CompletedProcess(command, 1)
            address = command.index(f"https://github.com/{REPOSITORY}")
            return subprocess.run([*command[:address], str(REPO.root), REPO.base], **options)

        self.assertEqual(mac_scope.fetch_main(REPO.root, REPOSITORY, fetch), REPO.base)
        self.assertEqual(len(calls), 3)
        command, options = calls[0]
        self.assertEqual(command[-3:], ["--depth=1", f"https://github.com/{REPOSITORY}", "refs/heads/main"])
        self.assertIn("credential.helper=", command)
        self.assertEqual(options["env"]["GIT_TERMINAL_PROMPT"], "0")
        failed = mock.Mock(return_value=subprocess.CompletedProcess([], 1))
        self.assertIsNone(mac_scope.fetch_main(REPO.root, REPOSITORY, failed))
        self.assertEqual(failed.call_count, 3)
        slow = mock.Mock(side_effect=subprocess.TimeoutExpired("git", 1))
        self.assertIsNone(mac_scope.fetch_main(REPO.root, REPOSITORY, slow))
        # 3 回とも詰まっても、policy の上限までに「全部」を出せる。
        self.assertLessEqual(sum(call.kwargs["timeout"] for call in slow.call_args_list), SCOPED["jobs"]["policy"]["timeout-minutes"] * 60 / 5)
        for name in (None, "", "x", "a/b/c", "a b/c", "a/b?x=y"):
            unused = mock.Mock()
            self.assertIsNone(mac_scope.fetch_main(REPO.root, name, unused))
            unused.assert_not_called()

    def run_plan(self, *arguments, environment=None):
        folder = Path(tempfile.mkdtemp(dir=REPO.folder.name))
        environment = {"GITHUB_OUTPUT": str(folder / "output"), "GITHUB_STEP_SUMMARY": str(folder / "summary"), **(environment or {})}
        with mock.patch.dict(os.environ, environment), contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()) as errors, \
                mock.patch.object(sys, "argv", ["mac_scope.py", "--root", str(REPO.root), "plan", *arguments]):
            code = mac_scope.main()
        read = lambda name: (folder / name).read_text(encoding="utf-8") if (folder / name).exists() else ""
        return code, dict(line.split("=", 1) for line in read("output").splitlines()), read("summary"), errors.getvalue()

    def test_any_failure_runs_everything_and_says_why(self):
        self.addCleanup(REPO.git, "checkout", "-q", "--detach", REPO.base)
        REPO.git("checkout", "-q", "--detach", REPO.base)
        environment = {"GITHUB_ACTIONS": "true", "GITHUB_EVENT_NAME": "pull_request", "GITHUB_REPOSITORY": REPOSITORY,
                       "GITHUB_EVENT_PATH": "/nonexistent"}
        code, outputs, summary, _ = self.run_plan(environment=environment)
        self.assertEqual(code, 0)
        self.assertEqual(set(json.loads(outputs["operations"])), KNOWN)
        self.assertIn("計画の途中で失敗した: FileNotFoundError", summary)
        self.assertIn("**全部**", summary)
        for broken in (RuntimeError("x"), RecursionError("y"), subprocess.CalledProcessError(1, "git"), SyntaxError("z")):
            with self.subTest(error=broken), mock.patch.object(mac_scope, "decide_in_actions", side_effect=broken):
                code, outputs, summary, _ = self.run_plan(environment=environment)
                self.assertEqual((code, set(json.loads(outputs["operations"]))), (0, KNOWN))

    def test_commits_can_be_given_only_outside_actions(self):
        head = REPO.commit(REPO.edited(R4E, ("\n", "\n# x\n")))
        with mock.patch.dict(os.environ):
            os.environ.pop("GITHUB_ACTIONS", None)
            code, outputs, summary, _ = self.run_plan("--base", REPO.base, "--head", head)
            self.assertEqual((code, json.loads(outputs["operations"]), outputs["base"]), (0, ["r4e", "r4e-universal"], REPO.base))
            for text in ("**一部**", REPO.base, head, "流さない比較", "r4e"):
                self.assertIn(text, summary)
            self.assertEqual(self.run_plan("--base", REPO.base)[0], 1)
        for arguments in (("--base", REPO.base, "--head", head), ("--table", "x")):
            code, outputs, _, errors = self.run_plan(*arguments, environment={"GITHUB_ACTIONS": "true"})
            self.assertEqual((code, outputs), (1, {}))
            self.assertIn("GitHub Actions では使えません", errors)

    def test_an_older_pull_request_can_be_measured_with_the_current_table(self):
        path = Path(REPO.folder.name) / "table.json"
        path.write_bytes(REPO.files[mac_scope.TABLE])
        base = REPO.commit({mac_scope.TABLE: None})
        head = REPO.commit(REPO.edited(R4E, ("\n", "\n# x\n")), base)
        plan = mac_scope.decide(REPO.root, base, head, table=make_dist.read_json(path))
        self.assert_chosen(plan, "r4e")

    def test_names_are_harmless_in_the_summary(self):
        text = mac_scope.shown("a`|<b>\n[x](y)\x1b*_#@z")
        self.assertFalse(set("`|<>\n[]()\x1b*_@") & set(text))
        plan = mac_scope.Plan("", ["表に行が無い: evil\n- 結果: **一部**"])
        summary = mac_scope.plan_summary(plan, mac_scope.outputs_for(plan, SCOPED), SCOPED, "1" * 40)
        self.assertEqual(summary.count("\n- 結果:"), 1)

    def test_a_comparison_missing_from_the_workflow_is_never_ignored(self):
        with self.assertRaisesRegex(ValueError, "r4z"):
            mac_scope.outputs_for(fake_plan("r4z"), SCOPED)

    def test_choosing_every_comparison_is_the_same_as_everything(self):
        name = "native/ci/check_r4e.py"
        change = table_bytes(lambda table: table["rows"].update({name: {"run": sorted(COMPARISONS)}}))
        self.assert_full(self.decide({**change, **REPO.edited(name, ("\n", "\n# x\n"))}), "全部の比較を選んだ")


class OperationTests(unittest.TestCase):
    """名前の展開。"""

    def test_the_full_plan_has_every_mac_operation(self):
        outputs = mac_scope.outputs_for(mac_scope.Plan("", ["x"]), SCOPED)
        found = {form.step_operation(step) for job in SCOPED["jobs"].values() if any(form.is_mac(row) for row in form.rows_of(job) or [])
                 or str(job.get("runs-on")).startswith("macos") for step in form.job_steps(job)}
        always = {"prepare", "build-only", "quality", "build-probe", "combine", "mac-tools", None}
        self.assertEqual(set(outputs["operations"]), found - always)
        self.assertEqual(len(outputs["operations"]), len(set(outputs["operations"])))

    def test_a_comparison_runs_both_operations_on_both_machines(self):
        for comparison in sorted(COMPARISONS):
            with self.subTest(comparison=comparison):
                outputs = mac_scope.outputs_for(fake_plan(comparison), SCOPED)
                self.assertEqual(set(outputs["operations"]), {comparison, comparison + "-universal"} & KNOWN)
                machines = collections.defaultdict(set)
                for name in outputs["jobs"]:
                    job = SCOPED["jobs"][name]
                    for step in form.job_steps(job):
                        if form.step_operation(step) in outputs["operations"]:
                            machines[form.step_operation(step)] |= {row["runner"] for row in form.rows_of(job) or [{"runner": job["runs-on"]}]}
                self.assertEqual(set(machines), set(outputs["operations"]))
                for operation, runners in machines.items():
                    self.assertEqual({runner.startswith("macos-15-intel") for runner in runners}, {True, False}, operation)

    def test_names_are_not_matched_by_prefix(self):
        self.assertEqual(mac_scope.outputs_for(fake_plan("r4d2"), SCOPED)["operations"], ["r4d2"])
        self.assertEqual(mac_scope.outputs_for(fake_plan("implement-guard"), SCOPED)["operations"],
                         ["implement-guard", "implement-guard-universal"])


class TableChangeTests(PlanCase):
    """表の行の変更の当て方。"""

    def test_a_pull_request_cannot_drop_its_own_comparison(self):
        def drop(table):
            table["rows"]["native/ci/check_r4e"] = {"run": ["r4u"]}
        plan = self.decide({**table_bytes(drop), **REPO.edited(R4E, ("\n", "\n# x\n"))})
        self.assert_chosen(plan, "r4e", "r4u")
        # 行だけを変えても、新旧の比較を流す。
        self.assert_chosen(self.decide(table_bytes(drop)), "r4e", "r4u")
        self.assert_chosen(self.decide(table_bytes(lambda table: table["rows"].pop("native/ci/check_r4e"))), "r4e")

    def test_a_new_file_uses_the_new_row(self):
        plan = self.decide({**table_bytes(lambda table: table["rows"].update({"native/ci/brand_new.py": {"run": ["r4j"]}})),
                            "native/ci/brand_new.py": b"x = 1\n"})
        self.assert_chosen(plan, "r4j")

    def test_a_removed_file_uses_the_old_row(self):
        self.assertEqual(TABLE["rows"]["scripts/test_issue_body.py"]["run"], ["r4j"])
        plan = self.decide({**table_bytes(lambda table: table["rows"].pop("scripts/test_issue_body.py")), "scripts/test_issue_body.py": None})
        self.assertIn("r4j", plan.comparisons)
        self.assertEqual(plan.full, [])

    def test_rows_for_everything_and_other_fields_run_everything(self):
        for label, change in {
            "exceptions": lambda table: table["exceptions"].update({"LICENSE": "x"}),
            "all removed": lambda table: table["rows"].pop("native/Cargo.lock"),
            "all lowered": lambda table: table["rows"].update({"native/Cargo.lock": {"run": ["r4e"]}}),
            "all added": lambda table: table["rows"].update({R4E: "all"}),
        }.items():
            with self.subTest(change=label):
                self.assert_full(self.decide(table_bytes(change)), "表の")

    def test_only_not_run_is_not_counted(self):
        def change(table):
            row = next(row for row in table["rows"].values() if row != "all" and row.get("not_run"))
            row["not_run"].pop()
        self.assert_chosen(self.decide(table_bytes(change)))

    def test_a_broken_table_runs_everything(self):
        self.assert_full(self.decide(table_bytes(lambda table: table["rows"].update({"": {"run": []}}))), "表の形")
        with self.assertRaises(ValueError):
            self.decide({mac_scope.TABLE: b'{"rows": {}, "rows": {}, "exceptions": {}}'})


class ContentTests(PlanCase):
    """中身の差で決める 5 つのファイル。"""

    def build(self, *pairs):
        return self.decide(REPO.edited(mac_scope.BUILD, *pairs))

    def test_functions_of_one_comparison(self):
        self.assert_chosen(self.build(("def r4a_rest_build(name, downloads, work):", "def r4a_rest_build(name, downloads, work, extra=None):")), "r4a-rest")

    def test_shared_and_unassigned_parts_run_everything(self):
        text = REPO.text(mac_scope.BUILD)
        for name in ("package", "combine", "prepare"):
            with self.subTest(name=name):
                head = re.search(rf"^def {name}\((.*)\):", text, re.M)[0]
                self.assert_full(self.build((head, head + "\n    unused = 1")), name)
        self.assert_full(self.build(("def workspace(", "def workspace_changed(")), "workspace")
        self.assert_full(self.decide({mac_scope.BUILD: (text + "\n\ndef nobody_uses_this():\n    return 1\n").encode()}),
                         "nobody_uses_this")

    def test_parts_that_always_run_are_not_counted(self):
        head = re.search(r"^def quality\((.*)\):", REPO.text(mac_scope.BUILD), re.M)[0]
        self.assert_chosen(self.build((head, head + "\n    unused = 1")))

    def test_the_branch_that_no_workflow_runs_is_not_counted(self):
        text = REPO.text(mac_scope.BUILD)
        line = '            if args.command == "build":\n'
        self.assertIn(line, text)
        self.assertNotIn("build", mac_scope.Operations([SCOPED], [KNOWN], COMPARISONS))
        self.assert_chosen(self.build((line, line + "                unused = 1\n")))

    def test_names_borrowed_by_a_comparison_checker(self):
        line = re.search(r"^R4Q_STDLIB_SHA256 = .*$", REPO.text(mac_scope.BUILD), re.M)[0]
        plan = self.build((line, "R4Q_STDLIB_SHA256 = {\n    'x': 1,"))
        self.assertEqual(plan.full, [])
        self.assertIn("r4q", plan.comparisons)
        names = deps.Dependencies(deps.Tree.from_commit(REPO.root, REPO.base)).borrowed_by("build")
        self.assertIn("R4Q_LEGACY_PYTHON", names["r4q"])
        self.assertIn("r4n", names)
        # 比較器だけが build.<名前> の形で使う値も、その値を使う比較が流れる。
        plan = self.build(('R4Q_LEGACY_PYTHON = "3.10.11"', 'R4Q_LEGACY_PYTHON = "3.10.12"'))
        self.assertEqual(plan.full, [])
        self.assertEqual(set(plan.comparisons), {name for name, used in names.items() if "R4Q_LEGACY_PYTHON" in used} | {"r4q"})
        self.assertLess(set(plan.comparisons), COMPARISONS)

    def test_adding_names_and_imports_is_not_counted_but_removing_is(self):
        text = REPO.text(mac_scope.BUILD)
        line = re.search(r"^import shutil$", text, re.M)[0]
        self.assert_chosen(self.build((line, line + "\nimport calendar")))
        self.assert_full(self.build((line + "\n", "")), "トップの文が消えたか変わった")
        start = "\nEXAMPLES = ("
        self.assert_chosen(self.build((start, start + '"brand-new", ')))
        self.assert_full(self.build((start + '"r4b_contract", ', start)), "EXAMPLES")

    def test_other_statements_added_to_the_top_run_everything(self):
        """名前の定義でない文は、足しただけでも、今ある処理を変えうる。"""
        additions = {
            "分岐の中の書き換え": 'if sys.platform == "darwin":\n    s3d_ci.compare = lambda *a, **k: None\n',
            "分岐の中の定義し直し": "if True:\n    def r4e_build(*a, **k):\n        return None\n",
            "呼び出し": 'os.environ.update(R4E_SKIP="1")\n',
            "今ある名前を隠す import": "from os import getcwd as main\n",
            "組み込みの名前を隠す import": "from os import getcwd as print\n",
            "全部の import": "from os.path import *\n",
            "名前の一覧でない足し算": "R4E_NEW += (1,)\n",
            "字面でない足し算": "EXAMPLES += tuple(sys.argv)\n",
            "消す文": "del main\n",
            "添字への代入": 'os.environ["A"] = "1"\n',
            "属性への代入": "subprocess.run = None\n",
            "型を書いた属性への代入": "sys.path: list = []\n",
            "右辺の呼び出し": 'MARK = os.environ.update(R4E_SKIP="1")\n',
            "既定値の呼び出し": 'def mark(x=os.environ.update(A="1")):\n    pass\n',
            "式の中の代入": "MARK = (main := None)\n",
            "既定値の中の代入": "def mark(x=(main := None)):\n    pass\n",
            "飾り": "@print\ndef mark():\n    pass\n",
            "クラスの本体": 'class Mark:\n    os.environ["A"] = "1"\n',
        }
        for path in (mac_scope.BUILD, mac_scope.CHECK_WORKFLOW):
            end = '\nif __name__ == "__main__":\n'
            self.assertIn(end, REPO.text(path))
            for label, text in additions.items():
                with self.subTest(path=path, change=label):
                    self.assert_full(self.decide(REPO.edited(path, (end, "\n" + text + end))), "ほかの物を変えうる文の違い")
        # 名前を決めるだけの定義は、check_workflow.py では、比較が使わなければ数えない。
        self.assert_chosen(self.decide(REPO.edited(mac_scope.CHECK_WORKFLOW, (
            end, '\nMARK = re.compile("x")\nPAIR, OTHER = {"a"}, set()\n\n\ndef mark(x=1):\n    return print(x)\n' + end))))
        self.assert_chosen(self.build((end, '\nEXAMPLES += ("brand_new_contract",)\n' + end)))

    def test_the_signature_of_main(self):
        for change in ("@staticmethod\ndef main():", "def main(more=None):"):
            with self.subTest(change=change):
                self.assert_full(self.build(("\ndef main():", "\n" + change)), "main")

    def test_the_rest_of_main(self):
        text = REPO.text(mac_scope.BUILD)
        line = re.search(r"^    args = parser\.parse_args\(\)$", text, re.M)[0]
        self.assert_chosen(self.build((line, line + "\n    added = 1")))
        self.assert_full(self.build((line, "    args = parser.parse_args(None)")), "main から消えたか変わった")

    def branch(self, operation):
        """main の、1 つの操作の分岐の、最初の行。"""
        text = REPO.text(mac_scope.BUILD)
        return re.search(rf'^        (?:el)?if args\.command == "{operation}":\n( +).*\n', text, re.M)

    def test_a_branch_of_main_belongs_to_its_operation(self):
        for operation in ("r4e", "r4e-universal", "r4q", "review-agent"):
            line = self.branch(operation)
            with self.subTest(operation=operation):
                self.assert_chosen(self.build((line[0], line[0] + line[1] + "unused = 1\n")), deps.comparison_of(operation))
                self.assert_chosen(self.build((line[0], line[0].replace(f'"{operation}":', f'"{operation}" and True:'))), deps.comparison_of(operation))

    def test_what_mac_tools_reaches_belongs_to_the_comparisons_that_receive_the_tools(self):
        line = self.branch("mac-tools")
        entry = re.search(r"(\w+)\(", line[0].splitlines()[1])[1]
        head = re.search(rf"^def {entry}\((.*)\):", REPO.text(mac_scope.BUILD), re.M)[0]
        for old, new in ((line[0], line[0] + line[1] + "unused = 1\n"), (head, head + "\n    unused = 1")):
            with self.subTest(old=old):
                self.assert_chosen(self.build((old, new)), *mac_scope.tool_comparisons(SCOPED))

    def test_check_workflow_counts_only_the_names_used_by_comparisons(self):
        text = REPO.text(mac_scope.CHECK_WORKFLOW)
        head = re.search(r"^def r4v_parts\((.*)\):", text, re.M)[0]
        plan = self.decide(REPO.edited(mac_scope.CHECK_WORKFLOW, (head, head + "\n    unused = 1")))
        self.assertEqual(plan.full, [])
        self.assertIn("r4v", plan.comparisons)
        self.assertNotIn("r4e", plan.comparisons)
        line = re.search(r"^R4X4_TIMEOUTS = \{", text, re.M)[0]
        self.assert_chosen(self.decide(REPO.edited(mac_scope.CHECK_WORKFLOW, (line, line + '"x": 1, '))), "review-agent")
        line = re.search(r"^MAC_BUNDLES = \{", text, re.M)[0]
        self.assert_chosen(self.decide(REPO.edited(mac_scope.CHECK_WORKFLOW, (line, line + '"x": 1, '))))

    def workflow(self, change):
        document = copy.deepcopy(form.remove_scope(SCOPED))
        change(document["jobs"], document)
        return self.decide({mac_scope.NATIVE: json.dumps(form.add_scope(document), ensure_ascii=False).encode()})

    def test_native_yml_is_compared_by_operation(self):
        def bundle_of(jobs, operation):
            return next((job, step) for job in jobs.values() for step in form.bundled(job) if form.step_operation(step) == operation)

        self.assert_chosen(self.workflow(lambda jobs, _: None))
        self.assert_chosen(self.workflow(lambda jobs, _: bundle_of(jobs, "r4e")[1].update(run=bundle_of(jobs, "r4e")[1]["run"] + " ")), "r4e")
        # Linux だけのジョブは毎回流れるので数えない。
        self.assert_chosen(self.workflow(lambda jobs, _: jobs["r4e"].update({"timeout-minutes": 11})))
        self.assert_chosen(self.workflow(lambda jobs, _: jobs["quality"].update({"timeout-minutes": 11})))
        # 1 つのジョブに、Linux と Mac の行がある比較。
        self.assert_chosen(self.workflow(lambda jobs, _: jobs["s3d"].update({"timeout-minutes": 11})), "s3d")
        self.assert_chosen(self.workflow(lambda jobs, _: jobs["r4v-universal"]["strategy"]["matrix"]["include"].pop()), "r4v")
        # まとめ方だけを変えて、流し方が同じなら数えない。
        def swap(jobs, _):
            job = next(job for job in jobs.values() if len(form.bundled(job)) > 1)
            job["steps"][-1], job["steps"][-2] = job["steps"][-2], job["steps"][-1]
        self.assert_chosen(self.workflow(swap))
        plan = self.workflow(lambda jobs, _: jobs["mac-tools"].update({"timeout-minutes": 11}))
        self.assertEqual(plan.full, [])
        self.assertEqual(set(plan.comparisons), mac_scope.tool_comparisons(SCOPED))
        self.assertLessEqual({"s3d", "r4c", "r4d3b", "r4d4", "r4d5", "r4v", "r4m"}, set(plan.comparisons))
        for name in ("policy", "build", "combine", "distribution"):
            with self.subTest(name=name):
                self.assert_full(self.workflow(lambda jobs, _: jobs[name].update({"timeout-minutes": 11})), name)
        self.assert_full(self.workflow(lambda _, document: document.update(env={"X": "1"})), "env")
        # distribution の needs は、ジョブを足すと増えるので数えない。
        self.assert_chosen(self.workflow(lambda jobs, _: jobs["distribution"]["needs"].pop()))

    def test_library_roots_count_only_more_than_added_modules(self):
        for name in mac_scope.LIBRARIES:
            text = REPO.text(name)
            line = re.search(r"^(?:pub )?mod \w+;$", text, re.M)[0]
            with self.subTest(name=name):
                self.assert_chosen(self.decide(REPO.edited(name, (line, line + "\n#[cfg(unix)]\npub mod brand_new;\n// 注釈"))))
                self.assert_full(self.decide(REPO.edited(name, (line, line + "\npub fn brand_new() {}"))), name)
                self.assert_full(self.decide(REPO.edited(name, (line, ""))), name)


class CheckTests(unittest.TestCase):
    """設計の 3 節: 表とコードの食い違い。"""

    @classmethod
    def setUpClass(cls):
        cls.tree = deps.Tree.from_commit(REPO.root, REPO.base)
        # 一時のリポジトリに無いパスの行(文書・依存の一覧など)は、当たるファイルが無いので外す。
        cls.table = copy.deepcopy(TABLE)
        for prefix in list(cls.table["rows"]):
            if not any(name.startswith(prefix) for name in cls.tree.files):
                del cls.table["rows"][prefix]
        cls.dependencies = deps.Dependencies(cls.tree)

    def with_files(self, changes):
        files = {**{name: None for name in self.tree.files}, **changes}
        return deps.Tree([name for name, data in files.items() if data is not False],
                         lambda name: changes[name] if name in changes else REPO.files[name])

    def problems(self, change=None, files=None):
        table = copy.deepcopy(self.table)
        if change:
            change(table)
        if files is None:
            return mac_scope.check_table(self.tree, table, self.dependencies)[0]
        tree = self.with_files(files)
        return mac_scope.check_table(tree, table, deps.Dependencies(tree))[0]

    def assert_problem(self, text, change=None, files=None):
        problems = self.problems(change, files)
        self.assertTrue(any(text in problem for problem in problems), problems)

    def test_the_table_matches_the_code(self):
        self.assertEqual(self.problems(), [])
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(mac_scope.run_check(ROOT, False), 0, errors.getvalue())
        self.assertEqual(set(self.dependencies.uses), COMPARISONS)
        self.assertEqual(mac_scope.rendered(TABLE), (ROOT / mac_scope.TABLE).read_text(encoding="utf-8"))

    def test_the_form_of_the_table(self):
        cases = {
            "知らない比較": lambda rows: rows.update({R4E: {"run": ["r4e", "r4z"]}}),
            "run と not_run の両方": lambda rows: rows.update({R4E: {"run": ["r4e"], "not_run": ["r4e"]}}),
            "名前の一覧": lambda rows: rows.update({R4E: {"run": "r4e"}}),
            "フォルダは docs/ だけ": lambda rows: rows.update({"native/ci/": {"run": []}}),
            "当たらない行": lambda rows: rows.update({"native/ci/no_such_file.py": {"run": ["r4e"]}}),
        }
        for text, change in cases.items():
            with self.subTest(problem=text):
                self.assert_problem(text, lambda table: change(table["rows"]))
        self.assert_problem("理由を書いてください", lambda table: table["exceptions"].update({"README.md": " "}))
        self.assert_problem("追跡ファイルにありません", lambda table: table["exceptions"].update({"no-such": "x"}))
        self.assert_problem("2 つの object", lambda table: table.update(more={}))
        with self.assertRaises(ValueError):
            json.loads('{"a": 1, "a": 2}', object_pairs_hook=mac_scope.no_duplicates)

    def test_a_file_without_a_row(self):
        self.assert_problem("README.md: 表に当たる行がありません", lambda table: table["rows"].pop("README.md"))

    def test_a_comparison_in_no_row(self):
        def change(table):
            for row in table["rows"].values():
                if row != "all" and "r4u" in row["run"]:
                    row["run"] = [name for name in row["run"] if name != "r4u"] or ["r4e"]
        self.assert_problem("r4u: どの行の run にもありません", change)

    def test_the_rows_of_the_entry_files(self):
        for prefix, comparison in (("native/ci/check_r4e", "r4e"), ("native/ci/test_implement_agent", "implement-agent"),
                                   ("native/crates/cli/examples/r4g_contract.rs", "r4g"), ("native/crates/cli/tests/check_links.rs", "r4u")):
            with self.subTest(prefix=prefix):
                self.assertEqual(self.table["rows"][prefix]["run"], [comparison])
                self.assert_problem(f"{prefix}: 比較 {comparison} の入口",
                                    lambda table: table["rows"].update({prefix: {"run": ["r4k"]}}))
        # 結合テストが起動する比較器は、使うファイルとして見つける。
        self.assert_problem("native/ci/check_r4j.py: このファイルを使う比較(r4j)が",
                            lambda table: table["rows"].update({"native/ci/check_r4j": {"run": ["r4e"]}}))

    def test_an_entry_that_cannot_be_read(self):
        text = REPO.text(mac_scope.BUILD)
        broken = re.sub(r'args\.command == "r4u"', 'args.command.strip() == "r4u"', text)
        self.assertNotEqual(broken, text)
        self.assert_problem("操作 r4u の入口の関数を読めません", files={mac_scope.BUILD: broken.encode()})

    def test_unused_empty_and_stale_rows(self):
        self.assert_problem("run の r4u は、この行のどのファイルも使っていません",
                            lambda table: table["rows"]["native/ci/check_r4e"]["run"].append("r4u"))
        self.assert_problem("流す比較が空です", lambda table: table["rows"].update({R4E: {"run": []}}))
        prefix = "native/crates/platform/src/environment_guard.rs"
        self.assert_problem(f"{prefix}: not_run が", lambda table: table["rows"][prefix]["not_run"].pop())
        self.assert_problem(f"{prefix}: not_run が", lambda table: table["rows"][prefix]["not_run"].append("r4u"))

    def test_a_file_used_only_by_comparisons_that_do_not_run(self):
        # s2e のフォルダの行の下に、r4h だけが使うファイルを足す。
        folder = "native/ci/s2e_"
        name = folder + "only_for_r4h.py"
        changed = REPO.text("native/ci/check_r4h.py") + "\nimport s2e_only_for_r4h\n"
        problems = self.problems(files={"native/ci/check_r4h.py": changed.encode(), name: b"x = 1\n"})
        self.assertTrue(any(problem.startswith(name + ": ") and "もっと長い頭の行" in problem for problem in problems), problems)

    def test_uses_that_cannot_be_followed(self):
        example = "native/crates/cli/examples/r4e_contract.rs"
        for text, added in {"mod no_such のファイル": "\nmod no_such;\n",
                            "platform の no_such": "\nuse dev_workflow_platform::no_such;\n"}.items():
            with self.subTest(problem=text):
                self.assert_problem(text, files={example: REPO.files[example] + added.encode()})
        checker = "native/ci/check_r4q.py"
        for added in ("\nvalue = getattr(build, 'x')\n", "\nfrom build import run\n"):
            with self.subTest(added=added):
                self.assert_problem("build.<名前>", files={checker: REPO.files[checker] + added.encode()})

        views = "native/ci/check_diagnostic_views.py"
        self.assert_problem("no_such_*.py: 当たるファイルがありません", files={views: REPO.files[views] + b"\nMORE = 'no_such_*.py'\n"})

    def test_a_module_loaded_by_build_cannot_have_an_empty_row(self):
        name = "native/ci/brand_new_patch.py"
        for path in (mac_scope.BUILD, mac_scope.CHECK_WORKFLOW):
            text = REPO.text(path).replace("\nimport sys\n", "\nimport sys\nimport brand_new_patch\n", 1)
            self.assertIn("brand_new_patch", text)
            files = {path: text.encode(), name: b"x = 1\n"}
            with self.subTest(path=path):
                self.assert_problem(f"{name}: build.py か", lambda table: table["rows"].update({name: {"run": []}}), files)
                self.assertFalse([problem for problem in self.problems(lambda table: table["rows"].update({name: "all"}), files)
                                  if name in problem])

    def test_a_pattern_of_build_must_match_in_its_own_folder(self):
        """build.py の discover は native/ci/ を探す。scripts/ だけに当たる形は、読めない使い方とする。"""
        text = REPO.text(mac_scope.BUILD)
        old = "test_implement_agent*.py"
        self.assertIn(old, text)
        self.assert_problem("test_diagnostic_matri*.py: 当たるファイルがありません",
                            files={mac_scope.BUILD: text.replace(old, "test_diagnostic_matri*.py").encode()})

    def test_files_found_by_a_pattern_are_uses(self):
        """旧版のテストを `scripts` の `test_diagnostic_*.py` の形で集めて流す比較は、足したファイルも使う。"""
        legacy = {name for name in self.tree.files if re.fullmatch(r"scripts/test_diagnostic_\w+\.py", name)}
        self.assertEqual(len(legacy), 15)
        self.assertLessEqual(legacy, self.dependencies.uses["r4d5"])
        for name in sorted(legacy):
            with self.subTest(name=name):
                self.assertIn("r4d5", self.table["rows"][name]["run"])
                self.assert_problem(f"{name}: 比較が使うファイルなのに、流す比較が空です",
                                    lambda table: table["rows"].update({name: {"run": []}}))
        added = "scripts/test_diagnostic_brand_new.py"
        problems = self.problems(lambda table: table["rows"].update({added: {"run": []}}), files={added: b"x = 1\n"})
        self.assertTrue(any(problem.startswith(added + ": ") and "r4d5" in problem for problem in problems), problems)

    def test_a_file_with_the_same_name_as_a_near_one_is_a_use(self):
        """場面のフォルダの物と、ソースのフォルダの物が同じ名前でも、両方を使うと数える。"""
        name = "native/crates/core/src/s3d_profile/recursion_inputs.py"
        near = "native/ci/diff_snapshot_fixtures/recursion_inputs.py"
        self.assertLessEqual({name, near}, self.dependencies.uses["s3d"])
        self.assertIn("s3d", self.table["rows"][name]["run"])
        # 名前の出てこないほかの場面のフォルダの、同じ名前の物は、使うと数えない。
        self.assertIn("native/ci/adopt_candidate_fixtures/arg_cases.json", self.dependencies.uses["r4c"])
        self.assertNotIn("native/ci/loop_startup_fixtures/arg_cases.json", self.dependencies.uses["r4c"])

    def test_names_in_comments_and_the_standard_library_are_not_uses(self):
        name = "native/crates/cli/examples/r4e_contract.rs"
        tree = self.with_files({name: REPO.files[name] + "\n// use dev_workflow_platform::publish_guard;\nuse std::fs as other;\n".encode()})
        self.assertEqual(deps.Dependencies(tree).uses["r4e"], self.dependencies.uses["r4e"])

    def test_write_updates_only_not_run(self):
        folder = Path(tempfile.mkdtemp(dir=REPO.folder.name))
        table = copy.deepcopy(self.table)
        prefix = "native/crates/platform/src/environment_guard.rs"
        table["rows"][prefix]["not_run"] = []
        with mock.patch.object(deps.Tree, "from_worktree", return_value=self.tree), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            path = folder / mac_scope.TABLE
            path.parent.mkdir(parents=True)
            path.write_text(mac_scope.rendered(table), encoding="utf-8")
            self.assertEqual(mac_scope.run_check(folder, False), 1)
            self.assertEqual(mac_scope.run_check(folder, True), 0)
            self.assertEqual(make_dist.read_json(path), self.table)
            # 流す比較は、書き直さない。
            table = copy.deepcopy(self.table)
            table["rows"]["native/ci/check_r4j"]["run"] = ["r4e"]
            path.write_text(mac_scope.rendered(table), encoding="utf-8")
            self.assertEqual(mac_scope.run_check(folder, True), 1)
            self.assertEqual(make_dist.read_json(path)["rows"]["native/ci/check_r4j"]["run"], ["r4e"])


class FormTests(unittest.TestCase):
    """設計の 4 節: ジョブの形と、5 節の必須の印の形。"""

    def problems(self, document, other=None):
        folder = Path(tempfile.mkdtemp(dir=REPO.folder.name))
        (folder / ".github/workflows").mkdir(parents=True)
        make_dist.write_json(folder / ".github/workflows/native.yml", document)
        if other is not None:
            make_dist.write_json(folder / ".github/workflows/dist-check.yml", other)
        return check_workflow.check_workflows(folder)

    def assert_rejected(self, change):
        document = copy.deepcopy(SCOPED)
        change(document["jobs"])
        self.assertNotEqual(document, SCOPED)
        problems = self.problems(document)
        self.assertTrue(any("選ぶ形" in problem for problem in problems), problems)

    def test_the_form_goes_back_and_forth(self):
        full = form.remove_scope(SCOPED)
        self.assertEqual(json.dumps(form.add_scope(full)), json.dumps(SCOPED))
        self.assertEqual(form.remove_scope(full), full)
        self.assertEqual(self.problems(SCOPED), [])
        self.assertTrue(self.problems(full))
        self.assertNotIn("scope", json.dumps(full))
        self.assertNotIn(form.RESULT, full["jobs"])
        # ほかの PR の取り込みでできる、混ざった形。
        for name in ("s3d-mac", "mac-intel-1", "mac-tools", "policy"):
            with self.subTest(mixed=name):
                mixed = copy.deepcopy(SCOPED)
                if name.endswith("-mac"):
                    del mixed["jobs"][name]
                    mixed["jobs"][name.removesuffix("-mac")] = copy.deepcopy(full["jobs"][name.removesuffix("-mac")])
                else:
                    mixed["jobs"][name] = copy.deepcopy(full["jobs"][name])
                again = form.add_scope(form.remove_scope(mixed))
                self.assertTrue(check_workflow.same_json(again, SCOPED))

    def test_conditions_cannot_be_changed_removed_or_added(self):
        condition = form.job_condition
        cases = {
            "1 字": lambda jobs: jobs["mac-intel-1"].update({"if": condition("mac-intel-1").replace("contains", "contain")}),
            "別の名前": lambda jobs: jobs["mac-intel-1"].update({"if": condition("mac-intel-2")}),
            "消す": lambda jobs: jobs["mac-intel-1"].pop("if"),
            "Linux のジョブ": lambda jobs: jobs["r4e"].update({"if": condition("r4e")}),
            "build": lambda jobs: jobs["build"].update({"if": condition("build")}),
            "手順の if": lambda jobs: jobs["mac-intel-1"]["steps"][-1].update({"if": "${{ always() }}"}),
            "手順の id": lambda jobs: jobs["mac-intel-1"]["steps"][-1].update(id="x"),
            "outputs": lambda jobs: jobs["mac-intel-1"]["outputs"].popitem(),
            "policy の outputs": lambda jobs: jobs["policy"]["outputs"].update(more="x"),
            "plan の手順": lambda jobs: jobs["policy"]["steps"].pop(),
            "plan の後": lambda jobs: jobs["policy"]["steps"].append({"name": "x", "run": "true"}),
            "needs の policy": lambda jobs: jobs["s3d-mac"]["needs"].remove("policy"),
            "Linux の needs": lambda jobs: jobs["s3d"].update(needs=["build", "mac-tools"]),
            "分けたジョブ": lambda jobs: jobs["s3d-mac"].update({"timeout-minutes": 1}),
        }
        for label, change in cases.items():
            with self.subTest(change=label):
                self.assert_rejected(change)

    def test_the_result_job_cannot_be_weakened(self):
        judge = lambda jobs: jobs[form.RESULT]
        cases = {
            "if なし": lambda jobs: judge(jobs).pop("if"),
            "success()": lambda jobs: judge(jobs).update({"if": "${{ success() }}"}),
            "!cancelled()": lambda jobs: judge(jobs).update({"if": "${{ !cancelled() }}"}),
            "needs": lambda jobs: judge(jobs)["needs"].remove("r4e"),
            "ジョブの continue-on-error": lambda jobs: judge(jobs).update({"continue-on-error": True}),
            "手順の continue-on-error": lambda jobs: judge(jobs)["steps"][-1].update({"continue-on-error": True}),
            "手順の if": lambda jobs: judge(jobs)["steps"][-1].update({"if": "${{ always() }}"}),
            "|| true": lambda jobs: judge(jobs)["steps"][-1].update(run=form.JUDGE_COMMAND + " || true"),
            "パイプ": lambda jobs: judge(jobs)["steps"][-1].update(run=form.JUDGE_COMMAND + " | tee x"),
            "env": lambda jobs: judge(jobs)["steps"][-1].pop("env"),
            "ジョブなし": lambda jobs: jobs.pop(form.RESULT),
            "前の手順なし": lambda jobs: judge(jobs)["steps"].pop(0),
        }
        self.assertEqual(SCOPED["jobs"][form.RESULT]["if"], "${{ always() }}")
        self.assertEqual(set(SCOPED["jobs"][form.RESULT]["needs"]), set(SCOPED["jobs"]) - {form.RESULT})
        for label, change in cases.items():
            with self.subTest(change=label):
                self.assert_rejected(change)

    def test_other_workflows_cannot_use_the_form(self):
        other = make_dist.read_json(ROOT / ".github/workflows/dist-check.yml")
        self.assertEqual(self.problems(SCOPED, other), [])
        name = next(iter(other["jobs"]))
        for change in ({"if": form.job_condition(name)}, {"outputs": dict(form.OUTPUTS)}, {"if": form.ALWAYS}):
            with self.subTest(change=change):
                changed = copy.deepcopy(other)
                changed["jobs"][name].update(change)
                self.assertTrue(any(problem.startswith("dist-check.yml:") for problem in self.problems(SCOPED, changed)))

    def test_restore_writes_the_full_form(self):
        folder = Path(tempfile.mkdtemp(dir=REPO.folder.name))
        path = folder / mac_scope.NATIVE
        path.parent.mkdir(parents=True)
        make_dist.write_json(path, SCOPED)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(mac_scope.run_restore(folder), 0)
        self.assertEqual(make_dist.read_json(path), form.remove_scope(SCOPED))
        broken = copy.deepcopy(SCOPED)
        broken["jobs"]["mac-intel-1"].pop("if")
        make_dist.write_json(path, broken)
        with self.assertRaises(ValueError):
            mac_scope.run_restore(folder)


def results(plan):
    """計画どおりに流れて、全部が成功した結果。"""
    outputs = mac_scope.outputs_for(plan, SCOPED)
    conditional = mac_scope.scoped_jobs(SCOPED)
    needs = {}
    for name in SCOPED["jobs"]:
        if name == form.RESULT:
            continue
        if name == form.POLICY:
            needs[name] = {"result": "success", "outputs": {"operations": json.dumps(outputs["operations"]),
                                                             "jobs": json.dumps(outputs["jobs"]), "base": outputs["base"]}}
        elif name in conditional and name not in outputs["jobs"]:
            needs[name] = {"result": "skipped", "outputs": {}}
        else:
            own = SCOPED["jobs"][name].get("outputs", {})
            needs[name] = {"result": "success", "outputs": {operation: "success" if operation in outputs["operations"] else "skipped"
                                                             for operation in own}}
    return needs


class JudgeTests(unittest.TestCase):
    """設計の 5 節: 必須の印。"""

    def setUp(self):
        self.plan = fake_plan("r4e")
        self.needs = results(self.plan)
        self.jobs = json.loads(self.needs["policy"]["outputs"]["jobs"])

    def run_judge(self, needs, event="pull_request"):
        summary = Path(REPO.folder.name) / "judge-summary"
        summary.write_text("")
        with contextlib.redirect_stdout(io.StringIO()) as output, contextlib.redirect_stderr(io.StringIO()):
            code = mac_scope.run_judge(ROOT, {"RESULTS": needs if isinstance(needs, str) else json.dumps(needs), "GITHUB_EVENT_NAME": event,
                                              "GITHUB_STEP_SUMMARY": str(summary)})
        self.last = output.getvalue() + summary.read_text(encoding="utf-8")
        return code

    def changed(self, name, **values):
        needs = copy.deepcopy(self.needs)
        needs[name].update(values)
        return needs

    def test_results_that_match_the_plan_pass(self):
        self.assertEqual(self.run_judge(self.needs), 0, self.last)
        self.assertIn("選ばなかった", self.last)
        self.assertEqual(self.run_judge(results(fake_plan())), 0, self.last)
        full = results(mac_scope.Plan("", ["x"]))
        for event in ("pull_request", "push", "workflow_dispatch"):
            self.assertEqual(self.run_judge(full, event), 0, self.last)
        for comparison in sorted(COMPARISONS):
            self.assertEqual(self.run_judge(results(fake_plan(comparison))), 0, comparison)

    def test_every_failure_of_every_job_is_shown(self):
        # Linux のジョブも、流すと決めた Mac のジョブも、1 つでも成功でなければ不合格。
        for name, item in self.needs.items():
            for result in ("failure", "cancelled", "skipped", "neutral", "", None):
                if result == item["result"]:
                    continue
                with self.subTest(job=name, result=result):
                    self.assertEqual(self.run_judge(self.changed(name, result=result)), 1)
        skipped = next(name for name, item in self.needs.items() if item["result"] == "skipped")
        self.assertEqual(self.run_judge(self.changed(skipped, result="success")), 1)
        self.assertIn("計画と違う", self.last)
        self.assertEqual(self.run_judge(self.changed("r4e", result="skipped")), 1)
        self.assertIn("前の失敗で飛ばされた", self.last)
        self.assertEqual(self.run_judge(self.changed(self.jobs[0], result="skipped", outputs={})), 1)
        self.assertIn("前の失敗で飛ばされた", self.last)

    def test_a_failed_policy_with_everything_skipped_fails(self):
        for result in ("failure", "cancelled", "skipped"):
            needs = {name: {"result": "skipped", "outputs": {}} for name in self.needs}
            needs["policy"] = {"result": result, "outputs": {}}
            with self.subTest(result=result):
                self.assertEqual(self.run_judge(needs), 1)

    def test_operations_inside_a_bundle_are_checked(self):
        bundle = next(name for name in self.jobs if "outputs" in SCOPED["jobs"][name])
        outcomes = self.needs[bundle]["outputs"]
        chosen = next(name for name, outcome in outcomes.items() if outcome == "success")
        other = next(name for name, outcome in outcomes.items() if outcome == "skipped")
        for label, changed in {
            "飛んだ": {**outcomes, chosen: "skipped"}, "落ちた": {**outcomes, chosen: "failure"}, "空": {**outcomes, chosen: ""},
            "計画に無い": {**outcomes, other: "success"},
            "1 つ無い": {name: outcome for name, outcome in outcomes.items() if name != other},
            "多い": {**outcomes, "more": "skipped"}, "全部無い": {},
        }.items():
            with self.subTest(change=label):
                self.assertEqual(self.run_judge(self.changed(bundle, outputs=changed)), 1)
        skipped = next(name for name, item in self.needs.items() if item["result"] == "skipped" and "outputs" in SCOPED["jobs"][name])
        self.assertEqual(self.run_judge(self.changed(skipped, outputs={"r4e": "skipped"})), 1)

    def test_a_plan_that_cannot_be_trusted_fails(self):
        policy = self.needs["policy"]["outputs"]
        for label, outputs in {
            "無い": {}, "operations が無い": {key: value for key, value in policy.items() if key != "operations"},
            "base が無い": {key: value for key, value in policy.items() if key != "base"},
            "JSON でない": {**policy, "operations": "x"}, "一覧でない": {**policy, "jobs": '"mac-intel-1"'},
            "知らない操作": {**policy, "operations": '["r4z"]'}, "知らないジョブ": {**policy, "jobs": '["r4e"]'},
            "操作とジョブが違う": {**policy, "jobs": "[]"}, "重なる": {**policy, "operations": '["r4e", "r4e", "r4e-universal"]'},
        }.items():
            with self.subTest(change=label):
                self.assertEqual(self.run_judge(self.changed("policy", outputs=outputs)), 1)
        for event in ("push", "workflow_dispatch", None):
            with self.subTest(event=event):
                self.assertEqual(self.run_judge(self.needs, event), 1)
        needs = copy.deepcopy(self.needs)
        del needs["r4u"]
        self.assertEqual(self.run_judge(needs), 1)
        self.assertEqual(self.run_judge({**self.needs, "more": {"result": "success", "outputs": {}}}), 1)
        # 操作の数え落とし: 流す物が 1 つも無い `if` のあるジョブを、「選ばなかった」と読まない。
        document = copy.deepcopy(SCOPED)
        for step in document["jobs"]["s3d-mac"]["steps"]:
            if form.step_operation(step) in KNOWN:
                step["run"] = "true"
        counted = {name for name in KNOWN if name in deps.mac_operations(document)}
        needs = results(mac_scope.Plan("", ["x"]))
        needs["policy"]["outputs"]["operations"] = json.dumps(sorted(counted))
        needs["policy"]["outputs"]["jobs"] = json.dumps(mac_scope.jobs_for(document, counted))
        needs["s3d-mac"] = {"result": "skipped", "outputs": {}}
        problems = mac_scope.judge(document, needs, "pull_request")[0]
        self.assertEqual(problems, ["s3d-mac: `if` のあるジョブに、比較の操作が 1 つもありません"])
        for broken in ("", "x", "[]", "null", "{}", '{"policy": 1}', '{"policy": {}, "policy": {}}'):
            with self.subTest(results=broken):
                self.assertEqual(self.run_judge(broken), 1)

    def test_skipping_never_reaches_a_job_that_runs(self):
        """飛ばしたジョブを待つジョブは、GitHub がいっしょに飛ばす。流すジョブが 1 つも当たらないことを、比較ごとに確かめる。"""
        jobs = SCOPED["jobs"]
        conditional = mac_scope.scoped_jobs(SCOPED)
        for comparison in [None, *sorted(COMPARISONS)]:
            chosen = mac_scope.outputs_for(fake_plan(*([comparison] if comparison else [])), SCOPED)["jobs"]
            skipped = conditional.keys() - set(chosen)
            for name, job in jobs.items():
                if name in skipped or name == form.RESULT:
                    continue
                waiting, seen = form.needs_list(job), set()
                while waiting:
                    item = waiting.pop()
                    if item not in seen:
                        seen.add(item)
                        waiting += form.needs_list(jobs[item])
                self.assertFalse(seen & skipped, f"{comparison}: {name}")
        for name, job in jobs.items():
            read = set(re.findall(r"needs\.([\w-]+)\.", json.dumps(job)))
            self.assertLessEqual(read, set(form.needs_list(job)), name)


if __name__ == "__main__":
    unittest.main()
