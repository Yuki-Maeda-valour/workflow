"""R4V の比較の土台: 使い捨ての作業場所・2 つの版の起動・記録の読み取り・木の比べ・場面の形。

- 作業場所(`Slot`)は、並びの数だけ作る。1 つの作業場所の中のパスは、いつも同じ(`<作業場所>/w`)。管理ルートのパスが記録に
  入るので、旧版と Rust は同じパスで順に流す。
- 原本(テンプレート)は、作業場所ごとに 1 回だけ作り、権限と時刻ごと写す。`git add` で作り直さない。
- 1 つの場面は「原本を写す → 準備 → 写しを取る → 旧版で流す → 写しから戻す → Rust で流す → 比べる」の順。
- 旧版の結果は、場面ごとの固定の期待(`expected/<群のファイル>.json`)とも照らす。両方の版が、狙いと違う理由で同じように失敗しても、
  合格にしない。
"""
import contextlib
import dataclasses
import errno
import hashlib
import json
import os
from pathlib import Path
import platform
import random
import re
import shutil
import signal
import stat
import subprocess
import sys
import sysconfig
import tempfile
import time

import inject_actions

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SCRIPTS = ROOT / 'plugins/dev-workflow/skills/ship-task/scripts'
LEGACY = SCRIPTS / 'review-guard.py'
LEGACY_SHA256 = '12a02062cbf9d89970bd9decae0a4031ed30a13a64caf77187ecd3264688ead1'
DIFF_SNAPSHOT = ROOT / 'plugins/dev-workflow/skills/do-task/scripts/diff-snapshot.sh'
WRAP = HERE / 'wrap.py'
LAUNCH = HERE / 'launch.py'
IS_LINUX = sys.platform.startswith('linux')
MACHINE = 'linux' if IS_LINUX else 'mac'
PY = sys.executable
STEP_TIMEOUT = 120
PROBE_STUB = object()  # 事前検査の代わりに、渡った SIGCHLD の扱いを記録するだけの物(probe.c)を動かす
EXEC_FAILED = 113
INJECT_FAILED = 97
PROBE_FAILED = 96
BIG_FILE = 1 << 20
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
TEMPORARY = re.compile(rb'\.review-guard-[0-9a-f]{24}(?![0-9a-zA-Z])')
EXCLUDE = r'(^|/)[.]env($|[.])'
# 比べない環境変数: Mac が旧版の子にだけ足す変数(2026-11-12 02:41 の決定)と、包みへ渡す本体の番号(毎回変わる)。
IGNORED_VARIABLES = (b'__CF_USER_TEXT_ENCODING=', b'R4V_PROBE_MAIN=')


class Mismatch(AssertionError):
    pass


class NotRun(Exception):
    """この機種では作れない入力の場面。Linux では認めない。"""


# ---------------------------------------------------------------- 木の読み取りと写し

def tree(root):
    """相対パス(バイト列)→ (種類, 権限, 中身)。時刻と所有者は記録しない。権限を記録してから、読めない物は、読める
    権限にして中身を読む(比較の後の木なので、権限は戻さない)。"""
    out = {}

    def visit(path, rel):
        info = os.lstat(path)
        mode = stat.S_IMODE(info.st_mode)
        if stat.S_ISLNK(info.st_mode):
            out[rel] = ('symlink', 0, os.readlink(path))
        elif stat.S_ISREG(info.st_mode):
            if not mode & 0o400:
                os.chmod(path, mode | 0o600)
            if info.st_size > BIG_FILE:
                # 中身の無い大きなファイル。中身は読まず、大きさと使ったブロックで比べる。
                out[rel] = ('file', mode, b'big:%d:%d' % (info.st_size, info.st_blocks))
            else:
                with open(path, 'rb') as handle:
                    out[rel] = ('file', mode, handle.read())
        elif stat.S_ISDIR(info.st_mode):
            if mode & 0o500 != 0o500:
                os.chmod(path, mode | 0o700)
            out[rel] = ('dir', mode, None)
            for name in sorted(os.listdir(path)):
                visit(path + b'/' + name, name if rel == b'.' else rel + b'/' + name)
        elif stat.S_ISFIFO(info.st_mode):
            out[rel] = ('fifo', mode, None)
        else:
            out[rel] = ('other', mode, None)

    root = os.fsencode(root)
    if os.path.lexists(root):
        visit(root, b'.')
    return out


def clone(source, target):
    """木を、権限と時刻ごと写す。リンクはたどらない。"""
    source, target = os.fsencode(source), os.fsencode(target)
    info = os.lstat(source)
    times = (info.st_atime_ns, info.st_mtime_ns)
    if stat.S_ISLNK(info.st_mode):
        os.symlink(os.readlink(source), target)
        os.utime(target, ns=times, follow_symlinks=False)
        return
    if stat.S_ISDIR(info.st_mode):
        os.mkdir(target, 0o700)
        for name in os.listdir(source):
            clone(source + b'/' + name, target + b'/' + name)
    elif stat.S_ISREG(info.st_mode):
        if info.st_size > BIG_FILE and info.st_blocks * 512 < info.st_size:
            with open(target, 'wb') as handle:
                handle.truncate(info.st_size)
        else:
            shutil.copyfile(source, target)
    elif stat.S_ISFIFO(info.st_mode):
        os.mkfifo(target)
    else:
        raise ValueError('写せない種類のファイル: %r' % source)
    os.chmod(target, stat.S_IMODE(info.st_mode))
    os.utime(target, ns=times)


def remove(path):
    """自分が作った作業場所の中だけを消す。書けないフォルダは、書ける権限にしてから消す。"""
    path = os.fsencode(path)
    if not os.path.lexists(path):
        return
    if os.path.islink(path) or not os.path.isdir(path):
        os.unlink(path)
        return
    if os.lstat(path).st_mode & 0o700 != 0o700:
        os.chmod(path, 0o700)
    for name in os.listdir(path):
        child = path + b'/' + name
        if os.path.isdir(child) and not os.path.islink(child):
            remove(child)
        else:
            os.unlink(child)
    os.rmdir(path)


def tree_difference(a, b, left='旧', right='Rust'):
    for key in sorted(set(a) | set(b)):
        if a.get(key) != b.get(key):
            old, new = a.get(key), b.get(key)
            text = f'木 {key!r}: {left} {old!r:.200} / {right} {new!r:.200}'
            if old and new and len(old) == len(new) == 3 and isinstance(old[2], bytes) and isinstance(new[2], bytes) and old[2] != new[2]:
                at = next((i for i, (x, y) in enumerate(zip(old[2], new[2])) if x != y), min(len(old[2]), len(new[2])))
                low = max(0, at - 80)
                text += f'(最初の違い {at} バイト目: {left} {old[2][low:at + 80]!r} / {right} {new[2][low:at + 80]!r})'
            return text
    return ''


def record_difference(a, b):
    """両版の記録(JSON)の、違う欄だけ。一覧は、片方にだけある要素を出す。"""
    lines = []
    for name in sorted(set(a) & set(b)):
        old, new = a[name][2], b[name][2]
        if not name.endswith(b'.json') or old == new or not isinstance(old, bytes) or not isinstance(new, bytes):
            continue
        try:
            old, new = json.loads(old), json.loads(new)
        except (ValueError, RecursionError):
            continue
        if not isinstance(old, dict) or not isinstance(new, dict):
            continue
        for key in sorted(set(old) | set(new)):
            x, y = old.get(key, '(欄なし)'), new.get(key, '(欄なし)')
            if x != y:
                if isinstance(x, list) and isinstance(y, list):
                    x, y = [item for item in x if item not in y], [item for item in y if item not in x]
                lines.append(f'{os.fsdecode(name)} の {key}: 旧 {x!r:.600} / Rust {y!r:.600}')
    return '; '.join(lines)


def outputs(old, new):
    """両版の、実際の終了値・標準出力・標準エラーの全部(1 行)。"""
    return ' / '.join(f'{label}: 終了 {side.code}・標準出力 {side.out!r:.3000}・標準エラー {side.err!r:.3000}' if side is not None else f'{label}: 起動していない'
                      for label, side in (('旧版', old), ('Rust', new)))


