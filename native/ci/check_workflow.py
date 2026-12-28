#!/usr/bin/env python3
"""全ワークフローを JSON 形式の YAML に限定して安全条件を検査する。"""

import argparse
import ast
import collections
import json
from pathlib import Path
import re
import sys

from make_dist import read_json
from source_input_hash import ROOT


# 2026-11-08、gh api のタグの解決・commit・action.yml で確認した。
VERIFIED_ACTIONS = {
    "actions/setup-python": "6d4fd22b20465ccc0f7354476588e8df7c9ca0e0",
    "actions/checkout": "11d5960a326750d5838078e36cf38b85af677262",
    "actions/upload-artifact": "ea165f8d65b6e75b540449e92b4886f43607fa02",
    "actions/download-artifact": "d3f86a106a0bac45b974a628896c90dbdf5c8093",
}
ACTION_INPUTS = {
    "actions/setup-python": {"python-version"},
    "actions/checkout": {"repository", "ref", "persist-credentials", "fetch-depth"},
    "actions/upload-artifact": {"name", "path", "if-no-files-found", "retention-days"},
    "actions/download-artifact": {"name", "pattern", "path", "merge-multiple"},
}
TOP_KEYS = {"name", "on", "concurrency", "permissions", "jobs"}
JOB_KEYS = {"needs", "strategy", "runs-on", "timeout-minutes", "steps"}
SOURCE_REF = "${{ github.event.pull_request.head.sha || github.sha }}"
SOURCE_REPO = "${{ github.event.pull_request.head.repo.full_name || github.repository }}"
ALLOWED_EXPRESSIONS = {SOURCE_REF, SOURCE_REPO, "${{ matrix.platform }}", "${{ matrix.runner }}", "${{ runner.temp }}"}
RUNNERS = {"linux-x86_64": "ubuntu-24.04", "linux-arm64": "ubuntu-24.04-arm",
           "macos-x86_64": "macos-15-intel", "macos-arm64": "macos-15"}
POLICY_COMMAND = "python3 -B native/ci/check_workflow.py"
SCRIPT_COMMAND = re.compile(
    r"python3 -B native/ci/[a-z_]+\.py(?: (?:[a-zA-Z0-9_./-]+|'\$\{\{ matrix\.platform \}\}'))*"
)
# 段階 0b(#443)の配布の確かめ。配布 commit の浅い clone で、配った入口を起動する。
# native/ の外に置く(native/ はソース入力なので、0b では変えない)。この 1 行の字面だけを許す。
DIST_LAUNCH_COMMAND = "python3 -B scripts/check_dist_launch.py --root ."
# R4G(#479)の比較のジョブの工程全体の上限(分)。根拠は native/ci/README.md の R4G の節(実測と見込み)。
R4G_TIMEOUTS = {"r4g": 60, "r4g-universal": 30}
# push 用の流れは main だけ。作業ブランチは PR の pull_request 用で検査する(#495)。
PUSH_EVENT = {"branches": ["main"]}
# 打ち切るのは、同じ PR の古い SHA の pull_request 用の流れだけ。
# main の push と手で起動した流れは、組の名前の最後が run ごとに違う番号なので、打ち切らない。
CONCURRENCY = {
    "group": "${{ github.workflow }}-${{ github.event_name }}-${{ github.event.pull_request.number || github.run_id }}",
    "cancel-in-progress": "${{ github.event_name == 'pull_request' }}",
}
# S3D(#472)の比較は、build と verify-universal の時間の枠に入らないので、別のジョブで流す。
# s3d は build の tar の 2 本が同じことを確かめてから、1 回目だけを 4 機種で比較する(#516)。s3d-universal は署名後の Mac のファイルを両 CPU で比較する。
S3D_OPERATIONS = {"s3d": set(RUNNERS), "s3d-universal": {"macos-x86_64", "macos-arm64"}}
# 上限は、比較 1 回の上限(Mac は 120 分・Linux は 60 分。s3d_ci の COMPARISON_LIMITS)× 回数(2・1)に、
# 準備の 30 分を足す(内側の上限で先に止まる)。Mac の 120 分は、run 45133632158 の Mac x86_64 の比較 1 回の
# 最長 3,901 秒の約 1.85 倍である。
# 比較は 1 回になった(#516)が、s3d の上限は 2 回の時の値のまま: 2 × 120 + 30 = 270 分、s3d-universal は 1 × 120 + 30 = 150 分(GitHub の 1 ジョブの上限 360 分の内)。
S3D_TIMEOUTS = {"s3d": 270, "s3d-universal": 150}
# S3D の版に依る欄の基準は CI の Ubuntu 24.04 の版。Linux の比較はこの機械で流す。
S3D_BASE_RUNNERS = {"linux-x86_64": "ubuntu-24.04", "linux-arm64": "ubuntu-24.04-arm"}



