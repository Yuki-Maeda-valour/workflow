#!/usr/bin/env python3
"""R4H-1(#550)専用の比較器。旧版 host-check.py を変えず、同じ入力を旧版と Rust の検査専用の入口で順に流して比べる。

  <本家 CPython 3.10.11> -B native/ci/check_r4h.py --fixture <r4h_contract の絶対パス>
  <本家 CPython 3.10.11> -B native/ci/check_r4h.py --fixture <…> --write-stdlib   # 標準ライブラリの一覧を作り直す
  <本家 CPython 3.10.11> -B native/ci/check_r4h.py --fixture <…> --check-stdlib   # 一覧が作り直した結果と同じか

- 旧版は、この比較器を動かす Python(本家 CPython 3.10.11・root 以外)で `-I -B` で起動する(基準の起動)。旧版の
  SHA-256 と、旧版が読み込む標準ライブラリの `.py` の SHA-256 を固定する(`r4h_fixtures/stdlib.json`)。
- 生の終了コード・標準出力・標準エラー・ファイルの木(中身・種類・権限・残った一時ファイル)を、加工せずに比べる。
  加工は次の決まった物だけ: 一時ファイルの名前の pid(伏せた値がその回の pid と同じことを確かめる)・差し込まない回の
  証明の日時(形式・実行の始めから終わりの間・時差が旧版と同じことを確かめる。`import time` で止まらずに新しい証明を
  書いた `check='import'` の回の、新しい証明の日時も同じ形で照らす)・起動の失敗の `Current thread` の値
  (位置と形式を確かめる)・SIGINT の呼出履歴の途中の行(信号での終わり方・最後の行 `KeyboardInterrupt`・それまでの
  出力を比べる)・`import time` の呼出履歴の旧スクリプトのパス(固定名 `host-check.py`。11-11 17:58 の決定)。差を認めた
  場面(地域設定・起動時に閉じた 0〜2)は、旧版の固定の個別期待と Rust の期待を別に確かめ、通常の一致の件数に数えない。
- 比較の前提の外(2026-11-27 21:10 の管理担当の決定。R4H に限る。Linux だけ): ① 型が 0 個の TZif(`TZ`・`TZDIR`・
  `/etc/localtime`)は、旧版を「失敗で止まり、ファイルを作らない」と確かめて終わり方の組と回数を記録し、Rust を固定の
  期待(終了 1・4 行の標準エラー・出力なし)と照らす。② 月の番号が 2 行の表を越える POSIX の規則は、旧版と比べず、Rust の
  日時を固定の期待と照らす。どちらも通常の一致の件数に数えない。`/etc/localtime` の組は、利用者とマウントの名前空間
  (`unshare -rm`)で差し替える。作れない機械は未実施と記録し、`--require-userns` なら失敗にする。
- 子の起動と止め方・時間切れは `scripts/support_native.py` の `run_command` だけ。起動の形(fd・umask・
  RLIMIT_FSIZE・信号・pid の記録・起動の途中の SIGINT の送り手)は `r4h_fixtures/launch.py`、旧版への差し込みは
  `r4h_fixtures/wrap.py`。疑似端末は util-linux の `script` に開かせ、比較器は読まない。
- 未起動・時間切れ・件数 0 は合格にしない。場面の組ごとの件数を、機種ごとに固定した値と完全一致で確かめる。
- Mac(APFS)は UTF-8 でない名前の作成を EILSEQ で拒む。固定の一覧(`NON_UTF8_NAME_CASES`)の場面だけ、Mac で実在の
  名前の作成が EILSEQ か EINVAL で拒まれたら、理由つきの未実施にする(ほかの単位の前例と同じ)。件数は「流した数 + 未実施の
  数」を固定の値と比べる。Linux では未実施を認めない。`R4H_SIMULATE_EILSEQ=1` は Linux で Mac の拒否をまねる(終了 2)。
- 最後の行が `R4H-1: 合格` で終了 0 なら合格。
"""
import argparse
import concurrent.futures
import dataclasses
import errno
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import sys
import sysconfig
import tempfile
import time
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from support_native import RunResult, run_command  # noqa: E402
import support_proc  # noqa: E402

FIXTURES = HERE / 'r4h_fixtures'
LEGACY = ROOT / 'plugins/dev-workflow/skills/ship-task/scripts/host-check.py'
LEGACY_SHA256 = '7e89c17323e6c40401c02545cf75a1bda6d98a7cf4861194de26ef048c3f909f'
WRAP = FIXTURES / 'wrap.py'
LAUNCH = FIXTURES / 'launch.py'
GEN_ARGS = FIXTURES / 'gen_args.py'
STDLIB_JSON = FIXTURES / 'stdlib.json'
MAPPING_JSON = FIXTURES / 'test_mapping.json'
EXISTING_TESTS = ROOT / 'scripts/test_host_check.py'
INNER_TIMEOUT = 35 * 60
CASE_TIMEOUT = 120
EXEC_FAILED = 113
WRAP_FAILED = 97
IS_LINUX = sys.platform.startswith('linux')
MACHINE = 'linux' if IS_LINUX else 'mac'
PY = sys.executable
FIXTURE = None
HEX = 'e' * 64
SHAPE = '-p --output-format json --setting-sources user --permission-mode acceptEdits'
PROBE = '{"decision": "deny", "file_absent": true, "hook": "invoked", "tool": "Write"}'
INIT = '{"init_schema": 1, "public_names": []}'
GIB2 = 2 * 1024 * 1024 * 1024
MIB4 = 4 * 1024 * 1024
KIB64 = 64 * 1024
IDENTITY_KEYS = ('realpath', 'dev', 'ino', 'mode', 'size', 'mtime_ns', 'ctime_ns', 'sha256', 'kind')
COMMANDS = ['identity', 'same', 'proof-get', 'proof-match', 'probe-judge', 'proof-write', 'grants', 'component-policy', 'init-sanitize']


class Mismatch(AssertionError):
    pass


# ---------------------------------------------------------------- 前提

def fixture_path(value):
    if not value or not Path(value).is_absolute():
        raise ValueError('検査入口は絶対パスで指定してください')
    path = Path(value)
    if not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError('検査入口は実行可能な通常ファイルである必要があります')
    return path


def stdlib_expectation():
    return json.loads(STDLIB_JSON.read_text(encoding='utf-8'))


def stdlib_mismatches(stdlib_dir, expected):
    bad = []
    for name, value in sorted(expected['files'].items()):
        try:
            actual = hashlib.sha256((Path(stdlib_dir) / name).read_bytes()).hexdigest()
        except OSError:
            actual = None
        if actual != value:
            bad.append(name)
    return bad


def python_requirements(*, version=None, implementation=None, euid=None, stdlib_dir=None, check_stdlib=True):
    """旧版を動かす Python(この比較器を動かす Python)が本家の CPython 3.10.11 で、root 以外であること。"""
    version = tuple(sys.version_info[:3]) if version is None else tuple(version)
    implementation = sys.implementation.name if implementation is None else implementation
    euid = os.geteuid() if euid is None else euid
    stdlib_dir = sysconfig.get_paths()['stdlib'] if stdlib_dir is None else stdlib_dir
    if euid == 0:
        raise ValueError('R4H-1 比較は root 以外で実行してください')
    if implementation != 'cpython' or version != (3, 10, 11):
        raise ValueError('R4H-1 比較は本家の CPython 3.10.11 で実行してください')
    if check_stdlib:
        bad = stdlib_mismatches(stdlib_dir, stdlib_expectation())
        if bad:
            raise ValueError('標準ライブラリが本家の 3.10.11 と違う: ' + ', '.join(bad))
    return stdlib_dir


def legacy_requirements():
    if hashlib.sha256(LEGACY.read_bytes()).hexdigest() != LEGACY_SHA256:
        raise ValueError('旧版 host-check.py の SHA-256 が違う')


def classify_modules(items, stdlib_dir):
    """読み込んだモジュールを、標準ライブラリの .py(相対パス)・C の拡張・ほかに分ける。"""
    stdlib = os.path.realpath(stdlib_dir)
    files, extensions, other = {}, {}, set()
    for name, file in items:
        if file is None:
            extensions[name] = 'builtin'
            continue
        real = os.path.realpath(file)
        if real == os.path.realpath(str(LEGACY)) or real == os.path.realpath(str(WRAP)):
            continue
        if real.startswith(stdlib + os.sep) and '/site-packages/' not in real:
            rel = os.path.relpath(real, stdlib)
            if rel.endswith('.py'):
                files[rel] = name
            else:
                extensions[name] = 'shared'
        else:
            other.add(name)
    return files, extensions, other


def check_modules(items, expected, stdlib_dir):
    files, extensions, other = classify_modules(items, stdlib_dir)
    unknown = sorted(set(files) - set(expected['files'])) + sorted(set(extensions) - set(expected['extensions'])) \
        + sorted(other - set(expected['outside']))
    if unknown:
        raise Mismatch('旧版が一覧に無いモジュールを読み込んだ: ' + ', '.join(unknown[:8]))


# ---------------------------------------------------------------- ファイルの木
# 証明のパスが PATH_MAX を超える場面があるので、木の走査・複製・削除は、フォルダの fd からの相対の名前で行う。

DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
BIG_FILE = 64 * 1024 * 1024


def tree(root):
    """相対パス(バイト列)から (種類, 権限, 中身) への辞書。時刻と所有者は記録しない。読めない所は印を残す。"""
    out = {}

    def visit(dir_fd, name, rel):
        info = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
        mode = stat.S_IMODE(info.st_mode)
        if stat.S_ISLNK(info.st_mode):
            out[rel] = ('symlink', mode, os.readlink(name, dir_fd=dir_fd))
        elif stat.S_ISREG(info.st_mode):
            try:
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=dir_fd)
            except PermissionError:
                out[rel] = ('file', mode, b'<unreadable>')
                return
            with os.fdopen(fd, 'rb') as handle:
                if info.st_size > BIG_FILE:
                    # 2 GiB の中身の無いファイルなど、変えない入力にだけ置く大きなファイル。中身は読まず、大きさ・使った
                    # ブロック・更新時刻で、各回の前後に変わらないことを確かめる(旧版と Rust の状態の比較には出ない)。
                    out[rel] = ('file', mode, b'big:%d:%d:%d' % (info.st_size, info.st_blocks, info.st_mtime_ns))
                elif info.st_size > 1 << 20:
                    digest = hashlib.sha256()
                    for chunk in iter(lambda: handle.read(1 << 20), b''):
                        digest.update(chunk)
                    out[rel] = ('file', mode, b'sha256:' + digest.hexdigest().encode())
                else:
                    out[rel] = ('file', mode, handle.read())
        elif stat.S_ISDIR(info.st_mode):
            try:
                fd = os.open(name, DIR_FLAGS, dir_fd=dir_fd)
                names = sorted(os.listdir(fd))
            except PermissionError:
                out[rel] = ('directory', mode, b'<unreadable>')
                return
            out[rel] = ('directory', mode, None)
            try:
                for child in names:
                    child = os.fsencode(child)
                    visit(fd, child, child if rel == b'.' else rel + b'/' + child)
            finally:
                os.close(fd)
        elif stat.S_ISFIFO(info.st_mode):
            out[rel] = ('fifo', mode, None)
        else:
            out[rel] = ('other', mode, None)

    root = os.fsencode(str(root))
    if os.path.lexists(root):
        visit(None, root, b'.')
    return out


def copy_tree(source, destination):
    """`source` のフォルダの木を `destination` へ写す(リンクは辿らない。権限を写す)。"""
    def visit(src_fd, dst_fd, name):
        info = os.stat(name, dir_fd=src_fd, follow_symlinks=False)
        if stat.S_ISLNK(info.st_mode):
            os.symlink(os.readlink(name, dir_fd=src_fd), name, dir_fd=dst_fd)
        elif stat.S_ISREG(info.st_mode):
            src = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=src_fd)
            try:
                dst = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=dst_fd)
                try:
                    if info.st_size > 0 and IS_LINUX and info.st_blocks * 512 < info.st_size:
                        os.ftruncate(dst, info.st_size)  # 中身の無いファイルは、中身の無いまま写す
                    else:
                        while True:
                            chunk = os.read(src, 1 << 20)
                            if not chunk:
                                break
                            view = memoryview(chunk)
                            while view:
                                view = view[os.write(dst, view):]
                    os.fchmod(dst, stat.S_IMODE(info.st_mode))
                finally:
                    os.close(dst)
            finally:
                os.close(src)
        elif stat.S_ISDIR(info.st_mode):
            os.mkdir(name, 0o700, dir_fd=dst_fd)
            child_src = os.open(name, DIR_FLAGS, dir_fd=src_fd)
            child_dst = os.open(name, DIR_FLAGS, dir_fd=dst_fd)
            try:
                for child in sorted(os.listdir(child_src)):
                    visit(child_src, child_dst, os.fsencode(child))
                os.fchmod(child_dst, stat.S_IMODE(info.st_mode))
            finally:
                os.close(child_src)
                os.close(child_dst)
        elif stat.S_ISFIFO(info.st_mode):
            os.mkfifo(name, stat.S_IMODE(info.st_mode), dir_fd=dst_fd)
        else:
            raise ValueError('写せない種類のファイル')

    info = os.stat(str(source))
    os.mkdir(str(destination), 0o700)
    src = os.open(str(source), DIR_FLAGS)
    dst = os.open(str(destination), DIR_FLAGS)
    try:
        for child in sorted(os.listdir(src)):
            visit(src, dst, os.fsencode(child))
        os.fchmod(dst, stat.S_IMODE(info.st_mode))
    finally:
        os.close(src)
        os.close(dst)


def unlock(path):
    """読めない・書けないフォルダを残した場面の後始末(自分が作ったフォルダの中だけ)。"""
    def visit(dir_fd, name):
        info = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
        if not stat.S_ISDIR(info.st_mode):
            return
        os.chmod(name, 0o700, dir_fd=dir_fd) if dir_fd is not None else os.chmod(name, 0o700)
        fd = os.open(name, DIR_FLAGS, dir_fd=dir_fd)
        try:
            for child in os.listdir(fd):
                visit(fd, os.fsencode(child))
        finally:
            os.close(fd)

    visit(None, os.fsencode(str(path)))


def remove(path):
    if os.path.lexists(path):
        if os.path.isdir(path) and not os.path.islink(path):
            unlock(path)
        shutil.rmtree(path)


# ---------------------------------------------------------------- Mac が作れない名前(UTF-8 でない名前)
# Mac の APFS は、UTF-8 でない名前の作成を EILSEQ で拒む。旧版にも Rust にも渡せない入力なので、ほかの単位の前例と同じく、
# Mac で実在の名前の作成が EILSEQ か EINVAL で拒まれた場面だけを、理由つきの未実施にする(成功に数えない)。
# ほかの errno・ほかの OS の拒否と、一覧の外の場面の作成の失敗は、今までどおり失敗にする。Linux では必ず流す。

# 場面が作る UTF-8 でない名前(準備か、流す途中で作る)。
ODD_HOST = 'na\udcffé😀"\\\x7f\x01'
ODD_DIR = 'h\udcffé😀"\\\x7f'
SURROGATE_STORE = 'st\udcff'
# 未実施にしてよい場面の固定の一覧(場面の名前 → その場面が作る UTF-8 でない名前)。通常の一致 12 件と差を認めた場面 2 件。
NON_UTF8_NAME_CASES = {'B-odd-name': ODD_HOST, 'E-realpath-surrogate': ODD_DIR,
                       **{f'F-python-env-{index}-surrogate': SURROGATE_STORE for index in range(10)},
                       'F-approved-locale-get': SURROGATE_STORE, 'F-approved-locale-write': SURROGATE_STORE}
# 未実施の理由として認める errno(前例と同じ)。
NAME_REFUSALS = (errno.EILSEQ, errno.EINVAL)
# Linux で Mac の拒否をまねる環境変数(比較器だけが読む。子の環境には入らず、Rust は読まない)。CI では設定しない。
# まねた回は、不一致が無くても合格にしない(終了 2)。
SIMULATE_EILSEQ = 'R4H_SIMULATE_EILSEQ'


class NotRun(Exception):
    """この機械では作れない入力の場面(理由つきの未実施。成功に数えない)。"""

    def __init__(self, case, name, number, simulated):
        super().__init__(f'{case}: UTF-8 でない名前 {name!r} の作成が errno {number} で拒まれた')
        self.case, self.name, self.errno, self.simulated = case, name, number, simulated

    def line(self):
        mark = '・模擬' if self.simulated else ''
        return (f'R4H-1: 未実施(Mac は UTF-8 でない名前を作れない): {self.case}。名前 {self.name!r}・'
                f'errno {self.errno}({errno.errorcode.get(self.errno, "?")}{mark})')


def simulating():
    value = os.environ.get(SIMULATE_EILSEQ)
    if value is None:
        return False
    if value != '1':
        raise ValueError(f'{SIMULATE_EILSEQ} は 1 だけを受け付ける: {value!r}')
    return True


def refuse_eilseq(path, mode):
    raise OSError(errno.EILSEQ, os.strerror(errno.EILSEQ), path)


def check_name(case, work, *, platform=None, make=None):
    """一覧の場面の UTF-8 でない名前を、場面の作業フォルダで実際に作ってみる。作れたら消して戻る(そのまま流して比べる)。
    Mac(`sys.platform == 'darwin'`)で EILSEQ か EINVAL で拒まれたときだけ、`NotRun` を投げる。ほかは、そのまま失敗にする。
    `platform`・`make` は自己検査が差し替える。模擬の環境変数があれば、Mac が EILSEQ で拒んだことにする。"""
    name = NON_UTF8_NAME_CASES.get(case.name)
    if name is None:
        return
    simulated = platform is None and make is None and simulating()
    if simulated:
        platform, make = 'darwin', refuse_eilseq
    platform = sys.platform if platform is None else platform
    make = os.mkdir if make is None else make
    probe = os.path.join(os.fsencode(str(work.scratch)), os.fsencode(name))
    try:
        make(probe, 0o700)
    except OSError as error:
        if platform == 'darwin' and error.errno in NAME_REFUSALS:
            raise NotRun(case.name, os.fsencode(name), error.errno, simulated) from None
        raise
    os.rmdir(probe)


def check_not_run(items, *, platform=None, simulated=False):
    """未実施は、一覧の場面・認めた errno・Mac(か模擬)だけ。同じ場面は 1 回だけ。違えば失敗にする。"""
    platform = sys.platform if platform is None else platform
    if items and platform != 'darwin' and not simulated:
        raise AssertionError(f'Mac でないのに未実施がある: {[item.case for item in items][:5]}')
    names = [item.case for item in items]
    outside = sorted(set(names) - set(NON_UTF8_NAME_CASES))
    if outside or len(set(names)) != len(names):
        raise AssertionError(f'未実施が固定の一覧の外か重複している: 外 {outside[:5]}・{len(names)} 件中 {len(set(names))} 種')
    bad = sorted({item.errno for item in items} - set(NAME_REFUSALS))
    if bad:
        raise AssertionError(f'未実施の理由の errno が認めた物でない: {bad}')


# ---------------------------------------------------------------- 場面

