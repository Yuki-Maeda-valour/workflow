"""R4K(#588)の比較の件の一覧。比較器 `check_implementer_choice.py` と自己検査が読み込む。

- 1 件は `Case`。`world` は 1 回だけ作る物(リポジトリなど)、`place` は旧版と Rust の前にそれぞれ作り直す物(設定の置き場)。
- 期待の値(保存ファイルの値・組の値・設定の値・集合の JSON)は、旧版を呼ばず、このファイルで計算する。
- `admit` がある件だけが、認めた差の件。旧版と Rust の両方の期待を個別に書く。
"""
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import random
import shutil
import stat
import subprocess
import time

STORE = 'implementer-choice.json'
TIMEOUT_ENV = 'DEV_WORKFLOW_IMPLEMENTER_CHOICE_TIMEOUT'
LAUNCH = 'codex exec --sandbox workspace-write <プロンプト>'
OTHER = 'codex exec --sandbox workspace-write -m other <プロンプト>'
EMPTY = hashlib.sha256(b'').hexdigest()
ZERO = '0' * 64
NOW = 1790000000
MIB = 1024 * 1024
DEFAULT_GLOBS = ['.env', '.env.*', '.dev.vars']
# 時刻を与えない件(今の時刻と、それで変わる値だけを伏せて比べる)。
REAL_TIME = {'record-create-approval-real-time', 'record-update-approval-real-time'}
# 認めた差(2026-12-27 の決定): 標準入力を読まずに終わる偽物の `grep -Eiqz` だけで、Rust の正規表現の子が SIGPIPE で落ちることがある。
MAY_BREAK = frozenset(f'part-grep-noise-unread-Eiqz-short-exit-{code}' for code in (1, 2))
# 認めた差(2026-12-27 の決定): 終了 0 で読まずに終わる 2 件は、旧版の側も流すたびに変わる(`printf | grep` の `printf` が
# 書き込みに失敗すると、`pipefail` で「当たり」が「外れ」に変わる)。値は、Rust の子が SIGPIPE で落ちてもよいか。
LEGACY_FLAKY = {'part-grep-noise-unread-Eiqz-short-exit-0': True, 'part-grep-noise-unread-Eiqz-1-mib-exit-0': False}
# `SIGCHLD` を無視した親の子を、Mac のカーネルは自動で回収しない。旧版も本当の終了値を読むので、本物の Mac で旧版と直接比べる
# この件には差が無い(2026-12-27 に実機で確かめた)。Linux のカーネルでは差がある(模擬も Linux のカーネル)。
DARWIN_SAME = frozenset({'runtime-sigchld-git-fails'})
GROUPS = ('args', 'short', 'long', 'store', 'place', 'repo', 'config', 'record', 'crash', 'race', 'secret', 'part',
          'runtime', 'tools', 'random')


def sha256(raw):
    return hashlib.sha256(raw).hexdigest()


def stamp(seconds):
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(seconds))


@dataclass
class Case:
    name: str
    group: str
    argv: object                      # 並びか、World を受け取る関数
    world: object = None              # World を受け取り、1 回だけ作る
    place: object = None              # World を受け取り、旧版と Rust の前に作り直す
    env: object = None                # 足す環境(値が None なら外す)。World を受け取る関数でもよい
    cwd: object = None                # World を受け取る関数(既定は件のフォルダ)
    hooks: dict | None = None         # 差し込み(now・euid_offset・realpath・child_hooks・fail)
    stop: str | None = None           # 止める点
    act: object = None                # 止めた所でする事('kill' か、World を受け取る関数)
    direct: bool = False              # 旧版を起動器なしで流す(2 つの子の起動の記録は比べない)
    rules: tuple = ()                 # 記録係の動き(名前, 選び方, 動き, 値…)
    pass_stdin: bool = False          # grep の標準入力に触らない
    launch: dict | None = None        # launch.py の指定
    signal: str | None = None         # 動き続ける道具が現れた後に送る信号
    admit: dict | None = None         # 認めた差: why・old・new
    rc: int | None = None             # 手で書いた、旧版の終了値の期待
    has: str = ''                     # 手で書いた、旧版の標準出力か標準エラーに入る文
    needs: tuple = ()                 # 'devfull'・'rawname'(無い機械では未実施)
    uses: str = ''                    # 旧版と Rust の両方で、この引数を持つ起動があることを求める
    path_only: tuple = ()             # 記録係を置かない道具の名前
    timeout: int = 60


class World:
    """1 件の置き場。`area` の下だけを、旧版と Rust の前に作り直す。"""

    def __init__(self, root, template, git_path):
        self.root, self.template, self.git_path = Path(root), Path(template), git_path
        self.repo = self.root / 'r'
        self.area = self.root / 'area'
        self.home, self.config, self.tmp = self.area / 'home', self.area / 'config', self.area / 'tmp'
        self.shim, self.sync = self.root / 'shim', self.root / 'sync'
        self.note, self.cache = {}, {}

    # ── リポジトリ ──

    def git(self, cwd, *args):
        env = {'PATH': os.environ.get('PATH', os.defpath), 'HOME': str(self.root), 'LC_ALL': 'C', 'GIT_CONFIG_NOSYSTEM': '1',
               'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_OPTIONAL_LOCKS': '0'}
        # 裏で動く自動の手入れを止める(ひな形をコピーする間に `.git` の中の lock が消えて、コピーが失敗するため)。
        done = subprocess.run([self.git_path, '-c', 'maintenance.auto=false', '-c', 'gc.auto=0', '-c', 'user.name=t', '-c', 'user.email=t@t', '-c', 'init.defaultBranch=main',
                               '-c', 'core.hooksPath=/dev/null', '-c', 'protocol.file.allow=always', '-C', os.fspath(cwd), *args],
                              env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if done.returncode:
            raise RuntimeError(f'準備の git が失敗した: {args} {done.stderr[-300:]!r}')
        return done.stdout

    def newrepo(self, path=None):
        path = self.repo if path is None else path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(self.template, path, symlinks=True)
        return path

    def files(self, names, base=None, text='x'):
        base = self.repo if base is None else base
        for name in names:
            target = Path(base) / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)

    def profile(self, text, base=None):
        folder = (self.repo if base is None else base) / '.claude'
        folder.mkdir(exist_ok=True)
        data = text if isinstance(text, bytes) else text.encode()
        (folder / 'project-profile.yml').write_bytes(data)

    # ── 期待の値 ──

    def key(self, project=None):
        """(リポジトリの鍵, repo_id)。同じ置き場の間は、git を流し直さない。"""
        return self.once(('key', project), lambda: self.find_key(project))

    def config_sha(self, project=None):
        return self.once(('config', project), lambda: self.find_config_sha(project))

    def once(self, name, make):
        if name not in self.cache:
            self.cache[name] = make()
        return self.cache[name]

    def find_key(self, project):
        out = self.git(project or self.repo, 'rev-parse', '--path-format=absolute', '--git-common-dir')
        common = os.path.realpath(os.fsdecode(out[:-1]))
        return common, str(os.stat(common).st_ino)

    def find_config_sha(self, project):
        project = os.path.realpath(project or self.repo)
        top = os.path.realpath(os.fsdecode(self.git(project, 'rev-parse', '--show-toplevel')[:-1]))
        rel = os.path.relpath(project, top)
        chain = [] if rel == '.' else rel.split('/')
        rows = []

        def visit(path, name):
            try:
                info = os.lstat(path)
            except FileNotFoundError:
                rows.append((name, b'absent', b''))
                return
            if stat.S_ISDIR(info.st_mode):
                rows.append((name, b'dir', b''))
                for item in os.listdir(os.fsencode(path)):
                    visit(os.path.join(os.fsencode(path), item), name + b'/' + item)
            elif stat.S_ISREG(info.st_mode):
                with open(path, 'rb') as handle:
                    rows.append((name, b'file', sha256(handle.read()).encode()))
            else:
                rows.append((name, b'other', b''))
        for depth in range(len(chain) + 1):
            prefix = '/'.join(chain[:depth] + ['.codex'])
            visit(os.path.join(top, prefix), os.fsencode(prefix))
        rows.sort(key=lambda row: row[0])
        return sha256(b''.join(b'\0'.join(row) + b'\0' for row in rows))

    def tuple(self, project=None, launch=LAUNCH, secret=EMPTY, runner='codex'):
        key, repo_id = self.key(project)
        fields = (key.encode(), repo_id.encode(), runner.encode(), sha256(launch.encode()).encode(), secret.encode(),
                  self.config_sha(project).encode())
        return sha256(b''.join(item + b'\0' for item in fields))

    def approval(self, repo_id='1', launch=LAUNCH, secret=EMPTY, config=ZERO, when=0, runner='codex'):
        return {'repo_id': repo_id, 'runner': runner, 'launch_sha256': sha256(launch.encode()), 'secret_set_sha256': secret,
                'runner_config_sha256': config, 'approved_at': stamp(when)}

    def match(self, project=None, **changes):
        """今のリポジトリの組と全部が一致する承認(changes で 1 つずつ変える)。"""
        values = {'repo_id': self.key(project)[1], 'config': self.config_sha(project), **changes}
        return self.approval(**values)

    # ── 置き場 ──

    def reset(self):
        self.cache.clear()
        wipe(self.area)
        for folder in (self.area, self.home, self.tmp):
            folder.mkdir(mode=0o700)
            folder.chmod(0o700)

    def store_dir(self, config=None):
        return (config or self.config) / 'dev-workflow'

    def store(self, config=None):
        return self.store_dir(config) / STORE

    def write(self, data=None, raw=None, config=None, mode=0o600, folder=0o700):
        directory = self.store_dir(config)
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        directory.parent.chmod(0o700)
        raw = json.dumps(data).encode() if raw is None else raw
        self.store(config).write_bytes(raw)
        self.store(config).chmod(mode)
        directory.chmod(folder)
        return sha256(raw)

    def sha(self, config=None):
        path = self.store(config)
        return sha256(path.read_bytes()) if os.access(path, os.R_OK) and path.is_file() else 'absent'


def wipe(path):
    """自分が作った置き場を消す(権限を落とした物も消せるように戻してから)。"""
    path = Path(path)
    if not os.path.lexists(path):
        return
    for folder, names, _ in os.walk(os.fsencode(path)):
        os.chmod(folder, 0o700)
        for name in names:
            item = os.path.join(folder, name)
            if not os.path.islink(item):
                os.chmod(item, 0o700)
    shutil.rmtree(os.fsencode(path))


def book(choice='codex', repos=None, **more):
    return {'schema': 1, 'choice': choice, 'repos': repos or {}, **more}


def long_args(w, project=None, launch=LAUNCH, secret=EMPTY, runner='codex'):
    return ['status', '--runner', runner, '--project', project if project is not None else w.repo, '--launch', launch,
            '--secret-set-sha256', secret]


def record_args(w, choice='codex', expect=None, approve=False, project=None, launch=LAUNCH, secret=EMPTY, tuple_sha=None):
    args = ['record', '--choice', choice, '--expect-store-sha256', w.sha() if expect is None else expect]
    if approve:
        args += ['--project', project if project is not None else w.repo, '--launch', launch, '--secret-set-sha256', secret,
                 '--expect-tuple-sha256', tuple_sha or w.tuple(project, launch, secret, choice)]
    return args


def secret_line(paths, globs):
    """`secret-set` の成功の 1 行(パスは生のバイト列)。"""
    paths = sorted(os.fsencode(path) for path in paths)
    return (json.dumps({'count': len(paths), 'paths': [os.fsdecode(path) for path in paths], 'globs': list(globs),
                        'sha256': sha256(b''.join(path + b'\0' for path in paths))}, ensure_ascii=True) + '\n').encode()


class Book(list):
    """件を足す入れ物。名前は `<群>-<名前>` にする。"""

    def add(self, group, name, argv, **options):
        self.append(Case(f'{group}-{name}', group, argv, **options))


STATUS = ['status', '--runner', 'codex']


def repo_world(w):
    w.newrepo()


# ---------------------------------------------------------------- args