def native_build_command(command):
    # build.pyの位置引数を先頭に置く正規形だけをCIで許す。
    # argparseが受け付けるオプション先行形や「--」による別表記は許さない。
    if not isinstance(command, str):
        return None
    # R4U(#480)・R4D(#481)・R4E(#482)と S3I-A(#474)の比較は、build の時間の枠の外のジョブで流す。
    # R4G(#479)の比較も、別のジョブ(r4g・r4g-universal)で流す(2026-11-12 12:59 の決定)。
    match = re.match(r"python3 -B native/ci/build\.py (prepare|build|reproduce|combine|verify-universal|package|test|r4u|r4d1|r4e|r4e-universal|implement-guard|implement-guard-universal|r4g|r4g-universal|r4c|r4c-universal)(?: |$)", command)
    # 上の行の目印(test_native_ci.py の R4U_ENTRIES)と重ならないよう、接頭辞と操作名を分けて書く。
    match = match or re.match(r"python3 -B native/ci/build\.py" r" (s3d-universal|s3d)(?: |$)", command)
    # R4A 残り 5 本(#471)の比較も、別のジョブ(r4a-rest・r4a-rest-universal)で流す。
    match = match or re.match(r"python3 -B native/ci/build\.py" r" (r4a-rest-universal|r4a-rest)(?: |$)", command)
    # S2E(#470)の比較も、別のジョブ(s2e・s2e-universal)で流す。
    match = match or re.match(r"python3 -B native/ci/build\.py" r" (s2e-universal|s2e)(?: |$)", command)
    # S3I-B(#475)の take の比較も、別のジョブ(implement-guard-take・implement-guard-take-universal)で流す。
    match = match or re.match(r"python3 -B native/ci/build\.py" r" (implement-guard-take-universal|implement-guard-take)(?: |$)", command)
    # S3I-C(#476)の config-check と compare の比較も、別のジョブで流す。
    match = match or re.match(r"python3 -B native/ci/build\.py" r" (implement-guard-compare-universal|implement-guard-compare)(?: |$)", command)
    # R4D-3(#485)の比較も、build の後の専用ジョブ(r4d3)で流す。
    match = match or re.match(r"python3 -B native/ci/build\.py" r" (r4d3)(?: |$)", command)
    # R4D-2(#484)の比較も、build の後の専用ジョブ(r4d2)で流す。
    match = match or re.match(r"python3 -B native/ci/build\.py" r" (r4d2)(?: |$)", command)
    # R4D-2b(#541)の比較も、build の後の専用ジョブ(r4d2b)で流す。
    match = match or re.match(r"python3 -B native/ci/build\.py" r" (r4d2b)(?: |$)", command)
    # R4D-3b(#544)の比較も、build の後の専用ジョブ(r4d3b)で流す。
    match = match or re.match(r"python3 -B native/ci/build\.py" r" (r4d3b)(?: |$)", command)
    # R4H-1(#550)の比較も、別のジョブ(r4h・r4h-universal)で流す。
    match = match or re.match(r"python3 -B native/ci/build\.py" r" (r4h-universal|r4h)(?: |$)", command)
    # D2(#542)の製品の実行ファイルでの比較も、別のジョブ(d2・d2-universal)で流す。
    match = match or re.match(r"python3 -B native/ci/build\.py" r" (d2-universal|d2)(?: |$)", command)
    # R4X-1(#545)の比較も、別のジョブ(implement-agent・implement-agent-universal)で流す。
    match = match or re.match(r"python3 -B native/ci/build\.py" r" (implement-agent-universal|implement-agent)(?: |$)", command)
    # R4J(#498)の比較も、別のジョブ(r4j)で流す。
    match = match or re.match(r"python3 -B native/ci/build\.py" r" (r4j)(?: |$)", command)
    if match is None:
        # R4Q(#494)の比較の操作(ジョブ r4q)。既存の名前の並びとは別の行で足す。
        match = re.match(r"python3 -B native/ci/build[.]py (r4q)(?: |$)", command)
    # R4N(#546)の比較も、別のジョブ(r4n・r4n-universal)で流す。
    match = match or re.match(r"python3 -B native/ci/build\.py" r" (r4n-universal|r4n)(?: |$)", command)
    # R4L(#547)の比較も、別のジョブ(r4l・r4l-universal)で流す。
    match = match or re.match(r"python3 -B native/ci/build\.py" r" (r4l-universal|r4l)(?: |$)", command)
    # R4V(#590)の比較も、別のジョブ(r4v・r4v-universal)で流す。
    match = match or re.match(r"python3 -B native/ci/build\.py" r" (r4v-universal|r4v)(?: |$)", command)
    # Intel Mac の比較の道具(#569)は、ジョブ mac-tools で 1 回だけ用意する。
    match = match or re.match(r"python3 -B native/ci/build\.py" r" (mac-tools)(?: |$)", command)
    return match[1] if match else None


# R4A 残り 5 本(#471)の比較の操作の名前(build.py の位置引数)。
R4A_REST_OPERATIONS = {"r4a-rest", "r4a-rest-universal"}
# R4J(#498)の比較の操作の名前。
R4J_OPERATIONS = {"r4j"}


# native.yml に必須のジョブ。ジョブを足すときは、この一覧の末尾へ足す(足し忘れで検査が通らなくなる)。
REQUIRED_NATIVE_JOBS = (
    "policy",
    "build",
    "combine",
    "verify-universal",
    "distribution",
    "r4u",
    "r4d1",
    "r4e",
    "r4e-universal",
    "implement-guard",
    "implement-guard-universal",
    "r4g",
    "r4g-universal",
    "s3d",
    "s3d-universal",
    "r4a-rest",
    "r4a-rest-universal",
    "r4c",
    "r4c-universal",
    "s2e",
    "s2e-universal",
    "implement-guard-take",
    "implement-guard-take-universal",
    "implement-guard-compare",
    "implement-guard-compare-universal",
    "r4d3",
    "r4d2",
    "r4d2b",
    "r4d3b",
    "r4h",
    "r4h-universal",
    "r4j",
    "r4q",
    "r4l",
    "r4l-universal",
    "d2",
    "d2-universal",
    "implement-agent",
    "implement-agent-universal",
    "r4n",
    "r4n-universal",
    "r4v",
    "r4v-universal",
)
# 比較のジョブ(R4E #482・S3I-A #474): (ジョブ名, build.py の位置引数, matrix の機種の集合, needs)。
COMPARISON_JOBS = (
    ("r4e", "r4e", set(RUNNERS), "build"),
    ("r4e-universal", "r4e-universal", {"macos-x86_64", "macos-arm64"}, "combine"),
    ("implement-guard", "implement-guard", set(RUNNERS), "build"),
    ("implement-guard-universal", "implement-guard-universal", {"macos-x86_64", "macos-arm64"}, "combine"),
    # R4A 残り 5 本(#471)
    ("r4a-rest", "r4a-rest", set(RUNNERS), "build"),
    ("r4a-rest-universal", "r4a-rest-universal", {"macos-x86_64", "macos-arm64"}, "combine"),
    # R4H-1(#550)
    ("r4h", "r4h", set(RUNNERS), "build"),
    ("r4h-universal", "r4h-universal", {"macos-x86_64", "macos-arm64"}, "combine"),
    # R4X-1(#545)
    ("implement-agent", "implement-agent", set(RUNNERS), "build"),
    ("implement-agent-universal", "implement-agent-universal", {"macos-x86_64", "macos-arm64"}, "combine"),
    # R4N(#546)
    ("r4n", "r4n", set(RUNNERS), "build"),
    ("r4n-universal", "r4n-universal", {"macos-x86_64", "macos-arm64"}, "combine"),
    # S3I-C(#476)
    ("implement-guard-compare", "implement-guard-compare", set(RUNNERS), "build"),
    ("implement-guard-compare-universal", "implement-guard-compare-universal", {"macos-x86_64", "macos-arm64"}, "combine"),
)
# R4G(#479)の比較のジョブ: (ジョブ名, build.py の位置引数, matrix の機種の集合, needs)。
R4G_JOBS = (
    ("r4g", "r4g", set(RUNNERS), "build"),
    ("r4g-universal", "r4g-universal", {"macos-x86_64", "macos-arm64"}, "combine"),
)
# R4C(#478)の比較のジョブ。
R4C_JOBS = (
    ("r4c", "r4c", set(RUNNERS), ["build", "mac-tools"]),
    ("r4c-universal", "r4c-universal", {"macos-x86_64", "macos-arm64"}, ["combine", "mac-tools"]),
)
# S2E(#470)の比較のジョブ。
S2E_JOBS = (
    ("s2e", "s2e", set(RUNNERS), "build"),
    ("s2e-universal", "s2e-universal", {"macos-x86_64", "macos-arm64"}, "combine"),
)
# R4L(#547)の比較のジョブ。
R4L_JOBS = (
    ("r4l", "r4l", set(RUNNERS), "build"),
    ("r4l-universal", "r4l-universal", {"macos-x86_64", "macos-arm64"}, "combine"),
)
# R4V(#590・#591・#592)の比較のジョブ。旧版が GNU の grep と bash を使うので、Intel Mac の道具(mac-tools)も待つ。
R4V_JOBS = (
    ("r4v", "r4v", set(RUNNERS), ["build", "mac-tools"]),
    ("r4v-universal", "r4v-universal", {"macos-x86_64", "macos-arm64"}, ["combine", "mac-tools"]),
)
# 上限(分): 比較器の 1 回の上限(build.py の R4V_TIMEOUT 42 分。根拠も同じ所)+ 準備 15 分 = 57 < 60 分。準備は、Intel Mac の実測
# (2026-12-28 の run 52163656135)で、取得から単体検査まで約 3.6 分(道具の組み立ては mac-tools のジョブなので除く)。
R4V_PREPARATION_MINUTES = 15
R4V_TIMEOUTS = {"r4v": 60, "r4v-universal": 60}
# Mac の比較の分け方。ジョブ → 流す実行ファイルの種類と、機種 → CPU。1 種類を何本に分けるかは、比較器の表 PART_SPLITS だけに書く。
R4V_KINDS = {"r4v": "thin", "r4v-universal": "universal"}
R4V_CPUS = {"macos-x86_64": "x86_64", "macos-arm64": "arm64"}
R4V_COMPARATOR = ROOT / "native/ci/check_review_guard.py"


