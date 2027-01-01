# 無人モード(`/ship-task --task=<タスク MD> --unattended`・`/ship-task --discover=<発見元> --unattended`)

ship-task の無人モードの正本(ほかが合わせる元)。無人モードでは、人に確かめる場面で止まらず「自動で答える / 保留 / 失敗扱い」のどれかを必ず選ぶ。ship-task・do-task・update-doc と do-task の references には、人に確かめる場面ごとに 1 行の分岐とこの文書への参照だけを置く(同じ事実を 2 か所に書かない)。

- 本文ダイジェスト(本文から計算した短い値。本文が変わると値も変わる)・設計レビューの行の `本文`・保留の行・メタ行の書式と照合パターンの正本は [../../create-task/references/task-template.md](../../create-task/references/task-template.md) の記法の規約。算出は `python3 {create-task の}scripts/task-digest.py <パス | ->`
- `--unattended` を宣言しなければ、この文書は使わない(人に確かめる場面では従来どおり止まる)。ship-task の Phase 2 の 6(本文の照合)と、do-task の新規着手の条件 ⑤ の例外(同じセッションの ship-task が作ったばかりの作業ブランチでは、⑤ を満たしたとみなす。①〜④ はそのまま問う。S8 の一覧の確認で「続行しない」と答えたブランチには当てない)は、対話にも効く。正本はそれぞれ ship-task の本文と [../../do-task/references/base-commit.md](../../do-task/references/base-commit.md)
- 無人ループ(`loop.sh`)全体の設計は design §2。この文書は、イテレーション(無人ループの 1 回分の実行)の中の ship-task と、ship-task が呼ぶ skill の振る舞いだけを定める
- 発見のイテレーション(`--discover`)に固有の前提・工程・照合(照らし合わせて確かめること)・結末の正本は [discover-mode.md](discover-mode.md)。この文書の一般則(§3)・G1〜G4・イテレーションの Bash の書き方・委託するサブエージェントの要点は、発見のイテレーションにもそのまま効く

## 0. 最初に配布物と実行環境を控える

loop の有無にかかわらず、無人の入口はこの手順から始める。起動時の配布元を信頼の起点にする。
以後は元の helper・文書へ戻らない。コピーの相対配置を保ち、sibling import・source もコピー内で閉じる。

- `loop.sh` が起動した CLI: 親が渡す `DEV_WORKFLOW_ENV_STATE`・`DEV_WORKFLOW_ENV_SHA256` と、
  `DEV_WORKFLOW_ENV_GUARD`・`DEV_WORKFLOW_ENV_GUARD_SHA256` をセッション文脈へ保持する。
  コピーの plugin ルートは `DEV_WORKFLOW_LOOP_PLUGIN_ROOT`。これは同じ UID に対する秘密や隔離ではない。
- loop なし: 配布元の `skills/ship-task/scripts/environment-guard.py` を起動時に一度だけ使う。
  ホストの正式な一覧取得手段で有効 plugin の配列を取り、通常ファイルの JSON に保存する。
  各有効項目に絶対 `installPath` が必要(ホスト CLI の本体に入っている plugin の例外は `loop.md` §4)。配列が空であることも確認する。一覧を確定できなければ失敗扱い。
  同じホストの CLI をセッション内から起動する制限は緩めない。利用可能な一覧取得手段がなければ止まる。
  `python3 -B <配布元helper> bootstrap --root <配布元plugin> --output <外部の新規ディレクトリ> --inventory <一覧JSON>` を実行する。
  呼出側は使用ホストの利用者設定・skill/command の保存先を動的に解決し、設定ファイルは `--setting`、
  設定ディレクトリは `--settings-dir`、skill/command ディレクトリは `--skills-dir` で全て渡す(複数回指定可)。
  追加の Git/shell 設定は `--config` / `--shell`。既定の監視先だけで他ホストの監視を済ませた扱いにしない。
  保存先を確定できなければ失敗扱い。正式な導入リンクの扱いは `loop.md` §4 に従う。
  出力 JSON の `state`・`sha256`・`guard`・`guard_sha256`・`plugin` をセッション文脈へ保持する。
  保存済みの控えから保持値を復元しない。前回のコピー先を再利用しない。対象リポジトリには書かない。

**使用直前の手順**(どの入口も共通。値は省略せず実パス・64 桁の保持値へ展開する):

