"""R4Q(#494)の比較器 check_r4q.py の自己検査。誤った結果・未実行・対象外の置き換えを合格にしないことを確かめる。

使い方(cargo test --locked -p dev-workflow-cli --test r4q -- --r4q-compare が比較器と並べて起動する):
    R4Q_PYTHON=<本家 3.10.11> TMPDIR=<一時の場所> python3 -B native/ci/test_r4q.py

- わざと誤った Rust の代わり(旧版のコピーを 1 か所だけ変えたもの)を --rust へ渡し、比較器が不合格にすることを
  確かめる(設計の Task 3.2 の表)。誤りの無いコピー(合格の対照)は、同じケースで合格になることも確かめる。
- ケースの欠落・重複・0 件・skip・時間切れ・両側の同じ誤り・基準でない Python・外すべき変数の残り・残った
  一時フォルダとプロセス、緩め方の誤り(一覧に無い欄・nonce と pid の確かめを省く)を不合格にすることを確かめる。
- Linux では、比較器を補助(r4q_probe の hold)の保持の途中で KILL し、補助と保持した子が 30 秒以内に消えることを
  確かめる(自己検査は自分の subreaper を 0 に戻し、waitpid(-1) を使わない)。
- 起動の遅れを差し込み、用意が時間切れに間に合わない回を流し直すこと・最後まで間に合わなければ不合格にすること・
  誤った Rust の代わり(TERM を送らない・早く止める)を流し直しで見逃さないことを確かめる(#577)。
- 一時フォルダは TMPDIR(無ければ RUNNER_TEMP)の下にだけ作り、作って控えた正確なパスだけを消す。
- 0 件・skip・失敗のどれかがあれば、終了値 1 で終わる。
"""
from __future__ import annotations

import concurrent.futures
import contextlib
import ctypes
import importlib.util
import io
import json
import os
import re
import signal
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check_r4q as checker  # noqa: E402

LINUX = checker.LINUX
MAC = checker.MAC
PYTHON = os.environ.get("R4Q_PYTHON", "")
STATE = {"temp": None, "fakes": {}}


def temp():
    return STATE["temp"]


def base_for(name):
    """比較器の子に渡す、専用の一時の場所(TMPDIR)。"""
    return tempfile.mkdtemp(prefix=f"base-{name}-", dir=temp())


def edit(text, edits):
    for old, new, *count in edits:
        want = count[0] if count else 1
        if text.count(old) != want:
            raise AssertionError(f"直す所が {want} か所でない({text.count(old)} か所): {old[:60]!r}")
        text = text.replace(old, new)
    return text


def make_fake(name, ls=(), cp=(), extra="", rust_head=None):
    """旧版のコピーを動かす偽の Rust(検査用の実行物と同じ引数を受ける)。ls・cp は旧版のコピーへの書き換え。"""
    if name in STATE["fakes"]:
        return STATE["fakes"][name]
    folder = os.path.join(temp(), "fakes", name)
    os.makedirs(folder)
    Path(folder, "loop-supervisor.py").write_text(edit(checker.LS_SCRIPT.read_text(encoding="utf-8"), ls),
                                                  encoding="utf-8")
    Path(folder, "check-process.py").write_text(edit(checker.CP_SCRIPT.read_text(encoding="utf-8"), cp),
                                                encoding="utf-8")
    rust = os.path.join(folder, "rust")
    Path(rust).write_text(f"#!{PYTHON} -B\n" + textwrap.dedent(f"""\
        import importlib.util, json, os, runpy, sys
        sys.dont_write_bytecode = True
        HERE = {folder!r}
        # EXTRA
        flag = sys.argv[1] if len(sys.argv) > 1 else ""
        if flag in ("--r4q-loop-supervisor", "--r4q-check-process"):
            script = os.path.join(HERE, "loop-supervisor.py" if flag == "--r4q-loop-supervisor" else "check-process.py")
            sys.argv = [script] + sys.argv[2:]
            runpy.run_path(script, run_name="__main__")
        elif flag == "--r4q-run-command":
            spec = importlib.util.spec_from_file_location("r4q_legacy_parent", {str(checker.PARENT)!r})
            parent = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(parent)
            parent.main([sys.argv[2], os.path.join(HERE, "rust")], script=os.path.join(HERE, "check-process.py"),
                        legacy_head=[sys.executable, "-B", {str(checker.CP_SCRIPT)!r}], rust_head={rust_head!r})
        elif flag == "--r4q-strerror":
            print(json.dumps({{str(n): os.strerror(n) for n in range(0, int(sys.argv[2]) + 1)}}))
        else:
            sys.exit(2)
        """).replace("# EXTRA\n", extra + "\n"), encoding="utf-8")
    os.chmod(rust, stat.S_IRWXU)
    STATE["fakes"][name] = rust
    return rust


# 起動の遅れを差し込んで比較器を流す入口。遅れの目印のファイルは、比較の前の確かめ(r4q_probe を 1 回起動する)の後に置く。
SLOW_DRIVER = """\
import json, sys
from pathlib import Path
sys.dont_write_bytecode = True
spec = json.loads(sys.argv[1])
sys.path.insert(0, spec["here"])
import check_r4q as checker
if spec["probe"]:
    checker.PROBE_SOURCE = Path(spec["probe"])
if spec["misses"] is not None:
    checker.KILLPG_MISSES_NEW_CHILD = spec["misses"]
if spec["timeouts"]:
    checker.READY_TIMEOUTS[:] = spec["timeouts"]
original = checker.open_context
def open_context(*args, **kwargs):
    ctx = original(*args, **kwargs)
    Path(spec["flag"]).touch()
    return ctx
checker.open_context = open_context
sys.exit(checker.main(sys.argv[2:]))
"""


def run_checker(rust, ids, *options, timeout=900, slow=None):
    """比較器を子として流す。戻り値は (終了値, 出力, ID ごとの結果)。slow は SLOW_DRIVER に渡す遅れの差し込み。"""
    entry = [str(HERE / "check_r4q.py")] if slow is None else ["-c", SLOW_DRIVER, json.dumps(slow)]
    env = {"PATH": os.environ.get("PATH", checker.CHILD_PATH), "R4Q_PYTHON": PYTHON, "TMPDIR": base_for("run"),
           "LANG": os.environ.get("LANG", "C.UTF-8")}
    done = subprocess.run([sys.executable, "-B", *entry, "--rust", rust, *options, "--only", *ids],
                          env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          timeout=timeout)
    text = done.stdout.decode("utf-8", "replace")
    results = {}
    for line in text.splitlines():
        match = re.match(r"(合格|不合格|未実施) (\S+) ", line)
        if match:
            results[match.group(2)] = (match.group(1), line)
    left = os.listdir(env["TMPDIR"])
    if left:
        raise AssertionError(f"比較器が一時の場所に物を残した: {left}")
    os.rmdir(env["TMPDIR"])
    return done.returncode, text, results


# ---- 誤った Rust の代わり(設計の Task 3.2 の表) ----

LS_KEYS = [("    raw = (json.dumps(result, sort_keys=True) + '\\n').encode()",
            "    raw = (json.dumps(result) + '\\n').encode()")]
LS_TERM_ONCE = [("STOP = 0\n", "STOP = 0\nTERM_SENT = []\n"),
                ("        signal_owned(signal.SIGTERM if time.monotonic() < term_end else signal.SIGKILL)",
                 "        term = time.monotonic() < term_end\n"
                 "        signal_owned(signal.SIGKILL if not term else (0 if TERM_SENT else signal.SIGTERM))\n"
                 "        if term:\n            TERM_SENT.append(1)")]
LS_GRACE0_TERM = [("    term_end = time.monotonic() + grace", "    term_end = time.monotonic() + max(grace, 0.1)")]
LS_EMPTY_MASK = [("    process = subprocess.Popen(argv, start_new_session=True, close_fds=True)",
                  "    signal.pthread_sigmask(signal.SIG_SETMASK, [])\n"
                  "    process = subprocess.Popen(argv, start_new_session=True, close_fds=True)")]
LS_NO_RESTORE = [("    process = subprocess.Popen(argv, start_new_session=True, close_fds=True)",
                  "    process = subprocess.Popen(argv, start_new_session=True, close_fds=True, restore_signals=False)")]
LS_ENOEXEC_SH = [("    process = subprocess.Popen(argv, start_new_session=True, close_fds=True)",
                  "    try:\n        process = subprocess.Popen(argv, start_new_session=True, close_fds=True)\n"
                  "    except OSError as exc:\n        if exc.errno != errno.ENOEXEC:\n            raise\n"
                  "        process = subprocess.Popen(['sh', *argv], start_new_session=True, close_fds=True)")]
LS_NO_SUBREAPER = [("    if libc.prctl(36, 1, 0, 0, 0):  # PR_SET_CHILD_SUBREAPER", "    if False:  # PR_SET_CHILD_SUBREAPER")]
LS_NO_PDEATHSIG = [("    if libc.prctl(1, signal.SIGTERM, 0, 0, 0):  # PR_SET_PDEATHSIG", "    if False:  # PR_SET_PDEATHSIG")]
LS_MESSAGE = [("print(f'子プロセスの回収を確認できない: {exc}', file=sys.stderr)",
               "print(f'子プロセスの回収を確認できない:{exc}', file=sys.stderr)")]
LS_KEYERROR_PID = [("    process.returncode = statuses[process.pid]", "    process.returncode = statuses[process.pid + 1]")]
LS_NOARGS_CHECK = [("    if sys.argv[1:] == ['--check']:", "    if sys.argv[1:] in (['--check'], []):")]
CP_SEPARATORS = [("    raw = (json.dumps(result) + '\\n').encode()",
                  "    raw = (json.dumps(result, separators=(',', ':')) + '\\n').encode()")]
CP_WRONG_NONCE = [("    result['nonce'] = args.nonce", "    result['nonce'] = args.nonce + 'x'")]
CP_CLOSE_EARLY = [("""        try:
            # この呼出しまで poll/wait/communicate をしない。異常終了も未回収で保持する。
            stop_group(process, grace)
        finally:
            # 読み口はプロセスグループの停止を確かめるまで閉じない。先に閉じると、TERM で終わったコマンドの通知を
            # anchor が書けずに終わり、プロセスグループが回収前の終了済みだけになる(macOS はそのプロセスグループへの KILL を EPERM で返す)。
            os.close(read_fd)""", """        os.close(read_fd)
        stop_group(process, grace)""")]
CP_ANCHOR_POPEN = "        process = subprocess.Popen(argv, close_fds=True)"
CP_EMPTY_MASK = [(CP_ANCHOR_POPEN, "        signal.pthread_sigmask(signal.SIG_SETMASK, [])\n" + CP_ANCHOR_POPEN)]
CP_NO_RESTORE = [(CP_ANCHOR_POPEN, "        process = subprocess.Popen(argv, close_fds=True, restore_signals=False)")]
CP_ENV_ORDER = [(CP_ANCHOR_POPEN,
                 "        process = subprocess.Popen(argv, close_fds=True, env=dict(sorted(os.environ.items())))")]
CP_NO_LC_CTYPE = [(CP_ANCHOR_POPEN, "        os.environ.pop('LC_CTYPE', None)\n" + CP_ANCHOR_POPEN)]
CP_SHORT_NONCE = [("    nonce = secrets.token_hex(32)", "    nonce = secrets.token_hex(31)", 2)]
CP_SAME_NONCE = [("    nonce = secrets.token_hex(32)", "    nonce = '0' * 64", 2)]
CP_LEFTOVER = [(CP_ANCHOR_POPEN, "        subprocess.Popen(['sh', '-c', 'sleep 30; :', 'x', *argv[-1:]], start_new_session=True)\n"
                + CP_ANCHOR_POPEN)]
CP_RECORD_MODE = [("    fd = os.open(args.result, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)",
                   "    fd = os.open(args.result, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)")]
CP_TERM_TWICE = [("""    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    time.sleep(grace)""", """    try:
        os.killpg(process.pid, signal.SIGTERM)
        time.sleep(0.05)
        os.killpg(process.pid, signal.SIGTERM)
        time.sleep(0.05)
    except ProcessLookupError:
        pass
    time.sleep(grace)""")]
CP_NO_TERM = [("        os.killpg(process.pid, signal.SIGTERM)\n", "        os.killpg(process.pid, 0)\n")]
CP_EARLY_STOP = [("        deadline = time.monotonic() + timeout\n        while not stop.number:",
                  "        deadline = time.monotonic() + 0.3\n        while not stop.number:")]
