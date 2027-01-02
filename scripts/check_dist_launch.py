#!/usr/bin/env python3
"""リポジトリのコピーにある配布入口を起動し、出力と自己ハッシュを検査する。"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
BUNDLE = Path("plugins/dev-workflow/bin/dev-workflow")
BINARIES = (
    "linux-x86_64/dev-workflow",
    "linux-arm64/dev-workflow",
    "macos-universal/dev-workflow",
)
COMMANDS = (("--version",), ("--help",), ("probe", "--json"), ("probe", "--self-sha256"))
# D2(#542)で製品に足した 3 コマンド。loop.sh は launch.sh を経ずに新しい読み込み器で起動するが、配布入口と導入先でも
# rust では起動し、未設定・legacy では旧版の未登録コマンド(終了 2)のままであることを確かめる。
NATIVE_COMMANDS = ("loop-state", "environment-guard", "environment-guard-held")
SHIP_SCRIPTS = Path("skills/ship-task/scripts")
# D3(#626)で製品に足した 2 コマンド。未設定・legacy では、入口が旧版の <名前>.sh へ渡す。
GUARD_COMMANDS = ("implement-guard", "diff-snapshot")
GUARD_USAGE = ("implement-guard COMMAND [ARGS...]", "diff-snapshot [ARGS...]")
DO_SCRIPTS = Path("skills/do-task/scripts")


def host_target():
    system, machine = platform.system(), platform.machine()
    targets = {
        ("Linux", "x86_64"): ("linux", "x86_64", BINARIES[0]),
        ("Linux", "aarch64"): ("linux", "aarch64", BINARIES[1]),
        ("Linux", "arm64"): ("linux", "aarch64", BINARIES[1]),
        ("Darwin", "x86_64"): ("macos", "x86_64", BINARIES[2]),
        ("Darwin", "arm64"): ("macos", "aarch64", BINARIES[2]),
    }
    if (system, machine) not in targets:
        raise ValueError(f"検査対象でない OS または CPU です: {system}/{machine}")
    return targets[system, machine]


def require_file(path, *, executable=False):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError(f"リンクでない通常ファイルが必要です: {path}")
    if executable and (not path.stat().st_mode & 0o111 or not os.access(path, os.X_OK)):
        raise ValueError(f"実行権限がありません: {path}")


def read_checksums(path):
    require_file(path)
    lines = path.read_bytes().splitlines(keepends=True)
    if len(lines) != len(BINARIES):
        raise ValueError("SHA256SUMS は固定の 3 行が必要です")
    hashes = {}
    for relative, line in zip(BINARIES, lines):
        pattern = rb"([0-9a-f]{64})  " + re.escape(relative.encode("ascii")) + rb"\n"
        match = re.fullmatch(pattern, line)
        if match is None:
            raise ValueError(f"SHA256SUMS の形式が不正です: {relative}")
        hashes[relative] = match[1].decode("ascii")
    return hashes


def run(command, *, cwd, env, code=0):
    label = " ".join(map(str, command))
    try:
        result = subprocess.run(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError(f"コマンドを実行できません: {label}: {error}") from error
    if result.returncode != code:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(f"終了コードが不正です: {label}: 期待 {code}・実際 {result.returncode}: {detail}")
    return result


def no_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"probe JSON の重複キーです: {key}")
        result[key] = value
    return result


def read_probe(raw, expected_os, expected_arch):
    if not raw.endswith(b"\n") or raw.count(b"\n") != 1:
        raise ValueError("probe JSON は末尾改行付きの 1 行が必要です")
    info = json.loads(raw.decode("utf-8"), object_pairs_hook=no_duplicates)
    keys = {"schema_version", "ok", "os", "arch", "native_version", "source_input_sha256", "rustc"}
    if not isinstance(info, dict) or set(info) != keys:
        raise ValueError("probe JSON の項目が不正です")
    if type(info["schema_version"]) is not int or info["schema_version"] != 1 or info["ok"] is not True:
        raise ValueError("probe JSON の schema_version または ok が不正です")
    if info["os"] != expected_os or info["arch"] != expected_arch:
        raise ValueError("probe JSON の OS または CPU が実行中の機械と一致しません")
    if not isinstance(info["source_input_sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", info["source_input_sha256"]):
        raise ValueError("probe JSON の source_input_sha256 が不正です")
    for key in ("native_version", "rustc"):
        if not isinstance(info[key], str) or not info[key].strip() or any(c in info[key] for c in "\r\n\0"):
            raise ValueError(f"probe JSON の {key} が不正です")
    return info


def input_snapshot(root):
    """読取時刻を除く構造・権限・内容・更新時刻を比較する。"""
    result = {}
    for path in [root, *sorted(root.rglob("*"))]:
        info = path.lstat()
        kind = stat.S_IFMT(info.st_mode)
        data = path.read_bytes() if stat.S_ISREG(info.st_mode) else os.readlink(path) if path.is_symlink() else None
        result[path.relative_to(root).as_posix()] = (kind, stat.S_IMODE(info.st_mode), info.st_mtime_ns, data)
    return result


def check_resolve_launch(launch, *, cwd, env):
    """版差に依存しない 5 入力を、独立した空の管理ルートで検査する。"""
    count = 0
    with tempfile.TemporaryDirectory(prefix="dist-resolve-") as temporary:
        temporary_root = Path(temporary).resolve(strict=True)
        for engine in (None, "legacy", "rust"):
            selected_env = dict(env)
            selected_env.pop("DEV_WORKFLOW_ENGINE", None)
            if engine is not None:
                selected_env["DEV_WORKFLOW_ENGINE"] = engine
            for scenario in ("default", "explicit", "one", "multiple", "invalid"):
                root = temporary_root / f"{engine}-{scenario}"
                root.mkdir()
                args = ["resolve-task-dir", "--project-root", str(root)]
                code, selected, source = 0, "docs/tasks", "default"
                if scenario == "explicit":
                    selected, source = "-日本語 のタスク", "profile"
                    args.append("--task-dir=" + selected)
                if scenario in ("one", "multiple"):
                    selected, source = "docs/work", "detected"
                    paths = (selected,) if scenario == "one" else ("z-tasks", selected)
                    for relative in paths:
                        directory = root / relative
                        directory.mkdir(parents=True)
                        (directory / "進行中_確認.md").write_text("本文は読まない\n", encoding="utf-8")
                expected = {"task_dir": selected, "path": str(root / selected), "source": source}
                if scenario == "multiple":
                    code = 2
                    expected = {"error": "タスクディレクトリの候補が複数あります。task_dir を明示してください",
                                "candidates": ["docs/work", "z-tasks"]}
                if scenario == "invalid":
                    code = 1
                    args.append("--task-dir=")
                    expected = {"error": "task_dir は空文字にできません"}
                before = input_snapshot(root)
                result = run([str(launch), *args], cwd=cwd, env=selected_env, code=code)
                if input_snapshot(root) != before:
                    raise ValueError(f"保存先解決が入力を変更しました: {engine}/{scenario}")
                expected_bytes = (json.dumps(expected, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
                if result.stdout != expected_bytes or result.stderr:
                    raise ValueError(f"保存先解決の JSON・出力先が不正です: {engine}/{scenario}")
                count += 1
    return count


def legacy_help(plugin_root, name):
    """旧版の使い方の起動列(loop.sh の旧版の起動と同じ形)。読み込み器を経た形は、loop.sh の補助の字面で起動する。"""
    scripts = plugin_root / SHIP_SCRIPTS
    if name == "loop-state":
        return [sys.executable, "-B", str(scripts / "loop-state.py"), "--help"]
    guard = scripts / "environment-guard.py"
    if name == "environment-guard":
        return [sys.executable, "-B", str(guard), "--help"]
    text = (scripts / "loop.sh").read_text(encoding="utf-8")
    start = "read -r -d '' PY_HELPER <<'PY' || true\n"
    if text.count(start) != 1:
        raise ValueError("loop.sh に補助の字面がちょうど 1 か所ありません")
    helper = text.split(start, 1)[1].split("\nPY\npy()", 1)[0]
    digest = hashlib.sha256(guard.read_bytes()).hexdigest()
    return [sys.executable, "-I", "-c", helper, "environment-run", digest, str(guard), "--help"]


def check_native_commands(plugin_root, launch, *, env):
    """D2 の 3 コマンドの使い方。rust は終了 0・標準エラーが空で、未設定・legacy は旧版の未登録コマンド(終了 2)のまま。
    検査器の Python が 3.10 系なら、旧版の使い方(loop-state.py・environment-guard.py・固定の読み込み器を経た旧 guard)と
    標準出力・標準エラー・終了コードまで比べる(argparse の使い方の字面は Python の版で変わるので、ほかの版では比べない)。"""
    compared = sys.version_info[:2] == (3, 10)
    count = 0
    cwd = Path("/")
    for name in NATIVE_COMMANDS:
        rust_env = dict(env, DEV_WORKFLOW_ENGINE="rust", COLUMNS="80")
        result = run([str(launch), name, "--help"], cwd=cwd, env=rust_env)
        if not result.stdout.endswith(b"\n") or result.stderr:
            raise ValueError(f"Rust 指定時の {name} --help の出力が不正です")
        if compared:
            legacy_env = dict(rust_env)
            legacy_env.pop("DEV_WORKFLOW_ENGINE")
            old = run(legacy_help(plugin_root, name), cwd=cwd, env=legacy_env)
            if (old.returncode, old.stdout, old.stderr) != (result.returncode, result.stdout, result.stderr):
                raise ValueError(f"{name} --help が旧版と一致しません")
        count += 1
        for engine in (None, "legacy"):
            legacy_env = dict(env)
            legacy_env.pop("DEV_WORKFLOW_ENGINE", None)
            if engine is not None:
                legacy_env["DEV_WORKFLOW_ENGINE"] = engine
            result = run([str(launch), name, "--help"], cwd=cwd, env=legacy_env, code=2)
            if result.stdout or b"ERROR [legacy-unavailable]" not in result.stderr or b"DEV_WORKFLOW_ENGINE=rust" not in result.stderr:
                raise ValueError(f"未設定・legacy の出力が不正です: {engine}: {name} --help")
            count += 1
    return count, compared


def without_engine(env, engine=None):
    """DEV_WORKFLOW_ENGINE を外した環境(engine を渡すと、その値にする)。"""
    result = {key: value for key, value in env.items() if key != "DEV_WORKFLOW_ENGINE"}
    if engine is not None:
        result["DEV_WORKFLOW_ENGINE"] = engine
    return result


def scratch_env(env, home):
    """人の git の設定と環境変数を読まない環境。日時と名前を固定して、commit の SHA も固定する。"""
    selected = {key: value for key, value in env.items() if not key.startswith("GIT_")}
    fixed = {"HOME": str(home), "XDG_CONFIG_HOME": str(home / "config"), "LC_ALL": "C",
             "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    for role in ("AUTHOR", "COMMITTER"):
        fixed.update({f"GIT_{role}_NAME": "t", f"GIT_{role}_EMAIL": "t@example.invalid",
                      f"GIT_{role}_DATE": "2026-01-01T00:00:00Z"})
    return {**selected, **fixed}


def make_repository(path, files, *, env):
    """files(相対パス → 中身)を最初の commit に入れた、小さなリポジトリを作る。"""
    path.mkdir()
    for relative, data in files.items():
        (path / relative).parent.mkdir(parents=True, exist_ok=True)
        (path / relative).write_bytes(data)
    git = ["git", "-c", "maintenance.auto=false", "-c", "gc.auto=0"]
    run([*git, "init", "-q", "--object-format=sha1", "-b", "main"], cwd=path, env=env)
    run([*git, "add", "-A"], cwd=path, env=env)
    run([*git, "commit", "-q", "-m", "seed"], cwd=path, env=env)


def expect_output(label, result, stdout, stderr=b""):
    for name, actual, expected in (("標準出力", result.stdout, stdout), ("標準エラー", result.stderr, stderr)):
        if actual != expected:
            raise ValueError(f"{label} の{name}が固定の期待と違います: 期待 {expected!r}・実際 {actual!r}")


def guard_usage(plugin_root, name):
    """使い方の期待。旧版の .sh の先頭のコメント(2 行目から「# --- end usage ---」の前まで)の字面。"""
    lines = (plugin_root / DO_SCRIPTS / f"{name}.sh").read_bytes().splitlines(keepends=True)
    if lines.count(b"# --- end usage ---\n") != 1:
        raise ValueError(f"{name}.sh に使い方の終わりの行がちょうど 1 つありません")
    return b"".join(lines[1:lines.index(b"# --- end usage ---\n")])


def state_home():
    """implement-guard の記録の置き場。/tmp と TMPDIR の下は拒まれるので、ホームの下に一時フォルダを作る。"""
    base = Path.home() / ".local/state/dev-workflow"
    base.mkdir(parents=True, exist_ok=True)
    return tempfile.TemporaryDirectory(prefix="selftest-dist-", dir=base)


# 小さなリポジトリの、変える前と変えた後。private/ は機密指定なので、中身を出さない。
GUARD_FILES = {".claude/project-profile.yml": b"secret_paths:\n  - private/*\n", "a.txt": b"one\n",
               "docs/t.md": b"# t\n", "private/key.txt": b"old-secret\n"}
GUARD_CHANGES = {"a.txt": b"two\n", "private/key.txt": b"new-secret\n", "u.txt": b"u\n"}
GUARD_HEAD = "@HEAD@"
# Mac の git は、大文字と小文字を区別しないディスクで作ったリポジトリの設定に core.ignorecase=true を書く。
# diff-snapshot は(旧版も)それを無効にして動き、この 1 行を差分の写しと --precheck の標準エラーに出す。
IGNORE_CASE_NOTE = "NOTE: 無効化して実行: core.ignorecase\n"
SNAPSHOT_MD = """# diff スナップショット

- 基準: HEAD
- 現在 HEAD: @HEAD@
- 生成日時: <日時>
- 除外 ERE: (^|/)\\.env($|/)|(^|/)private/[^/]*($|/)
- 祖先判定: 基準は HEAD の祖先
- 基準時点の未追跡一覧: なし
- 件数の数え方: 要約行の件数は未追跡だけを数える(追跡の除外はパスだけ各節に載る)
@NOTE@- NOTE: `--pre-untracked` の指定が無く全未追跡を対象にした

要約: 未追跡 1 件(本文 1 / 除外(機密) 0 / 除外(既定) 0 / 対象外 0 / 省略 0 / 含められず 0) / gitignore 外 0

## 追跡差分(stat)

 a.txt | 2 +-
 1 file changed, 1 insertion(+), 1 deletion(-)

## 追跡差分

diff --git a/a.txt b/a.txt
index 5626abf..f719efd 100644
--- a/a.txt
+++ b/a.txt
@@ -1 +1 @@
-one
+two

## 未追跡ファイル

diff --git a/u.txt b/u.txt
new file mode 100644
index 0000000..4ae8ef0
--- /dev/null
+++ b/u.txt
@@ -0,0 +1 @@
+u

## 除外(機密)

private/key.txt\t(追跡)
""" + "".join(f"\n## {name}\n\n(差分なし)\n" for name in (
    "除外(既定)", "基準時点から存在(対象外)", "含められなかった未追跡", "内容を省略した未追跡",
    "内容を省略した追跡", "改竄の疑い", "gitignore により除外(.gitignore 以外)"))


def check_guard_commands(plugin_root, launch, *, env, engine="rust"):
    """implement-guard と diff-snapshot の使い方と、小さなリポジトリの結果を、固定の期待と比べる。旧版は起動しない
    (engine に None か legacy を渡したときは、同じ期待で旧版を見る。bash 4.0 以上と GNU の道具が要る)。"""
    count = 0
    selected = without_engine(env, engine)
    for name in GUARD_COMMANDS:
        result = run([str(launch), name, "--help"], cwd=Path("/"), env=selected)
        expect_output(f"{name} --help", result, b"", guard_usage(plugin_root, name))
        count += 1
    with tempfile.TemporaryDirectory(prefix="dist-guard-") as temporary, state_home() as state:
        base = Path(temporary).resolve(strict=True)
        state = Path(state).resolve(strict=True)
        selected = dict(scratch_env(selected, base), XDG_STATE_HOME=str(state))
        repository = base / "作業 場所"
        make_repository(repository, GUARD_FILES, env=selected)
        head = run(["git", "rev-parse", "HEAD"], cwd=repository, env=selected).stdout.decode("ascii").strip()

        def command(name, *args, code=0):
            nonlocal count
            result = run([str(launch), name, *map(str, args)], cwd=Path("/"), env=selected, code=code)
            count += 1
            return result

        def guard(*args, code=0):
            return command("implement-guard", *args, code=code)

        # 記録を取る → 変化なし → 変化あり(引き継ぎ。終了 31)→ 記録を消す。
        taken = guard("take", "--cwd", repository, "--task-md", "docs/t.md")
        digest = rb"[0-9a-f]{64}"
        pattern = (rb"STATE_DIR=(" + re.escape(os.fsencode(state)) + rb"/dev-workflow/guard-[0-9A-Za-z]{6})\n"
                   rb"MANIFEST_SHA256=(" + digest + rb")\nSNAPSHOT_SHA256=(" + digest + rb")\n"
                   rb"ENTRIES=0\nBYTES=0\nUNREADABLE=0\nTASKMD_REAL="
                   + re.escape(os.fsencode(repository / "docs/t.md")) + rb"\nOWNER_MARK=yes\n")
        match = re.fullmatch(pattern, taken.stdout)
        if match is None or taken.stderr:
            raise ValueError(f"implement-guard take の出力が不正です: {taken.stdout!r} {taken.stderr!r}")
        record, manifest, snapshot = (os.fsdecode(value) for value in match.groups())
        compare = ("compare", "--cwd", repository, "--state", record, "--manifest-sha256", manifest,
                   "--snapshot-sha256", snapshot, "--run-rc")
        expect_output("implement-guard compare(変化なし)", guard(*compare, 0),
                      b"RESULT=normal\nWORKTREE_CHANGED=no\nGITMETA_CHANGED=no\n")
        for relative, data in GUARD_CHANGES.items():
            (repository / relative).write_bytes(data)
        changed = guard(*compare, 1, code=31)
        pattern = (rb"RESULT=takeover\nWORKTREE_CHANGED=yes\nGITMETA_CHANGED=no\n"
                   + b"".join(rb"CHANGE=" + kind + rb"\t" + re.escape(os.fsencode(f"{record}/snapshot/{name}")) + rb"\t"
                              + digest + rb"\n" for kind, name in ((rb"tracked-diff", "1-diff.bin"), (rb"status", "2-status.z")))
                   + rb"CHANGE=untracked-added\tu\.txt\n")
        if re.fullmatch(pattern, changed.stdout) is None:
            raise ValueError(f"implement-guard compare(変化あり)の標準出力が固定の期待と違います: {changed.stdout!r}")
        expect_output("implement-guard compare(変化あり)", changed, changed.stdout,
                      "NOTE: 引き継ぎ(--run-rc=1 で、作業ツリーか git メタに変化がある)\n".encode())
        # 差分の写し: 機密指定のファイルはパスだけを出す。
        output = base / "out.md"
        expect_output("diff-snapshot", command("diff-snapshot", "--cwd", repository, "--base", "HEAD", "--out", output,
                                               "--exclude-glob", ".env", "--exclude-glob", "private/*"), b"")
        text, dated = re.subn(r"(?m)^- 生成日時: \d{4}-\d\d-\d\d \d\d:\d\d:\d\d$", "- 生成日時: <日時>",
                              output.read_bytes().decode("utf-8"))
        ignore_case = b"core.ignorecase=true\n" in run(["git", "config", "--local", "--list"], cwd=repository, env=selected).stdout
        note = IGNORE_CASE_NOTE if ignore_case else ""
        expected = SNAPSHOT_MD.replace(GUARD_HEAD, head).replace("@NOTE@", "- " + note if note else "")
        if dated != 1 or text != expected:
            raise ValueError(f"diff-snapshot の差分の写しが固定の期待と違います: {text!r}")
        expect_output("diff-snapshot --precheck", command("diff-snapshot", "--cwd", repository, "--precheck"), b"",
                      note.encode())
        expect_output("diff-snapshot --print-exclude-ere",
                      command("diff-snapshot", "--print-exclude-ere", "--exclude-glob", ".env"), b"(^|/)\\.env($|/)\n")
        owner = record.replace("/guard-", "/owner-")
        expect_output("implement-guard cleanup", guard("cleanup", "--state", record), b"",
                      f"NOTE: 保護領域を消した: {record}\nNOTE: 所属の印を消した: {owner}\n".encode())
        left = sorted(path.name for path in (state / "dev-workflow").iterdir())
        if left:
            raise ValueError(f"implement-guard cleanup の後に記録が残りました: {left}")
    return count


LEGACY_STANDIN = """#!/usr/bin/env bash
printf '%s\\n' "$0" "$PWD" "$#" "$@"
printf 'stand-in\\n' >&2
exit 23
"""


def check_guard_legacy(launch, *, env):
    """未設定・legacy の入口が、引数・作業場所・終了値をそのまま、隣の旧版の .sh へ渡すこと。

    旧版は bash 4.0 以上と GNU の道具が要るので起動せず、入口のコピーの隣に、代わりの小さなスクリプトを置いて見る。
    """
    count = 0
    args = ["", "-日本 語", "a\nb", "$HOME", "--help"]
    with tempfile.TemporaryDirectory(prefix="dist-legacy-") as temporary:
        root = Path(temporary).resolve(strict=True) / "導入 先"
        copied = root / "bin/dev-workflow/launch.sh"
        copied.parent.mkdir(parents=True)
        shutil.copy2(launch, copied)
        (root / DO_SCRIPTS).mkdir(parents=True)
        for name in GUARD_COMMANDS:
            (root / DO_SCRIPTS / f"{name}.sh").write_text(LEGACY_STANDIN, encoding="utf-8")
        linked = root / "link"
        linked.symlink_to(copied.parent, target_is_directory=True)
        for name in GUARD_COMMANDS:
            for engine in (None, "legacy"):
                for path in (copied, linked / "launch.sh"):
                    result = run([str(path), name, *args], cwd=root, env=without_engine(env, engine), code=23)
                    lines = [str(root / DO_SCRIPTS / f"{name}.sh"), str(root), str(len(args)), *args]
                    expect_output(f"未設定・legacy の {name}({engine})", result,
                                  "".join(line + "\n" for line in lines).encode(), b"stand-in\n")
                    count += 1
    return count


# #574 の 3 つの入力(profile の中身)と、旧版と同じ固定の期待(終了値・標準エラー)。
# 1 つ目は、Mac では機密指定を読んだ後の、git の設定を読む所で止まる(/proc が無いため。旧版も同じ。#641)。
ISSUE_574 = (
    (b"z: [k: &m {x, ? secret_paths : [private/*]}]\n<<: *m\n",
     *((20, "ERROR [loop-state] git の状態読取に失敗した\n") if sys.platform == "darwin" else (0, ""))),
    (b"secret_paths: [a]\nz: [k: {? secret_paths : 1, ? secret_paths : 2}]\n", 20,
     "ERROR [loop-state] secret_paths を安全に読めない\n"),
    (b"z: [k: &m {a, secret_paths}]\n<<: *m\n", 20, "ERROR [loop-state] secret_paths が文字列配列でない\n"),
)


def check_issue_574(launch, *, env):
    """#574: 特殊な書き方の機密指定を、配る loop-state が落とさず、読めない指定では止まる。"""
    with tempfile.TemporaryDirectory(prefix="dist-574-") as temporary:
        base = Path(temporary).resolve(strict=True)
        selected = scratch_env(without_engine(env, "rust"), base)
        for number, (profile, code, message) in enumerate(ISSUE_574, 1):
            repository, output = base / f"repo-{number}", base / f"state-{number}.json"
            make_repository(repository, {".claude/project-profile.yml": profile}, env=selected)
            admin = str(repository / ".git")
            result = run([str(launch), "loop-state", "snapshot", "--out", str(output), "--top", str(repository),
                          "--common", admin, "--repo-admin", admin], cwd=Path("/"), env=selected, code=code)
            expect_output(f"#574 の入力 {number}", result, b"", message.encode())
            if code:
                if output.exists():
                    raise ValueError(f"#574 の入力 {number}: 止まったのに状態の記録が残りました")
                continue
            patterns = json.loads(output.read_text(encoding="utf-8"))["secret_patterns"]
            expected = [{"path": str(repository), "patterns": [".env", ".env.*", ".dev.vars", "private/*"]}]
            if patterns != expected:
                raise ValueError(f"#574 の入力 {number}: 機密指定が固定の期待と違います: {patterns}")
    return len(ISSUE_574)


def check_dist_launch(root=ROOT):
    root = Path(root).resolve(strict=True)
    return check_plugin_launch(root / "plugins/dev-workflow", cwd=root)


def check_plugin_launch(plugin_root, *, cwd=None):
    """plugin の実際の導入先を検査する。リポジトリのルートとは区別する。

    cwd を渡さない実際の導入先では、#626 の 2 コマンドを、未設定と legacy の本物の旧版でも同じ期待で流す
    (bash 4.0 以上と GNU の道具が要る)。リポジトリのコピーの検査では流さない。
    """
    plugin_root = Path(plugin_root).resolve(strict=True)
    root = Path(cwd).resolve(strict=True) if cwd is not None else plugin_root
    expected_os, expected_arch, relative = host_target()
    bundle = plugin_root / "bin/dev-workflow"
    launch, binary = bundle / "launch.sh", bundle / relative
    require_file(launch, executable=True)
    if binary.parent.is_symlink():
        raise ValueError(f"配布物の CPU フォルダにリンクは使えません: {binary.parent}")
    require_file(binary, executable=True)
    expected_hash = read_checksums(bundle / "SHA256SUMS")[relative]
    if hashlib.sha256(binary.read_bytes()).hexdigest() != expected_hash:
        raise ValueError("選択した実行ファイルの SHA256 が SHA256SUMS と一致しません")

    env = dict(os.environ, DEV_WORKFLOW_ENGINE="rust")
    if expected_os == "macos":
        architectures = run(["lipo", "-archs", str(binary)], cwd=root, env=env).stdout.split()
        if not {b"x86_64", b"arm64"}.issubset(architectures):
            raise ValueError("lipo -archs に x86_64 と arm64 の両方がありません")
        run(["codesign", "--verify", "--strict", "--all-architectures", str(binary)], cwd=root, env=env)

    outputs = {}
    for args in COMMANDS:
        result = run([str(launch), *args], cwd=root, env=env)
        if result.stderr:
            raise ValueError(f"Rust 指定時の標準エラーが空ではありません: {' '.join(args)}")
        outputs[args] = result.stdout
    info = read_probe(outputs["probe", "--json"], expected_os, expected_arch)
    expected_version = f"dev-workflow {info['native_version']} (source_input_sha256: {info['source_input_sha256']})\n"
    if outputs["--version",] != expected_version.encode("utf-8"):
        raise ValueError("--version が probe JSON と一致しません")
    help_text = outputs["--help",]
    if not help_text.endswith(b"\n") or any(" ".join(args).encode() not in help_text for args in COMMANDS) \
            or any(f"{name} COMMAND".encode() not in help_text for name in NATIVE_COMMANDS) \
            or any(f" {usage}\n".encode() not in help_text for usage in GUARD_USAGE):
        raise ValueError("--help の使い方が不足しています")
    if outputs["probe", "--self-sha256"] != expected_hash.encode("ascii") + b"\n":
        raise ValueError("probe --self-sha256 が SHA256SUMS と一致しません")

    for engine in (None, "legacy"):
        legacy_env = dict(env)
        legacy_env.pop("DEV_WORKFLOW_ENGINE")
        if engine is not None:
            legacy_env["DEV_WORKFLOW_ENGINE"] = engine
        for args in COMMANDS:
            result = run([str(launch), *args], cwd=root, env=legacy_env, code=2)
            if result.stdout or b"ERROR [legacy-unavailable]" not in result.stderr or b"DEV_WORKFLOW_ENGINE=rust" not in result.stderr:
                raise ValueError(f"未設定・legacy の出力が不正です: {engine}: {' '.join(args)}")
    resolve_cases = check_resolve_launch(launch, cwd=root, env=env)
    native_cases, compared = check_native_commands(plugin_root, launch, env=env)
    guard_cases = check_guard_commands(plugin_root, launch, env=env)
    guard_legacy_cases = check_guard_legacy(launch, env=env)
    installed_cases = 0 if cwd is not None else sum(
        check_guard_commands(plugin_root, launch, env=env, engine=engine) for engine in (None, "legacy"))
    issue_cases = check_issue_574(launch, env=env)
    return {**info, "binary": relative, "self_sha256": expected_hash, "resolve_cases": resolve_cases,
            "native_cases": native_cases, "native_compared": compared, "guard_cases": guard_cases,
            "guard_legacy_cases": guard_legacy_cases, "guard_installed_cases": installed_cases,
            "issue_574_cases": issue_cases}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT, help="検査するリポジトリのコピー")
    args = parser.parse_args(argv)
    try:
        info = check_dist_launch(args.root)
    except (OSError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print(f"配布入口: 合格 ({info['os']} / {info['arch']})")
    print(f"保存先解決: {info['resolve_cases']} 件合格")
    compared = "旧版と一致" if info["native_compared"] else f"旧版との比較は未確認(Python {platform.python_version()}。3.10 系で比べる)"
    print(f"D2 の 3 コマンド: {info['native_cases']} 件合格({compared})")
    print(f"D3 の 2 コマンド: rust {info['guard_cases']} 件合格 / 未設定・legacy の受け渡し {info['guard_legacy_cases']} 件合格")
    print(f"#574 の入力: {info['issue_574_cases']} 件合格")
    print(f"SHA256: {info['self_sha256']}  {info['binary']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
