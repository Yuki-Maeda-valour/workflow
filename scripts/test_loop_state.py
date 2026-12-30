"""Focused normal and attack regressions for loop-state.py."""
from __future__ import annotations

import json
import os
import pathlib
import socket
import subprocess
import tempfile
import importlib.util
import unittest
import ctypes
import contextlib
import hashlib
import types
from unittest import mock


SCRIPT = pathlib.Path(__file__).parents[1] / "plugins/dev-workflow/skills/ship-task/scripts/loop-state.py"
SPEC = importlib.util.spec_from_file_location("loop_state_test_module", SCRIPT)
assert SPEC and SPEC.loader
LOOP_STATE = importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(LOOP_STATE)
# support_git.QUIET と同じ。native/ci/check_loop_state.py が scripts/ を読み込みの場所に入れずにこのファイルを読み込むので、
# import しないで書く。同じことは test_support_git.py が確かめる。
QUIET = ("-c", "maintenance.auto=false", "-c", "gc.auto=0", "-c", "maintenance.autoDetach=false")


class LoopStateTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.temp.name) / "repo"; self.root.mkdir()
        self.git("init", "-q"); self.git("config", "user.email", "test@example.invalid"); self.git("config", "user.name", "test")
        (self.root / "tracked").write_text("one")
        (self.root / ".gitignore").write_text("ignored\n")
        (self.root / "ignored").write_text("ignored")
        (self.root / ".env").write_text("secret")
        self.git("add", "tracked", ".gitignore"); self.git("commit", "-qm", "base")
        self.common = self.git("rev-parse", "--path-format=absolute", "--git-common-dir").stdout.decode().strip()
        self.admin = self.git("rev-parse", "--path-format=absolute", "--git-dir").stdout.decode().strip()

    def tearDown(self) -> None: self.temp.cleanup()
    def git(self, *args: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(["git", "-C", str(self.root), *QUIET, *args], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    def snap(self, name: str, secret_patterns_from: str = "", fresh_config_baseline: bool = False,
             stop_control: tuple[str, str, tuple[str, ...]] | None = None,
             **limits: int) -> subprocess.CompletedProcess[bytes]:
        args = ["python3", str(SCRIPT), "snapshot", "--out", str(self.root.parent / name), "--top", str(self.root),
                "--common", self.common, "--repo-admin", self.admin]
        if secret_patterns_from:
            args += ["--secret-patterns-from", str(self.root.parent / secret_patterns_from)]
        if fresh_config_baseline:
            args += ["--fresh-config-baseline"]
        if stop_control is not None:
            worktree, rel, new_dirs = stop_control
            args += ["--stop-control-worktree", worktree, "--stop-control-rel", rel]
            for directory in new_dirs:
                args += ["--stop-control-new-dir", directory]
        for key, value in limits.items(): args += ["--" + key.replace("_", "-"), str(value)]
        return subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    def compare(self, a: str, b: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(["python3", str(SCRIPT), "compare", "--before", str(self.root.parent / a), "--after", str(self.root.parent / b)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def derive_removed(self, source: str, out: str, removed: pathlib.Path,
                       own: pathlib.Path | None = None) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(["python3", str(SCRIPT), "derive-removed-worktree",
                               "--state", str(self.root.parent / source), "--out", str(self.root.parent / out),
                               "--removed-worktree", str(removed), "--own-worktree", str(own or removed)],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def preflight(self, name: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(["python3", str(SCRIPT), "preflight", "--state", str(self.root.parent / name),
                               "--top", str(self.root), "--common", self.common, "--repo-admin", self.admin],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def digest(self, name: str, **limits: int) -> subprocess.CompletedProcess[bytes]:
        args = ["python3", str(SCRIPT), "state-digest", "--state", str(self.root.parent / name)]
        for key, value in limits.items(): args += ["--" + key.replace("_", "-"), str(value)]
        return subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=3)

    def changed(self, mutate) -> subprocess.CompletedProcess[bytes]:
        self.assertEqual(0, self.snap("before.json").returncode)
        mutate()
        self.assertEqual(0, self.snap("after.json").returncode)
        result = self.compare("before.json", "after.json")
        self.assertEqual(1, result.returncode, result.stdout.decode() + result.stderr.decode())
        return result

    def test_normal_snapshot_is_stable_and_secret_is_metadata_only(self) -> None:
        first = self.snap("a.json")
        self.assertEqual(0, first.returncode, first.stderr.decode())
        self.assertEqual(0, self.snap("b.json").returncode)
        self.assertEqual(0, self.compare("a.json", "b.json").returncode)
        state = json.loads((self.root.parent / "a.json").read_text())
        secret = next(item for item in state["worktree_contents"][0]["files"] if item["path"] == ".env")
        self.assertTrue(secret["secret"])
        self.assertNotIn("sha256", secret)

    def test_stop_control_only_normalizes_the_initially_absent_empty_leaf_chain(self) -> None:
        control = (str(self.root), ".claude/loop.stop", (".claude",))
        self.assertEqual(0, self.snap("stop-base.json", stop_control=control).returncode)
        state = json.loads((self.root.parent / "stop-base.json").read_text())
        self.assertEqual({"worktree": str(self.root), "rel": ".claude/loop.stop", "new_dirs": [".claude"]},
                         state["stop_control"])
        (self.root / ".claude").mkdir(); (self.root / ".claude/loop.stop").write_text("")
        self.assertEqual(0, self.snap("stop-empty.json", "stop-base.json", stop_control=control).returncode)
        self.assertEqual(0, self.compare("stop-base.json", "stop-empty.json").returncode)
        # Restart plumbing may restore only the exact descriptor from the
        # bounded held state.  The shell passes this to snapshot before it
        # observes the now-existing control leaf.
        held = subprocess.run(["python3", str(SCRIPT), "stop-control", "--state", str(self.root.parent / "stop-base.json")],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(0, held.returncode, held.stderr.decode())
        self.assertEqual([str(self.root), ".claude/loop.stop", ".claude"],
                         [part.decode() for part in held.stdout.split(b"\0") if part])
        broken = json.loads((self.root.parent / "stop-base.json").read_text())
        broken["stop_control"] = {"worktree": str(self.root), "rel": "../other", "new_dirs": []}
        (self.root.parent / "stop-broken.json").write_text(json.dumps(broken))
        invalid = subprocess.run(["python3", str(SCRIPT), "stop-control", "--state", str(self.root.parent / "stop-broken.json")],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(20, invalid.returncode)
        self.assertEqual(b"", invalid.stdout)
        # A nonempty control file is visible but never content-hashed while the
        # loop is deciding whether to stop.
        (self.root / ".claude/loop.stop").write_text("stop\n")
        self.assertEqual(0, self.snap("stop-nonempty.json", "stop-base.json", stop_control=control).returncode)
        nonempty = json.loads((self.root.parent / "stop-nonempty.json").read_text())
        row = next(item for item in nonempty["worktree_contents"][0]["files"] if item["path"] == ".claude/loop.stop")
        self.assertNotIn("sha256", row)
        self.assertEqual(1, self.compare("stop-base.json", "stop-nonempty.json").returncode)
        # The missing-chain exception has no wildcard effect: a sibling makes
        # the empty leaf visible as a normal worktree change.
        (self.root / ".claude/loop.stop").write_text(""); (self.root / ".claude/sibling").write_text("x")
        self.assertEqual(0, self.snap("stop-sibling.json", "stop-base.json", stop_control=control).returncode)
        self.assertEqual(1, self.compare("stop-base.json", "stop-sibling.json").returncode)

    def test_stop_control_rejects_existing_leaf_and_prior_descriptor_substitution(self) -> None:
        (self.root / "README.stop").write_text("")
        existing = (str(self.root), "README.stop", ())
        self.assertEqual(20, self.snap("existing-stop.json", stop_control=existing).returncode)
        control = (str(self.root), "new.stop", ())
        self.assertEqual(0, self.snap("control-base.json", stop_control=control).returncode)
        changed = (str(self.root), "other.stop", ())
        result = self.snap("control-tampered.json", "control-base.json", stop_control=changed)
        self.assertEqual(20, result.returncode)
        self.assertIn("停止ファイルの基準".encode(), result.stderr)
        # A completed-run boundary deliberately establishes a new control
        # plan.  It is not an in-flight exemption and still requires the new
        # leaf to be absent.
        self.assertEqual(0, self.snap("control-fresh.json", "control-base.json",
                                     fresh_config_baseline=True, stop_control=changed).returncode)

    def test_stop_control_overrides_secret_classification_without_hashing(self) -> None:
        control = (str(self.root), ".env", ())
        (self.root / ".env").unlink()
        self.assertEqual(0, self.snap("secret-stop-base.json", stop_control=control).returncode)
        (self.root / ".env").write_text("")
        self.assertEqual(0, self.snap("secret-stop-empty.json", "secret-stop-base.json", stop_control=control).returncode)
        self.assertEqual(0, self.compare("secret-stop-base.json", "secret-stop-empty.json").returncode)
        (self.root / ".env").write_text("never hash this control contents")
        self.assertEqual(0, self.snap("secret-stop-nonempty.json", "secret-stop-base.json", stop_control=control).returncode)
        row = next(item for item in json.loads((self.root.parent / "secret-stop-nonempty.json").read_text())
                   ["worktree_contents"][0]["files"] if item["path"] == ".env")
        self.assertNotIn("sha256", row); self.assertNotIn("secret", row)

    def test_preflight_checks_held_graph_before_startup_git(self) -> None:
        self.assertEqual(0, self.snap("preflight.json").returncode)
        self.assertEqual(0, self.preflight("preflight.json").returncode)
        target = self.root.parent / "would-be-include"; target.write_text("[x]\nsecret = never-read\n")
        config = pathlib.Path(self.common) / "config"
        with config.open("a") as fh:
            fh.write(f"\n[include]\n\tpath = {target}\n")
        result = self.preflight("preflight.json")
        self.assertEqual(20, result.returncode)
        self.assertIn("config".encode(), result.stderr)
        self.assertNotIn(b"secret = never-read", result.stderr)

    def test_prior_secret_patterns_keep_each_existing_worktree_metadata_only(self) -> None:
        other = self.root.parent / "human"
        self.git("worktree", "add", "-q", "--detach", str(other), "HEAD")
        (other / ".claude").mkdir()
        (other / ".claude/project-profile.yml").write_text("secret_paths: [private.txt]\n")
        (other / "private.txt").write_text("must never become a snapshot hash\n")
        self.assertEqual(0, self.snap("secret-a.json").returncode)
        (other / ".claude/project-profile.yml").write_text("secret_paths: []\n")
        self.assertEqual(0, self.snap("secret-b.json", secret_patterns_from="secret-a.json").returncode)
        state = json.loads((self.root.parent / "secret-b.json").read_text())
        files = next(row["files"] for row in state["worktree_contents"] if row["path"] == str(other))
        private = next(row for row in files if row["path"] == "private.txt")
        self.assertTrue(private["secret"]); self.assertNotIn("sha256", private)
        patterns = next(row["patterns"] for row in state["secret_patterns"] if row["path"] == str(other))
        self.assertIn("private.txt", patterns)
        # A different existing worktree contributes its own starting union;
        # no path's profile may widen another path's content observation.
        second = self.root.parent / "human-two"
        self.git("worktree", "add", "-q", "--detach", str(second), "HEAD")
        (second / ".claude").mkdir(); (second / ".claude/project-profile.yml").write_text("secret_paths: [second.txt]\n")
        (second / "second.txt").write_text("second-secret\n")
        self.assertEqual(0, self.snap("secret-c.json", secret_patterns_from="secret-b.json", fresh_config_baseline=True).returncode)
        state = json.loads((self.root.parent / "secret-c.json").read_text())
        two = next(row["files"] for row in state["worktree_contents"] if row["path"] == str(second))
        self.assertTrue(next(row for row in two if row["path"] == "second.txt")["secret"])
        root_files = next(row["files"] for row in state["worktree_contents"] if row["path"] == str(self.root))
        self.assertIn("sha256", next(row for row in root_files if row["path"] == "tracked"))

    def test_new_parent_owned_worktree_keeps_absent_config_root_and_stable_snapshot(self) -> None:
        self.assertEqual(0, self.snap("own-parent-before.json").returncode)
        own = self.root.parent / "parent-owned-worktree"
        self.git("worktree", "add", "-q", "--detach", str(own), "HEAD")
        admin = subprocess.run(["git", "-C", str(own), "rev-parse", "--path-format=absolute", "--git-dir"],
                               check=True, capture_output=True, text=True).stdout.strip()
        def take(name, prior):
            args = ["python3", str(SCRIPT), "snapshot", "--out", str(self.root.parent / name), "--top", str(self.root),
                    "--common", self.common, "--repo-admin", self.admin, "--exclude-worktree", str(own), "--wt-admin", admin,
                    "--secret-patterns-from", str(self.root.parent / prior)]
            return subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        first = take("own-parent-a.json", "own-parent-before.json")
        self.assertEqual(0, first.returncode, first.stderr.decode())
        state = json.loads((self.root.parent / "own-parent-a.json").read_text())
        effective = next(row["effective"] for row in state["worktree_configs"] if row["path"] == str(own))
        own_candidate = next(row for row in effective["candidates"] if row["kind"] == "worktree")
        self.assertEqual("absent", own_candidate["state"])
        second = take("own-parent-b.json", "own-parent-a.json")
        self.assertEqual(0, second.returncode, second.stderr.decode())
        self.assertEqual(0, self.compare("own-parent-a.json", "own-parent-b.json").returncode)
        # The loop creates its fixed task branch after this detached baseline.
        # It must pass preflight while compare() remains the sole authority for
        # the exact allowed branch/ref transition.
        subprocess.run(["git", "-C", str(own), "switch", "-q", "-c", "task/demo"], check=True)
        branched = take("own-parent-c.json", "own-parent-a.json")
        self.assertEqual(0, branched.returncode, branched.stderr.decode())
        compare = subprocess.run(["python3", str(SCRIPT), "compare", "--before", str(self.root.parent / "own-parent-a.json"),
                                  "--after", str(self.root.parent / "own-parent-c.json"), "--self-worktree", str(own),
                                  "--self-ref", "refs/heads/task/demo"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(0, compare.returncode, compare.stdout.decode() + compare.stderr.decode())

    def test_parent_verified_exact_removed_worktree_is_pruned_but_not_other_rows(self) -> None:
        own = self.root.parent / "removed-parent-owned"
        human = self.root.parent / "other-starting-human"
        # This human checkout already exists at the start and must remain in
        # the verified state: it is not hidden by the parent's exact removal.
        self.git("worktree", "add", "-q", "--detach", str(human), "HEAD")
        self.assertEqual(0, self.snap("removed-before.json").returncode)
        self.git("worktree", "add", "-q", "--detach", str(own), "HEAD")
        admin = subprocess.run(["git", "-C", str(own), "rev-parse", "--path-format=absolute", "--git-dir"],
                               check=True, capture_output=True, text=True).stdout.strip()
        with_own = ["python3", str(SCRIPT), "snapshot", "--out", str(self.root.parent / "removed-with-own.json"),
                    "--top", str(self.root), "--common", self.common, "--repo-admin", self.admin,
                    "--exclude-worktree", str(own), "--wt-admin", admin,
                    "--secret-patterns-from", str(self.root.parent / "removed-before.json")]
        self.assertEqual(0, subprocess.run(with_own, stdout=subprocess.PIPE, stderr=subprocess.PIPE).returncode)
        self.git("worktree", "remove", "-f", str(own))
        final = ["python3", str(SCRIPT), "snapshot", "--out", str(self.root.parent / "removed-final.json"),
                 "--top", str(self.root), "--common", self.common, "--repo-admin", self.admin,
                 "--exclude-worktree", str(own), "--wt-admin", "-",
                 "--secret-patterns-from", str(self.root.parent / "removed-with-own.json"),
                 "--removed-parent-worktree", str(own)]
        result = subprocess.run(final, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(0, result.returncode, result.stderr.decode())
        state = json.loads((self.root.parent / "removed-final.json").read_text())
        paths = {row["path"] for row in state["worktree_configs"]}
        self.assertNotIn(str(own), paths); self.assertIn(str(human), paths)
        # A verified after-state is projected before the final observation.
        # It keeps every human row, and a later human write is therefore a
        # strict mismatch instead of a new last-verified baseline.
        raw_before = (self.root.parent / "removed-with-own.json").read_bytes()
        projected = self.derive_removed("removed-with-own.json", "removed-expected.json", own)
        self.assertEqual(0, projected.returncode, projected.stderr.decode())
        self.assertEqual(raw_before, (self.root.parent / "removed-with-own.json").read_bytes())
        self.assertEqual(0, self.compare("removed-expected.json", "removed-final.json").returncode)
        (human / "tracked").write_text("late persistent human change")
        self.assertEqual(0, self.snap("removed-late.json", "removed-expected.json").returncode)
        self.assertEqual(1, self.compare("removed-expected.json", "removed-late.json").returncode)
        wrong_own = self.derive_removed("removed-with-own.json", "removed-wrong-own.json", own, human)
        self.assertEqual(20, wrong_own.returncode)
        # A direct, broad attempt to hide the surviving human checkout has no
        # parent-removal evidence and is rejected.
        final[-1] = str(human)
        self.assertEqual(20, subprocess.run(final, stdout=subprocess.PIPE, stderr=subprocess.PIPE).returncode)

    def test_new_parent_owned_worktree_accepts_only_git_copied_known_config_root(self) -> None:
        # Git copies the primary worktree's config.worktree into a newly added
        # linked admin when extensions.worktreeConfig is enabled.  That is a
        # normal loop-owned transition, but a present arbitrary/link root is
        # not a new trust source.
        self.git("config", "extensions.worktreeConfig", "true")
        self.git("config", "--worktree", "demo.value", "held")
        self.assertEqual(0, self.snap("own-copy-before.json").returncode)
        own = self.root.parent / "parent-owned-copied-config"
        self.git("worktree", "add", "-q", "--detach", str(own), "HEAD")
        admin = subprocess.run(["git", "-C", str(own), "rev-parse", "--path-format=absolute", "--git-dir"],
                               check=True, capture_output=True, text=True).stdout.strip()
        own_config = pathlib.Path(admin) / "config.worktree"
        self.assertTrue(own_config.is_file())
        args = ["python3", str(SCRIPT), "snapshot", "--out", str(self.root.parent / "own-copy-ok.json"),
                "--top", str(self.root), "--common", self.common, "--repo-admin", self.admin,
                "--exclude-worktree", str(own), "--wt-admin", admin,
                "--secret-patterns-from", str(self.root.parent / "own-copy-before.json")]
        accepted = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(0, accepted.returncode, accepted.stderr.decode())
        state = json.loads((self.root.parent / "own-copy-ok.json").read_text())
        effective = next(row["effective"] for row in state["worktree_configs"] if row["path"] == str(own))
        candidate = next(row for row in effective["candidates"] if row["kind"] == "worktree")
        self.assertEqual("present", candidate["state"])
        own_config.write_text("[demo]\nvalue = replaced\n")
        rejected = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(20, rejected.returncode)
        self.assertIn(b"config", rejected.stderr)

    def test_new_parent_owned_worktree_accepts_config_copy_from_linked_starting_admin(self) -> None:
        # `git worktree add` inherits config.worktree from the checkout that
        # issued it.  A linked human checkout therefore is the exact held
        # source, rather than common/config.worktree.
        self.git("config", "extensions.worktreeConfig", "true")
        human = self.root.parent / "human-copy-source"
        self.git("worktree", "add", "-q", "--detach", str(human), "HEAD")
        subprocess.run(["git", "-C", str(human), "config", "--worktree", "demo.value", "human-held"], check=True)
        human_admin = subprocess.run(["git", "-C", str(human), "rev-parse", "--path-format=absolute", "--git-dir"],
                                     check=True, capture_output=True, text=True).stdout.strip()
        before = self.root.parent / "linked-copy-before.json"
        baseline = ["python3", str(SCRIPT), "snapshot", "--out", str(before), "--top", str(human),
                    "--common", self.common, "--repo-admin", human_admin]
        self.assertEqual(0, subprocess.run(baseline, stdout=subprocess.PIPE, stderr=subprocess.PIPE).returncode)
        own = self.root.parent / "linked-copy-own"
        subprocess.run(["git", "-C", str(human), "worktree", "add", "-q", "--detach", str(own), "HEAD"], check=True)
        own_admin = subprocess.run(["git", "-C", str(own), "rev-parse", "--path-format=absolute", "--git-dir"],
                                   check=True, capture_output=True, text=True).stdout.strip()
        human_config = pathlib.Path(human_admin) / "config.worktree"
        own_config = pathlib.Path(own_admin) / "config.worktree"
        self.assertTrue(human_config.is_file()); self.assertTrue(own_config.is_file())
        self.assertEqual(human_config.read_bytes(), own_config.read_bytes())
        after = self.root.parent / "linked-copy-after.json"
        current = ["python3", str(SCRIPT), "snapshot", "--out", str(after), "--top", str(human),
                   "--common", self.common, "--repo-admin", human_admin, "--exclude-worktree", str(own),
                   "--wt-admin", own_admin, "--secret-patterns-from", str(before)]
        result = subprocess.run(current, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(0, result.returncode, result.stderr.decode())
        own_config.write_text("[demo]\nvalue = replacement\n")
        rejected = subprocess.run(current, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(20, rejected.returncode)
        self.assertIn(b"config", rejected.stderr)

    def test_new_parent_owned_worktree_rejects_present_config_root_without_opening_it(self) -> None:
        self.assertEqual(0, self.snap("own-root-before.json").returncode)
        own = self.root.parent / "parent-owned-root-attack"
        self.git("worktree", "add", "-q", "--detach", str(own), "HEAD")
        admin = subprocess.run(["git", "-C", str(own), "rev-parse", "--path-format=absolute", "--git-dir"],
                               check=True, capture_output=True, text=True).stdout.strip()
        secret = self.root.parent / "own-root-secret"; secret.write_text("[demo]\nvalue = never-open\n")
        pathlib.Path(admin, "config.worktree").symlink_to(secret)
        args = LOOP_STATE.argparse.Namespace(out=str(self.root.parent / "unused.json"), top=str(self.root), common=self.common,
                                             repo_admin=self.admin, wt_admin=admin, exclude_worktree=str(own),
                                             secret_patterns_from=str(self.root.parent / "own-root-before.json"),
                                             fresh_config_baseline=False, max_items=10_000, max_bytes=10_000_000,
                                             max_file_bytes=1_000_000, max_seconds=10)
        libc = ctypes.CDLL(None, use_errno=True); watch_fd = libc.inotify_init1(os.O_NONBLOCK)
        self.assertGreaterEqual(watch_fd, 0)
        self.assertGreaterEqual(libc.inotify_add_watch(watch_fd, os.fsencode(secret), 1 | 32), 0)
        try:
            with self.assertRaisesRegex(LOOP_STATE.Stop, "config 候補"):
                LOOP_STATE.snapshot(args)
        finally:
            try: events = os.read(watch_fd, 65536)
            except BlockingIOError: events = b""
            os.close(watch_fd)
        self.assertEqual(b"", events)

    def test_secret_union_follows_human_worktree_move_at_fresh_boundary(self) -> None:
        other = self.root.parent / "human-move"
        self.git("worktree", "add", "-q", "--detach", str(other), "HEAD")
        (other / ".claude").mkdir(); (other / ".claude/project-profile.yml").write_text("secret_paths: [private.txt]\n")
        (other / "private.txt").write_text("must remain metadata-only\n")
        self.assertEqual(0, self.snap("move-a.json").returncode)
        moved = self.root.parent / "human-moved"
        self.git("worktree", "move", str(other), str(moved))
        (moved / ".claude/project-profile.yml").write_text("secret_paths: []\n")
        # A normal completed-run boundary permits the human move, but carries
        # that checkout's union via its stable Git admin directory.
        self.assertEqual(0, self.snap("move-b.json", secret_patterns_from="move-a.json", fresh_config_baseline=True).returncode)
        state = json.loads((self.root.parent / "move-b.json").read_text())
        files = next(row["files"] for row in state["worktree_contents"] if row["path"] == str(moved))
        private = next(row for row in files if row["path"] == "private.txt")
        self.assertTrue(private["secret"]); self.assertNotIn("sha256", private)
        # The same move during a child run has no trusted path baseline and is
        # stopped before profile or worktree content observation.
        self.assertEqual(20, self.snap("move-c.json", secret_patterns_from="move-a.json").returncode)

    def test_ref_and_ignored_file_attacks_are_detected(self) -> None:
        self.assertEqual(0, self.snap("a.json").returncode)
        self.git("branch", "other")
        (self.root / "ignored").write_text("changed")
        self.assertEqual(0, self.snap("b.json").returncode)
        changed = self.compare("a.json", "b.json")
        self.assertEqual(1, changed.returncode)
        self.assertIn(b"refs", changed.stdout)
        self.assertIn(b"worktree_contents", changed.stdout)

    def test_old_state_and_file_limit_fail_closed(self) -> None:
        (self.root.parent / "old.json").write_text("{}")
        self.assertEqual(0, self.snap("new.json").returncode)
        self.assertEqual(1, self.compare("old.json", "new.json").returncode)
        self.assertEqual(20, self.snap("limited.json", max_file_bytes=1).returncode)

    def test_linked_worktree_effective_config_change_is_detected(self) -> None:
        other = self.root.parent / "human"
        self.git("config", "extensions.worktreeConfig", "true")
        self.git("worktree", "add", "-q", "--detach", str(other), "HEAD")
        subprocess.run(["git", "-C", str(other), "config", "--worktree", "demo.value", "one"], check=True)
        first = self.snap("config-a.json")
        self.assertEqual(0, first.returncode, first.stderr.decode())
        subprocess.run(["git", "-C", str(other), "config", "--worktree", "demo.value", "two"], check=True)
        second = self.snap("config-b.json")
        self.assertEqual(0, second.returncode, second.stderr.decode())
        changed = self.compare("config-a.json", "config-b.json")
        self.assertEqual(1, changed.returncode)
        self.assertIn(b"worktree_configs", changed.stdout)

    def test_all_ref_kinds_and_symbolic_target_changes_are_detected(self) -> None:
        cases = (
            ("branch", lambda: self.git("branch", "other")),
            ("tag", lambda: self.git("tag", "v-test")),
            ("note", lambda: self.git("notes", "add", "-m", "note", "HEAD")),
            ("custom", lambda: self.git("update-ref", "refs/test/custom", "HEAD")),
            ("symref", lambda: self.git("symbolic-ref", "refs/test/alias", "refs/heads/master")),
        )
        for label, mutate in cases:
            with self.subTest(label=label):
                # A fresh repository avoids an earlier ref deliberately becoming
                # part of the next normal baseline.
                self.tearDown(); self.setUp()
                self.changed(mutate)

    def test_existing_worktree_files_index_lock_head_and_removal_are_detected(self) -> None:
        other = self.root.parent / "human"
        self.git("worktree", "add", "-q", "--detach", str(other), "HEAD")
        def modify_index() -> None:
            (other / "tracked").write_text("staged")
            subprocess.run(["git", "-C", str(other), "add", "tracked"], check=True)
        self.changed(modify_index)
        self.tearDown(); self.setUp()
        other = self.root.parent / "human"; self.git("worktree", "add", "-q", "--detach", str(other), "HEAD")
        self.changed(lambda: self.git("worktree", "lock", "--reason", "changed", str(other)))
        self.tearDown(); self.setUp()
        other = self.root.parent / "human"; self.git("worktree", "add", "-q", "--detach", str(other), "HEAD")
        self.changed(lambda: self.git("worktree", "remove", "--force", str(other)))

    def test_linked_worktree_private_refs_are_detected(self) -> None:
        other = self.root.parent / "human"
        self.git("worktree", "add", "-q", "--detach", str(other), "HEAD")
        self.assertEqual(0, self.snap("private-a.json").returncode)
        subprocess.run(["git", "-C", str(other), "update-ref", "refs/worktree/bisect/selftest", "HEAD"], check=True)
        self.assertEqual(0, self.snap("private-b.json").returncode)
        changed = self.compare("private-a.json", "private-b.json")
        self.assertEqual(1, changed.returncode, changed.stdout.decode() + changed.stderr.decode())
        state = json.loads((self.root.parent / "private-b.json").read_text())
        private = next(row for row in state["worktree_configs"] if row["path"] == str(other))["private_refs"]
        self.assertTrue(any(item["path"].endswith("bisect/selftest") for item in private["refs"]))

    def test_tracked_untracked_and_ignored_contents_are_detected(self) -> None:
        for label, mutate in (
            ("tracked", lambda: (self.root / "tracked").write_text("two")),
            ("untracked", lambda: (self.root / "new").write_text("new")),
            ("ignored", lambda: (self.root / "ignored").write_text("changed")),
        ):
            with self.subTest(label=label):
                self.tearDown(); self.setUp(); self.changed(mutate)

    def test_secret_globs_do_not_hash_nested_case_or_directory_contents(self) -> None:
        (self.root / "nested").mkdir(); (self.root / "nested" / ".ENV").write_text("s")
        (self.root / "private").mkdir(); (self.root / "private" / "x").write_text("s")
        (self.root / "vault").mkdir(); (self.root / "vault" / "x").write_text("s")
        calls: list[str] = []; original = LOOP_STATE.hash_at
        def spy(parent, name, before, budget):
            calls.append(name); return original(parent, name, before, budget)
        LOOP_STATE.hash_at = spy
        try:
            entries = LOOP_STATE.tree(str(self.root), [".env", "private/**", "vault/"], LOOP_STATE.Budget(1000, 1000000, 1000000, 10))
        finally:
            LOOP_STATE.hash_at = original
        secrets = {x["path"] for x in entries if x.get("secret")}
        # A directory pattern stops descent once the directory itself is marked,
        # which is stronger than opening a descendant.
        self.assertTrue({".env", "nested/.ENV", "private/x", "vault"} <= secrets)
        self.assertNotIn(".env", calls); self.assertNotIn(".ENV", calls); self.assertNotIn("x", calls)

    def test_double_star_zero_directory_and_secret_directory_metadata(self) -> None:
        (self.root / "key.txt").write_text("secret")
        (self.root / "a").mkdir(); (self.root / "a" / "key.txt").write_text("secret")
        (self.root / "secrets").mkdir(); (self.root / "secrets" / "key").write_text("one")
        self.assertTrue(LOOP_STATE.secret_path("key.txt", ["**/key.txt"]))
        self.assertTrue(LOOP_STATE.secret_path("a/key.txt", ["**/key.txt"]))
        self.assertTrue(LOOP_STATE.secret_path("a/key.txt", ["a/**/key.txt"]))
        calls: list[str] = []; old = LOOP_STATE.hash_at
        LOOP_STATE.hash_at = lambda parent, name, before, budget: (calls.append(name), old(parent, name, before, budget))[1]
        try:
            first = LOOP_STATE.tree(str(self.root), ["**/key.txt", "secrets/"], LOOP_STATE.Budget(1000, 1000000, 1000000, 10))
        finally: LOOP_STATE.hash_at = old
        self.assertNotIn("key.txt", calls); self.assertNotIn("key", calls)
        secret = {x["path"]: x for x in first if x.get("secret")}
        self.assertIn("secrets/key", secret)
        self.assertIn("size", secret["secrets/key"]["meta"])
        (self.root / "secrets" / "key").write_text("longer-changed")
        second = LOOP_STATE.tree(str(self.root), ["**/key.txt", "secrets/"], LOOP_STATE.Budget(1000, 1000000, 1000000, 10))
        self.assertNotEqual(first, second)

    def test_profile_normal_merge_is_allowed_but_secret_duplicate_and_bad_glob_stop(self) -> None:
        profile = self.root / ".claude/project-profile.yml"; profile.parent.mkdir()
        profile.write_text('defaults: &d {quality: strict}\n<<: *d\nsecret_paths: []\n')
        self.assertEqual(0, self.snap("merged.json").returncode)
        profile.write_text('defaults: &d {secret_paths: [private.txt], secret_paths: []}\n<<: *d\n')
        self.assertEqual(20, self.snap("duplicate.json").returncode)
        profile.write_text('secret_paths: ["bad[glob"]\n')
        self.assertEqual(20, self.snap("glob.json").returncode)

    def test_dangling_symbolic_ref_and_common_hooks_info_are_detected(self) -> None:
        self.assertEqual(0, self.snap("refs-a.json").returncode)
        self.git("symbolic-ref", "refs/heads/dangling", "refs/heads/absent")
        self.assertEqual(0, self.snap("refs-b.json").returncode)
        self.assertEqual(1, self.compare("refs-a.json", "refs-b.json").returncode)
        self.tearDown(); self.setUp()
        common = pathlib.Path(self.common); (common / "hooks").mkdir(exist_ok=True)
        (common / "hooks" / "probe").write_text("one")
        (common / "info").mkdir(exist_ok=True); (common / "info" / "exclude").write_text("one")
        self.assertEqual(0, self.snap("admin-a.json").returncode)
        (common / "hooks" / "probe").write_text("two")
        self.assertEqual(0, self.snap("admin-b.json").returncode)
        self.assertEqual(1, self.compare("admin-a.json", "admin-b.json").returncode)

    def test_refs_share_the_snapshot_budget_and_config_diagnostics_remain_actionable(self) -> None:
        self.git("symbolic-ref", "refs/heads/dangling", "refs/heads/absent")
        with self.assertRaises(LOOP_STATE.Stop):
            LOOP_STATE.refs(str(self.root), LOOP_STATE.Budget(1, 10_000_000, 1_000_000, 10))
        self.assertTrue(any(x["name"] == "refs/heads/dangling" for x in LOOP_STATE.refs(
            str(self.root), LOOP_STATE.Budget(1000, 10_000_000, 1_000_000, 10))))
        self.tearDown(); self.setUp()
        self.assertEqual(0, self.snap("diag-a.json").returncode)
        self.git("config", "selftest.added", "yes")
        self.assertEqual(0, self.snap("diag-b.json").returncode)
        result = self.compare("diag-a.json", "diag-b.json")
        self.assertEqual(1, result.returncode)
        self.assertIn("config の内容が変わった(sha256:".encode(), result.stdout)
        self.assertIn("設定値は出さない".encode(), result.stdout)
        self.assertNotIn(b"selftest.added", result.stdout)
        self.assertNotIn(b"=yes", result.stdout)
        forged = json.loads((self.root.parent / "diag-b.json").read_text())
        forged["common_config"]["entry"]["sha256"] = "SECRET-SENTINEL-not-a-digest"
        (self.root.parent / "diag-forged.json").write_text(json.dumps(forged))
        result = self.compare("diag-a.json", "diag-forged.json")
        self.assertEqual(1, result.returncode)
        self.assertNotIn(b"SECRET-SENTINEL", result.stdout)
        self.assertIn("内容は出さない".encode(), result.stdout)

    def test_git_output_and_empty_directory_enumeration_obey_shared_limits(self) -> None:
        # The Git reader must stop while draining stdout, before retaining an
        # unbounded ref listing.  Raising the same caller-owned Budget permits
        # the normal operation.
        for number in range(20):
            self.git("update-ref", f"refs/selftest/many/{number}", "HEAD")
        with self.assertRaises(LOOP_STATE.Stop):
            LOOP_STATE.run_git(str(self.root), "for-each-ref", budget=LOOP_STATE.Budget(1000, 64, 1_000_000, 10))
        self.assertGreater(len(LOOP_STATE.run_git(
            str(self.root), "for-each-ref", budget=LOOP_STATE.Budget(1000, 1_000_000, 1_000_000, 10))), 64)
        # Empty directories have almost no readable file bytes.  Listing them
        # still consumes the item budget before their names are accumulated.
        for number in range(20): (self.root / f"empty-{number}").mkdir()
        with self.assertRaises(LOOP_STATE.Stop):
            LOOP_STATE.tree(str(self.root), [], LOOP_STATE.Budget(5, 1_000_000, 1_000_000, 10))

    def test_fifo_socket_symlink_are_metadata_only_and_do_not_block(self) -> None:
        os.mkfifo(self.root / "pipe")
        sock = socket.socket(socket.AF_UNIX); sock.bind(str(self.root / "sock"))
        try:
            os.symlink("tracked", self.root / "link")
            self.assertEqual(0, self.snap("special-a.json").returncode)
            state = json.loads((self.root.parent / "special-a.json").read_text())
            items = {x["path"]: x for x in state["worktree_contents"][0]["files"]}
            self.assertEqual("fifo", items["pipe"]["kind"]); self.assertEqual("socket", items["sock"]["kind"])
            self.assertEqual("tracked", items["link"]["target"])
            os.unlink(self.root / "link"); os.symlink(".gitignore", self.root / "link")
            self.assertEqual(0, self.snap("special-b.json").returncode)
            self.assertEqual(1, self.compare("special-a.json", "special-b.json").returncode)
        finally:
            sock.close()

    def test_secret_symlink_target_bytes_are_outside_the_metadata_only_boundary(self) -> None:
        # This is the intentional, narrow limit: the symlink object in the
        # worktree is observed, while the bytes of its target outside the
        # worktree are never opened.  It does not claim that a normal file can
        # change while retaining ctime/metadata.
        outside = self.root.parent / "outside-secret"; outside.write_text("one")
        os.symlink(outside, self.root / "secret-link")
        calls: list[str] = []; old = LOOP_STATE.hash_at
        def spy(parent, name, before, budget):
            calls.append(name); return old(parent, name, before, budget)
        LOOP_STATE.hash_at = spy
        try:
            first = LOOP_STATE.tree(str(self.root), ["secret-link"], LOOP_STATE.Budget(1000, 1000000, 1000000, 10))
            outside.write_text("changed outside target")
            second = LOOP_STATE.tree(str(self.root), ["secret-link"], LOOP_STATE.Budget(1000, 1000000, 1000000, 10))
        finally: LOOP_STATE.hash_at = old
        self.assertEqual(first, second)
        self.assertNotIn("secret-link", calls)

    def test_include_and_includeif_sources_are_detected(self) -> None:
        inc = self.root.parent / "shared.inc"; inc.write_text("[demo]\nvalue = one\n")
        self.git("config", "include.path", str(inc))
        self.changed(lambda: inc.write_text("[demo]\nvalue = two\n"))
        self.tearDown(); self.setUp()
        conditional = self.root.parent / "conditional.inc"; conditional.write_text("[demo]\nvalue = one\n")
        key = "includeIf.gitdir:" + str(self.root) + "/.path"
        self.git("config", key, str(conditional))
        self.changed(lambda: conditional.write_text("[demo]\nvalue = two\n"))

    def test_same_inode_include_aliases_keep_each_origin_context(self) -> None:
        # Git accepts both spellings.  They must remain distinct graph nodes:
        # a later hardlink in another directory can resolve nested includes
        # relative to that origin, even when its inode is identical.
        inc = pathlib.Path(self.common) / "inc"; inc.write_text("[demo]\nvalue = normal\n")
        self.git("config", "--add", "include.path", "inc")
        self.git("config", "--add", "include.path", "./inc")
        # The more consequential case is a hardlinked include whose nested
        # relative path is resolved from two different parent directories.
        left = pathlib.Path(self.common) / "left"; right = pathlib.Path(self.common) / "right"
        left.mkdir(); right.mkdir()
        left_config = left / "config"; left_config.write_text("[include]\npath = child\n")
        right_config = right / "config"; os.link(left_config, right_config)
        (left / "child").write_text("[demo]\nvalue = left\n")
        (right / "child").write_text("[demo]\nvalue = right\n")
        self.git("config", "--add", "include.path", "left/config")
        self.git("config", "--add", "include.path", "right/config")
        # The same hardlinked config may also occur on an active include
        # descent.  Its parent directory is the recursion context: this chain
        # is finite and Git normally reaches the distinct terminal file.
        deep = pathlib.Path(self.common) / "deep"; (deep / "next" / "next").mkdir(parents=True)
        deep_config = deep / "config"; deep_config.write_text("[include]\npath = next/config\n")
        os.link(deep_config, deep / "next" / "config")
        (deep / "next" / "next" / "config").write_text("[demo]\nvalue = deep\n")
        self.git("config", "--add", "include.path", "deep/config")
        first = self.snap("aliases-a.json")
        self.assertEqual(0, first.returncode, first.stderr.decode())
        self.assertEqual(0, self.snap("aliases-b.json").returncode)
        self.assertEqual(0, self.compare("aliases-a.json", "aliases-b.json").returncode)
        state = json.loads((self.root.parent / "aliases-a.json").read_text())
        paths = [row["path"] for row in state["config"]["origins"]]
        self.assertIn("config:" + str(inc), paths)
        self.assertIn("config:" + str(pathlib.Path(self.common) / "./inc"), paths)
        self.assertIn("config:" + str(left / "child"), paths)
        self.assertIn("config:" + str(right / "child"), paths)
        self.assertIn("config:" + str(deep / "next" / "next" / "config"), paths)

    def test_held_global_config_link_is_checked_before_normal_git_discovery(self) -> None:
        normal = self.root.parent / "normal-global"; normal.write_text("[demo]\nvalue = normal\n")
        secret = self.root.parent / "secret-global"; secret.write_text("[demo]\nvalue = never-disclose\n")
        link = self.root.parent / "global-link"; os.symlink(normal, link)
        old_global, old_system = os.environ.get("GIT_CONFIG_GLOBAL"), os.environ.get("GIT_CONFIG_NOSYSTEM")
        os.environ["GIT_CONFIG_GLOBAL"] = str(link); os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
        try:
            self.assertEqual(0, self.snap("global-before.json").returncode)
            os.unlink(link); os.symlink(secret, link)
            args = LOOP_STATE.argparse.Namespace(out=str(self.root.parent / "unused.json"), top=str(self.root), common=self.common,
                                                 repo_admin=self.admin, wt_admin="-", exclude_worktree="",
                                                 secret_patterns_from=str(self.root.parent / "global-before.json"),
                                                 fresh_config_baseline=False, max_items=10_000, max_bytes=10_000_000,
                                                 max_file_bytes=1_000_000, max_seconds=10)
            old_run = LOOP_STATE.run_git
            libc = ctypes.CDLL(None, use_errno=True); watch_fd = libc.inotify_init1(os.O_NONBLOCK)
            self.assertGreaterEqual(watch_fd, 0)
            self.assertGreaterEqual(libc.inotify_add_watch(watch_fd, os.fsencode(secret), 1 | 32), 0)
            def no_normal_git(top, *argv, **kwargs):
                if "--file" not in argv:
                    raise AssertionError("ordinary Git ran before held global link rejection")
                return old_run(top, *argv, **kwargs)
            LOOP_STATE.run_git = no_normal_git
            try:
                with self.assertRaises(LOOP_STATE.Stop):
                    LOOP_STATE.snapshot(args)
            finally:
                LOOP_STATE.run_git = old_run
                try: events = os.read(watch_fd, 65536)
                except BlockingIOError: events = b""
                os.close(watch_fd)
            self.assertEqual(b"", events)
        finally:
            if old_global is None: os.environ.pop("GIT_CONFIG_GLOBAL", None)
            else: os.environ["GIT_CONFIG_GLOBAL"] = old_global
            if old_system is None: os.environ.pop("GIT_CONFIG_NOSYSTEM", None)
            else: os.environ["GIT_CONFIG_NOSYSTEM"] = old_system

    def test_explicit_null_global_does_not_probe_home_or_xdg_candidates(self) -> None:
        home = self.root.parent / "null-global-home"; (home / ".config/git").mkdir(parents=True)
        os.mkfifo(home / ".gitconfig")
        os.mkfifo(home / ".config/git/config")
        old_home, old_global, old_system = os.environ.get("HOME"), os.environ.get("GIT_CONFIG_GLOBAL"), os.environ.get("GIT_CONFIG_NOSYSTEM")
        os.environ["HOME"] = str(home); os.environ["GIT_CONFIG_GLOBAL"] = os.devnull; os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
        try:
            self.assertEqual(0, self.snap("null-global-a.json").returncode)
            self.assertEqual(0, self.snap("null-global-b.json", secret_patterns_from="null-global-a.json").returncode)
        finally:
            if old_home is None: os.environ.pop("HOME", None)
            else: os.environ["HOME"] = old_home
            if old_global is None: os.environ.pop("GIT_CONFIG_GLOBAL", None)
            else: os.environ["GIT_CONFIG_GLOBAL"] = old_global
            if old_system is None: os.environ.pop("GIT_CONFIG_NOSYSTEM", None)
            else: os.environ["GIT_CONFIG_NOSYSTEM"] = old_system

    def test_system_config_default_path_unsupported_stub_explains_explicit_override(self) -> None:
        old_system, old_no_system = os.environ.pop("GIT_CONFIG_SYSTEM", None), os.environ.pop("GIT_CONFIG_NOSYSTEM", None)
        try:
            with mock.patch.object(LOOP_STATE, "run_git", side_effect=LOOP_STATE.Stop("unsupported")):
                with self.assertRaisesRegex(LOOP_STATE.Stop, "GIT_CONFIG_SYSTEM"):
                    LOOP_STATE.config_candidate_paths(self.common, self.admin, LOOP_STATE.Budget(100, 1_000_000, 1_000_000, 5))
        finally:
            if old_system is not None: os.environ["GIT_CONFIG_SYSTEM"] = old_system
            if old_no_system is not None: os.environ["GIT_CONFIG_NOSYSTEM"] = old_no_system

    def test_explicit_system_config_path_does_not_need_git_var(self) -> None:
        explicit = self.root.parent / "explicit-system-config"
        old_system, old_no_system = os.environ.get("GIT_CONFIG_SYSTEM"), os.environ.get("GIT_CONFIG_NOSYSTEM")
        os.environ["GIT_CONFIG_SYSTEM"] = str(explicit); os.environ.pop("GIT_CONFIG_NOSYSTEM", None)
        try:
            with mock.patch.object(LOOP_STATE, "run_git", side_effect=AssertionError("git var must not run")):
                paths = LOOP_STATE.config_candidate_paths(self.common, self.admin, LOOP_STATE.Budget(100, 1_000_000, 1_000_000, 5))
            self.assertIn(("system", str(explicit)), paths)
        finally:
            if old_system is None: os.environ.pop("GIT_CONFIG_SYSTEM", None)
            else: os.environ["GIT_CONFIG_SYSTEM"] = old_system
            if old_no_system is None: os.environ.pop("GIT_CONFIG_NOSYSTEM", None)
            else: os.environ["GIT_CONFIG_NOSYSTEM"] = old_no_system

    def test_held_regular_config_cannot_name_new_include_before_git_discovery(self) -> None:
        self.assertEqual(0, self.snap("regular-before.json").returncode)
        secret = self.root.parent / "new-include-secret"
        secret.write_text("[demo]\nvalue = never-open-this-target\n")
        with (pathlib.Path(self.common) / "config").open("a") as fh:
            fh.write("\n[include]\n\tpath = " + str(secret) + "\n")
        args = LOOP_STATE.argparse.Namespace(out=str(self.root.parent / "unused.json"), top=str(self.root), common=self.common,
                                             repo_admin=self.admin, wt_admin="-", exclude_worktree="",
                                             secret_patterns_from=str(self.root.parent / "regular-before.json"),
                                             fresh_config_baseline=False, max_items=10_000, max_bytes=10_000_000,
                                             max_file_bytes=1_000_000, max_seconds=10)
        secret_inode = os.lstat(secret).st_ino; opened_secret = False; old_read = LOOP_STATE.read_open_regular
        def no_secret_read(fd, before, budget):
            nonlocal opened_secret
            if before.st_ino == secret_inode:
                opened_secret = True
                raise AssertionError("new include target was read")
            return old_read(fd, before, budget)
        LOOP_STATE.read_open_regular = no_secret_read
        try:
            with self.assertRaises(LOOP_STATE.Stop):
                LOOP_STATE.snapshot(args)
        finally:
            LOOP_STATE.read_open_regular = old_read
        self.assertFalse(opened_secret)

    def test_each_held_worktree_context_preflights_active_include_before_git(self) -> None:
        human = self.root.parent / "human-branch"
        self.git("worktree", "add", "-q", "-b", "human-branch", str(human), "HEAD")
        self.assertEqual(0, self.snap("contexts-before.json").returncode)
        secret = self.root.parent / "branch-only-secret"
        secret.write_text("[demo]\nvalue = never-open-in-human-context\n")
        with (pathlib.Path(self.common) / "config").open("a") as fh:
            fh.write('\n[includeIf "onbranch:human-branch"]\n\tpath = ' + str(secret) + '\n')
        args = LOOP_STATE.argparse.Namespace(out=str(self.root.parent / "unused.json"), top=str(self.root), common=self.common,
                                             repo_admin=self.admin, wt_admin="-", exclude_worktree="",
                                             secret_patterns_from=str(self.root.parent / "contexts-before.json"),
                                             fresh_config_baseline=False, max_items=10_000, max_bytes=10_000_000,
                                             max_file_bytes=1_000_000, max_seconds=10)
        secret_inode = os.lstat(secret).st_ino; opened_secret = False; old_read, old_run = LOOP_STATE.read_open_regular, LOOP_STATE.run_git
        def no_secret_read(fd, before, budget):
            nonlocal opened_secret
            if before.st_ino == secret_inode:
                opened_secret = True
                raise AssertionError("human worktree active include target was read")
            return old_read(fd, before, budget)
        def no_human_ordinary_git(top, *argv, **kwargs):
            if top == str(human) and "--file" not in argv:
                raise AssertionError("ordinary Git ran in human context before preflight")
            return old_run(top, *argv, **kwargs)
        LOOP_STATE.read_open_regular = no_secret_read; LOOP_STATE.run_git = no_human_ordinary_git
        try:
            with self.assertRaises(LOOP_STATE.Stop):
                LOOP_STATE.snapshot(args)
        finally:
            LOOP_STATE.read_open_regular = old_read; LOOP_STATE.run_git = old_run
        self.assertFalse(opened_secret)

    def test_onbranch_preflight_keeps_a_held_symbolic_ref_chain(self) -> None:
        human = self.root.parent / "human-head-alias"
        self.git("worktree", "add", "-q", "-b", "human-head-alias", str(human), "HEAD")
        self.git("branch", "destination", "HEAD")
        # Git resolves HEAD -> human-head-alias -> destination before matching
        # includeIf.onbranch.  The isolated probe must preserve that final name,
        # while inspecting only held HEAD/ref bytes before it can open a new
        # active include target in the human worktree context.
        self.git("symbolic-ref", "refs/heads/human-head-alias", "refs/heads/destination")
        self.assertEqual(0, self.snap("head-alias-before.json").returncode)
        secret = self.root.parent / "head-alias-secret"
        secret.write_text("[demo]\nvalue = never-open-through-head-alias\n")
        with (pathlib.Path(self.common) / "config").open("a") as fh:
            fh.write('\n[includeIf "onbranch:destination"]\n\tpath = ' + str(secret) + '\n')
        args = LOOP_STATE.argparse.Namespace(out=str(self.root.parent / "unused.json"), top=str(self.root), common=self.common,
                                             repo_admin=self.admin, wt_admin="-", exclude_worktree="",
                                             secret_patterns_from=str(self.root.parent / "head-alias-before.json"),
                                             fresh_config_baseline=False, max_items=10_000, max_bytes=10_000_000,
                                             max_file_bytes=1_000_000, max_seconds=10)
        secret_inode = os.lstat(secret).st_ino; opened_secret = False; old_read = LOOP_STATE.read_open_regular
        def no_secret_read(fd, before, budget):
            nonlocal opened_secret
            if before.st_ino == secret_inode:
                opened_secret = True
                raise AssertionError("onbranch symbolic-ref target was opened")
            return old_read(fd, before, budget)
        LOOP_STATE.read_open_regular = no_secret_read
        try:
            with self.assertRaises(LOOP_STATE.Stop):
                LOOP_STATE.snapshot(args)
        finally:
            LOOP_STATE.read_open_regular = old_read
        self.assertFalse(opened_secret)

    def test_onbranch_preflight_accepts_nested_packed_branch(self) -> None:
        self.git("switch", "-q", "-c", "feature/topic")
        self.git("config", "includeIf.onbranch:never-used-branch.path", str(self.root.parent / "inactive-missing.inc"))
        # Pruning deletes refs/heads/feature as well as topic.  The absent
        # loose-ref parent means a packed direct ref, not a broken HEAD path.
        self.git("pack-refs", "--all", "--prune")
        self.assertEqual(0, self.snap("packed-branch-a.json").returncode)
        self.assertEqual(0, self.snap("packed-branch-b.json", secret_patterns_from="packed-branch-a.json").returncode)
        self.assertEqual(0, self.compare("packed-branch-a.json", "packed-branch-b.json").returncode)

    def test_held_worktree_admin_pointer_is_checked_before_head_or_git(self) -> None:
        human = self.root.parent / "human-admin"
        self.git("worktree", "add", "-q", "-b", "human-admin", str(human), "HEAD")
        self.assertEqual(0, self.snap("admin-before.json").returncode)
        replacement = self.root.parent / "replacement-admin"
        subprocess.run(["git", "init", "-q", "--bare", str(replacement)], check=True)
        gitfile = human / ".git"; self.assertTrue(gitfile.is_file())
        gitfile.write_text("gitdir: " + str(replacement) + "\n")
        args = LOOP_STATE.argparse.Namespace(out=str(self.root.parent / "unused.json"), top=str(self.root), common=self.common,
                                             repo_admin=self.admin, wt_admin="-", exclude_worktree="",
                                             secret_patterns_from=str(self.root.parent / "admin-before.json"),
                                             fresh_config_baseline=False, max_items=10_000, max_bytes=10_000_000,
                                             max_file_bytes=1_000_000, max_seconds=10)
        old_open_dir = LOOP_STATE.open_dir_path; opened_replacement = False
        def no_replacement(path):
            nonlocal opened_replacement
            if path == str(replacement):
                opened_replacement = True
                raise AssertionError("replacement admin was opened before rejection")
            return old_open_dir(path)
        LOOP_STATE.open_dir_path = no_replacement
        try:
            with self.assertRaises(LOOP_STATE.Stop):
                LOOP_STATE.snapshot(args)
        finally:
            LOOP_STATE.open_dir_path = old_open_dir
        self.assertFalse(opened_replacement)

    def test_held_worktree_commondir_is_checked_before_git(self) -> None:
        human = self.root.parent / "human-commondir"
        self.git("worktree", "add", "-q", "-b", "human-commondir", str(human), "HEAD")
        self.assertEqual(0, self.snap("commondir-before.json").returncode)
        admin = subprocess.run(["git", "-C", str(human), "rev-parse", "--path-format=absolute", "--git-dir"],
                               check=True, capture_output=True, text=True).stdout.strip()
        replacement = self.root.parent / "replacement-common"
        subprocess.run(["git", "init", "-q", "--bare", str(replacement)], check=True)
        pathlib.Path(admin, "commondir").write_text(str(replacement) + "\n")
        args = LOOP_STATE.argparse.Namespace(out=str(self.root.parent / "unused.json"), top=str(self.root), common=self.common,
                                             repo_admin=self.admin, wt_admin="-", exclude_worktree="",
                                             secret_patterns_from=str(self.root.parent / "commondir-before.json"),
                                             fresh_config_baseline=False, max_items=10_000, max_bytes=10_000_000,
                                             max_file_bytes=1_000_000, max_seconds=10)
        old_open_dir = LOOP_STATE.open_dir_path; opened_replacement = False
        def no_replacement(path):
            nonlocal opened_replacement
            if path == str(replacement):
                opened_replacement = True
                raise AssertionError("replacement commondir was opened before rejection")
            return old_open_dir(path)
        LOOP_STATE.open_dir_path = no_replacement
        try:
            with self.assertRaises(LOOP_STATE.Stop):
                LOOP_STATE.snapshot(args)
        finally:
            LOOP_STATE.open_dir_path = old_open_dir
        self.assertFalse(opened_replacement)

    def test_changed_held_config_stops_before_worktree_config_layer_is_enabled(self) -> None:
        self.assertEqual(0, self.snap("extension-before.json").returncode)
        secret = self.root.parent / "extension-secret"
        secret.write_text("[demo]\nvalue = never-open-worktree-layer\n")
        worktree_config = pathlib.Path(self.common) / "config.worktree"
        worktree_config.symlink_to(secret)
        with (pathlib.Path(self.common) / "config").open("a") as fh:
            fh.write("\n[extensions]\n\tworktreeConfig = true\n")
        args = LOOP_STATE.argparse.Namespace(out=str(self.root.parent / "unused.json"), top=str(self.root), common=self.common,
                                             repo_admin=self.admin, wt_admin="-", exclude_worktree="",
                                             secret_patterns_from=str(self.root.parent / "extension-before.json"),
                                             fresh_config_baseline=False, max_items=10_000, max_bytes=10_000_000,
                                             max_file_bytes=1_000_000, max_seconds=10)
        secret_inode = os.lstat(secret).st_ino; opened_secret = False; old_read = LOOP_STATE.read_open_regular
        libc = ctypes.CDLL(None, use_errno=True)
        watch_fd = libc.inotify_init1(os.O_NONBLOCK)
        self.assertGreaterEqual(watch_fd, 0)
        self.assertGreaterEqual(libc.inotify_add_watch(watch_fd, os.fsencode(secret), 1 | 32), 0)
        def no_secret_read(fd, before, budget):
            nonlocal opened_secret
            if before.st_ino == secret_inode:
                opened_secret = True
                raise AssertionError("new config.worktree target was opened")
            return old_read(fd, before, budget)
        LOOP_STATE.read_open_regular = no_secret_read
        try:
            with self.assertRaisesRegex(LOOP_STATE.Stop, "config 候補|保持済み config"):
                LOOP_STATE.snapshot(args)
        finally:
            LOOP_STATE.read_open_regular = old_read
        try:
            events = os.read(watch_fd, 65536)
        except BlockingIOError:
            events = b""
        os.close(watch_fd)
        self.assertFalse(opened_secret)
        self.assertEqual(b"", events)

    def test_new_explicit_global_config_stops_before_git_setup_reads_it(self) -> None:
        global_config = self.root.parent / "absent-global-config"
        old_global = os.environ.get("GIT_CONFIG_GLOBAL")
        old_system = os.environ.get("GIT_CONFIG_NOSYSTEM")
        os.environ["GIT_CONFIG_GLOBAL"] = str(global_config); os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
        try:
            self.assertEqual(0, self.snap("global-before.json").returncode)
            secret = self.root.parent / "global-secret"
            secret.write_text("[demo]\nvalue = never-open-new-global\n")
            global_config.symlink_to(secret)
            args = LOOP_STATE.argparse.Namespace(out=str(self.root.parent / "unused.json"), top=str(self.root), common=self.common,
                                                 repo_admin=self.admin, wt_admin="-", exclude_worktree="",
                                                 secret_patterns_from=str(self.root.parent / "global-before.json"),
                                                 fresh_config_baseline=False, max_items=10_000, max_bytes=10_000_000,
                                                 max_file_bytes=1_000_000, max_seconds=10)
            libc = ctypes.CDLL(None, use_errno=True); watch_fd = libc.inotify_init1(os.O_NONBLOCK)
            self.assertGreaterEqual(watch_fd, 0)
            self.assertGreaterEqual(libc.inotify_add_watch(watch_fd, os.fsencode(secret), 1 | 32), 0)
            try:
                with self.assertRaisesRegex(LOOP_STATE.Stop, "config 候補|保持済み config"):
                    LOOP_STATE.snapshot(args)
            finally:
                try:
                    events = os.read(watch_fd, 65536)
                except BlockingIOError:
                    events = b""
                os.close(watch_fd)
            self.assertEqual(b"", events)
        finally:
            if old_global is None: os.environ.pop("GIT_CONFIG_GLOBAL", None)
            else: os.environ["GIT_CONFIG_GLOBAL"] = old_global
            if old_system is None: os.environ.pop("GIT_CONFIG_NOSYSTEM", None)
            else: os.environ["GIT_CONFIG_NOSYSTEM"] = old_system

    def test_empty_explicit_global_config_content_is_held_before_git_setup(self) -> None:
        global_config = self.root.parent / "empty-global-config"; global_config.write_text("")
        old_global = os.environ.get("GIT_CONFIG_GLOBAL"); old_system = os.environ.get("GIT_CONFIG_NOSYSTEM")
        os.environ["GIT_CONFIG_GLOBAL"] = str(global_config); os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
        try:
            self.assertEqual(0, self.snap("empty-global-before.json").returncode)
            secret = self.root.parent / "empty-global-secret"; secret.write_text("[demo]\nvalue = never-open-updated-global\n")
            global_config.write_text("[include]\n\tpath = " + str(secret) + "\n")
            args = LOOP_STATE.argparse.Namespace(out=str(self.root.parent / "unused.json"), top=str(self.root), common=self.common,
                                                 repo_admin=self.admin, wt_admin="-", exclude_worktree="",
                                                 secret_patterns_from=str(self.root.parent / "empty-global-before.json"),
                                                 fresh_config_baseline=False, max_items=10_000, max_bytes=10_000_000,
                                                 max_file_bytes=1_000_000, max_seconds=10)
            libc = ctypes.CDLL(None, use_errno=True); watch_fd = libc.inotify_init1(os.O_NONBLOCK)
            self.assertGreaterEqual(watch_fd, 0)
            self.assertGreaterEqual(libc.inotify_add_watch(watch_fd, os.fsencode(secret), 1 | 32), 0)
            try:
                with self.assertRaisesRegex(LOOP_STATE.Stop, "config 候補|保持済み config"):
                    LOOP_STATE.snapshot(args)
            finally:
                try: events = os.read(watch_fd, 65536)
                except BlockingIOError: events = b""
                os.close(watch_fd)
            self.assertEqual(b"", events)
        finally:
            if old_global is None: os.environ.pop("GIT_CONFIG_GLOBAL", None)
            else: os.environ["GIT_CONFIG_GLOBAL"] = old_global
            if old_system is None: os.environ.pop("GIT_CONFIG_NOSYSTEM", None)
            else: os.environ["GIT_CONFIG_NOSYSTEM"] = old_system

    def test_include_preflight_preserves_normal_conditions_and_stops_active_unsafe_targets(self) -> None:
        # Git parses quoted values and condition grammar.  The helper asks that
        # same Git binary to evaluate the condition, rather than approximating
        # onbranch/gitdir patterns itself.
        quoted = self.root.parent / "quoted include.inc"; quoted.write_text("[demo]\nvalue = one\n")
        self.git("config", "include.path", str(quoted))
        self.assertEqual(0, self.snap("quoted.json").returncode)
        self.tearDown(); self.setUp()
        inactive = self.root.parent / "machine-only.inc"
        self.git("config", "includeIf.onbranch:never-used-branch.path", str(inactive))
        self.assertEqual(0, self.snap("inactive.json").returncode)
        self.tearDown(); self.setUp()
        branch = self.git("symbolic-ref", "--short", "HEAD").stdout.decode().strip()
        self.git("config", f"includeIf.onbranch:{branch}.path", str(self.root.parent / "missing-active.inc"))
        self.assertEqual(20, self.snap("missing-active.json").returncode)
        self.tearDown(); self.setUp()
        outside = self.root.parent / "outside.inc"; outside.write_text("[demo]\nvalue = outside\n")
        link = self.root.parent / "included-link"; os.symlink(outside, link)
        self.git("config", "include.path", str(link))
        # A normal config leaf link is supported at a fresh start; it is
        # recorded as the link plus its regular target instead of being followed
        # unchecked by Git.
        self.assertEqual(0, self.snap("linked-active.json").returncode)

    def test_config_link_is_fixed_within_a_run_but_refreshed_between_normal_runs(self) -> None:
        first_target = self.root.parent / "first.inc"; first_target.write_text("[demo]\nvalue = one\n")
        second_target = self.root.parent / "second.inc"; second_target.write_text("[demo]\nvalue = private-new-target\n")
        link = self.root.parent / "config-link"; os.symlink(first_target, link)
        self.git("config", "include.path", str(link))
        self.assertEqual(0, self.snap("link-a.json").returncode)
        state = json.loads((self.root.parent / "link-a.json").read_text())
        trusted = LOOP_STATE.trusted_config_origins(state, False)
        # Retargeting is rejected before open_regular_path can open/hash the new
        # target.  It therefore cannot disclose a newly pointed-at secret.
        os.unlink(link); os.symlink(second_target, link)
        calls: list[str] = []; old_open = LOOP_STATE.open_regular_path
        LOOP_STATE.open_regular_path = lambda path, budget: (calls.append(path), old_open(path, budget))[1]
        try:
            with self.assertRaises(LOOP_STATE.Stop):
                LOOP_STATE.config_snapshot(str(self.root), self.common, LOOP_STATE.Budget(10000, 10_000_000, 1_000_000, 10), trusted)
        finally:
            LOOP_STATE.open_regular_path = old_open
        self.assertNotIn(str(second_target), calls)
        # Replacing a normal target's bytes is allowed at a fresh completed-run
        # baseline.  During a child it would fail comparison, so preflight now
        # stops before another Git setup can consume a newly enabled config
        # layer.
        os.unlink(link); os.symlink(first_target, link)
        self.assertEqual(0, self.snap("link-restored.json", secret_patterns_from="link-a.json", fresh_config_baseline=True).returncode)
        trusted = LOOP_STATE.trusted_config_origins(json.loads((self.root.parent / "link-restored.json").read_text()), False)
        new_target = self.root.parent / "new-secret.inc"; new_target.write_text("[demo]\nvalue = never-open-this-new-target\n")
        new_link = self.root.parent / "new-config-link"; os.symlink(new_target, new_link)
        self.git("config", "--add", "include.path", str(new_link))
        calls = []; old_open = LOOP_STATE.open_regular_path
        LOOP_STATE.open_regular_path = lambda path, budget: (calls.append(path), old_open(path, budget))[1]
        try:
            with self.assertRaises(LOOP_STATE.Stop):
                LOOP_STATE.config_snapshot(str(self.root), self.common, LOOP_STATE.Budget(10000, 10_000_000, 1_000_000, 10), trusted)
        finally:
            LOOP_STATE.open_regular_path = old_open
        self.assertNotIn(str(new_target), calls)
        self.git("config", "--unset-all", "include.path")
        self.git("config", "include.path", str(link))
        new_regular = self.root.parent / "new-secret-regular.inc"; new_regular.write_text("[demo]\nvalue = never-read-new-regular\n")
        self.git("config", "--add", "include.path", str(new_regular))
        new_inode = os.lstat(new_regular).st_ino; seen_regular = False; old_read = LOOP_STATE.read_open_regular
        def no_new_regular(fd, before, budget):
            nonlocal seen_regular
            if before.st_ino == new_inode:
                seen_regular = True
                raise AssertionError("new regular include was opened")
            return old_read(fd, before, budget)
        LOOP_STATE.read_open_regular = no_new_regular
        try:
            with self.assertRaises(LOOP_STATE.Stop):
                LOOP_STATE.config_snapshot(str(self.root), self.common, LOOP_STATE.Budget(10000, 10_000_000, 1_000_000, 10), trusted)
        finally:
            LOOP_STATE.read_open_regular = old_read
        self.assertFalse(seen_regular)
        self.git("config", "--unset-all", "include.path")
        self.git("config", "include.path", str(link))
        first_target.write_text("[demo]\nvalue = changed\n")
        self.assertEqual(20, self.snap("link-content-rejected.json", secret_patterns_from="link-restored.json").returncode)
        self.assertEqual(0, self.snap("link-content.json", secret_patterns_from="link-restored.json", fresh_config_baseline=True).returncode)
        self.assertEqual(1, self.compare("link-restored.json", "link-content.json").returncode)
        # A completed earlier run establishes a fresh config-link baseline while
        # retaining the old secret_paths union.
        os.unlink(link); os.symlink(second_target, link)
        self.assertEqual(0, self.snap("link-fresh.json", secret_patterns_from="link-content.json", fresh_config_baseline=True).returncode)

    def test_hasconfig_uses_later_local_remote_and_boolean_without_value_is_normal(self) -> None:
        # Git evaluates hasconfig against all ordinary sources, including a
        # repository remote declared after the global source.  A hand-written
        # boolean also has no value field in --null --list output.
        target = self.root.parent / "hasconfig.inc"; target.write_text("[demo]\nvalue = yes\n")
        global_config = self.root.parent / "global-config"
        global_config.write_text('[includeIf "hasconfig:remote.*.url:https://example.invalid/**"]\n\tpath = ' + str(target) + '\n')
        config = pathlib.Path(self.common) / "config"
        with config.open("a") as fh:
            fh.write("\n[selftest]\n\tboolean\n")
        self.git("config", "remote.origin.url", "https://example.invalid/repo")
        old_global = os.environ.get("GIT_CONFIG_GLOBAL"); old_system = os.environ.get("GIT_CONFIG_NOSYSTEM")
        os.environ["GIT_CONFIG_GLOBAL"] = str(global_config); os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
        try:
            result = self.snap("hasconfig.json")
        finally:
            if old_global is None: os.environ.pop("GIT_CONFIG_GLOBAL", None)
            else: os.environ["GIT_CONFIG_GLOBAL"] = old_global
            if old_system is None: os.environ.pop("GIT_CONFIG_NOSYSTEM", None)
            else: os.environ["GIT_CONFIG_NOSYSTEM"] = old_system
        self.assertEqual(0, result.returncode, result.stderr.decode())
        state = json.loads((self.root.parent / "hasconfig.json").read_text())
        origins = state["config"]["origins"]
        self.assertTrue(any(row["path"].endswith("hasconfig.inc") for row in origins))

    def test_limits_and_safe_saved_state_fail_closed(self) -> None:
        (self.root / "a").write_text("123456"); (self.root / "b").write_text("123456")
        self.assertEqual(20, self.snap("item.json", max_items=1, max_file_bytes=100).returncode)
        self.assertEqual(20, self.snap("bytes.json", max_bytes=10, max_file_bytes=100).returncode)
        self.assertEqual(20, self.snap("one.json", max_file_bytes=1).returncode)
        self.assertEqual(0, self.snap("raised.json", max_items=1000, max_bytes=100000, max_file_bytes=100000).returncode)
        fifo = self.root.parent / "state.fifo"; os.mkfifo(fifo)
        self.assertEqual(0, self.snap("good.json").returncode)
        bad = subprocess.run(["python3", str(SCRIPT), "compare", "--before", str(fifo), "--after", str(self.root.parent / "good.json")], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=3)
        self.assertEqual(1, bad.returncode)

    def test_state_digest_reads_exact_regular_bytes_and_rejects_unsafe_paths(self) -> None:
        import hashlib
        raw = b'{"schema":3,"normal":"value"}\n'
        state = self.root.parent / "digest-state.json"; state.write_bytes(raw)
        good = self.digest("digest-state.json")
        self.assertEqual(0, good.returncode, good.stderr.decode())
        self.assertEqual(hashlib.sha256(raw).hexdigest(), good.stdout.decode().strip())

        secret = self.root.parent / "digest-secret"; secret.write_text("SECRET-SENTINEL-must-not-be-read")
        link = self.root.parent / "digest-link"; os.symlink(secret, link)
        linked = self.digest("digest-link")
        self.assertEqual(20, linked.returncode)
        self.assertNotIn(b"SECRET-SENTINEL", linked.stdout + linked.stderr)

        fifo = self.root.parent / "digest.fifo"; os.mkfifo(fifo)
        self.assertEqual(20, self.digest("digest.fifo").returncode)
        self.assertEqual(20, self.digest("digest-state.json", max_bytes=1).returncode)
        # State is an aggregate: its permitted single-file ceiling is the
        # total, not max-file-bytes.  Conversely an over-total record is
        # rejected before read_at/open can touch it.
        self.assertEqual(0, self.digest("digest-state.json", max_bytes=100, max_file_bytes=1).returncode)
        with mock.patch.object(LOOP_STATE, "read_at", side_effect=AssertionError("over-total state was opened")):
            with self.assertRaises(LOOP_STATE.Stop):
                LOOP_STATE.state_digest(str(state), 100, 1, 1_000_000, 10)

        held = self.root.parent / "held-parent"; held.mkdir(); (held / "state.json").write_bytes(raw)
        alias = self.root.parent / "linked-parent"; os.symlink(held, alias)
        parent_link = subprocess.run(["python3", str(SCRIPT), "state-digest", "--state", str(alias / "state.json")],
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=3)
        self.assertEqual(20, parent_link.returncode)

        original_read = LOOP_STATE.os.read; changed = False
        def mutate_during_read(fd, amount):
            nonlocal changed
            block = original_read(fd, amount)
            if block and not changed:
                changed = True
                with state.open("ab") as fh: fh.write(b"changed")
            return block
        LOOP_STATE.os.read = mutate_during_read
        try:
            with self.assertRaises(LOOP_STATE.Stop):
                LOOP_STATE.state_digest(str(state), 100, 1_000_000, 1_000_000, 10)
        finally:
            LOOP_STATE.os.read = original_read

    def digests(self, *names: str, **limits: int) -> subprocess.CompletedProcess[bytes]:
        args = ["python3", str(SCRIPT), "state-digests"]
        for name in names: args += ["--state", str(self.root.parent / name)]
        for key, value in limits.items(): args += ["--" + key.replace("_", "-"), str(value)]
        return subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)

    def test_state_digests_prints_each_digest_in_input_order(self) -> None:
        import hashlib
        raws = {"first-state": b'{"a":1}\n', "second-state": b"other bytes"}
        for name, raw in raws.items(): (self.root.parent / name).write_bytes(raw)
        want = [hashlib.sha256(raws[name]).hexdigest() for name in ("first-state", "second-state")]
        both = self.digests("first-state", "second-state")
        self.assertEqual((0, b""), (both.returncode, both.stderr))
        self.assertEqual(want, both.stdout.decode().splitlines())
        self.assertTrue(both.stdout.endswith(b"\n"))
        swapped = self.digests("second-state", "first-state")
        self.assertEqual(want[::-1], swapped.stdout.decode().splitlines())
        # 同じパスを 2 回渡すと、同じ値が 2 行出る
        twice = self.digests("first-state", "first-state")
        self.assertEqual([want[0], want[0]], twice.stdout.decode().splitlines())
        # 既存の state-digest と同じ値
        single = self.digest("first-state")
        self.assertEqual(want[0], single.stdout.decode().strip())

    def test_state_digests_marks_unreadable_files_with_a_dash_and_exits_20(self) -> None:
        good = self.root.parent / "good-state"; good.write_bytes(b"good")
        secret = self.root.parent / "digests-secret"; secret.write_text("SECRET-SENTINEL-must-not-be-read")
        os.symlink(secret, self.root.parent / "digests-link")
        import hashlib
        digest = hashlib.sha256(b"good").hexdigest()
        for names, lines in ((("digests-link", "good-state"), ["-", digest]),
                             (("good-state", "digests-link"), [digest, "-"]),
                             (("digests-link", "missing-state"), ["-", "-"])):
            with self.subTest(names=names):
                got = self.digests(*names)
                self.assertEqual(20, got.returncode)
                self.assertEqual(lines, got.stdout.decode().splitlines())
                self.assertTrue(got.stderr.decode().startswith("ERROR [loop-state] "), got.stderr)
                self.assertNotIn(b"SECRET-SENTINEL", got.stdout + got.stderr)
        # 全部読み終えてから出す: 最初のファイルが読めなくても、2 つ目は読んで出す
        fifo = self.root.parent / "digests.fifo"; os.mkfifo(fifo)
        got = self.digests("digests.fifo", "good-state")
        self.assertEqual((20, ["-", digest]), (got.returncode, got.stdout.decode().splitlines()))
        parent_link = self.root.parent / "digests-parent-link"; os.symlink(self.root.parent, parent_link)
        self.assertEqual(20, self.digests("digests-parent-link/good-state").returncode)

    def test_state_digests_takes_a_fresh_budget_per_file_and_rejects_bad_limits(self) -> None:
        (self.root.parent / "one").write_bytes(b"a" * 60); (self.root.parent / "two").write_bytes(b"b" * 60)
        # 合計 100 の予算でも、ファイルごとに新しく取るので 60 + 60 は通る
        self.assertEqual(0, self.digests("one", "two", max_bytes=100).returncode)
        self.assertEqual(20, self.digests("one", "two", max_bytes=50).returncode)
        self.assertEqual(20, self.digests("one", "two", max_items=0).returncode)
        self.assertNotEqual(0, subprocess.run(["python3", str(SCRIPT), "state-digests"], stdout=subprocess.PIPE, stderr=subprocess.PIPE).returncode)

    def test_state_digests_continues_after_oserror_in_open_or_read_and_hides_the_detail(self) -> None:
        import hashlib, io, sys, errno
        from contextlib import redirect_stdout, redirect_stderr
        for name, raw in (("os-one", b"first"), ("os-two", b"second")): (self.root.parent / name).write_bytes(raw)
        digest = {name: hashlib.sha256(raw).hexdigest() for name, raw in (("os-one", b"first"), ("os-two", b"second"))}
        paths = [str(self.root.parent / n) for n in ("os-one", "os-two")]
        def run() -> tuple[int, list[str], str]:
            out, err = io.StringIO(), io.StringIO()
            argv = ["loop-state.py", "state-digests", "--state", paths[0], "--state", paths[1]]
            with mock.patch("sys.argv", argv), redirect_stdout(out), redirect_stderr(err):
                rc = LOOP_STATE.main()
            return rc, out.getvalue().splitlines(), err.getvalue()
        # open の失敗(権限 000)を 1 つ目・2 つ目に
        if os.geteuid() != 0:
            for index in (0, 1):
                with self.subTest(failure="open", index=index):
                    target = pathlib.Path(paths[index]); target.chmod(0)
                    try: rc, lines, err = run()
                    finally: target.chmod(0o644)
                    want = [digest["os-one"], digest["os-two"]]; want[index] = "-"
                    self.assertEqual((20, want), (rc, lines))
                    self.assertEqual("ERROR [loop-state] 状態を読めない\n", err)
                    self.assertNotIn("os-", err)
        # read の失敗(EIO)を 1 つ目・2 つ目に
        real_digest = LOOP_STATE.state_digest
        for index in (0, 1):
            with self.subTest(failure="read", index=index):
                def flaky(path, *limits, _i=index):
                    if path == paths[_i]: raise OSError(errno.EIO, "SECRET-DETAIL " + path)
                    return real_digest(path, *limits)
                with mock.patch.object(LOOP_STATE, "state_digest", flaky):
                    rc, lines, err = run()
                want = [digest["os-one"], digest["os-two"]]; want[index] = "-"
                self.assertEqual((20, want), (rc, lines))
                self.assertEqual("ERROR [loop-state] 状態を読めない\n", err)

    def test_state_digest_command_is_unchanged_by_state_digests(self) -> None:
        raw = b"unchanged"; (self.root.parent / "single").write_bytes(raw)
        import hashlib
        got = self.digest("single")
        self.assertEqual((0, hashlib.sha256(raw).hexdigest() + "\n", b""), (got.returncode, got.stdout.decode(), got.stderr))
        two = subprocess.run(["python3", str(SCRIPT), "state-digest", "--state", str(self.root.parent / "single"),
                              "--state", str(self.root.parent / "single")], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(hashlib.sha256(raw).hexdigest() + "\n", two.stdout.decode())

    def test_read_growth_and_lstat_open_replacement_fail_closed(self) -> None:
        target = self.root / "growth"; target.write_bytes(b"a" * 8)
        before = os.lstat(target); original_read = LOOP_STATE.os.read; changed = False
        def growing_read(fd, amount):
            nonlocal changed
            block = original_read(fd, amount)
            if block and not changed:
                changed = True
                with open(target, "ab") as fh: fh.write(b"b")
            return block
        LOOP_STATE.os.read = growing_read
        try:
            with self.assertRaises(LOOP_STATE.Stop):
                LOOP_STATE.safe_hash(str(target), before, LOOP_STATE.Budget(10, 1000, 1000, 10))
        finally:
            LOOP_STATE.os.read = original_read
        # A symlink substituted before open is rejected without following its
        # target; this is the same O_NOFOLLOW boundary used by profile/config.
        target.write_text("one"); before = os.lstat(target)
        os.unlink(target); os.symlink("tracked", target)
        with self.assertRaises(LOOP_STATE.Stop):
            LOOP_STATE.safe_hash(str(target), before, LOOP_STATE.Budget(10, 1000, 1000, 10))

    def test_path_ancestor_ignores_sibling_churn_but_rejects_inode_replacement(self) -> None:
        # open_dir_path holds ancestors only to resolve the descendant.  A
        # sibling creation changes the ancestor ctime, not its identity, and
        # must not make an ordinary snapshot fail closed.
        parent = self.root.parent / "path-parent"; parent.mkdir()
        ancestor = parent / "ancestor"; ancestor.mkdir()
        leaf = ancestor / "leaf"; leaf.mkdir()
        old_open = LOOP_STATE.os.open; churned = False
        def sibling_churn(name, flags, *args, **kwargs):
            nonlocal churned
            if name == "ancestor" and not churned:
                churned = True; (ancestor / "sibling").write_text("changed parent ctime only")
                # Filesystems may coalesce timestamp updates.  Make the old
                # over-broad ancestor metadata check fail deterministically.
                before = os.stat(ancestor)
                os.utime(ancestor, ns=(before.st_atime_ns, before.st_mtime_ns + 1_000_000_000))
            return old_open(name, flags, *args, **kwargs)
        LOOP_STATE.os.open = sibling_churn
        try:
            fd = LOOP_STATE.open_dir_path(str(ancestor / "leaf"))
        finally:
            LOOP_STATE.os.open = old_open
        os.close(fd); self.assertTrue(churned)
        # Replacing that exact directory after lstat still opens a different
        # inode and must stop before descending into it.
        replacement = parent / "replacement"; replacement.mkdir()
        moved = parent / "moved"; swapped = False
        def replace_ancestor(name, flags, *args, **kwargs):
            nonlocal swapped
            if name == "ancestor" and not swapped:
                swapped = True; os.rename(ancestor, moved); os.rename(replacement, ancestor)
            return old_open(name, flags, *args, **kwargs)
        LOOP_STATE.os.open = replace_ancestor
        try:
            with self.assertRaises(LOOP_STATE.Stop):
                LOOP_STATE.open_dir_path(str(ancestor / "leaf"))
        finally:
            LOOP_STATE.os.open = old_open

    def test_profile_symlink_and_output_tmp_symlink_cannot_redirect_reads_or_writes(self) -> None:
        claude = self.root / ".claude"; claude.mkdir()
        outside = self.root.parent / "outside.yml"; outside.write_text("secret_paths: [x]\n")
        os.symlink(outside, claude / "project-profile.yml")
        failed = self.snap("profile.json")
        self.assertEqual(20, failed.returncode)
        os.unlink(claude / "project-profile.yml")
        # The former fixed `out.json.tmp` name is now irrelevant and cannot turn
        # the snapshot write into a write to this external file.
        sentinel = self.root.parent / "sentinel"; sentinel.write_text("keep")
        os.symlink(sentinel, self.root.parent / "out.json.tmp")
        self.assertEqual(0, self.snap("out.json").returncode)
        self.assertEqual("keep", sentinel.read_text())

    def test_self_commit_and_only_matching_remote_tracking_ref_are_allowed(self) -> None:
        own = self.root.parent / "own"
        self.git("worktree", "add", "-q", "--detach", str(own), "HEAD")
        self.git("worktree", "lock", "--reason", "dev-workflow-loop: task", str(own))
        before = self.snap("self-a.json", exclude_worktree=str(own)); self.assertEqual(0, before.returncode, before.stderr.decode())
        subprocess.run(["git", "-C", str(own), "checkout", "-qb", "task/demo"], check=True)
        (own / "tracked").write_text("commit")
        subprocess.run(["git", "-C", str(own), "add", "tracked"], check=True)
        subprocess.run(["git", "-C", str(own), *QUIET, "commit", "-qm", "task"], check=True)
        oid = subprocess.run(["git", "-C", str(own), "rev-parse", "HEAD"], check=True, stdout=subprocess.PIPE).stdout.decode().strip()
        self.git("update-ref", "refs/remotes/origin/task/demo", oid)
        after = self.snap("self-b.json", exclude_worktree=str(own)); self.assertEqual(0, after.returncode, after.stderr.decode())
        result = subprocess.run(["python3", str(SCRIPT), "compare", "--before", str(self.root.parent / "self-a.json"), "--after", str(self.root.parent / "self-b.json"), "--self-worktree", str(own), "--self-ref", "refs/heads/task/demo"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(0, result.returncode, result.stdout.decode() + result.stderr.decode())
        self.git("update-ref", "refs/remotes/origin/other", oid)
        self.assertEqual(0, self.snap("self-c.json", exclude_worktree=str(own)).returncode)
        result = subprocess.run(["python3", str(SCRIPT), "compare", "--before", str(self.root.parent / "self-a.json"), "--after", str(self.root.parent / "self-c.json"), "--self-worktree", str(own), "--self-ref", "refs/heads/task/demo"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(1, result.returncode)

    def test_unchanged_detached_self_worktree_is_a_normal_failed_iteration(self) -> None:
        own = self.root.parent / "own"
        self.git("worktree", "add", "-q", "--detach", str(own), "HEAD")
        self.git("worktree", "lock", "--reason", "dev-workflow-loop: task", str(own))
        self.assertEqual(0, self.snap("unchanged-a.json", exclude_worktree=str(own)).returncode)
        self.assertEqual(0, self.snap("unchanged-b.json", exclude_worktree=str(own)).returncode)
        result = subprocess.run(["python3", str(SCRIPT), "compare", "--before", str(self.root.parent / "unchanged-a.json"), "--after", str(self.root.parent / "unchanged-b.json"), "--self-worktree", str(own), "--self-ref", "refs/heads/task/missing"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(0, result.returncode, result.stdout.decode() + result.stderr.decode())


class ConfigSnapshotContractTest(unittest.TestCase):
    """Python observations and reusable inputs for the stage 2 comparison.

    These tests own their environment from Git initialization onwards.  The
    original regression class above deliberately retains its existing setup.
    """

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="loop-config-contract-")
        self.addCleanup(self.temp.cleanup)
        self.base = pathlib.Path(self.temp.name)
        self.root = self.base / "repo"
        self.root.mkdir()
        home = self.base / "home"
        home.mkdir()
        xdg = home / "xdg"
        xdg.mkdir()
        self.global_config = home / "global"
        self.global_config.write_text("")
        # Remove inherited command-line config and repository redirections as
        # well as ordinary user/system settings before the first Git command.
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        env.update(HOME=str(home), XDG_CONFIG_HOME=str(xdg),
                   GIT_CONFIG_GLOBAL=str(self.global_config), GIT_CONFIG_NOSYSTEM="1")
        patch = mock.patch.dict(os.environ, env, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.git("-c", "init.defaultBranch=main", "init", "-q")
        self.common = self.root / ".git"
        self.config = self.common / "config"

    def git(self, *args: str) -> bytes:
        return subprocess.run(
            ["git", "-C", str(self.root), *LOOP_STATE.SAFE_GIT_PREFIX,
             "-c", "maintenance.auto=false", "-c", "gc.auto=0", *args],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10,
        ).stdout

    def budget(self, *, items: int = 10_000, total: int = 10_000_000):
        return LOOP_STATE.Budget(items, total, 1_000_000, 10)

    def graph(self) -> list[pathlib.Path]:
        self.ordinary = self.base / "m-ordinary.inc"
        self.conditional = self.base / "n-conditional.inc"
        self.first = self.base / "z-first.inc"
        self.second = self.base / "a-second.inc"
        self.ordinary.write_text("[contract]\nvalue = ordinary\n")
        self.conditional.write_text("[contract]\nvalue = conditional\n")
        self.second.write_text("[contract]\nvalue = nested\n")
        self.condition = "hasconfig:remote.*.url:https://example.invalid/**"
        self.first.write_text(f'[includeIf "{self.condition}"]\npath = {self.second}\n')
        self.global_config.write_text(
            f"[include]\npath = {self.ordinary}\n"
            f'[includeIf "onbranch:main"]\npath = {self.conditional}\n'
            f'[includeIf "{self.condition}"]\npath = {self.first}\n'
        )
        self.git("config", "remote.origin.url", "https://example.invalid/repo")
        return [self.global_config, self.config, self.ordinary,
                self.conditional, self.first, self.second]

    def snapshot(self, budget=None):
        return LOOP_STATE.config_snapshot(
            str(self.root), str(self.common), budget if budget is not None else self.budget(),
            git_dir=str(self.common),
        )

    def successful_snapshot(self, label: str, budget=None):
        try:
            return self.snapshot(budget)
        except LOOP_STATE.Stop as exc:
            self.fail(f"{label}: unexpected Stop: {exc}")

    @contextlib.contextmanager
    def trace(self, *, before_effective=None, after_effective=None, before_candidates=None, reading=None):
        """Wrap real operations; callbacks only change the test clock/input."""
        record = types.SimpleNamespace(events=[], budgets=[], raw=None)
        original_run = LOOP_STATE.run_git
        original_read = LOOP_STATE.safe_config_file
        original_probe = LOOP_STATE.probe_condition
        original_target = LOOP_STATE.include_target
        original_candidates = LOOP_STATE.config_candidates
        original_bytes = LOOP_STATE.read_open_regular

        def run(top, *args, **kwargs):
            record.budgets.append(("git", kwargs.get("budget")))
            phase = None
            if args[:3] == ("config", "--show-origin", "--show-scope"):
                phase = "roots" if "--no-includes" in args else "effective"
                record.events.append((phase + "-start", None))
                if phase == "effective" and before_effective:
                    before_effective()
            result = original_run(top, *args, **kwargs)
            if phase:
                record.events.append((phase + "-done", None))
                if phase == "effective":
                    record.raw = result
                    if after_effective:
                        after_effective()
            return result

        def read(top, path, budget, *args, **kwargs):
            record.budgets.append(("file", budget))
            with reading(path) if reading else contextlib.nullcontext():
                result = original_read(top, path, budget, *args, **kwargs)
            record.events.append(("read-done", path))
            return result

        def probe(top, condition, origin, effective, budget, **kwargs):
            record.budgets.append(("condition", budget))
            record.events.append(("condition-start", origin))
            return original_probe(top, condition, origin, effective, budget, **kwargs)

        def target(top, value, origin, budget):
            record.budgets.append(("include-path", budget))
            return original_target(top, value, origin, budget)

        def candidates(top, common, git_dir, budget):
            record.budgets.append(("candidates", budget))
            record.events.append(("candidates-start", None))
            if before_candidates:
                before_candidates()
            result = original_candidates(top, common, git_dir, budget)
            record.events.append(("candidates-done", None))
            return result

        def read_bytes(fd, before, budget):
            record.budgets.append(("bytes", budget))
            return original_bytes(fd, before, budget)

        with contextlib.ExitStack() as stack:
            for name, wrapper in (("run_git", run), ("safe_config_file", read),
                                  ("probe_condition", probe), ("include_target", target),
                                  ("config_candidates", candidates), ("read_open_regular", read_bytes)):
                stack.enter_context(mock.patch.object(LOOP_STATE, name, wrapper))
            yield record

    def test_config_snapshot_orders_reads_conditions_rechecks_and_candidates(self) -> None:
        paths = self.graph()
        with self.trace() as trace:
            self.successful_snapshot("CONFIG_ORDER")
        events = trace.events
        roots_done = events.index(("roots-done", None))
        condition_start = next(i for i, event in enumerate(events) if event[0] == "condition-start")
        effective_start = events.index(("effective-start", None))
        effective_done = events.index(("effective-done", None))
        candidates_start = events.index(("candidates-start", None))
        for root in (self.global_config, self.config):
            first_read = events.index(("read-done", str(root)))
            self.assertLess(roots_done, first_read, "CONFIG_ORDER: discover roots before reading")
            self.assertLess(first_read, condition_start, "CONFIG_ORDER: all roots before conditions")
        for path in paths:
            reads = [i for i, event in enumerate(events) if event == ("read-done", str(path))]
            self.assertLess(reads[0], effective_start, "CONFIG_ORDER: graph before effective Git")
            self.assertTrue(any(effective_done < i < candidates_start for i in reads),
                            "CONFIG_ORDER: every actual origin rechecked before candidates")
        self.assertLess(candidates_start, events.index(("candidates-done", None)), "CONFIG_ORDER")

    def test_config_snapshot_returns_exact_values_and_ordered_candidates(self) -> None:
        paths = self.graph()
        with self.trace() as trace:
            result = self.successful_snapshot("CONFIG_RESULT")
        self.assertEqual({"effective_sha256", "origins", "candidates"}, set(result), "CONFIG_KEYS")
        self.assertIsInstance(trace.raw, bytes)
        self.assertEqual(hashlib.sha256(trace.raw).hexdigest(), result["effective_sha256"], "CONFIG_DIGEST")
        expected_paths = sorted("config:" + str(path) for path in paths)
        self.assertEqual(expected_paths, [row["path"] for row in result["origins"]], "CONFIG_ORIGINS_ORDER")
        for path, row in zip(sorted(paths), result["origins"]):
            self.assertEqual("file", row["kind"])
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), row["sha256"])
        expected_candidates = [
            ("common", str(self.config), "present"),
            ("common", str(self.common / "config.worktree"), "absent"),
            ("global", str(self.global_config), "present"),
        ]
        self.assertEqual(expected_candidates,
                         [(row["kind"], row["path"], row["state"]) for row in result["candidates"]],
                         "CONFIG_CANDIDATES")
        for row in result["candidates"]:
            if row["state"] == "present":
                self.assertEqual({"kind", "path", "state", "entry"}, set(row), "CONFIG_CANDIDATES")
                self.assertEqual("config:" + row["path"], row["entry"]["path"])
                self.assertEqual(hashlib.sha256(pathlib.Path(row["path"]).read_bytes()).hexdigest(),
                                 row["entry"]["sha256"])
            else:
                self.assertEqual({"kind", "path", "state"}, set(row), "CONFIG_CANDIDATES")

    def test_config_snapshot_drains_nested_hasconfig_queue(self) -> None:
        self.graph()
        with self.trace() as trace:
            result = self.successful_snapshot("CONFIG_QUEUE")
        self.assertIn("config:" + str(self.second), [row["path"] for row in result["origins"]], "CONFIG_QUEUE")
        self.assertIn(("condition-start", str(self.first)), trace.events, "CONFIG_QUEUE")
        self.assertLess(trace.events.index(("read-done", str(self.second))),
                        trace.events.index(("effective-start", None)), "CONFIG_QUEUE")

    def test_config_snapshot_rejects_normal_and_deferred_cycles_before_effective_git(self) -> None:
        first = self.base / "cycle-a.inc"
        second = self.base / "cycle-b.inc"
        self.git("config", "remote.origin.url", "https://example.invalid/repo")
        self.global_config.write_text(f"[include]\npath = {first}\n")
        first.write_text(f"[include]\npath = {second}\n")
        for kind in ("normal", "deferred"):
            with self.subTest(kind=kind):
                ordinary = "[contract]\nvalue = acyclic\n"
                second.write_text(ordinary)
                self.successful_snapshot("CONFIG_CYCLE: normal control")
                section = ('includeIf "hasconfig:remote.*.url:https://example.invalid/**"'
                           if kind == "deferred" else "include")
                @contextlib.contextmanager
                def cycle_while_reading(path):
                    # A static cycle is rejected by Git's setup even with
                    # --no-includes/--file.  Expose the edge to the real held-fd
                    # parser, then restore the disk input before the next Git
                    # setup.  No parser output or product decision is mocked.
                    if path != str(second):
                        yield
                        return
                    second.write_text(f"[{section}]\npath = {first}\n")
                    try:
                        yield
                    finally:
                        second.write_text(ordinary)
                def reject_effective():
                    self.fail("CONFIG_CYCLE: effective Git reached before cycle rejection")
                with self.trace(reading=cycle_while_reading, before_effective=reject_effective) as trace:
                    with self.assertRaisesRegex(LOOP_STATE.Stop, "include が循環している", msg="CONFIG_CYCLE"):
                        self.snapshot()
                self.assertNotIn(("effective-start", None), trace.events, "CONFIG_CYCLE")

    def test_config_snapshot_passes_same_budget_through_every_phase(self) -> None:
        self.graph()
        budget = self.budget()
        with self.trace() as trace:
            self.successful_snapshot("CONFIG_BUDGET_ID", budget)
        self.assertEqual({"git", "file", "condition", "include-path", "candidates", "bytes"},
                         {phase for phase, _ in trace.budgets})
        for phase, actual in trace.budgets:
            self.assertIs(budget, actual, "CONFIG_BUDGET_ID: " + phase)

    def test_config_snapshot_keeps_callers_item_and_byte_consumption(self) -> None:
        self.graph()
        measured = self.budget()
        self.successful_snapshot("CONFIG_BUDGET: measure", measured)
        self.assertGreater(measured.count, 0)
        self.assertGreater(measured.bytes, 0)
        for kind in ("items", "bytes"):
            with self.subTest(kind=kind):
                limits = {"items": measured.count} if kind == "items" else {"total": measured.bytes}
                self.successful_snapshot("CONFIG_BUDGET: exact control", self.budget(**limits))
                used = self.budget(**limits)
                if kind == "items":
                    used.tick()
                    reason = "項目数"
                else:
                    used.read(1)
                    reason = "総読取量"
                with self.assertRaisesRegex(LOOP_STATE.Stop, reason, msg="CONFIG_BUDGET"):
                    self.snapshot(used)

    def test_config_snapshot_keeps_callers_deadline_at_late_phases(self) -> None:
        self.graph()
        for phase in ("before_effective", "after_effective", "before_candidates"):
            with self.subTest(phase=phase):
                now = [0.0]
                # Replace only the product's clock object, not the time module
                # used by subprocess/unittest.  Real Git still runs normally.
                clock = types.SimpleNamespace(monotonic=lambda: now[0])
                with mock.patch.object(LOOP_STATE, "time", clock):
                    self.successful_snapshot("CONFIG_DEADLINE: normal control", self.budget())
                    budget = self.budget()
                    def expire():
                        now[0] = 11.0
                    with self.trace(**{phase: expire}):
                        with self.assertRaisesRegex(LOOP_STATE.Stop, "60 秒の上限|時間内", msg="CONFIG_DEADLINE"):
                            self.snapshot(budget)

    def test_config_snapshot_rejects_origin_change_after_effective_git(self) -> None:
        self.graph()
        self.successful_snapshot("CONFIG_RECHECK: normal control")
        def change_include():
            self.second.write_text("[contract]\nvalue = changed-after-effective-git\n")
        with self.trace(after_effective=change_include):
            with self.assertRaisesRegex(LOOP_STATE.Stop, "config が実効値の読取中に変わった", msg="CONFIG_RECHECK"):
                self.snapshot()


if __name__ == "__main__": unittest.main()
