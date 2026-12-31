#!/usr/bin/env python3
"""コマンドをまたいで使う Rust の部品へ、変異(わざと入れる不具合)を 1 つずつ当て、使うコマンドの側の全部が見つけることを
確かめる(#615)。CI では流さない。実装担当が手元で流し、結果を Issue に記録する。

変異は `shared_mutations/<種類>.json`。種類ごとに要る側(`KINDS`)は、1 つの変異ごとに、次のどれか 1 つに必ず書く。
- `sides`: その側の検査。`test`(名前で選ぶ単体テスト)か `compare`(比較器と、その絞り込み)のどちらか。
- `exceptions`: 比較器では起こせない側。理由と、代わりの単体テストを書く。テストは同じように流して確かめる。
- `not_used`: 変えた所を通らない側と、その理由。何も流さない。

検出に数える物:
- 単体テストは、選んだ名前の全部が流れて、1 つ以上が FAILED になったとき。
- 比較器は、旧版との不一致の行が 1 件以上あるとき。時間切れ・比較器の例外・準備の失敗・旧版の側の失敗・Rust の異常終了は
  数えない(`Tool` の `good` と `bad`)。
- どちらでもない終わり方(組めない・流れたテストが 0 件・結果の行が無い)は、見逃しと同じく不合格にする。
変異を当てない実行物で、流す検査の全部が合格することを先に確かめる。要る実行物は、コピーの中で自分で組む。

使い方(リポジトリ直下。cargo 1.99.1・Python 3.10 系・root 以外。ほかに要る物は、使う比較器と同じ):
  python3 -B native/ci/shared_mutations.py --python <本家 CPython 3.10.11 の絶対パス>
    [--only <種類か、id の頭>[,…]] [--shard <K>/<N>] [--target <ビルドの置き場>]
  python3 -B native/ci/shared_mutations.py --list | --check    (組まない。--check は、一覧の形と字面だけを確かめる)
`--python` には PyYAML 6.0.3 が要る。Linux では pidfd も要る(R4V の比較器のため。作り方は docs/testing.md の「R4Qの比較」)。
S3D の側を流すときは、PATH に git-lfs も要る。
選び方・組分け・コピーの決まりは、共通の部品 agent_mutations.py に書いてある。コピーを置くフォルダは SHARED_MUTATION_WORK で変えられる。
"""
import argparse
import collections
import dataclasses
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_mutations as shared  # noqa: E402
from check_review_guard_mutations import why_not  # noqa: E402

HERE = Path(__file__).resolve().parent
MUTATIONS = HERE / 'shared_mutations'
PREFIX = '共通の部品の変異'
KINDS = {
    'listing': ('s2e', 'r4k', 'r4v'),
    'secret': ('common', 's3d', 'r4k', 'r4m', 'r4d4'),
    'args': ('s2e', 'r4h', 'r4v', 'r4m'),
    'spawn': ('r4g', 'r4j', 'r4n', 'r4m', 'r4v'),
}
PACKAGES = ('dev-workflow-core', 'dev-workflow-platform', 'dev-workflow-cli')
BUILD_LIMIT, TEST_LIMIT, COMPARE_LIMIT = 1800, 900, 1500   # 秒
CRASH = r'(?:101|134|-6|-11)(?![0-9])'   # panic と abort と SIGSEGV
SLOW = r'時間切れ(?:になった|です|\(|$)|秒で終わらない|timeout=True'
# 文の頭に在る例外の型名(`型名: 文` と `型名(…)`。モジュール名付きも)。どの比較器でも数えない。出力の中の名前は見ない。
EXCEPTION = r'(?:\w+\.)*(?:TimeoutExpired|StopIteration|SystemExit|KeyboardInterrupt|\w*(?:Error|Exception))(?=[:(]|\s*$)'
EXE = object()   # 引数の並びの中で、組んだ実行物のパスに替える所
PYTHON = object()


