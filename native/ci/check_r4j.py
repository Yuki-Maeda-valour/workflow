#!/usr/bin/env python3
"""R4J(#498)の比較器: 旧版 issue-body.py(本家 CPython 3.10.11)と Rust の検査用の実行物を比べる。

使い方:
    python3 -B native/ci/check_r4j.py --fixture <Rust の検査用の実行物>
        cargo test --locked -p dev-workflow-cli --test issue_body -- --r4j-compare
        (native/crates/cli/tests/issue_body.rs)から呼ばれる。素の cargo test --locked では呼ばれない。

- 旧版を動かす Python は R4J_PYTHON(必須)。版が 3.10.11 で、動きに関わる標準ライブラリ 17 本の SHA-256 が
  本家 3.10.11 と同じこと、旧版 3 本の SHA-256 が固定の値と同じこと、root でないこと、C コンパイラ cc が
  あることを確かめる。どれかが違えば失敗(skip しない)。
- 1 件は、旧版と Rust を、同じ絶対パスのフォルダで順に起動する。起動の前に毎回、作業のフォルダ・偽の gh・
  git・ssh の状態を同じ雛形から作り直す。子は native/ci/r4j_probe.c の起動の道具を support_native.run_command で
  起動し(疑似端末の件だけ subprocess.Popen と check_r4u.read_pty)、道具が標準入出力の向き・fd 3・資源の上限・
  信号の扱いと mask を作ってから試す処理を exec する。
- 比べる欄: 終了値と信号・標準出力と標準エラーのバイト列・作ったファイル(名前・種類・mode・中身)・入力が
  変わらないこと・偽の gh・git・ssh の呼出しの記録(argv・標準入力・環境の値の集合・fd・信号の mask と扱い・
  作業ディレクトリ・umask・RLIMIT_FSIZE)・終わった後に子が残らないこと。
  決定で比べないとした欄だけを外す: 旧版の呼出履歴の File 欄の旧版と標準ライブラリのパス(固定名にする)・
  起動の失敗の Current thread の値(形式だけ)・Mac の __CF_USER_TEXT_ENCODING(値と有無を記録する)。
- 書込みの故障は、native/ci/r4u_write_shim.c を一時フォルダで作り、旧版と Rust の両方に同じ形で差し込む。
- Mac で流せない件は、設計の閉じた一覧(/dev/full が無い・UTF-8 でない名前を作れない・共有ライブラリの差し込みが
  効かない)だけ。件数と理由を出し、成功に数えない。入っていない地域設定の名前の件は、記録だけにする。
- 一時フォルダは、成功でも失敗でも必ず消す。群ごとの件数と所要時間を、最後の行の前に出す。
"""
from __future__ import annotations

import argparse
import ast
import collections
import concurrent.futures
import dataclasses
import decimal
import difflib
import errno
import fcntl
import hashlib
import importlib.util
import json
import os
import pty
import re
import shutil
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import support_native  # noqa: E402
import support_proc  # noqa: E402

sys.path.insert(0, str(HERE))
import check_r4u  # noqa: E402

SKILLS = ROOT / "plugins/dev-workflow/skills"
LEGACY_FILES = {
    "issue-body.py": SKILLS / "do-task/scripts/issue-body.py",
    "task-digest.py": SKILLS / "create-task/scripts/task-digest.py",
    "origin-repo.py": SKILLS / "ship-task/scripts/origin-repo.py",
}
LEGACY = LEGACY_FILES["issue-body.py"]
LEGACY_SHA256 = {
    "issue-body.py": "62f52c8b3da7a86a7d223808eb1adea40641119d2e1feaff82f0d4b87f938986",
    "task-digest.py": "2ed5fb5e4fc70c1255e2622b0e9de65eef7d70fae4f6938a4507d2b7621c98c0",
    "origin-repo.py": "e79358bbae40561296c1bee56954fea59da5f8af867c1cb86846d4ebf4ffd64e",
}
PYTHON_VERSION = "3.10.11"
# 旧版 3 本の import から辿った、動きに関わる標準ライブラリ(本家 3.10.11 の値)。
STDLIB_SHA256 = {
    "json/__init__.py": "d5d41e2c29049515d295d81a6d40b4890fbec8d8482cfb401630f8ef2f77e4d5",
    "json/decoder.py": "9f02654649816145bc76f8c210a5fe3ba1de142d4d97a1c93105732e747c285b",
    "json/encoder.py": "06b881b824f71e95d72af4ab865de4c35553e791b6d959a125caac61401cc350",
    "json/scanner.py": "8604d9d03786d0d509abb49e9f069337278ea988c244069ae8ca2c89acc2cb08",
    "os.py": "70e420e105d021d5ba2ec4d8a9b2131561db6d93e800e8580ddeb86cbd6959c3",
    "genericpath.py": "9d58ad64056a89f12258a62596c2073cd9e52b459dde152f710edc0cffcd865b",
    "argparse.py": "a238b700513237e10d26056e42c5b4e42d4961ea70e15ebeef4c61c76615f004",
    "subprocess.py": "53bb0d0780e166ef4ae94f3b2a817a8aae49a84d899db1f4c31f933d429057d6",
    "selectors.py": "b16e673c110fd6a362414308ef73ffc3c15125c87361333b309791735931040d",
    "pathlib.py": "936f14a3ecc4ac5e896e4d673666d76b25a9d581f3b4c8d8d424e830fda2a69b",
    "posixpath.py": "2c770bac0680a5a180b1310102d14e1e120f2f2e8e47925b1574ec808cb8ad6d",
    "shutil.py": "4cab312042bfca2f6ce26d7240b6762c64169f602b7d8c6629f601a956b43f1b",
    "textwrap.py": "e1541a31ac906294f915cadd0d780e1e5b256dc1897b560cdaf3fbf46d104cf0",
    "urllib/parse.py": "1f840c8962b0cef795c67759bd80fe988bfb360e8841da66cb0929048514edad",
    "re.py": "018b1a2c70e8ef537cc328d1026afdeca5839392ce47235a7b8d22e1b788cdc7",
    "sre_compile.py": "800f4c7df096e10336cd54f1aa6382721d6fcb974669463fe67f7a9189e52407",
    "sre_parse.py": "dad10892e970f3b9d0ad874d893edde31c0303e39ea5e2678935129e29128c2f",
}
PROBE_SOURCE = HERE / "r4j_probe.c"
SHIM_SOURCE = HERE / "r4u_write_shim.c"
# 試す処理(親)の中だけで効く書込みの故障の差し込み(r4j_probe.c を R4J_PARENT_SHIM で作ったもの)。
PARENT_SHIM_NAME = "r4j_parent_shim.dylib" if sys.platform == "darwin" else "r4j_parent_shim.so"
FIXTURE_FLAG = "--issue-body-fixture"
FRAMES_FLAG = "--issue-body-frames"
LINUX = sys.platform.startswith("linux")
MAC = sys.platform == "darwin"
PRELOAD = "DYLD_INSERT_LIBRARIES" if MAC else "LD_PRELOAD"
CF_ENCODING = "__CF_USER_TEXT_ENCODING"
TEMP_PREFIX = "r4j-check-"
RESULT_PREFIX = "R4J の比較: "
# 1 回の起動の上限(秒)。1 件(旧版と Rust の組)の上限は、2 回の和に準備の 10 秒を足した値。
RUN_TIMEOUT = 30
PREPARE_TIMEOUT = 10
# 終わった後に子が残っていないかを待つ上限(秒)。親に回収された子は待たずに消えている。
LEFTOVER_WAIT = 5
# 単位ごとに足す群(設計の「単位の分け方」)。群の件数が 0 なら失敗にする。
REQUIRED_GROUPS = ("args", "help", "startup", "output", "checkbox", "snapshot-file", "json-depth",
                   "child", "origin", "preflight", "timeout", "timeout-real", "timeout-limits", "sigint",
                   "snapshot", "execution", "history", "update", "create", "url", "existing")
GROUP_TITLES = {"args": "引数", "help": "help", "startup": "起動", "output": "出力", "checkbox": "チェックの確かめ",
                "snapshot-file": "控えのファイル", "json-depth": "JSON の入れ子の上限", "child": "子の起動",
                "origin": "origin の判定", "preflight": "preflight の応答", "timeout": "時間切れ(短い時間)",
                "timeout-real": "時間切れ(実時間)", "timeout-limits": "時間の書式(固定期待)",
                "sigint": "SIGINT と SIGTERM", "snapshot": "snapshot の取得と保存",
                "execution": "実行の確かめ", "history": "編集履歴とページ送り", "update": "update",
                "create": "create", "url": "作成した Issue の URL", "existing": "既存のテスト"}
# 検査の入口だけが読む短い時間(設計の「維持する動作」10)。旧版は 2 行を置き換えた写しを起動する。
LIMITS_ENV = "R4J_TEST_LIMITS"
LIMITS_ERROR = ("R4J_TEST_LIMITS は gh の秒,ssh の秒 の形で書く。秒は小数点以下 3 桁までの正の数(整数の部分に"
                "余分な 0 を付けない)で、gh は 60 秒未満、ssh は 10 秒未満\n").encode("utf-8")
# 環境・PATH・雛形の値の中で、件の置き場(<件>)のパスに置き換える目印。
ROOT_MARK = b"<root>"
TRACEBACK_FIRST = b"Traceback (most recent call last):"
# 偽物の記録が現れてから信号を送るまでの秒数。
# - 根拠: 記録の直後に送ると、旧版がまだ子の起動の途中(Popen の中。子は起動済みで、communicate に入る前)にいる
#   ことがある。そこで届いた SIGINT は、旧版の子を止めずに残す(Rust は残さない)。記録の直後に送っていた版を
#   CPU に負荷をかけて流したところ、群 sigint の 20 回のうち 8 回で、旧版だけ子が残った(2026-11-27)。
# - 管理担当の判断(2026-11-28): 2026-11-11 22:31 の決定(SIGINT は、信号で終わること・終了値・最後の行・
#   それまでの標準出力・子を残さないことを比べる)と 06:58 の決定(順序を決めない競り合いは比べ方を限る)の範囲と
#   して、待ちに入った後に届くよう、記録から少し待ってから送る。起動の途中に届く競り合いは比べない。
SIGNAL_DELAY = 0.5
# 信号を送った後に作る印のファイル(<件>/ctl/signaled)。偽物の応答の until が、これを待ってから終わる。
SIGNALED = "signaled"
VALUES_FIXTURE = ROOT / "native/fixtures/r4j/values.json"

# Mac で流せない件の閉じた一覧(設計の Task 1.3)。ほかの未実施は失敗。
SKIP_DEVFULL = "/dev/full が無い"
SKIP_NON_UTF8 = "UTF-8 でない名前のファイル・フォルダを作れない"
SKIP_NO_SHIM = "共有ライブラリの差し込みが書込みに効かない"
CLOSED_LIST = (SKIP_DEVFULL, SKIP_NON_UTF8, SKIP_NO_SHIM)

FRAME_RE = re.compile(rb'  File "([^"\n]*)", line (\d+), in ([^\n]*)')
THREAD_RE = re.compile(rb"Current thread 0x([0-9a-f]{16}) \(most recent call first\):\n")
PROBE_ERROR = b"R4J_PROBE_ERROR: "


class Failure(Exception):
    """比較の不合格。"""


class Skip(Exception):
    """閉じた一覧に当たる未実施(Mac だけ)。理由は CLOSED_LIST のどれか。"""


# ---------------------------------------------------------------- 旧 Python

@dataclasses.dataclass(frozen=True)
class Python:
    path: str
    version: str
    dirs: tuple
    launcher: str | None = None


PROBE_PY = r"""
import hashlib, json, os, platform, sys, sysconfig
base = os.path.dirname(os.__file__)
digest = {}
for name in NAMES:
    with open(os.path.join(base, name), "rb") as stream:
        digest[name] = hashlib.sha256(stream.read()).hexdigest()
print(json.dumps({"version": platform.python_version(), "implementation": platform.python_implementation(),
                  "dirs": [base, sysconfig.get_path("stdlib"), sysconfig.get_path("platstdlib")],
                  "sha256": digest, "executable": sys.executable, "base_prefix": sys.base_prefix,
                  "framework": sysconfig.get_config_var("PYTHONFRAMEWORK") or ""}))
"""


def probe_python(path):
    code = PROBE_PY.replace("NAMES", repr(sorted(STDLIB_SHA256)))
    with tempfile.TemporaryDirectory(prefix="r4j-probe-") as temp:
        done = support_native.run_command([path, "-I", "-B", "-c", code], cwd=temp,
                                          env={"PATH": os.defpath, "LC_ALL": "C.UTF-8"}, timeout=60)
    if done.returncode != 0 or done.stderr or done.timed_out:
        raise Failure(f"旧版を動かす Python を調べられない: {done.returncode} {done.stderr!r}")
    return json.loads(done.stdout.decode("utf-8"))


def check_python_info(info):
    """本家 3.10.11 と同じ中身か。違えば Failure。"""
    if info["implementation"] != "CPython" or info["version"] != PYTHON_VERSION:
        raise Failure(f"R4J_PYTHON は CPython {PYTHON_VERSION} にする(実際は {info['implementation']} {info['version']})")
    wrong = sorted(name for name, digest in STDLIB_SHA256.items() if info["sha256"].get(name) != digest)
    if wrong:
        raise Failure(f"R4J_PYTHON の標準ライブラリが本家 {PYTHON_VERSION} と違う: {wrong}")


def find_python():
    given = os.environ.get("R4J_PYTHON")
    if not given:
        raise Failure("R4J_PYTHON(本家と同じ中身の CPython 3.10.11)を渡す")
    info = probe_python(given)
    try:
        path = check_r4u.direct_executable(given, info["base_prefix"], info["framework"])
    except check_r4u.Failure as exc:
        raise Failure(str(exc)) from exc
    launcher = None
    if path != given:
        launcher = given
        info = probe_python(path)
    check_python_info(info)
    dirs = []
    for directory in info["dirs"]:
        for form in (directory, os.path.realpath(directory)):
            if form not in dirs:
                dirs.append(form)
    return Python(path, info["version"], tuple(dirs), launcher)


def check_legacy():
    for name, path in LEGACY_FILES.items():
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != LEGACY_SHA256[name]:
            raise Failure(f"旧版 {name} が変わった(sha256 {digest})。比較器の固定の値と設計を見直す")


def check_environment():
    if os.geteuid() == 0:
        raise Failure("root で流さない(root 以外の通常利用者で流す)")
    if shutil.which("cc") is None:
        raise Failure("C コンパイラ cc が要る")


# ---------------------------------------------------------------- 道具を作る

def compile_tool(temp, source, name, shared, defines=()):
    out = Path(temp) / name
    command = ["cc", "-O1", "-Wall", "-Wextra", "-Werror", *(f"-D{name_}" for name_ in defines)]
    if shared:
        command += ["-fPIC", "-dynamiclib" if MAC else "-shared"]
    command += ["-o", str(out), str(source)]
    if shared and LINUX:
        command.append("-ldl")
    done = support_native.run_command(command, cwd=temp, timeout=120)
    if done.returncode != 0 or done.timed_out:
        raise Failure(f"{source.name} を作れない: " + done.stderr.decode("utf-8", "replace"))
    return out


def build_tools(temp):
    """起動の道具・R4U の差し込み・R4J の親だけの差し込み(起動の道具と同じ置き場。Context が名前で探す)。"""
    probe = compile_tool(temp, PROBE_SOURCE, "r4j_probe", False)
    shim = compile_tool(temp, SHIM_SOURCE, "r4u_write_shim.dylib" if MAC else "r4u_write_shim.so", True)
    compile_tool(temp, PROBE_SOURCE, PARENT_SHIM_NAME, True, defines=("R4J_PARENT_SHIM",))
    return probe, shim


# ---------------------------------------------------------------- 呼出履歴の段の表

def source_lines(path):
    """ファイルの行の列(改行で分ける。最後の改行の後の空の行は数えない)。"""
    lines = path.read_text(encoding="utf-8").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def function_at(tree, line):
    """その行を含む最も内側の関数の名前(どの関数にも入らなければ <module>)。呼出履歴の in の欄に当たる。

    対応するのは、def と async def の本体と、モジュールの直下の段だけ。Python の表示と違う名前になる範囲:
    - クラスの本体の段(Python はクラス名を出す。ここでは外側の関数か <module>)。
    - lambda(<lambda>)・内包表記(<listcomp> など)・生成器式(<genexpr>)の段(ここでは外側の関数の名前)。
    その種の段が表に入ると、名前が合わずに check_frame_table が不合格にする(合格の側には倒れない)。
    今の表(旧版の 4 行と argparse.py の 32 行)には、その種の段は無い。
    """
    best = None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.lineno <= line <= node.end_lineno:
            if best is None or node.lineno > best.lineno:
                best = node
    return "<module>" if best is None else best.name


def check_frames(python, rust):
    """Rust の段の表の各行が、旧版と本家 3.10.11 の標準ライブラリのその行と同じで、関数名もその行を含む関数か。"""
    with tempfile.TemporaryDirectory(prefix="r4j-frames-") as temp:
        done = support_native.run_command([rust, FRAMES_FLAG], cwd=temp, env={"PATH": os.defpath}, timeout=60)
    if done.returncode != 0 or done.timed_out:
        raise Failure(f"段の表を取れない: {done.returncode} {done.stderr!r}")
    table = json.loads(done.stdout)
    return check_frame_table(python, table)


def check_frame_table(python, table):
    if not table:
        raise Failure("段の表が空")
    base = python.dirs[0]
    cache = {}
    for file, line, name, source in table:
        if file in LEGACY_FILES:
            path = LEGACY_FILES[file]
        elif file in STDLIB_SHA256:
            path = Path(base) / file
        else:
            raise Failure(f"段の表に、照らせないファイルがある: {file}")
        if path not in cache:
            cache[path] = (source_lines(path), ast.parse(path.read_text(encoding="utf-8"), str(path)))
        lines, tree = cache[path]
        if not isinstance(line, int) or isinstance(line, bool) or not 1 <= line <= len(lines):
            raise Failure(f"段の表の {file} の行番号 {line!r} が、ファイルの行の範囲(1〜{len(lines)})の外")
        if lines[line - 1] != source:
            raise Failure(f"段の表の {file}:{line}({name})が元の行と違う: {source!r} / {lines[line - 1]!r}")
        expected = function_at(tree, line)
        if name != expected:
            raise Failure(f"段の表の {file}:{line} の関数名 {name!r} が、その行を含む関数 {expected!r} と違う")
    return len(table)


# ---------------------------------------------------------------- 偽の gh・git・ssh

FAKE_SOURCE = r'''
import json, os, sys, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
name = sys.argv[1]
args = [os.fsencode(a).hex() for a in sys.argv[2:]]
path = HERE / (name + ".json")
state = json.loads(path.read_text()) if path.exists() else {"responses": []}
used_path = HERE / (name + ".used.json")
used = json.loads(used_path.read_text()) if used_path.exists() else []


def write_all(fd, data):
    while data:
        data = data[os.write(fd, data):]


for index, response in enumerate(state["responses"]):
    if response.get("once") and index in used:
        continue
    want = response["args"]
    mode = response.get("mode", "exact")
    if mode == "exact":
        hit = args == want
    elif mode == "suffix":
        hit = len(want) <= len(args) and args[len(args) - len(want):] == want
    else:
        hit = args[:len(want)] == want
    if not hit:
        continue
    if response.get("once"):
        used.append(index)
        used_path.write_text(json.dumps(used))
    if response.get("sleep"):
        time.sleep(response["sleep"])
    if response.get("touch"):
        # 作業ディレクトリに出力先を先に作る(create の控えの保存の失敗を起こす)。
        open(response["touch"], "x").close()
    if response.get("until"):
        # 比較器が信号を送った印(<件>/ctl/signaled)ができるまで待つ(上限 until 秒)。信号の前に終わらない。
        deadline = time.monotonic() + response["until"]
        while not (HERE.parent / "ctl" / "signaled").exists() and time.monotonic() < deadline:
            time.sleep(0.005)
    write_all(1, bytes.fromhex(response.get("stdout", "")))
    write_all(2, bytes.fromhex(response.get("stderr", "")))
    if response.get("hold") and os.fork() == 0:
        # 孫: 標準出力と標準エラーを持ったまま眠る(記録しない。親は先に終わる)。
        time.sleep(response["hold"])
        os._exit(0)
    if response.get("close"):
        # 標準出力と標準エラーを閉じてから眠る(読み終えた後の、子の終わりの待ちで時間切れにする)。
        os.close(1)
        os.close(2)
        time.sleep(response["close"])
    if response.get("signal"):
        os.kill(os.getpid(), response["signal"])
    os._exit(response.get("exit", 0))
write_all(2, b"r4j fake " + name.encode() + b": no response\n")
os._exit(99)
'''

SAFE_GIT = ("--no-pager", "--no-replace-objects", "-c", "core.fsmonitor=", "-c", "core.hooksPath=/dev/null",
            "-c", "core.ignoreCase=false", "-c", "core.splitIndex=false", "-c", "core.ignoreStat=false",
            "-c", "commit.gpgSign=false", "-c", "push.gpgSign=false", "-c", "filter.lfs.smudge=",
            "-c", "filter.lfs.clean=", "-c", "filter.lfs.process=", "-c", "filter.lfs.required=false")


def hexes(args):
    return [(arg if isinstance(arg, bytes) else arg.encode("utf-8")).hex() for arg in args]


def response(args, stdout=b"", stderr=b"", exit=0, mode="exact", once=False, sleep=None, hold=None, close=None,
             signal=None, until=None, touch=None):
    item = {"args": hexes(args), "mode": mode, "stdout": stdout.hex(), "stderr": stderr.hex(), "exit": exit}
    if once:
        item["once"] = True
    for key, value in (("sleep", sleep), ("hold", hold), ("close", close), ("signal", signal), ("until", until),
                       ("touch", touch)):
        if value:
            item[key] = value
    return item


def git_origin(url="https://github.com/example/project.git"):
    """origin が 1 つの https の URL を返す偽の git(TLS の検証は既定のまま)。"""
    raw = url.encode()
    return {"responses": [
        response(["remote"], b"origin\n", mode="suffix"),
        response(["config", "--get", "remote.origin.vcs"], exit=1, mode="suffix"),
        response(["remote", "get-url", "--all", "origin"], raw + b"\n", mode="suffix"),
        response(["remote", "get-url", "--push", "--all", "origin"], raw + b"\n", mode="suffix"),
        response(["config", "--type=bool", "--get-urlmatch", "http.sslverify", raw], exit=1, mode="suffix"),
    ]}


# ---------------------------------------------------------------- ケース

@dataclasses.dataclass
class Case:
    id: str
    group: str
    argv: list = dataclasses.field(default_factory=list)
    # 子の環境へ足す変数(値が None なら外す)。基準は PATH(偽物の置き場だけ)と LC_ALL=C.UTF-8。
    env: dict = dataclasses.field(default_factory=dict)
    stdin: str = "devnull"
    stdout: str = "pipe"
    stderr: str = "pipe"
    fd3: bool = False
    rlimit_fsize: int | None = None
    # {信号の番号: "default" | "ignore"}
    signals: dict = dataclasses.field(default_factory=dict)
    block: tuple = ()
    # 共有ライブラリの差し込みの規則(r4u_write_shim.c の R4U_SHIM_RULES)。
    shim: str | None = None
    # 親だけの差し込みの規則(r4j_probe.c の R4J_SHIM_RULES。fd=<番号>,prefix=<16 進>,errno=<番号>)。子の起動の
    # 失敗と書込みの失敗が重なる件に使う(R4U の差し込みは旧版の vfork の子の中でも動き、旧版の知らせを壊すため)。
    pshim: str | None = None
    # 疑似端末の窓の列の数(stdout="pty" のとき)。
    pty_columns: int = 0
    # 作業のフォルダの雛形 {相対パス: バイト列}。
    files: dict = dataclasses.field(default_factory=dict)
    # 偽物の状態 {"gh"|"git"|"ssh": {"responses": [...]}}。
    fakes: dict = dataclasses.field(default_factory=dict)
    timeout: float = RUN_TIMEOUT
    # 旧版と Rust の結果を記録だけして、成功に数えない(入っていない地域設定の名前など)。
    record_only: str | None = None
    # 起動の失敗の Current thread の値を、形式だけで比べる(2026-11-11 17:45 の決定)。
    fatal: bool = False
    # 検査の入口の短い時間 "<gh の秒>,<ssh の秒>"(Rust へ R4J_TEST_LIMITS で渡し、旧版は 2 行を置き換えた写し)。
    limits: str | None = None
    # 短い時間の件で、上限の前に届くはずの所: 偽物の名前(その偽物が呼ばれて待つ所)か "end"(時間切れにならずに終わる)。
    # 届かずに上限が切れた回だけ、run_case が両側を延ばして流し直す(#623)。
    reaches: str | None = None
    # 件の置き場に足す物 {相対パス: "recorder"(記録の道具の写し)| 雛形(make_input と同じ形)}。
    bins: dict = dataclasses.field(default_factory=dict)
    # <件>/bin から外す偽物の名前。
    drop: tuple = ()
    # 起動の道具が exec の環境の末尾にそのまま足す項目(同じ名前の重複・`=` で始まる項目・`=` の無い項目)。
    rawenv: tuple = ()
    # (偽物の名前, 信号の番号): その偽物の記録が現れたら、試す処理の pid へ os.kill で送る。
    signal_at: tuple | None = None
    # 標準エラーの比べ方。"all" は全バイト、"sigint" は最初の行と最後の行 KeyboardInterrupt だけ
    # (2026-11-11 22:31 の決定)。
    compare: str = "all"
    # 子が残ってよい(SIGTERM の件)。残った数を旧版と Rust で比べ、片付ける。
    leftover_ok: bool = False
    # 1 回の起動の所要時間の範囲(秒。実時間の時間切れの件)。
    duration: tuple | None = None
    # 起動の道具が exec の直前に作業のフォルダを消す(作業ディレクトリが消えた状態。作業のフォルダは空にする)。
    rmdir_cwd: bool = False


@dataclasses.dataclass
class Observation:
    kind: str
    exit: int
    stdout: bytes
    stderr: bytes
    created: dict
    records: list
    leftover: list
    shim_records: int | None = None
    cf_values: tuple = ()
    seconds: float = 0.0
    # 親だけの差し込みの記録(試す処理の書込みの数, 失敗させた数)。
    pshim_records: tuple | None = None


class Context:
    def __init__(self, python, rust, probe, shim, temp, fake_python=None):
        self.python = python
        self.rust = str(rust)
        self.probe = Path(probe)
        self.shim = Path(shim)
        self.temp = Path(temp)
        self.fake_python = fake_python or sys.executable
        self.counter = 0
        self.lock = threading.Lock()
        self.cf = {}
        self.norm = Normalizer(python)
        # 共有ライブラリの差し込みが効くか(probe_shim の結果)。None は試していない(効くものとして扱う)。
        self.shim_works = None
        self.pshim = self.probe.parent / PARENT_SHIM_NAME
        self.pshim_works = None
        self.copies = {}

    def legacy_path(self, limits):
        """旧版のパス。limits があれば、TIMEOUT と SSH_TIMEOUT の 2 行だけを置き換えた写し(行番号は同じ)。"""
        if not limits:
            return LEGACY
        with self.lock:
            if limits not in self.copies:
                self.copies[limits] = make_legacy_copy(Path(tempfile.mkdtemp(prefix="legacy-", dir=self.temp)),
                                                       limits, self.norm)
            return self.copies[limits]

    def new_case_root(self):
        with self.lock:
            self.counter += 1
            number = self.counter
        root = self.temp / f"case-{number}"
        root.mkdir()
        return root


