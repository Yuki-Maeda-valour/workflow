#!/usr/bin/env python3
"""確かめ専用(#577。main には入れない)。R4Q の時間切れのケースを、4 列で合わせて 20 回くり返す。引数は機械の名前。"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time

sys.dont_write_bytecode = True
import build  # noqa: E402

LANES, EACH = 4, 5
name = sys.argv[1]
with tempfile.TemporaryDirectory(prefix="r4q-", dir=os.environ.get("RUNNER_TEMP")) as work:
    env = build.build_environment(Path(work) / "target", name)
    env["R4Q_PYTHON"] = os.environ.get("R4Q_PYTHON") or sys.executable
    env["TMPDIR"] = work
    extra = ["--target", "x86_64-unknown-linux-musl"] if name.startswith("linux-") else []
    done = subprocess.run(["cargo", "test", "--locked", *extra, "-p", "dev-workflow-cli", "--test", "r4q", "--no-run",
                           "--message-format=json"], cwd=build.ROOT / "native", env=env, check=True,
                          stdout=subprocess.PIPE)
    rust = [item["executable"] for item in map(json.loads, done.stdout.splitlines())
            if item.get("executable") and item["target"]["name"] == "r4q"][0]
    ids = [f"rc-posix-{case}-{parent}-{monitor}" for case in ("timeout-term", "timeout-ignore-term", "timeout-grace0",
                                                            "sigchld-ignored")
           for parent in ("legacy", "rust") for monitor in ("legacy", "rust")]
    lock, bad = threading.Lock(), []

    def lane(number):
        for turn in range(EACH):
            started = time.monotonic()
            run = subprocess.run([sys.executable, "-B", "native/ci/check_r4q.py", "--rust", rust, "--only", *ids],
                                 cwd=build.ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            text = run.stdout.decode("utf-8", "replace")
            with lock:
                print(f"くり返し 列 {number} 回 {turn}: 終了値 {run.returncode} {time.monotonic() - started:.0f} 秒",
                      flush=True)
                for line in text.splitlines():
                    if run.returncode or "流し直し" in line or line.startswith("R4Q の比較: "):
                        print("  | " + line, flush=True)
            if run.returncode:
                bad.append((number, turn))
    threads = [threading.Thread(target=lane, args=(n,)) for n in range(LANES)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    print(f"くり返しの結果: 全 {LANES * EACH} 回・不合格 {len(bad)} 回", flush=True)
    sys.exit(1 if bad else 0)