CP_PIDFD_FALLBACK = [("""        raise RecoveryError("Linux の監督に必要な pidfd がない")""", """        method = 'posix'""")]

# 合格の対照に使うケース(呼出履歴が出ないもの。偽の Rust は旧版のコピーのパスを呼出履歴に出すため)。
POSITIVE_LINUX = ["ls-basic-exit3", "ls-timeout-ignore-term", "ls-timeout-grace0", "ls-mask", "ls-enoexec",
                  "ls-grandchild-double", "ls-pdeathsig", "ls-timeout-zero", "ls-noargs", "cp-linux-exit3",
                  "rc-linux-exit3-legacy-rust", "rc-posix-timeout-term-rust-rust", "probe-posix-mask-rust-rust",
                  "probe-posix-env-order-rust-rust", "probe-posix-lc-c-rust-rust", "probe-posix-basic-rust-rust",
                  "probe-posix-env-none-rust-rust", "cp-anchor-exit3"]
POSITIVE_MAC = ["ls-timeout-zero", "ls-noargs", "rc-posix-timeout-term-rust-rust", "probe-posix-mask-rust-rust",
                "probe-posix-env-order-rust-rust", "probe-posix-lc-c-rust-rust", "probe-posix-basic-rust-rust",
                "probe-posix-env-none-rust-rust", "cp-anchor-exit3", "rc-linux-reject-rust-rust"]


class WrongRustTests(unittest.TestCase):
    """わざと誤った Rust の代わりを、決めたケースが不合格にする(合格の対照も同じケースで確かめる)。"""

    def assert_found(self, fake, ids, word=None):
        code, text, results = run_checker(fake, ids)
        failed = [i for i in ids if results.get(i, ("",))[0] == "不合格"]
        self.assertTrue(failed, f"誤りを見つけなかった: {ids}\n{text[-3000:]}")
        self.assertEqual(1, code, text[-2000:])
        if word is not None:
            self.assertTrue(any(word in results[i][1] for i in failed), f"不合格の理由に {word!r} が無い:\n"
                            + "\n".join(results[i][1][:600] for i in failed))

    def test_positive_control_passes_every_case_used_below(self):
        ids = POSITIVE_LINUX if LINUX else POSITIVE_MAC
        code, text, results = run_checker(make_fake("same"), ids)
        self.assertEqual(0, code, text[-4000:])
        for case_id in ids:
            status = results.get(case_id, ("無い",))[0]
            # Mac で流さない ls- のケースは、閉じた一覧の未実施(成功に数えない)。
            self.assertIn(status, ("合格", "未実施") if MAC else ("合格",), case_id)

    def linux_only(self, ids):
        """Mac では setup の後で結果が決まる ls- のケースを流さない(閉じた一覧)。その一覧に入っていることを確かめる。"""
        if MAC:
            for case_id in ids:
                self.assertIn(case_id, checker.MAC_SKIPPED_LS)
            return True
        return False

    def test_record_key_order(self):
        if not self.linux_only(["ls-basic-exit3"]):
            self.assert_found(make_fake("keys", ls=LS_KEYS), ["ls-basic-exit3"], "record")

    def test_record_separators_of_the_linux_worker(self):
        if LINUX:
            self.assert_found(make_fake("separators", cp=CP_SEPARATORS), ["cp-linux-exit3"], "record")
        else:
            self.assertNotIn("rc-linux-exit3-rust-rust", [case.id for case in checker.rc_cases()])

    def test_term_is_not_resent(self):
        if not self.linux_only(["ls-timeout-ignore-term"]):
            self.assert_found(make_fake("term-once", ls=LS_TERM_ONCE), ["ls-timeout-ignore-term"], "2 回より少ない")

    def test_posix_grace_zero_term_count_outside_the_legacy_range(self):
        # POSIX の方式の grace=0 は 0 か 1 だけを認める(06:58)。TERM を 2 回送る誤りは不合格にする。
        self.assert_found(make_fake("posix-term-twice", cp=CP_TERM_TWICE), ["rc-posix-timeout-grace0-rust-rust"],
                          "0 か 1 でない")

    def test_term_is_sent_with_grace_zero(self):
        if not self.linux_only(["ls-timeout-grace0"]):
            self.assert_found(make_fake("grace0", ls=LS_GRACE0_TERM), ["ls-timeout-grace0"], "terms")

    def test_pidfd_missing_falls_back_to_posix(self):
        if MAC:
            self.assert_found(make_fake("fallback", cp=CP_PIDFD_FALLBACK), ["rc-linux-reject-rust-rust"])
            return
        # Linux の実プロセスでは pidfd が必ずあるので現れない(設計の表)。Mac の一覧に拒否のケースがあること、
        # 差し替えの否定の検査(r4q_units.rs の FallbackToPosix)があることを確かめる。
        with mock.patch.object(checker, "LINUX", False), mock.patch.object(checker, "MAC", True):
            ids = [case.id for case in checker.rc_cases()]
        for combo in ("legacy-legacy", "legacy-rust", "rust-legacy", "rust-rust"):
            self.assertIn(f"rc-linux-reject-{combo}", ids)
        units = (checker.ROOT / "native/crates/cli/tests/r4q_units.rs").read_text(encoding="utf-8")
        self.assertIn("Mutation::FallbackToPosix", units)

    def test_empty_mask_and_signals_not_restored(self):
        self.assert_found(make_fake("mask-anchor", cp=CP_EMPTY_MASK), ["probe-posix-mask-rust-rust"], "blocked")
        self.assert_found(make_fake("restore-anchor", cp=CP_NO_RESTORE), ["probe-posix-basic-rust-rust"], "ignored")
        if not self.linux_only(["ls-mask"]):
            self.assert_found(make_fake("mask-ls", ls=LS_EMPTY_MASK), ["ls-mask"], "blocked")
            self.assert_found(make_fake("restore-ls", ls=LS_NO_RESTORE), ["ls-mask"], "ignored")

    def test_environment_order_and_lc_ctype(self):
        self.assert_found(make_fake("env-order", cp=CP_ENV_ORDER), ["probe-posix-env-order-rust-rust"], "env")
        self.assert_found(make_fake("lc-ctype", cp=CP_NO_LC_CTYPE), ["probe-posix-lc-c-rust-rust"], "env")

    def test_enoexec_runs_sh(self):
        if not self.linux_only(["ls-enoexec"]):
            self.assert_found(make_fake("enoexec", ls=LS_ENOEXEC_SH), ["ls-enoexec"])

    def test_grandchild_left_and_no_pdeathsig(self):
        if not self.linux_only(["ls-grandchild-double", "ls-pdeathsig"]):
            self.assert_found(make_fake("subreaper", ls=LS_NO_SUBREAPER), ["ls-grandchild-double"], "残ったプロセス")
            self.assert_found(make_fake("pdeathsig", ls=LS_NO_PDEATHSIG), ["ls-pdeathsig"], "record")

    def test_read_end_closed_before_the_group_stops(self):
        # Linux は、anchor が EPIPE で 97 になり、品質コマンドの stderr のファイルに 97 の行が入る。Mac は EPERM。
        self.assert_found(make_fake("close-early", cp=CP_CLOSE_EARLY), ["rc-posix-timeout-term-rust-rust"])

    def test_exit_text_and_cross_combination(self):
        self.assert_found(make_fake("message", ls=LS_MESSAGE), ["ls-timeout-zero"], "stderr")
        if LINUX:
            self.assert_found(make_fake("wrong-nonce", cp=CP_WRONG_NONCE), ["rc-linux-exit3-legacy-rust"], "nonce")

    def test_record_permissions_are_compared(self):
        # 記録を 0o644 で作る誤り。Mac の check-process の --linux も、記録を作った後の 97 なので同じケースで見つかる。
        self.assert_found(make_fake("record-mode", cp=CP_RECORD_MODE), ["cp-linux-exit3"], "record_mode")

    def test_monitor_head_of_the_other_kind_fails(self):
        # 頭を取り違えた偽の親(Rust の監督の回に、旧版の監督を起動する)を、監督の argv の頭の確かめが見つける。
        wrong = make_fake("wrong-head", rust_head=[PYTHON, "-B", str(checker.CP_SCRIPT)])
        self.assert_found(wrong, ["probe-posix-basic-rust-rust"], "この回の監督(rust)の頭でない")

    def test_leftover_process_fails(self):
        self.assert_found(make_fake("leftover", cp=CP_LEFTOVER), ["cp-anchor-exit3"], "残ったプロセス")

    def test_timeout_fails(self):
        fake = make_fake("sleep", extra="import time\nif sys.argv[1:2] == ['--r4q-loop-supervisor']: time.sleep(60)")
        start = time.monotonic()
        code, text, results = run_checker(fake, ["ls-help"], "--run-timeout", "3")
        self.assertEqual(1, code)
        self.assertEqual("不合格", results["ls-help"][0])
        self.assertIn("時間切れ", results["ls-help"][1])
        self.assertLess(time.monotonic() - start, 60)

    def test_nonce_rules_are_not_skipped(self):
        # 規則と違う緩め方(長さや一致を確かめずに伏せる)なら通ってしまう誤り。
        self.assert_found(make_fake("short-nonce", cp=CP_SHORT_NONCE), ["probe-posix-basic-rust-rust"],
                          "16 進の小文字 64 字でない")
        code, text, results = run_checker(make_fake("same-nonce", cp=CP_SAME_NONCE),
                                          ["probe-posix-basic-rust-rust", "probe-posix-env-none-rust-rust"])
        self.assertEqual(1, code)
        self.assertIn("nonce が前の回と同じ", text)

    def test_injected_mistakes_are_checked_by_the_rust_unit_tests(self):
        # 差し替えで見つける誤り(設計の表の 3 行)は、r4q_units.rs の否定の検査が、壊した応答で固定期待と必ず
        # 食い違うことを示す。その否定の検査が全部あることを確かめる。
        units = (checker.ROOT / "native/crates/cli/tests/r4q_units.rs").read_text(encoding="utf-8")
        for name in ("IgnoreEperm", "EpermAsAbsent", "SendByPid", "SkipStarttime", "ReapAnchorEarly",
                     "FallbackToPosix", "SkipTermWithZeroGrace"):
            self.assertIn(f"Mutation::{name}", units)

    def test_keyerror_pid_is_checked(self):
        # 規則と違う緩め方(pid を記録した値と照らさずに伏せる)なら通ってしまう誤り。
        if not self.linux_only(["ls-sigchld-ignored"]):
            self.assert_found(make_fake("keyerror", ls=LS_KEYERROR_PID), ["ls-sigchld-ignored"], "KeyError の pid")


def slow_spec(name, *, probe=None, timeouts=None, misses=None):
    """遅れの差し込みの設定。目印のファイルは、ケースのフォルダと、残り物を調べる一時の場所の外に置く。
    probe は r4q_probe.c の始まりに入れる文(FLAG は目印のパス)。"""
    folder = os.path.join(temp(), "slow-" + name)
    os.makedirs(folder)
    flag = os.path.join(folder, "flag")
    spec = {"here": str(HERE), "flag": flag, "probe": None, "timeouts": timeouts, "misses": misses}
    if probe is not None:
        head = "static int state_mode(int argc, char **argv) {\n"
        source = Path(folder, "r4q_probe.c")
        source.write_text(edit(checker.PROBE_SOURCE.read_text(encoding="utf-8"),
                               [(head, head + probe.replace("FLAG", json.dumps(flag)))]), encoding="utf-8")
        spec["probe"] = str(source)
    return spec