def raw(value):
    return value if isinstance(value, bytes) else value.encode("utf-8")


def python_literal(seconds):
    """R4J_TEST_LIMITS の秒を、旧版の写しの数の字面にする(小数の部分が 0 だけなら整数。Rust の
    TimeoutExpired の文は、整数の秒を int、ほかを float の str で出す)。"""
    whole, _, fraction = seconds.partition(".")
    return whole if not fraction or not fraction.strip("0") else seconds


def make_legacy_copy(base, limits, norm):
    """旧版 3 本を base/skills/<原本と同じ並び> に写し、2 行だけを置き換える。固定名の対応を norm に足す。"""
    gh, ssh = (python_literal(part) for part in limits.split(","))
    edits = {"issue-body.py": ("TIMEOUT = 60", f"TIMEOUT = {gh}"),
             "origin-repo.py": ("SSH_TIMEOUT = 10", f"SSH_TIMEOUT = {ssh}")}
    out = None
    for name, source in LEGACY_FILES.items():
        relative = source.relative_to(SKILLS)
        target = base / "skills" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        lines = source.read_text(encoding="utf-8").split("\n")
        if name in edits:
            old, new = edits[name]
            hits = [index for index, line in enumerate(lines) if line == old]
            if len(hits) != 1:
                raise Failure(f"旧版の写しで置き換える行 {old!r} が 1 つでない: {hits}")
            lines[hits[0]] = new
        target.write_text("\n".join(lines), encoding="utf-8")
        norm.exact[os.fsencode(str(target))] = name.encode()
        norm.exact[os.fsencode(os.path.realpath(target))] = name.encode()
        if name == "issue-body.py":
            out = target
    return out


def with_root(value, root):
    # 実体のパスにする(Mac の /var は /private/var への symlink で、getcwd は実体のパスを返すため)。
    return raw(value).replace(ROOT_MARK, os.fsencode(os.path.realpath(root)))


def child_env(ctx_root, case, shim_vars=None):
    env = {b"PATH": str(ctx_root / "bin").encode(), b"LC_ALL": b"C.UTF-8"}
    for key, value in case.env.items():
        key = raw(key)
        if value is None:
            env.pop(key, None)
        else:
            env[key] = with_root(value, ctx_root)
    return env


def prepare(root, case, ctx):
    """作業のフォルダ・偽物・記録の置き場を、雛形から作り直す。"""
    extra = {os.fsdecode(raw(relative)).split("/")[0] for relative in case.bins}
    for name in ("work", "bin", "fake", "records", "ctl", *sorted(extra)):
        path = root / name
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.exists():
            restore_and_remove(path)
    (root / "work").mkdir(mode=0o700)
    for relative, data in case.files.items():
        make_input(os.path.join(os.fsencode(str(root / "work")), raw(relative)), data)
    (root / "bin").mkdir()
    (root / "fake").mkdir()
    (root / "records").mkdir()
    (root / "ctl").mkdir()
    (root / "fake" / "fake.py").write_text(FAKE_SOURCE)
    head = b"\0".join([os.fsencode(ctx.fake_python), b"-I", b"-B", os.fsencode(str(root / "fake" / "fake.py"))]) + b"\0"
    for name in ("gh", "git", "ssh"):
        shutil.copy2(ctx.probe, root / "bin" / name)
        (root / "fake" / f"{name}.argv").write_bytes(head)
        (root / "fake" / f"{name}.json").write_text(json.dumps(case.fakes.get(name, {"responses": []})))
    for name in case.drop:
        (root / "bin" / name).unlink()
    for relative, spec in case.bins.items():
        path = os.path.join(os.fsencode(str(root)), raw(relative))
        if spec == "recorder":
            os.makedirs(os.path.dirname(path), exist_ok=True)
            shutil.copy2(ctx.probe, path)
        else:
            make_input(path, spec)


def make_input(path, data):
    """雛形の 1 つを作る。data はバイト列か {"kind": "dir" | "fifo" | "symlink" | "file", …}。

    Mac で UTF-8 でない名前が拒否されたら、閉じた一覧の 2(未実施)にする(親のフォルダを作るときも同じ)。
    """
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if isinstance(data, dict):
            kind = data["kind"]
            if kind == "dir":
                # 中の雛形を先に並べたフォルダ(makedirs が作った)は、mode だけを変える。
                if not os.path.isdir(path):
                    os.mkdir(path, 0o700)
                os.chmod(path, data.get("mode", 0o700))
            elif kind == "fifo":
                os.mkfifo(path, 0o600)
            elif kind == "symlink":
                os.symlink(raw(data["target"]), path)
            elif kind == "file":
                with open(path, "xb") as stream:
                    stream.write(raw(data.get("data", b"")))
                os.chmod(path, data.get("mode", 0o600))
            else:
                raise Failure(f"知らない雛形の種類: {kind}")
        else:
            with open(path, "xb") as stream:
                stream.write(raw(data))
    except OSError as exc:
        if MAC and exc.errno in (errno.EILSEQ, errno.EINVAL):
            try:
                os.fsdecode(path).encode("utf-8")
            except UnicodeEncodeError:
                raise Skip(SKIP_NON_UTF8) from exc
        raise


def restore_and_remove(path):
    for directory, dirs, files in os.walk(path):
        for name in dirs:
            try:
                os.chmod(os.path.join(directory, name), 0o700, follow_symlinks=False)
            except (OSError, NotImplementedError):
                pass
    shutil.rmtree(path)


def snapshot(path):
    """作業のフォルダの名前・種類・mode・中身(入力が変わらないことは mtime と inode も見る)。"""
    result = {}
    for directory, dirs, files in os.walk(path):
        dirs.sort()
        for name in sorted(dirs) + sorted(files):
            full = os.path.join(directory, name)
            relative = os.path.relpath(full, path)
            st = os.lstat(full)
            if stat.S_ISDIR(st.st_mode):
                # フォルダの mtime は中にファイルを作ると変わるので、種類と mode だけを見る。
                result[relative] = (stat.S_IFMT(st.st_mode), stat.S_IMODE(st.st_mode), None, None, None)
                continue
            if stat.S_ISREG(st.st_mode):
                try:
                    with open(full, "rb") as stream:
                        content = stream.read()
                except PermissionError:
                    # 読めない雛形(mode 000)は、大きさだけを見る。
                    content = ("読めない", st.st_size)
            elif stat.S_ISLNK(st.st_mode):
                content = os.readlink(full)
            else:
                content = None
            result[relative] = (stat.S_IFMT(st.st_mode), stat.S_IMODE(st.st_mode), content, st.st_mtime_ns,
                                st.st_ino)
    return result


def launch_args(case, root):
    args = ["--pid-file", str(root / "ctl" / "pid")]
    for which, spec in (("stdin", case.stdin), ("stdout", case.stdout), ("stderr", case.stderr)):
        if spec in ("pipe", "pty") or (which == "stdin" and spec == "devnull"):
            continue
        if spec == "devfull" and not os.path.exists("/dev/full"):
            raise Skip(SKIP_DEVFULL)
        if spec == "dir":
            spec = "dir:" + str(root / "work")
        elif spec == "file":
            spec = "file:" + str(root / "ctl" / f"{which}.out")
        args += [f"--{which}", spec]
    if case.fd3:
        args.append("--fd3")
    if case.rmdir_cwd:
        args.append("--rmdir-cwd")
    if case.rlimit_fsize is not None:
        args += ["--rlimit-fsize", str(case.rlimit_fsize)]
    for number, how in sorted(case.signals.items()):
        args += ["--signal", f"{int(number)}={how}"]
    for number in case.block:
        args += ["--block", str(int(number))]
    if case.shim is not None:
        args += ["--setenv", f"{PRELOAD}={root / 'ctl' / 'shim.so'}", "--setenv",
                 f"R4U_SHIM_LOG={root / 'ctl' / 'shim.log'}", "--setenv", f"R4U_SHIM_RULES={case.shim}"]
    if case.pshim is not None:
        if case.shim is not None:
            raise Failure(f"{case.id}: 2 つの差し込みは同時に使えない")
        args += ["--setenv", f"{PRELOAD}={root / 'ctl' / 'pshim.so'}", "--setenv",
                 f"R4J_SHIM_PID_FILE={root / 'ctl' / 'pid'}", "--setenv", f"R4J_SHIM_LOG={root / 'ctl' / 'pshim.log'}",
                 "--setenv", f"R4J_SHIM_RULES={case.pshim}"]
    for entry in case.rawenv:
        args += ["--rawenv", with_root(entry, root)]
    return args


def run_side(ctx, root, case, kind):
    prepare(root, case, ctx)
    if case.shim is not None:
        shutil.copy2(ctx.shim, root / "ctl" / "shim.so")
    if case.pshim is not None:
        shutil.copy2(ctx.pshim, root / "ctl" / "pshim.so")
    before = snapshot(root / "work")
    argv = [with_root(arg, root) for arg in case.argv]
    if kind == "legacy":
        command = [os.fsencode(ctx.python.path), b"-B", os.fsencode(str(ctx.legacy_path(case.limits))), *argv]
    else:
        command = [os.fsencode(ctx.rust), FIXTURE_FLAG.encode(), *argv]
    launch = [os.fsencode(str(ctx.probe)), b"launch", *[raw(a) for a in launch_args(case, root)], b"--", *command]
    env = child_env(root, case)
    if case.limits is not None:
        # 旧版の写しは読まないが、同じ環境を子へ渡すために両方へ渡す。
        env[LIMITS_ENV.encode()] = case.limits.encode()
    work = root / "work"
    watcher = SignalAt(root, case) if case.signal_at else None
    started = time.monotonic()
    if case.stdout == "pty":
        code, stdout, stderr, timed_out, pgid = run_pty(launch, work, env, case, root, os.fsdecode(command[0]))
    else:
        done = support_native.run_command(launch, cwd=work, env=env, timeout=case.timeout)
        code, stdout, stderr, timed_out = done.returncode, done.stdout, done.stderr, done.timed_out
        pgid = read_pid(root)
    seconds = time.monotonic() - started
    side = {"legacy": "旧版", "rust": "Rust"}[kind]
    if watcher is not None and not watcher.finish() and not timed_out:
        raise Failure(f"{case.id}/{side}: {case.signal_at[0]} の記録が現れず、信号を送れなかった")
    if timed_out:
        remain = settle(root, pgid)
        left = f"。止めても残った: {remain}" if remain else ""
        raise Failure(f"{case.id}/{side}: 時間切れ({case.timeout} 秒の上限に当たった){left}")
    if PROBE_ERROR in stderr:
        raise Failure(f"{case.id}/{side}: 起動の道具が準備に失敗した: {stderr!r}")
    if case.stdout == "file":
        stdout = (root / "ctl" / "stdout.out").read_bytes()
    if case.stderr == "file":
        stderr = (root / "ctl" / "stderr.out").read_bytes()
    records, record_paths = load_records(root / "records")
    leftover = check_leftover(root, pgid, record_paths)
    after = snapshot(work) if work.exists() else {}
    changed = sorted(name for name, value in before.items() if after.get(name) != value)
    if changed:
        raise Failure(f"{case.id}/{side}: 入力のファイルが変わった: {changed}")
    created = {name: value[:3] for name, value in after.items() if name not in before}
    shim_records = None
    if case.shim is not None:
        log = root / "ctl" / "shim.log"
        shim_records = shim_writes(log.read_bytes() if log.exists() else b"")
    pshim_records = None
    if case.pshim is not None:
        log = root / "ctl" / "pshim.log"
        lines = (log.read_bytes() if log.exists() else b"").split(b"\n")
        pshim_records = (lines.count(b"w") + lines.count(b"f"), lines.count(b"f"))
    cf = []
    normalized = []
    for record in records:
        record, value = normalize_record(record)
        normalized.append(record)
        cf.append(value)
    return Observation(kind, code, stdout, stderr, created, normalized, leftover, shim_records, tuple(cf), seconds,
                       pshim_records)


def running_child(pid):
    """pid が、この比較器の Popen の子(起動の道具。exec の後も同じ pid)で、まだ終わっていないか。

    os.waitid(WNOWAIT) は回収しないので、Popen の待ちを邪魔しない。終わった子(回収前のゾンビ)と回収済みの子
    (ChildProcessError)は偽。回収されるまで pid は再利用されないので、真なら別のプロセスへ送らない。

    Mac の Python には os.waitid が無い。そこでは ps(共通の補助 support_native.run_command で起動する)で、
    状態が Z(回収前のゾンビ)でなく、親がこの比較器であるときだけ真にする(同じ決まり。Mac の実機では未確認)。"""
    if not hasattr(os, "waitid"):
        done = support_native.run_command(["ps", "-o", "stat=,ppid=", "-p", str(pid)], cwd="/",
                                          env={"PATH": os.defpath, "LC_ALL": "C"}, timeout=10)
        fields = done.stdout.decode("ascii", "replace").split()
        return (done.returncode == 0 and len(fields) == 2 and not fields[0].startswith("Z")
                and fields[1] == str(os.getpid()))
    try:
        return os.waitid(os.P_PID, pid, os.WEXITED | os.WNOWAIT | os.WNOHANG) is None
    except ChildProcessError:
        return False


class SignalAt(threading.Thread):
    """偽物の記録が現れたら、試す処理の pid(起動の道具が書いた pid のファイル)へ os.kill で信号を送る。"""

    def __init__(self, root, case):
        super().__init__(daemon=True)
        self.root, self.name, self.number = root, case.signal_at[0], case.signal_at[1]
        self.limit = case.timeout
        self.stop = threading.Event()
        self.sent = False
        self.start()

    def run(self):
        deadline = time.monotonic() + self.limit
        while not self.stop.is_set() and time.monotonic() < deadline:
            for path in sorted((self.root / "records").glob("call-*.json")):
                try:
                    record = json.loads(path.read_text())
                except (OSError, ValueError):
                    continue  # 書いている途中
                if bytes.fromhex(record["name"]).decode() == self.name:
                    pid = read_pid(self.root)
                    if pid is not None:
                        if self.stop.wait(SIGNAL_DELAY) or not running_child(pid):
                            return  # もう終わっていた(送れなかった。呼出元が不合格にする)
                        # 確かめた後に子が終わっても、回収までは pid が再利用されないので、ゾンビへの kill は無害。
                        # 比較器の Popen の子の回収は信号の後にしか起きない(until と long の件。子は信号を待つ)。
                        os.kill(pid, self.number)
                        self.sent = True
                        (self.root / "ctl" / SIGNALED).touch()
                        return
            time.sleep(0.002)

    def finish(self):
        self.stop.set()
        self.join(timeout=10)
        return self.sent


def shim_writes(data):
    """共有ライブラリの差し込みが記録した write の数(環境の行は数えない。途中で切れた行は失敗)。"""
    if data and not data.endswith(b"\n"):
        raise Failure("書込みの記録が途中で切れた")
    count = 0
    for line in data.decode("ascii").splitlines():
        if "env" not in json.loads(line):
            count += 1
    return count


def read_pid(root):
    try:
        return int((root / "ctl" / "pid").read_text())
    except (OSError, ValueError):
        return None