@dataclasses.dataclass(frozen=True)
class Tool:
    """比較器 1 つの、起動の形と、結果の読み方。"""

    side: str
    target: tuple          # 組む物: ('--example' か '--test', 名前)
    argv: tuple
    flags: frozenset       # 絞り込みに使える旗
    passed: tuple          # 合格の (終了値, 件数を取り出す正規表現)
    failed: str            # 終わりまで流れて不合格になったときに必ず在る行
    rows: str              # 不一致の行。(件の名前, 文)
    good: str              # 旧版との不一致と数える文
    bad: str               # この文が在る件は数えない
    env: tuple = ()
    wrap: str = ''         # 正しい不一致の文にも付く前置き(例外の型名を見る前に外す)
    repeat: bool = False   # 同じ旗を何回でも書けるか(書けない物は、後の値だけが効くので拒む)


# この 2 つは、準備の失敗も時間切れも同じ行に出す。だから、旧版と比べた結果だと分かり、終了値が同じか文に出る形だけを数える。
# 機密の値が出たことを知らせる 3 つの文は、どの終わり方でも本物の検出なので数える。次は数えない。
# - 旧版の側だけの文: 旧版が固定の期待と違う・旧版が止まっていないなど。Rust の変異では起きない。
# - 比較器と準備の失敗: 包みの記録・差し込み・起動の組み立て・index や pack の読み取りの失敗。
# - 時間切れ: 混んだ機械でも起きる。
# - 終了値を見る前に出て、文にも終了値が無い文: SIGCHLD の扱い・認めた文字コードの差の形・起動の後に調べた値・作業ツリーから開いた物・残った index。異常終了でも出る。
# 「機密の値が」「伏せる値が」「出してはいけない値が」「直接の起動の結果が」は、旧版の側を調べたときも同じ形で、文から側が分からない。
# それでも数えるのは、変異を入れる前に同じ件が合格したと確かめてあり(旧版は変異で変わらない)、違いは Rust の側だけに出るため。
GUARD = dict(flags=frozenset({'--groups', '--only'}), passed=(2, r'部分実行\(合格に数えない\): (\d+) 件・不一致 0 件・未実施 0 件'),
             failed=r'部分実行\(合格に数えない\): \d+ 件・不一致 [1-9]\d* 件・未実施 0 件',
             good=r'^旧 \(.* / Rust \(|(?:終了値|標準出力|標準エラー|書いたファイル): 旧 .* / Rust |木 .*: 旧 .* / Rust |起動の(?: \d+ 番目|数)が違う'
                  r'|止まったときの終了値が違う|差し込みの記録が違う|標準入力の残りが違う|Rust が固定の期待と違う: 終了|Rust の、起動の後に調べた値が固定の期待と違う'
                  r'|Rust の文が|Rust が、出力とファイルを残さずに止まっていない: 終了|Rust の呼出履歴の、|Rust が呼出履歴を出した|Rust が、開いてはいけない名前を開いた'
                  r'|new: .*SIGINT の結果が、認めた種類のどれでもない: 終了|new: SIGINT を送らない起動が、.*ていない: 終了'
                  r'|伏せる値が .* に出た|機密の値が .* に入った|出してはいけない値が、標準出力か標準エラーに出た'
                  r'|直接の起動の結果が、固定の値と違う: 終了|移植していない所の終了値 \S+ で終わった: 旧 |Rust が旧版と一致した',
             bad=rf'{SLOW}|^旧 \(.* / Rust \({CRASH},|終了値[^/]* / Rust {CRASH}|終了 {CRASH}|SIGINT の後に、')