def cp_late_child(flag):
    """macOS の killpg の順(一覧を写し取る → 子が生まれる → 一覧の相手だけに送る)を、目印がある 1 回だけ作る旧版の写し。
    監督は、写し取りが済むまで品質コマンドを起動しない。"""
    return [
        ("def stop_group(process, grace):\n", textwrap.dedent(f"""\
            FLAG = {flag!r}


            def wait_until(done):
                deadline = time.monotonic() + 60
                while not done():
                    if time.monotonic() > deadline:
                        raise SystemExit("順を作れない")
                    time.sleep(.005)


            def members(pgid):
                rows = subprocess.run(["ps", "-A", "-o", "pid=,pgid="], stdout=subprocess.PIPE, check=True).stdout
                return {{int(pid) for pid, group in map(bytes.split, rows.splitlines()) if int(group) == pgid}}


            def kill_listed_members(pgid):
                if not os.path.exists(FLAG):
                    os.killpg(pgid, signal.SIGKILL)
                    return
                listed = members(pgid)
                Path(FLAG + ".listed").touch()
                wait_until(lambda: members(pgid) - listed)
                for pid in listed:
                    os.kill(pid, signal.SIGKILL)
                os.unlink(FLAG)


            """) + "def stop_group(process, grace):\n"
         "    if os.path.exists(FLAG):\n        wait_until(lambda: os.path.exists(FLAG + '.reached'))\n"),
        ("        os.killpg(process.pid, signal.SIGKILL)\n", "        kill_listed_members(process.pid)\n"),
        ("        process = subprocess.Popen(argv, close_fds=True)\n",
         "        if os.path.exists(FLAG):\n            Path(FLAG + '.reached').touch()\n"
         "            wait_until(lambda: os.path.exists(FLAG + '.listed'))\n"
         "        process = subprocess.Popen(argv, close_fds=True)\n")]


def combos(key):
    return [f"{key}-{parent}-{monitor}" for parent in ("legacy", "rust") for monitor in ("legacy", "rust")]


class ReadyRunTests(unittest.TestCase):
    """用意の確かめ(#577)の実プロセスの検査。Linux と Mac の両方で流れる POSIX の方式のケースを使う。時間切れを待つ間は
    眠るだけなので、並べて流す。"""

    CONTENTS = ("timeout-term", "timeout-ignore-term", "timeout-grace0")

    @classmethod
    def setUpClass(cls):
        same = make_fake("same")
        jobs = {}
        for content in cls.CONTENTS:
            jobs[content] = (same, combos(f"rc-posix-{content}"), slow_spec(
                content, probe="    if (unlink(FLAG) == 0) sleep(3);\n"))
        spec = slow_spec("monitor")
        head = "def anchor(fd, nonce, argv):\n"
        jobs["monitor"] = (make_fake("slow-monitor", cp=[(head, head + (
            f"    try:\n        os.unlink({spec['flag']!r})\n        time.sleep(3)\n"
            "    except FileNotFoundError:\n        pass\n"))]), combos("rc-posix-timeout-grace0"), spec)
        jobs["always"] = (same, combos("rc-posix-timeout-grace0"), slow_spec(
            "always", probe="    if (access(FLAG, F_OK) == 0) sleep(30);\n", timeouts=["0.2", "0.4", "0.6"]))
        for name, misses in (("late-child", True), ("late-child-not-allowed", False)):
            spec = slow_spec(name, misses=misses)
            jobs[name] = (make_fake(name, cp=cp_late_child(spec["flag"])), ["rc-posix-timeout-grace0-rust-rust"], spec)
        jobs["no-term"] = (make_fake("no-term", cp=CP_NO_TERM), ["rc-posix-timeout-term-rust-rust"], None)
        jobs["early"] = (make_fake("early-stop", cp=CP_EARLY_STOP), ["rc-posix-timeout-grace0-rust-rust"], None)
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            futures = {name: pool.submit(run_checker, rust, ids, slow=slow) for name, (rust, ids, slow) in jobs.items()}
        cls.jobs, cls.futures = jobs, futures

    def result(self, name):
        code, text, results = self.futures[name].result()
        self.assertEqual(sorted(self.jobs[name][1]), sorted(results), text[-3000:])
        return code, text, results

    def assert_run_again(self, name):
        code, text, results = self.result(name)
        self.assertEqual(0, code, text[-4000:])
        self.assertEqual({"合格"}, {status for status, _ in results.values()})
        self.assertFalse(os.path.exists(self.jobs[name][2]["flag"]), "遅れが 1 回も起きていない")
        self.assertRegex(text, r"\n  流し直し\(rc-posix-timeout-\S+・\S+×\S+: 時間切れ 1\.5 秒・用意 .*・結果 .*\)→ 時間切れ 6\.5 秒")
        self.assertRegex(text, r"時間切れを長くして流し直した回数: [12] 回\n(不合格|R4Q の比較: )")

    def test_command_that_starts_late_once_is_run_again(self):
        for content in self.CONTENTS:
            with self.subTest(content=content):
                self.assert_run_again(content)

    def test_monitor_that_starts_late_once_is_run_again(self):
        # 監督が TERM の処理を置く前に終わる(Mac では、続く KILL の killpg が EPERM になる)。
        self.assert_run_again("monitor")

    def test_child_born_during_the_group_kill_is_run_again_only_where_the_kill_can_miss_it(self):
        # #610: 監督が品質コマンドを fork している間に群への KILL が送られ、生まれた子に届かない順。
        self.assert_run_again("late-child")
        found = r"残ったプロセス: pid \d+・親 \d+・群 \d+・状態 [SRI]"
        self.assertRegex(self.result("late-child")[1],
                         r"\n  流し直し\(.*" + re.escape(checker.LATE_CHILD_FORM) + r"\(" + found)
        code, _, results = self.result("late-child-not-allowed")
        self.assertEqual(1, code)
        (status, line), = results.values()
        self.assertEqual("不合格", status)
        self.assertRegex(line, r"決まった形のどれでもない.*プロセスグループの不在を確認できない.*" + found)
        self.assertFalse(os.path.exists(self.jobs["late-child-not-allowed"][2]["flag"]))

    def test_command_that_is_always_late_fails_with_the_reason(self):
        code, text, results = self.result("always")
        self.assertEqual(1, code)
        for status, line in results.values():
            self.assertEqual("不合格", status)
            self.assertRegex(line, r"最も長い時間切れでも.*時間切れ 0\.6 秒・用意 印なし・結果 ")
        self.assertIn("時間切れを長くして流し直した回数: 2 回", text)

    def test_missing_term_and_early_stop_are_not_hidden_by_the_check(self):
        for name, word in (("no-term", "TERM を受けていない"), ("early", "早すぎる終わり")):
            with self.subTest(name=name):
                code, text, results = self.result(name)
                self.assertEqual(1, code)
                (status, line), = results.values()
                self.assertEqual("不合格", status)
                self.assertIn(word, line)