def args_cases(book_):
    def add(name, argv, rc=2, **options):
        book_.add('args', name, argv, rc=rc, world=repo_world, **options)

    def base(w):
        return ['--runner', 'codex', '--project', w.repo, '--secret-set-sha256', EMPTY]
    big = 'x' * 4097
    # 旧版の回帰テストの 25 通り。
    usage = {
        'none': [], 'unknown': ['unknown'], 'runner-internal': ['status', '--runner', 'internal'],
        'runner-upper': ['status', '--runner', 'Codex'], 'runner-33': ['status', '--runner', 'a' * 33],
        'project-only': lambda w: ['status', '--project', w.repo],
        'long-without-runner': lambda w: ['status', '--project', w.repo, '--launch', LAUNCH, '--secret-set-sha256', EMPTY],
        'launch-only': ['status', '--runner', 'codex', '--launch', LAUNCH],
        'launch-empty': lambda w: ['status', *base(w), '--launch', ''],
        'launch-lf': lambda w: ['status', *base(w), '--launch', 'codex\nexec'],
        'launch-cr': lambda w: ['status', *base(w), '--launch', 'codex\rexec'],
        'launch-4097': lambda w: ['status', *base(w), '--launch', big],
        'secret-xyz': lambda w: long_args(w, secret='xyz'), 'secret-upper': lambda w: long_args(w, secret='F' * 64),
        'abbrev-runner': ['status', '--runn', 'codex'], 'record-no-expect': ['record', '--choice', 'codex'],
        'record-expect-word': ['record', '--choice', 'internal', '--expect-store-sha256', 'missing'],
        'record-abbrev': ['record', '--choice', 'internal', '--expect-store', 'absent'],
        'record-choice-bad': ['record', '--choice', 'BAD', '--expect-store-sha256', 'absent'],
        'record-partial': lambda w: ['record', '--choice', 'codex', '--expect-store-sha256', 'absent', '--project', w.repo],
        'record-internal-approval': lambda w: record_args(w, 'internal', approve=True, tuple_sha=ZERO),
        'record-secret-unknown': lambda w: record_args(w, approve=True, secret='unknown', tuple_sha=ZERO),
        'record-tuple-bad': lambda w: record_args(w, approve=True, tuple_sha='x'),
        'secret-none': ['secret-set'], 'secret-extra': lambda w: ['secret-set', '--cwd', w.repo, '--extra'],
    }
    for name, argv in usage.items():
        add(f'usage-{name}', argv)
    more = {
        'dashdash': ['--'], 'dashdash-status': ['--', 'status'], 'status-dashdash-word': ['status', '--', 'x'], 'status-trailing-dashdash': ['status', '--'],
        'top-option': ['--runner', 'codex'], 'top-option-eq': ['--x=1', 'status'], 'positional-extra': ['status', 'extra'],
        'two-extras': ['status', 'a', '--zz', 'b'], 'runner-no-value': ['status', '--runner'],
        'runner-option-value': ['status', '--runner', '--project'], 'runner-dash-x': ['status', '--runner', '-x'],
        'runner-empty': ['status', '--runner', ''], 'runner-eq-empty': ['status', '--runner='],
        'runner-digit-first': ['status', '--runner', '0a'], 'runner-underscore': ['status', '--runner', 'a_b'],
        'runner-lf': ['status', '--runner', 'codex\n'], 'runner-minus-one': ['status', '--runner', '-1'],
        'runner-dash': ['status', '--runner', '-'], 'runner-space': ['status', '--runner', '- x'],
        'help-value': ['--help=x'], 'h-value': ['-hx'], 'h-value-eq': ['status', '-h=x'], 'status-hb': ['status', '-hb'],
        'eq-only': ['status', '--=x'], 'required-both': ['record'], 'required-choice': ['record', '--expect-store-sha256', 'absent'],
        'cwd-no-value': ['secret-set', '--cwd'], 'cwd-abbrev': ['secret-set', '--cw', '.'], 'cwd-twice-extra': ['secret-set', '--cwd', '.', 'x'],
        'command-case': ['Status'], 'command-empty': [''], 'command-surrogate': [b'\xff'], 'command-lf': ['a\nb'],
        'command-unicode': ['選択'], 'extra-surrogate': ['status', b'--\xff'], 'extra-cr': ['status', 'a\rb'],
        'secret-63': lambda w: long_args(w, secret='0' * 63), 'secret-65': lambda w: long_args(w, secret='0' * 65),
        'secret-lf': lambda w: long_args(w, secret=ZERO + '\n'), 'secret-empty': lambda w: long_args(w, secret=''),
        'secret-absent': lambda w: long_args(w, secret='absent'), 'secret-fullwidth': lambda w: long_args(w, secret='０' * 64),
        'expect-unknown': ['record', '--choice', 'internal', '--expect-store-sha256', 'unknown'],
        'expect-unreadable': ['record', '--choice', 'internal', '--expect-store-sha256', 'unreadable'],
        'expect-upper': ['record', '--choice', 'internal', '--expect-store-sha256', 'A' * 64],
        'launch-surrogate': lambda w: long_args(w, launch=b'codex \xff'),
        'launch-4097-multibyte': lambda w: long_args(w, launch='あ' * 1365 + 'xx'),
        'launch-list': lambda w: ['status', *base(w), '--launch=--'],
        'record-order-choice-first': ['record', '--choice', 'BAD', '--expect-store-sha256', 'BAD'],
        'record-order-expect-first': lambda w: ['record', '--choice', 'codex', '--expect-store-sha256', 'BAD', '--project', w.repo],
        'record-order-launch-first': lambda w: record_args(w, approve=True, launch='', secret='x', tuple_sha='x'),
        'long-order-launch-first': lambda w: long_args(w, launch='', secret='x'),
        'long-order-runner-first': lambda w: long_args(w, runner='BAD', launch=''),
        'internal-long': lambda w: long_args(w, runner='internal'),
    }
    for name, argv in more.items():
        add(name, argv)
    # 値が空の並びになる形(`--x=--`)は、処理の途中で TypeError になる。
    lists = {
        'list-runner': ['status', '--runner=--'], 'list-project': lambda w: ['status', '--runner', 'codex', '--project=--',
                                                                          '--launch', LAUNCH, '--secret-set-sha256', EMPTY],
        'list-secret': lambda w: ['status', *base(w)[:4], '--launch', LAUNCH, '--secret-set-sha256=--'],
        'list-choice': ['record', '--choice=--', '--expect-store-sha256', 'absent'],
        'list-expect': ['record', '--choice', 'codex', '--expect-store-sha256=--'],
        'list-tuple': lambda w: record_args(w, approve=True, tuple_sha='x')[:-2] + ['--expect-tuple-sha256=--'],
        'list-record-project': lambda w: ['record', '--choice', 'codex', '--expect-store-sha256', 'absent', '--project=--', '--launch',
                                          LAUNCH, '--secret-set-sha256', EMPTY, '--expect-tuple-sha256', ZERO],
        'list-cwd': ['secret-set', '--cwd=--'],
    }
    for name, argv in lists.items():
        add(name, argv, rc=20, has='TypeError')
    good = {
        'runner-32': ['status', '--runner', 'a' * 32], 'runner-hyphens': ['status', '--runner', 'a--'],
        'runner-repeat': ['status', '--runner', 'BAD', '--runner', 'codex'], 'runner-eq': ['status', '--runner=codex'],
        'runner-double-eq-bad-then-good': ['status', '--runner=--', '--runner=codex'],
        'launch-4096': lambda w: long_args(w, launch='y' * 4096), 'launch-4096-multibyte': lambda w: long_args(w, launch='あ' * 1365 + 'x'),
        'launch-dash-space': lambda w: long_args(w, launch='-a b'), 'launch-eq-dash': lambda w: ['status', *base(w), '--launch=-x'],
        'launch-tab-nel': lambda w: long_args(w, launch='a\tb\x85\u2028c'), 'launch-minus-one': lambda w: long_args(w, launch='-1'),
        'secret-order': lambda w: ['status', '--secret-set-sha256', EMPTY, '--launch', LAUNCH, '--project', w.repo, '--runner', 'codex'],
    }
    for name, argv in good.items():
        add(f'good-{name}', argv, rc=0)
    helps = {'top': ['--help'], 'status': ['status', '--help'], 'record': ['record', '-h'], 'secret': ['secret-set', '--help']}
    for name, argv in helps.items():
        for width in (None, 1, 11, 12, 13, 20, 26, 30, 36, 40, 50, 60, 79, 80, 81, 100, 120, 200):
            add(f'help-{name}-{width or "plain"}', argv, rc=0, env={'COLUMNS': str(width)} if width else None)
    for name, value in (('zero', '0'), ('negative', '-5'), ('word', 'abc'), ('empty', ''), ('underscore', '1_00'), ('fullwidth', '８０'),
                        ('space', ' 50 '), ('huge', '9' * 5000)):
        add(f'help-columns-{name}', ['record', '--help'], rc=0, env={'COLUMNS': value})
    add('help-before-error', ['status', '-h', '--zz'], rc=0)
    add('help-after-unknown', ['--zz', '--help'], rc=0)
    add('help-hh', ['-hh'], rc=0)
    add('help-lines-only', ['--help'], rc=0, env={'LINES': '10'})


# ---------------------------------------------------------------- short・long

def approved_store(w, count=1, choice='codex', **changes):
    key, _ = w.key()
    return w.write(book(choice, {key: [w.match(**changes)] * count}))


def short_cases(book_):
    def add(name, place, argv=STATUS, rc=0, **options):
        book_.add('short', name, argv, place=place, rc=rc, **options)
    stores = {
        'absent': None, 'internal': lambda w: w.write(book('internal')), 'runner': lambda w: w.write(book('codex')),
        'other': lambda w: w.write(book('other-runner')), 'broken': lambda w: w.write(raw=b'{'),
        'counted': lambda w: w.write(book('codex', {'/a/.git': [w.approval()] * 3, '/b/.git': [w.approval()] * 8})),
        'counted-internal': lambda w: w.write(book('internal', {'/a/.git': [w.approval()]})),
        'space-after': lambda w: w.write(raw=json.dumps(book()).encode() + b' \n\t '),
        'no-dir': lambda w: w.config.mkdir(), 'dir-only': lambda w: w.store_dir().mkdir(parents=True, mode=0o700),
    }
    for name, place in stores.items():
        add(f'{name}-codex', place)
        add(f'{name}-plain', place, ['status'])
        add(f'{name}-other', place, ['status', '--runner', 'other-runner'])


SECRETS = ('unknown', 'f' * 64)


def long_cases(book_):
    def add(name, place, argv=long_args, rc=0, world=repo_world, **options):
        book_.add('long', name, argv, place=place, world=world, rc=rc, **options)

    def other_places(w):
        key, repo_id = w.key()
        w.write(book('codex', {key: [w.match(runner='other-runner'), w.match(repo_id=str(int(repo_id) + 1))],
                               '/elsewhere/.git': [w.match()]}))
    # 判定の表の 10 行。
    add('row-store-unusable', lambda w: w.write(raw=b'{'), has='store-unusable')
    add('row-unset', None, has='unset')
    add('row-saved-internal', lambda w: w.write(book('internal')), has='saved-internal')
    add('row-runner-mismatch', lambda w: w.write(book('other-runner')), has='runner-mismatch')
    add('row-new-project', other_places, has='new-project')
    add('row-launch-changed', approved_store, lambda w: long_args(w, launch=OTHER), has='launch-changed')
    add('row-config-changed', lambda w: approved_store(w, config=ZERO), has='runner-config-changed')
    add('row-secret-unknown', approved_store, lambda w: long_args(w, secret='unknown'), has='secret-set-unknown')
    add('row-secret-changed', approved_store, lambda w: long_args(w, secret='f' * 64), has='secret-set-changed')
    add('row-approved', approved_store, has='approved')
    # 組の 5 つを、保存した側で 1 つずつ・2 つずつ変える。
    changes = {'repo-id': {'repo_id': '1'}, 'runner': {'runner': 'other-runner'}, 'launch': {'launch': OTHER},
               'secret': {'secret': 'e' * 64}, 'config': {'config': 'd' * 64}}
    names = list(changes)
    for index, first in enumerate(names):
        add(f'changed-{first}', lambda w, more=changes[first]: approved_store(w, **more), has='"ask"')
        for second in names[index + 1:]:
            add(f'changed-{first}-{second}', lambda w, more={**changes[first], **changes[second]}: approved_store(w, **more), has='"ask"')
        others = {key: value for name in names if name != first for key, value in changes[name].items()}
        add(f'changed-all-but-{first}', lambda w, more=others: approved_store(w, **more), has='"ask"')
    add('changed-key', lambda w: w.write(book('codex', {w.key()[0] + 'x': [w.match()]})), has='new-project')
    add('internal-with-approval', lambda w: approved_store(w, choice='internal'), has='saved-internal')
    add('internal-other-runner', lambda w: w.write(book('internal')), lambda w: long_args(w, runner='other-runner'), rc=20)
    add('other-choice-with-approval', lambda w: approved_store(w, choice='other-runner'), has='runner-mismatch')
    add('unknown-with-config-changed', lambda w: approved_store(w, config=ZERO), lambda w: long_args(w, secret='unknown'),
        has='runner-config-changed')

    def spread(w):
        # 5 つの値が、1 つの承認ではなく別々の承認に散らばる(どれも一致しない)。
        w.write(book('codex', {w.key()[0]: [w.match(launch=OTHER), w.match(config=ZERO), w.match(secret='f' * 64)]}))
    add('spread', spread, has='"ask"')
    add('spread-reason-order', lambda w: w.write(book('codex', {w.key()[0]: [w.match(config=ZERO), w.match(secret='f' * 64)]})),
        has='secret-set-changed')

    def dates(w, whens=(5, 9, 7)):
        w.write(book('codex', {w.key()[0]: [w.match(when=when) for when in whens]}))
    add('newest-date', dates, has=stamp(9))
    add('eight-approvals-last-matches', lambda w: w.write(book('codex', {w.key()[0]: [w.match(launch=f'l{i}') for i in range(7)] +
                                                                        [w.match()]})), has='approved')
    for runner in ('other-runner', 'claude'):
        add(f'no-config-list-{runner}', None, lambda w, runner=runner: long_args(w, runner=runner), rc=20, has='一覧が無い')
        add(f'no-config-list-{runner}-broken-store', lambda w: w.write(raw=b'{'), lambda w, runner=runner: long_args(w, runner=runner), rc=20)


# ---------------------------------------------------------------- store

