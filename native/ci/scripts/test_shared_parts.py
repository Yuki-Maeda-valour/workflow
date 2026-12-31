"""コマンドをまたいで使う Rust の部品(#615)の検査。Cargo も比較器も起動しない。

- 写しが戻らない: まとめた処理の定義が、決めたファイルにだけ、1 か所ずつ在る(`DEFINITIONS`。まとめる物が増えたら 1 行足す)。
- 変異の一覧: 字面がソースにちょうど 1 か所在り、要る側の全部が書いてあり、選んだ単体テストが在る。
- 変異の道具(shared_mutations.py): 時間切れ・例外・組めないこと・流れたテストが 0 件のことを、検出に数えない。
"""
import contextlib
import io
import json
from pathlib import Path
import re
import signal
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import shared_mutations as tool  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
CRATES = ROOT / 'native/crates'
PLATFORM = 'platform/src/'
# 引数の解析の本体(サブコマンドを持つ旧 `argparse` の再現)。
SUBCOMMAND_ARGS = 'cli/src/commands/environment_guard/subcommand_args.rs'
# 旧 Python の `subprocess.run` の再現の本体(子の起動・待ち・止め方)。
PROCESS = PLATFORM + 'r4g/process.rs'
UNION = 'core/src/s3d_profile/union.rs'
# 機密指定の写しのうち、S3D に今は残す物(寄せるのは設計の Phase 5。`ls-tree` の読み取りは、そのときに決める)。
S3D_SECRET = 'cli/src/commands/diff_snapshot/secret_profiles.rs'
# 種類ごとの、写しを探すフォルダ。書かない種類は platform/src だけ。
FOLDERS = {'args': ('cli/src',), 'secret': ('core/src', 'cli/src'), 'spawn': ('platform/src', 'cli/src')}

# (種類, 何か, 定義の字面の正規表現, 在ってよいファイル〈1 つにつき 1 か所〉)。コメントの行は見ない。
DEFINITIONS = (
    ('listing', '一覧の型', r'\bstruct Listing\b', (PLATFORM + 'listing.rs',)),
    ('listing', '開いてすぐ 1 件ずつ渡す薄い関数', r'\bfn scan_dir\b', (PLATFORM + 'environment_guard.rs',)),
    # listing.rs のほかは、まとめずに残した別の処理(理由は #615 の設計)。
    ('listing', '一覧の失敗の種類', r'\benum ScanError<', (PLATFORM + 'listing.rs', PLATFORM + 'r4g/fs.rs')),
    ('listing', 'fd から一覧を開く所', r'(?<!Raw)\bDir::new\((?!")', tuple(PLATFORM + name for name in (
        'listing.rs', 'diagnostic.rs', 'implement_agent.rs', 'implement_guard.rs', 'loop_state.rs', 'r4e.rs', 'r4g/fs.rs'))),
    # 子の起動。R4J と R4N は r4g/process.rs の薄い包み。ほかのファイルは、まとめずに残した別の処理(理由は #615 の設計)。
    ('spawn', 'fork から exec の報告を読むまで', r'\bfn fork_exec\b', (PROCESS,)),
    ('spawn', 'fork の後の子の本体', r'\bunsafe fn child_main\b', (PROCESS, *(PLATFORM + name for name in ('diagnostic_process.rs', 'environment_guard.rs', 'implement_guard.rs')))),
    ('spawn', '期限のある待ち', r'\bfn wait_with_timeout\b', (PROCESS,)),
    ('spawn', '止めて回収する所', r'\bfn kill_and_reap\b', (PROCESS,)),
    ('spawn', '割込みの後の止め方', r'\bfn after_interrupt\b', (PROCESS, PLATFORM + 'review_guard.rs')),
    ('spawn', '割込みの後に待つ秒', r'\bSIGINT_WAIT_SECONDS: f64 =', (PROCESS,)),
    # secret_profiles・implement_agent などの解析は、サブコマンドの無い形や旧 bash の再現という別の処理なので、対象にしない。
    ('args', '名前と値の振り分け', r"if pattern\.contains\(&'-'\)", (SUBCOMMAND_ARGS,)),
    ('args', 'サブコマンドを取った結果の型', r'\bstruct Chosen\b', (SUBCOMMAND_ARGS,)),
    # r4q_python は、まとめずに残した別の再現(#615 の表に無い)。
    ('args', '使い方の行の折り返し', r'line_len \+ 1 \+ length\(part\) > text_width', (SUBCOMMAND_ARGS, 'cli/src/commands/r4q_python/argparse.rs')),
    # S2E と R4H が持っていた形の本体。どこにも戻さない。
    ('args', '各側が持っていた省略の候補', r'\bfn get_option_tuples\b', ()),
    # core の loop_state/mod.rs は、旧 loop-state.py の別の処理(まとめない)。S3D の tracked.rs は、差分の元のファイルの読み取り。
    ('secret', '既定の 3 つ', r'\[\s*"\.env",\s+"\.env\.\*",\s+"\.dev\.vars",?\s*\]', (UNION, S3D_SECRET, 'core/src/loop_state/mod.rs')),
    # 診断の観測と、取り込みの確かめの `is_oid` は、和集合の ref ではない別の値の検査。
    ('secret', 'ref の OID の形', r'\bfn is_oid\b', (UNION, 'cli/src/commands/diagnostic_git/views.rs', 'cli/src/commands/integrate_guard/mod.rs')),
    ('secret', 'object format の長さ', r'b"sha256" => (?:Some\()?64\b', (UNION, S3D_SECRET)),
    ('secret', 'commit の中の profile の問い合わせ', r'b?"ls-tree", b?"-z"', (UNION, S3D_SECRET, 'cli/src/commands/diff_snapshot/tracked.rs')),
    ('secret', '重なりを除いて足す処理', r'\bseen\s*\.insert\(value\.clone\(\)\)', (UNION, S3D_SECRET)),
)


