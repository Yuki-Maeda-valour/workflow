#!/usr/bin/env python3
"""旧 loop-startup.py の実出力を、場面(ファイルの木・引数・環境)ごとに採る(R4L 用)。

場面は、木を作る手順(`ops`)と、旧スクリプトの 1 回の呼出し(`argv`・`env`・`cwd`)の組。Rust の単体テストは、同じ手順で
自分の一時フォルダに木を作り、本体を同じ引数で動かし、出力と保存ファイルを比べる。作業場所の実パスは `{ROOT}` に置き換え、
実行ごとに変わる値(i-node・時刻・パスの SHA-256)は伏せる(`normalize`。Rust 側の単体テストも同じ関数で伏せる)。

    python3.10 -B native/ci/loop_startup_fixtures/gen_scenarios.py --script plugins/dev-workflow/skills/ship-task/scripts/loop-startup.py --out native/ci/loop_startup_fixtures/scenario_cases.json

リポジトリ直下から、本家 CPython 3.10.11 で流す(前景で流す)。

手順の種類:
  ["mkdir", 相対パス] / ["file", 相対パス, 中身の 16 進] / ["symlink", 相対パス, 向き先(文字列)] / ["fifo", 相対パス]
  ["repo", 相対パス]: `.git`(`HEAD`・`objects/`・`refs/`)を作る(Git は起動しない)
  ["bind", repo, state]: 旧版の入口と同じ流れで `--bind` を行い、保存ファイルを作る(`resolve` の結果を `--expect-*` に渡す)
  ["binding_set", repo, state, [[キーの並び, 値], …]]: 保存ファイルの JSON を直す(値が `{"delete": true}` なら消す)
  ["binding_raw", repo, state, 中身の 16 進]
  ["lock", 相対パス]: その場面の間、`flock(LOCK_EX)` を持つ
  ["nest", 接頭辞, 全体の要素の数, 葉の名前, 形]: `/` から数えた要素がちょうど数の個の深いパスを作る。形は真で `.git` のフォルダ・`"gitfile"` で 8193 バイトの `.git` のファイル・
      `"commondir"` で 8193 バイトの `commondir` を持つ作業ツリー・無ければ空のフォルダ
  ["bindfile", [入れ子のパス], [入れ子のパス], バイト数]: 保存した起動先の記録の置き場所に、そのバイト数の `{}` と空白のファイルを作る(`bind` を通さずに、深い置き場でも作れる)。
  ["bindn", [入れ子のパス], [入れ子のパス]]: `bind` の入れ子の版。["statedir", [入れ子のパス], [入れ子のパス], "共有の管理先の相対", [[mkdir|file, 相対パス, 中身の 16 進], …]]: 状態の置き場の中身
argv の `{"expect": "top"|"repo_admin"|"common"|"management_sha256", "repo": …, "state": …}` は、その場面の始めの
`resolve` の結果で置き換える。
`fail`: `{"at": N}`。標準出力と標準エラーを通した N 回目の `write` だけを `ENOSPC` で失敗させる(`strace` の注入。Rust 側は、
標準出力と標準エラーの代わりが数を共有して、N 回目だけ失敗させる)。`stream` は記録用で、数え方には効かない。
"""
import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile

LIB = None


def normalize(text, root):
    """実行ごとに変わる値を伏せる(Rust 側の同名の関数と同じ規則)。"""
    text = text.replace(root, '{ROOT}')
    text = re.sub(r'\[(?:-?\d+, ){2,}-?\d+\]', '[N]', text)
    text = re.sub(r'[0-9a-f]{16,64}', '<HEX>', text)
    return text


# 1 回の系呼出しに渡すパスの上限(バイト)。Mac は 1 つのパスが 1024 バイト(終わりの NUL を含む)まで、Linux は 4096 バイトまでなので、これより長いパスは、
# 親フォルダを開いた fd からの相対で扱う(木を作る・読む・消す側だけ。比べる対象の引数は、長い絶対パスのまま渡す)。
PATH_PART = 900


def path_parts(path):
    """絶対パスを、つなげて `PATH_PART` バイト以下になる要素の並びごとに分ける。最後の並びは、最後の 1 要素だけ。"""
    names = [name for name in path.split('/') if name]
    parts, part, size = [], [], 0
    for name in names[:-1]:
        length = len(os.fsencode(name)) + 1
        if part and size + length > PATH_PART:
            parts.append('/'.join(part))
            part, size = [], 0
        part.append(name)
        size += length
    return parts + ['/'.join(part)] * bool(part) + names[-1:]


