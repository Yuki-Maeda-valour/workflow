"""Intel Mac の比較の道具(Homebrew の bash と GNU の道具)を 1 回だけ用意し、同じ run の比較のジョブへ渡す(#569)。"""

import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

from binary_tools import sha256
from make_dist import read_json, write_json
from source_input_hash import ROOT, git, source_input_hash


PLATFORM = "macos-x86_64"
FORMULAE = ("bash", "grep", "coreutils", "findutils")
PREFIX = Path("/usr/local")
# pack の書き出し先と、restore の受け取り先(どちらも作業フォルダの下)。
FOLDER = "mac-tools"
ARCHIVE = "mac-tools.tar"
RECORD = "mac-tools.json"
IDENTITY_KEYS = {"schema_version", "platform", "source_commit", "source_input_sha256", "run_id"}
RECORD_KEYS = IDENTITY_KEYS | {"kegs", "versions", "sha256"}
NAME = re.compile(r"[a-z0-9][a-z0-9@+._-]*")
VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9+._-]*")
# tar の中身の合計の上限。
MAX_BYTES = 1024 * 1024 * 1024
# --version の 1 行目を控える代表の道具(PREFIX/opt の下のパス)。
VERSION_TOOLS = {
    "bash": "bash/bin/bash",
    "grep": "grep/libexec/gnubin/grep",
    "ls": "coreutils/libexec/gnubin/ls",
    "stat": "coreutils/libexec/gnubin/stat",
    "sha256sum": "coreutils/libexec/gnubin/sha256sum",
    "find": "findutils/libexec/gnubin/find",
    "xargs": "findutils/libexec/gnubin/xargs",
}
# brew link の後に、どの道具の物かを確かめる代表の実行ファイル(PREFIX/bin の下の名前と、道具の名前)。
LINKED_TOOLS = {"bash": "bash", "ggrep": "grep", "gls": "coreutils", "gfind": "findutils"}
# Mach-O の先頭の 4 バイト(1 つの CPU の 64 bit・32 bit と、複数の CPU を持つ物)。
MACHO_MAGICS = (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe")
FAT_MAGICS = (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf")
# Java の .class も cafebabe で始まる。続く 4 バイトは、.class では版の番号(45 以上)、Mach-O では CPU の数なので、値で分ける。
JAVA_CLASS_MIN_VERSION = 45


def run(argv, *, capture=False):
    argv = list(map(str, argv))
    print("+ " + " ".join(argv)[:400], file=sys.stderr, flush=True)
    done = subprocess.run(argv, check=True, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE if capture else None, text=capture)
    return done.stdout if capture else None


def check_machine():
    if (platform.system(), platform.machine()) != ("Darwin", "x86_64"):
        raise ValueError(f"道具の準備と配置は Intel Mac で実行してください: {platform.system()} {platform.machine()}")


def identity():
    run_id = os.environ.get("GITHUB_RUN_ID")
    if not run_id:
        raise ValueError("GITHUB_RUN_ID がありません。道具は同じ run の中だけで受け渡します")
    return {"schema_version": 1, "platform": PLATFORM,
            "source_commit": git(ROOT, "rev-parse", "HEAD").decode().strip(),
            "source_input_sha256": source_input_hash(ROOT), "run_id": run_id}


def git_path():
    found = shutil.which("git")
    if found is None:
        raise ValueError("Git がありません")
    return os.path.realpath(found)


def tool_versions():
    versions = {}
    for name, path in VERSION_TOOLS.items():
        lines = run([PREFIX / "opt" / path, "--version"], capture=True).splitlines()
        if not lines or not lines[0]:
            raise ValueError(f"--version の出力がありません: {name}")
        versions[name] = lines[0]
    return versions


def installed_kegs():
    """4 つの道具と実行時の依存の全部の、名前と版(PREFIX/opt のリンクが指す版)。"""
    names = set(run(["brew", "deps", "--union", "--formula", *FORMULAE], capture=True).split()) | set(FORMULAE)
    kegs = {}
    for name in sorted(names):
        target = os.readlink(PREFIX / "opt" / name)
        parts = target.split("/")
        if parts[:3] != ["..", "Cellar", name] or len(parts) != 4:
            raise ValueError(f"opt のリンクの形が違います: {name} -> {target}")
        kegs[name] = parts[3]
    return kegs


def is_macho(path):
    if path.is_symlink() or not path.is_file():
        return False
    with path.open("rb") as source:
        magic, count = source.read(4), source.read(4)
    return magic in MACHO_MAGICS or (magic in FAT_MAGICS and int.from_bytes(count, "big") < JAVA_CLASS_MIN_VERSION)


def check_links(kegs):
    """実行ファイルと動的ライブラリが読む PREFIX の下のパスが、入れる道具の中だけを指すことを確かめる。"""
    files = [path for name, version in kegs.items()
             for path in sorted((PREFIX / "Cellar" / name / version).rglob("*")) if is_macho(path)]
    allowed = tuple(f"{PREFIX}/{folder}/" for name, version in kegs.items()
                    for folder in (f"opt/{name}", f"Cellar/{name}/{version}"))
    outside = set()
    for start in range(0, len(files), 100):
        for line in run(["otool", "-L", *files[start:start + 100]], capture=True).splitlines():
            if not line.startswith("\t"):
                continue
            library = os.path.normpath(line.strip().split(" (compatibility")[0])
            if library.startswith(f"{PREFIX}/") and not library.startswith(allowed):
                outside.add(library)
    if outside:
        raise ValueError("入れていない道具のライブラリを読む物があります: " + ", ".join(sorted(outside)))


def write_archive(kegs, output):
    def member(info):
        info.uid = info.gid = info.mtime = 0
        info.uname = info.gname = ""
        if info.islnk():
            # 同じ実体を共有するファイルは、それぞれ通常ファイルとして入れる。
            info.type, info.linkname = tarfile.REGTYPE, ""
        return info

    with tarfile.open(output, "w", format=tarfile.PAX_FORMAT) as archive:
        for name, version in kegs.items():
            keg = PREFIX / "Cellar" / name / version
            for path in (keg, *sorted(keg.rglob("*"))):
                info = member(archive.gettarinfo(str(path), arcname=f"{name}/{version}/{path.relative_to(keg)}".removesuffix("/.")))
                if not info.isreg():
                    archive.addfile(info)
                    continue
                info.size = path.stat().st_size
                with path.open("rb") as source:
                    archive.addfile(info, source)


def check_members(members, kegs):
    """tar の項目が、一覧の道具のフォルダの中の、通常ファイル・フォルダ・リンクだけであることを確かめる。"""
    if sum(member.size for member in members) > MAX_BYTES:
        raise ValueError("道具の tar の合計容量が上限を超えました")
    # Mac の既定の置き場は大小文字を区別しないので、区別せずに重複と親を確かめる。
    folders, seen = set(), set()
    for member in members:
        parts = member.name.split("/")
        if member.name.startswith("/") or any(part in ("", ".", "..") for part in parts):
            raise ValueError(f"道具の tar の名前が不正です: {member.name}")
        if len(parts) < 2 or kegs.get(parts[0]) != parts[1]:
            raise ValueError(f"道具の tar に、一覧に無い道具の項目があります: {member.name}")
        if not (member.isreg() or member.isdir() or member.issym()) or (not member.issym() and member.mode & ~0o777):
            raise ValueError(f"道具の tar の項目の種類か権限が不正です: {member.name}")
        key = member.name.casefold()
        if key in seen:
            raise ValueError(f"道具の tar の項目が重複しています: {member.name}")
        seen.add(key)
        # 親は、先に出たフォルダに限る(リンクやファイルを通って書かない)。
        if (not member.isdir()) if len(parts) == 2 else (key.rpartition("/")[0] not in folders):
            raise ValueError(f"道具の tar の項目の親がフォルダではありません: {member.name}")
        if member.isdir():
            folders.add(key)
    if any(f"{name}/{version}".casefold() not in folders for name, version in kegs.items()):
        raise ValueError("道具の tar に、一覧の道具のフォルダがありません")


def unpack_archive(source, stage, kegs):
    """tar の中身を確かめて、空の stage へ取り出す。"""
    with tarfile.open(source, "r:") as archive:
        members = archive.getmembers()
        check_members(members, kegs)
        for member in members:
            target = stage / member.name
            if member.isdir():
                target.mkdir(parents=True)
            elif member.issym():
                target.symlink_to(member.linkname)
            else:
                with archive.extractfile(member) as src, target.open("xb") as dst:
                    shutil.copyfileobj(src, dst)
                target.chmod(member.mode)
    # リンクがリンクを経て外へ出る形も見つけるため、全部を置いてから実際の行き先で確かめる。
    root = os.path.realpath(stage)
    outside = []
    for member in members:
        if member.issym():
            keg = os.path.join(root, *member.name.split("/")[:2])
            target = os.path.realpath(stage / member.name)
            if member.linkname.startswith("/") or (target != keg and not target.startswith(keg + os.sep)):
                outside.append(f"{member.name} -> {member.linkname}")
    if outside:
        raise ValueError("道具のフォルダの外を指すリンクがあります: " + ", ".join(outside))
    for member in reversed(members):
        if member.isdir():
            (stage / member.name).chmod(member.mode)


def read_record(folder):
    record = read_json(folder / RECORD)
    if not isinstance(record, dict) or set(record) != RECORD_KEYS:
        raise ValueError("道具の記録の項目が一致しません")
    for key, value in identity().items():
        if record[key] != value:
            raise ValueError(f"道具の記録の {key} が一致しません: {record[key]} / {value}")
    kegs, versions = record["kegs"], record["versions"]
    if (not isinstance(kegs, dict) or not set(FORMULAE) <= set(kegs)
            or any(not NAME.fullmatch(name) or not isinstance(version, str) or not VERSION.fullmatch(version)
                   for name, version in kegs.items())):
        raise ValueError("道具の記録の版の一覧が不正です")
    if not isinstance(versions, dict) or set(versions) != set(VERSION_TOOLS):
        raise ValueError("道具の記録の --version の一覧が不正です")
    return record


def receive(folder, stage):
    """受け取った 2 つのファイルを確かめ、道具を stage へ取り出して記録を返す。pack も、作った物をこの関数で確かめる。"""
    if not folder.is_dir():
        raise ValueError(f"道具の成果物がありません: {folder}")
    found = sorted(path.name for path in folder.iterdir())
    if found != sorted((ARCHIVE, RECORD)) or any((folder / name).is_symlink() or not (folder / name).is_file() for name in found):
        raise ValueError(f"道具の成果物のファイルの一覧が一致しません: {found}")
    record = read_record(folder)
    if sha256(folder / ARCHIVE) != record["sha256"]:
        raise ValueError("道具の tar の SHA-256 が記録と違います")
    try:
        unpack_archive(folder / ARCHIVE, stage, record["kegs"])
    except tarfile.TarError as error:
        raise ValueError(f"道具の tar を読めません: {error}") from error
    return record


def report(operation, record, started):
    print(json.dumps({"mac_tools": operation, "seconds": round(time.monotonic() - started, 1),
                      "kegs": record["kegs"], "versions": record["versions"]}, ensure_ascii=False), flush=True)


def pack(work):
    """道具を brew で入れ、依存を含む道具のフォルダを tar と記録にする。"""
    started = time.monotonic()
    check_machine()
    folder = Path(work) / FOLDER
    folder.mkdir()
    before = git_path()
    run(["brew", "install", *FORMULAE])
    if git_path() != before:
        raise ValueError("必要な道具の準備が Git の実体を変えました")
    kegs = installed_kegs()
    check_links(kegs)
    write_archive(kegs, folder / ARCHIVE)
    write_json(folder / RECORD, {**identity(), "kegs": kegs, "versions": tool_versions(),
                                 "sha256": sha256(folder / ARCHIVE)})
    with tempfile.TemporaryDirectory(prefix="mac-tools-check-", dir=work) as stage:
        record = receive(folder, Path(stage))
    report("pack", record, started)


def place(stage, kegs, old):
    """取り出した道具のフォルダを Cellar に置き、opt のリンクを張り直す。元からある同じ版は old へ移す。"""
    for name, version in kegs.items():
        keg = PREFIX / "Cellar" / name / version
        if os.path.lexists(keg):
            shutil.move(keg, old / f"{name}-{version}")
        keg.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(stage / name / version, keg)
        link = PREFIX / "opt" / name
        link.parent.mkdir(parents=True, exist_ok=True)
        if link.is_symlink():
            link.unlink()
        link.symlink_to(f"../Cellar/{name}/{version}")


def unlink_tools():
    """元からつながっている版を外す(残っていると、brew link が止まるか、つなぎ替えない)。"""
    for name in FORMULAE:
        if (PREFIX / "var/homebrew/linked" / name).is_symlink():
            run(["brew", "unlink", name])


def check_linked(kegs):
    """PREFIX/bin の代表の道具の実体が、記録した版のフォルダの中にあることを確かめる。"""
    for tool, name in LINKED_TOOLS.items():
        path = os.path.realpath(PREFIX / "bin" / tool)
        keg = os.path.realpath(PREFIX / "Cellar" / name / kegs[name])
        if not os.path.isfile(path) or not path.startswith(keg + os.sep):
            raise ValueError(f"{PREFIX}/bin/{tool} が、記録した版の {name} {kegs[name]} を指していません: {path}")


def restore(work):
    """同じ run の mac-tools のジョブの道具を確かめて置く。合わなければ止まり、brew で入れ直さない。"""
    started = time.monotonic()
    check_machine()
    stage = Path(tempfile.mkdtemp(prefix="mac-tools-stage-", dir=work))
    record = receive(Path(work) / FOLDER, stage)
    unlink_tools()
    place(stage, record["kegs"], Path(tempfile.mkdtemp(prefix="mac-tools-old-", dir=work)))
    run(["brew", "link", "--overwrite", *FORMULAE])
    check_linked(record["kegs"])
    versions = tool_versions()
    if versions != record["versions"]:
        raise ValueError(f"置いた道具の版が記録と違います: {versions} / {record['versions']}")
    report("restore", record, started)