def r4v_splits():
    """比較器の表 PART_SPLITS。比較器の import は比較用の Python と依存を求めるので、表の 1 文だけを読む。"""
    tree = ast.parse(R4V_COMPARATOR.read_text(encoding="utf-8"))
    values = [node.value for node in tree.body if isinstance(node, ast.Assign)
              and any(isinstance(target, ast.Name) and target.id == "PART_SPLITS" for target in node.targets)]
    if len(values) != 1:
        raise ValueError("check_review_guard.py の PART_SPLITS がちょうど 1 つ必要です")
    table = ast.literal_eval(values[0])
    if (not isinstance(table, dict) or set(table) != set(R4V_CPUS.values())
            or any(not isinstance(row, dict) or set(row) != set(R4V_KINDS.values())
                   or any(type(number) is not int or number < 1 for number in row.values()) for row in table.values())):
        raise ValueError(f"check_review_guard.py の PART_SPLITS の形が正しくありません: {table}")
    return table


def r4v_parts(job, platform):
    """このジョブのこの機種が流す本の名前の一覧。Linux は、本に分けずに全件を流すので [None]。"""
    if platform not in R4V_CPUS:
        return [None]
    kind = R4V_KINDS[job]
    total = r4v_splits()[R4V_CPUS[platform]][kind]
    return [kind] if total == 1 else [f"{kind}-{number}" for number in range(1, total + 1)]


def comparison_command(operation):
    """比較のジョブの工程のコマンド。R4V だけは、行の本の名前も渡す(Linux の行には無いので、空の文字になる)。"""
    command = f"python3 -B native/ci/build.py {operation} --platform '${{{{ matrix.platform }}}}'"
    return command + " --part '${{ matrix.part }}'" if operation in R4V_TIMEOUTS else command


def without_r4v_parts(document):
    """R4V の 2 つのジョブから、本の名前(行の part と、比較のコマンドの --part)だけを外した控え。

    ほかの決まり(機械の組・式・コマンドの形)を、R4V の全部の行にもそのまま当てるため。外すのは決めた形だけで、ほかの形とほかの
    ジョブの part は残り、今までどおり不合格になる。本の名前が正しいかは check_r4v_parts が見る。"""
    jobs = document.get("jobs")
    if not isinstance(jobs, dict):
        return document
    jobs = dict(jobs)
    for name in R4V_TIMEOUTS:
        job = jobs.get(name)
        if not isinstance(job, dict):
            continue
        job = jobs[name] = json.loads(json.dumps(job))
        strategy = job.get("strategy")
        matrix = strategy.get("matrix") if isinstance(strategy, dict) else None
        rows = matrix.get("include") if isinstance(matrix, dict) else None
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, dict) and re.fullmatch(r"[a-z]+(-[0-9]+)?", str(row.get("part"))) and isinstance(row["part"], str):
                del row["part"]
        steps = job.get("steps")
        for step in steps if isinstance(steps, list) else []:
            if isinstance(step, dict) and step.get("run") == comparison_command(name):
                step["run"] = step["run"].removesuffix(" --part '${{ matrix.part }}'")
    return {**document, "jobs": jobs}


def check_r4v_parts(jobs):
    """native.yml の行の(ジョブ・機種・本の名前)が、比較器の PART_SPLITS から作った一覧と、過不足も重複も無く同じか。"""
    try:
        wanted = collections.Counter((name, platform, part) for name, _, platforms, _ in R4V_JOBS
                                     for platform in platforms for part in r4v_parts(name, platform))
    except (OSError, SyntaxError, ValueError) as error:
        return [f"r4v: 比較の分け方の表を読めません: {error}"]
    actual = collections.Counter()
    for name in R4V_TIMEOUTS:
        job = jobs.get(name)
        strategy = job.get("strategy") if isinstance(job, dict) else None
        matrix = strategy.get("matrix") if isinstance(strategy, dict) else None
        rows = matrix.get("include") if isinstance(matrix, dict) else None
        for row in rows if isinstance(rows, list) else []:
            row = row if isinstance(row, dict) else {}
            # 値の無い part(null や空の文字)を、「本の名前なし」と同じに見ない。
            part = row.get("part")
            actual[name, str(row.get("platform")), part if isinstance(part, str) or "part" not in row else repr(part)] += 1
    problems = []
    for label, difference in (("足りない", wanted - actual), ("余分か重複の", actual - wanted)):
        for (name, platform, part), number in sorted(difference.items(), key=repr):
            problems.append(f"{name}: matrix に{label}行があります: {platform} の {'全件(本の名前なし)' if part is None else part}({number} 行)")
    return problems

