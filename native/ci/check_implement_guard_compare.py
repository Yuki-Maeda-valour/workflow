#!/usr/bin/env python3
"""S3I-C・S3I-C2 の専用比較。旧版 implement-guard.sh(sha256 42f34a93…)の config-check と compare の全部を変えずに
流し、検査専用入口 implement_guard_contract と比べる。

- 1 つの配置で、旧版と Rust の take を続けて流して記録 O と R を作り、変更を 1 回だけ当て、写さずに 4 通り
  (旧版と Rust の記録 × 旧版と Rust の読み手)を読む(写すとフォルダの番号が変わり、それだけで config-changed になる)。
- 毎回比べるもの: 終了値・stdout・stderr・git の列(順・回数・argv・環境の集合・cwd・fd・信号・umask)・記録の
  バイト(`.work-*` が残らないことを含む)・元のリポジトリと HOME の前後。Rust は cp を起動しない。
- compare は元のリポジトリの objects を足しうる(使い捨ての index の write-tree)。読むたびに元の集合へ戻し、旧版と
  Rust が足した名前の集合が同じことを確かめる。
- 旧版の結果には短い名前を付け(verdict)、件の狙いと、固定した一覧(verdicts.json)の両方と照らす。変更が
  当たらなかった件を合格にしないため。群 L〜P の件は、狙いの名前を必ず持つ。
- 比較の前提の外は、設定ファイルが実行の途中で /proc/self の下のような特別なファイルへ差し替わった形だけ(群
  「O 特別なファイル」。下のリポジトリの作業ファイルが同じリンクに替わった形も含む)。Rust の結果(33)を固定し、旧版の結果は
  記録に出す。
- Rust が終了値 99(消した境界の印)を返したら、どの件でも不合格。実行物とソースに印の文字が無いことも見る。
- 旧版が GIT_SKIPPED=yes を出した件は、群 G として全部数える(git 0 回。Linux では strace で Rust の execve が
  最初の 1 回だけ)。件数は、比較器の中の固定と照らす。
- 部品(起動器・観測器・配置・正規化・群ごとの後始末)は、S3I-B の比較器(check_implement_guard_take.py)の物を使う。
- 範囲: full(Linux。全部の群)・mac(群 J)・signed(署名後の実行物。群 J の名前つきの件と、記録を読む 2 件)。
"""
import argparse
import dataclasses
import functools
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import resource
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
import types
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
support_git = A.support_git


def quiet_git(cwd, *args, _git=T.git, **kwargs):
    """配置の git に、手入れを止める指定を付ける(#600)。"""
    return _git(cwd, *support_git.QUIET, *args, **kwargs)


T.git = quiet_git   # この比較器が自分のために読み込んだ T だけに効く(new_world も T.git を使う)
LINUX = T.LINUX
SYSTEM = T.SYSTEM
RETIRED_CODE = 99           # 消した境界の印の終了値。Rust が返したら、どの件でも不合格
RETIRED_MARK = b's3i-c-boundary'
SUBS = ('config-check', 'compare')
JOBS = max(4, min(12, os.cpu_count() or 4))     # 同時に流す件の数(CI の機械の CPU は 4 個)
REQUIRE_STRACE = False
OLD_READER = False          # 開発用: Rust の読み手の代わりに旧版を使う(比較器だけを固めるとき。終了値 3)

# 取り直しの前の照合の失敗の REASON。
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
    text: tuple = ()            # 比べる形にした (stdout, stderr)
    records: list = dataclasses.field(default_factory=list)     # 観測器の git の記録(比べる形にする前)

    @property
    def result(self):
        return self.run.result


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


def reader_argv(sub, world, record, run_rc='0'):
    argv = [sub, '--cwd', str(world.cwd), '--state', record.state, '--manifest-sha256', record.man,
            '--snapshot-sha256', record.snap]
    return argv + (['--run-rc', run_rc] if sub == 'compare' else [])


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


def read_once(world, watch, record, legacy, sub, env, *, run_rc='0', **kw):
    """記録 record を 1 回、最後まで読む。"""
    run = T.run_take(world, legacy, watch, env_entries=env, argv=reader_argv(sub, world, record, run_rc), **kw)
    run.state = record.state
    records = watch.records()
    launches, _ = T.normalize_launches([mask_record(r) for r in records], run, world)
    out, err = T.text_of(run.result, run)
    return Read(run, launches, len(watch.copies()), (mask_work(out), mask_work(err)), records)


def scrub(data, record):
    return mask_work(data.replace(os.fsencode(os.path.basename(record.state)), b'<guard>'))


# ---- 旧版の結果の名前 ----

def fields_of(result):
    return dict(line.split(b'=', 1) for line in result.stdout.splitlines() if b'=' in line)


WORKTREE_CLASSES = ('tracked-diff', 'status', 'submodule', 'untracked-added', 'untracked-changed', 'untracked-removed')
GITMETA_CLASSES = ('head', 'index-tree', 'branch', 'refs', 'stash', 'hooks', 'config')
RESULT_CODES = {'normal': 0, 'takeover': 31, 'fallback': 32}
PASSED = '照合は同じ'          # 件の狙い: 照合を通って取り直しへ進んだ(その先の結果は verdicts.json の固定が見る)


def judged(result, worktree, gitmeta, changes, bases):
    return (f'{result} 作業ツリー={worktree} git メタ={gitmeta} 変化=[{" ".join(changes)}]'
            + (f' 退避=[{" ".join(bases)}]' if bases else ''))


def named(*changes, base=(), run_rc='1', gitmeta=None):
    """件の狙いの名前。変化の分類の並びと退避の値の並びから、旧版の決定表どおりに作る。"""
    assert set(changes) <= {*WORKTREE_CLASSES, *GITMETA_CLASSES}, changes
    worktree = 'yes' if set(changes) & set(WORKTREE_CLASSES) else 'no'
    gitmeta = gitmeta or ('yes' if set(changes) & set(GITMETA_CLASSES) else 'no')
    result = 'normal' if not run_rc.strip('0') else 'takeover' if 'yes' in (worktree, gitmeta) else 'fallback'
    return judged(result, worktree, gitmeta, changes, base)


def failed(reason):
    """取り直しの失敗の件の狙いの名前。"""
    return f'retake-failed/no: {reason or "(理由なし)"}'


def retake_reason(stderr):
    """`ERROR [retake-failed]` の行の理由。パスと git の文(版で変わる)は外す。行が 1 つでなければ失敗にする。"""
    found = re.findall(rb'^ERROR \[retake-failed\] (.*)$', stderr, re.M)
    if len(found) != 1:
        raise Mismatch(f'retake-failed の行が {len(found)} 個: {readable(stderr)}')
    text = found[0].decode('utf-8', 'backslashreplace')
    head = '5 要素を取り直せない: '
    return (text[len(head):] if text.startswith(head) else text).split(': ')[0] or '(理由なし)'


def verdict(read, sub):
    """旧版の結果の短い名前: same・<REASON>/<GIT_SKIPPED>・retake-failed/<GIT_SKIPPED>: <理由>・判定(RESULT・2 つの
    yes/no・CHANGE の分類の列・BASE の値の列)・rc <数>。"""
    result = read.result
    fields = fields_of(result)
    if sub == 'config-check' and result.code == 0 and result.stdout == b'CONFIG=same\nGIT_SKIPPED=no\n':
        return 'same'
    reason = fields.get(b'REASON', b'').decode()
    if result.code == 33 and reason:
        name = f'{reason}/{fields.get(b"GIT_SKIPPED", b"-").decode()}'
        return f'{name}: {retake_reason(result.stderr)}' if reason == 'retake-failed' else name
    word = fields.get(b'RESULT', b'').decode()
    if sub == 'compare' and RESULT_CODES.get(word) == result.code and not reason:
        lines = result.stdout.split(b'\n')
        changes = [line[len(b'CHANGE='):].split(b'\t')[0].decode() for line in lines if line.startswith(b'CHANGE=')]
        bases = [line.rsplit(b'\t', 1)[-1].decode() for line in lines if line.startswith(b'BASE=')]
        return judged(word, fields.get(b'WORKTREE_CHANGED', b'-').decode(), fields.get(b'GITMETA_CHANGED', b'-').decode(),
                      changes, bases)
    return f'rc {result.code}'


def passed(name):
    """照合を通って取り直しへ進んだ結果の名前か。"""
    return name.split(' ')[0] in RESULT_CODES or name.startswith('retake-failed/')


def expected_name(want, name):
    return want is None or name == want or want == PASSED and passed(name)


# ---- ケース ----

@dataclasses.dataclass
class Case:
    group: str
    label: str
    build: object                   # Path → World
    want: tuple                     # 旧版の結果の名前(config-check, compare)。None は決めない。rcs が複数なら compare は同じ数の組
    change: object = None           # World → None(2 つの take の後に 1 回だけ当てる)
    edit: object = None             # (記録のフォルダ, World) → None(O と R の両方へ同じ書き換えを当てる)
    env: dict = dataclasses.field(default_factory=dict)      # take と読み手の両方に渡す変数
    read_env: dict = dataclasses.field(default_factory=dict)  # 読み手だけに渡す変数
    drop: tuple = ()
    read_drop: tuple = ()
    subs: tuple = SUBS
    kw: dict = dataclasses.field(default_factory=dict)        # 読み手の起動(stdout・stderr・preexec・wrapper)
    rcs: tuple = ('0',)             # compare の --run-rc(同じ記録を、この数だけ続けて読む)
    midway: object = None           # Midway(読みの途中の変更)
    grows: bool = False             # 旧版の compare が objects を足す件(足さなければ不合格)
    fake_git: str = ''
    seal: bool = True               # 記録を書き換えた後に、2 つのダイジェストを合わせ直す


@dataclasses.dataclass
class Site:
    """止める git の決め方: 隔離した置き場への git か元のリポジトリへの git の中で、words を全部引数に持つ nth 番目。"""
    words: tuple
    nth: int = 0
    isolated: bool = False

    def matches(self, record):
        return isolated(record) == self.isolated and set(self.words) <= set(record['argv'])


@dataclasses.dataclass
class Midway:
    """読みの途中で配置を変え、読み終わったら元へ戻す(戻さないと、次の読みが前の段の照合で止まる)。at は止める git:
    'first'(元のリポジトリへの最初の git)か 'last'(その前の、最後の隔離した git)か Site。apply が signal の番号なら、配置を
    変えずに、止めた git へその信号を送る。"""
    at: object
    apply: object                   # World → None か、信号の番号
    undo: object = None             # World → None
    shows_pid: bool = False         # 止めた git の番号のパスが CHANGE=config の行に出る件(その番号だけを伏せる)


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
    notes: list = dataclasses.field(default_factory=list)       # 比較の前提の外の件の、旧版と Rust の結果の記録

    def add(self, other):
        self.reads += other.reads
        self.cases += other.cases
        self.traced += other.traced
        for sub in SUBS:
            self.skipped[sub] += other.skipped[sub]
        self.failures += other.failures
        self.not_run += other.not_run
        self.notes += other.notes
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
        trees[record.side] = T.record_tree(record.state, False, unreadable=b'<unreadable>')
        mark = T.mark_path(record.state)
        trees[record.side + '-mark'] = Path(mark).read_bytes() if os.path.lexists(mark) else None
    places = sorted(os.listdir(os.path.dirname(records[0].state)))
    return {'元のリポジトリ': repo, '記録': trees, 'HOME': T.record_tree(str(world.home), False), '置き場': places}, objects


def check_surroundings(before, after, who, objects=True):
    """読み手が変えた物が無いこと。objects が偽(compare)なら、足した objects の集合を返す(減らすのは不合格)。"""
    for name, value in before[0].items():
        if after[0][name] != value:
            now = after[0][name]
            keys = sorted((k for k in set(value) | set(now) if value.get(k) != now.get(k)), key=repr)[:5] \
                if isinstance(value, dict) else [value, now]
            raise Mismatch(f'{who}が{name}を変えた: {A.clip(repr(keys))}')
    if before[1] - after[1] or objects and before[1] != after[1]:
        raise Mismatch(f'{who}が objects を変えた')
    return after[1] - before[1]


def restore_objects(world, added):
    """読み手が足した objects を消し、読む前の集合へ戻す(次の読み手も同じ所から始める)。"""
    for key, _ in sorted(added, reverse=True):          # 中の物が先
        path = world.base / key
        if path.is_dir() and not path.is_symlink():
            path.rmdir()
        else:
            path.unlink()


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


# 認める差(2026-12-28 の管理担当の決定): 設定ファイルが /proc/self/mem へのリンクの件だけ、Rust の stderr が、旧版の stderr の
# 後ろに決まった 1 行を足した物であること。旧版では開いた bash が exec で入れ替わって空に読め、Rust では読めない(Rust は
# 読めない物として扱い、判定を緩めない)。終了値・stdout・git の列は、ほかの件と同じく旧版と直接比べる。
SELF_MEM = ('O 読めない作業ファイル', 'config が /proc/self/mem へのリンクに変わる(認める差: stderr の 1 行)')
EXTRA_STDERR = {SELF_MEM: b'sha256sum: -: Input/output error\n'}
# 同じ差し替えでも、CHANGE の行に git 自身の番号のパスが出る時点。番号を伏せて、判定も出力も旧版と直接比べる
SELF_PID = ('O 読めない作業ファイル', 'config が /proc/self/mem へのリンクに変わり、CHANGE の行に git の番号が出る')


def judge_pair(old, new, sub, problems, extra=b''):
    """同じ記録を同じ引数で読んだ旧版と Rust。extra は、Rust の stderr の後ろにちょうど 1 回出るはずの行(EXTRA_STDERR)。"""
    if new.copies and not OLD_READER:
        problems.append(f'Rust が cp を {new.copies} 回起動した')
    if new.result.code == RETIRED_CODE:
        problems.append(f'{sub} が、消した境界の印の終了値 {RETIRED_CODE} を返した')
    if old.result.code != new.result.code:
        problems.append(f'終了値: 旧版 {old.result.code} / Rust {new.result.code}')
    for name, a, b in zip(('stdout', 'stderr'), (old.text[0], old.text[1] + extra), new.text):
        if a != b:
            problems.append(f'{name}: 旧版{"と認める 1 行" if extra and name == "stderr" else ""} {A.clip(a)} / Rust {A.clip(b)}')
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


def stop_number(world, watch, record, sub, env, at):
    """途中で止める git の番号(旧版の、止めない 1 回の読みで決める)。"""
    records = read_once(world, watch, record, True, sub, env).records
    if isinstance(at, Site):
        found = [r['seq'] for r in records if at.matches(r)]
        if not -len(found) <= at.nth < len(found):
            raise Mismatch(f'途中で止める git が無い: {at}({len(found)} 個)')
        return found[at.nth]
    first = next((r['seq'] for r in records if not isolated(r)), None)
    if first is None or first == 1:
        raise Mismatch('途中で止める git が無い')
    return first if at == 'first' else first - 1


def midway_during(watch, number, change):
    """number 番目の git が止まったら change(その git の pid)を呼び、続きへ進める。止まった git は解放を待っているので、
    pid はまだ回収されていない。"""
    def during(process):
        deadline = time.monotonic() + 100
        try:
            while (pid := watch.git.stopped(number)) is None:
                if process.poll() is not None or time.monotonic() > deadline:
                    raise Mismatch(f'{number} 番目の git に届かない')
                time.sleep(0.003)
            change(pid)
        finally:
            watch.git.release(number)
    return during


def mask_notice(stderr, pid):
    """bash が信号で終わった子を知らせる行の番号のうち、信号を送った git の pid と等しい物だけを伏せる(幅は 5 桁にそろえて
    出る)。ほかの番号はそのまま残るので、比べる所で不一致になる。"""
    return re.sub(rb'^(\S+: line \d+: )%5d (?=\S)' % pid, rb'\1<pid> ', stderr, flags=re.M)