@contextlib.contextmanager
def parent_of(path):
    """系呼出しに渡す (名前, dir_fd)。短いパスは (path, None)。長いパスは、親フォルダまで順に開いて、その fd と最後の要素。"""
    if len(os.fsencode(path)) <= PATH_PART:
        yield path, None
        return
    *parents, name = path_parts(path)
    fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parents:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
        yield name, fd
    finally:
        os.close(fd)


def make_dirs(path, exist_ok=False):
    """`os.makedirs`(長いパスは、1 要素ずつ相対で作る)。"""
    if len(os.fsencode(path)) <= PATH_PART:
        os.makedirs(path, exist_ok=exist_ok)
        return
    names = [name for name in path.split('/') if name]
    fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
    try:
        for index, name in enumerate(names):
            try:
                os.mkdir(name, dir_fd=fd)
            except OSError:
                # 途中の要素は、もうあればそのまま使う(`/` の下の書けない所では `EEXIST` でない失敗になりうるので、開けるかどうかで決める)。
                if index == len(names) - 1 and not exist_ok:
                    raise
            child = os.open(name, os.O_RDONLY | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
    finally:
        os.close(fd)


def open_path(path, mode='r'):
    """組込みの `open`(長いパスは、親フォルダからの相対で開く)。"""
    with parent_of(path) as (name, dir_fd):
        return open(name, mode, opener=lambda target, flags: os.open(target, flags, 0o666, dir_fd=dir_fd))


def remove_path(path):
    """フォルダ(空)かファイルを 1 つ消す。リンクは、リンク自身を消す。"""
    with parent_of(path) as (name, dir_fd):
        if stat.S_ISDIR(os.lstat(name, dir_fd=dir_fd).st_mode):
            os.rmdir(name, dir_fd=dir_fd)
        else:
            os.unlink(name, dir_fd=dir_fd)


def read_link(path):
    with parent_of(path) as (name, dir_fd):
        return os.readlink(name, dir_fd=dir_fd)


def tree_entries(root):
    """木の中の物を (パス, 名前, lstat の値) で 1 つずつ返す(リンクはたどらない。開けないフォルダの中は、`os.walk` と同じく飛ばす)。
    各フォルダは、親を開いた fd からの相対で開く。"""
    stack = []

    def push(target, dir_fd, path):
        try:
            fd = os.open(target, os.O_RDONLY | os.O_DIRECTORY, dir_fd=dir_fd)
        except OSError:
            return
        stack.append((fd, path, os.listdir(fd)))
    try:
        push(root, None, root)
        while stack:
            fd, path, waiting = stack[-1]
            if not waiting:
                stack.pop()
                os.close(fd)
                continue
            name = waiting.pop()
            info = os.lstat(name, dir_fd=fd)
            entry = os.path.join(path, name)
            if stat.S_ISDIR(info.st_mode):
                push(name, fd, entry)
            yield entry, name, info
    finally:
        for fd, _path, _waiting in stack:
            os.close(fd)


def nested(root, prefix, total, leaf):
    """`root/prefix/d/d/…/leaf` の、`/` から数えた要素の数がちょうど `total` になるパス。
    根が 1 段深い機械(Mac の `/tmp` は `/private/tmp` へのリンク)で、`total` に 1 段だけ足りないときは、`prefix` を省いて `root/leaf` にする。"""
    fixed = [c for c in root.split('/') if c] + [c for c in (prefix + '/' + leaf).split('/') if c]
    extra = total - len(fixed)
    if extra == -1:
        return os.path.join(root, leaf)
    if extra < 0:
        raise SystemExit('root が深すぎる: %d > %d' % (len(fixed), total))
    return os.path.join(root, prefix, *(['d'] * extra), leaf)


def hexs(data):
    return data.hex()


CACHE = {}


def build(root, ops, state_run):
    """手順に従って木を作る。`state_run(argv)` は、旧版か Rust 版の入口を動かす。"""
    locks = []
    CACHE.clear()
    for op in ops:
        kind = op[0]
        if kind == 'mkdir':
            make_dirs(os.path.join(root, op[1]), exist_ok=True)
        elif kind == 'file':
            path = os.path.join(root, op[1])
            make_dirs(os.path.dirname(path), exist_ok=True)
            with open_path(path, 'wb') as handle:
                handle.write(bytes.fromhex(op[2]).replace(b'{ROOT}', root.encode()))
        elif kind == 'symlink':
            path = os.path.join(root, op[1])
            make_dirs(os.path.dirname(path), exist_ok=True)
            os.symlink(op[2].replace('{ROOT}', root), path)
        elif kind == 'nest':
            leaf = nested(root, op[1], op[2], op[3])
            make_dirs(leaf, exist_ok=True)
            mode = op[4] if len(op) > 4 else None
            if mode == 'gitfile':
                # `.git` がファイル(8193 バイト。`gitdir: .` と `/` の並び。読みが 3 回になる)。`.` は作業場所自身を指す。
                with open_path(os.path.join(leaf, '.git'), 'wb') as handle:
                    handle.write(b'gitdir: .' + b'/' * (8193 - 9))
            elif mode:
                # 葉を作業ツリーにする(`.git`・`HEAD`・`objects/`・`refs/`)。
                make_dirs(os.path.join(leaf, '.git', 'objects'))
                make_dirs(os.path.join(leaf, '.git', 'refs'))
                with open_path(os.path.join(leaf, '.git', 'HEAD'), 'w') as handle:
                    handle.write('ref: refs/heads/main\n')
                if mode == 'commondir':
                    # `commondir` が 8193 バイト(読みが 3 回になる)。共有の管理先は、根の直下の `cm`(浅い)。
                    # 刻みの数は、共有の管理先の `/` からの段の数でも変わる。いつも 3 段にするため、根がもう 3 段の機械(Mac)では、根そのものを使う。
                    shared = os.path.join(root, 'cm') if len([c for c in root.split('/') if c]) == 2 else root
                    make_dirs(shared, exist_ok=True)
                    head = shared.encode()
                    with open_path(os.path.join(leaf, '.git', 'commondir'), 'wb') as handle:
                        handle.write(head + b'/' * (8193 - len(head)))
        elif kind == 'bindn':
            # `bind` の入れ子の版: 入れ子のパスは [接頭辞, 全体の要素の数, 葉の名前]。
            repo, state = nested(root, *op[1]), nested(root, *op[2])
            got = expects(state_run, repo, state)
            state_run(['--repo', repo, '--state-base', state, '--bind'] + got)
        elif kind == 'bindfile':
            # 保存した起動先の記録の置き場所に、`op[3]` バイトの `{}` と空白のファイルを作る(中身は読まれるだけで、読んだ後に「不正」で止まる)。
            repo, state = nested(root, *op[1]), nested(root, *op[2])
            name = '.repo-bind-' + hashlib.sha256(os.fsencode(repo)).hexdigest() + '.json'
            with open_path(os.path.join(state, name), 'wb') as handle:
                handle.write(b'{}' + b' ' * (op[3] - 2))
        elif kind == 'statedir':
            # 状態の置き場(`<state>/<state_id>`)の中身を作る。`op[3]` は共有の管理先(`common`)の、`--repo` からの相対(`.git` か空)。
            repo, state = nested(root, *op[1]), nested(root, *op[2])
            common = os.path.join(repo, op[3]) if op[3] else repo
            sid = hashlib.sha256(os.fsencode(common)).hexdigest()[:16]
            base = os.path.join(state, sid)
            make_dirs(base, exist_ok=True)
            for entry in op[4]:
                path = os.path.join(base, entry[1])
                if entry[0] == 'mkdir':
                    make_dirs(path, exist_ok=True)
                else:
                    make_dirs(os.path.dirname(path), exist_ok=True)
                    with open_path(path, 'wb') as handle:
                        handle.write(bytes.fromhex(entry[2]))
        elif kind == 'chain':
            # 向き先 `op[3]` へ、`op[2]` 個のリンクをつなぐ(`c1` → `c2` → … → 向き先)。先頭は `op[1]/c1`。
            base = os.path.join(root, op[1])
            make_dirs(base, exist_ok=True)
            for i in range(1, op[2] + 1):
                target = ('c%d' % (i + 1)) if i < op[2] else op[3].replace('{ROOT}', root)
                os.symlink(target, os.path.join(base, 'c%d' % i))
        elif kind == 'fifo':
            os.mkfifo(os.path.join(root, op[1]))
        elif kind == 'repo':
            base = os.path.join(root, op[1], '.git')
            make_dirs(os.path.join(base, 'objects'))
            make_dirs(os.path.join(base, 'refs'))
            with open_path(os.path.join(base, 'HEAD'), 'w') as handle:
                handle.write('ref: refs/heads/main\n')
        elif kind == 'lock':
            fd = os.open(os.path.join(root, op[1]), os.O_RDONLY)
            fcntl.flock(fd, fcntl.LOCK_EX)
            locks.append(fd)
        elif kind in ('bind', 'binding_set', 'binding_raw'):
            repo, state = os.path.join(root, op[1]), os.path.join(root, op[2])
            if kind == 'bind':
                got = expects(state_run, repo, state)
                CACHE[(json.dumps(op[1]), json.dumps(op[2]))] = got
                state_run(['--repo', repo, '--state-base', state, '--bind'] + got)
            else:
                found = [n for n in os.listdir(state) if n.startswith('.repo-bind-')]
                path = os.path.join(state, found[0])
                if kind == 'binding_raw':
                    with open_path(path, 'wb') as handle:
                        handle.write(bytes.fromhex(op[3]))
                else:
                    with open_path(path) as handle:
                        value = json.load(handle)
                    for keys, new in op[3]:
                        target = value
                        for key in keys[:-1]:
                            target = target[key]
                        if isinstance(new, dict) and new.get('delete'):
                            del target[keys[-1]]
                        else:
                            target[keys[-1]] = new
                    with open_path(path, 'w') as handle:
                        json.dump(value, handle)
        else:
            raise SystemExit('未知の手順: %r' % (op,))
    return locks


def expects(state_run, repo, state):
    code, out, _ = state_run(['--repo', repo, '--state-base', state])
    if code != 0:
        raise SystemExit('始めの resolve が失敗: %r' % out)
    result = json.loads(out)
    return ['--expect-top', result['top'], '--expect-repo-admin', result['repo_admin'],
            '--expect-common', result['common'], '--expect-management-sha256', result['management_sha256']]


def argv_of(root, tokens, state_run):
    out = []
    for token in tokens:
        if isinstance(token, dict) and 'nested' in token:
            out.append(nested(root, *token['nested']))
        elif isinstance(token, dict):
            key = (json.dumps(token['repo']), json.dumps(token['state']))
            if key not in CACHE:
                repo = nested(root, *token['repo']) if isinstance(token['repo'], list) else os.path.join(root, token['repo'])
                state = nested(root, *token['state']) if isinstance(token['state'], list) else os.path.join(root, token['state'])
                CACHE[key] = expects(state_run, repo, state)
            flag = '--expect-' + token['expect'].replace('_', '-')
            out.append(CACHE[key][CACHE[key].index(flag) + 1])
        else:
            out.append(token.replace('{ROOT}', root))
    return out


def snapshot_files(root):
    """木の中の保存ファイル(`.repo-bind-*.json`)の名前・mode・中身。"""
    found = []
    for path, name, info in sorted(tree_entries(root)):
        if name.startswith('.repo-bind-'):
            with open_path(path, 'rb') as handle:
                found.append([os.path.relpath(path, root), stat.S_IMODE(info.st_mode), handle.read().decode('utf-8', 'surrogateescape')])
    return found


def deep(n):
    return '5b' * n + '5d' * n


def scenarios():
    s = []

    def add(name, ops, argv, env=None, cwd=None, fail=None):
        # `fail`: `{"stream": "stdout"|"stderr", "at": N}`。N 回目の `write` だけを `ENOSPC` で失敗させる(strace の注入)。
        s.append({'name': name, 'ops': ops, 'argv': argv, 'env': env or {}, 'cwd': cwd, 'fail': fail})

    base = [['repo', 'r'], ['mkdir', 'state']]
    full = ['--repo', '{ROOT}/r', '--state-base', '{ROOT}/state']
    ex = lambda: [{'expect': k, 'repo': 'r', 'state': 'state'} for k in ()]
    bind_args = ['--repo', '{ROOT}/r', '--state-base', '{ROOT}/state', '--bind']
    for key in ('top', 'repo_admin', 'common', 'management_sha256'):
        bind_args += ['--expect-' + key.replace('_', '-'), {'expect': key, 'repo': 'r', 'state': 'state'}]
    add('resolve: 通常', base, full)
    add('bind: 初回', base, bind_args)
    add('bind: 保存済みのときは書かない', base + [['bind', 'r', 'state']], bind_args)
    add('resolve: 保存済み', base + [['bind', 'r', 'state']], full)
    add('bind: 期待が違う', base, ['--repo', '{ROOT}/r', '--state-base', '{ROOT}/state', '--bind', '--expect-top', 'x',
                               '--expect-repo-admin', 'y', '--expect-common', 'z', '--expect-management-sha256', 'w'])
    add('bind: 期待が足りない', base, full + ['--bind', '--expect-top', 'x'])
    add('resolve: 相対の --repo と --state-base', base, ['--repo', 'r', '--state-base', 'state'], cwd='')
    add('resolve: リンクを通した --repo', base + [['symlink', 'link', 'r']], ['--repo', '{ROOT}/link', '--state-base', '{ROOT}/state'])
    add('resolve: 先頭の //', base, ['--repo', '/' + '{ROOT}/r', '--state-base', '{ROOT}/state'])
    add('resolve: --repo が無い', [['mkdir', 'state']], ['--repo', '{ROOT}/none', '--state-base', '{ROOT}/state'])
    add('resolve: --state-base が無い', [['repo', 'r']], full)
    add('resolve: --repo=-- は TypeError', base, ['--repo=--', '--state-base', '{ROOT}/state'])
    add('resolve: --state-base=-- は TypeError', base, ['--repo', '{ROOT}/r', '--state-base=--'])
    add('Stop: bare', [['mkdir', 'b'], ['mkdir', 'b/objects'], ['mkdir', 'b/refs'], ['file', 'b/HEAD', ''], ['mkdir', 'state']],
        ['--repo', '{ROOT}/b', '--state-base', '{ROOT}/state'])
    add('Stop: not-toplevel', base + [['mkdir', 'r/sub']], ['--repo', '{ROOT}/r/sub', '--state-base', '{ROOT}/state'])
    add('Stop: not-git', [['mkdir', 'x'], ['mkdir', 'state']], ['--repo', '{ROOT}/x', '--state-base', '{ROOT}/state'])
    # .git のファイル(worktree)
    git = lambda hex_: [['mkdir', 'w'], ['file', 'w/.git', hex_], ['mkdir', 'adm'], ['mkdir', 'state']]
    wt = ['--repo', '{ROOT}/w', '--state-base', '{ROOT}/state']
    add('.git のファイル: 絶対', git(hexs(b'gitdir: {ROOT}/adm\n')), wt)
    add('.git のファイル: 相対', git(hexs(b'gitdir: ../adm\n')), wt)
    add('.git のファイル: 接頭が違う', git(hexs(b'/x\n')), wt)
    add('.git のファイル: 空', git(hexs(b'gitdir: \n')), wt)
    add('.git のファイル: NUL', git(hexs(b'gitdir: a\0b\n')), wt)
    add('.git のファイル: CR', git(hexs(b'gitdir: a\rb\n')), wt)
    add('.git のファイル: CRLF', git(hexs(b'gitdir: ../adm\r\n')), wt)
    add('.git のファイル: 非 UTF-8', git(hexs(b'gitdir: ../ad\xffm\n')), wt)
    add('.git のファイル: 65536 バイト', git(hexs(b'gitdir: ../adm' + b'/' * (65536 - 14))), wt)
    add('.git のファイル: 65537 バイト', git(hexs(b'gitdir: ../adm' + b'/' * (65537 - 14))), wt)
    # commondir
    cd = lambda hex_: base + [['mkdir', 'common'], ['file', 'r/.git/commondir', hex_]]
    add('commondir: 相対', cd(hexs(b'../../common\n')), full)
    add('commondir: 絶対', cd(hexs(b'{ROOT}/common\n')), full)
    add('commondir: 空', cd(hexs(b'\n')), full)
    add('commondir: 無いフォルダ', cd(hexs(b'../nope\n')), full)
    # 状態の置き場
    st = base + [['mkdir', 'state/@']]
    add('状態の置き場: lock が通常ファイル', base, full)
    add('保存済みと違う: 起動先', base + [['bind', 'r', 'state'], ['binding_set', 'r', 'state', [[['top'], '/x']]]], full)
    add('保存済みと違う: 入力', base + [['bind', 'r', 'state'], ['binding_set', 'r', 'state', [[['input'], '/x']]]], full)
    add('保存済みと違う: 管理先', base + [['bind', 'r', 'state'], ['binding_set', 'r', 'state', [[['repo_admin'], '/x']]]], full)
    add('保存済みと違う: 共有管理先', base + [['bind', 'r', 'state'], ['binding_set', 'r', 'state', [[['common'], '/x']]]], full)
    add('保存済みと違う: 管理入口', base + [['bind', 'r', 'state'], ['binding_set', 'r', 'state', [[['management', 'dotgit'], [1, 2, 3]]]]], full)
    add('保存済み: 管理入口の余分なキーは通る', base + [['bind', 'r', 'state'], ['binding_set', 'r', 'state', [[['management', 'extra'], 1]]]], full)
    add('保存済み: 管理入口のキーが欠けた', base + [['bind', 'r', 'state'], ['binding_set', 'r', 'state', [[['management', 'commondir'], {'delete': True}]]]], full)
    add('保存済み: state_root の余分なキー', base + [['bind', 'r', 'state'], ['binding_set', 'r', 'state', [[['state_root', 'extra'], 1]]]], full)
    add('保存済み: state_root が欠けた', base + [['bind', 'r', 'state'], ['binding_set', 'r', 'state', [[['state_root'], {'delete': True}]]]], full)
    add('保存済み: schema が 2.0 は通る', base + [['bind', 'r', 'state'], ['binding_set', 'r', 'state', [[['schema'], 2.0]]]], full)
    add('保存済み: schema が true は不正', base + [['bind', 'r', 'state'], ['binding_set', 'r', 'state', [[['schema'], True]]]], full)
    add('保存済み: schema が "2" は不正', base + [['bind', 'r', 'state'], ['binding_set', 'r', 'state', [[['schema'], '2']]]], full)
    add('保存済み: input が数', base + [['bind', 'r', 'state'], ['binding_set', 'r', 'state', [[['input'], 5]]]], full)
    add('保存済み: management が無い', base + [['bind', 'r', 'state'], ['binding_set', 'r', 'state', [[['management'], {'delete': True}]]]], full)
    for label, raw in [('空', b''), ('x', b'x'), ('配列', b'[]'), ('NaN', b'{"schema": NaN}'), ('壊れた UTF-8', b'\xff'),
                       ('後ろに余り', b'{} x'), (':が無い', b'{"a" 1}'), ('入れ子の値が無い', b'[1,]'),
                       ('入れ子 992', bytes.fromhex(deep(992))), ('入れ子 993', bytes.fromhex(deep(993))),
                       ('桁 4300', b'{"schema": ' + b'9' * 4300 + b'}'), ('桁 4301', b'{"schema": ' + b'9' * 4301 + b'}')]:
        add('保存ファイル: ' + label, base + [['bind', 'r', 'state'], ['binding_raw', 'r', 'state', hexs(raw)]], full)
    add('bind 中の保存ファイル: 入れ子 991', base + [['bind', 'r', 'state'], ['binding_raw', 'r', 'state', deep(991)]], bind_args)
    add('bind 中の保存ファイル: 入れ子 992', base + [['bind', 'r', 'state'], ['binding_raw', 'r', 'state', deep(992)]], bind_args)
    # 標準エラーへの `ERROR` の行の書き出しが失敗する(連鎖の呼出履歴)。N 回目の書き出しだけが失敗する。
    err1 = {'stream': 'stderr', 'at': 1}
    add('書き出しの失敗: Stop(not-git)', [['mkdir', 'x'], ['mkdir', 'state']], ['--repo', '{ROOT}/x', '--state-base', '{ROOT}/state'], fail=err1)
    add('書き出しの失敗: OSError(無い --repo)', [['mkdir', 'state']], ['--repo', '{ROOT}/none', '--state-base', '{ROOT}/state'], fail=err1)
    add('書き出しの失敗: OSError(無い --state-base の bind)', [['repo', 'r']], ['--repo', '{ROOT}/r', '--state-base', '{ROOT}/none', '--bind', '--expect-top', 'a', '--expect-repo-admin', 'b', '--expect-common', 'c', '--expect-management-sha256', 'd'], fail=err1)
    add('書き出しの失敗: bind の期待が足りない', base, full + ['--bind'], fail=err1)
    add('書き出しの失敗: bind の期待が違う', base, ['--repo', '{ROOT}/r', '--state-base', '{ROOT}/state', '--bind', '--expect-top', 'x', '--expect-repo-admin', 'y', '--expect-common', 'z', '--expect-management-sha256', 'w'], fail=err1)
    add('書き出しの失敗: --repo=-- の TypeError', base, ['--repo=--', '--state-base', '{ROOT}/state'], fail=err1)
    add('書き出しの失敗: リンクの連鎖の RecursionError', base + [['chain', 'l', 993, '{ROOT}/r']], ['--repo', '{ROOT}/l/c1', '--state-base', '{ROOT}/state'], fail=err1)
    add('書き出しの失敗: 刻みの Stop', [['nest', 'n', 51, 'r', True], ['nest', 'm', 49, 's']], ['--repo', {'nested': ['n', 51, 'r']}, '--state-base', {'nested': ['m', 49, 's']}], fail=err1)
    add('書き出しの失敗: 管理先を示すファイルが大きい', [['mkdir', 'w'], ['file', 'w/.git', hexs(b'gitdir: ../adm' + b'/' * (65537 - 14))], ['mkdir', 'adm'], ['mkdir', 'state']], wt, fail=err1)
    add('書き出しの失敗: 管理先を示すファイルの読み', [['mkdir', 'w'], ['file', 'w/.git', hexs(b'gitdir: ../nope\n')], ['mkdir', 'state']], wt, fail=err1)
    add('書き出しの失敗: lock がフォルダ', base + [['mkdir', 'state/@'], ['mkdir', 'state/@/lock']], full, fail=err1)
    add('書き出しの失敗: 保存済みと違う', base + [['bind', 'r', 'state'], ['binding_set', 'r', 'state', [[['management', 'dotgit'], [1, 2, 3]]]]], full, fail=err1)
    for label, raw in [('空', b''), ('x', b'x'), ('後ろに余り', b'{} x'), (':が無い', b'{"a" 1}'), ('入れ子の値が無い', b'[1,]'),
                       ('壊れた UTF-8', b'\xff'), ('BOM の後が壊れた', b'\xef\xbb\xbf\xff'),
                       ('UTF-16LE(BOM 無し)が切れた', b'{\x00"\x00a'), ('UTF-16BE(BOM 無し)が切れた', b'\x00{\x00"\x00a'),
                       ('UTF-32LE(BOM 無し)が切れた', b'{\x00\x00\x00"\x00\x00'), ('UTF-32BE(BOM 無し)が切れた', b'\x00\x00\x00{\x00\x00\x00"\x00'),
                       ('UTF-16(BOM 有り)が切れた', b'\xff\xfe{\x00"'), ('UTF-32(BOM 有り)が切れた', b'\xff\xfe\x00\x00{\x00\x00\x00"'),
                       ('入れ子 993', bytes.fromhex(deep(993))), ('桁 4301', b'{"schema": ' + b'9' * 4301 + b'}'),
                       ('不正', b'[]')]:
        add('書き出しの失敗: 保存ファイル ' + label, base + [['bind', 'r', 'state'], ['binding_raw', 'r', 'state', hexs(raw)]], full, fail=err1)
    for a in (['--repo', 'a'], ['--repo'], ['--re', 'x'], ['--bind=1', '--repo', 'a', '--state-base', 'b'], ['-hx'],
              ['--repo', 'a', '--state-base', 'b', '--bad'], ['-h', '--bad']):
        for at in (1, 2):
            add('書き出しの失敗: 引数 %s の %d 回目' % (' '.join(a), at), [], a, fail={'stream': 'stderr', 'at': at})
            add('書き出しの失敗: 引数 %s の %d 回目(PYTHONUNBUFFERED=1)' % (' '.join(a), at), [], a,
                env={'PYTHONUNBUFFERED': '1'}, fail={'stream': 'stderr', 'at': at})
    add('書き出しの失敗: --help(PYTHONUNBUFFERED=1)', [], ['--help'], env={'PYTHONUNBUFFERED': '1'}, fail={'stream': 'stdout', 'at': 1})
    # 状態の置き場の中身(`@` は状態の置き場の名前に置き換わる)
    sp = lambda *ops: base + [['mkdir', 'state/@']] + list(ops)
    add('状態の置き場: あるだけ', sp(), full)
    add('状態の置き場: lock', sp(['file', 'state/@/lock', '']), full)
    add('状態の置き場: lock を持たれている', sp(['file', 'state/@/lock', ''], ['lock', 'state/@/lock']), full)
    add('状態の置き場: stop-mark', sp(['file', 'state/@/stop-mark.md', '78']), full)
    add('状態の置き場: stop-mark がフォルダ', sp(['mkdir', 'state/@/stop-mark.md']), full)
    add('状態の置き場: inflight が空', sp(['mkdir', 'state/@/inflight']), full)
    add('状態の置き場: inflight に meta だけ', sp(['mkdir', 'state/@/inflight'], ['file', 'state/@/inflight/meta', '6d']), full)
    inflight = sp(['mkdir', 'state/@/inflight'], ['file', 'state/@/inflight/meta', '6d'], ['file', 'state/@/inflight/base.json', '7b7d'])
    add('状態の置き場: inflight がそろっている', inflight, full)
    add('状態の置き場: --reject-inflight', inflight, full + ['--reject-inflight'])
    add('状態の置き場: bind と --reject-inflight', inflight, bind_args + ['--reject-inflight'])
    add('状態の置き場: inflight がファイル', sp(['file', 'state/@/inflight', '78']), full)
    add('状態の置き場: lock がフォルダ', sp(['mkdir', 'state/@/lock']), full)
    add('状態の置き場: lock がリンク', sp(['symlink', 'state/@/lock', 'x']), full)
    add('状態の置き場: last-verified.json がリンク', sp(['symlink', 'state/@/last-verified.json', 'x']), full)
    add('状態の置き場: last-verified.json がファイル', sp(['file', 'state/@/last-verified.json', '7b7d']), full)
    add('状態の置き場: 無関係なファイルを足しても同じ', sp(['file', 'state/@/other', '78'], ['file', 'state/other', '78']), full)
    # 刻み(4k + 6t + 12。t は --repo の要素の数、k は --state-base の要素の数。前提: `.git` がフォルダの作業場所。`.git` がファイル(8193 バイト。読みが 3 回)なら 6t + 4k + 11。`check_loop_startup.py` の同じ式)
    for t, k, label in ((50, 50, '512 回目で通る'), (51, 49, '513 回目で止まる')):
        add('刻み: ' + label, [['nest', 'n', t, 'r', True], ['nest', 'm', k, 's']],
            ['--repo', {'nested': ['n', t, 'r']}, '--state-base', {'nested': ['m', k, 's']}])
    # リンクの連鎖
    for n, label in ((992, '992 個は通る'), (993, '993 個は RecursionError')):
        add('リンクの連鎖: --repo に %s' % label, base + [['chain', 'l', n, '{ROOT}/r']],
            ['--repo', '{ROOT}/l/c1', '--state-base', '{ROOT}/state'])
        add('リンクの連鎖: --state-base に %s' % label, base + [['chain', 'l', n, '{ROOT}/state']],
            ['--repo', '{ROOT}/r', '--state-base', '{ROOT}/l/c1'])
    for n, label in ((991, '991 個は通る'), (992, '992 個は RecursionError')):
        ba = ['--repo', '{ROOT}/l/c1', '--state-base', '{ROOT}/state', '--bind']
        for key in ('top', 'repo_admin', 'common', 'management_sha256'):
            ba += ['--expect-' + key.replace('_', '-'), {'expect': key, 'repo': 'r', 'state': 'state'}]
        add('リンクの連鎖: --bind の --repo に %s' % label, base + [['bind', 'r', 'state'], ['chain', 'l', n, '{ROOT}/r']], ba)
    return s


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--python', default=sys.executable)
    parser.add_argument('--script', required=True)
    parser.add_argument('--out', required=True)
    options = parser.parse_args()
    cases = scenarios()
    script = os.path.abspath(options.script)
    env0 = {'PATH': os.environ.get('PATH', ''), 'LC_ALL': 'C.UTF-8'}
    results = []
    for case in cases:
        root = tempfile.mkdtemp(prefix='r4l-gen-')
        root = os.path.realpath(root)
        try:
            def run(argv, env=None, cwd=None, fail=None):
                prefix = []
                if fail:
                    prefix = ['strace', '-f', '-e', 'trace=write', '-e', 'inject=write:error=ENOSPC:when=%d' % fail['at'],
                              '-o', '/dev/null']
                proc = subprocess.run(prefix + [options.python, script] + argv, capture_output=True,
                                      env=dict(env0, **(env or {})), cwd=cwd)
                return proc.returncode, proc.stdout.decode('utf-8', 'surrogateescape'), proc.stderr.decode('utf-8', 'surrogateescape')
            # `state/@` は状態の置き場の名前に置き換える(`state_id` は、`common` のパスで決まる)。
            def fix_ops(ops):
                fixed = []
                for op in ops:
                    if len(op) > 1 and isinstance(op[1], str) and '@' in op[1]:
                        state_id = hashlib.sha256(os.path.join(root, 'r', '.git').encode()).hexdigest()[:16]
                        op = [op[0], op[1].replace('@', state_id)] + op[2:]
                    fixed.append(op)
                return fixed
            locks = build(root, fix_ops(case['ops']), run)
            argv = argv_of(root, case['argv'], run)
            cwd = os.path.join(root, case['cwd']) if case['cwd'] is not None else None
            before = snapshot_files(root)
            code, out, err = run(argv, case['env'], cwd, case['fail'])
            after = [f for f in snapshot_files(root)]
            for fd in locks:
                os.close(fd)
            err = err.replace(script, 'loop-startup.py')
            lib = subprocess.run([options.python, '-c', 'import sysconfig;print(sysconfig.get_paths()["stdlib"])'],
                                 capture_output=True).stdout.decode().strip()
            err = err.replace(lib, '<CPython3.10>')
            results.append({
                'name': case['name'], 'ops': case['ops'], 'argv': case['argv'], 'env': case['env'], 'cwd': case['cwd'],
                'fail': case['fail'],
                'code': code, 'stdout': normalize(out, root), 'stderr': normalize(err, root),
                'created': [[normalize(p, root), m, normalize(c, root)] for p, m, c in after
                            if p not in [b[0] for b in before]],
            })
        finally:
            shutil.rmtree(root, ignore_errors=True)
    with open(options.out, 'w') as handle:
        json.dump({'cases': results}, handle, ensure_ascii=False, indent=0)
        handle.write('\n')
    print(len(results), 'cases')
    return 0


if __name__ == '__main__':
    sys.exit(main())
