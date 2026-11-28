#!/usr/bin/env python3
"""R4N(#546)の比較器: 旧版 publish-guard.py(本家 CPython 3.10.11)と Rust の検査入口(publish_guard_contract)を比べる。

使い方(リポジトリの直下で):
    python3.10 -B native/ci/check_r4n.py --binary <検査入口の絶対パス> --old-python <本家 3.10.11 の python>
        [--through-unit <N>] [--only <ケース名>] [--require-netns]

- 前提: 比較器を動かす Python が 3.10 系・root 以外・`cc` がある・旧版を動かす Python が 3.10.11 で、標準ライブラリの
  SHA-256 が本家と同じ。欠ければ失敗にする(skip しない)。
- 自己検査(native/ci/test_r4n.py)を先に流す。
- 旧版は、比較器の一時フォルダの中の写し(`skills/ship-task/scripts/` の 3 本。短い時間の上限を渡す件は、
  `GIT_TIMEOUT`・`GH_TIMEOUT`・`SSH_TIMEOUT`・`git-config-digest.py` の `GIT_TIMEOUT` の 4 行だけを置き換える)を動かす。
- 送らない代役: 手元の bare リポジトリ・`GIT_EXEC_PATH` の偽の `git-remote-https`・専用の `PATH` の偽の `ssh` と
  失敗して記録する偽の `gh`・`--gh` に渡す偽の gh。本物の `gh` と `ssh` は `PATH` に入れない。
- 安全の確かめ(すべてのケースに、旧版も Rust も起動する前に当てる): 子の環境は許す物を並べて一から作る・予約の名前が
  ケースの環境に無い・origin の URL が許可一覧にある(無ければ、送る前で必ず止まる形であることを確かめる)・`PATH` の
  `gh` と `ssh` と `GIT_EXEC_PATH` の `git-remote-https` が偽物・ssh を上書きする設定が無いか偽の `ssh` を指す。
  Linux ではネットワークの名前空間(`unshare --map-current-user --net`)の中で流す(`--require-netns` なら必須)。
  引数は旧版と同じ 13 個の引数の parser で実効値(前方一致・繰り返し・`=` の形)を読む。旧版が argparse で止まる形でも、
  `--dir`・`--gh` になりうる値(前方一致と `=` の形)をすべて拾って確かめる。相対のパスは子の作業ディレクトリ
  (比較器の一時フォルダ)から解く。確かめは、送り先と作業ツリーを初めの状態に戻した後に行い、起動の直前に git の設定の
  ファイルの中身が確かめた時と同じことを確かめる(キャッシュしない)。
- 各ケースに「旧版が止まる段の単位」を持たせ、旧版の実際の終わり方から確かめる。`--through-unit <N>` は、その単位が
  N 以下のケースだけを流す。`--only <ケース名>` は、そのケースだけを流す。既定は全部を流す。
- 群(ケースのまとまり)ごとに件数と時間を出す。流すべき群の件数が 0 なら失敗にする。旧版の文(33 種類)のうち、
  止まる段の単位が N 以下の文には、その文を標準エラーに出すケースが 1 件以上あることを確かめる。
- 旧版の呼出履歴の File 欄は、旧スクリプトと本家の標準ライブラリのパスだけを固定名(publish-guard.py・argparse.py
  など。2026-11-11 17:58・21:35 の決定)にしてから比べる。起動の失敗の `Current thread` の値は形だけを比べる(17:45)。
- 故障の注入: 旧版には native/ci/r4n_fault_shim.c を共有ライブラリにして差し込み、Rust には R4N_FAULT で同じ規則を渡す。
- 呼出履歴が途中で切れるケース(write2:budget:N)は、2026-11-11 22:26・22:38 の決定のとおり、切る規則を外した旧版の
  標準エラーを固定名にしてから N バイトで切ったものを期待にする。固定名の出力が N バイトに収まる(旧版だけが切れる)ときは、
  切る規則を外した旧版の結果に合わせ、件数を「記録」に出す。
"""
from __future__ import annotations

import argparse
import ast
import fcntl
import hashlib
import importlib.util
import json
import os
import pty
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
import unittest
from dataclasses import dataclass, field, replace
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(HERE))
from support_native import run_command  # noqa: E402
import support_proc  # noqa: E402
from check_r4u import direct_executable, read_pty  # noqa: E402

SCRIPTS = ROOT / "plugins/dev-workflow/skills/ship-task/scripts"
LEGACY_NAMES = ("publish-guard.py", "origin-repo.py", "git-config-digest.py")
SHIM_SOURCE = HERE / "r4n_fault_shim.c"
RECORDER_SOURCE = HERE / "r4n_state_probe.c"
HELP_FIXTURE = ROOT / "native/fixtures/r4n/help.json"
LINUX = sys.platform.startswith("linux")
MAC = sys.platform == "darwin"
PRELOAD = "DYLD_INSERT_LIBRARIES" if MAC else "LD_PRELOAD"
RUN_TIMEOUT = 60
TEMP_PREFIX = "r4n-check-"
BRANCH = "task/x"
HTTPS_URL = "https://github.com/o/r.git"
SCP_URL = "git@github.com:o/r.git"
REMOTE_MARK = "# R4N-FAKE-REMOTE-HTTPS"

# 本家 CPython 3.10.11 の標準ライブラリ(旧版が読み込み、呼出履歴に出るもの)。
STDLIB_SHA256 = {
    "argparse.py": "a238b700513237e10d26056e42c5b4e42d4961ea70e15ebeef4c61c76615f004",
    "gettext.py": "46c4d4e2e72bcd572e64bfbce15975d8054a65af167664c6da193773c38dd1ae",
    "genericpath.py": "9d58ad64056a89f12258a62596c2073cd9e52b459dde152f710edc0cffcd865b",
    "hashlib.py": "9d56ebad0263a48ac94e0b2b7a3723625f2ff4dc7707d1156580e008d40bc790",
    "json/__init__.py": "d5d41e2c29049515d295d81a6d40b4890fbec8d8482cfb401630f8ef2f77e4d5",
    "json/decoder.py": "9f02654649816145bc76f8c210a5fe3ba1de142d4d97a1c93105732e747c285b",
    "json/scanner.py": "8604d9d03786d0d509abb49e9f069337278ea988c244069ae8ca2c89acc2cb08",
    "os.py": "70e420e105d021d5ba2ec4d8a9b2131561db6d93e800e8580ddeb86cbd6959c3",
    "pathlib.py": "936f14a3ecc4ac5e896e4d673666d76b25a9d581f3b4c8d8d424e830fda2a69b",
    "posixpath.py": "2c770bac0680a5a180b1310102d14e1e120f2f2e8e47925b1574ec808cb8ad6d",
    "re.py": "018b1a2c70e8ef537cc328d1026afdeca5839392ce47235a7b8d22e1b788cdc7",
    "selectors.py": "b16e673c110fd6a362414308ef73ffc3c15125c87361333b309791735931040d",
    "shutil.py": "4cab312042bfca2f6ce26d7240b6762c64169f602b7d8c6629f601a956b43f1b",
    "signal.py": "6ae9e49fe09b607bc161fc80067de9763aa48f523567a34992f00be06057f00a",
    "sre_compile.py": "800f4c7df096e10336cd54f1aa6382721d6fcb974669463fe67f7a9189e52407",
    "sre_parse.py": "dad10892e970f3b9d0ad874d893edde31c0303e39ea5e2678935129e29128c2f",
    "stat.py": "052af0327eae6941b69b05c088b3e748f79995635f80ac4cc7125eb333eb4c77",
    "subprocess.py": "53bb0d0780e166ef4ae94f3b2a817a8aae49a84d899db1f4c31f933d429057d6",
    "textwrap.py": "e1541a31ac906294f915cadd0d780e1e5b256dc1897b560cdaf3fbf46d104cf0",
    "urllib/parse.py": "1f840c8962b0cef795c67759bd80fe988bfb360e8841da66cb0929048514edad",
}

# 単位ごとの群(設計書の「単位の分け方」)。
UNIT_GROUPS = {
    1: ("args", "help", "startup", "output", "closed-fd", "timeout-limits"),
    2: ("child", "local", "decode", "timeout-git", "timeout-real-git", "sigint-git", "sigterm-git"),
    3: ("origin", "digest", "pushurl", "layout", "timeout-child", "timeout-real-child", "sigint-child",
        "sigterm-child"),
    4: ("push", "remote", "tracking", "pushonly"),
    5: ("body", "pr", "url", "json", "timeout-gh", "timeout-real-gh", "sigint-gh", "sigterm-gh", "sigterm-body"),
    6: ("existing",),
}
GROUP_UNIT = {group: unit for unit, groups in UNIT_GROUPS.items() for group in groups}

# 検査用の名前。ケースの環境(旧版と Rust の両方)に入っていてはいけない(比較器が Rust にだけ足す分を除く)。
RESERVED = ("R4N_TEST_LIMITS", "R4N_FAULT", "R4N_TEST_CHILD_LIMITS", "R4N_CONTRACT_FRAMES")
# 差し込みの共有ライブラリの変数(旧版にだけ足す。共有ライブラリが働いたときに消す)。
SHIM_KEYS = (PRELOAD, "R4N_SHIM_EXE", "R4N_SHIM_RULE")
# ケースが基準の環境へ足してよい(か外してよい)変数。ほか(22:31 と 00:28 の決定で比較の前提の外にした変数)は与えない。
CASE_ENV_ALLOWED = frozenset({
    "PYTHONOPTIMIZE", "PYTHONHASHSEED", "PYTHONINTMAXSTRDIGITS", "PYTHONUNBUFFERED", "PYTHONCOERCECLOCALE",
    "LANG", "LC_ALL", "LC_CTYPE", "COLUMNS", "LINES", "DEV_WORKFLOW_LOOP_ITER", "GIT_SSH_COMMAND", "GIT_SSH",
    "GIT_SSL_NO_VERIFY", "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_GLOBAL", "GIT_TERMINAL_PROMPT",
    "GIT_NO_LAZY_FETCH",
})
GIT_CONFIG_PAIR = re.compile(r"GIT_CONFIG_(KEY|VALUE)_\d+")
# 引数と環境が大きすぎる(E2BIG)ケースの、大きさを合わせる変数。
BIG_ENV = re.compile(r"BIG_ENV_\d+")

# `R4N_TEST_LIMITS` の誤りの文(publish_guard の TEST_LIMITS_MESSAGE)と、`R4N_FAULT` の誤りの文(fault::MESSAGE)。
LIMITS_MESSAGE = ("R4N_TEST_LIMITS は git の秒,gh の秒,ssh の秒,設定の確認値の git の秒 の形で書く。秒は小数点以下 3 桁までの"
                  "正の数(整数の部分に余分な 0 を付けない)で、git と gh は 30 秒未満、ssh と設定の確認値の git は 10 秒未満")
FAULT_MESSAGE = ("R4N_FAULT は <対象>:<方式>:<数> を , で区切って書く。対象と方式は write1・write2 の budget・cut-first・"
                 "short-fail、read の eio・change・pause、fstat の eio。数は先頭に余分な 0 を付けない 10 進で、budget のほかは"
                 " 1 以上。同じ対象は 1 つまで")

# 旧版の時間の上限の行(行番号・元の字面・置き換えの形)。行番号は変えない。
TIMEOUT_LINES = {
    "publish-guard.py": ((24, "GIT_TIMEOUT = 30", "GIT_TIMEOUT = {git}"), (25, "GH_TIMEOUT = 30", "GH_TIMEOUT = {gh}")),
    "origin-repo.py": ((20, "SSH_TIMEOUT = 10", "SSH_TIMEOUT = {ssh}"),),
    "git-config-digest.py": ((20, "GIT_TIMEOUT = 10", "GIT_TIMEOUT = {digest}"),),
}

# 旧版の文と、その文で止まる段の単位(1 つでないものは、起こりうる単位の集合)。`{url}` の f 文字列は前後の固定の部分。
MESSAGE_UNITS = {
    ("--dir がディレクトリでない",): {1},
    ("レビュー済み SHA が完全な object ID でない",): {2},
    ("固定ブランチ名の形でない",): {2},
    ("固定ブランチがレビュー済み SHA と一致しない",): {2},
    ("push-only では追跡設定を変更できない",): {2},
    ("push-only に固定 push URL ダイジェストが無い",): {2},
    ("PR 公開に必要な固定値が無い",): {2},
    ("base ブランチ名の形でない",): {2},
    ("固定リポジトリ名の形でない",): {2},
    ("Git の公開前後の照合または送信が失敗した",): {2, 3, 4},
    ("外部コマンドが時間切れ",): {2, 3, 4, 5},
    ("外部コマンドを起動できない",): {2, 3, 4, 5},
    ("公開前のローカル照合が失敗した",): {3},
    ("origin の判定を読めない",): {3},
    ("origin の送信先が固定リポジトリと一致しない",): {3},
    ("固定設定ダイジェストの形でない",): {3},
    ("固定 push URL ダイジェストの形でない",): {3},
    ("origin の送信先を一意に確認できない",): {3},
    ("origin の push URL を一意に確認できない",): {3},
    ("origin の push URL が開始時の値と一致しない",): {3},
    ("送信後の remote branch がレビュー済み SHA と一致しない",): {4},
    ("無人のイテレーションでは追跡設定を変更できない",): {4},
    ("PR 本文は worktree の .claude/reviews/ 下の通常ファイルでない",): {5},
    ("PR 本文を読めない",): {5},
    ("PR 本文が通常ファイルでない",): {5},
    ("PR 本文が上限を超える",): {5},
    ("PR 本文が UTF-8 でない",): {5},
    ("PR を作成できない",): {5},
    ("PR 作成結果が URL 1 件でない",): {5},
    ("PR 作成結果が固定リポジトリの URL 1 件でない",): {5},
    ("作成済み PR ", " を照合できない"): {5},
    ("作成済み PR ", " の照合結果を読めない"): {5},
    ("作成済み PR ", " が固定した repository/head/base/SHA と一致しない"): {5},
}
MESSAGE_COUNT = 33

FILE_LINE = re.compile(rb'^  File "([^"\n]*)", line (\d+), in ([^\n]*)$', re.M)
THREAD_RE = re.compile(rb"Current thread 0x([0-9a-f]+) \(most recent call first\):")
UNIT1_LEGACY_LINES = {315, 318, 319, 329}


class Failure(Exception):
    """比較の不合格(skip にしない)。"""


# ---------------------------------------------------------------- 旧版を動かす Python

PROBE = r"""
import hashlib, json, os, platform, sys, sysconfig
base = os.path.dirname(os.__file__)
names = json.loads(sys.argv[1])
digest = {}
for name in names:
    with open(os.path.join(base, name), "rb") as stream:
        digest[name] = hashlib.sha256(stream.read()).hexdigest()
print(json.dumps({"version": platform.python_version(), "base": base, "sha256": digest,
                  "executable": sys.executable, "base_prefix": sys.base_prefix,
                  "framework": sysconfig.get_config_var("PYTHONFRAMEWORK") or "",
                  "stdout": [sys.stdout.encoding, sys.stdout.errors],
                  "stderr": [sys.stderr.encoding, sys.stderr.errors]}))
"""


@dataclass(frozen=True)
class OldPython:
    path: str
    real: str
    base: str
    dirs: tuple


def probe_python(path, env):
    with tempfile.TemporaryDirectory(prefix="r4n-probe-") as temp:
        done = run_command([path, "-I", "-c", PROBE, json.dumps(sorted(STDLIB_SHA256))], cwd=temp, env=env,
                           timeout=RUN_TIMEOUT)
    if done.returncode != 0 or done.stderr:
        raise Failure(f"旧版を動かす Python を調べられない: 終了 {done.returncode} {done.stderr[-400:]!r}")
    return json.loads(done.stdout.decode("utf-8"))


def find_old_python(given, env):
    if not given or not os.path.isabs(given):
        raise Failure("--old-python には旧版を動かす Python(本家 3.10.11)の絶対パスを渡す")
    info = probe_python(given, env)
    path = direct_executable(given, info["base_prefix"], info["framework"], MAC)
    if path != given:
        info = probe_python(path, env)
    if info["version"] != "3.10.11":
        raise Failure(f"旧版を動かす Python は本家 3.10.11 にする(実際は {info['version']})")
    wrong = sorted(name for name, digest in STDLIB_SHA256.items() if info["sha256"].get(name) != digest)
    if wrong:
        raise Failure(f"旧版を動かす Python の標準ライブラリが本家 3.10.11 と違う: {wrong}")
    if info["stdout"] != ["utf-8", "surrogateescape"] or info["stderr"] != ["utf-8", "backslashreplace"]:
        raise Failure(f"基準の環境で旧 Python の文字コードが違う: {info['stdout']} {info['stderr']}")
    dirs = []
    for directory in (info["base"], os.path.realpath(info["base"])):
        if directory not in dirs:
            dirs.append(directory)
    return OldPython(path, os.path.realpath(path), info["base"], tuple(dirs))


def check_runner():
    """比較器を動かす Python・利用者・cc の前提(欠ければ失敗)。"""
    if sys.version_info[:2] != (3, 10):
        raise Failure(f"比較器は Python 3.10 系で流す(実際は {sys.version.split()[0]})")
    if os.geteuid() == 0:
        raise Failure("比較器は root 以外の通常の利用者で流す")
    if not shutil.which("cc"):
        raise Failure("C コンパイラ cc が無い(差し込みの共有ライブラリを作れない)")
    if not shutil.which("git"):
        raise Failure("git が無い")


