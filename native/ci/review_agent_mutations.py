#!/usr/bin/env python3
"""R4X-4・R4X-5: Rust のソースへ変異(わざと入れる不具合)を 1 つずつ当てたコピーをビルドし、比較器がその群で不合格になることを
確かめる。CI では流さない。基準の容器で流し、結果を Issue に記録する。

変異は native/ci/review_agent_fixtures/mutations/<記号>-<名前>.json。欄は次のとおり。
- group: 不一致が出るはずの比較の群。required: 設計が「必ず入れる」とした変異の字面(足した変異は null)
- file・function・about: 変えるファイル・関数と、変え方
- old・new: ファイルの字面 `old`(ちょうど 1 か所)を `new` に置き換える。まだ書いていない変異は null
- case(--set run だけ): 狙ったケースの名前の一部(待つケースの多い群を短く流すため。null は群の全部)
null が 1 つでも残っている間は、比較を流す前に「未完成」として不合格にする(--only で選んだ変異だけなら、その分だけを見る)。
比較器の群ごとに 1 つ以上ある。各変異で「当てたことを確かめる(字面が 1 か所にあり、ビルドが通る)」「狙った群の比較が
不一致を出す」を見る(時間切れと比較器の例外だけの不一致は数えない)。落ちなければ、その変異は生き残った(不合格)。

使い方(リポジトリ直下。基準の容器・Python 3.10 系・root 以外・cargo 1.99.1):
  python3 -B native/ci/review_agent_mutations.py --fixture <今回ビルドした review_agent_contract の絶対パス>
  [--set run] [--only <記号か名前の頭>] | --list(流さずに、変異と、差分の有無の一覧を出す)
--set run は、R4X-5 の比較器(check_review_agent_run.py)と native/ci/review_agent_run_fixtures/mutations/ を使う。
--fixture の実行物で、狙った群が全部合格することを先に確かめる(変異の前の比較器と Rust が正しいこと)。
"""
import argparse
import dataclasses
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
MUTATIONS = Path(__file__).with_name('review_agent_fixtures') / 'mutations'
CHECKER = ROOT / 'native/ci/check_review_agent.py'
GROUPS = ('起動', '引数', 'ランナーとモデル', '上書き', '値の読み方', '語の引用', 'プロンプトのファイルと --cwd', '時間', '--log-file',
          '既定名のログ', '記録と dry-run', 'プロンプトの組み立て', '判定 1', '判定 2', '判定 3', '差し替え', '中止の信号', '書き込みの故障',
          '地域設定', '文字コードの決め方', '動かさない文字コード', 'ISO-8859 系の失敗', '子の環境')
# 設計が「必ず入れる」とした変異(Task 2.2)。1 つでも欠ければ不合格。
REQUIRED = ('argv の照合を落とす', '空白だけのフラグを通す', '既定表の上書きを通す', '{model} で語を消さない', 'a=b の形を 3 語でも認める',
            '存在しない名前を通す', '固定の基点に --cwd を足す', '配列になった変数を渡す', '配列になる前の変数を落とす', 'read で全部の行を分ける',
            '切れた字の直後の改行で区切る', '切れた字で終わる値を通す', 'ASCII だけを空白と見て引用する', 'ISO-8859-1 に EUC-JP の規則を当てる',
            '動かさない文字コードで進む', '「最初の空でない値」で文字コードを決める', '止まる前にログを作る', '窓の長さ', '空白の集合', '長さの境目',
            'コマンド置換の中の変数を 876 行へ漏らす', 'mkdir_parents の途中の階層の mode', 'real_dir の実体の照合',
            '104 行の job-working-directory の行', '使い方の書き出しの失敗', '246 行の警告', '境界の前の行を落とす')
EXPECTED = 42
FIELDS = {'name', 'group', 'required', 'about', 'file', 'function', 'old', 'new'}
PREFIX = 'R4X-4 変異'

RUN_MUTATIONS = Path(__file__).with_name('review_agent_run_fixtures') / 'mutations'
RUN_CHECKER = ROOT / 'native/ci/check_review_agent_run.py'
RUN_GROUPS = ('引き継ぎ', '引き継ぎ(道 2)', '引数', 'ヘルプ照合', 'プローブ', '本実行', '時間切れ', '走行中の信号', '本体の SIGKILL', '起動', 'LINENO と変数', '走行中の差し替え',
              '同じファイル', '大きい入力', 'Python の道', 'Python の道(乱数)', '動かない python3', 'jq の道', '偽の jq', 'どちらも無い', '正規化の途中',
              '正規化で作るファイル', '書き込みの故障', '地域設定', '知らせの行', '計算の時間', '完了条件')
