"""R4V-2(#591)の場面: `verify`・`attest`・`finalize`・`pr-evidence` の群 B〜J。

- 場面を足す・消すときは、`EXPECTED_COUNTS`・`expected/r4v2.json`・`r4v2_lines.json`(条件の一覧)・`mutations/r4v2.json` を直す。
- 途中の段(記録・根拠・置き換えた本文・ステージ・commit)は、`Flow` が作業場所ごとに 1 回だけ作り、写して使う。
- `attest` を流す場面の `TZ` は、準備で 1 回だけ計算して `w.tz` に持つ(現地が正午ごろ)。工程ごとに計算すると、旧版と Rust の間で
  環境と日付がずれうる。
"""
import ast
import dataclasses
import datetime
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import signal
import struct
import subprocess
import sys

import receipts
from harness import EXCLUDE, LEGACY, MACHINE, Case, Mismatch, Step, act, apply, environment, point
from repos import (CHANGES, SECRET_BLOB, TASK, bring, blob, build_external, build_full, build_mini, build_separate, commit, conflict_change, external_args, extra, index_change,
                   init, json_bytes, same_bytes, secret_values, separate_args, verify_args)

EXPECTED_COUNTS = {'linux': {'B': 16, 'C': 14, 'D': 74, 'E': 218, 'F': 457, 'G': 22, 'H': 6, 'I': 78, 'J': 3}, 'mac': {'B': 12, 'C': 14, 'D': 74, 'E': 218, 'F': 457, 'G': 22, 'H': 6, 'I': 66, 'J': 3}}
# Mac の CI の 2 つのジョブの分け方(r4v1_cases.py の PARTS と同じ形)。
PARTS = {'B': 'both', 'C': 'thin', 'D': 'universal', 'E': 'thin', 'F': 'universal', 'G': 'universal', 'H': 'universal', 'I': 'universal', 'J': 'both'}
PART_OVERRIDES = {}
EXPECTED_PART_COUNTS = {'linux': {'thin': 251, 'universal': 656}, 'mac': {'thin': 247, 'universal': 640}}
FOLDER = Path(__file__).resolve().parent
CASES = []


def boundary(command, *more):
    """境界の印: 終了値 99・標準エラーの 1 行・標準出力なし・ファイルなし(`r4v3_cases.py` が使う)。"""
    text = f'ERROR [r4v-1-boundary] {command} は R4V-1 の範囲の外\n'
    return Step(lambda w: w.later(command, *[item(w) if callable(item) else item for item in more]), check='differ',
                rust={'exit': 99, 'out': b'', 'err': re.escape(text).encode(), 'made': []}, calls=False)


# ---------------------------------------------------------------- 時刻帯

def utc_minutes():
    now = datetime.datetime.now(datetime.timezone.utc)
    return now.hour * 60 + now.minute


def zone(offset):
    """UTC との差(分。東が正)の、`TZ` の書き方。POSIX の書き方は符号が逆になる。"""
    return 'LOC%s%d:%02d' % ('-' if offset >= 0 else '+', abs(offset) // 60, abs(offset) % 60)


def offset_for(target):
    """今、現地時刻が `target`(0 時からの分)になる差。"""
    return (target - utc_minutes() + 720) % 1440 - 720


def local_date(offset):
    return (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=offset)).date()


def add(name, group, *steps, setup=None, **kw):
    def prepare(w):
        w.offset = offset_for(12 * 60)
        w.tz = zone(w.offset)
        if setup is not None:
            setup(w)
    CASES.append(Case(name, group, list(steps), setup=prepare, **kw))


# ---------------------------------------------------------------- 途中の段の組み立て

def load_legacy():
    """根拠と期待する本文の準備に使う、旧版の関数(比べる回では使わない)。"""
    spec = importlib.util.spec_from_file_location('r4v2_legacy', LEGACY)
    module = importlib.util.module_from_spec(spec)
    previous, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


legacy = load_legacy()
RECORD_DATE = '2026-01-02'
NEW_NAMES = {'complete': '完了_guard.md', 'pending': '保留_guard.md'}


def manifest(w):
    return w.json(w.state / 'manifest.json')


def proof_of(saved):
    """`attest` が書く根拠と同じ形(同じ形であることは、群 C の流れが確かめる)。"""
    hold = saved['phase'] == 'hold'
    values = {'review_binding_sha256': saved['review_binding_sha256'], 'plan_sha256': '0' * 64, 'sha256': hashlib.sha256(b'').hexdigest(), 'recovery_method': 'method', 'recovery_scope': 'scope'}
    checks = None if hold else receipts.fill(receipts.load('success')['receipt'], values)
    return {'kind': 'review-evidence', 'phase': saved['phase'], 'review_binding_sha256': saved['review_binding_sha256'], 'verdict': 'UNAPPROVED' if hold else 'APPROVED', 'checks': checks,
            'checks_sha256': None if hold else hashlib.sha256(receipts.encode(checks)).hexdigest(),
            'reviews': [] if hold else [{'reviewer': 'reviewer', 'verdict': 'APPROVED', 'sha256': '2' * 64}], 'disclosures': saved['disclosures'],
            'hold_reason': 'S1 reason' if hold else None, 'hold_next': 'next step' if hold else None, 'record_date': RECORD_DATE}


def prove(edit=None, name='evidence.json'):
    """根拠を置く。`edit` は、値を変えるか、代わりの値を返す。"""
    def setup(w):
        data = proof_of(manifest(w))
        if edit is not None:
            data = edit(data) or data
        w.write(name, json_bytes(data))
    return setup


def expect(mode, edit=None):
    """期待する本文を、旧版の変換で作る。"""
    def setup(w):
        raw = legacy.final_bytes(manifest(w), w.json(w.root / 'evidence.json'), mode)
        w.write('expected.md', edit(raw) if edit else raw)
    return setup


def task_path(w):
    saved = manifest(w)
    return Path(saved['task_root']) / saved['task_path']


def move(mode, body=None):
    """状態を変えた本文を、作業ツリー(外部の本文なら、その控え)へ置く。"""
    def setup(w):
        raw = (w.root / 'expected.md').read_bytes() if body is None else body
        if manifest(w).get('task_source'):
            w.body.write_bytes(raw)
            return
        old = task_path(w)
        old.rename(old.with_name(NEW_NAMES[mode]))
        old.with_name(NEW_NAMES[mode]).write_bytes(raw)
    return setup


def both(*parts):
    def setup(w):
        for part in parts:
            if part is not None:
                part(w)
    return setup


def stage(w):
    """記録の `commit_paths` と、消えた物だけをステージする。前からある未追跡は足さない。"""
    w.git('add', '-u', '--', '.', ':(exclude).env*')
    paths = [name for name in manifest(w)['commit_paths'] if os.path.lexists(w.repo / name)]
    moved = [f'tasks/{name}' for name in NEW_NAMES.values() if (w.repo / 'tasks' / name).exists()]
    w.git('add', '--', *paths, *moved)


def record_commit(w):
    w.git('commit', '-q', '--allow-empty', '-m', 'done')


def build_flow(w):
    """ステージと commit の候補に、変更・追加・削除・リンク・権限・サブモジュールの登録が入る構成。"""
    build_mini(w)
    for name, text in {'second.txt': 'second\n', 'gone.txt': 'gone\n', '.gitignore': '*.log\n', '.env': 'TOKEN=committed\n', 'kept.log': 'tracked and ignored\n', 'tasks/保留_other.md': '# other\n'}.items():
        w.write('repo/' + name, text)
    w.write('repo/run.sh', '#!/bin/sh\n', 0o755)
    os.symlink('source.txt', w.repo / 'link')
    init(w, w.repo / 'sub')
    w.write('repo/sub/file.txt', 'sub\n')
    commit(w, w.repo / 'sub', 'sub')
    w.git('add', '-f', 'kept.log')
    w.git('-c', 'advice.addEmbeddedRepo=false', 'add', '-A')
    w.git('commit', '-q', '-m', 'more')
    w.write('repo/notes.txt', 'private notes\n')
    w.write('repo/out.log', 'ignored\n')
    w.write('repo/.env.local', 'TOKEN=untracked\n')


def edit_flow(w):
    w.write('repo/source.txt', 'changed\n')
    w.write('repo/new.txt', 'new\n')
    os.symlink('new.txt', w.repo / 'new-link')
    (w.repo / 'gone.txt').unlink()
    (w.repo / 'run.sh').chmod(0o644)


def edit_small(w):
    w.write('repo/source.txt', 'changed\n')
    w.write('repo/new.txt', 'new\n')


def index_of(change):
    return lambda w: apply(change(w))


SECRET_INDEX = {
    'add': index_change(lambda w: ['update-index', '--add', '--cacheinfo', '100644,%s,.env.new' % blob(w, SECRET_BLOB)]),
    'replace': index_change(lambda w: ['update-index', '--cacheinfo', '100644,%s,.env' % blob(w, SECRET_BLOB)]),
    'remove': index_change(['update-index', '--force-remove', '.env']),
}


def taken_name(w):
    """状態を変えた後の名前に、`start` の前から別のファイルがある。"""
    w.write('repo/tasks/完了_guard.md', '# earlier\n')


# 名前 → (`start` の前に行うこと, `start` の後から `take` の前に行うこと)。
HOOKS = {
    '': (None, None),
    'area': (lambda w: (w.repo / '.claude/reviews').mkdir(parents=True), None),
    'taken-name': (taken_name, None),
    **{f'secret-{name}-before': (index_of(change), None) for name, change in SECRET_INDEX.items()},
    **{f'secret-{name}-between': (None, index_of(change)) for name, change in SECRET_INDEX.items()},
}
BUILDS = {'mini': (build_mini, None), 'flow': (build_flow, edit_flow), 'full': (build_full, lambda w: w.write('repo/source.txt', 'changed\n')),
          'external': (build_external, edit_small), 'separate': (build_separate, edit_small)}
LEVELS = ('base', 'started', 'sealed', 'proved', 'moved', 'staged', 'committed')


@dataclasses.dataclass(frozen=True)
class Flow:
    """どの構成・phase・遷移で進めるか。"""
    kind: str = 'mini'
    phase: str = 'implementation'
    move: str = None
    hook: str = ''

    def first_args(self, w):
        if self.kind == 'external':
            return external_args(w)
        if self.kind == 'separate':
            return [value.replace('進行中_', '完了_') for value in separate_args(w)] if self.phase == 'doc' else separate_args(w)
        return ['--task-md', str(w.task.with_name(NEW_NAMES['complete']) if self.phase == 'doc' else w.task)]

    def later_args(self, w):
        if self.kind == 'external':
            return external_args(w, None, None)
        return ['--task-root', str(w.root / 'management')] if self.kind == 'separate' else []

    def build(self, w, level):
        before, between = HOOKS[self.hook]
        if level == 'base':
            BUILDS[self.kind][0](w)
            if self.phase == 'doc' and self.kind != 'external':
                task = (w.root / 'management/tasks/進行中_guard.md') if self.kind == 'separate' else w.task
                task.rename(task.with_name(NEW_NAMES['complete']))
                if self.kind != 'separate':
                    w.git('add', '-u')
                    w.git('add', 'tasks')
                    w.git('commit', '-q', '-m', 'finished')
            both(before)(w)
        elif level == 'started':
            w.legacy(*w.start(*self.first_args(w), task=False))
            both(between, BUILDS[self.kind][1])(w)
        elif level == 'sealed':
            w.legacy(*w.take(*self.first_args(w), '--phase', self.phase, task=False))
            if self.phase != 'hold':
                w.legacy(*w.seal(*self.later_args(w)))
        elif level == 'proved':
            prove()(w)
        elif level == 'moved' and self.move:
            both(expect(self.move), move(self.move))(w)
        elif level == 'staged':
            stage(w)
        elif level == 'committed':
            record_commit(w)

    def at(self, level):
        """`level` まで進めた木を置く準備。作業場所ごとに 1 回だけ作る。"""
        def setup(w):
            names = [f'r4v2-{self.kind}-{self.phase}-{self.hook}-{self.move if step >= 4 else ""}-{name}' for step, name in enumerate(LEVELS)]
            for step, name in enumerate(LEVELS):
                w.slot.templates.setdefault(names[step], (names[step - 1] if step else None, lambda w, level=name: self.build(w, level)))
            w.slot.load(names[LEVELS.index(level)])
        return setup


