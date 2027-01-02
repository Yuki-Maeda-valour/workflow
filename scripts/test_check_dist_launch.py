"""小さな sh の配布入口で、起動検査の成功と検査漏れを確かめる。"""

import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import check_dist_launch as checker


LEGACY_FILES = ("loop-state.py", "environment-guard.py", "loop.sh")
PLUGIN = checker.ROOT / "plugins/dev-workflow"
# 偽の入口の、#626 の 2 コマンドと #574 の入力の枝。rust では Rust の代わりに本物の旧版を起動する(固定の期待は旧版と同じ)。
# 未設定・legacy では、本物の入口と同じく、入口の隣の <名前>.sh を物理パスで起動する。
GUARD_BRANCHES = """case "${{DEV_WORKFLOW_ENGINE-unset}}:${{1-}}" in
  rust:implement-guard|rust:diff-snapshot) name=$1; shift; exec bash {do}/"$name.sh" "$@" ;;
  *:implement-guard|*:diff-snapshot)
    root=$(cd -P "${{0%/*}}/../.." && pwd -P); name=$1; shift
    exec bash "$root/skills/do-task/scripts/$name.sh" "$@" ;;
  rust:loop-state) if [ "${{2-}}" = snapshot ]; then shift; exec {python} -B {ship}/loop-state.py "$@"; fi ;;
esac""".format(do=shlex.quote(str(PLUGIN / checker.DO_SCRIPTS)), ship=shlex.quote(str(PLUGIN / checker.SHIP_SCRIPTS)),
               python=shlex.quote(sys.executable))


class DistLaunchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 旧版の使い方は、パスによらない(argparse はファイル名だけを出す)。本物の 3 ファイルで 1 回だけ作る。
        cls.legacy_help = {}
        env = {key: value for key, value in os.environ.items() if key != "DEV_WORKFLOW_ENGINE"}
        for name in checker.NATIVE_COMMANDS:
            result = subprocess.run(checker.legacy_help(checker.ROOT / "plugins/dev-workflow", name), cwd="/",
                                    env=dict(env, COLUMNS="80"), stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
            if (result.returncode, result.stderr) != (0, b""):
                raise AssertionError(f"旧版の使い方を作れない: {name}: {result.stderr!r}")
            cls.legacy_help[name] = result.stdout.decode("utf-8")

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="dist-launch-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "配布 元"
        self.bundle = self.root / checker.BUNDLE
        self.bundle.mkdir(parents=True)
        self.launch = self.bundle / "launch.sh"
        self.log = self.root / "calls.log"
        self.tool_log = self.root / "tools.log"
        self.tools = self.root / "tools"
        self.tools.mkdir()
        self.manifest = self.bundle / "SHA256SUMS"
        self.hashes = {}
        for relative in checker.BINARIES:
            binary = self.bundle / relative
            binary.parent.mkdir()
            binary.write_bytes(("fake binary: " + relative + "\n").encode())
            binary.chmod(0o755)
            self.hashes[relative] = hashlib.sha256(binary.read_bytes()).hexdigest()
        self.manifest.write_text("".join(f"{digest}  {name}\n" for name, digest in self.hashes.items()), encoding="ascii")
        # D2 の 3 コマンドの旧版の使い方は、検査する plugin の中の旧版の字面から作る(本物の 3 ファイルをコピーする)。
        scripts = self.root / "plugins/dev-workflow" / checker.SHIP_SCRIPTS
        scripts.mkdir(parents=True)
        for name in LEGACY_FILES:
            shutil.copyfile(PLUGIN / checker.SHIP_SCRIPTS / name, scripts / name)
        # D3 の 2 コマンドの使い方の期待も、検査する plugin の中の旧版の字面から作る。
        scripts = self.root / "plugins/dev-workflow" / checker.DO_SCRIPTS
        scripts.mkdir(parents=True)
        for name in checker.GUARD_COMMANDS:
            shutil.copyfile(PLUGIN / checker.DO_SCRIPTS / f"{name}.sh", scripts / f"{name}.sh")
        self.configure("linux", "x86_64", checker.BINARIES[0])
        self.env = mock.patch.dict(os.environ, {
            "PATH": str(self.tools) + os.pathsep + os.environ.get("PATH", os.defpath),
            # 検査器が未設定の検査時に、親から受け取った rust を取り除くかも見る。
            "DEV_WORKFLOW_ENGINE": "rust",
        })
        self.env.start()
        self.addCleanup(self.env.stop)

    def configure(self, os_name, arch, relative):
        self.info = {"schema_version": 1, "ok": True, "os": os_name, "arch": arch,
                     "native_version": "0.1.0", "source_input_sha256": "a" * 64,
                     "rustc": "rustc 1.99.1 (fixture)"}
        self.outputs = {
            ("--version",): f"dev-workflow 0.1.0 (source_input_sha256: {'a' * 64})\n",
            ("--help",): ("Usage:\n  --version\n  --help\n  probe --json\n  probe --self-sha256\n"
                          "  loop-state COMMAND\n  environment-guard COMMAND\n  environment-guard-held COMMAND\n"
                          "  implement-guard COMMAND [ARGS...]\n  diff-snapshot [ARGS...]\n"),
            ("probe", "--json"): json.dumps(self.info) + "\n",
            ("probe", "--self-sha256"): self.hashes[relative] + "\n",
        }
        self.responses = {}
        for args, output in self.outputs.items():
            self.responses["rust", args] = (0, output, "")
            for engine in ("unset", "legacy"):
                self.responses[engine, args] = (2, "", "ERROR [legacy-unavailable] DEV_WORKFLOW_ENGINE=rust\n")
        for name in checker.NATIVE_COMMANDS:
            self.responses["rust", (name, "--help")] = (0, self.legacy_help[name], "")
            for engine in ("unset", "legacy"):
                self.responses[engine, (name, "--help")] = (2, "", "ERROR [legacy-unavailable] DEV_WORKFLOW_ENGINE=rust\n")
        self.write_launch()

    def write_launch(self):
        lines = ["#!/bin/sh", "set -eu",
                 "printf '%s|%s|%s\\n' \"${DEV_WORKFLOW_ENGINE-unset}\" \"$*\" \"$PWD\" >> " + shlex.quote(str(self.log)),
                 'if [ "${1-}" = resolve-task-dir ]; then',
                 '  shift',
                 '  exec ' + shlex.quote(sys.executable) + ' -B ' + shlex.quote(str(checker.ROOT / "plugins/dev-workflow/skills/create-task/scripts/resolve-task-dir.py")) + ' "$@"',
                 'fi',
                 GUARD_BRANCHES,
                 'case "${DEV_WORKFLOW_ENGINE-unset}:$*" in']
        for (engine, args), (status, stdout, stderr) in self.responses.items():
            lines.extend([
                f"  {shlex.quote(engine + ':' + ' '.join(args))})",
                "    printf '%s' " + shlex.quote(stdout),
                "    printf '%s' " + shlex.quote(stderr) + " >&2",
                f"    exit {status} ;;",
            ])
        lines.extend(["  *) exit 91 ;;", "esac", ""])
        self.launch.write_text("\n".join(lines), encoding="utf-8")
        self.launch.chmod(0o755)

    def run_check(self, system="Linux", machine="x86_64"):
        with mock.patch.object(checker.platform, "system", return_value=system), \
                mock.patch.object(checker.platform, "machine", return_value=machine):
            return checker.check_dist_launch(self.root)

    def assert_rejected(self, pattern, system="Linux", machine="x86_64"):
        with self.assertRaisesRegex((ValueError, OSError), pattern):
            self.run_check(system, machine)

    def mac_tools(self, architectures="x86_64 arm64\n", lipo_status=0, codesign_status=0):
        binary = str(self.bundle / checker.BINARIES[2])
        for name, args, output, status in (
            ("lipo", ["-archs", binary], architectures, lipo_status),
            ("codesign", ["--verify", "--strict", "--all-architectures", binary], "", codesign_status),
        ):
            lines = ["#!/bin/sh", f'[ "$#" -eq {len(args)} ] || exit 99']
            lines.extend(f'[ "${index}" = {shlex.quote(arg)} ] || exit 99' for index, arg in enumerate(args, 1))
            lines.extend(["printf '%s\\n' " + shlex.quote(name) + " >> " + shlex.quote(str(self.tool_log)),
                          "printf '%s' " + shlex.quote(output), f"exit {status}", ""])
            path = self.tools / name
            path.write_text("\n".join(lines), encoding="utf-8")
            path.chmod(0o755)

    def test_linux_targets_and_all_engine_command_combinations(self):
        for machine, arch, relative in (
            ("x86_64", "x86_64", checker.BINARIES[0]),
            ("aarch64", "aarch64", checker.BINARIES[1]),
            ("arm64", "aarch64", checker.BINARIES[1]),
        ):
            with self.subTest(machine=machine):
                self.configure("linux", arch, relative)
                self.log.unlink(missing_ok=True)
                result = self.run_check(machine=machine)
                self.assertEqual(result["self_sha256"], self.hashes[relative])
                self.assertEqual(result["binary"], relative)
                self.assertEqual(self.log.read_text().splitlines()[:12], [
                    f"{engine}|{' '.join(args)}|{self.root.resolve()}"
                    for engine in ("rust", "unset", "legacy") for args in checker.COMMANDS
                ])
                resolver_calls = self.log.read_text().splitlines()[12:27]
                self.assertEqual(len(resolver_calls), 15)
                # D2 の 3 コマンド: rust・未設定・legacy の順に 1 回ずつ。旧版の使い方は配布入口を経ずに比べる。
                self.assertEqual(self.log.read_text().splitlines()[27:36], [
                    f"{engine}|{name} --help|/" for name in checker.NATIVE_COMMANDS for engine in ("rust", "unset", "legacy")])
                self.assertEqual(result["native_cases"], 9)
                # D3 の 2 コマンドの rust の 9 件と、#574 の 3 件。間に、未設定・legacy の受け渡しの 8 件
                # (引数に改行が 1 つあるので 2 行ずつ)がある。
                rest = self.log.read_text().splitlines()[36:]
                self.assertEqual([line.split("|")[0] for line in rest[9:25:2]], ["unset", "unset", "legacy", "legacy"] * 2)
                rest = [line for line in rest if line.startswith("rust|")]
                self.assertEqual([line.split("|")[0] + " " + " ".join(line.split("|")[1].split()[:2]) for line in rest], [
                    "rust implement-guard --help", "rust diff-snapshot --help", "rust implement-guard take",
                    "rust implement-guard compare", "rust implement-guard compare", "rust diff-snapshot --cwd",
                    "rust diff-snapshot --cwd", "rust diff-snapshot --print-exclude-ere", "rust implement-guard cleanup",
                    *["rust loop-state snapshot"] * 3])
                self.assertEqual((result["guard_cases"], result["guard_legacy_cases"], result["issue_574_cases"]), (9, 8, 3))
                self.assertEqual(result["guard_installed_cases"], 0)      # 本物の旧版は、実際の導入先だけで流す
                self.assertIs(result["native_compared"], sys.version_info[:2] == (3, 10))
                for engine in ("unset", "legacy", "rust"):
                    self.assertEqual(sum(line.startswith(engine + "|resolve-task-dir ") for line in resolver_calls), 5)
                self.assertEqual(result["resolve_cases"], 15)
                self.assertFalse(self.tool_log.exists())

    def test_resolver_rejects_each_engine_scenario_wrong_status_output_or_mutation(self):
        real_run = checker.run
        for engine in (None, "legacy", "rust"):
            for scenario in ("default", "explicit", "one", "multiple", "invalid"):
                for mutation in ("status", "stdout", "stderr", "write"):
                    def altered(command, *, cwd, env, code=0):
                        if len(command) > 1 and command[1] == "resolve-task-dir" and env.get("DEV_WORKFLOW_ENGINE") == engine:
                            root = Path(command[3])
                            if root.name.endswith("-" + scenario):
                                if mutation == "status":
                                    failed = subprocess.CompletedProcess(command, code + 7, b"", b"failed")
                                    with mock.patch.object(checker.subprocess, "run", return_value=failed):
                                        return real_run(command, cwd=cwd, env=env, code=code)
                                result = real_run(command, cwd=cwd, env=env, code=code)
                                if mutation == "stdout":
                                    result.stdout = b"{}\n"
                                elif mutation == "stderr":
                                    result.stderr = b"unexpected\n"
                                else:
                                    (root / "created").mkdir()
                                return result
                        return real_run(command, cwd=cwd, env=env, code=code)
                    with self.subTest(engine=engine, scenario=scenario, mutation=mutation), mock.patch.object(checker, "run", side_effect=altered):
                        self.assert_rejected("終了コード|保存先解決")

    def test_both_macs_check_the_same_universal_file(self):
        self.mac_tools()
        for machine, arch in (("x86_64", "x86_64"), ("arm64", "aarch64")):
            with self.subTest(machine=machine):
                self.configure("macos", arch, checker.BINARIES[2])
                result = self.run_check("Darwin", machine)
                self.assertEqual(result["binary"], checker.BINARIES[2])
                self.assertEqual(result["self_sha256"], self.hashes[checker.BINARIES[2]])
        self.assertEqual(self.tool_log.read_text().splitlines(), ["lipo", "codesign"] * 2)

    def test_each_rust_command_failure_and_stderr(self):
        for args in checker.COMMANDS:
            for response, message in (( (7, "", "failed"), "終了コード"),
                                      ( (0, self.outputs[args], "unexpected"), "標準エラー")):
                with self.subTest(args=args, response=response):
                    self.responses["rust", args] = response
                    self.write_launch()
                    self.assert_rejected(message)
            self.responses["rust", args] = (0, self.outputs[args], "")

    def test_each_native_command_failure_mismatch_and_legacy_output(self):
        for name in checker.NATIVE_COMMANDS:
            good = self.responses["rust", (name, "--help")]
            cases = [((7, "", "failed"), "終了コード"), ((0, good[1], "unexpected"), "出力が不正"),
                     ((0, good[1].rstrip("\n"), ""), "出力が不正")]
            if sys.version_info[:2] == (3, 10):
                cases.append(((0, good[1] + "extra\n", ""), "旧版と一致しません"))
            for response, message in cases:
                with self.subTest(name=name, response=response):
                    self.responses["rust", (name, "--help")] = response
                    self.write_launch()
                    self.assert_rejected(message)
            self.responses["rust", (name, "--help")] = good
            for engine in ("unset", "legacy"):
                legacy = self.responses[engine, (name, "--help")]
                for response, message in (((0, "Rust accidentally ran\n", ""), "終了コード"),
                                          ((2, "", "ERROR [engine] DEV_WORKFLOW_ENGINE=rust\n"), "未設定・legacy")):
                    with self.subTest(name=name, engine=engine, response=response):
                        self.responses[engine, (name, "--help")] = response
                        self.write_launch()
                        self.assert_rejected(message)
                self.responses[engine, (name, "--help")] = legacy
        self.write_launch()
        self.run_check()

    def test_help_must_list_the_three_native_commands(self):
        for name in checker.NATIVE_COMMANDS:
            with self.subTest(name=name):
                self.responses["rust", ("--help",)] = (0, self.outputs["--help",].replace(f"  {name} COMMAND\n", ""), "")
                self.write_launch()
                self.assert_rejected("--help")

    def test_help_must_list_the_two_guard_commands(self):
        for usage in checker.GUARD_USAGE:
            with self.subTest(usage=usage):
                self.responses["rust", ("--help",)] = (0, self.outputs["--help",].replace(f"  {usage}\n", ""), "")
                self.write_launch()
                self.assert_rejected("--help")

    def altered_run(self, chosen, change):
        """chosen に当たる起動の結果だけを、change で変える checker.run。"""
        real_run = checker.run

        def altered(command, *, cwd, env, code=0):
            if chosen(command[1:]):
                if change == "status":
                    failed = subprocess.CompletedProcess(command, code + 1, b"", b"")
                    with mock.patch.object(checker.subprocess, "run", return_value=failed):
                        return real_run(command, cwd=cwd, env=env, code=code)
                result = real_run(command, cwd=cwd, env=env, code=code)
                if callable(change):
                    change(command)
                else:
                    setattr(result, change, getattr(result, change) + b"x")
                return result
            return real_run(command, cwd=cwd, env=env, code=code)
        return mock.patch.object(checker, "run", side_effect=altered)

    def check_guard(self):
        return checker.check_guard_commands(self.root / "plugins/dev-workflow", self.launch, env=dict(os.environ))

    def test_guard_commands_reject_each_wrong_status_stdout_and_stderr(self):
        self.assertEqual(self.check_guard(), 9)
        calls = (("implement-guard", "--help"), ("diff-snapshot", "--help"), ("implement-guard", "take"),
                 ("implement-guard", "compare", "0"), ("implement-guard", "compare", "1"), ("diff-snapshot", "--out"),
                 ("diff-snapshot", "--precheck"), ("diff-snapshot", "--print-exclude-ere"), ("implement-guard", "cleanup"))
        for call in calls:
            def chosen(args, call=call):
                return args[0] == call[0] and call[1] in args and (len(call) == 2 or args[-1] == call[2])
            for change in ("status", "stdout", "stderr"):
                with self.subTest(call=call, change=change), self.altered_run(chosen, change), \
                        self.assertRaisesRegex(ValueError, "終了コード|固定の期待|不正"):
                    self.check_guard()

    def test_real_install_also_runs_the_real_legacy_scripts(self):
        called = []

        def guarded(plugin_root, launch, *, env, engine="rust"):
            called.append(engine)
            return 9
        with mock.patch.object(checker, "check_guard_commands", side_effect=guarded), \
                mock.patch.object(checker.platform, "system", return_value="Linux"), \
                mock.patch.object(checker.platform, "machine", return_value="x86_64"):
            self.assertEqual(checker.check_plugin_launch(self.root / "plugins/dev-workflow")["guard_installed_cases"], 18)
        self.assertEqual(called, ["rust", None, "legacy"])

    def test_guard_commands_reject_changed_files(self):
        def leak(command):
            with open(command[command.index("--out") + 1], "ab") as stream:
                stream.write(b"new-secret\n")

        def remain(command):
            Path(command[command.index("--state") + 1]).mkdir()

        for option, change, message in (("--out", leak, "差分の写し"), ("cleanup", remain, "記録が残りました")):
            with self.subTest(option=option), self.altered_run(lambda args: option in args, change), \
                    self.assertRaisesRegex(ValueError, message):
                self.check_guard()

    def test_guard_legacy_rejects_each_broken_hand_over(self):
        self.assertEqual(checker.check_guard_legacy(self.launch, env=dict(os.environ)), 8)
        text = self.launch.read_text(encoding="utf-8")
        for old, new in (("name=$1; shift\n", "name=$1\n"),                                      # コマンド名を引数に残す
                         ("pwd -P); name", "pwd -P)/bin/..; name"),                               # 物理パスにしない
                         ('$name.sh" "$@" ;;\n  rust:loop', '$name.sh" $@ ;;\n  rust:loop'),      # 引数の境界を失う
                         ('$name.sh" "$@" ;;\n  rust:loop', '$name.sh" "$@" || exit 1 ;;\n  rust:loop'),
                         ('exec bash "$root', 'cd / && exec bash "$root')):
            changed = text.replace(old, new)
            if "|| exit 1" in new:
                changed = changed.replace('exec bash "$root', 'bash "$root')                    # 終了値を変える
            with self.subTest(new=new):
                self.assertNotEqual(changed, text)
                self.launch.write_text(changed, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "終了コード|固定の期待"):
                    checker.check_guard_legacy(self.launch, env=dict(os.environ))

    def test_issue_574_rejects_dropped_patterns_and_accepted_bad_profiles(self):
        self.assertEqual(checker.check_issue_574(self.launch, env=dict(os.environ)), 3)

        def drop(command):
            path = Path(command[command.index("--out") + 1])
            if path.exists():
                data = json.loads(path.read_text(encoding="utf-8"))
                data["secret_patterns"][0]["patterns"].remove("private/*")
                path.write_text(json.dumps(data), encoding="utf-8")

        def leave(command):
            Path(command[command.index("--out") + 1]).write_text("{}", encoding="utf-8")

        for number, change, message in ((1, drop, "機密指定が固定の期待と違います"), (2, leave, "記録が残りました"),
                                        (3, leave, "記録が残りました"), (1, "status", "終了コード"), (2, "status", "終了コード"),
                                        (3, "status", "終了コード"), (1, "stderr", "固定の期待"), (2, "stderr", "固定の期待")):
            with self.subTest(number=number, change=message), \
                    self.altered_run(lambda args: any(str(arg).endswith(f"/state-{number}.json") for arg in args), change), \
                    self.assertRaisesRegex(ValueError, message):
                checker.check_issue_574(self.launch, env=dict(os.environ))

    def test_version_must_match_probe(self):
        for output in ("", "dev-workflow 9.0.0\n", self.outputs["--version",].rstrip("\n")):
            with self.subTest(output=output):
                self.responses["rust", ("--version",)] = (0, output, "")
                self.write_launch()
                self.assert_rejected("--version")

    def test_help_must_list_each_command_and_end_with_newline(self):
        for output in [self.outputs["--help",].replace(" ".join(args), "missing") for args in checker.COMMANDS] + ["", "--help"]:
            with self.subTest(output=output):
                self.responses["rust", ("--help",)] = (0, output, "")
                self.write_launch()
                self.assert_rejected("--help")

    def test_probe_rejects_bad_json_shape_and_duplicate_keys(self):
        valid = self.outputs["probe", "--json"]
        for output in ("not JSON\n", "[]\n", "{}\n", valid.rstrip("\n"), valid + "\n",
                       valid.replace('"ok": true', '"ok": false, "ok": true')):
            with self.subTest(output=output):
                self.responses["rust", ("probe", "--json")] = (0, output, "")
                self.write_launch()
                self.assert_rejected("JSON|Expecting")

    def test_probe_rejects_wrong_platform_and_invalid_fields(self):
        for key, value in (("os", "macos"), ("arch", "aarch64"), ("schema_version", True),
                           ("schema_version", 2), ("ok", False), ("ok", 1),
                           ("source_input_sha256", "short"), ("source_input_sha256", 1),
                           ("native_version", ""), ("native_version", None),
                           ("rustc", "\n"), ("rustc", []), ("extra", "field")):
            with self.subTest(key=key, value=value):
                output = json.dumps({**self.info, key: value}) + "\n"
                self.responses["rust", ("probe", "--json")] = (0, output, "")
                self.write_launch()
                self.assert_rejected("probe JSON")

    def test_self_hash_must_match_manifest_exactly(self):
        valid = self.outputs["probe", "--self-sha256"]
        for output in ("b" * 64 + "\n", valid.upper(), valid.rstrip("\n"), valid + "\n", ""):
            with self.subTest(output=output):
                self.responses["rust", ("probe", "--self-sha256")] = (0, output, "")
                self.write_launch()
                self.assert_rejected("probe --self-sha256")

    def test_unset_and_legacy_reject_bad_status_or_output_for_each_command(self):
        for engine in ("unset", "legacy"):
            for args in checker.COMMANDS:
                good = self.responses[engine, args]
                for response, message in (
                    ((0, "Rust accidentally ran\n", ""), "終了コード"),
                    ((1, "", good[2]), "終了コード"),
                    ((2, "unexpected stdout\n", good[2]), "未設定・legacy"),
                    ((2, "", ""), "未設定・legacy"),
                    ((2, "", "ERROR [engine] DEV_WORKFLOW_ENGINE=rust\n"), "未設定・legacy"),
                    ((2, "", "ERROR [legacy-unavailable]\n"), "未設定・legacy"),
                ):
                    with self.subTest(engine=engine, args=args, response=response):
                        self.responses[engine, args] = response
                        self.write_launch()
                        self.assert_rejected(message)
                self.responses[engine, args] = good

    def test_manifest_rejects_missing_or_malformed_entries(self):
        valid = self.manifest.read_bytes()
        lines = valid.splitlines(keepends=True)
        for contents in (b"", b"".join(lines[:2]), b"".join(reversed(lines)), valid + lines[0],
                         valid.replace(b"  ", b" "), valid.replace(b"\n", b"\r\n"), valid[:-1],
                         valid.upper(), valid.replace(b"linux-arm64", b"linux-../.."),
                         lines[0] + lines[0] + lines[2]):
            with self.subTest(contents=contents):
                self.manifest.write_bytes(contents)
                self.assert_rejected("SHA256SUMS")
        self.assertFalse(self.log.exists())

    def test_file_hash_must_match_before_launch(self):
        (self.bundle / checker.BINARIES[0]).write_bytes(b"modified")
        self.assert_rejected("実行ファイルの SHA256")
        self.assertFalse(self.log.exists())

    def test_required_files_cannot_be_missing_directories_or_symlinks(self):
        for path in (self.launch, self.manifest, self.bundle / checker.BINARIES[0]):
            with self.subTest(path=path):
                backup = path.with_name(path.name + ".saved")
                path.rename(backup)
                try:
                    self.assert_rejected("No such file")
                    path.mkdir()
                    self.assert_rejected("通常ファイル")
                    path.rmdir()
                    path.symlink_to(backup)
                    self.assert_rejected("通常ファイル")
                    path.unlink()
                finally:
                    backup.rename(path)
        self.assertFalse(self.log.exists())

    def test_cpu_directory_cannot_be_a_symlink(self):
        directory = (self.bundle / checker.BINARIES[0]).parent
        backup = directory.with_name("saved-cpu")
        directory.rename(backup)
        directory.symlink_to(backup, target_is_directory=True)
        self.assert_rejected("CPU フォルダ")

    def test_launch_and_selected_binary_need_execute_bits(self):
        for path in (self.launch, self.bundle / checker.BINARIES[0]):
            with self.subTest(path=path):
                path.chmod(0o644)
                self.assert_rejected("実行権限")
                path.chmod(0o755)
        self.assertFalse(self.log.exists())

    def test_unsupported_platform_fails_before_launch(self):
        for system, machine in (("Windows", "x86_64"), ("Linux", "riscv64"), ("Darwin", "aarch64")):
            with self.subTest(system=system, machine=machine):
                self.assert_rejected("検査対象でない", system, machine)
        self.assertFalse(self.log.exists())

    def test_macos_requires_both_architectures(self):
        self.configure("macos", "aarch64", checker.BINARIES[2])
        for architectures in ("x86_64\n", "arm64\n", "x86_64h arm64e\n", ""):
            with self.subTest(architectures=architectures):
                self.mac_tools(architectures)
                self.assert_rejected("lipo -archs", "Darwin", "arm64")
        self.assertFalse(self.log.exists())

    def test_macos_rejects_failed_tools(self):
        self.configure("macos", "x86_64", checker.BINARIES[2])
        for lipo_status, codesign_status, tool in ((1, 0, "lipo"), (0, 1, "codesign")):
            with self.subTest(tool=tool):
                self.mac_tools(lipo_status=lipo_status, codesign_status=codesign_status)
                self.assert_rejected("終了コード.*" + tool, "Darwin", "x86_64")
        self.assertFalse(self.log.exists())

    def test_macos_rejects_missing_tools(self):
        self.configure("macos", "aarch64", checker.BINARIES[2])
        with mock.patch.dict(os.environ, {"PATH": str(self.tools)}):
            self.assert_rejected("実行できません.*lipo", "Darwin", "arm64")
            self.mac_tools()
            (self.tools / "codesign").unlink()
            self.assert_rejected("実行できません.*codesign", "Darwin", "arm64")

    def test_launch_os_error_and_timeout_become_failed_checks(self):
        for error in (OSError("cannot execute"), subprocess.TimeoutExpired("launch.sh", 60)):
            with self.subTest(error=error), mock.patch.object(checker.subprocess, "run", side_effect=error):
                self.assert_rejected("実行できません")

    def test_cli_root_works_outside_repository_and_reports_failures(self):
        os_name, arch, relative = checker.host_target()
        self.configure(os_name, arch, relative)
        if platform.system() == "Darwin":
            self.mac_tools()
        command = [sys.executable, "-B", str(checker.ROOT / "scripts/check_dist_launch.py"), "--root", str(self.root)]
        result = subprocess.run(command, cwd=self.root.parent, capture_output=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, b"")
        self.assertIn("配布入口: 合格".encode(), result.stdout)
        self.assertIn(self.hashes[relative].encode(), result.stdout)
        self.launch.unlink()
        result = subprocess.run(command, cwd=self.root.parent, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, b"")
        self.assertIn(b"ERROR:", result.stderr)
        self.assertNotIn(b"Traceback", result.stderr)

    def test_cli_default_root_and_missing_root(self):
        with mock.patch.object(checker, "ROOT", self.root), mock.patch.object(checker.platform, "system", return_value="Linux"), \
                mock.patch.object(checker.platform, "machine", return_value="x86_64"), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(checker.main([]), 0)
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            self.assertEqual(checker.main(["--root", str(self.root / "missing")]), 1)
        self.assertIn("ERROR:", errors.getvalue())


class RealDistLaunchTest(unittest.TestCase):
    def test_real_distribution_resolves_all_cases_with_symlink_tmpdir(self):
        with tempfile.TemporaryDirectory(prefix="dist-linked-tmp-") as temporary:
            base = Path(temporary).resolve(strict=True)
            real = base / "実際の一時領域"
            real.mkdir()
            linked = base / "一時領域へのリンク"
            linked.symlink_to(real, target_is_directory=True)
            with mock.patch.dict(os.environ, {"TMPDIR": str(linked)}), \
                    mock.patch.object(tempfile, "tempdir", None):
                self.assertEqual(tempfile.gettempdir(), str(linked))
                count = checker.check_resolve_launch(checker.ROOT / checker.BUNDLE / "launch.sh",
                                                     cwd=base, env=os.environ)
            self.assertEqual(count, 15)
            self.assertEqual(list(real.iterdir()), [])
            self.assertTrue(linked.is_symlink())


    def test_guard_commands_pass_when_git_records_ignorecase(self):
        """Mac の git は、リポジトリの設定に core.ignorecase=true を書く。その形のリポジトリでも、固定の期待と一致する(PR #643 の CI)。"""
        make = checker.make_repository

        def recorded(path, files, *, env):
            make(path, files, env=env)
            checker.run(["git", "config", "--local", "core.ignorecase", "true"], cwd=path, env=env)

        plugin = checker.ROOT / "plugins/dev-workflow"
        with mock.patch.object(checker, "make_repository", side_effect=recorded):
            self.assertEqual(checker.check_guard_commands(plugin, plugin / "bin/dev-workflow/launch.sh", env=dict(os.environ)), 9)


class DistWorkflowTest(unittest.TestCase):
    def test_source_commit_shallow_checkout_and_three_runners(self):
        workflow = json.loads((checker.ROOT / ".github/workflows/dist-check.yml").read_text())
        native = json.loads((checker.ROOT / ".github/workflows/native.yml").read_text())
        self.assertEqual(workflow["on"], native["on"])
        self.assertEqual(workflow["permissions"], native["permissions"])
        self.assertEqual(workflow["concurrency"], native["concurrency"])
        self.assertEqual(set(workflow["jobs"]), {"launch"})
        job = workflow["jobs"]["launch"]
        self.assertEqual(job["runs-on"], "${{ matrix.runner }}")
        self.assertIs(job["strategy"]["fail-fast"], False)
        self.assertEqual(job["strategy"]["matrix"]["include"], [
            {"platform": "linux-arm64", "runner": "ubuntu-24.04-arm"},
            {"platform": "macos-x86_64", "runner": "macos-15-intel"},
            {"platform": "macos-arm64", "runner": "macos-15"},
        ])
        checkout, policy, launch, reading = job["steps"]
        native_checkout = native["jobs"]["policy"]["steps"][0]
        self.assertEqual(checkout["uses"], native_checkout["uses"])
        self.assertEqual(checkout["with"], {**native_checkout["with"], "fetch-depth": 1})
        self.assertIs(checkout["with"]["persist-credentials"], False)
        self.assertEqual(policy["run"], "python3 -B native/ci/check_workflow.py")
        self.assertEqual(launch["run"], "python3 -B scripts/check_dist_launch.py --root .")
        self.assertEqual(reading["run"], "python3 -B scripts/test_loop_permission_shell.py")
        self.assertEqual([step["uses"] for step in job["steps"] if "uses" in step], [checkout["uses"]])


if __name__ == "__main__":
    unittest.main()
