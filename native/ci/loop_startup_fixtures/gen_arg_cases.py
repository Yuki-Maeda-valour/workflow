#!/usr/bin/env python3
"""旧 loop-startup.py の引数解析の期待を、本家 CPython 3.10.11 から採る(R4L 用)。

旧スクリプトの `parse_args` を差し替えて解析後の値だけを取り出し、標準出力・標準エラー・終了コードは
旧スクリプトの `main()` の実出力をそのまま記録する。Rust の単体テストが読む固定期待(`arg_cases.json`)の元になる。

    python3.10 -B native/ci/loop_startup_fixtures/gen_arg_cases.py --script plugins/dev-workflow/skills/ship-task/scripts/loop-startup.py --out native/ci/loop_startup_fixtures/arg_cases.json

リポジトリ直下から、本家 CPython 3.10.11 で流す(前景で流す。かかる時間は約 1〜2 秒(実測))。`--script` と `--out` は、相対パスでよい(`--script` は絶対パスにしてから渡す)。

本家 CPython 3.10.11 の標準ライブラリでない Python を渡すと、argparse.py の SHA-256 が記録値と
違うので失敗にする(skip にしない)。`PYTHONOPTIMIZE=2` の help(説明の文が無い)は別の起動で採る。
"""
import argparse
import json
import os
import random
import subprocess
import sys
import tempfile

ARGPARSE_SHA256 = 'a238b700513237e10d26056e42c5b4e42d4961ea70e15ebeef4c61c76615f004'

HARNESS = r'''
import sys
sys.dont_write_bytecode = True
import hashlib, io, json, os, importlib.util, argparse as _argparse
script, cases_path = sys.argv[1], sys.argv[2]
digest = hashlib.sha256(open(_argparse.__file__, 'rb').read()).hexdigest()
spec = importlib.util.spec_from_file_location('loop_startup_old', script)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
def value(v):
    if isinstance(v, list):
        return {'list': len(v)}
    return {'text': v.encode('utf-8', 'surrogateescape').hex()}
class Parsed(BaseException):
    pass
_original = _argparse.ArgumentParser.parse_args
KEYS = ('repo', 'state_base', 'bind', 'reject_inflight', 'expect_top', 'expect_repo_admin', 'expect_common',
        'expect_management_sha256')
def capture(self, *a, **k):
    ns = _original(self, *a, **k)
    parsed = {}
    for key in KEYS:
        v = getattr(ns, key)
        parsed[key] = v if isinstance(v, bool) else (None if v is None else value(v))
    raise Parsed(parsed)
_argparse.ArgumentParser.parse_args = capture
cases = json.load(open(cases_path))
out = []
for case in cases:
    argv = [bytes.fromhex(h).decode('utf-8', 'surrogateescape') for h in case['args']]
    for key, field in (('COLUMNS', 'columns'), ('PYTHONINTMAXSTRDIGITS', 'max_digits')):
        value_ = case.get(field)
        if isinstance(value_, dict):
            value_ = value_['text'] * value_['times']
        if value_ is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value_
    old_out, old_err = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = io.StringIO(), io.StringIO()
    sys.argv = ['loop-startup.py'] + argv
    try:
        parsed = None
        try:
            code = mod.main()
        except SystemExit as exit_:
            code = exit_.code
        except Parsed as caught:
            code, parsed = 0, caught.args[0]
        stdout, stderr = sys.stdout.getvalue(), sys.stderr.getvalue()
    finally:
        sys.stdout, sys.stderr = old_out, old_err
    result = {'args': case['args'], 'columns': case.get('columns'), 'max_digits': case.get('max_digits'),
              'code': code}
    for name, text, errors in (('stdout', stdout, 'surrogateescape'), ('stderr', stderr, 'backslashreplace')):
        data = text.encode('utf-8', errors)
        try:
            result[name] = data.decode('utf-8')
        except UnicodeDecodeError:
            result[name + '_hex'] = data.hex()
    if parsed is not None:
        result['parsed'] = parsed
    out.append(result)
print(json.dumps({'argparse_sha256': digest, 'optimize': sys.flags.optimize, 'cases': out}, ensure_ascii=False))
'''

