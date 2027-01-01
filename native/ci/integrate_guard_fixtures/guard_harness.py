"""R4M の比較の土台。R4V の `harness.py` を変えずに使い、R4V に結び付いた所だけをここで置き換える。

- 場面の流れ・木の写しと比べ・記録用の包み(`probe.c`)・起動・群の片付け・固定の期待との照らしは、R4V の物をそのまま使う。
- 置き換える物は、下の `base.<名前> = …` の一覧が全部。R4V の比較器とは別のプロセスで動くので、互いに影響しない。
- R4M だけの比べ: 機密指定の子が起動した git も比べる・`diff` の組の順は比べない・`worktree` の index は項目で比べる・
  `worktree` と、リポジトリを変える 3 コマンドのほかは index のバイト列を変えない・作業ツリーのファイルを開いた記録を比べる。
- リポジトリを変える 3 コマンド(`WRITERS`)では、origin の確かめの子が起動した git と ssh も比べる。決めた時点で止める動作は、本物の git の
  手前に置いた中継(`guard_relay.c`)が行い、止めた時点の状態を固定の期待と照らす。
"""
import dataclasses
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import struct
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'review_guard_fixtures'))

import harness as base  # noqa: E402
from harness import (Case, Mismatch, NotRun, PROBE_STUB, Slot, Tools, act, changed, clone, encode, point, remove, resolve,  # noqa: E402,F401
                     tool_path, tool_requirements, tree)

LEGACY = base.SCRIPTS / 'integrate-guard.py'
LEGACY_SHA256 = 'ce5c14a601adf87f455edee6cd9f6766715efde12aa7225ae6131cfd7247becd'
SECRET = base.ROOT / 'plugins/dev-workflow/skills/do-task/scripts/secret-profiles.py'
SECRET_SHA256 = '5f0b2dbb4ebbe48bbbab45745b666b29f3e76700c914efbbf598baf453b45794'
DIFF_SNAPSHOT = base.DIFF_SNAPSHOT
IS_LINUX, MACHINE, PY = base.IS_LINUX, base.MACHINE, base.PY
EXCLUDE = base.EXCLUDE
PROGRAM = SECRET.name
INDEX = b'repo/.git/index'
INDEXES = re.compile(rb'repo/\.git/(?:worktrees/[^/]+/)?index')
UNMEASURED = {'unmeasured': True}  # Mac の旧版の実測がまだ無い件の、期待の代わりの印。Mac で流すと、実測を出して不合格になる
# 機密指定の子が起動する git の、先頭の引数(旧 `secret-profiles.py` の 35〜36 行)。事前検査の中の git と見分ける。
SECRET_GIT = [b'--no-pager', b'--no-replace-objects', b'-c', b'core.fsmonitor=', b'-c', b'core.hooksPath=/dev/null']
ORIGIN_GIT = [*SECRET_GIT, b'-c', b'core.ignoreCase=false']  # origin の確かめの子(旧 `origin-repo.py` の 29〜32 行)
ORIGIN = 'origin-repo.py'
ORIGIN_CALLS = 5  # origin の判定が最後まで進む件の、最も少ない起動の数(remote・config・get-url 2 回・TLS の設定)
WRITERS = ('merge', 'stage-resolved', 'commit')
BOUNDARY = 99  # 移す前の Rust が、旧版の続きの代わりに返した終了値。どの件でも不合格にする
URL = 'https://github.com/o/r.git'
PERSON = {**{f'GIT_{role}_{key}': value for role in ('AUTHOR', 'COMMITTER') for key, value in (('NAME', 't'), ('EMAIL', 't@example.invalid'))},
          'GIT_AUTHOR_DATE': '1767312000 +0000', 'GIT_COMMITTER_DATE': '1767312000 +0000'}


@dataclasses.dataclass
class Stop:
    """中継が、本体の `n` 回目の `words` を含む git で行う動作。`merging`・`tip`・`status` は、その時点の固定の期待。"""
    words: str
    when: str                        # after(本物の git を流し終えてから)か before(流さずに)
    what: str                        # exit・sleep・signal・config(設定を書いてから進む)・index(index を `value` のファイルのとおりに変えてから、流していなければ本物の git へ進む)
    value: object                    # 数。config では `<名前>=<値>`。index では、作業場所の中の `git update-index --index-info` の入力
    merging: bool                    # MERGE_HEAD があるか
    tip: str = 'work'                # 今のブランチの先頭の、原本での名前。原本に無い commit なら `new`
    status: object = 0               # 本物の git の終了値。流さない件は None
    n: int = 1