def store_cases(book_):
    def add(name, place, unusable=True, both=False, **options):
        """短い形と、`both` なら長い形・選択だけの record も流す。"""
        text = 'store-unusable' if unusable else ''
        book_.add('store', name, STATUS, place=place, rc=0, has=text, **options)
        if both:
            book_.add('store', f'{name}-long', long_args, place=place, world=repo_world, rc=0, has=text, **options)
            book_.add('store', f'{name}-record', lambda w: record_args(w, 'internal'), place=place,
                      rc=20 if unusable else 0, **options)

    def raws(raw):
        return lambda w: w.write(raw=raw)
    plain = json.dumps(book()).encode()
    text = {
        'empty': b'', 'open-brace': b'{', 'null': b'null', 'list': b'[]', 'number': b'1', 'string': b'"x"', 'true': b'true', 'two-values': plain + b'{}',
        'nan': b'{"schema":NaN,"choice":"codex","repos":{}}', 'infinity': b'{"schema":Infinity,"choice":"codex","repos":{}}',
        'minus-infinity': b'{"schema":-Infinity,"choice":"codex","repos":{}}',
        'duplicate-top': b'{"schema":1,"choice":"codex","choice":"codex","repos":{}}',
        'duplicate-escaped': b'{"schema":1,"choice":"codex","\\u0063hoice":"codex","repos":{}}',
        'duplicate-repo': b'{"schema":1,"choice":"codex","repos":{"/a":[],"/a":[]}}',
        'duplicate-nested-elsewhere': b'{"schema":1,"choice":"codex","repos":{},"x":{"a":1,"a":2}}',
        'invalid-utf8': b'{"schema":1,"choice":"\xff","repos":{}}', 'overlong': b'{"schema":1,"choice":"\xc0\xaf","repos":{}}',
        'encoded-surrogate': b'{"schema":1,"choice":"\xed\xa0\x80","repos":{}}', 'truncated-utf8': plain[:-1] + b'\xe3\x81',
        'bom': b'\xef\xbb\xbf' + plain, 'utf-16': plain.decode().encode('utf-16'), 'utf-16-le': plain.decode().encode('utf-16-le'),
        'utf-16-be': plain.decode().encode('utf-16-be'), 'utf-32': plain.decode().encode('utf-32'), 'utf-32-le': plain.decode().encode('utf-32-le'),
        'nul-after': plain + b'\0', 'trailing-comma': plain[:-1] + b',}', 'single-quote': plain.replace(b'"', b"'"),
        'control-in-string': b'{"schema":1,"choice":"co\ndex","repos":{}}', 'comment': b'/**/' + plain, 'form-feed': b'\x0c' + plain,
        'nbsp': b'\xc2\xa0' + plain, 'bad-escape': b'{"schema":1,"choice":"\\x","repos":{}}', 'leading-zero': b'{"schema":01,"choice":"codex","repos":{}}',
        'plus-number': b'{"schema":+1,"choice":"codex","repos":{}}', 'fullwidth-number': '{"schema":１,"choice":"codex","repos":{}}'.encode(),
    }
    for name, raw in text.items():
        add(f'text-{name}', raws(raw), both=name in ('empty', 'utf-16', 'bom'))
    odd_good = {
        'escaped-key': b'{"\\u0073chema":1,"choice":"codex","repos":{}}', 'spaces': b' \t\r\n' + plain, 'order': b'{"repos":{},"choice":"codex","schema":1}',
        'escaped-choice': b'{"schema":1,"choice":"\\u0063odex","repos":{}}',
        'lone-surrogate-key': lambda w: json.dumps(book(repos={'/\ud800': [w.approval()]})).encode(),
        'pair-surrogate-key': lambda w: json.dumps(book(repos={'/\U0001f600': [w.approval()]})).encode(),
        'raw-unicode-key': lambda w: json.dumps(book(repos={'/あ/\x7f\u2028': [w.approval()]}), ensure_ascii=False).encode(),
        'slash-key': lambda w: json.dumps(book(repos={'/': [w.approval()]})).encode(),
    }
    for name, raw in odd_good.items():
        make = raw if callable(raw) else (lambda w, raw=raw: raw)
        add(f'good-{name}', lambda w, make=make: w.write(raw=make(w)), unusable=False, both=name.endswith('-key'))
    values = {
        'extra-key': book(extra=1), 'missing-repos': {'schema': 1, 'choice': 'codex'}, 'missing-schema': {'choice': 'codex', 'repos': {}},
        'schema-2': dict(book(), schema=2), 'schema-0': dict(book(), schema=0), 'schema-true': dict(book(), schema=True),
        'schema-float': dict(book(), schema=1.0), 'schema-string': dict(book(), schema='1'), 'schema-null': dict(book(), schema=None),
        'schema-big': dict(book(), schema=10 ** 400), 'schema-minus': dict(book(), schema=-1),
        'choice-upper': book('Codex'), 'choice-empty': book(''), 'choice-33': book('a' * 33), 'choice-null': book(None), 'choice-number': book(1),
        'choice-list': book(['codex']), 'choice-lf': book('codex\n'), 'repos-list': dict(book(), repos=[]), 'repos-null': dict(book(), repos=None),
    }
    for name, value in values.items():
        add(f'value-{name}', lambda w, value=value: w.write(value), both=name in ('extra-key', 'schema-2'))
    add('value-schema-exponent', raws(b'{"schema":1e0,"choice":"codex","repos":{}}'))
    add('value-schema-minus-zero', raws(b'{"schema":-0,"choice":"codex","repos":{}}'))
    for digits in (4300, 4301):
        add(f'value-schema-{digits}-digits', raws(b'{"schema":' + b'1' * digits + b',"choice":"codex","repos":{}}'))
    add('value-schema-4301-digits-unlimited', raws(b'{"schema":' + b'1' * 4301 + b',"choice":"codex","repos":{}}'),
        env={'PYTHONINTMAXSTRDIGITS': '0'})
    add('value-schema-641-digits-640', raws(b'{"schema":' + b'1' * 641 + b',"choice":"codex","repos":{}}'), env={'PYTHONINTMAXSTRDIGITS': '640'})
    items = {
        'key-relative': lambda w: {'x/.git': [w.approval()]}, 'key-empty': lambda w: {'': [w.approval()]}, 'key-nul': lambda w: {'/a\0b': [w.approval()]},
        'items-empty': lambda w: {'/x': []}, 'items-dict': lambda w: {'/x': {}}, 'items-null': lambda w: {'/x': None}, 'items-string': lambda w: {'/x': 'abc'},
        'items-9': lambda w: {'/x': [w.approval(launch=f'l{i}') for i in range(9)]}, 'item-number': lambda w: {'/x': [1]}, 'item-list': lambda w: {'/x': [[]]},
        'item-extra': lambda w: {'/x': [dict(w.approval(), note='x')]},
        'item-missing': lambda w: {'/x': [{key: value for key, value in w.approval().items() if key != 'runner'}]},
        'second-item-bad': lambda w: {'/x': [w.approval(), 1]}, 'second-key-bad': lambda w: {'/x': [w.approval()], 'y': [w.approval()]},
        'keys-65': lambda w: {f'/{i}': [w.approval()] for i in range(65)},
    }
    for name, make in items.items():
        add(f'repos-{name}', lambda w, make=make: w.write(book(repos=make(w))), both=name == 'items-9')
    good_items = {
        'items-8': lambda w: {'/x': [w.approval(launch=f'l{i}') for i in range(8)]}, 'keys-64': lambda w: {f'/{i}': [w.approval()] for i in range(64)},
        'key-order': lambda w: {f'/{i}': [w.approval()] for i in (3, 1, 2)},
        'item-order': lambda w: {'/x': [dict(reversed(list(w.approval().items())))]},
    }
    for name, make in good_items.items():
        add(f'good-{name}', lambda w, make=make: w.write(book(repos=make(w))), unusable=False, both=True)
    fields = {
        'repo_id': (('empty', ''), ('21', '1' * 21), ('letter', 'a'), ('minus', '-1'), ('fullwidth', '１'), ('null', None), ('number', 1), ('lf', '1\n')),
        'runner': (('internal', 'internal'), ('upper', 'A'), ('empty', ''), ('null', None)),
        'launch_sha256': (('upper', 'A' * 64), ('63', 'a' * 63), ('65', 'a' * 65), ('list', [])),
        'secret_set_sha256': (('unknown', 'unknown'), ('upper', 'A' * 64)), 'runner_config_sha256': (('empty', ''), ('g', 'g' * 64)),
        'approved_at': (('space', '2026-11-19 00:00:00Z'), ('no-z', '2026-11-19T00:00:00'), ('year-0', '0000-01-01T00:00:00Z'), ('feb-30', '2026-02-30T00:00:00Z'),
                        ('feb-29-common', '2026-02-29T00:00:00Z'), ('feb-29-1900', '1900-02-29T00:00:00Z'), ('month-13', '2026-13-01T00:00:00Z'),
                        ('month-0', '2026-00-01T00:00:00Z'), ('day-0', '2026-01-00T00:00:00Z'), ('day-31-april', '2026-04-31T00:00:00Z'),
                        ('hour-24', '2026-01-01T24:00:00Z'), ('minute-60', '2026-01-01T00:60:00Z'), ('second-60', '2026-01-01T00:00:60Z'),
                        ('second-61', '2026-01-01T00:00:61Z'), ('second-62', '2026-01-01T00:00:62Z'), ('fullwidth', '２026-01-01T00:00:00Z'),
                        ('null', None), ('lf', '2026-01-01T00:00:00Z\n')),
    }
    for key, rows in fields.items():
        for name, value in rows:
            add(f'field-{key}-{name}', lambda w, key=key, value=value: w.write(book(repos={'/x': [dict(w.approval(), **{key: value})]})))
    for name, value in (('year-1', '0001-01-01T00:00:00Z'), ('year-9999', '9999-12-31T23:59:59Z'), ('feb-29-leap', '2024-02-29T00:00:00Z'), ('feb-29-2000', '2000-02-29T00:00:00Z')):
        add(f'good-date-{name}', lambda w, value=value: w.write(book(repos={'/x': [dict(w.approval(), approved_at=value)]})), unusable=False)
    add('good-repo-id-20', lambda w: w.write(book(repos={'/x': [w.approval('0' * 20)]})), unusable=False)
    # 大きさの境目。
    for name, size, bad in (('exact', MIB, False), ('over', MIB + 1, True)):
        add(f'size-{name}', lambda w, size=size: w.write(raw=plain + b' ' * (size - len(plain))), unusable=bad, both=True)
    # 深い入れ子(旧版は起動器なしで流す)。
    for depth in (10, 900, 1100, 5000, 100000):
        add(f'deep-list-{depth}', raws(b'[' * depth + b']' * depth), direct=True)
        add(f'deep-dict-{depth}', raws(b'{"a":' * depth + b'1' + b'}' * depth), direct=True)
    # 権限と持ち主と種類。
    for mode in (0o000, 0o200, 0o400, 0o600, 0o700, 0o500, 0o601, 0o602, 0o604, 0o610, 0o620, 0o640, 0o644, 0o666, 0o1600, 0o2600, 0o4600):
        add(f'mode-file-{mode:04o}', lambda w, mode=mode: w.write(book(), mode=mode), unusable=bool(mode & 0o077) or not mode & 0o400)
    for mode in (0o000, 0o100, 0o300, 0o400, 0o500, 0o600, 0o700, 0o701, 0o702, 0o705, 0o710, 0o720, 0o750, 0o755, 0o770, 0o777, 0o1700, 0o1777, 0o2700):
        add(f'mode-dir-{mode:04o}', lambda w, mode=mode: w.write(book(), folder=mode), unusable=bool(mode & 0o022) or mode & 0o500 != 0o500)
    add('mode-dir-0500-record', lambda w: w.write(book(), folder=0o500), unusable=False, both=False)
    book_.add('store', 'mode-dir-0500-write', lambda w: record_args(w, 'internal'), place=lambda w: w.write(book(), folder=0o500), rc=20)
    add('mode-parent-0777', lambda w: (w.write(book()), w.config.chmod(0o777)), unusable=False, both=True)
    add('owner', lambda w: w.write(book()), hooks={'euid_offset': 1}, both=True)
    add('owner-absent-file', lambda w: w.store_dir().mkdir(parents=True, mode=0o700), hooks={'euid_offset': 1}, both=True)
    kinds = {
        'symlink': lambda w: (w.store_dir().mkdir(parents=True, mode=0o700), (w.area / 't.json').write_bytes(plain), (w.area / 't.json').chmod(0o600),
                              w.store().symlink_to(w.area / 't.json')),
        'dangling': lambda w: (w.store_dir().mkdir(parents=True, mode=0o700), w.store().symlink_to('missing')),
        'fifo': lambda w: (w.store_dir().mkdir(parents=True, mode=0o700), os.mkfifo(w.store(), 0o600)),
        'folder': lambda w: (w.store_dir().mkdir(parents=True, mode=0o700), w.store().mkdir(0o700)),
        'dir-is-file': lambda w: (w.config.mkdir(0o700), w.store_dir().write_text('x')),
        'dir-is-fifo': lambda w: (w.config.mkdir(0o700), os.mkfifo(w.store_dir())),
    }
    for name, place in kinds.items():
        add(f'kind-{name}', place, both=True)
    add('hard-link', lambda w: (w.write(book()), os.link(w.store(), w.store_dir() / 'other')), unusable=False, both=True)


# ---------------------------------------------------------------- place

def link_chain(w, length):
    """length 段のリンクの連鎖の先頭のパス(名前を短くして、パスの長さの上限に当てない)。"""
    folder = w.area / 'c'
    folder.mkdir()
    (folder / 'end').mkdir(mode=0o700)
    for index in range(length):
        os.symlink('end' if index == 0 else f'l{index - 1}', folder / f'l{index}')
    w.note['chain'] = folder / f'l{length - 1}'


