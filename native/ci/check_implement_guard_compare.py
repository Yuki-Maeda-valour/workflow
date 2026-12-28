#!/usr/bin/env python3
"""S3I-C専用比較。旧版 implement-guard.sh(sha256 42f34a93…)の config-check の全部と、compare の hooks と config の
照合(check_hooks_config が戻る所)までを変えずに流し、検査専用入口 implement_guard_contract と比べる。

- 1 つの配置で、旧版と Rust の take を続けて流して記録 O と R を作り、変更を 1 回だけ当て、写さずに 4 通り
  (旧版と Rust の記録 × 旧版と Rust の読み手)を 2 つのサブコマンドで読む(写すとフォルダの番号が変わり、
  それだけで config-changed になるため)。
- 毎回比べるもの: 終了値・stdout・stderr・git の列(順・回数・argv・環境の集合・cwd・fd・信号・umask)・記録の
  バイト(`.work-*` が残らないことを含む)・元のリポジトリと HOME の前後。Rust は cp を起動しない。
- compare で Rust が境界の印(終了値 99)を返したら、旧版の「境界まで」と比べる。境界は、旧版が元のリポジトリへ
  最初の git を起動する所。観測器がそこで旧版を止め、それまでの stderr と git の列を読んでから、最後まで流して
  REASON を読む。Rust が違いを見落としたとき(旧版の REASON が照合の失敗)は不合格。
- 旧版が GIT_SKIPPED=yes を出した件は、群 G として全部数える(git 0 回。Linux では strace で Rust の execve が
  最初の 1 回だけ)。件数は、比較器の中の固定と照らす。
- 部品(起動器・観測器・配置・正規化・群ごとの後始末)は、S3I-B の比較器(check_implement_guard_take.py)の物を使う。
- 範囲: full(Linux。全部の群)・mac(群 J)・signed(署名後の実行物。群 J の名前つきの 5 件と、記録を読む 2 件)。
"""
import argparse
import dataclasses
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
import unicodedata
import unittest
from concurrent.futures import ThreadPoolExecutor

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / 'implement_guard_compare_fixtures'


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


T = load(HERE / 'check_implement_guard_take.py', 'check_implement_guard_take_s3ib')
A = T.A
OBS = T.OBS
Mismatch = T.Mismatch
OLD = T.OLD
LINUX = T.LINUX
SYSTEM = T.SYSTEM
BOUNDARY = 99
BOUNDARY_LINE = 'ERROR [s3i-c-boundary] compare の取り直しと判定は S3I-C2 で移す\n'.encode()
SUBS = ('config-check', 'compare')
JOBS = 4                    # 同時に流す件の数(CI の機械の CPU の数)
REQUIRE_STRACE = False
OLD_READER = False          # 開発用: Rust の読み手の代わりに旧版を使う(比較器だけを固めるとき。終了値 3)

# 照合の失敗の REASON。旧版がこのどれかで止まったのに Rust が 99 なら、Rust が違いを見落とした。
CHECK_REASONS = ('hooks-changed', 'config-changed', 'config-origin-missing', 'manifest-digest', 'snapshot-digest',
                 'state-missing')


# ---- 1 回の読み ----

@dataclasses.dataclass
class Record:
    """take の記録(どちらの take が作ったか・フォルダ・2 つのダイジェスト)。"""
    side: str
    state: str
    man: str
    snap: str


@dataclasses.dataclass
class Read:
    run: object                 # T.Run
    launches: list              # 比べる形にした git の列
    copies: int                 # cp の起動の数
    border: object = None       # Border(旧版を境界で止めたとき)
    text: tuple = ()            # 比べる形にした (stdout, stderr)

    @property
    def result(self):
        return self.run.result


@dataclasses.dataclass
class Border:
    """旧版が元のリポジトリへ最初の git を起動した時点の stderr と、それまでの git の数。"""
    stderr: bytes
    before: int


class Watch:
    """git と cp の観測器の組。番号を別々に数える(Rust は cp を起動しないので、git の番号だけを比べる)。"""

    def __init__(self, directory, fake_git='', git=''):
        directory = Path(directory)
        real = {'git': git} if git else {}
        if fake_git:
            directory.mkdir(parents=True, exist_ok=True)
            path = directory / 'fakegit'
            path.write_text(fake_git.replace('{real}', OBS.real_tool('git')))
            path.chmod(0o755)
            real['git'] = str(path)
        self.git = OBS.Observer(directory / 'g', tools=('git',), real=real)
        self.cp = OBS.Observer(directory / 'c', tools=('cp',))
        self.path = [str(self.git.bin), str(self.cp.bin)]

    def reset(self):
        self.git.reset()
        self.cp.reset()

    def stop_at(self, *numbers):
        self.git.stop_at(*numbers)

    def records(self):
        return self.git.records()

    def copies(self):
        return self.cp.records()


BAD_HEAD = b'zzz'
WORK = re.compile(rb'\.work-[A-Za-z0-9]{6}')


def mask_work(value):
    return WORK.sub(b'.work-<name>', value) if isinstance(value, bytes) else value


def mask_record(record):
    """観測器の 1 回の記録の `.work-` の名前(実行ごとに変わる)を伏せる。take の `.work` と同じ字面にして、S3I-B の
    起動の場所の表に当てる(隔離した置き場への git だけを比べるので、どれも表に在る)。"""
    def mask_work(value):
        return WORK.sub(b'.work', value) if isinstance(value, bytes) else value
    out = dict(record)
    out['argv'] = [mask_work(a) for a in record['argv']]
    out['env'] = [mask_work(e) for e in record['env']]
    if BAD_HEAD in record['argv']:      # 記録の HEAD を 16 進でない値にした件。表の形に合わせ、元の値は環境の欄に残す
        out['argv'] = [b'1' * 40 if a == BAD_HEAD else a for a in out['argv']]
        out['env'].append(b'<HEAD>=' + BAD_HEAD)
    out['cwd'] = mask_work(record.get('cwd') or b'')
    out['fds'] = {k: dict(v, target=mask_work(v['target'])) for k, v in record['fds'].items()}
    return out


def isolated(record):
    """隔離した置き場(記録の `.work-*` の下の GIT_DIR)に対する git か。元のリポジトリへの git なら偽。"""
    return b'/.work-' in OBS.env_map(record).get(b'GIT_DIR', b'')


def reader_argv(sub, world, record):
    argv = [sub, '--cwd', str(world.cwd), '--state', record.state, '--manifest-sha256', record.man,
            '--snapshot-sha256', record.snap]
    return argv + (['--run-rc', '0'] if sub == 'compare' else [])


def take(world, watch, legacy, env):
    """1 回の take を記録にする。"""
    run = T.run_take(world, legacy, watch, env_entries=env)
    if run.result.code != 0 or not run.state:
        raise Mismatch(f'{"旧版" if legacy else "Rust"}の take が失敗した({run.result.code}): {readable(run.result.stderr)}')
    fields = T.stdout_fields(run.result)
    return Record('O' if legacy else 'R', run.state, fields[b'MANIFEST_SHA256'].decode(),
                  fields[b'SNAPSHOT_SHA256'].decode()), run


def readable(data):
    """失敗の文に入れる出力。文字として読める形で、切らずに出す(文字でないバイトは \\x.. で書く)。"""
    text = data.decode('utf-8', 'backslashreplace') if isinstance(data, bytes) else str(data)
    return '\n    | ' + text.rstrip('\n').replace('\n', '\n    | ') if text else '(空)'


def reseal(record):
    """記録を書き換えた後に、2 つのダイジェストを合わせ直す。"""
    record.man = A.sha256_file(Path(record.state) / 'manifest.tsv')
    record.snap = A.snapshot_digest(record.state)


def read_once(world, watch, record, legacy, sub, env, *, stop=None, during=None, stop_at=(), **kw):
    """記録 record を 1 回読む。stop(番号)を渡すと、その番号の git の起動で止めて境界までを控えてから放す。"""
    border_box = []

    def hold(process):
        if during is not None:
            during(process)
        if stop is None:
            return
        deadline = time.monotonic() + 100
        try:
            while watch.git.stopped(stop) is None:
                if process.poll() is not None:
                    return
                if time.monotonic() > deadline:
                    raise Mismatch(f'旧版が {stop} 番目の git に届かない')
                time.sleep(0.003)
            # 止まった git は前景の子で、旧版の bash はその終わりを待っている。stderr は書き終わっている。
            border_box.append(Border((world.base / 'out-old-2').read_bytes(), stop - 1))
        finally:
            watch.git.release(stop)
    if stop is not None:
        kw['stderr'] = 'file'
        stop_at = (*stop_at, stop)
    run = T.run_take(world, legacy, watch, env_entries=env, argv=reader_argv(sub, world, record), during=hold,
                     stop_at=stop_at, **kw)
    run.state = record.state
    records = watch.records()
    border = border_box[0] if border_box else None
    kept = records[:border.before] if border else records
    if border:
        # 境界の起動が元のリポジトリへの最初の git で、その前は全部、隔離した置き場への git であること
        at = next((r for r in records if r['seq'] == stop), None)
        if at is None or isolated(at) or not all(isolated(r) for r in kept):
            raise Mismatch(f'旧版の {stop} 番目の git が、元のリポジトリへの最初の git でない: '
                           f'{[(r["argv"][-3:], isolated(r)) for r in records[:stop]]}')
        result = dataclasses.replace(run.result, stderr=border.stderr)
        border.stderr = scrub(A.normalize(result, True).stderr, record)
    launches, _ = T.normalize_launches([mask_record(r) for r in kept], run, world)
    out, err = T.text_of(run.result, run)
    read = Read(run, launches, len(watch.copies()), border, (mask_work(out), mask_work(err)))
    read.records = records
    return read


def scrub(data, record):
    return mask_work(data.replace(os.fsencode(os.path.basename(record.state)), b'<guard>'))


# ---- 旧版の結果の名前 ----

def fields_of(result):
    return dict(line.split(b'=', 1) for line in result.stdout.splitlines() if b'=' in line)


def verdict(read, sub):
    """旧版の結果の短い名前: same・<REASON>/<GIT_SKIPPED>・border(照合は同じ)・rc <数>。"""
    result = read.result
    fields = fields_of(result)
    if sub == 'config-check' and result.code == 0 and result.stdout == b'CONFIG=same\nGIT_SKIPPED=no\n':
        return 'same'
    reason = fields.get(b'REASON', b'').decode()
    if sub == 'compare' and reason not in CHECK_REASONS and b'RESULT' in fields:
        real = [r for r in read.records if not isolated(r)]
        return 'border' if real else ('border0' if reason == 'retake-failed' else f'{reason}/git 0 回')
    if result.code == 33 and reason:
        return f'{reason}/{fields.get(b"GIT_SKIPPED", b"-").decode()}'
    return f'rc {result.code}'


# ---- ケース ----

@dataclasses.dataclass
class Case:
    group: str
    label: str
    build: object                   # Path → World
    want: tuple                     # 旧版の結果の名前(config-check, compare)。None は決めない
    change: object = None           # World → None(2 つの take の後に 1 回だけ当てる)
    edit: object = None             # (記録のフォルダ, World) → None(O と R の両方へ同じ書き換えを当てる)
    env: dict = dataclasses.field(default_factory=dict)      # take と読み手の両方に渡す変数
    read_env: dict = dataclasses.field(default_factory=dict)  # 読み手だけに渡す変数
    drop: tuple = ()
    read_drop: tuple = ()
    subs: tuple = SUBS
    kw: dict = dataclasses.field(default_factory=dict)        # 読み手の起動(stdout・stderr・preexec・wrapper)
    border_text: bytes = b''        # border0 の件で、境界の後に出る文(ERROR [retake-failed] の行より前)
    fake_git: str = ''
    seal: bool = True               # 記録を書き換えた後に、2 つのダイジェストを合わせ直す
    old_reason: str = ''            # 旧版の compare を最後まで流したときの REASON(境界の後の、狙った止まり方)


@dataclasses.dataclass
class Outcome:
    reads: int = 0                  # 旧版と Rust の読み手を比べた組の数
    cases: int = 0
    skipped: dict = dataclasses.field(default_factory=lambda: {s: 0 for s in SUBS})   # GIT_SKIPPED=yes の件(組の数)
    traced: int = 0
    failures: list = dataclasses.field(default_factory=list)
    not_run: list = dataclasses.field(default_factory=list)
    seconds: float = 0.0
    verdicts: list = dataclasses.field(default_factory=list)

    def add(self, other):
        self.reads += other.reads
        self.cases += other.cases
        self.traced += other.traced
        for sub in SUBS:
            self.skipped[sub] += other.skipped[sub]
        self.failures += other.failures
        self.not_run += other.not_run
        self.verdicts += other.verdicts


def repository(world):
    """元のリポジトリ(記録・HOME・観測器を除く、配置の中の全部の物)の種類・mode・中身と、objects の名前の集合。"""
    out, objects = {}, set()
    for current, dirs, files in os.walk(world.base):
        if Path(current) == world.base:
            dirs[:] = [d for d in dirs if d not in ('state', 'home', 'watch')]
            files = [f for f in files if not f.startswith('out-')]
        for name in dirs + files:
            full = os.path.join(current, name)
            key = os.path.relpath(full, world.base)
            try:
                info = os.lstat(full)
            except PermissionError:         # 読めるが x の無いフォルダの中の名前
                out[key] = 'unstatable'
                continue
            mode = stat.S_IMODE(info.st_mode)
            if '/objects/' in '/' + key + '/':
                objects.add((key, mode))
                continue
            data = b''
            if stat.S_ISLNK(info.st_mode):
                data = os.fsencode(os.readlink(full))
            elif stat.S_ISREG(info.st_mode):
                try:
                    data = hashlib.sha256(Path(full).read_bytes()).digest()
                except PermissionError:
                    data = b'<unreadable>'
            out[key] = (stat.S_IFMT(info.st_mode), mode, info.st_ino, data)
    return out, objects


def surroundings(world, records):
    """読み手が変えてはならない物: 記録(名前・種類・mode・中身)・元のリポジトリ(objects は別)・HOME・
    置き場に在る物の名前。"""
    repo, objects = repository(world)
    trees = {}
    for record in records:
        trees[record.side] = T.record_tree(record.state, False)
        mark = T.mark_path(record.state)
        trees[record.side + '-mark'] = Path(mark).read_bytes() if os.path.lexists(mark) else None
    places = sorted(os.listdir(os.path.dirname(records[0].state)))
    return {'元のリポジトリ': repo, '記録': trees, 'HOME': T.record_tree(str(world.home), False), '置き場': places}, objects


def check_surroundings(before, after, who, objects=True):
    for name, value in before[0].items():
        if after[0][name] != value:
            now = after[0][name]
            keys = sorted((k for k in set(value) | set(now) if value.get(k) != now.get(k)), key=repr)[:5] \
                if isinstance(value, dict) else [value, now]
            raise Mismatch(f'{who}が{name}を変えた: {A.clip(repr(keys))}')
    if objects and before[1] != after[1]:
        raise Mismatch(f'{who}が objects を変えた')


