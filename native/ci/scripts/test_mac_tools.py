"""Intel Mac の比較の道具(#569)の保存・受け渡し・配置と、差し替えや取り違えの検出を確かめる。

/usr/local の代わりに一時フォルダを使い、brew と otool は差し替えるので、Linux でも流れる。
"""

import contextlib
import copy
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import binary_tools
import mac_tools
import make_dist


KEGS = {"bash": "5.3.20", "grep": "3.12", "coreutils": "9.12_1", "findutils": "4.11.0", "openssl@4": "4.1.1"}
IDENTITY = {"schema_version": 1, "platform": "macos-x86_64", "source_commit": "a" * 40, "source_input_sha256": "b" * 64,
            "run_id": "123"}
MACHO = b"\xcf\xfa\xed\xfe"


class MacToolsCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="mac-tools-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.commands = []
        self.libraries = ["/usr/lib/libSystem.B.dylib"]
        self.patch("check_machine")
        self.patch("identity", side_effect=lambda: dict(IDENTITY))
        self.patch("git_path", return_value="/usr/bin/git")
        self.patch("run", side_effect=self.run_command)
        self.work = self.use_machine("one")

    def patch(self, name, **settings):
        patcher = mock.patch.object(mac_tools, name, **settings)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def use_machine(self, name):
        """別の機械の代わりに、別の PREFIX と作業フォルダへ切り替える。"""
        patcher = mock.patch.object(mac_tools, "PREFIX", self.root / name / "local")
        self.addCleanup(patcher.stop)
        patcher.start()
        work = self.root / name / "work"
        work.mkdir(parents=True)
        return work

    def run_command(self, argv, *, capture=False):
        """brew と otool だけを差し替える。道具の --version は、置いた実物を起動する。"""
        argv = list(map(str, argv))
        self.commands.append(argv)
        if argv[:2] == ["brew", "install"]:
            self.install()
            return None
        if argv[:2] == ["brew", "deps"]:
            return "openssl@4\n"
        if argv[:3] == ["brew", "link", "--overwrite"]:
            for name in argv[3:]:
                self.link(name)
            return None
        if argv[:2] == ["brew", "unlink"]:
            self.unlink(argv[2])
            return None
        if argv[0] == "brew":
            raise AssertionError(f"使わないはずの brew の操作です: {argv}")
        if argv[0] == "otool":
            return "".join(f"{path}:\n" + "".join(f"\t{library} (compatibility version 1.0.0, current version 1.0.0)\n"
                                                  for library in self.libraries) for path in argv[2:])
        return subprocess.run(argv, check=True, stdout=subprocess.PIPE, text=True).stdout

    @staticmethod
    def linked(name):
        return mac_tools.PREFIX / "var/homebrew/linked" / name

    def link(self, name, version=None):
        """brew link の動き: 最も新しい版をつなぐ。その版がつながっていれば何もせず、別の版がつながっていれば失敗する。"""
        if version is None:
            version = max((path.name for path in (mac_tools.PREFIX / "Cellar" / name).iterdir()),
                          key=lambda text: [int(number) for number in re.findall("[0-9]+", text)])
        keg = mac_tools.PREFIX / "Cellar" / name / version
        record = self.linked(name)
        if record.is_symlink():
            if record.resolve() == keg.resolve():
                return
            raise subprocess.CalledProcessError(1, ["brew", "link", name])
        record.parent.mkdir(parents=True, exist_ok=True)
        record.symlink_to(f"../../../Cellar/{name}/{version}")
        for tool, formula in mac_tools.LINKED_TOOLS.items():
            if formula == name:
                target = mac_tools.PREFIX / "bin" / tool
                target.parent.mkdir(exist_ok=True)
                target.unlink(missing_ok=True)
                target.symlink_to(f"../Cellar/{name}/{version}/bin/{tool}")

    def unlink(self, name):
        self.linked(name).unlink()
        for tool, formula in mac_tools.LINKED_TOOLS.items():
            if formula == name:
                (mac_tools.PREFIX / "bin" / tool).unlink()

    def install(self):
        for name, version in KEGS.items():
            keg = mac_tools.PREFIX / "Cellar" / name / version
            (keg / "bin").mkdir(parents=True)
            (keg / "INSTALL_RECEIPT.json").write_text(name, encoding="utf-8")
            (keg / "INSTALL_RECEIPT.json").chmod(0o444)
            (keg / "bin/program").write_bytes(MACHO + name.encode())
            (keg / "bin/program").chmod(0o555)
            (keg / "bin/alias").symlink_to("program")
            os.link(keg / "bin/program", keg / "bin/same-file")
            # 既定と違う権限のフォルダ。
            (keg / "private").mkdir()
            (keg / "private").chmod(0o711)
            (mac_tools.PREFIX / "opt").mkdir(exist_ok=True)
            (mac_tools.PREFIX / "opt" / name).symlink_to(f"../Cellar/{name}/{version}")
        for tool, path in mac_tools.VERSION_TOOLS.items():
            formula = path.split("/")[0]
            target = mac_tools.PREFIX / "opt" / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(f"#!/bin/sh\necho '{tool} {KEGS[formula]}'\necho more\n", encoding="utf-8")
            target.chmod(0o755)
        for tool, name in mac_tools.LINKED_TOOLS.items():
            program = mac_tools.PREFIX / "Cellar" / name / KEGS[name] / "bin" / tool
            if not program.exists():
                program.write_text(tool, encoding="utf-8")
            self.link(name, KEGS[name])

    def pack(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            mac_tools.pack(self.work)
        return output.getvalue()

    def restore(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            mac_tools.restore(self.work)
        return output.getvalue()

    def transfer(self):
        """1 台目で用意した物を、2 台目の受け取り専用のフォルダへ写す。"""
        self.pack()
        source = self.work / "mac-tools"
        self.work = self.use_machine("two")
        self.commands.clear()
        shutil.copytree(source, self.work / "mac-tools")
        return self.work / "mac-tools"

    def assert_rejected(self, message):
        """置く前に止まり、brew を 1 回も呼ばない。"""
        with self.assertRaisesRegex(ValueError, message):
            self.restore()
        self.assertEqual(self.commands, [])
        self.assertFalse((mac_tools.PREFIX / "Cellar").exists())


def tree(folder):
    """中身・権限・リンクの一覧。"""
    result = {}
    for path in sorted(folder.rglob("*")):
        if path.is_symlink():
            value = os.readlink(path)
        else:
            value = (path.stat().st_mode, path.read_bytes() if path.is_file() else None)
        result[str(path.relative_to(folder))] = value
    return result


class RoundTripTests(MacToolsCase):
    def test_the_tools_can_be_restored_again_on_the_same_machine(self):
        # まとめたジョブ(#603)では、道具を使う検査の数だけ、同じ機械・同じ作業フォルダで置き直す。
        self.transfer()
        self.restore()
        first = tree(mac_tools.PREFIX)
        for _ in range(2):
            self.restore()
            self.assertEqual(tree(mac_tools.PREFIX), first)

    def test_packed_tools_are_restored_with_the_same_content_modes_and_links(self):
        packed = json.loads(self.pack())
        original = tree(mac_tools.PREFIX)
        source = self.work / "mac-tools"
        self.assertEqual(sorted(path.name for path in source.iterdir()), ["mac-tools.json", "mac-tools.tar"])
        self.assertEqual(self.commands[0], ["brew", "install", "bash", "grep", "coreutils", "findutils"])
        # 実行時の依存は、4 つの道具の全部から求める。
        self.assertEqual([command for command in self.commands if command[:2] == ["brew", "deps"]],
                         [["brew", "deps", "--union", "--formula", "bash", "grep", "coreutils", "findutils"]])
        self.work = self.use_machine("two")
        self.commands.clear()
        shutil.copytree(source, self.work / "mac-tools")
        restored = json.loads(self.restore())
        self.assertEqual(tree(mac_tools.PREFIX), original)
        self.assertEqual([command for command in self.commands if command[0] == "brew"],
                         [["brew", "link", "--overwrite", "bash", "grep", "coreutils", "findutils"]])
        # どちらも、版の一覧とかかった秒を 1 行の JSON で出す。
        for operation, line in (("pack", packed), ("restore", restored)):
            self.assertEqual(line["mac_tools"], operation)
            self.assertEqual(line["kegs"], KEGS)
            self.assertEqual(line["versions"]["bash"], "bash 5.3.20")
            self.assertIsInstance(line["seconds"], float)

    def test_an_existing_keg_of_the_same_version_is_moved_aside_and_not_mixed(self):
        self.transfer()
        keg = mac_tools.PREFIX / "Cellar/bash/5.3.20"
        other = mac_tools.PREFIX / "Cellar/bash/5.3.3"
        for folder in (keg, other):
            folder.mkdir(parents=True)
            (folder / "old").write_text("old", encoding="utf-8")
        (mac_tools.PREFIX / "opt").mkdir()
        (mac_tools.PREFIX / "opt/bash").symlink_to("../Cellar/bash/5.3.3")
        self.restore()
        self.assertFalse((keg / "old").exists())
        self.assertTrue((other / "old").is_file())
        self.assertEqual(os.readlink(mac_tools.PREFIX / "opt/bash"), "../Cellar/bash/5.3.20")
        kept = list(self.work.glob("mac-tools-old-*/bash-5.3.20/old"))
        self.assertEqual([path.read_text(encoding="utf-8") for path in kept], ["old"])

    def preinstall(self, version):
        """受け取り側の機械に、元からつながっている bash を置く。"""
        program = mac_tools.PREFIX / "Cellar/bash" / version / "bin/bash"
        program.parent.mkdir(parents=True)
        program.write_text("old", encoding="utf-8")
        self.link("bash", version)

    def brew_commands(self):
        return [command[1:] for command in self.commands if command[0] == "brew"]

    LINK = ["link", "--overwrite", "bash", "grep", "coreutils", "findutils"]

    def test_an_older_or_the_same_linked_version_is_replaced(self):
        for version in ("5.3.3", "5.3.20"):
            with self.subTest(version=version):
                self.work = self.use_machine("pack-" + version)
                self.pack()
                source = self.work / "mac-tools"
                self.work = self.use_machine("restore-" + version)
                shutil.copytree(source, self.work / "mac-tools")
                self.preinstall(version)
                self.commands.clear()
                before = []
                place = mac_tools.place
                with mock.patch.object(mac_tools, "place", side_effect=lambda *args: (before.extend(self.brew_commands()), place(*args))):
                    self.restore()
                # つながっている道具だけを、置く前に外す。brew install は呼ばない。
                self.assertEqual(before, [["unlink", "bash"]])
                self.assertEqual(self.brew_commands(), [["unlink", "bash"], self.LINK])
                for tool, name in mac_tools.LINKED_TOOLS.items():
                    self.assertEqual((mac_tools.PREFIX / "bin" / tool).resolve(),
                                     mac_tools.PREFIX / "Cellar" / name / KEGS[name] / "bin" / tool)

    def test_a_newer_version_that_brew_links_again_is_rejected(self):
        # brew link は最も新しい版をつなぐので、記録より新しい版があれば、別の版のまま進まずに止まる。
        self.transfer()
        self.preinstall("5.3.21")
        with self.assertRaisesRegex(ValueError, "bin/bash が、記録した版の bash 5.3.20 を指していません"):
            self.restore()
        self.assertEqual(self.brew_commands(), [["unlink", "bash"], self.LINK])

    def test_every_representative_program_is_checked_after_linking(self):
        self.transfer()
        self.restore()
        for tool in mac_tools.LINKED_TOOLS:
            path = mac_tools.PREFIX / "bin" / tool
            target = os.readlink(path)
            for wrong in (None, "/bin/sh"):
                path.unlink()
                if wrong is not None:
                    path.symlink_to(wrong)
                with self.subTest(tool=tool, wrong=wrong), self.assertRaisesRegex(ValueError, f"bin/{tool} が"):
                    mac_tools.check_linked(KEGS)
                path.unlink(missing_ok=True)
                path.symlink_to(target)
        mac_tools.check_linked(KEGS)

    def test_pack_records_the_versions_the_source_and_the_hash(self):
        self.pack()
        record = make_dist.read_json(self.work / "mac-tools/mac-tools.json")
        self.assertEqual({key: record[key] for key in IDENTITY}, IDENTITY)
        self.assertEqual(record["kegs"], KEGS)
        self.assertEqual(set(record["versions"]), set(mac_tools.VERSION_TOOLS))
        self.assertEqual(record["sha256"], binary_tools.sha256(self.work / "mac-tools/mac-tools.tar"))

    def test_pack_stops_when_git_changes(self):
        mac_tools.git_path.side_effect = ["/usr/bin/git", "/other/git"]
        with self.assertRaisesRegex(ValueError, "Git の実体"):
            self.pack()

    def test_pack_checks_its_own_archive_like_the_receiver(self):
        # 道具のフォルダの外を指すリンクがあれば、渡す前に止まる。
        install = self.install

        def with_outside_link():
            install()
            (mac_tools.PREFIX / "Cellar/bash/5.3.20/outside").symlink_to("../../../opt/grep/bin")
        with mock.patch.object(self, "install", with_outside_link), self.assertRaisesRegex(ValueError, "外を指すリンク"):
            self.pack()


class TransferTests(MacToolsCase):
    def test_a_missing_artifact_stops_without_brew(self):
        self.assert_rejected("成果物がありません")
        (self.work / "mac-tools").mkdir()
        self.assert_rejected("一覧が一致しません")

    def test_missing_or_extra_files_are_rejected(self):
        folder = self.transfer()
        extra = folder / "extra"
        extra.write_text("x", encoding="utf-8")
        self.assert_rejected("一覧が一致しません")
        extra.unlink()
        for name in ("mac-tools.tar", "mac-tools.json"):
            with self.subTest(name=name):
                (folder / name).rename(self.work / name)
                self.assert_rejected("一覧が一致しません")
                (folder / name).symlink_to(self.work / name)
                self.assert_rejected("一覧が一致しません")
                (folder / name).unlink()
                (self.work / name).rename(folder / name)
        self.restore()

    def test_one_changed_byte_is_rejected(self):
        archive = self.transfer() / "mac-tools.tar"
        data = bytearray(archive.read_bytes())
        # 道具の中身の 1 バイトだけを変える(tar の形は壊れない)。
        data[data.index(MACHO + b"bash")] ^= 1
        archive.write_bytes(data)
        self.assert_rejected("SHA-256")

    def test_another_source_run_or_platform_is_rejected(self):
        path = self.transfer() / "mac-tools.json"
        record = make_dist.read_json(path)
        for key, value in (("schema_version", 2), ("platform", "macos-arm64"), ("source_commit", "c" * 40),
                           ("source_input_sha256", "d" * 64), ("run_id", "124")):
            with self.subTest(key=key):
                make_dist.write_json(path, {**record, key: value})
                self.assert_rejected(f"記録の {key} が一致しません")

    def test_missing_extra_or_malformed_record_items_are_rejected(self):
        path = self.transfer() / "mac-tools.json"
        record = make_dist.read_json(path)
        for key in record:
            with self.subTest(missing=key):
                make_dist.write_json(path, {name: value for name, value in record.items() if name != key})
                self.assert_rejected("項目が一致しません")
        make_dist.write_json(path, {**record, "extra": 1})
        self.assert_rejected("項目が一致しません")
        make_dist.write_json(path, [])
        self.assert_rejected("項目が一致しません")
        for kegs in ([], {}, {name: version for name, version in KEGS.items() if name != "grep"},
                     {**KEGS, "../x": "1"}, {**KEGS, "x": ".."}, {**KEGS, "x": "1/2"}, {**KEGS, "x": 1}):
            with self.subTest(kegs=kegs):
                make_dist.write_json(path, {**record, "kegs": kegs})
                self.assert_rejected("版の一覧が不正")
        make_dist.write_json(path, {**record, "versions": {}})
        self.assert_rejected("--version の一覧")

    def test_a_version_that_differs_after_placing_is_rejected(self):
        path = self.transfer() / "mac-tools.json"
        record = make_dist.read_json(path)
        for name in mac_tools.VERSION_TOOLS:
            changed = copy.deepcopy(record)
            changed["versions"][name] += "x"
            make_dist.write_json(path, changed)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "版が記録と違います"):
                self.restore()


class ArchiveTests(MacToolsCase):
    """SHA-256 が合っていても、危ない中身の tar は取り出さない。"""

    def reject(self, message, *extra, drop=None):
        """正しい tar に項目を足し(drop の項目は除き)、記録の SHA-256 も合わせてから置く。"""
        folder = self.folder
        with tarfile.open(self.good) as source, tarfile.open(folder / "mac-tools.tar", "w", format=tarfile.PAX_FORMAT) as output:
            for member in source.getmembers():
                if drop is None or not member.name.startswith(drop):
                    output.addfile(member, source.extractfile(member) if member.isreg() else None)
            for info in extra:
                output.addfile(info, io.BytesIO(b"x" * info.size))
        record = make_dist.read_json(folder / "mac-tools.json")
        make_dist.write_json(folder / "mac-tools.json",
                             {**record, "sha256": binary_tools.sha256(folder / "mac-tools.tar")})
        self.assert_rejected(message)

    def setUp(self):
        super().setUp()
        self.folder = self.transfer()
        self.good = self.work / "good.tar"
        shutil.copyfile(self.folder / "mac-tools.tar", self.good)

    @staticmethod
    def member(name, kind=tarfile.REGTYPE, link="", mode=0o644):
        info = tarfile.TarInfo(name)
        info.type, info.linkname, info.mode = kind, link, mode
        info.size = 1 if kind == tarfile.REGTYPE else 0
        return info

    def test_names_outside_the_tool_folders_are_rejected(self):
        for name in ("bash/5.3.20/../../../x", "../x", "bash/5.3.20/./x", "bash/5.3.20//x", "/bash/5.3.20/x"):
            with self.subTest(name=name):
                self.reject("名前が不正", self.member(name))
        for name in ("x", "bash", "bash/5.3.21/x", "zlib/1.3/x", "openssl/4.1.1/x"):
            with self.subTest(name=name):
                self.reject("一覧に無い道具", self.member(name))
        self.assertFalse((self.work / "x").exists())

    def test_links_that_leave_the_tool_folder_are_rejected(self):
        folder = "bash/5.3.20"
        for link in ("/etc/passwd", "../../../x", "../../grep/3.12/bin", "../..", "bin/../../5.3.21"):
            with self.subTest(link=link):
                self.reject("外を指すリンク", self.member(f"{folder}/link", tarfile.SYMTYPE, link))
        # 字面では中に見えても、別のリンクを経て外へ出る形。
        self.reject("外を指すリンク", self.member(f"{folder}/d", tarfile.DIRTYPE, mode=0o755),
                    self.member(f"{folder}/d/e", tarfile.DIRTYPE, mode=0o755),
                    self.member(f"{folder}/d/e/top", tarfile.SYMTYPE, "../.."),
                    self.member(f"{folder}/d/e/out", tarfile.SYMTYPE, "top/../../x"))

    def test_an_absolute_link_is_rejected_even_when_it_points_inside(self):
        # 取り出し先の絶対パスを指すリンクは、置いた後に切れる。
        stage = self.work / "stage"
        stage.mkdir()
        archive = self.work / "absolute.tar"
        with tarfile.open(archive, "w") as output:
            output.addfile(self.member("bash/5.3.20", tarfile.DIRTYPE, mode=0o755))
            output.addfile(self.member("bash/5.3.20/link", tarfile.SYMTYPE, str(stage / "bash/5.3.20")))
        with self.assertRaisesRegex(ValueError, "外を指すリンク"):
            mac_tools.unpack_archive(archive, stage, {"bash": "5.3.20"})

    def test_writing_through_a_link_is_rejected(self):
        folder = "bash/5.3.20"
        outside = self.root / "outside"
        outside.mkdir()
        for link in (str(outside), "bin"):
            with self.subTest(link=link):
                self.reject("親がフォルダではありません", self.member(f"{folder}/link", tarfile.SYMTYPE, link),
                            self.member(f"{folder}/link/x"))
        # Mac の既定の置き場は大小文字を区別しない。
        self.reject("親がフォルダではありません", self.member(f"{folder}/link", tarfile.SYMTYPE, "bin"),
                    self.member(f"{folder}/LINK/x"))
        self.reject("親がフォルダではありません", self.member(f"{folder}/bin/program/x"))
        self.reject("親がフォルダではありません", self.member(folder, tarfile.SYMTYPE, "../../grep/3.12"), drop=folder)
        self.assertEqual(list(outside.iterdir()), [])

    def test_duplicates_kinds_modes_and_missing_folders_are_rejected(self):
        for name in ("bash/5.3.20/bin/program", "bash/5.3.20/BIN/program"):
            with self.subTest(name=name):
                self.reject("重複", self.member(name))
        for kind in (tarfile.LNKTYPE, tarfile.FIFOTYPE, tarfile.CHRTYPE):
            with self.subTest(kind=kind):
                self.reject("種類か権限", self.member("bash/5.3.20/x", kind, "bash/5.3.20/bin/program"))
        self.reject("種類か権限", self.member("bash/5.3.20/x", mode=0o4755))
        self.reject("道具のフォルダがありません", drop="openssl@4/")
        with mock.patch.object(mac_tools, "MAX_BYTES", 10):
            self.reject("容量")

    def test_a_broken_archive_is_an_error_the_ci_entry_reports(self):
        (self.folder / "mac-tools.tar").write_bytes(b"not a tar")
        record = make_dist.read_json(self.folder / "mac-tools.json")
        make_dist.write_json(self.folder / "mac-tools.json",
                             {**record, "sha256": binary_tools.sha256(self.folder / "mac-tools.tar")})
        self.assert_rejected("tar を読めません")


class LinkedLibraryTests(MacToolsCase):
    def test_libraries_inside_the_packed_tools_are_allowed(self):
        prefix = mac_tools.PREFIX
        self.libraries += [f"{prefix}/opt/openssl@4/lib/libcrypto.4.dylib", f"{prefix}/Cellar/openssl@4/4.1.1/lib/libssl.4.dylib"]
        self.pack()
        read = [path for command in self.commands if command[0] == "otool" for path in command[2:]]
        # 全部の道具の、実行ファイルとライブラリを読む(リンクとほかのファイルは読まない)。
        self.assertEqual(sorted(read), sorted(f"{prefix}/Cellar/{name}/{version}/bin/{file}"
                                              for name, version in KEGS.items() for file in ("program", "same-file")))

    def test_java_classes_are_not_read_but_files_for_two_cpus_are(self):
        # gettext の .class は、複数の CPU を持つ Mach-O と同じ cafebabe で始まり、otool が失敗する。
        self.install()
        folder = mac_tools.PREFIX / "Cellar/bash/5.3.20"
        contents = {
            "java-1.1.class": b"\xca\xfe\xba\xbe\x00\x03\x00\x2d",
            "java-1.0": b"\xca\xfe\xba\xbe\x00\x00\x00\x2d",
            "java-8.class": b"\xca\xfe\xba\xbe\x00\x00\x00\x34",
            "fat": b"\xca\xfe\xba\xbe\x00\x00\x00\x02",
            "fat64.class": b"\xca\xfe\xba\xbf\x00\x00\x00\x02",
        }
        for name, content in contents.items():
            (folder / name).write_bytes(content + b"rest")
        mac_tools.check_links(KEGS)
        read = {Path(path).name for command in self.commands if command[0] == "otool" for path in command[2:]}
        self.assertEqual(read, {"program", "same-file", "fat", "fat64.class"})

    def test_libraries_outside_the_packed_tools_are_rejected(self):
        for library in ("opt/zlib/lib/libz.1.dylib", "lib/libz.1.dylib", "Cellar/openssl@4/4.1.0/lib/libssl.4.dylib",
                        "opt/openssl@4x/lib/a.dylib", "opt/bash/../zlib/lib/libz.1.dylib"):
            with self.subTest(library=library):
                self.work = self.use_machine(library.replace("/", "_"))
                self.libraries = [f"{mac_tools.PREFIX}/{library}"]
                with self.assertRaisesRegex(ValueError, "入れていない道具のライブラリ"):
                    self.pack()

    def test_an_opt_link_with_another_shape_is_rejected(self):
        self.install()
        link = mac_tools.PREFIX / "opt/openssl@4"
        for target in ("../Cellar/openssl@3/3.6", "/elsewhere", "../Cellar/openssl@4/4.1.1/bin"):
            with self.subTest(target=target):
                link.unlink()
                link.symlink_to(target)
                with self.assertRaisesRegex(ValueError, "opt のリンク"):
                    mac_tools.installed_kegs()


class IdentityTests(unittest.TestCase):
    def test_identity_uses_the_commit_the_input_hash_and_the_run(self):
        with mock.patch.object(mac_tools, "git", return_value=b"c0\n"), \
                mock.patch.object(mac_tools, "source_input_hash", return_value="h"), \
                mock.patch.dict(os.environ, {"GITHUB_RUN_ID": "9"}):
            self.assertEqual(mac_tools.identity(), {"schema_version": 1, "platform": "macos-x86_64", "source_commit": "c0",
                                                    "source_input_sha256": "h", "run_id": "9"})
            del os.environ["GITHUB_RUN_ID"]
            with self.assertRaisesRegex(ValueError, "GITHUB_RUN_ID"):
                mac_tools.identity()

    def test_only_the_intel_mac_is_accepted(self):
        for system, machine in (("Darwin", "arm64"), ("Linux", "x86_64")):
            with mock.patch.object(mac_tools.platform, "system", return_value=system), \
                    mock.patch.object(mac_tools.platform, "machine", return_value=machine):
                for operation in (mac_tools.pack, mac_tools.restore):
                    with self.subTest(system=system, operation=operation.__name__), self.assertRaisesRegex(ValueError, "Intel Mac"):
                        operation(Path("/nonexistent"))


if __name__ == "__main__":
    unittest.main()