TOKENS = [
    '--repo', '--repo=', '--repo=r', '--repo=--', '--state-base', '--state-base=s', '--state-base=--', '--bind',
    '--bind=1', '--reject-inflight', '--reject-inflight=x', '--expect-top', '--expect-top=t', '--expect-top=--',
    '--expect-repo-admin', '--expect-repo-admin=a', '--expect-common', '--expect-common=c',
    '--expect-management-sha256', '--expect-management-sha256=m', '-h', '--help', '--help=x', '-hh', '-hx',
    '-h=', '-h=v', '--re', '--rep', '--ex', '--expect', '--expect-', '--s', '--b', '--rej', '--h', '--', '--=x',
    '--=', '-x', '-5', '-1.5', '-1x', '-a b', 'x', 'cand', '', '-', '--unknown', '--unknown=1', '-1\n', '-١', 'a b',
    '-é', '-hé', '-hhé', '--repo=--', '-h-', 'リポジトリ', '\udcff', '-\udcff', '--repo=\udcff', '---', '--r=1',
    '--exp=1', '--repo=a b', '--state', '--state-base=',
]
COLUMNS = [None, None, None, '10', '11', '20', '30', '40', '45', '60', '80', '100', '0', '-5', 'abc', ' 70 ', '+50',
           '1_0', '٣٠', '2']
FULL = ['--repo', 'r', '--state-base', 's']
HAND = [
    [], ['-h'], ['--help'], FULL, FULL + ['--bind'], FULL + ['--bind', '--reject-inflight'],
    FULL + ['--expect-top', 't', '--expect-repo-admin', 'a', '--expect-common', 'c',
            '--expect-management-sha256', 'm', '--bind'],
    ['--repo=r', '--state-base=s'], ['--state-base', 's', '--repo', 'r'],
    FULL + ['--', 'x'], FULL + ['x'], FULL + ['--', '--'], ['--repo', 'a', '--state-base', 'b', '--', 'extra'],
    ['--repo', 'r', '--repo', 'r2', '--state-base', 's'], ['--repo', '--', '--state-base', 'b'],
    ['--repo', '-x', '--state-base', 'b'], ['--repo', '-1x', '--state-base', 'b'],
    ['--repo', '-1', '--state-base', '-'], ['--repo', 'a b', '--state-base', ''],
    ['--repo='], ['--repo=', '--state-base='], ['--re', 'x', '--state-base', 'y'],
    ['--exp=1'], ['--rep=x', '--state=y'], ['--bind=1', '--repo', 'a', '--state-base', 'b'],
    ['-hx'], ['-h', '--bogus'], ['--bogus', '-h'], ['--repo', 'a', '-h'],
    ['--repo=--', '--state-base', 'b'], ['--repo', 'a', '--state-base=--'],
    ['--repo', 'a', '--state-base', 'b', '--expect-top=--', '--bind'],
    ['--rep=x', '--state=y'], ['--repo=x', '--state-base=y', '--bind', '--reject-inflight'],
    FULL + ['--expect-top', 't'], FULL + ['--expect-top=t', '--expect-top', 'u'],
    FULL + ['--expect-repo-admin=--'], FULL + ['--expect-common', '-x'], FULL + ['--expect-common', '-1'],
    FULL + ['--expect-management-sha256', ''], FULL + ['--expect-management-sha256='],
    ['--repo', '', '--state-base', ''], ['--repo', '-', '--state-base', '-'], ['--repo', 'a b', '--state-base', 'c d'],
    ['--repo', '-1.5', '--state-base', '-2'], ['--repo', 'a', '--bind', '--state-base', 'b'],
    ['--bind', '--reject-inflight', '--repo', 'a', '--state-base', 'b'], ['--repo', 'a', '--', '--state-base', 'b'],
    ['--repo', '\u30ea\u30dd', '--state-base', '\u72b6\u614b'], ['--repo', '\udcff', '--state-base', 'b\udcfe'],
    ['--repo=a=b', '--state-base=c=d'], ['--expect-top', 'a', '--expect-repo-admin', 'b', '--expect-common', 'c',
                                         '--expect-management-sha256', 'd', '--repo', 'r', '--state-base', 's'],
    ['--exp', 'x'], ['--expect-t', 'x'], ['--expect-m', 'x'],
]


def encode(token):
    return token.encode('utf-8', 'surrogateescape').hex()


