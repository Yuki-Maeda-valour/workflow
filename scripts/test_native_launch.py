"""起動入口をモックとリポジトリ内の実際の配布物で別々に検査する。"""

import base64
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import unittest


LAUNCH = (Path(__file__).resolve().parents[1]
          / "plugins/dev-workflow/bin/dev-workflow/launch.sh")
LOOP_SH = (Path(__file__).resolve().parents[1]
           / "plugins/dev-workflow/skills/ship-task/scripts/loop.sh")
# loop.sh の起動時の検査(D2・#542。native_check)が出す理由のうち、launch.sh と同じ判定をする物。
NATIVE_REASONS = ("platform", "os-version", "manifest", "symlink", "binary", "hash-tool", "hash", "hash-mismatch")


def native_check_harness():
    """loop.sh の native_check を、本物の字面のまま切り出して流す bash の本文($1=配布物の bin/dev-workflow)。"""
    text = LOOP_SH.read_text(encoding="utf-8")
    if text.count("\nnative_check() {") != 1:
        raise AssertionError("loop.sh に native_check がちょうど 1 つ無い")
    function = "native_check() {" + text.split("\nnative_check() {", 1)[1].split("\n}\n", 1)[0] + "\n}\n"
    return ("set -eEuo pipefail\nshopt -s inherit_errexit\n"
            "die() { printf 'ERROR [%s] %s\\n' \"$2\" \"$3\" >&2; exit \"$1\"; }\n" + function
            + 'native_check "$1"\nprintf "%s\\n%s\\n%s\\n" "$LOOP_NATIVE_RELATIVE" "$LOOP_NATIVE_SHA" "$LOOP_NATIVE_SOURCE"\n')
BINARIES = (
    "linux-x86_64/dev-workflow",
    "linux-arm64/dev-workflow",
    "macos-universal/dev-workflow",
)

# 外の道具を呼ばず、受け取った引数・標準入力と起動順を記録する。
# OS と CPU の取得は固定の引数だけなので、シェルの組み込みだけで返す。
# 各起動で 3 回呼ばれるここで、Python の起動と import を繰り返さない。
MOCK_IDENTITY = r'''
name=${0##*/}
case $name in
    uname) invalid=90 ;;
    sw_vers) invalid=91 ;;
    *) exit 93 ;;
esac
[ "$#" -eq 1 ] || exit "$invalid"
case $name/$1 in
    uname/-s) value=$MOCK_OS; status=${MOCK_OS_STATUS:-0} ;;
    uname/-m) value=$MOCK_CPU; status=${MOCK_CPU_STATUS:-0} ;;
    uname/-r) value=$MOCK_RELEASE; status=${MOCK_RELEASE_STATUS:-0} ;;
    sw_vers/-productVersion) value=$MOCK_MACOS; status=${MOCK_MACOS_STATUS:-0} ;;
    *) exit "$invalid" ;;
esac
printf '{"tool":"%s","args":["%s"],"input_sha256":"%s"}\n' \
    "$name" "$1" '@EMPTY_SHA256@' >> "$MOCK_LOG"
printf '%s\n' "$value"
exit "$status"
'''.replace("@EMPTY_SHA256@", hashlib.sha256(b"").hexdigest())

MOCK_TOOL = r'''
import hashlib
import json
import os
import sys

name = os.path.basename(sys.argv[0])
args = sys.argv[1:]
data = sys.stdin.buffer.read()
with open(os.environ["MOCK_LOG"], "a", encoding="utf-8") as stream:
    stream.write(json.dumps({"tool": name, "args": args,
                             "input_sha256": hashlib.sha256(data).hexdigest()}) + "\n")
expected_args = {"sha256sum": [], "shasum": ["-a", "256"],
                 "openssl": ["dgst", "-sha256"]}[name]
if args != expected_args:
    sys.exit(92)
digest = hashlib.sha256(data).hexdigest()
if os.environ.get("MOCK_HASH_UPPER") == "1":
    digest = digest.upper()
prefix = os.environ.get("MOCK_OPENSSL_PREFIX", "SHA2-256(stdin)= ")
output = prefix + digest + "\n" if name == "openssl" else digest + "  -\n"
if "MOCK_HASH_BYTES" in os.environ:
    sys.stdout.buffer.write(bytes.fromhex(os.environ["MOCK_HASH_BYTES"]))
else:
    sys.stdout.write(os.environ.get("MOCK_HASH_OUTPUT", output))
sys.exit(int(os.environ.get("MOCK_HASH_STATUS", "0")))
'''

MOCK_NATIVE = r'''
import base64
import json
import os
from pathlib import Path
import sys

data = {"argv": sys.argv[1:], "cwd": os.getcwd(), "pid": os.getpid(),
        "target": str(Path(sys.argv[0]).parent.name),
        "stdin": base64.b64encode(sys.stdin.buffer.read()).decode("ascii")}
Path(os.environ["MOCK_NATIVE_LOG"]).write_text(json.dumps(data), encoding="utf-8")
if "MOCK_NATIVE_SIGNAL" in os.environ:
    os.kill(os.getpid(), int(os.environ["MOCK_NATIVE_SIGNAL"]))
if "MOCK_NATIVE_STATUS" in os.environ:
    sys.stdout.write("native stdout\n")
    sys.stderr.write("native stderr\n")
    sys.exit(int(os.environ["MOCK_NATIVE_STATUS"]))
valid = (["--version"], ["--help"], ["probe", "--json"], ["probe", "--self-sha256"])
if sys.argv[1:] not in valid and os.environ.get("MOCK_ECHO_ARGS") != "1":
    sys.stderr.write("ERROR [usage] mock native\n")
    sys.exit(2)
print(json.dumps(data))
'''

# 2 本の bash の旧版(#626)の代わり。起動のされ方を NUL 区切りで記録し、標準入力をそのまま標準出力へ流す。
GUARD_COMMANDS = ("diff-snapshot", "implement-guard")
MOCK_GUARD = r'''#!/bin/false
printf '%s\0' "$0" "$PWD" "$$" "${BASH_VERSION:+bash}" "$@" > "$MOCK_GUARD_LOG"
[ -z "${MOCK_GUARD_ENV:-}" ] || /usr/bin/env -0 > "$MOCK_GUARD_ENV"
[ -z "${MOCK_NATIVE_SIGNAL:-}" ] || kill -"$MOCK_NATIVE_SIGNAL" "$$"
/bin/cat
[ -z "${MOCK_NATIVE_STATUS:-}" ] || { echo 'legacy stderr' >&2; exit "$MOCK_NATIVE_STATUS"; }
'''
# launch.sh の古い変数の名前と、今の名前から dwl_ を取った名前。利用者が export した値を変えてはいけない。
GUARD_USER_NAMES = ("engine", "parent", "bundle", "root", "legacy", "os", "cpu", "relative", "version", "checksums",
                    "directory", "binary", "size", "expected", "hash_tool", "hash_status", "actual", "fail", "hash_input")


