#!/usr/bin/env python3
"""S3I-B専用比較。旧版 implement-guard.sh(sha256 3f31dad7…)の take を変えず、同じ配置・同じ argv・同じ環境で、
検査専用入口 implement_guard_contract の take と比べる。

- 起動は S3I-A の比較器の launch(C の起動器。環境は並びのまま渡す)。git と cp は観測器
  (implement_guard_take_observer.py)を PATH の先頭に置き、起動の列(順・回数・argv・環境の集合・cwd・fd の
  種類と flags と位置と指す先・信号の止めと無視・umask)を比べる。旧版の selector の `cp -L` の地点だけを外し、
  外した数をケースごとに数える(Rust は起動しない。決定の表)。
- 比べるもの: 終了値・stdout・stderr・記録の全部のファイル(種類・mode・中身・リンクの字面。`cp -a` で写した物は
  mtime と拡張属性も)・所属の印(guard_dev・guard_ino は、それぞれの記録の stat と照らす)・起動の列。
- 置き換えるのは、記録と印の名前の 6 文字・旧版の呼出名(bash の文の先頭)・観測器の記録の pipe の番号・FIFO の
  名前の pid(それぞれの実行の bash か Rust の pid と同じことを確かめる)・時刻の環境変数の値(形と範囲を見る)だけ。
- 時間切れ・0 件は成功に数えない。群ごと・範囲ごとの件数と所要時間を出す。
- 範囲: full(Linux。全部の群と旧 selftest の 2 通り)・mac(Mac。bash 4.0 以上があれば旧版と比べ、版に依る欄・
  GNU の道具の文・strace・LD_PRELOAD・詰めた FIFO・UTF-8 でない名前は未実施)・signed(署名後の実行物の 3 件)。
"""
import argparse
import dataclasses
import hashlib
import importlib.util
import itertools
import json
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SCRIPTS = ROOT / 'plugins/dev-workflow/skills/do-task/scripts'
OLD = SCRIPTS / 'implement-guard.sh'
HELPER = SCRIPTS / 'restore-taskmd.py'
SELFTEST = SCRIPTS / 'implement-guard-selftest.sh'
PENDING = SCRIPTS / 'pending-implementation.py'
DIAG_GIT = SCRIPTS / 'diagnostic-git.py'
FIXTURES = HERE / 'implement_guard_take_fixtures'
sys.path.insert(0, str(ROOT / 'scripts'))
import support_git  # noqa: E402  準備の git の手入れを止める指定(#600)
import support_proc  # noqa: E402  共通の補助(止め方・生死の確かめ。#532 と同じ名前と形)
OLD_SHA256 = '3f31dad7cf30390ade65d3490476dfe65b0568cb9b891b50508483756911b4e9'
HELPER_SHA256 = '0f33bf55b247ec289acb935db0c24061617deebd6b6e6dc70c52738bfdf97a90'
SELFTEST_SHA256 = 'ccb18aeaa500ab1848f50492e26db84d26f39c4b41324c7c40769149cd21b704'
SYSTEM = 'linux' if sys.platform.startswith('linux') else 'darwin' if sys.platform == 'darwin' else 'other'
LINUX = SYSTEM == 'linux'
FIXTURE = None
BASH = None
RETIRED_CODE = 99       # 消した境界の印の終了値(S3I-C2 #579)。どの読み手でも不合格


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


A = load(HERE / 'check_implement_guard.py', 'check_implement_guard_s3ia')
OBS = load(HERE / 'implement_guard_take_observer.py', 'implement_guard_take_observer')
UNWRITABLE = load(HERE / 'implement_guard_unwritable.py', 'implement_guard_unwritable')
MIDWAY = load(HERE / 'implement_guard_midway.py', 'implement_guard_midway')
hang_report = load(HERE / 'hang_report.py', 'hang_report')


class Mismatch(AssertionError):
    """旧版と Rust の違い。"""


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def check_sources():
    for path, want, name in ((OLD, OLD_SHA256, '旧版'), (HELPER, HELPER_SHA256, '旧 helper'),
                             (SELFTEST, SELFTEST_SHA256, '旧 selftest')):
        if sha256_file(path) != want:
            raise AssertionError(f'{name}の sha256 が違う(固定期待を直す合図)')


# ---- 配置 ----

GIT_ENV = {'GIT_CONFIG_NOSYSTEM': '1', 'GIT_AUTHOR_NAME': 'a', 'GIT_AUTHOR_EMAIL': 'a@b', 'GIT_COMMITTER_NAME': 'a',
           'GIT_COMMITTER_EMAIL': 'a@b', 'GIT_AUTHOR_DATE': '2026-01-01T00:00:00Z',
           'GIT_COMMITTER_DATE': '2026-01-01T00:00:00Z', 'LC_ALL': 'C'}
TASK_TEXT = b'# t\n- [ ] one\n- [ ] two\nbody\n'


def git(cwd, *args, env=None, check=True):
    full = dict(os.environ, HOME=str(cwd), **GIT_ENV)
    full.pop('GIT_DIR', None)
    if env:
        full.update(env)
    done = subprocess.run(['git', *support_git.QUIET, *args], cwd=cwd, capture_output=True, env=full)
    if check and done.returncode:
        raise AssertionError(f'配置の git {args} が失敗した: {done.stderr.decode(errors="replace")}')
    return done.stdout


@dataclasses.dataclass
class World:
    base: Path
    repo: Path
    home: Path
    xdg: Path
    cwd: Path
    task: str
    env: dict = dataclasses.field(default_factory=dict)
    path_prefix: list = dataclasses.field(default_factory=list)
    xattr: bool = False


def new_world(base, *, untracked=(b'u1.txt', b'u2.txt'), task_path='task/t.md', commit=True):
    base = Path(base)
    repo = base / 'repo'
    home = base / 'home'
    xdg = base / 'state'
    for d in (repo, home, xdg):
        d.mkdir(parents=True)
    git(repo, 'init', '-q', '-b', 'main')
    if commit:
        (repo / 'a.txt').write_bytes(b'a\n')
        git(repo, 'add', 'a.txt')
        git(repo, 'commit', '-q', '-m', 'one')
    task = repo / task_path
    task.parent.mkdir(parents=True, exist_ok=True)
    task.write_bytes(TASK_TEXT)
    for name in untracked:
        target = repo / os.fsdecode(name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b'x-' + name + b'\n')
    world = World(base, repo, home, xdg, repo, task_path)
    world.xattr = try_xattr(task)
    return world


def try_xattr(path):
    """拡張属性を付けられるか(付けられたら付けたまま。退避で写るかを比べる)。"""
    if not hasattr(os, 'setxattr'):
        return False
    try:
        os.setxattr(path, 'user.s3ib', b'v')
        return True
    except OSError:
        return False


def copy_world(src, dst):
    """配置を写す(種類・mode・中身・リンクの字面・FIFO・mtime。読めないファイルも一時に読めるようにして写す)。"""
    src, dst = Path(src), Path(dst)
    if os.path.lexists(dst):
        A.make_writable(dst)
        shutil.rmtree(dst)
    pending_modes = []
    for current, dirs, files in os.walk(src):
        rel = os.path.relpath(current, src)
        target_dir = dst / rel if rel != '.' else dst
        info = os.lstat(current)
        target_dir.mkdir(parents=True, exist_ok=True)
        pending_modes.append((target_dir, stat.S_IMODE(info.st_mode), info))
        for name in dirs[:]:
            full = os.path.join(current, name)
            if os.path.islink(full):
                dirs.remove(name)
                os.symlink(os.readlink(full), target_dir / name)
        for name in files:
            full = os.path.join(current, name)
            out = target_dir / name
            info = os.lstat(full)
            if stat.S_ISLNK(info.st_mode):
                os.symlink(os.readlink(full), out)
                continue
            if stat.S_ISFIFO(info.st_mode):
                os.mkfifo(out)
            elif stat.S_ISREG(info.st_mode):
                mode = stat.S_IMODE(info.st_mode)
                if not os.access(full, os.R_OK):
                    os.chmod(full, mode | 0o400)
                    data = Path(full).read_bytes()
                    os.chmod(full, mode)
                else:
                    data = Path(full).read_bytes()
                out.write_bytes(data)
            else:
                continue
            os.chmod(out, stat.S_IMODE(info.st_mode))
            os.utime(out, ns=(info.st_atime_ns, info.st_mtime_ns))
            try:
                for key in os.listxattr(full):
                    os.setxattr(out, key, os.getxattr(full, key))
            except OSError:
                pass
    for target_dir, mode, info in reversed(pending_modes):
        os.chmod(target_dir, mode)
        os.utime(target_dir, ns=(info.st_atime_ns, info.st_mtime_ns))


# 配置の作り方(名前 → 関数)。どれも new_world の後に変更を当てる。
def layout_clean(base):
    return new_world(base)


def layout_dirty(base):
    w = new_world(base)
    (w.repo / 'a.txt').write_bytes(b'changed\n')
    return w


def layout_staged(base):
    w = new_world(base)
    (w.repo / 'a.txt').write_bytes(b'staged\n')
    git(w.repo, 'add', 'a.txt')
    (w.repo / 'b.txt').write_bytes(b'new\n')
    git(w.repo, 'add', 'b.txt')
    return w


def layout_no_head(base):
    w = new_world(base, commit=False)
    (w.repo / 'a.txt').write_bytes(b'a\n')
    git(w.repo, 'add', 'a.txt')
    return w


def layout_stash(base):
    w = new_world(base)
    (w.repo / 'a.txt').write_bytes(b'stashed\n')
    git(w.repo, 'stash', '-q')
    return w


def layout_worktree(base):
    w = new_world(base)
    wt = w.base / 'wt'
    git(w.repo, 'worktree', 'add', '-q', '-b', 'side', str(wt))
    (wt / 'task').mkdir()
    (wt / 'task/t.md').write_bytes(TASK_TEXT)
    (wt / 'w1.txt').write_bytes(b'w1\n')
    w.cwd = wt
    return w


def layout_hooks_path(base):
    w = new_world(base)
    hooks = w.repo / 'myhooks'
    hooks.mkdir()
    (hooks / 'pre-commit').write_bytes(b'#!/bin/sh\nexit 0\n')
    (hooks / 'pre-commit').chmod(0o755)
    (hooks / 'sub').mkdir()
    (hooks / 'sub/x').write_bytes(b'x')
    (hooks / 'link').symlink_to('pre-commit')
    git(w.repo, 'config', 'core.hooksPath', 'myhooks')
    git(w.repo, 'add', 'myhooks')
    git(w.repo, 'commit', '-q', '-m', 'hooks')
    return w


def layout_worktree_config(base):
    w = new_world(base)
    git(w.repo, 'config', 'extensions.worktreeConfig', 'true')
    git(w.repo, 'config', '--worktree', 'user.name', 'wt')
    return w


def layout_cwd_sub(base):
    w = new_world(base, task_path='sub/task/t.md')
    w.cwd = w.repo / 'sub'
    w.task = 'task/t.md'
    return w


def layout_task_link(base):
    w = new_world(base)
    (w.repo / 'real').mkdir()
    (w.repo / 'real/t.md').write_bytes(TASK_TEXT)
    (w.repo / 'task/t.md').unlink()
    (w.repo / 'task/t.md').symlink_to('../real/t.md')
    return w


def layout_task_outside(base):
    w = new_world(base)
    outside = w.base / 'outside'
    outside.mkdir()
    (outside / 't.md').write_bytes(TASK_TEXT)
    w.task = str(outside / 't.md')
    return w


def layout_task_reviews(base):
    w = new_world(base, task_path='.claude/reviews/t.md', untracked=(b'u1.txt', b'.claude/reviews/log.md'))
    return w


def layout_names(base):
    names = [b'u1.txt', '日本語.txt'.encode(), b'new\nline.txt', b'tab\tname', b'q"uote', b'back\\slash']
    if LINUX:
        names.append(b'bad\xffname')
    return new_world(base, untracked=tuple(names))


def layout_links_nested(base):
    w = new_world(base)
    (w.repo / 'ln').symlink_to('a.txt')
    (w.repo / 'dangling').symlink_to('nowhere')
    nested = w.repo / 'nested'
    nested.mkdir()
    git(nested, 'init', '-q', '-b', 'main')
    (nested / 'n.txt').write_bytes(b'n\n')
    (w.repo / 'fifo').parent.mkdir(exist_ok=True)
    os.mkfifo(w.repo / 'fifo')
    return w


def layout_unreadable(base):
    w = new_world(base)
    (w.repo / 'secret.txt').write_bytes(b's\n')
    (w.repo / 'secret.txt').chmod(0)
    (w.repo / 'm444.txt').write_bytes(b'm\n')
    (w.repo / 'm444.txt').chmod(0o444)
    return w


def layout_include(base):
    w = new_world(base)
    inc = w.base / 'inc.cfg'
    inc.write_bytes(b'[user]\n\tname = x\n[include]\n\tpath = inc2.cfg\n')
    (w.base / 'inc2.cfg').write_bytes(b'[core]\n\tabbrev = 12\n')
    with open(w.repo / '.git/config', 'ab') as f:
        f.write(b'[include]\n\tpath = ' + os.fsencode(inc) + b'\n')
        f.write(b'[includeIf "onbranch:main"]\n\tpath = ' + os.fsencode(w.base / 'onbranch.cfg') + b'\n')
        f.write(b'[includeIf "gitdir:/nowhere/"]\n\tpath = missing.cfg\n')
    (w.base / 'onbranch.cfg').write_bytes(b'[core]\n\tautocrlf = false\n')
    return w


def layout_include_link(base):
    w = new_world(base)
    real = w.base / 'cfgdir'
    real.mkdir()
    (real / 'a.cfg').write_bytes(b'[include]\n\tpath = b.cfg\n')
    (real / 'b.cfg').write_bytes(b'[core]\n\tabbrev = 9\n')
    (w.base / 'alias').symlink_to('cfgdir')
    with open(w.repo / '.git/config', 'ab') as f:
        f.write(b'[include]\n\tpath = ' + os.fsencode(w.base / 'alias/a.cfg') + b'\n')
    return w


def layout_home_config(base):
    w = new_world(base)
    (w.home / '.gitconfig').write_bytes(b'[core]\n\tabbrev = 10\n')
    (w.home / '.config/git').mkdir(parents=True)
    (w.home / '.config/git/config').write_bytes(b'[core]\n\tabbrev = 11\n')
    return w


def layout_submodule(base):
    w = new_world(base)
    src = w.base / 'subsrc'
    src.mkdir()
    git(src, 'init', '-q', '-b', 'main')
    (src / 'x').write_bytes(b'x\n')
    git(src, 'add', 'x')
    git(src, 'commit', '-q', '-m', 's')
    # url は相対(.gitmodules の長さが配置のパスで変わらない。Rust の単体テストの配置と同じ)
    git(w.repo, '-c', 'protocol.file.allow=always', 'submodule', 'add', '-q', '../subsrc', 'sub')
    git(w.repo, 'commit', '-q', '-m', 'sub')
    (w.repo / 'sub/x').write_bytes(b'dirty\n')
    return w


def layout_unmerged(base):
    w = new_world(base)
    git(w.repo, 'checkout', '-q', '-b', 'other')
    (w.repo / 'a.txt').write_bytes(b'other\n')
    git(w.repo, 'commit', '-q', '-am', 'o')
    git(w.repo, 'checkout', '-q', 'main')
    (w.repo / 'a.txt').write_bytes(b'main\n')
    git(w.repo, 'commit', '-q', '-am', 'm')
    git(w.repo, 'merge', '-q', 'other', check=False)
    return w


def layout_hooks_unreadable(kind):
    """読めない hooks のフォルダ(旧版は find の失敗で、プロセス置換の子が ERR の文を 1 行出して続ける)。"""
    def build(base):
        w = new_world(base)
        hooks = w.repo / '.git/hooks'
        hooks.mkdir(exist_ok=True)
        (hooks / 'zz').write_bytes(b'z\n')
        sub = hooks / 'sub'
        sub.mkdir()
        (sub / 'x').write_bytes(b'x')
        if kind == 'top':
            hooks.chmod(0)
        elif kind == 'r-with-dir':
            (sub / 'd').mkdir()
            sub.chmod(0o400)
        elif kind == 'link':
            real = w.base / 'realhooks'
            hooks.rename(real)
            hooks.symlink_to(real)
            real.chmod(0o100)
        else:
            sub.chmod(kind)
        return w
    return build