def run_pty(launch, work, env, case, root, owner):
    """疑似端末を標準出力にして流す(R4U の比較器と同じく Popen と check_r4u.read_pty)。

    時間切れでは、群の先頭(試す処理)が生きているうちに、support_proc.cleanup で群ごと止めて試す処理を回収する
    (群の記録 ctl/group.json を渡す。cleanup は、先頭の pgid が記録と同じで、コマンド行に owner〈起動した実行物の
    パス〉を含むときだけ群を止める)。続けて記録した偽物を止め、上限つきの communicate で回収する(孫がパイプを
    持ち続けても待ち続けない)。群に残ったものは、呼出元が settle で確かめる。
    """
    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, case.pty_columns, 0, 0))
    sink, notes = [], []
    stop, done = threading.Event(), threading.Event()
    reader = threading.Thread(target=check_r4u.read_pty, args=(master, slave, sink, stop, done, notes), daemon=True)
    proc = subprocess.Popen(launch, cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=slave,
                            stderr=subprocess.PIPE, start_new_session=True)
    reader.start()
    timed_out = False
    try:
        try:
            _, stderr = proc.communicate(timeout=case.timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            stop_group(root, proc, owner)
            _, paths = load_records(root / "records")
            support_proc.cleanup(root, records=paths)
            try:
                _, stderr = proc.communicate(timeout=LEFTOVER_WAIT)
            except subprocess.TimeoutExpired as exc:
                # 途中までの標準エラーは exc.stderr から取る(無ければ空)。本家 3.10.11 の subprocess.py では、
                # communicate が最初の呼出しから読んだ分を _fileobj2output に溜め続け、_check_timeout が溜めた分を
                # TimeoutExpired の stderr に入れる(何も読んでいなければ None)。時間切れは必ず不合格にする
                # (run_side が Failure を投げる)ので、結果は変わらない。
                stderr = exc.stderr or b""
                proc.stderr.close()
                proc.wait()
    finally:
        stop.set()
        reader.join(timeout=check_r4u.PTY_MARKER_TIMEOUT + 10)
        if not reader.is_alive():
            os.close(master)
            os.close(slave)
    if reader.is_alive():
        raise Failure(f"{case.id}: 疑似端末を読み切れない")
    if not timed_out and not done.is_set():
        raise Failure(f"{case.id}: 疑似端末の終わりの目印が出なかった({notes[0] if notes else '理由なし'})")
    return proc.returncode, b"".join(sink), stderr or b"", timed_out, proc.pid


def load_records(directory):
    records, paths = [], []
    for path in sorted(directory.glob("call-*.json")):
        try:
            records.append(json.loads(path.read_text()))
        except ValueError as exc:
            raise Failure(f"呼出しの記録が壊れている: {path.name}") from exc
        paths.append(path)
    return records, paths


def normalize_record(record):
    """比べる形にする。pid と pgid は外す。環境は並びを比べず(値の多重集合)、Mac の CF の変数は外して記録する。"""
    env = [bytes.fromhex(item) for item in record["env"]]
    cf = None
    if MAC:
        kept = []
        for item in env:
            if item.startswith(CF_ENCODING.encode() + b"="):
                cf = item
            else:
                kept.append(item)
        env = kept
    stdin = dict(record["stdin"])
    if "data" in stdin:
        stdin["data"] = bytes.fromhex(stdin["data"])
    return {
        "name": bytes.fromhex(record["name"]).decode(),
        "argv": [bytes.fromhex(item) for item in record["argv"]],
        "cwd": None if record["cwd"] is None else bytes.fromhex(record["cwd"]),
        "env": sorted(env),
        "fds": record["fds"],
        "blocked": record["blocked"],
        "ignored": record["ignored"],
        "umask": record["umask"],
        "fsize": record["fsize"],
        "stdin": stdin,
    }, cf


def stop_group(root, proc, owner):
    """群の先頭(proc)が生きているうちに、群ごと止めて proc を回収する(support_proc.cleanup の groups と children)。
    止められなかった番号を返す。"""
    group = root / "ctl" / "group.json"
    group.write_text(json.dumps({"pid": proc.pid, "pgid": proc.pid}))
    return support_proc.cleanup(owner, children=(proc,), groups=[group])


def settle(root, pgid):
    """時間切れの後: 群はもう止めてある(パイプの件は support_native.run_command が群へ TERM と KILL を送り、
    疑似端末の件は stop_group が support_proc.cleanup で止めた)。記録した偽物を support_proc.cleanup で止め、
    群が消えるまで待つ。残った番号を返す(呼出元が不合格にする)。"""
    _, paths = load_records(root / "records")
    remain = support_proc.cleanup(root, records=paths)
    if pgid is not None and not support_proc.wait_absent(pgid, timeout=LEFTOVER_WAIT * 2, send=os.killpg):
        remain.append(pgid)
    return remain


def check_leftover(root, pgid, record_paths):
    """終わった後に、同じ群に子が残っていないか。残っていれば片付けて、残っていた番号を返す。

    群(起動の道具の pid)と、記録した偽物の pid を、それぞれ LEFTOVER_WAIT 秒まで待つ(親に回収された子は待たずに
    消えている)。残っていれば、その時点の記録を読み直して support_proc.cleanup で止め、群が消えるまで待つ。
    """
    left = []
    if pgid is not None and not support_proc.wait_absent(pgid, timeout=LEFTOVER_WAIT, send=os.killpg):
        left.append(pgid)
    for path in record_paths:
        found = support_proc.read_record(path)
        if found and not support_proc.wait_absent(found[0], timeout=LEFTOVER_WAIT):
            left.append(found[0])
    if left:
        # 群の先頭(試す処理)は終わって回収済みなので、群ごとは止められない(support_proc.cleanup は先頭が生きて
        # いるときだけ群を止める)。記録した偽物を止め、群が消えなければ不合格にする。
        _, paths = load_records(root / "records")
        remain = support_proc.cleanup(root, records=paths)
        if pgid is not None and not support_proc.wait_absent(pgid, timeout=LEFTOVER_WAIT * 2, send=os.killpg):
            remain.append(pgid)
        if remain:
            raise Failure(f"残った子を片付けられない: {remain}")
    return sorted(set(left))


# ---------------------------------------------------------------- 固定名

class Normalizer:
    """旧版の呼出履歴の File 欄だけを固定名にする(2026-11-11 17:58・22:26・22:38 の決定)。"""

    def __init__(self, python):
        self.exact = {os.fsencode(str(path)): name.encode() for name, path in LEGACY_FILES.items()}
        for name, path in LEGACY_FILES.items():
            self.exact[os.fsencode(os.path.realpath(path))] = name.encode()
        self.dirs = [os.fsencode(directory).rstrip(b"/") + b"/" for directory in python.dirs]

    def fixed(self, path):
        if path in self.exact:
            return self.exact[path]
        if path in {name.encode() for name in LEGACY_FILES} | {name.encode() for name in STDLIB_SHA256}:
            return path
        for directory in self.dirs:
            if path.startswith(directory) and path[len(directory):].decode("utf-8", "replace") in STDLIB_SHA256:
                return path[len(directory):]
        raise Failure(f"本家 3.10.11 と照らしていないファイルの段がある: {path!r}")

    def map(self, data):
        lines = data.split(b"\n")
        for index, line in enumerate(lines):
            if not line.startswith(b'  File "'):
                continue
            found = FRAME_RE.fullmatch(line)
            if not found:
                raise Failure(f"呼出履歴の段が途中で切れた(この単位では期待を作らない): {line!r}")
            lines[index] = b'  File "' + self.fixed(found.group(1)) + b'", line ' + found.group(2) + b", in " + \
                found.group(3)
        return b"\n".join(lines)


def mask_thread(data):
    """起動の失敗の Current thread の値を、形式を確かめてから目印にする。"""
    found = THREAD_RE.findall(data)
    if len(found) != 1:
        raise Failure(f"起動の失敗の Current thread の行が 1 つでない: {data!r}")
    return THREAD_RE.sub(b"Current thread 0x<thread> (most recent call first):\n", data)


# ---------------------------------------------------------------- 比べる

def first_difference(left, right):
    for index, (a, b) in enumerate(zip(left, right)):
        if a != b:
            return index
    return min(len(left), len(right))


def describe(name, left, right):
    if isinstance(left, bytes) and isinstance(right, bytes):
        at = first_difference(left, right)
        lines = difflib.unified_diff(left.decode("utf-8", "backslashreplace").splitlines(),
                                     right.decode("utf-8", "backslashreplace").splitlines(),
                                     "旧版", "Rust", lineterm="", n=2)
        return (f"{name} が違う(旧版 {len(left)} バイト・Rust {len(right)} バイト・最初の違いは {at} バイト目)\n"
                + "\n".join(list(lines)[:40]))
    return f"{name} が違う: 旧版 {left!r} / Rust {right!r}"


def compare_obs(case, legacy, rust):
    """比べる欄のどれかが違えば Failure。"""
    problems = []
    if legacy.exit != rust.exit:
        problems.append(describe("終了値(負は信号)", legacy.exit, rust.exit))
    if legacy.stdout != rust.stdout:
        problems.append(describe("標準出力", legacy.stdout, rust.stdout))
    if case.compare == "sigint":
        for obs in (legacy, rust):
            lines = obs.stderr.split(b"\n")
            if lines[0] != TRACEBACK_FIRST or lines[-1] != b"" or lines[-2] != b"KeyboardInterrupt":
                problems.append(f"{obs.kind} の標準エラーが、呼出履歴の最初の行と最後の行 KeyboardInterrupt でない: "
                                f"{obs.stderr[:300]!r}…{obs.stderr[-100:]!r}")
    elif legacy.stderr != rust.stderr:
        problems.append(describe("標準エラー", legacy.stderr, rust.stderr))
    if legacy.created != rust.created:
        problems.append(describe("作ったファイル(名前・種類・mode・中身)", legacy.created, rust.created))
    if len(legacy.records) != len(rust.records):
        problems.append(describe("偽物の呼出しの数", [r["name"] for r in legacy.records],
                                 [r["name"] for r in rust.records]))
    else:
        for index, (left, right) in enumerate(zip(legacy.records, rust.records)):
            for key in left:
                if left[key] != right[key]:
                    problems.append(describe(f"{index + 1} 回目の呼出し({left['name']})の {key}", left[key], right[key]))
    if case.leftover_ok:
        if len(legacy.leftover) != len(rust.leftover):
            problems.append(f"残った子の数が違う(旧版 {legacy.leftover}・Rust {rust.leftover})")
    elif legacy.leftover or rust.leftover:
        problems.append(f"終わった後に子が残った(旧版 {legacy.leftover}・Rust {rust.leftover})")
    if case.duration:
        low, high = case.duration
        for obs in (legacy, rust):
            if not low <= obs.seconds <= high:
                problems.append(f"{obs.kind} の所要時間 {obs.seconds:.1f} 秒が {low}〜{high} 秒の外")
    if problems:
        raise Failure(f"{case.id}: " + "\n".join(problems))


def observe(ctx, case, obs):
    """旧版の出力を比べる形にする(File 欄の固定名と Current thread の値)。"""
    if obs.kind == "legacy" and case.compare != "sigint":
        # SIGINT の件は最初と最後の行だけを比べる(途中の段は、届いた時点で変わる)。
        obs.stderr = ctx.norm.map(obs.stderr)
        if case.stdout == "stdout" or case.stderr == "stdout":
            obs.stdout = ctx.norm.map(obs.stdout)
    if case.fatal:
        target = "stdout" if case.stderr == "stdout" else "stderr"
        setattr(obs, target, mask_thread(getattr(obs, target)))
    return obs


@dataclasses.dataclass
class Outcome:
    case: Case
    status: str  # "ok" | "skip" | "record" | "fail"
    detail: str = ""
    seconds: float = 0.0


class NotReached(Exception):
    """短い上限が、比べる所(case.reaches)に届く前に切れた回。合格にも不合格にも数えない。"""


# 短い上限の件の、流す回ごとの上限の倍率。
LIMIT_SCALES = (1, 2, 3)


def scaled(case, scale):
    """上限を scale 倍にした件(書式は変えない)。偽物の眠り(sleep・hold・close)は、長い方の上限が延びた分だけ長くする
    (倍にすると、残した孫が LEFTOVER_WAIT より長く残る)。"""
    if scale == 1:
        return case
    parts = [decimal.Decimal(part) for part in case.limits.split(",")]
    limits = ",".join(str(part * scale) for part in parts)
    more = float(max(parts) * (scale - 1))
    fakes = {name: {"responses": [{key: value + more if key in ("sleep", "hold", "close") else value
                                   for key, value in item.items()} for item in state["responses"]]}
             for name, state in case.fakes.items()}
    return dataclasses.replace(case, limits=limits, fakes=fakes)


def unreached(case, obs):
    """上限が、比べる所に届く前に切れたか。切れえた上限より早く終わった回は、遅れで説明できないので数えない。

    切れえた上限は、最後に呼ばれた偽物が ssh なら ssh の上限。git の次に ssh を呼ぶ件(reaches が gh でない件)では、
    起動した ssh が記録を書く前に切れると記録が git で終わるので、このときも ssh の上限で比べる。"""
    names = [record["name"] for record in obs.records]
    if case.reaches is None:
        return False
    ssh = names[-1:] == ["ssh"] or names[-1:] == ["git"] and case.reaches != "gh"
    if obs.seconds < float(case.limits.split(",")[ssh]):
        return False
    return obs.exit != 0 if case.reaches == "end" else case.reaches not in names


def run_case(ctx, case):
    """1 件を流して比べる。短い上限の件(reaches)は、上限が比べる所の前に切れた回だけ、両側を延ばして流し直す。"""
    seen = []
    for number, scale in enumerate(LIMIT_SCALES, 1):
        try:
            return run_once(ctx, scaled(case, scale))
        except NotReached as error:
            seen.append(f"{case.id}: 測り直し: {error}({number}/{len(LIMIT_SCALES)} 回目)")
            print(seen[-1], file=sys.stderr, flush=True)
        except Failure as error:
            raise Failure("\n".join([str(error), *seen])) from error
    raise Failure("\n".join([f"{case.id}: {len(LIMIT_SCALES)} 回とも、上限が比べる所の前に切れた", *seen]))


def run_once(ctx, case):
    """1 件を 1 回流して比べる。不合格は Failure、閉じた一覧の未実施は Skip。

    1 件の上限は、2 回の起動の上限の和に準備の PREPARE_TIMEOUT 秒を足した値(超えたら不合格)。
    """
    start = time.monotonic()
    if (case.shim is not None and ctx.shim_works is False) or (case.pshim is not None and ctx.pshim_works is False):
        # 試しの書込みで効かないと分かった(Mac だけ。Linux は probe_shim・probe_parent_shim が失敗にする)。
        # 流す前に未実施にする。
        raise Skip(SKIP_NO_SHIM)
    root = ctx.new_case_root()
    if case.group == "timeout-limits":
        return check_limits_case(ctx, root, case)
    if case.group == "existing":
        return run_existing(ctx, root, case)
    legacy = observe(ctx, case, run_side(ctx, root, case, "legacy"))
    rust = observe(ctx, case, run_side(ctx, root, case, "rust"))
    limit = 2 * case.timeout + PREPARE_TIMEOUT
    if time.monotonic() - start > limit:
        raise Failure(f"{case.id}: 1 件の上限 {limit} 秒を超えた")
    if legacy.exit == 2 and legacy.records:
        raise Failure(f"{case.id}: 旧版が終了 2 なのに偽物が呼ばれた: {[r['name'] for r in legacy.records]}")
    if case.shim is not None:
        # 試しの書込みで効くと分かった後は、Mac でも記録が 0 回なら不合格(未実施に逃がさない)。
        for obs in (legacy, rust):
            if not obs.shim_records:
                raise Failure(f"{case.id}: 共有ライブラリの差し込みが {obs.kind} の書込みに効かない")
    if case.pshim is not None:
        # 試しの書込みで効くと分かった後は、失敗させた書込みが 1 回でなければ Mac でも不合格。
        for obs in (legacy, rust):
            if not obs.pshim_records or obs.pshim_records[1] != 1:
                raise Failure(f"{case.id}: 親だけの差し込みが {obs.kind} の書込みに効かない({obs.pshim_records})")
    if MAC:
        for obs in (legacy, rust):
            for value in obs.cf_values:
                key = (obs.kind, value)
                with ctx.lock:
                    ctx.cf[key] = ctx.cf.get(key, 0) + 1
    if case.record_only:
        same = (legacy.exit, legacy.stdout, legacy.stderr) == (rust.exit, rust.stdout, rust.stderr)
        return f"{case.record_only}。旧版 終了 {legacy.exit}・Rust 終了 {rust.exit}・出力は{'同じ' if same else '違う'}"
    late = [obs.kind for obs in (legacy, rust) if unreached(case, obs)]
    if late:
        # 流し直す回も、後始末の誤りは見逃さない(偽物の孫を残す件だけは、残って正しい)。
        if not case.leftover_ok and (legacy.leftover or rust.leftover):
            raise Failure(f"{case.id}: 終わった後に子が残った(旧版 {legacy.leftover}・Rust {rust.leftover})")
        raise NotReached(f"上限 {case.limits} 秒が、比べる所({case.reaches})に届く前に切れた({'・'.join(late)})")
    compare_obs(case, legacy, rust)
    if case.id == BASIC_CASE:
        for obs in (legacy, rust):
            check_basic(obs)
    if case.leftover_ok:
        if not legacy.leftover or not rust.leftover:
            raise Failure(f"{case.id}: 子が残る件で子が残らなかった(旧版 {legacy.leftover}・Rust {rust.leftover})")
        return f"残った子を片付けた(旧版 {len(legacy.leftover)} 個・Rust {len(rust.leftover)} 個)"
    return ""


# 群 existing(Task 6.1): scripts/test_issue_body.py を読み込み、SCRIPT だけを Rust の検査入口を起動する小さな写しに
# 差し替えて流す。期待値に使う ISSUE_BODY(raw_sha・body_digest)は旧版のまま。差し替えた SCRIPT を起動したテストが
# ちょうど 91 件で、全部のテストが通れば合格(流さないのは、直接呼びの 4 件と、偽の gh をじかに起動する 1 件)。
EXISTING_TESTS = ROOT / "scripts" / "test_issue_body.py"
EXISTING_COUNT = 91
EXISTING_TIMEOUT = 900
EXISTING_WRAPPER = r"""import os, signal, sys
# 旧 Python が起動の時に無視へ変えた SIGPIPE・SIGXFSZ を、exec の前に既定へ戻す(Rust を既定の扱いで起動する)。
signal.signal(signal.SIGPIPE, signal.SIG_DFL)
signal.signal(signal.SIGXFSZ, signal.SIG_DFL)
os.execv(@RUST@, [@RUST@, "--issue-body-fixture", *sys.argv[1:]])
"""
EXISTING_DRIVER = r"""import json, sys, unittest
sys.dont_write_bytecode = True
scripts, wrapper, report = sys.argv[1:4]
sys.path.insert(0, scripts)
import test_issue_body as tests
from pathlib import Path
tests.SCRIPT = Path(wrapper)
# テストの ID は startTest から stopTest の間だけ持つ(setUp の中の起動はそのテストに数え、setUpClass など
# テストの外の起動は outside に数える)。
current, used, outside = [None], set(), [0]
real = tests.run_python
def counting(script, *args, **kwargs):
    if script == wrapper:
        if current[0] is None:
            outside[0] += 1
        else:
            used.add(current[0])
    return real(script, *args, **kwargs)
tests.run_python = counting
class Result(unittest.TextTestResult):
    def startTest(self, test):
        current[0] = test.id()
        super().startTest(test)
    def stopTest(self, test):
        super().stopTest(test)
        current[0] = None
suite = unittest.defaultTestLoader.loadTestsFromModule(tests)
result = unittest.TextTestRunner(stream=sys.stderr, verbosity=2, resultclass=Result).run(suite)
with open(report, "w", encoding="utf-8") as stream:
    json.dump({"ran": result.testsRun, "failures": [test.id() for test, _ in result.failures],
               "errors": [test.id() for test, _ in result.errors], "skipped": len(result.skipped),
               "unexpected": len(result.unexpectedSuccesses), "used": sorted(used), "outside": outside[0]}, stream)
"""


def check_existing_report(report):
    """既存のテストの結果が合格か。合格なら説明の文、違えば Failure。"""
    problems = []
    if report["failures"] or report["errors"]:
        problems.append(f"落ちたテスト {report['failures'] + report['errors']}")
    if report["skipped"] or report["unexpected"]:
        problems.append(f"飛ばしたテスト {report['skipped']} 件・予期しない成功 {report['unexpected']} 件")
    if report.get("outside"):
        problems.append(f"テストの外(setUpClass など)で差し替えた SCRIPT を {report['outside']} 回起動した")
    if len(report["used"]) != EXISTING_COUNT:
        problems.append(f"差し替えた SCRIPT を起動したテストが {len(report['used'])} 件(ちょうど {EXISTING_COUNT} 件が必要)")
    if problems:
        raise Failure("既存のテスト: " + "・".join(problems))
    return f"既存のテスト {report['ran']} 件が通った(差し替えた SCRIPT を起動した {len(report['used'])} 件を含む)"


def run_existing(ctx, root, case):
    """群 existing を流す(旧版を起動するテストを、Rust の検査入口へ向ける)。"""
    wrapper = root / "ctl-existing" / "issue-body.py"
    wrapper.parent.mkdir()
    wrapper.write_text(EXISTING_WRAPPER.replace("@RUST@", repr(ctx.rust)), encoding="utf-8")
    report = root / "ctl-existing" / "report.json"
    done = support_native.run_command(
        [sys.executable, "-B", "-c", EXISTING_DRIVER, str(EXISTING_TESTS.parent), str(wrapper), str(report)],
        cwd=root, env={"PATH": os.defpath, "LC_ALL": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"},
        timeout=EXISTING_TIMEOUT)
    if done.timed_out:
        raise Failure(f"既存のテストが {EXISTING_TIMEOUT} 秒の上限に当たった")
    if not report.exists():
        raise Failure(f"既存のテストの結果が無い: 終了 {done.returncode} {done.stderr[-2000:]!r}")
    detail = check_existing_report(json.loads(report.read_text(encoding="utf-8")))
    if done.returncode != 0:
        raise Failure(f"既存のテストが終了 {done.returncode}: {done.stderr[-2000:]!r}")
    return detail


def existing_cases():
    return [Case("existing-test_issue_body", "existing", timeout=EXISTING_TIMEOUT)]


# 完了条件 3(設計)の件 snapshot-basic の標準出力の鍵の順と値、作るファイル、偽の gh の呼出しの順。
BASIC_CASE = "snapshot-basic"
BASIC_KEYS = ("version", "repo", "issue", "title", "history_checked", "body_sha256", "task_digest", "line_count",
              "author", "author_is_bot", "editor", "last_edited_at", "viewer", "edits")
BASIC_TIME = "2026-01-02T03:04:05Z"
BASIC_VALUES = {"repo": "github.com/example/project", "history_checked": True, "editor": "operator",
                "last_edited_at": BASIC_TIME, "edits": [{"editor": "operator", "edited_at": BASIC_TIME}]}
BASIC_GH = [[b"issue", b"view"], [b"api", b"user"], [b"api", b"graphql"]]
# 作るファイルの mode(0o600 から起動時の umask を除いた値。umask 022 なら 0o600)。起動時に 1 回だけ読む。
_UMASK = os.umask(0o022)
os.umask(_UMASK)


def check_basic(obs):
    """完了条件 3 の ② を 1 つの出力(旧版か Rust)について確かめる。違えば Failure。"""
    problems = []
    if obs.exit != 0:
        problems.append(f"終了値 {obs.exit}(期待 0)")
    lines = obs.stdout.split(b"\n")
    value = None
    if len(lines) != 2 or lines[1] != b"":
        problems.append("標準出力が 1 行でない")
    else:
        try:
            pairs = json.loads(lines[0], object_pairs_hook=lambda items: items)
            value = dict(pairs)
            if [key for key, _ in pairs] != list(BASIC_KEYS):
                problems.append(f"鍵の順が違う: {[key for key, _ in pairs]}")
        except ValueError:
            problems.append("標準出力が JSON でない")
    if value is not None:
        for key, expected in BASIC_VALUES.items():
            got = value.get(key)
            if key == "edits" and isinstance(got, list):
                got = [dict(item) if isinstance(item, list) else item for item in got]
            if got != expected or (key == "history_checked" and got is not True):
                problems.append(f"{key} が {got!r}(期待 {expected!r})")
    files = {name: obs.created.get(name) for name in ("o.json", "b.md")}
    for name, entry in files.items():
        if entry is None:
            problems.append(f"{name} が無い")
        elif entry[1] != 0o600 & ~_UMASK:
            problems.append(f"{name} の mode が {oct(entry[1])}")
    if files["b.md"] is not None and files["b.md"][2] != CHECK_BODY.encode("utf-8"):
        problems.append("b.md が BODY と違う")
    calls = [record["argv"][1:3] for record in obs.records if record["name"] == "gh"]
    if calls != BASIC_GH:
        problems.append(f"偽の gh の呼出しの順が違う: {calls}")
    if problems:
        raise Failure(f"{BASIC_CASE}/{obs.kind}: 完了条件 3 に合わない: " + "・".join(problems))


def check_limits_case(ctx, root, case):
    """群 timeout-limits: 検査の入口だけを起動し、固定期待(終了 2・標準出力なし・診断の 1 行・子を起動しない)と比べる。"""
    rust = run_side(ctx, root, case, "rust")
    problems = []
    if rust.exit != 2:
        problems.append(f"終了値 {rust.exit}(期待 2)")
    if rust.stdout:
        problems.append(f"標準出力がある: {rust.stdout[:200]!r}")
    if rust.stderr != LIMITS_ERROR:
        problems.append(describe("標準エラー", LIMITS_ERROR, rust.stderr))
    if rust.records or rust.leftover:
        problems.append(f"子を起動した: {[r['name'] for r in rust.records]} {rust.leftover}")
    if problems:
        raise Failure(f"{case.id}: " + "\n".join(problems))
    return ""


def run_outcome(ctx, case):
    start = time.monotonic()
    try:
        detail = run_case(ctx, case)
        status = "record" if case.record_only else "ok"
    except Skip as skip:
        status, detail = "skip", str(skip)
    except Failure as failure:
        status, detail = "fail", f"{failure}\n{describe_input(case)}"
    except Exception as exc:  # noqa: BLE001 比較器の誤りも不合格として名前を出す
        status, detail = "fail", f"{case.id}: 比較器の例外 {type(exc).__name__}: {exc}\n{describe_input(case)}"
    return Outcome(case, status, detail, time.monotonic() - start)


def describe_input(case):
    """失敗の行に添える入力(引数・環境・標準入出力・故障の注入)。"""
    parts = [f"引数 {[raw(arg) for arg in case.argv]!r}"]
    if case.env:
        parts.append(f"環境 {case.env!r}")
    parts.append(f"標準入出力 {case.stdin}/{case.stdout}/{case.stderr}")
    for name in ("fd3", "rlimit_fsize", "signals", "block", "shim", "pshim", "pty_columns", "files", "limits", "bins",
                 "drop", "rawenv", "signal_at"):
        value = getattr(case, name)
        if value:
            parts.append(f"{name} {value!r}")
    return "入力: " + "・".join(parts)


def check_cases(cases, required=REQUIRED_GROUPS):
    """ケースの ID が重ならず、群が揃っていて、必須の群に 1 件以上あるか。"""
    seen = set()
    for case in cases:
        if case.id in seen:
            raise Failure(f"ケースの ID が重なっている: {case.id}")
        seen.add(case.id)
        if case.group not in required:
            raise Failure(f"知らない群: {case.group}({case.id})")
    counts = {group: 0 for group in required}
    for case in cases:
        if not case.record_only:
            counts[case.group] += 1
    empty = [group for group, count in counts.items() if count == 0]
    if empty:
        raise Failure(f"件数が 0 の群がある(流し忘れ): {empty}")
    return counts


def final_status(outcomes, required=REQUIRED_GROUPS):
    """群ごとに、1 件以上が一致し、不一致と閉じた一覧の外の未実施が無ければ合格。"""
    if not outcomes or not required:
        return False, [], [], list(required)
    failures = [o for o in outcomes if o.status == "fail"]
    bad_skips = [o for o in outcomes if o.status == "skip" and (not MAC or o.detail not in CLOSED_LIST)]
    passed = {group: 0 for group in required}
    for outcome in outcomes:
        if outcome.status == "ok":
            passed[outcome.case.group] += 1
    empty = [group for group, count in passed.items() if count == 0]
    return not failures and not bad_skips and not empty, failures, bad_skips, empty


# ---------------------------------------------------------------- 群: args

ALL_DIGITS = "1" * 4301


FLAGS = ("--for-execution", "--security-task", "--approve-public-security", "--checkbox-only", "--approve-public")


def equals_form(argv):
    """`--選択肢 値` を `--選択肢=値` にした列。"""
    out, index = [], 0
    while index < len(argv):
        if argv[index].startswith("--") and argv[index] not in FLAGS:
            out.append(f"{argv[index]}={argv[index + 1]}")
            index += 2
        else:
            out.append(argv[index])
            index += 1
    return out


def args_cases():
    cases = []

    def add(name, argv, **extra):
        cases.append(Case(f"args-{name}", "args", argv, **extra))

    add("none", [])
    for index, value in enumerate(["x", "", "-", "--", "--foo", "-x", "--=x", "---x"]):
        add(f"parent-{index}", [value])
    for index, argv in enumerate([["--foo", "preflight", "--dir", "d"], ["-x", "preflight", "--dir", "d"],
                                  ["--x", "preflight", "--dir", "d", "y"], ["--dir", "x", "snapshot"],
                                  ["bogus", "-h"], ["-hx"], ["-hh"], ["-hhx"], ["-h=x"], ["--help=x"],
                                  ["--help="], ["-h="], ["-hé"], ["--he=x"], ["-h", "bogus"],
                                  ["--", "preflight"], ["--", "--help"]]):
        add(f"parent-mix-{index}", argv)
    for command in ("preflight", "snapshot", "update", "check-checkboxes", "create"):
        add(f"{command}-missing", [command])
        add(f"{command}-unknown", [command, "--nope", "v"])
        add(f"{command}-extra-dash", [command, "-"])
    full = {
        "preflight": ["--dir", "d"],
        "snapshot": ["--dir", "d", "--out", "o", "--issue", "3", "--body-out", "b", "--for-execution",
                     "--approve-body-sha256", "s", "--edits-since", "t"],
        "update": ["--dir", "d", "--body-file", "b", "--snapshot", "s", "--expect-body-sha256", "e",
                   "--security-task", "--approve-public-security", "--issue", "2", "--checkbox-only",
                   "--expect-task-digest", "t"],
        "check-checkboxes": ["--body-file", "b", "--snapshot", "s", "--expect-body-sha256", "e"],
        "create": ["--dir", "d", "--out", "o", "--body-file", "b", "--security-task",
                   "--approve-public-security", "--title", "t", "--approve-public"],
    }
    for command, argv in full.items():
        add(f"{command}-full-extra", [command, *argv, "extra"])
        add(f"{command}-full-extras-both", ["--zz", command, *argv, "e1", "e2"])
        add(f"{command}-equals", [command, *equals_form(argv), "z"])
    for index, argv in enumerate([
            ["create", "--approve-p"], ["create", "--approve-p=x"], ["create", "--approve-public-s"],
            ["create", "--appro", "x"], ["update", "--exp", "x"], ["update", "--ch"], ["snapshot", "--a", "x"],
            ["snapshot", "--e", "x"], ["create", "--s"], ["create", "--t", "T", "--dir", "d", "--out", "o",
                                                         "--body-file", "b", "z"],
            ["preflight", "--=x"], ["preflight", "--d=x", "z"], ["preflight", "--di", "x", "z"],
            ["snapshot", "--for-execution=x"], ["snapshot", "--for-execution="], ["snapshot", "--for-e=x"],
            ["update", "--checkbox-only=1"], ["create", "--approve-public="]]):
        add(f"abbrev-{index}", argv)
    issue_values = ["0", "-1", "abc", "01", "１", "١", "1\n", " 1", "1 ", "", "1_0", "+1", "1.0", "-x"]
    for index, value in enumerate(issue_values):
        add(f"issue-{index}", ["snapshot", "--issue", value])
        add(f"issue-update-{index}", ["update", "--issue", value])
    add("issue-equals", ["snapshot", "--issue=0"])
    # `--選択肢=--` は、_get_values が値の列から `--` を除いて `[]` になる(型の変換をしない)。
    for index, argv in enumerate([
            ["snapshot", "--issue=--"], ["update", "--iss=--", "-h"], ["snapshot", "--issue=--", "-h"],
            ["snapshot", "--issue=--", "--issue", "3", "--dir", "d", "--out", "o", "--body-out", "b", "extra"],
            ["snapshot", "--issue", "3", "--issue=--", "--dir", "d", "--out", "o", "--body-out", "b", "extra"],
            ["preflight", "--dir=--", "extra"], ["preflight", "--d=--", "extra"],
            ["create", "--title=--", "--dir", "d", "--out", "o", "--body-file", "b", "extra"],
            ["snapshot", "--dir=--", "--out=--", "--issue=--", "--body-out=--", "--approve-body-sha256=--",
             "--edits-since=--", "extra"],
            ["update", "--issue=--", "--expect-task-digest=--"], ["check-checkboxes", "--snapshot=--"],
            ["snapshot", "--for-execution=--"], ["-h=--"], ["--help=--"], ["--=--"], ["preflight", "--=--"],
            ["preflight", "--dir=---", "z"], ["preflight", "--dir=-- ", "z"], ["preflight", "--dir", "--", "z"],
            ["preflight", "--dir=--", "--", "z"], ["--", "--", "preflight"], ["preflight", "--", "--"],
            ["snapshot", "--issue=--", "--issue=x"]]):
        add(f"double-dash-{index}", argv)
    add("issue-abbrev", ["snapshot", "--iss", "abc"])
    add("issue-abbrev-equals", ["snapshot", "--iss=0"])
    add("issue-repeated", ["snapshot", "--issue", "1", "--issue", "0"])
    add("issue-4301", ["snapshot", "--issue", ALL_DIGITS])
    add("issue-4300", ["snapshot", "--issue", "1" * 4300])
    add("issue-4301-unlimited", ["snapshot", "--issue", ALL_DIGITS], env={"PYTHONINTMAXSTRDIGITS": "0"})
    add("issue-641-limit-640", ["update", "--issue", "1" * 641], env={"PYTHONINTMAXSTRDIGITS": "640"})
    add("issue-640-limit-640", ["update", "--issue", "1" * 640], env={"PYTHONINTMAXSTRDIGITS": "640"})
    add("issue-5000-limit-5000", ["snapshot", "--issue", "1" * 5000], env={"PYTHONINTMAXSTRDIGITS": "5000"})
    add("issue-limit-invalid", ["snapshot", "--issue", "5"], env={"PYTHONINTMAXSTRDIGITS": "639"})
    add("issue-limit-text", ["snapshot", "--issue", ALL_DIGITS], env={"PYTHONINTMAXSTRDIGITS": "x"})
    for index, argv in enumerate([
            ["snapshot", "--dir"], ["snapshot", "--dir", "--out", "o"], ["snapshot", "--dir", "-x"],
            ["snapshot", "--dir", "-1"], ["snapshot", "--dir", "-a b"], ["snapshot", "--out", "--dir"],
            ["preflight", "--dir", "-5\n", "z"], ["preflight", "--dir", "-١", "z"], ["preflight", "--dir", "-1.5", "z"],
            ["preflight", "--dir", "-.5", "z"], ["preflight", "--dir", "- x", "z"], ["preflight", "--dir", "-1e2", "z"],
            ["preflight", "--dir", "-5\n\n", "z"], ["preflight", "--", "--dir", "x"], ["preflight", "--dir", "x", "--"],
            ["preflight", "--dir", "a", "--dir", "b", "extra"], ["preflight", "--dir=d", "e"],
            ["preflight", "--dir", "d", "---x"], ["preflight", "--dir", "d", "e", "f"],
            ["preflight", "--dir", "d", "a\nb"], ["preflight", "x", "--dir", "d"],
            ["preflight", "--dir=", "z"], ["update", "--issue"], ["create", "--title"]]):
        add(f"values-{index}", argv)
    for index, argv in enumerate([[b"\xff"], [b"preflight", b"--dir", b"d", b"\xff"], [b"--\xff"], [b"-h\xff"],
                                  [b"-\xff"], [b"\xe3\x81"], [b"\xed\xa0\x80"], [b"snapshot", b"--issue", b"\xff"],
                                  [b"create", b"--title", b"\xff", b"--dir", b"d", b"--out", b"o", b"--body-file",
                                   b"b", b"\xfe"], [b"preflight", b"--dir=\xff", b"x\xc3"],
                                  [b"snapshot", b"--for-execution=\xff"], [b"-h\xc3\xa9x"]]):
        add(f"bytes-{index}", argv)
    return cases


# ---------------------------------------------------------------- 群: help

PARSERS = (None, "preflight", "snapshot", "update", "check-checkboxes", "create")


def help_argv(command, flag="-h"):
    return [flag] if command is None else [command, flag]


def help_cases():
    cases = []
    for command in PARSERS:
        label = command or "parent"
        for columns in (1, 10, 20, 40, 60, 80, 120, 200, None, "abc"):
            env = {} if columns is None else {"COLUMNS": str(columns)}
            cases.append(Case(f"help-{label}-{columns}", "help", help_argv(command), env=env))
        for columns in (50, 100, 0):
            cases.append(Case(f"help-{label}-pty-{columns}", "help", help_argv(command), stdout="pty",
                              pty_columns=columns))
    cases.append(Case("help-pty-env-wins", "help", help_argv("snapshot"), env={"COLUMNS": "30"}, stdout="pty",
                      pty_columns=100))
    cases.append(Case("help-pty-env-zero", "help", help_argv(None), env={"COLUMNS": "0"}, stdout="pty",
                      pty_columns=70))
    for index, argv in enumerate([["--help"], ["--he"], ["snapshot", "--help"], ["create", "--he"],
                                  ["update", "-h", "--dir"], ["check-checkboxes", "--h"], ["-h", "snapshot"],
                                  ["preflight", "--dir", "d", "-h", "extra"]]):
        cases.append(Case(f"help-forms-{index}", "help", argv))
    values = [ALL_DIGITS, " 50 ", "\t50\n", "\x1c50", "50\x1c", "　50", "50　", "\u008550", " 50",
              "5_0", "_50", "50_", "5__0", "+50", "-50", "0", "١٢٠", "1e2", "50.0", "\x0b50", "\x7f50",
              "100000000000000000000000000", "", "  ", "4 0"]
    for index, value in enumerate(values):
        cases.append(Case(f"help-columns-{index}", "help", help_argv("snapshot"), env={"COLUMNS": value}))
        if index < 4:
            cases.append(Case(f"help-columns-parent-{index}", "help", help_argv(None), env={"COLUMNS": value}))
    cases.append(Case("help-columns-bytes", "help", help_argv("snapshot"), env={"COLUMNS": b"\xff50"}))
    cases.append(Case("help-columns-641-limit-640", "help", help_argv("snapshot"),
                      env={"COLUMNS": "1" * 641, "PYTHONINTMAXSTRDIGITS": "640"}))
    cases.append(Case("help-columns-641-unlimited", "help", help_argv("snapshot"),
                      env={"COLUMNS": "1" * 641, "PYTHONINTMAXSTRDIGITS": "0"}))
    cases.append(Case("help-columns-lines", "help", help_argv(None), env={"COLUMNS": "60", "LINES": "x"}))
    return cases


# ---------------------------------------------------------------- 群: startup

def installed_locale():
    """locale -a に入っている UTF-8 の名前(C・POSIX・C.UTF-8 のほか)を 1 つ。無ければ None。"""
    try:
        done = support_native.run_command(["locale", "-a"], cwd="/", env={"PATH": os.defpath}, timeout=30)
    except OSError:
        return None
    for line in done.stdout.decode("ascii", "replace").splitlines():
        if line.lower().endswith((".utf8", ".utf-8")) and not line.startswith(("C.", "POSIX")):
            return line
    return None


def not_installed(name):
    done = support_native.run_command(["locale", "-a"], cwd="/", env={"PATH": os.defpath}, timeout=30)
    names = {line.lower().replace("-", "") for line in done.stdout.decode("ascii", "replace").splitlines()}
    return name.lower().replace("-", "") not in names


def startup_cases():
    cases = []

    def add(name, argv, **extra):
        cases.append(Case(f"startup-{name}", "startup", argv, **extra))

    for index, value in enumerate(("2", "1", "x", " 2", "0", "-1", "3")):
        add(f"optimize-{index}-parent", ["-h"], env={"PYTHONOPTIMIZE": value})
        add(f"optimize-{index}-sub", ["snapshot", "-h"], env={"PYTHONOPTIMIZE": value})
    for index, value in enumerate(["x", "4294967296", "-1", " 5x", "1.5", "99999999999999999999"]):
        add(f"hashseed-bad-{index}", ["x"], env={"PYTHONHASHSEED": value}, fatal=False)
    for index, value in enumerate(["random", "0", "4294967295", " 7", "+3", "-0", "007"]):
        add(f"hashseed-ok-{index}", ["x"], env={"PYTHONHASHSEED": value})
    for index, value in enumerate(["639", "x", "-1", "1", " 640x", "99999999999"]):
        add(f"intmax-bad-{index}", ["x"], env={"PYTHONINTMAXSTRDIGITS": value})
    for index, value in enumerate(["640", "0", " 700", "+800"]):
        add(f"intmax-ok-{index}", ["snapshot", "--issue", "1" * 900], env={"PYTHONINTMAXSTRDIGITS": value})
    for index, value in enumerate(["1", "0", "x", "-1"]):
        add(f"unbuffered-{index}", ["x"], env={"PYTHONUNBUFFERED": value})
    add("stdin-dir", ["x"], stdin="dir", fatal=True)
    add("stdin-dir-help", ["-h"], stdin="dir", fatal=True)
    add("stdout-dir", ["x"], stdout="dir", fatal=True)
    add("stderr-dir", ["x"], stderr="dir")
    add("stdout-dir-hashseed", ["x"], stdout="dir", env={"PYTHONHASHSEED": "x"})
    for index, (argv, env) in enumerate([(["x"], {}), (["-h"], {}), (["snapshot"], {}),
                                         (["update", "--issue", "x"], {}), (["x"], {"PYTHONUNBUFFERED": "1"}),
                                         (["-h"], {"PYTHONUNBUFFERED": "1"})]):
        add(f"merged-{index}", argv, env=env, stderr="stdout")
    add("merged-hashseed", ["x"], env={"PYTHONHASHSEED": "x"}, stderr="stdout")
    # 地域設定の強制(LC_ALL を外す)と 2 つの警告(2026-11-12 08:55 の決定)。
    installed = installed_locale()
    names = [None, ("LANG", ""), ("LANG", "C"), ("LC_CTYPE", "C"), ("LC_CTYPE", "POSIX"), ("LANG", "POSIX"),
             ("LANG", "C.UTF-8"), ("LC_CTYPE", "C.UTF-8"), ("LC_CTYPE", ""), ("LC_CTYPE", "C.UTF-8", "LANG", "C")]
    if installed:
        names += [("LANG", installed), ("LC_CTYPE", installed)]
    for index, name in enumerate(names):
        for setting in (None, "0", "warn", "1", ""):
            env = {"LC_ALL": None}
            if name:
                for key, value in zip(name[::2], name[1::2]):
                    env[key] = value
            if setting is not None:
                env["PYTHONCOERCECLOCALE"] = setting
            add(f"locale-{index}-{setting}", ["x"], env=env)
    for value in ("C", "POSIX", "C.UTF-8", "") + ((installed,) if installed else ()):
        for setting in (None, "warn"):
            env = {"LC_ALL": value}
            if setting:
                env["PYTHONCOERCECLOCALE"] = setting
            add(f"lcall-{value or 'empty'}-{setting}", ["x"], env=env)
    for name in ("xx_YY.UTF-8", "zz_ZZ"):
        if not_installed(name):
            for setting in (None, "warn"):
                env = {"LC_ALL": None, "LANG": name}
                if setting:
                    env["PYTHONCOERCECLOCALE"] = setting
                cases.append(Case(f"startup-locale-missing-{name}-{setting}", "startup", ["x"], env=env,
                                  record_only=f"入っていない地域設定の名前 {name}(旧版だけが書き換える。08:55 の決定)"))
    coerce = {"LC_ALL": None, "LANG": "C", "PYTHONCOERCECLOCALE": "warn"}
    keep = {"LC_ALL": "C", "PYTHONCOERCECLOCALE": "warn"}
    for label, env in (("coerce", coerce), ("keep", keep)):
        add(f"warn-{label}-hashseed", ["x"], env={**env, "PYTHONHASHSEED": "x"})
        add(f"warn-{label}-intmax", ["x"], env={**env, "PYTHONINTMAXSTRDIGITS": "1"})
        add(f"warn-{label}-stdin-dir", ["x"], env=env, stdin="dir", fatal=True)
        add(f"warn-{label}-help", ["-h"], env=env)
        add(f"warn-{label}-merged", ["x"], env=env, stderr="stdout")
        add(f"warn-{label}-merged-unbuffered", ["-h"], env={**env, "PYTHONUNBUFFERED": "1"}, stderr="stdout")
    return cases


# ---------------------------------------------------------------- 群: output

ENOSPC = 28
EPIPE = 32
EIO = 5


def hexs(text):
    return text.encode("utf-8").hex()


def output_cases():
    cases = []

    def add(name, argv, **extra):
        cases.append(Case(f"output-{name}", "output", argv, **extra))

    modes = (("buffered", {}), ("unbuffered", {"PYTHONUNBUFFERED": "1"}))
    # 使い方と誤りの文(標準エラー)。
    errors = (("parent", ["x"], "issue-body.py: error"), ("required", ["snapshot"], "issue-body.py snapshot: error"),
              ("chain", ["update", "--issue", "x"], "issue-body.py update: error"),
              ("value", ["snapshot", "--issue", ALL_DIGITS], "issue-body.py snapshot: error"),
              ("choice", [b"\xff"], "issue-body.py: error"))
    for label, argv, prefix in errors:
        for mode, env in modes:
            name = f"{label}-{mode}"
            add(f"{name}-devfull", argv, env=env, stderr="devfull")
            add(f"{name}-broken", argv, env=env, stderr="broken")
            for quota in (0, 10, 60):
                add(f"{name}-quota-{quota}", argv, env=env, shim=f"fd=2,action=quota,bytes={quota},errno={ENOSPC}")
            add(f"{name}-error-line-on", argv, env=env,
                shim=f"fd=2,prefix={hexs(prefix)},action=fail,errno={ENOSPC},persist=1")
            for number in (ENOSPC, EPIPE, EIO):
                add(f"{name}-error-line-once-{number}", argv, env=env,
                    shim=f"fd=2,prefix={hexs(prefix)},action=fail,errno={number}")
            add(f"{name}-usage-once", argv, env=env, shim=f"fd=2,prefix={hexs('usage:')},action=fail,errno={ENOSPC}")
            add(f"{name}-short", argv, env=env, shim=f"fd=2,nth=1,action=short,bytes=5")
            for limit in (0, 30, 150):
                add(f"{name}-fsize-{limit}", argv, env=env, stderr="file", rlimit_fsize=limit)
    # 呼出履歴が見える書込みの失敗(使い方か誤りの文の 1 回だけ)を、ほかの誤りの種類にも当てる
    # (unrecognized 1836・ambiguous 1910/2230・ignored explicit 1987/2001・expected one argument 2009/2174)。
    kinds = (("unrecognized", ["preflight", "--dir", "d", "extra"], "issue-body.py: error"),
             ("ambiguous", ["create", "--approve-p"], "issue-body.py create: error"),
             ("ignored-single", ["-hx"], "issue-body.py: error"),
             ("ignored-double", ["snapshot", "--for-execution=x"], "issue-body.py snapshot: error"),
             ("expected", ["snapshot", "--dir"], "issue-body.py snapshot: error"),
             ("required-parent", [], "issue-body.py: error"))
    for label, argv, prefix in kinds:
        for mode, env in modes:
            name = f"{label}-{mode}"
            add(f"{name}-usage-once", argv, env=env, shim=f"fd=2,prefix={hexs('usage:')},action=fail,errno={ENOSPC}")
            add(f"{name}-error-line-once", argv, env=env,
                shim=f"fd=2,prefix={hexs(prefix)},action=fail,errno={EIO}")
            add(f"{name}-error-line-on", argv, env=env,
                shim=f"fd=2,prefix={hexs(prefix)},action=fail,errno={ENOSPC},persist=1")
    # help(標準出力)。
    for label, argv in (("parent", ["-h"]), ("sub", ["snapshot", "-h"])):
        for mode, env in modes:
            name = f"help-{label}-{mode}"
            add(f"{name}-devfull", argv, env=env, stdout="devfull")
            add(f"{name}-broken", argv, env=env, stdout="broken")
            for quota in (0, 37, 199):
                add(f"{name}-quota-{quota}", argv, env=env, shim=f"fd=1,action=quota,bytes={quota},errno={ENOSPC}")
            add(f"{name}-once", argv, env=env, shim=f"fd=1,prefix={hexs('usage:')},action=fail,errno={EIO}")
            add(f"{name}-once-epipe", argv, env=env, shim=f"fd=1,nth=1,action=fail,errno={EPIPE}")
            add(f"{name}-short", argv, env=env, shim="fd=1,nth=1,action=short,bytes=11")
            for limit in (0, 100):
                add(f"{name}-fsize-{limit}", argv, env=env, stdout="file", rlimit_fsize=limit)
            add(f"{name}-stderr-devfull", argv, env=env, stderr="devfull")
            add(f"{name}-both-devfull", argv, env=env, stdout="devfull", stderr="devfull")
            add(f"{name}-stdout-devfull-trace-fails", argv, env=env, stdout="devfull",
                shim=f"fd=2,nth=2,action=fail,errno={ENOSPC}")
    # 2 つの警告と標準エラーの書込みの失敗(SIGPIPE・SIGXFSZ を既定にした親と無視した親)。
    coerce = {"LC_ALL": None, "LANG": "C", "PYTHONCOERCECLOCALE": "warn"}
    keep = {"LC_ALL": "C", "PYTHONCOERCECLOCALE": "warn"}
    for label, base in (("coerce", coerce), ("keep", keep)):
        for mode, extra in modes:
            env = {**base, **extra}
            name = f"warn-{label}-{mode}"
            add(f"{name}-devfull", ["x"], env=env, stderr="devfull")
            add(f"{name}-help-devfull", ["-h"], env=env, stderr="devfull")
            # C の標準エラーへの書込み(書き換えの警告の fprintf・C のままである警告の fputs の代わり)と差し込み。
            # glibc の標準入出力は差し込みを通らない(Rust は Linux で rustix・Mac で libc の write)。
            for rule_name, rule in (("first-once", f"fd=2,nth=1,action=fail,errno={ENOSPC}"),
                                    ("first-on", f"fd=2,nth=1,action=fail,errno={ENOSPC},persist=1"),
                                    ("second-once", f"fd=2,nth=2,action=fail,errno={EIO}"),
                                    ("quota-0", f"fd=2,action=quota,bytes=0,errno={ENOSPC}"),
                                    ("quota-30", f"fd=2,action=quota,bytes=30,errno={ENOSPC}"),
                                    ("short", "fd=2,nth=1,action=short,bytes=7")):
                add(f"{name}-shim-{rule_name}", ["x"], env=env, shim=rule)
                add(f"{name}-shim-{rule_name}-help", ["-h"], env=env, shim=rule)
            for how in ("default", "ignore"):
                add(f"{name}-broken-{how}", ["x"], env=env, stderr="broken", signals={signal.SIGPIPE: how})
                for limit in (0, 50):
                    add(f"{name}-fsize-{limit}-{how}", ["x"], env=env, stderr="file", rlimit_fsize=limit,
                        signals={signal.SIGXFSZ: how})
    return cases


# ---------------------------------------------------------------- 単体検査の固定期待(本家 3.10.11 で作り直す)

# Python を使わない単体検査(tests/issue_body_units.rs)の期待。比較器が R4J_PYTHON で作り直し、
# native/fixtures/r4j/values.json と同じかを確かめる(Task 2.1)。旧版の正規表現と edit_time は旧版のモジュールの実物を使う。
VALUES_GENERATOR = r"""
import importlib.util, json, sys, unicodedata
spec = importlib.util.spec_from_file_location("issue_body_legacy", sys.argv[1])
legacy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(legacy)
def surrogate(c):
    return 0xd800 <= c <= 0xdfff
def ranges(pred):
    out, start = [], None
    for c in range(0x110000):
        if pred(c):
            if start is None:
                start = c
        elif start is not None:
            out.append([start, c - 1])
            start = None
    if start is not None:
        out.append([start, 0x10ffff])
    return out
cps = lambda text: [ord(c) for c in text]
result = {
    "python": sys.version.split()[0],
    "unidata_version": unicodedata.unidata_version,
    "isspace": [c for c in range(0x110000) if chr(c).isspace()],
    "splitlines": [c for c in range(0x110000) if ("a" + chr(c) + "b").splitlines() == ["a", "b"]],
    "nfkc_netloc": [c for c in range(0x80, 0x110000) if not surrogate(c)
                    and any(x in unicodedata.normalize("NFKC", chr(c)) for x in "/?#@:")],
    "lower_ascii": [c for c in range(0x80, 0x110000) if not surrogate(c) and chr(c).lower().isascii()],
    "printable": ranges(lambda c: chr(c).isprintable()),
    "decimal": [[c, unicodedata.decimal(chr(c))] for c in range(0x110000)
                if not surrogate(c) and unicodedata.decimal(chr(c), None) is not None],
}
def edit(text):
    try:
        value = legacy.edit_time(text)
    except legacy.IssueError:
        return None
    return [value.year, value.month, value.day, value.hour, value.minute, value.second, value.microsecond]
times = ["2026-01-02T03:04:05Z", "2026-01-02T03:04:05.123Z", "2026-01-02T03:04:05.123456Z",
         "2026-01-02T03:04:05.1Z", "2026-01-02T03:04:05.12Z", "2026-01-02T03:04:05.1234Z",
         "2026-01-02T03:04:05.12345Z", "2026-01-02T03:04:05.1234567Z", "2026-01-02T24:00:00Z",
         "2026-01-02T23:60:00Z", "2026-01-02T23:59:60Z", "2024-02-29T00:00:00Z", "2026-02-29T00:00:00Z",
         "2026-02-30T00:00:00Z", "2000-02-29T00:00:00Z", "1900-02-29T00:00:00Z", "0000-01-01T00:00:00Z",
         "0001-01-01T00:00:00Z", "9999-12-31T23:59:59.999999Z", "2026-13-01T00:00:00Z", "2026-00-01T00:00:00Z",
         "2026-01-00T00:00:00Z", "2026-04-31T00:00:00Z", "2026-01-02T03:04:05", "2026-01-02T03:04:05z",
         "2026-01-02 03:04:05Z", "2026-01-02T03:04:05.Z", "2026-01-02T03:04:05+00:00",
         "\uff12\uff10\uff12\uff16-01-02T03:04:05Z", "2026-01-02T03:04:05.\u0661\u0662\u0663Z",
         "2026-01-02T03:04:05Z\n", " 2026-01-02T03:04:05Z", "2026-1-02T03:04:05Z", "20260-01-02T03:04:05Z", ""]
result["edit_time"] = [[cps(t), edit(t)] for t in times]
def match(pattern, text):
    return bool(pattern.fullmatch(text))
words = ["github.com/a/b", "github.com/a.b-c/d_e.f", "github.com/a/b/c", "github.com//b", "git_hub.com/a/b",
         "github.com/a/b\n", "op", "a[bot]", "a[bot]x", "[bot]", "-a", "a-b_c.d", "A", "\u212a", "a b", "",
         "0" * 64, "0" * 63, "0" * 65, "A" * 64, "g" * 64, "0" * 63 + "\n", "\u0661" * 64]
result["patterns"] = [[cps(w), match(legacy.REPO, w), match(legacy.SHA, w), match(legacy.LOGIN, w),
                       match(legacy.EDIT_TIME, w)] for w in words]
lines = ["- [ ] a", "- [x] a", "- [X]", "- [ ]", "- [ ]\n", "- [ ]\r\n", "- [ ]\x0b", "- [ ]\x1c", "- [ ]\u2028",
         "- [ ]\u3000", "- [ ]a", " \t- [ ] a", "\u3000- [ ] a", "-  [ ] a", "- [y] a", "* [ ] a", "- [ ]\x85",
         "    - [x] a", "- [  ] a", "- []"]
def checkbox(line):
    found = legacy.CHECKBOX.match(line)
    return None if not found else [found.start(2), ord(found.group(2))]
result["checkbox"] = [[cps(line), checkbox(line)] for line in lines]
texts = ["", "a", "a\n", "a\r\nb", "a\rb\n", "a\n\nb", "a\x0bb\x0cc\x1cd\x1de\x1ef\x85g\u2028h\u2029i",
         "a\r\r\nb", "\n", "\r\n\r\n", "a\x1fb\u0085"]
result["splitlines_cases"] = [[cps(t), [cps(x) for x in t.splitlines(True)], [cps(x) for x in t.splitlines()]]
                              for t in texts]
pairs = [("1", "1.0"), ("1", "true"), ("0", "false"), ("0", "-0.0"), ("NaN", "NaN"), ("[NaN]", "[NaN]"),
         ("9007199254740993", "9007199254740992.0"), ("9007199254740992", "9007199254740992.0"),
         ("1e400", "Infinity"), ("-1e400", "-Infinity"), ("Infinity", "Infinity"),
         ("123456789012345678901234567890", "1.2345678901234568e+29"),
         ("123456789012345677877719597056", "1.2345678901234568e+29"), ("1.5", "1"), ("2", "2.0000000000000004"),
         ("{\"a\": 1}", "{\"a\": 1.0}"), ("{\"a\": 1, \"b\": 2}", "{\"b\": 2, \"a\": 1}"), ("[1, 2]", "[2, 1]"),
         ("\"a\"", "\"a\""), ("null", "null"), ("null", "false"), ("[]", "{}"), ("\"1\"", "1"),
         ("{\"a\": NaN}", "{\"a\": NaN}"), ("[[NaN]]", "[[NaN]]"), ("-0", "0"), ("true", "1.0"),
         ("1e16", "10000000000000000"), ("1e300", "1" + "0" * 300), ("1e22", "1" + "0" * 22),
         ("1e23", "1" + "0" * 23), ("-5", "-5.0"), ("5", "-5.0")]
result["eq"] = [[a, b, json.loads(a) == json.loads(b), [json.loads(a)] == [json.loads(b)]] for a, b in pairs]
import pathlib, subprocess
ospec = importlib.util.spec_from_file_location(
    "issue_origin_repo", pathlib.Path(sys.argv[1]).resolve().parents[2] / "ship-task/scripts/origin-repo.py")
origin = importlib.util.module_from_spec(ospec)
ospec.loader.exec_module(origin)
urls = ["https://github.com/o/r.git", "https://github.com/o/r", "https://github.com/o/r/", "https://github.com/o/r//",
        "https://GitHub.COM/O/R.git", "https://t@github.com/o/r", "https://a@b@github.com/o/r", "https://@github.com/o/r",
        "https://u:p@github.com/o/r", "https://github.com:443/o/r", "https://github.com/o/.git", "https://github.com/o/..git",
        "https://github.com/o/...git", "https://github.com/o/r.git.git", "https://github.com/o", "https://github.com//r",
        "https://gith_ub.com/o/r", "https://github.com/o/r/x", "https://github.com/\u4f8b/r", "https://us\0er@github.com/o/r",
        "ssh://git@github.com/o/r.git", "ssh://github.com/o/r", "ssh://g:it@github.com/o/r", "ssh://a@b@github.com/o/r",
        "ssh://git@github.com/o/r/", "ssh://git@github.com:22/o/r", "git@github.com:o/r.git", "git@github.com:o/r/",
        "github.com:o/r", "a@b@c:o/r", "user:pw@host:o/r", "g/it@github.com:o/r", "git@github.com:o/.git",
        "git@github.com:/o/r", "git@github.com:o/r:x", "file:///srv/r.git", "", "https://", "git@:o/r",
        "HTTPS://github.com/o/r", "git@github.com:o/r\u2028"]
def parsed(url):
    value = origin.parse(url)
    if value is None:
        return None
    return [value["form"], None if value["user"] is None else cps(value["user"]), cps(value["host"]),
            cps(value["owner"]), cps(value["repo"])]
result["origin_parse"] = [[cps(url), parsed(url)] for url in urls]
G = ("hostname github.com\nport 22\nstricthostkeychecking ask\nuserknownhostsfile ~/.ssh/known_hosts\n"
     "globalknownhostsfile /etc/ssh/ssh_known_hosts\nnohostauthenticationforlocalhost no\n")
samples = [G, G.replace("port 22\n", ""), G.replace("port 22", "port"), G + "hostname github.com\n",
           G + "hostkeyalias github.com\n", G + "hostkeyalias x\n", G + "hostkeyalias\n", G.upper(),
           G.replace("stricthostkeychecking", "stricthost\u212aeychecking"), G.replace("ask", "no"),
           G.replace("ask", "YES"), G.replace("ask", "true"), G.replace("ask", "accept-new"),
           G.replace("ask", "accept-new").replace("~/.ssh/known_hosts", "/dev/null"),
           G.replace("ask", "accept-new").replace("~/.ssh/known_hosts", "///dev//./null x"),
           G.replace("ask", "accept-new").replace("~/.ssh/known_hosts", "/dev/x/../null"),
           G.replace("ask", "accept-new").replace("~/.ssh/known_hosts", "/../dev/null"),
           G.replace("ask", "accept-new").replace("~/.ssh/known_hosts", "dev/null"),
           G.replace("ask", "accept-new").replace("~/.ssh/known_hosts", "/dev/nul"),
           G.replace("~/.ssh/known_hosts", "/dev/null"), G.replace("~/.ssh/known_hosts", "None"),
           G.replace("~/.ssh/known_hosts", "none x"), G.replace("no\n", "yes\n"), G.replace("no\n", "False\n"),
           G.replace("port 22", "  port \t 22  "), G.replace("port 22", "port\u300022"),
           G.replace("port 22", "port\u00a022"), G.replace("port 22", "port 22 x"), G.replace("port 22", "port 022"),
           G.replace("hostname github.com", "hostname GitHub.com"), G.replace("\n", "\r\n"),
           G.replace("\n", "\x0b"), G.replace("\n", "\u2028"), "", "\n\n", G + "unknown x\n",
           G.replace("hostname github.com", "HostName github.com"), G.replace("port 22", "\u0130port 22")]
def ssh_result(text):
    real = subprocess.run
    subprocess.run = lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 0, text, "")
    try:
        return origin.ssh_is_github()[0]
    finally:
        subprocess.run = real
result["ssh_settings"] = [[cps(text), ssh_result(text)] for text in samples]
print(json.dumps(result, ensure_ascii=True, sort_keys=True))
"""


def values_fixture(python):
    """R4J_PYTHON で単体検査の固定期待を作る(JSON のテキスト)。"""
    with tempfile.TemporaryDirectory(prefix="r4j-values-") as temp:
        done = support_native.run_command([python.path, "-I", "-B", "-c", VALUES_GENERATOR, str(LEGACY)], cwd=temp,
                                          env={"PATH": os.defpath, "LC_ALL": "C.UTF-8"}, timeout=300)
    if done.returncode != 0 or done.timed_out:
        raise Failure(f"単体検査の固定期待を作れない: {done.returncode} {done.stderr!r}")
    return done.stdout.decode("ascii")


def check_values_fixture(python):
    """本家 3.10.11 で作り直した固定期待が、native/fixtures/r4j/values.json と同じか。"""
    made = json.loads(values_fixture(python))
    saved = json.loads(VALUES_FIXTURE.read_text(encoding="ascii"))
    if made != saved:
        keys = sorted(key for key in set(made) | set(saved) if made.get(key) != saved.get(key))
        raise Failure(f"単体検査の固定期待が本家 3.10.11 と違う({VALUES_FIXTURE.name} の {keys})。作り直す")
    return len(made)


# ---------------------------------------------------------------- 控えの組み立て

def load_legacy_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


TASK_DIGEST = load_legacy_module("r4j_task_digest", LEGACY_FILES["task-digest.py"])
CHECK_BODY = "# 設計\n\n## 実装\n- [ ] 変更する\n- [x] 済み\n\n## 追加修正記録\n"
CHECK_SHA_ARG = "--expect-body-sha256"
EDIT = {"editor": "operator", "edited_at": "2026-01-02T03:04:05Z"}


def body_sha(body):
    return hashlib.sha256(body.encode("utf-8", "surrogatepass")).hexdigest()


def snapshot_doc(text, **change):
    """旧版の snapshot() と同じ形の控えの辞書(変えたい鍵だけを change で渡す。値が DROP なら鍵を除く)。"""
    try:
        digest = TASK_DIGEST.digest(text)
    except (TASK_DIGEST.DigestError, UnicodeEncodeError):
        digest = None
    value = {"version": 1, "repo": "github.com/example/project", "issue": 320, "title": "設計", "body": text,
             "history_checked": True, "body_sha256": body_sha(text), "task_digest": digest,
             "line_count": len(text.splitlines()), "author": "operator", "author_is_bot": False,
             "editor": "operator", "last_edited_at": "2026-01-02T03:04:05Z", "viewer": "operator",
             "edits": [dict(EDIT)]}
    for key, item in change.items():
        if item is DROP:
            value.pop(key, None)
        else:
            value[key] = item
    return value


DROP = object()


def snapshot_bytes(value):
    return (json.dumps(value, ensure_ascii=True) + "\n").encode("ascii")


def check_case(case_id, group, before, after, *, sha=None, snapshot=None, env=None, **extra):
    """check-checkboxes の 1 件(控え s.json・本文 b.md)。"""
    files = {"s.json": snapshot if snapshot is not None else snapshot_bytes(snapshot_doc(before)),
             "b.md": raw(after)}
    files.update(extra.pop("files", {}))
    argv = extra.pop("argv", None) or ["check-checkboxes", "--snapshot", "s.json", "--body-file", "b.md",
                                       CHECK_SHA_ARG, sha if sha is not None else body_sha(before)]
    return Case(case_id, group, argv, env=env or {}, files=files, **extra)


def gh_issue_state(body, title="設計", author="operator", viewer="operator"):
    """snapshot を通す偽の gh の応答(Issue 320・1 ページの履歴)。"""
    view = {"number": 320, "title": title, "body": body, "author": {"login": author}}
    graphql = {"data": {"repository": {"issue": {
        "number": 320, "title": title, "body": body, "author": {"login": author},
        "editor": {"login": "operator"}, "lastEditedAt": "2026-01-02T03:04:05Z",
        "userContentEdits": {"nodes": [{"editor": {"login": "operator"}, "editedAt": "2026-01-02T03:04:05Z"}],
                             "pageInfo": {"hasNextPage": False, "endCursor": None}}}}}}
    def text(value):
        return json.dumps(value, ensure_ascii=False).encode("utf-8")
    return {"responses": [
        response(["repo", "view"], text({"name": "project", "isPrivate": True, "viewerPermission": "ADMIN"}),
                 mode="prefix"),
        response(["issue", "view"], text(view), mode="prefix"),
        response(["api", "user"], text({"login": viewer}), mode="prefix"),
        response(["api", "graphql"], text(graphql), mode="prefix"),
    ]}


# 旧版の snapshot で作る控え(本文の名前 → 本文)。比較器が流す前に旧版で作る。
MADE_BODIES = {
    "basic": CHECK_BODY,
    "fences": "```\n- [ ] 例\n```\n- [ ] 実物\n\n## 追加修正記録\n",
    "crlf": "\ufeff```\r\n- [ ] 例\r\n```\r\n  - [ ] 実物\r\n\r\n## 追加修正記録\r\n",
    "breaks": "- [ ] a\x0b- [ ] b\x1c- [ ] c\u2028- [ ] d\n\n## 追加修正記録\n",
    # タスクの書式でない本文(控えの task_digest が null になる。update の --expect-task-digest の組)。
    "plain": "メモ\n",
}


def made_snapshots(ctx):
    """旧版の snapshot で控えを作る(本文の名前 → 控えのバイト列)。"""
    made = {}
    for label, body in MADE_BODIES.items():
        case = Case(f"setup-{label}", "checkbox", ["snapshot", "--dir", ".", "--issue", "320", "--out", "o.json",
                                                  "--body-out", "b.md"],
                    fakes={"git": git_origin(), "gh": gh_issue_state(body)})
        result = run_side(ctx, ctx.new_case_root(), case, "legacy")
        if result.exit != 0 or "o.json" not in result.created:
            raise Failure(f"旧版の snapshot で控え({label})を作れない: {result.exit} {result.stderr!r}")
        made[label] = result.created["o.json"][2]
    return made


def stand_in_snapshots():
    """件の並びだけを作るときの、控えの代わり(中身は流す前に旧版で作ったものに替える)。"""
    return {label: snapshot_bytes(snapshot_doc(body)) for label, body in MADE_BODIES.items()}


# ---------------------------------------------------------------- 群: checkbox

def checkbox_cases(made):
    cases = []

    def add(name, before, after, **extra):
        cases.append(check_case(f"checkbox-{name}", "checkbox", before, after, **extra))

    body = CHECK_BODY
    add("unchanged", body, body)
    add("check-one", body, body.replace("- [ ] 変更する", "- [x] 変更する"))
    # 既存テストの直接呼び(scripts/test_issue_body.py :883・:892・:900・:907)を CLI へ移した件。
    for index, after in enumerate([body.replace("変更する", "変更した"), body.replace("- [x] 済み\n", ""),
                                   body.replace("- [x]", "- [ ]"), body.replace("- [ ]", "- [X]"),
                                   body.rstrip("\n"), body.replace("\n", "\r\n")]):
        add(f"reject-{index}", body, after)
    for index, fence in enumerate(("```", "~~~", "   ````")):
        fenced = f"{fence}\n- [ ] 例\n{fence}\n- [ ] 実物\n"
        add(f"fence-{index}", fenced, fenced.replace("- [ ] 実物", "- [x] 実物"))
        add(f"fence-inside-{index}", fenced, fenced.replace("- [ ] 例", "- [x] 例"))
    crlf = "\ufeff```\r\n- [ ] 例\r\n```\r\n  - [ ] 実物\r\n"
    add("bom-crlf", crlf, crlf.replace("- [ ] 実物", "- [x] 実物"))
    add("bom-crlf-inside", crlf, crlf.replace("- [ ] 例", "- [x] 例"))
    for index, fenced in enumerate(("```\n- [ ] 例\n", "    ```\n- [ ] 例\n    ```\n", "\t```\n```\n",
                                    "~~~\n```\n- [ ] a\n", "```\n~~~\n```\n- [ ] a\n", "````\n```\n- [ ] a\n",
                                    "```\n- [ ] a\n````\n- [ ] b\n", "``` x\n- [ ] a\n```  \t\n- [ ] b\n",
                                    "```\n- [ ] a\n``` x\n")):
        add(f"fence-kind-{index}", fenced, fenced)
        add(f"fence-kind-check-{index}", fenced, fenced.replace("- [ ] a", "- [x] a"))
    upper = "- [X] a\n- [x] b\n- [ ] c\n"
    add("upper-count", upper, upper.replace("- [ ] c", "- [x] c"))
    add("upper-target", upper, upper.replace("- [ ] c", "- [X] c"))
    add("uncheck-upper", upper, upper.replace("- [X] a", "- [ ] a"))
    tabs = "\t- [ ] a\n \t - [ ] b\n"
    add("tab-indent", tabs, tabs.replace("- [ ] a", "- [x] a").replace("- [ ] b", "- [x] b"))
    add("same-line-change", "- [ ] a b\n", "- [x] a c\n")
    add("same-line-ending", "- [ ] a\n", "- [x] a\r\n")
    add("not-checkbox", "- [ ]a\n", "- [x]a\n")
    add("not-checkbox-space", "-  [ ] a\n", "-  [x] a\n")
    add("eof-no-newline", "- [ ] a", "- [x] a")
    add("eof-checkbox-only", "- [ ]", "- [x]")
    add("line-count", "- [ ] a\n", "- [x] a\n\n")
    add("empty", "", "")
    add("many", "- [ ] a\n- [ ] b\n- [x] c\n", "- [x] a\n- [x] b\n- [x] c\n")
    for name, sep in (("vt", "\x0b"), ("fs", "\x1c"), ("gs", "\x1d"), ("rs", "\x1e"), ("nel", "\x85"),
                      ("ls", "\u2028"), ("ps", "\u2029"), ("ff", "\x0c"), ("cr", "\r")):
        text = f"- [ ] a{sep}- [ ] b{sep}"
        add(f"break-{name}", text, text.replace("- [ ] b", "- [x] b"))
    add("break-mixed-fence", "```\x0b- [ ] a\n```\n- [ ] b\n", "```\x0b- [ ] a\n```\n- [x] b\n")
    add("space-after", "- [ ]\u3000a\n", "- [x]\u3000a\n")
    add("space-after-1c", "- [ ]\x1ca\n", "- [x]\x1ca\n")
    add("bom-only-first", "\ufeff- [ ] a\n\ufeff- [ ] b\n", "\ufeff- [ ] a\n\ufeff- [x] b\n")
    # 旧版の snapshot で作った控え。
    for label, body in MADE_BODIES.items():
        add(f"made-{label}", body, body.replace("- [ ] ", "- [x] ", 1), snapshot=made[label])
        add(f"made-{label}-same", body, body, snapshot=made[label])
    # 成功の出力と「停止:」の書込みの失敗(呼出履歴が見える件を含む)。
    modes = (("buffered", {}), ("unbuffered", {"PYTHONUNBUFFERED": "1"}))
    stop_line = f"fd=2,prefix={hexs('停止')},action=fail,errno={EIO}"
    for mode, env in modes:
        add(f"result-devfull-{mode}", body, body, env=env, stdout="devfull")
        add(f"result-once-{mode}", body, body, env=env, shim=f"fd=1,nth=1,action=fail,errno={EIO}")
        add(f"result-fsize-{mode}", body, body, env=env, stdout="file", rlimit_fsize=10)
        add(f"stop-devfull-{mode}", body, body + "x\n", env=env, stderr="devfull")
        add(f"stop-once-{mode}", body, body + "x\n", env=env, shim=stop_line)
        add(f"stop-fence-once-{mode}", "```\n", "```\n", env=env, shim=stop_line)
        add(f"stop-broken-{mode}", body, body + "x\n", env=env, stderr="broken")
    add("stop-merged", body, body + "x\n", stderr="stdout")
    return cases


# ---------------------------------------------------------------- 群: snapshot-file

def snapshot_file_cases(made):
    cases = []
    body = CHECK_BODY
    stop_line = f"fd=2,prefix={hexs('停止')},action=fail,errno={EIO}"

    def add(name, value=None, *, snapshot=None, **extra):
        data = snapshot if snapshot is not None else snapshot_bytes(value)
        cases.append(check_case(f"snapshot-file-{name}", "snapshot-file", body, body, snapshot=data, **extra))
        # 「停止:」の書込みを 1 回だけ失敗させ、捕まえた例外の呼出履歴(連鎖)を比べる。
        if extra.get("shim") is None and extra.get("stderr") is None:
            cases.append(check_case(f"snapshot-file-{name}-trace", "snapshot-file", body, body, snapshot=data,
                                    shim=stop_line, **extra))

    add("ok", snapshot_doc(body))
    for index, value in enumerate([2, "1", 1.0, True, None, 0, -1]):
        add(f"version-{index}", snapshot_doc(body, version=value))
    add("version-missing", snapshot_doc(body, version=DROP))
    for index, value in enumerate([None, 1, ["a"], "github.com/a", "github.com/a/b/c", "git hub.com/a/b",
                                   "github.com/a/b\n"]):
        add(f"repo-{index}", snapshot_doc(body, repo=value))
    for index, value in enumerate([0, -1, True, 1.0, "320", None, 10 ** 30]):
        add(f"issue-{index}", snapshot_doc(body, issue=value))
    for index, value in enumerate([None, 1, ["t"], "\ud800"]):
        add(f"title-{index}", snapshot_doc(body, title=value))
    add("body-number", snapshot_doc(body, body=5))
    for index, text in enumerate(["a\ud800", "a\udcff", "\ud800\udfff", "\ud800\ud801b"]):
        value = snapshot_doc(body)
        value["body"] = text
        add(f"body-surrogate-{index}", value)
    for name, sha in (("upper", body_sha(body).upper()), ("short", body_sha(body)[:63]),
                      ("long", body_sha(body) + "0"), ("other", "0" * 64), ("newline", body_sha(body) + "\n"),
                      ("nonhex", "g" * 64)):
        cases.append(check_case(f"snapshot-file-sha-{name}", "snapshot-file", body, body, sha=sha))
        cases.append(check_case(f"snapshot-file-sha-{name}-trace", "snapshot-file", body, body, sha=sha,
                                shim=stop_line))
    for index, value in enumerate([False, 1, "true", None]):
        add(f"history-{index}", snapshot_doc(body, history_checked=value))
    add("history-missing", snapshot_doc(body, history_checked=DROP))
    for key in ("author", "author_is_bot", "editor", "last_edited_at", "viewer", "edits", "body_sha256",
                "task_digest", "line_count"):
        add(f"missing-{key}", snapshot_doc(body, **{key: DROP}))
    add("extra-key", snapshot_doc(body, extra=1))
    for index, value in enumerate([0, True, 7.0, "7", None, -7, 8]):
        add(f"line-count-{index}", snapshot_doc(body, line_count=value))
    add("line-count-true-one", snapshot_doc("x\n", line_count=True))
    add("body-sha-other", snapshot_doc(body, body_sha256="0" * 64))
    add("body-sha-number", snapshot_doc(body, body_sha256=1))
    add("task-digest-other", snapshot_doc(body, task_digest="sha256:0000000000000000"))
    add("task-digest-null", snapshot_doc(body, task_digest=None))
    add("task-digest-none-body", snapshot_doc("x\n"))
    for index, (author, bot) in enumerate([("app/robot", True), ("app/robot", False), ("robot[bot]", True),
                                           ("op", "true"), ("op", None), ("op", 1), ("", False), ("-op", False),
                                           (5, False), (None, False), ("app/", True), ("app/-x", True)]):
        add(f"author-{index}", snapshot_doc(body, author=author, author_is_bot=bot))
    for index, value in enumerate(["OPERATOR", "other", "", None, 3, "a[bot]", "a b"]):
        add(f"viewer-{index}", snapshot_doc(body, viewer=value))
    add("unedited", snapshot_doc(body, editor=None, last_edited_at=None, edits=[]))
    add("unedited-with-edits", snapshot_doc(body, editor=None, last_edited_at=None))
    add("editor-only", snapshot_doc(body, last_edited_at=None))
    add("time-only", snapshot_doc(body, editor=None))
    for index, value in enumerate([None, 1, "x", "Operator"]):
        add(f"editor-{index}", snapshot_doc(body, editor=value))
    for index, value in enumerate(["2026-01-02T03:04:05.123Z", "2026-01-02T03:04:05.12Z", "2026-02-30T00:00:00Z",
                                   "2026-01-02T24:00:00Z", "2026-01-02T03:04:05", "\uff12026-01-02T03:04:05Z", 1,
                                   "2026-01-02T03:04:05.1234567Z", "0000-01-01T00:00:00Z"]):
        add(f"last-time-{index}", snapshot_doc(body, last_edited_at=value))
    for index, edits in enumerate([
            "x", None, [1], [[]], [{"editor": "operator"}], [{"editor": "operator", "edited_at": "x"}],
            [dict(EDIT, extra=1)], [{"edited_at": EDIT["edited_at"], "editor": "operator"}],
            [{"editor": "bad name", "edited_at": EDIT["edited_at"]}], [{"editor": 5, "edited_at": "x"}],
            [{"editor": "operator", "edited_at": "2026-01-01T00:00:00Z"}],
            [{"editor": "other", "edited_at": EDIT["edited_at"]}],
            [{"editor": "OPERATOR", "edited_at": EDIT["edited_at"]}],
            [dict(EDIT), {"editor": "a", "edited_at": "2026-01-01T00:00:00Z"}],
            [{"editor": "a", "edited_at": "2026-01-01T00:00:00Z"}, dict(EDIT)],
            [dict(EDIT), {"editor": "a", "edited_at": "2026-01-03T00:00:00Z"}],
            [{"editor": "b", "edited_at": EDIT["edited_at"]}, {"editor": "a", "edited_at": EDIT["edited_at"]},
             dict(EDIT)],
            [{"editor": "a", "edited_at": "2026-01-02T03:04:05.000Z"}, dict(EDIT)],
            [dict(EDIT), {"editor": "a", "edited_at": "2026-01-02T03:04:05.000Z"}],
            [{"editor": "operator", "edited_at": "2026-01-02T03:04:05.000000Z"}, dict(EDIT)],
            [dict(EDIT), dict(EDIT)],
            []]):
        add(f"edits-{index}", snapshot_doc(body, edits=edits))
    add("edits-unsorted-editor", snapshot_doc(body, edits=[{"editor": "z", "edited_at": EDIT["edited_at"]},
                                                           dict(EDIT)]))
    valid = snapshot_bytes(snapshot_doc(body))
    for name, data in (("not-json", b"{"), ("array", b"[]"), ("string", b"\"x\""), ("number", b"1"),
                       ("empty", b""), ("bom", b"\xef\xbb\xbf" + valid), ("bom-text", b"\xef\xbb\xbf{}"),
                       ("non-utf8", b"{\"a\": \"\xff\"}"), ("non-utf8-end", valid + b"\xe3\x81"),
                       ("crlf", valid.replace(b", ", b",\r\n")), ("extra-data", valid + b"x"),
                       ("trailing-comma", b"{\"a\": 1,}"), ("nan", valid.replace(b"\"issue\": 320", b"\"issue\": NaN")),
                       ("dup-key", valid.replace(b"{\"version\": 1", b"{\"version\": 2, \"version\": 1")),
                       ("dup-key-last", valid[:-2] + b", \"version\": 2}\n"),
                       ("int-4301", valid.replace(b"\"issue\": 320", b"\"issue\": " + b"1" * 4301)),
                       ("control", b"{\"a\": \"\x01\"}"), ("escape", b"{\"a\": \"\\q\"}"),
                       ("unicode-escape", b"{\"a\": \"\\u12\"}"), ("tab-ws", valid.replace(b", ", b",\t")),
                       ("ff-ws", valid.replace(b", ", b",\x0c"))):
        add(f"text-{name}", snapshot=data)
    add("int-4301-unlimited", snapshot=valid.replace(b"\"issue\": 320", b"\"issue\": " + b"1" * 4301),
        env={"PYTHONINTMAXSTRDIGITS": "0"})
    # 控えと本文のパスの種類。
    for name, item in (("dir", {"kind": "dir"}), ("fifo", {"kind": "fifo"}),
                       ("link", {"kind": "symlink", "target": "real.json"}),
                       ("broken-link", {"kind": "symlink", "target": "missing.json"}),
                       ("loop-link", {"kind": "symlink", "target": "p.json"}),
                       ("unreadable", {"kind": "file", "data": valid, "mode": 0})):
        files = {"p.json": item, "real.json": valid}
        argv = ["check-checkboxes", "--snapshot", "p.json", "--body-file", "b.md", CHECK_SHA_ARG, body_sha(body)]
        cases.append(check_case(f"snapshot-file-path-{name}", "snapshot-file", body, body, files=files, argv=argv))
        cases.append(check_case(f"snapshot-file-path-{name}-trace", "snapshot-file", body, body, files=files,
                                argv=argv, shim=stop_line))
        argv = ["check-checkboxes", "--snapshot", "s.json", "--body-file", "p.json", CHECK_SHA_ARG, body_sha(body)]
        cases.append(check_case(f"snapshot-file-body-{name}", "snapshot-file", body, body, files=files, argv=argv))
    for name, argv in (("missing", ["--snapshot", "none.json", "--body-file", "b.md"]),
                       ("missing-body", ["--snapshot", "s.json", "--body-file", "none.md"]),
                       ("empty-path", ["--snapshot", "", "--body-file", "b.md"]),
                       ("dir-slash", ["--snapshot", "s.json/", "--body-file", "b.md"]),
                       ("list-snapshot", ["--snapshot=--", "--body-file", "b.md"]),
                       ("list-body", ["--snapshot", "s.json", "--body-file=--"]),
                       ("list-both", ["--snapshot=--", "--body-file=--"])):
        full = ["check-checkboxes", *argv, CHECK_SHA_ARG, body_sha(body)]
        cases.append(check_case(f"snapshot-file-arg-{name}", "snapshot-file", body, body, argv=full))
        cases.append(check_case(f"snapshot-file-arg-{name}-trace", "snapshot-file", body, body, argv=full,
                                shim=stop_line))
    list_sha = ["check-checkboxes", "--snapshot", "s.json", "--body-file", "b.md", f"{CHECK_SHA_ARG}=--"]
    cases.append(check_case("snapshot-file-arg-list-sha", "snapshot-file", body, body, argv=list_sha))
    cases.append(check_case("snapshot-file-arg-list-sha-bad-version", "snapshot-file", body, body, argv=list_sha,
                            snapshot=snapshot_bytes(snapshot_doc(body, version=2))))
    for name, data in (("body-non-utf8", b"- [ ] \xff\n"), ("body-non-utf8-end", b"- [ ] a\n\xe3"),
                       ("body-bom", "\ufeff" + body)):
        cases.append(check_case(f"snapshot-file-{name}", "snapshot-file", body, data))
        cases.append(check_case(f"snapshot-file-{name}-trace", "snapshot-file", body, data, shim=stop_line))
    non_utf8 = {b"s\xff.json": snapshot_bytes(snapshot_doc(body))}
    cases.append(check_case("snapshot-file-name-non-utf8", "snapshot-file", body, body, files=non_utf8,
                            argv=["check-checkboxes", "--snapshot", b"s\xff.json", "--body-file", "b.md",
                                  CHECK_SHA_ARG, body_sha(body)]))
    cases.append(check_case("snapshot-file-name-missing-non-utf8", "snapshot-file", body, body,
                            argv=["check-checkboxes", "--snapshot", b"n\xff.json", "--body-file", "b.md",
                                  CHECK_SHA_ARG, body_sha(body)], shim=stop_line))
    for label in MADE_BODIES:
        add(f"made-{label}", snapshot=made[label], sha=body_sha(MADE_BODIES[label]))
    return cases


# ---------------------------------------------------------------- 群: json-depth(控えの分)

SNAPSHOT_DEPTH = 990
PREFLIGHT_DEPTH = 991
FETCH_DEPTH = 990
PERMISSION_DEPTH = 990


def depth_cases():
    """JSON の入れ子の上限(控えは 990 段・preflight の gh の応答は 991 段。設計の「維持する動作」4)。"""
    cases = []
    body = CHECK_BODY

    def snapshot_case(name, text, **extra):
        cases.append(check_case(f"json-depth-snapshot-{name}", "json-depth", body, body,
                                snapshot=text.encode("utf-8"), **extra))

    def preflight_case(name, text, **extra):
        cases.append(Case(f"json-depth-preflight-{name}", "json-depth", PREFLIGHT,
                          fakes={"git": git_origin(), "gh": gh_permission(text.encode("utf-8"))}, **extra))

    depth_variants(SNAPSHOT_DEPTH, snapshot_case)
    depth_variants(PREFLIGHT_DEPTH, preflight_case)
    # fetch の 3 つの gh の応答(:148・:156・:164。どれも 990 段)。
    for site, make in (("view", lambda raw: snap_fakes(view=raw)), ("user", lambda raw: snap_fakes(user=raw)),
                       ("graphql", lambda raw: snap_fakes(pages=[raw]))):
        def fetch_case(name, text, site=site, make=make, **extra):
            cases.append(Case(f"json-depth-fetch-{site}-{name}", "json-depth", SNAP_ARGV,
                              fakes=make(text.encode("utf-8")), **extra))
        depth_variants(FETCH_DEPTH, fetch_case)
    return cases


def write_depth_cases(made):
    """update・create の permission と fetch の応答の入れ子の上限(どれも 990 段)。

    「停止:」の書込みを失敗させる件(depth_variants の trace-delimiter)は、親だけの差し込みに替える(update_cases の
    説明と同じ理由。R4U の差し込みは、本文を gh の標準入力へ書く親と、同じ時に記録を書く子〈差し込みを受け継いだ
    記録の道具〉の両方が記録の 1 行を分けて書き、行が混ざることがある)。"""
    cases = []
    sha = body_sha(CHECK_BODY)
    update_argv = ["update", "--dir", ".", "--issue", "320", "--snapshot", "s.json", "--body-file", "b.md",
                   CHECK_SHA_ARG, sha]
    create_argv = ["create", "--dir", ".", "--out", "o.json", "--body-file", "b.md", "--title", SNAP_TITLE]
    edit = response(["issue", "edit"], mode="prefix")
    create = response(["issue", "create"], CREATE_URL, mode="prefix")
    sites = {
        "update-permission": (update_argv, lambda raw: write_fakes(permission=raw, edit=edit)),
        "update-fetch": (update_argv, lambda raw: write_fakes(views=[view_doc()], users=[{"login": "operator"}],
                                                              pages=[raw], edit=edit)),
        "update-refetch": (update_argv, lambda raw: write_fakes(
            views=[view_doc(), view_doc(NEW_BODY)], users=[{"login": "operator"}] * 2, pages=[gql_page(), raw],
            edit=edit)),
        "create-permission": (create_argv, lambda raw: write_fakes(permission=raw, create=create)),
        "create-refetch": (create_argv, lambda raw: write_fakes(views=[view_doc()], users=[{"login": "operator"}],
                                                                pages=[raw], create=create)),
    }
    files = {"s.json": made["basic"], "b.md": NEW_BODY.encode("utf-8")}
    for site, (argv, make) in sites.items():
        group_files = files if site.startswith("update") else {"b.md": CHECK_BODY.encode("utf-8")}

        def write_case(name, text, site=site, argv=argv, make=make, group_files=group_files, **extra):
            if extra.pop("shim", None) is not None:
                extra["pshim"] = STOP_PSHIM
            cases.append(Case(f"json-depth-{site}-{name}", "json-depth", argv, fakes=make(text.encode("utf-8")),
                              files=group_files, **extra))
        depth_variants(PERMISSION_DEPTH, write_case)
    return cases


def depth_variants(depth, add):

    def arrays(total, inner):
        # 辞書 1 段の中に配列を重ね、開いた入れ物の数が total のところに inner を置く。
        return '{"a": ' + "[" * (total - 1) + inner

    def dicts(total, inner):
        return '{"a": ' * (total - 1) + "{" + inner

    for total in (depth, depth + 1):
        add(f"arrays-{total}", '{"a": ' + "[" * (total - 1) + "]" * (total - 1) + "}")
        add(f"dicts-{total}", '{"a": ' * (total - 1) + '{"a": 1' + "}" * total)
        add(f"arrays-open-{total}", arrays(total, ""))
    for c in range(depth - 3, depth + 1):
        add(f"delimiter-{c}", arrays(c, "1 2"))
        add(f"key-{c}", dicts(c, "1"))
        add(f"colon-{c}", dicts(c, '"k" 1'))
        add(f"unterminated-{c}", arrays(c, '"abc'))
        add(f"control-{c}", arrays(c, '"a\x01"'))
        add(f"escape-{c}", arrays(c, '"\\q"'))
        add(f"uescape-{c}", arrays(c, '"\\u12x"'))
        add(f"value-{c}", arrays(c, "x"))
        add(f"extra-{c}", arrays(c, "1" + "]" * (c - 1) + "} x"))
        add(f"int-digits-{c}", arrays(c, "1" * 4301))
    for r in (3, 2):
        c = depth - r
        add(f"closed-sibling-r{r}", '{"x": [[]], "name": ' + "[" * (c - 1) + "1 2")
        add(f"closed-sibling-dict-r{r}", '{"x": {"y": {}}, "name": ' + "[" * (c - 1) + "1 2")
        add(f"string-brackets-r{r}", '{"s": "a\\"[{", "t": "]}", "b": ' + "[" * (c - 1) + "1 2")
    for r in (2, 1):
        c = depth - r
        add(f"position-bracket-r{r}", arrays(c, "1 ["))
        add(f"position-brace-r{r}", dicts(c, "{"))
        add(f"string-escape-r{r}", '{"s": "\\\\", "b": ' + "[" * (c - 1) + "1 2")
    for r in (0, 1):
        c = depth - r
        for name in ("NaN", "Infinity", "-Infinity"):
            add(f"constant-{name}-r{r}", arrays(c, name))
        add(f"number-r{r}", arrays(c, "1"))
    add("constant-in-dict-r0", dicts(depth, '"k": NaN'))
    add("bom-deep", "\ufeff" + arrays(depth, "1 2"))
    add("trace-delimiter", arrays(depth - 3, "1 2"), shim=f"fd=2,prefix={hexs('停止')},action=fail,errno={EIO}")
    add("trace-recursion-devfull", arrays(depth, "1 2"), stderr="devfull")


# ---------------------------------------------------------------- 群: 単位 3(子の起動・origin・preflight)

GH_PERMISSION = b'{"name": "project", "isPrivate": true, "viewerPermission": "ADMIN"}'
SSH_URL = "git@github.com:example/project.git"
SSH_G = (b"user git\nhostname github.com\nport 22\nstricthostkeychecking ask\n"
         b"userknownhostsfile ~/.ssh/known_hosts ~/.ssh/known_hosts2\n"
         b"globalknownhostsfile /etc/ssh/ssh_known_hosts /etc/ssh/ssh_known_hosts2\n"
         b"nohostauthenticationforlocalhost no\n")
STOP_SHIM = f"fd=2,prefix={hexs('停止')},action=fail,errno={EIO}"
# 親だけの差し込みで「停止:」の書込みを失敗させる(子の起動の失敗と重なる件)。
STOP_PSHIM = f"fd=2,prefix={hexs('停止')},errno={EIO}"
PREFLIGHT = ["preflight", "--dir", "."]


def gh_permission(stdout=GH_PERMISSION, **extra):
    return {"responses": [response(["repo", "view"], stdout, mode="prefix", **extra)]}


def git_ssh_origin(url=SSH_URL, ssh_command=None):
    """origin が 1 つの ssh の URL を返す偽の git(core.sshCommand は無いか、ssh_command)。"""
    raw = url.encode()
    command = response(["config", "--get", "core.sshCommand"], exit=1, mode="suffix") if ssh_command is None else \
        response(["config", "--get", "core.sshCommand"], ssh_command, mode="suffix")
    return {"responses": [
        response(["remote"], b"origin\n", mode="suffix"),
        response(["config", "--get", "remote.origin.vcs"], exit=1, mode="suffix"),
        response(["remote", "get-url", "--all", "origin"], raw + b"\n", mode="suffix"),
        response(["remote", "get-url", "--push", "--all", "origin"], raw + b"\n", mode="suffix"),
        command,
    ]}


def ssh_g(stdout=SSH_G, **extra):
    return {"responses": [response(["-G", "--", "git@github.com"], stdout, **extra)]}


def git_seq(remote=b"origin\n", vcs=None, fetch=b"https://github.com/example/project.git\n", push=None,
            verify=None, ssh_command=None, fail=None, err=b""):
    """偽の git の応答の並び。fail=(何番目, 終了値) なら、その呼出しだけ失敗する(0 から数える)。"""
    push = fetch if push is None else push
    items = [(["remote"], remote, 0)]
    items.append((["config", "--get", "remote.origin.vcs"], vcs or b"", 0 if vcs else 1))
    items.append((["remote", "get-url", "--all", "origin"], fetch, 0))
    items.append((["remote", "get-url", "--push", "--all", "origin"], push, 0))
    url = push.split(b"\n")[0]
    items.append((["config", "--type=bool", "--get-urlmatch", "http.sslverify", url], verify or b"",
                  0 if verify else 1))
    items.append((["config", "--get", "core.sshCommand"], ssh_command or b"", 0 if ssh_command else 1))
    responses = []
    for index, (args, stdout, code) in enumerate(items):
        if fail and fail[0] == index:
            stdout, code = b"", fail[1]
        responses.append(response(args, stdout, err, exit=code, mode="suffix"))
    return {"responses": responses}


def full_fakes():
    """git・ssh・gh の 3 つを全部起動する偽物(ssh の origin)。"""
    return {"git": git_ssh_origin(), "ssh": ssh_g(), "gh": gh_permission()}


def child_cases():
    cases = []

    def add(name, **extra):
        extra.setdefault("fakes", {"git": git_origin(), "gh": gh_permission()})
        cases.append(Case(f"child-{name}", "child", PREFLIGHT, **extra))

    root_bin = ROOT_MARK + b"/bin"
    noexec = {"kind": "file", "data": b"#!/bin/sh\necho x\n", "mode": 0o644}
    add("path-none", env={"PATH": None, "GIT_CEILING_DIRECTORIES": ROOT_MARK})
    add("path-empty", env={"PATH": ""})
    add("path-relative", env={"PATH": "../bin"})
    add("path-empty-element", env={"PATH": ROOT_MARK + b"/missing::" + root_bin})
    add("gh-missing", drop=("gh",))
    add("gh-missing-trace", drop=("gh",), stderr="devfull")
    # 子の起動の失敗と「停止:」の書込みの失敗が重なる件(例外の連鎖を全バイトで比べる。親だけの差し込み)。
    add("gh-missing-ptrace", drop=("gh",), pshim=STOP_PSHIM)
    add("gh-no-shebang-ptrace", drop=("gh",), bins={"x/gh": {"kind": "file", "data": b"garbage\n", "mode": 0o755}},
        env={"PATH": root_bin + b":" + ROOT_MARK + b"/x"}, pshim=STOP_PSHIM)
    add("gh-not-executable-ptrace", drop=("gh",), bins={"noexec/gh": noexec},
        env={"PATH": root_bin + b":" + ROOT_MARK + b"/noexec"}, pshim=STOP_PSHIM)
    add("git-missing-ptrace", drop=("git",), pshim=STOP_PSHIM)
    add("gh-exit-4-ptrace", fakes={"git": git_origin(), "gh": gh_permission(exit=4)}, pshim=STOP_PSHIM)
    add("git-fails-ptrace", fakes={"git": git_seq(fail=(2, 128)), "gh": gh_permission()}, pshim=STOP_PSHIM)
    add("git-non-utf8-ptrace", fakes={"git": git_seq(remote=b"orig\xffin\n"), "gh": gh_permission()},
        pshim=STOP_PSHIM)
    add("permission-fails-ptrace", fakes={"git": git_origin(), "gh": gh_permission(b'{"name": "x"}')},
        pshim=STOP_PSHIM)
    add("not-json-ptrace", fakes={"git": git_origin(), "gh": gh_permission(b"not json")}, pshim=STOP_PSHIM)
    add("git-missing", drop=("git",))
    add("ssh-missing", drop=("ssh",), fakes=full_fakes())
    add("gh-not-executable", drop=("gh",), bins={"noexec/gh": noexec}, env={"PATH": root_bin + b":" + ROOT_MARK +
                                                                           b"/noexec"})
    add("gh-no-shebang", drop=("gh",), bins={"x/gh": {"kind": "file", "data": b"garbage\n", "mode": 0o755}},
        env={"PATH": root_bin + b":" + ROOT_MARK + b"/x"})
    add("gh-enotdir-last", drop=("gh",), bins={"plain": {"kind": "file", "data": b""}},
        env={"PATH": root_bin + b":" + ROOT_MARK + b"/missing:" + ROOT_MARK + b"/plain"})
    add("gh-eacces-then-found", bins={"noexec/gh": noexec}, env={"PATH": ROOT_MARK + b"/noexec:" + root_bin})
    add("gh-directory-then-found", bins={"d/gh": {"kind": "dir"}}, env={"PATH": ROOT_MARK + b"/d:" + root_bin})
    add("gh-second-dir", drop=("gh",), bins={"b2/gh": "recorder"}, env={"PATH": root_bin + b":" + ROOT_MARK + b"/b2"})
    add("env-duplicate", rawenv=("A=1", "A=2", b"PATH=" + ROOT_MARK + b"/nothing"), fakes=full_fakes())
    add("env-leading-equals", rawenv=("=x", "=y", "=x"), fakes=full_fakes())
    add("env-no-equals", rawenv=("noequals", "also"), fakes=full_fakes())
    add("env-non-utf8", env={"X": b"\xff\xfe", b"\xfeK": b"v"}, fakes=full_fakes())
    add("env-gh-vars-present", env={"GH_PAGER": "less", "GH_PROMPT_DISABLED": "0"})
    add("env-gh-vars-duplicate", rawenv=("GH_PAGER=more", "GH_PAGER=less"))
    add("fd3", fd3=True, fakes=full_fakes())
    add("block-usr1", block=(signal.SIGUSR1,), fakes=full_fakes())
    add("block-int-term", block=(signal.SIGINT, signal.SIGTERM))
    add("ignore-sigint", signals={signal.SIGINT: "ignore"}, fakes=full_fakes())
    add("ignore-sigpipe-xfsz", signals={signal.SIGPIPE: "ignore", signal.SIGXFSZ: "ignore"})
    add("ignore-sighup", signals={signal.SIGHUP: "ignore"})
    add("ignore-sigchld-gh-fails", signals={signal.SIGCHLD: "ignore"},
        fakes={"git": git_origin(), "gh": gh_permission(exit=1)})
    add("rlimit-fsize", rlimit_fsize=1 << 20)
    # LC_ALL を外した地域設定の強制(2026-11-12 08:55 の決定)。子の環境と標準エラーを比べる。
    names = ["", "C", "POSIX", "C.UTF-8"]
    installed = installed_locale()
    if installed:
        names.append(installed)
    for variable in ("LC_CTYPE", "LANG"):
        for index, name in enumerate(names):
            for coerce in (None, "0", "warn"):
                env = {"LC_ALL": None, variable: name}
                if coerce is not None:
                    env["PYTHONCOERCECLOCALE"] = coerce
                add(f"locale-{variable}-{index}-{coerce or 'unset'}", env=env, fakes=full_fakes())
    for name in ("C", "POSIX", "C.UTF-8"):
        add(f"locale-LC_ALL-{name}-warn", env={"LC_ALL": name, "PYTHONCOERCECLOCALE": "warn"}, fakes=full_fakes())
    if not_installed("xx_YY.UTF-8"):
        add("locale-not-installed", env={"LC_ALL": None, "LC_CTYPE": "xx_YY.UTF-8"}, fakes=full_fakes(),
            record_only="入っていない地域設定の名前(旧版だけが書き換える。08:55 の決定)")
    return cases


def origin_cases():
    cases = []

    def add(name, git, argv=PREFLIGHT, **extra):
        fakes = {"git": git, "gh": gh_permission()}
        fakes.update(extra.pop("fakes", {}))
        cases.append(Case(f"origin-{name}", "origin", argv, fakes=fakes, **extra))

    https = b"https://github.com/example/project.git\n"
    add("ok", git_seq())
    add("no-origin", git_seq(remote=b"upstream\n"))
    add("origin-prefix", git_seq(remote=b"origin2\norigin-x\n"))
    add("vcs", git_seq(vcs=b"hg\n"))
    add("vcs-blank", git_seq(vcs=b"  \n"))
    add("two-fetch", git_seq(fetch=https + https))
    add("two-push", git_seq(push=https + https))
    add("blank-lines", git_seq(remote=b"\n\norigin\n\n", fetch=b"\n" + https + b"\n"))
    add("crlf", git_seq(remote=b"origin\r\n", fetch=https.rstrip(b"\n") + b"\r\n"))
    add("cr-only", git_seq(remote=b"origin\r", fetch=https.rstrip(b"\n") + b"\r"))
    add("line-separators", git_seq(remote="x origin\x0b".encode()))
    add("fetch-push-differ", git_seq(push=b"https://github.com/example/other.git\n"))
    add("fetch-push-case", git_seq(push=b"https://GitHub.com/EXAMPLE/Project\n"))
    add("other-host-case", git_seq(fetch=b"https://example.com/A/b.git\n", push=b"https://example.com/a/b.git\n"))
    add("other-host", git_seq(fetch=b"https://example.com/a/b.git\n"))
    add("upper-host", git_seq(fetch=b"https://GITHUB.COM/Example/Project.git\n"))
    add("userinfo", git_seq(fetch=b"https://token@github.com/example/project.git\n"))
    add("two-at", git_seq(fetch=b"https://a@b@github.com/example/project.git\n"))
    add("trailing-slash", git_seq(fetch=b"https://github.com/example/project/\n"))
    add("two-trailing-slashes", git_seq(fetch=b"https://github.com/example/project//\n"))
    add("port", git_seq(fetch=b"https://github.com:443/example/project.git\n"))
    add("repo-dot-git", git_seq(fetch=b"https://github.com/example/.git\n"))
    add("repo-dotdot", git_seq(fetch=b"https://github.com/example/...git\n"))
    add("file-url", git_seq(fetch=b"file:///srv/project.git\n"))
    add("unreadable-same", git_seq(fetch=b"not a url\n"))
    add("unreadable-differ", git_seq(fetch=b"not a url\n", push=b"other\n"))
    add("non-ascii-owner", git_seq(fetch="https://github.com/例/project.git\n".encode()))
    add("tls-env", git_seq(), env={"GIT_SSL_NO_VERIFY": "1"})
    add("tls-env-empty", git_seq(), env={"GIT_SSL_NO_VERIFY": ""})
    add("tls-config-false", git_seq(verify=b"false\n"))
    add("tls-config-true", git_seq(verify=b"true\n"))
    add("tls-config-spaces", git_seq(verify=b"  false \n"))
    add("tls-config-fails", git_seq(fail=(4, 2)))
    add("nul-user", git_origin("https://us\0er@github.com/example/project.git"))
    add("nul-user-no-verify", git_origin("https://us\0er@github.com/example/project.git"),
        env={"GIT_SSL_NO_VERIFY": ""})
    add("nul-user-trace", git_origin("https://us\0er@github.com/example/project.git"), shim=STOP_SHIM)
    for index in range(4):
        add(f"git-fails-{index}", git_seq(fail=(index, 128)))
        add(f"git-fails-{index}-trace", git_seq(fail=(index, 128)), shim=STOP_SHIM)
    add("vcs-config-fails-2", git_seq(fail=(1, 2)))
    add("git-killed", {"responses": [response(["remote"], b"origin\n", mode="suffix", signal=signal.SIGKILL)]})
    add("git-stdout-non-utf8", git_seq(remote=b"orig\xffin\n"))
    add("git-stdout-non-utf8-trace", git_seq(remote=b"orig\xffin\n"), shim=STOP_SHIM)
    add("git-stdout-non-utf8-fails", {"responses": [response(["remote"], b"orig\xffin\n", exit=1, mode="suffix")]})
    add("git-stderr-non-utf8-ok", git_seq(err=b"\xfe\n"))
    add("git-stderr-non-utf8-fails", git_seq(fail=(0, 1), err=b"\xfe\n"))
    add("git-stderr-non-utf8-trace", git_seq(err=b"\xfe\n"), shim=STOP_SHIM)
    add("git-truncated-utf8", git_seq(remote=b"origin\n\xe3\x81"))
    add("git-surrogate-bytes", git_seq(remote=b"origin\n\xed\xa0\x80\n"))
    add("dir-file", git_seq(), argv=["preflight", "--dir", "f.txt"], files={"f.txt": b"x"})
    add("dir-missing", git_seq(), argv=["preflight", "--dir", "missing/x"])
    add("dir-eacces", git_seq(), argv=["preflight", "--dir", "locked/x"],
        files={"locked/x": {"kind": "dir"}, "locked": {"kind": "dir", "mode": 0}})
    add("dir-eacces-trace", git_seq(), argv=["preflight", "--dir", "locked//./x/"],
        files={"locked/x": {"kind": "dir"}, "locked": {"kind": "dir", "mode": 0}}, shim=STOP_SHIM)
    add("dir-loop", git_seq(), argv=["preflight", "--dir", "loop"], files={"loop": {"kind": "symlink",
                                                                                     "target": "loop"}})
    add("dir-too-long", git_seq(), argv=["preflight", "--dir", "a" * 300])
    add("dir-symlink", git_seq(), argv=["preflight", "--dir", "link/"], files={"real/x": b"",
                                                                             "link": {"kind": "symlink",
                                                                                      "target": "real"}})
    add("dir-empty", git_seq(), argv=["preflight", "--dir", ""])
    add("dir-relative", git_seq(), argv=["preflight", "--dir", "sub/../sub"], files={"sub/x": b""})
    add("dir-double-slash", git_seq(), argv=["preflight", "--dir", "//"])
    add("dir-non-utf8", git_seq(), argv=["preflight", "--dir", b"d\xff"], files={b"d\xff/x": b""})
    add("dir-list", git_seq(), argv=["preflight", "--dir=--"])
    add("dir-not-dir-trace", git_seq(), argv=["preflight", "--dir", "missing"], shim=STOP_SHIM)
    add("not-unique-trace", git_seq(remote=b"upstream\n"), shim=STOP_SHIM)
    # ssh の URL(scp の形と ssh:// の形)と `ssh -G` の設定。
    add("ssh-ok", git_ssh_origin(), fakes={"ssh": ssh_g()})
    add("ssh-url-form", git_ssh_origin("ssh://git@github.com/example/project.git"), fakes={"ssh": ssh_g()})
    add("ssh-url-no-user", git_ssh_origin("ssh://github.com/example/project"), fakes={"ssh": ssh_g()})
    add("ssh-other-user", git_ssh_origin("me@github.com:example/project.git"), fakes={"ssh": ssh_g()})
    add("ssh-other-host", git_ssh_origin("git@example.com:example/project.git"), fakes={"ssh": ssh_g()})
    add("ssh-upper-host", git_ssh_origin("git@GitHub.com:example/project.git"), fakes={"ssh": ssh_g()})
    add("ssh-colon-user", git_ssh_origin("ssh://g:it@github.com/example/project.git"), fakes={"ssh": ssh_g()})
    add("scp-trailing-slash", git_ssh_origin("git@github.com:example/project/"), fakes={"ssh": ssh_g()})
    add("ssh-command-env", git_ssh_origin(), env={"GIT_SSH_COMMAND": "ssh -v"}, fakes={"ssh": ssh_g()})
    add("ssh-command-env-empty", git_ssh_origin(), env={"GIT_SSH_COMMAND": "", "GIT_SSH": ""},
        fakes={"ssh": ssh_g()})
    add("ssh-env", git_ssh_origin(), env={"GIT_SSH": "/usr/bin/ssh"}, fakes={"ssh": ssh_g()})
    add("ssh-command-config", git_ssh_origin(ssh_command=b"ssh -i key\n"), fakes={"ssh": ssh_g()})
    add("ssh-command-config-blank", git_ssh_origin(ssh_command=b" \n"), fakes={"ssh": ssh_g()})
    add("ssh-command-config-fails", {"responses": git_ssh_origin()["responses"][:4] + [
        response(["config", "--get", "core.sshCommand"], exit=3, mode="suffix")]}, fakes={"ssh": ssh_g()})
    settings = {
        "missing-port": SSH_G.replace(b"port 22\n", b""),
        "empty-port": SSH_G.replace(b"port 22\n", b"port\n"),
        "duplicate": SSH_G + b"hostname github.com\n",
        "duplicate-alias": SSH_G + b"hostkeyalias github.com\nhostkeyalias github.com\n",
        "port-2222": SSH_G.replace(b"port 22", b"port 2222"),
        "hostname-other": SSH_G.replace(b"hostname github.com", b"hostname gh.example"),
        "upper-keys": SSH_G.upper().replace(b"GITHUB.COM", b"github.com").replace(b"ASK", b"ask")
        .replace(b"NO\n", b"no\n").replace(b"~/.SSH/KNOWN_HOSTS", b"~/.ssh/known_hosts"),
        "kelvin-key": SSH_G.replace(b"stricthostkeychecking", "stricthostKeychecking".encode()),
        "strict-no": SSH_G.replace(b"stricthostkeychecking ask", b"stricthostkeychecking no"),
        "strict-yes-upper": SSH_G.replace(b"stricthostkeychecking ask", b"stricthostkeychecking YES"),
        "strict-accept-new": SSH_G.replace(b"stricthostkeychecking ask", b"stricthostkeychecking accept-new"),
        "accept-new-dev-null": SSH_G.replace(b"stricthostkeychecking ask", b"stricthostkeychecking accept-new")
        .replace(b"~/.ssh/known_hosts ~/.ssh/known_hosts2", b"/dev/null"),
        "accept-new-dev-null-dots": SSH_G.replace(b"stricthostkeychecking ask", b"stricthostkeychecking accept-new")
        .replace(b"~/.ssh/known_hosts ~/.ssh/known_hosts2", b"//dev/./x/../null x"),
        "accept-new-relative-null": SSH_G.replace(b"stricthostkeychecking ask", b"stricthostkeychecking accept-new")
        .replace(b"~/.ssh/known_hosts ~/.ssh/known_hosts2", b"dev/null"),
        "known-none": SSH_G.replace(b"~/.ssh/known_hosts ~/.ssh/known_hosts2", b"NONE"),
        "known-none-more": SSH_G.replace(b"~/.ssh/known_hosts ~/.ssh/known_hosts2", b"none ~/.ssh/x"),
        "alias-other": SSH_G + b"hostkeyalias other\n",
        "alias-empty": SSH_G + b"hostkeyalias\n",
        "alias-github": SSH_G + b"hostkeyalias github.com\n",
        "local-yes": SSH_G.replace(b"nohostauthenticationforlocalhost no", b"nohostauthenticationforlocalhost yes"),
        "local-false": SSH_G.replace(b"nohostauthenticationforlocalhost no",
                                     b"nohostauthenticationforlocalhost FALSE"),
        "tabs-and-spaces": SSH_G.replace(b"port 22", b"  port\t \t22  ").replace(b"\n", b"\r\n"),
        "unicode-space": SSH_G.replace(b"port 22", "port　22".encode()),
        "empty": b"",
        "non-utf8-stdout": SSH_G + b"\xff\n",
    }
    for name, stdout in settings.items():
        add(f"ssh-g-{name}", git_ssh_origin(), fakes={"ssh": ssh_g(stdout)})
    add("ssh-g-non-utf8-stderr", git_ssh_origin(), fakes={"ssh": ssh_g(stderr=b"\xff")})
    add("ssh-g-fails", git_ssh_origin(), fakes={"ssh": ssh_g(exit=255)})
    add("ssh-g-killed", git_ssh_origin(), fakes={"ssh": ssh_g(signal=signal.SIGTERM)})
    add("ssh-g-not-executable", git_ssh_origin(), drop=("ssh",),
        bins={"noexec/ssh": {"kind": "file", "data": b"x", "mode": 0o644}},
        env={"PATH": ROOT_MARK + b"/bin:" + ROOT_MARK + b"/noexec"})
    return cases


def preflight_cases():
    cases = []

    def add(name, body=GH_PERMISSION, git=None, **extra):
        gh = extra.pop("gh", None) or gh_permission(body)
        cases.append(Case(f"preflight-{name}", "preflight", PREFLIGHT, fakes={"git": git or git_origin(), "gh": gh},
                          **extra))

    def obj(name='"project"', private="true", permission='"ADMIN"', extra=""):
        return f'{{"name": {name}, "isPrivate": {private}, "viewerPermission": {permission}{extra}}}'.encode()

    add("ok")
    add("ok-stdout-fails", stdout="devfull")
    add("name-upper", obj('"PROJECT"'))
    add("name-other", obj('"other"'))
    add("name-kelvin", obj('"KIT"'), git=git_origin("https://github.com/example/kit.git"))
    add("name-dotted-i", obj('"İT"'), git=git_origin("https://github.com/example/it.git"))
    add("name-missing", b'{"isPrivate": true, "viewerPermission": "ADMIN"}')
    add("name-number", obj("1"))
    add("name-null", obj("null"))
    for value in ("false", "1", "0", '"true"', "null", "1.0"):
        add(f"private-{value.strip(chr(34))}", obj(private=value))
    add("private-missing", b'{"name": "project", "viewerPermission": "ADMIN"}')
    for value in ("WRITE", "MAINTAIN", "ADMIN", "READ", "TRIAGE", "admin", "", "ADMIN "):
        add(f"permission-{value.strip() or 'empty'}{'-space' if value.endswith(' ') else ''}",
            obj(permission=f'"{value}"'))
    add("permission-missing", b'{"name": "project", "isPrivate": true}')
    add("permission-list", obj(permission='["ADMIN"]'))
    add("permission-error-trace", obj(permission='"READ"'), shim=STOP_SHIM)
    add("duplicate-keys", b'{"name": "x", "name": "project", "isPrivate": 1, "isPrivate": false, '
                          b'"viewerPermission": "WRITE"}')
    add("nan-extra", obj(extra=', "x": NaN, "y": -Infinity'))
    add("nan-name", obj("NaN"))
    add("bom", b"\xef\xbb\xbf" + obj())
    add("bom-trace", b"\xef\xbb\xbf" + obj(), shim=STOP_SHIM)
    add("int-4301", obj(extra=', "n": ' + "1" * 4301))
    add("int-4300", obj(extra=', "n": ' + "1" * 4300))
    add("int-limit-env", obj(extra=', "n": ' + "1" * 700), env={"PYTHONINTMAXSTRDIGITS": "640"})
    add("not-object", b"[1]")
    add("not-object-trace", b'"x"', shim=STOP_SHIM)
    add("empty", b"")
    add("non-utf8", b'{"name": "\xff"}')
    add("non-utf8-trace", b'{"name": "\xff"}', shim=STOP_SHIM)
    add("trailing-data", obj() + b" x")
    add("whitespace", b" \n\t" + obj() + b"\n ")
    add("escapes", obj('"pro\\u006aect"', extra=', "s": "\\ud800\\udc00\\ud800"'))
    add("large", obj(extra=', "pad": "' + "x" * 200000 + '"'))
    add("gh-exit-1", gh=gh_permission(exit=1))
    add("gh-exit-4", gh=gh_permission(exit=4))
    add("gh-exit-255", gh=gh_permission(exit=255))
    add("gh-exit-1-trace", gh=gh_permission(exit=1), shim=STOP_SHIM)
    add("gh-killed", gh=gh_permission(signal=signal.SIGKILL))
    add("gh-terminated", gh=gh_permission(signal=signal.SIGTERM))
    add("gh-stderr-only", gh=gh_permission(b"", stderr=b"secret\n", exit=1))
    add("gh-stdout-and-stderr", gh=gh_permission(stderr=b"warning\n"))
    add("gh-upper-host-repo", git=git_origin("https://GitHub.com/Example/Project.git"))
    return cases


def timeout_cases():
    cases = []

    def add(name, limits="1.5,0.8", **extra):
        reaches = "end" if name == "both-quick" else name.split("-")[0] if name.split("-")[0] in ("gh", "ssh") else None
        cases.append(Case(f"timeout-{name}", "timeout", PREFLIGHT, limits=limits, reaches=reaches, **extra))

    add("gh-sleep", fakes={"git": git_origin(), "gh": gh_permission(sleep=5)})
    add("gh-sleep-trace", fakes={"git": git_origin(), "gh": gh_permission(sleep=5)}, shim=STOP_SHIM)
    add("gh-sleep-integer-trace", limits="2,1", fakes={"git": git_origin(), "gh": gh_permission(sleep=5)},
        shim=STOP_SHIM)
    add("gh-sleep-zero-fraction-trace", limits="1.000,1", fakes={"git": git_origin(), "gh": gh_permission(sleep=5)},
        shim=STOP_SHIM)
    add("gh-hold", fakes={"git": git_origin(), "gh": gh_permission(hold=3)})
    add("gh-close", fakes={"git": git_origin(), "gh": gh_permission(b"", close=3)})
    add("ssh-sleep", fakes={"git": git_ssh_origin(), "ssh": ssh_g(sleep=4), "gh": gh_permission()})
    add("ssh-hold", fakes={"git": git_ssh_origin(), "ssh": ssh_g(hold=3), "gh": gh_permission()})
    add("ssh-close", fakes={"git": git_ssh_origin(), "ssh": ssh_g(b"", close=3), "gh": gh_permission()})
    add("both-quick", fakes=full_fakes())
    add("accept-just-inside", limits="59.999,9.999", fakes=full_fakes())
    return cases


def timeout_real_cases():
    """実時間の上限(R4J_TEST_LIMITS を渡さない)。所要時間が上限以上・上限+20 秒以下。

    1 回の起動の上限は設計の Task 1.3 の値: gh の件は 90 秒(60 秒の時間切れ+余裕)、ssh -G の件は 40 秒
    (1 件の上限は 2 回の和+準備の 10 秒。gh の件は 190 秒)。"""
    return [
        Case("timeout-real-gh", "timeout-real", PREFLIGHT, timeout=90, duration=(60, 80),
             fakes={"git": git_origin(), "gh": gh_permission(sleep=75)}),
        Case("timeout-real-ssh", "timeout-real", PREFLIGHT, timeout=40, duration=(10, 30),
             fakes={"git": git_ssh_origin(), "ssh": ssh_g(sleep=25), "gh": gh_permission()}),
    ]


def timeout_limits_cases():
    """検査の入口の R4J_TEST_LIMITS の拒否(旧版と比べない固定期待)。"""
    values = {"zero": "0,5", "zero-fraction": "0.000,5", "twenty-digits": "12345678901234567890,5",
              "leading-zero": "007,5", "gh-default": "60,5", "ssh-default": "5,10"}
    return [Case(f"timeout-limits-{name}", "timeout-limits", PREFLIGHT, limits=value, fakes=full_fakes())
            for name, value in values.items()]


def sigint_cases():
    cases = []

    def add(name, fakes, number=signal.SIGINT, at="gh", **extra):
        if number == signal.SIGINT and not extra.get("signals"):
            extra.setdefault("compare", "sigint")
        cases.append(Case(f"sigint-{name}", "sigint", PREFLIGHT, fakes=fakes, signal_at=(at, number), **extra))

    # 子の長さ: quick は、信号を送った印ができるまで待ってすぐ終わる(0.25 秒の待ちの間に終わる。印は信号の後に
    # しかできないので、信号の前には終わらない。上限は 20 秒)。long は 5 秒眠る(0.25 秒を越えて動き、SIGKILL で止まる)。
    quick, long = {"until": 20}, {"sleep": 5}

    def git_sleep(**wait):
        responses = git_origin()["responses"]
        return {"responses": [response(["remote"], b"origin\n", mode="suffix", **wait)] + responses[1:]}

    def ssh_fakes(**wait):
        return {"git": git_ssh_origin(), "ssh": ssh_g(**wait), "gh": gh_permission()}

    for label, wait in (("quick", quick), ("long", long)):
        add(f"gh-{label}", {"git": git_origin(), "gh": gh_permission(**wait)})
        add(f"git-{label}", {"git": git_sleep(**wait), "gh": gh_permission()}, at="git")
        add(f"ssh-{label}", ssh_fakes(**wait), at="ssh")
    add("gh-hold", {"git": git_origin(), "gh": gh_permission(hold=3)})
    add("ignored", {"git": git_origin(), "gh": gh_permission(**quick)}, signals={signal.SIGINT: "ignore"})
    for at, fakes in (("gh", {"git": git_origin(), "gh": gh_permission(sleep=30)}),
                      ("git", {"git": git_sleep(sleep=30), "gh": gh_permission()}), ("ssh", ssh_fakes(sleep=30))):
        add(f"sigterm-{at}", fakes, number=signal.SIGTERM, at=at, leftover_ok=True)
    return cases


# ---------------------------------------------------------------- 群: 単位 4(snapshot)

SNAP_TITLE = "設計"
SNAP_TIME = "2026-01-02T03:04:05Z"
SNAP_ARGV = ["snapshot", "--dir", ".", "--issue", "320", "--out", "o.json", "--body-out", "b.md"]
EXEC_ARGV = SNAP_ARGV + ["--for-execution"]


def gql_page(number=320, title=SNAP_TITLE, body=CHECK_BODY, author="operator", editor="operator", last=SNAP_TIME,
             nodes=None, has_next=False, cursor=None, issue_extra=None, top_extra=None):
    """graphql の 1 ページ(:30-40 の形)。author・editor は名前の字か、そのまま入れる値(辞書・None など)。"""
    actor = lambda value: {"login": value} if isinstance(value, str) else value  # noqa: E731
    nodes = [{"editor": {"login": "operator"}, "editedAt": SNAP_TIME}] if nodes is None else nodes
    issue = {"number": number, "title": title, "body": body, "author": actor(author), "editor": actor(editor),
             "lastEditedAt": last,
             "userContentEdits": {"nodes": nodes, "pageInfo": {"hasNextPage": has_next, "endCursor": cursor}}}
    issue.update(issue_extra or {})
    value = {"data": {"repository": {"issue": issue}}}
    value.update(top_extra or {})
    return value


def as_json(value):
    """偽の gh の標準出力(バイト列はそのまま。ほかは ASCII だけの JSON。単独の surrogate も \\uXXXX で書ける)。"""
    return value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=True).encode("ascii")


def snap_fakes(view=None, user=None, pages=None, git=None, view_exit=0):
    """snapshot の偽物(issue view・api user・graphql のページを順に 1 回ずつ)。"""
    view = {"number": 320, "title": SNAP_TITLE, "body": CHECK_BODY, "author": {"login": "operator"}} \
        if view is None else view
    user = {"login": "operator"} if user is None else user
    pages = [gql_page()] if pages is None else pages
    responses = [response(["issue", "view"], as_json(view), mode="prefix", exit=view_exit),
                 response(["api", "user"], as_json(user), mode="prefix")]
    responses += [response(["api", "graphql"], as_json(page), mode="prefix", once=True) for page in pages]
    return {"git": git or git_origin(), "gh": {"responses": responses}}


def snapshot_cases():
    cases = []

    def add(name, argv=SNAP_ARGV, **extra):
        extra.setdefault("fakes", snap_fakes())
        cases.append(Case(f"snapshot-{name}", "snapshot", argv, **extra))

    def argv(out="o.json", body_out="b.md", *more):
        return ["snapshot", "--dir", ".", "--issue", "320", "--out", out, "--body-out", body_out, *more]

    view = lambda **change: {**{"number": 320, "title": SNAP_TITLE, "body": CHECK_BODY,  # noqa: E731
                                "author": {"login": "operator"}}, **change}
    # 完了条件 3 の件(旧版と全バイトで比べたうえで、check_basic が両方の出力の項目を個別に確かめる)。
    add("basic")
    add("ok-2to1", stderr="stdout")
    add("ok-stdout-devfull", stdout="devfull")
    add("ok-stdout-trace", shim=f"fd=1,nth=1,action=fail,errno={EIO}")
    long_title = "長" * 5000
    add("long-title", fakes=snap_fakes(view=view(title=long_title), pages=[gql_page(title=long_title)]))
    for label, body in (("empty", ""), ("crlf", "a\r\nb\r\n"), ("breaks", "a\x0bb\x0cc\x1cd\x1de\x1ef\x85g h i"),
                        ("cr", "a\rb"), ("no-newline", "x"), ("bom", "﻿# 設計\n"), ("nul", "a\x00b\n")):
        add(f"body-{label}", fakes=snap_fakes(view=view(body=body), pages=[gql_page(body=body)]))
    add("title-non-ascii", fakes=snap_fakes(view=view(title="題　名\U0001f600"), pages=[gql_page(title="題　名\U0001f600")]))
    for label, text in (("d800", "\ud800"), ("dcff", "\udcff"), ("pair-split", "\ud83d")):
        add(f"title-surrogate-{label}", fakes=snap_fakes(view=view(title=text), pages=[gql_page(title=text)]))
        add(f"body-surrogate-{label}", fakes=snap_fakes(view=view(body=text), pages=[gql_page(body=text)]))
    add("title-surrogate-trace", fakes=snap_fakes(view=view(title="a\ud800b"), pages=[gql_page(title="a\ud800b")]),
        shim=STOP_SHIM)
    # 出力先
    add("out-exists", files={"o.json": b"x"})
    add("body-out-exists", files={"b.md": b"x"})
    add("out-broken-link", files={"o.json": {"kind": "symlink", "target": "missing"}})
    add("out-dir", files={"o.json": {"kind": "dir"}})
    add("out-parent-missing", argv=argv("missing/o.json"))
    add("body-out-parent-missing", argv=argv("o.json", "missing/b.md"))
    add("out-parent-file", argv=argv("f/o.json"), files={"f": b"x"})
    # EACCES の件は、root 以外でだけ意味がある(root は権限 0 のフォルダも読める)。check_environment が root を拒む。
    add("out-eacces", argv=argv("locked/x/o.json"), files={"locked/x": {"kind": "dir"},
                                                         "locked": {"kind": "dir", "mode": 0}})
    add("out-eacces-trace", argv=argv("locked/x/o.json"), files={"locked/x": {"kind": "dir"},
                                                               "locked": {"kind": "dir", "mode": 0}}, shim=STOP_SHIM)
    add("body-out-eacces", argv=argv("o.json", "locked/x/b.md"), files={"locked/x": {"kind": "dir"},
                                                                      "locked": {"kind": "dir", "mode": 0}})
    add("out-parent-loop", argv=argv("loop/o.json"), files={"loop": {"kind": "symlink", "target": "loop"}})
    add("same-relative-dot", argv=argv("o.json", "./o.json"))
    add("same-double-slash", argv=argv(".//o.json", "o.json"))
    add("same-absolute", argv=argv("o.json", ROOT_MARK + b"/work/o.json"))
    add("same-absolute-slashes", argv=argv(ROOT_MARK + b"/work//./o.json", "o.json"))
    add("same-dotdot-differs", argv=argv("sub/../o.json", "o.json"), files={"sub/x": b""})
    # 先頭がちょうど 2 つの / は、POSIX の PurePath で別の根(//)として残るので、/ で始まる同じ場所とは等しくない
    # (同じファイルなので、2 つ目の保存が O_EXCL で止まる)。3 つ以上は / と同じ根。
    add("same-double-slash-root", argv=argv(b"/" + ROOT_MARK + b"/work/o.json", "o.json"))
    add("same-triple-slash-root", argv=argv(b"//" + ROOT_MARK + b"/work/o.json", "o.json"))
    add("same-trace", argv=argv("o.json", "./o.json"), shim=STOP_SHIM)
    add("out-empty", argv=argv("", "b.md"))
    add("body-out-empty", argv=argv("o.json", ""))
    add("out-list", argv=["snapshot", "--dir", ".", "--issue", "320", "--out=--", "--body-out", "b.md"])
    add("body-out-list", argv=["snapshot", "--dir", ".", "--issue", "320", "--out", "o.json", "--body-out=--"])
    add("cwd-removed", rmdir_cwd=True)
    add("cwd-removed-trace", rmdir_cwd=True, shim=STOP_SHIM)
    add("absolute-paths", argv=argv(ROOT_MARK + b"/work/o.json", ROOT_MARK + b"/work/b.md"))
    add("non-utf8-out", argv=argv(b"o\xff.json"))
    # --issue=-- は [](型の変換をしない)。旧版は gh issue view [] を起動し、番号の確かめ(:149)で止まる。
    list_argv = ["snapshot", "--dir", ".", "--issue=--", "--out", "o.json", "--body-out", "b.md"]
    add("issue-list", argv=list_argv)
    add("dir-list", argv=["snapshot", "--dir=--", "--issue", "320", "--out", "o.json", "--body-out", "b.md"])
    add("issue-list-for-execution", argv=list_argv + ["--for-execution"])
    add("issue-list-not-json", argv=list_argv, fakes=snap_fakes(view=b"x"))
    add("issue-list-no-number", argv=list_argv, fakes=snap_fakes(view={"title": SNAP_TITLE, "body": CHECK_BODY}))
    add("issue-list-trace", argv=list_argv, shim=STOP_SHIM)
    add("issue-list-for-execution-trace", argv=list_argv + ["--for-execution"], shim=STOP_SHIM)
    add("pair-approve", argv=argv("o.json", "b.md", "--approve-body-sha256", "0" * 64))
    add("pair-approve-list", argv=argv("o.json", "b.md", "--approve-body-sha256=--"))
    add("pair-since", argv=argv("o.json", "b.md", "--edits-since", SNAP_TIME))
    add("pair-both-trace", argv=argv("o.json", "b.md", "--edits-since", "x", "--approve-body-sha256", "y"),
        shim=STOP_SHIM)
    # issue view の応答
    for label, change in (("number-missing", {"number": None}), ("number-text", {"number": "320"}),
                          ("number-bool", {"number": True}), ("number-float", {"number": 320.0}),
                          ("number-other", {"number": 321}), ("title-missing", {"title": None}),
                          ("title-number", {"title": 1}), ("body-missing", {"body": None}), ("body-list", {"body": []}),
                          ("author-missing", {"author": None}), ("author-text", {"author": "operator"}),
                          ("author-bad-login", {"author": {"login": "a b"}}),
                          ("author-is-bot-text", {"author": {"login": "operator", "is_bot": "true"}}),
                          ("author-is-bot-int", {"author": {"login": "operator", "is_bot": 1}}),
                          ("author-is-bot-false", {"author": {"login": "operator", "is_bot": False}}),
                          ("author-app-not-bot", {"author": {"login": "app/bot", "is_bot": False}})):
        value = view(**change)
        for key in [key for key, item in change.items() if item is None]:
            del value[key]
        add(f"view-{label}", fakes=snap_fakes(view=value))
    add("view-bot", fakes=snap_fakes(view=view(author={"login": "app/bot", "is_bot": True}),
                                     pages=[gql_page(author="bot")]))
    add("view-bot-mismatch", fakes=snap_fakes(view=view(author={"login": "app/bot", "is_bot": True}),
                                              pages=[gql_page(author="app/bot")]))
    add("view-not-object", fakes=snap_fakes(view=[1]))
    add("view-not-json", fakes=snap_fakes(view=b"x"))
    add("view-not-json-trace", fakes=snap_fakes(view=b"x"), shim=STOP_SHIM)
    add("view-gh-fails", fakes=snap_fakes(view_exit=1))
    add("view-gh-fails-trace", fakes=snap_fakes(view_exit=4), shim=STOP_SHIM)
    for label, user in (("missing", {}), ("empty", {"login": ""}), ("bad", {"login": "x y"}), ("list", []),
                        ("bot-name", {"login": "x[bot]"})):
        add(f"user-{label}", fakes=snap_fakes(user=user))
    add("user-error-trace", fakes=snap_fakes(user={}), shim=STOP_SHIM)
    # 書込みの失敗(控えと本文)
    add("save-rlimit-50", rlimit_fsize=50)
    add("save-rlimit-0", rlimit_fsize=0)
    big = "大" * 3000
    add("save-big-body-rlimit", rlimit_fsize=5000, fakes=snap_fakes(view=view(body=big), pages=[gql_page(body=big)]))
    add("save-big-body-rlimit-small", rlimit_fsize=6000,
        fakes=snap_fakes(view=view(body=big), pages=[gql_page(body=big)]))
    add("save-big-ok", fakes=snap_fakes(view=view(body=big), pages=[gql_page(body=big)]))
    head = hexs('{"version"')
    add("save-snapshot-enospc", shim=f"fd=3,prefix={head},action=fail,errno=28")
    add("save-snapshot-cut", shim=f"fd=3,prefix={head},action=cut,bytes=10,errno=5")
    add("save-body-eio", shim=f"fd=3,prefix={hexs('# 設計')},action=fail,errno={EIO}")
    add("save-big-body-cut", shim=f"fd=3,prefix={hexs('大大')},action=cut,bytes=4097,errno=28",
        fakes=snap_fakes(view=view(body=big), pages=[gql_page(body=big)]))
    return cases


def history_cases():
    cases = []

    def add(name, pages, **extra):
        cases.append(Case(f"history-{name}", "history", SNAP_ARGV, fakes=snap_fakes(pages=pages), **extra))

    def edited(**change):
        page = gql_page()
        page["data"]["repository"]["issue"].update(change)
        return page

    def drop(*keys):
        page = gql_page()
        issue = page["data"]["repository"]["issue"]
        for key in keys:
            del issue[key]
        return page

    add("data-missing", [{"x": 1}])
    add("data-missing-trace", [{"x": 1}], shim=STOP_SHIM)
    add("data-list", [{"data": []}])
    add("data-text", [{"data": "x"}])
    add("data-null", [{"data": None}])
    add("data-int", [{"data": 1}])
    add("data-float", [{"data": 1.5}])
    add("data-bool", [{"data": True}])
    add("repository-null", [{"data": {"repository": None}}])
    add("issue-missing", [{"data": {"repository": {}}}])
    add("issue-text", [{"data": {"repository": {"issue": "x"}}}])
    for label, value in (("list", [{"message": "x"}]), ("empty-list", []), ("empty-text", ""), ("zero", 0),
                         ("zero-float", 0.0), ("nan", float("nan")), ("dict", {}), ("false", False), ("null", None)):
        add(f"errors-{label}", [gql_page(top_extra={"errors": value})])
    for label, change in (("number", {"number": 321}), ("number-text", {"number": "320"}),
                          ("number-float", {"number": 320.0}), ("title", {"title": "x"}), ("body", {"body": "x"}),
                          ("author", {"author": {"login": "other"}}), ("author-null", {"author": None}),
                          ("author-app", {"author": {"login": "app/operator"}}),
                          ("editor-bad", {"editor": {"login": "a b"}}), ("editor-text", {"editor": "operator"})):
        add(f"mismatch-{label}", [edited(**change)])
    add("mismatch-trace", [edited(title="x")], shim=STOP_SHIM)
    for key in ("number", "lastEditedAt", "editor", "userContentEdits", "author"):
        add(f"missing-{key}", [drop(key)])
    add("missing-editor-trace", [drop("editor")], shim=STOP_SHIM)
    add("unedited", [gql_page(editor=None, last=None, nodes=[])])
    add("unedited-with-edits", [gql_page(editor=None, last=None)])
    add("editor-null-with-time", [gql_page(editor=None)])
    add("editor-with-null-time", [gql_page(last=None)])
    add("history-list", [edited(userContentEdits=[])])
    add("nodes-missing", [edited(userContentEdits={"pageInfo": {"hasNextPage": False}})])
    add("nodes-text", [edited(userContentEdits={"nodes": "x", "pageInfo": {"hasNextPage": False}})])
    add("nodes-text-no-page", [edited(userContentEdits={"nodes": "x"})])
    add("page-missing", [edited(userContentEdits={"nodes": []})])
    add("page-null", [edited(userContentEdits={"nodes": [], "pageInfo": None})])
    add("has-next-text", [edited(userContentEdits={"nodes": [], "pageInfo": {"hasNextPage": "true"}})])
    add("has-next-missing", [edited(userContentEdits={"nodes": [], "pageInfo": {}})])
    for label, nodes in (("editor-missing", [{"editedAt": SNAP_TIME}]), ("editor-null", [{"editor": None,
                                                                                          "editedAt": SNAP_TIME}]),
                         ("list", [[1]]), ("text", ["x"]), ("null", [None]), ("time-missing", [{"editor": {"login": "operator"}}]),
                         ("editor-bad-and-time-missing", [{"editor": {"login": "a b"}}])):
        add(f"node-{label}", [gql_page(nodes=nodes)])
    add("node-trace", [gql_page(nodes=[[1]])], shim=STOP_SHIM)
    # 2 ページ
    first = lambda cursor="c1", **extra: gql_page(has_next=True, cursor=cursor, **extra)  # noqa: E731
    add("two-pages", [first(), gql_page(nodes=[{"editor": {"login": "other"}, "editedAt": "2026-01-01T00:00:00Z"}])])
    add("three-pages", [first("c1"), first("c2"), gql_page()])
    add("cursor-duplicate", [first("c1"), first("c1"), gql_page()])
    add("cursor-empty", [first("")])
    add("cursor-null", [first(None)])
    add("cursor-number", [first(5)])
    add("cursor-missing", [edited(userContentEdits={"nodes": [{"editor": {"login": "operator"}, "editedAt": SNAP_TIME}],
                                                    "pageInfo": {"hasNextPage": True}})])
    add("next-without-nodes", [gql_page(has_next=True, cursor="c1", nodes=[])])
    add("page-absent", [first()])
    add("changed-editor", [first(), gql_page(editor="other")])
    add("changed-time", [first(), gql_page(last="2026-01-02T03:04:06Z")])
    add("changed-title", [first(), gql_page(title="x")])
    add("changed-errors", [first(), gql_page(top_extra={"errors": [1]})])
    add("changed-trace", [first(), gql_page(editor="other")], shim=STOP_SHIM)
    for label, cursor in (("d800", "\ud800"), ("dcff", "\udcff"), ("nul", "a\x00b"), ("d800-nul", "\ud800\x00"),
                          ("nul-d800", "\x00\ud800"), ("pair", "😀"), ("non-ascii", "カーソル")):
        add(f"cursor-{label}", [first(cursor), gql_page()])
    add("cursor-d800-trace", [first("x\ud800y"), gql_page()], shim=STOP_SHIM)
    for label, (one, two) in (("nan", (float("nan"), float("nan"))), ("list-nan", ([float("nan")], [float("nan")])),
                              ("int-float", (1, 1.0)), ("int-true", (1, True)),
                              ("big-int-float", (9007199254740993, 9007199254740992.0)),
                              ("int-int", (2, 2)), ("text-list", ("x", ["x"]))):
        add(f"last-{label}", [first(last=one), gql_page(last=two)])
    for label, value in (("frac-1", "2026-01-02T03:04:05.1Z"), ("frac-3", "2026-01-02T03:04:05.123Z"),
                         ("frac-6", "2026-01-02T03:04:05.123456Z"), ("frac-7", "2026-01-02T03:04:05.1234567Z"),
                         ("hour-24", "2026-01-02T24:00:00Z"), ("feb-30", "2026-02-30T00:00:00Z"),
                         ("year-0", "0000-01-01T00:00:00Z"), ("no-z", "2026-01-02T03:04:05"),
                         ("fullwidth", "２０２６-01-02T03:04:05Z"), ("number", 1)):
        add(f"time-{label}", [gql_page(last=value, nodes=[{"editor": {"login": "operator"}, "editedAt": value}])])
        add(f"node-time-{label}", [gql_page(nodes=[{"editor": {"login": "operator"}, "editedAt": SNAP_TIME},
                                                   {"editor": {"login": "other"}, "editedAt": value}])])
    add("same-time-frac", [gql_page(last="2026-01-02T03:04:05.123Z",
                                    nodes=[{"editor": {"login": "operator"}, "editedAt": "2026-01-02T03:04:05.123000Z"}])])
    add("latest-missing", [gql_page(nodes=[{"editor": {"login": "operator"}, "editedAt": "2026-01-01T00:00:00Z"}])])
    add("latest-other-editor", [gql_page(nodes=[{"editor": {"login": "other"}, "editedAt": SNAP_TIME}])])
    add("edit-after-latest", [gql_page(nodes=[{"editor": {"login": "operator"}, "editedAt": SNAP_TIME},
                                              {"editor": {"login": "other"}, "editedAt": "2026-01-03T00:00:00Z"}])])
    add("no-edits", [gql_page(nodes=[])])
    add("editor-case", [gql_page(editor="OPERATOR")])
    add("sorted", [gql_page(nodes=[{"editor": {"login": "zed"}, "editedAt": "2026-01-01T00:00:00Z"},
                                   {"editor": {"login": "operator"}, "editedAt": SNAP_TIME},
                                   {"editor": {"login": "abe"}, "editedAt": "2026-01-01T00:00:00Z"},
                                   {"editor": {"login": "abe"}, "editedAt": "2025-12-31T23:59:59.999999Z"}])])
    return cases


def execution_cases():
    cases = []

    def add(name, more=(), pages=None, view=None, **extra):
        extra.setdefault("fakes", snap_fakes(view=view, pages=pages))
        cases.append(Case(f"execution-{name}", "execution", EXEC_ARGV + list(more), **extra))

    view_of = lambda author: {"number": 320, "title": SNAP_TITLE, "body": CHECK_BODY,  # noqa: E731
                              "author": author}
    foreign_edit = [gql_page(nodes=[{"editor": {"login": "operator"}, "editedAt": SNAP_TIME},
                                    {"editor": {"login": "other"}, "editedAt": "2026-01-01T00:00:00Z"}])]
    sha = body_sha(CHECK_BODY)
    add("own")
    add("own-null-since", ["--edits-since", "null"])
    add("author-other", view=view_of({"login": "other"}), pages=[gql_page(author="other")])
    add("author-other-approved", ["--approve-body-sha256", sha], view=view_of({"login": "other"}),
        pages=[gql_page(author="other")])
    add("author-other-wrong-approval", ["--approve-body-sha256", "0" * 64], view=view_of({"login": "other"}),
        pages=[gql_page(author="other")])
    add("author-case", view=view_of({"login": "OPERATOR"}), pages=[gql_page(author="OPERATOR")])
    add("bot", view=view_of({"login": "app/operator", "is_bot": True}), pages=[gql_page(author="operator")])
    add("bot-approved", ["--approve-body-sha256", sha], view=view_of({"login": "app/operator", "is_bot": True}),
        pages=[gql_page(author="operator")])
    add("foreign-edit", pages=foreign_edit)
    add("foreign-edit-before-since", ["--edits-since", "2026-01-01T00:00:01Z"], pages=foreign_edit)
    add("foreign-edit-at-since", ["--edits-since", "2026-01-01T00:00:00Z"], pages=foreign_edit)
    add("foreign-edit-after-since", ["--edits-since", "2025-12-31T00:00:00Z"], pages=foreign_edit)
    add("since-equals-last", ["--edits-since", SNAP_TIME])
    add("since-after-last", ["--edits-since", "2026-01-02T03:04:06Z"])
    add("since-after-last-approved", ["--edits-since", "2026-01-02T03:04:06Z", "--approve-body-sha256", sha])
    add("since-unedited", ["--edits-since", SNAP_TIME], pages=[gql_page(editor=None, last=None, nodes=[])])
    add("since-invalid", ["--edits-since", "x"])
    add("since-frac", ["--edits-since", "2026-01-02T03:04:05.000Z"])
    add("since-non-utf8", ["--edits-since", b"\xff"])
    add("approval-mismatch-own", ["--approve-body-sha256", "x"])
    add("approval-match-own", ["--approve-body-sha256", sha])
    add("approval-upper", ["--approve-body-sha256", sha.upper()])
    add("approval-list", ["--approve-body-sha256=--"])
    add("since-list", ["--edits-since=--"])
    add("stop-2to1", view=view_of({"login": "other"}), pages=[gql_page(author="other")], stderr="stdout")
    add("stop-stdout-devfull", view=view_of({"login": "other"}), pages=[gql_page(author="other")], stdout="devfull")
    add("stop-stdout-trace", view=view_of({"login": "other"}), pages=[gql_page(author="other")],
        shim=f"fd=1,nth=1,action=fail,errno={EIO}")
    add("stop-stderr-trace", view=view_of({"login": "other"}), pages=[gql_page(author="other")], shim=STOP_SHIM)
    long_title = "長" * 5000
    add("stop-long-title", view={"number": 320, "title": long_title, "body": CHECK_BODY,
                                 "author": {"login": "other"}}, pages=[gql_page(author="other", title=long_title)])
    add("unedited-own", pages=[gql_page(editor=None, last=None, nodes=[])])
    return cases


# ---------------------------------------------------------------- 群: 単位 5(update・create・URL)

NEW_BODY = CHECK_BODY.replace("- [ ] 変更する", "- [x] 変更する")
LATER = "2026-01-03T00:00:00Z"


def perm(private=True, permission="ADMIN", name="project"):
    return {"name": name, "isPrivate": private, "viewerPermission": permission}


def written_page(body=NEW_BODY, title=SNAP_TITLE, editor="operator", last=LATER, author="operator"):
    """書込み・作成の後の graphql(POST_WRITE_QUERY の形。履歴は読まれない)。"""
    return gql_page(body=body, title=title, editor=editor, last=last, author=author)


def write_fakes(permission=None, views=None, users=None, pages=None, edit=None, create=None, git=None):
    """update・create の偽物。issue view・api user・graphql は並べた順に 1 回ずつ。"""
    responses = [response(["repo", "view"], as_json(perm() if permission is None else permission), mode="prefix")]
    if edit is not None:
        responses.append(edit)
    if create is not None:
        responses.append(create)
    responses += [response(["issue", "view"], as_json(view), mode="prefix", once=True) for view in views or []]
    responses += [response(["api", "user"], as_json(user), mode="prefix", once=True) for user in users or []]
    responses += [response(["api", "graphql"], as_json(page), mode="prefix", once=True) for page in pages or []]
    return {"git": git or git_origin(), "gh": {"responses": responses}}


def view_doc(body=CHECK_BODY, title=SNAP_TITLE, author=None):
    return {"number": 320, "title": title, "body": body, "author": author or {"login": "operator"}}


def update_cases(made):
    """update の件。「停止:」の書込みを失敗させる件は親だけの差し込みを使う(R4U の差し込みは、本文を標準入力へ
    書く親と、同じ時に記録を書く子〈差し込みを受け継いだ記録の道具〉の両方が記録の 1 行を分けて書き、行が混ざる
    ことがあるため)。"""
    cases = []
    snapshot_file = made["basic"]
    sha = body_sha(CHECK_BODY)
    digest = json.loads(snapshot_file)["task_digest"]

    def add(name, more=(), body=NEW_BODY, fakes=None, argv=None, **extra):
        fakes = fakes or write_fakes(
            views=[view_doc(), view_doc(NEW_BODY)], users=[{"login": "operator"}] * 2,
            pages=[gql_page(), written_page()], edit=response(["issue", "edit"], mode="prefix"))
        argv = argv or ["update", "--dir", ".", "--issue", "320", "--snapshot", "s.json", "--body-file", "b.md",
                        CHECK_SHA_ARG, sha, *more]
        cases.append(Case(f"update-{name}", "update", argv, fakes=fakes,
                          files={"s.json": snapshot_file, "b.md": body.encode("utf-8")}, **extra))

    def fakes(**change):
        base = {"views": [view_doc(), view_doc(NEW_BODY)], "users": [{"login": "operator"}] * 2,
                "pages": [gql_page(), written_page()], "edit": response(["issue", "edit"], mode="prefix")}
        base.update(change)
        return write_fakes(**base)

    add("ok")
    add("ok-2to1", stderr="stdout")
    add("ok-checkbox-only", ["--checkbox-only"])
    add("checkbox-only-other-change", ["--checkbox-only"], body=NEW_BODY + "x\n",
        fakes=fakes(views=[view_doc(), view_doc(NEW_BODY + "x\n")], pages=[gql_page(), written_page(NEW_BODY + "x\n")]))
    add("other-change", body=NEW_BODY + "x\n",
        fakes=fakes(views=[view_doc(), view_doc(NEW_BODY + "x\n")], pages=[gql_page(), written_page(NEW_BODY + "x\n")]))
    add("issue-other", argv=["update", "--dir", ".", "--issue", "321", "--snapshot", "s.json", "--body-file", "b.md",
                             CHECK_SHA_ARG, sha])
    add("issue-list", argv=["update", "--dir", ".", "--issue=--", "--snapshot", "s.json", "--body-file", "b.md",
                            CHECK_SHA_ARG, sha])
    add("issue-list-trace", argv=["update", "--dir", ".", "--issue=--", "--snapshot", "s.json", "--body-file", "b.md",
                                  CHECK_SHA_ARG, sha], pshim=STOP_PSHIM)
    add("digest-ok", ["--expect-task-digest", str(digest)])
    add("digest-wrong", ["--expect-task-digest", "sha256:0000000000000000"])
    add("digest-list", ["--expect-task-digest=--"])
    add("digest-null-text", ["--expect-task-digest", "null"])
    add("digest-trace", ["--expect-task-digest", "x"], pshim=STOP_PSHIM)
    # check_digest(:340-344)の組: 控えの値と同じ値を渡し、新しい本文の値が違う・新しい本文の値が出せない
    # (閉じないフェンス)・控えの値が null(タスクの書式でない本文)。渡さない件は ok と plain-no-digest。
    changed = NEW_BODY.replace("## 追加修正記録", "## 実装の補足\n- 追記\n\n## 追加修正記録")
    add("digest-same-new-differs", ["--expect-task-digest", str(digest)], body=changed,
        fakes=fakes(views=[view_doc(), view_doc(changed)], pages=[gql_page(), written_page(changed)]))
    unclosed = NEW_BODY + "```\n閉じない\n"
    add("digest-same-new-none", ["--expect-task-digest", str(digest)], body=unclosed,
        fakes=fakes(views=[view_doc(), view_doc(unclosed)], pages=[gql_page(), written_page(unclosed)]))
    plain = MADE_BODIES["plain"]
    plain_fakes = fakes(views=[view_doc(plain), view_doc("メモ2\n")],
                        pages=[gql_page(body=plain), written_page("メモ2\n")])
    plain_argv = ["update", "--dir", ".", "--issue", "320", "--snapshot", "p.json", "--body-file", "b.md",
                  CHECK_SHA_ARG, body_sha(plain)]
    for label, more in (("digest-before-null", ["--expect-task-digest", str(digest)]), ("plain-no-digest", [])):
        cases.append(Case(f"update-{label}", "update", plain_argv + more, fakes=plain_fakes,
                          files={"p.json": made["plain"], "b.md": "メモ2\n".encode("utf-8")}))
    # `[]`(`--選択肢=--`)が届く選択肢(捕まえない TypeError の呼出履歴を、update の流れで全バイト比べる)。
    base = ["update", "--dir", ".", "--issue", "320", "--snapshot", "s.json", "--body-file", "b.md", CHECK_SHA_ARG, sha]
    for option in ("--dir", "--snapshot", "--body-file", CHECK_SHA_ARG):
        at = base.index(option)
        add(f"list-{option.strip('-')}", argv=base[:at] + [option + "=--"] + base[at + 2:])
    add("origin-other", fakes=fakes(git=git_origin("https://github.com/example/other.git")))
    add("dir-not-dir", argv=["update", "--dir", "missing", "--issue", "320", "--snapshot", "s.json", "--body-file",
                             "b.md", CHECK_SHA_ARG, sha])
    add("permission-read", fakes=fakes(permission=perm(permission="READ")))
    add("permission-not-json", fakes=fakes(permission=b"x"))
    for private in (True, False):
        for flags in ((), ("--security-task",), ("--security-task", "--approve-public-security"),
                      ("--approve-public-security",)):
            label = ("private" if private else "public") + "".join("-" + flag.strip("-") for flag in flags)
            add(f"security-{label}", flags, fakes=fakes(permission=perm(private=private)))
    for label, change in (("body", {"views": [view_doc("x\n")], "pages": [gql_page(body="x\n")]}),
                          ("author", {"views": [view_doc(author={"login": "other"})],
                                      "pages": [gql_page(author="other")]}),
                          ("bot", {"views": [view_doc(author={"login": "operator", "is_bot": True})]}),
                          ("editor", {"pages": [gql_page(editor="other", nodes=[{"editor": {"login": "other"},
                                                                                "editedAt": SNAP_TIME}])]}),
                          ("time", {"pages": [gql_page(last=LATER, nodes=[{"editor": {"login": "operator"},
                                                                           "editedAt": LATER}])]}),
                          ("viewer", {"users": [{"login": "other"}]}),
                          ("edits", {"pages": [gql_page(nodes=[{"editor": {"login": "operator"}, "editedAt": SNAP_TIME},
                                                               {"editor": {"login": "x"},
                                                                "editedAt": "2026-01-01T00:00:00Z"}])]})):
        add(f"changed-{label}", fakes=fakes(**change))
    add("edit-fails", fakes=fakes(edit=response(["issue", "edit"], exit=1, mode="prefix")))
    add("edit-auth", fakes=fakes(edit=response(["issue", "edit"], exit=4, mode="prefix")))
    add("edit-fails-trace", fakes=fakes(edit=response(["issue", "edit"], exit=1, mode="prefix")), pshim=STOP_PSHIM)
    add("edit-closes-stdin", fakes=fakes(edit=response(["issue", "edit"], mode="prefix", close=0.01)))
    add("refetch-not-json", fakes=fakes(views=[view_doc(), b"x"]))
    add("refetch-not-json-trace", fakes=fakes(views=[view_doc(), b"x"]), pshim=STOP_PSHIM)
    add("refetch-missing", fakes=fakes(views=[view_doc()]))
    add("refetch-surrogate-body", fakes=fakes(views=[view_doc(), view_doc("\ud800")],
                                              pages=[gql_page(), written_page("\ud800")]))
    add("refetch-surrogate-body-trace", fakes=fakes(views=[view_doc(), view_doc("\ud800")],
                                                    pages=[gql_page(), written_page("\ud800")]), pshim=STOP_PSHIM)
    add("written-body-other", fakes=fakes(views=[view_doc(), view_doc("y\n")], pages=[gql_page(), written_page("y\n")]))
    add("written-editor-null", fakes=fakes(pages=[gql_page(), written_page(editor=None, last=None)]))
    add("written-editor-other", fakes=fakes(pages=[gql_page(), written_page(editor="other")]))
    add("written-editor-case", fakes=fakes(pages=[gql_page(), written_page(editor="OPERATOR")]))
    add("written-viewer-other", fakes=fakes(users=[{"login": "operator"}, {"login": "other"}]))
    for label, title in (("dcff", "\udcff"), ("dc80", "\udc80"), ("dc7f", "\udc7f"), ("d800", "\ud800"),
                         ("d800-later", "ab\ud800c\udbff")):
        add(f"written-title-{label}", fakes=fakes(views=[view_doc(), view_doc(NEW_BODY, title=title)],
                                                  pages=[gql_page(), written_page(title=title)]))
    add("snapshot-sha-wrong", argv=["update", "--dir", ".", "--issue", "320", "--snapshot", "s.json", "--body-file",
                                    "b.md", CHECK_SHA_ARG, "0" * 64])
    return cases


CREATE_URL = b"https://github.com/example/project/issues/320\n"


def create_cases():
    cases = []

    def add(name, more=(), title=SNAP_TITLE, group="create", url=CREATE_URL, fakes=None, files=None, argv=None,
            **extra):
        fakes = fakes or write_fakes(views=[view_doc(title=title)], users=[{"login": "operator"}],
                                     pages=[written_page(body=CHECK_BODY, title=title)],
                                     create=response(["issue", "create"], url, mode="prefix"))
        argv = argv or ["create", "--dir", ".", "--out", "o.json", "--body-file", "b.md", "--title", title, *more]
        cases.append(Case(f"{group}-{name}", group, argv, fakes=fakes,
                          files={"b.md": CHECK_BODY.encode("utf-8"), **(files or {})}, **extra))

    def fakes(create=None, permission=None, views=None, pages=None, users=None, git=None, url=CREATE_URL):
        return write_fakes(permission=permission, views=views or [view_doc()], users=users or [{"login": "operator"}],
                           pages=pages or [written_page(body=CHECK_BODY)],
                           create=create or response(["issue", "create"], url, mode="prefix"), git=git)

    add("ok")
    add("ok-2to1", stderr="stdout")
    for private in (True, False):
        for flags in ((), ("--approve-public",), ("--security-task",), ("--security-task", "--approve-public"),
                      ("--security-task", "--approve-public", "--approve-public-security"),
                      ("--approve-public-security",)):
            label = ("private" if private else "public") + "".join("-" + flag.strip("-") for flag in flags)
            add(f"approval-{label}", flags, fakes=fakes(permission=perm(private=private)))
    add("permission-read", fakes=fakes(permission=perm(permission="READ")))
    for label, title in (("empty", ""), ("spaces", "  "), ("unicode-spaces", "　\x1c\x85"),
                         ("inner-space", " a ")):
        add(f"title-{label}", title=title)
    add("title-non-utf8", title=b"\xff",
        fakes=fakes(views=[view_doc(title="\udcff")], pages=[written_page(body=CHECK_BODY, title="\udcff")]))
    add("title-non-utf8-trace", title=b"\xff", pshim=STOP_PSHIM,
        fakes=fakes(views=[view_doc(title="\udcff")], pages=[written_page(body=CHECK_BODY, title="\udcff")]))
    add("title-list", argv=["create", "--dir", ".", "--out", "o.json", "--body-file", "b.md", "--title=--"])
    add("create-fails", fakes=fakes(create=response(["issue", "create"], exit=1, mode="prefix")))
    add("create-fails-trace", fakes=fakes(create=response(["issue", "create"], exit=1, mode="prefix")),
        pshim=STOP_PSHIM)
    add("after-title-other", fakes=fakes(views=[view_doc(title="x")], pages=[written_page(body=CHECK_BODY, title="x")]))
    add("after-body-other", fakes=fakes(views=[view_doc("x\n")], pages=[written_page(body="x\n")]))
    add("after-bot", fakes=fakes(views=[view_doc(author={"login": "app/operator", "is_bot": True})]))
    add("after-editor-other", fakes=fakes(pages=[written_page(body=CHECK_BODY, editor="other")]))
    add("after-editor-null", fakes=fakes(pages=[written_page(body=CHECK_BODY, editor=None, last=None)]))
    add("after-author-other-editor-null", fakes=fakes(
        views=[view_doc(author={"login": "other"})],
        pages=[written_page(body=CHECK_BODY, author="other", editor=None, last=None)]))
    add("after-author-other-editor-me", fakes=fakes(
        views=[view_doc(author={"login": "other"})], pages=[written_page(body=CHECK_BODY, author="other")]))
    add("after-viewer-case", fakes=fakes(users=[{"login": "OPERATOR"}]))
    add("after-fetch-not-json", fakes=fakes(views=[b"x"]))
    add("save-out-made-by-gh", fakes=fakes(create=response(["issue", "create"], CREATE_URL, mode="prefix",
                                                           touch="o.json")))
    add("save-out-made-by-gh-trace", pshim=STOP_PSHIM, fakes=fakes(create=response(
        ["issue", "create"], CREATE_URL, mode="prefix", touch="o.json")))
    add("save-out-empty", argv=["create", "--dir", ".", "--out", "", "--body-file", "b.md", "--title", SNAP_TITLE])
    add("save-rlimit", rlimit_fsize=20)
    add("out-exists", files={"o.json": b"x"})
    add("body-missing", argv=["create", "--dir", ".", "--out", "o.json", "--body-file", "missing", "--title", "t"])
    # `[]`(`--選択肢=--`)が届く選択肢(捕まえない TypeError の呼出履歴を、create の流れで全バイト比べる)。
    base = ["create", "--dir", ".", "--out", "o.json", "--body-file", "b.md", "--title", SNAP_TITLE]
    for option in ("--dir", "--out", "--body-file"):
        at = base.index(option)
        add(f"list-{option.strip('-')}", argv=base[:at] + [option + "=--"] + base[at + 2:])
    # 作った Issue の URL(群 url)。ValueError・OSError(文を添えない)と IssueError(添える)を名前で分ける。
    k_git = git_origin("https://github.com/k/project.git")
    urls = {
        "issue-error-http": b"http://github.com/example/project/issues/320",
        "ok-upper-scheme": b"HTTPS://github.com/example/project/issues/320",
        "issue-error-other-host": b"https://gitlab.com/example/project/issues/320",
        "ok-host-case": b"https://GitHub.COM/Example/PROJECT/issues/320",
        "ok-question-only": b"https://github.com/example/project/issues/320?",
        "ok-hash-only": b"https://github.com/example/project/issues/320#",
        "issue-error-query": b"https://github.com/example/project/issues/320?a=1",
        "issue-error-fragment": b"https://github.com/example/project/issues/320#c",
        "value-error-bracket": b"https://github.com[/example/project/issues/320",
        "value-error-close-bracket": b"https://github.com]/example/project/issues/320",
        "ok-brackets": b"https://[github.com]/example/project/issues/320",
        "issue-error-zero": b"https://github.com/example/project/issues/0",
        "issue-error-leading-zero": b"https://github.com/example/project/issues/0320",
        "issue-error-not-digits": b"https://github.com/example/project/issues/abc",
        "issue-error-fullwidth-digits": "https://github.com/example/project/issues/３２０".encode(),
        "issue-error-trailing-slash": b"https://github.com/example/project/issues/320/",
        "issue-error-extra-path": b"https://github.com/a/example/project/issues/320",
        "issue-error-pulls": b"https://github.com/example/project/pull/320",
        "ok-tab-cr-lf": b"https://github.com/exa\tmple/pro\rject/issues/3\n20",
        "issue-error-bom": "﻿https://github.com/example/project/issues/320".encode(),
        "ok-spaces": "  　https://github.com/example/project/issues/320　 \n".encode(),
        "value-error-4301-digits": b"https://github.com/example/project/issues/" + b"1" * 4301,
        "value-error-non-utf8": b"https://github.com/example/project/issues/320\xff",
        "issue-error-empty": b"",
        "issue-error-userinfo": b"https://u@github.com/example/project/issues/320",
        "issue-error-port": b"https://github.com:443/example/project/issues/320",
        "issue-error-no-scheme": b"//github.com/example/project/issues/320",
        "issue-error-other-owner": b"https://github.com/other/project/issues/320",
        "issue-error-other-number": b"https://github.com/example/project/issues/321",
        "issue-error-dotted-i": "https://github.com/example/İroject/issues/320".encode(),
        "issue-error-non-ascii-host-ok-nfkc": "https://githüb.com/example/project/issues/320".encode(),
    }
    for name, url in urls.items():
        add(name, group="url", fakes=fakes(url=url))
    add("value-error-trace", group="url", fakes=fakes(url=urls["value-error-bracket"]), pshim=STOP_PSHIM)
    add("value-error-4301-trace", group="url", fakes=fakes(url=urls["value-error-4301-digits"]), pshim=STOP_PSHIM)
    add("issue-error-trace", group="url", fakes=fakes(url=urls["issue-error-query"]), pshim=STOP_PSHIM)
    add("ok-int-limit-env", group="url", env={"PYTHONINTMAXSTRDIGITS": "0"},
        fakes=fakes(url=b"https://github.com/example/project/issues/" + b"1" * 4301))
    add("ok-kelvin-owner", group="url", fakes=fakes(url="https://github.com/K/project/issues/320".encode(),
                                                    git=k_git))
    add("ok-kelvin-host", group="url",
        fakes=fakes(url="https://github.com/k/project/issues/320".encode(), git=k_git))
    for code in NFKC_SEPARATORS:
        add(f"value-error-nfkc-{code:04x}", group="url",
            fakes=fakes(url=("https://git" + chr(code) + "hub.com/example/project/issues/320").encode()))
    return cases


# NFKC で `/?#@:` を含む 19 字(設計の「維持する動作」3。values.json の nfkc_netloc で本家 3.10.11 と照らす)。
NFKC_SEPARATORS = (0x2047, 0x2048, 0x2049, 0x2100, 0x2101, 0x2105, 0x2106, 0x2A74, 0xFE13, 0xFE16, 0xFE55, 0xFE56,
                   0xFE5F, 0xFE6B, 0xFF03, 0xFF0F, 0xFF1A, 0xFF1F, 0xFF20)


def all_cases(made=None):
    """全部の件。made は旧版の snapshot で作った控え(None なら代わりの中身。件の並びと ID は同じ)。"""
    made = made or stand_in_snapshots()
    return (args_cases() + help_cases() + startup_cases() + output_cases() + checkbox_cases(made)
            + snapshot_file_cases(made) + depth_cases() + child_cases() + origin_cases() + preflight_cases()
            + timeout_cases() + timeout_real_cases() + timeout_limits_cases() + sigint_cases() + snapshot_cases()
            + execution_cases() + history_cases() + update_cases(made) + create_cases() + write_depth_cases(made)
            + existing_cases())


# ---------------------------------------------------------------- 全体

def tool_versions():
    versions = []
    for command in (["git", "--version"], ["ssh", "-V"], ["gh", "--version"]):
        try:
            done = support_native.run_command(command, cwd="/", timeout=30)
            text = (done.stdout or done.stderr).decode("utf-8", "replace").splitlines()
            versions.append(f"{command[0]} {text[0] if text else '(出力なし)'}")
        except OSError:
            versions.append(f"{command[0]} 無い")
    return "・".join(versions)


def probe_shim(ctx):
    """共有ライブラリの差し込みが、旧版と Rust の書込みに効くかを試しの 1 回で確かめて、記録の行を返す。

    Linux で効かなければ失敗。Mac で効かなければ、差し込みを使う件は閉じた一覧の 3 の未実施になる。
    """
    case = Case("shim-probe", "output", ["x"], shim="fd=2,nth=999,action=fail,errno=5")
    counts = {}
    for kind in ("legacy", "rust"):
        root = ctx.new_case_root()
        counts[kind] = run_side(ctx, root, case, kind).shim_records or 0
    works = all(counts.values())
    ctx.shim_works = works
    if not works and not MAC:
        raise Failure(f"共有ライブラリの差し込みが効かない(旧版 {counts['legacy']} 回・Rust {counts['rust']} 回)")
    state = "効く" if works else f"効かない({SKIP_NO_SHIM}。差し込みの件は未実施)"
    return f"共有ライブラリの差し込み: 旧版 {counts['legacy']} 回・Rust {counts['rust']} 回の書込みを記録した({state})"


def probe_parent_shim(ctx):
    """親だけの差し込みが、旧版と Rust の書込みに効くかを試しの 1 回で確かめて、記録の行を返す(probe_shim と同じ扱い)。

    ここで確かめるのは、差し込みが試す処理の書込みを通すこと(記録の "w" の数)だけ。失敗させる働きが効くことの
    確かめは、件の側で行う(run_case が、child-*-ptrace などの件で、失敗させた書込みの "f" がちょうど 1 回かを見る)。
    """
    case = Case("pshim-probe", "output", ["x"], pshim=f"fd=2,prefix={'ff' * 4},errno=5")
    counts = {}
    for kind in ("legacy", "rust"):
        root = ctx.new_case_root()
        counts[kind] = (run_side(ctx, root, case, kind).pshim_records or (0, 0))[0]
    works = all(counts.values())
    ctx.pshim_works = works
    if not works and not MAC:
        raise Failure(f"親だけの差し込みが効かない(旧版 {counts['legacy']} 回・Rust {counts['rust']} 回)")
    state = "効く" if works else f"効かない({SKIP_NO_SHIM}。差し込みの件は未実施)"
    return f"親だけの差し込み: 旧版 {counts['legacy']} 回・Rust {counts['rust']} 回の書込みを記録した({state})"


def compare_all(ctx, cases, workers=None):
    workers = workers or max(2, os.cpu_count() or 2)
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(lambda case: run_outcome(ctx, case), cases))