class ReadyRuleTests(unittest.TestCase):
    """用意の確かめ(#577)の判定と流し直しの決まりを、作った観測で確かめる。"""

    NONCE = {"str": checker.hexs("a" * 64)}

    def setUp(self):
        with mock.patch.object(checker, "LINUX", True), mock.patch.object(checker, "MAC", False):
            self.cases = {case.id: case for case in [*checker.cli_cases(), *checker.rc_cases()]}

    def judge(self, case_id, obs, *, ended=103.1, ready=None, stopped=None, state=False, mac=False, late_child=False):
        """起動の前の時刻が 100 秒・時間切れが 1.5 秒の回を判定する。"""
        case = checker.at_stage(mock.Mock(stages={}), self.cases[case_id], "key")
        marks = dict({"ready": ready}, **({"stopped": stopped} if "stopped" in case.params["ready"] else {}))
        return checker.judge_ready(case, 100.0, ended, marks, state, obs, "rust×rust", mac, late_child)

    @staticmethod
    def rc(data):
        return {"exit": 0, "parent_stderr": b"", "result": data}

    def timed_out(self, method="posix", code=-9, **changes):
        pairs = checker.timeout_dict(method, code, self.NONCE)
        return self.rc({"result": [[key, changes.get(bytes.fromhex(key["str"]).decode(), value)] for key, value in pairs]})

    @staticmethod
    def error(message, kind="RecoveryError"):
        return ReadyRuleTests.rc({"error": {"type": kind, "message": message}})

    def test_targets_are_the_cases_that_wait_for_the_timeout(self):
        linux = {f"rc-{method}-{content}" for method in ("linux", "posix") for content in ReadyRunTests.CONTENTS}
        linux |= {"rc-linux-sigchld-ignored", "rc-linux-supervisor-stopped"}
        want = {case_id for key in linux for case_id in combos(key)} | {
            "ls-timeout-term", "ls-timeout-ignore-term", "ls-timeout-grace0", "ls-grace-nan", "ls-sigchld-ignored",
            "cp-linux-sigchld-ignored", "loop-timeout"}
        self.assertEqual(want, {case.id for case in self.cases.values() if case.params.get("ready")})
        self.assertNotIn("timeout", self.cases["rc-posix-sigchld-ignored-rust-rust"].params)
        with mock.patch.object(checker, "LINUX", False), mock.patch.object(checker, "MAC", True):
            mac = [case for case in [*checker.cli_cases(), *checker.rc_cases()] if case.mac_skip is None]
        self.assertEqual({case_id for content in ReadyRunTests.CONTENTS for case_id in combos(f"rc-posix-{content}")},
                         {case.id for case in mac if case.params.get("ready")})
        # 時間切れを段の値に替える所があるのは、用意を確かめるケースだけ。
        for case in [*self.cases.values(), *mac]:
            if case.kind == "cli":
                self.assertEqual(bool(case.params.get("ready")), checker.STAGE in case.params["args"], case.id)

    def test_ready_before_the_timeout_is_compared_and_early_end_fails(self):
        case_id = "rc-posix-timeout-term-rust-rust"
        # 用意が済んだ回は、結果がどうでも流し直しにしない(今までどおり比べる)。
        self.assertIsNone(self.judge(case_id, self.error("ほかの誤り"), ready=101.49, state=True))
        # 起動から終わりまでは、時間切れ 1.5 秒 + grace 1.5 秒以上。早すぎれば、用意が済んだかによらず不合格。
        for ready in (None, 100.5, 101.6):
            with self.subTest(ready=ready), self.assertRaisesRegex(checker.Failure, "早すぎる終わり"):
                self.judge(case_id, self.timed_out(), ended=102.99, ready=ready)
        # Linux の方式は grace を足さない。
        linux = "rc-linux-timeout-term-rust-rust"
        self.assertIsNone(self.judge(linux, self.timed_out("linux", -15), ended=101.51, ready=100.5, state=True))
        with self.assertRaisesRegex(checker.Failure, "早すぎる終わり"):
            self.judge(linux, self.timed_out("linux", -15), ended=101.49, ready=100.5, state=True)

    def test_late_or_missing_mark_is_run_again_only_with_a_known_form(self):
        term, linux = "rc-posix-timeout-term-rust-rust", "rc-linux-timeout-term-rust-rust"
        for case_id, obs in ((term, self.timed_out()), (linux, self.timed_out("linux", -9)),
                             (linux, self.timed_out("linux", -15))):
            for ready, word in ((None, "用意 印なし"), (101.5, "用意 1.50 秒")):
                with self.subTest(case_id=case_id, ready=ready):
                    line = self.judge(case_id, obs, ready=ready, state=ready is not None)
                    self.assertIn(word, line)
                    self.assertIn("時間切れの辞書", line)
        swapped = self.timed_out()
        swapped["result"]["result"].reverse()
        for name, case_id, obs in (
                ("ほかの誤りの文", term, self.error("anchor が終了通知の前に失われた")),
                ("timed_out が false", term, self.timed_out(timed_out={"bool": False})),
                ("clean が false", term, self.timed_out(clean={"bool": False})),
                ("POSIX の方式の -15", term, self.timed_out(code=-15)),
                ("回収の方法の違い", term, self.timed_out(recovery_method={"str": checker.hexs("linux-subreaper")})),
                ("出力がある", term, self.timed_out(stdout_sha256={"str": checker.hexs("0" * 64)})),
                ("鍵の並び", term, swapped),
                ("nonce の形", linux, self.timed_out("linux", nonce={"str": checker.hexs("A" * 64)})),
                ("親の終了値", term, dict(self.timed_out(), exit=1)),
                ("親の stderr", term, dict(self.timed_out(), parent_stderr=b"x")),
                ("固定期待どおりの結果を許さないケース", linux,
                 self.error("品質プロセスの回収を確認できない: Expecting value"))):
            with self.subTest(name=name), self.assertRaisesRegex(checker.Failure, "決まった形のどれでもない"):
                self.judge(case_id, obs)

    def test_eperm_is_accepted_only_on_mac_posix_without_state_and_mark(self):
        term, linux = "rc-posix-timeout-term-rust-rust", "rc-linux-timeout-term-rust-rust"
        eperm = self.error(checker.MAC_EPERM)
        self.assertIn("EPERM", self.judge(term, eperm, mac=True))
        for name, case_id, obs, options in (
                ("Linux", term, eperm, {}), ("state.json がある", term, eperm, {"mac": True, "state": True}),
                ("用意の印がある", term, eperm, {"mac": True, "ready": 102.0}),
                ("Linux の方式", linux, eperm, {"mac": True}),
                ("文の続き", term, self.error(checker.MAC_EPERM + "x"), {"mac": True}),
                ("型", term, self.error(checker.MAC_EPERM, "Interrupted"), {"mac": True})):
            with self.subTest(name=name), self.assertRaisesRegex(checker.Failure, "決まった形のどれでもない"):
                self.judge(case_id, obs, **options)

    def test_late_child_is_accepted_only_with_the_error_and_one_running_child_of_the_group(self):
        term, linux = "rc-posix-timeout-term-rust-rust", "rc-linux-timeout-term-rust-rust"
        error = self.error("プロセスグループの不在を確認できない")
        for ready in (None, 102.0):  # 残った子は動き続けるので、時間切れの後に用意の印を書くことがある
            self.assertIn(checker.LATE_CHILD_FORM, self.judge(term, error, late_child=True, ready=ready, state=ready is not None))
        # 用意が済んだ回は、流し直しにしない(今までどおり比べて、不合格になる)。
        self.assertIsNone(self.judge(term, error, late_child=True, ready=101.0, state=True))
        for name, case_id, obs, late in (
                ("子の確かめが無い", term, error, False), ("Linux の方式", linux, error, True),
                ("文の続き", term, self.error("プロセスグループの不在を確認できないx"), True),
                ("型", term, self.error("プロセスグループの不在を確認できない", "Interrupted"), True)):
            with self.subTest(name=name), self.assertRaisesRegex(checker.Failure, "決まった形のどれでもない"):
                self.judge(case_id, obs, late_child=late)
        done = subprocess.Popen(["true"])
        done.wait()
        gone, here = done.pid, os.getpid()
        with mock.patch.object(checker, "KILLPG_MISSES_NEW_CHILD", True):
            for state in ("S", "R", "I", "Ss+"):
                self.assertTrue(checker.is_late_child([(gone + 1, 1, gone, state)]), state)
            for name, found in (("0 件", []), ("2 件", [(gone + 1, 1, gone, "S"), (gone + 2, 1, gone, "S")]),
                                ("群の長が居る", [(gone + 1, 1, here, "S")]), ("自分が群の長", [(gone, 1, gone, "S")]),
                                ("割り込めない待ち", [(gone + 1, 1, gone, "U")]), ("Linux の D", [(gone + 1, 1, gone, "D")]),
                                ("止まっている", [(gone + 1, 1, gone, "T")]), ("終わりかけ", [(gone + 1, 1, gone, "SE")])):
                self.assertFalse(checker.is_late_child(found), name)
        with mock.patch.object(checker, "KILLPG_MISSES_NEW_CHILD", False):
            self.assertFalse(checker.is_late_child([(gone + 1, 1, gone, "S")]))

    def test_other_leftovers_of_a_late_round_fail_with_their_state(self):
        # 結果が時間切れの辞書なのに子が残った回は、その子が KILL の届かなかった子に見えても不合格にする。
        case = checker.at_stage(mock.Mock(stages={}), self.cases["rc-posix-timeout-term-rust-rust"], "key")
        ctx, run = mock.Mock(token="t"), mock.Mock(begun=100.0, ended=103.1)
        found = [(5, 1, 4, "S")]
        with mock.patch.object(checker, "survivors", return_value=found), mock.patch.object(checker, "sweep", return_value=1), \
                mock.patch.object(checker, "is_late_child", return_value=True), \
                mock.patch.object(checker, "read_state", return_value=None):
            with self.assertRaisesRegex(checker.Failure, "残ったプロセスが 1 件ある.*pid 5・親 1・群 4・状態 S"):
                checker.check_ready(ctx, case, run, base_for("late"), self.timed_out(), "rust×rust")
            with self.assertRaisesRegex(checker.NotReady, "KILL の途中で生まれた子"):
                checker.check_ready(ctx, case, run, base_for("late"),
                                    self.error("プロセスグループの不在を確認できない"), "rust×rust")

    def test_forms_of_the_monitor_and_of_the_fixed_results(self):
        def cli(code, record, stderr=b""):
            return {"exit": code, "stdout": b"", "stderr": stderr, "record": record}
        ls = b'{"clean": true, "nonce": "n", "returncode": -15, "signal": 0, "timed_out": true}\n'
        cp = b'{"clean": true, "returncode": -9, "timed_out": true, "signal": 0, "nonce": "n"}\n'
        self.assertIn("時間切れの記録", self.judge("ls-timeout-term", cli(0, ls)))
        self.assertIn("時間切れの記録", self.judge("cp-linux-sigchld-ignored", cli(0, cp)))
        self.assertIn("固定期待どおり", self.judge("ls-sigchld-ignored", cli(1, b"", b"KeyError: 5\n")))
        for name, case_id, obs in (("終了値", "ls-timeout-term", cli(1, ls)), ("記録が無い", "ls-timeout-term", cli(0, None)),
                                   ("鍵の並び", "ls-timeout-term", cli(0, cp)),
                                   ("stderr", "ls-timeout-term", cli(0, ls, b"x")),
                                   ("固定期待と違う終了値", "ls-sigchld-ignored", cli(97, b"", b"x"))):
            with self.subTest(name=name), self.assertRaisesRegex(checker.Failure, "決まった形のどれでもない"):
                self.judge(case_id, obs)
        # 監督を止めるケースは、止めた時刻も時間切れより前でなければ流し直す。
        stopped = "rc-linux-supervisor-stopped-rust-rust"
        fixed = self.error("監督の終了を期限内に確認できない")
        self.assertIsNone(self.judge(stopped, fixed, ready=100.2, stopped=100.3, state=True))
        for at, word in ((None, "監督を止めるまで 印なし"), (101.6, "監督を止めるまで 1.60 秒")):
            self.assertIn(word, self.judge(stopped, fixed, ready=100.2, stopped=at, state=True))
        self.assertIn("時間切れの辞書", self.judge(stopped, self.timed_out("linux", -15), ready=100.2, state=True))
        with self.assertRaisesRegex(checker.Failure, "決まった形のどれでもない"):
            self.judge(stopped, dict(fixed, exit=1), ready=100.2, state=True)

    def test_mark_file_must_be_16_bytes(self):
        folder = base_for("mark")
        path = Path(folder, "ready")
        self.assertIsNone(checker.mark_time(folder, "ready"))
        for size in (0, 8, 15, 17, 32):
            path.write_bytes(b"\1" * size)
            self.assertIsNone(checker.mark_time(folder, "ready"), size)
        path.write_bytes(checker.struct.pack("=qq", 7, 500000000))
        self.assertEqual(7.5, checker.mark_time(folder, "ready"))

    def test_a_late_term_is_rerun_only_when_the_delay_was_measured(self):
        params = {"stage": "1.5", "grace": {"float": "1.5"}}

        def judge(term, ended):
            return checker.check_grace(params, 0.75, [100 + term], 100.0, 100 + ended, "x")
        self.assertIsNone(judge(1.6, 3.1))
        self.assertIsNone(judge(2.2, 3.1))
        with self.assertRaisesRegex(checker.NotReady, "受け取りまで 1.00 秒"):
            judge(2.5, 3.1)
        # 受け取りが遅れていないのに早く終わった回(監督が待たない誤り)は、流し直さない。
        with self.assertRaisesRegex(checker.Failure, "下限 0.75 秒より短い"):
            judge(1.6, 2.0)
        with self.assertRaisesRegex(checker.Failure, "TERM を受けていない"):
            checker.check_grace(params, 0.75, [], 100.0, 104.0, "x")

    def test_longer_timeout_reruns_the_base_and_is_kept_for_the_next_pair(self):
        folder = base_for("stages")
        ctx = checker.Ctx(rust="rust", rust_head=["rust"], python=PYTHON, stdlib="/stdlib", temp=folder, probe="probe",
                          locale="C.UTF-8", token=f"r4qmark-stages-{os.getpid()}")
        calls = []
        late = {("legacy", "rust", "1.5")}

        def side(ctx, case, parent, monitor, case_dir, token, relax):
            stage = case.params["stage"]
            self.assertEqual({"float": stage}, case.params["timeout"])
            calls.append((parent, monitor, stage))
            relax.add("pid")
            if (parent, monitor, stage) in late:
                raise checker.NotReady(f"{parent}×{monitor}")
            return {"exit": 0, "result": {"result": [[{"str": checker.hexs("returncode")}, {"int": "-9"}]]}}
        cases = [self.cases[case_id] for case_id in combos("rc-posix-timeout-grace0")]
        text = io.StringIO()
        with mock.patch.object(checker, "rc_side", side), contextlib.redirect_stdout(text):
            counts = []
            for case in cases:
                relax = checker.Relax()
                checker.case_rc(ctx, case, relax)
                counts.append(relax.counts)
        self.assertEqual([("legacy", "legacy", "1.5"), ("legacy", "rust", "1.5"), ("legacy", "legacy", "6.5"),
                          ("legacy", "rust", "6.5"), ("rust", "legacy", "6.5"), ("rust", "rust", "6.5")], calls)
        # 捨てた回の緩めた欄は数えない(2 つ目の組は、流し直した基準と自分の 2 回だけ)。
        self.assertEqual([{"pid": 1}, {"pid": 2}, {"pid": 1}, {"pid": 1}], counts)
        self.assertEqual(1, ctx.retries)
        self.assertEqual(1, text.getvalue().count("流し直し("))
        # ケースそのものは変えない(写しに段の値を入れる)。
        self.assertNotIn("stage", cases[0].params)


class CaseListTests(unittest.TestCase):
    """ケースの欠落・重複・0 件・skip と、固定の一覧。"""

    @staticmethod
    def ids():
        return [item["id"] for item in json.loads(checker.INJECTED.read_text(encoding="utf-8"))["cases"]]

    def build(self, linux, mac):
        with mock.patch.object(checker, "LINUX", linux), mock.patch.object(checker, "MAC", mac):
            return checker.all_cases(self.ids())

    def test_fixed_lists_match_both_platforms(self):
        for name, linux, mac in (("linux", True, False), ("macos", False, True)):
            cases = self.build(linux, mac)
            checker.check_case_list(cases, name)
            self.assertIn("pre-strerror", [case.id for case in cases])
            for fixed in checker.FIXED_INJECTED:
                self.assertIn(fixed, [case.id for case in cases])
        mac = self.build(False, True)
        skipped = sorted(case.id for case in mac if case.mac_skip == checker.SKIP_MAC_LS)
        self.assertEqual(sorted(checker.MAC_SKIPPED_LS), skipped)
        self.assertIn("ls-mac-setup", [case.id for case in mac])
        self.assertNotIn("ls-basic-exit3", [case.id for case in mac if case.mac_skip is None])
        linux = [case.id for case in self.build(True, False)]
        for required in ("ls-basic-exit3", "rc-linux-exit3-rust-rust", "rc-posix-sigchld-ignored-legacy-rust",
                         "rc-posix-anchor-killed-after-notice-rust-rust", "rc-posix-anchor-killed-before-notice-rust-rust",
                         "rc-linux-supervisor-stopped-rust-rust", "rc-posix-fake-notice-error-stop-group-fails-rust-fake"):
            self.assertIn(required, linux)

    def test_missing_extra_and_duplicate_cases_fail(self):
        cases = self.build(LINUX, MAC)
        with self.assertRaises(checker.Failure):
            checker.check_case_list(cases[:-1])
        with self.assertRaises(checker.Failure):
            checker.check_case_list([*cases, cases[-1]])
        original = checker.rc_cases
        with mock.patch.object(checker, "rc_cases", lambda: [*original(), original()[0]]):
            with self.assertRaisesRegex(checker.Failure, "ID が重なる"):
                checker.all_cases(self.ids())
        with mock.patch.object(checker, "MAC_SKIPPED_LS", checker.MAC_SKIPPED_LS[:-1]):
            with self.assertRaisesRegex(checker.Failure, "固定の一覧と違う"):
                checker.all_cases(self.ids())

    def test_final_status_refuses_missing_zero_duplicate_and_skip(self):
        ok = checker.Outcome("合格")
        self.assertEqual(0, checker.final_status({"a": ok}, ["a"]))
        self.assertEqual(1, checker.final_status({}, []))
        self.assertEqual(1, checker.final_status({"a": ok}, ["a", "b"]))
        self.assertEqual(1, checker.final_status({"a": ok}, ["a", "a"]))
        self.assertEqual(1, checker.final_status({"a": ok, "b": checker.Outcome("不合格", "x")}, ["a", "b"]))
        skip = checker.classify_skip(checker.SKIP_MAC_LS, mac=False)
        self.assertEqual("不合格", skip.status)
        self.assertEqual(1, checker.final_status({"a": ok, "b": skip}, ["a", "b"], mac=False))
        mac_skip = checker.classify_skip(checker.SKIP_MAC_LS, mac=True)
        self.assertEqual("未実施", mac_skip.status)
        self.assertEqual(0, checker.final_status({"a": ok, "b": mac_skip}, ["a", "b"], mac=True))
        self.assertEqual(1, checker.final_status({"b": mac_skip}, ["b"], mac=True))
        self.assertEqual("不合格", checker.classify_skip("ほかの理由", mac=True).status)
        self.assertEqual(1, checker.final_status({"a": ok, "b": checker.Outcome("未実施", "ほかの理由")}, ["a", "b"],
                                                 mac=True))


