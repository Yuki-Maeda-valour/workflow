#!/usr/bin/env python3
"""ビルド・比較・Mac の結合・成果物の作成を行う CI の入口。"""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from binary_tools import check_static_elf, pack_tar, sha256, unpack_tar
from make_dist import BINARY_PATHS, make_dist, read_json, write_json
from source_input_hash import ROOT, git, source_input_hash
import s3d_ci
import stages
import check_workflow
import mac_tools


TOOLCHAIN = "1.99.1"
TARGETS = {
    "linux-x86_64": ("x86_64-unknown-linux-musl", "Linux", "x86_64", 62),
    "linux-arm64": ("aarch64-unknown-linux-musl", "Linux", "aarch64", 183),
    "macos-x86_64": ("x86_64-apple-darwin", "Darwin", "x86_64", None),
    "macos-arm64": ("aarch64-apple-darwin", "Darwin", "arm64", None),
}
SIGN_ID = "org.dev-workflow.native"
SOURCE_DATE_EPOCH = "0"
CI_BINARIES = ("dev-workflow", "r4b_contract", "r4r_contract", "loop_state_fixture", "r4e_contract", "implement_guard_contract", "r4g_contract")
# 検査専用入口(cargo の example)。配布物には入れない。
EXAMPLES = ("r4b_contract", "r4r_contract", "loop_state_fixture", "r4e_contract", "implement_guard_contract", "r4g_contract")
# S3D(#472)の検査専用入口。比較は build の外の別ジョブ(s3d・s3d-universal)で流す。
CI_BINARIES += ("diff_snapshot_contract",)
CI_BINARIES += ("r4a_rest_contract",)
EXAMPLES += ("diff_snapshot_contract",)
EXAMPLES += ("r4a_rest_contract",)
# R4C(#478)の検査専用入口。比較は build の外の別ジョブ(r4c・r4c-universal)で流す。
# R4C の example が取り込んだ S3D・R4A のモジュールの名前(単体検査を R4C の example の検査から外す `--skip` の値)。
ADOPT_IMPORTED_SKIPS = ("diff_snapshot::", "candidate_keys::", "r4a_rest_support::", "resolve_task_dir_definition::", "task_digest_definition::")
CI_BINARIES += ("adopt_candidate_contract",)
EXAMPLES += ("adopt_candidate_contract",)
# S2E(#470)の検査専用入口。比較は build の外の別ジョブ(s2e・s2e-universal)で流す。
CI_BINARIES += ("s2e_contract",)
EXAMPLES += ("s2e_contract",)
# R4H-1(#550)の検査専用入口。比較は build の外の別ジョブ(r4h・r4h-universal)で流す。
CI_BINARIES += ("r4h_contract",)
EXAMPLES += ("r4h_contract",)
# R4K(#588)の検査専用入口。比較は build の外の別ジョブ(r4k・r4k-universal)で流す。
# R4K の example が取り込んだほかの部品のモジュールの名前(単体検査を R4K の example の検査から外す `--skip` の値。
# その部品の検査は、元の example の検査に残す)。
R4K_IMPORTED_SKIPS = ("environment_guard::", "diff_snapshot::")
CI_BINARIES += ("implementer_choice_contract",)
EXAMPLES += ("implementer_choice_contract",)
# R4X-1(#545)の検査専用入口。比較は別のジョブ implement-agent・implement-agent-universal で流す。
CI_BINARIES += ("implement_agent_contract",)
EXAMPLES += ("implement_agent_contract",)
# R4N(#546)の検査専用入口。比較は build の外の別ジョブ(r4n・r4n-universal)で流す。
CI_BINARIES += ("publish_guard_contract",)
EXAMPLES += ("publish_guard_contract",)
# R4P-1(#601)の検査専用入口。比較は build の外の別ジョブ(r4p・r4p-universal)で流す。
CI_BINARIES += ("loop_permission_contract",)
EXAMPLES += ("loop_permission_contract",)
# R4L(#547)の検査専用入口。比較は build の外の別ジョブ(r4l・r4l-universal)で流す。
# R4L の example が取り込んだ R4G・S2E の部品のモジュールの名前(単体検査を R4L の example の検査から外す `--skip` の値)。
# 取り込んだ部品の単体検査は、R4G(r4g_contract)と S2E(s2e_contract)の検査に残す(2 回流して build の時間を増やさない)。
R4L_IMPORTED_SKIPS = ("r4g_support::", "environment_guard::")
CI_BINARIES += ("loop_startup_contract",)
EXAMPLES += ("loop_startup_contract",)
# R4X-4(#567)の検査専用入口。比較は build の外の別ジョブ(review-agent・review-agent-universal)で流す。
CI_BINARIES += ("review_agent_contract",)
EXAMPLES += ("review_agent_contract",)
# R4V(#590)の検査専用入口。比較は build の外の別ジョブ(r4v・r4v-universal)で流す。
# R4V の example が取り込んだ部品のモジュールの名前(単体検査を R4V の example の検査から外す `--skip` の値)。S2E・S3D・本文ダイジェストと、
# パスの解決の部品(`review_guard/paths.rs` の中の 3 つ)と、時刻帯の部品を持つ R4H(検査は `r4h_contract` で全部流れる)。
# `--skip` は部分一致なので、R4V 自身の検査に当たらない `::` つきの名前だけを書く。
R4V_IMPORTED_SKIPS = ("environment_guard::", "diff_snapshot::", "task_digest_definition::",
                      "paths::bytes::", "paths::resolver::", "paths::unicode::", "host_check::")
CI_BINARIES += ("review_guard_contract",)
EXAMPLES += ("review_guard_contract",)
# R4M(#605)の検査専用入口。比較は build の外の別ジョブ(r4m・r4m-universal)で流す。
# R4M の example が取り込んだ部品のモジュールの名前(単体検査を R4M の example の検査から外す `--skip` の値)。S2E・S3D と、時刻帯の
# 部品を持つ R4H と、origin の判定を持つ R4N。引数の解析の本体は S2E の中にある(検査は `s2e_contract` で流れる)。
R4M_IMPORTED_SKIPS = ("environment_guard::", "diff_snapshot::", "host_check::", "publish_guard::")
CI_BINARIES += ("integrate_guard_contract",)
EXAMPLES += ("integrate_guard_contract",)
BUILD_FILES = tuple(f"{number}/{name}" for number in (1, 2) for name in CI_BINARIES)
UNIVERSAL_FILES = CI_BINARIES
# Rust 1.99.1 の src/ci/docker/scripts/musl-toolchain.sh / musl.sh で確認。
MUSL_VERSION = "1.2.5"
# R4D-1 の比較(build の後の専用ジョブ)。検査で小さくできるように名前を付ける。
R4D1_TIMEOUT = 1800
R4D1_JOIN_TIMEOUT = 10
R4D1_TEST = "rust_matches_the_legacy_reftable_reader_on_every_input"
R4D1_SUMMARY = re.compile(
    r"test result: ok\. 1 passed; 0 failed; 0 ignored; 0 measured; [0-9]+ filtered out; "
    r"finished in [0-9]+(\.[0-9]+)?s"
)
# R4D-3 の比較(build の後の専用ジョブ r4d3)。R4D-1 と同じ形で、検査で小さくできるように名前を付ける。
R4D3_TIMEOUT = 1800
R4D3_JOIN_TIMEOUT = 10
R4D3_TEST = "rust_matches_the_legacy_state_and_ref_checks_on_every_input"
# 要約の行の形は R4D-1 と同じ(比較のテスト 1 件だけの合格)。
R4D3_SUMMARY = R4D1_SUMMARY
# R4D-2 の比較(build の後の専用ジョブ r4d2)。上限 1800 秒は、ジョブの上限(30 分)の無い手元で流すときの止め。
R4D2_TIMEOUT = 1800
R4D2_JOIN_TIMEOUT = 10
R4D2_TEST = "rust_matches_the_legacy_runtime_parts_on_every_input"
R4D2_SUMMARY = re.compile(
    r"test result: ok\. 1 passed; 0 failed; 0 ignored; 0 measured; [0-9]+ filtered out; "
    r"finished in [0-9]+(\.[0-9]+)?s"
)
# R4D-2b の比較(build の後の専用ジョブ r4d2b)。harness = false のテストなので、合格は比較器の要約の行で確かめる。
R4D2B_TIMEOUT = 1800
R4D2B_JOIN_TIMEOUT = 10
R4D2B_PREFIX = "R4D-2b の比較: "
R4D2B_SUMMARY = re.compile(r"R4D-2b の比較: 入力 [1-9][0-9]* 件・不一致 0 件・[0-9]+(\.[0-9]+)? 秒")
# R4D-3b の比較(build の後の専用ジョブ r4d3b)。harness = false のテストなので、合格は比較器の要約の行で確かめる。
R4D3B_TIMEOUT = 1800
R4D3B_JOIN_TIMEOUT = 10
R4D3B_PREFIX = "R4D-3b の比較: "
R4D3B_SUMMARY = re.compile(r"R4D-3b の比較: 入力 [1-9][0-9]* 件・不一致 0 件・[0-9]+(\.[0-9]+)? 秒")
# R4D-4 の比較(build の後の専用ジョブ r4d4)。harness = false のテストなので、合格は比較器の要約の行で確かめる。
R4D4_TIMEOUT = 2700
R4D4_JOIN_TIMEOUT = 10
R4D4_PREFIX = "R4D-4 の比較: "
R4D4_SUMMARY = re.compile(r"R4D-4 の比較: 入力 [1-9][0-9]* 件・不一致 0 件・[0-9]+(\.[0-9]+)? 秒")
# R4D-5 の比較(build の後の専用ジョブ r4d5)。harness = false のテストなので、合格は比較器の要約の行で確かめる。
R4D5_TIMEOUT = 3600
R4D5_JOIN_TIMEOUT = 10
R4D5_PREFIX = "R4D-5 の比較: "
R4D5_SUMMARY = re.compile(r"R4D-5 の比較: 入力 [1-9][0-9]* 件・不一致 0 件・[0-9]+(\.[0-9]+)? 秒")


# R4G の専用比較(check_r4g.py)の1回の上限。手元の Linux x86_64 で約11分、CI の機械では長くなる。
R4G_TIMEOUT = 3600
# Ubuntu 24.04 の AppArmor による、利用者の名前空間の制限(R4G の /proc を隠す組が使う)。
R4G_USERNS_RESTRICT = Path("/proc/sys/kernel/apparmor_restrict_unprivileged_userns")


def run(args, *, env=None, capture=False, timeout=1800, cwd=None):
    print("+ " + " ".join(map(str, args)), file=sys.stderr, flush=True)
    result = subprocess.run(
        list(map(str, args)), cwd=cwd or ROOT / "native", env=env, check=True,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE if capture else None,
        text=capture, timeout=timeout,
    )
    return result.stdout.strip() if capture else None


def run_each(label, calls):
    """(名前, 呼び出し)を順に流す。1 つが落ちても残りを流し、最後にまとめて失敗にする(1 回の CI で原因をできるだけ多く見つけるため)。"""
    steps = stages.Stages(label, None)
    for name, call in calls:
        steps.run(name, call)
    steps.finish()


def stream_command(args, *, env, timeout, join_timeout, cwd=None):
    """標準出力を 1 行ずつ書き出しながら控える。標準エラーはそのまま流す。控えた文字列を返す。"""
    print("+ " + " ".join(map(str, args)), file=sys.stderr, flush=True)
    child = subprocess.Popen(
        list(map(str, args)), cwd=cwd or ROOT / "native", env=env,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
    )
    lines = []

    def read():
        for raw in iter(child.stdout.readline, b""):
            line = raw.decode("utf-8", errors="replace")
            lines.append(line)
            try:
                sys.stdout.write(line)
                sys.stdout.flush()
            except (OSError, ValueError, UnicodeError):
                # 書き出せなくても、控えと読み取りは続ける(要約の行を読み落とさない)。
                pass

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    try:
        code = child.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait()
        reader.join(join_timeout)
        if not reader.is_alive():
            child.stdout.close()
        raise subprocess.TimeoutExpired(list(map(str, args)), timeout, output="".join(lines))
    reader.join(join_timeout)
    alive = reader.is_alive()
    if not alive:
        child.stdout.close()
    output = "".join(lines)
    if code != 0:
        raise subprocess.CalledProcessError(code, list(map(str, args)), output=output)
    if alive:
        raise ValueError("比較の標準出力を読み切れませんでした(要約の行を確かめられません)")
    return output


def check_r4d1_output(output):
    lines = output.split("\n")
    if lines.count(f"test {R4D1_TEST} ... ok") != 1:
        raise ValueError(f"比較のテスト {R4D1_TEST} の ok の行がちょうど 1 行ではありません")
    summary = [line for line in lines if line.startswith("test result:")]
    if len(summary) != 1 or not R4D1_SUMMARY.fullmatch(summary[0]):
        raise ValueError("test result の行が、比較のテスト 1 件だけの合格ではありません")


def r4d1(name, work):
    """R4D-1 の旧版との比較を、quality() と同じ環境で 1 回流し、1 件の合格を確かめる。"""
    target_config(name)
    with tempfile.TemporaryDirectory(prefix="r4d1-", dir=work) as temporary:
        env = build_environment(Path(temporary), name)
        output = stream_command(
            ["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--test", "diagnostic_reftable",
             "--", "--ignored", "--exact", R4D1_TEST],
            env=env, timeout=R4D1_TIMEOUT, join_timeout=R4D1_JOIN_TIMEOUT, cwd=ROOT / "native",
        )
    check_r4d1_output(output)


def check_r4d3_output(output):
    lines = output.split("\n")
    if lines.count(f"test {R4D3_TEST} ... ok") != 1:
        raise ValueError(f"比較のテスト {R4D3_TEST} の ok の行がちょうど 1 行ではありません")
    summary = [line for line in lines if line.startswith("test result:")]
    if len(summary) != 1 or not R4D3_SUMMARY.fullmatch(summary[0]):
        raise ValueError("test result の行が、比較のテスト 1 件だけの合格ではありません")


def r4d3(name, work):
    """R4D-3 の旧版との比較を、quality() と同じ環境で 1 回流し、1 件の合格を確かめる。
    自己検査の行は比較器の標準エラーに出るので、ここでは確かめない(比較のテストが確かめる)。"""
    target_config(name)
    with tempfile.TemporaryDirectory(prefix="r4d3-", dir=work) as temporary:
        env = build_environment(Path(temporary), name)
        output = stream_command(
            ["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--test", "diagnostic_state",
             "--", "--ignored", "--exact", R4D3_TEST],
            env=env, timeout=R4D3_TIMEOUT, join_timeout=R4D3_JOIN_TIMEOUT, cwd=ROOT / "native",
        )
    check_r4d3_output(output)


def check_r4d2_output(output):
    lines = output.split("\n")
    if lines.count(f"test {R4D2_TEST} ... ok") != 1:
        raise ValueError(f"比較のテスト {R4D2_TEST} の ok の行がちょうど 1 行ではありません")
    summary = [line for line in lines if line.startswith("test result:")]
    if len(summary) != 1 or not R4D2_SUMMARY.fullmatch(summary[0]):
        raise ValueError("test result の行が、比較のテスト 1 件だけの合格ではありません")


def r4d2(name, work):
    """R4D-2 の旧版との比較を、quality() と同じ環境で 1 回流し、1 件の合格を確かめる。"""
    target_config(name)
    with tempfile.TemporaryDirectory(prefix="r4d2-", dir=work) as temporary:
        env = build_environment(Path(temporary), name)
        output = stream_command(
            ["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--test", "diagnostic_runtime",
             "--", "--ignored", "--exact", R4D2_TEST],
            env=env, timeout=R4D2_TIMEOUT, join_timeout=R4D2_JOIN_TIMEOUT, cwd=ROOT / "native",
        )
    check_r4d2_output(output)


def check_r4d2b_output(output):
    summary = [line for line in output.split("\n") if line.startswith(R4D2B_PREFIX)]
    if len(summary) != 1 or not R4D2B_SUMMARY.fullmatch(summary[0]):
        raise ValueError("R4D-2b の比較の要約の行が、不一致 0 件のちょうど 1 行ではありません")


def r4d2b(name, work):
    """R4D-2b の旧版との比較を、quality() と同じ環境で 1 回流し、要約の行を確かめる。"""
    target_config(name)
    with tempfile.TemporaryDirectory(prefix="r4d2b-", dir=work) as temporary:
        env = build_environment(Path(temporary), name)
        output = stream_command(
            ["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--test", "diagnostic_supervise",
             "--", "--r4d2b-compare"],
            env=env, timeout=R4D2B_TIMEOUT, join_timeout=R4D2B_JOIN_TIMEOUT, cwd=ROOT / "native",
        )
    check_r4d2b_output(output)


def check_r4d3b_output(output):
    summary = [line for line in output.split("\n") if line.startswith(R4D3B_PREFIX)]
    if len(summary) != 1 or not R4D3B_SUMMARY.fullmatch(summary[0]):
        raise ValueError("R4D-3b の比較の要約の行が、不一致 0 件のちょうど 1 行ではありません")


def prepare_r4d3b(name, work):
    """本物の take に要る道具を用意し、使う PATH を返す。Mac は brew の bash と GNU の道具(Git の実体は変えない)。
    Intel Mac は、mac-tools のジョブが用意した物を置く(#569)。"""
    if name.startswith("macos-"):
        before = shutil.which("git")
        if before is None:
            raise ValueError("Git がありません")
        before = os.path.realpath(before)
        if name == mac_tools.PLATFORM:
            mac_tools.restore(work)
        else:
            run(["brew", "install", "bash", "grep", "coreutils", "findutils"])
        # s3d_ci.environment は、PATH を足す前後の Git しか確かめない。
        if os.path.realpath(shutil.which("git") or "") != before:
            raise ValueError("必要な道具の準備が Git の実体を変えました")
    return s3d_ci.environment(work)["PATH"]


def r4d3b(name, work):
    """R4D-3b の旧版との比較を、quality() と同じ環境と GNU の道具の PATH で 1 回流し、要約の行を確かめる。"""
    target_config(name)
    path = prepare_r4d3b(name, work)
    with tempfile.TemporaryDirectory(prefix="r4d3b-", dir=work) as temporary:
        env = dict(build_environment(Path(temporary), name), PATH=path)
        output = stream_command(
            ["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--test", "diagnostic_private",
             "--", "--r4d3b-compare"],
            env=env, timeout=R4D3B_TIMEOUT, join_timeout=R4D3B_JOIN_TIMEOUT, cwd=ROOT / "native",
        )
    check_r4d3b_output(output)


def check_r4d4_output(output):
    summary = [line for line in output.split("\n") if line.startswith(R4D4_PREFIX)]
    if len(summary) != 1 or not R4D4_SUMMARY.fullmatch(summary[0]):
        raise ValueError("R4D-4 の比較の要約の行が、不一致 0 件のちょうど 1 行ではありません")