# 上限(分)は S3D の形で決める: 内側の上限(build.py の S2E_TIMEOUT = 3000 秒 = 50 分)× 比較の回数 + 準備(約 5 分)< ジョブの上限。
# s2e は 2 回(2 回目は比較器自身の検査を省く)で 50 × 2 + 5 = 105 < 120 分、s2e-universal は 1 回で 50 + 5 = 55 < 60 分。
# 内側の上限が先に効く。ジョブの上限は既存の build(120 分)・verify-universal(60 分)と同じ枠にした。
# 50 分の根拠(docs/testing.md の記録): R4E は手元の 40〜60 秒に対し CI の Mac x86_64 が 315 秒(約 5.3〜7.9 倍。CI の Linux x86_64 の
# 98 秒に対し 3.2 倍)、R4A の残りは Mac x86_64 298.8 秒 / Linux x86_64 117.1 秒 = 2.55 倍。手元の Mac の経路の模擬 326 秒に
# 5.3〜7.9 倍を当てると 1 回約 29〜43 分(推測)。倍率の出典と見積りは native/ci/README.md の S2E の節。CI の実測で見直す。
S2E_TIMEOUTS = {"s2e": 120, "s2e-universal": 60}
# S3I-B(#475)の take の比較のジョブ。
IMPLEMENT_GUARD_TAKE_JOBS = (
    ("implement-guard-take", "implement-guard-take", set(RUNNERS), "build"),
    ("implement-guard-take-universal", "implement-guard-take-universal", {"macos-x86_64", "macos-arm64"}, "combine"),
)
# 上限(分)の根拠: 手元の基準の容器の所要時間は 984〜1,150 秒(全部の群と旧 selftest。2026-12-25)。比較 1 回の上限は
# build.py の IMPLEMENT_GUARD_TAKE_TIMEOUT = 3000 秒 = 50 分で、準備を足しても 60 分の内。CI は手元より遅くならない見込み
# (S3I-A は手元 861 秒に対し、CI の Linux が約 500〜710 秒・Mac が約 60〜80 秒。run 46373273516)。署名後の範囲は約 1 分。
IMPLEMENT_GUARD_TAKE_TIMEOUTS = {"implement-guard-take": 60, "implement-guard-take-universal": 20}
# S3I-C(#476)の比較のジョブの上限(分)。比較 1 回の上限は build.py の IMPLEMENT_GUARD_COMPARE_TIMEOUT = 50 分と、
# 署名後の IMPLEMENT_GUARD_COMPARE_UNIVERSAL_TIMEOUT = 15 分で、準備(約 5 分)を足してもジョブの上限の内。
IMPLEMENT_GUARD_COMPARE_TIMEOUTS = {"implement-guard-compare": 60, "implement-guard-compare-universal": 20}
# R4D-3(#485)の比較のジョブの上限(分)。R4D-1 の r4d1 と同じ 30 分(build.py の R4D3_TIMEOUT 1800 秒より先にジョブの上限に当たる)。
R4D3_TIMEOUTS = {"r4d3": 30}
# R4H のジョブの上限(分): 内側の上限の和(build.py の R4H2_TIMEOUT 4 分〈#548〉・R4H3_TIMEOUT 10 分〈#549〉・R4H_TIMEOUT 25 分〈#550〉。
# どれも比較器自身の検査を含む 1 回の比較)+ 準備(約 5 分)= 44 < 45 分。比較は #516 の形で 1 回目のビルドだけ(2 本が同じことは
# cmp で確かめる)。R4H-1 の 25 分の根拠は、CI の 6 機種のジョブ全体の実測が最長 5 分 50 秒だったこと。
R4H_TIMEOUTS = {"r4h": 45, "r4h-universal": 45}
# D2(#542)の製品の実行ファイルでの比較のジョブ。d2 は Linux の 2 機種(新しい読み込み器は memfd を使う)、d2-universal は Mac の 2 機種。
D2_JOBS = (
    ("d2", "d2", {"linux-x86_64", "linux-arm64"}, "build"),
    ("d2-universal", "d2-universal", {"macos-x86_64", "macos-arm64"}, "combine"),
)
# 上限(分)は S3D の形: 内側の上限の和(S2E 50 分・読み込み器を経た形の S2E 30 分・S2L 30 分・D2 20 分。build.py の S2E_TIMEOUT・
# D2_HELD_TIMEOUT・run の既定・D2_TIMEOUT)+ 準備(約 5 分)< ジョブの上限。d2 は 50 + 30 + 30 + 20 + 5 = 135 < 150 分、
# d2-universal は 50 + 30 + 5 = 85 < 90 分(Mac は、読み込み器を経た形と D2 を流さない)。
D2_TIMEOUTS = {"d2": 150, "d2-universal": 90}
# R4X-1(#545)の比較のジョブの上限(分)。基準の容器の 3 回の最長と CI の 1 回目の run の機種ごとの時間の、最長の 2 倍を
# 5 分単位に切り上げる(根拠は docs/testing.md の R4X-1 の節)。run 46088618352 の最長は implement-agent 82 秒・
# implement-agent-universal 89 秒で、2 倍の 164 秒・178 秒は、どちらも 5 分に切り上がる。
# R4X-2(#565)で範囲 full が長くなり、4 CPU に絞った基準の容器で 109.5 秒かかった。内側の上限(ジョブの上限 − 3 分)がその 2 倍より
# 長くなるように、implement-agent を 10 分にした(5 分単位の切り上げ。根拠は docs/testing.md の R4X-2 の節)。
R4X1_TIMEOUTS = {"implement-agent": 10, "implement-agent-universal": 5}
# R4N(#546)の比較のジョブの上限(分)。比較の上限 90 分 × 1 回 + 準備 5 分 + 余裕 15 分(式と根拠は build.py の R4N_TIMEOUT の横)。
R4N_TIMEOUTS = {"r4n": 110, "r4n-universal": 110}
# R4L の上限(分)。どちらのジョブも比較器(自己検査を含む)を 1 回だけ流す。r4l はビルドしない(build の tar を受け取る)。
# 今の件数(2026-12-25)は、比較器が 1464 件、自己検査が 102 件。手元(Linux x86_64・musl の release)の実測は、比較器(SIGINT の掃き出し 777 位置・
# 書き込みの故障 900 組・読み込みの間の SIGINT 2087 位置・待たずに書くパイプ 80 件を含む)が、足した 4 件と 63 組を入れる前で約 402 秒、自己検査が 200 秒で、合わせて 602 秒。
# 比較器の 1 回の上限(build.py の R4L_TIMEOUT = 2400 秒 = 40 分)は、約 4.0 倍(前の 1265 件・64 件での実測は、混んだ機械で約 680 秒)。
# Mac の見積り(r4l-universal): Linux で Mac と同じ事例の集合(掃き出しなど strace の要る事例を飛ばした 1068 件)を流すと 178 秒
# (前の 1265 件のうち 197 件を飛ばしたときの実測。今は固定の一覧の 376 件を飛ばし、1088 件を流す。足した 20 件〈満杯のパイプ 14 件・SIGINT を止めた起動 6 件〉は、手元で合わせて数秒)、
# 純粋な自己検査は 10 秒(61 件での実測。今は 72 件。コピーによる自己検査は Mac では飛ばす)。R4E で記録した倍率(CI の Mac x86_64 は手元の 5.3〜7.9 倍)の上限 7.9 倍を当てると、
# (178 + 5) × 7.9 ≈ 1446 秒 + 10 × 7.9 ≈ 79 秒 で約 1530 秒(約 25 分)。以前の上限 1800 秒の約 85% で近いので、上限を 2400 秒(約 64%)へ上げ、
# Mac のジョブの上限を 45 分から 55 分へ上げた(CI の Mac の fd の soft の上限は 10240〈2026-11-30 の Native run 46405935880 の s2e の記録〉で、要る数の最大 1540 より大きいので、fd の上限で飛ばす事例は無い見込み)。
# ジョブの上限は、この 40 分 + 準備(R4L_PREPARATION_MINUTES)より大きくする。2 つを分けるのは準備の違い:
# r4l は apt での strace の用意と 2 本のビルドの一致の確かめがあり(10 分見込み)、r4l-universal は署名と CPU の確かめだけ(5 分見込み)。
# 準備の分は推測で、CI の実測で見直す(docs/testing.md の R4L の節)。
R4L_PREPARATION_MINUTES = {"r4l": 10, "r4l-universal": 5}
R4L_TIMEOUTS = {"r4l": 60, "r4l-universal": 55}

# Intel Mac の比較の道具(#569)。ジョブ mac-tools が 1 回だけ用意し、同じ run の成果物として渡す。
# 道具を使ってよいジョブ(build.py の操作と同じ名前)と、mac-tools のほかに待つジョブ。道具を使うジョブを足すときは、ここへ足す。
MAC_TOOLS_JOBS = {"s3d": "build", "s3d-universal": "combine", "r4c": "build", "r4c-universal": "combine", "r4d3b": "build",
                  "r4v": "build", "r4v-universal": "combine"}