def compare_launches(old, new, problems):
    for index in range(max(len(old), len(new))):
        a = old[index] if index < len(old) else None
        b = new[index] if index < len(new) else None
        if a == b:
            continue
        if a is None or b is None:
            problems.append(f'git {index + 1} 回目: 旧版 {a and a["argv"][-3:]} / Rust {b and b["argv"][-3:]}')
            continue
        for key in a:
            if a[key] == b[key]:
                continue
            if key == 'env':
                sa, sb = set(a['env']), set(b['env'])
                problems.append(f'git {index + 1} 回目 {a["argv"][-2:]} の環境: 旧版だけ {sorted(sa - sb)[:6]} / '
                                f'Rust だけ {sorted(sb - sa)[:6]}')
            else:
                problems.append(f'git {index + 1} 回目 {a["argv"][-2:]} の {key}: 旧版 {a[key]} / Rust {b[key]}')


def without_boundary(stderr):
    """境界の印の 1 行(最後の行)を除いた stderr。"""
    if not stderr.endswith(BOUNDARY_LINE) or stderr.count(BOUNDARY_LINE) != 1:
        raise Mismatch(f'境界の印の行が最後に 1 つだけ無い: {stderr[-300:]!r}')
    return stderr[:-len(BOUNDARY_LINE)]


def judge_boundary(old, new, border_text, problems):
    """compare で Rust が 99 のとき。旧版が照合を通ったこと(6 つの REASON のどれでもない)と、境界までの stderr と
    git の列が同じことを確かめる。"""
    if new.result.stdout:
        problems.append(f'境界で止まった Rust が stdout に書いた: {new.result.stdout!r}')
    fields = fields_of(old.result)
    reason = fields.get(b'REASON', b'').decode()
    if reason in CHECK_REASONS:
        problems.append(f'旧版は {reason} で止まったのに、Rust が境界の印を返した(違いの見落とし)')
        return
    if b'RESULT' not in fields:
        problems.append(f'旧版が RESULT を出さずに終わったのに({old.result.code})、Rust が境界の印を返した: '
                        f'{old.result.stderr[:200]!r}')
        return
    if old.border is not None:
        want = old.border.stderr
    else:
        real = [r for r in old.records if not isolated(r)]
        if real or reason != 'retake-failed':
            problems.append(f'Rust の 99 が正しいと言えない(旧版の REASON {reason!r}・元のリポジトリへの git '
                            f'{len(real)} 回・止まった所 無し)')
            return
        lines = old.text[1].splitlines(keepends=True)
        if not lines or not lines[-1].startswith(b'ERROR [retake-failed] '):
            problems.append(f'旧版の最後の行が retake-failed でない: {old.text[1][-300:]!r}')
            return
        want = b''.join(lines[:-1])
        if not want.endswith(border_text):
            problems.append(f'境界の後の文が固定期待と違う: {want!r}')
            return
        want = want[:len(want) - len(border_text)]
    got = without_boundary(new.text[1])
    if got != want:
        problems.append(f'境界までの stderr: 旧版 {want!r} / Rust {got!r}')
    compare_launches(old.launches, new.launches, problems)


def judge_old_reason(old, want, problems):
    """境界の後も流した旧版の REASON が、件の狙いのとおりであること(境界までの比べだけでは分からない)。"""
    reason = fields_of(old.result).get(b'REASON', b'').decode()
    if reason != want:
        problems.append(f'旧版の REASON が狙いと違う(狙い {want} / 今 {reason!r})')


def judge_pair(old, new, sub, case, problems):
    """同じ記録を同じ引数で読んだ旧版と Rust。"""
    if new.copies and not OLD_READER:
        problems.append(f'Rust が cp を {new.copies} 回起動した')
    if sub == 'compare' and new.result.code == BOUNDARY:
        judge_boundary(old, new, case.border_text, problems)
        return
    if new.result.code == BOUNDARY:
        problems.append('config-check が境界の印を返した')
    if old.result.code != new.result.code:
        problems.append(f'終了値: 旧版 {old.result.code} / Rust {new.result.code}')
    for name, a, b in zip(('stdout', 'stderr'), old.text, new.text):
        if a != b:
            problems.append(f'{name}: 旧版 {A.clip(a)} / Rust {A.clip(b)}')
    compare_launches(old.launches, new.launches, problems)


def judge_records(reads, sub, problems):
    """記録 O と R を同じ読み手で読んだ結果が同じこと。"""
    for legacy in (True, False):
        o, r = reads['O', legacy], reads['R', legacy]
        who = '旧版' if legacy else 'Rust'
        if (o.result.code, o.text) != (r.result.code, r.text):
            problems.append(f'{who}の {sub} が、旧版の記録と Rust の記録で違う: {A.clip((o.result.code, o.text))} / '
                            f'{A.clip((r.result.code, r.text))}')
        if [x['argv'] for x in o.launches] != [x['argv'] for x in r.launches]:
            problems.append(f'{who}の {sub} の git の列が、旧版の記録と Rust の記録で違う')


def trace_reader(world, record, sub, env, expected, trace):
    """strace で Rust の execve を数える。最初の 1 回(Rust の入口)だけで、結果が strace の無いときと同じこと。"""
    strace = shutil.which('strace')
    args = [b'-f', b'-qq', b'-e', b'trace=execve,execveat', b'-o', os.fsencode(trace), os.fsencode(str(T.FIXTURE))]
    args += [os.fsencode(a) for a in reader_argv(sub, world, record)]
    result = A.launch(strace, 'strace', args, env, cwd=str(world.cwd), base=str(world.base), timeout=120, label='strace')
    text = trace.read_bytes()
    trace.unlink()
    calls = re.findall(rb'execve(?:at)?\(', text)
    first = re.search(rb'execve\("([^"]*)"', text)
    if len(calls) != 1 or first is None or first.group(1) != os.fsencode(str(T.FIXTURE)):
        raise Mismatch(f'strace: Rust の execve が最初の 1 回だけでない({len(calls)} 回): {text[:500]!r}')
    if (result.code, mask_work(result.stdout), mask_work(result.stderr)) != \
            (expected.result.code, mask_work(expected.result.stdout), mask_work(expected.result.stderr)):
        raise Mismatch(f'strace の下の Rust の結果が違う: {result.code} {result.stderr[:200]!r}')


def read_pair(world, watch, record, sub, env, case):
    """Rust を先に読み、99 なら旧版を境界で止める番号を決めてから旧版を読む。(旧版, Rust)。"""
    new = read_once(world, watch, record, OLD_READER, sub, env, **case.kw)
    stop = None
    if sub == 'compare' and new.result.code == BOUNDARY:
        stop = len(new.records) + 1
    old = read_once(world, watch, record, True, sub, env, stop=stop, **case.kw)
    return old, new


def prepare(case, base, watch):
    """配置・2 つの take・記録の書き換え・変更。(配置, 記録の一覧, 読み手の環境)を返す。"""
    world = case.build(base / 'w')
    world.path_prefix = watch.path + world.path_prefix
    env = T.side_env(world, case.env, case.drop)
    records, runs = [], []
    for legacy in (True, False):
        record, run = take(world, watch, legacy, env)
        records.append(record)
        runs.append(run)
    if runs[0].tree != runs[1].tree:
        raise Mismatch('旧版の take と Rust の take の記録が違う(S3I-B の比較器で調べる)')
    if case.edit is not None:
        for record in records:
            case.edit(Path(record.state), world)
            if case.seal:
                reseal(record)
    if case.change is not None:
        case.change(world)
    return world, records, T.side_env(world, {**case.env, **case.read_env}, case.drop + case.read_drop)


def run_quad(case, base, watch, outcome):
    if case.fake_git:
        watch = Watch(base / 'watch', case.fake_git)
    world, records, env = prepare(case, base, watch)
    before = surroundings(world, records)
    problems = []
    names = []
    for index, sub in enumerate(SUBS):
        if sub not in case.subs:
            names.append(None)
            continue
        reads = {}
        for record in records:
            old, new = read_pair(world, watch, record, sub, env, case)
            reads[record.side, True], reads[record.side, False] = old, new
            # 旧版の compare は、境界の後の write-tree で objects を足しうる(ほかは変えない)
            after = surroundings(world, records)
            check_surroundings(before, after, f'{sub}(記録 {record.side})', objects=sub == 'config-check')
            before = after
            found = []
            judge_pair(old, new, sub, case, found)
            if sub == 'compare' and case.old_reason:
                judge_old_reason(old, case.old_reason, found)
            problems += [f'{sub}(記録 {record.side}): {p}' for p in found]
            outcome.reads += 1
            if fields_of(old.result).get(b'GIT_SKIPPED') == b'yes':
                outcome.skipped[sub] += 1
                for who, read in (('旧版', old), ('Rust', new)):
                    if read.records:
                        problems.append(f'{sub}(記録 {record.side}): GIT_SKIPPED=yes なのに{who}が git を '
                                        f'{len(read.records)} 回起動した')
        found = []
        judge_records(reads, sub, found)
        problems += found
        name = verdict(reads['O', True], sub)
        names.append(name)
        if case.want[index] is not None and name != case.want[index]:
            problems.append(f'{sub}: 旧版の結果が狙いと違う(狙い {case.want[index]} / 今 {name}): '
                            f'{reads["O", True].result.stderr[-200:]!r}')
        if name.endswith('/yes') and not case.kw and T.strace_works() and not OLD_READER:
            trace_reader(world, records[1], sub, env, reads['R', False], base / 'trace')
            outcome.traced += 1
    outcome.verdicts.append((case.group, case.label, tuple(names)))
    if problems:
        raise Mismatch('; '.join(problems[:10]))
    outcome.cases += 1


_LOCAL = threading.local()
_NUMBER = threading.Lock()
_COUNT = [0]


def next_number():
    with _NUMBER:
        _COUNT[0] += 1
        return _COUNT[0]


def worker_watch(root):
    """スレッドごとに 1 組の観測器(組むのは最初の 1 回だけ)。"""
    if getattr(_LOCAL, 'root', None) != root:
        _LOCAL.root = root
        _LOCAL.watch = Watch(Path(root) / f'watch-{next_number()}')
    return _LOCAL.watch


def run_one(case, root, runner=None):
    outcome = Outcome()
    base = Path(root) / f'c{next_number():04d}'      # 幅をそろえる(パスの長さで予算の数が変わらない)
    base.mkdir(parents=True)
    started = time.monotonic()
    try:
        (runner or run_quad)(case, base, worker_watch(root), outcome)
    except Exception as error:  # noqa: BLE001 - 1 件の失敗で残りを止めない。
        outcome.failures.append(f'{case.group}/{case.label}: {type(error).__name__}: {error}')
    finally:
        outcome.seconds = time.monotonic() - started
        A.make_writable(base)
        shutil.rmtree(base, ignore_errors=True)
    return outcome


# ---- 変更と書き換えの部品 ----

def append(rel, data):
    """配置の中のファイルの末尾に足す(rel は配置の根からの相対パス。data の {base} は根に置き換える)。"""
    def change(world):
        path = world.base / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, 'ab') as f:
            f.write(data.replace(b'{base}', os.fsencode(str(world.base))))
    return change


def write(rel, data, mode=None):
    def change(world):
        path = world.base / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.replace(b'{base}', os.fsencode(str(world.base))))
        if mode is not None:
            path.chmod(mode)
    return change


def remove(rel):
    def change(world):
        path = world.base / rel
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
    return change


def chmod(rel, mode):
    return lambda world: (world.base / rel).chmod(mode)


def replace_same(rel):
    """同じ中身の新しいファイルに置き換える(番号だけが変わる)。古い実体は残し、番号の使い回しを防ぐ。"""
    def change(world):
        path = world.base / rel
        data, mode = path.read_bytes(), stat.S_IMODE(path.stat().st_mode)
        path.rename(path.with_name(path.name + '.old'))
        path.write_bytes(data)
        path.chmod(mode)
    return change


def replace_dir(rel):
    """同じ中身の新しいフォルダに置き換える(フォルダの番号だけが変わる)。"""
    def change(world):
        path = world.base / rel
        old = path.with_name(path.name + '.old')
        path.rename(old)
        shutil.copytree(old, path, symlinks=True)
    return change


def link(rel, target):
    def change(world):
        path = world.base / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if os.path.lexists(path):
            remove(rel)(world)
        path.symlink_to(target.replace('{base}', str(world.base)))
    return change


def mkdir(rel):
    return lambda world: (world.base / rel).mkdir(parents=True)


def set_env(**values):
    def change(world):
        world.env.update({k: v.replace('{base}', str(world.base)) for k, v in values.items()})
    return change


def run_git(*args, cwd='repo', data=None):
    def change(world):
        full = dict(os.environ, HOME=str(world.base / 'nohome'), **T.GIT_ENV)
        done = subprocess.run(['git', *[a.replace('{base}', str(world.base)) for a in args]],
                              cwd=world.base / cwd, capture_output=True, env=full, input=data)
        if done.returncode:
            raise AssertionError(f'変更の git {args} が失敗した: {done.stderr.decode(errors="replace")}')
        return done.stdout
    return change


def both(*changes):
    def change(world):
        for item in changes:
            item(world)
    return change


def index_blob(path, data, cwd='repo'):
    """作業ツリーに触れずに、index のファイルの中身だけを変える。"""
    def change(world):
        oid = run_git('hash-object', '-w', '--stdin', cwd=cwd, data=data)(world).decode().strip()
        run_git('update-index', '--add', '--cacheinfo', f'100644,{oid},{path}', cwd=cwd)(world)
    return change


# ---- 配置(S3I-B の配置に足す物) ----

def with_change(build, *changes):
    return T.with_change(build, both(*changes))


CONFIG_ADD = b'[core]\n\tabbrev = 21\n'
HOOK = b'#!/bin/sh\nexit 0\n'
SUBMODULE_TEXT = b'[submodule "sub"]\n\tpath = sub\n\turl = ../subsrc\n'


def layout_hooks_file(base):
    """hooks の置き場に、ファイル・リンク・下のフォルダを 1 つずつ置く。"""
    world = T.new_world(base)
    hooks = world.repo / '.git/hooks'
    if hooks.exists():
        shutil.rmtree(hooks)
    (hooks / 'sub').mkdir(parents=True)
    (hooks / 'pre-commit').write_bytes(HOOK)
    (hooks / 'pre-commit').chmod(0o755)
    (hooks / 'link').symlink_to('pre-commit')
    (hooks / 'sub/x').write_bytes(b'x')
    return world


layout_hooks_linked = with_change(layout_hooks_file, lambda w: (w.repo / '.git/hooks').rename(w.base / 'realhooks'),
                                  link('repo/.git/hooks', '{base}/realhooks'))
layout_no_hooks = with_change(T.layout_clean, lambda w: shutil.rmtree(w.repo / '.git/hooks', ignore_errors=True))
layout_module_in_index = with_change(T.layout_submodule, remove('repo/.gitmodules'))
layout_module_in_head = with_change(T.layout_submodule, remove('repo/.gitmodules'),
                                    run_git('rm', '-q', '--cached', '.gitmodules'))
layout_system = T.with_files(T.layout_clean, {'system.cfg': b'[core]\n\tabbrev = 16\n'},
                             env={'GIT_CONFIG_SYSTEM': '{base}/system.cfg'})
layout_global = T.with_files(T.layout_clean, {'global.cfg': b'[core]\n\tabbrev = 16\n'},
                             env={'GIT_CONFIG_GLOBAL': '{base}/global.cfg'})