HOOKS_FIND_ERR = 'ERROR [internal] 予期しない失敗(終了コード 1・行 2001)'.encode()
RECORD_LAYOUTS = {
    '清潔': layout_clean, '汚れた作業ツリー': layout_dirty, 'ステージした変更': layout_staged,
    'HEAD 無し': layout_no_head, 'stash 有り': layout_stash, 'linked worktree': layout_worktree,
    'core.hooksPath': layout_hooks_path, 'extensions.worktreeConfig': layout_worktree_config,
    '--cwd が下のフォルダ': layout_cwd_sub, 'リンクのタスク本文': layout_task_link,
    'リポジトリの外のタスク本文': layout_task_outside, '.claude/reviews の下のタスク本文': layout_task_reviews,
    '日本語と改行と制御文字の名前': layout_names, 'リンクと下のリポジトリと FIFO の未追跡': layout_links_nested,
    '読めない未追跡と mode 444': layout_unreadable, 'include と includeIf': layout_include,
    'リンクを通る include': layout_include_link, 'HOME と XDG の設定': layout_home_config,
    '下のリポジトリと .gitmodules': layout_submodule,
    'hooks のフォルダが読めない': layout_hooks_unreadable('top'),
    'hooks の下のフォルダが読めない': layout_hooks_unreadable(0),
    # find が lstat するのは、一覧の種類がフォルダの名前だけ(中がファイルだけなら失敗しない)
    'hooks の下のフォルダが r だけ(中にフォルダ)': layout_hooks_unreadable('r-with-dir'),
    'hooks の下のフォルダが r だけ(中はファイル)': layout_hooks_unreadable(0o400),
    'hooks がリンクで、先が x だけ': layout_hooks_unreadable('link'),
}


# ---- 起動と記録 ----

@dataclasses.dataclass
class Run:
    result: object
    pid: int
    records: list
    state: str
    tree: dict
    mark: object
    ids: list = dataclasses.field(default_factory=list)
    places: list = dataclasses.field(default_factory=list)   # 終わった後の置き場に在る物(place_entries)


def state_of(result):
    for line in result.stdout.split(b'\n'):
        if line.startswith(b'STATE_DIR='):
            value = line[len(b'STATE_DIR='):]
            return os.fsdecode(A.unquote(value) if value.startswith(b'"') else value)
    return ''


def record_tree(state, xattr, unreadable=None):
    """記録の中の全部の物。unreadable を渡すと、読めないファイルの中身をその値にする(渡さなければ失敗)。"""
    if not state or not os.path.isdir(state):
        return {}
    out = {}
    root = os.fsencode(state)
    for current, dirs, files in os.walk(root):
        for name in sorted(dirs + files):
            full = os.path.join(current, name)
            info = os.lstat(full)
            rel = os.path.relpath(full, root)
            kind = stat.S_IFMT(info.st_mode)
            if stat.S_ISLNK(info.st_mode):
                data = os.readlink(full)
            elif stat.S_ISREG(info.st_mode):
                try:
                    data = Path(os.fsdecode(full)).read_bytes()
                except PermissionError:
                    if unreadable is None:
                        raise
                    data = unreadable
            else:
                data = b''
            entry = [kind, stat.S_IMODE(info.st_mode), data]
            copied = rel == b'taskmd-body' or rel.startswith(b'files/')
            if copied and not stat.S_ISDIR(info.st_mode):
                entry.append(info.st_mtime_ns)
                if xattr and not stat.S_ISLNK(info.st_mode):
                    try:
                        entry.append(sorted((k, os.getxattr(full, k)) for k in os.listxattr(full)))
                    except OSError:
                        entry.append('xattr-error')
            out[rel] = tuple(entry)
    out[b'.'] = (stat.S_IFDIR, stat.S_IMODE(os.lstat(root).st_mode), b'')
    return out


def mark_path(state):
    d, b = os.path.split(state)
    return os.path.join(d, 'owner-' + b[len('guard-'):])


def read_mark(state):
    if not state:
        return None
    path = mark_path(state)
    if not os.path.lexists(path):
        return None
    info = os.lstat(path)
    guard = os.lstat(state)
    lines = []
    for line in Path(path).read_bytes().split(b'\n'):
        key, _, value = line.partition(b'\t')
        if key == b'guard_dev':
            lines.append(b'guard_dev\t' + (b'<guard>' if value == b'%d' % guard.st_dev else b'<other>'))
        elif key == b'guard_ino':
            lines.append(b'guard_ino\t' + (b'<guard>' if value == b'%d' % guard.st_ino else b'<other>'))
        else:
            lines.append(line)
    return (stat.S_IMODE(info.st_mode), info.st_nlink, lines)


PIPE = re.compile(rb'pipe:\[\d+\]')
GUARD = re.compile(rb'(/dev-workflow/)guard-[A-Za-z0-9]{6}')
OWNER = re.compile(rb'(/dev-workflow/)owner-[A-Za-z0-9]{6}')


def run_ids(run):
    """実行ごとに変わる番号(記録のフォルダと印の device:inode)を伏せる組。"""
    if run.ids:
        return run.ids
    out = []
    if run.state and os.path.isdir(run.state):
        info = os.lstat(run.state)
        out.append((b'%d:%d' % (info.st_dev, info.st_ino), b'<guard-id>'))
        mark = mark_path(run.state)
        if os.path.lexists(mark):
            info = os.lstat(mark)
            out.append((b'%d:%d' % (info.st_dev, info.st_ino), b'<mark-id>'))
    return out
STREAM = re.compile(rb'(config-stream-\d+-)(\d+)')
STREAM_PIPE = re.compile(rb'/config-stream-\d+-<pid>$')
# 名前で開いた fd に付く O_LARGEFILE の、OS の中の値。CPU で違う(os.O_LARGEFILE は 64 bit では 0)。Mac には無い。
LARGEFILE = {'x86_64': 0o100000, 'aarch64': 0o400000}[platform.machine()] if LINUX else 0
EPOCH = re.compile(rb'^(EPOCHSECONDS|EPOCHREALTIME)=(.*)$')


# ---- 起動の場所の表(launch_sites.json。S3D の diff_snapshot_fixtures/launch_sites.json の形) ----

LAUNCH_SITES = FIXTURES / 'launch_sites.json'
LAUNCH_SITES_PIN = (33, '91176e02a19d922dfb31b47feafa2b2e2d9899e81617b91814b7432406112a42')  # (件数, sites の sha256)
_SITES = []
SITE_HITS = set()


def load_launch_sites(old_text=None):
    """表を読み、固定と照らし、各行が旧版のその行の git・cp(複数行の命令は先頭の env)に当たるかを確かめる。"""
    data = json.loads(LAUNCH_SITES.read_bytes())
    body = json.dumps(data['sites'], ensure_ascii=False, sort_keys=True).encode()
    if (len(data['sites']), hashlib.sha256(body).hexdigest()) != LAUNCH_SITES_PIN:
        raise AssertionError('launch_sites.json の件数か sha256 が、比較器の中の固定と違う')
    lines = (old_text if old_text is not None else OLD.read_text(encoding='utf-8')).split('\n')
    out = []
    for site in data['sites']:
        word = re.compile(r'(^|[^\w.-])(' + re.escape(site['tool']) + r'|env' + (r'|guard_git|\$tree_git"' if site['tool'] == 'git' else '') + r')( |$)')
        for number in site['lines']:
            text = lines[number - 1] if 0 < number <= len(lines) else ''
            if text.lstrip().startswith('#') or not word.search(text):
                raise AssertionError(f'起動の場所の表の {site["id"]}: 旧版の {number} 行目に {site["tool"]} の起動が無い')
        out.append((site, re.compile(site['match'], re.DOTALL)))
    return out


def sites_of(tool, argv):
    """観測した起動(名前の置き換えの後)が当たる表の場所の id の並び。"""
    if not _SITES:
        _SITES.extend(load_launch_sites())
    text = b' '.join(argv[1:]).decode('utf-8', 'surrogateescape')
    return [site['id'] for site, pattern in _SITES if site['tool'] == tool and pattern.search(text)]


def check_site(tool, argv):
    hits = sites_of(tool, argv)
    if not hits:
        raise Mismatch(f'起動の場所の表に無い起動: {tool} {argv[1:]!r}')
    SITE_HITS.update(hits)


HELPER_FILE = re.compile(rb'/\.work(?:-\w{6})?/tmp\.[A-Za-z0-9]{10}/(?:config|after)\.z$')


HELPER_KEEP = re.compile(r'(?:GIT_|XDG_|LC_)|(?:HOME|LANG|PATH|PWD|OLDPWD|TMPDIR)$')
_HELPER_NAMES = set()
# timeout は、自分が受け取る信号と SIGCHLD に処理を付けるので、起動した物では既定に戻る
HELPER_SIGNALS = {signal.SIGALRM, signal.SIGCHLD, signal.SIGHUP, signal.SIGINT, signal.SIGQUIT, signal.SIGTERM}


def helper_names():
    if not _HELPER_NAMES:
        text = OLD.with_name('diff-snapshot.sh').read_text(encoding='utf-8')
        found = set(re.findall(r'(?m)(?:^|[\s;({])([A-Za-z_]\w*)(?:\[[^\]\n]*\])?\+?=', text)) | set(script_names())
        for words in re.findall(r'\blocal\s+(?:-\w+\s+)*([^;#\n]*)', text):
            found |= set(re.findall(r'(?:^|\s)([A-Za-z_]\w*)(?=[\s=]|$)', words))
        _HELPER_NAMES.update(os.fsencode(n) for n in {*found, 'SHLVL', '_', 'LINENO'} if not HELPER_KEEP.match(n))
    return _HELPER_NAMES


def of_helper(env):
    """git に渡す環境を作るための起動か(TMPDIR が作業フォルダになっている)。"""
    return any(e.startswith(b'TMPDIR=') and re.search(rb'/\.work(?:-\w{6})?$', e) for e in env)


def same_helper(env, fds):
    """git に渡す環境を作る git(TMPDIR が .work)の、旧版と Rust の作りの違いだけをそろえる。
    旧版は隣の diff-snapshot.sh を子の bash で流し、timeout から git を起動して、設定の一覧をファイルで受ける。Rust は
    同じプロセスの中で作り、パイプで受ける。比べない物は、bash が決める変数(SHLVL・_・LINENO)と、2 つのスクリプトが
    代入する変数と同じ名前、timeout が既定へ戻す信号の無視(HELPER_SIGNALS)だけ。ほかの項目(GIT_ で始まる変数など)は比べる。"""
    if not of_helper(env):
        return env, fds, False
    names = helper_names()
    env = [e for e in env if e.split(b'=', 1)[0] not in names]
    kind, flags, _, target = fds.get(1, ('', 0, None, b''))
    if (kind == 'file' and flags & ~LARGEFILE == os.O_WRONLY and HELPER_FILE.search(target)) \
            or (kind == 'fifo' and flags == os.O_WRONLY and target == b'pipe'):
        fds = {**fds, 1: ('helper', 0, None, b'')}
    return env, fds, True


def normalize_launches(records, run, world):
    """観測器の記録を比べる形にする。`cp -L` は外して数を返す。"""
    base = os.fsencode(str(world.base))
    names = []
    if run.state:
        names.append(os.fsencode(os.path.basename(run.state)))
        names.append(b'owner-' + names[0][len(b'guard-'):])

    ids = run_ids(run)

    def norm(value):
        value = value.replace(base, b'$BASE')
        value = re.sub(rb'/out-(old|new)-', b'/out-<side>-', value)
        value = GUARD.sub(rb'\1<guard>', value)
        value = OWNER.sub(rb'\1<owner>', value)
        for raw, label in ids:
            value = value.replace(raw, label)
        value = PIPE.sub(b'pipe', value)

        def stream(match):
            if int(match.group(2)) != run.pid:
                raise Mismatch(f'FIFO の名前の pid {match.group(2)!r} が、その実行の pid {run.pid} と違う')
            return match.group(1) + b'<pid>'
        return STREAM.sub(stream, value)

    out = []
    skipped = 0
    for r in records:
        argv = [norm(a) for a in r['argv']]
        check_site(r['tool'], argv)
        if r['tool'] == 'cp' and argv[1:2] == [b'-L']:
            skipped += 1
            continue
        env = []
        for e in r['env']:
            m = EPOCH.match(e)
            if m:
                ok = re.fullmatch(rb'\d+', m.group(2)) if m.group(1) == b'EPOCHSECONDS' else \
                    re.fullmatch(rb'\d+\.\d{6}', m.group(2))
                if not ok or abs(float(m.group(2)) - time.time()) > 3600:
                    raise Mismatch(f'{m.group(1)!r} の値の形か範囲が違う: {m.group(2)!r}')
                env.append(m.group(1) + b'=<time>')
                continue
            env.append(norm(e))
        fds = {k: (v['kind'], v['flags'], v['pos'], norm(v['target'] or b''))
               for k, v in sorted(r['fds'].items())}
        # 旧版は git の出力を普通のパイプで、Rust は名前つきパイプで受ける(#596)。fd 1 の、パイプの名前と、名前で開くと
        # 付く O_LARGEFILE だけをそろえる。種類・ほかの開き方・位置は比べる。
        if 1 in fds and fds[1][0] == 'fifo' and STREAM_PIPE.search(fds[1][3]):
            fds[1] = ('fifo', fds[1][1] & ~LARGEFILE, fds[1][2], b'pipe')
        env, fds, helper = same_helper(env, fds)
        out.append({'tool': r['tool'], 'argv': argv, 'env': sorted(env), 'cwd': norm(r.get('cwd') or b''),
                    'fds': fds, 'sigblk': r['sigblk'],
                    'sigign': tuple(s for s in r['sigign'] if not (helper and s in HELPER_SIGNALS)), 'umask': r['umask'],
                    'exe': norm(r.get('exe') or b'')})
    return out, skipped


def side_env(world, extra=None, drop=()):
    env = {'HOME': str(world.home), 'XDG_STATE_HOME': str(world.xdg),
           'PATH': os.pathsep.join([*world.path_prefix, os.environ.get('PATH', '/usr/bin:/bin')]),
           'LANG': 'C.UTF-8'}
    env.update(world.env)
    if extra:
        env.update(extra)
    for name in drop:
        env.pop(name, None)
    return [f'{k}={v}'.encode() if isinstance(v, str) else k.encode() + b'=' + v for k, v in env.items()]


def run_take(world, legacy, observer, *, env_entries, argv=None, stdout='pipe', stderr='pipe', preexec=None,
             during=None, timeout=120, wrapper=(), stop_at=()):
    observer.reset()
    if stop_at:
        observer.stop_at(*stop_at)      # 起動の前に書く(後で書くと、1 番目の起動が先に通り過ぎうる)
    if legacy:
        program, argv0, prefix = A.old_command()
    else:
        program, argv0, prefix = FIXTURE, str(FIXTURE), list(A.PREFIX)
    args = prefix + (argv if argv is not None else ['take', '--cwd', str(world.cwd), '--task-md', world.task])
    args = [os.fsencode(a) if isinstance(a, str) else a for a in args]
    pid_box = {}
    hang = []

    def stop_hung(process):
        # 止める前に、どこで止まったかを控える(#589。合否は変えない)。during の例外でも呼ばれる。
        hang.append(hang_report.report(process.pid))
        hang.append(last_launches(observer))
        kill_group(process)

    def during_wrap(process):
        pid_box['pid'] = process.pid
        if during is not None:
            during(process)

    def session(preexec=preexec):
        # take をそれぞれ新しいセッション(プロセスグループ)で起動し、後始末は群ごと止める(子の git・cp・観測器を
        # 残さない)。比べる出力は変わらない(旧版の bash は対話でなく、ジョブ制御も端末も使わない)。
        os.setsid()
        if preexec is not None:
            preexec()
    try:
        result = A.launch(program, argv0, args, env_entries, cwd=str(world.cwd), stdout=stdout, stderr=stderr,
                          base=str(world.base), timeout=timeout, preexec=session, during=during_wrap, wrapper=wrapper,
                          stop=stop_hung, label='old' if legacy else 'new')
    except (Mismatch, OBS.ObserverError) as error:      # during の失敗(起動を待っても来ない、など)にも足す
        raise type(error)('\n'.join([str(error), *hang])) from error
    finally:
        stop_group(pid_box.get('pid'))
    if result.timed_out:
        raise Mismatch(f'{"旧版" if legacy else "Rust"} の take が時間切れになった\n' + '\n'.join(hang))
    result = A.normalize(result, legacy)
    state = state_of(result)
    return Run(result, pid_box.get('pid', -1), observer.records(), state, record_tree(state, world.xattr),
               read_mark(state))


def last_launches(observer, count=3):
    """観測器が受けた起動の数と、最後の数回の argv(止まった所の手前を示す)。読めなければ、その理由を書く。
    compare の比較器の Watch は、git と cp を別々に数えるので、cp の分(copies)も続けて書く。"""
    try:
        lists = [('起動', observer.records())]
        if hasattr(observer, 'copies'):
            lists = [(' git の起動', lists[0][1]), (' cp の起動', observer.copies())]
        out = []
        for name, records in lists:
            lines = [' '.join(readable_arg(a) for a in record['argv']) for record in records[-count:]]
            out += [f'観測器が受けた{name}: {len(records)} 回。最後の {len(lines)} 回:', *lines]
        return '\n'.join(out)
    except Exception as error:  # noqa: BLE001  記録の失敗で、元の不合格を隠さない
        return f'(観測器の記録を読めない: {type(error).__name__}: {error})'


