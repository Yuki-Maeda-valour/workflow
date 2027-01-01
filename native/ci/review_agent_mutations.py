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
  [--set run] [--only <記号か名前の頭>[,…]] [--shard <K>/<N>] [--target <ビルドの置き場>]
  | --list(流さずに、変異と、差分の有無の一覧を出す)
--set run は、R4X-5 の比較器(check_review_agent_run.py)と native/ci/review_agent_run_fixtures/mutations/ を使う。
--fixture の実行物で、狙った群が全部合格することを先に確かめる(変異の前の比較器と Rust が正しいこと)。
選び方・組分け・検出の決まりは、共通の部品 agent_mutations.py に書いてある。
"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_mutations as shared  # noqa: E402

ROOT = shared.ROOT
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
FIELDS = frozenset({'name', 'group', 'required', 'about', 'file', 'function', 'old', 'new'})
PREFIX = 'R4X-4 変異'

RUN_MUTATIONS = Path(__file__).with_name('review_agent_run_fixtures') / 'mutations'
RUN_CHECKER = ROOT / 'native/ci/check_review_agent_run.py'
RUN_GROUPS = ('引き継ぎ', '引き継ぎ(道 2)', '引数', 'ヘルプ照合', 'プローブ', '本実行', '時間切れ', '走行中の信号', '本体の SIGKILL', '起動', 'LINENO と変数', '走行中の差し替え',
              '同じファイル', '大きい入力', 'Python の道', 'Python の道(乱数)', '動かない python3', 'jq の道', '偽の jq', 'どちらも無い', '正規化の途中',
              '正規化で作るファイル', '書き込みの故障', '地域設定', '知らせの行', '計算の時間', '完了条件')
# #568 の設計が「必ず入れる」とした変異(Task 2.3)。
RUN_REQUIRED = ('読み取り専用のフラグを落とす', '判定と違う並びを起動する', '本文を 2 回入れる', '`--` を挟まない', 'TERM を送らない', 'KILL を送らない', '5 秒を待たない', '124 の読み替え',
                '137 の読み替え', 'ヘルプの 2 回目を見ない', '空のプローブを通す', '本実行の失敗を正規化へ進める', '失敗で生出力を stdout へ出す', '見つからないときに「指摘 0 件」を返す',
                *(f'返答の形の確かめ {number} を外す' for number in range(1, 15)), '封筒を見ない', '深さの上限を 1 段ずらす', 'サロゲートを置き換える', '元の verdict の行を落とす',
                'python3 が無いのに Python の道へ進む', 'jq の失敗を無視する', '`normalized:false` を出さない', 'どちらも無い道の終了値を変える', '形の確かめを外す',
                '封筒の再挑戦をしない', 'awk の 1 段目を崩す', 'awk の 2 段目を崩す', '元の verdict の行に `upper()` を使う', '中止の後に次の `jq` を起動する',
                '一時フォルダを残す', '中止の行を落とす', '普通のファイルかの確かめを外す', 'リンクの数を見ない', 'リンクをたどって開く', '待つ指定で開く', 'パスの先が同じファイルかを見ない',
                '一時フォルダが同じ物かを見ない', '開くと同時に空にする', '握ったフォルダでなくパスで開く')
RUN_EXPECTED = 68
RUN_PREFIX = 'R4X-5 変異'

EXAMPLE = 'review_agent_contract'
SETS = {'args': shared.Set(MUTATIONS, CHECKER, EXAMPLE, GROUPS, EXPECTED, FIELDS, PREFIX, required=REQUIRED),
        'run': shared.Set(RUN_MUTATIONS, RUN_CHECKER, EXAMPLE, RUN_GROUPS, RUN_EXPECTED, FIELDS | {'case'}, RUN_PREFIX, required=RUN_REQUIRED)}


def main(argv=None):
    return shared.main(SETS, 'R4X4_WORK', argv)


if __name__ == '__main__':
    sys.exit(main())
