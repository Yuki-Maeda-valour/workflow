#!/usr/bin/env python3
"""D3(#626)の比較: 共通の入口 `launch.sh` を経た `implement-guard`・`diff-snapshot` を、旧版の直接の起動と比べる。

- 製品の実行ファイルは、環境変数 `DEV_WORKFLOW_TEST_NATIVE_BINARY` で渡す(未設定・空・相対・不在・実行不能は失敗)。
  プラグインを一時フォルダへ写し、この機械の実行ファイルの所に製品を置き、`SHA256SUMS` を作り直してから流す。
- 旧版の側は `bash <写し>/skills/do-task/scripts/<名>.sh`、入口の側は `bash <写し>/bin/dev-workflow/launch.sh <名>`。
  どちらも同じ配置(リポジトリ・HOME・置き場)で続けて流し、1 回ごとに前の結果を消して、作り直す。
- 比べる物: 終了値・標準出力・標準エラー・作った物(名前・種類・mode・中身)・子の `git` が受けた引数・
  環境変数(値まで)・作業場所・`SIGPIPE` の扱い。E1 では、子から見た親のプロセス番号が、起動した番号と同じかも比べる。
- 伏せる物は、`mktemp` が毎回変える名前の部分・`implement-guard` の名前つきパイプの番号・`diff-snapshot` の
  `生成日時` の行(形を確かめてから伏せる)・子の環境の `_` だけ。
- `rust` で認めた差は 6 つだけ: 閉じた標準出力・標準エラーで入口が止まる(E3 が形を固定する)・消えた作業場所での
  シェルの表示の行・bash の文の頭の `$0` のフォルダ・基準でない版の bash での子の `SHLVL`・
  Mac の旧版の Python の子にだけ付く `__CF_USER_TEXT_ENCODING`・Mac の旧版が `SIGPIPE` で終わるときに残す作りかけの物(E4 が場所を固定する)。
- 群と OS ごとに件数を固定し、1 件でも違えば失敗。0 件・時間切れ・未起動を合格にしない。
"""
import argparse
import contextlib
import dataclasses
import datetime
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import tty

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(Path(__file__).resolve().parent), str(ROOT / 'scripts')]

import implement_guard_take_observer as OBS  # noqa: E402
import support_git  # noqa: E402

PRODUCT_VARIABLE = 'DEV_WORKFLOW_TEST_NATIVE_BINARY'
ENGINE = 'DEV_WORKFLOW_ENGINE'
TIMEOUT = 120
BASELINE_BASH = '5.2.21'
ARTIFACTS = ('linux-x86_64/dev-workflow', 'linux-arm64/dev-workflow', 'macos-universal/dev-workflow')
STDIO = {1: 'ERROR [stdio] 標準出力が閉じています。開いた状態で起動してください。\n'.encode(),
         2: b''}
ENGINE_LINE = f'ERROR [engine] {ENGINE} は未設定・legacy・rust のいずれかにしてください。\n'.encode()
LOCATION_LINE = 'ERROR [location] 入口の物理的な位置を読み取れません。'.encode()
# 入口が使っていた変数の名前(今は `dwl_` を付ける)。利用者が export した同じ名前の値を、入口が書き換えないこと。
CF_ENCODING = b'__CF_USER_TEXT_ENCODING='
ENTRY_NAMES = ('engine', 'parent', 'bundle', 'root', 'legacy', 'os', 'cpu', 'relative', 'version', 'checksums', 'directory',
               'binary', 'size', 'expected', 'hash_tool', 'hash_status', 'actual')
ENTRY_FUNCTIONS = ('fail', 'hash_input')
TASK = '# t\n\n- [ ] one\n- [ ] two\n\n本文\n'.encode()
GLOBS = ('--exclude-glob', '.env', '--exclude-glob', 'private/*')

class Mismatch(AssertionError):
    pass


def product_path(environ=None):
    value = (os.environ if environ is None else environ).get(PRODUCT_VARIABLE, '')
    if not value or not Path(value).is_absolute():
        raise ValueError(f'{PRODUCT_VARIABLE} に製品の実行ファイルの絶対パスが必要です')
    path = Path(value)
    if not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError(f'{PRODUCT_VARIABLE} の製品は実行可能な通常ファイルである必要があります')
    return path


def artifact(system=None, machine=None):
    """この機械で入口が選ぶ実行ファイルの相対パス。"""
    system, machine = system or platform.system(), machine or platform.machine()
    found = {('Linux', 'x86_64'): 0, ('Linux', 'aarch64'): 1, ('Linux', 'arm64'): 1,
             ('Darwin', 'x86_64'): 2, ('Darwin', 'arm64'): 2}.get((system, machine))
    if found is None:
        raise ValueError(f'この OS と CPU では流せない: {system}/{machine}')
    return ARTIFACTS[found]


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def install(plugin, target, product):
    """プラグインを写し、製品を置き、SHA256SUMS を作り直す。"""
    shutil.copytree(plugin, target, symlinks=True, ignore=shutil.ignore_patterns('__pycache__'))
    bundle = target / 'bin/dev-workflow'
    place = bundle / artifact()
    place.unlink(missing_ok=True)
    shutil.copyfile(product, place)
    place.chmod(0o755)
    (bundle / 'SHA256SUMS').write_text(''.join(f'{sha256(bundle / name)}  {name}\n' for name in ARTIFACTS))


def remove(path):
    """自分が作ったフォルダを、読めない物があっても消す。"""
    if not os.path.lexists(path):
        return
    for current, folders, _ in os.walk(path):
        for name in [current, *(os.path.join(current, f) for f in folders)]:
            if not os.path.islink(name):
                os.chmod(name, 0o700)
    shutil.rmtree(path)


@dataclasses.dataclass
class Run:
    code: int
    out: bytes
    err: bytes
    pid: int
    children: list = dataclasses.field(default_factory=list)
    made: dict = dataclasses.field(default_factory=dict)
    state: bytes = b''


def launch(argv, *, env, cwd, close=(), ignore_pipe=False, reader_closed=False, remove_cwd=False, streams='', timeout=TIMEOUT):
    """別のセッションで起動する。`close` は閉じる fd、`ignore_pipe` は `SIGPIPE` を無視にして受け継がせる、
    `reader_closed` は標準出力の読み手を閉じておく、`remove_cwd` は起動の直前に作業場所を消す。
    `streams` は出力先の形(`file`・`append` は先に字のあるファイル、`null` は `/dev/null`、`same` は `2>&1`、
    `socket` は出力先ごとのソケット、`tty` は 1 つの端末)。"""
    if streams in ('file', 'append'):
        with tempfile.TemporaryDirectory() as folder:
            paths = [Path(folder) / name for name in ('out', 'err')]
            for path in paths:
                path.write_bytes(b'kept\n')
            with open(paths[0], 'ab' if streams == 'append' else 'r+b') as first, open(paths[1], 'ab' if streams == 'append' else 'r+b') as second:
                first.seek(0, os.SEEK_END)
                second.seek(0, os.SEEK_END)
                run = subprocess.run(argv, executable=shutil.which(argv[0]), env=env, cwd=cwd, stdin=subprocess.DEVNULL, stdout=first,
                                     stderr=second, start_new_session=True, timeout=timeout)
            # 親の番号は使わない(この形では、子の親を比べない)
            return Run(run.returncode, paths[0].read_bytes(), paths[1].read_bytes(), 0)
    if streams in ('socket', 'tty'):
        if streams == 'socket':
            pairs = [tuple(end.detach() for end in socket.socketpair()) for _ in range(2)]
        else:
            pairs = [os.openpty()]
            tty.setraw(pairs[0][1])
        try:
            run = subprocess.run(argv, executable=shutil.which(argv[0]), env=env, cwd=cwd, stdin=subprocess.DEVNULL, stdout=pairs[0][1],
                                 stderr=pairs[-1][1], start_new_session=True, timeout=timeout)
            texts = []
            for reader, _ in pairs:       # どの場面の出力も、溜め(数 KB)に収まる
                os.set_blocking(reader, False)
                text = b''
                with contextlib.suppress(BlockingIOError):
                    while chunk := os.read(reader, 65536):
                        text += chunk
                texts.append(text)
            return Run(run.returncode, texts[0], texts[1] if len(texts) > 1 else b'', 0)
        finally:
            for pair in pairs:
                for fd in pair:
                    os.close(fd)
    def child():
        signal.signal(signal.SIGPIPE, signal.SIG_IGN if ignore_pipe else signal.SIG_DFL)
        if remove_cwd:
            os.rmdir(cwd)
        for fd in close:
            os.close(fd)
    out, err = {'null': (subprocess.DEVNULL, subprocess.DEVNULL), 'same': (subprocess.PIPE, subprocess.STDOUT)}.get(
        streams, (subprocess.PIPE, subprocess.PIPE))
    handle = None
    if reader_closed:
        read_end, handle = os.pipe()
        os.close(read_end)
        out = handle
    try:
        process = subprocess.Popen(argv, executable=shutil.which(argv[0]), env=env, cwd=cwd, stdin=subprocess.DEVNULL, stdout=out,
                                   stderr=err, start_new_session=True, restore_signals=False, preexec_fn=child)
    finally:
        if handle is not None:
            os.close(handle)
    with process:
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except BaseException as error:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
            if isinstance(error, subprocess.TimeoutExpired):
                raise Mismatch(f'時間切れ: {argv}') from error
            raise
    return Run(process.returncode, stdout or b'', stderr or b'', process.pid)


