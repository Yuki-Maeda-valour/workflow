"""R4V-3(#592)の場面。R4V-1 では、`run-checks` の境界の印と、旧版の `run-checks` が書く受領書が見本と同じ形になることを置く。"""
import json

import receipts
from harness import Case, Step
from r4v2_cases import boundary

EXPECTED_COUNTS = {'linux': {'B': 1, 'J': 3}, 'mac': {'B': 1, 'J': 3}}
# Mac の CI の 2 つのジョブの分け方(r4v1_cases.py の PARTS と同じ形)。
PARTS = {'B': 'both', 'J': 'both'}
PART_OVERRIDES = {}
EXPECTED_PART_COUNTS = {'linux': {'thin': 4, 'universal': 4}, 'mac': {'thin': 4, 'universal': 4}}


def shape_case(name):
    hold = receipts.load(name)['phase'] == 'hold'

    def setup(w):
        w.write('plan.json', json.dumps(receipts.plan(name)))

    def inspect(w, result):
        receipts.check_shape(name, (w.root / 'checks.json').read_bytes(), binding=w.json(w.state / 'manifest.json')['review_binding_sha256'],
                             plan_sha256=w.sha(w.root / 'plan.json'), files=w.root)
    return Case(f'J-run-checks-{name}', 'J', [Step(lambda w: w.later('run-checks', '--checks-file', str(w.root / 'plan.json'), '--expect-checks-sha256', w.sha(w.root / 'plan.json'),
                                                                     '--timeout', '2', '--out', str(w.root / 'checks.json')), new_by='old', raw=True, calls=False, inspect=inspect)],
                template='mini-hold' if hold else 'mini-sealed', setup=setup)


def cases():
    out = [Case('B-boundary-run-checks', 'B', [boundary('run-checks', '--checks-file', 'plan.json', '--expect-checks-sha256', '0', '--out', lambda w: str(w.root / 'checks.json'))],
                template='mini-sealed')]
    # hold の記録は `seal` を済ませた扱い(`sealed` が真)なので、`run-checks` を流せる。
    return out + [shape_case(name) for name in receipts.NAMES]