# R4V は、固定の終了値を先に確かめてから、この文を出す。R4M の `merge`・`stage-resolved`・`commit` は、同じ文を終了値の前に出すので、R4M では数えない。
GUARD_V = {**GUARD, 'good': GUARD['good'] + '|Rust が変えたファイルが固定の期待と違う'}
# S3D の、終了値を先に確かめた後の文(両側に同じ検査を当てる文も、上と同じ理由で数える)。機密の本文に触れた文は、どの終わり方でも数える。
S3D_AFTER = (r'|機密本文の読取りが旧版より増えました|Git比較以外から機密本文へアクセスしました|機密本文のhash処理を追加しました|Rust自身が機密本文へアクセスしました|straceに機密本文が記録されました'
             r'|(?:例外後|起動失敗後)に成果物が公開されました|出力故障で成果物を公開しました|作れない出力先に物ができました|公開したファイルの位置または中身が旧版と違います'
             r'|Rustがpython3を起動しました|表で起動しないとした子をRustが起動しました|子の環境が旧版と違います|__CF_USER_TEXT_ENCODINGの有無か値、'
             r'|入口の子実行列または完了が旧版と違います|入口が保留中の信号の後も|helperの後に外部呼出しを続けました|helperの失敗後にファイルを作成・公開しました|一時領域が片付けられていません'
             r'|Rustの診断が起動場所の表の形ではありません|review-guardの旧新版の集合/拒否が一致しません|基準側blobの読取りを8000 byteで打ち切っていません'
             r'|profile自身が機密除外されました|未承認でprofileを読みました|差替え後の本文がpatchにありません|物理の場所へ書いていません'
             r'|python3があるとき`_`がpython3の解決パスではありません|python3が無いときに`_`を渡しました')
# S3D の、終了値が出る文。旧版が期待どおりで、Rust だけが違う形に絞る。
# 「固定の…と一致しません」は、旧版を調べたときも同じ文になる。上と同じ理由で数える。「実環境の旧停止契約と終了値が違います」も側が出ない。
# こちらは実環境の数件だけの文で、外しても検出をほとんど失わないので、数えない。
S3D_EXIT = (r'|出力故障の固定終了値が違います: Rust 期待=|起動時fdの固定終了値が旧新版と一致しません: 期待=(?P<fd>-?\d+) 旧版=(?P=fd) Rust='
            r'|大小文字に依る失敗の形が想定と違います: 想定=(?P<store>\d+) 旧版=(?P=store) Rust=(?!(?P=store)(?!\d))')