def evidence_args(w, name='evidence.json'):
    return ['--evidence', str(w.root / name), '--expect-evidence-sha256', w.sha(w.root / name)]


def expected_args(mode, name='expected.md'):
    return lambda w: ['--task-transition', mode, '--expected-task', str(w.root / name), '--expect-task-sha256', w.sha(w.root / name)]


def run(command, *more, flow=None, proof=True, moved=None, mode=None, sha=None, **kw):
    """4 コマンドの 1 回の起動。`more` の要素は、値か、作業場所から値(か値の列)を作る関数。"""
    def args(w):
        out = list(flow.later_args(w)) if flow else []
        out += evidence_args(w) if proof else []
        out += expected_args(moved)(w) if moved else []
        out += ['--mode', mode] if mode else []
        for item in more:
            item = item(w) if callable(item) else item
            out += list(item) if isinstance(item, (list, tuple)) else [item]
        return w.later(command, *out, sha=sha(w) if sha else None)
    if command == 'attest':
        given = kw.pop('env', None)
        kw['env'] = lambda w: {'TZ': w.tz, **((given(w) if callable(given) else given) or {})}
    return Step(args, **kw)


def verify(*more, **kw):
    return run('verify', *more, **{'proof': False, **kw})


def out_args(name):
    return lambda w: ['--out', str(w.root / name)]


def finalize(*more, transition='complete', out='expected.md', **kw):
    return run('finalize', '--transition', transition, *([out_args(out)] if out else []), *more, **kw)


def pr_evidence(*more, **kw):
    return run('pr-evidence', *more, **kw)


def answer(edit=None, name='reply.json'):
    """レビューの返答を置く。"""
    def setup(w):
        data = {'reviewer': 'reviewer', 'verdict': 'APPROVED', 'issues': [], 'review_binding_sha256': manifest(w)['review_binding_sha256']}
        if edit is not None:
            data = edit(data) or data
        w.write(name, json_bytes(data))
    return setup


def receipt(edit=None, name='success', path='checks.json'):
    """検査の受領書を置く。"""
    def setup(w):
        receipts.write(w, name, w.root / path, manifest(w)['review_binding_sha256'])
        if edit is not None:
            data = w.json(w.root / path)
            w.write(path, json_bytes(edit(data) or data))
    return setup


def checks_args(w, name='checks.json'):
    return ['--checks', str(w.root / name), '--expect-checks-sha256', w.sha(w.root / name)]


def reply_args(*names):
    return lambda w: [part for name in names for part in ('--review-result', str(w.root / name), '--expect-review-sha256', w.sha(w.root / name))]


def attest(*more, checks=True, replies=('reply.json',), out='evidence.json', **kw):
    parts = ([checks_args] if checks else []) + [reply_args(*replies)] + ([out_args(out)] if out else [])
    return run('attest', *parts, *more, **{'proof': False, **kw})


HOLD = ('--hold-reason', 'S1 reason', '--hold-next', 'next step')


def hold_attest(*more, **kw):
    return attest(*more, **{'checks': False, 'replies': (), **kw})


READY = both(receipt(), answer())
MINI = Flow()
FLOW = Flow('flow')
PRODUCTS = {'attest': b'evidence.json', 'finalize': b'expected.md'}
SUCCESS = (b'RESULT=match', b'EVIDENCE_SHA256=', b'EXPECTED_TASK_SHA256=', b'TASK_PATH=', '## 検証'.encode())


def not_success(command, late=False):
    """捕まえない例外で終わる件が、合格や成功に見えないこと。Rust は、終了値・出力・木の全部を旧版と比べるので、旧版の回で見れば足りる。

    `late` は、書き込みか出力の後に SIGINT が届く件(名前は `r4v2_lines.json` に固定)。差し込みの記録と残った物で、後に届いたことを
    確かめる。前にずれた回は、ふつうの条件で判定する。"""
    def inspect(w, result):
        made = PRODUCTS.get(command) in result.tree
        said = any(line in result.out for line in SUCCESS)
        if late and (made or said):
            if result.code != -signal.SIGINT or len(result.log) != 1:
                raise Mismatch(f'書き込みか出力の後の SIGINT で終わっていない: 終了 {result.code}・{result.log}')
            return
        if result.code == 0 or made or said:
            raise Mismatch(f'捕まえない例外の件が、成功に見える: 終了 {result.code}・ファイル {made}・{result.out!r:.200}')
    inspect.late = late
    return inspect


def leaks(w):
    """標準出力と標準エラーに出てはいけない値。根拠と本文にも無いことを、ここで確かめる。"""
    values = secret_values(w)
    for name in ('evidence.json', 'expected.md'):
        path = w.root / name
        if path.is_file() and any(value in path.read_bytes() for value in values):
            raise Mismatch(f'機密の値が {name} に入った')
    return values


# ---------------------------------------------------------------- 群 J(受領書の見本)

def check_attest(name):
    def inspect(w, result):
        wanted = receipts.load(name)['attest']
        if result.code != wanted['exit']:
            raise Mismatch(f'見本 {name} の attest の終了値が {result.code}')
        if 'err' in wanted and wanted['err'].encode() not in result.err:
            raise Mismatch(f'見本 {name} の attest の文が違う: {result.err!r}')
        if 'verdict' in wanted:
            proof = json.loads((w.root / 'evidence.json').read_bytes())
            if proof['verdict'] != wanted['verdict'] or not result.out.startswith(b'EVIDENCE_SHA256='):
                raise Mismatch(f'見本 {name} の attest の承認区分が違う')
    return inspect


def receipt_case(name):
    sample = receipts.load(name)
    hold = sample['phase'] == 'hold'

    def setup(w):
        binding = w.json(w.state / 'manifest.json')['review_binding_sha256']
        receipts.write(w, name, w.root / 'checks.json', binding)
        w.write('reply.json', json.dumps({'reviewer': 'reviewer', 'verdict': 'APPROVED', 'issues': [], 'review_binding_sha256': binding}))

    def args(w):
        digest = hashlib.sha256((w.root / 'checks.json').read_bytes()).hexdigest()
        more = ['--checks', str(w.root / 'checks.json'), '--expect-checks-sha256', digest, '--out', str(w.root / 'evidence.json')]
        if hold:
            more += ['--hold-reason', 'S1 reason', '--hold-next', 'next step']
        else:
            more += ['--review-result', str(w.root / 'reply.json'), '--expect-review-sha256', w.sha(w.root / 'reply.json')]
        return w.later('attest', *more)
    add(f'J-attest-{name}', 'J', Step(args, env=lambda w: {'TZ': w.tz}, inspect=check_attest(name)), template='mini-hold' if hold else 'mini-sealed', setup=setup)


# ---------------------------------------------------------------- `check_current` の、記録の改竄

# `check_current` の比べで、`observation` の 1 欄だけが違う記録(自己の値は計算し直す)。
OTHER = [{'path': 'z', 'kind': 'file', 'mode': '0o644', 'sha256': '0' * 64, 'oid': '1' * 40}]
CHECK_FIELDS = {
    'task_root': lambda w: str(w.repo) + '/.', 'task_path': lambda w: 'tasks/./進行中_guard.md', 'task_sha256': lambda w: '0' * 64, 'head': lambda w: '0' * 40, 'head_tree': lambda w: OTHER,
    'excluded_head_tree': lambda w: OTHER, 'index_tree': lambda w: '0' * 64, 'index': lambda w: [], 'excluded_index': lambda w: OTHER, 'worktree': lambda w: OTHER,
    'excluded_worktree': lambda w: OTHER, 'ignored': lambda w: ['a'], 'controls': lambda w: OTHER, 'external_ignore': lambda w: [], 'task_files': lambda w: [],
}


# `check_current` へ渡す、型の違う記録(自己の値と、渡す sha256 は計算し直す)。`commit_paths` と `ignored` は、旧版が `set` と
# `in <set>` で使うので、要素の型でも止まり方が変わる。
CHECK_TYPES = ('commit_paths', 'review_inputs', 'sealed', 'ignored', 'review_binding_sha256', 'task_path', 'task_root')
WHOLE = {'null': None, 'number': 5, 'zero': 0, 'float': 1.5, 'true': True, 'false': False, 'string': 'abc', 'empty-string': '', 'list': [1], 'empty-list': [], 'object': {'a': 1}, 'empty-object': {}}
ITEMS = {'list': ['a'], 'empty-list': [], 'object': {'a': 1}, 'empty-object': {}, 'number': 5, 'float': 1.5, 'true': True, 'false': False, 'null': None, 'string': 'abc'}
NAN = float('nan')
# (commit_paths へ足す要素, ignored へ足す要素)。集合の中の値の等しさ(1・True・1.0 は同じ)と、両方が使えない型のときの止まる順。
SETS = {
    'one-true': ([1], [True]), 'true-float': ([True], [1.0]), 'float-one': ([1.0], [1]), 'zero-false': ([0], [False]), 'null-null': ([None], [None]), 'string-number': (['1'], [1]),
    'big-number': ([2 ** 70], [2.0 ** 70]), 'big-number-near': ([2 ** 70 + 1], [2.0 ** 70]), 'negative-zero': ([0], [-0.0]), 'nan': ([NAN], [NAN]), 'null-false': ([None], [False]),
    'list-object': ([[]], [{}]), 'object-list': ([{}], [[]]), 'list-after-object': ([{}, []], []), 'ignored-list-after-object': ([], [{}, []]), 'same-string': (['x.ign'], ['x.ign']),
    'other-string': (['x.ign'], ['y.ign']), 'task-path': ([], ['tasks/進行中_guard.md']),
}


def broken_records(checked):
    """群 F: 型の違う記録の件。どれも、文まで全部比べる。"""
    from r4v1_cases import forge_manifest
    out = []

    def f(name, edit, *more, change=None):
        def setup(w):
            forge_manifest(edit)(w)
            if change is not None:
                change(w)
        out.append(dataclasses.replace(checked('F-check-' + name, 'mini', *more, setup=setup), group='F'))

    def add(key, *items):
        return lambda data: data[key].extend(items)
    reviewed = ('--review-input', lambda w: str(w.review))
    for key in CHECK_TYPES:
        for kind, value in WHOLE.items():
            f(f'type-{key}-{kind}', put(key, value))
        f(f'type-{key}-missing', lambda data, k=key: data.pop(k) and None)
    for key in ('commit_paths', 'review_inputs', 'ignored'):
        for kind, value in ITEMS.items():
            f(f'item-{key}-{kind}', add(key, value))
            f(f'item-{key}-only-{kind}', put(key, [value]))
    for kind, value in ITEMS.items():
        f(f'item-review_inputs-path-{kind}', put('review_inputs', [{'path': value}]))
        # レビュー入力を引数で渡すと、記録の一覧は読まずに比べるだけになる。
        f(f'item-review_inputs-given-{kind}', add('review_inputs', value), *reviewed)
    for kind, value in WHOLE.items():
        f(f'type-review_inputs-given-{kind}', put('review_inputs', value), *reviewed)
        # 一致しないときは、結び付ける値を読まない。
        f(f'type-review_binding_sha256-mismatch-{kind}', put('review_binding_sha256', value), change=lambda w: w.write('repo/more.txt', 'more\n') and None)
    for name, (paths, ignored) in SETS.items():
        f(f'set-{name}', lambda data, a=paths, b=ignored: (data['commit_paths'].extend(a), data['ignored'].extend(b))[1])
    return out