# 上限(分)は、道具の準備の最長 27.6 分(run 51951514854 の r4c)の 2 倍の 55.2 分を、5 分単位に切り上げる。
MAC_TOOLS_TIMEOUTS = {"mac-tools": 60}
MAC_TOOLS_FOLDER = "${{ runner.temp }}/native-ci/mac-tools"
MAC_TOOLS_JOB = {
    "needs": "policy",
    "runs-on": RUNNERS["macos-x86_64"],
    "timeout-minutes": MAC_TOOLS_TIMEOUTS["mac-tools"],
    "steps": [
        {"name": "ソース SHA を取得", "uses": "actions/checkout@" + VERIFIED_ACTIONS["actions/checkout"],
         "with": {"repository": SOURCE_REPO, "ref": SOURCE_REF, "persist-credentials": False}},
        {"name": "ワークフローを検査", "run": POLICY_COMMAND},
        {"name": "比較用の Python 3.10.11 を用意", "uses": "actions/setup-python@" + VERIFIED_ACTIONS["actions/setup-python"],
         "with": {"python-version": "3.10.11"}},
        {"name": "Intel Mac の比較の道具を 1 回だけ用意",
         "run": "python3 -B native/ci/build.py mac-tools --platform macos-x86_64"},
        {"name": "道具の tar と記録を保存", "uses": "actions/upload-artifact@" + VERIFIED_ACTIONS["actions/upload-artifact"],
         "with": {"name": "mac-tools-macos-x86_64", "path": MAC_TOOLS_FOLDER + "/", "if-no-files-found": "error",
                  "retention-days": 7}},
    ],
}
# 受け取る手順。pattern は、合う成果物が無くても失敗しないので、Linux と arm64 の Mac では何も受け取らずに進む。
MAC_TOOLS_DOWNLOAD = {
    "name": "Intel Mac の道具を取得",
    "uses": "actions/download-artifact@" + VERIFIED_ACTIONS["actions/download-artifact"],
    "with": {"pattern": "mac-tools-${{ matrix.platform }}", "path": MAC_TOOLS_FOLDER, "merge-multiple": True},
}
# 道具のほかの成果物の、取得(指定のキーと値)と保存の名前。pattern の照合はまねず、この一覧との完全一致だけを許す。
ARTIFACT_DOWNLOADS = (
    {"name": "native-build-${{ matrix.platform }}"},
    {"pattern": "native-build-macos-*"},
    {"pattern": "native-build-linux-*"},
    {"name": "native-universal"},
)
ARTIFACT_UPLOADS = ("native-build-${{ matrix.platform }}", "native-universal", "native-dist")


def same_json(left, right):
    """JSON として同じか(true と 1 を区別する)。"""
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


def check_mac_tools(jobs):
    """道具のジョブの形と、道具を受け取るジョブ・手順・成果物の名前を確かめる(道具を、配る成果物を作るジョブへ渡さない)。"""
    problems = []
    if not same_json(jobs.get("mac-tools"), MAC_TOOLS_JOB):
        problems.append("mac-tools: 道具を用意するジョブが、決めた 1 つの形ではありません")
    for name, job in jobs.items():
        if name == "mac-tools" or not isinstance(job, dict):
            continue
        steps = job.get("steps")
        steps = [step for step in steps if isinstance(step, dict)] if isinstance(steps, list) else []
        operations = [native_build_command(step.get("run")) for step in steps]
        needs = job.get("needs")
        received = [index for index, step in enumerate(steps) if same_json(step, MAC_TOOLS_DOWNLOAD)]
        if name in MAC_TOOLS_JOBS:
            if needs != [MAC_TOOLS_JOBS[name], "mac-tools"]:
                problems.append(f"{name}: needs は {MAC_TOOLS_JOBS[name]} と mac-tools が必要です")
            compared = [index for index, operation in enumerate(operations) if operation == name]
            if len(compared) != 1 or received != [compared[0] - 1]:
                problems.append(f"{name}: 比較の直前に、Intel Mac の道具を受け取る手順がちょうど 1 つ必要です")
            # 道具を置いた機械で、配る成果物を作らせない。書き方の違いで抜けないよう、コマンドの全体で比べる。
            commands = (POLICY_COMMAND, *(comparison_command(operation) for operation in ("prepare", name)))
            for step in steps:
                if "run" in step and step["run"] not in commands:
                    problems.append(f"{name}: 道具を使うジョブで流せるのは、検査・prepare・自分の比較だけです: {step['run']}")
                if str(step.get("uses", "")).startswith("actions/upload-artifact@"):
                    problems.append(f"{name}: 道具を使うジョブは、成果物を保存できません")
        elif needs == "mac-tools" or (isinstance(needs, list) and "mac-tools" in needs):
            problems.append(f"{name}: needs に mac-tools を書けるのは、道具を使うジョブだけです")
        for operation in operations:
            if operation == "mac-tools" or (operation in MAC_TOOLS_JOBS and operation != name):
                problems.append(f"{name}: 道具を使う操作 {operation} は、決めたジョブだけで流します")
        for index, step in enumerate(steps):
            uses = str(step.get("uses", ""))
            settings = step.get("with")
            settings = settings if isinstance(settings, dict) else {}
            if uses.startswith("actions/download-artifact@"):
                selected = {key: settings[key] for key in ("name", "pattern") if key in settings}
                if selected not in ARTIFACT_DOWNLOADS and not (name in MAC_TOOLS_JOBS and index in received):
                    problems.append(f"{name}: 取得する成果物が、許した一覧にありません: {selected}")
            elif uses.startswith("actions/upload-artifact@") and settings.get("name") not in ARTIFACT_UPLOADS:
                problems.append(f"{name}: 保存する成果物の名前が、許した一覧にありません: {settings.get('name')}")
    return problems


def check_native_required(document):
    """native.yml だけに当てる追加の判定(必須のジョブと、R4E・S3I-A・R4G の比較のジョブの工程・機種・needs)。"""
    if not isinstance(document, dict) or not isinstance(document.get("jobs"), dict):
        return []
    jobs = document["jobs"]
    problems = [f"必須のジョブがありません: {name}" for name in REQUIRED_NATIVE_JOBS if name not in jobs]
    # 比較のジョブの一覧を足すときは、この並びに足す。
    for name, subcommand, platforms, needs in (*COMPARISON_JOBS, *R4G_JOBS, *R4C_JOBS, *S2E_JOBS, *D2_JOBS, *IMPLEMENT_GUARD_TAKE_JOBS, *R4L_JOBS, *R4V_JOBS):
        job = jobs.get(name)
        if not isinstance(job, dict):
            continue
        steps = job.get("steps")
        steps = steps if isinstance(steps, list) else []
        expected = comparison_command(subcommand)
        found = any(
            isinstance(step, dict) and native_build_command(step.get("run")) == subcommand and step.get("run") == expected
            for step in steps
        )
        if not found:
            problems.append(f"{name}: build.py {subcommand} の工程が必要です")
        strategy = job.get("strategy")
        include = strategy.get("matrix", {}).get("include") if isinstance(strategy, dict) and isinstance(strategy.get("matrix"), dict) else None
        rows = include if isinstance(include, list) else []
        got = [row.get("platform") for row in rows if isinstance(row, dict)]
        # R4V の行は、機種だけでなく本の名前まで check_r4v_parts で照らす。
        if name not in R4V_TIMEOUTS and (len(got) != len(platforms) or set(got) != platforms):
            problems.append(f"{name}: matrix の機種は {sorted(platforms)} の {len(platforms)} 機種が必要です")
        if job.get("needs") != needs:
            problems.append(f"{name}: needs は {needs} が必要です")
    problems.extend(check_mac_tools(jobs))
    problems.extend(check_r4v_parts(jobs))
    return problems


