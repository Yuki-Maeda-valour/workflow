# workflow — 汎用開発ワークフロー skills 集

複数の実プロジェクトで実証されたベスト要素を統合した、**どのプロジェクトでも使える** Claude Code skills 集。
新しいプロジェクトを始めるとき、ここから skills を導入すれば、タスク駆動開発のワークフロー一式がすぐ使える。

- プロジェクト固有情報(パス・コマンド・スタック)は skill にハードコードされていない。`.claude/project-profile.yml` +実行時自動検出+ 権威参照ファイル(AI への指示をまとめたプロジェクトのファイル。AGENTS.md)の 3 層で吸収する(プロジェクトごとの事実を skill に書かず、設定ファイル・実行時の検出・AI への指示のファイルの 3 段で補うこと。profile〈プロジェクトの設定ファイル〉が無くても動く)
- 設計の詳細・規約・出典は [docs/design.md](docs/design.md)
- どんなに小さい変更でも独立レビュー(作った AI とは別の AI がするレビュー)を必須とし、セルフレビューや機械チェックだけで完了・公開しない
- タスク保存先は profile の `task_dir` を優先し、未指定なら既存の状態名 MD(名前の頭に `進行中_`・`完了_`・`候補_` などの状態が付いた、タスクの設計書か、その手前の改善案のファイル)を持つディレクトリを検出する。候補が無ければ `docs/tasks`、複数なら選択を求める。空の旧 `task/` は候補にしない

## skills 一覧(13 種)

| skill | 用途 | 呼び出し例 |
|---|---|---|
| `/init-project` | 新規/既存プロジェクトに標準構成(権威参照ファイル(AGENTS.md)/ profile / doc / 解決したタスク保存先 / gitignore〈Git に記録させないファイルを並べる設定〉 / permissions / MCP)を導入。AGENTS.md には「応答の書き方」節(人が読む文の書き方の決まりと、応答の口調)を入れ、口調は「応答の口調」の質問で選ぶ(既定は報告調。段落の先頭に「【告】」などの短い印を置く口調)。完了時に stack-research へのチェーン(終えた後に、続けて別の skill を呼ぶこと)を提案 | プロジェクト開始時に一度 |
| `/understand-project` | プロジェクト把握(読み取り専用)。`--quick / --area / --deep`。grasp(プロジェクトを把握した結果の控え)は前回要約と参照索引に使い、毎回現在の一次情報を確認 | セッション開始時(hook〈決まったときに自動で動く処理〉が自動促し) |
| `/stack-research` | 依存バージョン固有のアンチパターン・ベストプラクティス・脆弱性を Web 調査し doc/06 に出典付き生成。プロジェクトに実在する問題はタスク化をチェーン提案 | init 直後・依存更新後(`--update`) |
| `/create-task` | 種別判定(9 種)・影響範囲調査・図解付きのタスク設計書を解決した保存先の `進行中_*.md` に生成。`--compact` は軽微変更の記録だけを短縮し品質工程を維持、`--refactor` で対象発見型(直す対象を、コードを調べて見つけるところから始める型)のリファクタ分析(`--refactor --candidates` は発見ループ〈改善案を自動で探して、人に届ける仕組み〉の候補モード〈指摘を実装せず、`候補_` のファイルに書き出して終える動かし方〉)。`候補_` のパスを渡すと、その候補(見つけた改善案のうち、まだ採用していないもの)を `進行中_` に採用して設計する | 「〜をタスク化して」「リファクタして」 |
| `/do-task` | タスク設計書を実装(implementer〈実装を受け持つ AI〉に委託〈作業を別の AI に任せること〉)・機械検証・実動確認(実際に動かして、変更どおりに動くかを見る確認)・独立レビュー・完了処理。中断再開可。「検証だけ」も可 | 「タスクをやって」「続きをやって」 |
| `/update-doc` | プロジェクトのメモリ(AI 用に、プロジェクトの知識〈構成・規約・コマンドなど〉を残すファイル) / 権威参照ファイル / doc を実コードと同期。`--task` で完了タスク駆動の差分同期(要件タグ〈要件の状態を示す印〉の昇格〈要件の印を、実装した状態の印に上げること〉・ADR〈設計の判断を 1 件ずつ、理由とともに残す記録〉・図・索引まで) | タスク完了後の締め |
| `/ship-task` | 上の 3 工程(設計 → 実装 → doc 同期)を 1 コマンドで通し、作業ブランチ〈本流と分けて変更を進める、作業の流れ〉・実装/doc の commit〈変更を記録として保存すること〉・push〈記録した変更を、共有の置き場に送ること〉・PR〈変更を本流に取り込む前に、確かめてもらう依頼〉作成まで出す。既定は走り切り、停止条件(要件不明・品質ゲート〈書式・型・テスト・ビルドの自動の検査〉が赤・レビュー未収束〈レビューを繰り返しても、直す点が残った〉・実動確認の結果待ち など)に当たったときだけ停止。対話で PR を開く前に、取り込み先〈PR の base〉の最新を作業ブランチに取り込み、品質ゲートを流し直す(Phase 4.5。衝突したときは解いて、レビューし直す)。設計済みのタスク MD(タスクの設計書のファイル)からは `--task=<タスク MD>`(Phase 2 から)、無人ループ(人がいなくても、タスク 1 件の実装か改善の候補探しを、1 回ずつ自動で回し続ける仕組み)のイテレーション(1 回分の実行。タスク 1 件を、新しいセッションで始めから終わりまで回す)は `--task=<タスク MD> --unattended`(`--discover` が無ければ `--task` が必須。人に確かめる場面で止まらず、保留(人の判断を待つために止める)か失敗扱い(続けられないので、その場で止まる)にする)。発見ループの 1 回のイテレーションは `--discover=<発見元> --unattended`(候補の `候補_` だけを PR で届ける) | 「まるっとやって」「設計から PR まで一気に」 |
| `/discuss-spec` | テーマ単位の壁打ちで仕様を対話決定(論点分解 → 選択肢・推奨 → 合意)。決定録(決めたことを、決定・暫定・未決・却下に分けてまとめた記録)を生成して /reflect-decisions へチェーン | 「壁打ちしたい」「仕様を相談して決めたい」 |
| `/reflect-decisions` | 議事録・文字起こし・チャットログ等から決定事項を抽出し、精査(裏取り〈実際のコードやファイルを読んで確かめること〉・レビュー・確認)を経て要件定義(doc/03)・ADR(doc/04)等へ出典付きで反映。未決・宿題は /create-task へチェーン提案 | 「議事録を反映して」「決まったことを反映して」 |
| `/export-doc` | doc をクライアント提出用に PDF / xlsx / HTML へ変換。内部情報のサニタイズ(外に出す前に、見せてはいけない情報を取り除くこと)の確認・機密検査・Mermaid 図の画像化付き。doc 自体は変更しない | 「PDF にして」「エクセルで出して」 |
| `/tool-check` | ツールによる機械検査(format/lint/typecheck/test/build)一括実行 | コミット前 |
| `/data-audit` | データ境界監査(読み取り専用)。機密露出・認可欠如・IDOR(ID を書き換えるだけで、他人のデータを読み書きできてしまう欠陥)・過剰取得・DB 防御不足を 3 層(frontend / backend / database)で検査し、裏取り済み指摘を提案。承認分は /create-task へチェーン。`--candidates` は承認を待たずに `候補_` を書く発見ループの候補モード | 「データが漏れていないか調べて」「セキュリティ監査して」 |
| `/cleanup` | 作業の残り(worktree・作業用コンテナ・作業ファイル)を読み取りだけで棚卸しし、「削除してよい / 確認が必要 / 残す」に分類。承認を得てから `git worktree remove`(`--force` なし)で消す。ブランチは消さず、使用中のものは消さない | 「worktree を片付けて」「作業の残りを掃除して」 |