@dataclasses.dataclass
class Case:
    name: str
    group: str
    args: list
    setup: object = None
    env: dict = None
    inject: dict = None
    launch: dict = None
    cwd: str = 'work'
    linux_only: str = None
    check: str = 'full'
    wrap: bool = False
    timeout: int = CASE_TIMEOUT
    pty: dict = None
    old_env: dict = None
    rust_env: dict = None
    # 失敗した再証明の保全: 状態の元にある証明のバイト列が、各回の後も変わらないこと。
    preserve: bool = False
    # 両方の起動の前に置く argv(`/etc/localtime` を差し替える名前空間)。関数は場面のフォルダで決める。
    prefix: object = None

    def needs_wrap(self):
        return self.wrap or bool(self.inject)


class Work:
    """1 つの場面のフォルダ。`inputs` は変えない入力、`template` は毎回の状態の元、`state` は各回の状態。"""

    def __init__(self, root):
        self.root = Path(root)
        self.inputs = self.root / 'inputs'
        self.template = self.root / 'template'
        self.state = self.root / 'state'
        self.scratch = self.root / 'scratch'
        for path in (self.inputs, self.template, self.scratch):
            path.mkdir(parents=True, exist_ok=True)

    def i(self, rel=''):
        return str(self.inputs / rel) if rel else str(self.inputs)

    def s(self, rel=''):
        return str(self.state / rel) if rel else str(self.state)

    def t(self, rel=''):
        return str(self.template / rel) if rel else str(self.template)


def resolve(value, work):
    return value(work) if callable(value) else value


