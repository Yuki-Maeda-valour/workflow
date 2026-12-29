"""R4P-2(#602)の比較で使う、使い捨ての Git のリポジトリとプラグインの木。判定は木を変えないので、旧版と Rust で同じ木を使う。"""
import os
from pathlib import Path
import shutil
import subprocess
import sys

CHAIN = 1400
HERE = Path(__file__).resolve().parent
REPO = 'github.com/acme/app'
URLS = {
    'https': 'https://github.com/acme/app.git', 'https-plain': 'https://github.com/acme/app', 'https-slash': 'https://github.com/acme/app/', 'upper-host': 'https://GitHub.com/acme/app.git', 'upper-path': 'https://github.com/Acme/App.git',
    'ssh': 'ssh://git@github.com/acme/app.git', 'scp': 'git@github.com:acme/app.git', 'port': 'https://github.com:8443/acme/app.git', 'user': 'https://user@github.com/acme/app.git', 'password': 'https://u:p@github.com/acme/app.git', 'other': 'https://github.com/acme/other.git',
    'other-host': 'https://example.com/acme/app.git', 'near-host': 'https://github.com.example.com/acme/app.git', 'file': 'file:///github.com/acme/app', 'path': '/github.com/acme/app', 'relative': '../github.com/acme/app', 'ext': 'ext::true', 'http': 'http://github.com/acme/app.git',
    'git': 'git://github.com/acme/app.git', 'dots': 'https://github.com/x/../acme/app.git', 'japanese': 'https://github.com/acme/日本.git', 'query': 'https://github.com/acme/app.git?x', 'empty': '',
}


def write(path, data='x'):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data, encoding='utf-8')