STATE_LINE = re.compile(rb'^STATE_DIR=(.*)$', re.M)
SIX = re.compile(rb'(dev-workflow/(?:guard|owner)-)[A-Za-z0-9]{6}(?![A-Za-z0-9])')
STREAM = re.compile(rb'(config-stream-\d+-)\d+')
WORK = re.compile(rb'(/\.work-)[A-Za-z0-9]{6}(?![A-Za-z0-9])|(/tmp\.)[A-Za-z0-9]{6,12}(?![A-Za-z0-9])'
                  rb'|(/\.diff-snapshot\.)[A-Za-z0-9]{6}(?![A-Za-z0-9])')
GENERATED = re.compile(rb'(?m)^(- (?:\*\*)?\xe7\x94\x9f\xe6\x88\x90\xe6\x97\xa5\xe6\x99\x82(?:\*\*)?: )(.*)$')
STAMP = re.compile(r'\d{4}-\d\d-\d\d \d\d:\d\d(?::\d\d)?(?: ?[+-]\d\d:?\d\d)?')


# bash 自身の文の頭の `$0`。Rust はスクリプトの名前だけを出す(S3D・S3I で決めた形)。
SELF = re.compile(rb'(?m)^/[^\n:]*/((?:diff-snapshot|implement-guard)\.sh: )')


def mask(value, state=b''):
    if state:
        value = value.replace(b'guard-' + state, b'guard-<six>').replace(b'owner-' + state, b'owner-<six>')
    value = WORK.sub(lambda match: (match.group(1) or match.group(2) or match.group(3)) + b'<random>', value)
    return STREAM.sub(rb'\1<pid>', SIX.sub(rb'\1<six>', value))


def generated(value):
    """`diff-snapshot` の `生成日時` の行を、形と今の時刻との近さを確かめてから伏せる。"""
    def check(match):
        text = match.group(2).decode()
        if not STAMP.fullmatch(text):
            raise Mismatch(f'生成日時の形が違う: {text!r}')
        clock = datetime.datetime.strptime(text[:16], '%Y-%m-%d %H:%M')
        now = datetime.datetime.now()
        if abs((now - clock).total_seconds()) > 26 * 3600:
            raise Mismatch(f'生成日時が今の時刻から離れている: {text!r}')
        return match.group(1) + b'<time>'
    return GENERATED.sub(check, value)


def device_inode(path):
    info = os.lstat(path)
    return info.st_dev, info.st_ino


def tree(base, state, numbers=None):
    """配置の下の全部の物。`numbers` は、記録が消えた後に残った印と照らす (device, inode)。"""
    rows = {}
    base = os.fsencode(str(base))
    for current, folders, files in os.walk(base):
        for name in folders + files:
            full = os.path.join(current, name)
            info = os.lstat(full)
            if stat.S_ISLNK(info.st_mode):
                body = os.readlink(full)
            elif stat.S_ISREG(info.st_mode):
                with open(full, 'rb') as handle:
                    body = handle.read()
                body = generated(mask(body, state))
                if state and name == b'owner-' + state:
                    guard = os.path.join(os.path.dirname(full), b'guard-' + state)
                    pair = device_inode(guard) if os.path.isdir(guard) else numbers
                    if pair is None:
                        raise Mismatch('記録が無いのに、所属の印だけが残った')
                    for key, number in zip((b'guard_dev', b'guard_ino'), pair):
                        line = b'%s\t%d\n' % (key, number)
                        if body.count(line) != 1:
                            raise Mismatch(f'所属の印の {key!r} が記録の番号と違う')
                        body = body.replace(line, key + b'\t<guard>\n')
            else:
                body = b''
            rows[mask(os.path.relpath(full, base), state)] = (stat.S_IFMT(info.st_mode), stat.S_IMODE(info.st_mode), body)
    return rows


@dataclasses.dataclass
class Scene:
    name: str
    command: str
    args: object                       # World -> list
    code: int                          # 旧版の終了値(場面が意図した道を通ったことの固定)
    env: object = None                 # World -> dict
    cwd: object = None                 # World -> path
    before: object = None              # World -> None(1 回の起動の前に流す)
    linked: bool = False               # 入口を、リンクを通したパスで起動する
    entry_only: bool = False           # E2 では流さない(理由は note)
    children: int = 0                  # 旧版が起動する git の回数の下限(観測が効いていることの確かめ)
    options: dict = dataclasses.field(default_factory=dict)
    note: str = ''
    text: bytes = b''                  # 旧版の標準出力に入る字(止まった理由の固定)


