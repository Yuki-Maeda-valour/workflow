#!/usr/bin/env python3
"""Digest the local git configuration of an attended ship-task run, without the tracking of unrelated branches.

The contract is ship-task/references/integration.md.  Without --expect, print the
value to hold.  With --expect, compare the held value and print the full digest
(the one of git-config-digest.py), taken from the same reading, that
integrate-guard.py and publish-guard.py check.  The unattended loop compares the
full digest itself, so this script refuses to run there.  There is no Rust
version.  Read-only, and it never prints configuration values.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True  # do not leave __pycache__ in the installed plugin

TRACKING = re.compile(r"branch\.(.+)\.(remote|merge|base|vscode-merge-base|gh-merge-base)", re.DOTALL)
INCLUDE = re.compile(r"include(?:if\..*)?\.path", re.DOTALL)
REMOTE = re.compile(r"[^\x00-\x20\x7f./:\\-][^\x00-\x20\x7f/:\\]*")
REF = re.compile(r"refs/(?:heads|remotes)/[^\x00-\x20\x7f]+")
NAME = re.compile(r"[^\x00-\x20\x7f]+")  # git does not read the two keys written by VS Code and gh


def reader():
    spec = importlib.util.spec_from_file_location("git_config_digest", Path(__file__).with_name("git-config-digest.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def text(raw: bytes) -> str:
    """The same decoding as the entries; the locale must not make one name look like two."""
    return raw.decode("utf-8", "surrogateescape")


def read(base, directory: str) -> dict:
    """The same material as git-config-digest.py; a difference can only make the guards stop."""
    git_dir, common_dir, worktree_config = base.locations(directory)
    return {"git-dir": git_dir, "git-common-dir": common_dir,
            "config": base.describe(directory, os.path.join(common_dir, "config")),
            "config.worktree": base.describe(directory, os.path.join(git_dir, "config.worktree")),
            "config.worktree-git-path": worktree_config}


def seal(material: dict) -> str:
    data = json.dumps(material, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(data.encode("ascii")).hexdigest()


def used_branches(base, directory: str, target: str) -> list[str]:
    """The branch checked out here and the base.  A misspelled name would leave the real one uncompared."""
    git = base.git
    head = text(git(directory, "symbolic-ref", "HEAD")).rstrip("\n")
    if not head.startswith("refs/heads/"):
        raise base.Unreadable("作業ブランチにいない")
    branch = head[len("refs/heads/"):]
    if branch == text(os.fsencode(target)):
        raise base.Unreadable("取り込み先のブランチにいる。作業ブランチへ切り替えてから使う")
    # Names only: reading objects could start a program that the unchecked configuration names
    names = [f"refs/remotes/origin/{target}", f"refs/heads/{target}"]
    found = text(git(directory, "for-each-ref", "--format=%(refname)", *names)).splitlines()
    if target == "HEAD" or not {text(os.fsencode(name)) for name in names} & set(found):
        raise base.Unreadable("--base の名前のブランチが無い")
    return [branch, text(os.fsencode(target))]


def without_unrelated(material: dict, used: list[str]) -> dict:
    """Leave out the tracking entries of branches this work does not use, and the note of VS Code; keep everything unusual."""
    found = material["config"]
    others = material["config.worktree"]
    keys = {key for part in (found, others) for key, _ in part.get("entries", [])}
    # Entries of an included file are not enumerated, so nothing is left out
    if found["kind"] != "file" or any(INCLUDE.fullmatch(key) for key in keys):
        return material
    used = [name.casefold() for name in used]

    def unrelated(key: str, value: str | None) -> bool:
        match = TRACKING.fullmatch(key)
        if match is None or value is None:
            return False
        if match[2] == "vscode-merge-base":  # VS Code adds it to the branch it has open, and nothing here reads it
            return NAME.fullmatch(value) is not None
        if match[1].casefold() in used:
            return False
        if match[2] == "remote":
            return REMOTE.fullmatch(value) is not None and f"remote.{value}.url" in keys
        return (NAME if match[2] == "gh-merge-base" else REF).fullmatch(value) is not None

    entries = [entry for entry in found["entries"] if not unrelated(*entry)]
    return {**material, "config": {**found, "entries": entries}, "used": used}


def main() -> int:
    parser = argparse.ArgumentParser()
    for name in ("dir", "base"):
        parser.add_argument(f"--{name}", required=True)
    parser.add_argument("--expect")
    args = parser.parse_args()
    if "DEV_WORKFLOW_LOOP_ITER" in os.environ:
        print("無人の実行では使わない", file=sys.stderr)
        return 2
    try:
        base = reader()
    except OSError:
        print("隣の git-config-digest.py を読めない", file=sys.stderr)
        return 2
    if (args.expect is not None and not base.EXPECT.match(args.expect)) or not os.path.isdir(args.dir):
        print("--expect か --dir の形が違う", file=sys.stderr)
        return 2
    try:
        used = used_branches(base, args.dir, args.base)
        material = read(base, args.dir)
    except base.Unreadable as exc:
        print(str(exc), file=sys.stderr)
        return 2
    compared = without_unrelated(material, used)
    value = seal(compared)
    if args.expect is None:
        print(value)
        return 0
    if value != args.expect:
        print("git の設定が控えた値と違う(ほかのブランチの追跡の行などは比べていない)", file=sys.stderr)
        return 1
    skipped = len(material["config"].get("entries", [])) - len(compared["config"].get("entries", []))
    print(f"比べていない行: ほかのブランチの追跡など {skipped} 行", file=sys.stderr)
    print(seal(material))
    return 0


if __name__ == "__main__":
    sys.exit(main())