# ---------------------------------------------------------------- ネットワークの名前空間

def in_netns():
    """Linux で、ネットワークの機器が lo だけか(新しいネットワークの名前空間の中か)。"""
    try:
        lines = Path("/proc/self/net/dev").read_text().splitlines()[2:]
    except OSError:
        return False
    names = {line.split(":", 1)[0].strip() for line in lines if ":" in line}
    return names == {"lo"}


def enter_netns(require, argv):
    """Linux では、名前空間の中で自分を流し直す。戻るのは、既に中か、使えずに require でないとき。"""
    if MAC:
        if require:
            raise Failure("--require-netns は Linux だけで付ける(Mac には同じ仕組みが無い)")
        return "Mac: ネットワークの名前空間は無い(専用の PATH・環境・許可一覧・送る前の確かめ・ssh の確かめで守る)"
    if in_netns():
        return "ネットワークの名前空間の中で流す"
    unshare = shutil.which("unshare")
    reason = "unshare が無い"
    if unshare:
        probe = run_command([unshare, "--map-current-user", "--net", "true"], cwd="/", timeout=RUN_TIMEOUT)
        if probe.returncode == 0:
            sys.stdout.flush()
            sys.stderr.flush()
            os.execv(unshare, [unshare, "--map-current-user", "--net", "--", sys.executable, "-B",
                               str(Path(__file__).resolve()), *argv])
        reason = f"unshare が失敗した: {probe.stderr.decode(errors='replace').strip()}"
    if require:
        raise Failure(f"--require-netns を付けたが、ネットワークの名前空間を作れない: {reason}")
    return f"ネットワークの名前空間を使わない({reason})"


# ---------------------------------------------------------------- 偽の道具

FAKE_HELPER = r'''import json, os, signal, sys, time

# 偽の道具の本体。最初に動くのは記録係(r4n_state_probe。偽の道具の #! の行)で、呼出しの記録(argv・環境・作業場所・
# 信号の扱い・mask・fd)と環境の控えを書いてから、この本体へ替わる。本体の引数は <mode> <記録> <pid> <ほか…>
# <スクリプト> <引数…>。


def note(log, pid, **values):
    with open(log, "a") as handle:
        handle.write(json.dumps(dict(values, pid=pid)) + "\n")


def kept(log, pid):
    """記録係が控えた、受け取ったままの環境(1 行に 1 項目の 16 進)。"""
    path = "%s.keep.%d" % (log, pid)
    with open(path) as handle:
        environ = [bytes.fromhex(item) for item in handle.read().split()]
    os.unlink(path)
    return environ


def execve(path, argv, environ):
    for number in (signal.SIGPIPE, signal.SIGXFSZ):
        signal.signal(number, signal.SIG_DFL)
    os.execve(path, argv, {item.split(b"=", 1)[0]: item.split(b"=", 1)[1] for item in environ if b"=" in item})


SSH_G = ("hostname github.com\nport 22\nstricthostkeychecking yes\nuserknownhostsfile ~/.ssh/known_hosts\n"
         "globalknownhostsfile /etc/ssh/ssh_known_hosts\nnohostauthenticationforlocalhost no\nhostkeyalias github.com\n")


def main():
    mode, log, pid = sys.argv[1], sys.argv[2], int(sys.argv[3])
    environ = kept(log, pid)
    if mode == "gh-fail":
        sys.stderr.write("r4n: 偽の gh(PATH)は使わない\n")
        return 1
    if mode == "ssh":
        bare, git, args = sys.argv[4], sys.argv[5], sys.argv[7:]
        if args == ["-G", "--", "git@github.com"]:
            sys.stdout.write(SSH_G)
            return 0
        if len(args) >= 2 and args[-2:] == ["git@github.com", "git-receive-pack 'o/r.git'"] and all(
                arg in ("-o", "SendEnv=GIT_PROTOCOL") for arg in args[:-2]):
            note(log, pid, act="ssh-connect")
            execve(git, [b"git", b"receive-pack", os.fsencode(bare)], environ)
        note(log, pid, act="ssh-refused")
        return 255
    if mode == "remote":
        bare, git, argv0, args = sys.argv[4], sys.argv[5], sys.argv[6], sys.argv[7:]
        if os.path.basename(argv0) != "git-remote-https" or len(args) != 2 or args[1] != "https://github.com/o/r.git":
            note(log, pid, act="remote-refused-url")
            return 1
        while True:
            line = sys.stdin.buffer.readline()
            note(log, pid, act="command", line=line.hex())
            if line == b"capabilities\n":
                sys.stdout.buffer.write(b"connect\n\n")
                sys.stdout.buffer.flush()
                continue
            if line == b"connect git-receive-pack\n":
                sys.stdout.buffer.write(b"\n")
                sys.stdout.buffer.flush()
                execve(git, [b"git", b"receive-pack", os.fsencode(bare)], environ)
            note(log, pid, act="remote-refused-command")
            return 1
    if mode == "gh":
        state_path, args = sys.argv[4], sys.argv[6:]
        with open(state_path) as handle:
            state = json.load(handle)
        key = "create" if args[:2] == ["pr", "create"] else "api" if args[:1] == ["api"] else "other"
        reply = state.get(key, {"code": 1})
        if reply.get("read_stdin", key == "create"):
            note(log, pid, act="stdin", data=sys.stdin.buffer.read().hex())
        return behave(log, pid, reply)
    if mode == "git":
        state_path, real, args = sys.argv[4], sys.argv[5], sys.argv[7:]
        try:
            with open(state_path) as handle:
                state = json.load(handle)
        except FileNotFoundError:
            state = {}
        reply = state.get(subcommand(args))
        if reply is None:
            execve(real, [b"git", *[os.fsencode(arg) for arg in args]], environ)
        return behave(log, pid, reply)
    note(log, pid, act="unknown-mode")
    return 125


def subcommand(args):
    """git の引数のうち、大域の指定(-C <フォルダ>・-c <設定>・--で始まる指定)の後の最初の語。"""
    index = 0
    while index < len(args):
        if args[index] in ("-C", "-c"):
            index += 2
            continue
        if args[index].startswith("-"):
            index += 1
            continue
        return args[index]
    return ""


def proc_record(pid, role):
    """片付けのための記録(support_proc.record と同じ形に役の名前を足す)。置き場は、記録のフォルダの隣の procs。"""
    path = os.path.join(PROCS, "%d.json" % pid)
    with open(path + ".part", "w") as handle:
        handle.write(json.dumps({"pid": pid, "pgid": os.getpgid(pid), "role": role}))
    os.replace(path + ".part", path)


def behave(log, pid, reply):
    """偽の道具の応答: SIGINT を捕まえる・孫を残す・出力を閉じる・待ちに入った印・眠る・出力・終了値。"""
    proc_record(pid, "tool")
    if reply.get("catch_sigint"):
        signal.signal(signal.SIGINT, lambda number, frame: note(log, pid, act="sigint"))
    if reply.get("grandchild"):
        import subprocess
        grandchild = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(60)", PROCS])
        proc_record(grandchild.pid, "grandchild")
        note(log, pid, act="grandchild")
    if reply.get("close"):
        null = os.open(os.devnull, os.O_RDWR)
        os.dup2(null, 1)
        os.dup2(null, 2)
    if reply.get("mark"):
        with open(reply["mark"] + ".part", "w") as handle:
            handle.write(str(os.getpid()))
        os.replace(reply["mark"] + ".part", reply["mark"])
    if reply.get("sleep"):
        time.sleep(float(reply["sleep"]))
    if reply.get("finished"):
        # 眠りを終えて自分で終わった印(親が 0.25 秒で SIGKILL を送れば書かれない)。
        note(log, pid, act="finished")
    sys.stdout.buffer.write(bytes.fromhex(reply.get("stdout", "")))
    sys.stderr.buffer.write(bytes.fromhex(reply.get("stderr", "")))
    sys.stdout.buffer.flush()
    sys.stderr.buffer.flush()
    return int(reply.get("code", 0))


PROCS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(sys.argv[2]))), "procs")


sys.exit(main())
'''

# 偽の道具のファイル。カーネルは #! の行の記録係(cc で作った r4n_state_probe)を、設定とこのファイルのパスと引数で
# 起動する。記録係は exec された直後の自分の状態を記録してから、Python の本体へ替わる(Linux と Mac が同じ経路)。
FAKE_SCRIPT = """#!{recorder} {config}
{mark}
"""
# Linux の #! の行の長さの上限(BINPRM_BUF_SIZE の 256 から、改行の分を除く)。Mac は 512 で、これより長い。
SHEBANG_LIMIT = 255


@dataclass
class Fakes:
    """偽の道具の置き場と記録。"""
    bin: Path
    exec_dir: Path
    gh: Path
    gh_state: Path
    logs: Path
    ssh: Path
    path_gh: Path
    remote: Path
    # 偽の git(記録して本物の git へ替わるか、状態の JSON で応答を決める)と、その状態のファイル。
    git_state: Path = None
    # 偽の道具と、その孫の片付けの記録(support_proc.record と同じ形)。
    procs: Path = None
    # PATH の形の名前と、その値(standard は本物の git への symlink)。
    paths: dict = field(default_factory=dict)
    # 起動に失敗する偽物(比較器が作った物。--gh に渡してよい)。
    launch_fakes: tuple = ()
    # 記録係が失敗したときに理由を足すファイル(<記録係>.failed)。clear では消さない(見つけたら不合格)。
    recorder_failed: Path = None

    def clear(self):
        for item in self.logs.iterdir():
            item.unlink()
        if self.git_state is not None and self.git_state.exists():
            self.git_state.unlink()

    def read(self):
        if self.recorder_failed is not None and self.recorder_failed.exists():
            reason = self.recorder_failed.read_text(errors="replace").strip()
            raise Failure(f"記録係(r4n_state_probe)が失敗した: {reason[-300:]}")
        calls = []
        for item in sorted(self.logs.glob("*.jsonl")):
            for line in item.read_text().splitlines():
                calls.append(json.loads(line))
        return calls


def write_fake(path, helper, log, name, mode, extra=(), mark=""):
    """偽の道具を 1 つ書く(記録係の設定と、#! の行で記録係を指すファイル)。"""
    recorder = helper.with_name("r4n_state_probe")
    config = path.with_name(path.name + ".r4n-config")
    lines = [name, str(log), f"{log}.keep", sys.executable, "-I", str(helper), mode, str(log), "@PID@",
             *(str(item) for item in extra)]
    if any("\n" in item for item in lines):
        raise Failure(f"偽の道具の設定に改行がある: {path}")
    config.write_text("\n".join(lines) + "\n")
    text = FAKE_SCRIPT.format(recorder=recorder, config=config, mark=mark or "# R4N-FAKE")
    if len(text.split("\n", 1)[0]) > SHEBANG_LIMIT or " " in str(recorder) or " " in str(config):
        raise Failure(f"偽の道具の #! の行が長すぎるか、空白を含む: {path}")
    path.write_text(text)
    path.chmod(0o755)
    return path


def build_recorder(directory):
    """記録係(native/ci/r4n_state_probe.c)を cc で作る。"""
    target = directory / "r4n_state_probe"
    done = run_command(["cc", "-O1", "-Wall", "-Wextra", "-Werror", "-o", str(target), str(RECORDER_SOURCE)],
                       cwd=str(directory), timeout=120)
    if done.returncode != 0:
        raise Failure(f"記録係を作れない: {done.stderr.decode(errors='replace')[-600:]}")
    return target


def build_fakes(temp, real_git, bare):
    fakes = temp / "fakes"
    fakes.mkdir()
    helper = fakes / "r4n-fake.py"
    helper.write_text(FAKE_HELPER)
    recorder = build_recorder(fakes)
    logs = temp / "logs"
    logs.mkdir()
    bin_dir = temp / "bin"
    bin_dir.mkdir()
    # 専用の PATH: 本物の git への symlink・偽の ssh・呼ばれたら失敗して記録する偽の gh だけ。
    (bin_dir / "git").symlink_to(real_git)
    ssh = write_fake(bin_dir / "ssh", helper, logs / "ssh.jsonl", "ssh", "ssh", (bare, real_git))
    path_gh = write_fake(bin_dir / "gh", helper, logs / "path-gh.jsonl", "path-gh", "gh-fail")
    # GIT_EXEC_PATH: 本物の exec path の中身への symlink と、偽の git-remote-https(と http・ftp・ftps)。
    exec_dir = temp / "exec"
    exec_dir.mkdir()
    done = run_command([real_git, "--exec-path"], cwd=str(temp), env={"PATH": "/usr/bin:/bin"}, timeout=RUN_TIMEOUT)
    real_exec = done.stdout.decode().strip()
    if done.returncode != 0 or not os.path.isdir(real_exec):
        raise Failure("git の exec path を読めない")
    for entry in sorted(os.listdir(real_exec)):
        (exec_dir / entry).symlink_to(os.path.join(real_exec, entry))
    remote = None
    for name in ("git-remote-https", "git-remote-http", "git-remote-ftp", "git-remote-ftps"):
        target = exec_dir / name
        if target.is_symlink() or target.exists():
            target.unlink()
        made = write_fake(target, helper, logs / "remote.jsonl", name, "remote", (bare, real_git), mark=REMOTE_MARK)
        if name == "git-remote-https":
            remote = made
    gh = write_fake(fakes / "gh", helper, logs / "gh.jsonl", "gh", "gh", (fakes / "gh-state.json",))
    state = fakes / "gh-state.json"
    state.write_text(json.dumps({}))
    procs = temp / "procs"
    procs.mkdir()
    git_state = fakes / "git-state.json"
    paths = {"standard": str(bin_dir)}

    def path_dir(name, git=None, extra=()):
        """PATH の形 1 つ(偽の ssh・PATH の偽の gh と、git の形)。"""
        directory = temp / "path" / name
        directory.mkdir(parents=True)
        (directory / "ssh").symlink_to(ssh)
        (directory / "gh").symlink_to(path_gh)
        if git is not None:
            git(directory / "git")
        paths[name] = ":".join([*(str(item) for item in extra), str(directory)])
        return directory

    def fake_git(target):
        write_fake(target, helper, logs / "git.jsonl", "git", "git", (git_state, real_git))

    def text_file(mode, body):
        def make(target):
            target.write_bytes(body)
            target.chmod(mode)
        return make

    # 偽の git(記録して、状態に無い命令は本物の git へ替わる)。
    path_dir("fake-git", fake_git)
    # PATH の探し方: 先の候補は実行権の無いファイルとフォルダ(EACCES を覚えて次へ進む)。
    first = temp / "path" / "search-first"
    first.mkdir(parents=True)
    text_file(0o644, b"#!/bin/sh\nexit 99\n")(first / "git")
    second = temp / "path" / "search-second"
    (second / "git").mkdir(parents=True)
    path_dir("search", fake_git, extra=(first, second))
    # 起動の失敗: git が無い・実行権が無い・shebang の無いテキスト・形の違う実行ファイル(ENOEXEC)。
    path_dir("no-git")
    path_dir("no-exec", text_file(0o644, b"#!/bin/sh\nexit 0\n"))
    path_dir("no-shebang", text_file(0o755, b"echo not a script\n"))
    path_dir("enoexec", text_file(0o755, b"\x7fELF\x02\x01\x01" + b"\0" * 57))
    launch = temp / "launch-fakes"
    launch.mkdir()
    for name, mode, body in (("no-shebang", 0o755, b"echo not a script\n"),
                             ("enoexec", 0o755, b"\x7fELF\x02\x01\x01" + b"\0" * 57),
                             ("no-exec", 0o644, b"#!/bin/sh\nexit 0\n")):
        text_file(mode, body)(launch / name)
    (launch / "directory").mkdir()
    return Fakes(bin_dir, exec_dir, gh, state, logs, ssh, path_gh, remote, git_state, procs, paths,
                 tuple(str(launch / name) for name in ("no-shebang", "enoexec", "no-exec", "directory")),
                 recorder.with_name(recorder.name + ".failed"))


# ---------------------------------------------------------------- 旧版の写し

def legacy_tree(temp, limits=None):
    """旧版の 3 本の写し(`skills/ship-task/scripts/`)。limits(git, gh, ssh, digest の字面)なら 4 行を置き換える。"""
    label = "product" if limits is None else "limits-" + "-".join(limits).replace(".", "_")
    scripts = temp / "legacy" / label / "skills" / "ship-task" / "scripts"
    if scripts.is_dir():
        return scripts
    scripts.mkdir(parents=True)
    values = None if limits is None else dict(zip(("git", "gh", "ssh", "digest"), limits))
    for name in LEGACY_NAMES:
        lines = (SCRIPTS / name).read_text().splitlines(keepends=True)
        for number, original, replaced in TIMEOUT_LINES.get(name, ()):
            if lines[number - 1].rstrip("\n") != original:
                raise Failure(f"旧版の {name}:{number} が {original!r} でない(写しの置き換えの前提が崩れた)")
            if values is not None:
                lines[number - 1] = replaced.format(**values) + "\n"
        (scripts / name).write_text("".join(lines))
    return scripts


# ---------------------------------------------------------------- 差し込みの共有ライブラリ

