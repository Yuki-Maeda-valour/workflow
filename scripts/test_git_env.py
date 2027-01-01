"""loop-state.py と loop.sh が、作業ツリーを読む git に渡す環境をそろえることの検査。

作り方の正本は `diff-snapshot.sh --git-env` で、その中身の検査は diff-snapshot-selftest.sh にある。
ここでは、受け取る側(loop-state.py の snapshot と、loop.sh の iter_wt_clean)を見る。
"""
import ast
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

import support_git

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "plugins/dev-workflow/skills"
STATE = "ship-task/scripts/loop-state.py"
LOOP = "ship-task/scripts/loop.sh"
# 同じ関数を持つ部品。1 つずつ直して、ずれるのを防ぐ
COPIES = ["ship-task/scripts/publish-guard.py", "ship-task/scripts/integrate-guard.py", "ship-task/scripts/review-guard.py",
          "do-task/scripts/implementation-git.py", "create-task/scripts/adopt-candidate.py"]
# 環境をそろえずに git を起動する部品と、使ってよい副コマンド(作業ツリーも index も読み書きしない物だけ)
READERS = {
    "do-task/scripts/secret-profiles.py": {"rev-parse", "hash-object", "cat-file", "ls-tree"},
    "do-task/scripts/implementer-choice.py": {"rev-parse", "ls-files"},
    "ship-task/scripts/origin-repo.py": {"config", "remote"},
    "ship-task/scripts/git-config-digest.py": {"rev-parse", "config"},
    "ship-task/scripts/git-config-tracking.py": {"symbolic-ref", "for-each-ref"},
}
HELPER = "do-task/scripts/diff-snapshot.sh"
OLD = 946684800
GOOD = ["GIT_CONFIG_COUNT=1", "GIT_CONFIG_KEY_0=log.showSignature", "GIT_CONFIG_VALUE_0=false", "GIT_ALLOW_PROTOCOL=none"]
BROKEN = {
    "空": "",
    "失敗": "printf '%s\\0' " + " ".join(GOOD) + "; exit 20",
    "終わりの NUL が無い": "printf 'GIT_CONFIG_COUNT=1\\0GIT_CONFIG_KEY_0=log.showSignature\\0GIT_CONFIG_VALUE_0=false\\0GIT_ALLOW_PROTOCOL=none'",
    "数が違う": "printf '%s\\0' " + " ".join(["GIT_CONFIG_COUNT=2", *GOOD[1:]]),
    "番号が違う": "printf '%s\\0' GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_1=log.showSignature GIT_CONFIG_VALUE_1=false GIT_ALLOW_PROTOCOL=none",
    "知らないキー": "printf '%s\\0' GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.pager GIT_CONFIG_VALUE_0=x GIT_ALLOW_PROTOCOL=none",
    "値が違う": "printf '%s\\0' GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=hook.a.enabled GIT_CONFIG_VALUE_0=true GIT_ALLOW_PROTOCOL=none",
    "接続の種類が違う": "printf '%s\\0' " + " ".join([*GOOD[:3], "GIT_ALLOW_PROTOCOL=ssh"]),
}


def functions(name):
    text = (SKILLS / name).read_text()
    return {node.name: (node, ast.get_source_segment(text, node)) for node in ast.parse(text).body
            if isinstance(node, ast.FunctionDef)}