# ---------------------------------------------------------------- 群 B(事前検査と SIGCHLD)

COMMANDS = {
    'verify': (lambda **kw: verify(**kw), None),
    'attest': (lambda **kw: attest(**kw), READY),
    'finalize': (lambda **kw: finalize(**kw), prove()),
    'pr-evidence': (lambda **kw: pr_evidence(**kw), both(prove(), record_commit)),
}


def group_b():
    b = lambda name, *steps, **kw: add('B-' + name, 'B', *steps, **{'template': 'mini-sealed', **kw})
    ignoring = {'launch': {'sigchld': 'ignore'}, 'sigchld': {'old': {'git': 'ignore', 'grep': 'ignore'}, 'new': {'git': 'default', 'grep': 'default'}}}
    for command, (step, ready) in COMMANDS.items():
        # 事前検査の拒否は、本体が何かを読むより先に止める(git と grep を 1 回も起動しない)。
        b(f'precheck-first-{command}', step(stub='echo no >&2\nexit 5\n'), setup=ready)
        b(f'precheck-refused-{command}', step(), setup=both(ready, lambda w: w.git('update-index', '--skip-worktree', 'source.txt') and None))
        # SIGCHLD を無視した起動: 子が全部成功すれば一致する。
        b(f'sigchld-{command}', step(**ignoring), setup=ready)
        # 子の失敗を、旧版は見落として成功まで進み、Rust は何も作らずに止まる(2026-12-27 に認めた差)。
        rule, name = ('rev-list --parents', 'rev-list --parents') if command == 'pr-evidence' else ('rev-parse HEAD', 'rev-parse HEAD')
        b(f'sigchld-git-fails-{command}', step(**ignoring, check='differ', rules=['\t'.join(('git', '1', rule, 'exec-exit', '3'))],
                                             rust={'exit': 2, 'out': b'', 'err': f'ERROR: git {name} が失敗\n'.encode(), 'made': []}), setup=ready,
          linux_only='Mac の旧版は、SIGCHLD を無視していても子の失敗を見落とさないので、この差が無い')


# ---------------------------------------------------------------- 群 C(正常な流れ)と群 H(相互の読み)

# 準備の `git add` が、版ごとの回で書き直す索引(中に時刻が入る)。中身は、比べる `git ls-files` の出力で見る。
INDEX = (b'repo/.git/index', b'repo/sub/.git/index')
SAME_KEYS = ('kind', 'phase', 'review_binding_sha256', 'verdict', 'disclosures', 'hold_reason', 'hold_next')


def flow_steps(flow, order=None):
    """`attest` → `finalize` → 本文の置き換え → `verify`(3 段階)→ `pr-evidence`。`order` は、Rust の回で各工程を行う版。"""
    hold, moved = flow.phase == 'hold', flow.move

    def same_shape(w, result):
        proof, wanted = w.json(w.root / 'evidence.json'), proof_of(manifest(w))
        if set(proof) != set(wanted) or any(proof[key] != wanted[key] for key in SAME_KEYS) or proof['record_date'] != local_date(w.offset).isoformat():
            raise Mismatch('準備に使う根拠の形が、旧版の `attest` の根拠と違う')

    def done(line):
        def inspect(w, result):
            if result.code != 0 or line not in result.out:
                raise Mismatch(f'流れの途中で止まった: 終了 {result.code}・{result.out!r:.300}・{result.err!r:.300}')
        return inspect
    after = {'proof': True, 'moved': moved, 'flow': flow}
    match = {'inspect': done(b'RESULT=match')}
    steps = [verify(flow=flow, **match), (hold_attest(*HOLD, flow=flow, inspect=same_shape) if hold else attest(flow=flow, inspect=same_shape))]
    if moved:
        steps += [finalize(flow=flow, transition=moved, inspect=done(b'TASK_PATH=')), verify(before=move(moved), **after, **match)]
    steps += [verify(mode='stage', before=stage, unstable=INDEX, **after, **match), verify(mode='commit', before=record_commit, unstable=INDEX, **after, **match),
              pr_evidence(unstable=INDEX, inspect=done('## 検証'.encode()), **{key: value for key, value in after.items() if key != 'proof'})]
    for index, step in enumerate(steps):
        given = step.env
        step.env = lambda w, given=given: {'TZ': w.tz}
        if order is not None:
            step.new_by = order[index % len(order)]
    return steps


def group_c():
    flows = {
        'implementation': Flow('flow', move='complete'), 'implementation-plain': FLOW, 'doc': Flow('flow', 'doc'), 'hold': Flow('flow', 'hold', 'pending'), 'hold-plain': Flow('flow', 'hold'),
        'external': Flow('external', move='complete'), 'external-plain': Flow('external'), 'external-doc': Flow('external', 'doc'), 'external-hold': Flow('external', 'hold', 'pending'),
        'separate': Flow('separate', move='complete'), 'separate-plain': Flow('separate'), 'separate-doc': Flow('separate', 'doc'), 'separate-hold': Flow('separate', 'hold', 'pending'),
        'full': Flow('full', move='complete'),
    }
    for name, flow in flows.items():
        add(f'C-flow-{name}', 'C', *flow_steps(flow), setup=both(flow.at('sealed'), READY if flow.phase != 'hold' else None), hidden=leaks)


def group_h():
    for name, flow in {'implementation': Flow('flow', move='complete'), 'hold': Flow('flow', 'hold', 'pending'), 'external': Flow('external', move='complete')}.items():
        for way, order in (('old-new', ('old', 'new')), ('new-old', ('new', 'old'))):
            add(f'H-cross-{name}-{way}', 'H', *flow_steps(flow, order), setup=both(flow.at('sealed'), READY if flow.phase != 'hold' else None), hidden=leaks)


# ---------------------------------------------------------------- 群 D(止まる条件)

AREA = Flow(hook='area')
SECRET_PLACES = {'inside': 'repo/.claude/reviews/.env.file.json', 'outside': '.env.file.json'}
OPEN_PLACE = 'repo/.claude/reviews/file.json'


def put(key, value):
    return lambda data: data.__setitem__(key, value)


def drop(key):
    return lambda data: data.pop(key) and None


def result_edit(edit, at=0):
    return lambda data: edit(data['results'][at])


def forge(edit):
    """記録を書き換え、自己の値を計算し直す。"""
    from r4v1_cases import forge_manifest
    return forge_manifest(edit)


TASK_TEXT = '# task\n\n> **ステータス**: 🚧 進行中\n\n- [ ] work\n\n## 概要\n\nbody\n\n## 追加修正記録\n'


def retask(text):
    """レビューした本文を `text` に替えた記録と作業ツリーにする(記録・本文・ダイジェストを全部そろえる)。"""
    raw = text if isinstance(text, bytes) else text.encode()

    def setup(w):
        import base64
        w.task.write_bytes(raw)
        values = {'sha256': hashlib.sha256(raw).hexdigest(), 'oid': hashlib.sha1(b'blob %d\0' % len(raw) + raw).hexdigest()}

        def edit(data):
            data.update(task_sha256=values['sha256'], task_original=base64.b64encode(raw).decode(), task_body_digest=legacy.body_digest(raw))
            for item in data['worktree'] + data['task_files']:
                if item['path'] == data['task_path']:
                    item.update(values)
        forge(edit)(w)
    return setup


