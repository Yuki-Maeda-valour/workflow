#!/usr/bin/env python3
"""R4V: Rust のソースへ変異(わざと入れる不具合)を 1 つずつ当てたコピーをビルドし、比較器の狙いの場面が不合格になることを
確かめる。CI では流さない。手元で流す。作業ツリーは書き換えない(一時フォルダのコピーで行う)。

変異の一覧は `review_guard_fixtures/mutations/<単位>.json`:
- `mutations`: `name`・`file`(リポジトリ直下から)・`edits`(`old` はちょうど 1 か所)・`cases`(狙いの場面)・`about`。
  `line` は、外した確かめの、旧版の行。`by: point` は、地点を通った記録で見つけてよい変異(`fsync` を呼ばないなど)。
- `no_line`: 到達できない行と理由(`lines.json` と同じ)。`no_compare`: 変化の比べだけから外す変異を作れない `observation` の欄と理由。

殺したと数えるのは、狙いの場面で、比べた結果が違ったときだけ。次は数えず、不合格にする: 字面が 1 か所に無い・組めない・
差し込みが起きない(`by: point` を除く)・次の起動を組めない・旧版の側の結果が固定の期待と違う・Rust の異常終了(panic と abort)。

使い方(リポジトリ直下。必要な環境は `check_review_guard.py` と同じ。ほかに cargo 1.99.1):
  python3 -B native/ci/check_review_guard_mutations.py --fixture <今回ビルドした review_guard_contract の絶対パス>
    [--only <名前の先頭,…>]
"""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FIXTURES = HERE / 'review_guard_fixtures'
CHECKER = HERE / 'check_review_guard.py'
PREFIX = 'R4V 変異'
CRASHES = ('101', '134', '-6', '-11')
# 欄ごとの変異: `take`・`seal` の比べ・`check_current` の比べ・`TARGET_SHA256` の計算。
FIELD_KINDS = ('compare', 'check', 'value')


def load():
    """変異の一覧。到達できる行の全部と、`observation` の欄の全部に、変異か理由があることを確かめる。"""
    items, no_line, no_compare = [], {}, {}
    for path in sorted((FIXTURES / 'mutations').glob('*.json')):
        data = json.loads(path.read_text(encoding='utf-8'))
        items += data['mutations']
        no_line.update(data.get('no_line', {}))
        no_compare.update(data.get('no_compare', {}))
    names = [item['name'] for item in items]
    if not names or len(names) != len(set(names)):
        raise SystemExit(f'{PREFIX}: 変異が無いか、名前が重なっている')
    lines = json.loads((FIXTURES / 'lines.json').read_text(encoding='utf-8'))['guard']
    covered = {str(item['line']) for item in items if 'line' in item}
    if covered & set(no_line) or not covered | set(no_line) >= set(lines) or {key for key, value in lines.items() if 'unreachable' in value} != set(no_line):
        raise SystemExit(f'{PREFIX}: 行の変異が足りない: {sorted(set(lines) - covered - set(no_line))}')
    fields = json.loads((FIXTURES / 'fields.json').read_text(encoding='utf-8'))
    wanted = {f'{kind}-{key}' for key in fields for kind in FIELD_KINDS} - {f'{kind}-{key}' for key in no_compare for kind in ('compare', 'check')}
    if not wanted <= set(names) or set(no_compare) != {key for key, value in fields.items() if 'impossible' in value}:
        raise SystemExit(f'{PREFIX}: 欄の変異が足りない: {sorted(wanted - set(names))}')
    return items


def compare(fixture, cases, jobs):
    """狙いの場面だけを流し、(件数, [(場面, 不一致の文)])。"""
    done = subprocess.run([sys.executable, '-B', str(CHECKER), '--fixture', str(fixture), '--jobs', str(jobs), '--only=' + ','.join('=' + name for name in cases)],
                          capture_output=True, timeout=1800)
    text = (done.stdout + done.stderr).decode(errors='replace')
    match = re.search(r'部分実行\(合格に数えない\): (\d+) 件・不一致 (\d+) 件', text)
    if not match or int(match.group(1)) != len(cases):
        raise AssertionError(f'比較器の結果の行が無いか、件数が違う: {text[-1500:]}')
    found = re.findall(r'^R4V: 不一致: (\S+): (.*)$', text, re.M)
    if len(found) != int(match.group(2)):
        raise AssertionError(f'不一致の行の数が違う: {text[-1500:]}')
    return found