TOOLS = {
    'check_implementer_choice.py': Tool(
        'r4k', ('--example', 'implementer_choice_contract'), ('--fixture', EXE, '-j', '4'), frozenset({'--only'}),
        (3, r'^一部だけの確かめ: (\d+) 件に違いは無い'), r'^不合格: \d+ 件が違う', r'^違い: (?!part-grep-noise-unread-Eiqz-(?:short|1-mib)-exit-0: 残ったファイル )(\S+): (.*)$',
        # 上で外した行は、旧版の側だけがファイルを変えたときも、Rust の側と同じ字面で出る(旧版も揺れる 2 件)。
        # 件の全部の行が出て、終了値の行も必ず在る。だから、Rust の側の行は終了値が無くても数える(異常終了の件は、bad が件ごと除く)。
        r'が違う.*旧版 .*Rust |旧版.*のに Rust が|^Rust が \[.*\] を起動した|^Rust が、設定の置き場のほかを変えた|^Rustが、狙った起動|^残った道具が旧版より多い: 旧版 '
        r'|^認めた差の Rust の.*と違う\(終了|^認めた差の件なのに、違いが無い|^旧版も揺れる件で、Rust |回目の起動の SIGCHLD の欄が、|^grep の確かめ(?:が、本番の直前に|の起動の形が、本番と違う)'
        r'|^Rust ?の中の grep\(.*(?:の fd 2 が|セッションの中にいない)|^2 つの子の .* の起動の指定が、|^SIGPIPE で落ちた件の最後の起動が', rf'{SLOW}|比較器の中の誤り|^旧版(?!の secret-set が失敗したのに|が external でないのに|も揺れる)|^(?:認めた差の旧版の|揺れると認めた件で、旧版|代わりの grep の答え)|(?:終了値|固定期待の rc) が違う: 旧版 \S+ / Rust {CRASH}|\(終了 {CRASH}', repeat=True),
    'check_review_guard.py': Tool(
        'r4v', ('--example', 'review_guard_contract'), ('--fixture', EXE, '--jobs', '4'), rows=r'^R4V: 不一致: (\S+): (.*)$', **GUARD_V),
    'check_integrate_guard.py': Tool(
        'r4m', ('--example', 'integrate_guard_contract'), ('--fixture', EXE, '--jobs', '4'), rows=r'^R4M: 不一致: (\S+): (.*)$', **GUARD),
    # S3D の returncode の文と、R4N の呼出し・送り先の文は、終了値を出さない。異常終了と見分けられないので、数えない。
    'check_diff_snapshot.py': Tool(
        's3d', ('--example', 'diff_snapshot_contract'), (), frozenset({'--only'}),
        (0, r'^外部比較: 成功 \d+ / 追加 (\d+) /'), r'^S3D比較失敗: \d+ 群が失敗しました', r'^S3D比較失敗\(群 (\S+)\): (.*)$',
        r'が旧版と一致しません|固定の(?:終了値|stdout|stderr)と一致しません|機密markerが|patchが機密の基準本文を変更しました|patchの公開本文が一致しません'
        r'|和集合で除外したpatchを基準へ適用できません' + S3D_AFTER + S3D_EXIT,
        rf'{SLOW}|actual={CRASH}|(?:実際|Rust)=(?:{CRASH}|-9(?![0-9]))|returncodeが旧版と一致しません|起動時fdの固定終了値が旧版と|監査の検出ではなく',
        (('DEV_WORKFLOW_TEST_DIFF_SNAPSHOT_BINARY', EXE),), wrap=rf'AssertionError: (?:(?!{EXCEPTION})\S+: )?'),
    'check_diagnostic_plan.py': Tool(
        'r4d4', ('--test', 'diagnostic_plan'), ('--native', EXE), frozenset({'--only'}),
        (0, r'^R4D-4 の一部だけを流した: (\d+) 件・不一致 0 件'), r'^R4D-4 の一部だけを流した: \d+ 件・不一致 [1-9]', r'^不一致 (\S+):\n((?:  .*\n)+)',
        r'^  (?:結果|Rust: |Rust の安全の性質)', rf'{SLOW}|流せなかった|駆動役が失敗した|^  旧版: |旧版の安全の性質|プロセスが残った: .*時間切れ|でない: .*time-limit|exit: 旧版 \S+ / Rust {CRASH}'
        rf'|入口の終了値が \S+ でない: {CRASH}|"exit": {CRASH}'),
    'check_r4j.py': Tool(
        'r4j', ('--test', 'issue_body'), ('--fixture', EXE), frozenset({'--only'}),
        (0, r'^R4J の比較: 合格 (\d+) 件\(一致 [1-9]'), r'^R4J の比較: 不合格 \d+ 件', r'^不一致 (\S+): (.*)$',
        # 不一致の 1 行目だけを読む。終了値の違いが在れば、それが 1 行目になる。
        r'が違う|の標準エラーが、呼出履歴の|終わった後に子が残った\(旧版 \[\]|子が残る件で子が残らなかった\(旧版 \[[^\]]|終了値 -?\d+\(期待|標準出力がある: |子を起動した: ',
        rf'{SLOW}|上限 \S+ 秒|上限が比べる所の前に切れた|効かない|比較器の|legacy の|/legacy: |終了値.*Rust {CRASH}|終了値 {CRASH}\(期待', (('R4J_PYTHON', PYTHON),),
        wrap=rf'(?!{EXCEPTION})\S+: ', repeat=True),
    'check_r4n.py': Tool(
        'r4n', ('--example', 'publish_guard_contract'), ('--binary', EXE, '--old-python', PYTHON), frozenset({'--only'}),
        (0, r'^R4N: 合格\(--only \S+・(\d+) 件・'), r'^R4N: 不合格: ', r'^R4N: 不合格: ([^\s:/]+)(?:/rust)?: ?(.*)$',
        r'(?:終了値|標準出力|標準エラー|標準エラーの最初と最後の行|偽の道具の呼出し|残る物|作業ツリーの設定) ?が違う|Rust は待たずに終わった|固定期待と違う'
        # 標準入力の文は、終了値を見ない件でも出る。0 件は、gh に届く前の異常終了でも起きるので、届いて中身が違ったときだけを数える。
        r'|Rust の残り方|測り直したRustの .*残り方|gh の引数が違う|標準入力が本文と違う\([1-9]|成功の結果でない: |SIGINT による終わりでない\(終了値 '
        r'|標準出力が空でない: |標準エラーが(?:、測り直してよい形でない|「[^」]*」の形\()',
        rf'{SLOW}|終了値が違う\(旧版 \S+・Rust {CRASH}|終了値 {CRASH}\(期待|成功の結果でない: {CRASH}|終わりでない\(終了値 {CRASH}|(?:の ref|回数|の呼出し)が期待と違う|測り直した旧版の|gh を起動した|gh の呼出しが、作成'),
}