class NativeLaunchMockTest(unittest.TestCase):
    """Task 1.1 のモック検査。Task 2.2 の実際の配布物の検査とは分ける。"""

    @classmethod
    def setUpClass(cls):
        cls.shells = []
        for name, arguments in (("sh", []), ("dash", []), ("bash", ["--posix"])):
            executable = shutil.which(name)
            if executable:
                cls.shells.append((name, [executable, *arguments]))
            elif name != "dash" or sys.platform.startswith("linux"):
                raise AssertionError(f"起動入口の検査に {name} が必要です")

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="native-launch-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.bundle = self.root / "配布 元" / "bin" / "dev-workflow"
        self.bundle.mkdir(parents=True)
        self.launch = self.bundle / "launch.sh"
        shutil.copy2(LAUNCH, self.launch)
        self.cwd = self.root / "作業 場所"
        self.cwd.mkdir()
        self.tools = self.root / "tools"
        self.tools.mkdir()
        for name in ("awk", "wc"):
            executable = shutil.which(name)
            self.assertIsNotNone(executable, name)
            (self.tools / name).symlink_to(executable)
        for name in ("uname", "sw_vers"):
            self.write_executable(self.tools / name, MOCK_IDENTITY, interpreter=self.shells[0][1][0])
        for name in ("sha256sum", "shasum", "openssl"):
            self.write_executable(self.tools / name, MOCK_TOOL)
        for name in BINARIES:
            target = self.bundle / name
            target.parent.mkdir()
            self.write_executable(target, MOCK_NATIVE + "\n# " + name + "\n")
        self.manifest = self.bundle / "SHA256SUMS"
        self.write_manifest()
        self.log = self.root / "tools.jsonl"
        self.native_log = self.root / "native.json"
        self.env = {
            "PATH": str(self.tools), "LC_ALL": "C", "DEV_WORKFLOW_ENGINE": "rust",
            "MOCK_OS": "Linux", "MOCK_CPU": "x86_64", "MOCK_RELEASE": "5.6.0",
            "MOCK_MACOS": "11.0", "MOCK_LOG": str(self.log),
            "MOCK_NATIVE_LOG": str(self.native_log),
        }

    def write_executable(self, path, body, *, interpreter=None):
        # 偽の道具は標準ライブラリだけを使う。site の初期化も毎回省く。
        interpreter = interpreter or f"{sys.executable} -S"
        path.write_text(f"#!{interpreter}\n" + body, encoding="utf-8")
        path.chmod(0o755)

    def write_manifest(self):
        self.manifest.write_bytes(b"".join(
            hashlib.sha256((self.bundle / name).read_bytes()).hexdigest().encode("ascii")
            + b"  " + name.encode("ascii") + b"\n" for name in BINARIES))

    def run_launch(self, shell, args=("probe", "--json"), *, launch=None, data=b""):
        self.log.unlink(missing_ok=True)
        self.native_log.unlink(missing_ok=True)
        command = [*shell, str(launch or self.launch), *args]
        with subprocess.Popen(command, cwd=self.cwd, env=self.env, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            try:
                stdout, stderr = process.communicate(data, timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                raise
            self.last_pid = process.pid
            return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def hashes(self):
        return [call for call in self.calls() if call["tool"] in ("sha256sum", "shasum", "openssl")]

    def assert_rejected(self, code=1, reason=None, args=("probe", "--json"), **kwargs):
        for name, shell in self.shells:
            with self.subTest(shell=name):
                result = self.run_launch(shell, args, **kwargs)
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertEqual(result.stdout, b"")
                self.assertIn(b"ERROR [", result.stderr)
                if reason:
                    self.assertIn(f"ERROR [{reason}]".encode(), result.stderr)
                self.assertFalse(self.native_log.exists(), result.stderr)
        self.assert_same_judgment_as_loop(result, kwargs.get("launch"))

    def assert_started(self, target="linux-x86_64", args=("probe", "--json"), **kwargs):
        for name, shell in self.shells:
            with self.subTest(shell=name):
                result = self.run_launch(shell, args, **kwargs)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, b"")
                record = json.loads(result.stdout)
                self.assertEqual(record["target"], target)
                self.assertEqual(record["argv"], list(args))
                self.assertEqual(record["cwd"], str(self.cwd))
                self.assertEqual(record["pid"], self.last_pid)
                self.assertEqual(base64.b64decode(record["stdin"]), kwargs.get("data", b""))
        self.assert_same_judgment_as_loop(result, kwargs.get("launch"))

    def assert_same_judgment_as_loop(self, launched, launch=None):
        """D2(#542): 同じ配布物・道具・環境で、loop.sh の起動時の検査(native_check)が launch.sh と同じ判定をする。
        合格なら同じ 1 本と SHA256SUMS の値を選び、不合格なら同じ文を `ERROR [native]` と終了 20 で出す。
        loop.sh は Linux だけで動き、rust のときだけ検査するので、Mac の組と rust でない設定と、入口の位置の失敗は比べない。"""
        if self.env.get("MOCK_OS") == "Darwin" or self.env.get("DEV_WORKFLOW_ENGINE") != "rust" or launch is not None:
            return
        reason = launched.stderr.decode("utf-8", "replace").split("]", 1)[0].removeprefix("ERROR [")
        if launched.returncode != 0 and reason not in NATIVE_REASONS:
            return
        # 道具の記録は、配布物の外の別のフォルダへ書く(launch.sh の呼び出しと、作るファイルを数えるテストを変えない)。
        with tempfile.TemporaryDirectory(prefix="native-check-") as records:
            env = dict(self.env, MOCK_LOG=str(Path(records) / "tools.jsonl"), MOCK_NATIVE_LOG=str(Path(records) / "native.json"))
            loop = subprocess.run([shutil.which("bash"), "-c", native_check_harness(), "native-check", str(self.bundle)],
                                  cwd=self.cwd, env=env, capture_output=True, timeout=10)
        with self.subTest(loop="native_check"):
            if launched.returncode == 0:
                relative = json.loads(launched.stdout)["target"] + "/dev-workflow"
                digest = hashlib.sha256((self.bundle / relative).read_bytes()).hexdigest()
                self.assertEqual((loop.returncode, loop.stderr), (0, b""))
                self.assertEqual(loop.stdout.decode().splitlines(), [relative, digest, str(self.bundle / relative)])
            else:
                message = launched.stderr.decode("utf-8").split("] ", 1)[1]
                self.assertEqual((loop.returncode, loop.stdout, loop.stderr.decode("utf-8")),
                                 (20, b"", "ERROR [native] " + message))

    def test_posix_syntax_and_executable_mode(self):
        # 作業ツリーのモードは umask で変わる(002 なら 0775、077 なら 0700)。
        # 持ち主の実行ビットと、git の上のモードが 100755 であることを確かめる。
        self.assertTrue(LAUNCH.stat().st_mode & stat.S_IXUSR)
        tracked = subprocess.run(['git', '-C', str(LAUNCH.parent), 'ls-files', '-s', '--', LAUNCH.name],
                                 capture_output=True, text=True, timeout=10)
        if tracked.returncode == 0 and tracked.stdout:
            self.assertTrue(tracked.stdout.startswith('100755 '), tracked.stdout)
        for name, shell in self.shells:
            with self.subTest(shell=name):
                result = subprocess.run([*shell, "-n", str(LAUNCH)], capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_legacy_and_invalid_settings_need_no_bundle_or_tools(self):
        for entry in self.bundle.iterdir():
            if entry != self.launch:
                if entry.is_dir():
                    shutil.rmtree(entry)
                else:
                    entry.unlink()
        shutil.rmtree(self.tools)
        self.tools.mkdir()
        for engine, reason in ((None, "legacy-unavailable"), ("legacy", "legacy-unavailable"),
                               ("", "engine"), ("unknown", "engine"), ("RUST", "engine"),
                               (" rust", "engine"), ("rust\n", "engine")):
            if engine is None:
                self.env.pop("DEV_WORKFLOW_ENGINE", None)
            else:
                self.env["DEV_WORKFLOW_ENGINE"] = engine
            for args in (("probe", "--json"), ("probe", "--self-sha256"), ("--help",),
                         ("--version",), ("unknown",), ()):
                with self.subTest(engine=engine, args=args):
                    self.assert_rejected(2, reason, args)
                    self.assertEqual(self.calls(), [])
                    if reason == "legacy-unavailable":
                        result = self.run_launch(self.shells[0][1], args)
                        self.assertIn(b"DEV_WORKFLOW_ENGINE=rust", result.stderr)

    def prepare_legacy(self):
        legacy = self.bundle.parent.parent / "skills/create-task/scripts/resolve-task-dir.py"
        legacy.parent.mkdir(parents=True, exist_ok=True)
        legacy.write_text(MOCK_NATIVE.replace('"target": str(Path(sys.argv[0]).parent.name)',
                                             '"target": "legacy"'), encoding="utf-8")
        python = self.tools / "python3"
        python.symlink_to(sys.executable)
        self.env["MOCK_ECHO_ARGS"] = "1"
        return legacy

    def test_legacy_preserves_arguments_streams_cwd_pid_and_uses_no_rust_tools(self):
        self.prepare_legacy()
        args = ("", "日本語", "two words", "-leading", "--help", "a\nb")
        data = b"stdin\x00\xff\n"
        for entry in self.bundle.iterdir():
            if entry != self.launch:
                shutil.rmtree(entry) if entry.is_dir() else entry.unlink()
        for entry in self.tools.iterdir():
            if entry.name != "python3":
                entry.unlink()
        installed = self.cwd / "link"
        installed.symlink_to(self.bundle, target_is_directory=True)
        for engine in (None, "legacy"):
            self.env.pop("DEV_WORKFLOW_ENGINE", None)
            if engine is not None:
                self.env["DEV_WORKFLOW_ENGINE"] = engine
            for name, shell in self.shells:
                with self.subTest(engine=engine, shell=name):
                    result = self.run_launch(shell, ("resolve-task-dir", *args), launch=installed / "launch.sh", data=data)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stderr, b"")
                    record = json.loads(result.stdout)
                    self.assertEqual(record["argv"], list(args))
                    self.assertEqual(record["target"], "legacy")
                    self.assertEqual(record["cwd"], str(self.cwd))
                    self.assertEqual(record["pid"], self.last_pid)
                    self.assertEqual(base64.b64decode(record["stdin"]), data)
                    self.assertEqual(self.calls(), [])
        self.assertFalse(list(legacy for legacy in self.root.rglob("__pycache__")))

    def test_legacy_missing_script_or_python_fails_before_start(self):
        legacy = self.prepare_legacy()
        self.env["DEV_WORKFLOW_ENGINE"] = "legacy"
        legacy.unlink()
        self.assert_rejected(1, "legacy-script", ("resolve-task-dir",))
        legacy.write_text("raise AssertionError('must not run')\n")
        (self.tools / "python3").unlink()
        self.assert_rejected(1, "python", ("resolve-task-dir",))
        self.assertEqual(self.calls(), [])

    def test_legacy_failure_and_signal_are_returned_without_restart(self):
        self.prepare_legacy()
        self.env["DEV_WORKFLOW_ENGINE"] = "legacy"
        for status in (1, 2, 23, 127):
            self.env["MOCK_NATIVE_STATUS"] = str(status)
            for name, shell in self.shells:
                with self.subTest(status=status, shell=name):
                    result = self.run_launch(shell, ("resolve-task-dir",))
                    self.assertEqual((result.returncode, result.stdout, result.stderr),
                                     (status, b"native stdout\n", b"native stderr\n"))
                    self.assertEqual(self.calls(), [])
        self.env.pop("MOCK_NATIVE_STATUS")
        self.env["MOCK_NATIVE_SIGNAL"] = str(int(signal.SIGTERM))
        for name, shell in self.shells:
            result = self.run_launch(shell, ("resolve-task-dir",))
            self.assertEqual((result.returncode, result.stdout, result.stderr), (-signal.SIGTERM, b"", b""))

    def test_resolver_engine_selection_and_rust_failure_never_runs_python(self):
        legacy = self.prepare_legacy()
        legacy.write_text("raise AssertionError('legacy must not run')\n")
        for engine, status in (("rust", 23), ("", 2), ("unknown", 2)):
            self.env["DEV_WORKFLOW_ENGINE"] = engine
            self.env["MOCK_NATIVE_STATUS"] = "23"
            for name, shell in self.shells:
                result = self.run_launch(shell, ("resolve-task-dir", "--task-dir=-日本 語"))
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertNotIn(b"AssertionError", result.stderr)
                if engine == "rust":
                    self.assertEqual(json.loads(self.native_log.read_text())["argv"],
                                     ["resolve-task-dir", "--task-dir=-日本 語"])
                else:
                    self.assertEqual(result.stdout, b"")
        self.env["DEV_WORKFLOW_ENGINE"] = "rust"
        (self.bundle / BINARIES[0]).unlink()
        self.assert_rejected(1, "binary", ("resolve-task-dir",))

    # ---- 2 本の bash の旧版(#626) ----

    def prepare_guard(self):
        """旧版の 2 本を置き、入口をリンク越しに起動する準備をする。旧版の枝で使う道具は bash だけ。"""
        folder = self.bundle.parent.parent / "skills/do-task/scripts"
        folder.mkdir(parents=True)
        for command in GUARD_COMMANDS:
            (folder / f"{command}.sh").write_text(MOCK_GUARD, encoding="utf-8")
        (self.tools / "bash").symlink_to(shutil.which("bash"))
        self.guard_log = self.root / "guard.log"
        self.env["MOCK_GUARD_LOG"] = str(self.guard_log)
        self.env["MOCK_ECHO_ARGS"] = "1"
        return folder

    def set_engine(self, engine):
        self.env.pop("DEV_WORKFLOW_ENGINE", None)
        if engine is not None:
            self.env["DEV_WORKFLOW_ENGINE"] = engine

    def run_guard(self, shell, args, **kwargs):
        self.guard_log.unlink(missing_ok=True)
        return self.run_launch(shell, args, **kwargs)

    def test_guard_legacy_gets_physical_path_arguments_stdin_cwd_and_pid(self):
        folder = self.prepare_guard()
        args = ("", "日本語", "two words", "-leading", "--help", "a\nb", "*", "$HOME")
        data = b"stdin\x00\xff\n"
        for entry in self.bundle.iterdir():
            if entry != self.launch:
                shutil.rmtree(entry) if entry.is_dir() else entry.unlink()
        for entry in self.tools.iterdir():
            if entry.name != "bash":
                entry.unlink()
        installed = self.cwd / "link"
        installed.symlink_to(self.bundle, target_is_directory=True)
        self.env["CDPATH"] = str(self.root / "配布 元") + ":/"
        for engine in (None, "legacy"):
            self.set_engine(engine)
            for command in GUARD_COMMANDS:
                for launch in (self.launch, installed / "launch.sh", "link/launch.sh"):
                    for name, shell in self.shells:
                        with self.subTest(engine=engine, command=command, launch=launch, shell=name):
                            result = self.run_guard(shell, (command, *args), launch=launch, data=data)
                            self.assertEqual((result.returncode, result.stdout, result.stderr), (0, data, b""))
                            # 直接の起動と同じ文が出るように、旧版の $0 はリンクを含まない物理パスにする。
                            self.assertEqual(self.guard_log.read_bytes().split(b"\0")[:-1], [
                                os.fsencode(value) for value in (str(folder / f"{command}.sh"), str(self.cwd),
                                                                 str(self.last_pid), "bash", *args)])

    def test_guard_missing_or_unreadable_legacy_and_missing_bash_are_fixed_errors(self):
        folder = self.prepare_guard()
        script_error = "ERROR [legacy-script] 旧版のスクリプトが無いか、読み取れません。\n".encode()
        bash_error = "ERROR [bash] bash がありません。\n".encode()

        def expect(command, message):
            for engine in (None, "legacy"):
                self.set_engine(engine)
                for name, shell in self.shells:
                    with self.subTest(engine=engine, command=command, shell=name):
                        result = self.run_guard(shell, (command, "--help"))
                        self.assertEqual((result.returncode, result.stdout, result.stderr), (1, b"", message))
                        self.assertFalse(self.guard_log.exists())
                        self.assertEqual(self.calls(), [])

        for command in GUARD_COMMANDS:
            script = folder / f"{command}.sh"
            other = GUARD_COMMANDS[1 - GUARD_COMMANDS.index(command)]
            script.unlink()
            expect(command, script_error)
            self.set_engine("legacy")
            self.assertEqual(self.run_guard(self.shells[0][1], (other,)).returncode, 0)     # もう 1 本には効かない
            script.mkdir()
            expect(command, script_error)
            script.rmdir()
            script.symlink_to(self.root / "absent")
            expect(command, script_error)
            script.unlink()
            script.write_text(MOCK_GUARD, encoding="utf-8")
            if os.geteuid() != 0:
                script.chmod(0)
                expect(command, script_error)
                script.chmod(0o644)
        (self.tools / "bash").unlink()
        for command in GUARD_COMMANDS:
            expect(command, bash_error)
            (folder / f"{command}.sh").unlink()
            expect(command, script_error)           # 旧版の確かめが bash の確かめより先

    def test_guard_engine_errors_come_before_every_other_check(self):
        folder = self.prepare_guard()
        for command in GUARD_COMMANDS:
            (folder / f"{command}.sh").unlink()
        (self.tools / "bash").unlink()
        self.manifest.unlink()
        self.env["MOCK_OS"] = "unknown"
        message = "ERROR [engine] DEV_WORKFLOW_ENGINE は未設定・legacy・rust のいずれかにしてください。\n".encode()
        for engine in ("", "unknown", "RUST", " legacy", "rust\n"):
            self.set_engine(engine)
            for command in GUARD_COMMANDS:
                for name, shell in self.shells:
                    with self.subTest(engine=engine, command=command, shell=name):
                        result = self.run_guard(shell, (command,))
                        self.assertEqual((result.returncode, result.stdout, result.stderr), (2, b"", message))
                        self.assertEqual(self.calls(), [])
        # 似た名前は旧版の 2 本にしない。
        self.set_engine("legacy")
        for unknown in ("diff-snapshot.sh", "implement-guard ", "Diff-Snapshot", "../diff-snapshot", "implement-agent"):
            self.assert_rejected(2, "legacy-unavailable", (unknown,))

    def test_guard_legacy_status_and_signal_are_returned(self):
        self.prepare_guard()
        for engine in (None, "legacy"):
            self.set_engine(engine)
            for command in GUARD_COMMANDS:
                for name, shell in self.shells:
                    with self.subTest(engine=engine, command=command, shell=name):
                        for status in (1, 2, 20, 33, 127):
                            self.env["MOCK_NATIVE_STATUS"] = str(status)
                            result = self.run_guard(shell, (command,), data=b"out\n")
                            self.assertEqual((result.returncode, result.stdout, result.stderr),
                                             (status, b"out\n", b"legacy stderr\n"))
                        del self.env["MOCK_NATIVE_STATUS"]
                        self.env["MOCK_NATIVE_SIGNAL"] = str(int(signal.SIGTERM))
                        result = self.run_guard(shell, (command,))
                        self.assertEqual((result.returncode, result.stdout, result.stderr), (-signal.SIGTERM, b"", b""))
                        del self.env["MOCK_NATIVE_SIGNAL"]

    def test_guard_rust_gets_the_command_name_and_never_runs_legacy(self):
        self.prepare_guard()
        self.set_engine("rust")
        args = ("", "two words", "日本語", "--help", "a\nb")
        for command in GUARD_COMMANDS:
            self.assert_started(args=(command, *args), data=b"stdin\x00\xff\n")
            for status in (1, 20, 33, 126, 127):
                self.env["MOCK_NATIVE_STATUS"] = str(status)
                for name, shell in self.shells:
                    with self.subTest(command=command, status=status, shell=name):
                        result = self.run_guard(shell, (command,))
                        self.assertEqual((result.returncode, result.stdout, result.stderr),
                                         (status, b"native stdout\n", b"native stderr\n"))
                        self.assertFalse(self.guard_log.exists())
                del self.env["MOCK_NATIVE_STATUS"]
        target = self.bundle / BINARIES[0]
        target.write_bytes(target.read_bytes() + b"\n# changed\n")
        for reason in ("hash-mismatch", "binary"):
            for command in GUARD_COMMANDS:
                self.assert_rejected(1, reason, (command,))
                self.assertFalse(self.guard_log.exists())
            target.unlink(missing_ok=True)

    def test_guard_rust_stops_before_start_when_output_is_closed(self):
        self.prepare_guard()
        output = "ERROR [stdio] 標準出力が閉じています。開いた状態で起動してください。\n".encode()
        cases = ((">&-", 1, b"", output), ("2>&-", 1, b"", b""), (">&- 2>&-", 1, b"", b""))

        def run_closed(shell, command, redirect):
            self.guard_log.unlink(missing_ok=True)
            return self.run_launch(["/bin/sh", "-c", f'exec "$@" {redirect}', "closed", *shell], (command,))

        # 標準エラーへ書けなければ 9 で終わる実行ファイル。
        self.write_executable(self.bundle / BINARIES[0], ': > "$MOCK_NATIVE_LOG"\necho x >&2 || exit 9\nexit 0\n',
                              interpreter=shutil.which("bash"))
        self.write_manifest()
        for name, shell in self.shells:
            # bash は、閉じた 2 番に入口のファイル自身を(読み取りだけで)開く。入口は、そのときも閉じていたと見なす。
            for command in GUARD_COMMANDS:
                self.set_engine("rust")
                for os_name in ("Linux", "unknown"):        # OS の検査より先に止まる
                    self.env["MOCK_OS"] = os_name
                    for redirect, code, stdout, stderr in cases:
                        with self.subTest(shell=name, command=command, os=os_name, redirect=redirect):
                            result = run_closed(shell, command, redirect)
                            self.assertEqual((result.returncode, result.stdout, result.stderr), (code, stdout, stderr))
                            self.assertFalse(self.native_log.exists())
                            self.assertEqual(self.calls(), [])
                self.env["MOCK_OS"] = "Linux"
                # 旧版の枝では確かめない(旧版が、今までどおりに自分で止まる)。
                self.set_engine("legacy")
                for redirect, *_ in cases:
                    with self.subTest(shell=name, command=command, engine="legacy", redirect=redirect):
                        run_closed(shell, command, redirect)
                        self.assertTrue(self.guard_log.exists())
            # ほかのコマンドの動きは変えない。
            self.set_engine("rust")
            self.assertNotIn(b"[stdio]", run_closed(shell, "--version", ">&-").stderr)

    def test_guard_exported_names_are_not_changed_for_the_started_program(self):
        self.prepare_guard()
        record = self.root / "started.env"
        self.env["MOCK_GUARD_ENV"] = str(record)
        self.env.update({name: f"利用者の {name}" for name in GUARD_USER_NAMES})
        # 実行ファイルの側も同じ記録を書くようにする。
        self.write_executable(self.bundle / BINARIES[0], MOCK_GUARD.split("\n", 1)[1], interpreter=shutil.which("bash"))
        self.write_manifest()
        for engine in (None, "legacy", "rust"):
            self.set_engine(engine)
            for command in GUARD_COMMANDS:
                for name, shell in self.shells:
                    with self.subTest(engine=engine, command=command, shell=name):
                        record.unlink(missing_ok=True)
                        result = self.run_guard(shell, (command,))
                        self.assertEqual((result.returncode, result.stderr), (0, b""))
                        seen = dict(item.split("=", 1) for item in record.read_text(encoding="utf-8").split("\0") if item)
                        self.assertEqual({key: seen.get(key) for key in self.env}, self.env)
                        self.assertEqual([key for key in seen if key.startswith("dwl_")], [])

    def test_all_supported_os_cpu_pairs_and_commands(self):
        for os_name, cpu, target in (("Linux", "x86_64", "linux-x86_64"),
                                     ("Linux", "aarch64", "linux-arm64"),
                                     ("Linux", "arm64", "linux-arm64"),
                                     ("Darwin", "x86_64", "macos-universal"),
                                     ("Darwin", "arm64", "macos-universal")):
            self.env.update(MOCK_OS=os_name, MOCK_CPU=cpu)
            for args in (("--version",), ("--help",), ("probe", "--json"), ("probe", "--self-sha256")):
                with self.subTest(os=os_name, cpu=cpu, args=args):
                    self.assert_started(target, args)

    def test_unknown_os_cpu_and_unreadable_identity(self):
        for os_name, cpu in (("FreeBSD", "x86_64"), ("Windows_NT", "arm64"), ("", "x86_64"),
                             ("Linux", "i686"), ("Linux", "riscv64"), ("Linux", ""),
                             ("Darwin", "aarch64"), ("Darwin", "ppc64")):
            with self.subTest(os=os_name, cpu=cpu):
                self.env.update(MOCK_OS=os_name, MOCK_CPU=cpu)
                self.assert_rejected(reason="platform")
                self.assertEqual(self.hashes(), [])
        self.env.update(MOCK_OS="Linux", MOCK_CPU="x86_64")
        for key in ("MOCK_OS_STATUS", "MOCK_CPU_STATUS"):
            with self.subTest(key=key):
                self.env[key] = "1"
                self.assert_rejected(reason="platform")
                del self.env[key]
        (self.tools / "uname").unlink()
        self.assert_rejected(reason="platform")

    def test_linux_minimum_and_release_suffixes(self):
        for version in ("5.6", "5.6.0", "5.6.0-rc1", "5.6.0+", "5.15.0-1092-azure",
                        "6.0.0", "12.1.0", "05.06.000"):
            with self.subTest(version=version):
                self.env["MOCK_RELEASE"] = version
                self.assert_started()
        for version in ("5.5.999", "4.99.0", "5", "", "unknown", "5.6oops", "5.6.0\n4.0.0",
                        " 6.0.0", "6.0.0\r", "6..1", "6.a", "-6.1", "6.0;exit 0"):
            with self.subTest(version=version):
                self.env["MOCK_RELEASE"] = version
                self.assert_rejected(reason="os-version")
                self.assertEqual(self.hashes(), [])
        self.env.update(MOCK_RELEASE="6.0.0", MOCK_RELEASE_STATUS="1")
        self.assert_rejected(reason="os-version")

    def test_macos_minimum_and_unreadable_version(self):
        self.env["MOCK_OS"] = "Darwin"
        for version in ("11", "11.0", "11.0.1", "12.1.0", "26.0", "011.00"):
            with self.subTest(version=version):
                self.env["MOCK_MACOS"] = version
                self.assert_started("macos-universal")
        for version in ("10.15.7", "10.16", "9.99.99", "", "unknown", "11x", "11.0-beta",
                        "11.0\n10.15", "11..1", " 11.0", "11.0\r"):
            with self.subTest(version=version):
                self.env["MOCK_MACOS"] = version
                self.assert_rejected(reason="os-version")
        self.env.update(MOCK_MACOS="11.0", MOCK_MACOS_STATUS="1")
        self.assert_rejected(reason="os-version")
        (self.tools / "sw_vers").unlink()
        self.assert_rejected(reason="os-version")

    def test_first_hash_choice_and_stdin_only(self):
        for os_name, tool, target in (("Linux", "sha256sum", BINARIES[0]),
                                      ("Darwin", "shasum", BINARIES[2])):
            with self.subTest(os=os_name):
                self.env["MOCK_OS"] = os_name
                self.assert_started(target.split("/")[0])
                calls = self.hashes()
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0]["tool"], tool)
                self.assertEqual(calls[0]["args"], [] if tool == "sha256sum" else ["-a", "256"])
                self.assertEqual(calls[0]["input_sha256"], hashlib.sha256((self.bundle / target).read_bytes()).hexdigest())

    def test_openssl_is_the_only_alternative_on_both_os(self):
        for os_name, first, target in (("Linux", "sha256sum", "linux-x86_64"),
                                       ("Darwin", "shasum", "macos-universal")):
            with self.subTest(os=os_name):
                self.env["MOCK_OS"] = os_name
                (self.tools / first).unlink()
                for prefix in ("SHA256(stdin)= ", "SHA2-256(stdin)= "):
                    self.env["MOCK_OPENSSL_PREFIX"] = prefix
                    self.assert_started(target)
                    self.assertEqual([call["tool"] for call in self.hashes()], ["openssl"])
                    self.assertEqual(self.hashes()[0]["args"], ["dgst", "-sha256"])
                self.write_executable(self.tools / first, MOCK_TOOL)

    def hash_configurations(self):
        return (("Linux", "sha256sum", "linux-x86_64"),
                ("Darwin", "shasum", "macos-universal"),
                ("Linux", "openssl", "linux-x86_64"),
                ("Darwin", "openssl", "macos-universal"))

    def configure_hash(self, os_name, tool):
        self.env["MOCK_OS"] = os_name
        for name in ("sha256sum", "shasum", "openssl"):
            self.write_executable(self.tools / name, MOCK_TOOL)
        if tool == "openssl":
            (self.tools / ("sha256sum" if os_name == "Linux" else "shasum")).unlink()

    def test_uppercase_hash_output_is_normalized(self):
        self.env["MOCK_HASH_UPPER"] = "1"
        for os_name, tool, target in self.hash_configurations():
            with self.subTest(os=os_name, tool=tool):
                self.configure_hash(os_name, tool)
                self.assert_started(target)

    def test_hash_failure_does_not_try_another_tool_or_legacy(self):
        self.env["MOCK_HASH_STATUS"] = "7"
        for os_name, tool, _ in self.hash_configurations():
            with self.subTest(os=os_name, tool=tool):
                self.configure_hash(os_name, tool)
                self.assert_rejected(reason="hash")
                self.assertEqual([call["tool"] for call in self.hashes()], [tool])

    def test_malformed_hash_output_is_not_executed(self):
        marker = self.cwd / "interpreted"
        for os_name, tool, target in self.hash_configurations():
            self.configure_hash(os_name, tool)
            digest = hashlib.sha256((self.bundle / target / "dev-workflow").read_bytes()).hexdigest()
            valid = "SHA256(stdin)= " + digest if tool == "openssl" else digest + "  -"
            cases = ("", "\n", "z" * 64, digest[:63], "0" + digest, valid + " extra\n",
                     valid + "\nextra\n", valid + "\n\n", "\r" + valid + "\n",
                     "$(printf executed > interpreted)\n", "`printf executed > interpreted`\n",
                     "SHA256(file)= " + digest + "\n", digest + "  file\n")
            for output in cases:
                with self.subTest(os=os_name, tool=tool, output=output):
                    self.env["MOCK_HASH_OUTPUT"] = output
                    self.assert_rejected(reason="hash")
                    self.assertEqual([call["tool"] for call in self.hashes()], [tool])
                    self.assertFalse(marker.exists())

    def test_missing_hash_tools_does_not_use_other_os_tool(self):
        (self.tools / "openssl").unlink()
        for os_name, first in (("Linux", "sha256sum"), ("Darwin", "shasum")):
            with self.subTest(os=os_name):
                self.env["MOCK_OS"] = os_name
                (self.tools / first).unlink()
                self.assert_rejected(reason="hash-tool")
                self.assertEqual(self.hashes(), [])
                self.write_executable(self.tools / first, MOCK_TOOL)

    def test_hash_output_rejects_invalid_bytes_and_accepts_no_final_newline(self):
        for os_name, tool, target in self.hash_configurations():
            self.configure_hash(os_name, tool)
            digest = hashlib.sha256((self.bundle / target / "dev-workflow").read_bytes()).hexdigest()
            valid = ("SHA256(stdin)= " + digest if tool == "openssl" else digest + "  -").encode()
            self.env["MOCK_HASH_BYTES"] = valid.hex()
            self.assert_started(target)
            for output in (b"\x00" + valid + b"\n", valid + b"\x00\n", b"\xff" + valid + b"\n",
                           valid[:32] + b"\x00" + valid[32:] + b"\n"):
                with self.subTest(os=os_name, tool=tool, output=output):
                    self.env["MOCK_HASH_BYTES"] = output.hex()
                    self.assert_rejected(reason="hash")

    def test_missing_changed_and_nonexecutable_selected_binary(self):
        target = self.bundle / BINARIES[0]
        original = target.read_bytes()
        target.unlink()
        self.assert_rejected(reason="binary")
        target.mkdir()
        self.assert_rejected(reason="binary")
        target.rmdir()
        os.mkfifo(target)
        target.chmod(0o755)
        self.assert_rejected(reason="binary")
        target.unlink()
        target.write_bytes(original)
        target.chmod(0o644)
        self.assert_rejected(reason="binary")
        target.chmod(0o755)
        target.write_bytes(original + b"\n# changed\n")
        self.assert_rejected(reason="hash-mismatch")

    @unittest.skipIf(os.geteuid() == 0, "root はファイルの読み取り権限を迂回する")
    def test_unreadable_selected_binary_and_manifest_are_rejected(self):
        target = self.bundle / BINARIES[0]
        target.chmod(0o111)
        self.assert_rejected(reason="hash")
        target.chmod(0o755)
        self.manifest.chmod(0o000)
        self.assert_rejected(reason="manifest")

    def test_hash_mismatch_on_all_selected_targets(self):
        for os_name, cpu, relative in (("Linux", "x86_64", BINARIES[0]),
                                       ("Linux", "arm64", BINARIES[1]),
                                       ("Darwin", "arm64", BINARIES[2])):
            with self.subTest(target=relative):
                self.env.update(MOCK_OS=os_name, MOCK_CPU=cpu)
                target = self.bundle / relative
                target.write_bytes(target.read_bytes() + b"\n# changed\n")
                self.assert_rejected(reason="hash-mismatch")

    def test_only_selected_binary_is_read_and_build_info_is_not_required(self):
        for name in BINARIES[1:]:
            (self.bundle / name).unlink()
        self.assert_started()
        (self.bundle / "build-info.json").write_text("not JSON", encoding="utf-8")
        self.assert_started()

    def test_missing_and_nonregular_manifest(self):
        self.manifest.unlink()
        self.assert_rejected(reason="manifest")
        self.manifest.mkdir()
        self.assert_rejected(reason="manifest")
        self.manifest.rmdir()
        os.mkfifo(self.manifest)
        self.assert_rejected(reason="manifest")

    def test_manifest_requires_exact_three_lines(self):
        data = self.manifest.read_bytes()
        lines = data.splitlines(keepends=True)
        cases = [b"", data[:-1], data + b"\n", data.replace(b"\n", b"\r\n"),
                 data.replace(b"  ", b" "), data.replace(b"  ", b"\t"),
                 data.replace(b"  ", b" *"), data.replace(lines[0][:64], lines[0][:64].upper()),
                 b"".join(reversed(lines)), data + lines[0], b"".join(lines[:2]),
                 lines[0] + lines[0] + lines[2], b"\xef\xbb\xbf" + data, b"\xff" + data,
                 b"g" + data[1:], b"\x00" + data, data + b"\x00", b"\x00" + data[1:],
                 data.replace(b"linux-x86_64", b"linux-x86_6\x00"), data.replace(b"\n", b"\x00", 1)]
        for path in (b"/linux-x86_64/dev-workflow", b"../linux-x86_64/dev-workflow",
                     b"other/dev-workflow", b"./linux-x86_64/dev-workflow",
                     b"linux-x86_64/../dev-workflow", b"$(printf executed > interpreted)"):
            cases.append(data.replace(BINARIES[0].encode(), path))
        for invalid in cases:
            with self.subTest(value=invalid):
                self.manifest.write_bytes(invalid)
                self.assert_rejected(reason="manifest")
                self.assertEqual(self.hashes(), [])
                self.assertFalse((self.cwd / "interpreted").exists())

    def test_manifest_symlink_including_dangling_is_rejected(self):
        outside = self.root / "outside-sums"
        self.manifest.rename(outside)
        for destination in (outside, self.root / "absent"):
            with self.subTest(destination=destination):
                self.manifest.symlink_to(destination)
                self.assert_rejected(reason="manifest")
                self.assertEqual(self.hashes(), [])
                self.manifest.unlink()

    def test_binary_and_intermediate_directory_symlinks_are_rejected(self):
        for relative in BINARIES:
            for directory in (False, True):
                path = self.bundle / relative
                if directory:
                    path = path.parent
                outside = self.root / "outside"
                path.rename(outside)
                for destination in (outside, self.root / "absent"):
                    with self.subTest(relative=relative, directory=directory, destination=destination):
                        path.symlink_to(destination, target_is_directory=directory)
                        self.assert_rejected(reason="symlink")
                        self.assertEqual(self.hashes(), [])
                        path.unlink()
                outside.rename(path)

    def test_setup_style_bundle_symlink_and_relative_path_ignore_cdpath(self):
        installed = self.cwd / "導入 先" / "bin" / "dev-workflow"
        installed.parent.mkdir(parents=True)
        installed.symlink_to(self.bundle, target_is_directory=True)
        self.env["CDPATH"] = str(self.root / "配布 元") + ":/"
        self.assert_started(launch=installed / "launch.sh")
        self.assert_started(launch=(installed / "launch.sh").relative_to(self.cwd))
        local = self.cwd / "local"
        local.symlink_to(self.bundle, target_is_directory=True)
        self.assert_started(launch="local/launch.sh")
        self.cwd = self.bundle
        self.assert_started(launch="launch.sh")

    def test_arguments_stdin_and_cwd_are_preserved_by_exec(self):
        self.env["MOCK_ECHO_ARGS"] = "1"
        args = ("", "two words", "日本語", "*", "--option=value", "a\nb", "a'b", "$HOME", "a\\b")
        self.assert_started(args=args, data=b"stdin\x00\xff\nsecond line\n")

    def test_native_invalid_arguments_are_returned_unchanged(self):
        cases = ((), ("unknown",), ("--version", "--help"), ("--help", "extra"), ("probe",),
                 ("probe", "--json", "--self-sha256"), ("probe", "--json", "--json"),
                 ("probe", "--unknown"), ("probe", "positional"))
        for args in cases:
            for name, shell in self.shells:
                with self.subTest(args=args, shell=name):
                    result = self.run_launch(shell, args)
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(result.stdout, b"")
                    self.assertEqual(result.stderr, b"ERROR [usage] mock native\n")
                    self.assertEqual(json.loads(self.native_log.read_text())["argv"], list(args))

    def test_native_stdout_stderr_and_failure_are_preserved(self):
        for code in (1, 2, 23, 127):
            self.env["MOCK_NATIVE_STATUS"] = str(code)
            for name, shell in self.shells:
                with self.subTest(code=code, shell=name):
                    result = self.run_launch(shell)
                    self.assertEqual(result.returncode, code)
                    self.assertEqual(result.stdout, b"native stdout\n")
                    self.assertEqual(result.stderr, b"native stderr\n")
                    self.assertEqual(json.loads(self.native_log.read_text())["pid"], self.last_pid)
                    self.assertEqual(len(self.hashes()), 1)

    def test_signal_reaches_exec_process(self):
        self.env["MOCK_NATIVE_SIGNAL"] = str(int(signal.SIGTERM))
        for name, shell in self.shells:
            with self.subTest(shell=name):
                result = self.run_launch(shell)
                self.assertEqual(result.returncode, -signal.SIGTERM)
                self.assertEqual(result.stdout, b"")
                self.assertEqual(result.stderr, b"")

    def test_test_binary_and_profile_do_not_select_another_executable(self):
        external = self.root / "external"
        self.write_executable(external, "raise AssertionError('must not execute')\n")
        self.env["DEV_WORKFLOW_TEST_NATIVE_BINARY"] = str(external)
        profile = self.cwd / ".claude" / "project-profile.yml"
        profile.parent.mkdir()
        profile.write_text("DEV_WORKFLOW_ENGINE: legacy\ninvalid: [\n", encoding="utf-8")
        self.assert_started()
        self.env.pop("DEV_WORKFLOW_ENGINE")
        self.assert_rejected(2, "legacy-unavailable")
        self.assertEqual(self.calls(), [])

    def test_launch_creates_no_files_and_does_not_modify_bundle(self):
        before = {str(path.relative_to(self.root)): (stat.S_IMODE(path.stat().st_mode), path.read_bytes())
                  for path in self.root.rglob("*") if path.is_file() and not path.is_symlink()}
        self.assert_started()
        after = {str(path.relative_to(self.root)): (stat.S_IMODE(path.stat().st_mode), path.read_bytes())
                 for path in self.root.rglob("*") if path.is_file() and not path.is_symlink()
                 and path not in (self.log, self.native_log)}
        self.assertEqual(before, after)


