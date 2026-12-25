#!/usr/bin/env python3
"""確かめ専用(#577。main には入れない)。R4Q の検査用の実行物を作り、r4q_eperm_probe.py を流す。"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
import build  # noqa: E402

name = sys.argv[1]
with tempfile.TemporaryDirectory(prefix="r4q-", dir=os.environ.get("RUNNER_TEMP")) as work:
    env = build.build_environment(Path(work) / "target", name)
    env["R4Q_PYTHON"] = os.environ.get("R4Q_PYTHON") or sys.executable
    env["TMPDIR"] = work
    done = subprocess.run(["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--test", "r4q", "--no-run",
                           "--message-format=json"], cwd=build.ROOT / "native", env=env, check=True,
                          stdout=subprocess.PIPE)
    found = [item["executable"] for item in map(json.loads, done.stdout.splitlines())
             if item.get("executable") and item["target"]["name"] == "r4q"]
    subprocess.run([sys.executable, "-B", "native/ci/r4q_eperm_probe.py", found[0], "10"], cwd=build.ROOT, env=env,
                   check=True)