class SourceTest(unittest.TestCase):
    def test_the_copies_are_identical(self):
        found = {functions(name)["git_env"][1] for name in COPIES}
        self.assertEqual(1, len(found))
        patterns = {re.search(r"^GIT_ENV_PAIR = .*?DOTALL\)$", (SKILLS / name).read_text(), re.M | re.S).group(0)
                    for name in COPIES}
        self.assertEqual(1, len(patterns))

    def test_the_other_parts_only_use_reading_subcommands(self):
        """足した副コマンドがここで落ちたら、許す一覧に足す前に、git に渡す環境をそろえる。"""
        for name, allowed in READERS.items():
            with self.subTest(name=name):
                tree = ast.parse((SKILLS / name).read_text())
                used = set()
                for call in ast.walk(tree):
                    if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name):
                        continue
                    if call.func.id == "config_value":
                        used.add("config")
                    if call.func.id not in ("git", "run_git", "git_path", "lines"):
                        continue
                    first = next((a for a in call.args if isinstance(a, ast.Constant) and isinstance(a.value, str)), None)
                    if first is None:   # 渡された引数をそのまま流す包み
                        self.assertTrue(any(isinstance(a, ast.Starred) for a in call.args), ast.dump(call))
                        continue
                    used.add(first.value)
                self.assertTrue(used)
                self.assertLessEqual(used, allowed)

    def test_the_readers_of_stored_contents_do_not_connect(self):
        """欠けた中身の自動の取得は、接続の種類をすべて断って止める(古い git は GIT_NO_LAZY_FETCH を読まない)。"""
        for name in ("do-task/scripts/secret-profiles.py", "do-task/scripts/implementer-choice.py"):
            text = (SKILLS / name).read_text()
            self.assertEqual(1, len(re.findall(r"GIT_ALLOW_PROTOCOL\W+none", text)), name)
        self.assertRegex((SKILLS / "do-task/scripts/reviews-dir.sh").read_text(), r"(?m)^export GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL=none$")
        self.assertRegex((SKILLS / LOOP).read_text(), r"(?m)^G\(\) \{ GIT_ALLOW_PROTOCOL=none git ")

    def test_loop_changes_worktrees_only_through_the_prepared_calls(self):
        text = (SKILLS / LOOP).read_text()
        self.assertEqual([], re.findall(r"^\s*(?:if )?G .*worktree (?:add|remove).*$", text, re.M))
        self.assertEqual(1, len(re.findall(r"^  env \"\$\{GIT_ENV\[@\]\}\" git .* worktree remove ", text, re.M)))
        self.assertEqual(1, len(re.findall(r"^  net_git .* worktree add ", text, re.M)))


class GitEnvTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="git-env-test-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        (self.base / "home").mkdir()
        self.env = {"PATH": os.environ["PATH"], "HOME": str(self.base / "home"), "LC_ALL": "C",
                            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "TMPDIR": str(self.base),
                            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                            "GIT_COMMITTER_EMAIL": "t@t", "PYTHONDONTWRITEBYTECODE": "1"}
        self.mark = self.base / "mark"
        self.program = self.base / "program"
        self.program.write_text(f"#!/bin/sh\necho x >>'{self.mark}'\ncat\n")
        self.program.chmod(0o755)
        self.skills = self.base / "plugin/skills"
        for name in (STATE, LOOP, HELPER):
            (self.skills / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(SKILLS / name, self.skills / name)

    def git(self, cwd, *args):
        return support_git.git(*args, cwd=cwd, env=self.env, options=("-c", "protocol.file.allow=always")).stdout.strip()

    def repo(self, name):
        path = self.base / name
        path.mkdir()
        self.git(path, "init", "-q", "-b", "main")
        (path / "s").write_text("aaa\n")
        self.git(path, "add", "s")
        self.git(path, "commit", "-qm", "s")
        return path

    def fixture(self, form):
        """中のリポジトリを 1 つ持つ親と、対照に使う設定を作る。"""
        lib, deep, top = self.repo(f"lib-{form}"), self.repo(f"deep-{form}"), self.repo(f"top-{form}")
        inner = top / "sub"
        if form == "dir":
            shutil.copytree(lib, inner)
            self.git(top, "add", "sub")
        else:
            if form == "nested":
                self.git(lib, "submodule", "--quiet", "add", str(deep), "d")
                self.git(lib, "commit", "-qm", "d")
                inner = inner / "d"
            self.git(top, "submodule", "--quiet", "add", str(lib), "sub")
            self.git(top, "submodule", "--quiet", "update", "--init", "--recursive")
        self.git(top, "commit", "-qm", "sub")
        admin = Path(self.git(inner, "rev-parse", "--absolute-git-dir"))
        self.git(inner, "config", "filter.a=b.c.clean", str(self.program))
        self.git(inner, "config", "hook.a=b.c.command", str(self.program))
        self.git(inner, "config", "hook.a=b.c.event", "post-index-change")
        (admin / "info").mkdir(exist_ok=True)
        (admin / "info/attributes").write_text("* filter=a=b.c\n")
        return top, inner

    def stale(self, inner):
        self.tick = getattr(self, "tick", OLD) + 60   # 前と同じ日時だと、git が中身を読み直さない
        os.utime(inner / "s", (self.tick, self.tick))
        self.mark.unlink(missing_ok=True)

    def ran(self):
        return self.mark.exists()

    def control(self, top, inner):
        """対照: 環境をそろえない git では、印が付くことを確かめる。"""
        self.stale(inner)
        self.git(top, "status", "--porcelain")
        self.assertTrue(self.ran(), "対照が動かない。この検査は何も見ていない")

    def snapshot(self, top):
        out = self.base / "state.json"
        out.unlink(missing_ok=True)
        done = subprocess.run(["python3", str(self.skills / STATE), "snapshot", "--out", str(out), "--top", str(top),
                               "--common", str(top / ".git"), "--repo-admin", str(top / ".git")],
                              env=self.env, capture_output=True, text=True)
        return done, json.loads(out.read_text()) if out.exists() else None

    def clean_check(self, top, extra=""):
        """loop.sh の 2 つの関数だけを取り出して、1 つの作業ツリーに当てる。"""
        text = (self.skills / LOOP).read_text()
        pre = re.search(r"^GIT_PRE=\(.*\)$", text, re.M).group(0)
        plain = re.search(r"^G\(\) \{.*\}", text, re.M).group(0)
        body = "\n".join(re.search(rf"^{name}\(\) \{{.*?^\}}$", text, re.M | re.S).group(0)
                         for name in ("make_git_env", "iter_wt_clean"))
        script = (f"set -euo pipefail\n{pre}\n{plain}\nGIT_ENV=()\n{body}\n"
                  "RUN_DIR=$1 ITER_SEQ=1 PLUGIN_ROOT=$2 ITER_WT=$3\nGIT_ENV_SH=$PLUGIN_ROOT/skills/do-task/scripts/diff-snapshot.sh\n"
                  f"{extra}\nif iter_wt_clean; then echo clean; else echo \"dirty:$ITER_WT_DIRTY\"; fi\n")
        done = subprocess.run(["bash", "-c", script, "x", str(self.base), str(self.skills.parent), str(top)],
                              env=self.env, capture_output=True, text=True)
        self.assertEqual(0, done.returncode, done.stderr)
        return done.stdout.strip()

    def test_worktree_readers_use_the_given_environment(self):
        for form in ("dir", "file", "nested"):
            with self.subTest(form=form):
                top, inner = self.fixture(form)
                self.control(top, inner)
                self.stale(inner)
                done, state = self.snapshot(top)
                self.assertEqual(0, done.returncode, done.stderr)
                self.assertFalse(self.ran(), "loop-state")
                self.assertEqual([True], self.head_clean(state))
                self.stale(inner)
                self.assertEqual("clean", self.clean_check(top))
                self.assertFalse(self.ran(), "loop.sh")
                (inner / "s").write_text("changed\n")
                self.mark.unlink(missing_ok=True)
                done, state = self.snapshot(top)
                self.assertEqual([False], self.head_clean(state))
                self.assertTrue(self.clean_check(top).startswith("dirty: M sub"))
                self.assertFalse(self.ran(), "変更あり")

    def test_filters_of_the_worktree_itself_stay(self):
        """中のリポジトリだけを無効にする。親の filter を切ると、変えていないファイルが変更に見える。"""
        top = self.repo("own")
        self.git(top, "config", "filter.up.clean", "tr a-z A-Z")
        (top / ".gitattributes").write_text("u filter=up\n")
        (top / "u").write_text("abc\n")
        self.git(top, "add", ".")
        self.git(top, "commit", "-qm", "u")
        # index をファイルより古い日時にして、git に中身を読ませる(チェックアウトした直後と同じ形)
        for check in (lambda: self.assertEqual([True], self.head_clean(self.snapshot(top)[1])),
                      lambda: self.assertEqual("clean", self.clean_check(top))):
            os.utime(top / ".git/index", (OLD, OLD))
            check()

    def loop_functions(self, *names):
        text = (self.skills / LOOP).read_text()
        plain = re.search(r"^G\(\) \{.*\}", text, re.M).group(0)
        pre = re.search(r"^GIT_PRE=\(.*\)$", text, re.M).group(0)
        body = "\n".join(re.search(rf"^{name}\(\) \{{.*?^\}}$", text, re.M | re.S).group(0) for name in names)
        return (f"set -euo pipefail\n{pre}\n{plain}\n{body}\n"
                "RUN_DIR=$1 PLUGIN_ROOT=$2 TOP=$3 WT_ROOT=$1/wts RUN_ID=r SEQ=0 SEL_WT= DEF_SHA=$4 WORKTREE_ADD_TIMEOUT=60 GIT_ENV=() NET_ENV=()\n"
                "GIT_ENV_SH=$PLUGIN_ROOT/skills/do-task/scripts/diff-snapshot.sh\n"
                "die() { echo \"die:$*\" >&2; exit \"$1\"; }\nverify_environment() { :; }\n"
                "check_state_ignored() { :; }\nprepare_reviews_dir() { exit 0; }\n")

    def test_loop_worktrees_do_not_run_configured_programs(self):
        top = self.repo("plain")
        program = support_git.ConfiguredProgram(self.base)
        if not program.armed(self.base, self.env):
            self.skipTest("この git は、設定の hook を動かさない")
        self.git(top, "config", "filter.up.smudge", "tr a-z A-Z")
        self.git(top, "config", "filter.up.clean", "tr A-Z a-z")
        (top / ".gitattributes").write_text("u filter=up\n")
        (top / "u").write_text("abc\n")
        self.git(top, "add", ".")
        self.git(top, "commit", "-qm", "u")
        program.configure(top, self.env)
        program.reset()
        args = ["x", str(self.base), str(self.skills.parent), str(top), self.git(top, "rev-parse", "HEAD")]
        program.reset()
        head = self.loop_functions("run_detached", "net_git", "make_git_env", "remove_worktree", "make_selection_worktree")
        done = subprocess.run(["bash", "-c", head + "make_selection_worktree", *args], env=self.env, capture_output=True, text=True)
        self.assertEqual(0, done.returncode, done.stderr)
        made = self.base / "wts/r-1"
        self.assertEqual("ABC\n", (made / "u").read_text(), "親の filter は残す")
        self.assertFalse(program.ran(), "add")
        self.git(top, "worktree", "unlock", str(made))
        program.reset()
        done = subprocess.run(["bash", "-c", head + 'remove_worktree "$WT_ROOT/r-1"', *args], env=self.env,
                              capture_output=True, text=True)
        self.assertEqual(0, done.returncode, done.stderr)
        self.assertFalse(made.exists())
        self.assertFalse(program.ran(), "remove")

    def test_only_the_new_worktree_may_connect(self):
        """worktree add は、LFS の取り出しが origin から取りに行くので、接続の種類を決めない。ほかは断る。"""
        top = self.repo("plain")
        recorded = support_git.RecordedEnvironment(self.base, shutil.which("git"))
        env = {**self.env, "PATH": recorded.path}
        args = ["x", str(self.base), str(self.skills.parent), str(top), self.git(top, "rev-parse", "HEAD")]
        head = self.loop_functions("run_detached", "net_git", "make_git_env", "make_selection_worktree")
        done = subprocess.run(["bash", "-c", head + 'G -C "$TOP" rev-parse HEAD >/dev/null; make_selection_worktree', *args],
                              env=env, capture_output=True, text=True)
        self.assertEqual(0, done.returncode, done.stderr)
        seen = [item for item in recorded.seen() if item[0] in ("rev-parse", "worktree")]
        self.assertEqual([["rev-parse", "none", "unset"]], [item for item in seen if item[0] == "rev-parse"][:1])
        added = [item for item in seen if item[0] == "worktree"]
        self.assertEqual(["unset"], [item[1] for item in added])
        self.assertNotEqual("unset", added[0][2])

    def head_clean(self, state):
        found = []

        def walk(value):
            if isinstance(value, dict):
                if "head_clean" in value:
                    found.append(value["head_clean"])
                for item in value.values():
                    walk(item)
            elif isinstance(value, list):
                for item in value:
                    walk(item)
        walk(state)
        return found

    def test_environment_is_not_visible_to_configuration_readers(self):
        top = self.repo("plain")
        done, state = self.snapshot(top)
        self.assertEqual(0, done.returncode, done.stderr)
        self.assertNotIn("alternateRefsCommand", json.dumps(state))
        self.assertNotIn("showsignature", json.dumps(state).lower())

    def test_broken_helper_output_stops_both_readers(self):
        top = self.repo("plain")
        helper = self.skills / HELPER
        helper.write_text("printf '%s\\0' " + " ".join(GOOD) + "\n")
        self.assertEqual(0, self.snapshot(top)[0].returncode)
        self.assertEqual("clean", self.clean_check(top))
        for name, body in BROKEN.items():
            with self.subTest(name=name):
                helper.write_text(body + "\n")
                done, state = self.snapshot(top)
                self.assertNotEqual(0, done.returncode)
                self.assertIsNone(state)
                self.assertIn("git に渡す環境", done.stderr)
                self.assertEqual("dirty:(git に渡す環境を作れない)", self.clean_check(top))
        helper.unlink()
        self.assertNotEqual(0, self.snapshot(top)[0].returncode)
        self.assertEqual("dirty:(git に渡す環境を作れない)", self.clean_check(top))

    def test_existing_pairs_are_continued(self):
        top = self.repo("plain")
        self.env.update({"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "user.name", "GIT_CONFIG_VALUE_0": "z"})
        done, _ = self.snapshot(top)
        self.assertEqual(0, done.returncode, done.stderr)


if __name__ == "__main__":
    unittest.main()