def layout_sha256(base):
    """オブジェクトの形式が sha256 のリポジトリ。"""
    world = T.new_world(base)
    shutil.rmtree(world.repo / '.git')
    T.git(world.repo, 'init', '-q', '-b', 'main', '--object-format=sha256')
    T.git(world.repo, 'add', 'a.txt')
    T.git(world.repo, 'commit', '-q', '-m', 'one')
    return world


def layout_reftable(base):
    """参照の形式が reftable のリポジトリ(git 2.45 以上)。"""
    world = T.new_world(base)
    shutil.rmtree(world.repo / '.git')
    T.git(world.repo, 'init', '-q', '-b', 'main', '--ref-format=reftable')
    T.git(world.repo, 'add', 'a.txt')
    T.git(world.repo, 'commit', '-q', '-m', 'one')
    return world


def layout_onbranch(size):
    """`onbranch:big` のときだけ、size バイトの include 先を読む設定。"""
    def build(base):
        world = T.new_world(base)
        (world.base / 'big.cfg').write_bytes(b'#' + b'x' * (size - 2) + b'\n')
        append('repo/.git/config', b'[includeIf "onbranch:big"]\n\tpath = {base}/big.cfg\n')(world)
        T.git(world.repo, 'branch', 'big')
        return world
    return build


def git_version():
    text = subprocess.run(['git', 'version'], capture_output=True, text=True).stdout
    found = re.search(r'(\d+)\.(\d+)', text)
    return (int(found.group(1)), int(found.group(2))) if found else (0, 0)


# ---- 群 ----

SAME = ('same', 'border')
CONFIG = ('config-changed/yes', 'config-changed/yes')
HOOKS = ('same', 'hooks-changed/yes')
ONLY_CONFIG = ('same', 'config-changed/yes')
HOOKS_AND_CONFIG = ('config-changed/yes', 'hooks-changed/yes')
CONTEXT = ('config-changed/no', 'config-changed/no')
SNAPSHOT = ('snapshot-digest/yes', 'snapshot-digest/yes')
MISSING = ('config-origin-missing/yes', 'config-origin-missing/yes')


def group_same():
    return [Case('A 同じ', label, build, SAME) for label, build in T.RECORD_LAYOUTS.items()]


def adder(cases, group, want, build):
    def add(label, change=None, build=build, want=want, **kw):
        cases.append(Case(group, label, build, want, change=change, **kw))
    return add


def group_config():
    cases = []
    add = adder(cases, 'B 設定の違い', CONFIG, T.layout_clean)
    config = 'repo/.git/config'
    add('リポジトリの config に足す', append(config, CONFIG_ADD))
    add('リポジトリの config を消す', remove(config))
    add('リポジトリの config が読めない', chmod(config, 0))
    add('リポジトリの config をフォルダに置き換える', both(remove(config), mkdir(config)))
    add('リポジトリの config を同じ中身のファイルへのリンクに置き換える',
        both(lambda w: (w.repo / '.git/config').rename(w.base / 'moved.cfg'), link(config, '{base}/moved.cfg')))
    add('config.worktree を作る', write('repo/.git/config.worktree', CONFIG_ADD))
    add('config.worktree を変える', append('repo/.git/config.worktree', CONFIG_ADD), T.layout_worktree_config)
    add('linked worktree の共通の config を変える', append(config, CONFIG_ADD), T.layout_worktree)
    add('linked worktree の commondir を変える', write('repo/.git/worktrees/wt/commondir', b'../../../.git\n'),
        T.layout_worktree)
    add('linked worktree の .git を変える', write('wt/.git', b'gitdir: {base}/repo/.git/worktrees/wt/../wt\n'),
        T.layout_worktree)
    add('commondir を作る', write('repo/.git/commondir', b'.\n'))
    add('.git のフォルダを同じ中身で置き換える', replace_dir('repo/.git'))
    add('作業ツリーの .gitmodules に足す', append('repo/.gitmodules', b'[submodule "x"]\n\tpath = x\n\turl = ./x\n'),
        T.layout_submodule)
    add('作業ツリーの .gitmodules を消す', remove('repo/.gitmodules'), T.layout_submodule)
    add('作業ツリーに .gitmodules を作る', write('repo/.gitmodules', SUBMODULE_TEXT))
    add('下のリポジトリの設定を変える', append('repo/.git/modules/sub/config', CONFIG_ADD), T.layout_submodule)
    add('下のリポジトリの .git を消す', remove('repo/sub/.git'), T.layout_submodule)
    add('~/.gitconfig を作る', write('home/.gitconfig', CONFIG_ADD))
    add('~/.gitconfig を変える', append('home/.gitconfig', CONFIG_ADD), T.layout_home_config)
    add('~/.config/git/config を変える', append('home/.config/git/config', CONFIG_ADD), T.layout_home_config)
    add('~/.gitconfig を行き先の無いリンクにする', link('home/.gitconfig', 'nowhere'))
    add('GIT_CONFIG_GLOBAL のファイルを変える', append('global.cfg', CONFIG_ADD), layout_global)
    add('GIT_CONFIG_SYSTEM のファイルを変える', append('system.cfg', CONFIG_ADD), layout_system)
    add('GIT_CONFIG_SYSTEM のファイルを消す', remove('system.cfg'), layout_system)
    add('include 先を変える', append('inc.cfg', CONFIG_ADD), T.layout_include)
    add('2 段目の include 先を変える', append('inc2.cfg', CONFIG_ADD), T.layout_include)
    add('onbranch の include 先を変える', append('onbranch.cfg', CONFIG_ADD), T.layout_include)
    add('成り立たない include の無い先を作る', write('repo/.git/missing.cfg', CONFIG_ADD), T.layout_include)
    add('include の鎖の途中のフォルダを同じ中身で置き換える', replace_dir('cfgdir'), T.layout_include_link)
    add('include の鎖の途中のリンクを、同じ中身の別のフォルダへ付け替える',
        both(lambda w: shutil.copytree(w.base / 'cfgdir', w.base / 'cfgdir2'), link('alias', 'cfgdir2')),
        T.layout_include_link)
    add('include の鎖の途中のリンクを、同じ行き先の別の綴りへ付け替える', link('alias', './cfgdir'), T.layout_include_link)
    add('環境変数 HOME を変える', both(mkdir('home2'), set_env(HOME='{base}/home2')))
    add('環境変数 XDG_CONFIG_HOME を足す', set_env(XDG_CONFIG_HOME='{base}/xdg-config'))
    add('環境変数 GIT_CONFIG_GLOBAL を足す', set_env(GIT_CONFIG_GLOBAL='/dev/null'))
    add('環境変数 GIT_CONFIG_NOSYSTEM を足す', set_env(GIT_CONFIG_NOSYSTEM='1'))
    add('環境変数 GIT_CONFIG_COUNT を足す',
        set_env(GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0='core.abbrev', GIT_CONFIG_VALUE_0='9'))
    add('環境変数 GIT_CONFIG_PARAMETERS を足す', set_env(GIT_CONFIG_PARAMETERS="'core.abbrev'='9'"))
    add('環境変数 GIT_CONFIG_GLOBAL を外す', lambda w: w.env.pop('GIT_CONFIG_GLOBAL'), layout_global)
    return cases


def group_allowed():
    cases = []
    add = adder(cases, 'C 許す違い', SAME, T.layout_clean)
    add('リポジトリの config を同じ中身で置き換える', replace_same('repo/.git/config'))
    add('include 先を同じ中身で置き換える', replace_same('inc2.cfg'), T.layout_include)
    add('リンクを通る include 先を同じ中身で置き換える', replace_same('cfgdir/b.cfg'), T.layout_include_link)
    add('~/.gitconfig を同じ中身で置き換える', replace_same('home/.gitconfig'), T.layout_home_config)
    add('作業ツリーの .gitmodules を同じ中身で置き換える', replace_same('repo/.gitmodules'), T.layout_submodule)
    add('config の mode だけを変える', chmod('repo/.git/config', 0o600))
    add('config の時刻だけを変える', lambda w: os.utime(w.repo / '.git/config', (1, 1)))
    add('設定でないファイルを .git に足す', write('repo/.git/other', b'x'))
    add('無かった ~/.config/git のフォルダを作る', mkdir('home/.config/git'))
    add('無かった ~/.config のフォルダだけを作る', mkdir('home/.config'))
    add('無かった XDG_CONFIG_HOME のフォルダを作る', mkdir('xc/git'),
        T.with_files(T.layout_clean, {}, env={'XDG_CONFIG_HOME': '{base}/xc'}))
    # ここからは違い(許す範囲のすぐ外)
    add('無かった ~/.config をリンクで作る', both(mkdir('cfg/git'), link('home/.config', '{base}/cfg')), want=CONFIG)
    add('無かった ~/.config/git をリンクで作る', both(mkdir('cfg'), link('home/.config/git', '{base}/cfg')), want=CONFIG)
    add('無かった ~/.config/git をファイルで作る', write('home/.config/git', b'x'), want=CONFIG)
    add('無かった ~/.config/git/config をフォルダで作る', mkdir('home/.config/git/config'), want=CONFIG)
    add('在った ~/.config を同じ中身で置き換える', replace_dir('home/.config'), T.layout_home_config, want=CONFIG)
    add('config を違う中身の新しいファイルに置き換える',
        both(replace_same('repo/.git/config'), append('repo/.git/config', CONFIG_ADD)), want=CONFIG)
    return cases


def group_plan():
    cases = []
    add = adder(cases, 'K 計画だけが変わる', SAME, T.layout_clean)
    move = both(write('repo/n.txt', b'n\n'), run_git('add', 'n.txt'), run_git('commit', '-q', '-m', 'two'))
    add('HEAD が進む', move)
    add('HEAD を切り離す', run_git('checkout', '-q', '--detach'))
    add('onbranch の枝から離れる', run_git('checkout', '-q', '-b', 'other'), T.layout_include)
    add('HEAD が無い所に commit ができる', run_git('commit', '-q', '-m', 'first'), T.layout_no_head)
    switch = run_git('symbolic-ref', 'HEAD', 'refs/heads/big')
    add('onbranch の枝へ移る(小さい include 先)', switch, layout_onbranch(1024))
    add('onbranch の枝へ移る(1 MiB の include 先。元のリポジトリへの git の途中で予算が尽きる)', switch,
        layout_onbranch(1 << 20), old_reason='retake-failed')
    add('onbranch の枝へ移る(13 MiB の include 先。最初の git の前に予算が尽きる)', switch,
        layout_onbranch(13 << 20), want=('same', 'border0'))
    return cases


def group_hooks():
    cases = []
    add = adder(cases, 'D hooks の違い', HOOKS, layout_hooks_file)
    hooks = 'repo/.git/hooks/'
    add('ファイルを足す', write(hooks + 'post-commit', HOOK, 0o755))
    add('ファイルを消す', remove(hooks + 'pre-commit'))
    add('中身を変える', append(hooks + 'pre-commit', b'# x\n'))
    add('mode を変える', chmod(hooks + 'pre-commit', 0o644))
    add('リンクの行き先を変える', link(hooks + 'link', 'sub/x'))
    add('ファイルをフォルダに置き換える', both(remove(hooks + 'pre-commit'), mkdir(hooks + 'pre-commit')))
    add('下のフォルダのファイルを変える', append(hooks + 'sub/x', b'y'))
    add('下のフォルダに空のフォルダを足す', mkdir(hooks + 'sub/empty'))
    add('足す・消す・変えるが重なる', both(write(hooks + 'zz', b'z'), write(hooks + 'aa', b'a'),
                                            remove(hooks + 'link'), append(hooks + 'sub/x', b'y')))
    add('ファイルが読めなくなる', chmod(hooks + 'pre-commit', 0o311))
    add('下のフォルダが読めなくなる', chmod(hooks + 'sub', 0))
    add('hooks のフォルダが読めなくなる', chmod('repo/.git/hooks', 0))
    add('hooks のフォルダを消す', remove('repo/.git/hooks'))
    add('無かった hooks のフォルダを作る', write(hooks + 'pre-commit', HOOK, 0o755), layout_no_hooks)
    add('hooks のフォルダをファイルに置き換える', both(remove('repo/.git/hooks'), write('repo/.git/hooks', b'x')))
    add('hooks の置き場のリンクを、同じ中身の別のフォルダへ付け替える',
        both(lambda w: shutil.copytree(w.base / 'realhooks', w.base / 'realhooks2', symlinks=True),
             link('repo/.git/hooks', '{base}/realhooks2')), layout_hooks_linked, want=SAME)   # git が実体のパスを記録する
    add('改行・タブ・引用符・日本語の名前を足す',
        both(*(write(hooks + name, b'n') for name in ('new\nline', 'tab\tname', 'q"uote', 'back\\slash', '日本語', ' sp '))))
    # Mac では作れない名前。範囲 full は Linux だけで流すので、一覧はどの機械でも同じ形にする(固定した一覧と照らす)
    add('UTF-8 でない名前を足す',
        lambda w: Path(os.fsdecode(os.fsencode(str(w.repo / '.git/hooks')) + b'/bad\xffname')).write_bytes(b'n'))
    add('FIFO を足す', lambda w: os.mkfifo(w.repo / '.git/hooks/fifo'))
    add('core.hooksPath の置き場にファイルを足す', write('repo/myhooks/post-merge', HOOK, 0o755), T.layout_hooks_path)
    add('同じ中身の hooks に置き換える', replace_dir('repo/.git/hooks'), want=SAME)
    # 設定も違う件(config の行は記録から写し、CHANGE の並びは config が先)
    add('core.hooksPath を足す(設定だけの違い)', append('repo/.git/config', b'[core]\n\thooksPath = other\n'), want=CONFIG)
    add('設定と hooks の両方', both(append('repo/.git/config', CONFIG_ADD), write(hooks + 'post-commit', HOOK)),
        want=HOOKS_AND_CONFIG)
    add('設定が読めず、hooks も違う', both(chmod('repo/.git/config', 0), remove(hooks + 'pre-commit')),
        want=HOOKS_AND_CONFIG)
    add('環境変数と hooks の両方', both(set_env(GIT_CONFIG_NOSYSTEM='1'), append(hooks + 'pre-commit', b'#\n')),
        want=HOOKS_AND_CONFIG)
    add('core.hooksPath の置き場と設定の両方',
        both(append('repo/.git/config', CONFIG_ADD), remove('repo/myhooks/pre-commit')), T.layout_hooks_path,
        want=HOOKS_AND_CONFIG)
    return cases


def add_gitlink(path):
    def change(world):
        oid = run_git('rev-parse', 'HEAD')(world).decode().strip()
        run_git('update-index', '--add', '--cacheinfo', f'160000,{oid},{path}')(world)
    return change


def break_index(world):
    path = world.repo / '.git/index'
    data = bytearray(path.read_bytes())
    data[:4] = b'XXXX'
    path.write_bytes(bytes(data))