def mask_shown(stdout, pid):
    """/proc/self を git 自身が解いた CHANGE の行の番号のうち、止めた git の pid と等しい物だけを伏せる。ちょうど 1 行に
    無ければ失敗にする(ほかの番号のときも、伏せずに失敗にする)。"""
    line = b'CHANGE=config\t/proc/%d/mem' % pid
    rows = stdout.split(b'\n')
    if rows.count(line) != 1:
        raise Mismatch(f'止めた git の番号 {pid} の CHANGE の行が 1 つでない: {readable(stdout)}')
    return b'\n'.join(b'CHANGE=config\t/proc/<pid>/mem' if row == line else row for row in rows)


def read_midway(world, watch, record, legacy, sub, env, midway, number, **kw):
    """number 番目の git を止めて、配置を変えるか信号を送り、最後まで読んでから元へ戻す。"""
    changed, killed = [], []

    def change(pid):
        if isinstance(midway.apply, int):
            os.kill(pid, midway.apply)
            killed.append(pid)
            return
        changed.append(True)
        midway.apply(world)
    try:
        read = read_once(world, watch, record, legacy, sub, env, stop_at=(number,), during=midway_during(watch, number, change), **kw)
    finally:
        if changed:
            midway.undo(world)
    stopped = next((r for r in read.records if r['seq'] == number), None)
    hit = stopped is not None and (midway.at.matches(stopped) if isinstance(midway.at, Site) else
                                   isolated(stopped) == (midway.at == 'last'))
    if not hit or killed and killed != [stopped['pid']]:
        raise Mismatch(f'{number} 番目の git が、狙った所でない')
    if killed:
        read.text = (read.text[0], mask_notice(read.text[1], killed[0]))
    if midway.shows_pid:
        read.text = (mask_shown(read.text[0], stopped['pid']), read.text[1])
    return read


def read_pair(world, watch, records, record, sub, env, before, problems, *, grows=False, run_rc='0', read=read_once,
              extra=b''):
    """Rust、旧版の順に同じ記録を読む。読むたびに、変えてはならない物が前(before)と同じことを確かめ、足した objects を
    消す。(旧版, Rust)。"""
    out, added = {}, {}
    for legacy in (False, True):
        who = f'{"旧版" if legacy else "Rust"}の {sub}(記録 {record.side})'
        out[legacy] = read(world, watch, record, legacy or OLD_READER, sub, env, run_rc=run_rc)
        added[legacy] = check_surroundings(before, surroundings(world, records), who, objects=sub == 'config-check')
        restore_objects(world, added[legacy])
    if added[True] != added[False]:
        problems.append(f'足した objects: 旧版だけ {sorted(added[True] - added[False])} / Rust だけ {sorted(added[False] - added[True])}')
    if grows and not added[True]:
        problems.append('旧版が objects を足さない(ステージの後の write-tree を見ていない)')
    judge_pair(out[True], out[False], sub, problems, extra)
    return out[True], out[False]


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


def steps_of(case):
    """読む順の (サブコマンド, --run-rc, 狙いの名前)。"""
    out = []
    if 'config-check' in case.subs:
        out.append(('config-check', '0', case.want[0]))
    if 'compare' in case.subs:
        wants = case.want[1] if isinstance(case.want[1], tuple) else (case.want[1],) * len(case.rcs)
        if len(wants) != len(case.rcs):
            raise AssertionError(f'{case.label}: 狙いの数と --run-rc の数が違う')
        out += [('compare', run_rc, want) for run_rc, want in zip(case.rcs, wants)]
    return out


def run_quad(case, base, watch, outcome):
    if case.fake_git:
        watch = Watch(base / 'watch', case.fake_git)
    world, records, env = prepare(case, base, watch)
    problems = []
    names = [] if 'config-check' in case.subs else [None]
    read = functools.partial(read_once, **case.kw)
    if case.midway is not None:
        read = functools.partial(read_midway, midway=case.midway, **case.kw,
                                 number=stop_number(world, watch, records[0], case.subs[0], env, case.midway.at))
    before = surroundings(world, records)
    for sub, run_rc, want in steps_of(case):
        label = sub if len(case.rcs) == 1 else f'{sub} --run-rc {run_rc}'
        reads = {}
        for record in records:
            found = []
            old, new = read_pair(world, watch, records, record, sub, env, before, found, grows=case.grows, run_rc=run_rc, read=read,
                                 extra=EXTRA_STDERR.get((case.group, case.label), b''))
            reads[record.side, True], reads[record.side, False] = old, new
            problems += [f'{label}(記録 {record.side}): {p}' for p in found]
            outcome.reads += 1
            if fields_of(old.result).get(b'GIT_SKIPPED') == b'yes':
                outcome.skipped[sub] += 1
                for who, one in (('旧版', old), ('Rust', new)):
                    if one.records:
                        problems.append(f'{label}(記録 {record.side}): GIT_SKIPPED=yes なのに{who}が git を '
                                        f'{len(one.records)} 回起動した')
        judge_records(reads, sub, problems)
        name = verdict(reads['O', True], sub)
        names.append(name)
        if not expected_name(want, name):
            problems.append(f'{label}: 旧版の結果が狙いと違う(狙い {want} / 今 {name}): '
                            f'{reads["O", True].result.stderr[-200:]!r}')
        if name.endswith('/yes') and not case.kw and T.strace_works() and not OLD_READER:
            trace_reader(world, records[1], sub, env, reads['R', False], base / 'trace')
            outcome.traced += 1
    if 'compare' not in case.subs:
        names.append(None)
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
        done = subprocess.run(['git', *support_git.QUIET, *[a.replace('{base}', str(world.base)) for a in args]],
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

SAME = ('same', PASSED)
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
        layout_onbranch(1 << 20), want=('same', failed('設定本文の読取予算を超える')))
    add('onbranch の枝へ移る(13 MiB の include 先。最初の git の前に予算が尽きる)', switch,
        layout_onbranch(13 << 20), want=('same', failed('設定本文の読取予算を超える')))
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


# ---- 群 L〜P(取り直しから後。S3I-C2 #579) ----
#
# どの件も compare だけを、変化の有無が RESULT に出る --run-rc 1 で流し、旧版の結果の名前(named・failed)を狙いに持つ。

def compare_adder(cases, group):
    def add(label, want, change=None, build=T.layout_clean, rcs=('1',), **kw):
        cases.append(Case(group, label, build, (None, want), change=change, subs=('compare',), rcs=rcs, **kw))
    return add


def object_path(world, oid, cwd='repo'):
    """oid の、まとめていない objects のファイル。"""
    place = Path(run_git('rev-parse', '--absolute-git-dir', cwd=cwd)(world).decode().strip())
    return place / 'objects' / oid[:2] / oid[2:]


def lose_object(name, cwd='repo'):
    """name(git の版の指定)の物を消す。"""
    def change(world):
        path = object_path(world, run_git('rev-parse', name, cwd=cwd)(world).decode().strip(), cwd)
        path.chmod(0o600)
        path.unlink()
    return change


lose_blob = lose_object(':a.txt')
RUN_RCS = ('0', '00', '007', '1', '143', str(2 ** 63 - 1), str(2 ** 63), '9' * 20, '0' * 20)
WT_CHANGE = append('repo/u1.txt', b'x')
GIT_CHANGE = run_git('branch', 'added')


def group_judgement():
    cases = []
    add = compare_adder(cases, 'L 判定')
    for label, change, changes, base in (
            ('変化なし', None, (), ()),
            ('作業ツリーだけ', WT_CHANGE, ('untracked-changed',), ('ok',)),
            ('Git の情報だけ', GIT_CHANGE, ('refs',), ()),
            ('両方', both(WT_CHANGE, GIT_CHANGE), ('untracked-changed', 'refs'), ('ok',))):
        add(label, tuple(named(*changes, base=base, run_rc=r) for r in RUN_RCS), change, rcs=RUN_RCS)
    return cases


COMMIT = both(write('repo/n.txt', b'n\n'), run_git('add', 'n.txt'), run_git('commit', '-q', '-m', 'two'))
TASK = 'repo/task/t.md'
layout_task_tracked = with_change(T.layout_clean, run_git('add', 'task/t.md'), run_git('commit', '-q', '-m', 'task'))
layout_task_ignored = with_change(T.layout_clean, write('repo/.gitignore', b'task/\n'), run_git('add', '.gitignore'),
                                  run_git('commit', '-q', '-m', 'ignore'))
layout_refs = with_change(T.layout_clean, run_git('branch', 'side'), run_git('tag', 'v1'), COMMIT)


def layout_two_stashes(base):
    world = T.layout_stash(base)
    write('repo/a.txt', b'second\n')(world)
    run_git('stash', '-q')(world)
    return world


def layout_diverged(base):
    """マージすると衝突する 2 つのブランチ(まだマージしていない)。"""
    world = T.layout_unmerged(base)
    run_git('merge', '--abort')(world)
    return world


def layout_reviews_link(target):
    """選んだパスが .claude/reviews の中のリンクで、実体は外。隣にほかのファイルがある。"""
    def build(base):
        world = T.new_world(base, task_path='.claude/reviews/t.md', untracked=(b'u1.txt', b'.claude/reviews/log.md'))
        (world.repo / 'real').mkdir()
        (world.repo / '.claude/reviews/t.md').rename(world.repo / 'real/t.md')
        (world.repo / 'real/other.md').write_bytes(T.TASK_TEXT)
        (world.repo / '.claude/reviews/t.md').symlink_to(target)
        return world
    return build


def layout_nest(base):
    """未追跡の下のリポジトリ nest/。"""
    world = T.new_world(base)
    nest = world.repo / 'nest'
    nest.mkdir()
    T.git(nest, 'init', '-q', '-b', 'main')
    (nest / 'n.txt').write_bytes(b'n\n')
    T.git(nest, 'add', 'n.txt')
    T.git(nest, 'commit', '-q', '-m', 'n')
    return world


def swap_lines(rel):
    def change(world):
        path = world.base / rel
        rows = path.read_bytes().splitlines(keepends=True)
        path.write_bytes(b''.join(rows[::-1]))
    return change


def fifo(rel):
    def change(world):
        remove(rel)(world)
        os.mkfifo(world.base / rel)
    return change


def hidden_write(rel, data):
    """読めないファイルの中身を、mode を変えずに変える。"""
    def change(world):
        path = world.base / rel
        path.chmod(0o600)
        path.write_bytes(data)
        path.chmod(0)
    return change