class RelaxRuleTests(unittest.TestCase):
    """緩め方の誤り(一覧に無い欄・規則と違う緩め方)を不合格にする。"""

    def test_names_outside_the_closed_list_fail(self):
        relax = checker.Relax()
        relax.add("nonce", 2)
        with self.assertRaisesRegex(checker.Failure, "閉じた一覧に無い欄"):
            relax.add("呼出履歴")
        self.assertEqual({"nonce": 2}, relax.counts)
        self.assertEqual(11, len(checker.RELAXED))
        # 06:58 の決定の範囲で足した欄(POSIX の方式の grace=0 の TERM の数)は、この名前で数える。
        relax.add("POSIX の grace=0 の TERM の数")
        self.assertEqual({"nonce": 2, "POSIX の grace=0 の TERM の数": 1}, relax.counts)

    def test_nonce_must_be_64_lowercase_hex(self):
        checker.check_nonce("0" * 64, "x")
        for value in ("0" * 63, "0" * 65, "A" * 64, "g" * 64, None, 1):
            with self.subTest(value=value), self.assertRaises(checker.Failure):
                checker.check_nonce(value, "x")

    def test_fixed_names_change_only_frame_paths(self):
        ctx = mock.Mock(stdlib="/py/lib/python3.10")
        legacy = os.fsencode(str(checker.LS_SCRIPT))
        trace = b'  File "' + legacy + b'", line 50, in main\n    x\n'
        relax = checker.Relax()
        self.assertEqual(b'  File "loop-supervisor.py", line 50, in main\n    x\n',
                         checker.fixed_names(ctx, trace, relax))
        self.assertEqual({"固定名": 1}, relax.counts)
        # 呼出履歴の全部は緩めない: 行番号や文の違いは残る。
        other = b'  File "loop-supervisor.py", line 51, in main\n    x\n'
        self.assertNotEqual(checker.fixed_names(ctx, trace, checker.Relax()), other)
        # File の行の外にあるパス(利用者が渡したパスを含む文)は、固定名にしない。
        message = b"[Errno 2] No such file or directory: '" + legacy + b"'\n"
        self.assertEqual(message, checker.fixed_names(ctx, message, checker.Relax()))
        stdlib = b'  File "/py/lib/python3.10/argparse.py", line 2577, in _print_message\n'
        self.assertEqual(b'  File "argparse.py", line 2577, in _print_message\n',
                         checker.fixed_names(ctx, stdlib, checker.Relax()))

    def test_keyerror_pid_must_equal_the_recorded_pid(self):
        observed = {side: {"stderr": b"Traceback\nKeyError: 1234\n", "state_pid": 1234} for side in ("legacy", "rust")}
        with mock.patch.object(checker, "LINUX", True):
            checker.keyerror_pid(None, None, observed, checker.Relax())
            self.assertEqual(b"Traceback\nKeyError: @PID@\n", observed["legacy"]["stderr"])
            wrong = {side: {"stderr": b"KeyError: 1235\n", "state_pid": 1234} for side in ("legacy", "rust")}
            with self.assertRaisesRegex(checker.Failure, "KeyError の pid"):
                checker.keyerror_pid(None, None, wrong, checker.Relax())

    def test_thread_value_format_is_checked(self):
        good = b"Fatal Python error: x\nCurrent thread 0x00007f0123 (most recent call first):\n"
        relax = checker.Relax()
        self.assertIn(b"0x@THREAD@", checker.mask_thread(good, relax))
        for bad in (good + good, b"Current thread 12 (most recent call first):\n"):
            with self.subTest(bad=bad), self.assertRaises(checker.Failure):
                checker.mask_thread(bad, checker.Relax())

    def test_timeout_text_head_only(self):
        ctx = mock.Mock(python="/py/bin/python3.10", rust_head=["/r/rust"])
        legacy = "Command '['/py/bin/python3.10', '-B', '" + str(checker.CP_SCRIPT) + "', '--linux']' timed out after 2 seconds"
        rust = "Command '['/r/rust', '--r4q-check-process', '--linux']' timed out after 2 seconds"
        fixed = "Command '['python3', '-B', 'check-process.py', '--linux']' timed out after 2 seconds"
        relax = checker.Relax()
        self.assertEqual(fixed, checker.normalize_timeout_text(ctx, legacy, relax, "legacy"))
        self.assertEqual(fixed, checker.normalize_timeout_text(ctx, rust, relax, "rust"))
        self.assertEqual({"監督の argv の頭": 2}, relax.counts)
        # その回の監督でない頭は戻さない(取り違えた頭は、比べると違いとして残る)。
        self.assertEqual(rust, checker.normalize_timeout_text(ctx, rust, checker.Relax(), "legacy"))
        self.assertEqual(legacy, checker.normalize_timeout_text(ctx, legacy, checker.Relax(), "rust"))
        other = "回収結果の照合に失敗: " + "['/py/bin/python3.10', '-B'"
        self.assertEqual(other, checker.normalize_timeout_text(ctx, other, checker.Relax(), "legacy"))

    def test_monitor_argv_head_must_be_the_one_of_this_run(self):
        ctx = mock.Mock(python="/py/bin/python3.10", legacy_exec="/py/bin/python3.10", rust_head=["/r/rust"])
        legacy = ["/py/bin/python3.10", "-B", str(checker.LS_SCRIPT), "--nonce", "n"]
        rust = ["/r/rust", "--r4q-loop-supervisor", "--nonce", "n"]
        fixed = ["python3", "-B", "loop-supervisor.py", "--nonce", "n"]
        self.assertEqual(fixed, checker.monitor_argv_fixed(ctx, "ls", "legacy", legacy, checker.Relax()))
        self.assertEqual(fixed, checker.monitor_argv_fixed(ctx, "ls", "rust", rust, checker.Relax()))
        for monitor, argv in (("legacy", rust), ("rust", legacy)):
            with self.subTest(monitor=monitor), self.assertRaisesRegex(checker.Failure, "この回の監督"):
                checker.monitor_argv_fixed(ctx, "ls", monitor, argv, checker.Relax())

    def test_framework_python_head_is_the_one_checked_value(self):
        # Mac の framework 版の Python: 品質コマンドが読む 1 つ目は、比較の前に確かめた Python.app の中の実行物
        # (ctx.legacy_exec)の 1 つの値だけを受ける。起動に渡した bin のパスもほかの値も、旧版の頭として受けない。
        app = "/f/Versions/3.10/Resources/Python.app/Contents/MacOS/Python"
        ctx = mock.Mock(python="/f/Versions/3.10/bin/python3", legacy_exec=app,
                        rust_head=["/f/Versions/3.10/bin/python3", "-B", "/r/rust"])
        seen = [app, "-B", str(checker.CP_SCRIPT), "--anchor-fd", "4"]
        fixed = ["python3", "-B", "check-process.py", "--anchor-fd", "4"]
        relax = checker.Relax()
        self.assertEqual(fixed, checker.monitor_argv_fixed(ctx, "cp", "legacy", seen, relax))
        self.assertEqual({"監督の argv の頭": 1}, relax.counts)
        # 自己検査の偽の Rust(#! の行で旧版の Python を使う)の頭も、同じ 1 つの値へ替わる。
        rust = [app, "-B", "/r/rust", "--r4q-check-process", "--anchor-fd", "4"]
        self.assertEqual(fixed, checker.monitor_argv_fixed(ctx, "cp", "rust", rust, checker.Relax()))
        for other in ("/f/Versions/3.10/bin/python3", "/f/Versions/3.10/bin/python3.10",
                      "/g/Versions/3.10/Resources/Python.app/Contents/MacOS/Python"):
            with self.subTest(other=other), self.assertRaisesRegex(checker.Failure, "この回の監督"):
                checker.monitor_argv_fixed(ctx, "cp", "legacy", [other, *seen[1:]], checker.Relax())
        # 旧版の親の TimeoutExpired の文の頭は、親が起動に渡した sys.executable のまま(替えない)。
        text = ("Command '['/f/Versions/3.10/bin/python3', '-B', '" + str(checker.CP_SCRIPT)
                + "', '--linux']' timed out after 2 seconds")
        self.assertEqual("Command '['python3', '-B', 'check-process.py', '--linux']' timed out after 2 seconds",
                         checker.normalize_timeout_text(ctx, text, checker.Relax(), "legacy"))

    def test_sigint_rule_compares_signal_last_line_and_output_before(self):
        def obs(exit_code, err):
            return {"exit": exit_code, "stderr": err}
        good = b"before\nTraceback (most recent call last):\n  File x\nKeyboardInterrupt\n"
        observed = {"legacy": obs(-2, good), "rust": obs(-2, good.replace(b"File x", b"File y"))}
        checker.sigint_stable(None, None, observed, checker.Relax())
        self.assertEqual(observed["legacy"], observed["rust"])
        for bad in ({"legacy": obs(1, good), "rust": obs(-2, good)},
                    {"legacy": obs(-2, good + b"x"), "rust": obs(-2, good)}):
            with self.subTest(bad=bad), self.assertRaises(checker.Failure):
                checker.sigint_stable(None, None, bad, checker.Relax())
        # それまでの出力が違えば、伏せた後も違う。
        observed = {"legacy": obs(-2, b"a\n" + good), "rust": obs(-2, b"b\n" + good)}
        checker.sigint_stable(None, None, observed, checker.Relax())
        self.assertNotEqual(observed["legacy"], observed["rust"])

    def test_term_count_rule(self):
        with self.assertRaises(checker.Failure):
            checker.check_terms("many", [1.0], checker.Relax(), "rust")
        relax = checker.Relax()
        self.assertEqual("2 回以上", checker.check_terms("many", [1.0, 2.0], relax, "rust"))
        self.assertEqual({"TERM の回数": 1}, relax.counts)
        self.assertEqual(0, checker.check_terms("exact", [], checker.Relax(), "rust"))
        for times in ([], [1.0]):
            relax = checker.Relax()
            self.assertEqual("0 か 1", checker.check_terms("zero-or-one", times, relax, "rust"))
            self.assertEqual({"POSIX の grace=0 の TERM の数": 1}, relax.counts)
        with self.assertRaisesRegex(checker.Failure, "0 か 1 でない"):
            checker.check_terms("zero-or-one", [1.0, 2.0], checker.Relax(), "rust")