推奨サイクル: `/init-project`(初回。→ stack-research へチェーン)→ `/understand-project`(毎セッション hook が促し)→ `/create-task` → `/do-task` → `/update-doc --task`
一気通貫で回す場合: `/understand-project` → `/ship-task <タスク内容>`(設計 → 実装 → doc 同期 → PR。工程の中身は上の 3 スキルそのもの)。設計済みのタスク MD から回すなら `/ship-task --task=<タスク MD>`

## 導入方法

Rust 版を試す実行ファイル 3 本と、起動する入口 `bin/dev-workflow/launch.sh` を同梱しています。利用者による Rust・Cargo の導入は不要です。保存先の解決は共通入口を使い、未設定では旧 Python、`DEV_WORKFLOW_ENGINE=rust` のときだけ Rust を使います。diff スナップショット(基準からの変更をまとめるコマンド `diff-snapshot`)・実装の前後の保護・無人ループの一部も同じです。ほかの機能は旧版を使います。試し方は下の「Rust 版を試す(段階 1b)」にあります。

do-task の補助スクリプトは Python 3.10 以上・bash 4.0 以上と GNU 系ツール(Linux で標準の版のコマンド)を使います。実行前に [必要環境と確認手順](plugins/dev-workflow/skills/do-task/references/runtime-requirements.md) で PATH(コマンドを探しに行くフォルダの並びを持つ設定)上の実体を確認してください。macOS 26.6.2 / arm64 で実機検証を行いました。必要な GNU 系ツール・物理パス・Git 設定の条件と、停止直後の不在確認の注意は同文書を参照してください。ほかの macOS 版や BSD コマンド全般の互換性は保証しません。無人ループは Linux 専用です。

プラグインを入れた後と、版を上げた後の最初の起動で、使うツール(git・bash・python3 など)の版の表が出ます。足りないツールがあれば、直し方も出ます(起動は止めません)。2 回目の起動からは出ません。手で確かめるには `sh plugins/dev-workflow/hooks/tool-versions.sh` を流します。ツールと最低の版の一覧は、[必要環境と確認手順](plugins/dev-workflow/skills/do-task/references/runtime-requirements.md) の「ツールの最低の版と、確かめる時」にあります。

### A. plugin marketplace(推奨)

バージョン管理・更新配布・名前空間(名前の頭に付けて、同じ名前どうしを分ける印。`dev-workflow:skill名`)が付く公式の共有方式。

```
# Claude Code のセッション内で(どのプロジェクトからでも一度だけ)
/plugin marketplace add ~/dev/workflow                   # ローカルパス(clone 先に合わせる)
#   または
/plugin marketplace add Yuki-Maeda-valour/workflow        # GitHub 経由

# プラグインをインストール(ユーザー全体で有効化できる)
/plugin install dev-workflow@valour-workflow
```

更新の取り込み: このリポジトリ(ファイルと変更の記録をまとめて保管する場所)を更新(commit)した後、`/plugin marketplace update valour-workflow`(GitHub 経由で使っている場合は push も必要)。

### B. setup.sh(プロジェクト単位のコピー / symlink〈別の場所にあるファイルやフォルダを指す、目印のファイル〉)

プラグインを使わず、対象プロジェクトの `.claude/skills/` と `.claude/bin/dev-workflow/` に直接置く方式です。導入の最後に、使うツールの版の表を出します。

```bash
cd ~/dev/workflow
./setup.sh --link ~/dev/新プロジェクト    # symlink(この repo の更新が即反映)
./setup.sh --copy ~/dev/新プロジェクト    # コピー(プロジェクト側で独自改変する場合)
./setup.sh --global                      # ~/.claude/skills に symlink(全プロジェクト共通)
```

共通実行ファイルは、skills と同じ設定フォルダの `bin/dev-workflow/` に置きます。
`--global` では `~/.claude/bin/dev-workflow/` です。
リンク方式は同じ配布元を指します。コピー方式は実行権限を保ち、元のリポジトリのフォルダが無くても起動できます。

各導入モードと `--list` は、1 回にいずれか 1 つだけ指定します。同じモードの反復もエラーです。
`--link`・`--copy`・`--agents`・`--agents-copy` の直後には、空でないプロジェクトパスが必要です。
`-` で始まるパスは `./-project` のように `./` を付けるか、絶対パスで指定してください。
引数の不備は理由と使い方を表示し、導入先を変える前に終了値2で止まります。
`--force` はモードの前後どちらでも指定できます。