# ---- 一覧 ----

def expect(right, where, text):
    if not right:
        raise SystemExit(f'{PREFIX}: {where}: {text}')


def check_test(where, test):
    """単体テストの書き方を確かめる。"""
    expect(isinstance(test, dict) and set(test) - {'example', 'target'} == {'package', 'names'} and test['package'] in PACKAGES, where, 'test の欄が決まりと違う')
    expect(not (test.get('example') and test.get('target')), where, 'example と target の両方がある')
    expect(isinstance(test['names'], list) and test['names'] and len(set(test['names'])) == len(test['names'])
           and all(isinstance(name, str) and re.fullmatch(r'[\w:]+', name) for name in test['names']), where, 'names が、重なりの無い名前の並びでない')


def check_side(where, side, how):
    """1 つの側の確かめ方の書き方を確かめる。"""
    expect(isinstance(how, dict) and set(how) in ({'test'}, {'compare'}), where, 'test か compare のどちらか 1 つを書く')
    if 'test' in how:
        return check_test(where, how['test'])
    data = how['compare']
    expect(isinstance(data, dict) and set(data) == {'tool', 'select'} and data['tool'] in TOOLS and TOOLS[data['tool']].side == side, where, '比較器が、この側の物でない')
    select = data['select']
    expect(isinstance(select, list) and select and len(select) % 2 == 0 and all(isinstance(word, str) and word for word in select)
           and set(select[::2]) <= TOOLS[data['tool']].flags and (TOOLS[data['tool']].repeat or len(set(select[::2])) == len(select[::2])), where,
           'select は、使える旗と値の組を並べる(1 回しか効かない旗は 1 回だけ)')