def build_cases(count, seed):
    rng = random.Random(seed)
    cases = []
    for width in range(1, 301):
        cases.append({'args': [encode('-h')], 'columns': str(width)})
        if width <= 90 or width % 11 == 0:
            cases.append({'args': [encode('--re')], 'columns': str(width)})
            cases.append({'args': [encode('--bogus')], 'columns': str(width)})
    # 桁の上限(`PYTHONINTMAXSTRDIGITS`)の境目: 4300 桁は通り、4301 桁は `ValueError`(端末の幅へ進む)。
    for digits in (4300, 4301):
        for limit in (None, '0', '5000'):
            cases.append({'args': [encode('--bogus')], 'columns': {'text': '9', 'times': digits}, 'max_digits': limit})
    for width in COLUMNS:
        cases.append({'args': [encode('-h')], 'columns': width})
        cases.append({'args': [encode('--bogus')], 'columns': width})
        for digits in ('0', '640', '700'):
            cases.append({'args': [encode('--bogus')], 'columns': width, 'max_digits': digits})
    for args in HAND:
        cases.append({'args': [encode(a) for a in args], 'columns': None})
    for _ in range(count):
        args = [rng.choice(TOKENS) for _ in range(rng.randint(0, 7))]
        cases.append({'args': [encode(a) for a in args], 'columns': rng.choice(COLUMNS)})
    unique, seen = [], set()
    for case in cases:
        key = (tuple(case['args']), json.dumps(case['columns']), case.get('max_digits'))
        if key not in seen:
            seen.add(key)
            unique.append(case)
    return unique


def run(python, script, cases, optimize, digits=None):
    with tempfile.TemporaryDirectory() as directory:
        cases_path = os.path.join(directory, 'cases.json')
        with open(cases_path, 'w') as handle:
            json.dump(cases, handle)
        env = {'PATH': os.environ.get('PATH', ''), 'PYTHONUTF8': '1', 'PYTHONDONTWRITEBYTECODE': '1',
               'LC_ALL': 'C.UTF-8'}
        if optimize is not None:
            env['PYTHONOPTIMIZE'] = optimize
        if digits is not None:
            # 桁の上限は、旧 Python の起動で決まる(起動した後に環境変数を変えても効かない)。
            env['PYTHONINTMAXSTRDIGITS'] = digits
        # `-I` は `PYTHON*` の環境変数(桁の上限・最適化の段階)を無視するので使わない。
        result = subprocess.run([python, '-s', '-B', '-c', HARNESS, script, cases_path],
                                capture_output=True, env=env, check=False, cwd=directory)
    if result.returncode:
        sys.stderr.buffer.write(result.stderr)
        raise SystemExit(1)
    return json.loads(result.stdout)


def run_grouped(python, script, cases, optimize):
    """`max_digits` ごとに、その値で起動した旧 Python で採る(元の並びに戻す)。"""
    by_digits = {}
    for index, case in enumerate(cases):
        by_digits.setdefault(case.get('max_digits'), []).append(index)
    merged = [None] * len(cases)
    first = None
    for digits, indexes in by_digits.items():
        got = run(python, script, [cases[i] for i in indexes], optimize, digits)
        first = first or got
        for index, result in zip(indexes, got['cases']):
            merged[index] = result
    return dict(first, cases=merged)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--python', default=sys.executable)
    parser.add_argument('--script', required=True)
    parser.add_argument('--count', type=int, default=250)
    parser.add_argument('--seed', type=int, default=1)
    parser.add_argument('--out')
    options = parser.parse_args()
    cases = build_cases(options.count, options.seed)
    options.script = os.path.abspath(options.script)
    plain = run_grouped(options.python, options.script, cases, None)
    if plain['argparse_sha256'] != ARGPARSE_SHA256:
        print('旧 Python の argparse.py が本家 3.10.11 と違う: ' + plain['argparse_sha256'], file=sys.stderr)
        return 1
    # `PYTHONOPTIMIZE=2` は説明の文(`__doc__`)が無い help。値の読み方は Rust の単体テストが別に確かめる。
    help_cases = [c for c in cases if c['args'] in ([encode('-h')], [encode('--re')], [encode('--bogus')])]
    optimized = run_grouped(options.python, options.script, help_cases, '2')
    document = {'argparse_sha256': plain['argparse_sha256'], 'cases': plain['cases'],
                'optimize2_cases': optimized['cases']}
    text = json.dumps(document, ensure_ascii=False) + '\n'
    if options.out:
        with open(options.out, 'w') as handle:
            handle.write(text)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