class EnvironmentAndPythonTests(unittest.TestCase):
    """基準でない Python・外すべき変数の残り・strerror の表の確かめ。"""

    def report(self, **changes):
        report = {"implementation": "CPython", "version": "3.10.11", "executable": "/py", "stdlib": "/py/lib",
                  "sha256": dict(checker.build.R4Q_STDLIB_SHA256),
                  "pidfd": {"os.pidfd_open": True, "signal.pidfd_send_signal": True}, "pidfd_call": "成功",
                  "strerror": {}}
        report.update(changes)
        return report

    def test_python_that_is_not_the_reference_fails(self):
        with mock.patch.object(checker.build, "r4q_python_report", return_value=self.report()):
            checker.check_python("/py")
        stdlib = dict(checker.build.R4Q_STDLIB_SHA256, **{"subprocess.py": "0" * 64})
        for changes in ({"version": "3.10.12"}, {"implementation": "PyPy"}, {"sha256": stdlib},
                        {"pidfd_call": "PermissionError"}):
            with self.subTest(changes=changes), \
                    mock.patch.object(checker.build, "r4q_python_report", return_value=self.report(**changes)), \
                    mock.patch.object(checker, "LINUX", True), self.assertRaisesRegex(checker.Failure, "基準でない"):
                checker.check_python("/py")
        with self.assertRaises(checker.Failure):
            checker.check_python("python3.10")
        with self.assertRaises(checker.Failure):
            checker.check_python("/bin/false")

    def test_legacy_exec_is_one_checked_value(self):
        # 旧版の Python の実行物は、framework 版なら Python.app の中の実行物、ほかは R4Q_PYTHON そのもの。
        # 読んだ値・argv の残り・sys.executable・確かめの終了値が違えば、比較の前に失敗にする。
        rest = ["-B", "-c", "code", "/p", "state"]
        linux = {"returncode": 0, "executable": "/py/bin/python3.10", "framework": "", "base_prefix": "/py",
                 "platform": "linux"}
        self.assertEqual("/py/bin/python3.10",
                         checker.check_legacy_exec("/py/bin/python3.10", linux, ["/py/bin/python3.10", *rest], rest))
        prefix = Path(temp(), "framework", "Versions", "3.10")
        app = prefix / "Resources" / "Python.app" / "Contents" / "MacOS" / "Python"
        app.parent.mkdir(parents=True)
        app.write_bytes(b"")
        python = str(prefix / "bin" / "python3")
        mac = dict(linux, executable=python, framework="Python", base_prefix=str(prefix), platform="darwin")
        os.chmod(app, 0o644)
        with self.assertRaisesRegex(checker.Failure, "実行できない"):
            checker.check_legacy_exec(python, mac, [str(app), *rest], rest)
        os.chmod(app, 0o755)
        self.assertEqual(str(app), checker.check_legacy_exec(python, mac, [str(app), *rest], rest))
        for given, report, seen, word in (
                (python, mac, [python, *rest], "決まった値と違う"),
                ("/py/bin/python3.10", linux, [str(app), *rest], "決まった値と違う"),
                (python, dict(mac, platform="linux"), [str(app), *rest], "決まった値と違う"),
                (python, mac, [str(app), "-B", "-c", "other", "/p", "state"], "2 つ目から後"),
                (python, dict(mac, executable=str(app)), [str(app), *rest], "sys.executable"),
                (python, dict(mac, returncode=1), [str(app), *rest], "失敗した"),
                (python, mac, None, "null")):
            with self.subTest(word=word, seen=seen), self.assertRaisesRegex(checker.Failure, word):
                checker.check_legacy_exec(given, report, seen, rest)
        # この機械の実物: 比較の前の確かめと同じ値になる(Mac の framework 版では Python.app の中の実行物)。
        ctx = open_ctx(make_fake("same"))
        try:
            value, report = checker.find_legacy_exec(ctx)
            self.assertEqual(ctx.legacy_exec, value)
            self.assertEqual(checker.framework_exec(report) or PYTHON, value)
            self.assertEqual(0, checker.sweep(ctx.token))
        finally:
            checker.close_context(ctx)

    def test_out_of_scope_variable_seen_by_the_command_fails(self):
        state = {"pid": 5, "ppid": 4, "pgid": 5, "sid": 5, "cwd": "2f", "fds": [0, 1, 2], "stdin": None,
                 "blocked": [], "ignored": [], "caught": [], "parent_sigblk": None, "parent_sigign": None,
                 "parent_argv": None, "env": [b"PATH=/bin".hex(), b"PYTHONPATH=/x".hex()]}
        ctx = mock.Mock()
        with self.assertRaisesRegex(checker.Failure, "前提の外の変数.*PYTHONPATH"):
            checker.state_view(ctx, state, 4, checker.Relax(), "cp", checker.allowed_env_names(["PATH"]), "rust", "rust")
        state["env"] = [b"PATH=/bin".hex(), b"LC_CTYPE=C.UTF-8".hex()]
        ctx = mock.Mock(python="/py/bin/python3.10", rust_head=["/r/rust"])
        state["parent_argv"] = [item.encode().hex() for item in ("/r/rust", "--r4q-check-process", "--nonce", "n")]
        view, _ = checker.state_view(ctx, state, 4, checker.Relax(), "cp", checker.allowed_env_names(["PATH"]), "rust",
                                     "rust")
        self.assertEqual(2, len(view["env"]))
        self.assertEqual(["python3", "-B", "check-process.py", "--nonce", "n"], view["monitor_argv"])

    def test_unreadable_monitor_argv_fails_even_when_both_sides_are_null(self):
        state = {"pid": 5, "ppid": 4, "pgid": 5, "sid": 5, "cwd": "2f", "fds": [0, 1, 2], "stdin": None,
                 "blocked": [], "ignored": [], "caught": [], "parent_sigblk": None, "parent_sigign": None,
                 "parent_argv": None, "env": []}
        with self.assertRaisesRegex(checker.Failure, "監督の argv を読めない"):
            checker.state_view(mock.Mock(), state, 4, checker.Relax(), "cp", set(), "rust", "rust",
                               case_id="probe-posix-basic-rust-rust")
        # 親が先に消えるケースの固定の一覧(いまは空)は、どれも必須のケースの ID。
        ids = [case.id for case in checker.all_cases(CaseListTests.ids())]
        for case_id in checker.PARENT_GONE_IDS:
            self.assertIn(case_id, ids)

    def test_probe_that_returns_a_null_argv_fails_a_real_case(self):
        # probe が親の argv を null で返す代わり(読めない Mac の KERN_PROCARGS2 の代わり)を、比較器が不合格にする。
        source = checker.PROBE_SOURCE.read_text(encoding="utf-8")
        old = "    *len = 0;\n#ifdef __linux__\n    char path[64];"
        self.assertEqual(1, source.count(old))
        broken = Path(temp(), "r4q_probe_null_argv.c")
        broken.write_text(source.replace(old, "    *len = 0;\n    if (ppid > 0) return NULL;\n#ifdef __linux__\n"
                                              "    char path[64];"), encoding="utf-8")
        # 比較の前の旧版の Python の実行物の確かめも、null を受けずに止まる。
        with mock.patch.object(checker, "PROBE_SOURCE", broken), \
                self.assertRaisesRegex(checker.Failure, "parent_argv が null"):
            open_ctx(make_fake("same"))
        # 確かめの後に null を返す probe へ替えると、実プロセスのケースが不合格になる。
        ctx = open_ctx(make_fake("same"))
        try:
            folder = os.path.join(temp(), "null-argv-probe")
            os.makedirs(folder)
            with mock.patch.object(checker, "PROBE_SOURCE", broken):
                ctx.probe = checker.build_probe(folder)
            case = next(case for case in checker.cli_cases() if case.id == "cp-anchor-probe")
            with self.assertRaisesRegex(checker.Failure, "監督の argv を読めない"):
                checker.run_case(ctx, case)
        finally:
            checker.close_context(ctx)

    def test_out_of_scope_variable_reaching_a_real_child_fails(self):
        original = checker.child_env

        def leaky(ctx, extra=None):
            env = original(ctx, extra)
            env["PYTHONPATH"] = os.path.join(temp(), "no-such-path")
            return env
        rust = make_fake("same")
        with mock.patch.object(checker, "child_env", leaky):
            ctx = open_ctx(rust)
            try:
                case = next(case for case in checker.cli_cases() if case.id == "cp-anchor-probe")
                with self.assertRaisesRegex(checker.Failure, "前提の外の変数"):
                    checker.run_case(ctx, case)
            finally:
                checker.close_context(ctx)

    def test_strerror_tables(self):
        numbers = range(0, checker.STRERROR_LAST + 1)
        linux = {str(n): ("Success" if n == 0 else f"Unknown error {n}" if n > 133 else f"e{n}") for n in numbers}
        checker.check_strerror(dict(linux), dict(linux), mac=False)
        changed = dict(linux, **{"5": "x"})
        with self.assertRaisesRegex(checker.Failure, "違う番号"):
            checker.check_strerror(changed, linux, mac=False)
        longer = dict(linux, **{"140": "e140"})
        with self.assertRaisesRegex(checker.Failure, "Unknown error でない"):
            checker.check_strerror(longer, longer, mac=False)
        mac = {str(n): ("Undefined error: 0" if n == 0 else f"Unknown error: {n}" if n > 107 else f"m{n}")
               for n in numbers}
        checker.check_strerror(dict(mac), dict(mac), mac=True)
        shorter = dict(mac, **{"107": "Unknown error: 107"})
        with self.assertRaisesRegex(checker.Failure, "表が実際より長い"):
            checker.check_strerror(shorter, shorter, mac=True)
        with self.assertRaisesRegex(checker.Failure, "0〜1024"):
            checker.check_strerror({k: v for k, v in mac.items() if k != "0"}, mac, mac=True)

    def test_mac_sdk_elast_above_the_table_and_missing_xcrun_fail(self):
        ours = {str(n): f"Unknown error: {n}" if n > 107 else f"m{n}" for n in range(0, checker.STRERROR_LAST + 1)}
        ctx = mock.Mock()
        runtime = {"ProductVersion": "15.7.9", "BuildVersion": "24G830"}
        with mock.patch.object(checker, "MAC", True), mock.patch.object(checker, "LINUX", False), \
                mock.patch.object(checker, "run_strerror", return_value=(ours, dict(ours))), \
                mock.patch.object(checker, "mac_runtime_version", return_value=runtime):
            with mock.patch.object(checker, "mac_elast_from_sdk", return_value=(106, "15.5", "/sdk")):
                checker.case_strerror(ctx, None, checker.Relax())
            with mock.patch.object(checker, "mac_elast_from_sdk", return_value=(108, "26.0", "/sdk")):
                with self.assertRaisesRegex(checker.Failure, "表が足りない"):
                    checker.case_strerror(ctx, None, checker.Relax())
            with mock.patch.object(checker.subprocess, "run", side_effect=FileNotFoundError(2, "xcrun")):
                with self.assertRaisesRegex(checker.Failure, "xcrun を使えない"):
                    checker.case_strerror(ctx, None, checker.Relax())


def open_ctx(rust):
    python = PYTHON
    report = checker.check_python(python)
    return checker.open_context(os.path.realpath(rust), python, report, checker.LOCALE_OF[checker.platform_name()],
                                base_for("ctx"))


def writer_obs(result, **changes):
    """群の外の書き手のケースの 1 つの組の観測(rc_side の形。結果のほかは決まった値)。"""
    obs = {"exit": 0, "parent_stderr": b"", "result": result, "modes": {"recovery.json": None, "stdout": 0o644,
                                                                      "stderr": 0o644},
           "stdout": "@WRITER@", "stderr": b"", "leftover": 1}
    obs.update(changes)
    return obs


def writer_dict(**values):
    """群の外の書き手のケースの辞書の結果(既定は旧版の決まった辞書。values で欄の値を替え、None なら鍵を外す)。"""
    pairs = []
    for key, value in checker.writer_dict():
        name = bytes.fromhex(key["str"]).decode()
        if name in values:
            if values[name] is None:
                continue
            value = values[name]
        pairs.append([key, value])
    return {"result": pairs}


def writer_streams(size="12", tail=b"wwww", sha="0" * 64):
    """群の外の書き手のケースの辞書の stdout_* の欄(伏せる前。check_streams に渡す形)。"""
    return [[{"str": checker.hexs("stdout_sha256")}, {"str": checker.hexs(sha)}],
            [{"str": checker.hexs("stdout_bytes")}, {"int": size}],
            [{"str": checker.hexs("stdout_tail")}, {"bytes": tail.hex()}]]


WRITER_ERROR_RESULT = {"error": {"type": "RecoveryError", "message": "停止後の品質出力が短くなった"}}


