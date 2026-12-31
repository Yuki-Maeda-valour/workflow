"""許可の判定の、フォルダごとの複製と移動・1 行に並べた操作・大文字と小文字の扱いを確かめる。

失敗したときの出力には、例の番号だけを出す。
"""

import importlib.util
import itertools
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    import support_git
except ModuleNotFoundError as error:
    if error.name != "support_git":
        raise
    from scripts import support_git

SCRIPT = Path(__file__).parents[1] / "plugins/dev-workflow/skills/ship-task/scripts/loop-permission.py"
SPEC = importlib.util.spec_from_file_location("loop_permission_tree", SCRIPT)
PERMISSION = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PERMISSION)
QUIET = "git -c core.hooksPath=/dev/null"


class TreePermissionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        top = Path(tmp.name).resolve()
        self.wt = top / "wt"
        (top / "plugin").mkdir()
        for name in ("a.txt", "src/one.ts", "src/two.ts", "t/git/config", "t/f", "old/.claude/settings.json", "upper/.GIT/config",
                     "named/.gitModules", ".claude/reviews/n", ".claude/settings.json"):
            path = self.wt / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x\n")
        for name in ("dist", "doc"):
            (self.wt / name).mkdir()
        os.symlink(".claude", self.wt / "link")
        self.home = str(top)
        self.assertEqual(0, self.run_shell("git init -q && git add link a.txt t/f && "
                                           f"git {' '.join(support_git.QUIET)} -c user.name=t -c user.email=t@example.invalid commit -qm x"))
        self.env = {"worktree": str(self.wt), "plugin_root": str(top / "plugin"), "permlog": str(top / "log"),
                    "allow": [{"kind": "all", "words": []}]}

    def decide(self, command):
        return PERMISSION.decide({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(self.wt)}, self.env)[0]

    def run_shell(self, command):
        env = {"PATH": os.environ["PATH"], "HOME": self.home, "GIT_CONFIG_NOSYSTEM": "1"}
        return subprocess.run(["bash", "-c", command], cwd=self.wt, capture_output=True, stdin=subprocess.DEVNULL, env=env,
                              check=False).returncode

    def check(self, want, commands):
        for number, command in enumerate(commands):
            with self.subTest(number=number):
                self.assertTrue(self.decide(command) == want, f"例の番号 {number} が {want} でない")

    def test_contents_of_copied_and_moved_folders_are_checked(self):
        self.check("deny", ("cp -r old/. .", "cp -r old doc", "mv old doc", "cp -r t .config", "mv t .config", "cp -r t/. .config",
                            "cp -R src old doc", "cp -a old new", "mv old new"))

    def test_names_are_compared_without_case(self):
        self.check("deny", ("cp -r upper/. .", "mv upper/.GIT .", "cp -r named/. .", "cp -r t .Config", "cp a.txt .GIT/config",
                            "touch .GIT/config", "echo x > .Claude/settings.json", "mkdir .GIT/x"))

    def test_parts_of_one_line_that_change_each_other_are_denied(self):
        self.check("deny", (
            "mkdir new && mv new doc", "cp a.txt n && mv n doc", "touch n.md ; mv n.md doc", "cp -r src n && cp -r n doc",
            "cp a.txt Aa ; cp -r aa doc", "echo x > t/n | cp -r t doc", "touch t/n | mv t doc", "cp -r t doc | tee t/f",
            "mkdir n | mv src doc", "npm run build && cp -r dist out"))

    def test_git_that_may_change_the_worktree_is_kept_apart_from_writes(self):
        os.unlink(self.wt / "link")   # Git が戻すリンクは、判定のときには無い
        self.check("deny", (
            "cp -r t doc | git restore -- t/git/config", "mv t doc | git checkout -- t/git/config",
            "git restore -- link && echo x > doc/n", "git checkout -- link ; cp a.txt doc/n", "git restore -- link && mkdir doc/n",
            "git mv a.txt b.txt && cp -r src doc", "git add -- a.txt && cp -r src doc", "git format-patch -o out HEAD && cp -r src doc",
            "git restore -- link > /dev/null && touch doc/n"))

    def test_common_lines_stay_allowed(self):
        self.check("allow", (
            "cp -r src backup", "cp -r src/. dist", "mv src lib", "mv a.txt doc", "cp a.txt b.txt", "mkdir doc/x", "rm -rf dist",
            "git status && cp -r src doc", "git rev-parse HEAD && mv src lib", "git show HEAD ; mv a.txt doc",
            "git diff > d.txt && cp -r src doc", "git ls-files | tee l.txt", "git status | cp -r t new", "git log | cat",
            f"{QUIET} add -- a.txt && cp -r src doc", "git restore -- a.txt", "git restore -- a.txt 2>/dev/null",
            "git restore -- a.txt > /dev/null 2>&1", "git restore -- a.txt && git restore -- t/f", "git mv a.txt b.txt",
            "npm run build && cp a.txt b.txt", "npm test | tee log.txt", "cp -r src doc && git status", "cp -r t new | cat",
            "cp -r src x && cp -r src y", "cp a.txt .claude/reviews/m", "mv .claude/reviews/n .claude/reviews/m"))

    def test_reading_git_has_no_option_that_writes_or_starts_a_program(self):
        options = ("--output=o", "--output o", "--ext-diff", "--textconv", "-Ox", "--open-files-in-pager=x", "--filters", "-w", "-d x",
                   "-D x", "-m x y", "-f x HEAD", "--dirty", "--edit-description", "--help", "-p", "--stdin-paths", "--exec=x")
        names = PERMISSION.GIT_QUIET_COMMANDS | PERMISSION.GIT_NO_TREE_COMMANDS
        self.assertEqual((7, 19), (len(PERMISSION.GIT_QUIET_COMMANDS), len(PERMISSION.GIT_NO_TREE_COMMANDS)))
        self.check("deny", [f"git {name} {option}" for name in sorted(names) for option in options])
        self.check("deny", ("git reflog expire --all", "git reflog delete HEAD@{0}", "git remote add x y", "git remote set-url origin y",
                            "git symbolic-ref HEAD refs/heads/x", "git branch x"))

    def test_limits_and_unreadable_folders_are_denied(self):
        with mock.patch.object(PERMISSION, "TREE_ITEMS", 2):
            self.assertEqual("allow", self.decide("cp -r src new"))
            self.assertEqual("deny", self.decide("cp -r src new ; cp -r src more"))
            (self.wt / "src/three.ts").write_text("x")
            self.assertEqual("deny", self.decide("cp -r src new"))
            self.assertEqual("deny", self.decide("mv src new"))
        with mock.patch.object(PERMISSION.os, "scandir", side_effect=PermissionError("blocked")):
            self.assertEqual("deny", self.decide("cp -r src new"))
            self.assertEqual("deny", self.decide("mv src new"))

    def test_time_limit_is_checked_for_each_item(self):
        (self.wt / "flat").mkdir()
        for number in range(30):
            (self.wt / "flat" / str(number)).write_text("x")
        for command, want in (("cp -r src new", "allow"), ("mv src new", "allow"), ("cp -r flat new", "deny"), ("mv flat new", "deny")):
            # 時計は、見るたびに 1 秒進む
            clock = mock.Mock(monotonic=mock.Mock(side_effect=itertools.count()))
            with self.subTest(command=command), mock.patch.object(PERMISSION, "time", clock):
                self.assertEqual(want, self.decide(command))

    def test_allowed_git_lines_do_not_touch_protected_files(self):
        """本物の Git で、消えたリンクを戻す行の前後を比べる。"""
        os.unlink(self.wt / "link")
        write = "git restore -- link && echo changed > link/settings.json"
        self.assertEqual("deny", self.decide(write))
        self.assertEqual("allow", self.decide("git restore -- link"))
        self.assertEqual(0, self.run_shell("git restore -- link"))
        self.assertEqual("deny", self.decide("echo changed > link/settings.json"))
        self.assertEqual("x\n", (self.wt / ".claude/settings.json").read_text())


if __name__ == "__main__":
    unittest.main()
