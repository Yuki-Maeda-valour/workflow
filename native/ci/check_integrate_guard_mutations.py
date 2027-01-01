#!/usr/bin/env python3
"""R4M: Rust のソースへ変異(わざと入れる不具合)を 1 つずつ当てたコピーをビルドし、比較器の狙いの場面が不合格になることを
確かめる。CI では流さない。手元で流す。作業ツリーは書き換えない(一時フォルダのコピーで行う)。

変異の一覧は `integrate_guard_fixtures/mutations/<旧版の名前>.json`。欄(`name`・`file`・`edits`・`cases`・`about`・`line`)と、
殺したと数える条件は、R4V の `check_review_guard_mutations.py` と同じ。`line` は、外した確かめの、その旧版の行。
`no_line` は、変異を作れない行と理由: `lines.json` の到達できない行の全部と、Rust に当たる処理が無い行。

使い方(リポジトリ直下。必要な環境は `check_integrate_guard.py` と同じ。ほかに cargo 1.99.1):
  python3 -B native/ci/check_integrate_guard_mutations.py --fixture <今回ビルドした integrate_guard_contract の絶対パス>
    [--only <名前の先頭,…>] [--shard <i>/<n>] [--check]
`--shard 1/3` は、3 組に分けた 1 組目だけを流す。組ごとに別のコピーと出力先を使うので、同時に流せる。全部の組が、不合格の無い終了 2 なら合格。
`--check` は、ビルドせずに、一覧の過不足と、字面がちょうど 1 か所にあることだけを確かめる。
"""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import check_integrate_guard as checker  # noqa: E402
from check_review_guard_mutations import copy_sources, why_not  # noqa: E402

ROOT = HERE.parents[1]
FIXTURES = HERE / 'integrate_guard_fixtures'
PREFIX = 'R4M 変異'
# 行のほかに、必ず入れる種類。
REQUIRED = {'nofollow-file', 'nofollow-folder', 'nonblock-file', 'entry-before', 'entry-after', 'entry-named', 'line-497', 'secret-content', 'secret-allowed',
            'secret-overlap', 'size-entry', 'size-json', 'limit-file', 'limit-json', 'line-505', 'exe-compare', 'exe-before', 'exe-after', 'order-globs',
            'order-eres', 'order-fields', 'zone', 'sigchld-lost', 'sigchld-reset', 'env-git-no-lazy-fetch', 'env-git-terminal-prompt',
            'env-git-literal-pathspecs', 'secret-depth-less', 'secret-depth-more', 'secret-depth-quoted',
            'secret-depth-block', 'secret-depth-escaped', 'secret-depth-escaped-more', 'secret-depth-pending'}
# リポジトリを変える 3 コマンド(R4M-2)の、必ず入れる種類。
REQUIRED |= {
    # 中断の範囲と、終わり方の置き換え。
    'scope-first-look', 'scope-none', 'line-853', 'line-855', 'line-858', 'abort-on-timeout', 'abort-failure', 'abort-look', 'sigint-in-merge', 'sigint-after-merge', 'sigint-in-abort',
    'line-815', 'line-816', 'untouched-timeout', 'untouched-head', 'untouched-branch', 'untouched-tracked',
    # 取り込みの後と、commit の前後の照合。
    'precheck-again', 'line-827', 'secret-stages', 'secret-ours', 'secret-theirs', 'secret-listed', 'index-digest-mode', 'index-digest-skip', 'index-sha256', 'line-701', 'line-888', 'marker-open', 'marker-middle', 'marker-close',
    'verify-head', 'verify-branch', 'verify-parents', 'verify-parents-order', 'verify-parents-more', 'verify-tree',
    # 名前のぶつかり・origin の 4 つの条件・答えの桁と深さの上限。
    'collision-any', 'collision-changed', 'collision-ours', 'collision-link', 'collision-unreadable', 'collision-parent', 'origin-origin', 'origin-same', 'origin-vcs', 'origin-repo', 'emit-digits', 'emit-depth', 'read-depth',
    'emit-depth-refused',
    # git へ渡す引数の要素ごとと、通信の上限。
    'merge-flag-rerere-enabled', 'merge-flag-merge-conflictstyle', 'merge-flag-maintenance-auto', 'merge-flag-gc-auto', 'fs-flag-core-filemode', 'fs-flag-core-symlinks', 'add-flags', 'merge-arg-no-ff', 'merge-arg-no-commit',
    'merge-arg-no-squash', 'merge-arg-no-autostash', 'merge-arg-no-verify-signatures', 'merge-arg-message', 'fetch-arg-no-tags', 'fetch-arg-no-recurse-submodules', 'fetch-arg-no-write-fetch-head', 'fetch-arg-refspec',
    'commit-arg-cleanup', 'commit-arg-no-edit', 'net-limit', 'net-limit-merge', 'net-flag', 'config-digest', 'setting-worktree', 'origin-limit'}


def mutate(text, item):
    """変異を当てた中身。字面がちょうど 1 か所に無ければ失敗。"""
    for edit in item['edits']:
        if text.count(edit['old']) != 1 or edit['old'] == edit['new']:
            raise AssertionError(f'字面がちょうど 1 か所に無い(変異を直す): {item["name"]}')
        text = text.replace(edit['old'], edit['new'])
    return text