def group_d():
    d = lambda name, *steps, **kw: add('D-' + name, 'D', *steps, **{'template': 'mini-sealed', **kw})
    proved = prove()
    d('from-done', finalize(), setup=both(Flow(phase='doc').at('sealed'), proved))
    d('evidence-missing', verify('--expect-evidence-sha256', '0' * 64, mode='stage'))
    d('evidence-empty', verify('--evidence', '', '--expect-evidence-sha256', '0' * 64, mode='stage'))
    d('evidence-sha-missing', verify('--evidence', lambda w: str(w.root / 'evidence.json'), mode='stage'), setup=proved)
    d('evidence-missing-commit', verify(mode='commit'), setup=both(proved, record_commit))
    d('evidence-binding', verify(proof=True, mode='stage'), setup=prove(put('review_binding_sha256', '0' * 64)))
    d('evidence-phase', verify(proof=True, mode='stage'), setup=prove(put('phase', 'doc')))
    d('evidence-verdict', verify(proof=True, mode='stage'), setup=prove(put('verdict', 'UNAPPROVED')))
    d('evidence-verdict-hold', verify(proof=True, mode='stage'), setup=prove(put('verdict', 'APPROVED')), template='mini-hold')
    d('complete-of-hold', finalize(), setup=proved, template='mini-hold')
    d('pending-of-approved', finalize(transition='pending'), setup=proved)
    d('status-twice', finalize(), setup=both(retask(TASK_TEXT.replace('- [ ] work\n', '> **ステータス**: もう 1 行\n')), proved))
    d('records-none', finalize(), setup=both(retask(TASK_TEXT.replace('追加修正記録\n', '追加修正記録 \n')), proved))
    d('records-twice', finalize(), setup=both(retask(TASK_TEXT.replace('body\n', 'body\v## 追加修正記録\n')), proved))
    d('digest-changes', finalize(), setup=both(retask(TASK_TEXT.replace('- [ ] work', '```\n> **ステータス**: 見本\n```').replace('> **ステータス**: 🚧 進行中\n\n', '')), proved))
    d('expected-without-transition', verify('--expected-task', lambda w: str(w.root / 'expected.md')), setup=both(proved, expect('complete')))
    d('expected-sha-without-transition', verify('--expect-task-sha256', '0' * 64))
    moved = both(proved, expect('complete'), move('complete'))
    transition = ('--task-transition', 'complete')
    d('expected-missing', verify(*transition, '--expect-task-sha256', lambda w: w.sha(w.root / 'expected.md'), proof=True), setup=moved)
    d('expected-sha-missing', verify(*transition, '--expected-task', lambda w: str(w.root / 'expected.md'), proof=True), setup=moved)
    d('expected-other-sha', verify(*transition, '--expected-task', lambda w: str(w.root / 'expected.md'), '--expect-task-sha256', '0' * 64, proof=True), setup=moved)
    d('expected-other-bytes', verify(proof=True, moved='complete'), setup=both(proved, expect('complete', lambda raw: raw + b'\n'), move('complete')))
    d('not-sealed', verify(), template='mini-taken')
    edited = lambda w: w.write('repo/source.txt', 'later\n') and None
    d('attest-changed', attest(), setup=both(READY, edited))
    d('attest-fewer-sha', attest('--review-result', lambda w: str(w.root / 'reply.json')), setup=READY)
    d('attest-more-sha', attest('--expect-review-sha256', '0' * 64), setup=READY)
    for name, edit in {'binding': put('review_binding_sha256', '0' * 64), 'verdict': put('verdict', 'CHANGES_REQUESTED'), 'issues': put('issues', ['a'])}.items():
        d(f'reply-{name}', attest(), setup=both(receipt(), answer(edit)))
    for name, edit in {
            'kind': put('kind', 'other'), 'binding': put('review_binding_sha256', '0' * 64), 'dirty': put('clean_checkout', False), 'dirty-number': put('clean_checkout', 1), 'empty': put('results', []),
            'results-object': put('results', {'a': 1}), 'item-list': lambda data: data['results'].append([]), 'name': result_edit(put('name', 1)), 'argv': result_edit(put('argv', 'sh')),
            'exit-string': result_edit(put('exit_code', '0')), 'exit-true': result_edit(put('exit_code', True)), 'exit-false': result_edit(put('exit_code', False)), 'exit-null': result_edit(put('exit_code', None)),
    }.items():
        d(f'checks-{name}', attest(), setup=both(receipt(edit), answer()))
    d('reviewer-other', attest(), setup=both(receipt(), answer(put('reviewer', 'someone'))))
    d('reviewer-none', attest(replies=()), setup=both(receipt(), forge(put('reviewers', []))))
    d('checks-missing', attest(checks=False), setup=READY)
    d('checks-failed', attest(), setup=both(receipt(result_edit(put('exit_code', 3))), answer()))
    d('checks-timeout', attest(), setup=both(receipt(result_edit(lambda item: item.update(exit_code=None, error='timeout'))), answer()))
    hold = {'template': 'mini-hold'}
    d('hold-with-reply', hold_attest(*HOLD, replies=('reply.json',)), setup=answer(), **hold)
    d('hold-no-reason', hold_attest(*HOLD[2:]), **hold)
    for name, value in {'letter': 'X1 reason', 'no-number': 'S reason', 'no-text': 'S1 ', 'separator': 'S1-reason', 'newline': 'S1 a\nb', 'last-newline': 'S1 a\n', 'wide-digit': 'S\uff11 a'}.items():
        d(f'hold-reason-{name}', hold_attest('--hold-reason', value, *HOLD[2:]), **hold)
    d('hold-no-next', hold_attest(*HOLD[:2]), **hold)
    d('hold-next-newline', hold_attest(*HOLD[:2], '--hold-next', 'a\nb'), **hold)
    d('hold-next-return', hold_attest(*HOLD[:2], '--hold-next', 'a\rb'), **hold)
    d('finalize-changed', finalize(), setup=both(proved, edited))
    d('pr-changed', pr_evidence(), setup=both(proved, record_commit, edited))
    d('pr-other-mode', pr_evidence(mode='pre-stage'), setup=proved)
    d('pr-other-mode-changed', pr_evidence(mode='pre-stage'), setup=both(proved, edited))
    # 機密のパス。`.claude/reviews` の中は変化に数えないので、守りを外すと最後まで進む。
    for name, path in {**SECRET_PLACES, 'open': OPEN_PLACE}.items():
        sealed = AREA.at('sealed')
        d = lambda name, *steps, path=path, **kw: add('D-' + name, 'D', *steps, template='mini-sealed', hidden=lambda w: [(w.root / path).read_bytes()[:40]], **kw)
        d(f'path-evidence-{name}', verify(lambda w, p=path: evidence_args(w, p), mode='stage'), setup=both(sealed, prove(name=path)))
        d(f'path-expected-{name}', verify(lambda w, p=path: expected_args('complete', p)(w), proof=True),
          setup=both(sealed, proved, expect('complete'), move('complete'), lambda w, p=path: w.write(p, (w.root / 'expected.md').read_bytes()) and None))
        d(f'path-reply-{name}', attest(replies=(path,)), setup=both(sealed, receipt(), answer(name=path)))
        d(f'path-checks-{name}', attest(lambda w, p=path: checks_args(w, p), checks=False), setup=both(sealed, receipt(path=path), answer()))


# ---------------------------------------------------------------- 群 E(変化の検出)

def set_head(w, oid):
    return [act('write', w.repo / '.git/refs/heads/main', data=oid + '\n')]


def tree_of(w, *commands):
    """index の写しに `commands` を当てた tree(index は変えない)。"""
    staged = w.stage / 'tree-index'
    shutil.copyfile(w.repo / '.git/index', staged)
    env = {'GIT_INDEX_FILE': str(staged)}
    for command in commands:
        w.git(*command, env=env)
    made = w.git('write-tree', env=env).decode().strip()
    staged.unlink()
    return made


def commit_tree(w, tree, *parents, message='done'):
    return w.git('commit-tree', tree, *[part for parent in parents for part in ('-p', parent)], '-m', message).decode().strip()


def head(w, name='HEAD'):
    return w.git('rev-parse', name).decode().strip()


def replace_commit(*parents, commands=(), message='done'):
    """ステージ済みの index の tree から、親か tree の違う commit を作って HEAD にする。"""
    def setup(w):
        apply(set_head(w, commit_tree(w, tree_of(w, *[command(w) if callable(command) else command for command in commands]), *[head(w, name) for name in parents], message=message)))
    return setup


def touch(rel, data):
    return lambda w: w.write(rel, data) and None


def git_steps(*commands):
    def setup(w):
        for command in commands:
            w.git(*(command(w) if callable(command) else command))
    return setup


def swapped(edit):
    """`edit` は「期待する本文のパスと中身 → 動作の一覧」。置き換えた後の本文に当てる。"""
    return lambda w: edit(w, w.repo / 'tasks' / NEW_NAMES['complete'], (w.root / 'expected.md').read_bytes())


def one_stage(w):
    """中身と権限は候補と同じで、衝突の段だけが付いた 1 行。"""
    line = w.git('ls-files', '--stage', '--', 'source.txt').decode()
    w.git('update-index', '--index-info', input=('0 %s\tsource.txt\n' % ('0' * 40) + line.replace(' 0\t', ' 2\t')).encode())