def summary(outcomes, elapsed, required=REQUIRED_GROUPS):
    lines = []
    for group in required:
        mine = [o for o in outcomes if o.case.group == group]
        ok = sum(o.status == "ok" for o in mine)
        skip = sum(o.status == "skip" for o in mine)
        record = sum(o.status == "record" for o in mine)
        fail = sum(o.status == "fail" for o in mine)
        seconds = sum(o.seconds for o in mine)
        lines.append(f"群 {group}({GROUP_TITLES.get(group, group)}): {len(mine)} 件(一致 {ok}・不一致 {fail}・"
                     f"未実施 {skip}・記録だけ {record})・延べ {seconds:.1f} 秒")
    return lines


def select_cases(only=None):
    """流す件。--only に合う件が 0 件なら失敗(合格 0 件で終わらせない)。"""
    cases = all_cases()
    if only:
        cases = [case for case in cases if any(case.id.startswith(prefix) for prefix in only)]
        if not cases:
            raise Failure(f"--only に合う件が無い: {only}")
    else:
        check_cases(cases)
    return cases


def rebuild_cases(cases, made):
    """旧版の snapshot で作った控えで件の一覧を作り直す。選んだ件と ID の並び(件数と集合)が違えば失敗
    (作り直しで ID がずれた件を黙って外さない)。"""
    wanted = [case.id for case in cases]
    rebuilt = [case for case in all_cases(made) if case.id in set(wanted)]
    if sorted(case.id for case in rebuilt) != sorted(wanted):
        missing = sorted(set(wanted) - {case.id for case in rebuilt})
        counts = collections.Counter(case.id for case in rebuilt)
        extra = sorted(case_id for case_id, count in counts.items() if count > 1)
        raise Failure(f"控えを作り直した後の件の一覧が、作り直す前と違う(無くなった ID {missing}・重なった ID {extra})")
    return rebuilt