def build_shim(temp, python=None):
    out = temp / ("r4n_fault_shim.dylib" if MAC else "r4n_fault_shim.so")
    command = ["cc", "-O1", "-Wall", "-Wextra", "-Werror", "-fPIC", "-dynamiclib" if MAC else "-shared", "-o",
               str(out), str(SHIM_SOURCE)]
    if LINUX:
        command.append("-ldl")
    done = run_command(command, cwd=str(temp), timeout=120)
    if done.returncode != 0:
        raise Failure(f"故障の共有ライブラリを作れない: {done.stderr.decode(errors='replace')[-600:]}")
    return out


SHIM_PROBE = r"""
import json, os, subprocess, sys
try:
    os.write(1, b"x")
    effective = None
except OSError as error:
    effective = error.errno
child = subprocess.run([sys.executable, "-I", "-c", "import json, os; print(json.dumps(sorted(os.environ)))"],
                       capture_output=True, check=True)
sys.stderr.write(json.dumps({"effective": effective, "environ": sorted(os.environ),
                             "child": json.loads(child.stdout)}))
"""


def check_shim(ctx):
    """差し込みが旧版の本体に効き、旧版とその子の環境に差し込みの変数が残らないこと(R4A の残りの shim_is_effective の形)。"""
    env = dict(ctx.base_env, **shim_env(ctx, "write1:budget:0"))
    done = run_command([ctx.python.path, "-I", "-c", SHIM_PROBE], cwd=str(ctx.temp), env=env, timeout=RUN_TIMEOUT)
    try:
        info = json.loads(done.stderr.decode())
    except ValueError as error:
        raise Failure(f"差し込みの効きを調べられない: {done.stderr[-400:]!r}") from error
    if info["effective"] != 28:
        raise Failure(f"差し込みが旧版の Python に効かない(write の errno {info['effective']})")
    for where in ("environ", "child"):
        left = sorted(set(info[where]) & set(SHIM_KEYS))
        if left:
            raise Failure(f"差し込みの変数が旧版の{'子の' if where == 'child' else ''}環境に残った: {left}")


def shim_env(ctx, rule):
    return {PRELOAD: str(ctx.shim), "R4N_SHIM_EXE": ctx.python.real, "R4N_SHIM_RULE": rule}


# ---------------------------------------------------------------- 比較の場

@dataclass
class Context:
    temp: Path
    binary: str
    python: OldPython
    fakes: Fakes
    shim: Path
    bare: Path
    work: Path
    missing: Path
    afile: Path
    home: Path
    base_env: dict
    real_git: str
    initial: dict = field(default_factory=dict)
    sha: str = ""
    work_local: Path = None
    tree: str = ""
    # 決定で差を認めた件の記録(終わりに件数と中身を出す)。
    notes: list = field(default_factory=list)


def git(ctx, *args, cwd=None, env=None):
    done = run_command([ctx.real_git, *args], cwd=str(cwd or ctx.temp), env=env or ctx.base_env, timeout=RUN_TIMEOUT)
    if done.returncode != 0:
        raise Failure(f"準備の git {' '.join(args)} が失敗した: {done.stderr.decode(errors='replace')}")
    return done.stdout


def build_world(temp, binary=None, python=None, shim=None):
    """送らない代役(偽の道具・手元の bare・作業ツリー)と基準の環境を作る。旧版の Python と共有ライブラリは後から渡す。"""
    real_git = os.path.realpath(shutil.which("git"))
    home = temp / "home"
    home.mkdir()
    xdg = temp / "xdg"
    xdg.mkdir()
    bare = temp / "remote.git"
    work = temp / "work"
    fakes = build_fakes(temp, real_git, bare)
    # HOME と XDG_CONFIG_HOME は空の一時フォルダ・GIT_CONFIG_NOSYSTEM=1・GIT_ASKPASS と SSH_ASKPASS は渡さない。
    base_env = {"PATH": str(fakes.bin), "HOME": str(home), "XDG_CONFIG_HOME": str(xdg), "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_EXEC_PATH": str(fakes.exec_dir), "LC_ALL": "C"}
    missing = temp / "missing" / "dir"
    afile = temp / "a-file"
    afile.write_text("x\n")
    ctx = Context(temp, binary, python, fakes, shim, bare, work, missing, afile, home, base_env, real_git)
    git(ctx, "init", "-q", "--bare", str(bare))
    git(ctx, "init", "-q", "-b", BRANCH, str(work))
    for key, value in (("user.name", "r4n"), ("user.email", "r4n@example.invalid"), ("commit.gpgSign", "false")):
        git(ctx, "-C", str(work), "config", key, value)
    (work / "README.md").write_text("r4n\n")
    (work / ".claude" / "reviews").mkdir(parents=True)
    (work / ".claude" / "reviews" / "b.md").write_text("本文\n")
    git(ctx, "-C", str(work), "add", "README.md", ".claude/reviews/b.md")
    git(ctx, "-C", str(work), "commit", "-q", "-m", "r4n")
    git(ctx, "-C", str(work), "remote", "add", "origin", HTTPS_URL)
    # commit でない object を指す枝(refs/heads/tree-ref。git は枝に commit でない物を書かないので、ファイルで置く)。
    tree = git(ctx, "-C", str(work), "rev-parse", "HEAD^{tree}").decode().strip()
    (work / ".git" / "refs" / "heads" / "tree-ref").write_text(tree + "\n")
    # origin が手元の bare のパスだけの作業ツリー(PATH の無いケースは、これだけを使う)。
    local = temp / "work-local"
    git(ctx, "clone", "-q", "--no-local", str(work), str(local))
    git(ctx, "-C", str(local), "remote", "set-url", "origin", str(bare))
    git(ctx, "-C", str(local), "checkout", "-q", "-B", BRANCH, f"origin/{BRANCH}")
    ctx.work_local = local
    ctx.tree = tree
    ctx.initial = world_state(ctx)
    ctx.sha = head_sha(ctx)
    return ctx


def build_context(temp, binary, old_python_path):
    ctx = build_world(temp, binary)
    ctx.python = find_old_python(old_python_path, ctx.base_env)
    ctx.shim = build_shim(temp, ctx.python)
    return ctx


def world_state(ctx):
    """送り先の ref と、作業ツリーの設定(送ったか・追跡設定を書いたかの比較に使う)。"""
    refs = run_command([ctx.real_git, "-C", str(ctx.bare), "for-each-ref", "--format=%(refname) %(objectname)"],
                       cwd=str(ctx.temp), env=ctx.base_env, timeout=RUN_TIMEOUT).stdout
    return {"refs": refs.decode(), "config": (ctx.work / ".git" / "config").read_bytes().hex()}


def head_sha(ctx):
    return git(ctx, "-C", str(ctx.work), "rev-parse", "HEAD").decode().strip()


# ---------------------------------------------------------------- ケース

@dataclass
class Case:
    name: str
    group: str
    unit: int
    argv: list
    env: dict = field(default_factory=dict)
    stdin: str = "devnull"
    stdout: str = "pipe"
    stderr: str = "pipe"
    fault: str | None = None
    limits: tuple | None = None
    kind: str = "compare"
    rust_env: dict = field(default_factory=dict)
    expect: dict | None = None
    # 許可一覧に無い origin か、偽の ssh を指さない上書きのときの、送る前で必ず止まる形
    # ({"push_url_digest": <値>} か {"repo": <値>})。
    send_guard: dict | None = None
    # ケースの準備(初めの状態に戻した後に当てる関数。安全の確かめと各実行の前に呼ぶ)。
    prepare: object = None
    # PATH の形(build_fakes の paths の名前。none は PATH を渡さない)。
    path: str = "standard"
    # 偽の git の応答(命令の名前ごと。状態の JSON に書く。@MARK@ は待ちに入った印のファイル)。
    state: dict | None = None
    # 起動の前の信号の扱いと fd(launcher の ignore_sigint・block・keep_fd)。
    launch: dict | None = None
    # 信号を送るケースの送り方(pid・pid2・group)と信号の名前、群全体へ送るケースの回数。
    signal: tuple | None = None
    repeat: int = 1
    note: str = ""
    # 旧版の見える標準エラーの最後の行(群の意図した終わり方。単位 2 から必須。全体が一致すること)。
    last: str | None = None
    # 偽の git の呼出しの命令の並び(path が fake-git か search のケースは必須。旧版と Rust の両方で照らす)。
    git_calls: tuple | None = None


@dataclass
class Result:
    code: int
    stdout: bytes
    stderr: bytes
    calls: list
    state: dict
    timed_out: bool = False
    # 親が終わった後も残った偽の道具と孫(役の名前の並び)。
    residue: list = field(default_factory=list)
    # 信号を送ってから親が終わるまでの秒(信号を送るケースだけ)。
    waited: float | None = None


def resolve(ctx, value):
    if isinstance(value, bytes):
        return value
    marks = {"@WORK_LOCAL@": str(ctx.work_local), "@WORK@": str(ctx.work), "@MISSING@": str(ctx.missing),
             "@FILE@": str(ctx.afile), "@SHA@": ctx.sha, "@TREE@": ctx.tree, "@GH@": str(ctx.fakes.gh),
             "@TEMP@": str(ctx.temp)}
    for mark, replacement in marks.items():
        value = value.replace(mark, replacement)
    return value


def case_env(ctx, case):
    """子の環境を一から作る(基準の環境に、ケースが与えた変数だけを足すか外す)。PATH はケースの形の値にする。"""
    env = dict(ctx.base_env)
    if case.path == "none":
        env.pop("PATH")
    elif case.path in ctx.fakes.paths:
        env["PATH"] = ctx.fakes.paths[case.path]
    else:
        raise Failure(f"{case.name}: 未知の PATH の形 {case.path}")
    for key, value in case.env.items():
        if key not in CASE_ENV_ALLOWED and not GIT_CONFIG_PAIR.fullmatch(key) and not BIG_ENV.fullmatch(key):
            raise Failure(f"{case.name}: 比較の前提の外の変数をケースが子に与えようとした: {key}")
        if value is None:
            env.pop(key, None)
        else:
            env[key] = resolve(ctx, value)
    return env


def check_reserved(case, env, side):
    found = [name for name in RESERVED if name in env]
    if found:
        raise Failure(f"{case.name}: 検査用の名前が{side}のケースの環境にある: {found}")


class SafetyParser(argparse.ArgumentParser):
    """旧版(publish-guard.py:301-313)と同じ 13 個の引数の parser。安全の確かめで実効値を読むだけに使う
    (何も書かず、誤りと help では例外にして止める)。"""

    class Stop(Exception):
        """旧版は argparse で止まる(送りに届かない)。"""

    def _print_message(self, message, file=None):
        pass

    def exit(self, status=0, message=None):
        raise SafetyParser.Stop()

    def error(self, message):
        raise SafetyParser.Stop()


def effective_args(argv):
    """旧版の argparse が読む実効値(前方一致・繰り返し・`=` の形を含む)。旧版が argparse で止まる形なら None。"""
    parser = SafetyParser(prog="publish-guard.py", exit_on_error=False)
    for name, required in (("--dir", True), ("--sha", True), ("--branch", True), ("--repo", False),
                           ("--base", False), ("--config-digest", True), ("--body-file", False), ("--title", False)):
        parser.add_argument(name, required=required)
    parser.add_argument("--gh", default="gh")
    parser.add_argument("--set-upstream", action="store_true")
    parser.add_argument("--push-only", action="store_true")
    parser.add_argument("--push-url-digest")
    texts = [arg.decode("utf-8", "surrogateescape") if isinstance(arg, bytes) else arg for arg in argv]
    try:
        namespace, extras = parser.parse_known_args(texts)
    except (SafetyParser.Stop, argparse.ArgumentError):
        return None
    return None if extras else namespace


def from_child(ctx, value):
    """子の作業ディレクトリ(ctx.temp)から見たパス(子は相対のパスを、そこから解く)。"""
    return value if os.path.isabs(value) else os.path.join(str(ctx.temp), value)


HTTPS_FORM = re.compile(r"^https://(?:[^@/]+@)?(?P<host>[A-Za-z0-9.-]+)/(?P<owner>[A-Za-z0-9._-]+)/"
                        r"(?P<repo>[A-Za-z0-9._-]+)/?$")
SSH_FORM = re.compile(r"^(?:ssh://(?:(?P<user>[^@/:]+)@)?(?P<host>[A-Za-z0-9.-]+)/|(?:(?P<user2>[^@/:]+)@)?"
                      r"(?P<host2>[A-Za-z0-9.-]+):)(?P<owner>[A-Za-z0-9._-]+)/(?P<repo>[A-Za-z0-9._-]+)/?$")


def trusted_repo_upper_bound(url):
    """origin-repo.py が repo に返しうる値(TLS と ssh の設定を見ずに、通しうる側で決める)。"""
    found = HTTPS_FORM.match(url)
    if found:
        repo = found.group("repo")
        repo = repo[:-4] if repo.endswith(".git") else repo
        return f"{found.group('host').lower()}/{found.group('owner')}/{repo}"
    found = SSH_FORM.match(url)
    if found:
        user = found.group("user") or found.group("user2")
        host = (found.group("host") or found.group("host2")).lower()
        if user == "git" and host == "github.com":
            repo = found.group("repo")
            repo = repo[:-4] if repo.endswith(".git") else repo
            return f"github.com/{found.group('owner')}/{repo}"
    return None


def read_urls(ctx, directory, env, push):
    """`git -C <フォルダ> remote get-url [--push] --all origin`(ケースと同じ環境)。失敗なら None。"""
    args = [ctx.real_git, "-C", directory, "remote", "get-url", *(["--push"] if push else []), "--all", "origin"]
    done = run_command(args, cwd=str(ctx.temp), env=env, timeout=RUN_TIMEOUT)
    if done.returncode != 0:
        return None
    return [line for line in done.stdout.decode("utf-8", "surrogateescape").splitlines() if line]


def config_fingerprint(ctx, directory, env):
    """子の git が読む設定のファイルの中身の SHA-256(確かめた状態と、起動する時の状態が同じかを見る)。"""
    done = run_command([ctx.real_git, "-C", directory, "rev-parse", "--path-format=absolute", "--git-dir",
                        "--git-common-dir"], cwd=str(ctx.temp), env=env, timeout=RUN_TIMEOUT)
    paths = []
    if done.returncode == 0:
        git_dir, common = (done.stdout.decode("utf-8", "surrogateescape").splitlines() + ["", ""])[:2]
        paths += [os.path.join(common, "config"), os.path.join(git_dir, "config.worktree")]
    if "GIT_CONFIG_GLOBAL" in env:
        paths.append(env["GIT_CONFIG_GLOBAL"])
    else:
        paths += [os.path.join(env.get("HOME", ""), ".gitconfig"),
                  os.path.join(env.get("XDG_CONFIG_HOME", ""), "git", "config")]
    digest = hashlib.sha256(done.stdout + bytes([done.returncode & 0xFF]))
    for path in paths:
        digest.update(os.fsencode(path) + b"\0")
        try:
            digest.update(Path(path).read_bytes())
        except OSError as error:
            digest.update(f"<{error.errno}>".encode())
        digest.update(b"\0")
    return digest.hexdigest()


def check_send_guard(case, args, push_urls, reason):
    """送る前で必ず止まる形(実効値で確かめる)。push_urls は本当の push URL(読めなければ空)。"""
    guard = case.send_guard
    if not guard:
        raise Failure(f"{case.name}: {reason}。送る前で必ず止まる形(send_guard)が無いので、旧版も Rust も起動しない")
    if "push_url_digest" in guard:
        value = args.push_url_digest
        if not args.push_only or value != guard["push_url_digest"]:
            raise Failure(f"{case.name}: {reason}。push-only の違う --push-url-digest の形でない")
        for url in push_urls:
            if "sha256:" + hashlib.sha256(url.encode("utf-8", "surrogateescape")).hexdigest() == value:
                raise Failure(f"{case.name}: {reason}。--push-url-digest が本当の push URL の値と同じ(送りに届く)")
        return
    if "repo" in guard:
        value = args.repo
        if args.push_only or value != guard["repo"]:
            raise Failure(f"{case.name}: {reason}。PR の経路の --repo の不一致の形でない")
        for url in push_urls:
            if trusted_repo_upper_bound(url) == value:
                raise Failure(f"{case.name}: {reason}。--repo が push URL の判定の値と同じになりうる(送りに届く)")
        return
    raise Failure(f"{case.name}: 未知の send_guard: {guard}")


