#!/usr/bin/env python3
"""R4N(#546)の比較器: 旧版 publish-guard.py(本家 CPython 3.10.11)と Rust の検査入口(publish_guard_contract)を比べる。

使い方(リポジトリの直下で):
    python3.10 -B native/ci/check_r4n.py --binary <検査入口の絶対パス> --old-python <本家 3.10.11 の python>
        [--through-unit <N>] [--only <ケース名>] [--require-netns] [--jobs <N>]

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
- `--jobs <N>`(既定 1)は、自己検査と前提の確かめを 1 回流した後、ケースを N 個の子の比較器(このスクリプトの内部用の引数
  `--worker`)に分けて流す。子はそれぞれ自分の一時フォルダ・代役・bare を持つ。選んだケースが全体でちょうど 1 回ずつ
  流れたことを名前の集合と件数で確かめ、群の件数・記録の行・旧版の文の網羅は、まとめた後の全体で確かめる。
  群の時間は、並べて流しても 1 件ごとの時間の合計を出す。
- 群(ケースのまとまり)ごとに件数と時間を出す。流すべき群の件数が 0 なら失敗にする。旧版の文(33 種類)のうち、
  止まる段の単位が N 以下の文には、その文を標準エラーに出すケースが 1 件以上あることを確かめる。
- 送る件(単位 4 から)は、送り先の bare・作業ツリーの設定と ref を、ケースと側ごとに同じ状態から始める。送ったかどうかは、
  bare の ref と、偽の `git-remote-https` と偽の `ssh` の記録で、旧版と Rust の両方を期待(`sent`)と照らしてから比べる。
- 旧版の呼出履歴の File 欄は、旧スクリプトと本家の標準ライブラリのパスだけを固定名(publish-guard.py・argparse.py
  など。2026-11-11 17:58・21:35 の決定)にしてから比べる。起動の失敗の `Current thread` の値は形だけを比べる(17:45)。
- 群 existing は、既存のテスト scripts/test_publish_guard.py の 22 件を、検査入口へ向けて流す 1 件のケース。
  `GUARD` を起動したテストがちょうど 22 件で、全件が通ったときだけ合格にする(skip も不合格。
  設定の hook を動かさない 2.54 より古い git での、その hook のテスト 1 件だけを除く)。
- 故障の注入: 旧版には native/ci/r4n_fault_shim.c を共有ライブラリにして差し込み、Rust には R4N_FAULT で同じ規則を渡す。
- 呼出履歴が途中で切れるケース(write2:budget:N)は、2026-11-11 22:26・22:38 の決定のとおり、切る規則を外した旧版の
  標準エラーを固定名にしてから N バイトで切ったものを期待にする。固定名の出力が N バイトに収まる(旧版だけが切れる)ときは、
  切る規則を外した旧版の結果に合わせ、件数を「記録」に出す。
"""
from __future__ import annotations

import argparse
import ast
import contextlib
import fcntl
import hashlib
import importlib.util
import json
import os
import pty
import re
import shlex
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
import traceback
import unittest
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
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
import git_env_standin  # noqa: E402
import stages  # noqa: E402

SCRIPTS = ROOT / "plugins/dev-workflow/skills/ship-task/scripts"
LEGACY_NAMES = ("publish-guard.py", "origin-repo.py", "git-config-digest.py")
SHIM_SOURCE = HERE / "r4n_fault_shim.c"
RECORDER_SOURCE = HERE / "r4n_state_probe.c"
HELP_FIXTURE = ROOT / "native/fixtures/r4n/help.json"
LINUX = sys.platform.startswith("linux")
MAC = sys.platform == "darwin"
PRELOAD = "DYLD_INSERT_LIBRARIES" if MAC else "LD_PRELOAD"
# 1 回の起動が止まったときに打ち切るための上限(比べる値ではない)。手元の最長は、実時間の 30 秒を待つ件で約 31 秒、
# それ以外で約 6 秒。CI の Mac は手元の最大 7.9 倍遅い見込みなので、約 45 秒の 2 倍より長くした。
RUN_TIMEOUT = 120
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
    ("git に渡す環境を作れない",): {2, 4},
    ("Git の設定が公開の間に変わった(送信は済んでいる)",): {4},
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
MESSAGE_COUNT = 35

FILE_LINE = re.compile(rb'^  File "([^"\n]*)", line (\d+), in ([^\n]*)$', re.M)
THREAD_RE = re.compile(rb"Current thread 0x([0-9a-f]+) \(most recent call first\):")
UNIT1_LEGACY_LINES = {383, 386, 387, 397}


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


def remote_reply(log, state_path):
    """何回目のつなぎかを、自分の記録(つなぎの命令の行の数。今の 1 件を含む)で数えて、その応答を返す。"""
    try:
        with open(state_path) as handle:
            state = json.load(handle)
    except FileNotFoundError:
        return {}
    with open(log) as handle:
        calls = [json.loads(line) for line in handle]
    count = sum(call.get("act") == "command" and call.get("line") == b"connect git-receive-pack\n".hex()
                for call in calls)
    return state.get(str(count), {})


def main():
    mode, log, pid = sys.argv[1], sys.argv[2], int(sys.argv[3])
    environ = kept(log, pid)
    if mode == "gh-fail":
        sys.stderr.write("r4n: 偽の gh(PATH)は使わない\n")
        return 1
    if mode == "ssh":
        bare, git, state_path, args = sys.argv[4], sys.argv[5], sys.argv[6], sys.argv[8:]
        if args == ["-G", "--", "git@github.com"]:
            # 状態の JSON の "G" が応答を決める(無ければ、判定を通る既定の設定を出して終了 0)。
            try:
                with open(state_path) as handle:
                    reply = json.load(handle).get("G")
            except FileNotFoundError:
                reply = None
            if reply is None:
                sys.stdout.write(SSH_G)
                return 0
            return behave(log, pid, dict({"stdout": SSH_G.encode().hex()}, **reply), caller=True)
        if len(args) >= 2 and args[-2:] == ["git@github.com", "git-receive-pack 'o/r.git'"] and all(
                arg in ("-o", "SendEnv=GIT_PROTOCOL") for arg in args[:-2]):
            note(log, pid, act="ssh-connect")
            execve(git, [b"git", b"receive-pack", os.fsencode(bare)], environ)
        note(log, pid, act="ssh-refused")
        return 255
    if mode == "remote":
        bare, git, state_path, argv0, args = sys.argv[4], sys.argv[5], sys.argv[6], sys.argv[7], sys.argv[8:]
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
                # 状態の JSON の "1"・"2" が、1 回目(送信)と 2 回目(dry-run)のつなぎの応答を決める
                # (stderr を標準エラーへ直接書く。config は作業のリポジトリの設定に書く。code があれば、つながずに終わる)。無ければ、そのままつなぐ。
                reply = remote_reply(log, state_path)
                sys.stderr.buffer.write(bytes.fromhex(reply.get("stderr", "")))
                sys.stderr.buffer.flush()
                if "config" in reply:
                    # 送っている間に、作業のリポジトリの設定が変わった形(git は作業ツリーの中で動いている)。
                    os.spawnv(os.P_WAIT, git, ["git", "config", *reply["config"]])
                if "code" in reply:
                    return int(reply["code"])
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
        if reply.get("read_bytes") is not None:
            # 決めた量だけ読んで、標準入力を閉じる(残りを書く側は EPIPE になる)。
            data = b""
            while len(data) < reply["read_bytes"]:
                piece = os.read(0, reply["read_bytes"] - len(data))
                if not piece:
                    break
                data += piece
            null = os.open(os.devnull, os.O_RDONLY)
            os.dup2(null, 0)
            os.close(null)
            note(log, pid, act="stdin-closed", data=data.hex())
        elif reply.get("read_stdin", key == "create"):
            note(log, pid, act="stdin", data=sys.stdin.buffer.read().hex())
        return behave(log, pid, reply)
    if mode == "git":
        state_path, real, args = sys.argv[4], sys.argv[5], sys.argv[7:]
        try:
            with open(state_path) as handle:
                state = json.load(handle)
        except FileNotFoundError:
            state = {}
        reply = lookup(state, args)
        forward = lambda: execve(real, [b"git", *[os.fsencode(arg) for arg in args]], environ)
        if reply is None:
            forward()
        # 確かめの子(24 語の大域の指定)が起動した偽の git だけ、起動したもの(確かめの子)を記録する。
        return behave(log, pid, reply, then=forward if reply.get("forward") else None,
                      caller="core.quotePath=false" not in args)
    note(log, pid, act="unknown-mode")
    return 125


def words(args):
    """git の引数のうち、大域の指定(-C <フォルダ>・-c <設定>・--で始まる指定)の後の語の並び。"""
    index = 0
    while index < len(args):
        if args[index] in ("-C", "-c"):
            index += 2
            continue
        if args[index].startswith("-"):
            index += 1
            continue
        return args[index:]
    return []


def lookup(state, args):
    """応答の選び方: 大域の指定の後の語の並びの、長い前方一致から順に探す。同じ長さでは、呼んだ側の印の付いた鍵
    (`parent:`〈publish-guard。core.quotePath=false の 26 語〉か `child:`〈確かめの子。24 語〉)を先に見る。
    末尾が `$` の鍵は、語の並びの全体と一致するときだけ選ぶ(`child:remote$` は `remote get-url …` に当てない)。"""
    if "core.quotePath=false" in args and "commit.gpgSign=false" not in args:
        # git に渡す組を作る補助の git は、いつも本物へ替わる
        return None
    who = "parent" if "core.quotePath=false" in args else "child"
    found = words(args)
    for length in range(len(found), 0, -1):
        for prefix in (who + ":", ""):
            key = prefix + " ".join(found[:length])
            for candidate in ((key + "$", key) if length == len(found) else (key,)):
                if candidate in state:
                    return state[candidate]
    return None


def proc_record(pid, role):
    """片付けのための記録(support_proc.record と同じ形に役の名前を足す)。置き場は、記録のフォルダの隣の procs。"""
    path = os.path.join(PROCS, "%d.json" % pid)
    with open(path + ".part", "w") as handle:
        handle.write(json.dumps({"pid": pid, "pgid": os.getpgid(pid), "role": role}))
    os.replace(path + ".part", path)


def behave(log, pid, reply, then=None, caller=False):
    """偽の道具の応答: SIGINT を捕まえる・孫を残す・出力を閉じる・待ちに入った印・信号を送った知らせを待つ・眠る・出力・終了値。
    片付けの記録には自分を残し、caller なら自分を起動した確かめの子も残す(親より長く生きうるため)。"""
    proc_record(pid, "tool")
    if caller:
        try:
            proc_record(os.getppid(), "caller")
        except OSError:
            pass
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
            handle.write(json.dumps({"pid": os.getpid(), "ppid": os.getppid()}))
        os.replace(reply["mark"] + ".part", reply["mark"])
    if reply.get("until"):
        # 比較器が信号を送った知らせ(<印>.sent)まで待つ(上限 until 秒)。送るのが遅れても、信号の前に終わらない。
        deadline = time.monotonic() + reply["until"]
        while not os.path.exists(reply["mark"] + ".sent") and time.monotonic() < deadline:
            time.sleep(0.005)
    if reply.get("sleep"):
        time.sleep(float(reply["sleep"]))
    if reply.get("finished"):
        # 眠りを終えて自分で終わった印(親が 0.25 秒で SIGKILL を送れば書かれない)。
        note(log, pid, act="finished")
    if then is not None:
        # 眠った後に本物の道具へ替わる(出力と終了値は本物の道具のもの)。
        then()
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
    # 偽の ssh の `-G` の応答の状態のファイル。
    ssh_state: Path = None
    # 偽の git-remote-https のつなぎの応答の状態のファイル。
    remote_state: Path = None

    def clear(self):
        for item in self.logs.iterdir():
            item.unlink()
        for state in (self.git_state, self.ssh_state, self.remote_state):
            if state is not None and state.exists():
                state.unlink()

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


def git_env_tools(directory):
    """git に渡す組を作る補助(`diff-snapshot.sh --git-env`)が使う道具だけを、専用の PATH に足す。"""
    # 代用品(Mac)は、bash のほかを使わない。
    for name in ("bash",) if git_env_standin.needed() else ("bash", "mktemp", "rm", "timeout", "true"):
        found = shutil.which(name)
        if found is None:
            raise Failure(f"{name} が無い")
        (directory / name).symlink_to(os.path.realpath(found))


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
    git_env_tools(bin_dir)
    ssh_state = fakes / "ssh-state.json"
    ssh = write_fake(bin_dir / "ssh", helper, logs / "ssh.jsonl", "ssh", "ssh", (bare, real_git, ssh_state))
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
    remote_state = fakes / "remote-state.json"
    for name in ("git-remote-https", "git-remote-http", "git-remote-ftp", "git-remote-ftps"):
        target = exec_dir / name
        if target.is_symlink() or target.exists():
            target.unlink()
        made = write_fake(target, helper, logs / "remote.jsonl", name, "remote", (bare, real_git, remote_state),
                          mark=REMOTE_MARK)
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
        git_env_tools(directory)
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
    # gh だけの E2BIG: 本物の git のある既定の形の後ろに、長いパスのフォルダ(make_long_gh が作る)を足す。
    paths["long-gh"] = f"{bin_dir}:{long_folder(temp)}"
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
                 recorder.with_name(recorder.name + ".failed"), ssh_state, remote_state)


# ---------------------------------------------------------------- 旧版の写し

def git_env_script(scripts):
    """git に渡す組を作る補助を、旧版が探す場所(`../../do-task/scripts/`)に置く。"""
    target = scripts.parents[1] / "do-task" / "scripts"
    target.mkdir(parents=True)
    if git_env_standin.needed():
        git_env_standin.write_script(target / "diff-snapshot.sh")
    else:
        shutil.copyfile(SCRIPTS.parents[1] / "do-task/scripts/diff-snapshot.sh", target / "diff-snapshot.sh")


def legacy_tree(temp, limits=None):
    """旧版の 3 本の写し(`skills/ship-task/scripts/`)。limits(git, gh, ssh, digest の字面)なら 4 行を置き換える。"""
    label = "product" if limits is None else "limits-" + "-".join(limits).replace(".", "_")
    scripts = temp / "legacy" / label / "skills" / "ship-task" / "scripts"
    if scripts.is_dir():
        return scripts
    scripts.mkdir(parents=True)
    git_env_script(scripts)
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


# 群 layout の旧版の配置(兄弟のスクリプトが無い・symlink から起動する・origin-repo.py が dict でない JSON か
# JSON でない行を出す)。Rust は兄弟がそろった旧版と同じ結果になる(23:19 の決定と D5)。
LAYOUTS = {
    "missing-origin": "公開前のローカル照合が失敗した",
    "missing-digest": "公開前のローカル照合が失敗した",
    "symlink": "公開前のローカル照合が失敗した",
    "origin-list": "origin の判定を読めない",
    "origin-text": "origin の判定を読めない",
}


def layout_tree(temp, variant, base):
    """旧版の写しの配置を 1 つ作る(base は時間の上限を当てた写し)。"""
    if variant not in LAYOUTS:
        raise Failure(f"未知の配置: {variant}")
    scripts = temp / "legacy" / f"layout-{variant}-{base.parents[2].name}" / "skills" / "ship-task" / "scripts"
    if scripts.is_dir():
        return scripts
    scripts.mkdir(parents=True)
    git_env_script(scripts)
    if variant == "symlink":
        # 兄弟の無いフォルダに、旧版への symlink だけを置く(`Path(__file__).with_name` は symlink の隣を見る)。
        (scripts / "publish-guard.py").symlink_to(base / "publish-guard.py")
        return scripts
    for name in LEGACY_NAMES:
        if (variant, name) in (("missing-origin", "origin-repo.py"), ("missing-digest", "git-config-digest.py")):
            continue
        shutil.copyfile(base / name, scripts / name)
    if variant in ("origin-list", "origin-text"):
        line = "[]" if variant == "origin-list" else "not json"
        (scripts / "origin-repo.py").write_text(f"print({line!r})\n")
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
    # 流しているケースだけの作業ツリー(@CASE@)と、その初めの状態(無ければ None と空)。
    case_dir: Path = None
    case_initial: dict = field(default_factory=dict)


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


def read_refs(ctx, directory):
    """フォルダの ref の一覧(1 行に `<名前> <object ID>`)。読めなければ失敗にする(空どうしで一致させない)。"""
    done = run_command([ctx.real_git, "-C", str(directory), "for-each-ref", "--format=%(refname) %(objectname)"],
                       cwd=str(ctx.temp), env=ctx.base_env, timeout=RUN_TIMEOUT)
    if done.returncode != 0:
        raise Failure(f"ref を読めない: {directory}: {done.stderr[-300:]!r}")
    return done.stdout.decode()


def ref_values(text):
    """read_refs の一覧を、名前から object ID への辞書にする(行は \n だけで分ける。U+2028 などを含む名前がある)。"""
    return dict(line.split(" ") for line in text.split("\n") if line)


def tree_state(ctx, directory):
    """作業ツリー 1 つの設定と ref(追跡設定を書いたか・送った後の refs/remotes の更新の比較に使う)。"""
    return {"config": (directory / ".git" / "config").read_bytes().hex(), "refs": read_refs(ctx, directory)}


def world_state(ctx):
    """送り先の ref と、作業ツリー(ケースだけの作業ツリーがあれば、それも)の設定と ref。"""
    state = {"refs": read_refs(ctx, ctx.bare), "work": tree_state(ctx, ctx.work)}
    if ctx.case_dir is not None:
        state["case"] = tree_state(ctx, ctx.case_dir)
    return state


def initial_state(ctx):
    """流しているケースの初めの状態(world_state と同じ形)。"""
    return dict(ctx.initial, **ctx.case_initial)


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
    # ケースだけの作業ツリー(@CASE@。作業ツリーの写しを作った後に当てる関数。単位 3 の origin・設定の形)。
    world: object = None
    # 偽の ssh の `-G` の応答(状態の JSON の "G"。@MARK@ は待ちに入った印のファイル)。
    ssh_state: dict | None = None
    # 群 layout: 旧版の写しの配置の形と、その配置の旧版の最後の行(Rust は兄弟がそろった旧版と比べる)。
    layout: str | None = None
    layout_last: str | None = None
    # 旧版をこの配置の写しで起動する(群 layout の比較器の中だけで使う)。
    legacy_layout: str | None = None
    # 偽の git-remote-https のつなぎの応答(状態の JSON。"1" は送信・"2" は dry-run)。
    remote_state: dict | None = None
    # 送ったか: (送り先のブランチが --sha になるか, 送り先へつないだ回数)。単位 4 から後のケースは必須。旧版と Rust の両方で照らす。
    sent: tuple | None = None
    # 環境に同じ名前で重ねて置く値(DEV_WORKFLOW_LOOP_ITER だけ。この並びのまま、環境の終わりに置く)。
    repeat_env: tuple = ()
    # 偽の gh の応答(命令 create・api ごと。"text" は標準出力の字面で、@SHA@ を先頭の SHA に替える)。
    gh: dict | None = None
    # 旧版と Rust のそれぞれの結果に当てる、ケースだけの確かめ(ctx, case, result, side)。
    check: object = None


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
    # 起動の直前(準備の後)の送り先の ref(sent を持つケースだけ)。
    start_refs: str | None = None


def resolve(ctx, value, extra=None):
    if isinstance(value, bytes):
        return value
    marks = {"@WORK_LOCAL@": str(ctx.work_local), "@WORK@": str(ctx.work), "@MISSING@": str(ctx.missing),
             "@FILE@": str(ctx.afile), "@SHA@": ctx.sha, "@TREE@": ctx.tree, "@GH@": str(ctx.fakes.gh),
             "@TEMP@": str(ctx.temp), "@SSH@": str(ctx.fakes.ssh), **(extra or {})}
    for mark, replacement in marks.items():
        value = value.replace(mark, replacement)
    return value


def case_world(ctx, case):
    """ケースだけの作業ツリー(作業ツリーの写し。origin は HTTPS_URL)を 1 回だけ作り、ケースの形を当てる。"""
    path = ctx.temp / "worlds" / case.name
    if path.is_dir():
        return path
    path.parent.mkdir(exist_ok=True)
    git(ctx, "clone", "-q", "--no-local", str(ctx.work), str(path))
    git(ctx, "-C", str(path), "remote", "set-url", "origin", HTTPS_URL)
    if case.world is not None:
        case.world(ctx, path)
    return path


def config_digest(ctx, directory):
    """作業ツリーの設定の確認値(旧 git-config-digest.py を、比較器の Python と本物の git で流した値)。"""
    done = run_command([sys.executable, "-B", str(SCRIPTS / "git-config-digest.py"), "--dir", str(directory)],
                       cwd=str(ctx.temp), env=ctx.base_env, timeout=RUN_TIMEOUT)
    value = done.stdout.decode().strip()
    if done.returncode != 0 or not re.fullmatch(r"sha256:[0-9a-f]{64}", value):
        raise Failure(f"設定の確認値を作れない: {directory}: {done.stderr[-300:]!r}")
    return value


def push_url_digest(ctx, directory):
    """作業ツリーの本当の push URL の確認値(旧版の :207-210 と同じ作り方)。"""
    urls = read_urls(ctx, str(directory), ctx.base_env, True)
    if urls is None or len(urls) != 1:
        raise Failure(f"push URL の確認値を作れない: {directory}: {urls}")
    return "sha256:" + hashlib.sha256(urls[0].encode("utf-8", "surrogateescape")).hexdigest()