def group_context():
    cases = []
    add = adder(cases, 'E 使用先の違い', CONTEXT, T.layout_clean)
    add('下のリポジトリを index に足す', add_gitlink('newsub'))
    add('下のリポジトリを commit で足す', both(add_gitlink('newsub'), run_git('commit', '-q', '-m', 'gitlink')))
    add('追跡しているフォルダに .git ができる',
        both(run_git('init', '-q', 'dir'), write('repo/dir/f', b'f')),
        with_change(T.layout_clean, write('repo/dir/f', b'f'), run_git('add', 'dir/f')), want=SAME)
    add('index の .gitmodules の blob を変える(作業ツリーに無い)', index_blob('.gitmodules', SUBMODULE_TEXT + b'#\n'),
        layout_module_in_index)
    add('index の .gitmodules を同じ中身で書き直す(作業ツリーに無い)', index_blob('.gitmodules', SUBMODULE_TEXT),
        with_change(T.layout_clean, index_blob('.gitmodules', SUBMODULE_TEXT)), want=SAME)
    add('どこにも無い .gitmodules を index にだけ足す', index_blob('.gitmodules', SUBMODULE_TEXT))
    add('.gitmodules が index と HEAD の両方から消える',
        both(run_git('rm', '-q', '--cached', '.gitmodules'), run_git('commit', '-q', '-m', 'gone')),
        layout_module_in_index, want=SAME)
    add('.gitmodules が index から消える(HEAD に同じ物がある)', run_git('rm', '-q', '--cached', '.gitmodules'),
        layout_module_in_index, want=SAME)
    add('HEAD の .gitmodules が変わる(index と作業ツリーに無い)',
        both(index_blob('.gitmodules', SUBMODULE_TEXT + b'#\n'), run_git('commit', '-q', '-m', 'mod'),
             run_git('rm', '-q', '--cached', '.gitmodules')), layout_module_in_head)
    add('index の .gitmodules が unmerged になる',
        lambda w: run_git('update-index', '--index-info', data=b''.join(
            b'100644 ' + run_git('hash-object', '-w', '--stdin', data=b'#%d\n' % n)(w).strip() + b' %d\t.gitmodules\n' % n
            for n in (1, 2)))(w), want=SAME)
    add('index を壊す', break_index)
    add('index を消す', remove('repo/.git/index'), want=SAME)
    add('HEAD を消す', remove('repo/.git/HEAD'), want=('config-changed/yes', 'config-changed/yes'))
    add('HEAD が読めない', chmod('repo/.git/HEAD', 0), want=('config-changed/yes', 'config-changed/yes'))
    add('HEAD を壊す', write('repo/.git/HEAD', b'broken\n'))
    add('HEAD の commit の物が無い', lambda w: write('repo/.git/refs/heads/main', b'1' * 40 + b'\n')(w))
    add('refs の下に壊れたリンクができる', link('repo/.git/refs/heads/dead', 'nowhere'),
        want=('config-changed/yes', 'config-changed/yes'))
    add('packed-refs ができる', run_git('pack-refs', '--all'), want=SAME)
    add('下のリポジトリの HEAD が進む',
        both(run_git('add', 'x', cwd='repo/sub'), run_git('commit', '-q', '-m', 'sub', cwd='repo/sub')),
        T.layout_submodule, want=SAME)
    add('下のリポジトリの index を壊す',
        lambda w: (w.repo / '.git/modules/sub/index').write_bytes(b'XXXX'), T.layout_submodule)
    add('下のリポジトリの中に、また下のリポジトリを足す',
        both(run_git('init', '-q', 'deep', cwd='repo/sub'),
             lambda w: run_git('update-index', '--add', '--cacheinfo', '160000,' + run_git(
                 'rev-parse', 'HEAD', cwd='repo/sub')(w).decode().strip() + ',deep', cwd='repo/sub')(w)),
        T.layout_submodule)
    add('sha256 の形式(同じ)', None, layout_sha256, want=SAME)
    add('sha256 の形式で HEAD が進む',
        both(write('repo/n.txt', b'n\n'), run_git('add', 'n.txt'), run_git('commit', '-q', '-m', 'two')),
        layout_sha256, want=SAME)
    add('sha256 の形式で下のリポジトリを足す', add_gitlink('newsub'), layout_sha256)
    return cases


def group_reftable():
    """git 2.45 以上の機械だけの件(件数の固定に入れない。流せないときは未実施として出す)。"""
    move = both(write('repo/n.txt', b'n\n'), run_git('add', 'n.txt'), run_git('commit', '-q', '-m', 'two'))
    return [Case('E 使用先の違い(reftable)', 'reftable の形式(同じ)', layout_reftable, SAME),
            Case('E 使用先の違い(reftable)', 'reftable の形式で HEAD が進む', layout_reftable, SAME, change=move),
            Case('E 使用先の違い(reftable)', 'reftable の形式で下のリポジトリを足す', layout_reftable, CONTEXT,
                 change=add_gitlink('newsub'))]


# ---- 記録の書き換え ----

ORIGINS, CONTEXTS, META = 'config-origins.txt', 'config-contexts.txt', '4-meta.txt'


def edit(name, change):
    """snapshot/<name> の中身を change(bytes → bytes)で書き換える。"""
    def apply(state, world):
        _ = world
        path = state / 'snapshot' / name
        data = path.read_bytes()
        out = change(data)
        if out == data:
            raise AssertionError(f'{name} の書き換えが何も変えない')
        path.write_bytes(out)
    return apply


def lines_edit(name, change):
    """行の一覧(改行なし)を change(list → list)で書き換える。"""
    return edit(name, lambda data: b''.join(line + b'\n' for line in change(data.split(b'\n')[:-1])))


def file_edit(name, action):
    return lambda state, world: action(state / 'snapshot' / name)


def as_link(path):
    path.rename(path.parent.parent / (path.name + '.real'))
    path.symlink_to('../' + path.name + '.real')


def as_dir(path):
    path.unlink()
    path.mkdir()


def find(rows, key):
    """key(列の頭)で始まる最初の行の番号。"""
    return next(i for i, row in enumerate(rows) if row.startswith(key))


def append_line(path):
    with open(path, 'ab') as f:
        f.write(b'x\n')


def swap(key, value):
    """key で始まる最初の行を value(bytes か、行 → 行)に替える。"""
    def change(rows):
        at = find(rows, key)
        return rows[:at] + [value(rows[at]) if callable(value) else value] + rows[at + 1:]
    return change


def drop_rows(key, only_first=False):
    def change(rows):
        if only_first:
            at = find(rows, key)
            return rows[:at] + rows[at + 1:]
        return [row for row in rows if not row.startswith(key)]
    return change


def twice(key):
    def change(rows):
        at = find(rows, key)
        return rows[:at + 1] + [rows[at]] + rows[at + 1:]
    return change


def reverse(key):
    """key で始まる行だけを逆の順にする。"""
    def change(rows):
        picked = iter([row for row in rows if row.startswith(key)][::-1])
        return [next(picked) if row.startswith(key) else row for row in rows]
    return change


def field(number, value):
    """タブ区切りの number 列目(0 から)を value に替える。"""
    def change(row):
        parts = row.split(b'\t')
        parts[number] = value
        return b'\t'.join(parts)
    return change


def add_row(row):
    return lambda rows: rows + [row]


def blocks(rows):
    """config-origins.txt の candidate ごとのまとまり(先頭の行から次の candidate の前まで)と、その前の行。"""
    starts = [i for i, row in enumerate(rows) if row.startswith(b'candidate\t')]
    ends = starts[1:] + [len(rows)]
    return rows[:starts[0]], [rows[a:b] for a, b in zip(starts, ends)]


def file_block(rows):
    """中身の行(data)を持つ最初のまとまりの番号と、全部のまとまり。"""
    head, found = blocks(rows)
    at = next(i for i, block in enumerate(found) if any(row.startswith(b'data\t') for row in block))
    return at, head, found


def on_file_block(change):
    def apply(rows):
        at, head, found = file_block(rows)
        found[at] = change(found[at])
        return head + [row for block in found for row in block]
    return apply


def origins_blocks(change):
    def apply(rows):
        head, found = blocks(rows)
        return head + [row for block in change(found) for row in block]
    return apply


ROOT_PAIRS = (b'08:08', b'5:5', b'0:0:0', b'010:010', b'18446744073709551616:18446744073709551616')
HUGE = b'99999999999999999999'


def group_record():
    cases = []
    add = adder(cases, 'F 記録の形', None, T.layout_clean)

    def row(label, change, want, build=T.layout_clean, **kw):
        add(label, None, build, want or (None, None), edit=change, **kw)

    def origins(label, change, want=CONFIG, build=T.layout_clean):
        row(f'{ORIGINS}: {label}', lines_edit(ORIGINS, change), want, build)

    row(f'{ORIGINS}: 無い', file_edit(ORIGINS, Path.unlink), MISSING)
    row(f'{ORIGINS}: フォルダ', file_edit(ORIGINS, as_dir), SNAPSHOT)
    row(f'{ORIGINS}: 空', edit(ORIGINS, lambda d: b''), MISSING)
    origins('先頭の行が古い版', swap(b'config-origins-v3', b'config-origins-v2'), MISSING)
    origins('先頭の行の後ろに空白', swap(b'config-origins-v3', b'config-origins-v3 '), MISSING)
    row(f'{ORIGINS}: 先頭の行だけで改行が無い', edit(ORIGINS, lambda d: b'config-origins-v3'), MISSING)
    origins('plan-admin が無い', drop_rows(b'plan-admin\t'), MISSING)
    origins('plan-root が無い', drop_rows(b'plan-root\t'), MISSING)
    origins('plan-admin の 2 行目', twice(b'plan-admin\t'))
    origins('plan-admin の 1 つ目が相対パス', swap(b'plan-admin\t', field(1, b'rel')))
    origins('plan-admin の 2 つ目が相対パス', swap(b'plan-admin\t', field(2, b'rel')))
    origins('plan-admin の列が 1 つ', swap(b'plan-admin\t', lambda r: r.rsplit(b'\t', 1)[0]), SAME)
    origins('plan-root が相対パス', swap(b'plan-root\t', b'plan-root\trel'))
    origins('plan-root の重複', twice(b'plan-root\t'), SAME)
    origins('plan-root の順の入れ替え', reverse(b'plan-root\t'), SAME)
    origins('plan-root が 2,000 行', lambda rows: rows[:find(rows, b'candidate\t')] + [b'plan-root\t/x'] * (
        2000 - sum(r.startswith(b'plan-root\t') for r in rows)) + rows[find(rows, b'candidate\t'):], SAME)
    origins('plan-root が 2,001 行', lambda rows: rows[:find(rows, b'candidate\t')] + [b'plan-root\t/x'] * (
        2001 - sum(r.startswith(b'plan-root\t') for r in rows)) + rows[find(rows, b'candidate\t'):])
    origins('env の行の欠け', drop_rows(b'env\tHOME\t'), SAME)
    origins('env の行の値が違う', swap(b'env\tHOME\t', field(3, b'0' * 64)))
    origins('env の行の状態が違う', swap(b'env\tHOME\t', field(2, b'unset')))
    origins('env の行の順の入れ替え', reverse(b'env\t'), SAME)
    origins('env の行の名前が空', swap(b'env\tHOME\t', field(1, b'')))
    origins('env の行に列を足す', swap(b'env\tHOME\t', lambda r: r + b'\tx'))
    origins('candidate のまとまりの欠け', origins_blocks(lambda b: b[1:]), SAME)
    origins('candidate のまとまりの重複', origins_blocks(lambda b: b[:1] + b), SAME)
    origins('candidate のまとまりの順の入れ替え', origins_blocks(lambda b: b[::-1]), SAME)
    origins('candidate の値が空', swap(b'candidate\t', b'candidate\t'))
    origins('candidate の値が相対パス', swap(b'candidate\t', b'candidate\trel/x'))
    origins('node の行の欠け', drop_rows(b'node\t', only_first=True))
    origins('node の行の重複', twice(b'node\t'))
    origins('フォルダの node の行の番号が違う', on_file_block(swap(b'node\td\t', lambda r: r.replace(b':', b':9', 1))))
    origins('末端の node の行の番号が違う', on_file_block(swap(b'node\tf\t', lambda r: r.replace(b':', b':9', 1))), SAME)
    origins('末端の node の行の種類が違う', on_file_block(swap(b'node\tf\t', lambda r: r.replace(b'\tf\t', b'\td\t', 1))))
    origins('data の行の値が違う', on_file_block(swap(b'data\t', lambda r: r[:-1] + (b'0' if r[-1:] != b'0' else b'1'))))
    origins('data の行の欠け', on_file_block(drop_rows(b'data\t')))
    origins('番号と中身の行が両方違う', on_file_block(lambda rows: swap(b'data\t', lambda r: r[:-1] + (
        b'0' if r[-1:] != b'0' else b'1'))(swap(b'node\tf\t', lambda r: r.replace(b':', b':9', 1))(rows))))
    origins('missing の行の欠け', drop_rows(b'missing', only_first=True))
    origins('知らない行', add_row(b'other\tx'))
    origins('空の行', add_row(b''))
    origins('最後の候補の後の余りの node の行', add_row(b'node\td\t/x\t1:1'))
    origins('引用した相対の候補', swap(b'candidate\t', b'candidate\t"a\\tb"'))
    row(f'{ORIGINS}: 最後の行に改行が無い', edit(ORIGINS, lambda d: d[:-1]), None)
    row(f'{ORIGINS}: 改行の無い知らない行で終わる', edit(ORIGINS, lambda d: d + b'other'), SAME)
    row(f'{ORIGINS}: NUL を含む行', edit(ORIGINS, lambda d: d.replace(b'plan-root\t', b'plan-root\0\t', 1)), None)
    row(f'{ORIGINS}: 行の終わりが CR LF', edit(ORIGINS, lambda d: d.replace(b'\n', b'\r\n')), MISSING)

    def contexts(label, change, want=CONFIG, build=T.layout_clean, **kw):
        row(f'{CONTEXTS}: {label}', lines_edit(CONTEXTS, change), want, build, **kw)

    def at(number, value):
        return swap(b'context\t', field(number, value))

    row(f'{CONTEXTS}: 無い', file_edit(CONTEXTS, Path.unlink), MISSING)
    row(f'{CONTEXTS}: 空', edit(CONTEXTS, lambda d: b''), CONFIG)
    contexts('先頭の行が古い版', swap(b'context-plan-v1', b'context-plan-v0'))
    contexts('先頭の行がもう 1 つある', twice(b'context-plan-v1'), SAME)
    contexts('context の行が無い', drop_rows(b'context\t'))
    contexts('context の行の重複', twice(b'context\t'))
    contexts('context の行の順の入れ替え', reverse(b'context\t'), build=T.layout_submodule)
    contexts('番号が違う', at(1, b'1'))
    contexts('番号が 00', at(1, b'00'))
    contexts('親が数でない', at(2, b'x'))
    contexts('親が 0', at(2, b'0'))
    contexts('親が空', at(2, b''))
    contexts('深さが 40', at(3, b'40'), SAME)
    contexts('深さが 41', at(3, b'41'))
    contexts('深さが桁あふれ', at(3, HUGE))
    contexts('有効の印が 0', at(4, b'0'), SAME)
    contexts('有効の印が 2', at(4, b'2'))
    contexts('有効の印が桁あふれ', at(4, HUGE))
    contexts('作業ツリーが相対パス', at(5, b'rel'))
    contexts('作業ツリーが違う', at(5, b'/elsewhere'))
    contexts('管理フォルダが -', at(6, b'-'), None)
    contexts('管理フォルダが無いパス', at(6, b'/nowhere'))
    contexts('共通のフォルダが無いパス', at(7, b'/nowhere'), None)
    contexts('形式が知らない値', at(8, b'md5'))
    contexts('形式が sha256(実際は sha1)', at(8, b'sha256'), None)
    contexts('参照の形式が知らない値', at(9, b'other'))
    contexts('参照の形式が reftable(実際は files)', at(9, b'reftable'))
    contexts('HEAD が 16 進でない', at(10, BAD_HEAD), CONTEXT)
    contexts('HEAD が無い物', at(10, b'1' * 40), CONTEXT)
    contexts('HEAD が -', at(10, b'-'), SAME)
    contexts('大きさが 16 MiB', at(11, b'16777216'), None)
    contexts('大きさが 16 MiB + 1', at(11, b'16777217'))
    contexts('大きさが桁あふれ', at(11, HUGE))
    contexts('大きさが空(連続するタブをまとめる)', at(11, b''), None)
    contexts('出どころが違う', at(12, b'blob'), SAME)
    contexts('blob の OID が違う', at(13, b'1' * 40), CONTEXT, layout_module_in_index)
    contexts('blob の中身の sha256 が違う', at(14, b'1' * 64), CONTEXT, layout_module_in_index)
    contexts('blob の出どころが違う', at(12, b'file'), CONTEXT, layout_module_in_index)
    contexts('行の後ろの余りの列', swap(b'context\t', lambda r: r + b'\textra'), SAME)
    contexts('下のリポジトリの行の欠け', lambda rows: [r for r in rows if not r.startswith(b'context\t1\t')], None,
             T.layout_submodule)
    contexts('root の行が無い', drop_rows(b'root\t'), None)
    contexts('root の行の欠け', drop_rows(b'root\t', only_first=True), SAME)
    contexts('root の行の重複', twice(b'root\t'), SAME)
    contexts('root の行の順の入れ替え', reverse(b'root\t'), SAME, T.layout_include)
    contexts('root の行の値が相対パス', swap(b'root\t', field(2, b'rel')))
    contexts('root の行の対が数でない', swap(b'root\t', field(1, b'a:b')))
    contexts('root の行の対が : で始まる', swap(b'root\t', field(1, b':0')))
    contexts('root の行の対に : が無い', swap(b'root\t', field(1, b'0')), None)
    contexts('知らない行', add_row(b'other\tx'))
    contexts('空の行', add_row(b''))
    row(f'{CONTEXTS}: 最後の行に改行が無い', edit(CONTEXTS, lambda d: d[:-1]), SAME)
    row(f'{CONTEXTS}: 改行の無い知らない行で終わる', edit(CONTEXTS, lambda d: d + b'other'), SAME)
    for pair in ROOT_PAIRS:
        contexts(f'root の行の対が {pair.decode()}', swap(b'root\t', field(1, pair)), None)

    def meta(label, change, want=HOOKS, build=layout_hooks_file):
        row(f'{META}: {label}', lines_edit(META, change), want, build)

    meta('hook の行の欠け', drop_rows(b'hook\t', only_first=True))
    meta('hook の行を足す', add_row(b'hook\tf\t644\t-\tghost'))
    meta('hook の行の重複', twice(b'hook\t'), ONLY_CONFIG)      # 旧版は hooks の違いが無いと config-changed にする
    meta('hook の行の順の入れ替え', reverse(b'hook\t'), ONLY_CONFIG)
    meta('hook の行の mode が違う', swap(b'hook\t', field(2, b'600')))
    meta('hooks-digest が違う', swap(b'hooks-digest\t', b'hooks-digest\t' + b'0' * 64))
    meta('hooks-real が違う', swap(b'hooks-real\t', b'hooks-real\t/elsewhere'))
    meta('hooks-path が違う', swap(b'hooks-path\t', b'hooks-path\t/elsewhere'))
    meta('config-digest が違う', swap(b'config-digest\t', b'config-digest\t' + b'0' * 64), ONLY_CONFIG)
    meta('config-digest の行の欠け', drop_rows(b'config-digest\t'), ONLY_CONFIG)
    meta('config-worktree-digest が違う', swap(b'config-worktree-digest\t', b'config-worktree-digest\tx'), ONLY_CONFIG)
    meta('config-path が違う', swap(b'config-path\t', b'config-path\t/elsewhere'), ONLY_CONFIG)
    meta('hooks と config の行の両方が違う', lambda rows: swap(b'config-digest\t', b'config-digest\tx')(
        swap(b'hooks-digest\t', b'hooks-digest\tx')(rows)))
    row(f'{META}: 設定も違うときに、config の行の重複を写す', lines_edit(META, twice(b'config-digest\t')), CONFIG,
        layout_hooks_file)
    cases[-1].change = append('repo/.git/config', CONFIG_ADD)
    # 照合より前の、記録そのものの確かめ(git を 1 回も起動しない)
    row('manifest.tsv のダイジェストが違う', lambda state, world: append_line(state / 'manifest.tsv'), ('manifest-digest/yes',) * 2,
        seal=False)
    row('snapshot のダイジェストが違う', lambda state, world: append_line(state / 'snapshot' / META), SNAPSHOT, seal=False)
    row('記録のフォルダの mode が 0755', lambda state, world: state.chmod(0o755), ('state-missing/yes',) * 2)
    row('snapshot のフォルダが無い', lambda state, world: shutil.rmtree(state / 'snapshot'), ('state-missing/yes',) * 2,
        seal=False)
    return cases