def safety(ctx, case, env, argv):
    """送らない代役と安全の確かめ。旧版も Rust も起動する前に、子が見る状態(restore_world と準備の後)で当てる。

    戻り値は、確かめたフォルダごとの設定の確認値(起動する直前に、同じであることを execute が確かめる)。
    """
    check_reserved(case, env, "旧版と Rust")
    for name in SHIM_KEYS:
        if name in env:
            raise Failure(f"{case.name}: 差し込みの変数がケースの環境にある: {name}")
    path = env.get("PATH")
    path_free = "PATH" not in env
    if path_free:
        # PATH の無いケース(旧 subprocess は /bin:/usr/bin で探す): 送り先が手元の bare だけの作業ツリーに限る
        # (下の --dir の確かめで、origin の URL がすべて bare のパスであることを求める)。既定の gh を /bin:/usr/bin で
        # 探さないよう、`--gh` に偽の gh を明示で渡すか、push-only であることも求める。
        if (case.send_guard or {}).get("path_free") is not True:
            raise Failure(f"{case.name}: PATH の無いケースは send_guard の path_free が要る")
        check_path_free_gh(ctx, case, argv)
        path = os.defpath
    else:
        for tool, fake in (("gh", ctx.fakes.path_gh), ("ssh", ctx.fakes.ssh)):
            found = shutil.which(tool, path=path)
            if found is None or os.path.realpath(found) != os.path.realpath(fake):
                raise Failure(f"{case.name}: PATH で見つかる {tool} が偽物でない: {found}")
    remote = Path(env.get("GIT_EXEC_PATH", "")) / "git-remote-https"
    try:
        marked = REMOTE_MARK in remote.read_text().splitlines()
    except (OSError, UnicodeDecodeError):
        marked = False
    if not marked:
        raise Failure(f"{case.name}: GIT_EXEC_PATH の git-remote-https に目印の行が無い")
    args = effective_args(argv)
    # 旧版が argparse で止まる形(args が None)でも、確かめを飛ばさない。前方一致と `=` の形で `--gh`・`--dir` に
    # なりうる値をすべて拾い、実効値と合わせて確かめる(検査入口の argparse が誤って受け付けても送らないため)。
    # 既定の `gh` も確かめる。PATH の無いケースだけは、既定の `gh` を /bin:/usr/bin で探すことになるが、その --dir は
    # origin が手元の bare だけなので PR の経路は確かめの子で止まり、gh を起動しない(check_path_free で確かめる)。
    gh_values = option_candidates(argv, "--gh") + ([] if path_free else ["gh"])
    dir_values = option_candidates(argv, "--dir")
    if args is not None:
        explicit = bool(option_candidates(argv, "--gh"))
        gh_values += [args.gh] if explicit or not path_free else []
        dir_values += [args.dir]
    for gh in dict.fromkeys(value for value in gh_values if isinstance(value, str) and value):
        target = from_child(ctx, gh) if "/" in gh else shutil.which(gh, path=path)
        allowed_gh = {os.path.realpath(item) for item in (ctx.fakes.gh, ctx.fakes.path_gh, *ctx.fakes.launch_fakes)}
        if target and os.path.isfile(target) and os.access(target, os.X_OK) and \
                os.path.realpath(target) not in allowed_gh:
            raise Failure(f"{case.name}: --gh になりうる値が、偽の gh でない実行ファイルを指す: {gh}")
    checked = {}
    for value in dict.fromkeys(value for value in dir_values if isinstance(value, str) and value):
        # `--dir=--` の [] と空の値は、旧版の os.path.isdir が TypeError か偽にする(子を起動しない)。
        directory = from_child(ctx, value)
        if os.path.isdir(os.fsencode(directory)) and directory not in checked:
            if path_free:
                check_path_free(ctx, case, env, directory)
            checked[directory] = check_directory(ctx, case, env, args, directory)
    return checked


def check_path_free_gh(ctx, case, argv):
    """PATH の無いケースは、実効値が push-only か、`--gh` になりうる値がすべて偽の gh(@GH@)で、明示で渡したこと。"""
    args = effective_args(argv)
    if args is None:
        raise Failure(f"{case.name}: PATH の無いケースは、旧版の argparse を通る形にする")
    values = option_candidates(argv, "--gh")
    fake = os.path.realpath(ctx.fakes.gh)
    explicit = bool(values) and all(os.path.isabs(value) and os.path.realpath(value) == fake
                                    for value in values + [args.gh])
    if not (args.push_only or explicit):
        raise Failure(f"{case.name}: PATH の無いケースは、--gh に偽の gh を明示で渡すか push-only にする")


def check_path_free(ctx, case, env, directory):
    """PATH の無いケースの --dir は、origin の URL がすべて手元の bare のパスであること(送っても手元に届く)。"""
    bare = {str(ctx.bare), os.path.realpath(ctx.bare)}
    urls = [read_urls(ctx, directory, env, push) for push in (False, True)]
    if any(found is None or not found or any(url not in bare for url in found) for found in urls):
        raise Failure(f"{case.name}: PATH の無いケースの --dir の origin が、手元の bare のパスだけでない: {directory}")


def option_candidates(argv, option):
    """argv のうち、`option`(`--dir`・`--gh`)の値になりうる字面。2 文字目の `-` の後に 1 文字以上の前方一致
    (`--d`・`--g` から)と、`=` で付けた形と、次の引数の形を、旧版の argparse の結果に関わらずすべて拾う。"""
    texts = [arg.decode("utf-8", "surrogateescape") if isinstance(arg, bytes) else arg for arg in argv]
    found = []
    for index, text in enumerate(texts):
        name, eq, value = text.partition("=")
        if len(name) >= 3 and option.startswith(name):
            if eq:
                found.append(value)
            elif index + 1 < len(texts):
                found.append(texts[index + 1])
    return found


def check_directory(ctx, case, env, args, directory):
    """`--dir` になりうるフォルダ 1 つの確かめ(許可一覧・ssh を上書きする設定・送る前に止まる形)。設定の確認値を返す。"""
    def require_guard(push_urls, reason):
        if args is None:
            raise Failure(f"{case.name}: {reason}。旧版は argparse で止まる形で、送る前に止まる形を実効値で確かめられないので、"
                          "旧版も Rust も起動しない")
        check_send_guard(case, args, push_urls, reason)

    allowed = {str(ctx.bare), os.path.realpath(ctx.bare), HTTPS_URL, SCP_URL}
    fetch_urls = read_urls(ctx, directory, env, False)
    push_urls = read_urls(ctx, directory, env, True)
    if fetch_urls is None or push_urls is None:
        require_guard(push_urls or [], "origin の URL を読めない")
    elif [url for url in fetch_urls + push_urls if url not in allowed]:
        require_guard(push_urls, "origin の URL が許可一覧に無い")
    done = run_command([ctx.real_git, "-C", directory, "config", "--get", "core.sshCommand"], cwd=str(ctx.temp),
                       env=env, timeout=RUN_TIMEOUT)
    if done.returncode not in (0, 1):
        require_guard(push_urls or [], "core.sshCommand を読めない")
    ssh_command = done.stdout.decode("utf-8", "surrogateescape").strip() if done.returncode == 0 else ""
    overrides = [value for value in (env.get("GIT_SSH_COMMAND"), env.get("GIT_SSH"), ssh_command) if value]
    if any(value not in (str(ctx.fakes.ssh), os.path.realpath(ctx.fakes.ssh)) for value in overrides):
        if "push_url_digest" not in (case.send_guard or {}):
            raise Failure(f"{case.name}: ssh を上書きする設定が偽の ssh を指さない。push-only の違う "
                          "--push-url-digest の形でないので、旧版も Rust も起動しない")
        require_guard(push_urls or [], "ssh を上書きする設定が偽の ssh を指さない")
    return config_fingerprint(ctx, directory, env)


# ---------------------------------------------------------------- 実行

LAUNCH = r'''
import json, os, signal, sys
spec = json.loads(sys.argv[1])
argv = [os.fsencode(arg) for arg in sys.argv[2:]]
for name in ("SIGPIPE", "SIGXFSZ", "SIGINT"):
    signal.signal(getattr(signal, name), signal.SIG_DFL)
if spec.get("ignore_sigint"):
    signal.signal(signal.SIGINT, signal.SIG_IGN)
if spec.get("block"):
    signal.pthread_sigmask(signal.SIG_BLOCK, [getattr(signal, name) for name in spec["block"]])
if "keep_fd" in spec:
    kept = os.open(os.devnull, os.O_RDONLY)
    os.dup2(kept, spec["keep_fd"], inheritable=True)
    os.close(kept)
for fd_text, target in sorted(spec.get("redirect", {}).items()):
    fd = int(fd_text)
    if target is None:
        os.close(fd)
        continue
    if target == "directory":
        new = os.open(spec["directory"], os.O_RDONLY | os.O_DIRECTORY)
    elif target == "null":
        new = os.open(os.devnull, os.O_RDWR)
    elif target == "full":
        new = os.open("/dev/full", os.O_WRONLY)
    elif target == "broken":
        read_end, new = os.pipe()
        os.close(read_end)
    elif target.startswith("tty:"):
        new = os.open(target[4:], os.O_RDWR | os.O_NOCTTY)
    else:
        raise SystemExit("r4n: 未知の行き先 " + target)
    if new != fd:
        os.dup2(new, fd)
        os.close(new)
env = {bytes.fromhex(key): bytes.fromhex(value) for key, value in spec["env"]}
os.execve(argv[0], argv, env)
'''


def redirect_spec(case, side):
    """標準入出力の付け替え(launcher の指定)。closed-fd の旧版は、閉じる代わりに /dev/null にする(08:55 の決定)。
    標準入力の既定は /dev/null、標準出力と標準エラーの既定はパイプ(run_command のまま)。"""
    redirect = {}
    for fd, spec in ((0, case.stdin), (1, case.stdout), (2, case.stderr)):
        if (fd == 0 and spec == "devnull") or (fd > 0 and spec == "pipe"):
            continue
        if spec == "closed":
            redirect[str(fd)] = "null" if side == "old" else None
        elif spec == "devfull":
            redirect[str(fd)] = "full"
        elif spec == "broken":
            redirect[str(fd)] = "broken"
        elif spec == "directory":
            redirect[str(fd)] = "directory"
        elif spec.startswith("pty:"):
            redirect[str(fd)] = "pty"
        else:
            raise Failure(f"{case.name}: 未知の標準入出力の指定 {spec}")
    return redirect


def prepare_world(ctx, case):
    """送り先と作業ツリーの設定を初めの状態に戻し、ケースの準備(あれば)を当てる。安全の確かめと各実行の前に呼ぶ。"""
    restore_world(ctx)
    if case.prepare is not None:
        case.prepare(ctx)


def launch_parts(ctx, case, side, env, argv, checked, fault):
    """1 回の起動の準備(状態の確かめ・偽の git の応答・故障・上限・fd の付け替え・信号の扱い)。

    戻り値は (起動の argv, 起動の環境, 疑似端末の組)。launcher を使うときは、本体の環境は spec で渡す。
    """
    prepare_world(ctx, case)
    for directory, fingerprint in (checked or {}).items():
        if config_fingerprint(ctx, directory, env) != fingerprint:
            raise Failure(f"{case.name}/{side}: 安全の確かめの後に、git の設定が変わった: {directory}")
    ctx.fakes.clear()
    for item in ctx.fakes.procs.iterdir():
        item.unlink()
    mark = ctx.temp / "marks" / "mark"
    mark.parent.mkdir(exist_ok=True)
    mark.unlink(missing_ok=True)
    if case.state is not None:
        text = json.dumps(case.state).replace("@MARK@", str(mark)).replace("@SHA_HEX@", ctx.sha.encode().hex())
        ctx.fakes.git_state.write_text(text)
    fault = case.fault if fault is ... else fault
    if side == "old":
        tree = legacy_tree(ctx.temp, case.limits)
        command = [ctx.python.path, str(tree / "publish-guard.py"), *argv]
        if fault:
            env = dict(env, **shim_env(ctx, fault))
    else:
        command = [ctx.binary, *argv]
        env = dict(env, **case.rust_env)
        if fault:
            env["R4N_FAULT"] = fault
        if case.limits is not None:
            env["R4N_TEST_LIMITS"] = ",".join(case.limits)
    redirect = redirect_spec(case, side)
    masters = []
    if any(target == "pty" for target in redirect.values()):
        columns = int(case.stdout.split(":", 1)[1])
        master, slave = pty.openpty()
        fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", 24, columns, 0, 0))
        masters.append((master, slave))
        redirect = {fd: (f"tty:{os.ttyname(slave)}" if target == "pty" else target)
                    for fd, target in redirect.items()}
    launcher_env = env
    if redirect or case.launch:
        spec = {"redirect": redirect, "directory": str(ctx.temp), **(case.launch or {}),
                "env": [[os.fsencode(key).hex(), os.fsencode(value).hex()] for key, value in env.items()]}
        command = [sys.executable, "-I", "-c", LAUNCH, json.dumps(spec), *command]
        # 起動の補助は、差し込みの変数を受け取らない(本体へは spec の環境で渡す)。
        launcher_env = {key: value for key, value in env.items() if key not in SHIM_KEYS}
        launcher_env.setdefault("PATH", os.defpath)
    return [os.fsencode(item) if isinstance(item, str) else item for item in command], launcher_env, masters


def read_terminal(case, side, masters, sink, done_event, notes, stdout):
    if not masters:
        return stdout
    if not done_event.is_set():
        raise Failure(f"{case.name}/{side}: 疑似端末を読み切れない({notes[0] if notes else '理由なし'})")
    return b"".join(sink)


def residue(ctx):
    """偽の道具と孫のうち、親が終わった後も残るもの(役の名前の並び)。数えた後に support_proc で片付ける。"""
    records = sorted(ctx.fakes.procs.glob("*.json"))
    left = []
    for path in records:
        value = support_proc.read_record(path)
        try:
            role = json.loads(path.read_text()).get("role", "tool")
        except (OSError, ValueError):
            role = "tool"
        if value is not None and not support_proc.wait_absent(value[0], timeout=1.0):
            left.append(role)
    remaining = support_proc.cleanup(ctx.temp, records=records)
    if remaining:
        raise Failure(f"偽の道具と孫を片付けられない: {remaining}")
    for path in records:
        path.unlink(missing_ok=True)
    return sorted(left)


def execute(ctx, case, side, env, argv, checked=None, fault=...):
    """1 回の実行(旧版か Rust)。run_command で起動し、必要なら launcher で fd と信号の扱いを付け替える。

    checked は安全の確かめが返した、フォルダごとの設定の確認値。起動の直前に同じであることを確かめる
    (確かめた状態と、子が見る状態を同じにする)。fault は故障の規則(既定はケースの規則)。
    """
    command, launcher_env, masters = launch_parts(ctx, case, side, env, argv, checked, fault)
    stop = threading.Event()
    sink, notes, done_event, reader = [], [], threading.Event(), None
    if masters:
        reader = threading.Thread(target=read_pty, args=(masters[0][0], masters[0][1], sink, stop, done_event, notes),
                                  daemon=True)
        reader.start()
    try:
        done = run_command(command, cwd=str(ctx.temp), env=launcher_env, timeout=RUN_TIMEOUT)
    finally:
        stop.set()
        if reader is not None:
            reader.join(timeout=60)
        for master, slave in masters:
            if reader is None or not reader.is_alive():
                os.close(master)
                os.close(slave)
    stdout = read_terminal(case, side, masters, sink, done_event, notes, done.stdout)
    if done.timed_out:
        raise Failure(f"{case.name}/{side}: {RUN_TIMEOUT} 秒で終わらない")
    calls = ctx.fakes.read()
    return Result(done.returncode, stdout, done.stderr, calls, world_state(ctx), residue=residue(ctx))


SIGNALS = {"SIGINT": signal.SIGINT, "SIGTERM": signal.SIGTERM}