@dataclasses.dataclass
class Step(base.Step):
    command: str = ''                # コマンドの名前(index の比べ方を選ぶ)
    program: str = None              # 機密指定の部品を直に起動するとき `secret-profiles.py`
    tool_stub: str = None            # ERE への変換の子の代わり
    secret_stub: str = None          # 機密指定の子の代わり
    rows: dict = None                # 結果の差を認めた件の、両版の index の固定の期待: 'old' と 'new' ごとに {変わった名前: 段の一覧}
    unopened: tuple = ()             # 両版とも、作業ツリーから開いてはいけない名前
    origin_stub: str = None          # origin の確かめの子の代わり
    urls: tuple = ((URL,), (URL,))   # origin の (fetch, push) の URL の答え
    ssh: tuple = None                # `ssh` の (終了値, 出力)。無ければ終了 255
    stops: tuple = ()                # 中継が決めた時点で行う動作(`Stop`)
    child_signal: tuple = None       # 事前検査の子だけへ送る信号: (子の中の git の引数に含まれる文字, 何回目の git の間か, 信号の番号)
    untouched: bool = False          # 両版とも、作業場所の全部のファイルを、起動の前のバイト列のまま残す
    loose_index: bool = False        # 取り込みの後の起動: index を項目で比べる(時刻の控えは版ごとに違う)
    accept: str = None               # 旧版が止まり Rust が成功してよい理由(決定の名前)


@dataclasses.dataclass
class Result(base.Result):
    opened: list = dataclasses.field(default_factory=list)
    given: bool = False              # 渡した環境に `ADDED` がある
    origins: int = 0                 # origin の確かめの子が起動した git と ssh の数