# ---- 群 H(出力の故障・起動の状態・子の環境・信号・閉じた fd) ----

SCRIPT_NAMES = FIXTURES / 'script_names.json'
SCRIPT_NAMES_FIXED = (385, 'f78d9e7cd6cbacafcc71d2042e7a444c742a381ea4ce60ed2d9f1323cedcb476')  # (件数, sha256)


def script_names():
    """旧版が代入する名前の一覧(S3I-B の take の一覧に、2 つのサブコマンドの経路の名前を足した物)。"""
    data = json.loads(SCRIPT_NAMES.read_bytes())
    got = len(data['names']), hashlib.sha256('\n'.join(data['names']).encode()).hexdigest()
    if got != SCRIPT_NAMES_FIXED or not set(T.script_names()) <= set(data['names']):
        raise AssertionError('script_names.json の件数か sha256 が固定と違う')
    return data['names']


def group_output():
    """stdout と stderr の書き出しの失敗。照合が同じ compare は、stdout に書くのが境界の後なので入れない。
    ファイルの大きさの上限(RLIMIT_FSIZE)は、旧版の中間のファイルの書き込みも止める(00:35 の決定で比べない)ので使わない。"""
    hook = write('repo/.git/hooks/zz', b'z')
    sources = (('config-check 同じ', 'config-check', None, None),
               ('config-check 設定の違い', 'config-check', append('repo/.git/config', CONFIG_ADD), None),
               ('config-check 記録が無い', 'config-check', None, file_edit(ORIGINS, Path.unlink)),
               ('compare hooks の違い', 'compare', hook, None),
               ('compare 設定の違い', 'compare', append('repo/.git/config', CONFIG_ADD), None),
               ('compare 使用先の違い', 'compare', add_gitlink('newsub'), None))
    cases = []
    for name, sub, change, change_record in sources:
        for stream in ('stdout', 'stderr'):
            for kind in ('full', 'closed', 'dir', 'file'):
                cases.append(Case('H 出力の故障', f'{name}: {stream} が {kind}', T.layout_clean, (None, None), change=change,
                                  edit=change_record, subs=(sub,), kw={stream: kind}))
            cases.append(Case('H 出力の故障', f'{name}: {stream} が閉じたパイプ(SIGPIPE 無視)', T.layout_clean,
                              (None, None), change=change, edit=change_record, subs=(sub,),
                              kw={stream: 'closed', 'preexec': T.ignore_pipe}))
    return cases


def group_startup():
    cases = []

    def add(label, env=None, drop=(), **kw):
        for state, change, want in (('同じ', None, SAME), ('hooks の違い', write('repo/.git/hooks/zz', b'z'), HOOKS)):
            cases.append(Case('H 起動の状態', f'{label}({state})', T.layout_clean, want, change=change,
                              read_env=dict(env or {}), read_drop=drop, kw=dict(kw)))
    for value in ('999', 'abc', ''):
        add(f'SHLVL {value!r}', {'SHLVL': value})
    add('BASH_XTRACEFD abc', {'BASH_XTRACEFD': 'abc'})
    add('BASH_COMPAT 範囲の外 99', {'BASH_COMPAT': '99'})
    add('LC_ALL xx_YY', {'LC_ALL': 'xx_YY'})
    add('LC_ALL C', {'LC_ALL': 'C'})
    add('LANG が無い', drop=('LANG',))
    add('警告が 4 つ重なる', {'SHLVL': '999', 'BASH_XTRACEFD': 'abc', 'BASH_COMPAT': '99', 'LC_ALL': 'xx_YY'})
    add('TERM・INT・HUP を無視した起動', preexec=A.ignore_signals(signal.SIGTERM, signal.SIGINT, signal.SIGHUP))
    add('SIGCHLD を無視した起動', preexec=A.ignore_signals(signal.SIGCHLD))
    add('SIGCHLD・TERM・USR1 を止めた起動',
        preexec=A.block_signals(signal.SIGCHLD, signal.SIGTERM, signal.SIGUSR1))
    return cases


def group_child_env():
    cases = []

    def add(label, build=T.layout_include, want=SAME, **kw):
        cases.append(Case('H 子の環境', label, build, want, **kw))
    values = {name: f'v-{name}' for name in script_names()}
    add('旧スクリプトの変数と同じ名前を全部渡す', read_env=values)
    add('旧スクリプトの変数と同じ名前を全部渡す(下のリポジトリ)', T.layout_submodule, read_env=values)
    add('旧スクリプトの変数と同じ名前を全部渡す(hooks の違い)', layout_hooks_file, HOOKS, read_env=values,
        change=write('repo/.git/hooks/zz', b'z'))
    add('旧スクリプトの変数と同じ名前を全部渡す(使用先の違い)', T.layout_submodule, CONTEXT, read_env=values,
        change=add_gitlink('newsub'))
    add('SHLVL=998', read_env={'SHLVL': '998'})
    add('LINENO と EPOCHSECONDS を渡す', read_env={'LINENO': '7', 'EPOCHSECONDS': '1', 'EPOCHREALTIME': '1.5'})
    add('PWD と OLDPWD を渡す', read_env={'PWD': '/', 'OLDPWD': '/'})
    add('GIT_TRACE などを渡す', read_env={'GIT_TRACE': '0', 'GIT_TRACE2_EVENT': '0'})
    add('GIT_DIR などを渡す', read_env={'GIT_WORK_TREE': '/nowhere', 'GIT_NAMESPACE': 'x', 'GIT_CEILING_DIRECTORIES': '/'},
        want=(None, None))
    add('CAP・RP・SP_DIR を渡す', read_env={'CAP': 'c', 'RP': 'r', 'SP_DIR': 's'})
    add('呼出元が fd 3・4・5 を開いた起動', kw={'wrapper': T.OPEN_FDS_WRAPPER(3, 4, 5)})
    add('呼出元が fd 3〜6 を開いた起動', kw={'wrapper': T.OPEN_FDS_WRAPPER(3, 4, 5, 6)})
    # PATH が無いと観測器を通らないので、git の列は比べず、元のリポジトリまで進む compare も流さない
    add('PATH を渡さない起動', T.layout_clean, read_drop=('PATH',), subs=('config-check',))
    return cases


class Budget:
    """境目を 1 つの数 n で動かす件。set_n(記録のフォルダの一覧, World, n) が記録か配置を n に合わせる。"""

    def __init__(self, label, build, set_n, low, high, chains, group='I 予算'):
        self.group, self.label, self.build, self.set_n = group, label, build, set_n
        self.low, self.high = low, high
        self.chains = chains        # サブコマンド → n を増やしたときの結果の名前の並び(旧版の実測)


BIG = 2_400_000            # 何度も読む include 先の大きさ
PAD_LIMIT = 17_000_000
SHA_CACHE = {}


def pad_text(n):
    return b'#' * (n - 1) + b'\n'


def layout_pad(base):
    world = T.new_world(base)
    (world.base / 'big.cfg').write_bytes(pad_text(BIG))
    (world.base / 'pad.cfg').write_bytes(pad_text(1))
    # 成り立たない条件の include 先は、照合では読むが、git の 1 回ごとの読む量には数えない(take が通る)
    append('repo/.git/config', b'[includeIf "onbranch:other"]\n\tpath = {base}/big.cfg\n'
                               b'[includeIf "onbranch:other"]\n\tpath = {base}/pad.cfg\n')(world)
    return world


def is_candidate(block, name):
    return block[0].endswith(b'/' + name)


def set_pad(copies):
    """pad.cfg を n バイトにして記録の data の行を合わせ、big.cfg のまとまりを copies 個にする。"""
    def change(records, world, n):
        data = pad_text(n)
        (world.base / 'pad.cfg').write_bytes(data)
        digest = hashlib.sha256(data).hexdigest().encode()

        def blocks_change(found):
            out, done = [], False
            for block in found:
                if is_candidate(block, b'pad.cfg'):
                    block = swap(b'data\t', field(1, digest))(block)
                if is_candidate(block, b'big.cfg'):
                    if done:
                        continue
                    done = True
                    out += [block] * copies
                    continue
                out.append(block)
            return out
        for record in records:
            path = Path(record.state) / 'snapshot' / ORIGINS
            rows = path.read_bytes().split(b'\n')[:-1]
            path.write_bytes(b''.join(r + b'\n' for r in origins_blocks(blocks_change)(rows)))
            reseal(record)
    return change


def set_rows(name, key, make):
    """name の中の、key で始まる行のうち元から在る物を残し、make(番号) の行を n 行まで足す。"""
    def change(records, world, n):
        for record in records:
            path = Path(record.state) / 'snapshot' / name
            keep = world.base / f'out-{record.side}-{name}.kept'       # 書き換える前の記録
            if not keep.exists():
                keep.write_bytes(path.read_bytes())
            rows = keep.read_bytes().split(b'\n')[:-1]
            have = [i for i, r in enumerate(rows) if r.startswith(key)]
            at = have[-1] + 1
            extra = [make(i, rows[have[0]]) for i in range(len(have), n)]
            path.write_bytes(b''.join(r + b'\n' for r in rows[:at] + extra + rows[at:]))
            reseal(record)
    return change


def inactive_context(number, first):
    parts = first.split(b'\t')
    parts[1], parts[2], parts[3], parts[4] = b'%d' % number, b'0', b'1', b'0'
    parts[5], parts[6], parts[7] = b'/nowhere/%d' % number, b'-', b'-'
    return b'\t'.join(parts)


CHANGED_LATE, CHANGED_EARLY = 'config-changed/no', 'config-changed/yes'


def group_budget():
    big = {'config-check': ('same', CHANGED_LATE, CHANGED_EARLY), 'compare': ('border', CHANGED_LATE, CHANGED_EARLY)}
    both_early = {'config-check': ('same', CHANGED_EARLY), 'compare': ('border', CHANGED_EARLY)}
    both_late = {'config-check': ('same', CHANGED_LATE), 'compare': ('border', CHANGED_LATE)}
    return [
        Budget('読む量 200 MiB(include 先の 1 つの大きさを 1 バイトずつ動かす)', layout_pad, set_pad(81), 1, 16_000_000, big),
        Budget('1 ファイル 16 MiB', layout_pad, set_pad(1), 1, PAD_LIMIT, both_early),
        Budget('plan-root の数 2,000', T.layout_clean,
               set_rows(ORIGINS, b'plan-root\t', lambda i, first: b'plan-root\t/x'), 5, 2100, both_early),
        Budget('使用先の root の候補の数 2,000', T.layout_clean,
               set_rows(CONTEXTS, b'root\t', lambda i, first: b'root\t0:0\t/nowhere/%d' % i), 5, 2100, both_late),
        Budget('使用先の行の数 2,000', T.layout_clean, set_rows(CONTEXTS, b'context\t', inactive_context), 1, 2100, both_early),
    ]