def check_document(document):
    if not isinstance(document, dict):
        return ["ワークフローは object が必要です"]
    document = without_r4v_parts(document)
    problems = []
    if set(document) - TOP_KEYS:
        problems.append("トップの設定は name・on・concurrency・permissions・jobs に限ります")
    events = document.get("on")
    if not isinstance(events, dict) or set(events) != {"pull_request", "push", "workflow_dispatch"}:
        problems.append("イベントは pull_request・push・workflow_dispatch の 3 つに限ります")
    else:
        if any(key != "push" and value != {} and value is not None for key, value in events.items()):
            problems.append("イベントの設定は空の object または null に限ります")
        if events["push"] != PUSH_EVENT:
            problems.append('push は branches: ["main"] だけに限ります')
    if document.get("concurrency") != CONCURRENCY:
        problems.append("concurrency は決めた 1 つの形に限ります")
    if "name" in document and (not isinstance(document["name"], str) or not document["name"]):
        problems.append("name は空でない文字列に限ります")
    if document.get("permissions") != {"contents": "read"}:
        problems.append("permissions は contents: read に限ります")

    def inspect(value):
        if isinstance(value, str):
            for expression in re.findall(r"\$\{\{.*?\}\}", value, re.DOTALL):
                if expression not in ALLOWED_EXPRESSIONS:
                    problems.append("確認していない式は使えません: " + expression)
            if re.search(r"\bsecrets\b|\bgithub\s*(?:\.\s*token\b|\[\s*['\"]token['\"]\s*\])", value, re.IGNORECASE):
                problems.append("秘密情報をワークフローへ渡せません")
            return
        if isinstance(value, list):
            for item in value:
                inspect(item)
        elif isinstance(value, dict):
            for key, child in value.items():
                if key == "permissions" and child != {"contents": "read"}:
                    problems.append("工程で権限を変更できません")
                if key in {"secrets", "container", "services", "continue-on-error", "if", "shell", "working-directory"}:
                    problems.append(f"検査対象外の設定は使えません: {key}")
                if key in {"env", "defaults"}:
                    problems.append("環境・実行の設定は native/ci/ に置いてください")
                inspect(child)

    inspect({key: value for key, value in document.items() if key != "concurrency"})
    jobs = document.get("jobs")
    if not isinstance(jobs, dict) or not jobs:
        return problems + ["jobs がありません"]
    for name, job in jobs.items():
        if not isinstance(job, dict) or "uses" in job:
            problems.append(f"{name}: 再利用ワークフローは検査対象外です")
            continue
        if set(job) - JOB_KEYS:
            problems.append(f"{name}: job の設定は needs・strategy・runs-on・timeout-minutes・steps に限ります")
        # R4Bはbuildで2回、署名後は各CPUで1回比較する。外側で打ち切らない。
        # S2L(#468)はbuildの各回の比較とqualityの単体・変異の検査、署名後の各CPUの比較を足す。
        # R4Rのpush用run 43085900763でMac Intelのbuildが48.2分・verify-universalが26.6分を使ったため、120分・60分にする。
        # R4U(#480)の比較は build の枠に入れず、ジョブ r4u で流す(2026-11-12 12:59 の決定)。
        native_timeouts = {"build": 120, "verify-universal": 60, "r4u": 30}
        native_timeouts.update(S3D_TIMEOUTS)
        # R4D-1 の比較は build の後の専用ジョブで流す。上限は 30 分。
        native_timeouts["r4d1"] = 30
        # R4D-2 の比較も build の後の専用ジョブで流す。上限は 30 分。
        native_timeouts["r4d2"] = 30
        # R4D-2b の比較も build の後の専用ジョブで流す。上限は 30 分。
        native_timeouts["r4d2b"] = 30
        # R4D-3b の比較も build の後の専用ジョブで流す。最長の 2 倍を 5 分単位に切り上げる。
        # 実測の最長は Intel Mac の 10.4 分(道具を受け取る形〈#569〉。run 52019874916)で、2 倍の 20.8 分は 25 分に切り上がるが、
        # 道具の準備が延びる前の上限 30 分より短くしない。
        native_timeouts["r4d3b"] = 30
        # R4Gは時間の枠に入らないので、別のジョブ(r4g・r4g-universal)で比較する(2026-11-12 12:59 の決定)。
        native_timeouts.update(R4G_TIMEOUTS)
        # R4Eも時間の枠に入らないので、別のジョブ(r4e・r4e-universal)で比較する。
        native_timeouts.update({"r4e": 30, "r4e-universal": 30})
        # S3I-Aの比較のジョブ(手元の所要時間の 2 倍以上。2026-11-12 12:59 の決定)。
        native_timeouts.update({"implement-guard": 45, "implement-guard-universal": 20})
        # R4A 残り 5 本は、1 回の比較の上限 900 秒 × 比較の回数 + 比較器の自己検査(900 秒)+ 準備と余裕で決める(r4a-rest は 2 回の時の値のまま 60 分〈比較は 1 回になった。#516〉、r4a-rest-universal は 1 回で 45 分)。
        native_timeouts.update({"r4a-rest": 60, "r4a-rest-universal": 45})
        # R4C(#478)の比較も別のジョブ(r4c・r4c-universal)で流す。
        # r4c は最長の 2 倍を 5 分単位に切り上げる: Intel Mac の 16.5 分(道具を受け取る形〈#569〉。run 52019874916)の 2 倍の 33 分から 35 分。
        # r4c-universal は、道具を受け取る形でまだ測っていないので変えない。
        native_timeouts.update({"r4c": 35, "r4c-universal": 60})
        # S2E(#470)の比較も別のジョブ(s2e・s2e-universal)で流す。
        native_timeouts.update(S2E_TIMEOUTS)
        # S3I-B(#475)の take の比較も別のジョブ(implement-guard-take・implement-guard-take-universal)で流す。
        native_timeouts.update(IMPLEMENT_GUARD_TAKE_TIMEOUTS)
        # S3I-C(#476)の比較も別のジョブ(implement-guard-compare・implement-guard-compare-universal)で流す。
        native_timeouts.update(IMPLEMENT_GUARD_COMPARE_TIMEOUTS)
        # R4D-3(#485)の比較も別のジョブ(r4d3)で流す。
        native_timeouts.update(R4D3_TIMEOUTS)
        # R4H-1(#550)の比較も別のジョブ(r4h・r4h-universal)で流す。
        native_timeouts.update(R4H_TIMEOUTS)
        # D2(#542)の製品の実行ファイルでの比較も別のジョブ(d2・d2-universal)で流す。
        native_timeouts.update(D2_TIMEOUTS)
        # R4X-1(#545)の比較も別のジョブ(implement-agent・implement-agent-universal)で流す。根拠は docs/testing.md の R4X-1 の節。
        native_timeouts.update(R4X1_TIMEOUTS)
        # R4J(#498)の比較のジョブ r4j(上限の式は build.py の R4J_COMMAND の横)。
        native_timeouts.update({"r4j": 30})
        # R4Q(#494)の比較はジョブ r4q で流す。上限は最初の CI で所要時間を測るまで仮に 60 分(設計の Task 3.3)。
        native_timeouts["r4q"] = 60
        # R4N(#546)の比較も別のジョブ(r4n・r4n-universal)で流す。
        native_timeouts.update(R4N_TIMEOUTS)
        # R4L(#547)の比較も別のジョブ(r4l・r4l-universal)で流す。
        native_timeouts.update(R4L_TIMEOUTS)
        # R4V(#590)の比較も別のジョブ(r4v・r4v-universal)で流す。
        native_timeouts.update(R4V_TIMEOUTS)
        # Intel Mac の比較の道具(#569)を用意するジョブ mac-tools。
        native_timeouts.update(MAC_TOOLS_TIMEOUTS)
        steps = job.get("steps")
        for step in steps if isinstance(steps, list) else []:
            command = step.get("run") if isinstance(step, dict) else None
            operation = native_build_command(command)
            if operation in native_timeouts:
                required = native_timeouts[operation]
                timeout = job.get("timeout-minutes")
                if type(timeout) is not int or timeout != required:
                    problems.append(f"{name}: timeout-minutes は {required} が必要です")
        strategy = job.get("strategy")
        valid_matrix = False
        if "strategy" in job:
            if not isinstance(strategy, dict) or set(strategy) - {"fail-fast", "matrix"}:
                problems.append(f"{name}: strategy の設定は fail-fast・matrix に限ります")
            if isinstance(strategy, dict) and "fail-fast" in strategy and not isinstance(strategy["fail-fast"], bool):
                problems.append(f"{name}: fail-fast は boolean が必要です")
            matrix = strategy.get("matrix") if isinstance(strategy, dict) else None
            rows = matrix.get("include") if isinstance(matrix, dict) else None
            if not isinstance(rows, list) or not rows or set(matrix) != {"include"}:
                problems.append(f"{name}: matrix は確認済みの機械の include 一覧に限ります")
            elif any(not isinstance(row, dict) or set(row) != {"platform", "runner"}
                     or not isinstance(row.get("platform"), str)
                     or row["platform"] not in RUNNERS
                     or RUNNERS[row["platform"]] != row["runner"] for row in rows):
                problems.append(f"{name}: matrix の対象名と機械が確認済みの組ではありません")
            else:
                valid_matrix = True
        runner = job.get("runs-on")
        if not isinstance(runner, str) or not (
                runner in RUNNERS.values() or (runner == "${{ matrix.runner }}" and valid_matrix)):
            problems.append(f"{name}: runs-on は確認済みの GitHub の機械か、その matrix.runner に限ります")
        steps = job.get("steps")
        if not isinstance(steps, list) or len(steps) < 2:
            problems.append(f"{name}: checkout と最初の検査がありません")
            continue
        if not isinstance(steps[0], dict) or not str(steps[0].get("uses", "")).startswith("actions/checkout@"):
            problems.append(f"{name}: 最初に checkout が必要です")
        if not isinstance(steps[1], dict) or steps[1].get("run") != POLICY_COMMAND:
            problems.append(f"{name}: checkout の直後に check_workflow.py が必要です")
        comparison_indices = [index for index, step in enumerate(steps) if isinstance(step, dict)
                              and native_build_command(step.get("run")) in {"build", "reproduce", "verify-universal", "r4u", "r4d1", "r4e", "r4e-universal", "implement-guard", "implement-guard-universal", "r4c", "r4c-universal"}]
        comparison_indices += [index for index, step in enumerate(steps) if isinstance(step, dict)
                               and native_build_command(step.get("run")) in R4G_TIMEOUTS]
        comparison_indices += [index for index, step in enumerate(steps) if isinstance(step, dict)
                               and native_build_command(step.get("run")) in S3D_OPERATIONS]
        comparison_indices += [index for index, step in enumerate(steps) if isinstance(step, dict)
                               and native_build_command(step.get("run")) in R4A_REST_OPERATIONS]
        comparison_indices += [index for index, step in enumerate(steps) if isinstance(step, dict)
                               and native_build_command(step.get("run")) in S2E_TIMEOUTS]
        comparison_indices += [index for index, step in enumerate(steps) if isinstance(step, dict)
                               and native_build_command(step.get("run")) in IMPLEMENT_GUARD_TAKE_TIMEOUTS]
        comparison_indices += [index for index, step in enumerate(steps) if isinstance(step, dict)
                               and native_build_command(step.get("run")) in IMPLEMENT_GUARD_COMPARE_TIMEOUTS]
        comparison_indices += [index for index, step in enumerate(steps) if isinstance(step, dict)
                               and native_build_command(step.get("run")) in R4D3_TIMEOUTS]
        comparison_indices += [index for index, step in enumerate(steps) if isinstance(step, dict) and native_build_command(step.get("run")) == "r4d2"]
        comparison_indices += [index for index, step in enumerate(steps) if isinstance(step, dict) and native_build_command(step.get("run")) == "r4d2b"]
        comparison_indices += [index for index, step in enumerate(steps) if isinstance(step, dict) and native_build_command(step.get("run")) == "r4d3b"]
        comparison_indices += [index for index, step in enumerate(steps) if isinstance(step, dict)
                               and native_build_command(step.get("run")) in R4H_TIMEOUTS]
        comparison_indices += [index for index, step in enumerate(steps) if isinstance(step, dict)
                               and native_build_command(step.get("run")) in D2_TIMEOUTS]
        comparison_indices += [index for index, step in enumerate(steps) if isinstance(step, dict)
                               and native_build_command(step.get("run")) in R4X1_TIMEOUTS]
        comparison_indices += [index for index, step in enumerate(steps) if isinstance(step, dict)
                               and native_build_command(step.get("run")) in R4J_OPERATIONS]
        # R4Q(#494)の比較も、checkout 直後の検査の後に Python 3.10.11 を用意してから流す。
        comparison_indices += [index for index, step in enumerate(steps) if isinstance(step, dict)
                               and native_build_command(step.get("run")) == "r4q"]
        comparison_indices += [index for index, step in enumerate(steps) if isinstance(step, dict)
                               and native_build_command(step.get("run")) in R4N_TIMEOUTS]
        comparison_indices += [index for index, step in enumerate(steps) if isinstance(step, dict)
                               and native_build_command(step.get("run")) in R4L_TIMEOUTS]
        comparison_indices += [index for index, step in enumerate(steps) if isinstance(step, dict)
                               and native_build_command(step.get("run")) in R4V_TIMEOUTS]
        python_indices = [index for index, step in enumerate(steps) if isinstance(step, dict)
                          and str(step.get("uses", "")).startswith("actions/setup-python@")]
        if comparison_indices and (len(python_indices) != 1 or not 2 <= python_indices[0] < min(comparison_indices)):
            problems.append(f"{name}: 比較の前、checkout 直後の検査の後に Python 3.10.11 が必要です")
        for index in comparison_indices:
            if native_build_command(steps[index].get("run")) in R4A_REST_OPERATIONS:
                prepares = [i for i, step in enumerate(steps) if isinstance(step, dict)
                            and native_build_command(step.get("run")) == "prepare"]
                if len(prepares) != 1 or not python_indices or not python_indices[0] < prepares[0] < index:
                    problems.append(f"{name}: 比較の前に、Python の後で prepare を 1 回流す必要があります(rustc の記録を照らすため)")
        for index, step in enumerate(steps):
            if not isinstance(step, dict):
                problems.append(f"{name}: step は object が必要です")
                continue
            if set(step) - {"name", "run", "uses", "with"}:
                problems.append(f"{name}: step の設定は name・run・uses・with に限ります")
            if "continue-on-error" in step or (index < 2 and "if" in step):
                problems.append(f"{name}: 必須の検査を飛ばす設定は使えません")
            if ("run" in step) == ("uses" in step):
                problems.append(f"{name}: step には run か uses のどちらか 1 つが必要です")
            if "run" in step:
                command = step["run"]
                if isinstance(command, str) and command.startswith("python3 -B native/ci/build.py ") and native_build_command(command) is None:
                    problems.append(f"{name}: build.py はコマンド名をオプションより先に指定してください")
                if not isinstance(command, str) or not (
                        SCRIPT_COMMAND.fullmatch(command) or command == DIST_LAUNCH_COMMAND):
                    problems.append(f"{name}: run は native/ci/ のスクリプトを 1 本呼ぶか、"
                                    f"配布の確かめ({DIST_LAUNCH_COMMAND})を呼ぶだけにしてください")
            if "uses" not in step:
                if "with" in step:
                    problems.append(f"{name}: with は Action だけに指定できます")
                continue
            uses = step["uses"]
            match = re.fullmatch(r"([a-zA-Z0-9_.-]+/[a-zA-Z0-9_./-]+)@([0-9a-f]{40})", str(uses))
            if match is None:
                problems.append(f"{name}: Action は完全な commit SHA で固定してください")
                continue
            action, sha = match.groups()
            if "cache" in action.lower():
                problems.append(f"{name}: キャッシュの Action は使えません")
            if VERIFIED_ACTIONS.get(action) != sha:
                problems.append(f"{name}: commit と action.yml の確認記録がない Action です: {uses}")
            settings = step.get("with", {})
            if not isinstance(settings, dict):
                problems.append(f"{name}: {action} の with は object が必要です")
                continue
            if set(settings) - ACTION_INPUTS.get(action, set()):
                problems.append(f"{name}: {action} の with に許可していないキーがあります")
            if action == "actions/setup-python" and settings != {"python-version": "3.10.11"}:
                problems.append(f"{name}: 比較用 Python は 3.10.11 だけ指定してください")
            if action == "actions/checkout":
                # 0b の浅い clone は 1 だけを許す。履歴全体や式での指定は不要。
                if "fetch-depth" in settings and (type(settings["fetch-depth"]) is not int or settings["fetch-depth"] != 1):
                    problems.append(f"{name}: fetch-depth は整数の 1 だけ指定できます")
                if settings.get("persist-credentials") is not False:
                    problems.append(f"{name}: persist-credentials: false が必要です")
                if settings.get("ref") != SOURCE_REF or settings.get("repository") != SOURCE_REPO:
                    problems.append(f"{name}: PR のソース SHA とリポジトリを明示してください")
    problems.extend(check_s3d_jobs(jobs))
    return problems