def mask_text(text):
    """一時ファイルの名前の 24 桁(毎回変わる)を、形を確かめて伏せる。"""
    return TEMPORARY.sub(b'.review-guard-<hex24>', text)


def mask_names(items):
    return {mask_text(name): value for name, value in items.items()}


# ---------------------------------------------------------------- 場面の形

@dataclasses.dataclass
class Step:
    """1 回の起動。`args`・`at`・`env`・`rules` は、値か、`Work` を受け取る関数。"""
    args: object
    env: object = None               # 足す環境。値の None は消す
    at: object = None                # 差し込み(R4V_CONTRACT_AT の要素の配列)
    contract: dict = None            # R4V_CONTRACT_<名前> の値(両方の版に渡す)
    raw: bool = False                # 旧版を包みなしで起動する(起動の形・深い入れ子)
    launch: object = None            # launch.py の指定(付け替え・上限・信号の扱い・今のフォルダ)
    rules: object = None             # 包みの git・grep の規則の行
    stub: str = None                 # 事前検査の代わりに動かすシェルのスクリプト(旧版は偽の bash、Rust は差し替えの口)
    lock: tuple = ()                 # 起動の直前に権限を変えるパス: (relpath, mode)
    stdin: bytes = None              # パイプで渡す中身。残りも比べる
    before: object = None            # 起動の前に、両方の版の作業場所で行う準備
    after: object = None             # 起動の後・木を読む前に、両方の版の作業場所で動かす関数(作業場所を受け取る。`launched` は、起動した版と Rust の実行ファイル)。戻り値も比べる
    cwd: object = None               # 起動する場所(既定は作業場所の親 `w`)
    check: str = 'same'              # same・signal・fatal・stops(止まること。文だけを比べない)・differ・
                                     # texts(標準エラーの文だけが違う)・awaiting(部品の修正待ちの差)・
                                     # layout(道具の無い配置。旧版は止まり、Rust は、旧版のふつうの配置の結果と同じ)
    rust: dict = None                # Rust の固定の期待。differ と awaiting は exit・err・out・made(`after` があれば after も)、texts は err だけ
    calls: bool = True               # 本体が起動した git・grep の列を比べる
    timeout: int = STEP_TIMEOUT
    new_by: str = 'new'              # Rust の回で、この起動を行う版(相互読みでは old)
    copy_exe: bool = False           # Rust の実行物を aux/exe/guard へ写してから起動する(差し替えの場面)
    rust_at: object = None           # Rust だけに渡す差し込み(実行物の取り直しの地点)
    traceback: str = None            # 捕まえない例外で終わる件: 旧版の呼出履歴の途中にあるはずの関数の名前
    unstable: tuple = ()             # 準備の git が起動のたびに書き直すファイル(索引の時刻)。中身だけを比べない
    layout: str = None               # 道具の無い配置: no-bash(PATH に bash が無い)・no-script(隣の diff-snapshot.sh が無い)
    reference: int = None            # layout で、ふつうの配置の旧版の終了値(0 は記録を作る。ほかは何も作らない)
    sigchld: dict = None             # 子へ渡る SIGCHLD の扱いの固定の期待: {'old': {道具: 扱い}, 'new': …}。無ければ、どの子も既定
    interrupt: float = None          # 起動から、この秒の後に SIGINT を 1 回送る(時点を決めない)
    started: object = None           # interrupt の前に、真になるまで待つ関数(起動した物が、送ってよい所まで進んだか)
    reach: bool = False              # 短い上限(contract の *_TIMEOUT)に、`rules` の 1 行目の子が当たる件。その子が動く前に別の子が上限に当たった
                                     # 回(機械の遅れ)だけ、上限を延ばして流し直す(run_reaching)
    inspect: object = None           # 旧版の回の後に、結果を確かめる関数(作業場所と結果を受け取る)
    encoding_line: str = None        # Mac だけの認めた差: 残した出力のこのファイルで、旧版は `__CF_USER_TEXT_ENCODING` の値を伏せ、Rust は伏せない
    either: tuple = ()               # stops で、旧版の文が実行ごとに変わる件: 出てよい文の全部。固定の期待には 1 つ目を書く
    first: bool = False              # 旧版の文の末尾の名前が、フォルダの並び順(ファイルシステムで違う)で決まる件。出てよいのは、旧版の回の `after` の
                                     # `more`(そのフォルダの直下に残った名前)だけ。固定の期待には `<first>` と書く。旧版と Rust の文は、ほかの件と同じに比べる


@dataclasses.dataclass
class Case:
    name: str
    group: str
    steps: list
    template: str = 'mini'
    setup: object = None
    linux_only: str = None           # Mac の経路で流さない理由
    odd_names: bool = False          # UTF-8 でない名前を作る(Mac の APFS は拒む)
    races: int = 0                   # 時点を決めない SIGINT を、版ごとに送る回数(1 回の起動の場面だけ)
    kinds: object = None             # その結果を種類に分ける関数。認めた種類のどれでもなければ Mismatch(無ければ `race_kind`)
    hidden: object = None            # 標準出力と標準エラーに出てはいけないバイト列
    mac: dict = None                 # 旧版か Rust が Mac で Linux と違う動きをする件: {'step': Step の欄の置き換え, 'wanted': 旧版の期待}
    wanted: list = None              # 固定の期待のファイルの代わりに照らす、旧版の期待(Mac だけの期待)

    def on(self, machine):
        """この機種で流す形。Mac だけの期待は、1 回の起動の場面だけで使う。"""
        if machine != 'mac' or self.mac is None:
            return self
        if len(self.steps) != 1 or set(self.mac) - {'step', 'wanted'} or not self.mac:
            raise ValueError(f'Mac だけの期待の形が違う: {self.name}')
        return dataclasses.replace(self, steps=[dataclasses.replace(self.steps[0], **self.mac.get('step', {}))],
                                   wanted=[self.mac['wanted']] if 'wanted' in self.mac else None)