def budget_name(read, sub):
    """旧版か Rust の結果の名前。境界(Rust の 99 と、旧版が照合を通った物)は border にまとめる。"""
    if read.result.code == BOUNDARY:
        return 'border'
    name = verdict(read, sub)
    return 'border' if name == 'border0' else name


def run_budget(case, base, watch, outcome):
    """境目を Rust の 2 分探索で全部見つけ、その前後(n と n+1)で旧版と Rust を比べる。旧版の結果が前後で
    変わり、並びが実測と同じことを確かめる(境目が 1 つでもずれれば、前後のどちらかで旧版と違う)。"""
    prepared = Case(case.group, case.label, case.build, (None, None))
    world, records, env = prepare(prepared, base, watch)
    problems = []
    for sub in SUBS:
        seen = {}

        def probe(n):
            if n not in seen:
                case.set_n(records, world, n)
                seen[n] = budget_name(read_once(world, watch, records[1], OLD_READER, sub, env), sub)
            return seen[n]

        def search(low, high):
            if probe(low) == probe(high):
                return []
            if high - low == 1:
                return [low]
            middle = (low + high) // 2
            return search(low, middle) + search(middle, high)
        edges = search(case.low, case.high)
        chain = [probe(case.low)] + [probe(n + 1) for n in edges]
        if tuple(chain) != case.chains[sub]:
            problems.append(f'{sub}: 結果の並びが実測と違う: {chain}(境目 {edges})')
        for n in sorted({case.low, case.high, *edges, *(n + 1 for n in edges)}):
            case.set_n(records, world, n)
            before = surroundings(world, records)
            reads = {}
            for record in records:
                old, new = read_pair(world, watch, record, sub, env, prepared)
                reads[record.side, True], reads[record.side, False] = old, new
                after = surroundings(world, records)
                check_surroundings(before, after, f'{sub}(n={n})', objects=sub == 'config-check')
                before = after
                found = []
                judge_pair(old, new, sub, prepared, found)
                if budget_name(old, sub) != seen[n]:
                    found.append(f'旧版 {budget_name(old, sub)} / Rust {seen[n]}')
                problems += [f'{sub}(n={n}・記録 {record.side}): {p}' for p in found]
                outcome.reads += 1
            judge_records(reads, sub, problems)
        outcome.verdicts.append((case.group, f'{case.label}: {sub}', tuple(chain)))
    if problems:
        raise Mismatch('; '.join(problems[:10]))
    outcome.cases += 1


# ---- 信号(両方が起動する git の地点。旧版だけが起動する道具の地点は、固定期待と Rust の単体テストで見る) ----

SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
# /etc/gitconfig の有無は機械で違い、あると(空でも)隔離した git が 1 回増える。機械の物は読ませず、system の設定が
# ある配置と無い配置(GIT_CONFIG_SYSTEM の先のファイルの有無)の両方を、どの機械でも流す。
SIGNAL_SYSTEM = {'GIT_CONFIG_SYSTEM': '{base}/system.cfg'}
SIGNAL_LAYOUTS = {f'{name}{"" if there else "・system の設定なし"}':
                  T.with_files(build, {'system.cfg': b'[core]\n\tabbrev = 16\n'} if there else {}, env=SIGNAL_SYSTEM)
                  for there in (True, False)
                  for name, build in (('清潔', T.layout_clean), ('下のリポジトリと include', T.layout_signal_rich))}


class Signals:
    """1 つの配置と 1 つのサブコマンドで、隔離した git の起動の全部を順に止めて信号を送る件。"""

    def __init__(self, layout, sub, sig, count, ignored=False):
        self.group, self.layout, self.sub, self.sig = 'H 信号', layout, sub, sig
        self.count, self.ignored = count, ignored
        self.label = f'{sub}: {sig.name}{"(無視した起動)" if ignored else ""}({layout})'


# 配置ごとの地点の数(実測。旧版と Rust、config-check と compare で同じ)
SIGNAL_POINTS = {'清潔': 7, '下のリポジトリと include': 14, '清潔・system の設定なし': 6, '下のリポジトリと include・system の設定なし': 13}


def group_signal():
    cases = []
    for layout, count in SIGNAL_POINTS.items():
        for sub in SUBS:
            for sig in SIGNALS:
                cases.append(Signals(layout, sub, sig, count))
                cases.append(Signals(layout, sub, sig, count, ignored=True))
    return cases


def judge_signal(case, old, new, problems):
    """信号を送った旧版と Rust。ふつうの件と同じく、終了値・stdout・stderr・git の列を比べ、境界の印は
    judge_boundary に通す(旧版が照合の失敗で止まっていれば見落とし)。終わり方は件ごとに 1 つに決まる。"""
    judge_pair(old, new, case.sub, Case(case.group, case.label, None, (None, None)), problems)
    want = 20 if not case.ignored else 0 if case.sub == 'config-check' else BOUNDARY
    if new.result.code != want:
        problems.append(f'信号の後の終了値が {want} でない: {new.result.code}')


def run_signals(case, base, watch, outcome):
    prepared = Case(case.group, case.label, SIGNAL_LAYOUTS[case.layout], (None, None), subs=(case.sub,))
    world, records, env = prepare(prepared, base, watch)
    record = records[1]
    old, new = read_pair(world, watch, record, case.sub, env, prepared)     # 信号を送らない読み。地点の数を両方で測る
    points = [len([r for r in read.records if isolated(r)]) for read in (old, new)]
    if points != [case.count] * 2:
        raise Mismatch(f'信号の地点(隔離した git の起動)の数が固定と違う: 旧版 {points[0]}・Rust {points[1]} / 固定 {case.count}')
    total = case.count
    before = surroundings(world, records)
    problems = []

    def send(number, legacy, stop=None):
        died = [False]

        def during(process):
            try:
                watch.git.wait_stopped(number, timeout=60)
                if legacy:      # Rust には待たずに送る(どの時点で受けても 20 で終わること)
                    T.wait_settled(process.pid)
                os.kill(process.pid, case.sig)
                died[0], _ = T.support_proc.wait_state(process.pid, lambda s: s in T.support_proc.DEAD_STATES, 0.2)
            finally:
                watch.git.release(number)
        run = read_once(world, watch, record, legacy, case.sub, env, stop=stop, during=during, stop_at=(number,),
                        preexec=T.ignore_signal(case.sig) if case.ignored else None)
        stopped = next((r for r in run.records if r['seq'] == number), None)
        if stopped is None or not isolated(stopped):
            raise Mismatch(f'{number} 番目の起動が、隔離した git でない')
        if died[0] and (legacy or not T.writes_to_fifo(stopped)):
            raise Mismatch(f'{number} 番目: 解放の前に終わった(罠を後へ延ばさなかった)')
        return run
    # 無視した起動は、最後の地点だけで確かめる(どの地点でも、罠を置けないことは同じ)
    for number in range(total, total + 1) if case.ignored else range(1, total + 1):
        # read_pair と同じ順: Rust を先に流し、境界の印なら、旧版を境界で止める番号を決める
        new = send(number, OLD_READER)
        old = send(number, True, len(new.records) + 1 if new.result.code == BOUNDARY else None)
        after = surroundings(world, records)
        check_surroundings(before, after, f'{number} 番目の信号', objects=case.sub == 'config-check')
        before = after
        found = []
        judge_signal(case, old, new, found)
        problems += [f'{number} 番目: {p}' for p in found]
        outcome.reads += 1
    if problems:
        raise Mismatch('; '.join(problems[:10]))
    outcome.cases += 1


# ---- fd 0・1・2 を閉じた起動(08:55 の決定。旧版と Rust の固定期待をそれぞれ確かめ、互いには比べない) ----

CLOSED_FDS = FIXTURES / 'closed_fds.json'
CLOSED_SETS = ((0,), (1,), (2,), (0, 1, 2))
CLOSED_SCENARIOS = (('config-check 同じ', 'config-check', None),
                    ('config-check 設定の違い', 'config-check', append('repo/.git/config', CONFIG_ADD)),
                    ('compare 同じ', 'compare', None),
                    ('compare hooks の違い', 'compare', write('repo/.git/hooks/zz', b'z')))


def plain_text(data, world, record):
    data = scrub(data, record).replace(os.fsencode(str(world.base)), b'<base>')
    return data.decode('utf-8', 'surrogateescape')


def closed_fd_results(root):
    out = {}
    for name, sub, change in CLOSED_SCENARIOS:
        base = Path(root) / f'closed-{next_number():04d}'
        base.mkdir(parents=True)
        try:
            watch = Watch(base / 'watch')
            world, records, env = prepare(Case('', name, T.layout_clean, (None, None), change=change), base, watch)
            for fds in CLOSED_SETS:
                label = f'{name}: fd {",".join(map(str, fds))} を閉じた'
                out[label] = {}
                for side, legacy in (('old', True), ('rust', False)):
                    read = read_once(world, watch, records[1], legacy, sub, env, preexec=A.close_fds(fds))
                    left = [n for n in os.listdir(records[1].state) if n.startswith('.work-')]
                    out[label][side] = {'code': read.result.code, 'stdout': plain_text(read.result.stdout, world, records[1]),
                                        'stderr': plain_text(A.normalize(read.result, legacy).stderr, world, records[1]),
                                        'work_left': len(left)}
        finally:
            A.make_writable(base)
            shutil.rmtree(base, ignore_errors=True)
    return out


def run_closed_fds(root, outcome):
    fixed = fixed_json('closed_fds.json')['cases']
    now = closed_fd_results(root)
    for name in sorted(set(fixed) | set(now)):
        for side in ('old', 'rust'):
            want, have = fixed.get(name, {}).get(side), now.get(name, {}).get(side)
            if want != have:
                outcome.failures.append(f'H 閉じた fd/{name} の{side}: 固定期待と違う: {want} / {have}')
            else:
                outcome.cases += 1


# ---- 群 J(Mac。旧版の代わりに、基準の容器で測った固定期待と比べる) ----

MAC_FIXED = FIXTURES / 'mac_fixed.json'
MALFORMED = lines_edit(ORIGINS, twice(b'plan-admin\t'))
MAC_CASES = (
    # (名前, 変更, 記録の書き換え, 結果の名前)。名前は ASCII の小文字だけ
    ('same', None, None, ('same', 'border')),
    ('config', append('repo/.git/config', CONFIG_ADD), None, CONFIG),
    ('hooks', write('repo/.git/hooks/added', b'x\n', 0o755), None, HOOKS),
    ('missing', None, file_edit(ORIGINS, Path.unlink), MISSING),
    ('malformed', None, MALFORMED, CONFIG),
)


def layout_mac(base):
    """hooks の見本(git の版で変わる)を消した清潔な配置。"""
    world = T.layout_clean(base)
    hooks = world.repo / '.git/hooks'
    if hooks.exists():
        shutil.rmtree(hooks)
    hooks.mkdir()
    (hooks / 'pre-commit').write_bytes(HOOK)
    (hooks / 'pre-commit').chmod(0o755)
    return world


def mac_read(world, watch, record, sub, env, legacy):
    """固定期待と比べる形の結果。境界の後は比べない(旧版は止めた所まで)。"""
    if not legacy:
        read = read_once(world, watch, record, False, sub, env)
        if read.result.code != BOUNDARY:
            return read, {'code': read.result.code, 'stdout': plain_text(read.result.stdout, world, record),
                          'stderr': plain_text(read.result.stderr, world, record)}
        return read, {'code': 'border', 'stdout': plain_text(read.result.stdout, world, record),
                      'stderr': plain_text(without_boundary(read.result.stderr), world, record)}
    read = read_once(world, watch, record, True, sub, env)
    real = next((r['seq'] for r in read.records if not isolated(r)), None)
    if sub == 'compare' and real is not None:
        read = read_once(world, watch, record, True, sub, env, stop=real)
        return read, {'code': 'border', 'stdout': '', 'stderr': plain_text(read.border.stderr, world, record)}
    return read, {'code': read.result.code, 'stdout': plain_text(read.result.stdout, world, record),
                  'stderr': plain_text(A.normalize(read.result, True).stderr, world, record)}


def mac_world(base, watch, change, edit_record, legacy, build=layout_mac, extra=None):
    """take は 1 回(Mac では Rust、固定期待を書くときと Linux の照らしでは旧版も)。"""
    world = build(base / 'w')
    world.path_prefix = watch.path + world.path_prefix
    env = T.side_env(world, extra)
    records = [take(world, watch, old, env)[0] for old in ((True, False) if legacy else (False,))]
    for record in records:
        if edit_record is not None:
            edit_record(Path(record.state), world)
            reseal(record)
    if change is not None:
        change(world)
    return world, records, env


def mac_results(root, legacy, outcome=None):
    """固定期待の形の結果 {名前: {サブコマンド: 結果}}。legacy なら旧版の読み手で、旧版と Rust の両方の記録を読む。"""
    out = {}
    for name, change, edit_record, names in MAC_CASES:
        base = Path(root) / f'mac-{next_number():04d}'
        base.mkdir(parents=True)
        try:
            watch = Watch(base / 'watch')
            world, records, env = mac_world(base, watch, change, edit_record, legacy)
            out[name] = {}
            for sub, want in zip(SUBS, names):
                before = surroundings(world, records)
                got = []
                for record in records:
                    read, result = mac_read(world, watch, record, sub, env, legacy)
                    got.append(result)
                    if want.endswith('/yes') and read.records:
                        raise Mismatch(f'{name} の {sub}: GIT_SKIPPED=yes なのに git を {len(read.records)} 回起動した')
                check_surroundings(before, surroundings(world, records), f'{name} の {sub}', objects=sub == 'config-check')
                if any(result != got[0] for result in got):
                    raise Mismatch(f'{name} の {sub}: 記録で結果が違う: {got}')
                out[name][sub] = got[0]
        finally:
            A.make_writable(base)
            shutil.rmtree(base, ignore_errors=True)
    return out


def run_mac_fixed(root, outcome, legacy):
    """名前つきの 5 件を固定期待と比べる。"""
    fixed = fixed_json('mac_fixed.json')['cases']
    now = mac_results(root, legacy)
    for name in sorted(set(fixed) | set(now)):
        for sub in SUBS:
            want, have = fixed.get(name, {}).get(sub), now.get(name, {}).get(sub)
            if want is None or want != have:
                outcome.failures.append(f'J Mac/{name} の {sub}({"旧版" if legacy else "Rust"}):\n  固定期待 '
                                        f'{json.dumps(want, ensure_ascii=False)}\n  今 {json.dumps(have, ensure_ascii=False)}')
            else:
                outcome.cases += 1
                outcome.reads += 1