class World:
    """1 つの配置。`reset` で、置き場・一時フォルダ・出力を空に戻し、作業ツリーの変更を作り直す。"""

    def __init__(self, base, observer, d3):
        self.d3 = d3
        self.base = Path(base)
        self.repo, self.home, self.xdg, self.tmp, self.out = (
            self.base / name for name in ('repo', 'home', 'xdg', 'tmp', 'out'))
        self.gone = self.base / 'gone'
        self.repo.mkdir(parents=True)
        self.home.mkdir()
        self.observer = observer
        self.state = ''
        self.digests = ()
        self.numbers = None
        self.setup()

    def git(self, *args):
        env = {'PATH': os.environ['PATH'], 'HOME': str(self.home), 'GIT_CONFIG_NOSYSTEM': '1', 'LANG': 'C'}
        for who in ('AUTHOR', 'COMMITTER'):
            env.update({f'GIT_{who}_NAME': 't', f'GIT_{who}_EMAIL': 't@example.invalid', f'GIT_{who}_DATE': '1700000000 +0000'})
        return support_git.git(*args, cwd=self.repo, env=env).stdout

    def setup(self):
        self.git('init', '-q', '-b', 'main')
        (self.repo / 'a.txt').write_bytes(b'one\n')
        (self.repo / 'sub').mkdir()
        (self.repo / 'sub/b.txt').write_bytes(b'b\n')
        self.git('add', '-A')
        self.git('commit', '-q', '-m', 'one')
        (self.repo / 'a.txt').write_bytes(b'one\ntwo\n')
        (self.repo / 'new file.txt').write_bytes(b'new\n')
        (self.repo / 'private').mkdir()
        (self.repo / 'private/key').write_bytes(b'SECRET-BODY\n')
        (self.repo / 'task').mkdir()
        (self.repo / 'task/t.md').write_bytes(TASK)

    def reset(self):
        for path in (self.xdg, self.tmp, self.out):
            remove(path)
            path.mkdir(mode=0o700)
        for path in self.home.iterdir():      # HOME 自身の番号は記録に入るので、作り直さない
            remove(path)
        if not self.gone.exists():
            self.gone.mkdir()
        if (self.repo / 'a.txt').read_bytes() != b'one\ntwo\n':
            (self.repo / 'a.txt').write_bytes(b'one\ntwo\n')
        if (self.repo / 'task/t.md').read_bytes() != TASK:
            (self.repo / 'task/t.md').write_bytes(TASK)
        with contextlib.suppress(FileNotFoundError):
            (self.repo / '.git/info/attributes').unlink()
        self.state, self.digests, self.numbers = '', (), None

    def env(self, extra=None):
        path = [str(self.observer.bin), str(Path(sys.executable).parent), os.environ['PATH']]
        env = {'HOME': str(self.home), 'XDG_STATE_HOME': str(self.xdg), 'TMPDIR': str(self.tmp), 'PATH': os.pathsep.join(path),
               'LANG': 'C.UTF-8', 'GIT_CONFIG_NOSYSTEM': '1'}
        env.update(extra or {})
        return {key: value for key, value in env.items() if value is not None}

    def take(self):
        """この回で使う記録を、旧版で作る(どの側にも同じ物を渡す)。"""
        run = launch(self.d3.old('implement-guard', ['take', '--cwd', str(self.repo), '--task-md', 'task/t.md']),
                     env=self.env(), cwd=str(self.repo))
        fields = dict(line.split('=', 1) for line in run.out.decode().splitlines())
        if run.code or not os.path.isdir(fields.get('STATE_DIR', '')):
            raise Mismatch(f'準備の take が失敗した: {run.code} {run.err!r}')
        self.state = fields['STATE_DIR']
        self.numbers = device_inode(self.state)
        self.digests = (fields['MANIFEST_SHA256'], fields['SNAPSHOT_SHA256'])

    def held(self, name, *rest, cwd=True, digests=None):
        manifest, snapshot = digests or self.digests
        base = [name, *(('--cwd', str(self.repo)) if cwd else ()), '--state', self.state]
        return base + ([] if name == 'cleanup' else ['--manifest-sha256', manifest, '--snapshot-sha256', snapshot]) + list(rest)


class D3:
    def __init__(self, folder, product, plugin):
        self.folder = Path(folder)
        self.plugin = self.folder / 'copy/dev-workflow'
        install(plugin, self.plugin, product)
        self.launcher = self.plugin / 'bin/dev-workflow/launch.sh'
        self.launcher_bytes = self.launcher.read_bytes()
        self.link = self.folder / 'linked'
        self.link.symlink_to(self.plugin / 'bin')
        self.observer = OBS.Observer(self.folder / 'observer', tools=('git',))
        self.world = World(self.folder / 'world', self.observer, self)
        self.groups = {}
        self.problems = []
        self.shard, self.unit = (0, 1), 0
        self.bash = subprocess.run(['bash', '-c', 'printf %s "${BASH_VERSINFO[*]:0:3}"'], capture_output=True, check=True,
                                   text=True).stdout.replace(' ', '.')

    def add(self, group):
        self.groups[group] = self.groups.get(group, 0) + 1

    @contextlib.contextmanager
    def gather(self):
        """違いが出ても残りの場面を流し、全部を集めてから群を不合格にする(`settle`)。"""
        try:
            yield
        except Mismatch as error:
            self.problems.append(str(error))

    def settle(self):
        if self.problems:
            raise Mismatch(f'違いのある場面 {len(self.problems)} 件\n' + '\n'.join(self.problems))

    def mine(self):
        """分けて流すとき(`--shard`)、この場面を自分が流すか。場面の並びの順に割り当てる。"""
        self.unit += 1
        return (self.unit - 1) % self.shard[1] == self.shard[0]

    def old(self, command, args):
        return ['bash', str(self.plugin / f'skills/do-task/scripts/{command}.sh'), *args]

    def entry(self, command, args, linked=False, shell='bash'):
        base = self.link if linked else self.plugin / 'bin'
        return [shell, str(base / 'dev-workflow/launch.sh'), command, *args]

    def run(self, scene, side, shell='bash', **more):
        """1 つの側を流し、比べる形にする。`side` は old(変数なしの旧版)・unset・legacy・rust、変数の値そのもの(`=` で始める)、
        変数を渡した旧版(`old=` で始める。旧版は変数を読まず、子へそのまま渡す)。"""
        w = self.world
        w.reset()
        if scene.before:
            scene.before(w)
        env = w.env(scene.env(w) if scene.env else None)
        engine = {'old': None, 'unset': None}.get(side, side.rpartition('=')[2])
        direct = side.startswith('old')
        if engine is not None:
            env[ENGINE] = engine
        args = scene.args(w)
        argv = self.old(scene.command, args) if direct else self.entry(scene.command, args, scene.linked, shell)
        self.observer.reset()
        options = {**scene.options, **more}
        run = launch(argv, env=env, cwd=str(scene.cwd(w) if scene.cwd else w.repo), **options)
        if self.launcher.read_bytes() != self.launcher_bytes:
            raise Mismatch(f'{scene.name} {side}: 入口のファイルが書き換わった')
        found = STATE_LINE.search(run.out)
        state = os.path.basename(w.state or os.fsdecode(found.group(1)).strip('"') if found else w.state) or self.made_state()
        run.state = os.fsencode(state[len('guard-'):])
        run.children = [self.child(record, run) for record in self.observer.records()]
        run.out, run.err = mask(run.out, run.state), mask(run.err, run.state)
        for digest, label in zip(w.digests, (b'<manifest>', b'<snapshot>')):
            run.out, run.err = (v.replace(digest.encode(), label) for v in (run.out, run.err))
        run.made = tree(w.base, run.state, w.numbers)
        return run

    def made_state(self):
        """標準出力を読めない起動が作った記録の名前。番号(inode)を記録と照らしてから伏せるために、置き場から探す。"""
        found = {path.name for path in self.world.base.rglob('dev-workflow/guard-*') if re.fullmatch('guard-[A-Za-z0-9]{6}', path.name)}
        return found.pop() if len(found) == 1 else ''

    def child(self, record, run):
        env = [mask(entry, run.state) for entry in record['env'] if entry.partition(b'=')[0] != b'_']
        cwd = record.get('cwd')
        return {'引数': [mask(a, run.state) for a in record['argv'][1:]], '環境': sorted(env),
                '作業場所': mask(cwd, run.state) if isinstance(cwd, bytes) else cwd,
                'SIGPIPE の無視': signal.SIGPIPE in record['sigign'], '起動した番号が親': record['ppid'] == run.pid}

    def pair(self, group, where, scene, side, *, err=None, **more):
        """旧版(同じ変数を渡した直接の起動)と入口を続けて流して比べ、1 項目に数える。"""
        old = self.run(scene, 'old' if side == 'unset' else f'old={side}', **more)
        new = self.run(scene, side, **more)
        if side == 'rust':
            old, new = (dataclasses.replace(run, err=SELF.sub(rb'\1', run.err)) for run in (old, new))
        self.same(f'{group} {where} {side}', old, new, parent=side != 'rust',
                  err=err(old, new) if err else None)
        self.add(group)
        return old, new

    def children(self, run, parent, old=False):
        """比べる形の子の並び。パイプの両端の `git` は同時に動くので、起動の順ではなく中身で並べる。
        Rust は bash 5.2.21 の `SHLVL` を再現する(2026-11-12 00:35)。違う版の bash では、旧版と Rust の比べから外す。"""
        rows = []
        for child in run.children:
            row = dict(child)
            if not parent:
                del row['起動した番号が親']
                # Mac では、旧版の Python の子にだけ付く(2026-11-12 02:41 の決定)
                row['環境'] = [entry for entry in row['環境'] if not (old and sys.platform == 'darwin' and entry.startswith(CF_ENCODING))]
                # git に渡す環境を作る git(TMPDIR が作業フォルダ)を、旧版は 1 段深い子の bash から起動する。Rust は同じプロセスの中で
                # 作る(設計の「git に渡す環境」)。その起動だけ、SHLVL を比べない。
                helper = any(re.search(rb'\ATMPDIR=.*/\.work(?:-[^/]+)?\Z', entry, re.DOTALL) for entry in row['環境'])
                if self.bash != BASELINE_BASH or helper:
                    row['環境'] = [entry for entry in row['環境'] if not entry.startswith(b'SHLVL=')]
            rows.append(row)
        return sorted(rows, key=repr)

    def same(self, where, old, new, *, parent=True, err=None):
        """旧版と入口が同じこと。`parent` が偽なら親の番号を比べない(Rust は bash の枝分かれをまねない)。
        `err` を渡すと、入口の標準エラーの期待をそれに替える。"""
        problems = []
        for label, a, b in (('終了値', old.code, new.code), ('標準出力', old.out, new.out),
                            ('標準エラー', old.err if err is None else err, new.err)):
            if a != b:
                problems.append(f'{label}: 旧版 {clip(a)} / 入口 {clip(b)}')
        for name in sorted(set(old.made) | set(new.made)):
            if old.made.get(name) != new.made.get(name):
                problems.append(f'作った物 {name!r}: 旧版 {clip(old.made.get(name))} / 入口 {clip(new.made.get(name))}')
        left, right = self.children(old, parent, old=True), self.children(new, parent)
        if len(left) != len(right):
            problems.append(f'子の数: 旧版 {len(left)} / 入口 {len(right)}')
        for index, (a, b) in enumerate(zip(left, right)):
            for key in a:
                if a[key] == b[key]:
                    continue
                if key == '環境':
                    problems.append(f'子 {index} の環境: 旧版だけ {sorted(set(a[key]) - set(b[key]))} / '
                                    f'入口だけ {sorted(set(b[key]) - set(a[key]))}')
                else:
                    problems.append(f'子 {index} {a["引数"][-2:]} の{key}: 旧版 {clip(a[key])} / 入口 {clip(b[key])}')
        if problems:
            raise Mismatch(f'{where}: ' + '\n  '.join(problems[:12]))