def places(pattern, crates=CRATES, folder='platform/src'):
    """字面が在るファイルの並び(2 か所在れば 2 回)。"""
    found = []
    for path in sorted((crates / folder).rglob('*.rs')):
        code = re.sub(r'^\s*//.*$', '', path.read_text(encoding='utf-8'), flags=re.M)
        found += [str(path.relative_to(crates))] * len(re.findall(pattern, code))
    return found


class DefinitionTests(unittest.TestCase):
    def test_every_shared_part_is_defined_only_where_it_should_be(self):
        for kind, what, pattern, files in DEFINITIONS:
            with self.subTest(kind=kind, what=what):
                self.assertIn(kind, tool.KINDS)
                self.assertEqual(sorted(files), sorted(place for folder in FOLDERS.get(kind, ('platform/src',)) for place in places(pattern, folder=folder)))

    def test_a_returned_copy_is_found_and_comments_are_not(self):
        pattern = DEFINITIONS[0][2]
        with tempfile.TemporaryDirectory(prefix='shared-parts-') as root:
            crates = Path(root)
            (crates / 'platform/src').mkdir(parents=True)
            (crates / 'platform/src/listing.rs').write_text('/// struct Listing\npub struct Listing<\'fd> {\n')
            self.assertEqual([PLATFORM + 'listing.rs'], places(pattern, crates))
            (crates / 'platform/src/copy.rs').write_text('struct Listing;\n')
            self.assertEqual([PLATFORM + 'copy.rs', PLATFORM + 'listing.rs'], places(pattern, crates))


class ListTests(unittest.TestCase):
    ROW = {'id': 'listing-x', 'file': 'a.rs', 'old': 'left', 'new': 'right', 'why': '理由', 'sides': {
        's2e': {'test': {'package': 'dev-workflow-platform', 'names': ['a::b']}},
        'r4k': {'compare': {'tool': 'check_implementer_choice.py', 'select': ['--only', 'x', '--only', 'y']}}},
        'not_used': {'r4v': '通らない'}}

    def load(self, change=None, source='left', exceptions=()):
        row = json.loads(json.dumps(self.ROW))
        if change:
            change(row)
        with tempfile.TemporaryDirectory(prefix='shared-parts-') as name:
            root = Path(name)
            (root / 'a.rs').write_text(source)
            (root / 'list').mkdir()
            (root / 'list/listing.json').write_text(json.dumps({'mutations': [row], 'exceptions': list(exceptions)}))
            return tool.load(root / 'list', root)

    def test_the_real_lists_are_complete_and_name_existing_tests(self):
        source = '\n'.join(path.read_text(encoding='utf-8') for path in sorted(CRATES.rglob('*.rs')))
        for item in tool.load():
            for side, how in item['checks'].items():
                for name in how.get('test', {}).get('names', ()):
                    with self.subTest(item=item['name'], side=side, test=name):
                        self.assertRegex(source, rf'\bfn {re.escape(name.split("::")[-1])}\(')

    def test_a_wrong_row_stops_the_tool(self):
        self.assertEqual(['s2e', 'r4k'], list(self.load()[0]['checks']))
        test = {'package': 'dev-workflow-core', 'names': ['c::d']}
        spare = {'id': 'listing-x', 'side': 'r4v', 'why': '起こせない', 'test': test}
        self.assertEqual({'test': test}, self.load(lambda row: row.pop('not_used'), exceptions=[spare])[0]['checks']['r4v'])
        compare = self.ROW['sides']['r4k']['compare']
        wrong = {
            '側の書き忘れ': lambda row: row.pop('not_used'),
            '側の重なり': lambda row: row['not_used'].update(s2e='通らない'),
            'ほかの種類の側': lambda row: row['sides'].update(r4n=row['sides']['s2e']),
            '理由の無い not_used': lambda row: row['not_used'].update(r4v=''),
            '知らない欄': lambda row: row.update(note='x'),
            '同じ字面': lambda row: row.update(new='left'),
            '種類と違う id': lambda row: row.update(id='secret-x'),
            'テストの名前が無い': lambda row: row['sides']['s2e']['test'].update(names=[]),
            '違う側の比較器': lambda row: row['sides'].update(s2e={'compare': compare}),
            '使えない旗': lambda row: row['sides']['r4k']['compare'].update(select=['--fixture', 'x']),
            '絞り込みが無い': lambda row: row['sides']['r4k']['compare'].update(select=[]),
            '1 回しか効かない旗の繰り返し': lambda row: (row['not_used'].clear(), row['sides'].update(
                r4v={'compare': {'tool': 'check_review_guard.py', 'select': ['--only', 'x', '--only', 'y']}})),
        }
        for what, change in wrong.items():
            with self.subTest(what), self.assertRaises(SystemExit):
                self.load(change)
        for source in ('', 'left left'):
            with self.subTest(source=source), self.assertRaises(SystemExit):
                self.load(source=source)
        for extra in ([spare], [{**spare, 'id': 'listing-y'}], [{**spare, 'why': ''}]):
            with self.subTest(extra=extra), self.assertRaises(SystemExit):
                self.load(exceptions=extra)