def readable_arg(value):
    return value.decode('utf-8', 'backslashreplace') if isinstance(value, bytes) else str(value)


def kill_group(process):
    """時間切れと例外のとき、出力を集める前に take の群ごと止める(パイプを持つ孫が残ると、集める所で戻らない)。
    ここでは回収しない(終了値は Popen が読む)。残っていないことは、後の stop_group が確かめる。"""
    try:
        support_proc.signal_group(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def stop_group(pgid):
    """take の群(take とその子)を止めて、残っていないことを共通の補助で確かめる。容器では比較器が pid 1 なので、
    親の終わった子(裏のサブシェルの git など)はこのプロセスへ付け替わる。その群の終わった子は、ここで回収する
    (回収しないと終わった子が群に残り、信号 0 が通り続ける)。"""
    if not pgid:
        return

    def reap():
        while True:
            try:
                pid, _ = os.waitpid(-pgid, os.WNOHANG)
            except ChildProcessError:
                return
            if pid == 0:
                return
    reap()
    gone, seen = support_proc.group_gone(pgid, wait=0, reap=reap)
    if gone:
        return
    try:
        support_proc.signal_group(pgid, signal.SIGKILL, reap=reap)
    except ProcessLookupError:
        return
    deadline = time.monotonic() + 10
    while not gone and time.monotonic() < deadline:
        reap()
        gone, seen = support_proc.group_gone(pgid, wait=0, reap=reap)
        if not gone:
            support_proc.wait_state(pgid, lambda s: s in support_proc.DEAD_STATES, 0.05)
    if not gone:
        raise Mismatch(f'take の群 {pgid} が残った({seen})')


def mask_copies(run):
    """bash の知らせの行の番号のうち、観測器が受けた `cp` の番号だけを伏せる。"""
    err = run.result.stderr
    for record in run.records:
        if record['tool'] == 'cp':
            err = MIDWAY.mask_notice(err, record['pid'])
    run.result = dataclasses.replace(run.result, stderr=err)


def text_of(result, run):
    out, err = result.stdout, result.stderr
    out = OWNER.sub(rb'\1<owner>', GUARD.sub(rb'\1<guard>', out))
    err = OWNER.sub(rb'\1<owner>', GUARD.sub(rb'\1<guard>', err))
    if run.state:
        name = os.fsencode(os.path.basename(run.state))
        mark = b'owner-' + name[len(b'guard-'):]
        out = out.replace(name, b'<guard>').replace(mark, b'<owner>')
        err = err.replace(name, b'<guard>').replace(mark, b'<owner>')
    return out, err


LEVEL_WARNING = re.compile(rb'(?m)^\S*bash: warning: shell level \(1000\) too high, resetting to 1\n')


def without_level_warning(text, records, problems):
    """SHLVL=998 の起動だけ、旧版の stderr から、git に渡す環境を作る子の bash が自分で出す警告の行を外す
    (bash 自身の行は再現しない。2026-11-11 22:31 の決定)。"""
    if not any(b'SHLVL=999' in r['env'] for r in records):
        return text
    out, count = LEVEL_WARNING.subn(b'', text)
    if not count:
        problems.append('SHLVL=998 なのに、旧版の子の bash の警告が無い')
    return out


def compare_runs(old, new, world, problems, *, launches=True):
    if old.result.code != new.result.code:
        problems.append(f'終了値: 旧版 {old.result.code} / Rust {new.result.code}')
    old_out, old_err = text_of(old.result, old)
    new_out, new_err = text_of(new.result, new)
    old_err = without_level_warning(old_err, new.records, problems)
    if old_out != new_out:
        problems.append(f'stdout: 旧版 {old_out!r} / Rust {new_out!r}')
    if old_err != new_err:
        problems.append(f'stderr: 旧版 {old_err!r} / Rust {new_err!r}')
    for name in sorted(set(old.tree) | set(new.tree)):
        if old.tree.get(name) != new.tree.get(name):
            problems.append(f'記録の {name!r}: 旧版 {A.clip(repr(old.tree.get(name)))} / Rust {A.clip(repr(new.tree.get(name)))}')
    if old.mark != new.mark:
        problems.append(f'所属の印: 旧版 {old.mark!r} / Rust {new.mark!r}')
    skipped = 0
    try:
        old_l, skipped = normalize_launches(old.records, old, world)
        new_l, extra = normalize_launches(new.records, new, world)
    except Mismatch as error:   # 起動の場所の表に無い起動・FIFO の名前の pid の違い
        problems.append(str(error))
        return skipped
    if launches:
        if extra:
            problems.append(f'Rust が cp -L を {extra} 回起動した')
        for index in range(max(len(old_l), len(new_l))):
            a = old_l[index] if index < len(old_l) else None
            b = new_l[index] if index < len(new_l) else None
            if a == b:
                continue
            if a is None or b is None:
                problems.append(f'起動 {index}: 旧版 {a and a["argv"]} / Rust {b and b["argv"]}')
                continue
            for key in a:
                if a[key] != b[key]:
                    if key == 'env':
                        sa, sb = set(a['env']), set(b['env'])
                        problems.append(f'起動 {index} {a["argv"][-2:]} の環境: 旧版だけ {sorted(sa - sb)} / Rust だけ {sorted(sb - sa)}')
                    else:
                        problems.append(f'起動 {index} {a["argv"][-2:]} の {key}: 旧版 {a[key]} / Rust {b[key]}')
    return skipped


def state_places(world):
    """この配置で置き場になりうるフォルダ。旧版の候補の順(implement-guard.sh:619)で、XDG_STATE_HOME・
    HOME の .local/state・HOME の .cache の下。"""
    return (world.xdg / 'dev-workflow', world.home / '.local/state/dev-workflow', world.home / '.cache/dev-workflow')


def place_entries(world):
    """置き場に在る全部の物(名前・種類・mode)。記録と印の名前の 6 文字は伏せる。"""
    out = []
    for index, place in enumerate(state_places(world)):
        if not os.path.lexists(place):
            continue
        out.append((index, b'.', *entry_kind(place)))
        if place.is_symlink():
            continue
        top = os.fsencode(str(place))
        for folder, dirs, files in os.walk(top):
            for name in dirs + files:
                full = os.path.join(folder, name)
                rel = PLACE_NAME.sub(rb'\1-<name>', os.path.relpath(full, top))
                out.append((index, rel, *entry_kind(full)))
    return sorted(out)


PLACE_NAME = re.compile(rb'^(guard|owner)-[A-Za-z0-9]{6}(?=/|$)')


def entry_kind(path):
    info = os.lstat(path)
    return stat.S_IFMT(info.st_mode), stat.S_IMODE(info.st_mode)


def judge_places(old, new, problems, compare=True):
    """終わった後の置き場が、旧版と Rust で同じこと。失敗した側には、置き場のほかに何も(作りかけの記録・.work・
    一時の印・印が)残っていないこと。"""
    if compare and old.places != new.places:
        problems.append(f'置き場に残った物: 旧版だけ {sorted(set(old.places) - set(new.places))[:8]} / '
                        f'Rust だけ {sorted(set(new.places) - set(old.places))[:8]}')
    for label, run in (('旧版', old), ('Rust', new)):
        left = [entry for entry in run.places if entry[1] != b'.']
        if run.result.code != 0 and left:
            problems.append(f'{label}が失敗した(終了値 {run.result.code})のに、置き場に物が残った: {left[:8]}')


def remove_record(run):
    if run.state and os.path.isdir(run.state):
        A.make_writable(run.state)
        shutil.rmtree(run.state)
    if run.state and os.path.lexists(mark_path(run.state)):
        os.unlink(mark_path(run.state))


# ---- ケース ----

@dataclasses.dataclass
class Case:
    group: str
    label: str
    build: object
    env: dict = dataclasses.field(default_factory=dict)
    drop: tuple = ()
    argv: object = None        # World → list
    stdout: str = 'pipe'
    stderr: str = 'pipe'
    check: object = None       # (Case, World, old, new, problems) → None(追加の確かめ)
    fake_git: str = ''         # 偽の git の動き(空なら本物)
    fake_cp: str = ''
    preexec: object = None
    mac_skip: str = ''
    rust_only: bool = False    # Rust の結果だけを確かめる(check が確かめる)
    old_first: bool = True
    fixed_base: str = ''      # 空でなければ、この名前の置き場で流す(予算の境目は配置のパスの長さで変わる)
    wrapper: tuple = ()        # 起動器の前に置く命令(呼出元が fd を開いた起動など)
    strace: bool = False       # wrapper が strace を使う(無いか使えなければ未実施。--require-strace なら失敗)
    observe: bool = True       # 偽なら観測器を PATH に置かない(PATH の先頭の git そのものを起動させる)


FAKE_GIT = r'''#!/bin/sh
# 偽の git: 決めた起動だけを変え、ほかは本物へ渡す。
real='{real}'
case "{mode}:$*" in
  gitfail-diff:*" diff "*) echo "fatal: injected diff failure" >&2; exit 128 ;;
  gitfail-status:*" status "*) echo "fatal: status broke" >&2; exit 128 ;;
  gitfail-ls-other:*" ls-files -o "*) exit 1 ;;
  gitfail-for-each-ref:*" for-each-ref "*) exit 1 ;;
  system-var:*" var GIT_CONFIG_SYSTEM") exit 1 ;;
  applegit:*" version") echo "git version 2.39.5 (Apple Git-154)"; exit 0 ;;
  applegit:*" --man-path") echo "relative/man"; exit 0 ;;
  applegit-ok:*" version") echo "git version 2.39.5 (Apple Git-154)"; exit 0 ;;
  applegit-ok:*" --man-path") echo "/usr/share/man"; exit 0 ;;
  unknown-file:*" --show-origin "*) "$real" "$@"; rc=$?; printf 'file:/nowhere/a\tb.cfg\0core.k\0'; exit $rc ;;
  toplevel-gone:*" rev-parse --show-toplevel") echo /nowhere/missing/top; exit 0 ;;
  nul-common-dir:*" --git-common-dir"|nul-toplevel:*" --show-toplevel"|nul-type:*" cat-file -t "*|nul-size:*" cat-file -s "*|nul-head:*" --quiet HEAD"|nul-format:*" --git-dir="*" --is-bare-repository"|nul-nosystem:*" --get config.guard.bool")
    "$real" "$@"; rc=$?; printf 'a\0\n'; exit $rc ;;
  unknown-kind:*" --show-origin "*) "$real" "$@"; rc=$?; printf 'weird:x\0core.k\0'; exit $rc ;;
esac
exec "$real" "$@"
'''


def make_observer(base, fake_git='', fake_cp=''):
    real = {}
    if fake_git:
        path = Path(base) / 'fakegit'
        path.write_text(FAKE_GIT.format(real=OBS.real_tool('git'), mode=fake_git))
        path.chmod(0o755)
        real['git'] = str(path)
    if fake_cp:
        path = Path(base) / 'fakecp'
        what, _, name = fake_cp.partition(':')      # 'fail' か、'<先の名前の形>:<信号>'
        act = f'-a:{what}) kill -{name} $$' if name else '-a:*) exit 1'
        path.write_text(f'#!/bin/sh\ncase "$1:$4" in {act} ;; esac\nexec \'' + OBS.real_tool('cp') + '\' "$@"\n')
        path.chmod(0o755)
        real['cp'] = str(path)
    return OBS.Observer(Path(base) / 'observer', real=real)


REQUIRE_STRACE = False
_STRACE = {}


def strace_works():
    """strace が在り、子を ptrace できるか(1 回だけ確かめる)。"""
    if 'works' not in _STRACE:
        strace = shutil.which('strace')
        _STRACE['works'] = LINUX and strace is not None and subprocess.run(
            [strace, '-o', '/dev/null', 'true'], capture_output=True, timeout=60).returncode == 0
    return _STRACE['works']


def without_strace(name, outcome):
    """strace の要る確かめを流せないときの記録(成功に数えない)。"""
    if REQUIRE_STRACE:
        outcome.failures.append(f'{name}: strace が無いか使えない(--require-strace)')
    else:
        outcome.not_run.append(f'{name}(strace が無いか使えない)')


def run_case(case, root, outcome):
    if case.strace and not strace_works():
        without_strace(f'{case.group}/{case.label}', outcome)
        return
    base = Path(root) / (case.fixed_base or f'case-{outcome.count + len(outcome.failures)}')
    base.mkdir(parents=True)
    started = time.monotonic()
    try:
        # take は記録に効く物を変えない(write-tree が足すオブジェクトは 2 回目の結果を変えない)ので、同じ配置で
        # 続けて流す(写すと番号が変わり、config-origins.txt の node の行が違ってしまう)。
        world = case.build(base / 'w')
        observer = make_observer(base, case.fake_git, case.fake_cp)
        if case.observe:
            world.path_prefix = [str(observer.bin)] + world.path_prefix
        env = side_env(world, case.env, case.drop)
        argv = case.argv(world) if case.argv else None
        order = (True, False) if case.old_first else (False, True)
        runs = {}
        for legacy in order:
            runs[legacy] = run_take(world, legacy, observer, env_entries=env, argv=argv, stdout=case.stdout,
                                    stderr=case.stderr, preexec=case.preexec, wrapper=case.wrapper)
            # 置き場(dev-workflow)に在る物を控えてから消して、2 回目も同じ経路で解決させる(記録の中身は読み終えた)。
            runs[legacy].ids = run_ids(runs[legacy])
            if case.fake_cp:
                mask_copies(runs[legacy])
            runs[legacy].places = place_entries(world)
            for place in state_places(world):
                if place.exists() and not place.is_symlink():
                    A.make_writable(place)
                    shutil.rmtree(place)
        old, new = runs[True], runs[False]
        problems = []
        if case.group == '記録' and (old.result.code != 0 or not old.records):
            problems.append(f'記録の群の旧版の take が記録を作らなかった(終了値 {old.result.code}・起動 {len(old.records)} 件): '
                            f'{old.result.stderr[:300]!r}')
        judge_places(old, new, problems, compare=not case.rust_only)
        if case.rust_only:
            case.check(case, world, old, new, problems)
        else:
            skipped = compare_runs(old, new, world, problems)
            outcome.skipped_cp += skipped
            if case.check is not None:
                case.check(case, world, old, new, problems)
        if problems:
            raise Mismatch('; '.join(problems[:12]))
        if case.rust_only:
            outcome.checked += 1
        else:
            outcome.count += 1
    except Exception as error:  # noqa: BLE001 - 1 件の失敗で残りを止めない。
        outcome.failures.append(f'{case.group}/{case.label}: {type(error).__name__}: {error}')
    finally:
        outcome.seconds += time.monotonic() - started
        if base.exists():
            A.make_writable(base)
            shutil.rmtree(base, ignore_errors=True)


@dataclasses.dataclass
class Outcome:
    count: int = 0
    kind: str = 'compare'      # compare: 旧版と比べた / self: それ以外で確かめた(Rust の記録の自己整合など)
    checked: int = 0           # 旧版と比べる群の中で、Rust の側だけを確かめた件数(rust_only のケース)
    failures: list = dataclasses.field(default_factory=list)
    skipped_cp: int = 0
    seconds: float = 0.0
    not_run: list = dataclasses.field(default_factory=list)


def group_record():
    cases = [Case('記録', label, build) for label, build in RECORD_LAYOUTS.items()]
    cases.append(Case('記録', '清潔(Rust が先)', layout_clean, old_first=False))
    cases.append(Case('記録', '下のリポジトリ(Rust が先)', layout_submodule, old_first=False))
    for case in cases:
        if case.label == '日本語と改行と制御文字の名前':
            case.mac_skip = 'UTF-8 でない名前'
        if case.label.startswith('hooks の下のフォルダが r だけ'):
            case.mac_skip = 'BSD の find は、lstat できない名前の扱いが GNU と違いうる'
        if case.label.startswith('hooks '):
            case.check = check_hooks_find_error
    return cases


def check_hooks_find_error(case, world, old, new, problems):
    """旧版で find の失敗の文が 1 行出ていること(配置が狙った場面を起こしたこと)。"""
    _ = (world, new)
    want = 0 if case.label.endswith('(中はファイル)') else 1
    if old.result.stderr.count(HOOKS_FIND_ERR) != want:
        problems.append(f'旧版の find の失敗の文が {want} 行でない: {old.result.stderr[:300]!r}')


def big_untracked(count):
    def build(base):
        names = tuple(f'n{i:05d}'.encode() for i in range(count))
        return new_world(base, untracked=names)
    return build


def sparse_untracked(size):
    def build(base):
        w = new_world(base)
        with open(w.repo / 'big.bin', 'wb') as f:
            f.truncate(size)
        return w
    return build


def with_change(build, change):
    def wrapped(base):
        w = build(base)
        change(w)
        return w
    return wrapped


def layout_worktree_elsewhere(base):
    w = new_world(base)
    (w.base / 'elsewhere').mkdir()
    git(w.repo, 'config', 'core.worktree', str(w.base / 'elsewhere'))
    return w


def check_nul_warning(line):
    def check(_case, _world, old, _new, problems):
        if b'line %d: warning: command substitution: ignored null byte in input' % line not in old.result.stderr:
            problems.append(f'旧版の NUL の警告が、行 {line} で出ていない: {old.result.stderr[:300]!r}')
    return check


def check_killed_copy(name, line):
    """旧版で、`cp -a` の知らせが、信号ごとの形で出たこと。"""
    word = signal.strsignal(getattr(signal, f'SIG{name}')).encode()

    def check(_case, _world, old, _new, problems):
        full = b'line %d: <pid> %s ' % (line, word) in old.result.stderr
        bare = re.search(rb'^%s$' % word, old.result.stderr, flags=re.M) is not None
        if (full, bare) != (name in ('KILL', 'SEGV'), name in ('TERM', 'HUP')):
            problems.append(f'旧版の cp の知らせが、決めた形でない: {old.result.stderr[:400]!r}')
    return check


def check_not_git(reason):
    """旧版が、狙った理由の not-git(30)で止まったこと。"""
    def check(case, world, old, new, problems):
        if old.result.code != 30 or f'ERROR [not-git] {reason}'.encode() not in old.result.stderr:
            problems.append(f'旧版が not-git の「{reason}」で止まらない: {old.result.code} {old.result.stderr[:300]!r}')
    return check


def check_unknown_file(case, world, old, new, problems):
    """旧版が、出典の理由 unknown-file(20)で止まったこと。"""
    if old.result.code != 20 or '保持候補に無い設定ファイルを Git が読む: '.encode() not in old.result.stderr:
        problems.append(f'旧版が unknown-file で止まらない: {old.result.code} {old.result.stderr[:300]!r}')


def group_failure():
    cases = []
    add = lambda label, build=layout_clean, **kw: cases.append(Case('失敗', label, build, **kw))
    add('--cwd が無い', argv=lambda w: ['take', '--cwd', str(w.base / 'nowhere'), '--task-md', 't.md'])
    add('not-git: Git のリポジトリの外', argv=lambda w: ['take', '--cwd', str(w.home), '--task-md', 't.md'])
    add('not-git: 設定の構文の誤り', with_change(layout_clean, lambda w: (w.repo / '.git/config').open('ab').write(b'[broken\n')))
    add('not-git: toplevel が --cwd を含まない(core.worktree が別の場所)', layout_worktree_elsewhere,
        check=check_not_git('解決した toplevel が --cwd を含まない'))
    add('not-git: toplevel の物理パスを解決できない(git が無い場所を返す)', fake_git='toplevel-gone',
        check=check_not_git('toplevel の物理パスを解決できない'))
    add('置き場: 候補が無い', env={'XDG_STATE_HOME': 'relative'}, drop=('HOME',))
    add('置き場: /tmp の下だけ', env={'XDG_STATE_HOME': '/tmp/s3ib-not-used', 'HOME': '/tmp'})
    if LINUX:
        add('置き場: mktemp が作れない', with_change(layout_clean, lambda w: (w.xdg / 'dev-workflow').symlink_to('/proc/1')))
    add('タスク MD: 親が無い', argv=lambda w: ['take', '--cwd', str(w.repo), '--task-md', 'no/dir/t.md'])
    add('タスク MD: 無い', argv=lambda w: ['take', '--cwd', str(w.repo), '--task-md', 'nodir/t.md'])
    add('タスク MD: リンク切れ', with_change(layout_clean, lambda w: (w.repo / 'task/dead.md').symlink_to('none')),
        argv=lambda w: ['take', '--cwd', str(w.repo), '--task-md', 'task/dead.md'])
    add('タスク MD: フォルダ', argv=lambda w: ['take', '--cwd', str(w.repo), '--task-md', 'task'])
    add('タスク MD: 読めない', with_change(layout_clean, lambda w: (w.repo / 'task/t.md').chmod(0)))
    add('タスク MD: 退避の cp が失敗する', fake_cp='fail')
    for name in ('KILL', 'SEGV', 'TERM', 'HUP', 'INT', 'PIPE'):
        for what, line in (('*/taskmd-body', 2610), ('*/files/*', 2258)):
            add(f'退避の cp({what})が SIG{name} で終わる', MIDWAY.layout_every_git(sys.modules[__name__]), fake_cp=f'{what}:{name}',
                preexec=MIDWAY.core_limit(1), check=check_killed_copy(name, line), mac_skip='信号の知らせの文')
    add('unmerged', layout_unmerged)
    add('上限: 2,000 件(通る)', big_untracked(1997))
    add('上限: 2,001 件', big_untracked(1998))
    add('上限: 200 MiB(通る)', sparse_untracked(209715200 - 30))
    add('上限: 200 MiB + 1', sparse_untracked(209715200 - 29))
    add('設定の出典: system-var', fake_git='system-var')
    add('設定の出典: apple-layout', fake_git='applegit')
    add('設定の出典: unknown-kind', fake_git='unknown-kind')
    add('設定の出典: unknown-file', fake_git='unknown-file', check=check_unknown_file)
    add('設定の出典: 理由なし(GIT_CONFIG_COUNT)', env={'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'core.abbrev',
                                                      'GIT_CONFIG_VALUE_0': '9'})
    add('設定の出典: 理由なし(GIT_CONFIG_PARAMETERS)', env={'GIT_CONFIG_PARAMETERS': "'core.abbrev'='9'"})
    # git の出力に NUL が混ざると、bash はコマンド置換ごとに警告を 1 行出す。行番号は、置換の場所で決まる
    for mode, build, line in (('nul-common-dir', layout_clean, 503), ('nul-toplevel', layout_clean, 503),
                              ('nul-type', MIDWAY.layout_module_in_index(sys.modules[__name__]), 1186),
                              ('nul-size', MIDWAY.layout_module_in_index(sys.modules[__name__]), 1188),
                              ('nul-head', layout_clean, 1235), ('nul-format', layout_submodule, 1377)):
        add(f'git の出力の NUL: {mode}', build, fake_git=mode, check=check_nul_warning(line))
    add('git の出力の NUL: nul-nosystem', fake_git='nul-nosystem', env={'GIT_CONFIG_NOSYSTEM': '1'}, check=check_nul_warning(1865))
    add('gitfail: diff', fake_git='gitfail-diff')
    add('gitfail: status', fake_git='gitfail-status')
    add('gitfail: ls-files -o', fake_git='gitfail-ls-other')
    add('gitfail: for-each-ref', fake_git='gitfail-for-each-ref')
    add('相対の TMPDIR', env={'TMPDIR': 'rel'})
    add('GIT_CONFIG_NOSYSTEM=1', env={'GIT_CONFIG_NOSYSTEM': '1'})
    add('GIT_CONFIG_NOSYSTEM=false', env={'GIT_CONFIG_NOSYSTEM': 'false'})
    add('GIT_CONFIG_GLOBAL=/dev/null', env={'GIT_CONFIG_GLOBAL': '/dev/null'})
    add('GIT_CONFIG_SYSTEM=/dev/null', env={'GIT_CONFIG_SYSTEM': '/dev/null'})
    # 書いた印の確かめ(:2578): link のシステムコールを、何もせずに成功を返す形に差し替える(印の名前に物が無い)
    add('書いた印を確かめられない(link が何も作らずに成功する)', wrapper=LINK_DOES_NOTHING, strace=True,
        check=check_mark_dropped, mac_skip='strace が無い')
    return cases


# -D: strace を孫にして、起動する物を比較器の直接の子のままにする(pid で FIFO の名前と群を見分けるため)。
# arm64 には link が無い(`?` は、その機械に無い名前を誤りにしない印)。
LINK_DOES_NOTHING = ('strace', '-D', '-f', '-qq', '-o', '/dev/null', '-e', 'trace=?link,linkat',
                     '-e', 'inject=?link,linkat:retval=0')


def check_mark_dropped(case, world, old, new, problems):
    """旧版が書いた印を捨てていること(差し替えが効いたこと)。"""
    _ = (case, world, new)
    if old.result.code != 0 or b'OWNER_MARK=no\n' not in old.result.stdout \
            or '書いた印を確かめられない'.encode() not in old.result.stderr:
        problems.append(f'旧版が印を捨てていない: {old.result.code} {old.result.stdout[-80:]!r} {old.result.stderr[:300]!r}')


# ---- 設定の出典(selftest の M 節・N 節の配置と予算の境目) ----

def with_files(build, files, config=b'', env=None):
    """配置に設定のファイルを足す。files は base からの相対パス → 中身(中身の {base} は配置のパスに置き換える)。"""
    def make(base):
        w = build(base)
        root = os.fsencode(str(w.base))
        for rel, body in files.items():
            target = w.base / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(body.replace(b'{base}', root))
        if config:
            with open(w.repo / '.git/config', 'ab') as f:
                f.write(config.replace(b'{base}', root))
        for name, value in (env or {}).items():
            w.env[name] = value.replace('{base}', str(w.base))
        return w
    return make


def layout_two_submodules(base):
    w = layout_submodule(base)
    src = w.base / 'subsrc'
    git(w.repo, '-c', 'protocol.file.allow=always', 'submodule', 'add', '-q', '../subsrc', 'sub2')
    git(w.repo, 'commit', '-q', '-m', 'sub2')
    with open(w.repo / '.gitmodules', 'ab') as f:
        f.write(b'[submodule "ghost"]\n\tpath = ghost\n\turl = ./nowhere\n')
    return w


def layout_include_relative_link(base):
    w = new_world(base)
    (w.base / 'real').mkdir()
    (w.base / 'real/a.cfg').write_bytes(b'[include]\n\tpath = ../real/b.cfg\n')
    (w.base / 'real/b.cfg').write_bytes(b'[core]\n\tabbrev = 19\n')
    (w.base / 'via').symlink_to('real')
    with open(w.repo / '.git/config', 'ab') as f:
        f.write(b'[include]\n\tpath = ' + os.fsencode(w.base / 'via/a.cfg') + b'\n')
    return w


def layout_worktree_include(base):
    w = layout_worktree_config(base)
    (w.base / 'wt-inc.cfg').write_bytes(b'[core]\n\tabbrev = 20\n')
    git(w.repo, 'config', '--worktree', 'include.path', str(w.base / 'wt-inc.cfg'))
    return w


def layout_big_config(size):
    """include で読む設定のファイルを size バイトにする(1 ファイルの上限の境目)。"""
    def make(base):
        w = new_world(base)
        (w.base / 'big.cfg').write_bytes(b'#' + b'x' * (size - 2) + b'\n')
        with open(w.repo / '.git/config', 'ab') as f:
            f.write(b'[include]\n\tpath = ' + os.fsencode(w.base / 'big.cfg') + b'\n')
        return w
    return make


def layout_sub_no_head(base):
    """gitlink の先が、コミットの無い下のリポジトリ(:1475 の hash-object の予約に当たる)。"""
    w = new_world(base)
    git(w.repo, 'init', '-q', '-b', 'main', 'sub')
    (w.repo / 'sub/x').write_bytes(b'x\n')
    oid = git(w.repo, 'rev-parse', 'HEAD').decode().strip()
    git(w.repo, 'update-index', '--add', '--cacheinfo', f'160000,{oid},sub')
    return w


# 予算の境目。collect_git の途中(予約の表の各地点)と enumerate_untracked の予約を、旧版の呼ぶ順に並べた行。
# 配置 → (作り方, collect_git の始まりからの予約の行の列, 境目を見る行〈列の中の番号〉, 最後まで通ったときの終了値)
# 2132 と 2251 は git に渡す環境の作成と作り直し(1 つの予約に 4 回分)、1470 と 1486 は下のリポジトリの分(1 回ずつ 4 つの予約)。
_HEAD = (2132, 2139, 2149, 2154, 2159)
_META = (2175, 2182, 2108, 2108, 2108, 2020)
_SUB_BEFORE = (1470,) * 4
_SUB_AFTER = (1486,) * 4
_CLEAN = (*_HEAD, *_META, 2210, 2216, 2223, 2241, 2251)
_NO_HEAD = (*_HEAD, *_META, 2208, 2210, 2216, 2223, 2241, 2251)
_STASH = (*_HEAD, *_META, 2210, 2216, 2223, 2227, 2241, 2251)
_SUB = (*_HEAD, *_META, 2210, 2216, 2223, *_SUB_BEFORE, 1478, 1482, *_SUB_AFTER, 2241, 2251)
_SUB_NO_HEAD = (*_HEAD, *_META, 2210, 2216, 2223, *_SUB_BEFORE, 1475, 1478, 1482, *_SUB_AFTER, 2241, 2251)
BUDGET_LAYOUTS = {
    '清潔': (layout_clean, _CLEAN, tuple(range(len(_CLEAN))), 0),
    'HEAD 無し': (layout_no_head, _NO_HEAD, (_NO_HEAD.index(2208),), 0),
    'stash 有り': (layout_stash, _STASH, (_STASH.index(2227),), 0),
    # write-tree が失敗する(:2163 の ls-files -u の予約が最後。通れば unmerged の 30)
    'unmerged': (layout_unmerged, (*_HEAD, 2163), (len(_HEAD),), 30),
    '下のリポジトリ': (layout_submodule, _SUB, (_SUB.index(1470), _SUB.index(1478) - 1, _SUB.index(1478), _SUB.index(1482),
                                               _SUB.index(1486), _SUB.index(2241) - 1), 0),
    'HEAD の無い下のリポジトリ': (layout_sub_no_head, _SUB_NO_HEAD, (_SUB_NO_HEAD.index(1475),), 0),
}
BUDGET_LIMIT = 200 * 1024 * 1024
_BUDGET = {}
_TRACE = re.compile(r'^\++(\d+): (.*)$')


def layout_budget(base, pad, build=layout_clean):
    w = build(base)
    inc = w.base / 'pad.cfg'
    inc.write_bytes(b'[core]\n\tabbrev = 12\n#' + b'x' * pad + b'\n')
    with open(w.repo / '.git/config', 'ab') as f:
        # 2020 行の予約(設定ファイル 1 つの大きさ)が、pad の 1 バイトごとの増え方より大きくなるようにする
        f.write(b'[include]\n\tpath = ' + os.fsencode(inc) + b'\n#' + b'x' * 2000 + b'\n')
    return w


def traced_reserves(base, pad, memo, build):
    """旧版を bash -x で流し、予約(CONFIG_READ_BYTES への代入)ごとに (呼んだ行, 累計) の列を返す。"""
    if pad in memo:
        return memo[pad]
    if base.exists():
        A.make_writable(base)
        shutil.rmtree(base)
    w = layout_budget(base, pad, build)
    env = list(side_env(w)) + [b'PS4=+${LINENO}: ', b'BASH_XTRACEFD=9']
    env_map = dict(e.split(b'=', 1) for e in env)
    trace = base.parent / (base.name + '.trace')
    fd = os.open(trace, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        subprocess.run([os.fsencode(BASH or 'bash'), b'-x', os.fsencode(str(OLD)), b'take', b'--cwd',
                        os.fsencode(str(w.cwd)), b'--task-md', w.task.encode()], env=env_map, cwd=str(w.cwd),
                       stdin=subprocess.DEVNULL, capture_output=True, timeout=300,
                       preexec_fn=lambda: os.dup2(fd, 9), close_fds=False)
    finally:
        os.close(fd)
    seq = []
    caller = None
    for line in trace.read_text(encoding='utf-8', errors='replace').splitlines():
        m = _TRACE.match(line)
        if not m:
            continue
        number, command = int(m.group(1)), m.group(2)
        if command.startswith(('reserve_config_git', 'reserve_config_read', 'reserve_generated_config',
                               'context_reserve_command')):
            caller = number
        value = re.fullmatch(r'CONFIG_READ_BYTES=(\d+)', command)
        if value:
            seq.append((caller, int(value.group(1))))
            caller = None
    trace.unlink()
    A.make_writable(base)
    shutil.rmtree(base)
    memo[pad] = seq
    return seq


def budget_boundaries(base, layout):
    """見る地点 i ごとに、予約 i が上限に収まる最大の pad を、その配置のパスで旧版を流して求める({i: pad})。"""
    key = (str(base), layout)
    if isinstance(_BUDGET.get(key), Mismatch):      # 失敗も控える(ケースごとに測り直さない)
        raise _BUDGET[key]
    if key not in _BUDGET:
        try:
            _BUDGET[key] = find_boundaries(base, layout)
        except Mismatch as error:
            _BUDGET[key] = error
            raise
    return _BUDGET[key]


def find_boundaries(base, layout):
    build, points, targets, _ = BUDGET_LAYOUTS[layout]
    memo = {}

    def trace(pad):
        return traced_reserves(base, pad, memo, build)

    first = trace(0)
    start = next((i for i, (c, _) in enumerate(first) if c == points[0]), None)
    if start is None or tuple(c for c, _ in first[start:]) != points:
        raise Mismatch(f'旧版の予約の列が予約の表と違う({layout}): {[c for c, _ in first]}')
    second = trace(4096)
    if [c for c, _ in second] != [c for c, _ in first]:
        raise Mismatch(f'旧版の予約の列が pad で変わった({layout})')

    def ok(index, pad):
        seq = trace(pad)
        return len(seq) > index and seq[index][1] <= BUDGET_LIMIT

    pads = {}
    for offset in targets:
        index = start + offset
        slope = (second[index][1] - first[index][1]) / 4096
        guess = int((BUDGET_LIMIT - first[index][1]) / slope)
        lo, hi, step = guess - 64, guess + 64, 128
        while lo > 0 and not ok(index, lo):
            lo, step = max(0, lo - step), step * 2
        while ok(index, hi):
            hi, step = hi + step, step * 2
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if ok(index, mid):
                lo = mid
            else:
                hi = mid
        # + 1 で初めて上限を超えるのが、狙った地点そのものであること(手前で超えるなら、地点を分けられていない)
        over = [i for i, (_, total) in enumerate(trace(lo + 1)) if total > BUDGET_LIMIT]
        if not over or over[0] != index:
            raise Mismatch(f'予算の境目の地点を分けられない({layout}・{points[offset]} 行・pad {lo})')
        pads[offset] = lo
    print(f'S3I-B: 予算の境目の pad({layout}。旧版で {len(memo)} 回流して求めた): {list(pads.values())}', flush=True)
    return pads


def budget_case(layout, offset, plus):
    def build(base):
        pad = budget_boundaries(Path(base), layout)[offset] + (1 if plus else 0)
        return layout_budget(base, pad, BUDGET_LAYOUTS[layout][0])
    return build


def budget_check(layout, offset, plus):
    """止まる側は旧版が 20 で止まり、最後の地点の通る側は旧版が最後まで進む(旧版と Rust の比べとは別の確かめ)。"""
    _, points, _, passed = BUDGET_LAYOUTS[layout]

    def check(case, world, old, new, problems):
        if plus and old.result.code != 20:
            problems.append(f'予算の境目の止まる側で、旧版が 20 で止まらない({old.result.code})')
        if not plus and offset == len(points) - 1 and old.result.code != passed:
            problems.append(f'予算の境目の最後の地点の通る側で、旧版の終了値が {passed} でない({old.result.code})')
    return check


def group_config_origin():
    cases = []
    add = lambda label, build=layout_clean, **kw: cases.append(Case('設定の出典', label, build, **kw))
    include = b'[include]\n\tpath = {base}/g-inc.cfg\n'
    add('HOME が空', with_files(layout_clean, {}, env={'HOME': ''}))
    add('HOME が無い', drop=('HOME',))
    add('XDG_CONFIG_HOME の git/config(include つき)',
        with_files(layout_clean, {'xdgc/git/config': include, 'g-inc.cfg': b'[core]\n\tabbrev = 13\n'},
                   env={'XDG_CONFIG_HOME': '{base}/xdgc'}))
    add('XDG_CONFIG_HOME が空', with_files(layout_home_config, {}, env={'XDG_CONFIG_HOME': ''}))
    add('GIT_CONFIG_GLOBAL のファイル(include つき)',
        with_files(layout_clean, {'global.cfg': include, 'g-inc.cfg': b'[core]\n\tabbrev = 14\n'},
                   env={'GIT_CONFIG_GLOBAL': '{base}/global.cfg'}))
    add('GIT_CONFIG_SYSTEM のファイル(include つき)',
        with_files(layout_clean, {'system.cfg': include, 'g-inc.cfg': b'[core]\n\tabbrev = 15\n'},
                   env={'GIT_CONFIG_SYSTEM': '{base}/system.cfg'}))
    add('GIT_CONFIG_NOSYSTEM=1 と GIT_CONFIG_SYSTEM',
        with_files(layout_clean, {'system.cfg': b'[core]\n\tabbrev = 16\n'},
                   env={'GIT_CONFIG_SYSTEM': '{base}/system.cfg', 'GIT_CONFIG_NOSYSTEM': '1'}))
    add('includeIf hasconfig:remote.*.url',
        with_files(layout_clean, {'hc.cfg': b'[core]\n\tabbrev = 17\n'},
                   config=b'[remote "origin"]\n\turl = https://example.invalid/r.git\n'
                          b'[includeIf "hasconfig:remote.*.url:https://example.invalid/**"]\n\tpath = {base}/hc.cfg\n'))
    add('includeIf gitdir/i(一致する)',
        with_files(layout_clean, {'gd.cfg': b'[core]\n\tabbrev = 18\n'},
                   config=b'[includeIf "gitdir/i:{base}/REPO/"]\n\tpath = {base}/gd.cfg\n'))
    add('include の相対パス(リンクのフォルダの中)', layout_include_relative_link)
    add('include の循環', with_files(layout_clean, {'loop.cfg': b'[include]\n\tpath = {base}/loop.cfg\n'},
                                    config=b'[include]\n\tpath = {base}/loop.cfg\n'))
    add('worktree の config.worktree と include', layout_worktree_include)
    add('下のリポジトリ 2 つと .gitmodules にだけある 1 つ', layout_two_submodules)
    add('applegit(導入先が決まる)', fake_git='applegit-ok')
    add('1 ファイルの上限 16 MiB', layout_big_config(16 * 1024 * 1024))
    add('1 ファイルの上限 16 MiB + 1', layout_big_config(16 * 1024 * 1024 + 1))
    for layout, (_, points, targets, _) in BUDGET_LAYOUTS.items():
        for offset in targets:
            line = points[offset]
            name = ('' if layout == '清潔' else f'{layout}: ') + f'{line} 行' + \
                (f'の {points[:offset + 1].count(line)} 回目' if points.count(line) > 1 else '')
            add(f'予算の境目: {name}の予約まで通る', budget_case(layout, offset, False), fixed_base='budget',
                check=budget_check(layout, offset, False))
            add(f'予算の境目: {name}の予約で止まる', budget_case(layout, offset, True), fixed_base='budget',
                check=budget_check(layout, offset, True))
    return cases


def script_names():
    path = FIXTURES / 'script_names.json'
    data = json.loads(path.read_bytes())
    if (len(data['names']), data['sha256']) != SCRIPT_NAMES_FIXED or \
            hashlib.sha256('\n'.join(data['names']).encode()).hexdigest() != data['sha256']:
        raise AssertionError('script_names.json の件数か sha256 が固定と違う')
    return data['names']


SCRIPT_NAMES_FIXED = (345, 'd850c406719b1419eda1b14e5d59a9e243480528677f0d99b8d6d0d56493874d')  # (件数, sha256)


def group_child_env():
    cases = []
    add = lambda label, build=layout_include, **kw: cases.append(Case('子の環境', label, build, **kw))
    for value in ('998', '999', 'abc', None):
        if value is None:
            add('SHLVL が無い', drop=('SHLVL',))
        else:
            add(f'SHLVL={value}', env={'SHLVL': value})
    add('LINENO と EPOCHSECONDS を渡す', env={'LINENO': '7', 'EPOCHSECONDS': '1', 'EPOCHREALTIME': '1.5'})
    # 下のリポジトリと stash があると、git の起動の場所の多くを 1 回で通る。子へ渡る LINENO は、起動ごとに旧版の行で決まる
    for label, build in MIDWAY.layouts(sys.modules[__name__]).items():
        add(f'LINENO を渡す({label})', build, env={'LINENO': '7'})
    # 旧版の変数名も渡すと、代入のたびに export の配列を作り直すので、渡る行が起動ごとに変わる
    for label, names in LINENO_NAMES:
        add(f'LINENO と {label} を渡す', MIDWAY.layout_every_git(sys.modules[__name__]),
            env={'LINENO': '7', **{name: f'v-{name}' for name in names or script_names()}})
    add('LINENO と p を渡す(GIT_CONFIG_NOSYSTEM=false)', env={'LINENO': '7', 'p': 'v-p', 'GIT_CONFIG_NOSYSTEM': 'false'})
    add('LINENO に数でない値を渡す', MIDWAY.layout_every_git(sys.modules[__name__]), env={'LINENO': 'a'})
    # SIGCHLD を無視した起動(bash は起動した子を自分で待つために既定へ戻し、git へは無視のまま渡す)
    for label, build in (('include', layout_include), ('every', MIDWAY.layout_every_git(sys.modules[__name__]))):
        add(f'SIGCHLD を無視した起動({label})', build, preexec=ignore_signal(signal.SIGCHLD), check=check_ignored_child_signal)
    add('PWD と OLDPWD を渡す', env={'PWD': '/', 'OLDPWD': '/'})
    add('GIT_TRACE などを渡す', env={'GIT_TRACE': '0', 'GIT_TRACE2_EVENT': '0'})
    names = script_names()
    values = {name: f'v-{name}' for name in names}
    add('旧スクリプトの変数と同じ名前を全部渡す', env=values)
    add('旧スクリプトの変数と同じ名前を全部渡す(下のリポジトリ)', layout_submodule, env=values)
    add('CAP・RP・SP_DIR を渡す', env={'CAP': 'c', 'RP': 'r', 'SP_DIR': 's'})
    # 呼出元が開いた fd(旧版の `exec 6<"$fifo"` は、開いた番号が 6 なら移さない。3〜6 なら 7 を開いて 6 へ移す)
    add('呼出元が fd 3・4・5 を開いた起動', wrapper=OPEN_FDS_WRAPPER(3, 4, 5))
    add('呼出元が fd 3〜6 を開いた起動', wrapper=OPEN_FDS_WRAPPER(3, 4, 5, 6))
    # PATH を渡さない起動(bash は既定の PATH で探し、子へは渡さない。`env -u … git` は libc の既定で探す)
    add('PATH を渡さない起動(GIT_CONFIG_NOSYSTEM=1)', layout_clean, drop=('PATH',), env={'GIT_CONFIG_NOSYSTEM': '1'},
        check=check_old_succeeds)
    add('PATH を渡さない起動(下のリポジトリ)', layout_submodule, drop=('PATH',), check=check_old_succeeds)
    # BASH_ENV(2026-11-11 22:31 の決定で効果を再現しない): Rust は BASH_ENV のファイルを読まず、渡さない起動と
    # 同じ記録を作る(旧 selftest の P8 の BASH_ENV の行の見張り)
    add('BASH_ENV を渡しても読まない(Rust だけを確かめる)', layout_bash_env, rust_only=True, check=check_bash_env)
    add('PATH の git がシバンの無いスクリプト(Rust だけを確かめる)', layout_noshebang_git, rust_only=True,
        check=check_noshebang_git, observe=False, mac_skip='strace が無い')
    return cases


# 総当たり(旧版の 338 個の名前を 1 つずつ。docs/testing.md の「子の環境」)で違いが出た形の代表と、全部の名前
LINENO_NAMES = (*((name, (name,)) for name in ('rc', 'out', 'a', 'id', 'CAP', 'SHA_CMD', 'ROW_KIND', 'CONFIG_SEEN', 'GENERATED_COST')),
                ('全部の変数', ()))


def check_ignored_child_signal(case, world, old, new, problems):
    """旧版の take が最後まで進み、git の全部の起動に、SIGCHLD の無視が渡っていること(timeout から起動する物は、timeout が既定へ戻す。扱いの一致は、起動の列の比べで見る)。"""
    check_old_succeeds(case, world, old, new, problems)
    for label, run in (('旧版', old), ('Rust', new)):
        lost = [i for i, record in enumerate(run.records)
                if signal.SIGCHLD not in record['sigign'] and not (label == '旧版' and of_helper(record['env']))]
        if lost or not run.records:
            problems.append(f'{label}の git に、SIGCHLD の無視が渡っていない: 起動 {lost[:8]}')


def check_old_succeeds(case, world, old, new, problems):
    """旧版の take が最後まで進むこと(両方が同じ所で早く失敗して「一致」になっていないこと)。"""
    _ = (case, world, new)
    if old.result.code != 0:
        problems.append(f'旧版の take が成功しない({old.result.code}): {old.result.stderr[:300]!r}')


def OPEN_FDS_WRAPPER(*fds):  # noqa: N802 - 定数の形で使う
    redirects = ' '.join(f'{fd}</dev/null' for fd in fds)
    return ('/bin/sh', '-c', f'exec {redirects} "$0" "$@"')


NOSHEBANG_LINE = ('implement-guard.sh: line 503: <base>/nosb/git: cannot execute binary file: Exec format error')


def layout_bash_env(base):
    w = new_world(base)
    script = w.base / 'bash-env.sh'
    script.write_text(f'echo read >> {w.base / "bash-env-was-read"}\n')
    w.env['BASH_ENV'] = str(script)
    return w


def check_bash_env(case, world, old, new, problems):
    """旧版は、自分と、git に渡す環境を作る子(初めと終わりの 2 回)の bash が起動時に BASH_ENV のファイルを 1 回ずつ読む
    (印に 1 行足す)。Rust は読まないので、両方を流した後の印は 3 行のまま。Rust の take は渡さない起動と同じに成功する。"""
    _ = case
    if new.result.code != 0 or b'STATE_DIR=' not in new.result.stdout:
        problems.append(f'Rust の take が BASH_ENV で失敗した: {new.result.code} {new.result.stderr[:200]!r}')
    marker = Path(world.base) / 'bash-env-was-read'
    lines = marker.read_text().splitlines() if marker.exists() else []
    if old.result.code == 0 and lines != ['read'] * 3:
        problems.append(f'BASH_ENV のファイルを読んだ回数が旧版の 3 回と違う: {lines}')


def layout_noshebang_git(base):
    """PATH の先頭に、シバンの無い git のスクリプトを置く(決定の表の「シバンの無い実行ファイル」)。"""
    w = new_world(base)
    directory = w.base / 'nosb'
    directory.mkdir()
    (directory / 'git').write_bytes(b'echo not-git\nexit 0\n')
    (directory / 'git').chmod(0o755)
    w.path_prefix = [str(directory)]
    return w


def check_noshebang_git(case, world, old, new, problems):
    """Rust の子は execve の ENOEXEC で、bash 5.2.21 の shell_execve の文(基準の容器で、NUL を含むシバンの無い
    実行ファイルで測った `<スクリプト>: line <行>: <パス>: cannot execute binary file: Exec format error`・終了値
    126)を出す。旧版はシェルの文として実行し直すので比べない(23:19 の決定)。最初の git は capture_path
    (`"$@" 2>/dev/null`)の起動なので、文は子の /dev/null へ出る。strace で子の write と終了値を見る。"""
    _ = (case, old)
    if new.result.code != 30 or b'ERROR [not-git] ' not in new.result.stderr:
        problems.append(f'Rust の take が not-git で止まらない: {new.result.code} {new.result.stderr[:200]!r}')
    strace = shutil.which('strace')
    if strace is None:
        problems.append('strace が無いので、子の ENOEXEC の文と終了値を確かめられない')
        return
    log = Path(world.base) / 'noshebang.strace'
    env = dict(entry.split(b'=', 1) for entry in side_env(world))
    subprocess.run([strace, '-f', '-qq', '-s', '400', '-e', 'trace=write,exit_group', '-o', str(log), str(FIXTURE), *A.PREFIX, 'take',
                    '--cwd', str(world.cwd), '--task-md', world.task], env=env, cwd=str(world.cwd),
                   capture_output=True, timeout=120)
    text = log.read_text(errors='replace').replace(str(world.base), '<base>')
    want = 'write(2, "' + NOSHEBANG_LINE + '\\n"'
    lines = text.splitlines()
    child = [line.split()[0] for line in lines if want in line]
    if not child:
        problems.append(f'子が ENOEXEC の文を書かない: {text[-600:]!r}')
    elif not exited_126(lines, child[0]):
        problems.append('ENOEXEC の文を書いた子の終了値が 126 でない')


def exited_126(lines, pid):
    """strace の記録で、その pid が終了値 126 で終わったか。ほかのプロセスの行が挟まって 2 行に分かれた記録は、始まりの行で読む(#614)。"""
    return any(re.match(re.escape(pid) + r' +exit_group\(126(?:\)| <unfinished \.\.\.>)', line) for line in lines)


def snapshot_repo(world):
    """共通の置き場・worktree ごとの管理フォルダ・下のリポジトリの git のフォルダ(objects を除く)と作業ツリーの
    バイト列と mode、objects の名前と mode の集合。"""
    out = {}
    objects = set()
    for current, dirs, files in os.walk(world.base):
        rel = os.path.relpath(current, world.base)
        if rel.startswith(('state', 'home', 'observer', 'template')):
            continue
        for name in dirs + files:
            full = os.path.join(current, name)
            info = os.lstat(full)
            key = os.path.relpath(full, world.base)
            if '/objects/' in '/' + key + '/' or key.endswith('/objects'):
                objects.add((key, stat.S_IMODE(info.st_mode)))
                continue
            data = b''
            if stat.S_ISREG(info.st_mode):
                try:
                    data = Path(full).read_bytes()
                except OSError:
                    data = b'<unreadable>'
            elif stat.S_ISLNK(info.st_mode):
                data = os.readlink(full).encode()
            out[key] = (stat.S_IFMT(info.st_mode), stat.S_IMODE(info.st_mode), data)
    return out, objects


def group_repository():
    """旧版が先と Rust が先の 2 つの順(元のリポジトリを変えない)。比べ方は run_repository。"""
    return [Case('元のリポジトリ', label, build) for label, build in
            (('清潔', layout_clean), ('HEAD 無し', layout_no_head), ('下のリポジトリ', layout_submodule),
             ('ステージした変更', layout_staged))]


def run_repository(case, root, outcome):
    base = Path(root) / f'repo-{outcome.count + len(outcome.failures)}'
    base.mkdir(parents=True)
    started = time.monotonic()
    try:
        added = {}
        for first in (True, False):
            world = case.build(base / ('old-first' if first else 'rust-first'))
            observer = make_observer(world.base)
            world.path_prefix = [str(observer.bin)]
            env = side_env(world)
            before, objects0 = snapshot_repo(world)
            one = run_take(world, first, observer, env_entries=env)
            after, objects1 = snapshot_repo(world)
            if after != before:
                diff = sorted(k for k in set(after) | set(before) if after.get(k) != before.get(k))
                raise Mismatch(f'{"旧版" if first else "Rust"} の take が objects のほかを変えた: {diff[:5]}')
            added[first] = objects1 - objects0
            two = run_take(world, not first, observer, env_entries=env)
            after2, objects2 = snapshot_repo(world)
            if after2 != before or objects2 != objects1:
                raise Mismatch('2 回目の take が元のリポジトリを変えた')
            remove_record(one)
            remove_record(two)
        if added[True] != added[False]:
            raise Mismatch(f'増えた objects が違う: 旧版 {sorted(added[True])[:3]} / Rust {sorted(added[False])[:3]}')
        outcome.count += 1
    except Exception as error:  # noqa: BLE001
        outcome.failures.append(f'{case.group}/{case.label}: {type(error).__name__}: {error}')
    finally:
        outcome.seconds += time.monotonic() - started
        A.make_writable(base)
        shutil.rmtree(base, ignore_errors=True)


# ---- 相互読み ----

READERS = (
    ('旧版 config-check', True, 'config-check', None),
    ('旧版 compare(変化なし・--run-rc 0)', True, 'compare', ('0', None)),
    ('旧版 compare(変化あり・--run-rc 1)', True, 'compare', ('1', 'change')),
    ('旧版 taskmd-diff', True, 'taskmd-diff', None),
    ('旧版 restore-taskmd', True, 'restore-taskmd', None),
    ('旧版 cleanup', True, 'cleanup', None),
    ('Rust taskmd-diff', False, 'taskmd-diff', None),
    ('Rust restore-taskmd', False, 'restore-taskmd', None),
    ('Rust cleanup', False, 'cleanup', None),
    ('Rust config-check(旧版と同じ)', False, 'config-check', None),
    ('Rust compare(変化なし・--run-rc 0。旧版と同じ)', False, 'compare', ('0', None)),
    ('Rust compare(変化あり・--run-rc 1。旧版と同じ)', False, 'compare', ('1', 'change')),
)


def stdout_fields(result):
    return dict(line.split(b'=', 1) for line in result.stdout.splitlines() if b'=' in line)


def reader_argv(sub, world, fields, extra):
    argv = [sub]
    if sub != 'cleanup':
        argv += ['--cwd', str(world.cwd)]
    argv += ['--state', os.fsdecode(A.unquote(fields[b'STATE_DIR']) if fields[b'STATE_DIR'].startswith(b'"') else fields[b'STATE_DIR'])]
    if sub != 'cleanup':
        argv += ['--manifest-sha256', fields[b'MANIFEST_SHA256'].decode(), '--snapshot-sha256',
                 fields[b'SNAPSHOT_SHA256'].decode()]
    if extra:
        argv += ['--run-rc', extra[0]]
    return argv


def run_reader(world, legacy, argv, env):
    program, argv0, prefix = A.old_command() if legacy else (FIXTURE, str(FIXTURE), list(A.PREFIX))
    result = A.launch(program, argv0, [os.fsencode(a) for a in prefix + argv], env, cwd=str(world.cwd),
                      base=str(world.base), timeout=120, label='reader')
    if result.timed_out:
        raise Mismatch('読み手が時間切れになった')
    return A.normalize(result, legacy)


def group_cross_read():
    cases = []
    for label, legacy, sub, extra in READERS:
        for layout_label, build in (('清潔', layout_clean), ('下のリポジトリ', layout_submodule)):
            cases.append(Case('相互読み', f'{layout_label}: {label}', build, check=(legacy, sub, extra)))
    for layout_label, build in (('清潔', layout_clean), ('下のリポジトリ', layout_submodule)):
        cases.append(Case('相互読み', f'{layout_label}: pending-implementation.py scan', build, check=('pending',)))
        cases.append(Case('相互読み', f'{layout_label}: diagnostic-git.py plan', build, check=('diagnostic',)))
    return cases


VOLATILE_KEYS = ('ctime_ns', 'mtime_ns', 'atime_ns', 'ino', 'name_bytes_hex', 'identity_sha256', 'list_sha256')


def scrub_volatile(data):
    """読み手の JSON から、記録ごとに変わる欄(番号・時刻・名前の 16 進)を伏せる。"""
    try:
        value = json.loads(data)
    except ValueError:
        return data

    def walk(item):
        if isinstance(item, dict):
            # パスの 16 進(`*_bytes_hex`)は、2 つの配置の置き場の字面の違いを含むので、字面の欄だけで比べる。
            return {k: ('<volatile>' if k in VOLATILE_KEYS or k.endswith('_bytes_hex') else walk(v))
                    for k, v in item.items()}
        if isinstance(item, list):
            return [walk(v) for v in item]
        return item
    return json.dumps(walk(value), ensure_ascii=False, sort_keys=True).encode()


READER_CODES = {('config-check', None): 0, ('compare', ('0', None)): 0, ('compare', ('1', 'change')): 31}


def judge_reader(sub, extra, old, new):
    """同じ記録を読んだ旧版と Rust の config-check・compare。終わり方は読み方ごとに 1 つに決まる。"""
    want = READER_CODES[sub, extra]
    if new.code == RETIRED_CODE:
        raise Mismatch(f'Rust の {sub} が、消した境界の印の終了値 {RETIRED_CODE} を返した')
    if (new.code, new.stdout, new.stderr) != (old.code, old.stdout, old.stderr):
        raise Mismatch(f'Rust の {sub} が旧版と違う: 旧版 {old.code} {old.stdout!r} {old.stderr!r} / '
                       f'Rust {new.code} {new.stdout!r} {new.stderr!r}')
    if old.code != want:
        raise Mismatch(f'{sub} の終了値が狙いと違う(狙い {want} / 今 {old.code}): {old.stderr!r}')


def run_cross_read(case, root, outcome):
    base = Path(root) / f'cross-{outcome.count + len(outcome.failures)}'
    base.mkdir(parents=True)
    started = time.monotonic()
    try:
        results = {}
        for legacy_take in (True, False):
            world = case.build(base / ('old' if legacy_take else 'rust'))
            observer = make_observer(world.base)
            world.path_prefix = [str(observer.bin)]
            env = side_env(world)
            taken = run_take(world, legacy_take, observer, env_entries=env)
            if taken.result.code != 0:
                raise Mismatch(f'take が終了値 {taken.result.code} で失敗した: {taken.result.stderr!r}')
            fields = stdout_fields(taken.result)
            name = os.fsencode(os.path.basename(taken.state))
            mark = b'owner-' + name[len(b'guard-'):]

            def scrub(data):
                return data.replace(name, b'<guard>').replace(mark, b'<owner>').replace(
                    os.fsencode(str(world.base)), b'$BASE')
            kind = case.check[0]
            if kind == 'pending':
                done = subprocess.run([sys.executable, '-B', str(PENDING), 'scan', '--cwd', str(world.cwd)],
                                      env=dict(os.environ, HOME=str(world.home), XDG_STATE_HOME=str(world.xdg)),
                                      capture_output=True, timeout=120)
                results[legacy_take] = (done.returncode, scrub_volatile(scrub(done.stdout)), scrub(done.stderr))
            elif kind == 'diagnostic':
                done = subprocess.run([sys.executable, '-B', str(DIAG_GIT), 'plan', '--cwd', str(world.cwd),
                                       '--state', taken.state], env=dict(os.environ, HOME=str(world.home),
                                                                         XDG_STATE_HOME=str(world.xdg)),
                                      capture_output=True, timeout=120)
                results[legacy_take] = (done.returncode, scrub(done.stdout), scrub(done.stderr))
            else:
                legacy, sub, extra = case.check
                if extra and extra[1] == 'change':
                    (world.repo / 'a.txt').write_bytes(b'changed after take\n')
                argv = reader_argv(sub, world, fields, extra)
                result = run_reader(world, legacy, argv, env)
                if not legacy and sub in ('config-check', 'compare'):       # git を起動する 2 つ。同じ記録を旧版でも読む
                    judge_reader(sub, extra, run_reader(world, True, argv, env), result)
                after = record_tree(taken.state, False)
                results[legacy_take] = (result.code, scrub(result.stdout), scrub(result.stderr),
                                        sorted((k, v[:2]) for k, v in after.items()))
        if results[True] != results[False]:
            raise Mismatch(f'旧版の記録と Rust の記録で読んだ結果が違う: 旧版の記録 {A.clip(repr(results[True]))} / '
                           f'Rust の記録 {A.clip(repr(results[False]))}')
        outcome.count += 1
    except Exception as error:  # noqa: BLE001
        outcome.failures.append(f'{case.group}/{case.label}: {type(error).__name__}: {error}')
    finally:
        outcome.seconds += time.monotonic() - started
        A.make_writable(base)
        shutil.rmtree(base, ignore_errors=True)


# ---- 出力の故障 ----

def ignore_pipe():
    signal.signal(signal.SIGPIPE, signal.SIG_IGN)


def group_output():
    cases = []
    for target in ('stdout', 'stderr'):
        for kind in ('full', 'closed', 'dir', 'file'):
            if kind == 'full' and not LINUX:
                continue
            kw = {target: kind}
            cases.append(Case('出力の故障', f'{target} が {kind}', layout_unreadable, **kw))
        cases.append(Case('出力の故障', f'{target} が閉じたパイプ(SIGPIPE 無視)', layout_unreadable,
                          preexec=ignore_pipe, **{target: 'closed'}))
    # ERROR の行(失敗する配置)と、プロセス置換の子が出す ERROR の行(find の失敗。書けなくても take は成功する)
    for name, build in (('ERROR の行', layout_unmerged), ('hooks の find の ERROR の行', layout_hooks_unreadable(0))):
        for kind in ('full', 'closed', 'dir', 'file'):
            if kind == 'full' and not LINUX:
                continue
            cases.append(Case('出力の故障', f'{name}: stderr が {kind}', build, stderr=kind))
        cases.append(Case('出力の故障', f'{name}: stderr が閉じたパイプ(SIGPIPE 無視)', build, preexec=ignore_pipe,
                          stderr='closed'))
    return cases


# ---- 信号 ----

def layout_signal_rich(base):
    """下のリポジトリ・include・未追跡のある配置(信号の群の 2 つ目の代表)。"""
    w = layout_submodule(base)
    (w.base / 'inc.cfg').write_bytes(b'[core]\n\tabbrev = 12\n')
    with open(w.repo / '.git/config', 'ab') as f:
        f.write(b'[include]\n\tpath = ' + os.fsencode(w.base / 'inc.cfg') + b'\n')
    # 真偽の判定の git(take-11)も起動させる。偽の値なので、ほかの起動は減らない。
    w.env['GIT_CONFIG_NOSYSTEM'] = 'false'
    return w


# 信号の地点: 配置ごとに、起動の場所の表の場所のうち、その配置で旧版と Rust の両方が起動する物の全部(最初の 1 回)。
# どちらの配置にも無い場所は次の 6 つ: take-08(Apple Git だけ)・take-20(unmerged だけ)・take-23(HEAD 無しだけ)・
# take-27(stash だけ)・take-32(HEAD の無い下のリポジトリだけ)は代表の 2 配置で起動しない。take-11・take-13・take-14 は清潔な配置で起動しない
# (2 つ目の配置で流す)。take-29(selector の cp -L)は Rust が起動しない(決定済みの差)。
# probe_launches が、実際に起動した場所とこの表が同じことを毎回確かめる。
_SIGNAL_COMMON = (1, 2, 3, 4, 5, 6, 7, 9, 10, 12, 15, 16, 17, 18, 19, 21, 22, 24, 25, 26, 28, 30, 31, 33)
SIGNAL_LAYOUTS = {
    '清潔': (layout_clean, _SIGNAL_COMMON),
    '下のリポジトリと include': (layout_signal_rich, tuple(sorted((*_SIGNAL_COMMON, 11, 13, 14)))),
}
SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
SIGNAL_JOBS = 4             # 同時に流す数
_PROBES = {}
_PROBE_LOCK = threading.Lock()
_SERIAL = itertools.count()


def site_id(number):
    return f'take-{number:02d}-{"cp" if number in (29, 30, 31) else "git"}'


def ignore_signal(sig):
    return lambda: signal.signal(sig, signal.SIG_IGN)


def group_signal():
    cases = []
    for name, (build, sites) in SIGNAL_LAYOUTS.items():
        for sig in SIGNALS:
            for number in sites:
                cases.append(Case('信号', f'{sig.name} を {site_id(number)} の起動で({name})', build,
                                  check=(sig, site_id(number), name)))
            cases.append(Case('信号', f'{sig.name} を無視した起動で {site_id(24)} に {sig.name}({name})', build,
                              check=(sig, site_id(24), name), preexec=ignore_signal(sig)))
    return cases


def first_launches(records, run, world):
    """場所の id → その場所の最初の起動の番号。"""
    out = {}
    normalize_launches(records, run, world)     # 表に無い起動と FIFO の名前の誤りを、ここで失敗にする
    for r in records:
        for site in record_sites(r, run, world):
            out.setdefault(site, r['seq'])
    return out


def record_sites(record, run, world):
    argv = [a.replace(os.fsencode(str(world.base)), b'$BASE') for a in record['argv']]
    if run.state:
        argv = [a.replace(os.fsencode(os.path.basename(run.state)), b'<guard>') for a in argv]
    return sites_of(record['tool'], argv)


def probe_launches(name, root):
    """配置 name で take を止めずに 1 回ずつ流し、{旧版か: {場所の id: 起動の番号}} を返す(配置ごとに 1 回だけ)。
    起動した場所が SIGNAL_LAYOUTS の表と違えば失敗にする。"""
    with _PROBE_LOCK:
        if isinstance(_PROBES.get(name), Mismatch):     # 失敗も控える(ケースごとに流し直さない)
            raise _PROBES[name]
        if name in _PROBES:
            return _PROBES[name]
        build, sites = SIGNAL_LAYOUTS[name]
        base = Path(root) / f'sig-probe-{next(_SERIAL)}'
        base.mkdir(parents=True)
        try:
            world = build(base / 'w')
            observer = make_observer(base)
            world.path_prefix = [str(observer.bin)]
            found = {}
            for legacy in (True, False):
                run = run_take(world, legacy, observer, env_entries=side_env(world))
                if run.result.code != 0:
                    raise Mismatch(f'信号を送らない take が終了値 {run.result.code} で失敗した: {run.result.stderr[:300]!r}')
                found[legacy] = first_launches(run.records, run, world)
                remove_record(run)
            want = {site_id(n) for n in sites}
            for legacy, extra in ((True, {'take-29-cp'}), (False, set())):
                if set(found[legacy]) - extra != want:
                    raise Mismatch(f'{name} の配置で{"旧版" if legacy else "Rust"}が起動した場所が、信号の地点の表と違う: '
                                   f'{sorted(set(found[legacy]) - extra ^ want)}')
            _PROBES[name] = found
            return found
        except Mismatch as error:
            _PROBES[name] = error
            raise
        finally:
            A.make_writable(base)
            shutil.rmtree(base, ignore_errors=True)


def process_picture(pid):
    """pid の(待ちに入った回数, 子孫の番号の集合)。pid と子孫が全部待ち(S。終わった子は Z)でなければ None。"""
    children, states = {}, {}
    for name in os.listdir('/proc'):
        if not name.isdigit():
            continue
        try:
            fields = Path(f'/proc/{name}/stat').read_text(errors='replace').rpartition(') ')[2].split()
        except OSError:
            continue
        if len(fields) > 1:
            states[int(name)] = fields[0]
            children.setdefault(int(fields[1]), []).append(int(name))
    seen, waiting = set(), [pid]
    while waiting:
        found = children.get(waiting.pop(), [])
        seen.update(found)
        waiting += found
    if states.get(pid) != 'S' or any(states[p] not in 'SZ' for p in seen) or all(states[p] == 'Z' for p in seen):
        return None
    try:
        status = Path(f'/proc/{pid}/status').read_text(errors='replace')
    except OSError:
        return None
    switches = re.findall(r'(?m)^(?:non)?voluntary_ctxt_switches:\s*(\d+)', status)
    return tuple(switches), frozenset(seen)


SETTLED_READS = 4


def wait_settled(pid, timeout=60, picture=process_picture):
    """旧版の bash が、止めた道具(かその読み手)の終わりを待つ所に落ち着くまで待つ。同じ姿が SETTLED_READS 回続けば
    落ち着いた(道具は止めたままなので、解放まで動かない)。信号は、この後に送る。
    bash 5.2 は、子を待ち始める所(jobs.c の wait_for)で SIGINT を受けると止まるか、受けた SIGINT を失う:
    - 自分の処理を置いてから元の処理を控えるまでの間に受けると、その処理が自分へ SIGINT を送り直し続けて終わらない。
    - `$(…)` の子の終わりを待つ間に受けると、罠を動かさずに先へ進む。
    送る時点を決めれば(06:58 の決定の「順序を決めた流し方」)、どちらも起きず、全部を比べられる。"""
    deadline = time.monotonic() + timeout
    last, same = None, 0
    while time.monotonic() < deadline:
        now = picture(pid)
        same = same + 1 if now is not None and now == last else 1 if now is not None else 0
        if same >= SETTLED_READS:
            return
        last = now
        time.sleep(0.01)
    raise Mismatch(f'{timeout} 秒の間に、bash が道具の終わりを待つ所に落ち着かない({last})')


def writes_to_fifo(record):
    """上限つきの読み取りの書き手(裏のサブシェルが起動し、FIFO へ書く)か。"""
    return b'/config-stream-' in (record['fds'].get(1, {}).get('target') or b'')


def run_signal(case, root, outcome):
    base = Path(root) / f'sig-{next(_SERIAL)}'
    started = time.monotonic()
    sig, site, layout = case.check
    try:
        base.mkdir(parents=True)
        points = probe_launches(layout, root)
        world = case.build(base / 'w')
        observer = make_observer(base)
        world.path_prefix = [str(observer.bin)]
        env = side_env(world)
        runs = {}
        for legacy in (True, False):
            seq = points[legacy][site]
            died = [False]

            def during(process, seq=seq, died=died, legacy=legacy):
                try:
                    observer.wait_stopped(seq, timeout=60)
                    if support_proc.process_state(process.pid) in support_proc.DEAD_STATES:
                        raise Mismatch('止めた地点に来る前に take が終わった')
                    if legacy:
                        wait_settled(process.pid)
                    os.kill(process.pid, sig)   # 設計の信号の群は take の 1 つのプロセスへ送る
                    died[0], _ = support_proc.wait_state(process.pid, lambda s: s in support_proc.DEAD_STATES, 0.3)
                finally:
                    # 失敗しても解放する(観測器の子が残らない。観測器も期限で終わる)。
                    observer.release(seq)

            run = run_take(world, legacy, observer, env_entries=env, during=during, preexec=case.preexec,
                           stop_at=(seq,))
            runs[legacy] = run
            stopped = next((r for r in run.records if r['seq'] == seq), None)
            if stopped is None or site not in record_sites(stopped, run, world):
                raise Mismatch(f'止めた {seq} 番目の起動が {site} でない: {stopped and stopped["argv"]}')
            # FIFO の書き手(裏のサブシェル)で止めたときは、Rust の take は書き手を待つ間の区切りで罠を動かしうる
            # (解放の前に終わりうる)。旧版は読み手の dd を待つ所に落ち着いてから送るので、どの地点でも罠は後へ延びる。
            if died[0] and (legacy or not writes_to_fifo(stopped)):
                raise Mismatch(f'解放の前に{"旧版" if legacy else "Rust"}の take が終わった(罠を後へ延ばさなかった)')
            if case.preexec is not None:
                run.ids = run_ids(run)
                remove_record(run)      # 2 回目も同じ状態から始める(記録の中身は読み終えた)
        old, new = runs[True], runs[False]
        problems = []
        compare_runs(old, new, world, problems, launches=False)
        if case.preexec is not None:
            if old.result.code != 0:
                problems.append(f'信号を無視した旧版の take が成功しない({old.result.code})')
        else:
            if new.result.code != 20 or new.result.stdout:
                problems.append(f'信号の後の Rust: 終了値 {new.result.code}・stdout {new.result.stdout!r}')
            left = [p for p in os.listdir(world.xdg / 'dev-workflow')] if (world.xdg / 'dev-workflow').exists() else []
            if left:
                problems.append(f'記録か印が残った: {left}')
        if problems:
            raise Mismatch('; '.join(problems[:8]))
        outcome.count += 1
    except Exception as error:  # noqa: BLE001
        outcome.failures.append(f'{case.group}/{case.label}: {type(error).__name__}: {error}')
    finally:
        outcome.seconds += time.monotonic() - started
        if base.exists():
            A.make_writable(base)
            shutil.rmtree(base, ignore_errors=True)


def run_side_by_side(cases, runner, root, outcome, jobs=SIGNAL_JOBS):
    """ケースを jobs 本まで並べて流す。結果はケースごとに分けて受け、一覧の順に足す(出力と件数は 1 本のときと同じ)。"""
    started = time.monotonic()

    def one(case):
        own = Outcome()
        runner(case, root, own)
        return own
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        results = list(pool.map(one, cases))
    for own in results:
        outcome.count += own.count
        outcome.checked += own.checked
        outcome.skipped_cp += own.skipped_cp
        outcome.failures.extend(own.failures)
        outcome.not_run.extend(own.not_run)
    outcome.seconds += time.monotonic() - started


# ---- 起動するもの ----

def run_launch_set(root, outcome):
    base = Path(root) / 'launch-set'
    base.mkdir(parents=True)
    started = time.monotonic()
    try:
        world = layout_submodule(base / 'w')
        observer = make_observer(base)
        world.path_prefix = [str(observer.bin)]
        normal = run_take(world, False, observer, env_entries=side_env(world))
        remove_record(normal)
        narrow = run_take(world, False, observer, env_entries=side_env(world, {'PATH': str(observer.bin)}))
        problems = []
        a, _ = normalize_launches(normal.records, normal, world)
        b, _ = normalize_launches(narrow.records, narrow, world)
        if normal.result.code != narrow.result.code or text_of(normal.result, normal) != text_of(narrow.result, narrow) \
                or normal.tree != narrow.tree:
            problems.append('PATH を git と cp だけにした Rust の結果が通常の PATH と違う')
        if [x['argv'] for x in a] != [x['argv'] for x in b]:
            problems.append('PATH を絞った Rust の起動の列が違う')
        remove_record(narrow)
        outcome.count += 1 if not problems else 0
        if problems:
            outcome.failures.append('起動するもの/PATH を絞る: ' + '; '.join(problems))
        # strace
        if not strace_works():
            without_strace('起動するもの/strace', outcome)
            return
        strace = shutil.which('strace')
        trace = base / 'trace'
        result = A.launch(strace, 'strace', [b'-f', b'-qq', b'-e', TRACE_CHILDREN, b'-o', os.fsencode(trace),
                                             os.fsencode(str(FIXTURE)), *A.encode_all(A.PREFIX), b'take',
                                             b'--cwd', os.fsencode(str(world.cwd)),
                                             b'--task-md', os.fsencode(world.task)],
                          side_env(world), cwd=str(world.cwd), base=str(world.base), timeout=300, label='strace')
        if result.code != 0:
            outcome.failures.append(f'起動するもの/strace: Rust の take が終了値 {result.code}')
            return
        bad = judge_children(trace.read_bytes(), {name: os.fsencode(str(observer.bin / name)) for name in ('git', 'cp')})
        if bad:
            outcome.failures.append('起動するもの/strace: ' + '; '.join(bad))
        else:
            outcome.count += 1
    except Exception as error:  # noqa: BLE001
        outcome.failures.append(f'起動するもの: {type(error).__name__}: {error}')
    finally:
        outcome.seconds += time.monotonic() - started
        A.make_writable(base)
        shutil.rmtree(base, ignore_errors=True)


# arm64 には fork と vfork のシステムコールが無い(`?` は、その機械に無い名前を誤りにしない印)
TRACE_CHILDREN = b'trace=execve,?clone,?clone3,?fork,?vfork'
_CHILD = re.compile(rb'(?:^(?:clone|clone3|fork|vfork)\(|^<\.\.\. (?:clone|clone3|fork|vfork) resumed>).*\)\s+= (\d+)$')
_EXEC = re.compile(rb'^execve\("([^"]*)"')


def direct_children(trace):
    """strace -f の記録から、最初の pid(Rust の入口)が作った子ごとの (pid, 最初に exec できた実行物) の一覧。
    孫(git が起動する git の内部の道具など)は含めない。exec できなかった子は None。`<unfinished ...>` と
    `<... clone resumed>` に分かれた行も読む。"""
    first = None
    programs = {}
    pending = {}
    children = []
    for line in trace.splitlines():
        m = re.match(rb'^(\d+)\s+(.*)$', line)
        if not m:
            continue
        pid, rest = int(m.group(1)), m.group(2)
        if first is None:
            first = pid
        e = _EXEC.match(rest)
        if e:
            pending[pid] = e.group(1)
        if (e or rest.startswith(b'<... execve resumed>')) and rest.endswith(b' = 0') and pid in pending:
            programs.setdefault(pid, pending[pid])
        c = _CHILD.match(rest)
        if c and pid == first:
            children.append(int(c.group(1)))
    return [(pid, programs.get(pid)) for pid in children]


def judge_children(trace, allowed):
    """Rust の入口の直接の子が allowed(名前 → 実行物)だけで、その全部が 1 回以上あることを確かめる。"""
    children = direct_children(trace)
    if not children:
        return ['Rust の入口の子が 1 つも記録に無い(記録の読み方か strace の誤り)']
    seen = {program for _, program in children}
    problems = []
    others = sorted(repr(p) for p in seen - set(allowed.values()))
    if others:
        problems.append(f'Rust の入口の子が {"・".join(allowed)} のほかを exec した: {others}')
    missing = [name for name, program in allowed.items() if program not in seen]
    if missing:
        problems.append(f'Rust の入口の子に {"・".join(missing)} が無い')
    return problems


# ---- 旧 selftest の 2 通り(Linux だけ) ----

SELFTEST_IDS_FIXED = FIXTURES / 'selftest_ids.json'
SELFTEST_ALLOWED = FIXTURES / 'selftest_allowed.json'
WRAPPER = '''#!/usr/bin/env bash
# S3I-B の Rust 流しの包み。take・taskmd-diff・restore-taskmd・cleanup と、引数なし・不明なサブコマンド・
# -h・--help は Rust の検査専用入口へ、config-check・compare は旧版へ渡す。Rust へ渡した起動を記録する。
case "${{1-}}" in
  config-check|compare) exec bash '{old}' "$@" ;;
  *) printf '%s\\n' "${{1-<none>}}" >> '{log}'; exec '{rust}' "$@" ;;
esac
'''


def write_wrapper(path, rust, log):
    """包みの末尾に旧版の本文をそのまま置く(実行されない。旧版から関数を取り出して直接呼ぶ selftest の
    ケース〈N4・N8 の一部・N13・N14〉のため)。"""
    head = WRAPPER.format(old=OLD, rust=A.wrapped_command(rust), log=log).encode()
    path.write_bytes(head + 'exit 99\n# ---- 以下は旧版の本文(実行されない) ----\n'.encode() + OLD.read_bytes())
    path.chmod(0o755)


# 比較器の中の固定(件数, items の sha256)。ファイルだけを書き換えても通らないようにする。
FIXED_PINS = {
    'selftest_ids.json': (84, '52c43cfb611ee77c2806e288652a6ef75106fe8c2d7b2df07641a52d1891f088'),
    'selftest_allowed.json': (10, '52081ee10e860693e2642f4ea12da3d0227999a3a3eda86f90d860efdea16581'),
}


def load_fixed_json(path, label, pin=None):
    data = json.loads(path.read_bytes())
    want = data.get('count'), data.get('sha256')
    body = json.dumps(data['items'], ensure_ascii=False, sort_keys=True).encode()
    got = len(data['items']), hashlib.sha256(body).hexdigest()
    if got != want:
        raise AssertionError(f'{label} の件数か sha256 が、ファイルの中の固定と違う')
    if pin is not None and got != pin:
        raise AssertionError(f'{label} の件数か sha256 が、比較器の中の固定と違う')
    return data


def run_selftests(root, outcome):
    ids = load_fixed_json(SELFTEST_IDS_FIXED, 'selftest_ids.json', FIXED_PINS['selftest_ids.json'])
    allowed = load_fixed_json(SELFTEST_ALLOWED, 'selftest_allowed.json', FIXED_PINS['selftest_allowed.json'])
    started = time.monotonic()
    log = Path(root) / 'rust-launches.log'
    wrapper = Path(root) / 'wrapper.sh'
    write_wrapper(wrapper, FIXTURE, log)
    old = A.run_selftest(None, ids['items'], root)
    rust = A.run_selftest(wrapper, ids['items'], root, log)
    allowed_set = {(e['case'], e['line']) for e in allowed['items']}
    rust_lines, old_only, problems = A.judge_selftest(old, rust, allowed_set, ids['min_rust_lines'])
    outcome.seconds += time.monotonic() - started
    if problems:
        outcome.failures.extend(f'旧 selftest: {p}' for p in problems)
    else:
        outcome.count += 1
    total_old = sum(len(lines) for _, lines, _ in old)
    total_rust = sum(len(lines) for _, lines, _ in rust)
    print(f'S3I-B: 旧 selftest: 旧版流し {total_old} 行・Rust 流し {total_rust} 行・Rust を通った行 {rust_lines} 件'
          f'(最低 {ids["min_rust_lines"]} 件)・旧版だけを通った行 {old_only} 件')


# ---- 範囲 signed ----

def run_signed(root, outcome):
    base = Path(root) / 'signed'
    base.mkdir(parents=True)
    started = time.monotonic()
    try:
        world = layout_clean(base / 'w')
        env = side_env(world)
        bad = A.launch(FIXTURE, str(FIXTURE), [*A.encode_all(A.PREFIX), b'take', b'--bogus'], env, cwd=str(world.cwd), base=str(base), timeout=60)
        if bad.code != 2 or b'ERROR [usage]' not in bad.stderr:
            raise Mismatch(f'引数の誤りの結果が違う: {bad.code} {bad.stderr!r}')
        taken = A.launch(FIXTURE, str(FIXTURE), [*A.encode_all(A.PREFIX), b'take', b'--cwd', os.fsencode(str(world.cwd)), b'--task-md',
                                                 os.fsencode(world.task)], env, cwd=str(world.cwd), base=str(base),
                         timeout=120)
        if taken.code != 0:
            raise Mismatch(f'take が終了値 {taken.code}: {taken.stderr!r}')
        check_self_consistent(taken, world)
        fields = stdout_fields(taken)
        diff = A.launch(FIXTURE, str(FIXTURE), [os.fsencode(a) for a in [*A.PREFIX, *reader_argv('taskmd-diff', world, fields, None)]],
                        env, cwd=str(world.cwd), base=str(base), timeout=60)
        if diff.code != 0 or b'TASKMD=same' not in diff.stdout:
            raise Mismatch(f'taskmd-diff が same でない: {diff.code} {diff.stdout!r}')
        outcome.count += 3
    except Exception as error:  # noqa: BLE001
        outcome.failures.append(f'signed: {type(error).__name__}: {error}')
    finally:
        outcome.seconds += time.monotonic() - started
        A.make_writable(base)
        shutil.rmtree(base, ignore_errors=True)


SELF_LAYOUTS = ('清潔', '汚れた作業ツリー', 'HEAD 無し', 'stash 有り', 'linked worktree', 'include と includeIf',
                '下のリポジトリと .gitmodules')


# Mac の標準の cp(BSD)での restore-taskmd の応答。GNU の cp でなければ、旧版の helper(restore-taskmd.py の版の
# 確かめ)と同じく、本文に触れる前に終了値 33 で止まる。
BSD_CP_STOP = b'RESTORED=no\nTOUCHED=none\nTEMP=none\nREASON=runtime-unavailable\n'


def check_restored(restored, text, bsd_cp):
    """restore-taskmd の結果。GNU の cp なら本文を戻す。BSD の cp なら、決まった応答で止まり、本文を変えない。"""
    if bsd_cp:
        if (restored.code, restored.stdout, restored.stderr) != (33, BSD_CP_STOP, b'') or text != b'changed\n':
            raise Mismatch(f'BSD の cp の restore-taskmd の止まり方が違う: {restored.code} {restored.stdout!r} '
                           f'{restored.stderr!r}')
    elif restored.code != 0 or text != TASK_TEXT:
        raise Mismatch(f'restore-taskmd が戻さない: {restored.code} {restored.stdout!r} {restored.stderr!r}')


def run_self_layouts(root, outcome):
    """旧版と比べられない機械(Mac で bash 4.0 以上が無い)の代わりの確かめ。配置ごとに、Rust の take の記録の
    自己整合と、Rust の後続(taskmd-diff・restore-taskmd・cleanup)と読者(pending-implementation.py scan)が
    その記録を読めること。Mac の restore-taskmd は、標準の cp(/bin/cp)での停止を確かめる。"""
    bsd_cp = A.SYSTEM == 'darwin'
    for label in SELF_LAYOUTS:
        base = Path(root) / f'self-{outcome.count + len(outcome.failures)}'
        base.mkdir(parents=True)
        started = time.monotonic()
        try:
            world = RECORD_LAYOUTS[label](base / 'w')
            env = side_env(world)
            taken = A.launch(FIXTURE, str(FIXTURE), [*A.encode_all(A.PREFIX), b'take', b'--cwd', os.fsencode(str(world.cwd)), b'--task-md',
                                                     os.fsencode(world.task)], env, cwd=str(world.cwd), base=str(base),
                             timeout=120)
            if taken.code != 0:
                raise Mismatch(f'take が終了値 {taken.code}: {taken.stderr!r}')
            check_self_consistent(taken, world)
            fields = stdout_fields(taken)
            diff = run_reader(world, False, reader_argv('taskmd-diff', world, fields, None), env)
            if diff.code != 0 or b'TASKMD=same' not in diff.stdout:
                raise Mismatch(f'taskmd-diff が same でない: {diff.code} {diff.stdout!r}')
            done = subprocess.run([sys.executable, '-B', str(PENDING), 'scan', '--cwd', str(world.cwd)],
                                  env=dict(os.environ, HOME=str(world.home), XDG_STATE_HOME=str(world.xdg)),
                                  capture_output=True, timeout=120)
            # 終了値 10 は「保護領域の候補がある」。候補の名前は 16 進(name_bytes_hex)で出る。
            if done.returncode != 10 or os.fsencode(os.path.basename(state_of(taken))).hex().encode() not in done.stdout:
                raise Mismatch(f'pending-implementation.py scan が記録を読めない: {done.returncode} {done.stdout[:300]!r}')
            (Path(world.cwd) / world.task).write_bytes(b'changed\n')
            restore_env = side_env(world, {'PATH': '/usr/bin:/bin'}) if bsd_cp else env
            restored = run_reader(world, False, reader_argv('restore-taskmd', world, fields, None), restore_env)
            check_restored(restored, (Path(world.cwd) / world.task).read_bytes(), bsd_cp)
            cleaned = run_reader(world, False, reader_argv('cleanup', world, fields, None), env)
            if cleaned.code != 0 or os.path.exists(state_of(taken)):
                raise Mismatch(f'cleanup が記録を消さない: {cleaned.code} {cleaned.stderr!r}')
            outcome.count += 1
        except Exception as error:  # noqa: BLE001
            outcome.failures.append(f'自己整合/{label}: {type(error).__name__}: {error}')
        finally:
            outcome.seconds += time.monotonic() - started
            A.make_writable(base)
            shutil.rmtree(base, ignore_errors=True)


MAC_NOT_RUN = (
    ('出力の故障', 'Mac では流さない(/dev/full が無い。読み手が閉じたパイプの文は S3I-A の Mac の固定期待で見る)'),
    ('信号', 'Mac では流さない(詰めた FIFO の信号と、観測器で止めた地点の時刻の揺れ)'),
    ('起動するもの の strace・失敗の「書いた印を確かめられない」', 'Mac に strace が無い'),
    ('記録の「hooks の下のフォルダが r だけ」の 2 件', 'BSD の find は、lstat できない名前の扱いが GNU と違いうる'),
    ('失敗の「退避の cp(…)が SIG… で終わる」', 'Mac では流さない(信号の知らせの文の字面は、群「途中」と同じ Linux だけの固定)'),
    ('途中', 'Mac では流さない(決めた回の git で止める時刻の揺れと、道具の文の字面。Linux の full だけ)'),
    ('書けない', 'Mac では流さない(git の起動の直前に止めて権限を替える時刻の揺れ。Linux の full だけ)'),
    ('UTF-8 でない名前・GNU の道具の文・版に依る欄', 'Mac のファイルシステムと道具の版が基準と違う'),
)


def check_self_consistent(result, world):
    """Rust の記録の自己整合(マニフェストの行と実物・ダイジェストの計算し直し・印の欄と stat)。"""
    fields = stdout_fields(result)
    state = state_of(result)
    manifest = Path(state) / 'manifest.tsv'
    if hashlib.sha256(manifest.read_bytes()).hexdigest().encode() != fields[b'MANIFEST_SHA256']:
        raise Mismatch('MANIFEST_SHA256 がマニフェストと合わない')
    if A.snapshot_digest(state).encode() != fields[b'SNAPSHOT_SHA256']:
        raise Mismatch('SNAPSHOT_SHA256 が snapshot と合わない')
    rows = manifest.read_bytes().split(b'\n')[:-1]
    kind, mode, value, pf = rows[0].split(b'\t')
    body = Path(state) / 'taskmd-body'
    if kind != b'T' or value != hashlib.sha256(body.read_bytes()).hexdigest().encode() or \
            mode != b'%o' % stat.S_IMODE(body.stat().st_mode):
        raise Mismatch('マニフェストの T 行が taskmd-body と合わない')
    for row in rows[1:]:
        kind, mode, value, pf = row.split(b'\t')
        name = A.unquote(pf) if pf.startswith(b'"') else pf
        copy = Path(os.fsdecode(os.fsencode(state) + b'/files/' + name))
        if kind == b'f' and hashlib.sha256(copy.read_bytes()).hexdigest().encode() != value:
            raise Mismatch(f'マニフェストの行 {row!r} が退避したファイルと合わない')
    mark = read_mark(state)
    if fields[b'OWNER_MARK'] == b'yes' and (mark is None or b'guard_dev\t<guard>' not in mark[2]):
        raise Mismatch('印の guard の番号が記録の stat と合わない')
    _ = world


# ---- 範囲と main ----

CASE_LISTS = FIXTURES / 'case_lists.json'


def collect_groups(scope):
    groups = {}
    if scope in ('full', 'mac'):
        groups['記録'] = (group_record(), run_case)
        groups['失敗'] = (group_failure(), run_case)
        groups['設定の出典'] = (group_config_origin(), run_case)
        groups['子の環境'] = (group_child_env(), run_case)
        groups['元のリポジトリ'] = (group_repository(), run_repository)
        groups['相互読み'] = (group_cross_read(), run_cross_read)
    if scope == 'full':
        groups['出力の故障'] = (group_output(), run_case)
        groups['信号'] = (group_signal(), run_signal)
    if scope == 'mac':
        for name, (cases, runner) in list(groups.items()):
            groups[name] = ([c for c in cases if not c.mac_skip], runner)
    return groups


def case_lists(scope):
    out = {}
    for name, (cases, _) in collect_groups(scope).items():
        labels = '\n'.join(c.label for c in cases).encode()
        out[name] = {'count': len(cases), 'labels_sha256': hashlib.sha256(labels).hexdigest()}
    return out


def check_case_lists(scope):
    if not CASE_LISTS.exists():
        return ['ケースの一覧(case_lists.json)が無い']
    fixed = json.loads(CASE_LISTS.read_bytes()).get(scope)
    if scope == 'mac' and fixed is None:
        return ['ケースの一覧(case_lists.json)に範囲 mac が無い']
    now = case_lists(scope)
    if fixed != now:
        return [f'範囲 {scope} のケースの一覧が固定と違う: 固定 {fixed} / 今 {now}']
    return []


SELF_TESTS = HERE / 'test_implement_guard_take.py'
SUBJECT = 'implement_guard_take_subject'    # 自己検査が、読み込み済みの比較器を受け取る sys.modules の名前


def run_self_tests(problems, not_run, path=SELF_TESTS):
    """比較器自身の検査を、どの範囲でも流す(S3I-A の比較器の run_self_tests と同じ形)。失敗と 0 件は問題に数え、
    省いた件は名前と理由を未実施に出す。旧版と比べた件数には足さない。比較器は読み込み直さず、このモジュールを渡す。
    検査が変えた値(入口・bash・当たった起動の場所など)は、終わりに元へ戻す。"""
    this = sys.modules[__name__]
    if SUBJECT in sys.modules and path == SELF_TESTS:
        raise AssertionError('比較器の自己検査の中から、同じ自己検査を流そうとした')
    before = sys.modules.get(SUBJECT)
    kept = {name: getattr(this, name) for name in ('FIXTURE', 'BASH', 'REQUIRE_STRACE')}
    kept_a = {name: getattr(A, name) for name in ('FIXTURE', 'BASH', 'TOOLS', 'PREFIX')}
    holders = [(holder, holder.copy()) for holder in (SITE_HITS, _STRACE, _PROBES, _BUDGET)]
    sys.modules[SUBJECT] = this
    try:
        module = load(path, 'implement_guard_take_self_tests')
        suite = unittest.defaultTestLoader.loadTestsFromModule(module)
        result = unittest.TextTestRunner(stream=sys.stderr, verbosity=1).run(suite)
    finally:
        if before is None:
            del sys.modules[SUBJECT]
        else:
            sys.modules[SUBJECT] = before
        for name, value in kept.items():
            setattr(this, name, value)
        for name, value in kept_a.items():
            setattr(A, name, value)
        for holder, value in holders:
            holder.clear()
            holder.update(value)
    not_run.extend(f'比較器の自己検査 {test.id().rsplit(".", 1)[-1]}: {reason}' for test, reason in result.skipped)
    ran = result.testsRun - len(result.skipped)
    print(f'S3I-B: 比較器の自己検査: {ran} 件(省いた {len(result.skipped)} 件)', flush=True)
    if not result.wasSuccessful() or ran <= 0:
        problems.append(f'比較器の自己検査が通らない(流した {ran} 件・失敗 '
                        f'{len(result.failures) + len(result.errors) + len(result.unexpectedSuccesses)} 件)')


def main(argv=None):
    global FIXTURE, BASH, REQUIRE_STRACE
    parser = argparse.ArgumentParser(description='S3I-B: take の旧版と Rust の比較')
    A.add_target(parser)
    parser.add_argument('--scope', choices=('full', 'mac', 'signed'))
    parser.add_argument('--require-strace', action='store_true')
    parser.add_argument('--group', action='append', default=[], help='開発用: 指定した群だけ(終了値 3)')
    parser.add_argument('--case', action='append', default=[], help='開発用: ラベルに含む文字列(終了値 3)')
    parser.add_argument('--print-case-lists', action='store_true')
    parser.add_argument('--skip-selftest', action='store_true', help='開発用: 旧 selftest を流さない(終了値 3)')
    args = parser.parse_args(argv)
    if args.print_case_lists:
        print(json.dumps({s: case_lists(s) for s in ('full', 'mac')}, ensure_ascii=False, indent=1, sort_keys=True))
        return 0
    FIXTURE = A.use_target(args)
    A.FIXTURE = FIXTURE
    REQUIRE_STRACE = args.require_strace
    scope = args.scope or ('full' if LINUX else 'mac')
    if sys.version_info[:2] != (3, 10):
        raise SystemExit('S3I-B: Python 3.10 系で流す(固定期待はその版で測った)')
    if hasattr(os, 'geteuid') and os.geteuid() == 0:
        raise SystemExit('S3I-B: root 以外の利用者で流す')
    check_sources()
    total_started = time.monotonic()
    problems = []
    not_run = []
    run_self_tests(problems, not_run)
    root = str(A.work_root())
    try:
        A.TOOLS = A.Tools(Path(root) / 'tools')
        BASH = A.find_bash4()
        simulated = os.environ.get('S3IB_SIMULATE_NO_BASH4') == '1'
        if simulated:   # 開発用: bash 4.0 以上が無い Mac の道を Linux で模擬する(合格に数えない。終了値 3)
            BASH = None
        A.BASH = BASH
        results = {}
        if scope == 'full':
            different = A.baseline()
            if different:
                problems.append(f'基準の版と違う道具がある(範囲 full は基準の環境で流す): {different}')
        if scope == 'signed':
            outcome = Outcome(kind='self')
            run_signed(root, outcome)
            results['signed'] = outcome
        elif BASH is None:
            outcome = Outcome(kind='self')
            run_signed(root, outcome)
            run_self_layouts(root, outcome)
            outcome.not_run.append('旧版との比較(bash 4.0 以上が無い)')
            results['自己整合'] = outcome
        else:
            if scope == 'mac':
                outcome = Outcome(kind='self')
                outcome.not_run.extend(f'{name}: {reason}' for name, reason in MAC_NOT_RUN)
                results['Mac で流さない物'] = outcome
            problems.extend(check_case_lists(scope))
            for name, (cases, runner) in collect_groups(scope).items():
                if args.group and name not in args.group:
                    continue
                outcome = Outcome()
                cases = [case for case in cases if not args.case or any(c in case.label for c in args.case)]
                if runner is run_signal:
                    run_side_by_side(cases, runner, root, outcome)
                else:
                    for case in cases:
                        runner(case, root, outcome)
                results[name] = outcome
            if not args.group or '起動するもの' in args.group:
                # PATH を絞った Rust と strace の確かめは、Rust の側だけを見る(旧版と比べた件数に数えない)
                outcome = Outcome(kind='self')
                run_launch_set(root, outcome)
                results['起動するもの'] = outcome
            if scope == 'full' and not args.case and (not args.group or '書けない' in args.group):
                outcome = Outcome()
                UNWRITABLE.run(sys.modules[__name__], root, outcome, FIXTURES / 'unwritable.json')
                results['書けない'] = outcome
            if scope == 'full' and not args.case and (not args.group or '途中' in args.group):
                outcome = Outcome()
                MIDWAY.run(sys.modules[__name__], root, outcome, FIXTURES / 'midway.json')
                results['途中'] = outcome
            if scope == 'full' and not args.skip_selftest and (not args.group or '旧 selftest' in args.group):
                # 旧 selftest の 2 通りの流しは、確かめの行を見る(旧版と比べた件数に数えない)
                outcome = Outcome(kind='self')
                run_selftests(root, outcome)
                results['旧 selftest'] = outcome
        if scope == 'full' and not args.group and not args.case:
            table = [site for site, _ in (_SITES or load_launch_sites())]
            unhit = [site['id'] for site in table if site['launched'] and site['id'] not in SITE_HITS]
            print(f'S3I-B: 起動の場所: 表 {len(table)} 件・当たった {len(SITE_HITS)} 件')
            if unhit:
                problems.append(f'起動の場所の表で、起動すると決めた場所が一度も起動されなかった: {unhit}')
        compared = 0
        checked = 0
        for name, outcome in results.items():
            group_compared = outcome.count if outcome.kind != 'self' else 0
            group_checked = outcome.checked + (outcome.count if outcome.kind == 'self' else 0)
            print(f'S3I-B: 群 {name}: 比べた {group_compared} 件・失敗 {len(outcome.failures)} 件・'
                  f'それ以外で確かめた {group_checked} 件・外した cp -L {outcome.skipped_cp} 回・{outcome.seconds:.1f} 秒')
            for failure in outcome.failures:
                print(f'  異常: {failure}')
            for item in outcome.not_run:
                print(f'  未実施: {item}')
            problems.extend(outcome.failures)
            not_run.extend(f'{name}: {item}' for item in outcome.not_run)
            compared += group_compared
            checked += group_checked
    finally:
        A.make_writable(root)
        shutil.rmtree(root, ignore_errors=True)
    seconds = time.monotonic() - total_started
    if compared == 0 and checked == 0:
        problems.append('旧版と比べた件数も、それ以外で確かめた件数も 0')
    print(f'S3I-B: 結果({SYSTEM}・{scope}): 旧版と比べた {compared} 件・それ以外で確かめた {checked} 件・'
          f'未実施 {len(not_run)} 項目・問題 {len(problems)} 件・{seconds:.1f} 秒')
    for item in not_run:
        print(f'S3I-B: 未実施: {item}')
    for problem in problems:
        if problem not in sum((o.failures for o in results.values()), []):
            print(f'異常: {problem}')
    if problems:
        return 1
    if os.environ.get('S3IB_SIMULATE_NO_BASH4') == '1':
        print('S3I-B: bash 4.0 以上が無い道を模擬した(Mac の合格に数えない。終了値 3)')
        return 3
    if args.group or args.case or args.skip_selftest:
        print('S3I-B: 開発用の絞り込み(--group・--case・--skip-selftest)で流したので、合格に数えない(終了値 3)')
        return 3
    return 0


if __name__ == '__main__':
    sys.exit(main())