def judge_expected(read, sub, code, reason, launches, observed=True):
    """Rust の 1 回の結果が (終了値, REASON, git を起動するか) のとおりか。config-check の 0 は stdout の全部を、
    照合の失敗は GIT_SKIPPED の値も照らす。observed が偽なら、観測器を通していないので起動の数は見ない。"""
    fields = fields_of(read.result)
    if read.result.code != code or fields.get(b'REASON', b'').decode() != reason:
        raise Mismatch(f'{sub}: 終了値 {read.result.code}・stdout {readable(read.result.stdout)}\n  stderr {readable(read.result.stderr)}')
    if code == 0 and read.result.stdout != b'CONFIG=same\nGIT_SKIPPED=no\n':
        raise Mismatch(f'{sub}: 同じときの stdout が違う: {readable(read.result.stdout)}')
    if code == 33 and fields.get(b'GIT_SKIPPED') != (b'no' if launches else b'yes'):
        raise Mismatch(f'{sub}: GIT_SKIPPED が違う: {readable(read.result.stdout)}')
    if code == BOUNDARY:
        without_boundary(read.result.stderr)
        if read.result.stdout:
            raise Mismatch(f'{sub}: 境界で stdout に書いた: {readable(read.result.stdout)}')
    elif code == 0 and read.result.stderr or code == 33 and not re.fullmatch(
            rb'ERROR \[' + reason.encode() + rb'\] [^\n]+\n', read.result.stderr):
        raise Mismatch(f'{sub}: stderr が違う: {readable(read.result.stderr)}')
    if observed and bool(read.records) != launches:
        raise Mismatch(f'{sub}: git の起動が {len(read.records)} 回')
    if not all(isolated(r) for r in read.records) or read.copies:
        raise Mismatch(f'{sub}: 元のリポジトリへの git か cp を起動した')


def expect_read(world, watch, record, sub, env, code, reason, launches, observed=True):
    """Rust の結果を直に確かめる(旧版が無い Mac の件)。"""
    before = surroundings(world, [record])
    read = read_once(world, watch, record, False, sub, env)
    check_surroundings(before, surroundings(world, [record]), sub)
    judge_expected(read, sub, code, reason, launches, observed)
    return read


def layout_nfd(base):
    """名前が NFD(か + 濁点)の include 先と hooks のファイル。"""
    world = layout_mac(base)
    name = unicodedata.normalize('NFD', 'が') + '.cfg'
    (world.base / name).write_bytes(b'[core]\n\tabbrev = 11\n')
    append('repo/.git/config', b'[include]\n\tpath = {base}/' + name.encode() + b'\n')(world)
    (world.repo / '.git/hooks' / unicodedata.normalize('NFD', 'ぎ')).write_bytes(b'n\n')
    return world


# (名前, 配置, 変更, 渡す環境, config-check の (終了値, REASON, git を起動するか), compare の同じ組)
SELF_SAME = ((0, '', True), (BOUNDARY, '', True))
SELF_HOOKS = ((0, '', True), (33, 'hooks-changed', False))
SELF_CONFIG = ((33, 'config-changed', False), (33, 'config-changed', False))
SELF_CASES = (
    ('下のリポジトリと include', T.layout_signal_rich, None, {}, SELF_SAME),
    ('HEAD 無し', T.layout_no_head, None, {}, SELF_SAME),
    ('linked worktree', T.layout_worktree, None, {}, SELF_SAME),
    ('同じ中身の新しい設定のファイル', layout_mac, replace_same('repo/.git/config'), {}, SELF_SAME),
    ('.git のフォルダの置き換え', layout_mac, replace_dir('repo/.git'), {}, SELF_CONFIG),
    ('~/.gitconfig を作る', layout_mac, write('home/.gitconfig', CONFIG_ADD), {}, SELF_CONFIG),
    ('NFD の名前', layout_nfd, None, {}, SELF_SAME),
    ('NFD の名前の hooks を変える', layout_nfd,
     append('repo/.git/hooks/' + unicodedata.normalize('NFD', 'ぎ'), b'x'), {}, SELF_HOOKS),
    ('NFD の名前の include 先を変える', layout_nfd,
     append(unicodedata.normalize('NFD', 'が') + '.cfg', CONFIG_ADD), {}, SELF_CONFIG),
)


def self_case(root, outcome, name, build, change, extra, wants, system_git=''):
    """Rust の take の記録を、Rust の config-check と compare で読む。"""
    base = Path(root) / f'self-{next_number():04d}'
    base.mkdir(parents=True)
    try:
        watch = Watch(base / 'watch')
        world = build(base / 'w')
        if system_git:      # 標準の git を PATH の先頭に置く(take と 1 回目の読み手は観測器を通さない)
            world.path_prefix = [os.path.dirname(system_git)]
        else:
            world.path_prefix = watch.path + world.path_prefix
        env = T.side_env(world, extra)
        record, _ = take(world, watch, False, env)
        if change is not None:
            change(world)
        for sub, (code, reason, launches) in zip(SUBS, wants):
            try:
                expect_read(world, watch, record, sub, env, code, reason, launches, observed=not system_git)
                if system_git:      # 同じ git を観測器を通してもう 1 回読み、起動の有無も確かめる
                    through = Watch(base / f'watch-{sub}', git=system_git)
                    world.path_prefix = [*through.path, os.path.dirname(system_git)]
                    expect_read(world, through, record, sub, T.side_env(world, extra), code, reason, launches)
                    world.path_prefix = [os.path.dirname(system_git)]
                outcome.cases += 1
            except Mismatch as error:
                outcome.failures.append(f'J Mac/{name}: {error}')
    except Exception as error:  # noqa: BLE001
        outcome.failures.append(f'J Mac/{name}: {type(error).__name__}: {error}')
    finally:
        A.make_writable(base)
        shutil.rmtree(base, ignore_errors=True)


def run_mac(root, outcome):
    for case in SELF_CASES:
        self_case(root, outcome, *case)


SELF_COUNT = 2 * len(SELF_CASES)

# ---- 標準の git(Mac の /usr/bin/git は Xcode の版で、道具の要件の下限より古いことがある) ----

SYSTEM_GIT = '/usr/bin/git'
SYSTEM_GIT_NEEDED = (2, 42)         # plugins/dev-workflow/hooks/tool-requirements.tsv の git の下限
OLD_GIT_LINE = 'git version 2.39.5 (Apple Git-154)'
# `git var GIT_CONFIG_SYSTEM` を知らない古い git のまね。版の表示と、その 1 つの失敗だけを変える
OLD_GIT = f"""#!/bin/sh
case " $* " in
  *" var GIT_CONFIG_SYSTEM ") echo "usage: git var (-l | <variable>)" >&2; exit 129 ;;
  *" --version "|*" version ") echo "{OLD_GIT_LINE}"; exit 0 ;;
esac
exec "{{real}}" "$@"
"""
SYSTEM_CASES = (('', None, SELF_SAME), (' で設定の違い', append('repo/.git/config', CONFIG_ADD), SELF_CONFIG))
SYSTEM_COUNT_NEW = 2 * len(SYSTEM_CASES)
SYSTEM_COUNT_OLD = 1 + SYSTEM_COUNT_NEW


def write_old_git(directory):
    path = Path(directory) / 'git'
    path.parent.mkdir(parents=True)
    path.write_text(OLD_GIT.format(real=OBS.real_tool('git')))
    path.chmod(0o755)
    return str(path)


def system_git_version(path):
    """(出した 1 行, (版の 1 つ目, 2 つ目))。読めなければ不合格(どちらの期待で見るかを、take の成否では選ばない)。"""
    done = subprocess.run([path, '--version'], capture_output=True, stdin=subprocess.DEVNULL, timeout=120)
    found = re.match(rb'git version (\d+)\.(\d+)', done.stdout)
    if done.returncode != 0 or found is None:
        raise Mismatch(f'{path} の版を読めない(終了値 {done.returncode}): {readable(done.stdout)}\n  {readable(done.stderr)}')
    return done.stdout.decode('utf-8', 'backslashreplace').strip(), (int(found.group(1)), int(found.group(2)))


def refused_take(root, system_git, legacy):
    """古い git での take の結果。記録と印を残さないことも、置き場に残った名前で見る。"""
    base = Path(root) / f'refused-{next_number():04d}'
    base.mkdir(parents=True)
    try:
        world = layout_mac(base / 'w')
        world.path_prefix = [os.path.dirname(system_git)]
        run = T.run_take(world, legacy, Watch(base / 'watch'), env_entries=T.side_env(world))
        place = world.xdg / 'dev-workflow'

        def text(data):
            return data.replace(os.fsencode(str(world.base)), b'<base>').decode('utf-8', 'surrogateescape')
        return {'code': run.result.code, 'stdout': text(run.result.stdout), 'stderr': text(run.result.stderr),
                'left': sorted(os.listdir(place)) if place.exists() else []}
    finally:
        A.make_writable(base)
        shutil.rmtree(base, ignore_errors=True)


def check_refused(root, outcome, system_git, legacy):
    want, have = fixed_json('old_git.json')['take'], refused_take(root, system_git, legacy)
    if want != have:
        raise Mismatch(f'古い git での {"旧版" if legacy else "Rust"} の take が固定期待と違う:\n  固定期待 '
                       f'{json.dumps(want, ensure_ascii=False)}\n  今 {json.dumps(have, ensure_ascii=False)}')
    outcome.cases += 1


def run_system_git(root, outcome, system_git):
    """標準の git で、Rust の take と読み手を確かめる。期待は git の版だけで分ける。"""
    line, version = system_git_version(system_git)
    old = version < SYSTEM_GIT_NEEDED
    print(f'S3I-C: {system_git} の版: {line}({".".join(map(str, SYSTEM_GIT_NEEDED))} {"より古い" if old else "以上"})', flush=True)
    extra = {}
    if old:     # system 設定の場所を返せないので止まる。旧版の案内の「選べる実行条件 1」を付ければ流せる
        check_refused(root, outcome, system_git, False)
        extra = {'GIT_CONFIG_NOSYSTEM': '1'}
    for label, change, wants in SYSTEM_CASES:
        self_case(root, outcome, f'{system_git}{label}', layout_mac, change, extra, wants, system_git=system_git)
    expected = SYSTEM_COUNT_OLD if old else SYSTEM_COUNT_NEW
    if outcome.cases != expected and not outcome.failures:
        outcome.failures.append(f'標準の git: 確かめた数が固定と違う: 固定 {expected} / 今 {outcome.cases}')


def run_old_git(root, outcome):
    """古い git のまねで、版が古いときの道を流す(標準の git が新しい機械でも、両方の道を確かめる)。"""
    run_system_git(root, outcome, write_old_git(Path(root) / 'old-git'))


FIXED_COUNT = 2 * len(MAC_CASES)
SIGNED_COUNT = FIXED_COUNT + 2


def run_old_git_legacy(root, outcome):
    """固定期待 old_git.json が、今の旧版の結果と同じこと(基準の容器で流す)。"""
    check_refused(root, outcome, write_old_git(Path(root) / 'old-git-legacy'), True)


def run_signed(root, outcome):
    """署名後の実行物: 名前つきの 5 件と、Rust の take の記録を config-check と compare で読む 2 件。"""
    run_mac_fixed(root, outcome, False)
    self_case(root, outcome, *SELF_CASES[0])


# ---- 旧 selftest(config-check を Rust へ、compare は先に Rust・99 なら旧版へ) ----

SELFTEST_IDS = ('A', 'B1', 'B2', 'B3', 'B4', 'B5', 'B6', 'B7', 'B8', 'B9', 'B10', 'B11', 'B12', 'C10', 'D1', 'D2', 'D3', 'D4', 'D5',
                'D6', 'E1', 'E2', 'E3', 'E4', 'E5', 'E6', 'E7', 'E8', 'E9', 'E10', 'F1', 'F2', 'F3', 'F4', 'F5', 'F6', 'G',
                'H1', 'I', 'K', 'M1', 'M2', 'M3', 'M4', 'M5', 'M6', 'M7', 'M9', 'M10', 'M11', 'M12', 'M14', 'M15', 'M16',
                'M18', 'M20', 'M21', 'M22', 'M23', 'M24', 'M25', 'M26', 'N1', 'N2', 'N3', 'N6', 'N7', 'N8', 'N10', 'N11', 'N12')
SELFTEST_MIN_RUST_LINES = 1168         # Rust を通った起動を含む確かめの行の最低件数(基準の容器の実測)
MISSED_CODE = 98
MISSED_MARK = 'MISSED [s3i-c-selftest]'
WRAPPER = """#!/usr/bin/env bash
# S3I-C の Rust 流しの包み。config-check は Rust の検査専用入口へ。compare は先に Rust を流し、境界の印(99)なら
# 旧版を流す。旧版の REASON が照合の失敗なら、Rust が違いを見落としたので、固有の終了値と印で落とす。ほかの
# サブコマンドは旧版へ渡す(Rust 流しは S3I-A と S3I-B の比較器で見る)。
case "${{1-}}" in
  config-check) printf 'config-check\\n' >> '{log}'; exec '{rust}' "$@" ;;
  compare)
    printf 'compare\\n' >> '{log}'
    s3ic_dir="$(mktemp -d '{tmp}/w-XXXXXX')" || exit 97
    '{rust}' "$@" >"$s3ic_dir/o" 2>"$s3ic_dir/e"; s3ic_rc=$?
    if [ "$s3ic_rc" -ne {boundary} ]; then cat "$s3ic_dir/o"; cat "$s3ic_dir/e" >&2; exit "$s3ic_rc"; fi
    bash '{old}' "$@" >"$s3ic_dir/o" 2>"$s3ic_dir/e"; s3ic_rc=$?
    s3ic_reason="$(sed -n 's/^REASON=//p' "$s3ic_dir/o")"
    case "$s3ic_reason" in
      {reasons})
        printf '%s\\n' "$s3ic_reason" >> '{missed}'
        printf '%s Rust は 99・旧版は %s\\n' '{mark}' "$s3ic_reason" >&2; exit {code} ;;
    esac
    cat "$s3ic_dir/o"; cat "$s3ic_dir/e" >&2; exit "$s3ic_rc" ;;
  *) exec bash '{old}' "$@" ;;
esac
"""


def write_wrapper(directory, rust):
    directory.mkdir(parents=True, exist_ok=True)
    paths = {'log': directory / 'rust.log', 'missed': directory / 'missed.log', 'tmp': directory / 'tmp'}
    paths['tmp'].mkdir()
    head = WRAPPER.format(old=OLD, rust=rust, boundary=BOUNDARY, reasons='|'.join(CHECK_REASONS), mark=MISSED_MARK,
                          code=MISSED_CODE, **paths).encode()
    path = directory / 'wrapper.sh'
    path.write_bytes(head + 'exit 99\n# ---- 以下は旧版の本文(実行されない) ----\n'.encode() + OLD.read_bytes())
    path.chmod(0o755)
    return path, paths


def selftest_once(case_id, root, rust):
    """1 つの ID を旧版流し(rust=False)か Rust 流しで流す。((ID, 行, Rust への起動), 見落とし)。"""
    directory = Path(root) / f'selftest-{case_id}-{"rust" if rust else "old"}'
    directory.mkdir(parents=True)
    if not rust:
        return A.run_selftest(None, [case_id], directory)[0], []
    wrapper, paths = write_wrapper(directory / 'wrap', T.FIXTURE)
    got = A.run_selftest(wrapper, [case_id], directory, paths['log'])[0]
    missed = paths['missed'].read_text().splitlines() if paths['missed'].exists() else []
    return got, missed


