"""`diff-snapshot.sh --git-env` の代用品(bash 4.0 以上が無い機械〈GitHub の macOS の実行機〉で、旧版の Python を動かすため)。

旧版の Python は、git に渡す環境を `bash <…>/diff-snapshot.sh --git-env …` から受け取る。本物は bash 4.0 以上を要る。
無い機械では、次のどちらかで置き換える。
- 旧版の写しを使う比較器(R4N): 写しの隣の `diff-snapshot.sh` を、代用品を呼ぶ 1 行にする(write_script)。
- 旧版をそのまま使う比較器(S2L): PATH の先頭に `bash` の代わりを置く(write_bash)。代わりは `--git-env` だけに答え、ほかは
  `/bin/bash` へそのまま渡す。

確かめ方:
- 本物の補助の動きは、Linux の比較と、S3D の比較(Mac は Homebrew の bash を使う)が確かめる。
- 代用品と本物が同じ組を出すことは、`native/ci/scripts/test_git_env_standin.py` が Linux で確かめる。
- Linux では使わない(bash 4.0 以上が無ければ失敗)。`DEV_WORKFLOW_TEST_NO_BASH4=1` は、無い機械の模擬(終了 3。合格に数えない)。
"""

import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import time

SCRIPT = Path(__file__).resolve()
SIMULATE = "DEV_WORKFLOW_TEST_NO_BASH4"
SIMULATED_CODE = 3
GIT = ["git", "--no-pager", "--no-replace-objects", "-c", "core.quotePath=false", "-c", "core.fsmonitor=",
       "-c", "core.hooksPath=/dev/null", "-c", "core.ignoreCase=false", "-c", "core.splitIndex=false", "-C"]
SECONDS = 10
LFS_STANDARD = {b"clean": {b"git-lfs clean -- %f"},
                b"smudge": {b"git-lfs smudge -- %f", b"git-lfs smudge --skip -- %f"},
                b"process": {b"git-lfs filter-process", b"git-lfs filter-process --skip"}}


# ---- 比較器の側 ----

def simulated():
    return os.environ.get(SIMULATE) == "1"