導入先が配布元の中にある場合や、上書きで配布元まで削除する配置は、変更前にエラーで止まります。
親フォルダのリンクも解決して、全 skills と `bin/dev-workflow/` を先に確認します。
`--force` なしでは、配布元と同じ内容・権限か、同じ配布元へのリンクなら残します。
異なる版が混ざる場合は、何も変えず終了 1 になります。
各 skill と `bin/dev-workflow` の末尾のリンク切れは、`--force` で置き換えられます。
親フォルダのリンク切れは、`--force` でも拒否します。
`--force` は管理対象の skills と `bin/dev-workflow/` をそろえて上書きします。他の `bin/` の中身は変えません。
`--list` は一覧だけを出します。配布元に `bin/dev-workflow/` が無い旧版では、その旨を出して skills だけを置きます。
導入中は配置を別の処理から変更しないでください。同時の差し替えを完全に防ぐものではありません。

### C. 新プロジェクトの立ち上げ(導入後)

```
/init-project            # 標準構成一式を生成(対話で応答の口調・MCP・hook まで。AGENTS.md に「応答の書き方」節を入れる。完了時に stack-research をチェーン提案)
/understand-project      # 把握(以後は hook が毎セッション自動で促す)
```

### D. 他ホスト(Codex / Cursor)で使う

SKILL.md は agentskills.io の開標準(誰でも使える、公開された決まり)で、Claude Code 以外のホスト(skill を読み込んで動かす、AI のアプリやコマンド)も同じ形式を読む。
- **可搬なのは「SKILL.md の形式」であって「置けばそのまま動く」ではない** — 本文は `.claude/` 配下の状態ファイル(作業の途中の状態を残すファイル)を前提とする記述を含み、また**ホストがサブエージェント機構を持つかどうかで実行のしかたが変わる**ため、他ホストでは §5-17 の縮退プロトコル(使える機構に合わせて、実行の段階を下げて続ける決まり)として読み替えが要る
- (**委託そのものは役割語(AI の役割の名前)+ 解決表(役割の名前を、実際に使う AI の仕組みに対応づける表)で解決する**。design §7-5・移行の状況は §7-7。解決先を持つのは今は Claude Code だけで、他ホストでは独立レビューを要する工程が完了しない(文書の規定からの帰結で、実測ではない — design §7))。

```bash
cd ~/dev/workflow
mkdir -p ~/dev/新プロジェクト                     # 配置先は事前に存在している必要がある
./setup.sh --agents ~/dev/新プロジェクト          # <パス>/.agents/skills に symlink
./setup.sh --agents-copy ~/dev/新プロジェクト     # 同じ場所にコピー(独自改変する場合)
./setup.sh --agents-global                       # ~/.agents/skills に symlink(全プロジェクト共通)
```

共通実行ファイルも `.agents/bin/dev-workflow/` へ同じ方式で置きます。
`--agents-global` では `~/.agents/bin/dev-workflow/` です。
更新と `--force` の条件は上の B と同じです。