def clip(value, size=700):
    text = repr(value)
    return text if len(text) <= size else text[:size // 2] + ' … ' + text[-size // 2:]


# ---- 場面 ----

def snapshot_args(w, *rest, out='report.md'):
    return ['--cwd', str(w.repo), '--base', 'HEAD', '--out', str(w.out / out), *GLOBS, *rest]


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def held(change=None):
    def build(w):
        w.take()
        if change:
            change(w)
    return build


def edit_task(w):
    write(w.repo / 'task/t.md', TASK.replace(b'- [ ] one', b'- [x] one'))


def edit_body(w):
    write(w.repo / 'task/t.md', TASK + b'more\n')


def edit_file(w):
    write(w.repo / 'a.txt', b'one\nthree\n')


def suspicious(w):
    write(w.repo / '.git/info/attributes', b'*.txt -diff\n')


def scenes():
    guard, snap = 'implement-guard', 'diff-snapshot'
    take = lambda w: ['take', '--cwd', str(w.repo), '--task-md', 'task/t.md']  # noqa: E731
    bad = ('0' * 64, '0' * 64)
    # Mac は fd の別名からコピーできないので、旧版は本文を戻さずに 33 で止まる(R4R の比較と同じ期待。check_r4r.py)。
    restored, reason = (0, b'') if sys.platform == 'linux' else (33, b'REASON=fd-copy-unavailable\n')
    names = lambda w: {name: f'mine-{name}' for name in ENTRY_NAMES}  # noqa: E731
    functions = lambda w: {f'BASH_FUNC_{name}%%': f'() {{  echo mine-{name}\n}}' for name in ENTRY_FUNCTIONS}  # noqa: E731
    dotted = lambda w: {'a.b': 'dotted value', 'A-B': 'x\ny'}  # noqa: E731
    return [
        # implement-guard の 6 つのサブコマンドの成功と停止
        Scene('take', guard, take, 0, children=5),
        Scene('take-taskmd', guard, lambda w: ['take', '--cwd', str(w.repo), '--task-md', 'task/none.md'], 30, children=1),
        Scene('take-not-git', guard, lambda w: ['take', '--cwd', str(w.out), '--task-md', 'x.md'], 30),
        Scene('config-check', guard, lambda w: w.held('config-check'), 0, before=held(), children=1),
        Scene('config-check-digest', guard, lambda w: w.held('config-check', digests=bad), 33, before=held()),
        Scene('compare', guard, lambda w: w.held('compare', '--run-rc', '0'), 0, before=held(), children=5),
        Scene('compare-takeover', guard, lambda w: w.held('compare', '--run-rc', '1'), 31, before=held(edit_file), children=5),
        Scene('compare-fallback', guard, lambda w: w.held('compare', '--run-rc', '1'), 32, before=held(), children=5),
        Scene('taskmd-diff', guard, lambda w: w.held('taskmd-diff'), 0, before=held(edit_task)),
        Scene('taskmd-diff-body', guard, lambda w: w.held('taskmd-diff'), 34, before=held(edit_body)),
        Scene('restore-taskmd', guard, lambda w: w.held('restore-taskmd'), restored, before=held(edit_body), text=reason),
        Scene('restore-taskmd-digest', guard, lambda w: w.held('restore-taskmd', digests=bad), 33, before=held(edit_body)),
        Scene('cleanup', guard, lambda w: w.held('cleanup', cwd=False), 0, before=held()),
        Scene('cleanup-usage', guard, lambda w: ['cleanup', '--state', str(w.repo)], 2, before=held()),
        Scene('guard-help', guard, lambda w: ['-h'], 0),
        Scene('guard-unknown', guard, lambda w: ['no-such-command'], 2),
        Scene('guard-empty', guard, lambda w: [], 2),
        # diff-snapshot の 4 つのモード(差分・パッチつき・事前検査・除外の式)の成功と停止
        Scene('snapshot', snap, snapshot_args, 0, children=5),
        Scene('snapshot-no-base', snap, lambda w: ['--cwd', str(w.repo), '--base', 'none', '--out', str(w.out / 'r.md'), *GLOBS],
              4, children=1),
        Scene('snapshot-patch', snap, lambda w: snapshot_args(w, '--patch-out', str(w.out / 'p.patch')), 0, children=5),
        Scene('snapshot-patch-exists', snap, lambda w: snapshot_args(w, '--patch-out', str(w.repo / 'a.txt')), 2),
        Scene('precheck', snap, lambda w: ['--cwd', str(w.repo), '--precheck'], 0, children=1),
        Scene('precheck-stop', snap, lambda w: ['--cwd', str(w.repo), '--precheck'], 22, before=suspicious, children=1),
        Scene('snapshot-stop', snap, snapshot_args, 22, before=suspicious, children=1),
        Scene('ere', snap, lambda w: ['--print-exclude-ere', *GLOBS], 0),
        Scene('ere-usage', snap, lambda w: ['--print-exclude-ere', '--exclude-glob', '[x]'], 2),
        Scene('snapshot-help', snap, lambda w: ['--help'], 0),
        Scene('snapshot-empty', snap, lambda w: [], 2),
        # 引数・作業場所・環境を変えないこと
        Scene('names-guard', guard, take, 0, env=names, children=5),
        Scene('names-snapshot', snap, snapshot_args, 0, env=names, children=5),
        Scene('functions-guard', guard, take, 0, env=functions, children=5),
        Scene('functions-snapshot', snap, snapshot_args, 0, env=functions, children=5),
        Scene('dotted-guard', guard, take, 0, env=dotted, children=5),
        Scene('dotted-snapshot', snap, snapshot_args, 0, env=dotted, children=5),
        Scene('relative-state', guard, take, 0, env=lambda w: {'XDG_STATE_HOME': 'relative-state'}, cwd=lambda w: w.out, children=5),
        Scene('spaces', snap, lambda w: snapshot_args(w, '--exclude', 'x y\nz', out='sp ace\nline .md'), 0, children=5),
        Scene('spaces-out', snap, lambda w: snapshot_args(w, out='sp ace\nline .md'), 0, children=5),
        Scene('spaces-task', guard, lambda w: ['take', '--cwd', str(w.repo), '--task-md', ' no such\nfile '], 30, children=1),
        Scene('empty-argument', snap, lambda w: ['--print-exclude-ere', '--exclude-glob', ''], 2),
        Scene('glob-argument', snap, lambda w: ['--print-exclude-ere', '--exclude-glob', 'private/*'], 0),
        Scene('relative-out', snap, lambda w: ['--cwd', '.', '--base', 'HEAD', '--out', '../out/r.md', *GLOBS], 0, children=5),
        Scene('cdpath-guard', guard, lambda w: ['take', '--cwd', 'sub', '--task-md', '../task/t.md'], 0,
              env=lambda w: {'CDPATH': str(w.base)}, children=5),
        Scene('cdpath-snapshot', snap, lambda w: ['--cwd', 'sub', '--base', 'HEAD', '--out', str(w.out / 'r.md'), *GLOBS], 0,
              env=lambda w: {'CDPATH': str(w.base)}, children=5),
        # 入口をリンクのパスで起動しても、旧版の `$0` が物理パスになること(bash 自身の文に出る)
        Scene('linked', snap, lambda w: ['--print-exclude-ere', *GLOBS], 20, linked=True, entry_only=True,
              options={'close': (1,)}, note='標準出力を閉じた形の rust は E3 で確かめる'),
        Scene('linked-take', guard, take, 0, linked=True, children=5),
    ]


def e1(d):
    """未設定と `legacy` は、旧版の直接の起動と全部同じ。"""
    own = 0
    for scene in scenes():
        if not d.mine():
            continue
        for side in ('unset', 'legacy'):
            with d.gather():
                old, _ = d.pair('e1', scene.name, scene, side)
                fixed(scene, old)
                own += sum(child['起動した番号が親'] for child in old.children)
    d.settle()
    if not own:
        raise Mismatch('e1: 旧版の本体が直接起動した子が 1 つも無い(プロセス番号の比べが効かない)')


def fixed(scene, old):
    if old.code != scene.code:
        raise Mismatch(f'{scene.name}: 旧版の終了値 {old.code} が、決めた {scene.code} と違う: {clip(old.out)} {clip(old.err)}')
    if scene.text not in old.out:
        raise Mismatch(f'{scene.name}: 旧版の標準出力に {scene.text!r} が無い: {clip(old.out)}')
    if len(old.children) < scene.children:
        raise Mismatch(f'{scene.name}: 旧版の子の起動が {len(old.children)} 回しか観測できない')


def e2(d):
    """`rust` は、旧版の直接の起動と、認めた差のほかは同じ。"""
    for scene in scenes():
        if scene.entry_only:
            continue
        with d.gather():
            old, _ = d.pair('e2', scene.name, scene, 'rust')
            fixed(scene, old)
    for scene in gone_scenes():
        with d.gather():
            old, new = d.pair('e2', scene.name, scene, 'rust', err=lambda old, new: new.err)
            fixed(scene, old)
            if own_lines(old.err) != own_lines(new.err):
                raise Mismatch(f'e2 {scene.name}: 標準エラー: 旧版 {clip(own_lines(old.err))} / rust {clip(own_lines(new.err))}')


GONE = {'take': 0, 'compare': 0, 'config-check': 0, 'taskmd-diff': 0, 'cleanup': 0, 'take-taskmd': 30, 'snapshot': 0,
        'precheck': 0, 'ere': 0, 'snapshot-help': 0}


def gone_scenes():
    """起動の直前に作業場所を消した場面。`PWD` にその場所を入れて渡す形(シェルからの起動)と、`PWD` を渡さない形の 2 通り。"""
    pick = {s.name: s for s in scenes()}
    ways = (('', lambda w: {'PWD': str(w.gone)}), ('・PWD なし', None))
    # `PWD` も無いと、旧版の diff-snapshot.sh は `PWD: unbound variable` で止まる
    stops = {('snapshot', '・PWD なし'): 1, ('precheck', '・PWD なし'): 1}
    return [dataclasses.replace(pick[name], name=f'{name}(消えた作業場所{label})', code=stops.get((name, label), code), children=0,
                                cwd=lambda w: w.gone, env=env, options={'remove_cwd': True}) for name, code in GONE.items() for label, env in ways]


def own_lines(err):
    """作業場所が無いことを知らせるシェルの行を除く。"""
    return [line for line in err.splitlines(keepends=True)
            if b': error retrieving current directory: ' not in line and b'getcwd() failed' not in line]


CLOSED = ((0,), (1,), (2,), (0, 1), (0, 2), (1, 2), (0, 1, 2))


def e3(d):
    """標準入出力を閉じた 7 通り。旧版が 0 以外なら Rust も 0 以外で、未設定と `legacy` は旧版と同じ。"""
    pick = {s.name: s for s in scenes()}
    chosen = [pick[name] for name in ('take', 'compare', 'taskmd-diff', 'cleanup', 'guard-help', 'snapshot', 'precheck', 'ere',
                                      'snapshot-help')]
    chosen.append(Scene('snapshot-h', 'diff-snapshot', lambda w: ['-h'], 0))
    failed = 0
    for scene in chosen:
        for close in CLOSED:
            if not d.mine():
                continue
            where = f'{scene.name} 閉じた {close}'
            for side in ('unset', 'legacy'):
                with d.gather():
                    d.pair('e3', where, scene, side, close=close)
            with d.gather():
                old, new = (d.run(scene, side, close=close) for side in ('old=rust', 'rust'))
                failed += old.code != 0
                stops_like_old(f'e3 {where}', scene, close, old, new, d)
                d.add('e3')
    # 標準入力だけを閉じた形は、入口が止めない。残りの場面も全部、製品の形で旧版と比べる
    names = {scene.name for scene in chosen}
    for scene in scenes():
        if not scene.entry_only and scene.name not in names and d.mine():
            with d.gather():
                old, new = (d.run(scene, side, close=(0,)) for side in ('old=rust', 'rust'))
                stops_like_old(f'e3 {scene.name} 閉じた (0,)', scene, (0,), old, new, d)
                d.add('e3')
    # `sh` で起動しても同じ形で止まる(bash は、閉じた 2 に入口のファイル自身を開くので、見つけ方が違う)
    for name in ('take', 'ere'):
        for close in CLOSED[1:]:
            if not d.mine():
                continue
            with d.gather():
                old, new = d.run(pick[name], 'old=rust', close=close), d.run(pick[name], 'rust', shell='sh', close=close)
                stops_like_old(f'e3 {name} sh 閉じた {close}', pick[name], close, old, new, d)
                d.add('e3')
    # 閉じていない出力先では、止まらない(閉じていることの見つけ方が、ふつうの形に当たらない)
    for name in ('ere', 'ere-usage', 'take'):
        for shell in ('bash', 'sh'):
            for streams in ('file', 'append', 'null', 'same', 'socket', 'tty'):
                if not d.mine():
                    continue
                with d.gather():
                    old, new = d.run(pick[name], 'old=rust', streams=streams), d.run(pick[name], 'rust', shell=shell, streams=streams)
                    if old.code != pick[name].code:
                        raise Mismatch(f'e3 {name} {streams}: 旧版の終了値 {old.code}')
                    d.same(f'e3 {name} {shell} 出力先 {streams}', old, new, parent=False)
                    d.add('e3')
    d.settle()
    if not failed:
        raise Mismatch('e3: 旧版が 0 以外で終わる場面が 1 つも無い')
    if not d.mine():
        return
    # 無効な追跡の先(BASH_XTRACEFD=0)と閉じた標準入力。旧版の bash の警告 1 行だけが違う。
    scene = dataclasses.replace(pick['ere'], env=lambda w: {'BASH_XTRACEFD': '0'})
    old, new = (d.run(scene, side, close=(0,)) for side in ('old=rust', 'rust'))
    lines = old.err.splitlines(keepends=True)
    if old.code or len(lines) != 1 or b'BASH_XTRACEFD' not in lines[0]:
        raise Mismatch(f'e3 BASH_XTRACEFD=0: 旧版の警告が 1 行でない: {old.code} {clip(old.err)}')
    d.same('e3 BASH_XTRACEFD=0', old, new, parent=False, err=new.err)
    if new.err.count(b'\n') > 1 or (new.err and b'BASH_XTRACEFD' not in new.err):
        raise Mismatch(f'e3 BASH_XTRACEFD=0: 入口の標準エラーが違う: {clip(new.err)}')
    d.add('e3')


def stops_like_old(where, scene, close, old, new, d):
    if old.code and not new.code:
        raise Mismatch(f'{where}: 旧版が {old.code} で止まるのに、rust が 0 で終わる')
    if close == (0,):
        d.same(f'{where} rust', old, new, parent=False)
        return
    expected = STDIO[2] if 2 in close else STDIO[1]
    if (new.code, new.out, new.err) != (1, b'', expected):
        raise Mismatch(f'{where} rust: 入口が決めた形で止まらない: {new.code} {clip(new.out)} {clip(new.err)}')
    if new.children:
        raise Mismatch(f'{where} rust: 止まる前に道具を起動した: {len(new.children)}')
    d.world.reset()
    if scene.before:
        scene.before(d.world)
    untouched = tree(d.world.base, os.fsencode(os.path.basename(d.world.state)[len('guard-'):]))
    if new.made != untouched:
        raise Mismatch(f'{where} rust: 止まったのに、物を作ったか消した: '
                       f'{sorted(set(new.made.items()) ^ set(untouched.items()))[:4]}')


# Mac の bash は、SIGPIPE で終わるときに後始末をしない。旧版は作りかけの物を残し、Rust は消す(docs/design.md の「新しく認めた差(D3)」)。
# 認めるのは、自分が作った物の次の場所だけ。
LEFT = {'take': re.compile(rb'xdg/dev-workflow/(guard|owner)-<six>(/.*)?', re.S),
        'compare': re.compile(rb'xdg/dev-workflow/guard-<six>/\.work-<random>(/.*)?', re.S)}


def left_by_old(where, scene, d):
    """旧版だけに残った物が、決めた場所の物だけであること。ほかは全部同じ。"""
    old, new = (d.run(scene, side, reader_closed=True) for side in ('old=rust', 'rust'))
    extra = {name for name in old.made if name not in new.made}
    if old.code != -signal.SIGPIPE or not extra or not all(LEFT[scene.name].fullmatch(name) for name in extra):
        raise Mismatch(f'e4 {where} rust: 旧版だけに残った物が想定と違う: {old.code} {sorted(extra)[:4]}')
    d.same(f'e4 {where} rust', dataclasses.replace(old, made={k: v for k, v in old.made.items() if k not in extra}), new, parent=False)
    d.add('e4')
    return old


def e4(d):
    """`SIGPIPE` を既定と無視の 2 通りで受け継いだときの、子の `git` の扱いと、読み手が閉じたときの終わり方。"""
    pick = {s.name: s for s in scenes()}
    ways = {}
    for ignore in (False, True):
        for name in ('take', 'compare', 'snapshot', 'precheck'):
            scene = pick[name]
            for side in ('unset', 'legacy', 'rust'):
                with d.gather():
                    old, _ = d.pair('e4', f'{name} 無視={ignore}', scene, side, ignore_pipe=ignore)
                    fixed(scene, old)
                    gits = {c['SIGPIPE の無視'] for c in old.children}
                    if gits != {ignore}:
                        raise Mismatch(f'e4 {name}: 旧版の子の SIGPIPE の扱いが {gits}(受け継いだのは {ignore})')
        for name in ('ere', 'guard-help', 'snapshot-help', 'take', 'compare', 'cleanup'):
            for side in ('unset', 'legacy', 'rust'):
                with d.gather():
                    where = f'{name} 読み手なし 無視={ignore}'
                    if sys.platform == 'darwin' and side == 'rust' and not ignore and name in LEFT:
                        old = left_by_old(where, pick[name], d)
                    else:
                        old, _ = d.pair('e4', where, pick[name], side, ignore_pipe=ignore, reader_closed=True)
                    ways[name, ignore] = old.code
    d.settle()
    if ways['ere', False] != -signal.SIGPIPE or ways['ere', True] in (0, -signal.SIGPIPE):
        raise Mismatch(f'e4: 読み手が閉じたときの旧版の終わり方が想定と違う: {ways}')


def e5(d):
    """設定しない利用者に変わる所のうち、起動で見える 4 つが、決めた形だけであること。"""
    pick = {s.name: s for s in scenes()}
    pair = [pick['take'], pick['snapshot']]
    # 1. 変数が空文字か知らない値: 入口が止める(旧版の直接の起動は、変数を読まない)
    for scene in pair:
        for value in ('', 'python', 'RUST'):
            with d.gather():
                fixed(scene, d.run(scene, f'old={value}'))
                new = d.run(scene, f'={value}')
                if (new.code, new.out, new.err, new.children) != (2, b'', ENGINE_LINE, []) or made_something(d, new):
                    raise Mismatch(f'e5 {scene.name} 値 {value!r}: 入口が決めた形で止まらない: {new.code} {clip(new.err)}')
                d.add('e5')
    # 2. BASH_ENV: 入口は、旧版の直接より 1 回だけ多く読まれる。ほかは同じ。take は、組を作る補助の bash の 2 回も読む
    reads = {'take': 3, 'snapshot': 1}
    log = d.folder / 'bash-env.log'
    startup = d.folder / 'bash-env.sh'
    startup.write_text(f"echo read >> '{log}'\n")
    for scene in pair:
        scene = dataclasses.replace(scene, env=lambda w: {'BASH_ENV': str(startup)})
        for side in ('unset', 'legacy'):
            with d.gather():
                log.write_text('')
                d.run(scene, 'old')
                direct = log.read_text()
                log.write_text('')
                d.run(scene, side)
                if (direct, log.read_text()) != ('read\n' * reads[scene.name], 'read\n' * (reads[scene.name] + 1)):
                    raise Mismatch(f'e5 {scene.name} BASH_ENV {side}: 旧版で {direct!r}、入口で {log.read_text()!r} と読まれた')
                d.pair('e5', f'{scene.name} BASH_ENV', scene, side)
    # 3. 起動の前に消えた作業場所: bash の警告が 1 行増える。終了値は同じ
    for scene in gone_scenes():
        for side in ('unset', 'legacy'):
            with d.gather():
                old, _ = d.pair('e5', scene.name, scene, side,
                                err=lambda old, new: b''.join(old.err.splitlines(keepends=True)[:1]) + old.err)
                fixed(scene, old)
                if not old.err.startswith(b'shell-init: '):
                    raise Mismatch(f'e5 {scene.name}: 旧版の警告が無い: {clip(old.err)}')
    # 4. bash の起動時の表示: 入口の分が前に付く。終了値は同じ
    for scene in pair:
        for label, extra in (('地域設定', {'LC_ALL': 'xx_NONE.UTF-8'}), ('BASH_COMPAT', {'BASH_COMPAT': '99'}),
                             ('BASH_XTRACEFD', {'BASH_XTRACEFD': '99'})):
            changed = dataclasses.replace(scene, env=lambda w, extra=extra: extra)
            for side in ('unset', 'legacy'):
                with d.gather():
                    old, new = d.pair('e5', f'{scene.name} {label}', changed, side, err=lambda old, new: new.err)
                    fixed(scene, old)
                    added = entry_part(f'e5 {scene.name} {label} {side}', old, new)
                    if not added or added.count(b'\n') > 2 or not old.err.startswith(added):
                        raise Mismatch(f'e5 {scene.name} {label} {side}: 足された表示が、旧版の表示と違う: {clip(added)}')
    text = (d.plugin / 'bin/dev-workflow/launch.sh').read_bytes()
    # パイプの無い場面だけを使う(パイプの両端の表示は、流すたびに順が変わる。使い方の表示にもパイプがある)
    for scene in (pick['snapshot-empty'], pick['take-not-git']):
        for option in ('xtrace', 'verbose'):
            changed = dataclasses.replace(scene, env=lambda w, option=option: {'SHELLOPTS': option})
            for side in ('unset', 'legacy'):
                with d.gather():
                    old, new = d.pair('e5', f'{scene.name} {option}', changed, side, err=lambda old, new: new.err)
                    fixed(scene, old)
                    added = entry_part(f'e5 {scene.name} {option} {side}', old, new)
                    good = (all(line.startswith(b'+') for line in added.splitlines()) if option == 'xtrace' else text.startswith(added))
                    if not added or not good:
                        raise Mismatch(f'e5 {scene.name} {option} {side}: 足された表示が、入口の分だけでない: {clip(added)}')
        changed = dataclasses.replace(scene, env=lambda w: {'SHELLOPTS': 'xtrace', 'BASH_XTRACEFD': '1'})
        for side in ('unset', 'legacy'):
            with d.gather():
                new = d.run(changed, side)
                if new.code != 1 or LOCATION_LINE not in new.err or new.children or made_something(d, new):
                    raise Mismatch(f'e5 {scene.name} xtrace と BASH_XTRACEFD=1 {side}: {new.code} {clip(new.err)}')
                d.add('e5')


def made_something(d, run):
    d.world.reset()
    return run.made != tree(d.world.base, b'')


def entry_part(where, old, new):
    if not new.err.endswith(old.err):
        raise Mismatch(f'{where}: 入口の標準エラーの後ろが、旧版の標準エラーでない: 旧版 {clip(old.err)} / 入口 {clip(new.err)}')
    return new.err[:len(new.err) - len(old.err)]


def broken(d):
    """配布物が壊れているとき、`rust` は止まり、旧版へ切り替えない。未設定は旧版で動く。"""
    pick = {s.name: s for s in scenes()}
    bundle = d.plugin / 'bin/dev-workflow'
    binary, sums = bundle / artifact(), bundle / 'SHA256SUMS'
    kept = {path: (path.read_bytes(), stat.S_IMODE(path.stat().st_mode)) for path in (binary, sums)}

    def replace(path, data, mode):
        """新しいファイルに替える。Mac は、一度起動した実行ファイルを同じ実体のまま書き換えると、中身を戻しても起動を止めうる。"""
        path.unlink(missing_ok=True)
        path.write_bytes(data)
        path.chmod(mode)
    ways = (('hash-mismatch', lambda: replace(binary, kept[binary][0] + b'x', kept[binary][1])), ('manifest', lambda: sums.write_bytes(b'')),
            ('binary', lambda: binary.unlink()))
    for scene in (pick['take'], pick['snapshot']):
        for label, spoil in ways:
            with d.gather():
                spoil()
                try:
                    old, _ = d.pair('broken', f'{scene.name} {label}', scene, 'unset')
                    fixed(scene, old)
                    new = d.run(scene, 'rust')
                finally:
                    for path, (data, mode) in kept.items():
                        replace(path, data, mode)
                if new.code != 1 or new.out or not new.err.startswith(f'ERROR [{label}] '.encode()) or new.children \
                        or made_something(d, new):
                    raise Mismatch(f'broken {scene.name} {label} rust: 決めた形で止まらない: {new.code} {clip(new.err)}')
                d.add('broken')


PROFILES = (
    # (名前, 設定, 終了値, 旧版の文か保存した状態に入る字)
    # Mac の旧版は、`/proc/self/fd` を渡す git config の所で止まる(S2L の比較と同じ期待。check_loop_state.py)。機密の指定は、その前に読む
    ('nested-merge', b'z: [k: &m {x, ? secret_paths : [private/*]}]\n<<: *m\n',
     *((0, b'private/*') if sys.platform == 'linux' else (20, 'git の状態読取に失敗した'.encode()))),
    ('nested-duplicate', b'secret_paths: [a]\nz: [k: {? secret_paths : 1, ? secret_paths : 2}]\n', 20,
     'secret_paths を安全に読めない'.encode()),
    ('nested-not-list', b'z: [k: &m {a, secret_paths}]\n<<: *m\n', 20, 'secret_paths が文字列配列でない'.encode()),
)


def profiles(d):
    """#574 の 3 つの入力で、入口の `loop-state snapshot` が旧版と同じになる。"""
    w = d.world
    script = d.plugin / 'skills/ship-task/scripts/loop-state.py'
    path = w.repo / '.claude/project-profile.yml'
    try:
        for name, body, code, text in PROFILES:
            with d.gather():
                results = []
                for side in ('old', 'rust'):
                    w.reset()
                    write(path, body)
                    out = w.out / 'state.json'
                    args = ['snapshot', '--out', str(out), '--top', str(w.repo), '--common', str(w.repo / '.git'), '--repo-admin',
                            str(w.repo / '.git'), '--wt-admin', '-']
                    env = {**w.env(), 'PATH': os.pathsep.join([str(Path(sys.executable).parent), os.environ['PATH']])}
                    if side == 'old':
                        argv = ['bash', '-c', 'exec "$@"', 'bash', sys.executable, '-B', str(script), *args]
                    else:
                        env[ENGINE] = 'rust'
                        argv = d.entry('loop-state', args)
                    run = launch(argv, env=env, cwd=str(w.repo))
                    results.append((run.code, run.out, run.err, out.read_bytes() if out.exists() else None))
                if results[0] != results[1]:
                    raise Mismatch(f'yaml {name}: 旧版 {clip(results[0])} / 入口 {clip(results[1])}')
                found = results[1][3] if code == 0 else results[1][2]
                if results[1][0] != code or text not in (found or b''):
                    raise Mismatch(f'yaml {name}: 決めた結果と違う: {clip(results[1])}')
                d.add('yaml')
    finally:
        path.unlink(missing_ok=True)
        with contextlib.suppress(OSError):
            path.parent.rmdir()


def selftest(d):
    """わざと違う結果を作り、比べる所が落とすことを確かめる。"""
    pick = {s.name: s for s in scenes()}
    old = d.run(pick['take'], 'old')
    child = dict(old.children[0])
    changes = {
        '終了値': {'code': old.code + 1}, '標準出力': {'out': old.out + b'x'}, '標準エラー': {'err': old.err + b'x'},
        '作った物': {'made': {**old.made, b'extra': (0, 0, b'')}}, '子の数': {'children': old.children[1:]},
        **{key: {'children': [{**child, key: value}, *old.children[1:]]} for key, value in (
            ('引数', [b'other']), ('環境', [*child['環境'], b'engine=x']), ('作業場所', b'/other'),
            ('SIGPIPE の無視', not child['SIGPIPE の無視']), ('起動した番号が親', not child['起動した番号が親']))},
    }
    d.same('selftest', old, dataclasses.replace(old))
    for name, change in changes.items():
        try:
            d.same('selftest', old, dataclasses.replace(old, **change))
        except Mismatch:
            d.add('selftest')
            continue
        raise Mismatch(f'selftest: {name} の違いを一致とした')


GROUPS = {'e1': e1, 'e2': e2, 'e3': e3, 'e4': e4, 'e5': e5, 'broken': broken, 'yaml': profiles, 'selftest': selftest}
# 群ごとの項目の数。Linux と Mac で同じ(Mac で流さない場面は無い)。
EXPECTED = {'e1': 90, 'e2': 64, 'e3': 294, 'e4': 60, 'e5': 74, 'broken': 12, 'yaml': 3, 'selftest': 10}
# 並べて流すとき(`--parallel`)の分け方。長い群だけを、場面ごとに分ける(ほかの群は、群の中で前の場面の結果も見る)。
SHARDS = {'e1': 2, 'e3': 4}


def check_counts(groups, expected):
    if groups != expected:
        raise Mismatch(f'群ごとの件数が決めた数と違う: {groups} 期待 {expected}')


def parallel(jobs, product, before):
    """群を別々のプロセスで並べて流す。1 つが落ちても残りを最後まで流し、全部の結果を出してから合否を決める。"""
    tasks = [(name, index, SHARDS.get(name, 1)) for name in GROUPS for index in range(SHARDS.get(name, 1))]
    tasks.sort(key=lambda task: list(GROUPS).index(task[0]) if task[0] != 'e3' else -1)     # 長い物から始める
    started = time.monotonic()
    totals, failures = {}, []
    running = {}
    with tempfile.TemporaryDirectory(prefix='d3-parallel-') as folder:
        try:
            while tasks or running:
                while tasks and len(running) < jobs:
                    name, index, count = task = tasks.pop(0)
                    base = Path(folder) / f'{name}-{index}'
                    with open(f'{base}.log', 'wb') as log:
                        process = subprocess.Popen([sys.executable, '-B', str(Path(__file__).resolve()), '--only', name, '--shard',
                                                    f'{index}/{count}', '--counts', f'{base}.json'], stdin=subprocess.DEVNULL,
                                                   stdout=log, stderr=subprocess.STDOUT)
                    running[process] = (task, base)
                for process in [process for process in running if process.poll() is not None]:
                    (name, index, count), base = running.pop(process)
                    print(f'--- {name} {index + 1}/{count}: 終了 {process.returncode}', flush=True)
                    print(Path(f'{base}.log').read_text(errors='replace'), end='', flush=True)
                    if process.returncode != 3:
                        failures.append(f'{name} {index + 1}/{count}')
                    else:
                        totals[name] = totals.get(name, 0) + json.loads(Path(f'{base}.json').read_text())[name]
                time.sleep(0.2)
        finally:
            for process in running:
                process.terminate()
            for process in running:
                process.wait()
    if failures:
        raise Mismatch(f'落ちた組: {", ".join(failures)}(合格した組の件数: {totals})')
    check_counts(totals, EXPECTED)
    if sha256(product) != before:
        raise Mismatch('比較の途中で製品の実行ファイルが変わった')
    print(f'D3: {sum(totals.values())} 項目・製品 {product}(SHA-256 {before}・{product.stat().st_size} B)'
          f'・同時 {jobs}・所要時間 {time.monotonic() - started:.1f} 秒')
    print('D3: 合格')
    return 0


def shard(text):
    index, _, count = text.partition('/')
    index, count = int(index), int(count)
    if not 0 <= index < count:
        raise ValueError('--shard は <0 から始まる番号>/<数> で指定してください')
    return index, count


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--only', action='append', choices=list(GROUPS),
                        help='一部の群だけを流す(件数の照合をその群に限る。合格には数えない)')
    parser.add_argument('--plugin', type=Path, help='写し元のプラグイン(変異の確かめが使う。合格には数えない)')
    parser.add_argument('--parallel', action='store_true', help='全部の群を、別々のプロセスで並べて流す(合格に数える)')
    parser.add_argument('--jobs', type=int, default=os.cpu_count() or 1, help='--parallel で同時に流す数(既定は CPU の数)')
    parser.add_argument('--shard', type=shard, default=(0, 1), help='--parallel が使う。1 つの群を分けた組')
    parser.add_argument('--counts', type=Path, help='--parallel が使う。件数の書き出し先')
    args = parser.parse_args(argv)
    if args.parallel and (args.only or args.plugin or args.counts or args.shard != (0, 1) or args.jobs < 1):
        parser.error('--parallel は、ほかの絞り込みと一緒に使えません')
    if args.shard != (0, 1) and (not args.only or any(SHARDS.get(name) != args.shard[1] for name in args.only)):
        parser.error('--shard は、分け方を決めた群の --only と一緒に使います')
    if sys.version_info[:2] != (3, 10) or os.geteuid() == 0:
        raise ValueError('D3 の比較は Python 3.10 系・非 root で実行してください')
    if any(name == ENGINE or name.startswith('BASH_FUNC_') for name in os.environ):
        raise ValueError(f'{ENGINE} と export した関数を外して実行してください')
    product = product_path()
    before = sha256(product)
    if args.parallel:
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
        return parallel(args.jobs, product, before)
    started = time.monotonic()
    # `/tmp` の下の置き場は `take` が選ばないので、HOME の下に作る
    folder = Path(os.path.realpath(tempfile.mkdtemp(prefix='d3-check-', dir=str(Path.home()))))
    print(f'D3: 一時フォルダ {folder}', flush=True)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))      # 外から止められても、一時フォルダを消してから終わる
    seconds = {}
    try:
        d = D3(folder, product, args.plugin or ROOT / 'plugins/dev-workflow')
        for name, function in GROUPS.items():
            if args.only and name not in args.only:
                continue
            begin = time.monotonic()
            d.shard, d.unit = args.shard, 0
            function(d)
            d.settle()
            seconds[name] = time.monotonic() - begin
            print(f'D3:   {name}: {d.groups.get(name, 0)} 項目・{seconds[name]:.1f} 秒', flush=True)
    finally:
        remove(folder)
    expected = {name: count for name, count in EXPECTED.items() if not args.only or name in args.only}
    if args.shard == (0, 1):
        check_counts(d.groups, expected)
    if args.counts:
        args.counts.write_text(json.dumps(d.groups))
    if sha256(product) != before:
        raise Mismatch('比較の途中で製品の実行ファイルが変わった')
    if d.bash != BASELINE_BASH:
        print(f'D3: 記録: bash {d.bash} は基準の {BASELINE_BASH} でないので、rust の子の SHLVL は比べていない')
    print(f'D3: {sum(d.groups.values())} 項目・製品 {product}(SHA-256 {before}・{product.stat().st_size} B)'
          f'・所要時間 {time.monotonic() - started:.1f} 秒')
    if args.only or args.plugin:
        print('D3: 一部の群か、別の写し元で流した。合格ではない')
        return 3
    print('D3: 合格')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (AssertionError, ValueError, OSError, subprocess.SubprocessError) as error:
        print(f'D3: 不合格: {error}', file=sys.stderr)
        sys.exit(1)