class Work(base.Work):
    """作業場所の中のパスと、`integrate-guard` の引数の組み立て。"""

    def __init__(self, slot):
        super().__init__(slot)
        self.previous = self.root / 'previous.json'
        self.baseline = self.root / 'baseline.json'
        self.result = self.root / 'merge.json'
        self.last_out = b''

    def oid(self, name):
        """原本を作ったときの commit の番号(`guard_repos.graph` が `oids.json` に書く)。"""
        return self.json(self.root / 'oids.json')[name]

    def common(self, command, exclude=(EXCLUDE,), dir=None):
        args = [command, '--dir', str(self.repo if dir is None else dir)]
        for value in exclude:
            args += ['--exclude-ere', value]
        return args

    def check(self, *extra, sha=None, d=None, b=None, **kw):
        return self.common('check', **kw) + ['--sha', sha or self.oid('merged'), '--reviewed-sha', d or self.oid('work'), '--base-sha', b or self.oid('theirs'), *extra]

    def exclude(self, *extra, d=None, b=None, path=None, sha256=None, **kw):
        path = self.previous if path is None else path
        return self.common('exclude', exclude=(), **kw) + ['--reviewed-sha', d or self.oid('work'), '--base-sha', b or self.oid('theirs'), '--previous', str(path),
                                                          '--expect-previous-sha256', sha256 or self.sha(self.previous), *extra]

    def worktree(self, *extra, branch='task/x', head=None, baseline=False, path=None, sha256=None, **kw):
        args = self.common('worktree', **kw) + ['--branch', branch, '--head', head or self.oid('merged')]
        if baseline:
            args += ['--baseline', str(self.baseline if path is None else path), '--expect-baseline-sha256', sha256 or self.sha(self.baseline)]
        return args + list(extra)

    def merge(self, *extra, branch='task/x', d=None, base='main', repo='github.com/o/r', **kw):
        return self.common('merge', **kw) + ['--branch', branch, '--reviewed-sha', self.oid('work') if d is None else d, '--base', base, '--repo', repo, *extra]

    def resolution(self, command, *extra, branch='task/x', d=None, b=None, path=None, sha256=None, **kw):
        path = self.result if path is None else path
        return self.common(command, **kw) + ['--branch', branch, '--reviewed-sha', self.oid('work') if d is None else d, '--base-sha', self.oid('theirs') if b is None else b, '--merge-result', str(path),
                                             '--expect-merge-result-sha256', self.sha(self.result) if sha256 is None else sha256, *extra]

    def stage_resolved(self, *extra, **kw):
        return self.resolution('stage-resolved', *extra, **kw)

    def commit(self, *extra, **kw):
        return self.resolution('commit', *extra, **kw)

    def prepared(self, args, expect):
        """準備のために、旧版の `WRITERS` を素のまま流す(比べない)。標準出力を返す。"""
        spec = self.slot.base / 'prepare.relay'
        spec.write_text(relay_lines(Step([])), encoding='utf-8')
        env = {**self.slot.git_env(), **PERSON, 'R4M_RELAY': str(spec)}
        env['PATH'] = f'{self.slot.tools.bin}:{env["PATH"]}'
        done = subprocess.run([PY, '-B', str(LEGACY), *args], env=env, cwd=self.root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if done.returncode != expect:
            raise AssertionError(f'準備の旧版が、期待の終了値 {expect} でない: {done.returncode} {done.stderr!r} {done.stdout!r}')
        return done.stdout

    def secrets(self, *refs, cwd=None):
        args = ['--cwd', str(self.repo if cwd is None else cwd)]
        for ref in refs:
            args += ['--ref', ref]
        return args


class Tools(base.Tools):
    """記録用の包みの先に中継を置き、`ssh` の名前でも置く。"""

    def __init__(self, folder):
        found = tool_requirements()
        real = {name: os.path.realpath(found[name]) if IS_LINUX else found[name] for name in ('git', 'grep')}
        self.bin, self.relay, self.git = Path(folder) / 'bin', Path(folder) / 'relay', real['git']
        self.bin.mkdir()
        self.compile(HERE / 'guard_relay.c', self.relay, real['git'], '')
        self.compile(base.HERE / 'probe.c', self.bin / 'git', self.relay, real['grep'])
        shutil.copy2(self.bin / 'git', self.bin / 'grep')
        shutil.copy2(self.relay, self.bin / 'ssh')

    def compile(self, source, target, git, grep, *flags):
        subprocess.run(['cc', '-O1', *flags, f'-DREAL_GIT="{git}"', f'-DREAL_GREP="{grep}"', f'-DREAL_BASH="{tool_requirements()["bash"]}"', '-o', str(target), str(source)], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


# ---------------------------------------------------------------- 起動

def relay_lines(step, work=None):
    lines = [f'url\t{side}\t{url}' for side, urls in zip(('fetch', 'push'), step.urls) for url in urls]
    if step.ssh is not None:
        lines.append(f'ssh\t{step.ssh[0]}\t{step.ssh[1].encode("utf-8", "surrogateescape").hex()}')
    if step.child_signal is not None:
        if not IS_LINUX:
            raise Mismatch('事前検査の子だけへ送る信号は、送り先を /proc で選ぶので、Linux だけで使う')
        words, n, number = step.child_signal
        lines.append(f'child\t{n}\t{words}\t{int(number)}')
    lines += [f'rule\t{stop.n}\t{stop.words}\t{stop.when}\t{stop.what}\t{work.root / stop.value if stop.what == "index" else stop.value if stop.what == "config" else int(stop.value)}' for stop in step.stops]
    return ''.join(line + '\n' for line in lines)


def environment(step, work, side):
    slot = work.slot
    env = {'PATH': str(slot.tools.bin) + ':' + tool_path(), 'HOME': str(work.home), 'LC_ALL': 'C.UTF-8', 'GIT_CONFIG_NOSYSTEM': '1', 'TMPDIR': str(slot.aux / 'tmp'),
           'R4V_PROBE_LOG': str(slot.aux / 'calls'), 'R4M_WRAP_TRACE': str(slot.aux / 'trace'), 'R4M_CONTRACT_OPENED': str(slot.aux / 'opened')}
    if step.command in WRITERS:
        (slot.aux / 'relay').write_text(relay_lines(step, work), encoding='utf-8')
        env.update(PERSON, R4M_RELAY=str(slot.aux / 'relay'))
        if step.stops or step.child_signal:
            env['R4M_RELAY_MAIN'] = '{pid}'
    points = list(resolve(step.at, work) or []) + (list(resolve(step.rust_at, work) or []) if side == 'new' else [])
    if points:
        (slot.aux / 'inject.json').write_text(json.dumps(encode(points)), encoding='utf-8')
        env['R4M_CONTRACT_INJECT'] = str(slot.aux / 'inject.json')
        env['R4M_CONTRACT_LOG'] = str(slot.aux / 'log')
    for key, value in (step.contract or {}).items():
        env['R4M_CONTRACT_' + key] = str(resolve(value, work))
    folder = slot.aux / 'stub'
    folder.mkdir()
    for name, text in (('PRECHECK', step.stub), ('ERE', step.tool_stub), ('SECRET', step.secret_stub), ('ORIGIN', step.origin_stub)):
        if text is None:
            continue
        path = folder / ('bash' if text is PROBE_STUB else name.lower())
        if text is PROBE_STUB:
            shutil.copy2(slot.tools.bin / 'git', path)
        else:
            path.write_text('#!/bin/sh\n' + text, encoding='utf-8')
            path.chmod(0o755)
        env[f'R4M_CONTRACT_{name}_STUB'] = str(path)
    if step.layout == 'no-bash' and side != 'reference':
        env['PATH'] = str(slot.tools.bin)  # git と grep だけがある
    if step.layout == 'no-yaml' and side != 'reference':
        (slot.aux / 'no-yaml').mkdir()
        (slot.aux / 'no-yaml/yaml.py').write_text("raise ImportError('No module named yaml')\n", encoding='utf-8')
        env['PYTHONPATH'] = str(slot.aux / 'no-yaml')
    for key, value in (resolve(step.env, work) or {}).items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    return env, points


def missing_script(slot):
    """旧版の置き場の写し。`slot.missing` の隣のスクリプトだけが無い。戻り値は `ship-task/scripts`。"""
    skills = LEGACY.parents[2]
    for name in ('ship-task', 'do-task', 'create-task'):
        shutil.copytree(skills / name / 'scripts', slot.aux / 'skills' / name / 'scripts', ignore=shutil.ignore_patterns(slot.missing, '__pycache__'))
    return slot.aux / 'skills/ship-task/scripts'


base_run_side = base.run_side


def run_side(side, step, work, fixture):
    if step.program is not None:
        launch = step.launch
        step = dataclasses.replace(step, launch=lambda w: {**(resolve(launch, w) or {}), 'program': step.program})
    if step.stops or step.child_signal:
        given = step.launch
        step = dataclasses.replace(step, launch=lambda w: resolve(given, w) or {})  # `{pid}` を番号に替えるのは起動の補助
    if step.layout == 'no-script' and not hasattr(work.slot, 'missing'):
        work.slot.missing = DIFF_SNAPSHOT.name
    before = base.tree(work.root) if step.untouched else None
    result = base_run_side(side, step, work, fixture)
    work.last_out = result.out
    check_stops(step, work, side)
    check_child_signal(step, work, side)
    check_rules(step, work, side)
    if step.untouched and (made := changed(before, base.tree(work.root))):
        raise Mismatch(f'{side}: 起動の前のバイト列のまま残っていない: {made}')
    calls = [item for item in result.calls if item.get('by') == ORIGIN.encode()]
    check_origin(step, result.calls, side)
    path = work.slot.aux / 'opened'
    opened = [json.loads(line) for line in path.read_bytes().splitlines()] if path.exists() else []
    return Result(**{field.name: getattr(result, field.name) for field in dataclasses.fields(base.Result)}, opened=opened,
                  origins=len(calls), given=ADDED in {os.fsencode(key) for key in resolve(step.env, work) or {}})


def check_rules(step, work, side):
    """包みの規則が、どれも狙いの回数に届いたこと(`probe.c` が、当たるたびに `rules.<行>` を 1 バイト伸ばす)。"""
    for number, line in enumerate(resolve(step.rules, work) or [], 1):
        path, wanted = work.slot.aux / f'rules.{number}', int(line.split('\t')[1])
        reached = path.stat().st_size if path.exists() else 0
        if reached < wanted:
            raise Mismatch(f'{side}: 包みの規則が、狙いの回数に届いていない: {line!r}: 実際 {reached} 回')


def check_stops(step, work, side):
    """中継の動作が、決めた回にちょうど 1 回ずつ、狙いの時点で起きたこと。"""
    path = work.slot.aux / 'relay.fired'
    actual = sorted(line.split('\t') for line in path.read_text(encoding='utf-8').split('\n')[:-1]) if path.exists() else []
    first = relay_lines(dataclasses.replace(step, stops=())).count('\n') + 1
    names = {value: name for name, value in work.json(work.root / 'oids.json').items()} if step.stops else {}
    shown = [(int(number) - first, merging == '1', names.get(tip, 'new'), None if status == '-' else int(status)) for number, merging, tip, status in actual]
    wanted = [(index, stop.merging, stop.tip, stop.status) for index, stop in enumerate(step.stops)]
    if shown != wanted:
        raise Mismatch(f'{side}: 止める動作が、狙いの時点に届いていない(番号・MERGE_HEAD・ブランチ・git の終了値): 実際 {shown}・期待 {wanted}')


def check_child_signal(step, work, side):
    """信号が、決めた git の間に 1 回だけ、本体の直接の子である事前検査へ届いたこと。本体は、起動の群の先頭なので、セッションの番号でも確かめる。"""
    path = work.slot.aux / 'relay.child'
    rows = [line.split('\t')[1:] for line in path.read_text(encoding='utf-8').split('\n')[:-1]] if path.exists() else []
    good = [main == session == parent and last == '--precheck' for main, session, parent, last in rows]
    if good != ([True] if step.child_signal else []):
        raise Mismatch(f'{side}: 信号が、事前検査の子へ 1 回だけ届いていない(本体・セッション・送り先の親・送り先の最後の引数): {rows}')


def check_origin(step, calls, side):
    """fetch まで進んだ起動で、origin の確かめが飛ばされていないこと。"""
    fetches = [item for item in calls if 'by' not in item and item['tool'] == b'git' and b'fetch' in item['arg']]
    asked = [item for item in calls if item.get('by') == ORIGIN.encode()]
    if fetches and step.origin_stub is None and step.command == 'merge' and len(asked) < ORIGIN_CALLS:
        raise Mismatch(f'{side}: fetch まで進んだのに、origin の確かめの子の起動が足りない: {len(asked)}')


def wait_for_group(pid):
    """信号で落ちた本体の群に、動いている物(残った git)が無くなるまで待つ。終わって回収されていないだけの物は数えない。"""
    try:
        os.killpg(pid, 0)
    except ProcessLookupError:
        return
    except PermissionError:  # Mac は、終わったプロセスだけの群を拒む
        pass
    limit = time.monotonic() + 30
    while time.monotonic() < limit:
        rows = [line.split() for line in subprocess.run(['ps', '-A', '-o', 'pgid=,stat='], stdout=subprocess.PIPE, env={'PATH': '/usr/bin:/bin'}).stdout.split(b'\n')]
        if not any(int(row[0]) == pid and not row[1].startswith(b'Z') for row in rows if len(row) == 2):
            return
        time.sleep(0.01)
    raise Mismatch('本体が落ちた後に残った git が、30 秒で終わらない')


ENTRY = re.compile(rb'(?:^|\n)tool \d+\n([a-z]+)\nppid \d+\n(\d+)\nsigchld ')
base_parse_calls = base.parse_calls


def parse_calls(raw, pid):
    """本体が直接起動した物に、機密指定の子と origin の確かめの子が起動した物を、起動した順に加える。"""
    wait_for_group(pid)
    order = [int(match.group(2)) for match in ENTRY.finditer(raw) if match.group(1) != b'bash']
    calls, groups = {}, {}
    for parent in dict.fromkeys(order):
        groups[parent] = base_parse_calls(raw, parent)
        calls[parent] = groups[parent][0]
    first = {parent: items[0]['arg'] for parent, items in calls.items() if parent != pid and items}
    helpers = {parent: ORIGIN if arg[3:11] == ORIGIN_GIT else PROGRAM for parent, arg in first.items() if arg[3:9] == SECRET_GIT}
    own, others, sigchld, inside = groups[pid] if pid in groups else base_parse_calls(raw, pid)
    if len(order) != sum(len(items) for items in calls.values()):
        raise Mismatch('包みの記録の数が合わない')
    queues = {parent: iter(items) for parent, items in calls.items()}
    merged = []
    for parent in order:
        item = next(queues[parent])
        if parent == pid:
            merged.append(item)
        elif parent in helpers:
            merged.append({**item, 'by': helpers[parent].encode()})
    return merged, others - sum(len(calls[parent]) for parent in helpers), sigchld, inside


# ---------------------------------------------------------------- 比べ方

def normal_old(stderr):
    # 包みは、旧版を `__main__` でない名前で動かす。例外の型の前に付くその名前を除く(素の起動では付かない)。
    text = base.strip_traceback(stderr).replace(b'integrate_guard_legacy.', b'')
    for path in (LEGACY, SECRET, DIFF_SNAPSHOT):
        text = text.replace(os.fsencode(str(path)), path.name.encode())
    return re.sub(re.escape(base.STDLIB) + rb'/([A-Za-z0-9_./]+\.py)', lambda m: m.group(1).rsplit(b'/', 1)[-1], text)


def read_index(raw):
    """index の項目(権限・番号・段・名前・印)と、拡張の名前。時刻の控えは入れない。版 2 と 3 だけを読む。"""
    signature, version, count = struct.unpack('>4sII', raw[:12])
    if signature != b'DIRC' or version not in (2, 3):
        raise Mismatch(f'index の版が違う: {signature!r} {version}')
    for size in (20, 32):
        try:
            entries, at = index_entries(raw, count, size)
            extensions = index_extensions(raw, at, size)
        except (struct.error, ValueError):
            continue
        return version, entries, extensions
    raise Mismatch('index を読めない')


def index_entries(raw, count, size):
    at, entries = 12, []
    for _ in range(count):
        mode = struct.unpack('>I', raw[at + 24:at + 28])[0]
        oid = raw[at + 40:at + 40 + size]
        flags = struct.unpack('>H', raw[at + 40 + size:at + 42 + size])[0]
        head = at + 42 + size
        more = 0
        if flags & 0x4000:
            more = struct.unpack('>H', raw[head:head + 2])[0]
            head += 2
        end = raw.index(b'\0', head)
        if mode >> 12 not in (8, 10, 14) or flags & 0xfff != min(end - head, 0xfff):
            raise ValueError
        # 0x8000 は変えないと約束した印(ls-files -v の小文字)、`more` は skip-worktree と intent-to-add。
        entries.append((mode, oid.hex(), flags >> 12 & 3, raw[head:end], bool(flags & 0x8000), more))
        at += (end - at + 8) // 8 * 8
    return entries, at


def index_extensions(raw, at, size):
    names = []
    while at < len(raw) - size:
        name, length = struct.unpack('>4sI', raw[at:at + 8])
        names.append(name)
        at += 8 + length
    if at != len(raw) - size or hashlib.new('sha1' if size == 20 else 'sha256', raw[:-size]).digest() != raw[-size:]:
        raise ValueError
    return names


def comparable(step, result):
    """順の決まらない `diff` の組を並べ直し、`worktree` の index を、項目で比べる形にした結果。"""
    items, calls = result.calls, []
    at = 0
    while at < len(items):
        if 'by' in items[at] or items[at]['tool'] != b'git' or b'diff' not in items[at]['arg'][-12:]:
            calls.append(items[at])
            at += 1
            continue
        pairs = []
        while at < len(items) and items[at]['tool'] == b'git' and b'diff' in items[at]['arg'][-12:]:
            pairs.append([item for item in items[at:at + 2] if b'diff' in item['arg'][-12:]])
            at += len(pairs[-1])
        if any(len(pair) == 2 and pair[0]['arg'][-1] != pair[1]['arg'][-1] for pair in pairs):
            raise Mismatch('diff の起動が、パスごとの 2 回 1 組になっていない')
        for pair in sorted(pairs, key=lambda pair: pair[0]['arg'][-1]):
            calls += pair
    return dataclasses.replace(result, calls=calls, tree=comparable_tree(step, result.tree))


def by_entries(step):
    return step.command == 'worktree' or step.command in WRITERS or step.loose_index


def comparable_tree(step, files):
    """index は項目で、まとめた object(pack)は番号の一覧で比べる形にした木。"""
    if by_entries(step):
        files = {name: (*value[:2], repr(read_index(value[2])).encode()) if INDEXES.fullmatch(name) and value[0] == 'file' else value for name, value in files.items()}
    if step.command in WRITERS:
        packed = {name: value for name, value in files.items() if PACKS.match(name)}
        files = {name: value for name, value in files.items() if name not in packed}
        files[PACKED] = ('objects', 0, b' '.join(sorted({oid for name, value in packed.items() if name.endswith(b'.idx') for oid in pack_oids(value[2])})))
    return files


PACKS, PACKED = re.compile(rb'repo/\.git/objects/pack/'), b'repo/.git/objects/pack/*'


def pack_oids(raw):
    """pack の索引(版 2)の、object の番号の一覧。番号の長さは、索引の大きさから決める。"""
    if raw[:8] != b'\xfftOc\0\0\0\x02':
        raise Mismatch('pack の索引の版が違う')
    count = struct.unpack('>I', raw[8 + 255 * 4:8 + 256 * 4])[0]
    for size in (20, 32):
        if len(raw) == 8 + 1024 + count * (size + 8) + 2 * size:
            return [raw[1032 + size * number:1032 + size * (number + 1)].hex().encode() for number in range(count)]
    raise Mismatch('pack の索引の大きさが違う')


ADDED = b'__CF_USER_TEXT_ENCODING'
NOTES = re.compile(rb'child-(?:precheck|secret|ere|origin)')  # 子が、受け取った環境を書いたファイル


def added_lines(result):
    """子が書いた控えの中の、`ADDED` の行。{控えの名前: 行の一覧}。"""
    return {name: [line for line in value[2].split(b'\n') if line.startswith(ADDED + b'=')] for name, value in result.tree.items() if NOTES.fullmatch(name) and value[0] == 'file'}


def without_added(old, new):
    """Mac の旧 Python が子の環境へ自分で足す `ADDED` の 1 行を、旧版の控えから外す(2026-11-12 02:41 の決定。条件は R4R と同じ)。

    外すのは、Mac で、渡した環境に無く、旧版の控えにちょうど 1 行あり、値の形が合い、Rust の同じ控えに無いときだけ。Rust の控えにも
    あるとき(控えを書く道具が足す機械がある)は、何も外さず、全バイトで比べる。控えごとに決める。
    `git` と `grep` の記録は、`base.parse_calls` が外す。
    """
    if IS_LINUX or old.given or new.given:
        return old
    shape, tree = re.compile(rb'%s=0x%X:0x[0-9A-Fa-f]+:0x[0-9A-Fa-f]+' % (ADDED, os.getuid())), dict(old.tree)
    other = added_lines(new)
    for name, lines in added_lines(old).items():
        if not other.get(name) and len(lines) == 1 and shape.fullmatch(lines[0]):
            kept = tree[name][2].split(b'\n')
            kept.remove(lines[0])
            tree[name] = (*tree[name][:2], b'\n'.join(kept))
    return dataclasses.replace(old, tree=tree)


def check_unopened(step, side, label):
    names = {item['subject'] for item in side.opened}
    for name in step.unopened:
        if name in names:
            raise Mismatch(f'{label} が、開いてはいけない名前を開いた: {name}')


def changed_rows(before, after):
    """index の、起動で変わった名前と、変わった後の段の一覧(消えた名前は空)。"""
    first, last = (read_index(files[INDEX][2])[1] for files in (before, after))
    names = {row[3] for row in set(first) ^ set(last)}
    return {os.fsdecode(name): [row[2] for row in last if row[3] == name] for name in sorted(names)}


def check_rows(step, old, new, before):
    actual = {'old': changed_rows(before, old.tree), 'new': changed_rows(before, new.tree)}
    if actual != step.rows:
        raise Mismatch(f'残った index が、固定の期待と違う: {actual}')


def shown_names(names):
    """object の名前を伏せた、変わったパスの一覧。"""
    return sorted({base.OBJECT.sub('.git/objects/<object>', name) for name in names})


def with_made(step, new, before):
    """リポジトリを変える 3 コマンドの、Rust だけの固定の期待。`made` は、object の名前を伏せた一覧で書く。"""
    made = changed(before, new.tree)
    if shown_names(made) != sorted(step.rust['made']):
        raise Mismatch(f'Rust が変えたファイルが固定の期待と違う: {shown_names(made)}')
    return dataclasses.replace(step, rust={**step.rust, 'made': made})


base_compare = base.compare


def compare_awaiting(step, old, new, before):
    """部品の修正待ちの差(今は 0 件。#593 の 12 件は直った): 旧版は成功し、Rust は固定の期待どおりに止まる。一致したら、印を外してふつうの比べへ戻させる。"""
    if (old.code, old.out, normal_old(old.err)) == (new.code, new.out, new.err):
        raise Mismatch('Rust が旧版と一致した。修正待ちの印(awaiting)を外し、ふつうの比べへ戻す')
    if old.code != 0 or not old.out or old.err:
        raise Mismatch(f'旧版が成功していない: 終了 {old.code}・{old.err!r:.300}')
    base.check_fixed(step.rust, new, before)


def compare(step, old, new, before):
    if BOUNDARY in (old.code, new.code):
        raise Mismatch(f'移植していない所の終了値 {BOUNDARY} で終わった: 旧 {old.code} / Rust {new.code}')
    for label, side in (('旧版', old), ('Rust', new)):
        check_unopened(step, side, label)
    old = without_added(old, new)
    if step.rows is not None and step.check == 'differ':
        check_rows(step, old, new, before)
    if step.check in ('differ', 'awaiting') and by_entries(step):
        # `git status` は index の時刻の控えを書き直す。固定の期待の「変わった物」には、項目が変わったときだけ数える。
        before = comparable_tree(step, before)
    old, new = comparable(step, old), comparable(step, new)
    if step.check == 'differ' and step.command in WRITERS:
        step = with_made(step, new, before)
    if step.check in ('same', 'signal', 'fatal') and step.calls and not step.raw and old.opened != new.opened:
        raise Mismatch(f'作業ツリーから開いた物が違う: 旧 {old.opened!r:.400} / Rust {new.opened!r:.400}')
    if step.check == 'awaiting':
        compare_awaiting(step, old, new, before)
    else:
        base_compare(step, old, new, before)


# `merge` は、fetch の後の道具でも止まる。取ってきた object と、取り込み先の参照だけは変わってよい。
FETCHED = re.compile(r'repo/\.git/(?:(?:objects|refs/remotes|logs/refs/remotes)(?:/|$)|logs(?:/refs)?$)')


def compare_layout(step, old, new, reference, before):
    """道具の無い配置: 旧版は、何も変えずに止まる。Rust は、ふつうの配置の旧版と、終了値・出力・git と grep の列が同じ。"""
    done = [name for name in changed(before, {**old.tree, INDEX: before[INDEX]}) if step.command != 'merge' or not FETCHED.match(name)]
    if old.code == 0 or done:
        raise Mismatch(f'道具の無い配置の旧版が、何も変えずに止まっていない: 終了 {old.code}・{old.err!r:.300}')
    if reference.code != step.reference:
        raise Mismatch(f'ふつうの配置の旧版が、期待の終わり方でない: 終了 {reference.code}')

    def without(result):
        names = (b'PATH=', b'PYTHONPATH=')
        return dataclasses.replace(result, calls=[dict(item, env=[value for value in item['env'] if not value.startswith(names)]) for item in result.calls])
    try:
        compare(dataclasses.replace(step, check='same'), without(reference), without(new), before)
    except Mismatch as error:
        raise Mismatch(f'ふつうの配置の旧版と違う: {error}') from None


OID = re.compile(r'(?<![0-9a-f])(?:[0-9a-f]{64}|[0-9a-f]{40})(?![0-9a-f])')
base_expectation = base.expectation


def expectation(step, old, before, work):
    """旧版の結果の、固定の期待。番号は、出た順の `<oid1>` の形にする。index と参照を変えないことも、ここで確かめる。"""
    if not by_entries(step) and not step.at and not step.rules and old.tree.get(INDEX) != before.get(INDEX):
        raise Mismatch(f'{step.command} の旧版が、index のバイト列を変えた')
    item = base_expectation(step, old, before, work)
    if step.command in WRITERS:
        # 途中の状態(MERGE_HEAD・ブランチ・参照の記録・残った *.lock・index の項目)の変化は、全部ここに入る。
        item['made'] = [name.encode('utf-8', 'surrogateescape').decode('utf-8', 'backslashreplace') for name in shown_names(changed(comparable_tree(step, before), comparable_tree(step, old.tree)))]
    names = {}

    def hide(text):
        text = text.replace(str(work.root), '<w>').replace(str(work.slot.aux), '<aux>')
        return OID.sub(lambda match: names.setdefault(match.group(), f'<oid{len(names) + 1}>'), text)[:1500]
    item['out'] = [hide(line) for line in old.out.decode('utf-8', 'backslashreplace').splitlines()][:12]
    del item['fields']
    # `git status` が書き直す index は、機械の時刻で変わりうるので、変わった物に数えない。
    item['made'] = [name for name in item['made'] if not INDEXES.fullmatch(os.fsencode(name)) or step.command != 'worktree']
    return item


base_check_expectation = base.check_expectation


def check_expectation(actual, wanted, index, own=False):
    if wanted == UNMEASURED:
        raise Mismatch('Mac で未測定の件。次の旧版の実測を見て、固定の期待を決める')
    base_check_expectation(actual, wanted, index, own=own)


# ---------------------------------------------------------------- 時点を決めない SIGINT

# 旧版の `open_parent` は、`os.close(fd)`(414 行)の直後・`fd = child`(415 行)の前に信号が届くと、後始末(418 行)が同じ番号を
# もう一度閉じる。その EBADF が信号を隠し、`read_entry` は「other」を返して、終了 1 の「中身が HEAD と違う」になる。
HIDDEN = '二重に閉じて、信号が隠れた'
RACES = base.RACES
HIDDEN_TEXTS = ('作業ツリーの中身が HEAD と違う\n'.encode(),)


def race_kind(side, result, normal, step):
    """時点を決めない SIGINT の結果の種類。`normal` は、同じ版の、信号を送らない結果。"""
    files = comparable_tree(step, result.tree), comparable_tree(step, normal.tree)
    if files[0] != files[1]:
        raise Mismatch('SIGINT の後に、リポジトリが変わった: ' + base.tree_difference(*files))
    if result.code == normal.code and result.out == normal.out:
        if result.err == normal.err:
            return base.FINISHED
        if side == 'old' and b'Exception ignored in' in result.err and b'KeyboardInterrupt' in result.err:
            return base.DROPPED
    if result.code == -signal.SIGINT and normal.out.startswith(result.out):
        lines = result.err.rstrip(b'\n').split(b'\n')
        spoken = lines[-1] == b'KeyboardInterrupt' and base.HEADER in lines and (side == 'old' or result.err == base.HEADER + b'\nKeyboardInterrupt\n')
        if spoken or not result.err and result.out in (b'', normal.out):
            return base.SIGNALED
    if side == 'old' and result.code == 1 and not result.out and b'KeyboardInterrupt' in result.err and os.fsencode(LEGACY.name) not in result.err:
        return base.STARTING
    if side == 'old' and result.code == 1 and step.command == 'worktree' and result.err in HIDDEN_TEXTS:
        return HIDDEN
    raise Mismatch(f'SIGINT の結果が、認めた種類のどれでもない: 終了 {result.code}・{result.out!r:.200}・{result.err!r:.600}')


def run_races(case, work, fixture):
    """起動から終わりまでを等分した時点で、`case.races` 回ずつ SIGINT を送る。"""
    slot, step = work.slot, case.steps[0]
    # 途中で切られた子が、片付けた後の記録用のファイルへ書かないように、記録は取らない。
    quiet = dataclasses.replace(step, env={'R4V_PROBE_LOG': None})
    counts = {}
    for side in ('old', 'new'):
        actual = 'old' if fixture is None else side

        def once(run):
            remove(work.root)
            clone(slot.pristine, work.root)
            return base.run_side(actual, run, work, fixture)
        begun = time.monotonic()
        normal = once(quiet)
        length = time.monotonic() - begun
        if normal.code != 0:
            raise Mismatch(f'{side}: SIGINT を送らない起動が、成功していない: 終了 {normal.code}')
        kinds = counts[side] = {}
        for number in range(case.races):
            result = once(dataclasses.replace(quiet, interrupt=length * number / case.races))
            try:
                kind = race_kind(actual, result, normal, step)
            except Mismatch as error:
                raise Mismatch(f'{side}: 時点を決めない SIGINT の {number + 1} 回目: {error}') from None
            kinds[kind] = kinds.get(kind, 0) + 1
    RACES[case.name] = counts


def temporary_base():
    import tempfile
    return tempfile.TemporaryDirectory(prefix='r4m-')


base.LEGACY, base.WRAP, base.LAUNCH = LEGACY, HERE / 'guard_wrap.py', HERE / 'guard_launch.py'
base.IGNORED_VARIABLES = (*base.IGNORED_VARIABLES, b'R4M_WRAP_', b'R4M_RELAY_MAIN=')
base.PORTABLE = ('exit', 'type', 'line')
for _function in (Work, environment, missing_script, run_side, parse_calls, normal_old, compare, compare_layout, expectation, check_expectation, run_races, temporary_base):
    setattr(base, _function.__name__, _function)
run_case = base.run_case
