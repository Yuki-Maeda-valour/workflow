"""R4P(#601)の比較で使う、使い捨てのフォルダの木。判定は木を変えないので、旧版と Rust で同じ木を使う。"""
import os
from pathlib import Path
import shutil
import stat

CHAIN = 3000
# 旧版が 1 回の判定で見る中身の数の上限
ITEMS = 20000


def write(path, data=''):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data, encoding='utf-8')


def path_limit():
    """全体のパスの上限(終わりの NUL を含むバイト数)。Linux 4,096・Mac 1,024。"""
    return os.pathconf('/', 'PC_PATH_MAX')


class World:
    def __init__(self, base):
        self.base = Path(os.path.realpath(base))
        self.wt = self.base / 'worktree'
        self.pr = self.base / 'plugin'
        self.outside = self.base / 'outside'
        self.start = self.base / 'start'
        self.logs = self.base / 'logs'
        self.closed = []
        for path in (self.wt, self.pr, self.outside, self.start, self.logs):
            path.mkdir(parents=True)
        self.build()

    def link(self, target, *parts):
        path = self.wt.joinpath(*parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, path)

    def build(self):
        wt = self.wt
        for name in ('safe.txt', 'b.txt', 'with space.txt', '日本.txt', 'star*.txt', '-dash', 'ordinary/deep/file.txt', 'ordinary/a.txt', 'sub/x.txt', 'sub/safe.txt',
                     '.claude/reviews/out.md', '.claude/reviews/keep/a.md', '.claude/reviews/.git/config', '.claude/worktrees/w1/f', '.claude/grasp.md',
                     '.claude/.understand-project-done', '.claude/settings.json', '.claude/child/x', '.git/config', '.git/hooks/x', '.config/git/config', '.config/other/x',
                     '.mcp.json', '.npmrc', 'lefthook.yml', 'nested/.claude/settings.json', 'nested/reviews/x', 'dot/.hidden',
                     'tree/prot/.claude/settings.json', 'tree/gitdir/.git/config', 'tree/gitconf/.config/git/x', 'tree/name/.npmrc', 'tree/clean/a/b/c.txt', 'tree/clean/d.txt',
                     'tree/wtree/.claude/worktrees/x/f', 'tree/two/.git/a', 'tree/two/z/.mcp.json', 'locked/noread/x', 'locked/noenter/x', 'locked/noenter/d/y', 'locked/fine/x'):
            write(wt / name, 'x')
        for name in ('empty', '.claude/reviews/void', '.vscode', 'tree/void'):
            (wt / name).mkdir(parents=True)
        for target, name in (('safe.txt', 'safe-link'), ('.claude/settings.json', 'one'), ('one', 'multi'), ('ordinary', 'dir-link'), ('dir-link', 'dir-multi'), ('../outside/file', 'out-link'),
                             ('../outside', 'out-dir'), ('../plugin/skills', 'plugin-link'), ('.claude', 'claude-link'), ('.claude/reviews', 'reviews-link'), ('.', 'wt-link'),
                             ('missing', 'dangling'), ('.claude/none', 'dangling-protected'), ('loop', 'loop'), ('/dev/null', 'null-link'), ('.git', 'tree/links/g'), ('../../safe.txt', 'tree/links/s'),
                             ('../settings.json', '.claude/reviews/protected-link'), ('out.md', '.claude/reviews/plain-link'), ('.claude/settings.json', '-alias'), ('safe.txt', '-safe'),
                             ('../a.md', '.claude/reviews/linked/child'), ('.claude/settings.json', '--path=alias'), ('.claude/settings.json', 'git-link'), ('sub', 'sub-link'), ('.claude/settings.json', 'v')):
            self.link(target, name)
        for name in ('skills/x.md', 'skills/ship-task/scripts/a.py', '.claude/settings.json', '日本.md'):
            write(self.pr / name, 'x')
        for target, name in ((wt / '.claude/settings.json', 'to-protected'), (wt / 'safe.txt', 'to-safe'), (self.outside, 'to-out'), (wt / 'ordinary', 'to-ordinary')):
            os.symlink(target, self.pr / name)
        write(self.outside / 'file', 'x')
        write(self.outside / 'dir/file', 'x')
        os.symlink(wt, self.base / 'wt-alias')
        os.symlink(self.pr, self.base / 'pr-alias')
        os.symlink(wt, self.outside / 'to-wt')
        # 同じ名前で始まる隣のフォルダ
        write(self.base / 'worktree-near/file', 'x')
        write(self.base / 'plugin-near/file', 'x')
        # 中身の数の上限ちょうどのフォルダ
        (self.pr / 'many').mkdir()
        for index in range(ITEMS):
            os.close(os.open(self.pr / f'many/{index}', os.O_WRONLY | os.O_CREAT, 0o600))
        write(self.pr / 'single/x')
        self.deep = {name: self.deep_tree(name) for name in ('file-last', 'file-over', 'dir-last', 'dir-over', 'dir-child')}
        (wt / 'chain').mkdir()
        for name, target in (('l', wt / 'safe.txt'), ('d', wt / 'sub'), ('p', self.pr), ('w', wt)):
            self.chain(name, target)
        for name, mode in (('noread', 0o300), ('noenter', 0o600)):
            path = wt / 'locked' / name
            os.chmod(path, mode)
            self.closed.append(path)

    def chain(self, name, target):
        """`<名><n>` が n 段のリンクで `target` へ届く連なり。"""
        root = self.wt / 'chain'
        os.symlink(target, root / f'{name}1')
        for index in range(2, CHAIN + 1):
            os.symlink(f'{name}{index - 1}', root / f'{name}{index}')

    def deep_tree(self, kind):
        """末端の全体のパスが、上限の直前(`-last`)と直後(`-over`)になる木。長いパスは、今のフォルダを移しながら作る。"""
        top = self.wt / 'deep' / kind
        top.mkdir(parents=True)
        limit = path_limit() - 1 + (kind.endswith('-over'))
        left = limit - len(os.fsencode(top))
        folder = os.open(top, os.O_RDONLY | os.O_DIRECTORY)
        try:
            while left > 300:
                name = 'd' * 199
                os.mkdir(name, dir_fd=folder)
                child = os.open(name, os.O_RDONLY | os.O_DIRECTORY, dir_fd=folder)
                os.close(folder)
                folder = child
                left -= 200
            if left > 200:
                name = 'e' * 99
                os.mkdir(name, dir_fd=folder)
                child = os.open(name, os.O_RDONLY | os.O_DIRECTORY, dir_fd=folder)
                os.close(folder)
                folder = child
                left -= 100
            name = 'z' * (left - 1)
            if kind.startswith('file'):
                os.close(os.open(name, os.O_WRONLY | os.O_CREAT, 0o600, dir_fd=folder))
            else:
                os.mkdir(name, dir_fd=folder)
                if kind == 'dir-child':
                    child = os.open(name, os.O_RDONLY | os.O_DIRECTORY, dir_fd=folder)
                    os.close(os.open('c', os.O_WRONLY | os.O_CREAT, 0o600, dir_fd=child))
                    os.close(child)
        finally:
            os.close(folder)
        return top

    def close(self):
        for path in self.closed:
            os.chmod(path, 0o700)
        shutil.rmtree(self.base)


def snapshot(root, skip=()):
    """フォルダの一覧・種類・権限・中身・リンクの先。長いパスでも読めるように、開いたフォルダから名前で降りる。"""
    out = {}
    stack = [(os.open(root, os.O_RDONLY | os.O_DIRECTORY), '')]
    while stack:
        fd, prefix = stack.pop()
        try:
            for name in sorted(os.listdir(fd)):
                key = f'{prefix}/{name}'
                if key in skip:
                    continue
                try:
                    info = os.lstat(name, dir_fd=fd)
                except PermissionError:
                    out[key] = 'unreadable'
                    continue
                mode = info.st_mode
                value = None
                if stat.S_ISLNK(mode):
                    value = os.readlink(name, dir_fd=fd)
                elif stat.S_ISREG(mode):
                    try:
                        handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd)
                        with open(handle, 'rb') as file:
                            value = file.read()
                    except PermissionError:
                        value = 'unreadable'
                elif stat.S_ISDIR(mode):
                    try:
                        stack.append((os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd), key))
                    except PermissionError:
                        value = 'unreadable'
                out[key] = (mode, info.st_size if stat.S_ISREG(mode) else 0, info.st_ino, value)
        finally:
            os.close(fd)
    return out