# #568 の設計が「必ず入れる」とした変異(Task 2.3)。
RUN_REQUIRED = ('読み取り専用のフラグを落とす', '判定と違う並びを起動する', '本文を 2 回入れる', '`--` を挟まない', 'TERM を送らない', 'KILL を送らない', '5 秒を待たない', '124 の読み替え',
                '137 の読み替え', 'ヘルプの 2 回目を見ない', '空のプローブを通す', '本実行の失敗を正規化へ進める', '失敗で生出力を stdout へ出す', '見つからないときに「指摘 0 件」を返す',
                'verdict の読み替えを逆にする', '封筒を見ない', 'フェンスを見ない', '深さの上限を 1 段ずらす', 'サロゲートを置き換える', '元の verdict の行を落とす',
                'python3 が無いのに Python の道へ進む', 'jq の失敗を無視する', '`normalized:false` を出さない', 'どちらも無い道の終了値を変える', '形の確かめを外す',
                '封筒の再挑戦をしない', 'awk の 1 段目を崩す', 'awk の 2 段目を崩す', '元の verdict の行に `upper()` を使う', '中止の後に次の `jq` を起動する',
                '一時フォルダを残す', '中止の行を落とす', '普通のファイルかの確かめを外す', 'リンクの数を見ない', 'リンクをたどって開く', '待つ指定で開く', 'パスの先が同じファイルかを見ない',
                '一時フォルダが同じ物かを見ない', '開くと同時に空にする', '握ったフォルダでなくパスで開く')
RUN_EXPECTED = 56
RUN_PREFIX = 'R4X-5 変異'


@dataclasses.dataclass(frozen=True)
class Set:
    folder: Path
    checker: Path
    groups: tuple
    required: tuple
    expected: int
    fields: frozenset
    prefix: str


SETS = {'args': Set(MUTATIONS, CHECKER, GROUPS, REQUIRED, EXPECTED, frozenset(FIELDS), PREFIX),
        'run': Set(RUN_MUTATIONS, RUN_CHECKER, RUN_GROUPS, RUN_REQUIRED, RUN_EXPECTED, frozenset(FIELDS | {'case'}), RUN_PREFIX)}


def load(folder=None, chosen='args'):
    kind = SETS[chosen]
    folder = folder or kind.folder
    items = []
    for path in sorted(folder.glob('*.json')):
        data = json.loads(path.read_text(encoding='utf-8'))
        if set(data) != kind.fields:
            raise SystemExit(f'{path.name}: 欄が決まりと違う: {sorted(set(data) ^ kind.fields)}')
        if path.stem != data['name']:
            raise SystemExit(f'{path.name}: 名前がファイル名と違う')
        if data['group'] not in kind.groups:
            raise SystemExit(f'{path.name}: 群が比較器の群でない: {data["group"]}')
        if (data['old'] is None) != (data['new'] is None) or data['old'] is not None and data['old'] in ('', data['new']):
            raise SystemExit(f'{path.name}: old と new は、両方を書くか、両方を null にする(同じ字面にはしない)')
        items.append(data)
    if len(items) != kind.expected:
        raise SystemExit(f'変異の数が {kind.expected} でない: {len(items)}')
    required = sorted(item['required'] for item in items if item['required'])
    if required != sorted(kind.required):
        raise SystemExit(f'必ず入れる変異の一覧が違う: {sorted(set(required) ^ set(kind.required))}')
    missing = set(kind.groups) - {item['group'] for item in items}
    if missing:
        raise SystemExit(f'変異の無い群がある: {sorted(missing)}')
    return items


def unwritten(items):
    """当てる差分をまだ書いていない変異の名前。"""
    return [item['name'] for item in items if item['old'] is None]


def comparator(fixture, group, case=None, checker=CHECKER):
    """比較器をその群(と、名前に case を含むケース)だけで流し、(比べた件数, 不一致の件数, 結果の違いが在る件数, 出力の末尾)。"""
    done = subprocess.run([sys.executable, '-B', str(checker), '--fixture', str(fixture), f'--groups={group}',
                           *([f'--case={case}'] if case else [])],
                          capture_output=True, timeout=3600)
    text = done.stdout.decode(errors='replace') + done.stderr.decode(errors='replace')
    match = re.search(r'部分実行\(合格に数えない\): (\d+) 件・不一致 (\d+) 件', text)
    real = re.search(r'不一致のうち、結果の違いが在るケース: (\d+) 件', text)
    if not match or not real:
        raise AssertionError(f'比較器の結果の行が無い: {text[-1500:]}')
    return int(match.group(1)), int(match.group(2)), int(real.group(1)), text[-1200:]


def survived(name, mismatches, real):
    """検出したと数えられない理由(無ければ None)。時間切れと比較器の例外だけの不一致は、検出に数えない。"""
    if mismatches == 0:
        return f'{name}: 比較器が落ちない(生き残った)'
    return None if real else f'{name}: 不一致 {mismatches} 件が、時間切れか比較器の例外だけ(検出に数えない)'