def group_e():
    e = lambda name, *steps, **kw: add('E-' + name, 'E', *steps, **kw)

    def checked(name, family, *more, **kw):
        return Case(name, 'E', [Step(lambda w: verify_args(family, w, *[item(w) if callable(item) else item for item in more]), env=lambda w: extra(family, w)[2])],
                    template=kw.pop('template', family + '-sealed'), **kw)
    from r4v1_cases import changing_setup
    for family in ('mini', 'full', 'configured', 'xdg', 'external', 'separate'):
        CASES.append(checked(f'E-after-seal-unchanged-{family}', family))
    for name, (family, change) in CHANGES.items():
        CASES.append(checked(f'E-after-seal-{name}', family, setup=changing_setup(change, False), hidden=secret_values if family == 'full' else None))
    CASES.extend([
        checked('E-after-seal-staged', 'mini', setup=lambda w: (w.write('repo/source.txt', 'base\n'), w.git('add', '-A'))[1] and None),
        checked('E-check-not-sealed', 'mini', template='mini-taken'),
        checked('E-check-expected-only', 'mini', '--expected-task', 'x'),
        checked('E-check-expected-sha-only', 'mini', '--expect-task-sha256', 'x'),
        checked('E-check-expected-empty', 'mini', '--expected-task', '', '--expect-task-sha256', ''),
        checked('E-check-review-given', 'mini', '--review-input', lambda w: str(w.review)),
        checked('E-check-review-other', 'mini', '--review-input', lambda w: str(w.write('other.md', 'review input\n'))),
        checked('E-check-review-missing', 'mini', '--review-input', lambda w: str(w.root / 'none.md')),
        checked('E-check-hold', 'mini', template='mini-hold'),
    ])

    # ステージの後と commit の後。どちらの段階でも、作業ツリーと機密の index の変化は 1023 行が見つける。
    def later(mode, name, change=None, flow=FLOW, level=None, at=None):
        level = level or {'pre-stage': 'moved', 'stage': 'staged', 'commit': 'committed'}[mode]
        e(name, verify(proof=True, moved=flow.move, mode=mode, flow=flow, at=at), setup=both(flow.at(level), change), hidden=leaks)
    moved = Flow('flow', move='complete')
    shared = {
        'worktree-content': touch('repo/source.txt', 'later\n'), 'worktree-same-size': index_of(same_bytes('source.txt', b'CHANGED\n')), 'worktree-chmod': lambda w: (w.repo / 'new.txt').chmod(0o755),
        'worktree-delete': lambda w: (w.repo / 'new.txt').unlink(), 'worktree-add': touch('repo/later.txt', 'later\n'), 'ignored-add': touch('repo/later.log', 'later\n'),
        'worktree-secret': lambda w: (w.repo / '.env').chmod(0o600),
        'review-input': touch('review.md', 'later\n'), 'index-extra': git_steps(['add', 'notes.txt']), 'other-task': touch('repo/tasks/保留_other.md', '# later\n'),
        **{f'index-secret-{name}': index_of(change) for name, change in SECRET_INDEX.items()},
        'index-secret-mode': git_steps(['update-index', '--chmod=+x', '.env']),
    }
    for mode in ('stage', 'commit'):
        for name, change in shared.items():
            if mode == 'stage' or name in ('worktree-content', 'worktree-add', 'worktree-delete', 'review-input', 'index-extra', 'index-secret-replace'):
                later(mode, f'{mode}-{name}', change)
        later(mode, f'{mode}-match-hold', flow=Flow('flow', 'hold', 'pending'))
        for kind in ('external', 'separate'):
            later(mode, f'{mode}-match-{kind}', flow=Flow(kind, move='complete'))
    only_index = {
        'index-intent': git_steps(['add', '-N', 'notes.txt']),
        'index-partial-new': git_steps(['update-index', '--force-remove', 'new.txt']), 'index-partial-old': git_steps(['reset', '-q', 'HEAD', '--', 'source.txt']),
        'index-nothing': git_steps(['reset', '-q', 'HEAD']), 'index-content': index_of(index_change(lambda w: ['update-index', '--cacheinfo', '100644,%s,source.txt' % blob(w, b'index only\n')])),
        'index-mode': git_steps(['update-index', '--chmod=+x', 'source.txt']), 'index-conflict': index_of(conflict_change),
        'index-gitlink': index_of(index_change(lambda w: ['update-index', '--cacheinfo', '160000,%s,sub' % ('1' * 40)])),
        'index-one-stage': one_stage,
        'index-link-as-file': index_of(index_change(lambda w: ['update-index', '--cacheinfo', '100644,%s,link' % blob(w, b'source.txt')])),
        'index-deleted-remains': index_of(index_change(lambda w: ['update-index', '--add', '--cacheinfo', '100644,%s,gone.txt' % blob(w, b'gone\n')])),
        # HEAD だけの移動。`head-same-tree` は、同じ tree の空の commit。
        'head-same-tree': lambda w: apply(set_head(w, commit_tree(w, head(w, 'HEAD^{tree}'), head(w)))), 'head-back': lambda w: apply(set_head(w, head(w, 'HEAD^'))),
        'head-secret': lambda w: apply(set_head(w, commit_tree(w, tree_of(w, ['reset', '-q', 'HEAD'], ['update-index', '--add', '--cacheinfo', '100644,%s,.env.new' % blob(w, SECRET_BLOB)]), head(w)))),
    }
    for name, change in only_index.items():
        later('stage', f'stage-{name}', change)
    later('stage', 'stage-match')
    later('stage', 'stage-match-moved', flow=moved)
    later('stage', 'stage-after-commit', level='committed')
    later('pre-stage', 'pre-stage-after-stage', level='staged')
    later('pre-stage', 'pre-stage-after-commit', level='committed')

    def other_tree(w):
        apply([act('write', w.stage / 'actions.json', data=json.dumps(set_head(w, commit_tree(w, tree_of(w), head(w)))))])
    # HEAD の名前を読んだ後、tree を読む前に HEAD が動く。
    later('stage', 'stage-head-moves-between', other_tree, at=lambda w: [point('tree', 'before', 1, *w.json(w.stage / 'actions.json'))])
    # 機密のパスだけを、記録より前にステージしてあった物。作業ツリーの集合とは一致するので、`stage` では 1030 行だけが見つける。
    for change in SECRET_INDEX:
        for when in ('before', 'between'):
            flow = Flow('flow', hook=f'secret-{change}-{when}')
            for mode in ('stage', 'commit'):
                later(mode, f'{mode}-secret-{change}-{when}-start', flow=flow)
    # commit の後。
    first = lambda w: ['update-index', '--force-remove', 'new.txt']
    commits = {
        'extra-commit': lambda w: apply(set_head(w, commit_tree(w, tree_of(w), commit_tree(w, tree_of(w, first(w)), head(w, 'HEAD^'), message='first')))),
        'empty-commit-after': git_steps(['commit', '-q', '--allow-empty', '-m', 'again']),
        'two-parents': replace_commit('HEAD^', 'HEAD'), 'two-parents-swapped': replace_commit('HEAD', 'HEAD^'), 'other-parent': replace_commit('HEAD^^'), 'no-parent': replace_commit(),
        'message-amended': git_steps(['commit', '-q', '--amend', '-m', 'reworded']),
        'detached': lambda w: w.write('repo/.git/HEAD', head(w) + '\n') and None,
        'tree-partial': replace_commit('HEAD^', commands=[first]), 'tree-extra': replace_commit('HEAD^', commands=[['update-index', '--add', 'notes.txt']]),
        'tree-mode': replace_commit('HEAD^', commands=[['update-index', '--chmod=+x', 'source.txt']]),
        'tree-content': replace_commit('HEAD^', commands=[lambda w: ['update-index', '--cacheinfo', '100644,%s,source.txt' % blob(w, b'committed only\n')]]),
        'tree-secret': replace_commit('HEAD^', commands=[lambda w: ['update-index', '--add', '--cacheinfo', '100644,%s,.env.new' % blob(w, SECRET_BLOB)]]),
        'secret-committed': both(index_of(SECRET_INDEX['add']), git_steps(['commit', '-q', '--amend', '--no-edit'])),
    }
    for name, change in commits.items():
        later('commit', f'commit-{name}', change)
    later('commit', 'commit-match')
    later('commit', 'commit-match-moved', flow=moved)
    later('commit', 'commit-not-yet', level='staged')

    def sibling(w):
        apply([act('write', w.stage / 'actions.json', data=json.dumps(set_head(w, commit_tree(w, head(w, 'HEAD^{tree}'), head(w, 'HEAD^'), message='sibling'))))])
    # 集合を取り直した後、親を確かめる前に、同じ親と tree の別の commit へ動く。
    later('commit', 'commit-head-moves-between', sibling, at=lambda w: [point('compare', 'before', 1, *w.json(w.stage / 'actions.json'))])

    # 遷移のある段階。
    changes = {
        'content': lambda w, path, raw: path.write_bytes(raw + b' '), 'chmod': lambda w, path, raw: path.chmod(0o600),
        'link': lambda w, path, raw: (path.unlink(), w.write('copy.md', raw), os.symlink('../../copy.md', path)), 'old-remains': lambda w, path, raw: w.task.write_bytes(TASK.encode()),
        'missing': lambda w, path, raw: path.rename(w.task), 'other-name': lambda w, path, raw: path.rename(path.with_name(NEW_NAMES['pending'])),
        'other-task': lambda w, path, raw: (w.repo / 'tasks/保留_other.md').write_bytes(b'# later\n'), 'original': lambda w, path, raw: path.write_bytes(TASK.encode()),
    }
    for name, change in changes.items():
        for mode in ('pre-stage', 'stage', 'commit') if name in ('content', 'chmod', 'old-remains') else ('pre-stage',):
            # 本文を変えてからステージするか commit する(index と HEAD は、変えた後の物)。
            after = {'pre-stage': (), 'stage': (stage,), 'commit': (stage, record_commit)}[mode]
            later(mode, f'moved-{mode}-{name}', both(swapped(change), *after), flow=moved, level='moved')
    later('stage', 'moved-stage-index-original', index_of(index_change(lambda w: ['update-index', '--cacheinfo', '100644,%s,tasks/完了_guard.md' % blob(w, TASK.encode())])), flow=moved)
    later('stage', 'moved-stage-index-old-remains', index_of(index_change(lambda w: ['update-index', '--add', '--cacheinfo', '100644,%s,tasks/進行中_guard.md' % blob(w, TASK.encode())])), flow=moved)
    later('commit', 'moved-commit-tree-old-remains', replace_commit('HEAD^', commands=[lambda w: ['update-index', '--add', '--cacheinfo', '100644,%s,tasks/進行中_guard.md' % blob(w, TASK.encode())]]), flow=moved)
    e('moved-name-taken', verify(proof=True, moved='complete'), setup=Flow(move='complete', hook='taken-name').at('moved'))
    ready = both(prove(), expect('complete'), move('complete'))
    transition = lambda **kw: verify(proof=True, moved='complete', **kw)
    e('moved-as-pending', verify(proof=True, moved='pending'), template='mini-sealed', setup=ready)
    e('moved-hold-as-complete', verify(proof=True, moved='complete'), template='mini-hold', setup=both(prove(), expect('pending'), move('complete')))
    e('moved-not-given', verify(), template='mini-sealed', setup=ready)

    # 一覧の入れ替えの確かめの条件ごと。1010 行の後ろの 2 つは、外しても 1023 行が同じ結果にするので、元の項目の権限も消して分ける。
    def without_mode(also=None):
        def edit(data):
            for item in data['worktree']:
                if item['path'] == data['task_path']:
                    del item['mode']
            if also is not None:
                also(data)
        return forge(edit)
    done = 'tasks/完了_guard.md'
    e('moved-new-unlisted', transition(at=lambda w: [point('task_files', 'before', 1, act('rename', w.repo / done, to=w.root / 'aside')),
                                                     point('task_files', 'after', 1, act('rename', w.root / 'aside', to=w.repo / done))]), template='mini-sealed', setup=ready)
    e('moved-old-unlisted', transition(), template='mini-sealed', setup=both(ready, forge(put('task_files', []))))
    e('moved-old-remains-only', transition(), template='mini-sealed', setup=both(ready, without_mode(), touch('repo/tasks/進行中_guard.md', TASK)))
    e('moved-name-taken-only', transition(), template='mini-sealed', setup=both(ready, without_mode(lambda data: data['worktree'].append({'path': done, 'kind': 'file', 'mode': '0o644', 'sha256': '0' * 64, 'oid': '1' * 40}))))
    e('moved-link-while-walking', transition(at=lambda w: [point('walk', 'before', 1, act('remove', w.repo / done), act('symlink', w.repo / done, to='x')),
                                                           point('walk', 'after', 1, act('remove', w.repo / done), act('write', w.repo / done, data=(w.root / 'expected.md').read_bytes()))]),
      template='mini-sealed', setup=ready)
    e('moved-content-while-listing', transition(at=lambda w: [point('task_files', 'before', 1, act('append', w.repo / done, data='x'))]), template='mini-sealed', setup=ready)
    e('moved-chmod-only', transition(), template='mini-sealed', setup=both(ready, lambda w: (w.repo / done).chmod(0o600)))
    external = Flow('external', move='complete')
    e('moved-external-other-name', transition(flow=external), setup=both(external.at('moved'), forge(put('task_path', '@external:T-2'))))
    e('moved-external-original', transition(flow=external), setup=both(Flow('external').at('proved'), expect('complete')))
    e('moved-external-match', transition(flow=external), setup=external.at('moved'))

    # 取得の途中の変化。
    swap = lambda name: lambda w: act('append', w.root / name, data=' ')
    again = lambda site, phase, n, *actions: {'at': lambda w: [point(site, phase, n, *[action(w) for action in actions])]}
    e('between-evidence-verify', transition(mode='stage', **again('evidence', 'before', 2, swap('evidence.json'))), template='mini-sealed', setup=ready)
    e('between-evidence-finalize', finalize(**again('evidence', 'before', 1, swap('evidence.json'))), template='mini-sealed', setup=prove())
    e('between-evidence-finalize-after-compare', finalize(**again('compare', 'after', 1, swap('evidence.json'))), template='mini-sealed', setup=prove())
    e('between-evidence-pr', pr_evidence(**again('evidence', 'before', 2, swap('evidence.json'))), template='mini-sealed', setup=both(prove(), record_commit))
    e('between-evidence-pr-moved', pr_evidence(moved='complete', **again('evidence', 'before', 3, swap('evidence.json'))), template='mini-sealed', setup=both(ready, stage, record_commit))
    e('between-expected', transition(**again('final_bytes', 'after', 1, swap('expected.md'))), template='mini-sealed', setup=ready)
    source = lambda w: act('write', w.repo / 'source.txt', data='later\n')
    for command, (step, prepare) in COMMANDS.items():
        e(f'between-current-{command}', step(**again('current', 'before', 1, source)), template='mini-sealed', setup=prepare)
        e(f'between-walk-{command}', step(**again('git_index', 'before', 1, source)), template='mini-sealed', setup=prepare)
        # 旧版は、比べた後の作業ツリーの変化を見つけない。Rust も同じ結果になることだけを見る。
        e(f'after-compare-{command}', step(**again('compare', 'after', 1, source)), template='mini-sealed', setup=prepare)
    for name in ('reply.json', 'checks.json'):
        e(f'after-compare-attest-{name[:-5]}', attest(**again('compare', 'after', 1, swap(name))), template='mini-sealed', setup=READY)
    e('after-read-attest', attest(**again('attest:today', 'before', 1, swap('checks.json'))), template='mini-sealed', setup=READY)
    e('after-final-bytes-evidence', finalize(**again('final_bytes', 'after', 1, swap('evidence.json'))), template='mini-sealed', setup=prove())
    appears = lambda name: lambda w: act('write', w.root / name, data='mine\n')
    for site, phase in (('attest:today', 'after'), ('safe_output', 'after'), ('create_bytes:open', 'before')):
        e(f'output-appears-attest-{site.replace(":", "-")}', attest(**again(site, phase, 1, appears('evidence.json'))), template='mini-sealed', setup=READY)
    for site, phase in (('final_bytes', 'after'), ('safe_output', 'after'), ('create_bytes:open', 'before')):
        e(f'output-appears-finalize-{site.replace(":", "-")}', finalize(**again(site, phase, 1, appears('expected.md'))), template='mini-sealed', setup=prove())


# ---------------------------------------------------------------- 群 F(改竄・型の違い・本文の変換)

