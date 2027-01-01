"""伏せる処理(旧版 1135〜1227 行)の、旧版と Rust の全バイトの照らし(R4V-3・#592)。

決まった種の乱数で作った表と出力を、旧版の `mask_table`・`mask_parts`・`kept_part` に渡し、結果の sha256 を
`r4v3_mask.json` に置く。Rust の `mask.rs` の単体テストは、同じ手順で同じ入力を作って照らす(手順を変えるなら両方を変える)。
作り直し: `python3 -B r4v3_mask.py <旧版 review-guard.py>`。
"""
import hashlib
import json
import os
from pathlib import Path
import runpy
import sys

EXPECTED = Path(__file__).with_name('r4v3_mask.json')
SEED, COUNT, GROUP = 592, 12000, 1000
NAMES = [b'A', b'B\n', b'C\r', b'\xff', b'\xee\x80\x80', b'GIT_X', b'\xe5\x90\x8d']
WORDS = [b'secret-value', b'value-secret', b'\x80\xfe\xffbinary!', b'abababab', b'aaaaaaab']
SEPARATORS = [b'', b'\n', b' ', b'\t', b'\r\n', b' \n ']


class Random:
    """線形合同法。Rust でも同じ列を作れる。"""

    def __init__(self, seed):
        self.state = seed

    def below(self, limit):
        self.state = (self.state * 6364136223846793005 + 1442695040888963407) % 2 ** 64
        return (self.state >> 33) % limit

    def pick(self, items):
        return items[self.below(len(items))]

    def letters(self, limit):
        return b''.join(self.pick([b'a', b'b']) for _ in range(self.below(limit)))

    def segment(self):
        kind = self.below(3)
        if kind == 0:
            return b'a' * self.below(14)
        return self.letters(14) if kind == 1 else self.pick(WORDS)


def put(digest, raw):
    digest.update(len(raw).to_bytes(8, 'big') + raw)


def one_case(random, digest, namespace):
    pool = [b'/tmp/clean-x', random.pick([b'/tmp/clean-x', b'/real/tmp/clean-x'])]
    copies = dict.fromkeys(os.fsdecode(path) for path in pool)
    environ = {}
    for _ in range(random.below(5)):
        name = random.pick(NAMES)
        value = b''
        for _ in range(random.below(3) + 1):
            value += random.segment()
            value += random.pick(SEPARATORS)
        environ[os.fsdecode(name)] = os.fsdecode(value)
        pool.append(value)
    data = b''
    for _ in range(random.below(9)):
        kind = random.below(5)
        if kind == 0:
            data += random.pick(pool)
        elif kind == 1:
            value = random.pick(pool)
            start = random.below(len(value) + 1)
            data += value[start:start + random.below(len(value) - start + 1)]
        elif kind == 2:
            data += random.segment()
        else:
            data += b'\n' if kind == 3 else b'xyz'
    table = namespace['mask_table'](environ, copies)
    for value, replacement in table.items():
        put(digest, value)
        put(digest, replacement)
    masked, spans = namespace['mask_parts'](data, table)
    put(digest, masked)
    for after, before in spans:
        put(digest, f'{after} {before}'.encode())
    total = len(data) + random.below(2) * random.below(50)
    # 残す量の上限も小さくして、行の頭で狭める経路を通す。
    names = namespace['kept_part'].__globals__
    usual = names['KEEP_OUTPUT_BYTES']
    for keep in (1 + random.below(40), usual):
        names['KEEP_OUTPUT_BYTES'] = keep
        try:
            kept, start = namespace['kept_part'](data, total, table)
        finally:
            names['KEEP_OUTPUT_BYTES'] = usual
        put(digest, kept)
        put(digest, str(start).encode())


def old_digests(namespace, seed=SEED, count=COUNT, group=GROUP):
    """旧版の名前空間の関数で求めた、`group` 組ごとの sha256。`expected()` と同じなら、固定の期待は旧版のまま。"""
    random, digests = Random(seed), []
    for first in range(0, count, group):
        digest = hashlib.sha256()
        for _ in range(min(group, count - first)):
            one_case(random, digest, namespace)
        digests.append(digest.hexdigest())
    return digests


def expected():
    return json.loads(EXPECTED.read_text(encoding='utf-8'))['digests']


if __name__ == '__main__':
    fixed = {'seed': SEED, 'count': COUNT, 'group': GROUP, 'digests': old_digests(runpy.run_path(sys.argv[1], run_name='legacy'))}
    EXPECTED.write_text(json.dumps(fixed, indent=1) + '\n', encoding='utf-8')