def load(folder=MUTATIONS, root=shared.ROOT):
    """一覧を読み、形と、要る側の全部が書いてあることと、字面がソースにちょうど 1 か所在ることを確かめる。

    戻り値の 1 件は、共通の部品が使う `name`(id と同じ)と、流す検査 `checks`(側 → 確かめ方)を足した物。
    """
    items, seen = [], set()
    for path in sorted(folder.glob('*.json')):
        expect(path.stem in KINDS, path.name, f'種類の名前でない(決まった名前: {sorted(KINDS)})')
        data = json.loads(path.read_text(encoding='utf-8'))
        expect(set(data) <= {'mutations', 'exceptions'} and data.get('mutations'), path.name, 'mutations が無いか、知らない欄がある')
        exceptions = {}
        for row in data.get('exceptions', []):
            where = f'{path.name} の例外 {row.get("id")}/{row.get("side")}'
            expect(set(row) == {'id', 'side', 'why', 'test'} and row['why'], where, '欄が決まりと違うか、理由が無い')
            check_test(where, row['test'])
            expect((row['id'], row['side']) not in exceptions, where, '重なっている')
            exceptions[row['id'], row['side']] = {'test': row['test']}
        for row in data['mutations']:
            where = f'{path.name} の {row.get("id")}'
            expect(set(row) - {'not_used'} == {'id', 'file', 'old', 'new', 'why', 'sides'} and row['why'], where, '欄が決まりと違うか、理由が無い')
            expect(re.fullmatch(rf'{path.stem}(-[a-z0-9]+)+', row['id']) and row['id'] not in seen, where, 'id が <種類>-<短い名> でないか、重なっている')
            seen.add(row['id'])
            expect(row['old'] and row['old'] != row['new'], where, 'old が空か、new と同じ')
            for side, how in row['sides'].items():
                check_side(f'{where}/{side}', side, how)
            replaced = {side: how for (name, side), how in exceptions.items() if name == row['id']}
            unused = row.get('not_used', {})
            expect(all(isinstance(why, str) and why for why in unused.values()), where, 'not_used に理由が無い')
            written = collections.Counter([*row['sides'], *replaced, *unused])
            expect(written == collections.Counter(KINDS[path.stem]), where, f'要る側 {KINDS[path.stem]} を、1 回ずつ書く(今は {dict(written)})')
            checks = {side: {**row['sides'], **replaced}[side] for side in KINDS[path.stem] if side not in unused}
            expect(checks, where, '確かめる側が無い')
            source = root / row['file']
            expect(source.is_file() and source.read_text(encoding='utf-8').count(row['old']) == 1, where, '字面が、ソースにちょうど 1 か所に無い')
            items.append({**row, 'name': row['id'], 'checks': checks})
        lost = {name for name, _ in exceptions} - {row['id'] for row in data['mutations']}
        expect(not lost, path.name, f'変異の無い例外がある: {sorted(lost)}')
    expect(items, folder, '変異が無い')
    return items


# ---- 起動 ----

def run(argv, limit, **options):
    """子を自分の群で動かし、(終了値, 出力) を返す。上限に当たったら、群ごと止めて誤りにする。"""
    child = subprocess.Popen([str(word) for word in argv], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True, **options)
    try:
        out = child.communicate(timeout=limit)[0]
    except BaseException as error:
        # 比較器には、自分の一時フォルダと子を片付ける時間を渡す。
        for number, wait in ((signal.SIGTERM, 30), (signal.SIGKILL, 30)):
            try:
                os.killpg(child.pid, number)
                child.communicate(timeout=wait)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                continue
            break
        if isinstance(error, subprocess.TimeoutExpired):
            raise AssertionError(f'{limit} 秒の上限に当たった(検出に数えない): {argv[0]}') from None
        raise
    return child.returncode, out.decode(errors='replace')


def test_target(test):
    for key, flag in (('example', '--example'), ('target', '--test')):
        if test.get(key):
            return [flag, test[key]]
    return ['--lib']


def read_tests(names, code, text):
    """単体テストの結果。落ちた名前の並びを返す(空なら全部通った)。選んだ名前の全部が流れていなければ誤り。"""
    found = dict(re.findall(r'^test (\S+)(?: - should panic)? \.\.\. (ok|FAILED)$', text, re.M))
    total = re.search(r'^test result: (?:ok|FAILED)\. (\d+) passed; (\d+) failed;', text, re.M)
    if set(found) != set(names) or not total or sum(map(int, total.groups())) != len(names):
        raise AssertionError(f'選んだ単体テストの全部が流れていない(流れた物 {sorted(found)}): {text[-1500:]}')
    failed = sorted(name for name, result in found.items() if result == 'FAILED')
    if bool(failed) != bool(code) or len(failed) != int(total.group(2)):
        raise AssertionError(f'単体テストの終了値 {code} と結果が合わない: {text[-1500:]}')
    return failed


def thrown(tool, message):
    """比べた結果ではなく、比較器の中で起きた例外の文か。どの比較器の行も、ここで見る。"""
    text = message.strip()
    while tool.wrap and (head := re.match(tool.wrap, text)):
        text = text[head.end():]
    return re.match(EXCEPTION, text)


