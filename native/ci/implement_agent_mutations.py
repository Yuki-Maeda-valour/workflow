#!/usr/bin/env python3
"""R4X-1・R4X-2・R4X-3: Rust のソースへ変異(わざと入れる不具合)を 1 つずつ当てたコピーをビルドし、比較器がその群で
不合格になることを確かめる。CI では流さない。実装担当が基準の容器で流し、結果を Issue に記録する。

変異は native/ci/implement_agent_fixtures/mutations/<記号>-<名前>.json(リポジトリ直下からの相対パスの
ファイルの字面 `old` を `new` に置き換える。`old` はちょうど 1 か所にあること)。比較器の群ごとに 1 つ以上ある。
各変異で「当てたことを確かめる(字面が 1 か所にあり、ビルドが通る)」「狙った群の比較が結果の違いを出す」を見る
(時間切れと比較器の例外だけの不一致は数えない)。
出なければ、その変異は生き残った(不合格)。旧版との比較では見えない部分(翻訳ファイルを探す 2 つの置き場の順。
基準の容器では root 以外で置き場に書けない)は変異に入れない(単体テストで確かめる)。

使い方(リポジトリ直下。基準の容器・Python 3.10 系・root 以外・cargo 1.99.1):
  python3 -B native/ci/implement_agent_mutations.py --fixture <今回ビルドした implement_agent_contract の絶対パス>
  [--set run] [--only <記号か名前の頭>[,…]] [--shard <K>/<N>] [--target <ビルドの置き場>] | --list
--set run は、R4X-3 の比較器(check_implement_agent_run.py)と native/ci/implement_agent_run_fixtures/mutations/ を使う。
こちらの変異は、狙ったケースの名前の一部(`case`)と、流す回数(`repeat`)も持てる(待つケースの多い群を短く流すため)。
--fixture の実行物で、狙った群が全部合格することを先に確かめる(変異の前の比較器と Rust が正しいこと)。
選び方・組分け・検出の決まりは、共通の部品 agent_mutations.py に書いてある。
"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_mutations as shared  # noqa: E402

ROOT = shared.ROOT
MUTATIONS = Path(__file__).with_name('implement_agent_fixtures') / 'mutations'
CHECKER = ROOT / 'native/ci/check_implement_agent.py'
EXPECTED = 61
RUN_MUTATIONS = Path(__file__).with_name('implement_agent_run_fixtures') / 'mutations'
RUN_CHECKER = ROOT / 'native/ci/check_implement_agent_run.py'
RUN_EXPECTED = 59
RUN_GROUPS = ('引き継ぎ', '引き継ぎ(道 2)', 'ヘルプ照合', 'プローブ', '本実行', '時間切れ', '走行中の信号', '本体の SIGKILL', '起動',
              '走行中の差し替え', '同じファイル', '大きい入力', '書き込みの故障', '地域設定', '文字コード', '知らせの行', '置き場の字',
              '止め所の信号', '完了条件')
GROUPS = ('引数', 'runner と model', 'プロンプトのファイル', '--cwd', '時間', '--log-file の正規化', '候補の解決の始め',
          '中止の信号', '書き込みの故障', 'bash の起動', '地域設定', '想定外の失敗', '保護領域', '既定名のログ',
          '--log-file の置き場', '記録と dry-run', 'プロンプトの長さ', '判定', '長いパス', '差し替え', '文字コード')
PREFIX = 'R4X-1・R4X-2 変異'
RUN_PREFIX = 'R4X-3 変異'
EXAMPLE = 'implement_agent_contract'
FIELDS = frozenset({'name', 'group', 'about', 'file', 'old', 'new'})
SETS = {'args': shared.Set(MUTATIONS, CHECKER, EXAMPLE, GROUPS, EXPECTED, FIELDS, PREFIX),
        'run': shared.Set(RUN_MUTATIONS, RUN_CHECKER, EXAMPLE, RUN_GROUPS, RUN_EXPECTED, FIELDS, RUN_PREFIX,
                          optional=frozenset({'case', 'repeat'}))}


def main(argv=None):
    return shared.main(SETS, 'R4X1_WORK', argv)


if __name__ == '__main__':
    sys.exit(main())