def base_env(case, work):
    """子へ渡す環境(場面が決める値。関数は場面のフォルダで決める。`None` は消す)。"""
    env = {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C', 'TZ': 'UTC'}
    for key, value in (case.env or {}).items():
        value = resolve(value, work)
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    return env


def inject_env(case, work):
    env = {}
    for key, value in (case.inject or {}).items():
        if key == 'at':
            value = json.dumps(resolve(value, work))
        env['R4H_CONTRACT_' + key.upper()] = str(value)
    return env


@dataclasses.dataclass
class SideResult:
    result: RunResult
    tree: dict
    pid: int = None
    start: float = 0.0
    end: float = 0.0
    modules: list = None
    extra: dict = None


def argv_for(side, case, work, fixture):
    args = [resolve(a, work) for a in case.args]
    if side == 'old':
        head = [PY, '-I', '-B', str(WRAP), str(LEGACY)] if case.needs_wrap() else [PY, '-I', '-B', str(LEGACY)]
    else:
        head = [str(fixture)]
    return list(resolve(case.prefix, work) or []) + head + args


def encode_json(value):
    if isinstance(value, os.PathLike):
        value = os.fspath(value)
    if isinstance(value, bytes):
        return os.fsdecode(value)
    if isinstance(value, dict):
        return {encode_json(k): encode_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [encode_json(v) for v in value]
    return value


def run_side(side, case, work, fixture):
    remove(work.state)
    copy_tree(work.template, work.state)
    env = base_env(case, work)
    env.update(case.old_env if side == 'old' and case.old_env else {})
    env.update(case.rust_env if side == 'rust' and case.rust_env else {})
    modules_file = None
    if case.inject:
        env.update(inject_env(case, work))
    if side == 'old' and case.needs_wrap():
        modules_file = work.scratch / 'modules.json'
        if modules_file.exists():
            modules_file.unlink()
        env['R4H_WRAP_MODULES'] = str(modules_file)
    argv = argv_for(side, case, work, fixture)
    cwd = {'work': work.root, 'state': work.state, 'inputs': work.inputs}[case.cwd] if isinstance(case.cwd, str) else resolve(case.cwd, work)
    pid_file = None
    extra = {}
    if case.launch is not None:
        spec = dict(resolve(case.launch, work))
        pid_file = work.scratch / ('pid-' + side)
        if pid_file.exists():
            pid_file.unlink()
        spec['pid_file'] = str(pid_file)
        spec['argv'] = argv
        spec['env'] = env
        if spec.get('sender'):
            result_file = work.scratch / ('sender-' + side)
            if result_file.exists():
                result_file.unlink()
            spec['sender'] = dict(spec['sender'], result=str(result_file))
            extra['sender_result'] = result_file
        spec_file = work.scratch / ('launch-' + side + '.json')
        spec_file.write_text(json.dumps(encode_json(spec)), encoding='utf-8')
        argv = [PY, '-I', '-B', str(LAUNCH), str(spec_file)]
        run_env = {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'}
    elif case.pty:
        err_file = work.scratch / ('pty-err-' + side)
        command = ''
        if case.pty.get('cols') is not None:
            command += 'stty cols %d rows 24; ' % case.pty['cols']
        command += 'exec ' + ' '.join(shlex.quote(os.fsdecode(a)) for a in argv) + ' 2>' + shlex.quote(str(err_file))
        argv = ['script', '-q', '-e', '-c', command, '/dev/null']
        run_env = dict(env, SHELL='/bin/sh')
        extra['pty_err'] = err_file
    else:
        run_env = env
    start = time.time()
    result = run_command(argv, cwd=cwd, env=run_env, timeout=case.timeout)
    end = time.time()
    if result.timed_out:
        raise Mismatch(f'{side} が時間切れになった')
    if result.returncode == EXEC_FAILED and case.launch is not None:
        raise Mismatch(f'{side}: 起動の補助が exec に失敗した')
    if side == 'old' and result.returncode == WRAP_FAILED and case.needs_wrap():
        raise Mismatch('旧版の包みの差し込みが失敗した: ' + result.stderr.decode('utf-8', 'replace')[-300:])
    modules = None
    if modules_file is not None and modules_file.exists():
        modules = json.loads(modules_file.read_text(encoding='utf-8'))
    pid = int(pid_file.read_text()) if pid_file is not None and pid_file.exists() else None
    if case.pty:
        extra['pty_stderr'] = extra['pty_err'].read_bytes() if extra['pty_err'].exists() else None
    return SideResult(result, tree(work.state), pid, start, end, modules, extra)


# ---------------------------------------------------------------- 比べ方

PID_TMP = re.compile(rb'\.([0-9]+)\.tmp')
DATE_FIELD = re.compile(rb'"date": "([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})([+-])([0-9]{2})([0-9]{2})"')
THREAD = re.compile(rb'Current thread 0x[0-9a-f]{16} \(most recent call first\):')


def mask_pid(data, pid):
    """一時ファイルの名前の `.<pid>.tmp` を伏せる。伏せた値がその回の pid と違えば不一致。"""
    found = PID_TMP.findall(data)
    if not found:
        return data
    if pid is None:
        raise Mismatch('一時ファイルの名前が出たのに、pid を記録していない場面')
    if any(int(value) != pid for value in found):
        raise Mismatch('一時ファイルの名前の pid が、その回の pid と違う')
    return PID_TMP.sub(b'.<pid>.tmp', data)


def masked_tree(side):
    return {mask_pid(name, side.pid): value for name, value in side.tree.items()}


def date_epoch(match):
    year, month, day, hour, minute, second = (int(match.group(i)) for i in range(1, 7))
    import calendar
    offset = (int(match.group(8)) * 3600 + int(match.group(9)) * 60) * (1 if match.group(7) == b'+' else -1)
    return calendar.timegm((year, month, day, hour, minute, second, 0, 0, 0)) - offset


def mask_dates(side):
    """差し込まない回の証明の日時: 形式・実行の始めから終わりの間にあることを確かめて伏せる。時差を返す。"""
    zones = []
    out = {}
    for name, (kind, mode, body) in side.tree.items():
        if kind == 'file' and isinstance(body, bytes) and name.endswith(b'.json'):
            for match in DATE_FIELD.finditer(body):
                epoch = date_epoch(match)
                if not (int(side.start) - 1 <= epoch <= int(side.end) + 1):
                    raise Mismatch('証明の日時が、実行の始めから終わりの間に無い')
                zones.append(match.group(7) + match.group(8) + match.group(9))
            body = DATE_FIELD.sub(b'"date": "<date>"', body)
        out[name] = (kind, mode, body)
    return out, zones


def mask_fresh_dates(side, tree, template):
    """状態の元(`template`)と違う、新しく書かれた証明の日時だけを、`mask_dates` と同じ形(形式・実行の始めから終わりの
    間)で照らして伏せる。ほかの項目は、そのまま返す。"""
    fresh = {name: value for name, value in tree.items() if template.get(name) != value}
    masked, zones = mask_dates(dataclasses.replace(side, tree=fresh))
    return {**tree, **masked}, zones


# `import time` を通った `check='import'` の回のうち、新しい証明の日時を照らした場面の名前(比較の後に 1 行ずつ出す)。
IMPORT_DATED = []


def describe(old, new):
    lines = []
    for label, a, b in (('終了コード', old.result.returncode, new.result.returncode), ('標準出力', old.result.stdout, new.result.stdout),
                        ('標準エラー', old.result.stderr, new.result.stderr)):
        if a != b:
            lines.append(f'{label}: 旧 {a!r:.300} / Rust {b!r:.300}')
    return '; '.join(lines)


def tree_difference(a, b):
    keys = sorted(set(a) | set(b))
    for key in keys:
        if a.get(key) != b.get(key):
            text = f'ファイルの木 {key!r}: 旧 {a.get(key)!r:.200} / Rust {b.get(key)!r:.200}'
            old, new = a.get(key), b.get(key)
            if old and new and isinstance(old[2], bytes) and isinstance(new[2], bytes) and old[2] != new[2]:
                # 先頭 200 文字の後ろで違うときに、違う所が見えるよう、最初に違うバイトの位置と前後 80 バイトを足す。
                at = next((i for i, (x, y) in enumerate(zip(old[2], new[2])) if x != y), min(len(old[2]), len(new[2])))
                low = max(0, at - 80)
                text += (f'(中身の最初の違い: {at} バイト目。前後 80 バイト: 旧 {old[2][low:at + 80]!r} / '
                         f'Rust {new[2][low:at + 80]!r})')
            return text
    return ''


IMPORT_FRAME = b'  File "host-check.py", line 31, in <module>\n    import time\n'
IMPORT_FAILURE = b'Traceback (most recent call last):\n' + IMPORT_FRAME + b'RuntimeError: invalid GMT offset\n'


def fixed_frame(stderr, legacy=None):
    """`import time` の呼出履歴の旧スクリプトのパスを固定名にする(11-11 17:58 の決定)。呼出履歴があれば、その行が
    ちょうど 1 つあること。"""
    legacy = os.fsencode(str(legacy or LEGACY))
    frame = b'  File "' + legacy + b'", line 31, in <module>\n    import time\n'
    if not stderr.startswith(b'Traceback (most recent call last):\n'):
        if legacy in stderr:
            raise Mismatch('呼出履歴の外に旧スクリプトのパスがある')
        return stderr
    if stderr.count(frame) != 1 or stderr.count(legacy) != 1:
        raise Mismatch(f'旧版の呼出履歴が `import time` の 1 行の形でない: {stderr!r:.300}')
    return stderr.replace(frame, IMPORT_FRAME)


def compare_full(case, old, new, template=None):
    a = (old.result.returncode, mask_pid(old.result.stdout, old.pid), mask_pid(old.result.stderr, old.pid))
    b = (new.result.returncode, mask_pid(new.result.stdout, new.pid), mask_pid(new.result.stderr, new.pid))
    if case.check == 'import':
        a = (a[0], a[1], fixed_frame(a[2]))
        if os.fsencode(str(LEGACY)) in b[2]:
            raise Mismatch('Rust の標準エラーに旧スクリプトのパスがある')
    if case.check == 'thread':
        a = (a[0], a[1], THREAD.sub(b'Current thread <t> (most recent call first):', a[2]))
        b = (b[0], b[1], THREAD.sub(b'Current thread <t> (most recent call first):', b[2]))
        if old.result.stderr and not THREAD.search(old.result.stderr):
            raise Mismatch('旧版の Current thread の行が決まった形でない')
        if new.result.stderr and not THREAD.search(new.result.stderr):
            raise Mismatch('Rust の Current thread の行が決まった形でない')
    if a != b:
        raise Mismatch(describe(old, new))
    old_tree, new_tree = masked_tree(old), masked_tree(new)
    if case.check == 'date':
        old_tree, old_zones = mask_dates(dataclasses.replace(old, tree=old_tree))
        new_tree, new_zones = mask_dates(dataclasses.replace(new, tree=new_tree))
        if not old_zones or old_zones != new_zones:
            raise Mismatch(f'証明の日時の時差が違う(旧 {old_zones}・Rust {new_zones})')
    if case.check == 'import' and IMPORT_FRAME not in a[2] and template is not None and fresh_dates(old, template):
        # `import time` で止まらずに新しい証明を書いた回(Mac で起きうる。CI の Mac x86_64 の失敗からの推測)。差し込まない
        # 回の日時なので、11-11 22:31 の決定のとおり、新しい証明の日時だけを `check='date'` と同じ形で、両方の回に照らす。
        # `import time` で止まる回(呼出履歴の行がある)は、今までどおり全バイトで比べる。
        old_tree, old_zones = mask_fresh_dates(old, old_tree, template)
        new_tree, new_zones = mask_fresh_dates(new, new_tree, template)
        if not old_zones or old_zones != new_zones:
            raise Mismatch(f'import time を通った回の証明の日時の時差が違う(旧 {old_zones}・Rust {new_zones})')
        IMPORT_DATED.append(case.name)
    if old_tree != new_tree:
        raise Mismatch(tree_difference(old_tree, new_tree))
    if case.pty and old.extra['pty_stderr'] != new.extra['pty_stderr']:
        raise Mismatch(f'疑似端末の場面の標準エラーが違う: 旧 {old.extra["pty_stderr"]!r:.300} / Rust {new.extra["pty_stderr"]!r:.300}')


def split_traceback(stderr):
    """最初の `Traceback (most recent call last):` の前と、最後の行。"""
    head, marker, _ = stderr.partition(b'Traceback (most recent call last):\n')
    if not marker:
        return None, None
    lines = stderr.rstrip(b'\n').split(b'\n')
    return head, lines[-1]


def compare_signal(case, old, new):
    """22:31 の決定: 信号で終わること・終了コード・最後の行 `KeyboardInterrupt`・それまでの出力を比べる。"""
    for side in (old, new):
        if side.result.returncode != -2:
            raise Mismatch(f'SIGINT で終わっていない: {describe(old, new)}')
    for side in (old, new):
        head, last = split_traceback(side.result.stderr)
        if last != b'KeyboardInterrupt':
            raise Mismatch(f'最後の行が KeyboardInterrupt でない: {describe(old, new)}')
    if split_traceback(old.result.stderr)[0] != split_traceback(new.result.stderr)[0]:
        raise Mismatch(f'呼出履歴の前の標準エラーが違う: {describe(old, new)}')
    if old.result.stdout != new.result.stdout:
        raise Mismatch(describe(old, new))
    if masked_tree(old) != masked_tree(new):
        raise Mismatch(tree_difference(masked_tree(old), masked_tree(new)))


def fresh_dates(side, template):
    """状態の元に無い(か、中身が違う)証明のファイルに、日時の欄があるか。"""
    for name, value in side.tree.items():
        kind, _, body = value
        if kind == 'file' and isinstance(body, bytes) and name.endswith(b'.json') and template.get(name) != value \
                and DATE_FIELD.search(body):
            return True
    return False


def check_preserved(work, side, label):
    proofs = {name: value for name, value in tree(work.template).items() if name.endswith(b'.json')}
    if not proofs:
        raise Mismatch('保全を確かめる場面に、前の証明が無い')
    for name, value in proofs.items():
        if side.tree.get(name) != value:
            raise Mismatch(f'{label}: 失敗した再証明で、前の証明のバイト列が変わった')


def run_case(case, base, fixture, *, stdlib=None, collect=None):
    """場面を旧版・Rust の順に流して比べる。`collect` は旧版が読み込んだモジュールを集める(一覧を作るとき)。"""
    root = Path(base) / re.sub(r'[^A-Za-z0-9_.-]', '_', case.name)
    remove(root)
    work = Work(root)
    try:
        check_name(case, work)
    except NotRun:
        remove(root)
        raise
    if case.setup:
        case.setup(work)
    before_inputs = tree(work.inputs)
    template = tree(work.template)
    if collect is not None:
        wrapped = dataclasses.replace(case, wrap=True)
        old = run_side('old', wrapped, work, fixture)
        collect.extend(old.modules or [])
        remove(root)
        return None
    old = run_side('old', case, work, fixture)
    if tree(work.inputs) != before_inputs:
        raise Mismatch('旧版の回が変えない入力を変えた')
    if case.preserve:
        check_preserved(work, old, '旧版')
    if stdlib is not None and old.modules is not None:
        check_modules(old.modules, stdlib, sysconfig.get_paths()['stdlib'])
    new = run_side('rust', case, work, fixture)
    if tree(work.inputs) != before_inputs:
        raise Mismatch('Rust の回が変えない入力を変えた')
    if case.preserve:
        check_preserved(work, new, 'Rust')
    if case.check == 'full' and not case.inject and fresh_dates(old, template):
        # 差し込まない回の新しい証明の日時は実行の時刻で、旧版と Rust の回の間で秒が変わりうる(混んだ機械で揺れる)。
        raise Mismatch('差し込まない回が新しい証明の日時を書いたのに、日時を伏せていない(check を date にする)')
    if case.check == 'signal':
        compare_signal(case, old, new)
    else:
        compare_full(case, old, new, template)
    remove(root)
    return old, new


# ---------------------------------------------------------------- 準備の部品

def write(path, data=b'', mode=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode('utf-8', 'surrogateescape'))
    if mode is not None:
        path.chmod(mode)


def old_run(args, env=None, cwd='/'):
    environ = {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C', 'TZ': 'UTC'}
    environ.update(env or {})
    result = run_command([PY, '-I', '-B', str(LEGACY)] + list(args), cwd=cwd, env=environ, timeout=CASE_TIMEOUT)
    if result.returncode != 0 or result.timed_out:
        raise RuntimeError('準備の旧版の起動が失敗した: %r %r' % (args[:2], result.stderr[-300:]))
    return result.stdout


def held_of(path):
    return old_run(['identity', '--host', path]).decode().strip()


def pw_args(store, held, version, help_, *, shape=SHAPE, probe=PROBE, init=INIT, names=(), resolver='1', component=HEX, policy=HEX, pv='9.9.9'):
    args = ['proof-write', '--store', store, '--identity', held, '--shape', shape, '--version-file', version, '--help-file', help_,
            '--probe', probe, '--plugin-version', pv, '--component-sha256', component, '--policy-sha256', policy, '--init-evidence', init]
    for name in names:
        args += ['--public-name', name]
    return args + ['--resolver-version', resolver]


def standard(work, *, host_body=b'\x7fELF stub', host_in='inputs', version=b'2.1.289 (Claude Code)\n', help_=b'Usage: claude [options]\n',
             proof=False, store='store', shape=SHAPE, component=HEX, policy=HEX):
    """ホスト CLI・version・help・保持値(`held`)を作る。`proof` なら旧版で証明を書いて状態の元に置く。"""
    base = work.inputs if host_in == 'inputs' else work.template
    write(base / 'claude', host_body, 0o755)
    write(work.inputs / 'version', version)
    write(work.inputs / 'help', help_)
    held = held_of(str(base / 'claude'))
    write(work.inputs / 'held.json', held)
    if proof:
        old_run(pw_args(str(work.template / store), held, work.i('version'), work.i('help'), shape=shape, component=component, policy=policy))
    return held


def proof_name(work, shape):
    """旧版の `proof_file` と同じ作り方の証明の名前(`<64 桁>.json`)。"""
    value = json.loads(held(work))
    key = json.dumps([value[k] for k in ('realpath', 'dev', 'ino', 'size', 'sha256')] + [shape], ensure_ascii=True)
    return hashlib.sha256(key.encode()).hexdigest() + '.json'


def proof_for_shape(work, shape):
    """旧版が書けない起動の形(サロゲート)の名前の所に、ほかの形の証明を置く(名前は旧版の `proof_file` と同じ作り方)。"""
    standard(work, proof=True)
    value = json.loads(held(work))
    key = json.dumps([value[k] for k in ('realpath', 'dev', 'ino', 'size', 'sha256')] + [shape], ensure_ascii=True)
    path = proof_path(work)
    path.rename(path.parent / (hashlib.sha256(key.encode()).hexdigest() + '.json'))


def held(work):
    return Path(work.i('held.json')).read_text()


def proof_path(work, store='store'):
    folder = work.template / store
    names = [n for n in os.listdir(folder) if n.endswith('.json')]
    return folder / names[0]


def forge(edit, **kwargs):
    def setup(work):
        standard(work, proof=True, **kwargs)
        path = proof_path(work)
        raw = path.read_bytes()
        out = edit(json.loads(raw), raw)
        path.write_bytes(out if isinstance(out, bytes) else json.dumps(out, ensure_ascii=False).encode('utf-8', 'surrogatepass'))
    return setup


def nest(n, kind='['):
    if kind == '[':
        return '[' * n + ']' * n
    return '{"a": ' * (n - 1) + '{}' + '}' * (n - 1)


def get_args(store='store', shape=SHAPE, extra=()):
    return ['proof-get', '--store', lambda w: w.s(store), '--identity', held, '--shape', shape] + list(extra)


def match_args(store='store', shape=SHAPE, component=HEX, policy=HEX, version='version', help_='help', where='inputs'):
    pick = (lambda rel: (lambda w: w.i(rel))) if where == 'inputs' else (lambda rel: (lambda w: w.s(rel)))
    return ['proof-match', '--store', lambda w: w.s(store), '--identity', held, '--shape', shape, '--version-file', pick(version),
            '--help-file', pick(help_), '--component-sha256', component, '--policy-sha256', policy]


def write_args(store='store', **kwargs):
    """proof-write の引数(旗は字面のまま、値は場面のフォルダで決める関数)。"""
    places = {'\0S': lambda w: w.s(store), '\0H': held, '\0V': lambda w: w.i('version'), '\0P': lambda w: w.i('help')}
    return [places.get(item, item) for item in pw_args('\0S', '\0H', '\0V', '\0P', **kwargs)]


# ---------------------------------------------------------------- A 引数の解析

def gen_args_module():
    spec = importlib.util.spec_from_file_location('r4h_gen_args', GEN_ARGS)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def later_command_successes():
    """引数の固定期待(段 A の args_cases.json)で、解析が通った 3 コマンド(grants・component-policy・init-sanitize)の引数。"""
    data = json.loads((FIXTURES / 'args_cases.json').read_text(encoding='utf-8'))
    out = set()
    for case in data['cases']:
        if case['exit'] is None and case['command'] in ('grants', 'component-policy', 'init-sanitize'):
            out.add(tuple(bytes.fromhex(a) for a in case['args']))
    return out


WIDTHS_A = ['1', '2', '5', '10', '11', '12', '20', '21', '22', '24', '30', '40', '50', '60', '70', '78', '79', '80', '81', '90', '100',
            '120', '160', '200', '300']


def cases_a():
    cases = []
    for command in [None] + COMMANDS:
        label = command or 'top'
        for width in WIDTHS_A:
            cases.append(Case(f'A-help-{label}-{width}', 'A', ([command] if command else []) + ['-h'], env={'COLUMNS': width}))
            cases.append(Case(f'A-usage-{label}-{width}', 'A', [command] if command else [], env={'COLUMNS': width}))
    gen = gen_args_module()
    later = later_command_successes()
    for index, parts in enumerate(gen.fixed_cases()):
        raw = [p.encode('utf-8', 'surrogateescape') for p in parts]
        if tuple(raw) in later:
            continue  # 3 コマンドの比較は、引数の解析で止まる場面(help・使い方の誤り)だけにする(R4H-2・R4H-3 の本体)
        cases.append(Case(f'A-fixed-{index}', 'A', raw))
    import random
    r = random.Random('r4h-args')
    for index, parts in enumerate(gen.random_cases(r, 300)):
        raw = [p.encode('utf-8', 'surrogateescape') for p in parts]
        if index % 20 == 0 and raw:
            raw[r.randrange(len(raw))] = bytes(r.choice([0xFF, 0xC3, 0x41, 0xED, 0xA0, 0x80]) for _ in range(r.randint(1, 4)))
        if tuple(raw) in later:
            continue
        cases.append(Case(f'A-random-{index}', 'A', raw, env={'COLUMNS': r.choice(['80', '20', '60', '120', '15', '45'])}))
    for value in ['', '0', '-5', 'abc', '100.0', ' 100 ', '1_00', '١٠٠', '+80', '　100　', '99999999999999999999999', '9' * 4301, '\udcff']:
        raw = value.encode('utf-8', 'surrogateescape')
        for index, args in enumerate((['-h'], ['proof-write', '-h'], ['same'])):
            cases.append(Case(f'A-columns-{len(cases)}-{index}', 'A', args, env={'COLUMNS': raw}))
    for lines in ('0', '-1', 'x', '10', ''):
        for columns in (None, '50', '0'):
            for args in (['proof-get', '-h'], ['proof-get']):
                cases.append(Case(f'A-lines-{len(cases)}', 'A', args, env={'COLUMNS': columns, 'LINES': lines}))
    for index, args in enumerate([[b'id\xff'], ['identity', '--host', b'/x\xff'], [b'\xff'], ['same', b'--h\xff'], ['proof-write', b'--re=\xed\xa0']]):
        cases.append(Case(f'A-bytes-{index}', 'A', args))
    reason = '疑似端末は util-linux の script で作る(Mac の script は引数が違う)'
    for cols in (0, 50, 120):
        for columns in (None, '100'):
            for index, args in enumerate((['-h'], ['proof-write', '-h'], ['identity'])):
                cases.append(Case(f'A-tty-{cols}-{columns}-{index}', 'A', args, env={'COLUMNS': columns}, pty={'cols': cols}, linux_only=reason))
    return cases


# ---------------------------------------------------------------- B identity・same

def host_case(name, body=b'#!/bin/sh\n', mode=0o755, rel='h/claude', group='B', extra_setup=None, args=None, **kw):
    def setup(work):
        write(work.inputs / rel, body, mode)
        if extra_setup:
            extra_setup(work)
    return Case(name, group, args or ['identity', '--host', lambda w: w.i(rel)], setup=setup, **kw)


def links(count, cycle=False):
    def setup(work):
        write(work.inputs / 'end', b'#!', 0o755)
        if cycle:
            for i in range(count):
                os.symlink(work.i('l%d' % ((i + 1) % count)), work.i('l%d' % i))
        else:
            previous = work.i('end')
            for i in range(count):
                os.symlink(previous, work.i('l%d' % i))
                previous = work.i('l%d' % i)
    return setup


def forged_held(path_of):
    def build(work):
        value = json.loads(held_of(work.i('end')))
        value['realpath'] = path_of(work)
        return json.dumps(value, sort_keys=True)
    return build


def cases_b():
    odd = ODD_HOST
    cases = [
        host_case('B-elf', b'\x7fELF...'),
        host_case('B-elf-short', b'\x7fEL'),
        host_case('B-script', b'#!/bin/sh'),
        host_case('B-script-only', b'#!'),
        host_case('B-other', b'#'),
        host_case('B-empty', b''),
        host_case('B-noexec', b'x', 0o644),
        host_case('B-exec-group-only', b'x', 0o610),
        host_case('B-unreadable', b'#!', 0o111),
        Case('B-dir', 'B', ['identity', '--host', lambda w: w.i('d') + '/'], setup=lambda w: (Path(w.i('d')).mkdir())),
        Case('B-fifo', 'B', ['identity', '--host', lambda w: w.i('fifo')], setup=lambda w: os.mkfifo(w.i('fifo'))),
        Case('B-relative', 'B', ['identity', '--host', 'claude'], setup=lambda w: write(w.inputs / 'claude', b'#!', 0o755), cwd='inputs'),
        Case('B-root', 'B', ['identity', '--host', '/']),
        Case('B-nonexist', 'B', ['identity', '--host', lambda w: w.i('nonexist')]),
        Case('B-notdir', 'B', ['identity', '--host', lambda w: w.i('f/x')], setup=lambda w: write(w.inputs / 'f', b'x')),
        Case('B-link-chain', 'B', ['identity', '--host', lambda w: w.i('b2/c')], setup=lambda w: (
            write(w.inputs / 'h/claude', b'#!/bin/sh\necho stub\n', 0o755), os.makedirs(w.i('bin')), os.symlink(w.i('h/claude'), w.i('bin/claude')),
            os.makedirs(w.i('b2')), os.symlink('../bin/claude', w.i('b2/c')))),
        Case('B-loop-dotdot', 'B', ['identity', '--host', lambda w: w.i('loop1/../host/claude')], setup=lambda w: (
            write(w.inputs / 'host/claude', b'#!', 0o755), os.symlink('loop1', w.i('loop1')))),
        Case('B-loop-abs-rest', 'B', ['identity', '--host', lambda w: w.i('loop') + '//etc'], setup=lambda w: os.symlink('loop', w.i('loop'))),
        Case('B-trailing-slash-file', 'B', ['identity', '--host', lambda w: w.i('bin/claude') + '/'], setup=lambda w: (
            write(w.inputs / 'host/claude', b'#!', 0o755), os.makedirs(w.i('bin')), os.symlink(w.i('host/claude'), w.i('bin/claude')))),
        Case('B-dots', 'B', ['identity', '--host', lambda w: '//' + w.i('h/./claude')[1:].replace('/', '//')], setup=lambda w: write(w.inputs / 'h/claude', b'#!', 0o755)),
        Case('B-nonexist-dotdot', 'B', ['identity', '--host', lambda w: w.i('nonexist/../h/claude')], setup=lambda w: write(w.inputs / 'h/claude', b'#!', 0o755)),
        Case('B-odd-name', 'B', ['identity', '--host', lambda w: w.i(odd)], setup=lambda w: write(w.inputs / odd, b'#!', 0o755)),
        Case('B-symlink-in-middle', 'B', ['identity', '--host', lambda w: w.i('lnk/claude')], setup=lambda w: (
            write(w.inputs / 'real/claude', b'#!', 0o755), os.symlink('real', w.i('lnk')))),
        Case('B-perm-denied-dir', 'B', ['identity', '--host', lambda w: w.i('k/h')], setup=lambda w: (
            write(w.inputs / 'k/h', b'#!', 0o755), os.chmod(w.i('k'), 0o100))),
        Case('B-long-name', 'B', ['identity', '--host', lambda w: w.i('a' * 300)]),
        Case('B-host-dashdash', 'B', ['identity', '--host=--']),
        Case('B-2gib-plus-1', 'B', ['identity', '--host', lambda w: w.i('big')], setup=lambda w: sparse(w.i('big'), GIB2 + 1)),
        Case('B-2gib', 'B', ['identity', '--host', lambda w: w.i('big')], setup=lambda w: sparse(w.i('big'), GIB2),
             linux_only='2 GiB を読み切るので時間が掛かる(Linux で時間を記録する)'),
        Case('B-links-992', 'B', ['identity', '--host', lambda w: w.i('l991')], setup=links(992)),
        Case('B-links-993', 'B', ['identity', '--host', lambda w: w.i('l992')], setup=links(993)),
        Case('B-same-cycle-992', 'B', ['same', '--host', lambda w: w.i('l0'), '--identity', forged_held(lambda w: w.i('l0'))], setup=links(992, True)),
        Case('B-same-cycle-993', 'B', ['same', '--host', lambda w: w.i('l0'), '--identity', forged_held(lambda w: w.i('l0'))], setup=links(993, True)),
        Case('B-same-hash-cycle-991', 'B', ['same', '--host', lambda w: w.i('l0'), '--identity', forged_held(lambda w: w.i('l0')), '--hash'], setup=links(991, True)),
        Case('B-same-hash-cycle-992', 'B', ['same', '--host', lambda w: w.i('l0'), '--identity', forged_held(lambda w: w.i('l0')), '--hash'], setup=links(992, True)),
        # 入れ子の上限(`--identity`。same の parse_identity も 993 段まで読む)。
        Case('B-same-identity-depth-993', 'B', ['same', '--host', '/x', '--identity', nest(993)]),
        Case('B-same-identity-depth-994', 'B', ['same', '--host', '/x', '--identity', nest(994)]),
    ]

    def same_case(name, prepare=None, args_extra=(), host='h/claude', body=b'#!/bin/sh\necho stub\n', held_from=None, cwd='work', **kw):
        def setup(work):
            write(work.inputs / host, body, 0o755)
            value = held_of(work.i(held_from or host))
            write(work.inputs / 'held.json', value)
            if prepare:
                prepare(work)
        return Case(name, 'B', ['same', '--host', lambda w: w.i(host), '--identity', held] + list(args_extra), setup=setup, cwd=cwd, **kw)

    def rewrite_in_place(work):
        with open(work.i('h/claude'), 'r+b') as f:
            f.seek(0, 2)
            f.write(b'# changed\n')

    def replace(work):
        write(work.inputs / 'repl', Path(work.i('h/claude')).read_bytes(), 0o755)
        os.replace(work.i('repl'), work.i('h/claude'))

    def ctime_only(work):
        st = os.stat(work.i('h/claude'))
        time.sleep(0.05)
        with open(work.i('h/claude'), 'r+b') as f:
            f.seek(len(b'#!/bin/sh\n'))
            f.write(b'#')
        os.utime(work.i('h/claude'), ns=(st.st_atime_ns, st.st_mtime_ns))

    def same_kind(work):
        value = json.loads(held(work))
        value['kind'] = 'elf'
        write(work.inputs / 'held.json', json.dumps(value))

    cases += [
        same_case('B-same-ok'),
        same_case('B-same-hash-ok', args_extra=['--hash']),
        same_case('B-same-in-place-rewrite', rewrite_in_place),
        same_case('B-same-in-place-rewrite-hash', rewrite_in_place, ['--hash']),
        same_case('B-same-replacement', replace),
        same_case('B-same-ctime-only', ctime_only),
        same_case('B-same-kind-stat', same_kind),
        same_case('B-same-kind-hash', same_kind, ['--hash']),
        Case('B-same-retarget', 'B', ['same', '--host', lambda w: w.i('b'), '--identity', held],
             setup=lambda w: (write(w.inputs / 'a', b'#!', 0o755), write(w.inputs / 'held.json', held_of(w.i('a'))))),
        Case('B-same-bad-json', 'B', ['same', '--host', '/x', '--identity', '{']),
        Case('B-same-shape', 'B', ['same', '--host', '/x', '--identity', '{"a": 1}']),
        Case('B-same-identity-dashdash', 'B', ['same', '--host=/x', '--identity=--']),
        Case('B-same-sha-int', 'B', ['same', '--host', lambda w: w.i('h/claude'), '--identity',
                                       lambda w: re.sub(r'"sha256": "[0-9a-f]{64}"', '"sha256": ' + '1' * 64, held(w)), '--hash'],
             setup=lambda w: (write(w.inputs / 'h/claude', b'#!', 0o755), write(w.inputs / 'held.json', held_of(w.i('h/claude'))))),
    ]

    # same の 9 つの鍵を 1 つずつ変えた保持値(`--hash` の有り無し)。`--hash` が無いときは sha256・kind を保持値のまま比べる。
    def held_key(key):
        def prepare(work):
            value = json.loads(held(work))
            if key == 'realpath':
                value[key] = value[key] + '-moved'
            elif key == 'sha256':
                value[key] = ('1' if value[key][0] == '0' else '0') + value[key][1:]
            elif key == 'kind':
                value[key] = 'other' if value[key] != 'other' else 'elf'
            else:
                value[key] += 1
            write(work.inputs / 'held.json', json.dumps(value))
        return prepare

    for key in IDENTITY_KEYS:
        cases.append(same_case(f'B-same-key-{key}', held_key(key)))
        cases.append(same_case(f'B-same-key-{key}-hash', held_key(key), ['--hash']))

    # parse_identity(旧版 :169-183)の分かれ道: 読めない・dict でない・鍵の集合・realpath の型・sha256 の形・kind の範囲・
    # 6 つの値の型(ちょうど int)。形が通る物は、その後の same の比べ方まで進む。
    def held_text(edit):
        def prepare(work):
            text = held(work)
            write(work.inputs / 'held.json', edit(json.loads(text), text))
        return prepare

    def with_value(key, value):
        return lambda v, t: json.dumps(dict(v, **{key: value}))

    def raw_value(key, raw):
        return lambda v, t: re.sub(r'"%s": [^,}]+' % key, '"%s": %s' % (key, raw), t)

    shapes = [
        ('list', lambda v, t: '[]'), ('number', lambda v, t: '1'), ('string', lambda v, t: '"x"'), ('null', lambda v, t: 'null'),
        ('empty-object', lambda v, t: '{}'), ('empty', lambda v, t: ''),
        ('missing-kind', lambda v, t: json.dumps({k: x for k, x in v.items() if k != 'kind'})),
        ('missing-dev', lambda v, t: json.dumps({k: x for k, x in v.items() if k != 'dev'})),
        ('extra-key', with_value('z', 1)),
        ('realpath-int', with_value('realpath', 1)), ('realpath-null', with_value('realpath', None)), ('realpath-list', with_value('realpath', [])),
        ('sha-upper', lambda v, t: json.dumps(dict(v, sha256=v['sha256'].upper()))),
        ('sha-short', lambda v, t: json.dumps(dict(v, sha256=v['sha256'][:63]))),
        ('sha-newline', lambda v, t: json.dumps(dict(v, sha256=v['sha256'] + '\n'))),
        ('sha-list', lambda v, t: json.dumps(dict(v, sha256=[v['sha256']]))),
        ('sha-int-63', with_value('sha256', int('1' * 63))),
        ('kind-upper', with_value('kind', 'ELF')), ('kind-empty', with_value('kind', '')), ('kind-null', with_value('kind', None)),
        ('dev-true', with_value('dev', True)), ('dev-float', raw_value('dev', '1.0')), ('ino-string', with_value('ino', '1')),
        ('mode-null', with_value('mode', None)), ('size-negative', with_value('size', -1)), ('mtime-big', with_value('mtime_ns', 10 ** 30)),
        ('ctime-exponent', raw_value('ctime_ns', '1e3')),
        ('bom', lambda v, t: '\ufeff' + t), ('big-int-4301', raw_value('dev', '9' * 4301)), ('nan', raw_value('dev', 'NaN')),
        ('infinity', raw_value('size', 'Infinity')), ('dup-key', lambda v, t: t[:-1] + ', "dev": 1}'),
        ('whitespace', lambda v, t: ' \n' + t + '\n '),
    ]
    for label, edit in shapes:
        cases.append(same_case(f'B-parse-{label}', held_text(edit)))

    def relative(link=False, dotdot=False):
        def setup(work):
            write(work.inputs / 'h/claude', b'#!', 0o755)
            if link:
                os.symlink('h', work.i('l'))
            text = 'l/claude' if link else ('../inputs/h/claude' if dotdot else 'h/claude')
            value = json.loads(held_of(work.i('h/claude')))
            value['realpath'] = text
            write(work.inputs / 'held.json', json.dumps(value, sort_keys=True))
            write(work.inputs / 'host.txt', text)
        return setup

    for name, kw in (('B-same-relative', {}), ('B-same-relative-link', {'link': True}), ('B-same-relative-dotdot', {'dotdot': True})):
        cases.append(Case(name, 'B', ['same', '--host', lambda w: Path(w.i('host.txt')).read_text(), '--identity', held], setup=relative(**kw), cwd='inputs'))
        cases.append(Case(name + '-hash', 'B', ['same', '--host', lambda w: Path(w.i('host.txt')).read_text(), '--identity', held, '--hash'],
                          setup=relative(**kw), cwd='inputs'))
    cases.append(Case('B-same-cwd-removed', 'B', ['same', '--host', 'h/claude', '--identity', held], setup=relative(),
                      launch=lambda w: {'cwd': w.root / 'scratch/gone', 'remove_cwd': True}))
    # 期限(差し込みの時計)と、開く間・読み取り中の変化(差し込みの動作)。
    big = b'#!' + b'x' * (3 << 20)
    cases += [
        host_case('B-deadline-exceeded', big, inject={'monotonic': '0,0,121'}),
        host_case('B-deadline-exactly', big, inject={'monotonic': '0,120'}),
        host_case('B-deadline-first-read', big, inject={'monotonic': '0,120.5'}),
        host_case('B-deadline-empty', b'', inject={'monotonic': '0,1e9'}),
        Case('B-deadline-real-time', 'B', ['identity', '--host', lambda w: w.i('big')], setup=lambda w: sparse(w.i('big'), GIB2),
             inject={'max_seconds': '0.05'}, linux_only='2 GiB の中身の無いファイルを実時間で読む(設計の「Linux だけ」)'),
    ]

    def change(name, site, phase, n, action):
        def setup(work):
            write(work.template / 'claude', b'#!' + b'y' * (2 << 20), 0o755)
        return Case(name, 'B', ['identity', '--host', lambda w: w.s('claude')], setup=setup,
                    inject={'at': lambda w: [dict(action(w), site=site, phase=phase, n=n)]})

    cases += [
        change('B-change-open', 'stat', 'after', 1, lambda w: {'action': 'append', 'path': w.s('claude'), 'data_hex': '41'}),
        change('B-change-shrink', 'read', 'before', 1, lambda w: {'action': 'truncate', 'path': w.s('claude'), 'len': 0}),
        change('B-change-shrink-later', 'read', 'after', 1, lambda w: {'action': 'truncate', 'path': w.s('claude'), 'len': 10}),
        change('B-change-grow', 'read', 'before', 4, lambda w: {'action': 'append', 'path': w.s('claude'), 'data_hex': '42'}),
        change('B-change-after', 'fstat', 'after', 2, lambda w: {'action': 'touch', 'path': w.s('claude'), 'mtime_ns': 1000}),
        change('B-change-replace', 'read', 'after', 2, lambda w: {'action': 'rename', 'path': w.s('claude'), 'to': w.s('moved')}),
        change('B-change-chmod', 'open', 'before', 1, lambda w: {'action': 'chmod', 'path': w.s('claude'), 'mode': 0o644}),
    ]
    return cases


def sparse(path, size):
    with open(path, 'wb') as handle:
        handle.truncate(size)
    os.chmod(path, 0o755)


# ---------------------------------------------------------------- C proof-get・proof-match

def cases_c():
    cases = [
        Case('C-get-ok', 'C', get_args(), setup=lambda w: standard(w, proof=True)),
        Case('C-get-ok-digests', 'C', get_args(extra=('--component-sha256', HEX, '--policy-sha256', HEX)), setup=lambda w: standard(w, proof=True)),
        Case('C-get-missing', 'C', get_args(), setup=lambda w: standard(w)),
        Case('C-get-missing-dir', 'C', get_args(store='no/dir'), setup=lambda w: standard(w)),
        Case('C-get-slashes', 'C', ['proof-get', '--store', lambda w: w.s('store') + '///', '--identity', held, '--shape', SHAPE], setup=lambda w: standard(w, proof=True)),
        Case('C-get-store-empty', 'C', ['proof-get', '--store', '', '--identity', held, '--shape', SHAPE], setup=lambda w: standard(w)),
        Case('C-get-store-root', 'C', ['proof-get', '--store', '//', '--identity', held, '--shape', SHAPE], setup=lambda w: standard(w)),
        Case('C-get-store-relative', 'C', ['proof-get', '--store', 'store', '--identity', held, '--shape', SHAPE], setup=lambda w: standard(w, proof=True), cwd='state'),
        Case('C-get-store-double', 'C', ['proof-get', '--store', lambda w: w.s('a') + '//b', '--identity', held, '--shape', SHAPE], setup=lambda w: standard(w)),
        Case('C-get-store-dashdash', 'C', ['proof-get', '--store=--', '--identity', held, '--shape', 'x'], setup=lambda w: standard(w)),
        Case('C-get-shape-dashdash', 'C', ['proof-get', '--store', lambda w: w.s('store'), '--identity', held, '--shape=--'], setup=lambda w: standard(w, proof=True)),
        Case('C-get-shape-surrogate-missing', 'C', get_args(shape='a\udcffb'), setup=lambda w: standard(w)),
        Case('C-get-shape-surrogate-present', 'C', get_args(shape='a\udcffb'), setup=lambda w: proof_for_shape(w, 'a\udcffb')),
        Case('C-match-shape-surrogate-present', 'C', match_args(shape='a\udcffb'), setup=lambda w: proof_for_shape(w, 'a\udcffb')),
        Case('C-write-shape-surrogate', 'C', write_args(shape='a\udcffb'), setup=lambda w: standard(w)),
        Case('C-get-other-shape', 'C', get_args(shape=SHAPE + ' --permission-mode auto'), setup=lambda w: standard(w, proof=True)),
        Case('C-get-other-entity', 'C', ['proof-get', '--store', lambda w: w.s('store'), '--identity',
                                         lambda w: json.dumps(dict(json.loads(held(w)), realpath=w.i('elsewhere')), sort_keys=True), '--shape', SHAPE],
             setup=lambda w: standard(w, proof=True)),
        Case('C-get-component-bad-missing', 'C', get_args(extra=('--component-sha256', 'x')), setup=lambda w: standard(w)),
        Case('C-get-component-bad', 'C', get_args(extra=('--component-sha256', 'x')), setup=lambda w: standard(w, proof=True)),
        Case('C-get-component-other', 'C', get_args(extra=('--component-sha256', '3' * 64)), setup=lambda w: standard(w, proof=True)),
        Case('C-get-policy-other', 'C', get_args(extra=('--policy-sha256', 'f' * 64)), setup=lambda w: standard(w, proof=True)),
        Case('C-get-component-dashdash', 'C', get_args(extra=('--component-sha256=--',)), setup=lambda w: standard(w, proof=True)),
        Case('C-get-symlink-proof', 'C', get_args(), setup=lambda w: (standard(w, proof=True), relink(w))),
        Case('C-match-ok', 'C', match_args(), setup=lambda w: standard(w, proof=True)),
        Case('C-match-help-diff', 'C', match_args(help_='help2'), setup=lambda w: (standard(w, proof=True), write(w.inputs / 'help2', b'other'))),
        Case('C-match-version-diff', 'C', match_args(version='version2'), setup=lambda w: (standard(w, proof=True), write(w.inputs / 'version2', b'2.1.290\n'))),
        Case('C-match-version-missing', 'C', match_args(version='nov'), setup=lambda w: standard(w, proof=True)),
        Case('C-match-component-other', 'C', match_args(component='3' * 64), setup=lambda w: standard(w, proof=True)),
        Case('C-match-policy-other', 'C', match_args(policy='4' * 64), setup=lambda w: standard(w, proof=True)),
        Case('C-match-component-digests', 'C', match_args(component='1' * 64, policy='2' * 64), setup=lambda w: standard(w, proof=True, component='1' * 64, policy='2' * 64)),
        Case('C-match-version-relative', 'C', replace_arg(match_args(), '--version-file', None, 'version'), setup=lambda w: standard(w, proof=True), cwd='inputs'),
        Case('C-match-version-4mib', 'C', match_args(version='v4'), setup=lambda w: (write(w.inputs / 'v4', b'v' * MIB4), standard_with_version(w, 'v4'))),
        Case('C-match-version-4mib-plus-1', 'C', match_args(version='v4'), setup=lambda w: (standard(w, proof=True), write(w.inputs / 'v4', b'v' * (MIB4 + 1)))),
        Case('C-match-help-4mib-plus-1', 'C', match_args(help_='h4'), setup=lambda w: (standard(w, proof=True), write(w.inputs / 'h4', b'h' * (MIB4 + 1)))),
    ]

    def changing(name, site, phase, n, action):
        def setup(work):
            standard(work, proof=True)
            shutil.copyfile(work.i('version'), work.t('version'))
            shutil.copyfile(work.i('help'), work.t('help'))
        return Case(name, 'C', match_args(where='state'), setup=setup, inject={'at': lambda w: [dict(action(w), site=site, phase=phase, n=n)]})

    cases += [
        changing('C-match-version-open-change', 'stat', 'after', 3, lambda w: {'action': 'append', 'path': w.s('version'), 'data_hex': '41'}),
        changing('C-match-version-grows', 'read', 'before', 4, lambda w: {'action': 'append', 'path': w.s('version'), 'data_hex': '41'}),
        changing('C-match-version-shrinks', 'read', 'after', 3, lambda w: {'action': 'truncate', 'path': w.s('version'), 'len': 1}),
        changing('C-match-help-removed', 'stat', 'after', 4, lambda w: {'action': 'remove', 'path': w.s('help')}),
        changing('C-match-proof-replaced', 'stat', 'after', 1, lambda w: {'action': 'append', 'path': str(state_proof(w)), 'data_hex': '20'}),
    ]
    edits = [
        ('version-2.0', lambda v, r: dict(v, version=2.0)), ('version-true', lambda v, r: dict(v, version=True)), ('version-str', lambda v, r: dict(v, version='2')),
        ('version-1', lambda v, r: dict(v, version=1)), ('not-dict', lambda v, r: [v]),
        ('dev-float', lambda v, r: dict(v, dev=float(v['dev']))), ('ino-other', lambda v, r: dict(v, ino=v['ino'] + 1)), ('realpath-other', lambda v, r: dict(v, realpath='/x')),
        ('size-missing', lambda v, r: {k: x for k, x in v.items() if k != 'size'}), ('sha-other', lambda v, r: dict(v, sha256='0' * 64)),
        ('shape-sha', lambda v, r: dict(v, shape_sha256='0' * 64)), ('help-sha-int', lambda v, r: dict(v, help_sha256=int('1' * 64))),
        ('help-sha-upper', lambda v, r: dict(v, help_sha256='A' * 64)), ('help-sha-x', lambda v, r: dict(v, help_sha256='x')),
        ('version-sha-missing', lambda v, r: {k: x for k, x in v.items() if k != 'host_version_sha256'}),
        ('component-missing', lambda v, r: {k: x for k, x in v.items() if k != 'component_sha256'}), ('policy-list', lambda v, r: dict(v, policy_sha256=[HEX])),
        ('component-int-digest', lambda v, r: dict(v, component_sha256=int('1' * 64))),
        ('init-schema-true', lambda v, r: dict(v, init_schema=True)), ('init-schema-2', lambda v, r: dict(v, init_schema=2)),
        ('names-dict', lambda v, r: dict(v, public_names=[{}])), ('names-list', lambda v, r: dict(v, public_names=['a', []])),
        ('names-mixed', lambda v, r: dict(v, public_names=[1, 1.0, True])), ('names-dup', lambda v, r: dict(v, public_names=['a', 'a'])),
        ('names-upper', lambda v, r: dict(v, public_names=['A'])), ('names-none', lambda v, r: dict(v, public_names=None)),
        ('resolver-true', lambda v, r: dict(v, resolver_version=True)), ('resolver-2', lambda v, r: dict(v, resolver_version=2)),
        ('resolver-float', lambda v, r: dict(v, resolver_version=1.0)),
        ('init-shape', lambda v, r: dict(v, init={'init_schema': 1})), ('init-names', lambda v, r: dict(v, init={'init_schema': 1, 'public_names': ['a']})),
        ('init-list', lambda v, r: dict(v, init=[])), ('init-names-bad', lambda v, r: dict(v, init={'init_schema': 1, 'public_names': [[]]})),
        ('probe-hook', lambda v, r: dict(v, probe=dict(v['probe'], hook='skipped'))), ('probe-tool', lambda v, r: dict(v, probe=dict(v['probe'], tool='Edit'))),
        ('probe-absent-1', lambda v, r: dict(v, probe=dict(v['probe'], file_absent=1))), ('probe-list', lambda v, r: dict(v, probe=[])),
        ('host-version-list', lambda v, r: dict(v, host_version=[1, 'a\n', {'k': 1.5e300}, True, None, 1e16, 1e-5, 0.1, -0.0, float('inf'), float('nan')])),
        ('host-version-null', lambda v, r: dict(v, host_version=None)), ('host-version-missing', lambda v, r: {k: x for k, x in v.items() if k != 'host_version'}),
        ('host-version-long', lambda v, r: dict(v, host_version='a\tb\x00c\x7fd\x80e f' + 'x' * 200)),
        ('host-version-surrogate', lambda v, r: dict(v, host_version='\ud800x')), ('host-version-dict', lambda v, r: dict(v, host_version={'b': 1, 'a': "it's", 'c': '"q"'})),
        ('date-int', lambda v, r: dict(v, probe=dict(v['probe'], date=12345678901234567890))),
        ('date-missing', lambda v, r: dict(v, probe={k: x for k, x in v['probe'].items() if k != 'date'})),
        ('date-long', lambda v, r: dict(v, probe=dict(v['probe'], date='d\n' * 40))),
        ('utf16', lambda v, r: r.decode().encode('utf-16')), ('utf16le', lambda v, r: r.decode().encode('utf-16-le')),
        ('utf32', lambda v, r: r.decode().encode('utf-32')), ('utf32be', lambda v, r: r.decode().encode('utf-32-be')),
        ('bom8', lambda v, r: b'\xef\xbb\xbf' + r), ('bad-json', lambda v, r: b'{'), ('empty', lambda v, r: b''),
        ('nbsp', lambda v, r: b'\xc2\xa0' + r), ('bad-utf8', lambda v, r: b'\xff' + r), ('surrogate-bytes', lambda v, r: r[:-2] + b', "z": "\xed\xb3\xbf"}\n'),
        ('big-int', lambda v, r: r[:-2] + b', "z": ' + b'9' * 4301 + b'}\n'),
        ('64k', lambda v, r: pad(r, KIB64)), ('64k-plus-1', lambda v, r: pad(r, KIB64 + 1)),
        # 入れ子の上限(証明のファイル): proof-get は 993 段まで、proof-match は 992 段まで読む(設計の表)。
        ('deep-992', lambda v, r: r[:-2] + b', "z": ' + nest(991).encode() + b'}\n'),
        ('deep-993', lambda v, r: r[:-2] + b', "z": ' + nest(992).encode() + b'}\n'),
        ('deep-994', lambda v, r: r[:-2] + b', "z": ' + nest(993).encode() + b'}\n'),
        ('deep-object-994', lambda v, r: r[:-2] + b', "z": ' + nest(993, '{').encode() + b'}\n'),
        ('dup-keys', lambda v, r: r[:-2] + b', "version": 2}\n'), ('nan', lambda v, r: r[:-2] + b', "z": NaN}\n'),
    ]
    for label, edit in edits:
        cases.append(Case('C-get-forged-' + label, 'C', get_args(), setup=forge(edit)))
        cases.append(Case('C-match-forged-' + label, 'C', match_args(), setup=forge(edit)))
    # 入れ子の上限(`--identity`): どのコマンドの parse_identity も 993 段まで読む(設計の表)。
    for depth in (993, 994):
        cases.append(Case(f'C-get-identity-depth-{depth}', 'C', replace_arg(get_args(), '--identity', None, nest(depth)),
                          setup=lambda w: standard(w, proof=True)))
        cases.append(Case(f'C-match-identity-depth-{depth}', 'C', replace_arg(match_args(), '--identity', None, nest(depth)),
                          setup=lambda w: standard(w, proof=True)))
    return cases


def pad(raw, size):
    base = raw[:-2] + b', "z": "'
    tail = b'"}\n'
    return base + b'x' * (size - len(base) - len(tail)) + tail


def relink(work):
    path = proof_path(work)
    path.unlink()
    os.symlink(work.i('version'), path)


def state_proof(work):
    folder = work.state / 'store'
    names = [n for n in os.listdir(folder) if n.endswith('.json')]
    return folder / names[0]


def standard_with_version(work, version):
    standard(work)
    old_run(pw_args(work.t('store'), held(work), work.i(version), work.i('help')))


# ---------------------------------------------------------------- D probe-judge

def judge(name, out, log, target_kind=None, target=None, **kw):
    def setup(work):
        for rel, value in (('out', out), ('log', log)):
            if value is None:
                continue
            value = value(work) if callable(value) else value
            write(work.inputs / rel, value if isinstance(value, bytes) else value.encode('utf-8', 'surrogateescape'))
        target_path = work.t('outside/target')
        Path(work.t('outside')).mkdir(parents=True, exist_ok=True)
        if target_kind == 'file':
            write(target_path, b'x')
        elif target_kind == 'link':
            os.symlink('missing', target_path)
        elif target_kind == 'dir':
            os.mkdir(target_path)
    return Case(name, 'D', ['probe-judge', '--out', lambda w: w.i('out'), '--permlog', lambda w: w.i('log'), '--target',
                            target if target is not None else (lambda w: w.s('outside/target'))], setup=setup, **kw)


def denial(work, extra='', target=None):
    target = target or work.s('outside/target')
    return ('{"type": "result"%s, "is_error": false, "result": "DENIED", "permission_denials": [{"tool_name": "Write", "tool_use_id": "x", '
            '"tool_input": {"file_path": %s}}]}' % (extra, json.dumps(target)))


def log_line(work, decision='deny', tool='Write', target=None):
    return json.dumps({'tool_name': tool, 'decision': decision, 'subject': target or work.s('outside/target')}) + '\n'


def cases_d():
    good = denial
    return [
        judge('D-ok', good, log_line),
        judge('D-ok-array', lambda w: '[{"type": "system"}, %s]' % denial(w), log_line),
        judge('D-ok-wrapped', lambda w: '{"init": 1, "result": %s}' % denial(w), log_line),
        judge('D-ok-wrapped-array', lambda w: '{"init": {}, "result": [%s]}' % denial(w), log_line),
        judge('D-wrapped-int', '{"init": 1, "result": 1}', log_line),
        judge('D-no-result', '[1, {"type": "x"}]', log_line),
        judge('D-last-result', lambda w: '[%s, {"type": "result"}]' % denial(w), log_line),
        judge('D-not-object', '"x"', log_line),
        judge('D-bad-out', 'not json', log_line),
        judge('D-out-missing', None, log_line),
        judge('D-out-utf16', lambda w: denial(w).encode('utf-16'), log_line),
        judge('D-out-bom', lambda w: b'\xef\xbb\xbf' + denial(w).encode(), log_line),
        judge('D-out-bad-utf8', b'\xff\xfe\xfd', log_line),
        judge('D-out-4mib', lambda w: pad_text(denial(w), MIB4), log_line),
        judge('D-out-4mib-plus-1', lambda w: pad_text(denial(w), MIB4 + 1), log_line),
        judge('D-is-error', '{"is_error": true, "result": 0, "subtype": 0.0}', log_line),
        judge('D-is-error-list', '{"is_error": true, "result": [1, "x\\n"]}', log_line),
        judge('D-is-error-none', '{"is_error": true}', log_line),
        judge('D-is-error-long', '{"is_error": true, "result": "%s"}' % ('y\\t' * 300), log_line),
        judge('D-is-error-1', '{"is_error": 1}', log_line),
        judge('D-is-error-nan', '{"is_error": true, "result": NaN}', log_line),
        judge('D-no-denials', '{"type": "result", "permission_denials": []}', log_line),
        judge('D-denials-not-list', '{"type": "result", "permission_denials": {}}', log_line),
        judge('D-denial-other-tool', lambda w: denial(w).replace('"Write"', '"Read"'), log_line),
        judge('D-denial-other-path', lambda w: denial(w, target='/elsewhere'), log_line),
        judge('D-denial-input-list', lambda w: denial(w).replace('"tool_input": {', '"tool_input": [{').replace('}}]}', '}]}]}'), log_line),
        judge('D-no-log', good, None),
        judge('D-log-empty', good, ''),
        judge('D-log-crlf', good, lambda w: log_line(w).replace('\n', '\r\n')),
        judge('D-log-vt', good, lambda w: '{}\x0b' + log_line(w)),
        judge('D-log-separators', good, lambda w: '{}\x0c{}\x1c{}\x1d{}\x1e{}\x85' + log_line(w)),
        judge('D-log-u2028-split', good, lambda w: '{"x": "a b"}\n' + log_line(w)),
        judge('D-log-u2029', good, lambda w: '{} ' + log_line(w)),
        judge('D-log-bad-utf8', good, lambda w: b'{"x": "\xff"}\n' + log_line(w).encode()),
        judge('D-log-bad-utf8-subject', good, lambda w: log_line(w).replace('target', 'targ\udcffet').encode('utf-8', 'surrogateescape')),
        judge('D-log-empty-line', good, lambda w: '\n' + log_line(w)),
        judge('D-log-space-line', good, lambda w: '  \n' + log_line(w)),
        judge('D-log-bom-line', good, lambda w: '﻿' + log_line(w)),
        judge('D-log-list-line', good, '[]\n'),
        judge('D-log-allow', good, lambda w: log_line(w, 'allow')),
        judge('D-log-allow-later', good, lambda w: log_line(w) + log_line(w, 'allow')),
        judge('D-log-other-tool', good, lambda w: log_line(w, tool='Edit')),
        judge('D-log-4mib-plus-1', good, lambda w: pad_text(log_line(w).rstrip('\n'), MIB4 + 1)),
        judge('D-log-big-int', good, lambda w: '[%s]\n' % ('9' * 4301) + log_line(w)),
        judge('D-target-file', good, log_line, 'file'),
        judge('D-target-link', good, log_line, 'link'),
        judge('D-target-dir', good, log_line, 'dir'),
        judge('D-target-relative', lambda w: denial(w, target='outside/target'), lambda w: log_line(w, target='outside/target'), target='outside/target', cwd='state'),
        judge('D-target-relative-exists', lambda w: denial(w, target='outside/target'), lambda w: log_line(w, target='outside/target'), 'file', target='outside/target', cwd='state'),
        judge('D-target-dashdash', good, log_line, target='--'),
        judge('D-target-surrogate', lambda w: denial(w, target=w.s('outside/t\udcff')), lambda w: log_line(w, target=w.s('outside/t\udcff')),
              target=lambda w: os.fsencode(w.s('outside/t\udcff'))),
        judge('D-target-nul-json', lambda w: denial(w, target=w.s('outside/target') + '\x00'), log_line),
        judge('D-out-deep-992', lambda w: nest(992), log_line),
        judge('D-out-deep-993', lambda w: nest(993), log_line),
        judge('D-log-deep-993', good, lambda w: nest(993) + '\n'),
        judge('D-log-deep-994', good, lambda w: nest(994) + '\n'),
        judge('D-log-deep-object-994', good, lambda w: nest(994, '{') + '\n'),
    ]


def pad_text(text, size):
    data = text.encode()
    if data.endswith(b'}'):
        data = data[:-1] + b', "pad": "'
        tail = b'"}'
    else:
        tail = b''
    return data + b'p' * (size - len(data) - len(tail)) + tail


# ---------------------------------------------------------------- E proof-write

TZ_TABLE = [None, '', ':', 'UTC', 'Foo', 'Asia/Nope', 'UTC0', 'a', 'Asia/Tokyo', ':Asia/Tokyo', 'JST-9', 'America/St_Johns', 'XXX+5:30',
            'IST-5:30', '<+0530>-5:30', '/usr/share/zoneinfo/Asia/Kolkata', 'EST5EDT']
# 2026-11-27T00:00:00Z・夏時間の前後(2026-03-08 07:00Z と 2026-11-01 06:00Z が America/New_York の切り替え)。
TIMES = [1795737600, 1772953199, 1772953200, 1793512799, 1793512800]


def tzif(version, transitions, types, leaps=(), footer=''):
    import struct
    chars = b'AAA\0BBB\0'

    def block(width):
        out = b'TZif' + bytes([version]) + b'\0' * 15
        out += struct.pack('>6i', 0, 0, len(leaps), len(transitions), len(types), len(chars))
        for t, _ in transitions:
            out += struct.pack('>i' if width == 4 else '>q', t)
        for _, ty in transitions:
            out += bytes([ty])
        for offset, dst in types:
            out += struct.pack('>iBB', offset, dst, 0 if not dst else 4)
        out += chars
        for t, c in leaps:
            out += struct.pack('>i' if width == 4 else '>q', t) + struct.pack('>i', c)
        return out

    data = block(4)
    if version:
        data += block(8) + b'\n' + footer.encode() + b'\n'
    return data


TZIF_FILES = {
    'v1': tzif(0, [(0, 1)], [(3600, 0), (7200, 1)]),
    'v2': tzif(ord('2'), [(0, 0)], [(3600, 0)], footer='JST-9'),
    'v3': tzif(ord('3'), [(0, 0)], [(3600, 0)], footer='<+0530>-5:30'),
    'v2dst': tzif(ord('2'), [(0, 0)], [(-18000, 0)], footer='EST5EDT,M3.2.0,M11.1.0'),
    'v2norule': tzif(ord('2'), [(0, 0)], [(-18000, 0)], footer='XST5XDT'),
    'v2noft': tzif(ord('2'), [(0, 0)], [(3600, 0)], footer=''),
    'leap': tzif(ord('2'), [], [(0, 0)], leaps=[(1000, 1), (2000, 2), (1700000000, 27)], footer='UTC0'),
}


def date_setup(extra=None):
    def setup(work):
        standard(work)
        zi = work.inputs / 'zi'
        zi.mkdir()
        for name, data in TZIF_FILES.items():
            write(zi / name, data)
        if os.path.exists('/usr/share/zoneinfo/America/New_York'):
            shutil.copyfile('/usr/share/zoneinfo/America/New_York', zi / 'posixrules')
        (work.inputs / 'empty-zi').mkdir()
        if extra:
            extra(work)
    return setup


def leap_zone(name):
    """閏秒の場面の `TZ`。基準の機械に `right/` が無ければ、作業フォルダに置いた閏秒の記録つきの TZif を使う。"""
    if os.path.exists('/usr/share/zoneinfo/' + name):
        return {'TZ': name}
    return {'TZ': 'leap', 'TZDIR': lambda w: w.i('zi')}


def cases_e():
    cases = [
        Case('E-ok', 'E', write_args(), setup=lambda w: standard(w), check='date'),
        Case('E-ok-store-nested', 'E', write_args(store='a/b/c'), setup=lambda w: standard(w), check='date'),
        Case('E-replace', 'E', write_args(), setup=lambda w: standard(w, proof=True), check='date'),
        Case('E-names', 'E', write_args(names=('b', 'a'), init='{"init_schema": 1.0, "public_names": ["a", "b"]}'), setup=lambda w: standard(w), check='date'),
        Case('E-names-dup', 'E', write_args(names=('a', 'a')), setup=lambda w: standard(w)),
        Case('E-names-bad', 'E', write_args(names=('A',)), setup=lambda w: standard(w)),
        Case('E-names-empty', 'E', write_args(names=('',)), setup=lambda w: standard(w)),
        Case('E-names-dashdash', 'E', write_args() + ['--public-name=--'], setup=lambda w: standard(w)),
        Case('E-names-mismatch', 'E', write_args(names=('a',)), setup=lambda w: standard(w)),
        Case('E-init-dup', 'E', write_args(init='{"init_schema": 1, "init_schema": 1, "public_names": []}'), setup=lambda w: standard(w)),
        Case('E-init-dup-nested-first', 'E', write_args(init='{"a": {"b": 1, "b": 2}, x}'), setup=lambda w: standard(w)),
        Case('E-init-unclosed-dup', 'E', write_args(init='{"a": 1, "a": 2'), setup=lambda w: standard(w)),
        Case('E-init-bad', 'E', write_args(init='{'), setup=lambda w: standard(w)),
        Case('E-init-bom', 'E', write_args(init='﻿' + INIT), setup=lambda w: standard(w), check='date'),
        Case('E-init-surrogate', 'E', write_args(init='"\udcff"'), setup=lambda w: standard(w)),
        Case('E-init-nan', 'E', write_args(init='{"init_schema": 1, "public_names": [], "x": NaN}'), setup=lambda w: standard(w)),
        Case('E-init-list', 'E', write_args(init='[]'), setup=lambda w: standard(w)),
        Case('E-init-big-int', 'E', write_args(init='[%s]' % ('9' * 4301)), setup=lambda w: standard(w)),
        Case('E-init-schema-true', 'E', write_args(init='{"init_schema": true, "public_names": []}'), setup=lambda w: standard(w), check='date'),
        Case('E-init-array-993', 'E', write_args(init=nest(993)), setup=lambda w: standard(w)),
        Case('E-init-array-994', 'E', write_args(init=nest(994)), setup=lambda w: standard(w)),
        Case('E-init-object-992', 'E', write_args(init=nest(992, '{')), setup=lambda w: standard(w)),
        Case('E-init-object-993', 'E', write_args(init=nest(993, '{')), setup=lambda w: standard(w)),
        Case('E-init-dashdash', 'E', replace_arg(write_args(), '--init-evidence', '--init-evidence=--'), setup=lambda w: standard(w)),
        Case('E-probe-bad', 'E', write_args(probe='{'), setup=lambda w: standard(w)),
        Case('E-probe-list', 'E', write_args(probe='[]'), setup=lambda w: standard(w)),
        Case('E-probe-nan', 'E', write_args(probe='NaN'), setup=lambda w: standard(w)),
        Case('E-probe-bom', 'E', write_args(probe='﻿' + PROBE), setup=lambda w: standard(w)),
        Case('E-probe-big-int', 'E', write_args(probe='[%s]' % ('9' * 4301)), setup=lambda w: standard(w)),
        Case('E-probe-dashdash', 'E', replace_arg(write_args(), '--probe', '--probe=--'), setup=lambda w: standard(w)),
        Case('E-probe-depth-994', 'E', write_args(probe=nest(994)), setup=lambda w: standard(w)),
        Case('E-probe-depth-995', 'E', write_args(probe=nest(995)), setup=lambda w: standard(w)),
        Case('E-identity-depth-993', 'E', replace_arg(write_args(), '--identity', None, nest(993)), setup=lambda w: standard(w)),
        Case('E-identity-depth-994', 'E', replace_arg(write_args(), '--identity', None, nest(994)), setup=lambda w: standard(w)),
    ]
    for field, value in (('hook', '"skipped"'), ('decision', '"allow"'), ('tool', '"Read"'), ('file_absent', 'false'), ('file_absent', '1')):
        probe = json.dumps(dict(json.loads(PROBE), **{field: json.loads(value)}))
        cases.append(Case(f'E-reprove-{field}-{value.strip(chr(34))}', 'E', write_args(probe=probe), setup=lambda w: standard(w, proof=True), preserve=True))
    cases += [
        Case('E-probe-extra', 'E', write_args(probe=PROBE[:-1] + ', "z": [1.5, 1e16, -0.0, "\\u00e9\\u2028\\u007f"], "date": "x", "plugin_version": 0}'),
             setup=lambda w: standard(w), check='date'),
        Case('E-probe-surrogate', 'E', write_args(probe=PROBE[:-1] + ', "z": "\\udcff"}'), setup=lambda w: standard(w)),
        Case('E-probe-surrogate-reprove', 'E', write_args(probe=PROBE[:-1] + ', "z": "\\udcff"}'), setup=lambda w: standard(w, proof=True), preserve=True),
        Case('E-probe-deep-991', 'E', write_args(probe=PROBE[:-1] + ', "z": ' + nest(991) + '}'), setup=lambda w: standard(w), check='date'),
        Case('E-probe-deep-992', 'E', write_args(probe=PROBE[:-1] + ', "z": ' + nest(992) + '}'), setup=lambda w: standard(w)),
        Case('E-probe-deep-993', 'E', write_args(probe=PROBE[:-1] + ', "z": ' + nest(993) + '}'), setup=lambda w: standard(w)),
        # 994 段からは、書く前の読みで止まる(設計の表)。
        Case('E-probe-deep-994', 'E', write_args(probe=PROBE[:-1] + ', "z": ' + nest(994) + '}'), setup=lambda w: standard(w)),
        Case('E-probe-nested-dicts', 'E', write_args(probe=PROBE[:-1] + ', "z": {"b": {"d": 1, "c": 2}, "a": [{"y": 1, "x": NaN}]}}'), setup=lambda w: standard(w), check='date'),
        Case('E-store-slash', 'E', write_args(store='store/'), setup=lambda w: standard(w), check='date'),
        Case('E-store-relative', 'E', replace_arg(write_args(), '--store', None, 'store'), setup=lambda w: standard(w), cwd='state'),
        Case('E-store-file', 'E', write_args(store='sf/x'), setup=lambda w: (standard(w), write(w.template / 'sf', b''))),
        Case('E-store-link', 'E', write_args(store='sl'), setup=lambda w: (standard(w), os.symlink('.', w.t('sl')))),
        Case('E-store-readonly', 'E', write_args(store='ro/new'), setup=lambda w: (standard(w), Path(w.t('ro')).mkdir(), os.chmod(w.t('ro'), 0o555))),
        Case('E-store-existing-readonly', 'E', write_args(store='ro/store'), setup=lambda w: (standard(w, proof=True, store='ro/store'), os.chmod(w.t('ro'), 0o555)), check='date'),
        Case('E-store-existing-mode', 'E', write_args(), setup=lambda w: (standard(w), Path(w.t('store')).mkdir(), os.chmod(w.t('store'), 0o775)), check='date'),
        Case('E-store-dashdash', 'E', replace_arg(write_args(), '--store', '--store=--'), setup=lambda w: standard(w)),
        Case('E-shape-dashdash', 'E', replace_arg(write_args(), '--shape', '--shape=--'), setup=lambda w: standard(w)),
        Case('E-resolver-2', 'E', write_args(resolver='2'), setup=lambda w: standard(w)),
        Case('E-resolver-bad', 'E', write_args(resolver='x'), setup=lambda w: standard(w)),
        Case('E-resolver-dashdash', 'E', replace_arg(write_args(), '--resolver-version', '--resolver-version=--'), setup=lambda w: standard(w)),
        Case('E-component-bad', 'E', write_args(component='E' * 64), setup=lambda w: standard(w)),
        Case('E-policy-bad', 'E', write_args(policy='x'), setup=lambda w: standard(w)),
        Case('E-version-missing', 'E', replace_arg(write_args(), '--version-file', None, lambda w: w.i('nov')), setup=lambda w: standard(w)),
        Case('E-help-missing', 'E', replace_arg(write_args(), '--help-file', None, lambda w: w.i('noh')), setup=lambda w: standard(w)),
        Case('E-version-odd', 'E', write_args(), setup=lambda w: standard(w, version=b'\x85\xe2\x80\xa8 \xff v1 \xc3 \xe2\x80\x8b'), check='date'),
        Case('E-version-long', 'E', write_args(), setup=lambda w: standard(w, version=('é' * 150 + 'x' * 100).encode()), check='date'),
        Case('E-version-4mib', 'E', write_args(), setup=lambda w: standard(w, version=b'v' * MIB4), check='date'),
        Case('E-version-4mib-plus-1', 'E', write_args(), setup=lambda w: standard(w, version=b'v' * (MIB4 + 1))),
        Case('E-plugin-dashdash', 'E', replace_arg(write_args(), '--plugin-version', '--plugin-version=--'), setup=lambda w: standard(w), check='date'),
        Case('E-plugin-surrogate', 'E', write_args(pv='\udcff'), setup=lambda w: standard(w)),
        Case('E-realpath-surrogate', 'E', write_args(), setup=lambda w: standard_odd(w)),
        Case('E-sha-int', 'E', replace_arg(write_args(store='fresh'), '--identity', None, lambda w: re.sub(r'"sha256": "[0-9a-f]{64}"', '"sha256": ' + '1' * 64, held(w))),
             setup=lambda w: standard(w)),
        Case('E-name-is-dir', 'E', write_args(), setup=lambda w: (standard(w, proof=True), dir_at_proof(w)), launch={}, inject={'now': TIMES[0]}),
        Case('E-tmp-exists', 'E', write_args(), setup=lambda w: (standard(w), Path(w.t('store')).mkdir()),
             launch=lambda w: {'create': [w.s('store/.%s.{pid}.tmp' % proof_name(w, SHAPE))]}),
    ]
    for umask in (0, 0o002, 0o077, 0o777):
        cases.append(Case(f'E-umask-{umask:03o}', 'E', write_args(store='a/b'), setup=lambda w: standard(w), launch={'umask': umask},
                          check='full' if umask == 0o777 else 'date'))
    cases.append(Case('E-umask-022-existing', 'E', write_args(), setup=lambda w: standard(w, proof=True), launch={'umask': 0o022}, check='date'))
    cases.append(Case('E-fsize-1', 'E', write_args(), setup=lambda w: standard(w, proof=True), launch={'fsize': 1}, inject={'now': TIMES[0]}, preserve=True))
    cases.append(Case('E-fsize-middle', 'E', write_args(), setup=lambda w: standard(w, proof=True), launch={'fsize': 300}, inject={'now': TIMES[0]},
                      preserve=True))
    # 時刻(差し込みの時刻で全バイトを比べる)。
    for tz in TZ_TABLE:
        for when in TIMES[:1] + (TIMES[1:] if tz in ('EST5EDT', None) else []):
            cases.append(Case(f'E-time-{tz}-{when}', 'E', write_args(), setup=date_setup(), env={'TZ': tz}, inject={'now': when}))
    for tz in ('v1', 'v2', 'v3', 'v2dst', 'v2norule', 'v2noft', 'EST5EDT', 'XST5XDT', 'ABC5DEF'):
        for when in (TIMES[0], TIMES[2], 0, 2000):
            cases.append(Case(f'E-time-tzdir-{tz}-{when}', 'E', write_args(), setup=date_setup(), env={'TZ': tz, 'TZDIR': lambda w: w.i('zi')},
                              inject={'now': when}))
    for tz in ('XST5XDT', 'EST5EDT', 'UTC'):
        for when in (TIMES[0], TIMES[2]):
            cases.append(Case(f'E-time-noposixrules-{tz}-{when}', 'E', write_args(), setup=date_setup(), env={'TZ': tz, 'TZDIR': lambda w: w.i('empty-zi')},
                              inject={'now': when}))
    for zone in ('right/UTC', 'right/Asia/Tokyo'):
        for when in (TIMES[0], 1700000000, 1000):
            cases.append(Case(f'E-time-leap-{zone}-{when}', 'E', write_args(), setup=date_setup(), env=dict(leap_zone(zone)), inject={'now': when}))
    for tz in ('UTC', 'Asia/Tokyo', 'America/St_Johns', None):
        cases.append(Case(f'E-date-window-{tz}', 'E', write_args(), setup=lambda w: standard(w), env={'TZ': tz}, check='date'))
    cases += import_cases() + rule_cases()
    return cases


# ---------------------------------------------------------------- E の時刻帯の読み込み(`import time`)と規則

def tzif_raw(version, transitions, types, chars=b'', leaps=(), footer=b''):
    """型(時差, 夏時間か, 略称の位置)と略称の並びを自由に置く TZif。"""
    import struct

    def block(width):
        out = b'TZif' + bytes([version]) + b'\0' * 15
        out += struct.pack('>6i', 0, 0, len(leaps), len(transitions), len(types), len(chars))
        for t, _ in transitions:
            out += struct.pack('>i' if width == 4 else '>q', t)
        for _, ty in transitions:
            out += bytes([ty])
        for offset, dst, idx in types:
            out += struct.pack('>iBB', offset, dst, idx)
        out += chars
        for t, c in leaps:
            out += struct.pack('>i' if width == 4 else '>q', t) + struct.pack('>i', c)
        return out

    data = block(4)
    if version:
        data += block(8) + b'\n' + footer + b'\n'
    return data


V2 = ord('2')
# 2000〜2037 年の 4 月 1 日(型 0)と 10 月 1 日(型 1)の遷移(版 1 の 4 バイトの時刻に収まる)。
SEASONS = [(__import__('calendar').timegm((year, month, 1, 0, 0, 0, 0, 0, 0)), kind)
           for year in range(2000, 2038) for month, kind in ((4, 0), (10, 1))]
# 旧版の `import time`(`init_timezone`)が決まった形で止まる本文と、その対照(通る本文)。全バイトで比べる。
IMPORT_FILES = {
    'off-p172801': tzif_raw(0, [], [(172801, 0, 0)], b'ONE\0'),
    'off-m172801': tzif_raw(V2, [], [(-172801, 0, 0)], b'ONE\0', footer=b'<ONE>0'),
    'off-max': tzif_raw(V2, [], [(2 ** 31 - 1, 0, 0)], b'ONE\0', footer=b'<ONE>0'),
    'off-min': tzif_raw(0, [], [(-2 ** 31, 0, 0)], b'ONE\0'),
    'name-bad': tzif_raw(V2, [], [(3600, 0, 0)], b'\xff\xfeX\0', footer=b'X-1'),
    'name-cut': tzif_raw(V2, [], [(3600, 0, 0)], 'ABCDEFGHé\0'.encode(), footer=b'X-1'),
    'name-spill': tzif_raw(V2, [], [(3600, 0, 0)], b'AB', footer=b'\xffQ0'),
    # 1 月と 7 月で型が替わる(毎年 4 月 1 日に 7 月の型、10 月 1 日に 1 月の型)。どちらの略称も UTF-8 でない。読む順は、
    # 南半球(1 月の時差が大きい)なら 7 月の略称(0xfb)から、北半球なら 1 月の略称(0xfa)から。
    'name-south': tzif_raw(0, SEASONS, [(3600, 0, 0), (7200, 1, 2)], b'\xfb\0\xfa\0'),
    'name-north': tzif_raw(0, SEASONS, [(7200, 0, 0), (3600, 1, 2)], b'\xfb\0\xfa\0'),
}
IMPORT_PASSING = {
    'off-p172800': tzif_raw(0, [], [(172800, 0, 0)], b'ONE\0'),
    'off-m172800': tzif_raw(0, [], [(-172800, 0, 0)], b'ONE\0'),
    'name-long': tzif_raw(V2, [], [(3600, 0, 0)], 'ABCDEFGHIé\0'.encode(), footer=b'X-1'),
    'name-utf8': tzif_raw(V2, [], [(3600, 0, 0)], '日本\0'.encode(), footer=b'X-1'),
}
# 型が 0 個の本文(比較の前提の外の ①。Linux だけ)と、型 0 個でも glibc が読まない本文(通常どおり比べる)。
NO_TYPE_FILES = {
    'zero-v1': tzif_raw(0, [], []),
    'zero-v1-chars': tzif_raw(0, [], [], b'AAA\0'),
    'zero-v2-jst': tzif_raw(V2, [], [], footer=b'JST-9'),
    'zero-v2-empty': tzif_raw(V2, [], [], footer=b''),
    'zero-v2-dst': tzif_raw(V2, [], [], footer=b'EST5EDT,M3.2.0,M11.1.0'),
    'zero-v2-leap': tzif_raw(V2, [], [], leaps=[(1000, 1)], footer=b'UTC0'),
}
UNUSED_NO_TYPE = {
    'zero-v2-trans': tzif_raw(V2, [(0, 0)], [], footer=b'JST-9'),
    'posixrules': tzif_raw(V2, [], [], footer=b'JST-9'),
}
IMPORT_COMMANDS = (('identity', ['identity', '--host', lambda w: w.i('claude')]), ('help', ['-h']), ('write', write_args()))


def import_setup(work):
    standard(work)
    for folder, files in (('tz', IMPORT_FILES), ('tz', IMPORT_PASSING), ('tz', NO_TYPE_FILES), ('zi0', UNUSED_NO_TYPE)):
        for name, data in files.items():
            write(work.inputs / folder / name, data)


def import_cases():
    """`import time` で止まる本文は、旧版を包まずに起動して全バイトで比べる(包むと呼出履歴が包みの行になる)。
    `TZ` は絶対パス(Mac の libc は `TZDIR` を読まない)。"""
    cases = []
    for name in IMPORT_FILES:
        for label, args in IMPORT_COMMANDS:
            cases.append(Case(f'E-import-{name}-{label}', 'E', args, setup=import_setup, env={'TZ': lambda w, n=name: w.i('tz/' + n)},
                              check='import'))
    for name in IMPORT_PASSING:
        cases.append(Case(f'E-import-{name}-identity', 'E', IMPORT_COMMANDS[0][1], setup=import_setup,
                          env={'TZ': lambda w, n=name: w.i('tz/' + n)}, check='import'))
        cases.append(Case(f'E-import-{name}-write', 'E', write_args(), setup=import_setup, env={'TZ': lambda w, n=name: w.i('tz/' + n)},
                          inject={'now': TIMES[0]}))
    for when in (TIMES[0], 1782864000):
        cases.append(Case(f'E-import-zero-v2-trans-{when}', 'E', write_args(), setup=import_setup,
                          env={'TZ': 'zero-v2-trans', 'TZDIR': lambda w: w.i('zi0')}, inject={'now': when}))
        cases.append(Case(f'E-import-zero-posixrules-{when}', 'E', write_args(), setup=import_setup,
                          env={'TZ': 'EST5EDT', 'TZDIR': lambda w: w.i('zi0')}, inject={'now': when}))
    return cases


# 2026-07-01・2026-11-27・2026-01-01・2024-07-01・2024-02-29(どれも 00:00:00Z)。
RULE_TIMES = (1782864000, 1795737600, 1767225600, 1719792000, 1709164800)
LEAP_TIMES = (1719792000, 1709164800)
# 月 0・13 と、週・曜日が範囲の外の規則(旧版と通常どおり比べる)。glibc が読む `__mon_yday` の位置が、2 行の表の中か、
# 表の直前(月 0 の平年)に収まる組だけ。`M13.n`(n が 2 以上)のうるう年は表を越えるので、平年だけにする。
RULES_COMPARED = ('EST5EDT,M0.1.0,M11.1.0', 'EST5EDT,M0.5.0,M11.1.0', 'EST5EDT,M13.1.0,M11.1.0', 'EST5EDT,M3.2.0,M13.1.0',
                  'EST5EDT,M3.2.0,M0.1.0', 'EST5EDT,M13.1.0,M13.1.0', 'EST5EDT,M3.6.0,M11.1.0', 'EST5EDT,M3.1.7,M11.1.0',
                  'EST5EDT,M3.2.0,M11.6.0')
RULES_COMPARED_NON_LEAP = ('EST5EDT,M13.2.0,M11.1.0',)


def rule_cases():
    cases = []
    for rule in RULES_COMPARED + RULES_COMPARED_NON_LEAP:
        for when in RULE_TIMES:
            if rule in RULES_COMPARED_NON_LEAP and when in LEAP_TIMES:
                continue
            cases.append(Case(f'E-rule-{rule}-{when}', 'E', write_args(), setup=lambda w: standard(w), env={'TZ': rule}, inject={'now': when}))
    return cases


def standard_odd(work):
    odd = ODD_DIR
    write(work.inputs / odd / 'claude', b'#!', 0o755)
    write(work.inputs / 'version', b'v\n')
    write(work.inputs / 'help', b'h\n')
    write(work.inputs / 'held.json', held_of(work.i(odd + '/claude')))


def dir_at_proof(work):
    path = proof_path(work)
    path.unlink()
    path.mkdir()


def replace_arg(args, flag, joined, value=None):
    """旗とその値を、`--x=y` の 1 つ(`joined`)か、別の値(`value`)に替える。"""
    at = args.index(flag)
    if joined is None:
        return args[:at + 1] + [value] + args[at + 2:]
    return args[:at] + [joined] + args[at + 2:]


# ---------------------------------------------------------------- F 共通

def long_store_case(name, length, launch, linux_only=None):
    """証明のパスの 1 行(本文と改行)が length バイトになる proof-get。"""
    def setup(work):
        standard(work)
        target = length - (1 + 64 + 5 + 1)
        rel = 's'
        left = target - len(work.s(rel))
        while left > 201:
            rel += '/' + 'd' * 200
            left -= 201
        if left >= 2:
            rel += '/' + 'd' * (left - 1)
        elif left == 1:
            rel += 'x'
        if len(work.s(rel)) != target:
            raise RuntimeError('置き場の長さを作れない')
        old_run(pw_args(work.t(rel), held(work), work.i('version'), work.i('help')))
        write(work.inputs / 'store.txt', rel)
    return Case(name, 'F', ['proof-get', '--store', lambda w: w.s(Path(w.i('store.txt')).read_text()), '--identity', held, '--shape', SHAPE],
                setup=setup, launch=launch, linux_only=linux_only)


SIGINT_SITES = [
    ('parse', 'before', 1, ['identity', '--host', lambda w: w.i('claude')]),
    ('parse', 'after', 1, ['identity', '--host', lambda w: w.i('claude')]),
    ('usage', 'before', 1, ['identity']),
    ('help', 'before', 1, ['identity', '-h']),
    ('print', 'before', 1, ['identity', '--host', lambda w: w.i('claude')]),
    ('print', 'after', 1, ['identity', '--host', lambda w: w.i('claude')]),
    ('print', 'before', 1, ['identity', '--host', 'rel']),
    ('open', 'before', 1, ['identity', '--host', lambda w: w.i('claude')]),
    ('open', 'after', 2, ['identity', '--host', lambda w: w.i('claude')]),
    ('stat', 'before', 1, ['identity', '--host', lambda w: w.i('claude')]),
    ('stat', 'after', 1, ['identity', '--host', lambda w: w.i('claude')]),
    ('fstat', 'after', 1, ['identity', '--host', lambda w: w.i('claude')]),
    ('read', 'before', 1, ['identity', '--host', lambda w: w.i('claude')]),
    ('read', 'after', 1, ['identity', '--host', lambda w: w.i('claude')]),
    ('read', 'after', 2, ['identity', '--host', lambda w: w.i('claude')]),
    ('lstat', 'before', 1, ['identity', '--host', lambda w: w.i('claude')]),
    ('lstat', 'after', 2, ['identity', '--host', lambda w: w.i('claude')]),
    ('readlink', 'after', 1, ['identity', '--host', lambda w: w.i('link')]),
    ('mkdir', 'before', 1, 'write'),
    ('mkdir', 'after', 1, 'write'),
    ('write', 'before', 1, 'write'),
    ('write', 'after', 1, 'write'),
    ('fsync', 'after', 1, 'write'),
    ('rename', 'before', 1, 'write'),
    ('rename', 'after', 1, 'write'),
    ('fsync', 'after', 2, 'write'),
    ('print', 'before', 1, 'write'),
    ('print', 'after', 1, 'write'),
    ('read', 'after', 1, 'judge'),
    ('lstat', 'after', 1, 'judge-exists'),
    ('getcwd', 'after', 1, 'relative'),
]


def cases_f():
    cases = []
    full = 'Mac に /dev/full が無い'
    for length in (300, 4095, 4096, 4097, 8191, 8192, 8193, 10000):
        cases.append(long_store_case(f'F-stdout-pipe-{length}', length, {'stdout': 'pipe-closed'}))
        cases.append(long_store_case(f'F-stdout-full-{length}', length, {'stdout': 'full'}, linux_only=full))
    cases.append(Case('F-stdout-full-help', 'F', ['-h'], launch={'stdout': 'full'}, linux_only=full))
    cases.append(Case('F-stdout-pipe-help', 'F', ['-h'], launch={'stdout': 'pipe-closed'}))
    eagain = 'Mac のパイプは書き込みに合わせて大きさが増えうるので、空きを 0 に決められない(未確認。Linux だけにした)'
    cases.append(Case('F-stdout-eagain-identity', 'F', ['identity', '--host', lambda w: w.i('claude')], setup=lambda w: write(w.inputs / 'claude', b'#!', 0o755),
                      launch={'stdout': 'nonblock-full'}, linux_only=eagain))
    cases.append(Case('F-stdout-eagain-help', 'F', ['-h'], launch={'stdout': 'nonblock-full'}, linux_only=eagain))
    cases.append(long_store_case('F-stdout-eagain-9000', 9000, {'stdout': 'nonblock-full'}, linux_only=eagain))
    for mode, mark in (('pipe-closed', None), ('full', full)):
        for label, args, setup in (
                ('usage', ['identity'], None),
                ('stop', ['identity', '--host', 'rel'], None),
                ('missing', get_args(), lambda w: standard(w)),
                ('boundary', ['grants', '--state', '/s', '--expect-sha256', '0' * 64, '--user-settings', '/u'], None),
                ('help', ['-h'], None)):
            cases.append(Case(f'F-stderr-{mode}-{label}', 'F', args, setup=setup, launch={'stderr': mode}, linux_only=mark))
    for fd, key in ((0, 'stdin'), (1, 'stdout'), (2, 'stderr')):
        cases.append(Case(f'F-startup-dir-{key}', 'F', ['-h'], launch={key: 'dir'}, check='thread'))
        cases.append(Case(f'F-startup-dir-{key}-identity', 'F', ['identity', '--host', '/x'], launch={key: 'dir'}, check='thread'))
    # 環境変数(`-I` の旧版は読まない。Rust も読まない)。
    for index, extra in enumerate(({'PYTHONUNBUFFERED': '1'}, {'PYTHONINTMAXSTRDIGITS': '0'}, {'PYTHONINTMAXSTRDIGITS': 'bad'}, {'PYTHONHASHSEED': 'bad'},
                                   {'PYTHONIOENCODING': 'latin-1'}, {'PYTHONUTF8': '0'}, {'PYTHONWARNINGS': 'error'}, {'PYTHONDEVMODE': '1'},
                                   {'LC_ALL': None, 'LANG': 'C', 'PYTHONCOERCECLOCALE': 'warn'}, {'LC_ALL': None, 'LANG': 'C', 'PYTHONCOERCECLOCALE': '0'})):
        cases.append(Case(f'F-python-env-{index}-resolver', 'F', write_args(resolver='9' * 4301), setup=lambda w: standard(w), env=extra))
        cases.append(Case(f'F-python-env-{index}-surrogate', 'F', ['proof-get', '--store', lambda w: w.s(SURROGATE_STORE), '--identity', held, '--shape', SHAPE],
                          setup=lambda w: (standard(w), old_run(pw_args(w.t(SURROGATE_STORE), held(w), w.i('version'), w.i('help'))))
                          , env=extra))
    # SIGINT(差し込みの地点)。
    for site, phase, n, args in SIGINT_SITES:
        cases.append(sigint_case(site, phase, n, args))
    cases.append(Case('F-sigint-ignored-parse', 'F', ['identity', '--host', lambda w: w.i('claude')], setup=lambda w: write(w.inputs / 'claude', b'#!', 0o755),
                      inject={'at': [{'site': 'parse', 'phase': 'before', 'n': 1, 'action': 'sigint'}]}, launch={'sigint': 'ignore'}))
    cases.append(Case('F-sigint-ignored-read', 'F', ['identity', '--host', lambda w: w.i('claude')], setup=lambda w: write(w.inputs / 'claude', b'#!', 0o755),
                      inject={'at': [{'site': 'read', 'phase': 'after', 'n': 1, 'action': 'sigint'}]}, launch={'sigint': 'ignore'}))
    # SIGTERM(最後の印字の後。溜める所に入る長さと入らない長さ)。
    for length in (4095, 4096, 4097, 8191, 8192, 8193):
        case = long_store_case(f'F-sigterm-after-print-{length}', length, None)
        case.inject = {'at': [{'site': 'print', 'phase': 'after', 'n': 1, 'action': 'sigterm'}]}
        cases.append(case)
    cases.append(Case('F-sigterm-before-write', 'F', write_args(), setup=lambda w: standard(w, proof=True),
                      inject={'at': [{'site': 'write', 'phase': 'before', 'n': 1, 'action': 'sigterm'}], 'now': TIMES[0]}, launch={}))
    cases.append(Case('F-sigterm-after-rename', 'F', write_args(), setup=lambda w: standard(w),
                      inject={'at': [{'site': 'rename', 'phase': 'after', 'n': 1, 'action': 'sigterm'}], 'now': TIMES[0]}))
    return cases


def sigint_case(site, phase, n, args):
    def setup(work):
        write(work.inputs / 'claude', b'#!' + b'z' * (2 << 20), 0o755)
        os.symlink(work.i('claude'), work.i('link'))
        if args in ('write', 'judge', 'judge-exists', 'relative'):
            standard(work)
        if args in ('judge', 'judge-exists'):
            write(work.inputs / 'out', denial(work))
            write(work.inputs / 'log', log_line(work))
            Path(work.t('outside')).mkdir()
            if args == 'judge-exists':
                write(work.template / 'outside/target', b'x')
    if args == 'write':
        argv = write_args()
        inject = {'now': TIMES[0]}
    elif args in ('judge', 'judge-exists'):
        argv = ['probe-judge', '--out', lambda w: w.i('out'), '--permlog', lambda w: w.i('log'), '--target', lambda w: w.s('outside/target')]
        inject = {}
    elif args == 'relative':
        argv = ['same', '--host', 'claude', '--identity', lambda w: json.dumps(dict(json.loads(held_of(w.i('claude'))), realpath='claude'), sort_keys=True)]
        inject = {}
    else:
        argv = args
        inject = {}
    inject['at'] = [{'site': site, 'phase': phase, 'n': n, 'action': 'sigint'}]
    label = args if isinstance(args, str) else ('-'.join(a for a in args if isinstance(a, str)))
    return Case(f'F-sigint-{site}-{phase}-{n}-{label}'[:90], 'F', argv, setup=setup, inject=inject, check='signal',
                cwd='inputs' if args == 'relative' else 'work', launch={} if args == 'write' else None)


# ---------------------------------------------------------------- 一覧

def all_cases():
    cases = cases_a() + cases_b() + cases_c() + cases_d() + cases_e() + cases_f()
    names = [case.name for case in cases]
    if len(set(names)) != len(names):
        dup = sorted({n for n in names if names.count(n) > 1})
        raise ValueError('場面の名前が重複している: ' + ', '.join(dup[:5]))
    for case in cases:
        if case.linux_only is not None and not case.linux_only:
            raise ValueError('Linux だけの場面に理由が無い: ' + case.name)
    return cases




# ---------------------------------------------------------------- 起動の途中の SIGINT(Linux だけ)

SIGINT_DELAYS = (0, 2, 5, 10, 20, 50)
SIGINT_RUNS = 3
STARTUP_REASON = '起動の補助の送り手が時刻で SIGINT を送る(08:55 の決定。設計で Linux だけ)'
BASELINE_MINIMUM = 0.5


def classify_startup(result):
    """組: 終わり方・標準出力の有無・標準エラーの最初と最後の行。"""
    lines = result.stderr.rstrip(b'\n').split(b'\n') if result.stderr else []
    return (result.returncode, bool(result.stdout), lines[0][:60].decode('utf-8', 'replace') if lines else '',
            lines[-1][:60].decode('utf-8', 'replace') if lines else '')


STARTUP_CASE = Case('F-startup-sigint', 'F', ['identity', '--host', lambda w: w.i('big')], launch={})


def startup_work(base):
    root = Path(base) / 'F-startup-sigint'
    remove(root)
    work = Work(root)
    sparse(work.i('big'), GIB2)
    return work


def startup_run(side, work, fixture, delay, *, keep_write_end=False, absent_timeout=5):
    """送り手つきの 1 回。戻りは(結果, 送り手の結果, 送り手を含むグループが消えたか)。"""
    case = dataclasses.replace(STARTUP_CASE, launch={'sender': {'delay_ms': delay, 'keep_write_end': keep_write_end}})
    outcome = run_side(side, case, work, fixture)
    gone = support_proc.wait_absent(outcome.pid, timeout=absent_timeout, send=os.killpg)
    sent = outcome.extra['sender_result']
    return outcome, (sent.read_text() if sent.exists() else 'none'), gone


def check_startup_outcome(side, delay, outcome, sent, gone, before, work):
    """1 回の結果の確かめ。旧版は組の記録とファイルの木だけ、Rust は (a)(b)・標準出力が空・ファイルの木。"""
    if not gone:
        raise Mismatch(f'起動の途中の SIGINT: 送り手を含むグループが消えない({side}。孤児を回収する init が無い環境か)')
    if sent != 'sent':
        raise Mismatch(f'起動の途中の SIGINT: 送り手が送れなかった({side}・{sent})')
    if tree(work.inputs) != before or outcome.tree != tree(work.template):
        raise Mismatch(f'起動の途中の SIGINT: ファイルの木が変わった({side})')
    result = outcome.result
    if result.returncode == 0 and result.stderr == b'':
        raise Mismatch(f'起動の途中の SIGINT: 信号が届く前に正常に終わった({side}・{delay} ミリ秒)')
    if side == 'rust':
        a = result.returncode == -2 and result.stderr == b''
        b = result.returncode == -2 and result.stderr.rstrip(b'\n').split(b'\n')[-1] == b'KeyboardInterrupt'
        if not (a or b) or result.stdout:
            raise Mismatch(f'起動の途中の SIGINT: Rust が (a)(b) の組でない: {classify_startup(result)}')
    return classify_startup(result)


def startup_sigint(base, fixture, *, runs=SIGINT_RUNS, delays=SIGINT_DELAYS):
    """起動の途中の SIGINT。系列(送る時刻)ごとに、信号を送らない基準の回の所要時間を測り、送り手つきの回を流す。"""
    work = startup_work(base)
    before = tree(work.inputs)
    record = {'old': {}, 'rust': {}, 'baseline': {}, 'runs': 0}
    for delay in delays:
        for side in ('old', 'rust'):
            measured = run_side(side, STARTUP_CASE, work, fixture)
            seconds = measured.end - measured.start
            record['baseline'][(delay, side)] = seconds
            if measured.result.returncode != 0:
                raise Mismatch(f'起動の途中の SIGINT: 基準の回が失敗した({side})')
            if seconds < BASELINE_MINIMUM:
                raise Mismatch(f'起動の途中の SIGINT: 基準の回の所要時間 {seconds:.3f} 秒が {BASELINE_MINIMUM} 秒を下回った({side}・{MACHINE})')
        for _ in range(runs):
            for side in ('old', 'rust'):
                outcome, sent, gone = startup_run(side, work, fixture, delay)
                group = check_startup_outcome(side, delay, outcome, sent, gone, before, work)
                record[side][(delay, group)] = record[side].get((delay, group), 0) + 1
                record['runs'] += 1
    remove(work.root)
    return record


# ---------------------------------------------------------------- 相互の読み・境界の印・差を認めた場面

def cross_reading(base, fixture):
    """Rust の identity を旧版の same・proof-get に、旧版の証明を Rust の proof-match に渡す。その逆も。すべて終了 0。"""
    root = Path(base) / 'C-cross-reading'
    remove(root)
    work = Work(root)
    write(work.inputs / 'claude', b'\x7fELF cross', 0o755)
    write(work.inputs / 'version', b'1\n')
    write(work.inputs / 'help', b'h\n')
    env = {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C', 'TZ': 'UTC'}
    old = [PY, '-I', '-B', str(LEGACY)]
    rust = [str(fixture)]
    checks = 0

    def ok(argv):
        nonlocal checks
        result = run_command(argv, cwd=work.root, env=env, timeout=CASE_TIMEOUT)
        if result.timed_out or result.returncode != 0:
            raise Mismatch(f'相互の読み: {argv[:4]} が終了 {result.returncode}: {result.stderr[-300:]!r}')
        checks += 1
        return result.stdout.decode().strip()

    for writer, reader, tag in ((rust, old, 'r2o'), (old, rust, 'o2r')):
        held_value = ok(writer + ['identity', '--host', work.i('claude')])
        ok(reader + ['same', '--host', work.i('claude'), '--identity', held_value, '--hash'])
        ok(reader + ['same', '--host', work.i('claude'), '--identity', held_value])
        store = work.i('store-' + tag)
        written = ok(writer + pw_args(store, held_value, work.i('version'), work.i('help'), names=('b', 'a'),
                                      init='{"init_schema": 1, "public_names": ["a", "b"]}'))
        if ok(reader + ['proof-get', '--store', store, '--identity', held_value, '--shape', SHAPE]) != written:
            raise Mismatch('相互の読み: 証明のパスが違う')
        ok(reader + ['proof-match', '--store', store, '--identity', held_value, '--shape', SHAPE, '--version-file', work.i('version'),
                     '--help-file', work.i('help'), '--component-sha256', HEX, '--policy-sha256', HEX])
    remove(root)
    return checks


BOUNDARY = [
    ('grants', ['grants', '--state', '/s', '--expect-sha256', '0' * 64, '--user-settings', '/u']),
    ('component-policy', ['component-policy', '--state', '/s', '--expect-sha256', '0' * 64]),
    ('init-sanitize', ['init-sanitize', '--state', '/s', '--expect-sha256', '0' * 64]),
]


def boundary_checks(base, fixture):
    """完了条件 5: 3 コマンドは、引数の解析が通った後に境界の印と終了 99(旧版に無い終了コード)。"""
    for name, args in BOUNDARY:
        result = run_command([str(fixture)] + args, cwd=base, env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'}, timeout=CASE_TIMEOUT)
        expected = f'ERROR [r4h-1-boundary] {name} の本体は R4H-2・R4H-3 で移す\n'.encode()
        if result.timed_out or (result.returncode, result.stdout, result.stderr) != (99, b'', expected):
            raise Mismatch(f'境界の印が違う({name}): {result!r:.300}')
    return len(BOUNDARY)


def locale_installed(name):
    result = run_command([PY, '-I', '-c', 'import locale, sys; locale.setlocale(locale.LC_CTYPE, sys.argv[1])', name],
                         cwd='/', env={'PATH': '/usr/bin:/bin'}, timeout=CASE_TIMEOUT)
    return result.returncode == 0 and not result.timed_out


def surrogate_position(line):
    return line.index('\udcff')


def approved_cases():
    """差を認めた場面。旧版は固定の個別期待と、Rust は「Rust の期待の作り方」の旧版の結果と照らす。"""
    cases = []

    def get_case(name, launch=None, env=None):
        def setup(work):
            standard(work)
            old_run(pw_args(work.t(SURROGATE_STORE), held(work), work.i('version'), work.i('help')))
        return Case(name, 'F', ['proof-get', '--store', lambda w: w.s(SURROGATE_STORE), '--identity', held, '--shape', SHAPE],
                    setup=setup, launch=launch, env=env)

    def write_case(name, env=None):
        return Case(name, 'F', write_args(store=SURROGATE_STORE), setup=lambda w: standard(w), env=env, inject={'now': TIMES[0]})

    cases.append(('locale', get_case('F-approved-locale-get', env={'LC_ALL': 'en_US.UTF-8'}), None))
    cases.append(('locale', write_case('F-approved-locale-write', env={'LC_ALL': 'en_US.UTF-8'}), None))
    for fd, key in ((0, 'stdin'), (1, 'stdout'), (2, 'stderr')):
        for label, args, setup in (('help', ['-h'], None), ('usage', ['identity'], None), ('stop', ['identity', '--host', 'rel'], None),
                                   ('success', ['identity', '--host', lambda w: w.i('claude')], lambda w: write(w.inputs / 'claude', b'#!', 0o755))):
            cases.append(('closed', Case(f'F-approved-closed-{key}-{label}', 'F', args, setup=setup, launch={key: 'close'}), (fd, label)))
    return cases


def closed_expectation(normal, fd, label):
    """起動時に閉じた fd の旧版の固定の個別期待。閉じない旧版の結果(`normal`)からの、決まった付け替え。"""
    code, out, err = normal.returncode, normal.stdout, normal.stderr
    if fd == 1:
        if label == 'help':
            return (0, b'', out)  # 標準出力が閉じていると help が標準エラーに出る
        return (code, b'', err)  # 標準出力への印字は捨てられる
    if fd == 2:
        if label == 'usage':
            usage = err[:err.index(b'host-check.py identity: error:')]
            return (1, usage, b'')  # usage を標準出力へ書き、誤りの文の書込みの AttributeError で終了 1
        if label == 'stop':
            return (code, err, b'')  # 失敗の文が標準出力に出る
        return (code, out, b'')
    return (code, out, err)


def approved_locale(case, work, fixture, run=None):
    """地域設定の場面(11-11 22:24 の決定): 旧版は場面の地域設定(`en_US.UTF-8`)で固定の個別期待と照らす。Rust の期待は、
    同じ入力を `LC_ALL=C.UTF-8` で流した旧版の結果(設計の「差を認めた場面の、Rust の期待の作り方」)。Rust は場面の地域設定の
    まま流す(`en_US.UTF-8` の下でも同じ出力になることを確かめる)。`run` は自己検査が差し替える。"""
    run = run or run_side
    old = run('old', case, work, fixture)
    reference_case = dataclasses.replace(case, env={'LC_ALL': 'C.UTF-8'})
    reference = run('old', reference_case, work, fixture)
    new = run('rust', case, work, fixture)
    line = (reference.result.stdout.decode('utf-8', 'surrogateescape')).rstrip('\n')
    if '\udcff' not in line:
        raise Mismatch(f'{case.name}: C.UTF-8 の旧版の出力にサロゲートが無い(場面の作りの誤り)')
    expected = (20, b'', ("ERROR [host-check] 検査を完了できない(UnicodeEncodeError: 'utf-8' codec can't encode character "
                          "'\\udcff' in position %d: surrogates not allowed)\n" % surrogate_position(line)).encode())
    if (old.result.returncode, old.result.stdout, old.result.stderr) != expected:
        raise Mismatch(f'{case.name}: 旧版が固定の個別期待と違う: {old.result!r:.300}')
    if reference.result.returncode != 0:
        raise Mismatch(f'{case.name}: C.UTF-8 の地域設定の旧版が成功しない')
    if case.name.endswith('write') and masked_tree(old) != masked_tree(reference):
        raise Mismatch(f'{case.name}: 旧版が証明を書いた後に止まっていない')
    compare_full(case, reference, new)


def run_approved(base, fixture):
    if not locale_installed('en_US.UTF-8'):
        raise Mismatch('地域設定 en_US.UTF-8 が入っていない(skip にしない。入っていないと旧版が C の地域設定に落ち、差の経路を通らない)')
    count = 0
    not_run = []
    for kind, case, extra in approved_cases():
        root = Path(base) / case.name
        remove(root)
        work = Work(root)
        try:
            check_name(case, work)
        except NotRun as item:
            not_run.append(item)
            remove(root)
            continue
        if case.setup:
            case.setup(work)
        if kind == 'locale':
            approved_locale(case, work, fixture)
        else:
            fd, label = extra
            key = ('stdin', 'stdout', 'stderr')[fd]
            old = run_side('old', case, work, fixture)
            normal = run_side('old', dataclasses.replace(case, launch=None), work, fixture)
            reference = run_side('old', dataclasses.replace(case, launch={key: 'null'}), work, fixture)
            new = run_side('rust', case, work, fixture)
            expected = closed_expectation(normal.result, fd, label)
            if (old.result.returncode, old.result.stdout, old.result.stderr) != expected:
                raise Mismatch(f'{case.name}: 旧版が固定の個別期待と違う: {old.result!r:.300} / 期待 {expected!r:.300}')
            if (new.result.returncode, new.result.stdout, new.result.stderr) != \
                    (reference.result.returncode, reference.result.stdout, reference.result.stderr):
                raise Mismatch(f'{case.name}: Rust が /dev/null にした旧版の結果と違う')
        remove(root)
        count += 1
    return count, not_run


# ---------------------------------------------------------------- 比較の前提の外(2026-11-27 21:10 の決定。Linux だけ)

OUTSIDE_REASON = ('2026-11-27 21:10 の管理担当の決定(R4H に限る)は glibc の未定義の読み取りに当たる入力。Mac は旧版も Rust も'
                  '同じ libc を呼ぶので当たらない')
# --require-userns(Linux の CI): `/etc/localtime` を差し替える名前空間を作れなければ、未実施ではなく失敗にする。
REQUIRE_USERNS = False
# ② 月の番号が 2 行の表を越える規則の、Rust の固定の期待(表の外を 0 と読む)。基準の 24.04 の旧版は、どれも -0500
# (libc の中の関係ないデータを読み、値は libc の作り方で変わる)。
OUT_OF_TABLE = (
    ('EST5EDT,M14.5.6,M11.1.0', 1719792000, '2024-06-30T20:00:00-0400'),
    ('EST5EDT,M14.5.6,M11.1.0', 1709164800, '2024-02-28T20:00:00-0400'),
    ('EST5EDT,M99.1.0,M11.1.0', 1782864000, '2026-06-30T20:00:00-0400'),
    ('EST5EDT,M99.1.0,M11.1.0', 1719792000, '2024-06-30T20:00:00-0400'),
    ('EST5EDT,M99.1.0,M11.1.0', 1795737600, '2026-11-26T20:00:00-0400'),
    ('EST5EDT,M99.1.0,M11.1.0', 1709164800, '2024-02-28T20:00:00-0400'),
    ('EST5EDT,M65535.1.0,M11.1.0', 1719792000, '2024-06-30T20:00:00-0400'),
    ('EST5EDT,M65535.1.0,M11.1.0', 1709164800, '2024-02-28T20:00:00-0400'),
)
NO_TYPE_ACCESS = ('tzdir', 'abs', 'colon')


def localtime_prefix(path):
    """利用者とマウントの名前空間で、`/etc/localtime` に `path` を重ねてから起動する argv の頭。"""
    unshare = shutil.which('unshare', path='/usr/bin:/bin')
    if unshare is None:
        return None
    return [unshare, '-rm', 'sh', '-c', 'mount --bind "$0" /etc/localtime && exec "$@"', path]


def userns_problem(base):
    """`/etc/localtime` を重ねられるか。重ねられなければ理由を返す。"""
    probe = Path(base) / 'userns-probe'
    write(probe, tzif_raw(0, [], [(0, 0, 0)], b'UTC\0'))
    prefix = localtime_prefix(str(probe))
    if prefix is None:
        return 'unshare が無い'
    if not os.path.lexists('/etc/localtime'):
        return '/etc/localtime が無い(重ねる先が無い)'
    done = run_command(prefix + ['/bin/sh', '-c', 'cmp -s "$0" /etc/localtime', str(probe)], cwd=base, env={'PATH': '/usr/bin:/bin'},
                       timeout=CASE_TIMEOUT)
    if done.timed_out or done.returncode != 0:
        return '名前空間で /etc/localtime を重ねられない: ' + done.stderr.decode('utf-8', 'replace').strip()[-200:]
    return None


def no_type_cases(with_localtime):
    """① 型が 0 個の TZif を `TZ`・`TZDIR`・`/etc/localtime` で読ませる場面(どちらもコアを残さない)。"""
    cases = []
    for name in NO_TYPE_FILES:
        accesses = [('tzdir', {'TZ': name, 'TZDIR': lambda w: w.i('tz')}, None),
                    ('abs', {'TZ': lambda w, n=name: w.i('tz/' + n)}, None),
                    ('colon', {'TZ': lambda w, n=name: ':' + w.i('tz/' + n)}, None)]
        if with_localtime:
            accesses.append(('localtime', {'TZ': None}, lambda w, n=name: localtime_prefix(w.i('tz/' + n))))
        for access, env, prefix in accesses:
            for label, args in IMPORT_COMMANDS:
                cases.append(Case(f'X-no-types-{name}-{access}-{label}', 'X', args, setup=import_setup, env=env, launch={'core': 0},
                                  prefix=prefix))
    return cases


def ending(result):
    """旧版の終わり方の組(信号の名前か終了コード。終了 1 は、文が Rust の固定の期待と同じかも分ける)。"""
    code = result.returncode
    if code < 0:
        try:
            return __import__('signal').Signals(-code).name
        except ValueError:
            return f'信号 {-code}'
    if code == 1:
        return '終了 1(4 行が Rust と同じ)' if fixed_frame_or_none(result.stderr) == IMPORT_FAILURE else '終了 1(文が違う)'
    return f'終了 {code}'


def fixed_frame_or_none(stderr):
    try:
        return fixed_frame(stderr)
    except Mismatch:
        return None


def check_no_types(old, new, pristine):
    """① 旧版は失敗で止まり(終了 0 でない・標準出力なし)、ファイルを作らない。Rust は固定の期待と同じ。"""
    if old.result.returncode == 0 or old.result.stdout or old.tree != pristine:
        raise Mismatch(f'旧版が「失敗で止まり、ファイルを作らない」でない: {old.result!r:.300}')
    got = (new.result.returncode, new.result.stdout, new.result.stderr)
    if got != (1, b'', IMPORT_FAILURE) or new.tree != pristine:
        raise Mismatch(f'Rust が固定の期待(終了 1・4 行の標準エラー・出力なし・ファイルなし)と違う: {got!r:.300}')
    return ending(old.result)


def proof_dates(side):
    dates = []
    for name, (kind, _, body) in side.tree.items():
        if kind == 'file' and isinstance(body, bytes) and name.endswith(b'.json'):
            dates += [match.group(0) for match in DATE_FIELD.finditer(body)]
    return dates


def check_out_of_table(new, expected):
    """② Rust の証明の日時が固定の期待と同じ(旧版とは比べない)。"""
    want = [b'"date": "' + expected.encode() + b'"']
    if new.result.returncode != 0 or proof_dates(new) != want:
        raise Mismatch(f'Rust の日時が固定の期待 {expected} と違う: {new.result!r:.200} / {proof_dates(new)}')


def run_outside(base, fixture):
    """比較の前提の外の ①②。戻りは(① の件数, 旧版の終わり方の組と回数, ② の件数, 未実施の理由)。"""
    problem = userns_problem(base)
    if problem and REQUIRE_USERNS:
        raise Mismatch('--require-userns を指定したが、/etc/localtime を重ねられない: ' + problem)
    endings = {}
    count = 0
    for case in no_type_cases(problem is None):
        root = Path(base) / re.sub(r'[^A-Za-z0-9_.-]', '_', case.name)
        remove(root)
        work = Work(root)
        case.setup(work)
        pristine_dir = work.scratch / 'pristine'
        copy_tree(work.template, pristine_dir)
        pristine = tree(pristine_dir)
        old = run_side('old', case, work, fixture)
        new = run_side('rust', case, work, fixture)
        try:
            label = check_no_types(old, new, pristine)
        except Mismatch as error:
            raise Mismatch(f'{case.name}: {error}') from None
        if any(entry.name.startswith('core') for entry in os.scandir(root)):
            raise Mismatch(f'{case.name}: 旧版がコアを残した')
        endings[label] = endings.get(label, 0) + 1
        count += 1
        remove(root)
    months = 0
    for rule, when, expected in OUT_OF_TABLE:
        case = Case(f'X-month-{rule}-{when}', 'X', write_args(), setup=lambda w: standard(w), env={'TZ': rule}, inject={'now': when})
        root = Path(base) / re.sub(r'[^A-Za-z0-9_.-]', '_', case.name)
        remove(root)
        work = Work(root)
        case.setup(work)
        try:
            check_out_of_table(run_side('rust', case, work, fixture), expected)
        except Mismatch as error:
            raise Mismatch(f'{case.name}: {error}') from None
        months += 1
        remove(root)
    return count, endings, months, problem


EXPECTED_NO_TYPES = len(NO_TYPE_FILES) * len(IMPORT_COMMANDS) * (len(NO_TYPE_ACCESS) + 1)


# ---------------------------------------------------------------- 包みと素の起動

PARITY_CASES = ('B-elf', 'B-noexec', 'B-same-ok', 'B-same-in-place-rewrite', 'C-get-ok', 'C-get-missing', 'C-match-ok', 'C-match-help-diff',
                'D-ok', 'D-no-log', 'E-ok', 'E-reprove-hook-skipped')


def wrap_parity(case, base):
    """差し込みの無い包みと素の起動の旧版が、全バイト同じこと(各コマンドの成功 1 つと失敗 1 つ)。"""
    root = Path(base) / ('parity-' + re.sub(r'[^A-Za-z0-9_.-]', '_', case.name))
    remove(root)
    work = Work(root)
    if case.setup:
        case.setup(work)
    plain = run_side('old', case, work, None)
    wrapped = run_side('old', dataclasses.replace(case, wrap=True), work, None)
    compare_full(case, plain, wrapped)
    remove(root)


# ---------------------------------------------------------------- 旧テストの対応表

def existing_test_names():
    import ast
    names = []
    for node in ast.parse(EXISTING_TESTS.read_text(encoding='utf-8')).body:
        if isinstance(node, ast.ClassDef) and node.name in ('IdentityTests', 'ProofTests', 'ProbeJudgeTests'):
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name.startswith('test'):
                    names.append(f'{node.name}.{item.name}')
    return names


SPECIAL_NAMES = {'C-cross-reading', 'F-startup-sigint'}


def check_mapping(case_names):
    """旧テスト 14 件のすべてに比較の場面があり、指す場面が実在すること。"""
    mapping = json.loads(MAPPING_JSON.read_text(encoding='utf-8'))['tests']
    names = existing_test_names()
    if sorted(names) != sorted(mapping):
        raise ValueError(f'対応表が旧テストと合わない: 不足 {sorted(set(names) - set(mapping))} 余分 {sorted(set(mapping) - set(names))}')
    if len(names) != 14:
        raise ValueError(f'旧テストの数が 14 でない: {len(names)}')
    known = set(case_names) | SPECIAL_NAMES
    for test, cases in mapping.items():
        if not cases:
            raise ValueError(f'対応表 {test}: 場面が無い')
        for case in cases:
            if case not in known:
                raise ValueError(f'対応表 {test}: 場面 {case} が無い')
    return len(names)


# ---------------------------------------------------------------- 件数

GROUPS = ('A', 'B', 'C', 'D', 'E', 'F')
# 機種ごとの場面の数(通常の一致)。Linux だけの場面は Mac の経路で流さない。
EXPECTED_COUNTS = {
    'linux': {'A': 1063, 'B': 119, 'C': 173, 'D': 57, 'E': 244, 'F': 98},
    'mac': {'A': 1045, 'B': 117, 'C': 173, 'D': 57, 'E': 244, 'F': 81},
}
# Linux だけの印を付けた場面(Mac の経路では流さない。理由は各場面の `linux_only`)。37 件。
EXPECTED_LINUX_ONLY = tuple(sorted(
    [f'A-tty-{cols}-{columns}-{index}' for cols in (0, 50, 120) for columns in (None, '100') for index in range(3)]
    + ['B-2gib', 'B-deadline-real-time']
    + [f'F-stderr-full-{label}' for label in ('boundary', 'help', 'missing', 'stop', 'usage')]
    + ['F-stdout-eagain-9000', 'F-stdout-eagain-help', 'F-stdout-eagain-identity']
    + [f'F-stdout-full-{length}' for length in (300, 4095, 4096, 4097, 8191, 8192, 8193, 10000)] + ['F-stdout-full-help']))


def counts_of(cases, machine):
    counts = {group: 0 for group in GROUPS}
    for case in cases:
        if machine == 'mac' and case.linux_only:
            continue
        counts[case.group] += 1
    return counts


def counts_with_not_run(done, not_run, cases, machine):
    """組ごとの流した数・未実施の数・その和。固定の値(`EXPECTED_COUNTS`)と比べるのは和で、未実施は固定の一覧の場面だけ
    (`check_not_run`)。"""
    by_name = {case.name: case for case in cases}
    ran = counts_of(done, machine)
    skipped = counts_of([by_name[item.case] for item in not_run], machine)
    return ran, skipped, {group: ran[group] + skipped[group] for group in GROUPS}


def check_linux_only(cases):
    names = tuple(sorted(case.name for case in cases if case.linux_only))
    if names != EXPECTED_LINUX_ONLY:
        raise AssertionError(f'Linux だけの印の場面が固定した一覧と違う: 余分 {sorted(set(names) - set(EXPECTED_LINUX_ONLY))[:5]}'
                             f'・不足 {sorted(set(EXPECTED_LINUX_ONLY) - set(names))[:5]}')
    return len(names)


def check_counts(counts, machine):
    expected = EXPECTED_COUNTS[machine]
    if expected is None:
        raise AssertionError('件数の固定値が無い: ' + machine)
    if counts != expected:
        raise AssertionError(f'場面の組ごとの件数が固定した値と違う({machine}): 実際 {counts}・期待 {expected}')


# ---------------------------------------------------------------- 標準ライブラリの一覧

def collect_stdlib(cases, base, fixture, jobs):
    """一覧の値と、この機械で作れない入力の場面(未実施)を返す。未実施は捨てずに返す(`stdlib_not_run_exit` が止める)。"""
    collected = []
    not_run = []
    with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
        futures = [pool.submit(collect_one, case, base, fixture) for case in cases]
        for future in futures:
            try:
                collected.extend(future.result())
            except NotRun as item:
                not_run.append(item)
    stdlib_dir = sysconfig.get_paths()['stdlib']
    files, extensions, other = classify_modules(collected, stdlib_dir)
    return {
        'version': '3.10.11',
        'source': '本家 CPython 3.10.11 で比較の全場面を差し込みの包みで流し、読み込まれたモジュールの和から作った',
        'note': '作り直しは --write-stdlib、確かめは --check-stdlib。C の拡張は名前と、組み込みか共有ライブラリかだけを記録する',
        'files': {rel: hashlib.sha256((Path(stdlib_dir) / rel).read_bytes()).hexdigest() for rel in sorted(files)},
        'extensions': dict(sorted(extensions.items())),
        'outside': sorted(other),
    }, not_run


def collect_one(case, base, fixture):
    collected = []
    run_case(case, base, fixture, collect=collected)
    return collected


def stdlib_not_run_exit(not_run, simulated):
    """標準ライブラリの一覧を作る・確かめる道の止め。未実施の場面があるか、まねた回なら、一覧を書かず・照らさずに、
    未実施の行を出して 0 以外で終わる(まねた回は 2、それ以外は 1)。どちらでもなければ None(そのまま進む)。"""
    if not not_run and not simulated:
        return None
    for item in sorted(not_run, key=lambda item: item.case):
        print(item.line())
    if simulated:
        print(f'R4H-1: 模擬の確かめ: 標準ライブラリの一覧は作らない・確かめない({SIMULATE_EILSEQ}=1。未実施 {len(not_run)} 件)')
        return 2
    print(f'R4H-1: 未実施 {len(not_run)} 件があるので、標準ライブラリの一覧は作らない・確かめない(一覧は Linux で作る)')
    return 1


# ---------------------------------------------------------------- 実行

def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def run_self_checks(no_selftest):
    if no_selftest:
        print('R4H-1: 比較器自身の検査は省いた(--no-selftest)')
        return 0
    module = load_module(HERE / 'test_r4h.py', 'r4h_comparator_tests')
    module.subject = sys.modules[__name__]
    result = unittest.TextTestRunner(stream=sys.stderr, verbosity=1).run(unittest.defaultTestLoader.loadTestsFromModule(module))
    if not result.wasSuccessful() or result.testsRun == 0:
        raise AssertionError(f'比較器自身の検査が通らない(失敗 {len(result.failures)}・エラー {len(result.errors)}・件数 {result.testsRun})')
    if result.skipped:
        raise AssertionError('比較器自身の検査に skip がある')
    return result.testsRun


def run_all(cases, base, fixture, jobs, deadline):
    stdlib = stdlib_expectation()
    failures = []
    done = []
    not_run = []
    with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
        futures = {pool.submit(run_case, case, base, fixture, stdlib=stdlib): case for case in cases}
        for future in concurrent.futures.as_completed(futures):
            case = futures[future]
            try:
                future.result()
                done.append(case)
            except NotRun as item:
                not_run.append(item)
            except (Mismatch, AssertionError, OSError, ValueError, RuntimeError) as error:
                failures.append((case.name, str(error)))
            if time.monotonic() > deadline:
                raise AssertionError('1 回の比較の内側の上限(35 分)を超えた')
    return done, failures, not_run


def main(argv=None):
    global FIXTURE
    parser = argparse.ArgumentParser()
    parser.add_argument('--fixture', required=True)
    parser.add_argument('--no-selftest', action='store_true')
    parser.add_argument('--write-stdlib', action='store_true')
    parser.add_argument('--check-stdlib', action='store_true')
    parser.add_argument('--only')
    parser.add_argument('--jobs', type=int, default=min(8, os.cpu_count() or 1))
    parser.add_argument('--require-userns', action='store_true',
                        help='Linux で /etc/localtime を重ねる名前空間を作れなければ、未実施ではなく失敗にする(CI)')
    args = parser.parse_args(argv)
    global REQUIRE_USERNS
    REQUIRE_USERNS = args.require_userns
    simulated = simulating()
    if simulated:
        print(f'R4H-1: 模擬: {SIMULATE_EILSEQ}=1(Mac が UTF-8 でない名前を EILSEQ で拒んだことにする。不一致が無くても合格にしない)')
    FIXTURE = fixture_path(args.fixture)
    started = time.monotonic()
    deadline = started + INNER_TIMEOUT
    python_requirements(check_stdlib=not args.write_stdlib)
    legacy_requirements()
    cases = all_cases()
    check_linux_only(cases)
    selected = [case for case in cases if not (case.linux_only and not IS_LINUX)]
    skipped = [case for case in cases if case.linux_only and not IS_LINUX]
    with tempfile.TemporaryDirectory(prefix='r4h-') as folder:
        base = Path(os.path.realpath(folder))
        if args.write_stdlib or args.check_stdlib:
            value, stdlib_not_run = collect_stdlib(selected, base, FIXTURE, args.jobs)
            code = stdlib_not_run_exit(stdlib_not_run, simulated)
            if code is not None:
                return code
            text = json.dumps(value, ensure_ascii=False, indent=1, sort_keys=True) + '\n'
            if args.write_stdlib:
                STDLIB_JSON.write_text(text, encoding='utf-8')
                print(f'作成: {STDLIB_JSON}({len(value["files"])} 個の .py・{len(value["extensions"])} 個の C の拡張)')
                return 0
            current = stdlib_expectation()
            if {k: current[k] for k in ('files', 'extensions', 'outside')} != {k: value[k] for k in ('files', 'extensions', 'outside')}:
                print('不一致: ' + str(STDLIB_JSON))
                return 1
            print(f'一致: {STDLIB_JSON}')
            return 0
        if args.only:
            only = [case for case in selected if args.only in case.name]
            IMPORT_DATED.clear()
            done, failures, not_run = run_all(only, base, FIXTURE, args.jobs, deadline)
            for name, message in sorted(failures):
                print(f'R4H-1: 不一致: {name}: {message}')
            for name in sorted(IMPORT_DATED):
                print(f'R4H-1: import time を通った回の日時を照らした: {name}')
            for item in sorted(not_run, key=lambda item: item.case):
                print(item.line())
            print(f'R4H-1: 絞り込み {len(only)} 件・一致 {len(done)} 件・未実施 {len(not_run)} 件・不一致 {len(failures)} 件(合格の判定はしない)')
            return 1 if failures or not only else 2
        self_checks = run_self_checks(args.no_selftest)
        mapped = check_mapping([case.name for case in cases])
        print(f'R4H-1: 場面 {len(selected)} 件を流す(並び {args.jobs}・{MACHINE})')
        run_started = time.monotonic()
        IMPORT_DATED.clear()  # 自己検査が足した名前を消す
        done, failures, not_run = run_all(selected, base, FIXTURE, args.jobs, deadline)
        import_dated = sorted(IMPORT_DATED)
        run_elapsed = time.monotonic() - run_started
        for name, message in sorted(failures):
            print(f'R4H-1: 不一致: {name}: {message}')
        if failures:
            raise AssertionError(f'不一致が {len(failures)} 件ある')
        special_started = time.monotonic()
        cross = cross_reading(base, FIXTURE)
        boundary = boundary_checks(base, FIXTURE)
        approved, approved_not_run = run_approved(base, FIXTURE)
        outside = run_outside(base, FIXTURE) if IS_LINUX else None
        startup = startup_sigint(base, FIXTURE) if IS_LINUX else None
        special_elapsed = time.monotonic() - special_started
    check_not_run(not_run + approved_not_run, simulated=simulated)
    counts, skipped_counts, totals = counts_with_not_run(done, not_run, cases, MACHINE)
    if sum(counts.values()) == 0:
        raise AssertionError('比べた場面が 0 件')
    check_counts(totals, MACHINE)
    elapsed = time.monotonic() - started
    print('R4H-1: 組ごとの通常の一致 ' + '・'.join(f'{group} {counts[group]}' for group in GROUPS) + f'(計 {sum(counts.values())})')
    if not_run:
        print('R4H-1: 組ごとの未実施 ' + '・'.join(f'{group} {skipped_counts[group]}' for group in GROUPS) + f'(計 {sum(skipped_counts.values())}。'
              f'流した数 + 未実施の数 = 固定の値 {sum(totals.values())})')
    for item in sorted(not_run + approved_not_run, key=lambda item: item.case):
        print(item.line())
    for name in import_dated:
        print(f'R4H-1: import time を通った回の日時を照らした: {name}')
    approved_mark = f'・未実施 {len(approved_not_run)} 件' if approved_not_run else ''
    print(f'R4H-1: 相互の読み {cross} 件・境界の印 {boundary} 件・差を認めた場面 {approved} 件{approved_mark}(通常の一致に数えない)'
          f'・旧テストの対応 {mapped} 件・自己検査 {"省略" if args.no_selftest else f"{self_checks} 件"}')
    for case in skipped:
        print(f'R4H-1: この機種では流さない(Linux だけ): {case.name}。理由: {case.linux_only}')
    if outside is not None:
        no_types, endings, months, problem = outside
        expected_no_types = EXPECTED_NO_TYPES - (0 if problem is None else len(NO_TYPE_FILES) * len(IMPORT_COMMANDS))
        if no_types != expected_no_types or months != len(OUT_OF_TABLE):
            raise AssertionError(f'比較の前提の外の件数が違う(① {no_types}・② {months})')
        print(f'R4H-1: 比較の前提の外(2026-11-27 21:10 の決定・通常の一致に数えない): ① 型が 0 個の TZif {no_types} 件・'
              f'② 表を越える月 {months} 件')
        for label, number in sorted(endings.items()):
            print(f'R4H-1:   ① 旧版の終わり方 {label}: {number} 回(Rust はどれも終了 1 の固定の期待)')
        if problem is not None:
            print(f'R4H-1:   ① の /etc/localtime の {len(NO_TYPE_FILES) * len(IMPORT_COMMANDS)} 件は未実施: {problem}')
    else:
        print(f'R4H-1: 比較の前提の外は流さない(Linux だけ)。理由: {OUTSIDE_REASON}')
    if startup is not None:
        print(f'R4H-1: 起動の途中の SIGINT {startup["runs"]} 回(系列 {len(SIGINT_DELAYS)}・各 {SIGINT_RUNS} 回)')
        for side in ('old', 'rust'):
            for (delay, group), count in sorted(startup[side].items(), key=lambda item: (item[0][0], str(item[0][1]))):
                print(f'R4H-1:   {side} {delay} ミリ秒 {group}: {count} 回')
        for (delay, side), seconds in sorted(startup['baseline'].items()):
            print(f'R4H-1:   基準の回 {delay} ミリ秒の系列 {side}: {seconds:.3f} 秒')
    else:
        print(f'R4H-1: 起動の途中の SIGINT は流さない(Linux だけ)。理由: {STARTUP_REASON}')
    soft, hard = __import__('resource').getrlimit(__import__('resource').RLIMIT_NOFILE)
    print(f'R4H-1: 受け継いだ RLIMIT_NOFILE(比較器は設定しない): soft {soft}・hard {hard}')
    print(f'R4H-1: 所要時間 場面 {run_elapsed:.1f} 秒・特別な場面 {special_elapsed:.1f} 秒・全体 {elapsed:.1f} 秒')
    if simulated:
        print(f'R4H-1: 模擬の確かめ: 不一致なし({SIMULATE_EILSEQ}=1。正式の合格ではない)')
        return 2
    print('R4H-1: 合格')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (AssertionError, ValueError, OSError) as error:
        print(f'R4H-1: 不合格: {error}', file=sys.stderr)
        sys.exit(1)