def execute_signal(ctx, case, side, env, argv, checked=None):
    """信号を送るケースの 1 回の実行。

    設計の「参考実装」の比較器の行の例外 (1)(2) の形: `subprocess.Popen(start_new_session=True)` で起動し、偽の git が
    待ちに入った印のファイルを待ってから、試す処理の pid へ `os.kill` で送る(pid2 は 0.05 秒の後にもう 1 回)。
    群全体へ送る(group)ときだけ、試す処理の群へ `os.killpg` で送る。片付けは support_proc.cleanup で行う。
    """
    how, name = case.signal
    command, launcher_env, masters = launch_parts(ctx, case, side, env, argv, checked, ...)
    if masters:
        raise Failure(f"{case.name}: 信号を送るケースは疑似端末を使わない")
    mark = ctx.temp / "marks" / "mark"
    process = subprocess.Popen(command, cwd=str(ctx.temp), env=launcher_env, start_new_session=True,
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + RUN_TIMEOUT
        while not mark.exists():
            if process.poll() is not None or time.monotonic() > deadline:
                raise Failure(f"{case.name}/{side}: 偽の git が待ちに入らない")
            time.sleep(0.005)
        number = SIGNALS[name]
        sent = time.monotonic()
        if how == "group":
            os.killpg(process.pid, number)
        else:
            os.kill(process.pid, number)
            if how == "pid2":
                time.sleep(0.05)
                try:
                    os.kill(process.pid, number)
                except ProcessLookupError:
                    pass
        stdout, stderr = process.communicate(timeout=RUN_TIMEOUT)
        waited = time.monotonic() - sent
    finally:
        if process.poll() is None:
            support_proc.cleanup(ctx.temp, children=[process])
    calls = ctx.fakes.read()
    return Result(process.returncode, stdout, stderr, calls, world_state(ctx), residue=residue(ctx), waited=waited)


def waited_class(seconds):
    """信号から親が終わるまでの時間の、ゆるい区分(0.24 秒未満・0.24〜2 秒・それより長い)。"""
    if seconds < 0.24:
        return "0.24 秒未満"
    return "0.24〜2 秒" if seconds < 2.0 else "2 秒より長い"


def restore_world(ctx):
    """送り先と作業ツリーの設定を、初めの状態に戻す(前の実行が送ったときだけ)。"""
    if world_state(ctx) == ctx.initial:
        return
    shutil.rmtree(ctx.bare)
    git(ctx, "init", "-q", "--bare", str(ctx.bare))
    (ctx.work / ".git" / "config").write_bytes(bytes.fromhex(ctx.initial["config"]))
    if world_state(ctx) != ctx.initial:
        raise Failure("送り先と作業ツリーの設定を初めの状態に戻せない")


# ---------------------------------------------------------------- 正規化と比べ方

def path_map(ctx):
    names = {}
    for directory in ctx.python.dirs:
        for relative in STDLIB_SHA256:
            names[os.path.join(directory, relative).encode()] = os.path.basename(relative).encode()
    for tree in (ctx.temp / "legacy").glob("*/skills/ship-task/scripts"):
        for name in LEGACY_NAMES:
            for form in (str(tree / name), os.path.realpath(tree / name)):
                names[form.encode()] = name.encode()
    return names


def normalize_old(ctx, case, data):
    """旧版の呼出履歴の File 欄の、旧スクリプトと本家の標準ライブラリのパスだけを固定名にする。"""
    names = path_map(ctx)

    def replace(found):
        path = found.group(1)
        if path not in names:
            raise Failure(f"{case.name}: 旧版の呼出履歴に、固定名に対応づけられないパスがある: {path!r}")
        return b'  File "' + names[path] + b'", line ' + found.group(2) + b", in " + found.group(3)

    text = FILE_LINE.sub(replace, data)
    if text.count(b'  File "') != len(FILE_LINE.findall(text)):
        raise Failure(f"{case.name}: 旧版の呼出履歴の File 欄が途中で切れている(この単位の決まりの外)")
    return text


def mask_thread(case, side, data):
    """起動の失敗の `Current thread 0x<値>` の値は、位置と形式だけを比べる(2026-11-11 17:45 の決定)。"""
    for found in THREAD_RE.finditer(data):
        if len(found.group(1)) != 16:
            raise Failure(f"{case.name}/{side}: Current thread の値が 16 桁の 16 進でない: {found.group(0)!r}")
    return THREAD_RE.sub(b"Current thread 0x@THREAD@ (most recent call first):", data)


def first_difference(left, right):
    for index, (a, b) in enumerate(zip(left, right)):
        if a != b:
            return index
    return min(len(left), len(right))


def describe(name, left, right):
    at = first_difference(left, right)
    return (f"{name} が違う({at} バイト目から)。旧版 {left[max(0, at - 60):at + 120]!r} / "
            f"Rust {right[max(0, at - 60):at + 120]!r}")


def stderr_view(case, data):
    """比べる標準エラー。SIGINT のケースは、呼出履歴の最初の行と最後の行だけ(2026-11-11 22:31 の決定)。"""
    if case.signal is not None and case.signal[1] == "SIGINT":
        lines = data.rstrip(b"\n").split(b"\n")
        return (lines[0], lines[-1]) if data else (b"", b"")
    return data


def compare(case, old, rust, notes=None):
    """旧版(正規化の後)と Rust の結果が全部一致するか。違えば Failure。"""
    problems = []
    if old.code != rust.code:
        problems.append(f"終了値が違う(旧版 {old.code}・Rust {rust.code})")
    if old.stdout != rust.stdout:
        problems.append(describe("標準出力", old.stdout, rust.stdout))
    old_err, rust_err = stderr_view(case, old.stderr), stderr_view(case, rust.stderr)
    if old_err != rust_err:
        if isinstance(old_err, bytes):
            problems.append(describe("標準エラー", old_err, rust_err))
        else:
            problems.append(f"標準エラーの最初と最後の行が違う(旧版 {old_err!r}・Rust {rust_err!r})")
    old_calls, rust_calls = strip_calls(old.calls, notes, "旧版"), strip_calls(rust.calls, notes, "Rust")
    if old_calls != rust_calls:
        problems.append(f"偽の道具の呼出しが違う(旧版 {len(old_calls)} 件・Rust {len(rust_calls)} 件。"
                        f"{first_call_difference(old_calls, rust_calls)})")
    if old.state != rust.state:
        problems.append("送り先の ref か作業ツリーの設定が違う")
    if old.residue != rust.residue:
        problems.append(f"親が終わった後に残る物が違う(旧版 {old.residue}・Rust {rust.residue})")
    if problems:
        raise Failure(f"{case.name}: " + " / ".join(problems))


def first_difference_of(old, rust):
    for index, (left, right) in enumerate(zip(old, rust)):
        if left != right:
            keys = sorted(key for key in set(left) | set(right) if left.get(key) != right.get(key))
            return index, keys
    return min(len(old), len(rust)), []


def first_call_difference(old, rust):
    index, keys = first_difference_of(old, rust)
    return f"{index} 件目の {keys}"


CF_ENCODING = b"__CF_USER_TEXT_ENCODING"


def strip_calls(calls, notes=None, side=""):
    """偽の道具の記録のうち、実行ごとに変わる pid を外し、子の環境を並びによらない集合にしたもの
    (2026-11-11 22:31 の決定)。Mac の旧版の処理系が足す `__CF_USER_TEXT_ENCODING` だけは外して記録する(02:41)。"""
    out = []
    for call in calls:
        item = {key: value for key, value in call.items() if key != "pid"}
        if "env" in item:
            kept = []
            for entry in item["env"]:
                raw = bytes.fromhex(entry)
                if MAC and raw.split(b"=", 1)[0] == CF_ENCODING:
                    if notes is not None:
                        notes.append(f"{side}の子の環境の {raw.decode(errors='backslashreplace')} を外した(02:41)")
                    continue
                kept.append(entry)
            item["env"] = sorted(kept)
        out.append(item)
    return out


def expected_fixed(case, rust):
    """検査入口だけの固定期待(群 timeout-limits)。"""
    expect = case.expect
    problems = []
    if rust.code != expect["code"]:
        problems.append(f"終了値 {rust.code}(期待 {expect['code']})")
    if rust.stdout != expect["stdout"]:
        problems.append(f"標準出力 {rust.stdout[:200]!r}(期待 {expect['stdout'][:200]!r})")
    if rust.stderr != expect["stderr"]:
        problems.append(f"標準エラー {rust.stderr[:300]!r}(期待 {expect['stderr'][:300]!r})")
    if rust.calls:
        problems.append(f"子を起動した({len(rust.calls)} 件)")
    if problems:
        raise Failure(f"{case.name}: 固定期待と違う: " + " / ".join(problems))


# ---------------------------------------------------------------- 旧版が止まる段の単位

def message_units(stderr):
    """標準エラーの最後の行に当たる旧版の文の単位の集合(当たらなければ None)。"""
    lines = stderr.decode("utf-8", "replace").rstrip("\n").split("\n")
    last = lines[-1] if lines else ""
    for parts, units in MESSAGE_UNITS.items():
        if len(parts) == 1 and last == parts[0]:
            return set(units)
        if len(parts) == 2 and last.startswith(parts[0]) and last.endswith(parts[1]):
            return set(units)
    return None


def classify(result):
    """旧版の、標準出力と標準エラーが見える実行の結果から、止まった段の単位の集合を決める。"""
    stdout, stderr = result.stdout, result.stderr
    if b"Fatal Python error:" in stderr:
        return {1}
    if result.code == 0 and stdout.replace(b"\r\n", b"\n").startswith(b"usage: publish-guard.py"):
        return {1}
    if stderr.startswith(b"usage: publish-guard.py") or b"\npublish-guard.py: error: " in stderr:
        return {1}
    if b"Traceback (most recent call last):" in stderr:
        frames = FILE_LINE.findall(stderr)
        if frames and all(name in (b"argparse.py", b"genericpath.py") or (name == b"publish-guard.py" and int(line)
                          in UNIT1_LEGACY_LINES) for name, line, _ in frames):
            return {1}
    if b"Traceback (most recent call last):" in stderr:
        unit = traceback_unit(stderr)
        if unit is not None:
            return {unit}
    found = message_units(stderr)
    if found is not None:
        if result.calls and any(call.get("name") == "gh" for call in result.calls):
            return found & {5}
        called = calls_unit(result.calls)
        if called is not None and len(found) > 1:
            return found & {called}
        return found
    if result.code == 0 and stdout == b"PUSH_ONLY\n":
        return {4}
    if result.code == 0 and stdout.startswith(b"https://"):
        return {5}
    return set()


# 旧版の関数の行の範囲と、そこで止まる段の単位(呼出履歴のいちばん内側の、補助でない旧版の行で決める)。
LEGACY_RANGES = ((54, 80, None), (83, 103, 2), (106, 147, 3), (149, 171, 4), (174, 265, 5), (269, 274, 2),
                 (275, 276, 3), (277, 281, 4), (282, 286, 2), (288, 289, 3), (290, 294, 4), (295, 297, 5),
                 (300, 320, 1))


def legacy_line_unit(line):
    for start, end, unit in LEGACY_RANGES:
        if start <= line <= end:
            return unit
    return None


def traceback_unit(stderr):
    """呼出履歴(最後の段)のうち、いちばん内側の、補助(run・git・tool)でない旧版の行の単位。"""
    last = stderr.rsplit(b"Traceback (most recent call last):", 1)[-1]
    unit = None
    for name, line, _ in FILE_LINE.findall(last):
        if name == b"publish-guard.py":
            found = legacy_line_unit(int(line))
            if found is not None:
                unit = found
    return unit


def git_words(args):
    """偽の git が記録した 1 回の呼出しの、大域の指定(-C <フォルダ>・-c <設定>・- で始まる指定)の後の命令と残り。"""
    words = [bytes.fromhex(arg).decode("utf-8", "surrogateescape") for arg in args]
    index = 0
    while index < len(words) and (words[index].startswith("-") or (index and words[index - 1] in ("-C", "-c"))):
        index += 1
    return (words[index], words[index + 1:]) if index < len(words) else ("", [])


def git_subcommands(calls):
    """偽の git の呼出しの記録(記録係が書いた行)の命令の並び。"""
    return [git_words(call["args"])[0] for call in calls if call.get("name") == "git" and "args" in call]


def git_call_unit(args):
    """偽の git が記録した 1 回の呼出しの単位(旧版のどの段の git か)。"""
    sub, rest = git_words(args)
    if (sub == "rev-parse" and "--verify" in rest) or sub == "cat-file":
        return 2
    if sub == "push" or (sub == "config" and "--replace-all" in rest):
        return 4
    return 3


def calls_unit(calls):
    """偽の git の呼出しの記録から、最後に起動した git の単位(記録が無ければ None)。"""
    units = [git_call_unit(call["args"]) for call in calls if call.get("name") == "git" and "args" in call]
    return units[-1] if units else None


def last_line(stderr):
    lines = stderr.decode("utf-8", "replace").rstrip("\n").split("\n")
    return lines[-1] if lines else ""


def check_last(case, result):
    """単位 2 から後のケースは、旧版の見える標準エラーの最後の行が、ケースに書いた意図した終わり方と全体で一致すること
    (止まる段の単位だけで受け入れない。偽の道具が動かずに別の文で止まった実行を合格にしない)。"""
    if case.unit < 2:
        return
    if case.last is None:
        raise Failure(f"{case.name}: 単位 2 から後のケースは、旧版の標準エラーの最後の行(last)を持つ")
    found = last_line(result.stderr)
    if found != case.last:
        raise Failure(f"{case.name}: 旧版の標準エラーの最後の行が、ケースの意図した終わり方と違う(期待 {case.last!r}・"
                      f"実際 {found!r})")


FAKE_GIT_PATHS = ("fake-git", "search")


def check_git_calls(case, result, side):
    """偽の git を使うケースは、旧版と Rust のどちらにも、ケースに書いた命令の並びの git の呼出しの記録があること
    (記録係が動かずに呼出しが 0 件のまま合格しない)。記録には信号の扱い・mask・fd があること。"""
    if case.git_calls is None:
        if case.path in FAKE_GIT_PATHS:
            raise Failure(f"{case.name}: 偽の git を使うケースは、期待する git の呼出し(git_calls)を持つ")
        return
    found = git_subcommands(result.calls)
    if found != list(case.git_calls):
        raise Failure(f"{case.name}/{side}: 偽の git の呼出しが期待と違う(期待 {list(case.git_calls)}・実際 {found})")
    require_recorded_state(case, result)


def visible(case):
    return case.stdout == "pipe" and case.stderr == "pipe" and not case.fault and case.stdin in ("devnull",)


def verify_unit(ctx, case, env, argv, old, checked=None):
    """ケースに書いた「旧版が止まる段の単位」が、旧版の実際の終わり方と合うか。見えない出力のケースは、出力を
    見える形にして(同じ引数と環境で、付け替えと故障だけを外して)旧版を流し直して決める。"""
    plain = old
    if case.kind == "signal":
        # 信号のケースは、信号を受けた時に待っていた git の段(偽の git の記録)で決める。
        called = calls_unit(old.calls)
        units = set() if called is None else {called}
    else:
        if not visible(case):
            probe = Case(case.name + "/単位の確かめ", case.group, case.unit, case.argv, case.env, limits=case.limits,
                         prepare=case.prepare, path=case.path, state=case.state, launch=case.launch)
            plain = execute(ctx, probe, "old", env, argv, checked)
            plain = Result(plain.code, plain.stdout, normalize_old(ctx, case, plain.stderr), plain.calls, plain.state)
        units = classify(plain)
    if case.unit not in units:
        raise Failure(f"{case.name}: 旧版が止まる段の単位がケースの値 {case.unit} と合わない(旧版の終わり方から "
                      f"{sorted(units) or '決められない'}。最後の行 {plain.stderr.rstrip()[-200:]!r})")
    check_last(case, plain)
    return plain


# ---------------------------------------------------------------- 自己検査(偽の道具・段の表・固定期待・文の一覧)

def legacy_messages(source):
    """旧版のソースから、`Failed(...)` に渡す文(f 文字列は前後の固定の部分)と main の 1 つを取り出す。"""
    tree = ast.parse(source)
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "Failed":
            argument = node.args[0]
            if isinstance(argument, ast.Constant):
                parts = (argument.value,)
            else:
                parts = tuple(value.value for value in argument.values if isinstance(value, ast.Constant))
            if parts not in found:
                found.append(parts)
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print"
                and node.args and isinstance(node.args[0], ast.Constant)
                and any(keyword.arg == "file" for keyword in node.keywords)):
            parts = (node.args[0].value,)
            if parts not in found:
                found.append(parts)
    return found


def check_messages(source=None):
    found = legacy_messages((SCRIPTS / "publish-guard.py").read_text() if source is None else source)
    if len(found) != MESSAGE_COUNT:
        raise Failure(f"旧版の文の数が {len(found)}(固定は {MESSAGE_COUNT})。旧版のソースが変わった")
    if set(found) != set(MESSAGE_UNITS):
        raise Failure(f"旧版の文と比較器の一覧が違う: {sorted(set(found) ^ set(MESSAGE_UNITS))}")


def message_covered(parts, stderr):
    """旧版の標準エラーの最後の行が、その文か(f 文字列は、前の固定の部分で始まり後の固定の部分で終わる)。"""
    lines = stderr.decode("utf-8", "replace").rstrip("\n").split("\n")
    last = lines[-1] if lines else ""
    if len(parts) == 1:
        return last == parts[0]
    return last.startswith(parts[0]) and last.endswith(parts[1]) and len(last) > len(parts[0]) + len(parts[1])


def check_recorder_path(ctx, env):
    """記録係の通り道: 偽の git(PATH の形 fake-git の `git --version`)と偽の gh(`api`)を 1 回ずつ起動し、記録係から
    本体へ替わって成功すること(git は本物の git へ替わる)と、信号の扱い・mask・fd の入った記録が 1 件だけ書かれる
    ことを確かめる(記録係が動かないまま、偽の git を使う群へ進まない)。"""
    ctx.fakes.clear()
    done = run_command(["git", "--version"], cwd=str(ctx.temp), env=dict(env, PATH=ctx.fakes.paths["fake-git"]),
                       timeout=RUN_TIMEOUT)
    calls = ctx.fakes.read()
    if done.returncode != 0 or not done.stdout.startswith(b"git version "):
        raise Failure(f"偽の git が、記録係から本物の git へ替わって成功しない(終了値 {done.returncode}・"
                      f"{done.stderr[-300:]!r})")
    records = [call for call in calls if "args" in call]
    if len(records) != 1 or records[0].get("name") != "git" or records[0]["args"] != [b"--version".hex()]:
        raise Failure(f"偽の git の記録が、git --version の 1 件でない: {records}")
    if not recorded_state_ok(records[0].get("state")):
        raise Failure(f"偽の git の記録に、信号の扱い・mask・fd が無い: {records[0].get('state')}")
    saved = ctx.fakes.gh_state.read_text()
    ctx.fakes.gh_state.write_text(json.dumps({"api": {"code": 0, "stdout": b"r4n-gh\n".hex()}}))
    try:
        ctx.fakes.clear()
        done = run_command([str(ctx.fakes.gh), "api", "user"], cwd=str(ctx.temp), env=env, timeout=RUN_TIMEOUT)
        calls = ctx.fakes.read()
    finally:
        ctx.fakes.gh_state.write_text(saved)
    left = residue(ctx)
    if done.returncode != 0 or done.stdout != b"r4n-gh\n" or left:
        raise Failure(f"偽の gh が、記録係から本体へ替わって成功しない(終了値 {done.returncode}・残り {left}・"
                      f"{done.stderr[-300:]!r})")
    records = [call for call in calls if "args" in call]
    if len(records) != 1 or records[0].get("name") != "gh" or records[0]["args"] != [b"api".hex(), b"user".hex()]:
        raise Failure(f"偽の gh の記録が、gh api user の 1 件でない: {records}")
    if not recorded_state_ok(records[0].get("state")):
        raise Failure(f"偽の gh の記録に、信号の扱い・mask・fd が無い: {records[0].get('state')}")