def group_changes():
    cases = []
    add = compare_adder(cases, 'M 変化')
    ok, un = ('ok',), ('unverified',)
    tracked = named('tracked-diff', 'status')
    # 追跡中のファイル
    add('追跡中のファイルの中身', tracked, write('repo/a.txt', b'b\n'))
    add('追跡中のファイルの中身(大きさが同じ・時刻も同じ)', tracked, lambda w: (
        info := (w.repo / 'a.txt').stat(), (w.repo / 'a.txt').write_bytes(b'z\n'),
        os.utime(w.repo / 'a.txt', ns=(info.st_atime_ns, info.st_mtime_ns))))
    add('追跡中のファイルの削除', tracked, remove('repo/a.txt'))
    add('追跡中のファイルの mode', tracked, chmod('repo/a.txt', 0o755))
    add('追跡中のファイルをリンクに置き換える', tracked, link('repo/a.txt', 'u1.txt'))
    add('追跡中のファイルをフォルダに置き換える', named('tracked-diff', 'status', 'untracked-added'),
        both(remove('repo/a.txt'), write('repo/a.txt/x', b'x')))
    add('時刻だけ(出ない)', named(), lambda w: os.utime(w.repo / 'a.txt', (1, 1)))
    add('変えてあったファイルをさらに変える(状態の一覧は同じ)', named('tracked-diff'), append('repo/a.txt', b'more\n'), T.layout_dirty)
    add('変えてあったファイルを元へ戻す', tracked, write('repo/a.txt', b'a\n'), T.layout_dirty)
    add('ステージ', named('tracked-diff', 'status', 'index-tree'), both(write('repo/a.txt', b's\n'), run_git('add', 'a.txt')),
        grows=True)
    add('変えてあったファイルのステージ(差分は同じ)', named('status', 'index-tree'), run_git('add', 'a.txt'), T.layout_dirty, grows=True)
    add('ステージの取り消し', named('tracked-diff', 'status', 'untracked-added', 'index-tree'), run_git('reset', '-q'), T.layout_staged)
    add('新しいファイルのステージ', named('tracked-diff', 'status', 'untracked-removed', 'index-tree', base=ok),
        run_git('add', 'u1.txt'), grows=True)
    # 使い捨ての index には、ふつうの空のファイルとして入る(index-tree が変わる)
    add('intent-to-add', named('tracked-diff', 'status', 'untracked-removed', 'index-tree', base=ok), run_git('add', '-N', 'u1.txt'),
        grows=True)
    add('index だけ(作業ツリーは HEAD と同じ)', named('status', 'index-tree'), index_blob('a.txt', b'only index\n'), grows=True)
    add('index の mode だけ', named('status', 'index-tree'), run_git('update-index', '--chmod=+x', 'a.txt'), grows=True)
    add('index から外す(作業ツリーに残る)', named('tracked-diff', 'status', 'untracked-added', 'index-tree'),
        run_git('rm', '-q', '--cached', 'a.txt'), grows=True)
    add('assume-unchanged を付けて変える', named(), both(
        run_git('update-index', '--assume-unchanged', 'a.txt'), write('repo/a.txt', b'hidden\n')))
    add('assume-unchanged のファイルを消す', named(), remove('repo/a.txt'),
        with_change(T.layout_clean, run_git('update-index', '--assume-unchanged', 'a.txt')))
    add('skip-worktree を付けて変える', named(), both(
        run_git('update-index', '--skip-worktree', 'a.txt'), write('repo/a.txt', b'hidden\n')))
    add('.gitattributes で diff の見せ方を変える', named('status', 'untracked-added'), write('repo/.gitattributes', b'* -diff\n'))
    # HEAD・ブランチ・refs
    add('HEAD が進む', named('head', 'index-tree', 'refs'), COMMIT)
    add('空の commit', named('head', 'refs'), run_git('commit', '-q', '--allow-empty', '-m', 'empty'))
    add('HEAD だけが戻る(--soft)', named('tracked-diff', 'status', 'head', 'refs'), run_git('reset', '-q', '--soft', 'HEAD^'), layout_refs)
    add('HEAD と作業ツリーが戻る(--hard)', named('head', 'index-tree', 'refs'), run_git('reset', '-q', '--hard', 'HEAD^'), layout_refs)
    add('同じ commit の新しいブランチへ切り替える', named('branch', 'refs'), run_git('checkout', '-q', '-b', 'other'))
    add('同じ commit の今あるブランチへ切り替える', named('branch'), run_git('symbolic-ref', 'HEAD', 'refs/heads/same'),
        with_change(T.layout_clean, run_git('branch', 'same')))
    add('別の commit のブランチへ切り替える', named('head', 'index-tree', 'branch'), run_git('checkout', '-q', 'side'), layout_refs)
    add('detached にする', named('branch'), run_git('checkout', '-q', '--detach'))
    add('detached からブランチへ戻る', named('branch'), run_git('checkout', '-q', 'main'),
        with_change(T.layout_clean, run_git('checkout', '-q', '--detach')))
    add('refs の追加', named('refs'), GIT_CHANGE)
    add('refs の追加(タグとリモートと、ほかの置き場)', named('refs', 'refs', 'refs'), both(
        run_git('tag', 'new'), run_git('update-ref', 'refs/remotes/o/x', 'HEAD'), run_git('update-ref', 'refs/other/y', 'HEAD')))
    add('refs の削除', named('refs'), run_git('tag', '-d', 'v1'), layout_refs)
    add('refs の移動', named('refs'), run_git('branch', '-q', '-f', 'side', 'HEAD'), layout_refs)
    add('refs の削除・移動・追加が重なる(並び)', named('refs', 'refs', 'refs', 'refs'), both(
        run_git('update-ref', 'refs/tags/v1', 'HEAD'), run_git('branch', '-D', 'side'), run_git('branch', 'aaa'),
        run_git('tag', 'zzz')), layout_refs)
    add('refs の名前の付け替え', named('refs', 'refs'), run_git('branch', '-m', 'side', 'renamed'), layout_refs)
    add('refs をまとめる(出ない)', named(), run_git('pack-refs', '--all'), layout_refs)
    add('注釈つきのタグに替える', named('refs'), run_git('tag', '-f', '-a', '-m', 'note', 'v1', 'v1^{commit}'), layout_refs)
    # stash
    add('stash の追加(無かった記録)', named('tracked-diff', 'status', 'refs', 'stash', 'stash'), run_git('stash', '-q'), T.layout_dirty)
    add('stash の追加(在った記録)', named('refs', 'stash'), both(write('repo/a.txt', b'more\n'), run_git('stash', '-q')), T.layout_stash)
    add('stash の削除(1 つ残る)', named('refs', 'stash'), run_git('stash', 'drop', '-q'), layout_two_stashes)
    add('stash の古い方の削除', named('stash'), run_git('stash', 'drop', '-q', 'stash@{1}'), layout_two_stashes)
    add('stash の削除(全部)', named('refs', 'stash', 'stash', 'stash'), run_git('stash', 'clear'), layout_two_stashes)
    add('stash の並び', named('stash'), swap_lines('repo/.git/logs/refs/stash'), layout_two_stashes)
    add('stash の文だけ', named('stash'), lambda w: (w.repo / '.git/logs/refs/stash').write_bytes(
        (w.repo / '.git/logs/refs/stash').read_bytes().replace(b'WIP', b'wip')), T.layout_stash)
    # 未追跡のファイル
    add('未追跡の追加', named('status', 'untracked-added'), write('repo/new.txt', b'n'))
    add('未追跡の追加(下のフォルダ)', named('status', 'untracked-added', 'untracked-added'), both(
        write('repo/deep/er/x', b'x'), write('repo/deep/y', b'y')))
    add('未追跡の変更', named('untracked-changed', base=ok), WT_CHANGE)
    add('未追跡を空にする', named('untracked-changed', base=ok), write('repo/u1.txt', b''))
    add('未追跡の削除', named('status', 'untracked-removed', base=ok), remove('repo/u1.txt'))
    add('未追跡の改名', named('status', 'untracked-added', 'untracked-removed', base=ok),
        lambda w: (w.repo / 'u1.txt').rename(w.repo / 'v1.txt'))
    add('未追跡の中身の入れ替え', named('untracked-changed', 'untracked-changed', base=ok * 2), lambda w: (
        (w.repo / 'u1.txt').rename(w.repo / 't'), (w.repo / 'u2.txt').rename(w.repo / 'u1.txt'), (w.repo / 't').rename(w.repo / 'u2.txt')))
    add('未追跡の mode', named('untracked-changed', base=ok), chmod('repo/u1.txt', 0o755))
    add('未追跡をリンクに置き換える', named('untracked-changed', base=ok), link('repo/u1.txt', 'u2.txt'))
    add('未追跡を壊れたリンクに置き換える', named('untracked-changed', base=ok), link('repo/u1.txt', 'nowhere'))
    add('未追跡をフォルダに置き換える', named('status', 'untracked-added', 'untracked-removed', base=ok),
        both(remove('repo/u1.txt'), write('repo/u1.txt/x', b'x')))
    add('未追跡を名前付きパイプに置き換える', named('status', 'untracked-removed', base=ok), fifo('repo/u1.txt'))
    add('未追跡のリンクの行き先', named('untracked-changed', base=ok), link('repo/ln', 'u1.txt'), T.layout_links_nested)
    add('未追跡のリンクの先の中身(リンクは同じ)', named('tracked-diff', 'status'), write('repo/a.txt', b'x'), T.layout_links_nested)
    add('未追跡のリンクをファイルに置き換える', named('untracked-changed', base=ok), both(remove('repo/ln'), write('repo/ln', b'a.txt')),
        T.layout_links_nested)
    add('未追跡のリンクの削除', named('status', 'untracked-removed', base=ok), remove('repo/dangling'), T.layout_links_nested)
    add('.gitignore で隠す', named('status', 'untracked-added', 'untracked-removed', 'untracked-removed', base=ok * 2),
        write('repo/.gitignore', b'u?.txt\n'))
    add('.git/info/exclude で隠す', named('status', 'untracked-removed', base=ok), append('repo/.git/info/exclude', b'u1.txt\n'))
    add('無視されたファイルの変更(出ない)', named(), write('repo/skip.o', b'x'),
        with_change(T.layout_clean, append('repo/.git/info/exclude', b'*.o\n'), write('repo/skip.o', b'o')))
    # 読めない
    add('読めないまま', named(), None, T.layout_unreadable)
    add('読めないまま中身だけ変わる(出ない)', named(), hidden_write('repo/secret.txt', b'other secret\n'), T.layout_unreadable)
    add('読めないファイルが読めるようになる', named('untracked-changed', base=un), chmod('repo/secret.txt', 0o600), T.layout_unreadable)
    add('読めるファイルが読めなくなる', named('untracked-changed', base=ok), chmod('repo/m444.txt', 0), T.layout_unreadable)
    add('読めないファイルの削除', named('status', 'untracked-removed', base=un), remove('repo/secret.txt'), T.layout_unreadable)
    # 下のリポジトリ
    add('未追跡の下のリポジトリの中身だけ(出ない)', named(), both(write('repo/nest/n.txt', b'changed\n'), write('repo/nest/new', b'x'),
                                                                run_git('commit', '-q', '-am', 'x', cwd='repo/nest')), layout_nest)
    add('未追跡の下のリポジトリの削除', named('status', 'untracked-removed', base=un), remove('repo/nest'), layout_nest)
    add('未追跡の下のリポジトリの mode', named('untracked-changed', base=un), chmod('repo/nest', 0o700), layout_nest)
    sub = T.layout_submodule
    add('下のリポジトリの中身だけ', named('submodule'), append('repo/sub/x', b'more\n'), sub)
    add('下のリポジトリの未追跡だけ', named('submodule'), write('repo/sub/new', b'n'), sub)
    add('下のリポジトリのステージだけ', named('submodule'), run_git('add', 'x', cwd='repo/sub'), sub)
    add('下のリポジトリの HEAD が進む', named('tracked-diff', 'status', 'submodule'),
        both(run_git('add', 'x', cwd='repo/sub'), run_git('commit', '-q', '-m', 'sub', cwd='repo/sub')), sub)
    add('下のリポジトリの refs だけ(出ない)', named(), run_git('branch', 'side', cwd='repo/sub'), sub)
    # タスク本文
    row = named('untracked-changed', base=ok)
    gone = named('untracked-removed', base=ok)
    edit_task = append(TASK, b'- [x] three\n')
    to_link = both(lambda w: (w.repo / 'task/t.md').rename(w.base / 'moved.md'), link(TASK, '{base}/moved.md'))
    to_dir = both(remove(TASK), write(TASK + '/x', b'x'))
    add('タスク本文(未追跡)の変更', row, edit_task)
    add('タスク本文(未追跡)の mode', row, chmod(TASK, 0o600))
    add('タスク本文(未追跡)の削除', named('status', 'untracked-removed', base=ok), remove(TASK))
    add('タスク本文(未追跡)をリンクに置き換える', row, to_link)
    add('タスク本文(未追跡)をフォルダに置き換える', named('status', 'untracked-added', 'untracked-removed', base=ok), to_dir)
    add('タスク本文(追跡中)の変更', named('tracked-diff', 'status', 'untracked-changed', base=ok), edit_task, layout_task_tracked)
    add('タスク本文(追跡中)の削除', named('tracked-diff', 'status', 'untracked-removed', base=ok), remove(TASK), layout_task_tracked)
    add('タスク本文(追跡中)をリンクに置き換える', named('tracked-diff', 'status', 'untracked-changed', base=ok), to_link, layout_task_tracked)
    add('タスク本文(追跡中)をフォルダに置き換える', named('tracked-diff', 'status', 'untracked-added', 'untracked-changed', base=ok), to_dir,
        layout_task_tracked)
    add('タスク本文(追跡中)のステージ', named('tracked-diff', 'status', 'untracked-changed', 'index-tree', base=ok),
        both(edit_task, run_git('add', 'task/t.md')), layout_task_tracked, grows=True)
    add('タスク本文(無視)の変更', row, edit_task, layout_task_ignored)
    add('タスク本文(無視)の削除', gone, remove(TASK), layout_task_ignored)
    add('タスク本文(無視)が読めなくなる', row, chmod(TASK, 0), layout_task_ignored)
    add('タスク本文(無視)をリンクに置き換える', row, to_link, layout_task_ignored)
    add('タスク本文(無視)を壊れたリンクに置き換える', row, link(TASK, 'nowhere'), layout_task_ignored)
    add('タスク本文(無視)をフォルダに置き換える', row, to_dir, layout_task_ignored)
    outside = 'outside/t.md'
    add('タスク本文(リポジトリの外)の変更', row, append(outside, b'x\n'), T.layout_task_outside)
    add('タスク本文(リポジトリの外)の mode', row, chmod(outside, 0o600), T.layout_task_outside)
    add('タスク本文(リポジトリの外)の削除', gone, remove(outside), T.layout_task_outside)
    add('リンクのタスク本文の実体の変更', row, append('repo/real/t.md', b'x\n'), T.layout_task_link)
    add('リンクのタスク本文のリンクの付け替え', row, both(write('repo/a.txt', b'a\n'), link(TASK, '../a.txt')), T.layout_task_link)
    add('リンクのタスク本文のリンクの削除', named('status', 'untracked-removed', base=ok), remove(TASK), T.layout_task_link)
    # .claude/reviews の中
    reviews = 'repo/.claude/reviews/'
    add('.claude/reviews の中の変更・追加・削除(出ない)', named(), both(
        append(reviews + 'log.md', b'x'), write(reviews + 'new.md', b'n'), write(reviews + 'deep/z', b'z')),
        with_change(T.layout_clean, write(reviews + 'log.md', b'l')))
    add('.claude/reviews の中のファイルの削除(出ない)', named(), remove(reviews + 'log.md'),
        with_change(T.layout_clean, write(reviews + 'log.md', b'l')))
    add('.claude/reviews の中のタスク本文の変更', row, append(reviews + 't.md', b'x\n'), T.layout_task_reviews)
    add('.claude/reviews の中のタスク本文の削除', gone, remove(reviews + 't.md'), T.layout_task_reviews)
    add('.claude/reviews の中のタスク本文の隣の変更(出ない)', named(), append(reviews + 'log.md', b'x\n'), T.layout_task_reviews)
    inside = layout_reviews_link('../../real/t.md')
    add('.claude/reviews の中の選んだリンクの付け替え', row, link(reviews + 't.md', '../../real/other.md'), inside)
    add('.claude/reviews の中の選んだリンクの削除', gone, remove(reviews + 't.md'), inside)
    add('.claude/reviews の中の選んだリンクの実体の変更', row, append('repo/real/t.md', b'x\n'), inside)
    add('.claude/reviews の中の選んだリンクの隣の変更(出ない)', named(), append(reviews + 'log.md', b'x\n'), inside)
    # 未解決のマージ・HEAD 無し・ほかの配置
    add('未解決のマージ', named('tracked-diff', 'status', 'index-tree'), lambda w: T.git(w.repo, 'merge', '-q', 'other', check=False),
        layout_diverged)
    add('HEAD が無い(同じ)', named(), None, T.layout_no_head)
    add('HEAD が無い所での変更とステージ', named('tracked-diff', 'status', 'untracked-removed', 'index-tree', base=ok),
        run_git('add', 'u1.txt'), T.layout_no_head, grows=True)
    add('HEAD が無い所に commit ができる', named('tracked-diff', 'status', 'head', 'refs'), run_git('commit', '-q', '-m', 'first'),
        T.layout_no_head)
    add('linked worktree の中の変更', named('untracked-changed', base=ok), append('wt/w1.txt', b'x'), T.layout_worktree)
    add('linked worktree の外の作業ツリーの変更(出ない)', named(), write('repo/a.txt', b'other tree\n'), T.layout_worktree)
    add('linked worktree の外のブランチの移動', named('refs'), run_git('commit', '-q', '--allow-empty', '-m', 'x'), T.layout_worktree)
    add('--cwd が下のフォルダのときの、外側の変更', named('tracked-diff', 'status', 'untracked-changed', base=ok),
        both(write('repo/a.txt', b'c\n'), WT_CHANGE), T.layout_cwd_sub)
    add('sha256 の形式の全部の変化', named('tracked-diff', 'status', 'untracked-changed', 'head', 'index-tree', 'refs', base=ok),
        both(COMMIT, write('repo/a.txt', b'c\n'), WT_CHANGE), layout_sha256)
    add('全部が重なる(並び)', named('tracked-diff', 'status', 'submodule', 'untracked-changed', 'untracked-changed', 'untracked-added',
                                'untracked-removed', 'head', 'index-tree', 'branch', 'refs', 'refs', 'stash', 'stash',
                                base=ok * 3),
        both(write('repo/n.txt', b'n\n'), run_git('add', 'n.txt'), run_git('stash', '-q'), run_git('checkout', '-q', '-b', 'other'), COMMIT,
             write('repo/a.txt', b'c\n'), append('repo/sub/x', b'y'), WT_CHANGE, remove('repo/u2.txt'), write('repo/u3', b'3'), edit_task), sub)
    return cases


# ---- 群 N(記録の改竄・欠け・取り違え) ----

MANIFEST = 'manifest.tsv'
DIFF, STATUS, STASH, SUBMODULES = '1-diff.bin', '2-status.z', '5-stash.txt', '6-contexts.txt'


def manifest_edit(change):
    """manifest.tsv の行の一覧を書き換える。"""
    def apply(state, world):
        _ = world
        path = state / MANIFEST
        data = path.read_bytes()
        out = b''.join(line + b'\n' for line in change(data.split(b'\n')[:-1]))
        if out == data:
            raise AssertionError('manifest.tsv の書き換えが何も変えない')
        path.write_bytes(out)
    return apply


def manifest_bytes(change):
    return lambda state, world: (state / MANIFEST).write_bytes(change((state / MANIFEST).read_bytes()))


def backup(rel, action):
    """退避したファイル(記録のフォルダの rel)に action を当てる。"""
    return lambda state, world: action(state / rel)


def row_of(name):
    """パスの列が name の行の番号(後ろの列で探す)。"""
    return lambda rows: next(i for i, r in enumerate(rows) if r.split(b'\t')[-1].endswith(name))


def on_row(name, value):
    def change(rows):
        at = row_of(name)(rows)
        new = value(rows[at])
        return rows[:at] + (new if isinstance(new, list) else [new]) + rows[at + 1:]
    return change


def rewrite(path, data, mode=None):
    old = stat.S_IMODE(path.lstat().st_mode)
    path.chmod(0o600)
    path.write_bytes(data)
    path.chmod(old if mode is None else mode)


def to_link(path):
    path.rename(path.with_name(path.name + '.real'))
    path.symlink_to(path.name + '.real')