def load():
    """変異の一覧。旧版 2 本の止まる行の全部に、変異か理由があることを確かめる。"""
    lines, items = checker.load(checker.LINES), []
    for script in checker.SCRIPTS:
        data = checker.load(FIXTURES / 'mutations' / f'{script.stem}.json')
        wanted, reasons = lines[script.name], set(data['no_line'])
        covered = {str(item['line']) for item in data['mutations'] if 'line' in item}
        unreachable = {line for line, value in wanted.items() if 'unreachable' in value}
        if covered & reasons or covered | reasons != set(wanted) or not unreachable <= reasons:
            raise AssertionError(f'{script.name} の行の変異が違う: 足りない {sorted(set(wanted) - covered - reasons)}・余分か重なり '
                                 f'{sorted((covered & reasons) | ((covered | reasons) - set(wanted)))}・理由の無い到達できない行 {sorted(unreachable - reasons)}')
        items += data['mutations']
    names = [item['name'] for item in items]
    if len(names) != len(set(names)) or not REQUIRED <= set(names):
        raise AssertionError(f'変異の名前が重なっているか、必ず入れる種類が足りない: {sorted(REQUIRED - set(names))}')
    known = {case.name for case in checker.load_cases()} | {case[0] for case in checker.guard_edges.cases()}
    for item in items:
        if not item['cases'] or set(item['cases']) - known:
            raise AssertionError(f'{item["name"]} の狙いの場面が無い: {sorted(set(item["cases"]) - known)}')
        mutate((ROOT / item['file']).read_text(encoding='utf-8'), item)
    return items


def compare(fixture, cases, jobs):
    """狙いの場面だけを流し、[(場面, 不一致の文)]。"""
    done = subprocess.run([sys.executable, '-B', checker.__file__, '--fixture', str(fixture), '--jobs', str(jobs), '--only=' + ','.join('=' + name for name in cases)],
                          capture_output=True, timeout=1800)
    text = (done.stdout + done.stderr).decode(errors='replace')
    match = re.search(r'部分実行\(合格に数えない\): (\d+) 件・不一致 (\d+) 件・未実施 0 件', text)
    if not match or int(match.group(1)) != len(cases):
        raise AssertionError(f'比較器の結果の行が無いか、件数が違う: {text[-1500:]}')
    found = re.findall(r'^R4M: 不一致: (\S+): (.*)$', text, re.M)
    if len(found) != int(match.group(2)):
        raise AssertionError(f'不一致の行の数が違う: {text[-1500:]}')
    return found


def build(copy, target, jobs):
    done = subprocess.run(['cargo', '+1.99.1', 'build', '--locked', '--offline', '-j', str(jobs), '-p', 'dev-workflow-cli', '--example', 'integrate_guard_contract'],
                          cwd=copy / 'native', env={**os.environ, 'CARGO_TARGET_DIR': str(target)}, capture_output=True)
    if done.returncode:
        raise AssertionError('ビルドが通らない: ' + done.stderr.decode(errors='replace')[-2500:])
    return target / 'debug/examples/integrate_guard_contract'


def run_one(item, copy, target, jobs):
    """1 つの変異を当てて流す。戻り値は、見つけた (場面, 不一致の文)。"""
    path = copy / item['file']
    original = path.read_text(encoding='utf-8')
    try:
        path.write_text(mutate(original, item), encoding='utf-8')
        reasons = [(name, message, why_not(message, item)) for name, message in compare(build(copy, target, jobs), item['cases'], jobs)]
    finally:
        path.write_text(original, encoding='utf-8')
    killed = [(name, message) for name, message, reason in reasons if not reason]
    if not killed:
        raise AssertionError('生き残った' + (f'(数えない不一致: {[(name, reason, message[:200]) for name, message, reason in reasons]})' if reasons else ''))
    return killed[0]


def shard(items, text):
    """`<i>/<n>` の組の変異。全部の組を合わせると、重なりも漏れも無い。"""
    number, total = (int(part) for part in text.split('/'))
    if not 1 <= number <= total:
        raise ValueError(f'--shard は 1/<n> から <n>/<n> まで: {text}')
    return items[number - 1::total]


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--fixture')
    parser.add_argument('--only')
    parser.add_argument('--shard')
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--jobs', type=int, default=min(4, os.cpu_count() or 1))
    args = parser.parse_args(argv)
    items = load()
    if args.check:
        print(f'{PREFIX}: 一覧の確かめだけ(合格に数えない): {len(items)} 件')
        return 2
    fixture = checker.fixture_path(args.fixture or '')
    if args.only:
        items = [item for item in items if item['name'].startswith(tuple(args.only.split(',')))]
    if args.shard:
        items = shard(items, args.shard)
    if not items:
        raise AssertionError('流す変異が無い')
    started = time.monotonic()
    problems = [f'変異の前の比較が合格しない: {name}: {message[:500]}' for name, message in compare(fixture, sorted({name for item in items for name in item['cases']}), args.jobs)]
    base = Path(tempfile.mkdtemp(prefix='r4m-mutation-', dir=os.environ.get('R4M_MUTATION_WORK')))
    try:
        copy = None if problems else copy_sources(base)
        for number, item in enumerate([] if problems else items, 1):
            head = f'{PREFIX} {number}/{len(items)} {item["name"]}'
            try:
                name, message = run_one(item, copy, base / 'target', args.jobs)
                print(f'{head}: {item["about"]} → {name}: {message[:160]}', flush=True)
            except AssertionError as error:
                problems.append(f'{item["name"]}: {error}')
                print(f'{head}: 不合格: {error}', flush=True)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    for problem in problems:
        print(f'{PREFIX}: 不合格: {problem}', file=sys.stderr)
    result = '不合格' if problems else '部分実行(合格に数えない)' if args.only or args.shard else '合格'
    print(f'{PREFIX}: {result}: {len(items)} 件・生き残りか数えない物 {len(problems)} 件・{time.monotonic() - started:.0f} 秒')
    return 1 if problems else 2 if args.only or args.shard else 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (AssertionError, ValueError, OSError) as error:
        print(f'{PREFIX}: 不合格: {error}', file=sys.stderr)
        sys.exit(1)