SPLITTERS = {'vt': '\v', 'ff': '\f', 'fs': '\x1c', 'gs': '\x1d', 'rs': '\x1e', 'nel': '\x85', 'ls': '\u2028', 'ps': '\u2029', 'cr': '\r'}
STATUS = '> **ステータス**: 🚧 進行中\n'
TEXTS = {
    'plain': TASK_TEXT, 'crlf': TASK_TEXT.replace('\n', '\r\n'), 'crlf-status-only': TASK_TEXT.replace(STATUS, STATUS[:-1] + '\r\n'), 'cr-status-only': TASK_TEXT.replace(STATUS + '\n', STATUS[:-1] + '\r'),
    'no-status': TASK_TEXT.replace(STATUS, ''), 'status-after-heading': TASK_TEXT.replace(STATUS, '').replace('body\n', STATUS), 'status-indented': TASK_TEXT.replace(STATUS, ' ' + STATUS),
    'no-heading-before': '> **ステータス**: x\n## 追加修正記録', 'no-last-newline': TASK_TEXT + '- 1 行目', 'records-then-section': TASK_TEXT + '\n- 前の記録\n\n## 後の節\n\n後の本文\n',
    'fence-hides-heading': TASK_TEXT.replace('body\n', '```\n## 追加修正記録\n```\n'), 'tilde-fence': TASK_TEXT.replace('body\n', '   ~~~~ text\n~~~\n## 追加修正記録\n```\n~~~~~ \t\n'),
    'fence-in-records': TASK_TEXT + '\n```\n## 見本\n```\n- 後\n', 'heading-in-long-fence': TASK_TEXT.replace('body\n', '````\n```\n## 追加修正記録\n````\n'),
    'bom': '\ufeff' + TASK_TEXT, 'bom-before-records': '\ufeff## 追加修正記録\n', 'indented-records': TASK_TEXT.replace('body\n', ' ## 追加修正記録\n'), 'wide': TASK_TEXT.replace('body', '𠮷😀\u3000 e\u0301'),
    'nul': TASK_TEXT.replace('body', 'a\0b'),
    # 行の途中の区切りの後ろが見出しに見えれば、その後ろのステータスの行は書き換わらない。区切りと見なさなければ書き換わる。
    **{f'split-{name}': TASK_TEXT.replace(STATUS, f'x{mark}## 途中\n' + STATUS) for name, mark in SPLITTERS.items()},
    'split-us': TASK_TEXT.replace(STATUS, 'x\x1f## 途中\n' + STATUS), 'split-in-records': TASK_TEXT + '- 記録\x85## 途中\n- 後\n', 'split-status': TASK_TEXT.replace(STATUS, 'x\u2028' + STATUS),
}


def odd_results(data):
    """`str()` と `json.dumps` の書き方が分かれる値。"""
    values = [0, True, False, None, 1.5, 1e16, 1e-7, -0.0, 2 ** 80, '日本', "it's", [1, 'a', None], {'a': [True]}, float('nan'), float('-inf'), '\ud800x'.encode('utf-8', 'surrogatepass').decode('utf-8', 'replace')]
    data['checks']['results'] = [{'name': value, 'argv': value, 'exit_code': value} for value in values]


# 根拠を書く時の、入れ子の深さの境目(受領書の余分な欄に置く。本家 CPython 3.10.11 の実測): 形・一番内側の値・書ける最後の段数。
DEPTHS = (('list', '1', 990), ('list', '[]', 989), ('list', '1.5', 989), ('list', '[1.5]', 988), ('list', '{"a": 1}', 988), ('list', '{"a": 1, "b": 1}', 987), ('object', '1', 989), ('object', '[1.5]', 988),
          ('object', '{"a": 1, "b": 1}', 987), ('pair', '1', 988), ('pair', '1.5', 988), ('mixed', '1', 990), ('mixed', '[1.5]', 988), ('mixed', '{"a": 1, "b": 1}', 987),
          ('object', '1.5', 989), ('object', '[]', 989), ('float-pair', '1', 988), ('float-pair', '1.5', 988), ('float-pair', '[]', 988), ('float-pair', '{"a": 1, "b": 1}', 987))
# `seal` の書き直しも同じ関数を通る。最後に書ける段だけが書く側の確かめで、次の段は、旧版が記録を読む時(自己の値の計算)に止まる。
SEAL_DEPTHS = (('list', '{"a": 1, "b": 1}', 987), ('object', '{"a": 1, "b": 1}', 987), ('float-pair', '1', 988))
LEAVES = {'1': 'number', '[]': 'empty', '1.5': 'float', '[1.5]': 'list-float', '{"a": 1}': 'object', '{"a": 1, "b": 1}': 'pair'}


def deep_text(kind, leaf, depth):
    """`leaf` を `depth` 段で包んだ値。`json.dumps` では書けない深さなので、字面で組む。"""
    pairs = {'list': [('[', ']')], 'object': [('{"a": ', '}')], 'pair': [('{"a": ', ', "b": 1}')], 'float-pair': [('{"a": 1.5, "b": ', '}')], 'mixed': [('{"a": ', '}'), ('[', ']')]}[kind]
    used = [pairs[number % len(pairs)] for number in range(depth)]
    return ''.join(start for start, _ in used) + leaf + ''.join(end for _, end in reversed(used))


def deep_receipt(*shape):
    return both(receipt(put('other', '@deep@')), lambda w: (w.root / 'checks.json').write_text((w.root / 'checks.json').read_text().replace('"@deep@"', deep_text(*shape))) and None)


def deep_manifest(*shape):
    """深い値を余分な欄に持つ、`seal` の前の記録(自己の値も合わせる)。"""
    def setup(w):
        path, nested = w.state / 'manifest.json', deep_text(*shape)
        data = {**w.json(path), 'other': '@deep@'}
        del data['manifest_sha256']
        compact = json.dumps(data, sort_keys=True, separators=(',', ':')).replace('"@deep@"', nested.replace(' ', ''))
        data['manifest_sha256'] = hashlib.sha256(compact.encode()).hexdigest()
        path.write_text(json_bytes(data).decode().replace('"@deep@"', nested))
        shutil.copyfile(path, w.stage / 'before-seal')
    return setup


def sealed_or_kept(done):
    def inspect(w, result):
        kept = (w.state / 'manifest.json').read_bytes() == (w.stage / 'before-seal').read_bytes()
        if (result.code == 0, b'STATE_SHA256=' in result.out, not kept) != (done,) * 3:
            raise Mismatch(f'深い記録の `seal` が、書けたかどうかと合わない: 終了 {result.code}・元のまま {kept}・{result.out!r:.200}')
    return inspect


def succeeds(w, result):
    if result.code != 0 or PRODUCTS['attest'] not in result.tree:
        raise Mismatch(f'書ける深さの件が、根拠を作っていない: 終了 {result.code}')


