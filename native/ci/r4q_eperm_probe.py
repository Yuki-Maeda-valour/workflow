#!/usr/bin/env python3
"""確かめ専用(#577。main には入れない)。品質コマンドの用意の前に時間切れになったときの、旧版の親と Rust の親の結果を数える。

- A: 本物の監督で、時間切れだけを短くする(0.01〜0.2 秒)。
- B: 監督の起動を 1 秒遅らせる(時間切れ 0.3 秒)。監督が TERM の処理を置く前に、必ず時間切れになる。
- 旧版の親は os.killpg の呼出しと errno を記録する(動きは変えない)。
"""
import collections
import json
import os
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_r4q as c  # noqa: E402

LOGGING_PARENT = '''import json, os, runpy, sys
original = os.killpg
log = os.path.join(os.getcwd(), "killpg-log")
def killpg(pgid, number):
    try:
        original(pgid, number)
    except OSError as exc:
        with open(log, "a") as f: f.write(f"{int(number)}:{exc.errno} ")
        raise
    with open(log, "a") as f: f.write(f"{int(number)}:ok ")
os.killpg = killpg
sys.argv = [PARENT, *sys.argv[1:]]
sys.path.insert(0, os.path.dirname(PARENT))
runpy.run_path(PARENT, run_name="__main__")
'''
DELAYED = '''import runpy, sys, time
time.sleep(1.0)
sys.argv = [CP, *sys.argv[1:]]
runpy.run_path(CP, run_name="__main__")
'''


def outcome(obs, directory):
    data = obs["result"]
    if "result" in data:
        text = "辞書 returncode=" + c.pair_value(data["result"], "returncode")["int"]
    else:
        text = data["error"]["type"] + ": " + data["error"]["message"]
    log = os.path.join(directory, "killpg-log")
    calls = Path(log).read_text().split() if os.path.exists(log) else None
    if calls is not None:
        # 0:ok と 0:1 の並びは長さが揺れるので、15 と 9 だけを残す。
        text += " / killpg " + " ".join(item for item in calls if not item.startswith("0:"))
    return text + " / state.json " + ("あり" if "state" in obs else "なし")


SHARDS = 4


def main():
    """引数は、検査用の実行物と回数。計画を SHARDS 個のプロセスに分けて同時に流す。"""
    if len(sys.argv) == 3:
        running = [subprocess.Popen([sys.executable, "-B", __file__, *sys.argv[1:], str(i)]) for i in range(SHARDS)]
        sys.exit(max(proc.wait() for proc in running))
    rust = os.path.realpath(sys.argv[1])
    rounds = int(sys.argv[2])
    shard = int(sys.argv[3])
    c.check_legacy_scripts()
    python = os.environ["R4Q_PYTHON"]
    report = c.check_python(python)
    ctx = c.open_context(rust, python, report, c.LOCALE_OF[c.platform_name()], c.temp_root())
    try:
        parent = os.path.join(ctx.temp, "logging_parent.py")
        Path(parent).write_text(f"PARENT = {str(c.PARENT)!r}\n" + LOGGING_PARENT)
        delayed = os.path.join(ctx.temp, "delayed_monitor.py")
        Path(delayed).write_text(f"CP = {str(c.CP_SCRIPT)!r}\n" + DELAYED)
        c.PARENT = Path(parent)
        c.FAKE = Path(delayed)
        plan = [("A", m, t) for t in ("0.01", "0.03", "0.06", "0.1", "0.2") for m in ("legacy", "rust")]
        plan.append(("B", "fake", "0.3"))
        for index, (label, monitor, timeout) in enumerate(plan):
            if index % SHARDS != shard:
                continue
            for grace in ("0", "0.5"):
                for side in ("legacy", "rust"):
                    seen = collections.Counter()
                    for _ in range(rounds):
                        work = os.path.join(ctx.temp, "c", "probe")
                        os.makedirs(work)
                        try:
                            case = c.Case("probe", "rc", "rc", {
                                "argv": c.probe_cmd("--ignore-term", "--term-log", "@D@/terms", "--sleep", "30"),
                                "method": "posix", "timeout": {"float": timeout}, "grace": {"float": grace},
                                "fake": {}, "leftover_ok": True})
                            obs = c.rc_side(ctx, case, side, monitor, work, ctx.token, c.Relax())
                            seen[outcome(obs, work)] += 1
                        except c.Failure as exc:
                            seen["Failure: " + str(exc)] += 1
                        finally:
                            c.remove_tree(work)
                    print(f"EPERM の調べ {label} 監督={monitor} timeout={timeout} grace={grace} 親={side}: "
                          + json.dumps(dict(seen), ensure_ascii=False), flush=True)
    finally:
        c.sweep(ctx.token)
        c.close_context(ctx)


main()