def read_compare(name, code, text):
    """比較器の結果。旧版との不一致と数える文の並びを返す(空なら合格)。どちらとも読めなければ誤り。"""
    tool = TOOLS[name]
    count = re.search(tool.passed[1], text, re.M)
    if code == tool.passed[0] and count and int(count.group(1)):
        return []
    cases = collections.defaultdict(list)
    for case, message in re.findall(tool.rows, text, re.M):
        cases[case].append(message)
    counted = []
    for case, messages in cases.items():
        refused = any(thrown(tool, message) or re.search(tool.bad, message, re.M) or name in ('check_review_guard.py', 'check_integrate_guard.py') and why_not(message, {}) for message in messages)
        good = [message for message in messages if re.search(tool.good, message, re.M)]
        if good and not refused:
            counted.append(f'{case}: {good[0].strip()}'.replace('\n', '⏎'))
    if code != 1 or not re.search(tool.failed, text, re.M) or not counted:
        raise AssertionError(f'比較器が、合格とも、旧版との不一致とも読めない終わり方をした(終了 {code}・数えない件 {len(cases) - len(counted)}): {text[-1500:]}')
    return counted


class Bench:
    """コピーの中で実行物を組み、検査を流す。"""

    def __init__(self, space, python):
        self.space, self.python = space, python
        # 比較器と、旧版の補助が PATH から起動する python3 を、渡された Python にそろえる。
        self.env = {**os.environ, 'PATH': f'{Path(python).parent}{os.pathsep}{os.environ["PATH"]}', 'PYTHONDONTWRITEBYTECODE': '1'}
        # 最適化なしでは、深い入れ子の件が変異と関係なく落ちるので、軽い最適化を付ける。
        self.cargo_env = {**self.env, 'CARGO_TARGET_DIR': str(space.target), 'CARGO_PROFILE_DEV_OPT_LEVEL': '1', 'CARGO_TERM_COLOR': 'never'}
        self.built = {}

    def cargo(self, limit, *words):
        return run(['cargo', '+1.99.1', *words], limit, cwd=self.space.copy / 'native', env=self.cargo_env)

    def build(self, checks):
        """検査に要る実行物とテストを組む。組めなければ誤り(変異の検出に数えない)。"""
        targets = sorted({TOOLS[how['compare']['tool']].target for how in checks if 'compare' in how})
        self.built = {}
        if targets:
            code, text = self.cargo(BUILD_LIMIT, 'build', '--locked', '--offline', '-j4', '--message-format=json-render-diagnostics', '-p', 'dev-workflow-cli',
                                    *(word for target in targets for word in target))
            for line in text.splitlines():
                if line.startswith('{') and (data := json.loads(line)).get('executable'):
                    self.built[data['target']['name']] = data['executable']
            if code or {name for _, name in targets} - set(self.built):
                raise AssertionError(f'組めない: {text[-2000:]}')
        for test in {json.dumps([how['test']['package'], *test_target(how['test'])]) for how in checks if 'test' in how}:
            package, *target = json.loads(test)
            code, text = self.cargo(BUILD_LIMIT, 'test', '--locked', '--offline', '-j4', '--no-run', '-p', package, *target)
            if code:
                raise AssertionError(f'単体テストを組めない: {text[-2000:]}')

    def check(self, how):
        """1 つの検査を流し、見つけた違いの並びを返す(空なら合格)。"""
        if 'test' in how:
            test = how['test']
            code, text = self.cargo(TEST_LIMIT, 'test', '--locked', '--offline', '-j4', '-p', test['package'], *test_target(test), '--', '--exact', *test['names'])
            return read_tests(test['names'], code, text)
        name, tool = how['compare']['tool'], TOOLS[how['compare']['tool']]

        def fill(word):
            return self.built[tool.target[1]] if word is EXE else self.python if word is PYTHON else word
        code, text = run([self.python, '-B', HERE / name, *map(fill, tool.argv), *how['compare']['select']], COMPARE_LIMIT, cwd=shared.ROOT,
                         env={**self.env, **{key: fill(value) for key, value in tool.env}})
        return read_compare(name, code, text)


def label(how):
    if 'test' in how:
        return f'{how["test"]["package"]} の単体テスト {"・".join(how["test"]["names"])}'
    return f'{how["compare"]["tool"]} {" ".join(how["compare"]["select"])}'