def check_fakes(ctx):
    """記録係の通り道(check_recorder_path)と、偽の git-remote-https と偽の ssh と PATH の偽の gh が、想定外の URL・
    命令・引数を断ること(どの呼出しも、信号の扱い・mask・fd の入った記録を書くこと)。"""
    env = dict(ctx.base_env)
    check_recorder_path(ctx, env)
    checks = [
        ("想定外の URL", [str(ctx.fakes.remote), "origin", "https://example.com/o/r.git"], b"capabilities\n"),
        ("想定外のサービス", [str(ctx.fakes.remote), "origin", HTTPS_URL], b"connect git-upload-pack\n"),
        ("想定外の命令", [str(ctx.fakes.remote), "origin", HTTPS_URL], b"list for-push\n"),
        ("http の補助", [str(ctx.fakes.exec_dir / "git-remote-http"), "origin", HTTPS_URL], b"capabilities\n"),
        ("ssh の想定外の宛先", [str(ctx.fakes.ssh), "git@example.com", "git-receive-pack 'o/r.git'"], None),
        ("ssh の想定外の命令", [str(ctx.fakes.ssh), "git@github.com", "git-upload-pack 'o/r.git'"], None),
        ("ssh の想定外の -G", [str(ctx.fakes.ssh), "-G", "--", "git@example.com"], None),
        ("PATH の gh", [str(ctx.fakes.path_gh), "pr", "create"], None),
    ]
    for what, argv, data in checks:
        ctx.fakes.clear()
        done = run_command(argv, cwd=str(ctx.temp), env=env, input=data, timeout=RUN_TIMEOUT)
        calls = ctx.fakes.read()
        if done.returncode == 0:
            raise Failure(f"偽の道具が{what}を断らない")
        if not calls:
            raise Failure(f"偽の道具が{what}を記録しない")
        records = [call for call in calls if "args" in call]
        if not records or not all(recorded_state_ok(call.get("state")) for call in records):
            raise Failure(f"偽の道具の{what}の記録に、信号の扱い・mask・fd が無い")
    if world_state(ctx) != ctx.initial:
        raise Failure("偽の道具の自己検査で送り先が変わった")


def check_frames(ctx):
    """検査入口の呼出履歴の段の表が、旧版と本家の標準ライブラリのソースの行と同じこと。"""
    done = run_command([ctx.binary], cwd=str(ctx.temp), env=dict(ctx.base_env, R4N_CONTRACT_FRAMES="1"),
                       timeout=RUN_TIMEOUT)
    if done.returncode != 0:
        raise Failure(f"検査入口の段の表を読めない: {done.stderr[-300:]!r}")
    frames = [json.loads(line) for line in done.stdout.decode().splitlines()]
    if not frames:
        raise Failure("検査入口の段の表が空")
    files = {name: SCRIPTS / name for name in LEGACY_NAMES}
    files.update({os.path.basename(name): Path(ctx.python.base) / name for name in STDLIB_SHA256})
    for frame in frames:
        check_frame(frame, files)


def check_frame(frame, files):
    """段の表の 1 行が、そのファイルの行の字面と、その行をいちばん内側で囲む関数の名前と同じこと。"""
    path = files.get(frame["file"])
    if path is None:
        raise Failure(f"段の表に知らないファイルの名前がある: {frame}")
    lines = path.read_text().splitlines()
    if not 1 <= frame["line"] <= len(lines) or lines[frame["line"] - 1].strip() != frame["source"]:
        raise Failure(f"段の表の行がソースと違う: {frame}")
    enclosing = [node for node in ast.walk(ast.parse(path.read_text()))
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
                 and node.lineno <= frame["line"] <= node.end_lineno]
    innermost = max(enclosing, key=lambda node: (node.lineno, node.col_offset), default=None)
    name = "<module>" if innermost is None else getattr(innermost, "name", "<lambda>")
    if frame["function"] != name:
        raise Failure(f"段の表の関数が、その行をいちばん内側で囲む関数({name})と違う: {frame}")


HELP_GENERATOR = r"""
import json, subprocess, sys
old, widths = sys.argv[1], json.loads(sys.argv[2])
data = {"help": {}, "help_nodoc": {}, "usage": {}}
for width in widths:
    env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "COLUMNS": str(width + 2)}
    for key, extra in (("help", {}), ("help_nodoc", {"PYTHONOPTIMIZE": "2"})):
        done = subprocess.run([sys.executable, "-B", old, "-h"], env={**env, **extra}, capture_output=True, check=True)
        data[key][str(width)] = done.stdout.decode()
    done = subprocess.run([sys.executable, "-B", old], env=env, capture_output=True)
    text = done.stderr.decode()
    data["usage"][str(width)] = text[: text.index("publish-guard.py: error:")]
print(json.dumps(data))
"""


def check_help_fixture(ctx):
    """単体検査の固定期待(native/fixtures/r4n/help.json)が、本家 3.10.11 で作り直した値と同じこと。"""
    fixture = json.loads(HELP_FIXTURE.read_text())
    script = legacy_tree(ctx.temp) / "publish-guard.py"
    done = run_command([ctx.python.path, "-I", "-c", HELP_GENERATOR, str(script), json.dumps(fixture["widths"])],
                       cwd=str(ctx.temp), env=ctx.base_env, timeout=600)
    if done.returncode != 0:
        raise Failure(f"help の固定期待を作り直せない: {done.stderr[-400:]!r}")
    made = json.loads(done.stdout)
    for key in ("help", "help_nodoc", "usage"):
        if made[key] != fixture[key]:
            wrong = [width for width in fixture[key] if made[key].get(width) != fixture[key][width]]
            raise Failure(f"help の固定期待が本家 3.10.11 と違う({key}・幅 {wrong[:5]})")


def check_entry_refusals(ctx):
    """検査入口が、形の違う R4N_FAULT を、本処理を呼ばずに 1 行と終了 2 で断ること。"""
    for value in ("", "write1", "write3:budget:1", "write1:cut-first:0", "read:budget:1", "write1:budget:01"):
        ctx.fakes.clear()
        done = run_command([ctx.binary, "-h"], cwd=str(ctx.temp), env=dict(ctx.base_env, R4N_FAULT=value),
                           timeout=RUN_TIMEOUT)
        if (done.returncode, done.stdout, done.stderr) != (2, b"", (FAULT_MESSAGE + "\n").encode()):
            raise Failure(f"検査入口が R4N_FAULT={value!r} を断らない: 終了 {done.returncode} {done.stderr[:200]!r}")


# ---------------------------------------------------------------- 単位 1 の群

def required_args(**changes):
    values = {"--dir": "@MISSING@", "--sha": "s", "--branch": "b", "--config-digest": "c"}
    values.update(changes)
    argv = []
    for key, value in values.items():
        argv += [key, value]
    return argv


def unit1_cases():
    cases = []

    def add(name, group, argv, unit=1, **options):
        cases.append(Case(name, group, unit, list(argv), **options))

    # args: 誤りの全部と通る形の全部・境目の形・surrogateescape の値。
    req = required_args()
    errors = {
        "none": [],
        "only-dir": ["--dir", "@MISSING@"],
        "zzz": req + ["--zzz"],
        "d-x": req + ["-d", "x"],
        "dashdash": req + ["--"],
        "dashdash-extra": req + ["--", "x", "--sha"],
        "positional": ["extra"] + req,
        "p": ["--p"],
        "push": ["--push"],
        "s": ["--s"],
        "p-eq": ["--p=1"],
        "eq-only": ["--=x"],
        "push-only-eq": ["--push-only=1"],
        "set-upstream-eq-empty": ["--set-upstream="],
        "help-eq": ["--help=x"],
        "h-eq": ["-h=x"],
        "h-eq-empty": ["-h="],
        "hb": ["-hb"],
        "dir-missing-value": ["--dir"],
        "sha-dash-x": ["--sha", "-x"],
        "title-dash-ab": ["--title", "-ab"],
        "dir-dash-h": ["--dir", "-h"],
        "title-h-space": ["--title", "-h b"],
        "dir-dashdash-value": ["--dir", "--", "x"],
        "required-after-help-error": req[:2] + ["--sha"],
        "ambiguous-before-help": ["-h", "--p"],
        "surrogate-unrecognized": req + [b"--zz\xff"],
        "surrogate-explicit": [b"--push-only=\xff\xfe"],
        "unicode-explicit": ["--push-only=é "],
        "surrogate-ambiguous": [b"--p=\xff"],
        "surrogate-bundled": [b"-h\xff"],
        "control-explicit": ["--push-only=\t\x01'\""],
    }
    for name, argv in errors.items():
        add(f"args-error-{name}", "args", argv)
    accepted = {
        "prefix": ["--di", "@MISSING@", "--sh=X", "--br", "b", "--conf", "c"],
        "repeat": ["--dir", "@WORK@", "--dir", "@MISSING@", "--sha", "s", "--branch", "b", "--config-digest", "c"],
        "empty-dir": required_args(**{"--dir": ""}),
        "dir-eq-empty": ["--dir=", "--sha", "s", "--branch", "b", "--config-digest", "c"],
        "dir-list": ["--dir=--", "--sha", "s", "--branch", "b", "--config-digest", "c"],
        "negative": required_args(**{"--sha": "-1"}),
        "negative-float": required_args(**{"--sha": "-.5"}),
        "space-value": required_args() + ["--title", "-a b"],
        "dash-value": required_args() + ["--gh", "-"],
        "eq-dash-value": required_args() + ["--title=-x"],
        "flags": required_args() + ["--set-upstream", "--push-only", "--set-up", "--push-o"],
        "zzz-help": ["--zzz", "-h"],
        "hh": ["-hh"],
        "help-abbrev": ["--he"],
        "dir-surrogate": required_args(**{"--dir": b"/nonexistent-\xff"}),
        "dir-file": required_args(**{"--dir": "@FILE@"}),
        "dir-unicode": required_args(**{"--dir": "/nonexistent- é"}),
        "all-options": required_args() + ["--repo", "r", "--base", "m", "--body-file", "f", "--title", "t", "--gh",
                                          "g", "--push-url-digest", "d"],
    }
    for name, argv in accepted.items():
        add(f"args-accepted-{name}", "args", argv)
    # 通る形を、本当のフォルダで値まで確かめる件(単位 2 の SHA の確かめで止まる)。
    add("args-accepted-prefix-real-dir", "args", ["--di", "@WORK@", "--sh=x", "--br", "b", "--conf", "c"], unit=2,
        last="レビュー済み SHA が完全な object ID でない")
    add("args-accepted-dir-trailing-slash", "args", required_args(**{"--dir": "@WORK@/", "--sha": "x"}), unit=2,
        last="レビュー済み SHA が完全な object ID でない")

    # help: COLUMNS の 1〜200 と無し・読み方の境目・端末の幅・PYTHONOPTIMIZE・書き出しの失敗。
    add("help-plain", "help", ["-h"])
    add("help-long", "help", ["--help"])
    add("help-with-required", "help", required_args() + ["-h"])
    for columns in range(1, 201):
        add(f"help-columns-{columns}", "help", ["-h"], env={"COLUMNS": str(columns)})
    add("usage-columns-1", "help", [], env={"COLUMNS": "1"})
    add("usage-columns-30", "help", [], env={"COLUMNS": "30"})
    add("usage-columns-33", "help", [], env={"COLUMNS": "33"})
    add("usage-columns-34", "help", [], env={"COLUMNS": "34"})
    digits = "1" * 4301
    for name, value, extra in (
            ("space", " 80 ", {}), ("plus", "+80", {}), ("underscore", "8_0", {}), ("fullwidth", "８０", {}),
            ("zero", "0", {}), ("negative", "-5", {}), ("word", "abc", {}), ("empty", "", {}),
            ("underscore-100", " 1_00 ", {}), ("double-underscore", "1__0", {}), ("arabic", "٥٠", {}),
            ("huge-default", digits, {}), ("huge-unlimited", digits, {"PYTHONINTMAXSTRDIGITS": "0"}),
            ("huge-640", digits, {"PYTHONINTMAXSTRDIGITS": "640"}), ("640-digits-640", "1" * 640,
                                                                    {"PYTHONINTMAXSTRDIGITS": "640"}),
            ("641-digits-640", "1" * 641, {"PYTHONINTMAXSTRDIGITS": "640"})):
        add(f"help-columns-{name}", "help", ["-h"], env={"COLUMNS": value, **extra})
    add("help-lines-only", "help", ["-h"], env={"LINES": "10"})
    for columns in (50, 120, 0):
        add(f"help-tty-{columns}", "help", ["-h"], stdout=f"pty:{columns}")
    add("help-tty-50-columns-100", "help", ["-h"], stdout="pty:50", env={"COLUMNS": "100"})
    add("help-tty-50-columns-0", "help", ["-h"], stdout="pty:50", env={"COLUMNS": "0"})
    add("usage-tty-40", "help", [], stdout="pty:40")
    for name, value in (("0", "0"), ("1", "1"), ("2", "2"), ("3", "3"), ("word", "x"), ("negative", "-1"),
                        ("space-2", " 2"), ("empty", "")):
        add(f"help-optimize-{name}", "help", ["-h"], env={"PYTHONOPTIMIZE": value})
    for name, stdout, env in (("devfull", "devfull", {}), ("broken", "broken", {}),
                              ("devfull-unbuffered", "devfull", {"PYTHONUNBUFFERED": "1"}),
                              ("broken-unbuffered", "broken", {"PYTHONUNBUFFERED": "1"})):
        add(f"help-write-{name}", "help", ["-h"], stdout=stdout, env=env)

    # startup: 不正な PYTHONHASHSEED と PYTHONINTMAXSTRDIGITS・標準入力がディレクトリ・地域設定の強制。
    for name, value in (("word", "x"), ("negative", "-1"), ("over", "4294967296"), ("space", " 5"),
                        ("random", "random"), ("zero", "0"), ("max", "4294967295"), ("minus-zero", "-0"),
                        ("plus", "+7"), ("trailing", "5 ")):
        add(f"startup-hashseed-{name}", "startup", [], env={"PYTHONHASHSEED": value})
    for name, value in (("1", "1"), ("639", "639"), ("word", "x"), ("negative", "-1"), ("space-640", " 640"),
                        ("0", "0"), ("640", "640"), ("4300", "4300"), ("overflow", "99999999999999999999"),
                        ("empty", "")):
        add(f"startup-intmax-{name}", "startup", [], env={"PYTHONINTMAXSTRDIGITS": value})
    add("startup-hashseed-and-intmax", "startup", [], env={"PYTHONHASHSEED": "x", "PYTHONINTMAXSTRDIGITS": "1"})
    add("startup-stdin-directory", "startup", ["-h"], stdin="directory")
    add("startup-stdin-directory-hashseed", "startup", ["-h"], stdin="directory", env={"PYTHONHASHSEED": "x"})
    locales = {
        "unset": {"LC_ALL": None},
        "lang-c-warn": {"LC_ALL": None, "LANG": "C", "PYTHONCOERCECLOCALE": "warn"},
        "lang-posix-warn": {"LC_ALL": None, "LANG": "POSIX", "PYTHONCOERCECLOCALE": "warn"},
        "unset-warn": {"LC_ALL": None, "PYTHONCOERCECLOCALE": "warn"},
        "lc-all-c-warn": {"PYTHONCOERCECLOCALE": "warn"},
        "lang-utf8-warn": {"LC_ALL": None, "LANG": "C.UTF-8", "PYTHONCOERCECLOCALE": "warn"},
        "off": {"LC_ALL": None, "LANG": "C", "PYTHONCOERCECLOCALE": "0"},
        "off-lc-all-c": {"PYTHONCOERCECLOCALE": "0"},
        "one": {"LC_ALL": None, "LANG": "C", "PYTHONCOERCECLOCALE": "1"},
        "lc-ctype-c-warn": {"LC_ALL": None, "LC_CTYPE": "C", "LANG": "C.UTF-8", "PYTHONCOERCECLOCALE": "warn"},
        "lc-all-empty-warn": {"LC_ALL": "", "LANG": "C", "PYTHONCOERCECLOCALE": "warn"},
    }
    for name, env in locales.items():
        add(f"startup-locale-{name}", "startup", [], env=env)
        add(f"startup-locale-{name}-help", "startup", ["-h"], env=env)
    add("startup-locale-warn-hashseed", "startup", [], env={"LC_ALL": None, "LANG": "C",
                                                            "PYTHONCOERCECLOCALE": "warn", "PYTHONHASHSEED": "x"})
    add("startup-locale-warn-surrogate", "startup", [b"--push-only=\xff"],
        env={"LC_ALL": None, "PYTHONCOERCECLOCALE": "warn"})

    # output: argparse の誤りと --dir の誤りの標準エラーの失敗・PYTHONUNBUFFERED・故障の注入(fd 1 と fd 2)。
    targets = {"argparse": [], "dir": required_args()}
    for target, argv in targets.items():
        for buffering, env in (("buffered", {}), ("unbuffered", {"PYTHONUNBUFFERED": "1"})):
            for stderr in ("devfull", "broken"):
                add(f"output-{target}-{stderr}-{buffering}", "output", argv, stderr=stderr, env=env)
            budgets = (0, 1, 10, 31, 32, 33, 40) if target == "dir" else (0, 1, 79, 80, 351, 352, 353, 400, 433, 434)
            for count in budgets:
                add(f"output-{target}-write2-budget-{count}-{buffering}", "output", argv, env=env,
                    fault=f"write2:budget:{count}")
            for method in ("cut-first", "short-fail"):
                for count in (1, 10, 100, 1000):
                    add(f"output-{target}-write2-{method}-{count}-{buffering}", "output", argv, env=env,
                        fault=f"write2:{method}:{count}")
    for buffering, env in (("buffered", {}), ("unbuffered", {"PYTHONUNBUFFERED": "1"})):
        for count in (0, 1, 100, 1000, 1144, 1145, 1146, 5000):
            add(f"output-help-write1-budget-{count}-{buffering}", "output", ["-h"], env=env,
                fault=f"write1:budget:{count}")
        for method in ("cut-first", "short-fail"):
            for count in (1, 100, 1000, 5000):
                add(f"output-help-write1-{method}-{count}-{buffering}", "output", ["-h"], env=env,
                    fault=f"write1:{method}:{count}")
        add(f"output-help-write2-budget-0-{buffering}", "output", ["-h"], env=env, fault="write2:budget:0")
        add(f"output-help-write1-budget-0-stderr-devfull-{buffering}", "output", ["-h"], env=env,
            fault="write1:budget:0", stderr="devfull")
        add(f"output-argparse-write1-budget-0-{buffering}", "output", [], env=env, fault="write1:budget:0")
        # 呼出履歴が途中で切れる形(2026-11-11 22:26・22:38 の決定。固定名にした切らない出力を同じバイト数で切る)。
        for count in (0, 1, 20, 35, 36, 45, 60, 90, 150, 250, 336, 337, 380, 600, 999, 1000, 5000):
            add(f"output-dir-list-write2-budget-{count}-{buffering}", "output",
                ["--dir=--", "--sha", "s", "--branch", "b", "--config-digest", "c"], env=env, kind="truncated",
                fault=f"write2:budget:{count}")
            add(f"output-help-write1-0-write2-budget-{count}-{buffering}", "output", ["-h"], env=env,
                kind="truncated", fault=f"write1:budget:0,write2:budget:{count}")

    # closed-fd: 閉じた fd 0〜2 で起動した Rust と、その fd に /dev/null を渡した旧版(個別期待。08:55 の決定)。
    for name, argv, std in (("stdin-help", ["-h"], {"stdin": "closed"}),
                            ("stdout-help", ["-h"], {"stdout": "closed"}),
                            ("stderr-argparse", [], {"stderr": "closed"}),
                            ("stdout-dir", required_args(), {"stdout": "closed"}),
                            ("stderr-dir", required_args(), {"stderr": "closed"}),
                            ("stdin-argparse", [], {"stdin": "closed"}),
                            ("all-help", ["-h"], {"stdin": "closed", "stdout": "closed", "stderr": "closed"}),
                            ("stdout-stderr-argparse", [], {"stdout": "closed", "stderr": "closed"})):
        add(f"closed-fd-{name}", "closed-fd", argv, kind="closed-fd", **std)

    # timeout-limits: 検査入口だけの固定期待(終了 2・標準出力なし・1 行・子を起動しない)。
    refused = (b"", (LIMITS_MESSAGE + "\n").encode())
    for name, value in (("empty", ""), ("three", "1,1,1"), ("five", "1,1,1,1,1"), ("word", "a,1,1,1"),
                        ("zero-git", "0,1,1,1"), ("zero-gh", "1,0,1,1"), ("zero-ssh", "1,1,0,1"),
                        ("zero-digest", "1,1,1,0"), ("zero-decimal", "0.000,1,1,1"),
                        ("twenty-digits", "12345678901234567890,1,1,1"), ("leading-zero", "007,1,1,1"),
                        ("git-30", "30,1,1,1"), ("gh-30", "1,30,1,1"), ("ssh-10", "1,1,10,1"),
                        ("digest-10", "1,1,1,10"), ("git-31", "31,1,1,1"), ("four-decimals", "1.2345,1,1,1"),
                        ("space", " 1,1,1,1"), ("negative", "-1,1,1,1"), ("exponent", "1e0,1,1,1"),
                        ("trailing-dot", "1.,1,1,1"), ("fullwidth", "１,1,1,1")):
        add(f"timeout-limits-{name}", "timeout-limits", ["-h"], kind="fixed",
            rust_env={"R4N_TEST_LIMITS": value}, expect={"code": 2, "stdout": refused[0], "stderr": refused[1]})
    return cases