def bash_is_4(path):
    try:
        done = subprocess.run([path, "-c", "echo ${BASH_VERSINFO[0]}"], stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0 and done.stdout.strip().isdigit() and int(done.stdout) >= 4


def needed(platform=None):
    """代用品が要るか。PATH の `bash` が 4.0 以上なら要らない。Linux で無ければ、代用品にせず失敗にする。"""
    if simulated():
        return True
    found = shutil.which("bash")
    if found is not None and bash_is_4(found):
        return False
    if (platform or sys.platform) != "darwin":
        raise RuntimeError("bash 4.0 以上が無い(旧版の diff-snapshot.sh が要る)")
    return True


def launch():
    # - Python は、LC_ALL が無く C の地域設定だと、起動の時に LC_CTYPE を環境に足す(本物の bash は足さない)。git には必ず LC_ALL=C を
    #   渡すので、先に置いて足させない。
    # - `exec` にしない。本物と同じく、bash が数えた SHLVL と、bash が付ける `_` を git に渡すため。
    return "LC_ALL=C; export LC_ALL; " + " ".join(shlex.quote(str(item)) for item in (sys.executable, "-I", "-S", "-B", SCRIPT)) + ' "$@"; exit $?'


def write_script(target):
    """旧版の写しの隣に置く `diff-snapshot.sh`(`--git-env` だけに答える)を作る。"""
    Path(target).write_text('[ "${1-}" = --git-env ] || exit 2\nshift\n' + launch() + "\n")


def write_bash(directory):
    """`bash` の代わりを directory に作り、そのパスを返す。"""
    target = Path(directory) / "bash"
    target.write_text('#!/bin/sh\nif [ "${2-}" = --git-env ]; then shift 2; ' + launch() + '; fi\nexec /bin/bash "$@"\n')
    target.chmod(0o755)
    return target


def report(label):
    kind = "模擬" if simulated() else "この機械に無い"
    print(f"{label}: 旧版に git の環境を渡す補助は代用品(bash 4.0 以上: {kind})", file=sys.stderr, flush=True)


def exit_code(code):
    """模擬の合格を、合格に数えない。"""
    return SIMULATED_CODE if code == 0 and simulated() else code


# ---- 補助の側(旧版から起動される) ----

class Refused(Exception):
    """本物の終了 20(何も出さない)。"""


class Builder:
    def __init__(self, cwd, filters, submodules, branch, net):
        self.cwd, self.with_filters, self.submodules, self.branch, self.net = cwd, filters, submodules, branch, net
        self.protocol = os.environb.get(b"GIT_ALLOW_PROTOCOL")
        self.env = {**os.environb, b"LC_ALL": b"C", b"GIT_NO_LAZY_FETCH": b"1", b"GIT_ALLOW_PROTOCOL": b"none"}
        self.deadline = time.monotonic() + SECONDS
        self.hooks, self.filters, self.lfs_off, self.allow, self.pairs = [], [], False, {}, []

    def git(self, directory, *args, extra=None, check=True):
        try:
            done = subprocess.run([*GIT, directory, *args], env={**self.env, **(extra or {})}, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  timeout=max(0.01, self.deadline - time.monotonic()))
        except (OSError, subprocess.SubprocessError) as error:
            raise Refused(str(error)) from error
        if check and done.returncode != 0:
            raise Refused("git が失敗した")
        return done

    def top(self, directory):
        value = self.git(directory, "rev-parse", "--show-toplevel").stdout.removesuffix(b"\n")
        if not value:
            raise Refused("ルートが空")
        return value

    def config(self, directory, extra=None):
        fields = self.git(directory, "config", "--null", "--show-scope", "--includes", "--list", extra=extra).stdout.split(b"\0")
        if fields.pop() != b"" or len(fields) % 2:
            raise Refused("設定の一覧が途中で切れた")
        rows = []
        for scope, item in zip(fields[::2], fields[1::2]):
            key, mark, value = item.partition(b"\n")
            rows.append((scope, key, value if mark else None))
        return rows

    def scan(self, rows, filters, protocols=False):
        lfs, extended = {}, False
        for scope, key, value in rows:
            value = value or b""
            if key in (b"protocol.allow", b"protocol.https.allow", b"protocol.ssh.allow"):
                if protocols:
                    self.allow[key] = value.lower()
                continue
            kind, _, rest = key.partition(b".")
            name, dot, variable = rest.rpartition(b".")
            if not dot:
                continue
            if kind == b"hook" and name not in self.hooks:
                self.hooks.append(name)
            elif kind == b"lfs" and name.startswith(b"extension."):
                extended = True
            elif kind == b"filter" and name == b"lfs":
                lfs[variable] = value
            elif kind == b"filter" and filters and scope in (b"local", b"worktree", b"command") and name not in self.filters:
                self.filters.append(name)
        if filters and lfs and (extended or any(lfs.get(name) and lfs[name] not in known for name, known in LFS_STANDARD.items())):
            self.lfs_off = True

    def children(self, directory):
        """登録済みで中身のある、中のリポジトリ。"""
        base = self.top(directory)
        listing = self.git(directory, "ls-files", "-s", "-z", "--full-name", "--", ":/").stdout
        for record in listing.split(b"\0"):
            if not record.startswith(b"160000 "):
                continue
            child = base + b"/" + record.partition(b"\t")[2]
            if os.path.exists(child + b"/.git") and self.git(
                    directory, "rev-parse", "--resolve-git-dir", child + b"/.git", check=False).returncode == 0:
                yield child

    def protocols(self):
        allowed = []
        for name in (b"https", b"ssh"):
            if self.protocol is not None:
                if name not in self.protocol.split(b":"):
                    continue
            else:
                how = self.allow.get(b"protocol." + name + b".allow", self.allow.get(b"protocol.allow", b"always"))
                if how == b"never":
                    continue
                if how == b"user":
                    if os.environb.get(b"GIT_PROTOCOL_FROM_USER", b"1").lower() not in (b"1", b"true", b"yes", b"on"):
                        continue
                elif how != b"always":
                    raise Refused("protocol の設定が不正")
            allowed.append(name)
        return b":".join(allowed) or b"none"

    def build(self):
        count = os.environb.get(b"GIT_CONFIG_COUNT") or b"0"
        if not re.fullmatch(rb"[0-9]{1,4}", count) or any(
                name in os.environb for name in (b"GIT_DIR", b"GIT_WORK_TREE", b"GIT_COMMON_DIR", b"GIT_INDEX_FILE")):
            raise Refused("起動の形が違う")
        start = int(count)
        self.top(self.cwd)
        directories = [self.cwd]
        for directory in directories:   # 回している間に、中のリポジトリが後ろへ足される
            first = directory is self.cwd
            self.scan(self.config(directory), self.with_filters or not first, protocols=first)
            if self.submodules:
                directories.extend(child for child in self.children(directory) if child not in directories)
        found = (list(self.hooks), list(self.filters), self.lfs_off)
        events = [name for name in EVENTS if name not in self.hooks]
        self.pairs = [(b"hook." + name + b".enabled", b"false") for name in [*self.hooks, *events]]
        self.pairs += [(b"core.alternateRefsCommand", b""), (b"log.showSignature", b"false")]
        if self.branch:
            self.pairs.append((b"branch." + self.branch + b".mergeOptions", b""))
        for name in [*self.filters, *([b"lfs"] if self.lfs_off else [])]:
            self.pairs += [(b"filter." + name + b"." + key, value)
                           for key, value in ((b"clean", b""), (b"smudge", b""), (b"process", b""), (b"required", b"false"))]
        extra = {b"GIT_CONFIG_COUNT": b"%d" % (start + len(self.pairs))}
        for offset, (key, value) in enumerate(self.pairs, start):
            extra[b"GIT_CONFIG_KEY_%d" % offset], extra[b"GIT_CONFIG_VALUE_%d" % offset] = key, value
        for directory in directories:
            self.verify(directory, extra, self.with_filters or directory is not self.cwd, found)
        protocol = self.protocols() if self.net else b"none"
        return b"".join(name + b"=" + value + b"\0" for name, value in [*extra.items(), (b"GIT_ALLOW_PROTOCOL", protocol)])

    def verify(self, directory, extra, filters, found):
        """組を渡した設定を読み直し、無効にした物が無効のままで、新しい名前が無いことを見る。"""
        rows = self.config(directory, extra)
        effective = {key: b"true" if value is None else value for _, key, value in rows}
        events = [pair[0][5:-8] for pair in self.pairs if pair[0].startswith(b"hook.")]
        self.hooks = events
        self.scan(rows, filters)
        if self.hooks != events or (self.filters, self.lfs_off) != found[1:]:
            raise Refused("git の設定が読んでいる間に変わった")
        self.hooks = list(events)
        for key, value in self.pairs:
            head, _, variable = key.rpartition(b".")
            if effective.get(head + b"." + variable.lower()) != value:
                raise Refused("無効化した設定が効いていない")


def events_of(script):
    """本物の補助が無効にする、決まったイベントの名前(本文から読む)。"""
    return re.search(rb"^GE_EVENTS='([^']+)'$", Path(script).read_bytes(), re.MULTILINE)[1].split()


EVENTS = ()


def main(argv):
    options = {b"--with-filters": False, b"--with-submodules": False, b"--net": False}
    values = {b"--cwd": b"", b"--merge-branch": b""}
    rest = [os.fsencode(item) for item in argv]
    while rest:
        name = rest.pop(0)
        if name in options:
            options[name] = True
        elif name in values and rest:
            values[name] = rest.pop(0)
        else:
            return 2
    if not os.path.isdir(values[b"--cwd"]):
        return 2
    try:
        answer = Builder(values[b"--cwd"], options[b"--with-filters"], options[b"--with-submodules"],
                         values[b"--merge-branch"], options[b"--net"]).build()
    except Refused:
        return 20
    sys.stdout.buffer.write(answer)
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    EVENTS = events_of(SCRIPT.parents[2] / "plugins/dev-workflow/skills/do-task/scripts/diff-snapshot.sh")
    sys.exit(main(sys.argv[1:]))