def copy_native(base):
    """native と、単体テストが読む旧版だけを写し、コピーの中だけで git に足す(core の build.rs が、
    リポジトリの追跡の一覧を読むため)。ビルドは同じパスのコピーで続けて行う(差分だけを組み直す)。"""
    copy = base / 'copy'
    shutil.copytree(ROOT / 'native', copy / 'native', ignore=shutil.ignore_patterns('target', '__pycache__'))
    old = 'plugins/dev-workflow/skills/do-task/scripts/review-agent.sh'
    (copy / old).parent.mkdir(parents=True)
    shutil.copy2(ROOT / old, copy / old)
    # implement-agent.sh も写す(共用の部品の単体テストの元)。
    other = old.replace('review-agent.sh', 'implement-agent.sh')
    shutil.copy2(ROOT / other, copy / other)
    env = {**os.environ, 'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_SYSTEM': '/dev/null'}
    for args in (['init', '-q'], ['add', '-A']):
        subprocess.run(['git', '-C', str(copy), *args], check=True, capture_output=True, env=env)
    return copy


def build(copy, target):
    env = {**os.environ, 'CARGO_TARGET_DIR': str(target)}
    done = subprocess.run(['cargo', '+1.99.1', 'build', '--locked', '--offline', '-p', 'dev-workflow-cli',
                           '--example', 'review_agent_contract'], cwd=copy / 'native', env=env, capture_output=True)
    if done.returncode:
        raise AssertionError('変異のビルドが通らない: ' + done.stderr.decode(errors='replace')[-2000:])
    return target / 'debug/examples/review_agent_contract'


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--fixture')
    parser.add_argument('--set', choices=tuple(SETS), default='args')
    parser.add_argument('--only')
    parser.add_argument('--list', action='store_true')
    args = parser.parse_args(argv)
    kind = SETS[args.set]
    prefix = kind.prefix
    items = [item for item in load(chosen=args.set) if not args.only or item['name'].startswith(args.only)]
    if not items:
        raise SystemExit(f'--only に当たる変異が無い: {args.only}')
    if args.list:
        for item in items:
            print(f'{item["name"]}\t{item["group"]}\t{"差分なし" if item["old"] is None else "差分あり"}\t{item["function"]}\t{item["about"]}')
        return 0
    empty = unwritten(items)
    if empty:
        print(f'{prefix}: 不合格: 未完成(当てる差分が無い): {len(empty)} 件 {empty}')
        return 1
    if sys.version_info[:2] != (3, 10) or os.geteuid() == 0:
        raise SystemExit('Python 3.10 系・root 以外で流してください')
    fixture = Path(args.fixture or '')
    if not fixture.is_absolute() or not fixture.is_file() or not os.access(fixture, os.X_OK):
        raise SystemExit('--fixture は今回ビルドした review_agent_contract の絶対パスで指定してください')
    problems = []
    for group, case in sorted({(item['group'], item.get('case') or '') for item in items}):
        count, mismatches, _, tail = comparator(fixture, group, case, kind.checker)
        group = f'{group}/{case}' if case else group
        print(f'{prefix}: 変異の前の {group}: {count} 件・不一致 {mismatches} 件', flush=True)
        if count == 0 or mismatches:
            problems.append(f'変異の前の比較器が {group} で合格しない(件数 {count}・不一致 {mismatches}): {tail}')
    if problems:
        for problem in problems:
            print(f'{prefix}: 不合格: {problem}', file=sys.stderr)
        return 1
    base = Path(tempfile.mkdtemp(prefix='r4x4-mutation-', dir=os.environ.get('R4X4_WORK')))
    try:
        copy = copy_native(base)
        target = base / 'target'
        for item in items:
            path = copy / item['file']
            original = path.read_text(encoding='utf-8')
            if original.count(item['old']) != 1:
                problems.append(f'{item["name"]}: 字面がちょうど 1 か所に無い(変異を直す)')
                continue
            path.write_text(original.replace(item['old'], item['new']), encoding='utf-8')
            try:
                mutant = build(copy, target)
                count, mismatches, real, _ = comparator(mutant, item['group'], item.get('case'), kind.checker)
            finally:
                path.write_text(original, encoding='utf-8')
            print(f'{prefix} {item["name"]}: {item["group"]} の {count} 件のうち不一致 {mismatches} 件・うち結果の違い {real} 件({item["about"]})',
                  flush=True)
            problem = survived(item['name'], mismatches, real)
            if problem:
                problems.append(problem)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    for problem in problems:
        print(f'{prefix}: 不合格: {problem}', file=sys.stderr)
    if problems:
        print(f'{prefix}: 不合格: {len(problems)} 件')
        return 1
    print(f'{prefix}: 合格: {len(items)} 件の変異の全部で比較器が不合格になった')
    return 0


if __name__ == '__main__':
    sys.exit(main())