class OutsideWriterTests(unittest.TestCase):
    """群の外の書き手のケース(06:58。順序を決めない流し方): 組ごとに、条件を満たす辞書か旧版の出しうる誤りの
    どちらでもよく、組どうしで形の一致は求めない。形のほかの欄と、同じ形どうしの全部は比べる(PR #552 の 2 回目の
    PR 用の CI で、基準だけが誤りになって落ちた形)。"""

    def test_dict_or_error_either_passes(self):
        error, ok = writer_obs(dict(WRITER_ERROR_RESULT)), writer_obs(writer_dict())
        self.assertEqual("誤り", checker.writer_kind(error["result"], "legacy×legacy"))
        self.assertEqual("辞書", checker.writer_kind(ok["result"], "rust×rust"))
        # 基準の固定期待は、どちらの形でもよい。
        self.assertIsNone(checker.writer_expect(error))
        self.assertIsNone(checker.writer_expect(ok))
        # 基準が誤りで、ほかの組が辞書(とその逆)は合格。形を外したことを緩めた欄として数える。
        for left, right in ((error, ok), (ok, error)):
            relax = checker.Relax()
            checker.compare_values(*checker.writer_pair(left, right, relax))
            self.assertEqual({"群の外の書き手": 1}, relax.counts)
        # 同じ形どうしは全部を比べる(外す欄は無い)。
        for same in (error, ok):
            relax = checker.Relax()
            checker.compare_values(*checker.writer_pair(same, writer_obs(same["result"]), relax))
            self.assertEqual({}, relax.counts)

    def test_wrong_error_or_short_bytes_fails(self):
        for error in ({"type": "RecoveryError", "message": "回収結果の照合に失敗"},
                      {"type": "OSError", "message": "停止後の品質出力が短くなった"}):
            with self.subTest(error=error), self.assertRaisesRegex(checker.Failure, "旧版の出しうる文でない"):
                checker.writer_kind({"error": error}, "rust×rust")
            with self.subTest(expect=error):
                self.assertIsNotNone(checker.writer_expect(writer_obs({"error": error})))
        self.assertIsNotNone(checker.writer_expect(writer_obs(writer_dict(returncode={"int": "1"}))))
        # 辞書の stdout_bytes が、始めの印の時点で書いた長さ(10)より短ければ不合格。
        params = {"outside_writer": 10, "keep": 4}
        files = {"stdout": b"o" * 10 + b"w" * 30}
        for size, fails in (("9", True), ("10", False), ("34", False)):
            result = writer_streams(size=size)
            with self.subTest(size=size):
                if fails:
                    with self.assertRaisesRegex(checker.Failure, "始めの長さより短い"):
                        checker.check_streams(None, params, result, files, False, checker.Relax(), "rust×rust")
                else:
                    checker.check_streams(None, params, result, files, False, checker.Relax(), "rust×rust")
                    self.assertEqual({"int": "@WRITER@"}, checker.pair_value(result, "stdout_bytes"))

    def test_stdout_is_checked_against_the_legacy_range_before_masking(self):
        # 06:58 の残りうる物の範囲: ファイルと stdout_tail は o と w だけ、stdout_bytes は始めの長さ以上で最後の
        # ファイルの長さ以下、stdout_sha256 は 64 桁の小文字の 16 進。伏せる前に確かめる。
        params = {"outside_writer": 10, "keep": 4}
        files = {"stdout": b"o" * 6 + b"w" * 9}
        self.assertEqual({ord("o"): 6, ord("w"): 9}, checker.writer_file_counts(files["stdout"], 10, "rust×rust"))
        for content in (b"oooooooooox", b"ooooo\0wwww", b"ooooooooooe"):
            with self.subTest(content=content), self.assertRaisesRegex(checker.Failure, "o と w のほかのバイト"):
                checker.writer_file_counts(content, 10, "rust×rust")
        # ファイルの長さは、始めの印の時点で書いた長さ(10)以上(ちょうど 10 は合格)。
        self.assertEqual({ord("o"): 10, ord("w"): 0}, checker.writer_file_counts(b"o" * 10, 10, "rust×rust"))
        for content in (b"", b"o" * 9):
            with self.subTest(content=content), self.assertRaisesRegex(checker.Failure, "始めの長さ 10 より短い"):
                checker.writer_file_counts(content, 10, "rust×rust")
        checker.check_streams(None, params, writer_streams(size="15", tail=b"owww"), files, False, checker.Relax(),
                              "rust×rust")
        for result, word in ((writer_streams(size="15", tail=b"owwx"), "stdout_tail"),
                             (writer_streams(size="12", tail=b"ww"), "stdout_tail"),
                             (writer_streams(size="16"), "最後のファイルの長さ"),
                             (writer_streams(size="1x"), "整数でない"),
                             (writer_streams(sha="xyz"), "16 進でない"),
                             (writer_streams(sha="A" * 64), "16 進でない"),
                             (writer_streams(sha="0" * 63), "16 進でない")):
            with self.subTest(word=word, result=result), self.assertRaisesRegex(checker.Failure, word):
                checker.check_streams(None, params, result, files, False, checker.Relax(), "rust×rust")
        with self.assertRaisesRegex(checker.Failure, "stdout のファイルが無い"):
            checker.check_streams(None, params, writer_streams(), {}, False, checker.Relax(), "rust×rust")

    def test_fields_besides_the_form_are_still_compared(self):
        error, ok = writer_obs(dict(WRITER_ERROR_RESULT)), writer_obs(writer_dict())
        # 形が違っても、ほかの欄(権限・stderr・残ったプロセスの数・終了値)は全部を比べる。
        for changes in ({"modes": {"recovery.json": None, "stdout": 0o600, "stderr": 0o644}}, {"stderr": b"x"},
                        {"leftover": 0}, {"exit": 1}):
            with self.subTest(changes=changes), self.assertRaises(checker.Failure):
                checker.compare_values(*checker.writer_pair(error, writer_obs(writer_dict(), **changes),
                                                            checker.Relax()))
        # 辞書どうしは、伏せた欄のほか(stderr_sha256・returncode)も比べる。
        for other in (writer_dict(stderr_sha256={"str": "ff"}), writer_dict(returncode={"int": "3"})):
            with self.subTest(other=other), self.assertRaises(checker.Failure):
                checker.compare_values(*checker.writer_pair(ok, writer_obs(other), checker.Relax()))

    def test_dict_is_checked_against_the_fixed_dict_when_the_base_is_an_error(self):
        # 基準が誤りで形が違うと、writer_pair は結果の欄を外す。辞書になった組(Rust を含む)は、writer_kind が
        # 旧版の決まった辞書と全部比べる(決まった欄の値・鍵の有無・鍵の並び)。
        self.assertEqual("辞書", checker.writer_kind(writer_dict(), "rust×rust"))
        swapped = writer_dict()
        swapped["result"][0], swapped["result"][1] = swapped["result"][1], swapped["result"][0]
        extra = writer_dict()
        extra["result"].append([{"str": checker.hexs("extra")}, {"int": "1"}])
        for name, wrong in (("returncode", writer_dict(returncode={"int": "3"})),
                            ("recovery_scope", writer_dict(recovery_scope={"str": checker.hexs("owned-descendants")})),
                            ("timed_out", writer_dict(timed_out={"bool": True})),
                            ("signal の鍵が無い", writer_dict(signal=None)), ("鍵の並び", swapped),
                            ("余分な鍵", extra), ("stderr_bytes", writer_dict(stderr_bytes={"int": "1"}))):
            with self.subTest(name=name):
                with self.assertRaisesRegex(checker.Failure, "旧版の決まった辞書と違う"):
                    checker.writer_kind(wrong, "rust×rust")
                self.assertIsNotNone(checker.writer_expect(writer_obs(wrong)))


def writer_data(size="12", tail=b"wwww", sha="0" * 64, **values):
    """群の外の書き手のケースで比べる親が出す辞書(伏せる前。stdout_* の欄は writer_streams の値)。"""
    streams = {bytes.fromhex(key["str"]).decode(): value for key, value in writer_streams(size, tail, sha)}
    return writer_dict(**{**streams, **values})


class OutsideWriterWiringTests(unittest.TestCase):
    """群の外の書き手のケースの確かめ(writer_kind・writer_file_counts・writer_pair・値の記録)が、rc_side と case_rc で
    実際に呼ばれること。本物のケースの設定で流し、親の起動(launch)だけを、決めた結果とファイルを置く物に替える。"""

    def setUp(self):
        self.case = {case.id: case for case in checker.rc_cases()}["rc-posix-outside-writer-rust-rust"]
        self.dir = base_for("writer")
        self.addCleanup(checker.remove_tree, self.dir)
        self.ctx = checker.Ctx(rust="rust", rust_head=["rust"], python=PYTHON, stdlib="/stdlib", temp=self.dir,
                               probe="probe", locale="C.UTF-8", token=f"r4qmark-writer-{os.getpid()}")

    def side(self, data, stdout):
        """rc_side を 1 回流す。戻り値は (観測, 出した記録)。stdout が None なら、出力のファイルを作らない。"""
        case_dir = tempfile.mkdtemp(dir=self.dir)
        if "error" in data:  # 比べる親は、誤りの文を 16 進で出す
            data = {"error": dict(data["error"], message=checker.hexs(data["error"]["message"]))}

        def launch(ctx, argv, **options):
            os.write(options["stdout"], json.dumps(data).encode())
            if stdout is not None:
                Path(case_dir, "control", "stdout").write_bytes(stdout)
            Path(case_dir, "control", "stderr").write_bytes(b"")
            return checker.Run(0, 0, 0.0, 0.0)
        text = io.StringIO()
        with mock.patch.object(checker, "launch", launch), contextlib.redirect_stdout(text):
            obs = checker.rc_side(self.ctx, self.case, "rust", "rust", case_dir, self.ctx.token, checker.Relax())
        return obs, text.getvalue()

    def test_rc_side_accepts_and_records_both_forms(self):
        content = b"o" * 10 + b"w" * 5
        obs, text = self.side(writer_data(sha="ab" * 32), content)
        self.assertEqual(writer_dict(), obs["result"])
        self.assertEqual("@WRITER@", obs["stdout"])
        # 伏せる前の 3 つの値と、最後のファイルの長さと数と、結果の形を、組の名前を付けて出す。
        for line in (f"  記録(rust×rust): 群の外の書き手のケースの辞書の stdout_sha256 {'ab' * 32}・stdout_bytes 12・"
                     "stdout_tail b'wwww'\n",
                     "  記録(rust×rust): 群の外の書き手のケースの結果は辞書\n",
                     "  記録(rust×rust): 群の外の書き手の後の stdout のファイル 15 バイト(o 10・w 5)・"):
            self.assertIn(line, text)
        obs, text = self.side(WRITER_ERROR_RESULT, content)
        self.assertEqual(WRITER_ERROR_RESULT, obs["result"])
        self.assertIn("  記録(rust×rust): 群の外の書き手のケースの結果は誤り\n", text)
        self.assertNotIn("stdout_sha256", text)
        self.assertEqual({"辞書": 1, "誤り": 1}, self.ctx.writer_outcomes)

    def test_rc_side_rejects_a_wrong_result_or_file(self):
        content = b"o" * 10 + b"w" * 5
        other = {"error": {"type": "RecoveryError", "message": "回収結果の照合に失敗"}}
        for name, data, stdout, word in (
                ("誤った辞書", writer_data(returncode={"int": "3"}), content, "旧版の決まった辞書と違う"),
                ("誤った誤りの文", other, content, "旧版の出しうる文でない"),
                ("辞書でほかのバイト", writer_data(), content + b"x", "o と w のほかのバイト"),
                ("誤りでほかのバイト", WRITER_ERROR_RESULT, content + b"x", "o と w のほかのバイト"),
                ("辞書で短いファイル", writer_data(size="9"), b"o" * 9, "始めの長さより短い"),
                ("誤りで短いファイル", WRITER_ERROR_RESULT, b"o" * 9, "始めの長さ 10 より短い"),
                ("誤りでファイルが無い", WRITER_ERROR_RESULT, None, "stdout のファイルが無い")):
            with self.subTest(name=name), self.assertRaisesRegex(checker.Failure, word):
                self.side(data, stdout)

    def test_case_rc_does_not_compare_the_form_across_pairs(self):
        error, ok = writer_obs(WRITER_ERROR_RESULT), writer_obs(writer_dict())

        def run(base, observed):
            self.ctx.bases.clear()
            os.makedirs(os.path.join(self.dir, "c"), exist_ok=True)
            relax = checker.Relax()
            with mock.patch.object(checker, "rc_side", side_effect=[base, observed]) as side:
                checker.case_rc(self.ctx, self.case, relax)
            self.assertEqual([("legacy", "legacy"), ("rust", "rust")], [call.args[2:4] for call in side.call_args_list])
            return relax.counts
        self.assertEqual({"群の外の書き手": 1}, run(error, ok))
        self.assertEqual({"群の外の書き手": 1}, run(ok, error))
        self.assertEqual({}, run(ok, writer_obs(writer_dict())))
        # 形が違っても、結果のほかの欄の違いは不合格。
        with self.assertRaisesRegex(checker.Failure, "leftover"):
            run(error, writer_obs(writer_dict(), leftover=0))


