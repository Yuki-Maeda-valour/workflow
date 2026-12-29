"""R4M の比較の土台。R4V の `harness.py` を変えずに使い、R4V に結び付いた所だけをここで置き換える。

- 場面の流れ・木の写しと比べ・記録用の包み(`probe.c`)・起動・群の片付け・固定の期待との照らしは、R4V の物をそのまま使う。
- 置き換える物は、下の `base.<名前> = …` の一覧が全部。R4V の比較器とは別のプロセスで動くので、互いに影響しない。
- R4M だけの比べ: 機密指定の子が起動した git も比べる・`diff` の組の順は比べない・`worktree` の index は項目で比べる・
  `worktree` のほかは index のバイト列を変えない・作業ツリーのファイルを開いた記録を比べる。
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
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'review_guard_fixtures'))

import harness as base  # noqa: E402
from harness import (Case, Mismatch, NotRun, PROBE_STUB, Slot, Tools, act, changed, clone, encode, point, remove, resolve,  # noqa: E402,F401
                     tool_path, tool_requirements, tree)

LEGACY = base.SCRIPTS / 'integrate-guard.py'
LEGACY_SHA256 = '541d66aff51c177ba1e18a0339325ec7287736bdf0b93e0cbe822dcb1103953f'
SECRET = base.ROOT / 'plugins/dev-workflow/skills/do-task/scripts/secret-profiles.py'
SECRET_SHA256 = '974fa799a14250966f64591f100c971b1cc43288b822be948b58c849944fee7a'
DIFF_SNAPSHOT = base.DIFF_SNAPSHOT
IS_LINUX, MACHINE, PY = base.IS_LINUX, base.MACHINE, base.PY
EXCLUDE = base.EXCLUDE
PROGRAM = SECRET.name
INDEX = b'repo/.git/index'
INDEXES = re.compile(rb'repo/\.git/(?:worktrees/[^/]+/)?index')
UNMEASURED = {'unmeasured': True}  # Mac の旧版の実測がまだ無い件の、期待の代わりの印。Mac で流すと、実測を出して不合格になる
# 機密指定の子が起動する git の、先頭の引数(旧 `secret-profiles.py` の 35〜36 行)。事前検査の中の git と見分ける。
SECRET_GIT = [b'--no-pager', b'--no-replace-objects', b'-c', b'core.fsmonitor=', b'-c', b'core.hooksPath=/dev/null']


@dataclasses.dataclass
class Step(base.Step):
    command: str = ''                # コマンドの名前(index の比べ方を選ぶ)
    program: str = None              # 機密指定の部品を直に起動するとき `secret-profiles.py`
    tool_stub: str = None            # ERE への変換の子の代わり
    secret_stub: str = None          # 機密指定の子の代わり
    boundary: bool = False           # 境界の印で止まる件: Rust が子を 1 つも起動しないことも確かめる
    unopened: tuple = ()             # 両版とも、作業ツリーから開いてはいけない名前
    accept: str = None               # 旧版が止まり Rust が成功してよい理由(決定の名前)


@dataclasses.dataclass
class Result(base.Result):
    opened: list = dataclasses.field(default_factory=list)
    given: bool = False              # 渡した環境に `ADDED` がある


class Work(base.Work):
    """作業場所の中のパスと、`integrate-guard` の引数の組み立て。"""

    def __init__(self, slot):
        super().__init__(slot)
        self.previous = self.root / 'previous.json'
        self.baseline = self.root / 'baseline.json'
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

    def secrets(self, *refs, cwd=None):
        args = ['--cwd', str(self.repo if cwd is None else cwd)]
        for ref in refs:
            args += ['--ref', ref]
        return args


# ---------------------------------------------------------------- 起動

def environment(step, work, side):
    slot = work.slot
    env = {'PATH': str(slot.tools.bin) + ':' + tool_path(), 'HOME': str(work.home), 'LC_ALL': 'C.UTF-8', 'GIT_CONFIG_NOSYSTEM': '1', 'TMPDIR': str(slot.aux / 'tmp'),
           'R4V_PROBE_LOG': str(slot.aux / 'calls'), 'R4M_WRAP_TRACE': str(slot.aux / 'trace'), 'R4M_CONTRACT_OPENED': str(slot.aux / 'opened')}
    points = list(resolve(step.at, work) or []) + (list(resolve(step.rust_at, work) or []) if side == 'new' else [])
    if points:
        (slot.aux / 'inject.json').write_text(json.dumps(encode(points)), encoding='utf-8')
        env['R4M_CONTRACT_INJECT'] = str(slot.aux / 'inject.json')
        env['R4M_CONTRACT_LOG'] = str(slot.aux / 'log')
    for key, value in (step.contract or {}).items():
        env['R4M_CONTRACT_' + key] = str(resolve(value, work))
    folder = slot.aux / 'stub'
    folder.mkdir()
    for name, text in (('PRECHECK', step.stub), ('ERE', step.tool_stub), ('SECRET', step.secret_stub)):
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
    if step.layout == 'no-script' and not hasattr(work.slot, 'missing'):
        work.slot.missing = DIFF_SNAPSHOT.name
    result = base_run_side(side, step, work, fixture)
    work.last_out = result.out
    path = work.slot.aux / 'opened'
    opened = [json.loads(line) for line in path.read_bytes().splitlines()] if path.exists() else []
    return Result(**{field.name: getattr(result, field.name) for field in dataclasses.fields(base.Result)}, opened=opened,
                  given=ADDED in {os.fsencode(key) for key in resolve(step.env, work) or {}})


ENTRY = re.compile(rb'(?:^|\n)tool \d+\n([a-z]+)\nppid \d+\n(\d+)\nsigchld ')
base_parse_calls = base.parse_calls


def parse_calls(raw, pid):
    """本体が直接起動した物に、機密指定の子が起動した git を、起動した順に加える。"""
    order = [int(match.group(2)) for match in ENTRY.finditer(raw) if match.group(1) != b'bash']
    calls, groups = {}, {}
    for parent in dict.fromkeys(order):
        groups[parent] = base_parse_calls(raw, parent)
        calls[parent] = groups[parent][0]
    secret = {parent for parent, items in calls.items() if parent != pid and items and items[0]['arg'][3:9] == SECRET_GIT}
    own, others, sigchld, inside = groups[pid] if pid in groups else base_parse_calls(raw, pid)
    if len(order) != sum(len(items) for items in calls.values()):
        raise Mismatch('包みの記録の数が合わない')
    queues = {parent: iter(items) for parent, items in calls.items()}
    merged = []
    for parent in order:
        item = next(queues[parent])
        if parent == pid:
            merged.append(item)
        elif parent in secret:
            merged.append({**item, 'by': b'secret-profiles.py'})
    return merged, others - sum(len(calls[parent]) for parent in secret), sigchld, inside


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
            pairs.append(items[at:at + 2])
            at += 2
        if any(len(pair) == 2 and pair[0]['arg'][-1] != pair[1]['arg'][-1] for pair in pairs):
            raise Mismatch('diff の起動が、パスごとの 2 回 1 組になっていない')
        for pair in sorted(pairs, key=lambda pair: pair[0]['arg'][-1]):
            calls += pair
    files = result.tree
    if step.command == 'worktree':
        files = {name: (*value[:2], repr(read_index(value[2])).encode()) if INDEXES.fullmatch(name) else value for name, value in files.items()}
    return dataclasses.replace(result, calls=calls, tree=files)


ADDED = b'__CF_USER_TEXT_ENCODING'
NOTES = re.compile(rb'child-(?:precheck|secret|ere)')  # 子が、受け取った環境を書いたファイル


def added_lines(result):
    """子が書いた控えの中の、`ADDED` の行。{控えの名前: 行の一覧}。"""
    return {name: [line for line in value[2].split(b'\n') if line.startswith(ADDED + b'=')] for name, value in result.tree.items() if NOTES.fullmatch(name) and value[0] == 'file'}


def without_added(old, new):
    """Mac の旧 Python が子の環境へ自分で足す `ADDED` の 1 行を、旧版の控えから外す(2026-11-12 02:41 の決定。条件は R4R と同じ)。

    外すのは、Mac で、渡した環境に無く、旧版の控えにちょうど 1 行あり、値の形が合うときだけ。Rust の控えにあれば不合格。
    `git` と `grep` の記録は、`base.parse_calls` が外す。
    """
    if IS_LINUX or old.given or new.given:
        return old
    if any(added_lines(new).values()):
        raise Mismatch(f'Rust の子の環境に、渡していない {ADDED.decode()} がある: {added_lines(new)}')
    shape, tree = re.compile(rb'%s=0x%X:0x[0-9A-Fa-f]+:0x[0-9A-Fa-f]+' % (ADDED, os.getuid())), dict(old.tree)
    for name, lines in added_lines(old).items():
        if len(lines) == 1 and shape.fullmatch(lines[0]):
            kept = tree[name][2].split(b'\n')
            kept.remove(lines[0])
            tree[name] = (*tree[name][:2], b'\n'.join(kept))
    return dataclasses.replace(old, tree=tree)


def check_unopened(step, side, label):
    names = {item['subject'] for item in side.opened}
    for name in step.unopened:
        if name in names:
            raise Mismatch(f'{label} が、開いてはいけない名前を開いた: {name}')


def check_boundary(step, new):
    if new.calls or new.precheck_calls or new.opened:
        raise Mismatch(f'境界の印の前に、子を起動したかファイルを開いた: {len(new.calls)}・{new.precheck_calls}・{new.opened}')


base_compare = base.compare


def compare_awaiting(step, old, new, before):
    """部品の修正待ちの差(#593): 旧版は成功し、Rust は固定の期待どおりに止まる。一致したら、印を外してふつうの比べへ戻させる。"""
    if (old.code, old.out, normal_old(old.err)) == (new.code, new.out, new.err):
        raise Mismatch('Rust が旧版と一致した。修正待ちの印(awaiting)を外し、ふつうの比べへ戻す')
    if old.code != 0 or not old.out or old.err:
        raise Mismatch(f'旧版が成功していない: 終了 {old.code}・{old.err!r:.300}')
    base.check_fixed(step.rust, new, before)


def compare(step, old, new, before):
    for label, side in (('旧版', old), ('Rust', new)):
        check_unopened(step, side, label)
    old = without_added(old, new)
    if step.boundary and step.check == 'differ':
        check_boundary(step, new)
    if step.check in ('differ', 'awaiting') and step.command == 'worktree':
        # `git status` は index の時刻の控えを書き直す。固定の期待の「変わった物」には、項目が変わったときだけ数える。
        before = comparable(step, dataclasses.replace(new, tree=before)).tree
    old, new = comparable(step, old), comparable(step, new)
    if step.check in ('same', 'signal', 'fatal') and step.calls and not step.raw and old.opened != new.opened:
        raise Mismatch(f'作業ツリーから開いた物が違う: 旧 {old.opened!r:.400} / Rust {new.opened!r:.400}')
    if step.check == 'awaiting':
        compare_awaiting(step, old, new, before)
    else:
        base_compare(step, old, new, before)


def compare_layout(step, old, new, reference, before):
    """道具の無い配置: 旧版は、何も変えずに止まる。Rust は、ふつうの配置の旧版と、終了値・出力・git と grep の列が同じ。"""
    if old.code == 0 or changed(before, {**old.tree, INDEX: before[INDEX]}):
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
    if step.command != 'worktree' and not step.at and not step.rules and old.tree.get(INDEX) != before.get(INDEX):
        raise Mismatch(f'{step.command} の旧版が、index のバイト列を変えた')
    item = base_expectation(step, old, before, work)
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

# 旧版の `open_parent` は、`os.close(fd)`(351 行)の直後・`fd = child`(352 行)の前に信号が届くと、後始末(355 行)が同じ番号を
# もう一度閉じる。その EBADF が信号を隠し、`read_entry` は「other」を返して、終了 1 の「中身が HEAD と違う」になる。
HIDDEN = '二重に閉じて、信号が隠れた'
RACES = base.RACES
HIDDEN_TEXTS = ('作業ツリーの中身が HEAD と違う\n'.encode(),)


def race_kind(side, result, normal, step):
    """時点を決めない SIGINT の結果の種類。`normal` は、同じ版の、信号を送らない結果。"""
    files = comparable(step, result).tree, comparable(step, normal).tree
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
base.IGNORED_VARIABLES = (*base.IGNORED_VARIABLES, b'R4M_WRAP_')
base.PORTABLE = ('exit', 'type', 'line')
for _function in (Work, environment, missing_script, run_side, parse_calls, normal_old, compare, compare_layout, expectation, check_expectation, run_races, temporary_base):
    setattr(base, _function.__name__, _function)
run_case = base.run_case
