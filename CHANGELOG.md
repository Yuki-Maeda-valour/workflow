# Changelog

v4.2.0 以前は commit 履歴を参照。

## v4.56.0

### 追加

- 段階 2 の 2 機能を、Rust 実行ファイル `dev-workflow` の `loop-state`・`environment-guard`・`environment-guard-held` として配布する。Linux 2 本と Mac 共通 1 本、`SHA256SUMS`、`build-info.json` を同じ成功 run の成果物へ更新する。([Issue #542](https://github.com/Yuki-Maeda-valour/workflow/issues/542))
- `loop.sh` は、`DEV_WORKFLOW_ENGINE=rust` のときだけ、環境の照合(9 か所)と状態の観測(8 か所)に Rust 版を使う。起動時に配布物を共通入口と同じく検査して選んだ 1 本の SHA256 を控え、以後は照らした実行ファイルのバイト列を封をしたメモリ上のファイルへコピーして、そこから起動する。照らせない・起動できないときは決めた 1 行と終了 20 で止まり、旧 Python へ戻さない。
- 無人ループの回帰テストの全節を `DEV_WORKFLOW_ENGINE=rust` でも流す単位を全回帰テストに足す。節ごとの扱いと件数を固定し、legacy の単位と件数を照らし合わせる。全回帰テストの結果の行は 7 行になる。

### 変更

- 空文字・ほかの値の `DEV_WORKFLOW_ENGINE` では、`loop.sh` は起動の最初(`--prove-host`・`--dry-run` も)で `ERROR [engine]` と終了 2 で止まる。今までは保存先の解決で終了 30 だった。
- 起動時の検査の失敗は、共通入口と同じ文を理由コード `native` で出して終了 20 にする。
- 未設定・`legacy` の `loop.sh` の動きは変えない。hook・ホスト CLI の検査・`loop-permission.py`・3 つの SKILL.md の固定の読み込み器は、`rust` でも旧 Python の環境の照合のコピーを使う。
- D2 で新しく認めた旧 Python との差は 2 つ: 起動の失敗が 2 つ重なったときに先に出る診断と、書けるファイルの大きさのハードの上限が実行ファイルより小さいときに起動の前に止まること。移した 2 機能の差は、それぞれの移植で認めた差([S2L](docs/design.md#承認された差と全コマンド共通の決定)・[S2E の U1〜U7](docs/design.md#s2eに限る承認済みの差))のままである。

## v4.55.2

### 修正

- 混んだ機械で、`loop.sh` の補助 `supervisor-control` の `term`・`kill` が、生きている監督プロセスへ信号を送らずに「消えた」(終了コード 3)と戻ることがあったのを直した。信号を送る前の 2 回の読みの比較から状態の文字(`R`・`S`)を外し、PID の再利用を見分ける親 PID と開始時刻だけを比べる。信号が届かないと、イテレーションの子が残り、止める印が「残ったプロセス」になっていた。([Issue #435](https://github.com/Yuki-Maeda-valour/workflow/issues/435))

## v4.55.1

### 修正

- 本体の作業ツリーの中に別の worktree(同じリポジトリを別のフォルダに取り出した作業場所)があると、`review-guard.py` がその中のファイルを commit の対象に数え、`verify --mode stage` が必ず止まっていたのを直した。git が `<フォルダ>/` の 1 行で出す入れ子のリポジトリ(中に有効な `.git` を持つ、追跡していないフォルダ。worktree を含む)と、どの深さの `.git` も走査しない。([Issue #503](https://github.com/Yuki-Maeda-valour/workflow/issues/503))
  - 開始前からある入れ子のリポジトリは、無視されていても開始前の未追跡に名前で残す。`take` の前でも後でも、ステージすると commit の対象に入らず、`verify --mode stage` が止まる。

## v4.55.0

### 追加

- 保存した選択の読み書きと、外部に見える機密ファイルの集合(パスだけ)を出す補助スクリプト `do-task/scripts/implementer-choice.py` を足す。契約は `external-runners.md` §12-10。([Issue #501](https://github.com/Yuki-Maeda-valour/workflow/issues/501))

### 変更

- 外部の実装担当(codex)か内蔵の実装担当かの選択を、利用者の設定(既定は `~/.config/dev-workflow/implementer-choice.json`)に保存する。`features.implementer` を宣言したプロジェクトで、新しいセッションごとに聞かれなくなる。([Issue #501](https://github.com/Yuki-Maeda-valour/workflow/issues/501))
  - 会話で「codex で実装して」「内蔵で実装して」と言うと切り替わり、保存した既定も変わる。
  - 聞き直すのは、安全に関わる変化のときだけ。起動の形・外部 CLI のリポジトリの設定(`.codex/`)・外部に見える機密ファイルの集合が変わったとき、初めて使うリポジトリのとき、セッションの中で保存ファイルがほかの手で書き換わったと分かったときに聞く(そのセッションで保存ファイルを最初に読む前の書き換えは見つけられない)。
  - 外部 CLI のリポジトリの設定(`.codex/`)に symlink(別の場所にあるファイルやフォルダを指す、目印のファイル)があるリポジトリでは、承認を保存できず、毎回聞く。
  - 機密ファイルの集合を 60 秒で求められない大きなリポジトリなど、集合を求められないときも、毎回聞く。
  - 無人の実行・Issue で管理するタスク・parent-child の構成(管理用のリポジトリの下に、本体のソースが別の git としてある構成)・git でない対象は、今までどおり内蔵の実装担当だけを使う。
  - 保存ファイルを消せば未選択に戻り、次に聞かれる。

## v4.54.0

### 追加

- 役目を終えた委託先(作業を任せた AI の担当)を、工程の区切りで閉じる決まりを足す。解決表(役割の名前を、実際に使う AI の仕組みに対応づける表)に閉じる決まりの項目(軸 11)を足し、設計書に決まりと 2026-11-19 の実測を書く。([Issue #500](https://github.com/Yuki-Maeda-valour/workflow/issues/500))
- 委託する 9 つの skill の工程の区切りと完了報告の前の確かめの一覧に、閉じる行を足す。人の答えを待つ間と無人では閉じない。

## v4.53.0

### 追加

- 段階 1a で検証した `resolve-task-dir` を含む Rust 実行ファイルを配布する。Linux 2 本と Mac 共通 1 本、`SHA256SUMS`、`build-info.json` を同じ成功 run の成果物へ更新する。([Issue #450](https://github.com/Yuki-Maeda-valour/workflow/issues/450))
- 配布入口で保存先の解決を 15 通り確認する。専用の `CLAUDE_CONFIG_DIR` へ実プラグインを導入し、内容・権限・ハッシュを確かめてから起動する検査を追加する。利用者の通常設定は変更しない。

### 変更

- 保存先を解決する skill と `loop.sh` が、同じ配布の `launch.sh resolve-task-dir` を使う。未設定・`legacy` は旧 Python、`rust` のときだけ Rust を使う。空文字・未知の値は終了 2。失敗時に別の版へ自動で切り替えない。
- 引数・作業場所・標準入出力・終了値と、権限・非 UTF-8 出力の承認済みの差を維持する。旧 Python は残し、利用者への Rust・Cargo の導入は加えない。
- コピー・リンクの導入先と、無人ループが保持したプラグインからの実起動を検査する。使用直前の確認と、改変時に止める条件は維持する。

## v4.52.0

### 追加

- Rust 版を試す実行ファイル 3 本と、起動する入口 `bin/dev-workflow/launch.sh` を同梱する。Linux x86_64・arm64 と、Mac の Intel・Apple Silicon を対象とする。([Issue #443](https://github.com/Yuki-Maeda-valour/workflow/issues/443))
  - `DEV_WORKFLOW_ENGINE=rust` を指定したときだけ起動する。Linux カーネル 5.6 以上・macOS 11 以上を求め、選んだ 1 本の SHA256(内容の違いを確かめるための値)を検査する。
  - 試せるのは `--version`・`--help`・`probe --json`・`probe --self-sha256`。未設定・`legacy` は旧版を選ぶが、`probe` などの旧版は無いため、入口は終了 2 になる。空文字・ほかの値も設定エラーで終了 2 になる。
  - 既存の skill は旧版を使う。Python・PyYAML・bash の要件を維持し、利用者への Rust・Cargo の導入は加えない。Rust の失敗後に旧版を自動で実行しない。

### 変更

- `setup.sh` が skills と同じ設定フォルダの `bin/dev-workflow/` に共通実行ファイルも置くようにする。6 つの導入モードで、skills と同じ方式のリンクか、実行権限を保つコピーを使う。他の `bin/` の中身は変えない。([Issue #443](https://github.com/Yuki-Maeda-valour/workflow/issues/443))
  - `--force` なしで既存の skill を残すと版が混ざる場合は、何も変えず終了 1 で止める。以前は既存を飛ばして導入を続け、終了 0 になっていた。
  - skills と `bin/dev-workflow/` の配置先を、書き込み前に全件検査する。既存の内容・権限が同じか、同じ配布元へのリンクなら残す。
  - `--force` では管理対象の skills と `bin/dev-workflow/` をそろえて更新する。末尾のリンク切れも置き換えられるが、親フォルダのリンク切れは拒否する。
- 設定値・必要な OS と道具・導入先での試し方・失敗後の戻し方を、`README.md` と `runtime-requirements.md` に追加する。

## v4.51.0

### 変更

- コマンドを実行する意味の「打つ」(打たず・打って・打った なども)を「実行する」に言い換えた(37 ファイル・216 行。`CHANGELOG.md` の過去の節と `docs/minutes/` は直さない)。([#426](https://github.com/Yuki-Maeda-valour/workflow/issues/426))
  - 文書・製品のスクリプトの注釈・自己テストと回帰テストの名前と注釈を言い換えた。人が引数を書く意味は「入力する」(`docs/design.md`)、文を指す所は「行う」(`validate.py`)にした。
  - 利用者に見える文が変わった: `ERROR [host-proof] 補助の CLI を実行する直前に、…`(`loop.sh`)、`(以後の git を実行しない)`(`implement-guard.sh` の `hooks-changed`・`config-changed`)、外部ランナー実行記録の「読み取り専用モードで実行する」(`implement-agent.sh`)、朝の報告の行と `--prove-host` の案内。`ERROR [...]` の接頭辞と理由の名前は変えていない。
  - `validate.py` の検査 11(置き換える語)に「打つ」を足した。言い換え表(`writing-for-people.md`)・`docs/design.md` の定義の行・`AGENTS.md` の語の並びにも足した。検出のテストを `test_validate.py` に足した。
  - 変えなかったもの: 「打ち切る」「打ち消す」「打ち合わせ」「壁打ち」「抜き打ち」「決め打ち」「打ち返す」「打倒」と、「打ち直す」の定義と検査。
  - `test_issue_workflow_contract.py` の 1 行は、`CHANGELOG.md` の過去の節(v4.37.0)の字面を照らすので、旧い言い方のまま残した(文字列を 2 つに分け、行の末尾に理由を書いた)。

## v4.50.0

### 変更

- 必要な Python を 3.10 以上にした。前は場所で違った(3.8 以上・3.10 以上・「Python 3 が必要」)。テストの容器の Python 3.10.12 と同じ版になる。3.11 以降は、測ると遅くなったので採らない(根拠は `docs/testing.md` の「Python の版の決まりの根拠」)。([Issue #433](https://github.com/Yuki-Maeda-valour/workflow/issues/433))
  - 既に版で止めている所は、版の数字と文だけを変えた。終了コードと出力の形は変えない。
    - 開始前の候補走査(`pending-implementation.py scan`): `Python 3.10以上が必要です。`(終了コード 11・`unsupported-python`)。
    - 内蔵の実装担当に任せる前の確かめ(`runtime-requirements.md` のコードブロック): `Python 3.10 以上が必要`(終了コード 20)。
  - 道具の一覧(`plugins/dev-workflow/hooks/tool-requirements.tsv`)の python3 の行を、必須の 1 行(3.10 以上・補助スクリプト全般と診断)にした。前の条件つきの行(診断の 3.10)は、必須の行と同じ版になるので消した。一覧の形と、確かめのスクリプト(`tool-versions.sh`)の動きは変えない。
  - 文書の下限(`runtime-requirements.md`・`external-runners.md`・`github-issue.md`・`unattended-mode.md`・`implementation-git.md`・`docs/design.md`・`README.md`)も 3.10 以上にした。3.8 で構文解釈できる形にする決まりは、3.10 で動く形にする決まり(3.11 以降にしか無い構文や API を使わない)にした。
  - 新しく止める所は足していない。3.10 より古い Python は、セッションの始めの道具の版の確かめ(`tool-versions.sh`)が表で知らせる。
- テストの流し方: `scripts/run-all.py` が、始めに `git:` の行の後に `python: <版>` の行を出すようにした(配るものではない)。3.10 より古いと `警告:`(最後の結果の行の前にもう一度出す)、3.10 以外(3.11 以降)なら `注意:` を出す。どちらも止めず、終了コードは変えない。

## v4.49.0

### 変更

- 内部の言葉「子」「孫」を、何の子かが分かる言い方にした(44 ファイル・287 行。`CHANGELOG.md` の過去の節と `docs/minutes/` は直さない)。#420 で対象にしなかった「子」の残り。([#427](https://github.com/Yuki-Maeda-valour/workflow/issues/427))
  - K1(8 行): ship-task が呼ぶ skill を指す「子の skill」「子への継承」を「ship-task が呼ぶ skill」「ship-task が呼ぶ skill へ引き継ぐ」にした。update-doc は skill を呼ばないので「update-doc が作業を任せる AI へ引き継ぐ」と書いた。
  - K2(199 行): プロセスの「子」「孫」を「子プロセス」「孫プロセス」にした(「直接の子」→「直接の子プロセス」、「子環境」→「子プロセスの環境」など)。
  - K3(79 行): ディレクトリ・リポジトリの「子」を「下のディレクトリ」「下のリポジトリ」にした。診断計画の「親子のハッシュ値」(1 行)は「入力した計画と新しく生成した計画のハッシュ値」にした。
  - 利用者に見える文を変えた。`子の監督に必要な Linux subreaper・pidfd を使えない` → `子プロセスの監督に必要な Linux subreaper・pidfd を使えない`(`loop.sh` と `loop-supervisor.py` で同じ文)、`子の回収を確認できない` → `子プロセスの回収を確認できない`、`子リポジトリの状態を取得できない` → `下のリポジトリの状態を取得できない`、中止の文の「直接の子」→「直接の子プロセス」。`ERROR [aborted] ` の接頭辞と `**中止**` は変えない。
  - テストの名前を変えた。「子に渡す fd: …」→「子プロセスに渡す fd: …」、「外部ランナーの子を残さない」→「外部ランナーの子プロセスを残さない」、変異の名前(`u`・`v`・`y`)→「下のリポジトリで明示的に起動する Git の設定予約を外す」など(`external-runners.md` の一覧と同じ字面)。変異の記号と件数(26 通り)は変えない。
  - 変えなかったもの: 置き換える語「子起動」の定義と検査・TOML の入れ子の表の「子テーブル」「子キー」・`test_task_digest.py` の「子の項目」(別の意味。14 行)、「親」、コードの識別子・引数・環境変数・ファイルの名前・JSON のキー。

## v4.48.0

### 追加

- プラグインが使う道具(git・bash・python3・PyYAML・jq・GNU の道具など)の版を、プラグインを入れた後と版を上げた後の最初の起動で確かめ、表で知らせるようにした。足りない道具があれば、直し方を示す。起動は止めない。([Issue #431](https://github.com/Yuki-Maeda-valour/workflow/issues/431))
  - Claude Code には、プラグインの導入・更新の時に動く仕組みが無い(公式文書。2026-11-07 確認)。だから、プラグインの `SessionStart` の hook(`plugins/dev-workflow/hooks/hooks.json`)が、前に確かめた版と違う最初の起動のときだけ確かめる。2 回目の起動からは何も出さない。
  - 道具と最低の版の一覧を `plugins/dev-workflow/hooks/tool-requirements.tsv` にまとめた(正本)。確かめのスクリプト(`hooks/tool-versions.sh`。POSIX の `sh`)と、`runtime-requirements.md` の表が、同じ一覧を使う。
  - git の最低の版は 2.42(`git var GIT_CONFIG_SYSTEM`。外部の実装担当と無人ループが使う)。PyYAML は版を問わない。jq(任意)は 1.5 以上。
  - `setup.sh` も、導入の最後に同じ表を出す。終了コードは変えない。
  - 手で確かめるには `sh <プラグインのルート>/hooks/tool-versions.sh`。前に確かめた版は `${XDG_STATE_HOME:-$HOME/.local/state}/dev-workflow/tool-versions/checked-version` に残す。

### 変更

- 無人ループ(`loop.sh`)の起動の前の確かめ(`host-check.py`)に、例外を 1 つ足した。dev-workflow 自身の決まった字面の `hooks/hooks.json` だけを、空でない hook の拒否から外す。ほかのプラグインの hook と、中身が違う `hooks.json` は、今までどおり止める(条件は `loop.md` §4)。
  - 配るプラグインの中身が変わるので、この版に上げた後は、無人ループの `--prove-host` を取り直す。
  - hook は、無人ループのセッション(`DEV_WORKFLOW_LOOP_ITER` が空でない)では何もしない。

## v4.47.0

### 変更

- 内部の言葉「周」(無人ループ `loop.sh` の 1 回分の実行)を「イテレーション」にした。起動の引数(`--max-iterations`・`--iteration-timeout`)と同じ語になる。41 ファイル・841 行(`CHANGELOG.md` の過去の節と `docs/minutes/` は直さない)。([Issue #420](https://github.com/Yuki-Maeda-valour/workflow/issues/420))
  - 機械が読む結果の行の字面を変えた: `無人の周の結果: <結末> — <理由か URL>` → `無人のイテレーションの結果: <結末> — <理由か URL>`。書く側(ship-task の SKILL.md・references)と読む側(`loop-child-output.py`・`validate.py` の番号だけの理由の検査)を同じ変更で直した。結末の値と区切り ` — ` は変えない。
  - 読む側は古い字面を受け付けない。`loop.sh` は自分が置かれたプラグインを、起動した CLI に渡すので、書く側と読む側はいつも同じ版から来る。`test_loop_child_output.py` に、古い字面だけの結果から `outcome=` を出さないことを確かめるケースを足した。
  - 利用者に見える出力を変えた。止まった理由: `最大周回数(N)に達した` → `最大イテレーション数(N)に達した`、`時間予算(残り N 秒 < 周の上限 N 秒)` → `時間予算(残り N 秒 < イテレーションの上限 N 秒)`。朝の報告の見出し: `### 周 N: <タスク>` → `### イテレーション N: <タスク>`。`--help` の `--max-iterations` の説明: 「最大周回数」→「最大イテレーション数」。エラーの文の「周」も直した。自己テストの期待値も合わせた。
  - 名前「`loop.sh` の周の Bash の書き方」を「`loop.sh` のイテレーションの Bash の書き方」に、見出し「無人の周の commit と停止」「周の中で控える値と照合」などを「イテレーション」の形にし、名前で指す所と `scripts/wording-exceptions.json` も直した。design §6 の 27 語の表の「周」の行は「イテレーション」の行にした(言い換えの字面「無人ループの 1 回分の実行」は変えない)。
  - 起動の引数・設定の名前・環境変数・ファイルの名前・コードの識別子(`ITER_COUNT`・`iter-<番号>`・`DEV_WORKFLOW_LOOP_ITER` など)は変えない。
- `loop.sh` が起動した CLI を指す「子」を、何を起動したかが分かる言い方にした(12 ファイル・138 か所)。
  - CLI そのもの(環境・出力・起動・fd・終了コード・自動メモリなど)は「`loop.sh` が起動した CLI」。同じ段落の続きは「起動した CLI」。
  - 残りうるプロセスの全体(「残った子」「子を片付けた」など)は「イテレーションのプロセス」「残ったプロセス」「テスト用に起動したプロセス」。止まった理由とエラーの文(例: `人が設定・中断記録・残った子を確認するまで` → `人が設定・中断記録・残ったプロセスを確認するまで`)と、自己テストの名前(`人の確認後に試験用の子を片付けた` → `人の確認後にテスト用に起動したプロセスを片付けた`)も変わる。
  - プロセスの一般の親子関係の「子」(監督が回収する直接の子・子と孫)と「子プロセス」は変えない。ship-task が呼ぶ skill を指す「子の skill」も変えない。
- 文書で、テスト用の作り物を指す「偽の `gh`」を「`gh` のモック」にした(`docs/design.md` §7-3 の 2 か所)。照らすテストも直した。自己テストの「スタブ」は変えない。
- 言い換え表(`writing-for-people.md` §4)に、使わない言い方の行を 2 つ足した: 「偽の X(テスト用の作り物の意味)」→「X のモック」、「乱数の種」→「シード値(テストを同じ順番で流し直すための番号)」。

## v4.46.7

### 変更

- `implement-guard.sh`(外部の AI に実装を任せる前後で、作業ツリーと git の状態を控えて比べるスクリプト)が、ファイルの確かめで起動する外部のプログラムを減らした。確かめる中身・読む利用者のファイルとその順序・リンクの扱い・出力・終了コードは変えない。([Issue #395](https://github.com/Yuki-Maeda-valour/workflow/issues/395))
  - ハッシュ(ファイルの中身から計算する指紋の値)の 16 進の取り出しを、`cut`・`sed` の起動から、bash の中だけで動く 2 つの関数(`sha256_hex_field`・`sha256_hex_after`)に替えた。`sha256sum`・`shasum`・`openssl` の 3 形式とも同じ。
    - パイプの形は残した。道具の終了コード・道具が出した値の通し方・ERR の罠(予期しない失敗で止める仕組み)が動く所は、今までと同じ。
  - 設定を読む git の出力を、上限まで保存先のファイルへ書き出す関数(`bounded_config_stdout`)で、同じ保存先の大きさを続けて 2 回 `stat` しないようにした。
    - 直前に見た大きさを、次の繰り返しと、3 つの呼び出し元(`selector_git`・`bounded_config_parse`・`bounded_effective_origins`)で使う(変数 `BOUNDED_SIZE`)。
    - 保存先は、この関数のほかに書く者がいない一時領域にある。そのため、2 回目の `stat` は 1 回目と同じ値を返す。
    - 早く終わったときと、繰り返しの途中で失敗したときは `BOUNDED_SIZE` を空にする。呼び出し元は、今までどおり `stat` を起動する。
  - 採らなかった案は 2 つ。
    - 同じファイルのモード・大きさ・dev:inode(機器の番号と実体の番号)を 1 回の `stat` で取る案。値ごとにリンクを辿るかどうかが違い、揃えると今より確かめが弱くなる。
    - 多数のファイルのハッシュを 1 回の `sha256sum` で取る案。種類を確かめてから読むまでの間が延び、読む対象と順序も変わる。
  - テスト: 自己テストの `N13` に確かめを足した(PASS 3 件 → 12 件)。
    - `BOUNDED_SIZE` が保存先の実際の大きさと同じこと。終了値 0 なら空でないこと。
    - 失敗の経路 4 つ(`mkfifo`・保存先を作れない・`stat`・`dd`)で、前の呼び出しの値が残らず空になること。
    - 呼び出し元(`bounded_config_parse`)が、前の呼び出しの大きさを使わないこと。3 つの呼び出し元が同じ字面の行であること。
  - テスト: 自己テストに `N14` を足した(PASS 33 件)。ハッシュの補助を取り出して、次を確かめる。単位の数は 78 から 79 になった。
    - 3 形式と、OpenSSL 1.1・LibreSSL の書式(`(stdin)= <16 進>`)を出すスタブで、5 つのファイル・4 つの文字列の 16 進と終了値 0。
    - 無いファイル・ディレクトリ・道具が失敗したときの終了値と出力(道具の終了コードと、道具が出した値をそのまま通す)。
    - ERR の罠が動く 2 つの呼び方の終了値と、`ERROR [internal]` の行の終了コードの順。
    - `PATH` に `shasum` だけ・`openssl` だけ・どれも無いときの形式の選び方。
  - わざと壊したコピー 3 つで、テストが落ちることを Ubuntu 22.04 の容器で確かめた。16 進の取り出しを外したコピーは `N14` が FAIL 8 件。大きさに 1 を足したコピーは `N13` が FAIL 6 件。入口で `BOUNDED_SIZE` を空にしないコピーは `N13` が FAIL 5 件。
  - 計測(Ubuntu 22.04 の容器〈strace を足したもの〉・git 2.56.0・CPU 12-15。変える前〈v4.46.5〉と後を、同じ容器で交互に流した)。同じ時間に、ほかの担当の容器が動いていた(CPU の割り当ては未確認)。
    - `--only M1` の起動(外部のプログラムを新しく動かすこと)の回数: 929 → 792 回(−137 回・−14.7%)。`cut` 113 → 2 回(残りはテスト自身の分)、`stat` 325 → 299 回。数え方は `strace -ff -e trace=execve` で、成功した起動の行を数えた。
    - L(わざと壊したコピーのテスト)を除く単位(A〜K・M・N・P)の起動の回数の合計: 159670 → 134384 回(−15.8%)。変更後の N には、足した N13・N14 の分も入る。
    - `--only M1` の時間(交互に 5 回ずつの中央値): 1.22 → 1.19 秒。
    - `--only B` の時間(交互に 3 回ずつの中央値): 22.57 → 22.21 秒。
  - Mac の道具の経路: `shasum`・`openssl` の経路は、Linux の容器の `N14` で通した。Mac の実機では未確認。BSD 版の `stat` の経路は、変えていないので通していない(未確認)。

## v4.46.6

### 変更

- 無人ループの回帰テスト(`loop-selftest.sh`)で、git の包み(git の呼び出しを横取りするテスト用のスクリプト)を、`late` の場面を打つ 1 回の起動だけで使うようにした。確かめる中身と件数は変えない。([Issue #397](https://github.com/Yuki-Maeda-valour/workflow/issues/397))
  - 包みが仕事をするのは、発見の周(無人ループが改善の候補を探す 1 回分)の `late` の場面だけ。判定の後の `git worktree remove` の直前に、未追跡(Git が記録の対象にしていない)のファイルを置く。
  - 包みの置き場を `$STUBBIN/git` から `$W/latebin/git` に移した。`PATH`(コマンドを探しに行くフォルダの並び)の先頭に足すのは、`late` の場面を打つ `disc_pair`(発見の周の 2 回分を 1 回の起動で流すテスト用の関数)の起動だけ。包みの中身は変えない。
  - ほかの起動は、`$SAFEBIN/git`(本物の git を指す symlink。symlink は別の場所のファイルを指す目印のファイル)を直接使う。git を呼ぶたびの `env` と `bash` の起動をやめた。
  - 文書の push を確かめる起動(docpush。`breakers-normal` 節〈`if want <名前>` で分けたテストのまとまり〉の中)は、今までどおり専用の包み `$DP_GIT/git` を使う。
  - 計測(容器。git 2.56.0・CPU 4 つ。変更前の main `c3564dc` と試作。時間は交互に 3 回ずつ流した中央値):
    - `skip` 節: プログラムの起動(成功した `execve`。OS にプログラムを起動させる呼び出し)1,869 → 1,379 回、包みの起動 245 → 0 回、時間 9.37 → 8.95 秒。
    - `discover-judge3` 節: プログラムの起動 8,640 → 6,832 回、包みの起動 1,190 → 285 回(`late` の起動の分)。
    - 本物の git の起動の回数は、どちらの節も変わらない。

## v4.46.5

### 変更

- 無人ループ(`loop.sh`。人がいなくても、タスクを 1 件ずつ自動で回し続ける仕組み)の待ちを速くした。周(無人ループの 1 回分の実行)ごとの約 1 秒の余分な待ちと、止めるときの Python の起動を減らす。合図(停止を求める TERM と、強制終了の KILL)の順序と刻み・PID(プロセスの番号)の再利用への備え・子孫の回収・時間切れの判定は変えない。([Issue #387](https://github.com/Yuki-Maeda-valour/workflow/issues/387))
  - 子の終わりを待つ間隔を、それまでに待った時間の 4 分の 1(0.05〜1 秒)にした。次の Python の確かめまでの残りが短いときは、その長さに切り詰める。間は `/proc/<pid>` の有無だけを見る。Python の確かめ(親 PID と開始時刻の照合)と時間切れの判定は、今までどおり約 1 秒に 1 回。
  - 停止の処理(`cleanup_iteration`)の 0.1 秒の待ちを `nap`(PATH の `sleep`)にし、失敗したときだけ Python で待つ。生存の確かめ(Python)は、1 秒に 1 回・最後の刻み・`/proc/<pid>` が消えた時だけにした。
  - KILL を送る刻み(TERM の後 `--kill-grace` + 7 秒)と、諦める刻み(+ 9 秒)は変えない。1 刻みに Python を 2 回起動しなくなるので、実際の秒数は名目の秒数に近づく(今までは名目より長かった)。
  - selftest の kill の節に、監督が応答しないとき(`SIGSTOP` で止めたとき)に、TERM から KILL まで 7.0 秒以上あることの確かめを足した。
  - 計測(容器。変更前と変更後を交互に 3 回ずつ): 子の終わりを待つ時間の中央値 1.064 → 0.282 秒、見つけるまでの遅れ 0.874 → 0.073 秒、TERM の片付けの間の Python の起動 32 → 4 回。

## v4.46.4

### 変更

- 無人ループの回帰テスト(`loop-selftest.sh`・`test_loop_startup.py`)で、確かめの前の準備を減らして速くした。各節の確かめの中身は変えない。([Issue #389](https://github.com/Yuki-Maeda-valour/workflow/issues/389))
  - 上書きの実行ファイル(`claude-alt`)の証明を、それを渡す 3 つの節(stops・h28・argv)の最初だけで作る。ほかのプロセスでは作らない。
  - `newrepo` の origin(送り先のリポジトリ)つきの形を、1 回作った雛形のコピーにした。コピーの後に index(ステージした内容を置く所)の stat の情報(ファイルの大きさ・時刻・識別番号)を取り直す。
  - スタブの push のたびの `git gc` をやめた。gc は、breakers の正常な周(`SELFTEST_PUSH_GC` を渡す)と文書の push だけで打つ。
  - `test_loop_startup.py` の、`loop.sh` を起動しない 1 ケースは、共通の準備のうち証明づくりを流さない。
  - 既定の証明は、プロセスやケースをまたいで使い回さない。証明は一時フォルダのパスと `loop.sh` の中身に結び付き、使い回すと照合で落ちるため。

## v4.46.3

### 変更

- do-task の自己テスト(テストの確かめをまとめて流すスクリプト)4 本と `scripts/test_shell_requirements.py` の、無駄な待ちを減らした。確かめる中身と、合否の判定の強さは変えていない。製品のスクリプト(`review-agent.sh`・`implement-agent.sh`・`diff-snapshot.sh`・`implement-guard.sh`)は 1 文字も変えていない。([Issue #384](https://github.com/Yuki-Maeda-valour/workflow/issues/384))
  - 前後の時間(秒)。変える前と後を、同じ容器(`--cpuset-cpus 12-15 --cpus 3`)で、10 本を同時に流して測った。負荷(load。同時に動いている処理の多さ)は 8 から 16。同時に流したので、どれも単独で流すより遅い。

    | テスト | 変える前 | 変えた後 |
    |---|---|---|
    | `review-agent-selftest.sh` | 211.5 | 107.0 |
    | `implement-agent-selftest.sh` | 304.0 | 103.6 |
    | `test_shell_requirements.py` | 165.5 | 12.0 |
    | `diff-snapshot-selftest.sh` | 172.9 | 173.0 |
    | `implement-guard-selftest.sh` | 1267.0 | 1266.6 |

    - `diff-snapshot` と `implement-guard` は、待ちを減らしていないので、時間は変わらない。
    - 合否は 4 本とも FAIL 0。PASS の件数は、review が 343 件から 345 件、implement が 344 件から 360 件(足した確かめの分)、`diff-snapshot` が 983 件、`implement-guard` が 1731 件のまま。
  - **1. `true` の実体を足した。** 制限した `PATH`(自己テストが外部のコマンドを隠すために作るフォルダ)に足した。製品は `timeout -k 1 1 true` で `timeout` が動くかを確かめ、通らなければ `timeout` を使わない代わりの経路(1 秒ごとに子プロセスの生存を見る)に落ちる。`true` が無かったので、ほぼすべてのケースがその経路に落ち、1 回の起動が約 3 秒かかっていた。
    - 調べた結論は「`true` が無いのは、わざとではない」。列は作ったときから `true` を持たず、`timeout`・`gtimeout` はわざわざ入れていた。代わりの経路は、それだけを確かめるケースが別にある。`true` が無いことに頼る記述は、設計の文書にも履歴にも無かった。
    - 実体のパスの探し方を `command -v` から `type -P` に変えた。`true` は bash の組み込みなので、`command -v true` はパスでなく名前 `true` を返し、自分を指す壊れたリンクになるため。`type -P` は組み込みを飛ばして、`PATH` の実体だけを返す。
    - 確かめを 1 件足した(`制限した PATH で timeout が使える`)。
    - 代わりの経路は、`timeout`・`gtimeout` を外した `PATH` のケースだけで通す。review には前からあった。implement には、タイムアウト 1 件(2 確かめ)と TERM・HUP の中止(各 6 確かめ)を足した。
  - **2. 印と残りのプロセスの待ちを、条件で待つ形にした。**
    - 印のファイルを 1 秒ごとに見る待ちを、0.1 秒ごとにした(上限の秒数は同じ)。
    - 中止やタイムアウトの後の固定の `sleep` は、`wait_gone`(残ったプロセスが 0 になるまで、上限つきで待つ小道具)にした。
    - INT の合図を受け取れる起動かの試しは、`sleep 10` を待たず、自分に INT を送る形にして、10 秒の待ちを無くした。
  - **3. 猶予を 1 秒にしたコピーで、待つケースを流す。** 製品の `KILL_GRACE=5`(止める合図の後、強制終了までの猶予)で 5 秒ずつ待つケースが多かった。
    - 何をしたか: その行だけを 1 にしたコピーを `sed` で作り、待つケースだけそれで流す。置き換えが 1 か所だけ当たったかを先に確かめる。確かめを 1 件足した(`短い猶予のコピー`)。
    - 本物の値(5 秒)で流す 1 件: スタブ(本物の外部のコマンドの代わりに置く、テスト用の小さなスクリプト)が TERM を無視するタイムアウトのケースを、review(#12)と implement(E5)に 1 件ずつ残した。
    - 待つ上限を 0.5 秒にした理由: 短いコピーのケースでは、残ったプロセスを待つ上限を猶予 1 秒より短くした。長くすると、製品が強制終了を済ませないまま通る後戻りを見逃すため。
  - **4. 結果の積み方を、配列にした。** 4 本の自己テストが結果の行を 1 つの文字列に足していたのを、配列に積む形にした。最後の出力は 1 バイトも変えない。
    - 効き目: 作業機で 1731 件(implement-guard の件数)を積むのに、文字列は 3.2 秒、配列は 0.007 秒かかった(3000 件では 9.5 秒と 0.013 秒)。implement-guard 全体の時間では、ほかの処理の揺れに隠れて見えなかった。
  - **5. `diff-snapshot-selftest.sh` に `--only <名前,...>` を足した。** 名前は `c32`(㉜ の節)と `others`(㉜ 以外のすべての節)。
    - 知らない名前・空の名前・使えない文字(英小文字・数字・カンマ以外)・値の無い指定・2 回目の指定は、終了コード 1 で止まる。選んだ節が最後まで流れたかも確かめる。
    - 引数の扱いが変わった: 知らない引数も終了コード 1 で止まる(前は黙って無視した)。`-v` は 2 つ目以降の位置でも効く(前は 1 つ目だけ)。
    - `test_shell_requirements.py` の 1 件は、全体を流さず `--only c32` だけを流す(73 秒が数秒になった)。拒否のテストを 1 件足した。
  - **文書**: `references/external-runners.md` の回帰テストの説明に、制限した `PATH` の `true`・代わりの経路だけを通すケース・猶予を短くしたコピー・`diff-snapshot-selftest.sh` の `--only` を書き足した。

## v4.46.2

### 変更

- 無人ループ(`loop.sh`)の環境の照合(控えた環境と今の環境が一致するかの確かめ)と、Python の起動の回数を減らした。詳しい手順は `references/loop.md` §4 に書いた。守る性質(信頼の起点・使う直前の照合・照合の順序・失敗で止まること・照合のパイプを子に渡さないこと)は変えていない(#391)。
  - 有効 plugin の一覧を確定した後の 1 回の照合は、照合の補助 `environment-guard.py` を 1 回だけ起動する(新しいサブコマンド `verify-pair`)。順序は今までと同じで、「一覧なしの照合 → ホスト CLI(無人ループが起動する AI のコマンド)の実体の確かめ → ホスト CLI で一覧を取る → 一覧つきの照合」。
  - 2 回目の照合の後に、照合の補助の本体を読み直し、`loop.sh` 本体が控えた hash(内容から計算する照合用の値)と照らす。本体は照合するファイルの木の外にあり、今までは 2 回目の起動のときに固定の読み込みの処理が見つけていた。
  - この 1 回の起動での 2 回の照合は、`loop.sh` の中の別のシェル(前面のサブシェル)の中で動かす。基準の昇格(最後に照合に通った状態を次の比べる元にすること)の途中で延期するシグナルは、今までどおり延期される。
  - 基準の昇格(`save_last_verified`)の隣り合う 2 組の digest(状態のファイルの SHA-256)を、1 回の照合と 1 回の起動で取る(`loop-state.py` の新しいサブコマンド `state-digests`)。次の操作の前に照合が無い組はまとめない。
  - 照合のとき、控えと同じバイト列で `include` の字面が無い Git の設定には、git を起動しない。起動時の控えは、今までどおり必ず git で解析する。
  - 選定で、パスの文字の検査を候補ぜんぶで 1 回の起動にまとめ、本文の解析を候補ごとに 1 回にした。この検査の補助が想定外に失敗したときは、そのタスクを読み飛ばすのでなく、選定の全体を止める(止まる側への変更)。
  - JSON から複数の値を取り出すとき、同じ JSON からは 1 回の起動で取る(`PY_HELPER` の `json-fields`)。
- 時間(容器で、改善前と改善後を同時に流した): 3 タスクの 3 周の起動 1 回が 25.3 秒 → 19.4 秒。照合の補助の起動は 187 回 → 93 回、Python を起動する補助の関数 `py` の呼び出しは 306 回 → 173 回。
- テストを足した: `scripts/test_environment_guard.py`(1 回の起動での 2 回の照合・Git の設定の省略)・`scripts/test_loop_state.py`(`state-digests`)・`scripts/test_loop_startup.py`(ホスト CLI が動いている間の照合の補助の本体の書き換え・昇格の途中のシグナル・まとめた digest の書き換え)・`scripts/test_loop_helper_commands.py`(`d21-list`・`json-fields`)・`loop-selftest.sh`(ホスト CLI に渡る fd〈開いたファイルやパイプを識別する番号〉)。

## v4.46.1

### 変更

- 回帰テストの重い単位を分け、並べて流せる粒度にした。1 つの単位が長いと、並べる数を増やしても全体が速くならないため。確かめる中身は減らしていない。([Issue #386](https://github.com/Yuki-Maeda-valour/workflow/issues/386))
  - `loop-selftest.sh` の重い 6 節(discover・breakers・judge・humanconfig・environment・stops)を、互いに独立した 28 節に分けた。節は 30 個から 52 個になった。`run-loop-selftest.py` の重みの表(`WEIGHTS`)も、分けた節に合わせた。
  - judge の節は、17 個のタスクを 1 回の `loop.sh` で回していた。これを 4 回の起動に分けた。1 回の起動が短くなり、負荷で `RUN_TIMEOUT` に当たりにくくなる。
    - 周の時間の上限(`--iteration-timeout`)は、わざと止まらない子(hang)の起動にだけ渡す。値は 4 秒から 10 秒にした。
    - 時間切れの周の後も次の周へ進むことを見るために、軽い子のタスク `fail-late-j` を足した。確かめの名前は 14 件増えた(4 件の確かめが 3 回分で 12 件と、`fail-late-j` の 2 件)。
  - `implement-guard-selftest.sh` に `--list` を足した。`--only` に渡せる単位を、1 行に 1 つ出す(78 行。群・M と N のケース・L の変異)。変異テストは、変異 1 つずつ(`--only L-<記号>`)でも流せる。
  - `implement-guard-selftest.sh` に `--check-units <単位,単位,...>` を足した。渡した単位が、全ケースをちょうど 1 回ずつ覆うかを見る(0 か 1 で終わる)。
  - `implement-guard-selftest.sh` が、保護領域の置き場を同時に動く別のテストに消されても落ちないようにした。置き場を作り直して 3 回まで試す。
- テスト `scripts/test_implement_guard_units.py` を足した(`--list`・`--check-units`・`--only L-<記号>` と、置き場の作り直し)。
- `do-task/references/external-runners.md` の、`implement-guard-selftest.sh` の説明に、`--list`・`--check-units`・`--only L-<記号>` と置き場の作り直しを足した。

## v4.46.0

### 変更

- 会話の応答の段落の先頭に置く印(マーカー。段落の種類を示す短い印)の形を、句点で終わる形から、隅付き括弧で囲む形(`【是】`・`【告】`・`【警告】` など 11 種)にした。句点を付けず、太字にしない。本文は括弧の直後に続ける。([Issue #382](https://github.com/Yuki-Maeda-valour/workflow/issues/382))
  - 句点で終わる形は、ふつうの文の句点と見分けにくかった。全角の括弧で囲むと、日本語の文の中で目立つ。
  - 変えた所: `AGENTS.md` の口調(報告調)の表と置き方、init-project の口調の雛形 `tone-report.md.template`、`writing-for-people.md`(言い換え表・5 節の例・6 節・8 節のコピー用の枠の説明)、init-project の口調の質問の説明、`README.md`。
  - 「口調を決めた別の節」を見つける正規表現(文字の並びの型を書く式。`writing-for-people.md` の 6 節)は、新しい形と旧い形の両方に一致させた。「応答の書き方」節の外に、人が旧い形で書いた口調の節を見落とさないため。
  - 既に init-project で入れたプロジェクトの `AGENTS.md` は書き換えない。そのプロジェクトでは、旧い形の印のまま話す。
- 作業全体の終わりの報告(`writing-for-people.md` の「8. 完了報告の型」)の先頭に、区切り線 `---` の行と、見出し `## 【<結果>】<対象>` の行を置く決まりを足した。終わりの報告が、ふつうの段落と同じ見た目で始まり、終わったことに気づきにくかったため。([Issue #382](https://github.com/Yuki-Maeda-valour/workflow/issues/382))
  - `<結果>` はコピー用の枠の「完了」欄と同じ値(`完了`・`途中で止まった`・`失敗`。検証だけの報告では検証の合否)。`<対象>` は枠の 1 行目の対象と同じ。
  - 区切り線の前は空行にする(前の行が文だと、Markdown がその文を見出しにする)。見出しの `【】` は結果を示す字で、口調の印ではない。
  - 見出しは報告に 1 回だけ置く。`ship-task` の中から呼ばれる `create-task`・`do-task`・`update-doc` は見出しを出さず、最後に `ship-task` が 1 回だけ置く(各 `SKILL.md` と、`ship-task` の最終ゲート〈終える前に確かめる項目の一覧〉に足した)。
  - 型を使わない skill(`cleanup`・`data-audit`・`tool-check`・`understand-project`)の報告と、途中の質問・進捗の報告には付けない。
  - `AGENTS.md` と init-project の `AGENTS.md` の雛形の「応答の書き方」節にも、同じ決まりの箇条を足した(skill を使わない会話にも効かせるため)。既に入れたプロジェクトには、init-project を再実行しても足されない。
- テスト(動きを自動で確かめるプログラム)`scripts/test_writing_rules.py` に 6 件を足した(16 件から 22 件)。既存のテストにも、照らす所を足した(`AGENTS.md` と雛形の見出しの決まりの 4 つの字面・コピー用の枠に新しい形の印が無いこと・6 節に足した 2 つの文)。足した 6 件が照らすもの:
  - 口調の表の印の並びと形(置き方の決まりの字面と、太字の印が無いことも)
  - 6 節(口調)の正規表現が、新しい形と旧い形の両方に一致し、行の途中の印には一致しないこと
  - 8 節(完了報告の型)の見出しの決まりの字面
  - 8 節が途中で切れていないこと(8 節の中に行頭が `## ` の行が無い)
  - `ship-task` と子の skill の見出しの扱い
  - 配るファイルに旧い形の印が戻らないこと

## v4.45.0

### 変更

- `ship-task` に Phase 4.5「取り込みと品質ゲートの流し直し」を足した。対話で PR を開く前に、取り込み先(PR の base)の最新を作業ブランチに取り込み(merge)、品質ゲート(書式・型・テスト・ビルドの自動の検査)を流し直す。([Issue #373](https://github.com/Yuki-Maeda-valour/workflow/issues/373))
  - 親 Issue #366 の 3 つ目の子。#371 で入った補助スクリプト `integrate-guard.py` と、#372 で入った手順の正本(元になる文書。ほかの文書はこれに合わせる)`references/integration.md` を、この版から `ship-task` が使う。
  - `SKILL.md` に足した Phase 4.5 の手順(中身の正本は `integration.md`):
    - 取り込みの前に、最後の commit の状態の記録(`review-guard.py` が保存する記録)で `verify --mode commit` と `pr-evidence` を行い、出力を保持する。
    - `integrate-guard.py merge` で取り込む。rebase は使わない。
    - 衝突したとき・取り込むとレビューした差分が変わるとき(`needs-review`)は、取り込みの commit を作り、レビューし直す。理由が `conflict` のときだけ、implementer(実装を受け持つ AI)に衝突を解かせる。
    - 取り込んだ後の作業ツリーから、権威参照ファイル(AI への指示をまとめたプロジェクトのファイル)の「PR の前の手順」の節を読み、節の手順を書かれた順に行う。
    - 品質ゲートは、取り込んだ後の設定から品質のコマンドを解決し直して、全件流す。取り込む commit が無く、節がファイルも検査のコマンドも持たず、機密のファイルの指定も増えず、節の履歴を読む確かめもレビューを求めないときは、同じ中身で流した最後の結果を使う。
    - レビューをしたときは、レビューし直しと節の変更を 1 つの commit にする(変わったファイルが無ければ空の commit)。
    - Phase 5 で公開する SHA(commit を指すハッシュ値)は、取り込みの後のレビューの commit、取り込みの commit、レビュー済みの最後の commit のうち、この順で最初にあるもの。push の直前の照合(照らし合わせて確かめること)は `integration.md` §7 のとおり。
  - 行わないとき: `--unattended`・`--discover`・`--no-pr`・Phase 0 で push・PR をしないと決めたとき・parent-child(管理ルートと source のルートが別の構成)・`origin-repo.py` の `repo` が null のとき。理由を報告に書く。
    - 無人のタスクの周(無人ループの 1 回分の実行)は、取り込んでいないことを PR 本文にも書く。許可の仲介(無人の実行で、操作を許すかどうかをその場で判定する仕組み)が、fetch と merge を拒否するため。
    - 行わないときに「PR の前の手順」の節があれば、対話では PR を開かずに止める。無人のタスクの周は、節の手順を行っていないことを PR 本文に書き、merge の前に人が行う。
  - 止まるとき(停止条件のまとめに足した):
    - 衝突を解けない・印の無い衝突(衝突の印を書き込めない、バイナリなどのファイルの衝突)。
    - 取り込みの後のレビューが未収束(レビューを繰り返しても、直す点が残った)・取り込みの後の品質ゲートが赤・節の確かめが落ちた。
    - `integrate-guard.py` の失敗(事前検査で承認が要る設定が見つかった・fetch の失敗・名前のぶつかりなど)・機密の除外に当たるファイルを両方が変えた。
    - 節に、`ship-task` が行えない手順(人が行う手順)が残る。PR を開かず、その手順と公開に要る値を報告する。
  - `SKILL.md` のほかの所も合わせた: 原則 1・4・5、オプション表の `--no-pr`、Phase 5 の 1・3(PR 本文に「取り込み」の欄を足した)、最終ゲート。原則 5 と最終ゲートには、取り込み先への merge はしない(Phase 4.5 で取り込み先を作業ブランチへ merge するのは除く)と、向きを分けて書いた。
  - references を合わせた:
    - `do-task/references/review-protocol.md`: 取り込みの前後の照合の順序と、Phase 4.5 の `start` の HEAD。
    - `do-task/references/github-issue.md`: `pr-evidence` を取り込みの前に取ること・Phase 4.5 で止まったときの扱い・その後の再開で使う SHA と `pr-evidence`。
    - `ship-task/references/unattended-mode.md`: 人に確かめる場面の表に S14(Phase 4.5。無人の周では起きない)を足した。
  - テスト(動きを自動で確かめるプログラム)`scripts/test_ship_integration_contract.py` に、`SKILL.md` とほかの references の字面を照らす 10 件を足した(3 件から 13 件)。

## v4.44.2

### 変更

- `ship-task` に、取り込みの手順の正本(元になる文書。ほかの文書はこれに合わせる)`references/integration.md` を足した。PR の前に取り込み先(PR の base)の最新を作業ブランチに取り込み、品質ゲート(書式・型・テスト・ビルドの自動の検査)を流し直す工程(Phase 4.5)の手順・`integrate-guard.py` の契約・止まったときの戻し方・限界を書く。([Issue #372](https://github.com/Yuki-Maeda-valour/workflow/issues/372))
  - まだ、`ship-task/SKILL.md` からは指さない。`SKILL.md` に Phase 4.5 を足してこの文書を指す手順と、ほかの文書の更新は #373 で行う。
  - テスト(動きを自動で確かめるプログラム)`scripts/test_ship_integration_contract.py`(文書の字面を照らす 3 件)を足した。`scripts/test_review_guard.py` に、取り込みの後の `review-guard.py` の経路を固定する 5 件を足した(100 件から 105 件)。`scripts/test_safe_git_callers.py` の `DOCS` に新しい文書を登録した。

## v4.44.1

### 変更

- `ship-task` に補助スクリプト `integrate-guard.py` を足した。PR の前に、取り込み先(PR の base)の最新を作業ブランチに取り込み(merge)、取り込んだ後の差分がレビューした差分と同じかを機械で確かめるためのもの。衝突を解いた後の `git add` と commit も、このスクリプトが行う。サブコマンドは `merge`・`stage-resolved`・`commit`・`check`・`worktree`・`exclude`。([Issue #371](https://github.com/Yuki-Maeda-valour/workflow/issues/371))
  - まだ、どの skill の手順からも呼ばない。手順の文書(`ship-task/references/integration.md`)は #372 で足す。`ship-task/SKILL.md` に Phase 4.5 を足してこのスクリプトを呼ぶ手順と、ほかの文書の更新は #373 で行う。
  - テスト(動きを自動で確かめるプログラム)`scripts/test_integrate_guard.py`(119 件)を足し、`scripts/test_safe_git_callers.py` の `PY_CALLERS` に新しいファイルを登録した。

## v4.44.0

### 変更

- `review-guard.py run-checks`(品質ゲート〈書式・型・テスト・ビルドの自動の検査〉のコマンドを、レビューを通したファイルだけを置いた一時フォルダ〈検証用コピー〉で流す入口)が、落ちたコマンドの出力の末尾を、結果の JSON の隣のファイルに残すようにした。今までは、落ちたコマンドの出力が検証用コピーと一緒に消え、#350 では落ちたテストの名前が分からなかった。([Issue #368](https://github.com/Yuki-Maeda-valour/workflow/issues/368))
  - 残すのは、0 以外の終了コードで終わったか、時間切れで打ち切ったコマンドだけ。起動できなかったコマンド(終了コード 127)も残す(出力が無ければ空のファイル)。通ったコマンドの出力は、今までどおり残さない。
  - 置き場は、結果の JSON と同じフォルダの `<結果の JSON の名前>.<番号>.stdout` と `.stderr`(番号は、計画の中で 0 から数えた位置)。未使用のパスにだけ、0600 で作る。
    - コマンドを流す前に、結果の JSON と全部の置き場が未使用かを確かめる。1 つでも在れば、流さずに終了コード 2 で止まる(今までは、結果の JSON の置き場を、流した後に確かめていた)。
  - 残す前に、2 種類の値を決まった字に置き換える。
    - 環境変数の値は `<環境変数 名前>` にする。値の全体と、改行で分けた各行を見て、前後の空白・タブ・CR を除いて 8 バイト以上なら置き換える。同じ値の変数が 2 つ以上なら、名前の順で先の名前を使う。
    - 検証用コピーの場所(実体のパスも)は `<検証用コピー>` にする。
    - 値の出る所を、重なりも含めて全部集めてから、1 回で置き換える。重なって並ぶ値は 1 つにまとめて両方の字を並べ、置き換えた後の字はもう一度置き換えない。
    - 残す範囲の両端で切れた値(先頭では値の末尾の、末尾では値の先頭の 8 バイト以上)も置き換える。値ごとに最も長く一致する所を加え、ほかの出る所との重なりをまとめる。
    - 置き換えられない値(8 バイトより短い値・両端で切れて 7 バイト以下だけ残った値・base64 などに形を変えた値・環境変数でない機密)は、`review-protocol.md` に限界として書いた。
  - 大きさは、標準出力と標準エラー出力のそれぞれで、置き換えた後も 1 MiB(1,048,576 バイト)まで。
    - 末尾を切ったときは、最初の改行までを捨てて、行の頭から残す。
    - 置き換えて 1 MiB を超えたら、置き換えた後の中身の最後の 1 MiB 以内で、行の頭から残す。
  - 結果の JSON では、落ちたコマンドの欄にだけ `kept_output` を足した。すべて通ったときの結果の JSON は、今までと同じバイト列。
    - `stdout`・`stderr` ごとに、ファイルの名前(`file`)・残した中身の SHA-256(`sha256`)・置き換える前の出力の長さ(`total_bytes`)・残した部分が始まる元の位置(`kept_from_byte`)を書く。
  - `run-checks` の標準エラー出力に、残したファイルごとに `品質コマンドの出力を残した: <名前> <stdout か stderr> <絶対パス>` の 1 行を出す。名前とパスは JSON の文字列で書くので、改行を含んでも 1 行になる。中身は出さない。
  - 載らない所:
    - `pr-evidence` と `finalize` が書くもの(PR の検証の欄・タスクの記録の行)には、残したファイルの場所・値・中身が載らない。この 2 つと `attest` は変えていない。
    - 停止を確かめられずに検証用コピーを保持して止まるとき・終了通知を受けたとき・対象の集合が変わったときは、何も残さない(停止を確かめられないときの記録は #252 で扱う)。
    - 残す出力を書けないとき(確かめた後に同じ名前が作られた・ディスクが一杯など)は、終了コード 2 で止まり、結果の JSON を出さない。
  - `check-process.py` の `digest_stream` を `measure_stream` に変えた。ハッシュ値を取ったのと同じ範囲から、長さと末尾も返す。`run_command` は、引数 `keep` を渡したときだけ `<名前>_bytes` と `<名前>_tail` を返す。
  - テスト(動きを自動で確かめるプログラム)を足した。`test_review_guard.py` は 76 件から 100 件に、`test_check_process.py` は 27 件から 28 件になった。
    - `ReviewGuardTest` に、実際の CLI で流すテストを 10 件足した。照らすのは、置き換えた後の中身・1 MiB への狭め方・時間切れ・起動できないコマンド・置き場の事前の確かめ・リンクを含む `TMPDIR`・知らせの行・保留の段階で `pr-evidence` まで流したときに載らないこと・すべて通ったときの結果の JSON の形。
    - 新しい `KeptOutputRuleTest` に、置き換えと切り方の関数を直接呼ぶテストを 11 件足した。両端で切れた値に、別の値の短い一致が重なるときも、長く一致した値の字で置き換わることを照らす 3 件を含む。
    - `CheckLifecycleTest` に、対象の集合の変化・書き込みの失敗・検証用コピーの保持のときに何も残さないことを照らす 3 件を足した。`test_check_process.py` に、`keep` を渡したときだけ末尾と長さを返すことを照らす 1 件を足した。
  - `review-protocol.md` の「品質コマンドの停止とコピーの保持」と実装の経路の手順 5、`runtime-requirements.md` の期待の件数とプロセスの確かめ方、`docs/design.md` の要約を直した。

## v4.43.6

### 変更

- `loop.sh`(無人ループ〈人がいなくても、タスク 1 件の実装か改善の候補探しを、1 回ずつ自動で回し続ける仕組み〉の本体)の埋め込み Python(`PY_HELPER`)から、子のプロセスが書いた出力を読む 3 つのサブコマンド `result`・`permlog`・`origin-json` を、新しいファイル `loop-child-output.py` に移した。外から見た動き(3 つのサブコマンドの stdout〈標準出力〉・stderr〈標準エラー〉・終了コードと、`loop.sh` の呼出し側の扱い)は変わらない。stderr が同じなのは、Python の警告の設定が既定のとき。([Issue #354](https://github.com/Yuki-Maeda-valour/workflow/issues/354))
  - `result` は周(無人ループの 1 回分の実行)の結果の JSON を、`permlog` は許可の仲介(無人の実行で、操作を許すかどうかをその場で判定する仕組み)の記録を、`origin-json` は `origin-repo.py` の出力を読む。
  - 動かし方は #265 の `loop-task-text.py` と同じにした。親の `loop.sh` は、開始時の信頼済みのコピー(起動時に作り、使う前に変えられていないかを確かめる、plugin のコピー)から中身を読んで変数に保持し、`py()` が `python3 -c` で動かす。
  - `PYTHONWARNINGS=default` などで警告を出す設定のときは、`result` の stderr に出る `ResourceWarning` の行番号が変わる(`<string>:180` から `<string>:18`)。`loop.sh` は `result` の stderr を `2>/dev/null` で捨てるので、呼出し側の扱いは変わらない。
  - 移した文(3 つの関数と `OUTCOME`・`one_line`)は、字下げも含めて元のまま。`one_line` は `PY_HELPER` のほかの関数も使うので、`PY_HELPER` にも残した。
  - 信頼済みのコピーを読む処理を `read_held_copy` に分け、`hold_task_text` と新しい `hold_child_output` から呼ぶ。`hold_child_output` は、読めない・初回と違うときに、終了コード 20 で止まる。`py()` は、保持していないときに終了コード 20 で止まる。
  - `PY_HELPER` は 471 行から 352 行に、`COMMANDS` の登録は 17 個から 14 個になった。`loop.sh` は 3251 行から 3153 行。`loop-child-output.py` は 143 行。
  - 先に、今の動きを固定するテスト(動きを自動で確かめるプログラム)を、新しい `scripts/test_loop_child_output.py` に書いた。移す前の版でも全件が通ることを確かめた。
    - 照らすのは、期待値の表の 59 行(サブコマンドと入力の組)での、終了コード・stdout の全体・stderr の全体。Python の版で変わりうる行は、先頭の固定部分だけを照らす。`PYTHONWARNINGS`・`PYTHONDEVMODE`・`PYTHONIOENCODING` は外して流す。
    - 同じ表を、直接起動したときと、親の `py()` を通したときの 2 通りで照らす(テスト 5 件ずつ)。
    - 表は、受ける例外の型(`result` の深い入れ子が終了コード 9・`origin-json` の UTF-8 でない入力が終了コード 1・`permlog` の無いファイルが終了コード 0)と、`permlog` が誤りの前に数えた件数と出力の順序を含む。
  - 移した後に、保持と起動の条件を確かめるテストを 8 件足した。照らすのは、信頼済みのコピーから読むこと・初回と違う中身や末尾の改行の違いで止まること・空や NUL や UTF-8 でない中身を変数に入れる前に拒むこと・初めのコピーにファイルが無いときに止まること・保持していない中身を動かさないこと・変数を子の環境に渡さないこと・作業ディレクトリと FD7(ロックのファイル記述子)と stdin〈標準入力〉と `PYTHONPATH` と利用者別の Python の依存の扱い。
  - `scripts/test_loop_helper_commands.py` は、呼出しの行き先を 3 つ(`PY_HELPER`・`loop-task-text.py`・`loop-child-output.py`)にした。行き先どうしで同じ名前が無いことを確かめるテストを 1 件足した(22 件から 23 件)。
  - `scripts/test_loop_task_text.py` は、字面で切り出す範囲に、新しい初期化の 3 行と `read_held_copy`・`hold_child_output` を足し、偽のプラグインに `loop-child-output.py` を置いた。テストのメソッドと期待値は変えていない。`loop-selftest.sh` は、selftest(仕組みそのものが正しく動くかを確かめる、自動のテスト)が作る plugin に、新しいファイルをコピーする 1 行を足した。
  - `ship-task/references/loop.md` の §1(兄弟のファイルの受け持ち)と §4(本文解析の保持の説明)と、`docs/design.md` の項目に、`loop-child-output.py` を足した。`docs/design.md` の項目名は「無人ループの本文と子の出力の解析」に変えた。

## v4.43.5

### 変更

- `environment-guard.py`(無人の実行の入口で、配る plugin と利用者の環境を控え、使う直前に照合〈控えた値と今の値が一致するかの確かめ〉する補助)の `main`(75 行)から、`verify`・`exec`・`read`・`hook` の 4 つのサブコマンドの処理(24 行)を、同じファイルの関数 `run_copy(a)` に移した。4 つは、どれも先に照合をする。`exec`・`read`・`hook` は、その後に、控えたコピー(`bootstrap` が plugin の外に作る、plugin のコピー)の中のファイルを使う。外から見た動き(引数・stdout〈標準出力〉・stderr〈標準エラー〉の 1 行・終了コード・誤りが重なったときに出る文言)は変わらない。([Issue #351](https://github.com/Yuki-Maeda-valour/workflow/issues/351))
  - 移した文は、字下げのほかは元のまま。`run_copy` の最後に `return 0` を足した。
  - `main` は 75 行から 52 行になり、入れ子の深さ(字下げの段の数)は 5 段から 3 段になった。`run_copy` は 26 行・3 段。
  - 引数の定義・振り分け・例外を受ける所(受ける型 7 つ・失敗の 1 行の文言・終了コード 20)は `main` に残した。`run_copy` は `main` の `try` の中から呼ぶ。
  - 先に、今の動きを固定するテスト(動きを自動で確かめるプログラム)を `scripts/test_environment_guard.py` に 5 件足した。照らすのは次の 5 つ。分ける前の版でも全件が通ることを確かめた。
    - 成功したときの出力と終了コード(`verify` は何も出さないこと・`read` が出すバイト列(ファイルの中身をそのまま出すこと)・`exec` が `python3` に `-B` と `PYTHONDONTWRITEBYTECODE=1` を付けること・`--` の有無・`bash` に渡す引数)
    - 10 個の入力での、停止の 1 行(stderr の全体)
    - 誤りを 2 つ重ねたときに、どちらの文言が出るか(照合が相対パスの検査・実行形式の検査・`hook` の固定パスの検査より先、`--current-inventory` を照合に渡すこと、相対パスの検査が `hook` の固定パスの検査と実行形式の検査より先、`hook` の固定パスの検査が本文の読み込みより先)
    - `hook` が、コピーの中の判定器(操作を許すかどうかを決める `loop-permission.py`)を動かすときに、判定器から見える `sys.argv`・`__name__`・`__file__`・`sys.path` の先頭と、判定器の隣のモジュールを読み込めること
    - 判定器が出した `ValueError`・`KeyError`・`OSError` が `main` に届いて、終了コード 20 になること(判定器を同じプロセスで動かすため)と、`SystemExit(3)` は受けずに終了コード 3 で終わること

## v4.43.4

### 変更

- `pending-implementation.py`(作業を始める前に、保護記録〈実装を外部の AI に任せる前に、作業中のファイルを控えた記録〉の候補を調べる補助)の `run_detail` から、判定の部分を関数 `decide_outcome(result, acknowledged, digests)` に移した。判定は、候補と確認値(人が候補を確かめたことを示す値)から、結果の値・終了コード・注記(stderr〈標準エラー〉へ出す固定の文)を決める部分。外から見た動き(stdout〈標準出力〉の JSON・stderr の全体・終了コード・`run` と `run_detail` の戻り値)は変わらない。([Issue #350](https://github.com/Yuki-Maeda-valour/workflow/issues/350))
  - `decide_outcome` は 22 行で、引数だけから結果を計算し、`result` を書き換えない。
  - 移した文(判定の部分と `notes = []`)は、字下げと最後の `return` の形のほかは元のまま。先頭に説明の文(docstring)を 1 行足した。
  - `run_detail` は 66 行から 48 行になった。`decide_outcome` の後に、その結果を `result` に書く。
  - 先に、今の動きを固定するテスト(動きを自動で確かめるプログラム)を `scripts/test_pending_implementation.py` に 3 件足した。照らすのは次の 3 つ。分ける前の版でも全件が通ることを確かめた。
    - 候補と確認値の 8 つの組での、結果の値・終了コード・stderr の全体。次の組を含む: 一致する `identity` の確認値と、重なり(候補の記録が、今回の作業の場所と重なること)のある候補が同時にあるときに、重なりが勝って `list-changed` になることと、別プロジェクトの注記が先で重なりの注記が後になる順序
    - 確認値の計算の後に、走査全体の 5 秒の上限に達したときに、終了コード 11・結果の値 `scan-unavailable` になり、`complete` が偽で、`list_sha256`・`identity_sha256` が出ないこと(最後の時間の確かめが、確認値の計算の後で、結果の書き込みの前にあること)
    - 判定の中で想定外の失敗が起きたときに、終了コード 20・結果の値 `internal` になること
  - 分けた後に、`decide_outcome` を直接呼ぶテストを 1 件足した。照らすのは次の 3 つ。
    - 確認値なしと 3 つの確認値での戻り値
    - 呼ぶ間に `os.open`・`os.stat`・`os.scandir`・`builtins.open`・`time.monotonic` の 5 つを呼ばないこと(呼ばれたら落ちるものに置き換える)
    - `result` を書き換えないことと、stdout と stderr に何も出さないこと

## v4.43.3

### 変更

- `setup.sh`(plugin を使わない導入のスクリプト)で、引数の誤りのときに「理由を出す → 使い方を出す → 終了コード 2 で終える」を書いていた 5 か所を、関数 `usage_error` にまとめた。理由の文は、今の字面のまま渡す。外から見た動き(理由の文言・`ERROR: ` が付くか・出力先・出す順序・終了コード)は変わらない。([Issue #349](https://github.com/Yuki-Maeda-valour/workflow/issues/349))
  - 理由は stderr〈標準エラー〉へ、使い方は stdout〈標準出力〉へ出す。
  - 理由を出さずに使い方だけを出す所と、使い方を出さずに終了コード 1 で終える所は、形が違うのでまとめていない。
  - 5 か所のうち 2 か所(プロジェクトパスが空のときの検査)は、引数の解析がパスの欠けを先に止めるので起きない。テストでは起こせないので、置き換えた後の理由の字面は差分で確かめた。
  - 先に、今の動きを固定するテストを `scripts/test_setup.py` に 5 件足した。照らすのは次の 5 つ。まとめる前の版でも全件が通ることを確かめた。
    - 到達できる 3 か所の理由の、stderr の全体
    - 誤りが 2 つ重なったときに、どちらの理由が出るか
    - 導入する skill の元のフォルダ(`plugins/dev-workflow/skills`)が無いときの検査が、モードが無いときの検査より先で、引数の誤り(`不明な引数` で確かめる)より後であること
    - 理由が使い方より先に出ること(`不明な引数` の 1 か所で確かめる)
    - stdout を閉じたときに、使い方の出力の失敗で止まること(終了コード 1)

## v4.43.2

### 変更

- タスク本文の復元を受け持つ補助 `restore-taskmd.py` の `stop_child` で、同じ 4 行を 3 回くり返していた。この 4 行を `reap_if_exited(child)` にまとめた。4 行は、子のプロセス(この補助が起動した `cp`)が終わっていれば `wait` で回収し(終わったことを受け取り)、`self.child` を空にして `True` を返す処理。外から見た動き(子に送る合図の順序・`wait` を呼ぶ回数・戻り値・終了コード・応答)は変わらない。待つ長さと間隔を決める行(`until` の計算・`while` の条件・`time.sleep`)は変えていない。([Issue #348](https://github.com/Yuki-Maeda-valour/workflow/issues/348))
  - `stop_child` は 28 行から 22 行になった。`reap_if_exited` は 6 行。
  - 先に、今の動きを固定するテストを `scripts/test_restore_taskmd.py` に 9 件足した。偽の子で `stop_child` を直接呼び、子に呼ぶメソッドの並び・戻り値・`self.child` が空(`None`)か・`self.child_unreaped` の値を照らす。
    - 待ちの間に回収する 2 件は、`STOP_SECONDS` を置き換えずに既定の値で流す。ほかの 7 件は 0 に置き換える。
    - まとめる前の版でも全件が通ることを確かめた。

## v4.43.1

### 変更

- `issue-body.py`(Issue 本文を読み書きする入口)の `run`(82 行)を、サブコマンドごとの `run_update`・`run_snapshot`・`run_create` に分けた。外から見た動き(引数・停止の文言・誤りが重なったときに出る文言・stdout〈標準出力〉の JSON・終了コード・`gh` を呼ぶ順序)は変わらない。([Issue #347](https://github.com/Yuki-Maeda-valour/workflow/issues/347))
  - `run`(13 行)は、`update`・`check-checkboxes` なら `run_update` に渡して返す。それ以外は、origin〈既定の名前 `origin` で登録した、共有の置き場〉の解決・`preflight` なら権限の結果を返して終えること・出力先の検査をしてから振り分け、結果から本文を除く。
  - 先に、今の動きを固定するテストを `scripts/test_issue_body.py` に 19 件足した。照らすのは次の 4 つ。分ける前の版でも全件が通ることを確かめた。
    - `run` の中の 13 の停止の、stderr〈標準エラー〉の全体と、そこまでの `gh` の呼出し(`gh api` を除く。サブコマンドの組だけ)
    - 誤りを 2 つ重ねたときにどちらが出るか(`update` は origin より先に控えを読むこと、`snapshot` は origin の解決 → 出力先の検査 → 各サブコマンドの検査の順、`create` は出力先の検査 → 各サブコマンドの検査の順を含む)
    - `try` が受ける例外の型(`create` の `OSError`・`ValueError` と、`update` の `UnicodeError`)
    - 成功したときの stdout の JSON のキーの集合(`body` が無いことを含む)
  - そのため、テストの偽の `gh`(`GH_STUB`)に、足すだけの状態のキーを 3 つ設けた。キーが無いときの動きは変わらない。

## v4.43.0

### 変更

- 文書の中で英語のままだった語(コードの名前・決まった書式の外)を、日本語に直した。#202 と別のファイル 30 本(組 1)が対象。#202 と同じ 8 本は、#202 の扱いが決まってから直す。([Issue #224](https://github.com/Yuki-Maeda-valour/workflow/issues/224))
  - 決まった訳がある語は、Git・Python などの日本語の文書の訳にした: exit N・rc N → 終了コード N(79 か所)・stage → ステージする(32)・hash → ハッシュ値(31)・index → インデックス(24)・filter → フィルター(18)・ref → 参照・snapshot → スナップショット・plugin → プラグイン・patch → パッチ。
  - 決まった訳が無い語は、ふつうの日本語にした: helper → 補助スクリプト(決まったスクリプトは `publish-guard.py` などの名前)・repo → リポジトリ・bytes → バイト列・cwd → 作業ディレクトリ・false positive → 誤検出・before / after → 変更前と変更後・migration → マイグレーション・type → 種類・spike → 短い試作・spawn → 起動・vs → 「と」・or → 「か」。ホストの道具の名前を動詞に使った「Read し」「Write する」は「読む」「書く」にした(35 か所)。
  - state は指す物で書き分けた: `review-guard.py` などが保存する記録は「状態の記録」、`diagnostic-git.md` の `STATE` は「保護記録」。guard は仕組みの名前で書いた(`environment-guard.py` のコピー)。`diagnostic-git.md` の policy は「除外の指定」、binding は「保護記録・管理ルートとの結び付け(`state_binding`・`management_binding`)」にした。
  - `do-task/SKILL.md` の clean checkout は「機密・既存の未追跡・無視された生成物を持ち込まずに新しく作った作業ツリー(clean checkout)」と書いた(`run-checks` が作る一時リポジトリで、レビューした変更を含む)。
  - 英語が 4 語以上混ざる行は、意味を変えずに文を組み直した(多くは `diagnostic-git.md`)。`create-task/SKILL.md` の 1 行は、200 字を超えたので 2 つの項目に分けた。
  - Git や OS の専門語(HEAD・OID・stdout・submodule・detached HEAD・lockfile など)は英語のまま残し、ファイルごとに初めて出す所に説明を添えた。
  - 組 1 のファイルの中で、「フィルタ」を「フィルター」に、「終了値」を「終了コード」に、`diagnostic-git.md` の「作業木」を「作業ツリー」にそろえた。`init-project/SKILL.md` の太字の項目名の「opt」は「任意」にした(名前で指す所は無かった)。
  - 直さなかった所: `update-doc/SKILL.md` の無人入口の文のうち、`test_environment_guard.py` が字面を照らす文(hash・helper・plugin。#341 と重なるため)/ 見出し(`task-directory.md` の「## helper の使用」・`risk-checks.md` の「migration 欠落」など。後の組でまとめて扱う)/ 決まった書式(`path:line`・`- 検証器記録:` の行)/ `doc`・`import`・`id` と品質ゲートの名前(`format`・`test`・`build`)・表示の値 `skip` / data-audit の欄の名前と指摘キーの種類の名前 / Serena のメモリのカテゴリの名前(`tech`・`structure` など)/ コマンドの字面(`/update-doc --task` など)。
- 言葉の検査の除外の一覧(`scripts/wording-exceptions.json`)の許す形「exit 30 は縮退」を「終了コード 30 は縮退」にし、`test_validate.py` と設計書 §6 の例の同じ字面も直した。
- 文書の字面を照らすテスト(`test_diagnostic_contract.py` の 6 か所・`test_issue_workflow_contract.py` の 15 か所)を、新しい言い方に合わせた。照らす中身は弱めていない。
- 言い換え表(`writing-for-people.md`)に、迷いやすい英語の行を 8 つ足した(stage・index・hash・exit N/rc N/終了値・snapshot・state・guard・helper。補足は「使わない言い方」。state の行には、`implement-guard.sh` の `take` が作る記録を「保護記録」と書くことも添えた)。

## v4.42.2

### 変更

- `implementation-git.py`(実装担当が Git の状態を読む入口)の `parse_input`(58 行)を、引数の受け付け方を組み立てる `build_parser()` と、`run` の引数を検査する `validate_run_args(args)` に分けた。外から見た動き(引数の受け付け方・誤りの文言・誤りが重なったときに出る文言・help の出力・終了コード)は変わらない。([Issue #346](https://github.com/Yuki-Maeda-valour/workflow/issues/346))
  - `parse_input` は、文字の検査・解析・`prepare` か `run` と読取り操作の指定の確かめ・cwd(作業フォルダ)の解決・`prepare` ならそこで返すこと・検査の呼出しの順だけを持つ(11 行)。50 行を超える関数は 0 個になった。
  - 先に、今の動きを固定するテスト `scripts/test_implementation_git_input.py` を足した。照らすのは次の 4 つ。分ける前の版でも全件が通ることを確かめた。
    - 今まで確かめていなかった分岐
    - Git を呼ぶ前に止まる引数の誤りの文言の字面(文字の検査〈UTF-8・NUL〉と、cwd を解決できない誤りは除く。argparse〈Python 標準の引数解析〉が作る誤りは、先頭の `ERROR [input] 引数が不正: ` まで)
    - 誤りを 2 つ重ねたときにどちらが出るか(`run` の読取り操作の指定 → cwd の解決 → 検査の順を含む)
    - help 8 種の出力

## v4.42.1

### 変更

- 無人ループ `loop.sh` に埋め込んだ Python(`PY_HELPER`)から、使われていない 9 関数と 2 つのサブコマンド(`snapshot`・`compare`)を消した。2026-10-06 の #191 で `loop-state.py` の `snapshot`・`compare`(照合する範囲を広げたもの)に置き換わり、呼出しが無かった。外から見た動き(CLI・出力・終了コード・判定・実行の順序)は変わらない。([Issue #341](https://github.com/Yuki-Maeda-valour/workflow/issues/341))
  - あわせて import の `difflib`・`hashlib`・`subprocess` を外し、消した処理を指していたコメント(`loop.sh` の見出しと `git-config-digest.py`)を直した。`loop.sh` は 3393 行から 3251 行に、埋込み Python は 613 行・31 関数から 471 行・22 関数になった。
  - 登録したサブコマンドと実際の `py` の呼出しが一致することを確かめるテスト `scripts/test_loop_helper_commands.py` を足した。決まった書き方(`py` の後に名前を字面で書き、行頭か `$(`・`|`・`&&`・`;`・`then`・`do` などの直後に置く形)でない `py` の出現があれば落ちる。見落とすより、落ちる方を選んだ。二重引用符の中の文と、ヒアドキュメント(複数行の文章をコマンドへ渡す書き方)の中の決まった書き方は、呼出しとして数える(限界。テストで固定した)。
  - `scripts/test_environment_guard.py` で、置く偽のモジュールに `json.py` を足した。`hashlib` を外した後も、`hook-settings` の隔離した起動(`-I`)が外れたことを見つけられるようにするため。
  - `scripts/test_safe_git_callers.py` から、消した行にだけ当たっていた除外 2 つを消した。

## v4.42.0

### 変更

- 文書のふつうの語で分かりにくい言い方を、文脈ごとに言い換えた。24 ファイル・275 か所。([Issue #337](https://github.com/Yuki-Maeda-valour/workflow/issues/337))
  - 「担保」11 か所: 「確かめる」「守らせる」「保つ」「保証する」にした(例: 品質を確かめる・読み取り専用は指示で守らせる)。
  - プロセスグループの意味の「群」45 か所: 毎回「プロセスグループ」と書いた。`runtime-requirements.md` と `external-runners.md` の「今回起動したプロセス群」は、`--foreground` を付けない GNU `timeout` が作るプロセスグループを指すことを確かめてから直した。テストのケースの組の「群」2 か所は「その文字で始まるケースすべて」「2 種類」にした。
  - 「陽性対照」「陰性の対照」「正常対照」「対照」23 か所: 「比べるための起動」「比べるためのケース」「止めてはいけない正常な例」など、文脈に合う言い方にした。`ship-task/references/loop.md` の太字の項目名「陽性対照」は「比べるための起動」に改名した。名前で指す所は無かった。
  - 「変異」「変異テスト」22 か所: 「わざと壊したコピー」「壊し方」「わざと壊したコピーで確かめるテスト」にした。`external-runners.md` の太字の項目名「変異テスト」2 か所も「わざと壊したコピーで確かめるテスト」に改名した(名前で指す所は無かった)。自己テストの出力に出る名前「変異 `x`」14 か所は字面を残し、`external-runners.md` で初めて出す所に説明を添えた(`runtime-requirements.md` には説明が既にある)。
  - 判断や結果を寄せる比喩の「倒す」「倒れる」31 か所: 「〜にする」「〜と判定する」「〜と見なす」「〜になる」にした。
  - 「素の」36 か所: 何が付いていないかを書いた(安全用のオプションを付けない `git status`・`CDPATH=` も `-P` も付けない `cd`・持ち場名を付けない `reviewer`・リンクにしていない言及・名前だけの引数 など)。`loop.md` の太字の項目名「人が素の端末で行う」は「人がホストのセッションの外の端末で行う」に改名し、名前で指す 1 か所も直した。
  - テストを付けない「回帰」35 か所: 「回帰テスト」にした。`runtime-requirements.md` の手順の名前「…の回帰を Mac で回す手順」は「…の回帰テストを Mac で回す手順」に改名し、名前で指す 2 か所も直した。設計書の太字の項目名「do-task の補助スクリプトと回帰の必要環境」も「…回帰テストの必要環境」に改名した(名前で指す所は無かった)。
  - 「読込」「書込」「書込み」33 か所: 「読み込み」「書き込み」にした(送り仮名をそろえた)。
  - 「打ち直す」37 か所: 「もう一度実行する」(名詞は「再実行」)にした。`unattended-mode.md` の「委託するサブエージェント」の要点の行と、それを引く 3 か所(`do-task/SKILL.md`・`review-protocol.md`・`update-doc/SKILL.md`)を同じ変更で直した。
  - 直さなかった所: 決まった語「回帰の疑い」、雛形の表の見出し「回帰検知条件」、data-audit で決めた名前「観点群」と、ふつうの「〜群」(モデル群・ファイル群など)、初めて出す所に言い換えが既にある「冪等」。同じ送り仮名の揺れの「読取」「呼出」「書換」はこの変更の範囲の外。
- 文書が説明しているスクリプトの文を、同じ言い方に直した。
  - `loop-permission.py` の deny の固定の文: 「打ち直さず」→「もう一度実行せず」。
  - `implement-guard.sh` の `NOTE: 選べる実行条件 1・2` の行: 「読込先」→「読み込み先」。自己テストの `M27` の照らす字面も直した。
  - `validate.py` の ERROR の文: 「読込失敗」→「読み込みの失敗」、「素の言及」→「リンクにしていない言及」。
  - `check-process.py` の文: 「プロセス群の不在を確認できない」→「プロセスグループの不在を確認できない」。照らすテスト 2 本も直した。
- 文書の字面を照らすテスト(`test_issue_workflow_contract.py` の 3 か所。`github-issue.md` の「書込直後」「書込前」)を、新しい言い方に合わせた。
- 言い換え表(`writing-for-people.md`)に、検査 11 に足した語の行(補足が「置き換える語」)と、「群」「対照」「変異」「回帰」の行(補足が「使わない言い方」)と、「回帰テスト」の行を足した。

### 追加

- `validate.py` の検査 11(置き換える語)に、字面で分けられる語を足した: 担保・倒す(「に倒す」「へ倒す」「に倒れる」の形と、間に「しか」「必ず」「も」「は」が入る形。「を倒す」などは探さない。「に」「へ」の後に続く形は、字どおりの意味〈椅子を後ろには倒さない など〉でも検出する限界がある。そのときは「傾ける」「横にする」などに言い換える)・素の(前に漢字が付く「要素の」などは除く)・打ち直す・読込・書込・陽性対照・陰性対照・正常対照(どれも間に「の」が入る形〈陽性の対照など〉も)。
  - 「群」「対照」(単独)「変異」「回帰」は、ふつうの意味や決まった語と字面で分けられないので足さなかった。設計書 §6 の「文書の中で置き換える語」の行に、足した語と、足さなかった語とその理由を書いた。
  - 検出するテスト・検出しないテスト(新しい言い方・前に漢字が付く「素の」・ふつうの意味の「倒す」・検査で探さない語)・言い換え表と定義の行で除くテスト・もう 1 つの定義の行では除かないテストを 5 件足した。

## v4.41.0

### 変更

- 人への報告でファイルを示すときは、開けるリンクを添える決まりを足した。([Issue #335](https://github.com/Yuki-Maeda-valour/workflow/issues/335))
  - 正本は `do-task/references/writing-for-people.md` の新しい「9. ファイルへのリンク」。対象は、書いた・変えたファイルと、変える前に確かめてもらう既存のファイル。リンクの文字はパスの字面のまま書く。
  - 足さない所も決めた: 字面を変えない行と一覧(結果の行・判定の行・候補モード〈指摘を実装せず、`候補_` のファイルに書き出して終える動かし方〉のパスの一覧など)、完了報告のコピー用の枠、Issue と PR の本文、作る文書、AI への依頼文。理由も書いた。
  - 完了報告の型(8 節)に、リンクはまとめの段落に置き、枠の中のパスは字面のまま書くことと、枠の「リンク」は PR・Issue の URL だけにすることを足した。枠の中の手元のパスはリポジトリからの相対で書き、リポジトリの外のファイル(自動メモリ・一時ファイルなど)は枠に書かず、まとめの段落だけに置く(利用者名を含むホームのパスを、ほかの人や AI へ渡さないため)。完了報告の型を使う skill は、この決まりを引き継ぐ。
  - ホストごとのリンクの形は、解決表〈役割の名前を、実際に使う AI の仕組みに対応づける表〉`do-task/references/delegation-map.md` の新しい §9 に置いた。Claude Code のターミナルは `` `パス:行` `` の形。ほかの表示とほかのホストは未確認と書いた。人が見ているセッションが worktree の外(本体など)にあるときは、worktree の中のファイルを、worktree のフォルダを含めた相対パスか絶対パスで書く(本体の変更前のファイルが開かないように)。セッションがその worktree の中にあるときは、その worktree からの相対で書く。事実と出典(Linux と WSL でファイルのパスを開くのに要るファイルマネージャの条件と、観察した版を含む)は設計書 §7-3 だけに置いた。
  - init-project の生成物一覧の表のパスに、リンクを添えると書いた。
  - 利用者が確かめた結果(2026-11-05)を足した。Orca という表示のアプリの中の Claude Code では、Markdown のリンクの形・`` ` `` で囲んだ `絶対パス:行`・囲まない絶対パス・`file://` の URL・`` ` `` で囲んだ相対の `パス:行` の 5 つが開けた(1 つの環境での観察で、版は未確認)。Claude Desktop では、プロジェクトの外のパスが開けなかったことがある(条件は未確認)。事実は設計書 §7-3、形は解決表 §9 の表の行に置いた。9 節には、作業ディレクトリの外のファイルは表示によっては開けないので、開けなくてもコピーできるよう、リンクの文字をパスの字面のまま書くことを足した。
  - `scripts/test_writing_rules.py` に、9 節の見出し・「足さない所」の 2 項目(5 節の (i) の行と一覧・完了報告のコピー用の枠)・8 節の枠の「リンク」の字面を照らすテストを足した。
- 「メモリ」の呼び分けを決めた(利用者が選んだ)。AI が自分で書き残す記憶は「自動メモリ」、プロジェクトの知識として残すもの(Serena のメモリなど)は「プロジェクトのメモリ」と書く。([Issue #335](https://github.com/Yuki-Maeda-valour/workflow/issues/335))
  - 言い換え表の「メモリ」の行を「プロジェクトのメモリ」にし、指示のファイル(`AGENTS.md`・`CLAUDE.md`。Claude Code の文書が「プロジェクトレベルのメモリファイル」と呼ぶ物)とも別の物だと書いた。どちらか分からない「メモリ」「メモ」を、使わない言い方として足した。根拠(Claude Code の日本語の文書の呼び方)は設計書 §7-3 に置いた。
  - 人に出す報告の型と案内の「メモリ」を書き分けた: update-doc の完了報告、understand-project の報告の型 4 か所、init-project の `AGENTS.md` の雛形 3 か所(見出し「ドキュメント / プロジェクトのメモリ参照」と、それを指す行と、`/update-doc` の行。init-project の追記提案は、前の版の見出し「ドキュメント / メモリ参照」を同じセクションとして扱い、不足とみなさない)、reflect-decisions の案内、`ship-task/references/loop.md` の 1 か所、`README.md` の skill の一覧。
  - 口調を当てない文の一覧の「メモリ」を「プロジェクトのメモリ・自動メモリ」にした(`AGENTS.md` と、init-project の口調の雛形 2 つ)。
  - 意味が 1 つに決まっている「メモリ」(Serena のメモリの手順・計算機の記憶装置の意味など)は変えていない。

## v4.40.0

### 変更

- 文書の分かりにくい言い方を直した。([Issue #333](https://github.com/Yuki-Maeda-valour/workflow/issues/333))
  - 「試験」72 か所を意味で分けた。自動のテストは「テスト」、実行時の小さな試しは「試し」、人が実機で確かめたものは「実機での確認」、試験用の Issue は「テスト用の Issue」にした。
  - `ship-task/references/loop.md` の見出し「自動メモリの隔離試験(H32)」は「自動メモリの無効化の実機での確認(H32)」に改名した。見出しを名前で指す所は無かった。
  - 「全回帰」を「全回帰テスト」にし、初めて出す所に「回帰テストをすべて流すこと」を添えた(`AGENTS.md`・`README.md`・設計書)。
  - 「レビュー役」を「レビュアー」、「実装役」を「実装担当」にした(利用者が選んだ言い方)。役割の名前として使う `implementer` は変えていない。
  - 同じ作りの「まとめ役」「検証役」は、設計書の 27 語の言い換えに合わせて team-lead(作業を進め、結果を確かめる側の AI)にした。
  - 「検証器」は、`scripts/validate.py` を指す所を `validate.py` と名前で書き、一般の検証のコードを指す所を「検証のスクリプト」にした。決まった行 `- 検証器記録:` と、その行を名前で指す所は変えていない。
  - 指摘の重さの呼び名を「深刻度」にそろえた(「重大度」2 か所・「重要度」1 か所)。レビューと設計書の点検の返答の形を決める所に、値の言い換え(`blocker`〈重大。直すまで先へ進めない〉・`major`〈直すべき問題〉・`minor`〈軽微〉)を添えた。値の字面は変えていない。
  - 「変換する」「形をそろえる」の意味の「直す」8 か所を、「形をそろえた値」「変換し」「書き換えて打つ」にした。修正の意味の動詞「直す」は残した。
  - 内部だけの造語を平易な言い方にした: 直読み → 直接読む(利用者のプロジェクトへ出る `AGENTS.md` の雛形も)・峻別 → はっきり分ける・一時物 → 一時ファイル(フォルダも含む所は「一時ファイルやフォルダ」)・子起動 → 子プロセスとしての起動・非ファイルタスク → ファイルを持たないタスク・退行 → 後戻りなど文脈に合う言い方・追随 → 合わせる・起票 → 書き起こす。
  - 「冪等」を初めて出す所(skill の文書 4 ファイルと設計書)に「何度実行しても同じ結果になる」を添えた。
- 言い換え表(`writing-for-people.md`)に、設計書の「文書の中で置き換える語」の語(19 語と今回の 14 語)と、会話で通じなかった言い方(直し・表の語・検証器・深刻度の 1 字の略・モデル指定)と「冪等」を足した。
  - 補足が「置き換える語」の語は、会話でも文書でも使わないと決まりに書いた。正本は設計書 §6 の 2 行で、文書の中は検査 11 が止める。会話は `validate.py` が検査しないため、言い換え表にも載せた。
  - 補足が「使わない言い方」の語は、人に出す文で補足の意味で使う所だけに当てると書いた。同じ字面の別の意味(モデルを指定する仕組みの「モデル指定」など)と、名前には当てない。
  - 深刻度の 1 字の略の行は、レビューの指摘の深刻度(`severity`)に範囲を絞った。data-audit の深刻度(重大・高・中)と stack-research の深刻度(高・中・低)は、決まった値として字面のまま書く。

### 追加

- `validate.py` の検査 11(置き換える語)に 14 語を足した: レビュー役・実装役・まとめ役・検証役・全回帰(後ろが「テスト」の形は除く)・試験・直読み・峻別・一時物・子起動・非ファイルタスク・退行・追随・起票。
  - 設計書 §6 の「文書の中で置き換える語」の行に、語と言い換えを足した。
  - 検出するテスト・検出しないテスト(新しい言い方・全回帰テスト・決まった行 `- 検証器記録:`)・定義の行で除くテストを 5 件足した。
- 検査 11 の各語が、言い換え表の「置き換える語」の行に載っていることを確かめるテストを 1 件足した。語を足すときに言い換え表だけ漏れると落ちる。
- 文書の字面を照らすテスト(`test_issue_workflow_contract.py` の 3 か所)を、新しい言い方に合わせた。

## v4.39.0

### 追加

- `validate.py` に、言葉の決まりを守る検査を 3 種追加した。([Issue #225](https://github.com/Yuki-Maeda-valour/workflow/issues/225))
  - 27 語を初めて出す所の言い換え、本文の言い換えの重複、名前でもコードでもない「縮退」を ERROR にする。
  - 対象は各 skill 直下の `SKILL.md` と `references/**/*.md`。言い換え表の文書だけを正確なパスで除く。
  - 27 語と言い換えは `docs/design.md` の表から読む。表の欠落・重複も検査する。
  - 名前と報告の型の除外を `scripts/wording-exceptions.json` に集めた。定義元・使うファイル・許す字面・理由を記録し、定義の実在を検査する。
  - 下線形式の見出しや参照形式のリンクも解釈する。開発依存に `markdown-it-py` と、それが依存する `mdurl` を、版を固定して追加した。
  - 許す字面に名前を含めない登録は、一覧の項目が `short`(短い呼び名と印)を明示したときだけ認める。名前の字面では分岐しない。
  - 印は、定義の行に在る字面のうち、数字だけの終了値の番号・①〜⑳・`**…**` か ` / ` で区切った状態名(2 字以上)に限る。
  - `縮退する` のような動詞の形は、名前全体を含む形でも登録できない。
  - 空白・全角空白を挟んだ動詞(`縮退 する`)も登録できない。本文では、許す形の末尾の「縮退」の後に、空白・全角空白と、同じ段落・同じ項目の中の改行 1 つを挟んで動詞が続く所も検出する(空行の後や、次の箇条書き・見出し・引用の行は動詞とみなさない)。引用(`>`)の中の行(箇条書きの項目の中の引用を含む)では、次の行が同じか浅い深さの引用なら、その頭の `>` を読み飛ばし、同じ引用の段落の動詞も検出する(浅い行は Markdown では同じ段落の続きと読まれるため。深い行は越えない)。
  - 本文で許す形を除くときも、先頭・末尾が数字の形は、外側が数字でない所だけを除く(「縮退の 32」は「縮退の 320」に当たらない)。強調・コードの印は字数によらず飛ばして見る。
  - 名前全体を含むかの判定にも同じ数字の境目を当てる(「32 縮退」の許す形に「132 縮退」は登録できない)。
  - 許す形にリンク・文字参照・HTML の書き方は使えない。本文で許す形の隣にそれらがあれば、隠さずに検出する。
  - 英字の語と「X(Y)」の形の語の数え方は、設計書の表の字面から導く。検査の中に語のコピーを持たない。
  - 初出・重複・名前の除外・Markdown の境界を、検出する試験と検出しない試験で確かめる。除外一覧の各項目は、ファイルと許す字面の組ごとに確かめる。

### 変更

- 8 ファイル・17 組の初出の言い換えを直した。9 組は言い換えを足し、8 組は後ろの言い換えを初出へ移した。
  - 名前と報告の型に添えた言い換えは動かしていない(検査で数えないため)。`do-task/SKILL.md` は 500 行を維持した。
  - v4.37.0・v4.38.0 で足された文の 4 ファイル・6 組も、初出に言い換えを置いた(`github-issue.md` の 3 組など)。
  - 設計書と `AGENTS.md` に、検査の範囲と名前を追加する手順を書いた。README と設計書 §5-24 に、Markdown の解析に使う依存を書いた。
  - 今の文書には無いまれな形の限界(強制改行・見えない字・引用の深さの数え方・引用と箇条書きの交互の入れ子)を design §6 に書いた。
- 名前の登録をやめた「縮退条件」の 6 か所を、「内蔵に切り替える条件」(番号で指す所は「縮退 ⑤」)に直した。
  - `external-runners.md` の 3 か所も、登録した名前の形か平易な言い方に直した(「縮退後に…」→「内蔵に切り替えた後に…」など)。

## v4.38.0

### 追加

- init-project の最後の質問に「タスクの置き場」を追加した。origin が GitHub で `gh` があるときだけ、ファイル(推奨)か GitHub Issue を選べる。([Issue #320](https://github.com/Yuki-Maeda-valour/workflow/issues/320))
  - 条件を満たさない場合と `--yes` はファイルを選ぶ。既存の明示値は保持する。
  - profile の雛形に `task_store` を追加した。Issue を選ぶとタスク用フォルダを作らず、案内も Issue にそろえる。
  - 生成する `AGENTS.md` に、設定を読まない古い版ではローカルのタスク MD を作らない注意を入れる。
  - 既存のタスク MD があれば件数と保存先を示す。Issue 方式では読まれないため、ファイル方式で終えてから切り替えるか、手で Issue に移すよう案内する。

### 変更

- このリポジトリに `task_store: github-issue` だけの設定ファイルを置いた。`AGENTS.md` の手書きの運用を縮め、設定と `github-issue.md` を正本にした。
  - 古い版向けの完了記録の形は残す。現在の版では、設定による Issue 方式のステータス行と完了記録を必須にする。
  - 開いた Issue にもステータス行が必要なことと、追加する位置を明記した。その行だけを追加しても、設計レビューの本文の値は変わらない。
- init-project は、既存の設定に雛形の値が残る場合や YAML が読めない場合に停止する。差分提案では埋めず、人が先に直すよう案内する。
  - Issue 方式の生成では `task_dir` と直前のコメントを消す。`file` なら古い版向けの注意の行だけを消す(見出しと表の間の空行は1つ残す)。
- design §7-3 に、2026-11-04・gh 2.103.3・試験用 Issue #331 での作成・更新・取得と、古い控えでの更新停止の実測を記録した。
  - 作成直後は最終編集者と日時が null、履歴は0件だった。更新直後は履歴2件が見え、最終編集と一致した。100件を超える履歴のページ送りなどは未確認のまま残した。
  - `preflight` で対象のリポジトリ・公開範囲・`ADMIN` 権限を取得した実測も追記した。公式本文の再確認は未確認のまま残した。

## v4.37.0

### 追加

- `task_store: file | github-issue` でタスクの置き場を選べるようにした。既定はファイル。([Issue #320](https://github.com/Yuki-Maeda-valour/workflow/issues/320))
- create-task は Issue 本文へ設計を書く。do-task は Issue 本文のチェックと設計の値を確かめ、完了・中断の結果を本文へ記録する。
- ship-task の対話は `--task=#<番号>` または Issue の URL から、実装・文書同期・PR 作成まで進める。
  - 既定のブランチ名は `task/issue-<番号>`。タスク MD を新設・stage せず、PR 本文に `Closes #<番号>` を書く。
  - PR と Issue のリポジトリを開始時と公開直前に比べる。`--no-pr`・`--design-only` は開始時の比較から除く。
  - 承認した設計の値と完了後の全文の値を保持する。実装・文書の commit 前後と公開前に Issue を取り直して比較する。
- update-doc の対話は Issue の完了記録を入力にする。`task_store: github-issue` は完了ステータスと do-task の検証記録を必須にする。権威参照ファイルによる運用では、その運用が定めた完了記録も受け付ける。
  - 指定が無ければ、このセッションの完了 Issue を使う。複数なら選んでもらう。無ければ番号を質問する。全量監査も選べる。
  - 中断・停止・保留の記録は、完了の形に当たっても完了記録に数えない。実装 commit の検証前の中断は完了を取り消す。検証後の文書同期・公開での停止は実装完了を保つ。
  - push より前の公開失敗はまず会話で報告し、push・PR の成否を確かめる。push より前の失敗だけ、Issue に記録する前は、同じセッションの state と保持値で公開をやり直せる。この場合は、人がやめると決めたとき・セッション終了時だけ Issue に記録する。
  - push 以後の失敗(SHA の照合・追跡設定・PR 作成・作成後の照合)では、Phase 5 をやり直さない。公開停止を Issue に記録してから、push・PR の成否を確かめ、残った操作だけを手で打つ形で示す。
  - 手動の PR 作成は `--body-file - < <PR本文ファイル>` で標準入力から本文を渡す。作成を案内する直前に、安全用のオプションを付けた `git push --dry-run --porcelain` で、リモートのブランチの先頭が保持したレビュー済みの SHA と一致することを確かめる。不一致・確認不能なら PR 作成のコマンドを示さず止める。
  - 作成後は `gh api` で head・base のブランチ名・head の SHA・両方のリポジトリ・head の所有者・PR の URL と番号を照らす。作成済みの PR を探すときも同じ条件を使い、重複作成しない。
  - Issue 方式で push より前に公開が失敗したときは、公開停止を記録するまで各工程の内訳を会話に残す。Issue 本文を変えず、同じ state と保持値でやり直せる条件を保つ。
  - 中断の記録を書いた後は、検査つきの Phase 5 をやり直せない。文書同期は `/update-doc --task=#<番号>` で再開し、その後の commit・公開は手動のコマンド列を示す。公開の案内には、保持した検証根拠と Issue 本文・対象リポジトリの再確認を含める。
- `issue-body.py` に本文の取得・権限確認・作者と編集履歴の確認・更新前後の一致確認をまとめた。チェックだけの更新を検査する。偽の `gh` でネットワークを使わず試験する。
  - 履歴を調べる範囲は、人の承認または実行用の取得成功で保持した日時から決める。新しい開始では全履歴を調べる。本文の設計レビューの日付は境界に使わない。
  - bot や他人が書いた本文の採用は人に確かめる。本文が変われば確認を取り直す。開始時に回数と理由を伝え、2回目以降は承認した本文との差分と編集者を示す。
  - 書込直後は本文と最終編集者を確認する。編集履歴の整合は次の通常の取得で確認する。書込直後の結果は更新用に再利用しない。
- 外部本文を使う `review-guard.py` では、保護するローカルのタスクディレクトリを省略できる。指定した場合の保護は維持する。

### 変更

- タスクのパスを明示しても、先に `task_store` を検査する。profile の構文や値が不正なら停止する。
- `task_store: github-issue` のステータス行の欠落・重複は、実装を始める前に止める。
- 品質コマンドは profile の `quality` → 動的検出 → 権威参照ファイルの順で補う。本文にしかないコマンドは実行前に人に確かめる。
- 無人ループ・発見の実行・候補モードはファイル方式だけを受け付ける。ship-task・update-doc の `--unattended` も Issue 方式では停止する。
- このリポジトリの `AGENTS.md` に完了記録の形を明記した。init-project と本リポジトリの profile への切り替えは別の変更で行う。

## v4.36.0

### 変更

- 作業を終える報告を、別の AI や人にそのまま渡せる形にそろえた。([Issue #319](https://github.com/Yuki-Maeda-valour/workflow/issues/319))
  - `writing-for-people.md` の末尾に「完了報告の型」を追加した。まとめ・7 項目のコピー用の枠・必要な依頼の順に書く。
  - 枠は 10 行前後とし、段落の印を付けない。確認していないことは理由とともに残す。レビュー役など各役割のモデルは、`delegation-map.md` の「委託先の短い説明」に従い、自己申告の値(無ければ起動時の説明の値に「確認前」。外部の AI は実行記録の値)を「確かめたこと」に書く。
  - `ship-task` と `do-task` の完了報告を共通の型にした。`ship-task` の中で呼ぶ skill は枠を出さず、最後に `ship-task` が 1 つだけ出す。確認の内訳は PR 本文などの記録に残す。
  - `do-task` の Phase 6 のレビュー役 3 体の説明は、`review-protocol.md` の「3 体構成」への参照にした(中身は変えていない)。
  - `ship-task` の PR 本文に、各工程の結果(skill 名・反復回数・判定)と続行判定の結果を、PR の作成前に書く。作成後は本文を書き換えない。
  - ほかの 11 skill に、共通の型への参照か、使わない理由を記した。報告自体が成果物になる監査・調査・検査・片付けの一覧は、その形式を保つ。
  - `無人の周の結果: …` と `レビュー判定: …` は、枠の外の最後の行に保つ。候補のパス一覧と結果の行の並びも変えていない。
  - `writing-for-people.md` の対象の表・口調の決まりと、設計書の要約を合わせた。
  - `scripts/test_validate.py` のリンク検査の試験は、「原則」の節だけから置き換える行を選ぶようにした。完了報告の手順にも同じファイルへのリンクを置ける。

### 追加

- `scripts/test_writing_rules.py` に、完了報告の型を確かめる試験を 6 件追加した。
  - 7 項目の順序、段落の印を付けないこと、全 skill の参照と例外の理由、`ship-task` の枠を 1 つにすることを確かめる。
  - 書式が決まった最後の行を枠から分けることと、失敗・未確認・完了条件を省かない決まりも確かめる。

## v4.35.0

### 変更

- 報告・質問・選択肢・Issue と PR の本文で、番号が理由・判定・指摘そのものになるときは「番号: 中身」で一言添える決まりを足した。([Issue #314](https://github.com/Yuki-Maeda-valour/workflow/issues/314))
  - 書き方の正本(`writing-for-people.md`)の 4・5・7 節と、設計書の共通規約・執筆規約・レビューの観点に書いた。
  - 保留の行の停止条件と、結果の行の理由を番号で示すときは、番号を先に置く。例は `G3: 無人の前提を欠く`、`S4: 承認の後に本文が変わった`。既存の行を読み取る処理と、朝の報告の `HOLD_CODE` の行は変えていない。
  - ship-task の続行判定は、該当項目の番号と名前を報告する。比較不能の報告は、比較する要素の名前を書く。data-audit と候補の出典は、観点の ID と名前を書く。
  - 参照先を示すだけの番号と、手順の本文・相互参照の番号は残す。書き方の 8 項目・決まった見出し・決定録・過去の版の記述は変えていない。
- `loop.sh` の表示から、説明のない内部の番号を除いた。
  - 「D21 に外れる」は「パスの文字の制限(loop.md §3)に外れる」にした。ブランチ名にならない場合も、その理由を言葉で示す。
  - worktree を消せなかった報告の「— D4」を除いた。「失敗には数えない」という説明は残した。
  - 古い表示文を保存されたファイルから読み戻して判定する処理は無い。字面を照らす `loop-selftest.sh` の期待値も合わせた。

### 追加

- `scripts/validate.py` に検査 12(番号だけの理由)を足した。
  - skill の文書・設計書・README の結果の行と保留の行の例に限り、理由が番号だけなら ERROR にする。コードフェンスとインラインのコードも検査する。
  - 番号に説明がある例と、本文の参照番号は通す。すべての番号に説明を求める検査は作っていない。
  - 括弧や読点などで終わる結果の行と、番号で終わる保留の行も検査する。
  - 検出する例と通す例の試験を足した。`test_writing_rules.py` は、新しい決まりが指定の節にあることも確かめる。
  - `test_review_guard.py` で、`S4: 承認の後に本文が変わった` が保留の行にそのまま出ることを確かめる。全角の `：` と括弧で番号を区切る理由は拒否する。
  - `test_loop_task_text.py` で、「番号: 中身」と既存の空白区切りの保留理由から、同じ番号を取り出せることを確かめる。

## v4.34.0

### 変更

- AI エージェントを起動するときの短い説明と、人に出す報告に、実際に動くモデルの名前を版まで書く決まりにした。([Issue #325](https://github.com/Yuki-Maeda-valour/workflow/issues/325))
  - モデルを指定しない委託(`internal` と、1 体だけのときの素の `reviewer` など)は、起動時の説明に確認前の値(起動後に本人の申告で確かめる前の値)を書き、「確認前」と添える(例 `Review 325 (<モデル名と版>・確認前)`)。表示(起動時の説明と報告のモデルの欄)には「継承」「セッションと同じ」とは書かない。実際に動くモデルはセッションと同じとは限らない(エージェント定義のモデル → 既定のサブエージェントのモデル → セッションのモデルの順で決まる)。2 体が同じモデルで動いたことは、報告のモデル名が同じことで分かるので、補足しない。
  - 同じ理由で、`internal`・素の `reviewer`・継承の持ち場の定義を「モデルを指定しない持ち場(ふつうはセッションと同じモデルで動く)」に直した(`delegation-map.md`・`review-protocol.md`・`external-runners.md` §1・do-task の Phase 6・設計書 §4 と §6・profile の雛形)。
  - `scripts/validate.py` が「継承枠」を見つけたときの置き換えの案内を、「「継承の持ち場」または「モデルを継承する持ち場」」から「「継承の持ち場」または「モデルを指定しない持ち場」」にした。
  - モデルを指定する持ち場(`strong` / `alt` 系)は、指定した別名ではなく、解決した名前と版を書く。
  - ホストの内蔵の委託には、返答の先頭で自分のモデルの名前と版を報告させる(自己申告)。人に出す報告には自己申告の値を書き(無ければ起動時の説明の値に「確認前」を付ける)、起動時の説明と違えばその違いも書く。
    - 委託する skill(create-task・do-task・data-audit・stack-research・update-doc・reflect-decisions・init-project・tool-check)の、委託の解決の決まり(tool-check は `--fix` の独立レビューの行)の下に、依頼文で自己申告を求める行を足した。do-task の implementer への委託プロンプトに必ず含めるものと、data-audit の委託の返答形式にも足した。
  - 外部ランナーは、ランナー名・CLI の版・モデル名を書く。起動前の値は設定の値(上書きされうる)として「確認前」と添え、報告には実行記録の値を書く。設定ファイルは丸ごと読まず、最上位の `model` の行だけを取り出す。
  - 取れないものは「未確認」と書き、推測で埋めない。
  - 一般の決まりを設計書 §5-3 に、ホストごとの入れ先と取り方を `delegation-map.md` の「委託先の短い説明」に、外部ランナーの取り方を `external-runners.md` §5 に書いた。設計書 §7-3 に、ホストがセッションと委託先に渡すモデルの情報・モデルを指定しない委託のモデルの決まり方・Codex の出力のヘッダの行(2026-11-04 の実測で標準エラーに出た)と設定の上書きの事実を足した。
  - 報告の型に、委託先のモデルの名前と版を書く欄を足した。レビュアーは do-task の完了報告と追加修正記録・ship-task の PR 本文・create-task と update-doc の完了報告・reflect-decisions の反映サマリ・設計レビューの行の `編成`・`review-protocol.md`。実装を受け持った AI は do-task の完了報告と追加修正記録・ship-task の PR 本文・`external-runners.md` §12-5。create-task の完了報告には設計書を点検する AI と調べものを受け持つ AI、data-audit の報告のヘッダにはスキャンを受け持った AI も足した。tool-check の出力には、`--fix` で独立レビューをしたときのレビュー役のモデルを足した。
- `review-agent.sh`・`implement-agent.sh` の実行記録の「モデル」の行を直した。以前は `--model` が無いと `(ランナー既定)` とだけ書いていた。
  - `--model` を渡したときは `<名前>(--model で指定)`、渡さないときはプローブ(疎通の確かめ)の出力から読めた `<名前>(ランナー既定。プローブの標準エラーから読んだ)` の形にした。読めなければ `ランナー既定(未確認)` と書く。
  - 「CLI の版」の行を足した。プローブの出力から読み、読めなければ `未確認` と書く。
  - 2 行は、プローブの直後に 1 回だけ書く。プローブの前に終わったとき(dry-run・判定の拒否・中止など)は、結果の行の前に書く。
  - 読む形は、ランナーの既定表(スクリプトの中の表と、`external-runners.md` §4・§12-6 の表の「プローブの出力から読む形」の列)に持たせた。Codex は `model: <名前>` の行と `OpenAI Codex v<版>` の行。形を持たないランナーは「未確認」。
  - 読んだ値は表示だけに使い、判定には使わない。表示する前に制御文字を `?` に置き換え、200 文字で切る(`diff-snapshot.sh` の表示の値と同じ扱い)。

### 追加

- `review-agent-selftest.sh` と `implement-agent-selftest.sh` に M 節を足した。モデル名と CLI の版を読めたとき(標準エラー・標準出力・両方に違う値があるとき)・読めないとき・制御文字を含むとき・`--model` を渡したとき・長い値・プローブの失敗・dry-run・プローブの前の停止・プローブ中の中止(TERM)・想定外の失敗と、既定表の列とスクリプトの読む形の一致を確かめる。

## v4.33.0

### 変更

- 「サイレント」を、何をしないかが分かる言い方に置き換えた。([Issue #317](https://github.com/Yuki-Maeda-valour/workflow/issues/317))
  - 「サイレント縮退禁止」→ 場所ごとの意味に合わせて書いた。外部のレビュアー・implementer が使えずに内蔵に切り替える所(`review-protocol.md`・`external-runners.md` §10・do-task の外部の実装の手順 8・設計書 §5-9)は「黙って内蔵に切り替えない」、init-project の MCP の設定の 2 形式を生成しない所は「黙って生成をやめない」。`external-runners.md` §1 は直前の文が既に「黙って内蔵だけで済ませない」と書いていたので、括弧書きを消した。
  - 「サイレントスキップ禁止」→「黙って飛ばさない」(create-task・do-task・data-audit・ship-task)。設計書 §5-19 は「確認を黙って飛ばさない」、data-audit の最終ゲートの「サイレントスキップしていない」は「黙って飛ばしていない」にした。
  - 「サイレント切り捨て禁止」→「黙って切り捨てない」、「サイレント無視禁止」→「黙って無視しない」(`delegation-map.md`)。
  - 「サイレント続行」→「知らせずに続ける」(ship-task の原則 2)、「サイレント禁止」→「黙って引き継がない」(設計書の走行中の失敗の引き継ぎ)。
  - 規則の名前も改名し、指す所を直した。data-audit の原則 7 の太字の名前は「黙って飛ばさない」、do-task の手順 8 の太字の項目名「報告(サイレント縮退禁止)」は「報告(黙って内蔵に切り替えない)」にした。手順 8 の字面で節を切り出す試験(`scripts/test_diagnostic_contract.py`)も合わせた(切り出す範囲は変わらないことを確かめた)。
  - 言い換え表(`writing-for-people.md`)の「縮退」の行で、名前の例に挙げていた「サイレント縮退禁止」は「解決できないときの縮退」にした。
  - 決定録と過去の版の記述は変えていない。
- init-project の移行の名前「経路 a」「経路 b」を、中身を表す名前にした。
  - 「経路 a」→「互換形からの移行」、「経路 b」→「未移行からの移行」。同じ SKILL.md の中の指す所(移行フローの定義・分類の表・承認の質問・最終ゲートなど)もすべて直した。「両経路共通」は「どちらの移行も共通」にした。
  - 人に示す警告の定型文「(経路 a では削除後に / 経路 b で完成形を選ぶと)」→「(互換形から移すと削除後に / 未移行から完成形を選ぶと)」。
- do-task の「対話の本文の照合」で、名前のように使っていた名詞の「控え」を中身の言い方にした。
  - 「前の控えと照らす」→「前に控えた値と照らす」、「新しい控えに取り込まない」→「新しく控える値に取り込まない」、「控えを捨てる」→「控えた値を捨てる」、「控えか今の値」→「委託の直前の値か今の値」、「控えが無い Phase 4」→「控えた値が無い Phase 4」。
  - 動詞の「控える」と、試験が照らす「として控え」の文は変えていない。
- 設計書 §6 に「置き換えも検査もしない語」の行を足した。「経路」「入口」「控え」は、一般の語として扱い、置き換えず、検証器でも探さない。
  - 言い換え表と 44 語には入れず、27 語・44 語・置き換える語 4 語の数は変えない(44 語に入る「ふつうの日本語の語 3 語〈結末・段階・候補〉」とは別の扱い)。
  - 理由: 一般の語で、ふつうの意味で使う所がほとんどなので、字面だけでは独自の意味で使う所を探し分けられない。`external-runners.md` の「レビュー経路」「実装経路」は冒頭の対応表で決めた名前で、試験にも結び付いている。
  - 人に出す報告・質問の型の中で、同じファイルの中だけで決めた記号の名前になっている所だけを直す(上の「経路 a」「経路 b」)。

### 追加

- `scripts/validate.py` の検査 11(置き換える語)に「サイレント」を足した。見つけたら ERROR にして、言い換え先を示す。試験も足した。
  - カタカナの字面「サイレント」を探す。規則の名前・太字の項目名の中も探す。「サイレン」と英字の `--silent` は探さない。
  - 語の組は「文書の中で置き換える語」にした。設計書 §6 のその定義の行に「サイレント」の言い換えを書き足し、その行だけを除く。

## v4.32.0

### 変更

- 内部だけの言葉を、意味の分かる言葉に置き換えた。([Issue #316](https://github.com/Yuki-Maeda-valour/workflow/issues/316)・[Issue #318](https://github.com/Yuki-Maeda-valour/workflow/issues/318))
  - 「フル段階」→「双方向でやり取りできる環境」、「標準段階」→「一方向だけの環境」、「最小段階」→「別の AI を使えない環境」。設計書 §5-17 の太字の名前(**フル**・**標準**・**最小**)と、data-audit の報告の「実行形態」の値も同じ言い方にした。
  - 「段階判定」「実行段階(の判定)」→「やり取りの範囲の判定」。`delegation-map.md` の軸 8 の名前、設計書 §5-17 の見出し(「実行環境のやり取りの範囲の判定と縮退プロトコル」)、各 SKILL.md の原則の項目名「実行段階の判定」も直した。
  - 「結末の行」→「結果の行」。ファイルごとに初めて出す所に `無人の周の結果: …` の形を添えた。`loop.md` の太字の項目名「結末の行の選び方」は「結果の行の選び方」にした。
  - 「止めの印」→「止める印」、「守る値」→「控える値」、「対話点」→「人に確かめる場面」(「対話点番号」→「人に確かめる場面の番号」)、「報告点」→「判断を仰ぐ点」。
  - 名前も改名し、指す所を直した。`unattended-mode.md` §4 は「人に確かめる場面の表」、`unattended-mode.md` と `discover-mode.md` の §7 は「周の中で控える値と照合(改竄ガード)」、`candidate-mode.md` §3 は「人に確かめる場面と工程の置き換え」、`review-protocol.md` の見出しは「修正後の再レビュー(双方向でやり取りできる環境)」にした。
  - コマンドの中のプレースホルダ `<守る値>` は `<控える値>` に、`<対話点番号で始まる理由>`・`<対話点番号で始まる停止条件>` は `<人に確かめる場面の番号で始まる理由>`・`<人に確かめる場面の番号で始まる停止条件>` にした。それを照らす試験のデータ(`scripts/fixtures/safe_git_document_inventory.json`)、`loop-selftest.sh` の置き換えの表、`scripts/test_implementation_git.py` の切り出しの字面も合わせた(切り出す範囲は変わらないことを確かめた)。
  - 「縮退」を設計書 §6 の 4 つの分け方で見直した。結末の値なのにコードで書いていない所は `縮退` に、外部の AI が使えない所は「内蔵に切り替える」に、道具が無い所は「代わりの手段に切り替える」に、段階を下げる所は「段階を下げて続ける」にした(設計書・`delegation-map.md`・`review-protocol.md`)。解決表の §6 を指す所は、名前「解決できないときの縮退」を字面のまま書いた。
  - 設計書 §6 の「名前は字面のまま」「置き換える語」と、報告の型の「名前」の決まりを、名前とプレースホルダも改名する方針に合わせて書き直した。言い換え表(`writing-for-people.md`)の補足も合わせた。
  - 書式が決まった行(`無人の周の結果: …`・`- 結末: …`)の字面は変えていない。決定録と過去の版の記述も変えていない。
  - 「段階」だけ・「結末」だけは、置き換える語にせず、検査でも探さない。3 つの環境を指していた「段階」だけの所は、「環境」「やり取りの範囲」などに直した(「どの段階で」→「どの環境として」、「段階を問わず」→「環境を問わず」、「段階の定義」→「3 つの環境の定義」、「ツールの実在で段階を決める」→「…やり取りの範囲を決める」など)。「段階を下げて続ける」のような、ふつうの意味の「段階」は残した。
  - スクリプトのコメント・docstring・試験の表示名は、改名した名前を名前として指す所だけを直した(`git-config-digest.py` の docstring の「周の中で控える値と照合」、`loop-selftest.sh` の「結果の行の選び方」)。語として使うだけの所は変えていない。
- `loop.sh` と `review-guard.py` が人に出す文字列を新しい言葉にした。
  - 止める印のファイル `stop-mark.md` の見出しは「# 無人ループの止める印」にした。報告と終了の案内の「止めの印」も「止める印」にした。
  - 周の判定の文字列「失敗(結末の行が無い)」「失敗(結末の行が読めない)」は、「失敗(結果の行が無い)」「失敗(結果の行が読めない)」にした。
  - 報告の行「- 保留の停止条件の対話点番号: …」は「- 保留の停止条件(人に確かめる場面の番号): …」にした。`loop.md` の報告の説明も「保留の停止条件(人に確かめる場面の番号)」にそろえた。
  - `review-guard.py` のエラーの文は「保留は承認返答を付けず、人に確かめる場面の番号で始まる理由と、次の操作が必要」にした。
  - 古い字面を、保存されたファイル(前の版が書いた `stop-mark.md`・状態ファイル・報告)から読み戻す所は無い。止める印はファイルの有無だけを見るので、前の版が置いた `stop-mark.md` もそのまま働く。
  - 字面を照らす試験(`loop-selftest.sh`)と、`loop.md` の判定の表と説明も合わせた。
- `README.md` の「止めの印」も「止める印」にした。

### 追加

- `scripts/validate.py` の検査 11(置き換える語)に「フル段階」「標準段階」「最小段階」「段階判定」「実行段階」「結末の行」「止めの印」「守る値」「対話点」「報告点」を足した。見つけたら ERROR にして、言い換え先を示す。試験も足した。
  - 字面だけを探す。「段階」だけ(「段階を下げて続ける」など)・「実行の段階」・「結末」だけ(結末の値・`- 結末: …` の行)は探さない。
  - 「止めの印」「守る値」「対話点」「報告点」は、これまで探す検査が無く、地の文の残りを見逃していた。
  - 3 つの環境の古い名前は、組み合わせた語のほかに、太字の `**フル**`・`**標準**`・`**最小**` と、「フル / 標準 / 最小」「標準・最小」のような並びも探す。並びは、「フル」か「標準」の後に区切り(`/`・`／`・`・`)と「標準」か「最小」が続く形だけを探す。「標準出力」「標準の」「報告調 / 標準」「標準・軽量」など、ほかの意味の「標準」は探さない。
  - 除外に、設計書 §6 の「- **置き換える語**」で始まる定義の行を足した。免除の印は使わない。
  - 定義の行で除くのは、その行で定義する語の組だけにした。「- **置き換える語**」の行は止めの印・守る値・対話点・報告点だけを、「- **文書の中で置き換える語**」の行はそのほかの語(枡・フル段階・結末の行など)だけを除く。これまでは、定義の行の全体を検査から外していた。
  - 定義の行が設計書にちょうど 1 行ずつあるかを確かめ、0 行・2 行以上なら ERROR にする。

## v4.31.2

### 変更

- 文書の比喩の言葉「写し」「宛先」「前置き」を、意味に合うやさしい言葉に置き換えた。([Issue #315](https://github.com/Yuki-Maeda-valour/workflow/issues/315) の後半)
  - 「写し」→「コピー」。試験のためにわざと壊したものは「わざと壊したコピー」。動詞の「写す」「複写しない」「書き写し」は「コピーする」「書く」「載せる」など、文に合う言い方にした。
  - 「一時ツリー」の言い換えの「ファイル一式の一時的な写し」も「一時的なコピー」にした。言い換えの表(`writing-for-people.md` と設計書 §6)と、その言い換えを添えた各所をそろえた。
  - 「宛先」(メッセージを送る相手の名前)→「送る相手」「送る相手の名前」。`delegation-map.md` の軸 4 の名前「宛先識別」は「名前での識別」にした。この名前を指す所と、その字面を照らす試験(`scripts/test_diagnostic_contract.py`)も直した。
  - 改名先・ssh の接続先・push の送り先の意味の「宛先」は、「改名先」「接続先」「送り先」にした。
  - 「前置き」(git に付ける安全用のオプション)→「安全用のオプション」。見出し「Git の共通安全前置き」(do-task・ship-task)は「Git の共通の安全用のオプション」に、設計書の「公開経路の安全前置き」は「公開経路の安全用のオプション」にした。
  - コードの例の `<前置き>` は `<安全用のオプション>` にした。それを照らす試験のデータ(`scripts/fixtures/safe_git_document_inventory.json`)もそろえた。
  - 別の意味の「前置き」は、それぞれの意味の言い方にした。「cd の前置き」→「先頭に付ける `cd`」、「予約語の前置き」→「前に付く予約語」、「前置き比較」→「先頭が一致するかの比較」、「前置きのフラグ」→「先頭に置くフラグ」、「前置きの mount」→「パスの頭を付ける mount」。`loop.md` §2 の太字の項目名「前置き」は「下準備」にした。
  - 対象: skill の文書・テンプレートと、設計書・README。スクリプトの文字列・コメント、決定録、過去の版の記述は変えない。

### 追加

- `scripts/validate.py` の検査 11(置き換える語)に「写し」「宛先」「前置き」を足した。見つけたら ERROR にして、言い換え先を示す。試験も足した。
  - 「写し」は、動詞「写す」の活用と「複写」も探す。「丸写し」「筆写する」のようなコピーの意味の複合語も探す。前に漢字が付く語は「〜写す」「〜写し」などの形だけを探し、名詞のまま探すのは「複写」だけ。前に描・転・模・映・試・書・接・実・特・速・縮・透・活・投・連・盗・大 のどれかが付く語(一般の語として使う決まった語。描写・転写・模写・活写・大写しなど)と、「写真」「写像」は探さない。一覧に無い漢字が前に付く語は、意味を問わず探す(探したくない語が新しく出たら一覧に足す)。
  - 「宛先」は「宛て先」も探す。
  - 「前置き」は、「以前置き…」の形と、後ろが「置き換え」「置き場」になる形を探さない。

## v4.31.1

### 変更

- 文書の分かりにくい内部の言葉を、やさしい言葉に置き換えた。([Issue #313](https://github.com/Yuki-Maeda-valour/workflow/issues/313)、[Issue #315](https://github.com/Yuki-Maeda-valour/workflow/issues/315) の前半)
  - 「能力帯」→「性能の段」。モデルの性能の高さの区分のこと。skill の説明文〈frontmatter の `description`〉も直した。
  - 「私有」→「専用の」。この処理だけが使う、の意味。
  - 「素通り」→「見逃される」「検査をすり抜ける」。検査が働かずに通ること。
  - 「塞ぐ」→「防ぐ」。「経路が塞がる」は「使えなくなる」、「受理側を塞ぐ」は「受け付けないようにする」にした。
  - 「git 出口」→「commit・push・PR の受け持ち」。設計書 §5-20 の名前も「commit・push・PR の受け持ちの規律」にして、指す所も直した。
  - 対象: skill の文書と設計書。スクリプトの文字列・コメント、決定録、過去の版の記述は変えない。
  - 「写し・宛先・前置き」の語は次の PR で直す。

### 追加

- `scripts/validate.py` の検査 11(置き換える語)に、上の語を足した。見つけたら ERROR にして、言い換え先を示す。試験も足した。
  - 「出口」だけでは探さない。「git 出口」「git の出口」だけを探す。

## v4.31.0

### 変更

- 文書の「枡」を「持ち場」に置き換えた。「持ち場」は、委託先(作業を任せる AI)1 体ごとの受け持ちのこと。主にレビュー役で、implementer(実装を受け持つ AI)も 1 つの持ち場として数える。([Issue #312](https://github.com/Yuki-Maeda-valour/workflow/issues/312))
  - 「継承枠」は「継承の持ち場」にした。セッションのモデルをそのまま使う持ち場のこと。
  - 同じ意味で使っていた「明示指定枠」「単一枠」「追加枠」なども「持ち場」で書くようにした。
  - 持ち場の名前 `internal` / `strong` / `alt` は変えない。`internal` はセッションと同じモデル、`strong` は使える中で最も強いモデル、`alt` はそれとは別のモデルを使う。
  - 対象: 解決表〈役割の名前を実際の AI の起動方法に対応づける表〉・外部ランナーの手引き〈外部の AI のコマンドを使う手順〉・レビューの手順・do-task の本文・設計書・`/init-project` の profile の雛形。
- レビュー役(委託先)を起動するときの短い説明に、持ち場の名前ではなく、実際に指定したモデルを入れる決まりを足した。([Issue #311](https://github.com/Yuki-Maeda-valour/workflow/issues/311))
  - 例: `Review 284 (<指定したモデル>)`。ホストの一覧に出る文字列が、この説明になる。
  - モデルを継承する持ち場は「継承」と書く。分かればホストのモデルを入れてよい。
  - 委託先の名前(`reviewer-internal` など)は変えない。
  - 外部ランナーを裏で動かすときのコマンドの説明にも、ランナー名と指定したモデルを入れる。

### 追加

- `scripts/validate.py` に、「枡」「継承枠」を skill の文書と設計書から探す検査を足した。見つけたら ERROR にして、言い換え先を示す。試験も足した。([Issue #312](https://github.com/Yuki-Maeda-valour/workflow/issues/312))
  - 除外: 言い換え表 `writing-for-people.md` と、design §6 の置き換える語の定義の行(`- **文書の中で置き換える語**` で始まる行)。免除の印 `<!-- validate-allow: 理由 -->` はこの検査には効かない。

## v4.30.0

### 追加

- 新しい skill `/cleanup` を足した。AI のセッションが作って残した worktree・作業用コンテナ・作業ファイルを、読み取りだけで棚卸しして片付ける。([Issue #284](https://github.com/Yuki-Maeda-valour/workflow/issues/284))
  - worktree: 1 つのリポジトリに、本体とは別の作業フォルダを足す Git の仕組み。
  - 集める項目: 各 worktree の未コミットの変更・未追跡・未 push のコミット・既定ブランチへの取り込み・PR の状態・中を作業ディレクトリにしているプロセス・最終使用日・ロック。
  - 「削除してよい / 確認が必要 / 残す」に分け、承認を得てから `git worktree remove`(`--force` なし)で消す。
  - ローカルのブランチもリモートのブランチも消さない。使用中のものは消さない。
  - 未コミットの変更・未追跡がある worktree は、`--force` なしの `git worktree remove` が拒否するので、消せない(中身を退避するか手で消すよう案内するだけ)。
  - ほかにコピーの無いもの(無視されたファイル・DB のボリューム)は、1 件ずつ確認する。
  - コンテナの実行環境が無いときは、その節を省いて報告する。
- ship-task の完了報告に、このタスクで作った worktree の片付けの案内を足した。PR のマージ後に消せる worktree と、`git worktree remove <パス>`(`--force` なし)を出す。worktree を作っていなければ出さない。

### 変更

- worktree の方針を `docs/design.md` §5-26 に書き、do-task・ship-task の原則に同じ内容を書いた。([Issue #284](https://github.com/Yuki-Maeda-valour/workflow/issues/284))
  - 1 つのエージェントの作業はリポジトリ本体で行う。worktree は、複数のエージェントが同じリポジトリを並行して触るときだけ作る。
  - 置き場所は `<repo>/.claude/worktrees/<名前>` の 1 系統にする。
  - PR がマージされた worktree は、作った側が片付けるか、案内を出す。
  - 対象外: 無人ループの周の worktree と、外部レビューの一時ツリー。機構が作って自動で消すため。
  - 今後 skill が作業用コンテナを起こすときは、`--rm` を基本にし、残すときは `--label dev-workflow.task=<タスク>` を付ける。
- `.claude/worktrees/` を git が無視する決まりを足した。
  - 作る側(do-task・ship-task)は、作る前に `git check-ignore` で確かめ、無視されていなければ、対話では作業を始める前(基準コミットを控える前)に `.git/info/exclude` に足すか人に確かめる。
  - 無人では `.git/info/exclude` に書かず、worktree を作らずに本体で作業する。
  - このリポジトリの `.gitignore` と、`/init-project` の `.gitignore` の雛形に `.claude/worktrees/` を足した。
- `/cleanup` の安全策: 無視されたファイルがある worktree は「確認が必要」、`dev-workflow-loop:` のロックは「残す」、消す直前に識別情報を取り直して照らす、detached HEAD・同名ブランチの過去の PR・既定ブランチ未設定を確認が必要に倒す。
- skill の数が 12 から 13 になった。`plugin.json`・`marketplace.json`・`README.md`・`scripts/test_validate.py` の件数と、`docs/design.md` §2 の図と表を合わせた。

## v4.29.5

### 修正

- 読み取り専用の診断(`diagnostic-git.py`)の `run` が、sparse index の repo で、元の `.git/objects` に新しい tree object を書いていたのを直した。展開で Git が新しく書く object は、診断の私有の領域の objects へ置く。([Issue #302](https://github.com/Yuki-Maeda-valour/workflow/issues/302))
  - object: Git がファイルの中身(blob)・フォルダの中身の一覧(tree)などを記録したもの。`.git/objects` に、1 件ずつのファイル(loose)か、まとめたファイル(pack)で置く。
  - stage: 変更を index に登録すること(`git add`)。
  - sparse index: 作業ツリーに一部だけを展開するとき、展開しないフォルダを 1 つの項目(フォルダの項目)にまとめて持つ index の形式。
  - 展開: フォルダの項目を、中の全ファイルの項目に戻すこと。Git は展開の後に、まとめの tree object を書こうとする。既に在れば、その object を持つファイルの更新時刻だけを新しくする。無ければ新しく書く。
  - 私有の領域: 診断が元の repo を変えないために作る、自分だけの Git 管理領域(`diagnostic-private.py`)。
  - alternates: 別の objects の置き場を「読むだけ」の参照として足す Git の仕組み(objects の置き場の `info/alternates` に、その置き場のパスを書く)。
  - 原因:
    - 私有の領域の Git 設定は固定値だけで、`index.sparse`・`core.sparseCheckout` と sparse-checkout の式のファイルが無い。その状態で Git が index を読むと(`ls-files`・`status --porcelain`)、sparse index を展開する。
    - 診断は、元の objects をそのまま書き込める置き場(`GIT_OBJECT_DIRECTORY`)として渡していた。そのため、展開のときの tree object が元の objects に向かった。
    - 変更を stage した repo では、まとめの tree が無いので、元の objects に新しい tree object が増えた。これは、元の repo へ書かない約束(`diagnostic-git.md` §8)に反する。
    - 変更を stage していない repo では、既存の object を持つファイルの更新時刻が変わった(中身は同じ。[#274](https://github.com/Yuki-Maeda-valour/workflow/issues/274) の macOS 実機の検証で見つけた)。
    - `run` はどの操作(status・diff・files・show)でも index を読むので、毎回起きた。sparse index でない repo では起きない。
  - 直し方:
    - 私有の領域の objects の置き場(今までは空)を `GIT_OBJECT_DIRECTORY` にした。元の objects は、その置き場の `info/alternates` に書いて読むだけにした。
    - 元の objects が自分の alternates を持つときは、診断がたどった置き場をすべて 1 行ずつ書く。元の objects を 1 行だけ書く形では、元から 6 段つないだ置き場の object を Git が読めず、終了値 23 で止まる(Git がたどる段数に上限があるため)。
    - 書く順は、診断がたどった順(`info/alternates` の行の順・深さ優先。Git と同じ)のまま元以外を書き、元の objects を最後に書く。元へ戻る参照が無い repo では、Git は今までと同じ深さ・同じ順で置き場をたどる。
    - 元を先に書かない理由: 元から 6 段の連なりで、Git が起動のたびに stderr へ「nesting too deep」の行を出す。診断は子の stderr を合わせて 1 MiB までしか受けないので、多くのファイルを見る `run` が終了値 20 で止まる。設計レビューの実測では、約 550 bytes の置き場のパスと 800 ファイルの `status` で、元を先頭にした形は終了値 20、元を最後にした形と直す前は終了値 0・子の stderr 0 bytes だった。
    - 名前で並べ替えた順も使わない。枝分かれのある連なりで、元から近いのに奥まで長い道を持つ置き場が先に来ると、Git が上限を超えて読みに行き、毎回エラーを出した(設計レビューの実測)。
    - 行は Git の C 形式の引用(`"…"`。`\\`・`\"`・`\n` を戻す)で書く。パスに改行や `"` があっても 1 行に収まる。
    - 私有の objects に書かれた object は、診断の終わりに私有の領域ごと消える(今までと同じ)。
    - 診断の結果・終了値・元の objects の検査(たどった置き場を順に残す 1 行を除く)・呼び出し側の環境の検査は変えていない(元の alternates の連なりが 6 段までで、元へ戻る参照が無い repo。それ以外は下の限界)。
  - 試験: `scripts/test_diagnostic_formats.py` に 5 件を足した(13 件 → 18 件)。
    - stage した sparse index の repo で、status・diff・files・show の `run` の前後に、元の objects のファイルの名前・中身・mode が変わらないこと(新しい object が無いこと)。object を 1 件ずつのファイル(loose)で置いた場合と、`git gc --prune=now` で 1 つのファイル(pack)にまとめた場合の 2 件。
    - stage していない sparse index の repo で、名前・中身・mode が変わらないこと(時刻の変化は許す)。
    - sparse index でない repo で、名前・中身・mode・mtime がすべて変わらないこと。
    - 元の object をすべて、元から 6 段つないだ alternates の置き場へ移した repo で、`show` が終了値 0 で正しい中身を返すこと。
    - 時刻は mtime だけを比べる(ctime は試験から決まった値にそろえられないため)。
  - 実測(Mac〈macOS 26.6.2 / arm64・Git 2.54.0〈Apple Git-157〉・Python 3.14.4〉と Ubuntu 22.04 の容器〈root 以外・Git 2.51.0・Python 3.10.12〉で同じ結果):
    - 直した後は `test_diagnostic_formats.py` の 18 件が OK。
    - 直した後の試験を直す前の製品と組んだ写しでは、stage した 2 件(loose・pack)だけが FAIL(名前の集合が違う。元の objects に新しい tree object が 2 件増えた)。ほかの 16 件は通った。
    - 直した後に時刻が変わったファイル: stage した repo の loose で既存の 2 件、pack で pack のファイル 1 つ、stage していない repo で既存の loose 4 件、sparse index でない repo で 0 件。直す前も、新しい object の 2 件を除いて同じ数だった。
    - わざと壊した写し(Mac):
      - `run` の後に元の objects へ空の blob を 1 つ書く試験の写しでは、名前・中身を比べる 4 件がすべて FAIL。
      - `run` の後に元の objects の 1 つの mtime を変える試験の写しでは、sparse index でない repo の 1 件だけが FAIL。
      - 私有の `info/alternates` に元の objects を 1 行だけ書く製品の写しでは、6 段の試験が FAIL(終了値 23・`git-failed`)。
  - 限界:
    - sparse index の repo では、既存の object を持つファイル(loose か pack)の更新時刻(mtime・ctime)の更新が残る。元の repo が alternates を持つとき(`git clone --shared` など)は、その先の置き場(別の repo のこともある)のファイルの時刻も変わる(直す前も同じ)。
    - 元の alternates の連なりが 7 段以上の repo では、私有の alternates に並べた置き場から奥の段も読めるようになり、診断が今まで止まった場面で止まらなくなりうる(推測)。このような repo は普通は無いので受け入れる。
    - 元へ戻る alternates の参照がある repo(互いの置き場を参照する 2 つの repo など)では、元が主の置き場でないので、Git が起動のたびに「nesting too deep」を出しうる(設計レビューの実測。直す前の形は出さない)。多くのファイルを見る `run` が、子の stderr の上限で終了値 20 で止まりうる(推測)。まれな形なので受け入れる。
    - 6 段の試験は 1 ファイルの `show` だけで、子の Git の stderr を見ない。そのため、元を先に書く誤りで子の stderr が増えることまでは見つけない。
      - 子の stderr を記録する仮の `git` を置けば、1 件 2 秒ほどで見つけられる(実装のレビューで確かめた)。設計の範囲の外なので、この版では足していない。

### 変更

- `diagnostic-git.md` の約束に、sparse index の repo の時刻の例外を書いた。([Issue #302](https://github.com/Yuki-Maeda-valour/workflow/issues/302))
  - §8: sparse index の repo では、Git が私有の領域で index を読むときに展開し、元の objects と、その alternates の連なりの置き場にある、既存の object を持つファイルの更新時刻を新しくすることがある。中身・mode・object の数は変えない。
  - §12: 元の objects は私有の objects の `info/alternates` で読むだけにし、Git が書く object は私有の側へ置く。
  - 時刻の更新まで止めない理由: sparse index かどうかの判定・index の読み方の変更・Git の版の分け(Git 2.34 は `ls-files --sparse` を知らず、終了値 129 で止まる。設計レビューの実測)が要るため。私有の領域に固定の sparse の設定と式を置く案は、設計レビューの実測で時刻の変化も 0 件にできたが、採らなかった。

## v4.29.4

### 修正

- macOS で、`implement-guard-selftest.sh`(実装を外部の AI に任せる前後の保護の自己試験)の変異 `b` が、期待するケース `G7` が変異を見つけていなくても PASS に見えていた穴を塞いだ。変異 `b` は、`G7` の config-changed・hooks-changed の「git の呼び出しが 0 回」の 2 行が落ちることも確かめる。製品(`implement-guard.sh`)は変えていない。([Issue #300](https://github.com/Yuki-Maeda-valour/workflow/issues/300))
  - 変異テスト: 試験の対象の写しをわざと 1 か所壊して作り、対応するケースが落ちることを確かめる仕組み。変異 `b` は、hooks(Git が決まった操作のときに自動で動かす処理)・config(Git の設定)の検査を、Git による再取得より後ろへ動かす変異。
  - 子スイート: 写しを対象にして、この自己試験を `--only <ケース>` で回し直したもの。変異 `b` では `--only G7,E1`。
  - 原因:
    - 変異 `b` の判定は、子スイートの出力に `FAIL  G7 ` で始まる行が 1 行でもあれば、変異を見つけたとしていた。
    - macOS では、`G7` の `順序の検査(restore-taskmd): exit 0` の行が、元の対象(変異を当てない製品)でも落ちる。タスク本文の復元の補助が、起動時の試し(本番のコピーの前に、短いファイルを写してみる処理)で止まるため(`REASON=fd-copy-unavailable`。[#285](https://github.com/Yuki-Maeda-valour/workflow/issues/285)・[#271](https://github.com/Yuki-Maeda-valour/workflow/issues/271))。
    - そのため、`G7` が検査の順序の変化を見つけなくても、この 1 行で変異 `b` が PASS になっていた。
    - Linux では起きない(元の対象で `G7` は通る)。
  - 直し方:
    - `mutant` 関数に、変異 `b` だけの確かめを足した。子スイートの出力に `FAIL  G7 順序の検査(config-changed): git の呼び出しが 0 回` と `FAIL  G7 順序の検査(hooks-changed): git の呼び出しが 0 回` で始まる行があること(検査より先に Git を呼んだ証拠)を、1 行ずつ確かめる。無ければ FAIL にする。
    - 確かめる行の名前は、`case_G7` の `ckeq` の行の名前と字面を合わせた(コードの注釈にも書いた)。名前が食い違ったときは、確かめが FAIL になる側に倒れる。
    - 環境で省く形(`NOTE:` の行)は使わない。Mac でも変異 `b` を数える。
    - 変異 `b` の壊し方・期待するケース `G7`・対照 `E1`(写しでも通るはずのケース)・ほかの 25 変異・`G7` の中身は変えていない。
  - 試験の実測(2026-11-02):
    - `case_L` を変異 `b` だけにした写し(`bonly.sh`)と、そこからさらに `G7` の「git の呼び出しが 0 回」の 2 行を確かめずに PASS にした写し(`weak.sh`)を作り、`--only L` で回した。`weak.sh` は子スイートも同じ写しを回すので、`G7` が変異 `b` を見つけられない状態になる。
    - Mac(macOS 26.6.2 / arm64・bash 5.3.20・Git 2.54.0〈Apple Git-157〉。GNU coreutils 9.12・findutils 4.11.0・grep 3.12 を `PATH` の先頭に置き、`TMPDIR` を物理パスにした):
      - 直した後の `bonly.sh` は、終了値 0・PASS 9 件 / FAIL 0 件。足した確かめの 2 行が PASS。
      - `weak.sh` は、直す前は終了値 0・PASS 7 件 / FAIL 0 件(`ケース G7 が FAIL する` が restore-taskmd の行で PASS になる。これが穴)。直した後は終了値 1・PASS 7 件 / FAIL 2 件で、FAIL は足した確かめの 2 行。
    - Ubuntu 22.04 の容器(root 以外・bash 5.1.16・Git 2.51.0):
      - 直した後の `bonly.sh` は、終了値 0・PASS 9 件 / FAIL 0 件。
      - `weak.sh` は、直す前は終了値 1・FAIL 2 件(`スイートが非ゼロで終わる(実際: 0)` と `ケース G7 が FAIL する(FAIL の行が無い)`)。直した後は終了値 1・FAIL 4 件(この 2 行と、足した確かめの 2 行)。
    - Mac の全体は、直す前が終了値 1・PASS 1679 件 / FAIL 32 件(1381 秒)、直した後が終了値 1・PASS 1681 件 / FAIL 32 件(1410 秒)。FAIL の行の集合は同じで、新しく落ちた行は無い。FAIL は `B10` 2・`B12` 4・`G7` 1・`J1` 6・`J2` 8・`J3` 4・`J6` 5・`M6` 2 で、macOS の復元が起動時の試しで止まる既知の FAIL。変異 `b` の 9 行はすべて PASS。
    - 容器の全体は、直した後が終了値 0・PASS 1731 件 / FAIL 0 件。直す前は PASS 1729 件 / FAIL 0 件で、変異 `b` の PASS が 2 行増えた。
  - 限界:
    - 元の対象でも config-changed・hooks-changed の「git の呼び出しが 0 回」の行が落ちる環境では、`--only L` の変異 `b` は、また PASS に見える(元の対象の結果と比べないため)。全体の実行なら、`G7` そのものの FAIL として見える。
    - macOS の `G7` の restore-taskmd の行が落ちること自体は、直していない([#285](https://github.com/Yuki-Maeda-valour/workflow/issues/285)・[#271](https://github.com/Yuki-Maeda-valour/workflow/issues/271))。

## v4.29.3

### 変更

- 読み取り専用の診断(`diagnostic-git.py` とその部品。元のファイルと Git の記録を変えずに、Git の状態を読む道具)は、GNU grep でない grep では、起動時に `runtime-unavailable`(終了値 20)で止まるようになった。GNU grep の環境では、結果は変わらない。([Issue #303](https://github.com/Yuki-Maeda-valour/workflow/issues/303))
  - 原因: 必要環境の文書(`runtime-requirements.md`)は GNU grep を求めている。一方で、製品の起動時の確かめは `grep -E -z -f /dev/null` の終了値だけを見ていた。このため、BSD grep(macOS の `/usr/bin/grep`)も通していた。
    - 診断は、この grep で機密のパスを除く式を照らす。BSD grep は式の意味が GNU grep と違いうるので、除き方が変わりうる([#274](https://github.com/Yuki-Maeda-valour/workflow/issues/274) の比べでは、20 の式のうち 1 つが違った)。
  - 直し方: `diagnostic-runtime.py` の起動時の確かめに、`grep --version` の最初の行が `(GNU grep)` を含むことを足した。違えば `runtime-unavailable` で止まる。
    - 1 行目は、先頭一致でなく部分一致で見る。Homebrew の GNU grep は、実体の名前が `ggrep` なので `ggrep (GNU grep) 3.12` と出るため。
    - BSD grep の 1 行目 `grep (BSD grep, GNU compatible) …` は `(GNU grep)` を含まない。
    - 起動の仕方・時間の予算は、すぐ上の `-E -z -f` の確かめと同じ(`LC_ALL=C`・`PATH=os.defpath`)。
  - 試験: `test_diagnostic_io_boundaries.py` の `test_v01_missing_runtime_apis_git_and_grep_stop_before_observation` の末尾に、試しの段 `non-gnu-grep` を足した(この試験は、道具の欠けを段ごとに試す)。
    - 試験の中で偽の grep を作って渡す。`--version` には BSD grep の形の 1 行を出し、それ以外は何も出さずに終了値 1 を返す。
    - ほかの段と同じく、終了値 20 で止まり、計画のファイル(`--out` に渡した出力先)を作らず、元のデータを変えないことを見る。
  - 実測:
    - Mac(macOS 26.6.2 / arm64・Python 3.14.4・Git 2.54.0〈Apple Git-157〉。GNU grep 3.12 を `PATH` の先頭に置いた): 直した後の試験と直す前の製品の組み合わせでは、段 `non-gnu-grep` だけが `AssertionError: 0 != 20` で落ちた(直す前の製品は、偽の grep のまま `extend-plan` を通した)。直した後は通った。
    - Ubuntu 22.04 の容器(root 以外・Python 3.10.12・Git 2.51.0・GNU grep 3.7)でも同じで、直す前の製品では `0 != 20` で落ち、直した後は通った。
  - 限界:
    - GNU grep が `PATH` に無い Mac では、診断が `runtime-unavailable` で止まる(今までは BSD grep で動いた)。文書の必要条件どおりで、ほかの GNU 系ツール(Linux で標準の版のコマンド。GNU coreutils など)と同じ扱い。
    - 1 行目に `(GNU grep)` を含まない古い GNU grep も断る。2.5.4〜2.10 は括弧なしで版を出していたと推測する(未確認)。
    - `diff-snapshot.sh` など、ほかの道具の GNU grep の確かめは変えていない。

### 修正

- macOS で、読み取り専用の診断の Python の試験が、製品の不具合でなく環境の差で落ちていたのを直した。直した後は、Mac の既定の `TMPDIR` でも長い物理パス(symlink〈別のパスを指すリンク〉をたどった後の実体のパス)の `TMPDIR` でも、16 ファイルすべてが通る。([Issue #303](https://github.com/Yuki-Maeda-valour/workflow/issues/303))
  - 原因と直し方(どれも試験の側で吸収した。製品は変えていない。Linux で試す中身も変えていない):
    - A. `F_GETFL`(開いたファイルの状態の値)の比べ: macOS は、fd(開いたファイルを指す番号)に書いただけで、`F_GETFL` の値に 0x10000 を立てる。`test_diagnostic_runtime.py` の比べ 3 組は、書く前と後の値をそのまま比べていたので落ちた(4 件)。
      - macOS だけ 0x10000 を除いて比べる(`WRITTEN_FLAG`・`file_flags`)。Linux では 0 を除くので、比べる中身は変わらない。
    - B. 1024 bytes の ref(Git の枝や印の名前): macOS のパスの長さの上限は 1024 bytes で、1024 bytes の loose ref(1 つの ref を 1 ファイルにした形)を絶対パスで作れない(`ENAMETOOLONG`。1 件)。
      - `test_diagnostic_input_boundaries.py` は、loose ref を作るときに `ENAMETOOLONG` が出たときだけ、同じ名前を `.git/packed-refs`(ref をまとめて書く 1 ファイル)に書いて試す。ほかの `OSError` はそのまま落とす。
      - 切り替える前に、`refs/heads` の直下に途中のフォルダが 1 つも無いことを確かめる。試した後は packed-refs を元のバイトに戻す(元が無ければ消す)。
    - C. 非 UTF-8 の名前: APFS(macOS のファイルシステム)は、非 UTF-8 の名前のファイルを作れない(`EILSEQ`。1 件)。
      - `test_diagnostic_matrix.py` は、作れなかった名前の小さな試し(`subTest`)だけを、理由の文 `このファイルシステムは非 UTF-8 の名前を作れない(EILSEQ。macOS の APFS など)` を出して省く。ほかの `OSError` はそのまま落とす。
    - D. UNIX socket(同じ機械の中の通信の口)のパスの長さ: macOS の上限は 104 bytes で、長い `TMPDIR` では `bind` が失敗した(2 件。既定の `TMPDIR` では起きない)。
      - `test_diagnostic_view_edges.py`・`test_secret_profiles.py` は、置き場へ一時的に移って相対の名前で `bind` する(`bind_unix`。`diagnostic_test_support.py` と `test_secret_profiles.py` の 2 か所に置いた)。
    - E. `/var` の別名: 既定の `TMPDIR`(`/var/folders/…`)のままだと、`DiagnosticBudgetTests` の 4 試験(`subTest` を含め 8 件)が `NotADirectoryError` で落ちた。
      - 製品の読み取りの部品は、symlink の親を通らない(意図した動き)。試験の `test_diagnostic_runtime.py` の 2 つのクラスだけが、一時領域を物理パスに直していなかった。
      - `Path(…).resolve()` で物理パスに直した(`diagnostic_test_support.py` と同じ)。
  - 回し方の注意: 診断の試験は discover の形(`python3 -m unittest discover -s scripts -t scripts -p <ファイル>`)で回す。
    - dotted の形(`python3 -m unittest scripts.<名前>`)では、16 ファイル中 12 ファイルが `diagnostic_test_support` を読み込めない(どの OS でも同じ)。
    - `diagnostic_test_support.py` の先頭の説明と、`runtime-requirements.md` の「## macOS の実測と再確認手順」に、この注意と Mac で回す手順を書いた。
  - 実測:
    - Mac(上と同じ環境)で、16 ファイルを discover の形で 1 本ずつ回した。
      - 直す前: 既定の `TMPDIR` で 14 件(`test_diagnostic_runtime` の `FAILED (failures=4, errors=8)`・`input_boundaries` の 1 件・`matrix` の 1 件)が落ちた。物理パスの `TMPDIR` では 6 件、長い物理パスの `TMPDIR`(132 文字)では 8 件(`view_edges` と `secret_profiles` の `AF_UNIX path too long` を含む)が落ちた。
      - 直した後: 既定の `TMPDIR` でも長い物理パスの `TMPDIR` でも、16 ファイルすべての最後の行が `OK`。省かれたのは、`matrix` の非 UTF-8 の名前の小さな試し 1 件と、前から省かれていた `secret_profiles` の device node の 1 件(作る権限が無い)だけ。
      - 直した後の試験と直す前の製品(既定の `TMPDIR`): 落ちたのは段 `non-gnu-grep` の 1 件だけ。
    - Ubuntu 22.04 の容器(上と同じ): `python3 -m unittest discover -s scripts -p 'test_*.py'` は、直す前も直した後も `Ran 1135 tests`・`OK (skipped=40)` で、省かれる数は変わらない(Linux では非 UTF-8 の名前の小さな試しも省かれない)。
  - 限界:
    - 0x10000 は、XNU(macOS のカーネル)の内部の印(書き込みがあった印)と推測する(未確認)。
      - 除いても、製品がファイルの状態の値を変えたことは見逃さないと考える。設計レビューの Mac の実測では、`F_SETFL` で 0x10000 は立てられず、一度立つと消せなかった。`os.O_*` のどれも 0x10000 を含まない。
    - Mac の B は packed-refs だけで試す。診断が loose と packed のどちらでも、同じ判定で名前の長さを見ることを前提にする。
    - Mac では、非 UTF-8 の名前の小さな試しは省かれる(数えない)。
    - これは試験の確かめで、診断の macOS 実機の確認(`runtime-requirements.md` の「新しい診断の macOS 実機は未確認」)には数えない。Python の回帰の正式な必要環境は Linux のまま。

## v4.29.2

### 修正

- macOS で、`implement-guard-selftest.sh`(実装を外部の AI に任せる前後の保護の自己試験)のケース `J8` が、前提のファイルを作れないまま比べて PASS にしていた 3 行を出さなくなった。非 UTF-8 の名前を断るファイルシステム(macOS の APFS)では、`J8` を `NOTE:` の行で省く(数えない)。製品(`implement-guard.sh`・`restore-taskmd.py`)は変えていない。([Issue #301](https://github.com/Yuki-Maeda-valour/workflow/issues/301))
  - ケース `J8`: 非 UTF-8 の名前(UTF-8 として読めないバイト列の名前)の実ファイルを、改行を含む親フォルダの中に作り、選択の symlink(別のパスを指すリンク)から指して、タスク MD の復元を試す。
  - 原因:
    - APFS は、非 UTF-8 の名前のファイルとフォルダを作れない(EILSEQ。名前のバイト列が不正という OS のエラーで、番号は 92)。`J8` の前提の `mkdir -p` が失敗し、実名のファイルが無いまま比べていた。
    - `非UTF-8: 元bytesへ復元` は、`sha_of`(読めないファイルでは空を返す)の結果が前後とも空で、`ckeq` が一致と判定していた。
    - `非UTF-8: 選択リンク文字列不変` と `非UTF-8: Git呼出0` は、`take` が失敗して何も変わらないので、同じ値のまま PASS になっていた。
    - Linux では起きない(非 UTF-8 の名前のファイルを作れる)。
  - 直し方:
    - `J8` は、前提を作った直後に、実名のファイルと選択の symlink が在ることを確かめる。前提を作る 4 行の stderr(標準エラー)は `$WORK/j8-setup.err` に取る。
    - 無いときは、`$WORK`(自己試験の作業用のフォルダ)の下に非 UTF-8 の名前のフォルダを作ってみる(`j8_names_rejected`)。EILSEQ で断られたときだけ、`NOTE: J8 を省く: …` の行を出してケースを省く。`J8` の結果の行は 1 行も出さない。
    - ほかの理由で前提が無いときは、`FAIL  J8 非UTF-8: 前提(非UTF-8の実名・改行を含む親・選択symlink)を作れる(…)` を出してケースを終える。括弧の中は stderr の先頭 300 bytes で、表示できない文字(改行・タブ・生のバイトを含む)を `?` に替える(結果の行を UTF-8 として正しく保つ)。
    - `ckeq` は、比べる 2 つの値がどちらも空なら FAIL にする(`比べる値が両方とも空。空を期待する比べは ckeqe を使う`)。空が正しい値の比べには、新しい関数 `ckeqe` を使う(今は `B4` の `git status` の 2 行だけ)。
    - Linux の結果は変わらない(全行 PASS・行の数も同じ)。`J8` の行の名前も変えていない。
  - 試験の実測(2026-11-02):
    - Mac(macOS 26.6.2 / arm64・APFS・bash 5.3.20・Git 2.54.0〈Apple Git-157〉。GNU coreutils 9.12・findutils 4.11.0・grep 3.12 を `PATH` の先頭に置き、`TMPDIR` を物理パスにした): `--only J8` は終了値 0・NOTE の行が 1 行・`結果: PASS 0 件 / FAIL 0 件`。
    - Mac の全体は PASS 1679 件 / FAIL 32 件(2967 秒)。FAIL は `B10` 2・`B12` 4・`G7` 1・`J1` 6・`J2` 8・`J3` 4・`J6` 5・`M6` 2 で、設計時の実測と同じ。直す前の 40 行から、`J8` の 8 行が消えた。残る 32 行は、macOS の復元が起動時の試しで止まる既知の FAIL([#285](https://github.com/Yuki-Maeda-valour/workflow/issues/285)・[#271](https://github.com/Yuki-Maeda-valour/workflow/issues/271))。
    - Mac で前提の確かめを外した写し(`if false; then`)は、`FAIL  J8 非UTF-8: 元bytesへ復元(比べる値が両方とも空。空を期待する比べは ckeqe を使う)` を出し、終了値 1。
    - Ubuntu 22.04 の容器(root 以外・bash 5.1.16・Git 2.51.0): `--only J8,B4` は終了値 0・PASS 39 件 / FAIL 0 件(`J8` は 11 行すべて PASS・NOTE なし)。全体は終了値 0・PASS 1729 件 / FAIL 0 件(648 秒)で、直す前と同じ件数。
    - 同じ容器で、選択の symlink を作らない写しと、`mkdir -p` を `false` に替えた写しは、どちらも前提の FAIL の行を 1 行だけ出し、終了値 1・NOTE なし。後者の stdout は `iconv -f UTF-8 -t UTF-8` を通る。
    - 空どうしの比べの洗い出し(設計時の 2026-11-01): `ckeq` に「両方とも空なら記録する」行を足した写しで全体を回すと、Mac は `B4` の 2 行と `J8` の 1 行、Linux は `B4` の 2 行だけだった。
  - 限界:
    - macOS では、`J8`(非 UTF-8 の名前の復元)を確かめない。Linux の結果で確かめる。
    - `ckne` の実際の値が空のとき・`ckf` のコマンドが前提の欠落で失敗したときに PASS になる点と、`B4` の `status_of` が失敗して空になったときに `ckeqe` が一致とみなす点は、変えていない。
    - `diff-snapshot-selftest.sh` の `ckeq` も、空どうしを一致とみなす(空を期待する比べが 3 か所)。この版では変えていない。

## v4.29.1

### 修正

- macOS で `review-agent.sh`・`implement-agent.sh` が、ログのパスを差し替えていないのに毎回出していた `NOTE: ログのパスが走行中に差し替えられた` を出さなくなった。本当に差し替えられたときは、今までどおり出す。([Issue #295](https://github.com/Yuki-Maeda-valour/workflow/issues/295))
  - 差し替えの検出: 開いたログ(fd 7。fd は開いたファイルを指す番号)と、ログのパスが今も同じファイルを指しているかを、ログに結果を書く前ごとに確かめる処理(`note_log_swap`)。
  - 原因: 比べ方が `[ /dev/fd/7 -ef "$LOG_FILE" ]` だけだった。macOS では、`/dev/fd/7` を調べたデバイス番号(ファイルシステムの番号)が開いたファイルと違うので、`-ef` がいつも偽になる([#285](https://github.com/Yuki-Maeda-valour/workflow/issues/285)・[#271](https://github.com/Yuki-Maeda-valour/workflow/issues/271) と同じ原因)。NOTE が毎回出るので、本当の差し替えと見分けられなかった。
  - 直し方:
    - ログを開いた直後(外部ランナー〈レビューや実装に使う外部の AI のコマンド〉を起動する前)に、`-ef` が使える環境かを 1 回だけ確かめる。使える環境(Linux)では、以後も `-ef` だけで決め、`python3` を起動しない。
    - 使えない環境(macOS)では、`-ef` が偽のときだけ、起動時に決めた `python3` で比べ直す。fd 7 の `fstat` とパスの `stat` のデバイス番号と i ノード番号(ファイルの番号)が同じなら、NOTE を出さない。
    - 比べ直しの `python3` は、起動時の `PATH` で決めた絶対パスのときだけ使う。`-I -S` で起動し、`PYTHON*` の環境変数・利用者ごとの追加ライブラリ・cwd・site-packages(Python ごとの追加ライブラリの置き場)の影響を受けない。
    - `python3` が無い・比べ直せない(パスが無い・読めないなど)ときは、今までどおり NOTE を出す(差し替えを見落とさない側)。
    - ログのパスが symlink なら、比べる前に差し替えとみなす(ログは通常ファイルとして作るため)。今までは、ログのパスを `/dev/fd/7` を指す symlink に差し替えると `-ef` が真になり、Linux でも macOS でも NOTE が出なかった(直す前からあった抜け)。
    - NOTE の文・出す回数(1 回だけ)・終了値・結果・ログの開き方・正規化の `python3` の探し方は変えていない。
  - 試験: 自己試験 2 本(`review-agent-selftest.sh`・`implement-agent-selftest.sh`)に、`差し替えの照合:` の 14 行を同じ名前で足した。
    - 差し替えないときに NOTE が出ないこと・ログのパスを `/dev/fd/7` を指す symlink に差し替えると NOTE が出ることを見る。
    - macOS の形は、`[ /dev/fd/7 -ef "$LOG_FILE" ]` を `false` に替えた写しで模す(Linux でも比べ直しの道を通る)。写しで、差し替えないとき(本実行の間の中止を含む)は NOTE が出ず、symlink・ハードリンクの差し替えでは NOTE が出ることを見る。
    - 写しで、`os._exit(0)` だけの `encodings` を `PYTHONPATH` に置いても、ハードリンクの差し替えで NOTE が出ることを見る(`-I` の効き目)。写しで `python3` が無いときは、差し替えなくても NOTE が 1 行だけ出ることを見る。
    - `implement-agent-selftest.sh` の隔離した `PATH` に `python3` を足し、外した `safebin-nopython` を作った。差し替えのスタブ(試験で外部ランナーの代わりに起動するスクリプト)に、差し替えない形(`none`)と、`/dev/fd/7` を指す symlink に差し替える形(`fdlink`)を足した。
  - 実測:
    - Mac(macOS 26.6.2 / arm64・bash 5.3.20・Homebrew の Python 3.14.4。GNU coreutils 9.12 などを `PATH` の先頭に置いた): Issue の手順で、直す前は 2 本とも終了値 0 で NOTE が 1 行、直した後は 2 本とも終了値 0 で NOTE が 0 行。自己試験は、review が PASS 293 件 / FAIL 0 件、implement が PASS 298 件 / FAIL 0 件(直す前の基準は 279 件・284 件)。
    - Ubuntu 22.04 の容器(root 以外・bash 5.1.16・Python 3.10.12)で、直す前の 2 本を対象にすると、FAIL は 2 本とも `差し替えの照合:` の 3 行だけ(`/dev/fd/7` を指す symlink で NOTE が出る・写しで差し替えないと NOTE が無い・写しの中止で NOTE が無い)。直した後は、review が PASS 293 件 / FAIL 0 件、implement が PASS 298 件 / FAIL 0 件。
    - 同じ容器で、比べ直しの `-I` を外した写し(`-S` だけ)を対象にすると、FAIL は 2 本とも `PYTHONPATH の encodings` の 1 行だけ。
  - 限界:
    - `python3` が無い macOS では、今までどおり差し替えていなくても毎回の実行で NOTE が 1 回出る。Xcode のコマンドラインツールが無く、`/usr/bin/python3` が導入を促すだけの場合も、NOTE が出ると推測する(未確認)。導入を促す画面が開くかも未確認。
    - macOS では、結果の行を書く直前に `python3` を 1 回起動する(1 回の実行でほぼ 1 回。NOTE を出した後は起動しない)。
    - 最後の確かめ(結果の行を書く直前)の後の差し替えは見つけない(今までと同じ)。
    - `PATH` の先頭が外部の書き込み範囲の中にある環境では、外部の実装役がその `python3` を差し替えて、macOS の NOTE を消しうる(推測)。同じ `PATH` なら `cat` なども差し替えられるので、もとからある弱さ。
    - `-S` の効き目(site-packages の `.pth` を読まない)を見る常設の試験は足していない。仮想環境を作る治具が要るため。

## v4.29.0

### 変更

- do-task・ship-task の開始前の確認が、今回の作業に影響しえない保護記録で止まらなくなった。止める理由が残る記録では、今までどおり止まる。([Issue #291](https://github.com/Yuki-Maeda-valour/workflow/issues/291))
  - 保護記録: 外部の実装役(外部の AI のコマンド)に実装を任せる前に、`implement-guard.sh take` が作る記録(`guard-XXXXXX`)。置き場はすべてのプロジェクトで共有している。
  - 開始前の確認: `pending-implementation.py scan` が保護記録らしい候補を列挙し、見つかれば止める仕組み。
  - 原因: 別のプロジェクトの記録でも止まり、止まるたびに人が「無関係」と答える必要があった。答えた直後でも、記録の更新時刻が変わると確認をやり直していた。
  - 直し方(段階 1。確認のやり直しを減らす):
    - 出力に実体の確認値 `identity_sha256` を足した。候補の実体の番号・名前・種類・持ち主と分類の理由だけで計算し、更新時刻・大きさ・権限の変化では変わらない。
    - 引数 `--acknowledged-identities` を足した。人が全候補を「今回と無関係」と答えたときだけ使う。1 件でも「以前の関連作業」なら、今までどおり `list_sha256` と `--acknowledged-list` を使う。2 つを同時に渡すと終了値 2。
    - `list_sha256` の入力の形は変えていない。候補から写す項目を 11 項目に名前で決めた。
    - 呼び出し側は、どちらの値かを `PENDING_LIST_SHA256`・`PENDING_IDENTITY_SHA256` で区別して引き継ぐ。
  - 直し方(段階 2。別のプロジェクトの記録の見分け):
    - `take` は、記録を作った直後に、記録の外へ所属の印 `owner-XXXXXX` を書く。印を書いた後にタスク MD の在るフォルダが変わったなどで印を消す必要が出て、消せないときは、take を終了値 20 で止める(古い所属を示す印を残したまま外部委託を行わない)。中身はパスと番号だけ(記録・作業ツリーの最上位・Git の共通の置き場・タスク MD の在るフォルダ・take のときの `$TMPDIR`)。stdout の 8 行目に `OWNER_MARK=yes|no` を足した。`cleanup` は記録を消した後に印も消す。
    - 開始前の確認は、印を読み、印の番号が今もそのとおりで、相手の範囲と今回の範囲が互いを含まないと確かめた記録だけを「別プロジェクトの記録」として止めない。結果 `other-projects-only`(終了値 0)を足した。今回の作業の Git の置き場は、Git を起動せずに決める。
    - 止める候補には理由のコード(`reason`: `no-mark`・`mark-invalid`・`guard-mismatch`・`owner-path-mismatch`・`git-unavailable`・`overlap`・`overlap-unknown`)を付ける。重なりのある候補では、人が「無関係」と答えても実体の確認値で続行しない。
    - 走査の途中の変化は、番号・種類・持ち主だけで見る。別のセッションが使っている記録や置き場の更新時刻の変化では、走査を止めない(終了値 11 にしない)。
    - 出力の `schema_version` を 2 にした(段階 1 と段階 2 の項目をこの版にまとめた)。旧版の出力の形(`schema_version` 1・候補の 12 項目・`list_sha256` だけ)を前提にする呼び出し側は、更新が要る。
  - 必要環境: `take` は、印を書くのに `PATH` の `link`(GNU coreutils・macOS の `/bin/link`)と `od` を使う。無ければ印を書かず、`NOTE: 所属の印を書けない:` を出して `OWNER_MARK=no` で続ける。`$TMPDIR` が相対パスのときも印を書かない(外部の実装役の起動場所によって指す先が変わるため)。開始前の確認は、`os.read`・`O_NONBLOCK`・`os.open` の `dir_fd` も要る(無ければ終了値 11)。
  - 今までどおり止まるもの:
    - 印の無い記録(古い版が作った記録・印を書けなかった記録)。人が一度「無関係」と答えれば、更新時刻の変化では崩れない。
    - 一時フォルダ(`/tmp` など)の下の作業では、印のある記録も全部止まる(`overlap`)。外部の実装役が一時フォルダに書けるため。
    - Git でない作業では、印のある記録も全部止まる(`git-unavailable`)。今回の範囲を Git から決められないため。
  - [#257](https://github.com/Yuki-Maeda-valour/workflow/issues/257) の決定(候補の所属を機械で決めない)を、記録の外の印で条件をすべて満たした記録に限って変えた。範囲と理由は `external-runners.md` §12-9-3。
  - 試験: `scripts/test_pending_implementation.py` に、印の種類・大きさ・形・番号・含む関係・サブモジュール・今回の Git の置き場・結果の表・確認値の規則の回帰を足した。`implement-guard-selftest.sh` に、印の作成・中身・書けないときの続行・失敗時と `cleanup` での削除のケース(`P1`〜`P4`)を足した。
  - 限界:
    - 印は同じ利用者の権限で書けるので、真正性は保証しない。
    - 部分木の bind mount・別の名前空間(コンテナなど)・履歴の中身を共有する別の複製(alternates)は検出しない。inode が再利用されると、作り直したものを同じ実体とみなしうる。
    - 外部の実装役の書き込み範囲が設定で広がる道(`sandbox_workspace_write.writable_roots` など)が残る。そのときは、この自動の分類は成り立たない。
    - 今回の範囲の最上位は `.git` の在るフォルダとする。Git の置き場の設定(`core.worktree` など)で作業ツリーを別の場所に向けた構成は見落とす(設定の本文を読まないため)。

## v4.28.9

### 修正

- `implement-guard-selftest.sh`(実装の前後の保護の自己試験)の変異 `e` が、写しの復元の補助が実行時に動かないときに FAIL になる。今までは、写しの補助が読み込めない・動かないときも、変異 `e` は PASS に見えた。([Issue #296](https://github.com/Yuki-Maeda-valour/workflow/issues/296))
  - 変異テスト: 試験の対象の写しを、わざと 1 か所壊して作り、対応するケースが落ちることを確かめる仕組み。変異 `e` は、タスク本文の復元の補助(`restore-taskmd.py`)の階層検査(復元先のパスの途中にリンクが無いかの確かめ)を外す変異。
  - 子スイート: 写しを対象にして、この自己試験を `--only <ケース>` で回し直したもの。
  - 対照のケース: 写しでも通るはずのケース。壊れ方が変異に固有か(写しが全体として壊れていないか)を見る。
  - 起動時の試し: 復元の補助が本番のコピーの前に、専用領域で短いファイルを fd の別名(開いたファイルを番号で指すパス)で写してみる処理。
  - 原因: 変異 `e` の子スイートの対照は `E1` だけで、`E1` は復元の処理を使わない。写しの補助が読み込めない・動かないと、`J4` の理由の行(`REASON=dest-symlink`)が落ちて「変異を見つけた」に見え、`E1` は通る。
  - 直し方:
    - 変異 `e` の子スイートに、正常な復元のケース `J1` を足した(`--only J4,E1,J1`)。`J1` が写しでも通ることを確かめる(写しの補助が実行時に動く証拠)。
    - `J4` の「リンク先の同名ファイルが無傷」の行が落ちることも確かめる(階層検査が外れて上書きが起きた証拠)。
    - 子スイートの前に、元の対象で `-v --only J1` を回す前提の確かめを足した。理由が `REASON=fd-copy-unavailable`(起動時の試しで止まる。macOS など)のときだけ、変異 `e` を `NOTE:` の行で省き、数えない。それ以外の理由で通らないときと、時間切れのときは FAIL にする。
    - 製品(`implement-guard.sh`・`restore-taskmd.py`)・変異 `e` の壊し方・期待するケース `J4`・対照 `E1`・ほかの 25 変異は変えない。
  - 試験: `case_L` を変異 `e` だけにした写しを `--only L` で回した。
    - Ubuntu 22.04 の容器(root 以外)で、変異 `e` の写しの補助の先頭に `import no_such_module_296` を足した写し(実行時に動かない): 直す前は終了値 0・FAIL 0 件(変異 `e` の 6 行がすべて PASS)。直した後は終了値 1 で、FAIL は `J1` の対照の行と、`J4` の「無傷」の行の 2 行だけ。
    - Ubuntu 22.04 の容器(root 以外)で、手を加えない写し: 直した後は終了値 0・FAIL 0 件。変異 `e` の PASS は 8 行(今までの 6 行と、`J4` の「無傷」の行・`J1` の対照の行)。
    - Ubuntu 22.04 の容器(root 以外)で、元の対象の補助の先頭に `import no_such_module_296` を足した写し: 直した後は終了値 1 で、FAIL は `FAIL  L 変異(e) 前提: 元の対象で J1(正常な復元)が通る(rc=1)` の 1 行だけ。元の対象の `J1` の理由は `REASON=runtime-unavailable` で、`NOTE:` の行は出ない。
    - Mac(macOS 26.6.2 / arm64・GNU coreutils 9.12。GNU 系ツールを `PATH` の先頭に置いた): 手を加えない写しで終了値 0・FAIL 0 件。`NOTE: 変異(e) を省く` の行が 1 行出る。変異 `e` の PASS は、写しを作る確かめの 3 行だけ。
    - 常設の試験は足していない。写しの補助を実行時に壊すには、自己試験の本文を書き換える必要があるため。
  - 限界:
    - Mac では変異 `e` を数えない。macOS では復元が起動時の試しで止まるため([#285](https://github.com/Yuki-Maeda-valour/workflow/issues/285)・[#271](https://github.com/Yuki-Maeda-valour/workflow/issues/271))。
    - 理由が `fd-copy-unavailable` になる製品の不具合(起動時の試しの誤りなど)は、`--only L` では省かれる。全体の実行では、`J1` そのものの FAIL で見える。
    - 写しの補助が `J1` と `J4` の上書きまでは動き、そのほかで止まる形は残る(推測では、実際には起きにくい)。
    - Mac の変異 `b` の同じ形(期待するケース `G7` の復元の行が変異と関係なく落ちるので、PASS に見える)は、[#300](https://github.com/Yuki-Maeda-valour/workflow/issues/300) で扱う。

## v4.28.8

### 修正

- `implement-guard.sh restore-taskmd`(外部の実装役が書き換えたタスク本文を、退避した本文へ戻すサブコマンド)が、GNU coreutils 9 系の Linux で必ず `REASON=runtime-unavailable`(終了値 33)で止まっていたのを直した。macOS では、使えない理由が分かる新しい理由コード `fd-copy-unavailable` で止まる。([Issue #285](https://github.com/Yuki-Maeda-valour/workflow/issues/285))
  - fd の別名: 開いたファイルを番号で指すパス(`/proc/self/fd/<番号>`・`/dev/fd/<番号>`)。復元の補助 `restore-taskmd.py` は、コピーの元と先をこの別名で GNU `cp -aL` に渡す。
  - 起動時の試し: 補助が本番のコピーの前に、専用領域で短いファイルを fd の別名で写してみる処理。
  - 原因(Linux): 補助は `cp` を、書き込みの上限(`RLIMIT_FSIZE` = ファイルの大きさ)を付けて起動する。GNU cp 9.0 からは、複製の共有(reflink)を禁じていないと、カーネルのコピー(`copy_file_range`)を 0 が返るまで呼ぶ。最後の呼び出しは位置 = 上限で行われ、カーネルが `SIGXFSZ`(書き込みの上限を越えたときの信号)を送るので、`cp` が止まる。
  - 原因(macOS): `/dev/fd/<番号>` を `stat` で調べた device 番号が、開いたファイル(`fstat`)と違う(i ノード番号は同じ)。補助は起動時の試しの別名の確認でこれを見つけ、`cp` を起動する前に止まる。GNU cp 9.12 を直接起動しても「コピー中に差し替えられた」と断る。
  - 直し方:
    - `cp` に `--reflink=never`(複製の共有をしない指定)を渡す。書き込みの上限は変えない。必要な GNU coreutils は 8.30 以上になった(`--reflink=never` を受け付ける版。NEWS による)。
    - 起動時の試しで、どの fd の別名でも短いコピーが成り立たないときの理由を `fd-copy-unavailable` にした。`cp` を起動できない・試しの準備の失敗・確かめの後の改名の失敗は今までどおり `runtime-unavailable` で止める。試しの片付けで、消すものが自分の作ったものと同じか確かめられないときは `cleanup-failed` で止める。片付けの削除そのものの失敗は `runtime-unavailable` で止める。
    - 確かめの後の改名と片付けを、別名ごとの試しの外へ出した。今までは、1 つ目の別名で片付けが失敗すると、次の別名で内部の誤り(`KeyError`)になり、`verify-failed` で終わっていた。
    - 応答の行の形・ほかの理由コードの意味・通常のパスでのコピーへ戻さない決まりは変えない。
  - 試験: `scripts/test_restore_taskmd.py` に 8 件を足し、fd の別名が無いときの期待を `fd-copy-unavailable` にした。
    - 足した試験: macOS の形(別名の device 番号だけが食い違う)・GNU cp 9 系の形(`--reflink=never` が無ければ自分へ `SIGXFSZ` を送る、`cp` の代わりの実行物)・8.30 より前の GNU cp の形(`--reflink=never` を断って終了値 1 で終わる。試しのコピーの呼び出しが別名 2 つ分の 2 回であることも数える)・試しのコピーの内容の食い違い(大きさと mode は合う)・`cp` を起動できない・試しの準備の失敗・確かめの後の改名の失敗・試しの片付けで消すものが自分の作ったものと同じか確かめられない。
    - 直す前の補助と組んだ写しで回した(Ubuntu 22.04 の容器・root 以外)。54 件のうち、6 件だけが落ちた。
      - macOS の形・内容の食い違い・期待を替えた試験: `runtime-unavailable` で止まり、理由が違う。
      - GNU cp 9 系の形: 試しが成り立たず、終了値 33 で止まり、復元できない。
      - 8.30 より前の GNU cp の形: 直す前の補助は `--reflink=never` を渡さないので、本物の `cp` で復元できてしまう(終了値 0)。
      - 片付けで同じか確かめられない: 次の別名で内部の誤りになり、`verify-failed` で終わる。
      - ほかの 3 件(起動できない・準備・改名)は直す前も通り、理由の分け方が戻ったときに落ちる。
    - わざと壊した写しで回した(同じ容器)。
      - 試しのコピーの失敗(`copy-failed`)でも次の別名へ進まない写し: 8.30 より前の GNU cp の形の 1 件だけが落ちた(`copy-failed` で止まる)。
      - 内容と mode の食い違いで次の別名へ進まず `verify-failed` で止める写し: 内容の食い違いの 1 件だけが落ちた。
  - 実測:
    - Debian trixie の容器(GNU coreutils 9.7・root 以外): `implement-guard-selftest.sh --only J1,J2,J3,J4,J5,J6,J7,J8,J9,J10,B10,B12,G7,M6` は、直す前 PASS 160・FAIL 38 件、直した後 PASS 198・FAIL 0 件。直した後の `scripts.test_restore_taskmd` は 54 件 OK。
    - Ubuntu 22.04 の容器(GNU coreutils 8.32・root 以外): 直した後の `scripts.test_restore_taskmd` は 54 件 OK。
    - Mac(macOS 26.6.2 / arm64・GNU coreutils 9.12): 実 CLI(`take` → タスク本文を書き換え → 監督の関数 `restore_taskmd_supervised` で `restore-taskmd`)は、終了値 33・`RESTORED=no`・`TOUCHED=none`・`TEMP=removed`・`REASON=fd-copy-unavailable`。タスク本文は書き換えた内容のまま(sha256 で確認)。直す前の補助では、同じ手順で `REASON=runtime-unavailable`。
  - 限界: macOS では正常な復元はできない(fd の別名が使えず、通常のパスでのコピーへは戻さない)。Mac の自己試験の復元系の FAIL 40 行は残る。macOS の扱いは [Issue #271](https://github.com/Yuki-Maeda-valour/workflow/issues/271) で確かめる。8.30 より前の GNU cp で `fd-copy-unavailable` で止まる動きは、`cp` の代わりの実行物の試験で確かめた。8.30 より前の実機では未確認。

## v4.28.7

### 修正

- `implement-guard.sh`(実装の前後の保護)が、Git の設定の出力を上限つきで受け取る処理を速くした。Mac で、自己試験の `M17` が外側の時間切れ(90 秒)で落ちなくなる。上限(主出力は 200 MiB を越えない)・終了値・診断の文は変えない。([Issue #286](https://github.com/Yuki-Maeda-valour/workflow/issues/286))
  - 原因: 上限つきで受け取る関数 `bounded_config_stdout` は、FIFO(名前つきのパイプ)から最大 64 KiB ずつ読み、そのたびに子のプロセスを 3 つ起動していた(`dd` 1 つと、大きさを測る `stat` 2 つ)。Mac では FIFO の 1 回の読み取りが平均約 4 KiB と短い。そのため、200 MiB を読む繰り返しが約 5 万回になり、1 回の `take`(実装の前に作業ツリーを控えるサブコマンド)に約 200 秒かかっていた。
  - 直し方: 1 回の `dd` で何度も読む。残りが 64 KiB 以上なら `dd bs=65536 count=<残り ÷ 65536>`、64 KiB 未満なら今までどおり `dd bs=<残り> count=1` にした。GNU 固有の `dd` の指定(`iflag=fullblock`・`status=none`)は使わない。
  - 上限を越えない理由: `dd` は短い読み取りも 1 ブロックと数える。そのため、1 回の `dd` が写す量は `bs × count` を越えない。`bs × count` は残り以下になる。上限に達した後に 1 byte を読んで超過を知る仕組みは変えない。
  - 試験: 自己試験に `N13` を足した。`bounded_config_stdout` を取り出して直接呼び、46 通りの組み合わせで、保存先の大きさと終了値を確かめる。今までの `M17` は終了値と診断の文しか見ないので、上限を越えて読む誤りを見つけられなかった。
    - 組み合わせ: 上限 6 通り(0・1・65535・65536・65537・196613)・書き手の量 4 通り(上限−1・上限・上限+1・上限+70000)・書き手 2 種(`head` と、短い読み取りを起こす大きさの違う小さな書き込み)。
    - `PATH` で選ばれる `dd` で回す。`/bin/dd` がそれと別の実体なら(Mac の BSD 版)、`/bin/dd` でも回す。
    - 直す前の製品でも `N13` は通る(今までのコードも上限を越えなかった)。
    - わざと壊した写しで、Ubuntu 22.04 の容器の `N13` が落ちることを確かめた。食い違いの数は、64 KiB 以上の側の `count` を切り上げた写しが 6〜8(6 回)、EOF(書き手が閉じて読むものが無い状態)まで読む写しが 20、64 KiB 未満の分岐を外した写しが 33。
    - 限界: 64 KiB 以上の側の `count` の切り上げは、1 回の読み取りが 64 KiB に届く環境(Linux の容器)でだけ見つかる。Mac では見つからなかった。Mac の FIFO の読み取りは約 4 KiB で、64 KiB のブロックが満ちないため。
    - BSD 版の `dd`: Mac で `/bin/dd` だけを置いたフォルダを `PATH` の先頭にし、`--only M17,M23,M24,N13` を回した。終了値 0・FAIL 0 件(PASS 37 件・58 秒)。
  - 実測(`--only M17`。自己試験が出す所要時間):
    - Mac(macOS 26.6.2 / arm64・GNU coreutils 9.12): 直す前は、外側の時間切れで 4 行 FAIL(181 秒)。直した後は、3 回とも 4 件 PASS(3〜4 秒)。
    - Linux(Ubuntu 22.04 の容器・root 以外・GNU coreutils 8.32): どれも 4 件 PASS。直す前は 3 回とも 13 秒、直した後は 0〜1 秒(中央値 1 秒)。

## v4.28.6

### 修正

- `implement-guard-selftest.sh`(実装の前後の保護の自己試験)の変異 `e` が、写しを作る `cp`・`sed` の失敗で FAIL になる。今までは、`sed` が失敗して写しが空になっても、変異 `e` は PASS に見えた。([Issue #287](https://github.com/Yuki-Maeda-valour/workflow/issues/287))
  - 変異テスト: 試験の対象の写しを、わざと 1 か所壊して作り、対応するケースが落ちることを確かめる仕組み。変異 `e` は、タスク本文の復元の補助(`restore-taskmd.py`)の階層検査(復元先のパスの途中にリンクが無いかの確かめ)を外す変異。
  - 原因: 変異 `e` は目印(`# MUT:<記号>`)を持たず、ほかの 25 変異と別の分岐で写しを作る。その分岐は `cp` と `sed` の終了値を見ていなかった。空の写しも、写しが元と違うかの検査と構文の検査を通る。子の試験(写しを対象にして回し直す自己試験)では `J4` が落ち、対照の `E1`(壊れ方が変異に固有かを見るための、写しでも通るはずのケース)は復元の処理を使わないので通る。
  - 直し方: `cp` が失敗したら `変異(e) cp が失敗しない`、`sed` が失敗したら `変異(e) sed が失敗しない` を FAIL にし、その変異の残りを打ち切る。目印のある変異と同じ打ち切り方にした。製品(`implement-guard.sh`・`restore-taskmd.py`)と変異 `e` の壊し方は変えない。
  - 試験: Ubuntu 22.04 の容器(root 以外)で、`case_L` を変異 `e` だけにした写しを `--only L` で回した。
    - `sed` の入力を無いファイルにした写し: 直す前は終了値 0・FAIL 0 件(変異 `e` の 6 行がすべて PASS)。直した後は終了値 1 で、FAIL は `FAIL  L 変異(e) sed が失敗しない` の 1 行だけ。
    - `cp` の元を無いファイルにした写し: 直す前は別の 3 行で FAIL し、`cp` の失敗は報告されなかった。直した後は終了値 1 で、FAIL は `FAIL  L 変異(e) cp が失敗しない` の 1 行だけ。
    - 手を加えない自己試験の全体: 同じ容器で終了値 0・FAIL 0 件(PASS 1591 件。変異 `e` の PASS は直す前と同じ 6 行)。
    - 常設の試験は足していない。`cp`・`sed` の失敗を起こすには、自己試験の本文を書き換える必要があるため。
  - 限界: 写しの `restore-taskmd.py` が、`sed` と構文の検査に通るのに実行時に動かないとき、変異 `e` は今も PASS に見えうる。対照の `E1` が復元の処理を使わないため。別の Issue [#296](https://github.com/Yuki-Maeda-valour/workflow/issues/296) で扱う。

## v4.28.5

### 修正

- `run-checks` が、検証用コピーの削除の `Directory not empty` で落ちなくなる。今までは、品質コマンドがすべて成功していても終了値 2 で止まり、受領書(結果の JSON)を書かず、検証用コピーが残ることがあった。([Issue #292](https://github.com/Yuki-Maeda-valour/workflow/issues/292))
  - 原因: 検証用コピーを作る `git commit` が、Git の裏の保守処理(`git maintenance run --auto`)を起動していた。保守処理は親から離れて動き、1 つずつのファイルで置かれたオブジェクトを 1 つのパック(まとめたファイル)へ詰め直す。その書き込みが、検証用コピーの削除と重なった。Mac の Git 2.54 で確かめた。
  - 直し方: その `git commit` に `-c maintenance.auto=false -c gc.auto=0` を渡し、保守処理を起動させない。設定はその 1 回の `git commit` にだけ効く。品質コマンドに渡す環境変数と、検証用コピーの `.git/config` は変えない。
  - Linux の Git 2.51・2.34 でも、レビューした中身のオブジェクトが多いとき(全体でおよそ 7,000 個以上)に同じことが起きうる。同じ設定で防ぐ。
  - 限界: 品質コマンドが自分で検証用コピーの中で `git commit` などを打つと、同じ保守処理が起きる。macOS など Linux 以外の POSIX では、プロセス群の外の子孫と同じく保証外。Git 2.29 より前の Git は未確認(`gc.auto=0` も渡す)。
  - 試験: 詰め直しが必ず起きる中身で `run-checks` を回し、保守処理が検証用コピーへ書かないことを確かめる試験 `test_run_checks_clean_copy_commit_starts_no_background_maintenance` を足した。Mac と Linux の両方で動く。直す前の製品では、Mac(Git 2.54.0)と Linux の容器(Git 2.51.0)で各 3 回中 3 回落ちた。試験の準備の Git にも同じ設定を渡す。検証用コピーを作る Git の引数の固定の一覧に、2 つの設定を足した。2 本で 94 件(Mac は成功 82・飛ばし 12、Linux は成功 81・飛ばし 13)。

## v4.28.4

### 修正

- macOS で、プロセス群の全員が `TERM`(停止の信号)で終わる品質コマンドの時間切れが、時間切れの結果になる。`run-checks` は終了値 1 と `error: timeout` の受領書を出し、検証用コピーを消す。検証の親が `TERM`・`INT`・`HUP` を受けたときも、停止の信号を受けた結果(`終了通知 N を受けた`。終了値 2・コピー保持)になる。今までは、どちらも回収の失敗(`Operation not permitted`)で止まっていた。([Issue #289](https://github.com/Yuki-Maeda-valour/workflow/issues/289))
  - 直し方: 検証の親が、群の停止を確かめるまで、anchor(品質コマンドを起動し、群の停止まで残る補助プロセス)の通知(anchor が品質コマンドの終了値を書いて知らせるパイプ)の読み口(読む側)を閉じないようにした。anchor は `SIGKILL` まで残るので、macOS が群への `SIGKILL` を `EPERM`(権限が無いことを示す OS の応答)で返さなくなる。
  - `SIGKILL` の `EPERM` を群の不在と読み替えない保証は変えない。
  - 限界: anchor の起動中(`TERM`・`INT`・`HUP` を受け流す処理を置く前)の停止の信号と、anchor が失われた後に群の全員が `TERM` で終わる場合は、今までどおり診断の文が `Operation not permitted` になる(終了値 2・コピー保持)。
  - 限界: 検証の親が `TERM` から `SIGKILL` までの待ち(既定 0.2 秒)の間に強制終了されると、anchor が残る。通常終了の経路にも、前から同じ間がある。見つけ方と止め方は `runtime-requirements.md` の「品質コマンドの監督」に書いた。
  - 試験: #289 の固定の試験 2 件を正しい期待に替えた(名前も `test_issue289_term_obeying_timeout_is_timed_out`・`test_issue289_term_obeying_parent_signal_is_interrupted` に替えた)。Linux で後始末の順を確かめる試験 `test_posix_term_obeying_command_keeps_anchor_until_kill` を足した。`test_timeout_reaps_grandchild_before_checkout_removal_and_stops_plan` を両 OS で動かす。2 本で 93 件(Mac は成功 81・飛ばし 12、Linux は成功 80・飛ばし 13)。

## v4.28.3

### 追加

- 品質コマンドの監督(`check-process.py`)と検証用コピーの削除・保持を、Mac の実プロセスで確かめる試験を回帰に足した。`scripts/test_check_process.py` と `scripts/test_review_guard.py` の 2 本で 92 件(Mac は成功 80・飛ばし 12、Linux は成功 79・飛ばし 13)。
  - 実 CLI の `start → take → seal → run-checks` で、終了値 0 / 7 と出力の hash(内容から求めた固定長の値)を確かめる。親の終了・時間切れ・`TERM`・`INT`・`HUP` では、元のプロセス群の停止、後続のコマンドの起動の有無、コピーの削除と保持、無関係なプロセスの生存を確かめる。群の外へ移る子が保証外のままであることも、macOS で確かめる。
  - Linux だけの仕組み(`subreaper`〈親が終了した子孫を引き取るプロセス〉・`pidfd`〈特定のプロセスを指す参照〉・`/proc`)を使う試験は `CheckProcessLinuxTest` に分けた。飛ばしの理由の頭を `Linux 専用: ` と `macOS 専用: ` で分け、OS ごとの数を数えられるようにした。
  - 試験は一時領域の名前を物理パスに解決してから使う。Mac の標準の一時領域(親の `/var` がリンク)でも、`TMPDIR` を指定せずに通る。製品のリンクの親の拒否は変えず、拒否が残ることも試験で確かめる。
  - 新しく足した試験と、Mac で動かす試験が起動する品質コマンドの子と孫は、3 秒以内に自分で終わる。試験が失敗しても、後始末は試験が起動したものだけを止めて回収する。
- `runtime-requirements.md` に、Mac で回帰として回す手順・必要環境(Python 3・Git・`bash` 4.0 以上)・期待の件数・数え方を書いた。

### 既知の制約

- macOS で、群の全員が `TERM` で終わる品質コマンドが時間切れになると、`run-checks` は時間切れの結果ではなく回収の失敗(`Operation not permitted`)で止まる。検証の親が `TERM`・`INT`・`HUP` を受けたときも同じ。検証用コピーは保持する。別の Issue [#289](https://github.com/Yuki-Maeda-valour/workflow/issues/289) で直す。
  - 今の挙動は、試験 2 件(`test_issue289_term_obeying_timeout_is_recovery_error`・`test_issue289_term_obeying_parent_signal_is_recovery_error`)でそのとおりに確かめている。#289 を直したら、正しい期待に替える。([Issue #239](https://github.com/Yuki-Maeda-valour/workflow/issues/239))

## v4.28.2

### 修正

- `implement-guard.sh take` は、Apple Git で system 設定が有効なとき、`<導入先>/share/git-core/gitconfig` を保持候補(起動前に控えて、後で変化を照らす設定ファイルの一覧)に入れる。Mac で system 設定を外さずに `take → compare → cleanup` が通る。候補にするのは `git version` が Apple Git の形のときだけで、導入先は `git --man-path` から求める。`GIT_CONFIG_NOSYSTEM` が真なら入れず、利用者の設定は変えない。追加の設定の変更・新設・リンクへの差し替えは、Git を呼ぶ前に検出する。
- 保持候補に無い読込先を Git が読むとき、終了値 20 の診断に原因(パスか出典の種類)と選べる実行条件を出す。Apple Git の導入先を確定できないときと、`git var GIT_CONFIG_SYSTEM` が失敗したときも同じ。設定の値は出さない。縮退(終了値 30)の理由は増やさない。
- `implement-guard-selftest.sh` に、`git` を模すラッパとケース `M26`(Apple Git でない環境の模擬と、Apple Git の Mac の実機の分岐)・`M27`(診断)・変異 `x`・`y`・`z` を足した。`M26` には、版の表示が Apple Git の形でなければ `--man-path` を呼ばないことの確認も含む。変異の写しを作る `sed` を BSD 版でも動く形にし、`sed` の失敗を FAIL にした(Mac で変異 `w` の対照が落ちていた)。([Issue #241](https://github.com/Yuki-Maeda-valour/workflow/issues/241))

## v4.28.1

### 修正

- `setup.sh` は、パスが必要な4モードの値なし・空値・次がオプションの場合に、理由と使い方を表示して終了値2で止まる。ハイフンで始まる実在パスは `./` または絶対パスで指定する。
- 導入モードと `--list` の併用や同じ指定の反復を、導入先を変える前に拒否する。通常の6導入モードと `--force`、一覧、ヘルプの動作は維持する。([Issue #250](https://github.com/Yuki-Maeda-valour/workflow/issues/250))

## v4.28.0

### 追加

- `diagnostic-git.py` に、設定を戻さず選択ファイルの生データ・履歴・参照・stashを読む入口を追加した。元の設定と作業木をGitへ渡さず、私有管理領域と選択ファイルの読取りを使う。
- 外部起動前に基準・開始時・保持済み出典の機密指定を計画へ保存し、親がパスとhashを保持する。診断前の追加指定も累積する。診断失敗で以前の計画へ戻さず、準備の応答不明では停止する。
- 全処理・出力・子の回収を有限にし、共有出力のflagsを変えない。診断成功は復元や実装再開の承認ではない。既存の通常5操作と復元手順は維持する。旧記録不足とmacOS実機未確認、同じ利用者権限と同時更新の限界を明記した。([Issue #260](https://github.com/Yuki-Maeda-valour/workflow/issues/260)、親 #77 item8)

## v4.27.0

### 追加・修正

- `restore-taskmd` は、元ファイルを先に消さず、同じ親の専用領域に復元内容を準備する。内容・種類・権限の検査後に一度に置き換える。コピー失敗時は元内容と権限を保つ。既存対象の `TOUCHED` は `replaced`、不存在からの作成は `copied` とし、一時物の状態を `TEMP` で示す。
- 復元には Python 3、必要な fd 操作、GNU `cp` と検査済みの fd 別名を要求する。不足時は対象を変更せず停止する。読取り・コピー・子の回収に予算を設ける。公開入口は GNU `timeout` の330秒 TERM・追加5秒 KILL で監督し、不在なら起動しない。最終応答の確定前後の中断を区別し、応答消失・後始末失敗を成功扱いにしない。
- 同じ利用者権限での同時書換え、最終確認後の競合、停電後の永続化は保証しない。復元中は他の書込みを止める。macOS の新しい復元処理は実機未確認。([Issue #259](https://github.com/Yuki-Maeda-valour/workflow/issues/259)、親 #77 item1)

## v4.26.5

### 変更

- `loop-permission.py` のGit共通オプション解析を同じファイル内の関数へ分けた。`-C` による検査用の作業ディレクトリの変更と、呼出側で元へ戻す処理を維持する。引数・引用情報・拒否順序・`push` の比較規則は変えない。([Issue #270](https://github.com/Yuki-Maeda-valour/workflow/issues/270))

## v4.26.4

### 変更

- `host-check.py` の名前解決を、定義の収集、主名の採用、別名の解決、返却値の構築を担う同一ファイル内の関数へ分けた。検査順序・優先順位・診断・返却値を維持する。([Issue #268](https://github.com/Yuki-Maeda-valour/workflow/issues/268))

## v4.26.3

### 変更

- 無人ループのタスク本文解析(`taskinfo`・`holdcount`・`holdcode`)を `loop-task-text.py` へ分離した。解析結果と終了コード、作業ディレクトリ・stdin・FD7・利用者別のPython依存の扱いを保つ。
- 初回の信頼コピーから解析コードを保持し、有効プラグインの一覧を取り込んだコピーでも同じ解析コードであることを確認する。読取失敗や不正なbytes、末尾改行を含む変更では停止する。([Issue #265](https://github.com/Yuki-Maeda-valour/workflow/issues/265))

## v4.26.1

### 変更

- v4.19.1〜v4.24.0 で `SKILL.md` と references に足した文に合わせて、内部の言葉の初めて出す所に言い換えを添えた。初めて出す所が前に移った語は、言い換えの位置を移した。`runtime-requirements.md` に v4.24.3 で足した「正本」と、検索案内の変更で説明が消えた `loop.md` の「委託」にも、初めて出す所で言い換えを添えた
- `unattended-mode.md` で、v4.22.6(#157)の言い換えと置き換えが v4.23.1 で元の字面に戻っていたのを、もう一度当てた。1 行に戻っていた 3 行は、また 2 行に分けた
- v4.19.1〜v4.24.0 で足した文のコードの名前(サブコマンド・ファイル名・環境変数・コマンドなど)を `` ` `` で囲んだ。囲んで 200 字を超えた `ship-task` の「Git の共通安全前置き」の行は、1 文 1 つの箇条書きに分けた
- 「commit が続く周」を「commit が続く実行」にした(対話の実行も指すため)。「縮退」を意味ごとの言い方にし、名前のゆれ(「共有状態の照合」)を「共有の状態の照合」にそろえた
- `ship-task` の PR 本文の項目「review/commit 照合」に説明を添えた
- 内部の言葉の決まり(27 語・名前は字面のまま・置き換える語・「縮退」)を references にも当てると決めた(design §6・`AGENTS.md`)。行の長さの決まりは `SKILL.md` だけに当てる。27 語の初めて出す所は、HTML のコメントの中を数えない
- `loop-selftest.sh` の時間予算の試験で、起動準備が長いと最初の処理も始まらず失敗する問題を直した。試験だけの時計で、残り時間が上限と等しい場合の開始と、上限より短い場合の停止を確かめる
- 内蔵の実装担当が Git を読む手順で、内部の言葉の説明を初めて出る所へ添えた。前の説明は外し、1 か所にそろえた
- 開始前に残った保護記録を調べる手順で、「正本」の説明を初めて出る所へ移した

## v4.26.0

### 追加

- do-task / ship-task の開始時に `pending-implementation.py scan` で外部実装の保護記録候補を調べる。候補があればタスク本文の採用と対象 Git 操作より前に止まり、全候補への人の具体的な確認と同じ一覧の再照合を必要とする。Python 3.8 以上・必要な POSIX 機能が無い場合も停止する。
- 候補内部を読まず、3か所を有限に列挙する。全件が今回と無関係と確認された場合や、関連記録の既存の手動工程が完了した場合は、候補を残して続けられる。手動工程による時刻変化は新一覧と結果を人が再確認し、工程を無条件に繰り返さない。所属・プロセス停止・内容の真正性は判定せず、自動比較・復元・削除は行わない。([Issue #257](https://github.com/Yuki-Maeda-valour/workflow/issues/257))

## v4.25.0

### 追加

- 内蔵 implementer が Git を読むための `implementation-git.py` を追加した。承認済み filter の無効化、物理 root、承認値を照合値で束ね、状態・差分・履歴・ファイル一覧の5操作だけを別の子環境で実行する。初回、条件 B、再依頼、外部失敗後、M2 の引き継ぎで必要環境確認と新しい引き渡しを行う。品質コマンド内の Git、利用者環境全体、比較不能からの復帰は保証に含めない。([Issue #238](https://github.com/Yuki-Maeda-valour/workflow/issues/238))

## v4.24.9

### 修正

- 他 POSIX の品質検証で、群の停止直後に不在確認が一時的な `EPERM` を返す場合を扱う。`EPERM` は不在とせず、既存の 5 秒の期限内で再確認する。親の回収後は signal 0 だけを使い、`ESRCH` を確認できなければコピーと診断を保持して止まる。
- macOS 26.6.2 / arm64 の実機で確認した道具・物理パス・Apple Git 設定の条件と、群外へ切り離した子の保証範囲を文書へ反映した。修正後の再検証と独立レビューは [Issue #226](https://github.com/Yuki-Maeda-valour/workflow/issues/226) に記録する。BSD コマンド全般の互換性は保証せず、無人ループは Linux 専用を維持する。

## v4.24.8

### 修正

- 外部実装の開始前に、全設定 root と include/includeIf の空・コメントだけ・欠落・不成立の先も保持する。本文の変更や新設、親・リンクの差替えを Git の再取得前に検出する。通常の条件切替、同内容の通常ファイル再作成、欠落した親ディレクトリだけの新設は維持する。
- `config-check` は既知設定を Git 無しで照合し、その後で隔離 Git により submodule と `.gitmodules` の使用先を確認する。成功時は `CONFIG=same`・`GIT_SKIPPED=no` を返す。既知の通常設定変更は exit 33・`GIT_SKIPPED=yes`。新 root・blob 不一致は元 repo の Git と `--precheck` より先に exit 33 で止め、隔離 Git を使った場合は `GIT_SKIPPED=no` とする。
- 新規 submodule の設定 root は人の確認と `take` による再登録を必要とする。通常の `git add`・HEAD/branch の進行を維持し、既存 submodule の HEAD・stage 別 OID・diff・status を明示的に比べる。旧 state の設定検査は停止するが、手動回復と片付けは維持する。
- 設定入力の単体 16 MiB・累積 200 MiB を読取前に予約する。Git 内部の再走査と子 repo、選択した `.gitmodules` 本文、生成設定を含める。候補・include 値・使用先・repo 文脈は各 2,000 件、リンクと repo 文脈の深さは各 40 段まで。正常な不成立先を含む回帰を追加した。
- 隔離 parser でも `HOME` の設定有無と値を保ち、`~/`・`~user` と相対 include を同じ Git で展開する。Git 2.34.1 の明示 `GIT_CONFIG_SYSTEM=/dev/null` に不要な機能照会をしない。取得が必要な system パスを返せない場合の停止は維持する。
- Linux の Ubuntu Git 2.34.1 と Git 2.51.0 のソースと隔離試験を根拠にする。初回の管理パス特定の信頼境界、同 UID の競合、全 object I/O と未知の Git 内部動作の非保証は残る。旧 bash 実体と macOS は今回の実測に含めない。[Issue #226](https://github.com/Yuki-Maeda-valour/workflow/issues/226) は品質検証の停止・コピー保持を扱う別途検証。([Issue #230](https://github.com/Yuki-Maeda-valour/workflow/issues/230)、親 #77)

## v4.24.7

### 修正

- 無人ループは、Read・Grep・Glob・Write・Edit・NotebookEdit・旧 MultiEdit の道具名だけの allow と `Tool(*)`、対象 tool の空括弧・曖昧な構文・既知の入力欄を照合する形を拒否する。CLI・保持済みの user/managed/drop-in/cache 設定・追加定義へ同じ判定を適用し、初期段階で分かる異常は補助 CLI 前、有効 plugin 一覧の後に分かる異常はセッション前に止める。型違いを無視せず、deny/ask や同じ親規則で免除しない。
- Read/Edit の明示 scope、検索道具を戻す scoped Glob/Grep、agent の利用可能ツール指定を維持する。検索の括弧をファイル許可範囲の保証にはせず、全操作が hook を通るとも扱わない。既存の Bash 許可リストは user と CLI だけから作る。
- 許可判定版、CLI 規則、設定の出所ごとの allow を証明へ結び付けた。更新後は同じ引数・設定で `--prove-host` を取り直す。規則の追加・削除・scope 変更に対応する証明がなければ停止し、無変更の別 run では再利用する。
- v4.24.6 で保持が漏れていた Linux 管理側の command root を追加した。正常な command の名前解決と公開条件を保ち、権限・hook と定義変更を検査する。固定 root の根拠はホスト実体の静的解析、回帰は追加 managed root の fixture であり、実 system 管理設定は変更していない。直接の利用者 hook、同 UID、未知の同名組込み、将来の正規 server 応答、他 OS の境界は残る。([Issue #231](https://github.com/Yuki-Maeda-valour/workflow/issues/231)・[Issue #232](https://github.com/Yuki-Maeda-valour/workflow/issues/232)、親 #107 の H46 追加修正・H47)

## v4.24.6

### 修正

- 無人ループは、利用者・Linux 管理側の skill/command/agent と有効 plugin、選択された marketplace 項目を保持した同じ本文で検査する。非空の hook・mod、不正な agent 設定、未保持の参照と広い権限追加を、分かる最も早い段階で拒否する。正常な導入リンク、skill-folder plugin、同名の外部 skill は受け入れる。
- 同梱 skill と同期を止める固定設定を仲介 hook に合成し、定義・公開名・固定設定を証明へ結び付ける。証明の確認では初期応答の名前を厳密に照合し、生の応答を保存しない。起動時と毎周の直前に再照合する。旧形式の証明は取り直しが必要で、同一内容の配布コピーの保存先だけが変わる場合は再利用できる。
- Linux の実ホストで危険な定義8件と固定値3件の起動前拒否、marketplace の権限追加のセッション前拒否、正常な証明・dry-run を確認した。直接の利用者 hook、同 UID、未知の同名組込み、将来の正規 server 応答は信頼境界に残り、H47 と他 OS の問題は別に扱う。([子 Issue #231](https://github.com/Yuki-Maeda-valour/workflow/issues/231)、親 #107 の H46)

## v4.24.5

### 修正

- 無人ループは、HOME と設定ディレクトリの不正な起動値を拒否し、利用者設定・Linux 管理設定・`remote-settings.json` を控えて最初の補助ホスト CLI より前に検査する。設定の `env` による読込先・hook の動作の後置き変更と `policyHelper` の入口を拒否する。許可リストと権限追加の検査も、同じ照合済み本文を使う。設定の不在・無関係な文字列の `env`・保持済みの単独最終リンクは受け入れる。将来の正規 server 応答は管理者の信頼範囲に残る。Linux で正常な `--prove-host`・`--dry-run` と、user/cache の 8 件の起動前拒否を確認した。([子 Issue #229](https://github.com/Yuki-Maeda-valour/workflow/issues/229)、親 #107 の H50)

## v4.24.4

### 修正

- 無人ループは、起動時の環境で `CLAUDE_CODE_SHELL_PREFIX` が非空なら、状態・ロック・ホスト CLI・周・証明の保存より前に exit 20(`shell-prefix`)で止まる。値は出さず、外してから起動するよう案内する。未設定と空文字、`--help` の使い方表示は従来どおり通す。利用者・管理設定の `env` から後で値が加わる経路は #107 の H50 に残り、実ホストで許可を素通りできたことは測っていない([子 Issue #227](https://github.com/Yuki-Maeda-valour/workflow/issues/227)、親 #107 の H49)。

## v4.24.3

### 修正

- 品質検証の時間切れ後に子孫が動き続け、検証用コピーの削除後にも失敗を出す不具合を修正した。停止確認後に片付け、時間切れでは後続コマンドを起動しない。通常終了の終了値と出力の記録は維持する([Issue #220](https://github.com/Yuki-Maeda-valour/workflow/issues/220))。
- 中断や停止確認の失敗では、コピーと診断を残して止まる。Linux は子孫を引き取る仕組みを使い、他 POSIX は元のプロセス群だけを確認する。他 POSIX の群外へ移った子孫の停止は保証しない。Linux を含め、同じ利用者権限での完全な隔離も保証しない。

## v4.24.2

### 修正

- 外部実装が、開始時に読み込まれた include 先の既存設定値だけを変えても、`implement-guard.sh compare` が Git を呼ぶ前に停止するようにした。通常のブランチ削除や、同内容の通常ファイル再作成は従来どおり扱う([Issue #219](https://github.com/Yuki-Maeda-valour/workflow/issues/219))。
- 出典記録の無い旧 state の `compare` は停止する。開始時の出典一覧に無い include 先などは、この修正で保護した範囲に含めない([Issue #77](https://github.com/Yuki-Maeda-valour/workflow/issues/77))。

## v4.24.1

### 変更

- 言い換え表(`writing-for-people.md` 4 節)に、README に出るこのプラグインの内部の言葉 45 語と、通じにくい開発の言葉 24 語を足した。人に出す文で、これらの語を初めて使う所に言い換えを添える
- 言い換え表の言葉は、表が指す意味で使う所だけに当て、言い換えの中に出る表の言葉(決まった語を含む)には言い換えも説明も添えない、と決めた
- SKILL.md の本文の初出に言い換えを添える 27 語と、報告の型の言葉の対象の 44 語は、今の語に固定した(言い換え表に足した語は含めない)

## v4.24.0

### 追加

- 無人ループに `--prove-host` を足した([子 Issue #193](https://github.com/Yuki-Maeda-valour/workflow/issues/193)、親 #107 の H31)。周(無人ループの 1 回分の実行)の子と同じ起動で、cwd の外への `Write` を許可の仲介(無人の実行で、操作を許すかをその場で判定する仕組み)の hook が拒否したことを確かめたときだけ、ホスト CLI の証明を書く。
- 起動時に、ホスト CLI の実体(realpath・inode・内容の sha256)を一度も起動しないうちに控え、証明が無い実体・起動の形(`loop.sh` が足す隔離・権限・hook のフラグ)を起動しない。`--version`・`--help` の出力が証明と違えば止まる。以後の補助の CLI(セッションを起動しない `--version`・`--help`・認証の確認・プラグインの一覧)と周の子は控えた実体で起動し、直前に同じ実体かを照らし合わせる。ホスト CLI を更新したら `--prove-host` を打ち直す。
- 有効な plugin・利用者の skill と command・`--plugin-dir` のコピーの frontmatter の `allowed-tools` が、許可リストより広い権限を足さないかを判定する(H34。許可リストと同じか狭い規則だけを通す)。plugin のマニフェストの `commands` から合成される分(`allowedTools`・インラインの `content`)も含める。Bash の全体・未知の道具・解釈できない形・重複は理由とファイルを出して止まる。`setup.sh --global` が作る skill のリンクは、控えた字面と対象の実体が同じときだけ辿る。

### 変更

- 更新の後の手順: この版に上げた後、cron などで回す前に、人が同じ引数(`--repo`・`--host-argv`・`--allowed-tools`・`--mcp-config`)に `--prove-host` を足して 1 回打つ。打つまで `loop.sh` と `--dry-run` は exit 20(`host-proof`)で止まる。ホスト CLI を更新したときと、`loop.sh` の起動の形が変わる版に上げたときも打ち直す。
- `--dry-run` も、ホスト CLI の証明と allowed-tools の検査を通らないと exit 20 になる。
- `loop.sh` は `stat` も要る(無ければ `tool-missing` で止まる)。
- hook などの自動の読み込みを止める環境変数(`CLAUDE_CODE_SIMPLE`・`CLAUDE_CODE_SAFE_MODE`)が立っていると、起動時に止まる(exit 20・`hooks-disabled`)。証明を取った起動と形が違うため。
- cron と手動の起動で `HOME`・`XDG_CONFIG_HOME`(証明の置き場)を揃える。揃わないと cron の起動が証明を見つけられず exit 20(`host-proof`)で止まる。
- `--allowed-tools` に道具の名だけの規則(`Grep` など)を渡していたら外す。Claude Code 2.1.289 の実測で、`Grep` を名だけで許すと cwd の外の読み取りが許可の仲介を通らずに通った(#107 の H47)。
- `--allow-classifier` の無人ループは起動しなくなった(起動時に exit 20・`classifier` で拒否する。`--prove-host`・`--dry-run` も同じ)。Claude Code 2.1.289 の実測で、分類器(操作を自動で許すかを AI が判定する仕組み)が worktree の外への `Write` を許可の仲介を通さずに許したため、証明を書けない(#107 の H48: 分類器の起動での許可の仲介の素通り)。

## v4.23.10

### 変更

- do-task・create-task・data-audit・init-project・understand-project の references の内部の言葉に、初めて出す所で言い換えを添えた。名前でない「対話点」「報告点」は「人に確かめる場面」「判断を仰ぐ点」にした。「縮退」は、名前を除き、意味ごとの言い方にした。ほかのファイルが指す名前は字面を残し、「対話点」「守る値」を含む名前(「対話点の表」「対話点番号」「対話点と工程の置き換え」「守る値」)には説明を添えた
- 同じ references の 200 字を超える行のうち 2 本を、文の区切りで分けた(分けた後の行は合わせて 4 行。手順と条件は変えていない)。分けたのは、後の文が前の文の条件の下になく、前の文・題・項目名から主語や対象も受けない所だけ。ほかの長い行は、1 文だけか、文がそうしてつながっているので 1 行に残した。規則どおりに分けられない行(引用ブロック・検証器の免除マーカー・太字が入れ子の行・名札の行)も残した
- `base-commit.md` の閉じていなかった丸括弧を 1 つ補った(文の区切りを判定できるようにするため。意味は変えていない)
- 候補モードの報告の項目の「候補」に説明を添えた。init-project の MCP 設定の生成の、パーサが無いときの経路の名前を「テキスト判定」にした
- 言い換え表(`writing-for-people.md` 4 節)の「守る値」「対話点」「報告点」「止めの印」の行の補足に、初めて出す所に限らず置き換えることと名前の所の扱いを書いた。「縮退」の箇条書きに、どれにも当たらないときの書き方と名前の扱いを足した。「内蔵に切り替える」の言い方を、実装を受け持つ外部の AI にも当てた

## v4.23.9

### 修正

- 発見モードで push 後に PR を作らない条件を、`repo` が null の場合と `gh repo view` が成功しない場合の2つとして説明する。朝の報告では、どちらも `<HOST/OWNER/REPO>` を人が実名で埋める固定の雛形を示す。実名を自動で埋めない既存の動作は変えない([Issue #205](https://github.com/Yuki-Maeda-valour/workflow/issues/205))。
- `.claude/reviews/` が gitignore 済みの場合に、`review-guard.py` が自身の記録や snapshot の追加を変更と誤認し、`seal` を拒否する不具合を修正する。Git が無視するファイルの一覧から、既存の固定除外に一致するパスだけを外す。レビュー入力の改変や、除外範囲外の変更の検査は維持する([Issue #215](https://github.com/Yuki-Maeda-valour/workflow/issues/215))。

## v4.23.8

### 修正

- `/init-project` の完了時に、`.codex/config.toml` だけを生成・変更した場合も、Codex が設定を読む条件と既存設定の注意点を案内する。各ホストの説明は、その設定ファイルを生成・変更した場合に出す([Issue #195](https://github.com/Yuki-Maeda-valour/workflow/issues/195))。
- Serena の「使う(設定は自分で行う)」を選んだ人に、設定先・貼り付け用の設定例・接続確認を案内する。`uv` が無い場合は導入手順も示す。この案内では設定ファイルを書き込まず、既存の生成・承認の規則を保つ([Issue #196](https://github.com/Yuki-Maeda-valour/workflow/issues/196))。

## v4.23.7

### 修正

- 無人ループの子孫を、環境変数やプロセスグループだけで探す方式から、Linux subreaper と pidfd で所有関係を確かめて回収する方式へ変更した([子 Issue #204](https://github.com/Yuki-Maeda-valour/workflow/issues/204)、親 #107 の H21・H29)。環境を消した子、別セッション、二重 fork も、最後の waitpid で不在を確認する。
- 親側の終了処理も supervisor の親 PID・開始時刻と pidfd を照合し、再利用された PID へ signal を送らない。所有関係や不在を確認できない場合は worktree と途中の印を残して停止する。
- 起動引数を副作用のない専用 helper で検査し、実行ファイル以外は許可した名前と値の形式に限定する。通常の model・effort・budget・max-turns・name と verbose を維持する。実ホストの認証や権限の同一ターン検証は #193 の H31・H34 に残し、この変更の完了とは区別する。

## v4.23.6

### 修正

- 候補採用を `adopt-candidate.py` に集約し、無人の周の印を入口と改名直前で検査する（[子 Issue #203](https://github.com/Yuki-Maeda-valour/workflow/issues/203)、親 #107 の H41）。`--unattended` を省略しても、印があれば採用しない。
- 保持した本文ダイジェスト、候補の状態名、既知キー、Git の事前検査を照合する。機密の本文を出さず、通常ファイル以外・読取中変更・既存宛先との衝突を拒否する。
- 通常の対話採用では追跡済み・未追跡の経路を維持する。追跡済みの改名後は、改名先と index の改名前の保持値を照合し、不一致を自動で戻さず停止する。POSIX fallback の排他的なリンク作成と元名削除は原子的ではなく、途中停止時は両名が残り得るため、安全を確認するまで再採用しない。同じ利用者の任意コードによる印の削除は防げず、この入口の保証に含めない。

## v4.23.5

- 無人の直接入口も、隔離起動した Python の固定本文で検査用コピーを有界・nofollowで読み、保持hashと一致したバイト列だけを実行する。リンク先の先読みとFIFO待機を止める。

### 修正

- ship-task・do-task・update-doc の無人入口で、検査道具・skill と利用者側の設定を開始時に控え、呼出前と周の終了時に変更を検査する([子 Issue #192](https://github.com/Yuki-Maeda-valour/workflow/issues/192)、親 #107 の H13・H14・H22・H30)。変更された道具による自己検証を避け、現在の実行で保持したコピーとダイジェストを用いる。
- 中断した周の記録だけを根拠に、signal・worktree の削除・ref の変更を行わない。確認できない記録は保全し、人による確認を必要とする。
- 書換え可能な許可の記録を理由に連続失敗の制限を緩めない。G1 の保留は拒否の種類によらず計数する。観測間の差替えなど、同じ利用者権限で動く任意コードへの限界と必要な運用を参照文書へ記載する。

## v4.23.4

### 修正

- 無人ループの共有状態の照合を、全 ref・他の worktree の内容と index・既知の有効な Git 設定 graph と include 先へ広げる([子 Issue #191](https://github.com/Yuki-Maeda-valour/workflow/issues/191)、親 #107 の H16・H17・H18・H19)。自分の周で認める変更を限定し、人の checkout の変更を見逃さない。機密 path は本文を読まず metadata だけを比べ、書込元は識別しない。
- 機密指定は既定値と各 worktree の profile から解決し、機密ファイルは本文を読まず属性を記録する。機密ディレクトリ内も本文を読まず変化を検査する。読取不能・特殊ファイル・検査上限の超過は、未変更として扱わず停止する。
- 検査量の既定上限と明示的な調整方法、観測間に復元された変更や監視外の symlink 先などの限界を、無人ループの参照文書へ記載する。
- `extensions.worktreeConfig` が当該周の管理領域へ複製・親が削除する設定、保持済みの停止ファイルだけが不在から空の通常ファイルになる操作を、厳密な path と構造の照合で通常の周に限り受け入れる。ほかの人の worktree・既存ファイル・link・特殊型は保護したままにする。
- 設定差分は新しい値や include 先を読まずに構造として報告する。発見の周で保持した ref と異なる遷移を見つけたときは判定より前に停止し、既に公開済みかを人が確認するまで新しい通信や PR の雛形を出さない。
- 起動前に入力 repo と admin/common・状態ディレクトリの対応を no-follow で束縛し、中断印・binding の不一致は通常 Git や設定を読まず exit 20 として保全する。拒否後の報告と選定 worktree の片付けも Git を打ち直さない。
- `inflight` を伴う起動前・中断後の拒否は、止めの印だけを消して再開しない。人が子・中断記録・差分を確認して片付けた後に再開し、binding は入力 repo の絶対 path を hash にした `STATE_BASE` 直下の専用ファイルで保持する。
- 設定の通常実行間の診断は key/value を出さず hash と構造だけを示す。正常な reinit・管理ディレクトリ移転は旧状態を人が確認してから binding を作り直す。no-follow は state 内容の真正性を保証せず、同一利用者が全 state を同時に改竄・削除する限界は実測と運用を明記する。
- 周の照合に通った after-state の生バイトと hash を保持し、親が実際に削除した own worktree の四集合だけを派生して最終観察と厳密比較する。比較中の記録差替えや持続した他 worktree・ref・設定の変更は基準へ昇格せず、成功時だけ `last-verified.json` を更新して `inflight` を消す。通常終了と中断再開の昇格区間では TERM/HUP/INT を成功または保全済み失敗の後まで保留する。最終観察後の同一利用者権限の競合は隔離できない。

## v4.23.3

### 修正

- 公開前に保持したレビュー済み commit の完全 SHA と送信先を `publish-guard.py` で照合する([子 Issue #190](https://github.com/Yuki-Maeda-valour/workflow/issues/190)、親 #107 の H6・H7・H12・H39・H45)。送信元をその SHA に固定し、送信後の remote branch が同じ SHA を指すときだけ PR を作る。
- 発見の周で `repo` を読めない・`gh` を使えない既存の縮退経路では、PR を作らず固定 SHA を origin 名で一度だけ解決して送信する。effective push URL の保持値を照合し、URL を渡し直して `insteadOf` / `pushInsteadOf` を再展開しない。送信後も同じ経路の dry-run で remote branch を照合する。
- 作成結果の URL と番号でその PR を取得し、送信先、head の所有者・リポジトリ・branch・SHA、base を照合する。不一致の PR は失敗として URL を報告し、自動では閉じない。
- 無人の直接 push は親が固定した送信先と完全な refspec に限定する。別 remote・別 ref・force・タグ一括送信・追加設定を拒否する。Git の hook、fsmonitor、署名処理と既知の変換処理を無効にする契約を同期する。
- PR 本文は通常ファイルから安全に読み取り、`gh` の標準入力に渡す。公開先の固定を対話にも適用し、無人の追跡設定を付けない規則を維持する。

## v4.23.2

### 修正

- レビューで読んだ内容と commit の内容を `review-guard.py` で照合する([子 Issue #188](https://github.com/Yuki-Maeda-valour/workflow/issues/188)、親 #107 の H1・H3・H4・H5・H8・H33)。開始時の未追跡ファイルと他のタスクを保護し、ignore 規則や検査処理の変更をレビューと PR に明示する。
- 検証担当が直接実行した検査結果とレビュアーの返答を保存し、その照合値を保持する。タスク中の承認記録を成功の証拠として使わない。完了・保留記録は元の本文と検証結果から生成し、任意の書換えを拒否する。
- 実装・文書・保留の工程を分けて、stage の前後と commit 後に確認する。Issue を正本にする構成と、管理側とソース側が別の構成も同じ照合を通す。
- 新たに ignore されたファイルに依存していないことを、レビュー対象だけで作った一時リポジトリで検証する。同一利用者権限で検証担当の保持値まで改変する攻撃は隔離できない。成立条件と運用は [レビュープロトコル](plugins/dev-workflow/skills/do-task/references/review-protocol.md#保証する範囲)を参照。

## v4.23.1

### 修正

- 許可の仲介で Git・sed・find・awk・gh の操作と引数を検査する([Issue #189](https://github.com/Yuki-Maeda-valour/workflow/issues/189)、親 #107 の H23・H35・H40)。コマンド名が許可されていても、内部の実行・書込みや未対応の引数を許可しない。
- Git の設定値と書込み先の特殊な指定を検査する。保護パスを magic・glob・ファイル経由の pathspec で指定する経路を拒否し、通常の照会と対象を絞った操作を保つ。
- PR 本文の入力は、許可された reviews 内の通常ファイル1件に限定する。パイプ、複数の入力、機密ファイルからの入力を拒否する。送信先の固定と公開後の照合は後続の Issue #190 で扱う。

## v4.23.0

### 修正

- 無人レビューの機密除外に、基準・開始時・現在の profile と既定 3 要素の和集合を使うようにした([Issue #187](https://github.com/Yuki-Maeda-valour/workflow/issues/187)、親 #107)。開始時だけにあった指定を削除しても、snapshot・patch・レビュー用ツリー・commit の対象に内容を出さない。
- profile の現在ファイルは symlink と特殊ファイルを拒否し、`lstat`・`O_NOFOLLOW`・同じ fd の `fstat` を通して読む。参照は完全 OID の commit だけを受け、空ツリーはそのリポジトリの OID と一致したときだけ許可する。
- profile が存在するときだけ PyYAML を求める helper と、開始時・基準・現在・不正参照・特殊ファイルの回帰試験を追加した。

## v4.22.6

### 変更

- `ship-task/references` の `loop.md`・`unattended-mode.md`・`discover-mode.md` の内部の言葉に、初めて出す所で言い換えを添えた。名前でない「対話点」「報告点」は「人に確かめる場面」「判断を仰ぐ点」にした。ほかのファイルや `loop.sh` の出力が使う名前(「守る値」「止めの印」「対話点番号」「対話点の表」)は字面を残し、初めて出す所に説明を添えた
- 同じ 3 本の 200 字を超える行のうち 5 本を、文の区切りで 2 行に分けた(手順と条件は変えていない)。分けたのは、後の文が前の文の条件の下になく、前の文・題・項目名から主語や対象も受けない所だけ。ほかの長い行は、1 文だけか、文がそうしてつながっているので 1 行に残した
- 発見の周の PR 本文の型の項目の「候補」「task_dir」「品質ゲート」に説明を添えた
- `unattended-mode.md` の S7 の行を、ship-task の Phase 5 の項目名「push・PR をしないとき」にそろえた。`loop.md` の結末の値の「縮退」をコードの字面にした

## v4.22.5

### 変更

- `do-task/references/external-runners.md` の内部の言葉に、初めて出す所で言い換えを添えた。「縮退」は、名前(結末・終了コード・手順・規則・試験の名前)を除き、意味ごとの言い方(内蔵に切り替える・段階を下げて続ける)か、何が起きるかをそのまま書いた
- 同じファイルの 200 字を超える行を、文の区切りで 1 文 1 つの箇条書きに分けた(手順と条件は変えていない)。条件の下でだけ当たる文は、前の文と同じ行に置いた。200 字を超える 1 文と、条件の下の文を同じ行に置いたため 200 字を超えた行は残した
- 報告の型(外部レビュアーが使えないときの報告・外部の実装の報告)の内部の言葉は、説明を添えるか言い換えた。報告の段階の名前「一時ツリー」は「外部のレビュアーに見せる写し」にした
- §12-1 の名前「承認より前に判定する縮退」を、指す側の「承認より先に判定する縮退」にそろえた。§12-7 の決定 26 の引用を決定録の字面までにし、続く 1 文を引用の外に出した
- `loop-selftest.sh` が判定 2 の環境変数の列を、項目の下位の行からも読むようにした

## v4.22.4

### 修正

- `/init-project` の完了時の案内で、profile の `source_of_truth` が `serena` なのに Serena を設定しなかったときの警告を、`.mcp.json` を生成・変更したときの案内の下から外した。`.mcp.json` を生成したかどうかによらず警告する(Serena の設定を自分で行うと選んだとき・MCP の設定の生成の承認を断ったとき・非対話で生成しなかったときなど)([Issue #185](https://github.com/Yuki-Maeda-valour/workflow/issues/185))
- 残る `.mcp.json` の案内は、条件「`.mcp.json` を生成・変更した場合、」で終わる行の下に、伝える 3 つの文を並べる形に分け直した(文言は変えていない)

## v4.22.3

### 修正

- `loop-permission.py` が、語中を含む未引用の `~` を許可判定より先に拒否する([子 Issue #181](https://github.com/Yuki-Maeda-valour/workflow/issues/181)、親 #107 の H38)。`x=~/z`・`x=a:~/z` など、Bash の展開で検査先と書き込み先がずれる経路を塞ぐ。
- 引数・代入・リダイレクトを一括して検査する。引用・エスケープしたリテラルは既存のパス検査に従う。`cd` の行き先に含む `~` の全面拒否は維持する。
- scratch 内の実 Bash と symlink による書換え、同じ入力の hook 拒否と対象の不変、引用したパスへの実書き込みを回帰検証する。

## v4.22.2

### 修正

- `loop-permission.py` が、保護ディレクトリ内から指定した裸の引数・長いオプションの値・代入値をパスとして検査する([子 Issue #179](https://github.com/Yuki-Maeda-valour/workflow/issues/179)、親 #107 の H27)。入力の作業ディレクトリと、許可された `cd` の移動先の両方で、`git checkout -- settings.json` などの検査漏れを防ぐ。
- W の例外と通常ディレクトリでの操作を維持する。短縮オプションの連結値は既存の狭い範囲で検査し、保護ディレクトリから W に対する `cp -pv`・`rm -rf` などの正常な束ねフラグを保つ。
- scratch の実 Git による復元操作、実 hook の拒否とログ、W へのコピーと削除を回帰テストで確認する。保守的に裸の値を検査する範囲と限界は [loop.md §9](plugins/dev-workflow/skills/ship-task/references/loop.md#9-許可の仲介保護パスへの書き込み) を参照。

## v4.22.1

### 修正

- `loop-permission.py` が、短縮オプションに連結した保護パスを検査する([子 Issue #180](https://github.com/Yuki-Maeda-valour/workflow/issues/180)、親 #107 の H24)。`-o.git`・`-o.mcp.json` と束ね書きの `-ko.git`、ドットなしの保護名や裸名の symlink による検査漏れを防ぐ。
- 通常の短縮フラグ、長いオプションと `--` 以降の位置引数の扱いを確認した。候補を保守的に検査する範囲と限界は [loop.md §9](plugins/dev-workflow/skills/ship-task/references/loop.md#9-許可の仲介保護パスへの書き込み) を参照。
- scratch の実 Git によるパッチ生成の陽性対照と、実 hook の拒否・ログ・保護領域不変、通常出力先への成功を回帰テストに追加した。

## v4.22.0

### 変更

- skill の本文が決める、人に出す報告の型(見出し・項目名・質問・選択肢)の内部の言葉を、ふつうの言葉にした。字面を残す決まった語と名前には、型の中に短い説明を添えた
- `/understand-project` のサマリーの見出し「🔺 ドリフト検出」を「🔺 文書や設定と実際との食い違い」に、`/tool-check` の結果の表の列名「ゲート」を「検査」に変えた
- 設計書(`docs/design.md` §6)に、報告の型の言葉の決まりを足した(references が決める型は、言葉の整理の Issue で同じ決まりを当てる)

## v4.21.3

### 修正

- `loop.sh` が、値を取る短いフラグの単独・束ね書き・値の連結形を、子セッションの起動前に拒否する([子 Issue #174](https://github.com/Yuki-Maeda-valour/workflow/issues/174)、親 #107 の H28)。後ろに足す固定フラグの値消費を防ぐ。
- 長い `--名前=値` と既存の禁止フラグ検査は維持する。短い引数は `=` の後ろも保守的に検査する。保証範囲は [loop.md §2](plugins/dev-workflow/skills/ship-task/references/loop.md#2-起動と前提の検査) を参照。
- help・引数解析のスタブを使う全体回帰で、拒否理由と子セッション未起動を確認する。

## v4.21.2

### 修正

- `loop-permission.py` が、worktree 自体や、許されない保護対象を含むディレクトリの再帰削除を拒否する([子 Issue #173](https://github.com/Yuki-Maeda-valour/workflow/issues/173)、親 #107 の H26)。対象と子孫に既存の削除規則を適用し、列挙・情報取得に失敗した場合も許可しない。
- 絶対・相対パス、末尾 `/`、`.`・`..` を解決して検査する。H36 のリンク自体の削除判定と通常削除・W の例外を維持し、末尾 `/` 付きリンクの再帰削除ではリンク先を検査する。子孫のリンク先は辿らない。
- scratch での hook・実削除の確認と、検査不能・深いディレクトリ・worktree とプラグイン間のリンクの回帰試験を追加した。

## v4.21.1

### 修正

- `loop-permission.py` が、Bash 入力のサンドボックス無効化指定と、その項目の不正な型を拒否する([子 Issue #172](https://github.com/Yuki-Maeda-valour/workflow/issues/172)、親 #107 の H25)。コマンドが許可対象でも拒否し、未指定・真偽値の偽だけを通常判定へ進める。
- 通常の説明・タイムアウトなどの入力は維持する。実際の hook 入出力と判定ログを回帰検証する。拒否範囲と限界は [loop.md §9](plugins/dev-workflow/skills/ship-task/references/loop.md#9-許可の仲介保護パスへの書き込み) を参照。

## v4.21.0

### 変更

- skill 本文の人に聞く場面を「質問で確認する」「複数選択の質問」などと書き、ホストの道具の名前を外した
- 解決表(`do-task/references/delegation-map.md`)に質問の節を足し、ホストの道具への対応づけを置いた
- 書き方の正本(`do-task/references/writing-for-people.md`)の「質問と選択肢」に、1 回の数の確かめ方と、質問の仕組みが無いホストでの聞き方を足した。仕組みが無いホストでは、すべての skill が、質問と同じ内容を文で聞き、答えを待つ。1 回の質問で聞くと決めた問いは文でもまとめ、前の答えで次の問いが変わるときは 1 つずつ聞く。聞く順とまとめ方は各 skill の決まりが先
- 検証器 `scripts/validate.py` のホスト CLI 語の検査に `AskUserQuestion`・`multiSelect` を足した(大小を問わない)

### 移行方法

- 独自の skill に `AskUserQuestion`・`multiSelect`(大小を問わない。UI 部品の名前 `MultiSelect` も含む)を書いた fork は、`validate.py` が ERROR を出す。ホストに依らない言い方に書き換えるか、正当な記述なら理由つきの `<!-- validate-allow: 理由 -->` で外す

## v4.20.6

### 修正

- `loop-permission.py` が、`builtin`・`command` 経由の移動と `pushd`・`popd` を許可リストより先に拒否する([子 Issue #166](https://github.com/Yuki-Maeda-valour/workflow/issues/166)、親 #107 の H37)。重ねたラッパー・オプションと、複合コマンドの全位置を調べる。
- `!`・`time` の前置きや `if`・`for` など、移動を追跡しない制御構文も拒否する。空引用を含む引用語、情報照会、通常操作、既存の2種類の `cd` とH36のsymlink保護は維持する。
- scratchの実Bashによる書換えの陽性対照と、同じコマンドの実hook入力を回帰検証する。拒否範囲と限界は [loop.md §9](plugins/dev-workflow/skills/ship-task/references/loop.md#9-許可の仲介保護パスへの書き込み) を参照。

## v4.20.5

### 修正

- `task-digest.py` が対応外の字下げのフェンスを算出不能として拒否する([子 Issue #168](https://github.com/Yuki-Maeda-valour/workflow/issues/168)、親 #107 の H10)。フェンスの外で、半角スペース 4 個以上かタブを含む字下げの直後に、同じバッククォートかチルダが 3 個以上続く行を検査する。閉鎖の有無や追加修正記録の節への配置で検査を逃れない。
- 正常な半角スペース 0〜3 個の囲みの計算値と、囲みの中の字下げ文字列を保つ。未閉鎖の拒否・通常ファイル限定の読み込み・既知キー収集と候補検証の JSON 契約も維持する。拒否条件と期待出力の書き方は [task-template.md の記法の規約](plugins/dev-workflow/skills/create-task/references/task-template.md) を参照。

## v4.20.4

### 修正

- `loop.sh` が、人の linked worktree の `config.worktree` の追加・削除・値変更・項目の並べ替えを検出する([子 Issue #167](https://github.com/Yuki-Maeda-valour/workflow/issues/167)、親 #107 の H20)。通常終了・シグナル終了・中断後の再起動で既存の停止規則を適用する。利用者の設定は自動復元・削除しない。
- 中断後に起動元を変えた場合と、人の設定の比較元が無い旧 `inflight` は停止し、前の起動元の設定確認を促す。中断の無い実行間の変更や旧 `last-verified.json` は報告して続ける。詳しい再開手順と限界は [loop.md §4・§10](plugins/dev-workflow/skills/ship-task/references/loop.md) を参照。

## v4.20.3

### 修正

- `origin-repo.py` が SSH のホスト鍵検証を外した構成を信頼判定から除外する([子 Issue #161](https://github.com/Yuki-Maeda-valour/workflow/issues/161)、親 #107 の H44)。検証設定・照合名・ローカル宛先の検証省略と、`accept-new` の先頭保存先を確認する。必要な設定が欠落・空・重複した場合や取得に失敗した場合も拒否する。
- 通常の SSH・HTTPS と JSON 形式を保ち、理由に設定値や認証情報を出さない。判定は設定に限り、実際の鍵内容や保存成功は検査しない。保証範囲は [discover-mode.md §3・§10](plugins/dev-workflow/skills/ship-task/references/discover-mode.md) を参照。

## v4.20.2

### 修正

- `loop.sh` で、同じ lock 理由の worktree が複数あると報告から漏れる問題を修正した([子 Issue #160](https://github.com/Yuki-Maeda-valour/workflow/issues/160)、親 #107 の H42)。開始・終了の報告、実装／発見モードの読み飛ばし理由、発見モードの片付け案内に全パスを出す。
- NUL 区切りの読取りを維持する。空白・改行を含むパスを分割せず保持し、同じ理由の worktree が 1 件でも残れば読み飛ばす。既存の残存 worktree を自動削除する処理は追加しない。
- 実 worktree を使う回帰で、0 件・1 件・同理由の複数件・異なる理由・空白／改行パス・再読取りと候補への復帰を確認する。

## v4.20.1

### 修正

- `loop-permission.py` が最終 symlink の実体も保護判定する。無害な名前のリンクを経由する保護パスへの Bash の読み書きを拒否する([子 Issue #159](https://github.com/Yuki-Maeda-valour/workflow/issues/159)、親 #107 の H36)。裸名の既存リンクも引数・オプション値・代入値で検査する。`--` 後の `-` 始まりのリンクも調べ、別コマンドの削除・移動で読み取りの拒否が取り消されないようにする。
- リンク自体の削除・移動と、通常パス・状態ファイル領域 W の許可を保つ。多段・相対・不存在対象・worktree 外のリンクと、拒否の種類を回帰検証する。保証範囲は [loop.md §9](plugins/dev-workflow/skills/ship-task/references/loop.md#9-許可の仲介保護パスへの書き込み) を参照。

## v4.20.0

### 変更

- 12 の skill の本文の言葉をそろえた。手順と条件は変えていない
- 置き換えた語: 守る値 → 控える値・対話点 → 人に確かめる場面・報告点 → 判断を仰ぐ点
- 「縮退」を意味ごとに分けた: 段階を下げて続ける・内蔵に切り替える・代わりの手段に切り替える。結末の値の `縮退` は変わらない
- 内部の言葉には、各 skill の本文で初めて出す所に言い換えの括弧を添えた
- 200 字を超える長い行は、1 文 1 つの箇条書きに分けた。条件と結果は同じ行に置いた。収まらないときは括弧の前後で分け、それでも収まらないときだけ条件の下に 1 段深い行を置いた
- 無人の周の「失敗扱い」の説明を、止まる前にできたもの(commit・push 済みのブランチなど)は残る形に直した
- 言い換え表(`do-task/references/writing-for-people.md`)に、skill 本文での言い方を足した
- 検証器 `scripts/validate.py` に、SKILL.md の本文の行の長さの検査を足した(WARN)

### 移行方法

- 独自の skill を持つ fork では、本文に 200 字を超える行があると `validate.py` が WARN を出す(終了コードは変わらない)。分けるか、そのままにする。分け方の決まりは `docs/design.md` §6 の「行の長さ」

## v4.19.6

### 修正

- `diff-snapshot.sh` の診断表示で、UTF-8 の C1 制御文字(U+0080〜U+009F)が残る問題を修正した。既存の表示用関数が処理する疑い行・承認済み項目とfilter名の NOTE・`pager.*` 無効化の NOTE・promisor表示で、C1を各1個の `?` に置き換える([子Issue #152](https://github.com/Yuki-Maeda-valour/workflow/issues/152)、親 #77 の H2)。
- 通常の UTF-8 と既存の ASCII 制御文字の置換を保つ。承認ダイジェストの計算元、filter無効化用トークン、比較する内容、patch、終了コード、Bash下限と依存は変えない。
- 全32文字の回帰と、旧処理・表示経路の置換漏れを検出する変異確認を追加した。共通関数を通らない別の診断と通常本文の表示は今回の保証外。詳細は [外部ランナー契約 §9-1](plugins/dev-workflow/skills/do-task/references/external-runners.md)を参照。

## v4.19.5

- `loop.sh` の実装・発見の子環境で `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` を強制する(#107 H32 / #151)。親が未設定・`0`・`1` のどれでも子を無効化する。親環境・利用者設定・既存メモリは変更しない。`--dry-run` の子環境表示も同期する。
- 子への受け渡し6ケースと補助CLIの親値保持、設定・メモリ不変を回帰で確認する。自動メモリ機能の無効化は、任意のファイル書き込み禁止とは区別する。
- Linux の隔離環境で Claude Code 2.1.289 の自動メモリ読み込み・保存への効果を確認した。実ループと実ホストを組み合わせた通し実行、macOS での効果は未確認。確認条件と保証範囲は `loop.md` §8・§10。

## v4.19.4

### 修正

- `task-digest.py` は、パス入力の FIFO(名前付きパイプ)など通常ファイル以外を速やかに拒否する(終了コード 1・stdout は空・理由は stderr)。事前検査の後に FIFO へ差し替えられても停止しないよう、非ブロッキングで開いて実体を再検査し、同じ実体から読む([子 Issue #150](https://github.com/Yuki-Maeda-valour/workflow/issues/150)、親 #107 の H11)。
- 通常ファイルとそのリンクの計算値、`-` の stdin パイプ入力、未閉鎖フェンスの拒否(#141)を維持する。特殊ファイルを入力したい場合は、内容を通常ファイルへ保存するか、意図して stdin へ渡す。

## v4.19.3

### 変更

- `diff-snapshot.sh` が、index の gitlink に対応する `.git` 名エントリの無い非空ディレクトリ、パス解決不能または列挙不能なディレクトリを検出して exit 22 で停止する。未追跡内容がレビューから黙って漏れる H1 を修正した（[子 Issue #140](https://github.com/Yuki-Maeda-valour/workflow/issues/140)、親 #77 の H1 のみ）。事前検査と通常生成に共通で、通常生成は診断のみ・patch 非公開となる。承認・除外指定・基準時点の未追跡一覧で回避できない。
- 初期化済みサブモジュールの gitlink 更新と、未初期化・deinit 済みの空または不存在のディレクトリは従来どおり扱う。`.git` 名エントリの真正性・並行書き換え・サブモジュール内部の未コミット内容は今回の保証範囲に含めない。

- gitlink の親や symlink の先に検索権限がない場合を、不存在として通さず停止する。真に不存在の未初期化 submodule は従来どおり許可する。

### 移行方法

- H1 の診断で止まった場合は、内容を保全して誤った gitlink 登録を修正するか、正当なサブモジュールを復旧してから再検査する。`--accept` による復帰はできない。詳細は [外部ランナー契約 §9-1](plugins/dev-workflow/skills/do-task/references/external-runners.md) を参照。

## v4.19.2

### 修正

- 本文ダイジェスト(`task-digest.py`)は、末尾まで閉じないコードフェンスを追加修正記録の節の内外を問わず拒否する(exit 1・stdout は空・理由は stderr)。記録節の未閉鎖フェンスで後続本文の変更がダイジェストから消える問題(#107 H9)を修正した。正常に閉じたフェンス・記録節の除外・既存の正規化とダイジェスト値は変えない

## v4.19.1

### 修正・必要環境

- `loop.sh` は初期化より前に OS → bash 版を検査する。非 Linux・OS 判定失敗は rc 20 / `ERROR [os]`、Linux の bash 4.4 未満は rc 20 / `ERROR [bash-version]`。対応環境の help=0・不正引数=2 は維持する。
- `diff-snapshot-selftest.sh` は bash 4.0 以上と GNU coreutils・findutils・grep の不足を起動前に rc 2 で診断する。`touch -d` の失敗は fixture 不成立による skip と区別して停止する。
- do-task Phase 0 の必要環境・PATH の選択・パス解決の代替の限界を reference にまとめた。回帰一式は Linux と GNU 系ツールを前提とし、loop の Linux 専用は維持する。
- Linux の Darwin スタブと bash 3.2 / 4.3 / 4.4 実体で起動境界を確認。macOS 実機は未確認(実機なし)で、確認手順を reference に残した。

## v4.19.0

### 変更

- 全 skill が、人が読む文(会話の応答・質問・PR と Issue の本文・作る文書・コミットメッセージ)を、共通の書き方の決まり `do-task/references/writing-for-people.md` に沿って書く。プラグインを更新した時点から効く。決まりは、わかりやすさの決まり 8 項目・優先順位・言い換え表・字面を変えない行と語(手順が書式を決めている行と語)・口調の決め方・質問と選択肢の書き方からなる
- 質問の推奨の選択肢には「(推奨)」と書く。`/discuss-spec` の「(Recommended)」もこれにそろえた
- 人が読む文書が diff にあるときのレビュー・`/create-task` の checker の検査・`/ship-task` の最終ゲート(PR 本文)で、この決まりに沿うかを確かめる
- `/init-project`(`--yes` を含む)は、AGENTS.md に「応答の書き方」節を入れる。節は、書き方の決まりの要点と、応答の口調からなる。口調の既定は報告調(段落の先頭に「告。」「問。」などの短い印を置く口調)。質問で、標準(です・ます)と「プロジェクトの指示ファイルに口調を入れない」も選べる
- 権威参照ファイル(AGENTS.md。無ければ CLAUDE.md)に口調を決めた節(「応答の書き方」節か、口調を決めた別の節)が無いプロジェクトでは、skill は口調を決めない。ほかの指示に口調があればそれに従い、無ければ、です・ます で書く
- `/init-project` が既存の CLAUDE.md に AGENTS.md の import 行(AGENTS.md を読み込む行)を書き足すときは、1 行目に入れる(既存の記述がすべて import 行より下になる)
- `/init-project` が互換形の CLAUDE.md(AGENTS.md の import 行を持つ CLAUDE.md)を移行するとき、import 行より下の追記に口調を決めた節があれば、その節を `.claude/rules/claude-code.md` ではなく AGENTS.md へ移すよう勧める。`.claude/rules/claude-code.md` へ移すと、skill がその節を読まず、「応答の書き方」節から指せないため
- `/init-project` だけを導入した構成(共通の書き方の決まりのファイルに届かない)では、既存の指示ファイルへの「応答の書き方」節の追記を提案しない
- `/init-project` の質問は決まった順に並べる。ホストの質問の仕組みが 1 回に受け付ける数を超えると、何回かに分けて聞く
- 検証器 `scripts/validate.py` は、各 SKILL.md の `## 原則` の節に `do-task/references/writing-for-people.md` へのリンクが無いと ERROR にする。独自の skill を持つ fork は、その skill の `## 原則` の節にリンクの 1 行が要る

### 移行方法

- 既存のプロジェクトは、`/init-project` を打ち直すと「応答の書き方」節の追記の提案を受けられる
- 権威参照ファイル(AGENTS.md と CLAUDE.md が両方あるときの CLAUDE.md は、import 行より下)に口調を決めた別の節がもうあれば、その節は書き換えない。「応答の書き方」節には、決まりの文と、その節を指す 1 行が入る
- 特定の AI ツールだけが読む設定や、個人の設定で口調を決めているときは、口調の質問で「プロジェクトの指示ファイルに口調を入れない」を選ぶ
- 口調を変えたいときは、口調を決めた節を書き換える
- 「応答の書き方」節の中身は、`/init-project` を打ち直しても置き換わらない。決まりを更新したいときは、手で直す

## v4.18.1

### 修正

- Gemini のレビュー既定コマンドで、プロンプトを `--prompt=<本文>` の 1 引数として渡すようにした。箇条書き・frontmatter など `-` で始まる本文がフラグとして解釈されず、本文を変えずに渡せる。レビュー用のコマンド組み立ては `--prompt={prompt}` と `-p={prompt}` の完全一致も 1 引数に展開する

## v4.18.0

### 変更

- 無人の push(タスクの周・発見の周)を `-u` なしで打つ(`git push --no-follow-tags --recurse-submodules=no origin 'refs/heads/<作業ブランチ>:refs/heads/<作業ブランチ>'`)。利用者の設定の `branch.autoSetupRebase`(`always`・`remote`)のもとで、`-u` が共有の `config` に `branch.<作業ブランチ>.rebase=true` も書き、PR まで進んだ周のたびに `loop.sh` の周の後の照合で止まっていたため。無人の周は作業ブランチの追跡を使わない(PR は `--head` で作る)
- `loop.sh` の周の後の照合は、共有の `config` への追加を許さない(`-u` の push が書く `branch.task/{名}.remote`・`.merge` も差分になる)。周ごとの報告は「許した」の一覧を出さず、照合に通った周では `- 共有の config の差分: 無し` だけを出す
- 候補の PR の片付けの案内(`loop.sh` の朝の報告・loop.md)を「merge commit で merge して pull した後」にした。発見の周の PR 本文の「人がすること」も「merge して pull した後に、作業ブランチを消す」にした
- 無人の周の PR 本文(タスクの周・発見の周)に、手元で直して push するときの手段(`git push origin <作業ブランチ>`)を載せる

### 後方互換を破る変更

- 無人の周が push した作業ブランチに upstream(追跡)が付かない。引数なしの `git push` は、`push.default` が既定の `simple` で `push.autoSetupRemote` が無ければ通らない(`push.autoSetupRemote=true` なら通り、追跡を共有の `config` に書く)。`git branch -d <作業ブランチ>` は、手元のデフォルトブランチに merge を pull した後でないと通らない
- 周の中で共有の `config` に項目が足されると(`-u` の push を含む)、`loop.sh` が周の後の照合で止まる(exit 10・`shared-state`)
- 旧版の周が push の後に途中で止まり、周の途中の印が残っていると、新しい版の次の起動が `inflight-diff` で止まる(exit 20)

### 移行方法

- 手元で作業ブランチを直して push するときは `git push origin <作業ブランチ>` で打つ。追跡を付ける操作(`git push -u`・`git branch --set-upstream-to`・`gh pr checkout`・`push.autoSetupRemote=true` のもとでの引数なしの `git push`)は共有の `config` に書きうるので、ループが動いていないときに限る
- 旧版の印で止まったら、差分が `branch.task/{名}.remote`・`.merge`(・`.rebase`)だけと確かめてから、止めの印を消す(loop.md §4・§7)

## v4.17.0

### 変更

- 無人の push(タスクの周・発見の周)を、完全な refspec と `--no-follow-tags --recurse-submodules=no` で打つ(`git push --no-follow-tags --recurse-submodules=no -u origin 'refs/heads/<作業ブランチ>:refs/heads/<作業ブランチ>'`)。利用者の設定の `remote.origin.push` の写像・`push.followTags`・`push.recurseSubmodules` で、送り先の ref と送る ref が変わらないようにするため
- 無人の作業ブランチを `git switch --no-track -c <作業ブランチ>` で作る(利用者の設定の `branch.autoSetupMerge` で共有の `config` に項目が足されないように)
- 無人の周の中で、ローカルの git 設定のダイジェストを周の開始時の値と照らす。時点は、do-task の implementer から戻るたびと Phase 7 の手順 1 の前・ship-task の各 commit の手順の最初(stage の前)・commit と push のコマンドの直前(`git-config-digest.py --expect=<守る値> && git commit …`・`… && git push …` の 1 行で打つ)。通らなければ失敗扱い(G2)。ダイジェストを算出する `ship-task/scripts/git-config-digest.py --dir=<ディレクトリ> [--expect=sha256:<64 桁>]` を新設した(共有の `config` と `config.worktree` を include を辿らずに項目の並びで読み、置き場の絶対パスと合わせて sha256 を取る。git は 10 秒で打ち切る。設定の値は出力しない。終了コードは 0 = 算出した〈一致した〉/ 1 = 不一致 / 2 = 算出できない)
- push の直前に、origin の判定(`origin-repo.py` の `origin`・`same`・`vcs`・`repo`・`form`)を打ち直し、周の開始時の値と照らす(タスクの周・発見の周)
- タスクの周の前提に、ローカルの git 設定のダイジェストの算出と、発見の周と同じ origin の URL の検査を入れた。PR は、PR の作成先を `gh repo view '<repo>' --json name -q .name` で確かめてから、`gh pr create -R '<repo>'` で push 先(origin)のリポジトリに作る(`<repo>` は `origin-repo.py` の `repo`)
- `loop.sh` の実装モードも、起動時に兄弟の `origin-repo.py` と origin の URL を検査し、兄弟の `git-config-digest.py` が在ることを確かめる(発見モードと同じ理由コード)。起動時の報告の origin の行を両モードで出す

### 後方互換を破る変更

- タスクの周(`--task=<タスク MD> --unattended`)の前提に origin の URL が入る: fetch と push の URL がそれぞれ 1 つで同じリポジトリを指し、`remote.origin.vcs` が無いこと。満たさなければ失敗扱い(G3)
- 単独の `/do-task --unattended` の前提に、`{ship-task の}scripts/git-config-digest.py` が在り、管理ルートでローカルの git 設定のダイジェストを算出できる(exit 0)ことが入る。満たさなければ、候補の選択より前に失敗扱い
- `loop.sh` の実装モードも、起動時に origin の URL を検査する(fetch と push の食い違い・`remote.origin.vcs`・兄弟のスクリプトの欠けで exit 20)
- タスクの周の PR は push 先(origin)のリポジトリに開く。fork の運用で、gh の既定のリポジトリ(upstream など)に開いていた PR は開かない
- origin の判定の `repo` が読めない push 先(ssh の設定の別名・`ssh.github.com` の 443・ローカルのパス・TLS の検証を外した https など)では、タスクの周は push も PR もせずに結末 `縮退` で終わる
- 周の中でローカルの git 設定(共有の `config`・`config.worktree`)が変わると、失敗扱い(G2)になる。周の中で設定を書くスクリプト(husky の prepare・`git lfs install --local` など)と、周の間の人の操作(同じリポジトリでの `git push -u`・追跡つきの `git switch`・`gh pr checkout` など)も含む

### 移行方法

- origin の fetch と push の URL を 1 つずつにして、同じリポジトリに揃える。`remote.origin.vcs` を外す
- ssh の設定の別名は、`git@github.com:OWNER/REPO` か https の形にする
- upstream への PR は人が作る
- 周の中で git の設定を書くスクリプト(husky の prepare など)は、人のチェックアウトで先に打っておく(同じ値の書き直しは、ダイジェストを変えない)
- 無人ループの周の間は、同じリポジトリの共有の設定を変える操作をしない

## v4.16.1

### 変更

- 無人の周が使う `secret_paths`(実装の周の commit の除外対象・発見の周の task_dir と候補の検査)を、do-task の diff スナップショットと同じく、基準側の profile と現在の profile の和集合で読むと定めた(作業ツリーの profile を狭めるだけで機密ファイルを commit の集合に入れられないように)

## v4.16.0

### 変更

- `review-agent.sh`・`implement-agent.sh` は、ログの置き場を物理パスで固定してから開く。既定名の基点は起動時の `pwd -P`(置き場は起動時の cwd の `.claude/reviews`)。明示した `--log-file` は、置き場を語彙的に正規化してから、基点(review は起動時の `pwd -P`、implement は起動時の `pwd -P` と `--cwd` の実体)に最初に一致した接頭辞より後ろの階層を、階層ごとに symlink の検査と `cd -P`・`pwd -P` の照合で固定し、置き場の中で相対名で開く。基点の外の `--log-file` は開ける(信頼する)。止まるときは usage(exit 2)で、ランナーを起動せず、stderr の `ERROR [usage] ` の行に `既定のログ置き場` か `--log-file の置き場` と、symlink・照合の不一致なら `置き場の経路が symlink か差し替えられた: <物理パス>` を出す(置き場を作れない・書けない・名前に既にエントリが在るときも同じ語を含む)。`NOTE: ログ:` は、基点の中なら固定した置き場の物理パス、基点の外なら語彙的に正規化した絶対パスで出す
- do-task の外部 implementer の手順は、`--dry-run` と本実行の直前に `reviews-dir.sh ensure --root <管理ルート>` を打ち、共通工程の最後(④)にも打つ。起動の直前の検査が 0 以外のとき・スクリプトが置き場の理由の exit 2 で止まったときは、内蔵 implementer へ縮退せずに停止する。④ が 0 以外は比較不能(人の判断)
- team-lead が `.claude/reviews/` に記録を書く 9 か所(do-task の Phase 6・トリアージ・リカバリ・create-task・update-doc・init-project・reflect-decisions・data-audit・候補モード)は、書く直前に同じ `reviews-dir.sh ensure` を打ち、0 以外なら書かずに停止する
- レビュー経路(`review-agent.sh`)が置き場の理由の exit 2 で止まったときは、内蔵編成に縮退せず停止する(external-runners.md §10)
- 中止・タイムアウトの文言を実態に合わせた(usage・ログ・stderr・external-runners.md): プロセスグループと直接の子に終了のシグナルを送り、止まったことは確かめない。external-runners.md の既知の限界に、team-lead の記録の名前が予測できることと、外部ランナーが残す常駐プロセスの 2 件を足した(14 件)。design §7-3 に、ホストの書き込みツールの挙動(名前の symlink・FIFO の拒否・ハードリンクの置き換え・親ディレクトリの symlink を辿る)を記録した
- review・implement の selftest に `置き場の経路:` のケースを足した(既定名・明示の `--log-file`・基点そのものを指す symlink・検査と作成の間・検査と `cd` の間・固定と開く間の差し替え・基点の外・相対の `--log-file`・書けない置き場・名前に既にエントリが在る〈`..` を語彙的に解いた名前で見る〉)

### 後方互換を破る変更

- 起動時の cwd の `.claude` か `.claude/reviews`、または明示した `--log-file` の基点より後ろの経路が symlink なら、両スクリプトが usage(exit 2)で止まる(リンク先には作らない)。起動時の cwd と `--cwd` の間に symlink の階層がある呼び方も止まる。明示した `--log-file` の `..` は語彙的に解く(`a/link/../x.md` は `a/x.md`)
- skill は、置き場(`.claude`・`.claude/reviews`)が symlink か通常のディレクトリでなければ、記録を書かずに止まる
- do-task の外部 implementer とレビュー経路は、スクリプトが置き場の理由で止まったとき、内蔵へ縮退せずに止まる

### 移行方法

- 置き場(`.claude`・`.claude/reviews`)を実ディレクトリにする(symlink を消し、リンク先にある記録を移す)。スクリプトを直接呼ぶ場合は、`--cwd` に cd してから打つか、`--log-file` を `--cwd` の実体パスか基点の外で渡す

## v4.15.2

### 変更

- skill 本文・references・同梱スクリプトが番号だけで引いていた決定(11 ファイル・74 件)に、出典を付けた(決定録の日付。Issue #68 で決めたものは `#68 の決定 N`)。implement-agent.sh と implement-guard.sh の使い方の表示、外部 implementer のログのプローブの cwd の行、selftest の 3 つの検査の名前は字面が変わる。処理・終了コード・検査の合否は変わらない

## v4.15.1

### 変更

- external-runners.md が番号だけで引いていた決定に、出典の決定録の日付を付けた(2026-09-09 と 2026-09-17 の決定が番号だけで混在し、2026-09-23 の決定とも番号が重なるため)。挙動・手順は変わらない

## v4.15.0

### 変更

- `loop.sh` の実装モードも、状態ファイル(`.claude/reviews/`・`.claude/grasp.md`・`.claude/.understand-project-done`)が ignore されていて追跡されていないことを、周の worktree を作った直後に確かめる。外れていれば exit 20(`state-not-ignored`)で止まり、gitignore の断片を報告に出す
- この検査は、`git check-ignore` が判定できないもの(`.claude` か `.claude/reviews` が symlink・`.claude` がサブモジュール)を数えず、後の検査に任せる(両モード)

### 後方互換を破る変更

- 状態ファイルを ignore していない、または追跡しているリポジトリでは、実装モードの `loop.sh` が起動しない(`--dry-run` も exit 20)
- 発見モードで `.claude` か `.claude/reviews` が symlink の worktree は、ほかの状態ファイルが外れていなければ exit 30(`reviews-dir`)で止まる(exit 20・`state-not-ignored` ではない)。`.claude` がサブモジュールのリポジトリは、起動時に止まらず、発見の周の前提も通る

### 移行方法

- init-project の gitignore の断片(`.claude/reviews/`・`.claude/grasp.md`・`.claude/.understand-project-done`)を `.gitignore` に足して commit する。追跡済みのものは `git rm --cached -- <パス>` で索引から外して commit する。前の実行が残した周の worktree は、`git -C <パス> status --porcelain --untracked-files=all` で残りが状態ファイルだけであることを確かめてから、`git worktree unlock <パス>` → `git worktree remove --force <パス>` で片付ける(その worktree の `.gitignore` は古いままなので、`--force` なしでは拒否される。ほかの変更が残っていれば、中を調べてから決める)

## v4.14.0

### 変更

- ship-task の Phase 0 の 3 は、do-task の Phase 0 の 3 と同じ字面の `git status` で未コミット変更を確かめる。状態ファイル(`.claude/reviews/`・`.claude/grasp.md`・`.claude/settings.local.json`・`.claude/.understand-project-done`)の変更と、サブモジュールの中の未コミット変更は確認の対象にしない(gitlink の変更は対象)。状態ファイルを ignore していないリポジトリでも、無人の周が S1 で失敗扱いにならない
- do-task の Phase 0 の 3 の `git status` も同じ字面で、`GIT_LITERAL_PATHSPECS` と `status.showUntrackedFiles` の設定に左右されない
- 対話の ship-task の実装 commit・doc commit は、状態ファイルを stage しない。commit の直前に index に在れば、外すか残すかを確認する

## v4.13.0

### 変更

- python3 が起動できる環境では、`-T` の無い `mv`(BSD など)でも、新規着手の基準の記録(`reviews-dir.sh save-untracked`)が exit 20 で止まらない。`sha256sum` の無い環境では `shasum`・`openssl` で代わりに計算する(macOS の実機では未確認)
- `reviews-dir.sh save-untracked` は、未追跡一覧を rename(2)(python3 の `os.replace`、無ければ `mv -f -T`)で公開し、公開に失敗したときは理由の 1 行を `ERROR [internal]` の行に添える(`mv -f -T` で失敗したときは、`-T` を持たない `mv` では python3 が要ることも書く)。sha256 を計算する道具(`sha256sum`・`shasum`・`openssl`)がどれも無ければ、`ERROR [tool-missing]`(exit 20)で止まる
- review-agent.sh は、プロンプトの大きさを外部 CLI を起動する前に判定する(`--dry-run` でも)。レビュー経路で `prompt-too-large`(12)が出たら、diff を貼らずにパスで渡すように直して 1 回だけ打ち直し、それでも 12 なら内蔵編成で続けて報告する(external-runners.md §10)
- 実装経路で `prompt-too-large`(12)が出たら、`/do-task` は外部 CLI を起動する前の失敗として報告し、内蔵 implementer で続ける(打ち直さない。external-runners.md §12-5・do-task の Phase 3 の手順 6)
- review-agent.sh は、ログの置き場を作れないとき、usage(exit 2)で理由を返す(implement-agent.sh と同じ)

### 後方互換を破る変更

- `review-agent.sh` は、ログの置き場(既定の `.claude/reviews/`・明示した `--log-file` の置き場)を作れないとき、exit 2(`usage`)で終わる(今までは exit 20・`internal`)
- `review-agent.sh` は、プロンプトが大きすぎれば、判定 1〜4(未検出・自ホスト・読み取り専用・疎通)より前に exit 12(`prompt-too-large`)で終わる。`--dry-run` でも 12 で、解決後の起動コマンドを出さない(今までは、`--dry-run` は exit 0 でコマンドを出し、それ以外は判定とプローブの後に 12 で終わった)

### 移行方法

- review-agent.sh の終了コードで分岐している呼び出し側は、置き場を作れないときの 2(usage)と、`--dry-run` でプロンプトが大きすぎるときの 12 を扱う。python3 が無く、`-T` の無い `mv` の環境では、python3 を入れる

## v4.12.0

### 変更

- 外部ランナーのスクリプト(`review-agent.sh`・`implement-agent.sh`)は、ログを作るときに 1 回だけ開き(noclobber)、以後の書き込みはすべてその fd に行う。走行中にログのパスが symlink・ハードリンク・FIFO に差し替えられても、外のファイルへ書かず、FIFO で待ち続けない。開いたものが通常ファイルでなければ usage(exit 2)で止まる。外部 CLI にはログの fd を渡さない
- ログに結果を書く前に、ログのパスが開いたファイルと違っていれば、stderr に `NOTE: ログのパスが走行中に差し替えられた: <パス>` を 1 回出す(終了コードは変わらない)
- 既定名のログの採番は、その番号の名前にエントリ(FIFO・symlink・`/dev/null` を指す symlink を含む)が在れば、次の番号へ進む。置き場に FIFO があっても待ち続けず、ログが `/dev/null` に消えない
- ログを開いたら、stderr に `NOTE: ログ: <絶対パス>` を出す。`do-task/references/external-runners.md` §10 の報告の「記録」欄には、この行のパスを書く(行が無ければ欄を省く)
- 想定外の失敗(`ERROR [internal]`・exit 20)は、ログを開いた後なら、ログにも結果行 `**結果**: ERROR [internal] …` と、得られた分の生出力(`生出力(想定外の失敗の時点まで)` などの節)を残す。`implement-agent.sh` は、中止と同じく生出力を stdout にも流す。代入・単独のコマンドの形の置換の中の失敗でも、`ERROR [internal]` の行は 1 行だけ出る(引数・heredoc の中の置換の失敗は報告しない — external-runners.md §12-6 の既知の限界)
- 両スクリプトは、`POSIXLY_CORRECT` のある環境や `bash --posix` で起動されても、bash の既定の意味で動く(ログの置き場に書けないときは、`ERROR` の行なしに rc 1 で終わらず、usage(exit 2)で止まる)
- `review-agent.sh` は、ログの初期化の最中に `TERM`・`HUP`・`INT` を受けても、`ERROR [aborted]` を出して 128+N で終わる

### 後方互換を破る変更

- ログの初期化より前の失敗(`implement-agent.sh` の実装用既定表の形の崩れ・`--cwd` の実体パスを解決できない・保護領域を解決できない / 作れない、`review-agent.sh` の `--readonly-flag` の欠け)は、明示した `--log-file` を作らず、stderr だけに出す(今までは明示したログを作って結果行を書いた)

### 移行方法

- 外部ランナーのログのパスは、置き場の最新の名前から推測せず、stderr の `NOTE: ログ: <絶対パス>` から取る。この行が無い失敗(ログを開く前の失敗)ではログを作らないので、§10 の「記録」欄を省く(失敗の理由は stderr の `ERROR [理由コード]` 行に出る)

## v4.11.0

### 変更

- `/do-task` の新規着手の条件 ③(`do-task/references/base-commit.md`)は、`.claude/reviews/` の直下に、ファイル名が `-{TASK_NAME}-iter<数字>.md` で終わる名前(`create-task-` で始まるものを除く)か `recovery-{TASK_NAME}.md` が在るときだけ不成立になる。名前は、タスク名をグロブ・正規表現に埋め込まずに文字列として比べる。タスク名の無い名前(外部ランナーの既定名 `implementer-{ランナー}-iter{N}.md` など)は数えないので、同じチェックアウトに別のタスクの外部 implementer のログがあっても、新規着手が『基準不明』にならない
- `/do-task` の ITER は、再開かどうかに関わらず、条件 ③ の 1 つ目の項に当たる名前の番号の最大値+1(無ければ 1)から始める。前の走行のログがあると、`--max-iter` の報告点はその分早く来る
- `/do-task` は外部 implementer の本実行に `--log-file <管理ルート>/.claude/reviews/implementer-{ランナー}-{TASK_NAME}-iter{ITER}.md` を渡す(承認の提示の `--dry-run` には渡さない)。外部 implementer の起動は ITER ごとに 1 回で、同じ ITER で既に外部を起動していれば(Phase 5・5.5 からの差し戻しや、比較不能から人の判断でもう一度起動するとき)、ITER を 1 つ進めてから起動する。こうして進めた ITER も `--max-iter` の報告点に数える
- 外部ランナーのスクリプト(`review-agent.sh`・`implement-agent.sh`)は、明示した `--log-file` のパスに既にエントリ(通常ファイル・symlink・リンク先の無い symlink・ディレクトリ・FIFO)が在れば、何も書かずに usage(exit 2)で止まる(`--dry-run` でも)。前の反復の外部ランナーが、次の反復のログ名に外のファイルを指すリンクを先に置いても、リンク先に書かないため
- レビュー経路の外部ランナーのログは、skill の手順からは `--log-file` を渡さず、既定名 `reviewer-{ランナー}-iter{N}.md` で残す(`do-task/references/external-runners.md` §7)。design §5-14 の記録は team-lead が残し、このログはその生出力の控えになる

### 後方互換を破る変更

- `review-agent.sh`・`implement-agent.sh` に、既にエントリが在るパスを `--log-file` で渡すと exit 2 になる(今までは切り詰めて書いた)

### 移行方法

- 条件 ③ は、タスク名の無い外部ランナーのログを自タスクのものとして数えない(この版より前の `/do-task` が残した `implementer-{ランナー}-iter{N}.md` など。名前の末尾がたまたまタスク名と一致するときは数える — base-commit.md の限界)。基準行が残っていれば影響は無い
- この版より前に、タスク名つきの名前で残した設計レビューの外部ログ(`reviewer-{ランナー}-{タスク名}-iter{N}.md`)は、条件 ③ に数えられる。そのタスクを新規着手すると『基準不明』になるので、ログを置き場の外へ移す
- `--log-file` に既存のパスを渡す呼び出しは exit 2 になる。同じパスを使い回していたら、番号を進める

## v4.10.1

### 変更

- 外部ランナーのスクリプト(review-agent.sh・implement-agent.sh)の既定のログの採番は、リンク先の無い symlink を番号の衝突として扱い、次の番号で作る(今までは「置き場に書き込めない」と誤って止まった)

## v4.10.0

### 変更

- 対話の `/do-task` で、内蔵 implementer への委託ごとに、委託の直前に控えた本文ダイジェストと、implementer の報告を受けた Phase 4 の最初とで照らし合わせ、タスク MD の本文が変わっていたら(`- [x]` の印の変更を除き)ユーザーに確認する(失敗扱いにはしない)。委託プロンプトは、対話・無人を問わず「タスク MD はチェックボックスの更新だけにし、本文を変えない」を常に含める。`- [x]` の全件突合を明記した(今までは「抜き打ちで数件」)
- `/do-task` に `保留_`・`中断_` のパスを渡すと、書き換えずに停止して `進行中_` へ戻すよう案内する。中断時の `保留_` への改名は、ユーザーの合意があれば `/do-task` が行う(`/ship-task` から呼ばれたときは提案も改名もしない)
- `/update-doc` は `--task` 省略時、このセッションで `/do-task` が完了にしたタスクが 1 つならそれを使い、無ければ `完了_*.md` を並べてユーザーに選ばせる(git log・更新時刻での自動選択をやめた)。`--task` と `--analyze-only` は併用できず、併用されたら停止してどちらか一方を指定するよう案内する
- レビューの合格語を `APPROVED` に統一した(`PASS`・`PASS(valid 0)` の表記を削除)。`/update-doc` は報告の最後に `レビュー判定: <APPROVED | 未収束 | 未完了>` の 1 行を必ず書き、`/ship-task` の Phase 4 はその行を読んで続行可否を判定する
- `/do-task` の M2(個別再委託)は、内蔵 implementer が走行中でないと確かめてから引き継ぐ。フル段階では中止を伝えて生存確認で完了として出ることを確かめたうえで同じ name へ再依頼し、宛先が失われているときだけ新規に起動する。判別できない・標準・最小段階では引き継がず M4 へ進む(無人では失敗扱い)
- `/create-task` は profile の `features.external_review: false` を `--no-review` と同じく無効化して報告する(独立レビューは省略しない)

## v4.9.0

### 変更

- 発見ループを足した(既定はオフ)。`loop.sh --discover[=<発見元>,…]` は、発見元(`data-audit`・`refactor`)を 1 周ずつ、新しいヘッドレスセッションの `/ship-task --discover=<発見元> --unattended` で回す。発見元の候補モードが書いた `候補_` のタスク MD だけを、作業ブランチ `task/候補-<発見元>-<起点の sha の先頭 12 桁>` に 1 commit して PR を開く(1 晩・1 発見元ごとに 1 本)。実装はしない(`進行中_` を機械が作らない)。候補が 0 件なら、ブランチも PR も作らずに結末 `候補なし` で終わる。今夜の名のブランチか未 merge の候補のブランチがある発見元・失敗の周の worktree が残っている発見元は回さない。発見モードは、状態ファイル(`.claude/reviews/`・`.claude/grasp.md`・`.claude/.understand-project-done`)が ignore されていて追跡されていないこと、origin の fetch と push の URL が同じリポジトリを指し `remote.origin.vcs` が無いことが前提で、満たさなければ起動時に止まる(exit 20)。正本は `ship-task/references/discover-mode.md` と `loop.md` の「発見モード」
- 状態名に `候補_` を足した(発見ループの採用前の候補)。保存先の検出(`create-task/scripts/resolve-task-dir.py`)は `候補_` の MD も数えるので、`候補_` だけを置いたディレクトリも保存先の候補になる(`候補_` を別の場所に持つプロジェクトでは、保存先の検出の結果が変わりうる)。`進行中_` を選ぶ処理(`/do-task` の自動選択・`loop.sh` の実装モード)は `候補_` を拾わない
- `/data-audit --candidates`・`/create-task --refactor --candidates`(候補モード)を足した。承認を待たずに、1 指摘 = 1 つの `候補_` のタスク MD を書く(上限は data-audit 10・refactor 5。`--max-candidates` で変えられる)。ヘッダの指摘キーで、保存先の全状態の MD と照らして既知の指摘を積まない(`完了_` と一致したら回帰の疑いとして報告する)。refactor の候補モードは、機密のログ・URL の露出と doc/06 の既知の脆弱性から来た指摘を候補にしない。`--candidates` の無い呼び出しは今までどおり(承認 → チェーン)。正本は `create-task/references/candidate-mode.md`、既知のキーの収集と候補の検査は `create-task/scripts/candidate-keys.py`
- `/create-task <候補_ のパス>` で候補を採用する経路を足した。指摘を実コードで確かめ直し、`候補_{名}` を `進行中_{名}` に改名して(追跡済みなら `git mv`。stage だけで commit しない)設計を書き足す。発見元と指摘キーの行はヘッダに引き継ぐ。ヘッダに見送りの行(`> **見送り**: YYYY-MM-DD — <理由>`)がある候補と `--unattended` では止まる。`/do-task` は `候補_` のパスを渡されたら止まり、`/create-task` での採用を案内する
- `ship-task/scripts/origin-repo.py` を足した。origin の fetch と push の URL が同じリポジトリを指すか、公開の確認と PR に使える push 先(https、または ssh の上書きの無い `git@github.com`)かを JSON で返す。URL の字面は出力しない
- 無人の周(`loop.sh`)の読むだけの調査は、ツールを先に使う: 中身は Read で読み、一覧・検索は Glob・Grep のツールがあればそれを使う(`ship-task/references/unattended-mode.md`。委託するサブエージェントの要点にも足した)。worktree の中を読むこれらのツールは許可の仲介に掛からないので、Bash の書き方の誤りによる拒否(G1)が起きにくくなる(指示で守るもので、機構では保証しない)。Glob・Grep を既定で持たないホストのために、`loop.md` §4 の許可リストの推奨に、`--allowed-tools` でそのツールを名指す値を足した(値は `docs/design.md` §7-3)
- 無人モードの結末の行の照合パターンを `^無人の周の結果: (PR|縮退|保留|失敗扱い|候補なし) — ` にした。`loop.sh` は、実装モードでもこのパターンに一致する最後の行を結末として読み、そのモードで取りえない値(実装モードの `候補なし`)は失敗と判定する(今までは 4 値のパターンで読んでいた)

## v4.8.0

### 変更

- 無人ループ `ship-task/scripts/loop.sh` を足した(人のシェル・cron から、このリポジトリの clone のパスで起動する。既定はオフで、起動しなければ挙動は変わらない)。メタ行 `> **無人実行**: 可` がある `進行中_` を作成日の古い順に拾い、周ごとにローカルのデフォルトブランチから使い捨ての worktree を作って、新しいヘッドレスセッションで `/ship-task --task=<タスク MD> --unattended` を回す。作業ブランチか残った worktree があるタスクは拾わない。止まる条件は最大周回数・連続失敗・時間予算・停止ファイル・許可の拒否の保留の連続・共有の git の状態の変化など。時間上限を超えた周は打ち切って worktree を残す。リポジトリ側のホスト設定を読ませずに起動し、全許可のモードは使わない(許可リストはホストの利用者設定か `--allowed-tools`)。周の子の環境から `OLDPWD` を外す(周の中の `cd -` の行き先にさせない)。朝の報告のホストの結果の拒否の欄は、周の中でバックグラウンドに委託して結果がターンごとに出るときも、すべてのターンの拒否を集める。対象ホストは Claude Code だけ・Linux 専用。profile の `features.loop` に `max_iterations`・`max_consecutive_failures`・`time_budget`・`iteration_timeout` を足した(値を小さくする向きだけ効く)。契約の正本は `ship-task/references/loop.md`、回帰テストは `ship-task/scripts/loop-selftest.sh`
- `loop.sh` の許可の仲介: 保護パス(`.claude/`・`.git` など)への書き込みは、編集の自動許可でも許可リストでも通らず確認に回り、無人の周では拒否になる。`loop.sh` は周を起動する前に worktree の `.claude/reviews/` を作り、`PermissionRequest` の hook(`ship-task/scripts/loop-permission.py`)を渡して、その周の worktree の状態ファイル(`.claude/reviews/` の下・`.claude/grasp.md`・`.claude/.understand-project-done`)への書き込みだけを許す。ほかは拒否して種類つきで記録し、朝の報告に写す。hook は、Bash の先頭の `CDPATH= cd -P -- <worktree の中のディレクトリ> && <続き>` を受け付け、続きをそのディレクトリを作業ディレクトリとして判定する(最初の `||`・`;` より後ろは、元の作業ディレクトリからも判定する。行き先が `-` で始まるか `~` を含むものは受け付けない)。hook を無効にする設定(`disableAllHooks`・`allowManagedHooksOnly`)があると起動しない。保護パスを変えるタスクは無人では完了しない。task_dir が保護パスの下(`.claude/tasks` など)のリポジトリでは、最初の周の選定で止まる
- `/do-task` の `.claude/reviews/` の作成と、基準時点の未追跡一覧の保存を、同梱のスクリプト `do-task/scripts/reviews-dir.sh`(`ensure` / `save-untracked`)で行う(対話でも無人でも)。検査・停止の条件・基準行に書く sha256 は今までと同じ
- `/do-task` の事前検査(`diff-snapshot.sh --precheck`)は、`--accept` を付けないとき(最初の実行。無人では常に)一時ファイルに受けずに直接実行し、終了コードだけを見る(対話でも。結果は同じ)。`--accept` を付けて打ち直すときは今までどおり一時ファイルに受ける
- 無人モード(`ship-task/references/unattended-mode.md`)に、`loop.sh` の周の Bash の書き方を足した: `$(…)`・変数の展開・heredoc・改行を使わず解決した値を書く、本文のファイルは `.claude/reviews/` の下に置いて `<` か `-F` で渡す、など(最初の呼び出しからこの書き方で打つ)。許可の仲介の hook に拒否されたら、打ち直さずに許可の拒否(G1)に従う(hook の拒否の理由にもそう添える)
- 無人(`--unattended`)で `/do-task`・`/update-doc` がサブエージェントに委託するとき、委託プロンプトに `ship-task/references/unattended-mode.md` の「委託するサブエージェント」の項の要点(周の Bash の書き方の具体の値)を要約し直さずにそのまま入れる。委託先が許可の拒否を報告したときも、メインは打ち直さずに許可の拒否(G1)に従う
- タスク MD の記法の規約(`create-task/references/task-template.md`)に、作成日の行の照合パターンと、保留の行の `<停止条件>` の書式(対話点番号で始め、直後は空白か `:`)と取り出しパターンを足した。無人モードの `/ship-task` はこの書式で保留の行を書く(既存のタスク MD は変わらない)
- 無人モードの結末の行の照合パターン(`^無人の周の結果: (PR|縮退|保留|失敗扱い) — `)を `ship-task/references/unattended-mode.md` §2 に足した
- `/ship-task` は PR 本文を stdin で gh に渡す(`--body-file -`。対話でも無人でも)。PR の中身は変わらない
- `/understand-project` を呼んだ後も、同じターンで Edit・NotebookEdit が使える(frontmatter の `disallowed-tools` を外した。呼んだ後のターンの残りにも効き、`/ship-task` などが続けて行う編集まで止めていた)。読み取り専用は本文の原則で守る

## v4.7.0

### 変更

- `/do-task` の外部 implementer(`features.implementer`)に、外部に解決しない条件を 2 つ足した。A: タスク MD がファイルでない(課題管理システムの本文など。本文の写しを `--task-md` に渡さない)。B: そのセッションで最後に承認した一覧に filter がある(承認の場所は問わない)。どちらも Phase 3 に入るたび(ITER ごと)に、外部の手順の手順 1 で承認より前に判定し、当たれば内蔵 implementer で走って理由を報告する。B は手順 1 で `diff-snapshot.sh --precheck` を打ち直して判定する(rc 22 なら人の承認を求め、承認されなければ停止する)。git でないプロジェクトも、承認を求めずにここで内蔵に決まる(これまでは承認の後に `take` の `not-git` で縮退していた)
- 外部に解決されたときは、`implement-guard.sh take` の後、外部を起動する前に、保護領域のパスと 2 つのダイジェストを報告に出す。値を埋めた 3 本のコマンド行(`--precheck`・`compare`・`taskmd-diff`)と、手順 1 の `--precheck` の NOTE「無効化して実行」の行も出す。値を失ったら、このセッションのユーザーの発話からだけ受け取る(受け取れなければ比較不能)
- 別のセッションで再開するときの手順を定めた(`do-task/references/external-runners.md` §12-2 の受け入れた限界 (a))。外部のプロセスが残っていないことを確かめ、報告の値で `--precheck` → `compare` → `taskmd-diff` を通してから /do-task で再開し、完了処理の後に `cleanup` を打つ
- 起動後の共通工程で、`--precheck` の stdout に `GIT_CONFIG_COUNT` が出たら `compare` を打たず(`taskmd-diff` は打つ)、比較不能として人の判断へ回す。再開は、外部が足した設定・属性・hooks をファイルの編集で戻してから、`--precheck` から打ち直す
- 共通工程の `--precheck` と Phase 4 の diff スナップショットの `--accept` は、Phase 0 の値ではなく、そのセッションで最後に承認した値を付ける(差し戻しのたびに同じ承認を求めない)
- `/ship-task` の Phase 0 で先取りした外部実装委託の承認は、/do-task が上の条件で内蔵に縮退したときは使わず、そのことを報告する

## v4.6.0

### 変更

- `/ship-task` に、既存のタスク MD から始める入口 `--task=<タスク MD>` を足した。Phase 1(/create-task)を飛ばし、Phase 2 より前に作業ブランチを作ってから、続行判定・実装・doc 同期・PR まで回す。`--design-only`・`--refactor`・`--compact`・`--light` とは併用できない
- `/ship-task` に無人モード `--unattended`(`--task` が必須)を足した。対話点で止まらず、「自動で答える / 保留 / 失敗扱い」のどれかに倒す。保留は `保留_` への改名と保留の行(追加修正記録の 1 行)を作業ブランチに 1 commit し、失敗扱いは何も書き換えずに止まる。`完了_` への改名後の停止は失敗扱い。完了報告の最後に `無人の周の結果: <結末> — <理由か URL>` を書く。正本は `ship-task/references/unattended-mode.md`。`/do-task`・`/update-doc` にも `--unattended` を足した(単独で呼ぶときは対象のパスが必須)
- 無人モードの改竄ガード: 周の中で本文ダイジェスト・作業ブランチ・HEAD・基準行・未追跡一覧を保持し、`/do-task` の Phase 4 の各回と Phase 7 の前、`/ship-task` の各 commit の直前・直後(tree の一致を含む)と push の前に照合する。1 つでも通らなければ失敗扱い
- 本文ダイジェスト(`create-task/scripts/task-digest.py`)を新設した。タスク MD から、ステータス・基準コミット・無人実行のヘッダの行と追加修正記録の節を除き、正規化して sha256 の先頭 16 桁を出す。定義の正本は `create-task/references/task-template.md` の記法の規約
- `/create-task` の設計レビューの行に `本文: <本文ダイジェスト | 算出不能>` を足した(`needs-user` の前)。`/ship-task` の Phase 2 に「6. 本文の照合」を足した
- `/ship-task` は detached HEAD をデフォルトブランチと同じに扱う。作業ブランチを作ったら、ブランチ名・作成時の HEAD の sha・起点の確認・レビュー差分の外で PR に入る commit の一覧を報告に残し、一覧が空でなければ PR 本文にも載せる
- 新規着手の判定(`do-task/references/base-commit.md`)の条件 ⑤ に例外を足した。同じセッションの `/ship-task` が作ったばかりの作業ブランチ(起点がローカルのデフォルトブランチの履歴の中にある)は、ローカルが origin より先行していても新規着手になる
- 追加修正記録の節の範囲は、コードフェンスの中の `## ` の行で切れなくなった。「記録あり」(新規着手の条件 ② と再開判定の (C))から保留の行を除いた
- テンプレートのヘッダに任意のメタ行 `> **無人実行**: {可 …}` を足した(無人ループに拾わせるときだけ人が付ける)
- 無人では外部 implementer を使わず、確認が要る外部レビュアー(`secret_paths` があるときの確認・`--command` の明示承認)も起動しない(内蔵で続行して報告する)

### 後方互換を破る変更

- `/ship-task` の Phase 2 で本文を照合し、承認の後に本文、またはステータス・基準コミット・無人実行以外のヘッダの行(`> **関連**:` など)が変わっていたら停止する(対話でも。設計レビューのやり直しが要る)。人がタスク MD を commit するときの pre-commit hook の整形も、これに当たる
- ローカルのデフォルトブランチが origin より先行しているとき、`/ship-task` が作った作業ブランチでは、`/do-task` の『基準不明』の問いの代わりに、先行する commit の一覧を示して続行を確かめる。origin/HEAD の無い構成(`git init` → `push -u`)で、これまで問わずに進んでいた場面でも問う

### 移行方法

- 既存のタスク MD を無人に回すには、/create-task で設計レビューをやり直して `本文` を足し、ヘッダにメタ行 `> **無人実行**: 可` を付ける。設計レビューの行が無い・`本文` が無い MD は、無人では保留になる
- v4.5.0 の書式の行(`本文` 無し)は、対話では報告して続行する
- 無人ループに回すプロジェクトでは、task_dir を書き込み型の format ゲートの対象から外し、commit のときに内容を書き換える hook(lint-staged の整形など)は無人の周では無効にする(書き換えない構成にしてもよい)。そのままだと、本文ダイジェストと commit の直後の tree の照合で、毎周が失敗扱いになる

## v4.5.0

### 変更

- `/create-task` は、設計レビューの結果を**タスク MD の追加修正記録に 1 行で残す**(設計レビューの行。結末を問わず `APPROVED` / `未収束` / `未完了` のどれかを書き、設計をやり直すときは先に `未完了` を足す)。書式・節の範囲・照合パターンの正本は `create-task/references/task-template.md` の記法の規約。合格語は「全レビュアー PASS」から「全レビュアー APPROVED」に揃えた
- `/ship-task` の Phase 2(needs-user・設計の独立レビュー)は、追加修正記録の節の中の**最後の設計レビューの行**で判定する。`.claude/reviews/` のログには頼らないので、別の worktree・別の PC でも判定できる
- `/do-task` の再開判定は、タスク MD の印(手順 5 に入る前からの基準コミット行 / `- [x]` / 追加修正記録に設計レビューの行以外の記録がある)の**いずれか**で行う。`.claude/reviews/` のログの有無は引き金にしない。git でないプロジェクトでも `- [x]` か記録で再開できる。検証のみモードは再開しない
- 新規着手の判定(`do-task/references/base-commit.md`)の条件 ② を「追加修正記録に、設計レビューの行のほかに記録が無い」に改めた(見出し・段落・表も記録として数える)。これで、短縮形式のタスクで死んでいた自動の新規着手の経路が戻る(v4.5.0 以降に作ったタスク。それより前のタスク MD は移行方法を参照)。do-task は追加修正記録を節の中に書く(`## ` の見出しを足さない)。条件 ③(ログの有無)は、ログが有るときだけ保守側に倒す例外として残した

### 移行方法

- v4.5.0 より前に作ったタスク MD には設計レビューの行が無い。既存のタスク MD で `/ship-task` の Phase 2 を通すときは、/create-task で再レビューして設計レビューの行を足す(`/ship-task` は Phase 1 で `/create-task` を回すので、通常の経路では影響しない)
- 追加修正記録に create-task・ship-task の自由記述の記録(メモ・見出し・段落)を持つ既存のタスク MD は、`/do-task` で再開モードに入り、新規着手の条件 ② は成り立たない(安全側。新規着手として扱いたい場合は、その記録を本文へ移す)

## v4.4.0

### 変更

- タスク保存先の解決で、`task_dir` にテンプレートの置換漏れ(`{{...}}`)が残っていれば停止する。v4.3.1 で `/init-project` だけが塞いでいた経路を、正本(`create-task/references/task-directory.md`)で全 skill に揃えた。`/init-project` は profile を補完する側なので、従来どおり未指定として扱い補完案を出す(判定は「値が `{{...}}` の形」から「値に `{{...}}` が残る」に揃えた)
- 外部ランナー: `review-agent.sh` の `--cwd` を必須化(`--dry-run` を除く)/ `review-agent.sh` が打ち切り(TERM・HUP・INT)で外部 CLI の子を止め、`ERROR [aborted]` を元の stderr へ出す。`review-agent.sh`・`implement-agent.sh` の両方で、`{prompt}` を持たないテンプレートの末尾にプロンプトを足すとき、`-` で始まるなら直前に `--` を挟む。ログの採番は `noclobber` で競合させない
- reviewer の死活監視の目安を 10 分から 20 分に(外部ランナーの既定の最大所要時間より長くする)
- 外部ランナーのレビューに渡すのは、一時ツリー内に作る `.review-snapshot.md`・`.review-diff.patch`(`--target` で渡す)と明記した(gitignore 対象のレビュー記録は渡さない)
- `/data-audit --quick` をエージェント単位に統一 / `/stack-research` のタスク化の確認を独立レビューの後へ移す

### 後方互換を破る変更

- `task_dir` に `{{...}}` を含む profile では、`/create-task`・`/do-task`・`/update-doc`・`/ship-task` が保存先の解決で停止する(`/do-task`・`/update-doc` にタスク MD を明示したときは保存先を解決しないので止まらない)。これまでは `{{TASK_DIR}}/` を作って進んでいた。`task_dir` が未指定のときは、管理ルート直下・`docs/` 直下・`.claude/` 直下に `{{...}}` を含む名前のタスクディレクトリがあれば停止する(`/init-project` もここで止まる)
- `review-agent.sh` は `--cwd` が無いと usage エラーで止まる(skill の手順は一時ツリーを `--cwd` で渡す)

### 移行方法

- `.claude/project-profile.yml` の `task_dir` を管理ルートからの相対パスに直すか、キーを消して検出に任せる
- `{{TASK_DIR}}/` のような置換漏れの名前のディレクトリが既に在れば、中身を正しい保存先へ移してから削除する
- `review-agent.sh` を直接呼んでいる場合は、`do-task/references/external-runners.md` §9-1 の手順で一時ツリーを作り `--cwd` で渡す

## v4.3.1

### 変更

- `/init-project` が `.claude/project-profile.yml` の `{{...}}` 残存(テンプレートの置換漏れ)を検査する — 既存 profile は Phase 1 の読み込み時に項目名を挙げて報告し、生成物は Phase 4 の自己確認で見る。`task_dir` が未置換のとき、**`/init-project` は**その値を保存先に採用しない(他の skill から使う経路は未対応)

## v4.3.0

### 変更

- 標準構成が `AGENTS.md` のみに(Claude Code 固有の指示は `.claude/rules/claude-code.md`)

### 後方互換を破る変更

- `source_of_truth` の値 `claude-md` を廃止し `agents-md` に改名した。有効な 3 値(`serena` / `docs` / `agents-md`)以外では skill が停止する

### 移行方法

- `.claude/project-profile.yml` の `source_of_truth: claude-md` を `source_of_truth: agents-md` に置換する
- `@AGENTS.md` を import する `CLAUDE.md` を持つ既存の構成(互換形)は引き続き正常。完成形への移行は `/init-project` の再実行で提案される