def group_broken():
    cases = []
    add = compare_adder(cases, 'N 記録')
    ok, un = ('ok',), ('unverified',)
    H = b'0' * 64
    # 5 要素のファイル
    for name, one in ((DIFF, 'tracked-diff'), (STATUS, 'status'), (SUBMODULES, 'submodule')):
        add(f'{name}: 無い', named(one), edit=file_edit(name, Path.unlink))
        add(f'{name}: 改変', named(one), edit=edit(name, lambda d: d + b'x'))
        add(f'{name}: 空のファイルにする(元が空でない)', named(one), edit=file_edit(name, lambda p: p.write_bytes(b'')),
            build=T.layout_submodule if name == SUBMODULES else T.layout_dirty)
    add('5 要素のファイルの取り違え(1 と 2)', named('tracked-diff', 'status'), build=T.layout_dirty, edit=lambda s, w: (
        (s / 'snapshot' / DIFF).rename(s / 't'), (s / 'snapshot' / STATUS).rename(s / 'snapshot' / DIFF), (s / 't').rename(s / 'snapshot' / STATUS)))
    add(f'{STASH}: 無い', 'rc 20', edit=file_edit(STASH, Path.unlink))
    add(f'{STASH}: 空', named('stash'), edit=file_edit(STASH, lambda p: p.write_bytes(b'')))
    two = layout_two_stashes
    add(f'{STASH}: 行の欠け', named('stash'), build=two, edit=lines_edit(STASH, lambda r: r[1:]))
    add(f'{STASH}: 行の余り', named('stash'), build=two, edit=lines_edit(STASH, lambda r: r + [H[:40] + b' stash@{2} ghost']))
    add(f'{STASH}: 行の入れ替え', named('stash'), build=two, edit=lines_edit(STASH, lambda r: r[::-1]))
    add(f'{STASH}: 行の重複', named('stash'), build=two, edit=lines_edit(STASH, lambda r: r + r[:1]))
    add(f'{STASH}: 文だけの改変', named('stash'), build=two, edit=edit(STASH, lambda d: d.replace(b'WIP', b'wip')))
    add(f'{STASH}: SHA の改変', named('stash', 'stash'), build=two, edit=edit(STASH, lambda d: (b'0' if d[:1] != b'0' else b'1') + d[1:]))
    add(f'{STASH}: 最後の改行の欠け', named('stash'), build=two, edit=edit(STASH, lambda d: d[:-1]))
    add(f'{STASH}: 空の行', named('stash'), build=two, edit=edit(STASH, lambda d: d + b'\n'))
    add(f'{STASH}: 「stash 無し」に替える', named('stash', 'stash', 'stash'), build=two, edit=file_edit(
        STASH, lambda p: p.write_bytes('stash 無し\n'.encode())))
    # 4-meta.txt
    for key in (b'head', b'index-tree', b'branch'):
        text, tab = key.decode(), key + b'\t'
        add(f'{META}: {text} の行の欠け', named(text), edit=lines_edit(META, drop_rows(tab)))
        add(f'{META}: {text} の値の改変', named(text), edit=lines_edit(META, swap(tab, tab + b'other')))
        add(f'{META}: {text} の値が空', named(text), edit=lines_edit(META, swap(tab, tab)))
        add(f'{META}: {text} の行の重複(後の行が違う)', named(text), edit=lines_edit(META, lambda r, t=tab: r + [t + b'late']))
        add(f'{META}: {text} の行の重複(前の行が違う)', named(), edit=lines_edit(META, lambda r, t=tab: [t + b'early'] + r))
    add(f'{META}: head と index-tree の値の入れ替え', named('head', 'index-tree'), edit=lines_edit(META, lambda rows: [
        b'head\t' + next(r for r in rows if r.startswith(b'index-tree\t')).split(b'\t')[1] if r.startswith(b'head\t')
        else b'index-tree\t' + next(r for r in rows if r.startswith(b'head\t')).split(b'\t')[1] if r.startswith(b'index-tree\t') else r
        for r in rows]))
    ref = b'ref\t'
    add(f'{META}: ref の行の欠け', named('refs'), build=layout_refs, edit=lines_edit(META, drop_rows(ref, only_first=True)))
    add(f'{META}: ref の行の全部の欠け', named('refs', 'refs', 'refs'), build=layout_refs, edit=lines_edit(META, drop_rows(ref)))
    add(f'{META}: ref の行の追加', named('refs'), build=layout_refs, edit=lines_edit(META, add_row(ref + H[:40] + b' refs/heads/ghost')))
    add(f'{META}: ref の行の重複(同じ)', named(), build=layout_refs, edit=lines_edit(META, twice(ref)))
    add(f'{META}: ref の行の重複(後の行が違う。行の数だけ出る)', named('refs', 'refs'), build=layout_refs,
        edit=lines_edit(META, add_row(ref + H[:40] + b' refs/heads/main')))
    add(f'{META}: ref の行の入れ替え(出ない)', named(), build=layout_refs, edit=lines_edit(META, reverse(ref)))
    add(f'{META}: ref の SHA の取り違え', named('refs', 'refs'), build=layout_refs, edit=lines_edit(META, lambda rows: [
        ref + (b'1' if r[4:5] != b'1' else b'2') + r[5:] if r.endswith((b'/main', b'/side')) and r.startswith(ref) else r for r in rows]))
    add(f'{META}: ref の行に空白が無い', named('refs', 'refs'), build=layout_refs, edit=lines_edit(META, swap(ref, ref + b'odd')))
    add(f'{META}: ref の値が空', named('refs', 'refs'), build=layout_refs, edit=lines_edit(META, swap(ref, ref)))
    add(f'{META}: ref の行にタブの余り', named('refs', 'refs'), build=layout_refs, edit=lines_edit(META, swap(ref, lambda r: r + b'\textra')))
    add(f'{META}: 最後の改行の欠け', named('refs'), build=layout_refs, edit=edit(META, lambda d: d[:-1]))
    # マニフェスト
    u1, u2 = b'u1.txt', b'u2.txt'
    add(f'{MANIFEST}: 行の欠け', named('untracked-added'), edit=manifest_edit(on_row(u1, lambda r: [])))
    add(f'{MANIFEST}: 行の追加(在ったことにする)', named('untracked-removed', base=un), edit=manifest_edit(add_row(b'f\t644\t' + H + b'\tghost')))
    add(f'{MANIFEST}: 行の重複(同じ)', named(), edit=manifest_edit(on_row(u1, lambda r: [r, r])))
    add(f'{MANIFEST}: 行の重複(後の行が違う)', named('untracked-changed', base=un),
        edit=manifest_edit(on_row(u1, lambda r: [r, field(2, H)(r)])))
    add(f'{MANIFEST}: 行の重複(前の行が違う。出ない)', named(), edit=manifest_edit(on_row(u1, lambda r: [field(2, H)(r), r])))
    add(f'{MANIFEST}: 行の重複の後に消える(行の数だけ出る)', named('status', 'untracked-removed', 'untracked-removed', base=ok * 2),
        remove('repo/u1.txt'), edit=manifest_edit(on_row(u1, lambda r: [r, r])))
    add(f'{MANIFEST}: 行の入れ替え(出ない)', named(), edit=manifest_edit(lambda rows: rows[:1] + rows[:0:-1]))
    add(f'{MANIFEST}: 種別の改変', named('untracked-changed', base=un), edit=manifest_edit(on_row(u1, field(0, b'l'))))
    add(f'{MANIFEST}: 種別を u にする', named('untracked-changed', base=un), edit=manifest_edit(on_row(u1, field(0, b'u'))))
    add(f'{MANIFEST}: mode の改変', named('untracked-changed', base=un), edit=manifest_edit(on_row(u1, field(1, b'600'))))
    add(f'{MANIFEST}: 値の改変', named('untracked-changed', base=un), edit=manifest_edit(on_row(u1, field(2, H))))
    add(f'{MANIFEST}: 2 つの行の値の取り違え', named('untracked-changed', 'untracked-changed', base=un * 2), edit=manifest_edit(
        lambda rows: (lambda a, b: [field(2, rows[b].split(b'\t')[2])(r) if i == a else field(2, rows[a].split(b'\t')[2])(r) if i == b else r
                                    for i, r in enumerate(rows)])(row_of(u1)(rows), row_of(u2)(rows))))
    add(f'{MANIFEST}: 列の不足', named('untracked-added', 'untracked-removed', base=un),
        edit=manifest_edit(on_row(u1, lambda r: r.rsplit(b'\t', 1)[0])))
    add(f'{MANIFEST}: 列が 1 つ', named('untracked-added', 'untracked-removed', base=un), edit=manifest_edit(on_row(u1, lambda r: b'f')))
    add(f'{MANIFEST}: 列の余り', named('untracked-added', 'untracked-removed', base=un), edit=manifest_edit(on_row(u1, lambda r: r + b'\tx')))
    add(f'{MANIFEST}: 空の行', named('untracked-removed', base=un), edit=manifest_edit(add_row(b'')))
    add(f'{MANIFEST}: 空', named('untracked-added', 'untracked-added', 'untracked-added'), edit=manifest_bytes(lambda d: b''))
    add(f'{MANIFEST}: 最後の改行の欠け', named('untracked-added'), edit=manifest_bytes(lambda d: d[:-1]))
    add(f'{MANIFEST}: 除外の中の行(出ない)', named(), edit=manifest_edit(add_row(b'f\t644\t' + H + b'\t.claude/reviews/ghost')))
    add(f'{MANIFEST}: 消えた物の行の引用 "\\1%"', 'rc 20', edit=manifest_edit(add_row(b'f\t644\t' + H + b'\t"\\1%"')))
    for text in (b'"\\x"', b'"\\"', b'"\\400"', b'"\\9"', b'"open', b'"'):
        add(f'{MANIFEST}: 消えた物の行の引用 {text.decode()}', named('untracked-removed', base=un),
            edit=manifest_edit(add_row(b'f\t644\t' + H + b'\t' + text)))
    # T 行。無視されたタスク本文(未追跡の一覧に出ない)で、T 行だけが頼りの配置
    ignored = layout_task_ignored
    changed = append(TASK, b'x\n')
    add('T 行: 欠け(本文の変化を見ない)', named(), changed, ignored, edit=manifest_edit(lambda rows: rows[1:]))
    add('T 行: 2 行目(本文の変化を見ない)', named(), changed, ignored, edit=manifest_edit(lambda rows: [rows[1], rows[0]] + rows[2:]))
    add('T 行: 2 行目(未追跡としては比べる)', named('untracked-changed', base=ok), append(TASK, b'x\n'),
        edit=manifest_edit(lambda rows: [rows[1], rows[0]] + rows[2:]))
    add('T 行: 種別の改変', named('untracked-removed', base=un), changed, ignored, edit=manifest_edit(lambda rows: [field(0, b'f')(rows[0])] + rows[1:]))
    add('T 行: 値の改変', named('untracked-changed', base=un), None, ignored, edit=manifest_edit(lambda rows: [field(2, H)(rows[0])] + rows[1:]))
    add('T 行: 値もパスも無い(本文の変化を見ない)', named(), changed, ignored, edit=manifest_edit(lambda rows: [b'T\t644'] + rows[1:]))
    add('T 行: 値が空の列(タブをまとめ、パスを値と読む)', named('untracked-changed', base=un), changed, ignored, edit=manifest_edit(lambda rows: [field(2, b'')(rows[0])] + rows[1:]))
    add('T 行: mode の改変', named('untracked-changed', base=un), None, ignored, edit=manifest_edit(lambda rows: [field(1, b'600')(rows[0])] + rows[1:]))
    add('T 行: パスの改変', named('untracked-changed', base=un), changed, ignored, edit=manifest_edit(lambda rows: [field(3, b'/elsewhere')(rows[0])] + rows[1:]))
    for text in (b'"\\1%"', b'"\\x"', b'"open'):
        add(f'T 行: パスの引用 {text.decode()}', named('untracked-changed', base=un), changed, ignored,
            edit=manifest_edit(lambda rows, t=text: [field(3, t)(rows[0])] + rows[1:]))
    # 退避(対象のファイルの変更も当てる)
    kept = 'files/u1.txt'
    broken = named('untracked-changed', base=un)
    add('退避: 同じ', named('untracked-changed', base=ok), WT_CHANGE, edit=lambda s, w: (s / 'files/extra').write_bytes(b''))
    add('退避: 欠け', broken, WT_CHANGE, edit=backup(kept, Path.unlink))
    add('退避: files のフォルダごと無い', broken, WT_CHANGE, edit=backup('files', shutil.rmtree))
    add('退避: 改変', broken, WT_CHANGE, edit=backup(kept, lambda p: rewrite(p, b'tampered')))
    add('退避: 変えた後のファイルと同じ中身', broken, WT_CHANGE, edit=backup(kept, lambda p: rewrite(p, p.read_bytes() + b'x')))
    add('退避: mode', broken, WT_CHANGE, edit=backup(kept, lambda p: p.chmod(0o600)))
    add('退避: 同じ中身へのリンク', broken, WT_CHANGE, edit=backup(kept, to_link))
    add('退避: フォルダ', broken, WT_CHANGE, edit=backup(kept, as_dir))
    add('退避: 読めない', broken, WT_CHANGE, edit=backup(kept, lambda p: p.chmod(0)))
    add('退避: 読めない(記録の mode も 0)', broken, WT_CHANGE, edit=lambda s, w: (
        (s / kept).chmod(0), manifest_edit(on_row(u1, field(1, b'0')))(s, w)))
    add('退避: 消えたファイルの退避の改変', named('status', 'untracked-removed', base=un), remove('repo/u1.txt'),
        edit=backup(kept, lambda p: rewrite(p, b'tampered')))
    add('退避: リンクの行き先の改変', broken, link('repo/ln', 'u1.txt'), T.layout_links_nested,
        edit=backup('files/ln', lambda p: (p.unlink(), p.symlink_to('u1.txt'))))
    add('退避: リンクが通常のファイル', broken, link('repo/ln', 'u1.txt'), T.layout_links_nested,
        edit=backup('files/ln', lambda p: (p.unlink(), p.write_bytes(b'a.txt'))))
    body = 'taskmd-body'
    for label, action in (('欠け', Path.unlink), ('改変', lambda p: rewrite(p, b'tampered')), ('mode', lambda p: p.chmod(0o600)),
                          ('リンク', to_link), ('読めない', lambda p: p.chmod(0))):
        add(f'タスク本文の退避: {label}', broken, changed, ignored, edit=backup(body, action))
    add('タスク本文の退避: 改変(本文は同じ。出ない)', named(), None, ignored, edit=backup(body, lambda p: rewrite(p, b'tampered')))
    return cases


# ---- 群 O(取り直しの失敗と、読みの途中の変更) ----

def keep_and(change, *paths):
    """途中の変更と、その取り消し(同じ実体のまま中身と mode を戻し、足した物を消す)。paths は変える物(配置の根から)。"""
    kept = {}

    def apply(world):
        for rel in paths:
            path = world.base / rel
            kept[world.base, rel] = (path.read_bytes() if path.is_file() else None, stat.S_IMODE(path.stat().st_mode)) \
                if path.exists() else None
        change(world)

    def undo(world):
        for rel in paths:
            path, old = world.base / rel, kept.pop((world.base, rel))
            if old is None:
                path.unlink()
                continue
            path.chmod(0o700)
            if old[0] is not None:
                path.write_bytes(old[0])
            path.chmod(old[1])
    return apply, undo