def r4d4(name, work):
    """R4D-4 の旧版との比較を、R4D-3b と同じ環境と道具で 1 回流し、要約の行を確かめる。"""
    target_config(name)
    path = prepare_r4d3b(name, work)
    with tempfile.TemporaryDirectory(prefix="r4d4-", dir=work) as temporary:
        env = dict(build_environment(Path(temporary), name), PATH=path)
        output = stream_command(
            ["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--test", "diagnostic_plan",
             "--", "--r4d4-compare"],
            env=env, timeout=R4D4_TIMEOUT, join_timeout=R4D4_JOIN_TIMEOUT, cwd=ROOT / "native",
        )
    check_r4d4_output(output)


def r4d5_strace(work):
    """strace が無ければ入れ、/bin/true の起動を記録できることを、比較の前に確かめる(比較器は Linux で strace を必須にする)。"""
    if shutil.which("strace") is None:
        run(["sudo", "apt-get", "update"])
        run(["sudo", "apt-get", "install", "-y", "--no-install-recommends", "strace"])
    with tempfile.TemporaryDirectory(prefix="r4d5-strace-", dir=work) as temporary:
        log = Path(temporary) / "probe.txt"
        run(["strace", "-f", "-e", "trace=execve", "-o", log, "/bin/true"])
        if sum(b"execve(" in line for line in log.read_bytes().splitlines()) != 1:
            raise ValueError("strace の確かめで、/bin/true の execve が 1 行ではありません")


def check_r4d5_output(output):
    summary = [line for line in output.split("\n") if line.startswith(R4D5_PREFIX)]
    if len(summary) != 1 or not R4D5_SUMMARY.fullmatch(summary[0]):
        raise ValueError("R4D-5 の比較の要約の行が、不一致 0 件のちょうど 1 行ではありません")


def r4d5(name, work):
    """R4D-5 の旧版との比較を、R4D-3b と同じ環境と道具(Linux では strace も)で 1 回流し、要約の行を確かめる。"""
    target_config(name)
    if name.startswith("linux-"):
        r4d5_strace(work)
    path = prepare_r4d3b(name, work)
    with tempfile.TemporaryDirectory(prefix="r4d5-", dir=work) as temporary:
        env = dict(build_environment(Path(temporary), name), PATH=path)
        output = stream_command(
            ["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--test", "diagnostic_views",
             "--", "--r4d5-compare"],
            env=env, timeout=R4D5_TIMEOUT, join_timeout=R4D5_JOIN_TIMEOUT, cwd=ROOT / "native",
        )
    check_r4d5_output(output)


def workspace():
    value = os.environ.get("CARGO_TARGET_DIR")
    if value is None:
        temporary = os.environ.get("RUNNER_TEMP")
        if not temporary:
            raise ValueError("CARGO_TARGET_DIR または RUNNER_TEMP に外部の出力先を指定してください")
        value = str(Path(temporary) / "native-ci")
    path = Path(value).resolve()
    if path == ROOT or ROOT in path.parents:
        raise ValueError("ビルド先はリポジトリの外にしてください")
    path.mkdir(parents=True, exist_ok=True)
    return path


def target_config(name):
    target, system, arch, machine = TARGETS[name]
    if platform.system() != system or platform.machine() != arch:
        raise ValueError(f"{name} は同じ OS・CPU の機械で実行してください")
    return target, machine


def build_environment(target_dir, name):
    env = os.environ.copy()
    # CI へ追加された設定が、native/ の記録を迂回しないようにする。
    for key in env:
        if (key in {"RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS", "RUSTC", "RUSTC_WRAPPER", "RUSTC_WORKSPACE_WRAPPER"}
                or key.startswith("CARGO_PROFILE_") or key.startswith("CARGO_BUILD_RUST")
                or (key.startswith("CARGO_TARGET_") and key != "CARGO_TARGET_DIR")):
            raise ValueError(f"ビルド設定の外部上書きは認めません: {key}")
    env.update(CARGO_TARGET_DIR=str(target_dir), SOURCE_DATE_EPOCH=SOURCE_DATE_EPOCH, TZ="UTC", LC_ALL="C")
    if name.startswith("macos-"):
        env["MACOSX_DEPLOYMENT_TARGET"] = "11.0"
        env["SDKROOT"] = run(["xcrun", "--sdk", "macosx", "--show-sdk-path"], capture=True)
        env["ZERO_AR_DATE"] = "1"
    return env


def prepare(name):
    target, _ = target_config(name)
    run([sys.executable, "-m", "pip", "install", "-r", ROOT / "requirements-dev.txt"])
    # CI の機械には、入れかけの 1.99.1 が残っていることがある(Linux arm64 は #509、Mac arm64 は #523)。入れる前に消す。
    # 手元の機械では、入れてある 1.99.1 を消さない。
    if os.environ.get("GITHUB_ACTIONS") == "true":
        remove_installed_toolchain()
    run(["rustup", "toolchain", "install", TOOLCHAIN, "--profile", "minimal", "--component", "rustfmt,clippy"])
    run(["rustup", "target", "add", "--toolchain", TOOLCHAIN, target])


def remove_installed_toolchain():
    """入れかけの 1.99.1 が残っていると、rustup の入れ直しが残ったファイルとぶつかって失敗する。
    一覧にあれば、消す前の状態を 1 行で記録に出してから、アンインストールする。
    作業フォルダの指定(native/rust-toolchain.toml)で rustup が自動で入れ直さないよう、
    リポジトリ直下で、自動導入を止めて流す。"""
    env = os.environ.copy()
    env["RUSTUP_AUTO_INSTALL"] = "0"
    run(["rustup", "--version"], env=env, cwd=ROOT)
    listing = run(["rustup", "toolchain", "list"], env=env, cwd=ROOT, capture=True)
    names = [line.split()[0] for line in listing.splitlines() if line.split()]
    names = [name for name in names if name == TOOLCHAIN or name.startswith(TOOLCHAIN + "-")]
    if not names:
        return
    home = run(["rustup", "show", "home"], env=env, cwd=ROOT, capture=True)
    for name in names:
        print(toolchain_state(home, name), file=sys.stderr, flush=True)
    run(["rustup", "toolchain", "uninstall", TOOLCHAIN], env=env, cwd=ROOT)


def toolchain_state(home, name):
    """消す前の道具一式の状態を 1 行で返す(入れかけになる理由を後で確かめる材料。読めない項目は「読めない」と出して続ける)。"""
    base = Path(home) / "toolchains" / name
    rustlib = base / "lib" / "rustlib"

    def mtime(path):
        try:
            return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except OSError:
            return "読めない"

    def present(path):
        """あれば True、無ければ False、通れない(権限など)なら None。"""
        try:
            return path.exists()
        except OSError:
            return None

    def components():
        path = rustlib / "components"
        found = present(path)
        if found is None:
            return "読めない"
        if not found:
            return "無し"
        try:
            lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        except (OSError, UnicodeError):
            return "読めない"
        return f"{len(lines)} 行" if lines else "空"

    def config():
        path = rustlib / "multirust-config.toml"
        found = present(path)
        if found is None:
            return "読めない"
        if not found:
            return "無し"
        try:
            packages = re.findall(r'^\s*pkg\s*=\s*"([^"]*)"', path.read_text(encoding="utf-8"), re.MULTILINE)
        except (OSError, UnicodeError):
            return "読めない"
        return "あり(部品: " + (",".join(packages) or "なし") + ")"

    def exists(path):
        found = present(path)
        return "読めない" if found is None else "あり" if found else "無し"

    return (
        f"toolchain={name} components={components()} multirust-config.toml={config()} "
        f"bin/cargo-clippy={exists(base / 'bin' / 'cargo-clippy')} "
        f"update-hashes/{name}={exists(Path(home) / 'update-hashes' / name)} "
        f"更新時刻(UTC): 道具一式={mtime(base)} multirust-config.toml={mtime(rustlib / 'multirust-config.toml')} "
        f"components={mtime(rustlib / 'components')}"
    )


def prepare_r4g_linux():
    """R4G の専用比較を Linux で必須の形で流す準備(r4g・r4g-universal のジョブの始めだけ。build・reproduce・
    distribution では行わない)。strace の記録を必須にする(無ければ入れる)。/proc を隠す組
    (新しい利用者とマウントの名前空間)のため、GitHub の Ubuntu 24.04 が AppArmor で止めている利用者の名前空間を許す。"""
    if shutil.which("strace") is None:
        run(["sudo", "apt-get", "update"])
        run(["sudo", "apt-get", "install", "-y", "--no-install-recommends", "strace"])
    if R4G_USERNS_RESTRICT.exists() and R4G_USERNS_RESTRICT.read_text(encoding="ascii").strip() != "0":
        run(["sudo", "sysctl", "-w", "kernel.apparmor_restrict_unprivileged_userns=0"])


def identity():
    return {
        "schema_version": 1,
        "source_commit": git(ROOT, "rev-parse", "HEAD").decode().strip(),
        "source_input_sha256": source_input_hash(ROOT),
        "cargo_lock_sha256": sha256(ROOT / "native/Cargo.lock"),
        "rustc": run(["rustc", "--version"], capture=True),
    }


def tool_record(name, env):
    target, _ = target_config(name)
    details = {
        "target": target, "cargo": run(["cargo", "--version"], capture=True),
        "rustc_verbose": run(["rustc", "--version", "--verbose"], capture=True),
        "source_date_epoch": SOURCE_DATE_EPOCH,
        "cargo_manifest": (ROOT / "native/Cargo.toml").read_text(encoding="utf-8"),
        "cargo_config": (ROOT / "native/.cargo/config.toml").read_text(encoding="utf-8"),
        "path_remapping": "native/.cargo/config.toml + native/.cargo/rustc-wrapper.sh",
    }
    if name.startswith("linux-"):
        # 1.99.1 の両 musl target は gnu-cc。既定の cc が選ぶ ld を記録する。
        linker_name = run(["cc", "-print-prog-name=ld"], capture=True)
        linker = shutil.which(linker_name)
        if linker is None:
            raise ValueError("cc が使うリンカーが見つかりません")
        details["linker"] = run([linker, "--version"], capture=True)
        details["linker_sha256"] = sha256(Path(linker))
        details["cc"] = run(["cc", "--version"], capture=True)
        libdir = Path(run(["rustc", "--print", "target-libdir", "--target", target], capture=True))
        libraries = sorted((libdir / "self-contained").glob("*"))
        if not libraries:
            raise ValueError("Rust に付属する musl の入力が見つかりません")
        details["musl"] = {
            "version": MUSL_VERSION, "provider": "rust-std " + TOOLCHAIN,
            "source": "https://github.com/rust-lang/rust/tree/1.99.1/src/ci/docker/scripts",
            "files": {p.name: sha256(p) for p in libraries if p.is_file()},
        }
        details["sdk"] = "Rust の musl 向け標準ライブラリに付属"
        details["linking"] = "Rust の既定の self-contained 静的リンク。C の追加依存なし"
    else:
        details["linker"] = run(["xcrun", "ld", "-version_details"], capture=True)
        details["clang"] = run(["xcrun", "clang", "--version"], capture=True)
        details["xcode"] = run(["xcodebuild", "-version"], capture=True)
        details["sdk"] = run(["xcrun", "--sdk", "macosx", "--show-sdk-version"], capture=True)
        details["sdk_build"] = run(["xcrun", "--sdk", "macosx", "--show-sdk-build-version"], capture=True)
        details["deployment_target"] = env["MACOSX_DEPLOYMENT_TARGET"]
        details["zero_ar_date"] = env["ZERO_AR_DATE"]
    return details


