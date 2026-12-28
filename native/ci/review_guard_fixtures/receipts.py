"""受領書の見本(`receipts/*.json`)の読み取り・値の差し込み・形の照らし(R4V-2・R4V-3 が使う)。

見本の `receipt` は、場面ごとに変わる値を `<名前>` の差し込み欄で持つ。形の正本は `docs/design.md` の R4V の節。
"""
import hashlib
import json
import os
from pathlib import Path
import re

FOLDER = Path(__file__).with_name('receipts')
NAMES = ('success', 'failed-implementation', 'failed-hold')
SHA = re.compile(r'[0-9a-f]{64}')


def load(name):
    return json.loads((FOLDER / (name + '.json')).read_text(encoding='utf-8'))


def fill(value, values):
    if isinstance(value, dict):
        return {key: fill(item, values) for key, item in value.items()}
    if isinstance(value, list):
        return [fill(item, values) for item in value]
    if isinstance(value, str) and re.fullmatch(r'<[a-z0-9_]+>', value):
        return values[value[1:-1]]
    return value


def encode(receipt):
    """保存する形: キーの順・字下げ 2・ASCII だけ・最後に改行。"""
    return json.dumps(receipt, ensure_ascii=True, sort_keys=True, indent=2).encode() + b'\n'


def write(w, name, path, binding):
    receipt = fill(load(name)['receipt'], {'review_binding_sha256': binding, 'plan_sha256': '0' * 64, 'sha256': hashlib.sha256(b'').hexdigest(),
                                           'recovery_method': 'method', 'recovery_scope': 'scope'})
    raw = encode(receipt)
    Path(path).write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def plan(name):
    return {'commands': [{'name': item['name'], 'argv': item['argv']} for item in load(name)['receipt']['results']]}


def check_shape(name, raw, *, binding, plan_sha256, files):
    """`run-checks` が書いた受領書(生のバイト)が、見本と同じ形か。`files` は、残した出力の置き場。"""
    actual = json.loads(raw)
    if encode(actual) != raw:
        raise AssertionError('受領書の書き方が、保存する JSON の形でない')

    def match(wanted, value, where):
        if isinstance(wanted, dict):
            if not isinstance(value, dict) or set(value) != set(wanted):
                raise AssertionError(f'受領書の {where} の欄が違う: {sorted(value) if isinstance(value, dict) else value!r}')
            for key in wanted:
                match(wanted[key], value[key], f'{where}.{key}')
        elif isinstance(wanted, list):
            if not isinstance(value, list) or len(value) != len(wanted):
                raise AssertionError(f'受領書の {where} の数が違う')
            for index, item in enumerate(wanted):
                match(item, value[index], f'{where}[{index}]')
        elif wanted == '<sha256>':
            if not isinstance(value, str) or not SHA.fullmatch(value):
                raise AssertionError(f'受領書の {where} が 64 桁の値でない')
        elif wanted in ('<recovery_method>', '<recovery_scope>'):
            if not isinstance(value, str) or not value:
                raise AssertionError(f'受領書の {where} が空か、文字列でない')
        elif wanted == '<review_binding_sha256>':
            if value != binding:
                raise AssertionError(f'受領書の {where} が、記録の値でない')
        elif wanted == '<plan_sha256>':
            if value != plan_sha256:
                raise AssertionError(f'受領書の {where} が、計画の値でない')
        elif type(value) is not type(wanted) or value != wanted:
            raise AssertionError(f'受領書の {where} が違う: {value!r}')
    match(load(name)['receipt'], actual, 'receipt')
    for item in actual['results']:
        for kept in item.get('kept_output', {}).values():
            data = Path(files, kept['file']).read_bytes()
            if hashlib.sha256(data).hexdigest() != kept['sha256']:
                raise AssertionError('残した出力の sha256 が、受領書と違う: ' + os.fspath(kept['file']))
    return actual