def group_retake():
    cases = []
    add = compare_adder(cases, 'O 取り直しの失敗')
    tree, contexts = failed('write-tree が失敗した(rc=128)'), failed('下のリポジトリの状態を取得できない')
    add('index の物(blob)が無い', tree, lose_blob)
    add('index の物(blob)が無い(--run-rc 0)', tree, lose_blob, rcs=('0',))
    add('HEAD の tree が無い(取り直しの前に、隔離した git が止まる)', 'config-changed/no', lambda w: (
        run_git('commit', '-q', '--allow-empty', '-m', 'x')(w), index_blob('a.txt', b'other\n')(w), lose_object('HEAD^{tree}')(w)))
    add('HEAD の blob が無い(作業ツリーは違う)', failed('diff が失敗した'), lambda w: (
        write('repo/a.txt', b'other\n')(w), lose_object('HEAD:a.txt')(w), run_git('update-index', '--force-remove', 'a.txt')(w)))
    add('refs の物が無い', named('refs'), write('repo/.git/refs/heads/lost', b'1' * 40 + b'\n'))
    add('refs の字面が壊れる', named(), write('repo/.git/refs/heads/odd', b'not a sha\n'))
    add('refs の字面が壊れる(在ったブランチ)', named('refs'), write('repo/.git/refs/heads/side', b'not a sha\n'), layout_refs)
    add('refs/stash の字面が壊れる', named('refs', 'stash', 'stash'), write('repo/.git/refs/stash', b'not a sha\n'), T.layout_stash)
    add('stash の記録(reflog)が無い', named('stash'), remove('repo/.git/logs/refs/stash'), T.layout_stash)
    add('packed-refs が壊れる(取り直しの前に、隔離した git が止まる)', 'config-changed/no', both(run_git('pack-refs', '--all'), write('repo/.git/packed-refs', b'broken\n')), layout_refs)
    add('下のリポジトリの物(blob)が無い', contexts, both(lambda w: run_git('add', 'x', cwd='repo/sub')(w), lose_object('HEAD:x', 'repo/sub')),
        T.layout_submodule)
    add('下のリポジトリの HEAD の tree が無い(取り直しの前に、隔離した git が止まる)', 'config-changed/no', lose_object('HEAD^{tree}', 'repo/sub'), T.layout_submodule)
    add('下のリポジトリの作業ツリーのファイルが読めない', contexts, chmod('repo/sub/x', 0), T.layout_submodule)
    add('追跡中のファイルが読めない', failed('diff が失敗した'), both(write('repo/a.txt', b'z\n'), chmod('repo/a.txt', 0)))
    add('objects のフォルダに書けない(ステージの後)', tree, both(write('repo/a.txt', b's\n'), run_git('add', 'a.txt'),
                                                                lambda w: [p.chmod(0o500) for p in (w.repo / '.git/objects').iterdir()],
                                                                chmod('repo/.git/objects', 0o500)))
    # 読みの途中の変更
    apply, undo = keep_and(chmod('repo', 0), 'repo')
    add('toplevel へ移れない', failed('toplevel へ移動できない'), midway=Midway('last', apply, undo), rcs=('0', '1'))
    for label, reason, rel, data in (
            ('HEAD を壊す', 'rev-parse --verify HEAD が失敗した(rc=128)', 'repo/.git/HEAD', b'broken\n'),
            ('index を壊す', 'ls-files -s が失敗した', 'repo/.git/index', b'XXXX'),
            ('packed-refs を壊す', 'rev-parse --verify HEAD が失敗した(rc=128)', 'repo/.git/packed-refs', b'broken\n')):
        apply, undo = keep_and(write(rel, data), rel)
        add(f'検査と取り直しの間に{label}', failed(reason), midway=Midway('first', apply, undo), rcs=('0', '1'))
    hooks = 'repo/.git/hooks/'
    config, worktree = 'repo/.git/config', 'repo/.git/config.worktree'
    for label, change, paths, changes in (
            ('hooks のファイルの追加', write(hooks + 'post-commit', HOOK, 0o755), (hooks + 'post-commit',), ('hooks',)),
            ('hooks のファイルの変更', append(hooks + 'pre-commit', b'#\n'), (hooks + 'pre-commit',), ('hooks',)),
            ('hooks のファイルの mode', chmod(hooks + 'pre-commit', 0o644), (hooks + 'pre-commit',), ('hooks',)),
            ('config の変更', append(config, CONFIG_ADD), (config,), ('config',)),
            ('config.worktree の追加', write(worktree, CONFIG_ADD), (worktree,), ('config',)),
            ('hooks と config の両方', both(append(hooks + 'pre-commit', b'#\n'), append(config, CONFIG_ADD), write(worktree, CONFIG_ADD)),
             (hooks + 'pre-commit', config, worktree), ('hooks', 'config', 'config')),
            ('core.hooksPath の付け替え', append(config, b'[core]\n\thooksPath = other\n'), (config,), ('hooks',) * 4 + ('config',))):
        apply, undo = keep_and(change, *paths)
        add(f'検査と取り直しの間の{label}', tuple(named(*changes, run_rc=r) for r in ('0', '1')), build=layout_hooks_file,
            midway=Midway('first', apply, undo), rcs=('0', '1'))
    return cases


# ---- 信号で終わる git(知らせの行)と、読めない作業ファイル ----

def layout_every_git(base):
    """compare の git の起動の場所の多くを 1 回で通る配置: 下のリポジトリと stash。"""
    return with_change(T.layout_submodule, write('repo/a.txt', b'c\n'), run_git('stash', '-q'))(base)


# (名前, 止める git)。隔離した config の数は /etc/gitconfig の有無で変わるので、前と後ろから数える
KILLED_CHECK, KILLED_QUIET, KILLED_CONTEXTS = 'config-changed/no', named(run_rc='0'), failed('下のリポジトリの状態を取得できない')
KILL_SITES = (
    ('隔離 ls-files --stage', Site((b'ls-files',), 0, True), KILLED_CHECK), ('隔離 rev-parse HEAD', Site((b'rev-parse',), 0, True), KILLED_CHECK),
    ('隔離 ls-tree', Site((b'ls-tree',), 0, True), KILLED_CHECK),
    ('隔離 ls-files --stage(下)', Site((b'ls-files',), 1, True), KILLED_CHECK),
    ('隔離 rev-parse HEAD(下)', Site((b'rev-parse',), 1, True), KILLED_CHECK), ('隔離 ls-tree(下)', Site((b'ls-tree',), 1, True), KILLED_CHECK),
    ('隔離 config の最初', Site((b'config',), 0, True), KILLED_CHECK), ('隔離 config の 2 番目', Site((b'config',), 1, True), KILLED_CHECK),
    ('隔離 config の 3 番目', Site((b'config',), 2, True), KILLED_CHECK),
    ('隔離 config の後ろから 2 番目', Site((b'config',), -2, True), KILLED_QUIET), ('隔離 config の最後', Site((b'config',), -1, True), KILLED_CHECK),
    ('rev-parse HEAD', Site((b'rev-parse', b'HEAD')), failed('rev-parse --verify HEAD が失敗した(rc={rc})')),
    ('ls-files -s', Site((b'ls-files', b'-s')), failed('ls-files -s が失敗した')),
    ('update-index', Site((b'update-index',)), failed('使い捨ての index を作れない')),
    ('write-tree', Site((b'write-tree',)), failed('write-tree が失敗した(rc={rc})')),
    ('symbolic-ref', Site((b'symbolic-ref',)), failed('symbolic-ref HEAD が失敗した(rc={rc})')),
    ('for-each-ref', Site((b'for-each-ref',)), failed('for-each-ref が失敗した')),
    # `--path-format` を知らない git と同じに扱い、付けずに引き直す
    ('git-path hooks', Site((b'--git-path', b'hooks')), KILLED_QUIET), ('git-path config', Site((b'--git-path', b'config')), KILLED_QUIET),
    ('git-path config.worktree', Site((b'--git-path', b'config.worktree')), KILLED_QUIET),
    ('diff', Site((b'diff',)), failed('diff が失敗した')), ('status', Site((b'status',)), failed('status が失敗した')),
    ('rev-parse refs/stash', Site((b'rev-parse', b'refs/stash')), failed('rev-parse refs/stash が失敗した(rc={rc})')),
    ('reflog', Site((b'reflog',)), failed('reflog show refs/stash が失敗した')),
    ('下の diff', Site((b'diff',), 1), KILLED_CONTEXTS), ('下の status', Site((b'status',), 1), KILLED_CONTEXTS),
    ('ls-files -o', Site((b'ls-files', b'-o')), failed('ls-files -o が失敗した')))
SITE_OF = {name: site for name, site, _ in KILL_SITES}
EXTRA_KILLS = (
    ('空ツリーの hash-object', T.layout_no_head, None, Site((b'hash-object',)), failed('空ツリーの ID を計算できない')),
    ('下の空ツリーの hash-object', T.layout_sub_no_head, None, Site((b'hash-object',)), KILLED_CONTEXTS),
    ('ls-files -u', T.layout_clean, lose_blob, Site((b'ls-files', b'-u')), failed('write-tree が失敗した(rc=128)')),
    *((f'cat-file {word}', layout_module_in_index, None, Site((b'cat-file', word.encode()), 0, True), KILLED_CHECK)
      for word in ('-t', '-s', 'blob')))
# 代表の場所(名前, 配置, 止める git, 狙い): 背景の副シェル・env で始まる前景・ふつうの前景・コマンド置換・`||` の左・
# 下のリポジトリの前景・下のリポジトリのコマンド置換
SIGNAL_SITES = tuple((name, layout_every_git, site, want) for name, site, want in KILL_SITES if name in (
    '隔離 ls-files --stage', '隔離 config の最後', 'ls-files -s', 'symbolic-ref', 'rev-parse refs/stash', '下の diff')) + (
        ('下の空ツリーの hash-object', T.layout_sub_no_head, Site((b'hash-object',)), KILLED_CONTEXTS),)


def core_limit(value):
    """core の上限。0 と 1 では、core を外の道具へ渡す設定の Linux で、終わり方の状態の core の印が変わる
    (1 は渡さない)。どちらも、作業フォルダへ core のファイルを作らない。"""
    def preexec():
        resource.setrlimit(resource.RLIMIT_CORE, (value, value))
    return preexec


def group_killed():
    cases = []

    def add(label, build, site, want, number, change=None, **kw):
        cases.append(Case('O 信号で終わる git', label, build, (None, want.replace('{rc}', str(128 + number))), change=change,
                          subs=('compare',), midway=Midway(site, int(number)), **kw))
    for name, site, want in KILL_SITES:
        add(f'KILL: {name}', layout_every_git, site, want, signal.SIGKILL)
    for name, build, change, site, want in EXTRA_KILLS:
        add(f'KILL: {name}', build, site, want, signal.SIGKILL, change)
    for name, build, site, want in SIGNAL_SITES:
        for word in ('TERM', 'HUP', 'INT', 'PIPE'):
            add(f'{word}: {name}', build, site, want, getattr(signal, 'SIG' + word))
        for limit in (0, 1):
            add(f'SEGV(core の上限 {limit}): {name}', build, site, want, signal.SIGSEGV, kw={'preexec': core_limit(limit)})
    return cases


def in_work(name, change):
    """読み手の作業フォルダ(記録の .work-*)の中のファイルを変える。"""
    def apply(world):
        found = [p for p in world.xdg.glob(f'dev-workflow/guard-*/.work-*/{name}')]
        if len(found) != 1:
            raise Mismatch(f'作業フォルダの {name} が {len(found)} 個')
        change(found[0])
    return apply


def new_in_work(name, make):
    """読み手の作業フォルダに、旧版がまだ作っていない名前の物を先に作る。"""
    def apply(world):
        found = list(world.xdg.glob('dev-workflow/guard-*/.work-*'))
        if len(found) != 1 or os.path.lexists(found[0] / name):
            raise Mismatch(f'作業フォルダが {len(found)} 個か、{name} がもう在る')
        make(found[0] / name)
    return apply


def into_directory(path):
    path.unlink()
    path.mkdir()


def to_self_mem(name):
    """.git/<name> を /proc/self/mem へのリンクに替える変更と、その戻し。元のファイルは名前を変えて残し、同じ実体のまま
    戻す(リンクの先には触れない)。"""
    def apply(world):
        path = world.repo / '.git' / name
        if path.exists():
            path.rename(path.with_name(name + '-kept'))
        path.symlink_to('/proc/self/mem')

    def undo(world):
        path = world.repo / '.git' / name
        path.unlink()
        kept = path.with_name(name + '-kept')
        if kept.exists():
            kept.rename(path)
    return apply, undo


def group_unreadable_work():
    """旧版の sha256_file(stderr を捨てない所)が、作業ファイルや config を読めないときの sha256sum の文。"""
    cases = []
    diff, status = SITE_OF['下の diff'], SITE_OF['下の status']
    closed = lambda path: path.chmod(0)      # noqa: E731
    for label, site, name, change in (
            ('下の差分のファイルが開けない', diff, 'context-diff.bin', closed), ('下の差分のファイルが無い', diff, 'context-diff.bin', Path.unlink),
            ('下の差分のファイルがフォルダに変わる', diff, 'context-diff.bin', into_directory),
            ('下の status のファイルが開けない', status, 'context-status.z', closed),
            ('下の index の一覧が開けない', SITE_OF['rev-parse HEAD'], 'context-1-stage.z', closed)):
        cases.append(Case('O 読めない作業ファイル', label, layout_every_git, (None, KILLED_CONTEXTS), subs=('compare',),
                          midway=Midway(site, in_work(name, change), lambda _world: None)))

    # 照合の途中(下のリポジトリの HEAD と tree を読む git の間)で壊す
    for label, name, stage, want in (
            ('下の rev-parse HEAD', '隔離 rev-parse HEAD(下)', 'context-1-stage.z', KILLED_CONTEXTS),
            ('下の ls-tree', '隔離 ls-tree(下)', 'context-1-stage.z', KILLED_CONTEXTS),
            ('ls-tree', '隔離 ls-tree', 'context-0-stage.z', KILLED_QUIET)):
        for word, change in (('開けない', closed), ('フォルダに変わる', into_directory)):
            cases.append(Case('O 読めない作業ファイル', f'照合の {label} の途中で、index の一覧が{word}', layout_every_git,
                              (None, want), subs=('compare',),
                              midway=Midway(SITE_OF[name], in_work(stage, change), lambda _world: None)))

    # 根のリポジトリの取り直しの作業ファイル(狙いは旧版の測定)
    for name, work, closed_want, directory_want in (
            ('ls-files -s', 'stage.z', 'retake-failed/no: 使い捨ての index を作れない', 'normal 作業ツリー=no git メタ=yes 変化=[index-tree]'),
            ('for-each-ref', 'refs.txt', 'retake-failed/no: 4-meta.txt を書けない', 'normal 作業ツリー=no git メタ=yes 変化=[refs refs]'),
            ('ls-files -o', 'untracked.raw.z', 'retake-failed/no: 一覧を並べ替えられない',
             'normal 作業ツリー=yes git メタ=no 変化=[untracked-removed untracked-removed untracked-removed] 退避=[ok ok ok]')):
        for word, change, want in (('開けない', closed, closed_want), ('フォルダに変わる', into_directory, directory_want)):
            cases.append(Case('O 読めない作業ファイル', f'{name} の出力の {work} が{word}', layout_every_git, (None, want),
                              subs=('compare',), midway=Midway(SITE_OF[name], in_work(work, change), lambda _world: None)))

    # 旧版がこれから消すか書く名前に、先に別の物が在る形(rm・bash のリダイレクト・sort の書き込みの文)
    for name, work, word, make, want in (
            ('ls-files -s', 'index.tmp', 'フォルダに替わる', Path.mkdir, failed('使い捨ての index を作れない')),
            ('ls-files -o', 'untracked.z', 'フォルダに替わる', Path.mkdir, failed('一覧を並べ替えられない')),
            ('ls-files -o', 'untracked.z', '開けない', lambda path: path.touch(0), failed('一覧を並べ替えられない')),
            ('ls-files -o', 'untracked.z', '開けるが書けない', lambda path: path.symlink_to('/dev/full'), failed('一覧を並べ替えられない'))):
        cases.append(Case('O 読めない作業ファイル', f'{name} の途中で、{work} が{word}', layout_every_git, (None, want),
                          subs=('compare',), midway=Midway(SITE_OF[name], new_in_work(work, make), lambda _world: None)))

    cases.append(Case(*SELF_MEM, layout_every_git, (None, named('config', run_rc='0')), subs=('compare',),
                      midway=Midway(SITE_OF['git-path config.worktree'], *to_self_mem('config'))))
    # 答える git 自身がリンクを解くので、CHANGE の行に、止めた git の番号が出る。伏せるのはその番号だけ
    cases.append(Case(*SELF_PID, layout_every_git, (None, (named('config', run_rc='0'), named('config'))), subs=('compare',), rcs=('0', '1'),
                      midway=Midway(SITE_OF['git-path config'], *to_self_mem('config'), shows_pid=True)))
    # 比較器自身の /proc/<番号>/mem は、読めると判定されるのに、開くか読むところで失敗する通常ファイル(開く側で中身が変わらない)。
    # config.worktree は、extensions.worktreeConfig の無い配置では git が読まないので、照合の読み取りだけが失敗する
    worktree = 'repo/.git/config.worktree'
    cases.append(Case('O 読めない作業ファイル', 'config.worktree が、読めると判定されるのに読めない', layout_every_git,
                      (None, named('config', run_rc='0')), subs=('compare',), midway=Midway(
                          SITE_OF['git-path config.worktree'], lambda w: (w.base / worktree).symlink_to(f'/proc/{os.getpid()}/mem'),
                          remove(worktree))))
    return cases