def case_marks(ctx, case):
    """ケースの引数の印: @CASE@(ケースだけの作業ツリー)・@DIGEST@(--dir になる作業ツリーの設定の確認値)・
    @PUSH_DIGEST@(その push URL の確認値)・@HEAD@(その先頭の SHA)。ケースだけの作業ツリーの初めの状態も控える。"""
    ctx.case_dir, ctx.case_initial = None, {}
    # 前のケースが共有の作業ツリーに書いた追跡設定を消してから、確認値を作る(ケースの順で結果が変わらないように)。
    restore_world(ctx)
    texts = [arg for arg in case.argv if isinstance(arg, str)]
    makers = {"@DIGEST@": config_digest, "@PUSH_DIGEST@": push_url_digest,
              "@HEAD@": lambda ctx, path: git(ctx, "-C", str(path), "rev-parse", "HEAD").decode().strip()}
    used = [mark for mark in makers if any(mark in arg for arg in texts)]
    own = case.world is not None or any("@CASE@" in arg for arg in texts)
    if not own and not used:
        return {}
    directory = case_world(ctx, case) if own else ctx.work
    if own:
        ctx.case_dir = directory
        ctx.case_initial = {"case": tree_state(ctx, directory)}
    return {"@CASE@": str(directory), **{mark: makers[mark](ctx, directory) for mark in used}}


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
    """旧版(publish-guard.py:369-381)と同じ 13 個の引数の parser。安全の確かめで実効値を読むだけに使う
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
            # 通常のファイル(か、それを指す symlink)だけを読む(FIFO などを開いて止まらない)。種類も確認値に入れる。
            info = os.lstat(path)
            digest.update(f"<{stat.S_IFMT(info.st_mode)}>".encode())
            if stat.S_ISLNK(info.st_mode):
                digest.update(os.fsencode(os.readlink(path)))
                info = os.stat(path)
            if stat.S_ISREG(info.st_mode):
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


class Pairs:
    """同じ名前を重ねて持てる環境(os.execve は keys と values の並びをそのまま渡す)。"""

    def __init__(self, items):
        self.items = [(bytes.fromhex(key), bytes.fromhex(value)) for key, value in items]

    def __len__(self):
        return len(self.items)

    def __getitem__(self, name):
        return dict(self.items)[name]

    def keys(self):
        return [key for key, _ in self.items]

    def values(self):
        return [value for _, value in self.items]


os.execve(argv[0], argv, Pairs(spec["env"]))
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
    if checked is None:
        raise Failure(f"{case.name}/{side}: 安全の確かめ(safety)の前に起動しようとした")
    prepare_world(ctx, case)
    for directory, fingerprint in checked.items():
        if config_fingerprint(ctx, directory, env) != fingerprint:
            raise Failure(f"{case.name}/{side}: 安全の確かめの後に、git の設定が変わった: {directory}")
    ctx.fakes.clear()
    for item in ctx.fakes.procs.iterdir():
        item.unlink()
    mark = ctx.temp / "marks" / "mark"
    mark.parent.mkdir(exist_ok=True)
    mark.unlink(missing_ok=True)
    mark.with_name("mark.sent").unlink(missing_ok=True)
    if case.state is not None:
        text = json.dumps(case.state).replace("@MARK@", str(mark)).replace("@SHA_HEX@", ctx.sha.encode().hex())
        ctx.fakes.git_state.write_text(text)
    if case.ssh_state is not None:
        ctx.fakes.ssh_state.write_text(json.dumps(case.ssh_state).replace("@MARK@", str(mark)))
    if case.remote_state is not None:
        ctx.fakes.remote_state.write_text(json.dumps(case.remote_state))
    # 応答の無いケースは空にする(前のケースの応答を残さない)。
    ctx.fakes.gh_state.write_text(json.dumps(gh_replies(ctx, case)).replace("@MARK@", str(mark)))
    fault = case.fault if fault is ... else fault
    if side == "old":
        tree = legacy_tree(ctx.temp, case.limits)
        if case.legacy_layout is not None:
            tree = layout_tree(ctx.temp, case.legacy_layout, tree)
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
    if case.repeat_env and (set(name for name, _ in case.repeat_env) != {"DEV_WORKFLOW_LOOP_ITER"}
                            or "DEV_WORKFLOW_LOOP_ITER" in env):
        raise Failure(f"{case.name}: 環境に重ねて置けるのは DEV_WORKFLOW_LOOP_ITER だけ(env には書かない)")
    if redirect or case.launch or case.repeat_env:
        spec = {"redirect": redirect, "directory": str(ctx.temp), **(case.launch or {}),
                "env": [[os.fsencode(key).hex(), os.fsencode(value).hex()] for key, value in
                        (*env.items(), *case.repeat_env)]}
        command = [sys.executable, "-I", "-c", LAUNCH, json.dumps(spec), *command]
        # 起動の補助は、差し込みの変数を受け取らない(本体へは spec の環境で渡す)。
        launcher_env = {key: value for key, value in env.items() if key not in SHIM_KEYS}
        launcher_env.setdefault("PATH", os.defpath)
    return [os.fsencode(item) if isinstance(item, str) else item for item in command], launcher_env, masters


def gh_replies(ctx, case):
    """偽の gh の状態の JSON(ケースの "text" を標準出力の 16 進にする)。"""
    replies = {}
    for key, reply in (case.gh or {}).items():
        reply = dict(reply)
        if "text" in reply:
            text = reply.pop("text")
            data = text if isinstance(text, bytes) else text.replace("@SHA@", ctx.sha).encode()
            reply["stdout"] = data.hex()
        replies[key] = reply
    return replies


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
        if value is not None and not support_proc.wait_gone(value[0]):
            left.append(role)
    remaining = support_proc.cleanup(ctx.temp, records=records)
    if remaining:
        raise Failure(f"偽の道具と孫を片付けられない: {remaining}")
    for path in records:
        path.unlink(missing_ok=True)
    return sorted(left)


# 残る子と孫を、直後と 11 秒後(Mac は 20 秒後)の 2 回数える群(確かめの子が親より長く生きうる。親だけへの SIGTERM の後は判定を続け、
# `ssh -G` に 10 秒の上限で SIGKILL を送る)。2 回目の後に偽の道具の記録を読む(続けた子の呼出しも比べる)。
# Mac は起動が遅い見込みなので、続けた子が後の git を起動し終えるまで長く待つ(偽の道具の眠りの 30 秒よりは短い)。
TWICE_GROUPS = frozenset({"sigint-child", "sigterm-child", "timeout-child", "timeout-real-child"})
RESIDUE_LATER = 20.0 if MAC else 11.0


def residue_counts(ctx, later=RESIDUE_LATER):
    """偽の道具と孫と、それを起動したもののうち、残る物の役の名前の並びを、直後と later 秒後に数える(各回の生死は
    support_proc の wait_gone の 1 秒で決める。終わる途中の物は、消えるまで待つ)。後の回は、その間に新しく記録された物も数える。数えた後に片付ける。"""
    def count():
        left = []
        records = sorted(ctx.fakes.procs.glob("*.json"))
        for path in records:
            value = support_proc.read_record(path)
            try:
                role = json.loads(path.read_text()).get("role", "tool")
            except (OSError, ValueError):
                role = "tool"
            if value is not None and not support_proc.wait_gone(value[0]):
                left.append(role)
        return records, tuple(sorted(left))
    _, first = count()
    time.sleep(later)
    records, second = count()
    remaining = support_proc.cleanup(ctx.temp, records=records)
    if remaining:
        raise Failure(f"偽の道具と孫を片付けられない: {remaining}")
    for path in records:
        path.unlink(missing_ok=True)
    return (first, second)


def has_residue(residue):
    """残った物があるか(2 回数えた群は、どちらかの回)。"""
    if residue and isinstance(residue[0], tuple):
        return any(residue)
    return bool(residue)


def check_sent(case, argv, result, side):
    """送ったかどうかの確かめ(旧版と Rust の両方に当てる。どちらも送らないまま一致した実行を合格にしない)。

    手元の bare の ref が、送ったケースでは起動の前の ref のうち --branch だけを --sha に替えたもの(ほかの枝とタグは
    変わらない)、送らないケースでは起動の前と同じであることと、偽の git-remote-https と偽の ssh の記録の、送り先へつないだ
    回数を照らす。gh の呼出しも照らす: 応答(gh)の無いケースは PR を作る前に終わるので 0 件、応答のあるケースは作成と照合の
    順に高々 1 回ずつ(作った PR を閉じるなど、ほかの命令を起動しない)。
    """
    if case.sent is None:
        if needs_sent(case):
            raise Failure(f"{case.name}: 単位 4 から後のケースは、送ったか(sent)を持つ")
        return
    pushed, connects = case.sent
    args = effective_args(argv)
    refs = ref_values(result.start_refs)
    if pushed:
        refs[f"refs/heads/{args.branch}"] = args.sha
    found = ref_values(result.state["refs"])
    if found != refs:
        raise Failure(f"{case.name}/{side}: 送り先の ref が期待と違う(期待 {refs}・実際 {found})")
    connect = b"connect git-receive-pack\n".hex()
    count = sum(call.get("act") == "ssh-connect" or (call.get("act") == "command" and call.get("line") == connect)
                for call in result.calls)
    if count != connects:
        raise Failure(f"{case.name}/{side}: 送り先へつないだ回数が期待と違う(期待 {connects}・実際 {count})")
    words = [[bytes.fromhex(arg) for arg in call.get("args", [])] for call in result.calls
             if call.get("name") in ("gh", "path-gh")]
    kinds = [b"create" if args[:2] == [b"pr", b"create"] else b"".join(args[:1]) for args in words]
    if case.gh is None and kinds:
        raise Failure(f"{case.name}/{side}: gh を起動した")
    if kinds != [b"create", b"api"][:len(kinds)]:
        raise Failure(f"{case.name}/{side}: gh の呼出しが、作成と照合の順でない: {kinds}")


def needs_sent(case):
    return case.unit in (4, 5) or case.group in UNIT_GROUPS[4]


def check_side(ctx, case, argv, result, side):
    """1 つの側の結果に当てる確かめ(偽の git の呼出しの並び・送ったか・ケースだけの確かめ)。"""
    check_git_calls(case, result, side)
    check_sent(case, argv, result, side)
    if case.check is not None:
        case.check(ctx, case, result, side)


def execute(ctx, case, side, env, argv, checked, fault=...):
    """1 回の実行(旧版か Rust)。run_command で起動し、必要なら launcher で fd と信号の扱いを付け替える。

    checked は安全の確かめが返した、フォルダごとの設定の確認値。起動の直前に同じであることを確かめる
    (確かめた状態と、子が見る状態を同じにする)。fault は故障の規則(既定はケースの規則)。
    """
    command, launcher_env, masters = launch_parts(ctx, case, side, env, argv, checked, fault)
    start_refs = None if case.sent is None else read_refs(ctx, ctx.bare)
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
    if case.group in TWICE_GROUPS:
        left = residue_counts(ctx)
        return Result(done.returncode, stdout, done.stderr, ctx.fakes.read(), world_state(ctx), residue=left,
                      start_refs=start_refs)
    calls = ctx.fakes.read()
    return Result(done.returncode, stdout, done.stderr, calls, world_state(ctx), residue=residue(ctx),
                  start_refs=start_refs)


SIGNALS = {"SIGINT": signal.SIGINT, "SIGTERM": signal.SIGTERM}
# 偽の道具の印が現れてから SIGINT を送るまでの秒数。
# - 根拠: 印の直後に送ると、旧版がまだ子の起動の途中(Popen の中。子を止める処理に入る前)にいることがある。そこで届いた
#   SIGINT は、旧版の子だけを残す(Issue #585)。待ちに入った後に届くよう、少し待ってから送る。
# - 管理担当の判断(2026-12-27): R4J の判断(2026-11-28。check_r4j.py の SIGNAL_DELAY)を R4N にも当てる。起動の途中に届く
#   競り合いは比べない。旧版との差は新しく認めない。
# - SIGTERM(旧版は、どの時点でも既定の扱いで終わる)と、試す処理が自分を止めた所へ送る stop では待たない。
SIGNAL_DELAY = 0.5


def execute_signal(ctx, case, side, env, argv, checked):
    """信号を送るケースの 1 回の実行。

    設計の「参考実装」の比較器の行の例外 (1)(2) の形: `subprocess.Popen(start_new_session=True)` で起動し、偽の git が
    待ちに入った印のファイルを待ってから、試す処理の pid へ `os.kill` で送る(pid2 は 0.05 秒の後にもう 1 回)。
    SIGINT は、印から SIGNAL_DELAY 秒待ち、試す処理がまだ動いていることを確かめてから送る(理由は SIGNAL_DELAY の注)。
    群全体へ送る(group・group2)ときだけ、試す処理の群へ support_proc.signal_group で送る(Mac は、回収前の終了済みだけが
    残る群へ EPERM を返すため。2 回目の前に群の全員が終わっていることがある)。片付けは support_proc.cleanup で行う。
    stop は、故障の規則 read:pause で試す処理が自分を SIGSTOP で止めるのを待ってから送り、SIGCONT で続けさせる。
    """
    how, name = case.signal
    command, launcher_env, masters = launch_parts(ctx, case, side, env, argv, checked, ...)
    if masters:
        raise Failure(f"{case.name}: 信号を送るケースは疑似端末を使わない")
    mark = ctx.temp / "marks" / "mark"
    start_refs = None if case.sent is None else read_refs(ctx, ctx.bare)
    process = subprocess.Popen(command, cwd=str(ctx.temp), env=launcher_env, start_new_session=True,
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + RUN_TIMEOUT
        while how == "stop" and not stopped(process):
            if process.returncode is not None or time.monotonic() > deadline:
                raise Failure(f"{case.name}/{side}: 試す処理が本文の読み込みで止まらない(終了 {process.returncode})")
            time.sleep(0.005)
        while how != "stop" and not mark.exists():
            if process.poll() is not None or time.monotonic() > deadline:
                raise Failure(f"{case.name}/{side}: 偽の git が待ちに入らない({early_end(process)})")
            time.sleep(0.005)
        number = SIGNALS[name]
        if how != "stop" and number == signal.SIGINT:
            time.sleep(SIGNAL_DELAY)
            if process.poll() is not None:
                raise Failure(f"{case.name}/{side}: 信号を送る前に、試す処理が終わった(終了 {process.returncode})")
        # 送り先: 試す処理(pid・pid2)、その群(group・group2)、偽の道具を起動した確かめの子(child・child2。
        # 待ちに入った印の ppid)。2 が付くものは 0.05 秒の後にもう 1 回送る。
        target = process.pid
        if how in ("child", "child2"):
            target = json.loads(mark.read_text())["ppid"]
            if target == process.pid:
                raise Failure(f"{case.name}/{side}: 印を書いた偽の道具を、確かめの子でなく試す処理が起動した")
        def send():
            if how in ("group", "group2"):
                support_proc.signal_group(target, number, reap=process.poll)
            else:
                os.kill(target, number)
        sent = time.monotonic()
        send()
        mark.with_name("mark.sent").touch()      # 応答の until が、これを待っている
        if how == "stop":
            os.kill(target, signal.SIGCONT)
        if how in ("pid2", "group2", "child2"):
            time.sleep(0.05)
            try:
                send()
            except ProcessLookupError:
                pass
        stdout, stderr = process.communicate(timeout=RUN_TIMEOUT)
        waited = time.monotonic() - sent
    finally:
        if process.poll() is None:
            support_proc.cleanup(ctx.temp, children=[process])
    if case.group in TWICE_GROUPS:
        left = residue_counts(ctx)
        return Result(process.returncode, stdout, stderr, ctx.fakes.read(), world_state(ctx), residue=left,
                      waited=waited, start_refs=start_refs)
    calls = ctx.fakes.read()
    return Result(process.returncode, stdout, stderr, calls, world_state(ctx), residue=residue(ctx), waited=waited,
                  start_refs=start_refs)


def early_end(process):
    """信号を送る前に止めた理由に足す、試す処理の終わり方。"""
    if process.returncode is None:
        return f"{RUN_TIMEOUT} 秒待っても、終わりもしない"
    os.set_blocking(process.stderr.fileno(), False)      # 残った孫がパイプを持っていても、待たない
    stderr = process.stderr.read1(65536) or b""
    return f"終了 {process.returncode}・標準エラー {stderr[-600:]!r}"


def stopped(process):
    """試す処理(比較器の直接の子)が信号で止まっているか(待たずに見る)。終わっていれば終了値を process に入れる。"""
    pid, status = os.waitpid(process.pid, os.WNOHANG | os.WUNTRACED)
    if pid == 0:
        return False
    if os.WIFSTOPPED(status):
        return os.WSTOPSIG(status) == signal.SIGSTOP
    process.returncode = os.waitstatus_to_exitcode(status)
    return False


def waited_class(seconds):
    """信号から親が終わるまでの時間の、ゆるい区分(0.24 秒未満・0.24〜2 秒・それより長い)。"""
    if seconds < 0.24:
        return "0.24 秒未満"
    return "0.24〜2 秒" if seconds < 2.0 else "2 秒より長い"


# 旧版と Rust の 1 組を測ってよい回数(最初の 1 回を含む。#618)。時間の区分の違い(compare_waited)と、道具が先に終わった回
# (measure_pair)の、測り直しの合計(#623)。
WAIT_ATTEMPTS = 3


def compare_waited(ctx, case, old, rust, again, tries):
    """待った時間の区分を比べる。違えば、`again()` で旧版と Rust の組を測り直す(片方だけを測り直さない)。
    `tries` は、測った組の数だけを持つ並び(`again()` が足す)。

    機械の一時的な遅れは、片方の時間だけを隣の区分へ動かす。待たない・待ち過ぎる不具合は、測り直しても続けて違うので、
    WAIT_ATTEMPTS 回測ってもそろわなければ不合格にする。旧版が待ったのに Rust が待たずに終わった回は、遅れでは起きないので、測り直さずに
    不合格にする(測り直しの回も同じ)。SIGINT を無視して起動する件だけは、送るのが遅れると時間が短くなるので、測り直す。値・終了値・出力・後始末の不一致は `again()` の中で、その場で不合格になる。
    """
    seen = []
    while waited_class(old.waited) != waited_class(rust.waited):
        if rust.waited < 0.24 <= old.waited and not (case.launch or {}).get("ignore_sigint"):
            raise Failure("\n".join([f"{case.name}: SIGINT の後、旧版は待ったのに、Rust は待たずに終わった(旧版 {old.waited:.3f} 秒・"
                                     f"Rust {rust.waited:.3f} 秒)", *seen]))
        seen.append(f"{case.name}: 測り直し: SIGINT から親が終わるまでの時間の区分が違った(旧版 {old.waited:.3f} 秒・"
                    f"Rust {rust.waited:.3f} 秒。{tries[0]}/{WAIT_ATTEMPTS} 回目)")
        print(seen[-1], file=sys.stderr, flush=True)
        if tries[0] >= WAIT_ATTEMPTS:
            raise Failure("\n".join([f"{case.name}: SIGINT から親が終わるまでの時間の区分が、{WAIT_ATTEMPTS} 回測ってもそろわない",
                                     *seen]))
        try:
            old, rust = again()
        except (Failure, Stopped) as error:
            # 子の比較器の標準エラーは、不合格のとき親に届かない。測り直したことを、不合格の文に入れる。
            raise type(error)("\n".join([str(error), *seen])) from error
        except Exception as error:
            raise Failure("\n".join([f"{case.name}: {error!r}", *seen])) from error
    ctx.notes += seen


def finished_late(case, pair):
    """親が終わるのが遅れ、SIGKILL の前に偽の道具が自分で終わった(finished を書いた)側と秒数の並び。

    眠りの 1.5 秒より早く親が終わったのに印がある側は数えない(時間では説明できないので、測り直さずに不合格にする)。"""
    if case.repeat != 1 or case.signal != ("pid", "SIGINT"):
        return []
    return [f"{side} {result.waited:.3f} 秒" for side, result in zip(("旧版", "Rust"), pair)
            if any(call.get("act") == "finished" for call in result.calls) and result.waited >= 1.4]


def measure_pair(ctx, case, env, argv, checked, tries):
    """信号を 1 回ずつ送る件の、旧版と Rust の 1 組。親だけへの SIGINT で、偽の道具が先に自分で終わった回だけ、組を測り直す(#623)。

    測り直す回も、finished の印のほかの違いは、その場で不合格にする。WAIT_ATTEMPTS 回目の組は、そのまま返す
    (片側だけに印があれば、呼出しの記録の違いで不合格になる)。`tries` は、測った組の数だけを持つ並び(ここで足す)。"""
    while True:
        pair = []
        tries[0] += 1
        for side in ("old", "rust"):
            pair.append(normalized(ctx, case, side, execute_signal(ctx, case, side, env, argv, checked)))
        for side, result in zip(("old", "rust"), pair):
            check_side(ctx, case, argv, result, side)
        late = finished_late(case, pair)
        if not late or tries[0] >= WAIT_ATTEMPTS:
            return pair
        compare(case, *(replace(result, calls=[call for call in result.calls if call.get("act") != "finished"])
                        for result in pair), ctx.notes)
        ctx.notes.append(f"{case.name}: 測り直し: 親が終わるのが遅れ、偽の道具が先に自分で終わった({'・'.join(late)}。"
                         f"{tries[0]}/{WAIT_ATTEMPTS} 回目)")
        print(ctx.notes[-1], file=sys.stderr, flush=True)


def restore_tree(ctx, directory, initial):
    """作業ツリー 1 つの設定と ref を、初めの状態に戻す。"""
    (directory / ".git" / "config").write_bytes(bytes.fromhex(initial["config"]))
    wanted = ref_values(initial["refs"])
    found = ref_values(read_refs(ctx, directory))
    for name in sorted(set(found) - set(wanted)):
        git(ctx, "-C", str(directory), "update-ref", "--no-deref", "-d", name)
    for name, value in wanted.items():
        if found.get(name) != value:
            git(ctx, "-C", str(directory), "update-ref", name, value)


def restore_world(ctx):
    """送り先と作業ツリーの設定と ref を、初めの状態に戻す(前の実行が送ったときと、準備が送り先に置いたときだけ)。
    送り先の bare は作り直す(ケースと側ごとに、同じ状態から始める)。"""
    initial = initial_state(ctx)
    if world_state(ctx) == initial:
        return
    shutil.rmtree(ctx.bare)
    git(ctx, "init", "-q", "--bare", str(ctx.bare))
    restore_tree(ctx, ctx.work, initial["work"])
    if ctx.case_dir is not None:
        restore_tree(ctx, ctx.case_dir, initial["case"])
    if world_state(ctx) != initial:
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


def whole_stderr(label, data):
    """不合格の文と記録の行に入れる、標準エラーの全文(1 行に収まる形)。"""
    return f"{label}の標準エラーの全文 {data!r}"


def normalize_old(ctx, case, data):
    """旧版の呼出履歴の File 欄の、旧スクリプトと本家の標準ライブラリのパスだけを固定名にする。"""
    names = path_map(ctx)

    def replace(found):
        path = found.group(1)
        if path not in names:
            raise Failure(f"{case.name}: 旧版の呼出履歴に、固定名に対応づけられないパスがある: {path!r}・"
                          f"{whole_stderr('旧版', data)}")
        return b'  File "' + names[path] + b'", line ' + found.group(2) + b", in " + found.group(3)

    text = FILE_LINE.sub(replace, data)
    if text.count(b'  File "') != len(FILE_LINE.findall(text)):
        raise Failure(f"{case.name}: 旧版の呼出履歴の File 欄が途中で切れている(この単位の決まりの外)・"
                      f"{whole_stderr('旧版', data)}")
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
        problems += [whole_stderr("旧版", old.stderr), whole_stderr("Rust", rust.stderr)]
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


HELPER_SIGNALS = {signal.SIGALRM, signal.SIGCHLD, signal.SIGHUP, signal.SIGINT, signal.SIGQUIT, signal.SIGTERM}


def without_launcher(call):
    """組を作る補助の git の記録から、起動した物(旧版は bash の中の `timeout`・Rust は直の起動)で決まる 3 つを外したもの:
    bash が付ける変数 `_` の値と、標準の 3 つの fd の種類(旧版は /dev/null と一時ファイル、Rust はパイプ)と、`timeout` が
    既定へ戻す信号(HELPER_SIGNALS)の無視。"""
    item = dict(call)
    if "env" in item:
        item["env"] = ["5f3d" if entry.startswith("5f3d") else entry for entry in item["env"]]
    if item.get("state"):
        item["state"] = {**item["state"], "fds": [fd[:2] if fd[0] < 3 else fd for fd in item["state"]["fds"]],
                         "signals": ["" if number in HELPER_SIGNALS else how
                                     for number, how in enumerate(item["state"]["signals"], 1)]}
    return item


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
        if call.get("name") == "git" and "args" in call and for_git_env(call["args"]):
            item = without_launcher(item)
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
    if result.code == 0 and stdout.lower().startswith(b"https://"):
        return {5}
    return set()


# 旧版の関数の行の範囲と、そこで止まる段の単位(呼出履歴のいちばん内側の、補助でない旧版の行で決める)。
LEGACY_RANGES = ((58, 146, None), (149, 169, 2), (172, 213, 3), (215, 237, 4), (240, 331, 5), (335, 340, 2),
                 (341, 342, 3), (343, 348, 4), (349, 353, 2), (355, 356, 3), (357, 362, 4), (363, 365, 5),
                 (368, 388, 1))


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


def for_git_env(args):
    """git に渡す組を作る補助の git か(公開の前後の git と確かめの子の、どちらの安全用の並びとも違う)。"""
    given = {bytes.fromhex(arg) for arg in args}
    return b"core.quotePath=false" in given and b"commit.gpgSign=false" not in given


def own_git(calls):
    """偽の git の記録のうち、組を作る補助の git を除いた物。"""
    return [call for call in calls if call.get("name") == "git" and "args" in call and not for_git_env(call["args"])]


def git_subcommands(calls):
    """偽の git の呼出しの記録(記録係が書いた行)の命令の並び。"""
    return [git_words(call["args"])[0] for call in own_git(calls)]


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
    units = [git_call_unit(call["args"]) for call in own_git(calls)]
    return units[-1] if units else None


def gh_calls(calls):
    """偽の gh(--gh と PATH)の呼出しの引数の並び。"""
    return [[bytes.fromhex(arg) for arg in call["args"]] for call in calls
            if call.get("name") in ("gh", "path-gh") and "args" in call]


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
                      f"実際 {found!r})・{whole_stderr('旧版', result.stderr)}")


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
    """旧版の出力をそのまま読めるか(本文の read・fstat の故障は、出力を変えないので読める)。"""
    return (case.stdout == "pipe" and case.stderr == "pipe" and case.stdin in ("devnull",)
            and not any(rule.startswith("write") for rule in (case.fault or "").split(",")))


def verify_unit(ctx, case, env, argv, old, checked):
    """ケースに書いた「旧版が止まる段の単位」が、旧版の実際の終わり方と合うか。見えない出力のケースは、出力を
    見える形にして(同じ引数と環境で、付け替えと故障だけを外して)旧版を流し直して決める。"""
    plain = old
    if case.kind == "signal":
        # 信号のケースは、信号を受けた時に待っていた git の段(偽の git の記録)で決める。
        # gh を待っていたか、本文の読み込みで止まった(stop)ときは単位 5。
        called = 5 if case.signal[0] == "stop" or gh_calls(old.calls) else calls_unit(old.calls)
        units = set() if called is None else {called}
    else:
        if not visible(case):
            probe = Case(case.name + "/単位の確かめ", case.group, case.unit, case.argv, case.env, limits=case.limits,
                         prepare=case.prepare, path=case.path, state=case.state, launch=case.launch, world=case.world,
                         ssh_state=case.ssh_state, remote_state=case.remote_state, repeat_env=case.repeat_env,
                         gh=case.gh)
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
            elif isinstance(argument, ast.Call):
                continue   # 組を作る部品の ValueError の文を、そのまま渡す(下で数える)
            else:
                parts = tuple(value.value for value in argument.values if isinstance(value, ast.Constant))
            if parts not in found:
                found.append(parts)
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "ValueError"
                and (node.args[0].value,) not in found):
            found.append((node.args[0].value,))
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


# 確かめの子を、`argv[0]` を兄弟のスクリプトの名前にして直接起動する(親と同じ形。PATH を探さない)。
EXEC_AS = "import os, sys; os.execv(sys.argv[1], sys.argv[2:])"


def helper_outputs(ctx, script, args, env):
    """確かめの子 1 回分の、旧版の兄弟のスクリプト(旧版の Python で -B)と Rust(検査入口の固定の上限の入口)の
    (終了値, 標準出力, 標準エラー)。"""
    old = run_command([ctx.python.path, "-B", str(legacy_tree(ctx.temp) / script), *args], cwd=str(ctx.temp),
                      env=env, timeout=RUN_TIMEOUT)
    rust = run_command([sys.executable, "-I", "-c", EXEC_AS, ctx.binary, script, *args], cwd=str(ctx.temp),
                       env=env, timeout=RUN_TIMEOUT)
    return (old.returncode, old.stdout, old.stderr), (rust.returncode, rust.stdout, rust.stderr)


def check_helpers(ctx):
    """確かめの子の出力そのもの(origin の判定の 7 欄の JSON の字面・設定の確認値)が、旧版の兄弟のスクリプトと同じこと。
    親が使わない欄(reason・form・push_url_sha256)も比べる。Rust の確かめの子は標準エラーに何も書かない。"""
    env = dict(ctx.base_env, GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0")
    worlds = {"https": ctx.work, "scp": case_world(ctx, Case("helpers-scp", "origin", 3, [], world=origin_urls(SCP_URL))),
              "none": case_world(ctx, Case("helpers-none", "origin", 3, [], world=no_origin)),
              "vcs": case_world(ctx, Case("helpers-vcs", "origin", 3, [], world=set_config(("remote.origin.vcs", "x"))))}
    expected = config_digest(ctx, ctx.work)
    checks = [("origin-repo.py", ["--dir", str(path)], f"origin {name}") for name, path in worlds.items()]
    checks += [("origin-repo.py", ["--dir", str(ctx.missing)], "origin の --dir が無い"),
               ("origin-repo.py", ["--dir", "-x"], "origin の --dir が引数の形"),
               ("git-config-digest.py", ["--dir", str(ctx.work)], "確認値"),
               ("git-config-digest.py", ["--dir", str(ctx.work), "--expect", expected], "確認値の一致"),
               ("git-config-digest.py", ["--dir", str(ctx.work), "--expect", "sha256:" + "1" * 64], "確認値の不一致"),
               ("git-config-digest.py", ["--dir", str(ctx.work), "--expect", "x"], "確認値の形の誤り")]
    for script, args, what in checks:
        old, rust = helper_outputs(ctx, script, args, env)
        if rust[2]:
            raise Failure(f"確かめの子({what})が標準エラーに書いた: {rust[2][-200:]!r}")
        if (old[0] == 0) != (rust[0] == 0) or old[1] != rust[1]:
            raise Failure(f"確かめの子({what})の結果が旧版の兄弟のスクリプトと違う(旧版 {old[0]} {old[1][-300:]!r}・"
                          f"Rust {rust[0]} {rust[1][-300:]!r})")
    ctx.fakes.ssh_state.write_text(json.dumps({"G": {"code": 255}}))
    try:
        old, rust = helper_outputs(ctx, "origin-repo.py", ["--dir", str(worlds["scp"])], env)
    finally:
        ctx.fakes.clear()
        residue(ctx)
    if old != (0, rust[1], old[2]) or rust[0] != 0:
        raise Failure(f"確かめの子の ssh -G の失敗の判定が旧版と違う(旧版 {old[1]!r}・Rust {rust[1]!r})")
    if world_state(ctx) != ctx.initial:
        raise Failure("確かめの子の自己検査で送り先が変わった")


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
    no_git_env = "git に渡す環境を作れない"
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
    # origin の判定(PR の経路)を通り、設定の確認値の形("c")で止まる。push-only は形の誤りで先に止まる。
    add("local-pass-pr", "local", good + ["--repo", "github.com/o/r", "--base", "main", "--body-file",
                                           ".claude/reviews/b.md", "--title", "t"], unit=3,
        last="固定設定ダイジェストの形でない")
    add("local-pass-push-only", "local", good + ["--push-only", "--push-url-digest", "x"], unit=3,
        last="固定設定ダイジェストの形でない")

    # decode: 各呼出元(:166・:169)の標準出力と標準エラーの非 UTF-8・`\r` の変換。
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
        add(f"child-{name}", "child", good + stop5, path=name, last=no_git_env)
    add("child-e2big", "child", good + stop5, kind="e2big", last=no_git_env)

    # timeout-git: 直接の git の時間切れ(短い上限。旧版の写しの GIT_TIMEOUT と同じ値を Rust に渡す)。
    limits = ("2", "2", "2", "2")
    for sub in ("rev-parse", "cat-file"):
        for shape, reply in (("sleeper", {"sleep": 3.5}), ("holder", {"grandchild": True}),
                             ("closed", {"close": True, "sleep": 3.5})):
            add(f"timeout-git-{sub}-{shape}", "timeout-git", good + stop5, path="fake-git", state={sub: reply},
                limits=limits, last=timed_out, git_calls=calls_for[sub])
    # 上限に当てない件は、遅い機械でも当たらない長さにする。
    add("timeout-git-fast", "timeout-git", good + stop5, path="fake-git", limits=("9",) * 4, last=pr_missing,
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
    # SIGINT を無視した親は、偽の git の眠り(信号を送った知らせの後の 1 秒)の後の空の出力を読み、SHA と一致しないで止まる。
    add("sigint-git-ignored", "sigint-git", good + stop5, path="fake-git",
        state={"rev-parse": dict(waiting, until=60, sleep=1)}, kind="signal", signal=("pid", "SIGINT"),
        launch={"ignore_sigint": True}, last=mismatch, git_calls=rev_parse)
    # 0.25 秒の待ち: 偽の git は、信号を送った知らせの後に 1.5 秒眠り、自分で終われば finished を記録する。旧版は 0.25 秒で
    # SIGKILL を送るので finished は記録されない(待ちが長い実装は、呼出しの記録の違いで落ちる。1 回だけの遅れは
    # finished_late が測り直す)。
    add("sigint-git-rev-parse-finish", "sigint-git", good + stop5, path="fake-git",
        state={"rev-parse": {"mark": "@MARK@", "until": 60, "sleep": 1.5, "finished": True}}, kind="signal",
        signal=("pid", "SIGINT"), last="KeyboardInterrupt", git_calls=rev_parse)
    add("sigint-git-cat-file-finish", "sigint-git", good + stop5, path="fake-git",
        state={"cat-file": {"mark": "@MARK@", "until": 60, "sleep": 1.5, "finished": True}}, kind="signal",
        signal=("pid", "SIGINT"), last="KeyboardInterrupt", git_calls=both)
    return cases


# 偽の ssh の `-G` の既定の出力(FAKE_HELPER の SSH_G と同じ字面。自己検査が照らす)。
SSH_G_TEXT = ("hostname github.com\nport 22\nstricthostkeychecking yes\nuserknownhostsfile ~/.ssh/known_hosts\n"
              "globalknownhostsfile /etc/ssh/ssh_known_hosts\nnohostauthenticationforlocalhost no\nhostkeyalias github.com\n")


def ssh_g(replace_lines=None, drop=(), add=""):
    """`ssh -G` の出力の 1 つの形(既定の字面の行を置き換え・外し・足す)。"""
    lines = []
    for line in SSH_G_TEXT.splitlines():
        key = line.split(" ", 1)[0]
        if key in drop:
            continue
        lines.append((replace_lines or {}).get(key, line))
    return "\n".join(lines) + "\n" + add


def world_steps(*steps):
    """ケースだけの作業ツリーへ、順に当てる形。"""
    def apply(ctx, path):
        for step in steps:
            step(ctx, path)
    return apply


def set_config(*pairs):
    def apply(ctx, path):
        for key, value in pairs:
            git(ctx, "-C", str(path), "config", key, value(ctx) if callable(value) else value)
    return apply


def origin_urls(fetch, push=None, add=()):
    def apply(ctx, path):
        resolved = fetch(ctx) if callable(fetch) else fetch
        git(ctx, "-C", str(path), "remote", "set-url", "origin", resolved)
        for url in add:
            git(ctx, "-C", str(path), "remote", "set-url", "--add", "origin", url)
        if push is not None:
            git(ctx, "-C", str(path), "remote", "set-url", "--push", "origin", push)
    return apply


def no_origin(ctx, path):
    git(ctx, "-C", str(path), "remote", "remove", "origin")


def config_symlink(ctx, path):
    """.git/config を、作業ツリーの外の通常のファイルを指す symlink にする(git は辿って読む)。"""
    target = path.parent / (path.name + ".config")
    (path / ".git" / "config").rename(target)
    (path / ".git" / "config").symlink_to(target)


def worktree_file(ctx, path):
    (path / ".git" / "config.worktree").write_text("[r4n]\n\tvalue = 1\n")


def worktree_fifo(ctx, path):
    # extensions.worktreeConfig が無いので、git は読まない(確認値の lstat だけが見る)。
    os.mkfifo(path / ".git" / "config.worktree")


def worktree_dangling(ctx, path):
    (path / ".git" / "config.worktree").symlink_to(path / ".git" / "missing")


def dash_dir(ctx, path):
    """`--dir=-x`(子の argparse では引数の形)で指す、ケースの作業ツリーへの symlink を ctx.temp に置く。"""
    link = ctx.temp / "-x"
    if not link.is_symlink():
        link.symlink_to(path)


def unit3_cases():
    """単位 3 の群(origin・digest・pushurl・layout・timeout-child・timeout-real-child・sigint-child・sigterm-child)と、
    群 decode の push-only の順 9 の呼出元(:207)。"""
    cases = []

    def add(name, group, argv, unit=3, **options):
        cases.append(Case(name, group, unit, list(argv), **options))

    def hexed(data):
        return data.hex() if isinstance(data, bytes) else data.encode().hex()

    def decode_error(data):
        try:
            data.decode("utf-8")
        except UnicodeDecodeError as error:
            return f"UnicodeDecodeError: {error}"
        raise Failure(f"壊れた UTF-8 でない: {data!r}")

    bad_form = "sha256:bad"
    wrong_push = "sha256:" + "0" * 64
    other_digest = "sha256:" + "1" * 64

    def pr(repo="github.com/o/r", config=bad_form, directory="--dir=@CASE@"):
        return [directory, "--sha", "@SHA@", "--branch", BRANCH, "--repo", repo, "--base", "main",
                "--body-file", ".claude/reviews/b.md", "--title", "t", "--config-digest", config]

    def push(config="@DIGEST@", push_url=wrong_push):
        return ["--dir=@CASE@", "--sha", "@SHA@", "--branch", BRANCH, "--config-digest", config, "--push-only",
                "--push-url-digest", push_url]

    # 文(意図した終わり方の最後の行)。
    tool_failed = "公開前のローカル照合が失敗した"
    mismatch = "origin の送信先が固定リポジトリと一致しない"
    form = "固定設定ダイジェストの形でない"
    not_unique = "origin の送信先を一意に確認できない"
    push_not_unique = "origin の push URL を一意に確認できない"
    push_changed = "origin の push URL が開始時の値と一致しない"
    timed_out = "外部コマンドが時間切れ"
    # 偽の git の呼出しの並び。
    local = ("rev-parse", "cat-file")
    origin = ("remote", "config", "remote", "remote")
    tail = ("config",)  # https の http.sslverify か、ssh の core.sshCommand
    digest = ("rev-parse", "config")
    push_url = ("remote",)
    scp = origin_urls(SCP_URL)
    path = "fake-git"

    # origin: 判定の分かれ道の全部と、確かめの子の失敗。
    add("origin-https-pass", "origin", pr(), path=path, last=form, git_calls=local + origin + tail)
    add("origin-https-other-repo", "origin", pr(repo="github.com/o/x"), path=path, last=mismatch,
        git_calls=local + origin + tail)
    add("origin-https-repo-case", "origin", pr(repo="github.com/O/R"), path=path, last=mismatch,
        git_calls=local + origin + tail)
    add("origin-https-push-only", "origin", push(), path=path, last=push_changed,
        git_calls=local + digest + origin + tail + push_url)
    add("origin-scp-pass", "origin", pr(), path=path, world=scp, last=form, git_calls=local + origin + tail)
    add("origin-scp-push-only", "origin", push(), path=path, world=scp, last=push_changed,
        git_calls=local + digest + origin + tail + push_url)
    ssh_url = origin_urls("ssh://git@github.com/o/r.git")
    add("origin-ssh-url-push-only", "origin", push(), path=path, world=ssh_url, last=push_changed,
        git_calls=local + digest + origin + tail + push_url, send_guard={"push_url_digest": wrong_push})
    add("origin-ssh-url-pr", "origin", pr(repo="github.com/o/x"), path=path, world=ssh_url, last=mismatch,
        git_calls=local + origin + tail, send_guard={"repo": "github.com/o/x"})
    add("origin-local-path", "origin", pr(), path=path, world=origin_urls(lambda ctx: str(ctx.bare)),
        last=mismatch, git_calls=local + origin)
    add("origin-none-pr", "origin", pr(), path=path, world=no_origin, last=mismatch, git_calls=local + ("remote",),
        send_guard={"repo": "github.com/o/r"})
    add("origin-none-push-only", "origin", push(), path=path, world=no_origin, last=not_unique,
        git_calls=local + digest + ("remote",), send_guard={"push_url_digest": wrong_push})
    vcs = set_config(("remote.origin.vcs", "r4n"))
    add("origin-vcs-pr", "origin", pr(), path=path, world=vcs, last=mismatch, git_calls=local + ("remote", "config"))
    add("origin-vcs-push-only", "origin", push(), path=path, world=vcs, last=not_unique,
        git_calls=local + digest + ("remote", "config"))
    add("origin-push-differs", "origin", pr(), path=path,
        world=origin_urls(HTTPS_URL, push="https://github.com/o/other.git"), last=mismatch,
        git_calls=local + origin, send_guard={"repo": "github.com/o/r"})
    two = origin_urls(HTTPS_URL, add=(SCP_URL,))
    add("origin-two-urls-pr", "origin", pr(), path=path, world=two, last=mismatch, git_calls=local + origin)
    add("origin-two-urls-push-only", "origin", push(), path=path, world=two, last=not_unique,
        git_calls=local + digest + origin)
    add("origin-case-github", "origin", push(), path=path,
        world=origin_urls("https://github.com/O/R.git", push=HTTPS_URL), last=push_changed,
        git_calls=local + digest + origin + tail + push_url, send_guard={"push_url_digest": wrong_push})
    add("origin-case-other-host", "origin", push(), path=path,
        world=origin_urls("https://example.com/O/R.git", push="https://example.com/o/r.git"), last=not_unique,
        git_calls=local + digest + origin, send_guard={"push_url_digest": wrong_push})
    add("origin-ssl-no-verify-env", "origin", pr(), path=path, env={"GIT_SSL_NO_VERIFY": ""}, last=mismatch,
        git_calls=local + origin)
    add("origin-sslverify-false", "origin", pr(), path=path, world=set_config(("http.sslverify", "false")),
        last=mismatch, git_calls=local + origin + tail)
    add("origin-sslverify-true", "origin", pr(), path=path, world=set_config(("http.sslverify", "true")),
        last=form, git_calls=local + origin + tail)
    add("origin-ssh-command-env", "origin", pr(), path=path, world=scp, env={"GIT_SSH_COMMAND": "@SSH@"},
        last=mismatch, git_calls=local + origin)
    add("origin-ssh-env", "origin", pr(), path=path, world=scp, env={"GIT_SSH": "@SSH@"}, last=mismatch,
        git_calls=local + origin)
    add("origin-ssh-command-empty", "origin", pr(), path=path, world=scp, env={"GIT_SSH_COMMAND": ""}, last=form,
        git_calls=local + origin + tail)
    add("origin-core-ssh-command", "origin", pr(), path=path,
        world=world_steps(scp, set_config(("core.sshCommand", lambda ctx: str(ctx.fakes.ssh)))), last=mismatch,
        git_calls=local + origin + tail)
    add("origin-ssh-user-not-git", "origin", pr(), path=path, world=origin_urls("ssh://other@github.com/o/r.git"),
        last=mismatch, git_calls=local + origin, send_guard={"repo": "github.com/o/r"})
    # ssh -G の値の違いと失敗(PR の経路は repo が決まらずに止まる。push-only は 3 欄だけを見るので先へ進む)。
    for name, reply in (
            ("hostname", {"stdout": hexed(ssh_g({"hostname": "hostname example.com"}))}),
            ("port", {"stdout": hexed(ssh_g({"port": "port 2222"}))}),
            ("missing", {"stdout": hexed(ssh_g(drop=("globalknownhostsfile",)))}),
            ("empty", {"stdout": hexed(ssh_g({"port": "port"}))}),
            ("duplicate", {"stdout": hexed(ssh_g(add="port 22\n"))}),
            ("strict-no", {"stdout": hexed(ssh_g({"stricthostkeychecking": "stricthostkeychecking no"}))}),
            ("accept-new-null", {"stdout": hexed(ssh_g({"stricthostkeychecking": "stricthostkeychecking accept-new",
                                                       "userknownhostsfile": "userknownhostsfile /tmp/../dev/null"}))}),
            ("alias", {"stdout": hexed(ssh_g({"hostkeyalias": "hostkeyalias example.com"}))}),
            ("localhost", {"stdout": hexed(ssh_g({"nohostauthenticationforlocalhost":
                                                  "nohostauthenticationforlocalhost yes"}))}),
            ("user-files", {"stdout": hexed(ssh_g({"userknownhostsfile": "userknownhostsfile none other"}))}),
            ("failed", {"code": 255}),
            ("stdout-invalid", {"stdout": hexed(b"\xff\n")}),
            ("stderr-invalid", {"stderr": hexed(b"\xff")})):
        add(f"origin-ssh-g-{name}", "origin", pr(), path=path, world=scp, ssh_state={"G": reply}, last=mismatch,
            git_calls=local + origin + tail)
    add("origin-ssh-g-upper-keys", "origin", pr(), path=path, world=scp,
        ssh_state={"G": {"stdout": hexed(SSH_G_TEXT.replace("hostname ", "HostName ").replace("port ", "Port "))}},
        last=form, git_calls=local + origin + tail)
    add("origin-ssh-g-failed-push-only", "origin", push(), path=path, world=scp, ssh_state={"G": {"code": 255}},
        last=push_changed, git_calls=local + digest + origin + tail + push_url)
    # 確かめの子の失敗: --dir が子の argparse で引数の形・git の出力の非 UTF-8・git の失敗。
    add("origin-child-dir-option", "origin", pr(directory="--dir=-x"), path=path, world=dash_dir, last=tool_failed,
        git_calls=local)
    add("origin-child-decode", "origin", pr(), path=path, state={"child:remote$": {"stdout": hexed(b"\xff\n")}},
        last=tool_failed, git_calls=local + ("remote",))
    add("origin-child-decode-stderr", "origin", pr(), path=path,
        state={"child:remote get-url --all origin": {"stdout": hexed(HTTPS_URL + "\n"), "stderr": hexed(b"\xed")}},
        last=tool_failed, git_calls=local + ("remote", "config", "remote"))
    add("origin-child-git-failed", "origin", pr(), path=path,
        state={"child:remote get-url --all origin": {"code": 128}}, last=tool_failed,
        git_calls=local + ("remote", "config", "remote"))
    add("origin-child-config-failed", "origin", pr(), path=path,
        state={"child:config --get remote.origin.vcs": {"code": 3}}, last=tool_failed,
        git_calls=local + ("remote", "config"))
    add("origin-child-config-blank", "origin", pr(), path=path,
        state={"child:config --get remote.origin.vcs": {"stdout": hexed(" \u3000\n")}}, last=form,
        git_calls=local + origin + tail)
    add("origin-child-remote-other", "origin", pr(), path=path,
        state={"child:remote$": {"stdout": hexed("upstream\norigin2\n")}}, last=mismatch,
        git_calls=local + ("remote",))
    add("origin-child-remote-u2028", "origin", pr(), path=path,
        state={"child:remote$": {"stdout": hexed("x\u2028origin\n")}}, last=form, git_calls=local + origin + tail)

    # digest: 一致・不一致・形の誤り・config.worktree・symlink の設定・設定が FIFO。
    add("digest-match", "digest", push(), path=path, last=push_changed,
        git_calls=local + digest + origin + tail + push_url)
    add("digest-mismatch", "digest", push(config=other_digest), path=path, last=tool_failed, git_calls=local + digest)
    add("digest-mismatch-pr", "digest", pr(config=other_digest), path=path, last=tool_failed,
        git_calls=local + origin + tail + digest)
    for name, value in (("short", "sha256:" + "a" * 63), ("long", "sha256:" + "a" * 65), ("upper", "sha256:" + "A" * 64),
                        ("newline", "sha256:" + "a" * 64 + "\n"), ("empty", ""), ("prefix", "SHA256:" + "a" * 64)):
        add(f"digest-form-{name}", "digest", push(config=value), path=path, last=form, git_calls=local)
    type_error = "TypeError: expected string or bytes-like object"
    add("digest-form-list", "digest", ["--dir=@CASE@", "--sha", "@SHA@", "--branch", BRANCH, "--config-digest=--",
                                       "--push-only", "--push-url-digest", wrong_push], path=path, last=type_error,
        git_calls=local)
    add("digest-form-list-pr", "digest", pr()[:-2] + ["--config-digest=--"], path=path, last=type_error,
        git_calls=local + origin + tail)
    for name, step in (("worktree-file", worktree_file), ("config-symlink", config_symlink),
                       ("worktree-fifo", worktree_fifo), ("worktree-dangling", worktree_dangling)):
        files = digest + (("config",) if name == "worktree-file" else ())
        add(f"digest-{name}", "digest", push(), path=path, world=step, last=push_changed,
            git_calls=local + files + origin + tail + push_url)
    add("digest-git-failed", "digest", push(), path=path, state={"child:rev-parse": {"code": 1}}, last=tool_failed,
        git_calls=local + ("rev-parse",))
    add("digest-rev-parse-lines", "digest", push(), path=path, state={"child:rev-parse": {"stdout": hexed("a\nb\n")}},
        last=tool_failed, git_calls=local + ("rev-parse",))
    add("digest-config-failed", "digest", push(), path=path, state={"child:config --file": {"code": 1}},
        last=tool_failed, git_calls=local + digest)

    # pushurl: 確認値の形・URL が 0 行と 2 行・違う URL・U+2028 を含む URL・git の失敗。
    reply_key = "parent:remote get-url --push --all origin"
    full = local + digest + origin + tail + push_url
    add("pushurl-form", "pushurl", push(push_url="sha256:xyz"), path=path, last="固定 push URL ダイジェストの形でない",
        git_calls=local + digest)
    add("pushurl-form-upper", "pushurl", push(push_url="sha256:" + "A" * 64), path=path,
        last="固定 push URL ダイジェストの形でない", git_calls=local + digest)
    for name, data in (("empty", ""), ("two", HTTPS_URL + "\n" + SCP_URL + "\n"),
                       ("u2028", HTTPS_URL + "\u2028x\n"), ("blank-only", "\n\n")):
        add(f"pushurl-{name}", "pushurl", push(), path=path, state={reply_key: {"stdout": hexed(data)}},
            last=push_not_unique, git_calls=full)
    for name, data in (("different", "https://github.com/o/other.git\n"), ("blank-lines", "\n\n" + HTTPS_URL + "\n\n"),
                       ("crlf", HTTPS_URL + "\r\n")):
        add(f"pushurl-{name}", "pushurl", push(), path=path, state={reply_key: {"stdout": hexed(data)}},
            last=push_changed, git_calls=full)
    add("pushurl-git-failed", "pushurl", push(), path=path, state={reply_key: {"code": 1}},
        last="Git の公開前後の照合または送信が失敗した", git_calls=full)
    # decode: push-only の順 9 の呼出元(:207)の標準出力と標準エラーの非 UTF-8。
    for stream in ("stdout", "stderr"):
        for label, data in (("ff", b"\xff"), ("middle", b"ab\xffcd\xfe"), ("truncated", b"ok\xe3\x81")):
            add(f"decode-push-url-{stream}-{label}", "decode", push(), path=path,
                state={reply_key: {stream: hexed(data)}}, last=decode_error(data), git_calls=full)

    # layout(個別期待): 兄弟が無い・symlink から起動・origin-repo.py が dict でない JSON か JSON でない行。
    for variant, argv, last, calls in (
            ("missing-origin", pr(), form, local + origin + tail),
            ("missing-digest", push(), push_changed, full),
            ("symlink", pr(), form, local + origin + tail),
            ("origin-list", pr(), form, local + origin + tail),
            ("origin-text", pr(), form, local + origin + tail),
            ("origin-list-push-only", push(), push_changed, full)):
        layout = variant.replace("-push-only", "")
        add(f"layout-{variant}", "layout", argv, path=path, last=last, git_calls=calls, layout=layout,
            layout_last=LAYOUTS[layout])

    # timeout-child(短い上限)。当てる上限だけを短くする(確かめの子は 5 秒、ssh と設定の確認値の git は 2 秒)。
    # ほかの上限は、遅い機械でも先に当たらない長さにする。
    limits = ("5", "5", "9", "9")
    for name, reply in (("whole", {"sleep": 6.5}), ("holder", {"grandchild": True}),
                        ("closed", {"close": True, "sleep": 6.5})):
        add(f"timeout-child-{name}", "timeout-child", pr(), path=path, state={"child:remote$": reply}, limits=limits,
            last=timed_out, git_calls=local + ("remote",))
    limits = ("25", "25", "2", "9")
    for name, reply in (("ssh", {"sleep": 3.5}), ("ssh-holder", {"grandchild": True}),
                        ("ssh-closed", {"close": True, "sleep": 3.5})):
        add(f"timeout-child-{name}", "timeout-child", pr(), path=path, world=scp, ssh_state={"G": reply},
            limits=limits, last=mismatch, git_calls=local + origin + tail)
    add("timeout-child-ssh-push-only", "timeout-child", push(), path=path, world=scp, ssh_state={"G": {"sleep": 3.5}},
        limits=limits, last=push_changed, git_calls=full)
    limits = ("25", "25", "9", "2")
    for name, reply in (("digest", {"sleep": 3.5}), ("digest-holder", {"grandchild": True})):
        add(f"timeout-child-{name}", "timeout-child", push(), path=path, state={"child:rev-parse": reply},
            limits=limits, last=tool_failed, git_calls=local + ("rev-parse",))
    add("timeout-child-fast", "timeout-child", pr(), path=path, world=scp, limits=("25", "25", "9", "9"), last=form,
        git_calls=local + origin + tail)
    # timeout-real-child(実時間): 確かめの子の 30 秒・ssh -G の 10 秒・設定の確認値の git の 10 秒。
    add("timeout-real-child-whole", "timeout-real-child", pr(), path=path, state={"child:remote$": {"sleep": 31.5}},
        last=timed_out, git_calls=local + ("remote",))
    add("timeout-real-child-ssh", "timeout-real-child", pr(), path=path, world=scp, ssh_state={"G": {"sleep": 11.5}},
        last=mismatch, git_calls=local + origin + tail)
    add("timeout-real-child-digest", "timeout-real-child", push(), path=path,
        state={"child:rev-parse": {"sleep": 11.5}}, last=tool_failed, git_calls=local + ("rev-parse",))

    # sigint-child・sigterm-child: 確かめの子の各孫を待つ間(PR の経路・設定の確認値は正しい値)。
    def points(sleep, ssh_sleep):
        # git の孫は、眠った後に本物の git へ替わる(判定を続けた子が、本当の値で次へ進むため)。
        wait = {"mark": "@MARK@", "sleep": sleep, "forward": True}
        ssh_wait = {"mark": "@MARK@", "sleep": ssh_sleep}
        return (
            ("remote", scp, {"child:remote$": wait}, None, ("remote",)),
            ("vcs", scp, {"child:config --get remote.origin.vcs": wait}, None, ("remote", "config")),
            ("fetch-url", scp, {"child:remote get-url --all origin": wait}, None, ("remote", "config", "remote")),
            ("push-url", scp, {"child:remote get-url --push --all origin": wait}, None, origin),
            ("ssh-command", scp, {"child:config --get core.sshCommand": wait}, None, origin + tail),
            ("ssh", scp, None, {"G": ssh_wait}, origin + tail),
            ("sslverify", None, {"child:config --type=bool": wait}, None, origin + tail),
            ("digest-rev-parse", scp, {"child:rev-parse": wait}, None, origin + tail + ("rev-parse",)),
            ("digest-config", scp, {"child:config --file": wait}, None, origin + tail + digest),
        )
    for point, world, state, ssh_state, calls in points(30, 30):
        add(f"sigint-child-{point}", "sigint-child", pr(config="@DIGEST@"), path=path, world=world, state=state,
            ssh_state=ssh_state, kind="signal", signal=("pid", "SIGINT"), last="KeyboardInterrupt",
            git_calls=local + calls)
    # 確かめの子だけへ送る(孫を待つ間・ssh -G を待つ間・2 回続けて)。子は SIGINT で終わり、親は確かめの子の文で止まる。
    wait = {"mark": "@MARK@", "sleep": 30}
    add("sigint-child-to-child", "sigint-child", pr(config="@DIGEST@"), path=path, world=scp,
        state={"child:remote$": wait}, kind="signal", signal=("child", "SIGINT"), last=tool_failed,
        git_calls=local + ("remote",))
    add("sigint-child-to-child-ssh", "sigint-child", pr(config="@DIGEST@"), path=path, world=scp,
        ssh_state={"G": wait}, kind="signal", signal=("child", "SIGINT"), last=tool_failed,
        git_calls=local + origin + tail)
    add("sigint-child-to-child-twice", "sigint-child", pr(config="@DIGEST@"), path=path, world=scp,
        state={"child:remote$": wait}, kind="signal", signal=("child2", "SIGINT"), last=tool_failed,
        git_calls=local + ("remote",))
    # 群全体へ送る(1 回と 2 回続けて。順序を決めない。各 20 回)。
    for how in ("group", "group2"):
        add(f"sigint-child-{how}", "sigint-child", pr(config="@DIGEST@"), path=path, world=scp,
            state={"child:remote$": wait}, kind="signal", signal=(how, "SIGINT"), repeat=20, last="KeyboardInterrupt",
            git_calls=local + ("remote",))
    # 親だけへの SIGTERM: 親は既定の扱いで終わり、確かめの子は判定を続ける(孫は 4 秒で終わり、子は後の git と
    # ssh -G を起動する。ssh -G を待つ間は、10 秒の上限で ssh に SIGKILL を送る)。設定の確認値の子は、親が先に
    # 止まるので、origin の判定の間に送ったときは起動しない。
    for point, world, state, ssh_state, calls in points(4, 30):
        done = origin + tail + (digest if point.startswith("digest") else ())
        add(f"sigterm-child-{point}", "sigterm-child", pr(config="@DIGEST@"), path=path, world=world, state=state,
            ssh_state=ssh_state, kind="signal", signal=("pid", "SIGTERM"), last="", git_calls=local + done)
    return cases


def seed_bare(branch=BRANCH, ahead=False, diverged=False):
    """送り先に、起動の前からある枝を置く(準備の関数)。既定は作業ツリーの先頭と同じ commit、ahead はその子、diverged は
    つながりの無い commit。日時と名前を固定するので、何度作っても同じ object ID になる。"""
    def apply(ctx):
        fixed = dict(ctx.base_env, GIT_AUTHOR_NAME="r4n", GIT_AUTHOR_EMAIL="r4n@example.invalid",
                     GIT_COMMITTER_NAME="r4n", GIT_COMMITTER_EMAIL="r4n@example.invalid",
                     GIT_AUTHOR_DATE="1700000000 +0000", GIT_COMMITTER_DATE="1700000000 +0000")
        bare = str(ctx.bare)
        git(ctx, "-C", bare, "fetch", "-q", "--no-tags", str(ctx.work), f"{ctx.sha}:refs/heads/{branch}")
        if ahead or diverged:
            parent = ["-p", ctx.sha] if ahead else []
            made = git(ctx, "-C", bare, "commit-tree", ctx.tree, *parent, "-m", "remote", env=fixed).decode().strip()
            git(ctx, "-C", bare, "update-ref", f"refs/heads/{branch}", made)
    return apply


def add_commit(ctx, path):
    """ケースの作業ツリーの先頭を、共有の作業ツリーの先頭の子にする(--sha は @HEAD@)。"""
    for key, value in (("user.name", "r4n"), ("user.email", "r4n@example.invalid")):
        git(ctx, "-C", str(path), "config", key, value)
    git(ctx, "-C", str(path), "commit", "-q", "--allow-empty", "-m", "next")


def add_branch(name):
    def apply(ctx, path):
        git(ctx, "-C", str(path), "branch", name, "HEAD")
    return apply


def follow_tags(ctx, path):
    """push.followTags と、先頭を指す注釈つきのタグ(--no-follow-tags が無ければ、タグも送る形)。"""
    for key, value in (("user.name", "r4n"), ("user.email", "r4n@example.invalid"), ("push.followTags", "true")):
        git(ctx, "-C", str(path), "config", key, value)
    git(ctx, "-C", str(path), "tag", "-a", "-m", "r4n", "v1", "HEAD")


def pre_push_hook(ctx, path):
    """必ず断る pre-push の hook(安全用の指定の core.hooksPath=/dev/null で動かない)。"""
    hook = path / ".git" / "hooks" / "pre-push"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)


def config_lock(ctx, path):
    """.git/config.lock を置く。今の利用者(root 以外)の git config --local が、設定を変えずに失敗することを確かめる。"""
    config = path / ".git" / "config"
    before = config.read_bytes()
    (path / ".git" / "config.lock").write_text("")
    done = run_command([ctx.real_git, "-C", str(path), "config", "--local", "--replace-all", "r4n.lock", "x"],
                       cwd=str(ctx.temp), env=ctx.base_env, timeout=RUN_TIMEOUT)
    if done.returncode == 0 or config.read_bytes() != before:
        raise Failure(f".git/config.lock を置いても git config が失敗しない(終了値 {done.returncode})")


def unit4_cases():
    """単位 4 の群(push・remote・tracking・pushonly)と、群 decode の送る段の呼出元(:344・:358・:223・:236・:237)。

    PR の経路で追跡設定まで通るケースは、次の段(本文の読み込み)の形の誤りで止める(単位 5 の段なので unit は 5)。"""
    cases = []

    def add(name, group, argv, unit=4, path="fake-git", **options):
        cases.append(Case(name, group, unit, list(argv), path=path, **options))

    def hexed(data):
        return data.hex() if isinstance(data, bytes) else data.encode().hex()

    def decode_error(data):
        try:
            data.decode("utf-8")
        except UnicodeDecodeError as error:
            return f"UnicodeDecodeError: {error}"
        raise Failure(f"壊れた UTF-8 でない: {data!r}")

    def push(*extra, branch=BRANCH, sha="@SHA@", config="@DIGEST@", push_url="@PUSH_DIGEST@"):
        return ["--dir=@CASE@", "--sha", sha, "--branch", branch, "--config-digest", config, "--push-only",
                "--push-url-digest", push_url, *extra]

    def pr(*extra, branch=BRANCH, sha="@SHA@"):
        # 本文のパスは形の誤り(.claude/reviews/ の下でない)。送った後と追跡設定の後の、単位 5 の段の始めで止まる。
        return ["--dir=@CASE@", "--sha", sha, "--branch", branch, "--config-digest", "@DIGEST@", "--repo",
                "github.com/o/r", "--base", "main", "--body-file", "x", "--title", "t", "--gh", "@GH@", *extra]

    # 文(意図した終わり方の最後の行)。push-only の成功は標準エラーが空。
    done = ""
    git_failed = "Git の公開前後の照合または送信が失敗した"
    not_same = "送信後の remote branch がレビュー済み SHA と一致しない"
    unattended = "無人のイテレーションでは追跡設定を変更できない"
    bad_body = "PR 本文は worktree の .claude/reviews/ 下の通常ファイルでない"
    # 偽の git の呼出しの並び(送る前まで)。
    local = ("rev-parse", "cat-file")
    origin = ("remote", "config", "remote", "remote", "config")
    digest = ("rev-parse", "config")
    push_before = local + digest + origin + ("remote",)
    pr_before = local + origin + digest
    one, two = ("push",), ("push", "push")
    scp = origin_urls(SCP_URL)
    sent, refused, unsent = (True, 2), (False, 1), (False, 0)
    real_push, dry_run = "push --no-follow-tags", "push --dry-run"

    # push: https と scp の形・新しい枝・進める・同じ・拒否される・受け側の標準エラーの非 UTF-8。
    for form, world in (("https", None), ("scp", scp)):
        steps = [] if world is None else [world]
        add(f"push-new-{form}", "push", push(), world=world, last=done, git_calls=push_before + two, sent=sent)
        add(f"push-new-{form}-plain-path", "push", push(), path="standard", world=world, last=done, sent=sent)
        add(f"push-advance-{form}", "push", push(sha="@HEAD@"), world=world_steps(*steps, add_commit),
            prepare=seed_bare(), last=done, git_calls=push_before + two, sent=sent)
        add(f"push-already-{form}", "push", push(), world=world, prepare=seed_bare(), last=done,
            git_calls=push_before + two, sent=sent)
        for shape, seed in (("diverged", seed_bare(diverged=True)), ("ahead", seed_bare(ahead=True))):
            add(f"push-rejected-{shape}-{form}", "push", push(), world=world, prepare=seed, last=git_failed,
                git_calls=push_before + one, sent=refused)
        add(f"push-rejected-pr-{form}", "push", pr(), world=world, prepare=seed_bare(diverged=True), last=git_failed,
            git_calls=pr_before + one, sent=refused)
        add(f"push-pass-pr-{form}", "push", pr(), unit=5, world=world, last=bad_body, git_calls=pr_before + two,
            sent=sent)
    # ほかの枝がある送り先では、送る枝だけが変わる。
    add("push-other-branch", "push", push(), prepare=seed_bare(branch="main", ahead=True), last=done,
        git_calls=push_before + two, sent=sent)
    # 手元のフォルダへは送らない(接続の種類を https と ssh に絞るので、git が拒む)。
    add("push-local-path", "push", push(), world=origin_urls(lambda ctx: str(ctx.bare)), last=git_failed,
        git_calls=push_before[:-2] + push_before[-1:] + one, sent=(False, 0))
    add("push-follow-tags", "push", push(), world=follow_tags, last=done, git_calls=push_before + two, sent=sent)
    add("push-hook", "push", push(), world=pre_push_hook, last=done, git_calls=push_before + two, sent=sent)
    for label, data in (("ff", b"\xff\n"), ("middle", b"ab\xffcd\xfe\n"), ("truncated", b"ok\xe3\x81")):
        # 1 回目(送信)は、送り終わった後の読みで止まる。偽物の文字の後に、git の文が続く。
        broken = decode_error(data + b"To ")
        add(f"push-remote-stderr-{label}", "push", push(), remote_state={"1": {"stderr": hexed(data)}},
            last=broken, git_calls=push_before + one, sent=(True, 1))
        add(f"push-remote-stderr-pr-{label}", "push", pr(), remote_state={"1": {"stderr": hexed(data)}},
            last=broken, git_calls=pr_before + one, sent=(True, 1))
        # dry-run の git は、偽物の文字の後に標準エラーへ何も書かない(porcelain の行は標準出力)。
        add(f"push-remote-stderr-dry-run-{label}", "push", push(), remote_state={"2": {"stderr": hexed(data)}},
            last=decode_error(data), git_calls=push_before + two, sent=sent)
    add("push-remote-stderr-utf8", "push", push(),
        remote_state={"1": {"stderr": hexed("受け側\r\n")}, "2": {"stderr": hexed("受け側\u2028\n")}}, last=done,
        git_calls=push_before + two, sent=sent)
    # 流している間に、無効にする名前が設定に増えたら、送った後に止まる。関わらない設定では止まらない。
    late = {"config": ["hook.r4n.command", "true"]}
    changed = "Git の設定が公開の間に変わった(送信は済んでいる)"
    for label, number in (("push", "1"), ("dry-run", "2")):
        add(f"push-late-setting-{label}", "push", push(), world=world_steps(), remote_state={number: late},
            last=changed, git_calls=push_before + two, sent=sent)
        add(f"push-late-setting-pr-{label}", "push", pr(), world=world_steps(), remote_state={number: late},
            last=changed, git_calls=pr_before + two, sent=sent)
    add("push-late-setting-other", "push", push(), world=world_steps(),
        remote_state={"1": {"config": ["r4n.x", "y"]}}, last=done, git_calls=push_before + two, sent=sent)
    add("push-remote-dies", "push", push(), remote_state={"1": {"code": 1}}, last=git_failed,
        git_calls=push_before + one, sent=refused)
    add("push-remote-dies-dry-run", "push", push(), remote_state={"2": {"code": 1}}, last=git_failed,
        git_calls=push_before + two, sent=sent)

    # remote: dry-run の行の形。本物の git の `*`(送信が届いていない)・空白(遅れている)・`!`(拒否。終了 1)。
    skipped = {real_push: {"code": 0}}
    add("remote-real-star", "remote", push(), state=skipped, last=not_same, git_calls=push_before + two, sent=refused)
    add("remote-real-space", "remote", push(sha="@HEAD@"), world=add_commit, prepare=seed_bare(), state=skipped,
        last=not_same, git_calls=push_before + two, sent=refused)
    add("remote-real-bang", "remote", push(), prepare=seed_bare(diverged=True), state=skipped, last=git_failed,
        git_calls=push_before + two, sent=refused)
    add("remote-real-star-pr", "remote", pr(), state=skipped, last=not_same, git_calls=pr_before + two, sent=refused)
    # 偽の git の行。送信は本物で行い、dry-run の出力だけを決める(@SHA_HEX@ は --sha の 16 進)。
    ref = f":refs/heads/{BRANCH}"

    def row(flag="=", spec=ref, tail="\t[up to date]", end="\n", sha="@SHA_HEX@"):
        return hexed(flag + "\t") + sha + hexed(spec + tail + end)

    head, foot = hexed(f"To {HTTPS_URL}\n"), hexed("Done\n")
    rows = {
        "same": (head + row() + foot, done), "same-only": (row(end=""), done), "same-crlf": (row(end="\r\n"), done),
        "same-empty-summary": (row(tail="\t"), done),
        "same-u2028-after": (head + row(tail="\t[up\u2028to date]") + foot, done),
        "star": (head + row("*", tail="\t[new branch]") + foot, not_same),
        "space": (head + row(" ", tail="\ta..b") + foot, not_same),
        "bang": (head + row("!", tail="\t[rejected] (fetch first)") + foot, not_same),
        "plus": (row("+"), not_same), "minus": (row("-"), not_same), "no-flag": (row(""), not_same),
        "flag-space": (row("= "), not_same), "space-flag": (row(" ="), not_same),
        "empty": ("", not_same), "no-tab": (head + foot, not_same), "two-same": (row() + row(), not_same),
        "two-different": (row() + row("*", spec=":refs/heads/other"), not_same),
        "tab-line-after": (row() + hexed("x\ty\n"), not_same), "one-tab-line": (hexed("\t\n"), not_same),
        "two-columns": (row(tail=""), not_same), "four-columns": (row(tail="\tx\ty"), not_same),
        "other-ref": (row(spec=":refs/heads/task/y"), not_same), "longer-ref": (row(spec=ref + "2"), not_same),
        "short-ref": (row(spec=f":{BRANCH}"), not_same), "tag-ref": (row(spec=f":refs/tags/{BRANCH}"), not_same),
        "other-sha": (row(sha=hexed("0" * 40)), not_same), "no-sha": (row(sha=""), not_same),
        "cr-inside": (row(spec=ref + "\r"), not_same), "u2028-inside": (row(spec=ref + "\u2028"), not_same),
        "vt-splits-columns": (row(tail="\vx\ty"), not_same), "nel-tab-after": (row(tail="\tx\x85y\tz"), not_same),
        "fs-tab-after": (row(tail="\tx\x1cy\tz"), not_same), "ff-after": (row(tail="\tx\fy"), done),
        "us-is-not-a-break": (row(tail="\tx\x1fy\tz"), not_same),
    }
    for name, (output, last) in rows.items():
        add(f"remote-row-{name}", "remote", push(), state={dry_run: {"stdout": output}}, last=last,
            git_calls=push_before + two, sent=(True, 1))
    for name in ("star", "two-same", "other-ref"):
        add(f"remote-row-pr-{name}", "remote", pr(), state={dry_run: {"stdout": rows[name][0]}}, last=not_same,
            git_calls=pr_before + two, sent=(True, 1))
    add("remote-row-failed", "remote", push(), state={dry_run: {"stdout": rows["same"][0], "code": 1}},
        last=git_failed, git_calls=push_before + two, sent=(True, 1))
    # 区切りになる文字を含むブランチの名前は、本物の git が送れても、行が分かれて文になる。区切りでない文字は通る。
    for name, branch, last in (("u2028", "task\u2028x", not_same), ("u2029", "task\u2029x", not_same),
                               ("nel", "task\x85x", not_same), ("u2028-end", "task/x\u2028", not_same),
                               ("nbsp", "task\xa0x", done), ("japanese", "作業/枝", done)):
        add(f"remote-branch-{name}", "remote", push(branch=branch), world=add_branch(branch), last=last,
            git_calls=push_before + two, sent=sent)

    # tracking: --set-upstream の有無・DEV_WORKFLOW_LOOP_ITER の空・非空・重複・config の失敗。
    up = "--set-upstream"
    merge_key = f"config --local --replace-all branch.{BRANCH}.merge"
    merge_fails = {merge_key: {"code": 1}}
    both = two + ("config", "config")
    loop = "DEV_WORKFLOW_LOOP_ITER"
    for name, value in (("one", "1"), ("zero", "0"), ("blank", " ")):
        add(f"tracking-loop-{name}", "tracking", pr(up), env={loop: value}, last=unattended,
            git_calls=pr_before + two, sent=sent)
    add("tracking-loop-repeat-first-set", "tracking", pr(up), repeat_env=((loop, "3"), (loop, "")), last=unattended,
        git_calls=pr_before + two, sent=sent)
    # 拒否されずに config へ進む形は、2 つ目の config(merge)の失敗で止める(1 つ目が書いた設定も比べる)。
    add("tracking-merge-failed", "tracking", pr(up), state=merge_fails, last=git_failed, git_calls=pr_before + both,
        sent=sent)
    add("tracking-loop-empty", "tracking", pr(up), env={loop: ""}, state=merge_fails, last=git_failed,
        git_calls=pr_before + both, sent=sent)
    add("tracking-loop-repeat-first-empty", "tracking", pr(up), repeat_env=((loop, ""), (loop, "3")),
        state=merge_fails, last=git_failed, git_calls=pr_before + both, sent=sent)
    many = world_steps(*[lambda ctx, path, key=key, value=value: git(ctx, "-C", str(path), "config", "--add", key, value)
                         for key, value in ((f"branch.{BRANCH}.remote", "a"), (f"branch.{BRANCH}.remote", "b"),
                                            (f"branch.{BRANCH}.merge", "refs/heads/a"),
                                            (f"branch.{BRANCH}.merge", "refs/heads/b"))])
    add("tracking-merge-failed-many", "tracking", pr(up), world=many, state=merge_fails, last=git_failed,
        git_calls=pr_before + both, sent=sent)
    add("tracking-merge-failed-japanese", "tracking", pr(up, branch="作業/枝.a"), world=add_branch("作業/枝.a"),
        state={"config --local --replace-all branch.作業/枝.a.merge": {"code": 1}}, last=git_failed,
        git_calls=pr_before + both, sent=sent)
    add("tracking-config-locked", "tracking", pr(up), world=config_lock, last=git_failed,
        git_calls=pr_before + two + ("config",), sent=sent)
    # 送り先の確かめで止まれば、追跡設定を書かない。
    add("tracking-after-remote-check", "tracking", pr(up), state=skipped, last=not_same, git_calls=pr_before + two,
        sent=refused)
    # 追跡設定を通るか、行わない形(本文の読み込みの始めで止まる)。
    for name, extra, options, calls in (
            ("absent", (), {}, two), ("absent-loop", (), {"env": {loop: "1"}}, two), ("set", (up,), {}, both),
            ("set-loop-empty", (up,), {"env": {loop: ""}}, both), ("set-many", (up,), {"world": many}, both),
            ("set-loop-repeat-first-empty", (up,), {"repeat_env": ((loop, ""), (loop, "3"))}, both)):
        add(f"tracking-pass-{name}", "tracking", pr(*extra), unit=5, last=bad_body, git_calls=pr_before + calls,
            sent=sent, **options)

    # pushonly: 正常(完了条件 4)・各確かめの失敗・PR の経路の引数を見ないこと。
    add("pushonly-basic", "pushonly", push("--gh", "@GH@"), last=done, git_calls=push_before + two, sent=sent)
    add("pushonly-ignores-pr-arguments", "pushonly",
        push("--repo", "a/b/c/d", "--base", "a..b", "--body-file", "/etc/passwd", "--title", "", "--gh", "/r4n/no-gh"),
        last=done, git_calls=push_before + two, sent=sent)
    add("pushonly-loop", "pushonly", push(), env={loop: "3"}, last=done, git_calls=push_before + two, sent=sent)
    wrong = "sha256:" + "0" * 64
    for name, argv, unit, last, calls in (
            ("sha-form", push(sha="x"), 2, "レビュー済み SHA が完全な object ID でない", None),
            ("branch-form", push(branch="a..b"), 2, "固定ブランチ名の形でない", None),
            ("branch-missing", push(branch="missing"), 2, git_failed, local[:1]),
            ("sha-mismatch", push(sha="@TREE@"), 2, "固定ブランチがレビュー済み SHA と一致しない", local[:1]),
            ("set-upstream", push(up), 2, "push-only では追跡設定を変更できない", local),
            ("no-push-digest", push(push_url=""), 2, "push-only に固定 push URL ダイジェストが無い", local),
            ("config-form", push(config="x"), 3, "固定設定ダイジェストの形でない", local),
            ("config-mismatch", push(config=wrong), 3, "公開前のローカル照合が失敗した", local + digest),
            ("push-digest-form", push(push_url="x"), 3, "固定 push URL ダイジェストの形でない", local + digest),
            ("push-digest-mismatch", push(push_url=wrong), 3, "origin の push URL が開始時の値と一致しない", push_before)):
        # git を 1 つも起動しない形は、偽の git を使わない(呼出しが 0 件であることは、旧版との一致で比べる)。
        add(f"pushonly-stops-{name}", "pushonly", argv, unit=unit, last=last, sent=unsent,
            **({"path": "standard"} if calls is None else {"git_calls": calls}))
    vcs = set_config(("remote.origin.vcs", "r4n"))
    add("pushonly-stops-origin", "pushonly", push(), unit=3, world=vcs, last="origin の送信先を一意に確認できない",
        git_calls=local + digest + origin[:2], sent=unsent)
    add("pushonly-stops-push", "pushonly", push(), prepare=seed_bare(diverged=True), last=git_failed,
        git_calls=push_before + one, sent=refused)
    add("pushonly-stops-remote", "pushonly", push(), state=skipped, last=not_same, git_calls=push_before + two,
        sent=refused)

    # 成功の後の標準出力の失敗と、子を起動した後の失敗の文の標準エラーの失敗。
    for buffering, env in (("buffered", {}), ("unbuffered", {"PYTHONUNBUFFERED": "1"})):
        ok = {"env": env, "last": done, "git_calls": push_before + two, "sent": sent}
        for stdout in ("devfull", "broken"):
            add(f"pushonly-stdout-{stdout}-{buffering}", "pushonly", push(), stdout=stdout, **ok)
            add(f"pushonly-stdout-{stdout}-stderr-devfull-{buffering}", "pushonly", push(), stdout=stdout,
                stderr="devfull", **ok)
        # `PUSH_ONLY` と改行で 10 バイト。
        for count in (0, 1, 8, 9, 10):
            add(f"pushonly-write1-budget-{count}-{buffering}", "pushonly", push(), fault=f"write1:budget:{count}", **ok)
        for method in ("cut-first", "short-fail"):
            for count in (1, 9, 10):
                add(f"pushonly-write1-{method}-{count}-{buffering}", "pushonly", push(),
                    fault=f"write1:{method}:{count}", **ok)
        for count in (0, 35, 60, 150, 300, 5000):
            add(f"pushonly-write1-0-write2-budget-{count}-{buffering}", "pushonly", push(), kind="truncated",
                fault=f"write1:budget:0,write2:budget:{count}", **ok)
        for name, state, last in (("remote", skipped, not_same), ("dry-run", {dry_run: {"code": 1}}, git_failed)):
            failed = {"env": env, "state": state, "last": last, "git_calls": push_before + two,
                      "sent": refused if name == "remote" else (True, 1)}
            for stderr in ("devfull", "broken"):
                add(f"pushonly-failed-{name}-stderr-{stderr}-{buffering}", "pushonly", push(), stderr=stderr, **failed)
            for count in (0, 1, 30, 1000):
                add(f"pushonly-failed-{name}-write2-budget-{count}-{buffering}", "pushonly", push(), kind="truncated",
                    fault=f"write2:budget:{count}", **failed)

    # decode: 送る段の呼出元(push の 2 か所・dry-run の 2 つの経路・追跡設定の 2 か所)の非 UTF-8。
    for stream in ("stdout", "stderr"):
        for label, data in (("ff", b"\xff"), ("middle", b"ab\xffcd\xfe"), ("truncated", b"ok\xe3\x81")):
            for where, argv, key, calls, state_sent in (
                    ("push", push(), real_push, push_before + one, unsent),
                    ("push-pr", pr(), real_push, pr_before + one, unsent),
                    ("dry-run", push(), dry_run, push_before + two, (True, 1)),
                    ("dry-run-pr", pr(), dry_run, pr_before + two, (True, 1)),
                    ("tracking-remote", pr(up), f"config --local --replace-all branch.{BRANCH}.remote",
                     pr_before + two + ("config",), sent),
                    ("tracking-merge", pr(up), merge_key, pr_before + both, sent)):
                add(f"decode-{where}-{stream}-{label}", "decode", argv, state={key: {stream: hexed(data)}},
                    last=decode_error(data), git_calls=calls, sent=state_sent)
    return cases


# ---------------------------------------------------------------- 単位 5 の前提(本文の故障の差し込み・固定期待)

BODY_PROBE = r"""
import json, os, sys
parent = os.open(sys.argv[1], os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
leaf = os.open("body", os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent)
out = []
for call in (lambda: os.fstat(leaf).st_size, lambda: len(os.read(leaf, 65536)), lambda: len(os.read(leaf, 65536)),
             lambda: os.fstat(leaf).st_size):
    try:
        out.append(call())
    except OSError as error:
        out.append(-error.errno)
print(json.dumps(out))
"""
# 規則と、3 バイトの本文への fstat・read・read・fstat の結果(失敗は errno の負の数)。
BODY_RULES = {
    "read:eio:1": [3, -5, 3, 3], "read:eio:2": [3, 3, -5, 3], "read:change:1": [3, 3, 1, 4],
    "read:change:2": [3, 3, 0, 4], "fstat:eio:1": [-5, 3, 0, 3], "fstat:eio:2": [3, 3, 0, -5],
}


def check_body_shim(ctx):
    """差し込みの read と fstat の規則が、旧版を動かす Python の本文の開き方に効くこと(どの OS でも、効かなければ不合格)。"""
    folder = ctx.temp / "body-probe"
    folder.mkdir()
    command = [ctx.python.path, "-I", "-c", BODY_PROBE, str(folder)]
    for rule, expected in BODY_RULES.items():
        (folder / "body").write_bytes(b"abc")
        done = run_command(command, cwd=str(ctx.temp), env=dict(ctx.base_env, **shim_env(ctx, rule)),
                           timeout=RUN_TIMEOUT)
        if done.returncode != 0 or json.loads(done.stdout or b"null") != expected:
            raise Failure(f"差し込みの規則 {rule} が旧版の Python に効かない(終了 {done.returncode}・{done.stdout!r}・"
                          f"{done.stderr[-200:]!r}。期待 {expected})")
    (folder / "body").write_bytes(b"abc")
    process = subprocess.Popen(command, cwd=str(ctx.temp), env=dict(ctx.base_env, **shim_env(ctx, "read:pause:2")),
                               start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + RUN_TIMEOUT
        while not stopped(process):
            if process.returncode is not None or time.monotonic() > deadline:
                raise Failure(f"差し込みの規則 read:pause:2 が旧版の Python に効かない(終了 {process.returncode})")
            time.sleep(0.005)
        os.kill(process.pid, signal.SIGCONT)
        stdout, _ = process.communicate(timeout=RUN_TIMEOUT)
        if process.returncode != 0 or json.loads(stdout) != [3, 3, 0, 3]:
            raise Failure(f"差し込みの規則 read:pause:2 の後に続かない(終了 {process.returncode}・{stdout!r})")
    finally:
        if process.returncode is None:
            support_proc.cleanup(ctx.temp, children=[process])


# 本家 3.10.11 で、旧版の関数と標準ライブラリから固定期待を作る。渡された入力(標準入力の JSON)に、結果を付けて返す。
# 照合の JSON の入れ子の上限は Python の段の数で決まるので、`created_pr_checked` を旧版と同じ 4 段目で呼ぶ
# (<module> → main → publish → created_pr_checked)。
UNIT5_GENERATOR = r"""
import importlib.util, json, sys, types, unicodedata
spec = importlib.util.spec_from_file_location("legacy", sys.argv[1])
legacy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(legacy)
sys.stdin.reconfigure(encoding="utf-8")
sys.stdout.reconfigure(encoding="utf-8")
given = json.load(sys.stdin)

def ranges(test):
    out = []
    for code in range(0x110000):
        if test(chr(code)):
            if out and out[-1][1] == code - 1:
                out[-1][1] = code
            else:
                out.append([code, code])
    return out

def unicode_tables():
    marks = "/?#@:"
    return {"version": unicodedata.unidata_version, "digit": ranges(str.isdigit),
            "decimal_zero": [code for code in range(0x110000) if unicodedata.decimal(chr(code), None) == 0],
            "space": ranges(str.isspace), "line_boundary": ranges(lambda ch: len(("a" + ch + "b").splitlines()) == 2),
            "nfkc_delimiter": [code for code in range(0x110000) if chr(code) not in marks
                               and any(mark in unicodedata.normalize("NFKC", chr(code)) for mark in marks)]}

def raised(error):
    trace = error.__traceback__
    while trace.tb_next is not None:
        trace = trace.tb_next
    return ["raised", type(error).__name__, str(error), str(trace.tb_lineno)]

def url_case(text, digits):
    sys.set_int_max_str_digits(digits)
    try:
        url, number = legacy.exact_pr_url(text, given["url"]["repo"])
        sys.set_int_max_str_digits(0)
        return ["ok", url, str(number)]
    except legacy.Failed as error:
        return ["failed", str(error)]
    except Exception as error:
        return raised(error)

def parse_case(url):
    try:
        return list(legacy.urlparse(url))
    except ValueError as error:
        return [str(error)]

def publish(case, view):
    facts = given["json"]
    url = facts["url"] + case.get("number", "17")
    outputs = [url + "\n", view]
    legacy.read_body = lambda directory, body: ""
    legacy.run = lambda argv, **options: types.SimpleNamespace(returncode=0, stdout=outputs.pop(0), stderr="")
    legacy.created_pr_checked(".", "gh", facts["repo"], facts["branch"], facts["base"].replace("?", "\udcff"),
                              facts["sha"], "", "t")

def view_case(case, view):
    sys.set_int_max_str_digits(case.get("max_digits", 4300))
    try:
        publish(case, view)
        return ["ok"]
    except legacy.Failed as error:
        return ["failed", str(error)]
    except Exception as error:
        return raised(error)

if "unicode" in given:
    given["unicode"] = unicode_tables()
if "url" in given:
    for case in given["url"]["cases"]:
        case["result"] = url_case(case["text"], case["max_digits"])
    for case in given["url"]["parse"]:
        case["result"] = parse_case(case["url"])
if "json" in given:
    # view_case を <module> の直下で呼ぶ(段の数を旧版と同じにする)。
    for case in given["json"]["cases"]:
        case["result"] = view_case(case, case["text"])
    for case in given["json"]["nests"]:
        case["result"] = view_case(case, case["open"] * case["depth"] + case["inner"] + case["close"] * case["depth"])
sys.set_int_max_str_digits(0)
json.dump(given, sys.stdout, ensure_ascii=False)
"""
UNIT5_FIXTURES = {name: ROOT / f"native/fixtures/r4n/{name}.json" for name in ("unicode", "url", "json")}


def make_unit5_fixtures(python_path, given):
    """入力(unicode・url・json の組。前の結果が付いていてもよい)から、固定期待を本家 3.10.11 で作り直す。

    固定期待のファイルを書き直すときは、入力を足したファイルを読んでこの関数へ渡し、戻り値を
    `unit5_fixture_text` の形で書く。
    """
    done = run_command([python_path, "-I", "-B", "-c", UNIT5_GENERATOR, str(SCRIPTS / "publish-guard.py")], cwd="/",
                       env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"}, input=json.dumps(given).encode(), timeout=600)
    if done.returncode != 0:
        raise Failure(f"単位 5 の固定期待を作り直せない: {done.stderr[-600:]!r}")
    return json.loads(done.stdout)


def unit5_fixture_text(value):
    """固定期待のファイルの字面(1 件を 1 行にする)。"""
    def one(item):
        return json.dumps(item, ensure_ascii=False)
    lines = []
    for key, item in value.items():
        if isinstance(item, list) and item and isinstance(item[0], dict):
            lines.append(f" {one(key)}: [\n  " + ",\n  ".join(one(entry) for entry in item) + "\n ]")
        else:
            lines.append(f" {one(key)}: {one(item)}")
    return "{\n" + ",\n".join(lines) + "\n}\n"


def check_unit5_fixtures(ctx):
    """単体検査の固定期待(Unicode の表・URL・照合の JSON)が、本家 3.10.11 で作り直した値と同じこと。"""
    texts = {name: path.read_text(encoding="utf-8") for name, path in UNIT5_FIXTURES.items()}
    made = make_unit5_fixtures(ctx.python.path, {name: json.loads(text) for name, text in texts.items()})
    for name, text in texts.items():
        if unit5_fixture_text(made[name]) != text:
            at = first_difference(unit5_fixture_text(made[name]), text)
            raise Failure(f"固定期待 {UNIT5_FIXTURES[name].name} が本家 3.10.11 で作り直した値と違う({at} 文字目から "
                          f"{text[max(0, at - 80):at + 80]!r})")


# ---------------------------------------------------------------- 単位 5 の群

PR_URL = "https://github.com/o/r/pull/17"
REVIEWS = ".claude/reviews/u5"
DROP = object()


def pr_view(changes=None, url=PR_URL, number=17):
    """照合の合う `gh api` の JSON の値に、`head.repo.owner` の形の名前で違いを当てたもの(DROP は欄を消す)。"""
    repo = {"full_name": "o/r", "owner": {"login": "o"}}
    value = {"html_url": url, "number": number, "state": "open",
             "head": {"ref": BRANCH, "sha": "@SHA@", "repo": repo},
             "base": {"ref": "main", "repo": json.loads(json.dumps(repo))}}
    for name, changed in (changes or {}).items():
        *path, last = name.split(".")
        target = value
        for part in path:
            target = target[part]
        if changed is DROP:
            del target[last]
        else:
            target[last] = changed
    return value


def gh_ok(create=PR_URL + "\n", api=None, **more):
    """PR の経路の偽の gh の応答(create と api の標準出力。api の既定は照合の合う JSON)。"""
    if api is None:
        api = pr_view()
    return {"create": {"text": create, **more.get("create_reply", {})},
            "api": {"text": api if isinstance(api, (str, bytes)) else json.dumps(api), **more.get("api_reply", {})}}


def body_files(build):
    """本文のファイルの準備(各実行の前に .claude/reviews/u5 を作り直す)。"""
    def prepare(ctx):
        folder = ctx.work / REVIEWS
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir()
        build(folder)
    return prepare


def body_data(data):
    return body_files(lambda folder: (folder / "b.md").write_bytes(data))


def make_socket(path):
    """socket のファイルを作る(パスの長さの上限を受けないよう、フォルダを作業ディレクトリにした子で作る)。"""
    done = run_command([sys.executable, "-I", "-c",
                        "import socket, sys; socket.socket(socket.AF_UNIX).bind(sys.argv[1])", path.name],
                       cwd=str(path.parent), timeout=RUN_TIMEOUT)
    if done.returncode != 0:
        raise Failure(f"socket を作れない: {done.stderr[-300:]!r}")


def linked_claude(ctx, path):
    """`.claude` を symlink にした作業ツリー。"""
    (path / ".claude").rename(path / "real-claude")
    (path / ".claude").symlink_to("real-claude")


def work_link(ctx):
    link = ctx.temp / "work-link"
    if not link.is_symlink():
        link.symlink_to(ctx.work)


# 起動の失敗(E2BIG)に使う、偽の gh への長いパス(PATH_MAX の手前)。`--gh` には名前(LONG_GH)だけを渡し、PATH の形
# long-gh から探させる(長いパスが親の引数に入ると、子の大きさとの差が消える)。PATH の `gh` は偽の gh(失敗する方)のまま。
LONG_GH = "r4n-gh"


def long_folder(temp):
    limit = 4000 if LINUX else 1000
    folder = temp / "long"
    while len(str(folder)) + 110 < limit:
        folder = folder / ("d" * min(100, limit - len(str(folder)) - 5))
    return folder


def long_gh(ctx):
    return long_folder(ctx.temp) / LONG_GH


def make_long_gh(ctx):
    path = long_gh(ctx)
    if not path.is_symlink():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.symlink_to(ctx.fakes.gh)


def big_env(total):
    """環境を total バイト大きくする変数(BIG_ENV_<n>。1 つの上限があるので 10 万バイトずつに分ける)。"""
    return {f"BIG_ENV_{index}": "x" * min(100_000, total - start)
            for index, start in enumerate(range(0, total, 100_000))}


def e2big_gh_padding(ctx, case, env, argv, checked):
    """gh だけが `E2BIG` で起動できない大きさにする変数(BIG_ENV_<n>)。

    git の引数には大きな --title が無いので、git は起動できる。gh は #! の行を持つスクリプトで、起動のときに、PATH から
    見つけた自分の長いパスが引数に積まれるので、名前だけを受け取る親より大きくなる。親が起動できるいちばん大きい値から
    少しずつ下げて、旧版が `外部コマンドを起動できない` で止まる大きさを選ぶ。
    """
    # 見つからない gh も同じ最後の行になるので、PATH から偽の gh が見つかることを先に確かめる。
    if shutil.which(LONG_GH, path=env["PATH"]) != str(long_gh(ctx)):
        raise Failure(f"{case.name}: PATH から長いパスの gh({LONG_GH})が見つからない")
    # 親が起動できるかは、旧版と同じ長さのパスの、何もしないスクリプトで見る(起動の大きさは同じで、旧版を動かさない)。
    script = legacy_tree(ctx.temp, case.limits) / "publish-guard.py"
    idle = script.with_name("publish-guard.no")
    idle.write_text("")

    def starts(total):
        try:
            done = run_command([ctx.python.path, str(idle), *argv], cwd=str(ctx.temp), env=dict(env, **big_env(total)),
                               timeout=RUN_TIMEOUT)
        except OSError:
            return False
        if done.returncode != 0:
            raise Failure(f"{case.name}: 何もしないスクリプトが終了 {done.returncode}: {done.stderr[-300:]!r}")
        return True

    low, high = 0, E2BIG_LIMIT
    if starts(high) or not starts(low):
        raise Failure(f"{case.name}: 起動できる大きさの境目が 0〜{E2BIG_LIMIT} バイトに無い")
    while high - low > 1:
        middle = (low + high) // 2
        low, high = (middle, high) if starts(middle) else (low, middle)
    probe = replace(case, kind="compare")
    for step in (100, 300, 600, 1000, 1500, 2000, 3000):
        trial = big_env(low - step)
        result = execute(ctx, probe, "old", dict(env, **trial), argv, checked)
        if last_line(result.stderr) == case.last:
            return trial
    raise Failure(f"{case.name}: 旧版と git が起動でき、gh だけが E2BIG になる大きさが無い")


def check_pr_basic(ctx, case, result, side):
    """完了条件 3: 終了 0・URL だけの標準出力・空の標準エラー・gh の 2 回の引数・`pr create` の標準入力が b.md。"""
    if (result.code, result.stdout, result.stderr) != (0, PR_URL.encode() + b"\n", b""):
        raise Failure(f"{case.name}/{side}: 成功の結果でない: {result.code} {result.stdout!r} {result.stderr[-300:]!r}")
    expected = [["pr", "create", "-R", "github.com/o/r", "--base", "main", "--head", BRANCH, "--title", "t",
                 "--body-file", "-"], ["api", "--hostname", "github.com", "repos/o/r/pulls/17"]]
    if gh_calls(result.calls) != [[word.encode() for word in args] for args in expected]:
        raise Failure(f"{case.name}/{side}: gh の引数が違う: {gh_calls(result.calls)}")
    check_body(ctx.work / ".claude/reviews/b.md")(ctx, case, result, side)


def check_body(source):
    """`pr create` の標準入力が、本文のファイルのバイト列(か渡したバイト列)と同じこと。"""
    def check(ctx, case, result, side):
        data = source if isinstance(source, bytes) else source.read_bytes()
        found = [call["data"] for call in result.calls if call.get("act") == "stdin"]
        if found != [data.hex()]:
            raise Failure(f"{case.name}/{side}: pr create の標準入力が本文と違う({len(found)} 件)")
    return check


def unit5_cases():
    """単位 5 の群(body・pr・url・json・timeout-gh・timeout-real-gh・sigint-gh・sigterm-gh・sigterm-body)と、
    群 decode の gh の 2 つの呼出元(:302・:308)。どのケースも、手元の bare へ送った後の段で終わる。"""
    cases = []

    def add(name, group, argv=(), last="", gh=None, body=None, base=None, **options):
        chosen = {"--repo": "github.com/o/r", "--base": "main", "--body-file": ".claude/reviews/b.md", "--title": "t",
                  "--gh": "@GH@", "--dir": "@WORK@", **(base or {})}
        if body is not None:
            chosen["--body-file"] = body
        words = ["--sha", "@SHA@", "--branch", BRANCH, "--config-digest", "@DIGEST@"]
        for key, value in chosen.items():
            if value is not None:
                words += [key, value]
        # どのケースも、送った後(送信と dry-run の 2 回つないだ後)の段で終わる。
        cases.append(Case(name, group, 5, words + list(argv), last=last, gh=gh_ok() if gh is None else gh,
                          sent=(True, 2), **options))

    def decode_error(data):
        try:
            data.decode("utf-8")
        except UnicodeDecodeError as error:
            return f"UnicodeDecodeError: {error}"
        raise Failure(f"壊れた UTF-8 でない: {data!r}")

    not_review = "PR 本文は worktree の .claude/reviews/ 下の通常ファイルでない"
    unreadable = "PR 本文を読めない"
    not_regular = "PR 本文が通常ファイルでない"
    too_large = "PR 本文が上限を超える"
    not_utf8 = "PR 本文が UTF-8 でない"
    io_error = "OSError: [Errno 5] Input/output error"
    no_create = "PR を作成できない"
    no_launch = "外部コマンドを起動できない"
    timed_out = "外部コマンドが時間切れ"
    not_one = "PR 作成結果が URL 1 件でない"
    not_repo = "PR 作成結果が固定リポジトリの URL 1 件でない"

    def created(rest, url=PR_URL):
        return f"作成済み PR {url}{rest}"

    view_failed, view_unreadable = created(" を照合できない"), created(" の照合結果を読めない")
    mismatch = created(" が固定した repository/head/base/SHA と一致しない")

    # body: 形の誤り・開けないもの・通常のファイルでないもの・大きさ・文字・読む途中の変化と失敗。
    for name, value in (("bare-name", "b.md"), ("folder-only", ".claude/reviews"), ("folder-slash", ".claude/reviews/"),
                        ("dot", ".claude/reviews/./b.md"), ("dotdot", ".claude/reviews/../reviews/b.md"),
                        ("double-slash", ".claude/reviews//b.md"), ("last-slash", ".claude/reviews/b.md/"),
                        ("absolute", "@WORK@/.claude/reviews/b.md"), ("dot-first", "./.claude/reviews/b.md"),
                        ("other-folder", ".claude/review/b.md"), ("root", "/"), ("space", " .claude/reviews/b.md"),
                        ("surrogate", b".claude/reviews\xff/b.md")):
        add(f"body-form-{name}", "body", last=not_review, base={"--body-file": value})
    inside = REVIEWS + "/b.md"

    def build(action):
        return body_files(action)

    add("body-symlink", "body", body=inside, last=unreadable,
        prepare=build(lambda folder: (folder / "b.md").symlink_to("../b.md")))
    add("body-symlink-middle", "body", body=REVIEWS + "/way/b.md", last=unreadable,
        prepare=build(lambda folder: (folder / "way").symlink_to("..")))
    add("body-symlink-claude", "body", base={"--dir": "@CASE@"}, last=unreadable, world=linked_claude)
    add("body-dir-symlink", "body", base={"--dir": "@TEMP@/work-link"}, last=unreadable, prepare=work_link)
    add("body-dir-symlink-slash", "body", base={"--dir": "@TEMP@/work-link/"}, prepare=work_link)
    add("body-dir-relative", "body", base={"--dir": "work"})
    add("body-socket", "body", body=inside, last=unreadable, prepare=build(lambda folder: make_socket(folder / "b.md")))
    add("body-fifo", "body", body=inside, last=not_regular, prepare=build(lambda folder: os.mkfifo(folder / "b.md")))
    add("body-folder", "body", body=REVIEWS, last=not_regular, prepare=build(lambda folder: None))
    add("body-missing", "body", body=inside, last=unreadable, prepare=build(lambda folder: None))
    add("body-missing-folder", "body", body=REVIEWS + "/none/b.md", last=unreadable, prepare=build(lambda folder: None))
    add("body-file-as-folder", "body", body=inside + "/x", last=unreadable, prepare=body_data(b"x"))
    add("body-name-too-long", "body", body=REVIEWS + "/" + "x" * 300, last=unreadable, prepare=build(lambda folder: None))
    add("body-no-permission", "body", body=inside, last=unreadable, prepare=build(
        lambda folder: ((folder / "b.md").write_text("x"), (folder / "b.md").chmod(0))))
    add("body-surrogate-name", "body", body=os.fsencode(REVIEWS) + b"/\xff.md", last=unreadable,
        prepare=build(lambda folder: None))
    add("body-dots-name", "body", body=REVIEWS + "/...", prepare=build(
        lambda folder: (folder / "...").write_bytes(b"dots")), check=check_body(b"dots"))
    full = b"0123456789abcde\n" * (1 << 16)
    for name, data in (("exact-limit", full), ("piece", full[:65536]), ("piece-more", full[:65537]),
                       ("empty", b""), ("bom", b"\xef\xbb\xbf# x\n"), ("crlf", b"a\r\nb\rc\n"), ("nul", b"a\0b"),
                       ("four-bytes", "😀𠮷\u2028\x85".encode())):
        add(f"body-{name}", "body", body=inside, prepare=body_data(data), check=check_body(data))
    add("body-over-limit", "body", body=inside, last=not_regular, prepare=body_data(full + b"x"))
    for name, data in (("ff", b"ok\xff"), ("surrogate", b"\xed\xa0\x80"), ("truncated", b"ok\xe3\x81"),
                       ("overlong", b"\xc0\xaf"), ("utf16", "あ".encode("utf-16"))):
        add(f"body-invalid-{name}", "body", body=inside, last=not_utf8, prepare=body_data(data))
    # 読む途中の変化と失敗(故障の注入。1 回目の read で全部を読み、2 回目で終わりを見る。1 MiB は 16 回と 1 回)。
    for rule, last in (("read:change:1", too_large), ("read:change:2", too_large), ("read:change:3", ""),
                       ("read:eio:1", io_error), ("read:eio:2", io_error), ("read:eio:3", ""),
                       ("fstat:eio:1", io_error), ("fstat:eio:2", io_error), ("fstat:eio:3", "")):
        add("body-fault-" + rule.replace(":", "-"), "body", body=inside, last=last, prepare=body_data(b"abc\n"),
            fault=rule)
    add("body-fault-invalid-and-changed", "body", body=inside, last=too_large, prepare=body_data(b"\xff"),
        fault="read:change:2")
    for rule, last in (("read:change:16", too_large), ("read:change:17", too_large), ("read:eio:17", io_error),
                       ("read:eio:18", "")):
        add("body-fault-limit-" + rule.replace(":", "-"), "body", body=inside, last=last, prepare=body_data(full),
            fault=rule)

    # pr: 正常・gh の失敗・照合の各欄・標準入力・起動の失敗・成功の出力の失敗。
    local = ("rev-parse", "cat-file")
    origin = ("remote", "config", "remote", "remote", "config")
    git_all = local + origin + ("rev-parse", "config", "push", "push")
    add("pr-basic", "pr", path="fake-git", git_calls=git_all, check=check_pr_basic)
    add("pr-scp", "pr", base={"--dir": "@CASE@"}, world=origin_urls(SCP_URL))
    add("pr-set-upstream", "pr", ["--set-upstream"], path="fake-git", git_calls=git_all + ("config", "config"))
    add("pr-push-url-digest-ignored", "pr", ["--push-url-digest", "x"])
    add("pr-title-forms", "pr", base={"--title": "見出し \"x\" $(y)\n2 行目"})
    add("pr-title-surrogate", "pr", base={"--title": b"t\xff"})
    add("pr-create-failed", "pr", gh={"create": {"code": 1, "text": PR_URL + "\n", "stderr": b"secret\n".hex()}},
        last=no_create)
    add("pr-create-code-255", "pr", gh={"create": {"code": 255}}, last=no_create)
    add("pr-default-gh", "pr", base={"--gh": None}, last=no_create)
    add("pr-api-failed", "pr", gh=gh_ok(api_reply={"code": 1}), last=view_failed)
    add("pr-api-failed-invalid-json", "pr", gh=gh_ok(api="x", api_reply={"code": 4}), last=view_failed)
    add("pr-api-stderr", "pr", gh=gh_ok(api_reply={"stderr": b"warning\n".hex()},
                                        create_reply={"stderr": b"Creating pull request\n".hex()}))
    different = {"html_url": PR_URL + "/", "number": 18, "head": "x", "head.ref": "task/y", "head.sha": "0" * 40,
                 "head.repo": "o/r", "head.repo.full_name": "x/r", "head.repo.owner": "o", "head.repo.owner.login": "O",
                 "base": ["main"], "base.ref": "Main", "base.repo": [], "base.repo.full_name": "o/R"}
    for name, value in different.items():
        label = name.replace(".", "-")
        for kind, changed in (("different", value), ("null", None), ("missing", DROP)):
            add(f"pr-{label}-{kind}", "pr", gh=gh_ok(api=pr_view({name: changed})), last=mismatch)
    add("pr-unused-fields", "pr", gh=gh_ok(api=pr_view({"base.repo.owner": DROP, "state": "closed", "extra": [1]})))
    for name, value in (("false", "false"), ("zero", "0"), ("zero-float", "0.0"), ("minus-zero", "-0.0"),
                        ("empty-string", '""'), ("empty-list", "[]"), ("empty-dict", "{}"), ("true", "true"),
                        ("one", "1"), ("nan", "NaN"), ("list", "[{}]")):
        for part in ("head", "base"):
            text = json.dumps(pr_view({part: "@HERE@"})).replace('"@HERE@"', value)
            add(f"pr-{part}-{name}", "pr", gh=gh_ok(api=text), last=mismatch)
    # 標準入力: PIPE_BUF をまたぐ本文・途中で閉じる gh・読まない gh。
    for name, size in (("pipe-buf", 4096), ("pipe-buf-more", 4097), ("large", 200_000)):
        add(f"pr-body-{name}", "pr", body=inside, prepare=body_data(full[:size]), check=check_body(full[:size]))
    for name, count in (("at-once", 0), ("midway", 5000)):
        add(f"pr-stdin-closed-{name}", "pr", body=inside, prepare=body_data(full),
            gh=gh_ok(create_reply={"read_bytes": count}))
    add("pr-stdin-unread", "pr", body=inside, prepare=body_data(b"abc\n"), gh=gh_ok(create_reply={"read_stdin": False}))
    # gh の起動の失敗。
    for name, value in (("missing", "@TEMP@/none"), ("empty", ""), ("directory", "@TEMP@/launch-fakes/directory"),
                        ("no-exec", "@TEMP@/launch-fakes/no-exec"), ("no-shebang", "@TEMP@/launch-fakes/no-shebang"),
                        ("enoexec", "@TEMP@/launch-fakes/enoexec"), ("not-on-path", "r4n-no-such-gh"),
                        ("too-long-path", "/" + "x" * 5000), ("too-long-name", "x" * 300)):
        add(f"pr-gh-{name}", "pr", base={"--gh": value}, last=no_launch)
    add("pr-gh-list", "pr", ["--gh=--"], base={"--gh": None},
        last="TypeError: expected str, bytes or os.PathLike object, not list")
    add("pr-gh-e2big-title", "pr", base={"--title": "t" * 120_000, "--gh": LONG_GH}, prepare=make_long_gh,
        path="long-gh", kind="e2big-gh", last=no_launch)
    # 成功の URL の出力の失敗。
    whole = len(PR_URL) + 1
    for label, env in (("", {}), ("-unbuffered", {"PYTHONUNBUFFERED": "1"})):
        for kind in ("devfull", "broken"):
            add(f"pr-stdout-{kind}{label}", "pr", stdout=kind, env=env)
        for rule in (*(f"budget:{count}" for count in (0, 1, whole - 1, whole)), "cut-first:5", "short-fail:5"):
            add(f"pr-fault-{rule.replace(':', '-')}{label}", "pr", fault="write1:" + rule, env=env)
    for kind in ("devfull", "broken"):
        add(f"pr-mismatch-stderr-{kind}", "pr", gh=gh_ok(api="{}"), stderr=kind, last=mismatch)

    # url: 通ったもの・落ちたもの・例外のもの。番号が 17 のものは照合まで進む。
    def url_case(name, text, last=None, url=None, number=17, **options):
        """last が無ければ、出た URL(url か、前後の空白を除いた text)で照合を通って成功する。"""
        shown = url if url is not None else text.strip()
        add(f"url-{name}", "url", gh=gh_ok(create=text, api=pr_view(url=shown, number=number)), last=last or "",
            **options)

    head = "https://github.com/o/r/pull/"
    url_case("ideographic-space", "\n\u3000 " + PR_URL + " \u3000\n\n")
    url_case("nel", PR_URL + "\x85")
    url_case("cr", PR_URL + "\r", url=PR_URL)
    url_case("crlf", "\r\n" + PR_URL + "\r\n", url=PR_URL)
    url_case("tab-inside", "https://github.com/o/\tr/pull/1\t7")
    url_case("upper-scheme", "HTTPS://github.com/o/r/pull/17")
    url_case("zeros", head + "017")
    for name, digits in (("fullwidth", "１７"), ("arabic", "١٧"), ("mixed", "1７"), ("bold", "𝟏𝟕")):
        url_case(f"digits-{name}", head + digits)
    for name, mark in (("query", "?"), ("params", ";"), ("fragment", "#"), ("all", ";?#")):
        # 空の ?・;・# は形を通り、照合の html_url との一致で決まる(同じ字面なら通る)。
        url_case(f"empty-{name}", PR_URL + mark)
        text = PR_URL + mark
        add(f"url-empty-{name}-mismatch", "url", gh=gh_ok(create=text + "\n"),
            last=created(" が固定した repository/head/base/SHA と一致しない", text))
    for name, text in (("empty", ""), ("blank", " \n\u3000\n"), ("two", PR_URL + "\n" + PR_URL + "\n"),
                       ("note-first", "Creating pull request\n" + PR_URL + "\n"), ("line-separator", PR_URL + "\u2028x"),
                       ("paragraph", PR_URL + "\u2029x"), ("form-feed", PR_URL + "\fx"), ("file-separator", PR_URL + "\x1cx")):
        url_case(f"lines-{name}", text, not_one)
    for name, text in (("zero", head + "0"), ("zero-zero", head + "000"), ("user", "https://u@github.com/o/r/pull/17"),
                       ("port", "https://github.com:443/o/r/pull/17"), ("last-slash", PR_URL + "/"),
                       ("files", PR_URL + "/files"), ("upper-owner", "https://github.com/O/r/pull/17"),
                       ("upper-host", "https://GitHub.com/o/r/pull/17"), ("other-repo", "https://github.com/o/x/pull/17"),
                       ("issues", "https://github.com/o/r/issues/17"), ("no-slashes", "https:github.com/o/r/pull/17"),
                       ("three-slashes", "https:///o/r/pull/17"), ("underscore", head + "1_7"), ("plus", head + "+17"),
                       ("minus", head + "-1"), ("letters", head + "x"), ("no-number", head), ("short", "https://github.com/o/r"),
                       ("control-first", "\x01" + PR_URL), ("http", "http://github.com/o/r/pull/17"),
                       ("no-scheme", "github.com/o/r/pull/17"), ("bad-scheme", "ht_tps://github.com/o/r/pull/17"),
                       ("params", PR_URL + ";x"), ("query", PR_URL + "?x"), ("fragment", PR_URL + "#x"),
                       ("space-inside", head + "1 7"), ("percent", head + "%31"), ("brackets", "https://[::1]/o/r/pull/17"),
                       ("brackets-empty", "https://a[]b/o/r/pull/17"), ("nfkc-harmless", "https://ｇithub.com/o/r/pull/17"),
                       ("nfkc-in-path", "https://github.com/o/r/pull/℀"), ("text", "x")):
        url_case(f"form-{name}", text + "\n", not_repo)
    ipv6 = "ValueError: Invalid IPv6 URL"
    for name, text in (("open", "https://[github.com/o/r/pull/17"), ("close", "https://github.com]/o/r/pull/17"),
                       ("other-scheme", "x://["), ("no-scheme", "//[/x"), ("before-nfkc", "https://[℀/x")):
        url_case(f"ipv6-{name}", text, ipv6)
    for code in json.loads(UNIT5_FIXTURES["unicode"].read_text(encoding="utf-8"))["nfkc_delimiter"]:
        host = f"github{chr(code)}com"
        url_case(f"nfkc-{code:x}", f"https://{host}/o/r/pull/17",
                 f"ValueError: netloc '{host}' contains invalid characters under NFKC normalization")
    invalid = "ValueError: invalid literal for int() with base 10: "
    for name, digits in (("superscript", "²"), ("circled", "①"), ("after-digit", "1²"), ("subscript", "₇"),
                         ("ethiopic", "፩"), ("kharosthi", "𐩀")):
        url_case(f"int-{name}", head + digits, invalid + repr(digits))
    url_case("int-long-repr", head + "²" * 300, invalid + "'" + "²" * 199)
    over = "ValueError: Exceeds the limit ({}) for integer string conversion: value has {} digits; use " \
           "sys.set_int_max_str_digits() to increase the limit"
    url_case("int-4301", head + "1" * 4301, over.format(4300, 4301))
    url_case("int-4301-zeros", head + "0" * 4300 + "1", over.format(4300, 4301))
    url_case("int-4301-then-superscript", head + "1" * 4301 + "²", over.format(4300, 4301))
    big = "1" * 4300
    text = json.dumps(pr_view(url=head + big, number="@N@"))
    add("url-int-4300", "url", gh=gh_ok(create=head + big, api=text.replace('"@N@"', big)))
    for label, limit, count, last in (("0", "0", 4301, ""), ("0-long", "0", 9000, ""), ("640", "640", 641, None),
                                      ("640-exact", "640", 640, ""), ("5000", "5000", 4301, "")):
        value = "7" * count
        text = json.dumps(pr_view(url=head + value, number="@N@")).replace('"@N@"', value)
        add(f"url-int-limit-{label}", "url", gh=gh_ok(create=head + value, api=text),
            last=over.format(640, 641) if last is None else last, env={"PYTHONINTMAXSTRDIGITS": limit})
    if LINUX:
        # 番号が 1 つの引数の上限(128 KiB)を超えると、`gh api` だけが E2BIG になる(Mac には 1 つの引数の上限が無い)。
        add("url-int-e2big", "url", gh=gh_ok(create=head + "7" * 140_000), last=no_launch,
            env={"PYTHONINTMAXSTRDIGITS": "0"})

    # json: 数の等価・同じ鍵・NaN・BOM・制御文字・入れ子の上限・桁数の上限・dict でない値。
    def json_case(name, text, last="", number="17", **options):
        add(f"json-{name}", "json", gh=gh_ok(create=head + number + "\n", api=text), last=last, **options)

    def numbered(value, number="17"):
        """`number` の字面だけを変えた、照合の合う JSON。"""
        return json.dumps(pr_view(url=head + number, number="@N@")).replace('"@N@"', value)

    def missed(number="17"):
        return created(" が固定した repository/head/base/SHA と一致しない", head + number)

    for name, value, number, ok in (
            ("float", "17.0", "17", True), ("exponent", "1.7e1", "17", True), ("true", "true", "1", True),
            ("true-17", "true", "17", False), ("false", "false", "1", False), ("string", '"17"', "17", False),
            ("minus", "-17", "17", False), ("fraction", "17.5", "17", False), ("nan", "NaN", "17", False),
            ("infinity", "Infinity", "17", False), ("huge-exponent", "1e999", "17", False),
            ("one-float", "1.0", "1", True), ("list", "[17]", "17", False)):
        json_case(f"number-{name}", numbered(value, number), "" if ok else missed(number), number)
    for name, value, number, ok in (
            ("39", "1" * 39, "1" * 39, True), ("39-other", "1" * 38 + "2", "1" * 39, False),
            ("60-other", "1" * 59 + "2", "1" * 60, False), ("zeros", "9" * 50, "00" + "9" * 50, True),
            ("exact-float", "1e23", "99999999999999991611392", True), ("near-float", "1e23", "1" + "0" * 23, False),
            ("2-53", "9007199254740993.0", "9007199254740992", True),
            ("2-53-other", "9007199254740993.0", "9007199254740993", False)):
        json_case(f"long-{name}", numbered(value, number), "" if ok else missed(number), number)
    for name, last_digit in (("same", "1"), ("other", "2")):
        number = "1" * 4400
        json_case(f"unlimited-{name}", numbered("1" * 4399 + last_digit, number),
                  "" if last_digit == "1" else missed(number), number, env={"PYTHONINTMAXSTRDIGITS": "0"})
    good = json.dumps(pr_view())
    json_case("same-key-last-wins", good[:-1] + ', "number": 18, "number": 17}')
    json_case("same-key-last-differs", good[:-1] + ', "number": 18}', mismatch)
    json_case("spaces", " \t\r\n" + good + "\r\n ")
    json_case("escaped", good.replace("html_url", "html\\u005furl").replace("main", "m\\u0061in"))
    json_case("nan-elsewhere", good[:-1] + ', "x": [NaN, -Infinity, 1e999, -0]}')
    json_case("surrogate-base", json.dumps(pr_view({"base.ref": "m\udcff"})), base={"--base": b"m\xff"})
    json_case("surrogate-other", json.dumps(pr_view({"base.ref": "m\udcfe"})), mismatch, base={"--base": b"m\xff"})
    json_case("surrogate-pair", json.dumps(pr_view({"base.ref": "m😀"})), base={"--base": "m😀"})
    for name, text in (("bom", "\ufeff" + good), ("control", good[:-1] + ', "x": "a\x01b"}'), ("empty", ""),
                       ("text", "not json"), ("cut", good[:-1]), ("extra", good + " x"), ("single-quote", "{'a': 1}"),
                       ("last-comma", good[:-1] + ",}"), ("newline-in-string", good[:-1] + ', "x": "a\nb"}'),
                       ("bad-escape", '{"a": "\\q"}'), ("leading-zero", numbered("017")), ("minus-nan", "-NaN")):
        json_case(name, text, view_unreadable)
    for name, text, kind in (("list", "[]", "list"), ("list-of-view", f"[{good}]", "list"), ("string", '"x"', "str"),
                             ("int", "1", "int"), ("float", "1.5", "float"), ("nan", "NaN", "float"),
                             ("true", "true", "bool"), ("null", "null", "NoneType")):
        json_case(f"top-{name}", text, f"AttributeError: '{kind}' object has no attribute 'get'")
    exceeded = "RecursionError: maximum recursion depth exceeded"
    calling = exceeded + " while calling a Python object"
    for kind, left, right, passed in (("array", "[", "]", "AttributeError: 'list' object has no attribute 'get'"),
                                      ("object", '{"a":', "}", mismatch)):
        deep = f"{exceeded} while decoding a JSON {kind} from a unicode string"
        json_case(f"depth-{kind}-992", left * 992 + "1" + right * 992, passed)
        json_case(f"depth-{kind}-993", left * 993 + "1" + right * 993, deep)
        json_case(f"depth-{kind}-992-nan", left * 992 + "NaN" + right * 992, calling)
        # 上限の近くの誤りは、JSONDecodeError を作る途中で RecursionError になる。
        for depth, last in ((989, view_unreadable), (990, calling), (991, exceeded), (992, calling)):
            json_case(f"depth-{kind}-{depth}-error", left * depth + "1 1" + right * depth, last)
        json_case(f"depth-{kind}-992-no-value", left * 992 + "x" + right * 992, view_unreadable)
    json_case("depth-in-the-view", good[:-1] + ', "x": ' + "[" * 991 + "]" * 991 + "}")
    json_case("digits-4301", numbered("1" * 4301), over.format(4300, 4301))
    json_case("digits-4300-elsewhere", good[:-1] + ', "x": ' + "1" * 4300 + "}")
    json_case("digits-640", numbered("1" * 641), over.format(640, 641), env={"PYTHONINTMAXSTRDIGITS": "640"})
    json_case("digits-float", good[:-1] + ', "x": ' + "1" * 4301 + ".0}")

    # decode: gh の 2 つの呼出元(:302・:308)の標準出力と標準エラーの非 UTF-8(終了値の確かめより先)。
    for key in ("create", "api"):
        for stream in ("stdout", "stderr"):
            for label, data in (("ff", b"\xff"), ("middle", b"ab\xffcd\xfe"), ("truncated", b"ok\xe3\x81")):
                gh = gh_ok()
                gh[key] = {"text": data} if stream == "stdout" else dict(gh[key], stderr=data.hex())
                add(f"decode-gh-{key}-{stream}-{label}", "decode", gh=gh, last=decode_error(data))
        gh = gh_ok()
        gh[key] = {"text": b"\xff", "code": 1}
        add(f"decode-gh-{key}-failed-and-invalid", "decode", gh=gh, last=decode_error(b"\xff"))

    # timeout-gh(短い上限。gh は 2 秒。git は、送る段が混んだ機械でも終わる長さ)と、実時間の 30 秒。
    limits = ("25", "2", "9", "9")
    shapes = (("sleeper", {"sleep": 3.5}), ("holder", {"grandchild": True}), ("closed", {"close": True, "sleep": 3.5}))
    for key in ("create", "api"):
        for shape, reply in shapes:
            add(f"timeout-gh-{key}-{shape}", "timeout-gh", gh=gh_ok(**{f"{key}_reply": reply}), limits=limits,
                last=timed_out)
    # 標準入力を読まない gh へ、パイプの容量を超える本文を書く途中で時間切れになる。
    add("timeout-gh-unread-body", "timeout-gh", body=inside, prepare=body_data(full), limits=limits, last=timed_out,
        gh=gh_ok(create_reply={"read_stdin": False, "sleep": 3.5}))
    add("timeout-gh-fast", "timeout-gh", limits=("25", "9", "9", "9"))
    add("timeout-real-gh", "timeout-real-gh", gh=gh_ok(create_reply={"sleep": 31.5}), last=timed_out)

    # sigterm-gh・sigint-gh: gh を待つ間。
    waiting = {"mark": "@MARK@", "sleep": 30}
    for key in ("create", "api"):
        gh = gh_ok(**{f"{key}_reply": waiting})
        add(f"sigterm-gh-{key}", "sigterm-gh", gh=gh, kind="signal", signal=("pid", "SIGTERM"))
        add(f"sigint-gh-{key}", "sigint-gh", gh=gh, kind="signal", signal=("pid", "SIGINT"), last="KeyboardInterrupt")
        add(f"sigint-gh-{key}-twice", "sigint-gh", gh=gh, kind="signal", signal=("pid2", "SIGINT"),
            last="KeyboardInterrupt")
        add(f"sigint-gh-{key}-finish", "sigint-gh", kind="signal", signal=("pid", "SIGINT"), last="KeyboardInterrupt",
            gh=gh_ok(**{f"{key}_reply": {"mark": "@MARK@", "until": 60, "sleep": 1.5, "finished": True}}))
        # SIGINT を無視して起動された親は、gh の眠りの後も続けて成功する。信号を送った知らせの後の眠りは、create が 0.5 秒、api が 1 秒。
        # - create は、gh の後の処理が負荷なしで約 0.15 秒あり、混むと約 1 秒に延びる。残りが 1 秒のときは、信号から親が終わるまでが
        #   負荷なしで 1.15 秒、負荷ありで 1.70〜2.23 秒で、旧版と Rust のどちらも区分の境目の 2 秒(waited_class)をまたいだ
        #   (2026-12-27)。境目から離すために縮めた。
        # - api は、後の処理がほぼ無く 2 秒に届かない。縮めると、もう 1 つの境目の 0.24 秒に近づくので変えない。
        remaining = 0.5 if key == "create" else 1
        add(f"sigint-gh-{key}-ignored", "sigint-gh", kind="signal", signal=("pid", "SIGINT"),
            launch={"ignore_sigint": True},
            gh=gh_ok(**{f"{key}_reply": dict(waiting, until=60, sleep=remaining)}))
    # 本文を書く途中(標準入力を読まない gh)の SIGINT。
    add("sigint-gh-unread-body", "sigint-gh", body=inside, prepare=body_data(full), kind="signal",
        signal=("pid", "SIGINT"), last="KeyboardInterrupt", gh=gh_ok(create_reply=dict(waiting, read_stdin=False)))
    for shape, reply in (("default", waiting), ("catching", dict(waiting, catch_sigint=True))):
        add(f"sigint-gh-group-{shape}", "sigint-gh", gh=gh_ok(create_reply=reply), kind="signal",
            signal=("group", "SIGINT"), repeat=20, last="KeyboardInterrupt")

    # sigterm-body: 本文の read の前で自分を止めた所(故障の注入の read:pause)へ SIGTERM を送る。
    for count in (1, 2):
        add(f"sigterm-body-read-{count}", "sigterm-body", fault=f"read:pause:{count}", kind="signal",
            signal=("stop", "SIGTERM"))
    return cases


# ---------------------------------------------------------------- 単位 6 のケース(既存のテストを Rust へ向ける)

EXISTING_TESTS = ROOT / "scripts" / "test_publish_guard.py"
EXISTING_COUNT = 22
# 設定の hook を動かさない git(2.54 より古い)では、この 1 件だけが飛ぶ。
EXISTING_NEEDS_HOOKS = "test_programs_set_in_the_configuration_do_not_run"
# 手元の 1 回は約 12 秒。CI の Mac の遅さの見込み(最大 7.9 倍)でも約 97 秒。
EXISTING_TIMEOUT = 900
# 差し替えた GUARD: 起動の印を 1 バイト足してから、受け取った引数のまま検査入口へ替わる(信号を仲介しない)。
# 旧 Python が起動のときに無視へ変えた SIGPIPE と SIGXFSZ は、替わる前に既定へ戻す(検査入口を直接起動したときと同じ)。
EXISTING_GUARD = r"""import os, signal, sys
mark = os.open(@MARK@, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
os.write(mark, b"x")
os.close(mark)
signal.signal(signal.SIGPIPE, signal.SIG_DFL)
signal.signal(signal.SIGXFSZ, signal.SIG_DFL)
os.execv(@RUST@, [@RUST@, *sys.argv[1:]])
"""
# テストのモジュールを読み込み、GUARD だけを差し替えて流す。テストごとに、起動の印の増えた数を数える。
EXISTING_DRIVER = r"""import json, os, sys, unittest
from pathlib import Path
sys.dont_write_bytecode = True
tests_path, guard, mark, report = map(Path, sys.argv[1:5])
sys.path.insert(0, str(tests_path.parent))
tests = __import__(tests_path.stem)
tests.GUARD = guard
def launches():
    return mark.stat().st_size if mark.exists() else 0
class Result(unittest.TextTestResult):
    inside, used, before = 0, [], 0
    def startTest(self, test):
        self.before = launches()
        super().startTest(test)
    def stopTest(self, test):
        super().stopTest(test)
        count = launches() - self.before
        Result.inside += count
        if count:
            Result.used.append(test.id())
suite = unittest.defaultTestLoader.loadTestsFromModule(tests)
result = unittest.TextTestRunner(stream=sys.stderr, verbosity=1, resultclass=Result).run(suite)
report.write_text(json.dumps({
    "ran": result.testsRun, "failed": [str(test) for test, _ in result.failures + result.errors],
    "skipped": len([1 for test, _ in result.skipped if test.id().split(".")[-1] != sys.argv[5]]),
    "without_hooks": len([1 for test, _ in result.skipped if test.id().split(".")[-1] == sys.argv[5]]), "expected_failures": len(result.expectedFailures),
    "unexpected_successes": len(result.unexpectedSuccesses), "used": Result.used,
    "outside": launches() - Result.inside}))
"""


def check_existing_report(report):
    """既存のテストの結果が合格か(ちょうど EXISTING_COUNT 件が検査入口を起動して通り、skip も余りも無い)。違えば Failure。"""
    problems = []
    if report["failed"]:
        problems.append(f"落ちたテスト {report['failed']}")
    for key, label in (("skipped", "飛ばしたテスト"), ("expected_failures", "失敗を予期したテスト"),
                       ("unexpected_successes", "予期しない成功"), ("outside", "テストの外での GUARD の起動")):
        if report[key]:
            problems.append(f"{label} {report[key]} 件")
    if report["ran"] != EXISTING_COUNT:
        problems.append(f"流したテストが {report['ran']} 件(ちょうど {EXISTING_COUNT} 件が必要)")
    count = EXISTING_COUNT - report.get("without_hooks", 0)
    if len(set(report["used"])) != count or len(report["used"]) != count:
        problems.append(f"差し替えた GUARD を起動したテストが {len(report['used'])} 件(ちょうど {count} 件が必要)")
    if problems:
        raise Failure("既存のテスト: " + "・".join(problems))


def run_existing(ctx, tests=EXISTING_TESTS):
    """群 existing: 既存のテストを、検査入口へ向けて流す。戻り値は無い(旧版を流さないので、文の網羅に数えない)。

    PATH は、比較器の専用の PATH(本物の git・偽の ssh・失敗して記録する偽の gh)に、テストが使う python3・cat・touch だけを
    足したもの。流した後に、偽の ssh・PATH の gh・git-remote-https が 1 度も呼ばれていないことを確かめる。
    """
    folder = Path(tempfile.mkdtemp(prefix="existing-", dir=ctx.temp))
    tools, scratch = folder / "tools", folder / "tmp"
    tools.mkdir()
    scratch.mkdir()
    (tools / "python3").write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} "$@"\n')
    (tools / "python3").chmod(0o755)
    for name in ("cat", "touch", "env", "grep"):
        found = shutil.which(name)
        if found is None:
            raise Failure(f"既存のテストに要る {name} が無い")
        (tools / name).symlink_to(found)
    guard, mark, report = folder / "publish-guard.py", folder / "launches", folder / "report.json"
    guard.write_text(EXISTING_GUARD.replace("@MARK@", repr(str(mark))).replace("@RUST@", repr(ctx.binary)))
    ctx.fakes.clear()
    env = dict(ctx.base_env, PATH=f"{ctx.base_env['PATH']}:{tools}", TMPDIR=str(scratch), PYTHONDONTWRITEBYTECODE="1")
    done = run_command([sys.executable, "-B", "-c", EXISTING_DRIVER, str(tests), str(guard), str(mark), str(report),
                        EXISTING_NEEDS_HOOKS],
                       cwd=str(folder), env=env, timeout=EXISTING_TIMEOUT)
    ending = f"終了 {done.returncode}・標準エラーの終わり {done.stderr[-2000:].decode(errors='replace')!r}"
    if done.timed_out:
        raise Failure(f"既存のテストが {EXISTING_TIMEOUT} 秒の上限に当たった({ending})")
    if done.returncode != 0 or not report.exists():
        raise Failure(f"既存のテストを流し終えられない({ending})")
    try:
        found = json.loads(report.read_text())
        version = git(ctx, "version").decode().split()[2].split(".")
        if found["without_hooks"] and (int(version[0]), int(version[1])) >= (2, 54):
            raise Failure("既存のテスト: 設定の hook を動かす git なのに、その hook のテストが飛んだ")
        check_existing_report(found)
    except Failure as error:
        raise Failure(f"{error}({ending})") from None
    if ctx.fakes.read():
        raise Failure("既存のテストが、偽の ssh・PATH の gh・git-remote-https のどれかを呼んだ")
    shutil.rmtree(folder)


def unit6_cases():
    """単位 6 の群(existing)。22 件のテストを 1 件のケースで流す(--jobs で分けても、1 つの子がまとめて流す)。"""
    return [Case("existing-test-publish-guard", "existing", 6, [], kind="existing")]


def all_cases():
    cases = unit1_cases() + unit2_cases() + unit3_cases() + unit4_cases() + unit5_cases() + unit6_cases()
    names = [case.name for case in cases]
    if len(names) != len(set(names)):
        raise Failure("ケースの名前が重複している")
    for case in cases:
        if case.group not in GROUP_UNIT:
            raise Failure(f"{case.name}: 未知の群 {case.group}")
        if case.path in FAKE_GIT_PATHS and not case.git_calls:
            raise Failure(f"{case.name}: 偽の git を使うケースは、期待する git の呼出し(git_calls)を持つ")
        if needs_sent(case) and case.sent is None:
            raise Failure(f"{case.name}: 単位 4 から後のケースは、送ったか(sent)を持つ")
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
    replies = [*(case.state or {}).values(), *(case.gh or {}).values()]
    catching = any(isinstance(reply, dict) and reply.get("catch_sigint") for reply in replies)
    fixed, marks = [], 0
    for index, call in enumerate(calls):
        if {key: value for key, value in call.items() if key != "pid"} != RACY_MARK:
            fixed.append(call)
            continue
        # 偽の gh は、呼出しの記録と印の間に、読んだ標準入力の記録(act=stdin)を書く。
        before = calls[index - 1] if index else {}
        if index >= 2 and before.get("act") == "stdin" and before.get("pid") == call.get("pid"):
            before = calls[index - 2]
        if (not catching or "pid" not in call or "args" not in before or before.get("name") not in ("git", "gh")
                or before.get("pid") != call["pid"]):
            raise Failure(f"{case.name}/{side}: SIGINT の印(act=sigint)が、捕まえる偽の道具の呼出しの直後に無い"
                          f"(旧版で起こりうる形の範囲の外。{index} 件目)")
        marks += 1
    if marks > 1:
        raise Failure(f"{case.name}/{side}: SIGINT の印(act=sigint)が {marks} 回ある(旧版で起こりうる形は 0 回か 1 回)")
    return fixed, marks == 1


# 測り直しの上限(ケースと側ごと。#597。2026-12-28 の管理担当の決定)。SIGINT を 2 回送る 5 件だけに当てる(1 回だけ送る件と、
# 確かめの子だけへ 2 回送る sigint-child-to-child-twice には当てない)。
# - 2 回目の SIGINT は、機械の速さによって、旧版の Python の終了の処理か、標準エラーを書く途中に届く。その回は標準エラーの形
#   だけが変わるので、標準エラーのほかを今までどおり確かめた上で、比べずに測り直す(形は stderr_form)。
# - 20 回流す件は両方の側で 5 回まで。1 回だけ流す件は、旧版で 1 回まで。Rust を 1 回の件で測り直すと、2 回に 1 回切れる
#   不具合でも多くが合格するので、測り直さない。
# - 上限を上げるときは、先に管理担当に聞く。
RERUN_LIMITS = {"sigint-child-group2": {"old": 5, "rust": 5},
                **{name: {"old": 1, "rust": 0} for name in (
                    "sigint-git-rev-parse-twice", "sigint-git-cat-file-twice", "sigint-gh-create-twice",
                    "sigint-gh-api-twice")}}
SIDE_LABELS = {"old": "旧版", "rust": "Rust"}
# 2 回目の SIGINT の後の標準エラーの形と、比べずに測り直してよい形(側ごと)。
FORM_SHUTDOWN, FORM_CUT, FORM_NORMAL, FORM_OTHER = "終了の処理", "途中で切れた", "ふつう", "そのほか"
RERUN_FORMS = {"old": (FORM_SHUTDOWN, FORM_CUT), "rust": (FORM_CUT,)}
TRACEBACK_START = b"Traceback (most recent call last):\n"
IGNORED_START = b"Exception ignored in:"


def normal_form(data):
    """「ふつう」の形か(呼出履歴で始まり、KeyboardInterrupt の行で終わり、終了の処理の文が無い)。"""
    return (data.startswith(TRACEBACK_START) and data.endswith(b"\nKeyboardInterrupt\n")
            and IGNORED_START not in data)


def before_shutdown(data, threading_paths):
    """標準エラーの後ろが、旧版の終了の処理の文(threading.py の段だけの呼出履歴)なら、その前の部分(違えば None)。
    threading_paths は、本家の標準ライブラリの threading.py のパス。"""
    at = data.find(IGNORED_START)
    modules = b"|".join(re.escape(repr(path).encode()) for path in threading_paths)
    files = b"|".join(re.escape(path.encode()) for path in threading_paths)
    ignored = (rb"Exception ignored in: <module 'threading' from (?:" + modules + rb")>\n" + re.escape(TRACEBACK_START)
               + rb'(?:  File "(?:' + files + rb')", line \d+, in [^\n]+\n    \S[^\n]*\n)+KeyboardInterrupt: \n')
    return data[:at] if at >= 0 and re.fullmatch(ignored, data[at:]) else None


def cut_base(normals):
    """「途中で切れた」を照らす全文: 「ふつう」の回で一番多く出た物(同数なら長い方、それも同じなら先に出た方。1 つも無ければ
    None)。どれか 1 つでよいとすると、途中の文字が抜けた回の一部分まで認めてしまう。"""
    counts = Counter(normals)
    return max(counts, key=lambda text: (counts[text], len(text)), default=None)


def stderr_form(data, normals, threading_paths):
    """整える前の標準エラーの形。上から順に見て、最初に当たった形にする(入出力をしない)。

    normals は、同じケース・同じ側の「ふつう」の回の標準エラー(data 自身が入っていてもよい)。
    - 終了の処理: 前の部分が「ふつう」の回のどれかの全文と同じで、後ろが終了の処理の文だけ。
    - 途中で切れた: 最後の改行を 1 つ除くと、「ふつう」の回で一番多い全文(cut_base)の先頭からの一部分(全文より短い。
      1 文字も無い物を含む)。
      書く途中の SIGINT の後に、処理系が改行を 1 つ書いて終わる形。改行の無い一部分・空・全文の後の余分な改行は当たらない。
      「ふつう」より先に見る: 呼出履歴が 2 つ続く出力が、1 つ目の KeyboardInterrupt の後で切れると、「ふつう」の条件も満たす。
    """
    head = before_shutdown(data, threading_paths)
    if head is not None and head in normals:
        return FORM_SHUTDOWN
    base = cut_base(normals)
    if (base is not None and data.endswith(b"\n") and data != base and len(data) <= len(base)
            and base.startswith(data[:-1])):
        return FORM_CUT
    return FORM_NORMAL if normal_form(data) else FORM_OTHER


def rerun_notes(case, held):
    """測り直した回数(0 回でも出す)と、比べなかった回の標準エラーの全文の行。上限を超えた回は、測り直していないので数えない。"""
    limits = RERUN_LIMITS[case.name]
    counts = "・".join(f"{SIDE_LABELS[side]} {min(len(held[side]), limits[side])} 回(上限 {limits[side]} 回)" for side in held)
    return [f"{case.name}: 測り直した回数 {counts}",
            *(f"{case.name}: 測り直しの候補 {index} 回目: {whole_stderr(SIDE_LABELS[side], result.stderr)}"
              for side in held for index, result in enumerate(held[side], 1))]


@contextlib.contextmanager
def rerun_report(ctx, case):
    """測り直すケースの、比べなかった回の入れ物(側ごと。ほかのケースは None)を渡す。測り直した回数と標準エラーの全文を、
    合格なら記録の行に、不合格なら理由によらず不合格の文に入れる(不合格の回の記録の行は、親まで届かない)。"""
    if case.name not in RERUN_LIMITS:
        yield None
        return
    held = {"old": [], "rust": []}
    try:
        yield held
    except (Failure, Stopped) as error:
        raise type(error)("\n".join([str(error), *rerun_notes(case, held)])) from error
    except Exception as error:
        raise Failure("\n".join([f"{case.name}: {error!r}", *rerun_notes(case, held)])) from error
    ctx.notes += rerun_notes(case, held)


def hold(case, side, held, results):
    """比べない回を加える。上限を超えれば(もう 1 回の測り直しが要れば)不合格。"""
    held[side] += results
    limit = RERUN_LIMITS[case.name][side]
    if len(held[side]) > limit:
        raise Failure(f"{case.name}/{SIDE_LABELS[side]}: 標準エラーが「ふつう」の形でない回が {len(held[side])} 回ある"
                      f"(測り直しの上限 {limit} 回)")


def check_interrupted(ctx, case, argv, result, side):
    """標準エラーの形を見る前の確かめ: SIGINT で終わり、標準出力が空で、check_side を満たす。違えば測り直さず不合格。"""
    try:
        if result.code != -signal.SIGINT:
            raise Failure(f"{case.name}/{side}: SIGINT による終わりでない(終了値 {result.code})")
        if result.stdout:
            raise Failure(f"{case.name}/{side}: 標準出力が空でない: {result.stdout!r}")
        check_side(ctx, case, argv, result, side)
    except Failure as error:
        raise Failure(f"{error}・{whole_stderr(SIDE_LABELS[side], result.stderr)}") from None


def collect_normal_runs(ctx, case, side, env, argv, checked, held):
    """「ふつう」の形の回が repeat 回そろうまで流す。戻り値はその回(整える前)。ほかの形の回は held[side] へ加える。

    「終了の処理」と「途中で切れた」は「ふつう」の回と照らして決めるので、そろった後に全部の回を見分け直す。
    """
    paths = [os.path.join(directory, "threading.py") for directory in ctx.python.dirs]
    normals = []
    while len(normals) < case.repeat:
        while len(normals) < case.repeat:
            result = execute_signal(ctx, case, side, env, argv, checked)
            check_interrupted(ctx, case, argv, result, side)
            if normal_form(result.stderr):
                normals.append(result)
                continue
            if FORM_SHUTDOWN not in RERUN_FORMS[side] and before_shutdown(result.stderr, paths) is not None:
                raise Failure(f"{case.name}/{side}: 標準エラーが「{FORM_SHUTDOWN}」の形"
                              f"({whole_stderr(SIDE_LABELS[side], result.stderr)})")
            hold(case, side, held, [result])
        texts = [result.stderr for result in normals]
        cut = [stderr_form(text, texts, paths) == FORM_CUT for text in texts]
        hold(case, side, held, [result for result, short in zip(normals, cut) if short])
        normals = [result for result, short in zip(normals, cut) if not short]
    texts = [result.stderr for result in normals]
    for result in held[side]:
        form = stderr_form(result.stderr, texts, paths)
        if form not in RERUN_FORMS[side]:
            raise Failure(f"{case.name}/{side}: 標準エラーが、測り直してよい形でない(「{form}」。"
                          f"{whole_stderr(SIDE_LABELS[side], result.stderr)})")
    return normals


def compare_held(ctx, case, runs, held):
    """比べなかった回も、標準エラーのほかは「ふつう」の旧版の 1 つ目の回と全部が一致し、残る子の形が「ふつう」の旧版の回の
    範囲に収まること(比べなかった回の残り方では、範囲を広げない)。"""
    first = runs["old"][0]
    left = {tuple(result.residue) for result in runs["old"]}
    for side, results in held.items():
        for index, result in enumerate(results, 1):
            where = f"{case.name}: 測り直した{SIDE_LABELS[side]}の {index} 回目"
            if case.repeat > 1:
                result = replace(result, calls=split_racy(case, side, result.calls)[0])
            try:
                compare(case, replace(first, stderr=result.stderr, residue=result.residue), result, ctx.notes)
            except Failure as error:
                raise Failure(f"{where}が、標準エラーのほかでも「ふつう」の旧版の回と違う"
                              f"(下の「Rust」は、この回の値): {error}") from None
            if tuple(result.residue) not in left:
                raise Failure(f"{where}の残り方 {result.residue} が、「ふつう」の旧版の残り方 {sorted(left)} の範囲に無い")


def run_signal_case(ctx, case, env, argv, checked, held=None):
    """信号を送るケース。held(rerun_report が渡す入れ物)があるケースは、標準エラーの形が「ふつう」の回だけを比べ、ほかの形の
    回は上限まで測り直す。"""
    if held is None and case.repeat == 1:
        tries = [0]
        runs = dict(zip(("old", "rust"), ([result] for result in measure_pair(ctx, case, env, argv, checked, tries))))
        return compare_signal_runs(ctx, case, env, argv, checked, runs, tries)
    if held is None:
        runs = {"old": [], "rust": []}
        for side in ("old", "rust"):
            for _ in range(case.repeat):
                runs[side].append(normalized(ctx, case, side, execute_signal(ctx, case, side, env, argv, checked)))
        for side in ("old", "rust"):
            for result in runs[side]:
                check_side(ctx, case, argv, result, side)
        return compare_signal_runs(ctx, case, env, argv, checked, runs)
    runs = {side: collect_normal_runs(ctx, case, side, env, argv, checked, held) for side in ("old", "rust")}
    runs = {side: [normalized(ctx, case, side, result) for result in runs[side]] for side in runs}
    first = compare_signal_runs(ctx, case, env, argv, checked, runs)
    compare_held(ctx, case, runs, held)
    return first


def compare_signal_runs(ctx, case, env, argv, checked, runs, tries=None):
    """信号を送るケースの比べ方。群全体へ送る件(順序を決めない)は、各 repeat 回流し、終了値と標準エラーの最初と最後の行と
    標準出力と、競り合いの印を除いた呼出しの記録が全部の回で一致すること・Rust の残り方が旧版の残り方の範囲に
    収まること・印の形が旧版で起こりうる範囲(印あり・印なし)に収まることを比べ、残った回と印のあった回を記録する
    (06:58)。親だけへ送る件と SIGTERM は 1 回流し、呼出しの記録を含めて完全に一致を求める。"""
    first = runs["old"][0]
    tries = tries or [1]
    verify_unit(ctx, case, env, argv, first, checked)
    if case.repeat == 1:
        compare(case, first, runs["rust"][0], ctx.notes)
        if case.signal == ("pid", "SIGINT"):
            # 親だけへの 1 回の SIGINT: 旧版は子を最大 0.25 秒待ってから SIGKILL を送る。待つ時間のゆるい区分を比べる。
            def again():
                pair = measure_pair(ctx, case, env, argv, checked, tries)
                compare(case, first, pair[0], ctx.notes)
                compare(case, *pair, ctx.notes)
                return pair
            compare_waited(ctx, case, first, runs["rust"][0], again, tries)
        return first
    if case.signal[0] not in ("group", "group2"):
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
    counts = {side: sum(1 for result in runs[side] if has_residue(result.residue)) for side in runs}
    ctx.notes.append(f"{case.name}: 残った回 旧版 {counts['old']}/{case.repeat}・Rust {counts['rust']}/{case.repeat}"
                     " (順序を決めない SIGINT。06:58 の決定)")
    if not rust_left <= old_left:
        raise Failure(f"{case.name}: Rust の残り方 {sorted(rust_left)} が、旧版の残り方 {sorted(old_left)} の範囲に無い")
    return first


def run_case(ctx, case):
    """1 件の比較。戻り値は旧版の結果(固定期待のケースと既存のテストは None)。"""
    with rerun_report(ctx, case) as held:
        return compare_case(ctx, case, held)


def compare_case(ctx, case, held):
    """run_case の中身。held は、測り直すケースの、比べなかった回の入れ物(ほかのケースは None)。"""
    if case.kind == "existing":
        return run_existing(ctx)
    env = case_env(ctx, case)
    marks = case_marks(ctx, case)
    argv = [resolve(ctx, arg, marks) for arg in case.argv]
    for key in case.rust_env:
        if key != "R4N_TEST_LIMITS":
            raise Failure(f"{case.name}: 比較器が Rust にだけ足してよいのは R4N_TEST_LIMITS だけ: {key}")
    prepare_world(ctx, case)
    checked = safety(ctx, case, env, argv)
    padding = {"e2big": e2big_padding, "e2big-gh": e2big_gh_padding}.get(case.kind)
    if padding is not None:
        # 大きさを探す実行も旧版を起動するので、安全の確かめの後に行う。探した後は状態を戻し、大きさの変数を足した
        # 最後の環境で確かめ直す(偽の道具の記録は、各実行の前に launch_parts が消す)。
        env = dict(env, **padding(ctx, case, env, argv, checked))
        prepare_world(ctx, case)
        checked = safety(ctx, case, env, argv)
    if case.kind == "fixed":
        rust = execute(ctx, case, "rust", env, argv, checked)
        expected_fixed(case, rust)
        check_side(ctx, case, argv, rust, "rust")
        return None
    if case.kind == "signal":
        return run_signal_case(ctx, case, env, argv, checked, held)
    if case.group == "layout":
        return run_layout_case(ctx, case, env, argv, checked)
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
    check_side(ctx, case, argv, old, "old")
    verify_unit(ctx, case, env, argv, old, checked)
    rust = normalized(ctx, case, "rust", execute(ctx, case, "rust", env, argv, checked))
    check_side(ctx, case, argv, rust, "rust")
    require_recorded_state(case, old)
    require_recorded_state(case, rust)
    compare(case, old, rust, ctx.notes)
    return old


def recorded_state_ok(state):
    """記録係の記録の state に、信号の扱い(空でない)・mask(並び)・fd(空でない)があるか。"""
    state = state or {}
    return bool(state.get("signals")) and isinstance(state.get("mask"), list) and bool(state.get("fds"))


def run_layout_case(ctx, case, env, argv, checked):
    """群 layout の個別期待: 兄弟のスクリプトが無い・壊れた配置の旧版は layout_last の文で止まり、Rust は兄弟が
    そろった旧版と全部が一致する(23:19 の決定と D5)。戻り値は壊れた配置の旧版の結果(旧版の文の網羅に数える)。"""
    if case.layout not in LAYOUTS or case.layout_last != LAYOUTS[case.layout]:
        raise Failure(f"{case.name}: 配置と、その配置の旧版の最後の行が合わない")
    old = normalized(ctx, case, "old", execute(ctx, case, "old", env, argv, checked))
    check_side(ctx, case, argv, old, "old")
    verify_unit(ctx, case, env, argv, old, checked)
    rust = normalized(ctx, case, "rust", execute(ctx, case, "rust", env, argv, checked))
    check_side(ctx, case, argv, rust, "rust")
    require_recorded_state(case, old)
    require_recorded_state(case, rust)
    compare(case, old, rust, ctx.notes)
    broken_case = replace(case, legacy_layout=case.layout)
    broken = normalized(ctx, broken_case, "old", execute(ctx, broken_case, "old", env, argv, checked))
    if broken.code != 1 or last_line(broken.stderr) != case.layout_last or broken.stdout:
        raise Failure(f"{case.name}: 配置 {case.layout} の旧版が {case.layout_last!r} と終了 1 で止まらない"
                      f"(終了 {broken.code}・最後の行 {last_line(broken.stderr)!r})")
    if broken.state != initial_state(ctx):
        raise Failure(f"{case.name}: 配置 {case.layout} の旧版が送り先か設定を変えた")
    return broken


def require_recorded_state(case, result):
    """偽の道具の呼出しは、記録係が信号の扱い・mask・fd を記録していること(空どうしで一致させない)。"""
    for call in result.calls:
        if "args" not in call:
            continue
        if not recorded_state_ok(call.get("state")):
            raise Failure(f"{case.name}: 偽の道具の呼出しの記録に、信号の扱い・mask・fd が無い: {call.get('state')}")


E2BIG_LIMIT = 8 << 20
# git だけが起動できない範囲の幅の下限(バイト)。真ん中から端まで(幅の半分の 75)が、__CF_USER_TEXT_ENCODING の分
# (値を入れて約 50)より大きくなるように決めた。
E2BIG_WIDTH = 150
# 境目の大きさでは、同じ大きさでも結果がたまに変わる(Linux で 30 回に 1 回)。境目をもう一度試さず、この分だけ内側を使う。
E2BIG_EDGE = 16


def e2big_padding(ctx, case, env, argv, checked):
    """引数と環境が大きすぎる(E2BIG)ケースの、大きさを合わせる変数(BIG_ENV_<n>)。

    旧版の Python と Rust の検査入口は起動でき、その直接の子(git)だけが `E2BIG` で起動できない大きさを、旧版を流して
    二分探索で決める(子へは os.environ に 2 つの変数を足し、argv も長いので、親より子の方が大きい)。
    端の値は使わず、そうなる範囲の真ん中を選ぶ。旧版と Rust の起動の大きさは少し違うためである(argv の旧スクリプトの
    パスと実行物のパス。Mac では、旧版の子にだけ付く __CF_USER_TEXT_ENCODING〈02:41 の決定〉)。
    """
    probe = replace(case, kind="compare")

    def outcome(total):
        try:
            result = execute(ctx, probe, "old", dict(env, **big_env(total)), argv, checked)
        except OSError:
            return "start"
        lines = result.stderr.decode("utf-8", "replace").rstrip("\n").split("\n")
        return "child" if lines[-1] == case.last else "ok"

    low, high = 0, E2BIG_LIMIT
    if outcome(high) != "start":
        raise Failure(f"{case.name}: {E2BIG_LIMIT} バイトでも旧版が起動できる(E2BIG を作れない)")
    while high - low > 1:
        middle = (low + high) // 2
        if outcome(middle) == "ok":
            low = middle
        else:
            high = middle
    first = high + E2BIG_EDGE
    if outcome(first) != "child":
        raise Failure(f"{case.name}: 旧版が起動でき、git だけが E2BIG になる大きさが無い")
    low, high = first, E2BIG_LIMIT
    while high - low > 1:
        middle = (low + high) // 2
        low, high = (low, middle) if outcome(middle) == "start" else (middle, high)
    if low - first < E2BIG_WIDTH:
        raise Failure(f"{case.name}: git だけが E2BIG になる範囲が {low - first} バイトで狭すぎる({E2BIG_WIDTH} 以上が要る)")
    return big_env((first + low) // 2)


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


# Mac で流せないケースの、ただ 1 つの理由と条件: 標準出力か標準エラーの行き先が /dev/full(Mac に無い)。書けない出力の
# 確かめは、読み手を閉じた pipe(broken)のケースが Mac にも残る。ほかの未実施は無い。
SKIP_DEVFULL = "/dev/full が無い"


def split_unavailable(cases):
    """流すケースと、未実施にするケースに分ける。Linux では外さず、/dev/full が無ければ不合格にする。"""
    full = [case for case in cases if "devfull" in (case.stdout, case.stderr)]
    if MAC:
        return [case for case in cases if case not in full], full
    if full and not os.path.exists("/dev/full"):
        raise Failure(f"/dev/full が無い(要るケース {len(full)} 件)")
    return cases, []


def report_unavailable(skipped):
    """未実施のケースの名前と理由を出す(合格の件数に数えない)。"""
    for case in skipped:
        print(f"未実施: {case.name}(群 {case.group}): {SKIP_DEVFULL}")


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


@dataclass
class CaseRun:
    """流し終えたケース 1 件の結果(群の件数と時間・旧版の文の網羅・記録の行に使う)。"""
    name: str
    seconds: float
    # 旧版の標準エラー(固定期待のケースは None)。
    stderr: bytes | None
    notes: list


# 1 つの比較器が控える失敗の数。これより多ければ、共通の原因と見て残りを流さない(時間切れが続くと、ジョブの上限に当たるため)。
FAILURES_KEPT = 20


def run_cases(ctx, cases, done, failures=None):
    """ケースを順に流し、終わったものを done へ足す(途中で落ちても、そこまでの結果が残る)。落ちたケースは控えて残りを流し、最後に
    まとめて不合格にする。落ちたケースは done へ足さないので、件数の照らしでも不合格になる。failures を渡すと、そこへ控える
    (途中で止められても、呼ぶ側に理由が残る)。"""
    failures = [] if failures is None else failures
    for case in cases:
        begin, noted = time.monotonic(), len(ctx.notes)
        try:
            old = run_case(ctx, case)
        except Failure as error:
            failures.append(str(error))
            if len(failures) == FAILURES_KEPT:
                failures.append(f"失敗が {FAILURES_KEPT} 件になったので、残りを流さない")
                break
            continue
        done.append(CaseRun(case.name, time.monotonic() - begin, None if old is None else old.stderr,
                            ctx.notes[noted:]))
    if failures:
        raise Failure("\n".join(failures))


def finished_reruns(runs):
    """流し終えたケースの、測り直した回数と標準エラーの全文の行(別のケースが不合格になった回でも出すため)。"""
    return [line for run in runs for line in run.notes
            if line.startswith(f"{run.name}: 測り直し")]


def run_here(ctx, cases):
    """ケースを分けずに流す(--jobs 1)。途中で落ちたら、流し終えたケースの測り直しの記録を出してから止まる。"""
    runs = []
    try:
        run_cases(ctx, cases, runs)
    except BaseException:
        for line in finished_reruns(runs):
            print(f"記録: {line}")
        raise
    return runs


def report(cases, runs, notes, through, only):
    """群ごとの件数と時間・記録の行を出し、0 件の群と旧版の文の網羅を確かめる。戻り値は流した件数。"""
    groups = {case.name: case.group for case in cases}
    counts, seconds, stderrs, notes = {}, {}, [], list(notes)
    for run in runs:
        group = groups[run.name]
        seconds[group] = seconds.get(group, 0.0) + run.seconds
        counts[group] = counts.get(group, 0) + 1
        notes += run.notes
        if run.stderr is not None:
            # 旧版の文の網羅は、旧版を流したケースの旧版の標準エラーだけで数える(固定期待のケースを数えない)。
            stderrs.append(run.stderr)
    for group in sorted(counts, key=lambda name: (GROUP_UNIT[name], name)):
        # 群 existing のケースは、ちょうど EXISTING_COUNT 件のテストが通ったときだけ、流し終えた件に入る。
        detail = f"(既存のテスト {EXISTING_COUNT} 件)" if group == "existing" else ""
        print(f"群 {group}(単位 {GROUP_UNIT[group]}): {counts[group]} 件{detail}・{seconds[group]:.1f} 秒")
    for line in notes:
        print(f"記録: {line}")
    print(f"記録: {len(notes)} 件(決定で差を認めた件と、順序を決めない件の残った回数と印のあった回数と、測り直した回数)")
    if only is None:
        check_groups(counts, through)
        check_coverage(stderrs, through)
    total = sum(counts.values())
    if total == 0:
        raise Failure("流したケースが 0 件")
    return total


# ---------------------------------------------------------------- 並べて流す(--jobs)

class Stopped(BaseException):
    """止める信号・親の終わり・時間の上限で、流すのを止める(片付けの後に不合格にする)。"""


class StopGuard:
    """SIGINT・SIGTERM・SIGHUP を、最初の 1 回だけ Stopped に変える。片付けを途中で止めないよう、2 回目と close の後は
    何もしない。無視されている信号は、無視のままにする。"""

    def __init__(self):
        self.reason = None
        self.closed = False
        self.saved = {}

    def __enter__(self):
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            if signal.getsignal(number) is not signal.SIG_IGN:
                self.saved[number] = signal.signal(number, self.handle)
        return self

    def handle(self, number, _frame):
        if not self.closed:
            self.closed = True
            raise Stopped(self.reason or signal.Signals(number).name)

    def close(self):
        self.closed = True

    def __exit__(self, *_):
        self.closed = True
        for number, handler in self.saved.items():
            signal.signal(number, handler)


# 1 回の起動(旧版か Rust)のおおよその秒(単位 3 までは 2026-11-28、単位 4 は 2026-12-25 の実測。sigint-* は、その後に足した
# SIGNAL_DELAY の 0.5 秒を加えた値)。ケースを子へ配る偏りを減らすためと、子の比較器の時間の上限(WORKER_FACTOR を掛ける)の
# 計算に使う。旧版と Rust の比較の判定には使わない。
RUN_SECONDS = {"sigint-git": 0.8, "sigint-child": 13.2, "sigterm-child": 15.2, "timeout-child": 15.6,
               "timeout-real-child": 28.9, "timeout-real-git": 30.0, "timeout-git": 2.1, "origin": 1.2, "digest": 1.2, "pushurl": 1.3,
               "layout": 1.4, "push": 2.3, "remote": 2.3, "tracking": 2.4, "pushonly": 3.2, "body": 1.4, "pr": 1.4,
               "url": 1.4, "json": 1.4, "timeout-gh": 3.0, "timeout-real-gh": 31.0, "sigint-gh": 2.1, "sigterm-gh": 1.6,
               "sigterm-body": 1.6, "existing": 6.2}


def case_weight(case):
    """ケースの時間の見積もり(秒)。両側を repeat 回ずつ流す。"""
    return 2 * case.repeat * RUN_SECONDS.get(case.group, 0.3)


def assign(cases, jobs):
    """重い件から順に、その時点でいちばん軽い子へ配る。ケースの無い子は作らない。"""
    parts = [[] for _ in range(min(jobs, len(cases)))]
    loads = [0.0] * len(parts)
    for case in sorted(cases, key=case_weight, reverse=True):
        index = loads.index(min(loads))
        parts[index].append(case)
        loads[index] += case_weight(case)
    return parts


# 子の比較器の時間の上限(秒)。見積もりの WORKER_FACTOR 倍に、準備の分を足す。全件では `--jobs 3` で約 73 分、
# `--jobs 4` で約 58 分。CI の Mac の実測(自己検査を除いて約 28〜29 分。2026-12-26。native/ci/README.md の R4N の節)の約 2.0〜2.6 倍で、
# 比較の上限(build.py の R4N_TIMEOUT)より先に当たる。子は上限で自分から止まって片付け、親は、その余裕(WORKER_GRACE)の後に
# run_command の時間切れで止める。
WORKER_BASE = 900
WORKER_FACTOR = 2
WORKER_GRACE = 120


def worker_limit(part):
    """子の比較器 1 つの時間の上限(秒)。"""
    return WORKER_BASE + WORKER_FACTOR * sum(case_weight(case) for case in part)


def run_jobs(root, cases, jobs, command):
    """cases を jobs 個の子の比較器(command に `--worker <指定のファイル>` を足したもの)で流し、cases の順にまとめる。

    子の一時フォルダは root の下の w<番号>。親が止まるときは root/stop を作り、子が自分で片付けて終わるのを待つ。
    親が片付けられずに終わったときは、子が親の pid の変化で気付いて止まり、最後の子が root を消す。
    """
    parts = assign(cases, jobs)
    stop = root / "stop"

    def one(index, part):
        limit = worker_limit(part)
        spec = root / f"job-{index}.json"
        result = root / f"result-{index}.json"
        spec.write_text(json.dumps({"root": str(root), "temp": str(root / f"w{index}"), "stop": str(stop),
                                    "result": str(result), "parent": os.getpid(), "limit": limit,
                                    "cases": [case.name for case in part]}))
        return run_command([*command, "--worker", str(spec)], cwd=str(root), timeout=limit + WORKER_GRACE), result

    try:
        with ThreadPoolExecutor(max_workers=max(1, len(parts))) as pool:
            try:
                futures = [pool.submit(one, index, part) for index, part in enumerate(parts)]
                outcomes = [future.result() for future in futures]
            except BaseException:
                stop.touch()
                raise
    finally:
        # 自分で片付けられずに終わった子(SIGKILL など)の、偽の道具と孫と一時フォルダ。
        for temp in sorted(root.glob("w*")):
            clean_worker(temp)
    return merge_jobs(cases, parts, outcomes)


def read_worker_result(path):
    """子の比較器の結果のファイル。戻り値は (流した件の並び, 不合格の理由か None)。形が違えば例外。"""
    data = json.loads(path.read_text())
    failure = data["failure"]
    if failure is not None and not isinstance(failure, str):
        raise ValueError("failure が文字列でも null でもない")
    runs = []
    for row in data["runs"]:
        stderr, notes = row["stderr"], row["notes"]
        if not isinstance(row["name"], str) or not isinstance(notes, list):
            raise ValueError("件の形が違う")
        runs.append(CaseRun(row["name"], float(row["seconds"]), None if stderr is None else bytes.fromhex(stderr), notes))
    return runs, failure


def merge_jobs(cases, parts, outcomes):
    """子の結果を 1 つにまとめる。子の失敗・異常終了・時間切れ・読めない結果と、件の欠け・重なり・余りは不合格。"""
    problems, merged = [], []
    for index, (part, (done, path)) in enumerate(zip(parts, outcomes, strict=True)):
        ending = (f"終了 {done.returncode}{'・時間切れ' if done.timed_out else ''}・"
                  f"標準エラーの終わり {done.stderr[-600:].decode(errors='replace')!r}")
        try:
            runs, failure = read_worker_result(path)
        except (OSError, ValueError, KeyError, TypeError) as error:
            problems.append(f"子の比較器 {index}: 結果を読めない({error!r}・{ending})")
            continue
        merged += runs
        if failure is not None:
            problems.append(f"子の比較器 {index}: {failure}")
        elif done.returncode != 0 or done.timed_out:
            problems.append(f"子の比較器 {index}: 異常終了({ending})")
        elif Counter(run.name for run in runs) != Counter(case.name for case in part):
            problems.append(f"子の比較器 {index}: 渡したケースと、流したケースが違う")
    wanted, found = Counter(case.name for case in cases), Counter(run.name for run in merged)
    for label, names in (("流れていないケース", wanted - found), ("余分に流れたケース", found - wanted)):
        if names:
            shown = sorted(names)[:5]
            problems.append(f"{label}が {sum(names.values())} 件: {shown}{' など' if len(names) > 5 else ''}")
    if problems:
        raise Failure("\n".join(problems + [f"記録: {line}" for line in finished_reruns(merged)]))
    order = {case.name: index for index, case in enumerate(cases)}
    return sorted(merged, key=lambda run: order[run.name])


def watch_parent(spec, guard, done):
    """親の終わり・親が止める印・時間の上限を見て、主スレッドへ SIGTERM を送る(StopGuard が Stopped にする)。"""
    deadline = time.monotonic() + spec["limit"]
    while not done.wait(0.2):
        if os.getppid() != spec["parent"]:
            guard.reason = "親の比較器が先に終わった"
        elif os.path.exists(spec["stop"]):
            guard.reason = "親の比較器が止めた"
        elif time.monotonic() > deadline:
            guard.reason = f"時間の上限({spec['limit']:.0f} 秒)に当たった"
        else:
            continue
        signal.pthread_kill(threading.main_thread().ident, signal.SIGTERM)
        return


def clean_worker(temp):
    """途中で止まったときに残る偽の道具と孫を片付けてから、子の一時フォルダを消す。戻り値は不合格の理由か None。"""
    left = support_proc.cleanup(temp, records=sorted((temp / "procs").glob("*.json")))
    shutil.rmtree(temp, ignore_errors=True)
    if left:
        return f"偽の道具と孫を片付けられない: {left}"
    return f"一時フォルダを消せない: {temp}" if temp.exists() else None


def run_worker(spec_path, binary, old_python):
    """子の比較器: 指定のファイルのケースを、自分の一時フォルダ・代役・bare で流し、結果をファイルに書く。"""
    spec = json.loads(Path(spec_path).read_text())
    root, temp = Path(spec["root"]), Path(spec["temp"])
    runs, kept, failure, finished = [], [], None, threading.Event()
    with StopGuard() as guard:
        watcher = threading.Thread(target=watch_parent, args=(spec, guard, finished), daemon=True)
        try:
            watcher.start()
            temp.mkdir(mode=0o700)
            known = {case.name: case for case in all_cases()}
            unknown = sorted(set(spec["cases"]) - set(known))
            if unknown:
                raise Failure(f"知らないケース: {unknown}")
            run_cases(build_context(temp, binary, old_python), [known[name] for name in spec["cases"]], runs, kept)
        except Failure as error:
            failure = str(error)
        except Stopped as error:
            failure = "\n".join([*kept, f"止められた: {error}"])
        except Exception:
            # 決めた形でない例外でも、流し終えたケースの記録を親へ渡す(不合格には変わらない)。
            failure = "\n".join([*kept, f"例外で止まった: {traceback.format_exc()}"])
        finally:
            guard.close()
            finished.set()
            left = clean_worker(temp)
        failure = failure or left
        if os.getppid() != spec["parent"]:
            # 親が片付けられずに終わった: 最後の子が、親の一時フォルダを消す。
            if not any(root.glob("w*")):
                shutil.rmtree(root, ignore_errors=True)
            return 1
        rows = [{"name": run.name, "seconds": run.seconds, "stderr": None if run.stderr is None else run.stderr.hex(),
                 "notes": run.notes} for run in runs]
        part = Path(spec["result"] + ".part")
        part.write_text(json.dumps({"failure": failure, "runs": rows}))
        os.replace(part, spec["result"])
    return 1 if failure else 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description="R4N の比較器")
    parser.add_argument("--binary", required=True)
    parser.add_argument("--old-python", required=True)
    parser.add_argument("--through-unit", type=int, default=max(UNIT_GROUPS))
    parser.add_argument("--only")
    parser.add_argument("--require-netns", action="store_true")
    parser.add_argument("--jobs", type=int, default=1, help="ケースを分けて流す子の比較器の数(既定 1 は分けない)")
    # 内部用: 親の比較器が、子の比較器を起動するときだけ付ける。
    parser.add_argument("--worker", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if not 1 <= args.through_unit <= max(UNIT_GROUPS):
        raise Failure(f"--through-unit は 1〜{max(UNIT_GROUPS)}")
    if args.jobs < 1:
        raise Failure("--jobs は 1 以上")
    check_runner()
    binary = binary_path(args.binary)
    netns = enter_netns(args.require_netns, argv)
    if args.worker is not None:
        return run_worker(args.worker, binary, args.old_python)
    print(f"R4N: {netns}")
    if git_env_standin.needed():
        git_env_standin.report("R4N")
    started = time.monotonic()
    steps = stages.Stages("R4N", Failure)
    steps.run("自己検査", run_self_tests)
    steps.run("旧版の文の一覧", check_messages)
    if args.jobs == 1:
        total, skipped = compare_all(args, binary)
    else:
        with StopGuard() as guard:
            total, skipped = compare_all(args, binary, guard)
    steps.finish()
    scope = f"--only {args.only}" if args.only else f"単位 {args.through_unit} まで"
    unavailable = f"・未実施 {skipped} 件(成功に数えない)" if skipped else ""
    print(f"R4N: 合格({scope}・{total} 件{unavailable}・{time.monotonic() - started:.1f} 秒)")
    return git_env_standin.exit_code(0)


def compare_all(args, binary, guard=None):
    """前提を確かめ、選んだケースを流して、まとめる。戻り値は流した件数と未実施の件数。"""
    temp = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX))
    try:
        ctx = build_context(temp, binary, args.old_python)
        check_shim(ctx)
        check_fakes(ctx)
        check_helpers(ctx)
        check_frames(ctx)
        check_help_fixture(ctx)
        check_body_shim(ctx)
        check_unit5_fixtures(ctx)
        check_entry_refusals(ctx)
        cases, skipped = split_unavailable(select(all_cases(), args.through_unit, args.only))
        notes = list(ctx.notes)
        if args.jobs == 1:
            runs = run_here(ctx, cases)
        else:
            command = [sys.executable, "-B", str(Path(__file__).resolve()), "--binary", binary, "--old-python",
                       args.old_python, *(["--require-netns"] if LINUX and in_netns() else [])]
            runs = run_jobs(temp, cases, args.jobs, command)
        report_unavailable(skipped)
        return report(cases, runs, notes, args.through_unit, args.only), len(skipped)
    finally:
        if guard is not None:
            guard.close()
        shutil.rmtree(temp, ignore_errors=True)
        if temp.exists():
            print(f"R4N: 一時フォルダを消せない: {temp}", file=sys.stderr)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Failure as error:
        print(f"R4N: 不合格: {error}", file=sys.stderr)
        sys.exit(1)
    except Stopped as error:
        print(f"R4N: 不合格: 止められた: {error}", file=sys.stderr)
        sys.exit(1)