def group_f():
    from r4v1_cases import JSON_TEXTS, nest
    f = lambda name, *steps, **kw: add('F-' + name, 'F', *steps, **{'template': 'mini-sealed', **kw})

    def checked(name, family, *more, setup=None):
        return Case(name, 'F', [Step(lambda w: verify_args(family, w, *[item(w) if callable(item) else item for item in more]), env=lambda w: extra(family, w)[2])], template=family + '-sealed', setup=setup)
    for key, value in CHECK_FIELDS.items():
        CASES.append(checked(f'F-check-value-{key}', 'mini', setup=lambda w, k=key, v=value: forge(put(k, v(w)))(w)))
    CASES.extend(broken_records(checked))

    # 呼び出し側が持つ sha256 と、ファイルの中身の食い違い。
    held = lambda name: lambda w: (w.stage / name).read_text()
    keep = lambda name: lambda w: (w.stage / name).write_text(w.sha(w.root / name)) and None
    given = {
        'evidence': lambda sha: verify('--evidence', lambda w: str(w.root / 'evidence.json'), '--expect-evidence-sha256', sha, mode='stage'),
        'reply': lambda sha: attest('--review-result', lambda w: str(w.root / 'reply.json'), '--expect-review-sha256', sha, replies=()),
        'checks': lambda sha: attest('--checks', lambda w: str(w.root / 'checks.json'), '--expect-checks-sha256', sha, checks=False),
    }
    for name, build in given.items():
        file = name + '.json'
        files = prove() if name == 'evidence' else READY
        word = b'direct' if name == 'checks' else b'APPROVED'
        path = lambda w, file=file: w.root / file
        f(f'{name}-byte', build(held(file)), setup=both(files, keep(file), lambda w, p=path, word=word: p(w).write_bytes(p(w).read_bytes().replace(word, word.swapcase())) and None))
        f(f'{name}-space', build(held(file)), setup=both(files, keep(file), lambda w, p=path: p(w).write_bytes(p(w).read_bytes() + b' ') and None))
        f(f'{name}-sha-of-other', build(lambda w: w.sha(w.review)), setup=files)
        f(f'{name}-sha-upper', build(lambda w, p=path: w.sha(p(w)).upper()), setup=files)
        f(f'{name}-sha-short', build('0' * 63), setup=files)
        f(f'{name}-missing', build('0' * 64), setup=both(files, lambda w, p=path: p(w).unlink()))
        f(f'{name}-link', build(held(file)), setup=both(files, keep(file), lambda w, p=path: (p(w).rename(w.root / 'real.json'), os.symlink('real.json', p(w)))[1]))
        now = lambda w, p=path: w.sha(p(w))
        # 読み方は 3 つとも同じ関数なので、形の種類の全部は根拠だけで流す。
        for kind in ('empty', 'list', 'string', 'null', 'not-utf8', 'bom', 'nan', 'surrogate', 'big-number') if name == 'evidence' else ('list', 'not-utf8'):
            f(f'{name}-json-{kind}', build(now), setup=both(files, lambda w, p=path, k=kind: p(w).write_bytes(JSON_TEXTS[k]) and None))
        f(f'{name}-json-duplicate', build(now), setup=both(files, lambda w, p=path: p(w).write_bytes(p(w).read_bytes().replace(b'{\n', b'{\n  "review_binding_sha256": "x",\n', 1)) and None))
        deep = build(now)
        deep.raw, deep.traceback, deep.inspect = True, 'load_json', not_success('verify' if name == 'evidence' else 'attest')
        f(f'{name}-json-deep', deep, setup=both(files, lambda w, p=path, kind='list' if name == 'evidence' else 'object': p(w).write_bytes(nest(kind, 5000)) and None))
    moved = both(prove(), expect('complete'), move('complete'))
    transition = lambda name='expected.md': verify('--task-transition', 'complete', '--expected-task', lambda w: str(w.root / name), '--expect-task-sha256', lambda w: w.sha(w.root / 'copy.md'), proof=True)
    copied = lambda w: shutil.copyfile(w.root / 'expected.md', w.root / 'copy.md') and None
    f('expected-byte', transition(), setup=both(moved, copied, touch('expected.md', TASK)))
    f('expected-missing', transition('none.md'), setup=both(moved, copied))
    f('expected-folder', transition('home'), setup=both(moved, copied))
    f('expected-link', transition('link.md'), setup=both(moved, copied, lambda w: os.symlink('expected.md', w.root / 'link.md')))
    f('expected-crlf', verify(proof=True, moved='complete'), setup=both(prove(), expect('complete', lambda raw: raw.replace(b'\n', b'\r\n')), move('complete')))
    f('expected-other-evidence', verify(proof=True, moved='complete'), setup=both(prove(put('record_date', '2026-01-03')), expect('complete'), move('complete'), prove()))
    f('finalize-state-byte', finalize(sha=held('manifest')), setup=both(prove(), lambda w: (w.stage / 'manifest').write_text(w.sha(w.state / 'manifest.json')) and None,
                                                          lambda w: (w.state / 'manifest.json').write_bytes((w.state / 'manifest.json').read_bytes() + b' ') and None))

    # 根拠の欄の欠けと型の違い。
    hold = {'template': 'mini-hold'}
    for key, values in {'record_date': ('missing', 5, None), 'verdict': ('missing',), 'phase': ('missing',), 'review_binding_sha256': ('missing', None)}.items():
        for value in values:
            # 日付は、ステータスの行がある本文だけに書かれる。
            f(f'finalize-{key}-{str(value).lower()}', finalize(), setup=both(retask(TASK_TEXT), prove(drop(key) if value == 'missing' else put(key, value))))
    for key in ('hold_reason', 'hold_next', 'record_date'):
        for label, value in {'missing': 'missing', 'number': 5, 'surrogate': '\ud800', 'heading': 'S1 a\n## 追加修正記録\n', 'section': 'S1 a\n## 別の節\n本文\n', 'wide': '😀\u2028'}.items():
            if key != 'hold_reason' and label in ('heading', 'section', 'wide'):
                continue
            f(f'finalize-hold-{key}-{label}', finalize(transition='pending'), setup=prove(drop(key) if value == 'missing' else put(key, value)), **hold)
    for name, edit in {'original-missing': drop('task_original'), 'original-number': put('task_original', 5), 'original-not-base64': put('task_original', 'YQ=\n'), 'original-not-utf8': put('task_original', '/w=='),
                       'original-empty': put('task_original', ''), 'digest-other': put('task_body_digest', 'sha256:0'), 'digest-missing': drop('task_body_digest'), 'phase-other': put('phase', 'x')}.items():
        f(f'finalize-state-{name}', finalize(), setup=both(forge(edit), prove()))
    committed = both(prove(), record_commit)
    first = lambda edit: lambda data: edit(data['checks']['results'][0])
    for name, edit in {
            'checks-null': put('checks', None), 'checks-missing': drop('checks'), 'checks-string': put('checks', 'x'), 'checks-list': put('checks', [1]), 'results-missing': lambda data: data['checks'].pop('results') and None,
            'results-null': lambda data: data['checks'].update(results=None), 'item-number': lambda data: data['checks'].update(results=[1]), 'name-missing': first(drop('name')), 'argv-missing': first(drop('argv')),
            'exit-missing': first(drop('exit_code')), 'reviews-missing': drop('reviews'), 'reviews-null': put('reviews', None), 'review-string': put('reviews', ['x']), 'reviewer-missing': lambda data: data['reviews'][0].pop('reviewer') and None,
            'reviewer-odd': lambda data: data['reviews'][0].update(reviewer=['日本', None, 1.0]), 'review-verdict-number': lambda data: data['reviews'][0].update(verdict=1), 'disclosures-missing': drop('disclosures'),
            'disclosures-odd': put('disclosures', {'b': ['日本', 1e300], 'a': None}), 'odd-results': odd_results,
    }.items():
        f(f'pr-{name}', pr_evidence(), setup=both(committed, prove(edit)))

    # 受領書の `exit_code` と `error` の、型と値の組み合わせ。
    missing = object()
    for label, code, error in (('zero-timeout', 0, 'timeout'), ('one-timeout', 1, 'timeout'), ('false-timeout', False, 'timeout'), ('true-timeout', True, 'timeout'), ('float-zero', 0.0, missing),
                               ('float-zero-timeout', 0.0, 'timeout'), ('negative-zero-timeout', -0.0, 'timeout'), ('string-timeout', '0', 'timeout'), ('list-timeout', [], 'timeout'), ('null-other', None, 'Timeout'),
                               ('null-list', None, ['timeout']), ('missing', missing, missing), ('missing-timeout', missing, 'timeout'), ('big', 2 ** 70, missing), ('zero-other', 0, 'x'), ('negative', -9, missing)):
        def edit(item, code=code, error=error):
            for key, value in (('exit_code', code), ('error', error)):
                item.pop(key, None)
                if value is not missing:
                    item[key] = value
        f(f'exit-{label}', attest(), setup=both(receipt(result_edit(edit, at=1)), answer()))
    for name, edit in {'results-missing': drop('results'), 'results-string': put('results', 'abc'), 'results-number': put('results', 5), 'item-null': put('results', [None]), 'clean-string': put('clean_checkout', 'true'),
                       'clean-missing': drop('clean_checkout'), 'kind-missing': drop('kind'), 'binding-list': put('review_binding_sha256', []), 'argv-empty': result_edit(put('argv', [])), 'argv-numbers': result_edit(put('argv', [1, None])),
                       'extra': put('other', {'日本': [1.0, '\ud800']})}.items():
        f(f'checks-{name}', attest(), setup=both(receipt(edit), answer()))
    # 包みは呼出しの段を増やして境目をずらすので、旧版は包みなしで流す。
    for kind, leaf, last in DEPTHS:
        label = f'{kind}-{LEAVES[leaf]}'
        f(f'depth-{label}-last', attest(raw=True, inspect=succeeds), setup=both(deep_receipt(kind, leaf, last), answer()))
        f(f'depth-{label}-over', attest(raw=True, traceback='output_json', inspect=not_success('attest')), setup=both(deep_receipt(kind, leaf, last + 1), answer()))
    for kind, leaf, last in SEAL_DEPTHS:
        for end, depth in (('last', last), ('over', last + 1)):
            step = Step(lambda w: w.seal(), raw=True, inspect=sealed_or_kept(end == 'last'), **({'traceback': 'read_context'} if end == 'over' else {}))
            f(f'depth-seal-{kind}-{LEAVES[leaf]}-{end}', step, setup=deep_manifest(kind, leaf, depth), template='mini-taken')
    f('checks-sha-only', hold_attest(*HOLD, '--expect-checks-sha256', '日本'), **hold)
    f('checks-path-empty', attest('--checks', '', checks=False), setup=READY)
    f('checks-on-hold-failed', hold_attest(*HOLD, checks=True), setup=receipt(name='failed-hold'), **hold)
    for name, edit in {'issues-missing': drop('issues'), 'issues-null': put('issues', None), 'issues-object': put('issues', {}), 'issues-string': put('issues', ''), 'issues-false': put('issues', False), 'issues-zero': put('issues', 0),
                       'issues-nested': put('issues', [[]]), 'verdict-missing': drop('verdict'), 'verdict-list': put('verdict', ['APPROVED']), 'verdict-lower': put('verdict', 'approved'), 'binding-missing': drop('review_binding_sha256'),
                       'reviewer-missing': drop('reviewer'), 'reviewer-number': put('reviewer', 5)}.items():
        f(f'reply-{name}', attest(), setup=both(receipt(), answer(edit)))
    # 顔ぶれは `str()` で比べる。文字列でない名前も、同じ字面なら一致する。
    for name, value in {'none': None, 'number': 5, 'true': True, 'float': 1.0, 'list': ['a', '日本', "it's"], 'object': {'a': None}, 'surrogate': '\ud800'}.items():
        f(f'reviewer-text-{name}', attest(), setup=both(forge(put('reviewers', [str(value)])), receipt(), answer(put('reviewer', value))))
    f('reviewer-twice', attest(replies=('reply.json', 'reply.json')), setup=READY)
    f('reviewers-two', attest(replies=('b.json', 'reply.json')), setup=both(forge(put('reviewers', ['other', 'reviewer'])), READY, answer(put('reviewer', 'other'), 'b.json')))
    f('reviewers-order', attest(replies=('b.json', 'reply.json')), setup=both(forge(put('reviewers', ['reviewer', 'other'])), READY, answer(put('reviewer', 'other'), 'b.json')))
    for name, value in {'colon': 'S1:a', 'space': 'G20 a', 'wide': 'D3 日本\u2028x', 'surrogate': 'U1 \udcff', 'tab': 'S1\ta'}.items():
        f(f'hold-reason-{name}', hold_attest('--hold-reason', value, '--hold-next', 'next\v日本'), **hold)

    # 本文の変換の入力。
    for name, text in TEXTS.items():
        f(f'text-{name}', finalize(), setup=both(retask(text), prove()))
    f('text-pending', finalize(transition='pending'), setup=both(retask(TEXTS['records-then-section']), prove()), **hold)


# ---------------------------------------------------------------- 群 G(出力先)

def group_g():
    ready = {'attest': READY, 'finalize': prove()}
    build = {'attest': attest, 'finalize': finalize}
    for command, step in build.items():
        def g(name, out=None, change=None, flow=None, **kw):
            # 置き場の確かめは 2 つのコマンドで同じ関数なので、置き場の種類の全部は `attest` だけで流す。
            if command == 'finalize' and name in ('exists-dangling', 'exists-input', 'parent-missing', 'parent-dotdot', 'in-git', 'in-claude', 'relative', 'folder-swapped'):
                return
            made = step(*([] if out is None else ['--out', out]), **({} if out is None else {'out': None}), **kw)
            add(f'G-{command}-{name}', 'G', made, template='mini-sealed', setup=both(flow and flow.at('sealed'), ready[command], change))
        product = PRODUCTS[command].decode()
        g('exists-file', change=touch(product, 'mine\n'))
        g('exists-dangling', change=lambda w, product=product: os.symlink('none', w.root / product))
        g('exists-input', out=lambda w: str(w.state / 'manifest.json'))
        g('parent-link', out=lambda w: str(w.root / 'to-home/out'), change=lambda w: os.symlink('home', w.root / 'to-home'))
        g('parent-missing', out=lambda w: str(w.root / 'none/out'))
        g('parent-dotdot', out=lambda w: str(w.home) + '/../out')
        g('in-repo', out=lambda w: str(w.repo / 'out.json'))
        g('in-git', out=lambda w: str(w.repo / '.git/out.json'))
        g('in-reviews', out=lambda w: str(w.repo / '.claude/reviews/out.json'), flow=AREA)
        g('in-claude', out=lambda w: str(w.repo / '.claude/out.json'), flow=AREA)
        g('relative', out='relative.json')
        for call in ('open', 'write', 'fsync'):
            g(f'fails-{call}', at=lambda w, c=call: [point(f'create_bytes:{c}', 'before', 1, act('errno', name='EIO'))])
        g('folder-swapped', out=lambda w: str(w.home / 'out'), at=lambda w: [point('create_bytes:fsync', 'after', 1, act('rename', w.home, to=w.root / 'away'), act('mkdir', w.home))])


# ---------------------------------------------------------------- 群 I(終わり方・標準の出力・日付)

MOVED = both(prove(), expect('complete'), move('complete'))
# コマンド → (起動を作る関数, 準備, SIGINT を送る地点)。
SIGINT_SITES = {
    'verify': (lambda **kw: verify(proof=True, moved='complete', mode='stage', **kw), both(MOVED, stage),
               [('evidence', 'before', 1), ('evidence', 'before', 2), ('final_bytes', 'after', 1), ('current', 'before', 1), ('compare', 'after', 1), ('print', 'before', 1), ('print', 'after', 1), ('main:return', 'before', 1)]),
    'attest': (lambda **kw: attest(**kw), READY,
               [('current', 'before', 1), ('compare', 'after', 1), ('attest:today', 'after', 1), ('create_bytes:open', 'after', 1), ('create_bytes:write', 'after', 1), ('create_bytes:fsync', 'after', 1),
                ('print', 'before', 1), ('print', 'after', 1), ('main:return', 'before', 1)]),
    'finalize': (lambda **kw: finalize(**kw), prove(),
                 [('evidence', 'before', 1), ('current', 'before', 1), ('compare', 'after', 1), ('final_bytes', 'after', 1), ('create_bytes:open', 'after', 1), ('create_bytes:write', 'after', 1),
                  ('create_bytes:fsync', 'after', 1), ('print', 'before', 1), ('print', 'after', 1), ('main:return', 'before', 1)]),
    'pr-evidence': (lambda **kw: pr_evidence(moved='complete', **kw), both(MOVED, stage, record_commit),
                    [('evidence', 'before', 1), ('evidence', 'before', 2), ('evidence', 'before', 3), ('final_bytes', 'after', 1), ('current', 'before', 1), ('compare', 'after', 1), ('print', 'before', 1),
                     ('print', 'after', 1), ('print', 'before', 6), ('main:return', 'before', 1)]),
}
# この地点から後は、書き込みか出力が始まっている。
LATE = ('create_bytes:open/after', 'create_bytes:write/after', 'create_bytes:fsync/after', 'print/after/1', 'print/before/6', 'main:return/before')