class GitWorld:
    """`wt` は比べる主なリポジトリ。`others` は、形だけが違う小さなリポジトリ。"""

    def __init__(self, base, plugin, legacy):
        self.base = Path(os.path.realpath(base))
        self.wt = self.base / 'worktree'
        self.pr = self.base / 'plugin'
        self.outside = self.base / 'outside'
        self.start = self.base / 'start'
        self.logs = self.base / 'logs'
        self.home = self.base / 'home'
        self.closed = []
        self.others = {}
        for path in (self.outside, self.start, self.logs, self.home):
            path.mkdir(parents=True)
        shutil.copytree(plugin, self.pr, symlinks=True)
        shutil.copyfile(legacy, self.pr / 'skills/ship-task/scripts/loop-permission.py')
        # 確かめのスクリプトが無いプラグイン。
        self.bare_plugin = self.base / 'plugin-bare'
        write(self.bare_plugin / 'skills/x.md')
        self.env = {'HOME': str(self.home), 'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'GIT_CONFIG_NOSYSTEM': '1', 'LANG': 'C.UTF-8',
                    'GIT_AUTHOR_NAME': 'a', 'GIT_AUTHOR_EMAIL': 'a@example.invalid', 'GIT_COMMITTER_NAME': 'a', 'GIT_COMMITTER_EMAIL': 'a@example.invalid',
                    'GIT_AUTHOR_DATE': '1700000000 +0000', 'GIT_COMMITTER_DATE': '1700000000 +0000'}
        self.main_repository()
        self.other_repositories()
        self.tools()

    def git(self, folder, *args, data=None):
        done = subprocess.run(['git', '-C', str(folder), *args], env=self.env, input=data, capture_output=True, timeout=60)
        if done.returncode:
            raise RuntimeError(f'場面の Git を作れない: {args[:3]} {done.stderr[-300:]!r}')
        return done.stdout.decode().strip()

    def init(self, folder, url=None):
        folder.mkdir(parents=True, exist_ok=True)
        self.git(folder, 'init', '-q', '-b', 'main')
        if url is not None:
            self.git(folder, 'config', 'remote.origin.url', url)
            self.git(folder, 'config', 'remote.origin.fetch', '+refs/heads/*:refs/remotes/origin/*')

    def main_repository(self):
        wt = self.wt
        self.init(wt, URLS['https'])
        for name in ('safe.txt', 'b.txt', 'sub/a.txt', 'sub/b.txt', 'with space.txt', '日本.txt', 'star*.txt', '-dash', ':odd.txt', ':dir/a.txt', 'back\\slash.txt', 'ordinary/deep/f.txt', 'ordinary/a.txt', 'removed.txt', 'gone/only.txt', 'gone/two.txt', 'Case.txt',
                     '.npmrc', '.claude/settings.json', '.claude/reviews/kept.md', '.claude/reviews/gone.md', '.claude/worktrees/w1/f', '.envrc', 'sub/.npmrc', 'tree/.claude/settings.json', 'tree/a.txt', 'was/x.txt', 'becomes', 'colon:name', 'tab\tname', 'line\nname'):
            write(wt / name)
        os.symlink('safe.txt', wt / 'tracked-link')
        self.git(wt, 'add', '-A', '-f')
        blob = self.git(wt, 'hash-object', '-w', '--stdin', data=b'x')
        # 作業フォルダには置かない項目: 読めない名前・サブモジュール・衝突・大文字の名前。
        entries = [b'100644 %s 0\traw/\xff' % blob.encode(), b'100644 %s 0\tup/X' % blob.encode(), b'160000 %s 0\tmodule' % (b'1' * 40), b'120000 %s 0\tghost-link' % blob.encode(),
                   b'120000 %s 0\tlost-link' % blob.encode(), b'120000 %s 0\thead-link' % blob.encode(), b'100644 %s 0\tindex-link' % blob.encode(), b'120000 %s 0\tback-link' % blob.encode()]
        self.git(wt, 'update-index', '-z', '--index-info', data=b'\0'.join(entries) + b'\0')
        self.git(wt, 'commit', '-q', '-m', 'one')
        # 索引と HEAD と作業フォルダが食い違う形。
        for name in ('removed.txt', '.claude/reviews/gone.md', '.envrc', 'sub/.npmrc'):
            (wt / name).unlink()
        for name in ('gone', 'tree', 'was'):
            shutil.rmtree(wt / name)
        write(wt / 'was')
        (wt / 'becomes').unlink()
        write(wt / 'becomes/now.txt')
        self.git(wt, 'rm', '-q', '--cached', 'b.txt', 'ordinary/a.txt')
        write(wt / 'staged.txt')
        self.git(wt, 'add', 'staged.txt')
        (wt / 'staged.txt').unlink()
        # 索引と HEAD で、記録の形が違う項目。
        swapped = (b'100644 %s 0\thead-link' % blob.encode(), b'120000 %s 0\tindex-link' % blob.encode())
        self.git(wt, 'update-index', '-z', '--index-info', data=b'\0'.join(swapped) + b'\0')
        self.git(wt, 'rm', '-q', '--cached', 'back-link')
        conflict = b'\0'.join(b'100644 %s %d\tconflict.txt' % (blob.encode(), stage) for stage in (1, 2, 3)) + b'\0'
        self.git(wt, 'update-index', '-z', '--index-info', data=conflict)
        self.git(wt, 'rm', '-q', '--cached', 'removed.txt')
        for name in ('new.txt', 'sub/new.txt', '.claude/reviews/msg.md', '.claude/reviews/keep/deep.md', '.claude/reviews/日本 x.md', '.claude/grasp.md', '-msg', 'v'):
            write(wt / name)
        for name in ('empty', '.claude/reviews/dir', '-ok', 'plain/child'):
            (wt / name).mkdir(parents=True)
        os.mkfifo(wt / '.claude/reviews/fifo')
        for target, name in (('safe.txt', 'link'), ('sub', 'dir-link'), ('../outside', 'out-dir'), ('../outside/file', 'out-link'), ('loop', 'loop'), ('missing', 'dangling'), ('.claude/settings.json', 'to-protected'), ('msg.md', '.claude/reviews/link.md'),
                             ('keep', '.claude/reviews/keep-link'), ('.claude/reviews', 'reviews-link'), ('.', 'self'), ('../outside', '-out'), ('settings.json', '.claude/reviews/none.md'), ('safe.txt', 'opt.git')):
            os.symlink(target, wt / name)
        write(self.outside / 'file')
        write(self.outside / 'msg.md')
        self.places()
        os.symlink(wt, self.base / 'wt-alias')
        os.symlink('/proc/self', wt / 'moving')
        os.symlink('/dev', wt / 'devices')
        (wt / 'inner').mkdir()
        os.symlink('../../outside/file', wt / 'inner/only-here')
        write(wt / 'nest/a.txt')
        os.symlink('a.txt', wt / 'nest/one')
        for name, target in (('-in', 'safe.txt'), ('-away', '../outside/file'), ('--away', '../outside/file'), ('--held', '.claude/settings.json'), ('--name=x', '../outside/file'), ('-z', '../outside')):
            os.symlink(target, wt / name)
        (wt / 'chain').mkdir()
        for name, target in (('l', wt / 'safe.txt'), ('d', wt / 'sub'), ('p', self.pr), ('w', wt), ('r', wt / '.claude/reviews')):
            os.symlink(target, wt / 'chain' / f'{name}1')
            for index in range(2, CHAIN + 1):
                os.symlink(f'{name}{index - 1}', wt / 'chain' / f'{name}{index}')

    def places(self):
        """フォルダの形の組。名前は、置いた物を並べただけ。"""
        top = self.wt / 'place'
        shapes = {'a1': ('HEAD', 'objects/', 'refs/'), 'a2': ('HEAD', 'commondir'), 'a3': ('HEAD', 'gitdir'), 'a4': ('.git/HEAD', '.git/objects/', '.git/refs/'), 'a5': ('.git',), 'a6': ('.git/HEAD', '.git/commondir'), 'a7': ('HEAD/', 'objects', 'refs'),
                  'b1': ('HEAD',), 'b2': ('objects/', 'refs/'), 'b3': ('HEAD', 'objects/'), 'b4': ('HEAD', 'refs/'), 'b5': ('commondir', 'gitdir'), 'b6': ('.git/objects/', '.git/refs/'), 'b7': ('.git/',), 'b8': ('x',), 'b9': ('head', 'Objects/', 'refs/')}
        for name, items in shapes.items():
            (top / name / 'in/er').mkdir(parents=True)
            for item in items:
                if item.endswith('/'):
                    (top / name / item).mkdir(parents=True, exist_ok=True)
                else:
                    write(top / name / item)
        os.symlink('a1', top / 'link')
        os.symlink('b8', top / 'fine')
        (top / 'c1').mkdir()
        os.symlink('../a1/HEAD', top / 'c1/HEAD')
        os.symlink('../none', top / 'c1/objects')
        os.symlink('../none', top / 'c1/refs')
        (top / 'c2').mkdir()
        os.symlink('../a4/.git', top / 'c2/.git')
        (top / 'c3').mkdir()
        os.symlink('../a1/HEAD', top / 'd1')
        os.chmod(top / 'c3', 0o600)
        self.closed.append(top / 'c3')
        write(self.wt / '.claude/reviews/held/HEAD')
        (self.wt / '.claude/reviews/held/objects').mkdir()
        (self.wt / '.claude/reviews/held/refs').mkdir()
        (self.wt / '-a1/objects').mkdir(parents=True)
        (self.wt / '-a1/refs').mkdir()
        write(self.wt / '-a1/HEAD')

    def other_repositories(self):
        root = self.base / 'others'

        def add(name, url=URLS['https'], make=True):
            path = root / name
            if make:
                self.init(path, url)
            else:
                path.mkdir(parents=True)
            write(path / 'safe.txt')
            write(path / '.claude/reviews/msg.md')
            write(path / 'sub/a.txt')
            self.others[name] = path
            return path
        for name, url in URLS.items():
            add(f'url-{name}', url)
        unborn = add('unborn')
        self.git(unborn, 'add', 'safe.txt')
        self.git(unborn, 'update-index', '-z', '--index-info', data=b'100644 %s 0\tgone/.npmrc\0' % self.git(unborn, 'hash-object', '-w', '--stdin', data=b'x').encode())
        add('plain', make=False)
        write(add('broken', make=False) / '.git/HEAD', 'x')
        write(add('file', make=False) / '.git', 'gitdir: ../none\n')
        write(add('index') / '.git/index', 'broken')
        no_origin = add('no-origin', None)
        self.git(no_origin, 'config', 'remote.other.url', URLS['https'])
        for name, args in {'push-same': ('remote.origin.pushurl', URLS['https']), 'push-ssh': ('remote.origin.pushurl', URLS['ssh']), 'push-other': ('remote.origin.pushurl', URLS['other']), 'vcs': ('remote.origin.vcs', 'x'), 'instead': (f'url.{URLS["other"]}.insteadOf', URLS['https']),
                           'push-instead': (f'url.{URLS["other"]}.pushInsteadOf', URLS['https']), 'back': (f'url.{URLS["https"]}.insteadOf', URLS['https']), 'receivepack': ('remote.origin.receivepack', 'x'), 'proxy': ('http.proxy', 'http://example.invalid')}.items():
            self.git(add(f'config-{name}'), 'config', *args)
        self.git(add('config-two'), 'config', '--add', 'remote.origin.url', URLS['other'])
        self.git(add('config-two-same'), 'config', '--add', 'remote.origin.url', URLS['https'])
        linked = root / 'linked'
        self.git(self.wt, 'worktree', 'add', '-q', '--no-checkout', '-b', 'task/linked', str(linked))
        write(linked / 'safe.txt')
        write(linked / '.claude/reviews/msg.md')
        self.others['linked'] = linked

    def tools(self):
        """偽の道具のフォルダ。`others` の PATH は、比較器が件ごとに組み立てる。"""
        self.bin = self.base / 'bin'
        body = (HERE / 'fake_git.py').read_text(encoding='utf-8')
        self.tool('fake/git', f'#!{sys.executable} -ISB\n{body}')
        self.tool('no-line/git', 'exit 0\n')
        self.tool('no-interpreter/git', '#!/nonexistent/x\n')
        self.tool('closed/git', '#!/bin/sh\nexit 0\n', 0o600)
        (self.bin / 'folder/git').mkdir(parents=True)
        (self.bin / 'empty').mkdir()
        # 起動されてはならない道具。動けば印を残す。
        self.mark = self.base / 'started'
        for name in ('origin-repo.py', 'python3', 'python', 'gh', 'git-config-digest.py', 'dev-workflow'):
            self.tool(f'trap/{name}', f'#!/bin/sh\necho {name} >> {self.mark}\nexit 0\n')

        good = {'hostname': 'github.com', 'port': '22', 'stricthostkeychecking': 'true', 'userknownhostsfile': '/x/known', 'globalknownhostsfile': '/y/known', 'nohostauthenticationforlocalhost': 'no'}
        for name, change in (('ssh-good', {}), ('ssh-host', {'hostname': 'example.com'}), ('ssh-loose', {'stricthostkeychecking': 'no'})):
            self.tool(f'{name}/ssh', '#!/bin/sh\ncat <<END\n' + ''.join(f'{key} {value}\n' for key, value in {**good, **change}.items()) + 'END\n')

    def tool(self, name, body, mode=0o755):
        write(self.bin / name, body)
        os.chmod(self.bin / name, mode)

    def close(self):
        for path in self.closed:
            os.chmod(path, 0o700)
        shutil.rmtree(self.base)