def place_cases(book_):
    def add(name, env, argv=STATUS, place=None, rc=0, **options):
        book_.add('place', name, argv, env=env, place=place, rc=rc, **options)

    def three(name, env, place=None, bad=True, **options):
        add(name, env, place=place, has='store-unusable' if bad else '', **options)
        add(f'{name}-long', env, long_args, place, world=repo_world, has='store-unusable' if bad else '', **options)
        add(f'{name}-record', env, ['record', '--choice', 'internal', '--expect-store-sha256', 'absent'], place, rc=20 if bad else 0, **options)
    three('home-only', {'XDG_CONFIG_HOME': None}, bad=False)
    three('xdg-relative', {'XDG_CONFIG_HOME': 'relative'}, bad=False)
    three('xdg-empty', {'XDG_CONFIG_HOME': ''}, bad=False)
    three('both-relative', {'HOME': 'relative', 'XDG_CONFIG_HOME': 'also'})
    three('both-unset', {'HOME': None, 'XDG_CONFIG_HOME': None})
    three('home-empty', {'HOME': '', 'XDG_CONFIG_HOME': None})
    three('home-unset-xdg', {'HOME': None}, bad=False)
    three('xdg-dots', lambda w: {'XDG_CONFIG_HOME': f'{w.area}/./x/../config//'}, bad=False)
    add('xdg-missing-root', {'XDG_CONFIG_HOME': '/r4k-no-such-folder'}, has='unset')
    three('xdg-newline', lambda w: {'XDG_CONFIG_HOME': f'{w.tmp}/a\nb\rc'})
    three('xdg-newline-good', lambda w: {'XDG_CONFIG_HOME': f'{w.area}/a\nb'}, bad=False)
    three('xdg-surrogate', lambda w: {'XDG_CONFIG_HOME': os.fsencode(w.area) + b'/a\xff'}, bad=False, needs=('rawname',))
    three('tmp', {'XDG_CONFIG_HOME': '/tmp/r4k-never-created/config'})
    three('tmp-itself', {'XDG_CONFIG_HOME': '/tmp'})
    add('tmp-neighbour', {'XDG_CONFIG_HOME': '/tmpx-r4k-never-created'}, has='unset')
    three('tmpdir', lambda w: {'XDG_CONFIG_HOME': f'{w.tmp}/config'})
    three('tmpdir-equal', lambda w: {'TMPDIR': f'{w.config}/dev-workflow'})
    three('tmpdir-neighbour', lambda w: {'TMPDIR': f'{w.area}/con'}, bad=False)
    three('tmpdir-relative', {'TMPDIR': 'area'}, bad=False)
    three('tmpdir-unset', {'TMPDIR': None}, bad=False)
    three('tmpdir-root', {'TMPDIR': '/'})
    three('tmpdir-link', lambda w: {'TMPDIR': f'{w.area}/t'}, place=lambda w: (w.config.mkdir(), (w.area / 't').symlink_to(w.config)))
    three('tmpdir-slash', lambda w: {'TMPDIR': f'{w.config}/'})
    inside = lambda w: {'XDG_CONFIG_HOME': f'{w.repo}/cfg'}  # noqa: E731
    book_.add('place', 'inside-repo-long', long_args, env=inside, world=repo_world, rc=0, has='store-unusable')
    book_.add('place', 'inside-repo-short', STATUS, env=inside, world=repo_world, rc=0, has='unset')
    book_.add('place', 'inside-repo-record', lambda w: record_args(w, approve=True, expect='absent'), env=inside, world=repo_world, rc=20)
    book_.add('place', 'inside-repo-git-dir', long_args, env=lambda w: {'XDG_CONFIG_HOME': f'{w.repo}/.git'}, world=repo_world, rc=0, has='store-unusable')
    book_.add('place', 'repo-neighbour-long', long_args, env=lambda w: {'XDG_CONFIG_HOME': f'{w.repo}x'}, world=repo_world, rc=0, has='unset')
    # symlink の置き場。
    three('link-config', lambda w: {'XDG_CONFIG_HOME': f'{w.area}/link'},
          place=lambda w: ((w.area / 'real').mkdir(), (w.area / 'link').symlink_to('real')), bad=False)
    three('link-store-dir', None, place=lambda w: (w.config.mkdir(), (w.area / 'real').mkdir(mode=0o700), w.store_dir().symlink_to('../real')), bad=False)
    three('link-dangling', None, place=lambda w: (w.config.mkdir(), w.store_dir().symlink_to('../nowhere/deep')), bad=False)
    three('link-loop', None, place=lambda w: (w.config.mkdir(), w.store_dir().symlink_to('dev-workflow')))
    three('link-into-tmpdir', None, place=lambda w: (w.config.mkdir(), w.store_dir().symlink_to(w.tmp)))
    # 解決を止めて、解決の後に symlink へ差し替わった形を作る。
    three('swapped-link', lambda w: {'XDG_CONFIG_HOME': f'{w.area}/link'},
          place=lambda w: ((w.area / 'real').mkdir(), (w.area / 'link').symlink_to('real')), hooks={'realpath': 'abspath'})
    three('missing-deep', lambda w: {'XDG_CONFIG_HOME': f'{w.area}/a/b/c'}, bad=False)
    three('middle-file', lambda w: {'XDG_CONFIG_HOME': f'{w.area}/f/c'}, place=lambda w: (w.area / 'f').write_text('x'))
    three('middle-unreadable', lambda w: {'XDG_CONFIG_HOME': f'{w.area}/a/c'}, place=lambda w: (w.area / 'a').mkdir(mode=0o000))
    three('long-name', lambda w: {'XDG_CONFIG_HOME': f'{w.area}/{"n" * 300}'})
    # リンクの連鎖の深さの境目(旧版は起動器なしで流す)。
    for length in (40, 41, 989, 991, 992, 1100):
        admit = None
        if length == 991:
            admit = {'why': 'リンクの連鎖の深さの境目', 'old': {'rc': 20, 'stdout': b'', 'stderr_has': 'RecursionError'},
                     'new': {'rc': 0, 'stdout_has': '"reason": "unset"', 'stderr': b''}}
        add(f'chain-{length}', lambda w, length=length: {'XDG_CONFIG_HOME': str(w.area / 'c' / f'l{length - 1}')},
            place=lambda w, length=length: link_chain(w, length), rc=0 if length < 990 else 20, direct=True, admit=admit)


# ---------------------------------------------------------------- repo