def zone_file(offset, name):
    """型が 1 つだけの時刻帯のファイル(版 2)。"""
    block = b'TZif2' + b'\0' * 15 + struct.pack('>6l', 0, 0, 0, 0, 1, len(name) + 1) + struct.pack('>lBB', offset, 0, 0) + name + b'\0'
    return block * 2 + b'\n\n'


def odd_zone(w):
    """旧版が進む、ふつうでない略称の時刻帯のファイルを置き、旧版と同じ Python と環境で、それが読まれることを確かめる。"""
    # 日付をまたぐ揺れを避けるため、現地が正午ごろになる時差にする。0 は、UTC へ落ちた時と見分けられないので 1 分にする。
    seconds = (w.offset or 1) * 60
    w.write('zone', zone_file(seconds, '日本'.encode() if MACHINE == 'linux' else b'\xff\xfe'))
    env = {**environment(Step([]), w, 'old')[0], 'TZ': str(w.root / 'zone')}
    done = subprocess.run([sys.executable, '-B', '-c', 'import json, time; print(json.dumps([time.timezone, time.tzname]))'], cwd=str(w.root), env=env,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if done.returncode:
        raise AssertionError(f'時刻帯を確かめる Python が失敗した: {done.stderr!r:.300}')
    offset, names = json.loads(done.stdout)
    if MACHINE == 'mac':
        # Mac での略称の読まれ方は未確認なので、値を記録に残す。並べて流すので、1 行を 1 回で書く。
        sys.stdout.write(f'R4V: Mac の時刻帯の実測: timezone {offset}・tzname {names!a}\n')
    if offset != -seconds or names[0] in ('UTC', 'GMT') or MACHINE == 'linux' and names[0] != '日本':
        raise AssertionError(f'ねらいの時刻帯が読まれていない: timezone {offset}・tzname {names!a}')


def dated(offset_of, name='evidence.json', other=None):
    """根拠の日付が、UTC と時差から計算した値と同じか。`other` は、日付が必ず違う、もう 1 つの根拠。"""
    def inspect(w, result):
        found = w.json(w.root / name)['record_date']
        if found != local_date(offset_of(w)).isoformat() or other and found == w.json(w.root / other)['record_date']:
            raise Mismatch(f'根拠の日付が違う: {found}')
    return inspect


def group_i():
    i = lambda name, *steps, **kw: add('I-' + name, 'I', *steps, **{'template': 'mini-sealed', **kw})
    for command, (build, ready, sites) in SIGINT_SITES.items():
        for site, phase, n in sites:
            # `finalize` と `attest` の `print` の前には、もうファイルがある。
            late = f'{site}/{phase}/{n}'.startswith(LATE) or site == 'print' and command in PRODUCTS
            i(f'sigint-{command}-{site.replace(":", "-")}-{phase}-{n}', build(check='signal', traceback='main', calls=False, inspect=not_success(command, late),
                                                                             at=lambda w, v=(site, phase, n): [point(*v, act('sigint'))]), setup=ready)
    for command, (build, ready) in COMMANDS.items():
        i(f'stdout-closed-pipe-{command}', build(raw=True, launch={'stdout': 'pipe-closed'}), setup=ready)
        i(f'stdout-closed-{command}', build(raw=True, launch={'stdout': 'close'}), setup=ready)
        i(f'stdout-full-{command}', build(raw=True, launch={'stdout': 'full'}), setup=ready, linux_only='/dev/full が無い')
    # 日付が変わる境目。
    for name, minutes in {'late': 23 * 60 + 30, 'early': 30}.items():
        def boundary_zone(w, minutes=minutes):
            w.other_offset = offset_for(minutes)
        i(f'date-{name}', attest(env=lambda w: {'TZ': zone(w.other_offset)}, inspect=dated(lambda w: w.other_offset)), setup=both(READY, boundary_zone))

    def far_apart(w):
        """26 時間離れた 2 つの時差(どちらも 24 時間以内)。どちらの現地時刻も、日付の変わる時刻から離れた所に置く。"""
        east = next(value for hour in (13, 15) for value in (offset_for(hour * 60), offset_for(hour * 60) + 1440) if 120 <= value <= 1440)
        w.pair = (east, east - 26 * 60)
    i('date-zones', *[attest(out=name, env=lambda w, n=index: {'TZ': zone(w.pair[n])}, inspect=dated(lambda w, n=index: w.pair[n], name, other))
                      for index, (name, other) in enumerate((('east.json', None), ('west.json', 'east.json')))], setup=both(READY, far_apart))
    i('date-zone-file', attest(env=lambda w: {'TZ': str(w.root / 'zone')}, inspect=dated(lambda w: w.offset)), setup=both(READY, lambda w: w.write('zone', zone_file(w.offset * 60, b'ABC')) and None))
    # 壊れた時刻帯では、8 コマンドとも、引数を読む前に止まる。包みも `time` を読み込むので、旧版は包みなしで起動する。
    commands = {
        'start': (lambda w: w.start(), 'mini'), 'take': (lambda w: w.take(), 'mini-started'), 'seal': (lambda w: w.seal(), 'mini-taken'),
        **{command: (build().args, 'mini-sealed') for command, (build, _) in COMMANDS.items()},
        'run-checks': (lambda w: w.later('run-checks', '--checks-file', str(w.root / 'plan.json'), '--expect-checks-sha256', '0' * 64, '--out', str(w.root / 'checks-out.json')), 'mini-sealed'),
    }
    for kind, raw in {'far': zone_file(176400, b'FAR'), 'not-utf8': zone_file(0, b'\xff\xfe')}.items():
        for command, (args, template) in commands.items():
            ready = COMMANDS[command][1] if command in COMMANDS else None
            i(f'broken-zone-{kind}-{command}', Step(args, env=lambda w: {'TZ': str(w.root / 'zone')}, raw=True, traceback='<module>', inspect=not_success(command)), template=template,
              setup=both(ready, lambda w, raw=raw: w.write('zone', raw) and None),
              linux_only='Mac の旧版は、略称が UTF-8 でなくても進む。Mac の分は、足した 8 件(I-odd-zone-*)で比べる' if kind == 'not-utf8' else None)
    i('broken-zone-no-arguments', Step([], env=lambda w: {'TZ': str(w.root / 'zone')}, raw=True, traceback='<module>', inspect=not_success('verify')), template='mini',
      setup=lambda w: w.write('zone', zone_file(176400, b'FAR')) and None)
    # 旧版が進む、ふつうでない略称。略称は機種で違う: Mac は UTF-8 でないバイト列、Linux は `日本` の UTF-8。
    # Linux の旧版は UTF-8 でない略称で止まるので、その組は上の `broken-zone-not-utf8-*` で比べている。
    # 時差を 0 にすると、ファイルが読まれずに UTC になった時と見分けられない。
    for command, (args, template) in commands.items():
        step = Step(args, env=lambda w: {'TZ': str(w.root / 'zone')}, raw=True)
        if command == 'run-checks':
            # Rust はまだ境界の印で止まる。R4V-3(#592)が移した後に、ふつうの比べへ替える。
            step = dataclasses.replace(boundary(command), args=step.args, env=step.env, raw=True)
        i(f'odd-zone-{command}', step, template=template, setup=both(COMMANDS[command][1] if command in COMMANDS else None, odd_zone))


# ---------------------------------------------------------------- 条件の一覧の確かめ

RANGES = ((902, 1064), (1302, 1376))
FAILS = {'guard': r'\braise GuardError\(', 'public_path': r'^\s+public_path\('}


def false_lines(source):
    """`compare` の、不一致を返す行。値を返す 2 行(比べた結果をそのまま返す)も数える。"""
    function = next(node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef) and node.name == 'compare')
    returns = [node for node in ast.walk(function) if isinstance(node, ast.Return)]
    return sorted(node.lineno for node in returns if not (isinstance(node.value, ast.Constant) and node.value.value is True))


def check_conditions():
    """条件の一覧(`r4v2_lines.json`)を、旧版の行・固定の期待・変異の一覧と照らす。"""
    table = json.loads((FOLDER / 'r4v2_lines.json').read_text(encoding='utf-8'))
    source = LEGACY.read_text(encoding='utf-8')
    numbered = [(number, line) for number, line in enumerate(source.split('\n'), 1) if any(low <= number <= high for low, high in RANGES)]
    lines = {key: [number for number, line in numbered if re.search(pattern, line)] for key, pattern in FAILS.items()}
    lines['mismatch'] = false_lines(source)
    if [len(lines[key]) for key in ('guard', 'public_path', 'mismatch')] != [23, 4, 9]:
        raise AssertionError(f'旧版の、止まる行と不一致を返す行の数が違う: {lines}')
    expected = json.loads((FOLDER / 'expected/r4v2.json').read_text(encoding='utf-8'))
    mutations = {item['name']: item for item in json.loads((FOLDER / 'mutations/r4v2.json').read_text(encoding='utf-8'))['mutations']}
    named = {case.name: case for case in CASES}
    for key, wanted in lines.items():
        if sorted(int(number) for number in table[key]) != wanted:
            raise AssertionError(f'r4v2_lines.json の {key} の行が、旧版と違う: {sorted(table[key])}・旧版 {wanted}')
        for number, conditions in table[key].items():
            if not conditions:
                raise AssertionError(f'{number} 行: 条件が無い')
            for text, value in conditions.items():
                where = f'{number} 行の「{text}」'
                if 'unreachable' in value:
                    if set(value) != {'unreachable'} or not value['unreachable']:
                        raise AssertionError(f'{where}: 到達できない理由だけを書く')
                    continue
                if not value['cases'] or not value['mutations']:
                    raise AssertionError(f'{where}: 場面か変異が無い')
                result = (612, 'GuardError', 2) if key == 'public_path' else (int(number), 'GuardError', 2) if key == 'guard' else (int(number), None, 1)
                for name in value['cases']:
                    if name not in named or not any((item['line'], item['type'], item['exit']) == result for item in expected.get(name, ())):
                        raise AssertionError(f'{where}: 場面 {name} が、この行で落ちていない')
                for name in value['mutations']:
                    if name not in mutations or not set(mutations[name]['cases']) & set(value['cases']):
                        raise AssertionError(f'{where}: 変異 {name} が無いか、この条件の場面を狙っていない')
    late = sorted(case.name for case in CASES if any(getattr(step.inspect, 'late', False) for step in case.steps))
    if late != sorted(table['after_output']):
        raise AssertionError(f'書き込みか出力の後に SIGINT が届く件が、一覧と違う: {sorted(set(late) ^ set(table["after_output"]))}')


def cases():
    CASES.clear()
    for build in (group_b, group_c, group_d, group_e, group_f, group_g, group_h, group_i):
        build()
    for name in receipts.NAMES:
        receipt_case(name)
    if '--write-expected' not in sys.argv:
        check_conditions()
    return list(CASES)