def why_not(message, item):
    """この不一致を、狙いの検査で見つけたと数えない理由。数えるなら空。"""
    if '旧版の結果が固定の期待と違う' in message or '旧版の固定の期待' in message:
        return '旧版の側の不一致'
    if '起動の補助か差し込みが失敗した' in message or ('差し込みが、ちょうど 1 回ずつ起きていない' in message and item.get('by') != 'point'):
        return '差し込みの空振り'
    if 'old:' in message or 'old が' in message:
        return '旧版の側の失敗'
    if re.match(r'[A-Za-z]+(Error|Exception): ', message) or '回目の起動を組めない' in message:
        return '比べる前の失敗'
    crash = re.search(r'終了値: 旧 \S+ / Rust (-?\d+)', message) or re.search(r'(?:Rust が固定の期待と違う|止まっていない): 終了 (-?\d+)', message)
    if crash and crash.group(1) in CRASHES or 'panicked at' in message:
        return '異常終了'
    return ''


def copy_sources(base):
    """native と、ビルドが読む旧版を写し、コピーの中だけで git に足す(core の build.rs が、追跡の一覧を読む)。"""
    copy = base / 'copy'
    shutil.copytree(ROOT / 'native', copy / 'native', ignore=shutil.ignore_patterns('target', '__pycache__'))
    shutil.copytree(ROOT / 'plugins', copy / 'plugins', ignore=shutil.ignore_patterns('__pycache__', 'bin'))
    env = {**os.environ, 'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_SYSTEM': '/dev/null'}
    for args in (['init', '-q'], ['add', '-A']):
        subprocess.run(['git', '-C', str(copy), *args], check=True, capture_output=True, env=env)
    return copy


def build(copy, target, jobs):
    env = {**os.environ, 'CARGO_TARGET_DIR': str(target)}
    done = subprocess.run(['cargo', '+1.99.1', 'build', '--locked', '--offline', '-j', str(jobs), '-p', 'dev-workflow-cli', '--example', 'review_guard_contract'],
                          cwd=copy / 'native', env=env, capture_output=True)
    if done.returncode:
        raise AssertionError('ビルドが通らない: ' + done.stderr.decode(errors='replace')[-2500:])
    return target / 'debug/examples/review_guard_contract'


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--fixture', required=True)
    parser.add_argument('--only')
    parser.add_argument('--jobs', type=int, default=min(4, os.cpu_count() or 1))
    args = parser.parse_args(argv)
    fixture = Path(args.fixture)
    if not fixture.is_absolute() or not os.access(fixture, os.X_OK):
        raise SystemExit('--fixture は、今回ビルドした review_guard_contract の絶対パスで指定してください')
    items = load()
    if args.only:
        items = [item for item in items if item['name'].startswith(tuple(args.only.split(',')))]
    if not items:
        raise SystemExit(f'{PREFIX}: 流す変異が無い')
    problems, started = [], time.monotonic()
    cases = sorted({name for item in items for name in item['cases']})
    for name, message in compare(fixture, cases, args.jobs):
        problems.append(f'変異の前の比較が合格しない: {name}: {message[:500]}')
    base = Path(tempfile.mkdtemp(prefix='r4v-mutation-', dir=os.environ.get('R4V_MUTATION_WORK')))
    try:
        copy = None if problems else copy_sources(base)
        for number, item in enumerate([] if problems else items):
            path = copy / item['file']
            original = path.read_text(encoding='utf-8')
            text = original
            try:
                for edit in item['edits']:
                    if text.count(edit['old']) != 1:
                        raise AssertionError('字面がちょうど 1 か所に無い(変異を直す)')
                    text = text.replace(edit['old'], edit['new'])
                path.write_text(text, encoding='utf-8')
                found = compare(build(copy, base / 'target', args.jobs), item['cases'], args.jobs)
                reasons = [(name, message, why_not(message, item)) for name, message in found]
                killed = [entry for entry in reasons if not entry[2]]
                if not killed:
                    raise AssertionError('生き残った' + (f'(数えない不一致: {[(name, why, message[:200]) for name, message, why in reasons]})' if reasons else ''))
                print(f'{PREFIX} {number + 1}/{len(items)} {item["name"]}: {item["about"]} → {killed[0][0]}: {killed[0][1][:160]}', flush=True)
            except AssertionError as error:
                problems.append(f'{item["name"]}: {error}')
                print(f'{PREFIX} {number + 1}/{len(items)} {item["name"]}: 不合格: {error}', flush=True)
            finally:
                path.write_text(original, encoding='utf-8')
    finally:
        shutil.rmtree(base, ignore_errors=True)
    for problem in problems:
        print(f'{PREFIX}: 不合格: {problem}', file=sys.stderr)
    print(f'{PREFIX}: {"不合格" if problems else "部分実行(合格に数えない)" if args.only else "合格"}: {len(items)} 件・生き残りか数えない物 {len(problems)} 件・{time.monotonic() - started:.0f} 秒')
    return 1 if problems else 2 if args.only else 0


if __name__ == '__main__':
    sys.exit(main())