class ReadingTests(unittest.TestCase):
    """検査の出力の読み方。"""

    # 比較器ごとの (合格の出力, 不一致の出力の形, 数える文, 数えない文の並び)。
    GUARD = ('{0}: 部分実行(合格に数えない): 3 件・不一致 0 件・未実施 0 件・1.0 秒\n',
             '{0}: 不一致: E-x: %s\n{0}: 部分実行(合格に数えない): 3 件・不一致 1 件・未実施 0 件・1.0 秒\n',
             "終了値: 旧 0 / Rust 1", ['rust が 60 秒で時間切れになった', 'KeyError: x', "終了値: 旧 0 / Rust 101", '1 回目の起動で、旧版の結果が固定の期待と違う: x'])
    SAMPLES = {
        'check_implementer_choice.py': (
            '群: config 3 件(1 秒)\n一部だけの確かめ: 3 件に違いは無い(合格ではない)\n', '違い: config-x: %s\n不合格: 1 件が違う(流した件 3): config-x\n',
            '終了値 が違う: 旧版 0 / Rust 20', ['30 秒で終わらない(new)', '比較器の中の誤り: KeyError: x', '終了値 が違う: 旧版 0 / Rust 101',
                                      '旧版の終了値が、手で書いた期待 0 と違う(実際は 1・b\'\')']),
        'check_review_guard.py': tuple(part.replace('{0}', 'R4V') if isinstance(part, str) else part for part in GUARD),
        'check_integrate_guard.py': tuple(part.replace('{0}', 'R4M') if isinstance(part, str) else part for part in GUARD),
        'check_diff_snapshot.py': (
            '外部比較: 成功 0 / 追加 3 / 旧assertion 0 / x\n型検査は別実行: 入力 1 / 旧assertion 1\n',
            'S3D比較失敗(群 profile): AssertionError: x: AssertionError: %s\nS3D比較失敗: 1 群が失敗しました: profile\n',
            'Markdownが旧版と一致しません', ['比較対象が時間切れです', '固定の終了値と一致しません: expected=0 actual=-9 timeout=True stderr',
                                   '固定の終了値と一致しません: expected=0 actual=101 timeout=False stderr', '再帰境界の生成byteが固定値と違います']),
        'check_diagnostic_plan.py': (
            'R4D-4 の一部だけを流した: 3 件・不一致 0 件・1.0 秒\n', '不一致 x-y:\n  %s\nR4D-4 の組 a: 3 件\nR4D-4 の一部だけを流した: 3 件・不一致 1 件・1.0 秒\n',
            '結果.ops[0].globs: 旧版 a / Rust b', ['流せなかった: OSError: x', 'Rust: 駆動役が失敗した: 101', 'Rust の安全の性質: 時間切れ', '結果.ops[0].ok.exit: 旧版 0 / Rust 101', '旧版の安全の性質: x']),
        'check_r4j.py': (
            '群 a: 3 件\nR4J の比較: 合格 3 件(一致 3・不一致 0・未実施 0・記録だけ 0)・1.0 秒\n',
            '不一致 pre-1: pre-1: %s\n入力: 引数 []\nR4J の比較: 不合格 3 件(一致 2・不一致 1・未実施 0・記録だけ 0)・1.0 秒\n',
            '終了値(負は信号) が違う: 旧版 0 / Rust 1', ['比較器の例外 KeyError: x', '終了値(負は信号) が違う: 旧版 0 / Rust -6', '3 回とも、上限が比べる所の前に切れた']),
        'check_r4n.py': (
            'R4N: 名前空間\nR4N: 合格(--only push-1・1 件・3.0 秒)\n', 'R4N: 不合格: push-1: %s\n', '終了値が違う(旧版 0・Rust 1)',
            ['終了値が違う(旧版 0・Rust 101)', '偽の git が待ちに入らない']),
    }

    def test_only_a_difference_from_the_old_version_counts(self):
        self.assertEqual(set(tool.TOOLS), set(self.SAMPLES))
        for name, (passed, form, counted, refused) in self.SAMPLES.items():
            code = tool.TOOLS[name].passed[0]
            with self.subTest(name):
                self.assertEqual([], tool.read_compare(name, code, passed))
                self.assertEqual(1, len(tool.read_compare(name, 1, form % counted)))
                # 合格の行があっても終了値が違う・何も出ない・件数が 0 は、どちらにも数えない。
                for ending, text in ((1, passed), (code, passed.replace('3', '0').replace('・1 件・', '・0 件・')), (code, ''), (1, ''), (-9, form % counted)):
                    with self.assertRaises(AssertionError):
                        tool.read_compare(name, ending, text)
                for message in refused:
                    with self.subTest(message=message), self.assertRaises(AssertionError):
                        tool.read_compare(name, 1, form % message)
        with self.assertRaises(AssertionError):
            tool.read_compare('check_r4n.py', 1, 'R4N: 不合格: push-1/rust: 60 秒で終わらない\n')

    # 比較器ごとの、終了値を入れる所のある文。ふつうの終了値なら数え、異常終了なら数えない。
    GUARD_EXITS = ("旧 (2, b'', b'usage: x') / Rust (%s, b'', b'')", '止まったときの終了値が違う: 旧 1 / Rust %s・b\'\'', '1 回目: 終了値: 旧 1 / Rust %s; 標準出力: x',
                   "1 回目の起動: Rust が固定の期待と違う: 終了 %s・標準出力 b''", 'Rust が、出力とファイルを残さずに止まっていない: 終了 %s・x',
                   "new: 時点を決めない SIGINT の 2 回目: SIGINT の結果が、認めた種類のどれでもない: 終了 %s・b''",
                   'new: SIGINT を送らない起動が、記録を作っていない: 終了 %s', 'new: SIGINT を送らない起動が、成功していない: 終了 %s',
                   "直接の起動の結果が、固定の値と違う: 終了 %s・最後の行 'x'・期待 2・'y'", '1 回目の起動: 移植していない所の終了値 99 で終わった: 旧 1 / Rust %s')
    EXITS = {
        'check_implementer_choice.py': ('終了値 が違う: 旧版 2 / Rust %s', '固定期待の rc が違う: 旧版 2 / Rust %s',
                                       "認めた差の Rust のrc が期待 2 と違う(終了 %s・b''・b'')", "旧版も揺れる件で、Rust が終了 20・空の標準出力でない(終了 %s・b'x')"),
        'check_review_guard.py': GUARD_EXITS,
        'check_integrate_guard.py': GUARD_EXITS,
        'check_diff_snapshot.py': ('固定の終了値と一致しません: expected=2 actual=%s timeout=False stderr', '出力故障の固定終了値が違います: Rust 期待=2 実際=%s stderr末尾=x',
                                   '起動時fdの固定終了値が旧新版と一致しません: 期待=2 旧版=2 Rust=%s 旧版stderr末尾=x',
                                   '大小文字に依る失敗の形が想定と違います: 想定=2 旧版=2 Rust=%s'),
        'check_diagnostic_plan.py': ("結果.ops[0].ok.exit: 旧版 2 / Rust %s", "Rust: 入口の終了値が 2 でない: %s b''", 'Rust: 操作の結果が ok でない: {"ok": {"exit": %s, "stdout": ""}}'),
        'check_r4j.py': ('終了値(負は信号) が違う: 旧版 2 / Rust %s', 'snapshot-basic/rust: 完了条件 3 に合わない: 終了値 %s(期待 0)・偽の gh の呼出しの順が違う: []', '終了値 %s(期待 2)'),
        'check_r4n.py': ('終了値が違う(旧版 2・Rust %s)', '固定期待と違う: 終了値 %s(期待 2)', "成功の結果でない: %s b'' b''", "SIGINT による終わりでない(終了値 %s)・Rust の標準エラー b''"),
    }

    def test_an_abnormal_exit_is_told_from_an_ordinary_one(self):
        self.assertEqual(set(tool.TOOLS), set(self.EXITS))
        for name, messages in self.EXITS.items():
            form = self.SAMPLES[name][1]
            for message in messages:
                for code in (0, 1, 20):
                    with self.subTest(name, message=message, code=code):
                        self.assertEqual(1, len(tool.read_compare(name, 1, form % (message % code))))
                for code in (101, -6, -11):
                    with self.subTest(name, message=message, code=code), self.assertRaises(AssertionError):
                        tool.read_compare(name, 1, form % (message % code))

    def test_a_difference_seen_after_the_exit_code_counts(self):
        # 終了値の一致を確かめた後に出る文と、どの終わり方でも本物の検出になる機密の文。
        guard = ('伏せる値が checks.json に出た', '1 回目の起動: 機密の値が evidence.json に入った', '1 回目の起動: 出してはいけない値が、標準出力か標準エラーに出た',
                 '1 回目の起動: Rust が旧版と一致した。x の印を外し、ふつうの比べ(same)へ戻す')
        messages = {
            'check_review_guard.py': (*guard, "1 回目の起動: Rust が変えたファイルが固定の期待と違う: ['a']"), 'check_integrate_guard.py': guard,
            'check_implementer_choice.py': ("Rust が ['cat'] を起動した", 'Rust が、設定の置き場のほかを変えた', 'Rustが、狙った起動(3)をしていない', '残った道具が旧版より多い: 旧版 0・Rust 1',
                                            '認めた差の件なのに、違いが無い', "旧版も揺れる件で、Rust の標準エラーが決まった 1 行でない: b''", '2 回目の起動の SIGCHLD の欄が、旧版は無視・Rust は既定でない',
                                            'grep の確かめが、本番の直前にちょうど 1 回でない(確かめ 0・本番 1)', 'grep の確かめの起動の形が、本番と違う', 'Rustの中の grep(1 回目の起動)の fd 2 が、決めた種類 fifo でない: {}',
                                            '2 つの子の pattern の起動の指定が、新しいセッションでない', 'Rust の中の grep(1 回目の起動)が、正規表現の子の新しいセッションの中にいない',
                                            'SIGPIPE で落ちた件の最後の起動が、中の grep -Eiqz でない'),
            'check_diff_snapshot.py': ('機密本文の読取りが旧版より増えました', 'Git比較以外から機密本文へアクセスしました', '機密本文のhash処理を追加しました', 'Rust自身が機密本文へアクセスしました',
                                       'straceに機密本文が記録されました', '例外後に成果物が公開されました', '起動失敗後に成果物が公開されました', '出力故障で成果物を公開しました', '作れない出力先に物ができました',
                                       '公開したファイルの位置または中身が旧版と違います', 'Rustがpython3を起動しました(None)', '表で起動しないとした子をRustが起動しました: cat x', '子の環境が旧版と違います(1 件): x',
                                       '__CF_USER_TEXT_ENCODINGの有無か値、または起動の回数が旧版とRustで違います: x', '入口の子実行列または完了が旧版と違います',
                                       '入口が保留中の信号の後も外部呼出しを続けました', 'helperの後に外部呼出しを続けました', 'helperの失敗後にファイルを作成・公開しました', '一時領域が片付けられていません',
                                       'Rustの診断が起動場所の表の形ではありません', 'review-guardの旧新版の集合/拒否が一致しません', '基準側blobの読取りを8000 byteで打ち切っていません',
                                       'profile自身が機密除外されました', '未承認でprofileを読みました', '差替え後の本文がpatchにありません', 'PWDが別の場所のとき、物理の場所へ書いていません',
                                       "python3があるとき`_`がpython3の解決パスではありません: {None}", "python3が無いときに`_`を渡しました: {'x'}"),
            'check_r4j.py': ('子が残る件で子が残らなかった(旧版 [12]・Rust [])', "標準出力がある: b'x'", "子を起動した: ['gh'] []"),
            'check_r4n.py': ("標準出力が空でない: b'x'・Rust の標準エラー b''", '標準エラーが、測り直してよい形でない(「終了の処理」。x)', '標準エラーが「終了の処理」の形(x)',
                             '測り直したRustの 1 回目の残り方 (1,) が、「ふつう」の旧版の残り方 [] の範囲に無い', 'pr create の標準入力が本文と違う(1 件)'),
        }
        for name, texts in messages.items():
            for text in texts:
                with self.subTest(name, text=text):
                    self.assertEqual(1, len(tool.read_compare(name, 1, self.SAMPLES[name][1] % text)))

    def test_an_exception_in_the_comparer_does_not_count(self):
        # 同じ行に、数える文が入っていても数えない。
        for name, sample in self.SAMPLES.items():
            form, counted = sample[1:3]
            for kind in ('TimeoutExpired', 'subprocess.TimeoutExpired', 'StopIteration', 'SystemExit', 'KeyboardInterrupt', 'KeyError', 'json.decoder.JSONDecodeError',
                         'FileNotFoundError', 'Exception', 'a.b.OddException'):
                for text in (f"{kind}: Command ['git'] timed out after 60 seconds", f'{kind}: {counted}', f"{kind}(['git'], 60) {counted}", kind):
                    with self.subTest(name, text=text), self.assertRaises(AssertionError):
                        tool.read_compare(name, 1, form % text)
        # S3D は、正しい不一致も AssertionError で投げる。R4V・R4M では、準備の失敗である。
        with self.assertRaises(AssertionError):
            tool.read_compare('check_diff_snapshot.py', 1, 'S3D比較失敗(群 args): AssertionError: a-1: KeyError: Markdownが旧版と一致しません\nS3D比較失敗: 1 群が失敗しました: args\n')
        for name in ('check_review_guard.py', 'check_integrate_guard.py'):
            with self.assertRaises(AssertionError):
                tool.read_compare(name, 1, self.SAMPLES[name][1] % 'AssertionError: 終了値: 旧 0 / Rust 1')

    def test_an_exception_name_in_the_output_still_counts(self):
        text = "b'KeyError: x\\nsubprocess.TimeoutExpired: y'"
        messages = {'check_implementer_choice.py': f'標準エラー が違う(0 バイト目から): 旧版 {text} / Rust b\'\'', 'check_review_guard.py': f"1 回目の起動: 標準エラー: 旧 {text} / Rust b''",
                    'check_integrate_guard.py': f"旧 (1, b'', {text}) / Rust (1, b'', b'')", 'check_diff_snapshot.py': f'固定のstderrと一致しません: 期待={text} 実際=b\'\'',
                    'check_diagnostic_plan.py': f'結果.ops[0].ok.stderr: 旧版 {text} / Rust ""', 'check_r4j.py': f'標準エラー が違う: 旧版 {text} / Rust b\'\'',
                    'check_r4n.py': f'標準エラー が違う(旧版 {text}・Rust b\'\')'}
        self.assertEqual(set(tool.TOOLS), set(messages))
        for name, message in messages.items():
            with self.subTest(name):
                self.assertEqual(1, len(tool.read_compare(name, 1, self.SAMPLES[name][1] % message)))

    def test_a_failed_preparation_or_the_old_side_does_not_count(self):
        guard = ('包みの記録が途中で切れている', '本体が落ちた後に残った git が、30 秒で終わらない', 'SIGINT を送る前に、起動した物が決めた所まで進まない(終了 1)', '受領書の有無が違う: 終了 1・受領書 False',
                 '見本 x の attest の終了値が 1', "ふつうの起動で、子が番号を書いていない: []・期待 ['main']", 'new: 包みの規則が、狙いの回数に届いていない: x: 実際 0 回', 'old: SIGINT を送らない起動が、記録を作っていない: 終了 1',
                 '道具の無い配置の旧版が、何も残さずに止まっていない: 終了 0', '旧版 が、出力とファイルを残さずに止まっていない: 終了 0', "作業ツリーから開いた物が違う: 旧 [] / Rust ['a']", "起動の後に調べた値が違う: 'left' の下 旧 [] / Rust ['a']",
                 "new: 時点を決めない SIGINT の 1 回目: SIGINT の後に、リポジトリが変わった: 木 b'x': 旧 None / Rust 1", '2 回目の起動を組めない: KeyError: x', 'まだ知らない文',
                 "道具の無い配置の旧版が、何も変えずに止まっていない: 終了 0・b''", '旧版の固定の期待の数が違う: 実際 1・期待 2', 'index を読めない', 'ふつうの起動の後の SIGINT を送った起動が 60 秒で終わらない')
        messages = {
            'check_review_guard.py': guard, 'check_integrate_guard.py': guard,
            'check_implementer_choice.py': ('旧版の secret-set が置き場を変えた: 残ったファイル x が違う: 旧版 a / Rust b', '認めた差の旧版のrc が違う: 旧版 a / Rust b', '代わりの grep の答え が違う: 旧版 a / Rust b',
                                            '信号を送る前に終わった', '記録係が失敗した: x', '30 秒で終わらない(old)',
                                            '旧版が、設定の置き場のほかを変えた', '旧版の中の grep(1 回目の起動)の fd 2 が、決めた種類 null でない: {}', '旧版が、狙った起動(3)をしていない'),
            'check_diff_snapshot.py': ('audit-mutant-read: 監査の検出ではなく、変異入力の実行が失敗しました: Markdownが旧版と一致しません', '起動時fdの固定終了値が旧版と一致しません: 期待=0 旧版=1',
                                       '起動時fdの固定終了値が旧新版と一致しません: 期待=0 旧版=1 Rust=0 旧版stderr末尾=x', '出力故障の固定終了値が違います: 旧版 期待=0 実際=1 stderr末尾=x',
                                       '実環境の旧停止契約と終了値が違います: 期待=(0,) 実際=-9 stderr末尾=x', '実環境の旧停止契約と終了値が違います: 期待=(0, 22) 実際=2 stderr末尾=x', '大小文字に依る失敗の形が想定と違います: 想定=1 旧版=0 Rust=1',
                                       '旧版が613行のmktempで止まっていません', '入口で待機した子の完了を観測していません', '前提の群が失敗したため流していません: a'),
            'check_diagnostic_plan.py': ("旧版: プロセスが残った: ['時間切れ']\n  結果.ops[0].ok.exit: 旧版 -9 / Rust 0", "Rust: プロセスが残った: ['時間切れ', '群 1']", 'Rust: 操作の結果が ["ok"] でない: ["time-limit"]\n  結果.children: 旧版 1 / Rust 0',
                                         "Rust: 入口の終了値が 0 でない: 20 b'ERROR [diagnostic:time-limit] x'", '旧版: 元の物が変わった: x\n  結果.git: 旧版 a / Rust b'),
            'check_r4j.py': ('snapshot-basic/legacy: 完了条件 3 に合わない: 鍵の順が違う: []', 'rust の所要時間 9.0 秒が 0〜5 秒の外', 'pre-1/Rust: 時間切れ(60 秒の上限に当たった)', 'pre-1/Rust: 起動の道具が準備に失敗した: x'),
            'check_r4n.py': ("測り直した旧版の 1 回目が、標準エラーのほかでも「ふつう」の旧版の回と違う: x: 終了値が違う(旧版 0・Rust 1)", '60 秒で終わらない', 'SIGINT から親が終わるまでの時間の区分が、3 回測ってもそろわない'),
        }
        self.assertEqual(set(tool.TOOLS), set(messages))
        for name, texts in messages.items():
            for text in texts:
                with self.subTest(name, text=text), self.assertRaises(AssertionError):
                    tool.read_compare(name, 1, self.SAMPLES[name][1] % text)
        # 狙いの期限の件で、期限に当たらなくなったことは数える。
        self.assertEqual(1, len(tool.read_compare('check_diagnostic_plan.py', 1, self.SAMPLES['check_diagnostic_plan.py'][1] % 'Rust: 操作の結果が ["time-limit"] でない: ["ok"]')))

    def test_the_files_of_the_two_unstable_cases_do_not_count(self):
        # 旧版も揺れる 2 件の「残ったファイル」は、旧版の側だけの違いでも同じ行になる。ほかの行と、ほかの件は数える。
        name, row = 'check_implementer_choice.py', "残ったファイル .claude が違う: 旧版 None / Rust b'a'"
        text = '違い: %s: %s\n不合格: 1 件が違う(流した件 3): x\n'
        for case in ('part-grep-noise-unread-Eiqz-short-exit-0', 'part-grep-noise-unread-Eiqz-1-mib-exit-0'):
            with self.subTest(case), self.assertRaises(AssertionError):
                tool.read_compare(name, 1, text % (case, row))
            self.assertEqual(1, len(tool.read_compare(name, 1, text % (case, '旧版も揺れる件で、Rust の標準エラーが決まった 1 行でない: x'))))
        self.assertEqual(1, len(tool.read_compare(name, 1, text % ('part-grep-noise-unread-Eiqz-short-exit-1', row))))

    def test_a_difference_that_hides_the_exit_code_does_not_count(self):
        guard = ("1 回目の起動: 残った index が、固定の期待と違う: {'old': {}, 'new': {}}", "事前検査の中の子へ渡った SIGCHLD の扱いが違う: 旧版 []・Rust ['x']", 'Rust の PYTHONIOENCODING の行が、認めた形でない: []',
                 "起動の後に調べた値が違う: 旧 1 / Rust 2", "作業ツリーから開いた物が違う: 旧 [] / Rust ['a']")
        hidden = {'check_review_guard.py': guard,
                  # R4M では、書き込む 3 コマンドが、終了値の前にこの文を出す。
                  'check_integrate_guard.py': (*guard, "1 回目の起動: Rust が変えたファイルが固定の期待と違う: ['a']"),
                  'check_diff_snapshot.py': ('returncodeが旧版と一致しません', '部分出力の終了値・stdout・切った診断が期待と違います(場合 1)', 'group-x: 一時領域が残りました'),
                  'check_r4j.py': ("入力のファイルが変わった: ['a']",),
                  'check_r4n.py': ('送り先の ref が期待と違う(期待 {}・実際 {})', '送り先へつないだ回数が期待と違う(期待 1・実際 0)',
                                   'pr create の標準入力が本文と違う(0 件)', "偽の git の呼出しが期待と違う(期待 ['push']・実際 [])", 'gh を起動した', 'gh の呼出しが、作成と照合の順でない: []')}
        for name, messages in hidden.items():
            for message in messages:
                with self.subTest(name, message=message), self.assertRaises(AssertionError):
                    tool.read_compare(name, 1, self.SAMPLES[name][1] % message)
        # 決めた差の件の終了値の行が異常終了なら、同じ件のほかの行も数えない。
        text = "違い: a: 認めた差の Rust のrc が期待 20 と違う(終了 %s・b''・b'')\n違い: a: 残ったファイル x が違う: 旧版 y / Rust 無い\n不合格: 1 件が違う(流した件 3): a\n"
        self.assertEqual(1, len(tool.read_compare('check_implementer_choice.py', 1, text % 1)))
        with self.assertRaises(AssertionError):
            tool.read_compare('check_implementer_choice.py', 1, text % -6)

    def test_a_case_with_a_crash_does_not_count_by_its_other_rows(self):
        text = '違い: a: 終了値 が違う: 旧版 0 / Rust 101\n違い: a: 標準出力 が違う(0 バイト目から): 旧版 b\'x\' / Rust b\'\'\n%s不合格: 1 件が違う(流した件 2): a\n'
        with self.assertRaises(AssertionError):
            tool.read_compare('check_implementer_choice.py', 1, text % '')
        found = tool.read_compare('check_implementer_choice.py', 1, text % '違い: b: 終了値 が違う: 旧版 0 / Rust 1\n')
        self.assertEqual(['b: 終了値 が違う: 旧版 0 / Rust 1'], found)

    def test_every_chosen_unit_test_must_run(self):
        ok = 'test a::b ... ok\ntest result: ok. 1 passed; 0 failed; 0 ignored;\n'
        bad = 'test a::b ... FAILED\ntest result: FAILED. 0 passed; 1 failed; 0 ignored;\n'
        self.assertEqual([], tool.read_tests(['a::b'], 0, ok))
        self.assertEqual(['a::b'], tool.read_tests(['a::b'], 101, bad))
        nothing = 'running 0 tests\ntest result: ok. 0 passed; 0 failed; 0 ignored;\n'
        for names, code, text in ((['a::b'], 0, nothing), (['a::b', 'a::c'], 101, bad), (['a::b'], 0, bad), (['a::b'], 101, ok),
                                  (['a::b'], 101, 'error: could not compile `x`\n'), (['a::b'], 134, 'running 1 test\n'),
                                  (['a::b'], 0, 'test a::b ... ignored\ntest result: ok. 0 passed; 0 failed; 1 ignored;\n')):
            with self.subTest(code=code, text=text), self.assertRaises(AssertionError):
                tool.read_tests(names, code, text)