def before(bench, items):
    """変異を当てない実行物で、流す検査の全部が合格することを確かめる。"""
    checks = [json.loads(text) for text in sorted({json.dumps(how, ensure_ascii=False, sort_keys=True) for item in items for how in item['checks'].values()})]
    problems = []
    try:
        bench.build(checks)
    except AssertionError as error:
        return [f'変異の前: {error}']
    for how in checks:
        try:
            found = bench.check(how)
        except AssertionError as error:
            found = [str(error)]
        print(f'{PREFIX}: 変異の前の {label(how)}: {"不合格" if found else "合格"}', flush=True)
        problems += [f'変異の前の {label(how)} が合格しない: {found[0]}'] if found else []
    return problems


def check(bench, item):
    """1 つの変異を当てて、書いてある側の全部で確かめる。問題の一覧を返す。"""
    problems = []
    with bench.space.mutated(item):
        bench.build(list(item['checks'].values()))
        for side, how in item['checks'].items():
            head = f'{item["name"]}({side})'
            try:
                found = bench.check(how)
            except AssertionError as error:
                problems.append(f'{head}: 確かめられない: {error}')
                print(f'{PREFIX} {head}: 確かめられない: {error}'.replace('\n', '⏎')[:600], flush=True)
                continue
            if not found:
                problems.append(f'{head}: {label(how)} が落ちない(生き残った)')
            print(f'{PREFIX} {head}: {"見つけた" if found else "生き残った"}: {(found or [label(how)])[0][:200]}({item["why"]})', flush=True)
    return problems


def python_path(text):
    path = Path(text or '')
    if not path.is_absolute() or not os.access(path, os.X_OK):
        raise SystemExit('--python は、本家 CPython 3.10.11 の絶対パスで指定してください')
    code, text = run([path, '-c', 'import os, sys, yaml; print(sys.version.split()[0], yaml.__version__, sys.platform != "linux" or hasattr(os, "pidfd_open"))'], 60)
    if code or text.split() != ['3.10.11', '6.0.3', 'True']:
        raise SystemExit(f'--python は、PyYAML 6.0.3 の入った CPython 3.10.11(Linux では pidfd のある物)にしてください: {text[-300:]}')
    return str(path)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--python')
    parser.add_argument('--list', action='store_true')
    parser.add_argument('--check', action='store_true')
    shared.add_options(parser)
    args = parser.parse_args(argv)
    listed = load()
    items = shared.select(listed, args.only, args.shard)
    if args.list:
        for item in items:
            for side, how in item['checks'].items():
                print(f'{item["name"]}\t{side}\t{"例外" if side not in item["sides"] else "-"}\t{label(how)}\t{item["why"]}')
            for side, why in item.get('not_used', {}).items():
                print(f'{item["name"]}\t{side}\t通らない\t-\t{why}')
        return 0
    if args.check:
        print(f'{PREFIX}: 一覧の確かめだけ(合格に数えない): {len(items)} 件')
        return shared.PARTIAL_EXIT
    shared.check_host()
    python = python_path(args.python)
    with shared.Workspace(os.environ.get('SHARED_MUTATION_WORK'), args.target) as space:
        # コピーは元の更新時刻のままなので、使い回した置き場では、前の回の最後の変異を組んだ物を cargo が新しいと見なす。
        for path in (space.copy / 'native').rglob('*.rs'):
            os.utime(path)
        bench = Bench(space, python)
        problems = before(bench, items)
        for item in items if not problems else ():
            try:
                problems += check(bench, item)
            except AssertionError as error:
                print(f'{PREFIX} {item["name"]}: 確かめられない: {error}'.replace('\n', '⏎')[:600], flush=True)
                problems.append(f'{item["name"]}: {error}')
    return shared.finish(PREFIX, problems, len(items), len(listed), args.only is not None or args.shard is not None, '使う側の全部が見つけた')


if __name__ == '__main__':
    sys.exit(main())
