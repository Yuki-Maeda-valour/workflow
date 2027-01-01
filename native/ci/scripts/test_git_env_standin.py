"""git に渡す環境を作る補助の代用品(git_env_standin.py)が、本物(`diff-snapshot.sh --git-env`)と同じ組を出すことの検査。

本物は bash 4.0 以上を要るので、Linux の検査(policy のジョブ)で流す。
"""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

CI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CI))
import git_env_standin as standin  # noqa: E402

REAL = CI.parents[1] / "plugins/dev-workflow/skills/do-task/scripts/diff-snapshot.sh"
SAFE = ["-c", "core.hooksPath=/dev/null", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgSign=false"]


class StandinTests(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory(prefix="git-env-standin-")
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name)
        (self.root / "home").mkdir()
        self.env = {"PATH": os.environ["PATH"], "HOME": str(self.root / "home"), "GIT_CONFIG_NOSYSTEM": "1"}
        self.bash = standin.write_bash(self.root)
        self.script = self.root / "diff-snapshot.sh"
        standin.write_script(self.script)
        self.repo = self.make("repo")

    def make(self, name):
        path = self.root / name
        self.git(self.root, "init", "-q", "-b", "main", str(path))
        return path

    def git(self, cwd, *args):
        subprocess.run(["git", *SAFE, *args], cwd=cwd, env=self.env, check=True, stdin=subprocess.DEVNULL, capture_output=True)

    def answers(self, *flags, cwd=None, env=None):
        """本物・`bash` の代わり・写しの隣に置く代用品の答え。"""
        command = ["--git-env", "--cwd", str(cwd or self.repo), *flags]
        return [subprocess.run([*start, *command], env={**self.env, **(env or {})}, stdin=subprocess.DEVNULL, capture_output=True,
                               timeout=60) for start in (["bash", str(REAL)], [str(self.bash), str(REAL)], ["/bin/bash", str(self.script)])]

    def same(self, *flags, refused=False, **options):
        real, *made = self.answers(*flags, **options)
        for answer in made:
            self.assertEqual((answer.returncode, answer.stdout), (real.returncode, real.stdout))
        self.assertEqual(real.returncode != 0, refused, real.stderr)
        return real.stdout

    def test_plain_repository_and_each_flag(self):
        for flags in ([], ["--with-filters"], ["--with-submodules"], ["--merge-branch", "main"], ["--net"],
                      ["--with-filters", "--merge-branch", "a.b", "--net"]):
            with self.subTest(flags):
                self.same(*flags)

    def test_names_written_in_the_configuration(self):
        for key, value in (("hook.mine.command", "true"), ("hook.pre-commit.command", "true"), ("hook.a.b.event", "x"),
                           ("filter.zip.clean", "gzip"), ("filter.lfs.clean", "other"), ("lfs.url", "x")):
            self.git(self.repo, "config", key, value)
        self.git(self.repo, "config", "--global", "filter.home.clean", "cat")
        self.assertIn(b"hook.mine.enabled", self.same())
        answer = self.same("--with-filters")
        self.assertIn(b"filter.zip.clean", answer)
        self.assertIn(b"filter.lfs.clean", answer)
        self.assertNotIn(b"filter.home", answer)

    def test_standard_lfs_is_kept_unless_extended(self):
        for name, value in (("clean", "git-lfs clean -- %f"), ("smudge", "git-lfs smudge --skip -- %f"),
                            ("process", "git-lfs filter-process"), ("required", "true")):
            self.git(self.repo, "config", "filter.lfs." + name, value)
        self.assertNotIn(b"filter.lfs", self.same("--with-filters"))
        self.git(self.repo, "config", "lfs.extension.x.clean", "y")
        self.assertIn(b"filter.lfs", self.same("--with-filters"))

    def test_inner_repositories(self):
        inner, deep = self.make("inner"), self.make("deep")
        self.git(deep, "commit", "-q", "--allow-empty", "-m", "x")
        self.git(inner, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(deep), "deep")
        self.git(inner, "commit", "-q", "-m", "x")
        self.git(self.repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(inner), "in ner")
        self.git(self.repo, "-c", "protocol.file.allow=always", "submodule", "update", "-q", "--init", "--recursive")
        self.git(self.repo / "in ner" / "deep", "config", "hook.deep.command", "true")
        self.git(self.repo / "in ner", "config", "filter.f.clean", "cat")
        answer = self.same("--with-submodules")
        self.assertIn(b"hook.deep.enabled", answer)
        self.assertIn(b"filter.f.clean", answer)
        self.assertNotIn(b"hook.deep.enabled", self.same())
        (self.repo / "sub").mkdir()
        self.same("--with-submodules", cwd=self.repo / "sub")

    def test_connections_and_starting_number(self):
        for env in ({"GIT_ALLOW_PROTOCOL": "ssh:file"}, {"GIT_ALLOW_PROTOCOL": ""}, {"GIT_PROTOCOL_FROM_USER": "0"},
                    {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "hook.env.command", "GIT_CONFIG_VALUE_0": "true"}):
            with self.subTest(env):
                self.same("--net", env=env)
        self.git(self.repo, "config", "protocol.allow", "User")
        self.same("--net")
        self.same("--net", env={"GIT_PROTOCOL_FROM_USER": "0"})
        self.git(self.repo, "config", "protocol.https.allow", "never")
        self.assertTrue(self.same("--net").endswith(b"GIT_ALLOW_PROTOCOL=ssh\0"))

    def test_refusals_give_no_answer(self):
        self.same(cwd=self.root / "home", refused=True)
        self.same(cwd=self.root / "missing", refused=True)
        for env in ({"GIT_DIR": str(self.repo / ".git")}, {"GIT_CONFIG_COUNT": "x"}, {"GIT_CONFIG_COUNT": "12345"}):
            with self.subTest(env):
                self.same(env=env, refused=True)
        (self.repo / ".git/config").write_text("[broken\n")
        self.same(refused=True)

    def test_git_gets_the_same_environment(self):
        """写しの隣に置く代用品が、本物と同じ変数を git に渡すこと(`_` は有無だけ)。Python が起動の時に LC_CTYPE を足さず、SHLVL も同じ。
        `bash` の代わり(`/bin/sh` が起動する)は、SHLVL と `_` を付けない sh があるので、LC_CTYPE だけを見る。"""
        log, tools = self.root / "log", self.root / "tools"
        tools.mkdir()
        (tools / "git").write_text(f'#!{sys.executable} -ISB\nimport os, sys\nwith open({str(log)!r}, "ab") as out:\n'
                                   '    out.write(b"\\0".join(sorted(b"_" if k == b"_" else k + b"=" + v for k, v in os.environb.items())) + b"\\n")\n'
                                   f'os.execv({shutil.which("git")!r}, ["git", *sys.argv[1:]])\n')
        (tools / "git").chmod(0o755)
        for more in ({}, {"LC_CTYPE": "en_US.UTF-8", "SHLVL": "4"}):
            seen = []
            for start in (["bash", str(REAL)], ["/bin/bash", str(self.script)], [str(self.bash), str(REAL)]):
                done = subprocess.run([*start, "--git-env", "--cwd", str(self.repo)], stdin=subprocess.DEVNULL, capture_output=True, timeout=60,
                                      env={**self.env, **more, "PATH": f"{tools}:{self.env['PATH']}"})
                self.assertEqual(done.returncode, 0, done.stderr)
                first = log.read_bytes().split(b"\n")[0].split(b"\0")
                seen.append([entry for entry in first if not entry.startswith(b"GIT_CONFIG_")])
                log.unlink()
            with self.subTest(more):
                self.assertEqual(seen[1], seen[0])
                self.assertEqual(*([entry for entry in side if entry.startswith(b"LC_")] for side in (seen[0], seen[2])))

    def test_other_commands_reach_the_real_shell(self):
        done = subprocess.run([str(self.bash), "-c", 'printf "%s" "$1"', "x", "a b"], capture_output=True, check=True)
        self.assertEqual(done.stdout, b"a b")

    def test_linux_without_bash_4_fails_and_mac_uses_the_standin(self):
        with mock.patch.dict(os.environ, {standin.SIMULATE: ""}), mock.patch.object(standin, "bash_is_4", return_value=False):
            with self.assertRaises(RuntimeError):
                standin.needed("linux")
            self.assertTrue(standin.needed("darwin"))
            self.assertEqual(standin.exit_code(0), 0)
        with mock.patch.dict(os.environ, {standin.SIMULATE: ""}), mock.patch.object(standin, "bash_is_4", return_value=True):
            self.assertFalse(standin.needed("darwin"))
        with mock.patch.dict(os.environ, {standin.SIMULATE: "1"}):
            self.assertTrue(standin.needed("linux"))
            self.assertEqual([standin.exit_code(0), standin.exit_code(1)], [standin.SIMULATED_CODE, 1])


if __name__ == "__main__":
    unittest.main()