def check_s3d_jobs(jobs):
    """build を流すワークフローでは、S3D の比較のジョブを必須にする(機種をそろえ、省けない形に限る)。"""
    found = {operation: [] for operation in S3D_OPERATIONS}
    builds = False
    for job in jobs.values():
        steps = job.get("steps") if isinstance(job, dict) else None
        for step in steps if isinstance(steps, list) else []:
            operation = native_build_command(step.get("run") if isinstance(step, dict) else None)
            builds = builds or operation == "build"
            if operation in found:
                found[operation].append((job, step["run"]))
    if not builds:
        return []
    problems = []
    if any(RUNNERS.get(platform) != runner for platform, runner in S3D_BASE_RUNNERS.items()):
        problems.append("S3D の Linux の比較は基準の版の機械(Ubuntu 24.04)で流します")
    for operation, platforms in S3D_OPERATIONS.items():
        if len(found[operation]) != 1:
            problems.append(f"S3D の比較のジョブ({operation})が 1 つ必要です")
            continue
        job, command = found[operation][0]
        matrix = job.get("strategy", {}).get("matrix", {}) if isinstance(job.get("strategy"), dict) else {}
        rows = matrix.get("include") if isinstance(matrix, dict) else None
        listed = [row.get("platform") for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
        if sorted(listed) != sorted(platforms) or job.get("runs-on") != "${{ matrix.runner }}":
            problems.append(f"S3D の比較を流す機械がそろっていません({operation})")
        if command != f"python3 -B native/ci/build.py {operation} --platform '${{{{ matrix.platform }}}}'":
            problems.append(f"S3D の比較は matrix の機械ごとに流してください({operation})")
    return problems


def overlap_problems(file_name, document, names):
    # 組の名前は大文字と小文字を区別しない。名前が重なると、同じ PR の 2 本が互いを打ち切る。
    # name が無いときの GitHub の既定の名前は、ファイルのパス。
    if not isinstance(document, dict):
        return []
    name = document.get("name", f".github/workflows/{file_name}")
    if not isinstance(name, str) or not name:
        return []
    earlier = names.setdefault(name.casefold(), file_name)
    if earlier == file_name:
        return []
    return [f"{file_name}: ワークフローの名前が重なっています: {name}({earlier} と同じ)"]


def check_workflows(root=ROOT):
    folder = Path(root) / ".github/workflows"
    files = sorted([*folder.glob("*.yml"), *folder.glob("*.yaml")])
    if not files:
        return [".github/workflows/ に検査するファイルがありません"]
    problems = []
    names = {}
    for path in files:
        if path.is_symlink() or not path.is_file():
            problems.append(f"{path.name}: 通常ファイルが必要です")
            continue
        try:
            document = read_json(path)
            errors = check_document(document)
        except (OSError, ValueError) as error:
            document = None
            errors = [f"JSON 形式の YAML が必要です(重複キーも拒否します): {error}"]
        if path.name == "native.yml":
            try:
                errors = [*errors, *check_native_required(read_json(path))]
            except (OSError, ValueError):
                pass
        problems.extend(f"{path.name}: {error}" for error in errors)
        problems.extend(overlap_problems(path.name, document, names))
    return problems


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    problems = check_workflows(args.root)
    for problem in problems:
        print("ERROR: " + problem, file=sys.stderr)
    if not problems:
        print("ワークフロー: 合格")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
