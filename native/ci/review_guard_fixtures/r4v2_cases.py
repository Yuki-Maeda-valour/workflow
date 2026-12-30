"""R4V-2(#591)の場面。R4V-1 では、4 コマンドの境界の印・`seal` の後の変化(検査専用の口 `R4V_CONTRACT_CHECK`)・受領書の見本を置く。

R4V-2 が本体を書いたら、境界の印の場面を本体の場面へ替え、`checked` の口を本物の `verify` に替える。
"""
import dataclasses
import hashlib
import json
import re

import receipts
from harness import Case, Mismatch, Step
from repos import CHANGES, extra, secret_values, verify_args

EXPECTED_COUNTS = {'linux': {'B': 5, 'E': 83, 'F': 228, 'J': 3}, 'mac': {'B': 5, 'E': 83, 'F': 228, 'J': 3}}
# Mac の CI の 2 つのジョブの分け方(r4v1_cases.py の PARTS と同じ形)。
PARTS = {'B': 'both', 'E': 'thin', 'F': 'universal', 'J': 'both'}
PART_OVERRIDES = {}
EXPECTED_PART_COUNTS = {'linux': {'thin': 91, 'universal': 236}, 'mac': {'thin': 91, 'universal': 236}}
CHECK = {'CHECK': '1'}


def boundary(command, *more):
    """境界の印: 終了値 99・標準エラーの 1 行・標準出力なし・ファイルなし。"""
    text = f'ERROR [r4v-1-boundary] {command} は R4V-1 の範囲の外\n'
    return Step(lambda w: w.later(command, *[item(w) if callable(item) else item for item in more]), check='differ',
                rust={'exit': 99, 'out': b'', 'err': re.escape(text).encode(), 'made': []}, calls=False)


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
    return Case(f'J-attest-{name}', 'J', [Step(args, new_by='old', inspect=check_attest(name))], template='mini-hold' if hold else 'mini-sealed', setup=setup)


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
    from r4v1_cases import forge_manifest, put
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


def cases():
    from r4v1_cases import changing_setup, forge_manifest, put
    out = [
        Case('B-boundary-verify', 'B', [boundary('verify')], template='mini-sealed'),
        Case('B-boundary-attest', 'B', [boundary('attest', '--out', lambda w: str(w.root / 'evidence.json'))], template='mini-sealed'),
        Case('B-boundary-finalize', 'B', [boundary('finalize', '--transition', 'complete', '--out', lambda w: str(w.root / 'expected.md'))], template='mini-sealed'),
        Case('B-boundary-pr-evidence', 'B', [boundary('pr-evidence')], template='mini-sealed'),
        # 事前検査は、境界の印より先に動く。
        Case('B-boundary-after-precheck', 'B', [Step(lambda w: w.later('verify'), stub='echo no >&2\nexit 5\n')], template='mini-sealed'),
    ]

    def checked(name, family, *more, **kw):
        return Case(name, 'E', [Step(lambda w: verify_args(family, w, *[item(w) if callable(item) else item for item in more]), contract=CHECK, env=lambda w: extra(family, w)[2])],
                    template=kw.pop('template', family + '-sealed'), **kw)
    for family in ('mini', 'full', 'configured', 'xdg', 'external', 'separate'):
        out.append(checked(f'E-after-seal-unchanged-{family}', family))
    for name, (family, change) in CHANGES.items():
        out.append(checked(f'E-after-seal-{name}', family, setup=changing_setup(change, False), hidden=secret_values if family == 'full' else None))
    out += [
        checked('E-after-seal-staged', 'mini', setup=lambda w: (w.write('repo/source.txt', 'base\n'), w.git('add', '-A'))[1] and None),
        checked('E-check-not-sealed', 'mini', template='mini-taken'),
        checked('E-check-expected-only', 'mini', '--expected-task', 'x'),
        checked('E-check-expected-sha-only', 'mini', '--expect-task-sha256', 'x'),
        checked('E-check-expected-empty', 'mini', '--expected-task', '', '--expect-task-sha256', ''),
        checked('E-check-review-given', 'mini', '--review-input', lambda w: str(w.review)),
        checked('E-check-review-other', 'mini', '--review-input', lambda w: str(w.write('other.md', 'review input\n'))),
        checked('E-check-review-missing', 'mini', '--review-input', lambda w: str(w.root / 'none.md')),
        checked('E-check-hold', 'mini', template='mini-hold'),
    ]
    for key, value in CHECK_FIELDS.items():
        out.append(dataclasses.replace(checked(f'F-check-value-{key}', 'mini', setup=lambda w, k=key, v=value: forge_manifest(put(k, v(w)))(w)), group='F'))
    out += broken_records(checked)
    out += [receipt_case(name) for name in receipts.NAMES]
    return out
