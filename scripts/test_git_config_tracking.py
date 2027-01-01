"""git-config-tracking.py(対話の ship-task が使う、git 設定の照合)の検査。

比べないのは、作業ブランチと取り込む先のほかのブランチの remote・merge・base・gh-merge-base と、どのブランチでもの vscode-merge-base だけ。
ほかの変化は、全部止まる。
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import support_git

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "plugins/dev-workflow/skills/ship-task/scripts"


class GitConfigTrackingTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="git-config-tracking-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.tools = self.base / "tools"
        self.tools.mkdir()
        for name in ("git-config-tracking.py", "git-config-digest.py"):
            shutil.copy2(SCRIPTS / name, self.tools / name)
        self.env = {"PATH": os.environ["PATH"], "HOME": str(self.base), "LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        origin = self.base / "origin.git"
        self.git("init", "-q", "--bare", "-b", "main", str(origin), cwd=self.base)
        self.repo = self.new_repo("repo")
        self.git("remote", "add", "origin", str(origin))
        self.git("push", "-q", "origin", "HEAD:main", "HEAD:third", "HEAD:four")
        self.git("fetch", "-q")
        self.git("worktree", "add", "-q", "--no-track", "-b", "old", str(self.base / "w-old"), "origin/main")
        self.git("config", "branch.old.base", "refs/remotes/origin/main")
        self.git("worktree", "add", "-q", "--track", "-b", "tracked", str(self.base / "w-tracked"), "origin/four")
        self.config = self.repo / ".git/config"

    # ── 補助 ──
    def git(self, *args, cwd=None, env=None):
        return support_git.git(*args, cwd=cwd or self.repo, env={**self.env, **(env or {})}).stdout

    def new_repo(self, name):
        path = self.base / name
        self.git("init", "-q", "-b", "main", str(path), cwd=self.base)
        self.git("commit", "-q", "--allow-empty", "-m", "a", cwd=path)
        self.git("switch", "-q", "-c", "task/x", cwd=path)
        return path

    def run_tool(self, name, *args, **env):
        return subprocess.run([sys.executable, str(self.tools / name), *args], env={**self.env, **env},
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)

    def tool(self, *args, repo=None, base="main", **env):
        return self.run_tool("git-config-tracking.py", f"--dir={repo or self.repo}", f"--base={base}", *args, **env)

    def hold(self, **kw):
        done = self.tool(**kw)
        self.assertEqual((0, ""), (done.returncode, done.stderr))
        return done.stdout.strip()

    def full(self, repo=None):
        done = self.run_tool("git-config-digest.py", f"--dir={repo or self.repo}")
        self.assertEqual(0, done.returncode, done.stderr)
        return done.stdout

    def changes(self, *settings):
        for key, value in settings:
            self.git("config", key, value)

    def passes(self, held, **kw):
        """通ったときは、今の設定の全部の値を返す。取り込みと公開のスクリプトは、それと照らす。"""
        before = self.config.read_bytes()
        done = self.tool(f"--expect={held}", **kw)
        self.assertEqual(0, done.returncode, done.stderr)
        self.assertEqual(self.full(), done.stdout)
        self.assertRegex(done.stderr, r"\A比べていない行: ほかのブランチの追跡など [0-9]+ 行\n\Z")
        self.assertEqual(before, self.config.read_bytes())

    def stops(self, held, code=1, **kw):
        done = self.tool(f"--expect={held}", **kw)
        self.assertEqual((code, ""), (done.returncode, done.stdout), done.stderr)
        self.assertNotIn("Traceback", done.stderr)

    def each(self, cases, check):
        clean = self.config.read_bytes()
        held = self.hold()
        for name, change in cases.items():
            with self.subTest(name):
                change()
                self.assertNotEqual(clean, self.config.read_bytes(), "変えていない。この検査は何も見ていない")
                check(held)
                self.config.write_bytes(clean)

    # ── 通す操作 ──
    def test_other_branches_do_not_stop_the_work(self):
        def orca(name="n2"):
            self.git("worktree", "add", "-q", "--no-track", "-b", name, str(self.base / f"w-{name}"), "origin/main")
            self.git("config", f"branch.{name}.base", "refs/remotes/origin/main")

        def both():
            orca("n3")
            self.git("branch", "--track", "n4", "origin/third")

        def removed():
            self.git("worktree", "remove", "--force", str(self.base / "w-tracked"))
            self.git("branch", "-D", "tracked")

        self.passes(self.hold())
        self.each({
            "追跡つきの worktree": lambda: self.git("worktree", "add", "-q", "--track", "-b", "n1", str(self.base / "w1"), "origin/third"),
            "base の行を書く worktree": orca,
            "2 つを続けて": both,
            "前からあるブランチで push -u": lambda: self.git("push", "-q", "-u", "origin", "old", cwd=self.base / "w-old"),
            "エディタと gh が書く行": lambda: self.changes(("branch.old.vscode-merge-base", "origin/main"), ("branch.old.gh-merge-base", "main")),
            "VS Code が作業ブランチに書く行": lambda: self.changes(("branch.task/x.vscode-merge-base", "origin/main")),
            "VS Code が取り込む先に書く行": lambda: self.changes(("branch.main.vscode-merge-base", "origin/main")),
            "追跡つきのブランチの改名": lambda: self.git("branch", "-m", "old", "renamed"),
            "追跡つきのブランチの削除": removed,
        }, self.passes)

    # ── 止まる変化 ──
    def test_every_other_change_stops(self):
        tracking = lambda remote, name="z": ((f"branch.{name}.remote", remote), (f"branch.{name}.merge", "refs/heads/main"))
        cases = {
            "作業ブランチ": [("branch.task/x.remote", "origin")],
            "作業ブランチの base": [("branch.task/x.base", "refs/remotes/origin/main")],
            "取り込む先": [("branch.main.merge", "refs/heads/third")],
            "取り込む先と大文字小文字だけ違う": [("branch.MAIN.merge", "refs/heads/third")],
            "remote が URL": tracking(str(self.base / "origin.git")),
            "remote が https の URL": tracking("https://example.invalid/r"),
            "remote が知らない名前": tracking("nope"),
            "remote が点": tracking("."),
            "remote が空": tracking(""),
            "merge が refs/heads でも refs/remotes でもない": [("branch.z.merge", "refs/pull/1/head")],
            "merge がタグ": [("branch.z.merge", "refs/tags/a")],
            "merge に空白": [("branch.z.merge", "refs/heads/a b")],
            "作業ブランチの vscode-merge-base の値に空白": [("branch.task/x.vscode-merge-base", "a b")],
            "作業ブランチの vscode-merge-base の値が空": [("branch.task/x.vscode-merge-base", "")],
            "作業ブランチの vscode-merge-base と追跡": [("branch.task/x.vscode-merge-base", "origin/main"), ("branch.task/x.remote", "origin")],
            "作業ブランチの gh-merge-base": [("branch.task/x.gh-merge-base", "main")],
            "取り込む先の vscode-merge-base に制御文字": [("branch.main.vscode-merge-base", "a\tb")],
            "取り込む先の gh-merge-base": [("branch.main.gh-merge-base", "main")],
            "vscode-merge-base の値に空白": [("branch.z.vscode-merge-base", "a b")],
            "gh-merge-base の値が空": [("branch.z.gh-merge-base", "")],
            "似た名前のキー": [("branch.z.x-merge-base", "main")],
            "base がパス": [("branch.z.base", "/tmp/x")],
            "mergeOptions": [("branch.z.mergeOptions", "x")],
            "pushRemote": [("branch.z.pushRemote", "origin")],
            "rebase": [("branch.z.rebase", "true")],
            "pushRemote の値が refs": [("branch.z.pushRemote", "refs/heads/main")],
            "rebase の値が refs": [("branch.z.rebase", "refs/heads/main")],
            "追跡と一緒に URL を書き換え": [*tracking("origin"), ("remote.origin.url", str(self.base / "other"))],
            "新しい remote と、それを指す追跡": [("remote.q.url", str(self.base / "q")), *tracking("q")],
            "URL と同じ名前の remote": [("remote.https://e.invalid/r.url", "x"), *tracking("https://e.invalid/r")],
            "ほかのキー": [("core.pager", "cat")],
            "include": [("include.path", "x")],
            "includeIf": [("includeIf.gitdir:/x.path", "x")],
            "branch.autoSetupMerge": [("branch.autoSetupMerge", "always")],
        }
        self.each({name: lambda settings=settings: self.changes(*settings) for name, settings in cases.items()}, self.stops)

    def test_a_remote_whose_name_is_not_plain_is_compared(self):
        """前からある remote でも、名前が URL・パス・「.」の形なら、それを指す行の変化で止まる。"""
        for value in ("https://e.invalid/r", "/a/b", "a/b", ".", "host:r", "-x", "a\\b", "a b"):
            with self.subTest(value):
                clean = self.config.read_bytes()
                self.git("config", f"remote.{value}.url", "x")
                held = self.hold()
                self.git("config", "branch.z.remote", value)
                self.stops(held)
                self.config.write_bytes(clean)

    # ── 変わった名前 ──
    def test_unusual_names_are_not_taken_for_another_key_or_branch(self):
        self.git("config", "remote.a.b.url", "x")
        self.each({name: lambda settings=settings: self.changes(*settings) for name, settings in {
            "終わりが .remote": [("branch.x.remote.merge", "refs/heads/main")],
            "終わりが .merge": [("branch.task/x.merge.remote", "origin")],
            "終わりが .base": [("branch.main.base.merge", "refs/heads/main")],
            "間の空白と =": [("branch.a b=c.remote", "origin")],
            "大文字": [("branch.Zz.remote", "origin")],
            "日本語": [("branch.枝.merge", "refs/heads/枝")],
            "名前に点がある remote": [("branch.z.remote", "a.b")],
            "引用符と \\": [('branch.a"\\b.remote', "origin")],
        }.items()}, self.passes)
        self.each({name: lambda settings=settings: self.changes(*settings) for name, settings in {
            "終わりが .remote の枝の別のキー": [("branch.x.remote.rebase", "true")],
            "終わりが .merge の枝の別のキー": [("branch.x.merge.pushRemote", "origin")],
            "値の改行": [("branch.z.merge", "refs/heads/a\nbranch.task/x.remote")],
            "値の改行(remote)": [("branch.z.remote", "origin\n")],
            "節の名前に点": [("branch.z.remote.x.url", "x")],
        }.items()}, self.stops)

        def write(body):
            with self.config.open("ab") as out:
                out.write(body)

        self.each({name: lambda body=body: write(body) for name, body in {
            "古い書き方の取り込む先": b"[branch.main]\n\tmerge = refs/heads/third\n",
            "空の名前": b'[branch ""]\n\tremote = origin\n',
            "値の無い行": b'[branch "z"]\n\tremote\n',
            "大文字の節とキーの取り込む先": b'[BRANCH "main"]\n\tREMOTE = origin\n',
        }.items()}, self.stops)
        self.each({"名前の改行": lambda: write(b'[branch "z\nmain"]\n\tremote = origin\n'),
                   "壊れた節": lambda: write(b'[branch "z"\n')}, lambda held: self.stops(held, 2))

    def test_unusual_work_branches_stay_compared(self):
        """作業ブランチの名前に点・日本語・大文字があっても、その行は比べる。地域設定でも変わらない。"""
        for number, branch in enumerate(("a.remote", "x.merge.base", "Ab/C", "作業")):
            repo = self.new_repo(f"u{number}")
            self.git("switch", "-q", "-c", branch, cwd=repo)
            self.git("remote", "add", "origin", "x", cwd=repo)
            for env in ({}, {"LC_ALL": "C", "PYTHONUTF8": "0", "PYTHONCOERCECLOCALE": "0"}):
                for key, value in (("remote", "origin"), ("merge", "refs/heads/main"), ("base", "refs/heads/main")):
                    with self.subTest(branch=branch, key=key, env=env):
                        held = self.hold(repo=repo, **env)
                        self.git("config", f"branch.{branch}.{key}", value, cwd=repo)
                        self.stops(held, repo=repo, **env)
                        self.git("config", "--unset", f"branch.{branch}.{key}", cwd=repo)

    # ── 数えられない・読めない ──
    def test_an_include_makes_every_change_stop(self):
        extra = self.base / "extra"
        extra.write_text("")
        clean = self.config.read_bytes()
        for key in ("include.path", "includeIf.gitdir:/.path"):
            with self.subTest(key):
                self.git("config", key, str(extra))
                held = self.hold()
                self.git("config", "branch.old.base", "refs/heads/third")
                self.stops(held)
                self.config.write_bytes(clean)
        self.git("config", "extensions.worktreeConfig", "true")
        self.git("config", "--worktree", "include.path", str(extra))
        held = self.hold()
        self.git("config", "branch.old.base", "refs/heads/third")
        self.stops(held)

    def test_the_worktree_file_and_a_linked_file_are_compared_in_full(self):
        self.git("config", "extensions.worktreeConfig", "true")
        self.git("config", "--worktree", "user.name", "t")
        held = self.hold()
        self.git("config", "--worktree", "branch.z.remote", "origin")
        self.stops(held)
        (self.repo / ".git/config.worktree").unlink()
        moved = self.base / "moved"
        self.config.rename(moved)
        self.config.symlink_to(moved)
        held = self.hold()
        self.git("config", "--file", str(moved), "branch.old.base", "refs/heads/third")
        self.stops(held)

    # ── 比べる相手の取り違え ──
    def test_the_branches_in_use_are_taken_from_the_repository(self):
        held = self.hold()
        for name in ("origin/main", "nosuch", "refs/heads/main", "HEAD", "main~0", "main^0", "main^{}", "main@{0}",
                     "main/", "./main", "MAIN", "ma*", "", "-x"):
            with self.subTest(name):
                self.assertEqual((2, ""), (lambda done: (done.returncode, done.stdout))(self.tool(base=name)))
                self.stops(held, 2, base=name)
        self.stops(held, base="third")
        self.git("switch", "-q", "--no-track", "-c", "task/y")
        self.stops(held)
        self.git("switch", "-q", "--detach")
        self.stops(held, 2)
        self.git("switch", "-q", "main")
        self.stops(held, 2)
        self.assertEqual((2, ""), (lambda done: (done.returncode, done.stdout))(self.tool()))
        self.git("symbolic-ref", "HEAD", "refs/remotes/origin/main")
        self.stops(held, 2)
        self.git("symbolic-ref", "HEAD", "refs/heads/task/x")
        self.passes(held)

    def test_the_two_values_are_not_interchangeable(self):
        held, full = self.hold(), self.full().strip()
        self.assertNotEqual(held, full)
        self.stops(full)
        self.assertEqual(1, self.run_tool("git-config-digest.py", f"--dir={self.repo}", f"--expect={held}").returncode)
        self.stops("sha256:0", 2)
        self.stops(held + "\n", 2)

    def test_without_a_remote_the_local_base_is_enough(self):
        repo = self.new_repo("alone")
        self.assertEqual(0, self.tool(f"--expect={self.hold(repo=repo)}", repo=repo).returncode)

    # ── 動かさない物・残さない物 ──
    def test_it_does_not_start_a_program_named_by_the_configuration(self):
        """取り込む先の中身が手元に無く、取りに行く設定でも、名前だけを見る。"""
        mark = self.base / "ran"
        program = self.base / "program"
        program.write_text(f"#!/bin/sh\necho x >>'{mark}'\nexit 1\n")
        program.chmod(0o755)
        held = self.hold()
        commit = self.git("commit-tree", "-m", "gone", "HEAD^{tree}").strip()
        self.git("update-ref", "refs/remotes/origin/main", commit)
        self.git("update-ref", "-d", "refs/heads/main")
        self.changes(("core.repositoryformatversion", "1"), ("extensions.partialClone", "origin"),
                     ("remote.origin.promisor", "true"), ("remote.origin.uploadpack", str(program)))
        (self.repo / ".git/objects" / commit[:2] / commit[2:]).unlink()
        self.stops(held)
        self.assertFalse(mark.exists())
        subprocess.run(["git", "-C", str(self.repo), "cat-file", "-e", commit], env=self.env, capture_output=True, timeout=60)
        self.assertTrue(mark.exists(), "対照が動かない。この検査は何も見ていない")

    def test_the_unattended_loop_cannot_use_it(self):
        for value in ("1", ""):
            self.assertEqual((2, ""), (lambda done: (done.returncode, done.stdout))(self.tool(DEV_WORKFLOW_LOOP_ITER=value)))

    def test_the_attended_steps_name_it_and_the_unattended_steps_do_not(self):
        skill = SCRIPTS.parent
        rule = (skill / "references/integration.md").read_text()
        start = "python3 -B {ship-task の}scripts/git-config-tracking.py --dir=<公開するルート> --base=<デフォルトブランチ>"
        self.assertEqual(1, rule.count(f"{start}\n"))
        self.assertEqual(1, rule.count(f"{start} --expect=<初めの値>\n"))
        self.assertEqual(2, (skill / "SKILL.md").read_text().count("git 設定の照合"))
        for name in ("unattended-mode.md", "discover-mode.md", "loop.md"):
            self.assertNotIn("git-config-tracking", (skill / "references" / name).read_text(), name)

    def test_a_missing_part_is_not_reported_as_a_change(self):
        held = self.hold()
        (self.tools / "git-config-digest.py").unlink()
        self.stops(held, 2)

    def test_it_leaves_no_file_beside_the_scripts(self):
        self.hold()
        self.assertEqual(["git-config-digest.py", "git-config-tracking.py"], sorted(p.name for p in self.tools.iterdir()))


if __name__ == "__main__":
    unittest.main()