def main_compare(rust, only=None):
    start = time.monotonic()
    cases = select_cases(only)
    check_environment()
    check_legacy()
    python = find_python()
    print(f"旧版の Python: {python.path}(CPython {python.version}"
          f"{'・起動用 ' + python.launcher if python.launcher else ''})・標準ライブラリ {len(STDLIB_SHA256)} 本は本家と同じ")
    print(f"道具の版(比べるのは偽物だけ。記録のため): {tool_versions()}")
    frames = check_frames(python, rust)
    print(f"呼出履歴の段の表: {frames} 行の行と関数名が、旧版と本家 3.10.11 の標準ライブラリと同じ")
    keys = check_values_fixture(python)
    print(f"単体検査の固定期待: {VALUES_FIXTURE.name} の {keys} 項目を本家 3.10.11 で作り直して同じ")
    temp = tempfile.mkdtemp(prefix=TEMP_PREFIX)
    try:
        probe, shim = build_tools(temp)
        ctx = Context(python, rust, probe, shim, Path(temp) / "cases")
        ctx.temp.mkdir()
        print(probe_shim(ctx))
        print(probe_parent_shim(ctx))
        made = made_snapshots(ctx)
        print(f"旧版の snapshot で作った控え: {len(made)} 本")
        cases = rebuild_cases(cases, made)
        outcomes = compare_all(ctx, cases)
    finally:
        restore_and_remove(temp)
    for outcome in outcomes:
        label = {"ok": "一致", "skip": "未実施", "record": "記録だけ", "fail": "不一致"}[outcome.status]
        detail = f": {outcome.detail}" if outcome.detail else ""
        print(f"{label} {outcome.case.id}{detail}")
    for (kind, value), count in sorted(ctx.cf.items(), key=lambda item: repr(item)):
        print(f"記録: {kind} の子の環境の {CF_ENCODING} = {value!r}({count} 回。02:41 の決定で比べない)")
    required = REQUIRED_GROUPS if not only else tuple(sorted({case.group for case in cases}))
    for line in summary(outcomes, time.monotonic() - start, required):
        print(line)
    ok, failures, bad_skips, empty = final_status(outcomes, required)
    ok = ok and bool(outcomes)
    elapsed = time.monotonic() - start
    counts = {status: sum(o.status == status for o in outcomes) for status in ("ok", "fail", "skip", "record")}
    tail = (f"{len(outcomes)} 件(一致 {counts['ok']}・不一致 {counts['fail']}・未実施 {counts['skip']}・"
            f"記録だけ {counts['record']})・{elapsed:.1f} 秒")
    if ok:
        print(f"{RESULT_PREFIX}合格 {tail}")
        return 0
    reasons = []
    if empty:
        reasons.append(f"一致の無い群 {empty}")
    if bad_skips:
        reasons.append(f"閉じた一覧の外の未実施 {[o.case.id for o in bad_skips]}")
    print(f"{RESULT_PREFIX}不合格 {tail}" + (f"・{'・'.join(reasons)}" if reasons else ""))
    return 1


def main(argv=None):
    parser = argparse.ArgumentParser(description="R4J の比較器")
    parser.add_argument("--fixture", help="Rust の検査用の実行物(比べるときは必須)")
    parser.add_argument("--only", action="append", help="ID の頭が一致するケースだけを流す(手元の調べ用)")
    parser.add_argument("--write-values-fixture", action="store_true",
                        help="R4J_PYTHON で単体検査の固定期待(native/fixtures/r4j/values.json)を作り直して書く")
    args = parser.parse_args(argv)
    if args.write_values_fixture:
        VALUES_FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        text = values_fixture(find_python())
        VALUES_FIXTURE.write_text(json.dumps(json.loads(text), ensure_ascii=True, sort_keys=True, indent=1) + "\n",
                                  encoding="ascii")
        print(f"書いた: {VALUES_FIXTURE}")
        return 0
    if not args.fixture:
        parser.error("--fixture <Rust の検査用の実行物> を渡す")
    try:
        return main_compare(os.path.abspath(args.fixture), args.only)
    except Failure as failure:
        print(f"異常: {failure}")
        print(f"{RESULT_PREFIX}不合格(準備で止まった)")
        return 1


if __name__ == "__main__":
    sys.exit(main())