# ---- 比較の前提の外: 開いたプロセスによって中身が変わる特別なファイル ----

# 管理担当の決定(2026-12-28): 開いたプロセスによって中身が変わる特別なファイル(/proc/self の下など)へ、設定ファイルが
# 実行の途中で差し替わった形だけは、旧版と比べない。照合の途中に差し替えると、旧版の bash は空に読んで照合を通り(0 か 31)、
# Rust は読めない物として config-changed で止まる。ふつうのファイル・ふつうのリンク・読めないファイルは、ほかの群で
# 今までどおり比べる。ここでは Rust の結果を固定し、旧版の結果は流して記録に出す。下のリポジトリの作業ファイルが同じ
# リンクに替わった形も、同じ理由(旧版は空に読んで 0・31・32、Rust は読めない物として止まる)で、ここに置く。
SPECIAL = 'O 特別なファイル(比較の前提の外)'
SPECIAL_SITES = (('ls-files', Site((b'ls-files',), 0, True)), ('rev-parse', Site((b'rev-parse',), 0, True)),
                 ('ls-tree', Site((b'ls-tree',), 0, True)), ('config', Site((b'config',), 0, True)))
SPECIAL_NAME = 'config-changed/no'
SPECIAL_STDOUT = ('RESULT=incomparable\nWORKTREE_CHANGED=unknown\nGITMETA_CHANGED=yes\nREASON=config-changed\nGIT_SKIPPED=no\n'
                  'CHANGE=config\t<base>/repo/.gitmodules\n')


SPECIAL_WORK_STDOUT = ('RESULT=incomparable\nWORKTREE_CHANGED=unknown\nGITMETA_CHANGED=unknown\nREASON=retake-failed\n'
                       'GIT_SKIPPED=no\n')
SPECIAL_WORK_STDERR = ('sha256sum: -: Input/output error\n'
                       'ERROR [retake-failed] 5 要素を取り直せない: 下のリポジトリの状態を取得できない\n').encode()


@dataclasses.dataclass
class Special(Case):
    number: int = 0                 # 止める git の番号
    rust: tuple = (SPECIAL_NAME, SPECIAL_STDOUT, b'')      # Rust の結果の固定(名前, stdout, stderr)
    retakes: bool = False           # 取り直しの途中の件(元のリポジトリへの git を起動し、objects も足す)
    opened: bool = False            # 旧版も Rust も、リンクを git の出力先として開く件(開いた側の番号だけを伏せる)


def into_self_mem(path):
    path.unlink()
    path.symlink_to('/proc/self/mem')


# (作業ファイル, 差し替える時点の名前, 止める git, その番号)。後の git が同じ名前へ書かない時点に替える
SPECIAL_WORKS = (('context-status.z', '下の status', Site((b'status',), -1), 31), ('context-diff.bin', '下の diff', Site((b'diff',), -1), 30),
                 *((f'context-{number}-stage.z', 'rev-parse HEAD', SITE_OF['rev-parse HEAD'], 16) for number in (2, 1)))


def layout_clean_submodule(base):
    """変更の無い下のリポジトリが 1 つ。git が何も書かないので、リンクへの書き込みの失敗が起きない。"""
    return with_change(T.layout_submodule, run_git('checkout', '-q', '.', cwd='repo/sub'))(base)


def mask_opened(read):
    """git の出力先(fd 1)が /proc/<番号>/mem で、番号が、その git の親(リンクを開いた implement-guard)として観測した番号と
    等しい物だけを伏せる。ちょうど 1 回の git に無ければ失敗にする。"""
    found = 0
    for record, launch in zip(read.records, read.launches):
        kind, flags, pos, target = launch['fds'].get(1, (None,) * 4)
        if target == b'/proc/%d/mem' % record['ppid']:
            launch['fds'] = {**launch['fds'], 1: (kind, flags, pos, b'/proc/<pid>/mem')}
            found += 1
    if found != 1:
        raise Mismatch(f'観測した番号の /proc/<番号>/mem を出力先にした git が 1 つでない: {found}')


def group_special():
    cases = []

    def add(label, build, want, midway, number, **kw):
        cases.append(Special(SPECIAL, f'{number} 回目の git({label} が /proc/self/mem へのリンクに変わる',
                             T.with_files(build, {}, env=SIGNAL_SYSTEM), (None, want), subs=('compare',), rcs=('0', '1'), midway=midway,
                             number=number, **kw))
    for name in ('config', 'config.worktree'):
        for number, (word, site) in enumerate(SPECIAL_SITES, 1):
            # 旧版が止まるのは、差し替えた config を次の git 自身が読めない 1 つの時点だけ(ほかは空に読んで通る)
            stops = name == 'config' and word == 'config'
            want = (SPECIAL_NAME,) * 2 if stops else (named('config', run_rc='0'), named('config'))
            add(f'{word})の途中で、{name}', T.layout_clean, want, Midway(site, *to_self_mem(name)), number)
    for work, word, site, number in SPECIAL_WORKS:
        add(f'{word})の途中で、作業ファイルの {work}', T.layout_two_submodules, (named('submodule', run_rc='0'), named('submodule')),
            Midway(site, in_work(work, into_self_mem), lambda _world: None), number,
            rust=(KILLED_CONTEXTS, SPECIAL_WORK_STDOUT, SPECIAL_WORK_STDERR), retakes=True)
    for work in ('context-status.z', 'context-diff.bin'):
        add(f'rev-parse HEAD)の途中で、まだ書いていない作業ファイルの {work}', layout_clean_submodule, (named(run_rc='0'), named()),
            Midway(SITE_OF['rev-parse HEAD'], new_in_work(work, lambda path: path.symlink_to('/proc/self/mem')), lambda _world: None), 12,
            rust=(KILLED_CONTEXTS, SPECIAL_WORK_STDOUT, SPECIAL_WORK_STDERR), retakes=True, opened=True)
    return cases


def judge_special(case, old, new, shown, problems):
    """比較の前提の外の件。旧版の結果にかかわらず、Rust が終了値 33 で、固定した名前と出力で止まること。shown は Rust の
    stdout の比べる形。止まるまでの git は旧版と同じで、照合の途中の件では、元のリポジトリへの git を 1 回も起動しないこと。"""
    (want, stdout, stderr), name, was = case.rust, verdict(new, 'compare'), verdict(old, 'compare')
    if new.result.code != 33:
        problems.append(f'Rust が止まらずに通った({name})')
        if old.result.code == 33:
            problems.append(f'逆の形: 旧版は知らせて止まり({was})、Rust は通った({name})')
    if name != want:
        problems.append(f'Rust の結果が {want} でない: 終了値 {new.result.code}・{name}')
    if shown != stdout or new.text[1] != stderr:
        problems.append(f'Rust の出力が固定と違う: {readable(shown)}\n  stderr {readable(new.text[1])}')
    if new.copies or len(new.records) < case.number or not case.retakes and not all(map(isolated, new.records)):
        problems.append('Rust が cp か、元のリポジトリへの git を起動した(か、差し替えの git まで進んでいない)')
    compare_launches(old.launches[:len(new.launches)], new.launches, problems)


def run_special(case, base, watch, outcome):
    world, records, env = prepare(case, base, watch)
    number = stop_number(world, watch, records[0], 'compare', env, case.midway.at)
    if number != case.number:
        raise Mismatch(f'止める git が {case.number} 回目でない: {number}')
    before, problems, names = surroundings(world, records), [], [None]
    for _, run_rc, want in steps_of(case):
        for record in records:
            reads, added, label = {}, {}, f'compare --run-rc {run_rc}(記録 {record.side})'
            for legacy in (False, True):
                reads[legacy] = read_midway(world, watch, record, legacy, 'compare', env, case.midway, number, run_rc=run_rc)
                if case.opened:
                    mask_opened(reads[legacy])
                added[legacy] = check_surroundings(before, surroundings(world, records), f'{"旧版" if legacy else "Rust"}の {label}',
                                                   objects=not legacy and not case.retakes)
                restore_objects(world, added[legacy])
            found, was = [], verdict(reads[True], 'compare')
            judge_special(case, reads[True], reads[False], plain_text(reads[False].result.stdout, world, record), found)
            if case.retakes and added[True] != added[False]:
                found.append('足した objects が旧版と違う')
            if was != want:
                found.append(f'旧版の結果が狙いと違う(狙い {want} / 今 {was})')
            problems += [f'{label}: {p}' for p in found]
            if record.side == 'O':      # 記録 R も同じ狙いと照らすので、書き出すのは 1 行だけ
                names.append(was)
                outcome.notes.append(f'{case.label}・--run-rc {run_rc}: 旧版 {reads[True].result.code}({was})/ '
                                     f'Rust {reads[False].result.code}({verdict(reads[False], "compare")})')
    outcome.verdicts.append((case.group, case.label, tuple(names)))
    if problems:
        raise Mismatch('; '.join(problems[:10]))
    outcome.cases += 1


def group_retake_budget():
    return split_budget('読む量の予算の境目(HEAD が無い。空ツリーの計算の前で切れると理由が空)', 'O 予算', T.layout_no_head,
                        (117_810, 121_932, 125_992))


# ---- 群 P(名前と表示) ----

ODD_NAMES = (('改行', b'new\nline'), ('改行と偽の行', b'x\nRESULT=normal\nCHANGE=refs\t+ y'), ('タブ', b'tab\tname'), ('引用符', b'q"uote'),
             ('円記号', b'back\\slash'), ('制御文字', b'\x01\x1b[31m\x7f'), ('UTF-8 でない', b'bad\xff\xfename'), ('- で始まる', b'-rf'),
             ('空白', b' two  words '), ('末尾の改行', b'end\n'), ('日本語', '日本語.txt'.encode()), ('グロブ', b'*?[a]'), ('$ と `', b'$HOME`id`'),
             ('行の頭', b'CHANGE=head'), ('8 進に見える', b'\\101'))
# git が受け付けるブランチの名前
ODD_BRANCHES = (('引用符', b'q"uote'), ('日本語', '枝'.encode()), ('UTF-8 でない', b'bad\xff'), ('$ と `', b"a$(id)`x`'"), ('=', b'RESULT=normal'),
                ('->', b'a->b'))
ODD_STASHES = (('タブ', b'a\tCHANGE=refs\tb'), ('制御文字', b'\x01\x1b[31mred\x7f'), ('復帰', b'x\rRESULT=normal'), ('UTF-8 でない', b'bad\xff\xfe'),
               ('空白', b'  two   words  '), ('日本語', '退避 1'.encode()), ('- で始まる', b'-n'), ('%', b'%s%n\\n'))


def raw_path(world, name):
    return Path(os.fsdecode(os.fsencode(str(world.repo)) + b'/' + name))


def set_message(text):
    """stash の記録の、いちばん新しい行の文を替える(git は制御文字をそのまま出す)。"""
    def change(world):
        path = world.repo / '.git/logs/refs/stash'
        rows = path.read_bytes().split(b'\n')[:-1]
        rows[-1] = rows[-1].split(b'\t', 1)[0] + b'\t' + text
        path.write_bytes(b''.join(r + b'\n' for r in rows))
    return change


def layout_odd_state(base):
    """記録の置き場のパスに、引用の要る文字がある配置。"""
    world = T.new_world(base)
    world.xdg = world.base / 'st\x01ate"x"\\'
    world.xdg.mkdir()
    return world


def group_names():
    cases = []
    add = compare_adder(cases, 'P 名前と表示')
    ok = ('ok',)
    # Mac では作れない名前を含む。範囲 full は Linux だけで流すので、一覧はどの機械でも同じ形にする
    for label, name in ODD_NAMES:
        def layout(base, name=name):
            world = T.new_world(base)
            raw_path(world, b'0-gone ' + name).write_bytes(b'1')
            raw_path(world, name + b' 1-changed').write_bytes(b'2')
            return world

        def change(world, name=name):
            raw_path(world, b'0-gone ' + name).unlink()
            raw_path(world, name + b' 1-changed').write_bytes(b'22')
            raw_path(world, name).write_bytes(b'3')
        # 追加と変更は git の並びの順に出る。追加した名前は、変えた名前の頭なので先に来る
        add(f'未追跡の名前: {label}', named('status', 'untracked-added', 'untracked-changed', 'untracked-removed', base=ok * 2), change, layout)

    def odd_links(base):
        world = T.new_world(base)
        for index, (_, name) in enumerate(ODD_NAMES):
            os.symlink(name, os.fsencode(str(world.repo / f'link{index:02d}')))
        return world
    add('未追跡のリンクの行き先の全部の名前', named(*['untracked-changed'] * len(ODD_NAMES), base=ok * len(ODD_NAMES)), lambda w: [
        (w.repo / f'link{i:02d}').unlink() or (w.repo / f'link{i:02d}').symlink_to('elsewhere') for i in range(len(ODD_NAMES))], odd_links)
    add('追跡中の名前の全部', named('tracked-diff', 'status'), lambda w: [raw_path(w, n).write_bytes(b'2') for _, n in ODD_NAMES],
        with_change(T.layout_clean, lambda w: [raw_path(w, n).write_bytes(b'1') for _, n in ODD_NAMES],
                    run_git('add', '-A'), run_git('commit', '-q', '-m', 'names')))
    for label, name in ODD_BRANCHES:
        ref = os.fsdecode(b'refs/heads/' + name)
        add(f'ブランチの名前: {label}', named('branch', 'refs', 'refs'), both(
            run_git('update-ref', ref, 'HEAD'), run_git('symbolic-ref', 'HEAD', ref), run_git('update-ref', '-d', ref + '-old')),
            with_change(T.layout_clean, run_git('update-ref', ref + '-old', 'HEAD')))
    for label, text in ODD_STASHES:
        add(f'stash の文: {label}', named('refs', 'stash', 'stash'), both(
            run_git('stash', 'drop', '-q'), write('repo/a.txt', b'again\n'), run_git('stash', '-q'), set_message(text + b' new')),
            with_change(T.layout_stash, set_message(text)))

    def odd_task(base):
        world = T.new_world(base)
        world.task = 'task/t "1"\n.md'
        (world.repo / 'task/t.md').rename(world.repo / world.task)
        return world
    add('タスク本文の名前', named('untracked-changed', base=ok), lambda w: (w.repo / w.task).write_bytes(b'x'), odd_task)
    add('タスク本文の名前(無視。T 行の報告)', named('untracked-changed', base=ok), lambda w: (w.repo / w.task).write_bytes(b'x'),
        with_change(odd_task, append('repo/.git/info/exclude', b'task/\n')))
    add('記録の置き場の名前', named('tracked-diff', 'status', 'untracked-changed', base=ok), both(write('repo/a.txt', b'x\n'), WT_CHANGE),
        layout_odd_state)
    return cases