- **読み込み先の出典(確認日 2026-09-08)**: Codex は `.agents/skills`(リポジトリ)/ `$HOME/.agents/skills`(ユーザー)/ `/etc/codex/skills`(管理者)から読み、frontmatter(ファイルの頭に置く、`---` の行で挟んだ設定の欄)は `name` + `description` が必須 —
  - [Build skills(ChatGPT/Codex 公式)](https://learn.chatgpt.com/docs/build-skills)。
  - Cursor は `.cursor/skills/` または `.agents/skills/` から読み `/skill-name` で起動 — [Cursor Agent Skills](https://www.learncursor.dev/learn/cursor-agents/cursor-agent-skills)。
  - Codex の subagents は 2026-03-14 に GA(正式に、一般向けの提供が始まること) — [解説記事](https://simonwillison.net/2026/Mar/16/codex-subagents/)
- **確認済み(2026-09-11)**: Codex / Cursor での SKILL.md の読み込み・起動(ユーザーによる実環境での確認報告。どの工程まで動いたかの記録は無い)。
- **ホスト固有記述の量**: 測定コマンドと実測値は [docs/design.md](docs/design.md) §7 に置いてある(**その語彙は `.claude/` のパス参照を含む**)。
  - **読み替えが要るかはこの値ではなくホストが実際に持つ機構で決まる**(判定手段と、段階を下げて続けるときの中身は design §5-17)。
  - 独立レビューを実施できない環境ではレビュー未完了(レビューを最後までできなかった)として扱い、完了承認・公開へ進めない
- **外部 CLI のレビュアーと implementer はオプトイン**: `--runners=<名前,...>` か profile の `features.runners`(レビュアー)/ `features.implementer`(実装。既定表〈コマンドと、その既定の起動の仕方を決めた表〉にある実装用のランナー〈レビューや実装に使う外部の AI のコマンド〉の名前)を宣言したときだけ起動する。
  - 宣言が無ければホスト内蔵(ホストに組み込みの AI)だけを使い、外部 CLI を探しに行かない(既定の挙動は従来と同じ)。
  - **implementer 側だけ明示承認が要る**(書き込み委託のため。MCP 宣言〈design §7-6〉と同じく、profile の宣言だけでは承認にしない)。
    - 一度選ぶと、利用者の設定(既定は `~/.config/dev-workflow/implementer-choice.json`)に保存し、次のセッションからは聞かない。
    - 会話で「codex で実装して」「内蔵で実装して」と言うと切り替わり、保存した既定も変わる。
    - 安全に関わる変化(起動の形・外部 CLI のリポジトリの設定・機密ファイルの集合・初めて使うリポジトリ)では聞き直す。
  - **契約の正本**(ほかが合わせる元。使えるランナー・判定順序・終了コード・機密ガード〈機密のファイルを外部の AI に見せない仕組み〉)は [external-runners.md](plugins/dev-workflow/skills/do-task/references/external-runners.md) の 1 ファイルだけで、README や design はそれを参照する
- **委託はホスト非依存に書く**: skill 本文は役割語(`researcher`〈調べものを受け持つ AI〉/ `implementer`〈実装を受け持つ AI〉/ `reviewer`〈変更を確かめる AI〉/ `checker`〈設計書を点検する AI〉)で委託を書き、どのバックエンドの何で実行するかは 1 箇所に集約する。
  - **解決の正本**(役割語の一覧・派生名の体系〈役割の名前に印を足して、同じ役割の AI を分ける付け方〉・属性軸〈AI に任せるときの条件の種類〉・解決順〈AI に任せる手段を並べる、決まった順〉・ホストでの解決・解決できないときにすること)は [delegation-map.md](plugins/dev-workflow/skills/do-task/references/delegation-map.md) の 1 ファイルだけで、README や design はそれを参照する。
  - **移行は完了している**(新規混入は `scripts/validate.py` が ERROR で止める)。
  - **語彙・検査範囲・除外集合(検査から外すファイルや skill の一覧)・到達時の実測・残る論点は [docs/design.md](docs/design.md) §7-7 が正本**
  - **役目を終えた委託先は閉じる**(閉じる = 止めて、ホストの担当の一覧から消す): もう差し戻さない(直す点を返してやり直してもらうことが無い)委託先は、各 skill が工程の区切りで閉じる。
    - 人の答えを待つ間は閉じない(閉じた委託先には送れず、同じ名前へ差し戻せなくなるため)。
    - 無人(`--unattended`)でも閉じない。`loop.sh` の 1 回分はセッションごと終わるので、委託先は残らない。`loop.sh` を使わない無人では残るが、無人の手順を増やさないため閉じない。
    - いつ閉じるかの決まりは [docs/design.md](docs/design.md) §5-17(用途 4)、閉じる手段は [delegation-map.md](plugins/dev-workflow/skills/do-task/references/delegation-map.md) の軸 11、各 skill の区切りは各 SKILL.md、実測は [docs/design.md](docs/design.md) §7-3 にある。
- **人に聞く場面もホスト非依存に書く**: skill 本文は「質問で確認する」「複数選択の質問」などと書き、ホストの質問の仕組みへの対応づけは [delegation-map.md](plugins/dev-workflow/skills/do-task/references/delegation-map.md) の §8 に置く。
  - 質問の仕組みが無いホストでは、同じ内容を文で聞く(聞き方の決まりの正本は [writing-for-people.md](plugins/dev-workflow/skills/do-task/references/writing-for-people.md) の 7 節)。
  - `AskUserQuestion`・`multiSelect`(大小を問わない)の新規混入は、`scripts/validate.py` のホスト CLI 語検査(ホストに結びつく名前を見つける検査)が ERROR で止める(語彙・検査範囲・除外は [docs/design.md](docs/design.md) §7-7-1 が正本)
- **MCP のツール接続は宣言駆動**: profile の `mcp_servers` で 1 回宣言し、`/init-project` が `.mcp.json`(Claude Code)と `.codex/config.toml`(Codex)の 2 形式を生成する。
  - **生成前に解決後の宣言を提示して明示承認を得る**(信頼モデル〈設定の出所ごとに、受け付ける値と、確認が要る条件を決めた規則〉に対する明示的な例外。`--yes` でも省略せず、応答を受け取れない実行では生成しない)。
  - **生成手順の正本**(append-only〈書き足すだけで、既にある所は書き換えない決まり〉・既存 id の判定と内容比較・退避条件・生成後の検証とロールバック)は [mcp-config-generation.md](plugins/dev-workflow/skills/init-project/references/mcp-config-generation.md) の 1 ファイルだけで、
  - README や design はそれを参照する。
  - **宣言のスキーマ**(`<id>: {command, args}`。`url` / `env` は受け付けない)は [docs/design.md](docs/design.md) §4
- **skill を 1 本だけ取り出す配置は非サポート**: skill 間の兄弟参照(skill が、同じフォルダに並ぶ別の skill のファイルを相対パスで指すこと。`../do-task/...`)が解決できず、外部ランナー等の機能が無効化される
- **`features.implementer`**: `internal`(既定)| 既定表にある実装用ランナー名。
  - 既定表外の名前は無視して報告する(`runners` と同じ信頼モデル)。
  - 宣言されていても、利用者が一度 codex を選んで承認するまでは内蔵で実行する(選択は利用者の設定に保存する。決まりは external-runners.md §12-10)。
  - 既定表エントリと skill 本文の配線(skill の手順から、外部のコマンドなどの仕組みを実際に呼ぶようにつなぐこと)は **v4.2.0 で完了**しており、宣言すれば実際に外部で実装される(判定・作業ツリー保護〈外部の AI が実装する前後で、作業中のファイルを控えて守る仕組み〉・内蔵に切り替えること・引き継ぎは上記の契約が正本)。
  - 旧値 `cursor` は既定表の名前ではない(既定表の名は `cursor-agent`)ため既定表外として扱われる。
  - レビューのベンダー横断(別の会社の AI にもレビューさせること)が目的だった場合は `features.runners` へ移行する(ベンダー横断は runners を宣言したときのみ有効)

<a id="e-rust-版を試す段階-0b"></a>

### E. Rust 版を試す(段階 1b)

`DEV_WORKFLOW_ENGINE=rust` を指定したときだけ、配布した Rust 版を起動します。
既存の Python・PyYAML・bash の要件は変わりません。
段階 1b([Issue #450](https://github.com/Yuki-Maeda-valour/workflow/issues/450))では、段階 1a の `resolve-task-dir` を配布し、対象の skill と `loop.sh` から共通入口を呼びます。

- 設定が未設定・`legacy` なら、`resolve-task-dir` は同梱の旧 Python を使います。この経路では Rust の配布物・OS の下限・ハッシュを計算するツールを検査しません。Python または旧スクリプトが無ければ終了 1 になります。
- `probe` に旧版は無いため、未設定・`legacy` では `ERROR [legacy-unavailable]` を出して終了 2 になります。入口全体の `--version`・`--help` も同じです。`resolve-task-dir --help` は選んだ実装へ渡します。
- 空文字・ほかの値は `ERROR [engine]` を出して終了 2 になります。設定を profile から読まず、Rust の失敗後に旧版を自動で実行しません。
- 試せる環境は Linux カーネル 5.6 以上の x86_64・arm64 と、macOS 11 以上の Intel・Apple Silicon です。Mac は両 CPU で動く 1 本を使います。Windows は対象外です。
- ハッシュ(SHA256。内容の違いを確かめるための値)は、Linux では `sha256sum`、Mac では `shasum -a 256` を使います。そのツールが無いときだけ `openssl dgst -sha256` を使います。
- Rust の選択で、ツールが無い・計算できない・配布物が壊れている・OS の条件を満たさない場合は、起動せず終了 1 になります。ハッシュは破損の検出用です。配布者の身元や、同じ利用者権限による検査後の差し替えを防ぐ保証はありません。

プラグイン導入では `claude plugin list --json` で実際の導入先を確認し、`installed_plugin` に入れます。
setup では `.claude` または `.agents` の設定フォルダを入れます。

```sh
installed_plugin='<実際の導入先>'
DEV_WORKFLOW_ENGINE=legacy sh "$installed_plugin/bin/dev-workflow/launch.sh" resolve-task-dir --project-root "<管理ルート>"
DEV_WORKFLOW_ENGINE=rust sh "$installed_plugin/bin/dev-workflow/launch.sh" resolve-task-dir --project-root "<管理ルート>"
DEV_WORKFLOW_ENGINE=rust sh "$installed_plugin/bin/dev-workflow/launch.sh" --version
DEV_WORKFLOW_ENGINE=rust sh "$installed_plugin/bin/dev-workflow/launch.sh" --help
DEV_WORKFLOW_ENGINE=rust sh "$installed_plugin/bin/dev-workflow/launch.sh" probe --json
DEV_WORKFLOW_ENGINE=rust sh "$installed_plugin/bin/dev-workflow/launch.sh" probe --self-sha256
```

保存先の解決は JSON を返すだけで、ディレクトリを作りません。引数・作業場所・標準入出力・終了値は選んだ実装からそのまま返します。
後半の 4 コマンドとも終了 0 になり、`probe --json` の環境・ビルド情報と、自己ハッシュが配布の記録に一致することを確かめます。
`--version` が返す内部の版は、プラグインの版とは別です。
比べる項目と詳しい条件は [必要環境と確認手順](plugins/dev-workflow/skills/do-task/references/runtime-requirements.md#rust-版を試す条件段階-1b) にあります。

試用を止めるには `unset DEV_WORKFLOW_ENGINE`、または `export DEV_WORKFLOW_ENGINE=legacy` を実行し、既存の skill を使います。
`probe` は旧版に無いので、終了 2 のままです。
壊れた配布物は、検査を省かず確認済みの一組を再導入します。
setup の更新前には上書きする管理対象を控え、元のモードに `--force` を付けて skills と `bin/dev-workflow/` を同じ版にそろえます。他の `bin/` は削除しません。
Mac の隔離属性(ダウンロードしたファイルに macOS が付ける印)で止まった場合は、属性を消して合格にしません。

D2([Issue #542](https://github.com/Yuki-Maeda-valour/workflow/issues/542))では、無人ループ `loop.sh` の、設定とスクリプトの比較(始めたときと今で、設定とスクリプトが同じかを比べる検査)と状態の観測も、`DEV_WORKFLOW_ENGINE=rust` のときだけ Rust 版を使います。

- 実行ファイルに `loop-state`・`environment-guard`・`environment-guard-held` の 3 コマンドを足しました。`loop.sh` は、起動時に配布物を共通入口と同じく検査し、照らした実行ファイルのバイト列から起動します。
- 未設定・`legacy` の `loop.sh` は、今までどおり旧 Python を使います。共通入口で 3 コマンドを呼ぶと、未設定・`legacy` では終了 2 になります。
- 空文字・ほかの値の `DEV_WORKFLOW_ENGINE` では、`loop.sh` は起動の最初に `ERROR [engine]` と終了 2 で止まります(段階 1b の版では終了 30)。
- hook・ホスト CLI の検査・SKILL.md の固定の読み込み器は、`rust` でも旧 Python のままです。必要な環境(Linux 5.6 以上・memfd から実行できること・書けるファイルの大きさの上限)は [必要環境と確認手順](plugins/dev-workflow/skills/do-task/references/runtime-requirements.md#無人ループで試す条件d2) にあります。

D3([Issue #626](https://github.com/Yuki-Maeda-valour/workflow/issues/626))では、`diff-snapshot`(基準からの変更を 1 つの Markdown にまとめるコマンド)と `implement-guard`(外部の AI に実装を任せる前後で、作業フォルダの変化を調べるコマンド)も、`DEV_WORKFLOW_ENGINE=rust` のときだけ Rust 版を使います。

- do-task と ship-task は、どちらのコマンドも共通入口 `bin/dev-workflow/launch.sh` から起動します。未設定・`legacy` では、同梱の旧版(`diff-snapshot.sh`・`implement-guard.sh`)が今までどおり動きます。
- 許可の設定で旧版の `.sh` の起動だけを許している場合は、コマンドの名前まで書いて許してください(`bash "<プラグインルート>/bin/dev-workflow/launch.sh" diff-snapshot …` と `bash "<プラグインルート>/bin/dev-workflow/launch.sh" implement-guard …`。使うコマンドの分だけ)。共通入口はほかのコマンドも起動するので、名前を省いた許し方はしないでください。
- 許可の設定で旧版の名前(`diff-snapshot.sh`・`implement-guard.sh`)を書いて止めている場合は、新しい起動に当たらなくなる見込みです(実際のホストでは未確認)。止め続けるには、同じ 2 つの形を止める規則を足してください。
- 設定していない人に変わる 7 つと、入口が無い配置の扱いは [必要環境と確認手順](plugins/dev-workflow/skills/do-task/references/runtime-requirements.md#diff-スナップショットと実装の前後の保護の起動) にあります。
- 戻すには `unset DEV_WORKFLOW_ENGINE` を実行します。途中の記録は、旧版でもそのまま使えます。

段階 1b の確認状況(2026-11-09、実装 commit `b613108953be65dc02de2491a2dbe3f9b3d0df27` 時点)は次のとおりです。

| 確認する環境と方法 | 1b の結果 |
|---|---|
| Linux x86_64 の実際のプラグイン導入先 | 確認済み。レビュー対象から作った独立した検証用 commit `4e9cf1f9442534e33e70db3da68851e220a210e2` を導入元とし、専用の `CLAUDE_CONFIG_DIR` に導入した。149 項目の内容・権限が一致し、保存先解決 15 件と試しの 4 コマンドが合格。通常の設定先は変更していない |
| ビルド元の Linux 2 種類・Mac 2 種類 | 確認済み。[Native run 42503942205](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/42503942205) の全 9 job が成功。再ビルドの一致と、署名後の同じ Mac 共通ファイルの両 CPU 実行を含む |
| 公開する最終 SHA の Native・Distribution launch・全回帰テスト | 未実施。実装時の成功と分け、公開前とマージ前に確認する |
| Mac 実機への今回のプラグイン再導入 | 未確認。下の 0b の実測を今回の確認として扱わない |
| 最低 OS の Linux 5.6・macOS 11 の実機 | 未確認。新しい OS の CI 成功だけでは確認済みとしない |

成果物の出所・ソース情報・検査手順は [段階 1b の配布と導入の検査](docs/testing.md#段階-1b-の配布と導入の検査) に記しています。

以下は段階 0b の確認記録(2026-11-08 時点)です。
0a の成果物と、0b で配布する版の導入結果は分けて扱います。
確かめた配布 commit は、Linux と自動検査が `b3aeeda`、Mac の実機が `aa3350a` です(配る 3 本は同じ。ビルド元 `e74af2d`)。

| 確認する環境と方法 | 0b の結果 |
|---|---|
| Linux x86_64 の実際のプラグイン導入先 | 確認済み。Ubuntu 22.04・カーネル 6.8・Claude Code 2.1.319 で、使い捨ての設定フォルダに導入した。導入先の入口で 4 つのコマンドが終了 0、`SHA256SUMS` が一致、未設定は終了 2。ネットワークを切っても起動した |
| Linux arm64・Mac Intel・Mac Apple Silicon の自動検査で、配布 commit の浅い clone(最新の状態だけを取る複製)から起動 | 確認済み。GitHub Actions の `Distribution launch`(run 42418929988)で、3 種類とも成功した |
| Mac Apple Silicon の実機でプラグインを導入 | 確認済み。macOS 26.6.2・Apple M1・Claude Code 2.1.319 で、使い捨ての設定フォルダに導入した(利用者の実機)。導入先の入口で 4 つのコマンドが終了 0、`SHA256SUMS` が一致、`lipo` は 2 CPU、署名の検査が合格、未設定は終了 2。隔離属性は付いておらず、消さずに起動した(出所の記録の属性 `com.apple.provenance` は付いていた)。ネットワークを禁じた状態(`sandbox-exec`)でも起動した |
| Mac Intel の実機でプラグインを導入 | 未確認。実機が無いため、自動検査での起動と分けて記録する |
| 最低 OS の Linux 5.6・macOS 11 の実機 | 未確認。新しい OS の自動検査の成功だけでは確認済みとしない |

## 無人ループ(`loop.sh`。任意・既定オフ)

メタ行(ファイルの頭で最初の `## ` の見出しより前に置く、`> **名前**: 値` の形の行) `> **無人実行**: 可` を付けた `進行中_` のタスク MD を、`/ship-task` の無人モード(人の返答を待たずに進め、人の判断が要るときは、そのタスクを保留か失敗扱いにして止める動かし方)で 1 件ずつ回す同梱スクリプト。
- 1 イテレーション = 新しいヘッドレスセッション(画面を出さず、人が操作しない形の実行)で、イテレーションごとに使い捨ての worktree(同じリポジトリを別のフォルダに取り出した作業場所)を作る(人のチェックアウト〈リポジトリを取り出して作業しているファイル一式〉には触れない。merge〈別に進めた変更を、本流に取り込むこと〉はしない)。
- **契約の正本**(引数・既定値・停止条件・終了コード・報告・限界)は [loop.md](plugins/dev-workflow/skills/ship-task/references/loop.md) の 1 ファイルだけで、README や design はそれを参照する。

```bash
# 最初とホスト CLI を更新したときに、人のシェルから 1 回: 許可の仲介(無人の実行で、操作を許すかをその場で判定する仕組み)の hook が実際に効くことを確かめ、証明を書く
bash ~/dev/workflow/plugins/dev-workflow/skills/ship-task/scripts/loop.sh \
  --repo ~/dev/対象プロジェクト --allowed-tools '<許可リスト>' --prove-host
# 人のシェルから(まず --dry-run で対象の一覧と、イテレーションで起動するコマンドを確かめる)
bash ~/dev/workflow/plugins/dev-workflow/skills/ship-task/scripts/loop.sh \
  --repo ~/dev/対象プロジェクト --allowed-tools '<許可リスト>' --dry-run
bash ~/dev/workflow/plugins/dev-workflow/skills/ship-task/scripts/loop.sh \
  --repo ~/dev/対象プロジェクト --allowed-tools '<許可リスト>'

# cron から(例: 毎晩 1 時)。cron の PATH は短いので、ホスト CLI・gh・品質ゲートのコマンドが見える PATH を書く
# (crontab の変数の行では $HOME が展開されないので、<利用者> を埋めた絶対パスで書く)
PATH=/home/<利用者>/.local/bin:/snap/bin:/usr/local/bin:/usr/bin:/bin
0 1 * * * bash $HOME/dev/workflow/plugins/dev-workflow/skills/ship-task/scripts/loop.sh --repo $HOME/dev/対象プロジェクト --allowed-tools '<許可リスト>'
```

- **起動の場所**: 人のシェルか cron(決まった時刻に、コマンドを自動で動かす仕組み)から、利用者が持つこのリポジトリの clone(リポジトリを、まるごと手元にコピーしたもの)のパスで呼ぶ。導入先のキャッシュは版ごとのパスなので、そこから呼ぶとプラグインを更新しても古い版が走る。ホストのセッションの中から起動されたと判定したら止まる
- **cron と手動の起動で環境を揃える**: `HOME`・`XDG_STATE_HOME`・`XDG_CONFIG_HOME` を同じにする。`HOME`・`XDG_STATE_HOME` が揃わないと状態ディレクトリ(`loop.sh` が実行の記録やロックを置くフォルダ)が別になり、ロックと止める印(人が消すまで無人ループを止めておくファイル)が共有されない(二重起動を防げず、止める印があっても cron の起動が進む)。`XDG_CONFIG_HOME` が揃わないと、手動で書いたホスト CLI の証明(ホストのコマンドの実行ファイルと起動の形ごとに、操作を拒む仕組みが実際に効くことを `--prove-host` で確かめた記録)が見つからず exit 20(`host-proof`)で止まる。ループ用の `CLAUDE_CONFIG_DIR` で起動するなら、cron にも同じ値を渡す(正本は loop.md §1)。PATH は上の例のように crontab(決まった時刻に動かすコマンドと、その時刻を書く設定)に書く
- **ホスト CLI の証明**: `loop.sh` は、`--prove-host` で確かめた実体(実行ファイルの中身と置き場)と起動の形(`loop.sh` が足す隔離・権限・hook のフラグ)でしかホスト CLI を起動しない(`--dry-run` も)。この版へ初めて上げたとき(証明がまだ無い)・ホスト CLI を更新したとき(自動更新を含む)・`loop.sh` の起動の形が変わる版に上げたときは、`--prove-host` を実行する(実行するまで `--dry-run` も止まる)。実行する前に、更新が正規のものかを確かめる(例: native の導入(ホスト CLI を単体の実行ファイルとして入れる導入)なら、実体が `~/.local/share/claude/versions/<版>` のファイルそのもので、その版が `--version` の値と同じこと)。`--prove-host` は実行した時点の実体を信頼する。`--allow-classifier` の形は、分類器(操作を自動で許すかを AI が判定する仕組み)が許可の仲介(無人の実行で、操作を許すかをその場で判定する仕組み)を通さずに書き込みを許した(Claude Code 2.1.289 の実測)ため証明を書けず、今は起動しない。証明は署名ではない(正本は loop.md §2 の 12・§10)
- **skill・plugin の allowed-tools**: 有効な plugin・利用者の skill と command の `allowed-tools` が許可リスト(無人の実行で、使ってよいツールやコマンドと、その範囲を決めた一覧)より広いと、起動時に止まる(`--dry-run` も)。その plugin・skill を無効にするか、ループ用の設定ディレクトリ(`CLAUDE_CONFIG_DIR`)で起動する。許可リストより広いだけの規則なら、同じ規則を許可リストに足してもよい(人が決める。Bash の全体・解釈できない形などは足しても止まる。正本は loop.md §4)
- **導入済みの版との関係**: `loop.sh` は自分が置かれたプラグイン(clone)をイテレーションのセッションに渡す。導入済みの `dev-workflow` が有効で版が違えば、起動時に止まる(導入済みを更新するか、無効にする)。同じ版なら中身が同じとみなす
- **許可リスト**: 全許可のモードは使わない。
  - 許可リストはホストの利用者設定か `--allowed-tools` で渡し(profile では受け付けない)、コマンド単位で列挙する(git・gh・python3・bash・判定と照合〈照らし合わせて確かめること。test・echo・sha256sum〉・読み取り系・品質ゲートのコマンドなど)。
  - 許可リストは誤操作を減らす仕組みで、隔離ではない。
  - 実走で使った値は [docs/design.md](docs/design.md) §7-3 に記録する
- **自動メモリ**(会話で知ったことを、ホストが自動で覚えておく仕組み): 実装・発見とも、`loop.sh` が起動した CLI の自動メモリを無効化する環境変数を強制する。利用者設定や既存の自動メモリは変更しない。任意のファイル書き込みを防ぐものではない。保証範囲と実機確認の残りは [loop.md](plugins/dev-workflow/skills/ship-task/references/loop.md) §4・§8・§10。
- **許可の仲介**(無人の実行で、操作を許すかをその場で判定する仕組み): 保護パス(ホストが、そこへ直接書き込む操作を、許可の設定があっても通さずに確認に回す場所。`.claude/` など)への書き込みは確認に回って拒否になるので、`loop.sh` が渡す hook が、イテレーションの中の状態ファイル(`.claude/reviews/` など)への書き込みだけを通す。
  - hook が Bash のコマンドを照合する許可リストも、`--allowed-tools` か利用者の設定(`permissions.allow`)から作るので、許可リストはこのどちらかに置く。
  - hook を無効にする設定(`disableAllHooks`・管理者設定の `allowManagedHooksOnly`)があると、`loop.sh` は起動しない
- **Linux 専用・bash 4.4 以上**: `setsid`・`flock`・`/proc` と `inherit_errexit` を使う。OS → bash の版 → 初期化の順に検査し、非対応環境は `--help` より先に止まる
- **状態ファイルの ignore**: 状態ファイル 3 つ(`.claude/reviews/`・`.claude/grasp.md`・`.claude/.understand-project-done`)を ignore(`.gitignore` を使い、まだ記録していないファイルを Git の追加の対象から外すこと)し(追跡〈Git が、変更を記録する対象にしていること〉していれば `git rm --cached` で外し)、commit しておく(init-project の gitignore の断片)。
  - 無いと起動時に止まる(`--dry-run` も exit 20。正本は loop.md §3 の 2a)
- **origin の URL**: origin(既定の名前 `origin` で登録した、共有の置き場)があれば、fetch(共有の置き場から、変更を取ってくること)と push の URL をそれぞれ 1 つにして同じリポジトリに揃え、`remote.origin.vcs` を置かない。満たさなければ起動時に止まる(`--dry-run` も exit 20。両モード)。
  - origin が無ければ起動し、イテレーションは push しない(実装モード〈タスクを 1 件ずつ実装する、無人ループの既定の動かし方〉で PR まで進むイテレーションと、発見モード〈無人ループで、実装の代わりに改善の候補を探す動かし方〉で候補があるイテレーションの結末〈終わり方〉は `縮退`〈作業と commit はできたが、PR を開けなかった〉)。
  - 正本は loop.md §2 の「origin の URL の検査」
- 結果(イテレーションごとの結末・残った worktree・人の次の手順)は朝の報告(`loop.sh` が実行ごとに書く、結果のまとめ)に出る。停止条件・報告の場所・保留のタスクを再び回す手順は loop.md
- **発見モード**(`--discover`。既定オフ): 発見元(改善の候補を見つける skill。`/data-audit`・`/create-task --refactor` の分析)の候補モードを、イテレーションごとに 1 つずつ回し、指摘を `候補_` のタスク MD にして、1 晩・1 発見元ごとに PR を 1 本開く。
  - 実装はしない(`進行中_` を機械が作らない)。
  - 人は要らない候補に見送りの行(その候補を採らず、同じ指摘をもう出さないための行)を足すか消してから merge し、採用するものを `/create-task <候補_ のパス>` に通す。
  - data-audit の候補は、origin の push 先が非公開と確かめられたときだけ PR にする。
  - 前提(状態ファイルの ignore と origin の URL は上の項目)と手順の正本は loop.md の「発見モード」と [discover-mode.md](plugins/dev-workflow/skills/ship-task/references/discover-mode.md)
  ```bash
  bash ~/dev/workflow/plugins/dev-workflow/skills/ship-task/scripts/loop.sh \
    --repo ~/dev/対象プロジェクト --allowed-tools '<許可リスト>' --discover --dry-run
  ```

## 既存プロジェクトとの共存・移行

- 既存プロジェクトの同名 skill(`.claude/skills/` 配下)はプロジェクト版が優先される。プラグイン版は `dev-workflow:名前` の名前空間で常に呼べる
- 旧来の独自 skills から移行する場合は旧 skill を削除し、プロジェクト固有の内容(パス・コマンド・地雷〈知らずに触ると失敗しやすい所〉)は `.claude/project-profile.yml` と doc/05 の「引き継ぎ・地雷」へ移す。書き方は [docs/design.md §4](docs/design.md)
- **v4.3.0 への移行**: profile の `source_of_truth: claude-md` は `agents-md` に置換する(置換しないと skill が停止する)。
  - 標準構成が `AGENTS.md` のみになった — `@AGENTS.md` を import する `CLAUDE.md` を持つ既存の構成(互換形)は引き続き正常で、`/init-project` の再実行で完成形(`AGENTS.md` だけを置く、標準の形)への移行を提案する

## このリポジトリへの還元

各プロジェクトで skill を改善したら、固有部分を profile / 動的検出(実行時に、ファイルなどからプロジェクトの事実を調べること)に置き換えて `plugins/dev-workflow/` に反映 → バージョンを上げて commit → 各プロジェクトで更新を取得。詳細は [docs/design.md §8](docs/design.md)。

このリポジトリ自身では作業記録を GitHub Issue に残し、ローカルのタスク成果物を新設しない。これは配布スキルの task ファイル方式には影響しない。

## Rust の開発(段階 0a)

- 開発用ソースは `native/`、CI(変更を送るたびに自動で検査する仕組み)は `.github/workflows/native.yml` にあります。Rust `1.99.1` の導入と外部のビルド先は [docs/testing.md](docs/testing.md#rust-の開発と検査段階-0a)、必須コマンドは [AGENTS.md](AGENTS.md#rust-の検査段階-0a) にあります。
- CI は Linux x86_64・Linux arm64・Mac Intel・Mac Apple Silicon の 4 種類で検査します。Linux 2 本と、Mac の両 CPU で動く 1 本を成果物にします。2 回のビルドの比較、入力の記録、旧版と Rust 版を比べるテストの補助は [docs/testing.md](docs/testing.md) に記しています。
- 段階 0a では開発用の土台を作りました。段階 0b では、そのビルド手順で作った 3 本と入口 `bin/dev-workflow/launch.sh` を同梱しています。設定値と試し方は上の「Rust 版を試す(段階 1b)」にあります。
- 段階 1a(#448)では、ソースに `resolve-task-dir` と旧版との比較を追加しました。比較は Python 3.10 系と通常利用者で実行します。CI の比較用 Python は 3.10.11 です。条件と、権限・非 UTF-8 出力による旧版との差は [検査手順](docs/testing.md#タスク保存先の比較段階-1a)にあります。
- 段階 1b(#450)では、新コマンドを配布し、対象の skill と `loop.sh` を共通入口へつなぎました。公開する最終 SHA の検査とマージは未完了です。段階 2 以降の実装には着手していません。
- 切り替えを profile から読まず、自動で旧版へ戻しません。製品の実行ファイル指定用の環境変数は作りません。実装と配布を分ける決定、今後使う YAML・OS の部品の候補は [docs/design.md](docs/design.md#rust-移行の実装と配布2026-11-08-決定) にあります。

## 検証

検証コマンドの一覧は [AGENTS.md](AGENTS.md) の検証節にあります。同じ一覧を 2 か所に置くと同期漏れが起きるため、このリポジトリでは `AGENTS.md` の 1 か所だけが持ちます。

YAML構文の検証と、言葉の検査で Markdown を解釈する処理には、[requirements-dev.txt](requirements-dev.txt) の開発依存(PyYAML・markdown-it-py)が必要です。未導入や読み込みの失敗では検証を停止します。全回帰テスト(回帰テストをすべて流すこと)の環境条件と、`validate.py`(規約どおりかを検査するスクリプト)単体を新しい環境で確かめる手順は [AGENTS.mdの検証節](AGENTS.md#検証実装終了時に必ず実行) に従ってください。

シェルの回帰テスト一式の必要環境は Linux と GNU 系ツールです。GNU コマンドの不足を確認する回帰テストも含みます。詳細は [必要環境と確認手順](plugins/dev-workflow/skills/do-task/references/runtime-requirements.md) を参照してください。

ホスト固有の検証コマンドは各ホストの指示ファイルにあります — Claude Code なら [.claude/rules/claude-code.md](.claude/rules/claude-code.md) です。

`validate.py` は環境変数 `WORKFLOW_PROJECT_NAMES` に名前の一覧(カンマ区切り)を渡したときだけ、その名前の混入を検査します(**未設定なら検査しません**。検査の結果が渡した値だけで決まるようにするためで、実行環境のディレクトリは読みません)。
- `base` など、`validate.py` の一般語除外集合(ふつうの語と重なるので、プロジェクト名の検査から外す名前の一覧)に含まれる名前は渡しても対象外です。
- 回帰テスト(動きを自動で確かめるプログラム)はリポジトリのコピーと一時ホーム(テストの間だけ使う、仮のホームフォルダ)を使い、各検査について「わざと壊したコピーで ERROR(行の長さの検査は WARN)になる」「正しいコピーでは出ない」の両方向を確認します。