def quality(name, work):
    """書式・clippy・単体検査を順に流す。1 つが落ちても残りを流し、最後にまとめて失敗にする。"""
    steps = stages.Stages("quality", None)

    def step(args, *, env):
        shown = [Path(item).name if isinstance(item, Path) else str(item) for item in args if item not in (sys.executable, "-B")]
        steps.run(" ".join(shown[:8]), lambda: run(args, env=env))
    with tempfile.TemporaryDirectory(prefix="quality-", dir=work) as temporary:
        env = build_environment(Path(temporary), name)
        step(["cargo", "fmt", "--check"], env=env)
        step(["cargo", "clippy", "--all-targets", "--locked", "--", "-D", "warnings"], env=env)
        step(["cargo", "test", "--locked", "--no-fail-fast"], env=env)
        step(["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "r4b_contract"], env=env)
        step(["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "r4r_contract"], env=env)
        step(["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "r4g_contract"], env=env)
        step(["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "r4e_contract"], env=env)
        step(["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "implement_guard_contract"], env=env)
        # R4A 残り 5 本の専用 example の単体検査(専用比較は、新しい必須ジョブ r4a-rest・r4a-rest-universal で流す)。
        step(["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "r4a_rest_contract"], env=env)
        step(["cargo", "test", "--locked", "-p", "dev-workflow-platform", "--example", "r4a_rest_platform"], env=env)
        steps.run("R4R の対応表", lambda: r4r_map(env, Path(temporary)))
        # 同じソースの各OS品質工程で一度。release各回はCLI比較と自己検査を行う。
        step([sys.executable, "-B", ROOT / "native/ci/check_loop_state_units.py"], env=env)
        step([sys.executable, "-B", ROOT / "native/ci/check_loop_state_mutations.py"], env=env)
        # S3D の example の単体検査。全体の比較は s3d・s3d-universal のジョブで流す。
        # Linux だけで流す(12:59 の決定の CI の時間。Mac は brew が要るので、s3d ジョブの型検査の記録で兼ねる)。
        if name.startswith("linux-"):
            steps.run("S3D の example の単体検査", lambda: s3d_ci.unit_test(name, work, env, run=run))
        # 取り込んだ S3D のモジュールの単体検査(diff_snapshot::)は s3d の検査に、取り込んだ R4A のモジュールの単体検査
        # (candidate_keys・r4a_rest_support・resolve_task_dir_definition・task_digest_definition。`ADOPT_IMPORTED_SKIPS`)は
        # R4A の example の検査に残し、R4C の example の単体検査からは外す。
        step(["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "adopt_candidate_contract", "--",
             *[argument for module in ADOPT_IMPORTED_SKIPS for argument in ("--skip", module)]], env=env)
        # S2E の example の単体検査(比較は、新しい必須ジョブ s2e・s2e-universal で流す)。
        step(["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "s2e_contract"], env=env)
        # R4H-1 の example の単体検査(比較は、新しい必須ジョブ r4h・r4h-universal で流す)。同じ example に入った S2E の写しの
        # 検査(environment_guard::)は、S2E の example の検査に残して外す(r4h_contract は S2E の入口の信号の扱いを持たないので、
        # 写しの一部が落ちる)。
        step(["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "r4h_contract", "--", "--skip", "environment_guard::"],
            env=env)
        # R4K(#588)の example の単体検査(比較は、必須ジョブ r4k・r4k-universal で流す)。取り込んだ部品の検査
        # (`R4K_IMPORTED_SKIPS`)は、元の example の検査に残して外す。
        step(["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "implementer_choice_contract", "--",
             *[argument for module in R4K_IMPORTED_SKIPS for argument in ("--skip", module)]], env=env)
        # R4X-1(#545)・R4X-2(#565)の example の単体検査(比較は、必須ジョブ implement-agent・implement-agent-universal で流す)。
        # 時刻帯のために取り込んだ S2E・R4H のモジュールの検査(environment_guard::・host_check::)は、それぞれの example の
        # 検査に残して外す。
        step(["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "implement_agent_contract", "--",
             "--skip", "environment_guard::", "--skip", "host_check::"], env=env)
        # R4N(#546)の example の単体検査(比較は、必須ジョブ r4n・r4n-universal で流す)。取り込んだ S3D のモジュールの検査
        # (diff_snapshot::)は、S3D の example の検査に残して外す。
        step(["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "publish_guard_contract", "--",
             "--skip", "diff_snapshot::"], env=env)
        # R4P(#601・#602)の example の単体検査(比較は、必須ジョブ r4p・r4p-universal で流す)と、文字の表の照らし合わせ。
        # 取り込んだ S2E・R4H・R4N のモジュールの検査(environment_guard::・host_check::・publish_guard::)は、それぞれの example の
        # 検査に残して外す。
        step(["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "loop_permission_contract", "--",
             "--skip", "environment_guard::", "--skip", "host_check::", "--skip", "publish_guard::"], env=env)
        step([sys.executable, "-B", ROOT / "native/ci/loop_permission_fixtures/gen_char_tables.py", "--check"], env=env)
        # R4L の example の単体検査(比較は、新しい必須ジョブ r4l・r4l-universal で流す)。取り込んだ R4G・S2E の部品の単体検査
        # (`R4L_IMPORTED_SKIPS`)は、R4G・S2E の example の検査に残し、ここからは外す。
        step(["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "loop_startup_contract", "--",
             *[argument for module in R4L_IMPORTED_SKIPS for argument in ("--skip", module)]], env=env)
        # R4X-4(#567)の example の単体検査(比較は、必須ジョブ review-agent・review-agent-universal で流す)。取り込んだ S2E・R4H の
        # モジュールの検査は、R4X-1 と同じく、それぞれの example の検査に残して外す。
        step(["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "review_agent_contract", "--",
             "--skip", "environment_guard::", "--skip", "host_check::"], env=env)
        # R4V の example の単体検査(比較は、必須ジョブ r4v・r4v-universal で流す)。取り込んだ部品の単体検査(`R4V_IMPORTED_SKIPS`)は、
        # それぞれの検査に残し、ここからは外す。
        step(["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "review_guard_contract", "--",
             *[argument for module in R4V_IMPORTED_SKIPS for argument in ("--skip", module)]], env=env)
        # R4M の example の単体検査(比較は、必須ジョブ r4m・r4m-universal で流す)。取り込んだ部品の単体検査(`R4M_IMPORTED_SKIPS`)は、
        # それぞれの検査に残し、ここからは外す。
        step(["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "integrate_guard_contract", "--",
             *[argument for module in R4M_IMPORTED_SKIPS for argument in ("--skip", module)]], env=env)
    steps.finish()


def r4r_map(env, folder):
    """R4R の対応表(旧テスト 46 件 → Rust の単体テスト)を、この機械で流す一覧と照らす。"""
    test = ["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "r4r_contract", "--"]
    listed = folder / "r4r-list.txt"
    ignored = folder / "r4r-ignored.txt"
    listed.write_text(run([*test, "--list"], env=env, capture=True) + "\n", encoding="utf-8")
    ignored.write_text(run([*test, "--list", "--ignored"], env=env, capture=True) + "\n", encoding="utf-8")
    run([sys.executable, "-B", ROOT / "native/ci/check_r4r.py", "--map-list", listed, "--map-ignored", ignored])


def reproduce(name, work):
    target, machine = target_config(name)
    before = identity()
    if not before["rustc"].startswith("rustc " + TOOLCHAIN + " "):
        raise ValueError(f"Rust {TOOLCHAIN} が必要です")
    stage = Path(tempfile.mkdtemp(prefix=name + "-", dir=work))
    tools_before = None
    for number in (1, 2):
        # Cargo の出力先は必ず空にする。成果物の取り出し後にその出力先を消す。
        with tempfile.TemporaryDirectory(prefix=f"build-{number}-", dir=work) as temporary:
            env = build_environment(Path(temporary), name)
            details = tool_record(name, env)
            if tools_before is not None and details != tools_before:
                raise ValueError("2 回のビルドで道具の記録が変わりました")
            tools_before = details
            run(["cargo", "build", "--release", "--locked", "-p", "dev-workflow-cli", "--bin", "dev-workflow",
                 *[item for name in EXAMPLES for item in ("--example", name)], "--target", target], env=env)
            (stage / str(number)).mkdir()
            for filename in CI_BINARIES:
                source = Path(temporary) / target / "release" / (f"examples/{filename}" if filename in EXAMPLES else filename)
                destination = stage / str(number) / filename
                shutil.copyfile(source, destination)
                destination.chmod(0o755)
                if machine is not None:
                    check_static_elf(destination, machine)
    # 2 回のビルドのバイト列が同じことは、4 機種とも確かめる(s3d・r4g・r4e・r4a-rest・implement-guard の比較のジョブは
    # 1 回目だけで比べる。#516。r4c は 2 回とも比べる。同じ形にするかは #525)。
    # R4X-1(#545)の implement-agent の比較のジョブも、2 本が同じことを確かめてから 1 回目だけで比べる。
    for filename in CI_BINARIES:
        run(["cmp", stage / "1" / filename, stage / "2" / filename])
    if identity() != before:
        raise ValueError("ビルド中にソース・依存・Rust の記録が変わりました")
    record = {**before, "targets": {target: tools_before}, "files": {
        relative: sha256(stage / relative) for relative in BUILD_FILES
    }}
    write_json(stage / "record.json", record)
    return stage


def probe(binary):
    env = {**os.environ, "DEV_WORKFLOW_TEST_NATIVE_BINARY": str(binary)}
    run_each("probe", [(checker, lambda checker=checker: run([sys.executable, "-B", ROOT / "native/ci" / checker], env=env))
                       for checker in ("check_probe.py", "check_resolve_task_dir.py")])


def r4b_probe(fixture):
    run([sys.executable, "-B", ROOT / "native/ci/check_r4b.py", "--fixture", fixture])


def r4r_probe(fixture):
    run([sys.executable, "-B", ROOT / "native/ci/check_r4r.py", "--fixture", fixture])


def r4g_probe(fixture):
    """R4G の専用比較。Linux は strace の記録と、/proc を隠す組(利用者の名前空間)を必須にする(--require-strace・
    --require-userns)。既存テストが一時フォルダの下に作る
    AF_UNIX のソケットのパスは Mac で103バイトまでなので、短い一時フォルダを TMPDIR に渡す。"""
    linux = platform.system() == "Linux"
    with tempfile.TemporaryDirectory(prefix="r4g", dir="/tmp") as temporary:
        env = {**os.environ, "TMPDIR": temporary}
        run([sys.executable, "-B", ROOT / "native/ci/check_r4g.py", "--fixture", fixture,
             *(["--require-strace", "--require-userns"] if linux else [])], env=env, timeout=R4G_TIMEOUT)


def loop_state_probe(fixture):
    run_each("loop-state", [(checker, lambda checker=checker: run([sys.executable, "-B", ROOT / "native/ci" / checker, "--fixture", fixture]))
                            for checker in ("check_loop_state.py", "test_loop_state.py")])


def r4a_rest_probe(fixture, selftest=True):
    """R4A 残り 5 本の専用比較。旧版は、この Python(CI の setup-python の 3.10.11)で動かす(`$R4A_REST_PYTHON`)。
    接続待ちが 1 件でも残れば失敗にする(`--strict-pending`)。未実施は、固定の一覧(Linux 以外の OS で確かめられない case)の
    とおりのときだけ終了 0 で、成功には数えず件数を出す。一覧と違う未実施・cc が無い・差込みの効きの期待違いは失敗(0 以外)。"""
    python = sys.executable
    env = {**os.environ, "R4A_REST_PYTHON": python}
    command = [python, "-B", ROOT / "native/ci/check_r4a_rest.py", "--fixture", fixture, "--strict-pending"]
    if not selftest:
        command.append("--no-selftest")  # 比較器の自己検査を省く入口。今の CI のジョブは比較が 1 回なので使わない(#516 で 2 回目の比較をやめた)
    run(command, env=env)


def same_builds(folder, filename):
    """2 回目の比較の代わりに、2 本のビルドが同じことを確かめる(#516)。違えば run が例外で止まる。"""
    run(["cmp", folder / "1" / filename, folder / "2" / filename])


def r4a_rest_build(name, downloads, work):
    """build の後の機種ごとの必須ジョブ: 2 回のビルドが同じことを確かめてから、1 回目の専用 example を比べる(#516)。"""
    target_config(name)  # 同じ OS・CPU の機械でだけ流す
    folder, _ = extract_build(name, downloads, work)
    same_builds(folder, "r4a_rest_contract")
    r4a_rest_probe(folder / "1" / "r4a_rest_contract", selftest=True)


R4A_REST_UNIVERSAL_PLATFORMS = ("macos-x86_64", "macos-arm64")


def r4a_rest_universal(name, downloads, work):
    """combine の後の Mac 2 機種の必須ジョブ: 署名後の Mac 共通の実行物を、各 CPU で比べる(署名し直さない)。"""
    if name not in R4A_REST_UNIVERSAL_PLATFORMS:
        raise ValueError("r4a-rest-universal は Mac の 2 機種で実行してください")
    target_config(name)  # 同じ OS・CPU の機械でだけ流す
    folder, _ = extract_universal(downloads, work)
    fixture = folder / "r4a_rest_contract"
    run(["codesign", "--verify", "--strict", "--verbose=2", fixture])
    if sorted(run(["lipo", "-archs", fixture], capture=True).split()) != ["arm64", "x86_64"]:
        raise ValueError("Mac の最終ファイルの CPU が違います")
    r4a_rest_probe(fixture)


def adopt_probe(fixture, diff_snapshot_fixture, env=None, *, require_userns=False):
    # --evidence: 機種で変わる旧版の診断の生出力を、この機種のログへ残す(固定期待は証拠を見てから作る)。
    # --diff-snapshot-fixture: 同じ成果物の diff_snapshot_contract(argv[0] で入る子のモードの基準)。
    # env: 旧版の事前検査(bash と GNU の道具)を動かす PATH(S3D と同じ道具の準備の後)。
    # --require-userns: Linux の CI では、/proc を隠す組(利用者の名前空間)を作れなければ、未実施にせず失敗にする
    # (R4G と同じ。prepare_r4c が AppArmor の制限を外すので、作れる前提)。手元とほかの機械は未実施のまま。
    command = [sys.executable, "-B", ROOT / "native/ci/check_adopt_candidate.py", "--fixture", fixture,
               "--diff-snapshot-fixture", diff_snapshot_fixture, "--evidence"]
    if require_userns:
        command.append("--require-userns")
    run(command, env=env)


def read_record(folder):
    record = read_json(folder / "record.json")
    current = identity()
    if any(record.get(key) != value for key, value in current.items()):
        raise ValueError("転送された成果物のビルド元が一致しません")
    expected = set(UNIVERSAL_FILES if record.get("signing") else BUILD_FILES)
    actual = {str(p.relative_to(folder)) for p in folder.rglob("*") if not p.is_dir()}
    if actual != expected | {"record.json"} or set(record["files"]) != expected:
        raise ValueError("転送された実行ファイルの一覧が一致しません")
    for relative, digest in record["files"].items():
        if sha256(folder / relative) != digest or (folder / relative).stat().st_mode & 0o777 != 0o755:
            raise ValueError("転送された実行ファイルのハッシュまたは権限が違います")
    return record


def probe_builds(folder):
    """1 本目と 2 本目のビルドのそれぞれに、4 つの比較を順に流す。"""
    run_each("build-probe", [
        (f"{name}({number} 回目のビルド)", lambda check=check, number=number, filename=filename: check(folder / f"{number}/{filename}"))
        for number in (1, 2) for name, check, filename in (
            ("probe", probe, "dev-workflow"), ("R4B", r4b_probe, "r4b_contract"), ("R4R", r4r_probe, "r4r_contract"),
            ("loop-state", loop_state_probe, "loop_state_fixture"))])


# 操作 build を 3 つに分けた物(#603)。後ろのジョブが、品質の検査と比較の終わりを待たずに tar を受け取れるようにする。
# build-only・quality・build-probe を合わせると、build と同じ検査になる。
def build_only(name, work):
    """2 回のビルドが同じことを確かめ(reproduce)、記録と照らしてから tar を作る。"""
    stage = reproduce(name, work)
    read_record(stage)
    pack_tar(stage, work / (name + ".tar"), [*BUILD_FILES, "record.json"])
    print(f"2 回のビルド: {stage}")


def build_probe(name, downloads, work):
    """build-only の tar を受け取り、記録と照らしてから、2 本のビルドを比べる。"""
    target_config(name)
    folder, _ = extract_build(name, downloads, work)
    probe_builds(folder)


def extract_build(name, downloads, work):
    parent = Path(tempfile.mkdtemp(prefix="received-", dir=work))
    folder = unpack_tar(downloads / (name + ".tar"), parent / name, [*BUILD_FILES, "record.json"])
    return folder, read_record(folder)


def sign(path):
    run(["codesign", "--force", "--sign", "-", "--identifier", SIGN_ID, "--timestamp=none", path])
    run(["codesign", "--verify", "--strict", "--verbose=2", path])
    arches = run(["lipo", "-archs", path], capture=True).split()
    if sorted(arches) != ["arm64", "x86_64"]:
        raise ValueError("Mac の最終ファイルに 2 種類の CPU がありません")


def combine(downloads, work):
    left, left_info = extract_build("macos-x86_64", downloads, work)
    right, right_info = extract_build("macos-arm64", downloads, work)
    stage = Path(tempfile.mkdtemp(prefix="universal-", dir=work))
    outputs = {}
    for filename in CI_BINARIES:
        files=[]
        for number in (1, 2):
            output = stage / str(number) / filename
            output.parent.mkdir(exist_ok=True)
            run(["lipo", "-create", left / str(number) / filename, right / str(number) / filename, "-output", output])
            output.chmod(0o755)
            sign(output)
            files.append(output)
        run(["cmp", *files])
        outputs[filename]=files[0]
    record = {**identity(), "targets": {**left_info["targets"], **right_info["targets"]},
              "signing": {"identifier": SIGN_ID, "timestamp": "none", "identity": "ad-hoc",
                          "codesign_sha256": sha256(Path(shutil.which("codesign"))),
                          "macos": run(["sw_vers"], capture=True),
                          "xcode": run(["xcodebuild", "-version"], capture=True)},
              "files": {name: sha256(path) for name,path in outputs.items()}}
    for name,path in outputs.items():
        shutil.copy2(path, stage / name)
    write_json(stage / "record.json", record)
    pack_tar(stage, work / "macos-universal.tar", [*UNIVERSAL_FILES, "record.json"])


def extract_universal(downloads, work):
    parent = Path(tempfile.mkdtemp(prefix="received-macos-", dir=work))
    folder = unpack_tar(downloads / "macos-universal.tar", parent / "bundle", [*UNIVERSAL_FILES, "record.json"])
    return folder, read_record(folder)


def verify_universal(downloads, work):
    folder, _ = extract_universal(downloads, work)
    for filename in CI_BINARIES:
        run(["codesign", "--verify", "--strict", "--verbose=2", folder / filename])
        if sorted(run(["lipo", "-archs", folder / filename], capture=True).split()) != ["arm64", "x86_64"]:
            raise ValueError("Mac の最終ファイルの CPU が違います")
    # 署名後の同じ4実行物を、各CPUの必須ジョブで検査する。
    run_each("verify-universal", [
        ("probe", lambda: probe(folder / "dev-workflow")),
        ("R4B", lambda: r4b_probe(folder / "r4b_contract")),
        ("R4R", lambda: r4r_probe(folder / "r4r_contract")),
        ("loop-state", lambda: loop_state_probe(folder / "loop_state_fixture"))])


# S3D(#472)の比較は、build と verify-universal の時間の枠に入らないので、別のジョブで流す。
S3D_UNIVERSAL_PLATFORMS = ("macos-x86_64", "macos-arm64")


def s3d(name, downloads, work):
    """build の tar を受け取り、2 本が同じことを確かめ、型検査の記録を作ってから、1 回目の diff_snapshot_contract で全体を比較する(#516)。"""
    target_config(name)
    s3d_ci.prepare_tools(name, work)
    folder, _ = extract_build(name, downloads, work)
    same_builds(folder, "diff_snapshot_contract")
    report = s3d_ci.typed_report(name, work, root=ROOT, build_environment=build_environment, run=run)
    s3d_ci.probe(folder / "1" / "diff_snapshot_contract", report, work, root=ROOT)


def s3d_universal(name, downloads, work):
    """署名後の Mac の tar を受け取り、署名と CPU を確かめてから、この機械の CPU で全体を比較する。"""
    if name not in S3D_UNIVERSAL_PLATFORMS:
        raise ValueError("s3d-universal は Mac の 2 機種で実行してください")
    target_config(name)
    s3d_ci.prepare_tools(name, work)
    folder, _ = extract_universal(downloads, work)
    fixture = folder / "diff_snapshot_contract"
    run(["codesign", "--verify", "--strict", "--verbose=2", fixture])
    if sorted(run(["lipo", "-archs", fixture], capture=True).split()) != ["arm64", "x86_64"]:
        raise ValueError("Mac の最終ファイルの CPU が違います")
    report = s3d_ci.typed_report(name, work, root=ROOT, build_environment=build_environment, run=run)
    s3d_ci.probe(fixture, report, work, root=ROOT)


def prepare_r4c(name, work):
    """R4C の比較の準備。旧 adopt は Git があるケースで旧 diff-snapshot.sh を bash で動かすので、S3D と同じ道具の準備
    (Mac は brew の bash・GNU の道具・git-lfs)と GNU の道具だけの PATH を使う。Linux は、/proc を隠す組
    (利用者の名前空間)を GitHub の Ubuntu 24.04 の AppArmor の制限から外す。返す環境は比較器へ渡す。"""
    s3d_ci.prepare_tools(name, work)
    if name.startswith("linux-") and R4G_USERNS_RESTRICT.exists() and R4G_USERNS_RESTRICT.read_text(encoding="ascii").strip() != "0":
        run(["sudo", "sysctl", "-w", "kernel.apparmor_restrict_unprivileged_userns=0"])
    return s3d_ci.environment(work)


def r4c(platform, downloads, work):
    """R4C の比較。build の 2 回分の実行物を、build とは別のジョブで検査する(CI の時間を分けるため)。"""
    env = prepare_r4c(platform, work)
    folder, _ = extract_build(platform, downloads, work)
    run_each("r4c", [(f"{number} 回目のビルド", lambda number=number: adopt_probe(
        folder / f"{number}/adopt_candidate_contract", folder / f"{number}/diff_snapshot_contract", env,
        require_userns=platform.startswith("linux-"))) for number in (1, 2)])


def r4c_universal(platform, downloads, work):
    """R4C の比較。署名後の Mac 共通の実行物を、各 CPU のジョブで検査する。"""
    env = prepare_r4c(platform, work)
    folder, _ = extract_universal(downloads, work)
    adopt_probe(folder / "adopt_candidate_contract", folder / "diff_snapshot_contract", env)


# S2E(#470)の比較は、build と verify-universal の時間の枠に入らないので、別のジョブ(s2e・s2e-universal)で流す
# (2026-11-12 12:59 の決定)。1 回の比較の上限(内側の上限)は、ジョブの上限より先に効くように決める(S3D と同じ形):
# 内側の上限 × 比較の回数 + 準備(約 5 分)< ジョブの上限(s2e は 50 × 2 + 5 < 120 分、s2e-universal は 50 + 5 < 60 分)。
# 50 分の根拠: docs/testing.md の記録の倍率は、R4E が手元の 40〜60 秒に対し CI の Mac x86_64 が 315 秒(約 5.3〜7.9 倍。
# CI の Linux x86_64 の 98 秒に対し 3.2 倍)、R4A の残りが Mac x86_64 298.8 秒 / Linux x86_64 117.1 秒 = 2.55 倍。
# 手元の Mac の経路の模擬 326 秒に 5.3〜7.9 倍を当てると 1 回約 29〜43 分(推測)で、35 分では足りないおそれがある。
# ジョブの上限は既存の build(120 分)・verify-universal(60 分)と同じ枠にした。CI の実測で見直す(native/ci/README.md の S2E の節)。
S2E_TIMEOUT = 3000
S2E_UNIVERSAL_PLATFORMS = ("macos-x86_64", "macos-arm64")


def s2e_probe(fixture, selftest=True):
    """S2E の専用比較(check_s2e.py)。模擬の合格(終了コード 3)は合格にしない(環境変数 S2E_SIMULATE_MAC は渡さず、
    各機種の比較器の終了コード 0 の『S2E: 合格』だけを合格にする)。Mac で動かない項目は、比較器が Linux だけの印で外す。
    selftest=False は比較器自身の検査(約 186 秒)を省く(s2e の 2 回目の比較。省いたことは比較器の出力に出る)。"""
    env = {key: value for key, value in os.environ.items() if key != "S2E_SIMULATE_MAC"}
    command = [sys.executable, "-B", ROOT / "native/ci/check_s2e.py", "--fixture", fixture]
    if not selftest:
        command.append("--no-selftest")
    run(command, env=env, timeout=S2E_TIMEOUT)


def s2e(name, downloads, work):
    """build の tar を受け取り、2 回のビルドの s2e_contract のそれぞれで比較する。"""
    target_config(name)
    folder, _ = extract_build(name, downloads, work)
    run_each("s2e", [(f"{number} 回目のビルド", lambda number=number: s2e_probe(folder / str(number) / "s2e_contract", selftest=number == 1))
                     for number in (1, 2)])


def s2e_universal(name, downloads, work):
    """署名後の Mac の tar を受け取り、署名と CPU を確かめてから、s2e_contract で比較する。"""
    if name not in S2E_UNIVERSAL_PLATFORMS:
        raise ValueError("s2e-universal は Mac の 2 機種で実行してください")
    target_config(name)
    folder, _ = extract_universal(downloads, work)
    fixture = folder / "s2e_contract"
    run(["codesign", "--verify", "--strict", "--verbose=2", fixture])
    if sorted(run(["lipo", "-archs", fixture], capture=True).split()) != ["arm64", "x86_64"]:
        raise ValueError("Mac の最終ファイルの CPU が違います")
    s2e_probe(fixture)


# R4H(#548・#549・#550)の比較は、build と verify-universal の時間の枠に入らないので、別のジョブ(r4h・r4h-universal)で流す
# (2026-11-12 12:59 の決定)。1 つのジョブの中で、R4H-2 → R4H-3 → R4H-1 の順に 1 回ずつ流す(#516 の形)。下の 3 つは、build.py が
# 比較器の起動の全体(比較器自身の検査を含む)に掛ける内側の上限。
# - R4H2_TIMEOUT: 4 分(check_r4h2.py の内側の期限は 220 秒)。
# - R4H3_TIMEOUT: 10 分(check_r4h3.py の内側の期限は 570 秒)。
# - R4H_TIMEOUT: R4H-1 の 25 分。比較器は、通常の場面を流す間だけ、起動から 25 分の期限(check_r4h.py の INNER_TIMEOUT)を見て
#   止まる。CI の 6 機種のジョブ全体の実測が最長 5 分 50 秒だったので、R4H-3 を足すときに 35 分から下げた(35 分は、CI の実測が
#   無いときに、手元の最長 238 秒の 8 倍で見積もった値)。
# 4 + 10 + 25 + 準備(約 5 分)= 44 分 < ジョブの上限 50 分(check_workflow.py の R4H_TIMEOUTS)。
R4H2_TIMEOUT = 4 * 60
R4H3_TIMEOUT = 10 * 60
R4H_TIMEOUT = 25 * 60
R4H_UNIVERSAL_PLATFORMS = ("macos-x86_64", "macos-arm64")
# 比較器の差を認めた場面(地域設定の場面)が必須にする地域設定。
R4H_LOCALE = "en_US.UTF-8"


def r4h_locale_available():
    probe = subprocess.run([sys.executable, "-I", "-c", "import locale, sys; locale.setlocale(locale.LC_CTYPE, sys.argv[1])", R4H_LOCALE],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    return probe.returncode == 0


def r4h_prepare(name):
    """R4H-1 の比較の準備(r4h・r4h-universal のジョブの始めだけ。build・reproduce・distribution では行わない)。
    Linux は、比較器が `/etc/localtime` を差し替える利用者とマウントの名前空間のため、GitHub の Ubuntu 24.04 が AppArmor で
    止めている利用者の名前空間を許す(R4G と同じ)。地域設定 en_US.UTF-8 が無ければ作る。"""
    target_config(name)  # 同じ OS・CPU の機械でだけ流す
    if not name.startswith("linux-"):
        return
    if R4G_USERNS_RESTRICT.exists() and R4G_USERNS_RESTRICT.read_text(encoding="ascii").strip() != "0":
        run(["sudo", "sysctl", "-w", "kernel.apparmor_restrict_unprivileged_userns=0"])
    if not r4h_locale_available():
        run(["sudo", "locale-gen", R4H_LOCALE])


def r4h_probe(fixture):
    """R4H-2(check_r4h2.py)→ R4H-3(check_r4h3.py)→ R4H-1(check_r4h.py)の順に、専用の比較を流す。どれも比較器自身の検査を
    含む。1 つが失敗しても残りを流し、最後に失敗にする。R4H-1 の Linux は、`/etc/localtime` を差し替える名前空間を作れなければ
    未実施にせず失敗にする(--require-userns)。最後の行が `R4H-2: 合格`・`R4H-3: 合格`・`R4H-1: 合格` で、どれも終了 0 のときだけ合格。"""
    linux = platform.system() == "Linux"
    run_each("r4h", [(unit, lambda checker=checker, extra=extra, limit=limit: run(
        [sys.executable, "-B", ROOT / "native/ci" / checker, "--fixture", fixture, *extra], timeout=limit)) for unit, checker, extra, limit in (
            ("R4H-2", "check_r4h2.py", [], R4H2_TIMEOUT), ("R4H-3", "check_r4h3.py", [], R4H3_TIMEOUT),
            ("R4H-1", "check_r4h.py", ["--require-userns"] if linux else [], R4H_TIMEOUT))])


def r4h(name, downloads, work):
    """build の tar を受け取り、2 本が同じことを確かめてから、1 回目の r4h_contract で比較する(#516)。"""
    r4h_prepare(name)
    folder, _ = extract_build(name, downloads, work)
    same_builds(folder, "r4h_contract")
    r4h_probe(folder / "1" / "r4h_contract")


def r4h_universal(name, downloads, work):
    """署名後の Mac の tar を受け取り、署名と CPU を確かめてから、r4h_contract で比較する。"""
    if name not in R4H_UNIVERSAL_PLATFORMS:
        raise ValueError("r4h-universal は Mac の 2 機種で実行してください")
    r4h_prepare(name)
    folder, _ = extract_universal(downloads, work)
    fixture = folder / "r4h_contract"
    run(["codesign", "--verify", "--strict", "--verbose=2", fixture])
    if sorted(run(["lipo", "-archs", fixture], capture=True).split()) != ["arm64", "x86_64"]:
        raise ValueError("Mac の最終ファイルの CPU が違います")
    r4h_probe(fixture)


# D2(#542)の製品の実行ファイルでの比較も、build と verify-universal の時間の枠に入れず、別のジョブ(d2・d2-universal)で流す
# (2026-11-12 12:59 の決定)。d2 は Linux の 2 機種で、build の 2 本が同じことを確かめてから 1 回目の製品で、S2E(直接の形)・
# S2L・新しい読み込み器を経た起動(check_d2.py。memfd を使うので Linux だけ)を比べる。d2-universal は署名後の Mac 共通の
# 製品で、直接の形と loop-state だけを比べる。隠しの reader を使う S2E の項目は、同じ tar の s2e_contract のまま流す。
# 上限は S3D の形(内側の上限の和 + 準備〈約 5 分〉< ジョブの上限)。d2 は S2E の 50 分 + S2L の 30 分(run の既定)+ D2 の 20 分
# + 5 分 = 105 < 120 分、d2-universal は 50 + 30 + 5 = 85 < 90 分。d2 は、読み込み器を経た形の S2E の比較(`--form held`。30 分)も流すので、
# 50 + 30 + 30 + 20 + 5 = 135 < 150 分にする。手元と CI の時間の記録は docs/testing.md に置く。
D2_PLATFORMS = ("linux-x86_64", "linux-arm64")
D2_UNIVERSAL_PLATFORMS = ("macos-x86_64", "macos-arm64")
D2_TIMEOUT = 1200
D2_HELD_TIMEOUT = 1800


def d2_probe(product, s2e_fixture, *, linux):
    """製品の実行ファイル(DEV_WORKFLOW_TEST_NATIVE_BINARY)で、S2E の直接の形・S2L・(Linux だけ)D2 の比較を流す。
    S2E の比較器自身の検査は s2e ジョブで流すので省く。S2E の Mac の経路の模擬の変数は渡さない。"""
    env = {key: value for key, value in os.environ.items() if key != "S2E_SIMULATE_MAC"}
    env["DEV_WORKFLOW_TEST_NATIVE_BINARY"] = str(product)
    s2e = [sys.executable, "-B", ROOT / "native/ci/check_s2e.py", "--fixture", s2e_fixture, "--product"]
    calls = [("S2E の直接の形", lambda: run([*s2e, "--no-selftest"], env=env, timeout=S2E_TIMEOUT))]
    if linux:
        # 読み込み器を経た形(新しい読み込み器を経た製品の environment-guard-held と、loop.sh の py environment-run の形)。memfd を使うので Linux だけ。
        calls.append(("S2E の読み込み器を経た形", lambda: run([*s2e, "--form", "held", "--no-selftest"], env=env, timeout=D2_HELD_TIMEOUT)))
    calls.append(("S2L", lambda: run([sys.executable, "-B", ROOT / "native/ci/check_loop_state.py", "--product"], env=env)))
    if linux:
        calls.append(("D2", lambda: run([sys.executable, "-B", ROOT / "native/ci/check_d2.py"], env=env, timeout=D2_TIMEOUT)))
    run_each("d2", calls)


def d2(name, downloads, work):
    """build の tar を受け取り、2 本の製品が同じことを確かめてから、1 回目の製品で比べる(Linux の 2 機種)。"""
    if name not in D2_PLATFORMS:
        raise ValueError("d2 は Linux の 2 機種で実行してください(新しい読み込み器は memfd を使う)")
    target_config(name)
    folder, _ = extract_build(name, downloads, work)
    same_builds(folder, "dev-workflow")
    d2_probe(folder / "1" / "dev-workflow", folder / "1" / "s2e_contract", linux=True)


def d2_universal(name, downloads, work):
    """署名後の Mac 共通の tar を受け取り、署名と CPU を確かめてから、製品の直接の形と loop-state を比べる。"""
    if name not in D2_UNIVERSAL_PLATFORMS:
        raise ValueError("d2-universal は Mac の 2 機種で実行してください")
    target_config(name)
    folder, _ = extract_universal(downloads, work)
    for filename in ("dev-workflow", "s2e_contract"):
        run(["codesign", "--verify", "--strict", "--verbose=2", folder / filename])
        if sorted(run(["lipo", "-archs", folder / filename], capture=True).split()) != ["arm64", "x86_64"]:
            raise ValueError("Mac の最終ファイルの CPU が違います")
    d2_probe(folder / "dev-workflow", folder / "s2e_contract", linux=False)


# D3(#626)の製品の implement-guard と diff-snapshot の比較も、別のジョブで流す。配る実行ファイルそのもの(Linux は build の 1 回目、
# Mac は署名後の共通の物)を使う。d3-guard・d3-guard-universal は S3I の比較器 3 本と、共通入口を経た形の比較(check_d3.py)、
# d3-snapshot・d3-snapshot-universal は S3D の比較の全件を流す。どれも検査専用の実行ファイルのジョブとは別で、そちらも残す。
# 上限は内側の上限の和 + 準備 < ジョブの上限(check_workflow.py の D3_TIMEOUTS)。
D3_PLATFORMS = ("linux-x86_64", "linux-arm64")
D3_UNIVERSAL_PLATFORMS = ("macos-x86_64", "macos-arm64")
D3_GUARD_CHECKERS = ("check_implement_guard.py", "check_implement_guard_take.py", "check_implement_guard_compare.py")
D3_TIMEOUT = 1200
D3_UNIVERSAL_TIMEOUT = 3000     # Intel の Mac の実測は 1,643 秒(run 53164201472・607 項目・4 つずつ並べた)


def d3_guard_probe(name, product, work):
    """製品の implement-guard を S3I の 3 本の比較器で比べ、その後に共通入口を経た形(check_d3.py)を比べる。
    Mac の bash 4 以上は、3 本を今までと同じ道具で流し終えてから用意する。"""
    linux = name.startswith("linux-")
    env = {**os.environ, "DEV_WORKFLOW_TEST_NATIVE_BINARY": str(product)}
    calls = []
    for checker in D3_GUARD_CHECKERS:
        args = [sys.executable, "-B", ROOT / "native/ci" / checker, "--product", "--scope", "full" if linux else "signed"]
        if linux and checker != "check_implement_guard.py":
            args.append("--require-strace")
        calls.append((checker, lambda args=args: run(
            args, env=env, timeout=IMPLEMENT_GUARD_COMPARE_TIMEOUT if linux else IMPLEMENT_GUARD_COMPARE_UNIVERSAL_TIMEOUT)))

    def entry():
        s3d_ci.prepare_tools(name, work)
        run([sys.executable, "-B", ROOT / "native/ci/check_d3.py", "--parallel"],
            env={**s3d_ci.environment(work), "DEV_WORKFLOW_TEST_NATIVE_BINARY": str(product)},
            timeout=D3_TIMEOUT if linux else D3_UNIVERSAL_TIMEOUT)
    run_each("d3-guard", [*calls, ("check_d3.py", entry)])


def d3_linux_product(command, name, downloads, work):
    if name not in D3_PLATFORMS:
        raise ValueError(f"{command} は Linux の 2 機種で実行してください(配らない Mac の CPU ごとの物では流さない)")
    target_config(name)
    folder, _ = extract_build(name, downloads, work)
    same_builds(folder, "dev-workflow")
    return folder / "1" / "dev-workflow"


def d3_mac_product(command, name, downloads, work):
    if name not in D3_UNIVERSAL_PLATFORMS:
        raise ValueError(f"{command} は Mac の 2 機種で実行してください")
    target_config(name)
    folder, _ = extract_universal(downloads, work)
    product = folder / "dev-workflow"
    run(["codesign", "--verify", "--strict", "--verbose=2", product])
    if sorted(run(["lipo", "-archs", product], capture=True).split()) != ["arm64", "x86_64"]:
        raise ValueError("Mac の最終ファイルの CPU が違います")
    return product


def d3_guard(name, downloads, work):
    """配る Linux の実行ファイルで、implement-guard の比較 3 本と、共通入口を経た形を比べる。"""
    d3_guard_probe(name, d3_linux_product("d3-guard", name, downloads, work), work)


def d3_guard_universal(name, downloads, work):
    """配る Mac 共通の実行ファイルで、d3-guard と同じ比較を流す。"""
    d3_guard_probe(name, d3_mac_product("d3-guard-universal", name, downloads, work), work)


def d3_snapshot_probe(name, product, work):
    """製品の diff-snapshot で、S3D の比較の全件を流す。"""
    s3d_ci.prepare_tools(name, work)
    report = s3d_ci.typed_report(name, work, root=ROOT, build_environment=build_environment, run=run)
    s3d_ci.probe(product, report, work, root=ROOT, product=True)


def d3_snapshot(name, downloads, work):
    """配る Linux の実行ファイルで、diff-snapshot の比較の全件を流す。"""
    d3_snapshot_probe(name, d3_linux_product("d3-snapshot", name, downloads, work), work)


def d3_snapshot_universal(name, downloads, work):
    """配る Mac 共通の実行ファイルで、diff-snapshot の比較の全件を流す。"""
    d3_snapshot_probe(name, d3_mac_product("d3-snapshot-universal", name, downloads, work), work)


def package(downloads, work):
    binaries, targets = [], {}
    for name in ("linux-x86_64", "linux-arm64"):
        folder, record = extract_build(name, downloads, work)
        for filename in CI_BINARIES:
            run(["cmp", folder / "1" / filename, folder / "2" / filename])
            check_static_elf(folder / "1" / filename, TARGETS[name][3])
        binaries.append(folder / "1/dev-workflow")
        targets.update(record["targets"])
    folder, record = extract_universal(downloads, work)
    binaries.append(folder / "dev-workflow")
    targets.update(record["targets"])
    metadata = {**identity(), "targets": targets, "signing": record["signing"], "ci": {
        "run_id": os.environ["GITHUB_RUN_ID"],
        "run_url": f"{os.environ['GITHUB_SERVER_URL']}/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{os.environ['GITHUB_RUN_ID']}",
    }}
    parent = Path(tempfile.mkdtemp(prefix="distribution-", dir=work))
    bundle = make_dist(binaries, metadata, parent / "bundle")
    pack_tar(bundle, work / "native-dist.tar", [*BINARY_PATHS, "SHA256SUMS", "build-info.json"])


# R4U(#480)の比較は、build と verify-universal の時間の枠に入れず、別のジョブ r4u で流す(2026-11-12 12:59 の
# 決定)。build の成果物は受け取らず、ジョブの中で検査用の実行物(cargo test の check_links)を作る。
R4U_LEGACY_PYTHON = "3.10.11"
R4U_COMMAND = ("cargo", "test", "--locked", "-p", "dev-workflow-cli", "--test", "check_links", "--", "--r4u-compare")


def r4u(name, work):
    """Rust 1.99.1 と本家 3.10.11 の Python を確かめ、その Python を R4U_PYTHON に渡して R4U の比較を流す。"""
    target_config(name)
    rustc = run(["rustc", "--version"], capture=True)
    if not rustc.startswith("rustc " + TOOLCHAIN + " "):
        raise ValueError(f"R4U の比較は Rust {TOOLCHAIN} が必要です: {rustc}")
    implementation, version = platform.python_implementation(), platform.python_version()
    if implementation != "CPython" or version != R4U_LEGACY_PYTHON:
        raise ValueError(f"R4U の旧版用の Python は CPython {R4U_LEGACY_PYTHON} が必要です: {implementation} {version}")
    with tempfile.TemporaryDirectory(prefix="r4u-", dir=work) as temporary:
        env = build_environment(Path(temporary), name)
        env["R4U_PYTHON"] = sys.executable
        run(list(R4U_COMMAND), env=env)


# R4J(#498)の比較も、build と verify-universal の時間の枠に入れず、別のジョブ r4j で流す(2026-11-12 12:59 の決定)。
# r4u と同じく、build の成果物は受け取らず、ジョブの中で検査用の実行物(cargo test の issue_body)を作る。
# ジョブの上限 30 分 = 比較 1 回の上限 20 分(tests/issue_body.rs の --r4j-compare の全体の 1200 秒。自己検査
# test_r4j.py は比較器と同時に流れて同じ上限の中)+ 準備とビルド約 7 分(R4U のジョブの全体が最も長い機械で
# 3 分 21 秒〈run 43157591744〉の約 2 倍の見込み。未確認)+ 余裕 3 分。Linux と Mac の実測は README の r4j の節に書く。
R4J_LEGACY_PYTHON = "3.10.11"
R4J_COMMAND = ("cargo", "test", "--locked", "-p", "dev-workflow-cli", "--test", "issue_body", "--", "--r4j-compare")


def r4j(name, work):
    """Rust 1.99.1 と本家 3.10.11 の Python を確かめ、その Python を R4J_PYTHON に渡して R4J の比較を流す。"""
    target_config(name)
    rustc = run(["rustc", "--version"], capture=True)
    if not rustc.startswith("rustc " + TOOLCHAIN + " "):
        raise ValueError(f"R4J の比較は Rust {TOOLCHAIN} が必要です: {rustc}")
    implementation, version = platform.python_implementation(), platform.python_version()
    if implementation != "CPython" or version != R4J_LEGACY_PYTHON:
        raise ValueError(f"R4J の旧版用の Python は CPython {R4J_LEGACY_PYTHON} が必要です: {implementation} {version}")
    with tempfile.TemporaryDirectory(prefix="r4j-", dir=work) as temporary:
        env = build_environment(Path(temporary), name)
        env["R4J_PYTHON"] = sys.executable
        run(list(R4J_COMMAND), env=env)


# R4K(#588)の比較も、build と verify-universal の時間の枠に入れず、別のジョブ(r4k・r4k-universal)で流す(2026-11-12 12:59 の決定)。
# ジョブの上限(check_workflow.py の R4K_TIMEOUTS)の式: 比較の上限 10 分 × 1 回(#516 の形)+ 準備 3 分 + 余り 2 分 = 15 分。
# 比較の上限は、Mac の実機での最長 279 秒(Intel。2026-12-27)の 2 倍を、5 分単位に切り上げた値。準備の実測は 41〜68 秒(成果物の受け取りは含まない)。
R4K_PREPARE_MINUTES = 3
R4K_SPARE_MINUTES = 2
R4K_TIMEOUT = 10 * 60
R4K_UNIVERSAL_PLATFORMS = ("macos-x86_64", "macos-arm64")


def r4k_probe(fixture):
    """R4K の専用比較(check_implementer_choice.py。始めに自己検査 test_implementer_choice.py を流す)。旧版は、この Python
    (CI の setup-python の 3.10.11 と、prepare が入れる PyYAML 6.0.3)で動かす。範囲を狭める引数は渡さない。"""
    run([sys.executable, "-B", ROOT / "native/ci/check_implementer_choice.py", "--fixture", fixture], timeout=R4K_TIMEOUT)


def r4k(name, downloads, work):
    """build の tar を受け取り、2 本が同じことを確かめてから、1 回目の implementer_choice_contract で比較する(#516)。"""
    target_config(name)  # 同じ OS・CPU の機械でだけ流す
    folder, _ = extract_build(name, downloads, work)
    same_builds(folder, "implementer_choice_contract")
    r4k_probe(folder / "1" / "implementer_choice_contract")


def r4k_universal(name, downloads, work):
    """署名後の Mac の tar を受け取り、署名と CPU を確かめてから、implementer_choice_contract で比較する。"""
    if name not in R4K_UNIVERSAL_PLATFORMS:
        raise ValueError("r4k-universal は Mac の 2 機種で実行してください")
    target_config(name)
    folder, _ = extract_universal(downloads, work)
    fixture = folder / "implementer_choice_contract"
    run(["codesign", "--verify", "--strict", "--verbose=2", fixture])
    if sorted(run(["lipo", "-archs", fixture], capture=True).split()) != ["arm64", "x86_64"]:
        raise ValueError("Mac の最終ファイルの CPU が違います")
    r4k_probe(fixture)


# R4G(#479)の比較は、build と verify-universal の時間の枠に入らないので、別のジョブ(r4g・r4g-universal)で流す
# (2026-11-12 12:59 の決定)。build に残すのは、r4g_contract のビルド(tar に入れる)と example の単体検査だけ。
R4G_UNIVERSAL_PLATFORMS = ("macos-x86_64", "macos-arm64")


def r4g_prepare(name):
    """機械を確かめ、Linux では strace と利用者の名前空間を用意する(比較器は Linux で両方を必須にする)。"""
    target_config(name)
    if name.startswith("linux-"):
        prepare_r4g_linux()


def r4g(name, downloads, work):
    """build の tar を受け取り、2 本が同じことを確かめてから、1 回目の r4g_contract で比較する(#516)。"""
    r4g_prepare(name)
    folder, _ = extract_build(name, downloads, work)
    same_builds(folder, "r4g_contract")
    r4g_probe(folder / "1" / "r4g_contract")


def r4g_universal(name, downloads, work):
    """署名後の Mac の tar を受け取り、署名と CPU を確かめてから、r4g_contract で比較する。"""
    if name not in R4G_UNIVERSAL_PLATFORMS:
        raise ValueError("r4g-universal は Mac の 2 機種で実行してください")
    r4g_prepare(name)
    folder, _ = extract_universal(downloads, work)
    fixture = folder / "r4g_contract"
    run(["codesign", "--verify", "--strict", "--verbose=2", fixture])
    if sorted(run(["lipo", "-archs", fixture], capture=True).split()) != ["arm64", "x86_64"]:
        raise ValueError("Mac の最終ファイルの CPU が違います")
    r4g_probe(fixture)


# R4P(#601・#602)の比較は、build と verify-universal の時間の枠に入れず、別のジョブ(r4p・r4p-universal)で流す
# (2026-11-12 12:59 の決定)。どちらも、2 本の比較器(比較器自身の検査を含む)を 1 回ずつ、続けて流す。追加の道具は要らない。
# R4P_TIMEOUT は、build.py が 2 本の起動の合計に掛ける上限(比較器の内側の期限は、これより短い 1020 秒と 660 秒)。
# ジョブの上限(分)は check_workflow.py の `R4P_TIMEOUTS` にあり、この上限と準備の時間を足した値より大きくする。
R4P_TIMEOUT = 1080
R4P_UNIVERSAL_PLATFORMS = ("macos-x86_64", "macos-arm64")


def r4p_probe(fixture):
    """R4P-1(check_loop_permission.py)と R4P-2(check_loop_permission_git.py)の専用比較。比較器自身の検査を含む。Mac の場面と
    件数は、比較器が OS を見て選ぶ。どちらも終了 0(最後の行が `R4P: 合格`・`R4P-2: 合格`)のときだけ合格。"""
    deadline = time.monotonic() + R4P_TIMEOUT
    run_each("r4p", [(checker, lambda checker=checker: run([sys.executable, "-B", ROOT / "native/ci" / checker, "--fixture", fixture],
                                                           timeout=max(1, deadline - time.monotonic())))
                     for checker in ("check_loop_permission.py", "check_loop_permission_git.py")])


def r4p(name, downloads, work):
    """build の tar を受け取り、2 本が同じことを確かめてから、1 回目の loop_permission_contract で比較する(#516 の形)。"""
    target_config(name)  # 同じ OS・CPU の機械でだけ流す
    folder, _ = extract_build(name, downloads, work)
    same_builds(folder, "loop_permission_contract")
    r4p_probe(folder / "1" / "loop_permission_contract")


def r4p_universal(name, downloads, work):
    """署名後の Mac の tar を受け取り、署名と CPU を確かめてから、loop_permission_contract で比較する。"""
    if name not in R4P_UNIVERSAL_PLATFORMS:
        raise ValueError("r4p-universal は Mac の 2 機種で実行してください")
    target_config(name)
    folder, _ = extract_universal(downloads, work)
    fixture = folder / "loop_permission_contract"
    run(["codesign", "--verify", "--strict", "--verbose=2", fixture])
    if sorted(run(["lipo", "-archs", fixture], capture=True).split()) != ["arm64", "x86_64"]:
        raise ValueError("Mac の最終ファイルの CPU が違います")
    r4p_probe(fixture)


# R4L(#547)の比較は、build と verify-universal の時間の枠に入らないので、別のジョブ(r4l・r4l-universal)で流す。
# どちらのジョブも、比較器(自己検査を含む)を 1 回だけ流す。r4l は build の tar を受け取るだけで、ビルドはしない(Linux の strace の用意と、
# 2 本のビルドが同じことの確かめが足される)。r4l-universal は署名と CPU の確かめの後に、同じ比較器を流す(apt は使わない)。
# 比較器の 1 回の上限は 2400 秒。今の件数(2026-12-25)は、全事例が 1464 件、自己検査が 102 件。手元の Linux x86_64(musl の release)の実測は、
# 全事例が(足した 4 件を入れる前で)約 402 秒、自己検査が(88 件の時点で)200 秒で、合わせて 602 秒(上限は約 4.0 倍)。Mac は、Linux で Mac と同じ事例の集合
# (1068 件。今は 1088 件で、足した 20 件は数秒)を流した前の実測が 178 秒、純粋な自己検査が 61 件で 10 秒(今は 72 件)で、R4E で記録した倍率
# (CI の Mac x86_64 が手元の 5.3〜7.9 倍)の上限を当てると約 1530 秒(上限の約 64%。以前の 1800 秒では約 85% で近かったので上げた)。
# ジョブの上限(分)は check_workflow.py の `R4L_TIMEOUTS` にあり、この上限と準備の時間を足した値より大きくする。
# 実測の記録は docs/testing.md の R4L の節に書く。
R4L_TIMEOUT = 2400
R4L_UNIVERSAL_PLATFORMS = ("macos-x86_64", "macos-arm64")


def r4l_prepare(name):
    """機械を確かめ、Linux では strace を用意する(比較器は Linux で strace を必須にする。名前空間は使わない)。"""
    target_config(name)
    if name.startswith("linux-") and shutil.which("strace") is None:
        run(["sudo", "apt-get", "update"])
        run(["sudo", "apt-get", "install", "-y", "--no-install-recommends", "strace"])


def r4l_probe(fixture):
    """R4L の専用比較(check_loop_startup.py)。比較器は Python 3.10 系・root 以外で動かす(ジョブが Python 3.10.11 を前に置く)。
    比較器自身の検査は、いつも流す(`--no-selftest` は付けない。手元の短い確かめだけが付ける)。"""
    run([sys.executable, "-B", ROOT / "native/ci/check_loop_startup.py", "--fixture", fixture], env=dict(os.environ), timeout=R4L_TIMEOUT)


def r4l(name, downloads, work):
    """build の tar を受け取り、2 本が同じことを確かめてから、1 回目の loop_startup_contract で比較する(#516 の形)。"""
    r4l_prepare(name)
    folder, _ = extract_build(name, downloads, work)
    same_builds(folder, "loop_startup_contract")
    r4l_probe(folder / "1" / "loop_startup_contract")


def r4l_universal(name, downloads, work):
    """署名後の Mac の tar を受け取り、署名と CPU を確かめてから、loop_startup_contract で比較する。"""
    if name not in R4L_UNIVERSAL_PLATFORMS:
        raise ValueError("r4l-universal は Mac の 2 機種で実行してください")
    r4l_prepare(name)
    folder, _ = extract_universal(downloads, work)
    fixture = folder / "loop_startup_contract"
    run(["codesign", "--verify", "--strict", "--verbose=2", fixture])
    if sorted(run(["lipo", "-archs", fixture], capture=True).split()) != ["arm64", "x86_64"]:
        raise ValueError("Mac の最終ファイルの CPU が違います")
    r4l_probe(fixture)


# R4V(#590・#591・#592)の比較は、build と verify-universal に入れず、別のジョブ(r4v・r4v-universal)で流す。どちらのジョブも、
# 比較器を 1 回だけ流す(#516 の形)。
# Mac は 1 つのジョブに収まらないので、比較を分ける(`--part`)。r4v の Mac は thin、r4v-universal は universal で、Intel Mac はそれぞれを
# さらに分ける(数は比較器の PART_SPLITS)。1 つの機種の全部の本を合わせると全件になる(割り当ての表と、件の過不足の確かめは比較器に、
# native.yml の行の過不足の確かめは check_workflow.py にある)。Linux の r4v は分けずに全件を流す。
# 比較器自身の検査は、Mac では thin の 1 本目だけが流す。ほかの本は、同じ機種のその本に任せる(どれも必須のジョブなので、検査は減らない)。
# 内側の上限(比較器の INNER_TIMEOUT)の 40 分は、遅い方(Intel の thin)の約 1,520 秒の 1.5 倍の 38 分より長くした。1,520 秒は、全件の
# 実測(2026-12-28 の run 52163656135)を群ごとに足した計算値。外側は、内側が先に効くように 2 分長い 42 分にする。
# 42 + 準備(check_workflow.py の R4V_PREPARATION_MINUTES の 15 分)= 57 分 < ジョブの上限 60 分(同じファイルの R4V_TIMEOUTS)。
R4V_TIMEOUT = 42 * 60
R4V_UNIVERSAL_PLATFORMS = ("macos-x86_64", "macos-arm64")


def r4v_part(command, name, part):
    """native.yml の行の本の名前を、この機種で許された名前だけ通す。Linux の行には無い(空の文字で届く)ので、None(全件)にする。"""
    part = part or None
    allowed = check_workflow.r4v_parts(command, name)
    if part not in allowed:
        shown = "・".join(item or "なし(全件)" for item in allowed)
        raise ValueError(f"{command} の {name} で流せる本は {shown} です: {part or 'なし'}")
    return part


def r4v_prepare(name, work):
    """機械を確かめ、S3D・R4C と同じ道具を用意する(旧版が GNU の grep と bash を使う。Intel Mac は mac-tools の成果物〈#569〉)。
    返す環境は比較器へ渡す(Mac の比較器は、この PATH から道具を探す)。"""
    target_config(name)
    s3d_ci.prepare_tools(name, work)
    return s3d_ci.environment(work)


def r4v_probe(fixture, env, part):
    """R4V の専用比較(check_review_guard.py)。part は Mac の本の名前(thin・universal-1 など)で、None なら全件。
    ほかの絞り込みの引数は渡さない(固定の件数の照らしを含む。比較器自身の検査は、part が無いときと thin の 1 本目だけ流れる)。"""
    run([sys.executable, "-B", ROOT / "native/ci/check_review_guard.py", "--fixture", fixture, *(["--part", part] if part else [])],
        env=env, timeout=R4V_TIMEOUT)


def r4v(name, downloads, work, part=None):
    """build の tar を受け取り、2 本が同じことを確かめてから、1 回目の review_guard_contract で比較する(#516 の形)。"""
    part = r4v_part("r4v", name, part)
    env = r4v_prepare(name, work)
    folder, _ = extract_build(name, downloads, work)
    same_builds(folder, "review_guard_contract")
    r4v_probe(folder / "1" / "review_guard_contract", env, part)


def r4v_universal(name, downloads, work, part=None):
    """署名後の Mac の tar を受け取り、署名と CPU を確かめてから、review_guard_contract で比較する。"""
    if name not in R4V_UNIVERSAL_PLATFORMS:
        raise ValueError("r4v-universal は Mac の 2 機種で実行してください")
    part = r4v_part("r4v-universal", name, part)
    env = r4v_prepare(name, work)
    folder, _ = extract_universal(downloads, work)
    fixture = folder / "review_guard_contract"
    run(["codesign", "--verify", "--strict", "--verbose=2", fixture])
    if sorted(run(["lipo", "-archs", fixture], capture=True).split()) != ["arm64", "x86_64"]:
        raise ValueError("Mac の最終ファイルの CPU が違います")
    r4v_probe(fixture, env, part)


# R4M(#605)の比較は、build と verify-universal に入れず、別のジョブ(r4m・r4m-universal)で流す。どちらのジョブも、比較器を 1 回だけ
# 流す(#516 の形)。Linux は全件、Mac は 2 つのジョブとも同じ一覧の件(`--part mac`。OS で変わりうる件と各群の代表)を流す。
# 違うのは実行ファイルで、r4m は CPU ごとの物、r4m-universal は署名後の Mac 共通の物を使う。
# 上限は R4V と同じ値にした。内側の上限(比較器の INNER_TIMEOUT)の 40 分が先に効くように、外側は 42 分にする。
# 42 + 準備(check_workflow.py の R4M_PREPARATION_MINUTES の 15 分)= 57 分 < ジョブの上限 60 分(同じファイルの R4M_TIMEOUTS)。
# 目標は 1 本 15 分。Mac の比較の実測は、最長 1,440 秒(Intel・R4M-2 #606 の版)で、内側の上限は約 1.7 倍。r4m-universal は未実施。
R4M_TIMEOUT = 42 * 60
R4M_UNIVERSAL_PLATFORMS = ("macos-x86_64", "macos-arm64")


def r4m_prepare(name, work):
    """機械を確かめ、S3D・R4C・R4V と同じ道具を用意する(旧版が GNU の grep と bash を使う。Intel Mac は mac-tools の成果物〈#569〉)。
    返す環境は比較器へ渡す(Mac の比較器は、この PATH から道具を探す)。"""
    target_config(name)
    s3d_ci.prepare_tools(name, work)
    return s3d_ci.environment(work)


def r4m_probe(fixture, env, part):
    """R4M の専用比較(check_integrate_guard.py)。part は Mac の一覧(mac)で、None なら全件。
    ほかの絞り込みの引数は渡さない(固定の件数の照らしと、比較器自身の検査を含む)。"""
    run([sys.executable, "-B", ROOT / "native/ci/check_integrate_guard.py", "--fixture", fixture, *(["--part", part] if part else [])],
        env=env, timeout=R4M_TIMEOUT)


def r4m(name, downloads, work):
    """build の tar を受け取り、2 本が同じことを確かめてから、1 回目の integrate_guard_contract で比較する(#516 の形)。"""
    env = r4m_prepare(name, work)
    folder, _ = extract_build(name, downloads, work)
    same_builds(folder, "integrate_guard_contract")
    r4m_probe(folder / "1" / "integrate_guard_contract", env, "mac" if name in R4M_UNIVERSAL_PLATFORMS else None)


def r4m_universal(name, downloads, work):
    """署名後の Mac の tar を受け取り、署名と CPU を確かめてから、integrate_guard_contract で比較する。"""
    if name not in R4M_UNIVERSAL_PLATFORMS:
        raise ValueError("r4m-universal は Mac の 2 機種で実行してください")
    env = r4m_prepare(name, work)
    folder, _ = extract_universal(downloads, work)
    fixture = folder / "integrate_guard_contract"
    run(["codesign", "--verify", "--strict", "--verbose=2", fixture])
    if sorted(run(["lipo", "-archs", fixture], capture=True).split()) != ["arm64", "x86_64"]:
        raise ValueError("Mac の最終ファイルの CPU が違います")
    r4m_probe(fixture, env, "mac")


# R4E(#482)の比較は、build と verify-universal の時間の枠に入らないので、別のジョブで流す。
R4E_LEGACY_PYTHON = "3.10.11"
R4E_UNIVERSAL_PLATFORMS = ("macos-x86_64", "macos-arm64")


def r4e_strace(work):
    """Linux では strace を入れ、/bin/true の起動を記録できることを最初に確かめる。

    比較器も Linux では strace を必須にする(外部の道具を起動しないことの確かめ)。
    """
    run(["sudo", "apt-get", "update"])
    run(["sudo", "apt-get", "install", "-y", "strace"])
    folder = Path(tempfile.mkdtemp(prefix="r4e-strace-", dir=work))
    log = folder / "probe.txt"
    run(["strace", "-f", "-e", "trace=execve", "-o", log, "/bin/true"])
    if sum(b"execve(" in line for line in log.read_bytes().splitlines()) != 1:
        raise ValueError("strace の確かめで、/bin/true の execve が 1 行ではありません")


def r4e_legacy_venv(work):
    """旧版用の venv を、実行中の CPython 3.10.11 とハッシュつきの依存の一覧から作る。"""
    implementation, version = platform.python_implementation(), platform.python_version()
    if implementation != "CPython" or version != R4E_LEGACY_PYTHON:
        raise ValueError(f"R4E の旧版用の Python は CPython {R4E_LEGACY_PYTHON} が必要です: {implementation} {version}")
    folder = Path(tempfile.mkdtemp(prefix="r4e-venv-", dir=work))
    run([sys.executable, "-m", "venv", folder])
    python = folder / "bin/python"
    run([python, "-m", "pip", "install", "--no-deps", "--require-hashes",
         "-r", ROOT / "native/ci/r4e-requirements.txt"])
    return python


def r4e_prepare(name, work):
    """機械を確かめ、Linux では strace を確かめてから、旧版用の venv を作る。"""
    target_config(name)
    if name.startswith("linux-"):
        r4e_strace(work)
    return r4e_legacy_venv(work)


def r4e_probe(fixture, python, work):
    """check_r4e.py の比較を必須で流す。最後の行(合格: <件数> 件…)は CI の記録に残る。"""
    temporary = Path(tempfile.mkdtemp(prefix="r4e-compare-", dir=work))
    run([sys.executable, "-B", ROOT / "native/ci/check_r4e.py", "--fixture", fixture,
         "--legacy-python", python, "--temp-parent", temporary])


def r4e(name, downloads, work):
    """build の tar を受け取り、2 本が同じことを確かめてから、1 回目の r4e_contract で比較する(#516)。"""
    python = r4e_prepare(name, work)
    folder, _ = extract_build(name, downloads, work)
    same_builds(folder, "r4e_contract")
    r4e_probe(folder / "1" / "r4e_contract", python, work)


def r4e_universal(name, downloads, work):
    """署名後の Mac の tar を受け取り、署名と CPU を確かめてから、r4e_contract で比較する。"""
    if name not in R4E_UNIVERSAL_PLATFORMS:
        raise ValueError("r4e-universal は Mac の 2 機種で実行してください")
    python = r4e_prepare(name, work)
    folder, _ = extract_universal(downloads, work)
    fixture = folder / "r4e_contract"
    run(["codesign", "--verify", "--strict", "--verbose=2", fixture])
    if sorted(run(["lipo", "-archs", fixture], capture=True).split()) != ["arm64", "x86_64"]:
        raise ValueError("Mac の最終ファイルの CPU が違います")
    r4e_probe(fixture, python, work)


# S3I-A(#474)の比較も、build と verify-universal の時間の枠に入らないので、別のジョブで流す。
IMPLEMENT_GUARD_UNIVERSAL_PLATFORMS = ("macos-x86_64", "macos-arm64")


def implement_guard_probe(fixture, scope=None):
    """check_implement_guard.py の比較を必須で流す。結果の行は CI の記録に残る。"""
    args = [sys.executable, "-B", ROOT / "native/ci/check_implement_guard.py", "--fixture", fixture]
    if scope is not None:
        args += ["--scope", scope]
    run(args)


def implement_guard(name, downloads, work):
    """build の tar を受け取り、2 本が同じことを確かめてから、1 本目の implement_guard_contract で比較する(#516)。

    strace は入れない(実行機に無いか ptrace が使えなければ、比較器がその確かめを未実施と記録する)。
    """
    target_config(name)
    folder, _ = extract_build(name, downloads, work)
    same_builds(folder, "implement_guard_contract")
    implement_guard_probe(folder / "1" / "implement_guard_contract")


def implement_guard_universal(name, downloads, work):
    """署名後の Mac の tar を受け取り、署名と CPU を確かめてから、範囲 signed で比較する。"""
    if name not in IMPLEMENT_GUARD_UNIVERSAL_PLATFORMS:
        raise ValueError("implement-guard-universal は Mac の 2 機種で実行してください")
    target_config(name)
    folder, _ = extract_universal(downloads, work)
    fixture = folder / "implement_guard_contract"
    run(["codesign", "--verify", "--strict", "--verbose=2", fixture])
    if sorted(run(["lipo", "-archs", fixture], capture=True).split()) != ["arm64", "x86_64"]:
        raise ValueError("Mac の最終ファイルの CPU が違います")
    implement_guard_probe(fixture, "signed")


# S3I-B(#475)の take の比較も、build と verify-universal の時間の枠に入らないので、別のジョブ
# (implement-guard-take・implement-guard-take-universal)で流す。Linux では strace の確かめを必須にする
# (CI の Linux には strace がある。根拠: S3I-A の CI の run 45901198855 の implement-guard〈linux-x86_64〉の log に
# 「S3I-A: strace: 3 件」)。
IMPLEMENT_GUARD_TAKE_UNIVERSAL_PLATFORMS = ("macos-x86_64", "macos-arm64")
# 比較 1 回の上限(秒)。手元の基準の容器で 984〜1,150 秒。ジョブの上限(60 分)より先に効く。
IMPLEMENT_GUARD_TAKE_TIMEOUT = 3000


def implement_guard_take_probe(fixture, scope=None, require_strace=False):
    """check_implement_guard_take.py の比較を必須で流す。結果の行は CI の記録に残る。"""
    args = [sys.executable, "-B", ROOT / "native/ci/check_implement_guard_take.py", "--fixture", fixture]
    if scope is not None:
        args += ["--scope", scope]
    if require_strace:
        args.append("--require-strace")
    run(args, timeout=IMPLEMENT_GUARD_TAKE_TIMEOUT)


def implement_guard_take(name, downloads, work):
    """build の tar を受け取り、2 本が同じことを確かめてから、1 本目の implement_guard_contract で take を比較する。"""
    target_config(name)
    folder, _ = extract_build(name, downloads, work)
    same_builds(folder, "implement_guard_contract")
    implement_guard_take_probe(folder / "1" / "implement_guard_contract", require_strace=name.startswith("linux-"))


def implement_guard_take_universal(name, downloads, work):
    """署名後の Mac の tar を受け取り、署名と CPU を確かめてから、範囲 signed で take を比較する。"""
    if name not in IMPLEMENT_GUARD_TAKE_UNIVERSAL_PLATFORMS:
        raise ValueError("implement-guard-take-universal は Mac の 2 機種で実行してください")
    target_config(name)
    folder, _ = extract_universal(downloads, work)
    fixture = folder / "implement_guard_contract"
    run(["codesign", "--verify", "--strict", "--verbose=2", fixture])
    if sorted(run(["lipo", "-archs", fixture], capture=True).split()) != ["arm64", "x86_64"]:
        raise ValueError("Mac の最終ファイルの CPU が違います")
    implement_guard_take_probe(fixture, "signed")


# S3I-C(#476)の config-check と compare の比較も、別のジョブ(implement-guard-compare・
# implement-guard-compare-universal)で流す。Linux は範囲 full で strace の確かめを必須にし、Mac は範囲 mac で流す。
IMPLEMENT_GUARD_COMPARE_UNIVERSAL_PLATFORMS = ("macos-x86_64", "macos-arm64")
# 比較 1 回の上限(秒)。ジョブの上限(60 分と 20 分)より先に効く。
IMPLEMENT_GUARD_COMPARE_TIMEOUT = 3000
IMPLEMENT_GUARD_COMPARE_UNIVERSAL_TIMEOUT = 900


def implement_guard_compare_probe(fixture, scope, require_strace=False):
    """check_implement_guard_compare.py の比較を必須で流す。結果の行は CI の記録に残る。"""
    args = [sys.executable, "-B", ROOT / "native/ci/check_implement_guard_compare.py", "--fixture", fixture, "--scope", scope]
    if require_strace:
        args.append("--require-strace")
    run(args, timeout=IMPLEMENT_GUARD_COMPARE_UNIVERSAL_TIMEOUT if scope == "signed" else IMPLEMENT_GUARD_COMPARE_TIMEOUT)


def implement_guard_compare(name, downloads, work):
    """build の tar を受け取り、2 本が同じことを確かめてから、1 本目の implement_guard_contract で config-check と compare を比較する。"""
    target_config(name)
    folder, _ = extract_build(name, downloads, work)
    same_builds(folder, "implement_guard_contract")
    linux = name.startswith("linux-")
    implement_guard_compare_probe(folder / "1" / "implement_guard_contract", "full" if linux else "mac", require_strace=linux)


def implement_guard_compare_universal(name, downloads, work):
    """署名後の Mac の tar を受け取り、署名と CPU を確かめてから、範囲 signed で config-check と compare を比較する。"""
    if name not in IMPLEMENT_GUARD_COMPARE_UNIVERSAL_PLATFORMS:
        raise ValueError("implement-guard-compare-universal は Mac の 2 機種で実行してください")
    target_config(name)
    folder, _ = extract_universal(downloads, work)
    fixture = folder / "implement_guard_contract"
    run(["codesign", "--verify", "--strict", "--verbose=2", fixture])
    if sorted(run(["lipo", "-archs", fixture], capture=True).split()) != ["arm64", "x86_64"]:
        raise ValueError("Mac の最終ファイルの CPU が違います")
    implement_guard_compare_probe(fixture, "signed")


# R4X-1(#545)の比較も、build と verify-universal の時間の枠に入らないので、別のジョブで流す。
IMPLEMENT_AGENT_UNIVERSAL_PLATFORMS = ("macos-x86_64", "macos-arm64")
# 比較器が Linux の範囲 full で使う道具: 日本語の包み(bash・coreutils・libc の翻訳ファイル)と strace と、時刻帯のデータ
# (R4X-2。`right/` は tzdata-legacy にある)。
REVIEW_AGENT_LINUX_PACKAGES = (*s3d_ci.JAPANESE_PACKAGES, "strace", "tzdata", "tzdata-legacy")
# R4X-1・R4X-2 は、フランス語の訳(`»` のように `?` にならない字がある)も使う。R4X-4 の比較では入れない(`LANGUAGE=fr:ja` の
# ケースが、フランス語の翻訳ファイルの無い機械を前提にしているため)。
IMPLEMENT_AGENT_LINUX_PACKAGES = (*REVIEW_AGENT_LINUX_PACKAGES, "language-pack-fr", "language-pack-fr-base")
IMPLEMENT_AGENT_ZONES = (("Asia/Tokyo", "tzdata"), ("right/Asia/Tokyo", "tzdata-legacy"))


def implement_agent_missing(french=True):
    """Linux の範囲 full の比較に要るもので、足りないものの一覧(空なら揃っている)。french はフランス語の訳も要るか。"""
    missing = []
    listed = subprocess.run(["locale", "-a"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False).stdout
    if not any(name.lower() in (b"ja_jp.utf8", b"ja_jp.utf-8") for name in listed.split()):
        missing.append("ja_JP.UTF-8 の locale")
    if french and not any(name.lower() in (b"fr_fr.utf8", b"fr_fr.utf-8") for name in listed.split()):
        missing.append("fr_FR.UTF-8 の locale")
    for language, label, domains in (("ja", "日本語", ("bash", "coreutils", "libc")),
                                     ("fr", "フランス語", ("coreutils", "libc") if french else ())):
        for domain in domains:
            if not any(Path(folder, language, "LC_MESSAGES", domain + ".mo").is_file()
                       for folder in ("/usr/share/locale", "/usr/share/locale-langpack")):
                missing.append(f"{domain} の{label}の翻訳ファイル")
    for tool in ("strace", "localedef", "cc"):
        if shutil.which(tool) is None:
            missing.append(tool)
    for zone, package in IMPLEMENT_AGENT_ZONES:
        if not Path("/usr/share/zoneinfo", zone).is_file():
            missing.append(f"{package} の時刻帯のデータ {zone}")
    return missing


def implement_agent_prepare(name, french=True):
    """機械を確かめ、Linux では比較の前に、日本語(french ならフランス語も)の包みと strace と時刻帯のデータを入れる
    (S3D の s3d_ci.py と同じ形)。"""
    target_config(name)
    if not name.startswith("linux-"):
        return
    if implement_agent_missing(french):
        run(["sudo", "apt-get", "update"])
        run(["sudo", "apt-get", "install", "-y", *(IMPLEMENT_AGENT_LINUX_PACKAGES if french else REVIEW_AGENT_LINUX_PACKAGES)])
    missing = implement_agent_missing(french)
    if missing:
        raise ValueError("R4X-1 の比較に要るものを用意できません: " + ", ".join(missing))


# 比較器の最後の行(Linux の範囲 full は、未実施 0 件でなければ合格にしない。R4G の --require-strace と同じ趣旨)。
IMPLEMENT_AGENT_FULL_LINE = re.compile(r"^合格: [0-9]+ 件\(未実施 0 件\)$")
# 比較器の内側の上限は、ジョブの上限(check_workflow.py の R4X1_TIMEOUTS。1 か所だけに置く)から、準備に見込む時間と
# 後始末の余りを引いて決める。どのジョブでも「内側の上限 + 準備 < ジョブの上限」になる(test_native_ci.py が確かめる)。
# 準備は、取り出し・Python の用意・tar の取得と展開・2 本の cmp と、Linux の日本語の包みと strace の apt-get。
# run 46088618352 では、比較の工程の前までが最長 68 秒(Mac。日本語の包みは入れない)。Linux は最長 22 秒に包みの
# 約 16 秒を足して約 38 秒。どちらも 2 分に収まる。
# 余りの 1 分は、比較の後の自己検査(test_implement_agent*.py。Linux は Mac の経路の模擬を含めて、4 CPU で約 20 秒)とジョブの
# 後始末に充てる。
# 内側の上限は、implement-agent が (30 − 2 − 1) × 60 = 1620 秒、implement-agent-universal が (15 − 2 − 1) × 60 = 720 秒。どちらも、
# 2 つの比較器を合わせた時間(基準の容器を 4 CPU・2 CPU に絞った回)の 2 倍より長い(docs/testing.md の R4X-3 の節)。
IMPLEMENT_AGENT_PREPARE_MINUTES = 2
IMPLEMENT_AGENT_SPARE_MINUTES = 1


# 流す比較器(単位の名前, ファイル)。R4X-3(#566)は、新しいジョブを足さずに、同じジョブの中で後に流す。
IMPLEMENT_AGENT_CHECKERS = (("R4X-1・R4X-2", "check_implement_agent.py"), ("R4X-3", "check_implement_agent_run.py"))


def implement_agent_timeout(job):
    """ジョブ job("implement-agent" か "implement-agent-universal")の、2 つの比較器を合わせた内側の上限(秒)。"""
    minutes = check_workflow.R4X1_TIMEOUTS[job] - IMPLEMENT_AGENT_PREPARE_MINUTES - IMPLEMENT_AGENT_SPARE_MINUTES
    if minutes <= 0:
        raise ValueError(f"{job} のジョブの上限が、準備と余りの分より短い")
    return minutes * 60


def implement_agent_probe(fixture, scope=None, *, linux=False, job="implement-agent"):
    """2 つの比較器(check_implement_agent.py と、R4X-3 の check_implement_agent_run.py)を必須で流す。最後の行
    (合格: <件数> 件…)は CI の記録に残る。Linux の機種では、最後の行が `未実施 0 件` であることも確かめる。
    内側の上限は 2 つの合計に当てる(2 つ目には、1 つ目が使った残りを渡す)。"""
    # Mac の経路の模擬(R4X1_SIMULATE_MAC=1)は手元の確かめだけに使う。CI の比較には渡さない(合格に数えないため)。
    env = {key: value for key, value in os.environ.items() if key != "R4X1_SIMULATE_MAC"}
    deadline = time.monotonic() + implement_agent_timeout(job)

    def compare(unit, checker):
        args = [sys.executable, "-B", ROOT / "native/ci" / checker, "--fixture", fixture]
        if scope is not None:
            args += ["--scope", scope]
        output = stream_command(args, env=env, timeout=max(deadline - time.monotonic(), 1), join_timeout=10)
        lines = [line for line in output.splitlines() if line.strip()]
        if linux and (not lines or not IMPLEMENT_AGENT_FULL_LINE.match(lines[-1])):
            raise ValueError(f"{unit} の比較の最後の行が「合格: <N> 件(未実施 0 件)」でない: " + (lines[-1] if lines else "(無い)"))
    calls = [(unit, lambda unit=unit, checker=checker: compare(unit, checker)) for unit, checker in IMPLEMENT_AGENT_CHECKERS]
    test_env = dict(env)
    if linux:
        # Linux の機種では、自己検査が、この実行物で Mac の経路の模擬も流す(test_implement_agent*.py)。
        test_env["R4X1_TEST_FIXTURE"] = str(fixture)
    calls.append(("自己検査", lambda: run([sys.executable, "-B", "-m", "unittest", "discover", "-s", ROOT / "native/ci", "-p", "test_implement_agent*.py"],
                                      env=test_env)))
    run_each(job, calls)


def implement_agent(name, downloads, work):
    """build の tar を受け取り、2 本が同じことを確かめてから、1 本目の implement_agent_contract で比較する(#516)。"""
    implement_agent_prepare(name)
    folder, _ = extract_build(name, downloads, work)
    same_builds(folder, "implement_agent_contract")
    implement_agent_probe(folder / "1" / "implement_agent_contract", linux=name.startswith("linux-"))


def implement_agent_universal(name, downloads, work):
    """署名後の Mac の tar を受け取り、署名と CPU を確かめてから、範囲 mac で比較する。"""
    if name not in IMPLEMENT_AGENT_UNIVERSAL_PLATFORMS:
        raise ValueError("implement-agent-universal は Mac の 2 機種で実行してください")
    implement_agent_prepare(name)
    folder, _ = extract_universal(downloads, work)
    fixture = folder / "implement_agent_contract"
    run(["codesign", "--verify", "--strict", "--verbose=2", fixture])
    if sorted(run(["lipo", "-archs", fixture], capture=True).split()) != ["arm64", "x86_64"]:
        raise ValueError("Mac の最終ファイルの CPU が違います")
    implement_agent_probe(fixture, "mac", job="implement-agent-universal")


# R4Q(#494)の比較も、build と verify-universal の時間の枠に入れず、別のジョブ r4q で流す(2026-11-12 12:59 の
# 決定)。build の成果物は受け取らず、ジョブの中で検査用の実行物(cargo test の r4q)を作る。Linux は配布と同じ
# musl の対象で作る。
R4Q_LEGACY_PYTHON = "3.10.11"
R4Q_COMMAND = ("cargo", "test", "--locked", "-p", "dev-workflow-cli", "--test", "r4q")
R4Q_COMPARE = ("--", "--r4q-compare")
# 比較の全体(組み立てと比較器と自己検査)の上限。ジョブ r4q の上限(仮に 60 分)の中に収める。
R4Q_TIMEOUT = 3300
# 旧版の動きに関わる標準ライブラリの .py の固定の一覧と、本家 3.10.11 の SHA-256(設計の「全コマンド共通の決定の
# 当て方」の 22:26 の項)。比較器(native/ci/check_r4q.py)もこの表を読む(1 か所にだけ置く)。
# - 一覧の決め方: 本家のソース(Python-3.10.11.tgz)から作った 3.10.11 で、旧版の 2 本(--help・監督・anchor・
#   引数の誤り)と、importlib で読んだ check-process.py の run_command(linux・posix)を -X importtime で流し、
#   読み込まれた標準ライブラリの .py を全部集めた(起動の site・_sitebuiltins を含む)。json.loads(bytes) の
#   文字コードの判定で読む encodings の utf_8_sig・utf_16・utf_32 を足した。外すのは、機械ごとに作られる
#   ファイル(_sysconfigdata_* など)と site-packages だけ(.py でない組み込み・frozen・拡張モジュールと、
#   ファイルの無い sitecustomize などは、そもそも一覧の対象にならない)。
# - SHA-256 は同じ 3.10.11 の lib/python3.10 で計り、ソースの Lib/ と同じ中身であることも確かめた。
R4Q_STDLIB_SHA256 = {
    "_collections_abc.py": "48560945f0f48a364ceff93de6e4cd2e2779b5effce505e70258506be4c67dba",
    "_compression.py": "3ad5d60627477a60939ee44fc1bb3a05dbe8fb52f0f75039b8f5d8f1a278b981",
    "_sitebuiltins.py": "b9388bc1d6d12ed6be12da420ab1feca40f99c0e33ec315d92b1e01cb69b25bc",
    "_weakrefset.py": "49fb432325ef836f89caa60e50b152eb6f32b700ed71fedcd4d56815723f77ba",
    "abc.py": "c702f783a7e81f9c37a1d22095c05360b11916d144d2730ff735c36f879523c5",
    "argparse.py": "a238b700513237e10d26056e42c5b4e42d4961ea70e15ebeef4c61c76615f004",
    "base64.py": "108aaee81d7b9d1ceeb5d64d299ad8b9f78b6358c14a34d29ea11389f676cc91",
    "bisect.py": "e5b2ff166f48a06e70ae831d8c9b47283fcd0c254306eee12d3dae9c55e11526",
    "bz2.py": "76ab3252924e71e859d7d90e8d3db13b6554975cfcac0fdadced4de7f8779330",
    "codecs.py": "166ffd0f0fe40631bb7adef898ebfe59c7fb9efeb25f635b0fd50b68e9353b6a",
    "collections/__init__.py": "5d7b9d899fb1407a614cb2ade46b6d2400ba797634e9fed7d770fc4b7e372760",
    "collections/abc.py": "9cb4208f99128a0489b6c8e6c61637617dd7d4250c59e065491957eda084dd10",
    "contextlib.py": "2e17d45cf3da698c9752c58a668c8a03d0ce2280fdffd6e352794a38a94d9f07",
    "copyreg.py": "65cc0a30e07e9768ff97c78391985459a237083dce0c9086abfb879dc517420b",
    "ctypes/__init__.py": "9b99fa34cb2c454490337a62a9d91f5828c1a4f1ac22d94d94fffea34a2d612e",
    "ctypes/_endian.py": "4c9944875236d4227e8fd80ca0439417870ef387a532403393da91bf7ff67e16",
    "encodings/__init__.py": "05f07fc2a0fbd9a9cc92aa7567df84f343ebbb17fc676432e108e127d81913df",
    "encodings/aliases.py": "6fdcc49ba23a0203ae6cf28e608f8e6297d7c4d77d52e651db3cb49b9564c6d2",
    "encodings/utf_16.py": "6c36257f7b8d214473560d195e71bccef0c69a53e1e52d2800b7a7890aad7e58",
    "encodings/utf_32.py": "2072eece5f6026ad2d3549ab193a9e38894ea15ca9d5b3cd408fd6b116acc0c2",
    "encodings/utf_8.py": "ba0cac060269583523ca9506473a755203037c57d466a11aa89a30a5f6756f3d",
    "encodings/utf_8_sig.py": "1ef3da8d8aa08149e7f274dc64dbfce2155da812e5258ca8e8f832428d3b5c2d",
    "enum.py": "59a62af0e129ae688f5549d6a273c51c5db80b534521f98dae2e4ceb485d9f75",
    "fnmatch.py": "8a47ad23c243c6af0314bca4fc59b077035b6074f1915b6fc2b7c00864a7c16d",
    "functools.py": "1604a69d2d60921502b375a8af0d662702abe625987b773637a34c09c76a8a25",
    "genericpath.py": "9d58ad64056a89f12258a62596c2073cd9e52b459dde152f710edc0cffcd865b",
    "gettext.py": "46c4d4e2e72bcd572e64bfbce15975d8054a65af167664c6da193773c38dd1ae",
    "hashlib.py": "9d56ebad0263a48ac94e0b2b7a3723625f2ff4dc7707d1156580e008d40bc790",
    "hmac.py": "a4790b3cfd1b58875879621dbe8f4c0a30fb50a8582045b0d5c1a712afc8c36b",
    "importlib/__init__.py": "49ad4fdc8139026f7f3773e3f50f09207ff6bd8e92a2c382545525235448e525",
    "importlib/_abc.py": "e24fa90513d1fd6e10df30dc28044dfcad857b88161c79de10f7109c18227e8d",
    "importlib/machinery.py": "b7b47efe3d95ae817e0c61d852682ddf8b8ce95aaf36ae4cf333e145416baf18",
    "importlib/util.py": "de645b9f6d595f5e415d117f4d04ce77f144ce5ad2a6477659a9b5547d54b9dd",
    "io.py": "ee094fcf87d17a3a25816c663b67bd8797dccc3eebabad5a23f6da162146a0a8",
    "json/__init__.py": "d5d41e2c29049515d295d81a6d40b4890fbec8d8482cfb401630f8ef2f77e4d5",
    "json/decoder.py": "9f02654649816145bc76f8c210a5fe3ba1de142d4d97a1c93105732e747c285b",
    "json/encoder.py": "06b881b824f71e95d72af4ab865de4c35553e791b6d959a125caac61401cc350",
    "json/scanner.py": "8604d9d03786d0d509abb49e9f069337278ea988c244069ae8ca2c89acc2cb08",
    "keyword.py": "afbe73afb68d32fa998e5ff3d081090deec457152470f5331cc2bd430a0e9d2a",
    "locale.py": "5f7e28c368751d372719e305a41ca76862f341b1de5d3163db7b2e3452848881",
    "lzma.py": "58fb9d2fdc8a8af7b25e218f17ea3b51bdfa53bdf40f440ab33c605974ca5c2e",
    "ntpath.py": "ad0799b417b2d0246869768bea784702c6838be1f2151ed99fa8132327f66387",
    "operator.py": "fd931e2bf493ddd239208b0c0a2249324602b48aabc984c85b7d8dcc4d99a17d",
    "os.py": "70e420e105d021d5ba2ec4d8a9b2131561db6d93e800e8580ddeb86cbd6959c3",
    "pathlib.py": "936f14a3ecc4ac5e896e4d673666d76b25a9d581f3b4c8d8d424e830fda2a69b",
    "posixpath.py": "2c770bac0680a5a180b1310102d14e1e120f2f2e8e47925b1574ec808cb8ad6d",
    "random.py": "ce80a2471965e64ae93caea14490f16850432e65dce87f15edfe25b6f562f8d1",
    "re.py": "018b1a2c70e8ef537cc328d1026afdeca5839392ce47235a7b8d22e1b788cdc7",
    "reprlib.py": "dc786fbc528e10bc6ea3c1fa84e4178e85c4f3c9b937a4b191546aec317e9cb9",
    "secrets.py": "695195792d0f738bbdcd22ab0493e787d7a167adb1ac453b2b400ce4ebf66842",
    "selectors.py": "b16e673c110fd6a362414308ef73ffc3c15125c87361333b309791735931040d",
    "shutil.py": "4cab312042bfca2f6ce26d7240b6762c64169f602b7d8c6629f601a956b43f1b",
    "signal.py": "6ae9e49fe09b607bc161fc80067de9763aa48f523567a34992f00be06057f00a",
    "site.py": "a92fc1de9082615bf4f3987e0be7b2bdaafe67aa6be4f59859a114485b7a0d09",
    "sre_compile.py": "800f4c7df096e10336cd54f1aa6382721d6fcb974669463fe67f7a9189e52407",
    "sre_constants.py": "6d5f1ff40e42f4be9b98899b58684dffcdb9c0ef1b3b942c17a3fcafc0bbcdc1",
    "sre_parse.py": "dad10892e970f3b9d0ad874d893edde31c0303e39ea5e2678935129e29128c2f",
    "stat.py": "052af0327eae6941b69b05c088b3e748f79995635f80ac4cc7125eb333eb4c77",
    "struct.py": "9c231f9497caf513a22dee8f790b07f969b0e45854a0bdd6dd84b492e08c2856",
    "subprocess.py": "53bb0d0780e166ef4ae94f3b2a817a8aae49a84d899db1f4c31f933d429057d6",
    "textwrap.py": "e1541a31ac906294f915cadd0d780e1e5b256dc1897b560cdaf3fbf46d104cf0",
    "threading.py": "a21926e636bec8c2e5579f3e79cce144c36379ef93c4596252af29970983553d",
    "types.py": "5e6c3b3380332249908d7907bc4c1102c0bf14076248c8244d03314f6b2e2078",
    "urllib/__init__.py": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    "urllib/parse.py": "1f840c8962b0cef795c67759bd80fe988bfb360e8841da66cb0929048514edad",
    "warnings.py": "b8e7748e4c67eb65cea5d3b3bd888d245771c0ebe63117f747189a55a9b622db",
}
# R4Q_PYTHON の Python の中で動かす調べ(標準ライブラリだけ。引数は調べるファイルの一覧の JSON)。
R4Q_PROBE = r"""
import hashlib, json, os, platform, signal, sys
base = os.path.dirname(os.__file__)
digest = {}
for name in json.loads(sys.argv[1]):
    try:
        with open(os.path.join(base, name), "rb") as stream:
            digest[name] = hashlib.sha256(stream.read()).hexdigest()
    except OSError:
        digest[name] = None
attributes = {"os.pidfd_open": hasattr(os, "pidfd_open"),
              "signal.pidfd_send_signal": hasattr(signal, "pidfd_send_signal")}
call = None
if all(attributes.values()):
    try:
        fd = os.pidfd_open(os.getpid())
        try:
            signal.pidfd_send_signal(fd, 0)
        finally:
            os.close(fd)
        call = "成功"
    except OSError as error:
        call = f"{type(error).__name__}: {error}"
print(json.dumps({"implementation": platform.python_implementation(), "version": platform.python_version(),
                  "executable": sys.executable, "stdlib": base, "sha256": digest, "pidfd": attributes,
                  "pidfd_call": call, "strerror": {str(number): os.strerror(number) for number in range(105, 109)}},
                 ensure_ascii=False))
"""


def r4q_python_report(python):
    """R4Q_PYTHON の Python を調べる(版・標準ライブラリの SHA-256・pidfd の有無と自分への呼出し・os.strerror)。"""
    try:
        done = subprocess.run([python, "-I", "-B", "-c", R4Q_PROBE, json.dumps(sorted(R4Q_STDLIB_SHA256))],
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError(f"R4Q の比較用の Python を起動できません({python}): {error}") from error
    if done.returncode != 0:
        raise ValueError(f"R4Q の比較用の Python を調べられません({python}): {done.stderr.decode(errors='replace')}")
    return json.loads(done.stdout.decode("utf-8"))


def r4q_mac_errno():
    """SDK の sys/errno.h の ELAST の行と SDK の版(Mac の ELAST の手がかり。合否は比較器が決める)。"""
    try:
        sdk = run(["xcrun", "--show-sdk-path"], capture=True)
        version = run(["xcrun", "--show-sdk-version"], capture=True)
    except (OSError, subprocess.SubprocessError) as error:
        return {"error": f"xcrun を使えない: {error}"}
    header = Path(sdk) / "usr/include/sys/errno.h"
    try:
        text = header.read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        return {"sdk": sdk, "version": version, "header": str(header), "error": f"読めない: {error}"}
    lines = [line.strip() for line in text.splitlines() if re.search(r"\bELAST\b", line)]
    return {"sdk": sdk, "version": version, "header": str(header), "lines": lines}


def r4q_check_python(name, python, report):
    """調べた結果をログへ出し、基準と違う所の一覧を返す(空なら比べてよい)。"""
    problems = []
    print(f"R4Q の比較用の Python: {python}", flush=True)
    print(f"  実装と版: {report['implementation']} {report['version']}(実体 {report['executable']})", flush=True)
    if report["implementation"] != "CPython" or report["version"] != R4Q_LEGACY_PYTHON:
        problems.append(f"CPython {R4Q_LEGACY_PYTHON} でない({report['implementation']} {report['version']})")
    print(f"  標準ライブラリ: {report['stdlib']}", flush=True)
    different = []
    for file, digest in R4Q_STDLIB_SHA256.items():
        actual = report["sha256"].get(file)
        if actual != digest:
            different.append(file)
            state = "無い" if actual is None else f"本家 3.10.11 と違う(sha256 {actual})"
            print(f"    {file}: {state}", flush=True)
    same = len(R4Q_STDLIB_SHA256) - len(different)
    print(f"  標準ライブラリの照合: {len(R4Q_STDLIB_SHA256)} 件中 {same} 件が本家 3.10.11 と同じ", flush=True)
    if different:
        problems.append(f"標準ライブラリの {len(different)} 件が本家 3.10.11 と違う({'・'.join(different)})")
    attributes = "・".join(f"{key} {'あり' if value else '無し'}" for key, value in report["pidfd"].items())
    print(f"  pidfd: {attributes}・自分への pidfd と signal 0: {report['pidfd_call'] or '呼ばない(無い)'}",
          flush=True)
    if name.startswith("linux-") and report["pidfd_call"] != "成功":
        problems.append("Linux で os.pidfd_open・signal.pidfd_send_signal を使えない")
    if name.startswith("macos-"):
        for number, text in report["strerror"].items():
            print(f"  os.strerror({number}): {text}", flush=True)
        errno_header = r4q_mac_errno()
        if "error" in errno_header:
            print(f"  SDK の sys/errno.h: {errno_header['error']}", flush=True)
        if "version" in errno_header:
            print(f"  SDK: {errno_header['version']}({errno_header['sdk']})", flush=True)
        for line in errno_header.get("lines", []):
            print(f"  {errno_header['header']} の ELAST の行: {line}", flush=True)
        if "lines" in errno_header and not errno_header["lines"]:
            print("  sys/errno.h に ELAST の行が無い", flush=True)
    return problems


def r4q_compare(command, env):
    print("+ " + " ".join(map(str, command)), file=sys.stderr, flush=True)
    subprocess.run(list(map(str, command)), cwd=ROOT / "native", env=env, check=True, stdin=subprocess.DEVNULL,
                   timeout=R4Q_TIMEOUT)


def r4q(name, work):
    """Rust 1.99.1 と本家 3.10.11 の Python を確かめ、その Python を R4Q_PYTHON に渡して R4Q の比較を流す。

    比べる Python は、環境変数 R4Q_PYTHON(作業機は本家のソースから作った 3.10.11 の絶対パス)、無ければこの
    スクリプトを動かす Python(CI は actions/setup-python の 3.10.11)。確かめの結果は、比較の前にログへ出す。
    """
    target, _ = target_config(name)
    rustc = run(["rustc", "--version"], capture=True)
    if not rustc.startswith("rustc " + TOOLCHAIN + " "):
        raise ValueError(f"R4Q の比較は Rust {TOOLCHAIN} が必要です: {rustc}")
    python = os.environ.get("R4Q_PYTHON") or sys.executable
    if not os.path.isabs(python):
        raise ValueError(f"R4Q_PYTHON は絶対パスで渡してください: {python}")
    problems = r4q_check_python(name, python, r4q_python_report(python))
    if problems:
        raise ValueError("R4Q の比較用の Python が基準と違います: " + "・".join(problems))
    with tempfile.TemporaryDirectory(prefix="r4q-", dir=work) as temporary:
        env = build_environment(Path(temporary), name)
        env["R4Q_PYTHON"] = python
        musl = ("--target", target) if name.startswith("linux-") else ()
        r4q_compare([*R4Q_COMMAND, *musl, *R4Q_COMPARE], env)


# R4N(#546)の比較も、build と verify-universal の時間の枠に入れず、別のジョブ(r4n・r4n-universal)で流す(2026-11-12 12:59 の決定)。
# ジョブの上限(check_workflow.py の R4N_TIMEOUTS)の式: 比較の上限 90 分 × 回数 1 回(#516 の形)+ 準備 5 分 + 余裕 15 分 = 110 分。
# 90 分の根拠(Native の run 51907012373・attempt 4・2026-12-26 の実測。自己検査を含む。表は native/ci/README.md の R4N の節):
#   - 比較の時間は、最も長い r4n の Mac x86_64 で 1,954.0 秒。90 分(5,400 秒)は約 2.8 倍。r4l の前例(実測の最長 954 秒に 2,400 秒)
#     は約 2.5 倍。
#   - 子の比較器の上限(check_r4n.py の worker_limit。`--jobs 3` で約 73 分)に、猶予 2 分と、自己検査と準備の見込み 10 分を足しても
#     約 85 分で、90 分より先に当たる(test_r4n.py が確かめる)。
R4N_TIMEOUT = 90 * 60
R4N_PREPARE_MINUTES = 5
R4N_SPARE_MINUTES = 15
# 比較器を分けて流す数の上限。CI の機械の CPU の数(4。Mac arm64 は 3)に合わせる。短い上限と信号の件は起動が遅れると
# 境目に近づくので、CPU の数より多くは流さない。
R4N_MAX_JOBS = 4
R4N_UNIVERSAL_PLATFORMS = ("macos-x86_64", "macos-arm64")


def r4n_jobs():
    """比較器の `--jobs`: この機械の CPU の数(R4N_MAX_JOBS まで)。"""
    return min(os.cpu_count() or 1, R4N_MAX_JOBS)


def r4n_prepare(name):
    """機械を確かめ、Linux では、比較器がネットワークの名前空間を作れるように、GitHub の Ubuntu 24.04 が AppArmor で
    止めている利用者の名前空間を許す(R4G・R4C と同じ。r4n のジョブの始めだけ)。"""
    target_config(name)  # 同じ OS・CPU の機械でだけ流す
    if name.startswith("linux-") and R4G_USERNS_RESTRICT.exists() and R4G_USERNS_RESTRICT.read_text(encoding="ascii").strip() != "0":
        run(["sudo", "sysctl", "-w", "kernel.apparmor_restrict_unprivileged_userns=0"])


def r4n_probe(fixture):
    """R4N の専用比較(check_r4n.py。比較の前に比較器の自己検査 test_r4n.py を流す)。旧版は、この Python
    (CI の setup-python の 3.10.11)で動かす。版と標準ライブラリが本家と違えば、比較器が止まる。
    Linux は、ネットワークの名前空間を作れなければ失敗にする(--require-netns。Mac には同じ仕組みが無いので付けない)。"""
    linux = platform.system() == "Linux"
    run([sys.executable, "-B", ROOT / "native/ci/check_r4n.py", "--binary", fixture, "--old-python", sys.executable,
         "--jobs", str(r4n_jobs()), *(["--require-netns"] if linux else [])], timeout=R4N_TIMEOUT)


def r4n(name, downloads, work):
    """build の tar を受け取り、2 本が同じことを確かめてから、1 回目の publish_guard_contract で比較する(#516)。"""
    r4n_prepare(name)
    folder, _ = extract_build(name, downloads, work)
    same_builds(folder, "publish_guard_contract")
    r4n_probe(folder / "1" / "publish_guard_contract")


def r4n_universal(name, downloads, work):
    """署名後の Mac の tar を受け取り、署名と CPU を確かめてから、publish_guard_contract で比較する。"""
    if name not in R4N_UNIVERSAL_PLATFORMS:
        raise ValueError("r4n-universal は Mac の 2 機種で実行してください")
    r4n_prepare(name)
    folder, _ = extract_universal(downloads, work)
    fixture = folder / "publish_guard_contract"
    run(["codesign", "--verify", "--strict", "--verbose=2", fixture])
    if sorted(run(["lipo", "-archs", fixture], capture=True).split()) != ["arm64", "x86_64"]:
        raise ValueError("Mac の最終ファイルの CPU が違います")
    r4n_probe(fixture)


# R4X-4(#567)の比較も、build と verify-universal の時間の枠に入れず、別のジョブで流す。準備(日本語の包み・strace・localedef・
# 時刻帯のデータ・Cコンパイラ)は R4X-1 と同じ物を使う(フランス語の包みだけは入れない)。
REVIEW_AGENT_UNIVERSAL_PLATFORMS = ("macos-x86_64", "macos-arm64")
# 字の扱いの突き合わせ(check_bash_text.py)が Linux で流す、基準の版の bash。
REVIEW_AGENT_BASH = "/usr/bin/bash"
# 同じ突き合わせが Mac で比べる、Mac の bash 5.2.21 で測った結果。CI の Mac では bash を組まない。
REVIEW_AGENT_MAC_TEXT = ROOT / "native/ci/review_agent_fixtures/mac_bash_text.json"
# 比較器の最後の行。Linux の範囲 full は未実施 0 件、字の扱いは不一致 0 件でなければ合格にしない。
REVIEW_AGENT_FULL_LINE = re.compile(r"^合格: [1-9][0-9]* 件\(未実施 0 件\)$")
REVIEW_AGENT_MAC_LINE = re.compile(r"^合格: [1-9][0-9]* 件\(未実施 [0-9]+ 件\)$")
REVIEW_AGENT_TEXT_LINE = re.compile(r"^合格: [1-9][0-9]* 件\(不一致 0 件\)$")
REVIEW_AGENT_GAWK_LINE = re.compile(r"^合格\(gawk\): 2 件\(不一致 0 件\)$")
# 旧版との比較器(単位の名前, ファイル)。
REVIEW_AGENT_CHECKERS = (("R4X-4", "check_review_agent.py"), ("R4X-5", "check_review_agent_run.py"))


# R4X-5(#568)の比較が旧版に渡す、本物の jq と awk の基準の版(比較器 check_review_agent_run.py の JQ_VERSION・MAWK_VERSION・GAWK_VERSION と同じ値)。
# jq の数の書き方と誤りの文は版で決まる。awk は mawk に固定する(CI の Linux の `awk` の先は gawk 5.2.1〈run 52324089580 で確認〉で、EUC-JP の設定では旧版の側の字を壊す)。
# gawk は、その 2 件の壊れ方を確かめる検査(--awk gawk)だけが使う。
REVIEW_AGENT_TOOL_VERSIONS = {"jq": "1.7.1-3ubuntu0.24.04.4", "libjq1": "1.7.1-3ubuntu0.24.04.4", "mawk": "1.3.4.20240123-1build1",
                              "gawk": "1:5.2.1-2ubuntu0.1"}


def review_agent_tools():
    """入っている jq・mawk・gawk の包みの版(名前 → 版。無ければ入れない)。"""
    listed = subprocess.run(["dpkg-query", "-W", "-f", "${Package} ${Version}\n", *REVIEW_AGENT_TOOL_VERSIONS],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False).stdout.decode()
    return dict(line.split(" ", 1) for line in listed.splitlines() if not line.endswith(" "))


def review_agent_prepare_tools():
    """Linux の比較の前に jq・mawk・gawk を入れ、基準の版であることを確かめる(CI の機械に初めから在る物は、版が古いか、無いことがある)。"""
    want = REVIEW_AGENT_TOOL_VERSIONS
    if review_agent_tools() != want:
        run(["sudo", "apt-get", "update"])
        run(["sudo", "apt-get", "install", "-y", *want])
    found = review_agent_tools()
    if found != want:
        raise ValueError(f"R4X-5 の比較に使う jq・mawk・gawk の版が基準と違います: {found}(基準 {want})")


def review_agent_prepare(name):
    """R4X-1 と同じ準備(フランス語の包みは入れない)と、Linux の jq・mawk・gawk。Linux は、突き合わせが標準の置き場を空にする名前空間(`unshare -rm`)の
    ため、GitHub の Ubuntu 24.04 が AppArmor で止めている利用者の名前空間も許す(R4G と同じ)。"""
    implement_agent_prepare(name, french=False)
    if name.startswith("linux-") and R4G_USERNS_RESTRICT.exists() \
            and R4G_USERNS_RESTRICT.read_text(encoding="ascii").strip() != "0":
        run(["sudo", "sysctl", "-w", "kernel.apparmor_restrict_unprivileged_userns=0"])
    if name.startswith("linux-"):
        review_agent_prepare_tools()


# 比較の後の 3 つの自己検査(実測は、CI の Linux arm64 で 410 秒、Mac x86_64 で 157 秒・arm64 で 39 秒。Linux x86_64 は未測定)と、
# ジョブの後始末に充てる分。
REVIEW_AGENT_SPARE_MINUTES = 10


def review_agent_timeout(job):
    """ジョブ job の 3 つの比較器(Linux は gawk の検査も)を合わせた内側の上限(秒)。ジョブの上限(check_workflow.py の R4X4_TIMEOUTS)から、準備と余りを引く。"""
    minutes = check_workflow.R4X4_TIMEOUTS[job] - IMPLEMENT_AGENT_PREPARE_MINUTES - REVIEW_AGENT_SPARE_MINUTES
    if minutes <= 0:
        raise ValueError(f"{job} のジョブの上限が、準備と余りの分より短い")
    return minutes * 60


def review_agent_compare(label, args, line, env, deadline):
    """比較器を 1 つ流し、最後の行が合格の形であることを確かめる。"""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ValueError(f"{label} を始める前に、比較の時間の枠を使い切りました")
    output = stream_command([sys.executable, "-B", *args], env=env, timeout=remaining, join_timeout=10)
    lines = [text for text in output.splitlines() if text.strip()]
    if not lines or not line.match(lines[-1]):
        raise ValueError(f"{label} の最後の行が合格の形でない: " + (lines[-1] if lines else "(無い)"))


def review_agent_probe(fixture, scope=None, *, linux=False, job="review-agent"):
    """字の扱いの突き合わせ(check_bash_text.py)・旧版との比較(check_review_agent.py と、R4X-5 の check_review_agent_run.py)・
    gawk の旧版の検査(Linux だけ)・3 つの自己検査を、この順に必須で流す。R4X-5(#568)は、新しいジョブを足さずに、同じジョブの中で後に流す。"""
    deadline = time.monotonic() + review_agent_timeout(job)
    # Mac の経路の模擬(R4X4_SIMULATE_MAC・R4X5_SIMULATE_MAC が 1)は手元の確かめだけに使う。CI の比較には渡さない(合格に数えないため)。
    env = {key: value for key, value in os.environ.items() if key not in ("R4X4_SIMULATE_MAC", "R4X5_SIMULATE_MAC")}
    side = ["--bash", REVIEW_AGENT_BASH] if linux else ["--expected", REVIEW_AGENT_MAC_TEXT]
    compares = [("R4X-4 の字の扱いの突き合わせ", [ROOT / "native/ci/check_bash_text.py", "--fixture", fixture, *side], REVIEW_AGENT_TEXT_LINE)]
    compares += [(f"{unit} の比較", [ROOT / "native/ci" / checker, "--fixture", fixture, *(["--scope", scope] if scope is not None else [])],
                  REVIEW_AGENT_FULL_LINE if linux else REVIEW_AGENT_MAC_LINE) for unit, checker in REVIEW_AGENT_CHECKERS]
    if linux:
        compares.append(("R4X-5 の gawk の旧版の検査", [ROOT / "native/ci/check_review_agent_run.py", "--fixture", fixture, "--awk", "gawk"],
                         REVIEW_AGENT_GAWK_LINE))
    calls = [(label, lambda label=label, args=args, line=line: review_agent_compare(label, args, line, env, deadline)) for label, args, line in compares]
    test_env = dict(env)
    if linux:
        # Linux の機種では、自己検査が、この実行物で Mac の経路の模擬も流す(test_review_agent.py)。
        test_env["R4X4_TEST_FIXTURE"] = str(fixture)
    calls += [(pattern, lambda pattern=pattern: run(
        [sys.executable, "-B", "-m", "unittest", "discover", "-s", ROOT / "native/ci", "-p", pattern], env=test_env))
              for pattern in ("test_check_bash_text.py", "test_review_agent.py", "test_review_agent_run.py")]
    run_each(job, calls)


def review_agent(name, downloads, work):
    """build の tar を受け取り、2 本が同じことを確かめてから、1 本目の review_agent_contract で比較する(#516)。"""
    review_agent_prepare(name)
    folder, _ = extract_build(name, downloads, work)
    same_builds(folder, "review_agent_contract")
    review_agent_probe(folder / "1" / "review_agent_contract", linux=name.startswith("linux-"))


def review_agent_universal(name, downloads, work):
    """署名後の Mac の tar を受け取り、署名と CPU を確かめてから、範囲 mac で比較する。"""
    if name not in REVIEW_AGENT_UNIVERSAL_PLATFORMS:
        raise ValueError("review-agent-universal は Mac の 2 機種で実行してください")
    review_agent_prepare(name)
    folder, _ = extract_universal(downloads, work)
    fixture = folder / "review_agent_contract"
    run(["codesign", "--verify", "--strict", "--verbose=2", fixture])
    if sorted(run(["lipo", "-archs", fixture], capture=True).split()) != ["arm64", "x86_64"]:
        raise ValueError("Mac の最終ファイルの CPU が違います")
    review_agent_probe(fixture, "mac", job="review-agent-universal")


def mac_tools_pack(name, work):
    """Intel Mac の比較の道具を 1 回だけ用意し、比較のジョブへ渡す tar と記録を作る(#569)。"""
    if name != mac_tools.PLATFORM:
        raise ValueError(f"mac-tools は {mac_tools.PLATFORM} で実行してください")
    target_config(name)
    mac_tools.pack(work)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "build", "reproduce", "combine", "verify-universal", "package", "test", "r4u", "r4d1", "r4e", "r4e-universal", "implement-guard", "implement-guard-universal", "r4g", "r4g-universal", "r4p", "r4p-universal", "s3d", "s3d-universal", "r4a-rest", "r4a-rest-universal", "r4c", "r4c-universal", "s2e", "s2e-universal", "r4d3", "r4d2", "r4d2b", "r4d3b", "r4d4", "r4d5", "r4h", "r4h-universal", "d2", "d2-universal", "d3-guard", "d3-guard-universal", "d3-snapshot", "d3-snapshot-universal", "implement-agent", "implement-agent-universal", "r4j", "r4k", "r4k-universal", "implement-guard-take", "implement-guard-take-universal", "r4q", "r4n", "r4n-universal", "r4l", "r4l-universal", "implement-guard-compare", "implement-guard-compare-universal", "review-agent", "review-agent-universal", "r4v", "r4v-universal", "r4m", "r4m-universal", "mac-tools", "build-only", "quality", "build-probe"))
    parser.add_argument("--platform", choices=TARGETS)
    parser.add_argument("--downloads", type=Path)
    parser.add_argument("--part")  # R4V の本の名前。Linux の行では空の文字で届く
    args = parser.parse_args()
    if args.part is not None and args.command not in ("r4v", "r4v-universal"):
        parser.error("--part は r4v・r4v-universal だけに指定できます")
    try:
        if args.command == "test":
            suite = unittest.defaultTestLoader.discover(str(ROOT / "native/ci/scripts"), pattern="test_*.py")
            return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1
        if args.command in ("prepare", "build", "reproduce", "r4u", "r4d1", "r4e", "r4e-universal", "implement-guard", "implement-guard-universal", "r4g", "r4g-universal", "r4a-rest", "r4a-rest-universal", "r4c", "r4c-universal", "s2e", "s2e-universal", "r4d3", "r4d2", "r4d2b", "r4d3b", "r4d4", "r4d5", "implement-agent", "implement-agent-universal", "r4j", "implement-guard-take", "implement-guard-take-universal", "r4q", "r4l", "r4l-universal") and not args.platform:
            parser.error("--platform が必要です")
        if args.command in ("d2", "d2-universal", "d3-guard", "d3-guard-universal", "d3-snapshot", "d3-snapshot-universal") and not args.platform:
            parser.error("--platform が必要です")
        if args.command in ("r4p", "r4p-universal") and not args.platform:
            parser.error("--platform が必要です")
        if args.command in ("s3d", "s3d-universal") and not args.platform:
            parser.error("--platform が必要です")
        if args.command in ("r4h", "r4h-universal") and not args.platform:
            parser.error("--platform が必要です")
        if args.command in ("r4k", "r4k-universal") and not args.platform:
            parser.error("--platform が必要です")
        if args.command in ("r4n", "r4n-universal") and not args.platform:
            parser.error("--platform が必要です")
        if args.command in ("review-agent", "review-agent-universal") and not args.platform:
            parser.error("--platform が必要です")
        if args.command in ("implement-guard-compare", "implement-guard-compare-universal") and not args.platform:
            parser.error("--platform が必要です")
        if args.command in ("r4v", "r4v-universal") and not args.platform:
            parser.error("--platform が必要です")
        if args.command in ("r4m", "r4m-universal") and not args.platform:
            parser.error("--platform が必要です")
        if args.command in ("build-only", "quality", "build-probe") and not args.platform:
            parser.error("--platform が必要です")
        if args.command == "mac-tools" and not args.platform:
            parser.error("--platform が必要です")
        if args.command == "prepare":
            prepare(args.platform)
            return 0
        work = workspace()
        downloads = args.downloads or work / "downloads"
        if args.command in ("build", "reproduce"):
            if args.command == "build":
                quality(args.platform, work)
            stage = reproduce(args.platform, work)
            probe_builds(stage)
            pack_tar(stage, work / (args.platform + ".tar"), [*BUILD_FILES, "record.json"])
            print(f"2 回のビルド: {stage}")
        elif args.command == "build-only":
            build_only(args.platform, work)
        elif args.command == "quality":
            # 違う機械で流した結果を、この機種の合格に数えない。
            target_config(args.platform)
            quality(args.platform, work)
        elif args.command == "build-probe":
            build_probe(args.platform, downloads, work)
        elif args.command == "r4a-rest":
            r4a_rest_build(args.platform, downloads, work)
        elif args.command == "r4a-rest-universal":
            r4a_rest_universal(args.platform, downloads, work)
        elif args.command == "combine":
            combine(downloads, work)
        elif args.command == "verify-universal":
            verify_universal(downloads, work)
        elif args.command == "package":
            package(downloads, work)
        elif args.command == "r4u":
            r4u(args.platform, work)
        elif args.command == "r4j":
            r4j(args.platform, work)
        elif args.command == "r4k":
            r4k(args.platform, downloads, work)
        elif args.command == "r4k-universal":
            r4k_universal(args.platform, downloads, work)
        elif args.command == "r4d1":
            r4d1(args.platform, work)
        elif args.command == "r4d2":
            r4d2(args.platform, work)
        elif args.command == "r4d2b":
            r4d2b(args.platform, work)
        elif args.command == "r4d3b":
            r4d3b(args.platform, work)
        elif args.command == "r4d4":
            r4d4(args.platform, work)
        elif args.command == "r4d5":
            r4d5(args.platform, work)
        elif args.command == "r4e":
            r4e(args.platform, downloads, work)
        elif args.command == "r4e-universal":
            r4e_universal(args.platform, downloads, work)
        elif args.command == "implement-guard":
            implement_guard(args.platform, downloads, work)
        elif args.command == "implement-guard-universal":
            implement_guard_universal(args.platform, downloads, work)
        elif args.command == "r4g":
            r4g(args.platform, downloads, work)
        elif args.command == "r4g-universal":
            r4g_universal(args.platform, downloads, work)
        elif args.command == "s3d":
            s3d(args.platform, downloads, work)
        elif args.command == "s3d-universal":
            s3d_universal(args.platform, downloads, work)
        elif args.command == "r4c":
            r4c(args.platform, downloads, work)
        elif args.command == "r4c-universal":
            r4c_universal(args.platform, downloads, work)
        elif args.command == "s2e":
            s2e(args.platform, downloads, work)
        elif args.command == "s2e-universal":
            s2e_universal(args.platform, downloads, work)
        elif args.command == "implement-guard-take":
            implement_guard_take(args.platform, downloads, work)
        elif args.command == "implement-guard-take-universal":
            implement_guard_take_universal(args.platform, downloads, work)
        elif args.command == "implement-guard-compare":
            implement_guard_compare(args.platform, downloads, work)
        elif args.command == "implement-guard-compare-universal":
            implement_guard_compare_universal(args.platform, downloads, work)
        elif args.command == "r4d3":
            r4d3(args.platform, work)
        elif args.command == "r4h":
            r4h(args.platform, downloads, work)
        elif args.command == "r4h-universal":
            r4h_universal(args.platform, downloads, work)
        elif args.command == "d2":
            d2(args.platform, downloads, work)
        elif args.command == "d2-universal":
            d2_universal(args.platform, downloads, work)
        elif args.command == "d3-guard":
            d3_guard(args.platform, downloads, work)
        elif args.command == "d3-guard-universal":
            d3_guard_universal(args.platform, downloads, work)
        elif args.command == "d3-snapshot":
            d3_snapshot(args.platform, downloads, work)
        elif args.command == "d3-snapshot-universal":
            d3_snapshot_universal(args.platform, downloads, work)
        elif args.command == "implement-agent":
            implement_agent(args.platform, downloads, work)
        elif args.command == "implement-agent-universal":
            implement_agent_universal(args.platform, downloads, work)
        elif args.command == "r4q":
            r4q(args.platform, work)
        elif args.command == "r4n":
            r4n(args.platform, downloads, work)
        elif args.command == "r4n-universal":
            r4n_universal(args.platform, downloads, work)
        elif args.command == "r4p":
            r4p(args.platform, downloads, work)
        elif args.command == "r4p-universal":
            r4p_universal(args.platform, downloads, work)
        elif args.command == "r4l":
            r4l(args.platform, downloads, work)
        elif args.command == "r4l-universal":
            r4l_universal(args.platform, downloads, work)
        elif args.command == "review-agent":
            review_agent(args.platform, downloads, work)
        elif args.command == "review-agent-universal":
            review_agent_universal(args.platform, downloads, work)
        elif args.command == "r4v":
            r4v(args.platform, downloads, work, args.part)
        elif args.command == "r4v-universal":
            r4v_universal(args.platform, downloads, work, args.part)
        elif args.command == "r4m":
            r4m(args.platform, downloads, work)
        elif args.command == "r4m-universal":
            r4m_universal(args.platform, downloads, work)
        elif args.command == "mac-tools":
            mac_tools_pack(args.platform, work)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