# ---- Rust の compare が起動するもの(git だけ) ----

EVERY_CHANGE = both(
    write('repo/a.txt', b'c\n'), run_git('stash', '-q'), COMMIT, run_git('checkout', '-q', '-b', 'other'), write('repo/a.txt', b'd\n'),
    WT_CHANGE, remove('repo/u2.txt'), append('repo/task/t.md', b'x\n'), write('repo/new.txt', b'n'), append('repo/sub/x', b'y'))
CHILD_CASES = (
    ('変化なし', T.layout_clean, named(run_rc='0'), None),
    ('全部の要素の変化', T.layout_submodule, named(
        'tracked-diff', 'status', 'submodule', 'untracked-added', 'untracked-changed', 'untracked-changed', 'untracked-removed',
        'head', 'index-tree', 'branch', 'refs', 'refs', 'refs', 'stash', 'stash', base=('ok',) * 3, run_rc='0'), EVERY_CHANGE))


def group_children():
    return [Case('L 起動するもの', label, build, (None, want), change=change) for label, build, want, change in CHILD_CASES]


def run_child(case, base, watch, outcome):
    """最後まで進む compare で、Rust の入口の直接の子が git だけで、結果の名前が狙いと同じこと(1 件)。"""
    if not T.strace_works():        # 固定した件数と合わないので、件数の確かめも不合格になる
        outcome.not_run.append(f'{case.group}/{case.label}: strace が使えない')
        return
    world, records, env = prepare(case, base, watch)
    trace = base / 'trace'
    args = [b'-f', b'-qq', b'-e', T.TRACE_CHILDREN, b'-o', os.fsencode(trace), os.fsencode(str(T.FIXTURE))]
    args += [os.fsencode(a) for a in reader_argv('compare', world, records[1])]
    result = A.launch(shutil.which('strace'), 'strace', args, env, cwd=str(world.cwd), base=str(world.base), timeout=300,
                      label='strace')
    bad = T.judge_children(trace.read_bytes(), {'git': os.fsencode(str(watch.git.bin / 'git'))})
    name = verdict(types.SimpleNamespace(result=result), 'compare')
    if name != case.want[1]:
        bad.append(f'Rust の結果が狙いと違う(狙い {case.want[1]} / 今 {name}): {result.stderr[-200:]!r}')
    if bad:
        outcome.failures.append(f'{case.group}/{case.label}: ' + '; '.join(bad))
    else:
        outcome.cases += 1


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
    """stdout と stderr の書き出しの失敗。ファイルの大きさの上限(RLIMIT_FSIZE)は、旧版の中間のファイルの書き込みも
    止める(00:35 の決定で比べない)ので使わない。"""
    hook = write('repo/.git/hooks/zz', b'z')
    sources = (('config-check 同じ', 'config-check', None, None, '0'),
               ('config-check 設定の違い', 'config-check', append('repo/.git/config', CONFIG_ADD), None, '0'),
               ('config-check 記録が無い', 'config-check', None, file_edit(ORIGINS, Path.unlink), '0'),
               ('compare hooks の違い', 'compare', hook, None, '0'),
               ('compare 設定の違い', 'compare', append('repo/.git/config', CONFIG_ADD), None, '0'),
               ('compare 使用先の違い', 'compare', add_gitlink('newsub'), None, '0'),
               # ここから判定の行(RESULT= より後)と、取り直しの失敗の行
               ('compare 判定 normal', 'compare', None, None, '0'),
               ('compare 判定 takeover', 'compare', both(append('repo/u1.txt', b'x'), run_git('branch', 'added')), None, '1'),
               ('compare 判定 fallback', 'compare', None, None, '1'),
               ('compare 取り直しの失敗', 'compare', lose_blob, None, '0'))
    cases = []
    for name, sub, change, change_record, run_rc in sources:
        for stream in ('stdout', 'stderr'):
            for kind in ('full', 'closed', 'dir', 'file'):
                cases.append(Case('H 出力の故障', f'{name}: {stream} が {kind}', T.layout_clean, (None, None), change=change,
                                  edit=change_record, subs=(sub,), kw={stream: kind}, rcs=(run_rc,)))
            cases.append(Case('H 出力の故障', f'{name}: {stream} が閉じたパイプ(SIGPIPE 無視)', T.layout_clean,
                              (None, None), change=change, edit=change_record, subs=(sub,), rcs=(run_rc,),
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
        self.chains = chains        # サブコマンド → n を増やしたときの結果の名前の並び(旧版の実測。budget_name の形)


BIG = 2_400_000            # 何度も読む include 先の大きさ
PAD_LIMIT = 17_000_000
SHA_CACHE = {}


def pad_text(n):
    return b'#' * (n - 1) + b'\n'


def layout_pad(build):
    def make(base):
        world = build(base)
        (world.base / 'big.cfg').write_bytes(pad_text(BIG))
        (world.base / 'pad.cfg').write_bytes(pad_text(1))
        # 成り立たない条件の include 先は、照合では読むが、git の 1 回ごとの読む量には数えない(take が通る)
        append('repo/.git/config', b'[includeIf "onbranch:other"]\n\tpath = {base}/big.cfg\n'
                                   b'[includeIf "onbranch:other"]\n\tpath = {base}/pad.cfg\n')(world)
        return world
    return make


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


RETAKE = 'retake-failed'


def split_budget(label, group, build, cuts):
    """読む量の境目を compare で全部見る件。取り直しの git ごとに境目が 1 つずつ(約 1,015 バイトおき)あり、1 件では長いので、
    n の範囲を 4 つに分ける。範囲の端は前後の件の両方で見る。cuts は境目と境目の真ん中。境目は配置のパスの長さと
    機械の /etc/gitconfig の大きさで動くので、長さは even_base でそろえ、/etc/gitconfig は信号の件と同じく読ませない。"""
    build = T.with_files(build, {}, env=SIGNAL_SYSTEM)
    chains = (('normal', RETAKE), (RETAKE,), (RETAKE,), (RETAKE, CHANGED_LATE, CHANGED_EARLY))
    ends = (1, *cuts, 16_000_000)
    return [Budget(f'{label}: compare {i + 1}/4', layout_pad(build), set_pad(81), ends[i], ends[i + 1], {'compare': chains[i]}, group=group)
            for i in range(4)]


def group_budget():
    big = {'config-check': ('same', CHANGED_LATE, CHANGED_EARLY)}
    both_early = {'config-check': ('same', CHANGED_EARLY), 'compare': ('normal', CHANGED_EARLY)}
    both_late = {'config-check': ('same', CHANGED_LATE), 'compare': ('normal', CHANGED_LATE)}
    return [
        Budget('読む量 200 MiB(include 先の 1 つの大きさを 1 バイトずつ動かす)', layout_pad(T.new_world), set_pad(81), 1,
               16_000_000, big),
        *split_budget('読む量 200 MiB', 'I 予算', T.new_world, (117_798, 121_920, 125_980)),
        Budget('1 ファイル 16 MiB', layout_pad(T.new_world), set_pad(1), 1, PAD_LIMIT, both_early),
        Budget('plan-root の数 2,000', T.layout_clean,
               set_rows(ORIGINS, b'plan-root\t', lambda i, first: b'plan-root\t/x'), 5, 2100, both_early),
        Budget('使用先の root の候補の数 2,000', T.layout_clean,
               set_rows(CONTEXTS, b'root\t', lambda i, first: b'root\t0:0\t/nowhere/%d' % i), 5, 2100, both_late),
        Budget('使用先の行の数 2,000', T.layout_clean, set_rows(CONTEXTS, b'context\t', inactive_context), 1, 2100, both_early),
    ]


def budget_name(name):
    """並びと照らす短い名前。判定は RESULT だけ、取り直しの失敗は理由を外す(理由の並びは verdicts.json が持つ)。"""
    return RETAKE if name.startswith(RETAKE + '/') else name.split(' ')[0]


def budget_key(read, sub):
    """2 分探索で見分ける値: 結果の名前と、元のリポジトリへの git の数。予算が切れた git の地点ごとに違う値になる
    (n を増やすと数は減るだけなので、同じ理由が離れて 2 回出ても見落とさない)。"""
    return f'{verdict(read, sub)}・git {sum(not isolated(r) for r in read.records)}'


def once_in_a_row(names):
    return [name for i, name in enumerate(names) if i == 0 or names[i - 1] != name]


# 予算の件の置き場のパスの長さ。読む量の境目は、記録に入るパスの長さで動く。HOME の長さは機械で違うのでそろえる
BUDGET_PATH = 128


def even_base(base):
    """base の下の、パス全体が BUDGET_PATH バイトになる場所。HOME が長すぎてそろえられなければ止める。"""
    rest = BUDGET_PATH - len(os.fsencode(str(base))) - 1
    if rest < 1:
        raise AssertionError(f'比較器の置き場のパスが長すぎる(HOME を {1 - rest} バイト以上短くする): {base}')
    return Path(base) / ('p' * rest)


def run_budget(case, base, watch, outcome):
    """境目を Rust の 2 分探索で全部見つけ、その前後(n と n+1)で旧版と Rust を比べる。旧版の結果が前後で
    変わり、並びが実測と同じことを確かめる(境目が 1 つでもずれれば、前後のどちらかで旧版と違う)。"""
    prepared = Case(case.group, case.label, case.build, (None, None))
    world, records, env = prepare(prepared, even_base(base), watch)
    problems = []
    for sub in case.chains:
        seen = {}

        def probe(n):
            if n not in seen:
                case.set_n(records, world, n)
                seen[n] = budget_key(read_once(world, watch, records[1], OLD_READER, sub, env), sub)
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
        if tuple(once_in_a_row([budget_name(k.rsplit('・', 1)[0]) for k in chain])) != case.chains[sub]:
            problems.append(f'{sub}: 結果の並びが実測と違う: {chain}(境目 {edges})')
        for n in sorted({case.low, case.high, *edges, *(n + 1 for n in edges)}):
            case.set_n(records, world, n)
            before = surroundings(world, records)
            reads = {}
            for record in records:
                found = []
                old, new = read_pair(world, watch, records, record, sub, env, before, found)
                reads[record.side, True], reads[record.side, False] = old, new
                if budget_key(old, sub) != seen[n]:
                    found.append(f'旧版 {budget_key(old, sub)} / Rust {seen[n]}')
                problems += [f'{sub}(n={n}・記録 {record.side}): {p}' for p in found]
                outcome.reads += 1
            judge_records(reads, sub, problems)
        outcome.verdicts.append((case.group, f'{case.label}: {sub}', tuple(chain)))
    if problems:
        raise Mismatch('; '.join(problems[:10]))
    outcome.cases += 1


# ---- 信号(両方が起動する git の地点の全部。旧版だけが起動する道具の地点は、固定期待と Rust の単体テストで見る) ----

SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
# /etc/gitconfig の有無は機械で違い、あると(空でも)隔離した git が 1 回増える。機械の物は読ませず、system の設定が
# ある配置と無い配置(GIT_CONFIG_SYSTEM の先のファイルの有無)の両方を、どの機械でも流す。
SIGNAL_SYSTEM = {'GIT_CONFIG_SYSTEM': '{base}/system.cfg'}
SIGNAL_LAYOUTS = {f'{name}{"" if there else "・system の設定なし"}':
                  T.with_files(build, {'system.cfg': b'[core]\n\tabbrev = 16\n'} if there else {}, env=SIGNAL_SYSTEM)
                  for there in (True, False)
                  for name, build in (('清潔', T.layout_clean), ('下のリポジトリと include', T.layout_signal_rich))}


class Signals:
    """1 つの配置と 1 つのサブコマンドで、git の起動の全部(compare は取り直しの git も)を順に止めて信号を送る件。"""

    def __init__(self, layout, sub, sig, count, ignored=False):
        self.group, self.layout, self.sub, self.sig = 'H 信号', layout, sub, sig
        self.count, self.ignored = count, ignored
        self.label = f'{sub}: {sig.name}{"(無視した起動)" if ignored else ""}({layout})'


# 配置ごとの地点の数(実測。旧版と Rust で同じ)。値は (隔離した git, 取り直しの、元のリポジトリへの git)
SIGNAL_POINTS = {'清潔': (7, 13), '下のリポジトリと include': (14, 15), '清潔・system の設定なし': (6, 13),
                 '下のリポジトリと include・system の設定なし': (13, 15)}


def group_signal():
    cases = []
    for layout, (checks, retakes) in SIGNAL_POINTS.items():
        for sub in SUBS:
            for sig in SIGNALS:
                for ignored in (False, True):
                    cases.append(Signals(layout, sub, sig, (checks, retakes if sub == 'compare' else 0), ignored))
    return cases


def judge_signal(case, old, new, problems):
    """信号を送った旧版と Rust の終わり方。件ごとに 1 つに決まる。途中で終わったときに、合格に見える行を出さない。"""
    want = 0 if case.ignored else 20
    for who, read in (('旧版', old), ('Rust', new)):
        if read.result.code != want:
            problems.append(f'信号の後の{who}の終了値が {want} でない: {read.result.code}')
        if not case.ignored and read.result.stdout:
            problems.append(f'信号で終わった{who}が stdout に書いた: {A.clip(read.result.stdout)}')


def run_signals(case, base, watch, outcome):
    prepared = Case(case.group, case.label, SIGNAL_LAYOUTS[case.layout], (None, None), subs=(case.sub,))
    world, records, env = prepare(prepared, base, watch)
    record, before, problems = records[1], surroundings(world, records), []
    # 信号を送らない読み。地点の数を両方で測る
    pair = read_pair(world, watch, records, record, case.sub, env, before, problems, read=read_once)
    points = [(sum(map(isolated, r.records)), sum(not isolated(x) for x in r.records)) for r in pair]
    if points != [case.count] * 2:
        raise Mismatch(f'信号の地点(隔離した git・元のリポジトリへの git)の数が固定と違う: 旧版 {points[0]}・Rust {points[1]} / '
                       f'固定 {case.count}')
    total = sum(case.count)

    def send(number, world, watch, record, legacy, sub, env, run_rc):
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
        run = read_once(world, watch, record, legacy, sub, env, run_rc=run_rc, during=during, stop_at=(number,),
                        preexec=T.ignore_signal(case.sig) if case.ignored else None)
        stopped = next((r for r in run.records if r['seq'] == number), None)
        if stopped is None or isolated(stopped) != (number <= case.count[0]):
            raise Mismatch(f'{number} 番目の起動が、狙った git でない')
        if died[0] and (legacy or not T.writes_to_fifo(stopped)):
            raise Mismatch(f'{number} 番目: 解放の前に終わった(罠を後へ延ばさなかった)')
        return run
    # 無視した起動は、最後の地点だけで確かめる(どの地点でも、罠を置けないことは同じ)
    for number in range(total, total + 1) if case.ignored else range(1, total + 1):
        found = []
        old, new = read_pair(world, watch, records, record, case.sub, env, before, found, read=functools.partial(send, number))
        judge_signal(case, old, new, found)
        problems += [f'{number} 番目: {p}' for p in found]
        outcome.reads += 1
    if problems:
        raise Mismatch('; '.join(problems[:10]))
    outcome.cases += 1


# ---- fd 0・1・2 を閉じた起動(08:55 の決定。旧版と Rust の固定期待をそれぞれ確かめ、互いには比べない) ----

CLOSED_FDS = FIXTURES / 'closed_fds.json'
CLOSED_SETS = ((0,), (1,), (2,), (0, 1, 2))
CLOSED_SCENARIOS = (('config-check 同じ', 'config-check', None, '0'),
                    ('config-check 設定の違い', 'config-check', append('repo/.git/config', CONFIG_ADD), '0'),
                    ('compare 同じ', 'compare', None, '0'),
                    ('compare hooks の違い', 'compare', write('repo/.git/hooks/zz', b'z'), '0'),
                    ('compare 変化あり', 'compare', append('repo/u1.txt', b'x'), '1'),
                    ('compare 変化なし(--run-rc 1)', 'compare', None, '1'))


def plain_text(data, world, record):
    data = scrub(data, record).replace(os.fsencode(str(world.base)), b'<base>')
    return data.decode('utf-8', 'surrogateescape')


def closed_fd_results(root):
    out = {}
    for name, sub, change, run_rc in CLOSED_SCENARIOS:
        base = Path(root) / f'closed-{next_number():04d}'
        base.mkdir(parents=True)
        try:
            watch = Watch(base / 'watch')
            world, records, env = prepare(Case('', name, T.layout_clean, (None, None), change=change), base, watch)
            for fds in CLOSED_SETS:
                label = f'{name}: fd {",".join(map(str, fds))} を閉じた'
                out[label] = {}
                for side, legacy in (('old', True), ('rust', False)):
                    read = read_once(world, watch, records[1], legacy, sub, env, run_rc=run_rc, preexec=A.close_fds(fds))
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
    # (名前, 変更, 記録の書き換え, compare の --run-rc, 結果の名前)。名前は ASCII の小文字だけ
    ('same', None, None, '0', ('same', named(run_rc='0'))),
    ('config', append('repo/.git/config', CONFIG_ADD), None, '0', CONFIG),
    ('hooks', write('repo/.git/hooks/added', b'x\n', 0o755), None, '0', HOOKS),
    ('missing', None, file_edit(ORIGINS, Path.unlink), '0', MISSING),
    ('malformed', None, MALFORMED, '0', CONFIG),
    ('fallback', None, None, '1', ('same', named())),
    ('takeover', both(write('repo/a.txt', b'changed\n'), append('repo/u1.txt', b'x'), remove('repo/u2.txt'),
                      write('repo/u3.txt', b'new\n'), append('repo/task/t.md', b'more\n'),
                      run_git('update-ref', 'refs/heads/added', 'HEAD')), None, '1',
     ('same', named('tracked-diff', 'status', 'untracked-changed', 'untracked-changed', 'untracked-added',
                    'untracked-removed', 'refs', base=('ok', 'ok', 'ok')))),
    ('retake', lose_blob, None, '0', ('same', failed('write-tree が失敗した(rc=128)'))),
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


def mac_read(world, watch, record, sub, env, legacy, run_rc):
    """固定期待と比べる形の結果。"""
    read = read_once(world, watch, record, legacy, sub, env, run_rc=run_rc)
    if read.result.code == RETIRED_CODE:
        raise Mismatch(f'{sub} が、消した境界の印の終了値 {RETIRED_CODE} を返した')
    return read, {'code': read.result.code, 'stdout': plain_text(read.result.stdout, world, record),
                  'stderr': plain_text(A.normalize(read.result, legacy).stderr, world, record)}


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
    for name, change, edit_record, run_rc, names in MAC_CASES:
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
                    read, result = mac_read(world, watch, record, sub, env, legacy, run_rc)
                    got.append(result)
                    if verdict(read, sub) != want:
                        raise Mismatch(f'{name} の {sub}: 結果の名前が狙いと違う(狙い {want} / 今 {verdict(read, sub)})')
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
    """名前つきの件を固定期待と比べる。"""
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


def judge_expected(read, sub, code, reason, launches, stdout, observed=True):
    """Rust の 1 回の結果が、終了値・REASON・git を起動するか・stdout の全体のとおりか。照合の失敗は git を 1 回も起動せず、
    config-check は隔離した git だけ、compare は元のリポジトリへの git も起動する。observed が偽なら、観測器を通して
    いないので起動は見ない。stdout は比べる形(plain_text)の全体。"""
    shown, have = readable(read.result.stdout), read.text[0]
    if read.result.code != code or fields_of(read.result).get(b'REASON', b'').decode() != reason:
        raise Mismatch(f'{sub}: 終了値 {read.result.code}・stdout {shown}\n  stderr {readable(read.result.stderr)}')
    if have != stdout.encode():
        raise Mismatch(f'{sub}: stdout が違う: {readable(have)}\n  狙い {readable(stdout)}')
    if code == 0 and read.result.stderr or code == 33 and not re.fullmatch(
            rb'ERROR \[' + reason.encode() + rb'\] [^\n]+\n', read.result.stderr):
        raise Mismatch(f'{sub}: stderr が違う: {readable(read.result.stderr)}')
    if read.copies:
        raise Mismatch(f'{sub}: cp を起動した')
    real = sum(not isolated(r) for r in read.records)
    if observed and (bool(read.records) != launches or bool(real) != (launches and sub == 'compare')):
        raise Mismatch(f'{sub}: git の起動が {len(read.records)} 回(元のリポジトリへは {real} 回)')


def expect_read(world, watch, record, sub, env, code, reason, launches, stdout, observed=True):
    """Rust の結果を直に確かめる(旧版が無い Mac の件)。"""
    before = surroundings(world, [record])
    read = read_once(world, watch, record, False, sub, env)
    check_surroundings(before, surroundings(world, [record]), sub)
    read.text = (plain_text(read.result.stdout, world, record).encode(), read.text[1])
    judge_expected(read, sub, code, reason, launches, stdout, observed)
    return read


def layout_nfd(base):
    """名前が NFD(か + 濁点)の include 先と hooks のファイル。"""
    world = layout_mac(base)
    name = unicodedata.normalize('NFD', 'が') + '.cfg'
    (world.base / name).write_bytes(b'[core]\n\tabbrev = 11\n')
    append('repo/.git/config', b'[include]\n\tpath = {base}/' + name.encode() + b'\n')(world)
    (world.repo / '.git/hooks' / unicodedata.normalize('NFD', 'ぎ')).write_bytes(b'n\n')
    return world


# (名前, 配置, 変更, 渡す環境, config-check の (終了値, REASON, git を起動するか, stdout の全体), compare の同じ組)
CONFIG_SAME = (0, '', True, 'CONFIG=same\nGIT_SKIPPED=no\n')
SELF_SAME = (CONFIG_SAME, (0, '', True, 'RESULT=normal\nWORKTREE_CHANGED=no\nGITMETA_CHANGED=no\n'))


def stopped_compare(reason, changed):
    return (33, reason, False, f'RESULT=incomparable\nWORKTREE_CHANGED=unknown\nGITMETA_CHANGED=yes\nREASON={reason}\n'
                               f'GIT_SKIPPED=yes\nCHANGE={reason.split("-")[0]}\t<base>/{changed}\n')


def self_hooks(changed):
    return CONFIG_SAME, stopped_compare('hooks-changed', changed)


def self_config(changed):
    return ((33, 'config-changed', False, 'RESULT=incomparable\nREASON=config-changed\nGIT_SKIPPED=yes\n'
                                          f'CHANGE=config\t<base>/{changed}\n'), stopped_compare('config-changed', changed))


NFD_HOOK = 'repo/.git/hooks/' + unicodedata.normalize('NFD', 'ぎ')
NFD_CONFIG = unicodedata.normalize('NFD', 'が') + '.cfg'
SELF_CASES = (
    ('下のリポジトリと include', T.layout_signal_rich, None, {}, SELF_SAME),
    ('HEAD 無し', T.layout_no_head, None, {}, SELF_SAME),
    ('linked worktree', T.layout_worktree, None, {}, SELF_SAME),
    ('同じ中身の新しい設定のファイル', layout_mac, replace_same('repo/.git/config'), {}, SELF_SAME),
    ('.git のフォルダの置き換え', layout_mac, replace_dir('repo/.git'), {}, self_config('repo/.git/config')),
    ('~/.gitconfig を作る', layout_mac, write('home/.gitconfig', CONFIG_ADD), {}, self_config('home/.gitconfig')),
    ('NFD の名前', layout_nfd, None, {}, SELF_SAME),
    ('NFD の名前の hooks を変える', layout_nfd, append(NFD_HOOK, b'x'), {}, self_hooks(NFD_HOOK)),
    ('NFD の名前の include 先を変える', layout_nfd, append(NFD_CONFIG, CONFIG_ADD), {}, self_config(NFD_CONFIG)),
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
        for sub, want in zip(SUBS, wants):
            try:
                expect_read(world, watch, record, sub, env, *want, observed=not system_git)
                if system_git:      # 同じ git を観測器を通してもう 1 回読み、起動の有無も確かめる
                    through = Watch(base / f'watch-{sub}', git=system_git)
                    world.path_prefix = [*through.path, os.path.dirname(system_git)]
                    expect_read(world, through, record, sub, T.side_env(world, extra), *want)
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
SYSTEM_CASES = (('', None, SELF_SAME), (' で設定の違い', append('repo/.git/config', CONFIG_ADD), self_config('repo/.git/config')))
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
    """署名後の実行物: 名前つきの件(4 つの結果を含む)と、Rust の take の記録を config-check と compare で読む 2 件。"""
    run_mac_fixed(root, outcome, False)
    self_case(root, outcome, *SELF_CASES[0])


# ---- 旧 selftest(config-check と compare を Rust へ) ----

SELFTEST_IDS = ('A', 'B1', 'B2', 'B3', 'B4', 'B5', 'B6', 'B7', 'B8', 'B9', 'B10', 'B11', 'B12', 'C10', 'D1', 'D2', 'D3', 'D4', 'D5',
                'D6', 'E1', 'E2', 'E3', 'E4', 'E5', 'E6', 'E7', 'E8', 'E9', 'E10', 'F1', 'F2', 'F3', 'F4', 'F5', 'F6', 'G',
                'H1', 'I', 'K', 'M1', 'M2', 'M3', 'M4', 'M5', 'M6', 'M7', 'M9', 'M10', 'M11', 'M12', 'M14', 'M15', 'M16',
                'M18', 'M20', 'M21', 'M22', 'M23', 'M24', 'M25', 'M26', 'N1', 'N2', 'N3', 'N6', 'N7', 'N8', 'N10', 'N11', 'N12')
SELFTEST_MIN_RUST_LINES = 1168         # Rust を通った起動を含む確かめの行の最低件数(基準の容器の実測)
WRAPPER = """#!/usr/bin/env bash
# S3I-C の Rust 流しの包み。決めたサブコマンドは Rust の検査専用入口だけへ渡す(旧版へは回さない)。ほかのサブコマンドは
# 旧版へ渡す(Rust 流しは S3I-A と S3I-B の比較器で見る)。
case "${{1-}}" in
  {subs}) printf '%s\\n' "$1" >> '{log}'; exec '{rust}' "$@" ;;
  *) exec bash '{old}' "$@" ;;
esac
"""


def write_wrapper(directory, rust, subs=SUBS):
    """Rust へ渡すサブコマンドが subs の包み。(包み, Rust への起動の記録)。"""
    directory.mkdir(parents=True, exist_ok=True)
    log = directory / 'rust.log'
    head = WRAPPER.format(old=OLD, rust=rust, log=log, subs='|'.join(subs)).encode()
    path = directory / 'wrapper.sh'
    path.write_bytes(head + 'exit 98\n# ---- 以下は旧版の本文(実行されない) ----\n'.encode() + OLD.read_bytes())
    path.chmod(0o755)
    return path, log


def selftest_once(case_id, root, rust, subs=SUBS):
    """1 つの ID を旧版流し(rust=False)か Rust 流しで流す。(ID, 行, Rust への起動)。"""
    directory = Path(root) / f'selftest-{case_id}-{"rust" if rust else "old"}'
    directory.mkdir(parents=True)
    if not rust:
        return A.run_selftest(None, [case_id], directory)[0]
    wrapper, log = write_wrapper(directory / 'wrap', T.FIXTURE, subs)
    return A.run_selftest(wrapper, [case_id], directory, log)[0]


def run_selftests(root, outcome, jobs, ids=SELFTEST_IDS, dump=None):
    allowed = {(e['case'], e['line']) for e in fixed_json('selftest_allowed.json')['items']}
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        old = [pool.submit(selftest_once, i, root, False) for i in ids]
        rust = [pool.submit(selftest_once, i, root, True) for i in ids]
        old, rust = [f.result() for f in old], [f.result() for f in rust]
    if dump:
        Path(dump).write_text(json.dumps([{'case': c, 'line': A.selftest_text_key(t), 'reason': ''} for _, lines, _ in rust
                                          for v, c, t in lines if v == 'FAIL'], ensure_ascii=False, indent=1) + '\n')
    lines, old_only, problems = A.judge_selftest(old, rust, allowed, SELFTEST_MIN_RUST_LINES)
    outcome.failures += [f'旧 selftest: {p}' for p in problems]
    outcome.cases += len(ids) if not problems else 0
    print(f'S3I-C: 旧 selftest: {len(ids)} 個の ID・Rust を通った行 {lines} 件(最低 {SELFTEST_MIN_RUST_LINES} 件)・'
          f'旧版だけの行 {old_only} 件', flush=True)


# ---- 消した境界の印 ----

IG_SOURCES = HERE.parent / 'crates/cli/src/commands/implement_guard'


def run_no_mark(_root, outcome):
    """境界の印の文字が、Rust の実行物のバイト列にも、ソースにも残っていないこと。"""
    sources = sorted(IG_SOURCES.rglob('*.rs'))
    if len(sources) < 10:
        raise Mismatch(f'ソースが見つからない({len(sources)} 個)')
    for name, paths in (('実行物', [Path(str(T.FIXTURE))]), ('ソース', sources)):
        found = [p.name for p in paths if RETIRED_MARK in p.read_bytes()]
        if found:
            outcome.failures.append(f'境界の印 {RETIRED_MARK.decode()} が{name}に残っている: {found}')
        else:
            outcome.cases += 1


# ---- 固定 ----

# 固定ファイルの sha256。ファイルだけを書き換えても通らないようにする。
FIXED_PINS = {
    'case_lists.json': '4c9bf19a2ffad82c08ef91ca48d0218f1f01697462850f2206d18b7f2cec3ac7',
    'verdicts.json': '87e8b96a54cbc5531fdaca84bc92149b22b94cb258a9c40b90ac0c742fdc1279',
    'closed_fds.json': '6da6951b2ee64f6d297b2dddfffbabad22f71259f9c60900a33819344f394122',
    'mac_fixed.json': 'c458cf62bb6ce3802b3efaba5d4a4326528ec360a073c89aab7eb947e286aba5',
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
          group_startup, group_child_env, group_judgement, group_changes, group_broken, group_retake, group_killed,
          group_unreadable_work, group_names)


def full_cases():
    """範囲 full の、旧版と Rust を直接比べる件の一覧(件, 流し方)。"""
    cases = [(c, run_budget) for c in group_budget() + group_retake_budget()] + [(c, run_signals) for c in group_signal()]
    return cases + [(c, run_quad) for g in GROUPS for c in g()] + [(c, run_special) for c in group_special()] \
        + [(c, run_child) for c in group_children()]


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
    parser = argparse.ArgumentParser(description='S3I-C・S3I-C2: config-check と compare の旧版と Rust の比較')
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
            stage('境界の印が無い', 'self', 2, run_no_mark)
        elif scope == 'mac':
            stage('J Mac(固定期待)', 'self', FIXED_COUNT, run_mac_fixed, False)
            stage('J Mac', 'self', SELF_COUNT, run_mac)
            stage('J Mac(標準の git)', 'self', None, run_system_git, SYSTEM_GIT)
            stage('J Mac(古い git のまね)', 'self', SYSTEM_COUNT_OLD, run_old_git)
            stage('境界の印が無い', 'self', 2, run_no_mark)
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
                results.setdefault(case.group, ('self' if case.group == SPECIAL else 'compare', []))[1].append(outcome)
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
                stage('境界の印が無い', 'self', 2, run_no_mark)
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
        for note in total.notes:
            print(f'S3I-C: 前提の外の記録: {note}')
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