def load_gen_injected():
    """差し替えの固定期待の生成器 gen_injected.py を読み込む(main は流さない。-B と同じく .pyc を作らない)。"""
    spec = importlib.util.spec_from_file_location("r4q_gen_injected", checker.GEN_INJECTED)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class InjectedGeneratorTests(unittest.TestCase):
    """gen_injected.py が、Linux と Mac で os.waitstatus_to_exitcode の結果が違う waitpid の状態を拒むこと。
    拒否が後の変更で消えると、injected.json が OS に依るバイト列になり、Mac の流し直しだけが落ちる(PR #552 の
    1 回目の PR 用の CI)。比較器の流し直しの前に、どの機械でも見つけるため、自己検査に置く。"""

    def test_os_dependent_wait_status_is_refused(self):
        gen = load_gen_injected()
        # 0x137F は、Linux は停止 19・Mac は 0x13 を外して invalid。0xFF・-1・2 ** 31 - 1 は下の 8 ビットが 0xff で、
        # Linux は invalid・Mac は停止。0x1157F と -0x81 は両方とも停止で、Mac だけ WSTOPSIG を下の 8 ビットで切らない
        # (Linux は 21 と 255・Mac は 277 と -1)。2 ** 31 と -2 ** 31 - 1 は C の int の外(OverflowError になる)。
        for value in (0x137F, 0xFF, -1, 2 ** 31 - 1, 0x1157F, -0x81, 2 ** 31, -2 ** 31 - 1):
            with self.subTest(status=hex(value)), self.assertRaisesRegex(gen.Abort, "揃わない状態"):
                gen.validate("waitpid_any", gen.ok([200, value]))
        # ケースの応答と既定の応答のどちらに書いても、世界を組む前に拒む。
        for spec in ({"responses": {"waitpid_any": [gen.ok([200, 0x137F])]}},
                     {"defaults": {"waitpid_any": gen.ok([200, 0x137F])}}):
            with self.subTest(spec=spec), self.assertRaisesRegex(gen.Abort, "揃わない状態"):
                gen.World(spec)
        self.assertEqual(0x157F, gen.stopped(gen.STOP_SIGNAL))
        for value in (gen.stopped(gen.STOP_SIGNAL), gen.status(0), gen.status(3), gen.status(255),
                      gen.status(signal_number=9), gen.status(signal_number=15), 0x8B, -2 ** 31):
            with self.subTest(status=hex(value)):
                gen.validate("waitpid_any", gen.ok([200, value]))
        self.assertEqual(("stopped", 21), gen.wait_meaning(0x157F, "linux"))
        self.assertEqual(("stopped", 21), gen.wait_meaning(0x157F, "darwin"))
        self.assertEqual(("stopped", 19), gen.wait_meaning(0x137F, "linux"))
        self.assertEqual(("invalid", 0x137F), gen.wait_meaning(0x137F, "darwin"))

    def test_wait_meaning_matches_this_machine(self):
        # この機械の本物の os.waitstatus_to_exitcode と、wait_meaning のこの OS の判定が、どの値でも同じこと。
        # Mac の CI では、手元で読めない Mac の sys/wait.h を写した判定(未確認)を、本物と照らすことになる。
        gen = load_gen_injected()
        system = "darwin" if MAC else "linux"
        values = list(range(0, 0x20000)) + [-1, -0x7F, -0x100, 2 ** 31 - 1, -2 ** 31]
        different = []
        for value in values:
            try:
                real = ("ok", os.waitstatus_to_exitcode(value))
            except ValueError as exc:
                real = ("ValueError", str(exc))
            kind, number = gen.wait_meaning(value, system)
            want = {"exit": ("ok", number), "signal": ("ok", -number),
                    "stopped": ("ValueError", f"process stopped by delivery of signal {number}"),
                    "invalid": ("ValueError", f"invalid wait status: {value}")}[kind]
            if real != want:
                different.append((hex(value), real, want))
        self.assertEqual([], different[:10], f"{system} で本物と違う値 {len(different)} 件")


class MacPauseTests(unittest.TestCase):
    """Mac の閉じた一覧の未実施(anchor が pause に入ったことを期限内に確かめられない)に届き、何も残さない。"""

    def test_pause_not_confirmed_in_time_is_not_run_and_leaves_nothing(self):
        case_id = "rc-posix-anchor-killed-after-notice-legacy-legacy"
        case = next(case for case in checker.rc_cases() if case.id == case_id)
        ctx = open_ctx(make_fake("same"))
        try:
            start = time.monotonic()
            with mock.patch.object(checker, "LINUX", False), mock.patch.object(checker, "MAC", True), \
                    mock.patch.object(checker, "mac_paused", lambda pid: False), \
                    mock.patch.object(checker, "ANCHOR_CHECK_LIMIT", [8.0]), \
                    mock.patch("builtins.print", lambda *args, **kwargs: None):
                outcomes = checker.compare_all(ctx, [case])
            outcome = outcomes[case_id]
            self.assertEqual(("未実施", checker.SKIP_ANCHOR_PAUSE), (outcome.status, outcome.message))
            self.assertLess(time.monotonic() - start, 60)
            self.assertEqual(0, checker.sweep(ctx.token))
        finally:
            checker.close_context(ctx)


class SameErrorAndTempTests(unittest.TestCase):
    """両側の同じ誤りと、残った一時フォルダ。"""

    def test_same_wrong_result_on_both_sides_fails(self):
        # 旧版と Rust が同じに誤っても、旧版の固定の SHA-256 とケースの固定期待が見つける。
        fake = make_fake("noargs-check", ls=LS_NOARGS_CHECK)
        copy = Path(fake).with_name("loop-supervisor.py")
        with mock.patch.object(checker, "LS_SCRIPT", copy), \
                mock.patch.dict(checker.SCRIPT_OF, {"ls": copy}):
            with self.assertRaisesRegex(checker.Failure, "旧版 loop-supervisor.py が基準"):
                checker.check_legacy_scripts()
            ctx = open_ctx(fake)
            try:
                case = next(case for case in checker.cli_cases() if case.id == "ls-noargs")
                with self.assertRaisesRegex(checker.Failure, "固定期待と違う"):
                    checker.run_case(ctx, case)
            finally:
                checker.close_context(ctx)

    def test_left_temporary_folder_fails(self):
        base = base_for("left")
        env = {"PATH": os.environ.get("PATH", checker.CHILD_PATH), "R4Q_PYTHON": PYTHON, "TMPDIR": base}
        output = []
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(checker, "remove_tree", lambda path: None), \
                mock.patch("builtins.print", lambda *args, **kwargs: output.append(" ".join(map(str, args)))):
            code = checker.main(["--rust", make_fake("same"), "--only", "pre-strerror"])
        self.assertEqual(1, code)
        self.assertTrue(any("一時フォルダが残った" in line for line in output), output[-5:])
        for name in os.listdir(base):
            checker.remove_tree(os.path.join(base, name))


PR_SET_CHILD_SUBREAPER = 36
PR_GET_CHILD_SUBREAPER = 37


def own_subreaper_off():
    """自分の subreaper を 0 に戻し、PR_GET_CHILD_SUBREAPER で 0 を確かめる(prctl は自分にしか効かない)。"""
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_CHILD_SUBREAPER, 0, 0, 0, 0):
        raise AssertionError(f"subreaper を 0 にできない: errno {ctypes.get_errno()}")
    value = ctypes.c_int(-1)
    if libc.prctl(PR_GET_CHILD_SUBREAPER, ctypes.byref(value), 0, 0, 0):
        raise AssertionError(f"PR_GET_CHILD_SUBREAPER を読めない: errno {ctypes.get_errno()}")
    return value.value


def comm(pid):
    try:
        return Path(f"/proc/{pid}/comm").read_text().strip()
    except OSError:
        return "読めない"


def ppid_of(pid):
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("PPid:"):
                return int(line.split()[1])
    except OSError:
        return None
    return None


class KillDuringHoldTests(unittest.TestCase):
    """比較器を補助の保持の途中で KILL しても、補助と保持した子が 30 秒以内に消える(Linux。必須)。"""

    def test_helper_and_held_child_vanish_after_the_checker_is_killed(self):
        case_id = "rc-posix-fake-notice-error-stop-group-fails-legacy-fake"
        if not LINUX:
            # Mac は補助を使わない(終了済みだけの群への killpg が EPERM になる経路で比べる)。
            with mock.patch.object(checker, "LINUX", False), mock.patch.object(checker, "MAC", True):
                case = next(case for case in checker.rc_cases() if case.id == case_id)
            self.assertFalse(case.params.get("hold"))
            return
        self.assertEqual(0, own_subreaper_off())
        report = os.path.join(temp(), "hold-report.json")
        base = base_for("kill")
        env = {"PATH": os.environ.get("PATH", checker.CHILD_PATH), "R4Q_PYTHON": PYTHON, "TMPDIR": base}
        process = subprocess.Popen([sys.executable, "-B", str(HERE / "check_r4q.py"), "--rust", make_fake("same"),
                                    "--hold-report", report, "--only", case_id], env=env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 120
            while not os.path.exists(report):
                self.assertIsNone(process.poll(), "比較器が補助の保持の前に終わった")
                self.assertLess(time.monotonic(), deadline, "補助の保持が始まらない")
                time.sleep(0.05)
            time.sleep(0.2)
            data = json.loads(Path(report).read_text(encoding="utf-8"))
            self.assertIsNotNone(data["held"], "保持した子の pid が無い")
            helper, held = data["helper"], int(data["held"])
            self.assertTrue(os.path.exists(f"/proc/{helper}"), "補助がいない")
        finally:
            process.kill()
            process.wait()
        print(f"  pid 1: {comm(1)}・自己検査 {os.getpid()}・検査用の実行物(親) {os.getppid()} {comm(os.getppid())}",
              flush=True)
        deadline = time.monotonic() + 30
        while os.path.exists(f"/proc/{helper}"):
            self.assertLess(time.monotonic(), deadline, f"補助 {helper} が 30 秒以内に消えない")
            time.sleep(0.05)
        parent = ppid_of(held)
        if parent is None:
            print("  保持した子: 補助が消えた時には回収済み(引き取り先は読めない)", flush=True)
        else:
            who = "自己検査自身" if parent == os.getpid() else comm(parent)
            print(f"  保持した子 {held} の引き取り先(上位の subreaper か init): pid {parent} {who}", flush=True)
            self.assertNotEqual(os.getpid(), parent, "保持した子が自己検査へ引き取られた(subreaper の戻し忘れ)")
            if comm(os.getppid()).startswith("r4q-"):
                self.assertNotEqual(os.getppid(), parent, "保持した子が検査用の実行物へ引き取られた")
        while os.path.exists(f"/proc/{held}"):
            self.assertLess(time.monotonic(), deadline, f"保持した子 {held} が 30 秒以内に消えない")
            time.sleep(0.05)
        for name in os.listdir(base):
            checker.remove_tree(os.path.join(base, name))
        os.rmdir(base)


def main():
    if not PYTHON:
        print("R4Q の比較器の自己検査: 不合格: R4Q_PYTHON に本家 3.10.11 の Python を渡す", flush=True)
        return 1
    try:
        root = checker.temp_root()
    except checker.Failure as exc:
        print(f"R4Q の比較器の自己検査: 不合格: {exc}", flush=True)
        return 1
    STATE["temp"] = tempfile.mkdtemp(prefix="r4q-selftest-", dir=root)
    started = time.monotonic()
    try:
        suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
        result = unittest.TextTestRunner(verbosity=2, stream=sys.stdout).run(suite)
    finally:
        checker.remove_tree(STATE["temp"])
    left = os.path.lexists(STATE["temp"])
    print(f"R4Q の比較器の自己検査: {result.testsRun} 件・失敗 {len(result.failures) + len(result.errors)} 件・"
          f"skip {len(result.skipped)} 件・{time.monotonic() - started:.1f} 秒", flush=True)
    if left or not result.wasSuccessful() or result.testsRun == 0 or result.skipped or result.expectedFailures \
            or result.unexpectedSuccesses:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