def repo_cases(book_):
    def add(name, argv=long_args, world=repo_world, place=approved_store, rc=0, **options):
        book_.add('repo', name, argv, world=world, place=place, rc=rc, **options)

    def approve_for(project):
        """`project(w)` の組の承認を置く。"""
        return lambda w: w.write(book('codex', {w.key(project(w))[0]: [w.match(project(w))]}))

    def with_sub(w):
        w.newrepo()
        (w.repo / 'sub/deep').mkdir(parents=True)

    def worktree(w):
        w.newrepo()
        w.git(w.repo, 'worktree', 'add', '-q', str(w.root / 'wt'))
    add('worktree', lambda w: long_args(w, w.root / 'wt'), worktree, has='approved')
    add('worktree-approves-main', long_args, worktree, approve_for(lambda w: w.root / 'wt'), has='approved')
    add('worktree-record', lambda w: record_args(w, approve=True, project=w.root / 'wt'), worktree, None, hooks={'now': NOW})

    def replaced(w):
        w.newrepo(w.root / 'old')
        w.note['old'] = str(os.stat(w.root / 'old/.git').st_ino)
        w.newrepo()
    add('same-path-other-repo', long_args, replaced, lambda w: approved_store(w, repo_id=w.note['old']), has='new-project')

    def submodule(w):
        w.newrepo(w.root / 'lib')
        w.newrepo()
        w.git(w.repo, 'submodule', '--quiet', 'add', str(w.root / 'lib'), 'mod')
    add('submodule', lambda w: long_args(w, w.repo / 'mod'), submodule, approve_for(lambda w: w.repo / 'mod'), has='approved')
    add('submodule-parent-approval', lambda w: long_args(w, w.repo / 'mod'), submodule, has='new-project')
    add('subfolder', lambda w: long_args(w, w.repo / 'sub/deep'), with_sub, approve_for(lambda w: w.repo / 'sub/deep'), has='approved')
    add('subfolder-parent-approval', lambda w: long_args(w, w.repo / 'sub/deep'), with_sub, has='runner-config-changed')
    add('bare', lambda w: long_args(w, w.root / 'bare'), lambda w: w.git(w.root, 'init', '-q', '--bare', 'bare'), None, rc=20)
    add('git-dir', lambda w: long_args(w, w.repo / '.git'), rc=20)
    add('git-dir-refs', lambda w: long_args(w, w.repo / '.git/refs'), rc=20)
    add('not-git', lambda w: long_args(w, w.root / 'plain'), lambda w: (w.root / 'plain').mkdir(), None, rc=20)
    add('missing', lambda w: long_args(w, w.root / 'missing'), None, None, rc=20)
    add('file', lambda w: long_args(w, w.root / 'f'), lambda w: (w.root / 'f').write_text('x'), None, rc=20)
    add('empty', lambda w: long_args(w, ''), repo_world, None, rc=20)
    add('surrogate-missing', lambda w: long_args(w, os.fsencode(w.root) + b'/\xff'), None, None, rc=20)
    add('empty-git-dir', lambda w: long_args(w, w.root / 'e'), lambda w: (w.root / 'e/.git').mkdir(parents=True), None, rc=20)
    add('broken-git-file', lambda w: long_args(w, w.root / 'e'), lambda w: ((w.root / 'e').mkdir(), (w.root / 'e/.git').write_text('gitdir: /none\n')), None, rc=20)
    add('no-commit', long_args, lambda w: w.git(w.root, 'init', '-q', 'r'), has='approved')

    def linked(w):
        with_sub(w)
        (w.root / 'link').symlink_to('r')
        (w.root / 'sublink').symlink_to('r/sub')
        (w.repo / 'out').symlink_to('../plain')
        (w.repo / 'inner').symlink_to('sub')
        (w.root / 'plain').mkdir()
    add('link', lambda w: long_args(w, w.root / 'link'), linked, has='approved')
    add('link-to-subfolder', lambda w: long_args(w, w.root / 'sublink'), linked, approve_for(lambda w: w.repo / 'sub'), has='approved')
    add('link-inside', lambda w: long_args(w, w.repo / 'inner'), linked, approve_for(lambda w: w.repo / 'sub'), has='approved')
    add('link-out-of-repo', lambda w: long_args(w, w.repo / 'out'), linked, rc=20)
    for name, value in (('dot-in-repo', '.'), ('repo', 'r'), ('repo-slash', 'r/'), ('repo-dots', 'r/../r'), ('repo-double', './/r//.'), ('link-relative', 'link')):
        cwd = (lambda w: w.repo) if name == 'dot-in-repo' else None
        add(f'relative-{name}', lambda w, value=value: long_args(w, value), linked, cwd=cwd, has='approved')
    add('relative-dash', lambda w: long_args(w, '-'), linked, rc=20)
    add('relative-dotdot', lambda w: long_args(w, '..'), linked, approve_for(lambda w: w.repo), cwd=lambda w: w.repo / 'sub', has='approved')

    def named(name):
        return (lambda w: long_args(w, os.path.join(os.fsencode(w.root), name)),
                lambda w: w.newrepo(os.fsdecode(os.path.join(os.fsencode(w.root), name))),
                lambda w: w.write(book('codex', {w.key(os.fsdecode(os.path.join(os.fsencode(w.root), name)))[0]:
                                                 [w.match(os.fsdecode(os.path.join(os.fsencode(w.root), name)))]})))
    add('name-unicode', *named('日本 語'.encode()), has='approved')
    add('name-quote', *named(b'a"b\\c'), has='approved')
    for name, raw in (('name-newline', b'a\nb'), ('name-newline-end', b'a\n')):
        argv, world, _ = named(raw)
        add(name, argv, world, None, rc=20)
    argv, world, _ = named(b'a\xffb')
    add('name-raw', argv, world, None, rc=20, needs=('rawname',))
    # 外から継いだ Git の指定。
    injections = {
        'git-dir': lambda w: {'GIT_DIR': str(w.root / 'other/.git')}, 'work-tree': lambda w: {'GIT_WORK_TREE': str(w.root / 'other')},
        'common-dir': lambda w: {'GIT_COMMON_DIR': str(w.root / 'other/.git')}, 'index-file': lambda w: {'GIT_INDEX_FILE': '/nonexistent'},
        'object-dir': lambda w: {'GIT_OBJECT_DIRECTORY': '/nonexistent', 'GIT_ALTERNATE_OBJECT_DIRECTORIES': '/x'},
        'config-count': lambda w: {'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'core.worktree', 'GIT_CONFIG_VALUE_0': str(w.root / 'other')},
        'config-parameters': lambda w: {'GIT_CONFIG_PARAMETERS': f"'core.worktree'='{w.root}/other'"},
        'config-key-odd': lambda w: {'GIT_CONFIG_KEY_': 'x', 'GIT_CONFIG_VALUE_ab': 'y', 'GIT_CONFIG_KEY': 'kept', 'GIT_CONFIG_COUNTX': 'kept'},
        'pathspecs': lambda w: {'GIT_LITERAL_PATHSPECS': '1', 'GIT_GLOB_PATHSPECS': '1', 'GIT_NOGLOB_PATHSPECS': '1', 'GIT_ICASE_PATHSPECS': '1'},
        'overridden': lambda w: {'GIT_NO_LAZY_FETCH': '0', 'GIT_OPTIONAL_LOCKS': '1', 'GIT_TERMINAL_PROMPT': '1'},
        'ceiling': lambda w: {'GIT_CEILING_DIRECTORIES': str(w.repo)},
        'prefix': lambda w: {'GIT_PREFIX': 'x/', 'GIT_TRACE': '0'},
    }

    def two(w):
        w.newrepo(w.root / 'other')
        with_sub(w)
    for name, env in injections.items():
        add(f'env-{name}', long_args, two, env=env, has='approved')
    add('env-surrogate', long_args, two, env={'R4K_RAW': b'\xff\xfe', 'R4K_EMPTY': ''}, has='approved')


# ---------------------------------------------------------------- config

def config_cases(book_):
    def add(name, build, project=None, rc=0, place=approved_store, **options):
        def world(w):
            w.newrepo()
            (w.repo / 'sub/deep').mkdir(parents=True)
            (w.repo / 'other').mkdir()
            build(w)
        target = (lambda w: w.repo / project) if project else (lambda w: w.repo)

        def placed(w):
            w.write(book('codex', {w.key()[0]: [w.match(target(w))]}))
        book_.add('config', name, lambda w: long_args(w, target(w)), world=world, place=placed if rc == 0 and place else None, rc=rc,
                  has='approved' if rc == 0 and place else '', **options)

    def codex(w, base=''):
        folder = w.repo / base / '.codex'
        folder.mkdir()
        return folder
    add('absent', lambda w: None)
    add('empty-dir', codex)
    add('file', lambda w: (codex(w) / 'config.toml').write_text('x = 1\n'))
    add('empty-file', lambda w: (codex(w) / 'a').write_text(''))
    add('itself-file', lambda w: (w.repo / '.codex').write_text('x'))
    add('itself-fifo', lambda w: os.mkfifo(w.repo / '.codex'))
    add('inner-fifo', lambda w: os.mkfifo(codex(w) / 'p'))
    add('modes', lambda w: ((codex(w) / 'a').write_text('x'), (w.repo / '.codex/a').chmod(0o755)))
    # 並び: `a`・`a/b`・`a.b`・`a-` は、`/` と前後の字の順で入れ替わる。
    add('order', lambda w: [((codex(w) if not (w.repo / '.codex').exists() else w.repo / '.codex') / name).mkdir() for name in ('a', 'a-', 'a.b', 'B', 'a0')]
        and [(w.repo / '.codex/a' / name).write_text(name) for name in ('b', 'z', '0')])
    add('deep', lambda w: (codex(w) / '/'.join('d' * 60)).mkdir(parents=True))
    add('unicode', lambda w: ((codex(w) / '設定').write_text('x'), (w.repo / '.codex/a\nb').write_text('y')))
    add('raw-name', lambda w: open(os.path.join(os.fsencode(codex(w)), b'\xff'), 'wb').close(), needs=('rawname',))
    add('from-top-to-project', lambda w: ((codex(w) / 'a').write_text('1'), (codex(w, 'sub') / 'a').write_text('2'), (codex(w, 'sub/deep') / 'a').write_text('3')),
        'sub/deep')
    add('beside-is-ignored', lambda w: (codex(w, 'other') / 'a').write_text('x'), 'sub/deep')
    add('below-is-ignored', lambda w: (codex(w, 'sub/deep') / 'a').write_text('x'), 'sub')
    add('case-name', lambda w: (w.repo / '.codexx').mkdir())
    links = {
        'link-itself': lambda w: ((w.repo / 'conf').mkdir(), (w.repo / '.codex').symlink_to('conf')),
        'link-itself-dangling': lambda w: (w.repo / '.codex').symlink_to('missing'),
        'link-file': lambda w: ((w.root / 'same').write_text('x'), (codex(w) / 'config.toml').symlink_to(w.root / 'same')),
        'link-deep': lambda w: ((codex(w) / 'd').mkdir(), (w.repo / '.codex/d/l').symlink_to('missing')),
        'link-newline-name': lambda w: (codex(w) / 'a\nb\rc').symlink_to('missing'),
    }
    for name, build in links.items():
        add(name, build, rc=20, )
    add('link-in-sub', lambda w: (w.repo / 'sub/.codex').symlink_to('../other'), 'sub', rc=20)
    add('link-raw-name', lambda w: os.symlink(b'x', os.path.join(os.fsencode(codex(w)), b'\xff')), rc=20, needs=('rawname',))

    def many(count):
        def build(w):
            folder = codex(w)
            for index in range(count):
                (folder / f'f{index}').write_bytes(b'')
        return build
    add('items-2000', many(1999), place=None)
    add('items-2001', many(2000), rc=20)
    add('items-3000', many(3000), rc=20)

    def bytes_total(sizes):
        def build(w):
            folder = codex(w)
            for index, size in enumerate(sizes):
                with open(folder / f'b{index}', 'wb') as handle:
                    handle.truncate(size)
        return build
    add('bytes-16-mib', bytes_total([16 * MIB]))
    add('bytes-16-mib-split', bytes_total([8 * MIB, 8 * MIB - 1, 1]))
    add('bytes-over', bytes_total([16 * MIB + 1]), rc=20)
    add('bytes-over-split', bytes_total([8 * MIB, 8 * MIB, 1]), rc=20)
    # 読めない権限。
    add('unreadable-dir', lambda w: codex(w).chmod(0o000), rc=20)
    add('unsearchable-dir', lambda w: ((codex(w) / 'a').write_text('x'), (w.repo / '.codex').chmod(0o400)), rc=20)
    add('write-only-dir', lambda w: codex(w).chmod(0o300), rc=20)
    add('unreadable-file', lambda w: ((codex(w) / 'a').write_text('x'), (w.repo / '.codex/a').chmod(0o000)), rc=20)
    add('unreadable-project', lambda w: (w.repo / 'sub').chmod(0o300), 'sub', rc=20)


# ---------------------------------------------------------------- record

def record_cases(book_):
    def add(name, argv, place=None, rc=0, world=repo_world, now=NOW, **options):
        hooks = dict(options.pop('hooks', {}), **({'now': now} if now is not None else {}))
        book_.add('record', name, argv, world=world, place=place, rc=rc, hooks=hooks or None, **options)

    def approve(**changes):
        return lambda w: record_args(w, approve=True, **changes)
    add('create-internal', lambda w: record_args(w, 'internal'))
    add('create-runner', lambda w: record_args(w, 'other-runner'))
    add('create-approval', approve())
    add('create-approval-real-time', approve(), now=None)
    add('update-approval-real-time', approve(), approved_store, now=None)
    add('create-in-existing-config', approve(), lambda w: w.config.mkdir(mode=0o755))
    add('create-in-existing-dir', approve(), lambda w: w.store_dir().mkdir(parents=True, mode=0o755))
    add('reselect-keeps-approvals', lambda w: record_args(w, 'internal'), approved_store)
    add('reselect-same', lambda w: record_args(w, 'codex'), approved_store)
    add('reapprove', approve(), approved_store)
    add('reapprove-duplicates', approve(), lambda w: approved_store(w, count=3))
    add('approve-from-internal', approve(), lambda w: approved_store(w, choice='internal', launch=OTHER))
    add('second-launch', approve(launch=OTHER), approved_store)
    add('second-secret', approve(secret='a' * 64), approved_store)
    add('second-key', approve(), lambda w: w.write(book('codex', {'/z/.git': [w.approval()], '/a/.git': [w.approval()]})))
    add('unicode-key-kept', approve(), lambda w: w.write(raw=json.dumps(book('codex', {'/あ\U0001f600\x7f/"\\': [w.approval()]}), ensure_ascii=False).encode()))
    add('surrogate-key-kept', approve(), lambda w: w.write(book('codex', {'/\ud800x': [w.approval()]})))

    def shuffled(w):
        item = w.match(launch=OTHER)
        w.write(raw=json.dumps({'repos': {w.key()[0]: [dict(reversed(list(item.items())))]}, 'choice': 'codex', 'schema': 1}).encode())
    add('key-order-kept', approve(), shuffled)
    add('key-order-kept-reselect', lambda w: record_args(w, 'internal'), shuffled)

    def eight(orders, extra=None):
        def place(w):
            items = [w.match(launch=f'launch {index}', when=NOW - 1000 + order) for index, order in enumerate(orders)]
            if extra is not None:
                items[extra] = w.match(when=NOW - 5000)
            w.write(book('codex', {w.key()[0]: items}))
        return place
    add('ninth-drops-oldest', approve(), eight((5, 3, 8, 1, 7, 2, 6, 4)))
    add('ninth-same-times', approve(), eight((1,) * 8))
    add('ninth-tie-at-end', approve(), eight((5, 5, 5, 5, 5, 5, 2, 2)))
    add('ninth-newer-than-now', approve(), eight((9000,) * 8))
    add('eighth-reapprove-oldest', approve(), eight((5, 3, 8, 1, 7, 2, 6, 4), extra=3))

    def many_keys(count, odd=17, same=False, own=False, base=1000):
        def place(w):
            repos = {}
            for index in range(count):
                when = 5000 if same else (10 if index == odd else base + index)
                repos[f'/nowhere/repo-{index}/.git'] = [w.approval(when=when), w.approval(launch='x', when=1)]
            if own:
                repos[w.key()[0]] = [w.match(when=0)]
            w.write(book('codex', repos))
        return place
    add('key-64', approve(), many_keys(63))
    add('key-65-drops-oldest', approve(), many_keys(64))
    add('key-65-same-times', approve(), many_keys(64, same=True))
    # ほかの鍵が全部、今より新しい(時計が戻った形)。自分の鍵は、いちばん古くても残す。
    add('key-65-own-is-oldest', approve(), many_keys(64, odd=None, base=NOW + 1000))
    add('key-64-own-kept', approve(), many_keys(63, own=True))
    add('key-64-reselect', lambda w: record_args(w, 'internal'), many_keys(64))
    # 21 と 22。何も作らない。
    add('tuple-mismatch-absent', approve(tuple_sha=ZERO), rc=21)
    add('tuple-mismatch-existing', approve(tuple_sha=ZERO), lambda w: w.write(book('internal')), rc=21)
    add('store-mismatch-absent', lambda w: record_args(w, 'internal', expect='absent'), lambda w: w.write(book()), rc=22)
    add('store-mismatch-value', lambda w: record_args(w, 'internal', expect=ZERO), lambda w: w.write(book()), rc=22)
    add('store-mismatch-missing-file', lambda w: record_args(w, 'internal', expect=ZERO), rc=22)
    add('both-mismatch-is-22', approve(tuple_sha=ZERO, expect=ZERO), rc=22)
    add('unusable-before-22', lambda w: record_args(w, 'internal', expect=ZERO), lambda w: w.write(raw=b'{'), rc=20)
    add('no-git-before-22', lambda w: record_args(w, approve=True, project=w.root, expect=ZERO, tuple_sha=ZERO), rc=20)
    add('no-config-list', lambda w: record_args(w, 'other-runner', approve=True, tuple_sha=ZERO), rc=20)
    add('config-link', approve(tuple_sha=ZERO), world=lambda w: (w.newrepo(), (w.repo / '.codex').symlink_to('x')), rc=20)

    def sized(total):
        """選び直した後の大きさがちょうど total になる保存ファイル(鍵の長さで合わせる)。"""
        def place(w):
            def written(length):
                data = book('internal', {'/' + 'k' * length: [w.approval()]})
                return len(json.dumps(data, indent=2)) + 1
            w.write(book('codex', {'/' + 'k' * (total - written(0)): [w.approval()]}))
        return place
    add('size-exact', lambda w: record_args(w, 'internal'), sized(MIB))
    add('size-over', lambda w: record_args(w, 'internal'), sized(MIB + 1), rc=20)
    add('size-over-unicode', lambda w: record_args(w, 'internal'),
        lambda w: w.write(raw=json.dumps(book('codex', {'/' + chr(0x3042 + i) * 30000: [w.approval()] for i in range(10)}), ensure_ascii=False).encode()), rc=20)
    for mask in (0o000, 0o022, 0o077, 0o277, 0o777):
        add(f'umask-{mask:03o}', approve(), launch={'umask': mask}, rc=20 if mask == 0o777 else 0)
        add(f'umask-{mask:03o}-existing', approve(), approved_store, launch={'umask': mask})
    add('stale-temporary-kept', lambda w: record_args(w, 'internal'), lambda w: (w.write(book()), (w.store_dir() / f'.{STORE}.1.tmp').write_text('old')))
    add('mode-0400-replaced', lambda w: record_args(w, 'internal'), lambda w: w.write(book(), mode=0o400))


# ---------------------------------------------------------------- crash・race

SAVE_POINTS = ('save-start', 'mkdir', 'store-recheck', 'tmp-created', 'write', 'write-half', 'fsync-file', 'after-fsync', 'rename', 'after-rename', 'fsync-dir')


def crash_cases(book_):
    def add(name, place, rc, argv=lambda w: record_args(w, approve=True), **options):
        hooks = dict(options.pop('hooks', {}), now=NOW)
        book_.add('crash', name, argv, world=repo_world, place=place, rc=rc, hooks=hooks, **options)
    for point in SAVE_POINTS:
        if point != 'mkdir':
            add(f'kill-{point}-existing', lambda w: approved_store(w, launch=OTHER), -9, stop=point, act='kill')
        add(f'kill-{point}-new', None, -9, stop=point, act='kill')
    for point in ('mkdir', 'write', 'fsync-file', 'rename', 'fsync-dir'):
        for name, number in (('enospc', 28), ('eio', 5), ('eacces', 13)):
            if point != 'mkdir':
                add(f'fail-{point}-{name}-existing', lambda w: approved_store(w, launch=OTHER), 20, hooks={'fail': {'at': point, 'errno': number}})
            add(f'fail-{point}-{name}-new', None, 20, hooks={'fail': {'at': point, 'errno': number}})
    for limit in (0, 1, 100):
        add(f'fsize-{limit}', approved_store, 20, lambda w: record_args(w, 'internal'), launch={'fsize': limit}, direct=True)


def race_cases(book_):
    def add(name, stop, act, argv, rc, place=approved_store, world=repo_world, **options):
        book_.add('race', name, argv, world=world, place=place, stop=stop, act=act, rc=rc, hooks={'now': NOW}, **options)

    def append(w):
        with open(w.store(), 'ab') as handle:
            handle.write(b' ')

    def shrink(w):
        os.truncate(w.store(), 5)

    def rewrite(w):
        # 大きさの同じ別の中身(時刻が変わる)。
        raw = w.store().read_bytes()
        w.store().write_bytes(raw.replace(b'codex', b'other', 1))

    def replace(w):
        raw = w.store().read_bytes()
        w.store().with_name('n').write_bytes(raw)
        w.store().with_name('n').chmod(0o600)
        os.replace(w.store().with_name('n'), w.store())

    def swap_dir(w):
        w.store_dir().rename(w.area / 'moved')
        w.store_dir().symlink_to(w.area / 'moved')

    def remove(w):
        w.store().unlink()

    def swap_file(w):
        w.store().rename(w.area / 'moved.json')
        w.store().symlink_to(w.area / 'moved.json')
    changes = {'append': append, 'shrink': shrink, 'rewrite': rewrite, 'replace': replace, 'remove': remove, 'swap-file': swap_file}
    for name, act in changes.items():
        for point in ('store-opened', 'store-read'):
            if (name, point) == ('shrink', 'store-opened') or name != 'shrink':
                add(f'{point}-{name}-short', point, act, STATUS, 0, world=None, place=lambda w: w.write(book()), has='store-unusable')
                add(f'{point}-{name}-record', point, act, lambda w: record_args(w, 'internal'), 20)
    add('store-read-shrink-short', 'store-read', shrink, STATUS, 0, world=None, place=lambda w: w.write(book()), has='store-unusable')
    # 確かめの後・書く直前の書き換え。
    add('save-append', 'save-start', append, lambda w: record_args(w, approve=True), 22)
    add('save-rewrite', 'store-recheck', rewrite, lambda w: record_args(w, approve=True), 22)
    add('save-replace-same', 'save-start', replace, lambda w: record_args(w, approve=True), 0)
    add('save-remove', 'save-start', remove, lambda w: record_args(w, approve=True), 22)
    add('save-swap-file', 'save-start', swap_file, lambda w: record_args(w, approve=True), 20)
    add('save-swap-dir', 'save-start', swap_dir, lambda w: record_args(w, approve=True), 20)
    add('save-open-dir', 'save-start', lambda w: w.store_dir().chmod(0o777), lambda w: record_args(w, approve=True), 20)
    add('save-created-meanwhile', 'save-start', lambda w: w.write(book('internal')), lambda w: record_args(w, approve=True), 22, place=None)
    add('save-dir-created-meanwhile', 'save-start', lambda w: w.store_dir().mkdir(parents=True, mode=0o700), lambda w: record_args(w, approve=True), 0, place=None)
    add('save-link-created-meanwhile', 'save-start', lambda w: (w.config.symlink_to('home')), lambda w: record_args(w, approve=True), 20, place=None)
    add('save-dir-removed', 'save-start', lambda w: wipe(w.store_dir()), lambda w: record_args(w, approve=True), 20)
    add('save-mode-after-recheck', 'tmp-created', append, lambda w: record_args(w, approve=True), 0)
    add('swap-dir-while-reading', 'store-opened', swap_dir, STATUS, 0, world=None, place=lambda w: w.write(book()))

    def codex_world(w):
        w.newrepo()
        (w.repo / '.codex').mkdir()
        (w.root / 'elsewhere').mkdir()

    def swap_codex(w):
        # 旧版と Rust の両方で同じ形から始めるため、終わった後に比較器が `undo` で戻す。
        (w.repo / '.codex').rename(w.root / 'kept')
        (w.repo / '.codex').symlink_to('../elsewhere')
        w.note['undo'] = lambda: ((w.repo / '.codex').unlink(), (w.root / 'kept').rename(w.repo / '.codex'))

    def drop_codex(w):
        (w.repo / '.codex').rename(w.root / 'kept')
        w.note['undo'] = lambda: (w.root / 'kept').rename(w.repo / '.codex')
    def file_world(w):
        w.newrepo()
        (w.repo / '.codex').write_text('same')
        (w.root / 'elsewhere').write_text('same')
    add('config-swap-file-link', 'config-entry', swap_codex, long_args, 20, world=file_world)
    add('config-swap-link', 'config-entry', swap_codex, long_args, 20, world=codex_world)
    add('config-removed', 'config-entry', drop_codex, long_args, 20, world=codex_world)


# ---------------------------------------------------------------- secret

SECRET_FILES = {'.env': 'S', '.dev.vars': 'S', 'app/.env.local': 'S', 'keys/a/b.pem': 'S', 'src/main.py': 'x', 'README.md': 'x', 'envfile': 'x'}


def declared_world(w):
    w.newrepo()
    w.profile('secret_paths: ["keys/**"]\n')
    w.files(SECRET_FILES)
    (w.repo / '.gitignore').write_text('.env\n.dev.vars\n.env.local\nkeys/\n')
    w.git(w.repo, 'add', 'src/main.py', 'README.md', '.gitignore')


DECLARED = ['.dev.vars', '.env', 'app/.env.local', 'keys/a/b.pem']
DECLARED_GLOBS = DEFAULT_GLOBS + ['keys/**']


def env_world(w):
    w.newrepo()
    w.files(['.env', 'a.txt'])


def secret_cases(book_):
    def add(name, world=env_world, argv=None, rc=0, **options):
        book_.add('secret', name, argv or (lambda w: ['secret-set', '--cwd', w.repo]), world=world, rc=rc, **options)

    def rooted(w):
        w.newrepo()
        src = w.repo / 'src'
        src.mkdir()
        w.profile('secret_paths: ["secrets/**", "/root-only.key"]\n', src)
        w.files(['secrets/a.key', '.dev.vars', '.env.local', 'root-only.key', 'sub/root-only.key', 'src/root-only.key', 'src/a.py'])
        (w.repo / '.gitignore').write_text('.dev.vars\n.env.local\nsecrets/\n*.key\n')

    def many_ignored(w):
        w.newrepo()
        (w.repo / '.env').write_text('x')
        (w.repo / '.gitignore').write_text('node_modules/\n')
        (w.repo / 'node_modules').mkdir()
        for index in range(20000):
            (w.repo / 'node_modules' / f'f{index}').write_bytes(b'')

    def tracked(w):
        w.newrepo()
        w.files(['.env.a', 'z/.env', '.env.b'])
        w.git(w.repo, 'add', '.env.a', 'z/.env')
    # 旧版の回帰テストの 8 件。
    add('declared', declared_world, has='"count": 4')
    add('rooted', rooted, lambda w: ['secret-set', '--cwd', w.repo / 'src'], has='"count": 4')
    add('many-ignored', many_ignored, has='"count": 1')
    add('order', lambda w: (w.newrepo(), w.files(['.env.b', 'z/.env', '.env.a', 'a/.env', '.env'])), has='"count": 5')
    add('tracked-and-untracked', tracked, has='"count": 3')
    add('no-match', repo_world, has='"count": 0')
    add('broken-store', env_world, place=lambda w: w.write(raw=b'{', mode=0o644), has='"count": 1')
    add('not-git', lambda w: (w.root / 'plain').mkdir(), lambda w: ['secret-set', '--cwd', w.root / 'plain'], rc=20)
    add('missing', None, lambda w: ['secret-set', '--cwd', w.root / 'missing'], rc=20)
    # profile の形。
    good = {
        'null': 'secret_paths:\n', 'empty': '', 'comment': '# x\n', 'empty-list': 'secret_paths: []\n', 'other-keys': 'a: 1\nb: [x]\n',
        'one': 'secret_paths:\n  - keys/**\n', 'dup-default': 'secret_paths: [".env", "x", "x"]\n', 'unicode': 'secret_paths: ["鍵/*"]\n',
        'space': 'secret_paths: ["a b", " c"]\n', 'dash': 'secret_paths: ["-Eiz", "--"]\n', 'specials': 'secret_paths: ["a.b+c(d)|e^f", "a\\\\b"]\n',
        'question': 'secret_paths: ["a?t"]\n', 'stars': 'secret_paths: ["**/x/**", "*.txt"]\n', 'trailing-slash': 'secret_paths: ["keys/"]\n',
        'leading-slash': 'secret_paths: ["/a.txt"]\n', 'merge': 'x: &a {secret_paths: [k]}\n<<: *a\n', 'merge-override': 'x: &a {secret_paths: [k]}\n<<: *a\nsecret_paths: [m]\n',
        'anchors': 'l: &l [keys/**]\nsecret_paths: *l\n', 'crlf': 'secret_paths:\r\n  - keys/**\r\n', 'bom': '\ufeffsecret_paths: [k]\n', 'folded': 'secret_paths: [>-\n  a\n  ]\n',
        'json': '{"secret_paths": ["k\\u0065ys/**"]}\n', 'duplicate-other-key': 'a: 1\na: 2\n', 'yes-string': 'secret_paths: ["yes", \'1\']\n',
    }
    bad = {
        'string': 'secret_paths: keys\n', 'number-item': 'secret_paths: [1]\n', 'bool-item': 'secret_paths: [yes]\n', 'null-item': 'secret_paths: [~]\n', 'map': 'secret_paths: {a: 1}\n',
        'list-top': '- a\n', 'scalar-top': 'x\n', 'broken': 'a: [\n', 'tab': 'a:\n\t- b\n', 'two-documents': 'a: 1\n---\nb: 2\n', 'duplicate': 'secret_paths: [a]\nsecret_paths: [b]\n',
        'duplicate-nested': 'x: {secret_paths: [a], secret_paths: [b]}\n', 'empty-item': 'secret_paths: [""]\n', 'double-slash': 'secret_paths: ["a//b"]\n', 'only-slash': 'secret_paths: ["/"]\n',
        'dollar': 'secret_paths: ["a$b"]\n', 'bracket': 'secret_paths: ["a[b]"]\n', 'brace': 'secret_paths: ["{a,b}"]\n', 'quote': 'secret_paths: ["a\'b"]\n', 'control': 'secret_paths: ["a\\tb"]\n',
        'newline-item': 'secret_paths: ["a\\nb"]\n', 'lone-surrogate': 'secret_paths: ["\\uD800"]\n', 'python-tag': '!!python/object/apply:os.system ["x"]\n', 'unknown-tag': 'a: !x 1\n',
        'undefined-alias': 'a: *x\n', 'timestamp-item': 'secret_paths: [2026-01-01]\n', 'invalid-utf8': b'secret_paths: [\xff]\n', 'utf-16': 'secret_paths: [a]\n'.encode('utf-16'),
        'nul': b'a: "\0"\n', 'unhashable': '? [a]\n: 1\n', 'all-paths': 'secret_paths: ["**"]\n', 'all-paths-star': 'secret_paths: ["*"]\n',
    }

    def with_profile(text):
        def world(w):
            w.newrepo()
            w.files(['.env', 'a.txt', 'keys/a', 'k', 'm', 'x/y', 'a b', '鍵/z', 'a.b+c(d)|e^f', 'a\\b', '-Eiz', 'yes', '1', 'a'])
            w.profile(text)
        return world
    unusual = {'null': 20, 'folded': 20}
    for name, text in good.items():
        add(f'profile-{name}', with_profile(text), rc=unusual.get(name, 0))
    for name, text in bad.items():
        add(f'profile-bad-{name}', with_profile(text), rc=20)

    def big_profile(size):
        head = b'secret_paths: [k]\n#'
        return with_profile(head + b'x' * (size - len(head) - 1) + b'\n')
    add('profile-size-exact', big_profile(MIB))
    add('profile-size-over', big_profile(MIB + 1), rc=20)
    kinds = {
        'link': lambda w: (env_world(w), (w.repo / '.claude').mkdir(), (w.root / 'p').write_text('secret_paths: [k]\n'), (w.repo / '.claude/project-profile.yml').symlink_to(w.root / 'p')),
        'dir-link': lambda w: (env_world(w), (w.root / 'c').mkdir(), (w.repo / '.claude').symlink_to(w.root / 'c')),
        'folder': lambda w: (env_world(w), (w.repo / '.claude/project-profile.yml').mkdir(parents=True)),
        'fifo': lambda w: (env_world(w), (w.repo / '.claude').mkdir(), os.mkfifo(w.repo / '.claude/project-profile.yml')),
        'unreadable': lambda w: (env_world(w), w.profile('a: 1\n'), (w.repo / '.claude/project-profile.yml').chmod(0)),
        'claude-is-file': lambda w: (env_world(w), (w.repo / '.claude').write_text('x')),
    }
    for name, world in kinds.items():
        add(f'profile-kind-{name}', world, rc=20)
    add('profile-kind-empty-dir', lambda w: (env_world(w), (w.repo / '.claude').mkdir()))
    # 一覧の形。
    add('empty-list', lambda w: w.git(w.root, 'init', '-q', 'r'), has='"count": 0')
    add('case-fold', lambda w: (w.newrepo(), w.files(['.ENV', 'd/.Env.X', '.DEV.vars', '.envx', 'x.env'])), has='"count": 3')
    add('directory-named-env', lambda w: (w.newrepo(), w.files(['.env/a', '.env.d/b/c', 'q/.env/x'])), has='"count": 3')
    add('odd-names', lambda w: (w.newrepo(), w.files(['a\nb/.env', '.env.\r', '日本/.env', 'a\n.env', '.env.\\', '.env."'])))
    add('raw-names', lambda w: (w.newrepo(), [open(os.path.join(os.fsencode(w.repo), name), 'wb').close() for name in (b'.env.\xff', b'\xfe', b'.env.\xe3\x81')]), needs=('rawname',))

    def merged(w):
        w.newrepo()
        w.files(['.env', 'b'], text='1')
        w.git(w.repo, 'add', '.env')
        w.git(w.repo, 'commit', '-qm', 'a')
        w.git(w.repo, 'checkout', '-qb', 'x')
        w.files(['.env'], text='2')
        w.git(w.repo, 'commit', '-qam', 'b')
        w.git(w.repo, 'checkout', '-q', 'main')
        w.files(['.env'], text='3')
        w.git(w.repo, 'commit', '-qam', 'c')
        try:
            w.git(w.repo, 'merge', '-q', 'x')
        except RuntimeError:
            pass
    add('conflicted-entry-once', merged, has='"count": 1')

    def deleted(w):
        env_world(w)
        w.git(w.repo, 'add', '.env')
        (w.repo / '.env').unlink()
    add('deleted-but-tracked', deleted, has='"count": 1')
    add('nested-repo', lambda w: (env_world(w), w.newrepo(w.repo / 'in'), w.files(['.env'], w.repo / 'in')))
    add('hits-20000', lambda w: (w.newrepo(), (w.repo / '.env').mkdir(), [(w.repo / '.env' / f'long-name-{index:06}').write_bytes(b'') for index in range(20000)]),
        pass_stdin=True, has='"count": 20000')
    # `--cwd` の形。
    def cwd_world(w):
        env_world(w)
        w.profile('secret_paths: [a.txt]\n')
        (w.repo / 'sub').mkdir()
        (w.root / 'link').symlink_to('r')
        for name in ('-1', '- x', '-x', '-h x', '--cwd=a b', '-', '-1.5', '-.5', '--ref', '--', '--cw', '-é', '--x y'):
            w.newrepo(w.root / name)
            w.files(['.env'], w.root / name)
    shapes = {'dot': ('.', 0), 'repo': ('r', 0), 'repo-slashes': ('r//', 0), 'repo-dot': ('./r/.', 0), 'repo-dots': ('r/sub/..', 0), 'subfolder': ('r/sub', 0), 'link': ('link', 20),
              'link-slash': ('link/', 20), 'link-dot': ('link/.', 20), 'link-dots': ('link/sub/..', 0), 'dot-slash-dash': ('./-x', 0), 'empty': ('', 20), 'git-dir': ('r/.git', 20)}
    for name, (value, code) in shapes.items():
        add(f'cwd-{name}', cwd_world, lambda w, value=value: ['secret-set', '--cwd', value], rc=code, cwd=(lambda w: w.repo) if name == 'dot' else None)
        if name not in ('dot', 'empty'):
            add(f'cwd-{name}-absolute', cwd_world, lambda w, value=value: ['secret-set', '--cwd', f'{w.root}/{value}'], rc=code)
    for name, value, code in (('dash', '-', None), ('minus-one', '-1', None), ('dash-space', '- x', None), ('dash-x', '-x', None), ('h-space', '-h x', None), ('cwd-eq', '--cwd=a b', None),
                              ('minus-float', '-1.5', None), ('minus-point', '-.5', None), ('ref', '--ref', None), ('cw', '--cw', None), ('dash-unicode', '-é', None), ('long-space', '--x y', None)):
        add(f'cwd-option-{name}', cwd_world, lambda w, value=value: ['secret-set', f'--cwd={value}'], rc=code)
    add('cwd-surrogate-missing', cwd_world, lambda w: ['secret-set', '--cwd', b'\xff'], rc=20)
    add('cwd-file', cwd_world, ['secret-set', '--cwd', 'r/a.txt'], rc=20)
    add('cwd-repeated', cwd_world, ['secret-set', '--cwd', 'missing', '--cwd', 'r'])
    add('worktree', lambda w: (declared_world(w), w.git(w.repo, 'worktree', 'add', '-q', str(w.root / 'wt')), w.files(['.env'], w.root / 'wt')), lambda w: ['secret-set', '--cwd', w.root / 'wt'])
    add('bare', lambda w: w.git(w.root, 'init', '-q', '--bare', 'bare'), lambda w: ['secret-set', '--cwd', w.root / 'bare'], rc=20)
    add('sha256-repo', lambda w: (w.git(w.root, 'init', '-q', '--object-format=sha256', 'r'), w.files(['.env'])), has='"count": 1')
    add('env-injection', lambda w: (env_world(w), w.newrepo(w.root / 'other')), env=lambda w: {'GIT_DIR': str(w.root / 'other/.git'), 'GIT_ICASE_PATHSPECS': '1', 'GIT_CONFIG_COUNT': '1',
                                                                                         'GIT_CONFIG_KEY_0': 'core.worktree', 'GIT_CONFIG_VALUE_0': '/x'}, has='"count": 1')
    add('grep-options', env_world, env={'GREP_OPTIONS': '-v', 'GREP_COLORS': 'mt=1', 'LC_ALL': None, 'LANG': 'C.UTF-8'}, has='"count": 1')


# ---------------------------------------------------------------- part

def written(w, name, data):
    path = w.root / name
    path.write_bytes(data)
    return str(path)


def part_cases(book_):
    one, three = {TIMEOUT_ENV: '1'}, {TIMEOUT_ENV: '3'}

    def secret(w):
        return ['secret-set', '--cwd', w.repo]

    def add(name, rules, argv=secret, rc=20, world=env_world, env=None, **options):
        # 打ち切りになる件だけ、上限を短くする。型の子(Python)の起動を挟む件は、混んだ機械でもそこで切れないように 3 秒。
        if env is None and '打ち切った' in options.get('has', ''):
            env = three if argv is secret else one
        book_.add('part', name, argv, world=world, rules=rules, rc=rc, env=env, **options)
    approve = lambda w: record_args(w, approve=True, tuple_sha=ZERO)  # noqa: E731
    # 終わらない子。
    add('hang-git-secret', (('git', '*', 'hang'),), has='打ち切った')
    add('hang-git-long', (('git', '*', 'hang'),), long_args, has='打ち切った')
    add('hang-git-record', (('git', '*', 'hang'),), approve, has='打ち切った')
    add('hang-git-toplevel', (('git', 'arg=--show-toplevel', 'hang'),), long_args, has='打ち切った')
    add('hang-git-ls-files', (('git', 'arg=ls-files', 'hang'),), has='打ち切った')
    add('hang-git-inside-profiles', (('git', 'arg=--show-object-format', 'hang'),), has='secret-profiles.py が 3 秒で終わらないので打ち切った')
    add('hang-grep-inside-ere', (('grep', 'inner', 'hang'),), has='diff-snapshot.sh が 3 秒で終わらないので打ち切った')
    add('hang-grep-main', (('grep', 'main', 'hang'),), has='grep が 3 秒で終わらないので打ち切った')
    add('hang-grep-without-reading', lambda w: (('git', 'arg=ls-files', 'out', written(w, 'list', b''.join(b'file-%06d\0' % i for i in range(20000))), '0'),
                                                ('grep', 'main-pass', 'hang')), pass_stdin=True, has='grep が 3 秒で終わらないので打ち切った')
    # 出力は終わっても、動き続ける・標準出力を持ち続ける。
    top = lambda w: os.fsencode(w.repo) + b'\n'  # noqa: E731
    add('closed-output-keeps-running', lambda w: (('git', 'arg=--show-toplevel', 'out-hang', written(w, 'top', top(w))),), has='打ち切った')
    add('open-output-keeps-running', lambda w: (('git', 'arg=--show-toplevel', 'open-hang', written(w, 'top', top(w))),), has='打ち切った')
    add('grandchild-holds-output', lambda w: (('git', 'arg=--show-toplevel', 'grand', written(w, 'top', top(w)), '0', '100'),), has='打ち切った')
    add('grandchild-holds-output-failed', lambda w: (('git', 'arg=--show-toplevel', 'grand', written(w, 'top', top(w)), '3', '100'),), has='打ち切った')
    add('grandchild-short', lambda w: (('git', 'arg=--show-toplevel', 'grand', written(w, 'top', top(w)), '0', '1'),), rc=0, env={TIMEOUT_ENV: '20'})
    add('escaped-grandchild', lambda w: (('git', 'arg=--show-toplevel', 'escape', written(w, 'top', top(w)), '0', '5'),), has='打ち切った')
    add('grandchild-inside-profiles', lambda w: (('git', 'arg=--show-object-format', 'grand', written(w, 'fmt', b'sha1\n'), '0', '100'),), has='打ち切った')
    # 終了値。
    for code in (1, 2, 128, 255):
        add(f'git-exit-{code}', (('git', '*', 'exit', str(code)),), long_args, has=f'終了コード {code}')
        add(f'ls-files-exit-{code}', (('git', 'arg=ls-files', 'exit', str(code)),), has=f'終了コード {code}')
    add('git-killed', (('git', '*', 'kill', '9'),), long_args, has='終了コード -9')
    add('git-terminated-ls-files', (('git', 'arg=ls-files', 'kill', '15'),), has='終了コード -15')
    add('object-format-fails', (('git', 'arg=--show-object-format', 'exit', '1'),), has='終了コード 20')
    add('object-format-killed', (('git', 'arg=--show-object-format', 'kill', '9'),), has='終了コード 20')
    for code in (2, 3, 127):
        add(f'grep-exit-{code}', (('grep', 'main', 'exit', str(code)),), has=f'終了コード {code}')
    add('grep-killed', (('grep', 'main', 'kill', '9'),), has='終了コード -9')
    add('grep-exit-1', (('grep', 'main', 'exit', '1'),), rc=0, has='"count": 0')
    add('grep-inner-exit-2', (('grep', 'inner', 'exit', '2'),), has='diff-snapshot.sh の終了コード')
    # 正規表現の子の中の grep が、標準エラーに文を出す(2026-12-27 の fd 2 の決定。1 MiB はパイプの容量を超える)。
    for form in ('-Eqz', '-Eiqz'):
        for size_name, size in (('short', 40), ('1-mib', MIB)):
            for code in (0, 1, 2):
                # 本物と同じく標準入力を読んでから終わる形と、読まずに終わる形。
                add(f'grep-noise{form}-{size_name}-exit-{code}', (('grep', f'arg={form}', 'read-noise', str(size), str(code)),), rc=None, uses=form)
                add(f'grep-noise-unread{form}-{size_name}-exit-{code}', (('grep', f'arg={form}', 'noise', str(size), str(code)),), rc=None, uses=form)
    # 出力の形の崩れ。
    shapes = {'empty': b'', 'no-newline': b'/x', 'two-lines': b'/x\n/y\n', 'relative': b'x\n', 'only-newline': b'\n', 'nul': b'/x\0\n', 'raw': b'/\xff\n', 'spaces': b'/x  \n'}
    for name, data in shapes.items():
        add(f'git-output-{name}', lambda w, data=data: (('git', '*', 'out', written(w, 'out', data), '0'),), long_args)
        add(f'toplevel-output-{name}', lambda w, data=data: (('git', 'arg=--show-toplevel', 'out', written(w, 'out', data), '0'),), rc=None)
    add('toplevel-elsewhere', lambda w: (('git', 'arg=--show-toplevel', 'out', written(w, 'out', b'/usr\n'), '0'),), long_args, has='作業ツリーの中でない')
    add('toplevel-unnormalized', lambda w: (('git', 'arg=--show-toplevel', 'out', written(w, 'out', os.fsencode(w.root) + b'/x/../r/./\n'), '0'),), long_args, rc=0)
    for name, data, code in (('sha1-spaces', b' sha1 \n\n', 0), ('sha256', b'sha256\n', 0), ('empty', b'', 20), ('sha512', b'sha512\n', 20), ('upper', b'SHA1\n', 20)):
        add(f'object-format-{name}', lambda w, data=data: (('git', 'arg=--show-object-format', 'out', written(w, 'out', data), '0'),), rc=code)
    for name, data in (('no-final-nul', b'.env\0a'), ('double-nul', b'\0\0.env\0\0a\0'), ('duplicates', b'.env\0a\0.env\0'), ('only-nul', b'\0'), ('newline', b'a\n.env\0.env\nb\0'), ('raw', b'.env.\xff\0\xff\0')):
        add(f'ls-files-{name}', lambda w, data=data: (('git', 'arg=ls-files', 'out', written(w, 'out', data), '0'),), rc=0)
    for name, data, code in (('no-final-nul', b'.env', 20), ('empty', b'', 20), ('newline-end', b'.env\n', 20), ('duplicates', b'.env\0.env\0', 0), ('unsorted', b'b\0a\0', 0), ('only-nul', b'\0', 0)):
        add(f'grep-output-{name}', lambda w, data=data: (('grep', 'main', 'out', written(w, 'out', data), '0'),), rc=code)
    # 起動できない。
    add('git-missing', (), long_args, path_only=('git',), env=lambda w: dict(PATH=str(w.shim / 'bin')), has='FileNotFoundError')
    add('git-missing-secret', (), path_only=('git',), env=lambda w: dict(PATH=str(w.shim / 'bin')), has='FileNotFoundError')
    add('grep-missing', (), path_only=('grep',), env=lambda w: dict(PATH=str(w.shim / 'bin')), has='')
    add('path-empty', (), long_args, env=dict(PATH=''), has='起動できない')
    add('path-unset', (), long_args, env=dict(PATH=None), rc=None)
    add('git-not-executable', (), long_args, place=lambda w: ((w.area / 'b').mkdir(), (w.area / 'b/git').write_text('x')), env=lambda w: dict(PATH=str(w.area / 'b')), has='PermissionError')
    add('git-not-executable-then-good', (), long_args, place=lambda w: ((w.area / 'b').mkdir(), (w.area / 'b/git').write_text('x')), env=lambda w: dict(PATH=f'{w.area}/b:{w.shim}/bin'), rc=0)
    add('git-is-folder', (), long_args, place=lambda w: (w.area / 'b/git').mkdir(parents=True), env=lambda w: dict(PATH=str(w.area / 'b')), has='起動できない')
    add('git-exec-format', (), long_args, place=lambda w: ((w.area / 'b').mkdir(), (w.area / 'b/git').write_text('x'), (w.area / 'b/git').chmod(0o755)), env=lambda w: dict(PATH=str(w.area / 'b')), has='OSError')
    add('git-relative-path', (), long_args, place=lambda w: ((w.area / 'b').mkdir(), shutil.copy(w.shim / 'bin/git', w.area / 'b/git')), env=lambda w: dict(PATH=f'shim/bin:{w.area}'), rc=0)
    # 打ち切りの秒数の読み方。1 と読む形だけが 1 秒で止まる(ほかは、終わる子で既定の 60 秒のまま通る)。
    for name, value in (('01', '01'), ('1', '1')):
        add(f'timeout-{name}', (('git', '*', 'hang'),), long_args, env={TIMEOUT_ENV: value}, has='1 秒で終わらない')
    add('timeout-2', (('git', '*', 'hang'),), long_args, env={TIMEOUT_ENV: '2'}, has='2 秒で終わらない')
    for name, value in (('0', '0'), ('00', '00'), ('60', '60'), ('61', '61'), ('99', '99'), ('001', '001'), ('word', 'x'), ('empty', ''), ('minus', '-1'), ('fullwidth', '１'), ('newline', '1\n'), ('space', ' 1')):
        # 2 秒で終わる git。1 秒と読めば打ち切りになり、読まなければ通る。
        add(f'timeout-{name}', lambda w: (('git', 'arg=--git-common-dir', 'grand', written(w, 'out', os.fsencode(w.repo) + b'/.git\n'), '0', '2'),), long_args, env={TIMEOUT_ENV: value}, rc=0)


# ---------------------------------------------------------------- runtime

def runtime_cases(book_):
    def add(name, argv, rc=0, world=repo_world, **options):
        book_.add('runtime', name, argv, world=world, rc=rc, **options)

    def secret(w):
        return ['secret-set', '--cwd', w.repo]
    commands = {'status': (STATUS, {}), 'long': (long_args, {'place': approved_store}), 'record': (lambda w: record_args(w, 'internal'), {}),
                'help': (['--help'], {}), 'usage': (['status', '--bad'], {}), 'unusable': (STATUS, {'place': lambda w: w.write(raw=b'{')})}
    codes = {'usage': 2}
    # PYTHONOPTIMIZE が 2 以上なら、どのコマンドも説明文が無くて止まる。
    for name, value in (('2', '2'), ('3', '3'), ('word', 'x'), ('minus', '-1'), ('1', '1'), ('0', '0'), ('empty', ''), ('space', ' 2')):
        add(f'optimize-{name}-status', STATUS, rc=None, env={'PYTHONOPTIMIZE': value}, direct=True)
    for name, (argv, more) in commands.items():
        add(f'optimize-2-{name}-any', argv, rc=1, env={'PYTHONOPTIMIZE': '2'}, direct=True, has='AttributeError', **more)
    add('optimize-2-secret', secret, rc=1, env={'PYTHONOPTIMIZE': '2'}, direct=True, has='AttributeError')
    add('optimize-1-secret', secret, env={'PYTHONOPTIMIZE': '1'}, world=env_world, has='"count": 1')
    for name, value, code in (('word', 'x', 1), ('minus', '-1', 1), ('over', '4294967296', 1), ('max', '4294967295', 0), ('random', 'random', 0), ('zero', '0', 0), ('space', ' 5', None)):
        add(f'hashseed-{name}', STATUS, rc=code, env={'PYTHONHASHSEED': value}, direct=True)
    for name, value, code in (('1', '1', 1), ('639', '639', 1), ('word', 'x', 1), ('0', '0', 0), ('640', '640', 0), ('minus', '-1', 1), ('empty', '', None)):
        add(f'intmax-{name}', STATUS, rc=code, env={'PYTHONINTMAXSTRDIGITS': value}, direct=True)
    add('hashseed-secret', secret, rc=1, env={'PYTHONHASHSEED': 'x'}, direct=True)
    locales = {'unset': {'LC_ALL': None}, 'lang-c-warn': {'LC_ALL': None, 'LANG': 'C', 'PYTHONCOERCECLOCALE': 'warn'}, 'lang-posix': {'LC_ALL': None, 'LANG': 'POSIX'},
               'lc-all-c-warn': {'PYTHONCOERCECLOCALE': 'warn'}, 'utf8-warn': {'LC_ALL': None, 'LANG': 'C.UTF-8', 'PYTHONCOERCECLOCALE': 'warn'}, 'off': {'LC_ALL': None, 'LANG': 'C', 'PYTHONCOERCECLOCALE': '0'},
               'lc-ctype-c': {'LC_ALL': None, 'LC_CTYPE': 'C'}}
    for name, env in locales.items():
        add(f'locale-{name}-status', STATUS, env=env, direct=True)
        # git・grep と 2 つの子の環境の `LC_CTYPE` を、記録で比べる。
        add(f'locale-{name}-secret', secret, env=env, world=env_world, has='"count": 1')
    # 標準入出力の故障と閉じた fd。
    for name, (argv, more) in commands.items():
        code = codes.get(name, 0)
        for buffering, env in (('buffered', None), ('unbuffered', {'PYTHONUNBUFFERED': '1'})):
            for target in ('full', 'broken'):
                needs = ('devfull',) if target == 'full' else ()
                add(f'stdout-{target}-{buffering}-{name}', argv, rc=None, env=env, direct=True, launch={'redirect': {'1': target}}, needs=needs, **more)
                add(f'stderr-{target}-{buffering}-{name}', argv, rc=None, env=env, direct=True, launch={'redirect': {'2': target}}, needs=needs, **more)
        for fds in ('0', '1', '2', '012'):
            add(f'closed-{fds}-{name}', argv, rc=code, direct=True, launch={'redirect': {fd: 'closed' for fd in fds}}, **more)
    add('closed-0-secret', secret, world=env_world, launch={'redirect': {'0': 'closed'}}, has='"count": 1')
    add('closed-012-secret', secret, world=env_world, launch={'redirect': {'0': 'closed', '1': 'closed', '2': 'closed'}})
    add('stdin-directory', STATUS, rc=None, direct=True, launch={'redirect': {'0': 'directory'}})
    # 信号。
    for number in ('SIGINT', 'SIGTERM'):
        for name, argv, rules in (('long', long_args, (('git', '*', 'hang'),)), ('profiles', secret, (('git', 'arg=--show-object-format', 'hang'),)), ('ere', secret, (('grep', 'inner', 'hang'),)),
                                  ('grep', secret, (('grep', 'main', 'hang'),))):
            add(f'{number.lower()}-{name}', argv, rc=-2 if number == 'SIGINT' else -15, world=env_world, rules=rules, signal=number, direct=True)
    add('sigint-ignored-status', STATUS, launch={'ignore': ['SIGINT']}, direct=True)
    add('sigpipe-ignored-long', long_args, place=approved_store, launch={'ignore': ['SIGPIPE']}, has='approved')
    # 差し込みの名前が、孫の git の環境に漏れない。
    add('child-hooks', secret, world=env_world, hooks={'child_hooks': True}, has='"count": 1')
    # `SIGCHLD` を無視した起動。旧版は子の終了値を受け取れず、0 とみなす。
    ignore = {'ignore': ['SIGCHLD']}
    add('sigchld-secret', secret, world=env_world, launch=ignore, has='"count": 1')
    add('sigchld-long', long_args, place=approved_store, launch=ignore, has='approved')
    add('sigchld-record', lambda w: record_args(w, approve=True), launch=ignore, hooks={'now': NOW})
    why = 'SIGCHLD を無視した起動で、'
    add('sigchld-no-match', secret, rc=20, launch=ignore,
        admit={'why': why + '機密の当たりが 0 件', 'old': {'rc': 20, 'stdout': b''}, 'new': {'rc': 0, 'stdout': secret_line([], DEFAULT_GLOBS), 'stderr': b''}, 'secret_ok': True})
    add('sigchld-ls-files-fails', secret, world=env_world, launch=ignore, rules=(('git', 'arg=ls-files', 'exit', '128'),),
        admit={'why': why + '子が失敗', 'old': {'rc': 0, 'stdout': secret_line([], DEFAULT_GLOBS)}, 'new': {'rc': 20, 'stdout': b'', 'stderr_has': '終了コード 128'}})
    add('sigchld-grep-fails', secret, rc=20, world=env_world, launch=ignore, rules=(('grep', 'main', 'exit', '2'),),
        admit={'why': why + '子が失敗', 'old': {'rc': 20, 'stdout': b''}, 'new': {'rc': 20, 'stdout': b'', 'stderr_has': '終了コード 2'}})
    add('sigchld-git-fails', long_args, rc=20, launch=ignore, rules=(('git', '*', 'exit', '128'),),
        admit={'why': why + '子が失敗', 'old': {'rc': 20, 'stdout': b''}, 'new': {'rc': 20, 'stdout': b'', 'stderr_has': '終了コード 128'}})
    add('sigchld-profiles-fails', secret, rc=20, world=lambda w: (env_world(w), w.profile('a: [\n')), launch=ignore,
        admit={'why': why + '子が失敗', 'old': {'rc': 20, 'stdout': b''}, 'new': {'rc': 20, 'stdout': b'', 'stderr_has': '終了コード 20'}})
    add('sigchld-git-hangs', long_args, rc=20, launch=ignore, rules=(('git', '*', 'hang'),), env={TIMEOUT_ENV: '1'}, has='打ち切った')


# ---------------------------------------------------------------- tools

FAKE_GREPS = {
    # -z を知らない: 一覧の全体を 1 行とみなし、当たらない。
    'no-match': '#!/bin/sh\ncase "$1" in -Eiz) cat >/dev/null; exit 1;; esac\nexec {grep} "$@"\n',
    # -z を知らない: 1 行とみなした全体が当たり、改行を足して返す。
    'whole': '#!/bin/sh\ncase "$1" in -Eiz) cat; echo; exit 0;; esac\nexec {grep} "$@"\n',
}


def tools_cases(book_):
    expected = {'rc': 0, 'stdout': secret_line(DECLARED, DECLARED_GLOBS), 'stderr': b''}

    def secret(w):
        return ['secret-set', '--cwd', w.repo]

    def add(name, why, old, new, rc, world=declared_world, **options):
        book_.add('tools', name, secret, world=world, rc=rc, admit={'why': why, 'old': old, 'new': new, 'secret_ok': new['rc'] == 0}, **options)

    def no_yaml(w):
        declared_world(w)
        (w.root / 'py').mkdir()
        (w.root / 'py/yaml.py').write_text('raise ImportError("r4k")\n')
    failed = {'rc': 20, 'stdout': b''}
    add('no-yaml', 'PyYAML が無い', dict(failed, stderr_has='secret-profiles.py の終了コード 20'), expected, 20, no_yaml, env=lambda w: {'PYTHONPATH': str(w.root / 'py')})
    add('no-bash', 'bash が無い', dict(failed, stderr_has='diff-snapshot.sh を起動できない(FileNotFoundError)'), expected, 20, path_only=('bash',),
        env=lambda w: {'PATH': str(w.shim / 'bin')})
    old_bash = ('bash', '*', 'exit', '2')
    add('old-bash', 'bash 3.2', dict(failed, stderr_has='diff-snapshot.sh の終了コード 2'), expected, 20, rules=(old_bash,))

    def fake(kind):
        def rules(w):
            path = w.root / f'grep-{kind}'
            path.write_text(FAKE_GREPS[kind].format(grep=w.note['grep']))
            path.chmod(0o755)
            return (('grep', 'main', 'exec', str(path)), ('grep', 'probe', 'exec', str(path)))
        return rules
    why = '-z を NUL 区切りと読まない grep'
    refused = {'rc': 20, 'stdout': b'', 'stderr_has': 'grep'}
    add('grep-no-match', why, {'rc': 0, 'stdout': secret_line([], DECLARED_GLOBS)}, refused, 0, rules=fake('no-match'))
    # bash 4.0 以上では、旧版も改行で終わる出力を断るので、文まで同じになる(認めた差ではない)。
    book_.add('tools', 'grep-whole', secret, world=declared_world, rules=fake('whole'), rc=20, has='grep の終了コード 0')
    add('grep-no-match-old-bash', why, dict(failed, stderr_has='diff-snapshot.sh の終了コード 2'), refused, 20, rules=lambda w: (old_bash, *fake('no-match')(w)))
    add('grep-whole-old-bash', why, dict(failed, stderr_has='diff-snapshot.sh の終了コード 2'), refused, 20, rules=lambda w: (old_bash, *fake('whole')(w)))


# ---------------------------------------------------------------- random

RANDOM_COUNT = 300
RANDOM_SEED = 588


def random_cases(book_):
    for index in range(RANDOM_COUNT):
        rng = random.Random(RANDOM_SEED * 1000 + index)
        kind = rng.choice(('short', 'long', 'long', 'long', 'record', 'approve', 'approve'))
        seed = rng.random()

        def place(w, seed=seed):
            draw = random.Random(seed)
            key = w.key()[0]

            def item():
                changes = {}
                for name, values in (('repo_id', ('1', '007')), ('runner', ('other-runner',)), ('launch', (OTHER, 'x')), ('secret', ('f' * 64,)), ('config', (ZERO,))):
                    if draw.random() < 0.18:
                        changes[name] = draw.choice(values)
                value = w.match(when=draw.choice((0, 5, NOW - 1, NOW, NOW + 5, draw.randrange(10 ** 9))), **changes)
                if draw.random() < 0.03:
                    value[draw.choice(list(value))] = draw.choice((None, '', 'x', 1, 'A' * 64))
                if draw.random() < 0.1:
                    pairs = list(value.items())
                    draw.shuffle(pairs)
                    value = dict(pairs)
                return value
            keys = [key, key + 'x', '/あ', '/nowhere/.git', '/"\\\n\x7f', *(f'/k{number}' for number in range(draw.choice((0, 0, 3, 62))))]
            draw.shuffle(keys)
            repos = {name: [item() for _ in range(draw.choice((1, 1, 2, 3, 7, 8)))] for name in keys if name == key and draw.random() < 0.9 or name != key and draw.random() < 0.9}
            data = book(draw.choice(('codex',) * 8 + ('internal', 'other-runner')), repos)
            if draw.random() < 0.06:
                data[draw.choice(('schema', 'choice', 'repos', 'more'))] = draw.choice((None, 2, 'X', []))
            if draw.random() < 0.08:
                return
            text = json.dumps(data, ensure_ascii=draw.random() < 0.5, indent=draw.choice((None, 2, 1)))
            w.write(raw=text.encode(), mode=draw.choice((0o600,) * 15 + (0o640,)))
        launch, secret = rng.choice((LAUNCH, LAUNCH, LAUNCH, OTHER)), rng.choice((EMPTY, EMPTY, EMPTY, 'f' * 64, 'unknown'))
        choice, wrong = rng.choice(('internal', 'codex', 'other-runner')), rng.random()

        def argv(w, kind=kind, launch=launch, secret=secret, choice=choice, wrong=wrong):
            if kind == 'short':
                return STATUS if wrong < 0.7 else ['status']
            if kind == 'long':
                return long_args(w, launch=launch, secret=secret)
            expect = 'absent' if wrong < 0.05 else ZERO if wrong < 0.1 else None
            if kind == 'record':
                return record_args(w, choice, expect)
            return record_args(w, 'codex', expect, True, launch=launch, secret=EMPTY if secret == 'unknown' else secret, tuple_sha=ZERO if 0.1 <= wrong < 0.15 else None)
        book_.add('random', f'{index:03}', argv, world=repo_world, place=place, hooks={'now': NOW}, rc=None)


def all_cases():
    book_ = Book()
    for build in (args_cases, short_cases, long_cases, store_cases, place_cases, repo_cases, config_cases, record_cases, crash_cases, race_cases, secret_cases, part_cases, runtime_cases,
                  tools_cases, random_cases):
        build(book_)
    names = [case.name for case in book_]
    if len(set(names)) != len(names):
        raise RuntimeError(f'件の名前が重なる: {sorted(name for name in names if names.count(name) > 1)[:5]}')
    return list(book_)