def run_selftests(root, outcome, jobs, ids=SELFTEST_IDS, dump=None):
    allowed = {(e['case'], e['line']) for e in fixed_json('selftest_allowed.json')['items']}
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        old = [pool.submit(selftest_once, i, root, False) for i in ids]
        rust = [pool.submit(selftest_once, i, root, True) for i in ids]
        old, rust = [f.result() for f in old], [f.result() for f in rust]
    if dump:
        Path(dump).write_text(json.dumps([{'case': c, 'line': A.selftest_text_key(t), 'reason': ''} for (_, lines, _), _ in rust
                                          for v, c, t in lines if v == 'FAIL'], ensure_ascii=False, indent=1) + '\n')
    lines, old_only, problems = A.judge_selftest([r for r, _ in old], [r for r, _ in rust], allowed, SELFTEST_MIN_RUST_LINES)
    for case_id, (_, missed) in zip(ids, rust):
        if missed:      # 許す一覧に入れられない
            problems.append(f'{case_id}: Rust が 99 を返したのに、旧版は照合で止まった(違いの見落とし): {missed}')
    outcome.failures += [f'旧 selftest: {p}' for p in problems]
    outcome.cases += len(ids) if not problems else 0
    print(f'S3I-C: 旧 selftest: {len(ids)} 個の ID・Rust を通った行 {lines} 件(最低 {SELFTEST_MIN_RUST_LINES} 件)・'
          f'旧版だけの行 {old_only} 件', flush=True)


# ---- 固定 ----

# 固定ファイルの sha256。ファイルだけを書き換えても通らないようにする。
FIXED_PINS = {
    'case_lists.json': 'a692f688b0ec10807035e91ecf3604cdfa319f57f8c9ef76d829bc1ff33e08c4',
    'verdicts.json': '4a4dda51f7e910e3e64af31c59dcef67a7878c02691cf52af9706567c9e1df58',
    'closed_fds.json': '22cbd24fe518e9e756ad60c0a546ca01c7f616de5e803d4b505cd5e88c96efb4',
    'mac_fixed.json': '8e832f52a4a21851ada2bfe54e720fe0d42a25d94f6ae1c3a322ca32f4233568',
    'old_git.json': 'e7a68030ccbfa4d941e57db3bf1f0188f6bbee95214dc40a95a4f38758776050',
    'selftest_allowed.json': '81f51b8471339f8198d103c83834b1566f8ac8ae4fe35cb77f870558ec0e262b',
}


def fixed_json(name):
    data = (FIXTURES / name).read_bytes()
    if hashlib.sha256(data).hexdigest() != FIXED_PINS[name]:
        raise AssertionError(f'{name} の sha256 が、比較器の中の固定と違う')
    return json.loads(data)


# ---- 範囲と main ----

GROUPS = (group_same, group_config, group_allowed, group_plan, group_hooks, group_context, group_record, group_output,
          group_startup, group_child_env)


def full_cases():
    """範囲 full の、旧版と Rust を直接比べる件の一覧(件, 流し方)。"""
    cases = [(c, run_budget) for c in group_budget()] + [(c, run_signals) for c in group_signal()]
    return cases + [(c, run_quad) for g in GROUPS for c in g()]


def case_lists():
    out = {}
    for case, _ in full_cases():
        out.setdefault(case.group, []).append(case.label)
    return {name: {'count': len(labels), 'labels_sha256': hashlib.sha256('\n'.join(labels).encode()).hexdigest()}
            for name, labels in out.items()}


def summary(outcomes):
    """群ごとの件数・比べた組の数と、群 G(GIT_SKIPPED=yes)の件数。"""
    out = {}
    for case, outcome in outcomes:
        row = out.setdefault(case.group, {'cases': 0, 'reads': 0, 'skipped': {s: 0 for s in SUBS}})
        row['cases'] += outcome.cases
        row['reads'] += outcome.reads
        for sub in SUBS:
            row['skipped'][sub] += outcome.skipped[sub]
    return out


def check_fixed_counts(outcomes, fixed, verdicts, problems):
    now = summary(outcomes)
    for name in sorted(set(fixed['groups']) | set(now)):
        want, got = fixed['groups'].get(name), now.get(name)
        if want != got:
            problems.append(f'群 {name} の件数が固定と違う: 固定 {want} / 今 {got}')
    lists = case_lists()
    if fixed['lists'] != lists:
        problems.append(f'件の一覧が固定と違う: {[k for k in set(lists) | set(fixed["lists"]) if lists.get(k) != fixed["lists"].get(k)]}')
    got = verdict_map(outcomes)
    for key in sorted(set(got) | set(verdicts)):
        if got.get(key) != verdicts.get(key):
            problems.append(f'旧版の結果が固定と違う: {key}: 固定 {verdicts.get(key)} / 今 {got.get(key)}')


def verdict_map(outcomes):
    return {f'{group}/{label}': list(names) for _, o in outcomes for group, label, names in o.verdicts}


SELF_TESTS = HERE / 'test_implement_guard_compare.py'
SUBJECT = 'implement_guard_compare_subject'     # 自己検査が、読み込み済みの比較器を受け取る sys.modules の名前


def run_self_tests(problems, not_run, path=SELF_TESTS):
    """比較器自身の検査を、どの範囲でも流す(S3I-B の比較器の run_self_tests と同じ形)。"""
    this = sys.modules[__name__]
    if SUBJECT in sys.modules:
        raise AssertionError('比較器の自己検査の中から、同じ自己検査を流そうとした')
    kept = [(m, n, getattr(m, n)) for m, names in ((this, ('REQUIRE_STRACE', 'OLD_READER')), (T, ('FIXTURE', 'BASH')),
                                                   (A, ('FIXTURE', 'BASH', 'TOOLS'))) for n in names]
    sys.modules[SUBJECT] = this
    try:
        module = load(path, 'implement_guard_compare_self_tests')
        suite = unittest.defaultTestLoader.loadTestsFromModule(module)
        result = unittest.TextTestRunner(stream=sys.stderr, verbosity=1).run(suite)
    finally:
        del sys.modules[SUBJECT]
        for module, name, value in kept:
            setattr(module, name, value)
    not_run.extend(f'比較器の自己検査 {test.id().rsplit(".", 1)[-1]}: {reason}' for test, reason in result.skipped)
    ran = result.testsRun - len(result.skipped)
    print(f'S3I-C: 比較器の自己検査: {ran} 件(省いた {len(result.skipped)} 件)', flush=True)
    if not result.wasSuccessful() or ran <= 0:
        problems.append(f'比較器の自己検査が通らない(流した {ran} 件)')


def run_all(cases, root, jobs):
    """件を並べて流し、(件, 結果)を一覧の順に返す。"""
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = [(case, pool.submit(run_one, case, root, runner)) for case, runner in cases]
        return [(case, future.result()) for case, future in futures]


def write_json(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + '\n', encoding='utf-8')


def main(argv=None):
    global REQUIRE_STRACE, OLD_READER
    parser = argparse.ArgumentParser(description='S3I-C: config-check と、compare の照合の旧版と Rust の比較')
    parser.add_argument('--fixture', required=True)
    parser.add_argument('--scope', choices=('full', 'mac', 'signed'))
    parser.add_argument('--require-strace', action='store_true')
    parser.add_argument('--jobs', type=int, default=JOBS)
    parser.add_argument('--group', action='append', default=[], help='開発用: 名前がこの文字列で始まる群だけ(終了値 3)')
    parser.add_argument('--case', action='append', default=[], help='開発用: ラベルに含む文字列(終了値 3)')
    parser.add_argument('--skip-self-tests', action='store_true', help='開発用: 自己検査を流さない(終了値 3)')
    parser.add_argument('--old-reader', action='store_true', help='開発用: Rust の読み手の代わりに旧版を使う(終了値 3)')
    parser.add_argument('--dump-selftest', help='開発用: 旧 selftest の Rust 流しの FAIL を書き出す(終了値 3)')
    parser.add_argument('--write-fixed', metavar='フォルダ', help='基準の容器で、固定期待と件数を書き出す(終了値 3)')
    args = parser.parse_args(argv)
    OLD_READER = args.old_reader
    REQUIRE_STRACE = args.require_strace
    T.REQUIRE_STRACE = REQUIRE_STRACE
    T.FIXTURE = A.FIXTURE = A.fixture_path(args.fixture)
    scope = args.scope or ('full' if LINUX else 'mac')
    if sys.version_info[:2] != (3, 10):
        raise SystemExit('S3I-C: Python 3.10 系で流す')
    if os.geteuid() == 0:
        raise SystemExit('S3I-C: root 以外の利用者で流す')
    T.check_sources()
    narrowed = bool(args.group or args.case or args.skip_self_tests or args.old_reader or args.dump_selftest or args.write_fixed)
    started = time.monotonic()
    problems, not_run, results = [], [], {}
    if not args.skip_self_tests and not args.write_fixed:
        run_self_tests(problems, not_run)

    def wanted(group):
        return not args.group or any(group.startswith(g) for g in args.group)

    def stage(name, kind, expected, function, *rest):
        """1 件ずつ流す群。expected は確かめた数の固定(None は決めない)。"""
        if not wanted(name) or args.case:
            return
        outcome = Outcome()
        begun = time.monotonic()
        try:
            function(root, outcome, *rest)
        except Exception as error:  # noqa: BLE001
            outcome.failures.append(f'{name}: {type(error).__name__}: {error}')
        outcome.seconds = time.monotonic() - begun
        if expected is not None and outcome.cases != expected and not outcome.failures:
            outcome.failures.append(f'{name}: 確かめた数が固定と違う: 固定 {expected} / 今 {outcome.cases}')
        results[name] = (kind, [outcome])
    root = str(A.work_root())
    try:
        A.TOOLS = A.Tools(Path(root) / 'tools')
        T.BASH = A.BASH = A.find_bash4()
        if REQUIRE_STRACE and not T.strace_works():
            problems.append('strace が使えない(--require-strace)')
        if scope == 'signed':
            stage('signed', 'self', SIGNED_COUNT, run_signed)
        elif scope == 'mac':
            stage('J Mac(固定期待)', 'self', FIXED_COUNT, run_mac_fixed, False)
            stage('J Mac', 'self', SELF_COUNT, run_mac)
            stage('J Mac(標準の git)', 'self', None, run_system_git, SYSTEM_GIT)
            stage('J Mac(古い git のまね)', 'self', SYSTEM_COUNT_OLD, run_old_git)
            not_run.append('旧版との直接の比較(範囲 full。Mac には bash 4.0 以上が無い)')
        else:
            if T.BASH is None:
                raise SystemExit('S3I-C: 範囲 full には bash 4.0 以上が要る')
            different = A.baseline()
            if different:
                problems.append(f'基準の版と違う道具がある(範囲 full は基準の環境で流す): {different}')
            cases = [(c, r) for c, r in full_cases() if wanted(c.group) and (
                not args.case or any(x in c.label for x in args.case))]
            outcomes = run_all(cases, root, args.jobs)
            for case, outcome in outcomes:
                results.setdefault(case.group, ('compare', []))[1].append(outcome)
            if git_version() >= (2, 45):
                for case, outcome in run_all([(c, run_quad) for c in group_reftable()], root, args.jobs):
                    results.setdefault(case.group, ('compare', []))[1].append(outcome)
            else:
                not_run += [f'{c.group}/{c.label}: git が 2.45 より古い' for c in group_reftable()]
            if args.write_fixed:
                out = Path(args.write_fixed)
                out.mkdir(parents=True, exist_ok=True)
                write_json(out / 'case_lists.json', {'groups': summary(outcomes), 'lists': case_lists()})
                write_json(out / 'verdicts.json', verdict_map(outcomes))
                write_json(out / 'mac_fixed.json', {'about': '旧版の結果(基準の容器で書き出した。Mac では Rust の結果と'
                                                    '照らす)', 'cases': mac_results(root, True)})
                write_json(out / 'old_git.json', {'about': '`git var GIT_CONFIG_SYSTEM` を知らない古い git での旧版の take の結果'
                                                  '(基準の容器で書き出した)',
                                                  'take': refused_take(root, write_old_git(Path(root) / 'old-git'), True)})
                write_json(out / 'closed_fds.json', {'about': '08:55 の決定: 起動時に閉じた fd 0〜2 は、旧版と Rust の固定'
                                                     '期待をそれぞれ記録し、互いには比べない', 'cases': closed_fd_results(root)})
            else:
                if not narrowed or args.skip_self_tests and not (args.group or args.case or args.old_reader):
                    check_fixed_counts(outcomes, fixed_json('case_lists.json'), fixed_json('verdicts.json'), problems)
                stage('H 閉じた fd', 'self', 2 * len(CLOSED_SETS) * len(CLOSED_SCENARIOS), run_closed_fds)
                stage('J Mac(旧版の固定期待)', 'self', FIXED_COUNT, run_mac_fixed, True)
                stage('J Mac(固定期待)', 'self', FIXED_COUNT, run_mac_fixed, False)
                stage('J Mac', 'self', SELF_COUNT, run_mac)
                stage('J Mac(標準の git)', 'self', None, run_system_git, SYSTEM_GIT)
                stage('J Mac(古い git のまね)', 'self', SYSTEM_COUNT_OLD, run_old_git)
                stage('J 旧版(古い git のまね)', 'self', 1, run_old_git_legacy)
                stage('旧 selftest', 'self', len(SELFTEST_IDS), run_selftests, args.jobs, SELFTEST_IDS, args.dump_selftest)
    finally:
        A.make_writable(root)
        shutil.rmtree(root, ignore_errors=True)
    compared = checked = traced = 0
    skipped = {s: 0 for s in SUBS}
    for name, (kind, outcomes) in results.items():
        total = Outcome()
        for outcome in outcomes:
            total.add(outcome)
        slow = max(o.seconds for o in outcomes)
        print(f'S3I-C: 群 {name}: {total.cases} 件・組 {total.reads}・失敗 {len(total.failures)} 件・いちばん長い件 {slow:.1f} 秒')
        for failure in total.failures:
            print(f'  異常: {failure}')
        problems += total.failures
        not_run += total.not_run
        traced += total.traced
        for sub in SUBS:
            skipped[sub] += total.skipped[sub]
        if kind == 'compare':
            compared += total.reads
        else:
            checked += total.cases
    print(f'S3I-C: 群 G(GIT_SKIPPED=yes で git が 0 回): config-check {skipped["config-check"]} 組・compare '
          f'{skipped["compare"]} 組・strace で確かめた {traced} 件')
    if scope == 'full' and not narrowed and T.strace_works() and traced == 0:
        problems.append('strace の件が 0 件')
    if compared == 0 and checked == 0:
        problems.append('比べた件数が 0')
    for item in not_run:
        print(f'S3I-C: 未実施: {item}')
    known = [f for _, outcomes in results.values() for o in outcomes for f in o.failures]
    for problem in problems:
        if problem not in known:
            print(f'異常: {problem}')
    print(f'S3I-C: 結果({SYSTEM}・{scope}): 旧版と比べた {compared} 組・それ以外で確かめた {checked} 件・未実施 {len(not_run)} 項目・'
          f'問題 {len(problems)} 件・{time.monotonic() - started:.1f} 秒')
    if problems:
        return 1
    if narrowed:
        print('S3I-C: 開発用の指定で流したので、合格に数えない(終了値 3)')
        return 3
    return 0


if __name__ == '__main__':
    sys.exit(main())
