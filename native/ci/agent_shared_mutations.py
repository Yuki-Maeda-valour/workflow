#!/usr/bin/env python3
"""implement-agent と review-agent が共用する Rust の部品へ、変異(わざと入れる不具合)を 1 つずつ当て、両方の側の比較器が
結果の違いを出すことを確かめる(#582)。CI では流さない。実装担当が基準の容器で流し、結果を Issue に記録する。

変異は native/ci/agent_shared_mutations/<名前>.json。`NAMES`(共用のファイルだけに在るべき名前)の 1 つずつに、`function` か
`covers` で 1 つ以上ある。1 つの変異につき、コピーの中で両方の実行物を 1 回の cargo で組み、`implement` と `review` に書いた
比較器の群(と、名前に `case` を含むケース)を流す。片方でも結果の違いが出なければ、不合格にする。

比較器の仕組みで起こせない側だけは、`exception` に理由(`reason`)と単体テストの名前(`tests`)を書き、`implement` か `review` を
null にする。その側では、変異の前にテストが通り、変異を当てると落ちることを確かめる。

使い方(リポジトリ直下。R4X-5 の基準の容器・Python 3.10 系・root 以外・cargo 1.99.1):
  python3 -B native/ci/agent_shared_mutations.py --implement <implement_agent_contract の絶対パス>
  --review <review_agent_contract の絶対パス> [--only <名前の頭>[,…]] [--shard <K>/<N>] [--target <ビルドの置き場>] | --list
選び方・組分け・検出の決まりは、共通の部品 agent_mutations.py に書いてある。
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_mutations as shared  # noqa: E402
import implement_agent_mutations as implement  # noqa: E402
import review_agent_mutations as review  # noqa: E402

MUTATIONS = Path(__file__).with_name('agent_shared_mutations')
PREFIX = '共用の部品の変異'
SIDES = {'implement': implement.SETS, 'review': review.SETS}
FIELDS = {'name', 'function', 'covers', 'about', 'file', 'old', 'new', *SIDES}
PLACE = 'native/crates/cli/src/commands/implement_agent'

# 共用のファイルだけに在るべき名前(ファイルごと。実装する型の中の関数は `型::名前`)。
NAMES = {
    'common_args.rs': ('usage_error', 'usage', 'write_usage', 'write_retrying', 'outside', 'quoted', 'with_value', 'unknown_argument',
                       'missing_value', 'check_names', 'check_prompt', 'check_cwd', 'check_seconds', 'check_zero'),
    'common_start.rs': ('strerror', 'strtol_int', 'startup', 'trace_fd_warning', 'prepare_signals', 'exit_code', 'World::default',
                        'World::background_environment', 'World::environment', 'World::path_value', 'World::home'),
    'common_state.rs': ('lookup', 'comsub_value', 'launch_captured', 'run_tool', 'path_tool', 'pwd_comsub', 'real_dir', 'mkdir_parents',
                        'log_file', 'lex_norm', 'dry_run_timeout'),
    'common_record.rs': ('cd_error', 'date_text', 'now', 'absolute_prompt', 'log_note', 'record_line', 'head_date', 'quote_cmd',
                         'words_in_argv', 'dry_run', 'report', 'WRAPPERS'),
    'quoting.rs': ('printable_filename', 'quotef'),
    'common_sites.rs': ('Site', 'site', 'Notice', 'notice', 'RunLines', 'RUN', 'TOOL_TEXT', 'DIRECT_TEXT', 'BLOCK_CAT_NOTICE'),
    'common_run.rs': ('help_has', 'mktemp_needs_tool', 'mktemp_inside', 'HELP_TIMEOUT'),
}


def load(folder=MUTATIONS):
    """一覧を読み、形・群・例外の書き方と、`NAMES` の全部に変異が在ることを確かめる。"""
    items, found = [], {}
    for path in sorted(folder.glob('*.json')):
        data = json.loads(path.read_text(encoding='utf-8'))

        def wrong(text):
            raise SystemExit(f'{path.name}: {text}')
        if FIELDS - set(data) or set(data) - FIELDS - {'exception'}:
            wrong(f'欄が決まりと違う: {sorted(FIELDS ^ set(data))}')
        if path.stem != data['name']:
            wrong('名前がファイル名と違う')
        if not data['old'] or data['old'] == data['new']:
            wrong('old が空か、new と同じ')
        for name in (data['function'], *data['covers']):
            if data['file'] not in {f'{PLACE}/{file}' for file, names in NAMES.items() if name in names}:
                wrong(f'{name} が、このファイルの共用の名前でない')
            found[name] = data['name']
        missing = {side for side in SIDES if data[side] is None}
        exception = data.get('exception', {'reason': '', 'tests': {}})
        if set(exception) != {'reason', 'tests'} or missing != set(exception['tests']) or bool(exception['reason']) != bool(missing):
            wrong('比較器で確かめない側と、例外の書き方が合わない')
        for side in set(SIDES) - missing:
            target = data[side]
            if set(target) - {'case', 'repeat'} != {'set', 'group'} or target['set'] not in SIDES[side] \
                    or target['group'] not in SIDES[side][target['set']].groups:
                wrong(f'{side} の群が比較器の群でない')
        items.append(data)
    lost = [name for names in NAMES.values() for name in names if name not in found]
    if lost:
        raise SystemExit(f'変異の無い共用の名前がある: {lost}')
    return items


def compare(side, target, fixture):
    return shared.comparator(SIDES[side][target['set']].checker, fixture, target['group'], target.get('case'), target.get('repeat'))


def unit_test(space, side, name):
    """コピーの中で単体テストを 1 つ流し、通ったかを返す。テストが無いか、組めなければ誤り。"""
    done = subprocess.run(['cargo', '+1.99.1', 'test', '--locked', '--offline', '-p', 'dev-workflow-cli', '--example',
                           SIDES[side]['args'].example, '--', '--exact', name], cwd=space.copy / 'native',
                          env={**os.environ, 'CARGO_TARGET_DIR': str(space.target)}, capture_output=True, timeout=1800)
    text = done.stdout.decode(errors='replace') + done.stderr.decode(errors='replace')
    if '1 passed; 0 failed' in text and done.returncode == 0:
        return True
    if '0 passed; 1 failed' in text and done.returncode != 0:
        return False
    raise AssertionError(f'単体テスト {name} の結果が読めない: {text[-1500:]}')


def before(items, fixtures, space):
    """変異の前の実行物で、狙う群の全部が合格し、例外の単体テストが通ることを確かめる。"""
    problems = []
    for side in SIDES:
        for text in sorted({json.dumps(item[side], ensure_ascii=False, sort_keys=True) for item in items if item[side]}):
            target = json.loads(text)
            outcome = compare(side, target, fixtures[side])
            label = f'{side} {target["group"]}/{target.get("case", "")}'
            print(f'{PREFIX}: 変異の前の {label}: {outcome.count} 件・不一致 {outcome.mismatches} 件', flush=True)
            if outcome.count == 0 or outcome.mismatches:
                problems.append(f'変異の前の比較器が {label} で合格しない(件数 {outcome.count}・不一致 {outcome.mismatches}): {outcome.tail}')
    for side, name in sorted({pair for item in items for pair in item.get('exception', {'tests': {}})['tests'].items()}):
        if not unit_test(space, side, name):
            problems.append(f'変異の前の単体テスト {name}({side})が通らない')
    return problems


def check(space, item):
    """1 つの変異を当てて、両方の側で確かめる。問題の一覧を返す。"""
    problems = []
    with space.mutated(item):
        built = dict(zip(SIDES, space.build(*(sets['args'].example for sets in SIDES.values()))))
        for side in SIDES:
            if item[side] is None:
                name = item['exception']['tests'][side]
                passed = unit_test(space, side, name)
                print(f'{PREFIX} {item["name"]}: {side} の単体テスト {name}: {"通った" if passed else "落ちた"}', flush=True)
                if passed:
                    problems.append(f'{item["name"]}: 単体テスト {name}({side})が落ちない(生き残った)')
                continue
            outcome = compare(side, item[side], built[side])
            print(f'{PREFIX} {item["name"]}: {side} の {item[side]["group"]} の {outcome.count} 件のうち不一致 {outcome.mismatches} 件'
                  f'・うち結果の違い {outcome.real} 件({item["about"]})', flush=True)
            problem = shared.survived(f'{item["name"]}({side})', outcome)
            if problem:
                problems.append(problem)
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser()
    for side in SIDES:
        parser.add_argument(f'--{side}')
    parser.add_argument('--list', action='store_true')
    shared.add_options(parser)
    args = parser.parse_args(argv)
    listed = load()
    items = shared.select(listed, args.only, args.shard)
    if args.list:
        for item in items:
            print(f'{item["name"]}\t{",".join((item["function"], *item["covers"]))}\t{"例外あり" if "exception" in item else "両側"}\t{item["about"]}')
        return 0
    shared.check_host()
    fixtures = {side: shared.fixture_path(getattr(args, side), sets['args'].example, f'--{side}') for side, sets in SIDES.items()}
    partial = args.only is not None or args.shard is not None
    with shared.Workspace(os.environ.get('R4X5_WORK'), args.target) as space:
        problems = before(items, fixtures, space)
        for item in items if not problems else ():
            try:
                problems += check(space, item)
            except (AssertionError, subprocess.TimeoutExpired) as error:
                print(f'{PREFIX} {item["name"]}: 確かめられない: {error}'.replace('\n', '⏎')[:600], flush=True)
                problems.append(f'{item["name"]}: {error}')
    return shared.finish(PREFIX, problems, len(items), len(listed), partial)


if __name__ == '__main__':
    sys.exit(main())