class RunTests(unittest.TestCase):
    ITEM = {'name': 'listing-x', 'why': '理由', 'sides': {'s2e': {}, 'r4v': {}},
            'checks': {side: {'test': {'package': 'dev-workflow-platform', 'names': [f'{side}::t']}} for side in ('s2e', 'r4v')}}

    def bench(self, found):
        """`found` は、名前ごとの、検査の結果(並び)か誤り。"""
        def one(how):
            result = found[how['test']['names'][0]]
            if isinstance(result, Exception):
                raise result
            return result
        bench = mock.Mock()
        bench.check.side_effect = one
        bench.space.mutated.side_effect = lambda item: contextlib.nullcontext()
        return bench

    def test_every_side_must_find_the_mutation(self):
        for found, wanted in (({'s2e::t': ['x'], 'r4v::t': ['y']}, 0), ({'s2e::t': ['x'], 'r4v::t': []}, 1), ({'s2e::t': [], 'r4v::t': []}, 2),
                              ({'s2e::t': ['x'], 'r4v::t': AssertionError('時間切れ')}, 1)):
            with self.subTest(found=found), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(wanted, len(tool.check(self.bench(found), self.ITEM)))

    def test_the_unchanged_source_must_pass_first(self):
        for found, wanted in (({'s2e::t': [], 'r4v::t': []}, 0), ({'s2e::t': ['x'], 'r4v::t': AssertionError('0 件')}, 2)):
            with self.subTest(found=found), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(wanted, len(tool.before(self.bench(found), [self.ITEM])))
        bench = self.bench({})
        bench.build.side_effect = AssertionError('組めない')
        self.assertEqual(1, len(tool.before(bench, [self.ITEM])))

    def test_a_build_failure_is_not_a_detection(self):
        bench = tool.Bench(mock.Mock(copy=Path('/'), target=Path('/')), sys.executable)
        for how in ({'compare': {'tool': 'check_r4n.py', 'select': []}}, self.ITEM['checks']['s2e']):
            for result in ((101, 'error: could not compile'), (0, '')):
                if 'test' in how and result[0] == 0:
                    continue
                with self.subTest(how=how, result=result), mock.patch.object(tool, 'run', return_value=result), self.assertRaises(AssertionError):
                    bench.build([how])

    def test_a_child_over_the_limit_is_stopped_with_its_group(self):
        with tempfile.TemporaryDirectory(prefix='shared-parts-') as root:
            mark = Path(root) / 'stopped'
            script = f'trap "touch {mark}; exit 0" TERM; sleep 60 & wait'
            begin = time.monotonic()
            with self.assertRaisesRegex(AssertionError, '上限に当たった'):
                tool.run(['bash', '-c', script], 1)
            self.assertTrue(mark.exists())
            self.assertLess(time.monotonic() - begin, 30)
        self.assertEqual((-signal.SIGKILL, ''), tool.run(['bash', '-c', 'kill -KILL $$'], 30))

    def test_a_partial_run_is_not_a_pass(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(3, tool.main(['--check']))
            self.assertEqual(3, tool.shared.finish(tool.PREFIX, [], 1, 2, True, 'x'))
            self.assertEqual(0, tool.shared.finish(tool.PREFIX, [], 2, 2, False, 'x'))
        self.assertIn('合格に数えない', out.getvalue())


if __name__ == '__main__':
    unittest.main()