def unit2_cases():
    """単位 2 の群(child・local・decode・timeout-git・timeout-real-git・sigint-git・sigterm-git)。"""
    cases = []

    def add(name, group, argv, unit=2, **options):
        cases.append(Case(name, group, unit, list(argv), **options))

    def hexed(data):
        return data.hex() if isinstance(data, bytes) else data.encode().hex()

    def decode_error(data):
        """壊れた UTF-8 を、旧版(本家 3.10.11 の subprocess の text の読み方)と同じく読んだときの最後の行。"""
        try:
            data.decode("utf-8")
        except UnicodeDecodeError as error:
            return f"UnicodeDecodeError: {error}"
        raise Failure(f"壊れた UTF-8 でない: {data!r}")

    # 旧版の文(意図した終わり方の最後の行)。
    not_oid = "レビュー済み SHA が完全な object ID でない"
    bad_branch = "固定ブランチ名の形でない"
    mismatch = "固定ブランチがレビュー済み SHA と一致しない"
    git_failed = "Git の公開前後の照合または送信が失敗した"
    pr_missing = "PR 公開に必要な固定値が無い"
    no_digest = "push-only に固定 push URL ダイジェストが無い"
    no_launch = "外部コマンドを起動できない"
    timed_out = "外部コマンドが時間切れ"
    # 偽の git の呼出しの並び(local_checked_sha の rev-parse と cat-file)。
    rev_parse, both = ("rev-parse",), ("rev-parse", "cat-file")
    calls_for = {"rev-parse": rev_parse, "cat-file": both}

    base = ["--dir", "@WORK@", "--config-digest", "c"]
    # PR の経路の --repo を空にして、SHA の確かめを抜けた後の順 5 で止める形(単位 2 で止まる)。
    stop5 = ["--repo", ""]
    good = ["--dir", "@WORK@", "--sha", "@SHA@", "--branch", BRANCH, "--config-digest", "c"]

    # local: SHA と名前の形の全部・枝が無い・違う SHA・commit でない・U+2028 などを含む名前・確かめの子より前の文。
    for name, value in (("word", "x"), ("hex39", "a" * 39), ("hex41", "a" * 41), ("upper", "A" * 40),
                        ("g", "g" * 40), ("hex63", "a" * 63), ("hex65", "a" * 65), ("newline", "a" * 40 + "\n"),
                        ("fullwidth", "０" * 40), ("empty", ""), ("space", " " + "a" * 40)):
        add(f"local-sha-{name}", "local", base + ["--sha", value, "--branch", BRANCH], last=not_oid)
    # --sha=-- は argparse で [] になり、旧版の OID.fullmatch が TypeError で止まる。
    add("local-sha-list", "local", base + ["--sha=--", "--branch", BRANCH],
        last="TypeError: expected string or bytes-like object")
    add("local-sha-other-commit", "local", base + ["--sha", "@TREE@", "--branch", BRANCH] + stop5, last=mismatch)
    add("local-sha-64", "local", base + ["--sha", "0" * 64, "--branch", BRANCH] + stop5, last=mismatch)
    for name, value in (("empty", ""), ("slash-first", "/x"), ("slash-last", "x/"), ("dot-last", "x."),
                        ("dots", "a..b"), ("at-brace", "a@{b"), ("space", "a b"), ("tilde", "a~b"),
                        ("caret", "a^b"), ("colon", "a:b"), ("question", "a?b"), ("star", "a*b"),
                        ("bracket", "a[b"), ("backslash", "a\\b"), ("control", "a\x01b"), ("delete", "a\x7fb")):
        add(f"local-branch-{name}", "local", base + ["--sha", "@SHA@", "--branch", value], last=bad_branch)
    add("local-branch-list", "local", base + ["--sha", "@SHA@", "--branch=--"], last=bad_branch)
    for name, value in (("missing", "missing"), ("line-separator", "task\u2028x"), ("surrogate", b"task\xffx"),
                        ("paragraph", "task\u2029x"), ("nel", "task\x85x")):
        # 本物の git の rev-parse が、無い枝で失敗する。
        add(f"local-branch-{name}", "local", base + ["--sha", "@SHA@", "--branch", value] + stop5, last=git_failed)
    # 本物の git の cat-file -e <tree>^{commit} が失敗する。
    add("local-not-commit", "local", base + ["--sha", "@TREE@", "--branch", "tree-ref"] + stop5, last=git_failed)
    add("local-push-only-set-upstream", "local", good + ["--push-only", "--set-upstream"],
        last="push-only では追跡設定を変更できない")
    add("local-push-only-no-digest", "local", good + ["--push-only"], last=no_digest)
    add("local-push-only-empty-digest", "local", good + ["--push-only", "--push-url-digest="], last=no_digest)
    add("local-push-only-list-digest", "local", good + ["--push-only", "--push-url-digest=--"], last=no_digest)
    pr = {"--repo": "github.com/o/r", "--base": "main", "--body-file": ".claude/reviews/b.md", "--title": "t"}
    for missing in pr:
        rest = [item for key, value in pr.items() if key != missing for item in (key, value)]
        add(f"local-pr-missing{missing}", "local", good + rest, last=pr_missing)
        add(f"local-pr-empty{missing}", "local", good + rest + [missing, ""], last=pr_missing)
        add(f"local-pr-list{missing}", "local", good + rest + [missing + "=--"], last=pr_missing)
    rest = ["--repo", "github.com/o/r", "--body-file", ".claude/reviews/b.md", "--title", "t"]
    for name, value in (("slash-first", "/main"), ("dots", "a..b"), ("space", "a b"), ("dot-last", "main.")):
        add(f"local-pr-base-{name}", "local", good + rest + ["--base", value], last="base ブランチ名の形でない")
    rest = ["--base", "main", "--body-file", ".claude/reviews/b.md", "--title", "t"]
    for name, value in (("two", "github.com/o"), ("four", "a/b/c/d"), ("underscore-host", "a_b/o/r"),
                        ("newline", "github.com/o/r\n"), ("fullwidth", "ｇ/o/r"), ("empty-owner", "a//r")):
        add(f"local-pr-repo-{name}", "local", good + rest + ["--repo", value], last="固定リポジトリ名の形でない")
    # 確かめを抜けて単位 3 の段(確かめの子)へ進む形(単位 3 で流す)。
    add("local-pass-pr", "local", good + ["--repo", "github.com/o/r", "--base", "main", "--body-file",
                                           ".claude/reviews/b.md", "--title", "t"], unit=3)
    add("local-pass-push-only", "local", good + ["--push-only", "--push-url-digest", "x"], unit=3)

    # decode: 各呼出元(:100・:103)の標準出力と標準エラーの非 UTF-8・`\r` の変換。
    for sub in ("rev-parse", "cat-file"):
        for stream in ("stdout", "stderr"):
            for label, data in (("ff", b"\xff"), ("truncated", b"ok\xe3\x81"), ("continuation", b"\xe3\x41"),
                                ("surrogate", b"\xed\xa0\x80"), ("overlong", b"\xc0\xaf"),
                                ("too-large", b"\xf4\x90\x80\x80"), ("middle", b"ab\xffcd\xfe")):
                reply = {"stdout": "", "stderr": "", "code": 0}
                reply[stream] = hexed(data)
                add(f"decode-{sub}-{stream}-{label}", "decode", good + stop5, path="fake-git", state={sub: reply},
                    last=decode_error(data), git_calls=calls_for[sub])
        # 終了値が 1 でも、読む(text の変換)のが先なので UnicodeDecodeError で止まる。
        add(f"decode-{sub}-failed-and-invalid", "decode", good + stop5, path="fake-git",
            state={sub: {"stdout": hexed(b"\xff"), "code": 1}}, last=decode_error(b"\xff"), git_calls=calls_for[sub])
    # 改行の変換: \r\n と \r は \n になり、strip の後に SHA と一致する(cat-file へ進み、順 5 で止まる)。
    add("decode-rev-parse-crlf", "decode", good + stop5, path="fake-git",
        state={"rev-parse": {"stdout": "@SHA_HEX@" + hexed(b"\r\n")}}, last=pr_missing, git_calls=both)
    add("decode-rev-parse-cr", "decode", good + stop5, path="fake-git",
        state={"rev-parse": {"stdout": "@SHA_HEX@" + hexed(b"\r")}}, last=pr_missing, git_calls=both)
    # 途中の \r は \n になり、SHA の後に行が残るので一致しない。
    add("decode-rev-parse-cr-inside", "decode", good + stop5, path="fake-git",
        state={"rev-parse": {"stdout": "@SHA_HEX@" + hexed(b"\rx\n")}}, last=mismatch, git_calls=rev_parse)

    # child: 子の argv・環境・作業ディレクトリ・開いた fd・信号の扱いと mask・PATH の探し方・起動の失敗。
    # 偽の git は状態に応答が無いので本物の git へ替わり、rev-parse と cat-file が通って順 5 で止まる。
    record = {"last": pr_missing, "git_calls": both}
    add("child-record", "child", good + stop5, path="fake-git", **record)
    add("child-record-ignore-sigint", "child", good + stop5, path="fake-git", launch={"ignore_sigint": True},
        **record)
    add("child-record-block-usr1", "child", good + stop5, path="fake-git", launch={"block": ["SIGUSR1"]}, **record)
    add("child-record-keep-fd", "child", good + stop5, path="fake-git", launch={"keep_fd": 7}, **record)
    add("child-record-all", "child", good + stop5, path="fake-git",
        launch={"ignore_sigint": True, "block": ["SIGUSR1", "SIGTERM"], "keep_fd": 9}, **record)
    add("child-record-coerced", "child", good + stop5, path="fake-git", env={"LC_ALL": None}, **record)
    add("child-record-env", "child", good + stop5, path="fake-git",
        env={"DEV_WORKFLOW_LOOP_ITER": "3", "GIT_TERMINAL_PROMPT": "1", "LANG": "C.UTF-8"}, **record)
    add("child-record-push-only", "child", good + ["--push-only"], path="fake-git", last=no_digest, git_calls=both)
    add("child-search", "child", good + stop5, path="search", **record)
    # PATH が無いときは既定の探し方で本物の git を見つけ、順 5 で止まる(偽の git を通らない)。
    add("child-no-path", "child", ["--dir", "@WORK_LOCAL@", "--sha", "@SHA@", "--branch", BRANCH,
                                   "--config-digest", "c", "--gh", "@GH@"] + stop5, path="none",
        send_guard={"path_free": True}, last=pr_missing)
    for name in ("no-git", "no-exec", "no-shebang", "enoexec"):
        add(f"child-{name}", "child", good + stop5, path=name, last=no_launch)
    add("child-e2big", "child", good + stop5, kind="e2big", last=no_launch)

    # timeout-git: 直接の git の時間切れ(短い上限。旧版の写しの GIT_TIMEOUT と同じ値を Rust に渡す)。
    limits = ("2", "2", "2", "2")
    for sub in ("rev-parse", "cat-file"):
        for shape, reply in (("sleeper", {"sleep": 3.5}), ("holder", {"grandchild": True}),
                             ("closed", {"close": True, "sleep": 3.5})):
            add(f"timeout-git-{sub}-{shape}", "timeout-git", good + stop5, path="fake-git", state={sub: reply},
                limits=limits, last=timed_out, git_calls=calls_for[sub])
    add("timeout-git-fast", "timeout-git", good + stop5, path="fake-git", limits=limits, last=pr_missing,
        git_calls=both)
    # timeout-real-git: 実時間の 30 秒(製品の上限)。
    add("timeout-real-git", "timeout-real-git", good + stop5, path="fake-git", state={"rev-parse": {"sleep": 31.5}},
        last=timed_out, git_calls=rev_parse)

    # sigterm-git・sigint-git: 直接の git を待つ間。
    waiting = {"mark": "@MARK@", "sleep": 30}
    for sub in ("rev-parse", "cat-file"):
        # SIGTERM は旧版を既定の扱いで終わらせる(標準エラーは空)。SIGINT は KeyboardInterrupt の呼出履歴で終わる。
        add(f"sigterm-git-{sub}", "sigterm-git", good + stop5, path="fake-git", state={sub: waiting},
            kind="signal", signal=("pid", "SIGTERM"), last="", git_calls=calls_for[sub])
        add(f"sigint-git-{sub}", "sigint-git", good + stop5, path="fake-git", state={sub: waiting},
            kind="signal", signal=("pid", "SIGINT"), last="KeyboardInterrupt", git_calls=calls_for[sub])
        add(f"sigint-git-{sub}-twice", "sigint-git", good + stop5, path="fake-git", state={sub: waiting},
            kind="signal", signal=("pid2", "SIGINT"), last="KeyboardInterrupt", git_calls=calls_for[sub])
    for shape, reply in (("default", waiting), ("catching", dict(waiting, catch_sigint=True))):
        add(f"sigint-git-group-{shape}", "sigint-git", good + stop5, path="fake-git", state={"rev-parse": reply},
            kind="signal", signal=("group", "SIGINT"), repeat=20, last="KeyboardInterrupt", git_calls=rev_parse)
    # SIGINT を無視した親は、偽の git の 1 秒の眠りの後の空の出力を読み、SHA と一致しないで止まる。
    add("sigint-git-ignored", "sigint-git", good + stop5, path="fake-git", state={"rev-parse": dict(waiting, sleep=1)},
        kind="signal", signal=("pid", "SIGINT"), launch={"ignore_sigint": True}, last=mismatch, git_calls=rev_parse)
    # 0.25 秒の待ち: 偽の git は印を書いてから 1.5 秒眠り、自分で終われば finished を記録する。旧版は 0.25 秒で
    # SIGKILL を送るので finished は記録されない(待ちが長い実装は、呼出しの記録の違いで落ちる)。
    add("sigint-git-rev-parse-finish", "sigint-git", good + stop5, path="fake-git",
        state={"rev-parse": {"mark": "@MARK@", "sleep": 1.5, "finished": True}}, kind="signal",
        signal=("pid", "SIGINT"), last="KeyboardInterrupt", git_calls=rev_parse)
    add("sigint-git-cat-file-finish", "sigint-git", good + stop5, path="fake-git",
        state={"cat-file": {"mark": "@MARK@", "sleep": 1.5, "finished": True}}, kind="signal",
        signal=("pid", "SIGINT"), last="KeyboardInterrupt", git_calls=both)
    return cases