class Work:
    """作業場所の中のパスと、引数の組み立て。"""

    def __init__(self, slot):
        self.slot = slot
        self.root = slot.root
        self.repo = self.root / 'repo'
        self.home = self.root / 'home'
        self.stage = self.root / 'stage'
        self.task = self.repo / 'tasks/進行中_guard.md'
        self.start_state = self.root / 'start'
        self.state = self.root / 'state'
        self.review = self.root / 'review.md'
        self.body = self.root / 'body.md'

    def git(self, *args, cwd=None, env=None, input=None, check=True):
        done = subprocess.run(['git', '-c', 'maintenance.auto=false', '-c', 'gc.auto=0', '-c', 'maintenance.autoDetach=false', *args], cwd=str(cwd or self.repo),
                              env=dict(self.slot.git_env(), **(env or {})), input=input, stdin=None if input is not None else subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if check and done.returncode:
            raise AssertionError(f'準備の git が失敗した: {args}: {done.stderr!r}')
        return done.stdout

    def write(self, rel, data, mode=None):
        path = self.root / rel if not os.path.isabs(str(rel)) else Path(rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode('utf-8', 'surrogateescape'))
        if mode is not None:
            path.chmod(mode)
        return path

    def sha(self, path):
        import hashlib
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    def json(self, path):
        return json.loads(Path(path).read_bytes())

    def base(self, command, state, exclude=(EXCLUDE,), cwd=None):
        args = [command, '--cwd', str(cwd or self.repo), '--state', str(state)]
        for value in exclude:
            args += ['--exclude-ere', value]
        return args

    def start(self, *extra, task=True, **kw):
        state = kw.pop('state', self.start_state)
        return self.base('start', state, **kw) + (['--task-md', str(self.task)] if task else []) + list(extra)

    def take(self, *extra, task=True, sha=None, start_state=None, **kw):
        state = kw.pop('state', self.state)
        begun = start_state or self.start_state
        if sha is None:
            sha = self.sha(begun / 'start.json')
        return (self.base('take', state, **kw) + ['--start-state', str(begun), '--expect-start-sha256', sha]
                + (['--task-md', str(self.task)] if task else []) + list(extra))

    def seal(self, *extra, sha=None, reviews=None, **kw):
        state = kw.pop('state', self.state)
        if sha is None:
            sha = self.sha(Path(state) / 'manifest.json')
        args = self.base('seal', state, **kw) + ['--expect-state-sha256', sha]
        for path in ([self.review] if reviews is None else reviews):
            args += ['--review-input', str(path)]
        return args + list(extra)

    def later(self, command, *extra, sha=None, **kw):
        """残りの 5 コマンド(`--expect-state-sha256` を持つ物)。"""
        state = kw.pop('state', self.state)
        if sha is None:
            sha = self.sha(Path(state) / 'manifest.json')
        return self.base(command, state, **kw) + ['--expect-state-sha256', sha] + list(extra)

    def legacy(self, *args, expect=0, env=None):
        """準備のために、旧版を素のまま流す(比べない)。"""
        done = subprocess.run([PY, '-B', str(LEGACY), *[str(a) for a in args]], cwd=str(self.root), env=dict(self.slot.git_env(), **(env or {})),
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if done.returncode != expect:
            raise AssertionError(f'準備の旧版が期待の終了値 {expect} でない: {done.returncode} {done.stderr!r}')
        return done.stdout


def resolve(value, work):
    return value(work) if callable(value) else value


def tool_path():
    """旧版が使う道具の置き場。Linux は固定。Mac は、この比較器の PATH(GNU の grep と bash を先に置いた物)。"""
    return '/usr/bin:/bin' if IS_LINUX else os.environ.get('PATH', '/usr/bin:/bin')


def tool_requirements():
    path = tool_path()
    found = {name: shutil.which(name, path=path) for name in ('git', 'grep', 'bash')}
    missing = [name for name, value in found.items() if value is None]
    if missing:
        raise ValueError('道具が無い: ' + ', '.join(missing))
    first = subprocess.run([found['grep'], '--version'], stdout=subprocess.PIPE).stdout.split(b'\n')[0]
    if b'GNU grep' not in first:
        raise ValueError(f'GNU の grep でない: {first!r}')
    if shutil.which('cc') is None:
        raise ValueError('C コンパイラ cc が無い')
    return found


class Tools:
    """記録用の包みを組み、`git` と `grep` の名前で置く。"""

    def __init__(self, base):
        found = tool_requirements()
        self.bin = Path(base) / 'bin'
        self.bin.mkdir()
        for name in ('git', 'grep'):
            real = os.path.realpath(found[name]) if IS_LINUX else found[name]
            found[name] = real
        subprocess.run(['cc', '-O1', f'-DREAL_GIT="{found["git"]}"', f'-DREAL_GREP="{found["grep"]}"', f'-DREAL_BASH="{found["bash"]}"', '-o', str(self.bin / 'git'),
                        str(HERE / 'probe.c')], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        shutil.copy2(self.bin / 'git', self.bin / 'grep')


class Slot:
    """並びの 1 本分の作業場所。"""

    def __init__(self, base, number, tools, templates):
        self.base = Path(base) / ('s%d' % number)
        self.base.mkdir()
        self.root = self.base / 'w'
        self.pristine = self.base / 'pristine'
        self.cache = self.base / 'cache'
        self.aux = self.base / 'aux'
        self.cache.mkdir()
        self.aux.mkdir()
        self.tools = tools
        self.templates = templates
        self.work = Work(self)

    def git_env(self):
        return {'PATH': tool_path(), 'HOME': str(self.root / 'home'), 'LC_ALL': 'C.UTF-8', 'GIT_CONFIG_NOSYSTEM': '1',
                'GIT_AUTHOR_DATE': '1767225600 +0000', 'GIT_COMMITTER_DATE': '1767225600 +0000'}

    def load(self, name):
        """原本を `w` へ置く。無ければ、元の原本の上に作って取っておく。"""
        cached = self.cache / name
        if not cached.exists():
            parent, build = self.templates[name]
            if parent is None:
                remove(self.root)
                self.root.mkdir(0o755)
            else:
                self.load(parent)
            build(self.work)
            clone(self.root, cached)
        remove(self.root)
        clone(cached, self.root)


# ---------------------------------------------------------------- 起動

@dataclasses.dataclass
class Result:
    code: int
    out: bytes
    err: bytes
    tree: dict
    calls: list
    log: list
    trace: dict
    leftover: bytes = None
    sigchld: dict = dataclasses.field(default_factory=dict)  # 本体が直接起動した道具 → 渡った SIGCHLD の扱い
    precheck_calls: int = 0
    precheck_sigchld: tuple = ()     # 事前検査の中の git と grep へ渡った扱い
    after: object = None             # `Step.after` の戻り値


def parse_calls(raw, pid):
    """包みの記録から、本体(`pid`)が直接起動した物と、ほかの数。"""
    own, others, sigchld, inside = [], 0, {}, set()
    at = 0
    record = []
    while at < len(raw):
        if raw[at:at + 1] == b'\n':
            at += 1
            continue
        end = raw.index(b'\n', at)
        name, size = raw[at:end].split(b' ')
        size = int(size)
        value = raw[end + 1:end + 1 + size]
        if raw[end + 1 + size:end + 2 + size] != b'\n':
            raise Mismatch('包みの記録が壊れている')
        at = end + 2 + size
        if name != b'end':
            record.append((name.decode(), value))
            continue
        fields = {'arg': [], 'env': []}
        for key, item in record:
            if key in fields:
                fields[key].append(item)
            else:
                fields[key] = item
        record = []
        how, tool = fields.pop('sigchld').decode(), fields['tool'].decode()
        if int(fields.pop('ppid')) != pid:
            others += 1
            inside.add(how)
            continue
        sigchld.setdefault(tool, set()).add(how)
        if tool == 'bash':
            continue  # 事前検査の代わり。引数は両方の版で違う(旧版だけが、隣のスクリプトのパスを渡す)
        fields['env'] = sorted(item for item in fields['env'] if not item.startswith(IGNORED_VARIABLES))
        own.append(fields)
    if record:
        raise Mismatch('包みの記録が途中で切れている')
    return own, others, {tool: '/'.join(sorted(ways)) for tool, ways in sorted(sigchld.items())}, tuple(sorted(inside))


def encode(value):
    if isinstance(value, bytes):
        return os.fsdecode(value)
    if isinstance(value, os.PathLike):
        return os.fspath(value)
    if isinstance(value, dict):
        return {encode(k): encode(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [encode(v) for v in value]
    return value


def stop(process):
    """まだ回収していない、自分の子の群を止めて回収する。"""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        process.kill()
    try:
        return process.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        for stream in (process.stdout, process.stderr):
            stream.close()
        process.wait()
        return b'', b''


def environment(step, work, side):
    slot = work.slot
    env = {'PATH': str(slot.tools.bin) + ':' + tool_path(), 'HOME': str(work.home), 'LC_ALL': 'C.UTF-8', 'GIT_CONFIG_NOSYSTEM': '1',
           # 途中で止まった起動が残す一時フォルダも、作業場所と一緒に片付ける。
           'TMPDIR': str(slot.aux / 'tmp'), 'R4V_PROBE_LOG': str(slot.aux / 'calls'), 'R4V_WRAP_TRACE': str(slot.aux / 'trace')}
    points = list(resolve(step.at, work) or []) + (list(resolve(step.rust_at, work) or []) if side == 'new' else [])
    if points:
        env['R4V_CONTRACT_AT'] = json.dumps(encode(points))
        env['R4V_CONTRACT_LOG'] = str(slot.aux / 'log')
    for key, value in (step.contract or {}).items():
        env['R4V_CONTRACT_' + key] = str(resolve(value, work))
    if step.stub is not None:
        folder = slot.aux / 'stub'
        folder.mkdir()
        if step.stub is PROBE_STUB:
            shutil.copy2(slot.tools.bin / 'git', folder / 'bash')
        else:
            # git に渡す組を作る呼出しは、事前検査ではないので、本物へ通す。
            real = tool_requirements()['bash']
            (folder / 'bash').write_text(f'#!/bin/sh\nfor word; do [ "$word" != --git-env ] || exec "{real}" "$@"; done\n' + step.stub, encoding='utf-8')
            (folder / 'bash').chmod(0o755)
        env['PATH'] = str(folder) + ':' + env['PATH']
        env['R4V_CONTRACT_PRECHECK_STUB'] = str(folder / 'bash')
    if step.layout == 'no-bash' and side != 'reference':
        env['PATH'] = str(slot.tools.bin)  # git と grep だけがある
    for key, value in (resolve(step.env, work) or {}).items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    return env, points


def missing_script(slot):
    """旧版の置き場の写し。隣の `do-task/scripts/diff-snapshot.sh` だけが無い。戻り値は `ship-task/scripts`。"""
    skills = LEGACY.parents[2]
    for name in ('ship-task', 'do-task', 'create-task'):
        shutil.copytree(skills / name / 'scripts', slot.aux / 'skills' / name / 'scripts', ignore=shutil.ignore_patterns('diff-snapshot.sh', '__pycache__'))
    return slot.aux / 'skills/ship-task/scripts'


REACH_SCALES = (1, 2, 3)  # `reach` の件の、短い上限の倍数。最初の回を含めて 3 回まで(#623)


def run_reaching(side, step, work, fixture, fresh):
    """run_side と同じ。`reach` の件では、上限に当たるはずの子(`rules` の 1 行目)が動いていない回だけ、`fresh` で作業場所を作り直し、上限を
    延ばして流し直す。動いたかは、包みが規則に当たるたびに 1 文字足すファイルで見る。動いた回の結果は、違っていても流し直さない。"""
    for scale in REACH_SCALES:
        contract = {key: value * scale if key.endswith('_TIMEOUT') else value for key, value in (step.contract or {}).items()} if step.reach else step.contract
        result = run_side(side, dataclasses.replace(step, contract=contract), work, fixture)
        if not step.reach:
            return result
        fired, wanted = work.slot.aux / 'rules.1', int(resolve(step.rules, work)[0].split('\t')[1])
        if fired.exists() and fired.stat().st_size >= wanted or scale == REACH_SCALES[-1]:
            # 延ばした上限は、子へ渡した環境にも出る。比べる前に、件の値へ戻す。
            back = {os.fsencode(f'R4V_CONTRACT_{key}={value}'): os.fsencode(f'R4V_CONTRACT_{key}={step.contract[key]}') for key, value in contract.items()}
            return dataclasses.replace(result, calls=[dict(call, env=[back.get(item, item) for item in call['env']]) for call in result.calls])
        print(f'測り直し: {side}: 上限に当たる子が動く前に終わった(上限の {scale} 倍・終了 {result.code})', file=sys.stderr, flush=True)
        fresh()


def wait_without_reaping(pid, seconds):
    """子が終わるのを、回収せずに待つ。回収するまで、番号はほかのプロセスに使われない。"""
    limit = time.monotonic() + seconds
    while time.monotonic() < limit:
        if hasattr(os, 'waitid'):
            if os.waitid(os.P_PID, pid, os.WEXITED | os.WNOWAIT | os.WNOHANG) is not None:
                return
        else:  # Mac の Python 3.10 には os.waitid が無い
            state = subprocess.run(['/bin/ps', '-o', 'stat=', '-p', str(pid)], stdout=subprocess.PIPE).stdout.strip()
            if not state or state.startswith(b'Z'):
                return
        time.sleep(0.002)
    raise Mismatch(f'SIGINT を送った起動が {seconds} 秒で終わらない')


def interrupt(process, step):
    """決めた秒の後に SIGINT を送り、終わりを待ってから、残った子(途中で切られた git など)の群を止める。

    どちらも、まだ回収していない番号へ送る。先に終わっていれば、信号は終わったプロセスに届いて消える。"""
    limit = time.monotonic() + step.timeout
    while step.started is not None and not step.started():
        if time.monotonic() >= limit or process.poll() is not None:
            raise Mismatch(f'SIGINT を送る前に、起動した物が決めた所まで進まない(終了 {process.poll()})')
        time.sleep(0.005)
    time.sleep(step.interrupt)
    os.kill(process.pid, signal.SIGINT)
    wait_without_reaping(process.pid, step.timeout)
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):  # Mac は、終わったプロセスだけの群を拒む
        pass


def run_side(side, step, work, fixture):
    """`side` は old・new・reference(道具の無い配置の件で、ふつうの配置の旧版)。"""
    slot = work.slot
    remove(slot.aux)
    (slot.aux / 'tmp').mkdir(parents=True)
    if step.before is not None:
        step.before(work)
    if step.copy_exe and side == 'new':
        (slot.aux / 'exe').mkdir()
        shutil.copy2(fixture, slot.aux / 'exe/guard')
        fixture = slot.aux / 'exe/guard'
    legacy = LEGACY
    if step.layout == 'no-script' and side != 'reference':
        folder = missing_script(slot)
        legacy = folder / LEGACY.name
        if side == 'new':
            fixture = shutil.copy2(fixture, folder / 'guard')
    env, points = environment(step, work, side)
    for name in ('calls', 'log', 'trace'):
        # 起動する側の umask で、記録が読めない権限で作られないように、先に作っておく。
        (slot.aux / name).touch()
    args = [encode(a) for a in resolve(step.args, work)]
    head = [str(fixture)] if side == 'new' else [PY, '-B', str(legacy)] if step.raw else [PY, '-B', str(WRAP), str(legacy)]
    argv = head + args
    launch = resolve(step.launch, work)
    rules = resolve(step.rules, work)
    if rules:
        (slot.aux / 'rules').write_text(''.join(line + '\n' for line in rules), encoding='utf-8')
        env['R4V_PROBE_RULES'] = str(slot.aux / 'rules')
        env['R4V_PROBE_MAIN'] = '{pid}'
        launch = launch or {}
    if launch is not None:
        spec = dict(encode(launch), argv=argv, env=encode(env))
        (slot.aux / 'launch.json').write_text(json.dumps(spec), encoding='utf-8')
        argv = [PY, '-I', '-B', str(LAUNCH), str(slot.aux / 'launch.json')]
        env = {'PATH': tool_path(), 'LC_ALL': 'C'}
    for rel, mode in step.lock:
        os.chmod(work.root / rel, mode)
    reader = None
    if step.stdin is not None:
        if len(step.stdin) > 60000:
            raise ValueError('標準入力の中身が、パイプの容量を超える')
        reader, writer = os.pipe()
        os.write(writer, step.stdin)
        os.close(writer)
    cwd = str(resolve(step.cwd, work) or work.root)
    try:
        process = subprocess.Popen([os.fsencode(a) for a in argv], cwd=cwd, env={os.fsencode(k): os.fsencode(v) for k, v in env.items()},
                                   stdin=subprocess.DEVNULL if reader is None else reader, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   start_new_session=True)
        try:
            if step.interrupt is not None:
                interrupt(process, step)
            out, err = process.communicate(timeout=step.timeout)
        except BaseException as error:
            stop(process)
            if isinstance(error, subprocess.TimeoutExpired):
                raise Mismatch(f'{side} が {step.timeout} 秒で時間切れになった') from None
            raise
        leftover = None
        if reader is not None:
            leftover = b''
            while True:
                block = os.read(reader, 65536)
                if not block:
                    break
                leftover += block
    finally:
        if reader is not None:
            os.close(reader)
    code = process.returncode
    if code in (EXEC_FAILED, INJECT_FAILED, PROBE_FAILED):
        raise Mismatch(f'{side}: 起動の補助か差し込みが失敗した({code}): {err[-400:]!r}')
    calls_file, log_file, trace_file = slot.aux / 'calls', slot.aux / 'log', slot.aux / 'trace'
    calls, others, sigchld, inside = parse_calls(calls_file.read_bytes(), process.pid)
    log = [json.loads(line) for line in log_file.read_bytes().splitlines()]
    wanted = sorted(point['id'] for point in points)
    if sorted(item['id'] for item in log) != wanted:
        raise Mismatch(f'{side}: 差し込みが、ちょうど 1 回ずつ起きていない: 起きた {[item["id"] for item in log]}・指定 {wanted}'
                       f'(終了 {code}・{err[-300:]!r})')
    written = trace_file.read_bytes()
    trace = json.loads(written) if written else None
    out, err = mask_text(out), mask_text(err)
    work.launched = side, fixture
    if step.encoding_line is not None and platform.machine() == 'arm64':
        check_raw_output(step.encoding_line, side, env, work.root)
    after = None if step.after is None else step.after(work)
    return Result(code, out, err, mask_names(tree(work.root)), calls, log, trace, leftover, sigchld, others, inside, after)


# ---------------------------------------------------------------- 比べ方

def strip_traceback(stderr):
    """呼出履歴の見出しと最後の行の間の、字下げした行だけを除く(S2E の U4 と同じ)。"""
    out, inside = [], False
    for line in stderr.split(b'\n'):
        if line.startswith(b'Traceback (most recent call last):'):
            inside = True
        elif inside and line.startswith(b'  '):
            continue
        else:
            inside = False
        out.append(line)
    return b'\n'.join(out)


STDLIB = os.fsencode(sysconfig.get_paths()['stdlib'])


def normal_old(stderr):
    """旧版の標準エラーの、決定が決めた加工だけを行う: 呼出履歴の途中の行と、旧スクリプト・標準ライブラリの置き場。"""
    text = strip_traceback(stderr)
    text = text.replace(os.fsencode(str(DIFF_SNAPSHOT)), b'diff-snapshot.sh')
    text = text.replace(os.fsencode(str(LEGACY)), b'review-guard.py')
    return re.sub(re.escape(STDLIB) + rb'/([A-Za-z0-9_./]+\.py)', lambda m: m.group(1).rsplit(b'/', 1)[-1], text)


HEADER = b'Traceback (most recent call last):'


def check_traceback(step, old, new):
    """捕まえない例外の呼出履歴(R4V-1 の単位の判断。2026-12-27)。途中の行は比べないが、次を確かめる。

    - 呼出履歴を出してよい件は、`Step.traceback` を持つ件だけ(名前の一覧は `tracebacks.json` で固定する)。
    - 旧版の途中の行に、狙いの関数の名前がある。
    - Rust は、見出しと最後の行の間に、余分な行を出さない。
    見出し・最後の行・区切りの文・その順・前後の行は、呼び出し側が全バイトを比べる。"""
    if step.traceback is None:
        for label, side in (('旧版', old), ('Rust', new)):
            if HEADER in side.err:
                raise Mismatch(f'一覧に無い件で、{label} が呼出履歴を出した: {side.err[-500:]!r}')
        return
    if HEADER not in old.err:
        raise Mismatch(f'呼出履歴の件なのに、旧版が呼出履歴を出していない: {old.err!r:.300}')
    if not re.search(rb'^  File "[^\n]*", line [0-9]+, in ' + re.escape(step.traceback.encode()) + rb'$', old.err, re.M):
        raise Mismatch(f'旧版の呼出履歴に、狙いの関数 {step.traceback} が無い: {old.err!r:.600}')
    if strip_traceback(new.err) != new.err:
        raise Mismatch(f'Rust の呼出履歴の、見出しと最後の行の間に、余分な行がある: {new.err!r:.400}')


THREAD = re.compile(rb'Current thread 0x[0-9a-f]+ \(most recent call first\):')


def describe(old, new):
    lines = []
    for label, a, b in (('終了値', old.code, new.code), ('標準出力', old.out, new.out), ('標準エラー', normal_old(old.err), new.err)):
        if a != b:
            lines.append(f'{label}: 旧 {a!r:.500} / Rust {b!r:.500}')
    return '; '.join(lines)


def compare_calls(old, new):
    for index in range(max(len(old), len(new))):
        a = old[index] if index < len(old) else None
        b = new[index] if index < len(new) else None
        if a != b:
            if a and b:
                keys = [key for key in sorted(set(a) | set(b)) if a.get(key) != b.get(key)]
                shown = {key: ([x for x in a.get(key, []) if x not in b.get(key, [])], [x for x in b.get(key, []) if x not in a.get(key, [])])
                         if isinstance(a.get(key), list) else (a.get(key), b.get(key)) for key in keys}
                raise Mismatch(f'起動の {index + 1} 番目が違う: {shown!r:.600}')
            raise Mismatch(f'起動の数が違う: 旧 {len(old)}・Rust {len(new)}。{index + 1} 番目: 旧 {a and a["arg"]!r:.300} / Rust {b and b["arg"]!r:.300}')


def check_sigchld(step, old, new):
    """`git`・`grep`・事前検査の子へ渡った SIGCHLD の扱い。固定の期待が無い件は、どの子も既定で受け取る。

    無視して起動したとき、旧版は無視のまま渡し、Rust は既定へ戻してから渡す。Rust が既定で渡すのは意図どおり(R4V-1 の単位の
    判断。2026-12-28。無視を渡すと、事前検査の子の S3D の部品が止まる)。"""
    for label, key, side in (('旧版', 'old', old), ('Rust', 'new', new)):
        wanted = side.sigchld if step.sigchld is None else step.sigchld[key]
        if side.sigchld != wanted or step.sigchld is None and set(wanted.values()) - {'default'}:
            raise Mismatch(f'{label}: 子へ渡った SIGCHLD の扱いが固定の期待と違う: {side.sigchld}・期待 {"どれも default" if step.sigchld is None else wanted}')
    if set(new.precheck_sigchld) - {'default'} or step.sigchld is None and set(old.precheck_sigchld) - {'default'}:
        raise Mismatch(f'事前検査の中の子へ渡った SIGCHLD の扱いが違う: 旧版 {old.precheck_sigchld}・Rust {new.precheck_sigchld}')


def without_path(result):
    """起動の列の環境から PATH を除く(道具の無い配置では、わざと変えているため)。"""
    return dataclasses.replace(result, calls=[dict(item, env=[value for value in item['env'] if not value.startswith(b'PATH=')]) for item in result.calls])


def compare_layout(step, old, new, reference, before):
    """道具の無い配置: 旧版は記録を作らずに止まる。Rust は、ふつうの配置の旧版と、終了値・出力・作った記録・git と grep の列が同じ。"""
    if old.code != 2 or old.out or changed(before, old.tree) or not old.err.startswith(b'ERROR: '):
        raise Mismatch(f'道具の無い配置の旧版が、何も残さずに止まっていない: 終了 {old.code}・{old.err!r:.300}・{changed(before, old.tree)}')
    made = changed(before, reference.tree)
    if reference.code != step.reference or bool(made) != (step.reference == 0):
        raise Mismatch(f'ふつうの配置の旧版が、期待の終わり方でない: 終了 {reference.code}・{made}')
    try:
        compare(dataclasses.replace(step, check='same'), without_path(reference), without_path(new), before)
    except Mismatch as error:
        raise Mismatch(f'ふつうの配置の旧版と違う: {error}') from None


ENCODING_NAME = b'__CF_USER_TEXT_ENCODING'
ENCODING_MASKED = ENCODING_NAME + '=<環境変数 '.encode() + ENCODING_NAME + b'>'
ENCODING_VALUE = re.compile(ENCODING_NAME + rb'=0x[0-9A-Fa-f]+:0x[0-9A-Fa-f]+:0x[0-9A-Fa-f]+')


def encoding_value():
    return f'0x{os.getuid():X}:0x0:0x0'


def check_raw_output(file, side, env, root):
    """残した出力の伏せ字を元の値へ戻すと、受領書の `stdout_sha256` と `total_bytes` が指す、生の出力になること(Apple だけ)。

    生の出力は残らないので、sha256 の違いが、旧版の環境に足された 1 行だけから来たことを、これで両版とも確かめる。"""
    kept = (root / file).read_bytes()
    receipt, number, stream = file.rsplit('.', 2)
    item = json.loads((root / receipt).read_bytes())['results'][int(number)]
    values = {**env, ENCODING_NAME.decode(): encoding_value()}
    copy = f'{os.path.realpath(env["TMPDIR"])}/review-guard-clean-{json.loads(env["R4V_CONTRACT_TEMP_NAMES"])[0]}'
    raw = re.sub('<環境変数 ([A-Z0-9_a-z]+)>'.encode(), lambda match: os.fsencode(values[match[1].decode()]), kept).replace('<検証用コピー>'.encode(), os.fsencode(copy))
    noted = item['kept_output'][stream]
    if (item[stream + '_sha256'], noted['total_bytes'], noted['kept_from_byte']) != (hashlib.sha256(raw).hexdigest(), len(raw), 0):
        raise Mismatch(f'{side}: 伏せ字を戻した出力が、受領書の生の出力の sha256 か長さと違う: 記録 {item[stream + "_sha256"]}・{noted}、戻した長さ {len(raw)}')


def same_but_encoding(file, old, new, cpu=None):
    """R4V-3 の認めた差(2026-12-29・2026-12-30 の管理担当の決定)。Rust は、旧版より少なく伏せる。

    Mac の部品が旧 Python 自身の環境に足した変数の値を、旧版は伏せ、Rust は伏せない。旧版は、どちらの Mac でも、伏せた形の行が
    ちょうど 1 行ある。Rust は CPU で決まる: Intel は、コマンドの側の道具も足すので、値の形がちょうど 1 行。Apple は足さないので
    0 行で、生の出力はその 1 行の分だけ短い(生の出力の sha256 は `check_raw_output` が両版で確かめる)。残したファイル・受領書・標準出力の sha256 のつながりも、両版で確かめる。戻り値は、
    その 1 行と、それで変わる値だけを旧版にそろえた Rust の結果(ほかは全バイトを比べる)。"""
    cpu = cpu or platform.machine()
    if cpu not in ('x86_64', 'arm64'):
        raise ValueError(f'知らない Mac の CPU: {cpu}')
    absent = cpu == 'arm64'
    file = file.encode()
    receipt = file.split(b'.json.')[0] + b'.json'
    field = re.compile(rb'("file": "' + re.escape(file) + rb'",\s+"kept_from_byte": [0-9]+,\s+"sha256": ")([0-9a-f]{64})(",\s+"total_bytes": )([0-9]+)(?![0-9])')
    lines, outer, total = {}, {}, {}
    for label, side, form in (('旧版', old, re.compile(re.escape(ENCODING_MASKED))), ('Rust', new, None if absent else ENCODING_VALUE)):
        kept, record = (side.tree.get(name, (None, None, None))[2] for name in (file, receipt))
        if kept is None or record is None:
            raise Mismatch(f'{label} が、残した出力か受領書を作っていない')
        found = [line for line in kept.split(b'\n') if ENCODING_NAME in line]
        if found if form is None else len(found) != 1 or not form.fullmatch(found[0]):
            raise Mismatch(f'{label} の {ENCODING_NAME.decode()} の行が、認めた形でない: {found!r:.400}')
        inner, outer[label] = (hashlib.sha256(raw).hexdigest().encode() for raw in (kept, record))
        noted = field.findall(record)
        if [item[1] for item in noted] != [inner] or side.out.count(outer[label]) != 1:
            raise Mismatch(f'{label} の sha256 が、残した出力か受領書の中身と違う')
        lines[label], total[label] = (found or [None])[0], int(noted[0][3])
    grown = len(ENCODING_NAME) + len(f'={encoding_value()}\n') if absent else 0
    if total['旧版'] - total['Rust'] != grown:
        raise Mismatch(f'生の出力の長さの差が、足された 1 行の長さ({grown})と違う: 旧 {total["旧版"]}・Rust {total["Rust"]}')
    kind, mode, kept = new.tree[file]
    if absent:
        head, _, tail = old.tree[file][2].partition(ENCODING_MASKED + b'\n')
        if kept != head + tail:
            raise Mismatch('残した出力が、足された 1 行のほかでも違う')
        kept = old.tree[file][2]
    else:
        kept = kept.replace(lines['Rust'], lines['旧版'])
    made = dict(new.tree)
    made[file] = kind, mode, kept
    kind, mode, record = new.tree[receipt]
    inner = hashlib.sha256(kept).hexdigest().encode()
    record = field.sub(lambda match: match[1] + inner + match[3] + str(total['旧版']).encode(), record)
    if absent:
        # `<名>_sha256` は生の出力の値で、足された 1 行の分だけ違う。どちらも 1 か所だけにあるときだけ、旧版の値にそろえる。
        whole = re.compile(b'"' + file.rsplit(b'.', 1)[1] + rb'_sha256": "([0-9a-f]{64})"')
        raws = [whole.findall(side.tree[receipt][2]) for side in (old, new)]
        if [len(found) for found in raws] != [1, 1] or raws[0] == raws[1]:
            raise Mismatch(f'生の出力の sha256 が、認めた形でない: {raws}')
        record = whole.sub(lambda match: match[0].replace(match[1], raws[0][0]), record)
    made[receipt] = kind, mode, record
    return dataclasses.replace(new, tree=made, out=new.out.replace(outer['Rust'], hashlib.sha256(record).hexdigest().encode()))


def compare(step, old, new, before):
    if step.encoding_line is not None:
        new = same_but_encoding(step.encoding_line, old, new)
    if step.check == 'differ':
        check_fixed(step.rust, new, before, step.after is not None)
        return
    if step.check != 'fatal':
        check_traceback(step, old, new)
    if step.check == 'awaiting':
        # 旧版は進んで記録を作り、Rust は止まる。Rust の側が直ったら、印を外してふつうの比べへ戻させる。
        if (old.code, old.out, normal_old(old.err), old.tree) == (new.code, new.out, new.err, new.tree):
            raise Mismatch('Rust が旧版と一致した。AWAITING_S3D_FIX の印を外し、ふつうの比べ(same)へ戻す')
        if old.code != 0 or not old.out or not changed(before, old.tree):
            raise Mismatch(f'旧版が、終了 0 で記録を作っていない: 終了 {old.code}・{changed(before, old.tree)}')
        check_fixed(step.rust, new, before, step.after is not None)
        return
    if old.after != new.after:
        raise Mismatch(f'起動の後に調べた値が違う: {value_difference(old.after, new.after)}')
    if step.check == 'stops':
        # 壊れた記録(欄の型の違い): 比べないのは文だけ。どちらも出力とファイルを残さずに止まり、終了値と起動の列が同じことを比べる。
        for label, side in (('旧版', old), ('Rust', new)):
            if side.code <= 0 or side.out or changed(before, side.tree):
                raise Mismatch(f'{label} が、出力とファイルを残さずに止まっていない: 終了 {side.code}・{side.out!r:.200}・{changed(before, side.tree)}')
        if old.code != new.code:
            raise Mismatch(f'止まったときの終了値が違う: 旧 {old.code} / Rust {new.code}・{new.err!r:.300}')
        if step.either and new.err not in step.either:
            raise Mismatch(f'Rust の文が、旧版の出しうる文のどれでもない: {new.err!r:.300}')
        if step.calls:
            compare_calls(old.calls, new.calls)
        return
    if step.check == 'signal':
        if old.code != -signal.SIGINT or new.code != -signal.SIGINT:
            raise Mismatch('SIGINT で終わっていない: ' + (describe(old, new) or f'両方 {old.code}'))
        if old.out != new.out or normal_old(old.err) != new.err or new.err.rstrip(b'\n').split(b'\n')[-1] != b'KeyboardInterrupt':
            raise Mismatch('SIGINT の終わり方が違う: ' + describe(old, new))
    elif step.check == 'fatal':
        a, b = (THREAD.sub(b'Current thread <t>', side.err) for side in (old, new))
        if (old.code, old.out, a) != (new.code, new.out, b):
            raise Mismatch('起動の失敗の形が違う: ' + describe(old, new))
    elif step.check == 'texts':
        # 止まり方は同じで、文だけが違う。Rust の文は全体を固定で確かめる。
        if set(step.rust) != {'err'}:
            raise ValueError('文だけの差の、Rust の固定の期待の欄が違う')
        prefixes = [len(re.findall(rb'^ERROR: ', side.err, re.M)) for side in (old, new)]
        if old.code <= 0 or (old.code, old.out) != (new.code, new.out) or prefixes != [1, 1]:
            raise Mismatch('文のほかの結果が違う: ' + describe(old, new))
        if not re.fullmatch(step.rust['err'], new.err, re.S):
            raise Mismatch(f'Rust の文が固定の期待と違う: {new.err!r:.600}')
    elif (old.code, old.out, normal_old(old.err)) != (new.code, new.out, new.err):
        raise Mismatch(describe(old, new))
    trees = [{name: value[:2] if name in step.unstable else value for name, value in side.tree.items()} for side in (old, new)]
    if trees[0] != trees[1]:
        raise Mismatch(tree_difference(*trees))
    if old.log != new.log:
        raise Mismatch(f'差し込みの記録が違う: 旧 {old.log!r:.600} / Rust {new.log!r:.600}')
    if old.leftover != new.leftover:
        raise Mismatch(f'標準入力の残りが違う: 旧 {old.leftover!r:.200} / Rust {new.leftover!r:.200}')
    if step.calls:
        compare_calls(old.calls, new.calls)


def changed(before, after):
    """起動で変わったパス(作った・消えた・中身か権限が変わった)。"""
    return sorted(os.fsdecode(name) for name in set(before) | set(after) if before.get(name) != after.get(name))


def value_difference(old, new):
    """`after` の値の、違う欄だけ。"""
    if isinstance(old, dict) and isinstance(new, dict):
        return '; '.join(f'{key!r} の下 {value_difference(old.get(key), new.get(key))}' for key in sorted(set(old) | set(new), key=repr) if old.get(key) != new.get(key))
    return f'旧 {old!r:.500} / Rust {new!r:.500}'


def check_fixed(expected, new, before, after=False):
    """Rust だけの固定の期待。`exit`・`out`・`err`(正規表現の全体の一致)・`made`(変わったパス)の全部が要る。`after` を持つ件は、その値も要る。"""
    if set(expected) != {'exit', 'out', 'err', 'made'} | ({'after'} if after else set()):
        raise ValueError('Rust の固定の期待の欄が足りない')
    if new.code != expected['exit'] or not re.fullmatch(expected['out'], new.out, re.S) or not re.fullmatch(expected['err'], new.err, re.S):
        raise Mismatch(f'Rust が固定の期待と違う: 終了 {new.code}・標準出力 {new.out!r:.400}・標準エラー {new.err!r:.600}')
    if changed(before, new.tree) != sorted(expected['made']):
        raise Mismatch(f'Rust が変えたファイルが固定の期待と違う: {changed(before, new.tree)}')
    if after and new.after != expected['after']:
        raise Mismatch(f'Rust の、起動の後に調べた値が固定の期待と違う: {value_difference(expected["after"], new.after)}')


HEX64 = re.compile(r'[0-9a-f]{64}')


# 準備の `git add` が作るオブジェクトの名前。中身に作業場所のパスから作った値が入ることがあるので、固定の期待では伏せる。
OBJECT = re.compile(r'\.git/objects/[0-9a-f]{2}(/[0-9a-f]{38,62})?$')


def expectation(step, old, before, work):
    """旧版の結果の、固定の期待に置く形。作業場所のパスと sha256 は伏せる(機械で変わるため)。"""
    err = normal_old(old.err)
    if step.either:
        if err not in step.either:
            raise Mismatch(f'旧版の文が、出しうる文のどれでもない: {err!r:.300}')
        err = step.either[0]
    if step.first:
        head, quote, name = err.removesuffix(b"'\n").rpartition(b"'")
        left = [os.fsencode(item) for item in old.after['more']]
        if not (quote and err.endswith(b"'\n") and name in left):
            raise Mismatch(f'旧版の文の末尾の名前が、フォルダに残った名前 {left} のどれでもない: {err!r:.300}')
        err = head + quote + b"<first>'\n"
    text = err.decode('utf-8', 'backslashreplace').replace(str(work.root), '<w>').replace(str(work.slot.aux), '<aux>')
    text = HEX64.sub('<sha256>', THREAD.sub(b'Current thread <t>', text.encode()).decode())
    trace = old.trace or {}
    return {'exit': old.code, 'out': [HEX64.sub('<sha256>', line).replace(str(work.root), '<w>').replace(str(work.slot.aux), '<aux>')[:200]
                                      for line in old.out.decode('utf-8', 'backslashreplace').splitlines()][:12],
            'err': text[:600], 'type': trace.get('type'), 'line': trace.get('line'), 'fields': trace.get('fields') or [],
            'made': sorted({OBJECT.sub('.git/objects/<object>', name) for name in changed(before, old.tree)})}


# Mac では、道具と OS の文(strerror など)が違いうるので、文は照らさない。終了値・例外の型・旧版の行・違った欄は照らす。
PORTABLE = ('exit', 'type', 'line', 'fields')


def check_expectation(actual, wanted, index, own=False):
    """`own` は、Mac だけの期待(Mac で決めた欄だけを持ち、その全部を照らす)。"""
    if wanted is None:
        raise Mismatch(f'{index + 1} 回目の起動の、旧版の固定の期待が無い')
    for key in (wanted if IS_LINUX or own else PORTABLE):
        if actual[key] != wanted[key]:
            raise Mismatch(f'{index + 1} 回目の起動で、旧版の結果が固定の期待と違う: {key}: 実際 {actual[key]!r:.500}・期待 {wanted[key]!r:.500}')


ODD_NAME = b'na\xff\xfe'


def check_odd_name(slot):
    probe = os.fsencode(str(slot.aux)) + b'/' + ODD_NAME
    try:
        os.mkdir(probe)
    except OSError as error:
        if sys.platform == 'darwin' and error.errno in (errno.EILSEQ, errno.EINVAL):
            raise NotRun(f'UTF-8 でない名前の作成が errno {error.errno} で拒まれた') from None
        raise
    os.rmdir(probe)


# ---------------------------------------------------------------- 時点を決めない SIGINT

# 結果の種類。どちらかに当てはまらなければ不合格(2026-11-12 06:58 の決定: 回数は記録するだけで、合否を決めない)。
SIGNALED, FINISHED = '信号で終わった', '終わった後に届いた'
# 旧版だけの種類。初めの 2 つは Python の起動と終わりの処理の中で、旧版のスクリプトの外。
STARTING, DROPPED, LEFT = 'Python の起動の途中', 'Python が捨てた', '信号で終わり、一時ファイルが残った'
# 旧版の `open_directory` は、`os.close(fd)`(71 行)の直後・`fd = child`(72 行)の前に信号が届くと、後始末(75 行)が同じ番号を
# もう一度閉じる。その EBADF が KeyboardInterrupt を隠し、呼び出し側が GuardError にして終了 2 で止まる(R4V-1 の単位の判断。2026-12-28)。
TWICE = '二重に閉じて、信号が隠れた'
CLOSED_TWICE = re.compile(rb'ERROR: [^\n]*\[Errno 9\] Bad file descriptor\n')
RACES = {}


def race_kind(side, result, before, normal):
    """時点を決めない SIGINT の結果の種類。`normal` は、同じ版の、信号を送らない結果。"""
    names = [os.fsencode(name) for name in changed(before, result.tree)]
    temporary = [name for name in names if b'.review-guard-<hex24>' in name]
    for name in names:
        entry = result.tree.get(name)
        # 記録は、正しい中身の物だけ。start の記録は最後の名前へ直に書くので、書く前の空のファイルだけは残りうる(順序を決めた件と同じ)。
        empty = name == b'start/start.json' and entry is not None and entry[2] == b'' and entry[:2] == normal.tree[name][:2]
        if entry != normal.tree.get(name) and not empty and not (side == 'old' and name in temporary):
            raise Mismatch(f'SIGINT の後に、正しくない物が残った: {name!r}: {entry!r:.300}')
    done = result.out == normal.out and result.tree == normal.tree
    if result.code == 0 and done and result.err == normal.err:
        return FINISHED
    if result.code == -signal.SIGINT and normal.out.startswith(result.out):
        lines = result.err.rstrip(b'\n').split(b'\n')
        spoken = lines[-1] == b'KeyboardInterrupt' and HEADER in lines and (side == 'old' or result.err == HEADER + b'\nKeyboardInterrupt\n')
        # 文が無いのは、SIGINT の処理を入れる前(何もしていない)か、外した後(全部終わっている)だけ。
        if spoken or not result.err and (done or not result.out and not names):
            return LEFT if temporary else SIGNALED
    if side == 'old' and result.code == 0 and done and b'Exception ignored in' in result.err and b'KeyboardInterrupt' in result.err:
        return DROPPED
    if side == 'old' and result.code == 2 and not result.out and CLOSED_TWICE.fullmatch(result.err):
        return TWICE
    # 旧スクリプトに入る前の、Python の初期化と site の読み込み(終了 1。呼出履歴に旧スクリプトが無い)。
    if side == 'old' and result.code == 1 and not result.out and not names and b'KeyboardInterrupt' in result.err and os.fsencode(LEGACY.name) not in result.err:
        return STARTING
    raise Mismatch(f'SIGINT の結果が、認めた種類のどれでもない: 終了 {result.code}・{result.out!r:.200}・{result.err!r:.600}・{names!r:.300}')


def run_races(case, work, fixture):
    """起動から終わりまでを等分した時点で、`case.races` 回ずつ SIGINT を送る。"""
    slot, step = work.slot, case.steps[0]

    def fresh():
        remove(work.root)
        clone(slot.pristine, work.root)
    counts = {}
    for side in ('old', 'new'):
        actual = 'old' if fixture is None else side
        # 途中で切られた子が、片付けた後の記録用のファイルへ書かないように、記録は取らない。
        quiet = dataclasses.replace(step, env={'R4V_PROBE_LOG': None})
        fresh()
        before = mask_names(tree(work.root))
        begun = time.monotonic()
        normal = run_side(actual, quiet, work, fixture)
        length = time.monotonic() - begun
        if normal.code != 0 or not changed(before, normal.tree):
            raise Mismatch(f'{side}: SIGINT を送らない起動が、記録を作っていない: 終了 {normal.code}')
        kinds = counts[side] = {}
        for number in range(case.races):
            fresh()
            result = run_side(actual, dataclasses.replace(quiet, interrupt=length * number / case.races), work, fixture)
            try:
                kind = (case.kinds or race_kind)(actual, result, before, normal)
            except Mismatch as error:
                raise Mismatch(f'{side}: 時点を決めない SIGINT の {number + 1} 回目: {error}') from None
            kinds[kind] = kinds.get(kind, 0) + 1
    RACES[case.name] = counts


def cannot_go_on(side, results, error):
    """次の起動を組めなかったときの文。どちらの版かと、最後に終わった起動の終了値・出力を出す(#629)。"""
    text = {'old': '旧版', 'new': 'Rust'}.get(side, 'ふつうの配置の旧版') + f': {len(results) + 1} 回目の起動を組めない: {type(error).__name__}: {error}'
    if results:
        last = results[-1][1]
        out, err = (stream.decode('utf-8', 'backslashreplace') for stream in (last.out, last.err))
        text += f'。{len(results)} 回目の起動の結果: 終了 {last.code}・標準出力 {out!r:.3000}・標準エラー {err!r:.3000}'
    return text


def run_case(case, slot, fixture, expected, record=None, stats=None):
    """1 つの場面を、旧版・Rust の順に流して比べる。`record` があれば、旧版の期待を集める(照らさない)。"""
    work = slot.work
    if case.odd_names:
        check_odd_name(slot)
    slot.load(case.template)
    if case.setup is not None:
        case.setup(work)
    remove(slot.pristine)
    clone(work.root, slot.pristine)
    sides, broken = {}, None
    layout = any(step.layout for step in case.steps)
    if (layout or case.races or any(step.reach for step in case.steps)) and len(case.steps) != 1:
        raise ValueError('道具の無い配置と、短い上限に当たる子を決めた件と、時点を決めない SIGINT は、1 回の起動の場面だけで使う')

    def fresh():
        remove(work.root)
        clone(slot.pristine, work.root)
    for side in ('old', 'reference', 'new') if layout else ('old', 'new'):
        if side != 'old':
            fresh()
        results = []
        for step in case.steps:
            before = mask_names(tree(work.root)) if side == 'old' or step.check in ('differ', 'stops', 'awaiting', 'layout') else None
            try:
                result = run_reaching('old' if side == 'new' and (fixture is None or step.new_by == 'old') else side, step, work, fixture, fresh)
            except (OSError, ValueError, KeyError) as error:
                # 前の起動が記録を作らず、次の起動を組めないとき。前の起動の違いを先に示す(下で、終わった起動だけを比べる)。
                broken = Mismatch(cannot_go_on(side, results, error))
                if side != 'new' or not results:
                    raise broken from error
                break
            if side == 'old' and step.inspect is not None:
                step.inspect(work, result)
            results.append((before, result))
        sides[side] = results
    actual = [expectation(step, old, before, work) for step, (before, old) in zip(case.steps, sides['old'])]
    if layout:
        # ふつうの配置の旧版の結果も、固定の期待に置く。
        actual += [expectation(step, result, before, work) for step, (before, result) in zip(case.steps, sides['reference'])]
    if record is not None:
        record[case.name] = actual
    else:
        wanted = case.wanted or expected.get(case.name) or []
        if len(wanted) != len(actual):
            raise Mismatch(f'旧版の固定の期待の数が違う: 実際 {len(actual)}・期待 {len(wanted)}')
        for index, item in enumerate(actual):
            try:
                check_expectation(item, wanted[index], index, own=case.wanted is not None)
            except Mismatch as error:
                # 期待が違ったときに、1 回の実行だけで判断できるように、両版の全部を出す(2 つ目の期待は、ふつうの配置の旧版)。
                old = sides['old'][index] if index < len(case.steps) else sides['reference'][index - len(case.steps)]
                new = sides['new'][index % len(case.steps)] if index % len(case.steps) < len(sides['new']) else (None, None)
                raise Mismatch(f'{error}。例外 {item["type"]}・{item["line"]} 行・変わった物 {item["made"]!r:.300}。{outputs(old[1], new[1])}') from None
    for index, step in enumerate(case.steps):
        if index == len(sides['new']):
            raise broken
        (_, old), (before, new) = sides['old'][index], sides['new'][index]
        try:
            check_sigchld(step, old, new) if fixture is not None and step.new_by != 'old' else None
            if step.check == 'layout':
                reference = sides['reference'][index][1]
                compare_layout(step, old, reference if fixture is None else new, dataclasses.replace(reference, err=normal_old(reference.err)), before)
            elif fixture is None or step.new_by == 'old':
                compare(dataclasses.replace(step, check='same') if step.check in ('differ', 'texts', 'awaiting') else step, old, dataclasses.replace(new, err=normal_old(new.err)), before)
            else:
                compare(step, old, new, before)
            if case.hidden is not None:
                for secret in case.hidden(work):
                    for result in (old, new):
                        if secret in result.out or secret in result.err:
                            raise Mismatch('出してはいけない値が、標準出力か標準エラーに出た')
        except Mismatch as error:
            details = [record_difference(old.tree, new.tree)] if step.check in ('same', 'texts') else []
            if case.mac is not None and not IS_LINUX:
                details.append(outputs(old, new))
            raise Mismatch('。'.join([f'{index + 1} 回目の起動: {error}', *filter(None, details)])) from None
        if stats is not None:
            stats.append((case.name, index, old, new))
    if case.races and record is None:
        run_races(case, work, fixture)
    return actual


# ---------------------------------------------------------------- 差し込みの組み立て

def point(site, phase, n, *actions, subject=None, id=None):
    item = {'id': id or f'{site}/{phase}/{n}', 'site': site, 'phase': phase, 'n': n, 'actions': [encode(a) for a in actions]}
    if subject is not None:
        item['subject'] = encode(subject)
    return item


def act(kind, path=None, **fields):
    item = {'action': kind, **fields}
    if path is not None:
        item['path'] = str(path)
    if 'data' in item:
        data = item.pop('data')
        item['data_hex'] = (data if isinstance(data, bytes) else data.encode()).hex()
    if 'to' in item:
        item['to'] = str(item['to'])
    return item


def apply(actions):
    for action in actions:
        inject_actions.perform(encode(action))


class temporary_base(contextlib.AbstractContextManager):
    """比較の置き場。名前の乱数は、数字だけの 8 桁にする(#629)。

    旧版は、作業場所の絶対パスも除外の式に当てる。`tempfile` の乱数は英字を含むので、`C-patterns` の `a{2,}` のような式に、まれに当たる。"""

    def __init__(self, parent=None):
        while True:
            self.name = os.path.join(parent or tempfile.gettempdir(), f'r4v-{random.SystemRandom().randrange(10 ** 8):08d}')
            try:
                os.mkdir(self.name, 0o700)
                return
            except FileExistsError:
                pass

    def cleanup(self):
        remove(self.name)

    def __enter__(self):
        return self.name

    def __exit__(self, *unused):
        self.cleanup()
