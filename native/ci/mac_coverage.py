#!/usr/bin/env python3
"""native.yml が流す(機種, 操作)の一覧を出し、前の版から抜けと重なりが無いことを確かめる(#603)。

ジョブのまとめ方は見ず、手順のコマンドと機械だけを数える。check_workflow.py の表は使わない(表から抜けた物も見つけるため)。
"""

import argparse
import collections
import json
import re
import sys

from make_dist import no_duplicates, read_json
from source_input_hash import ROOT, git


WORKFLOW = ".github/workflows/native.yml"
PLATFORMS = {"ubuntu-24.04": "linux-x86_64", "ubuntu-24.04-arm": "linux-arm64", "macos-15-intel": "macos-x86_64",
             "macos-15": "macos-arm64"}
OPERATION = re.compile(r"python3 -B native/ci/build\.py ([a-z0-9-]+)(?: |$)")
FIXED_PLATFORM = re.compile(r" --platform ([a-z0-9_-]+)(?: |$)")
# どのジョブも流す準備なので数えない。
IGNORED = {"prepare"}
# 操作 build を分けた 3 つ(#603)。前の版の build は、この 3 つを流したと数える。
SPLIT = {"build": ("build-only", "quality", "build-probe")}


def operations(document):
    """(機種, 操作, 行のほかの欄) → 流す回数。同じ機種の検査を分けて流す行(ほかの欄が違う行)は、重なりと数えない。"""
    found = collections.Counter()
    for name, job in document["jobs"].items():
        rows = job.get("strategy", {}).get("matrix", {}).get("include")
        machines = [(row["runner"], json.dumps({key: value for key, value in row.items() if key not in ("platform", "runner")},
                                               sort_keys=True)) for row in rows] if rows is not None else [(job["runs-on"], "{}")]
        for step in job["steps"]:
            command = step.get("run", "")
            match = OPERATION.match(command)
            if match is None:
                if "native/ci/build.py" in command:
                    raise ValueError(f"{name}: 操作を読めないコマンドです: {command}")
                continue
            if match[1] in IGNORED:
                continue
            fixed = FIXED_PLATFORM.search(command)
            for runner, detail in machines:
                if runner not in PLATFORMS:
                    raise ValueError(f"{name}: 知らない機械です: {runner}")
                if fixed is not None and fixed[1] != PLATFORMS[runner]:
                    raise ValueError(f"{name}: コマンドの機種と機械が違います: {command} / {runner}")
                for operation in SPLIT.get(match[1], (match[1],)):
                    found[PLATFORMS[runner], operation, detail] += 1
    return found


def compare(before, now):
    """前の版(複数)の和と今を比べ、(抜け, 重なり, 足した操作) を返す。"""
    old = {(platform, operation) for document in before for platform, operation, _ in operations(document)}
    counted = operations(now)
    new = {(platform, operation) for platform, operation, _ in counted}
    repeated = sorted({(platform, operation) for (platform, operation, _), number in counted.items() if number != 1})
    return sorted(old - new), repeated, sorted(new - old)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", action="append", required=True, metavar="版",
                        help="比べる前の版(commit)。何回でも書ける。それぞれの native.yml の和と比べる")
    args = parser.parse_args()
    for revision in args.before:
        if revision.startswith("-"):
            parser.error("--before には commit を渡してください")
    try:
        before = [json.loads(git(ROOT, "show", f"{revision}:{WORKFLOW}").decode("utf-8"), object_pairs_hook=no_duplicates)
                  for revision in args.before]
        now = read_json(ROOT / WORKFLOW)
        missing, repeated, added = compare(before, now)
        listed = collections.defaultdict(set)
        for platform, operation, _ in operations(now):
            listed[platform].add(operation)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        print(f"ERROR: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    for platform in PLATFORMS.values():
        print(f"{platform}({len(listed[platform])}): {' '.join(sorted(listed[platform]))}")
    for label, pairs in (("抜け", missing), ("重なり", repeated), ("足した操作", added)):
        print(f"{label}: {len(pairs)}")
        for platform, operation in pairs:
            print(f"  {platform} {operation}")
    return 1 if missing or repeated else 0


if __name__ == "__main__":
    sys.exit(main())