def all_cases():
    cases = unit1_cases() + unit2_cases()
    names = [case.name for case in cases]
    if len(names) != len(set(names)):
        raise Failure("ケースの名前が重複している")
    for case in cases:
        if case.group not in GROUP_UNIT:
            raise Failure(f"{case.name}: 未知の群 {case.group}")
        if case.path in FAKE_GIT_PATHS and not case.git_calls:
            raise Failure(f"{case.name}: 偽の git を使うケースは、期待する git の呼出し(git_calls)を持つ")
    return cases


# ---------------------------------------------------------------- 1 件の比較

def split_cut(case):
    """途中で切れる出力のケースの規則を、流れを変える規則(write2 のほか)と、標準エラーを切るバイト数に分ける。"""
    rules = case.fault.split(",")
    cuts = [rule for rule in rules if rule.startswith("write2:budget:")]
    if len(cuts) != 1:
        raise Failure(f"{case.name}: 途中で切れる出力のケースは write2:budget:N を 1 つ持つ")
    flow = ",".join(rule for rule in rules if rule not in cuts) or None
    return flow, int(cuts[0].rsplit(":", 1)[1])


def normalized(ctx, case, side, result):
    """旧版は呼出履歴の固定名と Current thread の値を、Rust は Current thread の値を整える(ほかは変えない)。"""
    stderr = normalize_old(ctx, case, result.stderr) if side == "old" else result.stderr
    return replace(result, stderr=mask_thread(case, "旧版" if side == "old" else "Rust", stderr))


# 群全体へ送る SIGINT(順序を決めない)で、親の 0.25 秒の待ちの後の SIGKILL との競り合いで、書けるかどうかが決まる
# 記録: SIGINT を捕まえる偽の道具(応答の catch_sigint)が、捕まえた時に書く印。06:58 の決定の範囲の比べ方に当てる。
RACY_MARK = {"act": "sigint"}


def split_racy(case, side, calls):
    """群全体へ送る SIGINT のケースの呼出しの記録を、信号の前の記録(全部の回で完全に一致を求める)と、競り合いの印の
    有無に分ける。印は、SIGINT を捕まえる偽の道具を置いたケースでだけ、その偽の道具の呼出しの記録(同じ pid)の直後に、
    高々 1 回置ける(印あり・印なしの 2 つの形)。それ以外の形は不合格。"""
    catching = any(isinstance(reply, dict) and reply.get("catch_sigint") for reply in (case.state or {}).values())
    fixed, marks = [], 0
    for index, call in enumerate(calls):
        if {key: value for key, value in call.items() if key != "pid"} != RACY_MARK:
            fixed.append(call)
            continue
        before = calls[index - 1] if index else {}
        if (not catching or "pid" not in call or "args" not in before or before.get("name") != "git"
                or before.get("pid") != call["pid"]):
            raise Failure(f"{case.name}/{side}: SIGINT の印(act=sigint)が、捕まえる偽の git の呼出しの直後に無い"
                          f"(旧版で起こりうる形の範囲の外。{index} 件目)")
        marks += 1
    if marks > 1:
        raise Failure(f"{case.name}/{side}: SIGINT の印(act=sigint)が {marks} 回ある(旧版で起こりうる形は 0 回か 1 回)")
    return fixed, marks == 1


def run_signal_case(ctx, case, env, argv, checked):
    """信号を送るケース。群全体へ送る件(順序を決めない)は、各 repeat 回流し、終了値と標準エラーの最初と最後の行と
    標準出力と、競り合いの印を除いた呼出しの記録が全部の回で一致すること・Rust の残り方が旧版の残り方の範囲に
    収まること・印の形が旧版で起こりうる範囲(印あり・印なし)に収まることを比べ、残った回と印のあった回を記録する
    (06:58)。親だけへ送る件と SIGTERM は 1 回流し、呼出しの記録を含めて完全に一致を求める。"""
    runs = {"old": [], "rust": []}
    for side in ("old", "rust"):
        for _ in range(case.repeat):
            runs[side].append(normalized(ctx, case, side, execute_signal(ctx, case, side, env, argv, checked)))
    for side in ("old", "rust"):
        for result in runs[side]:
            check_git_calls(case, result, side)
    first = runs["old"][0]
    verify_unit(ctx, case, env, argv, first, checked)
    if case.repeat == 1:
        compare(case, first, runs["rust"][0], ctx.notes)
        if case.signal == ("pid", "SIGINT"):
            # 親だけへの 1 回の SIGINT: 旧版は子を最大 0.25 秒待ってから SIGKILL を送る。待つ時間のゆるい区分を比べる。
            old_class, rust_class = waited_class(first.waited), waited_class(runs["rust"][0].waited)
            if old_class != rust_class:
                raise Failure(f"{case.name}: SIGINT から親が終わるまでの時間の区分が違う(旧版 {first.waited:.3f} 秒・"
                              f"Rust {runs['rust'][0].waited:.3f} 秒)")
        return first
    if case.signal[0] != "group":
        raise Failure(f"{case.name}: 何回も流す信号のケースは、群全体へ送る件だけ")
    marked = {"old": 0, "rust": 0}
    for side in ("old", "rust"):
        for index, result in enumerate(runs[side]):
            fixed, present = split_racy(case, side, result.calls)
            marked[side] += present
            runs[side][index] = replace(result, calls=fixed)
    first = runs["old"][0]
    for side in ("old", "rust"):
        for result in runs[side]:
            compare(case, replace(first, residue=result.residue), result, ctx.notes)
    ctx.notes.append(f"{case.name}: SIGINT の印(act=sigint)があった回 旧版 {marked['old']}/{case.repeat}・"
                     f"Rust {marked['rust']}/{case.repeat} (競り合いで有無が決まる印。06:58 の決定)")
    old_left = {tuple(result.residue) for result in runs["old"]}
    rust_left = {tuple(result.residue) for result in runs["rust"]}
    counts = {side: sum(1 for result in runs[side] if result.residue) for side in runs}
    ctx.notes.append(f"{case.name}: 残った回 旧版 {counts['old']}/{case.repeat}・Rust {counts['rust']}/{case.repeat}"
                     " (順序を決めない SIGINT。06:58 の決定)")
    if not rust_left <= old_left:
        raise Failure(f"{case.name}: Rust の残り方 {sorted(rust_left)} が、旧版の残り方 {sorted(old_left)} の範囲に無い")
    return first


def run_case(ctx, case):
    """1 件の比較。戻り値は旧版の結果(固定期待のケースは None)。"""
    env = case_env(ctx, case)
    argv = [resolve(ctx, arg) for arg in case.argv]
    for key in case.rust_env:
        if key != "R4N_TEST_LIMITS":
            raise Failure(f"{case.name}: 比較器が Rust にだけ足してよいのは R4N_TEST_LIMITS だけ: {key}")
    if case.kind == "e2big":
        env = dict(env, **e2big_padding(ctx, case, env, argv))
    prepare_world(ctx, case)
    checked = safety(ctx, case, env, argv)
    if case.kind == "fixed":
        rust = execute(ctx, case, "rust", env, argv, checked)
        expected_fixed(case, rust)
        return None
    if case.kind == "signal":
        return run_signal_case(ctx, case, env, argv, checked)
    raw = execute(ctx, case, "old", env, argv, checked)
    if case.kind == "truncated":
        # 2026-11-11 22:26・22:38 の決定: 途中で切れる出力は、切らない旧版の出力を固定名にしてから同じバイト数で切る。
        # 旧版の実際の標準エラーが、切らない出力の先頭 N バイトであること(切り方の前提)も確かめる。
        flow, cut = split_cut(case)
        whole = execute(ctx, case, "old", env, argv, checked, fault=flow)
        if raw.stderr != whole.stderr[:cut]:
            raise Failure(f"{case.name}: 旧版の標準エラーが、切らない出力の先頭 {cut} バイトでない(切り方の前提が崩れた)")
        cut_old = len(raw.stderr) < len(whole.stderr)
        whole = normalized(ctx, case, "old", whole)
        if cut >= len(whole.stderr):
            # 旧版だけが切れる(固定名の出力は N バイトに収まる): 切る規則の無い旧版の結果に合わせる(終了値の差は
            # 22:38 の決定で認める。R4U の部分書込みと同じ扱い)。件数を記録する。
            if cut_old:
                ctx.notes.append(f"{case.name}: 旧版だけが切れた(旧版の終了値 {raw.code}・切らない旧版 {whole.code})")
            old = whole
        else:
            old = replace(raw, stderr=whole.stderr[:cut])
    else:
        old = normalized(ctx, case, "old", raw)
    check_git_calls(case, old, "old")
    verify_unit(ctx, case, env, argv, old, checked)
    rust = normalized(ctx, case, "rust", execute(ctx, case, "rust", env, argv, checked))
    check_git_calls(case, rust, "rust")
    require_recorded_state(case, old)
    require_recorded_state(case, rust)
    compare(case, old, rust, ctx.notes)
    return old


def recorded_state_ok(state):
    """記録係の記録の state に、信号の扱い(空でない)・mask(並び)・fd(空でない)があるか。"""
    state = state or {}
    return bool(state.get("signals")) and isinstance(state.get("mask"), list) and bool(state.get("fds"))


def require_recorded_state(case, result):
    """偽の道具の呼出しは、記録係が信号の扱い・mask・fd を記録していること(空どうしで一致させない)。"""
    for call in result.calls:
        if "args" not in call:
            continue
        if not recorded_state_ok(call.get("state")):
            raise Failure(f"{case.name}: 偽の道具の呼出しの記録に、信号の扱い・mask・fd が無い: {call.get('state')}")


E2BIG_LIMIT = 8 << 20


def e2big_padding(ctx, case, env, argv):
    """引数と環境が大きすぎる(E2BIG)ケースの、大きさを合わせる変数(BIG_ENV_<n>)。

    旧版の Python と Rust の検査入口は起動でき、その直接の子(git)だけが `E2BIG` で起動できない大きさを、旧版を流して
    二分探索で決める(子へは os.environ に 2 つの変数を足し、argv も長いので、親より子の方が大きい)。
    Rust の起動の大きさは旧版より小さい(argv に旧スクリプトのパスが無い)ので、同じ大きさで Rust も起動できる。
    """
    def padding(total):
        values, left, index = {}, total, 0
        while left > 0:
            size = min(left, 100_000)
            values[f"BIG_ENV_{index}"] = "x" * size
            left -= size
            index += 1
        return values

    probe = replace(case, kind="compare")

    def outcome(total):
        trial = dict(env, **padding(total))
        try:
            result = execute(ctx, probe, "old", trial, argv)
        except OSError:
            return "start"
        lines = result.stderr.decode("utf-8", "replace").rstrip("\n").split("\n")
        return "child" if lines[-1] == "外部コマンドを起動できない" else "ok"

    low, high = 0, E2BIG_LIMIT
    if outcome(high) != "start":
        raise Failure(f"{case.name}: {E2BIG_LIMIT} バイトでも旧版が起動できる(E2BIG を作れない)")
    while high - low > 1:
        middle = (low + high) // 2
        if outcome(middle) == "ok":
            low = middle
        else:
            high = middle
    if outcome(high) != "child":
        raise Failure(f"{case.name}: 旧版が起動でき、git だけが E2BIG になる大きさが無い")
    return padding(high)


# ---------------------------------------------------------------- 入口

def run_self_tests():
    path = HERE / "test_r4n.py"
    spec = importlib.util.spec_from_file_location("r4n_comparator_tests", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["r4n_comparator_tests"] = module
    spec.loader.exec_module(module)
    module.subject = sys.modules[__name__]
    suite = unittest.defaultTestLoader.loadTestsFromModule(module)
    result = unittest.TextTestRunner(stream=sys.stderr, verbosity=1).run(suite)
    if not result.wasSuccessful() or result.skipped:
        raise Failure("比較器の自己検査(test_r4n.py)が通らない(skip も不合格)")


def select(cases, through, only):
    if only is not None:
        chosen = [case for case in cases if case.name == only]
        if not chosen:
            raise Failure(f"--only のケース {only} が無い")
        return chosen
    return [case for case in cases if case.unit <= through]


def check_groups(counts, through):
    required = [group for unit in range(1, through + 1) for group in UNIT_GROUPS.get(unit, ())]
    empty = [group for group in required if counts.get(group, 0) == 0]
    if empty:
        raise Failure(f"流すべき群のケースが 0 件: {empty}")


def check_coverage(stderr_by_case, through):
    missing = []
    for parts, units in MESSAGE_UNITS.items():
        if min(units) > through:
            continue
        if not any(message_covered(parts, stderr) for stderr in stderr_by_case):
            missing.append("…".join(parts))
    if missing:
        raise Failure(f"旧版の文のうち、標準エラーに出すケースが無いもの: {missing}")


def binary_path(value):
    if not value or not os.path.isabs(value):
        raise Failure("--binary には検査入口の絶対パスを渡す")
    if not os.path.isfile(value) or not os.access(value, os.X_OK):
        raise Failure("--binary が実行可能な通常ファイルでない")
    return value


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description="R4N の比較器")
    parser.add_argument("--binary", required=True)
    parser.add_argument("--old-python", required=True)
    parser.add_argument("--through-unit", type=int, default=max(UNIT_GROUPS))
    parser.add_argument("--only")
    parser.add_argument("--require-netns", action="store_true")
    args = parser.parse_args(argv)
    if not 1 <= args.through_unit <= max(UNIT_GROUPS):
        raise Failure(f"--through-unit は 1〜{max(UNIT_GROUPS)}")
    check_runner()
    binary = binary_path(args.binary)
    netns = enter_netns(args.require_netns, argv)
    print(f"R4N: {netns}")
    started = time.monotonic()
    run_self_tests()
    check_messages()
    temp = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX))
    try:
        ctx = build_context(temp, binary, args.old_python)
        check_shim(ctx)
        check_fakes(ctx)
        check_frames(ctx)
        check_help_fixture(ctx)
        check_entry_refusals(ctx)
        cases = select(all_cases(), args.through_unit, args.only)
        counts, seconds, stderrs = {}, {}, []
        for case in cases:
            begin = time.monotonic()
            old = run_case(ctx, case)
            seconds[case.group] = seconds.get(case.group, 0.0) + time.monotonic() - begin
            counts[case.group] = counts.get(case.group, 0) + 1
            if old is not None:
                # 旧版の文の網羅は、旧版を流したケースの旧版の標準エラーだけで数える(固定期待のケースを数えない)。
                stderrs.append(old.stderr)
        for group in sorted(counts, key=lambda name: (GROUP_UNIT[name], name)):
            print(f"群 {group}(単位 {GROUP_UNIT[group]}): {counts[group]} 件・{seconds[group]:.1f} 秒")
        for line in ctx.notes:
            print(f"記録: {line}")
        print(f"記録: {len(ctx.notes)} 件(決定で差を認めた件と、順序を決めない件の残った回数と印のあった回数)")
        if args.only is None:
            check_groups(counts, args.through_unit)
            check_coverage(stderrs, args.through_unit)
        total = sum(counts.values())
        if total == 0:
            raise Failure("流したケースが 0 件")
    finally:
        shutil.rmtree(temp, ignore_errors=True)
        if temp.exists():
            print(f"R4N: 一時フォルダを消せない: {temp}", file=sys.stderr)
    scope = f"--only {args.only}" if args.only else f"単位 {args.through_unit} まで"
    print(f"R4N: 合格({scope}・{total} 件・{time.monotonic() - started:.1f} 秒)")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Failure as error:
        print(f"R4N: 不合格: {error}", file=sys.stderr)
        sys.exit(1)