class NativeDistributionLaunchTests(unittest.TestCase):
    """配布した 3 本を必須にし、実行中の OS と CPU の 1 本を入口から起動する。"""

    def test_repository_distribution_runs_all_four_commands(self):
        bundle = LAUNCH.parent
        required = (*BINARIES, "launch.sh", "SHA256SUMS", "build-info.json")
        missing = [name for name in required if not (bundle / name).is_file()]
        self.assertEqual(missing, [], f"配布物が欠けています: {missing}")
        for name in required:
            path = bundle / name
            self.assertFalse(path.is_symlink(), name)
            self.assertFalse(path.parent.is_symlink(), name)
            executable = name in (*BINARIES, "launch.sh")
            self.assertEqual(bool(path.stat().st_mode & 0o111), executable, name)
            if executable:
                self.assertTrue(os.access(path, os.X_OK), name)

        expected_os = {"Linux": "linux", "Darwin": "macos"}.get(platform.system())
        expected_arch = {"x86_64": "x86_64", "aarch64": "aarch64", "arm64": "aarch64"}.get(platform.machine())
        self.assertIsNotNone(expected_os, "検査対象でない OS です")
        self.assertIsNotNone(expected_arch, "検査対象でない CPU です")
        selected = ("macos-universal/dev-workflow" if expected_os == "macos" else
                    "linux-x86_64/dev-workflow" if expected_arch == "x86_64" else
                    "linux-arm64/dev-workflow")
        hashes = {name: hashlib.sha256((bundle / name).read_bytes()).hexdigest() for name in BINARIES}
        self.assertEqual((bundle / "SHA256SUMS").read_bytes(),
                         "".join(f"{hashes[name]}  {name}\n" for name in BINARIES).encode())
        metadata = json.loads((bundle / "build-info.json").read_text(encoding="utf-8"))
        self.assertEqual(metadata["schema_version"], 1)
        self.assertCountEqual(metadata["artifacts"],
                              [{"path": name, "sha256": hashes[name]} for name in BINARIES])

        def snapshot(root):
            return {path.relative_to(root).as_posix():
                    (stat.S_IMODE(path.stat().st_mode),
                     hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None)
                    for path in root.rglob("*")}

        before_bundle = snapshot(bundle)
        with tempfile.TemporaryDirectory(prefix="native-distribution-launch-") as temporary:
            cwd = Path(temporary)
            (cwd / "unchanged").write_bytes(b"before\0\n")
            before_cwd = snapshot(cwd)
            env = dict(os.environ, DEV_WORKFLOW_ENGINE="rust")
            outputs = {}
            for args in (("--version",), ("--help",), ("probe", "--json"), ("probe", "--self-sha256")):
                with self.subTest(args=args):
                    result = subprocess.run(["sh", str(LAUNCH), *args], cwd=cwd, env=env,
                                            stdin=subprocess.DEVNULL, capture_output=True, timeout=15)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stderr, b"")
                    self.assertEqual(snapshot(cwd), before_cwd)
                    self.assertEqual(snapshot(bundle), before_bundle)
                    outputs[args] = result.stdout
            self.assertEqual(len(outputs), 4, "4 コマンドすべての成功が必要です")

        raw = outputs[("probe", "--json")]
        self.assertTrue(raw.endswith(b"\n"))
        self.assertEqual(raw.count(b"\n"), 1)
        info = json.loads(raw)
        self.assertEqual(set(info), {"schema_version", "ok", "os", "arch", "native_version",
                                     "source_input_sha256", "rustc"})
        self.assertIs(type(info["schema_version"]), int)
        self.assertEqual(info["schema_version"], 1)
        self.assertIs(info["ok"], True)
        self.assertEqual((info["os"], info["arch"]), (expected_os, expected_arch))
        self.assertEqual(info["source_input_sha256"], metadata["source_input_sha256"])
        self.assertRegex(info["source_input_sha256"], r"\A[0-9a-f]{64}\Z")
        self.assertEqual(info["rustc"], metadata["rustc"])
        self.assertRegex(info["rustc"], r"\Arustc [^\r\n]+\Z")
        self.assertRegex(info["native_version"], r"\A\d+\.\d+\.\d+\Z")
        expected_version = (f"dev-workflow {info['native_version']} "
                            f"(source_input_sha256: {info['source_input_sha256']})\n").encode()
        self.assertEqual(outputs[("--version",)], expected_version)
        self.assertTrue(outputs[("--help",)].endswith(b"\n"))
        for command in (b"--version", b"--help", b"probe --json", b"probe --self-sha256", b"diff-snapshot",
                        b"implement-guard"):
            self.assertIn(command, outputs[("--help",)])
        self.assertEqual(outputs[("probe", "--self-sha256")], hashes[selected].encode() + b"\n")


if __name__ == "__main__":
    unittest.main()