1. 信頼して読み込んだ入口 SKILL の固定 Python 本文を使う。正本は [ship-task の無人入口](../SKILL.md#無人入口)。do-task・update-doc の入口にも同じ字面を置く。検査前に別ファイルから本文を読み直さない。
2. `python3 -I -B -c <保持した固定本文> <guard_sha256> <guard> verify --state <state> --expect-sha256 <sha256>` が exit 0 であることを確認する。Python の隔離起動で cwd・`PYTHONPATH`・利用者 site の同名モジュールを読まない。固定本文は親・末尾を nofollow で検査し、1 MiB・15秒以内の通常ファイルだけを読み、保持hashと一致した同じバイト列を実行する。hash用にパスを開き直さない。
3. コピー内の対象 helper を実行するか、文書を読む。元の helper を import/source しない。

`task-digest`・`diff-snapshot`・設定照合・origin 判定・公開 helper、委託(作業を別の AI に任せること)起動 helper、各 SKILL/reference の前に必ず行う。
判断・commit・push・PR の前、工程の終了時にも行う。有効 plugin 一覧は同じ取得手段で再取得し、
loop なしでは `verify` に `--current-inventory <今回JSON>` を追加する。loop は親がこの照合も行う。
保持値が無い・照合不能・不一致なら G2/G4 の失敗扱いで止める。新しい控えの作成で成功へ置き換えない。
loop の許可の仲介(無人の実行で、操作を許すかをその場で判定する仕組み)は、固定本文と親の全保持引数が一致する `verify` だけを状態領域への例外として許す。raw hash 読取、guard の直接起動、本文への追加、別引数は拒否する。
一般の Python 許可を、未知の guard サブコマンドや別の状態へのアクセスへ広げない。

loop なしでは、同じ検査を組み込んだ `read --path <plugin相対文書>` と
`exec --path <plugin相対helper> -- python3 <引数...>`(shell は `bash`)も使える。
どちらも `--state` と `--expect-sha256` が必須で、同じ固定本文に渡す guard の引数を `read` または `exec` にする。`loop.sh` が起動した CLI は上の `verify` 固定形だけを使う。
ship-task が呼ぶ skill と委託先へ保持値・コピーのルート・使用直前の手順をそのまま引き継ぐ。元パスの文書を先に読ませない。

監視する集合・上限・同じ UID に対する限界は [loop.md](loop.md) §4 が正本。

## 1. 前提と分担

環境の検査後、対象を選ぶ前に [置き場の選択](../../do-task/references/github-issue.md) §1 を通す。`task_store` が `file` 以外なら `task-store-unsupported` を示して失敗扱いで停止する。単独の do-task・update-doc にも当てる。
- ship-task・update-doc は、`file` でも権威参照ファイル(AI への指示をまとめたプロジェクトのファイル)が Issue を正本にする運用なら、`task-store-unsupported` で失敗扱いにする。環境の検査直後、対象選択・本文取得・ブランチ作成・文書更新より前に止める。

**前提**(ship-task の Phase 0。ブランチを作る前に、すべて検査する。1 つでも満たさなければ失敗扱い — G3。何も書き換えない)。タスクのイテレーションと発見のイテレーションで分ける。

**タスクのイテレーション(`--task`)の前提**

- `--task=<タスク MD>` がある。`--branch` は無い
- 管理ルート = profile の `root`(parent-child 構成でない)。無人の git の手順(作業ブランチ・基準・保留の手順)は、リポジトリが 1 つである前提で書いているため
- 開始時の HEAD が、デフォルトブランチ(判定は ship-task の Phase 0 の 4)か detached HEAD である(作業ブランチの上なら満たさない)。detached HEAD なら、ローカルのデフォルトブランチの履歴の中にある(起点の確認。`git rev-list --count refs/heads/<DEF_NAME>..HEAD` が rc 0 で `0` を出す)。デフォルトブランチ(`DEF_REF`・`DEF_NAME`)は base-commit.md と同じ手順で求め、解決できなければ満たさない
- タスク MD のヘッダにメタ行(`> **無人実行**: 可`)がある
- タスク MD が git の追跡下にある
- ローカルの git 設定のダイジェストを `python3 {ship-task の}scripts/git-config-digest.py --dir=<管理ルート>` で算出でき(exit 0)、控える値(§7。作業の途中で変わっていないかを確かめるための値)として保持した。下の origin の URL の検査より先に実行する(設定ファイルが FIFO などで git が戻らない構成で、git の打ち切りを持たない `origin-repo.py` を先に実行しないため)
- **origin の URL**: `python3 {ship-task の}scripts/origin-repo.py --dir=<管理ルート>`([discover-mode.md](discover-mode.md) §3)が exit 0 で、`origin` が真なら `vcs` が偽・`same` が真。`origin` が偽なら満たしたとみなす(push しないので、結末は `縮退`)。欠けの理由と案内は `discover-mode.md` §4 の「origin の URL」と同じ。出力の 6 欄(`origin`・`same`・`vcs`・`repo`・`form`・`push_url_sha256`)を、控える値の origin の判定(§7)として保持した
- この文書と `task-digest.py`・`origin-repo.py`・`git-config-digest.py` と Python 3.10 以上がある
- 本文ダイジェストを算出でき(exit 0)、R として保持した

**発見のイテレーション(`--discover`)の前提**: 正本は [discover-mode.md](discover-mode.md) §4(併用しない引数・状態ファイルの ignore・origin の URL・task_dir・同名の作業ブランチなど)。parent-child 構成でないことと、開始時の HEAD の条件は、タスクのイテレーションと同じ。発見のイテレーションは本文ダイジェスト R を持たない

**ship-task が呼ぶ skill との分担**

- ship-task は /do-task・/update-doc に `--unattended` を渡す
- 発見のイテレーションでは、ship-task は発見元(改善の候補を見つける skill)の候補モード(`/data-audit --candidates --unattended`・`/create-task --refactor --candidates --unattended`)を呼ぶ。候補モードは `候補_` を書いて結果の行を返すだけで、改名・commit・チェーンの提案をしない(手順と、人に確かめる場面の扱いの正本は [candidate-mode.md](../../create-task/references/candidate-mode.md))
- ship-task が呼ぶ skill は、止まるときに理由を「保留」と「失敗扱い」に分けて返す。改名・commit はしない(commit・push・PR の受け持ちは ship-task — design §5-20)
- ship-task が呼ぶ skill を単独で `--unattended` で呼んでもよい。ただし、保留の改名・commit を行う者はいない
  - 対象のパスを必須にする(do-task はタスク MD のパス、update-doc は `--task`)。無ければ、候補の選択より前に失敗扱い(候補の確認で固まらないように)
  - do-task は、parent-child 構成でないことも前提にする(照合をどのリポジトリで行うかが決まらないため)。満たさなければ、候補の選択より前に失敗扱い
  - do-task は、R を最後の設計レビューの行の `本文` とも照合する(ship-task の Phase 2 を経ていないため)。不一致・行が無い・`本文` が無い・`算出不能` なら保留(理由は S4 と同じ — 承認後の本文の変更は人の判断。単独なので、改名・commit は誰もしない)

## 2. 結末

結末は 5 つ。完了報告の最後に `無人のイテレーションの結果: <結末> — <理由か URL>` の 1 行で書く。

理由を番号で示すときは「番号: 中身」で書く(例: `G3: 無人の前提を欠く`)。S・D・U・G の中身は、そのイテレーションで当たった理由を一言で書く。§4 の表の行を目安にする。S4 なら、当たった続行判定の項目の名前から書く(例: `6 本文の照合` → `承認の後に本文が変わった`)。番号だけで理由を済ませない。

| 結末 | 意味 |
|---|---|
| `PR` | PR を開いた |
| `縮退` | タスクのイテレーション: 品質ゲート(書式・型・テスト・ビルドの自動の検査)とレビューは揃ったが、PR を開けなかった(gh が無い・未認証・リモートが無い・`--no-pr`・PR の作成先を確かめられない〈origin の判定の `repo` が null・`gh repo view` が通らない〉)。push もしない。commit は作業ブランチに在る。発見のイテレーション: 候補の commit はあるが、PR を開かなかった(条件は discover-mode.md §8) |
| `保留` | 保留の手順(§5)を終えた。タスクのイテレーションだけ |
| `失敗扱い` | 続けられないので、その場で止まった。止まった時点から先の改名・保留の行・commit・push はしない。止まる前にできたものは残る(§6) |
| `候補なし` | 候補が 0 件か、公開の確認で発見元を回さなかった。ブランチ・commit・PR を作らない。発見のイテレーションだけ(discover-mode.md §9) |

- 照合パターン(`grep -E`): `^無人のイテレーションの結果: (PR|縮退|保留|失敗扱い|候補なし) — `。`loop.sh` は、ホストの結果テキストの中でこれに一致する**最後の行**を結末として読む
- `候補なし` は発見のイテレーションだけ、`保留` はタスクのイテレーションだけで書く。もう一方のイテレーションで書くと、`loop.sh` は失敗と判定する
- `loop.sh` がこの行と git の状態をどう使うか(イテレーションが正常に終わったことの定義)は [loop.md](loop.md) §5

## 3. 一般則

人に確かめる場面の表(§4)に無い場面に使う。**原因で分ける**。

- そのタスクに固有の、人の判断が要る点(仕様・設計のずれ・未収束のレビュー・基準の指定)→ 保留
- 環境・リポジトリの状態・ツールの異常 → 失敗扱い。確認や承認を求める形で書かれた点も、これに当たれば失敗扱い(例: D6・D7・D10・D19)
- `完了_` への改名後の停止 → 失敗扱い。完了した実装を `保留_` と呼び直さない。未承認の doc を commit しない。doc の変更は、人が見られるように作業ツリーに残る
- 理由: 保留は「このタスクに人の判断が要る」という印で、正常終了として worktree を消す。環境起因の停止を保留にすると、同じ環境の問題でキューのタスクが次々に `保留_` になり、連続失敗のブレーカーが働かない

**許可の拒否**(G1)

- 許可の要る操作が拒否されたら、別の手段で回り込まない。保留のガード(§5)を満たせば保留、満たさなければ失敗扱い(ブランチ作成前・`完了_` の後・保留の手順の中)
- イテレーションの中で委託したサブエージェントが許可の拒否を報告したときも同じ(メインは代わりにもう一度実行しない。保留のガードを満たせば保留、満たさなければ失敗扱い)
- 拒否に気づいて止めるのは team-lead(作業を進め、結果を確かめる側の AI)の運用上の義務で、機構が保証するものではない
- 時間切れのイテレーションと許可待ちで固まったイテレーションは、`loop.sh` が打ち切って worktree を残す(ship-task は期限を知らない)
- 無人では委託先を閉じない(解決表〈役割の名前を、実際に使う AI の仕組みに対応づける表〉の軸 11)。
  - `loop.sh` のイテレーションはセッションごと終わるので、委託先は残らない。
  - `loop.sh` を使わない無人では残るが、無人の手順を増やさないため、閉じない。

**`loop.sh` のイテレーションの Bash の書き方**(許可の仲介の構文。[loop.md](loop.md) §9)

`loop.sh` のイテレーションでは、確認に回った Bash のコマンドを、許可の仲介の hook が限定の構文で読んで判定し、構文の外は拒否する。イテレーションの中の skill(ship-task・do-task・update-doc と、候補モードの data-audit・create-task)は、Bash を**最初の呼び出しから**次の書き方で実行し、許可の仲介の構文に収める。skill の手順(base-commit.md・この文書の §5 の保留のガードと手順 5 など)の字面は変えない — 対話では今のまま動き、無人のイテレーションではこの書き方に書き換えて実行する(例: §5 の `[ -f … ]` は `test -f …`)。

**読むだけの調査はツールを先に使う**: ファイルの中身は Read で読む。一覧・検索は、Glob・Grep のツールがあればそれを使う(ホストによっては既定で無く、許可リストで名指すと戻る — [loop.md](loop.md) §4)。worktree の中を読むこれらのツールは確認に回らないので、許可の仲介の構文の制限を受けない(design §7-3)。ツールが無いときの一覧・検索と、git の情報・判定と照合のコマンドは Bash で実行する。タスク MD の完了条件・品質ゲート・skill の手順が書いたコマンドも、ツールに置き換えずに Bash で実行する。どの Bash も、字面を下の書き方に書き換えて実行する(上の前文のとおり)

1. `$` とバッククォートは単引用符の中だけで使う(二重引用符の中でも使わない)。変数の展開・コマンド置換・`$?` を使わず、解決した値(パス・sha)をそのまま書く。正規表現の `$` は単引用符で囲む
2. heredoc・here-string・プロセス置換(`<<`・`<(`・`>(`)・改行・行の継続・`#` で始まる単語(コメント)を使わない
3. 制御構文(`if`・`for`・`while`・`case`)と、引用符の外の括弧(サブシェル)・中括弧を使わず、1 コマンドずつ実行する。区切りは `&&`・`||`・`;`・`|` だけ(単独の `&`・`|&` は使わない)。区切りの前後を空にしない(末尾の `;`・`&&`・`|` を書かない)。リダイレクトは `>`・`>>`・`>|`・`N>`・`N>>`・`&>`・`N>&M`・`<` だけ
4. `[ … ]` は `test …` で書く(否定は `test ! -L …`、どちらかは `test -e … || test -L …`)。真偽を判断に使うときは `test … && echo yes || echo no` の形で出力に出す(ホストは `test`・`[` の偽〈終了コード 1〉をエラーとして返さず、モデルには出力なしとだけ返るので、真偽が見えない)。引用符の外にグロブの文字(`*`・`?`・`[`)を書かない(パターンと `HEAD^{tree}` のような中括弧は単引用符で囲む)
5. コマンドの前の環境変数の代入と `export` は、`CDPATH`(値は空)・`LC_ALL`・`LANG`・`GIT_NO_LAZY_FETCH`(値は 1)・`GIT_TERMINAL_PROMPT` の 5 つの名だけ
6. `cd` は `CDPATH= cd -P -- <worktree の中のパス>` の形で、コマンドの先頭にだけ置く。後ろは `&& pwd -P` か `&& <コマンド>`(続きはそのパスを作業ディレクトリとして判定される)。続きに `|| echo ng` などを置いてよい。最初の `||`・`;` より後ろは、そのパスと元の作業ディレクトリの両方で判定されるので、両方で通る書き方にする。`builtin`・`command` を介した移動や `pushd`・`popd` は使わない。前に付く予約語(`!`・`time`)と制御構文(`if`・`for` など)も拒否される。2 つ目の `cd`・ほかの形の `cd` は使わず、`-` で始まるか `~` を含む行き先は使わない。許可の仲介はプラグインルートへの `cd`(`&& pwd -P` の形)も許すが、その後の Bash は入力の `cwd` が worktree の外になって拒否されるので、プラグインルートへは `cd` しない。別のディレクトリの git は `git -C <パス>`
7. 読むパス(パスとして読める引数・`<` の読み込み元)は、イテレーションの worktree かプラグインルートの中か `/dev/null`。リダイレクトの書き込み先(`>`・`>>` などの先)は、イテレーションの worktree の中か `/dev/null`。ファイル操作の対象は、イテレーションの worktree の中だけ(`/dev/null` も不可)。プラグインルートには書かない。保護パスの下に書けるのは状態ファイル(許す集合 W — loop.md §9)だけ
   - パスとして読める単語(`/` を含む・`.` で始まる・保護パスの名に一致する)は、読むだけでも、保護パスの下なら W の中だけ(`.git/HEAD`・`.mcp.json` などを引数にしない。git の情報は git のコマンドで、ファイルの中身は `Read` で読む)
   - `/tmp`・未引用の `~` を使わない。未引用の `~` は、`x=~/z`・`x=a:~/z` を含め、語の位置と用途を問わず拒否される。引用・エスケープした `~` は通常のパス検査に従う。ただし `cd` の行き先は引用済みでも拒否される。オプションにパスを渡すときは `--name=<パス>` か別の単語にする(`-o<パス>` のように短いオプションにつなげない)
   - パターン・スクリプトの語を `/` で始めない(許可の仲介は `/` を含む語をパスとして解くので、先頭が `/` だと worktree の外の絶対パスになる)。grep の先頭の `/` は `[/]` と書き、sed のアドレスは `\%…%` の区切りにする。パスとして読める単語は単引用符の中でも・パターンでも判定されるので、保護パスの名を探すパターンは `.` を `[.]` と書く(例 `'[.]mcp[.]json'`)。`[.]`・`[/]` は正規表現かグロブのパターンで使う(`grep`・`grep -E`・`git grep`・`git log -G`・`find -name`〈`-name` は最後の段だけを照らすので `[.]` だけ。`[/]` は `find -path`〉)。固定文字列の検索(`grep -F`・`git grep -F`・`git log -S`)では字面のまま探されて黙って 0 件になる(拒否もされない)ので、この形を使わず、正規表現で書く(`grep -F`・`git grep -F` は `-F` を外す。`git log -S` は `--pickaxe-regex` を足す — `-S` の意味〈出現数の変化〉のまま正規表現になる。`-G` は変更行の一致を見るので意味が変わる)
8. ファイル操作のコマンド(`mkdir`・`touch`・`rm`・`rmdir`・`mv`・`cp`・`tee`)のオプションは、許可の仲介の列だけ: `rm` は `-f`・`-r`・`-R`・`-v` / `cp`・`mv` は `-f`・`-r`・`-R`・`-p`・`-v` / `tee` は `-a` / `mkdir`・`touch`・`rmdir` はオプションなし(`mkdir -p` を使わない)。どれも `--` は使える
   - `mv` と `cp -r` の元は、同じ行の前の部分で作ったり変えたりしない。作る操作と移す操作は、別々の呼び出しにする(例: `cp a.txt b.txt` と `mv b.txt doc` を 2 回に分ける)。Git の書き込みの操作(`add`・`commit`・`switch`・戻す・消す・名前を変える)と、その後の書き込みも、同じ行に並べない
9. それ以外のコマンドは、許可リスト(`--allowed-tools` か利用者の設定の `permissions.allow`。推奨の列は loop.md §4 の権限。`test`・`echo`・`sha256sum` を含む)に一致するものだけ
10. 終了コードで判断するときは、複数の値で分岐するコマンド(`diff-snapshot.sh`・`review-agent.sh`・`reviews-dir.sh` など。共通入口 `launch.sh` から起動する形でも同じ)は後ろに `&&`・`||` を付けずに単独で実行し、ツールの結果の終了コードで見る。0 か 0 以外かだけで決まる判断は、`<コマンド> && echo ok || echo ng` の形で出力に出してよい(4 と同じ理由で、ホストが偽を隠すコマンドがあるため)。
    - 一時ファイルや本文のファイルは `Write` で `.claude/reviews/` の下に置き、`< <ファイル>` か `-F <ファイル>` で渡す
    - PR の本文: `gh pr create -R '<repo>' … --body-file - < .claude/reviews/<名>`
    - commit のメッセージ: `-m` を段落ごとに重ねるか、`-F <ファイル>`
    - git 設定のダイジェストの `--expect` と `&&` でつないだ commit・push の 1 行(§7 の照合の表)は、単独で実行する規則の対象外。どちらのコマンドの rc が 0 以外でも失敗扱いで、値で分岐しないため

拒否されたら、もう一度実行せずに上の許可の拒否(G1)に従う(書き方を変えて同じ操作をもう一度実行するのも、別の手段での回り込みに当たる)。hook の拒否の理由にも、このことが添えてある

**委託するサブエージェント**: 無人のイテレーションで委託するサブエージェント(implementer〈実装を受け持つ AI〉・reviewer〈変更を確かめる AI〉・checker〈設計書を点検する AI〉・researcher〈調べものを受け持つ AI〉)は、この文書を読んでいない。メインはこの要点をそのまま委託プロンプトにコピーする(要約し直さない)。委託するときは、この要点を最後の行まで委託プロンプトに入れる(do-task・update-doc の委託の手順と、候補モードの data-audit の Phase 2・create-task の refactor の researcher の委託から、この項を指す)。要点の中の worktree は、委託したセッションの作業ディレクトリ。プラグインルートは、メインが解決した絶対パス(skill の置き場〈`skills/<名>`〉の 2 つ上)を委託プロンプトに書き添える。

- 読むだけの調査は、ファイルの中身を Read で読み、一覧・検索は Glob・Grep のツールがあればそれを使う(worktree の中を読むこれらのツールは、許可の仲介に掛からない)。ツールが無いときの一覧・検索と、git の情報・判定と照合のコマンドは Bash で実行する。指示やタスク MD に書かれたコマンドも、ツールに置き換えずに Bash で実行する。どの Bash も、字面を次の書き方に書き換えて実行する
- `$` とバッククォートは単引用符の中だけで使う(二重引用符の中でも使わない)。変数の展開・コマンド置換・`$?` を使わず、解決した値(パス・sha)をそのまま書く。正規表現の `$` は単引用符で囲む(1)
- heredoc・here-string・プロセス置換(`<<`・`<(`・`>(`)・改行・行の継続・`#` で始まる単語(コメント)を使わない(2)
- 制御構文(`if`・`for`・`while`・`case`)と、引用符の外の括弧(サブシェル)・中括弧を使わず、1 コマンドずつ実行する。区切りは `&&`・`||`・`;`・`|` だけ(単独の `&`・`|&` は使わない)。区切りの前後を空にしない(末尾の `;`・`&&`・`|` を書かない)。リダイレクトは `>`・`>>`・`>|`・`N>`・`N>>`・`&>`・`N>&M`・`<` だけ(3)
- `[ … ]` は `test …` で書く(否定は `test ! -L …`、どちらかは `test -e … || test -L …`)。真偽は `test … && echo yes || echo no` の形で出力に出す(`test` の偽は出力なしとしか見えない)。引用符の外にグロブの文字(`*`・`?`・`[`)を書かない(パターンと `HEAD^{tree}` のような中括弧は単引用符で囲む)(4)
- コマンドの前の環境変数の代入と `export` は、`CDPATH`(値は空)・`LC_ALL`・`LANG`・`GIT_NO_LAZY_FETCH`(値は 1)・`GIT_TERMINAL_PROMPT` の 5 つの名だけ。ほかの名(例 `PYTHONDONTWRITEBYTECODE=1`)は拒否される(5)
- `cd` は `CDPATH= cd -P -- <worktree の中のパス>` の形で、コマンドの先頭にだけ置く。後ろは `&& pwd -P` か `&& <コマンド>`(続きはそのパスを作業ディレクトリとして判定される)。続きに `|| echo ng` などを置いてよい。最初の `||`・`;` より後ろは、そのパスと元の作業ディレクトリの両方で判定されるので、両方で通る書き方にする。`builtin`・`command` を介した移動や `pushd`・`popd` は使わない。前に付く予約語(`!`・`time`)と制御構文(`if`・`for` など)も拒否される。2 つ目の `cd`・ほかの形の `cd` は使わず、`-` で始まるか `~` を含む行き先は使わない。別のディレクトリの git は `git -C <パス>`(6)
- 読むパス(パスとして読める引数・`<` の読み込み元)は、worktree の中か、プラグインルートの中か `/dev/null`。書き込み先は worktree の中だけ(リダイレクトの先は `/dev/null` も可。ファイル操作の対象は `/dev/null` も不可)。プラグインルートには `cd` せず、書かない。skill の本文と references は、そのプラグインルートの下を読む(ホストが導入した別の版のプラグインを読まない)。`/tmp`・未引用の `~` を使わない。未引用の `~` は、`x=~/z`・`x=a:~/z` を含め、語の位置と用途を問わず拒否される。引用・エスケープした `~` は通常のパス検査に従う。ただし `cd` の行き先は引用済みでも拒否される。保護パス(worktree のルートからの相対で見る。下の列)の下で書けるのは、`.claude/reviews/` の下・`.claude/grasp.md`・`.claude/.understand-project-done` だけ。保護パスの下のそれ以外(`.git/HEAD`・`.mcp.json` など)は、読むだけでも引数にしない(git の情報は git のコマンドで、ファイルの中身は `Read` で読む)。オプションにパスを渡すときは `--name=<パス>` か別の単語にする(`-o<パス>` のように短いオプションにつなげない)。パターン・スクリプトの語を `/` で始めない(grep の先頭の `/` は `[/]` と書き、sed のアドレスは `\%…%` の区切りにする)(7)
  - パスとして読める単語(`/` を含む・`.` で始まる・保護パスの名に一致する。`--name=値` の形は値の部分を見る)は、単引用符の中でも・パターンでも、パスとして判定される。保護パスの名を探すパターンは、先頭の `/` を `[/]` と書くのと同じく、`.` を `[.]` と書いてパスに見えない形にする(例 `'[.]mcp[.]json'`・`'lefthook[.]yml'`)。`[.]`・`[/]` は正規表現かグロブのパターンで使う(`grep`・`grep -E`・`git grep`・`git log -G`・`find -name`〈`-name` は最後の段だけを照らすので `[.]` だけ。`[/]` は `find -path`〉)。固定文字列の検索(`grep -F`・`git grep -F`・`git log -S`)では字面のまま探されて黙って 0 件になる(拒否もされない)ので、この形を使わず、正規表現で書く(`grep -F`・`git grep -F` は `-F` を外す。`git log -S` は `--pickaxe-regex` を足す — `-S` の意味〈出現数の変化〉のまま正規表現になる。`-G` は変更行の一致を見るので意味が変わる)
  - 保護パスの判定は、worktree の中のパスを worktree のルートからの相対で見る(プラグインルートの中と、worktree の外の段は対象外。たとえばプラグインルートが `.claude` の段の下にあっても、その中を読むのは保護パスに当たらない)。Bash の書き込み先とパスの単語は、最終リンクの置き場所と実体の両方を調べる。裸名の引数・オプション値・代入値も、既存の symlink ならパスとして調べる。`--` の後ろの `-` 始まりの引数も調べ、別コマンドによるリンクの削除・移動で読み取りを許可しない。最終リンクには W の例外を与えない。再帰削除は対象と子孫を検査し、worktree 自体・許されない保護対象を含むディレクトリ・検査不能な対象を拒否する。子孫リンクは辿らず、末尾 `/` 付き最終リンクは実体を検査する。リンク自体の削除・移動との区別、W の例外と保証範囲は [loop.md §9](loop.md#9-許可の仲介保護パスへの書き込み) を参照する
  - 保護パスのディレクトリ(worktree のルートからの相対パスのどの段にあっても): `.git`・`.vscode`・`.idea`・`.husky`・`.cargo`・`.devcontainer`・`.yarn`・`.mvn`・`.claude`(`.claude/worktrees` の下を除く) と `.config/git`
  - 保護パスのファイル名(worktree のルートからの相対パスの最後の段): `.gitconfig`・`.gitmodules`・`.bashrc`・`.bash_profile`・`.bash_login`・`.bash_aliases`・`.bash_logout`・`.zshrc`・`.zprofile`・`.zshenv`・`.zlogin`・`.zlogout`・`.profile`・`.envrc`・`.npmrc`・`.yarnrc`・`.yarnrc.yml`・`.pnp.cjs`・`.pnp.loader.mjs`・`.pnpmfile.cjs`・`bunfig.toml`・`.bunfig.toml`・`.bazelrc`・`.bazelversion`・`.bazeliskrc`・`.pre-commit-config.yaml`・`lefthook.yml`・`lefthook.yaml`・`.lefthook.yml`・`.lefthook.yaml`・`gradle-wrapper.properties`・`maven-wrapper.properties`・`.devcontainer.json`・`.ripgreprc`・`pyrightconfig.json`・`.mcp.json`・`.claude.json`
  - 列の正本は `loop-permission.py`(`PROTECTED_DIRS`・`PROTECTED_FILES`)。この要点はそれと 1 対 1 に保つ(`loop-selftest.sh` が照合する)
- ファイル操作のコマンド(`mkdir`・`touch`・`rm`・`rmdir`・`mv`・`cp`・`tee`)のオプションは次だけ: `rm` は `-f`・`-r`・`-R`・`-v` / `cp`・`mv` は `-f`・`-r`・`-R`・`-p`・`-v` / `tee` は `-a` / `mkdir`・`touch`・`rmdir` はオプションなし(`mkdir -p` を使わない)。どれも `--` は使える(8)
  - `mv` と `cp -r` の元は、同じ行の前の部分で作ったり変えたりしない。作る操作と移す操作は、別々の呼び出しにする(例: `cp a.txt b.txt` と `mv b.txt doc` を 2 回に分ける)。Git の書き込みの操作(`add`・`commit`・`switch`・戻す・消す・名前を変える)と、その後の書き込みも、同じ行に並べない(8)
- `sed` は `-i`・`--in-place`・`-n`・`-E`・`-r`・`-e`・`--sandbox` と、出力だけを行う短い script を使う。read/write/execute を行う script、未知の script、接尾辞付きの in-place は拒否される。in-place の書き込み先は既存の W の検査に通す。`find` は `-delete`・`-exec`・`-ok`・`-fprint`・`-fls` の各系統を使わない。`awk` は固定の品質確認 script 以外を使わない。
- `git` は固定の global option と `-c key=value`、列挙した subcommand・option だけを使う。基準確認の `rev-parse --verify --quiet`・`show --no-show-signature`・`ls-files --stage/--ignored`・`diff --no-relative`・`for-each-ref --format=`、origin の heads query と、`task/` 下の通常の Unicode 名を含む branch 作成は使える。書き込みには通常ファイル 1 件の pathspec を使い、`.`・ディレクトリ・magic・glob・ファイル入力を使わない。`--config-env` と設定を変える subcommand、外部プログラムを起動しうる read option を使わない。`gh` は `repo view`・`auth status`・数値の PR 番号による `pr view --json state`・`pr create` だけを使う。PR 本文は `--body-file - < .claude/reviews/<名>` の単一入力で渡し、pipe・here document・複数入力・それ以外の標準入力を使わない。
- それ以外のコマンドは、許可リスト(`loop.sh` に渡した `--allowed-tools` と、利用者の設定の `permissions.allow`)に一致するものだけ。推奨の列は `git`・`gh`・`python3`・`bash`・`test`・`echo`・`sha256sum`・読み取り系(`grep`・`sed`・`find`・`wc`・`ls`・`cat`・`head`・`tail`・`sort`・`diff` など)・品質ゲートのコマンド(9)
- 終了コードで判断するときは、複数の値で分岐するコマンドは後ろに `&&`・`||` を付けずに単独で実行し、ツールの結果の終了コードで見る。0 か 0 以外かだけで決まる判断は `<コマンド> && echo ok || echo ng` の形で出力に出す。
  - 一時ファイルや本文のファイルは `Write` で `.claude/reviews/` の下に置き、`< <ファイル>` か `-F <ファイル>` で渡す(10)
- 拒否されたら、もう一度実行せずに(書き方を変えて同じ操作をもう一度実行するのも、`cd` を外して実行するのも含む)、拒否されたコマンドと理由をそのまま報告する。返し方の指定(例: 問題が無ければ 1 語だけ・決まった JSON だけ)があっても、拒否があったら返答にそれを書き足す

**反復の数え方**: 無人では、do-task の Phase 5(実装起因)と Phase 5.5(確認の失敗)からの差し戻し(相手に返して、やり直してもらうこと)も ITER を増やし、`--max-iter` の判断を仰ぐ点に数える(判断を仰ぐ点に届かないまま、時間切れまで回らないように)。

**外部の委託**: 外部 implementer は使わない(内蔵 implementer で走り、そのことを報告する — S2・D5)。確認が要る外部レビュアー(`secret_paths` があるときの確認・`--command` の明示承認)は起動せず、内蔵編成で続行して報告する(D15)。

## 4. 人に確かめる場面の表

ship-task・do-task・update-doc と、do-task の references(base-commit.md・diff-snapshot-call.md・external-runners.md・review-protocol.md)が人に確かめる場面のうち、無人の経路で実行されうるものを網羅する。発見元の候補モード(data-audit・create-task の `--candidates --unattended`)で人に確かめる場面は、[candidate-mode.md](../../create-task/references/candidate-mode.md) の置き換えの表が正本(この表には載せない)。

| # | 場所 | 対話時 | 無人 |
|---|---|---|---|
| S1 | ship-task Phase 0 の 3(作業ツリーの清潔性) | 無関係な未コミット変更 → 続行可否を確認 | 失敗扱い(使い捨ての worktree には無いはずの状態) |
| S2 | ship-task Phase 0 の 6(外部実装委託の承認) | 外部実装委託の承認が要るときだけ、先に聞く(保存した選択で決まるときは聞かない。external-runners.md §12-10) | 求めない。保存した選択も読まない(`implementer-choice.py` を呼ばない)。内蔵 implementer で走り、そのことを報告する |
| S3 | ship-task Phase 1(確認・分割の提案) | create-task の確認・分割の提案 | 起きない(`--task` で Phase 1 を飛ばす) |
| S4 | ship-task Phase 2(続行判定ゲートの 1〜6) | 停止して設計書を返す | 保留。要件不明は「実装の分岐を左右しない」と言い切れないヒットも保留にする。構造の理由で本文ダイジェストを算出できないときは、前提の検査で既に失敗扱い |
| S5 | ship-task Phase 3(/do-task の停止) | 停止し、実装 commit だけ残す | do-task が返した分類に従う(下の注)。停止時に実装 commit だけ残すことはしない |
| S6 | ship-task Phase 4(/update-doc の未完了・未承認) | 停止する | 失敗扱い(`完了_` への改名後の停止) |
| S7 | ship-task Phase 5(push・PR 作成と、push・PR をしないとき) | push・PR をしないとき(gh が無い等・`--no-pr`)は、コマンド列を示す | 同じ(結末 `縮退`。push もしない)。PR の作成先を確かめられない(origin の判定の `repo` が null・`gh repo view` が通らない)ときも、push も PR もせずに結末 `縮退`。`gh repo view` が許可の仲介に拒否されたとき(G1)と、push・PR 作成の失敗・拒否は失敗扱い(`完了_` への改名後の停止) |
| S8 | ship-task Phase 0 の 4・Phase 1(作業ブランチの作成) | 先行する commit の一覧を示して続行を確かめる。続行しないなら停止 | 確かめない。報告と PR 本文に載せて続ける |
| S9 | ship-task Phase 0 の 2′(発見のイテレーションの前提。discover-mode.md §4) | `--unattended` が無ければ停止し、各発見元を直接呼ぶよう案内する | 前提を 1 つでも欠ければ失敗扱い(G3) |
| S10 | 発見のイテレーションの公開の確認(data-audit だけ。discover-mode.md §5) | 起きない(`--discover` は無人専用) | 非公開と確かめられなければ、発見元を呼ばずに結末 `候補なし`(失敗扱いではない) |
| S11 | 発見のイテレーションの工程 D2(候補モードの返り値。discover-mode.md §7) | 起きない | 結果の行が `失敗扱い`・無い・照合に通らない → 失敗扱い(G2) |
| S12 | 発見のイテレーションの工程 D3(候補 0 件。discover-mode.md §6) | 起きない | ブランチ・commit・PR を作らずに、結末 `候補なし` |
| S13 | ship-task Phase 3・4 の commit の直前(index に状態ファイル) | PR に入る旨を示し、外すか残すかを確認 | 確認しない。§7 の照合(index に除外対象が無い)に通らなければ失敗扱い(G2) |
| S14 | ship-task Phase 4.5(取り込み) | 衝突を解けない・取り込みの後のレビューが未収束・品質ゲートが赤なら停止する。判断を仰ぐ点は人に聞く | 起きない(無人のイテレーションは取り込みをしない) |
| D1 | do-task 原則 3 | 設計と実態がずれたら、MD を更新するかユーザーに確認 | 保留(MD を更新しない) |
| D2 | do-task 原則 4・Phase 6・review-protocol.md の「反復の終了条件とセーフティ」 | 判断を仰ぐ点(`--max-iter` 到達・同一指摘の 2 回連続残存)→ 判断を仰ぐ | 保留。Phase 5・5.5 からの差し戻しも数える(§3) |
| D3 | do-task 検証のみモード | 修正に進むかはユーザーが決める | `--unattended` とは併用しない(失敗扱い) |
| D4 | do-task Phase 0 の 1(対象タスク) | 候補が複数 → ユーザーに確認 | ship-task からはパスが必ず渡る。単独で呼ぶときもパスを必須にし、無ければ候補の選択より前に失敗扱い。単独で呼ばれたときは R を最後の設計レビューの行の `本文` とも照合し、不一致・行が無い・`本文` が無い・`算出不能` なら保留(§1) |
| D5 | do-task Phase 0 の 2・Phase 3 の「外部に解決されたとき」の 2 | 外部実装の明示承認(保存した選択と聞き直し。external-runners.md §12-10) | 外部に解決しない(内蔵に決まる。理由を報告)。保存した選択も読まない(`implementer-choice.py` を呼ばない) |
| D6 | do-task Phase 0 の 3 → base-commit.md の事前検査 | exit 22 → 一覧を提示して承認を得る(ident 等の属性で常に exit 22 になるリポジトリの報告を含む) | 失敗扱い |
| D7 | do-task Phase 0 の 3(未コミット変更) | 続行可否を確認 | 失敗扱い |
| D8 | do-task Phase 0 の 5 → base-commit.md の代替基準 | 『基準不明』→ 実装開始前の commit をユーザーが指定 | 保留。ただし git の失敗(`rev-list`・`merge-base` などの rc ≠ 0)で基準不明になったときは失敗扱い |
| D9 | do-task Phase 3 の「外部に解決されたとき」の 6・7 | 外部の比較不能・判断待ち → 人の判断を仰ぐ | 起きない(外部 implementer を使わない) |
| D10 | do-task Phase 4 の 1 → diff-snapshot-call.md | exit 22 → 承認を得る / 契約外の終了コード → 停止 | 失敗扱い |
| D11 | do-task Phase 5(環境起因) | 自力で直せない → ユーザーに報告 | 失敗扱い |
| D12 | do-task Phase 5.5(確認を実行できないときの既定) | 確認を依頼して結果待ちにする | 既定どおり実施不能(確認を提示して応答を受け取れない実行)。変更しない |
| D13 | do-task Phase 6 → review-protocol.md の「team-lead トリアージ」 | needs-user → ユーザーに確認 | 保留 |
| D14 | review-protocol.md の死活監視 M4 | エスカレーション | 失敗扱い |
| D15 | do-task Phase 6 → external-runners.md §5・§9-3 | `--command` の明示承認 / `secret_paths` があるときの明示確認 | 起動しない。内蔵編成で続行して報告する |
| D16 | do-task Phase 7 の 2・中断 | 未承認 → 中断。長期保留なら `保留_` を提案し、合意があれば改名(/ship-task から呼ばれたときはしない) | 保留(改名と commit は ship-task) |
| D17 | do-task Phase 7 の 3 | `完了_{名}.md` が既に在る → 停止 | 失敗扱い |
| D18 | do-task 原則 6 | 独立レビュアーを起動できない → レビュー未完了を報告 | 失敗扱い(環境) |
| D19 | do-task Phase 4 の 1 → diff-snapshot-call.md(sparse-checkout の NOTE) | sparse-checkout の心当たりがユーザーに無ければ、改竄として扱い続行しない | 失敗扱い(無人では心当たりを確かめられない) |
| U1 | update-doc Phase 4(事前確認) | `--yes` でなければ事前確認 | 確認しない(無人は `--yes` を含む。ship-task は元々 `--yes` を渡す) |
| U2 | update-doc Phase 5 の 4(判断を仰ぐ点) | 判断を仰ぐ | 止まって「未承認」で返す(ship-task は S6 で失敗扱い) |
| G1 | どこでも | 許可の要る操作が拒否された | 保留のガードを満たせば保留、満たさなければ失敗扱い(§3)。発見のイテレーションと候補モードでは、常に失敗扱い(保留が無い) |
| G2 | ship-task・do-task | イテレーションの中の照合に通らない(本文ダイジェスト・基準行・未追跡一覧・HEAD・ブランチ・index・commit の後の中身・git 設定のダイジェスト〈`git-config-digest.py` の `--expect` が exit 0 でない〉・origin の判定。§7。発見のイテレーションは discover-mode.md §7 の表) | 失敗扱い(改竄ガード) |
| G3 | ship-task Phase 0 | 無人の前提を欠く(§1。発見のイテレーションの前提は discover-mode.md §4) | 失敗扱い |
| G4 | ship-task・do-task | イテレーションの中で控える値(§7)を失った(文脈の圧縮など) | 失敗扱い。条件 ⑤ の例外が読む報告の値(ship-task Phase 0 の 4)も同時に失うので、D8 の保留より G4 を優先する |

**S5 の注**(do-task が返す分類)

| do-task の停止 | 無人 |
|---|---|
| 品質ゲートが赤(実装起因) | 差し戻しを繰り返し、判断を仰ぐ点に達したら保留 |
| 品質ゲートが赤(環境起因) | 失敗扱い(D11) |
| スコープ縮小の差し戻しが解決しない・レビュー未収束 | 保留 |
| 結果待ち | 起きない(D12) |
| 完了処理の停止 | 失敗扱い(D17) |

表に含めないもの(無人では通らない): external-runners.md の §1(信頼モデルの説明)と §12(実装経路。D5・D9 が扱う)/ do-task の完了報告の「コミットはユーザーが求めた場合のみ」(commit は ship-task が行う)/ ship-task 原則 2 と Phase 2 の正規表現の中の語(人に確かめる場面ではない)。人に確かめる場面を足すときは、この表にも行を足す。

## 5. 保留の手順(ship-task。無人だけ)

**ガード**: 手順 1 で、何も書き換える前にすべて確かめる。1 つでも満たさなければ、保留せず失敗扱いにする(作業ツリーと index はそのまま)。

- git 設定のダイジェストが控える値のまま(`python3 {ship-task の}scripts/git-config-digest.py --dir=<管理ルート> --expect=<控える値>` を単独で実行し、exit 0。§7 の commit の手順の最初の照合。ガードの最初に実行する)
- 現在のブランチが、このイテレーションで ship-task が作った作業ブランチである(`git symbolic-ref --quiet HEAD` = `refs/heads/<作業ブランチ>`)
- HEAD = 最後に知る HEAD(§7)
- タスク MD が `進行中_` である
- 本文ダイジェスト = R(イテレーションの中で書き換えられた本文を commit しない)
- タスク MD の `進行中_` のパスが、追跡済みの通常ファイルである(`git ls-files --error-unmatch -- ':(literal)<dir>/進行中_{名}.md'` が rc 0、かつ `[ -f ]` で `[ ! -L ]`)。保留時も開始時の追跡対象との一致を保つため
- do-task が基準を決めた後なら(再開で再利用した場合を含む): ヘッダの基準行 = 保持した基準 / 未追跡一覧が保持した状態のまま(「有り」ならファイルの sha256 が一致する。§7)
- index に除外対象(§7)が無い
- `保留_{名}.md` が無い(`[ -e ] || [ -L ]` でない)

**手順**: 手順 2 以降の段で失敗しても失敗扱い。

1. ガードをすべて確かめる
2. 元の開始 state から `take --phase hold` を作る。`attest --hold-reason <人に確かめる場面の番号で始まる停止条件> --hold-next <人が次にすること>` で未承認根拠を固定する。
   停止条件は「番号: 中身」で書く(例: `S4: 承認の後に本文が変わった`)。中身は、そのイテレーションで当たった理由を一言で書く。§4 の表の行を目安にする。S4 なら、当たった続行判定の項目の名前から書く(例: `6 本文の照合` → `承認の後に本文が変わった`)。
   `finalize --transition pending` が template と同じ保留の行を 1 行だけ生成する。自由な追記はしない。期待バイトと hash を保持する。
3. 改名先不存在を再確認し、元モードを保って期待バイトを `保留_` のパスへ適用し、旧パスを除く。まだ index は変えない。
   `verify --mode pre-stage --task-transition pending` に期待バイト・根拠の保持値を渡す。全共通引数は `review-protocol.md` に従う。
4. `git add -- ':(literal)<dir>/保留_{名}.md'` と `git rm --cached --ignore-unmatch -- ':(literal)<dir>/進行中_{名}.md'` で新旧パスを stage する。
5. do-task が Phase 3 に入った後に止まった場合は、次の集合を stage する(do-task の Phase 4 の diff スナップショットの対象と同じ考え方)
   - 集合の元: `git diff --name-only -z --no-renames <基準>`(基準コミット〈作業を始めた時点のコミット〉からの追跡差分)と `git ls-files -o --exclude-standard -z`(未追跡)
   - 除くもの
     - 基準時点の未追跡一覧(基準行の `未追跡一覧` のファイル)にあるパス。手順 1 で確かめた一覧だけを使う。保持した状態が「無し」なら除外に使わない(後から現れたファイルも使わない)
     - `secret_paths`(§7 の除外対象の和集合)にマッチするもの
     - `.claude/` の状態ファイル(§7 の除外対象)
     - タスク MD の新旧のパス(`進行中_{名}.md`・`保留_{名}.md`。手順 3・4 が扱う。旧パスは手順 3・4 で作業ツリーにも index にも無いので、渡すと `git add` が rc 128 で止まる)
     - 作業ツリーにも index にも無いパス(`[ -e ] || [ -L ]` が偽で、`git ls-files --error-unmatch -- ':(literal)<パス>'` も失敗する。implementer の `git mv` の旧パスなど。削除は既に stage されている)
   - 残りを `git add -- ':(literal)<パス>' …` で stage する。作業ツリーから消えた追跡ファイルは、これで削除として stage される
6. commit の直前の照合(§7。index に除外対象が無いことを含む)を通してから、§7 の `--expect` つきの commit の 1 行で commit する。メッセージは実装 commit と同じ規約で推定する。直後の照合(§7)も行う。push はしない
7. `git status --porcelain=v1 --ignore-submodules=dirty` が空でなければ、残ったパスを報告する(`loop.sh` はその worktree を残す)

**無人の実装 commit・doc commit の集合**

- 実装 commit: 手順 5 と同じ集合。タスク MD は `完了_{名}.md` のパスを `git add` し、`進行中_` の旧パスは除く
- doc commit: update-doc が変えたファイル。`secret_paths`(§7 の除外対象の和集合)と `.claude/` の状態ファイルは除く
- どちらも、commit の手順の最初・直前・直後の照合(§7)を通す
- stage する集合が空なら、その commit の手順を行わない(照合もしない)。update-doc が何も変えなかった doc commit で、`git commit` の rc 1 を失敗扱いにしないため
- 対話の commit の選び方(「ソースコードとタスク MD を 1 commit にまとめる」)は変えない

**補足**

- 対話モードの停止は従来どおりで、タスク MD を stage しない。無人のこの手順は、その契約の読み替え(design §2)
- 停止時に「実装 commit だけ残す」ことはしない。保留なら保留の手順の 1 commit だけを足す。失敗扱いなら、止まった時点から commit しない(それまでの commit は残る。§6)
- 保留から人が再開するには、`git mv` で `保留_` を `進行中_` に戻し、その改名を commit してから /do-task を実行する
  - 戻すのは、do-task の候補が `進行中_*.md` で、Phase 7 が `進行中_` → `完了_` の改名を前提にしているため
  - commit するのは、未 commit の改名が残ると、do-task の Phase 0 の 3(D7)で未コミット変更として止まるため

## 6. 失敗扱い

- その場で止まる。止まった時点から先の改名・保留の行・commit・push をしない
- 作業ツリーには触らない。未 commit の変更も、調べる材料として残す
- 本文ダイジェストの不一致で止まったときは、タスク MD の差分(`git diff -- <タスク MD>`。未 commit なら作業ツリーとの差分)を報告に添える
- commit の直後の tree の不一致で止まったときは、控えた tree と `HEAD^{tree}` の差分(`git diff --name-status <控えた tree> HEAD^{tree}`)を報告に添える(hook が何を変えたかを人が見られるように)
- 止まる前にできたものは残る: 作業ブランチ(以後そのタスクは `loop.sh` に拾われない)・実装 commit・doc commit・保留の commit(commit の直後の照合に通らなかったとき)・origin の作業ブランチ(push の後に PR の作成で失敗したとき)・未 commit の保留の行と期待バイト適用による改名(保留の手順の途中で失敗したとき)
- `loop.sh` は worktree を残し、以後そのタスクを拾わない(design §5-1 の例外)。発見のイテレーションでは、以後その発見元を回さない(残るものは discover-mode.md §9)
- 失敗扱いになるもの
  - 表で「失敗扱い」とした点
  - 一般則の後半(環境・リポジトリの状態・ツールの異常、`完了_` の後の停止)
  - 保留のガードを満たさない場合
  - 保留の手順の途中の失敗

## 7. イテレーションの中で控える値と照合(改竄ガード)

### review/commit 照合

無人のイテレーションも [review-protocol.md](../../do-task/references/review-protocol.md#reviewcommit-照合) の全工程を通す。
実装前の `start`→`take`→snapshot→`seal`→review→直接検証→`attest`→`finalize`→stage→commit の順序を守る。
source と doc は別 state。保留は元の開始控えから `take --phase hold` を作り、UNAPPROVED の根拠で保存する。
共通 ERE と、`START`/`STATE`/`TARGET`/`REVIEW_BINDING`/`CHECKS`/`EVIDENCE`/`EXPECTED_TASK` の各 hash をセッションに保持する。
state 内の値から保持値を再構成しない。全入口は `precheck` を通し、無人では `--accept` を使わない。

stage 前は `verify --mode pre-stage`、stage 後と commit 直前は `--mode stage`、commit 後と push/PR 直前は `--mode commit`。
task 改名時は全 mode に task 遷移・期待バイト・根拠の保持値を渡す。文書は task 改名なしで同じ mode を使う。
対象以外の状態名 MD、秘密除外集合、review 入力、対象集合、index/tree の不一致は失敗扱い。
ignore/ignored と品質入口の変更を開示し、直接実行した clean checkout の結果で確認する。
PR の検証欄は `pr-evidence` の出力だけを使い、書換可能な task 記録から APPROVED・実施済を採用しない。

この節はタスクのイテレーションの値と照合。発見のイテレーションは、[discover-mode.md](discover-mode.md) §7 の控える値と照合の表を使い、R を持たない(git の安全用のオプション・「push の直前」・除外対象は、この節と同じ)。

**控える値**(セッション文脈に保持し、報告にも書く)

| 値 | 取る者と時点 |
|---|---|
| R(本文ダイジェスト) | ship-task: Phase 0 の前提の検査 / do-task: 自分の Phase 0 |
| git 設定のダイジェスト(`git-config-digest.py` の出力 `sha256:<64 桁>`) | ship-task: Phase 0 の前提の検査(§1。ブランチを作る前に、origin の判定より先に算出する) / do-task: 自分の Phase 0 の手順 3 の後(`--branch` でブランチを作る段の後)。do-task は、ship-task から呼ばれたときも単独のときも、自分で算出した値を持つ |
| origin の判定(`origin-repo.py` の出力の `origin`・`same`・`vcs`・`repo`・`form`。`reason` は比べない) | ship-task: Phase 0 の前提の検査(§1。git 設定のダイジェストの後)。push する ship-task だけが持つ |
| 作業ブランチ名と作成時の sha | ship-task: ブランチを作ったとき / do-task: 自分の Phase 0 の手順 3 の後(`--branch` でブランチを作る段の後)の現在のブランチ(`git symbolic-ref --quiet HEAD`。単独で detached HEAD から呼ばれたときは「無し」を保持し、無しのままであることを確かめる) |
| ship-task が最後に知る HEAD | ship-task: ブランチを作ったとき(= 作成時の sha)。以後は自分の commit のたびに更新する |
| do-task の開始時の HEAD | do-task: 自分の Phase 0 |
| 基準の sha | do-task: Phase 0 の手順 5 で基準が決まったとき(新しく書いた値、または再開で再利用した基準行の値) |
| 未追跡一覧の状態 | do-task: 同じ時点。基準行に `未追跡一覧: <sha256>` があり、そのファイルがあって sha256 が一致すれば「有り(sha256)」。基準行に欄が無い(代替基準など)、またはファイルが無ければ「無し」(base-commit.md の再開の契約どおり、一覧なしで続ける)。ファイルがあって一致しなければ失敗扱い |

**照合**: 次の時点で行う。1 つでも通らなければ失敗扱い(G2)。算出できない(exit 1・2)も通らないとみなす。

| 時点 | 照合すること |
|---|---|
| do-task の Phase 4 の各回(implementer から戻るたび)と、Phase 7 の手順 1 の前 | 本文ダイジェスト = R / git 設定のダイジェスト: `python3 {ship-task の}scripts/git-config-digest.py --dir=<管理ルート> --expect=<控える値>` が exit 0(do-task の値) / 現在のブランチ = 保持した作業ブランチ / HEAD = do-task の開始時の HEAD(イテレーションの中で commit するのは ship-task だけ) / ヘッダの基準行 = 保持した基準 / 未追跡一覧が保持した状態のまま(「有り」ならファイルがあり sha256 が一致する。「無し」なら後から現れたファイルを使わない) |
| ship-task の各 commit の手順の最初(実装 commit・doc commit・保留の commit。stage の前。保留の commit では §5 のガードの最初) | git 設定のダイジェスト: `python3 {ship-task の}scripts/git-config-digest.py --dir=<管理ルート> --expect=<控える値>` を単独で実行し、exit 0 |
| ship-task の各 commit の直前(実装 commit・doc commit・保留の commit) | 本文ダイジェスト = R / 現在のブランチ = 作業ブランチ / HEAD = 最後に知る HEAD / index に除外対象が無い(`git diff --cached --name-only -z --no-renames` で見る。stage 済みのものも commit に入るため)。通ったら、stage を終えた index の tree を `git write-tree` で控える。commit は `python3 {ship-task の}scripts/git-config-digest.py --dir=<管理ルート> --expect=<控える値> && git commit -F .claude/reviews/<名>` の 1 回の Bash で実行する(メッセージのファイルは `Write` で置く — §3 の 10) |
| ship-task の各 commit の直後 | `HEAD^{tree}` = 直前に控えた tree(commit の hook がソースや除外対象を書き換え・stage した場合を捉える)/ `git -C <管理ルート> show HEAD:./<タスク MD の管理ルート相対パス> \| python3 <task-digest.py> -` = R(パスは commit の後のパス。実装 commit・doc commit は `完了_`、保留の commit は `保留_`。直前の照合は作業ツリーを読むので、index に別の本文が stage されていた場合を捉える)/ 現在のブランチ = 作業ブランチ。通らなければ、commit は残ったまま失敗扱い。通れば、最後に知る HEAD を更新する |
| ship-task の push の直前(Phase 5 の PR の前の確かめの後) | ① git 設定のダイジェスト: `python3 {ship-task の}scripts/git-config-digest.py --dir=<管理ルート> --expect=<控える値>` を単独で実行し、exit 0 ② origin の判定: `python3 {ship-task の}scripts/origin-repo.py --dir=<管理ルート>` をもう一度実行し、exit 0 で 6 欄(`push_url_sha256`を含む)が控える値と一致 / `git rev-parse refs/heads/<作業ブランチ>` = 最後に知る HEAD / 現在のブランチ = 作業ブランチ ③ push/PR は保持したレビュー済み SHA を `publish-guard.py` へ渡し、helper の直前 digest/origin 照合と exact refspec を使う |

- 表の `<控える値>` は、照らす者(ship-task・do-task)が自分で持つ git 設定のダイジェストの値。`<管理ルート>` は管理ルートの絶対パス(タスクのイテレーションでは profile の `root` と同じ)。`git-config-digest.py` の `--expect` は exit 0(一致)だけが通る(1 = 不一致、2 = 算出できない)。commit は `--expect` と `&&` でつないだ 1 行にし、rc が 0 以外なら失敗扱い。公開は `publish-guard.py` が保持した origin 判定と設定ダイジェストを照合してから、レビュー済みの完全 SHA を送る。どちらも照合に通らなければ実行しない
- 照合・index・commit・公開の Git 呼び出しには、`base-commit.md` が定める Git の安全用のオプション(`--no-pager --no-replace-objects`、hook/fsmonitor/GPG/LFS filter の無効化)を付ける。品質確認は hook に委ねない。公開は `publish-guard.py` だけが行い、保持 SHA を source にした完全 refspec、origin/digest の直前照合、remote SHA と PR 実体照合を行う
- **限界**: 同じ利用者権限の任意プログラムは hook の環境変数・helper・Git 設定を直接差し替え得る。hook は、`loop.sh` が起動した CLI の通常の `git push` を固定の送り先へ狭め、helper は送信直前と送信後を照合するが、同 UID の任意コードを隔離しない。レビュー済み SHA と公開結果は親が worktree 外で保持し、異常時は PR を自動で閉じず URL を人へ報告する。
  成立条件は、起動した CLI が同じ OS 利用者として任意プログラムを実行できること、影響は仲介外の Git/`gh` 実行である。Git の安全用のオプション・固定 SHA・remote/PR 照合が防ぐのは helper 自身の公開経路だけである。親は worktree 外の保持値とログを照合し、信頼できない実装を同 UID で実行しない運用にする。
- **除外対象**: `secret_paths`(この項の和集合)にマッチするものと、`.claude/` の状態ファイル。状態ファイルは `diff-snapshot.sh` の既定除外と同じ集合(`.claude/reviews/`・`.claude/grasp.md`・`.claude/settings.local.json`・`.claude/.understand-project-done`)。追跡対象の設定(`.claude/project-profile.yml`・`.claude/rules/` など)は除外しない。`secret_paths` は、基準 B・開始時 S・現在の profile の `secret_paths` と既定 3 要素の和集合で読み、作業ツリーの profile の値だけで決めない。**B が未確定の開始前は S だけを保持して使い、B が確定した後は B+S を使う。発見のイテレーションは開始時 S0 を使う。現在 profile は各 commit と各照合の時点で安全に読み直す。** B と S は保持した完全 OID を `--secret-profile-ref` で snapshot に渡す。開始時は作業ブランチを作る前に保持する。現在 profile の安全な読取、空ツリー、PyYAML、不正な参照・要素の停止は [diff-snapshot-call.md](../../do-task/references/diff-snapshot-call.md) に従う。基準側にだけある要素も報告に列挙する。
- 照合の理由
  - Phase 7 の前の照合は、Phase 5 の format ゲートなどが本文を変えたまま完了にしないため(単独で呼ばれた do-task には ship-task の commit 前の照合が無い)
  - 基準行と HEAD の照合は、implementer が実装を commit して基準行をその commit へ進め、レビューの diff から実装を消す経路を防ぐため
  - ブランチの照合は、implementer が同じ sha で別ブランチへ切り替え、ship-task の commit を作業ブランチの外に入れる経路を防ぐため
  - git 設定のダイジェストと origin の判定の照合は、イテレーションの中で書き換えたローカルの git 設定(`remote.origin.push`・`remote.origin.pushurl`・`core.hooksPath` など)で、ship-task 自身の add・commit・push が別の送り先・別の ref・差し替えた hook に従う経路を、実行の前に防ぐため。`loop.sh` のイテレーションの後の照合(`loop.md` §4)は push の後にしか見つけず、`loop.sh` を通さない起動には無い。do-task の Phase 4 の各回は、イテレーションの中の書き換えを最初に見つける時点。commit の手順の最初に設定を照合し、`git add`・`git mv`・`git status` を含む各 Git 呼出は共通の安全用のオプションで hook・fsmonitor・署名を無効にする。commit 直前は `--expect` と `&&` の 1 行で再照合する。公開 helper はローカルの固定 ref/SHA、origin、設定ダイジェストの順で照合してから保持 SHA を送る。helper が起動する Git とローカル照合の子プロセスには 30 秒の打ち切りがある
- push は、すべての照合に通った後にだけ行う
- 無人の push は、完全な refspec と `--no-follow-tags --recurse-submodules=no` で実行し、`-u` を付けない(字面は ship-task の Phase 5。発見のイテレーションは discover-mode.md §8)。完全な refspec と 2 つのフラグは、イテレーションの前からある設定(global・ローカル)の `remote.origin.push` の写像・`push.followTags`・`push.recurseSubmodules` で、送り先の ref と送る ref が変わらないようにするため(design §7-3)。イテレーションの中の書き換えは、git 設定のダイジェストの照合が捉える。`-u` を付けないのは、push が共有の `config` に項目(`branch.<作業ブランチ>.*`)を足さないようにするため(design §7-3)。無人のイテレーションは作業ブランチの追跡を使わない(PR は `--head` で作り、`loop.sh` は `ls-remote` と remote-tracking ref を見る)。`loop.sh` のイテレーションの後の照合(loop.md §4)は、共有の `config` への追加を許さない
- 無人の作業ブランチは `git switch --no-track -c <作業ブランチ>` で作る(ship-task の Phase 0 の 4・discover-mode.md §6)。利用者の設定の `branch.autoSetupMerge`(`always`・`inherit`)で共有の `config` に項目が足され、git 設定のダイジェストの照合を誤って落とさないため
- do-task が単独で呼ばれたときは、R を最後の設計レビューの行の `本文` とも照合する(通らなければ失敗扱いではなく保留。§1)
- **値を失ったとき**(文脈の圧縮など)は失敗扱い(G4)。設計レビューの行や作業ツリーから読み直さない。どれも implementer が書けるため
- do-task は、無人の implementer への委託プロンプトで、タスク MD の本文の変更と git の書き込み操作を禁じる(文面は do-task の Phase 3)。無人の do-task は本文だけを契約とし、ヘッダ・追加修正記録の注記で完了条件を変えない(do-task の「無人モード」。原則 3 のタスク MD の更新もしない — D1)。除外 1 の行と追加修正記録の節は照合で守れないため(限界 ②)
- 対話モードの do-task は R との照合を足さない(原則 3 で team-lead が本文を直すことがあるので)。代わりに、内蔵 implementer への委託ごとに、委託の直前に控えた値と照らす(do-task の対話の本文の照合。不一致は人に確認し、失敗扱いにしない)

## 8. 保留の行と、人が次にすること

保留の行の書式・照合パターンは template の記法の規約。保留の行は「記録あり」に数えないので、do-task の新規着手の条件 ② と再開判定の (C) を崩さない。do-task の途中で止まったイテレーションには、do-task 自身の記録(ヘッダの基準行・`- [x]`・中断の記録)が残るので、再開判定は (A)(B)(C) で働く。

`<人が次にすること>` の例(どれも、先に `保留_` を `進行中_` へ `git mv` で戻して commit する — §5 の補足):

- needs-user・本文の変更・設計レビューの行が無い・`本文` が無い → 本文を直し、/create-task で設計レビューをやり直す
- 判断を仰ぐ点 → 残った指摘を判断し、/do-task で再開する
- 基準不明 → 実装開始前の commit を指定し、/do-task で再開する
- 再び無人に回すには、デフォルトブランチ側の MD を直し、作業ブランチを消す(手順の詳細は `loop.sh` の朝の報告に置く)

## 9. 受け入れる限界

- `loop.sh` が実装・発見のために起動した CLI では、その環境でホストの自動メモリを無効化する([loop.md](loop.md) §4、#107 H32 / #151)。直接この skill を起動するときには付かない。利用者設定や既存メモリは変更・削除しない。通常のファイル操作による同じ置き場への読み書き、利用者の hook、環境を変更した別プロセスや別種の永続メモリは防がない。これは任意の書き込みを防ぐ隔離ではない。Linux の隔離した実ホストで読み込み・保存への効果を確認した。確認条件と未確認の組み合わせは同 §8。

- ① 行も本文も、タスク MD を書ける者なら書ける。本文ダイジェストは署名ではなく、検出できるのは「イテレーションの中の変更」と「承認後の本文の変更」まで
- ② 除外 1 の 3 種の行と追加修正記録の節は、書き足し・書き換え・削除を検出しない。そのため無人の do-task は、本文だけを契約にする。ただし、末尾まで閉じないコードフェンスは記録節の内外を問わず算出不能(exit 1・stdout は空)になる。記録節の未閉鎖フェンスで後続本文を除外する H9 は拒否し、開始時は前提の検査(§1)、イテレーションの途中は照合(§7)で失敗扱いにする。正常に閉じた記録節内のフェンスは従来どおり除外する
  - 対応外の字下げのフェンスも算出不能になる(H10)。フェンスの外で、半角スペース 4 個以上かタブを含む字下げの直後に、同じバッククォートかチルダが 3 個以上続く行を拒否する。閉鎖の有無にかかわらず、記録節を除外する前に全体を検査する。開始時は前提の検査(§1)、イテレーションの途中は照合(§7)で失敗扱いにする。
  - 期待出力の囲みは半角スペース 0〜3 個で書く。正常な囲みの中にある字下げ文字列は受理し、本文内の空行やチェック状態の変更は値に反映する。記録節内の正常な囲みは除外する。この検査は Markdown 全体の解析ではなく、リスト・引用・字下げコードの構造は判定しない。拒否条件の正本は [task-template.md の記法の規約](../../create-task/references/task-template.md)。
- ③ 書き込み型の formatter が `task_dir` を整形すると、改竄が無くても値が変わる。経路と対処は次のとおり
  - イテレーションの中の format ゲート(例: markdown を整形する format スクリプト)→ 各イテレーションが失敗扱いになる
  - 人がタスク MD を commit するときの pre-commit hook の整形 → 承認後の本文の変更として、Phase 2 で止まる(無人は保留、対話は停止)
  - ship-task 自身の commit は Git の共通の安全用のオプションで repository hook を無効にして実行する。hook の整形に依存せず format ゲートで品質を確認し、tree の一致の照合は hook 以外の変更を検出するために維持する
  - 導入時の案内: format ゲートから `task_dir` を外す。commit のときに内容を書き換える hook(lint-staged の整形など)は、人が task MD を commit するときには停止条件になり得る。無人の ship-task の commit には共通の安全用のオプションが hook を無効にする。失敗の報告に差分を添えるので、整形だけの変化だと人が見分けられる
- ④ 除外 1 は 3 種の行だけなので、それ以外のヘッダの行(`> **関連**:`・`> **注意**:` など)を承認後に書き換えると、Phase 2 で止まる(設計レビューのやり直しが要る)。ヘッダにも設計の中身(品質維持契約・短縮判定など)があるため、丸ごとは外さない
- ⑤ コードフェンスの中にチェックボックス形の行(テンプレートの引用・期待出力の見本など)を持つタスク MD は、無人では完了できない。do-task の集計(`grep -cE '^\s*- \[[ xX]\]'`・`grep -cE '^\s*- \[(x|X)\]'`)は、フェンスの中の行も数えるため
  - `- [ ]` の見本: Phase 7 の手順 1 で全部に印を求めるが、フェンスの中に印を付けると本文ダイジェストが変わり、照合で失敗扱いになる
  - `- [x]` の見本: 着手の段階で `- [x]` として数えられ、新規着手の条件 ①(`- [x]` が 1 つも無い)が崩れ、再開判定の (B) も成り立つ。そのため新規着手にならず『基準不明』になる(無人では保留 — D8)
  - do-task の集計は対話の挙動に関わるので変えず、限界とする。create-task は、無人に回すタスク MD のフェンスの中にチェックボックス形の行(`- [ ]`・`- [x]` とも)を書かない
- ⑥ ローカルの git 設定の照合(§7 の git 設定のダイジェストと origin の判定)。発見のイテレーションも同じ(discover-mode.md §10)
  - `git-config-digest.py` 単独では、`include` の先の中身・`.git/hooks/` の中のファイル・相対の `core.hooksPath` の先(作業ツリー内の versioned な hook)の中身を照合しない。`loop.sh` の状態観察は別に、開始時に保持した既知の有効 config graph と hook の metadata・通常ファイル内容 hash を有界に再検査する。利用者側の global/XDG/system とその `include` 先は §0 の設定とスクリプトの比較(無人ループを始めたときと今で、設定とスクリプトが同じかを比べる検査)でも守る。
  - `git-config-digest.py` 単独では利用者の global・XDG の設定を照合しない。これらは §0 の設定とスクリプトの比較で守る。無人の push の字面(§7)は、イテレーションの前からある global の `remote.origin.push`・`push.followTags`・`push.recurseSubmodules` の効き目を受けないが、`push.pushOption`・`credential.helper`・`http.*` の効き目は受ける。hook は共通の安全用のオプションで無効にする。origin の判定の再実行が捉えるのは、URL の解決の変化だけ。
  - 配布元 helper とコピーは §0 で照合する。観測間だけ変えて戻す操作と、保持値自体への同じ UID の攻撃は検出保証外(`loop.md` §4)。
  - Git の専用検査は `git config`・共有状態を変える subcommand と、固定の無人 push 以外の push 形式を拒否する。Python・Bash など任意プログラムを許可すると同じ利用者権限の範囲では回避できるので、照合は ship-task 自身の add・commit・push が書き換えられた設定に従う経路も防ぐ。公開 helper は保持した origin 判定と固定 repository を照合し、送信後の remote SHA と作成 PR 自身の repository/head/base/SHA も確認する。
  - 照合と実行の間の書き換え: commit は `--expect` と `&&` の 1 回の Bash、push は公開 helper 内の直前照合で間を縮めるが、間は無くならない。`loop.sh` の経路では、書き換えがイテレーションの終わりまで残れば、イテレーションの後の照合(`loop.md` §4)が捉える
  - 誤って失敗扱いになる構成: イテレーションの中で git の設定を書くスクリプト(husky の prepare・`git lfs install --local` など。人のチェックアウトで先に実行しておけば、同じ値の書き直しは項目の並びを変えない)/ 利用者の global に `worktree.useRelativePaths=true` があり、単独の起動で外部レビュアーの一時ツリー(外部のレビュアーに見せるために作る、ファイル一式の一時的なコピー。external-runners.md §9-1)を初めて作るとき / イテレーションの間に、人が同じリポジトリの共有の設定を変える操作(`git push -u`・追跡つきの `git switch`・`gh pr checkout` など)をしたとき
  - github の ssh の push 先は、origin の判定の `repo` が `ssh -G`(打ち切り 10 秒・`Match exec`)の結果で決まる。前提と push の直前のどちらか一方だけで `ssh -G` が時間切れになると、`repo` が null と値の間で変わり、正しいイテレーションが失敗扱いになる
  - タスクのイテレーションで `repo` が null になる構成(ssh の設定の別名・`ssh.github.com` の 443・ホスト鍵検証を外した SSH や判定情報の欠落〈H44。条件は discover-mode.md §3〉・ローカルのパス・TLS の検証を外した https など — discover-mode.md §10 と同じ)では、各イテレーションが `縮退`(push もしない)。
    - `origin-repo.py` の `ssh -G` が利用者の ssh の設定の `Match exec` を実行しうること(discover-mode.md §3)は、タスクのイテレーションでも同じ
  - 対話の Phase 5 も公開 helper で push と PR の作成先を同じ固定 repository に結び付ける。PR は明示した `-R`・head・base で作成し、対話の追跡設定だけは検証済み送信後に付ける。無人では追跡設定を付けない
- parent-child 構成(管理ルート ≠ `root`)では無人を起動しない(前提の検査で失敗扱い)
- 同じ理由の保留が続いたら止める仕組み(許可リストの不足は全タスクで起きる)は `loop.sh` が扱う: `G1` の保留が続いたら止まる([loop.md](loop.md) §6)。ホスト側の拒否の現れ方(結果の拒否の欄)はイテレーションの報告に載せる(同 §7。形は実走で測る — 同 §8)。拒否に気づいて保留か失敗扱いにするのは、イテレーションの中の team-lead(§3)
- ローカルのデフォルトブランチが origin より先行しているときは、先行する commit を PR 本文に一覧で示すだけ(S8)。`loop.sh` は起動時に、ローカルが先行なら続けて先行する commit を報告に列挙し、遅れ・分岐なら止まる([loop.md](loop.md) §2 の 11)
