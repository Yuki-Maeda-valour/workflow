"""CI の単体・結合テスト。配布物の検査と実行補助はリポジトリの実装を使う。"""

import ast
import contextlib
import copy
import errno
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shlex
import signal
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import binary_tools
import build
import check_probe
import check_resolve_task_dir
import check_workflow
import mac_coverage
import mac_scope_form
import make_dist
import source_input_hash as source_hash


# Intel Mac の比較の道具(#569)を受け取る手順。道具を使う 9 つのジョブの、比較の直前に置く。
MAC_TOOLS_STEP = {
    "name": "Intel Mac の道具を取得",
    "uses": "actions/download-artifact@d3f86a106a0bac45b974a628896c90dbdf5c8093",
    "with": {"pattern": "mac-tools-${{ matrix.platform }}", "path": "${{ runner.temp }}/native-ci/mac-tools",
             "merge-multiple": True},
}


# 検査のジョブを全部待つ決まり(#603)の前から、distribution が待っていた 17 件。
DISTRIBUTION_NEEDS_BEFORE_603 = {
    "build", "combine", "verify-universal", "r4e", "r4e-universal", "implement-guard", "implement-guard-universal",
    "r4g", "r4g-universal", "implement-agent", "implement-agent-universal",
    "implement-guard-take", "implement-guard-take-universal", "implement-guard-compare", "implement-guard-compare-universal",
    "review-agent", "review-agent-universal",
}


def scoped_workflow():
    """今の native.yml そのもの(流す Mac の比較を選ぶ形。#630)。ファイルに書く物には、こちらを使う。"""
    return make_dist.read_json(source_hash.ROOT / ".github/workflows/native.yml")


def actual_workflow():
    """選ぶ仕組みを外した native.yml(全部の形)。形の確かめには、check_workflow.py と同じく、こちらを使う。"""
    return mac_scope_form.remove_scope(scoped_workflow())


def opened_workflow():
    """native.yml の控え。まとめたジョブ(#603)は、今の形(1 操作 1 ジョブ)に開いてある。

    ジョブごとの形の確かめは、この控えに当てる。まとめたジョブそのものの確かめは BundleTests にある。"""
    document, problems = check_workflow.open_bundles(actual_workflow())
    if problems:
        raise AssertionError(problems)
    return document


def elf(machine=62, segment=1, needed=False):
    data = bytearray(160)
    data[:7] = b"\x7fELF\x02\x01\x01"
    struct.pack_into("<HHI", data, 16, 2, machine, 1)
    struct.pack_into("<Q", data, 32, 64)
    struct.pack_into("<HHH", data, 52, 64, 56, 1)
    struct.pack_into("<IIQQQQQQ", data, 64, segment, 5, 128, 0, 0, 32, 32, 8)
    if needed:
        struct.pack_into("<qQ", data, 128, 1, 1)
    return bytes(data)


def macho():
    # fat header と 2 つの Mach-O 64 のヘッダだけを持つ偽の実行ファイル。
    data = bytearray(160)
    struct.pack_into(">II", data, 0, 0xCAFEBABE, 2)
    for index, cpu in enumerate((0x01000007, 0x0100000C)):
        start = 64 + index * 48
        struct.pack_into(">IIIII", data, 8 + index * 20, cpu, 3 if index == 0 else 0, start, 32, 4)
        struct.pack_into("<IIIIIIII", data, start, 0xFEEDFACF, cpu, 3 if index == 0 else 0, 2, 0, 0, 0, 0)
    return bytes(data)


def time_out_with_a_grandchild(case, name):
    """孫がパイプを持ったままの子を、時間切れにする。上限の中で孫の pid が書かれなかった回だけ、上限を延ばしてやり直す(3 回まで。#618)。

    時間切れにならない・止まるのが遅い回は、やり直さずに不合格にする。"""
    limits = (1, 5, 15)
    for number, limit in enumerate(limits):
        pid_file = case.root / f"{name}-{number}"
        case.kill_later(pid_file)
        started = time.monotonic()
        with case.assertRaises(subprocess.TimeoutExpired):
            case.stream(case.GRANDCHILD + "time.sleep(60)", timeout=limit, join_timeout=1, extra=[str(pid_file)])
        elapsed = time.monotonic() - started
        case.assertGreaterEqual(elapsed, limit)
        case.assertLess(elapsed, limit + 19)
        if pid_file.exists() and pid_file.read_text().strip().isdigit():
            # 孫がパイプを持つので、上限の後に join_timeout の 1 秒も使い切る(上限が短くなる変化は、ここで見える)。
            case.assertGreaterEqual(elapsed, limit + 0.9)
            return
        print(f"測り直し: {name}: 上限 {limit} 秒の中で、孫の pid が書かれなかった({number + 1}/{len(limits)} 回目)",
              file=sys.stderr, flush=True)
    case.fail(f"{name}: {len(limits)} 回とも、上限の中で孫の pid が書かれなかった")


class TempCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        # S3D の example の単体検査(道具の導入を含む)は test_s3d_ci.py が確かめる。
        patcher = mock.patch.object(build.s3d_ci, "unit_test")
        patcher.start()
        self.addCleanup(patcher.stop)

    def write(self, relative, data=b"test", mode=0o644):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(mode)
        return path


class SourceInputTests(TempCase):
    def setUp(self):
        super().setUp()
        source_hash.git(self.root, "init", "--quiet")
        self.write("native/a", b"hello\0\n")
        source_hash.git(self.root, "add", "--", "native/a")

    def test_known_vector(self):
        self.assertEqual(source_hash.source_input_hash(self.root), "64c7696a322f08896afd9e2f6e7d824dc1c780f16282b89d40fdacfbd79c3f06")

    def test_outside_and_untracked_do_not_change_hash(self):
        before = source_hash.source_input_hash(self.root)
        self.write("outside", b"first")
        source_hash.git(self.root, "add", "--", "outside")
        self.write("outside", b"changed")
        self.write("native/untracked", b"not included")
        self.assertEqual(before, source_hash.source_input_hash(self.root))

    def test_content_path_and_index_mode_affect_hash(self):
        before = source_hash.source_input_hash(self.root)
        self.write("native/a", b"changed")
        changed = source_hash.source_input_hash(self.root)
        self.assertNotEqual(before, changed)
        source_hash.git(self.root, "update-index", "--chmod=+x", "--", "native/a")
        mode = source_hash.source_input_hash(self.root)
        self.assertNotEqual(changed, mode)
        (self.root / "native/a").rename(self.root / "native/b")
        source_hash.git(self.root, "add", "--all", "--", "native")
        self.assertNotEqual(mode, source_hash.source_input_hash(self.root))

    def test_symlink_hashes_link_name_not_destination(self):
        self.write("outside", b"a")
        (self.root / "native/link").symlink_to("../outside")
        source_hash.git(self.root, "add", "--", "native/link")
        before = source_hash.source_input_hash(self.root)
        self.write("outside", b"b")
        self.assertEqual(before, source_hash.source_input_hash(self.root))

    def test_rejects_wrong_file_kind_and_parent_link(self):
        (self.root / "native/a").unlink()
        (self.root / "native/a").symlink_to("../outside")
        with self.assertRaises(ValueError):
            source_hash.source_input_hash(self.root)
        (self.root / "native/a").unlink()
        (self.root / "native").rmdir()
        (self.root / "actual").mkdir()
        (self.root / "native").symlink_to("actual")
        with self.assertRaises(ValueError):
            source_hash.source_input_hash(self.root)

    def test_invalid_inventory(self):
        valid = b"100644 " + b"a" * 40 + b" 0\tnative/a\0"
        for raw in (b"", valid[:-1], valid + valid, valid.replace(b" 0\t", b" 1\t"),
                    valid.replace(b"native/a", b"native/../a"), valid.replace(b"native/a", b"outside"),
                    valid.replace(b"native/a", b"native/\xff"), valid.replace(b"native/a", b"native/a\n"),
                    valid.replace(b"100644", b"160000")):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                source_hash.parse_entries(raw)

    def test_subdirectory_root_and_missing_tracked_file_fail(self):
        with self.assertRaises(ValueError):
            source_hash.source_input_hash(self.root / "native")
        (self.root / "native/a").unlink()
        with self.assertRaises(OSError):
            source_hash.source_input_hash(self.root)


class MakeDistTests(TempCase):
    def setUp(self):
        super().setUp()
        self.binaries = [self.write("input/" + str(index), data, 0o755)
                         for index, data in enumerate((elf(), elf(183), macho()))]
        self.metadata = {
            "schema_version": 1, "source_commit": "a" * 40,
            "source_input_sha256": "b" * 64, "cargo_lock_sha256": "c" * 64,
            "rustc": "rustc 1.99.1 (test)",
            "targets": {
                "x86_64-unknown-linux-musl": {"linker": "GNU ld", "sdk": "musl 1.2.5"},
                "aarch64-unknown-linux-musl": {"linker": "GNU ld", "sdk": "musl 1.2.5"},
                "x86_64-apple-darwin": {"linker": "Apple ld", "sdk": "15.0"},
                "aarch64-apple-darwin": {"linker": "Apple ld", "sdk": "15.0"},
            },
            "ci": {"run_id": "1", "run_url": "https://github.com/example/repo/actions/runs/1"},
        }
        self.output = self.root / "dist"
        self.checker = make_dist.load_bundle_checker()

    def test_three_fake_binaries_become_five_files(self):
        make_dist.make_dist(self.binaries, self.metadata, self.output)
        expected_names = sorted([*make_dist.BINARY_PATHS, "SHA256SUMS", "build-info.json"])
        self.assertEqual(sorted(p.relative_to(self.output).as_posix()
                                for p in self.output.rglob("*") if p.is_file()), expected_names)
        self.assertEqual(self.checker(self.output, "artifact"), [])
        self.assertTrue(any("launch.sh" in problem for problem in self.checker(self.output, "distribution")))
        info = make_dist.read_json(self.output / "build-info.json")
        self.assertEqual({key: value for key, value in info.items() if key != "artifacts"}, self.metadata)
        expected = []
        for source, relative in zip(self.binaries, make_dist.BINARY_PATHS):
            self.assertEqual((self.output / relative).read_bytes(), source.read_bytes())
            self.assertEqual((self.output / relative).stat().st_mode & 0o777, 0o755)
            expected.append({"path": relative, "sha256": binary_tools.sha256(source)})
        self.assertEqual(info["artifacts"], expected)
        self.assertEqual((self.output / "SHA256SUMS").read_bytes(), "".join(f"{x['sha256']}  {x['path']}\n" for x in expected).encode())
        self.assertEqual((self.output / "build-info.json").stat().st_mode & 0o777, 0o644)
        self.assertFalse((self.output / "launch.sh").exists())

    def test_failed_bundle_check_does_not_publish(self):
        self.binaries[0].write_bytes(elf(183))
        with self.assertRaisesRegex(ValueError, "ELF"):
            make_dist.make_dist(self.binaries, self.metadata, self.output)
        self.assertFalse(self.output.exists())

    def test_incomplete_metadata_does_not_publish(self):
        self.metadata["targets"] = {}
        with self.assertRaisesRegex(ValueError, "targets"):
            make_dist.make_dist(self.binaries, self.metadata, self.output)
        self.assertFalse(self.output.exists())

    def test_non_executable_is_not_fixed(self):
        self.binaries[0].chmod(0o644)
        with self.assertRaises(ValueError):
            make_dist.make_dist(self.binaries, self.metadata, self.output)
        self.assertEqual(self.binaries[0].stat().st_mode & 0o777, 0o644)

    def test_symlink_and_oversize_rejected(self):
        link = self.root / "link"
        link.symlink_to(self.binaries[0])
        with self.assertRaises(ValueError):
            make_dist.make_dist([link, *self.binaries[1:]], self.metadata, self.output)
        with self.binaries[0].open("ab") as output:
            output.truncate(8 * 1024 * 1024 + 1)
        with self.assertRaises(ValueError):
            make_dist.make_dist(self.binaries, self.metadata, self.output)

    def test_existing_output_and_supplied_artifacts_rejected(self):
        self.output.mkdir()
        with self.assertRaises(ValueError):
            make_dist.make_dist(self.binaries, self.metadata, self.output)
        self.output.rmdir()
        with self.assertRaises(ValueError):
            make_dist.make_dist(self.binaries, {**self.metadata, "artifacts": []}, self.output)

    def test_json_duplicate_keys_rejected(self):
        path = self.write("bad.json", b'{"schema_version":1,"schema_version":2}')
        with self.assertRaises(ValueError):
            make_dist.read_json(path)


class CheckerImportTests(TempCase):
    def test_loads_repository_validate_by_path(self):
        self.write("scripts/validate.py", b'def check_native_bundle(path, mode):\n    return [str(path), mode]\n')
        with mock.patch.object(make_dist, "ROOT", self.root):
            checker = make_dist.load_bundle_checker()
        self.assertEqual(checker(Path("sample"), "artifact"), ["sample", "artifact"])


class WorkflowTests(TempCase):
    def setUp(self):
        super().setUp()
        self.document = opened_workflow()

    def test_actual_workflow_is_valid(self):
        self.assertEqual(check_workflow.check_document(self.document), [])
        self.assertEqual(check_workflow.check_workflows(), [])

    def test_native_comparison_job_timeouts_are_fixed(self):
        for job,minutes in (("build",20),("quality",65),("build-probe",90),("verify-universal",60)):
            self.assertEqual(self.document["jobs"][job]["timeout-minutes"],minutes)
            for display_name in ("Native", "Renamed", None):
                for renamed_job in (False, True):
                    base=copy.deepcopy(self.document)
                    if display_name is None:base.pop("name")
                    else:base["name"]=display_name
                    key=job
                    if renamed_job:
                        key="comparison"
                        base["jobs"][key]=base["jobs"].pop(job)
                    self.assertEqual(check_workflow.check_document(base),[])
                    for value in (None,0,15,40,minutes-1,minutes+1,str(minutes),True):
                        changed=copy.deepcopy(base)
                        if value is None:changed["jobs"][key].pop("timeout-minutes")
                        else:changed["jobs"][key]["timeout-minutes"]=value
                        with self.subTest(job=job,display_name=display_name,renamed_job=renamed_job,value=value):
                            self.assertTrue(check_workflow.check_document(changed))

    def test_native_build_option_first_forms_are_rejected_even_with_correct_timeout(self):
        for job,operation,minutes in (("build","build-only",20),("quality","quality",65),("build-probe","build-probe",90),("verify-universal","verify-universal",60)):
            for arguments in (f"--platform linux-x86_64 {operation}", f"--downloads downloads {operation}", f"-- {operation}"):
                for value in (minutes,None,1):
                    changed=copy.deepcopy(self.document)
                    steps=changed["jobs"][job]["steps"]
                    step=next(step for step in steps if check_workflow.native_build_command(step.get("run"))==operation)
                    step["run"]="python3 -B native/ci/build.py "+arguments
                    if value is None:changed["jobs"][job].pop("timeout-minutes")
                    else:changed["jobs"][job]["timeout-minutes"]=value
                    with self.subTest(job=job,arguments=arguments,value=value):
                        errors=check_workflow.check_document(changed)
                        self.assertTrue(any("コマンド名をオプションより先" in error for error in errors))

    def test_unsafe_mutations_fail(self):
        changes = (
            lambda d: d["on"].update(pull_request_target={}),
            lambda d: d.update(permissions={"contents": "write"}),
            lambda d: d["jobs"]["build"].update(permissions={"id-token": "write"}),
            lambda d: d["jobs"]["build"].update(**{"continue-on-error": True}),
            lambda d: d["jobs"]["policy"]["steps"][0]["with"].pop("persist-credentials"),
            lambda d: d["jobs"]["policy"]["steps"][0]["with"].update(**{"persist-credentials": True}),
            lambda d: d["jobs"]["policy"]["steps"][0]["with"].update(ref="${{ github.sha }}"),
            lambda d: d["jobs"]["policy"]["steps"][0].update(uses="actions/checkout@v4"),
            lambda d: d["jobs"]["policy"]["steps"].append({"uses": "actions/cache@" + "a" * 40}),
            lambda d: d["jobs"]["policy"]["steps"].append({"uses": "./local"}),
            lambda d: d["jobs"]["policy"]["steps"].append({"run": "cargo build --release"}),
            lambda d: d["jobs"]["policy"]["steps"][1].update(run="python3 -B native/ci/build.py test | true"),
            lambda d: d["jobs"]["policy"]["steps"][1].update(**{"if": "false"}),
            lambda d: d.update(env={"RUSTFLAGS": "-C opt-level=1"}),
            lambda d: d["jobs"]["policy"]["steps"][0]["with"].update(token="${{ secrets.PAT }}"),
            lambda d: d["jobs"]["policy"]["steps"][0]["with"].update(token="${{ toJSON(secrets) }}"),
            lambda d: d["jobs"]["policy"]["steps"][0]["with"].update(token="${{ github.token }}"),
            lambda d: d["jobs"]["policy"]["steps"][0]["with"].update(token="${{ toJSON(github) }}"),
            lambda d: d["jobs"]["policy"]["steps"][1].update(shell="bash -c 'exit 0' {0}"),
            lambda d: d["jobs"]["policy"]["steps"][1].update(**{"working-directory": "elsewhere"}),
            lambda d: d["jobs"]["build"]["strategy"]["matrix"]["include"][0].update(platform="linux-x86_64'; echo bypass; '"),
        )
        for change in changes:
            document = copy.deepcopy(self.document)
            change(document)
            with self.subTest(change=change):
                self.assertTrue(check_workflow.check_document(document))

    def test_checks_all_yml_and_yaml_files(self):
        folder = self.root / ".github/workflows"
        folder.mkdir(parents=True)
        make_dist.write_json(folder / "one.yml", self.document)
        make_dist.write_json(folder / "two.yaml", {**self.document, "name": "Native copy"})
        self.assertEqual(check_workflow.check_workflows(self.root), [])
        (folder / "two.yaml").write_text('on: [pull_request_target]\n')
        self.assertTrue(check_workflow.check_workflows(self.root))

    def test_only_the_exact_dist_launch_command_is_allowed_outside_native_ci(self):
        document = copy.deepcopy(self.document)
        document["jobs"]["policy"]["steps"].append({"name": "配布の確かめ", "run": check_workflow.DIST_LAUNCH_COMMAND})
        self.assertEqual(check_workflow.check_document(document), [])
        for command in (
                "python3 -B scripts/check_dist_launch.py",
                "python3 -B scripts/check_dist_launch.py --root /",
                "python3 -B scripts/check_dist_launch.py --root . --extra",
                "python3 -B scripts/check_dist_launch.py --root .; curl example.com",
                "python3 -B scripts/check_dist_launch.py --root . && true",
                "python3 -B scripts/other.py --root .",
                "python3 scripts/check_dist_launch.py --root .",
                " python3 -B scripts/check_dist_launch.py --root ."):
            document = copy.deepcopy(self.document)
            document["jobs"]["policy"]["steps"].append({"name": "配布の確かめ", "run": command})
            with self.subTest(command=command):
                self.assertTrue(check_workflow.check_document(document))

    def test_runner_mutations_fail(self):
        for runner in ("self-hosted", "ubuntu-latest", ["ubuntu-24.04"],
                       {"group": "private"}, None, "${{ matrix.platform }}", "${{ matrix.runner }}"):
            document = copy.deepcopy(self.document)
            document["jobs"]["policy"]["runs-on"] = runner
            with self.subTest(runner=runner):
                self.assertTrue(check_workflow.check_document(document))
        for mutation in (
                lambda j: j.pop("runs-on"),
                lambda j: j.pop("strategy"),
                lambda j: j.update(strategy=None),
                lambda j: j["strategy"]["matrix"]["include"][0].update(runner="self-hosted"),
                lambda j: j["strategy"]["matrix"]["include"][0].update(platform="unknown", runner=None),
                lambda j: j["strategy"]["matrix"].update(runner=["self-hosted"]),
                lambda j: j["strategy"]["matrix"].update(include=[])):
            document = copy.deepcopy(self.document)
            mutation(document["jobs"]["build"])
            with self.subTest(mutation=mutation):
                self.assertTrue(check_workflow.check_document(document))
        for runner in ("ubuntu-24.04", "ubuntu-24.04-arm", "macos-15-intel", "macos-15"):
            document = copy.deepcopy(self.document)
            document["jobs"]["policy"]["runs-on"] = runner
            self.assertEqual(check_workflow.check_document(document), [])

    def test_unknown_top_job_and_strategy_keys_fail(self):
        for scope, key in ((scope, key) for scope in ("top", "job")
                           for key in ("environment", "outputs", "concurrency", "future-setting")):
            document = copy.deepcopy(self.document)
            target = document if scope == "top" else document["jobs"]["build"]
            target[key] = {}
            with self.subTest(scope=scope, key=key):
                self.assertTrue(check_workflow.check_document(document))
        document = copy.deepcopy(self.document)
        document["jobs"]["build"]["strategy"]["future-setting"] = True
        self.assertTrue(check_workflow.check_document(document))

    def test_action_input_mutations_fail(self):
        cases = {
            "actions/checkout": {"ssh-key": "private-key", "submodules": True,
                                 "fetch-depth": 0, "token": "literal", "path": "other"},
            "actions/upload-artifact": {"overwrite": True, "include-hidden-files": True},
            "actions/download-artifact": {"repository": "other/repo", "run-id": 123,
                                          "github-token": "literal"},
        }
        for action, mutations in cases.items():
            for key, value in {**mutations, "future-setting": True}.items():
                document = copy.deepcopy(self.document)
                step = next(step for job in document["jobs"].values() for step in job["steps"]
                            if step.get("uses", "").startswith(action + "@"))
                step.setdefault("with", {})[key] = value
                with self.subTest(action=action, key=key):
                    self.assertTrue(check_workflow.check_document(document))
            for settings in ([], None, "name=test"):
                document = copy.deepcopy(self.document)
                step = next(step for job in document["jobs"].values() for step in job["steps"]
                            if step.get("uses", "").startswith(action + "@"))
                step["with"] = settings
                with self.subTest(action=action, settings=settings):
                    self.assertTrue(check_workflow.check_document(document))
        for depth in (-1, 2, True, "1", None, "${{ matrix.platform }}"):
            document = copy.deepcopy(self.document)
            document["jobs"]["policy"]["steps"][0]["with"]["fetch-depth"] = depth
            with self.subTest(depth=depth):
                self.assertTrue(check_workflow.check_document(document))

    def test_event_value_mutations_fail(self):
        for event in ("pull_request", "workflow_dispatch"):
            for value in ({"tags": ["*"]}, {"branches": ["main"]}, {"paths": ["native/**"]},
                          {"types": ["closed"]}, {"inputs": {}}, {"future-setting": {}},
                          [], "", True):
                document = copy.deepcopy(self.document)
                document["on"][event] = value
                with self.subTest(event=event, value=value):
                    self.assertTrue(check_workflow.check_document(document))
            document = copy.deepcopy(self.document)
            document["on"][event] = None
            self.assertEqual(check_workflow.check_document(document), [])

    def test_push_event_is_main_only(self):
        self.assertEqual(self.document["on"]["push"], {"branches": ["main"]})
        for value in ({}, None, {"branches": ["main", "task/*"]}, {"branches": ["*"]}, {"branches": "main"},
                      {"branches": ["main"], "tags": ["*"]}, {"branches-ignore": ["main"]},
                      {"tags": ["*"]}, {"paths": ["native/**"]}, [], "", True):
            document = copy.deepcopy(self.document)
            document["on"]["push"] = value
            with self.subTest(value=value):
                errors = check_workflow.check_document(document)
                self.assertTrue(any("push は branches" in error for error in errors))

    def test_concurrency_is_fixed(self):
        self.assertEqual(check_workflow.check_document(self.document), [])
        self.assertEqual(self.document["concurrency"], check_workflow.CONCURRENCY)
        group = self.document["concurrency"]["group"]
        mutations = [
            lambda d: d.pop("concurrency"), lambda d: d.update(concurrency={}),
            lambda d: d.update(concurrency="group"),
            lambda d: d["concurrency"].update(**{"cancel-in-progress": True}),
            lambda d: d["concurrency"].update(**{"cancel-in-progress": False}),
            lambda d: d["concurrency"].update(**{"cancel-in-progress": "true"}),
            lambda d: d["concurrency"].update(**{"cancel-in-progress": "${{ github.event_name != 'pull_request' }}"}),
            lambda d: d["concurrency"].update(group="${{ github.ref }}"),
            lambda d: d["concurrency"].update(group=group.replace(" || github.run_id", "")),
            lambda d: d["concurrency"].update(group=group.replace("-${{ github.event_name }}", "")),
            lambda d: d["concurrency"].update(queue="max"),
            lambda d: d["concurrency"].update(queue="single"),
            lambda d: d["concurrency"].update(**{"future-setting": True}),
        ]
        for mutate in mutations:
            document = copy.deepcopy(self.document)
            mutate(document)
            with self.subTest(mutate=mutate):
                errors = check_workflow.check_document(document)
                self.assertTrue(any("concurrency は決めた" in error for error in errors))

    def test_concurrency_expressions_stay_inside_concurrency(self):
        for expression in (self.document["concurrency"]["group"], self.document["concurrency"]["cancel-in-progress"]):
            document = copy.deepcopy(self.document)
            document["jobs"]["policy"]["steps"][1]["name"] = expression
            with self.subTest(expression=expression):
                errors = check_workflow.check_document(document)
                self.assertTrue(any("確認していない式は使えません" in error for error in errors))

    def test_second_workflow_requires_concurrency(self):
        document = copy.deepcopy(self.document)
        document["name"] = "Distribution check"
        folder = self.root / ".github/workflows"
        folder.mkdir(parents=True)
        make_dist.write_json(folder / "native.yml", scoped_workflow())
        make_dist.write_json(folder / "dist-check.yml", document)
        self.assertEqual(check_workflow.check_workflows(self.root), [])
        document.pop("concurrency")
        make_dist.write_json(folder / "dist-check.yml", document)
        problems = check_workflow.check_workflows(self.root)
        self.assertTrue(problems)
        self.assertTrue(all(problem.startswith("dist-check.yml:") for problem in problems))
        self.assertTrue(any("concurrency は決めた" in problem for problem in problems))

    def test_workflow_names_must_not_overlap(self):
        folder = self.root / ".github/workflows"
        folder.mkdir(parents=True)
        make_dist.write_json(folder / "a.yml", self.document)
        cases = (("Native", "同名"), ("native", "大文字と小文字だけが違う"))
        for name, label in cases:
            make_dist.write_json(folder / "b.yml", {**self.document, "name": name})
            with self.subTest(label=label):
                problems = check_workflow.check_workflows(self.root)
                self.assertTrue(any(problem.startswith("b.yml:") and "名前が重なって" in problem for problem in problems))
        # name の無い文書の名前は、ファイルのパス。
        a_document = {key: value for key, value in self.document.items() if key != "name"}
        make_dist.write_json(folder / "a.yml", a_document)
        make_dist.write_json(folder / "b.yml", {**self.document, "name": ".github/workflows/a.yml"})
        self.assertTrue(any("名前が重なって" in problem for problem in check_workflow.check_workflows(self.root)))
        make_dist.write_json(folder / "b.yml", {**self.document, "name": "Other"})
        self.assertEqual(check_workflow.check_workflows(self.root), [])
        for value in (1, ["Native"], ""):
            document = copy.deepcopy(self.document)
            document["name"] = value
            with self.subTest(name=value):
                errors = check_workflow.check_document(document)
                self.assertTrue(any("name は空でない文字列" in error for error in errors))

    def test_second_workflow_can_check_distribution_from_shallow_checkout(self):
        document = copy.deepcopy(self.document)
        document["name"] = "Distribution check"
        job = document["jobs"]["policy"]
        document["jobs"] = {"distribution-check": job}
        job["steps"][0]["with"]["fetch-depth"] = 1
        # 入口の実行は 0b のスクリプトに置く。ここでは呼び出しの形だけを検査する。
        job["steps"][2]["run"] = "python3 -B native/ci/check_distribution.py"
        folder = self.root / ".github/workflows"
        folder.mkdir(parents=True)
        make_dist.write_json(folder / "native.yml", scoped_workflow())
        make_dist.write_json(folder / "dist-check.yml", document)
        self.assertEqual(check_workflow.check_workflows(self.root), [])
        for mutate in (
                lambda d: d["jobs"]["distribution-check"].update(**{"runs-on": "self-hosted"}),
                lambda d: d.update(concurrency="group"),
                lambda d: d["jobs"]["distribution-check"]["steps"][0]["with"].update(submodules=True),
                lambda d: d["on"]["push"].update(tags=["*"])):
            changed = copy.deepcopy(document)
            mutate(changed)
            make_dist.write_json(folder / "dist-check.yml", changed)
            problems = check_workflow.check_workflows(self.root)
            self.assertTrue(problems)
            self.assertTrue(all(problem.startswith("dist-check.yml:") for problem in problems))

    def test_duplicates_or_empty_directory_are_not_success(self):
        self.assertTrue(check_workflow.check_workflows(self.root))
        self.write(".github/workflows/a.yml", b'{"permissions":{},"permissions":{"contents":"read"}}')
        self.assertTrue(check_workflow.check_workflows(self.root))

    def test_final_artifact_waits_for_both_mac_hosts(self):
        jobs = self.document["jobs"]
        self.assertEqual(len(jobs["build"]["strategy"]["matrix"]["include"]), 4)
        self.assertIn("verify-universal", jobs["distribution"]["needs"])
        rows = jobs["verify-universal"]["strategy"]["matrix"]["include"]
        self.assertEqual({row["runner"] for row in rows}, {"macos-15-intel", "macos-15"})
        self.assertEqual(jobs["verify-universal"]["needs"], "combine")
        self.assertIn("r4e", jobs["distribution"]["needs"])
        self.assertIn("r4e-universal", jobs["distribution"]["needs"])
        self.assertIn("r4g", jobs["distribution"]["needs"])
        self.assertIn("r4g-universal", jobs["distribution"]["needs"])

    def test_native_required_jobs_and_r4e_shape_are_checked(self):
        self.assertEqual(check_workflow.check_native_required(self.document), [])
        for name in check_workflow.REQUIRED_NATIVE_JOBS:
            with self.subTest(removed=name):
                changed = copy.deepcopy(self.document)
                del changed["jobs"][name]
                self.assertTrue(check_workflow.check_native_required(changed))
        for name in ("r4e", "r4e-universal"):
            with self.subTest(step=name):
                changed = copy.deepcopy(self.document)
                changed["jobs"][name]["steps"] = [s for s in changed["jobs"][name]["steps"] if "build.py r4e" not in s.get("run", "")]
                self.assertTrue(check_workflow.check_native_required(changed))
            with self.subTest(platform=name):
                changed = copy.deepcopy(self.document)
                changed["jobs"][name]["strategy"]["matrix"]["include"].pop()
                self.assertTrue(check_workflow.check_native_required(changed))
        self.write(".github/workflows/native.yml", json.dumps(mac_scope_form.add_scope(
            {**self.document, "jobs": {k: v for k, v in self.document["jobs"].items() if k != "r4e"}})).encode())
        self.assertTrue(any("r4e" in p for p in check_workflow.check_workflows(self.root)))

    def test_native_required_jobs_and_r4g_shape_are_checked(self):
        self.assertEqual(check_workflow.check_native_required(self.document), [])
        for name in check_workflow.REQUIRED_NATIVE_JOBS:
            with self.subTest(removed=name):
                changed = copy.deepcopy(self.document)
                del changed["jobs"][name]
                self.assertTrue(check_workflow.check_native_required(changed))
        for name in ("r4g", "r4g-universal"):
            with self.subTest(step=name):
                changed = copy.deepcopy(self.document)
                changed["jobs"][name]["steps"] = [s for s in changed["jobs"][name]["steps"] if "build.py r4g" not in s.get("run", "")]
                self.assertTrue(check_workflow.check_native_required(changed))
            with self.subTest(platform=name):
                changed = copy.deepcopy(self.document)
                changed["jobs"][name]["strategy"]["matrix"]["include"].pop()
                self.assertTrue(check_workflow.check_native_required(changed))
            with self.subTest(other_platform=name):
                # 機種の数が同じでも、違う機種(Mac の組に Linux)なら拒む。
                changed = copy.deepcopy(self.document)
                changed["jobs"][name]["strategy"]["matrix"]["include"][-1] = {"platform": "linux-x86_64", "runner": "ubuntu-24.04"}
                self.assertTrue(check_workflow.check_native_required(changed))
        self.assertEqual({(name, needs) for name, _, _, needs in check_workflow.R4G_JOBS},
                         {("r4g", "build"), ("r4g-universal", "combine")})
        self.write(".github/workflows/native.yml", json.dumps(mac_scope_form.add_scope(
            {**self.document, "jobs": {k: v for k, v in self.document["jobs"].items() if k != "r4g"}})).encode())
        self.assertTrue(any("r4g" in p for p in check_workflow.check_workflows(self.root)))



class BinaryTests(TempCase):
    def test_static_elf_accepts_both_cpus(self):
        for machine in (62, 183):
            binary_tools.check_static_elf(self.write(str(machine), elf(machine)), machine)

    def test_elf_rejects_dynamic_or_wrong_cpu_or_broken_header(self):
        for data in (elf(183), elf(segment=3), elf(segment=2, needed=True), elf()[:80], b"not ELF"):
            with self.subTest(data=data[:8]), self.assertRaises(ValueError):
                binary_tools.check_static_elf(self.write("binary", data), 62)

    def test_static_pie_without_needed_is_allowed(self):
        binary_tools.check_static_elf(self.write("binary", elf(segment=2)), 62)

    def test_tar_roundtrip_preserves_execute_permissions(self):
        source = self.root / "source"
        self.write("source/dev-workflow", elf(), 0o755)
        self.write("source/record.json", b"{}\n")
        archive = self.root / "result.tar"
        binary_tools.pack_tar(source, archive, ["dev-workflow", "record.json"])
        result = binary_tools.unpack_tar(archive, self.root / "received", ["dev-workflow", "record.json"])
        self.assertEqual((result / "dev-workflow").stat().st_mode & 0o777, 0o755)
        self.assertEqual((result / "dev-workflow").read_bytes(), elf())

    def test_tar_rejects_links_and_traversal(self):
        for index, name in enumerate(("dev-workflow", "../escape", "/absolute")):
            archive = self.root / f"{index}.tar"
            with tarfile.open(archive, "w") as tar:
                info = tarfile.TarInfo(name)
                info.type = tarfile.SYMTYPE
                info.linkname = "outside"
                info.mode = 0o755
                tar.addfile(info)
            with self.assertRaises(ValueError):
                binary_tools.unpack_tar(archive, self.root / str(index), [name])


class ProbeTests(TempCase):
    def setUp(self):
        super().setUp()
        self.binary = self.write("binary", b"fake executable", 0o755)
        self.write("native/Cargo.toml", b'version = "0.1.0"\n')
        self.info = {"schema_version": 1, "ok": True, "os": "linux", "arch": "x86_64",
                     "native_version": "0.1.0", "source_input_sha256": "b" * 64, "rustc": "rustc 1.99.1 (test)"}
        self.support = SimpleNamespace(require_native_binary=mock.Mock(return_value=self.binary),
                                       run_command=mock.Mock(side_effect=self.command),
                                       snapshot_tree=mock.Mock(return_value={}))
        for patch in (mock.patch.object(check_probe, "source_input_hash", return_value="b" * 64),
                      mock.patch.object(check_probe.platform, "system", return_value="Linux"),
                      mock.patch.object(check_probe.platform, "machine", return_value="x86_64")):
            patch.start()
            self.addCleanup(patch.stop)

    def command(self, argv, **kwargs):
        args = argv[1:]
        output, error, code = b"", b"", 0
        if args == ["probe", "--json"]:
            output = json.dumps(self.info).encode() + b"\n"
        elif args == ["probe", "--self-sha256"]:
            output = hashlib.sha256(self.binary.read_bytes()).hexdigest().encode() + b"\n"
        elif args == ["--version"]:
            output = ("dev-workflow 0.1.0 (source_input_sha256: " + "b" * 64 + ")\n").encode()
        elif args == ["--help"]:
            output = b"--version\n--help\nprobe --json\nprobe --self-sha256\n"
        else:
            code, error = 2, b"invalid arguments\n"
        return SimpleNamespace(returncode=code, stdout=output, stderr=error, timed_out=False)

    def test_valid_probe_uses_support_and_checks_all_four_commands(self):
        self.assertEqual(check_probe.check_probe(self.support, self.root), self.info)
        self.support.require_native_binary.assert_called_once_with()
        self.assertEqual(self.support.run_command.call_count, 14)

    def test_missing_binary_is_failure(self):
        self.support.require_native_binary.side_effect = ValueError("missing binary")
        with self.assertRaisesRegex(ValueError, "missing binary"):
            check_probe.check_probe(self.support, self.root)
        self.support.run_command.assert_not_called()

    def test_source_hash_cpu_and_version_mismatch_fail(self):
        for key, value in (("source_input_sha256", "c" * 64), ("arch", "aarch64"),
                           ("rustc", "rustc 1.98.0 (test)"), ("schema_version", True)):
            original = self.info[key]
            self.info[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                check_probe.check_probe(self.support, self.root)
            self.info[key] = original

    def test_timeout_and_filesystem_changes_fail(self):
        self.support.run_command.side_effect = None
        self.support.run_command.return_value = SimpleNamespace(returncode=0, timed_out=True, stdout=b"", stderr=b"")
        with self.assertRaises(ValueError):
            check_probe.check_probe(self.support, self.root)
        self.support.run_command.side_effect = self.command
        self.support.snapshot_tree.side_effect = [{}, {"created": {}}]
        with self.assertRaisesRegex(ValueError, "作業フォルダ"):
            check_probe.check_probe(self.support, self.root)


class ProbeSupportIntegrationTests(TempCase):
    def setUp(self):
        super().setUp()
        source_hash.git(self.root, "init", "--quiet")
        self.write("native/Cargo.toml", b'version = "0.1.0"\n')
        source_hash.git(self.root, "add", "--", "native/Cargo.toml")
        self.info = {
            "schema_version": 1, "ok": True,
            "os": {"Linux": "linux", "Darwin": "macos"}[check_probe.platform.system()],
            "arch": {"x86_64": "x86_64", "arm64": "aarch64", "aarch64": "aarch64"}[check_probe.platform.machine()],
            "native_version": "0.1.0", "source_input_sha256": source_hash.source_input_hash(self.root),
            "rustc": "rustc 1.99.1 (test)",
        }
        self.binary = self.write("probe", (
            f"#!{sys.executable}\n"
            "import hashlib, json, sys\nfrom pathlib import Path\n"
            f"info = {self.info!r}\n"
            "args = sys.argv[1:]\n"
            "if args == ['probe', '--json']:\n    print(json.dumps(info))\n"
            "elif args == ['probe', '--self-sha256']:\n"
            "    print(hashlib.sha256(Path(__file__).read_bytes()).hexdigest())\n"
            "elif args == ['--version']:\n"
            "    print('dev-workflow 0.1.0 (source_input_sha256: ' + info['source_input_sha256'] + ')')\n"
            "elif args == ['--help']:\n    print('--version\\n--help\\nprobe --json\\nprobe --self-sha256')\n"
            "else:\n    print('invalid arguments', file=sys.stderr)\n    sys.exit(2)\n"
        ).encode(), 0o755)
        self.support = check_probe.load_support()

    def test_actual_support_runs_probe_and_snapshots(self):
        with mock.patch.dict(os.environ, {"DEV_WORKFLOW_TEST_NATIVE_BINARY": str(self.binary)}):
            self.assertEqual(check_probe.check_probe(self.support, self.root), self.info)

    def test_actual_support_detects_side_effects(self):
        with self.binary.open("a") as output:
            output.write("Path('created').write_text('side effect')\n")
        with mock.patch.dict(os.environ, {"DEV_WORKFLOW_TEST_NATIVE_BINARY": str(self.binary)}):
            with self.assertRaisesRegex(ValueError, "作業フォルダ"):
                check_probe.check_probe(self.support, self.root)

    def test_cli_without_binary_fails_with_actual_support(self):
        env = dict(os.environ)
        env.pop("DEV_WORKFLOW_TEST_NATIVE_BINARY", None)
        result = subprocess.run([sys.executable, "-B", check_probe.__file__], env=env,
                                capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, b"")
        self.assertIn("DEV_WORKFLOW_TEST_NATIVE_BINARY が未設定", result.stderr.decode())


class BuildTests(TempCase):
    def test_prepare_installs_comparison_dependencies_with_the_running_python(self):
        with mock.patch.dict(os.environ), mock.patch.object(build, "target_config", return_value=("test-target", None)), \
                mock.patch.object(build, "run") as run:
            os.environ.pop("GITHUB_ACTIONS", None)
            build.prepare("linux-x86_64")
        self.assertEqual(run.call_args_list[0].args[0],
                         [sys.executable, "-m", "pip", "install", "-r", source_hash.ROOT / "requirements-dev.txt"])
        self.assertIn(mock.call(["rustup", "target", "add", "--toolchain", build.TOOLCHAIN, "test-target"]),
                      run.call_args_list)

    def test_prepare_dependency_failure_stops_before_build_tool_setup(self):
        with mock.patch.dict(os.environ), mock.patch.object(build, "target_config", return_value=("test-target", None)), \
                mock.patch.object(build, "run", side_effect=subprocess.CalledProcessError(1, "pip")) as run:
            os.environ.pop("GITHUB_ACTIONS", None)
            with self.assertRaises(subprocess.CalledProcessError):
                build.prepare("linux-x86_64")
        self.assertEqual(run.call_count, 1)

    def run_prepare(self, name, github_actions, outputs=None, fail_at=None):
        """prepare を、run を差し替えて流す。run の呼び出しの一覧と、標準エラーの文字列を返す(失敗は例外のまま上げる)。
        outputs は capture=True の呼び出しの出力(キーは rustup の 2 語目以降の並び)、fail_at は失敗させる呼び出しの並び。"""
        outputs = outputs or {}
        self.calls = []
        self.error_at_call = []
        self.expected_env = None

        def fake(args, **kwargs):
            self.calls.append(mock.call(args, **kwargs))
            self.error_at_call.append(sys.stderr.getvalue())
            key = tuple(args[1:])
            if fail_at is not None and key == tuple(fail_at):
                raise subprocess.CalledProcessError(1, args)
            return outputs.get(key, "") if kwargs.get("capture") else None

        with mock.patch.dict(os.environ), mock.patch.object(build, "target_config", return_value=("test-target", None)), \
                mock.patch.object(build, "run", side_effect=fake), contextlib.redirect_stderr(io.StringIO()) as error:
            if github_actions:
                os.environ["GITHUB_ACTIONS"] = "true"
            else:
                os.environ.pop("GITHUB_ACTIONS", None)
            build.prepare(name)
            self.expected_env = {**os.environ, "RUSTUP_AUTO_INSTALL": "0"}
            self.env_after = dict(os.environ)
        return self.calls, error.getvalue()

    def toolchain_home(self, name="1.99.1-aarch64-unknown-linux-gnu"):
        """入れかけの道具一式の置き場をまねる(部品の一覧が空・部品の記録と clippy と更新の印が残っている)。"""
        home = self.root / name / "rustup-home"
        rustlib = home / "toolchains" / name / "lib" / "rustlib"
        rustlib.mkdir(parents=True)
        (rustlib / "components").write_text("")
        (rustlib / "multirust-config.toml").write_text(
            'config_version = "1"\n[[components]]\npkg = "rust-docs"\n[[components]]\npkg = "clippy-preview"\n')
        (home / "toolchains" / name / "bin").mkdir()
        (home / "toolchains" / name / "bin" / "cargo-clippy").write_text("")
        (home / "update-hashes").mkdir()
        (home / "update-hashes" / name).write_text("hash")
        return home

    CI_MACHINES = (("linux-x86_64", "1.99.1-x86_64-unknown-linux-gnu", "stable-x86_64-unknown-linux-gnu"),
                   ("linux-arm64", "1.99.1-aarch64-unknown-linux-gnu", "stable-aarch64-unknown-linux-gnu"),
                   ("macos-x86_64", "1.99.1-x86_64-apple-darwin", "stable-x86_64-apple-darwin"),
                   ("macos-arm64", "1.99.1-aarch64-apple-darwin", "stable-aarch64-apple-darwin"))

    def test_prepare_removes_installed_toolchain_on_every_ci_machine(self):
        for machine, toolchain, stable in self.CI_MACHINES:
            with self.subTest(machine=machine):
                home = self.toolchain_home(toolchain)
                outputs = {
                    ("toolchain", "list"): f"{stable} (default)\n{toolchain}",
                    ("show", "home"): str(home),
                }
                calls, error = self.run_prepare(machine, True, outputs)
                self.assertEqual([call.args[0] for call in calls], [
                    [sys.executable, "-m", "pip", "install", "-r", source_hash.ROOT / "requirements-dev.txt"],
                    ["rustup", "--version"],
                    ["rustup", "toolchain", "list"],
                    ["rustup", "show", "home"],
                    ["rustup", "toolchain", "uninstall", build.TOOLCHAIN],
                    ["rustup", "toolchain", "install", build.TOOLCHAIN, "--profile", "minimal", "--component", "rustfmt,clippy"],
                    ["rustup", "target", "add", "--toolchain", build.TOOLCHAIN, "test-target"],
                ])
                for call in calls[1:5]:
                    self.assertEqual(call.kwargs["env"], self.expected_env)
                    self.assertEqual(call.kwargs["cwd"], source_hash.ROOT)
                self.assertNotIn("RUSTUP_AUTO_INSTALL", self.env_after)
                # 状態の 1 行は、アンインストールより前に出ている。
                uninstall = self.error_at_call[4]
                self.assertIn("components=空", uninstall)
                self.assertIn("bin/cargo-clippy=あり", uninstall)
                self.assertNotIn("components=空", self.error_at_call[3])
                self.assertIn(toolchain, error)
                self.assertIn("components", error)

    def test_prepare_skips_uninstall_when_toolchain_is_not_listed(self):
        for machine in ("linux-arm64", "macos-arm64"):
            for listing in ("no installed toolchains",
                            "stable-aarch64-unknown-linux-gnu (default)\n1.99.10-aarch64-unknown-linux-gnu"):
                with self.subTest(machine=machine, listing=listing):
                    calls, _ = self.run_prepare(machine, True, {("toolchain", "list"): listing})
                    self.assertEqual([call.args[0][1:3] for call in calls[1:]], [
                        ["--version"], ["toolchain", "list"], ["toolchain", "install"], ["target", "add"]])

    def test_prepare_stops_when_a_rustup_step_fails_on_ci(self):
        for machine, toolchain in (("linux-arm64", "1.99.1-aarch64-unknown-linux-gnu"),
                                   ("macos-arm64", "1.99.1-aarch64-apple-darwin")):
            outputs = {
                ("toolchain", "list"): toolchain,
                ("show", "home"): str(self.toolchain_home(toolchain)),
            }
            for fail_at in (("--version",), ("toolchain", "list"), ("show", "home"),
                            ("toolchain", "uninstall", build.TOOLCHAIN)):
                with self.subTest(machine=machine, fail_at=fail_at):
                    with self.assertRaises(subprocess.CalledProcessError):
                        self.run_prepare(machine, True, outputs, fail_at=fail_at)
                    self.assertEqual(tuple(map(str, self.calls[-1].args[0][1:])), fail_at)
                    self.assertFalse([call for call in self.calls if call.args[0][1:3] == ["toolchain", "install"]])

    def test_prepare_order_is_unchanged_outside_ci(self):
        for name, _, _ in self.CI_MACHINES:
            with self.subTest(name=name):
                calls, _ = self.run_prepare(name, False)
                self.assertEqual([call.args[0][0:3] for call in calls], [
                    [sys.executable, "-m", "pip"], ["rustup", "toolchain", "install"], ["rustup", "target", "add"]])

    def test_toolchain_state_reports_every_item(self):
        name = "1.99.1-aarch64-unknown-linux-gnu"
        home = self.toolchain_home(name)
        line = build.toolchain_state(str(home), name)
        self.assertNotIn("\n", line)
        base = home / "toolchains" / name
        stamps = {base: 1700000000, base / "lib" / "rustlib" / "multirust-config.toml": 1700003600,
                  base / "lib" / "rustlib" / "components": 1700007200}
        for path, stamp in stamps.items():
            os.utime(path, (stamp, stamp))
        line = build.toolchain_state(str(home), name)
        for part in ("道具一式=2023-11-14T22:13:20Z", "multirust-config.toml=2023-11-14T23:13:20Z",
                     "components=2023-11-15T00:13:20Z"):
            self.assertIn(part, line)
        for part in (name, "components=空", "multirust-config.toml=あり", "rust-docs", "clippy-preview",
                     "bin/cargo-clippy=あり", f"update-hashes/{name}=あり", "更新時刻"):
            self.assertIn(part, line)
        rustlib = home / "toolchains" / name / "lib" / "rustlib"
        (rustlib / "components").write_text("rustc-x\ncargo-x\n")
        self.assertIn("components=2 行", build.toolchain_state(str(home), name))
        (rustlib / "components").unlink()
        (rustlib / "multirust-config.toml").unlink()
        (home / "update-hashes" / name).unlink()
        (home / "toolchains" / name / "bin" / "cargo-clippy").unlink()
        line = build.toolchain_state(str(home), name)
        for part in ("components=無し", "multirust-config.toml=無し", "bin/cargo-clippy=無し", f"update-hashes/{name}=無し"):
            self.assertIn(part, line)

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root は権限で止められない")
    def test_toolchain_state_reports_unreadable_items_and_continues(self):
        name = "1.99.1-aarch64-unknown-linux-gnu"
        home = self.toolchain_home(name)
        base = home / "toolchains" / name
        base.chmod(0)
        try:
            line = build.toolchain_state(str(home), name)
        finally:
            base.chmod(0o755)
        for part in ("components=読めない", "multirust-config.toml=読めない", "bin/cargo-clippy=読めない",
                     f"update-hashes/{name}=あり"):
            self.assertIn(part, line)

    def test_wrapper_preserves_cargo_binary_environment_and_remaps_paths(self):
        binary = str(self.root / "dev-workflow")
        result = subprocess.run(
            [source_hash.ROOT / "native/.cargo/rustc-wrapper.sh", sys.executable, "-c",
             "import json, os, sys; print(json.dumps([os.environ['CARGO_BIN_EXE_dev-workflow'], sys.argv[1:]]))"],
            env={**os.environ, "CARGO_BIN_EXE_dev-workflow": binary, "CARGO_TARGET_DIR": str(self.root)},
            check=True, capture_output=True, text=True, timeout=10,
        )
        inherited, arguments = json.loads(result.stdout)
        self.assertEqual(inherited, binary)
        self.assertIn(f"--remap-path-prefix={self.root}=/target", arguments)

    def test_external_settings_cannot_override_source_inputs(self):
        for name in ("RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS", "CARGO_PROFILE_RELEASE_OPT_LEVEL", "CARGO_TARGET_X86_64_UNKNOWN_LINUX_MUSL_LINKER"):
            with mock.patch.dict(os.environ, {name: "test"}, clear=True), self.assertRaises(ValueError):
                build.build_environment(self.root, "linux-x86_64")

    def test_mac_minimum_and_deterministic_time_are_set_in_script(self):
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(build, "run", return_value="/SDK"):
            env = build.build_environment(self.root, "macos-arm64")
        self.assertEqual(env["MACOSX_DEPLOYMENT_TARGET"], "11.0")
        self.assertEqual(env["SOURCE_DATE_EPOCH"], "0")
        self.assertEqual(env["ZERO_AR_DATE"], "1")

    def test_workspace_must_be_outside_repository(self):
        with mock.patch.dict(os.environ, {"CARGO_TARGET_DIR": str(source_hash.ROOT / "native/target")}):
            with self.assertRaises(ValueError):
                build.workspace()

    def test_signature_has_fixed_identifier_and_no_timestamp(self):
        with mock.patch.object(build, "run", return_value="x86_64 arm64") as run:
            build.sign(self.root / "binary")
        self.assertIn("--timestamp=none", run.call_args_list[0].args[0])
        self.assertIn(build.SIGN_ID, run.call_args_list[0].args[0])
        self.assertIn("--verify", run.call_args_list[1].args[0])

    def reproduce_with_bytes(self, second):
        output_dirs = []

        def run(args, *, env=None, capture=False):
            if args[:2] == ["cargo", "build"]:
                target_dir = Path(env["CARGO_TARGET_DIR"])
                self.assertEqual(list(target_dir.iterdir()), [])
                output_dirs.append(target_dir)
                self.assertEqual(args, ["cargo", "build", "--release", "--locked", "-p", "dev-workflow-cli", "--bin", "dev-workflow", "--example", "r4b_contract", "--example", "r4r_contract", "--example", "loop_state_fixture", "--example", "r4e_contract", "--example", "implement_guard_contract", "--example", "r4g_contract", "--example", "diff_snapshot_contract", "--example", "r4a_rest_contract", "--example", "adopt_candidate_contract", "--example", "s2e_contract", "--example", "r4h_contract", "--example", "implementer_choice_contract", "--example", "implement_agent_contract", "--example", "publish_guard_contract", "--example", "loop_permission_contract", "--example", "loop_startup_contract", "--example", "review_agent_contract", "--example", "review_guard_contract", "--example", "integrate_guard_contract", "--target", "test-target"])
                binary = target_dir / "test-target/release/dev-workflow"
                binary.parent.mkdir(parents=True)
                binary.write_bytes(elf() if len(output_dirs) == 1 else second)
                (binary.parent / "examples").mkdir()
                for example in ("r4b_contract", "r4r_contract", "loop_state_fixture", "r4e_contract", "implement_guard_contract", "r4g_contract", "diff_snapshot_contract", "r4a_rest_contract", "adopt_candidate_contract", "s2e_contract", "r4h_contract", "implementer_choice_contract", "implement_agent_contract", "publish_guard_contract", "loop_permission_contract", "loop_startup_contract", "review_agent_contract", "review_guard_contract", "integrate_guard_contract"):
                    (binary.parent / "examples" / example).write_bytes(elf())
            elif args[0] == "cmp":
                subprocess.run(args, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                self.fail(f"unexpected command: {args}")

        with mock.patch.object(build, "target_config", return_value=("test-target", 62)), \
                mock.patch.object(build, "tool_record", return_value={"linker": "test"}), \
                mock.patch.object(build, "identity", return_value={"rustc": "rustc 1.99.1 (test)"}), \
                mock.patch.object(build, "run", side_effect=run), \
                mock.patch.dict(os.environ, {}, clear=True):
            folder = build.reproduce("linux-x86_64", self.root)
        self.assertEqual(len(output_dirs), 2)
        self.assertNotEqual(output_dirs[0], output_dirs[1])
        self.assertTrue(all(not path.exists() for path in output_dirs))
        return folder

    def test_reproduction_uses_two_empty_targets_and_compares_bytes(self):
        folder = self.reproduce_with_bytes(elf())
        record = make_dist.read_json(folder / "record.json")
        self.assertEqual(record["files"]["1/dev-workflow"], record["files"]["2/dev-workflow"])

    def test_reproduction_rejects_different_bytes(self):
        with self.assertRaises(subprocess.CalledProcessError):
            self.reproduce_with_bytes(elf() + b"changed")

    def test_combine_compares_after_both_signatures(self):
        left = self.write("left/1/dev-workflow", b"left1").parent.parent
        right = self.write("right/1/dev-workflow", b"right1").parent.parent
        self.write("left/2/dev-workflow", b"left1")
        self.write("right/2/dev-workflow", b"right1")
        for name in ("left", "right"):
            for number in (1,2):
                self.write(f"{name}/{number}/r4b_contract", b"fixture")
                self.write(f"{name}/{number}/r4r_contract", b"fixture")
                self.write(f"{name}/{number}/loop_permission_contract", b"fixture")
                self.write(f"{name}/{number}/loop_state_fixture", b"loop fixture")
                self.write(f"{name}/{number}/r4g_contract", b"fixture")
                self.write(f"{name}/{number}/r4e_contract", b"fixture")
                self.write(f"{name}/{number}/implement_guard_contract", b"fixture")
                self.write(f"{name}/{number}/diff_snapshot_contract", b"fixture")
                self.write(f"{name}/{number}/r4a_rest_contract", b"fixture")
                self.write(f"{name}/{number}/adopt_candidate_contract", b"fixture")
                self.write(f"{name}/{number}/s2e_contract", b"fixture")
                self.write(f"{name}/{number}/r4h_contract", b"fixture")
                self.write(f"{name}/{number}/implementer_choice_contract", b"fixture")
                self.write(f"{name}/{number}/implement_agent_contract", b"fixture")
                self.write(f"{name}/{number}/publish_guard_contract", b"fixture")
                self.write(f"{name}/{number}/loop_startup_contract", b"fixture")
                self.write(f"{name}/{number}/review_agent_contract", b"fixture")
                self.write(f"{name}/{number}/review_guard_contract", b"fixture")
                self.write(f"{name}/{number}/integrate_guard_contract", b"fixture")
        signed = []

        def sign(path):
            path.write_bytes(path.read_bytes() + b"signed")
            signed.append(path)

        def run(args, *, env=None, capture=False):
            if args[:2] == ["lipo", "-create"]:
                Path(args[-1]).write_bytes(Path(args[2]).read_bytes() + Path(args[3]).read_bytes())
            elif args[0] == "cmp":
                self.assertEqual(list(args[1:]), signed[-2:])
                subprocess.run(args, check=True)
            else:
                return "tool version"

        with mock.patch.object(build, "extract_build", side_effect=[(left, {"targets": {"x86": {}}}), (right, {"targets": {"arm": {}}})]), \
                mock.patch.object(build, "identity", return_value={}), \
                mock.patch.object(build, "run", side_effect=run), \
                mock.patch.object(build, "sign", side_effect=sign), \
                mock.patch.object(build.shutil, "which", return_value=sys.executable):
            build.combine(self.root, self.root)
        # R4H-1(#550)の r4h_contract と R4X-1(#545)の implement_agent_contract の 2 本ずつを足した。
        # R4N(#546)の publish_guard_contract と R4L(#547)の loop_startup_contract の 2 本ずつを足した。
        # R4K(#588)の implementer_choice_contract の 2 本を足した。
        # R4X-4(#567)の review_agent_contract の 2 本を足した。
        # R4V(#590)の review_guard_contract の 2 本を足した。
        # R4M(#605)の integrate_guard_contract の 2 本を足した。
        # R4P-1(#601)の loop_permission_contract の 2 本を足した。
        self.assertEqual(len(signed), 40)
        self.assertEqual({path.name for path in signed},set(build.CI_BINARIES))
        output = binary_tools.unpack_tar(self.root / "macos-universal.tar", self.root / "unpacked", ["dev-workflow", "r4b_contract", "r4r_contract", "loop_state_fixture", "r4e_contract", "implement_guard_contract", "r4g_contract", "diff_snapshot_contract", "r4a_rest_contract", "adopt_candidate_contract", "s2e_contract", "r4h_contract", "implementer_choice_contract", "implement_agent_contract", "publish_guard_contract", "loop_permission_contract", "loop_startup_contract", "review_agent_contract", "review_guard_contract", "integrate_guard_contract", "record.json"])
        self.assertEqual((output / "dev-workflow").read_bytes(), b"left1right1signed")


class ResolveTaskDirTests(TempCase):
    def test_python_version_and_binary_selection_are_mandatory(self):
        support = SimpleNamespace(require_native_binary=mock.Mock(side_effect=ValueError("missing binary")))
        for version in ((3, 9), (3, 11), (3, 12)):
            with mock.patch.object(check_resolve_task_dir.sys, "version_info", version), self.assertRaisesRegex(ValueError, "Python 3.10"):
                check_resolve_task_dir.check_resolve_task_dir(support)
        support.require_native_binary.assert_not_called()
        with mock.patch.object(check_resolve_task_dir.sys, "version_info", (3, 10)), self.assertRaisesRegex(ValueError, "missing binary"):
            check_resolve_task_dir.check_resolve_task_dir(support)

    def test_comparison_requires_both_trees_to_equal_the_initial_tree(self):
        comparison = SimpleNamespace(matches=True, legacy=SimpleNamespace(returncode=0),
                                     before={"before": 1}, legacy_tree={}, native_tree={})
        support = SimpleNamespace(compare_runs=mock.Mock(return_value=comparison))
        with self.assertRaisesRegex(ValueError, "初期のファイル"):
            check_resolve_task_dir.check_case(support, self.root / "binary", self.root / "initial", self.root / "work", [], 0)
        comparison.legacy_tree = comparison.native_tree = comparison.before
        check_resolve_task_dir.check_case(support, self.root / "binary", self.root / "initial", self.root / "work", [], 0)
        comparison.matches = False
        comparison.differences = ("stdout",)
        comparison.native = "native-result"
        with self.assertRaisesRegex(ValueError, "不一致"):
            check_resolve_task_dir.check_case(support, self.root / "binary", self.root / "initial", self.root / "work", [], 0)

    def test_root_does_not_pass_permission_cases(self):
        for check in (check_resolve_task_dir.permission_cases, check_resolve_task_dir.permission_child_metadata_case):
            with mock.patch.object(check_resolve_task_dir.os, "geteuid", return_value=0), self.assertRaisesRegex(ValueError, "通常利用者"):
                check(None, self.root / "binary", self.root)

    def native_non_utf8_result(self, argv, **kwargs):
        # 本体も検査対象の期待値生成も呼ばず、固定した 3 入力の JSON バイトを作る。
        root = os.fsencode(Path(kwargs["cwd"]).resolve())
        if argv[-1] == b"--task-dir=x\xff":
            output = b'{"path": "' + root + b'/x\xff", "source": "profile", "task_dir": "x\xff"}\n'
            code = 0
        elif argv[-1] == b"\xff":
            output = b'{"path": "' + root + b'/\xff/docs/tasks", "source": "default", "task_dir": "docs/tasks"}\n'
            code = 0
        else:
            output = (b'{"candidates": ["\xff", "' + "\ue000".encode() + b'", "' + "\U00010000".encode()
                      + b'"], "error": "' + "タスクディレクトリの候補が複数あります。task_dir を明示してください".encode() + b'"}\n')
            code = 2
        return SimpleNamespace(returncode=code, stdout=output, stderr=b"", timed_out=False)

    def non_utf8_support(self, mutate=None):
        actual = check_probe.load_support()

        def command(argv, **kwargs):
            old = argv[0] == sys.executable
            result = actual.run_command(argv, **kwargs) if old else self.native_non_utf8_result(argv, **kwargs)
            result = SimpleNamespace(**vars(result))
            if mutate:
                mutate(argv, kwargs, result)
            return result

        return SimpleNamespace(snapshot_tree=actual.snapshot_tree, run_command=mock.Mock(side_effect=command))

    def test_non_utf8_both_modes_use_actual_legacy_and_independent_native_bytes(self):
        support = self.non_utf8_support()
        # policy の新しい Python でも、子の traceback 表示を比較元の 3.10 と同じ形にする。
        with mock.patch.dict(os.environ, {"PYTHONNODEBUGRANGES": "1"}):
            total = check_resolve_task_dir.non_utf8_cases(support, self.root / "binary", self.root)
        self.assertIn(total, (2, 6))  # APFS の実在名の拒否だけは、明示値の 2 件を必須にする。
        if total == 2:
            self.assertEqual(check_resolve_task_dir.platform.system(), "Darwin")
        calls = support.run_command.call_args_list
        self.assertEqual(len(calls), total * 3)
        for probe, legacy, native in zip(calls[::3], calls[1::3], calls[2::3]):
            self.assertEqual(probe.kwargs, legacy.kwargs)
            self.assertEqual(probe.args[0][:3], legacy.args[0][:3])
            self.assertEqual(probe.args[0][4:], legacy.args[0][4:])
            self.assertIn("sys.stdout.encoding, sys.stdout.errors", probe.args[0][3])
            self.assertEqual(legacy.kwargs["env"], native.kwargs["env"])
            self.assertEqual(legacy.kwargs["env"]["PYTHONNODEBUGRANGES"], "1")
        self.assertEqual({call.kwargs["env"]["PYTHONIOENCODING"] for call in calls},
                         {"utf-8:strict", "utf-8:surrogateescape"})

    def test_non_utf8_rejects_wrong_exceptions_results_streams_and_expected_bytes(self):
        for mode in ("strict", "surrogateescape"):
            work = self.root / mode
            work.mkdir()
            initial = work / "initial"
            initial.mkdir()
            support = self.non_utf8_support()
            check_resolve_task_dir.check_non_utf8_case(support, self.root / "binary", initial, work / "valid", "explicit", mode)
            calls = support.run_command.call_args_list
            old = check_probe.load_support().run_command(*calls[1].args, **calls[1].kwargs)
            new = self.native_non_utf8_result(*calls[2].args, **calls[2].kwargs)
            old = SimpleNamespace(**vars(old))
            folders = [work / "valid" / side for side in ("legacy", "native")]
            payloads = [check_resolve_task_dir.non_utf8_expectation("explicit", folder)[1] for folder in folders]
            mutations = [("old-timeout", "old", "timed_out", True), ("new-timeout", "new", "timed_out", True),
                         ("old-code", "old", "returncode", 2), ("new-code", "new", "returncode", 1),
                         ("new-stderr", "new", "stderr", b"diagnostic"),
                         ("new-stdout", "new", "stdout", new.stdout.replace(b"\xff", b"?")),
                         ("new-space", "new", "stdout", new.stdout.replace(b'": ', b'":'))]
            if mode == "strict":
                self.assertIn(b"UnicodeEncodeError:", old.stderr)
                for label, before, after in (
                    ("type", b"UnicodeEncodeError:", b"ValueError:"),
                    ("encoding", b"'utf-8'", b"'ascii'"),
                    ("character", b"\\udcff", b"\\udcfe"),
                    ("reason", b"surrogates not allowed", b"invalid start byte"),
                    ("function", b"in main\n", b"in resolve\n"),
                    ("statement", b"json.dumps(result,", b"json.dumps(payload,"),
                    ("source", os.fsencode(check_resolve_task_dir.LEGACY), b"other.py"),
                ):
                    altered = old.stderr.replace(before, after)
                    self.assertNotEqual(altered, old.stderr)
                    mutations.append((label, "old", "stderr", altered))
                position = re.sub(rb"in position [0-9]+:", b"in position 0:", old.stderr)
                line = re.sub(rb", line [0-9]+, in main", b", line 1, in main", old.stderr)
                self.assertNotEqual(position, old.stderr)
                self.assertNotEqual(line, old.stderr)
                mutations.extend([("position", "old", "stderr", position), ("line", "old", "stderr", line),
                                  ("extra-exception", "old", "stderr", b"RuntimeError: unexpected\n" + old.stderr),
                                  ("old-stdout", "old", "stdout", b"unexpected"),
                                  ("old-success", "old", "returncode", 0)])
            else:
                mutations.extend([("old-stderr", "old", "stderr", b"diagnostic"),
                                  ("old-stdout", "old", "stdout", old.stdout.replace(b"\xff", b"?")),
                                  ("old-code-one", "old", "returncode", 1)])
            for name, side, field, value in mutations:
                changed_old, changed_new = copy.copy(old), copy.copy(new)
                setattr(changed_old if side == "old" else changed_new, field, value)
                with self.subTest(mode=mode, mutation=name), self.assertRaises(ValueError):
                    check_resolve_task_dir.check_non_utf8_results(changed_old, changed_new, mode=mode,
                                                                 payloads=payloads, code=0, folders=folders)
            if mode == "surrogateescape":
                old.stdout = old.stdout.replace(b"\xff", b"?")
                new.stdout = new.stdout.replace(b"\xff", b"?")
                with self.assertRaises(ValueError):
                    check_resolve_task_dir.check_non_utf8_results(old, new, mode=mode, payloads=payloads, code=0, folders=folders)

    def test_non_utf8_candidate_context_and_resolution_exit_code_are_exact(self):
        folders = [self.root / side for side in ("legacy", "native")]
        for folder in folders:
            folder.mkdir()
        payloads = [check_resolve_task_dir.non_utf8_expectation("candidates", folder)[1] for folder in folders]
        # 候補名を作れない APFS でも、専用判定の拒否検査は省かない。
        old = SimpleNamespace(returncode=1, stdout=b"", timed_out=False,
                              stderr=check_resolve_task_dir.strict_exception(payloads[0], 2))
        new = self.native_non_utf8_result(["binary", "resolve-task-dir", "--project-root", "."], cwd=folders[1])
        check_resolve_task_dir.check_non_utf8_results(old, new, mode="strict", payloads=payloads, code=2, folders=folders)
        for before, after in ((b"legacy_task_dir.ResolutionError:", b"RuntimeError:"),
                              (b"in resolve\n", b"in unrelated\n"),
                              (b"json.dumps(payload,", b"json.dumps(result,")):
            changed = copy.copy(old)
            changed.stderr = old.stderr.replace(before, after)
            self.assertNotEqual(changed.stderr, old.stderr)
            with self.subTest(before=before), self.assertRaises(ValueError):
                check_resolve_task_dir.check_non_utf8_results(changed, new, mode="strict", payloads=payloads, code=2, folders=folders)
        for code in (0, 1):
            changed = copy.copy(new)
            changed.returncode = code
            with self.subTest(code=code), self.assertRaises(ValueError):
                check_resolve_task_dir.check_non_utf8_results(old, changed, mode="strict", payloads=payloads, code=2, folders=folders)

    def test_non_utf8_requires_actual_stdout_settings_and_unchanged_trees(self):
        for mode in ("strict", "surrogateescape"):
            for mutation in ("encoding", "errors", "probe-code", "probe-stderr", "probe-timeout", "old-content", "new-content", "mode", "link", "kind"):
                work = self.root / (mode + "-" + mutation)
                work.mkdir()
                initial = work / "initial"
                initial.mkdir()
                (initial / "unchanged").write_bytes(b"original")
                (initial / "unchanged").chmod(0o644)
                (initial / "link").symlink_to("unchanged")

                def mutate(argv, kwargs, result):
                    old = argv[0] == sys.executable
                    probe = old and "sys.stdout.encoding, sys.stdout.errors" in argv[3]
                    folder = kwargs["cwd"]
                    if probe:
                        if mutation == "encoding":
                            result.stdout = result.stdout.replace(b"utf-8", b"ascii")
                        elif mutation == "errors":
                            result.stdout = result.stdout.replace(mode.encode(), b"replace")
                        elif mutation == "probe-code":
                            result.returncode = 1
                        elif mutation == "probe-stderr":
                            result.stderr = b"diagnostic"
                        elif mutation == "probe-timeout":
                            result.timed_out = True
                    elif (mutation == "old-content" and old) or (mutation == "new-content" and not old):
                        (folder / "unchanged").write_bytes(b"changed")
                    elif mutation == "mode":
                        (folder / "unchanged").chmod(0o600)
                    elif mutation == "link":
                        (folder / "link").unlink()
                        (folder / "link").symlink_to("absent")
                    elif mutation == "kind":
                        (folder / "unchanged").unlink()
                        (folder / "unchanged").mkdir()

                with self.subTest(mode=mode, mutation=mutation), self.assertRaises(ValueError):
                    check_resolve_task_dir.check_non_utf8_case(self.non_utf8_support(mutate), self.root / "binary",
                                                              initial, work / "case", "explicit", mode)

    def test_non_utf8_only_skips_name_creation_eilseq_on_mac(self):
        for system, error, skipped in (("Darwin", errno.EILSEQ, True), ("Darwin", errno.EACCES, False),
                                       ("Linux", errno.EILSEQ, False)):
            work = self.root / (system + str(error))
            work.mkdir()

            def state(root, directory):
                if directory == os.fsdecode(b"\xff"):
                    raise OSError(error, "name creation failed")

            with mock.patch.object(check_resolve_task_dir.platform, "system", return_value=system), \
                    mock.patch.object(check_resolve_task_dir, "state", side_effect=state), \
                    mock.patch.object(check_resolve_task_dir, "check_non_utf8_case") as check, \
                    mock.patch("builtins.print") as report:
                if skipped:
                    self.assertEqual(check_resolve_task_dir.non_utf8_cases(None, self.root / "binary", work), 2)
                    self.assertIn("EILSEQ", report.call_args.args[0])
                else:
                    with self.assertRaises(OSError):
                        check_resolve_task_dir.non_utf8_cases(None, self.root / "binary", work)
                    report.assert_not_called()
                self.assertEqual([(call.args[-2], call.args[-1]) for call in check.call_args_list],
                                 [("explicit", "strict"), ("explicit", "surrogateescape")])
        work = self.root / "execution-error"
        work.mkdir()
        with mock.patch.object(check_resolve_task_dir.platform, "system", return_value="Darwin"), \
                mock.patch.object(check_resolve_task_dir, "state"), \
                mock.patch.object(check_resolve_task_dir, "check_non_utf8_case", side_effect=[None, None, OSError(errno.EILSEQ, "execution failed")]), \
                self.assertRaises(OSError):
            check_resolve_task_dir.non_utf8_cases(None, self.root / "binary", work)

    def test_normal_comparison_rejects_the_same_strict_output_difference(self):
        actual = check_probe.load_support()
        initial = self.root / "initial"
        initial.mkdir()
        original_run = actual.run_command

        def command(argv, **kwargs):
            if argv[0] == sys.executable:
                return original_run(argv, **kwargs)
            return self.native_non_utf8_result(argv, **kwargs)

        with mock.patch.dict(os.environ, {"PYTHONIOENCODING": "utf-8:strict"}), \
                mock.patch.object(actual, "run_command", side_effect=command), self.assertRaisesRegex(ValueError, "不一致"):
            check_resolve_task_dir.check_case(actual, self.root / "binary", initial, self.root / "case",
                                              ["--project-root", ".", b"--task-dir=x\xff"], 0)
        self.assertNotIn("non-utf8-explicit", [case[0] for case in check_resolve_task_dir.cases()])
        self.assertIn((["--project-root=.", b"--unknown\xff"], 2), list(check_resolve_task_dir.parser_cases()))

    @unittest.skipIf(os.geteuid() == 0, "0400 の権限拒否は通常利用者が必須。実バイナリの比較では root を失敗にする")
    def test_child_metadata_permission_checks_each_output_exactly_and_restores_the_tree(self):
        actual_support = check_probe.load_support()
        for mutation in (None, "type", "errno", "path", "old-stdout", "json-key", "json-space", "new-stderr", "timeout", "code", "mode", "content"):
            parent = self.root / (mutation or "valid")
            parent.mkdir()

            def command(argv, **kwargs):
                folder = Path(argv[-1])
                self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o400)
                self.assertNotEqual(kwargs["cwd"], folder)
                target = folder.resolve(strict=True) / "child"
                error = str(PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(target)))
                old = argv[0] == sys.executable
                result = SimpleNamespace(returncode=1, stdout=b"", stderr=b"", timed_out=False)
                if old:
                    result.stderr = ("Traceback (most recent call last):\n  test frame\nPermissionError: " + error + "\n").encode()
                    if mutation == "type":
                        result.stderr = result.stderr.replace(b"PermissionError:", b"FileNotFoundError:")
                    elif mutation == "errno":
                        result.stderr = result.stderr.replace(f"[Errno {errno.EACCES}]".encode(), b"[Errno 2]")
                    elif mutation == "path":
                        result.stderr = result.stderr.replace(os.fsencode(target), os.fsencode(target) + b"-wrong")
                    elif mutation == "old-stdout":
                        result.stdout = b"unexpected output"
                    elif mutation == "mode":
                        folder.chmod(0o500)
                    elif mutation == "content":
                        folder.chmod(0o700)
                        (folder / "child/進行中_作業.md").write_bytes(b"changed")
                        folder.chmod(0o400)
                else:
                    result.stdout = (json.dumps({"error": error}, ensure_ascii=False, sort_keys=True) + "\n").encode()
                    if mutation == "json-key":
                        result.stdout = result.stdout.replace(b'"error"', b'"other"')
                    elif mutation == "json-space":
                        result.stdout = result.stdout.replace(b'": ', b'":')
                    elif mutation == "new-stderr":
                        result.stderr = b"unexpected diagnostic"
                    elif mutation == "timeout":
                        result.timed_out = True
                    elif mutation == "code":
                        result.returncode = 2
                return result

            support = SimpleNamespace(snapshot_tree=actual_support.snapshot_tree,
                                      run_command=mock.Mock(side_effect=command))
            with self.subTest(mutation=mutation):
                if mutation is None:
                    check_resolve_task_dir.permission_child_metadata_case(support, self.root / "binary", parent)
                    self.assertEqual(support.run_command.call_count, 2)
                else:
                    with self.assertRaises(ValueError):
                        check_resolve_task_dir.permission_child_metadata_case(support, self.root / "binary", parent)
                for side in ("legacy", "native"):
                    folder = parent / ("permission-child-metadata-" + side)
                    initial = parent / "permission-initial-child-metadata"
                    self.assertEqual(stat.S_IMODE(folder.stat().st_mode), stat.S_IMODE(initial.stat().st_mode))

    def test_main_returns_failure_for_version_missing_binary_and_comparison_errors(self):
        for error in (ValueError("Python 3.10"), ValueError("missing binary"), ValueError("comparison differs")):
            with mock.patch.object(check_resolve_task_dir, "check_resolve_task_dir", side_effect=error):
                self.assertEqual(check_resolve_task_dir.main(), 1)

    def test_actual_cli_rejects_missing_empty_absent_and_non_executable_binary(self):
        path = self.write("not-executable", b"not an executable", 0o644)
        for value in (None, "", str(self.root / "absent"), str(path)):
            environment = dict(os.environ)
            if value is None:
                environment.pop("DEV_WORKFLOW_TEST_NATIVE_BINARY", None)
            else:
                environment["DEV_WORKFLOW_TEST_NATIVE_BINARY"] = value
            result = subprocess.run([sys.executable, "-B", check_resolve_task_dir.__file__], env=environment,
                                    capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout, b"")
            self.assertTrue(result.stderr.startswith(b"ERROR:"))


class ResolveTaskDirConnectionTests(TempCase):
    def test_probe_runs_both_required_checks_with_the_same_binary_and_python(self):
        binary = self.root / "binary"
        with mock.patch.object(build, "run") as run:
            build.probe(binary)
        self.assertEqual([call.args[0] for call in run.call_args_list], [
            [sys.executable, "-B", source_hash.ROOT / "native/ci/check_probe.py"],
            [sys.executable, "-B", source_hash.ROOT / "native/ci/check_resolve_task_dir.py"]])
        self.assertTrue(all(call.kwargs["env"]["DEV_WORKFLOW_TEST_NATIVE_BINARY"] == str(binary)
                            for call in run.call_args_list))
        with mock.patch.object(build, "run", side_effect=[None, subprocess.CalledProcessError(1, "comparison")]):
            with self.assertRaises(subprocess.CalledProcessError):
                build.probe(binary)

    def test_build_and_reproduce_check_each_of_the_two_binaries_for_all_four_platforms(self):
        for command in ("build", "reproduce"):
            for target in build.TARGETS:
                with mock.patch.object(sys, "argv", ["build.py", command, "--platform", target]), \
                        mock.patch.object(build, "workspace", return_value=self.root), \
                        mock.patch.object(build, "quality"), \
                        mock.patch.object(build, "reproduce", return_value=self.root), \
                        mock.patch.object(build, "pack_tar"), \
                        mock.patch.object(build, "r4b_probe"), \
                        mock.patch.object(build, "r4r_probe"), \
                        mock.patch.object(build, "loop_state_probe"), \
                        mock.patch.object(build, "probe") as probe:
                    self.assertEqual(build.main(), 0)
                    self.assertEqual(probe.call_args_list, [mock.call(self.root / "1/dev-workflow"), mock.call(self.root / "2/dev-workflow")])
                with mock.patch.object(sys, "argv", ["build.py", command, "--platform", target]), \
                        mock.patch.object(build, "workspace", return_value=self.root), \
                        mock.patch.object(build, "quality"), \
                        mock.patch.object(build, "reproduce", return_value=self.root), \
                        mock.patch.object(build, "r4b_probe"), \
                        mock.patch.object(build, "r4r_probe"), \
                        mock.patch.object(build, "loop_state_probe"), \
                        mock.patch.object(build, "probe", side_effect=subprocess.CalledProcessError(1, "comparison")):
                    self.assertEqual(build.main(), 1)

    def test_signed_universal_binary_runs_both_checks_and_propagates_failure(self):
        with mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                mock.patch.object(build, "run", return_value="arm64 x86_64"), \
                mock.patch.object(build, "r4b_probe"), \
                mock.patch.object(build, "r4r_probe"), \
                mock.patch.object(build, "loop_state_probe"), \
                        mock.patch.object(build, "probe") as probe:
            build.verify_universal(self.root, self.root)
            probe.assert_called_once_with(self.root / "dev-workflow")
            probe.side_effect = subprocess.CalledProcessError(1, "comparison")
            with self.assertRaises(subprocess.CalledProcessError):
                build.verify_universal(self.root, self.root)

    def test_workflow_requires_fixed_python_after_the_initial_policy_check(self):
        document = opened_workflow()
        for job in ("build", "verify-universal"):
            steps = document["jobs"][job]["steps"]
            python_step = steps[2]
            self.assertEqual(python_step["uses"], "actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0")
            self.assertEqual(python_step["with"], {"python-version": "3.10.11"})
            for mutation in ("remove", "late", "early", "version", "cache", "tag"):
                changed = copy.deepcopy(document)
                altered = changed["jobs"][job]["steps"]
                if mutation == "remove":
                    altered.pop(2)
                elif mutation == "late":
                    altered.append(altered.pop(2))
                elif mutation == "early":
                    altered.insert(1, altered.pop(2))
                elif mutation == "version":
                    altered[2]["with"]["python-version"] = "3.11"
                elif mutation == "cache":
                    altered[2]["with"]["cache"] = "pip"
                elif mutation == "tag":
                    altered[2]["uses"] = "actions/setup-python@v7"
                with self.subTest(job=job, mutation=mutation):
                    self.assertTrue(check_workflow.check_document(changed))


class R4BConnectionTests(TempCase):
    def test_quality_requires_example_tests_and_comparison_failure_is_fatal(self):
        # quality は R4R の対応表の照合で一覧(capture)を読むので、その呼び出しには空の一覧を返す。
        with mock.patch.object(build,"build_environment",return_value={}),mock.patch.object(build,"run",side_effect=lambda args,*,env=None,capture=False:"" if capture else None) as run:
            build.quality("linux-x86_64",self.root)
        self.assertIn(["cargo","test","--locked","-p","dev-workflow-cli","--example","r4b_contract"],[call.args[0] for call in run.call_args_list])
        fixture=self.root/"r4b_contract"
        with mock.patch.object(build,"run") as run:
            build.r4b_probe(fixture)
        self.assertEqual(run.call_args.args[0],[sys.executable,"-B",source_hash.ROOT/"native/ci/check_r4b.py","--fixture",fixture])
        with mock.patch.object(build,"run",side_effect=subprocess.CalledProcessError(1,"comparison")):
            with self.assertRaises(subprocess.CalledProcessError):build.r4b_probe(fixture)

    def test_each_build_and_signed_cpu_requires_r4b_comparison(self):
        for command in ("build","reproduce"):
            for platform_name in build.TARGETS:
                with mock.patch.object(sys,"argv",["build.py",command,"--platform",platform_name]),mock.patch.object(build,"workspace",return_value=self.root),mock.patch.object(build,"quality"),mock.patch.object(build,"reproduce",return_value=self.root),mock.patch.object(build,"pack_tar"),mock.patch.object(build,"probe"),mock.patch.object(build,"r4r_probe"),mock.patch.object(build,"loop_state_probe"),mock.patch.object(build,"r4b_probe") as check:
                    self.assertEqual(build.main(),0)
                    self.assertEqual(check.call_args_list,[mock.call(self.root/"1/r4b_contract"),mock.call(self.root/"2/r4b_contract")])
                    check.side_effect=subprocess.CalledProcessError(1,"R4B")
                    self.assertEqual(build.main(),1)
        with mock.patch.object(build,"extract_universal",return_value=(self.root,{})),mock.patch.object(build,"run",return_value="arm64 x86_64"),mock.patch.object(build,"probe"),mock.patch.object(build,"r4r_probe"),mock.patch.object(build,"loop_state_probe"),mock.patch.object(build,"r4b_probe") as check:
            build.verify_universal(self.root,self.root)
            check.assert_called_once_with(self.root/"r4b_contract")
            check.side_effect=subprocess.CalledProcessError(1,"R4B")
            with self.assertRaises(subprocess.CalledProcessError):build.verify_universal(self.root,self.root)

    def test_transfer_file_allowlist_and_hashes_are_exact(self):
        for name in build.BUILD_FILES:self.write(name,b"fixture",0o755)
        record={"files":{name:binary_tools.sha256(self.root/name) for name in build.BUILD_FILES}}
        make_dist.write_json(self.root/"record.json",record)
        with mock.patch.object(build,"identity",return_value={}):
            self.assertEqual(build.read_record(self.root),record)
            for mutation in ("missing","hash","unlisted","extra-record"):
                changed=copy.deepcopy(record)
                fixture=self.root/"1/r4b_contract"
                if mutation=="missing":fixture.rename(self.root/"saved")
                elif mutation=="hash":fixture.write_bytes(b"changed")
                elif mutation=="unlisted":self.write("unexpected",b"x")
                else:changed['files']['unexpected']='0'*64
                make_dist.write_json(self.root/"record.json",changed)
                with self.assertRaises(ValueError):build.read_record(self.root)
                if mutation=="missing":(self.root/"saved").rename(fixture)
                elif mutation=="hash":fixture.write_bytes(b"fixture")
                elif mutation=="unlisted":(self.root/"unexpected").unlink()
            make_dist.write_json(self.root/"record.json",record)

    def test_fixture_is_not_a_distribution_binary(self):
        self.assertEqual(build.CI_BINARIES,("dev-workflow","r4b_contract","r4r_contract","loop_state_fixture", "r4e_contract", "implement_guard_contract", "r4g_contract","diff_snapshot_contract","r4a_rest_contract","adopt_candidate_contract","s2e_contract","r4h_contract","implementer_choice_contract","implement_agent_contract", "publish_guard_contract", "loop_permission_contract", "loop_startup_contract", "review_agent_contract", "review_guard_contract", "integrate_guard_contract"))
        self.assertFalse(any("r4b" in path or "r4r" in path or "r4e" in path or "r4g" in path or "r4a_rest" in path for path in make_dist.BINARY_PATHS))
        self.assertFalse(any("loop_state" in path for path in make_dist.BINARY_PATHS))
        self.assertEqual(set(build.BUILD_FILES),{f"{number}/{name}" for number in (1,2) for name in ("dev-workflow","r4b_contract","r4r_contract","loop_state_fixture", "r4e_contract", "implement_guard_contract", "r4g_contract","diff_snapshot_contract","r4a_rest_contract","adopt_candidate_contract","s2e_contract","r4h_contract","implementer_choice_contract","implement_agent_contract", "publish_guard_contract", "loop_permission_contract", "loop_startup_contract", "review_agent_contract", "review_guard_contract", "integrate_guard_contract")})


class R4RConnectionTests(TempCase):
    def test_quality_requires_example_tests_and_map_check(self):
        listing = "restore_taskmd::tests::test_prepare_failure_keeps_original: test\n"

        def run(args, *, env=None, capture=False):
            if capture:
                return listing if "--ignored" not in args else ""
            return None
        with mock.patch.object(build,"build_environment",return_value={}),mock.patch.object(build,"run",side_effect=run) as called:
            build.quality("linux-x86_64",self.root)
        commands=[call.args[0] for call in called.call_args_list]
        base=["cargo","test","--locked","-p","dev-workflow-cli","--example","r4r_contract"]
        self.assertIn(base,commands)
        self.assertIn([*base,"--","--list"],commands)
        self.assertIn([*base,"--","--list","--ignored"],commands)
        checks=[command for command in commands if command[:3]==[sys.executable,"-B",source_hash.ROOT/"native/ci/check_r4r.py"]]
        self.assertEqual(len(checks),1)
        self.assertEqual(checks[0][3::2],["--map-list","--map-ignored"])
        self.assertLess(commands.index(base),commands.index(checks[0]))
        # 対応表の照合の失敗は品質の失敗。
        def failing(args, *, env=None, capture=False):
            if capture:
                return ""
            if "check_r4r.py" in str(args):
                raise subprocess.CalledProcessError(1,"map")
            return None
        with mock.patch.object(build,"build_environment",return_value={}),mock.patch.object(build,"run",side_effect=failing):
            with self.assertRaises(subprocess.CalledProcessError):build.quality("linux-x86_64",self.root)

    def test_probe_command_and_failure_is_fatal(self):
        fixture=self.root/"r4r_contract"
        with mock.patch.object(build,"run") as run:
            build.r4r_probe(fixture)
        self.assertEqual(run.call_args.args[0],[sys.executable,"-B",source_hash.ROOT/"native/ci/check_r4r.py","--fixture",fixture])
        with mock.patch.object(build,"run",side_effect=subprocess.CalledProcessError(1,"comparison")):
            with self.assertRaises(subprocess.CalledProcessError):build.r4r_probe(fixture)

    def test_each_build_and_signed_cpu_requires_r4r_comparison(self):
        for command in ("build","reproduce"):
            for platform_name in build.TARGETS:
                with mock.patch.object(sys,"argv",["build.py",command,"--platform",platform_name]),mock.patch.object(build,"workspace",return_value=self.root),mock.patch.object(build,"quality"),mock.patch.object(build,"reproduce",return_value=self.root),mock.patch.object(build,"pack_tar"),mock.patch.object(build,"probe"),mock.patch.object(build,"r4b_probe"),mock.patch.object(build,"loop_state_probe"),mock.patch.object(build,"r4r_probe") as check:
                    self.assertEqual(build.main(),0)
                    self.assertEqual(check.call_args_list,[mock.call(self.root/"1/r4r_contract"),mock.call(self.root/"2/r4r_contract")])
                    check.side_effect=subprocess.CalledProcessError(1,"R4R")
                    self.assertEqual(build.main(),1)
        with mock.patch.object(build,"extract_universal",return_value=(self.root,{})),mock.patch.object(build,"run",return_value="arm64 x86_64"),mock.patch.object(build,"probe"),mock.patch.object(build,"r4b_probe"),mock.patch.object(build,"loop_state_probe"),mock.patch.object(build,"r4r_probe") as check:
            build.verify_universal(self.root,self.root)
            check.assert_called_once_with(self.root/"r4r_contract")
            check.side_effect=subprocess.CalledProcessError(1,"R4R")
            with self.assertRaises(subprocess.CalledProcessError):build.verify_universal(self.root,self.root)

    def test_reproduce_builds_and_extracts_all_examples(self):
        self.assertEqual(build.EXAMPLES,("r4b_contract","r4r_contract","loop_state_fixture", "r4e_contract", "implement_guard_contract", "r4g_contract","diff_snapshot_contract","r4a_rest_contract", "adopt_candidate_contract", "s2e_contract", "r4h_contract", "implementer_choice_contract", "implement_agent_contract", "publish_guard_contract", "loop_permission_contract", "loop_startup_contract", "review_agent_contract", "review_guard_contract", "integrate_guard_contract"))
        self.assertTrue(set(build.EXAMPLES)<=set(build.CI_BINARIES))


class S2LConnectionTests(TempCase):
    def test_quality_requires_units_and_mutations_once_on_all_platforms(self):
        for platform_name in build.TARGETS:
            with mock.patch.object(build,"build_environment",return_value={}),mock.patch.object(build,"run",side_effect=lambda args,*,env=None,capture=False:"" if capture else None) as run:
                build.quality(platform_name,self.root)
            commands=[call.args[0]for call in run.call_args_list]
            for name in ('check_loop_state_units.py','check_loop_state_mutations.py'):
                self.assertEqual(commands.count([sys.executable,'-B',source_hash.ROOT/'native/ci'/name]),1)
            self.assertNotIn(['cargo','test','--locked','-p','dev-workflow-cli','--example','loop_state_fixture'],commands)

    def test_each_build_and_signed_cpu_requires_cli_and_selftest(self):
        for platform_name in build.TARGETS:
            with mock.patch.object(sys,'argv',['build.py','build','--platform',platform_name]),mock.patch.object(build,'workspace',return_value=self.root),mock.patch.object(build,'quality'),mock.patch.object(build,'reproduce',return_value=self.root),mock.patch.object(build,'pack_tar'),mock.patch.object(build,'probe'),mock.patch.object(build,'r4b_probe'),mock.patch.object(build,'r4r_probe'),mock.patch.object(build,'loop_state_probe')as check:
                self.assertEqual(build.main(),0)
                self.assertEqual(check.call_args_list,[mock.call(self.root/'1/loop_state_fixture'),mock.call(self.root/'2/loop_state_fixture')])
                check.side_effect=subprocess.CalledProcessError(1,'S2L');self.assertEqual(build.main(),1)
        with mock.patch.object(build,'extract_universal',return_value=(self.root,{})),mock.patch.object(build,'run',return_value='arm64 x86_64'),mock.patch.object(build,'probe'),mock.patch.object(build,'r4b_probe'),mock.patch.object(build,'r4r_probe'),mock.patch.object(build,'loop_state_probe')as check:
            build.verify_universal(self.root,self.root);check.assert_called_once_with(self.root/'loop_state_fixture')
            check.side_effect=subprocess.CalledProcessError(1,'S2L')
            with self.assertRaises(subprocess.CalledProcessError):build.verify_universal(self.root,self.root)
        fixture=self.root/'loop_state_fixture'
        with mock.patch.object(build,'run')as run:build.loop_state_probe(fixture)
        self.assertEqual([c.args[0]for c in run.call_args_list],[[sys.executable,'-B',source_hash.ROOT/'native/ci'/name,'--fixture',fixture]for name in ('check_loop_state.py','test_loop_state.py')])
        with mock.patch.object(build,'run',side_effect=subprocess.CalledProcessError(1,'S2L')):
            with self.assertRaises(subprocess.CalledProcessError):build.loop_state_probe(fixture)

class R4UConnectionTests(TempCase):
    """R4U(#480)の比較を、build ではなくジョブ r4u(build.py r4u)で流す(2026-11-12 12:59 の決定)。"""

    R4U_RUN = "python3 -B native/ci/build.py r4u --platform '${{ matrix.platform }}'"

    def setUp(self):
        super().setUp()
        self.document = opened_workflow()

    def r4u_calls(self, rustc="rustc 1.99.1 (0123456789 2026-10-01)", implementation="CPython", version="3.10.11",
                  failure=None):
        """build.r4u を、道具の呼出しを控えて動かす。戻り値は (呼んだコマンドと環境の列, 起きた例外か None)。"""
        commands = []

        def run(args, *, env=None, capture=False):
            commands.append((list(args), env))
            if args[:2] == ["rustc", "--version"]:
                return rustc
            if failure is not None:
                raise failure
            return "" if capture else None
        error = None
        with mock.patch.object(build, "target_config", return_value=("test-target", None)) as target, \
                mock.patch.object(build, "build_environment", return_value={"LC_ALL": "C"}), \
                mock.patch.object(build.platform, "python_implementation", return_value=implementation), \
                mock.patch.object(build.platform, "python_version", return_value=version), \
                mock.patch.object(build, "run", side_effect=run):
            try:
                build.r4u("linux-x86_64", self.root)
            except (ValueError, subprocess.CalledProcessError) as exc:
                error = exc
        target.assert_called_once_with("linux-x86_64")
        return commands, error

    def test_r4u_checks_rust_and_python_then_runs_the_comparison_with_that_python(self):
        commands, error = self.r4u_calls()
        self.assertIsNone(error)
        self.assertEqual([command for command, _ in commands],
                         [["rustc", "--version"],
                          ["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--test", "check_links", "--",
                           "--r4u-compare"]])
        self.assertEqual(commands[1][1], {"LC_ALL": "C", "R4U_PYTHON": sys.executable})

    def test_r4u_stops_before_the_comparison_for_wrong_rust_or_python(self):
        for changes in ({"rustc": "rustc 1.99.0 (0123456789 2026-09-01)"}, {"rustc": "rustc 1.99.10 (x)"},
                        {"version": "3.10.12"}, {"version": "3.11.4"}, {"implementation": "PyPy"}):
            with self.subTest(changes=changes):
                commands, error = self.r4u_calls(**changes)
                self.assertIsInstance(error, ValueError)
                # 版を確かめる rustc --version のほかは何も呼ばない(比較の cargo test を呼ばない)。
                self.assertEqual([command for command, _ in commands], [["rustc", "--version"]])

    def test_r4u_comparison_failure_is_fatal(self):
        commands, error = self.r4u_calls(failure=subprocess.CalledProcessError(101, "cargo test"))
        self.assertIsInstance(error, subprocess.CalledProcessError)
        self.assertEqual(commands[-1][0][-1], "--r4u-compare")

    def test_main_requires_platform_and_dispatches_r4u(self):
        with mock.patch.object(sys, "argv", ["build.py", "r4u"]), mock.patch.object(build, "r4u") as r4u, \
                mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            build.main()
        r4u.assert_not_called()
        for platform_name in build.TARGETS:
            with mock.patch.object(sys, "argv", ["build.py", "r4u", "--platform", platform_name]), \
                    mock.patch.object(build, "workspace", return_value=self.root), \
                    mock.patch.object(build, "quality") as quality, mock.patch.object(build, "reproduce") as reproduce, \
                    mock.patch.object(build, "r4u") as r4u:
                self.assertEqual(build.main(), 0)
                r4u.assert_called_once_with(platform_name, self.root)
                quality.assert_not_called()
                reproduce.assert_not_called()
                r4u.side_effect = subprocess.CalledProcessError(101, "cargo test")
                with mock.patch("sys.stderr"):
                    self.assertEqual(build.main(), 1)

    def test_build_runs_plain_cargo_test_without_the_comparison(self):
        # build の cargo test --locked は、比較の引数を渡さない(check_links は流していないことを 1 行出すだけ)。
        # quality はほかの担当の手順(例: R4R の r4r_map)で出力を受け取って書くので、受け取るときは空の文字列を返す。
        with mock.patch.object(build, "build_environment", return_value={}), \
                mock.patch.object(build, "run", side_effect=lambda args, *, env=None, capture=False: "" if capture else None) \
                as run:
            build.quality("linux-x86_64", self.root)
        commands = [call.args[0] for call in run.call_args_list]
        self.assertIn(["cargo", "test", "--locked", "--no-fail-fast"], commands)
        self.assertFalse(any("--r4u-compare" in command for command in commands))
        for job in ("build", "verify-universal", "combine", "distribution"):
            self.assertFalse(any(check_workflow.native_build_command(step.get("run")) == "r4u"
                                 for step in self.document["jobs"][job]["steps"]))

    def test_workflow_runs_r4u_in_its_own_job_after_build_on_four_machines(self):
        jobs = self.document["jobs"]
        self.assertEqual(check_workflow.check_document(self.document), [])
        job = jobs["r4u"]
        self.assertEqual(job["needs"], "build")
        self.assertEqual(job["strategy"], jobs["build"]["strategy"])
        self.assertEqual(job["strategy"]["fail-fast"], False)
        self.assertEqual([row["platform"] for row in job["strategy"]["matrix"]["include"]], list(build.TARGETS))
        self.assertEqual(job["runs-on"], "${{ matrix.runner }}")
        self.assertEqual(job["timeout-minutes"], 30)
        # checkout・最初の検査・Python 3.10.11 は build と同じ。Rust の用意は build と同じ prepare。
        self.assertEqual(job["steps"][:3], jobs["build"]["steps"][:3])
        self.assertEqual(job["steps"][3]["run"], "python3 -B native/ci/build.py prepare --platform '${{ matrix.platform }}'")
        self.assertEqual(job["steps"][-1]["run"], self.R4U_RUN)
        self.assertEqual(len(job["steps"]), 5)
        self.assertIn("r4u", jobs["distribution"]["needs"])
        # 足すだけ(既存のジョブの後ろ)。ほかの担当が後ろにジョブを足しても通るよう、最後であることは求めない。
        self.assertGreater(list(jobs).index("r4u"), list(jobs).index("distribution"))

    def test_check_workflow_knows_the_r4u_operation(self):
        prefix = "python3 -B native/ci/build.py "
        self.assertEqual(check_workflow.native_build_command(prefix + "r4u --platform linux-x86_64"), "r4u")
        self.assertEqual(check_workflow.native_build_command(prefix + "r4u"), "r4u")
        for command in ("r4ux", "r4u-", "r4u_compare", "R4U"):
            with self.subTest(command=command):
                self.assertIsNone(check_workflow.native_build_command(prefix + command))

    def test_check_workflow_requires_the_r4u_timeout_python_and_command_form(self):
        for renamed in (False, True):
            base = copy.deepcopy(self.document)
            key = "r4u"
            if renamed:
                # ほかの担当のジョブの名前と重ならない名前にする。
                key = "r4u-renamed-for-test"
                self.assertNotIn(key, base["jobs"])
                base["jobs"][key] = base["jobs"].pop("r4u")
            self.assertEqual(check_workflow.check_document(base), [])
            for value in (None, 0, 15, 29, 31, 60, "30", True):
                changed = copy.deepcopy(base)
                if value is None:
                    changed["jobs"][key].pop("timeout-minutes")
                else:
                    changed["jobs"][key]["timeout-minutes"] = value
                with self.subTest(renamed=renamed, value=value):
                    self.assertTrue(any("timeout-minutes は 30" in error
                                        for error in check_workflow.check_document(changed)))
        for mutation in ("remove", "late", "early", "version"):
            changed = copy.deepcopy(self.document)
            steps = changed["jobs"]["r4u"]["steps"]
            if mutation == "remove":
                steps.pop(2)
            elif mutation == "late":
                steps.append(steps.pop(2))
            elif mutation == "early":
                steps.insert(1, steps.pop(2))
            else:
                steps[2]["with"]["python-version"] = "3.10.12"
            with self.subTest(mutation=mutation):
                self.assertTrue(check_workflow.check_document(changed))
        for arguments in ("--platform linux-x86_64 r4u", "--downloads downloads r4u", "-- r4u"):
            changed = copy.deepcopy(self.document)
            changed["jobs"]["r4u"]["steps"][-1]["run"] = "python3 -B native/ci/build.py " + arguments
            with self.subTest(arguments=arguments):
                self.assertTrue(any("コマンド名をオプションより先" in error
                                    for error in check_workflow.check_document(changed)))
        # build の枠の中で比較を流す形は、上限が合わないので拒む。
        changed = copy.deepcopy(self.document)
        changed["jobs"]["build"]["steps"].append({"run": self.R4U_RUN})
        self.assertTrue(any("timeout-minutes は 30" in error for error in check_workflow.check_document(changed)))

    # check_workflow.py の 3 つの集合: 集合の行の目印と、その行の中で r4u の項目だけに当たる正規表現。
    # 前後の名前に頼らない(ほかの担当が同じ集合に名前を足しても、r4u の項目だけを除ける)。
    R4U_ENTRIES = {
        # 操作の名前は、native_build_command の中の re.match の行。
        "names": (r"python3 -B native/ci/build\.py (", r"\|r4u(?=[|)])"),
        "timeouts": ("native_timeouts = {", r',\s*"r4u": 30(?=\s*[,}])'),
        "comparisons": ('native_build_command(step.get("run")) in {', r',\s*"r4u"(?=\s*[,}])'),
    }

    def remove_r4u(self, source, which):
        """source(check_workflow.py の中身)の 1 つの集合から r4u の項目だけを除く。目印の行と除いた数は 1 つずつ。"""
        marker, pattern = self.R4U_ENTRIES[which]
        lines = source.splitlines(keepends=True)
        found = [index for index, line in enumerate(lines) if marker in line]
        self.assertEqual(len(found), 1, marker)
        line, count = re.subn(pattern, "", lines[found[0]])
        self.assertEqual(count, 1, (which, lines[found[0]]))
        lines[found[0]] = line
        return "".join(lines)

    def without_r4u(self, which):
        """check_workflow.py の 1 つの集合から r4u を除いた版(r4u が欠けたときに何が起きるかを見る)。"""
        import types
        path = Path(check_workflow.__file__)
        module = types.ModuleType("check_workflow_without_r4u")
        module.__file__ = str(path)
        source = self.remove_r4u(path.read_text(encoding="utf-8"), which)
        exec(compile(source, str(path), "exec"), module.__dict__)
        return module

    def test_each_r4u_entry_in_check_workflow_is_needed(self):
        # 操作の名前に r4u が無いと、ジョブ r4u の手順を正しい形の build.py として読めず、実際のワークフローが不合格。
        names = self.without_r4u("names")
        self.assertTrue(any("コマンド名をオプションより先" in error for error in names.check_document(self.document)))
        # 上限の表に r4u が無いと、上限の違うジョブ r4u を通してしまう(実際の check_workflow.py は拒む)。
        timeouts = self.without_r4u("timeouts")
        changed = copy.deepcopy(self.document)
        changed["jobs"]["r4u"]["timeout-minutes"] = 60
        self.assertEqual(timeouts.check_document(changed), [])
        self.assertTrue(check_workflow.check_document(changed))
        # 比較の操作に r4u が無いと、Python 3.10.11 を用意しないジョブ r4u を通してしまう(実際の check_workflow.py は拒む)。
        comparisons = self.without_r4u("comparisons")
        changed = copy.deepcopy(self.document)
        changed["jobs"]["r4u"]["steps"].pop(2)
        self.assertEqual(comparisons.check_document(changed), [])
        self.assertTrue(check_workflow.check_document(changed))

    def test_removing_r4u_does_not_depend_on_the_neighbouring_names(self):
        # ほかの担当(例: R4E #482 の r4e・r4e-universal)が同じ集合の r4u の前か後ろに名前を足した形でも、
        # r4u の項目だけを除き、ほかの名前は残す。
        source = Path(check_workflow.__file__).read_text(encoding="utf-8")
        others = {"names": ("|r4e|r4e-universal", "|r4u"),
                  "timeouts": (', "r4e": 30, "r4e-universal": 30', ', "r4u": 30'),
                  "comparisons": (', "r4e", "r4e-universal"', ', "r4u"')}
        for which, (extra, entry) in others.items():
            marker, _ = self.R4U_ENTRIES[which]
            line = next(line for line in source.splitlines(keepends=True) if marker in line)
            self.assertEqual(line.count(entry), 1, (which, line))
            for place in ("before", "after"):
                added = line.replace(entry, extra + entry if place == "before" else entry + extra)
                with self.subTest(which=which, place=place):
                    removed = self.remove_r4u(source.replace(line, added), which)
                    changed = next(item for item in removed.splitlines(keepends=True) if marker in item)
                    self.assertEqual(changed, added.replace(entry, ""))
                    self.assertIn(extra, changed)
                    self.assertNotIn(entry, changed)


class S3DConnectionTests(TempCase):
    def test_example_unit_test_runs_only_in_linux_builds_without_installing_tools(self):
        # 12:59 の決定の CI の時間: Mac の build では brew も単体検査も流さない(s3d ジョブの型検査の記録で兼ねる)。
        quiet = lambda args, *, env=None, capture=False: "" if capture else None
        for platform_name in build.TARGETS:
            build.s3d_ci.unit_test.reset_mock()
            with self.subTest(platform=platform_name), \
                    mock.patch.object(build, "build_environment", return_value={}), \
                    mock.patch.object(build, "run", side_effect=quiet), \
                    mock.patch.object(build.s3d_ci, "prepare_tools") as tools, \
                    mock.patch.object(build.s3d_ci, "execute") as execute:
                build.quality(platform_name, self.root)
                self.assertEqual(build.s3d_ci.unit_test.call_count, int(platform_name.startswith("linux-")))
                tools.assert_not_called()
                execute.assert_not_called()


class R4D1Tests(TempCase):
    GOOD = (
        "running 1 test\n"
        "test rust_matches_the_legacy_reftable_reader_on_every_input ... ok\n\n"
        "test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 21 filtered out; finished in 46.91s\n"
    )
    NAME = "rust_matches_the_legacy_reftable_reader_on_every_input"
    SUMMARY = "test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 21 filtered out; finished in 46.91s"
    COMMAND = ["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--test", "diagnostic_reftable",
               "--", "--ignored", "--exact", "rust_matches_the_legacy_reftable_reader_on_every_input"]

    def setUp(self):
        super().setUp()
        self.document = opened_workflow()

    def quiet(self):
        stack = contextlib.ExitStack()
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        return stack

    def r4d1_step_index(self, document, job="r4d1"):
        steps = document["jobs"][job]["steps"]
        return next(index for index, step in enumerate(steps)
                    if check_workflow.native_build_command(step.get("run")) == "r4d1")

    # (a) 実際の native.yml の r4d1 のジョブ
    def test_actual_r4d1_job_has_the_required_shape(self):
        jobs = self.document["jobs"]
        job = jobs["r4d1"]
        self.assertEqual(job["needs"], "build")
        self.assertEqual(job["strategy"]["matrix"], jobs["build"]["strategy"]["matrix"])
        self.assertEqual(len(job["strategy"]["matrix"]["include"]), 4)
        self.assertIs(job["strategy"]["fail-fast"], False)
        self.assertEqual(job["runs-on"], "${{ matrix.runner }}")
        self.assertEqual(job["timeout-minutes"], 30)
        steps = job["steps"]
        self.assertEqual(len(steps), 5)
        self.assertTrue(steps[0]["uses"].startswith("actions/checkout@"))
        self.assertEqual(steps[1]["run"], "python3 -B native/ci/check_workflow.py")
        self.assertTrue(steps[2]["uses"].startswith("actions/setup-python@"))
        self.assertEqual(steps[2]["with"], {"python-version": "3.10.11"})
        self.assertEqual(steps[3]["run"], "python3 -B native/ci/build.py prepare --platform '${{ matrix.platform }}'")
        self.assertEqual(steps[4]["run"], "python3 -B native/ci/build.py r4d1 --platform '${{ matrix.platform }}'")
        callers = [name for name, value in jobs.items()
                   if any(check_workflow.native_build_command(step.get("run")) == "r4d1" for step in value["steps"])]
        self.assertEqual(callers, ["r4d1"])

    def test_distribution_waits_for_r4d1(self):
        # 検査のジョブは全部待つ(#603)。前から待っていた 17 件も減らさない。
        needs = self.document["jobs"]["distribution"]["needs"]
        self.assertIn("r4d1", needs)
        self.assertLessEqual(DISTRIBUTION_NEEDS_BEFORE_603, set(needs))

    # (b) 上限
    def test_r4d1_timeout_is_fixed_at_30(self):
        for renamed in (False, True):
            base = copy.deepcopy(self.document)
            key = "r4d1"
            if renamed:
                key = "comparison"
                base["jobs"][key] = base["jobs"].pop("r4d1")
            self.assertEqual(check_workflow.check_document(base), [])
            for value in (None, 0, 29, 31, "30", True):
                changed = copy.deepcopy(base)
                if value is None:
                    changed["jobs"][key].pop("timeout-minutes")
                else:
                    changed["jobs"][key]["timeout-minutes"] = value
                with self.subTest(renamed=renamed, value=value):
                    self.assertTrue(check_workflow.check_document(changed))

    def test_r4d1_step_in_the_build_job_is_rejected_by_timeout(self):
        changed = copy.deepcopy(self.document)
        changed["jobs"]["build"]["steps"].append(
            {"name": "x", "run": "python3 -B native/ci/build.py r4d1 --platform '${{ matrix.platform }}'"})
        errors = check_workflow.check_document(changed)
        self.assertTrue(any("timeout-minutes は 30 が必要です" in error for error in errors))

    # (c) 工程の並びとオプション先行形
    def test_r4d1_requires_python_before_the_comparison(self):
        changed = copy.deepcopy(self.document)
        steps = changed["jobs"]["r4d1"]["steps"]
        del steps[2]
        self.assertTrue(check_workflow.check_document(changed))
        changed = copy.deepcopy(self.document)
        steps = changed["jobs"]["r4d1"]["steps"]
        steps.append(steps.pop(2))
        self.assertTrue(check_workflow.check_document(changed))

    def test_r4d1_option_first_forms_are_rejected(self):
        for arguments in ("--platform linux-x86_64 r4d1", "--downloads downloads r4d1", "-- r4d1"):
            changed = copy.deepcopy(self.document)
            changed["jobs"]["r4d1"]["steps"][4]["run"] = "python3 -B native/ci/build.py " + arguments
            with self.subTest(arguments=arguments):
                errors = check_workflow.check_document(changed)
                self.assertTrue(any("コマンド名をオプションより先" in error for error in errors))

    # (d) r4d1() が比較のコマンドを流す所と、要約の行の確かめ
    def run_r4d1(self, output):
        with mock.patch.object(build, "target_config", return_value=("t", None)) as target, \
                mock.patch.object(build, "build_environment", return_value={"MARK": "1"}) as environment, \
                mock.patch.object(build, "stream_command", return_value=output) as stream:
            build.r4d1("linux-x86_64", self.root)
        self.target = target
        return environment, stream

    def test_r4d1_runs_the_comparison_once_with_the_quality_environment(self):
        environment, stream = self.run_r4d1(self.GOOD)
        self.target.assert_called_once_with("linux-x86_64")
        self.assertEqual(build.R4D1_TIMEOUT, 1800)
        self.assertEqual(build.R4D1_JOIN_TIMEOUT, 10)
        stream.assert_called_once()
        self.assertEqual(stream.call_args.args[0], self.COMMAND)
        self.assertEqual(stream.call_args.kwargs["env"], {"MARK": "1"})
        self.assertEqual(stream.call_args.kwargs["cwd"], source_hash.ROOT / "native")
        self.assertEqual(stream.call_args.kwargs["timeout"], build.R4D1_TIMEOUT)
        self.assertEqual(stream.call_args.kwargs["join_timeout"], build.R4D1_JOIN_TIMEOUT)
        self.assertEqual(environment.call_args.args[1], "linux-x86_64")
        self.assertEqual(environment.call_args.args[0].parent, self.root)

    def test_r4d1_rejects_outputs_that_are_not_exactly_one_passed_test(self):
        ok = f"test {self.NAME} ... ok"
        cases = {
            "0 passed": f"{ok}\n" + self.SUMMARY.replace("1 passed", "0 passed") + "\n",
            "1 ignored": f"{ok}\n" + self.SUMMARY.replace("0 ignored", "1 ignored") + "\n",
            "1 failed": f"{ok}\n" + self.SUMMARY.replace("0 failed", "1 failed") + "\n",
            "two summaries": f"{ok}\n{self.SUMMARY}\n{self.SUMMARY}\n",
            "no summary": f"{ok}\n",
            "no ok line": f"running 1 test\n{self.SUMMARY}\n",
            "other name": f"test other_test ... ok\n{self.SUMMARY}\n",
            "longer name": f"test {self.NAME}_2 ... ok\n{self.SUMMARY}\n",
            "prefixed": f"test x::{self.NAME} ... ok\n{self.SUMMARY}\n",
            "trailing text": f"{ok} extra\n{self.SUMMARY}\n",
            "leading space": f" {ok}\n{self.SUMMARY}\n",
            "carriage return": f"{ok}\r\n{self.SUMMARY}\n",
            "ok twice": f"{ok}\n{ok}\n{self.SUMMARY}\n",
            "ignored line": f"test {self.NAME} ... ignored\n{self.SUMMARY}\n",
            "trailing summary text": f"{ok}\n{self.SUMMARY} extra\n",
        }
        for label, output in cases.items():
            with self.subTest(label=label), self.assertRaises(ValueError):
                self.run_r4d1(output)

    # (d2) 本物の偽の子で、流して読む所を確かめる
    def kill_later(self, pid_file):
        def cleanup():
            for _ in range(50):
                try:
                    text = pid_file.read_text()
                except OSError:
                    text = ""
                if text:
                    break
                time.sleep(0.1)
            if text:
                try:
                    os.kill(int(text), signal.SIGKILL)
                except ProcessLookupError:
                    pass
        self.addCleanup(cleanup)

    GRANDCHILD = (
        "import subprocess,sys,time\n"
        "g=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])\n"
        "open(sys.argv[1],'w').write(str(g.pid))\n"
    )

    def stream(self, code, *, timeout, join_timeout, extra=()):
        with self.quiet() as _:
            return build.stream_command([sys.executable, "-c", code, *extra], env=os.environ.copy(),
                                        timeout=timeout, join_timeout=join_timeout)

    def test_stream_command_returns_the_output_and_writes_it_through(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            text = build.stream_command(
                [sys.executable, "-c", "import sys;sys.stdout.buffer.write(b'a\\xff\\nb\\r\\n')"],
                env=os.environ.copy(), timeout=20, join_timeout=5)
        self.assertEqual(text, "a\ufffd\nb\r\n")
        self.assertEqual(out.getvalue(), text)

    def test_stream_command_passes_env_and_cwd_to_the_child(self):
        work = self.root / "work"
        work.mkdir()
        env = {**os.environ, "R4D1_MARK": "marked-value"}
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            text = build.stream_command(
                [sys.executable, "-c", "import os;print(os.environ.get('R4D1_MARK'));print(os.getcwd())"],
                env=env, cwd=work, timeout=20, join_timeout=5)
        self.assertEqual(text.split("\n")[:2], ["marked-value", os.path.realpath(work)])
        default = io.StringIO()
        with contextlib.redirect_stdout(default), contextlib.redirect_stderr(io.StringIO()):
            text = build.stream_command([sys.executable, "-c", "import os;print(os.getcwd())"],
                                        env=os.environ.copy(), timeout=20, join_timeout=5)
        self.assertEqual(text.strip(), os.path.realpath(source_hash.ROOT / "native"))

    def test_stream_command_keeps_reading_when_stdout_cannot_be_written(self):
        class Broken:
            def write(self, _):
                raise BrokenPipeError("closed")

            def flush(self):
                raise BrokenPipeError("closed")

        with mock.patch.object(sys, "stdout", Broken()), contextlib.redirect_stderr(io.StringIO()):
            text = build.stream_command(
                [sys.executable, "-c", "print('first');print('second')"],
                env=os.environ.copy(), timeout=20, join_timeout=5)
        self.assertEqual(text, "first\nsecond\n")

    def test_stream_command_writes_the_output_before_failing(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(subprocess.CalledProcessError) as caught:
                build.stream_command([sys.executable, "-c", "print('reason');raise SystemExit(3)"],
                                     env=os.environ.copy(), timeout=20, join_timeout=5)
        self.assertEqual(caught.exception.returncode, 3)
        self.assertEqual(out.getvalue(), "reason\n")
        self.assertEqual(caught.exception.output, "reason\n")

    def test_stream_command_times_out_on_a_child_that_does_not_stop(self):
        started = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            self.stream("import time;time.sleep(60)", timeout=1, join_timeout=1)
        self.assertLess(time.monotonic() - started, 20)

    def test_stream_command_times_out_when_a_grandchild_holds_the_pipe(self):
        # 孫の経路を通ったことは、孫の pid の記録で確かめる。
        time_out_with_a_grandchild(self, "pid-timeout")

    def test_stream_command_fails_when_a_grandchild_outlives_a_normal_exit(self):
        pid_file = self.root / "pid-exit"
        self.kill_later(pid_file)
        started = time.monotonic()
        with self.assertRaises(ValueError):
            self.stream(self.GRANDCHILD, timeout=20, join_timeout=1, extra=[str(pid_file)])
        self.assertLess(time.monotonic() - started, 20)

    # (e) main() の呼び分け
    def test_main_dispatches_r4d1_for_each_platform(self):
        for platform_name in build.TARGETS:
            argv = ["build.py", "r4d1", "--platform", platform_name]
            with self.subTest(platform=platform_name):
                with mock.patch.object(sys, "argv", argv), mock.patch.object(build, "workspace", return_value=self.root), \
                        mock.patch.object(build, "r4d1") as called:
                    self.assertEqual(build.main(), 0)
                    called.assert_called_once_with(platform_name, self.root)
                for error in (ValueError("x"), subprocess.CalledProcessError(1, "x")):
                    with mock.patch.object(sys, "argv", argv), mock.patch.object(build, "workspace", return_value=self.root), \
                            mock.patch.object(build, "r4d1", side_effect=error), self.quiet():
                        self.assertEqual(build.main(), 1)

    def test_main_requires_platform_for_r4d1(self):
        errors = io.StringIO()
        with mock.patch.object(sys, "argv", ["build.py", "r4d1"]), mock.patch.object(build, "r4d1") as called, \
                contextlib.redirect_stderr(errors), self.assertRaises(SystemExit):
            build.main()
        called.assert_not_called()
        self.assertIn("--platform が必要です", errors.getvalue())

    # (f) quality() は比較を流さない
    def test_quality_does_not_run_the_comparison(self):
        def run(args, *, env=None, capture=False):
            return "" if capture else None
        with mock.patch.object(build, "build_environment", return_value={}), mock.patch.object(build, "run", side_effect=run) as called, \
                mock.patch.object(build, "r4d1", create=True) as comparison, \
                mock.patch.object(build, "stream_command", create=True) as stream:
            build.quality("linux-x86_64", self.root)
        comparison.assert_not_called()
        stream.assert_not_called()
        commands = [call.args[0] for call in called.call_args_list]
        self.assertFalse(any("diagnostic_reftable" in " ".join(map(str, command)) for command in commands))
        self.assertFalse(any("--include-ignored" in command for command in commands))
        self.assertEqual([command for command in commands if "--ignored" in command],
                         [["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "r4r_contract",
                           "--", "--list", "--ignored"]])
        self.assertIn(["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "r4r_contract",
                       "--", "--list", "--ignored"], commands)


class R4D3Tests(TempCase):
    """R4D-3(#485)の専用の必須ジョブ r4d3。R4D1Tests と同じ形で確かめる。"""
    NAME = "rust_matches_the_legacy_state_and_ref_checks_on_every_input"
    SUMMARY = "test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 43 filtered out; finished in 16.84s"
    GOOD = f"running 1 test\ntest {NAME} ... ok\n\n{SUMMARY}\n"
    COMMAND = ["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--test", "diagnostic_state",
               "--", "--ignored", "--exact", NAME]
    RUN = "python3 -B native/ci/build.py r4d3 --platform '${{ matrix.platform }}'"

    def setUp(self):
        super().setUp()
        self.document = opened_workflow()

    def quiet(self):
        stack = contextlib.ExitStack()
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        return stack

    # (a) 実際の native.yml の r4d3 のジョブ
    def test_actual_r4d3_job_has_the_required_shape(self):
        jobs = self.document["jobs"]
        job = jobs["r4d3"]
        self.assertEqual(job["needs"], "build")
        self.assertEqual(job["strategy"]["matrix"], jobs["build"]["strategy"]["matrix"])
        self.assertEqual(len(job["strategy"]["matrix"]["include"]), 4)
        self.assertIs(job["strategy"]["fail-fast"], False)
        self.assertEqual(job["runs-on"], "${{ matrix.runner }}")
        self.assertEqual(job["timeout-minutes"], 30)
        steps = job["steps"]
        self.assertEqual(len(steps), 5)
        self.assertTrue(steps[0]["uses"].startswith("actions/checkout@"))
        self.assertEqual(steps[1]["run"], "python3 -B native/ci/check_workflow.py")
        self.assertTrue(steps[2]["uses"].startswith("actions/setup-python@"))
        self.assertEqual(steps[2]["with"], {"python-version": "3.10.11"})
        self.assertEqual(steps[3]["run"], "python3 -B native/ci/build.py prepare --platform '${{ matrix.platform }}'")
        self.assertEqual(steps[4]["run"], self.RUN)
        callers = [name for name, value in jobs.items()
                   if any(check_workflow.native_build_command(step.get("run")) == "r4d3" for step in value["steps"])]
        self.assertEqual(callers, ["r4d3"])
        self.assertIn("r4d3", check_workflow.REQUIRED_NATIVE_JOBS)
        self.assertEqual(check_workflow.R4D3_TIMEOUTS, {"r4d3": 30})

    def test_distribution_waits_for_r4d3(self):
        # 検査のジョブは全部待つ(#603)。前から待っていた 17 件も減らさない。
        needs = self.document["jobs"]["distribution"]["needs"]
        self.assertIn("r4d3", needs)
        self.assertLessEqual(DISTRIBUTION_NEEDS_BEFORE_603, set(needs))

    # (b) 上限
    def test_r4d3_timeout_is_fixed_at_30(self):
        for renamed in (False, True):
            base = copy.deepcopy(self.document)
            key = "r4d3"
            if renamed:
                key = "comparison"
                base["jobs"][key] = base["jobs"].pop("r4d3")
            self.assertEqual(check_workflow.check_document(base), [])
            for value in (None, 0, 29, 31, "30", True):
                changed = copy.deepcopy(base)
                if value is None:
                    changed["jobs"][key].pop("timeout-minutes")
                else:
                    changed["jobs"][key]["timeout-minutes"] = value
                with self.subTest(renamed=renamed, value=value):
                    self.assertTrue(check_workflow.check_document(changed))

    def test_r4d3_step_in_the_build_job_is_rejected_by_timeout(self):
        changed = copy.deepcopy(self.document)
        changed["jobs"]["build"]["steps"].append({"name": "x", "run": self.RUN})
        errors = check_workflow.check_document(changed)
        self.assertTrue(any("timeout-minutes は 30 が必要です" in error for error in errors))

    # (c) 工程の並びとオプション先行形・必須のジョブ
    def test_r4d3_requires_python_before_the_comparison(self):
        changed = copy.deepcopy(self.document)
        del changed["jobs"]["r4d3"]["steps"][2]
        self.assertTrue(check_workflow.check_document(changed))
        changed = copy.deepcopy(self.document)
        steps = changed["jobs"]["r4d3"]["steps"]
        steps.append(steps.pop(2))
        self.assertTrue(check_workflow.check_document(changed))

    def test_r4d3_option_first_forms_are_rejected(self):
        for arguments in ("--platform linux-x86_64 r4d3", "--downloads downloads r4d3", "-- r4d3"):
            changed = copy.deepcopy(self.document)
            changed["jobs"]["r4d3"]["steps"][4]["run"] = "python3 -B native/ci/build.py " + arguments
            with self.subTest(arguments=arguments):
                errors = check_workflow.check_document(changed)
                self.assertTrue(any("コマンド名をオプションより先" in error for error in errors))

    def test_removing_the_r4d3_job_is_rejected(self):
        changed = copy.deepcopy(self.document)
        del changed["jobs"]["r4d3"]
        self.assertTrue(any("r4d3" in problem for problem in check_workflow.check_native_required(changed)))

    def without(self, line):
        """check_workflow.py から r4d3 の 1 行だけを除いた版(その行が欠けたときに何が起きるかを見る)。"""
        import types
        path = Path(check_workflow.__file__)
        source = path.read_text(encoding="utf-8")
        self.assertEqual(source.count(line), 1, line)
        module = types.ModuleType("check_workflow_without_r4d3")
        module.__file__ = str(path)
        exec(compile(source.replace(line, ""), str(path), "exec"), module.__dict__)
        return module

    def test_each_r4d3_entry_in_check_workflow_is_needed(self):
        # 操作の名前に r4d3 が無いと、ジョブ r4d3 の手順を正しい形の build.py として読めない。
        names = self.without('''    match = match or re.match(r"python3 -B native/ci/build\\.py" r" (r4d3)(?: |$)", command)\n''')
        self.assertTrue(any("コマンド名をオプションより先" in error for error in names.check_document(self.document)))
        # 上限の表に r4d3 が無いと、上限の違うジョブ r4d3 を通してしまう(実際の check_workflow.py は拒む)。
        timeouts = self.without("    native_timeouts.update(R4D3_TIMEOUTS)\n")
        changed = copy.deepcopy(self.document)
        changed["jobs"]["r4d3"]["timeout-minutes"] = 60
        self.assertEqual(timeouts.check_document(changed), [])
        self.assertTrue(check_workflow.check_document(changed))
        # 比較の操作に r4d3 が無いと、Python 3.10.11 を用意しないジョブ r4d3 を通してしまう。
        comparisons = self.without(
            "        comparison_indices += [index for index, step in enumerate(steps) if isinstance(step, dict)\n"
            "                               and native_build_command(step.get(\"run\")) in R4D3_TIMEOUTS]\n")
        changed = copy.deepcopy(self.document)
        changed["jobs"]["r4d3"]["steps"].pop(2)
        self.assertEqual(comparisons.check_document(changed), [])
        self.assertTrue(check_workflow.check_document(changed))
        # 必須のジョブの一覧に r4d3 が無いと、ジョブ r4d3 を消した native.yml を通してしまう。
        required = self.without('    "r4d3",\n')
        changed = copy.deepcopy(self.document)
        del changed["jobs"]["r4d3"]
        self.assertNotIn("必須のジョブがありません: r4d3", required.check_native_required(changed))
        self.assertIn("必須のジョブがありません: r4d3", check_workflow.check_native_required(changed))

    # (d) r4d3() が比較のコマンドを流す所と、要約の行の確かめ
    def run_r4d3(self, output):
        with mock.patch.object(build, "target_config", return_value=("t", None)) as target, \
                mock.patch.object(build, "build_environment", return_value={"MARK": "1"}) as environment, \
                mock.patch.object(build, "stream_command", return_value=output) as stream:
            build.r4d3("linux-x86_64", self.root)
        self.target = target
        return environment, stream

    def test_r4d3_runs_the_comparison_once_with_the_quality_environment(self):
        environment, stream = self.run_r4d3(self.GOOD)
        self.target.assert_called_once_with("linux-x86_64")
        self.assertEqual(build.R4D3_TIMEOUT, 1800)
        self.assertEqual(build.R4D3_JOIN_TIMEOUT, 10)
        stream.assert_called_once()
        self.assertEqual(stream.call_args.args[0], self.COMMAND)
        self.assertEqual(stream.call_args.kwargs["env"], {"MARK": "1"})
        self.assertEqual(stream.call_args.kwargs["cwd"], source_hash.ROOT / "native")
        self.assertEqual(stream.call_args.kwargs["timeout"], build.R4D3_TIMEOUT)
        self.assertEqual(stream.call_args.kwargs["join_timeout"], build.R4D3_JOIN_TIMEOUT)
        self.assertEqual(environment.call_args.args[1], "linux-x86_64")
        self.assertEqual(environment.call_args.args[0].parent, self.root)

    def test_r4d3_rejects_outputs_that_are_not_exactly_one_passed_test(self):
        ok = f"test {self.NAME} ... ok"
        cases = {
            "0 passed": f"{ok}\n" + self.SUMMARY.replace("1 passed", "0 passed") + "\n",
            "1 ignored": f"{ok}\n" + self.SUMMARY.replace("0 ignored", "1 ignored") + "\n",
            "1 failed": f"{ok}\n" + self.SUMMARY.replace("0 failed", "1 failed") + "\n",
            "two summaries": f"{ok}\n{self.SUMMARY}\n{self.SUMMARY}\n",
            "no summary": f"{ok}\n",
            "no ok line": f"running 1 test\n{self.SUMMARY}\n",
            "other name": f"test rust_matches_the_legacy_reftable_reader_on_every_input ... ok\n{self.SUMMARY}\n",
            "longer name": f"test {self.NAME}_2 ... ok\n{self.SUMMARY}\n",
            "prefixed": f"test x::{self.NAME} ... ok\n{self.SUMMARY}\n",
            "trailing text": f"{ok} extra\n{self.SUMMARY}\n",
            "leading space": f" {ok}\n{self.SUMMARY}\n",
            "carriage return": f"{ok}\r\n{self.SUMMARY}\n",
            "ok twice": f"{ok}\n{ok}\n{self.SUMMARY}\n",
            "ignored line": f"test {self.NAME} ... ignored\n{self.SUMMARY}\n",
            "trailing summary text": f"{ok}\n{self.SUMMARY} extra\n",
        }
        for label, output in cases.items():
            with self.subTest(label=label), self.assertRaises(ValueError):
                self.run_r4d3(output)

    # (e) main() の呼び分け
    def test_main_dispatches_r4d3_for_each_platform(self):
        for platform_name in build.TARGETS:
            argv = ["build.py", "r4d3", "--platform", platform_name]
            with self.subTest(platform=platform_name):
                with mock.patch.object(sys, "argv", argv), mock.patch.object(build, "workspace", return_value=self.root), \
                        mock.patch.object(build, "r4d3") as called:
                    self.assertEqual(build.main(), 0)
                    called.assert_called_once_with(platform_name, self.root)
                for error in (ValueError("x"), subprocess.CalledProcessError(1, "x")):
                    with mock.patch.object(sys, "argv", argv), mock.patch.object(build, "workspace", return_value=self.root), \
                            mock.patch.object(build, "r4d3", side_effect=error), self.quiet():
                        self.assertEqual(build.main(), 1)

    def test_main_requires_platform_for_r4d3(self):
        errors = io.StringIO()
        with mock.patch.object(sys, "argv", ["build.py", "r4d3"]), mock.patch.object(build, "r4d3") as called, \
                contextlib.redirect_stderr(errors), self.assertRaises(SystemExit):
            build.main()
        called.assert_not_called()
        self.assertIn("--platform が必要です", errors.getvalue())

    # (f) quality() は比較を流さない
    def test_quality_does_not_run_the_comparison(self):
        def run(args, *, env=None, capture=False):
            return "" if capture else None
        with mock.patch.object(build, "build_environment", return_value={}), mock.patch.object(build, "run", side_effect=run) as called, \
                mock.patch.object(build, "r4d3", create=True) as comparison, \
                mock.patch.object(build, "stream_command", create=True) as stream:
            build.quality("linux-x86_64", self.root)
        comparison.assert_not_called()
        stream.assert_not_called()
        commands = [" ".join(map(str, call.args[0])) for call in called.call_args_list]
        self.assertFalse(any("diagnostic_state" in command for command in commands))
        self.assertFalse(any(self.NAME in command for command in commands))


class R4D2Tests(TempCase):
    GOOD = (
        "running 1 test\n"
        "test rust_matches_the_legacy_runtime_parts_on_every_input ... ok\n\n"
        "test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 21 filtered out; finished in 46.91s\n"
    )
    NAME = "rust_matches_the_legacy_runtime_parts_on_every_input"
    SUMMARY = "test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 21 filtered out; finished in 46.91s"
    COMMAND = ["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--test", "diagnostic_runtime",
               "--", "--ignored", "--exact", "rust_matches_the_legacy_runtime_parts_on_every_input"]

    def setUp(self):
        super().setUp()
        self.document = opened_workflow()

    def quiet(self):
        stack = contextlib.ExitStack()
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        return stack

    def r4d2_step_index(self, document, job="r4d2"):
        steps = document["jobs"][job]["steps"]
        return next(index for index, step in enumerate(steps)
                    if check_workflow.native_build_command(step.get("run")) == "r4d2")

    # (a) 実際の native.yml の r4d2 のジョブ
    def test_actual_r4d2_job_has_the_required_shape(self):
        jobs = self.document["jobs"]
        job = jobs["r4d2"]
        self.assertEqual(job["needs"], "build")
        self.assertEqual(job["strategy"]["matrix"], jobs["build"]["strategy"]["matrix"])
        self.assertEqual(len(job["strategy"]["matrix"]["include"]), 4)
        self.assertIs(job["strategy"]["fail-fast"], False)
        self.assertEqual(job["runs-on"], "${{ matrix.runner }}")
        self.assertEqual(job["timeout-minutes"], 30)
        steps = job["steps"]
        self.assertEqual(len(steps), 5)
        self.assertTrue(steps[0]["uses"].startswith("actions/checkout@"))
        self.assertEqual(steps[1]["run"], "python3 -B native/ci/check_workflow.py")
        self.assertTrue(steps[2]["uses"].startswith("actions/setup-python@"))
        self.assertEqual(steps[2]["with"], {"python-version": "3.10.11"})
        self.assertEqual(steps[3]["run"], "python3 -B native/ci/build.py prepare --platform '${{ matrix.platform }}'")
        self.assertEqual(steps[4]["run"], "python3 -B native/ci/build.py r4d2 --platform '${{ matrix.platform }}'")
        callers = [name for name, value in jobs.items()
                   if any(check_workflow.native_build_command(step.get("run")) == "r4d2" for step in value["steps"])]
        self.assertEqual(callers, ["r4d2"])

    def test_distribution_waits_for_r4d2(self):
        # 検査のジョブは全部待つ(#603)。前から待っていた 17 件も減らさない。
        needs = self.document["jobs"]["distribution"]["needs"]
        self.assertIn("r4d2", needs)
        self.assertLessEqual(DISTRIBUTION_NEEDS_BEFORE_603, set(needs))

    # (b) 上限
    def test_r4d2_timeout_is_fixed_at_30(self):
        for renamed in (False, True):
            base = copy.deepcopy(self.document)
            key = "r4d2"
            if renamed:
                key = "comparison"
                base["jobs"][key] = base["jobs"].pop("r4d2")
            self.assertEqual(check_workflow.check_document(base), [])
            for value in (None, 0, 29, 31, "30", True):
                changed = copy.deepcopy(base)
                if value is None:
                    changed["jobs"][key].pop("timeout-minutes")
                else:
                    changed["jobs"][key]["timeout-minutes"] = value
                with self.subTest(renamed=renamed, value=value):
                    self.assertTrue(check_workflow.check_document(changed))

    def test_r4d2_step_in_the_build_job_is_rejected_by_timeout(self):
        changed = copy.deepcopy(self.document)
        changed["jobs"]["build"]["steps"].append(
            {"name": "x", "run": "python3 -B native/ci/build.py r4d2 --platform '${{ matrix.platform }}'"})
        errors = check_workflow.check_document(changed)
        self.assertTrue(any("timeout-minutes は 30 が必要です" in error for error in errors))

    # (c) 工程の並びとオプション先行形
    def test_r4d2_requires_python_before_the_comparison(self):
        changed = copy.deepcopy(self.document)
        steps = changed["jobs"]["r4d2"]["steps"]
        del steps[2]
        self.assertTrue(check_workflow.check_document(changed))
        changed = copy.deepcopy(self.document)
        steps = changed["jobs"]["r4d2"]["steps"]
        steps.append(steps.pop(2))
        self.assertTrue(check_workflow.check_document(changed))

    def test_r4d2_option_first_forms_are_rejected(self):
        for arguments in ("--platform linux-x86_64 r4d2", "--downloads downloads r4d2", "-- r4d2"):
            changed = copy.deepcopy(self.document)
            changed["jobs"]["r4d2"]["steps"][4]["run"] = "python3 -B native/ci/build.py " + arguments
            with self.subTest(arguments=arguments):
                errors = check_workflow.check_document(changed)
                self.assertTrue(any("コマンド名をオプションより先" in error for error in errors))

    # (d) r4d2() が比較のコマンドを流す所と、要約の行の確かめ
    def run_r4d2(self, output):
        with mock.patch.object(build, "target_config", return_value=("t", None)) as target, \
                mock.patch.object(build, "build_environment", return_value={"MARK": "1"}) as environment, \
                mock.patch.object(build, "stream_command", return_value=output) as stream:
            build.r4d2("linux-x86_64", self.root)
        self.target = target
        return environment, stream

    def test_r4d2_runs_the_comparison_once_with_the_quality_environment(self):
        environment, stream = self.run_r4d2(self.GOOD)
        self.target.assert_called_once_with("linux-x86_64")
        self.assertEqual(build.R4D2_TIMEOUT, 1800)
        self.assertEqual(build.R4D2_JOIN_TIMEOUT, 10)
        stream.assert_called_once()
        self.assertEqual(stream.call_args.args[0], self.COMMAND)
        self.assertEqual(stream.call_args.kwargs["env"], {"MARK": "1"})
        self.assertEqual(stream.call_args.kwargs["cwd"], source_hash.ROOT / "native")
        self.assertEqual(stream.call_args.kwargs["timeout"], build.R4D2_TIMEOUT)
        self.assertEqual(stream.call_args.kwargs["join_timeout"], build.R4D2_JOIN_TIMEOUT)
        self.assertEqual(environment.call_args.args[1], "linux-x86_64")
        self.assertEqual(environment.call_args.args[0].parent, self.root)

    def test_r4d2_rejects_outputs_that_are_not_exactly_one_passed_test(self):
        ok = f"test {self.NAME} ... ok"
        cases = {
            "0 passed": f"{ok}\n" + self.SUMMARY.replace("1 passed", "0 passed") + "\n",
            "1 ignored": f"{ok}\n" + self.SUMMARY.replace("0 ignored", "1 ignored") + "\n",
            "1 failed": f"{ok}\n" + self.SUMMARY.replace("0 failed", "1 failed") + "\n",
            "two summaries": f"{ok}\n{self.SUMMARY}\n{self.SUMMARY}\n",
            "no summary": f"{ok}\n",
            "no ok line": f"running 1 test\n{self.SUMMARY}\n",
            "other name": f"test other_test ... ok\n{self.SUMMARY}\n",
            "longer name": f"test {self.NAME}_2 ... ok\n{self.SUMMARY}\n",
            "prefixed": f"test x::{self.NAME} ... ok\n{self.SUMMARY}\n",
            "trailing text": f"{ok} extra\n{self.SUMMARY}\n",
            "leading space": f" {ok}\n{self.SUMMARY}\n",
            "carriage return": f"{ok}\r\n{self.SUMMARY}\n",
            "ok twice": f"{ok}\n{ok}\n{self.SUMMARY}\n",
            "ignored line": f"test {self.NAME} ... ignored\n{self.SUMMARY}\n",
            "trailing summary text": f"{ok}\n{self.SUMMARY} extra\n",
        }
        for label, output in cases.items():
            with self.subTest(label=label), self.assertRaises(ValueError):
                self.run_r4d2(output)

    # (d2) 本物の偽の子で、流して読む所を確かめる
    def kill_later(self, pid_file):
        def cleanup():
            for _ in range(50):
                try:
                    text = pid_file.read_text()
                except OSError:
                    text = ""
                if text:
                    break
                time.sleep(0.1)
            if text:
                try:
                    os.kill(int(text), signal.SIGKILL)
                except ProcessLookupError:
                    pass
        self.addCleanup(cleanup)

    GRANDCHILD = (
        "import subprocess,sys,time\n"
        "g=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])\n"
        "open(sys.argv[1],'w').write(str(g.pid))\n"
    )

    def stream(self, code, *, timeout, join_timeout, extra=()):
        with self.quiet() as _:
            return build.stream_command([sys.executable, "-c", code, *extra], env=os.environ.copy(),
                                        timeout=timeout, join_timeout=join_timeout)

    def test_stream_command_returns_the_output_and_writes_it_through(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            text = build.stream_command(
                [sys.executable, "-c", "import sys;sys.stdout.buffer.write(b'a\\xff\\nb\\r\\n')"],
                env=os.environ.copy(), timeout=20, join_timeout=5)
        self.assertEqual(text, "a\ufffd\nb\r\n")
        self.assertEqual(out.getvalue(), text)

    def test_stream_command_passes_env_and_cwd_to_the_child(self):
        work = self.root / "work"
        work.mkdir()
        env = {**os.environ, "R4D2_MARK": "marked-value"}
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            text = build.stream_command(
                [sys.executable, "-c", "import os;print(os.environ.get('R4D2_MARK'));print(os.getcwd())"],
                env=env, cwd=work, timeout=20, join_timeout=5)
        self.assertEqual(text.split("\n")[:2], ["marked-value", os.path.realpath(work)])
        default = io.StringIO()
        with contextlib.redirect_stdout(default), contextlib.redirect_stderr(io.StringIO()):
            text = build.stream_command([sys.executable, "-c", "import os;print(os.getcwd())"],
                                        env=os.environ.copy(), timeout=20, join_timeout=5)
        self.assertEqual(text.strip(), os.path.realpath(source_hash.ROOT / "native"))

    def test_stream_command_keeps_reading_when_stdout_cannot_be_written(self):
        class Broken:
            def write(self, _):
                raise BrokenPipeError("closed")

            def flush(self):
                raise BrokenPipeError("closed")

        with mock.patch.object(sys, "stdout", Broken()), contextlib.redirect_stderr(io.StringIO()):
            text = build.stream_command(
                [sys.executable, "-c", "print('first');print('second')"],
                env=os.environ.copy(), timeout=20, join_timeout=5)
        self.assertEqual(text, "first\nsecond\n")

    def test_stream_command_writes_the_output_before_failing(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(subprocess.CalledProcessError) as caught:
                build.stream_command([sys.executable, "-c", "print('reason');raise SystemExit(3)"],
                                     env=os.environ.copy(), timeout=20, join_timeout=5)
        self.assertEqual(caught.exception.returncode, 3)
        self.assertEqual(out.getvalue(), "reason\n")
        self.assertEqual(caught.exception.output, "reason\n")

    def test_stream_command_times_out_on_a_child_that_does_not_stop(self):
        started = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            self.stream("import time;time.sleep(60)", timeout=1, join_timeout=1)
        self.assertLess(time.monotonic() - started, 20)

    def test_stream_command_times_out_when_a_grandchild_holds_the_pipe(self):
        # 孫の経路を通ったことは、孫の pid の記録で確かめる。
        time_out_with_a_grandchild(self, "pid-timeout-r4d2")

    def test_stream_command_fails_when_a_grandchild_outlives_a_normal_exit(self):
        pid_file = self.root / "pid-exit-r4d2"
        self.kill_later(pid_file)
        started = time.monotonic()
        with self.assertRaises(ValueError):
            self.stream(self.GRANDCHILD, timeout=20, join_timeout=1, extra=[str(pid_file)])
        self.assertLess(time.monotonic() - started, 20)

    # (e) main() の呼び分け
    def test_main_dispatches_r4d2_for_each_platform(self):
        for platform_name in build.TARGETS:
            argv = ["build.py", "r4d2", "--platform", platform_name]
            with self.subTest(platform=platform_name):
                with mock.patch.object(sys, "argv", argv), mock.patch.object(build, "workspace", return_value=self.root), \
                        mock.patch.object(build, "r4d2") as called:
                    self.assertEqual(build.main(), 0)
                    called.assert_called_once_with(platform_name, self.root)
                for error in (ValueError("x"), subprocess.CalledProcessError(1, "x")):
                    with mock.patch.object(sys, "argv", argv), mock.patch.object(build, "workspace", return_value=self.root), \
                            mock.patch.object(build, "r4d2", side_effect=error), self.quiet():
                        self.assertEqual(build.main(), 1)

    def test_main_requires_platform_for_r4d2(self):
        errors = io.StringIO()
        with mock.patch.object(sys, "argv", ["build.py", "r4d2"]), mock.patch.object(build, "r4d2") as called, \
                contextlib.redirect_stderr(errors), self.assertRaises(SystemExit):
            build.main()
        called.assert_not_called()
        self.assertIn("--platform が必要です", errors.getvalue())

    # (f) quality() は比較を流さない
    def test_quality_does_not_run_the_comparison(self):
        def run(args, *, env=None, capture=False):
            return "" if capture else None
        with mock.patch.object(build, "build_environment", return_value={}), mock.patch.object(build, "run", side_effect=run) as called, \
                mock.patch.object(build, "r4d2", create=True) as comparison, \
                mock.patch.object(build, "stream_command", create=True) as stream:
            build.quality("linux-x86_64", self.root)
        comparison.assert_not_called()
        stream.assert_not_called()
        commands = [call.args[0] for call in called.call_args_list]
        self.assertFalse(any("diagnostic_runtime" in " ".join(map(str, command)) for command in commands))
        self.assertFalse(any("--include-ignored" in command for command in commands))
        self.assertEqual([command for command in commands if "--ignored" in command],
                         [["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "r4r_contract",
                           "--", "--list", "--ignored"]])
        self.assertIn(["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "r4r_contract",
                       "--", "--list", "--ignored"], commands)


class R4D2BTests(TempCase):
    """R4D-2b(#541)の比較のジョブ r4d2b の接続。"""

    SUMMARY = "R4D-2b の比較: 入力 243 件・不一致 0 件・23.1 秒"
    GOOD = "R4D-2b の自己検査: 14 件合格\nR4D-2b の組 spawn: 23 件・のべ 2.7 秒\n" + SUMMARY + "\n"
    COMMAND = ["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--test", "diagnostic_supervise",
               "--", "--r4d2b-compare"]

    def setUp(self):
        super().setUp()
        self.document = opened_workflow()

    # (a) 実際の native.yml の r4d2b のジョブ
    def test_actual_r4d2b_job_has_the_required_shape(self):
        jobs = self.document["jobs"]
        job = jobs["r4d2b"]
        # r4d2 と違うのは、最後の手順の名前とコマンドだけ。
        expected = copy.deepcopy(jobs["r4d2"])
        expected["steps"][4] = {
            "name": "R4D-2b の旧版との比較",
            "run": "python3 -B native/ci/build.py r4d2b --platform '${{ matrix.platform }}'",
        }
        self.assertEqual(job, expected)
        self.assertEqual(job["needs"], "build")
        self.assertEqual(job["strategy"]["matrix"], jobs["build"]["strategy"]["matrix"])
        self.assertEqual(len(job["strategy"]["matrix"]["include"]), 4)
        self.assertEqual(job["timeout-minutes"], 30)
        callers = [name for name, value in jobs.items()
                   if any(check_workflow.native_build_command(step.get("run")) == "r4d2b" for step in value["steps"])]
        self.assertEqual(callers, ["r4d2b"])
        self.assertIn("r4d2b", jobs["distribution"]["needs"])

    def test_r4d2b_job_is_required(self):
        self.assertIn("r4d2b", check_workflow.REQUIRED_NATIVE_JOBS)
        self.assertEqual(check_workflow.check_document(self.document), [])
        changed = copy.deepcopy(self.document)
        del changed["jobs"]["r4d2b"]
        self.assertEqual(check_workflow.check_native_required(self.document), [])
        self.assertIn("必須のジョブがありません: r4d2b", check_workflow.check_native_required(changed))

    # (b) 上限
    def test_r4d2b_timeout_is_fixed_at_30(self):
        for value in (None, 0, 29, 31, "30", True):
            changed = copy.deepcopy(self.document)
            if value is None:
                changed["jobs"]["r4d2b"].pop("timeout-minutes")
            else:
                changed["jobs"]["r4d2b"]["timeout-minutes"] = value
            with self.subTest(value=value):
                self.assertTrue(check_workflow.check_document(changed))
        changed = copy.deepcopy(self.document)
        changed["jobs"]["build"]["steps"].append(
            {"name": "x", "run": "python3 -B native/ci/build.py r4d2b --platform '${{ matrix.platform }}'"})
        self.assertTrue(any("timeout-minutes は 30 が必要です" in error
                            for error in check_workflow.check_document(changed)))

    # (c) 工程の並びとオプション先行形
    def test_r4d2b_requires_python_before_the_comparison(self):
        for mutation in ("missing", "late", "version"):
            changed = copy.deepcopy(self.document)
            steps = changed["jobs"]["r4d2b"]["steps"]
            if mutation == "missing":
                del steps[2]
            elif mutation == "late":
                steps.append(steps.pop(2))
            else:
                steps[2]["with"]["python-version"] = "3.10.12"
            with self.subTest(mutation=mutation):
                self.assertTrue(check_workflow.check_document(changed))

    def test_r4d2b_option_first_forms_are_rejected(self):
        for arguments in ("--platform linux-x86_64 r4d2b", "--downloads downloads r4d2b", "-- r4d2b"):
            changed = copy.deepcopy(self.document)
            changed["jobs"]["r4d2b"]["steps"][4]["run"] = "python3 -B native/ci/build.py " + arguments
            with self.subTest(arguments=arguments):
                self.assertTrue(any("コマンド名をオプションより先" in error
                                    for error in check_workflow.check_document(changed)))

    # (d) r4d2b() が流すコマンドと、要約の行の確かめ
    def run_r4d2b(self, output):
        with mock.patch.object(build, "target_config", return_value=("t", None)) as target, \
                mock.patch.object(build, "build_environment", return_value={"MARK": "1"}) as environment, \
                mock.patch.object(build, "stream_command", return_value=output) as stream:
            build.r4d2b("linux-x86_64", self.root)
        target.assert_called_once_with("linux-x86_64")
        return environment, stream

    def test_r4d2b_runs_the_comparison_once_with_the_quality_environment(self):
        environment, stream = self.run_r4d2b(self.GOOD)
        self.assertEqual((build.R4D2B_TIMEOUT, build.R4D2B_JOIN_TIMEOUT), (1800, 10))
        stream.assert_called_once_with(self.COMMAND, env={"MARK": "1"}, timeout=1800, join_timeout=10,
                                       cwd=source_hash.ROOT / "native")
        self.assertEqual(environment.call_args.args[1], "linux-x86_64")
        self.assertEqual(environment.call_args.args[0].parent, self.root)

    def test_r4d2b_rejects_outputs_without_exactly_one_passing_summary(self):
        cases = {
            "empty": "",
            "not run": "R4D-2b の比較は流していない: 流すときは …\n",
            "partial": "R4D-2b の一部だけを流した: 26 件・不一致 0 件・1.1 秒\n",
            "mismatch": self.SUMMARY.replace("不一致 0", "不一致 1") + "\n",
            "zero inputs": self.SUMMARY.replace("入力 243", "入力 0") + "\n",
            "twice": self.GOOD + self.SUMMARY + "\n",
            "trailing text": self.SUMMARY + " extra\n",
            "leading space": " " + self.SUMMARY + "\n",
            "carriage return": self.SUMMARY + "\r\n",
        }
        for label, output in cases.items():
            with self.subTest(label=label), self.assertRaises(ValueError):
                self.run_r4d2b(output)

    # (e) main() の呼び分け
    def test_main_dispatches_r4d2b_and_requires_platform(self):
        for platform_name in build.TARGETS:
            argv = ["build.py", "r4d2b", "--platform", platform_name]
            with self.subTest(platform=platform_name), mock.patch.object(sys, "argv", argv), \
                    mock.patch.object(build, "workspace", return_value=self.root):
                with mock.patch.object(build, "r4d2b") as called:
                    self.assertEqual(build.main(), 0)
                called.assert_called_once_with(platform_name, self.root)
                with mock.patch.object(build, "r4d2b", side_effect=ValueError("x")), \
                        contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(build.main(), 1)
        errors = io.StringIO()
        with mock.patch.object(sys, "argv", ["build.py", "r4d2b"]), mock.patch.object(build, "r4d2b") as called, \
                contextlib.redirect_stderr(errors), self.assertRaises(SystemExit):
            build.main()
        called.assert_not_called()
        self.assertIn("--platform が必要です", errors.getvalue())

    # (f) quality() は比較を流さない
    def test_quality_does_not_run_the_r4d2b_comparison(self):
        with mock.patch.object(build, "build_environment", return_value={}), \
                mock.patch.object(build, "run", side_effect=lambda args, *, env=None, capture=False: "" if capture else None) as called, \
                mock.patch.object(build, "r4d2b") as comparison, mock.patch.object(build, "stream_command") as stream:
            build.quality("linux-x86_64", self.root)
        comparison.assert_not_called()
        stream.assert_not_called()
        self.assertFalse(any("--r4d2b-compare" in map(str, call.args[0]) for call in called.call_args_list))


class R4D3BTests(TempCase):
    """R4D-3b(#544)の比較のジョブ r4d3b の接続。"""

    SUMMARY = "R4D-3b の比較: 入力 361 件・不一致 0 件・52.0 秒"
    GOOD = "R4D-3b の自己検査: 30 件合格\nR4D-3b の組 bind: 21 件・のべ 21.1 秒\n" + SUMMARY + "\n"
    COMMAND = ["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--test", "diagnostic_private",
               "--", "--r4d3b-compare"]

    def setUp(self):
        super().setUp()
        self.document = opened_workflow()

    # (a) 実際の native.yml の r4d3b のジョブ
    def test_actual_r4d3b_job_has_the_required_shape(self):
        jobs = self.document["jobs"]
        job = jobs["r4d3b"]
        # r4d2 と違うのは、最後の手順の名前とコマンドと、上限と、Intel Mac の道具(#569)を待って受け取ることだけ。
        expected = copy.deepcopy(jobs["r4d2"])
        expected["steps"][4:] = [MAC_TOOLS_STEP, {
            "name": "R4D-3b の旧版との比較",
            "run": "python3 -B native/ci/build.py r4d3b --platform '${{ matrix.platform }}'",
        }]
        expected["needs"] = ["build", "mac-tools"]
        # 実測の最長 10.4 分の 2 倍は 25 分に切り上がるが、道具の準備が延びる前の上限 30 分より短くしない(#569)。
        expected["timeout-minutes"] = 30
        self.assertEqual(job, expected)
        self.assertEqual(job["needs"], ["build", "mac-tools"])
        self.assertEqual(job["strategy"]["matrix"], jobs["build"]["strategy"]["matrix"])
        self.assertEqual(len(job["strategy"]["matrix"]["include"]), 4)
        self.assertEqual(job["timeout-minutes"], 30)
        callers = [name for name, value in jobs.items()
                   if any(check_workflow.native_build_command(step.get("run")) == "r4d3b" for step in value["steps"])]
        self.assertEqual(callers, ["r4d3b"])
        self.assertIn("r4d3b", jobs["distribution"]["needs"])

    def test_r4d3b_job_is_required(self):
        self.assertIn("r4d3b", check_workflow.REQUIRED_NATIVE_JOBS)
        self.assertEqual(check_workflow.check_document(self.document), [])
        changed = copy.deepcopy(self.document)
        del changed["jobs"]["r4d3b"]
        self.assertEqual(check_workflow.check_native_required(self.document), [])
        self.assertIn("必須のジョブがありません: r4d3b", check_workflow.check_native_required(changed))

    # (b) 上限
    def test_r4d3b_timeout_is_fixed_at_30(self):
        for value in (None, 0, 25, 29, 31, 60, "30", True):
            changed = copy.deepcopy(self.document)
            if value is None:
                changed["jobs"]["r4d3b"].pop("timeout-minutes")
            else:
                changed["jobs"]["r4d3b"]["timeout-minutes"] = value
            with self.subTest(value=value):
                self.assertTrue(check_workflow.check_document(changed))
        changed = copy.deepcopy(self.document)
        changed["jobs"]["build"]["steps"].append(
            {"name": "x", "run": "python3 -B native/ci/build.py r4d3b --platform '${{ matrix.platform }}'"})
        self.assertTrue(any("timeout-minutes は 30 が必要です" in error
                            for error in check_workflow.check_document(changed)))

    # (c) 工程の並びとオプション先行形
    def test_r4d3b_requires_python_before_the_comparison(self):
        for mutation in ("missing", "late", "version"):
            changed = copy.deepcopy(self.document)
            steps = changed["jobs"]["r4d3b"]["steps"]
            if mutation == "missing":
                del steps[2]
            elif mutation == "late":
                steps.append(steps.pop(2))
            else:
                steps[2]["with"]["python-version"] = "3.10.12"
            with self.subTest(mutation=mutation):
                self.assertTrue(check_workflow.check_document(changed))

    def test_r4d3b_option_first_forms_are_rejected(self):
        for arguments in ("--platform linux-x86_64 r4d3b", "--downloads downloads r4d3b", "-- r4d3b"):
            changed = copy.deepcopy(self.document)
            changed["jobs"]["r4d3b"]["steps"][5]["run"] = "python3 -B native/ci/build.py " + arguments
            with self.subTest(arguments=arguments):
                self.assertTrue(any("コマンド名をオプションより先" in error
                                    for error in check_workflow.check_document(changed)))

    # (d) r4d3b() が流すコマンドと、要約の行の確かめ
    def run_r4d3b(self, output):
        with mock.patch.object(build, "target_config", return_value=("t", None)) as target, \
                mock.patch.object(build, "prepare_r4d3b", return_value="/gnu:/bin") as prepare, \
                mock.patch.object(build, "build_environment", return_value={"MARK": "1", "PATH": "/bin"}) as environment, \
                mock.patch.object(build, "stream_command", return_value=output) as stream:
            build.r4d3b("linux-x86_64", self.root)
        target.assert_called_once_with("linux-x86_64")
        prepare.assert_called_once_with("linux-x86_64", self.root)
        return environment, stream

    def test_r4d3b_runs_the_comparison_once_with_the_quality_environment(self):
        environment, stream = self.run_r4d3b(self.GOOD)
        self.assertEqual((build.R4D3B_TIMEOUT, build.R4D3B_JOIN_TIMEOUT), (1800, 10))
        stream.assert_called_once_with(self.COMMAND, env={"MARK": "1", "PATH": "/gnu:/bin"}, timeout=1800, join_timeout=10,
                                       cwd=source_hash.ROOT / "native")
        self.assertEqual(environment.call_args.args[1], "linux-x86_64")
        self.assertEqual(environment.call_args.args[0].parent, self.root)

    def test_r4d3b_rejects_outputs_without_exactly_one_passing_summary(self):
        cases = {
            "empty": "",
            "not run": "R4D-3b の比較は流していない: 流すときは …\n",
            "partial": "R4D-3b の一部だけを流した: 21 件・不一致 0 件・1.1 秒\n",
            "mismatch": self.SUMMARY.replace("不一致 0", "不一致 1") + "\n",
            "zero inputs": self.SUMMARY.replace("入力 361", "入力 0") + "\n",
            "twice": self.GOOD + self.SUMMARY + "\n",
            "trailing text": self.SUMMARY + " extra\n",
            "leading space": " " + self.SUMMARY + "\n",
            "carriage return": self.SUMMARY + "\r\n",
        }
        for label, output in cases.items():
            with self.subTest(label=label), self.assertRaises(ValueError):
                self.run_r4d3b(output)

    # (e) Mac の道具の準備と、Git の実体の確かめ
    def prepare_tools(self, name, found):
        with mock.patch.object(build.shutil, "which", side_effect=found), mock.patch.object(build, "run") as run, \
                mock.patch.object(build.mac_tools, "restore") as self.restore, \
                mock.patch.object(build.s3d_ci, "environment", return_value={"PATH": "/gnu:/bin", "X": "1"}) as environment:
            path = build.prepare_r4d3b(name, self.root)
        environment.assert_called_once_with(self.root)
        self.assertEqual(path, "/gnu:/bin")
        return run

    def test_only_mac_installs_the_tools(self):
        for name in build.TARGETS:
            with self.subTest(name=name):
                run = self.prepare_tools(name, ["/one/git", "/one/git"])
                self.assertEqual(run.call_args_list, [mock.call(["brew", "install", "bash", "grep", "coreutils", "findutils"])]
                                 if name == "macos-arm64" else [])
                # Intel Mac は、brew で入れずに、mac-tools のジョブの道具を置く(#569)。
                self.assertEqual(self.restore.call_args_list, [mock.call(self.root)] if name == "macos-x86_64" else [])

    def test_a_changed_or_missing_git_is_rejected_on_mac(self):
        for name in ("macos-arm64", "macos-x86_64"):
            for found in (["/one/git", "/two/git"], ["/one/git", None], [None, None]):
                with self.subTest(name=name, found=found), self.assertRaises(ValueError):
                    self.prepare_tools(name, found)
        # 名前が違っても、実体が同じなら通す。
        real, link = self.root / "real-git", self.root / "link-git"
        real.write_text("x")
        link.symlink_to(real)
        self.prepare_tools("macos-arm64", [str(real), str(link)])

    # (f) main() の呼び分け
    def test_main_dispatches_r4d3b_and_requires_platform(self):
        for platform_name in build.TARGETS:
            argv = ["build.py", "r4d3b", "--platform", platform_name]
            with self.subTest(platform=platform_name), mock.patch.object(sys, "argv", argv), \
                    mock.patch.object(build, "workspace", return_value=self.root):
                with mock.patch.object(build, "r4d3b") as called:
                    self.assertEqual(build.main(), 0)
                called.assert_called_once_with(platform_name, self.root)
                with mock.patch.object(build, "r4d3b", side_effect=ValueError("x")), \
                        contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(build.main(), 1)
        errors = io.StringIO()
        with mock.patch.object(sys, "argv", ["build.py", "r4d3b"]), mock.patch.object(build, "r4d3b") as called, \
                contextlib.redirect_stderr(errors), self.assertRaises(SystemExit):
            build.main()
        called.assert_not_called()
        self.assertIn("--platform が必要です", errors.getvalue())

    # (g) quality() は比較を流さない
    def test_quality_does_not_run_the_r4d3b_comparison(self):
        with mock.patch.object(build, "build_environment", return_value={}), \
                mock.patch.object(build, "run", side_effect=lambda args, *, env=None, capture=False: "" if capture else None) as called, \
                mock.patch.object(build, "r4d3b") as comparison, mock.patch.object(build, "stream_command") as stream:
            build.quality("linux-x86_64", self.root)
        comparison.assert_not_called()
        stream.assert_not_called()
        self.assertFalse(any("--r4d3b-compare" in map(str, call.args[0]) for call in called.call_args_list))


class R4D4Tests(TempCase):
    """R4D-4(#486)の比較のジョブ r4d4 の接続。"""

    SUMMARY = "R4D-4 の比較: 入力 361 件・不一致 0 件・52.0 秒"
    GOOD = "R4D-4 の自己検査: 30 件合格\nR4D-4 の組 args: 1700 件・のべ 1.1 秒\n" + SUMMARY + "\n"
    COMMAND = ["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--test", "diagnostic_plan",
               "--", "--r4d4-compare"]

    def setUp(self):
        super().setUp()
        self.document = opened_workflow()

    # (a) 実際の native.yml の r4d4 のジョブ
    def test_actual_r4d4_job_has_the_required_shape(self):
        jobs = self.document["jobs"]
        job = jobs["r4d4"]
        # r4d3b と違うのは、最後の手順の名前とコマンドと、上限だけ(Mac の道具の用意は同じ)。
        expected = copy.deepcopy(jobs["r4d3b"])
        expected["steps"][5] = {
            "name": "R4D-4 の旧版との比較",
            "run": "python3 -B native/ci/build.py r4d4 --platform '${{ matrix.platform }}'",
        }
        expected["timeout-minutes"] = 90
        self.assertEqual(job, expected)
        self.assertEqual(job["needs"], ["build", "mac-tools"])
        self.assertEqual(job["strategy"]["matrix"], jobs["build"]["strategy"]["matrix"])
        self.assertEqual(len(job["strategy"]["matrix"]["include"]), 4)
        self.assertEqual(job["timeout-minutes"], 90)
        callers = [name for name, value in jobs.items()
                   if any(check_workflow.native_build_command(step.get("run")) == "r4d4" for step in value["steps"])]
        self.assertEqual(callers, ["r4d4"])
        self.assertIn("r4d4", jobs["distribution"]["needs"])

    def test_r4d4_job_is_required(self):
        self.assertIn("r4d4", check_workflow.REQUIRED_NATIVE_JOBS)
        self.assertEqual(check_workflow.check_document(self.document), [])
        changed = copy.deepcopy(self.document)
        del changed["jobs"]["r4d4"]
        self.assertEqual(check_workflow.check_native_required(self.document), [])
        self.assertIn("必須のジョブがありません: r4d4", check_workflow.check_native_required(changed))

    def test_r4d4_job_installs_the_dependencies_and_the_tools(self):
        # 旧版の YAML の読み取りに要る `requirements-dev.txt` は、prepare が入れる。
        steps = self.document["jobs"]["r4d4"]["steps"]
        self.assertEqual(steps[3]["run"], "python3 -B native/ci/build.py prepare --platform '${{ matrix.platform }}'")
        with mock.patch.object(build, "run") as run, mock.patch.object(build, "target_config", return_value=("t", None)), \
                mock.patch.object(build, "remove_installed_toolchain"):
            build.prepare("linux-x86_64")
        self.assertEqual(run.call_args_list[0].args[0][1:],
                         ["-m", "pip", "install", "-r", source_hash.ROOT / "requirements-dev.txt"])

    # (b) 上限
    def test_r4d4_timeout_is_fixed_at_90(self):
        for value in (None, 0, 60, 89, 91, "90", True):
            changed = copy.deepcopy(self.document)
            if value is None:
                changed["jobs"]["r4d4"].pop("timeout-minutes")
            else:
                changed["jobs"]["r4d4"]["timeout-minutes"] = value
            with self.subTest(value=value):
                self.assertTrue(check_workflow.check_document(changed))
        changed = copy.deepcopy(self.document)
        changed["jobs"]["build"]["steps"].append(
            {"name": "x", "run": "python3 -B native/ci/build.py r4d4 --platform '${{ matrix.platform }}'"})
        self.assertTrue(any("timeout-minutes は 90 が必要です" in error
                            for error in check_workflow.check_document(changed)))

    # (c) 工程の並びとオプション先行形
    def test_r4d4_requires_python_before_the_comparison(self):
        for mutation in ("missing", "late", "version"):
            changed = copy.deepcopy(self.document)
            steps = changed["jobs"]["r4d4"]["steps"]
            if mutation == "missing":
                del steps[2]
            elif mutation == "late":
                steps.append(steps.pop(2))
            else:
                steps[2]["with"]["python-version"] = "3.10.12"
            with self.subTest(mutation=mutation):
                self.assertTrue(check_workflow.check_document(changed))

    def test_r4d4_option_first_forms_are_rejected(self):
        for arguments in ("--platform linux-x86_64 r4d4", "--downloads downloads r4d4", "-- r4d4"):
            changed = copy.deepcopy(self.document)
            changed["jobs"]["r4d4"]["steps"][5]["run"] = "python3 -B native/ci/build.py " + arguments
            with self.subTest(arguments=arguments):
                self.assertTrue(any("コマンド名をオプションより先" in error
                                    for error in check_workflow.check_document(changed)))

    # (d) r4d4() が流すコマンドと、要約の行の確かめ
    def run_r4d4(self, output):
        with mock.patch.object(build, "target_config", return_value=("t", None)) as target, \
                mock.patch.object(build, "prepare_r4d3b", return_value="/gnu:/bin") as prepare, \
                mock.patch.object(build, "build_environment", return_value={"MARK": "1", "PATH": "/bin"}) as environment, \
                mock.patch.object(build, "stream_command", return_value=output) as stream:
            build.r4d4("linux-x86_64", self.root)
        target.assert_called_once_with("linux-x86_64")
        prepare.assert_called_once_with("linux-x86_64", self.root)
        return environment, stream

    def test_r4d4_runs_the_comparison_once_with_the_quality_environment(self):
        environment, stream = self.run_r4d4(self.GOOD)
        self.assertEqual((build.R4D4_TIMEOUT, build.R4D4_JOIN_TIMEOUT), (2700, 10))
        stream.assert_called_once_with(self.COMMAND, env={"MARK": "1", "PATH": "/gnu:/bin"}, timeout=2700, join_timeout=10,
                                       cwd=source_hash.ROOT / "native")
        self.assertEqual(environment.call_args.args[1], "linux-x86_64")
        self.assertEqual(environment.call_args.args[0].parent, self.root)

    def test_r4d4_rejects_outputs_without_exactly_one_passing_summary(self):
        cases = {
            "empty": "",
            "not run": "R4D-4 の比較は流していない: 流すときは …\n",
            "partial": "R4D-4 の一部だけを流した: 21 件・不一致 0 件・1.1 秒\n",
            "mismatch": self.SUMMARY.replace("不一致 0", "不一致 1") + "\n",
            "zero inputs": self.SUMMARY.replace("入力 361", "入力 0") + "\n",
            "twice": self.GOOD + self.SUMMARY + "\n",
            "trailing text": self.SUMMARY + " extra\n",
            "leading space": " " + self.SUMMARY + "\n",
            "carriage return": self.SUMMARY + "\r\n",
        }
        for label, output in cases.items():
            with self.subTest(label=label), self.assertRaises(ValueError):
                self.run_r4d4(output)

    # (e) main() の呼び分け
    def test_main_dispatches_r4d4_and_requires_platform(self):
        for platform_name in build.TARGETS:
            argv = ["build.py", "r4d4", "--platform", platform_name]
            with self.subTest(platform=platform_name), mock.patch.object(sys, "argv", argv), \
                    mock.patch.object(build, "workspace", return_value=self.root):
                with mock.patch.object(build, "r4d4") as called:
                    self.assertEqual(build.main(), 0)
                called.assert_called_once_with(platform_name, self.root)
                with mock.patch.object(build, "r4d4", side_effect=ValueError("x")), \
                        contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(build.main(), 1)
        errors = io.StringIO()
        with mock.patch.object(sys, "argv", ["build.py", "r4d4"]), mock.patch.object(build, "r4d4") as called, \
                contextlib.redirect_stderr(errors), self.assertRaises(SystemExit):
            build.main()
        called.assert_not_called()
        self.assertIn("--platform が必要です", errors.getvalue())

    # (f) quality() は比較を流さない
    def test_quality_does_not_run_the_r4d4_comparison(self):
        with mock.patch.object(build, "build_environment", return_value={}), \
                mock.patch.object(build, "run", side_effect=lambda args, *, env=None, capture=False: "" if capture else None) as called, \
                mock.patch.object(build, "r4d4") as comparison, mock.patch.object(build, "stream_command") as stream:
            build.quality("linux-x86_64", self.root)
        comparison.assert_not_called()
        stream.assert_not_called()
        self.assertFalse(any("--r4d4-compare" in map(str, call.args[0]) for call in called.call_args_list))


class R4D5Tests(TempCase):
    """R4D-5(#487)の比較のジョブ r4d5 の接続。"""

    SUMMARY = "R4D-5 の比較: 入力 361 件・不一致 0 件・52.0 秒"
    GOOD = "R4D-5 の自己検査: 30 件合格\nR4D-5 の組 status: 60 件・のべ 1.1 秒\n" + SUMMARY + "\n"
    COMMAND = ["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--test", "diagnostic_views",
               "--", "--r4d5-compare"]

    def setUp(self):
        super().setUp()
        self.document = opened_workflow()

    # (a) 実際の native.yml の r4d5 のジョブ
    def test_actual_r4d5_job_has_the_required_shape(self):
        jobs = self.document["jobs"]
        job = jobs["r4d5"]
        # r4d4 と違うのは、最後の手順の名前とコマンドだけ(Linux の strace は、コマンドの中で用意する)。
        expected = copy.deepcopy(jobs["r4d4"])
        expected["steps"][5] = {
            "name": "R4D-5 の旧版との比較",
            "run": "python3 -B native/ci/build.py r4d5 --platform '${{ matrix.platform }}'",
        }
        self.assertEqual(job, expected)
        self.assertEqual(job["needs"], ["build", "mac-tools"])
        self.assertEqual(job["strategy"]["matrix"], jobs["build"]["strategy"]["matrix"])
        self.assertEqual(len(job["strategy"]["matrix"]["include"]), 4)
        self.assertEqual(job["timeout-minutes"], 90)
        callers = [name for name, value in jobs.items()
                   if any(check_workflow.native_build_command(step.get("run")) == "r4d5" for step in value["steps"])]
        self.assertEqual(callers, ["r4d5"])
        self.assertIn("r4d5", jobs["distribution"]["needs"])

    def test_r4d5_job_is_required(self):
        self.assertIn("r4d5", check_workflow.REQUIRED_NATIVE_JOBS)
        self.assertEqual(check_workflow.check_document(self.document), [])
        changed = copy.deepcopy(self.document)
        del changed["jobs"]["r4d5"]
        self.assertEqual(check_workflow.check_native_required(self.document), [])
        self.assertIn("必須のジョブがありません: r4d5", check_workflow.check_native_required(changed))

    def test_r4d5_job_installs_the_dependencies_and_the_tools(self):
        # 旧版の YAML の読み取りに要る `requirements-dev.txt` は、prepare が入れる。
        steps = self.document["jobs"]["r4d5"]["steps"]
        self.assertEqual(steps[3]["run"], "python3 -B native/ci/build.py prepare --platform '${{ matrix.platform }}'")
        with mock.patch.object(build, "run") as run, mock.patch.object(build, "target_config", return_value=("t", None)), \
                mock.patch.object(build, "remove_installed_toolchain"):
            build.prepare("linux-x86_64")
        self.assertEqual(run.call_args_list[0].args[0][1:],
                         ["-m", "pip", "install", "-r", source_hash.ROOT / "requirements-dev.txt"])

    # (b) 上限
    def test_r4d5_timeout_is_fixed_at_90(self):
        for value in (None, 0, 60, 89, 91, "90", True):
            changed = copy.deepcopy(self.document)
            if value is None:
                changed["jobs"]["r4d5"].pop("timeout-minutes")
            else:
                changed["jobs"]["r4d5"]["timeout-minutes"] = value
            with self.subTest(value=value):
                self.assertTrue(check_workflow.check_document(changed))
        changed = copy.deepcopy(self.document)
        changed["jobs"]["build"]["steps"].append(
            {"name": "x", "run": "python3 -B native/ci/build.py r4d5 --platform '${{ matrix.platform }}'"})
        self.assertTrue(any("timeout-minutes は 90 が必要です" in error
                            for error in check_workflow.check_document(changed)))

    # (c) 工程の並びとオプション先行形
    def test_r4d5_requires_python_before_the_comparison(self):
        for mutation in ("missing", "late", "version"):
            changed = copy.deepcopy(self.document)
            steps = changed["jobs"]["r4d5"]["steps"]
            if mutation == "missing":
                del steps[2]
            elif mutation == "late":
                steps.append(steps.pop(2))
            else:
                steps[2]["with"]["python-version"] = "3.10.12"
            with self.subTest(mutation=mutation):
                self.assertTrue(check_workflow.check_document(changed))

    def test_r4d5_option_first_forms_are_rejected(self):
        for arguments in ("--platform linux-x86_64 r4d5", "--downloads downloads r4d5", "-- r4d5"):
            changed = copy.deepcopy(self.document)
            changed["jobs"]["r4d5"]["steps"][5]["run"] = "python3 -B native/ci/build.py " + arguments
            with self.subTest(arguments=arguments):
                self.assertTrue(any("コマンド名をオプションより先" in error
                                    for error in check_workflow.check_document(changed)))

    # (d) r4d5() が流すコマンドと、要約の行の確かめ
    def run_r4d5(self, output, name="linux-x86_64"):
        with mock.patch.object(build, "target_config", return_value=("t", None)) as target, \
                mock.patch.object(build, "prepare_r4d3b", return_value="/gnu:/bin") as prepare, \
                mock.patch.object(build, "build_environment", return_value={"MARK": "1", "PATH": "/bin"}) as environment, \
                mock.patch.object(build, "stream_command", return_value=output) as stream, \
                mock.patch.object(build, "r4d5_strace") as strace:
            build.r4d5(name, self.root)
        target.assert_called_once_with(name)
        prepare.assert_called_once_with(name, self.root)
        # strace は Linux だけで用意する。
        self.assertEqual(strace.call_args_list, [mock.call(self.root)] if name.startswith("linux-") else [])
        return environment, stream

    def test_r4d5_runs_the_comparison_once_with_the_quality_environment(self):
        environment, stream = self.run_r4d5(self.GOOD)
        self.assertEqual((build.R4D5_TIMEOUT, build.R4D5_JOIN_TIMEOUT), (3600, 10))
        stream.assert_called_once_with(self.COMMAND, env={"MARK": "1", "PATH": "/gnu:/bin"}, timeout=3600, join_timeout=10,
                                       cwd=source_hash.ROOT / "native")
        self.assertEqual(environment.call_args.args[1], "linux-x86_64")
        self.assertEqual(environment.call_args.args[0].parent, self.root)

    def test_r4d5_prepares_strace_only_on_linux(self):
        for name in build.TARGETS:
            with self.subTest(name=name):
                self.run_r4d5(self.GOOD, name)

    def strace(self, *, present, log=b'1 execve("/bin/true", ["/bin/true"], 0x0) = 0\n', fail=False):
        calls = []

        def run(args, **options):
            calls.append([str(arg) for arg in args])
            if args[0] == "strace":
                if fail:
                    raise subprocess.CalledProcessError(1, args)
                Path(args[args.index("-o") + 1]).write_bytes(log)
        with mock.patch.object(build.shutil, "which", return_value="/usr/bin/strace" if present else None), \
                mock.patch.object(build, "run", side_effect=run):
            build.r4d5_strace(self.root)
        return calls

    def test_r4d5_strace_is_installed_only_when_missing_and_must_record_once(self):
        install = [["sudo", "apt-get", "update"], ["sudo", "apt-get", "install", "-y", "--no-install-recommends", "strace"]]
        for present in (True, False):
            calls = self.strace(present=present)
            with self.subTest(present=present):
                self.assertEqual(calls[:-1], [] if present else install)
                self.assertEqual(calls[-1][:5], ["strace", "-f", "-e", "trace=execve", "-o"])
        for log in (b"", b"1 execve(1)\n2 execve(2)\n"):
            with self.subTest(log=log), self.assertRaises(ValueError):
                self.strace(present=True, log=log)
        with self.assertRaises(subprocess.CalledProcessError):
            self.strace(present=True, fail=True)

    def test_r4d5_rejects_outputs_without_exactly_one_passing_summary(self):
        cases = {
            "empty": "",
            "not run": "R4D-5 の比較は流していない: 流すときは …\n",
            "partial": "R4D-5 の一部だけを流した: 21 件・不一致 0 件・1.1 秒\n",
            "mismatch": self.SUMMARY.replace("不一致 0", "不一致 1") + "\n",
            "zero inputs": self.SUMMARY.replace("入力 361", "入力 0") + "\n",
            "twice": self.GOOD + self.SUMMARY + "\n",
            "trailing text": self.SUMMARY + " extra\n",
            "leading space": " " + self.SUMMARY + "\n",
            "carriage return": self.SUMMARY + "\r\n",
        }
        for label, output in cases.items():
            with self.subTest(label=label), self.assertRaises(ValueError):
                self.run_r4d5(output)

    # (e) main() の呼び分け
    def test_main_dispatches_r4d5_and_requires_platform(self):
        for platform_name in build.TARGETS:
            argv = ["build.py", "r4d5", "--platform", platform_name]
            with self.subTest(platform=platform_name), mock.patch.object(sys, "argv", argv), \
                    mock.patch.object(build, "workspace", return_value=self.root):
                with mock.patch.object(build, "r4d5") as called:
                    self.assertEqual(build.main(), 0)
                called.assert_called_once_with(platform_name, self.root)
                with mock.patch.object(build, "r4d5", side_effect=ValueError("x")), \
                        contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(build.main(), 1)
        errors = io.StringIO()
        with mock.patch.object(sys, "argv", ["build.py", "r4d5"]), mock.patch.object(build, "r4d5") as called, \
                contextlib.redirect_stderr(errors), self.assertRaises(SystemExit):
            build.main()
        called.assert_not_called()
        self.assertIn("--platform が必要です", errors.getvalue())

    # (f) quality() は比較を流さない
    def test_quality_does_not_run_the_r4d5_comparison(self):
        with mock.patch.object(build, "build_environment", return_value={}), \
                mock.patch.object(build, "run", side_effect=lambda args, *, env=None, capture=False: "" if capture else None) as called, \
                mock.patch.object(build, "r4d5") as comparison, mock.patch.object(build, "stream_command") as stream:
            build.quality("linux-x86_64", self.root)
        comparison.assert_not_called()
        stream.assert_not_called()
        self.assertFalse(any("--r4d5-compare" in map(str, call.args[0]) for call in called.call_args_list))


class R4EConnectionTests(TempCase):
    """R4E(#482)の検査入口 r4e_contract の CI への接続。比較は別のジョブ r4e・r4e-universal で流す。"""

    STRACE_LOG = b'1 execve("/bin/true", ["/bin/true"], 0x7ffd /* 1 var */) = 0\n1 +++ exited with 0 +++\n'

    def fake_run(self, calls, *, fail=None, archs="arm64 x86_64", strace_log=None):
        log = self.STRACE_LOG if strace_log is None else strace_log

        def run(args, *, env=None, capture=False):
            args = list(args)
            calls.append(args)
            if fail is not None and fail(args):
                raise subprocess.CalledProcessError(1, args)
            if args[0] == "strace":
                Path(args[args.index("-o") + 1]).write_bytes(log)
            if args[0] == "lipo":
                return archs
            return "" if capture else None
        return run

    def call_r4e(self, function, name, calls, **kwargs):
        received = self.root / "received"
        with mock.patch.object(build, "target_config", return_value=("test-target", None)) as config, \
                mock.patch.object(build, "extract_build", return_value=(received, {})) as extract, \
                mock.patch.object(build, "extract_universal", return_value=(received, {})) as universal, \
                mock.patch.object(build, "run", side_effect=self.fake_run(calls, **kwargs)), \
                mock.patch.object(build.platform, "python_version", return_value="3.10.11"), \
                mock.patch.object(build.platform, "python_implementation", return_value="CPython"):
            self.target_config, self.extract_build, self.extract_universal = config, extract, universal
            function(name, self.root / "downloads", self.root)
        return received

    @staticmethod
    def comparisons(calls):
        return [call for call in calls if call[:3] == [sys.executable, "-B", source_hash.ROOT / "native/ci/check_r4e.py"]]

    def assert_comparison(self, call, fixture, python):
        self.assertEqual(call[3:7], ["--fixture", fixture, "--legacy-python", python])
        self.assertEqual(call[7], "--temp-parent")
        self.assertEqual(Path(call[8]).parent, self.root)
        self.assertTrue(Path(call[8]).is_dir())
        self.assertEqual(len(call), 9)

    def venv_python(self, calls):
        venvs = [call for call in calls if call[:3] == [sys.executable, "-m", "venv"]]
        self.assertEqual(len(venvs), 1)
        folder = Path(venvs[0][3])
        self.assertEqual(folder.parent, self.root)
        python = folder / "bin/python"
        self.assertIn([python, "-m", "pip", "install", "--no-deps", "--require-hashes",
                       "-r", source_hash.ROOT / "native/ci/r4e-requirements.txt"], calls)
        self.assertLess(calls.index(venvs[0]), calls.index([python, "-m", "pip", "install", "--no-deps", "--require-hashes",
                                                            "-r", source_hash.ROOT / "native/ci/r4e-requirements.txt"]))
        return python

    def strace_calls(self, calls):
        return [call for call in calls if call[:2] == ["sudo", "apt-get"] or call[:1] == ["strace"]]

    def test_r4e_checks_the_two_builds_are_the_same_then_compares_the_first_on_all_four_platforms(self):
        for name in build.TARGETS:
            calls = []
            with self.subTest(platform=name):
                received = self.call_r4e(build.r4e, name, calls)
                self.target_config.assert_called_once_with(name)
                self.extract_build.assert_called_once_with(name, self.root / "downloads", self.root)
                python = self.venv_python(calls)
                checks = self.comparisons(calls)
                self.assertEqual(len(checks), 1)
                self.assert_comparison(checks[0], received / "1" / "r4e_contract", python)
                # 比較の前に、venv(と Linux では strace)を用意し、2 本が同じことを cmp で 1 回だけ確かめる(#516)。
                cmp_call = ["cmp", received / "1" / "r4e_contract", received / "2" / "r4e_contract"]
                self.assertEqual(calls.count(cmp_call), 1)
                self.assertEqual(calls.index(cmp_call), len(calls) - 2)
                self.assertEqual(calls.index(checks[0]), len(calls) - 1)
                traced = self.strace_calls(calls)
                if name.startswith("linux-"):
                    self.assertEqual(traced[:2], [["sudo", "apt-get", "update"], ["sudo", "apt-get", "install", "-y", "strace"]])
                    self.assertEqual(traced[2][:5], ["strace", "-f", "-e", "trace=execve", "-o"])
                    self.assertEqual(traced[2][6:], ["/bin/true"])
                    self.assertEqual(Path(traced[2][5]).parent.parent, self.root)
                    self.assertEqual(calls[:3], traced)
                else:
                    self.assertEqual(traced, [])

    def test_r4e_stops_at_the_failed_comparison_or_the_different_builds(self):
        for name in ("linux-x86_64", "macos-x86_64"):
            calls = []
            with self.subTest(platform=name), self.assertRaises(subprocess.CalledProcessError):
                self.call_r4e(build.r4e, name, calls, fail=lambda args: "check_r4e.py" in str(args))
            self.assertEqual(len(self.comparisons(calls)), 1)
        for name in build.TARGETS:
            calls = []
            with self.subTest(platform=name, failure="cmp"), self.assertRaises(subprocess.CalledProcessError):
                self.call_r4e(build.r4e, name, calls, fail=lambda args: args[0] == "cmp")
            self.assertEqual(self.comparisons(calls), [])

    def test_r4e_strace_failures_stop_before_the_legacy_venv_and_comparison(self):
        failures = (
            ("apt", {"fail": lambda args: args[:2] == ["sudo", "apt-get"] and "install" in args}, subprocess.CalledProcessError),
            ("update", {"fail": lambda args: args == ["sudo", "apt-get", "update"]}, subprocess.CalledProcessError),
            ("ptrace", {"fail": lambda args: args[0] == "strace"}, subprocess.CalledProcessError),
            ("empty-log", {"strace_log": b""}, ValueError),
            ("two-execve", {"strace_log": self.STRACE_LOG + b'2 execve("/bin/sh", ["sh"], 0x0) = 0\n'}, ValueError),
        )
        for label, options, error in failures:
            for function in (build.r4e, build.r4e_universal):
                name = "linux-arm64" if function is build.r4e else "macos-arm64"
                calls = []
                if function is build.r4e_universal:
                    # Mac では strace を使わないので、同じ失敗は起きない。
                    self.call_r4e(function, name, calls, **options)
                    self.assertEqual(self.strace_calls(calls), [])
                    self.assertEqual(len(self.comparisons(calls)), 1)
                    continue
                with self.subTest(label=label), self.assertRaises(error):
                    self.call_r4e(function, name, calls, **options)
                self.assertFalse(any(call[1:3] == ["-m", "venv"] for call in calls))
                self.assertEqual(self.comparisons(calls), [])
                self.extract_build.assert_not_called()

    def test_r4e_requires_cpython_3_10_11_for_the_legacy_venv(self):
        for version, implementation in (("3.10.12", "CPython"), ("3.11.9", "CPython"), ("3.10.11", "PyPy")):
            calls = []
            with self.subTest(version=version, implementation=implementation), \
                    mock.patch.object(build, "target_config", return_value=("test-target", None)), \
                    mock.patch.object(build, "extract_build", return_value=(self.root, {})) as extract, \
                    mock.patch.object(build, "run", side_effect=self.fake_run(calls)), \
                    mock.patch.object(build.platform, "python_version", return_value=version), \
                    mock.patch.object(build.platform, "python_implementation", return_value=implementation):
                with self.assertRaises(ValueError):
                    build.r4e("macos-arm64", self.root, self.root)
                self.assertEqual(calls, [])
                extract.assert_not_called()

    def test_r4e_dependency_install_failure_stops_before_comparison(self):
        calls = []
        with self.assertRaises(subprocess.CalledProcessError):
            self.call_r4e(build.r4e, "linux-x86_64", calls, fail=lambda args: "--require-hashes" in args)
        self.assertEqual(self.comparisons(calls), [])

    def test_r4e_universal_checks_signature_and_cpus_then_compares_on_both_macs(self):
        for name in ("macos-x86_64", "macos-arm64"):
            calls = []
            with self.subTest(platform=name):
                received = self.call_r4e(build.r4e_universal, name, calls)
                self.target_config.assert_called_once_with(name)
                self.extract_universal.assert_called_once_with(self.root / "downloads", self.root)
                self.extract_build.assert_not_called()
                fixture = received / "r4e_contract"
                python = self.venv_python(calls)
                checks = self.comparisons(calls)
                self.assertEqual(len(checks), 1)
                self.assert_comparison(checks[0], fixture, python)
                signature = ["codesign", "--verify", "--strict", "--verbose=2", fixture]
                cpus = ["lipo", "-archs", fixture]
                self.assertLess(calls.index(signature), calls.index(cpus))
                self.assertLess(calls.index(cpus), calls.index(checks[0]))
                self.assertEqual(self.strace_calls(calls), [])

    def test_r4e_universal_rejects_linux_wrong_cpus_bad_signature_and_failed_comparison(self):
        for name in ("linux-x86_64", "linux-arm64"):
            calls = []
            with self.subTest(platform=name), self.assertRaises(ValueError):
                self.call_r4e(build.r4e_universal, name, calls)
            self.assertEqual(calls, [])
        cases = (
            ("one-cpu", {"archs": "arm64"}, ValueError),
            ("signature", {"fail": lambda args: args[0] == "codesign"}, subprocess.CalledProcessError),
            ("comparison", {"fail": lambda args: "check_r4e.py" in str(args)}, subprocess.CalledProcessError),
        )
        for label, options, error in cases:
            calls = []
            with self.subTest(label=label), self.assertRaises(error):
                self.call_r4e(build.r4e_universal, "macos-x86_64", calls, **options)
            if label != "comparison":
                self.assertEqual(self.comparisons(calls), [])

    def test_main_requires_platform_and_dispatches_the_two_commands(self):
        for command in ("r4e", "r4e-universal"):
            with self.subTest(command=command):
                with mock.patch.object(sys, "argv", ["build.py", command]), \
                        mock.patch.object(build, "workspace", return_value=self.root), \
                        mock.patch.object(build, "r4e") as r4e, \
                        mock.patch.object(build, "r4e_universal") as universal, \
                        mock.patch("sys.stderr"), self.assertRaises(SystemExit) as stopped:
                    build.main()
                self.assertEqual(stopped.exception.code, 2)
                r4e.assert_not_called()
                universal.assert_not_called()
                for platform_name in ("linux-x86_64", "macos-arm64"):
                    called, other = ("r4e", "r4e_universal") if command == "r4e" else ("r4e_universal", "r4e")
                    with mock.patch.object(sys, "argv", ["build.py", command, "--platform", platform_name]), \
                            mock.patch.object(build, "workspace", return_value=self.root), \
                            mock.patch.object(build, called) as target, \
                            mock.patch.object(build, other) as unused, \
                            mock.patch.object(build, "quality") as quality, \
                            mock.patch.object(build, "reproduce") as reproduce:
                        self.assertEqual(build.main(), 0)
                        target.assert_called_once_with(platform_name, self.root / "downloads", self.root)
                        unused.assert_not_called()
                        quality.assert_not_called()
                        reproduce.assert_not_called()
                        target.side_effect = subprocess.CalledProcessError(1, "R4E")
                        self.assertEqual(build.main(), 1)

    def test_build_and_reproduce_do_not_run_the_r4e_comparison(self):
        # build と verify-universal の時間の枠に入らないので、比較は別のジョブだけで流す。
        for command in ("build", "reproduce"):
            with mock.patch.object(sys, "argv", ["build.py", command, "--platform", "macos-x86_64"]), \
                    mock.patch.object(build, "workspace", return_value=self.root), \
                    mock.patch.object(build, "quality"), \
                    mock.patch.object(build, "reproduce", return_value=self.root), \
                    mock.patch.object(build, "pack_tar") as pack, \
                    mock.patch.object(build, "probe"), mock.patch.object(build, "r4b_probe"), \
                    mock.patch.object(build, "r4r_probe"), mock.patch.object(build, "loop_state_probe"), \
                    mock.patch.object(build, "r4e_probe") as check:
                self.assertEqual(build.main(), 0)
                check.assert_not_called()
                self.assertIn("1/r4e_contract", pack.call_args.args[2])
                self.assertIn("2/r4e_contract", pack.call_args.args[2])
        with mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                mock.patch.object(build, "run", return_value="arm64 x86_64") as run, \
                mock.patch.object(build, "probe"), mock.patch.object(build, "r4b_probe"), \
                mock.patch.object(build, "r4r_probe"), mock.patch.object(build, "loop_state_probe"), \
                    mock.patch.object(build, "r4e_probe") as check:
            build.verify_universal(self.root, self.root)
            check.assert_not_called()
        commands = [call.args[0] for call in run.call_args_list]
        self.assertIn(["codesign", "--verify", "--strict", "--verbose=2", self.root / "r4e_contract"], commands)
        self.assertIn(["lipo", "-archs", self.root / "r4e_contract"], commands)

    def test_quality_runs_the_example_tests_and_their_failure_is_fatal(self):
        test = ["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "r4e_contract"]
        with mock.patch.object(build, "build_environment", return_value={}), \
                mock.patch.object(build, "run", side_effect=lambda args, *, env=None, capture=False: "" if capture else None) as run:
            build.quality("linux-x86_64", self.root)
        commands = [call.args[0] for call in run.call_args_list]
        self.assertIn(test, commands)
        self.assertLess(commands.index(["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "r4r_contract"]), commands.index(test))

        def failing(args, *, env=None, capture=False):
            if list(args) == test:
                raise subprocess.CalledProcessError(101, args)
            return "" if capture else None
        with mock.patch.object(build, "build_environment", return_value={}), \
                mock.patch.object(build, "run", side_effect=failing), \
                self.assertRaises(subprocess.CalledProcessError):
            build.quality("linux-x86_64", self.root)

    def test_reproduce_builds_copies_and_compares_the_r4e_example(self):
        def build_run(missing=False, second=None):
            count = []

            def run(args, *, env=None, capture=False):
                if args[:2] == ["cargo", "build"]:
                    self.assertEqual(args[args.index("--example", args.index("loop_state_fixture")) + 1], "r4e_contract")
                    count.append(1)
                    folder = Path(env["CARGO_TARGET_DIR"]) / "test-target/release"
                    (folder / "examples").mkdir(parents=True)
                    (folder / "dev-workflow").write_bytes(elf())
                    for example in ("r4b_contract", "r4r_contract", "loop_state_fixture", "r4e_contract", "implement_guard_contract", "r4g_contract", "diff_snapshot_contract", "r4a_rest_contract", "adopt_candidate_contract", "s2e_contract", "r4h_contract", "implementer_choice_contract", "implement_agent_contract", "publish_guard_contract", "loop_permission_contract", "loop_startup_contract", "review_agent_contract", "review_guard_contract", "integrate_guard_contract"):
                        if missing and example == "r4e_contract":
                            continue
                        data = second if example == "r4e_contract" and len(count) == 2 and second is not None else elf()
                        (folder / "examples" / example).write_bytes(data)
                elif args[0] == "cmp":
                    subprocess.run(args, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                else:
                    self.fail(f"unexpected command: {args}")
            return run

        def reproduce(run, static=binary_tools.check_static_elf):
            with mock.patch.object(build, "target_config", return_value=("test-target", 62)), \
                    mock.patch.object(build, "tool_record", return_value={"linker": "test"}), \
                    mock.patch.object(build, "identity", return_value={"rustc": "rustc 1.99.1 (test)"}), \
                    mock.patch.object(build, "check_static_elf", side_effect=static) as checked, \
                    mock.patch.object(build, "run", side_effect=run), \
                    mock.patch.dict(os.environ, {}, clear=True):
                return build.reproduce("linux-x86_64", self.root), checked

        folder, checked = reproduce(build_run())
        record = make_dist.read_json(folder / "record.json")
        for number in (1, 2):
            self.assertEqual((folder / str(number) / "r4e_contract").stat().st_mode & 0o777, 0o755)
            self.assertIn(f"{number}/r4e_contract", record["files"])
            self.assertIn(mock.call(folder / str(number) / "r4e_contract", 62), checked.call_args_list)
        # 2 本の不一致・欠落・動的な ELF は止める。
        with self.assertRaises(subprocess.CalledProcessError):
            reproduce(build_run(second=elf() + b"changed"))
        with self.assertRaises(OSError):
            reproduce(build_run(missing=True))
        with self.assertRaises(ValueError):
            reproduce(build_run(second=elf(segment=2, needed=True)))

    def test_reproduce_compares_both_builds_on_every_platform(self):
        # 2 回のビルドの一致は 4 機種とも cmp で確かめる(Mac の CPU ごとのビルドも。#516)。ELF の検査は Linux だけ。
        for name, machine in (("linux-x86_64", 62), ("linux-arm64", 183), ("macos-x86_64", None), ("macos-arm64", None)):
            cmps = []

            def run(args, *, env=None, capture=False, fail=False):
                if args[:2] == ["cargo", "build"]:
                    folder = Path(env["CARGO_TARGET_DIR"]) / "test-target/release"
                    (folder / "examples").mkdir(parents=True)
                    for filename in build.CI_BINARIES:
                        (folder / ("examples/" + filename if filename in build.EXAMPLES else filename)).write_bytes(b"binary")
                elif args[0] == "cmp":
                    cmps.append(list(args))
                    if fail:
                        raise subprocess.CalledProcessError(1, args)
                else:
                    self.fail(f"unexpected command: {args}")

            def reproduce(fail):
                with mock.patch.object(build, "target_config", return_value=("test-target", machine)), \
                        mock.patch.object(build, "build_environment", side_effect=lambda temporary, platform: {"CARGO_TARGET_DIR": str(temporary)}), \
                        mock.patch.object(build, "tool_record", return_value={"linker": "test"}), \
                        mock.patch.object(build, "identity", return_value={"rustc": "rustc 1.99.1 (test)"}), \
                        mock.patch.object(build, "check_static_elf") as checked, \
                        mock.patch.object(build, "run", side_effect=lambda *a, **k: run(*a, **k, fail=fail)):
                    return build.reproduce(name, self.root), checked

            with self.subTest(platform=name):
                folder, checked = reproduce(False)
                self.assertEqual(cmps, [["cmp", folder / "1" / filename, folder / "2" / filename] for filename in build.CI_BINARIES])
                self.assertEqual(checked.call_count, 2 * len(build.CI_BINARIES) if machine is not None else 0)
                self.assertTrue((folder / "record.json").is_file())
            # cmp が失敗したら、record.json を書かずに止まる。
            cmps.clear()
            before = set(self.root.glob(name + "-*"))
            with self.subTest(platform=name, failure="cmp"), self.assertRaises(subprocess.CalledProcessError):
                reproduce(True)
            self.assertEqual(len(cmps), 1)
            (stage,) = set(self.root.glob(name + "-*")) - before
            self.assertFalse((stage / "record.json").exists())

    def test_transfer_allowlists_include_the_example_and_reject_changes(self):
        self.assertIn("1/r4e_contract", build.BUILD_FILES)
        self.assertIn("2/r4e_contract", build.BUILD_FILES)
        self.assertIn("r4e_contract", build.UNIVERSAL_FILES)
        for signed, names in ((False, build.BUILD_FILES), (True, build.UNIVERSAL_FILES)):
            folder = self.root / ("universal" if signed else "build")
            for name in names:
                self.write(str(folder.relative_to(self.root) / name), b"fixture", 0o755)
            record = {"files": {name: binary_tools.sha256(folder / name) for name in names}}
            if signed:
                record["signing"] = {"identifier": build.SIGN_ID}
            make_dist.write_json(folder / "record.json", record)
            fixture = folder / ("r4e_contract" if signed else "1/r4e_contract")
            with mock.patch.object(build, "identity", return_value={}):
                self.assertEqual(build.read_record(folder), record)
                for mutation in ("missing", "hash", "mode", "record"):
                    changed = copy.deepcopy(record)
                    if mutation == "missing":
                        fixture.rename(self.root / "saved")
                    elif mutation == "hash":
                        fixture.write_bytes(b"changed")
                    elif mutation == "mode":
                        fixture.chmod(0o644)
                    else:
                        changed["files"].pop(str(fixture.relative_to(folder)))
                    make_dist.write_json(folder / "record.json", changed)
                    with self.subTest(signed=signed, mutation=mutation), self.assertRaises(ValueError):
                        build.read_record(folder)
                    if mutation == "missing":
                        (self.root / "saved").rename(fixture)
                    elif mutation == "hash":
                        fixture.write_bytes(b"fixture")
                    elif mutation == "mode":
                        fixture.chmod(0o755)
                    make_dist.write_json(folder / "record.json", record)
        # tar の受け取りも同じ一覧で行う(欠けた tar は拒む)。
        partial = self.root / "partial"
        names = [name for name in build.BUILD_FILES if name != "2/r4e_contract"]
        for name in names:
            self.write(str(Path("partial") / name), b"fixture", 0o755)
        self.write("partial/record.json", b"{}")
        downloads = self.root / "downloads"
        downloads.mkdir()
        binary_tools.pack_tar(partial, downloads / "linux-x86_64.tar", [*names, "record.json"])
        with self.assertRaises(ValueError):
            build.extract_build("linux-x86_64", downloads, self.root)

    def test_package_checks_the_example_but_distributes_only_the_product(self):
        folders = {}
        for name in ("linux-x86_64", "linux-arm64"):
            folder = self.root / name
            for relative in build.BUILD_FILES:
                self.write(f"{name}/{relative}", elf(build.TARGETS[name][3]), 0o755)
            folders[name] = (folder, {"targets": {name: {}}})
        universal = self.root / "universal"
        for relative in build.UNIVERSAL_FILES:
            self.write(f"universal/{relative}", macho(), 0o755)
        bundle = self.root / "bundle"
        with mock.patch.object(build, "extract_build", side_effect=lambda name, downloads, work: folders[name]), \
                mock.patch.object(build, "extract_universal", return_value=(universal, {"targets": {}, "signing": {}})), \
                mock.patch.object(build, "identity", return_value={}), \
                mock.patch.object(build, "run") as run, \
                mock.patch.object(build, "check_static_elf") as static, \
                mock.patch.object(build, "make_dist", return_value=bundle) as dist, \
                mock.patch.object(build, "pack_tar") as pack, \
                mock.patch.dict(os.environ, {"GITHUB_RUN_ID": "1", "GITHUB_SERVER_URL": "https://example.invalid", "GITHUB_REPOSITORY": "a/b"}):
            build.package(self.root, self.root)
        for name in ("linux-x86_64", "linux-arm64"):
            folder = folders[name][0]
            self.assertIn(mock.call(["cmp", folder / "1/r4e_contract", folder / "2/r4e_contract"]), run.call_args_list)
            self.assertIn(mock.call(folder / "1/r4e_contract", build.TARGETS[name][3]), static.call_args_list)
        binaries = dist.call_args.args[0]
        self.assertEqual(binaries, [folders["linux-x86_64"][0] / "1/dev-workflow", folders["linux-arm64"][0] / "1/dev-workflow",
                                    universal / "dev-workflow"])
        self.assertEqual(pack.call_args.args[2], [*make_dist.BINARY_PATHS, "SHA256SUMS", "build-info.json"])
        self.assertEqual([path.name for path in binaries], ["dev-workflow"] * 3)
        self.assertFalse(any("r4e" in name for name in pack.call_args.args[2]))

    def test_workflow_runs_r4e_in_two_separate_jobs(self):
        document = opened_workflow()
        jobs = document["jobs"]
        self.assertEqual(check_workflow.check_document(document), [])
        self.assertLessEqual(DISTRIBUTION_NEEDS_BEFORE_603, set(jobs["distribution"]["needs"]))
        expected = {
            "r4e": ("build", jobs["build"]["strategy"], "native-build-${{ matrix.platform }}",
                    "python3 -B native/ci/build.py r4e --platform '${{ matrix.platform }}'"),
            "r4e-universal": ("combine", jobs["verify-universal"]["strategy"], "native-universal",
                              "python3 -B native/ci/build.py r4e-universal --platform '${{ matrix.platform }}'"),
        }
        for job, (needs, strategy, artifact, command) in expected.items():
            with self.subTest(job=job):
                steps = jobs[job]["steps"]
                self.assertEqual(jobs[job]["needs"], needs)
                self.assertEqual(jobs[job]["strategy"], strategy)
                self.assertEqual(jobs[job]["runs-on"], "${{ matrix.runner }}")
                self.assertEqual(jobs[job]["timeout-minutes"], 30)
                self.assertEqual(steps[:3], jobs["build"]["steps"][:3])
                self.assertEqual(steps[3]["run"], "python3 -B native/ci/build.py prepare --platform '${{ matrix.platform }}'")
                self.assertEqual(steps[4]["uses"], "actions/download-artifact@d3f86a106a0bac45b974a628896c90dbdf5c8093")
                self.assertEqual(steps[4]["with"]["name"], artifact)
                self.assertEqual(steps[4]["with"]["path"], "${{ runner.temp }}/native-ci/downloads")
                self.assertEqual(steps[-1]["run"], command)
                self.assertEqual(len(steps), 6)
        self.assertEqual(len(jobs["r4e"]["strategy"]["matrix"]["include"]), 4)
        self.assertEqual({row["platform"] for row in jobs["r4e-universal"]["strategy"]["matrix"]["include"]},
                         set(build.R4E_UNIVERSAL_PLATFORMS))

    def test_workflow_rejects_wrong_timeouts_missing_python_and_other_command_forms(self):
        document = opened_workflow()
        for job, operation in (("r4e", "r4e"), ("r4e-universal", "r4e-universal")):
            for renamed in (False, True):
                base = copy.deepcopy(document)
                key = job
                if renamed:
                    key = "compare"
                    base["jobs"][key] = base["jobs"].pop(job)
                self.assertEqual(check_workflow.check_document(base), [])
                for value in (None, 0, 15, 29, 31, 60, "30", True):
                    changed = copy.deepcopy(base)
                    if value is None:
                        changed["jobs"][key].pop("timeout-minutes")
                    else:
                        changed["jobs"][key]["timeout-minutes"] = value
                    with self.subTest(job=job, renamed=renamed, value=value):
                        self.assertTrue(any("timeout-minutes は 30" in error for error in check_workflow.check_document(changed)))
            for mutation in ("remove", "late", "early", "version"):
                changed = copy.deepcopy(document)
                steps = changed["jobs"][job]["steps"]
                if mutation == "remove":
                    steps.pop(2)
                elif mutation == "late":
                    steps.append(steps.pop(2))
                elif mutation == "early":
                    steps.insert(1, steps.pop(2))
                else:
                    steps[2]["with"]["python-version"] = "3.10.12"
                with self.subTest(job=job, mutation=mutation):
                    self.assertTrue(check_workflow.check_document(changed))
            for arguments in (f"--platform macos-arm64 {operation}", f"--downloads downloads {operation}", f"-- {operation}"):
                changed = copy.deepcopy(document)
                changed["jobs"][job]["steps"][-1]["run"] = "python3 -B native/ci/build.py " + arguments
                with self.subTest(job=job, arguments=arguments):
                    errors = check_workflow.check_document(changed)
                    self.assertTrue(any("コマンド名をオプションより先" in error for error in errors))
        # build の 60 分の枠の中で比較を流す形は、上限が合わないので拒む。
        changed = copy.deepcopy(document)
        changed["jobs"]["build"]["steps"].append({"run": "python3 -B native/ci/build.py r4e --platform '${{ matrix.platform }}'"})
        self.assertTrue(any("timeout-minutes は 30" in error for error in check_workflow.check_document(changed)))

    def test_command_names_do_not_match_by_prefix(self):
        prefix = "python3 -B native/ci/build.py "
        self.assertEqual(check_workflow.native_build_command(prefix + "r4e --platform linux-x86_64"), "r4e")
        self.assertEqual(check_workflow.native_build_command(prefix + "r4e-universal --platform macos-arm64"), "r4e-universal")
        self.assertEqual(check_workflow.native_build_command(prefix + "r4e-universal"), "r4e-universal")
        for command in ("r4ex", "r4e-", "r4e-universalx", "r4e_universal", "r4e-universal-"):
            with self.subTest(command=command):
                self.assertIsNone(check_workflow.native_build_command(prefix + command))



class ImplementGuardConnectionTests(TempCase):
    """S3I-A(#474)の検査専用入口 implement_guard_contract の CI への接続。比較は別のジョブ
    implement-guard(build の後・4 機種)と implement-guard-universal(combine の後・Mac 2 機種)で流す。"""

    def setUp(self):
        super().setUp()
        self.document = opened_workflow()

    def fake_run(self, calls, *, fail=None, archs="arm64 x86_64"):
        def run(args, *, env=None, capture=False):
            args = list(args)
            calls.append(args)
            if fail is not None and fail(args):
                raise subprocess.CalledProcessError(1, args)
            if args[0] == "lipo":
                return archs
            return "" if capture else None
        return run

    def call(self, function, name, calls, **kwargs):
        received = self.root / "received"
        with mock.patch.object(build, "target_config", return_value=("test-target", None)) as config, \
                mock.patch.object(build, "extract_build", return_value=(received, {})) as extract, \
                mock.patch.object(build, "extract_universal", return_value=(received, {})) as universal, \
                mock.patch.object(build, "run", side_effect=self.fake_run(calls, **kwargs)):
            self.target_config, self.extract_build, self.extract_universal = config, extract, universal
            function(name, self.root / "downloads", self.root)
        return received

    @staticmethod
    def comparisons(calls):
        return [call for call in calls if call[:3] == [sys.executable, "-B", source_hash.ROOT / "native/ci/check_implement_guard.py"]]

    @staticmethod
    def strace_calls(calls):
        return [call for call in calls if call[:2] == ["sudo", "apt-get"] or call[:1] == ["strace"]]

    def test_compares_the_first_built_binary_on_all_four_platforms(self):
        for name in build.TARGETS:
            calls = []
            with self.subTest(platform=name):
                received = self.call(build.implement_guard, name, calls)
                self.target_config.assert_called_once_with(name)
                self.extract_build.assert_called_once_with(name, self.root / "downloads", self.root)
                checks = self.comparisons(calls)
                # 比較の前に 2 本が同じことを cmp で 1 回だけ確かめ(#516)、比較は 1 本目だけ。
                cmp_call = ["cmp", received / "1" / "implement_guard_contract", received / "2" / "implement_guard_contract"]
                self.assertEqual(checks, [[sys.executable, "-B", source_hash.ROOT / "native/ci/check_implement_guard.py",
                                           "--fixture", received / "1" / "implement_guard_contract"]])
                self.assertEqual(calls, [cmp_call, *checks])
                # strace は入れない(設計: 無ければ比較器が未実施と記録する)。
                self.assertEqual(self.strace_calls(calls), [])

    def test_comparison_failure_is_fatal(self):
        for name in ("linux-x86_64", "macos-arm64"):
            with self.subTest(platform=name), self.assertRaises(subprocess.CalledProcessError):
                self.call(build.implement_guard, name, [], fail=lambda args: "check_implement_guard.py" in str(args))
        for name in build.TARGETS:
            calls = []
            with self.subTest(platform=name, failure="cmp"), self.assertRaises(subprocess.CalledProcessError):
                self.call(build.implement_guard, name, calls, fail=lambda args: args[0] == "cmp")
            self.assertEqual(self.comparisons(calls), [])

    def test_universal_checks_signature_and_cpus_then_runs_the_signed_scope(self):
        for name in build.IMPLEMENT_GUARD_UNIVERSAL_PLATFORMS:
            calls = []
            with self.subTest(platform=name):
                received = self.call(build.implement_guard_universal, name, calls)
                self.extract_universal.assert_called_once_with(self.root / "downloads", self.root)
                self.extract_build.assert_not_called()
                fixture = received / "implement_guard_contract"
                checks = self.comparisons(calls)
                self.assertEqual(checks, [[sys.executable, "-B", source_hash.ROOT / "native/ci/check_implement_guard.py",
                                           "--fixture", fixture, "--scope", "signed"]])
                signature = ["codesign", "--verify", "--strict", "--verbose=2", fixture]
                cpus = ["lipo", "-archs", fixture]
                self.assertLess(calls.index(signature), calls.index(cpus))
                self.assertLess(calls.index(cpus), calls.index(checks[0]))
                self.assertEqual(self.strace_calls(calls), [])

    def test_universal_rejects_linux_wrong_cpus_bad_signature_and_failed_comparison(self):
        for name in ("linux-x86_64", "linux-arm64"):
            calls = []
            with self.subTest(platform=name), self.assertRaises(ValueError):
                self.call(build.implement_guard_universal, name, calls)
            self.assertEqual(calls, [])
        for label, options, error in (
                ("one-cpu", {"archs": "arm64"}, ValueError),
                ("signature", {"fail": lambda args: args[0] == "codesign"}, subprocess.CalledProcessError),
                ("comparison", {"fail": lambda args: "check_implement_guard.py" in str(args)}, subprocess.CalledProcessError)):
            calls = []
            with self.subTest(label=label), self.assertRaises(error):
                self.call(build.implement_guard_universal, "macos-x86_64", calls, **options)
            if label != "comparison":
                self.assertEqual(self.comparisons(calls), [])

    def test_main_requires_platform_and_dispatches_the_two_commands(self):
        for command, called, other in (("implement-guard", "implement_guard", "implement_guard_universal"),
                                       ("implement-guard-universal", "implement_guard_universal", "implement_guard")):
            with self.subTest(command=command):
                with mock.patch.object(sys, "argv", ["build.py", command]), \
                        mock.patch.object(build, "workspace", return_value=self.root), \
                        mock.patch.object(build, called) as target, \
                        mock.patch("sys.stderr"), self.assertRaises(SystemExit) as stopped:
                    build.main()
                self.assertEqual(stopped.exception.code, 2)
                target.assert_not_called()
                with mock.patch.object(sys, "argv", ["build.py", command, "--platform", "macos-arm64"]), \
                        mock.patch.object(build, "workspace", return_value=self.root), \
                        mock.patch.object(build, called) as target, \
                        mock.patch.object(build, other) as unused, \
                        mock.patch.object(build, "quality") as quality, \
                        mock.patch.object(build, "reproduce") as reproduce:
                    self.assertEqual(build.main(), 0)
                    target.assert_called_once_with("macos-arm64", self.root / "downloads", self.root)
                    unused.assert_not_called()
                    quality.assert_not_called()
                    reproduce.assert_not_called()
                    target.side_effect = subprocess.CalledProcessError(1, "S3I-A")
                    self.assertEqual(build.main(), 1)

    def test_build_and_verify_universal_do_not_run_the_comparison(self):
        # build と verify-universal の時間の枠に入らないので、比較は別のジョブだけで流す。
        with mock.patch.object(sys, "argv", ["build.py", "build", "--platform", "linux-x86_64"]), \
                mock.patch.object(build, "workspace", return_value=self.root), \
                mock.patch.object(build, "quality"), \
                mock.patch.object(build, "reproduce", return_value=self.root), \
                mock.patch.object(build, "pack_tar") as pack, \
                mock.patch.object(build, "probe"), mock.patch.object(build, "r4b_probe"), \
                mock.patch.object(build, "r4r_probe"), mock.patch.object(build, "loop_state_probe"), \
                mock.patch.object(build, "implement_guard_probe") as check:
            self.assertEqual(build.main(), 0)
            check.assert_not_called()
            self.assertIn("1/implement_guard_contract", pack.call_args.args[2])
            self.assertIn("2/implement_guard_contract", pack.call_args.args[2])
        with mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                mock.patch.object(build, "run", return_value="arm64 x86_64") as run, \
                mock.patch.object(build, "probe"), mock.patch.object(build, "r4b_probe"), \
                mock.patch.object(build, "r4r_probe"), mock.patch.object(build, "loop_state_probe"), \
                mock.patch.object(build, "implement_guard_probe") as check:
            build.verify_universal(self.root, self.root)
            check.assert_not_called()
        commands = [call.args[0] for call in run.call_args_list]
        self.assertIn(["codesign", "--verify", "--strict", "--verbose=2", self.root / "implement_guard_contract"], commands)
        self.assertIn(["lipo", "-archs", self.root / "implement_guard_contract"], commands)

    def test_quality_runs_the_example_tests_and_their_failure_is_fatal(self):
        test = ["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "implement_guard_contract"]
        with mock.patch.object(build, "build_environment", return_value={}), \
                mock.patch.object(build, "run", side_effect=lambda args, *, env=None, capture=False: "" if capture else None) as run:
            build.quality("linux-x86_64", self.root)
        commands = [call.args[0] for call in run.call_args_list]
        self.assertIn(test, commands)
        self.assertLess(commands.index(["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "r4r_contract"]),
                        commands.index(test))

        def failing(args, *, env=None, capture=False):
            if list(args) == test:
                raise subprocess.CalledProcessError(101, args)
            return "" if capture else None
        with mock.patch.object(build, "build_environment", return_value={}), \
                mock.patch.object(build, "run", side_effect=failing), \
                self.assertRaises(subprocess.CalledProcessError):
            build.quality("linux-x86_64", self.root)

    def test_fixture_is_not_a_distribution_binary(self):
        self.assertIn("implement_guard_contract", build.CI_BINARIES)
        self.assertIn("implement_guard_contract", build.EXAMPLES)
        self.assertFalse(any("implement_guard" in path for path in make_dist.BINARY_PATHS))
        self.assertIn("1/implement_guard_contract", build.BUILD_FILES)
        self.assertIn("2/implement_guard_contract", build.BUILD_FILES)
        self.assertIn("implement_guard_contract", build.UNIVERSAL_FILES)

    def test_workflow_has_the_two_required_jobs(self):
        jobs = self.document["jobs"]
        job = jobs["implement-guard"]
        self.assertEqual(job["needs"], "build")
        self.assertEqual(job["timeout-minutes"], 45)
        self.assertEqual({row["platform"] for row in job["strategy"]["matrix"]["include"]}, set(build.TARGETS))
        self.assertEqual(job["steps"][-1]["run"], "python3 -B native/ci/build.py implement-guard --platform '${{ matrix.platform }}'")
        self.assertEqual(job["steps"][-2]["with"]["name"], "native-build-${{ matrix.platform }}")
        universal = jobs["implement-guard-universal"]
        self.assertEqual(universal["needs"], "combine")
        self.assertEqual(universal["timeout-minutes"], 20)
        self.assertEqual({row["platform"] for row in universal["strategy"]["matrix"]["include"]},
                         set(build.IMPLEMENT_GUARD_UNIVERSAL_PLATFORMS))
        self.assertEqual(universal["steps"][-1]["run"],
                         "python3 -B native/ci/build.py implement-guard-universal --platform '${{ matrix.platform }}'")
        self.assertEqual(universal["steps"][-2]["with"]["name"], "native-universal")
        for name in ("implement-guard", "implement-guard-universal"):
            self.assertEqual(jobs[name]["steps"][2]["with"], {"python-version": "3.10.11"})
        # build と verify-universal の上限は、S3I-A では変えない(main の値のまま)。
        self.assertEqual(jobs["build"]["timeout-minutes"], 20)
        self.assertEqual(jobs["verify-universal"]["timeout-minutes"], 60)

    def test_required_jobs_and_the_two_jobs_shape_are_checked(self):
        self.assertEqual(check_workflow.check_native_required(self.document), [])
        self.assertIn("implement-guard", self.document["jobs"]["distribution"]["needs"])
        self.assertIn("implement-guard-universal", self.document["jobs"]["distribution"]["needs"])
        for name in check_workflow.REQUIRED_NATIVE_JOBS:
            with self.subTest(removed=name):
                changed = copy.deepcopy(self.document)
                del changed["jobs"][name]
                self.assertTrue(check_workflow.check_native_required(changed))
        for name, needs in (("implement-guard", "build"), ("implement-guard-universal", "combine")):
            with self.subTest(step=name):
                changed = copy.deepcopy(self.document)
                changed["jobs"][name]["steps"] = [s for s in changed["jobs"][name]["steps"]
                                                  if "build.py implement-guard" not in s.get("run", "")]
                self.assertTrue(check_workflow.check_native_required(changed))
            with self.subTest(platform=name):
                changed = copy.deepcopy(self.document)
                changed["jobs"][name]["strategy"]["matrix"]["include"].pop()
                self.assertTrue(check_workflow.check_native_required(changed))
            for other in ("policy", "combine" if needs == "build" else "build", ["build", "combine"]):
                with self.subTest(needs=name, value=other):
                    changed = copy.deepcopy(self.document)
                    changed["jobs"][name]["needs"] = other
                    self.assertTrue(check_workflow.check_native_required(changed))
        self.write(".github/workflows/native.yml", json.dumps(mac_scope_form.add_scope(
            {**self.document, "jobs": {k: v for k, v in self.document["jobs"].items() if k != "implement-guard"}})).encode())
        self.assertTrue(any("implement-guard" in p for p in check_workflow.check_workflows(self.root)))

    def test_policy_fixes_the_timeouts_python_and_command_form_of_the_two_jobs(self):
        self.assertEqual(check_workflow.check_document(self.document), [])
        for job, minutes in (("implement-guard", 45), ("implement-guard-universal", 20)):
            for value in (None, 0, minutes - 1, minutes + 1, str(minutes), True):
                changed = copy.deepcopy(self.document)
                if value is None:
                    changed["jobs"][job].pop("timeout-minutes")
                else:
                    changed["jobs"][job]["timeout-minutes"] = value
                with self.subTest(job=job, value=value):
                    self.assertTrue(check_workflow.check_document(changed))
            changed = copy.deepcopy(self.document)
            changed["jobs"][job]["steps"].pop(2)
            with self.subTest(job=job, python="removed"):
                self.assertTrue(any("Python 3.10.11" in error for error in check_workflow.check_document(changed)))
            operation = job
            for arguments in (f"--platform linux-x86_64 {operation}", f"-- {operation}"):
                changed = copy.deepcopy(self.document)
                changed["jobs"][job]["steps"][-1]["run"] = "python3 -B native/ci/build.py " + arguments
                with self.subTest(job=job, arguments=arguments):
                    errors = check_workflow.check_document(changed)
                    self.assertTrue(any("コマンド名をオプションより先" in error for error in errors))
        self.assertEqual(check_workflow.native_build_command("python3 -B native/ci/build.py implement-guard --platform x"),
                         "implement-guard")
        self.assertEqual(check_workflow.native_build_command("python3 -B native/ci/build.py implement-guard-universal"),
                         "implement-guard-universal")
        self.assertIsNone(check_workflow.native_build_command("python3 -B native/ci/build.py implement-guards"))


class R4GConnectionTests(TempCase):
    """R4G(#479)の検査入口 r4g_contract の CI への接続。比較は別のジョブ r4g・r4g-universal で流す
    (2026-11-12 12:59 の決定)。build に残すのは、r4g_contract のビルドと example の単体検査だけ。"""

    def fake_run(self, calls, *, fail=None, archs="arm64 x86_64"):
        def run(args, *, env=None, capture=False, timeout=1800):
            args = list(args)
            calls.append(args)
            if fail is not None and fail(args):
                raise subprocess.CalledProcessError(1, args)
            if args[0] == "lipo":
                return archs
            return "" if capture else None
        return run

    def call_r4g(self, function, name, calls, **kwargs):
        received = self.root / "received"
        with mock.patch.object(build, "target_config", return_value=("test-target", None)) as config, \
                mock.patch.object(build, "extract_build", return_value=(received, {})) as extract, \
                mock.patch.object(build, "extract_universal", return_value=(received, {})) as universal, \
                mock.patch.object(build, "prepare_r4g_linux") as linux, \
                mock.patch.object(build, "r4g_probe") as probe, \
                mock.patch.object(build, "run", side_effect=self.fake_run(calls, **kwargs)):
            self.target_config, self.extract_build, self.extract_universal = config, extract, universal
            self.linux, self.probe = linux, probe
            function(name, self.root / "downloads", self.root)
        return received

    def test_quality_requires_example_tests(self):
        test = ["cargo","test","--locked","-p","dev-workflow-cli","--example","r4g_contract"]
        with mock.patch.object(build,"build_environment",return_value={}),mock.patch.object(build,"run",side_effect=lambda args,*,env=None,capture=False:"" if capture else None) as run:
            build.quality("linux-x86_64",self.root)
        self.assertIn(test,[call.args[0] for call in run.call_args_list])

        def failing(args, *, env=None, capture=False):
            if list(args) == test:
                raise subprocess.CalledProcessError(101, args)
            return "" if capture else None
        with mock.patch.object(build,"build_environment",return_value={}),mock.patch.object(build,"run",side_effect=failing),self.assertRaises(subprocess.CalledProcessError):
            build.quality("linux-x86_64",self.root)

    def test_probe_command_short_tmpdir_strace_and_failure_is_fatal(self):
        fixture=self.root/"r4g_contract"
        for system,extra in (("Linux",["--require-strace","--require-userns"]),("Darwin",[])):
            with mock.patch.object(build.platform,"system",return_value=system),mock.patch.object(build,"run") as run:
                build.r4g_probe(fixture)
            self.assertEqual(run.call_args.args[0],[sys.executable,"-B",source_hash.ROOT/"native/ci/check_r4g.py","--fixture",fixture,*extra])
            self.assertEqual(run.call_args.kwargs["timeout"],build.R4G_TIMEOUT)
            # AF_UNIX のパスの上限(Mac は103)に収まる短い一時フォルダ。比較の後に消える。
            temporary=Path(run.call_args.kwargs["env"]["TMPDIR"])
            self.assertTrue(str(temporary).startswith("/tmp/r4g"))
            self.assertLessEqual(len(str(temporary))+len("/pending-contract-xxxxxxxx/xdg/dev-workflow/guard-socket"),103)
            self.assertFalse(temporary.exists())
        with mock.patch.object(build,"run",side_effect=subprocess.CalledProcessError(1,"comparison")):
            with self.assertRaises(subprocess.CalledProcessError):build.r4g_probe(fixture)

    def test_r4g_checks_the_two_builds_are_the_same_then_compares_the_first_on_all_four_platforms(self):
        for name in build.TARGETS:
            calls = []
            with self.subTest(platform=name):
                received = self.call_r4g(build.r4g, name, calls)
                self.target_config.assert_called_once_with(name)
                self.extract_build.assert_called_once_with(name, self.root / "downloads", self.root)
                self.extract_universal.assert_not_called()
                self.assertEqual(self.probe.call_args_list, [mock.call(received / "1" / "r4g_contract")])
                # Linux だけ、比較の前に strace と利用者の名前空間を用意する。
                self.assertEqual(self.linux.call_count, 1 if name.startswith("linux-") else 0)
                # 比較の前に、2 本が同じことを cmp で 1 回だけ確かめる(#516)。
                self.assertEqual(calls, [["cmp", received / "1" / "r4g_contract", received / "2" / "r4g_contract"]])

    def test_r4g_stops_at_the_failed_comparison_the_different_builds_and_preparation_failure(self):
        received = self.root / "received"
        with mock.patch.object(build, "target_config", return_value=("t", None)), \
                mock.patch.object(build, "extract_build", return_value=(received, {})), \
                mock.patch.object(build, "prepare_r4g_linux"), \
                mock.patch.object(build, "run"), \
                mock.patch.object(build, "r4g_probe", side_effect=subprocess.CalledProcessError(1, "R4G")) as probe, \
                self.assertRaises(subprocess.CalledProcessError):
            build.r4g("linux-x86_64", self.root, self.root)
        self.assertEqual(probe.call_count, 1)
        for name in build.TARGETS:
            with self.subTest(platform=name, failure="cmp"), \
                    mock.patch.object(build, "target_config", return_value=("t", None)), \
                    mock.patch.object(build, "extract_build", return_value=(received, {})), \
                    mock.patch.object(build, "prepare_r4g_linux"), \
                    mock.patch.object(build, "run", side_effect=subprocess.CalledProcessError(1, "cmp")), \
                    mock.patch.object(build, "r4g_probe") as probe, \
                    self.assertRaises(subprocess.CalledProcessError):
                build.r4g(name, self.root, self.root)
            probe.assert_not_called()
        with mock.patch.object(build, "target_config", return_value=("t", None)), \
                mock.patch.object(build, "extract_build") as extract, \
                mock.patch.object(build, "prepare_r4g_linux", side_effect=subprocess.CalledProcessError(100, "apt")), \
                mock.patch.object(build, "r4g_probe") as probe, \
                self.assertRaises(subprocess.CalledProcessError):
            build.r4g("linux-arm64", self.root, self.root)
        extract.assert_not_called()
        probe.assert_not_called()

    def test_r4g_universal_checks_signature_and_cpus_then_compares_on_both_macs(self):
        for name in build.R4G_UNIVERSAL_PLATFORMS:
            calls = []
            with self.subTest(platform=name):
                received = self.call_r4g(build.r4g_universal, name, calls)
                fixture = received / "r4g_contract"
                self.target_config.assert_called_once_with(name)
                self.extract_universal.assert_called_once_with(self.root / "downloads", self.root)
                self.extract_build.assert_not_called()
                self.linux.assert_not_called()
                self.assertEqual(calls, [["codesign", "--verify", "--strict", "--verbose=2", fixture], ["lipo", "-archs", fixture]])
                self.probe.assert_called_once_with(fixture)
        self.assertEqual(set(build.R4G_UNIVERSAL_PLATFORMS), {"macos-x86_64", "macos-arm64"})

    def test_r4g_universal_rejects_linux_wrong_cpus_and_bad_signature(self):
        for name in ("linux-x86_64", "linux-arm64"):
            calls = []
            with self.subTest(platform=name), self.assertRaises(ValueError):
                self.call_r4g(build.r4g_universal, name, calls)
            self.assertEqual(calls, [])
            self.probe.assert_not_called()
        for label, options, error in (("one-cpu", {"archs": "arm64"}, ValueError),
                                      ("signature", {"fail": lambda args: args[0] == "codesign"}, subprocess.CalledProcessError)):
            calls = []
            with self.subTest(label=label), self.assertRaises(error):
                self.call_r4g(build.r4g_universal, "macos-x86_64", calls, **options)
            self.probe.assert_not_called()

    def test_prepare_on_linux_requires_strace_and_user_namespaces(self):
        restrict=self.root/"restrict"
        cases=((None,"1",[["sudo","apt-get","update"],["sudo","apt-get","install","-y","--no-install-recommends","strace"],
                           ["sudo","sysctl","-w","kernel.apparmor_restrict_unprivileged_userns=0"]]),
               ("/usr/bin/strace","0",[]))
        for which,value,expected in cases:
            restrict.write_text(value+"\n",encoding="ascii")
            with mock.patch.object(build.shutil,"which",return_value=which),mock.patch.object(build,"R4G_USERNS_RESTRICT",restrict),mock.patch.object(build,"run") as run:
                build.prepare_r4g_linux()
            self.assertEqual([call.args[0] for call in run.call_args_list],expected)
        # prepare(配る工程でも使う)と build・reproduce は R4G の準備をしない。r4g・r4g-universal の始めだけで行う。
        with mock.patch.dict(os.environ),mock.patch.object(build,"target_config",return_value=("t",None)),mock.patch.object(build,"run"),mock.patch.object(build,"prepare_r4g_linux") as linux:
            os.environ.pop("GITHUB_ACTIONS",None)
            build.prepare("macos-arm64")
            build.prepare("linux-x86_64")
            linux.assert_not_called()

    def test_main_requires_platform_and_dispatches_the_two_commands(self):
        for command, called, other in (("r4g", "r4g", "r4g_universal"), ("r4g-universal", "r4g_universal", "r4g")):
            with self.subTest(command=command):
                with mock.patch.object(sys, "argv", ["build.py", command]), \
                        mock.patch.object(build, "workspace", return_value=self.root), \
                        mock.patch.object(build, called) as target, \
                        mock.patch("sys.stderr"), self.assertRaises(SystemExit) as stopped:
                    build.main()
                self.assertEqual(stopped.exception.code, 2)
                target.assert_not_called()
                for platform_name in ("linux-x86_64", "macos-arm64"):
                    with mock.patch.object(sys, "argv", ["build.py", command, "--platform", platform_name]), \
                            mock.patch.object(build, "workspace", return_value=self.root), \
                            mock.patch.object(build, called) as target, \
                            mock.patch.object(build, other) as unused, \
                            mock.patch.object(build, "quality") as quality, \
                            mock.patch.object(build, "reproduce") as reproduce:
                        self.assertEqual(build.main(), 0)
                        target.assert_called_once_with(platform_name, self.root / "downloads", self.root)
                        unused.assert_not_called()
                        quality.assert_not_called()
                        reproduce.assert_not_called()
                        target.side_effect = subprocess.CalledProcessError(1, "R4G")
                        self.assertEqual(build.main(), 1)

    def test_build_reproduce_and_verify_universal_do_not_run_the_r4g_comparison(self):
        # build と verify-universal の時間の枠に入らないので、比較と Linux の準備は別のジョブだけで行う。
        for command in ("build", "reproduce"):
            for platform_name in build.TARGETS:
                with mock.patch.object(sys, "argv", ["build.py", command, "--platform", platform_name]), \
                        mock.patch.object(build, "workspace", return_value=self.root), \
                        mock.patch.object(build, "quality"), \
                        mock.patch.object(build, "reproduce", return_value=self.root), \
                        mock.patch.object(build, "pack_tar") as pack, \
                        mock.patch.object(build, "probe"), mock.patch.object(build, "r4b_probe"), \
                        mock.patch.object(build, "r4r_probe"), mock.patch.object(build, "loop_state_probe"), \
                        mock.patch.object(build, "r4g_probe") as check, \
                        mock.patch.object(build, "prepare_r4g_linux") as linux:
                    self.assertEqual(build.main(), 0)
                    check.assert_not_called()
                    linux.assert_not_called()
                    # 比較のジョブが受け取るので、tar には2回分の r4g_contract を入れる。
                    self.assertIn("1/r4g_contract", pack.call_args.args[2])
                    self.assertIn("2/r4g_contract", pack.call_args.args[2])
        with mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                mock.patch.object(build, "run", return_value="arm64 x86_64") as run, \
                mock.patch.object(build, "probe"), mock.patch.object(build, "r4b_probe"), \
                mock.patch.object(build, "r4r_probe"), mock.patch.object(build, "loop_state_probe"), \
                mock.patch.object(build, "r4g_probe") as check:
            build.verify_universal(self.root, self.root)
            check.assert_not_called()
        commands = [call.args[0] for call in run.call_args_list]
        self.assertIn(["codesign", "--verify", "--strict", "--verbose=2", self.root / "r4g_contract"], commands)
        self.assertIn(["lipo", "-archs", self.root / "r4g_contract"], commands)

    def test_workflow_runs_r4g_in_two_separate_jobs(self):
        document = opened_workflow()
        jobs = document["jobs"]
        self.assertEqual(check_workflow.check_document(document), [])
        # R4G の比較が落ちたら配布の tar を作らない(R4B・R4R と同じ)。
        self.assertLessEqual(DISTRIBUTION_NEEDS_BEFORE_603, set(jobs["distribution"]["needs"]))
        # R4G は build と verify-universal の上限を変えない(比較を外したので。main の値のまま)。
        self.assertEqual((jobs["build"]["timeout-minutes"], jobs["verify-universal"]["timeout-minutes"]), (20, 60))
        expected = {
            "r4g": ("build", jobs["build"]["strategy"], "native-build-${{ matrix.platform }}",
                    "python3 -B native/ci/build.py r4g --platform '${{ matrix.platform }}'"),
            "r4g-universal": ("combine", jobs["verify-universal"]["strategy"], "native-universal",
                              "python3 -B native/ci/build.py r4g-universal --platform '${{ matrix.platform }}'"),
        }
        for job, (needs, strategy, artifact, command) in expected.items():
            with self.subTest(job=job):
                steps = jobs[job]["steps"]
                self.assertEqual(jobs[job]["needs"], needs)
                self.assertEqual(jobs[job]["strategy"], strategy)
                self.assertEqual(jobs[job]["runs-on"], "${{ matrix.runner }}")
                self.assertEqual(jobs[job]["timeout-minutes"], check_workflow.R4G_TIMEOUTS[job])
                self.assertEqual(steps[:3], jobs["build"]["steps"][:3])
                self.assertEqual(steps[3]["run"], "python3 -B native/ci/build.py prepare --platform '${{ matrix.platform }}'")
                self.assertEqual(steps[4]["uses"], "actions/download-artifact@d3f86a106a0bac45b974a628896c90dbdf5c8093")
                self.assertEqual(steps[4]["with"], {"name": artifact, "path": "${{ runner.temp }}/native-ci/downloads",
                                                    "merge-multiple": True})
                self.assertEqual(steps[-1]["run"], command)
                self.assertEqual(len(steps), 6)
        self.assertEqual(len(jobs["r4g"]["strategy"]["matrix"]["include"]), 4)
        self.assertEqual({row["platform"] for row in jobs["r4g-universal"]["strategy"]["matrix"]["include"]},
                         set(build.R4G_UNIVERSAL_PLATFORMS))
        self.assertEqual(check_workflow.R4G_TIMEOUTS, {"r4g": 60, "r4g-universal": 30})

    def test_workflow_rejects_wrong_timeouts_missing_python_and_other_command_forms(self):
        document = opened_workflow()
        for job in ("r4g", "r4g-universal"):
            minutes = check_workflow.R4G_TIMEOUTS[job]
            for renamed in (False, True):
                base = copy.deepcopy(document)
                key = job
                if renamed:
                    key = "compare"
                    base["jobs"][key] = base["jobs"].pop(job)
                self.assertEqual(check_workflow.check_document(base), [])
                for value in (None, 0, minutes - 1, minutes + 1, 60 if minutes != 60 else 30, str(minutes), True):
                    changed = copy.deepcopy(base)
                    if value is None:
                        changed["jobs"][key].pop("timeout-minutes")
                    else:
                        changed["jobs"][key]["timeout-minutes"] = value
                    with self.subTest(job=job, renamed=renamed, value=value):
                        self.assertTrue(any(f"timeout-minutes は {minutes}" in error
                                            for error in check_workflow.check_document(changed)))
            # 比較の前の Python 3.10.11 が無い・遅い・早すぎる・版が違う形は拒む。
            for mutation in ("remove", "late", "early", "version"):
                changed = copy.deepcopy(document)
                steps = changed["jobs"][job]["steps"]
                if mutation == "remove":
                    steps.pop(2)
                elif mutation == "late":
                    steps.append(steps.pop(2))
                elif mutation == "early":
                    steps.insert(1, steps.pop(2))
                else:
                    steps[2]["with"]["python-version"] = "3.10.12"
                with self.subTest(job=job, mutation=mutation):
                    self.assertTrue(check_workflow.check_document(changed))
            # オプションを先に置く形・別の表記は許さない。
            for arguments in (f"--platform linux-x86_64 {job}", f"-- {job}", f"--downloads d {job}"):
                changed = copy.deepcopy(document)
                changed["jobs"][job]["steps"][-1]["run"] = f"python3 -B native/ci/build.py {arguments}"
                with self.subTest(job=job, arguments=arguments):
                    self.assertTrue(any("コマンド名をオプションより先" in error
                                        for error in check_workflow.check_document(changed)))
        self.assertEqual(check_workflow.native_build_command("python3 -B native/ci/build.py r4g --platform x"), "r4g")
        self.assertEqual(check_workflow.native_build_command("python3 -B native/ci/build.py r4g-universal"), "r4g-universal")
        self.assertIsNone(check_workflow.native_build_command("python3 -B native/ci/build.py r4gx"))

    def test_fixture_is_not_a_distribution_binary(self):
        self.assertIn("r4g_contract",build.CI_BINARIES)
        self.assertIn("r4g_contract",build.EXAMPLES)
        self.assertFalse(any("r4g" in path for path in make_dist.BINARY_PATHS))


class R4aRestConnectionTests(TempCase):
    def test_quality_runs_example_unit_tests(self):
        def run(args, *, env=None, capture=False):
            return "" if capture else None
        with mock.patch.object(build,"build_environment",return_value={}),mock.patch.object(build,"run",side_effect=run) as called:
            build.quality("linux-x86_64",self.root)
        commands=[call.args[0] for call in called.call_args_list]
        self.assertIn(["cargo","test","--locked","-p","dev-workflow-cli","--example","r4a_rest_contract"],commands)
        self.assertIn(["cargo","test","--locked","-p","dev-workflow-platform","--example","r4a_rest_platform"],commands)

    def test_probe_is_strict_and_failure_is_fatal(self):
        with mock.patch.object(build,"run") as called:
            build.r4a_rest_probe(Path("fixture"))
        args=called.call_args.args[0]
        self.assertEqual(args[0],sys.executable)
        self.assertIn("--strict-pending",args)
        self.assertNotIn("--no-selftest",args)
        with mock.patch.object(build,"run") as called:
            build.r4a_rest_probe(Path("fixture"),selftest=False)
        self.assertIn("--no-selftest",called.call_args.args[0])
        self.assertEqual(called.call_args.kwargs["env"]["R4A_REST_PYTHON"],sys.executable)
        with mock.patch.object(build,"run",side_effect=subprocess.CalledProcessError(1,"x")):
            with self.assertRaises(subprocess.CalledProcessError):build.r4a_rest_probe(Path("fixture"))

    def test_build_job_checks_same_builds_compares_the_first_and_universal_uses_signed_file(self):
        folder=self.root/"folder"
        for name in build.TARGETS:
            with self.subTest(platform=name),mock.patch.object(build,"target_config") as config,mock.patch.object(build,"extract_build",return_value=(folder,{})),mock.patch.object(build,"run") as called,mock.patch.object(build,"r4a_rest_probe") as probe:
                build.r4a_rest_build(name,self.root,self.root)
            config.assert_called_once_with(name)
            # 比較の前に 2 本が同じことを cmp で 1 回だけ確かめ(#516)、比較は 1 回目だけ。
            called.assert_called_once_with(["cmp",folder/"1"/"r4a_rest_contract",folder/"2"/"r4a_rest_contract"])
            self.assertEqual([c.args[0] for c in probe.call_args_list],[folder/"1"/"r4a_rest_contract"])
            # 比較器の自己検査は、その 1 回の比較で流す。
            self.assertEqual([c.kwargs.get("selftest") for c in probe.call_args_list],[True])
            # 2 本が違えば、比較せずに止まる。
            with mock.patch.object(build,"target_config"),mock.patch.object(build,"extract_build",return_value=(folder,{})),mock.patch.object(build,"run",side_effect=subprocess.CalledProcessError(1,"cmp")),mock.patch.object(build,"r4a_rest_probe") as probe:
                with self.assertRaises(subprocess.CalledProcessError):build.r4a_rest_build(name,self.root,self.root)
            probe.assert_not_called()
        fixture=folder/"r4a_rest_contract"
        def run(args,*,env=None,capture=False):
            return "arm64 x86_64" if capture else None
        with mock.patch.object(build,"target_config") as config,mock.patch.object(build,"extract_universal",return_value=(folder,{})),mock.patch.object(build,"run",side_effect=run) as called,mock.patch.object(build,"r4a_rest_probe") as probe:
            build.r4a_rest_universal("macos-arm64",self.root,self.root)
        config.assert_called_once_with("macos-arm64")
        self.assertEqual([c.args[0] for c in called.call_args_list],[["codesign","--verify","--strict","--verbose=2",fixture],["lipo","-archs",fixture]])
        probe.assert_called_once_with(fixture)
        # CPU が 1 種類しか無いときは、比べずに止まる。
        with mock.patch.object(build,"target_config"),mock.patch.object(build,"extract_universal",return_value=(folder,{})),mock.patch.object(build,"run",side_effect=lambda args,*,env=None,capture=False:"arm64" if capture else None),mock.patch.object(build,"r4a_rest_probe") as probe:
            with self.assertRaises(ValueError):build.r4a_rest_universal("macos-arm64",self.root,self.root)
        probe.assert_not_called()
        for name in ("linux-x86_64","linux-arm64"):
            with mock.patch.object(build,"extract_universal") as extracted,self.assertRaises(ValueError):
                build.r4a_rest_universal(name,self.root,self.root)
            extracted.assert_not_called()

    def test_required_jobs_and_shape_are_checked(self):
        workflow=opened_workflow()
        self.assertEqual(check_workflow.check_native_required(workflow),[])
        for name in ("r4a-rest","r4a-rest-universal"):self.assertIn(name,check_workflow.REQUIRED_NATIVE_JOBS)
        for name in ("r4a-rest","r4a-rest-universal"):
            with self.subTest(removed=name):
                changed=copy.deepcopy(workflow)
                del changed["jobs"][name]
                self.assertTrue(any(name in p for p in check_workflow.check_native_required(changed)))
            with self.subTest(step=name):
                changed=copy.deepcopy(workflow)
                changed["jobs"][name]["steps"]=[s for s in changed["jobs"][name]["steps"] if "build.py "+name not in s.get("run","")]
                self.assertTrue(check_workflow.check_native_required(changed))
            with self.subTest(platform=name):
                changed=copy.deepcopy(workflow)
                changed["jobs"][name]["strategy"]["matrix"]["include"].pop()
                self.assertTrue(check_workflow.check_native_required(changed))
            with self.subTest(no_platform_argument=name):
                changed=copy.deepcopy(workflow)
                for step in changed["jobs"][name]["steps"]:
                    if "build.py "+name in step.get("run",""):step["run"]=step["run"].split(" --platform")[0]
                self.assertTrue(check_workflow.check_native_required(changed))
        self.assertEqual({(name,needs) for name,sub,_,needs in check_workflow.COMPARISON_JOBS if sub.startswith("r4a-rest")},
                         {("r4a-rest","build"),("r4a-rest-universal","combine")})

    def test_workflow_jobs_and_timeouts(self):
        workflow=opened_workflow()
        jobs=workflow["jobs"]
        self.assertEqual(jobs["r4a-rest"]["needs"],"build")
        self.assertEqual(jobs["r4a-rest-universal"]["needs"],"combine")
        self.assertEqual(jobs["r4a-rest"]["timeout-minutes"],60)
        self.assertEqual(jobs["r4a-rest-universal"]["timeout-minutes"],45)
        for name in ("r4a-rest","r4a-rest-universal"):
            steps=jobs[name]["steps"]
            python=[i for i,step in enumerate(steps) if "setup-python" in step.get("uses","")]
            runs=[i for i,step in enumerate(steps) if "build.py "+name in step.get("run","")]
            self.assertEqual(len(python),1);self.assertEqual(len(runs),1)
            self.assertLess(python[0],runs[0])
            self.assertEqual(steps[python[0]]["with"]["python-version"],"3.10.11")
            prepare=[i for i,step in enumerate(steps) if "build.py prepare --platform" in step.get("run","")]
            self.assertEqual(len(prepare),1)
            self.assertLess(python[0],prepare[0]);self.assertLess(prepare[0],runs[0])

    def test_policy_requires_prepare_before_the_comparison(self):
        workflow=opened_workflow()
        self.assertEqual(check_workflow.check_document(workflow),[])
        for job in ("r4a-rest","r4a-rest-universal"):
            changed=copy.deepcopy(workflow)
            changed["jobs"][job]["steps"]=[step for step in changed["jobs"][job]["steps"] if "build.py prepare" not in step.get("run","")]
            self.assertTrue(any("prepare" in problem for problem in check_workflow.check_document(changed)),job)

    def test_example_is_not_a_distribution_binary(self):
        self.assertFalse(any("r4a_rest" in path for path in make_dist.BINARY_PATHS))


class AdoptConnectionTests(TempCase):
    def test_quality_requires_the_example_tests(self):
        with mock.patch.object(build,"build_environment",return_value={}),mock.patch.object(build,"run",side_effect=lambda args,*,env=None,capture=False:"" if capture else None) as run:
            build.quality("linux-x86_64",self.root)
        # 取り込んだ S3D のモジュール(diff_snapshot::)と R4A の 4 モジュール(candidate_keys::・r4a_rest_support::・
        # resolve_task_dir_definition::・task_digest_definition::)の単体検査は、R4C の example の単体検査から外す(s3d・R4A の検査に残す)。
        commands=[call.args[0] for call in run.call_args_list]
        skips=["--skip","diff_snapshot::","--skip","candidate_keys::","--skip","r4a_rest_support::","--skip","resolve_task_dir_definition::","--skip","task_digest_definition::"]
        self.assertIn(["cargo","test","--locked","-p","dev-workflow-cli","--example","adopt_candidate_contract","--",*skips],commands)
        self.assertEqual(build.ADOPT_IMPORTED_SKIPS,("diff_snapshot::","candidate_keys::","r4a_rest_support::","resolve_task_dir_definition::","task_digest_definition::"))
        self.assertNotIn(["cargo","test","--locked","-p","dev-workflow-cli","--example","adopt_candidate_contract"],commands)

    def test_probe_command_records_evidence_and_failure_is_fatal(self):
        fixture=self.root/"adopt_candidate_contract"
        reference=self.root/"diff_snapshot_contract"
        with mock.patch.object(build,"run") as run:
            build.adopt_probe(fixture,reference,{"PATH":"/gnu"})
        self.assertEqual(run.call_args.args[0],[sys.executable,"-B",source_hash.ROOT/"native/ci/check_adopt_candidate.py","--fixture",fixture,"--diff-snapshot-fixture",reference,"--evidence"])
        self.assertEqual(run.call_args.kwargs,{"env":{"PATH":"/gnu"}})
        # Linux の CI では、/proc を隠す組を作れないとき失敗にする指定を渡す(既定は渡さない)。
        with mock.patch.object(build,"run") as run:
            build.adopt_probe(fixture,reference,None,require_userns=True)
        self.assertEqual(run.call_args.args[0][-1],"--require-userns")
        with mock.patch.object(build,"run") as run:
            build.adopt_probe(fixture,reference)
        self.assertNotIn("--require-userns",run.call_args.args[0])
        with mock.patch.object(build,"run",side_effect=subprocess.CalledProcessError(1,"comparison")):
            with self.assertRaises(subprocess.CalledProcessError):build.adopt_probe(fixture,reference)

    def test_build_and_verify_universal_no_longer_run_the_adopt_comparison(self):
        for command in ("build","reproduce"):
            with mock.patch.object(sys,"argv",["build.py",command,"--platform","linux-x86_64"]),mock.patch.object(build,"workspace",return_value=self.root),mock.patch.object(build,"quality"),mock.patch.object(build,"reproduce",return_value=self.root),mock.patch.object(build,"pack_tar"),mock.patch.object(build,"probe"),mock.patch.object(build,"r4b_probe"),mock.patch.object(build,"r4r_probe"),mock.patch.object(build,"loop_state_probe"),mock.patch.object(build,"adopt_probe") as check:
                self.assertEqual(build.main(),0)
                check.assert_not_called()
        with mock.patch.object(build,"extract_universal",return_value=(self.root,{})),mock.patch.object(build,"run",return_value="arm64 x86_64"),mock.patch.object(build,"probe"),mock.patch.object(build,"r4b_probe"),mock.patch.object(build,"r4r_probe"),mock.patch.object(build,"adopt_probe") as check:
            build.verify_universal(self.root,self.root)
            check.assert_not_called()

    def test_r4c_commands_run_the_comparison_on_both_builds_and_the_signed_file(self):
        for platform_name in build.TARGETS:
            with mock.patch.object(sys,"argv",["build.py","r4c","--platform",platform_name]),mock.patch.object(build,"workspace",return_value=self.root),mock.patch.object(build,"extract_build",return_value=(self.root,{})) as extract,mock.patch.object(build,"prepare_r4c",return_value={"PATH":"/gnu"}) as prepared,mock.patch.object(build,"adopt_probe") as check:
                self.assertEqual(build.main(),0)
                self.assertEqual(extract.call_args.args[0],platform_name)
                # 同じ成果物の diff_snapshot_contract を、子のモードの基準として渡す。S3D と同じ道具の準備の後の環境で流す。
                self.assertEqual(prepared.call_args.args[0],platform_name)
                self.assertEqual(check.call_args_list,[mock.call(self.root/"1/adopt_candidate_contract",self.root/"1/diff_snapshot_contract",{"PATH":"/gnu"},require_userns=platform_name.startswith("linux-")),mock.call(self.root/"2/adopt_candidate_contract",self.root/"2/diff_snapshot_contract",{"PATH":"/gnu"},require_userns=platform_name.startswith("linux-"))])
                check.side_effect=subprocess.CalledProcessError(1,"ADOPT")
                self.assertEqual(build.main(),1)
        with mock.patch.object(sys,"argv",["build.py","r4c"]),self.assertRaises(SystemExit):build.main()
        with mock.patch.object(sys,"argv",["build.py","r4c-universal","--platform","macos-arm64"]),mock.patch.object(build,"workspace",return_value=self.root),mock.patch.object(build,"extract_universal",return_value=(self.root,{})),mock.patch.object(build,"prepare_r4c",return_value={"PATH":"/gnu"}) as prepared,mock.patch.object(build,"adopt_probe") as check:
            self.assertEqual(build.main(),0)
            self.assertEqual(prepared.call_args.args[0],"macos-arm64")
            check.assert_called_once_with(self.root/"adopt_candidate_contract",self.root/"diff_snapshot_contract",{"PATH":"/gnu"})
            check.side_effect=subprocess.CalledProcessError(1,"ADOPT")
            self.assertEqual(build.main(),1)

    def test_workflow_has_required_r4c_jobs_after_build_and_combine(self):
        document=opened_workflow()
        for name,needs,timeout,artifact,command,platforms in (
                ("r4c",["build","mac-tools"],35,"native-build-${{ matrix.platform }}","python3 -B native/ci/build.py r4c --platform '${{ matrix.platform }}'",set(build.TARGETS)),
                ("r4c-universal",["combine","mac-tools"],60,"native-universal","python3 -B native/ci/build.py r4c-universal --platform '${{ matrix.platform }}'",{"macos-x86_64","macos-arm64"})):
            job=document["jobs"][name]
            self.assertEqual((job["needs"],job["timeout-minutes"]),(needs,timeout))
            self.assertEqual({row["platform"] for row in job["strategy"]["matrix"]["include"]},platforms)
            self.assertEqual(job["steps"][4]["with"]["name"],artifact)
            self.assertEqual(job["steps"][5],MAC_TOOLS_STEP)
            self.assertEqual(job["steps"][6]["run"],command)
            self.assertEqual(len(job["steps"]),7)
        self.assertEqual((document["jobs"]["build"]["timeout-minutes"],document["jobs"]["verify-universal"]["timeout-minutes"]),(20, 60))

    def test_checker_requires_the_r4c_timeout_and_python_order(self):
        document=opened_workflow()
        for name,limit in (("r4c",35),("r4c-universal",60)):
            for value in (None,30,limit-1,limit+1,95-limit):
                changed=json.loads(json.dumps(document))
                if value is None:changed["jobs"][name].pop("timeout-minutes")
                else:changed["jobs"][name]["timeout-minutes"]=value
                self.assertTrue(check_workflow.check_document(changed),(name,value))
            changed=json.loads(json.dumps(document))
            del changed["jobs"][name]["steps"][2]
            self.assertTrue(check_workflow.check_document(changed),name)

    def test_prepare_uses_the_s3d_tools_and_the_gnu_only_path(self):
        with mock.patch.object(build.s3d_ci,"prepare_tools") as tools,mock.patch.object(build.s3d_ci,"environment",return_value={"PATH":"/gnu"}) as environment,mock.patch.object(build,"run") as run:
            self.assertEqual(build.prepare_r4c("macos-arm64",self.root),{"PATH":"/gnu"})
        tools.assert_called_once_with("macos-arm64",self.root)
        environment.assert_called_once_with(self.root)
        run.assert_not_called()
        restrict=self.root/"restrict"
        restrict.write_text("1\n")
        with mock.patch.object(build,"R4G_USERNS_RESTRICT",restrict),mock.patch.object(build.s3d_ci,"prepare_tools"),mock.patch.object(build.s3d_ci,"environment",return_value={}),mock.patch.object(build,"run") as run:
            build.prepare_r4c("linux-x86_64",self.root)
            self.assertEqual(run.call_args.args[0],["sudo","sysctl","-w","kernel.apparmor_restrict_unprivileged_userns=0"])
            run.reset_mock()
            build.prepare_r4c("macos-x86_64",self.root)
            run.assert_not_called()

    def test_example_is_built_but_never_distributed(self):
        self.assertIn("adopt_candidate_contract",build.EXAMPLES)
        self.assertFalse(any("adopt" in path for path in make_dist.BINARY_PATHS))


class ImplementGuardTakeConnectionTests(TempCase):
    """S3I-B(#475)の take の比較の CI への接続。比較は別のジョブ implement-guard-take(build の後・4 機種)と
    implement-guard-take-universal(combine の後・Mac 2 機種)で流す。Linux では strace を必須にする。"""

    def setUp(self):
        super().setUp()
        self.document = opened_workflow()

    def call(self, function, name, calls, *, fail=None, archs="arm64 x86_64"):
        def run(args, *, env=None, capture=False, timeout=1800):
            args = list(args)
            calls.append(args)
            if fail is not None and fail(args):
                raise subprocess.CalledProcessError(1, args)
            if args[0] == "lipo":
                return archs
            return "" if capture else None
        received = self.root / "received"
        with mock.patch.object(build, "target_config", return_value=("test-target", None)), \
                mock.patch.object(build, "extract_build", return_value=(received, {})), \
                mock.patch.object(build, "extract_universal", return_value=(received, {})), \
                mock.patch.object(build, "run", side_effect=run):
            function(name, self.root / "downloads", self.root)
        return received

    @staticmethod
    def comparisons(calls):
        return [c for c in calls if c[:3] == [sys.executable, "-B", source_hash.ROOT / "native/ci/check_implement_guard_take.py"]]

    # take の比較器を標準ライブラリだけで読み込み(-S で site-packages を外す)、比較の群を差し替えた main を範囲ごとに
    # 1 回流して、run_self_tests を呼んだ回数と終了値を出す。
    MAIN_CALLS = """
import importlib.util, json, os, sys
from unittest import mock
script, root, fixture = sys.argv[1:]
spec = importlib.util.spec_from_file_location("take_comparator", script)
C = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = C
spec.loader.exec_module(C)
def one(_root, outcome):
    outcome.count += 1
out = {}
for scope in ("full", "mac", "signed"):
    os.makedirs(root, exist_ok=True)
    with mock.patch.object(C, "run_self_tests") as own, mock.patch.object(C, "check_sources"), \\
            mock.patch.object(C.A, "work_root", return_value=root), mock.patch.object(C.A, "Tools"), \\
            mock.patch.object(C.A, "find_bash4", return_value="/bin/bash"), \\
            mock.patch.object(C.A, "baseline", return_value={}), \\
            mock.patch.object(C, "collect_groups", return_value={}), \\
            mock.patch.object(C, "check_case_lists", return_value=[]), \\
            mock.patch.object(C, "load_launch_sites", return_value=[]), \\
            mock.patch.object(C, "run_launch_set", side_effect=one), \\
            mock.patch.object(C, "run_selftests", side_effect=one), \\
            mock.patch.object(C.UNWRITABLE, "run", side_effect=lambda _c, _root, outcome, _fixed: one(None, outcome)), \\
            mock.patch.object(C.MIDWAY, "run", side_effect=lambda _c, _root, outcome, _fixed: one(None, outcome)), \\
            mock.patch.object(C, "run_signed", side_effect=one), \\
            mock.patch.object(C.os, "geteuid", return_value=1000), \\
            mock.patch.object(C.sys, "version_info", (3, 10, 11)), mock.patch("builtins.print"):
        code = C.main(["--fixture", fixture, "--scope", scope])
    out[scope] = [own.call_count, code]
print(json.dumps(out))
"""

    def test_the_comparator_loads_without_packages_and_runs_its_self_tests_in_every_scope(self):
        fixture = self.root / "fixture"
        fixture.write_text("#!/bin/sh\nexit 0\n")
        fixture.chmod(0o755)
        env = {key: value for key, value in os.environ.items() if key != "S3IB_SIMULATE_NO_BASH4"}
        done = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", self.MAIN_CALLS,
                               str(source_hash.ROOT / "native/ci/check_implement_guard_take.py"),
                               str(self.root / "work"), str(fixture)],
                              capture_output=True, text=True, timeout=120, env=env)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), {scope: [1, 0] for scope in ("full", "mac", "signed")})

    def test_the_comparison_has_its_own_time_limit_inside_the_job_limit(self):
        self.assertEqual(build.IMPLEMENT_GUARD_TAKE_TIMEOUT, 3000)
        self.assertLess(build.IMPLEMENT_GUARD_TAKE_TIMEOUT / 60 + 5,
                        check_workflow.IMPLEMENT_GUARD_TAKE_TIMEOUTS["implement-guard-take"])
        for options in ({}, {"scope": "signed"}, {"require_strace": True}):
            with self.subTest(options=options), mock.patch.object(build, "run") as run:
                build.implement_guard_take_probe(self.root / "implement_guard_contract", **options)
                self.assertEqual(run.call_args.kwargs, {"timeout": build.IMPLEMENT_GUARD_TAKE_TIMEOUT})

    def test_compares_the_first_built_binary_and_requires_strace_on_linux(self):
        for name in build.TARGETS:
            calls = []
            with self.subTest(platform=name):
                received = self.call(build.implement_guard_take, name, calls)
                expected = [sys.executable, "-B", source_hash.ROOT / "native/ci/check_implement_guard_take.py",
                            "--fixture", received / "1" / "implement_guard_contract"]
                if name.startswith("linux-"):
                    expected.append("--require-strace")
                cmp_call = ["cmp", received / "1" / "implement_guard_contract", received / "2" / "implement_guard_contract"]
                self.assertEqual(calls, [cmp_call, expected])
        with self.assertRaises(subprocess.CalledProcessError):
            self.call(build.implement_guard_take, "linux-x86_64", [], fail=lambda args: "check_implement_guard_take.py" in str(args))

    def test_universal_checks_signature_and_cpus_then_runs_the_signed_scope(self):
        for name in build.IMPLEMENT_GUARD_TAKE_UNIVERSAL_PLATFORMS:
            calls = []
            with self.subTest(platform=name):
                received = self.call(build.implement_guard_take_universal, name, calls)
                fixture = received / "implement_guard_contract"
                self.assertEqual(self.comparisons(calls), [[sys.executable, "-B",
                                                            source_hash.ROOT / "native/ci/check_implement_guard_take.py",
                                                            "--fixture", fixture, "--scope", "signed"]])
                self.assertLess(calls.index(["codesign", "--verify", "--strict", "--verbose=2", fixture]),
                                calls.index(["lipo", "-archs", fixture]))
        for name in ("linux-x86_64", "linux-arm64"):
            with self.subTest(platform=name), self.assertRaises(ValueError):
                self.call(build.implement_guard_take_universal, name, [])
        with self.assertRaises(ValueError):
            self.call(build.implement_guard_take_universal, "macos-arm64", [], archs="arm64")

    def test_main_dispatches_the_two_commands(self):
        for command, called in (("implement-guard-take", "implement_guard_take"),
                                ("implement-guard-take-universal", "implement_guard_take_universal")):
            with self.subTest(command=command):
                with mock.patch.object(sys, "argv", ["build.py", command]), \
                        mock.patch.object(build, "workspace", return_value=self.root), \
                        mock.patch.object(build, called) as target, \
                        mock.patch("sys.stderr"), self.assertRaises(SystemExit) as stopped:
                    build.main()
                self.assertEqual(stopped.exception.code, 2)
                target.assert_not_called()
                with mock.patch.object(sys, "argv", ["build.py", command, "--platform", "macos-arm64"]), \
                        mock.patch.object(build, "workspace", return_value=self.root), \
                        mock.patch.object(build, called) as target:
                    self.assertEqual(build.main(), 0)
                    target.assert_called_once_with("macos-arm64", self.root / "downloads", self.root)

    def test_workflow_has_the_two_required_jobs(self):
        jobs = self.document["jobs"]
        self.assertEqual(check_workflow.check_document(self.document), [])
        self.assertEqual(check_workflow.check_native_required(self.document), [])
        self.assertEqual(check_workflow.IMPLEMENT_GUARD_TAKE_TIMEOUTS,
                         {"implement-guard-take": 60, "implement-guard-take-universal": 20})
        expected = {
            "implement-guard-take": ("build", set(build.TARGETS), "native-build-${{ matrix.platform }}"),
            "implement-guard-take-universal": ("combine", set(build.IMPLEMENT_GUARD_TAKE_UNIVERSAL_PLATFORMS),
                                               "native-universal"),
        }
        for name, (needs, platforms, artifact) in expected.items():
            with self.subTest(job=name):
                job = jobs[name]
                self.assertEqual(job["needs"], needs)
                self.assertEqual(job["timeout-minutes"], check_workflow.IMPLEMENT_GUARD_TAKE_TIMEOUTS[name])
                self.assertEqual({row["platform"] for row in job["strategy"]["matrix"]["include"]}, platforms)
                self.assertEqual(job["steps"][-1]["run"],
                                 f"python3 -B native/ci/build.py {name} --platform '${{{{ matrix.platform }}}}'")
                self.assertEqual(job["steps"][-2]["with"]["name"], artifact)
                self.assertEqual(job["steps"][2]["with"], {"python-version": "3.10.11"})
                self.assertIn(name, jobs["distribution"]["needs"])
        # 既存のジョブの上限は変えない。
        self.assertEqual(jobs["implement-guard"]["timeout-minutes"], 45)
        self.assertEqual(jobs["implement-guard-universal"]["timeout-minutes"], 20)
        self.assertEqual(jobs["build"]["timeout-minutes"], 20)

    def test_shape_is_checked(self):
        for name in ("implement-guard-take", "implement-guard-take-universal"):
            for label, change in (
                    ("step", lambda job: job.__setitem__("steps", [s for s in job["steps"]
                                                                   if "build.py implement-guard-take" not in s.get("run", "")])),
                    ("platform", lambda job: job["strategy"]["matrix"]["include"].pop()),
                    ("needs", lambda job: job.__setitem__("needs", "policy"))):
                with self.subTest(job=name, change=label):
                    changed = copy.deepcopy(self.document)
                    change(changed["jobs"][name])
                    self.assertTrue(check_workflow.check_native_required(changed))
            with self.subTest(job=name, change="timeout"):
                changed = copy.deepcopy(self.document)
                changed["jobs"][name]["timeout-minutes"] += 1
                self.assertTrue(check_workflow.check_document(changed))
        prefix = "python3 -B native/ci/build.py "
        self.assertEqual(check_workflow.native_build_command(prefix + "implement-guard-take --platform x"), "implement-guard-take")
        self.assertEqual(check_workflow.native_build_command(prefix + "implement-guard-take-universal"),
                         "implement-guard-take-universal")
        self.assertEqual(check_workflow.native_build_command(prefix + "implement-guard --platform x"), "implement-guard")
        for command in ("implement-guard-takex", "implement-guard-take-", "implement-guard-take-universalx"):
            self.assertIsNone(check_workflow.native_build_command(prefix + command))


class ImplementGuardCompareConnectionTests(TempCase):
    """S3I-C(#476)の config-check と compare の比較の CI への接続。比較は別のジョブ implement-guard-compare(build の後・4 機種)と
    implement-guard-compare-universal(combine の後・Mac 2 機種)で流す。Linux では strace を必須にする。"""

    def setUp(self):
        super().setUp()
        self.document = opened_workflow()

    def call(self, function, name, calls, *, fail=None, archs="arm64 x86_64"):
        def run(args, *, env=None, capture=False, timeout=1800):
            args = list(args)
            calls.append(args)
            if fail is not None and fail(args):
                raise subprocess.CalledProcessError(1, args)
            if args[0] == "lipo":
                return archs
            return "" if capture else None
        received = self.root / "received"
        with mock.patch.object(build, "target_config", return_value=("test-target", None)), \
                mock.patch.object(build, "extract_build", return_value=(received, {})), \
                mock.patch.object(build, "extract_universal", return_value=(received, {})), \
                mock.patch.object(build, "run", side_effect=run):
            function(name, self.root / "downloads", self.root)
        return received

    @staticmethod
    def comparisons(calls):
        return [c for c in calls if c[:3] == [sys.executable, "-B", source_hash.ROOT / "native/ci/check_implement_guard_compare.py"]]

    # 比較器を標準ライブラリだけで読み込み(-S で site-packages を外す)、比較の群を差し替えた main を範囲ごとに
    # 1 回流して、run_self_tests と固定した件数の照らしを呼んだ回数と、終了値を出す。
    MAIN_CALLS = """
import importlib.util, json, os, sys
from unittest import mock
script, root, fixture = sys.argv[1:]
spec = importlib.util.spec_from_file_location("compare_comparator", script)
C = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = C
spec.loader.exec_module(C)
def filled(count):
    def fake(_root, outcome, *_rest):
        outcome.cases = count
        outcome.reads = 1
    return fake
def every(_cases, _root, _jobs):
    outcome = C.Outcome()
    outcome.cases = outcome.reads = outcome.traced = 1
    return [(mock.Mock(group="群", label="件"), outcome)]
out = {}
for scope in ("full", "mac", "signed"):
    os.makedirs(root, exist_ok=True)
    own, fixed = mock.Mock(), mock.Mock()
    with mock.patch.multiple(
            C, run_self_tests=own, check_fixed_counts=fixed, run_all=every, fixed_json=mock.Mock(return_value={}),
            full_cases=mock.Mock(return_value=[]), group_reftable=mock.Mock(return_value=[]),
            git_version=mock.Mock(return_value=(2, 43)), run_mac_fixed=filled(C.FIXED_COUNT), run_mac=filled(C.SELF_COUNT),
            run_system_git=filled(C.SYSTEM_COUNT_NEW), run_old_git=filled(C.SYSTEM_COUNT_OLD), run_old_git_legacy=filled(1),
            run_closed_fds=filled(2 * len(C.CLOSED_SETS) * len(C.CLOSED_SCENARIOS)),
            run_selftests=filled(len(C.SELFTEST_IDS)), run_signed=filled(C.SIGNED_COUNT)), \\
            mock.patch.multiple(C.A, work_root=mock.Mock(return_value=root), Tools=mock.DEFAULT,
                                find_bash4=mock.Mock(return_value="/bin/bash"), baseline=mock.Mock(return_value={})), \\
            mock.patch.object(C.T, "check_sources"), mock.patch.object(C.os, "geteuid", return_value=1000), \\
            mock.patch.object(C.sys, "version_info", (3, 10, 11)), mock.patch("builtins.print"):
        code = C.main(["--fixture", fixture, "--scope", scope])
    out[scope] = [own.call_count, fixed.call_count, code]
print(json.dumps(out))
"""

    def test_the_comparator_loads_without_packages_and_runs_its_self_tests_in_every_scope(self):
        fixture = self.root / "fixture"
        fixture.write_text("#!/bin/sh\nexit 0\n")
        fixture.chmod(0o755)
        env = {key: value for key, value in os.environ.items() if key != "S3IB_SIMULATE_NO_BASH4"}
        done = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", self.MAIN_CALLS,
                               str(source_hash.ROOT / "native/ci/check_implement_guard_compare.py"),
                               str(self.root / "work"), str(fixture)],
                              capture_output=True, text=True, timeout=120, env=env)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), {"full": [1, 1, 0], "mac": [1, 0, 0], "signed": [1, 0, 0]})

    def test_the_comparison_has_its_own_time_limit_inside_the_job_limit(self):
        self.assertEqual((build.IMPLEMENT_GUARD_COMPARE_TIMEOUT, build.IMPLEMENT_GUARD_COMPARE_UNIVERSAL_TIMEOUT), (3000, 900))
        limits = check_workflow.IMPLEMENT_GUARD_COMPARE_TIMEOUTS
        self.assertLess(build.IMPLEMENT_GUARD_COMPARE_TIMEOUT / 60 + 5, limits["implement-guard-compare"])
        self.assertLessEqual(build.IMPLEMENT_GUARD_COMPARE_UNIVERSAL_TIMEOUT / 60 + 5, limits["implement-guard-compare-universal"])
        for options, seconds in (({"scope": "full", "require_strace": True}, 3000), ({"scope": "mac"}, 3000), ({"scope": "signed"}, 900)):
            with self.subTest(options=options), mock.patch.object(build, "run") as run:
                build.implement_guard_compare_probe(self.root / "implement_guard_contract", **options)
                self.assertEqual(run.call_args.kwargs, {"timeout": seconds})

    def test_compares_the_first_built_binary_and_requires_strace_on_linux(self):
        for name in build.TARGETS:
            calls = []
            with self.subTest(platform=name):
                received = self.call(build.implement_guard_compare, name, calls)
                expected = [sys.executable, "-B", source_hash.ROOT / "native/ci/check_implement_guard_compare.py",
                            "--fixture", received / "1" / "implement_guard_contract",
                            "--scope", "full" if name.startswith("linux-") else "mac"]
                if name.startswith("linux-"):
                    expected.append("--require-strace")
                cmp_call = ["cmp", received / "1" / "implement_guard_contract", received / "2" / "implement_guard_contract"]
                self.assertEqual(calls, [cmp_call, expected])
        with self.assertRaises(subprocess.CalledProcessError):
            self.call(build.implement_guard_compare, "linux-x86_64", [], fail=lambda args: "check_implement_guard_compare.py" in str(args))

    def test_universal_checks_signature_and_cpus_then_runs_the_signed_scope(self):
        for name in build.IMPLEMENT_GUARD_COMPARE_UNIVERSAL_PLATFORMS:
            calls = []
            with self.subTest(platform=name):
                received = self.call(build.implement_guard_compare_universal, name, calls)
                fixture = received / "implement_guard_contract"
                self.assertEqual(self.comparisons(calls), [[sys.executable, "-B",
                                                            source_hash.ROOT / "native/ci/check_implement_guard_compare.py",
                                                            "--fixture", fixture, "--scope", "signed"]])
                self.assertLess(calls.index(["codesign", "--verify", "--strict", "--verbose=2", fixture]),
                                calls.index(["lipo", "-archs", fixture]))
        for name in ("linux-x86_64", "linux-arm64"):
            with self.subTest(platform=name), self.assertRaises(ValueError):
                self.call(build.implement_guard_compare_universal, name, [])
        with self.assertRaises(ValueError):
            self.call(build.implement_guard_compare_universal, "macos-arm64", [], archs="arm64")

    def test_main_dispatches_the_two_commands(self):
        for command, called in (("implement-guard-compare", "implement_guard_compare"),
                                ("implement-guard-compare-universal", "implement_guard_compare_universal")):
            with self.subTest(command=command):
                with mock.patch.object(sys, "argv", ["build.py", command]), \
                        mock.patch.object(build, "workspace", return_value=self.root), \
                        mock.patch.object(build, called) as target, \
                        mock.patch("sys.stderr"), self.assertRaises(SystemExit) as stopped:
                    build.main()
                self.assertEqual(stopped.exception.code, 2)
                target.assert_not_called()
                with mock.patch.object(sys, "argv", ["build.py", command, "--platform", "macos-arm64"]), \
                        mock.patch.object(build, "workspace", return_value=self.root), \
                        mock.patch.object(build, called) as target:
                    self.assertEqual(build.main(), 0)
                    target.assert_called_once_with("macos-arm64", self.root / "downloads", self.root)

    def test_workflow_has_the_two_required_jobs(self):
        jobs = self.document["jobs"]
        self.assertEqual(check_workflow.check_document(self.document), [])
        self.assertEqual(check_workflow.check_native_required(self.document), [])
        self.assertEqual(check_workflow.IMPLEMENT_GUARD_COMPARE_TIMEOUTS,
                         {"implement-guard-compare": 60, "implement-guard-compare-universal": 20})
        expected = {
            "implement-guard-compare": ("build", set(build.TARGETS), "native-build-${{ matrix.platform }}"),
            "implement-guard-compare-universal": ("combine", set(build.IMPLEMENT_GUARD_COMPARE_UNIVERSAL_PLATFORMS),
                                               "native-universal"),
        }
        for name, (needs, platforms, artifact) in expected.items():
            with self.subTest(job=name):
                job = jobs[name]
                self.assertEqual(job["needs"], needs)
                self.assertEqual(job["timeout-minutes"], check_workflow.IMPLEMENT_GUARD_COMPARE_TIMEOUTS[name])
                self.assertEqual({row["platform"] for row in job["strategy"]["matrix"]["include"]}, platforms)
                self.assertEqual(job["steps"][-1]["run"],
                                 f"python3 -B native/ci/build.py {name} --platform '${{{{ matrix.platform }}}}'")
                self.assertEqual(job["steps"][-2]["with"]["name"], artifact)
                self.assertEqual(job["steps"][2]["with"], {"python-version": "3.10.11"})
                self.assertIn(name, jobs["distribution"]["needs"])
        # 既存のジョブの上限は変えない。
        self.assertEqual(jobs["implement-guard"]["timeout-minutes"], 45)
        self.assertEqual(jobs["implement-guard-universal"]["timeout-minutes"], 20)
        self.assertEqual(jobs["build"]["timeout-minutes"], 20)

    def test_shape_is_checked(self):
        for name in ("implement-guard-compare", "implement-guard-compare-universal"):
            for label, change in (
                    ("step", lambda job: job.__setitem__("steps", [s for s in job["steps"]
                                                                   if "build.py implement-guard-compare" not in s.get("run", "")])),
                    ("platform", lambda job: job["strategy"]["matrix"]["include"].pop()),
                    ("needs", lambda job: job.__setitem__("needs", "policy"))):
                with self.subTest(job=name, change=label):
                    changed = copy.deepcopy(self.document)
                    change(changed["jobs"][name])
                    self.assertTrue(check_workflow.check_native_required(changed))
            with self.subTest(job=name, change="timeout"):
                changed = copy.deepcopy(self.document)
                changed["jobs"][name]["timeout-minutes"] += 1
                self.assertTrue(check_workflow.check_document(changed))
        prefix = "python3 -B native/ci/build.py "
        self.assertEqual(check_workflow.native_build_command(prefix + "implement-guard-compare --platform x"), "implement-guard-compare")
        self.assertEqual(check_workflow.native_build_command(prefix + "implement-guard-compare-universal"),
                         "implement-guard-compare-universal")
        self.assertEqual(check_workflow.native_build_command(prefix + "implement-guard --platform x"), "implement-guard")
        for command in ("implement-guard-comparex", "implement-guard-compare-", "implement-guard-compare-universalx"):
            self.assertIsNone(check_workflow.native_build_command(prefix + command))


class S2EConnectionTests(TempCase):
    """S2E(#470)の検査入口 s2e_contract の CI への接続。比較は別のジョブ s2e・s2e-universal で流す
    (2026-11-12 12:59 の決定)。build に足したのは、example のビルドと単体検査だけ。"""

    def test_quality_runs_the_example_unit_tests_and_failure_is_fatal(self):
        test = ["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "s2e_contract"]
        with mock.patch.object(build, "build_environment", return_value={}), mock.patch.object(build, "run", side_effect=lambda args, *, env=None, capture=False: "" if capture else None) as run:
            build.quality("linux-x86_64", self.root)
        self.assertIn(test, [call.args[0] for call in run.call_args_list])

        def failing(args, *, env=None, capture=False):
            if list(args) == test:
                raise subprocess.CalledProcessError(101, args)
            return "" if capture else None
        with mock.patch.object(build, "build_environment", return_value={}), mock.patch.object(build, "run", side_effect=failing), self.assertRaises(subprocess.CalledProcessError):
            build.quality("linux-x86_64", self.root)

    def test_probe_command_drops_the_mac_simulation_and_failure_is_fatal(self):
        fixture = self.root / "s2e_contract"
        with mock.patch.dict(os.environ, {"S2E_SIMULATE_MAC": "1", "KEEP": "x"}), mock.patch.object(build, "run") as run:
            build.s2e_probe(fixture)
        self.assertEqual(run.call_args.args[0], [sys.executable, "-B", source_hash.ROOT / "native/ci/check_s2e.py", "--fixture", fixture])
        self.assertNotIn("S2E_SIMULATE_MAC", run.call_args.kwargs["env"])
        self.assertEqual(run.call_args.kwargs["env"]["KEEP"], "x")
        self.assertEqual(run.call_args.kwargs["timeout"], build.S2E_TIMEOUT)
        self.assertNotIn("--no-selftest", run.call_args.args[0])
        with mock.patch.object(build, "run") as run:
            build.s2e_probe(fixture, selftest=False)
        self.assertEqual(run.call_args.args[0], [sys.executable, "-B", source_hash.ROOT / "native/ci/check_s2e.py", "--fixture", fixture, "--no-selftest"])
        with mock.patch.object(build, "run", side_effect=subprocess.CalledProcessError(1, "comparison")):
            with self.assertRaises(subprocess.CalledProcessError):
                build.s2e_probe(fixture)

    def test_job_timeouts_leave_room_for_the_inner_timeout_times_runs_plus_preparation(self):
        # 内側の上限 × 比較の回数 + 準備(5 分)< ジョブの上限(内側の上限が先に効く。S3D と同じ形)。
        inner = build.S2E_TIMEOUT / 60
        self.assertEqual(build.S2E_TIMEOUT, 3000)
        self.assertLess(inner * 2 + 5, check_workflow.S2E_TIMEOUTS["s2e"])
        self.assertLess(inner * 1 + 5, check_workflow.S2E_TIMEOUTS["s2e-universal"])

    def test_checker_reads_no_selftest_and_prints_that_it_was_skipped(self):
        source = (source_hash.ROOT / "native/ci/check_s2e.py").read_text(encoding="utf-8")
        self.assertIn("'--no-selftest'", source)
        self.assertIn("比較器自身の検査は省いた", source)

    def test_s2e_compares_each_of_the_two_built_binaries_on_all_four_platforms(self):
        for name in build.TARGETS:
            with mock.patch.object(build, "target_config") as config, \
                    mock.patch.object(build, "extract_build", return_value=(self.root, {})) as extract, \
                    mock.patch.object(build, "s2e_probe") as probe:
                build.s2e(name, self.root, self.root)
            config.assert_called_once_with(name)
            self.assertEqual(extract.call_args.args[0], name)
            # 比較器自身の検査は 1 回目だけ流し、2 回目は省く。
            self.assertEqual(probe.call_args_list, [mock.call(self.root / "1" / "s2e_contract", selftest=True), mock.call(self.root / "2" / "s2e_contract", selftest=False)])
        with mock.patch.object(build, "target_config"), mock.patch.object(build, "extract_build", return_value=(self.root, {})), \
                mock.patch.object(build, "s2e_probe", side_effect=subprocess.CalledProcessError(1, "S2E")) as probe:
            with self.assertRaises(subprocess.CalledProcessError):
                build.s2e("linux-x86_64", self.root, self.root)
            self.assertEqual(probe.call_count, 2)  # 1 回目が落ちても、2 回目を流す

    def test_s2e_universal_checks_signature_and_cpus_then_compares_on_both_macs(self):
        fixture = self.root / "s2e_contract"
        for name in ("macos-x86_64", "macos-arm64"):
            commands = []

            def run(args, *, env=None, capture=False, timeout=1800):
                commands.append(list(args))
                return "arm64 x86_64" if capture else None
            with mock.patch.object(build, "target_config"), mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                    mock.patch.object(build, "run", side_effect=run), mock.patch.object(build, "s2e_probe") as probe:
                build.s2e_universal(name, self.root, self.root)
            self.assertEqual(commands, [["codesign", "--verify", "--strict", "--verbose=2", fixture], ["lipo", "-archs", fixture]])
            probe.assert_called_once_with(fixture)
        for archs in ("arm64", "x86_64", ""):
            with mock.patch.object(build, "target_config"), mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                    mock.patch.object(build, "run", side_effect=lambda args, *, env=None, capture=False, timeout=1800: archs if capture else None), \
                    mock.patch.object(build, "s2e_probe") as probe, self.assertRaises(ValueError):
                build.s2e_universal("macos-arm64", self.root, self.root)
            probe.assert_not_called()
        for name in ("linux-x86_64", "linux-arm64"):
            with mock.patch.object(build, "extract_universal") as extracted, self.assertRaises(ValueError):
                build.s2e_universal(name, self.root, self.root)
            extracted.assert_not_called()

    def test_main_dispatches_and_requires_a_platform(self):
        for command, function in (("s2e", "s2e"), ("s2e-universal", "s2e_universal")):
            with mock.patch.object(sys, "argv", ["build.py", command, "--platform", "macos-arm64"]), mock.patch.object(build, "workspace", return_value=self.root), \
                    mock.patch.object(build, function) as called:
                self.assertEqual(build.main(), 0)
                called.assert_called_once_with("macos-arm64", self.root / "downloads", self.root)
            with mock.patch.object(sys, "argv", ["build.py", command]), self.assertRaises(SystemExit):
                build.main()
            with mock.patch.object(sys, "argv", ["build.py", command, "--platform", "macos-arm64"]), mock.patch.object(build, "workspace", return_value=self.root), \
                    mock.patch.object(build, function, side_effect=subprocess.CalledProcessError(1, "S2E")):
                self.assertEqual(build.main(), 1)

    def test_build_and_verify_universal_do_not_run_the_s2e_comparison(self):
        for command in ("build", "reproduce"):
            with mock.patch.object(sys, "argv", ["build.py", command, "--platform", "linux-x86_64"]), mock.patch.object(build, "workspace", return_value=self.root), \
                    mock.patch.object(build, "quality"), mock.patch.object(build, "reproduce", return_value=self.root), mock.patch.object(build, "pack_tar") as pack, \
                    mock.patch.object(build, "probe"), mock.patch.object(build, "r4b_probe"), mock.patch.object(build, "r4r_probe"), mock.patch.object(build, "loop_state_probe"), \
                    mock.patch.object(build, "s2e_probe") as check:
                self.assertEqual(build.main(), 0)
                check.assert_not_called()
                # 比較のジョブが受け取るので、tar には 2 回分の s2e_contract を入れる。
                self.assertIn("1/s2e_contract", pack.call_args.args[2])
                self.assertIn("2/s2e_contract", pack.call_args.args[2])
        with mock.patch.object(build, "extract_universal", return_value=(self.root, {})), mock.patch.object(build, "run", return_value="arm64 x86_64"), \
                mock.patch.object(build, "probe"), mock.patch.object(build, "r4b_probe"), mock.patch.object(build, "r4r_probe"), mock.patch.object(build, "s2e_probe") as check:
            build.verify_universal(self.root, self.root)
            check.assert_not_called()

    def test_workflow_runs_s2e_in_two_separate_required_jobs(self):
        document = opened_workflow()
        jobs = document["jobs"]
        self.assertEqual(check_workflow.check_document(document), [])
        self.assertEqual(check_workflow.check_native_required(document), [])
        for name in ("s2e", "s2e-universal"):
            self.assertIn(name, check_workflow.REQUIRED_NATIVE_JOBS)
        # build と verify-universal の上限は変えない(比較を入れないので)。
        self.assertEqual((jobs["build"]["timeout-minutes"], jobs["verify-universal"]["timeout-minutes"]), (20, 60))
        self.assertEqual(check_workflow.S2E_TIMEOUTS, {"s2e": 120, "s2e-universal": 60})
        expected = {
            "s2e": ("build", jobs["build"]["strategy"], "native-build-${{ matrix.platform }}",
                    "python3 -B native/ci/build.py s2e --platform '${{ matrix.platform }}'"),
            "s2e-universal": ("combine", jobs["verify-universal"]["strategy"], "native-universal",
                              "python3 -B native/ci/build.py s2e-universal --platform '${{ matrix.platform }}'"),
        }
        for job, (needs, strategy, artifact, command) in expected.items():
            with self.subTest(job=job):
                steps = jobs[job]["steps"]
                self.assertEqual(jobs[job]["needs"], needs)
                self.assertEqual(jobs[job]["strategy"], strategy)
                self.assertEqual(jobs[job]["runs-on"], "${{ matrix.runner }}")
                self.assertEqual(jobs[job]["timeout-minutes"], check_workflow.S2E_TIMEOUTS[job])
                self.assertEqual(steps[:3], jobs["build"]["steps"][:3])
                self.assertEqual(steps[2]["with"]["python-version"], "3.10.11")
                self.assertEqual(steps[3]["run"], "python3 -B native/ci/build.py prepare --platform '${{ matrix.platform }}'")
                self.assertEqual(steps[4]["with"], {"name": artifact, "path": "${{ runner.temp }}/native-ci/downloads", "merge-multiple": True})
                self.assertEqual(steps[-1]["run"], command)
                self.assertEqual(len(steps), 6)
        self.assertEqual(len(jobs["s2e"]["strategy"]["matrix"]["include"]), 4)
        self.assertEqual({row["platform"] for row in jobs["s2e-universal"]["strategy"]["matrix"]["include"]}, set(build.S2E_UNIVERSAL_PLATFORMS))

    def test_checker_rejects_wrong_timeouts_missing_python_missing_jobs_and_wrong_platforms(self):
        document = opened_workflow()
        for name in ("s2e", "s2e-universal"):
            for value in (None, check_workflow.S2E_TIMEOUTS[name] - 1, check_workflow.S2E_TIMEOUTS[name] + 1):
                with self.subTest(name=name, timeout=value):
                    changed = copy.deepcopy(document)
                    if value is None:
                        changed["jobs"][name].pop("timeout-minutes")
                    else:
                        changed["jobs"][name]["timeout-minutes"] = value
                    self.assertTrue(check_workflow.check_document(changed))
            with self.subTest(name=name, case="python"):
                changed = copy.deepcopy(document)
                del changed["jobs"][name]["steps"][2]
                self.assertTrue(check_workflow.check_document(changed))
            with self.subTest(name=name, case="removed"):
                changed = copy.deepcopy(document)
                del changed["jobs"][name]
                self.assertTrue(check_workflow.check_native_required(changed))
            with self.subTest(name=name, case="step"):
                changed = copy.deepcopy(document)
                changed["jobs"][name]["steps"] = [s for s in changed["jobs"][name]["steps"] if "build.py s2e" not in s.get("run", "")]
                self.assertTrue(check_workflow.check_native_required(changed))
            with self.subTest(name=name, case="platform"):
                changed = copy.deepcopy(document)
                changed["jobs"][name]["strategy"]["matrix"]["include"][-1] = {"platform": "linux-x86_64", "runner": "ubuntu-24.04"}
                self.assertTrue(check_workflow.check_native_required(changed))
            with self.subTest(name=name, case="option-first"):
                changed = copy.deepcopy(document)
                changed["jobs"][name]["steps"][-1]["run"] = "python3 -B native/ci/build.py --platform '${{ matrix.platform }}' " + name
                self.assertTrue(check_workflow.check_document(changed))
        self.assertEqual({(name, needs) for name, _, _, needs in check_workflow.S2E_JOBS}, {("s2e", "build"), ("s2e-universal", "combine")})

    def test_example_is_built_but_never_distributed(self):
        self.assertIn("s2e_contract", build.EXAMPLES)
        self.assertIn("s2e_contract", build.CI_BINARIES)
        self.assertFalse(any("s2e" in path for path in make_dist.BINARY_PATHS))



class R4HConnectionTests(TempCase):
    """R4H-1(#550)・R4H-2(#548)・R4H-3(#549)の検査入口 r4h_contract の CI への接続。比較は別のジョブ r4h・r4h-universal で流す
    (2026-11-12 12:59 の決定)。build に足したのは、example のビルドと単体検査だけ。比較は #516 の形で 1 回目のビルドだけ。"""

    UNIT = ["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "r4h_contract", "--", "--skip", "environment_guard::"]

    def test_quality_runs_the_example_unit_tests_without_the_s2e_copy_and_failure_is_fatal(self):
        with mock.patch.object(build, "build_environment", return_value={}), mock.patch.object(build, "run", side_effect=lambda args, *, env=None, capture=False: "" if capture else None) as run:
            build.quality("linux-x86_64", self.root)
        commands = [call.args[0] for call in run.call_args_list]
        self.assertIn(self.UNIT, commands)
        # S2E の写しの検査は S2E の example に残す(r4h_contract では流さない)。
        self.assertNotIn(self.UNIT[:-3], commands)

        def failing(args, *, env=None, capture=False):
            if list(args) == self.UNIT:
                raise subprocess.CalledProcessError(101, args)
            return "" if capture else None
        with mock.patch.object(build, "build_environment", return_value={}), mock.patch.object(build, "run", side_effect=failing), self.assertRaises(subprocess.CalledProcessError):
            build.quality("linux-x86_64", self.root)

    def test_probe_requires_the_namespace_on_linux_only_and_failure_is_fatal(self):
        fixture = self.root / "r4h_contract"
        for system, extra in (("Linux", ["--require-userns"]), ("Darwin", [])):
            with self.subTest(system=system), mock.patch.object(build.platform, "system", return_value=system), mock.patch.object(build, "run") as run:
                build.r4h_probe(fixture)
            self.assertEqual(run.call_args.args[0], [sys.executable, "-B", source_hash.ROOT / "native/ci/check_r4h.py", "--fixture", fixture, *extra])
            self.assertEqual(run.call_args.kwargs["timeout"], build.R4H_TIMEOUT)
            # 比較器自身の検査は省かない(1 回の比較に含める)。
            self.assertNotIn("--no-selftest", run.call_args.args[0])
        with mock.patch.object(build, "run", side_effect=subprocess.CalledProcessError(1, "comparison")):
            with self.assertRaises(subprocess.CalledProcessError):
                build.r4h_probe(fixture)

    def test_probe_runs_r4h2_then_r4h3_then_r4h1_with_their_self_checks(self):
        # R4H-2(#548)→ R4H-3(#549)→ R4H-1 の順。比較器自身の検査・組・固定の件数を省く引数は渡さない。
        fixture = self.root / "r4h_contract"
        first, second = ([sys.executable, "-B", source_hash.ROOT / f"native/ci/{name}", "--fixture", fixture] for name in ("check_r4h2.py", "check_r4h3.py"))
        for system in ("Linux", "Darwin"):
            with self.subTest(system=system), mock.patch.object(build.platform, "system", return_value=system), mock.patch.object(build, "run") as run:
                build.r4h_probe(fixture)
            self.assertEqual(len(run.call_args_list), 3)
            self.assertEqual(run.call_args_list[0], mock.call(first, timeout=build.R4H2_TIMEOUT))
            self.assertEqual(run.call_args_list[1], mock.call(second, timeout=build.R4H3_TIMEOUT))
            self.assertEqual(run.call_args_list[2].args[0][2], source_hash.ROOT / "native/ci/check_r4h.py")

    def test_any_comparison_failure_is_fatal(self):
        fixture = self.root / "r4h_contract"
        order = ["check_r4h2.py", "check_r4h3.py", "check_r4h.py"]
        for failing in order:
            for error in (subprocess.CalledProcessError(1, failing), subprocess.TimeoutExpired(failing, 1)):
                started = []

                def run(args, **kwargs):
                    started.append(Path(args[2]).name)
                    if started[-1] == failing:
                        raise error
                with self.subTest(failing=failing, error=error), mock.patch.object(build, "run", side_effect=run), self.assertRaises(type(error)):
                    build.r4h_probe(fixture)
                self.assertEqual(started, order)  # 1 つが落ちても、残りを流す

    def test_r4h2_comparator_keeps_its_deadline_self_checks_and_ending(self):
        source = (source_hash.ROOT / "native/ci/check_r4h2.py").read_text(encoding="utf-8")
        self.assertEqual(build.R4H2_TIMEOUT, 4 * 60)
        self.assertIn("INNER_TIMEOUT = 220\n", source)
        self.assertLess(220, build.R4H2_TIMEOUT)
        self.assertIn("'R4H-2: 合格' if fixed", source)
        # 比較器に、自身の検査を省く引数は無い。
        self.assertNotIn("selftest", source)
        self.assertIn("else steps.run('自己検査', run_self_checks, (0, 0))", source)

    def test_r4h3_comparator_keeps_its_deadline_self_checks_and_ending(self):
        source = (source_hash.ROOT / "native/ci/check_r4h3.py").read_text(encoding="utf-8")
        self.assertEqual(build.R4H3_TIMEOUT, 10 * 60)
        self.assertIn("INNER_TIMEOUT = 570\n", source)
        self.assertLess(570, build.R4H3_TIMEOUT)
        self.assertIn("print('R4H-3: 合格')", source)
        # 手元だけの引数と、Mac の経路の模擬は、合格にならない(終了 3)。CI の入口は、どちらも渡さない。
        self.assertIn("SIMULATE = 'R4H3_SIMULATE_MAC'", source)
        entry = (source_hash.ROOT / "native/ci/build.py").read_text(encoding="utf-8")
        workflow = (source_hash.ROOT / ".github/workflows/native.yml").read_text(encoding="utf-8")
        for name in ("R4H3_SIMULATE_MAC", "--only"):
            self.assertNotIn(name, entry)
            self.assertNotIn(name, workflow)

    def test_job_timeouts_leave_room_for_one_comparison_plus_preparation(self):
        # 内側の上限の和(R4H-2・R4H-3・R4H-1 を 1 回ずつ。#516)+ 準備(5 分)< ジョブの上限。R4H-1 の比較器の内側の上限も同じ 25 分。
        inner = (build.R4H_TIMEOUT + build.R4H2_TIMEOUT + build.R4H3_TIMEOUT) / 60
        self.assertEqual(build.R4H_TIMEOUT, 25 * 60)
        self.assertEqual(check_workflow.R4H_TIMEOUTS, {"r4h": 50, "r4h-universal": 50})
        for job in ("r4h", "r4h-universal"):
            self.assertLess(inner * 1 + 5, check_workflow.R4H_TIMEOUTS[job])
        source = (source_hash.ROOT / "native/ci/check_r4h.py").read_text(encoding="utf-8")
        self.assertIn("INNER_TIMEOUT = 25 * 60", source)
        self.assertIn("R4H-1: 合格", source)

    def test_prepare_allows_the_namespace_and_the_locale_on_linux_only(self):
        restrict = self.write("restrict", b"1\n")
        for available in (True, False):
            with self.subTest(available=available), mock.patch.object(build, "target_config") as config, \
                    mock.patch.object(build, "R4G_USERNS_RESTRICT", restrict), \
                    mock.patch.object(build, "r4h_locale_available", return_value=available), mock.patch.object(build, "run") as run:
                build.r4h_prepare("linux-x86_64")
            config.assert_called_once_with("linux-x86_64")
            expected = [["sudo", "sysctl", "-w", "kernel.apparmor_restrict_unprivileged_userns=0"]]
            if not available:
                expected.append(["sudo", "locale-gen", build.R4H_LOCALE])
            self.assertEqual([call.args[0] for call in run.call_args_list], expected)
        allowed = self.write("allowed", b"0\n")
        with mock.patch.object(build, "target_config"), mock.patch.object(build, "R4G_USERNS_RESTRICT", allowed), \
                mock.patch.object(build, "r4h_locale_available", return_value=True), mock.patch.object(build, "run") as run:
            build.r4h_prepare("linux-arm64")
        run.assert_not_called()
        for name in ("macos-x86_64", "macos-arm64"):
            with mock.patch.object(build, "target_config") as config, mock.patch.object(build, "r4h_locale_available") as locale, \
                    mock.patch.object(build, "run") as run:
                build.r4h_prepare(name)
            config.assert_called_once_with(name)
            locale.assert_not_called()
            run.assert_not_called()

    def test_build_job_checks_same_builds_and_compares_only_the_first(self):
        folder = self.root / "folder"
        for name in build.TARGETS:
            with self.subTest(platform=name), mock.patch.object(build, "r4h_prepare") as prepare, \
                    mock.patch.object(build, "extract_build", return_value=(folder, {})) as extract, \
                    mock.patch.object(build, "run") as called, mock.patch.object(build, "r4h_probe") as probe:
                build.r4h(name, self.root, self.root)
            prepare.assert_called_once_with(name)
            self.assertEqual(extract.call_args.args[0], name)
            # 比較の前に 2 本が同じことを cmp で 1 回だけ確かめ(#516)、比較は 1 回目だけ。
            called.assert_called_once_with(["cmp", folder / "1" / "r4h_contract", folder / "2" / "r4h_contract"])
            self.assertEqual(probe.call_args_list, [mock.call(folder / "1" / "r4h_contract")])
            # 2 本が違えば、比較せずに止まる。
            with mock.patch.object(build, "r4h_prepare"), mock.patch.object(build, "extract_build", return_value=(folder, {})), \
                    mock.patch.object(build, "run", side_effect=subprocess.CalledProcessError(1, "cmp")), mock.patch.object(build, "r4h_probe") as probe:
                with self.assertRaises(subprocess.CalledProcessError):
                    build.r4h(name, self.root, self.root)
            probe.assert_not_called()

    def test_universal_checks_signature_and_cpus_then_compares_on_both_macs(self):
        fixture = self.root / "r4h_contract"
        for name in ("macos-x86_64", "macos-arm64"):
            commands = []

            def run(args, *, env=None, capture=False, timeout=1800):
                commands.append(list(args))
                return "arm64 x86_64" if capture else None
            with mock.patch.object(build, "r4h_prepare") as prepare, mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                    mock.patch.object(build, "run", side_effect=run), mock.patch.object(build, "r4h_probe") as probe:
                build.r4h_universal(name, self.root, self.root)
            prepare.assert_called_once_with(name)
            self.assertEqual(commands, [["codesign", "--verify", "--strict", "--verbose=2", fixture], ["lipo", "-archs", fixture]])
            probe.assert_called_once_with(fixture)
        for archs in ("arm64", "x86_64", ""):
            with mock.patch.object(build, "r4h_prepare"), mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                    mock.patch.object(build, "run", side_effect=lambda args, *, env=None, capture=False, timeout=1800: archs if capture else None), \
                    mock.patch.object(build, "r4h_probe") as probe, self.assertRaises(ValueError):
                build.r4h_universal("macos-arm64", self.root, self.root)
            probe.assert_not_called()
        for name in ("linux-x86_64", "linux-arm64"):
            with mock.patch.object(build, "extract_universal") as extracted, mock.patch.object(build, "r4h_prepare") as prepare, \
                    self.assertRaises(ValueError):
                build.r4h_universal(name, self.root, self.root)
            extracted.assert_not_called()
            prepare.assert_not_called()

    def test_main_dispatches_and_requires_a_platform(self):
        for command, function in (("r4h", "r4h"), ("r4h-universal", "r4h_universal")):
            with mock.patch.object(sys, "argv", ["build.py", command, "--platform", "macos-arm64"]), mock.patch.object(build, "workspace", return_value=self.root), \
                    mock.patch.object(build, function) as called:
                self.assertEqual(build.main(), 0)
                called.assert_called_once_with("macos-arm64", self.root / "downloads", self.root)
            with mock.patch.object(sys, "argv", ["build.py", command]), self.assertRaises(SystemExit):
                build.main()
            with mock.patch.object(sys, "argv", ["build.py", command, "--platform", "macos-arm64"]), mock.patch.object(build, "workspace", return_value=self.root), \
                    mock.patch.object(build, function, side_effect=subprocess.CalledProcessError(1, "R4H")):
                self.assertEqual(build.main(), 1)

    def test_build_and_verify_universal_do_not_run_the_r4h_comparison(self):
        for command in ("build", "reproduce"):
            with mock.patch.object(sys, "argv", ["build.py", command, "--platform", "linux-x86_64"]), mock.patch.object(build, "workspace", return_value=self.root), \
                    mock.patch.object(build, "quality"), mock.patch.object(build, "reproduce", return_value=self.root), mock.patch.object(build, "pack_tar") as pack, \
                    mock.patch.object(build, "probe"), mock.patch.object(build, "r4b_probe"), mock.patch.object(build, "r4r_probe"), mock.patch.object(build, "loop_state_probe"), \
                    mock.patch.object(build, "r4h_probe") as check:
                self.assertEqual(build.main(), 0)
                check.assert_not_called()
                # 比較のジョブが cmp で比べるので、tar には 2 回分の r4h_contract を入れる。
                self.assertIn("1/r4h_contract", pack.call_args.args[2])
                self.assertIn("2/r4h_contract", pack.call_args.args[2])
        with mock.patch.object(build, "extract_universal", return_value=(self.root, {})), mock.patch.object(build, "run", return_value="arm64 x86_64"), \
                mock.patch.object(build, "probe"), mock.patch.object(build, "r4b_probe"), mock.patch.object(build, "r4r_probe"), mock.patch.object(build, "r4h_probe") as check:
            build.verify_universal(self.root, self.root)
            check.assert_not_called()

    def test_workflow_runs_r4h_in_two_separate_required_jobs(self):
        document = opened_workflow()
        jobs = document["jobs"]
        self.assertEqual(check_workflow.check_document(document), [])
        self.assertEqual(check_workflow.check_native_required(document), [])
        for name in ("r4h", "r4h-universal"):
            self.assertIn(name, check_workflow.REQUIRED_NATIVE_JOBS)
        # build と verify-universal の上限は変えない(比較を入れないので)。
        self.assertEqual((jobs["build"]["timeout-minutes"], jobs["verify-universal"]["timeout-minutes"]), (20, 60))
        expected = {
            "r4h": ("build", jobs["build"]["strategy"], "native-build-${{ matrix.platform }}",
                    "python3 -B native/ci/build.py r4h --platform '${{ matrix.platform }}'"),
            "r4h-universal": ("combine", jobs["verify-universal"]["strategy"], "native-universal",
                              "python3 -B native/ci/build.py r4h-universal --platform '${{ matrix.platform }}'"),
        }
        for job, (needs, strategy, artifact, command) in expected.items():
            with self.subTest(job=job):
                steps = jobs[job]["steps"]
                self.assertEqual(jobs[job]["needs"], needs)
                self.assertEqual(jobs[job]["strategy"], strategy)
                self.assertEqual(jobs[job]["runs-on"], "${{ matrix.runner }}")
                self.assertEqual(jobs[job]["timeout-minutes"], check_workflow.R4H_TIMEOUTS[job])
                self.assertEqual(steps[:3], jobs["build"]["steps"][:3])
                self.assertEqual(steps[2]["with"]["python-version"], "3.10.11")
                self.assertEqual(steps[3]["run"], "python3 -B native/ci/build.py prepare --platform '${{ matrix.platform }}'")
                self.assertEqual(steps[4]["with"], {"name": artifact, "path": "${{ runner.temp }}/native-ci/downloads", "merge-multiple": True})
                self.assertEqual(steps[-1]["run"], command)
                self.assertEqual(len(steps), 6)
        self.assertEqual(len(jobs["r4h"]["strategy"]["matrix"]["include"]), 4)
        self.assertEqual({row["platform"] for row in jobs["r4h-universal"]["strategy"]["matrix"]["include"]}, set(build.R4H_UNIVERSAL_PLATFORMS))
        # 配る物の組み立て(distribution)は、R4H の比較も待つ(#603)。
        self.assertLessEqual({"r4h", "r4h-universal"}, set(jobs["distribution"]["needs"]))

    def test_checker_rejects_wrong_timeouts_missing_python_missing_jobs_and_wrong_platforms(self):
        document = opened_workflow()
        for name in ("r4h", "r4h-universal"):
            for value in (None, check_workflow.R4H_TIMEOUTS[name] - 1, check_workflow.R4H_TIMEOUTS[name] + 1):
                with self.subTest(name=name, timeout=value):
                    changed = copy.deepcopy(document)
                    if value is None:
                        changed["jobs"][name].pop("timeout-minutes")
                    else:
                        changed["jobs"][name]["timeout-minutes"] = value
                    self.assertTrue(check_workflow.check_document(changed))
            with self.subTest(name=name, case="python"):
                changed = copy.deepcopy(document)
                del changed["jobs"][name]["steps"][2]
                self.assertTrue(check_workflow.check_document(changed))
            with self.subTest(name=name, case="removed"):
                changed = copy.deepcopy(document)
                del changed["jobs"][name]
                self.assertTrue(check_workflow.check_native_required(changed))
            with self.subTest(name=name, case="step"):
                changed = copy.deepcopy(document)
                changed["jobs"][name]["steps"] = [s for s in changed["jobs"][name]["steps"] if "build.py r4h" not in s.get("run", "")]
                self.assertTrue(check_workflow.check_native_required(changed))
            with self.subTest(name=name, case="platform"):
                changed = copy.deepcopy(document)
                changed["jobs"][name]["strategy"]["matrix"]["include"][-1] = {"platform": "linux-x86_64", "runner": "ubuntu-24.04"}
                self.assertTrue(check_workflow.check_native_required(changed))
            with self.subTest(name=name, case="needs"):
                changed = copy.deepcopy(document)
                changed["jobs"][name]["needs"] = "policy"
                self.assertTrue(check_workflow.check_native_required(changed))
            with self.subTest(name=name, case="option-first"):
                changed = copy.deepcopy(document)
                changed["jobs"][name]["steps"][-1]["run"] = "python3 -B native/ci/build.py --platform '${{ matrix.platform }}' " + name
                self.assertTrue(check_workflow.check_document(changed))
        self.assertEqual({(name, needs) for name, _, _, needs in check_workflow.COMPARISON_JOBS if name.startswith("r4h")},
                         {("r4h", "build"), ("r4h-universal", "combine")})

    def test_example_is_built_but_never_distributed(self):
        self.assertIn("r4h_contract", build.EXAMPLES)
        self.assertIn("r4h_contract", build.CI_BINARIES)
        self.assertFalse(any("r4h" in path for path in make_dist.BINARY_PATHS))


class D3ConnectionTests(TempCase):
    """D3(#626)の、配る実行ファイルでの implement-guard と diff-snapshot の比較の CI への接続。"""

    def test_guard_probe_runs_the_three_comparisons_then_the_entry(self):
        product, ci = self.root / "dev-workflow", source_hash.ROOT / "native/ci"
        for name, scope, limit, last in (("linux-arm64", "full", build.IMPLEMENT_GUARD_COMPARE_TIMEOUT, build.D3_TIMEOUT),
                                         ("macos-arm64", "signed", build.IMPLEMENT_GUARD_COMPARE_UNIVERSAL_TIMEOUT, build.D3_UNIVERSAL_TIMEOUT)):
            strace = ["--require-strace"] if scope == "full" else []
            order = []
            with self.subTest(name=name), mock.patch.dict(os.environ, {"KEEP": "x"}), \
                    mock.patch.object(build.s3d_ci, "prepare_tools", side_effect=lambda *args: order.append("tools")) as tools, \
                    mock.patch.object(build.s3d_ci, "environment", return_value={"TOOLS": "gnu"}), \
                    mock.patch.object(build, "run", side_effect=lambda args, **kwargs: order.append(args[2].name)) as run:
                build.d3_guard_probe(name, product, self.root)
                tools.assert_called_once_with(name, self.root)
                self.assertEqual([call.args[0] for call in run.call_args_list], [
                    [sys.executable, "-B", ci / "check_implement_guard.py", "--product", "--scope", scope],
                    [sys.executable, "-B", ci / "check_implement_guard_take.py", "--product", "--scope", scope, *strace],
                    [sys.executable, "-B", ci / "check_implement_guard_compare.py", "--product", "--scope", scope, *strace],
                    [sys.executable, "-B", ci / "check_d3.py", "--parallel"]])
                self.assertEqual(order, [*build.D3_GUARD_CHECKERS, "tools", "check_d3.py"])
                self.assertEqual([call.kwargs["timeout"] for call in run.call_args_list], [limit] * 3 + [last])
                self.assertTrue(all(call.kwargs["env"]["DEV_WORKFLOW_TEST_NATIVE_BINARY"] == str(product) for call in run.call_args_list))
                self.assertEqual([call.kwargs["env"].get("KEEP") for call in run.call_args_list], ["x"] * 3 + [None])
                self.assertEqual(run.call_args_list[3].kwargs["env"]["TOOLS"], "gnu")
        with mock.patch.object(build.s3d_ci, "prepare_tools") as tools, \
                mock.patch.object(build, "run", side_effect=subprocess.CalledProcessError(1, "comparison")) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                build.d3_guard_probe("linux-x86_64", product, self.root)
            self.assertEqual(run.call_count, 4)  # 1 つが落ちても、残りを流す
            tools.assert_called_once_with("linux-x86_64", self.root)

    def test_snapshot_probe_passes_the_product_to_the_whole_comparison(self):
        product = self.root / "dev-workflow"
        with mock.patch.object(build.s3d_ci, "prepare_tools") as tools, mock.patch.object(build.s3d_ci, "typed_report", return_value="report") as typed, \
                mock.patch.object(build.s3d_ci, "probe") as probe:
            build.d3_snapshot_probe("linux-x86_64", product, self.root)
        tools.assert_called_once_with("linux-x86_64", self.root)
        self.assertEqual(typed.call_args.args, ("linux-x86_64", self.root))
        probe.assert_called_once_with(product, "report", self.root, root=build.ROOT, product=True)

    def test_job_timeouts_leave_room_for_the_inner_timeouts_plus_preparation(self):
        limits = check_workflow.D3_TIMEOUTS
        self.assertEqual(limits, {"d3-guard": 180, "d3-guard-universal": 120, "d3-snapshot": 150, "d3-snapshot-universal": 150})
        self.assertLess(3 * build.IMPLEMENT_GUARD_COMPARE_TIMEOUT / 60 + build.D3_TIMEOUT / 60 + 5, limits["d3-guard"])
        self.assertLess(3 * build.IMPLEMENT_GUARD_COMPARE_UNIVERSAL_TIMEOUT / 60 + build.D3_UNIVERSAL_TIMEOUT / 60 + 15, limits["d3-guard-universal"])
        self.assertLessEqual((build.s3d_ci.COMPARISON_LIMITS["Linux"] + build.s3d_ci.JOB_OVERHEAD_SECONDS) / 60, limits["d3-snapshot"])
        self.assertLessEqual((build.s3d_ci.COMPARISON_LIMITS["Darwin"] + build.s3d_ci.JOB_OVERHEAD_SECONDS) / 60, limits["d3-snapshot-universal"])

    def test_the_linux_jobs_check_the_two_builds_and_refuse_the_mac_files_that_are_not_shipped(self):
        for function, probe_name in ((build.d3_guard, "d3_guard_probe"), (build.d3_snapshot, "d3_snapshot_probe")):
            for name in build.D3_PLATFORMS:
                with mock.patch.object(build, "target_config") as config, mock.patch.object(build, "extract_build", return_value=(self.root, {})), \
                        mock.patch.object(build, "run") as run, mock.patch.object(build, probe_name) as probe:
                    function(name, self.root, self.root)
                config.assert_called_once_with(name)
                self.assertEqual([call.args[0] for call in run.call_args_list],
                                 [["cmp", self.root / "1" / "dev-workflow", self.root / "2" / "dev-workflow"]])
                probe.assert_called_once_with(name, self.root / "1" / "dev-workflow", self.root)
            for name in build.D3_UNIVERSAL_PLATFORMS:
                with mock.patch.object(build, "extract_build") as extract, self.assertRaises(ValueError):
                    function(name, self.root, self.root)
                extract.assert_not_called()
            with mock.patch.object(build, "target_config"), mock.patch.object(build, "extract_build", return_value=(self.root, {})), \
                    mock.patch.object(build, "run", side_effect=subprocess.CalledProcessError(1, "cmp")), \
                    mock.patch.object(build, probe_name) as probe, self.assertRaises(subprocess.CalledProcessError):
                function("linux-x86_64", self.root, self.root)
            probe.assert_not_called()

    def test_the_mac_jobs_check_the_signature_and_both_cpus_first(self):
        for function, probe_name in ((build.d3_guard_universal, "d3_guard_probe"), (build.d3_snapshot_universal, "d3_snapshot_probe")):
            for name in build.D3_UNIVERSAL_PLATFORMS:
                with mock.patch.object(build, "target_config"), mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                        mock.patch.object(build, "run", return_value="arm64 x86_64") as run, mock.patch.object(build, probe_name) as probe:
                    function(name, self.root, self.root)
                self.assertEqual([call.args[0] for call in run.call_args_list], [
                    ["codesign", "--verify", "--strict", "--verbose=2", self.root / "dev-workflow"], ["lipo", "-archs", self.root / "dev-workflow"]])
                probe.assert_called_once_with(name, self.root / "dev-workflow", self.root)
            with mock.patch.object(build, "target_config"), mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                    mock.patch.object(build, "run", return_value="arm64"), mock.patch.object(build, probe_name) as probe, self.assertRaises(ValueError):
                function("macos-arm64", self.root, self.root)
            probe.assert_not_called()
            for name in build.D3_PLATFORMS:
                with mock.patch.object(build, "extract_universal") as extracted, self.assertRaises(ValueError):
                    function(name, self.root, self.root)
                extracted.assert_not_called()

    def test_main_dispatches_and_requires_a_platform(self):
        for command in check_workflow.D3_TIMEOUTS:
            platform_name = "macos-arm64" if command.endswith("universal") else "linux-arm64"
            with mock.patch.object(sys, "argv", ["build.py", command, "--platform", platform_name]), \
                    mock.patch.object(build, "workspace", return_value=self.root), mock.patch.object(build, command.replace("-", "_")) as called:
                self.assertEqual(build.main(), 0)
                called.assert_called_once_with(platform_name, self.root / "downloads", self.root)
            with mock.patch.object(sys, "argv", ["build.py", command]), self.assertRaises(SystemExit):
                build.main()

    def test_workflow_runs_the_four_operations_and_the_checker_rejects_changes(self):
        document = opened_workflow()
        jobs = document["jobs"]
        self.assertEqual(check_workflow.check_document(document), [])
        self.assertEqual(check_workflow.check_native_required(document), [])
        for name, operation, platforms, needs in check_workflow.D3_JOBS:
            with self.subTest(name=name):
                self.assertEqual((name, jobs[name]["needs"], jobs[name]["timeout-minutes"]), (operation, needs, check_workflow.D3_TIMEOUTS[name]))
                self.assertEqual({row["platform"] for row in jobs[name]["strategy"]["matrix"]["include"]}, platforms)
                self.assertEqual(jobs[name]["steps"][-1]["run"], f"python3 -B native/ci/build.py {name} --platform '${{{{ matrix.platform }}}}'")
                self.assertIn({"universal": "native-universal"}.get(name.rsplit("-", 1)[-1], "native-build-${{ matrix.platform }}"),
                              [step.get("with", {}).get("name") for step in jobs[name]["steps"]])
                self.assertEqual(check_workflow.native_build_command("python3 -B native/ci/build.py " + name), name)
                self.assertIsNone(check_workflow.native_build_command("python3 -B native/ci/build.py " + name + "x"))
            for case in ("timeout", "python", "removed", "platform", "needs"):
                with self.subTest(name=name, case=case):
                    changed = copy.deepcopy(document)
                    job = changed["jobs"][name]
                    if case == "timeout":
                        job["timeout-minutes"] += 1
                    elif case == "python":
                        del job["steps"][2]
                    elif case == "removed":
                        del changed["jobs"][name]
                    elif case == "platform":
                        del job["strategy"]["matrix"]["include"][-1]
                    else:
                        job["needs"] = "policy"
                    self.assertTrue(check_workflow.check_document(changed) + check_workflow.check_native_required(changed))


class D2ConnectionTests(TempCase):
    """D2(#542)の製品の実行ファイルでの比較の CI への接続。比較は別のジョブ d2(Linux 2 機種)・d2-universal(Mac 2 機種)で流す
    (2026-11-12 12:59 の決定)。build・verify-universal には入れない。"""

    def test_probe_passes_the_product_and_runs_the_three_comparisons(self):
        product, fixture = self.root / "dev-workflow", self.root / "s2e_contract"
        with mock.patch.dict(os.environ, {"S2E_SIMULATE_MAC": "1", "KEEP": "x"}), mock.patch.object(build, "run") as run:
            build.d2_probe(product, fixture, linux=True)
        commands = [call.args[0] for call in run.call_args_list]
        self.assertEqual(commands, [
            [sys.executable, "-B", source_hash.ROOT / "native/ci/check_s2e.py", "--fixture", fixture, "--product", "--no-selftest"],
            [sys.executable, "-B", source_hash.ROOT / "native/ci/check_s2e.py", "--fixture", fixture, "--product", "--form", "held", "--no-selftest"],
            [sys.executable, "-B", source_hash.ROOT / "native/ci/check_loop_state.py", "--product"],
            [sys.executable, "-B", source_hash.ROOT / "native/ci/check_d2.py"],
        ])
        for call in run.call_args_list:
            self.assertEqual(call.kwargs["env"]["DEV_WORKFLOW_TEST_NATIVE_BINARY"], str(product))
            self.assertEqual(call.kwargs["env"]["KEEP"], "x")
            self.assertNotIn("S2E_SIMULATE_MAC", call.kwargs["env"])
        self.assertEqual(run.call_args_list[0].kwargs["timeout"], build.S2E_TIMEOUT)
        self.assertEqual(run.call_args_list[1].kwargs["timeout"], build.D2_HELD_TIMEOUT)
        self.assertNotIn("timeout", run.call_args_list[2].kwargs)
        self.assertEqual(run.call_args_list[3].kwargs["timeout"], build.D2_TIMEOUT)
        # Mac では新しい読み込み器(memfd)を使う比較(読み込み器を経た形の S2E と D2)を流さない。
        with mock.patch.object(build, "run") as run:
            build.d2_probe(product, fixture, linux=False)
        self.assertEqual(len(run.call_args_list), 2)
        self.assertFalse(any("check_d2.py" in str(call.args[0]) or "held" in call.args[0] for call in run.call_args_list))
        with mock.patch.object(build, "run", side_effect=subprocess.CalledProcessError(1, "comparison")) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                build.d2_probe(product, fixture, linux=True)
            self.assertEqual(run.call_count, 4)  # 1 つが落ちても、残りを流す

    def test_job_timeouts_leave_room_for_the_inner_timeouts_plus_preparation(self):
        # 内側の上限の和 + 準備(5 分)< ジョブの上限(内側の上限が先に効く。S3D と同じ形)。S2L は run の既定(1800 秒)。
        s2e, held, s2l, d2 = build.S2E_TIMEOUT / 60, build.D2_HELD_TIMEOUT / 60, 1800 / 60, build.D2_TIMEOUT / 60
        self.assertEqual((build.D2_TIMEOUT, build.D2_HELD_TIMEOUT), (1200, 1800))
        self.assertEqual(build.run.__kwdefaults__["timeout"], 1800)
        self.assertLess(s2e + held + s2l + d2 + 5, check_workflow.D2_TIMEOUTS["d2"])
        self.assertLess(s2e + s2l + 5, check_workflow.D2_TIMEOUTS["d2-universal"])

    def test_d2_checks_the_two_builds_then_compares_the_first_product_on_linux_only(self):
        for name in build.D2_PLATFORMS:
            commands = []
            with mock.patch.object(build, "target_config") as config, \
                    mock.patch.object(build, "extract_build", return_value=(self.root, {})) as extract, \
                    mock.patch.object(build, "run", side_effect=lambda args, **kwargs: commands.append(list(args))), \
                    mock.patch.object(build, "d2_probe") as probe:
                build.d2(name, self.root, self.root)
            config.assert_called_once_with(name)
            self.assertEqual(extract.call_args.args[0], name)
            self.assertEqual(commands, [["cmp", self.root / "1" / "dev-workflow", self.root / "2" / "dev-workflow"]])
            probe.assert_called_once_with(self.root / "1" / "dev-workflow", self.root / "1" / "s2e_contract", linux=True)
        for name in ("macos-x86_64", "macos-arm64"):
            with mock.patch.object(build, "extract_build") as extract, self.assertRaises(ValueError):
                build.d2(name, self.root, self.root)
            extract.assert_not_called()
        with mock.patch.object(build, "target_config"), mock.patch.object(build, "extract_build", return_value=(self.root, {})), \
                mock.patch.object(build, "run", side_effect=subprocess.CalledProcessError(1, "cmp")), \
                mock.patch.object(build, "d2_probe") as probe:
            with self.assertRaises(subprocess.CalledProcessError):
                build.d2("linux-x86_64", self.root, self.root)
            probe.assert_not_called()

    def test_d2_universal_checks_signature_and_cpus_of_both_files_then_compares(self):
        for name in build.D2_UNIVERSAL_PLATFORMS:
            commands = []

            def run(args, *, env=None, capture=False, timeout=1800):
                commands.append(list(args))
                return "arm64 x86_64" if capture else None
            with mock.patch.object(build, "target_config"), mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                    mock.patch.object(build, "run", side_effect=run), mock.patch.object(build, "d2_probe") as probe:
                build.d2_universal(name, self.root, self.root)
            self.assertEqual(commands, [
                ["codesign", "--verify", "--strict", "--verbose=2", self.root / "dev-workflow"], ["lipo", "-archs", self.root / "dev-workflow"],
                ["codesign", "--verify", "--strict", "--verbose=2", self.root / "s2e_contract"], ["lipo", "-archs", self.root / "s2e_contract"]])
            probe.assert_called_once_with(self.root / "dev-workflow", self.root / "s2e_contract", linux=False)
        with mock.patch.object(build, "target_config"), mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                mock.patch.object(build, "run", side_effect=lambda args, *, env=None, capture=False, timeout=1800: "arm64" if capture else None), \
                mock.patch.object(build, "d2_probe") as probe, self.assertRaises(ValueError):
            build.d2_universal("macos-arm64", self.root, self.root)
        probe.assert_not_called()
        for name in build.D2_PLATFORMS:
            with mock.patch.object(build, "extract_universal") as extracted, self.assertRaises(ValueError):
                build.d2_universal(name, self.root, self.root)
            extracted.assert_not_called()

    def test_main_dispatches_and_requires_a_platform(self):
        for command, function, platform_name in (("d2", "d2", "linux-arm64"), ("d2-universal", "d2_universal", "macos-arm64")):
            with mock.patch.object(sys, "argv", ["build.py", command, "--platform", platform_name]), \
                    mock.patch.object(build, "workspace", return_value=self.root), mock.patch.object(build, function) as called:
                self.assertEqual(build.main(), 0)
                called.assert_called_once_with(platform_name, self.root / "downloads", self.root)
            with mock.patch.object(sys, "argv", ["build.py", command]), self.assertRaises(SystemExit):
                build.main()
            with mock.patch.object(sys, "argv", ["build.py", command, "--platform", platform_name]), \
                    mock.patch.object(build, "workspace", return_value=self.root), \
                    mock.patch.object(build, function, side_effect=subprocess.CalledProcessError(1, "D2")):
                self.assertEqual(build.main(), 1)

    def test_build_and_verify_universal_do_not_run_the_d2_comparison(self):
        for command in ("build", "reproduce"):
            with mock.patch.object(sys, "argv", ["build.py", command, "--platform", "linux-x86_64"]), mock.patch.object(build, "workspace", return_value=self.root), \
                    mock.patch.object(build, "quality"), mock.patch.object(build, "reproduce", return_value=self.root), mock.patch.object(build, "pack_tar"), \
                    mock.patch.object(build, "probe"), mock.patch.object(build, "r4b_probe"), mock.patch.object(build, "r4r_probe"), mock.patch.object(build, "loop_state_probe"), \
                    mock.patch.object(build, "d2_probe") as check:
                self.assertEqual(build.main(), 0)
                check.assert_not_called()
        with mock.patch.object(build, "extract_universal", return_value=(self.root, {})), mock.patch.object(build, "run", return_value="arm64 x86_64"), \
                mock.patch.object(build, "probe"), mock.patch.object(build, "r4b_probe"), mock.patch.object(build, "r4r_probe"), \
                mock.patch.object(build, "loop_state_probe"), mock.patch.object(build, "d2_probe") as check:
            build.verify_universal(self.root, self.root)
            check.assert_not_called()

    def test_workflow_runs_d2_in_two_separate_required_jobs(self):
        document = opened_workflow()
        jobs = document["jobs"]
        self.assertEqual(check_workflow.check_document(document), [])
        self.assertEqual(check_workflow.check_native_required(document), [])
        # D2 の 2 つの後に、R4X-1(#545)の 2 つ・R4N(#546)の 2 つ・R4X-4(#567)の 2 つ・R4V(#590)の 2 つ・R4M(#605)の 2 つ・build を分けた 2 つ(#603)が続く。
        self.assertEqual(check_workflow.REQUIRED_NATIVE_JOBS[-14:],
                         ("d2", "d2-universal", "implement-agent", "implement-agent-universal", "r4n", "r4n-universal",
                          "review-agent", "review-agent-universal", "r4v", "r4v-universal", "r4m", "r4m-universal",
                          "quality", "build-probe"))
        self.assertEqual((jobs["build"]["timeout-minutes"], jobs["verify-universal"]["timeout-minutes"]), (20, 60))
        self.assertEqual(check_workflow.D2_TIMEOUTS, {"d2": 150, "d2-universal": 90})
        linux = {"fail-fast": False, "matrix": {"include": [row for row in jobs["build"]["strategy"]["matrix"]["include"]
                                                            if row["platform"].startswith("linux-")]}}
        expected = {
            "d2": ("build", linux, "native-build-${{ matrix.platform }}",
                   "python3 -B native/ci/build.py d2 --platform '${{ matrix.platform }}'"),
            "d2-universal": ("combine", jobs["verify-universal"]["strategy"], "native-universal",
                             "python3 -B native/ci/build.py d2-universal --platform '${{ matrix.platform }}'"),
        }
        for job, (needs, strategy, artifact, command) in expected.items():
            with self.subTest(job=job):
                steps = jobs[job]["steps"]
                self.assertEqual(jobs[job]["needs"], needs)
                self.assertEqual(jobs[job]["strategy"], strategy)
                self.assertEqual(jobs[job]["runs-on"], "${{ matrix.runner }}")
                self.assertEqual(jobs[job]["timeout-minutes"], check_workflow.D2_TIMEOUTS[job])
                self.assertEqual(steps[:3], jobs["build"]["steps"][:3])
                self.assertEqual(steps[3]["run"], "python3 -B native/ci/build.py prepare --platform '${{ matrix.platform }}'")
                self.assertEqual(steps[4]["with"], {"name": artifact, "path": "${{ runner.temp }}/native-ci/downloads", "merge-multiple": True})
                self.assertEqual(steps[-1]["run"], command)
                self.assertEqual(len(steps), 6)
        self.assertEqual({row["platform"] for row in jobs["d2"]["strategy"]["matrix"]["include"]}, set(build.D2_PLATFORMS))
        self.assertEqual({row["platform"] for row in jobs["d2-universal"]["strategy"]["matrix"]["include"]}, set(build.D2_UNIVERSAL_PLATFORMS))

    def test_checker_rejects_wrong_timeouts_missing_python_missing_jobs_and_wrong_platforms(self):
        document = opened_workflow()
        for name in ("d2", "d2-universal"):
            for value in (None, check_workflow.D2_TIMEOUTS[name] - 1, check_workflow.D2_TIMEOUTS[name] + 1):
                with self.subTest(name=name, timeout=value):
                    changed = copy.deepcopy(document)
                    if value is None:
                        changed["jobs"][name].pop("timeout-minutes")
                    else:
                        changed["jobs"][name]["timeout-minutes"] = value
                    self.assertTrue(check_workflow.check_document(changed))
            with self.subTest(name=name, case="python"):
                changed = copy.deepcopy(document)
                del changed["jobs"][name]["steps"][2]
                self.assertTrue(check_workflow.check_document(changed))
            with self.subTest(name=name, case="removed"):
                changed = copy.deepcopy(document)
                del changed["jobs"][name]
                self.assertTrue(check_workflow.check_native_required(changed))
            with self.subTest(name=name, case="step"):
                changed = copy.deepcopy(document)
                changed["jobs"][name]["steps"] = [s for s in changed["jobs"][name]["steps"] if "build.py d2" not in s.get("run", "")]
                self.assertTrue(check_workflow.check_native_required(changed))
            with self.subTest(name=name, case="platform"):
                changed = copy.deepcopy(document)
                other = {"platform": "macos-arm64", "runner": "macos-15"} if name == "d2" else {"platform": "linux-x86_64", "runner": "ubuntu-24.04"}
                changed["jobs"][name]["strategy"]["matrix"]["include"][-1] = other
                self.assertTrue(check_workflow.check_native_required(changed))
            with self.subTest(name=name, case="option-first"):
                changed = copy.deepcopy(document)
                changed["jobs"][name]["steps"][-1]["run"] = "python3 -B native/ci/build.py --platform '${{ matrix.platform }}' " + name
                self.assertTrue(check_workflow.check_document(changed))
        self.assertEqual({(name, needs) for name, _, _, needs in check_workflow.D2_JOBS}, {("d2", "build"), ("d2-universal", "combine")})
        self.assertEqual(check_workflow.native_build_command("python3 -B native/ci/build.py d2 --platform x"), "d2")
        self.assertEqual(check_workflow.native_build_command("python3 -B native/ci/build.py d2-universal"), "d2-universal")
        self.assertIsNone(check_workflow.native_build_command("python3 -B native/ci/build.py d2x"))

    def test_the_d2_checker_reads_the_loader_from_loop_sh_every_run(self):
        sys.path.insert(0, str(source_hash.ROOT / "native/ci"))
        import check_d2
        text = check_d2.LOOP_SH.read_text(encoding="utf-8")
        loader = check_d2.heredoc(text, "NATIVE_LOADER")
        self.assertIn("os.memfd_create", loader)
        self.assertIn("F_SEAL_SEAL", loader)
        self.assertFalse(loader.startswith(("\n", " ")) or loader.endswith(("\n", " ")))
        self.assertIn("COMMANDS = {", check_d2.heredoc(text, "PY_HELPER"))
        with self.assertRaises(AssertionError):
            check_d2.heredoc(text + "\nread -r -d '' NATIVE_LOADER <<'PY' || true\nx\nPY\n", "NATIVE_LOADER")
        with self.assertRaises(AssertionError):
            check_d2.heredoc(text.replace("read -r -d '' NATIVE_LOADER", "read -r -d '' OTHER"), "NATIVE_LOADER")
        for value in ("", "relative/dev-workflow", str(self.root / "missing")):
            with self.assertRaises(ValueError):
                check_d2.product_path({check_d2.PRODUCT_VARIABLE: value})
        product = self.write("dev-workflow", b"x", 0o644)
        with self.assertRaises(ValueError):
            check_d2.product_path({check_d2.PRODUCT_VARIABLE: str(product)})
        product.chmod(0o755)
        self.assertEqual(check_d2.product_path({check_d2.PRODUCT_VARIABLE: str(product)}), product)


class ImplementAgentConnectionTests(TempCase):
    """R4X-1(#545)の検査専用入口 implement_agent_contract の CI への接続。比較は別のジョブ
    implement-agent(build の後・4 機種)と implement-agent-universal(combine の後・Mac 2 機種)で流す。"""

    CHECKER = "native/ci/check_implement_agent.py"
    RUN_CHECKER = "native/ci/check_implement_agent_run.py"

    def setUp(self):
        super().setUp()
        self.document = opened_workflow()

    def fake_run(self, calls, *, fail=None, archs="arm64 x86_64"):
        def run(args, *, env=None, capture=False):
            args = list(args)
            calls.append(args)
            self.run_envs.append((args, env))
            if fail is not None and fail(args):
                raise subprocess.CalledProcessError(1, args)
            if args[0] == "lipo":
                return archs
            return "" if capture else None
        return run

    def fake_stream(self, calls, *, last="合格: 1448 件(未実施 0 件)", fail=None):
        def stream(args, *, env, timeout, join_timeout, cwd=None):
            args = list(args)
            calls.append(args)
            self.timeouts.append(timeout)
            self.stream_envs.append(env)
            if fail is not None and fail(args):
                raise subprocess.CalledProcessError(1, args)
            return f"R4X-1: 群 …\n{last}\n"
        return stream

    def call(self, function, name, calls, missing=(), last="合格: 1448 件(未実施 0 件)", **kwargs):
        self.timeouts = []
        self.stream_envs = []
        self.run_envs = []
        received = self.root / "received"
        answers = iter([list(missing), []])
        with mock.patch.object(build, "target_config", return_value=("test-target", None)) as config, \
                mock.patch.object(build, "extract_build", return_value=(received, {})) as extract, \
                mock.patch.object(build, "extract_universal", return_value=(received, {})) as universal, \
                mock.patch.object(build, "implement_agent_missing", side_effect=lambda french=True: next(answers, [])), \
                mock.patch.object(build, "stream_command", side_effect=self.fake_stream(calls, last=last,
                                                                                       fail=kwargs.get("fail"))), \
                mock.patch.object(build, "run", side_effect=self.fake_run(calls, **kwargs)):
            self.target_config, self.extract_build, self.extract_universal = config, extract, universal
            function(name, self.root / "downloads", self.root)
        return received

    def assert_shared_timeouts(self, whole):
        """2 つの比較器で、内側の上限を分け合う(2 つ目は、1 つ目が使った残り)。"""
        self.assertEqual(len(self.timeouts), 2)
        first, second = self.timeouts
        self.assertAlmostEqual(first, whole, delta=5)
        self.assertLessEqual(second, first)
        self.assertGreater(second, whole - 30)

    def test_the_second_checker_gets_only_the_rest_of_the_limit(self):
        with mock.patch.object(build.time, "monotonic", side_effect=[1000.0, 1000.0, 1250.0]):
            self.call(build.implement_agent, "linux-x86_64", [])
        whole = build.implement_agent_timeout("implement-agent")
        self.assertEqual(self.timeouts, [whole, whole - 250])

    def test_inner_timeout_plus_preparation_is_shorter_than_each_job_limit(self):
        # 内側の上限は、ジョブの上限(check_workflow.R4X1_TIMEOUTS の 1 か所)から決まり、準備を足してもジョブの上限より短い。
        self.assertEqual(set(check_workflow.R4X1_TIMEOUTS), {"implement-agent", "implement-agent-universal"})
        for job, minutes in check_workflow.R4X1_TIMEOUTS.items():
            with self.subTest(job=job):
                inner = build.implement_agent_timeout(job)
                self.assertGreater(inner, 0)
                self.assertEqual((minutes, inner), {"implement-agent": (30, 1620), "implement-agent-universal": (15, 720)}[job])
                self.assertLess(inner + build.IMPLEMENT_AGENT_PREPARE_MINUTES * 60, minutes * 60)
        # 比較器には、そのジョブの内側の上限を渡す。
        self.call(build.implement_agent, "linux-x86_64", [])
        self.assert_shared_timeouts(build.implement_agent_timeout("implement-agent"))
        self.call(build.implement_agent_universal, "macos-arm64", [])
        self.assert_shared_timeouts(build.implement_agent_timeout("implement-agent-universal"))
        # ジョブの上限が準備と余りより短ければ、黙って 0 秒以下にせずに止める。
        short = build.IMPLEMENT_AGENT_PREPARE_MINUTES + build.IMPLEMENT_AGENT_SPARE_MINUTES
        with mock.patch.dict(check_workflow.R4X1_TIMEOUTS, {"implement-agent-universal": short}), \
                self.assertRaises(ValueError):
            build.implement_agent_timeout("implement-agent-universal")

    def test_mac_simulation_is_dropped_and_linux_self_test_gets_the_fixture(self):
        # 模擬(R4X1_SIMULATE_MAC=1)は CI の比較にも自己検査にも渡さない。Linux の自己検査には実行物を渡し、
        # 自己検査が Mac の経路の模擬を流す。Mac の機種には渡さない(模擬は Linux だけ)。
        for function, name, linux in ((build.implement_agent, "linux-x86_64", True),
                                      (build.implement_agent, "macos-arm64", False),
                                      (build.implement_agent_universal, "macos-x86_64", False)):
            with self.subTest(platform=name), mock.patch.dict(os.environ, {"R4X1_SIMULATE_MAC": "1", "KEEP": "x"}):
                received = self.call(function, name, [], last="合格: 1448 件(未実施 0 件)" if linux
                                     else "合格: 430 件(未実施 405 件)")
                self.assertEqual(len(self.stream_envs), 2)
                for env in self.stream_envs:
                    self.assertNotIn("R4X1_SIMULATE_MAC", env)
                    self.assertEqual(env["KEEP"], "x")
                tests = [env for args, env in self.run_envs if args[:4] == [sys.executable, "-B", "-m", "unittest"]]
                self.assertEqual(len(tests), 1)
                self.assertNotIn("R4X1_SIMULATE_MAC", tests[0])
                if linux:
                    self.assertEqual(tests[0]["R4X1_TEST_FIXTURE"], str(received / "1" / "implement_agent_contract"))
                else:
                    self.assertNotIn("R4X1_TEST_FIXTURE", tests[0])

    def test_linux_requires_no_unperformed_on_the_last_line(self):
        for last in ("合格: 1448 件(未実施 1 件)", "不合格: 1 件の不一致(1448 件中)", ""):
            with self.subTest(last=last), self.assertRaises(ValueError):
                self.call(build.implement_agent, "linux-x86_64", [], last=last)
        # Mac の範囲 mac は未実施があってよい。
        self.call(build.implement_agent, "macos-arm64", [], last="合格: 430 件(未実施 405 件)")
        self.call(build.implement_agent_universal, "macos-x86_64", [], last="合格: 430 件(未実施 405 件)")

    def comparisons(self, calls):
        checkers = (source_hash.ROOT / self.CHECKER, source_hash.ROOT / self.RUN_CHECKER)
        return [call for call in calls if call[:2] == [sys.executable, "-B"] and call[2] in checkers]

    def self_tests(self, calls):
        return [call for call in calls if call[:4] == [sys.executable, "-B", "-m", "unittest"]]

    def test_compares_the_first_built_binary_on_all_four_platforms(self):
        for name in build.TARGETS:
            calls = []
            with self.subTest(platform=name):
                received = self.call(build.implement_agent, name, calls)
                self.extract_build.assert_called_once_with(name, self.root / "downloads", self.root)
                cmp_call = ["cmp", received / "1" / "implement_agent_contract", received / "2" / "implement_agent_contract"]
                checks = self.comparisons(calls)
                self.assertEqual(checks, [[sys.executable, "-B", source_hash.ROOT / checker,
                                           "--fixture", received / "1" / "implement_agent_contract"]
                                          for checker in (self.CHECKER, self.RUN_CHECKER)])
                self.assertEqual(calls[0], cmp_call)
                self.assertEqual(len(self.self_tests(calls)), 1)
                self.assertLess(calls.index(checks[1]), calls.index(self.self_tests(calls)[0]))
                self.assertEqual(self.self_tests(calls)[0][-1], "test_implement_agent*.py")

    def test_linux_installs_japanese_packages_and_strace_only_when_missing(self):
        calls = []
        self.call(build.implement_agent, "linux-x86_64", calls, missing=["strace"])
        self.assertIn(["sudo", "apt-get", "install", "-y", *build.IMPLEMENT_AGENT_LINUX_PACKAGES], calls)
        self.assertEqual(build.IMPLEMENT_AGENT_LINUX_PACKAGES,
                         ("locales", "language-pack-ja", "language-pack-ja-base", "strace", "tzdata", "tzdata-legacy",
                          "language-pack-fr", "language-pack-fr-base"))
        calls = []
        self.call(build.implement_agent, "linux-arm64", calls)
        self.assertFalse([call for call in calls if call[:1] == ["sudo"]])
        calls = []
        self.call(build.implement_agent, "macos-arm64", calls, missing=["strace"])
        self.assertFalse([call for call in calls if call[:1] == ["sudo"]])
        received = self.root / "received"
        with mock.patch.object(build, "target_config", return_value=("t", None)), \
                mock.patch.object(build, "extract_build", return_value=(received, {})), \
                mock.patch.object(build, "implement_agent_missing", return_value=["cc"]), \
                mock.patch.object(build, "run", side_effect=self.fake_run([])), self.assertRaises(ValueError):
            build.implement_agent("linux-x86_64", self.root / "downloads", self.root)

    def test_missing_zone_data_is_reported(self):
        # R4X-2: 時刻帯のデータ(tzdata・tzdata-legacy)が無ければ、足りないものに数えて包みを入れる。
        missing_zone = "/usr/share/zoneinfo/right/Asia/Tokyo"
        with mock.patch.object(build.shutil, "which", return_value="/usr/bin/x"), \
                mock.patch.object(build.subprocess, "run", return_value=mock.Mock(stdout=b"fr_FR.utf8\nja_JP.utf8\n")), \
                mock.patch.object(build.Path, "is_file", autospec=True, side_effect=lambda path: str(path) != missing_zone):
            self.assertEqual(build.implement_agent_missing(), ["tzdata-legacy の時刻帯のデータ right/Asia/Tokyo"])
        with mock.patch.object(build.shutil, "which", return_value="/usr/bin/x"), \
                mock.patch.object(build.subprocess, "run", return_value=mock.Mock(stdout=b"fr_FR.utf8\nja_JP.utf8\n")), \
                mock.patch.object(build.Path, "is_file", autospec=True, return_value=True):
            self.assertEqual(build.implement_agent_missing(), [])

    def test_missing_french_data_is_reported_only_for_this_comparison(self):
        # 群「文字コード」が使う fr の 3 つ。R4X-4 の比較では求めない。
        langpack = "/usr/share/locale-langpack/"
        for absent, want in ((langpack + "fr/LC_MESSAGES/coreutils.mo", "coreutils のフランス語の翻訳ファイル"),
                             (langpack + "fr/LC_MESSAGES/libc.mo", "libc のフランス語の翻訳ファイル"), (None, "fr_FR.UTF-8 の locale")):
            listed = b"ja_JP.utf8\n" if absent is None else b"fr_FR.utf8\nja_JP.utf8\n"
            with self.subTest(want), mock.patch.object(build.shutil, "which", return_value="/usr/bin/x"), \
                    mock.patch.object(build.subprocess, "run", return_value=mock.Mock(stdout=listed)), \
                    mock.patch.object(build.Path, "is_file", autospec=True,
                                      side_effect=lambda path, absent=absent: str(path) != absent and "/share/locale/" not in str(path)):
                self.assertEqual(build.implement_agent_missing(), [want])
                self.assertEqual(build.implement_agent_missing(french=False), [])

    def test_comparison_and_cmp_failures_are_fatal(self):
        for name in ("linux-x86_64", "macos-arm64"):
            for checker in (self.CHECKER, self.RUN_CHECKER):
                with self.subTest(platform=name, checker=checker), self.assertRaises(subprocess.CalledProcessError):
                    self.call(build.implement_agent, name, [], fail=lambda args: checker in str(args))
            calls = []
            with self.subTest(platform=name, failure="cmp"), self.assertRaises(subprocess.CalledProcessError):
                self.call(build.implement_agent, name, calls, fail=lambda args: args[0] == "cmp")
            self.assertEqual(self.comparisons(calls), [])

    def test_universal_checks_signature_and_cpus_then_runs_the_mac_scope(self):
        for name in build.IMPLEMENT_AGENT_UNIVERSAL_PLATFORMS:
            calls = []
            with self.subTest(platform=name):
                received = self.call(build.implement_agent_universal, name, calls)
                self.extract_build.assert_not_called()
                fixture = received / "implement_agent_contract"
                checks = self.comparisons(calls)
                self.assertEqual(checks, [[sys.executable, "-B", source_hash.ROOT / checker,
                                           "--fixture", fixture, "--scope", "mac"]
                                          for checker in (self.CHECKER, self.RUN_CHECKER)])
                signature = ["codesign", "--verify", "--strict", "--verbose=2", fixture]
                cpus = ["lipo", "-archs", fixture]
                self.assertLess(calls.index(signature), calls.index(cpus))
                self.assertLess(calls.index(cpus), calls.index(checks[0]))
        for name in ("linux-x86_64", "linux-arm64"):
            with self.subTest(platform=name), self.assertRaises(ValueError):
                self.call(build.implement_agent_universal, name, [])
        with self.assertRaises(ValueError):
            self.call(build.implement_agent_universal, "macos-x86_64", [], archs="arm64")

    def test_main_requires_platform_and_dispatches_the_two_commands(self):
        for command, called, other in (("implement-agent", "implement_agent", "implement_agent_universal"),
                                       ("implement-agent-universal", "implement_agent_universal", "implement_agent")):
            with self.subTest(command=command):
                with mock.patch.object(sys, "argv", ["build.py", command]), \
                        mock.patch.object(build, "workspace", return_value=self.root), \
                        mock.patch.object(build, called) as target, \
                        mock.patch("sys.stderr"), self.assertRaises(SystemExit) as stopped:
                    build.main()
                self.assertEqual(stopped.exception.code, 2)
                target.assert_not_called()
                with mock.patch.object(sys, "argv", ["build.py", command, "--platform", "macos-arm64"]), \
                        mock.patch.object(build, "workspace", return_value=self.root), \
                        mock.patch.object(build, called) as target, \
                        mock.patch.object(build, other) as unused, \
                        mock.patch.object(build, "quality") as quality:
                    self.assertEqual(build.main(), 0)
                    target.assert_called_once_with("macos-arm64", self.root / "downloads", self.root)
                    unused.assert_not_called()
                    quality.assert_not_called()
                    target.side_effect = subprocess.CalledProcessError(1, "R4X-1")
                    self.assertEqual(build.main(), 1)

    def test_quality_runs_the_example_tests(self):
        test = ["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "implement_agent_contract", "--",
                "--skip", "environment_guard::", "--skip", "host_check::"]
        with mock.patch.object(build, "build_environment", return_value={}), \
                mock.patch.object(build, "run", side_effect=lambda args, *, env=None, capture=False: "" if capture else None) as run:
            build.quality("linux-x86_64", self.root)
        self.assertIn(test, [call.args[0] for call in run.call_args_list])

    def test_fixture_is_built_twice_but_not_distributed(self):
        self.assertIn("implement_agent_contract", build.CI_BINARIES)
        self.assertIn("implement_agent_contract", build.EXAMPLES)
        self.assertIn("1/implement_agent_contract", build.BUILD_FILES)
        self.assertIn("2/implement_agent_contract", build.BUILD_FILES)
        self.assertIn("implement_agent_contract", build.UNIVERSAL_FILES)
        self.assertFalse(any("implement_agent" in path for path in make_dist.BINARY_PATHS))

    def test_workflow_has_the_two_required_jobs(self):
        jobs = self.document["jobs"]
        self.assertEqual(check_workflow.check_native_required(self.document), [])
        self.assertEqual(check_workflow.check_document(self.document), [])
        job = jobs["implement-agent"]
        self.assertEqual(job["needs"], "build")
        self.assertEqual(job["timeout-minutes"], check_workflow.R4X1_TIMEOUTS["implement-agent"])
        self.assertEqual({row["platform"] for row in job["strategy"]["matrix"]["include"]}, set(build.TARGETS))
        self.assertEqual(job["steps"][-1]["run"], "python3 -B native/ci/build.py implement-agent --platform '${{ matrix.platform }}'")
        universal = jobs["implement-agent-universal"]
        self.assertEqual(universal["needs"], "combine")
        self.assertEqual(universal["timeout-minutes"], check_workflow.R4X1_TIMEOUTS["implement-agent-universal"])
        self.assertEqual({row["platform"] for row in universal["strategy"]["matrix"]["include"]},
                         set(build.IMPLEMENT_AGENT_UNIVERSAL_PLATFORMS))
        for name in ("implement-agent", "implement-agent-universal"):
            self.assertEqual(jobs[name]["steps"][2]["with"], {"python-version": "3.10.11"})
            self.assertIn(name, jobs["distribution"]["needs"])
            self.assertIn(name, check_workflow.REQUIRED_NATIVE_JOBS)
        for name in ("implement-agent", "implement-agent-universal"):
            for change in ("timeout", "python", "needs", "step"):
                changed = copy.deepcopy(self.document)
                target = changed["jobs"][name]
                if change == "timeout":
                    target["timeout-minutes"] += 1
                elif change == "python":
                    target["steps"].pop(2)
                elif change == "needs":
                    target["needs"] = "policy"
                else:
                    target["steps"] = [s for s in target["steps"] if "build.py implement-agent" not in s.get("run", "")]
                with self.subTest(job=name, change=change):
                    self.assertTrue(check_workflow.check_document(changed) + check_workflow.check_native_required(changed))
        self.assertEqual(check_workflow.native_build_command("python3 -B native/ci/build.py implement-agent --platform x"),
                         "implement-agent")
        self.assertEqual(check_workflow.native_build_command("python3 -B native/ci/build.py implement-agent-universal"),
                         "implement-agent-universal")
        self.assertIsNone(check_workflow.native_build_command("python3 -B native/ci/build.py implement-agents"))


class ReviewAgentConnectionTests(TempCase):
    """R4X-4(#567)と R4X-5(#568)の検査専用入口 review_agent_contract の CI への接続。比較は別のジョブ
    review-agent(build の後・4 機種)と review-agent-universal(combine の後・Mac 2 機種)で流す。"""

    TEXT = "native/ci/check_bash_text.py"
    CHECKER = "native/ci/check_review_agent.py"
    RUN_CHECKER = "native/ci/check_review_agent_run.py"
    SELF_TESTS = ["test_check_bash_text.py", "test_review_agent.py", "test_review_agent_run.py"]
    TOOLS = {"jq": "1.7.1-3ubuntu0.24.04.4", "libjq1": "1.7.1-3ubuntu0.24.04.4", "mawk": "1.3.4.20240123-1build1",
             "gawk": "1:5.2.1-2ubuntu0.1"}
    # 比較 3 つの実測の合計(秒)。Linux は run 52324089580 の x86_64、universal は CI の Mac arm64(どちらも長い方の機種)。
    MEASURED = {"review-agent": 79 + 428 + 1580, "review-agent-universal": 6 + 102 + 446}
    # 自己検査 3 つの実測の合計(秒)。run 52324089580 の Linux arm64(x86_64 は未測定)。
    SELF_MEASURED = 72 + 336 + 2
    TEXT_LINE = "合格: 1535188 件(不一致 0 件)"
    FULL_LINE = "合格: 4997 件(未実施 0 件)"
    MAC_LINE = "合格: 430 件(未実施 405 件)"
    GAWK_LINE = "合格(gawk): 2 件(不一致 0 件)"

    def setUp(self):
        super().setUp()
        self.document = opened_workflow()

    def call(self, function, name, *, text=TEXT_LINE, last=None, run_last=None, gawk_last=GAWK_LINE, fail=None, archs="arm64 x86_64", missing=(), restrict=None,
             elapsed=0, tools=(TOOLS,)):
        """記録した呼び出しの一覧を返す。elapsed は、比較器 1 つが使ったことにする秒。tools は、確かめるたびに見える jq・mawk・gawk の版(最後の物が続く)。
        run_last は R4X-5 の比較器の最後の行(書かなければ last と同じ)。"""
        calls, self.streams, self.run_envs = [], [], []
        last = last if last is not None else self.FULL_LINE if name.startswith("linux-") else self.MAC_LINE
        self.received = self.root / "received"
        clock = [1000.0]
        run_last = last if run_last is None else run_last
        answers = iter([list(missing), []])
        versions = iter(tools)
        flag = self.root / "restrict"
        if restrict is not None:
            flag.write_text(restrict, encoding="ascii")

        def run(args, *, env=None, capture=False):
            calls.append(list(args))
            self.run_envs.append((list(args), env))
            if fail is not None and fail(args):
                raise subprocess.CalledProcessError(1, args)
            if args[0] == "lipo":
                return archs
            return "" if capture else None

        def stream(args, *, env, timeout, join_timeout, cwd=None):
            calls.append(list(args))
            self.streams.append((list(args), env, timeout))
            if fail is not None and fail(args):
                raise subprocess.CalledProcessError(1, args)
            clock[0] += elapsed
            shown = {self.TEXT: text, self.CHECKER: last, self.RUN_CHECKER: gawk_last if "--awk" in args else run_last}
            return "途中の行\n" + next(line for part, line in shown.items() if str(args[2]).endswith(part)) + "\n"

        with mock.patch.object(build, "target_config", return_value=("test-target", None)), \
                mock.patch.object(build, "extract_build", return_value=(self.received, {})), \
                mock.patch.object(build, "extract_universal", return_value=(self.received, {})), \
                mock.patch.object(build, "implement_agent_missing", side_effect=lambda french=True: next(answers, [])), \
                mock.patch.object(build, "review_agent_tools", side_effect=lambda: next(versions, tools[-1])) as self.tool_checks, \
                mock.patch.object(build, "R4G_USERNS_RESTRICT", flag), \
                mock.patch.object(build.time, "monotonic", side_effect=lambda: clock[0]), \
                mock.patch.object(build, "stream_command", side_effect=stream), \
                mock.patch.object(build, "run", side_effect=run):
            function(name, self.root / "downloads", self.root)
        return calls

    def self_tests(self, calls):
        return [call[-1] for call in calls if call[:4] == [sys.executable, "-B", "-m", "unittest"]]

    def test_linux_compares_with_bash_and_mac_with_the_measured_file(self):
        python = [sys.executable, "-B"]
        for name in build.TARGETS:
            with self.subTest(platform=name):
                calls = self.call(build.review_agent, name)
                fixture = self.received / "1" / "review_agent_contract"
                side = ["--bash", "/usr/bin/bash"] if name.startswith("linux-") else ["--expected", build.REVIEW_AGENT_MAC_TEXT]
                self.assertEqual(calls[0], ["cmp", fixture, self.received / "2" / "review_agent_contract"])
                self.assertEqual([args for args, _, _ in self.streams],
                                 [[*python, source_hash.ROOT / self.TEXT, "--fixture", fixture, *side],
                                  [*python, source_hash.ROOT / self.CHECKER, "--fixture", fixture],
                                  [*python, source_hash.ROOT / self.RUN_CHECKER, "--fixture", fixture],
                                  # gawk の旧版の検査は、Linux だけで、比較の後に流す。
                                  *([[*python, source_hash.ROOT / self.RUN_CHECKER, "--fixture", fixture, "--awk", "gawk"]]
                                    if name.startswith("linux-") else [])])
                self.assertEqual(self.self_tests(calls), self.SELF_TESTS)
                self.assertEqual(calls[1:1 + len(self.streams)], [args for args, _, _ in self.streams])

    def test_universal_checks_signature_and_cpus_then_runs_the_mac_scope(self):
        for name in build.REVIEW_AGENT_UNIVERSAL_PLATFORMS:
            with self.subTest(platform=name):
                calls = self.call(build.review_agent_universal, name)
                fixture = self.received / "review_agent_contract"
                self.assertEqual(calls[:5], [
                    ["codesign", "--verify", "--strict", "--verbose=2", fixture], ["lipo", "-archs", fixture],
                    [sys.executable, "-B", source_hash.ROOT / self.TEXT, "--fixture", fixture, "--expected", build.REVIEW_AGENT_MAC_TEXT],
                    [sys.executable, "-B", source_hash.ROOT / self.CHECKER, "--fixture", fixture, "--scope", "mac"],
                    [sys.executable, "-B", source_hash.ROOT / self.RUN_CHECKER, "--fixture", fixture, "--scope", "mac"]])
                self.assertEqual(self.self_tests(calls), self.SELF_TESTS)
        for name in ("linux-x86_64", "linux-arm64"):
            with self.subTest(platform=name), self.assertRaises(ValueError):
                self.call(build.review_agent_universal, name)
        with self.assertRaises(ValueError):
            self.call(build.review_agent_universal, "macos-x86_64", archs="arm64")

    def test_every_failure_and_every_other_last_line_is_fatal(self):
        for name in ("linux-x86_64", "macos-arm64"):
            for part in ("cmp", self.TEXT, self.CHECKER, self.RUN_CHECKER, *self.SELF_TESTS):
                with self.subTest(platform=name, part=part), self.assertRaises(subprocess.CalledProcessError):
                    self.call(build.review_agent, name, fail=lambda args: any(str(arg).endswith(part) for arg in args))
            for text in ("合格: 0 件(不一致 0 件)", "不合格: 1 件", "合格: 5 件(不一致 1 件)", ""):
                with self.subTest(platform=name, text=text), self.assertRaises(ValueError):
                    self.call(build.review_agent, name, text=text)
            for last in ("不合格: 1 件の不一致(4997 件中)", "合格: 0 件(未実施 0 件)", ""):
                with self.subTest(platform=name, last=last), self.assertRaises(ValueError):
                    self.call(build.review_agent, name, last=last)
                good = self.FULL_LINE if name.startswith("linux-") else self.MAC_LINE
                with self.subTest(platform=name, run_last=last), self.assertRaises(ValueError):
                    self.call(build.review_agent, name, last=good, run_last=last)
        # gawk の旧版の検査だけが落ちたときと、件数か形が違うとき。
        with self.assertRaises(subprocess.CalledProcessError):
            self.call(build.review_agent, "linux-arm64", fail=lambda args: "--awk" in args)
        for gawk_last in ("不合格(gawk): 1 個の問題(2 件中)", "合格(gawk): 1 件(不一致 0 件)", "合格(gawk): 2 件(不一致 1 件)", self.FULL_LINE, ""):
            with self.subTest(gawk_last=gawk_last), self.assertRaisesRegex(ValueError, "gawk の旧版の検査"):
                self.call(build.review_agent, "linux-x86_64", gawk_last=gawk_last)
        # 未実施があってよいのは Mac だけ。
        with self.assertRaises(ValueError):
            self.call(build.review_agent, "linux-x86_64", last="合格: 4997 件(未実施 1 件)")
        with self.assertRaises(ValueError):
            self.call(build.review_agent, "linux-x86_64", run_last="合格: 7721 件(未実施 1 件)")

    def test_three_comparisons_share_one_inner_limit(self):
        self.assertEqual(set(check_workflow.R4X4_TIMEOUTS), {"review-agent", "review-agent-universal"})
        self.assertGreater(build.REVIEW_AGENT_SPARE_MINUTES * 60, self.SELF_MEASURED, "自己検査が余りに収まる")
        for job, minutes in check_workflow.R4X4_TIMEOUTS.items():
            with self.subTest(job=job):
                inner = build.review_agent_timeout(job)
                self.assertGreater(inner, 0)
                self.assertLess(inner + build.IMPLEMENT_AGENT_PREPARE_MINUTES * 60, minutes * 60)
                self.assertGreaterEqual(inner, 2 * self.MEASURED[job], "実測の 2 倍を下回らない")
        for function, name, job in ((build.review_agent, "linux-x86_64", "review-agent"),
                                    (build.review_agent_universal, "macos-arm64", "review-agent-universal")):
            limit = build.review_agent_timeout(job)
            self.call(function, name, elapsed=30)
            self.assertEqual([timeout for _, _, timeout in self.streams], [limit, limit - 30, limit - 60, *([limit - 90] if name.startswith("linux-") else [])])
            for elapsed, count in ((limit, 1), (limit / 2, 2)):
                with self.assertRaises(ValueError):
                    self.call(function, name, elapsed=elapsed)
                self.assertEqual(len(self.streams), count)
        short = build.IMPLEMENT_AGENT_PREPARE_MINUTES + build.REVIEW_AGENT_SPARE_MINUTES
        with mock.patch.dict(check_workflow.R4X4_TIMEOUTS, {"review-agent": short}), self.assertRaises(ValueError):
            build.review_agent_timeout("review-agent")

    def test_mac_simulation_is_dropped_and_linux_self_test_gets_the_fixture(self):
        for function, name in ((build.review_agent, "linux-x86_64"), (build.review_agent, "macos-arm64"),
                               (build.review_agent_universal, "macos-x86_64")):
            environment = {key: value for key, value in os.environ.items() if key != "R4X4_TEST_FIXTURE"}
            with self.subTest(platform=name), \
                    mock.patch.dict(os.environ, {**environment, "R4X4_SIMULATE_MAC": "1", "R4X5_SIMULATE_MAC": "1", "KEEP": "x"}, clear=True):
                self.call(function, name)
                envs = [env for _, env, _ in self.streams]
                tests = [env for args, env in self.run_envs if args[:4] == [sys.executable, "-B", "-m", "unittest"]]
                self.assertEqual((len(envs), len(tests)), (4 if name.startswith("linux-") else 3, 3))
                for env in envs + tests:
                    self.assertNotIn("R4X4_SIMULATE_MAC", env)
                    self.assertNotIn("R4X5_SIMULATE_MAC", env)
                    self.assertEqual(env["KEEP"], "x")
                want = str(self.received / "1" / "review_agent_contract") if name.startswith("linux-") else None
                self.assertEqual([env.get("R4X4_TEST_FIXTURE") for env in tests], [want] * 3)

    def test_linux_prepares_the_fixed_jq_mawk_and_gawk(self):
        update, install = ["sudo", "apt-get", "update"], ["sudo", "apt-get", "install", "-y", "jq", "libjq1", "mawk", "gawk"]
        # 初めから在る版が違うか、mawk か gawk が無ければ入れ直す。同じなら何も入れない。
        without, no_gawk = ({name: version for name, version in self.TOOLS.items() if name != gone} for gone in ("mawk", "gawk"))
        for found in ({}, without, no_gawk, {**self.TOOLS, "gawk": "1:5.2.1-2build3"}, {**self.TOOLS, "jq": "1.7.1-3build1"}, {**self.TOOLS, "mawk": "1.3.4.20200120-3.1"}):
            self.assertEqual(self.call(build.review_agent, "linux-x86_64", tools=(found, self.TOOLS))[:2], [update, install])
        self.assertFalse([call for call in self.call(build.review_agent, "linux-arm64") if call[0] == "sudo"])
        # 入れた後も版が違うか、mawk か gawk が無ければ、比較を始めずに止まる。
        for found in ({**self.TOOLS, "libjq1": "1.8.0-1"}, {**self.TOOLS, "mawk": "1.3.4.20200120-3.1"}, without, {**self.TOOLS, "gawk": "1:5.2.1-2build3"}, no_gawk):
            with self.assertRaisesRegex(ValueError, "jq・mawk・gawk の版が基準と違います"):
                self.call(build.review_agent, "linux-x86_64", tools=({}, found))
            self.assertEqual(self.streams, [])
        for function in (build.review_agent, build.review_agent_universal):
            self.call(function, "macos-arm64", tools=({},))
            self.tool_checks.assert_not_called()
        # 版の基準は、比較器と同じ値。版の無い行(消した包みの残り)は、入っていない物として読む。
        self.assertEqual(build.REVIEW_AGENT_TOOL_VERSIONS, self.TOOLS)
        source = (source_hash.ROOT / self.RUN_CHECKER).read_text(encoding="utf-8")
        for name, package in (("JQ_VERSION", "jq"), ("JQ_VERSION", "libjq1"), ("MAWK_VERSION", "mawk"), ("GAWK_VERSION", "gawk")):
            self.assertIn(f"\n{name} = '{build.REVIEW_AGENT_TOOL_VERSIONS[package]}'\n", source)
        with mock.patch.object(build.subprocess, "run", return_value=mock.Mock(stdout=b"jq 1.7.1-3ubuntu0.24.04.4\nlibjq1 \nmawk 1.3.4.20240123-1build1\n")):
            self.assertEqual(build.review_agent_tools(), {name: self.TOOLS[name] for name in ("jq", "mawk")})

    def test_linux_preparation_is_the_r4x1_one_and_allows_user_namespaces(self):
        allow = ["sudo", "sysctl", "-w", "kernel.apparmor_restrict_unprivileged_userns=0"]
        install = ["sudo", "apt-get", "install", "-y", *build.REVIEW_AGENT_LINUX_PACKAGES]
        self.assertEqual(set(build.IMPLEMENT_AGENT_LINUX_PACKAGES) - set(build.REVIEW_AGENT_LINUX_PACKAGES),
                         {"language-pack-fr", "language-pack-fr-base"})
        calls = self.call(build.review_agent, "linux-x86_64", missing=["strace"], restrict="1\n")
        self.assertEqual(calls[:3], [["sudo", "apt-get", "update"], install, allow])
        for name, restrict in (("linux-arm64", "0\n"), ("macos-arm64", "1\n")):
            with self.subTest(platform=name):
                calls = self.call(build.review_agent, name, restrict=restrict)
                self.assertFalse([call for call in calls if call[0] == "sudo"])
        # 入れた後も足りなければ、比較を始めずに止まる。
        with mock.patch.object(build, "target_config", return_value=("t", None)), \
                mock.patch.object(build, "implement_agent_missing", return_value=["cc"]), \
                mock.patch.object(build, "run"), mock.patch.object(build, "extract_build") as extract, \
                self.assertRaises(ValueError):
            build.review_agent("linux-x86_64", self.root / "downloads", self.root)
        extract.assert_not_called()

    def test_main_requires_platform_and_dispatches_the_two_commands(self):
        for command, called, other in (("review-agent", "review_agent", "review_agent_universal"),
                                       ("review-agent-universal", "review_agent_universal", "review_agent")):
            with self.subTest(command=command), mock.patch.object(build, "workspace", return_value=self.root), \
                    mock.patch.object(build, called) as target, mock.patch.object(build, other) as unused, \
                    mock.patch.object(build, "quality") as quality, mock.patch("sys.stderr"):
                with mock.patch.object(sys, "argv", ["build.py", command]), self.assertRaises(SystemExit) as stopped:
                    build.main()
                self.assertEqual(stopped.exception.code, 2)
                target.assert_not_called()
                with mock.patch.object(sys, "argv", ["build.py", command, "--platform", "macos-arm64"]):
                    self.assertEqual(build.main(), 0)
                    target.assert_called_once_with("macos-arm64", self.root / "downloads", self.root)
                    target.side_effect = subprocess.CalledProcessError(1, "R4X-4")
                    self.assertEqual(build.main(), 1)
                unused.assert_not_called()
                quality.assert_not_called()

    def test_quality_runs_the_example_tests_and_the_fixture_is_not_distributed(self):
        with mock.patch.object(build, "build_environment", return_value={}), \
                mock.patch.object(build, "run", side_effect=lambda args, *, env=None, capture=False: "" if capture else None) as run:
            build.quality("linux-x86_64", self.root)
        self.assertIn(["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "review_agent_contract", "--",
                       "--skip", "environment_guard::", "--skip", "host_check::"], [call.args[0] for call in run.call_args_list])
        for names in (build.CI_BINARIES, build.EXAMPLES, build.UNIVERSAL_FILES):
            self.assertIn("review_agent_contract", names)
        for number in (1, 2):
            self.assertIn(f"{number}/review_agent_contract", build.BUILD_FILES)
        self.assertFalse(any("review_agent" in path for path in make_dist.BINARY_PATHS))

    def test_workflow_has_the_two_required_jobs_like_the_r4x1_jobs(self):
        jobs = self.document["jobs"]
        self.assertEqual(check_workflow.check_native_required(self.document), [])
        self.assertEqual(check_workflow.check_document(self.document), [])
        for name, model in (("review-agent", "implement-agent"), ("review-agent-universal", "implement-agent-universal")):
            with self.subTest(job=name):
                job = jobs[name]
                self.assertEqual(job["timeout-minutes"], check_workflow.R4X4_TIMEOUTS[name])
                # 機種・needs・権限・Action の固定・準備は、R4X-1 のジョブと同じ(違うのは上限と最後の工程だけ)。
                self.assertEqual({**job, "timeout-minutes": 0, "steps": job["steps"][:-1]},
                                 {**jobs[model], "timeout-minutes": 0, "steps": jobs[model]["steps"][:-1]})
                self.assertEqual(job["steps"][-1]["run"], f"python3 -B native/ci/build.py {name} --platform '${{{{ matrix.platform }}}}'")
                self.assertIn(name, jobs["distribution"]["needs"])
                self.assertIn(name, check_workflow.REQUIRED_NATIVE_JOBS)
                self.assertEqual(check_workflow.native_build_command(f"python3 -B native/ci/build.py {name} --platform x"), name)
        self.assertIsNone(check_workflow.native_build_command("python3 -B native/ci/build.py review-agents"))

    def test_checker_rejects_removed_jobs_limits_and_preparation(self):
        for name in ("review-agent", "review-agent-universal"):
            for change in ("removed", "no-limit", "limit", "python", "needs", "step", "platform", "permissions"):
                changed = copy.deepcopy(self.document)
                target = changed["jobs"][name]
                if change == "removed":
                    del changed["jobs"][name]
                elif change == "no-limit":
                    del target["timeout-minutes"]
                elif change == "limit":
                    target["timeout-minutes"] += 1
                elif change == "python":
                    target["steps"].pop(2)
                elif change == "needs":
                    target["needs"] = "policy"
                elif change == "step":
                    target["steps"].pop()
                elif change == "platform":
                    target["strategy"]["matrix"]["include"].pop()
                else:
                    target["permissions"] = {"contents": "write"}
                with self.subTest(job=name, change=change):
                    self.assertTrue(check_workflow.check_document(changed) + check_workflow.check_native_required(changed))


class R4JConnectionTests(TempCase):
    """R4J(#498)の比較を、build ではなくジョブ r4j(build.py r4j)で流す(2026-11-12 12:59 の決定)。"""

    R4J_RUN = "python3 -B native/ci/build.py r4j --platform '${{ matrix.platform }}'"

    def setUp(self):
        super().setUp()
        self.document = opened_workflow()

    def r4j_calls(self, rustc="rustc 1.99.1 (0123456789 2026-10-01)", implementation="CPython", version="3.10.11",
                  failure=None):
        """build.r4j を、道具の呼出しを控えて動かす。戻り値は (呼んだコマンドと環境の列, 起きた例外か None)。"""
        commands = []

        def run(args, *, env=None, capture=False):
            commands.append((list(args), env))
            if args[:2] == ["rustc", "--version"]:
                return rustc
            if failure is not None:
                raise failure
            return "" if capture else None
        error = None
        with mock.patch.object(build, "target_config", return_value=("test-target", None)) as target, \
                mock.patch.object(build, "build_environment", return_value={"LC_ALL": "C"}), \
                mock.patch.object(build.platform, "python_implementation", return_value=implementation), \
                mock.patch.object(build.platform, "python_version", return_value=version), \
                mock.patch.object(build, "run", side_effect=run):
            try:
                build.r4j("linux-x86_64", self.root)
            except (ValueError, subprocess.CalledProcessError) as exc:
                error = exc
        target.assert_called_once_with("linux-x86_64")
        return commands, error

    def test_r4j_checks_rust_and_python_then_runs_the_comparison_with_that_python(self):
        commands, error = self.r4j_calls()
        self.assertIsNone(error)
        self.assertEqual([command for command, _ in commands],
                         [["rustc", "--version"],
                          ["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--test", "issue_body", "--",
                           "--r4j-compare"]])
        self.assertEqual(commands[1][1], {"LC_ALL": "C", "R4J_PYTHON": sys.executable})

    def test_r4j_stops_before_the_comparison_for_wrong_rust_or_python(self):
        for changes in ({"rustc": "rustc 1.99.0 (0123456789 2026-09-01)"}, {"rustc": "rustc 1.99.10 (x)"},
                        {"version": "3.10.12"}, {"version": "3.11.4"}, {"implementation": "PyPy"}):
            with self.subTest(changes=changes):
                commands, error = self.r4j_calls(**changes)
                self.assertIsInstance(error, ValueError)
                # 版を確かめる rustc --version のほかは何も呼ばない(比較の cargo test を呼ばない)。
                self.assertEqual([command for command, _ in commands], [["rustc", "--version"]])

    def test_r4j_comparison_failure_is_fatal(self):
        commands, error = self.r4j_calls(failure=subprocess.CalledProcessError(101, "cargo test"))
        self.assertIsInstance(error, subprocess.CalledProcessError)
        self.assertEqual(commands[-1][0][-1], "--r4j-compare")

    def test_main_requires_platform_and_dispatches_r4j(self):
        with mock.patch.object(sys, "argv", ["build.py", "r4j"]), mock.patch.object(build, "r4j") as r4j, \
                mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            build.main()
        r4j.assert_not_called()
        for platform_name in build.TARGETS:
            with mock.patch.object(sys, "argv", ["build.py", "r4j", "--platform", platform_name]), \
                    mock.patch.object(build, "workspace", return_value=self.root), \
                    mock.patch.object(build, "quality") as quality, mock.patch.object(build, "reproduce") as reproduce, \
                    mock.patch.object(build, "r4j") as r4j:
                self.assertEqual(build.main(), 0)
                r4j.assert_called_once_with(platform_name, self.root)
                quality.assert_not_called()
                reproduce.assert_not_called()
                r4j.side_effect = subprocess.CalledProcessError(101, "cargo test")
                with mock.patch("sys.stderr"):
                    self.assertEqual(build.main(), 1)

    def test_build_runs_plain_cargo_test_without_the_comparison(self):
        # build の cargo test --locked は、比較の引数を渡さない(issue_body は流していないことを 1 行出すだけ)。
        # quality はほかの担当の手順(例: R4R の r4r_map)で出力を受け取って書くので、受け取るときは空の文字列を返す。
        with mock.patch.object(build, "build_environment", return_value={}), \
                mock.patch.object(build, "run", side_effect=lambda args, *, env=None, capture=False: "" if capture else None) \
                as run:
            build.quality("linux-x86_64", self.root)
        commands = [call.args[0] for call in run.call_args_list]
        self.assertIn(["cargo", "test", "--locked", "--no-fail-fast"], commands)
        self.assertFalse(any("--r4j-compare" in command for command in commands))
        for job in ("build", "verify-universal", "combine", "distribution"):
            self.assertFalse(any(check_workflow.native_build_command(step.get("run")) == "r4j"
                                 for step in self.document["jobs"][job]["steps"]))

    def test_workflow_runs_r4j_in_its_own_job_after_build_on_four_machines(self):
        jobs = self.document["jobs"]
        self.assertEqual(check_workflow.check_document(self.document), [])
        job = jobs["r4j"]
        self.assertEqual(job["needs"], "build")
        self.assertEqual(job["strategy"], jobs["build"]["strategy"])
        self.assertEqual(job["strategy"]["fail-fast"], False)
        self.assertEqual([row["platform"] for row in job["strategy"]["matrix"]["include"]], list(build.TARGETS))
        self.assertEqual(job["runs-on"], "${{ matrix.runner }}")
        self.assertEqual(job["timeout-minutes"], 30)
        # checkout・最初の検査・Python 3.10.11 は build と同じ。Rust の用意は build と同じ prepare。
        self.assertEqual(job["steps"][:3], jobs["build"]["steps"][:3])
        self.assertEqual(job["steps"][3]["run"], "python3 -B native/ci/build.py prepare --platform '${{ matrix.platform }}'")
        self.assertEqual(job["steps"][-1]["run"], self.R4J_RUN)
        self.assertEqual(len(job["steps"]), 5)
        self.assertIn("r4j", jobs["distribution"]["needs"])
        # 足すだけ(既存のジョブの後ろ)。ほかの担当が後ろにジョブを足しても通るよう、最後であることは求めない。
        self.assertGreater(list(jobs).index("r4j"), list(jobs).index("distribution"))

    def test_check_workflow_knows_the_r4j_operation(self):
        prefix = "python3 -B native/ci/build.py "
        self.assertEqual(check_workflow.native_build_command(prefix + "r4j --platform linux-x86_64"), "r4j")
        self.assertEqual(check_workflow.native_build_command(prefix + "r4j"), "r4j")
        for command in ("r4jx", "r4j-", "r4j_compare", "R4J"):
            with self.subTest(command=command):
                self.assertIsNone(check_workflow.native_build_command(prefix + command))

    def test_check_workflow_requires_the_r4j_timeout_python_and_command_form(self):
        for renamed in (False, True):
            base = copy.deepcopy(self.document)
            key = "r4j"
            if renamed:
                # ほかの担当のジョブの名前と重ならない名前にする。
                key = "r4j-renamed-for-test"
                self.assertNotIn(key, base["jobs"])
                base["jobs"][key] = base["jobs"].pop("r4j")
            self.assertEqual(check_workflow.check_document(base), [])
            for value in (None, 0, 15, 29, 31, 60, "30", True):
                changed = copy.deepcopy(base)
                if value is None:
                    changed["jobs"][key].pop("timeout-minutes")
                else:
                    changed["jobs"][key]["timeout-minutes"] = value
                with self.subTest(renamed=renamed, value=value):
                    self.assertTrue(any("timeout-minutes は 30" in error
                                        for error in check_workflow.check_document(changed)))
        for mutation in ("remove", "late", "early", "version"):
            changed = copy.deepcopy(self.document)
            steps = changed["jobs"]["r4j"]["steps"]
            if mutation == "remove":
                steps.pop(2)
            elif mutation == "late":
                steps.append(steps.pop(2))
            elif mutation == "early":
                steps.insert(1, steps.pop(2))
            else:
                steps[2]["with"]["python-version"] = "3.10.12"
            with self.subTest(mutation=mutation):
                self.assertTrue(check_workflow.check_document(changed))
        for arguments in ("--platform linux-x86_64 r4j", "--downloads downloads r4j", "-- r4j"):
            changed = copy.deepcopy(self.document)
            changed["jobs"]["r4j"]["steps"][-1]["run"] = "python3 -B native/ci/build.py " + arguments
            with self.subTest(arguments=arguments):
                self.assertTrue(any("コマンド名をオプションより先" in error
                                    for error in check_workflow.check_document(changed)))
        # build の枠の中で比較を流す形は、上限が合わないので拒む。
        changed = copy.deepcopy(self.document)
        changed["jobs"]["build"]["steps"].append({"run": self.R4J_RUN})
        self.assertTrue(any("timeout-minutes は 30" in error for error in check_workflow.check_document(changed)))

    # check_workflow.py の r4j の 4 つの行(どれも既存の行を書き換えない、r4j だけの行)。
    R4J_LINES = {
        "names": 'r" (r4j)(?: |$)", command)',
        "jobs": '    "r4j",\n',
        "timeouts": 'native_timeouts.update({"r4j": 30})',
        "comparisons": "in R4J_OPERATIONS]",
    }

    def without_r4j(self, which):
        """check_workflow.py から r4j の 1 つの行だけを除いた版(その行が欠けたときに何が起きるかを見る)。"""
        import types
        path = Path(check_workflow.__file__)
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        marker = self.R4J_LINES[which]
        found = [index for index, line in enumerate(lines) if marker.rstrip("\n") in line
                 and (which != "jobs" or line == marker)]
        self.assertEqual(len(found), 1, (which, found))
        index = found[0]
        if which == "comparisons":
            # comparison_indices += [... の 2 行(続きの行に目印がある)。
            self.assertIn("comparison_indices +=", lines[index - 1])
            del lines[index - 1:index + 1]
        else:
            del lines[index]
        module = types.ModuleType("check_workflow_without_r4j")
        module.__file__ = str(path)
        exec(compile("".join(lines), str(path), "exec"), module.__dict__)
        return module

    def test_each_r4j_line_in_check_workflow_is_needed(self):
        # 操作の名前に r4j が無いと、ジョブ r4j の手順を正しい形の build.py として読めず、実際のワークフローが不合格。
        names = self.without_r4j("names")
        self.assertTrue(any("コマンド名をオプションより先" in error for error in names.check_document(self.document)))
        # 必須のジョブに r4j が無いと、ジョブ r4j を消したワークフローを通してしまう(実際の check_workflow.py は拒む)。
        jobs = self.without_r4j("jobs")
        changed = copy.deepcopy(self.document)
        changed["jobs"].pop("r4j")
        self.assertNotIn("必須のジョブがありません: r4j", jobs.check_native_required(changed))
        self.assertIn("必須のジョブがありません: r4j", check_workflow.check_native_required(changed))
        # 上限の表に r4j が無いと、上限の違うジョブ r4j を通してしまう。
        timeouts = self.without_r4j("timeouts")
        changed = copy.deepcopy(self.document)
        changed["jobs"]["r4j"]["timeout-minutes"] = 60
        self.assertEqual(timeouts.check_document(changed), [])
        self.assertTrue(check_workflow.check_document(changed))
        # 比較の操作に r4j が無いと、Python 3.10.11 を用意しないジョブ r4j を通してしまう。
        comparisons = self.without_r4j("comparisons")
        changed = copy.deepcopy(self.document)
        changed["jobs"]["r4j"]["steps"].pop(2)
        self.assertEqual(comparisons.check_document(changed), [])
        self.assertTrue(check_workflow.check_document(changed))

    def test_r4j_lines_do_not_touch_the_r4u_lines(self):
        # r4j は r4u の行に書き足さない(R4U_ENTRIES の目印の行が 1 つずつのまま)。
        source = Path(check_workflow.__file__).read_text(encoding="utf-8")
        for marker, _ in R4UConnectionTests.R4U_ENTRIES.values():
            line = next(line for line in source.splitlines() if marker in line)
            self.assertNotIn("r4j", line)
        self.assertEqual(build.R4J_LEGACY_PYTHON, "3.10.11")



class R4KConnectionTests(TempCase):
    """R4K(#588)の検査専用入口 implementer_choice_contract の CI への接続。比較は別のジョブ r4k(build の後・4 機種)と
    r4k-universal(combine の後・Mac 2 機種)で流す(2026-11-12 12:59 の決定)。比較は #516 の形で 1 回目のビルドだけ。"""

    UNIT = ["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "implementer_choice_contract", "--",
            *[argument for module in build.R4K_IMPORTED_SKIPS for argument in ("--skip", module)]]

    def setUp(self):
        super().setUp()
        self.document = opened_workflow()

    def test_quality_runs_the_example_unit_tests_and_failure_is_fatal(self):
        def run(args, *, env=None, capture=False):
            commands.append(list(args))
            if failing and list(args) == self.UNIT:
                raise subprocess.CalledProcessError(101, args)
            return "" if capture else None
        for failing in (False, True):
            commands = []
            with self.subTest(failing=failing), mock.patch.object(build, "build_environment", return_value={}), \
                    mock.patch.object(build, "run", side_effect=run):
                if failing:
                    with self.assertRaises(subprocess.CalledProcessError):
                        build.quality("linux-x86_64", self.root)
                else:
                    build.quality("linux-x86_64", self.root)
            self.assertEqual(commands.count(self.UNIT), 1)
            # 旧版との比較は、build の品質の工程では流さない。
            self.assertFalse(any("check_implementer_choice.py" in str(part) for command in commands for part in command))

    def test_skipped_modules_are_the_imported_ones_only(self):
        # 自分の部品(implementer_choice)の検査は外さない。
        self.assertIn("environment_guard::", build.R4K_IMPORTED_SKIPS)
        self.assertTrue(all(module.endswith("::") for module in build.R4K_IMPORTED_SKIPS))
        self.assertFalse(any(module.rstrip(":") in "implementer_choice" for module in build.R4K_IMPORTED_SKIPS))

    def test_probe_runs_the_whole_comparison_once_and_failure_is_fatal(self):
        fixture = self.root / "implementer_choice_contract"
        with mock.patch.object(build, "run") as run:
            build.r4k_probe(fixture)
        # 旧版を動かす Python は、この Python(CI の setup-python の 3.10.11)。範囲を狭める引数(--group・--only)は渡さない。
        run.assert_called_once_with([sys.executable, "-B", source_hash.ROOT / "native/ci/check_implementer_choice.py",
                                     "--fixture", fixture], timeout=build.R4K_TIMEOUT)
        for error in (subprocess.CalledProcessError(1, "R4K"), subprocess.TimeoutExpired("R4K", 1)):
            with mock.patch.object(build, "run", side_effect=error), self.assertRaises(type(error)):
                build.r4k_probe(fixture)

    def test_job_timeouts_leave_room_for_one_comparison_plus_preparation(self):
        # 比較の上限 × 回数(1 回。#516)+ 準備 + 余裕 = ジョブの上限(式は build.py の R4K_TIMEOUT の横)。
        self.assertEqual(check_workflow.R4K_TIMEOUTS, {"r4k": 15, "r4k-universal": 15})
        for minutes in check_workflow.R4K_TIMEOUTS.values():
            self.assertEqual(build.R4K_TIMEOUT / 60 * 1 + build.R4K_PREPARE_MINUTES + build.R4K_SPARE_MINUTES, minutes)

    def test_build_job_prepares_checks_same_builds_and_compares_only_the_first(self):
        folder = self.root / "folder"
        same = ["cmp", folder / "1" / "implementer_choice_contract", folder / "2" / "implementer_choice_contract"]
        for name in build.TARGETS:
            events = []
            with self.subTest(platform=name), \
                    mock.patch.object(build, "target_config", side_effect=lambda value: events.append(("prepare", value))), \
                    mock.patch.object(build, "extract_build",
                                      side_effect=lambda value, *rest: events.append(("extract", value)) or (folder, {})), \
                    mock.patch.object(build, "run", side_effect=lambda args: events.append(("run", args))), \
                    mock.patch.object(build, "r4k_probe", side_effect=lambda value: events.append(("probe", value))):
                build.r4k(name, self.root, self.root)
            self.assertEqual(events, [("prepare", name), ("extract", name), ("run", same),
                                      ("probe", folder / "1" / "implementer_choice_contract")])
        # 2 本が違えば、比較せずに止まる。
        with mock.patch.object(build, "target_config"), mock.patch.object(build, "extract_build", return_value=(folder, {})), \
                mock.patch.object(build, "run", side_effect=subprocess.CalledProcessError(1, "cmp")), \
                mock.patch.object(build, "r4k_probe") as probe, self.assertRaises(subprocess.CalledProcessError):
            build.r4k("linux-x86_64", self.root, self.root)
        probe.assert_not_called()

    def test_universal_checks_signature_and_cpus_then_compares_on_both_macs(self):
        fixture = self.root / "implementer_choice_contract"
        for name in ("macos-x86_64", "macos-arm64"):
            commands = []

            def run(args, *, env=None, capture=False):
                commands.append(list(args))
                return "x86_64 arm64" if capture else None
            with self.subTest(name=name), mock.patch.object(build, "target_config") as prepare, \
                    mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                    mock.patch.object(build, "run", side_effect=run), mock.patch.object(build, "r4k_probe") as probe:
                build.r4k_universal(name, self.root, self.root)
            prepare.assert_called_once_with(name)
            self.assertEqual(commands, [["codesign", "--verify", "--strict", "--verbose=2", fixture], ["lipo", "-archs", fixture]])
            probe.assert_called_once_with(fixture)
        for archs in ("arm64", "x86_64", ""):
            with self.subTest(archs=archs), mock.patch.object(build, "target_config"), \
                    mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                    mock.patch.object(build, "run", side_effect=lambda args, *, env=None, capture=False: archs if capture else None), \
                    mock.patch.object(build, "r4k_probe") as probe, self.assertRaises(ValueError):
                build.r4k_universal("macos-arm64", self.root, self.root)
            probe.assert_not_called()
        # 署名が合わなければ、比較せずに止まる。
        with mock.patch.object(build, "target_config"), mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                mock.patch.object(build, "run", side_effect=subprocess.CalledProcessError(1, "codesign")), \
                mock.patch.object(build, "r4k_probe") as probe, self.assertRaises(subprocess.CalledProcessError):
            build.r4k_universal("macos-arm64", self.root, self.root)
        probe.assert_not_called()
        for name in ("linux-x86_64", "linux-arm64"):
            with self.subTest(name=name), mock.patch.object(build, "extract_universal") as extracted, \
                    mock.patch.object(build, "target_config") as prepare, self.assertRaises(ValueError):
                build.r4k_universal(name, self.root, self.root)
            extracted.assert_not_called()
            prepare.assert_not_called()

    def test_main_dispatches_requires_a_platform_and_failure_is_fatal(self):
        for command, function in (("r4k", "r4k"), ("r4k-universal", "r4k_universal")):
            with self.subTest(command=command):
                with mock.patch.object(sys, "argv", ["build.py", command, "--platform", "macos-arm64"]), \
                        mock.patch.object(build, "workspace", return_value=self.root), mock.patch("sys.stderr"), \
                        mock.patch.object(build, function) as called:
                    self.assertEqual(build.main(), 0)
                    called.assert_called_once_with("macos-arm64", self.root / "downloads", self.root)
                    for error in (subprocess.CalledProcessError(1, "R4K"), subprocess.TimeoutExpired("R4K", 1)):
                        called.side_effect = error
                        self.assertEqual(build.main(), 1)
                with mock.patch.object(sys, "argv", ["build.py", command]), mock.patch.object(build, function) as called, \
                        mock.patch("sys.stderr"), self.assertRaises(SystemExit):
                    build.main()
                called.assert_not_called()

    def test_build_and_verify_universal_do_not_run_the_r4k_comparison(self):
        for command in ("build", "reproduce"):
            with self.subTest(command=command), mock.patch.object(sys, "argv", ["build.py", command, "--platform", "linux-x86_64"]), \
                    mock.patch.object(build, "workspace", return_value=self.root), mock.patch.object(build, "quality"), \
                    mock.patch.object(build, "reproduce", return_value=self.root), mock.patch.object(build, "pack_tar") as pack, \
                    mock.patch.object(build, "probe"), mock.patch.object(build, "r4b_probe"), mock.patch.object(build, "r4r_probe"), \
                    mock.patch.object(build, "loop_state_probe"), mock.patch.object(build, "r4k_probe") as check:
                self.assertEqual(build.main(), 0)
            check.assert_not_called()
            # r4k のジョブが cmp で比べるので、tar には 2 回分を入れる。
            self.assertIn("1/implementer_choice_contract", pack.call_args.args[2])
            self.assertIn("2/implementer_choice_contract", pack.call_args.args[2])
        with mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                mock.patch.object(build, "run", return_value="arm64 x86_64"), mock.patch.object(build, "probe"), \
                mock.patch.object(build, "r4b_probe"), mock.patch.object(build, "r4r_probe"), \
                mock.patch.object(build, "loop_state_probe"), mock.patch.object(build, "r4k_probe") as check:
            build.verify_universal(self.root, self.root)
        check.assert_not_called()

    def test_workflow_runs_r4k_in_two_separate_required_jobs(self):
        jobs = self.document["jobs"]
        self.assertEqual(check_workflow.check_document(self.document), [])
        self.assertEqual(check_workflow.check_native_required(self.document), [])
        # build と verify-universal の上限は変えない(比較を入れないので)。
        self.assertEqual((jobs["build"]["timeout-minutes"], jobs["verify-universal"]["timeout-minutes"]), (20, 60))
        expected = {
            "r4k": ("build", jobs["build"]["strategy"], "native-build-${{ matrix.platform }}"),
            "r4k-universal": ("combine", jobs["verify-universal"]["strategy"], "native-universal"),
        }
        for name, (needs, strategy, artifact) in expected.items():
            with self.subTest(job=name):
                job = jobs[name]
                steps = job["steps"]
                self.assertIn(name, check_workflow.REQUIRED_NATIVE_JOBS)
                self.assertEqual((job["needs"], job["strategy"], job["runs-on"]), (needs, strategy, "${{ matrix.runner }}"))
                self.assertEqual(job["timeout-minutes"], check_workflow.R4K_TIMEOUTS[name])
                # checkout・最初の検査・Python 3.10.11 は build と同じ。
                self.assertEqual(steps[:3], jobs["build"]["steps"][:3])
                self.assertEqual(steps[2]["with"], {"python-version": "3.10.11"})
                self.assertEqual(steps[3]["run"], "python3 -B native/ci/build.py prepare --platform '${{ matrix.platform }}'")
                self.assertEqual(steps[4]["with"], {"name": artifact, "path": "${{ runner.temp }}/native-ci/downloads",
                                                    "merge-multiple": True})
                self.assertEqual(steps[5]["run"], f"python3 -B native/ci/build.py {name} --platform '${{{{ matrix.platform }}}}'")
                self.assertEqual(len(steps), 6)
                callers = [key for key, value in jobs.items()
                           if any(check_workflow.native_build_command(step.get("run")) == name for step in value["steps"])]
                self.assertEqual(callers, [name])
                # 配る物の組み立て(distribution)は、R4K の比較も待つ(#603)。
                self.assertIn(name, jobs["distribution"]["needs"])
        self.assertEqual({row["platform"] for row in jobs["r4k"]["strategy"]["matrix"]["include"]}, set(build.TARGETS))
        self.assertEqual({row["platform"] for row in jobs["r4k-universal"]["strategy"]["matrix"]["include"]},
                         set(build.R4K_UNIVERSAL_PLATFORMS))

    def test_checker_rejects_wrong_timeouts_missing_python_missing_jobs_and_wrong_platforms(self):
        for name in ("r4k", "r4k-universal"):
            limit = check_workflow.R4K_TIMEOUTS[name]

            def broken(change):
                changed = copy.deepcopy(self.document)
                change(changed["jobs"])
                return changed
            document_changes = {
                "timeout-missing": lambda jobs: jobs[name].pop("timeout-minutes"),
                "timeout-short": lambda jobs: jobs[name].update({"timeout-minutes": limit - 1}),
                "timeout-long": lambda jobs: jobs[name].update({"timeout-minutes": limit + 1}),
                "timeout-text": lambda jobs: jobs[name].update({"timeout-minutes": str(limit)}),
                "python-missing": lambda jobs: jobs[name]["steps"].pop(2),
                "python-late": lambda jobs: jobs[name]["steps"].append(jobs[name]["steps"].pop(2)),
                "python-version": lambda jobs: jobs[name]["steps"][2]["with"].update({"python-version": "3.10.12"}),
                "option-first": lambda jobs: jobs[name]["steps"][-1].update(
                    {"run": "python3 -B native/ci/build.py --platform '${{ matrix.platform }}' " + name}),
                # build の枠の中で比較を流す形は、上限が合わないので拒む。
                "in-build": lambda jobs: jobs["build"]["steps"].append(dict(jobs[name]["steps"][-1])),
            }
            required_changes = {
                "job-missing": lambda jobs: jobs.pop(name),
                "step-missing": lambda jobs: jobs[name]["steps"].pop(),
                "platform": lambda jobs: jobs[name]["strategy"]["matrix"]["include"].pop(),
                "needs": lambda jobs: jobs[name].update({"needs": "policy"}),
            }
            for label, change in document_changes.items():
                with self.subTest(name=name, change=label):
                    self.assertTrue(check_workflow.check_document(broken(change)))
            for label, change in required_changes.items():
                with self.subTest(name=name, change=label):
                    self.assertTrue(check_workflow.check_native_required(broken(change)))
        prefix = "python3 -B native/ci/build.py "
        for command, expected in (("r4k", "r4k"), ("r4k-universal", "r4k-universal"), ("r4k --platform x", "r4k"),
                                  ("r4kx", None), ("r4k-", None), ("r4k_universal", None), ("R4K", None)):
            with self.subTest(command=command):
                self.assertEqual(check_workflow.native_build_command(prefix + command), expected)

    def test_example_is_built_twice_but_never_distributed(self):
        self.assertIn("implementer_choice_contract", build.EXAMPLES)
        self.assertIn("implementer_choice_contract", build.CI_BINARIES)
        self.assertIn("implementer_choice_contract", build.UNIVERSAL_FILES)
        self.assertFalse(any("implementer_choice" in path or "r4k" in path for path in make_dist.BINARY_PATHS))


class R4QConnectionTests(TempCase):
    """R4Q(#494)の比較を、build ではなくジョブ r4q(build.py r4q)で流す(2026-11-12 12:59 の決定。Task 3.3)。"""

    R4Q_RUN = "python3 -B native/ci/build.py r4q --platform '${{ matrix.platform }}'"
    COMPARE = ["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--test", "r4q"]

    def setUp(self):
        super().setUp()
        self.document = opened_workflow()

    def report(self, implementation="CPython", version="3.10.11", digests=None, pidfd=True, call="成功"):
        """build.r4q_python_report が返す形(既定は基準どおりの Python)。"""
        return {"implementation": implementation, "version": version, "executable": "/py/bin/python3.10",
                "stdlib": "/py/lib/python3.10",
                "sha256": dict(build.R4Q_STDLIB_SHA256) if digests is None else digests,
                "pidfd": {"os.pidfd_open": pidfd, "signal.pidfd_send_signal": pidfd},
                "pidfd_call": call if pidfd else None,
                "strerror": {"105": "No message available on STREAM", "106": "Policy not found",
                             "107": "Unknown error: 107", "108": "Unknown error: 108"}}

    def r4q_calls(self, name="linux-x86_64", rustc="rustc 1.99.1 (0123456789 2026-10-01)", report=None,
                  given=None, failure=None, errno_header=None):
        """build.r4q を、道具の呼出しを控えて動かす。戻り値は (呼んだコマンドと環境の列, 出力, 起きた例外か None)。"""
        commands = []

        def run(args, *, env=None, capture=False):
            commands.append((list(args), env))
            if args[:2] == ["rustc", "--version"]:
                return rustc
            return "" if capture else None

        def compare(command, env):
            commands.append((list(command), env))
            if failure is not None:
                raise failure

        probed = []
        error = None
        environ = {key: value for key, value in os.environ.items() if key != "R4Q_PYTHON"}
        if given is not None:
            environ["R4Q_PYTHON"] = given
        output = io.StringIO()
        with mock.patch.object(build, "target_config", return_value=(build.TARGETS[name][0], None)) as target, \
                mock.patch.object(build, "build_environment", return_value={"LC_ALL": "C"}), \
                mock.patch.object(build, "r4q_python_report",
                                  side_effect=lambda python: probed.append(python) or (report or self.report())), \
                mock.patch.object(build, "r4q_mac_errno", return_value=errno_header or {
                    "sdk": "/sdk", "version": "15.5", "header": "/sdk/usr/include/sys/errno.h",
                    "lines": ["#define ELAST           106             /* Must be equal largest errno */"]}), \
                mock.patch.object(build, "run", side_effect=run), \
                mock.patch.object(build, "r4q_compare", side_effect=compare), \
                mock.patch.dict(os.environ, environ, clear=True), \
                contextlib.redirect_stdout(output):
            try:
                build.r4q(name, self.root)
            except (ValueError, subprocess.CalledProcessError) as exc:
                error = exc
        target.assert_called_once_with(name)
        return commands, output.getvalue(), probed, error

    def test_r4q_checks_rust_and_python_then_runs_the_comparison_with_that_python(self):
        for name in build.TARGETS:
            with self.subTest(name=name):
                commands, output, probed, error = self.r4q_calls(name)
                self.assertIsNone(error)
                musl = ["--target", build.TARGETS[name][0]] if name.startswith("linux-") else []
                self.assertEqual([command for command, _ in commands],
                                 [["rustc", "--version"], [*self.COMPARE, *musl, "--", "--r4q-compare"]])
                # CI は、この build.py を動かす Python(actions/setup-python の 3.10.11)を比べる。
                self.assertEqual(probed, [sys.executable])
                self.assertEqual(commands[1][1], {"LC_ALL": "C", "R4Q_PYTHON": sys.executable})
                self.assertIn("実装と版: CPython 3.10.11", output)
                self.assertIn(f"標準ライブラリの照合: {len(build.R4Q_STDLIB_SHA256)} 件中 "
                              f"{len(build.R4Q_STDLIB_SHA256)} 件が本家 3.10.11 と同じ", output)
                self.assertIn("自分への pidfd と signal 0: 成功", output)
                # Mac は ELAST の手がかり(os.strerror の 105〜108 と SDK の sys/errno.h の ELAST の行)も出す。
                mac = name.startswith("macos-")
                self.assertEqual("os.strerror(107): Unknown error: 107" in output, mac)
                self.assertEqual("ELAST の行: #define ELAST" in output, mac)
                self.assertEqual("SDK: 15.5(/sdk)" in output, mac)

    def test_r4q_python_can_be_given_as_an_absolute_path(self):
        # 作業機は、本家のソースから作った 3.10.11 を R4Q_PYTHON で渡す(build.py は別の Python で動かす)。
        commands, _, probed, error = self.r4q_calls(given="/opt/python-3.10.11/bin/python3.10")
        self.assertIsNone(error)
        self.assertEqual(probed, ["/opt/python-3.10.11/bin/python3.10"])
        self.assertEqual(commands[-1][1]["R4Q_PYTHON"], "/opt/python-3.10.11/bin/python3.10")
        commands, _, probed, error = self.r4q_calls(given="python3.10")
        self.assertIsInstance(error, ValueError)
        self.assertEqual(probed, [])

    def test_r4q_stops_before_the_comparison_for_wrong_rust_or_python(self):
        missing = dict(build.R4Q_STDLIB_SHA256, **{"argparse.py": None})
        changed = dict(build.R4Q_STDLIB_SHA256, **{"subprocess.py": "0" * 64})
        cases = [({"rustc": "rustc 1.99.0 (0123456789 2026-09-01)"}, "Rust"),
                 ({"rustc": "rustc 1.99.10 (x)"}, "Rust"),
                 ({"report": self.report(version="3.10.12")}, "3.10.12"),
                 ({"report": self.report(version="3.11.4")}, "3.11.4"),
                 ({"report": self.report(implementation="PyPy")}, "PyPy"),
                 ({"report": self.report(digests=missing)}, "argparse.py"),
                 ({"report": self.report(digests=changed)}, "subprocess.py"),
                 ({"report": self.report(pidfd=False)}, "pidfd"),
                 ({"report": self.report(call="PermissionError: [Errno 1] Operation not permitted")}, "pidfd")]
        for changes, word in cases:
            with self.subTest(changes=changes):
                commands, output, _, error = self.r4q_calls(**changes)
                self.assertIsInstance(error, ValueError)
                self.assertIn(word, str(error))
                # 比較の cargo test を呼ばない。
                self.assertFalse(any("--r4q-compare" in command for command, _ in commands))
        # 違う標準ライブラリのファイルは、名前と実際の SHA-256 をログに出す。
        _, output, _, _ = self.r4q_calls(report=self.report(digests=changed))
        self.assertIn("subprocess.py: 本家 3.10.11 と違う(sha256 " + "0" * 64 + ")", output)
        self.assertIn(f"{len(build.R4Q_STDLIB_SHA256)} 件中 {len(build.R4Q_STDLIB_SHA256) - 1} 件", output)

    def test_r4q_on_mac_needs_no_pidfd_and_only_logs_the_errno_header(self):
        for header in ({"error": "xcrun を使えない: [Errno 2] No such file or directory: 'xcrun'"},
                       {"sdk": "/sdk", "version": "15.5", "header": "/sdk/usr/include/sys/errno.h", "lines": []}):
            with self.subTest(header=header):
                commands, output, _, error = self.r4q_calls("macos-arm64", report=self.report(pidfd=False),
                                                            errno_header=header)
                self.assertIsNone(error)
                self.assertEqual(commands[-1][0][-1], "--r4q-compare")
                self.assertIn("pidfd: os.pidfd_open 無し・signal.pidfd_send_signal 無し", output)
                self.assertTrue("xcrun を使えない" in output or "ELAST の行が無い" in output)

    def test_r4q_comparison_failure_is_fatal(self):
        commands, _, _, error = self.r4q_calls(failure=subprocess.CalledProcessError(101, "cargo test"))
        self.assertIsInstance(error, subprocess.CalledProcessError)
        self.assertEqual(commands[-1][0][-1], "--r4q-compare")

    def test_r4q_compare_runs_in_native_with_its_own_time_limit(self):
        with mock.patch.object(build.subprocess, "run") as run, mock.patch("sys.stderr"):
            build.r4q_compare(["cargo", "test"], {"A": "1"})
        run.assert_called_once_with(["cargo", "test"], cwd=build.ROOT / "native", env={"A": "1"}, check=True,
                                    stdin=subprocess.DEVNULL, timeout=build.R4Q_TIMEOUT)
        # ジョブ r4q の上限(60 分)の中に収める。
        self.assertLess(build.R4Q_TIMEOUT, 60 * 60)

    def test_main_requires_platform_and_dispatches_r4q(self):
        with mock.patch.object(sys, "argv", ["build.py", "r4q"]), mock.patch.object(build, "r4q") as r4q, \
                mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            build.main()
        r4q.assert_not_called()
        for platform_name in build.TARGETS:
            with mock.patch.object(sys, "argv", ["build.py", "r4q", "--platform", platform_name]), \
                    mock.patch.object(build, "workspace", return_value=self.root), \
                    mock.patch.object(build, "quality") as quality, mock.patch.object(build, "reproduce") as reproduce, \
                    mock.patch.object(build, "r4u") as r4u, mock.patch.object(build, "r4q") as r4q:
                self.assertEqual(build.main(), 0)
                r4q.assert_called_once_with(platform_name, self.root)
                quality.assert_not_called()
                reproduce.assert_not_called()
                r4u.assert_not_called()
                r4q.side_effect = ValueError("R4Q の比較用の Python が基準と違います")
                with mock.patch("sys.stderr"):
                    self.assertEqual(build.main(), 1)

    def test_stdlib_table_holds_the_listed_files_of_the_design(self):
        table = build.R4Q_STDLIB_SHA256
        # 設計の 22:26 の項に名前のある標準ライブラリ。
        for name in ("argparse.py", "gettext.py", "shutil.py", "subprocess.py", "signal.py", "json/__init__.py",
                     "json/decoder.py", "json/encoder.py", "json/scanner.py", "secrets.py", "pathlib.py",
                     "posixpath.py", "genericpath.py", "os.py", "stat.py", "importlib/util.py", "ctypes/__init__.py",
                     # 機械ごとのファイルでなく、旧版の全部の起動で読み込まれる(sys.path と .pth を作る)。
                     "site.py", "_sitebuiltins.py"):
            self.assertIn(name, table)
        self.assertEqual(len(table), 66)
        for name, digest in table.items():
            with self.subTest(name=name):
                self.assertRegex(name, r"^[a-z_][a-z0-9_]*(/[a-z_][a-z0-9_]*)*\.py$")
                self.assertRegex(digest, r"^[0-9a-f]{64}$")
                # 機械ごとに作られるファイル(_sysconfigdata_* など)と site-packages は入れない。
                self.assertNotRegex(name, r"^_sysconfigdata|site-packages")
        # R4U の比較器の固定表と重なる 3 件は、同じ値(本家 3.10.11)。
        import check_r4u
        for name, digest in check_r4u.STDLIB_SHA256.items():
            self.assertEqual(table[name], digest)

    def test_probe_runs_with_the_running_python(self):
        # 調べは標準ライブラリだけで動く(作業機の 3.10.12 でも CI の 3.10.11 でも)。
        report = build.r4q_python_report(sys.executable)
        self.assertEqual(set(report), {"implementation", "version", "executable", "stdlib", "sha256", "pidfd",
                                       "pidfd_call", "strerror"})
        self.assertEqual(set(report["sha256"]), set(build.R4Q_STDLIB_SHA256))
        self.assertEqual(report["stdlib"], os.path.dirname(os.__file__))
        self.assertEqual(report["sha256"]["os.py"],
                         hashlib.sha256(Path(os.__file__).read_bytes()).hexdigest())
        self.assertEqual(list(report["strerror"]), ["105", "106", "107", "108"])
        self.assertEqual(report["pidfd"]["os.pidfd_open"], hasattr(os, "pidfd_open"))
        with self.assertRaises(ValueError):
            build.r4q_python_report(str(self.root / "no-such-python"))

    def test_mac_errno_reads_the_elast_lines_of_the_sdk(self):
        header = self.write("sdk/usr/include/sys/errno.h",
                            b"#define\tENOTCAPABLE\t107\n#define ELAST           107\t/* Must be equal largest errno */\n"
                            b"#if __DARWIN_C_LEVEL >= __DARWIN_C_FULL\n")
        replies = {"--show-sdk-path": str(self.root / "sdk"), "--show-sdk-version": "26.0"}
        with mock.patch.object(build, "run", side_effect=lambda args, *, env=None, capture=False: replies[args[1]]):
            found = build.r4q_mac_errno()
        self.assertEqual(found, {"sdk": str(self.root / "sdk"), "version": "26.0", "header": str(header),
                                 "lines": ["#define ELAST           107\t/* Must be equal largest errno */"]})
        with mock.patch.object(build, "run", side_effect=FileNotFoundError(2, "No such file or directory")):
            self.assertIn("error", build.r4q_mac_errno())
        replies["--show-sdk-path"] = str(self.root / "missing")
        with mock.patch.object(build, "run", side_effect=lambda args, *, env=None, capture=False: replies[args[1]]):
            self.assertIn("読めない", build.r4q_mac_errno()["error"])

    def test_build_runs_plain_cargo_test_without_the_r4q_comparison(self):
        with mock.patch.object(build, "build_environment", return_value={}), \
                mock.patch.object(build, "run", side_effect=lambda args, *, env=None, capture=False: "" if capture else None) \
                as run:
            build.quality("linux-x86_64", self.root)
        commands = [call.args[0] for call in run.call_args_list]
        self.assertIn(["cargo", "test", "--locked", "--no-fail-fast"], commands)
        self.assertFalse(any("--r4q-compare" in command for command in commands))
        for job in ("build", "verify-universal", "combine", "distribution", "r4u"):
            self.assertFalse(any(check_workflow.native_build_command(step.get("run")) == "r4q"
                                 for step in self.document["jobs"][job]["steps"]))

    def test_workflow_runs_r4q_in_its_own_job_after_build_on_four_machines(self):
        jobs = self.document["jobs"]
        self.assertEqual(check_workflow.check_document(self.document), [])
        job = jobs["r4q"]
        self.assertEqual(job["needs"], "build")
        self.assertEqual(job["strategy"], jobs["build"]["strategy"])
        self.assertEqual(job["strategy"]["fail-fast"], False)
        self.assertEqual([row["platform"] for row in job["strategy"]["matrix"]["include"]], list(build.TARGETS))
        self.assertEqual(job["runs-on"], "${{ matrix.runner }}")
        self.assertEqual(job["timeout-minutes"], 60)
        # checkout・最初の検査・Python 3.10.11 は build と同じ。Rust の用意は build と同じ prepare。
        self.assertEqual(job["steps"][:3], jobs["build"]["steps"][:3])
        self.assertEqual(job["steps"][3]["run"], "python3 -B native/ci/build.py prepare --platform '${{ matrix.platform }}'")
        self.assertEqual(job["steps"][-1]["run"], self.R4Q_RUN)
        self.assertEqual(len(job["steps"]), 5)
        self.assertIn("r4q", jobs["distribution"]["needs"])
        # 足すだけ(既存のジョブの後ろ)。build と verify-universal の上限は変えない(main の値のまま)。
        self.assertGreater(list(jobs).index("r4q"), list(jobs).index("r4u"))
        self.assertEqual(jobs["build"]["timeout-minutes"], 20)
        self.assertEqual(jobs["verify-universal"]["timeout-minutes"], 60)
        self.assertEqual(jobs["r4u"]["timeout-minutes"], 30)
        # 必須のジョブの一覧にも足す(ジョブ r4q が無くなれば check_native_required が拒む)。
        self.assertIn("r4q", check_workflow.REQUIRED_NATIVE_JOBS)
        self.assertEqual(check_workflow.check_native_required(self.document), [])
        changed = copy.deepcopy(self.document)
        del changed["jobs"]["r4q"]
        self.assertIn("必須のジョブがありません: r4q", check_workflow.check_native_required(changed))

    def test_check_workflow_knows_the_r4q_operation(self):
        prefix = "python3 -B native/ci/build.py "
        self.assertEqual(check_workflow.native_build_command(prefix + "r4q --platform linux-x86_64"), "r4q")
        self.assertEqual(check_workflow.native_build_command(prefix + "r4q"), "r4q")
        self.assertEqual(check_workflow.native_build_command(prefix + "r4u"), "r4u")
        for command in ("r4qx", "r4q-", "r4q_compare", "R4Q"):
            with self.subTest(command=command):
                self.assertIsNone(check_workflow.native_build_command(prefix + command))

    def test_check_workflow_requires_the_r4q_timeout_python_and_command_form(self):
        for renamed in (False, True):
            base = copy.deepcopy(self.document)
            key = "r4q"
            if renamed:
                key = "r4q-renamed-for-test"
                self.assertNotIn(key, base["jobs"])
                base["jobs"][key] = base["jobs"].pop("r4q")
            self.assertEqual(check_workflow.check_document(base), [])
            for value in (None, 0, 30, 59, 61, 120, "60", True):
                changed = copy.deepcopy(base)
                if value is None:
                    changed["jobs"][key].pop("timeout-minutes")
                else:
                    changed["jobs"][key]["timeout-minutes"] = value
                with self.subTest(renamed=renamed, value=value):
                    self.assertTrue(any("timeout-minutes は 60" in error
                                        for error in check_workflow.check_document(changed)))
        for mutation in ("remove", "late", "early", "version"):
            changed = copy.deepcopy(self.document)
            steps = changed["jobs"]["r4q"]["steps"]
            if mutation == "remove":
                steps.pop(2)
            elif mutation == "late":
                steps.append(steps.pop(2))
            elif mutation == "early":
                steps.insert(1, steps.pop(2))
            else:
                steps[2]["with"]["python-version"] = "3.10.12"
            with self.subTest(mutation=mutation):
                self.assertTrue(check_workflow.check_document(changed))
        for arguments in ("--platform linux-x86_64 r4q", "--downloads downloads r4q", "-- r4q"):
            changed = copy.deepcopy(self.document)
            changed["jobs"]["r4q"]["steps"][-1]["run"] = "python3 -B native/ci/build.py " + arguments
            with self.subTest(arguments=arguments):
                self.assertTrue(any("コマンド名をオプションより先" in error
                                    for error in check_workflow.check_document(changed)))
        # r4u の 30 分の枠や build の 20 分の枠の中で r4q を流す形は、上限が合わないので拒む。
        for job in ("r4u", "build"):
            changed = copy.deepcopy(self.document)
            changed["jobs"][job]["steps"].append({"run": self.R4Q_RUN})
            with self.subTest(job=job):
                self.assertTrue(any("timeout-minutes は 60" in error
                                    for error in check_workflow.check_document(changed)))

    # check_workflow.py に R4Q のために足した 3 つの行(どれも別の行。既存の目印の行は書き換えない)。
    R4Q_LINES = {
        "names": 'match = re.match(r"python3 -B native/ci/build[.]py (r4q)(?: |$)", command)',
        "timeouts": 'native_timeouts["r4q"] = 60',
        "comparisons": 'and native_build_command(step.get("run")) == "r4q"]',
    }

    def without_r4q(self, which):
        """check_workflow.py から R4Q の 1 つの行(とその文)を除いた版。"""
        import types
        path = Path(check_workflow.__file__)
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        found = [index for index, line in enumerate(lines) if self.R4Q_LINES[which] in line]
        self.assertEqual(len(found), 1, which)
        index = found[0]
        if which == "names":
            # `if match is None:` の中の 1 行だけの文なので、if ごと除く。
            self.assertIn("if match is None:", lines[index - 2])
            del lines[index - 2:index + 1]
        elif which == "comparisons":
            self.assertIn("comparison_indices +=", lines[index - 1])
            del lines[index - 1:index + 1]
        else:
            del lines[index]
        module = types.ModuleType("check_workflow_without_r4q")
        module.__file__ = str(path)
        exec(compile("".join(lines), str(path), "exec"), module.__dict__)
        return module

    def test_each_r4q_line_in_check_workflow_is_needed(self):
        names = self.without_r4q("names")
        self.assertTrue(any("コマンド名をオプションより先" in error for error in names.check_document(self.document)))
        timeouts = self.without_r4q("timeouts")
        changed = copy.deepcopy(self.document)
        changed["jobs"]["r4q"]["timeout-minutes"] = 30
        self.assertEqual(timeouts.check_document(changed), [])
        self.assertTrue(check_workflow.check_document(changed))
        comparisons = self.without_r4q("comparisons")
        changed = copy.deepcopy(self.document)
        changed["jobs"]["r4q"]["steps"].pop(2)
        self.assertEqual(comparisons.check_document(changed), [])
        self.assertTrue(check_workflow.check_document(changed))


class R4PConnectionTests(TempCase):
    """R4P(#601・#602)の検査入口 loop_permission_contract の CI への接続。比較は別のジョブ r4p・r4p-universal で流す。
    build に足したのは、example のビルドと単体検査(取り込んだ S2E・R4H・R4N の部品の単体検査を外す)と、
    文字の表の照らし合わせだけ。"""

    def test_quality_skips_the_imported_unit_tests_of_the_example(self):
        test = ["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "loop_permission_contract", "--",
                "--skip", "environment_guard::", "--skip", "host_check::", "--skip", "publish_guard::"]
        tables = [sys.executable, "-B", source_hash.ROOT / "native/ci/loop_permission_fixtures/gen_char_tables.py", "--check"]
        with mock.patch.object(build, "build_environment", return_value={}), mock.patch.object(build, "run", side_effect=lambda args, *, env=None, capture=False: "" if capture else None) as run:
            build.quality("linux-x86_64", self.root)
        commands = [call.args[0] for call in run.call_args_list]
        for command in (test, tables):
            self.assertEqual(commands.count(command), 1)

            def failing(args, *, env=None, capture=False, command=command):
                if list(args) == command:
                    raise subprocess.CalledProcessError(101, args)
                return "" if capture else None
            with self.subTest(command=command), mock.patch.object(build, "build_environment", return_value={}), \
                    mock.patch.object(build, "run", side_effect=failing), self.assertRaises(subprocess.CalledProcessError):
                build.quality("linux-x86_64", self.root)

    def test_probe_command_and_failure_is_fatal(self):
        fixture = self.root / "loop_permission_contract"
        with mock.patch.object(build, "run") as run:
            # 1 本目に 100 秒かかった形。2 本の合計が上限を超えないように、2 本目には残りだけを渡す。
            with mock.patch.object(build.time, "monotonic", side_effect=[1000, 1000, 1100]):
                build.r4p_probe(fixture)
        checkers = ("check_loop_permission.py", "check_loop_permission_git.py")
        commands = [[sys.executable, "-B", source_hash.ROOT / "native/ci" / checker, "--fixture", fixture] for checker in checkers]
        self.assertEqual([call.args[0] for call in run.call_args_list], commands)
        self.assertEqual([call.kwargs["timeout"] for call in run.call_args_list], [build.R4P_TIMEOUT, build.R4P_TIMEOUT - 100])
        for broken in commands:
            def failing(args, *, timeout, broken=broken):
                if args == broken:
                    raise subprocess.CalledProcessError(1, "comparison")
            with self.subTest(command=broken), mock.patch.object(build, "run", side_effect=failing), self.assertRaises(subprocess.CalledProcessError):
                build.r4p_probe(fixture)

    def fake_run(self, calls, *, fail=None, archs="arm64 x86_64"):
        def run(args, *, env=None, capture=False, timeout=1800):
            args = list(args)
            calls.append(args)
            if fail is not None and fail(args):
                raise subprocess.CalledProcessError(1, args)
            if args[0] == "lipo":
                return archs
            return "" if capture else None
        return run

    def call_r4p(self, function, name, calls, *, probe_error=None, same_error=None, **kwargs):
        """R4G の `call_r4g` と同じ形。`target_config`・2 本の一致・取り出し・比較を、呼ばれた順に `calls` へ記録する。"""
        received = self.root / "received"
        with mock.patch.object(build, "target_config", return_value=("test-target", None)) as config, \
                mock.patch.object(build, "extract_build", return_value=(received, {})) as extract, \
                mock.patch.object(build, "extract_universal", return_value=(received, {})) as universal, \
                mock.patch.object(build, "same_builds", side_effect=same_error) as same, \
                mock.patch.object(build, "r4p_probe", side_effect=probe_error) as probe, \
                mock.patch.object(build, "run", side_effect=self.fake_run(calls, **kwargs)):
            config.side_effect = lambda *a: calls.append(["target_config", *a]) or ("test-target", None)
            extract.side_effect = lambda *a: calls.append(["extract_build", *a]) or (received, {})
            universal.side_effect = lambda *a: calls.append(["extract_universal", *a]) or (received, {})
            same.side_effect = (lambda *a: calls.append(["same_builds", *a])) if same_error is None else same_error
            probe.side_effect = (lambda *a: calls.append(["r4p_probe", *a])) if probe_error is None else probe_error
            self.target_config, self.extract_build, self.extract_universal = config, extract, universal
            self.same_builds, self.probe = same, probe
            function(name, self.root / "downloads", self.root)
        return received

    def test_r4p_checks_the_two_builds_then_compares_the_first_on_all_four_platforms(self):
        for name in build.TARGETS:
            calls = []
            with self.subTest(platform=name):
                received = self.call_r4p(build.r4p, name, calls)
                # `target_config` が名前で 1 回・取り出し・2 本の一致・比較の順(比較は 2 本の一致の後)。
                self.target_config.assert_called_once_with(name)
                self.extract_universal.assert_not_called()
                self.assertEqual(calls, [["target_config", name], ["extract_build", name, self.root / "downloads", self.root],
                                         ["same_builds", received, "loop_permission_contract"],
                                         ["r4p_probe", received / "1" / "loop_permission_contract"]])

    def test_r4p_stops_when_the_builds_differ_and_passes_up_a_failed_comparison(self):
        for name in build.TARGETS:
            with self.subTest(platform=name, failure="same_builds"):
                calls = []
                with self.assertRaises(subprocess.CalledProcessError):
                    self.call_r4p(build.r4p, name, calls, same_error=subprocess.CalledProcessError(1, "cmp"))
                self.probe.assert_not_called()
            with self.subTest(platform=name, failure="comparison"):
                calls = []
                with self.assertRaises(subprocess.CalledProcessError):
                    self.call_r4p(build.r4p, name, calls, probe_error=subprocess.CalledProcessError(1, "R4P"))
                self.assertEqual(self.probe.call_count, 1)
                self.same_builds.assert_called_once()

    def test_verify_universal_checks_signature_and_cpus_of_the_loop_permission_example_without_comparing(self):
        # 署名後の Mac の実行物のすべて(`CI_BINARIES`)に codesign と lipo を当てる。`loop_permission_contract` だけを外す変異で落ちる(R4G の形)。
        with mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                mock.patch.object(build, "run", return_value="arm64 x86_64") as run, \
                mock.patch.object(build, "probe"), mock.patch.object(build, "r4b_probe"), \
                mock.patch.object(build, "r4r_probe"), mock.patch.object(build, "loop_state_probe"), \
                mock.patch.object(build, "r4p_probe") as check:
            build.verify_universal(self.root, self.root)
            check.assert_not_called()
        commands = [call.args[0] for call in run.call_args_list]
        self.assertIn(["codesign", "--verify", "--strict", "--verbose=2", self.root / "loop_permission_contract"], commands)
        self.assertIn(["lipo", "-archs", self.root / "loop_permission_contract"], commands)

    def test_r4p_and_r4p_universal_both_check_the_machine_before_anything_else(self):
        for function, name in ((build.r4p, "linux-x86_64"), (build.r4p_universal, "macos-arm64")):
            with self.subTest(function=function.__name__), mock.patch.object(build, "target_config") as prepare, \
                    mock.patch.object(build, "extract_build", return_value=(self.root, {})) as extract_build, \
                    mock.patch.object(build, "extract_universal", return_value=(self.root, {})) as extract_universal, \
                    mock.patch.object(build, "same_builds"), mock.patch.object(build, "r4p_probe"), mock.patch.object(build, "run", return_value="arm64 x86_64"):
                prepare.side_effect = KeyError("機種")
                with self.assertRaises(KeyError):
                    function(name, self.root, self.root)
                extract_build.assert_not_called()
                extract_universal.assert_not_called()

    def test_r4p_universal_checks_signature_and_cpus_then_compares_on_both_macs(self):
        for name in build.R4P_UNIVERSAL_PLATFORMS:
            calls = []
            with self.subTest(platform=name):
                received = self.call_r4p(build.r4p_universal, name, calls)
                fixture = received / "loop_permission_contract"
                self.target_config.assert_called_once_with(name)
                self.extract_build.assert_not_called()
                self.assertEqual(calls, [["target_config", name], ["extract_universal", self.root / "downloads", self.root],
                                         ["codesign", "--verify", "--strict", "--verbose=2", fixture], ["lipo", "-archs", fixture],
                                         ["r4p_probe", fixture]])
        self.assertEqual(set(build.R4P_UNIVERSAL_PLATFORMS), {"macos-x86_64", "macos-arm64"})

    def test_r4p_universal_rejects_linux_wrong_cpus_a_bad_signature_and_passes_up_a_failed_comparison(self):
        for name in ("linux-x86_64", "linux-arm64"):
            calls = []
            with self.subTest(platform=name), self.assertRaises(ValueError):
                self.call_r4p(build.r4p_universal, name, calls)
            self.assertEqual(calls, [])
        # CPU の食い違い(1 つだけ・向きが違う・空)は、比較を呼ばない。
        for label, archs in (("arm64 だけ", "arm64"), ("x86_64 だけ", "x86_64"), ("空", ""), ("余分", "arm64 x86_64 i386")):
            calls = []
            with self.subTest(label=label), self.assertRaises(ValueError):
                self.call_r4p(build.r4p_universal, "macos-x86_64", calls, archs=archs)
            self.probe.assert_not_called()
        calls = []
        with self.subTest(label="signature"), self.assertRaises(subprocess.CalledProcessError):
            self.call_r4p(build.r4p_universal, "macos-x86_64", calls, fail=lambda args: args[0] == "codesign")
        self.probe.assert_not_called()
        self.assertNotIn("lipo", [call[0] for call in calls])
        with self.subTest(label="comparison"), self.assertRaises(subprocess.CalledProcessError):
            self.call_r4p(build.r4p_universal, "macos-arm64", [], probe_error=subprocess.CalledProcessError(1, "R4P"))
        self.assertEqual(self.probe.call_count, 1)

    def test_job_timeouts_leave_room_for_the_inner_timeout_plus_preparation(self):
        # 比較器の内側の期限 < build.py の上限、build.py の上限 + 準備 < ジョブの上限(内側から先に効く)。
        self.assertEqual(build.R4P_TIMEOUT, 1080)
        self.assertEqual(check_workflow.R4P_TIMEOUTS, {"r4p": 25, "r4p-universal": 25})
        self.assertEqual(check_workflow.R4P_PREPARATION_MINUTES, 5)
        for name, limit in check_workflow.R4P_TIMEOUTS.items():
            with self.subTest(name=name):
                self.assertLess(build.R4P_TIMEOUT / 60 + check_workflow.R4P_PREPARATION_MINUTES, limit)
        for checker, passed in (("check_loop_permission.py", "'R4P: 合格' if fixed"), ("check_loop_permission_git.py", "'R4P-2: 合格' if fixed")):
            with self.subTest(checker=checker):
                source = (source_hash.ROOT / "native/ci" / checker).read_text(encoding="utf-8")
                inner = re.findall(r"^INNER_TIMEOUT = ([0-9]+)$", source, re.MULTILINE)
                self.assertEqual(len(inner), 1)
                self.assertLess(int(inner[0]), build.R4P_TIMEOUT)
                self.assertIn(passed, source)

    def test_the_probe_passes_no_partial_or_simulated_mode(self):
        # 一部だけ・別の種・Mac の模擬は合格に数えないので、ジョブは `--fixture` だけを渡す。
        for system in ("Linux", "Darwin"):
            with self.subTest(system=system), mock.patch.object(build.platform, "system", return_value=system), mock.patch.object(build, "run") as run:
                build.r4p_probe(self.root / "loop_permission_contract")
                options = [[value for value in call.args[0] if str(value).startswith("--")] for call in run.call_args_list]
                self.assertEqual(options, [["--fixture"], ["--fixture"]])

    def test_the_example_is_built_but_never_distributed(self):
        self.assertIn("loop_permission_contract", build.EXAMPLES)
        self.assertIn("loop_permission_contract", build.CI_BINARIES)
        self.assertFalse(any("loop_permission" in path for path in make_dist.BINARY_PATHS))

    def test_main_requires_platform_and_dispatches_the_two_commands(self):
        for command, called, other in (("r4p", "r4p", "r4p_universal"), ("r4p-universal", "r4p_universal", "r4p")):
            with self.subTest(command=command):
                # `--platform` が無ければ、終了コード 2 で、どの関数も呼ばれない。
                with mock.patch.object(sys, "argv", ["build.py", command]), mock.patch.object(build, "workspace", return_value=self.root), \
                        mock.patch.object(build, called) as target, mock.patch.object(build, other) as unused, \
                        mock.patch.object(build, "quality") as quality, mock.patch.object(build, "reproduce") as reproduce, \
                        mock.patch("sys.stderr"), self.assertRaises(SystemExit) as stopped:
                    build.main()
                self.assertEqual(stopped.exception.code, 2)
                for function in (target, unused, quality, reproduce):
                    function.assert_not_called()
                for platform_name in ("linux-x86_64", "macos-arm64"):
                    with mock.patch.object(sys, "argv", ["build.py", command, "--platform", platform_name]), mock.patch.object(build, "workspace", return_value=self.root), \
                            mock.patch.object(build, called) as target, mock.patch.object(build, other) as unused, \
                            mock.patch.object(build, "quality") as quality, mock.patch.object(build, "reproduce") as reproduce:
                        self.assertEqual(build.main(), 0)
                        target.assert_called_once_with(platform_name, self.root / "downloads", self.root)
                        unused.assert_not_called()
                        quality.assert_not_called()
                        reproduce.assert_not_called()
                        target.side_effect = subprocess.CalledProcessError(1, "R4P")
                        self.assertEqual(build.main(), 1)

    def test_build_and_verify_universal_do_not_run_the_r4p_comparison(self):
        for command in ("build", "reproduce"):
            for platform_name in build.TARGETS:
                with self.subTest(command=command, platform=platform_name), \
                        mock.patch.object(sys, "argv", ["build.py", command, "--platform", platform_name]), mock.patch.object(build, "workspace", return_value=self.root), \
                        mock.patch.object(build, "quality"), mock.patch.object(build, "reproduce", return_value=self.root), mock.patch.object(build, "pack_tar") as pack, \
                        mock.patch.object(build, "probe"), mock.patch.object(build, "r4b_probe"), mock.patch.object(build, "r4r_probe"), mock.patch.object(build, "loop_state_probe"), \
                        mock.patch.object(build, "r4p_probe") as check:
                    self.assertEqual(build.main(), 0)
                    check.assert_not_called()
                    # 比較のジョブが受け取るので、tar には 2 回分の loop_permission_contract を入れる。
                    self.assertIn("1/loop_permission_contract", pack.call_args.args[2])
                    self.assertIn("2/loop_permission_contract", pack.call_args.args[2])
        with mock.patch.object(build, "extract_universal", return_value=(self.root, {})), mock.patch.object(build, "run", return_value="arm64 x86_64"), \
                mock.patch.object(build, "probe"), mock.patch.object(build, "r4b_probe"), mock.patch.object(build, "r4r_probe"), mock.patch.object(build, "r4p_probe") as check:
            build.verify_universal(self.root, self.root)
            check.assert_not_called()

    def test_the_command_reader_knows_both_commands_and_rejects_the_option_first_form_and_prefixes(self):
        prefix = "python3 -B native/ci/build.py "
        self.assertEqual(check_workflow.native_build_command(prefix + "r4p --platform x"), "r4p")
        self.assertEqual(check_workflow.native_build_command(prefix + "r4p-universal --platform x"), "r4p-universal")
        self.assertEqual(check_workflow.native_build_command(prefix + "r4p"), "r4p")
        self.assertEqual(check_workflow.native_build_command(prefix + "r4p-universal"), "r4p-universal")
        self.assertIsNone(check_workflow.native_build_command(prefix + "--platform x r4p"))
        # 接頭辞だけが同じ名前は、別のコマンド(`(?: |$)` が無いと r4p として通る)。
        for command in ("r4px", "r4p-", "r4p-universalx", "r4p_universal", "r4p-universal-", "r4px --platform x"):
            with self.subTest(command=command):
                self.assertIsNone(check_workflow.native_build_command(prefix + command))
        self.assertIn("r4p", check_workflow.REQUIRED_NATIVE_JOBS)
        self.assertIn("r4p-universal", check_workflow.REQUIRED_NATIVE_JOBS)

    def test_workflow_runs_r4p_in_two_separate_required_jobs(self):
        document = opened_workflow()
        jobs = document["jobs"]
        self.assertEqual(check_workflow.check_document(document), [])
        self.assertEqual(check_workflow.check_native_required(document), [])
        # build と verify-universal の上限は変えない(比較を入れないので)。
        self.assertEqual((jobs["build"]["timeout-minutes"], jobs["verify-universal"]["timeout-minutes"]), (20, 60))
        expected = {
            "r4p": ("build", jobs["build"]["strategy"], "native-build-${{ matrix.platform }}",
                    "python3 -B native/ci/build.py r4p --platform '${{ matrix.platform }}'"),
            "r4p-universal": ("combine", jobs["verify-universal"]["strategy"], "native-universal",
                              "python3 -B native/ci/build.py r4p-universal --platform '${{ matrix.platform }}'"),
        }
        for job, (needs, strategy, artifact, command) in expected.items():
            with self.subTest(job=job):
                steps = jobs[job]["steps"]
                self.assertEqual(jobs[job]["needs"], needs)
                self.assertEqual(jobs[job]["strategy"], strategy)
                self.assertEqual(jobs[job]["runs-on"], "${{ matrix.runner }}")
                self.assertEqual(jobs[job]["timeout-minutes"], check_workflow.R4P_TIMEOUTS[job])
                self.assertEqual(steps[:3], jobs["build"]["steps"][:3])
                self.assertEqual(steps[2]["with"]["python-version"], "3.10.11")
                self.assertEqual(steps[3]["run"], "python3 -B native/ci/build.py prepare --platform '${{ matrix.platform }}'")
                self.assertEqual(steps[4]["with"], {"name": artifact, "path": "${{ runner.temp }}/native-ci/downloads", "merge-multiple": True})
                self.assertEqual(steps[-1]["run"], command)
                self.assertEqual(len(steps), 6)
        self.assertEqual(len(jobs["r4p"]["strategy"]["matrix"]["include"]), 4)
        self.assertEqual({row["platform"] for row in jobs["r4p-universal"]["strategy"]["matrix"]["include"]}, set(build.R4P_UNIVERSAL_PLATFORMS))
        # 配る物の組み立て(distribution)は、R4P の比較も待つ(#603)。
        for name in ("r4p", "r4p-universal"):
            self.assertIn(name, jobs["distribution"]["needs"])

    def test_workflow_rejects_wrong_timeouts_missing_python_and_other_command_forms(self):
        document = opened_workflow()
        for job in ("r4p", "r4p-universal"):
            minutes = check_workflow.R4P_TIMEOUTS[job]
            for renamed in (False, True):
                base = copy.deepcopy(document)
                key = job
                if renamed:
                    key = "compare"
                    base["jobs"][key] = base["jobs"].pop(job)
                self.assertEqual(check_workflow.check_document(base), [])
                for value in (None, 0, minutes - 1, minutes + 1, 120 if minutes != 120 else 30, str(minutes), True):
                    changed = copy.deepcopy(base)
                    if value is None:
                        changed["jobs"][key].pop("timeout-minutes")
                    else:
                        changed["jobs"][key]["timeout-minutes"] = value
                    with self.subTest(job=job, renamed=renamed, value=value):
                        self.assertTrue(any(f"timeout-minutes は {minutes}" in error for error in check_workflow.check_document(changed)))
            # 比較の前の Python 3.10.11 が無い・遅い・早すぎる・版が違う形は拒む。
            for mutation in ("remove", "late", "early", "version"):
                changed = copy.deepcopy(document)
                steps = changed["jobs"][job]["steps"]
                if mutation == "remove":
                    steps.pop(2)
                elif mutation == "late":
                    steps.append(steps.pop(2))
                elif mutation == "early":
                    steps.insert(1, steps.pop(2))
                else:
                    steps[2]["with"]["python-version"] = "3.10.12"
                with self.subTest(job=job, mutation=mutation):
                    self.assertTrue(check_workflow.check_document(changed))
            # オプションを先に置く形・別の表記は許さない。
            for arguments in (f"--platform linux-x86_64 {job}", f"-- {job}", f"--downloads d {job}"):
                changed = copy.deepcopy(document)
                changed["jobs"][job]["steps"][-1]["run"] = f"python3 -B native/ci/build.py {arguments}"
                with self.subTest(job=job, arguments=arguments):
                    self.assertTrue(any("コマンド名をオプションより先" in error for error in check_workflow.check_document(changed)))
            # 接頭辞だけが同じコマンド(`r4px`)は、比較の工程として数えない。
            changed = copy.deepcopy(document)
            changed["jobs"][job]["steps"][-1]["run"] = f"python3 -B native/ci/build.py {job}x --platform '${{{{ matrix.platform }}}}'"
            with self.subTest(job=job, case="prefix"):
                self.assertTrue(check_workflow.check_document(changed) or check_workflow.check_native_required(changed))
            with self.subTest(job=job, case="removed"):
                changed = copy.deepcopy(document)
                del changed["jobs"][job]
                self.assertTrue(check_workflow.check_native_required(changed))
            with self.subTest(job=job, case="step"):
                changed = copy.deepcopy(document)
                changed["jobs"][job]["steps"] = [s for s in changed["jobs"][job]["steps"] if "build.py r4p" not in s.get("run", "")]
                self.assertTrue(check_workflow.check_native_required(changed))
            with self.subTest(job=job, case="platform"):
                changed = copy.deepcopy(document)
                changed["jobs"][job]["strategy"]["matrix"]["include"][-1] = {"platform": "linux-x86_64", "runner": "ubuntu-24.04"}
                self.assertTrue(check_workflow.check_native_required(changed))
        # quality の枠(65 分)の中で比較を流す形は、比較のジョブの上限(25 分)と合わないので拒む。
        changed = copy.deepcopy(document)
        changed["jobs"]["quality"]["steps"].append({"run": "python3 -B native/ci/build.py r4p --platform '${{ matrix.platform }}'"})
        self.assertTrue(any("timeout-minutes は 25" in error for error in check_workflow.check_document(changed)))
        # 上限と準備の定数は固定する(空にした変異を、上の正常な文書の検査だけに頼らない)。
        self.assertEqual(check_workflow.R4P_TIMEOUTS, {"r4p": 25, "r4p-universal": 25})
        self.assertEqual({(name, needs) for name, _, _, needs in check_workflow.COMPARISON_JOBS if name.startswith("r4p")}, {("r4p", "build"), ("r4p-universal", "combine")})


class R4NConnectionTests(TempCase):
    """R4N(#546)の検査専用入口 publish_guard_contract の CI への接続。比較は別のジョブ r4n(build の後・4 機種)と
    r4n-universal(combine の後・Mac 2 機種)で流す(2026-11-12 12:59 の決定)。比較は #516 の形で 1 回目のビルドだけ。"""

    UNIT = ["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "publish_guard_contract", "--",
            "--skip", "diff_snapshot::"]
    USERNS = ["sudo", "sysctl", "-w", "kernel.apparmor_restrict_unprivileged_userns=0"]

    def setUp(self):
        super().setUp()
        self.document = opened_workflow()

    def test_quality_runs_the_example_unit_tests_and_failure_is_fatal(self):
        def run(args, *, env=None, capture=False):
            commands.append(list(args))
            if failing and list(args) == self.UNIT:
                raise subprocess.CalledProcessError(101, args)
            return "" if capture else None
        for failing in (False, True):
            commands = []
            with self.subTest(failing=failing), mock.patch.object(build, "build_environment", return_value={}), \
                    mock.patch.object(build, "run", side_effect=run):
                if failing:
                    with self.assertRaises(subprocess.CalledProcessError):
                        build.quality("linux-x86_64", self.root)
                else:
                    build.quality("linux-x86_64", self.root)
            self.assertEqual(commands.count(self.UNIT), 1)
            # 旧版との比較は、build の品質の工程では流さない。
            self.assertFalse(any("check_r4n.py" in str(part) for command in commands for part in command))

    def test_probe_requires_the_network_namespace_on_linux_only_and_failure_is_fatal(self):
        fixture = self.root / "publish_guard_contract"
        for system, extra in (("Linux", ["--require-netns"]), ("Darwin", [])):
            with self.subTest(system=system), mock.patch.object(build.platform, "system", return_value=system), \
                    mock.patch.object(build.os, "cpu_count", return_value=16), mock.patch.object(build, "run") as run:
                build.r4n_probe(fixture)
            # 旧版を動かす Python は、この Python(CI の setup-python の 3.10.11)。範囲を狭める引数(--through-unit・--only)は渡さない。
            run.assert_called_once_with(
                [sys.executable, "-B", source_hash.ROOT / "native/ci/check_r4n.py", "--binary", fixture,
                 "--old-python", sys.executable, "--jobs", "4", *extra], timeout=build.R4N_TIMEOUT)
        for error in (subprocess.CalledProcessError(1, "R4N"), subprocess.TimeoutExpired("R4N", 1)):
            with mock.patch.object(build, "run", side_effect=error), self.assertRaises(type(error)):
                build.r4n_probe(fixture)

    def test_job_timeouts_leave_room_for_one_comparison_plus_preparation(self):
        # 比較の上限 × 回数(1 回。#516)+ 準備 + 余裕 = ジョブの上限(式は build.py の R4N_TIMEOUT の横)。
        self.assertEqual(check_workflow.R4N_TIMEOUTS, {"r4n": 110, "r4n-universal": 110})
        for minutes in check_workflow.R4N_TIMEOUTS.values():
            self.assertEqual(build.R4N_TIMEOUT / 60 * 1 + build.R4N_PREPARE_MINUTES + build.R4N_SPARE_MINUTES, minutes)

    def test_jobs_follow_the_cpus_of_the_machine_up_to_four(self):
        for cpus, jobs in ((None, 1), (1, 1), (3, 3), (4, 4), (16, 4)):
            with self.subTest(cpus=cpus), mock.patch.object(build.os, "cpu_count", return_value=cpus):
                self.assertEqual(build.r4n_jobs(), jobs)

    def test_prepare_allows_the_namespace_on_linux_only(self):
        restricted, allowed = self.write("restrict", b"1\n"), self.write("allowed", b"0\n")
        for name, setting, expected in (
                ("linux-x86_64", restricted, [self.USERNS]), ("linux-arm64", restricted, [self.USERNS]),
                ("linux-x86_64", allowed, []), ("linux-x86_64", self.root / "absent", []),
                ("macos-x86_64", restricted, []), ("macos-arm64", restricted, [])):
            with self.subTest(name=name, setting=setting.name), mock.patch.object(build, "target_config") as config, \
                    mock.patch.object(build, "R4G_USERNS_RESTRICT", setting), mock.patch.object(build, "run") as run:
                build.r4n_prepare(name)
            config.assert_called_once_with(name)
            self.assertEqual([call.args[0] for call in run.call_args_list], expected)

    def test_build_job_prepares_checks_same_builds_and_compares_only_the_first(self):
        folder = self.root / "folder"
        same = ["cmp", folder / "1" / "publish_guard_contract", folder / "2" / "publish_guard_contract"]
        for name in build.TARGETS:
            events = []
            with self.subTest(platform=name), \
                    mock.patch.object(build, "r4n_prepare", side_effect=lambda value: events.append(("prepare", value))), \
                    mock.patch.object(build, "extract_build",
                                      side_effect=lambda value, *rest: events.append(("extract", value)) or (folder, {})), \
                    mock.patch.object(build, "run", side_effect=lambda args: events.append(("run", args))), \
                    mock.patch.object(build, "r4n_probe", side_effect=lambda value: events.append(("probe", value))):
                build.r4n(name, self.root, self.root)
            self.assertEqual(events, [("prepare", name), ("extract", name), ("run", same),
                                      ("probe", folder / "1" / "publish_guard_contract")])
        # 2 本が違えば、比較せずに止まる。
        with mock.patch.object(build, "r4n_prepare"), mock.patch.object(build, "extract_build", return_value=(folder, {})), \
                mock.patch.object(build, "run", side_effect=subprocess.CalledProcessError(1, "cmp")), \
                mock.patch.object(build, "r4n_probe") as probe, self.assertRaises(subprocess.CalledProcessError):
            build.r4n("linux-x86_64", self.root, self.root)
        probe.assert_not_called()

    def test_universal_checks_signature_and_cpus_then_compares_on_both_macs(self):
        fixture = self.root / "publish_guard_contract"
        for name in ("macos-x86_64", "macos-arm64"):
            commands = []

            def run(args, *, env=None, capture=False):
                commands.append(list(args))
                return "x86_64 arm64" if capture else None
            with self.subTest(name=name), mock.patch.object(build, "r4n_prepare") as prepare, \
                    mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                    mock.patch.object(build, "run", side_effect=run), mock.patch.object(build, "r4n_probe") as probe:
                build.r4n_universal(name, self.root, self.root)
            prepare.assert_called_once_with(name)
            self.assertEqual(commands, [["codesign", "--verify", "--strict", "--verbose=2", fixture], ["lipo", "-archs", fixture]])
            probe.assert_called_once_with(fixture)
        for archs in ("arm64", "x86_64", ""):
            with self.subTest(archs=archs), mock.patch.object(build, "r4n_prepare"), \
                    mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                    mock.patch.object(build, "run", side_effect=lambda args, *, env=None, capture=False: archs if capture else None), \
                    mock.patch.object(build, "r4n_probe") as probe, self.assertRaises(ValueError):
                build.r4n_universal("macos-arm64", self.root, self.root)
            probe.assert_not_called()
        # 署名が合わなければ、比較せずに止まる。
        with mock.patch.object(build, "r4n_prepare"), mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                mock.patch.object(build, "run", side_effect=subprocess.CalledProcessError(1, "codesign")), \
                mock.patch.object(build, "r4n_probe") as probe, self.assertRaises(subprocess.CalledProcessError):
            build.r4n_universal("macos-arm64", self.root, self.root)
        probe.assert_not_called()
        for name in ("linux-x86_64", "linux-arm64"):
            with self.subTest(name=name), mock.patch.object(build, "extract_universal") as extracted, \
                    mock.patch.object(build, "r4n_prepare") as prepare, self.assertRaises(ValueError):
                build.r4n_universal(name, self.root, self.root)
            extracted.assert_not_called()
            prepare.assert_not_called()

    def test_main_dispatches_requires_a_platform_and_failure_is_fatal(self):
        for command, function in (("r4n", "r4n"), ("r4n-universal", "r4n_universal")):
            with self.subTest(command=command):
                with mock.patch.object(sys, "argv", ["build.py", command, "--platform", "macos-arm64"]), \
                        mock.patch.object(build, "workspace", return_value=self.root), mock.patch("sys.stderr"), \
                        mock.patch.object(build, function) as called:
                    self.assertEqual(build.main(), 0)
                    called.assert_called_once_with("macos-arm64", self.root / "downloads", self.root)
                    for error in (subprocess.CalledProcessError(1, "R4N"), subprocess.TimeoutExpired("R4N", 1)):
                        called.side_effect = error
                        self.assertEqual(build.main(), 1)
                with mock.patch.object(sys, "argv", ["build.py", command]), mock.patch.object(build, function) as called, \
                        mock.patch("sys.stderr"), self.assertRaises(SystemExit):
                    build.main()
                called.assert_not_called()

    def test_build_and_verify_universal_do_not_run_the_r4n_comparison(self):
        for command in ("build", "reproduce"):
            with self.subTest(command=command), mock.patch.object(sys, "argv", ["build.py", command, "--platform", "linux-x86_64"]), \
                    mock.patch.object(build, "workspace", return_value=self.root), mock.patch.object(build, "quality"), \
                    mock.patch.object(build, "reproduce", return_value=self.root), mock.patch.object(build, "pack_tar") as pack, \
                    mock.patch.object(build, "probe"), mock.patch.object(build, "r4b_probe"), mock.patch.object(build, "r4r_probe"), \
                    mock.patch.object(build, "loop_state_probe"), mock.patch.object(build, "r4n_probe") as check:
                self.assertEqual(build.main(), 0)
            check.assert_not_called()
            # r4n のジョブが cmp で比べるので、tar には 2 回分を入れる。
            self.assertIn("1/publish_guard_contract", pack.call_args.args[2])
            self.assertIn("2/publish_guard_contract", pack.call_args.args[2])
        with mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                mock.patch.object(build, "run", return_value="arm64 x86_64"), mock.patch.object(build, "probe"), \
                mock.patch.object(build, "r4b_probe"), mock.patch.object(build, "r4r_probe"), \
                mock.patch.object(build, "loop_state_probe"), mock.patch.object(build, "r4n_probe") as check:
            build.verify_universal(self.root, self.root)
        check.assert_not_called()

    def test_workflow_runs_r4n_in_two_separate_required_jobs(self):
        jobs = self.document["jobs"]
        self.assertEqual(check_workflow.check_document(self.document), [])
        self.assertEqual(check_workflow.check_native_required(self.document), [])
        # build と verify-universal の上限は変えない(比較を入れないので)。
        self.assertEqual((jobs["build"]["timeout-minutes"], jobs["verify-universal"]["timeout-minutes"]), (20, 60))
        expected = {
            "r4n": ("build", jobs["build"]["strategy"], "native-build-${{ matrix.platform }}"),
            "r4n-universal": ("combine", jobs["verify-universal"]["strategy"], "native-universal"),
        }
        for name, (needs, strategy, artifact) in expected.items():
            with self.subTest(job=name):
                job = jobs[name]
                steps = job["steps"]
                self.assertIn(name, check_workflow.REQUIRED_NATIVE_JOBS)
                self.assertEqual((job["needs"], job["strategy"], job["runs-on"]), (needs, strategy, "${{ matrix.runner }}"))
                self.assertEqual(job["timeout-minutes"], check_workflow.R4N_TIMEOUTS[name])
                # checkout・最初の検査・Python 3.10.11 は build と同じ。
                self.assertEqual(steps[:3], jobs["build"]["steps"][:3])
                self.assertEqual(steps[2]["with"], {"python-version": "3.10.11"})
                self.assertEqual(steps[3]["run"], "python3 -B native/ci/build.py prepare --platform '${{ matrix.platform }}'")
                self.assertEqual(steps[4]["with"], {"name": artifact, "path": "${{ runner.temp }}/native-ci/downloads",
                                                    "merge-multiple": True})
                self.assertEqual(steps[5]["run"], f"python3 -B native/ci/build.py {name} --platform '${{{{ matrix.platform }}}}'")
                self.assertEqual(len(steps), 6)
                callers = [key for key, value in jobs.items()
                           if any(check_workflow.native_build_command(step.get("run")) == name for step in value["steps"])]
                self.assertEqual(callers, [name])
                # 配る物の組み立て(distribution)は、R4N の比較も待つ(#603)。
                self.assertIn(name, jobs["distribution"]["needs"])
        self.assertEqual({row["platform"] for row in jobs["r4n"]["strategy"]["matrix"]["include"]}, set(build.TARGETS))
        self.assertEqual({row["platform"] for row in jobs["r4n-universal"]["strategy"]["matrix"]["include"]},
                         set(build.R4N_UNIVERSAL_PLATFORMS))

    def test_checker_rejects_wrong_timeouts_missing_python_missing_jobs_and_wrong_platforms(self):
        for name in ("r4n", "r4n-universal"):
            limit = check_workflow.R4N_TIMEOUTS[name]

            def broken(change):
                changed = copy.deepcopy(self.document)
                change(changed["jobs"])
                return changed
            document_changes = {
                "timeout-missing": lambda jobs: jobs[name].pop("timeout-minutes"),
                "timeout-short": lambda jobs: jobs[name].update({"timeout-minutes": limit - 1}),
                "timeout-long": lambda jobs: jobs[name].update({"timeout-minutes": limit + 1}),
                "timeout-text": lambda jobs: jobs[name].update({"timeout-minutes": str(limit)}),
                "python-missing": lambda jobs: jobs[name]["steps"].pop(2),
                "python-late": lambda jobs: jobs[name]["steps"].append(jobs[name]["steps"].pop(2)),
                "python-version": lambda jobs: jobs[name]["steps"][2]["with"].update({"python-version": "3.10.12"}),
                "option-first": lambda jobs: jobs[name]["steps"][-1].update(
                    {"run": "python3 -B native/ci/build.py --platform '${{ matrix.platform }}' " + name}),
                # build の枠の中で比較を流す形は、上限が合わないので拒む。
                "in-build": lambda jobs: jobs["build"]["steps"].append(dict(jobs[name]["steps"][-1])),
            }
            required_changes = {
                "job-missing": lambda jobs: jobs.pop(name),
                "step-missing": lambda jobs: jobs[name]["steps"].pop(),
                "platform": lambda jobs: jobs[name]["strategy"]["matrix"]["include"].pop(),
                "needs": lambda jobs: jobs[name].update({"needs": "policy"}),
            }
            for label, change in document_changes.items():
                with self.subTest(name=name, change=label):
                    self.assertTrue(check_workflow.check_document(broken(change)))
            for label, change in required_changes.items():
                with self.subTest(name=name, change=label):
                    self.assertTrue(check_workflow.check_native_required(broken(change)))
        prefix = "python3 -B native/ci/build.py "
        for command, expected in (("r4n", "r4n"), ("r4n-universal", "r4n-universal"), ("r4n --platform x", "r4n"),
                                  ("r4nx", None), ("r4n-", None), ("r4n_universal", None), ("R4N", None)):
            with self.subTest(command=command):
                self.assertEqual(check_workflow.native_build_command(prefix + command), expected)

    def test_example_is_built_twice_but_never_distributed(self):
        self.assertIn("publish_guard_contract", build.EXAMPLES)
        self.assertIn("publish_guard_contract", build.CI_BINARIES)
        self.assertIn("publish_guard_contract", build.UNIVERSAL_FILES)
        self.assertFalse(any("publish_guard" in path or "r4n" in path for path in make_dist.BINARY_PATHS))


class R4LConnectionTests(TempCase):
    """R4L(#547)の検査入口 loop_startup_contract の CI への接続。比較は別のジョブ r4l・r4l-universal で流す。
    build に足したのは、example のビルドと単体検査(取り込んだ R4G・S2E の部品の単体検査を外す)だけ。"""

    def test_quality_skips_the_imported_unit_tests_of_the_example(self):
        test = ["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "loop_startup_contract", "--",
                "--skip", "r4g_support::", "--skip", "environment_guard::"]
        self.assertEqual(build.R4L_IMPORTED_SKIPS, ("r4g_support::", "environment_guard::"))
        with mock.patch.object(build, "build_environment", return_value={}), mock.patch.object(build, "run", side_effect=lambda args, *, env=None, capture=False: "" if capture else None) as run:
            build.quality("linux-x86_64", self.root)
        self.assertIn(test, [call.args[0] for call in run.call_args_list])

        def failing(args, *, env=None, capture=False):
            if list(args) == test:
                raise subprocess.CalledProcessError(101, args)
            return "" if capture else None
        with mock.patch.object(build, "build_environment", return_value={}), mock.patch.object(build, "run", side_effect=failing), self.assertRaises(subprocess.CalledProcessError):
            build.quality("linux-x86_64", self.root)

    def test_probe_command_and_failure_is_fatal(self):
        fixture = self.root / "loop_startup_contract"
        with mock.patch.object(build, "run") as run:
            build.r4l_probe(fixture)
        self.assertEqual(run.call_args.args[0], [sys.executable, "-B", source_hash.ROOT / "native/ci/check_loop_startup.py", "--fixture", fixture])
        self.assertEqual(run.call_args.kwargs["timeout"], build.R4L_TIMEOUT)
        with mock.patch.object(build, "run", side_effect=subprocess.CalledProcessError(1, "comparison")), self.assertRaises(subprocess.CalledProcessError):
            build.r4l_probe(fixture)

    def fake_run(self, calls, *, fail=None, archs="arm64 x86_64"):
        def run(args, *, env=None, capture=False, timeout=1800):
            args = list(args)
            calls.append(args)
            if fail is not None and fail(args):
                raise subprocess.CalledProcessError(1, args)
            if args[0] == "lipo":
                return archs
            return "" if capture else None
        return run

    def call_r4l(self, function, name, calls, *, probe_error=None, same_error=None, **kwargs):
        """R4G の `call_r4g` と同じ形。`target_config`・`strace` の用意(`which`)・2 本の一致・取り出し・比較を、呼ばれた順に `calls` へ記録する。"""
        received = self.root / "received"
        with mock.patch.object(build, "target_config", return_value=("test-target", None)) as config, \
                mock.patch.object(build, "extract_build", return_value=(received, {})) as extract, \
                mock.patch.object(build, "extract_universal", return_value=(received, {})) as universal, \
                mock.patch.object(build, "same_builds", side_effect=same_error) as same, \
                mock.patch.object(build.shutil, "which", return_value="/usr/bin/strace"), \
                mock.patch.object(build, "r4l_probe", side_effect=probe_error) as probe, \
                mock.patch.object(build, "run", side_effect=self.fake_run(calls, **kwargs)):
            config.side_effect = lambda *a: calls.append(["target_config", *a]) or ("test-target", None)
            extract.side_effect = lambda *a: calls.append(["extract_build", *a]) or (received, {})
            universal.side_effect = lambda *a: calls.append(["extract_universal", *a]) or (received, {})
            same.side_effect = (lambda *a: calls.append(["same_builds", *a])) if same_error is None else same_error
            probe.side_effect = (lambda *a: calls.append(["r4l_probe", *a])) if probe_error is None else probe_error
            self.target_config, self.extract_build, self.extract_universal = config, extract, universal
            self.same_builds, self.probe = same, probe
            function(name, self.root / "downloads", self.root)
        return received

    def test_r4l_checks_the_two_builds_then_compares_the_first_on_all_four_platforms(self):
        for name in build.TARGETS:
            calls = []
            with self.subTest(platform=name):
                received = self.call_r4l(build.r4l, name, calls)
                # `target_config` が名前で 1 回・取り出し・2 本の一致・比較の順(比較は 2 本の一致の後)。
                self.target_config.assert_called_once_with(name)
                self.extract_universal.assert_not_called()
                self.assertEqual(calls, [["target_config", name], ["extract_build", name, self.root / "downloads", self.root],
                                         ["same_builds", received, "loop_startup_contract"],
                                         ["r4l_probe", received / "1" / "loop_startup_contract"]])

    def test_r4l_stops_when_the_builds_differ_and_passes_up_a_failed_comparison(self):
        for name in build.TARGETS:
            with self.subTest(platform=name, failure="same_builds"):
                calls = []
                with self.assertRaises(subprocess.CalledProcessError):
                    self.call_r4l(build.r4l, name, calls, same_error=subprocess.CalledProcessError(1, "cmp"))
                self.probe.assert_not_called()
            with self.subTest(platform=name, failure="comparison"):
                calls = []
                with self.assertRaises(subprocess.CalledProcessError):
                    self.call_r4l(build.r4l, name, calls, probe_error=subprocess.CalledProcessError(1, "R4L"))
                self.assertEqual(self.probe.call_count, 1)
                self.same_builds.assert_called_once()

    def test_prepare_requires_the_machine_and_installs_strace_only_on_linux_when_it_is_missing(self):
        install = [["sudo", "apt-get", "update"], ["sudo", "apt-get", "install", "-y", "--no-install-recommends", "strace"]]
        for name, which, expected in (("linux-x86_64", None, install), ("linux-arm64", None, install),
                                      ("linux-x86_64", "/usr/bin/strace", []), ("macos-arm64", None, []), ("macos-x86_64", "/usr/bin/strace", [])):
            with self.subTest(platform=name, strace=which), mock.patch.object(build, "target_config", return_value=("t", None)) as config, \
                    mock.patch.object(build.shutil, "which", return_value=which), mock.patch.object(build, "run") as run:
                build.r4l_prepare(name)
            config.assert_called_once_with(name)
            self.assertEqual([call.args[0] for call in run.call_args_list], expected)
        # 機種の確かめが失敗すれば、何も用意しない。
        with mock.patch.object(build, "target_config", side_effect=KeyError("x")), mock.patch.object(build, "run") as run, self.assertRaises(KeyError):
            build.r4l_prepare("linux-x86_64")
        run.assert_not_called()

    def test_prepare_for_every_job_does_not_run_the_r4l_preparation(self):
        # どのジョブでも流す `build.py prepare` は、R4L の準備(strace の用意)をしない。r4l・r4l-universal の始めだけで行う(R4G の形)。
        with mock.patch.dict(os.environ), mock.patch.object(build, "target_config", return_value=("t", None)), mock.patch.object(build, "run"), \
                mock.patch.object(build, "r4l_prepare") as prepare:
            os.environ.pop("GITHUB_ACTIONS", None)
            build.prepare("macos-arm64")
            build.prepare("linux-x86_64")
            prepare.assert_not_called()

    def test_verify_universal_checks_signature_and_cpus_of_the_loop_startup_example_without_comparing(self):
        # 署名後の Mac の実行物のすべて(`CI_BINARIES`)に codesign と lipo を当てる。`loop_startup_contract` だけを外す変異で落ちる(R4G の形)。
        with mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                mock.patch.object(build, "run", return_value="arm64 x86_64") as run, \
                mock.patch.object(build, "probe"), mock.patch.object(build, "r4b_probe"), \
                mock.patch.object(build, "r4r_probe"), mock.patch.object(build, "loop_state_probe"), \
                mock.patch.object(build, "r4l_probe") as check:
            build.verify_universal(self.root, self.root)
            check.assert_not_called()
        commands = [call.args[0] for call in run.call_args_list]
        self.assertIn(["codesign", "--verify", "--strict", "--verbose=2", self.root / "loop_startup_contract"], commands)
        self.assertIn(["lipo", "-archs", self.root / "loop_startup_contract"], commands)

    def test_r4l_and_r4l_universal_both_prepare_before_anything_else(self):
        for function, name in ((build.r4l, "linux-x86_64"), (build.r4l_universal, "macos-arm64")):
            with self.subTest(function=function.__name__), mock.patch.object(build, "r4l_prepare") as prepare, \
                    mock.patch.object(build, "extract_build", return_value=(self.root, {})) as extract_build, \
                    mock.patch.object(build, "extract_universal", return_value=(self.root, {})) as extract_universal, \
                    mock.patch.object(build, "same_builds"), mock.patch.object(build, "r4l_probe"), mock.patch.object(build, "run", return_value="arm64 x86_64"):
                prepare.side_effect = KeyError("機種")
                with self.assertRaises(KeyError):
                    function(name, self.root, self.root)
                extract_build.assert_not_called()
                extract_universal.assert_not_called()

    def test_r4l_universal_checks_signature_and_cpus_then_compares_on_both_macs(self):
        for name in build.R4L_UNIVERSAL_PLATFORMS:
            calls = []
            with self.subTest(platform=name):
                received = self.call_r4l(build.r4l_universal, name, calls)
                fixture = received / "loop_startup_contract"
                self.target_config.assert_called_once_with(name)
                self.extract_build.assert_not_called()
                self.assertEqual(calls, [["target_config", name], ["extract_universal", self.root / "downloads", self.root],
                                         ["codesign", "--verify", "--strict", "--verbose=2", fixture], ["lipo", "-archs", fixture],
                                         ["r4l_probe", fixture]])
        self.assertEqual(set(build.R4L_UNIVERSAL_PLATFORMS), {"macos-x86_64", "macos-arm64"})

    def test_r4l_universal_rejects_linux_wrong_cpus_a_bad_signature_and_passes_up_a_failed_comparison(self):
        for name in ("linux-x86_64", "linux-arm64"):
            calls = []
            with self.subTest(platform=name), self.assertRaises(ValueError):
                self.call_r4l(build.r4l_universal, name, calls)
            self.assertEqual(calls, [])
        # CPU の食い違い(1 つだけ・向きが違う・空)は、比較を呼ばない。
        for label, archs in (("arm64 だけ", "arm64"), ("x86_64 だけ", "x86_64"), ("空", ""), ("余分", "arm64 x86_64 i386")):
            calls = []
            with self.subTest(label=label), self.assertRaises(ValueError):
                self.call_r4l(build.r4l_universal, "macos-x86_64", calls, archs=archs)
            self.probe.assert_not_called()
        calls = []
        with self.subTest(label="signature"), self.assertRaises(subprocess.CalledProcessError):
            self.call_r4l(build.r4l_universal, "macos-x86_64", calls, fail=lambda args: args[0] == "codesign")
        self.probe.assert_not_called()
        self.assertNotIn("lipo", [call[0] for call in calls])
        with self.subTest(label="comparison"), self.assertRaises(subprocess.CalledProcessError):
            self.call_r4l(build.r4l_universal, "macos-arm64", [], probe_error=subprocess.CalledProcessError(1, "R4L"))
        self.assertEqual(self.probe.call_count, 1)

    def test_job_timeouts_leave_room_for_the_inner_timeout_plus_preparation(self):
        # 比較器の 1 回の上限 + 準備 < ジョブの上限(内側の上限が先に効く)。どちらのジョブも比較器を 1 回だけ流す。
        inner = build.R4L_TIMEOUT / 60
        self.assertEqual(build.R4L_TIMEOUT, 2400)
        self.assertEqual(check_workflow.R4L_TIMEOUTS, {"r4l": 60, "r4l-universal": 55})
        # 準備の分(推測)も固定する(0 にしても上の比べが通ってしまわないように)。
        self.assertEqual(check_workflow.R4L_PREPARATION_MINUTES, {"r4l": 10, "r4l-universal": 5})
        self.assertEqual(set(check_workflow.R4L_PREPARATION_MINUTES), set(check_workflow.R4L_TIMEOUTS))
        for name, limit in check_workflow.R4L_TIMEOUTS.items():
            with self.subTest(name=name):
                self.assertGreater(check_workflow.R4L_PREPARATION_MINUTES[name], 0)
                self.assertLess(inner + check_workflow.R4L_PREPARATION_MINUTES[name], limit)
        self.assertEqual({(name, needs) for name, _, _, needs in check_workflow.R4L_JOBS}, {("r4l", "build"), ("r4l-universal", "combine")})

    def test_the_probe_always_runs_the_comparators_own_checks(self):
        # 2 つのジョブとも比較器を 1 回だけ流すので、自己検査を省く引数は持たない。
        self.assertNotIn("selftest", build.r4l_probe.__code__.co_varnames)
        with mock.patch.object(build, "run") as run:
            build.r4l_probe(self.root / "loop_startup_contract")
        self.assertNotIn("--no-selftest", run.call_args.args[0])

    def test_the_example_is_built_but_never_distributed(self):
        self.assertIn("loop_startup_contract", build.EXAMPLES)
        self.assertIn("loop_startup_contract", build.CI_BINARIES)
        self.assertFalse(any("loop_startup" in path for path in make_dist.BINARY_PATHS))

    def test_main_requires_platform_and_dispatches_the_two_commands(self):
        for command, called, other in (("r4l", "r4l", "r4l_universal"), ("r4l-universal", "r4l_universal", "r4l")):
            with self.subTest(command=command):
                # `--platform` が無ければ、終了コード 2 で、どの関数も呼ばれない。
                with mock.patch.object(sys, "argv", ["build.py", command]), mock.patch.object(build, "workspace", return_value=self.root), \
                        mock.patch.object(build, called) as target, mock.patch.object(build, other) as unused, \
                        mock.patch.object(build, "quality") as quality, mock.patch.object(build, "reproduce") as reproduce, \
                        mock.patch("sys.stderr"), self.assertRaises(SystemExit) as stopped:
                    build.main()
                self.assertEqual(stopped.exception.code, 2)
                for function in (target, unused, quality, reproduce):
                    function.assert_not_called()
                for platform_name in ("linux-x86_64", "macos-arm64"):
                    with mock.patch.object(sys, "argv", ["build.py", command, "--platform", platform_name]), mock.patch.object(build, "workspace", return_value=self.root), \
                            mock.patch.object(build, called) as target, mock.patch.object(build, other) as unused, \
                            mock.patch.object(build, "quality") as quality, mock.patch.object(build, "reproduce") as reproduce:
                        self.assertEqual(build.main(), 0)
                        target.assert_called_once_with(platform_name, self.root / "downloads", self.root)
                        unused.assert_not_called()
                        quality.assert_not_called()
                        reproduce.assert_not_called()
                        target.side_effect = subprocess.CalledProcessError(1, "R4L")
                        self.assertEqual(build.main(), 1)

    def test_build_and_verify_universal_do_not_run_the_r4l_comparison(self):
        for command in ("build", "reproduce"):
            for platform_name in build.TARGETS:
                with self.subTest(command=command, platform=platform_name), \
                        mock.patch.object(sys, "argv", ["build.py", command, "--platform", platform_name]), mock.patch.object(build, "workspace", return_value=self.root), \
                        mock.patch.object(build, "quality"), mock.patch.object(build, "reproduce", return_value=self.root), mock.patch.object(build, "pack_tar") as pack, \
                        mock.patch.object(build, "probe"), mock.patch.object(build, "r4b_probe"), mock.patch.object(build, "r4r_probe"), mock.patch.object(build, "loop_state_probe"), \
                        mock.patch.object(build, "r4l_probe") as check, mock.patch.object(build, "r4l_prepare") as prepare:
                    self.assertEqual(build.main(), 0)
                    check.assert_not_called()
                    prepare.assert_not_called()
                    # 比較のジョブが受け取るので、tar には 2 回分の loop_startup_contract を入れる。
                    self.assertIn("1/loop_startup_contract", pack.call_args.args[2])
                    self.assertIn("2/loop_startup_contract", pack.call_args.args[2])
        with mock.patch.object(build, "extract_universal", return_value=(self.root, {})), mock.patch.object(build, "run", return_value="arm64 x86_64"), \
                mock.patch.object(build, "probe"), mock.patch.object(build, "r4b_probe"), mock.patch.object(build, "r4r_probe"), mock.patch.object(build, "r4l_probe") as check:
            build.verify_universal(self.root, self.root)
            check.assert_not_called()

    def test_the_command_reader_knows_both_commands_and_rejects_the_option_first_form_and_prefixes(self):
        prefix = "python3 -B native/ci/build.py "
        self.assertEqual(check_workflow.native_build_command(prefix + "r4l --platform x"), "r4l")
        self.assertEqual(check_workflow.native_build_command(prefix + "r4l-universal --platform x"), "r4l-universal")
        self.assertEqual(check_workflow.native_build_command(prefix + "r4l"), "r4l")
        self.assertEqual(check_workflow.native_build_command(prefix + "r4l-universal"), "r4l-universal")
        self.assertIsNone(check_workflow.native_build_command(prefix + "--platform x r4l"))
        # 接頭辞だけが同じ名前は、別のコマンド(`(?: |$)` が無いと r4l として通る)。
        for command in ("r4lx", "r4l-", "r4l-universalx", "r4l_universal", "r4l-universal-", "r4lx --platform x"):
            with self.subTest(command=command):
                self.assertIsNone(check_workflow.native_build_command(prefix + command))
        self.assertIn("r4l", check_workflow.REQUIRED_NATIVE_JOBS)
        self.assertIn("r4l-universal", check_workflow.REQUIRED_NATIVE_JOBS)

    def test_workflow_runs_r4l_in_two_separate_required_jobs(self):
        document = opened_workflow()
        jobs = document["jobs"]
        self.assertEqual(check_workflow.check_document(document), [])
        self.assertEqual(check_workflow.check_native_required(document), [])
        # build と verify-universal の上限は変えない(比較を入れないので)。
        self.assertEqual((jobs["build"]["timeout-minutes"], jobs["verify-universal"]["timeout-minutes"]), (20, 60))
        expected = {
            "r4l": ("build", jobs["build"]["strategy"], "native-build-${{ matrix.platform }}",
                    "python3 -B native/ci/build.py r4l --platform '${{ matrix.platform }}'"),
            "r4l-universal": ("combine", jobs["verify-universal"]["strategy"], "native-universal",
                              "python3 -B native/ci/build.py r4l-universal --platform '${{ matrix.platform }}'"),
        }
        for job, (needs, strategy, artifact, command) in expected.items():
            with self.subTest(job=job):
                steps = jobs[job]["steps"]
                self.assertEqual(jobs[job]["needs"], needs)
                self.assertEqual(jobs[job]["strategy"], strategy)
                self.assertEqual(jobs[job]["runs-on"], "${{ matrix.runner }}")
                self.assertEqual(jobs[job]["timeout-minutes"], check_workflow.R4L_TIMEOUTS[job])
                self.assertEqual(steps[:3], jobs["build"]["steps"][:3])
                self.assertEqual(steps[2]["with"]["python-version"], "3.10.11")
                self.assertEqual(steps[3]["run"], "python3 -B native/ci/build.py prepare --platform '${{ matrix.platform }}'")
                self.assertEqual(steps[4]["with"], {"name": artifact, "path": "${{ runner.temp }}/native-ci/downloads", "merge-multiple": True})
                self.assertEqual(steps[-1]["run"], command)
                self.assertEqual(len(steps), 6)
        self.assertEqual(len(jobs["r4l"]["strategy"]["matrix"]["include"]), 4)
        self.assertEqual({row["platform"] for row in jobs["r4l-universal"]["strategy"]["matrix"]["include"]}, set(build.R4L_UNIVERSAL_PLATFORMS))
        # 配布の needs に入れる(#603)。
        for name in ("r4l", "r4l-universal"):
            self.assertIn(name, jobs["distribution"]["needs"])

    def test_workflow_rejects_wrong_timeouts_missing_python_and_other_command_forms(self):
        document = opened_workflow()
        for job in ("r4l", "r4l-universal"):
            minutes = check_workflow.R4L_TIMEOUTS[job]
            for renamed in (False, True):
                base = copy.deepcopy(document)
                key = job
                if renamed:
                    key = "compare"
                    base["jobs"][key] = base["jobs"].pop(job)
                self.assertEqual(check_workflow.check_document(base), [])
                for value in (None, 0, minutes - 1, minutes + 1, 120 if minutes != 120 else 30, str(minutes), True):
                    changed = copy.deepcopy(base)
                    if value is None:
                        changed["jobs"][key].pop("timeout-minutes")
                    else:
                        changed["jobs"][key]["timeout-minutes"] = value
                    with self.subTest(job=job, renamed=renamed, value=value):
                        self.assertTrue(any(f"timeout-minutes は {minutes}" in error for error in check_workflow.check_document(changed)))
            # 比較の前の Python 3.10.11 が無い・遅い・早すぎる・版が違う形は拒む。
            for mutation in ("remove", "late", "early", "version"):
                changed = copy.deepcopy(document)
                steps = changed["jobs"][job]["steps"]
                if mutation == "remove":
                    steps.pop(2)
                elif mutation == "late":
                    steps.append(steps.pop(2))
                elif mutation == "early":
                    steps.insert(1, steps.pop(2))
                else:
                    steps[2]["with"]["python-version"] = "3.10.12"
                with self.subTest(job=job, mutation=mutation):
                    self.assertTrue(check_workflow.check_document(changed))
            # オプションを先に置く形・別の表記は許さない。
            for arguments in (f"--platform linux-x86_64 {job}", f"-- {job}", f"--downloads d {job}"):
                changed = copy.deepcopy(document)
                changed["jobs"][job]["steps"][-1]["run"] = f"python3 -B native/ci/build.py {arguments}"
                with self.subTest(job=job, arguments=arguments):
                    self.assertTrue(any("コマンド名をオプションより先" in error for error in check_workflow.check_document(changed)))
            # 接頭辞だけが同じコマンド(`r4lx`)は、比較の工程として数えない。
            changed = copy.deepcopy(document)
            changed["jobs"][job]["steps"][-1]["run"] = f"python3 -B native/ci/build.py {job}x --platform '${{{{ matrix.platform }}}}'"
            with self.subTest(job=job, case="prefix"):
                self.assertTrue(check_workflow.check_document(changed) or check_workflow.check_native_required(changed))
            with self.subTest(job=job, case="removed"):
                changed = copy.deepcopy(document)
                del changed["jobs"][job]
                self.assertTrue(check_workflow.check_native_required(changed))
            with self.subTest(job=job, case="step"):
                changed = copy.deepcopy(document)
                changed["jobs"][job]["steps"] = [s for s in changed["jobs"][job]["steps"] if "build.py r4l" not in s.get("run", "")]
                self.assertTrue(check_workflow.check_native_required(changed))
            with self.subTest(job=job, case="platform"):
                changed = copy.deepcopy(document)
                changed["jobs"][job]["strategy"]["matrix"]["include"][-1] = {"platform": "linux-x86_64", "runner": "ubuntu-24.04"}
                self.assertTrue(check_workflow.check_native_required(changed))
        # build の枠(20 分)の中で比較を流す形は、比較のジョブの上限(r4l は 60 分)と合わないので拒む。
        changed = copy.deepcopy(document)
        changed["jobs"]["build"]["steps"].append({"run": "python3 -B native/ci/build.py r4l --platform '${{ matrix.platform }}'"})
        self.assertTrue(any("timeout-minutes は 60" in error for error in check_workflow.check_document(changed)))
        # 上限と準備の定数は固定する(空にした変異を、上の正常な文書の検査だけに頼らない)。
        self.assertEqual(check_workflow.R4L_TIMEOUTS, {"r4l": 60, "r4l-universal": 55})
        self.assertEqual({(name, needs) for name, _, _, needs in check_workflow.R4L_JOBS}, {("r4l", "build"), ("r4l-universal", "combine")})


class R4VConnectionTests(TempCase):
    """R4V-1(#590)の検査入口 review_guard_contract の CI への接続。比較は別のジョブ r4v・r4v-universal で流す(R4V-2・R4V-3 も同じ 1 組)。
    build に足したのは、example のビルドと単体検査だけ。比較は #516 の形で 1 回目のビルドだけ。"""

    UNIT = ["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "review_guard_contract", "--",
            "--skip", "environment_guard::", "--skip", "diff_snapshot::", "--skip", "task_digest_definition::",
            "--skip", "paths::bytes::", "--skip", "paths::resolver::", "--skip", "paths::unicode::",
            "--skip", "host_check::"]
    ENV = {"PATH": "/gnu"}

    def setUp(self):
        super().setUp()
        self.document = opened_workflow()

    def test_quality_runs_the_example_unit_tests_without_the_imported_modules_and_failure_is_fatal(self):
        with mock.patch.object(build, "build_environment", return_value={}), mock.patch.object(build, "run", side_effect=lambda args, *, env=None, capture=False: "" if capture else None) as run:
            build.quality("linux-x86_64", self.root)
        commands = [call.args[0] for call in run.call_args_list]
        # この example の検査は、決めた形の 1 回だけ。比較は流さない。
        self.assertEqual([command for command in commands if "review_guard_contract" in command], [self.UNIT])
        self.assertFalse(any("check_review_guard" in str(part) for command in commands for part in command))
        # `::` の無い名前と R4V 自身のモジュールの名前は、外す一覧に入れない(R4V 自身の検査まで外れるため)。
        for module in build.R4V_IMPORTED_SKIPS:
            self.assertTrue(module.endswith("::"), module)
            for own in ("review_guard::", "tests::"):
                self.assertNotIn(module, own)

        def failing(args, *, env=None, capture=False):
            if list(args) == self.UNIT:
                raise subprocess.CalledProcessError(101, args)
            return "" if capture else None
        with mock.patch.object(build, "build_environment", return_value={}), mock.patch.object(build, "run", side_effect=failing), self.assertRaises(subprocess.CalledProcessError):
            build.quality("linux-x86_64", self.root)

    def test_probe_runs_the_comparison_once_and_failure_is_fatal(self):
        fixture = self.root / "review_guard_contract"
        # part が無ければ全件。part のほかの絞り込み(--groups・--only・--legacy-pair)と、固定の期待の作り直し(--write-expected)は渡さない。
        for part, more in ((None, []), ("thin", ["--part", "thin"]), ("universal-2", ["--part", "universal-2"])):
            with self.subTest(part=part), mock.patch.object(build, "run") as run:
                build.r4v_probe(fixture, self.ENV, part)
            run.assert_called_once_with([sys.executable, "-B", source_hash.ROOT / "native/ci/check_review_guard.py", "--fixture", fixture, *more],
                                        env=self.ENV, timeout=build.R4V_TIMEOUT)
        for error in (subprocess.CalledProcessError(1, "R4V"), subprocess.TimeoutExpired("R4V", 1)):
            with self.subTest(error=error), mock.patch.object(build, "run", side_effect=error), self.assertRaises(type(error)):
                build.r4v_probe(fixture, self.ENV, "thin")

    # 2 つのジョブの行の全部。2026-12-28 の管理担当の決定(Intel Mac は thin を 2 本・universal を 3 本。Linux と Apple は分けない)。
    ROWS = [("r4v", "linux-x86_64", None), ("r4v", "linux-arm64", None), ("r4v", "macos-x86_64", "thin-1"), ("r4v", "macos-x86_64", "thin-2"), ("r4v", "macos-arm64", "thin"),
            ("r4v-universal", "macos-x86_64", "universal-1"), ("r4v-universal", "macos-x86_64", "universal-2"), ("r4v-universal", "macos-x86_64", "universal-3"),
            ("r4v-universal", "macos-arm64", "universal")]

    def compared(self, command):
        """`build.py` をこのコマンドの引数で動かし、(終了値, 比較器に渡った引数の列の一覧)を返す。"""
        commands = []

        def run(args, *, env=None, capture=False, timeout=1800):
            commands.append(list(map(str, args)))
            return "arm64 x86_64" if capture else None
        with mock.patch.object(sys, "argv", shlex.split(command)[2:]), contextlib.redirect_stderr(io.StringIO()), \
                mock.patch.object(build, "workspace", return_value=self.root), mock.patch.object(build, "r4v_prepare", return_value=self.ENV), \
                mock.patch.object(build, "extract_build", return_value=(self.root, {})), mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                mock.patch.object(build, "run", side_effect=run):
            code = build.main()
        return code, [args for args in commands if any("check_review_guard.py" in part for part in args)]

    def test_each_row_passes_its_own_part_to_the_comparator(self):
        """native.yml の行ごとに、`run` に渡る引数の列まで見る。part の取り違え・渡し忘れ・Linux への渡しすぎを見つける。"""
        seen = []
        for job in check_workflow.R4V_TIMEOUTS:
            for row in self.document["jobs"][job]["strategy"]["matrix"]["include"]:
                # GitHub は、行に無い値を空の文字にする。
                command = re.sub(r"\$\{\{ matrix\.(\w+) \}\}", lambda match: row.get(match[1], ""), self.document["jobs"][job]["steps"][-1]["run"])
                with self.subTest(job=job, row=row):
                    code, compared = self.compared(command)
                    self.assertEqual((code, len(compared)), (0, 1))
                    self.assertEqual(compared[0][3], "--fixture")
                    more = compared[0][5:]
                    self.assertIn(more[:1], ([], ["--part"]))
                    self.assertEqual(len(more), 2 if more else 0)
                    seen.append((job, row["platform"], more[1] if more else None))
        self.assertEqual(seen, self.ROWS)
        # 比較器の表 PART_SPLITS から作った一覧とも同じ。
        self.assertEqual(sorted(seen, key=str), sorted(((job, platform, part) for job, _, platforms, _ in check_workflow.R4V_JOBS
                                                       for platform in platforms for part in check_workflow.r4v_parts(job, platform)), key=str))

    def test_a_part_of_another_row_stops_before_the_comparison(self):
        names = (None, "", "thin", "thin-0", "thin-1", "thin-2", "thin-3", "universal", "universal-1", "universal-2", "universal-3", "universal-4", "both", "thin-1 ")
        for job in check_workflow.R4V_TIMEOUTS:
            for platform in build.TARGETS:
                allowed = {part for row_job, row_platform, part in self.ROWS if (row_job, row_platform) == (job, platform)}
                for part in names:
                    command = f"python3 -B native/ci/build.py {job} --platform {platform}" + ("" if part is None else f" --part '{part}'")
                    with self.subTest(command=command):
                        code, compared = self.compared(command)
                        self.assertEqual((code, len(compared)), (0, 1) if (part or None) in allowed else (1, 0))
        # ほかの操作には指定できない。
        with mock.patch.object(sys, "argv", ["build.py", "r4c", "--platform", "macos-arm64", "--part", ""]), contextlib.redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit):
            build.main()
        self.assertIn("--part は r4v・r4v-universal だけ", errors.getvalue())

    def with_splits(self, text):
        """比較器の PART_SPLITS の 1 文だけを替えた控えを、検査に読ませる。"""
        source = check_workflow.R4V_COMPARATOR.read_text(encoding="utf-8")
        changed, number = re.subn(r"^PART_SPLITS = .*$", lambda _: text, source, flags=re.M)
        self.assertEqual(number, 1)
        self.write("comparator.py", changed.encode())
        return mock.patch.object(check_workflow, "R4V_COMPARATOR", self.root / "comparator.py")

    def test_rows_must_match_the_splits_of_the_comparator(self):
        """行の不足・余分・重複と、分ける数だけの変更は、どれも不合格。"""
        def rows(jobs, job):
            return jobs[job]["strategy"]["matrix"]["include"]
        for job in check_workflow.R4V_TIMEOUTS:
            for index in range(len(rows(self.document["jobs"], job))):
                changes = {
                    "removed": lambda items: items.pop(index),
                    "twice": lambda items: items.append(copy.deepcopy(items[index])),
                    "replaced by a neighbour": lambda items: items.__setitem__(index, copy.deepcopy(items[index - 1])),
                    "other part": lambda items: items[index].update(part="thin-9"),
                    "other kind": lambda items: items[index].update(part="universal-1" if job == "r4v" else "thin-1"),
                    "empty part": lambda items: items[index].update(part=""),
                    "null part": lambda items: items[index].update(part=None),
                }
                if "part" in rows(self.document["jobs"], job)[index]:
                    changes["no part"] = lambda items: items[index].pop("part")
                for label, change in changes.items():
                    with self.subTest(job=job, index=index, change=label):
                        document = copy.deepcopy(self.document)
                        change(rows(document["jobs"], job))
                        self.assertTrue(any(problem.startswith(f"{job}: matrix に") for problem in check_workflow.check_native_required(document)))
        table = "PART_SPLITS = {'x86_64': {'thin': %d, 'universal': %d}, 'arm64': {'thin': %d, 'universal': %d}}"
        with self.with_splits(table % (2, 3, 1, 1)):
            self.assertEqual(check_workflow.check_native_required(self.document), [])
        for numbers in ((3, 3, 1, 1), (2, 4, 1, 1), (1, 3, 1, 1), (2, 1, 1, 1), (2, 3, 2, 1), (2, 3, 1, 2)):
            with self.subTest(numbers=numbers), self.with_splits(table % numbers):
                self.assertTrue(any("matrix に足りない行" in problem for problem in check_workflow.check_native_required(self.document)))
        # 表が読めないか、形が正しくないとき。
        for text in ("OTHER = 1", "PART_SPLITS = make()", "PART_SPLITS = {}", table % (0, 2, 1, 1), "PART_SPLITS = {'x86_64': {'thin': True, 'universal': 2}, 'arm64': {'thin': 1, 'universal': 1}}",
                     table % (2, 2, 1, 1) + "\n" + table % (2, 2, 1, 1), "PART_SPLITS = {'x86_64': {'thin': 2, 'universal': 2}}"):
            with self.subTest(text=text), self.with_splits(text):
                self.assertTrue(any("分け方の表を読めません" in problem for problem in check_workflow.check_native_required(self.document)))

    def test_the_part_does_not_loosen_the_other_checks(self):
        """本の名前を外して見るのは、2 つのジョブの決めた形だけ。機械の組・ほかのジョブの行・コマンドの字面は、今までどおり止める。"""
        def last(job):
            return job["steps"][-1]
        part = " --part '${{ matrix.part }}'"
        changes = [(name, change) for name in check_workflow.R4V_TIMEOUTS for change in (
            lambda job: job["strategy"]["matrix"]["include"][-2].update(runner="macos-15"), lambda job: job["strategy"]["matrix"]["include"][-1].update(extra="x"),
            lambda job: job["strategy"]["matrix"]["include"][-1].update(part="thin; echo"), lambda job: job["strategy"]["matrix"]["include"][-1].update(part=1),
            lambda job: job["strategy"].update({"fail-fast": "no"}), lambda job: last(job).update(run=last(job)["run"] + " --downloads x '${{ matrix.part }}'"),
            lambda job: last(job).update(name="${{ matrix.part }}"), lambda job: job["steps"][3].update(run=job["steps"][3]["run"] + part))]
        changes += [("r4c", lambda job: job["strategy"]["matrix"]["include"][-1].update(part="thin")), ("r4c", lambda job: last(job).update(run=last(job)["run"] + part))]
        for number, (name, change) in enumerate(changes):
            with self.subTest(name=name, number=number):
                document = copy.deepcopy(self.document)
                change(document["jobs"][name])
                self.assertTrue(check_workflow.check_document(document))
        # 比較のコマンドから --part を落とすと止める。
        for name in check_workflow.R4V_TIMEOUTS:
            document = copy.deepcopy(self.document)
            last(document["jobs"][name])["run"] = last(document["jobs"][name])["run"].removesuffix(part)
            self.assertIn(f"{name}: build.py {name} の工程が必要です", check_workflow.check_native_required(document))

    def test_the_comparator_keeps_its_deadline_and_ending(self):
        source = (source_hash.ROOT / "native/ci/check_review_guard.py").read_text(encoding="utf-8")
        self.assertIn("INNER_TIMEOUT = 40 * 60\n", source)
        self.assertIn("    checks = steps.run('自己検査', self_checks, 0)\n", source)
        self.assertIn("print('R4V: 合格')", source)
        self.assertIn("'--part'", source)
        # 手元だけの引数と、上限を変える環境変数は、CI の入口から渡さない。
        self.assertIn("LIMIT_ENV = 'R4V_COMPARISON_TIMEOUT'", source)
        entry = (source_hash.ROOT / "native/ci/build.py").read_text(encoding="utf-8")
        workflow = (source_hash.ROOT / ".github/workflows/native.yml").read_text(encoding="utf-8")
        for name in ("R4V_COMPARISON_TIMEOUT", "--legacy-pair", "--write-expected", "--groups", "check_review_guard_mutations"):
            self.assertNotIn(name, entry)
            self.assertNotIn(name, workflow)

    def test_job_timeouts_leave_room_for_one_comparison_plus_preparation(self):
        # 比較器の 1 回の上限 + 準備 < ジョブの上限(内側の上限が先に効く)。値は Mac の実測から決めた(2026-12-28)。
        self.assertEqual(build.R4V_TIMEOUT, 42 * 60)
        self.assertEqual(check_workflow.R4V_TIMEOUTS, {"r4v": 60, "r4v-universal": 60})
        # 比較器の内側の上限は、外側より 2 分以上短い(途中経過を出してから終わるため)。
        inner = re.search(r"^INNER_TIMEOUT = (\d+) \* 60$", (source_hash.ROOT / "native/ci/check_review_guard.py").read_text(encoding="utf-8"), re.M)
        self.assertLessEqual(int(inner[1]) * 60 + 120, build.R4V_TIMEOUT)
        self.assertEqual(check_workflow.R4V_PREPARATION_MINUTES, 15)
        for name, limit in check_workflow.R4V_TIMEOUTS.items():
            with self.subTest(name=name):
                self.assertLess(build.R4V_TIMEOUT / 60 + check_workflow.R4V_PREPARATION_MINUTES, limit)

    def test_prepare_uses_the_shared_tools_and_returns_their_environment(self):
        for name in build.TARGETS:
            with self.subTest(platform=name), mock.patch.object(build, "target_config") as config, \
                    mock.patch.object(build.s3d_ci, "prepare_tools") as tools, \
                    mock.patch.object(build.s3d_ci, "environment", return_value=self.ENV) as environment, mock.patch.object(build, "run") as run:
                self.assertEqual(build.r4v_prepare(name, self.root), self.ENV)
            config.assert_called_once_with(name)
            tools.assert_called_once_with(name, self.root)
            environment.assert_called_once_with(self.root)
            run.assert_not_called()
        with mock.patch.object(build, "target_config"), mock.patch.object(build.s3d_ci, "environment") as environment, \
                mock.patch.object(build.s3d_ci, "prepare_tools", side_effect=ValueError("道具の成果物がありません")), self.assertRaises(ValueError):
            build.r4v_prepare("macos-x86_64", self.root)
        environment.assert_not_called()

    def test_build_job_checks_same_builds_and_compares_only_the_first(self):
        folder = self.root / "folder"
        for name, part in [(platform, part) for job, platform, part in self.ROWS if job == "r4v"]:
            with self.subTest(platform=name, part=part), mock.patch.object(build, "r4v_prepare", return_value=self.ENV) as prepare, \
                    mock.patch.object(build, "extract_build", return_value=(folder, {})) as extract, \
                    mock.patch.object(build, "run") as called, mock.patch.object(build, "r4v_probe") as probe:
                build.r4v(name, self.root, self.root, part)
            prepare.assert_called_once_with(name, self.root)
            self.assertEqual(extract.call_args.args[0], name)
            called.assert_called_once_with(["cmp", folder / "1" / "review_guard_contract", folder / "2" / "review_guard_contract"])
            probe.assert_called_once_with(folder / "1" / "review_guard_contract", self.ENV, part)
            # 2 本が違えば、比較せずに止まる。
            with mock.patch.object(build, "r4v_prepare"), mock.patch.object(build, "extract_build", return_value=(folder, {})), \
                    mock.patch.object(build, "run", side_effect=subprocess.CalledProcessError(1, "cmp")), mock.patch.object(build, "r4v_probe") as probe:
                with self.assertRaises(subprocess.CalledProcessError):
                    build.r4v(name, self.root, self.root, part)
            probe.assert_not_called()

    def test_universal_checks_signature_and_cpus_then_compares_on_both_macs(self):
        fixture = self.root / "review_guard_contract"
        for name, part in [(platform, part) for job, platform, part in self.ROWS if job == "r4v-universal"]:
            commands = []

            def run(args, *, env=None, capture=False, timeout=1800):
                commands.append(list(args))
                return "arm64 x86_64" if capture else None
            with mock.patch.object(build, "r4v_prepare", return_value=self.ENV) as prepare, mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                    mock.patch.object(build, "run", side_effect=run), mock.patch.object(build, "r4v_probe") as probe:
                build.r4v_universal(name, self.root, self.root, part)
            prepare.assert_called_once_with(name, self.root)
            self.assertEqual(commands, [["codesign", "--verify", "--strict", "--verbose=2", fixture], ["lipo", "-archs", fixture]])
            probe.assert_called_once_with(fixture, self.ENV, part)
        for archs in ("arm64", "x86_64", ""):
            with mock.patch.object(build, "r4v_prepare"), mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                    mock.patch.object(build, "run", side_effect=lambda args, *, env=None, capture=False, timeout=1800: archs if capture else None), \
                    mock.patch.object(build, "r4v_probe") as probe, self.assertRaises(ValueError):
                build.r4v_universal("macos-arm64", self.root, self.root, "universal")
            probe.assert_not_called()
        with mock.patch.object(build, "r4v_prepare"), mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                mock.patch.object(build, "run", side_effect=subprocess.CalledProcessError(1, "codesign")), \
                mock.patch.object(build, "r4v_probe") as probe, self.assertRaises(subprocess.CalledProcessError):
            build.r4v_universal("macos-arm64", self.root, self.root, "universal")
        probe.assert_not_called()
        for name in ("linux-x86_64", "linux-arm64"):
            with mock.patch.object(build, "extract_universal") as extracted, mock.patch.object(build, "r4v_prepare") as prepare, \
                    self.assertRaises(ValueError):
                build.r4v_universal(name, self.root, self.root)
            extracted.assert_not_called()
            prepare.assert_not_called()

    def test_main_dispatches_requires_a_platform_and_fails_when_the_comparison_fails(self):
        for command, function, part in (("r4v", "r4v", "thin"), ("r4v-universal", "r4v_universal", "universal")):
            with mock.patch.object(sys, "argv", ["build.py", command, "--platform", "macos-arm64", "--part", part]), mock.patch.object(build, "workspace", return_value=self.root), \
                    mock.patch.object(build, function) as called:
                self.assertEqual(build.main(), 0)
                called.assert_called_once_with("macos-arm64", self.root / "downloads", self.root, part)
            with mock.patch.object(sys, "argv", ["build.py", command]), contextlib.redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit):
                build.main()
            self.assertIn("--platform が必要です", errors.getvalue())
            # 比較器の失敗(終了値 1・2)と時間切れが、ジョブの失敗(終了値 1)まで届く。
            for error in (subprocess.CalledProcessError(1, "R4V"), subprocess.CalledProcessError(2, "R4V"), subprocess.TimeoutExpired("R4V", 1)):
                def run(args, *, env=None, capture=False, timeout=1800):
                    if "check_review_guard.py" in str(args[2]):
                        raise error
                    return "arm64 x86_64" if capture else None
                with self.subTest(command=command, error=error), mock.patch.object(sys, "argv", ["build.py", command, "--platform", "macos-arm64", "--part", part]), \
                        mock.patch.object(build, "workspace", return_value=self.root), mock.patch.object(build, "r4v_prepare", return_value=self.ENV), \
                        mock.patch.object(build, "extract_build", return_value=(self.root, {})), mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                        mock.patch.object(build, "run", side_effect=run), contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(build.main(), 1)

    def test_build_and_verify_universal_do_not_run_the_r4v_comparison(self):
        for command in ("build", "reproduce"):
            with mock.patch.object(sys, "argv", ["build.py", command, "--platform", "linux-x86_64"]), mock.patch.object(build, "workspace", return_value=self.root), \
                    mock.patch.object(build, "quality"), mock.patch.object(build, "reproduce", return_value=self.root), mock.patch.object(build, "pack_tar") as pack, \
                    mock.patch.object(build, "probe"), mock.patch.object(build, "r4b_probe"), mock.patch.object(build, "r4r_probe"), mock.patch.object(build, "loop_state_probe"), \
                    mock.patch.object(build, "r4v_probe") as check:
                self.assertEqual(build.main(), 0)
                check.assert_not_called()
                # 比較のジョブが cmp で比べるので、tar には 2 回分の review_guard_contract を入れる。
                self.assertIn("1/review_guard_contract", pack.call_args.args[2])
                self.assertIn("2/review_guard_contract", pack.call_args.args[2])
        with mock.patch.object(build, "extract_universal", return_value=(self.root, {})), mock.patch.object(build, "run", return_value="arm64 x86_64"), \
                mock.patch.object(build, "probe"), mock.patch.object(build, "r4b_probe"), mock.patch.object(build, "r4r_probe"), \
                mock.patch.object(build, "loop_state_probe"), mock.patch.object(build, "r4v_probe") as check:
            build.verify_universal(self.root, self.root)
            check.assert_not_called()

    def test_workflow_runs_r4v_in_two_separate_required_jobs(self):
        jobs = self.document["jobs"]
        self.assertEqual(check_workflow.check_document(self.document), [])
        self.assertEqual(check_workflow.check_native_required(self.document), [])
        # build と verify-universal の上限は変えない(比較を入れないので)。
        self.assertEqual((jobs["build"]["timeout-minutes"], jobs["verify-universal"]["timeout-minutes"]), (20, 60))
        expected = {
            "r4v": ("build", jobs["build"]["strategy"], "native-build-${{ matrix.platform }}"),
            "r4v-universal": ("combine", jobs["verify-universal"]["strategy"], "native-universal"),
        }
        for job, (needs, strategy, artifact) in expected.items():
            with self.subTest(job=job):
                self.assertIn(job, check_workflow.REQUIRED_NATIVE_JOBS)
                steps = jobs[job]["steps"]
                # 権限・環境の設定を足していない(job の設定は、この 5 つだけ)。
                self.assertEqual(set(jobs[job]), {"needs", "strategy", "runs-on", "timeout-minutes", "steps"})
                self.assertEqual(jobs[job]["needs"], [needs, "mac-tools"])
                # 行は、もとになるジョブの機種の全部(同じ並び)で、本の名前だけが足される。1 つの行の失敗で、ほかの行を止めない。
                rows = jobs[job]["strategy"]["matrix"]["include"]
                self.assertEqual([(job, row["platform"], row.get("part")) for row in rows], [row for row in self.ROWS if row[0] == job])
                plain = []
                for row in rows:
                    row = {key: value for key, value in row.items() if key != "part"}
                    plain += [row] if row not in plain else []
                self.assertEqual({**jobs[job]["strategy"], "matrix": {"include": plain}}, strategy)
                self.assertIs(jobs[job]["strategy"]["fail-fast"], False)
                self.assertEqual(jobs[job]["runs-on"], "${{ matrix.runner }}")
                self.assertEqual(jobs[job]["timeout-minutes"], check_workflow.R4V_TIMEOUTS[job])
                self.assertEqual(steps[:3], jobs["build"]["steps"][:3])
                self.assertEqual(steps[3]["run"], "python3 -B native/ci/build.py prepare --platform '${{ matrix.platform }}'")
                self.assertEqual(steps[4]["with"], {"name": artifact, "path": "${{ runner.temp }}/native-ci/downloads", "merge-multiple": True})
                self.assertEqual(steps[5], MAC_TOOLS_STEP)
                self.assertEqual(steps[6]["run"], f"python3 -B native/ci/build.py {job} --platform '${{{{ matrix.platform }}}}' --part '${{{{ matrix.part }}}}'")
                self.assertEqual(len(steps), 7)
        self.assertEqual(self.document["permissions"], {"contents": "read"})
        self.assertEqual({row["platform"] for row in jobs["r4v"]["strategy"]["matrix"]["include"]}, set(build.TARGETS))
        self.assertEqual({row["platform"] for row in jobs["r4v-universal"]["strategy"]["matrix"]["include"]}, set(build.R4V_UNIVERSAL_PLATFORMS))
        # 比較を流すのは、この 2 つのジョブだけ。配る物の組み立て(distribution)は、R4V の比較も待つ(#603)。
        callers = [name for name, job in jobs.items() for step in job["steps"]
                   if check_workflow.native_build_command(step.get("run")) in check_workflow.R4V_TIMEOUTS]
        self.assertEqual(callers, ["r4v", "r4v-universal"])
        self.assertLessEqual({"r4v", "r4v-universal"}, set(jobs["distribution"]["needs"]))

    def test_checker_rejects_changed_jobs(self):
        for name in ("r4v", "r4v-universal"):
            limit = check_workflow.R4V_TIMEOUTS[name]
            document_changes = {
                "no timeout": lambda job: job.pop("timeout-minutes"),
                "short timeout": lambda job: job.update({"timeout-minutes": limit - 1}),
                "long timeout": lambda job: job.update({"timeout-minutes": limit + 1}),
                "python": lambda job: job["steps"].pop(2),
                "permissions": lambda job: job.update(permissions={"contents": "write"}),
                "continue-on-error": lambda job: job["steps"][-1].update({"continue-on-error": True}),
                "option-first": lambda job: job["steps"][-1].update(run="python3 -B native/ci/build.py --platform '${{ matrix.platform }}' " + name),
            }
            required_changes = {
                "step": lambda job: job["steps"].pop(),
                "platform": lambda job: job["strategy"]["matrix"]["include"].__setitem__(-1, {"platform": "linux-x86_64", "runner": "ubuntu-24.04"}),
                "needs": lambda job: job.update(needs="policy"),
            }
            for check, changes in ((check_workflow.check_document, document_changes), (check_workflow.check_native_required, required_changes)):
                for label, change in changes.items():
                    with self.subTest(name=name, change=label):
                        changed = copy.deepcopy(self.document)
                        change(changed["jobs"][name])
                        self.assertTrue(any(name in problem or label in ("permissions", "continue-on-error") for problem in check(changed)))
            with self.subTest(name=name, change="removed"):
                changed = copy.deepcopy(self.document)
                del changed["jobs"][name]
                self.assertIn(f"必須のジョブがありません: {name}", check_workflow.check_native_required(changed))
        self.assertEqual([(name, needs) for name, _, _, needs in check_workflow.R4V_JOBS],
                         [("r4v", ["build", "mac-tools"]), ("r4v-universal", ["combine", "mac-tools"])])

    def test_example_is_built_but_never_distributed(self):
        self.assertIn("review_guard_contract", build.EXAMPLES)
        self.assertIn("review_guard_contract", build.CI_BINARIES)
        self.assertFalse(any("review_guard" in path for path in make_dist.BINARY_PATHS))


class R4MConnectionTests(TempCase):
    """R4M-1(#605)の検査入口 integrate_guard_contract の CI への接続。比較は別のジョブ r4m・r4m-universal で流す。
    build に足したのは、example のビルドと単体検査だけ。比較は #516 の形で 1 回目のビルドだけ。"""

    UNIT = ["cargo", "test", "--locked", "-p", "dev-workflow-cli", "--example", "integrate_guard_contract", "--",
            "--skip", "environment_guard::", "--skip", "diff_snapshot::", "--skip", "host_check::", "--skip", "publish_guard::"]
    ENV = {"PATH": "/gnu"}

    def setUp(self):
        super().setUp()
        self.document = opened_workflow()

    def test_quality_runs_the_example_unit_tests_without_the_imported_modules_and_failure_is_fatal(self):
        with mock.patch.object(build, "build_environment", return_value={}), mock.patch.object(build, "run", side_effect=lambda args, *, env=None, capture=False: "" if capture else None) as run:
            build.quality("linux-x86_64", self.root)
        commands = [call.args[0] for call in run.call_args_list]
        # この example の検査は、決めた形の 1 回だけ。比較は流さない。
        self.assertEqual([command for command in commands if "integrate_guard_contract" in command], [self.UNIT])
        self.assertFalse(any("check_integrate_guard" in str(part) for command in commands for part in command))
        # `::` の無い名前と R4M 自身のモジュールの名前は、外す一覧に入れない(R4M 自身の検査まで外れるため)。
        for module in build.R4M_IMPORTED_SKIPS:
            self.assertTrue(module.endswith("::"), module)
            for own in ("integrate_guard::", "secret_profiles::", "tests::"):
                self.assertNotIn(module, own)

        def failing(args, *, env=None, capture=False):
            if list(args) == self.UNIT:
                raise subprocess.CalledProcessError(101, args)
            return "" if capture else None
        with mock.patch.object(build, "build_environment", return_value={}), mock.patch.object(build, "run", side_effect=failing), self.assertRaises(subprocess.CalledProcessError):
            build.quality("linux-x86_64", self.root)

    def test_probe_runs_the_comparison_once_and_failure_is_fatal(self):
        fixture = self.root / "integrate_guard_contract"
        # part が無ければ全件。part のほかの絞り込み(--groups・--only・--legacy-pair)と、固定の期待の作り直し(--write-expected)は渡さない。
        for part, more in ((None, []), ("mac", ["--part", "mac"])):
            with self.subTest(part=part), mock.patch.object(build, "run") as run:
                build.r4m_probe(fixture, self.ENV, part)
            run.assert_called_once_with([sys.executable, "-B", source_hash.ROOT / "native/ci/check_integrate_guard.py", "--fixture", fixture, *more],
                                        env=self.ENV, timeout=build.R4M_TIMEOUT)
        for error in (subprocess.CalledProcessError(1, "R4M"), subprocess.TimeoutExpired("R4M", 1)):
            with self.subTest(error=error), mock.patch.object(build, "run", side_effect=error), self.assertRaises(type(error)):
                build.r4m_probe(fixture, self.ENV, "mac")

    def test_each_job_passes_its_own_part_to_the_comparator(self):
        """`run` に渡る引数の列まで見る。part の取り違え・渡し忘れ・Linux への渡しすぎを見つける。"""
        expected = {("r4m", "linux-x86_64"): [], ("r4m", "linux-arm64"): [],
                    ("r4m", "macos-x86_64"): ["--part", "mac"], ("r4m", "macos-arm64"): ["--part", "mac"],
                    ("r4m-universal", "macos-x86_64"): ["--part", "mac"], ("r4m-universal", "macos-arm64"): ["--part", "mac"]}
        # 上の表は、2 つのジョブの機種の全部を持つ。
        self.assertEqual(set(expected), {(job, platform) for job, _, platforms, _ in check_workflow.R4M_JOBS for platform in platforms})
        for (job, platform), more in expected.items():
            commands = []

            def run(args, *, env=None, capture=False, timeout=1800):
                commands.append(list(map(str, args)))
                return "arm64 x86_64" if capture else None
            with self.subTest(job=job, platform=platform), mock.patch.object(sys, "argv", ["build.py", job, "--platform", platform]), \
                    mock.patch.object(build, "workspace", return_value=self.root), mock.patch.object(build, "r4m_prepare", return_value=self.ENV), \
                    mock.patch.object(build, "extract_build", return_value=(self.root, {})), mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                    mock.patch.object(build, "run", side_effect=run):
                self.assertEqual(build.main(), 0)
                compared = [command for command in commands if any("check_integrate_guard.py" in part for part in command)]
                self.assertEqual(len(compared), 1)
                self.assertEqual(compared[0][3], "--fixture")
                self.assertEqual(compared[0][5:], more)

    def test_the_comparator_keeps_its_deadline_and_ending(self):
        source = (source_hash.ROOT / "native/ci/check_integrate_guard.py").read_text(encoding="utf-8")
        self.assertIn("INNER_TIMEOUT = 40 * 60\n", source)
        self.assertIn("    checks = steps.run('自己検査', self_checks, 0)\n", source)
        self.assertIn("print('R4M: 合格')", source)
        self.assertIn("'--part'", source)
        # 手元だけの引数と、上限を変える環境変数は、CI の入口から渡さない。
        self.assertIn("LIMIT_ENV = 'R4M_COMPARISON_TIMEOUT'", source)
        entry = (source_hash.ROOT / "native/ci/build.py").read_text(encoding="utf-8")
        workflow = (source_hash.ROOT / ".github/workflows/native.yml").read_text(encoding="utf-8")
        for name in ("R4M_COMPARISON_TIMEOUT", "--legacy-pair", "--write-expected", "--groups", "--only", "check_integrate_guard_mutations"):
            self.assertNotIn(name, entry)
            self.assertNotIn(name, workflow)

    def test_job_timeouts_leave_room_for_one_comparison_plus_preparation(self):
        # 比較器の 1 回の上限 + 準備 < ジョブの上限(内側の上限が先に効く)。値は R4V と同じ(Mac の比較の実測は、最長 1,440 秒)。
        self.assertEqual(build.R4M_TIMEOUT, 42 * 60)
        self.assertEqual(check_workflow.R4M_TIMEOUTS, {"r4m": 60, "r4m-universal": 60})
        # 比較器の内側の上限は、外側より 2 分以上短い(途中経過を出してから終わるため)。
        inner = re.search(r"^INNER_TIMEOUT = (\d+) \* 60$", (source_hash.ROOT / "native/ci/check_integrate_guard.py").read_text(encoding="utf-8"), re.M)
        self.assertLessEqual(int(inner[1]) * 60 + 120, build.R4M_TIMEOUT)
        self.assertEqual(check_workflow.R4M_PREPARATION_MINUTES, 15)
        for name, limit in check_workflow.R4M_TIMEOUTS.items():
            with self.subTest(name=name):
                self.assertLess(build.R4M_TIMEOUT / 60 + check_workflow.R4M_PREPARATION_MINUTES, limit)

    def test_prepare_uses_the_shared_tools_and_returns_their_environment(self):
        for name in build.TARGETS:
            with self.subTest(platform=name), mock.patch.object(build, "target_config") as config, \
                    mock.patch.object(build.s3d_ci, "prepare_tools") as tools, \
                    mock.patch.object(build.s3d_ci, "environment", return_value=self.ENV) as environment, mock.patch.object(build, "run") as run:
                self.assertEqual(build.r4m_prepare(name, self.root), self.ENV)
            config.assert_called_once_with(name)
            tools.assert_called_once_with(name, self.root)
            environment.assert_called_once_with(self.root)
            run.assert_not_called()
        with mock.patch.object(build, "target_config"), mock.patch.object(build.s3d_ci, "environment") as environment, \
                mock.patch.object(build.s3d_ci, "prepare_tools", side_effect=ValueError("道具の成果物がありません")), self.assertRaises(ValueError):
            build.r4m_prepare("macos-x86_64", self.root)
        environment.assert_not_called()

    def test_build_job_checks_same_builds_and_compares_only_the_first(self):
        folder = self.root / "folder"
        for name in build.TARGETS:
            with self.subTest(platform=name), mock.patch.object(build, "r4m_prepare", return_value=self.ENV) as prepare, \
                    mock.patch.object(build, "extract_build", return_value=(folder, {})) as extract, \
                    mock.patch.object(build, "run") as called, mock.patch.object(build, "r4m_probe") as probe:
                build.r4m(name, self.root, self.root)
            prepare.assert_called_once_with(name, self.root)
            self.assertEqual(extract.call_args.args[0], name)
            called.assert_called_once_with(["cmp", folder / "1" / "integrate_guard_contract", folder / "2" / "integrate_guard_contract"])
            probe.assert_called_once_with(folder / "1" / "integrate_guard_contract", self.ENV, "mac" if name.startswith("macos-") else None)
            # 2 本が違えば、比較せずに止まる。
            with mock.patch.object(build, "r4m_prepare"), mock.patch.object(build, "extract_build", return_value=(folder, {})), \
                    mock.patch.object(build, "run", side_effect=subprocess.CalledProcessError(1, "cmp")), mock.patch.object(build, "r4m_probe") as probe:
                with self.assertRaises(subprocess.CalledProcessError):
                    build.r4m(name, self.root, self.root)
            probe.assert_not_called()

    def test_universal_checks_signature_and_cpus_then_compares_on_both_macs(self):
        fixture = self.root / "integrate_guard_contract"
        for name in ("macos-x86_64", "macos-arm64"):
            commands = []

            def run(args, *, env=None, capture=False, timeout=1800):
                commands.append(list(args))
                return "arm64 x86_64" if capture else None
            with mock.patch.object(build, "r4m_prepare", return_value=self.ENV) as prepare, mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                    mock.patch.object(build, "run", side_effect=run), mock.patch.object(build, "r4m_probe") as probe:
                build.r4m_universal(name, self.root, self.root)
            prepare.assert_called_once_with(name, self.root)
            self.assertEqual(commands, [["codesign", "--verify", "--strict", "--verbose=2", fixture], ["lipo", "-archs", fixture]])
            probe.assert_called_once_with(fixture, self.ENV, "mac")
        for archs in ("arm64", "x86_64", ""):
            with mock.patch.object(build, "r4m_prepare"), mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                    mock.patch.object(build, "run", side_effect=lambda args, *, env=None, capture=False, timeout=1800: archs if capture else None), \
                    mock.patch.object(build, "r4m_probe") as probe, self.assertRaises(ValueError):
                build.r4m_universal("macos-arm64", self.root, self.root)
            probe.assert_not_called()
        with mock.patch.object(build, "r4m_prepare"), mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                mock.patch.object(build, "run", side_effect=subprocess.CalledProcessError(1, "codesign")), \
                mock.patch.object(build, "r4m_probe") as probe, self.assertRaises(subprocess.CalledProcessError):
            build.r4m_universal("macos-arm64", self.root, self.root)
        probe.assert_not_called()
        for name in ("linux-x86_64", "linux-arm64"):
            with mock.patch.object(build, "extract_universal") as extracted, mock.patch.object(build, "r4m_prepare") as prepare, \
                    self.assertRaises(ValueError):
                build.r4m_universal(name, self.root, self.root)
            extracted.assert_not_called()
            prepare.assert_not_called()

    def test_main_dispatches_requires_a_platform_and_fails_when_the_comparison_fails(self):
        for command, function in (("r4m", "r4m"), ("r4m-universal", "r4m_universal")):
            with mock.patch.object(sys, "argv", ["build.py", command, "--platform", "macos-arm64"]), mock.patch.object(build, "workspace", return_value=self.root), \
                    mock.patch.object(build, function) as called:
                self.assertEqual(build.main(), 0)
                called.assert_called_once_with("macos-arm64", self.root / "downloads", self.root)
            with mock.patch.object(sys, "argv", ["build.py", command]), contextlib.redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit):
                build.main()
            self.assertIn("--platform が必要です", errors.getvalue())
            # 比較器の失敗(終了値 1・2)と時間切れが、ジョブの失敗(終了値 1)まで届く。
            for error in (subprocess.CalledProcessError(1, "R4M"), subprocess.CalledProcessError(2, "R4M"), subprocess.TimeoutExpired("R4M", 1)):
                def run(args, *, env=None, capture=False, timeout=1800):
                    if "check_integrate_guard.py" in str(args[2]):
                        raise error
                    return "arm64 x86_64" if capture else None
                with self.subTest(command=command, error=error), mock.patch.object(sys, "argv", ["build.py", command, "--platform", "macos-arm64"]), \
                        mock.patch.object(build, "workspace", return_value=self.root), mock.patch.object(build, "r4m_prepare", return_value=self.ENV), \
                        mock.patch.object(build, "extract_build", return_value=(self.root, {})), mock.patch.object(build, "extract_universal", return_value=(self.root, {})), \
                        mock.patch.object(build, "run", side_effect=run), contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(build.main(), 1)

    def test_build_and_verify_universal_do_not_run_the_r4m_comparison(self):
        for command in ("build", "reproduce"):
            with mock.patch.object(sys, "argv", ["build.py", command, "--platform", "linux-x86_64"]), mock.patch.object(build, "workspace", return_value=self.root), \
                    mock.patch.object(build, "quality"), mock.patch.object(build, "reproduce", return_value=self.root), mock.patch.object(build, "pack_tar") as pack, \
                    mock.patch.object(build, "probe"), mock.patch.object(build, "r4b_probe"), mock.patch.object(build, "r4r_probe"), mock.patch.object(build, "loop_state_probe"), \
                    mock.patch.object(build, "r4m_probe") as check:
                self.assertEqual(build.main(), 0)
                check.assert_not_called()
                # 比較のジョブが cmp で比べるので、tar には 2 回分の integrate_guard_contract を入れる。
                self.assertIn("1/integrate_guard_contract", pack.call_args.args[2])
                self.assertIn("2/integrate_guard_contract", pack.call_args.args[2])
        with mock.patch.object(build, "extract_universal", return_value=(self.root, {})), mock.patch.object(build, "run", return_value="arm64 x86_64"), \
                mock.patch.object(build, "probe"), mock.patch.object(build, "r4b_probe"), mock.patch.object(build, "r4r_probe"), \
                mock.patch.object(build, "loop_state_probe"), mock.patch.object(build, "r4m_probe") as check:
            build.verify_universal(self.root, self.root)
            check.assert_not_called()

    def test_workflow_runs_r4m_in_two_separate_required_jobs(self):
        jobs = self.document["jobs"]
        self.assertEqual(check_workflow.check_document(self.document), [])
        self.assertEqual(check_workflow.check_native_required(self.document), [])
        # build と verify-universal の上限は変えない(比較を入れないので)。
        self.assertEqual((jobs["build"]["timeout-minutes"], jobs["verify-universal"]["timeout-minutes"]), (20, 60))
        expected = {
            "r4m": ("build", jobs["build"]["strategy"], "native-build-${{ matrix.platform }}"),
            "r4m-universal": ("combine", jobs["verify-universal"]["strategy"], "native-universal"),
        }
        for job, (needs, strategy, artifact) in expected.items():
            with self.subTest(job=job):
                self.assertIn(job, check_workflow.REQUIRED_NATIVE_JOBS)
                steps = jobs[job]["steps"]
                # 権限・環境の設定を足していない(job の設定は、この 5 つだけ)。
                self.assertEqual(set(jobs[job]), {"needs", "strategy", "runs-on", "timeout-minutes", "steps"})
                self.assertEqual(jobs[job]["needs"], [needs, "mac-tools"])
                self.assertEqual(jobs[job]["strategy"], strategy)
                self.assertEqual(jobs[job]["runs-on"], "${{ matrix.runner }}")
                self.assertEqual(jobs[job]["timeout-minutes"], check_workflow.R4M_TIMEOUTS[job])
                self.assertEqual(steps[:3], jobs["build"]["steps"][:3])
                self.assertEqual(steps[3]["run"], "python3 -B native/ci/build.py prepare --platform '${{ matrix.platform }}'")
                self.assertEqual(steps[4]["with"], {"name": artifact, "path": "${{ runner.temp }}/native-ci/downloads", "merge-multiple": True})
                self.assertEqual(steps[5], MAC_TOOLS_STEP)
                self.assertEqual(steps[6]["run"], f"python3 -B native/ci/build.py {job} --platform '${{{{ matrix.platform }}}}'")
                self.assertEqual(len(steps), 7)
        self.assertEqual(self.document["permissions"], {"contents": "read"})
        self.assertEqual(len(jobs["r4m"]["strategy"]["matrix"]["include"]), 4)
        self.assertEqual({row["platform"] for row in jobs["r4m-universal"]["strategy"]["matrix"]["include"]}, set(build.R4M_UNIVERSAL_PLATFORMS))
        # 比較を流すのは、この 2 つのジョブだけ。配る物の組み立て(distribution)は、R4M の比較も待つ(#603)。
        callers = [name for name, job in jobs.items() for step in job["steps"]
                   if check_workflow.native_build_command(step.get("run")) in check_workflow.R4M_TIMEOUTS]
        self.assertEqual(callers, ["r4m", "r4m-universal"])
        self.assertLessEqual({"r4m", "r4m-universal"}, set(jobs["distribution"]["needs"]))

    def test_checker_rejects_changed_jobs(self):
        for name in ("r4m", "r4m-universal"):
            limit = check_workflow.R4M_TIMEOUTS[name]
            document_changes = {
                "no timeout": lambda job: job.pop("timeout-minutes"),
                "short timeout": lambda job: job.update({"timeout-minutes": limit - 1}),
                "long timeout": lambda job: job.update({"timeout-minutes": limit + 1}),
                "python": lambda job: job["steps"].pop(2),
                "permissions": lambda job: job.update(permissions={"contents": "write"}),
                "continue-on-error": lambda job: job["steps"][-1].update({"continue-on-error": True}),
                "option-first": lambda job: job["steps"][-1].update(run="python3 -B native/ci/build.py --platform '${{ matrix.platform }}' " + name),
            }
            required_changes = {
                "step": lambda job: job["steps"].pop(),
                "platform": lambda job: job["strategy"]["matrix"]["include"].__setitem__(-1, {"platform": "linux-x86_64", "runner": "ubuntu-24.04"}),
                "needs": lambda job: job.update(needs="policy"),
            }
            for check, changes in ((check_workflow.check_document, document_changes), (check_workflow.check_native_required, required_changes)):
                for label, change in changes.items():
                    with self.subTest(name=name, change=label):
                        changed = copy.deepcopy(self.document)
                        change(changed["jobs"][name])
                        self.assertTrue(any(name in problem or label in ("permissions", "continue-on-error") for problem in check(changed)))
            with self.subTest(name=name, change="removed"):
                changed = copy.deepcopy(self.document)
                del changed["jobs"][name]
                self.assertIn(f"必須のジョブがありません: {name}", check_workflow.check_native_required(changed))
        self.assertEqual([(name, needs) for name, _, _, needs in check_workflow.R4M_JOBS],
                         [("r4m", ["build", "mac-tools"]), ("r4m-universal", ["combine", "mac-tools"])])

    def test_example_is_built_but_never_distributed(self):
        self.assertIn("integrate_guard_contract", build.EXAMPLES)
        self.assertIn("integrate_guard_contract", build.CI_BINARIES)
        self.assertFalse(any("integrate_guard" in path for path in make_dist.BINARY_PATHS))


class MacToolsConnectionTests(TempCase):
    """Intel Mac の比較の道具(#569)の接続。ジョブ mac-tools が 1 回だけ用意し、道具を使う 9 つのジョブへ渡す。"""

    JOBS = {"s3d": "build", "s3d-universal": "combine", "r4c": "build", "r4c-universal": "combine", "r4d3b": "build",
            "r4d4": "build", "r4d5": "build", "r4v": "build", "r4v-universal": "combine",
            "r4m": "build", "r4m-universal": "combine",
            "d3-guard-universal": "combine", "d3-snapshot-universal": "combine"}
    RUN = "python3 -B native/ci/build.py mac-tools --platform macos-x86_64"

    def setUp(self):
        super().setUp()
        self.document = opened_workflow()

    def problems(self, change):
        document = copy.deepcopy(self.document)
        change(document["jobs"])
        return check_workflow.check_mac_tools(document["jobs"])

    # (a) 実際の native.yml の形
    def test_actual_workflow_has_the_required_shape(self):
        jobs = self.document["jobs"]
        self.assertEqual(check_workflow.check_document(self.document), [])
        self.assertEqual(check_workflow.check_native_required(self.document), [])
        self.assertEqual(jobs["mac-tools"], {
            "needs": "policy", "runs-on": "macos-15-intel", "timeout-minutes": 60,
            "steps": [*jobs["build"]["steps"][:3],
                      {"name": "Intel Mac の比較の道具を 1 回だけ用意", "run": self.RUN},
                      {"name": "道具の tar と記録を保存",
                       "uses": "actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02",
                       "with": {"name": "mac-tools-macos-x86_64", "path": "${{ runner.temp }}/native-ci/mac-tools/",
                                "if-no-files-found": "error", "retention-days": 7}}]})
        self.assertEqual(check_workflow.MAC_TOOLS_JOBS, self.JOBS)
        for name, needs in self.JOBS.items():
            with self.subTest(name=name):
                self.assertEqual(jobs[name]["needs"], [needs, "mac-tools"])
                self.assertEqual(jobs[name]["steps"][-2], MAC_TOOLS_STEP)
                self.assertEqual(jobs[name]["steps"].count(MAC_TOOLS_STEP), 1)
        # 必須ジョブの一覧に mac-tools は足さない(mac-tools が必須であることは check_mac_tools が確かめる)。
        self.assertEqual(len(check_workflow.REQUIRED_NATIVE_JOBS), 59)
        self.assertNotIn("mac-tools", check_workflow.REQUIRED_NATIVE_JOBS)

    def test_paths_in_the_workflow_match_the_scripts(self):
        job = self.document["jobs"]["mac-tools"]
        self.assertEqual(MAC_TOOLS_STEP["with"]["path"], "${{ runner.temp }}/native-ci/" + build.mac_tools.FOLDER)
        self.assertEqual(job["steps"][-1]["with"]["path"], MAC_TOOLS_STEP["with"]["path"] + "/")
        self.assertEqual(job["steps"][-1]["with"]["name"],
                         MAC_TOOLS_STEP["with"]["pattern"].replace("${{ matrix.platform }}", build.mac_tools.PLATFORM))

    # (b) mac-tools のジョブの形
    def test_a_changed_mac_tools_job_is_rejected(self):
        def upload(jobs):
            return jobs["mac-tools"]["steps"][-1]["with"]
        changes = {
            "missing": lambda jobs: jobs.pop("mac-tools"),
            "needs": lambda jobs: jobs["mac-tools"].update(needs="build"),
            "runner": lambda jobs: jobs["mac-tools"].update({"runs-on": "macos-15"}),
            "timeout": lambda jobs: jobs["mac-tools"].update({"timeout-minutes": 61}),
            "no timeout": lambda jobs: jobs["mac-tools"].pop("timeout-minutes"),
            "extra step": lambda jobs: jobs["mac-tools"]["steps"].insert(3, copy.deepcopy(jobs["build"]["steps"][3])),
            "no python": lambda jobs: jobs["mac-tools"]["steps"].pop(2),
            "command": lambda jobs: jobs["mac-tools"]["steps"][3].update(run=self.RUN.replace("x86_64", "arm64")),
            "artifact name": lambda jobs: upload(jobs).update(name="native-build-macos-x86_64"),
            "artifact path": lambda jobs: upload(jobs).update(path="${{ runner.temp }}/native-ci/"),
            "no files": lambda jobs: upload(jobs).update({"if-no-files-found": "warn"}),
            "retention": lambda jobs: upload(jobs).update({"retention-days": 90}),
            "credentials": lambda jobs: jobs["mac-tools"]["steps"][0]["with"].update({"persist-credentials": 0}),
        }
        for label, change in changes.items():
            with self.subTest(change=label):
                self.assertTrue(any(problem.startswith("mac-tools: ") for problem in self.problems(change)))
        # native.yml の検査の全体(check_workflows)でも拒む。
        document = copy.deepcopy(self.document)
        del document["jobs"]["mac-tools"]
        self.write(".github/workflows/native.yml", json.dumps(mac_scope_form.add_scope(document)).encode())
        self.assertTrue(any("mac-tools: " in problem for problem in check_workflow.check_workflows(self.root)))

    def test_the_mac_tools_timeout_is_checked_for_the_operation(self):
        changed = copy.deepcopy(self.document)
        changed["jobs"]["mac-tools"]["timeout-minutes"] = 90
        self.assertIn("mac-tools: timeout-minutes は 60 が必要です", check_workflow.check_document(changed))

    # (c) 道具を受け取る 9 つのジョブ
    def test_a_changed_receiver_is_rejected(self):
        for name, needs in self.JOBS.items():
            changes = {
                "only the first need": lambda job: job.update(needs=needs),
                "only mac-tools": lambda job: job.update(needs="mac-tools"),
                "reversed needs": lambda job: job.update(needs=["mac-tools", needs]),
                "more needs": lambda job: job.update(needs=[needs, "mac-tools", "policy"]),
                "other needs": lambda job: job.update(needs=["policy", "mac-tools"]),
                "no download": lambda job: job["steps"].pop(-2),
                "twice": lambda job: job["steps"].insert(-1, copy.deepcopy(MAC_TOOLS_STEP)),
                "not just before": lambda job: job["steps"].insert(3, job["steps"].pop(-2)),
                "after": lambda job: job["steps"].append(job["steps"].pop(-2)),
                "path": lambda job: job["steps"][-2]["with"].update(path="${{ runner.temp }}/native-ci/downloads"),
                "merge": lambda job: job["steps"][-2]["with"].update({"merge-multiple": 1}),
                "fixed name": lambda job: job["steps"][-2].update({"with": {
                    "name": "mac-tools-macos-x86_64", "path": MAC_TOOLS_STEP["with"]["path"], "merge-multiple": True}}),
                "wide pattern": lambda job: job["steps"][-2]["with"].update(pattern="mac-tools-*"),
            }
            for label, change in changes.items():
                with self.subTest(name=name, change=label):
                    self.assertTrue(any(problem.startswith(name + ": ")
                                        for problem in self.problems(lambda jobs: change(jobs[name]))))

    def test_receivers_cannot_build_or_save_distributed_artifacts(self):
        jobs = self.document["jobs"]
        platform_option = " --platform '${{ matrix.platform }}'"

        def save(name):
            return {"name": "x", "uses": jobs["build"]["steps"][-1]["uses"],
                    "with": {"name": name, "path": "${{ runner.temp }}/native-ci/x.tar", "if-no-files-found": "error",
                             "retention-days": 7}}

        def command(text):
            return {"name": "x", "run": "python3 -B native/ci/" + text}
        saved, limited = "成果物を保存できません", "検査・prepare・自分の比較だけ"
        # combine の、取得・結合・保存の手順。
        combine = jobs["combine"]["steps"][-3:]
        self.assertEqual(combine[1]["run"], "python3 -B native/ci/build.py combine")
        cases = {
            "package": ([command("build.py package"), save("native-dist")], {saved, limited}),
            "save build": ([save("native-build-${{ matrix.platform }}")], {saved}),
            "combine": (combine, {saved, limited}),
            "save other": ([save("report")], {saved}),
            "build": ([command("build.py build" + platform_option)], {limited}),
            "option first": ([command("build.py --platform linux-x86_64 package")], {limited}),
            "other script": ([command("make_dist.py")], {limited}),
            "spaces": ([command("build.py  package")], {limited}),
            "extra option": ([command("build.py prepare --downloads x" + platform_option)], {limited}),
            "not a string": ([{"name": "x", "run": ["python3"]}], {limited}),
        }
        for name in self.JOBS:
            for label, (steps, expected) in cases.items():
                with self.subTest(name=name, case=label):
                    problems = [problem for problem in self.problems(
                        lambda changed: changed[name]["steps"].extend(copy.deepcopy(steps))) if problem.startswith(name + ": ")]
                    for message in (saved, limited):
                        self.assertEqual(any(message in problem for problem in problems), message in expected, problems)

    # (d) ほかのジョブ
    def test_no_other_job_waits_for_or_receives_the_tools(self):
        others = [name for name in self.document["jobs"] if name not in self.JOBS and name != "mac-tools"]
        self.assertIn("distribution", others)
        for name in others:
            for needs in ("mac-tools", ["build", "mac-tools"]):
                with self.subTest(name=name, needs=needs):
                    self.assertTrue(self.problems(lambda jobs: jobs[name].update(needs=needs)))
            with self.subTest(name=name, step="same"):
                self.assertTrue(self.problems(lambda jobs: jobs[name]["steps"].append(copy.deepcopy(MAC_TOOLS_STEP))))

    def test_artifact_selectors_are_limited_to_the_exact_list(self):
        selectors = [{"pattern": value} for value in (
            "*", "**", "*-${{ matrix.platform }}", "mac-tools-*", "mac-*", "{native-build,mac-tools}-*", "@(mac-tools|x)-*",
            "[m]ac-tools-*", "?ac-tools-macos-x86_64", "native-*", "!native-*", "native-build-*", "native-universal")]
        selectors += [{"name": "mac-tools-macos-x86_64"}, {"name": "mac-tools-${{ matrix.platform }}"}, {"name": ""}, {},
                      {"name": "native-universal", "pattern": "*"}]
        for name in ("build", "combine", "verify-universal", "distribution", "r4e", "s3d", "r4d3b"):
            for selector in selectors:
                step = {"name": "x", "uses": MAC_TOOLS_STEP["uses"],
                        "with": {**selector, "path": "${{ runner.temp }}/native-ci/downloads", "merge-multiple": True}}
                with self.subTest(name=name, selector=selector):
                    self.assertTrue(any("取得する成果物" in problem for problem in
                                        self.problems(lambda jobs: jobs[name]["steps"].insert(3, step))))
        # with が無い取得は、すべての成果物を受け取る。
        self.assertTrue(self.problems(
            lambda jobs: jobs["distribution"]["steps"].insert(3, {"name": "x", "uses": MAC_TOOLS_STEP["uses"]})))

    def test_upload_names_are_limited_to_the_exact_list(self):
        upload = self.document["jobs"]["mac-tools"]["steps"][-1]
        for name in ("build", "distribution", "r4c"):
            for artifact in ("mac-tools-macos-x86_64", "mac-tools-${{ matrix.platform }}", "other", None):
                step = copy.deepcopy(upload)
                step["with"]["name"] = artifact
                if artifact is None:
                    del step["with"]["name"]
                with self.subTest(name=name, artifact=artifact):
                    self.assertTrue(any("保存する成果物" in problem for problem in
                                        self.problems(lambda jobs: jobs[name]["steps"].append(step))))

    def test_operations_that_use_the_tools_run_only_in_their_jobs(self):
        for operation in (*self.JOBS, "mac-tools"):
            for name in ("build", "r4e", "s3d", "r4d3b"):
                if name == operation:
                    continue
                command = f"python3 -B native/ci/build.py {operation} --platform '${{{{ matrix.platform }}}}'"
                with self.subTest(name=name, operation=operation):
                    self.assertTrue(any("道具を使う操作" in problem for problem in
                                        self.problems(lambda jobs: jobs[name]["steps"].append({"name": "x", "run": command}))))

    # (e) build.py の入口
    def test_every_operation_that_reaches_the_tools_is_in_the_list(self):
        # main() の操作ごとの呼び出しから、build.py と s3d_ci.py の関数をたどり、道具の準備に届く操作を求める。
        def referenced(nodes):
            return {item.id if isinstance(item, ast.Name) else item.attr
                    for node in nodes for item in ast.walk(node) if isinstance(item, (ast.Name, ast.Attribute))}
        trees = [ast.parse(Path(module.__file__).read_text(encoding="utf-8")) for module in (build, build.s3d_ci)]
        calls = {}
        for tree in trees:
            for node in tree.body:
                if isinstance(node, ast.FunctionDef):
                    calls.setdefault(node.name, set()).update(referenced(node.body))

        def reaches(names):
            seen, waiting = set(), set(names)
            while waiting:
                name = waiting.pop()
                seen.add(name)
                waiting |= calls.get(name, set()) - seen
            return bool(seen & {"prepare_tools", "prepare_r4d3b"})
        main = next(node for node in trees[0].body if isinstance(node, ast.FunctionDef) and node.name == "main")
        operations, found = set(), set()
        for node in ast.walk(main):
            if isinstance(node, ast.If) and "command" in referenced([node.test]):
                names = {item.value for item in ast.walk(node.test) if isinstance(item, ast.Constant)}
                operations |= names
                if reaches(referenced(node.body)):
                    found |= names
        self.assertLessEqual({"build", "test", "package", "mac-tools", *self.JOBS}, operations)
        # Linux だけで流す D3(#626)の 2 つは、同じ準備の関数で Linux の道具を入れる。Mac の道具は受け取らない。
        linux_only = {name for name in found if not check_workflow.NATIVE_OPERATIONS[name][0] & check_workflow.MAC_PLATFORMS}
        self.assertEqual(linux_only, {"d3-guard", "d3-snapshot"})
        self.assertEqual(found - linux_only, set(check_workflow.MAC_TOOLS_JOBS))

    def test_intel_mac_places_the_tools_without_brew_install(self):
        def which(tool):
            return "/usr/bin/" + tool
        for label, prepare in (("prepare_tools", build.s3d_ci.prepare_tools), ("prepare_r4d3b", build.prepare_r4d3b)):
            with self.subTest(entry=label), mock.patch.object(build.shutil, "which", side_effect=which), \
                    mock.patch.object(build.s3d_ci, "environment", return_value={"PATH": "/gnu"}), \
                    mock.patch.object(build.mac_tools, "restore") as restore, \
                    mock.patch.object(build.subprocess, "run") as run:
                prepare("macos-x86_64", self.root)
                restore.assert_called_once_with(self.root)
                run.assert_not_called()
                # 道具を置けなければ失敗にし、brew で入れ直さない。
                restore.side_effect = ValueError("道具の成果物がありません")
                with self.assertRaisesRegex(ValueError, "成果物"):
                    prepare("macos-x86_64", self.root)
                run.assert_not_called()

    def test_main_packs_only_on_the_intel_mac(self):
        for name in build.TARGETS:
            with self.subTest(name=name), mock.patch.object(sys, "argv", ["build.py", "mac-tools", "--platform", name]), \
                    mock.patch.object(build, "workspace", return_value=self.root), \
                    mock.patch.object(build, "target_config") as target, \
                    mock.patch.object(build.mac_tools, "pack") as pack, contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(build.main(), int(name != "macos-x86_64"))
                if name == "macos-x86_64":
                    target.assert_called_once_with(name)
                    pack.assert_called_once_with(self.root)
                else:
                    pack.assert_not_called()
        with mock.patch.object(sys, "argv", ["build.py", "mac-tools"]), contextlib.redirect_stderr(io.StringIO()) as errors, \
                self.assertRaises(SystemExit):
            build.main()
        self.assertIn("--platform が必要です", errors.getvalue())

    def test_build_test_collects_every_test_file(self):
        suites = []
        with mock.patch.object(sys, "argv", ["build.py", "test"]), mock.patch.object(build.unittest, "TextTestRunner") as runner:
            runner.return_value.run.side_effect = lambda suite: suites.append(suite) or mock.Mock(wasSuccessful=lambda: True)
            self.assertEqual(build.main(), 0)

        def modules(suite):
            for item in suite:
                yield from modules(item) if isinstance(item, unittest.TestSuite) else [item.id().split(".")[0]]
        files = {path.stem for path in (source_hash.ROOT / "native/ci/scripts").glob("test_*.py")}
        self.assertIn("test_mac_tools", files)
        self.assertEqual(set(modules(suites[0])), files)


class BuildSplitTests(TempCase):
    """操作 build を分けた 3 つ(#603)。合わせると build と同じ検査になり、手元用の build と reproduce の動きは変わらない。"""

    NAMES = ("quality", "reproduce", "probe", "r4b_probe", "r4r_probe", "loop_state_probe")

    def calls(self, command, platform_name="linux-x86_64"):
        """build.main() が呼んだ検査を、順に(関数の名前, 2 本の置き場の中の相対パス)で返す。"""
        calls = []

        def record(name):
            def call(*args):
                path = args[0]
                calls.append((name, str(path.relative_to(self.root)) if isinstance(path, Path) else path))
                return self.root
            return call
        with contextlib.ExitStack() as stack, contextlib.redirect_stdout(io.StringIO()):
            for name in self.NAMES:
                stack.enter_context(mock.patch.object(build, name, side_effect=record(name)))
            stack.enter_context(mock.patch.object(sys, "argv", ["build.py", command, "--platform", platform_name]))
            stack.enter_context(mock.patch.object(build, "workspace", return_value=self.root))
            stack.enter_context(mock.patch.object(build, "target_config"))
            stack.enter_context(mock.patch.object(build, "read_record", side_effect=lambda folder: calls.append(("read_record", "."))))
            stack.enter_context(mock.patch.object(build, "extract_build", side_effect=lambda name, downloads, work: (
                calls.append(("extract_build", name)) or (self.root, {}))))
            stack.enter_context(mock.patch.object(build, "pack_tar", side_effect=lambda folder, output, files: calls.append(
                ("pack_tar", output.name, tuple(files)))))
            self.assertEqual(build.main(), 0)
        return calls

    def test_the_three_operations_together_run_the_same_checks_as_build(self):
        probes = [(name, f"{number}/{binary}") for number in (1, 2) for name, binary in (
            ("probe", "dev-workflow"), ("r4b_probe", "r4b_contract"), ("r4r_probe", "r4r_contract"),
            ("loop_state_probe", "loop_state_fixture"))]
        for name in build.TARGETS:
            pack = ("pack_tar", name + ".tar", (*build.BUILD_FILES, "record.json"))
            with self.subTest(platform=name):
                self.assertEqual(self.calls("build", name), [("quality", name), ("reproduce", name), *probes, pack])
                self.assertEqual(self.calls("reproduce", name), [("reproduce", name), *probes, pack])
                self.assertEqual(self.calls("build-only", name), [("reproduce", name), ("read_record", "."), pack])
                self.assertEqual(self.calls("quality", name), [("quality", name)])
                self.assertEqual(self.calls("build-probe", name), [("extract_build", name), *probes])
                # 分けた 3 つの検査の和は、build と同じ(受け渡しの照合だけが増える)。
                split = [call for operation in ("quality", "build-only", "build-probe") for call in self.calls(operation, name)
                         if call[0] not in ("read_record", "extract_build")]
                self.assertEqual(sorted(split), sorted(self.calls("build", name)))

    def test_a_failed_check_makes_each_operation_fail_without_a_tar(self):
        failure = subprocess.CalledProcessError(1, "comparison")
        for command, broken in (("build-only", "reproduce"), ("build-only", "read_record"), ("quality", "quality"),
                                ("build-probe", "extract_build"), ("build-probe", "r4b_probe"), ("build-probe", "loop_state_probe")):
            with self.subTest(command=command, broken=broken), contextlib.ExitStack() as stack, \
                    contextlib.redirect_stderr(io.StringIO()):
                for name in (*self.NAMES, "read_record", "target_config"):
                    stack.enter_context(mock.patch.object(build, name, return_value=self.root))
                stack.enter_context(mock.patch.object(build, "extract_build", return_value=(self.root, {})))
                stack.enter_context(mock.patch.object(build, broken, side_effect=failure))
                stack.enter_context(mock.patch.object(sys, "argv", ["build.py", command, "--platform", "linux-x86_64"]))
                stack.enter_context(mock.patch.object(build, "workspace", return_value=self.root))
                pack = stack.enter_context(mock.patch.object(build, "pack_tar"))
                self.assertEqual(build.main(), 1)
                pack.assert_not_called()

    def test_a_different_machine_fails_before_any_check(self):
        for command in ("quality", "build-probe"):
            with self.subTest(command=command), contextlib.ExitStack() as stack:
                errors = stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
                called = [stack.enter_context(mock.patch.object(build, name))
                          for name in ("quality", "extract_build", "probe_builds")]
                called[1].return_value = (self.root, {})
                stack.enter_context(mock.patch.object(build, "workspace", return_value=self.root))
                stack.enter_context(mock.patch.object(build.platform, "system", return_value="Linux"))
                stack.enter_context(mock.patch.object(build.platform, "machine", return_value="aarch64"))
                stack.enter_context(mock.patch.object(sys, "argv", ["build.py", command, "--platform", "linux-x86_64"]))
                self.assertEqual(build.main(), 1)
                for check in called:
                    check.assert_not_called()
                self.assertIn("同じ OS・CPU の機械で実行してください", errors.getvalue())

    def test_the_platform_is_required(self):
        for command in ("build-only", "quality", "build-probe"):
            with self.subTest(command=command), mock.patch.object(sys, "argv", ["build.py", command]), \
                    contextlib.redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit):
                build.main()
            self.assertIn("--platform が必要です", errors.getvalue())


class BundleTests(TempCase):
    """Mac の検査をまとめたジョブと、distribution が待つ範囲(#603)。"""

    def setUp(self):
        super().setUp()
        self.document = actual_workflow()

    def problems(self, document):
        """check_workflows が native.yml に当てる確かめと同じ組(ファイルは書かない)。"""
        return [*check_workflow.check_document(document), *check_workflow.check_native_bundles(document),
                *check_workflow.check_native_required(document)]

    def changed(self, change):
        document = copy.deepcopy(self.document)
        change(document["jobs"])
        return self.problems(document)

    def write_native(self, document):
        """全部の形の文書を、native.yml に置く選ぶ形で書く。"""
        document = mac_scope_form.add_scope(document)
        self.write(".github/workflows/native.yml", (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode())

    def rebuilt(self, document=None):
        """今の表で --write-bundles を流した後の native.yml(全部の形に戻した物)。"""
        self.write_native(self.document if document is None else document)
        check_workflow.write_bundles(self.root)
        return mac_scope_form.remove_scope(make_dist.read_json(self.root / ".github/workflows/native.yml"))

    # (a) 表と実際の native.yml
    def test_the_actual_workflow_matches_the_tables(self):
        self.assertEqual(self.problems(self.document), [])
        for name in check_workflow.MAC_BUNDLES:
            self.assertTrue(check_workflow.same_json(self.document["jobs"][name], check_workflow.bundle_job(name)), name)
        # もう一度書き出しても、バイト列が変わらない。
        path = source_hash.ROOT / ".github/workflows/native.yml"
        self.write(".github/workflows/native.yml", path.read_bytes())
        check_workflow.write_bundles(self.root)
        self.assertEqual((self.root / ".github/workflows/native.yml").read_bytes(), path.read_bytes())

    def test_the_operation_table_matches_the_older_tables(self):
        table = check_workflow.NATIVE_OPERATIONS
        rows = (*check_workflow.COMPARISON_JOBS, *check_workflow.R4G_JOBS, *check_workflow.R4C_JOBS, *check_workflow.S2E_JOBS,
                *check_workflow.D2_JOBS, *check_workflow.D3_JOBS, *check_workflow.IMPLEMENT_GUARD_TAKE_JOBS, *check_workflow.R4L_JOBS,
                *check_workflow.R4V_JOBS, *check_workflow.R4M_JOBS, *check_workflow.BUILD_JOBS)
        for _, operation, platforms, needs in rows:
            with self.subTest(operation=operation):
                self.assertEqual((table[operation][0], check_workflow.operation_needs(operation)), (platforms, needs))
        for operation, platforms in check_workflow.S3D_OPERATIONS.items():
            self.assertEqual(table[operation][0], platforms)
        # どの表にも機種が無かった 11 個。
        others = {"verify-universal", "r4u", "r4j", "r4q", "r4d1", "r4d2", "r4d2b", "r4d3", "r4d3b", "r4d4", "r4d5"}
        self.assertEqual(set(table), {row[1] for row in rows} | set(check_workflow.S3D_OPERATIONS) | others)
        for operation in others - {"verify-universal"}:
            self.assertEqual(table[operation][0], set(build.TARGETS))
        self.assertEqual(table["verify-universal"][0], {"macos-x86_64", "macos-arm64"})
        self.assertEqual({operation: row[1] for operation, row in table.items() if row[3]}, check_workflow.MAC_TOOLS_JOBS)
        # 必須のジョブは、検査の操作のジョブ(操作 build-only のジョブは build)と、4 つの準備・組み立てのジョブ。
        self.assertEqual(set(check_workflow.REQUIRED_NATIVE_JOBS),
                         (set(table) - {"build-only"}) | {"build", "policy", "combine", "distribution"})
        self.assertLessEqual(set(table), set(check_workflow.operation_timeouts()))

    def test_every_short_mac_check_is_bundled_once_per_machine(self):
        alone = {"build-only", "quality", "build-probe", "s3d", "s3d-universal", "r4d4", "r4d5", "r4v", "r4v-universal", "d2",
                 "d3-guard", "d3-snapshot", "d3-snapshot-universal"}
        for platform in ("macos-x86_64", "macos-arm64"):
            operations = [operation for machine, bundled in check_workflow.MAC_BUNDLES.values() if machine == platform
                          for operation in bundled]
            self.assertEqual(len(operations), 43)
            self.assertEqual(set(operations), set(check_workflow.NATIVE_OPERATIONS) - alone)
        minutes = {name: self.document["jobs"][name]["timeout-minutes"] for name in check_workflow.MAC_BUNDLES}
        self.assertEqual(minutes, {
            "mac-intel-1": 225, "mac-intel-2": 190, "mac-intel-3": 200, "mac-intel-4": 170, "mac-intel-5": 200, "mac-intel-6": 170,
            "mac-intel-7": 280, "mac-intel-8": 285, "mac-intel-9": 190, "mac-intel-tools-1": 145,
            "mac-intel-tools-2": 80, "mac-intel-tools-3": 80, "mac-intel-tools-4": 140, "mac-apple-1": 315,
            "mac-apple-2": 355, "mac-apple-3": 295, "mac-apple-4": 350, "mac-apple-5": 345, "mac-apple-6": 190, "mac-apple-tools-1": 265,
            "mac-apple-tools-2": 140})

    def test_a_bundle_has_the_fixed_order_of_steps_and_limits(self):
        timeouts = check_workflow.operation_timeouts()
        for name, (platform, operations) in check_workflow.MAC_BUNDLES.items():
            job, tools = self.document["jobs"][name], "-tools-" in name
            with self.subTest(name=name):
                self.assertEqual(job["runs-on"], check_workflow.RUNNERS[platform])
                self.assertEqual(job["needs"], ["combine", "mac-tools"] if tools else "combine")
                steps = job["steps"]
                self.assertEqual(steps[:3], self.document["jobs"]["build"]["steps"][:3])
                self.assertEqual(steps[3]["run"], f"python3 -B native/ci/build.py prepare --platform {platform}")
                self.assertEqual([step["with"].get("name") or step["with"]["pattern"] for step in steps[4:6 + tools]],
                                 [f"native-build-{platform}", "native-universal"] + [f"mac-tools-{platform}"] * tools)
                checks = steps[6 + tools:]
                self.assertEqual([step["run"] for step in checks], [
                    "python3 -B native/ci/build.py verify-universal" if operation == "verify-universal"
                    else f"python3 -B native/ci/build.py {operation} --platform {platform}" for operation in operations])
                self.assertEqual([step["timeout-minutes"] for step in checks], [timeouts[operation] for operation in operations])
                self.assertTrue(all(step["name"].startswith(operation + " ") for step, operation in zip(checks, operations)))
                self.assertEqual({step["if"] for step in checks}, {"${{ !cancelled() }}"})
                self.assertFalse(any({"if", "timeout-minutes"} & set(step) for step in steps[:6 + tools]))
                self.assertEqual(job["timeout-minutes"], 15 + sum(step["timeout-minutes"] for step in checks) + 5)

    def test_the_opened_form_has_one_job_for_each_operation(self):
        jobs = opened_workflow()["jobs"]
        self.assertFalse(set(jobs) & set(check_workflow.MAC_BUNDLES))
        for operation, (platforms, needs, tar, tools) in check_workflow.NATIVE_OPERATIONS.items():
            job = jobs["build" if operation == "build-only" else operation]
            with self.subTest(operation=operation):
                # R4V の Mac は、1 機種を何本かに分けるので(#592)、本の数だけ同じ機種の行が並ぶ。ほかは 1 機種に 1 行。
                parts = check_workflow.r4v_parts if operation in check_workflow.R4V_TIMEOUTS else lambda name, platform: [None]
                self.assertEqual([(row["platform"], row.get("part")) for row in job["strategy"]["matrix"]["include"]],
                                 [(name, part) for name in build.TARGETS if name in platforms for part in parts(operation, name)])
                self.assertEqual(job["needs"], [needs, "mac-tools"] if tools else needs)
                self.assertFalse(any("if" in step for step in job["steps"]))
        # 開いても、もとの控えは変わらない。
        before = copy.deepcopy(self.document)
        check_workflow.open_bundles(self.document)
        self.assertEqual(self.document, before)

    def test_an_empty_matrix_is_rejected_before_opening(self):
        # 開くと Mac の行が足されるので、開いた形だけを見ると空だったことが分からない。
        def add_empty(jobs):
            jobs["r4e-universal"] = check_workflow.single_job("r4e-universal")
            jobs["distribution"]["needs"].append("r4e-universal")
        self.assertEqual(self.changed(add_empty)[:1], ["r4e-universal: 開く前のジョブの matrix に機種が 1 つもありません(include が空です)"])

    # (b) 例外(if・手順の上限)を広げる変異
    def test_changed_conditions_and_limits_are_rejected(self):
        def check(jobs, name="mac-intel-1"):
            return jobs[name]["steps"][-1]
        changes = {f"if {value}": lambda jobs, value=value: check(jobs).update({"if": value}) for value in (
            "${{ always() }}", "always()", "${{ success() || failure() }}", "!cancelled()", "${{!cancelled()}}",
            "${{ !cancelled()  }}", "${{ !cancelled() }} ", "${{ !cancelled() || true }}", True)}
        changes.update({
            "no if": lambda jobs: check(jobs).pop("if"),
            "no step limit": lambda jobs: check(jobs).pop("timeout-minutes"),
            "longer step": lambda jobs: check(jobs).update({"timeout-minutes": check(jobs)["timeout-minutes"] + 1}),
            "shorter step": lambda jobs: check(jobs).update({"timeout-minutes": check(jobs)["timeout-minutes"] - 1}),
            "string limit": lambda jobs: check(jobs).update({"timeout-minutes": str(check(jobs)["timeout-minutes"])}),
            "job shorter than steps": lambda jobs: jobs["mac-intel-1"].update({"timeout-minutes": 204}),
            "job limit": lambda jobs: jobs["mac-intel-1"].update({"timeout-minutes": 226}),
            "no job limit": lambda jobs: jobs["mac-intel-1"].pop("timeout-minutes"),
            "continue step": lambda jobs: check(jobs).update({"continue-on-error": True}),
            "continue step false": lambda jobs: check(jobs).update({"continue-on-error": False}),
            "continue job": lambda jobs: jobs["mac-intel-1"].update({"continue-on-error": True}),
            "runner": lambda jobs: jobs["mac-intel-1"].update({"runs-on": "macos-15"}),
            "platform": lambda jobs: check(jobs).update(run=check(jobs)["run"].replace("x86_64", "arm64")),
            "needs": lambda jobs: jobs["mac-intel-1"].update(needs="build"),
            "tools without need": lambda jobs: jobs["mac-intel-1"].update(needs=["combine", "mac-tools"]),
            "tools": lambda jobs: jobs["mac-intel-1"]["steps"].insert(6, copy.deepcopy(jobs["mac-intel-tools-1"]["steps"][6])),
            "no tools": lambda jobs: jobs["mac-intel-tools-1"]["steps"].pop(6),
            "order": lambda jobs: jobs["mac-intel-1"]["steps"].insert(6, jobs["mac-intel-1"]["steps"].pop()),
            "upload": lambda jobs: jobs["mac-intel-1"]["steps"].append(copy.deepcopy(jobs["build"]["steps"][-1])),
            "permissions": lambda jobs: jobs["mac-intel-1"].update(permissions={"contents": "read"}),
            "renamed": lambda jobs: jobs.update({"mac-intel-99": jobs.pop("mac-intel-1")}),
            "other name": lambda jobs: jobs.update({"short-checks": jobs.pop("mac-intel-1")}),
            "copied": lambda jobs: jobs.update({"mac-intel-99": copy.deepcopy(jobs["mac-intel-1"])}),
        })
        for index in range(6):
            changes[f"if on preparation {index}"] = lambda jobs, index=index: jobs["mac-intel-1"]["steps"][index].update(
                {"if": "${{ !cancelled() }}"})
            changes[f"limit on preparation {index}"] = lambda jobs, index=index: jobs["mac-intel-1"]["steps"][index].update(
                {"timeout-minutes": 5})
        changes["if on tools"] = lambda jobs: jobs["mac-intel-tools-1"]["steps"][6].update({"if": "${{ !cancelled() }}"})
        for label, change in changes.items():
            with self.subTest(change=label):
                self.assertTrue(self.changed(change))
        for name in check_workflow.MAC_BUNDLES:
            with self.subTest(bundle=name):
                problems = self.changed(lambda jobs: check(jobs, name).update({"if": "${{ always() }}"}))
                self.assertTrue(any(problem.startswith(name + ": まとめたジョブが、表") for problem in problems))
                # 開かないので、今までの決まりでも不合格になる。
                self.assertIn("検査対象外の設定は使えません: if", problems)

    def test_the_exception_does_not_spread_to_other_jobs_and_workflows(self):
        others = [name for name in self.document["jobs"] if name not in check_workflow.MAC_BUNDLES]
        for name in others:
            for index in (0, 1, -1):
                for setting in ({"if": "${{ !cancelled() }}"}, {"timeout-minutes": 30}, {"continue-on-error": False}):
                    if index != -1 and "if" not in setting:
                        continue
                    document = {**self.document, "jobs": {**self.document["jobs"], name: copy.deepcopy(self.document["jobs"][name])}}
                    document["jobs"][name]["steps"][index].update(setting)
                    with self.subTest(name=name, index=index, setting=setting):
                        self.assertTrue(check_workflow.check_document(document))
            with self.subTest(name=name, setting="job if"):
                self.assertTrue(check_workflow.check_document(
                    {**self.document, "jobs": {**self.document["jobs"], name: {**self.document["jobs"][name], "if": "true"}}}))
        # 別のワークフローには、同じ形のまとめたジョブも置けない。
        dist = make_dist.read_json(source_hash.ROOT / ".github/workflows/dist-check.yml")
        folder = self.root / ".github/workflows"
        self.write_native(self.document)
        make_dist.write_json(folder / "dist-check.yml", dist)
        self.assertEqual(check_workflow.check_workflows(self.root), [])
        condition, bundled = copy.deepcopy(dist), copy.deepcopy(dist)
        next(iter(condition["jobs"].values()))["steps"][-1]["if"] = "${{ !cancelled() }}"
        bundled["jobs"]["mac-intel-1"] = self.document["jobs"]["mac-intel-1"]
        for changed in (condition, bundled):
            make_dist.write_json(folder / "dist-check.yml", changed)
            problems = check_workflow.check_workflows(self.root)
            self.assertTrue(problems)
            self.assertTrue(all(problem.startswith("dist-check.yml:") for problem in problems))

    # (c) 抜け・重なり・入れ替え
    def test_an_operation_removed_from_both_the_table_and_the_workflow_is_found(self):
        for name, (platform, operations) in list(check_workflow.MAC_BUNDLES.items()):
            for operation in operations:
                rest = tuple(item for item in operations if item != operation)
                with self.subTest(platform=platform, operation=operation), \
                        mock.patch.dict(check_workflow.MAC_BUNDLES, {name: (platform, rest)}):
                    jobs = {key: job for key, job in self.document["jobs"].items() if key != name}
                    if rest:
                        jobs[name] = check_workflow.bundle_job(name)
                    else:
                        # 操作が 1 つだけのジョブは、操作を消すとジョブごと無くなる。空の行が残っても、表の検査が止める。
                        self.assertTrue(any("操作が空か" in problem for problem in check_workflow.bundle_table_problems()))
                        del check_workflow.MAC_BUNDLES[name]
                    document = {**self.document, "jobs": jobs}
                    self.assertIn(f"{operation}: {platform} の検査がありません", check_workflow.check_native_required(document))

    def test_a_removed_row_of_any_separate_job_is_found(self):
        # Linux の全部の操作と、まとめていない Mac の検査。
        for name, job in self.document["jobs"].items():
            rows = job.get("strategy", {}).get("matrix", {}).get("include", [])
            for index, row in enumerate(rows):
                document = {**self.document, "jobs": {**self.document["jobs"], name: copy.deepcopy(job)}}
                document["jobs"][name]["strategy"]["matrix"]["include"].pop(index)
                operation = "build-only" if name == "build" else name
                # 1 機種を何本かに分けた行(R4V の Mac。#592)は、1 本消しても機種は残る。本の名前まで言い当てること。
                expected = (f"{name}: matrix に足りない行があります: {row['platform']} の {row['part']}(1 行)" if "part" in row
                            else f"{operation}: {row['platform']} の検査がありません")
                with self.subTest(name=name, platform=row["platform"], part=row.get("part")):
                    self.assertIn(expected, check_workflow.check_native_required(document))
        counted = {(name, row["platform"]) for name, job in self.document["jobs"].items()
                   for row in job.get("strategy", {}).get("matrix", {}).get("include", [])}
        self.assertEqual({(name, platform) for name, platform in counted if platform.startswith("linux-")}, {
            ("build" if operation == "build-only" else operation, platform)
            for operation, row in check_workflow.NATIVE_OPERATIONS.items() for platform in row[0] if platform.startswith("linux-")})

    def test_overlaps_and_wrong_tables_are_rejected(self):
        bundles = check_workflow.MAC_BUNDLES
        intel = bundles["mac-intel-2"][1]
        cases = {
            "重なっています": {"mac-intel-2": ("macos-x86_64", (*intel, "r4e"))},
            "同じジョブに 2 回": {"mac-intel-2": ("macos-x86_64", (*intel, intel[0]))},
            "道具を入れる検査と入れない検査": {"mac-intel-2": ("macos-x86_64", (*intel, "r4c"))},
            "で流しません": {"mac-intel-2": ("macos-x86_64", (*intel, "d2"))},
            "linux": {"mac-intel-2": ("linux-x86_64", intel)},
            "入れ替え": {"mac-intel-1": ("macos-arm64", bundles["mac-intel-1"][1])},
            "空": {"mac-intel-2": ("macos-x86_64", ())},
            "表に無い": {"mac-intel-2": ("macos-x86_64", (*intel, "r4z"))},
            "360 分未満": {"mac-intel-3": ("macos-x86_64", (*bundles["mac-intel-3"][1], *bundles["mac-intel-1"][1])),
                         "mac-intel-1": ("macos-x86_64", ())},
            "名前": {"short": ("macos-x86_64", ("s3d",))},
        }
        self.assertEqual(check_workflow.bundle_table_problems(), [])
        for label, change in cases.items():
            with self.subTest(case=label), mock.patch.dict(bundles, change):
                self.assertTrue(check_workflow.bundle_table_problems())
                self.assertTrue(self.problems(self.document))
                self.write_native(self.document)
                before = (self.root / ".github/workflows/native.yml").read_bytes()
                with self.assertRaisesRegex(ValueError, "MAC_BUNDLES"):
                    check_workflow.write_bundles(self.root)
                self.assertEqual((self.root / ".github/workflows/native.yml").read_bytes(), before)
        with mock.patch.dict(bundles, {"mac-intel-2": ("macos-x86_64", (*intel, "r4e"))}):
            self.assertIn("r4e: macos-x86_64 の検査が、まとめたジョブに重なっています: mac-intel-1・mac-intel-2",
                          check_workflow.bundle_table_problems())

    def test_a_bundled_check_cannot_also_run_in_a_separate_row(self):
        row = {"platform": "macos-x86_64", "runner": "macos-15-intel"}
        problems = self.changed(lambda jobs: jobs["r4e"]["strategy"]["matrix"]["include"].append(row))
        self.assertIn("r4e: macos-x86_64 の検査が重なっています(2 回)", problems)
        problems = self.changed(lambda jobs: jobs["r4e"]["steps"].append(copy.deepcopy(jobs["r4e"]["steps"][-1])))
        self.assertIn("r4e: linux-x86_64 の検査が重なっています(2 回)", problems)

    def test_a_separate_row_is_accepted_when_the_table_leaves_it_out(self):
        # 今の書き方(1 操作 1 ジョブの Mac の行)も受け付ける。
        platform, operations = check_workflow.MAC_BUNDLES["mac-intel-2"]
        self.assertEqual(operations, ("r4n-universal", "r4q"))
        document = copy.deepcopy(self.document)
        row = {"platform": platform, "runner": "macos-15-intel"}
        document["jobs"]["r4q"]["strategy"]["matrix"]["include"].append(row)
        document["jobs"]["r4n-universal"] = check_workflow.single_job("r4n-universal")
        document["jobs"]["r4n-universal"]["strategy"]["matrix"]["include"].append(row)
        with mock.patch.dict(check_workflow.MAC_BUNDLES):
            del check_workflow.MAC_BUNDLES["mac-intel-2"]
            self.assertTrue(self.problems(document))
            document = self.rebuilt(document)
            self.assertNotIn("mac-intel-2", document["jobs"])
            self.assertEqual(self.problems(document), [])

    def test_a_missing_bundle_and_malformed_jobs_are_rejected(self):
        for name in check_workflow.MAC_BUNDLES:
            with self.subTest(missing=name):
                self.assertTrue(any(problem.startswith(f"{name}: 表 MAC_BUNDLES のまとめたジョブがありません")
                                    for problem in self.changed(lambda jobs: jobs.pop(name))))
        for value in (None, [], "x", {}, {"steps": []}, {"steps": [None]}, {"strategy": None, "steps": []},
                      {"strategy": {"matrix": {"include": None}}, "steps": []}):
            for name in ("mac-intel-1", "r4n", "distribution"):
                with self.subTest(name=name, value=value):
                    self.assertTrue(self.changed(lambda jobs: jobs.update({name: copy.deepcopy(value)})))

    # (d) build を分けた 3 つと S3D
    def test_the_split_build_and_s3d_stay_required(self):
        for name in ("build", "quality", "build-probe", "s3d"):
            for index in range(4):
                with self.subTest(name=name, row=index):
                    self.assertTrue(self.changed(lambda jobs: jobs[name]["strategy"]["matrix"]["include"].pop(index)))
        for name in ("build", "quality", "build-probe"):
            for label, change in {
                    "no python": lambda jobs: jobs[name]["steps"].pop(2),
                    "late python": lambda jobs: jobs[name]["steps"].append(jobs[name]["steps"].pop(2)),
                    "no job": lambda jobs: jobs.pop(name),
                    "timeout": lambda jobs: jobs[name].update({"timeout-minutes": jobs[name]["timeout-minutes"] + 5}),
                    "fixed platform": lambda jobs: next(
                        step for step in jobs[name]["steps"] if "build.py " in step.get("run", "") and "prepare" not in step["run"]
                    ).update(run=f"python3 -B native/ci/build.py {'build-only' if name == 'build' else name} --platform linux-x86_64")}.items():
                with self.subTest(name=name, change=label):
                    self.assertTrue(self.changed(change))
        # 操作の名前が変わっても、S3D の必須の検査は止まらない。
        for operation in ("build-only", "build", None):
            document = opened_workflow()
            del document["jobs"]["s3d"]
            if operation is None:
                del document["jobs"]["build"]
            else:
                document["jobs"]["build"]["steps"][4]["run"] = f"python3 -B native/ci/build.py {operation} --platform '${{{{ matrix.platform }}}}'"
                self.assertIn("S3D の比較のジョブ(s3d)が 1 つ必要です", check_workflow.check_s3d_jobs(document["jobs"]))
            with self.subTest(operation=operation):
                self.assertIn("S3D の比較のジョブ(s3d)が 1 つ必要です", check_workflow.check_native_required(document))
        # native.yml のジョブ build で、分ける前の操作は流さない。
        self.assertTrue(self.changed(lambda jobs: jobs["build"]["steps"][4].update(
            run="python3 -B native/ci/build.py build --platform '${{ matrix.platform }}'")))

    def test_a_separate_job_must_receive_the_right_artifact_and_wait_for_the_right_job(self):
        for name in ("r4u", "r4j", "r4q", "r4d1", "r4d2", "r4d2b", "r4d3"):
            with self.subTest(name=name):
                self.assertTrue(self.changed(lambda jobs: jobs[name].update(needs="policy")))
                self.assertTrue(self.changed(lambda jobs: jobs[name]["steps"][-1].update(
                    run=f"python3 -B native/ci/build.py {name} --platform linux-x86_64")))
        self.assertTrue(self.changed(lambda jobs: jobs["build-probe"]["steps"].pop(4)))
        self.assertTrue(self.changed(lambda jobs: jobs["build-probe"]["steps"][4]["with"].update(name="native-universal")))

    # (e) distribution が待つ範囲
    def test_distribution_waits_for_every_check(self):
        jobs = self.document["jobs"]
        needs = jobs["distribution"]["needs"]
        self.assertEqual(sorted(needs), sorted(set(jobs) - {"distribution", "policy", "mac-tools"}))
        # 前から待っていた 17 件の操作は、Mac だけだった 8 件を含めて、待つジョブのどれかに入っている。
        waited = {operation for name in needs for operation, _, _ in check_workflow.job_operations(jobs[name])}
        self.assertLessEqual(DISTRIBUTION_NEEDS_BEFORE_603 - {"build", "combine"}, waited)
        self.assertLessEqual({"build", "combine"}, set(needs))
        # 除いた 2 つは、待つジョブを経て間接に待っている。
        self.assertEqual({jobs["build"]["needs"], jobs["quality"]["needs"], jobs["mac-tools"]["needs"]}, {"policy"})
        self.assertIn("mac-tools", jobs["s3d"]["needs"])
        for name in needs:
            with self.subTest(removed=name):
                problems = self.changed(lambda jobs: jobs["distribution"]["needs"].remove(name))
                self.assertIn(f'{name}: 検査のジョブなので、distribution の needs に "{name}" を足してください'
                              "(python3 -B native/ci/check_workflow.py --write-bundles でも直せます)", problems)
        for value in ("policy", "mac-tools", "distribution", "build", "verify-universal", "no-such-job", None, {}):
            with self.subTest(added=value):
                self.assertTrue(self.changed(lambda jobs: jobs["distribution"]["needs"].append(value)))
        for value in ("build", None, {}, []):
            with self.subTest(needs=value):
                self.assertTrue(self.changed(lambda jobs: jobs["distribution"].update(needs=value)))
        problems = self.changed(lambda jobs: jobs["distribution"]["needs"].append("verify-universal"))
        self.assertTrue(any('distribution の needs から "verify-universal" を消してください' in problem for problem in problems))

    def test_a_new_job_can_be_added_later_by_the_documented_steps(self):
        # 後から来るブランチは、今の形のジョブを足し、NATIVE_OPERATIONS に 1 行足し、--write-bundles を流す。
        known = check_workflow.native_build_command

        def command(value):
            match = re.match(r"python3 -B native/ci/build\.py (r4z(?:-universal)?) ", value) if isinstance(value, str) else None
            return match[1] if match else known(value)
        limits = {**check_workflow.operation_timeouts(), "r4z": 90, "r4z-universal": 90}
        rows = {"r4z": ({"linux-x86_64", "linux-arm64"}, "build", "cpu", False),
                "r4z-universal": ({"macos-x86_64", "macos-arm64"}, "combine", "universal", False)}
        with mock.patch.object(check_workflow, "native_build_command", command), \
                mock.patch.object(check_workflow, "operation_timeouts", return_value=limits):
            for operation, row in rows.items():
                document = copy.deepcopy(self.document)
                with mock.patch.dict(check_workflow.NATIVE_OPERATIONS, {operation: row}):
                    job = document["jobs"][operation] = check_workflow.single_job(operation)
                    job["strategy"]["matrix"]["include"] = [{"platform": platform, "runner": check_workflow.RUNNERS[platform]}
                                                            for platform in sorted(row[0])]
                    with self.subTest(operation=operation, step="needs"):
                        # needs の入れ忘れだけが残り、直し方が文に出る。
                        self.assertEqual(self.problems(document), [
                            f'{operation}: 検査のジョブなので、distribution の needs に "{operation}" を足してください'
                            "(python3 -B native/ci/check_workflow.py --write-bundles でも直せます)"])
                    document = self.rebuilt(document)
                    self.assertEqual(self.problems(document), [])
                    self.assertIn(operation, document["jobs"]["distribution"]["needs"])
                with self.subTest(operation=operation, step="table"):
                    self.assertTrue(any("NATIVE_OPERATIONS にありません" in problem for problem in self.problems(document)))
                # まとめるときは、Mac の行を消し、MAC_BUNDLES に足して、もう一度書き出す。
                if operation == "r4z-universal":
                    machine, operations = check_workflow.MAC_BUNDLES["mac-intel-2"]
                    with mock.patch.dict(check_workflow.NATIVE_OPERATIONS, {operation: row}), \
                            mock.patch.dict(check_workflow.MAC_BUNDLES, {"mac-intel-2": (machine, (*operations, operation))}):
                        document["jobs"][operation]["strategy"]["matrix"]["include"].pop()
                        document = self.rebuilt(document)
                        self.assertEqual(self.problems(document), [])
                        self.assertEqual(document["jobs"]["mac-intel-2"]["timeout-minutes"], 280)

    # (f) --write-bundles
    def test_write_bundles_repairs_the_workflow(self):
        broken = copy.deepcopy(self.document)
        broken["jobs"]["mac-intel-1"]["steps"][-1]["if"] = "${{ always() }}"
        del broken["jobs"]["mac-apple-5"]
        broken["jobs"]["mac-intel-99"] = copy.deepcopy(broken["jobs"]["mac-intel-2"])
        broken["jobs"]["distribution"]["needs"] = ["build", "no-such-job"]
        self.write_native(broken)
        for arguments, code in (([], 1), (["--write-bundles"], 0), ([], 0)):
            with mock.patch.object(sys, "argv", ["check_workflow.py", "--root", str(self.root), *arguments]), \
                    contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(check_workflow.main(), code)
        repaired = mac_scope_form.remove_scope(make_dist.read_json(self.root / ".github/workflows/native.yml"))
        self.assertEqual(set(repaired["jobs"]), set(self.document["jobs"]))
        self.assertEqual({name: job for name, job in repaired["jobs"].items() if name != "distribution"},
                         {name: job for name, job in self.document["jobs"].items() if name != "distribution"})


class MacCoverageTests(unittest.TestCase):
    """前の版の(機種, 操作)が、今の native.yml に 1 回ずつあることの確かめ(#603)。"""

    @staticmethod
    def before():
        """build を分ける前の形: 開いた形から quality と build-probe を消し、build の操作を戻す。"""
        document = opened_workflow()
        jobs = document["jobs"]
        del jobs["quality"], jobs["build-probe"]
        jobs["build"]["steps"][4]["run"] = "python3 -B native/ci/build.py build --platform '${{ matrix.platform }}'"
        return document

    def test_the_actual_workflow_covers_the_earlier_form(self):
        self.assertEqual(mac_coverage.compare([self.before()], actual_workflow()), ([], [], []))
        # 比べる向きを替えても同じ(build は 3 つに開いて比べる)。
        self.assertEqual(mac_coverage.compare([actual_workflow()], self.before()), ([], [], []))
        # check_workflow.py の表とは別に数えた集合が、表と同じ。
        counted = {(platform, operation) for platform, operation, _ in mac_coverage.operations(actual_workflow())}
        table = {(platform, operation) for operation, row in check_workflow.NATIVE_OPERATIONS.items() for platform in row[0]}
        self.assertEqual(counted, table | {("macos-x86_64", "mac-tools"), ("macos-arm64", "combine"),
                                           ("linux-x86_64", "package"), ("linux-x86_64", "test")})

    def test_missing_repeated_and_added_operations_are_listed(self):
        now = actual_workflow()
        steps = now["jobs"]["mac-intel-1"]["steps"]
        self.assertEqual(steps[-1]["name"], "implement-guard-compare-universal の検査")
        del steps[-1]
        now["jobs"]["r4q"]["strategy"]["matrix"]["include"].pop()
        now["jobs"]["mac-apple-1"]["steps"].append(copy.deepcopy(now["jobs"]["mac-apple-2"]["steps"][-1]))
        now["jobs"]["new"] = {"runs-on": "macos-15", "steps": [{"run": "python3 -B native/ci/build.py r4z --platform macos-arm64"}]}
        self.assertEqual(mac_coverage.compare([self.before()], now), (
            [("linux-arm64", "r4q"), ("macos-x86_64", "implement-guard-compare-universal")],
            [("macos-arm64", "implement-guard-take")], [("macos-arm64", "r4z")]))
        # 前の版が複数なら、和と比べる。
        self.assertEqual(mac_coverage.compare([self.before(), now], actual_workflow()), ([("macos-arm64", "r4z")], [], []))

    def test_commands_and_machines_it_cannot_read_are_errors(self):
        for job in ({"runs-on": "self-hosted", "steps": [{"run": "python3 -B native/ci/build.py r4e"}]},
                    {"runs-on": "macos-15", "steps": [{"run": "python3 -B native/ci/build.py --platform x r4e"}]},
                    {"runs-on": "macos-15", "steps": [{"run": "python3 -B native/ci/build.py r4e --platform macos-x86_64"}]}):
            with self.subTest(job=job), self.assertRaises(ValueError):
                mac_coverage.operations({"jobs": {"x": job}})

    def test_the_command_reads_every_revision_and_reports_the_result(self):
        old = json.dumps(self.before()).encode()
        extra = self.before()
        extra["jobs"]["r4z"] = {"runs-on": "macos-15", "steps": [{"run": "python3 -B native/ci/build.py r4z --platform macos-arm64"}]}
        shown = {"one": old, "two": json.dumps(extra).encode()}

        def git(root, operation, target):
            self.assertEqual((root, operation), (source_hash.ROOT, "show"))
            revision, _, path = target.partition(":")
            self.assertEqual(path, ".github/workflows/native.yml")
            return shown[revision]
        for revisions, code, text in ((["one"], 0, "抜け: 0\n重なり: 0\n足した操作: 0\n"),
                                      (["one", "two"], 1, "抜け: 1\n  macos-arm64 r4z\n")):
            arguments = [item for revision in revisions for item in ("--before", revision)]
            with self.subTest(revisions=revisions), mock.patch.object(mac_coverage, "git", side_effect=git), \
                    mock.patch.object(sys, "argv", ["mac_coverage.py", *arguments]), \
                    contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(mac_coverage.main(), code)
            self.assertIn(text, output.getvalue())
            self.assertIn("macos-x86_64(54): ", output.getvalue())
        for arguments in ([], ["--before=--output=x"]):
            with self.subTest(arguments=arguments), mock.patch.object(sys, "argv", ["mac_coverage.py", *arguments]), \
                    contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                mac_coverage.main()


if __name__ == "__main__":
    unittest.main()
