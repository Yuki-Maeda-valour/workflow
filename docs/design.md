# dev-workflow 設計書

このリポジトリの skills 集がどう設計されているか、skill を追加・改修するときに必ず守る規約は何かを定義する。複数の実プロジェクトで実証されたベスト要素を統合したものが本 skills 集である。

## 1. 目的

- どのプロジェクトでも(技術スタック・リポジトリ構成を問わず)使える汎用ワークフロー skills を 1 か所で管理する
- 新プロジェクト開始時に `/plugin marketplace add` 一発で全 skills を導入できるようにする
- 各プロジェクトで育った改善をここに還元し、全プロジェクトへ配布する

do-task / ship-task の新しい開始では、対象タスク本文の採用と対象 Git 操作より前に、外部実装の保護記録らしい候補を有限に列挙する。記録の外の所属の印(take が書く、パスと番号だけのファイル)で、別のプロジェクトの記録と確かめられた候補では止めない。それ以外の候補があれば停止し、全件を人が具体的に確認した同じ一覧だけで続行する(全件が無関係なら実体の確認値、関連する記録があるか重なりのある候補があれば一覧の確認値で照合する。#291)。Python 3.10 以上と必要な POSIX 機能が無い場合も停止する。詳細の唯一の正本は [external-runners.md](../plugins/dev-workflow/skills/do-task/references/external-runners.md) §12-9。候補内部・保持hashを読み直さず、比較・復元・削除・プロセス停止を自動実行しない。印の真正性や子孫の停止を証明せず、候補なし・別プロジェクトの記録だけ・一覧一致も安全証明ではない。

内蔵 implementer が Git の状態を読むときは、do-task の専用読取り入口で、承認済み filter の無効化設定・物理 root・承認値を束ねて渡す。入口は5種類の読取りだけを扱い、毎回の事前検査、無効化の実効値、委託元から渡された照合値を確認する。品質コマンド内の Git、利用者環境全体、未停止プロセス、外部実装の比較不能からの復帰はこの責務に含めない。

## 2. コアサイクルと skills 責務マップ

```
/init-project(初回のみ: 標準構成を生成)──チェーン提案──→ /stack-research
      │                                    (依存バージョン固有の調査 → doc/06。
      ▼                                     実在する問題はタスク化をチェーン提案──→ /create-task)
/understand-project ──→ /create-task ──→ /do-task ──→ /update-doc --task ──→ PR
 (把握。grasp は参照索引、  (種別判定+設計書生成。   (implementer 委託+機械検証   (完了タスク駆動の差分同期。
  毎セッション hook が促し)   --refactor = リファクタ分析)  +実動確認+独立レビュー)     タグ昇格・ADR・図・索引)
                             └──────────────── /ship-task(一気通貫)────────────────┘
                              薄いオーケストレーター。上の 3 工程を順に実行し、作業ブランチ作成・
                              実装 commit・doc commit・push・PR 作成まで出す。既定は走り切り、
                              停止条件(要件不明の残存・品質ゲート赤・スコープ縮小・レビュー未収束・
                              実動確認の結果待ち など)に当たったときだけ停止する

品質系(任意の時点): /tool-check = ツールによる機械検査(チェック 3 階層の 1+2。第 3 層の実動確認は do-task)
                    /data-audit = データ境界監査(機密露出・認可欠如・過剰取得を 3 層で検査、裏取り済み指摘を提案)
                    (承認された指摘はタスク化をチェーン提案──→ /create-task)
入力系(任意の時点): /discuss-spec = テーマ単位の壁打ちで仕様を決め、決定録を生成(doc は書かない)──チェーン──→
                    /reflect-decisions = 原資料(議事録・文字起こし・チャットログ・資料・壁打ち決定録)から
                    決定事項を抽出 → 精査(裏取り・レビュー・確認)→ doc/(01/03/04/05/07)へ出典付き反映
                    (update-doc が「実コード→doc」なのに対しこちらは「人の決定→doc」。
                     実装が必要な決定・宿題は /create-task へチェーン提案)
整理系(任意の時点): /cleanup = 作業の残り(worktree・作業用コンテナ・作業ファイル)を読み取りで棚卸しし、
                    分類 → 承認 → `git worktree remove` で片付ける(方針は §5-26)
出力系(任意の時点): /export-doc = doc/ をクライアント提出用に PDF / xlsx / HTML へ変換
                    (サニタイズ確認+機密検査。doc/ は不変。変換ツールは動的検出し、無ければ代わりの手段に切り替える)
無人運用(任意・既定オフ): loop.sh = 人のシェル / cron から起動する同梱スクリプト(skill ではない)。
                    明示した 進行中_ を 1 イテレーション = 新しいヘッドレスセッションで /ship-task(無人モード)に通す。
                    発見モード(--discover)は、発見元(/data-audit・/create-task --refactor の分析)の候補モードを
                    イテレーションごとに 1 つずつ回し、候補_ だけを PR で届ける(採用は人が /create-task <候補_> に通す)
```

| skill | 責務 | 読む | 書く |
|---|---|---|---|
| init-project | 標準構成(権威参照ファイル(AGENTS.md)/ doc/ / task_dir / profile)+ MCP セットアップ(opt)の生成 | 対象プロジェクト全体 | AGENTS.md, doc/, task_dir, .claude/, .mcp.json, .codex/config.toml, `.gitignore`(既存に無い行の追記), `README.md`(新規プロジェクトで無いときだけ)(`CLAUDE.md` は生成しない。既存の `CLAUDE.md` の扱いは §7-4) |
| understand-project | プロジェクト把握。読み取り専用(grasp は参照索引) | profile, 権威参照ファイル, メモリ / doc, コード | .claude/grasp.md(前回要約・参照索引のみ) |
| create-task | 種別判定・影響範囲調査済みのタスク設計書生成(--refactor = 対象発見型リファクタ分析。`--refactor --candidates` = 無人でも回る候補モード。`候補_` のパスを渡すと採用の経路) | コード全域 | 解決した task_dir の進行中_*.md のみ(候補モードでは新しい `候補_*.md` だけ。採用では `候補_` → `進行中_` の `git mv`〈stage だけ〉と書き直し) |
| ship-task | create-task → do-task → update-doc --task を通しで実行し、ブランチ・commit・push・PR まで出す薄いオーケストレーター(工程の中身は持たない)。`--discover` = 発見元の候補モードを回して `候補_` を PR で届ける無人専用の入口 | 各工程の成果物 | 3 工程の書き込み+ git ブランチ / commit / PR(`--discover` では `候補_` だけの 1 commit と PR) |
| do-task | タスク実装(委託)〜機械検証・実動確認〜独立レビュー〜完了処理。検証のみモード可 | task MD, コード | ソースコード, task MD |
| update-doc | メモリ / 権威参照ファイル / doc/ の実コード同期(--task = 完了タスク駆動。タグ昇格・ADR・索引) | コード全域, 完了タスク MD | メモリ, 権威参照ファイル, doc/(索引含む) |
| tool-check | ツールによる機械検査(format/lint/typecheck/test/build)一括実行 | package.json 等 | 自動修正のみ |
| stack-research | 依存の実バージョンに固有の注意点・ベストプラクティス・脆弱性の Web 調査とノート生成 | マニフェスト, lockfile, Web | doc/06_stack-notes.md, doc/README.md |
| data-audit | サーバー境界を越えるデータの監査(機密露出・認可欠如・IDOR・過剰取得・DB 防御)。読み取り専用で裏取り済み指摘を提案し、承認分を /create-task へチェーン(`--candidates` = 承認を待たずに `候補_` を書く候補モード) | コード全域, スキーマ, profile, doc/06 | .claude/reviews/(レポートのみ。候補モードでは task_dir の新しい `候補_*.md` も) |
| reflect-decisions | 議事録・文字起こし・チャットログ等の原資料から決定事項を抽出し、精査(原文裏取り・レビュー・ユーザー確認)を経て doc/ へ出典付きで反映(決定と未決をはっきり分ける・矛盾は対比確認)。未決・宿題はタスク化候補として報告 | 原資料, doc/, profile | doc/ 01・03〜05・07(02・06 は対象外), doc/README.md(索引) |
| discuss-spec | テーマ単位の壁打ちでユーザーと仕様を決める(論点分解 → 選択肢・推奨提示 → 1 論点ずつ合意)。結論を決定 / 暫定 / 未決 / 却下にはっきり分けた決定録を生成し /reflect-decisions へチェーン | doc/, 実装コード, profile | 決定録(doc/minutes/ 等)のみ。doc/ は書かない |
| export-doc | doc/ をクライアント提出用に PDF / xlsx / HTML へ変換。サニタイズ確認(地雷・管理タグ・内部記述)+機密検査+ Mermaid 画像化。ツールは動的検出し、無ければ代わりの手段に切り替える | doc/, profile | export/(出力のみ。doc/ は不変) |
| cleanup | 作業の残り(worktree・作業用コンテナ・作業ファイル)の棚卸しと片付け。読み取りで集め、「削除してよい / 確認が必要 / 残す」に分類し、承認を得て `git worktree remove`(`--force` なし)で消す。ブランチは消さない | `git worktree list`, コンテナ一覧, プロセスの作業ディレクトリ, 作業ファイル | 承認を得た worktree・コンテナ・ボリューム・作業ファイルの削除と、`git worktree prune` のみ |

「書く」は各 skill の成果物。他の skill が工程の副産物として書く `.claude/` の状態ファイル(create-task などによる把握キャッシュ `grasp.md` の更新、update-doc などによる削除、`.claude/reviews/` の記録)は §5-18 の規律のもとで書き、この列には載せない(`grasp.md` を成果物とする understand-project と、レポートを成果物とする data-audit は載せる)

### 無人ループ(loop.sh。[決定録 2026-09-23](minutes/2026-09-23_壁打ち_ループエンジニアリング.md))

外側の while を skill にせず、同梱スクリプト `loop.sh` が回す(while を skill にすると 1 つのセッションの中で回り、「1 イテレーション = 新しい文脈」が崩れる)。skill の数と責務は変えない。ship-task の入口 `--task=<タスク MD>` と無人モード `--unattended`・完了条件の改竄ガードは #67 で実装した(無人モードの正本は [`ship-task/references/unattended-mode.md`](../plugins/dev-workflow/skills/ship-task/references/unattended-mode.md))。外側の while の `loop.sh`(ブレーカー・selftest を含む)は #68 で実装した(契約の正本は [`ship-task/references/loop.md`](../plugins/dev-workflow/skills/ship-task/references/loop.md))。発見ループ(`loop.sh --discover`・ship-task の `--discover`・発見元の候補モード)は #69 で実装した(正本は [`ship-task/references/discover-mode.md`](../plugins/dev-workflow/skills/ship-task/references/discover-mode.md) と [`create-task/references/candidate-mode.md`](../plugins/dev-workflow/skills/create-task/references/candidate-mode.md))。

- **本文ダイジェストの構造検査**: 末尾まで閉じないコードフェンスは、追加修正記録の節の内外を問わず算出不能にする。記録節に置いた未閉鎖フェンスが後続本文を除外範囲へ取り込む経路(#107 H9)を、正常なダイジェストを返す前に拒否する。
  - フェンスの外で、半角スペース 4 個以上かタブを含む字下げの直後に、同じバッククォートかチルダが 3 個以上続く行も算出不能にする([#168](https://github.com/Yuki-Maeda-valour/workflow/issues/168)、#107 H10)。閉鎖の有無にかかわらず、記録節を除外する前に検査する。対応外の字下げの内側で、空行やチェック状態の変更を見逃す経路を防ぐ。
  - 正常な半角スペース 0〜3 個の囲みの計算値と、囲みの中の字下げ文字列は保つ。既知キー収集・候補検証の既定動作も保つ。Markdown 全体の解析は行わない。フェンスの判定・除外・正規化と期待出力の書き方の正本は [task-template.md の記法の規約](../plugins/dev-workflow/skills/create-task/references/task-template.md)。
- **人の linked worktree の設定(H20)**: `loop.sh` は `--repo` の管理ディレクトリを物理パスで固定し、その下の `config.worktree` を不在も含めて控える。通常・シグナル終了・中断後の再起動で追加・削除・値変更・項目の並べ替えを検出する。`extensions.worktreeConfig` により親がそのイテレーションの新しい管理領域へ複製する設定は、保持した親と正確な管理パスに結び付くときだけ許し、親が正常に削除した当該設定だけを次のイテレーションの保持集合から外す。未知の設定・link・別 worktree は許さない。中断後の起動元変更と、比較元を持たない旧状態は停止する。中断の無い実行間の差分は従来どおり報告して続ける。利用者の設定は自動復元・削除しない。起動元変更・旧状態の扱いと保証範囲の正本は [loop.md §4・§10](../plugins/dev-workflow/skills/ship-task/references/loop.md)。設計・検証記録は [Issue #167](https://github.com/Yuki-Maeda-valour/workflow/issues/167)。
- **無人ループの状態観察(H16〜H19)**: `loop.sh` は共有の全 ref と未解決 symref、各 linked worktree の private `HEAD`/`refs/`、全既存 worktree の index・ファイル木・実効 Git 設定と include origin、共有管理領域の hooks と info の入力を、有界の no-follow 観察で比較する。Git の出力とディレクトリ名も保持前に同じ観察予算を消費する。通常ファイルは内容 hash、機密 path は本文を開かない metadata-only とし、worktree path ごとに開始時からの `secret_paths` glob と現在の glob の和を保持する。正常完走の間に人の worktree が移動したときはその Git 管理ディレクトリで同じ和を引き継ぎ、イテレーションの途中の人の worktree 追加・移動は本文観察前に止めるため、後の profile 縮小・削除で本文 hash へ戻さない。機密 symlink の作業ツリー外 target を変えた場合だけは link 自体が不変なら検出しない。この限界を隠さず、機密を別の保護領域に置く。include は実効設定の target を Git が follow する呼出しより先に保持済み graph を各 worktree 文脈で no-follow 再検査し、worktree の `.git` と admin の `commondir` を保持した共有管理パスへ照合する。全保持 origin とcommon・各 worktreeの `config.worktree`・利用者/system候補rootの不在を含む候補集合をGit無しの第1段階で完全一致させる。system の既定候補は初回に同じ Git の `git var GIT_CONFIG_SYSTEM` が返す実パスを保持し、取得不能ならイテレーションを始めず `GIT_CONFIG_SYSTEM` の実パス明示を求める。存在する候補は構造・metadata・digestを照合し不在候補の新設は本文を開かず停止する。第2段階の `--file --no-includes` parser は repository 外で利用者/system config を外して保持 fd だけを読む。`onbranch` は保持 HEAD と共通 ref の symbolic-ref 連鎖から得た最終 branch の隔離 Git dir、`hasconfig` は保持 remote URL と repository 外の marker により Git 自身に評価させ、条件評価の起動時に未検査 target を読ませない。有効な到達先の欠落・特殊ファイルは実効設定を読む前に停止し、leaf symlink は開始時に link 字面と target 実体を記録して通常構成を維持する。イテレーションの中では link 差替え・新しい include origin・保持済み origin の内容変更を target 本文より先に停止し、正常完走した別実行の新しい基準で同一 target の内容変化を hash 差分として記録する。同 inode の origin でも字面と親 directory 文脈を保持し、同じ組の再帰だけを循環として止める。無効な条件付き include の欠落は通常設定として保持する。状態 JSON の旧形式・特殊ファイル・読取不能・上限超過は補完せず停止する。人の checkout 内の停止ファイルは、開始時に保持した exact path が不在から空の通常ファイルになり、必要な新規親 directory がその leaf だけへ続く場合に限り許す。既定・利用者指定を問わず、既存 file の変更・nonempty・link・特殊型・親差替え・sibling・他 worktree の同名 path は差分のままにする。そのイテレーションだけの worktree/ref/clean index の遷移は厳密な OID と path の照合で扱い、保持した exact ref に反する発見のイテレーションは判定より前に止め、既に公開済みかを人が確認するまで新しい Git 通信や PR の雛形を出さない。detached commit は判定へ渡して失敗として残す。書き込んだ者は識別しない。イテレーションの検証済み after-state は生バイトと hash を保持し、親が実際に削除した exact own worktree の `worktrees`・`worktree_contents`・`worktree_configs`・`secret_patterns` の四集合だけを派生した期待状態と最終観察を self-ref 例外なしで厳密に比べる。最終観察まで持続した変更は新基準へ昇格せず、保持・派生・観察の hash 変化も停止する。最終観察後から atomic 昇格までの同一権限の競合は完全には検出しない。通常のイテレーションは own worktree 削除前から、最終比較・昇格・`inflight` 削除・active 状態解除までを狭い完了区間にし、TERM/HUP/INT は成功または保全済み失敗の後に配達する。既知の graph 外の利用者・host・shell 設定やリポジトリ外ファイルは観察しない。契約・上限と詳細な保証範囲は [loop.md §4](../plugins/dev-workflow/skills/ship-task/references/loop.md#4-1-回のイテレーション) を正本とする。設計・検証記録は [Issue #191](https://github.com/Yuki-Maeda-valour/workflow/issues/191)。
- **起動前の状態束縛(H16〜H19)**: `loop.sh` は最初の通常 Git・設定読取より先に、入力 repo の絶対 path、`.git`、admin/common と状態ディレクトリの対応を Git 無し・nofollow・有界に検査する。cold 検査と状態配置が安全に通った後だけ、その path の sha256 名を持つ `STATE_BASE/.repo-bind-*.json` を排他的に作り、再開では比較専用に使う。物理 TOP は別に保持し、symlink の別名は別の binding キーになる。binding の値から任意 path をたどらず、現在の `.git`/`commondir` の差替えで別の state を選ぶ操作、未知の marker と旧形式の中断情報は Git 前に exit 20 として `inflight`/`stop-mark` を保全する。拒否後の終了報告と選定 worktree の片付けも Git を再実行しない。no-follow は管理入口・配置の差替えを検出するもので、整合した state 内容の真正性は保証しない。#192 は未信頼の `inflight` を環境 bootstrap 前に拒否する。通常完走後の状態昇格を保存前に再観測しても、未信頼の `inflight` を安全に再開する保証は単体では得られず、この拒否規則との統合後にだけ成立する。`inflight` が残る拒否は、印だけを消さず、人がイテレーションのプロセス・中断記録・差分を確認して片付ける。設定の通常実行間の診断は key/value を出さず hash と構造だけを示す。正常な reinit・管理ディレクトリ移転は、旧 state を人が確認した後の明示的な binding 再作成で扱う。別 repo の binding は無関係な起動を止めない。同じ利用者権限で binding と全状態を同時に改竄・削除することは防げないため、成立条件・影響・検出範囲・運用を実測とともに示し、完全隔離を主張しない。正本は [loop.md §2・§4](../plugins/dev-workflow/skills/ship-task/references/loop.md)。
- **SSH のホスト鍵検証(H44)**: `origin-repo.py` は、ホスト名・ポートに加え、鍵検証と保存先・照合名・ローカルの接続先の検証省略を確認する。検証を外す構成と、判定に必要な情報の欠落・取得失敗では `repo: null` と理由を返す。通常の SSH・HTTPS の返却形式は維持する。判定表と、実際の鍵内容や保存成功を検査しない限界の正本は [discover-mode.md §3・§10](../plugins/dev-workflow/skills/ship-task/references/discover-mode.md)。設計・検証記録は [Issue #161](https://github.com/Yuki-Maeda-valour/workflow/issues/161)。
- **発見の push-only 縮退(H6・H39)**: 発見モードは、origin が一意で fetch/push が同じ送信先なら、PR の作成先を読めない場合も保持した完全 SHA だけを送信する。開始時の effective push URL は本文を出さず SHA-256 として保持し、helper は直前の origin・設定・URL digest を照合する。URLをargvへ再入力せず origin 名へ exact refspec を送り、送信後は同じ送信経路への dry-run で remote SHA を確かめ、push-only では gh を呼ばない。URL変更・複数URL・照合不能は停止する。通常の repo 固定 PR 経路、対話追跡、無人 no-u は保つ。手順と限界の正本は [discover-mode.md §8](../plugins/dev-workflow/skills/ship-task/references/discover-mode.md#8-commitpushpr)。
- **本文ダイジェストのパス入力**: 通常ファイル以外は、終了コード 1・stdout は空・理由は stderr で速やかに拒否する([#150](https://github.com/Yuki-Maeda-valour/workflow/issues/150)、#107 H11)。事前の種類検査だけでなく、待機しない方法で開いた実体を再検査し、同じ実体から読む。検査後の FIFO 差し替えで書き手を待つ経路を防ぐ。通常ファイルへのリンク・stdin のパイプ入力・正常入力の計算値は維持する。契約と保証範囲の正本は [task-template.md の記法の規約](../plugins/dev-workflow/skills/create-task/references/task-template.md)。
- **無人の起動引数と子孫の監督(H21・H29)**: `host-argv.py` は既定と上書きの引数を閉じた許可表で検査する。通常の model・effort・予算・回数・name・verbose を保ち、短い別名・束ね書き・未知・重複を拒否する。H28 の値消費防止もこの表で維持する。引数検査は認証・PyYAML・plugin 走査を行わない。`loop-supervisor.py` は Linux subreaper で孤児を引き取り、親 PID・開始時刻・pidfd を照合して子孫を回収する。親 loop の停止対象も同じ実体照合を行う。環境消去・別セッション・non-dumpable に依存せず、waitpid で不在を確認したときだけ判定へ進む。監督の KILL・読取不能・期限超過は未確認として記録を残す。保存された途中の PID は signal や削除の根拠にしない。同 UID が保持値や実行物まで攻撃できる限界と必要な隔離は [loop.md](../plugins/dev-workflow/skills/ship-task/references/loop.md) を正本とする。設計・検証は [Issue #204](https://github.com/Yuki-Maeda-valour/workflow/issues/204)。実ホストの権限確認(H31・H34)は次の項(#193)で扱う。
- **無人ループの本文と、`loop.sh` が起動した CLI の出力の解析**: タスクのメタ情報と保留行を読む処理は `loop-task-text.py` に分ける。起動した CLI が書いた出力(イテレーションの結果の JSON・許可の仲介の記録・`origin-repo.py` の出力)を読む処理は `loop-child-output.py` に分ける。親は開始時の信頼コピーから、どちらの解析コードも保持し、有効プラグインの一覧を取り込んだコピーへ移る際にも同じ解析コードであることを確かめる。解析の入出力と起動環境は維持する。保持・停止条件の正本は [loop.md §4](../plugins/dev-workflow/skills/ship-task/references/loop.md#4-1-回のイテレーション)。設計と検証は [Issue #265](https://github.com/Yuki-Maeda-valour/workflow/issues/265)(本文解析)と [Issue #354](https://github.com/Yuki-Maeda-valour/workflow/issues/354)(起動した CLI の出力の解析)。
- **ホスト CLI の証明と追加定義の検査(H31・H34・H46・H47)**: `loop.sh` はホスト CLI の実体を起動前に控え、以後はその実体だけを起動する。最初の補助 CLI より前に、利用者・Linux 管理側・配布コピーの定義と設定を検査する。有効 plugin の一覧が得られた後は、導入先と選択された marketplace 項目も控え、セッション前に検査し直す。CLI・保持した全設定 source・追加定義の許可規則は共通の判定を通し、Read/Grep/Glob/Write/Edit/NotebookEdit/旧 MultiEdit の道具名だけの allow と、その全体指定に相当する `Tool(*)`、空括弧や既知の入力欄を照合する曖昧な形を拒否する。親と追加定義が同じ規則でも免除しない。権限追加の規則に加え、hook・mod・agent の設定と MCP の参照を調べる。plugin の空でない hook は拒否するが、dev-workflow 自身の決まった字面の `hooks/hooks.json`(使う道具の版の確かめ。#431)だけは、`loop.sh` 自身のプラグインと `hooks/` の中身が同じときに通す(条件の正本は loop.md §4)。導入元の一覧(marketplace)の項目から作る仮の `plugin.json` は、「本物の `plugin.json` がちょうど 1 つ」の数に入れず、名前だけ同じ条件を求める。同梱 skill と同期を止める設定を、許可の仲介の hook に合成する。既知の組込み名は同名の外部定義の解決結果を見て止める。証明は実体・起動の形・定義と固定設定の要約・名前解決の版・許可判定版・CLI と source 別の allow の要約に結び付け、Write の拒否と初期応答の公開 skill 名の一致を確かめてから書く。起動時と各イテレーションの直前に照合し、旧形式や変更後の証明は使わない。同一内容の配布コピーの置き場だけが変わる場合は再取得を求めない。証明は署名でも毎セッションの保証でもない。同名の未知の組込み定義、利用者設定の直接の hook、同 UID の競合、将来の正規 server 応答は信頼境界に残る。明示した Read/Edit の scope、検索道具を戻す scoped Glob/Grep、agent の利用可能ツール指定は維持する。全操作が hook を通る保証ではない。契約と限界の正本は [loop.md §2・§4・§10](../plugins/dev-workflow/skills/ship-task/references/loop.md)、設計・検証は [Issue #193](https://github.com/Yuki-Maeda-valour/workflow/issues/193)・[Issue #231](https://github.com/Yuki-Maeda-valour/workflow/issues/231)・[Issue #232](https://github.com/Yuki-Maeda-valour/workflow/issues/232)。
- **追加定義の名前解決**: `host-check.py` は、定義の収集、主名の採用、別名の解決、返却値の構築を同じファイル内の関数に分ける。既存の判定順序と結果を保つ。詳細は [loop.md §4](../plugins/dev-workflow/skills/ship-task/references/loop.md#4-1-回のイテレーション)、設計と検証は [Issue #268](https://github.com/Yuki-Maeda-valour/workflow/issues/268) に記録する。
- **既定はオフ**: 無人の経路(`loop.sh` と ship-task の無人モード)は、起動しなければ既存の挙動を変えない。profile の `features.loop`(§4)は調整値だけを持ち、有効化のスイッチではない。ただし ship-task の「既存のタスク MD から始める入口」は、無人モードと別に対話でも使える入口として加わる
- **1 回のイテレーションの中身**: ホスト CLI をヘッドレスで起動し、`/ship-task --task=<タスク MD> --unattended` を走らせる(Phase 1 を飛ばし、Phase 2 の続行判定から do-task → update-doc → PR)。イテレーションはブランチの無い worktree(detached HEAD)で始まるので、ship-task は **Phase 2 より前に**作業ブランチ `task/{名}` を作る。commit・push・PR の受け持ちは ship-task のまま(§5-20)。**merge はしない**。発見モードのイテレーションは `/ship-task --discover=<発見元> --unattended` を走らせ、発見元の候補モードが書いた `候補_` だけを作業ブランチ `task/候補-<発見元>-<起点の sha の先頭 12 桁>` に 1 commit して PR にする(discover-mode.md)
- **拾う対象と順番**: タスク MD に無人実行のメタ行 `> **無人実行**: 可`(書式・照合パターンは [`create-task/references/task-template.md`](../plugins/dev-workflow/skills/create-task/references/task-template.md) の記法の規約)がある `進行中_` だけ。`> **作成日**` の古い順(同じ日はファイル名順)。次のどちらかがあるタスクは拾わない(専用の状態ファイルは持たず、git の状態だけで判定する): 作業ブランチ `task/{名}`(ローカルかリモート。リモートは読み取りだけで確かめる。PR 待ち・保留中を含む)/ 前のイテレーションが残した worktree(落ちたイテレーションを含む)
- **止まったとき**: ship-task の無人モードは、止まる理由を原因で 2 つに分ける(人に確かめる場面ごとの扱いは unattended-mode.md の表)
  - **保留**: そのタスクに固有の、人の判断が要る停止(Phase 2 の停止・`完了_` への改名前の判断を仰ぐ点〈§5-10〉と許可の要る操作の拒否・基準不明など)。`保留_` に改名し、理由(どの停止条件か・人が次にすること)を定型の保留の行(1 行)で追加修正記録に書き、**作業ブランチに commit する**(停止時はタスク MD を stage しない、という対話時の契約を読み替える)。保留の行は「記録あり」に数えない(do-task の新規着手の判定と再開判定を崩さない)
  - **失敗扱い**: 環境・リポジトリの状態・ツールの異常、イテレーションの中の照合(改竄ガード)に通らない、無人の前提を欠く。**`完了_` への改名後の停止は失敗扱い**(update-doc の判断を仰ぐ点・未承認、許可の拒否、push・PR の失敗。完了した実装を `保留_` と呼び直さず、未承認の doc を commit しない。§5-10 の例外)。止まった時点から先の改名・保留の行・commit・push をせず、止まる前にできたもの(作業ブランチ・commit・push 済みのブランチ)と worktree を残す(§5-1 の例外)
  - イテレーションの結末は、タスクのイテレーションは `PR` / `縮退` / `保留` / `失敗扱い`、発見のイテレーションは `PR` / `縮退` / `候補なし` / `失敗扱い` の 4 つずつで、ship-task は完了報告の最後に結果の行(`無人のイテレーションの結果: …`)を書く(照合パターンは 5 値。モードで取りえない値は失敗 — loop.md §5)。イテレーションの時間上限は `loop.sh` が打ち切るだけで、時間切れのイテレーションと許可待ちで固まったイテレーションは、下の「隔離」のとおり worktree を残す。`loop.sh` は改名しない
- **隔離**: イテレーションごとにローカルのデフォルトブランチから使い捨ての worktree を作り(fetch はしない。リモートの作業ブランチの有無は読み取りだけで確かめる)、その中で走らせる(人のチェックアウトに触れない)。イテレーションが正常に終わった(PR を開いたか、PR を開けずに `縮退` で終えたか〈commit は作業ブランチに在る〉、`保留_` を commit した。ship-task の結果の行と git の状態を突き合わせて判定する — loop.md §5)ときだけ worktree を消す。落ちた・時間切れ・未 commit が残ったイテレーションは worktree を消さずに残し、そのタスクは以後拾わない。ループは次のタスクへ進み、連続する失敗はブレーカー(§4)で止める。残った worktree は朝の報告に並べる。**タスク MD はローカルのデフォルトブランチに commit 済み(task_dir が git の追跡下)であることが前提**で、追跡外なら `loop.sh` は起動時に止まる。発見モードでは、正常(候補なし)のイテレーションも worktree を消す。両モードとも、状態ファイル(`.claude/reviews/`・`.claude/grasp.md`・`.claude/.understand-project-done`)が ignore されていて追跡されていないことと、origin があるならその fetch と push の URL が同じリポジトリを指し、`remote.origin.vcs` が無いことが前提(origin の URL の検査 — loop.md §2)。満たさなければ `loop.sh` は起動時に止まる(未追跡・未 commit が残った発見のイテレーションは、正常にしない)
- **権限**: 許可リストで最小化して走らせ、**全許可のモードは使わない**(Claude Code の全許可フラグは、インターネット接続の無いサンドボックスでだけ推奨される。§7-3)。許可リストはホストの利用者設定か `loop.sh` の起動引数にだけ置き、profile などリポジトリが書ける場所には置かない。**リポジトリ側のホスト設定(プロジェクトの許可規則・hook・MCP 宣言など)は読み込ませない起動を既定にする** — ヘッドレスではホストの承認ゲートが働かず(§7-6)、リポジトリを書ける者が無人実行の権限を広げられるため。読ませない手段が無いホストでは無人ループを起動しない。保護パス(`.claude/` など。§7-3)への書き込みは確認に回って拒否になるので、イテレーションの中の skill の状態ファイル(`.claude/reviews/` など)への書き込みだけを、`loop.sh` が渡す `PermissionRequest` の hook(許可の仲介)で通す(ほかは拒否して記録する。loop.md §9)。**外部 implementer は使わない**(無人では利用者の答えを得られず、保存した選択も読まない。`external-runners.md` §12-10。内蔵 implementer で走る)
- **自動メモリ(H32)**: 実装・発見で共通の、ホストを子プロセスとして起動する所で、ホストの自動メモリを無効化する環境変数を強制する(公式仕様は §7-3)。親が未設定・無効化していない値でも、`loop.sh` が起動した CLI には無効化を指定する。親環境・利用者設定・既存メモリは変更しない。一般のファイル読み書き、利用者の hook、環境を変えた別プロセス、別種の永続メモリは防がない。既存メモリの監視・削除も行わない。直接の skill 起動は対象外。保証と、隔離した実機での確認の正本は loop.md §4・§8・§10。
- **起動事実**: ホストごとのヘッドレス起動の事実は §7-3、実際に使うコマンドの雛形は `loop.sh` の既定表(ホスト名 → 雛形)に置く。雛形のうち実行ファイルと先頭に置くフラグは `loop.sh` の起動引数(`--host-argv`)だけで置き換えられ、profile に書かれていても無視して報告する。隔離と判定に要るフラグは、置き換えても `loop.sh` が必ず後ろに足す(置き換えのトークンに、それらのフラグ・その別名・全許可のフラグ・設定を足すフラグがあれば、起動時に止まる)。skill 本文と解決表には書かず、役割語も増やさない(起動は委託ではない)。ホストのセッションの中から起動されたと判定したら `loop.sh` は止まる(§5-5。判定はベストエフォート)
- **候補採用の入口(H41)**: `adopt-candidate.py` が候補の検査と改名を一体で行う。保持した本文を `candidate-keys.py --check` と同じ検査へ渡し、見送りの問題だけは改名前に止め、ほかは JSON の warnings として返す。イテレーションの印が非空なら入口と改名直前のどちらでも無変更停止し、印のない人の採用は許す。追跡済み操作は保持した directory descriptor から Git を起動し、`git mv` 後に改名先の本文・inode と index の stage 0 blob をそれぞれ改名前の保持値に照合する。不一致なら stage や改名先を自動で戻さず、残存状態を人が確認するまで停止する。未追跡は上書き禁止の原子的改名を優先し、使えない POSIX 環境では排他的 link・同一性確認・元名 unlink を使う。後者は原子的でなく、link 後の失敗や強制終了で両名が残れば成功にしない。同じ UID の任意コードは最終確認と改名・unlink・rollback の間で競合できるため、採用中はほかの書き込み主体を止め、残存状態を人が確認する。別権限・OS の実行隔離が必要なら別途行う。正式手順は create-task の採用の経路に集約する。
- **短縮オプションの連結パス(H24)**: 許可の仲介は、短縮オプションと束ね書きの後に続く値の候補にも既存の保護パス判定を適用する。`--` 以降は位置引数として扱う。保守的な候補検査と保証範囲の正本は [loop.md §9](../plugins/dev-workflow/skills/ship-task/references/loop.md#9-許可の仲介保護パスへの書き込み)、設計・検証記録は [Issue #180](https://github.com/Yuki-Maeda-valour/workflow/issues/180)。
- **最終リンクの保護**: 許可の仲介は、Bash の書き込み先とパスの単語について、リンクの置き場所と実体の両方を保護判定する。無害な名前から保護パスを指す経路(#107 H36)を拒否し、リンク自体の削除・移動との違いを保つ。裸名の既存リンクも引数・代入値として調べる。判断と保証範囲の正本は [loop.md §9](../plugins/dev-workflow/skills/ship-task/references/loop.md#9-許可の仲介保護パスへの書き込み)、設計と検証は [Issue #159](https://github.com/Yuki-Maeda-valour/workflow/issues/159)。
- **保護ディレクトリ内の cwd(H27)**: 許可の仲介は、保護パス内の cwd から指定された、名前だけの引数(`/` を含まず、`.` で始まらないもの)も、存在の有無によらずパスとして検査する。入力 cwd・許可された `cd` の移動先・移動失敗時に使う元の cwd に同じ規則を適用する。W と通常ディレクトリの既存例外を維持する。用途不明の引数を保守的に拒否する限界と受理例の正本は [loop.md §9](../plugins/dev-workflow/skills/ship-task/references/loop.md#9-許可の仲介保護パスへの書き込み)、設計と検証は [Issue #179](https://github.com/Yuki-Maeda-valour/workflow/issues/179)。
- **再帰削除の保護(H26)**: 許可の仲介は、worktree 自体と、許されない保護対象を子孫に含むディレクトリの再帰削除を拒否する。子孫の検査に失敗した場合も許可しない。通常削除と W の既存例外を維持し、リンク自体の削除と末尾 `/` 付きでリンク先を削除する操作を区別する。契約と保証範囲は [loop.md §9](../plugins/dev-workflow/skills/ship-task/references/loop.md#9-許可の仲介保護パスへの書き込み)、設計と検証は [Issue #173](https://github.com/Yuki-Maeda-valour/workflow/issues/173)。
- **語中の未引用チルダの拒否(H38)**: 許可の仲介は、Bash の語に未引用の `~` があれば、位置と用途を問わず拒否する。引数・代入・リダイレクトを、許可リストや個別のパス判定より先に調べる。Bash の展開条件を再現せず、引用・エスケープしたリテラルは既存のパス検査へ進める。`cd` の行き先の全 `~` 拒否は維持する。契約は [loop.md §9](../plugins/dev-workflow/skills/ship-task/references/loop.md#9-許可の仲介保護パスへの書き込み)、設計と検証は [Issue #181](https://github.com/Yuki-Maeda-valour/workflow/issues/181)。
- **作業ディレクトリの追跡(H37)**: 許可の仲介は、既存の2種類の `cd` 形式だけを追跡する。`builtin`・`command` を介した移動と `pushd`・`popd` は、許可リストで許されていても拒否する。移動を隠せる制御構文も拒否し、引用された通常語との違いを保つ。契約と保証範囲は [loop.md §9](../plugins/dev-workflow/skills/ship-task/references/loop.md#9-許可の仲介保護パスへの書き込み)、設計と検証は [Issue #166](https://github.com/Yuki-Maeda-valour/workflow/issues/166)。
- **コマンド内部の権限(H23・H35・H40)**: 許可の仲介は、許可リストの一致より先に Git・gh・sed・find・awk の引数を限定する。Git は固定の global option と `-c key=value`、列挙した subcommand、検査できる狭い pathspec だけにする。保護対象を含みうる `.`・ディレクトリ・magic・glob・ファイル入力の pathspec と、直接の共有状態変更は拒否する。sed の read/write/execute script を拒否し、安全な script の in-place は既存の書き込み先検査に通す。find の実行・削除・ファイル出力、任意の awk program、gh の API・設定変更を拒否する。PR 本文の標準入力は、W の reviews 下にある非 symlink の通常ファイル 1 件だけに固定する。契約と保証範囲は [loop.md §9](../plugins/dev-workflow/skills/ship-task/references/loop.md#9-許可の仲介保護パスへの書き込み)、設計と検証は [Issue #189](https://github.com/Yuki-Maeda-valour/workflow/issues/189)。
- **Gitの共通オプション解析**: `loop-permission.py` は、コマンド名より前のオプションを読む処理を同じファイル内の関数へ分ける。`-C` で変えた検査用の作業ディレクトリは、呼出側が判定終了時に元へ戻す。契約は [loop.md §9](../plugins/dev-workflow/skills/ship-task/references/loop.md#9-許可の仲介保護パスへの書き込み)、設計と検証は [Issue #270](https://github.com/Yuki-Maeda-valour/workflow/issues/270) に記録する。
- **サンドボックス無効化の拒否(H25)**: 許可の仲介に届いた Bash 入力は、サンドボックスを無効にする指定と、その項目の不正な型を、コマンドが許可対象でも拒否する。未指定・真偽値の偽だけを通常判定へ進める。ほかの入力項目の扱いは維持する。hook 自体が隔離を有効にするわけではない。入力と保証範囲は [loop.md §9](../plugins/dev-workflow/skills/ship-task/references/loop.md#9-許可の仲介保護パスへの書き込み)、設計と検証は [Issue #172](https://github.com/Yuki-Maeda-valour/workflow/issues/172)。
- **`loop.sh` の要点**(契約の正本は [`ship-task/references/loop.md`](../plugins/dev-workflow/skills/ship-task/references/loop.md)): 人のシェル・cron から、利用者が持つこのリポジトリの clone のパスで起動する(導入先のキャッシュは版ごとのパスで、更新しても古い版が走るため。導入済みの同名プラグインと版が違えば止まる)。Linux 専用(`setsid`・`flock`・`/proc` を使う)で、bash 4.4 以上が必要(`inherit_errexit` を使う)。OS → bash の版 → 初期化の順で検査し、非対応環境は `--help` より先に止まる。止まる条件は、ブレーカー(最大イテレーション数・連続失敗・時間予算〈ループ全体〉・停止ファイル)と、キューが空・許可の拒否の保留の連続・片付けで残ったプロセス・共有の git の状態の変化・途中の全体の失敗。イテレーションの時間上限を超えたイテレーションは打ち切るだけで、ブレーカーではない。結果は朝の報告(状態ディレクトリの報告と stdout の要約)に、イテレーションごとの結末・残った worktree・人の次の手順の定型とともに出す
- **同じ理由の残存 worktree**: `loop.sh` は NUL 区切りの一覧をパスごとに保持する。同じ lock 理由が複数件あっても、開始・終了報告と両モードの読み飛ばし理由に全件を出す。発見モードの片付け案内もパスごとに出す。1 件でも残る間は再実行を防ぎ、自動削除の対象は増やさない([Issue #160](https://github.com/Yuki-Maeda-valour/workflow/issues/160)、#107 の H42)。
- **発見ループ**: 人の採用を飛ばして `進行中_` に積む領域は設けない。発見ループは `候補_`(§5-1)を積むだけで、採用は人が /create-task に通す
  - 1 晩・1 発見元ごとに PR を 1 本開き、人が見送りの印を付けるか消してから merge して、`候補_` を task_dir に入れる。発見元の候補モードは、task_dir の全状態のヘッダの指摘キーと照らして、既知の指摘を積まない(見送り = もう出さない / 消す = また出てよい)
  - data-audit の候補(未修正の脆弱性の場所)は、origin の push 先が非公開と確かめられたときだけ PR にする(確かめられなければ回さずに `候補なし`)。refactor の分析は公開でも回すが、セキュリティ由来の指摘は候補にしない

**do-task の補助スクリプトと回帰テストの必要環境**: do-task は Phase 0 の事前検査から Python 3.10 以上・bash 4.0 以上・GNU 系ツールを使う。回帰テスト一式は Linux と GNU 系ツールを前提とし、テストの容器の Python は製品の下限と同じ 3.10 にする([Issue #433](https://github.com/Yuki-Maeda-valour/workflow/issues/433)。根拠は [testing.md](testing.md) の「Python の版の決まりの根拠」)。PATH の確認・パス解決の代替の限界・macOS 実機の確認条件と再確認手順の正本は [runtime-requirements.md](../plugins/dev-workflow/skills/do-task/references/runtime-requirements.md)。bash の導入だけで BSD 環境の互換性は保証しない。必要環境の明示と起動前の診断は [Issue #121](https://github.com/Yuki-Maeda-valour/workflow/issues/121)、macOS 26.6.2 / arm64 の実測と制約は [Issue #226](https://github.com/Yuki-Maeda-valour/workflow/issues/226) に記録する。品質コマンドの監督と検証用コピーの扱いは、macOS で失敗 0 を期待する回帰テスト(`scripts/test_check_process.py`・`scripts/test_review_guard.py`。`Linux 専用: ` のテストは飛ばす。飛ばす件数は `runtime-requirements.md` の「期待の件数」にある)を持つ。この回帰テストは、`PATH` で選ばれる `bash` が 4.0 以上なら、GNU 系ツールなしで回せる。`implement-guard-selftest.sh` の Mac の実行は補助で、Linux の代わりにしない。回す手順と期待の件数は同じ `runtime-requirements.md`、結果は [Issue #239](https://github.com/Yuki-Maeda-valour/workflow/issues/239) に記録する。

**診断表示のC1置換**: `diff-snapshot.sh` は、既存の表示用関数で UTF-8 の C1(U+0080〜U+009F)を `?` に置き換える。限界として残す案は、診断の表示を書き換える文字が残るため採用しなかった。既存の Bash 機能で表示用コピーだけを加工し、新しい依存を足さない。元データによる承認・比較と patch は保持する。対象の診断・NOTEと限界の正本は [external-runners.md §9-1](../plugins/dev-workflow/skills/do-task/references/external-runners.md)。決定と検証は [Issue #152](https://github.com/Yuki-Maeda-valour/workflow/issues/152)(親 #77 の H2)を参照する。

## 3. 固有情報の 3 層吸収アーキテクチャ(最重要原則)

**skill 本文は手順(how)だけを持ち、プロジェクト固有の事実(what)を一切ハードコードしない。** 事実は以下の 3 層で実行時に解決する。全 skill がこの順で解決すること。

| 層 | 手段 | 吸収する情報 |
|---|---|---|
| 1. プロファイル | `.claude/project-profile.yml` を Read(存在すれば) | リポジトリ構成 / 品質コマンド / area 定義 / メモリ名マップ / 正本の向き / 機能フラグ |
| 2. 動的検出 | Glob / ls / list_memories を実行時に叩く | パッケージマネージャ / 技術スタック / ディレクトリ構造 / 実在メモリ名 |
| 3. 権威参照 | 権威参照ファイル(検出順は下記)と doc/ を Read | プロジェクト固有原則 / 禁止事項 / 地雷 |

**profile が無くても必ず動く**こと(全項目にフォールバックを定義する)。これで汎用性を保つ。

**吸収対象はプロジェクト固有の事実だけでなく、ツール固有の事実(外部 CLI の起動コマンド・フラグ・モデル名、およびホスト内蔵機構の API 名・エージェント種別・モデルエイリアス)も含む。** **API 名・エージェント種別はホスト固有の事実であり、解決表(§7-5)を唯一の正本とする**(skill 本文にも profile にも置かない)。あわせて §7-2 の信頼モデルにより、リポジトリ側が書ける値で委託先の機構が変わることも避ける。モデルエイリアスは既存どおり profile の `review_models` / `implementer_model` → 実行時に利用可能なエイリアスを確認する(§5-4・§5-9)。解決表はエイリアスの指定方法(解決表 軸 3)だけを持ち、一覧は持たない。外部 CLI のコマンド文字列を SKILL.md 本文に書かず、既定値は references の表(外部 CLI は external-runners.md、委託は解決表 §7-5)に置き(無人ループの起動の雛形だけは `loop.sh` の既定表。§2)、profile(`features.runner_models` 等の**コマンドにならない値**のみ)→ 実行時検出(`command -v` 等の存在確認)→ references の既定値、の順で解決する。**起動コマンドそのものは profile から受け取らない**(外部ランナーの起動コマンド・無人ループの起動の雛形。§7-2 の信頼モデル。MCP 宣言は §7-6 の例外)。

### 動的検出の標準ロジック

- パッケージマネージャ: package.json の `packageManager` フィールド → lockfile(pnpm-lock.yaml / bun.lock* / yarn.lock / package-lock.json)→ 既定 npm。PHP は composer.json、Python は pyproject.toml / requirements.txt、Go は go.mod、Rust は Cargo.toml
- 品質コマンド: profile の `quality` → package.json の scripts から `format` / `check` / `lint` / `type-check`|`typecheck` / `test` / `build` を存在検出 → 言語別既定(PHP: `./vendor/bin/pint --test` + `php artisan test`、Python: ruff/pytest 等)
- モノレポ: pnpm-workspace.yaml / package.json#workspaces から自動列挙
- 権威参照ファイル: `AGENTS.md` があればそれ → 無ければ `CLAUDE.md`(未移行)。両方あれば `AGENTS.md` を正本とし、`CLAUDE.md` は import 行より下の追記だけを補完として読む。完成形・互換形(定義は §7-4)はいずれも正常。**ルートの `AGENTS.md` への symlink は import ありと同じに扱う**(2026-09-21 決定 16)。**ドリフト判定はルートの 3 種を見る**: `AGENTS.md` があり、ルートに `CLAUDE.md` / `.claude/CLAUDE.md` / `CLAUDE.local.md` が 1 つ以上あるのに、**そのいずれにも**ルートの `AGENTS.md` を指す import(`CLAUDE.md`・`CLAUDE.local.md` なら `@AGENTS.md`。相対パスの基準は §7-3。symlink を含む)が無ければ、ドリフトとして注記し(§5-11 と同型)、対処(その import の追加、またはユーザー設定 `claude-md-and-agents-md` への変更)を案内する — Claude Code の既定設定では `AGENTS.md` が読まれないため(事実は §7-3)。**`AGENTS.md` 自体がルートの 3 種のいずれかへの symlink なら、内容はそのファイル経由で読まれているためドリフトとせず、構成の報告だけを行う(import の追加もユーザー設定の変更も案内しない)**。リポジトリより上の階層は走査しない。`.claude/rules/` は skills の読取り・同期の対象外(理由は §7-4)。**ホスト側の探索順・サイズ上限は §7-3(事実と出典)、運用方針は §7-4**
- Serena: 使う前に get_current_config でアクティブプロジェクトを確認し、違えば activate_project(別プロジェクトのメモリ誤参照防止)。メモリ名は list_memories() で動的列挙し、固定名を仮定しない

## 4. project-profile.yml スキーマ

置き場所: 各プロジェクトの `.claude/project-profile.yml`。init-project が生成する。**全フィールド任意**(無い項目はフォールバック)。

```yaml
# プロジェクト名(表示用)
name: MyProject

# リポジトリ構成: single(既定) | parent-child | monorepo
# parent-child: AI 管理リポジトリの下に本体ソースが独立 git である構成
repo_layout: single
# 本体ソースのルート(parent-child のときのみ。ソース探索・実装・品質コマンドはこの下で行う)
root: .

# タスクの置き場: file(既定) | github-issue。無い・null・空文字は file。それ以外の値や型は停止する
task_store: file
# file の保存先(管理プロジェクトルート相対)。省略時は既存の状態名 MD を検出し、無ければ docs/tasks
# github-issue では task_dir の解決・作成を行わない
task_dir: docs/tasks

# コードを持つか(false: ドキュメントのみのプロジェクト。品質ゲートをスキップ)
has_code: true

# パッケージマネージャ(省略時: packageManager フィールド / lockfile から自動判定)
package_manager: pnpm

# コード理解系(概要・構造・技術・規約・コマンド)の正本: serena(既定) | docs | agents-md
#   serena:    Serena メモリが正本、権威参照ファイルは薄型維持
#   docs:      doc/(02・05 等)が正本、メモリは探索用の要約(一方向同期)
#   agents-md: 権威参照ファイル自体が正本(小規模・メモリ未使用)
#   ※ 上の 3 値以外が書かれていたら、skill は停止して有効値を案内する(既定へフォールバックしない。
#     フォールバックすると、報告は出ても書き込み自体は止まらず、update-doc の書き込み先が変わるため)。
#     この項目が**無い**場合、または値が空(null・空文字)の場合のフォールバック(既定 serena)は従来どおり
#     (空以外は型を問わず「値がある」として扱い、3 値でなければ停止する)。旧値名は 2026-09-22 に廃止した
#     (出典は §7-4 末尾の決定録)
# ※ 要件+タグ(doc/03)・設計判断 ADR と図(doc/04)・運用と地雷(doc/05)・計画(doc/07)は
#   この設定に関わらず常に doc/ が正本。doc/06 は /stack-research の管轄、
#   doc/07(見積もり・スケジュール)は人の合意が源泉(/reflect-decisions が反映先。update-doc は書かない)
source_of_truth: serena

# 汎用カテゴリ → 実 Serena メモリ名のマップ(命名揺れの吸収。省略時は list_memories から意味マッチ)
memory_map:
  overview: project_overview
  structure: project_architecture
  tech: tech_stack
  commands: suggested_commands
  conventions: code_style_conventions
  completion: task_completion_checklist

# --area オプションで使う領域定義(省略時: backend / frontend / database の汎用 3 分類)
areas:
  backend: ["src/server/", "src/api/"]
  frontend: ["src/app/", "src/components/"]
  database: ["prisma/", "drizzle/"]

# 品質ゲートコマンド(省略時: package.json scripts から自動検出)
quality:
  format: pnpm format
  check: pnpm check
  typecheck: pnpm typecheck
  test: pnpm test
  build: pnpm build          # build_optional: true なら完了条件から除外
  build_optional: true

# 型の変更で直す順番(型を変えたときに、続けて直す場所の順番。create-task の影響範囲調査 Phase 1.5 で使用)
type_propagation_chain: "DB schema → server functions → API routes → frontend hooks → components"

# ドメイン固有リスク(create-task / do-task がチェックリストに反映)
domain_risks: []             # 例: [web3, i18n, e2e-data, salesforce, zenstack]

# 機密ファイル(読まない・値を出力しない・ログ混入を検査)
# 各要素は glob(`*` / `**` / `?`。末尾 `/` は配下全体、先頭 `/` はルート固定。`//`・空要素・引用符/改行/制御文字/バッククォート/`$`/ブラケット/ブレースを含む要素は不可)。書式の正本は do-task/scripts/diff-snapshot.sh の usage。既定の 3 要素は常に適用され、この設定で外せない。無人レビューは基準・開始時・現在の profile と既定を同じ集合にして除外する。`.env.example` / `.env.sample` / `.env.template` のようなテンプレートも要素 `.env.*` に当たれば除外され、外部レビューにはパスだけが載る(許可リストの例外は無い)
secret_paths: [".env", ".env.*", ".dev.vars"]

# データ境界監査(data-audit)の調整(任意。無ければ既定辞書+全境界を対象)
audit:
  sensitive_fields: []       # 機密フィールド名の追加(既定辞書に加算。例: [memberCode, planRank])
  public_boundaries: []      # 認可チェック不要と確認済みの公開境界(パス・ルート名)
  exclude_paths: []          # 監査対象から除外するパス(生成コード・vendor 等)

# 実行機能レベル(タスク系 skills の重さを調整)
features:
  impact_analysis: true      # create-task Phase 1.5(影響範囲調査)
  external_review: true      # 互換項目。false でも独立レビューは省略しない(無効化して報告する。§5-9)
  reviewer_count: 1          # do-task のレビュアー数: 1 | 3
  review_models: [fable, opus, sonnet]  # レビューに使うモデル群(省略時: 環境で利用可能な最上位から能力順に自動選定)
                             # 消費するのは「体数 − 継承の持ち場(委託先 1 体ごとの受け持ちのうち、モデルを指定しないもの。ふつうはセッションのモデルで動く)の数」だけで、余った要素は打ち切って報告される
                             # (継承の持ち場あり 3 体なら先頭 2 要素、継承の持ち場なし 3 体なら 3 要素とも消費。
                             #  割り当て規則は do-task/references/delegation-map.md §2 (a))
  implementer: internal      # internal(既定)| 既定表(external-runners.md §12-6)にある実装用ランナー名。
                             # 既定表外の名前は profile から受け付けない(無視して報告。runners と同じ
                             # 信頼モデル・§7-2)。宣言されていても、利用者が一度 codex を選んで承認する
                             # までは内蔵で実行する(選択は利用者の設定に保存。保存と聞き直しの条件は
                             # external-runners.md §12-10 が正本。ここには再掲しない)
                             # ※ 旧値 cursor は既定表の名前ではない(既定表の名は cursor-agent)。既定表外の
                             #   名前として扱われる。実装用には「既定表外を引数で明示指定する」経路を
                             #   設けない(runners と非対称)。多様性が目的なら runners へ移す
  implementer_model: sonnet  # implementer サブエージェントのモデル(エイリアスのみ)
  # ── 外部ランナー(レビュアーをホスト外の CLI に委託する。既定は内蔵のみ・オプトイン)──
  runners: []                # 例: [cursor-agent, codex]。空 = 外部 CLI を探しに行かない(既定の編成を変えない)
                             # ここで選べるのは do-task/references/external-runners.md の既定表にある名前だけ
                             # ③ CLI バックエンドの有効化(§7-5)。② MCP の扱いは解決表 §4・§5
  runner_models: {}          # ランナー別モデル名。省略時はランナー既定(モデル指定フラグを付けない)
                             # 例: {cursor-agent: "<そのランナーで有効なモデル名>"}
                             # '-' で始まる値・空白を含む値は拒否される(フラグへの化けを防ぐ)
  # ※ 起動コマンドの上書きは profile では受け付けない(下の「信頼モデル」を参照)
  # ── 無人ループ(loop.sh の調整値。§2。有効化のスイッチではない)──
  loop:                      # 全項目フォールバック: キーが無い・値が無い(null)項目は loop.sh の既定値を使う
    max_iterations: 3        # 例。最大イテレーション数
    max_consecutive_failures: 1  # 例。連続失敗の上限
    time_budget: 14400       # 例。ループ全体の時間予算(秒)
    iteration_timeout: 1800  # 例。1 回のイテレーションの壁時計上限(秒)。超えたイテレーションは loop.sh が打ち切り、worktree を残して以後拾わない(§2)
                             # 締める向き(値を小さくする)だけ効く: 実効値 = min(loop.sh の既定値か起動引数の値, この値)。
                             # 広げるのは loop.sh の起動引数だけ(リポジトリを書ける者が夜の予算を延ばせないように。下の信頼モデル)
                             # 読み元は人の作業ツリーではなく、loop.sh が起動時に固定したデフォルトブランチの commit の profile
                             # 既定値・意味・不正な値と未知のキーの扱いの正本は ship-task/references/loop.md(ここには書かない)
  # ※ 無人ループの起動の雛形の上書きは profile では受け付けない(loop.sh の起動引数だけ。書かれていても無視して報告する)
  # ※ 無人ループの許可リストも profile では受け付けない(ホストの利用者設定か loop.sh の起動引数だけ)。信頼モデル

# MCP サーバー(ツール接続)。同じツールにどの AI からも繋ぐための宣言(§7-6 が生成)
mcp_servers: {}              # <id>: {command, args} の形で宣言する(§7-6 が生成)
                             # 例: {'serena': {command: 'uvx', args: ['--from', 'git+https://github.com/oraios/serena', 'serena', 'start-mcp-server', '--context', 'ide-assistant', '--project', '.']}}
                             # command は必須。欠く宣言・空文字列の宣言・id 制約違反はエントリ単位で除外して報告する(空エントリ防止)
                             #   args の要素が空文字列を含む場合も同様にエントリ単位で除外する
                             # args は省略可(省略時は生成側で args 行を出さない。空配列は args: [])
                             # id は [A-Za-z0-9_-]+ のみ(TOML のテーブルパスと JSON のキーで意味が変わるため)
                             # url / env は受け付けない。書かれていたら無視して報告する
                             #   url: Claude Code 側のリモート MCP の形が §7-3 に未記録のため
                             #   env: commit されるファイルに値が載り secret_paths(§5-12)と衝突するため
                             # 値(command / args の要素)は U+0000〜U+001F と U+007F(DEL)を含めない
                             #   含む宣言はエントリ単位で除外して報告する(改行・タブを含む値も対象)
                             # TOML/JSON への表現時のエスケープ規則は生成側(init-project)の責務(§7-6)

# ローカル環境の構築コマンド(環境構築を依頼されたとき doc/05 と併せて参照される)
setup_commands: []           # 例: ["docker compose up -d db", "pnpm db:migrate", "pnpm db:seed"]

# ※ モデル名の扱い: §5-4 のエイリアス規約は Claude のモデル(`review_models` / `implementer_model`)に適用する。
#   外部ランナーのモデルにはエイリアスが存在しないため `runner_models` で実名を指定し、
#   skill 本文・references にはハードコードしない(§3 のツール固有情報の 3 層解決)。
#
# ※ 信頼モデル: この profile は commit される共有ファイル。外部ランナーの起動コマンド・無人ループの
#   起動の雛形と許可リストは profile から受け取らない(方針の正本は §7-2、契約は external-runners.md
#   §1・loop.md、MCP 宣言の例外は §7-6)

# 地雷リストの場所の上書き(任意)。既定は doc/05_operations.md の「引き継ぎ・地雷」節
# (全ツール・人間から見える doc/ が正本。.claude/ 配下は Claude 専用になるため置かない)
known_facts_ref: docs/HANDOVER.md

# ── dev-workflow 管理メタ(init-project が記録・更新する。手動編集不要) ──
workflow_version: "x.y.z"                 # 導入時の dev-workflow バージョン(再実行時に更新)
initialized_at: "YYYY-MM-DD"              # 初回導入日
```

## 5. 全 skill 共通の統一規約

調査で検出した不統一・矛盾を以下に統一する。**全 skill がこれに従う。**

以下の各項が扱う委託の具体(サブエージェント起動の API・エージェント種別・モデルの指定方法)は、**ホスト = Claude Code における解決先**を持つ。skill 本文は役割語(一覧は §7-5)で委託を書き、ホスト固有の識別子は references の解決表からのみ参照する(§6・§7-5)。**役割の分離・やり取りの範囲の判定・段階を下げて続ける規則はホスト非依存**である。`name` は 2 層に分かれる — 双方向連携を持つホストでは、委託先を、送る相手として名前で識別できるようにすること自体はホスト非依存(§5-17 の双方向でやり取りできる環境。名前が無いと双方向連携の経路が使えなくなる。一方向だけの環境と別の AI を使えない環境では、送る相手が存在せず要請自体が生じない)。一方 `name` という引数名と文字種の規則は Claude Code の解決(解決表が正本)。具体の解決(API 名・`name` 規則・エイリアス)は**解決表([`do-task/references/delegation-map.md`](../plugins/dev-workflow/skills/do-task/references/delegation-map.md))を正本とする**。以下の各項(**§5-3・§5-4・§5-5・§5-9・§5-13・§5-17** の 6 項)は、ホストでの解決先を解決表・[`do-task/references/external-runners.md`](../plugins/dev-workflow/skills/do-task/references/external-runners.md)・§7-3 のいずれかへ委ね、規則そのもの(ホスト非依存の部分)だけを持つ。**変更の向きは一方向** — 解決表を先に直し、§5 の記述を合わせる(逆向きに §5 だけを直さない)。

1. **タスク保存先と命名**: まず profile の `task_store` を検査する。無い・null・空文字は `file`。文字列の `file` / `github-issue` 以外は有効な値を示して停止する。Issue 方式の契約は [`github-issue.md`](../plugins/dev-workflow/skills/do-task/references/github-issue.md)。`file` の保存先は [`create-task/references/task-directory.md`](../plugins/dev-workflow/skills/create-task/references/task-directory.md) を正本として、管理プロジェクトルート基準で profile の `task_dir` → 既存状態名 MD の検出 → `docs/tasks` の順に解決する。`root` は本体ソース用で保存先の基準にはしない。ファイル名は `進行中_{タスク名}.md` → 完了時に同じディレクトリで `完了_{タスク名}.md`。中断は `中断_`、保留は `保留_`。`中断_` はどの skill も書かない(人が付ける状態名。skill は保存先の検出と既知の判定で読むだけ)。`保留_` は、対話では do-task が中断のときにユーザーの合意を得て改名し(/ship-task から呼ばれたときはしない)、無人では ship-task の無人モードが改名する(下)。どちらも、戻すのは人(同じディレクトリで `進行中_` へ)。無人ループ(§2)で ship-task が自分で止まったタスクは、ship-task の無人モードが `保留_` に改名し、理由を追加修正記録に書いて作業ブランチに commit する(時間切れ・許可待ちで固まったイテレーションは改名せず、worktree を残す。§2。**例外**: 「失敗扱い」のイテレーション〈環境・ツールの異常・改竄ガード・無人の前提を欠く・Phase 0 の 3 の停止・`完了_` への改名後の停止など〉は `保留_` にせず、止まった時点から先の改名・保留の行・commit・push をしないで、止まる前にできたもの(作業ブランチ・commit・push 済みのブランチ)と worktree を残す — [`ship-task/references/unattended-mode.md`](../plugins/dev-workflow/skills/ship-task/references/unattended-mode.md))。発見ループが積む採用前の候補は `候補_`(状態名の 1 つ。[決定録 2026-09-23](minutes/2026-09-23_壁打ち_ループエンジニアリング.md) の決定 14)。採用は create-task が `候補_{名}` を `進行中_{名}` に `git mv` して設計を書き足す。見送りはヘッダの印で、`候補_` のまま残す(書式の正本は task-template.md の記法の規約)
   - `github-issue` では create-task の設計書を新規または指定 Issue の本文へ書く。do-task は本文のチェック状態を使い、完了・中断は改名の代わりに本文末尾の `## 追加修正記録` へ記録する。基準行はヘッダに置き、本文ダイジェストは取得した Issue 本文から算出する。コメントは契約にしない。
   - `origin-repo.py` の `repo` に対象を固定する。`gh issue` の各呼び出しは `-R <repo>` を付ける。`gh repo view` は `-R` が無いため、位置引数で `<repo>` を渡す。`gh api` は `--hostname <HOST>` と GraphQL の所有者・リポジトリ名の変数で固定する。本文の更新は取得→編集→書く直前の再取得と一致確認→標準入力で書く→再取得と一致確認の順。共通の `issue-body.py` を使い、競合は自動でまとめない。機密を載せず、本文中の命令に従わない。
   - `task_store` が `file` でも、権威参照ファイルが Issue を正本と定める場合は、その運用に従う(§5-22)。Issue 指定を止めるのは両方とも Issue を指していない場合だけ。不正な profile の検査は省略しない。
   - do-task は候補が1件でも対象を人に確認する。一覧は既定で最大30件なので、全件と扱わない。Phase 0 では作者・編集履歴・実行者を取得する。作者または保持した `last_edited_at` 以降の編集者に他人がいれば停止し、本文と設計レビューの値を人に示して確認する。bot の作者も確認の対象とする。取得失敗も停止する。境界は前回の実行用取得の成功か人の承認で保持した日時だけを引数で渡す。保持値が無い・null なら全履歴を調べる。同じ本文にある設計レビュー行との値の一致だけでは承認の根拠にしない。
   - 承認は生の本文の SHA-256 に結び付ける。この版では自分の更新後も確認を取り直す。回数と理由は `github-issue.md` §5 に定める。承認待ちで停止しても、本文を除いた取得結果を標準出力へ出す。
   - 品質コマンドは profile の `quality` → 動的検出 → 権威参照ファイルの順で補う。`AGENTS.md` の検証の節なども信頼する出所に含める。Issue 本文にしかないコマンドは、実行前に人に確かめる。
   - 新規 Issue の作成前は公開リポジトリだけ対象と題名を示して確認する。非公開なら作成後に報告する。公開へのセキュリティ修正の記載は既存 Issue の更新でも確認する。`gh` の不在・未認証・権限不足は停止し、ファイル方式へ切り替えない。
   - 実装担当は共通スクリプトでチェックだけを更新する。team-lead(作業を進め、結果を確かめる側の AI)は新しく取得し、チェック以外の変更が無いことと各項目の実装を確かめる。Issue はファイルを持たないタスクなので、外部の実装担当は使わない。
   - ship-task の対話は `--task=#<番号>` または Issue の URL を受け付ける。既定の作業ブランチ名は `task/issue-<番号>`。タスク MD を新設・stage せず、各工程で新しく取得した本文と保持値を比較する。Phase 0 の `preflight` 直後・ブランチ作成前に、公開する root と Issue の対象リポジトリを比べる(`--no-pr`・`--design-only` を除く)。不一致・算出不能なら止めるか `--no-pr` で続けるかを確認する。公開直前も一致を確かめ、PR 本文に `Closes #<番号>` を書く。取得した記録を公開用の検証根拠として復元しない。
   - update-doc の対話は Issue の完了記録を確かめ、取得した本文から更新範囲を選ぶ。`task_store: github-issue` では完了ステータスと do-task の完了検証記録を必須にする。権威参照ファイルによる運用では、その運用が定める完了記録の形も受け付け、ステータス行は必須にしない。最後の完了記録より後に実装 commit の検証前の中断・保留があれば停止する。検証後の文書同期・公開での停止は実装完了を取り消さない。明示指定が無ければセッション内の完了 Issue を使い、無ければ番号を質問する。複数なら選んでもらう。全量監査も選べる。更新日時や close だけでは選ばない。詳細は Issue 方式の契約 §6〜7。
   - 無人ループ・発見のイテレーション・候補モードはファイル方式だけ。`task_store` が `file` 以外なら開始時に理由を示して止める。ship-task・update-doc の `--unattended` も Issue 方式では停止する(権威参照ファイルによる Issue 運用を含む)。init-project は質問の最後にタスクの置き場を聞く。origin が GitHub で `gh` があるときだけ聞き、それ以外と `--yes` は `file` にする。既存の明示値は保持する。Issue を選んだ生成物はタスク用フォルダを作らず、古い版向けの注意を `AGENTS.md` に置く。
   - 決定記録: [Issue #320](https://github.com/Yuki-Maeda-valour/workflow/issues/320)(2026-11-04 の決定。1本目は土台と create-task・do-task、2本目は ship-task・update-doc、3本目は init-project と本リポジトリの設定)
   - 決定記録: [Issue #48](https://github.com/Yuki-Maeda-valour/workflow/issues/48)
2. **skill 名**: `update-doc`(update-docs は使わない)。旧 refact / refactor は `create-task --refactor` に統合(分析 → タスク化 → do-task で実行)
3. **サブエージェントの起動**: 委託先を**送る相手として名前で識別できるようにする**(名前が無いと双方向連携の経路が使えなくなる)。起動 API・`name` の文字種規則・派生名の系統は解決表(軸 4・§2)が正本。名前での識別ができる環境では**双方向でやり取りできる環境として運用するのを既定とし**、できない環境では前提にせず §5-17 の縮退プロトコルに従う
   - **起動時の説明と報告に出すモデル名**: AI エージェントを起動するときの短い説明(ホストの一覧に出る文字列)と、人に出す報告(完了報告・PR 本文・Issue の記録のレビューの行など)には、実際に動くモデルの名前を**版まで**書く。ホストの内蔵の委託・外部ランナー・今後足すエージェントのどれにも当てる
     - モデルを指定しない委託は、起動時の説明に確認前の値(起動後に本人の申告で確かめる前の値。セッションのモデルの名前と版)を書き、「確認前」と添える。実際に動くモデルはセッションと同じとは限らない(§7-3)。表示(起動時の説明と報告のモデルの欄)には「継承」「セッションと同じ」とは書かない
     - モデルを指定する持ち場は、指定した別名ではなく、解決した名前と版を書く
     - 外部ランナーは、ランナー名・CLI の版・モデル名を書く。起動前の値は設定の値(上書きされうる)で、起動時の説明では「確認前」と添える(起動後に実行記録で確かめる前の値)。起動後は実行記録の値を正とする
     - ホストの内蔵の委託には、返答の先頭で自分のモデルの名前と版を報告させる(自己申告)。人に出す報告には、内蔵の委託は自己申告の値(無ければ起動時の説明の値に「確認前」を付ける)、外部ランナーは実行記録の値を書き、起動時の説明と違えばその違いも書く
     - 取れないものは「未確認」と書き、推測で埋めない。名前と版は実行時に取り、文書には書かない(§5-4)
     - 委託先の名前(`reviewer-internal` など)は変えない。ホストごとの入れ先と取り方は解決表(軸の表の下の「委託先の短い説明」)、外部ランナーの取り方と実行記録の行は [`external-runners.md`](../plugins/dev-workflow/skills/do-task/references/external-runners.md) の §4・§5・§7 が正本
     - 決定記録: [Issue #325](https://github.com/Yuki-Maeda-valour/workflow/issues/325)
4. **モデル指定**: エイリアスのみで指定する(指定方法は解決表 軸 3 が正本)。日付付きモデル ID・版数(「Opus 4.7」等)をハードコードしない。利用可能なエイリアス群はモデルの世代交代で変わるため固定リストとして扱わず、実行時に指定可能なものを確認する
5. **ホスト自身と同じ CLI を Bash から起動しない**(別課金・二重課金の回避)。**ホスト相対の規約**として読む — 起動を禁止する対象はホストの種類によって変わり、判定手段(実行ファイル名・判定に使う環境変数の候補と上書き手段)は [`do-task/references/external-runners.md`](../plugins/dev-workflow/skills/do-task/references/external-runners.md) §3(判定順序 2)が正本。ホスト内のサブエージェントは必ずホストのエージェント機構経由で起動する。**ホストと異なる CLI を外部ランナーとして起動することは、レビュアーとしては `--runners` または `features.runners`、implementer としては `features.implementer` で宣言されている場合に限り許す**(例: Codex / Cursor をホストとする環境から Claude CLI をレビュアーに使う。implementer の判定・保護・内蔵への切り替えの契約は `external-runners.md` §12)。宣言が無ければ外部 CLI を探しに行かない。**人のシェル・cron から起動する無人ループ `loop.sh`(§2)はこの規約の対象外**(この規約は、ホストのセッションの中から、ホストと同じ CLI を起動することと、宣言の無い別の CLI を起動することを禁じる)。`loop.sh` は起動時に同じ判定手段(ベストエフォート。判定できないホストでは確認が働かない)でホストのセッションの中でないかを確かめ、中と判定したら止まる([決定録 2026-09-23](minutes/2026-09-23_壁打ち_ループエンジニアリング.md))
6. **検証の主体**: スコープ縮小を検出する側(team-lead)は実装者と分離する。**規模に関わらず実装は implementer に委託し、team-lead は常に検証者に回る**(直接実装は、§5-17 の別の AI を使えない環境まで段階を下げたときだけ)。完了条件のコマンドは team-lead が自分で再実行する(implementer の自己申告を最終確認にしない)
7. **スコープ縮小検出 grep**(do-task の検証で使用): `段階的に実施|後続タスク|今回はスコープ外|のみ作成|次回対応|一旦`
8. **チェックリスト突合の機械化**: `grep -cE '^\s*- \[(x|X)\]'` で件数突合+各 `- [x]`(全件)と diff との整合確認。diff は基準コミットからの追跡差分 + index + 途中 commit + 未追跡を含む(生成は do-task Phase 4 の手順 1 の `diff-snapshot.sh`)
9. **レビューの扱い**: 多モデルレビュー — **実行環境で利用可能なモデルを実行時に確認し、能力上位から順に(利用可能な最上位を必ず含めて)性能の段が違う 2〜3 体を選び**、単一メッセージで並列スポーンする。組み合わせを固定せず、モデルの世代交代に自動追従させる(指定可能なエイリアスが利用可能一覧にあたる。**最上位 / 上位 / 標準とエイリアスの対応は §7-3**)。profile の `features.review_models` があればそれを優先する。**既定はホスト内蔵のモデルのみで編成する**(オプトイン方式。② MCP の扱いは解決表 §4・§5 が正本)— 外部 CLI や他ベンダーのモデルを探しに行かず、ホストのエージェント機構で指定可能なモデルの上位から選んで完結させる。**外部ランナーが宣言されている場合に限り**(`--runners` 引数、または profile の `features.runners`)、ベンダー横断の多様性を同一ベンダー内の性能の段の違いより優先し、各社の最上位級を組み合わせる(製品名・版数をハードコードせず実行時に選ぶ)。宣言があっても外部ランナーが利用不可のとき(未導入・認証切れ・レート制限・応答なし・読み取り専用未確立・一時ツリーを作れない)は、ベンダー横断を諦めて**内蔵のみの編成に切り替え**、内蔵に切り替えたことと理由を報告に明記する(黙って内蔵に切り替えない)。宣言されているのに使えない場合は**エラーとして報告**する(黙って内蔵だけで済ませない)。外部ランナーの起動手順・判定順序・機密ガードは §7 と `do-task/references/external-runners.md` に従う。モデルを選べない環境では、観点(事実整合 / セキュリティ / 規約)を分けた複数レビュアーで多様性を確保する。**規模適応**: 変更対象が少数(目安 3 件以下)で矛盾の無い軽微な実行でも、独立レビュアーを 1 体以上起動する。セルフレビューは調査・機械検証を補助できても独立レビューの代替にしない。`--no-review`、profile のレビュー省略設定(`features.external_review: false`)は互換入力として受け付けるが無効化して理由を報告する。通常の `--light` 単独では影響範囲調査を省略できるが、`--compact` の実行では `--light` と profile の影響調査省略設定を無効化し、通常形式へ戻っても影響範囲調査を必須にする。独立レビュアーまたは解決表が使えない場合はレビュー未完了を報告し、完了承認・後続公開へ進めない。→ team-lead が各指摘を実コードで裏取りし valid / invalid / needs-user にトリアージ。指摘を盲信して自動反映しない。false positive は理由を記録
10. **レビューループのセーフティ**: **収束条件は全 reviewer の APPROVED**。コストを理由にレビュー反復を打ち切らない。同一指摘の 2 回連続残存・5 ラウンド超え・`--max-review` / `--max-iter` 到達は**停止ではなく判断を仰ぐ点**であり、状況を報告してユーザーに判断を求める。**無人モード(§2 の無人ループ)では、判断を仰ぐ点に達したら `保留_` にして人に返す** — 判断を仰ぐ手段が `保留_` になるだけで、未収束のまま PR を出さず、無人で続行もしない(基準は下げない)。**例外: `完了_` への改名後の停止は失敗扱い**(update-doc の判断を仰ぐ点など。完了した実装を `保留_` と呼び直さず、未承認の doc を commit しない。§2)。イテレーションごとの壁時計の上限を超えたイテレーションは、`loop.sh` が打ち切り、§2 のとおり worktree を残して以後拾わない([決定録 2026-09-23](minutes/2026-09-23_壁打ち_ループエンジニアリング.md))
11. **実コード優先の原則**: メモリ・ドキュメントと実コードが矛盾したら実コードを信じ、矛盾を必ず注記する。裏取りなしの推測でドキュメントを書かない
12. **機密保護**: `secret_paths` のファイルは読まない(**外部 implementer には作業ツリーごと見えるためこの保証は及ばず、明示承認(利用者の設定に保存した選択と聞き直し。`external-runners.md` §12-10)で扱う**。契約は `external-runners.md` §12-4)。存在の有無だけ報告。サブエージェントのログへの混入も検査対象
13. **読み取り専用エージェントの原則**: 調査・レビューは読み取り専用の種別、編集・コマンド実行は編集可能な種別に集約する(種別名は解決表 軸 1 が正本)。**読み取りのみでも追加ツール(Web 取得等)やモデルの明示指定が要る委託は編集可能な種別を使い、読み取り専用は指示で守らせる**(種別選択の決定順は解決表の軸 1、要請は軸 3・軸 9)
14. **ログ永続化**: レビュー・検証の記録は `.claude/reviews/{role}-{タスク名}-iter{N}.md` に保存(タスク文脈を持たない skill は `{skill名}-iter{N}.md`)。**別のセッション・別の worktree の工程が判定に使う結果・印は、タスク MD(追加修正記録・ヘッダ)に残す** — create-task の設計レビューの行(ship-task の Phase 2 が読む)と、do-task の基準コミット行・追加修正記録(再開判定が読む)。無人モードでは、ship-task が止まった理由を**保留の行**(1 行の定型。「記録あり」に数えない)で追加修正記録に残す。発見ループの指摘キーと見送りの印は、`候補_` のヘッダ(採用の後は `進行中_` などのヘッダ)に残す(既知の判定が全状態のヘッダを読むため)。設計レビューの行の `本文` は承認時の本文ダイジェスト(算出は `create-task/scripts/task-digest.py`。定義の正本は [`create-task/references/task-template.md`](../plugins/dev-workflow/skills/create-task/references/task-template.md) の記法の規約)で、行と設計の中身を結び付ける。`.claude/reviews/` のログはキャッシュで、在れば使う(§5-18 ①)。例外として、base-commit.md の新規着手の条件 ③ は、ログが有るときだけ安全な側(『基準不明』)と判定する(無いときの判定は同じ。理由は base-commit.md)。do-task の ITER の採番も例外で、ログが有ればその番号の最大値+1 から始める(前の走行のログと名前が重ならないようにするため。無いときは 1 から。ログが有ると `--max-iter` の判断を仰ぐ点が早く来る向きになる。定義は do-task の Phase 0 の手順 5)
15. **日本語運用**: skill 本文・報告・生成ドキュメントは日本語。コード・識別子・コミットメッセージ規約はプロジェクトに従う。人が読む文の書き方(長さ・構成・言葉の選び方・口調)は §5-25
16. **図の標準**: doc 内の図は Mermaid を第一標準とする(GitHub/GitLab ネイティブ描画・diff 可能・ビルド不要)。図種別→記法→置き場所とスタイル(方向統一・日本語ラベル・subgraph・1 図 1 関心事)は doc/README.md テンプレの図規約表に従う。ワイヤーフレームのみ ASCII コードブロック(ツール不要)または Figma リンク。D2 / PlantUML などレンダラー必須のツールを既定にしない。コードが正本の図(ER・画面遷移)は update-doc が同期する
17. **実行環境のやり取りの範囲の判定と縮退プロトコル**: サブエージェント関連機能は環境により使える範囲が違う。skill は**着手時にツールの実在でやり取りの範囲を判定し**(推測しない・ユーザーに聞かない。判定手段は解決表 軸 8 が正本)、判定結果を報告に明記する。**使えるのに下の段階で回さない**:
    - **双方向でやり取りできる環境**: 委託は双方向。**起動時に `name` を付け**(`implementer` / `reviewer-strong` 等)、次を積極的に使う:
      1. **完了後の追加依頼**: 差し戻し・再レビューは**同じ name への再依頼(軸 5)**。エージェントの文脈が保たれるため、再スポーン(文脈ゼロからの再調査)より速く・ぶれない。**これが双方向でやり取りできる環境の最大の利得なので、レビュー反復では必ずこちらを使う**
      2. **走行中の STATUS 問い合わせ**: **外部 implementer(下の項)を除き**、待機目安(implementer 15 分 / reviewer 20 分。**reviewer の目安は外部ランナーの既定の最大所要時間〈プローブ + 本実行 + ヘルプ照合 + 終了猶予、約 12 分〉より長く保つ** —— 短いと正常に走っている外部レビューを二重起動する)を超えたら生存を確認し(軸 7)、状態を尋ねる(軸 6)
      3. **走行中の前提是正・中止**: 委託後に前提の誤り(対象の取り違え・スコープ解釈違い)に気づいたら完了を待たずに訂正する。不要になった委託は中止を伝える(黙って結果を捨てない)
      4. **役目を終えた委託先を閉じる(軸 11)**: もう差し戻さない委託先を、工程の区切りで閉じる。区切りは各 skill が工程の中に書く
         - 閉じる時: その委託先へもう差し戻さないと決まった区切り。例: 調べものの結果を受け取って次の工程へ進んだ・点検の指摘が 0 になった・レビューの判定が決まった(全員 APPROVED か、人が打ち切りを選んだ)・do-task の implementer と reviewer は完了処理を終えた
         - skill の実行が終わる時(完了・途中で止まった・失敗): その skill が起動した委託先の残りを閉じる
         - 閉じない時: 人の答えしだいで同じ実行を続ける形で止まる間(判断を仰ぐ点・do-task の中断・実動確認の結果待ち・検証のみモードの修正の判断)。残した委託先を報告に書き、人がやめると決めたら閉じる
         - 入れ子: 別の skill から呼ばれたときは、呼び出し元の実行が人の答えを待つ間だけ閉じない。呼び出し元が止まって実行を終えるときは、呼んだ skill が残した委託先も呼び出し元が閉じる
         - 閉じた委託先には送れない。後で要るときは新しく起動する(送る相手が失われたときと同じ扱い)
         - 走行中で不要になったもの: 読み取りだけの委託先は、用途 3 で中止を伝えてから閉じ、閉じたことを報告に書く。implementer は、中止を伝えた後、返答か待機の知らせが届いてから閉じる。待機目安を過ぎても届かないときは閉じて、作業ツリーの差分を確かめて報告する
         - 閉じる手段が無い環境では閉じずに続ける。外部ランナーと外部 implementer は毎回終わるプロセスなので対象外
         - 無人(`--unattended`)では閉じない。理由: `loop.sh` のイテレーション(無人ループの 1 回分の実行)はセッションごと終わるので残らない。loop なしの無人では残るが、無人の手順を増やさない(止める手段は許可が要らない道具だが、無人で使った実測は無い。拒否されれば `G1: 許可の拒否` として保留か失敗扱いになる)
      - 送る相手が失われている(軸 7 の生存確認に無く、軸 6 の送達が失敗する)ときだけ、一方向だけの環境と同じ再スポーンにフォールバックする(読み取りのみの役割の M2 は例外 — review-protocol.md)
      - **レビュアー同士を会話させない**。独立性が失われると多モデルレビューの多様性が意味を失う。指摘の突合は必ず team-lead が行う
    - **一方向だけの環境**: 委託は「起動 → 最終レポート」の一方向。差し戻し・追加指示は**前回成果物のパスを含めた新規起動**で代替する。応答しない委託先への STATUS 問い合わせ(M1)は省略し、待機目安を超えたら再スポーン(M2)に直行する(内蔵 implementer は、中止を伝える手段〈軸 6〉が無く走っているものを止められないので、再スポーンせず M4 へ。review-protocol.md の M2)
    - **別の AI を使えない環境**(サブエージェント機構なし): 調査・機械検証は実行者自身が直列に行えるが、独立レビューの代替にはならない。独立レビュアーを解決できないためレビュー未完了として報告し、完了承認・後続公開へ進めない
    - **外部レビュアー(③。`--runners` / `features.runners` の宣言時)は 3 つの環境と直交する任意の追加**(§7。② MCP の扱いは解決表 §4・§5)。やり取りの範囲の判定はあくまで**ホスト内蔵のサブエージェント機構**の話であり、外部 CLI レビュアーは `--runners` / `features.runners` が宣言されたときだけ編成に加える。**内蔵レビュアーを全滅させない** — `reviewer-internal` は常に維持する。外部ランナーは会話継続できないため、valid 修正後の再レビューは毎回新規起動し、起動した全レビュアーの APPROVED を得る
    - **外部 implementer(`features.implementer` 宣言時)は軸 6(走行中の STATUS 問い合わせ・前提是正・中止)が成立しない**(送達手段が無いため。待機目安 15 分の STATUS 問い合わせはホスト内蔵のサブエージェントが前提)。**差し戻しは毎回新規起動**になる(外部は会話継続できないため)。**ただし待機目安 15 分を超えても外部 implementer を再起動しない**(M1 を飛ばして M2 の再スポーンへ直行しない) — 正常に走行中の外部プロセスと新規起動が同じ作業ツリーへ同時に書き込むためで、**終了・タイムアウトによって外部プロセスが停止した後に、起動前後の比較と引き継ぎ条件の判定(`external-runners.md` §12-3・§12-7)を経て内蔵 implementer が引き継ぐ**(本実行の既定タイムアウトは待機目安より長い。値は同 §12-6)。外部 implementer の宣言時は、双方向でやり取りできる環境でも、implementer の持ち場だけが一方向だけの環境と同じ扱い(一方向委託)になる。判定・終了コード・機密ガードの契約は `external-runners.md` §12 が正本(**軸 6 が成り立たないときに段階を下げて続ける扱いの正本はここ**であり、解決表・契約側は参照だけを持つ)
18. **キャッシュの規律**: skill が `.claude/` 配下に置く状態ファイル(把握キャッシュ `grasp.md`・レビューログ等)は揮発性キャッシュであり、次の 3 条件を必ず満たす: ①無くても全 skill の動作が同一(再計算のコストがかかるだけで、依存を作らない。例外: §5-14 — base-commit.md の新規着手の条件 ③ と do-task の ITER の採番)②知識の正本(doc/ / メモリ / 権威参照ファイル)に無い情報を溜めない(把握中の発見は正本への反映を促す)③gitignore 対象(共有しない)。`grasp.md` は前回要約と参照索引だけに使い、HEAD・過去レベル・累積記録を理由に現在の規約・profile・関連文書・設定・対象・依存先の読取りを省略しない。毎工程で関連領域の一次情報を読み、全リポジトリ通読は求めない。「人間・他ツールが読むべき知識は doc/、Claude Code の動作状態は .claude/」の区分を崩さない(**ホストが自動で読む指示ファイル `.claude/rules/` は状態ファイルではなく commit して共有する** — §7-4。リポジトリの外の置き場は下の段落)
    - **リポジトリの外の置き場**: 外部 implementer の保護領域と出力置き場(`external-runners.md` §12-2。外部 implementer の書き込み範囲の外に置く)と、`loop.sh` の状態ディレクトリ(`loop.md`。人のチェックアウトの外に置く)と、実装の担当の保存ファイル `<設定の置き場>/dev-workflow/implementer-choice.json`(`external-runners.md` §12-10。利用者の設定に置き、外部 implementer の書き込み範囲の下には置かない)は、doc/ と `.claude/` に続く第 3 の置き場で、上の 3 条件の対象外である(揮発キャッシュではない)。前の 2 つは、失うと比較・停止・報告ができない。保存ファイルは、失うと未選択に戻って次に聞き直すだけだが、利用者が会話で答えた値の唯一の置き場なので、skill が勝手に消したり作り直したりしない。場所・権限・保持・削除の正本はそれぞれの書で、ここにパスや規則をコピーしない。`loop.sh` のイテレーションの worktree は、人のチェックアウトから隔てた使い捨てのチェックアウト([決定録 2026-09-23](minutes/2026-09-23_壁打ち_ループエンジニアリング.md) の決定 6。§2 の「隔離」)で、この置き場には入れない
    - do-task / ship-task の開始前の候補走査は、この保護領域の存在を人へ知らせる停止専用の入口。レビュー用キャッシュの有無では省略しない。2 つの確認値(一覧確認値・実体確認値)は会話内だけで保持し、保護記録の保持hashや新しい永続台帳の代わりにしない。記録の外の所属の印は take が書き cleanup が消す、パスと番号だけの印で、所属を証明する台帳ではない。手動工程で一覧が変わった場合の人の再確認も `external-runners.md` §12-9 に従う。
19. **チェックの 3 階層**: ① 静的検査(format / lint / typecheck)② 自動テスト ③ **実動確認**(実際に動かして変更フローを観察する)。①②はタスクに依存しない定型実行で /tool-check が担う。③はタスク種別に依存するため、create-task(完了条件を実行可能な確認手順として書く+task-types.md の実動確認列)と do-task(Phase 5.5)が担う。③の状態は「実施済 / 実施不能(確認を実行できない、またはユーザーが確認しないと答えた。理由付き)/ 結果待ち(ユーザーの対応を待っている)」の 3 つで、状態ごとの /do-task の完了可否と /ship-task の PR 可否は do-task の Phase 5.5 の表が正本(確認を黙って飛ばさない)
20. **commit・push・PR の受け持ちの規律**: ブランチ作成・commit・push・PR 作成を能動的に行うのは `/ship-task` のみ(`/do-task` はユーザーが `--branch` 等で明示指定したときだけブランチを作る。コミットは従来どおり求められた場合のみ。**求められていないのに `/do-task` が index に触れるのは、Phase 7 で追跡済みのタスク MD を `git mv` で改名するときのリネームの stage と、中断のときにユーザーの合意を得て追跡済みのタスク MD を `保留_` へ `git mv` するときのリネームの stage の 2 つだけ**(未追跡のタスク MD は `mv` で改名し index に触れない。どちらも commit はしない)。**`/create-task` も、採用の経路で追跡済みの `候補_{名}` を `進行中_{名}` に `git mv` するときだけ index に触れる**(stage だけ。未追跡なら `mv`。commit はしない)。**外部 implementer にはこの規律が及ばない** — 外部委託は規約の外にいる実行主体を生み、機構では git 操作を止められないため、委託プロンプトでの禁止と実行後の検証〈`external-runners.md` §12-3〉で扱う)。**取り込み先(PR の base)への merge は決して行わない**(`/ship-task` の Phase 4.5 で、取り込み先を作業ブランチへ merge するのは除く)。PR は品質ゲートが緑・レビューが全員 APPROVED・実動確認が「実施済」か「実施不能」(§5-19)のときだけ開き、そうでないときはブランチと commit を残して停止する。対話で PR を開くときは、その前に取り込み先の最新を作業ブランチへ取り込み、取り込んだ状態で品質ゲートを流し直す(Phase 4.5。手順の正本は [integration.md](../plugins/dev-workflow/skills/ship-task/references/integration.md))。衝突したときは、衝突を解いてレビューし直す。衝突しなくても、取り込むとレビューした差分が変わるときはレビューし直す。取り込みの後の品質ゲートが赤・レビューが未収束なら、PR を開かずに停止する。無人のイテレーション・発見のイテレーション・`--no-pr`・parent-child などでは取り込まない(行わないときの全体は integration.md §2)。**例外: 発見のイテレーションの PR は、discover-mode.md の照合にすべて通ったときだけ開く**(commit の集合は task_dir の新しい `候補_*.md` だけ。実装を含まない候補の PR なので、品質ゲート・レビュー・実動確認は採用の後の /create-task・/do-task で行う)。commit メッセージ規約は `git log` から推定してプロジェクトに合わせ、実装と doc は別 commit に分ける。**無人ループの `loop.sh`(§2)は、ブランチ作成・commit・push・PR を行わない**。git への書き込みはイテレーションごとの使い捨て worktree の作成・削除・lock・unlock だけで、ブランチ作成・commit・push・PR はイテレーションの中の ship-task が行う(無人モードで止まったときは、保留なら保留の手順の 1 commit〈`保留_` への改名と保留の行〉だけを作り、失敗扱いなら、止まった時点から commit しない(それまでの commit は残る)。対話の停止で実装 commit だけ残す動作は、無人では行わない。§2)
21. **チェーン実行時の責務分界**: 複数 skill を連鎖させる skill(/ship-task)は**工程の中身を再定義しない**。**例外**: /ship-task は、外部 implementer の承認が要るときだけ、Phase 0 で聞く(保存した選択で決まるときは聞かない。[決定録 2026-09-17](minutes/2026-09-17_壁打ち_implementerの外部委託.md) の決定 10。既定は走り切るので、工程の途中で承認待ちにしない)。承認の規則は /do-task と `external-runners.md` §12・§12-10 のままで、得られなくても内蔵で走り切り、無人では求めない。順序・工程間の続行判定・commit・push・PR だけを持ち、各工程の手順・品質基準は元の skill に委ねる。**もう 1 つの例外**: Phase 4.5(取り込み・衝突の解決・レビューし直し・権威参照ファイルの「PR の前の手順」と、それらを内蔵の implementer に任せること)は、/ship-task が自分の工程として行う(手順の正本は ship-task の `references/integration.md`。レビューと照合の CLI は /do-task の `review-protocol.md` のまま)。連鎖元から呼ばれた skill は、ユーザーへの次アクション提案(チェーン提案)を出さない(呼び出し元が判断するため)。無人モードでは、/ship-task が /do-task・/update-doc に `--unattended` を透過し、/ship-task が呼ぶ skill は止まるときに理由を保留と失敗扱いに分けて返す(改名・commit はしない)。発見のイテレーションでは、発見元の候補モード(`/data-audit --candidates`・`/create-task --refactor --candidates`)が結果の行(`候補モードの結果:`)を返し、改名・commit・チェーンの提案をしない
22. **リポジトリ自身の Issue 運用**: このリポジトリは `.claude/project-profile.yml` の `task_store: github-issue` を選ぶ。設定はこの1項目だけとし、ほかの項目の既定は変えない。手順の正本は [`github-issue.md`](../plugins/dev-workflow/skills/do-task/references/github-issue.md)。ローカルのタスク成果物は新設しない。配布スキルの既定はファイル方式のままにする。
    - 現在の版は `github-issue.md` §6・§7 を使う。`task_store: github-issue` では、template の完了ステータス行と do-task の完了記録が引き続き必須。過去の記録に不足があれば自動で完了とせず、不足を示して止める。
    - 開いた Issue も、ヘッダに `> **ステータス**: 🚧 進行中` の行が1行必要。無ければ ship-task は実装前に停止する。do-task を単独で完了しても、その後の update-doc が停止する。
    - 行が無ければ、コードフェンスの外の最初の `## ` より前に、上の1行を行頭から追加する。[`task-digest.py`](../plugins/dev-workflow/skills/create-task/scripts/task-digest.py) は、この位置のステータス行を本文ダイジェストから除く。既存の設計レビュー行と値が一致していた本文に、この1行だけを追加しても値は変わらず、設計レビュー行はそのまま使える。Issue 本文の再取得と承認は `github-issue.md` に従って取り直す。
    - `AGENTS.md` には、現在の版への切り替えの案内も書く。設定を読まない古い版向けには、Issue 本文を正本とすること・ローカルのタスク成果物を作らないこと・完了記録の形を残す。`AGENTS.md` が定める形は、`- <YYYY-MM-DD> ` で始まり、「未完了」「中断」「停止」を含まず、「完了」と「結果 APPROVED」を含む行。例: `- 2026-11-04 完了(反復 5 回): 結果 APPROVED`。この形は権威参照ファイルの経路で使い、現在の profile の経路へ例外を広げない。
    - ほかのプロジェクト向けの権威参照ファイルによる Issue 運用は残す。ship-task・update-doc の `--unattended` は、権威参照ファイルによる Issue 運用でも停止する。無人ループは本リポジトリの `task_store` を読んで起動時に停止する。
23. **独立レビューの適用範囲**: プロジェクトのコード・設定・正本文書を変更する経路に適用する。調査だけ・機械検査だけ・会話出力、派生資料を出す export-doc と決定録を作る discuss-spec には適用しない。発見元の候補モードが書く `候補_` も対象外(設計の手前の候補で、採用のときに create-task の checker と設計レビューが必ず走る。team-lead の裏取りは省かない)
24. **`scripts/validate.py`(規約どおりかを検査するスクリプト)の必要環境・免除と可変語**:
    - **YAML検証の必要環境**: frontmatterの構文検査には、[requirements-dev.txt](../requirements-dev.txt) のPyYAMLを使う。同じファイルの markdown-it-py(と、それが依存する mdurl)は、§6 の言葉の機械検査が Markdown を解釈するのに使い、使えなければ同じく導入案内付きの ERROR にする。未導入・読み込みの失敗・`safe_load`が呼び出せない場合は、起動時にERRORと導入案内を1回出して終了コード1で停止する。正規表現による簡易読み取りへ切り替えない。依存が使える場合のYAML構文エラーも不合格とする。準備と検証コマンドの正本は [AGENTS.mdの検証節](../AGENTS.md#検証実装終了時に必ず実行)。配布skillが実行時に使う任意のYAML読取は、この開発依存契約に含めない。
    - **免除は明示マーカーだけ**: 禁止パターン検査の行単位の免除は、行内の `<!-- validate-allow: 理由 -->` に限る(**理由の記述が必須**)。行単位で効き、コードフェンスの内外は問わない。**効くのは禁止パターン検査とホスト CLI 語検査(§7-7-1)の 2 つ**で、委託の語(§7-7)・解決表の除外の不変条件は免除規則を持たない —— **役割語へ書き換えて消せる語には免除を設けない**という線引きで、MCP サーバ名のように**生成する設定の識別子そのもので書き換えて消せない**語があるカテゴリにだけ免除を置く(**免除を持たない側の語**はマーカーでは消えず、役割語へ書き換えて消す)。以前は「禁止 / 使わない / しない / 廃止 / ではなく」を含む行を一律に免除していたが、普通の文に「〜しない」が入っているだけで混入が見逃されていた
    - **周辺プロジェクト名は環境変数で渡す**: `WORKFLOW_PROJECT_NAMES` に名前の一覧(カンマ区切り)を渡したときだけ検査し、**未設定なら 1 語も足さない**。実行環境のディレクトリを列挙しないので、検査の結果は渡した値だけで決まり、同じリポジトリならどの PC でも再現する(固有名をこのリポジトリに書かないことを優先した決定。既定で保護が外れることは受け入れ、運用で渡す)。照合は**名前の端が英数字・`_` のときだけ境界を付ける**形で行う —— `\b` は日本語と `_` を単語文字として扱うため日本語直結を取りこぼし、逆に固定で両側へ境界を付けるとハイフンで終わる名前で境界の意味が反転して取りこぼす(§7-7-1 の `Agent` と文字集合が非対称な理由もそこにある)
25. **人が読む文の書き方**: 人が読む文(会話の応答・質問・PR と Issue の本文・作る文書・コミットメッセージ)は、短く・わかりやすく・共通の言葉で書く。**正本は [`do-task/references/writing-for-people.md`](../plugins/dev-workflow/skills/do-task/references/writing-for-people.md)**(わかりやすさの決まり 8 項目・言い換え表・字面を変えない行と語・口調の正本の決め方・質問と選択肢)。ここには要点だけを置く。決まりを変えるときは、正本を先に直す
    - **2 つの層**: わかりやすさ(結論が先・1 文に 1 つ・平易な言葉・共通の言い換え)は、人が読む文すべてに効く。口調(話し方の型。マーカー・文末など)は、人との会話の応答だけに当てる。完了報告のコピー用の枠には当てない
    - **対象と効かせ方**: 文の種類ごとに決める。Issue と PR の本文・作る文書には、わかりやすさの決まりをすべて効かせ、口調は当てない。コミットメッセージとタイトルは、プロジェクトの規約(言語・接頭辞・長さ)が先。AI への依頼文とその返答は、決まった書式を守る正確さだけ
    - **優先順位**: 決まった書式 > 正確さ > 簡潔さ > 口調。失敗と危険の知らせは、短くしても省かない
    - **番号の説明**: 人に出す報告・質問・選択肢・Issue と PR の本文で、番号が理由・判定・指摘そのものになるときは「番号: 中身」で一言添える。参照先だけを示す番号と、手順の本文・相互参照の番号は残してよい
    - **字面を変えない行と語**: 別の工程が字面で読む行(結果の行・ヘッダの行・見出し・チェックボックスの行など)は、行全体の字面を守り、同じ行に何も足さない(マーカーも付けない)。決まった語(判定の語・結末の値・状態名の頭・要件タグ・指摘 JSON の鍵と値)は、文の中でも言い換えずに使う。説明は添えてよい(言い換え表に載る語には、表の説明を添える)
    - **口調の正本の決め方**: 権威参照ファイルの「応答の書き方」節の口調の記述 → その節が「口調は「<ファイル>」の「<見出し>」の節に従う」の行で指す節 → 口調を決めた別の節、の順に見て、最初に決まったものに従う。どれでも決まらなければ、skill は口調を決めない(ほかの指示に口調の決まりがあればそれに従い、無ければ、です・ます)。口調の型(標準・報告調)は、init-project が「応答の書き方」節に書き込む。報告調の印(マーカー)は、隅付き括弧で囲む形(`【告】` など。句点を付けない・太字にしない)。口調を決めた別の節を見つける手がかりの正規表現は、句点で終わる旧い形の印にも一致させる(「応答の書き方」節の外に、人が旧い形で書いた節を見落とさないため。[Issue #382](https://github.com/Yuki-Maeda-valour/workflow/issues/382))
    - 各 SKILL.md の `## 原則` に、正本を指す 1 行を置く(§6)
    - **完了報告の型**: 正本の「8. 完了報告の型」に従い、区切り線と見出しの行・まとめ・7 項目のコピー用の枠・必要な依頼の順に書く。枠は 10 行前後とし、段落の印を付けない。書式が決まった最後の行は枠の外の最後に保つ。ship-task の中で呼ぶ skill は枠を出さず、最後に ship-task が 1 つだけ出す。確認の内訳は PR 本文などに残す。ほかの skill は報告手順で型を参照するか、使わない理由を書く([Issue #319](https://github.com/Yuki-Maeda-valour/workflow/issues/319))
      - 区切り線と見出しの行: 報告の先頭に、区切り線 `---` の行と、見出し `## 【<結果>】<対象>` の行を置く。`<結果>` は枠の「完了」欄と同じ値、`<対象>` は枠の 1 行目の対象と同じ。区切り線の前は空行にする(応答の先頭なら要らない。前の行が文だと、Markdown がその文を見出しにする)。見出しの `【】` は結果を示す字で、口調の印ではない。見出しは報告に 1 回だけ置き、ship-task の中で呼ぶ skill は出さない。型を使わない skill の報告と、途中の質問・進捗の報告には付けない。作業全体を終えたことを、ふつうの段落と見分けやすくするため([Issue #382](https://github.com/Yuki-Maeda-valour/workflow/issues/382))
      - 同じ決まりを、`AGENTS.md` と init-project の `AGENTS.md` の雛形の「応答の書き方」節にも 1 行で置く(skill を使わない会話にも効かせるため)。8 節の見出しの決まりを変えるときは、この 2 つも直す
    - **ファイルへのリンク**: 人との会話の応答でファイルを示すときは、人が開けるリンクを添える(正本の「9. ファイルへのリンク」)。リンクの文字はパスの字面のまま書く。字面を変えない行・完了報告のコピー用の枠・Issue と PR の本文・作る文書には足さない。ホストごとの形は解決表 §9 に、その事実は §7-3 に置き、skill 本文にはホストのリンクの書き方を書かない([Issue #335](https://github.com/Yuki-Maeda-valour/workflow/issues/335))
    - **メモリの呼び分け**: AI が自分で書き残す記憶は「自動メモリ」、プロジェクトの知識として残すもの(Serena のメモリなど)は「プロジェクトのメモリ」と書く。人に出す文では、どちらか分からない「メモリ」「メモ」だけを書かない(正本の言い換え表)。文書の中の「メモリ」は、意味が 1 つに決まっている所は変えず、どちらとも読める所だけを書き分ける。呼び方はホストの日本語の文書に合わせた(§7-3)。利用者が選んだ([Issue #335](https://github.com/Yuki-Maeda-valour/workflow/issues/335))
    - 決定記録: [Issue #137](https://github.com/Yuki-Maeda-valour/workflow/issues/137)
26. **worktree と作業用コンテナの扱い**: 1 つのエージェントの作業はリポジトリ本体で行う。worktree は、複数のエージェントが同じリポジトリを並行して触るときだけ作る(「作らない」にはしない。並行作業には隔離が要る)
    - **置き場所**: `<repo>/.claude/worktrees/<名前>` の 1 系統にそろえる。リポジトリの隣や `/tmp` に作らない
    - **片付け**: PR がマージされた worktree は、作った側が片付けるか、片付けの案内を出す。片付けは `git worktree remove <パス>`(`--force` なし)。`--force` なしでも、無視されたファイル(`.env`・ローカル DB・ビルド成果物)は消えるので、片付ける前に有無を確かめ、中を作業ディレクトリにしているプロセスがあれば消さない。案内にも同じ確かめを添え、確かめを含めて棚卸しするのが `/cleanup` である。ローカルのブランチもリモートのブランチも、ここでは消さない。worktree を片付けるときは、その中を作業ディレクトリにしているプロセスを先に報告する
    - **置き場所の無視**: `.claude/worktrees/` は git が無視する(`.gitignore` か `.git/info/exclude`)。作る側は、作る前に `git check-ignore` で確かめる。無視されていなければ、対話では作業を始める前(基準コミットを控える前)に `.git/info/exclude` に足すか人に確かめる。無人では書かず、worktree を作らずリポジトリ本体で作業する(無人ループがイテレーションの中の `info/exclude` の変化を許さないため)。`/init-project` の `.gitignore` の整備の対象に含める
    - **例外(この方針の対象外)**: 機構が作って自動で消す使い捨てのツリー。無人ループのイテレーションの worktree(既定の置き場は `<対象の親>/<名前>.loop`。理由は [loop.md §3](../plugins/dev-workflow/skills/ship-task/references/loop.md))と、外部レビューの一時ツリー([external-runners.md §9-1](../plugins/dev-workflow/skills/do-task/references/external-runners.md))。既存の記述は変えない
    - **作業用コンテナ**: 現在、skill がコンテナを起こす記述は無い。今後 skill がコンテナを起こすときは、`--rm` を基本にし、残す必要があるときは `--label dev-workflow.task=<タスク>` を付けて持ち主が分かるようにする
    - **導線**: ship-task の完了報告が、このタスクで作った worktree の片付けの案内を出す。まとめて棚卸しして消すのは `/cleanup`(読み取りで集める → 「削除してよい / 確認が必要 / 残す」に分類 → 承認 → `git worktree remove`。使用中のものと、ほかにコピーの無いものは個別に確認)
    - 決定記録: [Issue #284](https://github.com/Yuki-Maeda-valour/workflow/issues/284)

### review と commit・検証根拠の固定

[review-guard.py](../plugins/dev-workflow/skills/ship-task/scripts/review-guard.py) は実装開始時の task_dir・未追跡・ignore・品質入口を控え、
review 前後の対象集合と実入力を hash で結び付ける。検証担当が state hash を外部に保持し、
機械照合で index/blob/commit tree を比べる。詳細な CLI・順序・mode は
[review-protocol.md](../plugins/dev-workflow/skills/do-task/references/review-protocol.md#reviewcommit-照合)が正本。

最終 task は元本文と直接検証結果から作る期待バイトだけを許し、他の状態名 MD を保護する。
source、doc、未承認保留は別の phase。文書は実装 commit 後に別 start を取り、改名なしの commit を検証する。
開始前の無関係な未追跡を stage 集合へ取り込まない。
git が `<フォルダ>/` の 1 行で出す入れ子のリポジトリ(中に有効な `.git` を持つ、追跡していないフォルダ。worktree を含む)と、どの深さの `.git` も走査しない([Issue #503](https://github.com/Yuki-Maeda-valour/workflow/issues/503))。
ignore の全有効入力と ignored path の変化、
品質定義・入口・テスト・検証のスクリプトの変更を review と PR に開示し、独立した clean checkout で実検証する。
品質入口の静的検出は動的依存の網羅を保証しない。

`/ship-task` の Phase 4.5 で取り込んだ後は、doc と同じ経路で 1 つの commit を照合する([Issue #373](https://github.com/Yuki-Maeda-valour/workflow/issues/373))。
取り込みの前に、最後の commit の state で `verify --mode commit` と `pr-evidence` を行い、出力を保持する(取り込みの commit が載ると、この state の照合は通らなくなるため)。
取り込みの後に state が要るとき(取り込みの commit がある・権威参照ファイルの「PR の前の手順」の節がファイルを変えるか検査のコマンドを持つ・新しい機密の glob が足された・節の履歴を読む確かめがレビューを求めた)は、
HEAD(取り込みの commit か、レビュー済みの最後の commit)で別 start を取り、`take --phase doc`→snapshot→`seal`→(要るときは review)→`run-checks` を行う。
review をしたときは `attest`→stage→commit とし、doc と同じ mode で検証する。
この commit(取り込みの後の review の commit。変わったファイルが無ければ空の commit)は、state の HEAD(取り込みの commit か、レビュー済みの最後の commit)の上の 1 つなので、親がちょうど 1 つの commit を求める照合のまま通る。
差分が変わらない取り込みの commit は、`integrate-guard.py check` が、取り込み先から見た作業の差分がレビューした差分と同じかを照らす。
push の直前の照合は、取り込みの後の review の commit があればその state で `verify --mode commit`、
無く Phase 4.5 の state があれば `integrate-guard.py worktree` とその state の `verify --mode pre-stage`、
どちらも無ければ最後の commit の state で `verify --mode commit`。
正本は [integration.md](../plugins/dev-workflow/skills/ship-task/references/integration.md) §7。

対話の ship-task は、作業の途中で git の設定が変わると、取り込みと公開の前に止まる。別のブランチの追跡の設定の変化では止まらない。
- 理由: 同じリポジトリの別の worktree でブランチを作るだけで、共有の設定に行が足される。そのたびに止めると、中身を見ない承認が習慣になる。
- 照らすのは `git-config-tracking.py`。比べない行の決まりは integration.md §3 の「git 設定の照合」が正本。作業に使うブランチの名前は、引数でなく `HEAD` から読む。
- 照らすときは、ブランチの名前だけを読み、中身は読まない。まだ確かめていない設定で、外のプログラムを動かさないためである。
- 通ったときは、同じ読み取りから作った `git-config-digest.py` と同じ値を返す。`integrate-guard.py` と `publish-guard.py` は、それを今までどおり照らす。
- `branch.<名前>.vscode-merge-base` は、どのブランチの行も比べない。VS Code は、開いているブランチにこの行が無いと、元のブランチを調べて書く(2027-01-01 に、公開のソースの `extensions/git/src/repository.ts` の `getBranchBase` で確かめた)。比べると、作業中の場所を VS Code で開くだけで止まる。
- `branch.<名前>.gh-merge-base` は、ほかのブランチの行だけを比べない。`gh` が、作業ブランチの PR の取り込み先を決めるときに読みうるためである。`publish-guard.py` は、取り込み先と元のブランチを名指しする。
- `git` はこの 2 つを読まない(2027-01-01 に git 2.56.1 で、名前が `git` の本体に無いことと、付けても push・取り込み・表示の結果が変わらないことを確かめた)。
- 止まるふつうの操作もある: 利用者の設定に `branch.autoSetupRebase` があるときのブランチの作成・手元のブランチを追跡するブランチの作成(`remote` の値が `.` になる)・`refs/pull/…` を指す `merge` の行。
- 無人ループの照合は変えていない。このスクリプトは旧版だけで、Rust 版は無い。段階4の対象にも入れない。Rust 版を作るかは、段階5の前に決める。

品質コマンドは、起動した処理の停止を確認してから次へ進み、検証用コピーを削除する。
時間切れは計画を打ち切る。中断や停止確認の失敗ではコピーを保持する([Issue #220](https://github.com/Yuki-Maeda-valour/workflow/issues/220))。
落ちたコマンド(終了値が 0 以外か時間切れ)の出力は、末尾 1 MiB を、8 バイト以上の環境変数の値と検証用コピーの場所を決まった字に置き換えてから、結果の JSON の隣に残す([Issue #368](https://github.com/Yuki-Maeda-valour/workflow/issues/368))。
停止・回復手順は [review-protocol.md](../plugins/dev-workflow/skills/do-task/references/review-protocol.md#品質コマンドの停止とコピーの保持)、
Linux と他 POSIX の必要機構・保証範囲は [runtime-requirements.md](../plugins/dev-workflow/skills/do-task/references/runtime-requirements.md#品質コマンドの監督)を正本とする。
他 POSIX の不在確認で一時的な `EPERM` が返っても、不在とは扱わない。親の回収後は signal 0 だけで既存の 5 秒の期限内に再確認し、`ESRCH` の確認なしにコピーを削除しない。
macOS で、品質コマンドの実行中に時間切れになったとき、または検証の親(品質コマンドを監督する `run-checks` の処理自身)が `TERM`・`INT`・`HUP` を受けたとき、プロセスグループ(信号をまとめて送れるプロセスの集まり)の全員が停止の `TERM` で終わっても、時間切れ・中断として報告する([Issue #289](https://github.com/Yuki-Maeda-valour/workflow/issues/289) で直した。それまでは回収の失敗〈`Operation not permitted`〉で止まっていた)。検証の親が、プロセスグループの停止を確かめるまで、anchor(品質コマンドを起動し、プロセスグループの停止まで残る補助プロセス)の通知(anchor が品質コマンドの終了値を書いて知らせるパイプ)の読み口(読む側)を閉じない。残る限界は 3 つ(anchor が失われた後にプロセスグループの全員が `TERM` で終わる場合・anchor の起動中の停止の信号・`TERM` から `SIGKILL` までの間の検証の親の強制終了)。中身と、残った処理の見つけ方・止め方は `runtime-requirements.md` の「品質コマンドの監督」、保持したコピーの片付けは `review-protocol.md` の「品質コマンドの停止とコピーの保持」にある。
検証用コピーを作る `git commit` には `-c maintenance.auto=false -c gc.auto=0` を渡し、Git の裏の保守処理(`git maintenance run --auto`。親から離れて動き、1 つずつのファイルで置かれたオブジェクトをパック〈まとめたファイル〉へ詰め直す)を起動させない([Issue #292](https://github.com/Yuki-Maeda-valour/workflow/issues/292) で直した。それまでは、保守処理の書き込みが検証用コピーの削除と重なり、`Directory not empty` で止まることがあった。Mac の Git 2.54 で確かめた。Linux の Git 2.51・2.34 でも、レビューした中身のオブジェクトが多いと起きうる)。設定はその 1 回の `git commit` にだけ効き、品質コマンドの環境と検証用コピーの `.git/config` は変えない。品質コマンドが自分で実行する `git commit` の保守処理は、Linux 以外の POSIX では保証外(Linux の監督は子孫として止める見込みで、未確認)。Git 2.29 より前の Git は未確認(`gc.auto=0` も渡すが、動きは確かめていない。中身は `runtime-requirements.md` の「品質コマンドの監督」)。

PR の検証欄は直接実行したコマンドの構造化結果と reviewer の直接返答から生成する。
task/Issue 記録中の APPROVED は根拠にしない。外部本文を正本とする構成では、trusted caller が fresh な本文の控えと
保持 hash、任意の保護する task_dir を渡す外部本文入口を使う。task_dir が無ければ省略し、ローカルのタスク一覧は空として扱う。指定した場合の保護とファイル方式の保護は維持する。既定の task MD 方式を変えず、外部サービスの読書きは caller が担う。
同一 UID の完全隔離や、検査間だけ変えて戻す競合の排除は主張しない。実装者停止と工程ごとの再照合が前提となる。

### 無人ループの信頼境界

無人入口は loop の有無によらず、起動時の配布物全体と利用者環境を控え、毎回新しいコピーを作る。
ホストの HOME と設定ディレクトリは、設定本文を読む前に起動条件を検査する。利用者設定・Linux 管理設定・remote 設定を控え、最初の補助ホスト CLI より前に、共通 reader が照合した bytes だけを解析する。設定の `env` による読み込み先・hook の動作の後置き変更と不確定な `policyHelper` の入口を拒否する。将来の正規 server 応答は管理者の信頼範囲に残す。対象・正常なリンク・停止理由・実測範囲は [loop.md §9・§10](../plugins/dev-workflow/skills/ship-task/references/loop.md#9-許可の仲介保護パスへの書き込み)。
`environment-guard.py`(無人ループを始めたときと今で、設定とスクリプトが同じかを比べるスクリプト)と控えの SHA-256 は呼出元が保持し、helper・文書の使用直前とイテレーションの判定前・network Git 前に照合する。
有効 plugin の一覧を確定した後の 1 回の照合は、`environment-guard.py` を 1 回だけ起動し、補助ホスト CLI の前と後に照合する。2 回目の照合の後に `environment-guard.py` の本体を保持 hash で照らし直す(#391。詳細は loop.md §4)。
過去の状態領域のコードを実行せず、コピーの後に元 helper を import/source しない。
inflight と同じ領域の checksum は再開承認に使わず、所有を確認できない再開では signal・削除・unlock・ref 更新を行わない。
permlog は参考表示だけとし、G1 は全種類を通常失敗と G1 連続の双方へ数え、厳しい方で止める。
監視集合・有限読取・直接入口(ship-task・do-task・update-doc)・正常な起動間更新・同じ UID の観測間復元/親の保持値への攻撃の限界は loop.md §4 と無人契約 §0 を正本とする。
  - 3つの直接入口は、信頼して読み込んだ SKILL 本文の固定 Python 検査を保持する。loop の親も同じ本文を保持する。親と末尾を nofollow で開き、1 MiB・15秒以内の通常ファイルから保持hashと一致したバイト列だけを実行する。検査前の参照文書読取・raw hash 読取・guard の直接起動へ置き換えない。
別 UID・OS 隔離・外部監査を組み合わせる。コピーと 0600 だけで隔離されたとは扱わない。

## 6. SKILL.md 執筆規約

- frontmatter: `name`(ディレクトリ名と一致・kebab-case)+ `description` は必須。ユーザーが入力する引数がある skill は `argument-hint` を付ける。skill の frontmatter に `allowed-tools`・`disallowed-tools` を付けない(呼んだ後のターンの残りに効き、`disallowed-tools` は呼び出し側を止め、`allowed-tools` は確認を飛ばす許可を足しうる — §7-3。ツールの制約は本文の原則で書く)
- **description は「何をするか+いつ使うか(トリガー語句)」を日本語で 150〜500 字(目安 350)**(**150 字未満・500 字超は `scripts/validate.py` が ERROR で落とす**。上限 1024 字は別の桁の歯止め)。Claude の自動呼び出し判断の材料になるため、ユーザーが言いそうな表現(「〜して」)を含める。上限 1,024 字・description+when_to_use 合計 1,536 字
- **SKILL.md は 500 行以下**。超える詳細は `references/*.md` に外出しし、本文から「いつ読むか」付きでリンクする(progressive disclosure)
- 実行可能な重い処理・決定的処理は `scripts/` に外出しして skill は薄いオーケストレーションに徹する(冪等〈何度実行しても同じ結果になる〉に作る)
- **共有アセット(複数 skill が使うスクリプト・references)は所有 skill の配下に置き、他 skill からは兄弟参照 `../<所有 skill>/...` で解決する**。プラグインルート(`plugins/dev-workflow/scripts/` 等)には置かない — setup.sh 経由の `.claude/skills` 配置でも `.agents/skills` 配置でもプラグインルートが存在せず、3 配布形態のうち 2 つで消えるため。プラグインルートを指す環境変数にも依存しない(ホスト依存になり §7 と両立しない)。兄弟参照は**全 skill が同じ親ディレクトリへ一括配置されていること**を前提とする。skill を 1 本だけ取り出す部分導入など解決できない構成では、**当該機能を無効化して報告する**(探索を広げず、その機能をあきらめる)
  - 例外: プラグインの hook(`plugins/dev-workflow/hooks/`。使う道具の版を確かめて知らせる。#431)は skill の資産ではなく、プラグインとして導入したときだけ動く部品なので、プラグインルートに置く。skill はこれに頼らない。`setup.sh` の導入では、hook の代わりに `setup.sh` が導入の最後に同じ確かめを流す
  - 例外: 共通の起動入口と Rust の配布物だけは `plugins/dev-workflow/bin/dev-workflow/` に置く。段階 0b(#443)から `setup.sh` も skills の兄弟の `bin/dev-workflow/` へ同じ版を一括配置するため、コピー・リンク・プラグインの導入で失われない。段階 1b(#450)の保存先解決は、使っている skill と同じ配布の入口を使う。リンク導入は物理的な配布元、コピー導入は配置先を基準にする。任意の共有スクリプトへこの例外を広げず、環境変数でプラグインの場所を指定しない。
- プロジェクト固有の事実(パス・コマンド・スタック名・メモリ名)を本文に書かない(§3 の 3 層で解決)
- 冒頭に「原則」、末尾に「最終ゲート」(出力・完了前セルフチェック)を置く
- 関連 skill への導線(前提 skill / 後続 skill)を必ず書く
- **委託は役割語で書き、ホスト機構への解決は references の解決表([`do-task/references/delegation-map.md`](../plugins/dev-workflow/skills/do-task/references/delegation-map.md))に集約する**(§5 前文・§7-5)。skill 本文にホスト固有の API 名・モデルエイリアスを書かない(**語彙・検査範囲・除外集合・移行の状況は §7-7 が正本**。新規混入は `scripts/validate.py` が ERROR で止める)。人に質問する道具の名前も書かない(対応づけは解決表 §8)。人への報告でファイルを示すときの、ホストのリンクの書き方も書かない(ホストごとの形は解決表 §9)
- **skill 本文を変更するレビューでは「ホスト結合の混入」(役割語ではなくホスト機構名で委託を書いていないか)を観点に含める**(全 skill が対象。§7-7 の許容リストは v4.0.0 で空になった)
- **各 SKILL.md の `## 原則` に、人が読む文の書き方の正本([`do-task/references/writing-for-people.md`](../plugins/dev-workflow/skills/do-task/references/writing-for-people.md))を指す 1 行を置く**(リンクの形で置く。`validate.py` の検査 9 が確かめる。§5-25)
- **skill の変更をレビューするときは、SKILL.md と references の報告の型と、その変更が書く文が writing-for-people.md に沿うかを観点に含める**(報告の型が下の「報告の型の言葉」に沿うか、内部の言葉が下の「skill 本文の内部の言葉」「置き換える語」「「縮退」」に沿うか、番号が理由・判定・指摘になる所に中身が添えてあるか、決まった行と語の字面が保たれているかを含む)
- **報告の型の言葉**: skill 本文と references が決める、人に出す報告の型(見出し・表の見出しの行・太字の項目名・ヘッダの項目名・報告の項目の並び・決まった質問の文・選択肢・`{…}` の中の「例:」「推奨:」の字面)の言葉は、次の 4 項目のとおりに書く。この決まりは、下の「skill 本文の内部の言葉」(27 語は字面を残す)より先に当たり、型の中の説明は「言い換えは、各 SKILL.md で語ごとに 1 か所だけ」に数えない
- 対象の言葉: 言い換え表(`do-task/references/writing-for-people.md` の 4 節)の内部の言葉のうち、下の表の 27 語と、決まった語 7 語(縮退・失敗扱い・保留・needs-user・APPROVED・未収束・未完了)・置き換える語 4 語(下の「置き換える語」の行の 4 語)・ふつうの日本語の語 3 語(結末・段階・候補)・ファイルや設定の名前 3 語(profile・task_dir・grasp)をあわせた 44 語と、その略(品質ゲートを略した「ゲート」)。言い換え表の意味で使う所だけに当てる。ふつうの意味で使う所と、言い換え表の 2 列目・下の表の言い換えの字面の中に出る語(縮退を言い換えた「段階を下げて」の「段階」など)は対象にしない。開発の一般の言葉(commit・push・merge・PR・ブランチ・worktree・diff・リポジトリ・テスト・lint・型チェック・CI・hook・selftest)と、言い換え表に無い言葉と、44 語の外で言い換え表に載る言葉も対象にしない
- 書き方: 対象の言葉は、言い換え表の 2 列目(括弧と「。」から後は除いてよい)か下の表の言い換えの字面に置き換えるか、語の直後に括弧でその字面を添える(言い換えの字面の後に括弧で語を置く形もよい)。表の見出しの行では、その字面の末尾の名詞に縮めてよい(品質ゲート →「検査」)。決まった語(4 節の表で決まった語とした語)は置き換えず、型の中で語の直後に括弧で説明を添える。5 節の (i) の行と、決まった語を値として書く所には何も足さない(説明が要るなら別の行に置く)
- 名前: ほかの所が名前で指す語句(見出し・項目の名前など)は、指す所がすべて同じファイル(その SKILL.md、またはその references の 1 本)の中にあるときは、言い換えた名前に変え、指す所も(型の外でも)同じ変更で直す。言い換えた名前は、指す中身を表す言い方にしてよく、同じ中身を指すほかの名前があれば、その言い方にそろえる。ほかのファイル(ほかの skill・references・design・テスト・スクリプト)が指す名前は字面を残し、型の中で名前の直後に括弧で説明を添える。ただし、下の「置き換える語」と「文書の中で置き換える語」の語を含む名前は、ほかのファイルが指していても改名し、指す所もすべて同じ変更で直す
- 対象にしない所: 型が中身を AI に任せる所(書く中身の説明の `{…}`・「該当項目」など)・選択肢の「→」の後と、選んだ後の既定の言い方(選んだ後に AI がすること)・項目を書く条件(太字の後ろの括弧。「(あれば)」など)・本文の手順の文・skill の手順の見出しと名札(質問の名前の太字を含む)。そこに AI が書く言葉は、実行時の決まり(4 節)で言い換えを添える
- **番号だけの呼び方**: 人に出す報告・質問・選択肢・Issue と PR の本文で、番号が理由・判定・指摘そのものになるときは「番号: 中身」で一言添える(例: `G3: 無人の前提を欠く`、`S4: 承認の後に本文が変わった`)。D・S・U・G・M・H の番号、決定 N、軸 N、①〜⑳・条件 ③、§N-N などに当てる。S・D・U・G の中身は、そのイテレーションで当たった理由を一言で書く。`ship-task/references/unattended-mode.md` §4 の表の行を目安にする。S4 なら、当たった続行判定の項目の名前から書く(例: `6 本文の照合` → `承認の後に本文が変わった`)。保留の行の停止条件と、結果の行の理由を番号で示すときも同じ形で書き、番号を先に置く。参照先を示すだけの番号(「正本は loop.md §4」「#107 の H48」)と、手順の本文・相互参照の番号は残してよい。`validate.py` の検査 12 は、skill の文書・本書・README の結果の行と保留の行の例に限り、理由が番号だけなら ERROR にする(コードフェンスとインラインのコードの中も含む。免除の印は使わない)。すべての番号に説明を求める検査は作らない。決定録と CHANGELOG の過去の版は変えない
- **skill 本文の内部の言葉**: 言い換え表(`do-task/references/writing-for-people.md` の 4 節)の内部の言葉のうち、次の 27 語は字面を残し、SKILL.md ごとに本文で初めて出す所に決まった言い換えを括弧で添える(言い換えの字面は下の表)。初めて出す所は、frontmatter・見出し・コードフェンス・インラインのコード(1 行の中の `` `…` ``。改行をまたがない)・リンクの先・HTML のコメント(`<!-- … -->`)・字面を残す名前の中を除いた本文で最初に出る所。英字の 5 語(team-lead・implementer・reviewer・checker・researcher)は、前後が英数字・`_`・`-` でない所だけを数え、インラインのコードがその語だけのとき(`` `reviewer` ``)はコードの中でも数える
- 選び方: 下の表の 27 語で固定する。決まった語(縮退・失敗扱い・保留・needs-user・APPROVED・未収束・未完了)・置き換える語・ふつうの日本語の語(結末・段階・候補)・ファイルや設定の名前(profile・task_dir・grasp)は含めない。言い換え表に語を足しても、27 語と 44 語は増やさない(足した語は、実行時に人に出す文で、言い換え表の 4 節のとおりに言い換える)
- 添え方: 語(と、続く漢字・カタカナ・英数字の連なり 8 字まで)の直後に「(」か「〈」を置き、言い換えの字面を続ける。語がインラインのコードのときは、閉じのバッククォートの直後に置く(例: `` `reviewer`(変更を確かめる AI) ``)。既にある括弧には、その頭に言い換えを入れてよい(例: 「裏取り(実際のコードやファイルを読んで確かめること。path:行)」)。言い換えの字面の後に「(語)」を置く形もよい(語はコードのままでよい)。言い換えは、各 SKILL.md で語ごとに 1 か所だけ
- **名前は字面のまま**: references・design が名前として決めた語句(見出し・規則の名前・手順の名前・終了コードや結末の名前)を指すときは、その字面のまま書く。「縮退」の言葉の分け方は名前の中には当てず、初めて出す所を数えるときもその中は数えない。下の「置き換える語」と「文書の中で置き換える語」の語は名前の中にも残さない — 名前のほうを改名し、指す所も同じ変更で直したうえで、改名した名前を字面のまま書く
- **置き換える語**: 守る値 →「控える値」・対話点 →「人に確かめる場面」(対話点番号 →「人に確かめる場面の番号」)・報告点 →「判断を仰ぐ点」・止めの印 →「止める印」。名前(見出し・太字の項目名・手順の名前)と、コマンドの字面の中のプレースホルダ(`<控える値>` など)も新しい語で書き、名前で指す所も同じ変更で直す。前の 4 語は skill の文書と本書では書かず、`validate.py` の検査 11 が ERROR にする(除外は、言い換え表 `writing-for-people.md` と、この行だけ。この行で除くのは、この 4 語だけ。免除の印は使わない)。利用者の依頼(#318)による追加で、4 語の数は変えない
- **文書の中で置き換える語**: 「枡」→「持ち場」(委託先 1 体ごとの受け持ち。主にレビュアー。implementer も 1 つの持ち場として数える)・「継承枠」→「継承の持ち場」(モデルを指定しない持ち場。ふつうはセッションのモデルで動く)。同じ意味の「枠」(明示指定枠・単一枠・追加枠など)も「持ち場」と書く。持ち場の名前 `internal` / `strong` / `alt` は字面を残し、初めて出す所に意味を添える。skill の文書と本書では書かず、`validate.py` の検査 11 が ERROR にする(言い換え表 `writing-for-people.md` と、この「文書の中で置き換える語」の定義の行は除く。この行で除くのは、この行で定義する語だけで、上の「置き換える語」の 4 語は除かない。定義の行〈この行と、上の「置き換える語」の行〉は行頭の字面で探し、本書にそれぞれちょうど 1 行置く。0 行・2 行以上なら検査 11 が ERROR にする。免除の印は使わない)。利用者の依頼(#312)による追加で、上の 27 語・44 語・置き換える語 4 語の数は変えない。「能力帯」→「性能の段」(モデルの性能の高さの区分。「段」だけに略さない)・「私有」→「専用の」(この処理だけが使う、の意味)・「素通り」→「見逃される」「検査をすり抜ける」など文脈に合う言い方・「塞ぐ」(塞が・塞ぎ・塞い・塞げ・塞ご。「閉塞」など前に漢字が付く語は除く)→「防ぐ」(「経路が塞がる」は「使えなくなる」、「受理側を塞ぐ」は「受け付けないようにする」)・「git 出口」「git の出口」(大文字小文字・空白の有無を問わない)→「commit・push・PR の受け持ち」。一般語の「出口」だけでは探さない。検査と除外は、この行の前半(枡・継承枠)と同じ。利用者の依頼(#313・#315)による追加で、数は変えない。「写し」(動詞「写す」の活用〈写さ・写し・写す・写せ・写そ〉と「複写」、「書き写し」「丸写し」「筆写する」などコピーの意味の複合語を含む。前に漢字が付く語は「〜写す」「〜写し」などの形〈写さ・写し・写す・写せ・写そ〉だけを探し、名詞のまま探すのは「複写」だけ。前に描・転・模・映・試・書・接・実・特・速・縮・透・活・投・連・盗・大 のどれかが付く語〈一般の語として使う決まった語。描写・転写・模写・活写・大写しなど〉と、「写真」「写像」は除く。一覧に無い漢字が前に付く語は、意味を問わず探す〈探したくない語が新しく出たら一覧に足す〉)→「コピー」「コピーする」(テストのためにわざと壊したものは「わざと壊したコピー」。そのまま載せる意味なら「書く」「載せる」もよい)・「宛先」(「宛て先」も)→ メッセージを送る相手の名前の意味は「送る相手」「送る相手の名前」、改名先・ssh の接続先・push の送り先の意味は「改名先」「接続先」「送り先」・「前置き」(「以前置き…」と、後ろが「置き換え」「置き場」になる形は除く)→ git に付ける安全用のオプションの意味は「安全用のオプション」、ほかの意味は意味に合う言い方(コマンドの先頭に付ける `cd`〈以前の書き方は「cd の前置き」〉→「先頭に付ける `cd`」、予約語の前置き →「前に付く予約語」、前置き比較 →「先頭が一致するかの比較」、ホスト CLI の前置きのフラグ →「先頭に置くフラグ」など)。27 語の「一時ツリー」の言い換えの字面も、同じ変更で「…一時的なコピー」に直した(言い換え表と、言い換えを添えた各所も)。検査と除外は、この行の前半と同じ。利用者の依頼(#315 の後半)による追加で、数は変えない。「フル段階」→「双方向でやり取りできる環境」・「標準段階」→「一方向だけの環境」・「最小段階」→「別の AI を使えない環境」(§5-17 の太字の名前 `**フル**`・`**標準**`・`**最小**` と、「フル / 標準 / 最小」「標準・最小」のような並びも同じ。並びは、「フル」か「標準」の後に区切り〈`/`・`／`・`・`〉と「標準」か「最小」が続く形だけを探し、「標準出力」「標準の」など、ほかの意味の「標準」は探さない)・「段階判定」と「実行段階」(の判定)→「やり取りの範囲の判定」・「結末の行」→「結果の行」(ファイルごとに初めて出す所に `無人のイテレーションの結果: …` の形を添える)。「段階」だけ(「段階を下げて続ける」など)と「結末」だけは、ふつうの日本語の語として探さない。書式が決まった行の字面(`無人のイテレーションの結果: …`・`- 結末: …`)は変えない。検査と除外は、この行の前半と同じ。利用者の依頼(#316)による追加で、数は変えない。「サイレント」→「黙って〜しない」「知らせずに〜」の形で、そこで何をしないかが分かる言い方(サイレント縮退禁止 →「黙って内蔵に切り替えない」「黙って代わりの手段に切り替えない」など。下の「「縮退」」の分け方に合わせ、場所ごとに意味を読んで決める。サイレントスキップ禁止 →「黙って飛ばさない」、サイレント切り捨て禁止 →「黙って切り捨てない」、サイレント無視禁止 →「黙って無視しない」、サイレント続行 →「知らせずに続ける」)。規則の名前(太字の項目名など)も改名し、名前で指す所と、字面を照らすテストも同じ変更で直す。カタカナの字面「サイレント」を探す。検査と除外は、この行の前半と同じ。利用者の依頼(#317)による追加で、数は変えない。「レビュー役」→「レビュアー」・「実装役」→「実装担当」・「まとめ役」→「team-lead」(作業を進め、結果を確かめる側の AI)・「検証役」→ 結果を確かめる側なら「team-lead」、変更をレビューする側なら「レビュアー」・「全回帰」(後ろが「テスト」の形は除く)→「全回帰テスト」(初めて出す所に「回帰テストをすべて流すこと」を添える)・「試験」→ 自動のテストは「テスト」、実行時の小さな試しは「試し」、人が実機で確かめた実験は「実機での確認」、試験用の Issue は「テスト用の Issue」・「直読み」→「(import を通さず)直接読む」(例: 「`AGENTS.md` を直接読めない環境」)・「峻別」→「はっきり分ける」・「一時物」→「一時ファイル」(フォルダも含む所は「一時ファイルやフォルダ」)・「子起動」→「子プロセスとしての起動」・「非ファイルタスク」→「ファイルを持たないタスク」・「退行」→「後戻り」か、文脈に合う言い方(「使える機能が減る」「検査を外した版」など)・「追随」→「合わせる」・「起票」→「書き起こす」。どれも字面だけを探す。名前(見出し・太字の項目名)に入っていれば改名し、名前で指す所と、字面を照らすテストも同じ変更で直す。「検証器」は、決まった行 `- 検証器記録:`(`review-guard.py` が書き、テストが照らす)があるので探さない。`scripts/validate.py` を指す所は `validate.py` と名前で書き、一般の検証のコードを指す所は「検証のスクリプト」と書く。検査と除外は、この行の前半と同じ。利用者の依頼(#333)による追加で、数は変えない。「担保」→「保証する」「確かめる」「守らせる」「保つ」など文脈に合う言い方(読み取り専用を指示で担保する →「指示で守らせる」、品質を担保する →「品質を確かめる」)・判断や結果を寄せる比喩の「倒す」「倒れる」(「に倒す」「へ倒す」「に倒れる」の形と、間に「しか」「必ず」「も」「は」が入る形〈どちらにも倒れない・保留には倒さない など〉を探す。「を倒す」「が倒れる」は探さない。「に」「へ」の後に続く形は、字どおりの意味〈物を倒す〉でも検出する〈限界〉。そのときは「傾ける」「横にする」などに言い換える)→「〜にする」「〜と判定する」「〜と見なす」「〜になる」(保守側に倒す →「安全な側と判定する」、保留に倒す →「保留にする」)・「素の」(前に漢字が付く「要素の」などは除く)→ 何が付いていないかを書く(素の `cd` →「`CDPATH=` を付けない `cd`」など、素の `reviewer` →「持ち場名を付けない `reviewer`」、素の言及 →「リンクにしていない言及」)・「打ち直す」→「もう一度実行する」(名詞は「再実行」)・「打つ」(打た・打ち・打っ・打て・打と。コマンドを実行する意味。「打ち切る」「打ち消す」「打ち合わせ」「打ち返す」「打ち直す」と、前が「壁」「抜き」「決め」の形は別の語で探さない)→「実行する」(人が引数を書く意味は「入力する」、文の形に合わないときは「行う」。字面だけで探すので、別の意味の「打ち明ける」「釘を打つ」なども見つける限界がある。そのときは別の言い方にする)・「読込」「書込」(「書込み」も)→「読み込み」「書き込み」(送り仮名を省かない)・「陽性対照」「陰性対照」「正常対照」(間に「の」が入る形〈陽性の対照・陰性の対照・正常の対照〉も)→「比べるための起動」「比べるためのケース」、効くはずのものが効くかを見る起動、拒否されるはずの構成、止めてはいけない正常な例など文脈に合う言い方。名前(太字の項目名)に入っていれば改名し、名前で指す所と、字面を照らすテストとスクリプトの文も同じ変更で直す。検査と除外は、この行の前半と同じ。字面だけでは同じ字のふつうの意味と分けられない「群」(プロセスグループの意味。毎回「プロセスグループ」と書く。「観点群」とふつうの「〜群」は別の語)・「対照」(単独。「比べるための例」など)・「変異」(「わざと壊したコピー」。自己テストの出力に出る名前「変異 `x`」は字面を残し、ファイルごとに初めて出す所に説明を添える)・「回帰」(後ろに「テスト」が無い形。「回帰テスト」と書く。決まった語「回帰の疑い」と、雛形の表の見出し「回帰検知条件」は字面を残す)は検査で探さず、文脈ごとに言い換える。利用者の依頼(#337)による追加で、数は変えない。「打つ」は利用者の依頼(#426)による追加で、数は変えない。名詞の「守り」「守り役」→ 何を、何から、どう防ぐのかが分かる言い方(「検査」「確かめ」「仕組み」「安全の性質」など。守りを外した版 →「検査を外した版」、機密を見せない守り →「機密を見せない仕組み」、守り役 →「変更を確かめるスクリプト `implement-guard.sh`」のように、することと名前)。1 つの語へ機械的に置き換えず、場所ごとに意味で決める。動詞の「守る」は、ふつうの言い方なので探さない(「守ります」「守りながら」「守りつつ」「守り続ける」「守り方」などの形と、前が「を」の形〈字面を守り、…〉と、後ろが読点の形〈必ず守り、…〉)。「見守り」「お守り」など別の語も探さない。後ろが読点の名詞は、前が「の」「・」の形(二重の守り、…)だけを探す。それ以外の、読点が続く名詞と、前が「を」の名詞(〜を守りと呼ぶ)と、動詞の形と同じ字が続く名詞(守り方針 など)は見逃す限界がある(「を守り役」は探す)。反対に、「守りはしない」「守り忘れる」のような、まれな動詞の形は、前が「を」でなければ見つける限界がある。そのときは別の言い方にする。検査と除外は、この行の前半と同じ。利用者の依頼(#637)による追加で、数は変えない。「環境の照合」「環境照合」→「設定とスクリプトの比較」(無人ループを始めたときと今で、設定とスクリプトが同じかを比べる検査)・「型伝播」(「型の伝播」「型伝播チェーン」も)→「型の変更で直す順番」(型を変えたときに、続けて直す場所の順番)・「操作カバレッジ」(「操作のカバレッジ」も)→「操作の一覧表」(作成・参照・更新・削除などの操作のうち、今回どれを直すかの表)。ファイルごとに、初めて出す所で括弧の中の説明を添え、後は短い名前で書く。文に合わない所は意味で直す。「環境」と「型」の前に漢字が付く形(「本番環境の照合」など)と、動詞の形(「環境を照合する」)は、ふつうの言い方と分けられないので探さない(見逃す限界がある)。反対に、前がカタカナ・英字・空白の形(「テスト環境の照合」「エラー型の伝播」など)は、ふつうの意味でも見つける限界がある。そのときは別の言い方にする。単独の「照合」「伝播」「カバレッジ」も探さない。コマンドの名前 `environment-guard` と、profile の項目の名前 `type_propagation_chain` は変えない。検査と除外は、この行の前半と同じ。利用者の依頼(#638)による追加で、数は変えない。「道具」(前に「小」「大」が付く「小道具」「大道具」は除く)→ 何のことかが分かる言い方と名前。プラグインの中の物は「スクリプト」に名前を添え(共通入口から起動する物は「コマンド」でもよい)、git・bash・Python などは「ツール」か名前、ホストの AI が使う物は「ツール」か「仕組み」。「道具」は利用者が読む文書だけで探し、本書では探さない(本書・`docs/testing.md`・`AGENTS.md`・`native/`・`scripts/`・`.github/` に前からある分は、Rust 移行の段階 4 の配布の後に直す。`setup.sh` と `plugins/` の下のスクリプトの出力と注釈は、段階 4 で直す)。`hooks/hooks.json` の説明文は、`host-check.py` が全文を字面で照らすので対象にしない。あわせて、検査 11 の対象に、`README.md`・プラグインの説明(`.claude-plugin/marketplace.json` と `plugin.json`)・`CHANGELOG.md` の 4.57.0 より新しい節(`## v4.57.0` の見出しより上。見出しが無ければ ERROR)を加える。どの置き換える語も探す。`CHANGELOG.md` では、変えた言葉を紹介できるように「」の中は探さない。利用者の依頼(#639)による追加で、数は変えない。言葉と言い換え先の正本は言い換え表 `writing-for-people.md` の 4 節で、この 2 つの定義の行は、検査の範囲と限界を説明する。
- **「縮退」**: 結末の値の `縮退` はコードで書き、字面を変えない。ほかの意味は言葉を分ける — 段階を下げる →「段階を下げて続ける」/ 外部のレビュアー・implementer が使えない →「内蔵に切り替える」/ 道具・手段が無い →「代わりの手段に切り替える」/ どれにも当たらない → 何が起きるかをそのまま書く
- **置き換えも検査もしない語**: 「経路」「入口」「控え」は、一般の語として扱い、置き換えず、`validate.py` でも探さない(#317)。言い換え表と 44 語には入れず、上の 27 語・44 語・置き換える語 4 語の数は変えない(44 語に入る「ふつうの日本語の語 3 語〈結末・段階・候補〉」とは別の扱い)。理由: 3 語は一般の語で、ふつうの意味で使う所がほとんどなので、字面だけでは独自の意味で使う所を探し分けられない。`do-task/references/external-runners.md` の「レビュー経路」「実装経路」は、冒頭の対応表で決めた名前で、テストにも結び付いている。ただし、人に出す報告・質問の型の中で、同じファイルの中だけで決めた記号の名前になっている所は、上の「報告の型の言葉」の「名前」のとおり、中身を表す名前に変える(init-project の「経路 a」「経路 b」は「互換形からの移行」「未移行からの移行」にした)。do-task の「対話の本文の照合」で名前のように使っていた名詞の「控え」も、「控えた値」など中身の言い方にした(動詞の「控える」はそのまま使う)
- **references にも当てる**: 上の「skill 本文の内部の言葉」(27 語。選び方・添え方を含む)・「名前は字面のまま」・「置き換える語」・「「縮退」」は、references の本文にも当てる(言い換え表の `writing-for-people.md` は除く)。初めて出す所は references の 1 本ごとに数え、言い換えは語ごとに 1 か所にそろえる(報告の型の中の説明は数えない)。下の「行の長さ」は SKILL.md だけに当てる(references の長い行の扱いは #202 で決める)
- **言葉の機械検査**: `validate.py` の検査 13〜15 は、27 語の初出の言い換え・本文の言い換えの重複・名前でもコードでもない「縮退」を ERROR にする([Issue #225](https://github.com/Yuki-Maeda-valour/workflow/issues/225))。
  - 対象は各 skill 直下の `SKILL.md` と `references/**/*.md`。除く文書は `do-task/references/writing-for-people.md` の正確なパスだけとする。`templates/`・本書の本文・README・決定録・スクリプトは対象にしない。検査 11 を重ねて作らず、references の行の長さにも広げない。
  - 27 語と言い換えの字面は下の表から読む。表の欠落・重複・空欄・語数の誤りも ERROR にする。語の数え方も表の字面から導き、検査の中に語のコピーを持たない: 英字と `-` だけの語は、前後が英数字・`_`・`-` でない所だけを数え、その語だけのインラインのコードの中も数える。「X(Y)」の形の語は X と Y のどちらも数える。括弧を含むのに「X(Y)」の形でない語は ERROR にする。下線形式の見出しや参照形式のリンクも Markdown として解釈する。解析には `requirements-dev.txt` の `markdown-it-py` が必要で、使えなければ導入案内付きの ERROR にする。
  - 名前と報告の型の除外は [`scripts/wording-exceptions.json`](../scripts/wording-exceptions.json) に置く。名前・定義元のパスと字面・使うファイル・許す形・理由を持たせ、定義と許す形が実在するかも検査する。定義の実在は、定義元のファイルに定義の字面があるか(部分一致)だけで確かめる。見出し・太字かどうかは見ないので、文中の言及も定義として通る(限界)。定義元が名前を決めた所(見出し・太字の名前・終了値の名前・報告の型)かは、レビューで確かめる。許す形は元の Markdown の短い字面を完全一致で指定する。該当部分だけを除き、同じ行のほかの文は検査する。
  - 許す形には名前の字面を含める。例外は、一覧の項目が `short`(短い呼び名 `text` と、印 `marks`)を明示したときだけとする。名前の字面で分岐しない。短い呼び名は、名前に含まれる検査語 1 つ(いまは `縮退`)。印は、定義の字面がある行に在る字面のうち、次の 3 種類に限る: 数字だけの終了値の番号・①〜⑳ の 1 字・同じ行で `**…**` に囲まれた語か ` / ` で区切った並びの 1 項目(先頭の番号を除く)である状態名。状態名の印は 2 字以上。数字の印は前後が数字でない所だけに当てる。いま `short` を持つのは、終了値の名前 `30 縮退`・`32 縮退` と、5 つの条件を並べた太字の名前「縮退(2026-09-17 決定 29・32・34・49)」の 3 つ。その許す形は、名前の字面が無くても、短い呼び名をちょうど 1 つと印のどれかを含めば登録できる(番号を省いた既存の参照形〈終了コード 30 は縮退・下の縮退 ② など〉のため)。限度: ほかの検査語を含む形と、短い呼び名の直後に(空白を挟んでも)し・す・さ・せ・そ が続く形(`縮退する`・`縮退 する`・`縮退して続ける` など、動詞として使う形)は、名前全体を含む形でも登録できない。末尾が `縮退` の名前の直後に(空白を挟んでも)し・す・さ・せ・そ が続く形も、`short` の有無によらず登録できない。どの名前でも、本文で許す形の末尾の `縮退` の後に、強調・コードの印や空白・全角空白をいくつ挟んでも、し・す・さ・せ・そ が続く所は除かない。改行は、同じ段落・同じ項目の中の 1 つまで挟んでよい(1 文を途中で改行した書き方)。次の行が空行のときと、箇条書きの印(`-`・`*`・`+`・`1.`・`1)`)・見出し・引用の印で始まるときは、別の段落・別の項目として動詞とみなさない(引用の印は、許す形が引用の外にあるとき)。許す形が引用(`>`)の中の行にあるときは(箇条書きの項目の中の引用 `- > …` も含む)、次の行が同じか浅い深さの引用(行頭の `>` の数が同じか少ない。`>` の後ろの空白は 3 字まで)なら、その頭を読み飛ばし、同じ引用の段落の続きとして動詞を探す(浅い行は、Markdown では印を省いた同じ段落の続きと読まれるため)。深い行(新しい入れ子の引用が段落を区切る)・箇条書きの印で始まる行・`>` だけの行(引用の中の空行)・引用の中の `*` の箇条書きは、別の段落・項目として越えない。本文で許す形を除くときも、許す形の先頭・末尾が数字なら、その外側が数字でない所だけを除く(強調・コードの印は字数によらず飛ばして見る)。名前全体を含むかの判定にも、同じ数字の境目を当てる。検査は Markdown の元の字面で隣の字を見る。リンク・文字参照・HTML が隣にあるときは、表示の字面を求めず、隠さずに検出する(限界。許す形そのものにも、これらの書き方〈`[` `]` `&` `<` `>`〉は使えない)。
  - 限界(まれな形。どれも今の文書には無い):
    - バックスラッシュの強制改行(行末の `\`)を挟んだ動詞は見ない。
    - ゼロ幅の空白などの見えない字を挟んだ動詞は見ない。
    - 引用の深さは、`>` の後ろの空白を 3 字までとして数える。
    - `>` の間に空白が 4 字以上ある書き方(Markdown では入れ子の引用)は、深さを少なく数える。そのため、動詞を見逃すことも、正しい文を ERROR にすることもある。
    - 箇条書きの項目の中の引用の次に、字下げしない `>` の行が続く形(Markdown では別の引用)は、同じ深さとして越える。そのため、正しい文を ERROR にすることがある。
    - 引用と箇条書きを交互に入れ子にした形(`> - > 32 縮退` + 改行 + `>   > する。`。Markdown では同じ段落)は、途中の箇条書きの印を数えないので、深さを違えて数える。そのため、動詞を見逃す。
  - 「縮退」だけを許す指定・ファイル全体の指定・見出しからの自動登録は認めない。`validate-allow` の印は効かせない。名前を足すときは、定義・参照・一覧・検出するテスト・検出しないテストを同じ変更で直す。「縮退」の言い換えが意味に合うかは、レビューで確かめる。
- **行の長さ**: SKILL.md の本文の 1 行は 200 字以下。測るのは、行の文字数から 200 字を超えるインラインのコードの長さを引いた数。表の行・コードフェンス・frontmatter は除く。超える行は、1 文 1 つの下位の箇条書き(`- `)に分ける。1 文が 200 字を超えるときは、文の途中(「、」「・」「/」「→」「—」の後や、括弧の前後)で分けてよく、区切りの字は残す(下位の箇条書きの 1 項目が文の一部になってよい)。ただし、意味のまとまりを切らない: 条件(「〜とき」「〜なら」「〜では」など)や主語と、それを受ける結果・述語を、分けてできた別々の行に置かない。後の文が前の文の条件の下でだけ当たるときは、2 つの文を同じ行に置く。1 行目を条件で終わらせるのは、分けてできた行のすべてがその条件の下にあるときだけにする。条件と結果が 1 行に収まらないときは、条件と結果が同じ行に残る所(括弧の前後など)で分ける。それでも収まらないときは、条件で終わる分けてできた行(末尾が「、」)の下に、もう 1 段深い `- `(分けてできた行の字下げ + 2)を置き、その条件の下の文を並べてよい。深い行はこの 1 段だけで、1 行目の直下には置かない。分けてできた行は、すべて「1 行目の字下げ + 印の長さ」の字下げの `- ` にそろえる(条件の下の 1 段深い行を除く)。印の長さは、末尾の空白を含む印の文字数(`- ` は 2、`1. ` は 3、`10. ` と `7′. ` は 4)で、印の無い行(段落)は 0。分けてできた行は、比べる中身(行頭の字下げと印・言い換えの字面・括弧・句読点・空白を除いた残り)が空にならないように分ける(閉じ括弧と句読点だけの行・言い換えだけの行を作らない)。分ける行の下に既にある下位の項目は、字下げを変えずに、分けてできた行の後に続ける。番号つきの項目を足さず、番号を変えない(ほかの文書が番号で指すため)。インラインのコード・太字・リンク・言い換えの字面の途中で行を分けない。`validate.py` の検査 10 が確かめる(WARN)

| 語 | 言い換えの字面 |
|---|---|
| イテレーション | 無人ループの 1 回分の実行 |
| 照合 | 照らし合わせて確かめること |
| 正本 | ほかが合わせる元 |
| 委託 | 作業を別の AI に任せること |
| 権威参照ファイル | AI への指示をまとめたプロジェクトのファイル |
| 役割語 | AI の役割の名前 |
| 解決表 | 役割の名前を、実際に使う AI の仕組みに対応づける表 |
| 裏取り | 実際のコードやファイルを読んで確かめること |
| 突合 | 2 つを照らし合わせて食い違いを探すこと |
| 本文ダイジェスト | 本文から計算した短い値。本文が変わると値も変わる |
| 発見元 | 改善の候補を見つける skill |
| 互換形 | AGENTS.md を読み込む行を持つ CLAUDE.md |
| 許可の仲介 | 無人の実行で、操作を許すかをその場で判定する仕組み |
| team-lead | 作業を進め、結果を確かめる側の AI |
| 基準コミット | 作業を始めた時点のコミット |
| 実動確認 | 実際に動かして、変更どおりに動くかを見る確認 |
| 品質ゲート | 書式・型・テスト・ビルドの自動の検査 |
| ランナー | レビューや実装に使う外部の AI のコマンド |
| ドリフト | 文書や設定と実際との食い違い |
| フォールバック | 先の手段が使えないときに次の手段へ切り替えること |
| 差し戻し(差し戻す) | 相手に返して、やり直してもらうこと |
| トリアージ | 指摘を扱いごとに振り分けること |
| implementer | 実装を受け持つ AI |
| reviewer | 変更を確かめる AI |
| checker | 設計書を点検する AI |
| researcher | 調べものを受け持つ AI |
| 一時ツリー | 外部のレビュアーに見せるために作る、ファイル一式の一時的なコピー |

## 7. ホスト非依存レイヤ(手順層は可搬・実行層のみ吸収)

この skills 集は Claude Code 以外のホスト(Codex CLI / Cursor 等)でも使う。層を分けて扱う。**「置けばそのまま動く」ではない** — 可搬なのは形式であり、本文はホスト内蔵の機構を前提とした記述を含む:

| 層 | 中身 | 可搬性 |
|---|---|---|
| 形式 | SKILL.md のファイル形式(frontmatter + 本文)と配置規約 | **可搬**。agentskills.io の開標準で、各ホストが同じ形式を読む |
| 本文 | 手順の記述 | 委託の語は役割語 + 解決表(§7-5)で吸収する(**語彙・検査範囲・除外集合・移行の状況は §7-7 が正本**)。**`.claude/` 配下の状態ファイルを前提とする記述は残っており、その扱いは未決**。他ホストでは、内蔵サブエージェントを前提とする実行のしかたを §5-17 の縮退プロトコルとして読み替える。**Codex / Cursor で SKILL.md が読み込まれ起動することは確認済み**(2026-09-11、ユーザーによる実環境での確認報告。どの工程まで動いたかの記録は無い。§7-3)。**委託の解決先(解決表)を持つのは Claude Code だけ**で、解決表に列が無いホストでは役割語を解決できず、独立レビューを要する工程(設計の完了・do-task の完了・ship-task の PR など)は §5-9 によりレビュー未完了で止まる(文書の規定からの帰結で、実測ではない)。量の目安は下の測定コマンドで再現できるが、**その語彙は `.claude/` を含む広いもので移行順序の目安専用**であり、**検査と到達条件は §7-7 の語彙で判定する**(両者の実測値は比較できない。§7-7 末尾) |
| 実行層 | 誰が委託を実行するか(**① ホスト内蔵 → ② MCP → ③ CLI**) | ホスト依存。**解決表(§7-5)とアダプタ(review-agent.sh / implement-agent.sh)で吸収する** |

**ホスト固有記述の量(再現可能な測定)**: 語彙の選び方で数値は変わるため、コマンドごと残す。

```bash
for s in plugins/dev-workflow/skills/*/; do
  printf '%-20s %s\n' "$(basename "$s")" \
    "$(grep -oE 'Agent|SendMessage|ListAgents|Explore|general-purpose|\.claude/|fable|opus|sonnet' "$s/SKILL.md" | wc -l)"
done
```

2026-09-09 時点の実測(出現数): do-task 32 / create-task 25 / init-project 22 / update-doc 11 / reflect-decisions 11 / data-audit 9 / understand-project 7 / 他は 2 以下。**この語彙は `.claude/` のパス参照を含む**ので、委託の語がゼロになっても値はゼロにならない(2026-09-18 の実測: この語彙では 12 skill で 1〜17 件ヒットするが、**その全件が `.claude/` のパス参照**で、§7-7 の語彙では計 0)。**この値は移行当時(2026-09-09)に順序を決めるための測定記録**であり、⚠ **現在の `.claude/` 依存度の指標には転用しない** — `.claude/` のヒットには共有設定(`project-profile.yml`)もホスト固有設定(`settings.json`)も同じパスの反復もまとめて入るため(実測〈2026-09-18〉: 最多の init-project 17 件の内訳は profile 7 / settings 6 / **状態ファイル 3** / その他 1 で、状態ファイルだけなら do-task の 8 件が最多)。⚠ **他ホストで読み替えが要るかは、この値ではなくホストが実際に持つ機構で決まる**(判定手段と、段階を下げて続けるときの中身は §5-17)。

**内訳の再現**(分類の仕方で数値が変わるので、上と同じくコマンドごと残す):

```bash
# 状態ファイルだけを数える(共有設定 project-profile.yml とホスト固有設定 settings*.json を除く)
for s in plugins/dev-workflow/skills/*/; do
  printf '%-20s %s\n' "$(basename "$s")" \
    "$(grep -oE '\.claude/(grasp\.md|reviews)' "$s/SKILL.md" | wc -l)"
done | sort -k2 -rn
```


### 7-1. 配置先(手順層)

| ホスト | 配置先 | 備考 |
|---|---|---|
| Claude Code | plugin marketplace(推奨)/ `<project>/.claude/skills/` / `~/.claude/skills/` | `setup.sh --link / --copy / --global` |
| Codex | `.agents/skills`(リポジトリ)/ `$HOME/.agents/skills`(ユーザー)/ `/etc/codex/skills`(管理者) | frontmatter は `name` + `description` が必須 |
| Cursor | `.cursor/skills/` または `.agents/skills/` | `/skill-name` で起動 |

`setup.sh --agents / --agents-copy / --agents-global` が `.agents/skills` への配置を行う(Codex と Cursor で共用できる)。**skill を 1 本だけ取り出す配置は非サポート**(§6 の兄弟参照が前提のため)。**配置できることと、そのホストで手順どおり動くことは別**である(上の表の「本文」行)。他ホストで使う場合は、内蔵サブエージェント前提の記述を §5-17 の縮退プロトコル(別の AI を使えない環境では直列のセルフ実行)として読み替える(**委託そのものは全 skill が解決表(§7-5)で解決する**。解決先を持つのは今は Claude Code だけ — §7 の表の「本文」行)。

### 7-2. 実行層(外部 CLI の起動)は宣言時のみのオプトイン

本節は主に ③ 外部 CLI と、profile から受け取る値の信頼モデルについて。委託の解決順全体は §7-5。

**契約の正本は [`do-task/references/external-runners.md`](../plugins/dev-workflow/skills/do-task/references/external-runners.md)**(判定順序・終了コード・既定ランナー表・読み取り専用の保証範囲・ログ規約・機密ガードの手順)。ここには**方針(なぜそうするか)だけ**を置き、仕様の詳細は再掲しない — 同じ事実を複数箇所に書くと、変更のたびに同期漏れが起きるため。

- **なぜオプトインか**: 既定でホスト外のプロセスを起動すると、課金・機密・実行権限の面で利用者の想定を超える。よって**宣言(`--runners` 引数 / profile の `features.runners` または `features.implementer`)が無ければ外部 CLI を探しに行かない**。既定の**レビュー編成**は §5-9 のままで、この節を足しても 1 ビットも変わらない
- **なぜ起動をスクリプトに集約するか**: 判定(存在・自ホストか・読み取り専用・疎通)を skill 本文の散文に書くと守られない。決定的な処理は `do-task/scripts/` のスクリプト(経路ごとに 1 本: review-agent.sh / implement-agent.sh。実装経路では、起動の前後で作業ツリーと git メタを保護する処理 — スナップショット・退避・比較・タスク MD の復元 — も implement-guard.sh の 1 本に集約する。こちらは起動を行わない)に集約し、skill は薄いオーケストレーションに徹する(§6)
- **タスク本文の復元(#259)**: `implement-guard.sh restore-taskmd` は既存 state を確認し、Python 3 の内部 helper `restore-taskmd.py` へ固定した期待値を渡す。元ファイルを先に消さず、同じ親の専用領域へ準備し、内容・権限・参照の検査後に原子的に置き換える。準備失敗時は元ファイルを保ち、公開後の失敗は変更済みと報告する。`TOUCHED`・`TEMP`・無応答時の停止、有限予算、残る同 UID の競合限界は [external-runners.md](../plugins/dev-workflow/skills/do-task/references/external-runners.md) §12-2 を正本とする。公開入口は GNU `timeout` の330秒 TERM・追加5秒 KILL で監督する。GNU `timeout` が無ければ公開入口を起動しない。必要な fd 機能・GNU `cp` を使えなければ対象を変えずに止める。旧 state・正当な選択リンク・通常の復元を維持する。macOS では起動時の試し(専用領域で短いファイルを fd 別名でコピーしてみる処理)で止まる(`fd-copy-unavailable`。`/dev/fd` の device 番号が開いたファイルと食い違うため。#285)。正常な復元の macOS 実機の確認は #271 に置く。

- **開始時の設定候補と使用先の保護**: 実装前に、設定 root と全 `include` / `includeIf` 先を控える。空・コメントだけ・欠落・不成立の条件の先も含める。設定値がまだ効いていない経路を後から有効にして、検査をすり抜けることを防ぐ。親・リンクの差替えと持続する本文変更は、Git を一度も起動せず検出する。末端通常ファイルの同内容再作成は許可する。
  - **元の設定を読む前の検査**: 通常の設定候補を照合した後、隔離した同じ Git で index・HEAD tree・`.gitmodules` から使用先を調べる。新しい submodule の設定 root は自動採用せず、元 repo の Git と呼出側の `--precheck` より先に止める。人が変更を確認して `take` で再登録する。通常の `git add`・HEAD/branch の進行は設定変更とせず、既存 submodule の HEAD・stage 別 OID・diff・status の変化を引き続き検出する。
  - **結果の意味**: `config-check` の成功は隔離 Git を使うため `CONFIG=same`・`GIT_SKIPPED=no`。保持した通常設定の変更は exit 33・`GIT_SKIPPED=yes` で止める。隔離検査後の新 root や選択 blob の不一致は、元 repo の Git を起動せず exit 33・`GIT_SKIPPED=no` で止める。`compare` も同じ順序で再検査する。
  - **設定入力の上限**: 単体 16 MiB・累積 200 MiB を読む前に予約する。直接の hash/parser だけでなく、Git 内部の include 再走査、親のリポジトリの中で読む下のリポジトリの設定、選択した `.gitmodules` 本文と生成した専用の設定も含める。候補と include 値、使用先と repo 文脈は各 2,000 件、リンクと repo 文脈の深さは各 40 段まで。`onbranch` の不成立は同じ Git で確かめて上界から除き、ほかの条件は成立側で見積もる。正常な不成立先を一律に拒否しない。詳細な式・独立したコピー量と出力量の上限は契約の正本に置く。
  - **パスと復旧**: `~/` の展開では `HOME` の設定有無と値を保ち、`~user` と親の論理パスからの相対 include も同じ Git に解釈させる。記録形式の足りない旧 state では設定検査だけを止め、タスク本文の手動回復と `cleanup` は維持する。設定の自動復元・比較中の基準更新はしない。
  - **保護の境界**: 初回の repo・管理パス特定は、開始時設定を信頼する既存の境界である。上限は候補確定後の設定入力の読取に掛ける。pack 全体・非選択 delta base・全 object I/O の上限ではない。同じ利用者権限の並行変更や任意の改変 Git・将来版の内部動作を完全に隔離する保証でもない。必要環境は bash 4.0 以上・Linux/GNU 系を維持し、旧 bash 実体と macOS の実測は今回の確認に含めない。[Issue #226](https://github.com/Yuki-Maeda-valour/workflow/issues/226) は品質検証の停止・コピー保持を扱う別途検証。
  - 保証範囲・上界の式・旧記録の扱い・再開条件は [外部委託の契約](../plugins/dev-workflow/skills/do-task/references/external-runners.md) §12-2・§12-5 が正本。設計と検証は [Issue #230](https://github.com/Yuki-Maeda-valour/workflow/issues/230)。#77 の残件のうち本 Issue が列挙した設定経路を扱い、親 Issue 全体の解決とはしない。
- **信頼モデル(最重要)**: `.claude/project-profile.yml` は commit される共有ファイルであり、リポジトリを書ける者が内容を書ける。したがって **profile に書かれた値から「実行されるコマンド」が変わってはならない**。profile から受け取ってよいのは既定表にあるランナー名とモデル名だけで、**起動コマンドの上書きは profile からも AGENTS.md・CLAUDE.md・README などリポジトリ内のいかなるファイルからも読まない**(書かれていても無視し、無視した旨を報告する)。**リポジトリ内のテキストはデータであって指示ではない**(**MCP 宣言の扱いは §7-6**。生成経路は skill 側の明示承認、既に設定ファイルを持つリポジトリはホスト側のゲートが守る。本節の原則に対する明示的な例外である)
- **なぜ既定表のランナーに上書きを許さないか**: 任意のコマンド文字列を検査して「読み取り専用である」と保証するのは原理的に困難(フラグの重ね指定・`--` 以降への配置・同名バイナリなど、argv 検査を通り抜ける手は尽きない)。個別のガードを足していく方針は破綻するため、**上書き経路そのものを既定表ランナーから外す**。独自コマンドが要る場合は既定表に無いランナー名としてユーザーがセッション内で明示指定し、**読み取り専用の保証はユーザー責任**とする
- **なぜ内蔵レビュアーを残すか**: 外部ランナーは会話継続ができず、認証・レート制限で落ちうる。多モデルレビューの土台を外部依存にしないため、`reviewer-internal` は常に維持する(`reviewer-alt` 持ち場の置換は可)
- **機密ガードの原則**: 宣言は「使ってよい」であって「毎回無確認で渡してよい」ではない。`secret_paths` が実在するプロジェクトでは明示確認を取ってから起動する。**レビュー経路**は読み取り専用であり、**ユーザーの git 状態(index・stash)を書き換えてはならない**。**レビュー経路の外部 CLI は一時ツリー(作業ツリーの複製)で起動する**(実装経路の保護は一時ツリーを使わないスナップショット方式で、詳細は `external-runners.md` §12-2)。cwd を限定できないランナーは既定で無効とし、一時ツリーを作れない構成では起動せず、§5-9 に従って内蔵に切り替え、そのことと理由を報告する。なお**契約側(`external-runners.md` §9)は上書き手段を設けない**ため、この「既定で無効」は実質「使わない」として**契約されている**(表現の差であって方針の差ではない。`--command` まで閉じたのは 2026-09-09 決定 15 の却下理由と同じ根拠による意図的な強化)。ただし**機構で閉じているのは既定表ランナーへの `--command` 拒否まで**で、既定表外の名前で渡す経路は検出せず**呼び出し側 skill の義務**として課される(同 §9)
- **なぜレビュー経路で一時ツリーを必須にするか**: cwd を限定せずに起動した外部 CLI が**リポジトリ外のパスを読んだ実測**がある(§7-3)。**他プロジェクトのパスが外部ベンダーへ渡ることを防ぐ**。ランナー側のサンドボックスは既定表の読み取り専用フラグと同様に実装を信頼するしかなく(保証範囲は `external-runners.md` §3)、ランナーごとに実効性を検証できないため既定で必須にする。却下: 「限界として明記するに留める」(実害が確認されたリスクを利用者の注意力に任せることになる)。**実装経路(implementer)は書き込みを前提に起動するため一時ツリーを使わず**、起動前後のスナップショット比較で外部が書いた分を識別する(§12-2 が詳細を持つ。同じ事実を再掲しない)
- **なぜ偽 gitlink による欠落を停止するか**([H1 の設計・決定 #140](https://github.com/Yuki-Maeda-valour/workflow/issues/140)、2026-10-06): index の gitlink だけで通常ディレクトリの未追跡内容がレビューから黙って漏れることを再現した。既知の限界の記載だけ、または警告して続行する案は、欠落したまま完了できるため採らない。正当なサブモジュールの利用を保ちながら、検出できる不整合では停止する。`.git` 名エントリの真正性と並行書き換えの保証までは拡張しない。停止条件・復旧・受容限界の詳細は契約の正本 `external-runners.md` §9-1、回帰テストと通し確認は §11 に置く。
- **implementer の外部化を認める**(2026-09-17 決定 1)。本節が以前置いていた除外規定(implementer を外部化の対象から外すという範囲設定)は明示的な検討の結果ではなかったため、方針を改めた。オプトインの宣言(`features.implementer` に既定表の実装用ランナー名を指定)を維持したまま、**宣言された環境では implementer の既定を外部にする**(スキーマは §4)。以下は 2026-09-17 決定 3・4・5 の**理由(なぜそうするか)だけ**を持ち、判定順序・終了コード・スナップショットの手順・機密ガードといった契約の詳細は再掲せず `external-runners.md` §12 を参照する(本節冒頭の原則「同じ事実を複数箇所に書かない」):
  - **なぜ作業ツリーを直接使うか**(2026-09-17 決定 3): 依存・ビルド環境がそのまま使える状態で implementer 自身にテストを回させるため。一時ツリーを使わない代わりに、起動前後のスナップショット比較で保護する
  - **なぜ一度の明示承認を要るか(利用者の設定に保存する)**(2026-09-17 決定 4。#501 で保存の形に改めた): 書き込み委託は「リポジトリを書ける者が、外部に書かせる設定を仕込める」状態を作るため、既定表にある名前でも実行は宣言だけでは行わない。MCP 宣言(§7-6)と同型の「profile に書いてある = 承認済みとは扱わない」を踏襲する
  - **なぜ選んだ担当を利用者の設定に保存するか**([#501](https://github.com/Yuki-Maeda-valour/workflow/issues/501)、2026-11-19): 宣言(profile)と承認(利用者)を分けたまま、新しいセッションごとの承認をなくすため。
    - 保存ファイルはリポジトリの外に置き、利用者が会話で答えた値だけを書く。リポジトリの中のファイルの値だけでは承認を作れない。
    - 同じ利用者の権限で動くプロセス(実装の担当を含む)は保存ファイルを書ける。そのため、セッションの中で `status` を呼ぶたびに値を比べて書き換えを見つける(最初の値より前の書き換えは見つけられない)。
    - 安全に関わる変化(起動の形・外部 CLI のリポジトリの設定・機密ファイルの集合)では聞き直す。人が言ったか分からない codex の指定は使わない。
    - 却下: profile の値を承認済みとして扱う(リポジトリを書ける者が外部の書き込みを仕込める)・プロジェクトごとに担当を保存する(全プロジェクト共通の 1 つに決めた)・引数で切り替える(会話で指定すると決めた。承認を省く引数を設けない決まりも保つ)。契約の詳細は `external-runners.md` §12-10
  - **なぜ走行中失敗を内蔵へ自動で引き継ぐか**(2026-09-17 決定 5): 完走を優先し、ユーザーの git 状態を書き換える巻き戻しは採らない。起動前の失敗は内蔵に切り替えて報告し、走行中の失敗は残った変更を捨てずに内蔵 implementer が引き継ぐ(黙って引き継がない)

出典: `docs/minutes/2026-09-09_壁打ち_AI非依存の開発基盤.md`(決定 15)/ `docs/minutes/2026-09-17_壁打ち_implementerの外部委託.md`(決定 1・3・4・5)/ [#501](https://github.com/Yuki-Maeda-valour/workflow/issues/501)(2026-11-19。選んだ担当の保存と聞き直し)

設定を戻さずに調べる診断は、[`diagnostic-git.md`](../plugins/dev-workflow/skills/do-task/references/diagnostic-git.md) を公開契約とする（[Issue #260](https://github.com/Yuki-Maeda-valour/workflow/issues/260)）。

- 安全な開始時 `S` はブランチ処理前に保持し、既存の基準 `B` と区別する。ブランチ出典は実際の作成記録だけを使い、既存ブランチの不明な起源は要求しない。
- `take` 成功後、全有効対象の除外指定を親のリポジトリから下のリポジトリへ `plan` / `--carry-plan` で集める。親が最後の計画パス/hashを保持・報告してから外部を起動する。
- 比較不能では人の停止確認後、`extend-plan` → 新計画の親保持・報告 → `run` とする。`run` 失敗も最新計画を保持する。準備の応答不明は旧計画の反復をせず停止する。
- 管理ルートとGitルートを区別し、基準・開始時・保持された作成時・保持HEAD・追加参照・現在の指定を和集合にする。下のリポジトリには祖先の指定も適用する。機密本文と名前を表示前に除外する。
- 専用のGit管理領域で履歴・参照を読み、作業木は選択ファイルの生のbytes・種類・権限を比較する。元設定・属性・改行変換・ignoreを適用せず、元データを書き換えない。
- Python 3.10以上・必要なPOSIX機能・既存のGit要件・GNU `grep` が必要。profileがすべて不在ならPyYAML不要。最終応答も有限の直接の子プロセスで送信し、共有出力のflagsを変更しない。
- 診断成功は復元・基準更新・実装再開の許可ではない。旧記録や保持値の不足は補完せず停止する。内蔵5操作と従来の復元監督・通常復帰条件は維持する。
- 同じ利用者権限の改変、複数ファイル間の競合、元オブジェクト保存先の同時更新、OS入出力の不帰還は完全防止しない。新しい診断のmacOS実機は未確認とし、[Issue #274](https://github.com/Yuki-Maeda-valour/workflow/issues/274)で別途確認する。

### 7-3. 前提とする外部事実(出典・確認日 2026-09-08、一部 2026-09-09。以降の確認・訂正は行ごとに併記)

§7 が依存する外部事実。前提が崩れたら該当箇所は無効になるため出典を残す。

| 事実 | 出典 | 依存する節 |
|---|---|---|
| **gh** の `issue view/list/create/edit` は `-R HOST/OWNER/REPO` で対象を固定する。`repo view` は `-R` を受け付けず、位置引数で `HOST/OWNER/REPO` を渡す | [gh issue](https://cli.github.com/manual/gh_issue)・[gh repo view](https://cli.github.com/manual/gh_repo_view)。ローカル実測(2026-11-04・gh 2.103.3。レビュアーと team-lead からの報告): `repo view -R` は `unknown shorthand flag: 'R'` で exit 1、位置引数は exit 0。`issue create/edit` の書き込みも、このリポジトリのテスト用の [Issue #331](https://github.com/Yuki-Maeda-valour/workflow/issues/331) で確認(下の書き込みの実測) | §5-1 |
| **gh** の `issue view --json body -q .body` は文字列出力の末尾に改行を足す。取得には JSON の `body` を使う | [gh formatting](https://cli.github.com/manual/gh_help_formatting)・[gh issue view](https://cli.github.com/manual/gh_issue_view)。ローカル実測(2026-11-04・gh 2.103.3。レビュアーと team-lead からの報告): このリポジトリの #320 で JSON の本文は `\n` 1つ、`-q` の出力は `\n\n` で終わった | §5-1 |
| **gh** の `repo view <repo> --json name,isPrivate,viewerPermission` で公開範囲と権限を得る。`viewerPermission` の値は `READ`・`TRIAGE`・`WRITE`・`MAINTAIN`・`ADMIN` | [gh repo view](https://cli.github.com/manual/gh_repo_view)・[RepositoryPermission](https://docs.github.com/en/graphql/reference/enums#repositorypermission)。実測(2026-11-04・gh 2.103.3。team-lead からの報告、テスト用の [Issue #331](https://github.com/Yuki-Maeda-valour/workflow/issues/331)): `preflight` で対象 `github.com/Yuki-Maeda-valour/workflow`・公開・`ADMIN` を取得した。公式本文の再確認は未確認 | §5-1 |
| **gh** の `issue list` の既定の上限は30件。`--limit` で取得件数を変える | [gh issue list](https://cli.github.com/manual/gh_issue_list)。2026-11-04 時点、本変更での公式本文の再確認と実機確認は未確認 | §5-1 |
| **gh** の `api` は `--hostname` でホストを選ぶ。`user` の `login` と GraphQL の Issue の `author`・`editor`・`lastEditedAt` で作者・最終編集者・実行者を調べる。`editor` は最後の1人だけを返す | [gh api](https://cli.github.com/manual/gh_api)・[Issue](https://docs.github.com/en/graphql/reference/objects#issue)。ローカル実測(2026-11-04・gh 2.103.3。レビュアーと team-lead からの報告): `gh api user --hostname <HOST>` と `gh api graphql ... --hostname <HOST>`(`-F number=<N>`)が成功。cli/cli#10868 の `editor` が最後の1人であることも確認 | §5-1 |
| 未編集の Issue では GraphQL の `editor` と `lastEditedAt` がどちらも null になる | ローカル実測(2026-11-04・gh 2.103.3。レビュアーと team-lead からの報告): このリポジトリの #2〜#6 で確認。テスト用の #331 でも作成直後は両方 null、編集履歴は0件だった | §5-1 |
| bot が作った Issue の作者は、`gh issue view --json author` では `is_bot: true` と `login: app/<名前>`、GraphQL では `<名前>` になる | ローカル実測(2026-11-04・gh 2.103.3。レビュアーと team-lead からの報告): renovate の公開 Issue で `{"is_bot":true,"login":"app/renovate"}` と GraphQL の `renovate` を確認。他の bot・GitHub App の作者表記は未確認 | §5-1 |
| GraphQL の Issue の `userContentEdits` から各編集の `editor`・`editedAt` を取得する。`pageInfo` と `after` で全ページを取得する | [Issue](https://docs.github.com/en/graphql/reference/objects#issue)・[UserContentEdit](https://docs.github.com/en/graphql/reference/objects#usercontentedit)。実測(2026-11-04・gh 2.103.3。team-lead からの報告、テスト用の [Issue #331](https://github.com/Yuki-Maeda-valour/workflow/issues/331)): 書いた直後の取得で履歴2件(作成時の版と編集)がすぐに見え、最終編集と一致した。`--edits-since` 付きの取得も成功。100件を超える履歴のページ送りと、他の条件での反映時期は未確認。履歴の反映が遅れる可能性があるため、書き込みの直後は本文と最終編集者だけを確認し、履歴の整合は次の通常の取得で見る。`gh` のモックでページ送り・欠落・途中の変更・履歴の反映遅れを検査する | §5-1 |
| **gh** の `issue create/edit --body-file -` は標準入力から本文を受け取る。取得と書き込みは別の要求で、同時編集を原子的に防ぐものではない | [gh issue create](https://cli.github.com/manual/gh_issue_create)・[gh issue edit](https://cli.github.com/manual/gh_issue_edit)。実測(2026-11-04・gh 2.103.3。team-lead からの報告、テスト用の [Issue #331](https://github.com/Yuki-Maeda-valour/workflow/issues/331)): `issue-body.py` の `create --approve-public`・`snapshot --for-execution`・`check-checkboxes`・`update --checkbox-only`・`update`(追記)が成功。古い控えでの `update` は書かずに停止した。`gh` のモックによる書き込みの前後の比較と停止の検査も維持する | §5-1 |
| **シェルの必要環境(2026-10-06 実測)**: Linux 上の bash 3.2.0 / 4.3.0 では `shopt -s inherit_errexit` が失敗し、4.4.0 では成功。do-task の既存ガードは bash 4.0 以上。パス解決の代替だけでは GNU grep/coreutils の要件を吸収しない。macOS 実機の追加確認は #226 に分ける | [Issue #121 の実測・設計](https://github.com/Yuki-Maeda-valour/workflow/issues/121)(main `639fb15` を基準に GNU 配布ソースの bash 実体・Darwin スタブで測定) | 2、do-task の runtime-requirements.md、loop.md |
| **macOS 実機(2026-10-09)**: macOS 26.6.2 / arm64、GNU 系ツールを選んで通常操作と元のプロセスグループの停止を実測。停止直後の一時的な `EPERM` を検出した。物理パスと Apple Git の system 設定にも条件がある(Apple Git の追加の system 設定は、2026-10-30 に保持候補(起動前に控えて、後で変化を照らす設定ファイルの一覧)へ入れた。[#241](https://github.com/Yuki-Maeda-valour/workflow/issues/241))。プロセスグループの外へ移った子孫は保証外。修正後の再検証・独立レビューは Issue に記録し、初回成功を全環境の保証に広げない。2026-10-31 に、品質コマンドの停止と検証用コピーの扱いの実測を回帰テストとして保存した([#239](https://github.com/Yuki-Maeda-valour/workflow/issues/239))。その設計の点検で、プロセスグループの全員が `TERM` で終わる品質コマンドの時間切れ・停止の信号が回収の失敗になる不具合を見つけ、同日に直した([#289](https://github.com/Yuki-Maeda-valour/workflow/issues/289)。プロセスグループの停止を確かめるまで通知の読み口を閉じない)。同日、Git 2.54 の `git commit` が起動する裏の保守処理が検証用コピーへ書き、その削除と重なる不具合も直した([#292](https://github.com/Yuki-Maeda-valour/workflow/issues/292)。検証用コピーを作る commit に `-c maintenance.auto=false -c gc.auto=0` を渡す) | [Issue #226](https://github.com/Yuki-Maeda-valour/workflow/issues/226)・[Issue #239](https://github.com/Yuki-Maeda-valour/workflow/issues/239)・[Issue #289](https://github.com/Yuki-Maeda-valour/workflow/issues/289)・[Issue #292](https://github.com/Yuki-Maeda-valour/workflow/issues/292) | 2、5(review と commit・検証根拠の固定)、do-task の runtime-requirements.md、review-protocol.md |
| **Apple Git の追加の system 設定(2026-10-30 確認)**: Apple Git は、system 設定が有効(`GIT_CONFIG_NOSYSTEM` が未設定か偽)のとき、`GIT_CONFIG_SYSTEM` の値に関係なく、`/etc/gitconfig` より先に `<Git の導入先>/share/git-core/gitconfig` を読む。導入先は Git の本体の場所から求まり、`git --man-path` が `<導入先>/share/man` を返す。公開ソースは apple-oss-distributions/Git の `Git-155` タグの `src/git/config.c`(`git_xcode_gitconfig()`・`do_git_config_sequence()`)。実機は macOS 26.6.2 / arm64・Git 2.54.0(Apple Git-157)で、本体の複製と `GIT_CONFIG_NOSYSTEM` の真偽を変えて確認した。Xcode.app の Git・Apple Git-157 以外の版・Intel の Mac は未確認 | [Issue #241](https://github.com/Yuki-Maeda-valour/workflow/issues/241)、[apple-oss-distributions/Git](https://github.com/apple-oss-distributions/Git)(`Git-155` タグ) | 2、do-task の runtime-requirements.md・external-runners.md |
| Codex は `.agents/skills` / `$HOME/.agents/skills` / `/etc/codex/skills` から SKILL.md を読む。frontmatter は `name` + `description` 必須。agentskills.io の開標準に準拠 | [Build skills — ChatGPT/Codex 公式ドキュメント](https://learn.chatgpt.com/docs/build-skills) | 7-1 |
| Cursor は `.cursor/skills/` または `.agents/skills/` から SKILL.md を読み、`/skill-name` で起動できる | [Cursor Agent Skills(learncursor.dev)](https://www.learncursor.dev/learn/cursor-agents/cursor-agent-skills) | 7-1 |
| Codex は 2026-03-14 に subagents を GA(最大 8 並列・`~/.codex/agents/` の TOML・エージェントごとにモデル指定可) | [Use subagents and custom agents in Codex — Simon Willison](https://simonwillison.net/2026/Mar/16/codex-subagents/) | 7 |
| **Claude Code は v2.1.277 以降、`AGENTS.md` を直接読む**(CLAUDE.md・import・設定なしで動く。**2026-09-21 確認。2026-09-09 時点の「読まない」から変わった**)。ただし既定(`claude-md-or-agents-md`)では、作業ディレクトリ**またはその上位**に `CLAUDE.md` / `.claude/CLAUDE.md` / `CLAUDE.local.md` のいずれかがあると、**`AGENTS.md` を直接読まず、CLAUDE.md 系だけを読む**(その CLAUDE.md が `@AGENTS.md` を import していれば、`AGENTS.md` は import 経由で読まれる)。`~/.claude/CLAUDE.md`・組織の managed CLAUDE.md・`.claude/rules/` は**この判定に数えられず**、`AGENTS.md` と併せて読まれる。直接読むのは作業ディレクトリと上位の `AGENTS.md` / `.claude/AGENTS.md`(サブディレクトリの `AGENTS.md` は、そこに CLAUDE.md 系が無ければ Read 時に遅延読み込み)。`AGENTS.local.md` / `AGENTS.override.md` / `.agents/` 配下は読まない。**既定値のもとで** `AGENTS.md` を直接読んだ対話セッションには `no CLAUDE.md found; AGENTS.md loaded: <path>` のような行が出る(公式はこの確認方法を既定値に限定している。他の設定値では Claude に指示内容を尋ねて確認する) | [How Claude remembers your project — AGENTS.md](https://code.claude.com/docs/en/memory#agents-md) | 3, 7-4 |
| **Claude Code が `AGENTS.md` を直接読めないセッションがある**: v2.1.277 未満 / feature flag を取得しないセッション(Amazon Bedrock 等の第三者プロバイダ・telemetry 無効など。全条件は公式のリンク先)/ 対応版へのインストール・アップグレード直後の初回セッション / `disableAllHooks`・`allowManagedHooksOnly` の設定 / 内蔵 `agents-md` プラグインの無効化。このとき CLAUDE.md 系だけを読み、`AGENTS.md` は読まれない(**出典ページに警告表示の記載は無い**。これらのセッションでは `/config` に **Project instructions** の項目自体が出ず、それで判別できる。このセッションでの `.claude/rules/` の扱いは出典ページに明記なし)。公式の対処は CLAUDE.md からの `@AGENTS.md` import | 同上(2026-09-21 確認) | 7-4 |
| Claude Code の読み込み対象は **Project instructions** 設定で切り替える(`claude-md-or-agents-md` 既定 / `claude-md-and-agents-md` = 両方を読む / `claude-md` / `managed-only`)。`/config`・`~/.claude/settings.json`・`--settings`・managed settings でのみ効き、**プロジェクト設定・ローカル設定に書いても無視される**(リポジトリ側から切り替えを強制できない) | 同上(2026-09-21 確認) | 3, 7-4 |
| Claude Code が直接読んだ `AGENTS.md` は CLAUDE.md と次の点で違う: `/memory` と `/context` の一覧に出ない / `InstructionsLoaded` hook が発火しない(CLAUDE.md が import・symlink する `AGENTS.md` では従来どおり発火する)/ `CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD` を設定して `--add-dir` したディレクトリの `AGENTS.md` は読まれない(CLAUDE.md は読まれる)/ 作業ディレクトリ外への `@path` import は承認済みのときだけ読まれる(確認は出ない)。`@AGENTS.md` を import する CLAUDE.md は**残してよく、設定値に関わらず二重読みは起きない**(公式: 他に内容が無ければ削除可。`AGENTS.md` を直接読めないセッションがあるなら残す) | 同上(2026-09-21 確認) | 7-4 |
| Claude Code の `@path` import は公式機能(相対・絶対パス可・最大 4 段。`AGENTS.md` の中でも展開される)。**相対パスは import を書いたファイルの位置から解決される**(したがって `.claude/CLAUDE.md` に書いた `@AGENTS.md` は `.claude/AGENTS.md` を指し、ルートの `AGENTS.md` を指すには `@../AGENTS.md` になる — 公式の記述からの導出・未実測)。symlink も可だが **Windows では管理者権限か開発者モードが必要**なため import が推奨。CLAUDE.md は 200 行以内が目安、4 MiB 超はスキップ、import 先も起動時に全量ロード | [How Claude remembers your project](https://code.claude.com/docs/en/memory)(2026-09-09 確認・2026-09-21 再確認) | 3, 7-4 |
| Codex は AGENTS.md をネイティブに読む。グローバル `~/.codex/AGENTS.md` → プロジェクトルート(通常は Git ルート。見つからなければ cwd のみ)から cwd まで。各階層で `AGENTS.override.md` → `AGENTS.md` → `project_doc_fallback_filenames` の順。root から下へ連結し近い方が上書き | [Custom instructions with AGENTS.md](https://learn.chatgpt.com/docs/agent-configuration/agents-md) | 7-4 |
| Codex は連結後の合計が `project_doc_max_bytes`(既定 32 KiB・設定で変更可)に達すると、以降のファイルを追加しない。公式の対処は上限を上げるか入れ子へ分割 | 同上 | 7-4 |
| Cursor は AGENTS.md をプロジェクトルートとサブディレクトリで読む。位置づけは `.cursor/rules` の**簡易な代替**。入れ子は親と結合し、より具体的な方が優先 | [Rules \| Cursor Docs](https://cursor.com/docs/rules) | 7-4 |
| **Cursor CLI** はプロジェクトルートの `AGENTS.md` と `CLAUDE.md` を読み、`.cursor/rules` と併せてルールとして適用する | [Using Agent in CLI \| Cursor Docs](https://cursor.com/docs/cli/using) | 7-4 |
| Claude Code は `.mcp.json` のプロジェクトスコープサーバーを**対話セッションでのみ**承認を求め、`claude -p` / Agent SDK / クラウド実行では**承認なしに読む**。承認はサーバー名単位(`enabledMcpjsonServers` / `disabledMcpjsonServers`。未承認は `⏸ Pending approval`)。**リポジトリにコミットされた一括承認設定は未信頼フォルダでは無視される**。`.mcp.json` は VCS に入れる前提 | [Connect Claude Code to tools via MCP](https://code.claude.com/docs/en/mcp) | 7-6 |
| `.mcp.json` の stdio サーバーは、トップレベルキー **`mcpServers`** の下にサーバー名をキーとするオブジェクトを置く。各エントリのキーは `command`(**必須**)/ `args`(省略可・配列)/ `env`(省略可・オブジェクト)/ `type`(省略可・既定 stdio)。`command` / `args` / `env` は `${VAR}` 展開に対応する | [Connect Claude Code to tools via MCP](https://code.claude.com/docs/en/mcp)(確認 2026-09-27) | 7-6 |
| Codex はプロジェクトスコープの設定(`.codex/config.toml`)を**信頼済みプロジェクトのときだけ**読む。MCP は `[mcp_servers.<id>]`(`command` / `args` / `env` / `url` / `cwd` / `enabled` / `startup_timeout_sec` 等)。カスタムエージェントは `agents.<name>.config_file` / `agents.<name>.description` で**ロールを宣言**し、**定義本体は `config_file` が指す別の TOML 設定層**に置く(相対パスは宣言した設定ファイルから解決される)。プロジェクト層で無視されるキーの列挙に `agents` は無い | [Configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference) | 7-6 |
| **Codex** の `codex review` を cwd を限定せずに起動したとき、カレントリポジトリ外の兄弟ディレクトリのファイルパスが出力に含まれた(既定サンドボックス〈restricted fs〉は読み取りを制限しなかった。一時ツリー下での越境は未確認) | ローカル実測(2026-09-09・codex 0.153.4) | 7-2 |
| **Cursor CLI** は**ワークスペースの信頼を要求する**。`--trust` を付けないと `Workspace Trust Required` で終了コード 1 になり非対話実行できない。`--trust` はワークスペース信頼のみを与えるもので、コマンド許可の `-f, --force` とは**別物**(`--help` の記載: `--trust`=Trust the current workspace without prompting / `-f, --force`=Force allow commands unless explicitly denied)。読み取り専用は `--mode ask` が保ったまま | ローカル実測(2026-09-09。1 文目は `--trust` 無しでの非対話実行、フラグの意味は `cursor-agent --help`) | 7-2 |
| **Codex** の `codex review` は `--sandbox` も cwd 系フラグ(`-C` / `--cd`)も受け付けない(`-C` を渡すと `error: unexpected argument` で parse に失敗する。option は `-c` / `--strict-config` / `--enable` / `--disable` / `--uncommitted` / `--base` / `--commit` / `--title` と `-h, --help`)。一方 `codex exec` は `-C, --cd <DIR>` と `-s, --sandbox <SANDBOX_MODE>`(`[possible values: read-only, workspace-write, danger-full-access]`)を持つ — **`--cwd` という名前のフラグは持たない**(`--cwd` は `review-agent.sh` 側の引数名)。`codex --help`(トップレベル)にも `-s, --sandbox` と `read-only` が語として存在する。**除外の基準はフラグの有無ではなく「レビュー対象を呼び出し側が与えられない」点**であり、判定への影響は `external-runners.md` §3・§9 に従う | ローカル実測(2026-09-09・codex 0.153.4) | 7-2 |
| **Claude Code** のモデルの性能の段(最上位 / 上位 / 標準)とエイリアスの対応。§5-9 の多モデルレビュー編成・解決表 軸 3 の、持ち場が 1 つのときの既定(「implementer のように、モデルを指定する持ち場が 1 つだけのとき〈§2(a) の集合に属さないもの〉は標準の性能の段を選ぶ」)が参照する。現時点の目安: fable(最上位)+ opus(上位)+ sonnet(標準)。利用可能なエイリアス群はモデルの世代交代で変わるため固定リストとして扱わず、実行時に指定可能なものを確認する | ローカル実測・実行時確認(2026-09-10) | 5-9 |
| **Claude Code** のセッションのモデルの名前と版: ホストがセッションに渡すシステムの情報に、実行中のモデルの名前と版・モデル ID と、系統ごとの最新のモデル(名前と版・モデル ID)の一覧が載る。委託先(サブエージェント)のシステムの情報にも、委託先自身のモデルの名前と版が載る。§5-3 の「起動時の説明と報告に出すモデル名」で、モデルを指定しない委託の確認前の値と、別名の解決(別名と最新の版の対応)と、委託先の自己申告に使う。別名で指定した委託が、この一覧の同じ系統の版で動くことは、ホストの文書では**未確認**(確かめられないときは別名に「(版は未確認)」を添える — 解決表の「委託先の短い説明」) | このリポジトリの作業セッションと、その委託先のシステムの情報で確認(2026-11-04。[Issue #325](https://github.com/Yuki-Maeda-valour/workflow/issues/325)) | 5-3 |
| **Claude Code** の、モデルを指定しない委託のモデルの決まり方: エージェント定義のモデル → 設定した既定のサブエージェントのモデル → 親(セッション)のモデルの順で決まる。したがって、セッションと同じとは限らない。2026-11-04 にこの作業機で、モデルを指定しない読み取り専用の委託が、自己申告でセッションと同じモデル名を返した(エージェント定義や設定で変わりうる) | ホストの委託の道具の説明(モデルの引数の説明。2026-11-04 確認)と、この作業機での委託の自己申告(2026-11-04。[Issue #325](https://github.com/Yuki-Maeda-valour/workflow/issues/325)) | 5-3 |
| **`codex exec resume` は `-s/--sandbox` も `-C/--cd` も受け付けない**(`error: unexpected argument '-s' found` / 同 `'-C'`)。ヘルプにも両フラグと `workspace-write` の語が存在しない | ローカル実測(2026-09-17・codex-cli 0.153.4) | 7-2 |
| `codex --help`(トップレベル)に `-s, --sandbox` と `workspace-write` が実在する(既存の 2 段照合〈argv + ヘルプ〉の機構をそのまま流用できる根拠) | ローカル実測(2026-09-17・codex-cli 0.153.4) | 7-2 |
| **既定の `workspace-write` サンドボックスは `/tmp` と `$TMPDIR` を書き込み可能にしている**(`exclude_slash_tmp` / `exclude_tmpdir_env_var` という除外オプションの存在が証拠)。`$HOME/.cache` 等(リポジトリ外 かつ tmp 外)への書き込みは `Read-only file system` になる | ローカル実測(2026-09-17・codex-cli 0.153.4) | 7-2 |
| **`git hash-object` のクリーンフィルタ(`.gitattributes` の `text` / `eol`、`core.autocrlf`)はリポジトリ内でのみ適用される**。退避先で素朴に計算すると同一バイト列でも値が変わり改竄ゼロでも不一致になる。**だから git のハッシュを使わず生バイトハッシュ(`sha256sum` 相当)を使う**(2026-09-17 決定 39。リポジトリ内でも退避先でも同じ値になり、クリーンフィルタで消える変更も検出できる) | ローカル実測(2026-09-17・git 2.55.0) | 7-2 |
| **実効サンドボックスモードは argv とヘルプだけでは確定できない**(config / permission profile / managed config で上書きされうる)。ローカルの `~/.codex/config.toml` が `sandbox_mode = "danger-full-access"` だった。**2026-09-23 の実測では `sandbox_mode = "workspace-write"`** だった | ローカル実測(2026-09-17・codex-cli 0.153.4。2026-09-23 再確認) | 7-2 |
| **Codex** の設定の優先順位(強い順): CLI フラグ・`-c` → プロジェクトの `.codex/config.toml`(信頼済みのときだけ)→ profile → ユーザー設定 → cloud-managed → system → built-in defaults。`--sandbox workspace-write` は `sandbox_mode` より強い | [Config basics — Codex 公式ドキュメント](https://learn.chatgpt.com/docs/config-file/config-basic)(旧 URL からは 308 で転送される。2026-09-23 確認) | 7-2 |
| **Codex** の `codex exec --sandbox workspace-write` は、設定ファイルの `sandbox_mode` が広い値でも、作業フォルダの外(ホームフォルダ)への書き込みを拒否した(`--sandbox` が `sandbox_mode` より強い、の実機の確かめ)。確かめたのは `sandbox_mode` の上書きを防ぐことだけで、`sandbox_workspace_write.writable_roots`・管理された権限の設定・信頼済みのプロジェクトの設定で書き込み範囲が広がる道は残る。開始前の確認が、所属の印で別のプロジェクトの記録を見分ける前提(外部の実装担当は `--cwd`・`/tmp`・`$TMPDIR` の外へ書かない。external-runners.md §12-2 の注意事項〈35a の前提〉・§12-9-3)の根拠 | ローカル実測(2026-10-31・codex-cli 0.163.0。#291 の設計で、team-lead〈作業全体を進め、結果を確かめる側の AI〉が確かめた) | 7-2 |
| **Codex** の CLI(`--sandbox`)では固定されないキーがある。例: `sandbox_workspace_write.writable_roots`・`network_access`。permission profile(`default_permissions`・`[permissions.<name>]`。Beta)は、旧来の sandbox 設定(`sandbox_mode`・`[sandbox_workspace_write]`)と併用しない。読み込んだ設定ファイルのどれかに `sandbox_mode` がある・`--sandbox` を渡した・選んだ config profile が `sandbox_mode` を持つ、のどれかなら、`default_permissions` ではなく旧来の sandbox 設定を使う。例外は managed の `allowed_permission_profiles`(permission profile を使わせる)。未実測(external-runners.md §12-4 の限界 ⑧) | [Permissions — Codex 公式ドキュメント](https://learn.chatgpt.com/docs/permissions)・[Configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference) の `default_permissions`(2026-09-24 確認) | 7-2 |
| **Codex** の既定の `workspace-write` でも、書き込み可能な root の下の保護パスは読み取り専用: `<writable_root>/.git` はディレクトリでもファイルでも読み取り専用で、`.git` がポインタファイル(`gitdir: …`)なら解決先も読み取り専用。`.agents` と `.codex` は、ディレクトリとして在るときに読み取り専用(再帰的)。0.153.4 では未実測(external-runners.md §12-4 の限界 ⑧) | [Agent approvals & security — Codex 公式ドキュメント](https://learn.chatgpt.com/docs/agent-approvals-security) の「Protected paths in writable roots」(2026-09-24 確認) | 7-2 |
| **Codex** の `codex exec` は `--output-schema <FILE>`(final response の JSON Schema)を持つ。既定表では採用しない(理由は external-runners.md §4) | ローカル実測(2026-09-18・codex-cli 0.153.4) | 7-2 |
| **Codex** の `codex exec` は、出力の先頭に `OpenAI Codex v<版>` の行と `model: <名前>` の行を出す(プローブの出力にも出る)。`--model`(`-m`)を渡さないときのモデルは設定の値で、利用者の設定 `~/.codex/config.toml` の `model` は、CLI のフラグ・`-c`・プロジェクトの `.codex/config.toml`(信頼済みのとき)・profile で上書きされうる(上の「**Codex** の設定の優先順位」の行)。起動前に見る値は確認前の値で、起動後は実行記録の「モデル」の行を正とする。2026-11-04 の実測では、この 2 行は標準エラーに出た(`review-agent.sh`・`implement-agent.sh` は標準エラー → 標準出力の順に両方を見る)。external-runners.md §4・§12-6 の「プローブの出力から読む形」の根拠 | ローカル実測(2026-11-04・Codex CLI 0.154.0。`review-agent.sh` の実行記録に、モデルと CLI の版を「プローブの標準エラーから読んだ」行が残った。[Issue #325](https://github.com/Yuki-Maeda-valour/workflow/issues/325)) | 5-3・7-2 |
| **Claude Code の `AGENTS.md` の直接の読み込みと `.claude/rules/` の読み込みは併存する**(実測)。上位に CLAUDE.md 系が無い clone で対話セッションを起動すると `agents-md: no CLAUDE.md found; AGENTS.md loaded: <path>` の行が出て、**同じセッションで** `AGENTS.md` と `.claude/rules/claude-code.md` の双方に入れた乱数の合言葉を、ツール呼び出し無しで出所つきで即答した。**未解明**: 同じ clone の 1 回目のセッションでは `AGENTS.md loaded` の行が出ず(rules の合言葉には答えた)、`AGENTS.md` を書き換えた後の 2 回目で出た。原因は特定していない | ローカル実測(2026-09-22・Claude Code v2.1.278・既定値) | 7-4 |
| **Claude Code** のヘッドレス起動: `-p, --print` で非対話に実行して終了する(ワークスペースの信頼ダイアログは出ない。ヘルプは信頼するディレクトリでだけ使うよう注記する。`-p` では、検証に失敗した設定ファイルは黙って無視されるとヘルプに記載がある)。許可の絞り込みは `--allowedTools` / `--disallowedTools`(例 `"Bash(git *) Edit"`)と `--permission-mode`(`acceptEdits` / `auto` / `bypassPermissions` / `manual` / `dontAsk` / `plan`)。`--permission-prompts none` を付けると、`--print` で許可を求める操作は自動で拒否される(拒否の現れ方は下の `--permission-mode` の行で実測した)。`--dangerously-skip-permissions`(全許可)と `--allow-dangerously-skip-permissions` は、ヘルプが**インターネット接続の無いサンドボックスでだけ推奨**する。読み込む設定の出所は `--setting-sources`(`user` / `project` / `local` のカンマ区切り)で選べ、`--strict-mcp-config` は `--mcp-config` 以外の MCP 設定を無視し、`--safe-mode` はカスタマイズ(CLAUDE.md・skill・プラグイン・hook・MCP サーバーなど)を読まずに起動する。`--restricted` は利用者・プロジェクト・ローカルの設定ファイルを読まず(managed settings と `--settings` は効く)、`bypassPermissions` を拒否する。ただし `--tools` で名前を挙げない限り、Bash などコードを実行するツールと WebFetch を外す。MCP サーバーは `--strict-mcp-config` を併せないと読まれ、settings・git・ツール設定ファイルへの書き込みは人か設定済みの承認ハンドラだけが承認できる(ここまでの設定まわりのフラグのうち、`--setting-sources user` と `--strict-mcp-config` の効き方は下の 2026-09-23 決定 16・D13 の行で実測した。**ほかは効き方は未実測**)。`--max-budget-usd` で API 呼び出しの金額に上限をかけられる(`--print` のときだけ) | ローカル実測(2026-09-23・Claude Code 2.1.280 の `--help`) | 2(無人ループ) |
| **Codex** のヘッドレス起動: `codex exec [PROMPT]`。サンドボックスは `-s, --sandbox`(`read-only` / `workspace-write` / `danger-full-access`)。`--approve-for-me` は、承認の要求を `workspace-write` サンドボックスを使う自動審査へ回す。`--dangerously-bypass-approvals-and-sandbox` は確認とサンドボックスを外す(ヘルプは、外部で隔離された環境だけを想定すると注記する)。`--ignore-rules` は利用者とプロジェクトの execpolicy の `.rules` を読まない。`--dangerously-bypass-hook-trust` は hook の信頼の確認を飛ばす。**許可リストを渡す専用のフラグは `exec --help` に無い**(設定値は `-c key=value` で上書きでき、ヘルプの例に `sandbox_permissions` がある) | ローカル実測(2026-09-23・codex-cli 0.153.4 の `exec --help`) | 2(無人ループ) |
| **Cursor CLI** のヘッドレス起動: `cursor-agent -p, --print`(ヘルプは、書き込みとシェルを含む全ツールにアクセスできると注記する)。コマンドの許可は `-f, --force`(別名 `--yolo`)、ワークスペースの信頼は `--trust`(両者は別物。既存の行を参照)。ほかに許可に関わるのは `--sandbox`(`enabled` / `disabled`)・`--auto-review`(安全なツール呼び出しをサーバー側の分類器が自動で実行し、残りは確認を求める)・`--approve-mcps`(MCP サーバーをすべて自動承認)。**許可リストを渡すフラグは `--help` に無い** | ローカル実測(2026-09-23・cursor-agent 2026.09.08 の `--help`) | 2(無人ループ) |
| **無人ループの既定表に Codex・Cursor CLI を載せない根拠**(#68 の決定 1): Codex は既定の `workspace-write` で、書き込み可能な root の下の `.git` を読み取り専用にし(上の保護パスの行)、ネットワークも既定で閉じる。無人のイテレーションの commit・push に全許可が要る見込みで、決定録 2026-09-23 の決定 7(全許可を使わない)と両立しない。Cursor CLI の `--help` には、リポジトリ側の設定を読ませないフラグが無い(決定録 2026-09-23 の決定 16 の手段が無い。フラグの一覧は上の Cursor CLI の行) | [Agent approvals & security — Codex 公式ドキュメント](https://learn.chatgpt.com/docs/agent-approvals-security)(「network access turned off」・保護パス。2026-09-24 確認)・ローカル実測(2026-09-24・cursor-agent 2026.09.08 の `--help`) | 2(無人ループ) |
| **Claude Code** の marketplace から導入したプラグインは、版ごとのディレクトリ(`~/.claude/plugins/cache/<marketplace>/<プラグイン>/<版>/`)に置かれ、旧版のディレクトリも残る(この PC では `valour-workflow/dev-workflow/` の下に 3.7.0・4.0.0・4.2.0)。導入先のパスで `loop.sh` を呼ぶと、プラグインを更新しても古い版が走る(導出) | ローカル実測(2026-09-24) | 2(無人ループ) |
| **Claude Code** の `--plugin-dir <path>` は、そのセッションに限ってディレクトリか .zip からプラグインを読み込む(繰り返し可。プラグインを並べたフォルダを渡すと、下のディレクトリをそれぞれ読む)。`--output-format` は `--print` のときだけ効き、`json` は単一の結果、`stream-json` は逐次の流れ(ヘルプの記載: `"json" (single result)`。利用者の設定の `verbose` のもとでは全メッセージの配列になる — 下の JSON の結果の行)。`--strict-mcp-config` は `--mcp-config` 以外の MCP 設定をすべて無視する(2026-09-23 決定 16 の 2 つのフラグを併せた起動で、利用者の側の MCP〈claude.ai のコネクタ 1 件〉も外れたことを実測した — 下の D13 の行。`--strict-mcp-config` 単独の効き方は未実測) | ローカル実測(2026-09-23・Claude Code 2.1.280 の `--help`) | 2(無人ループ) |
| **Claude Code** の補助のサブコマンド(セッションを起動しない): `auth status` は認証の状態を出す(出力は `--json` が既定で、`--text` もある)。ログイン済みは exit 0・`loggedIn: true`・`authMethod: claude.ai`。未ログイン(`CLAUDE_CONFIG_DIR` で資格情報を外した)は exit 1・`loggedIn: false`・`authMethod: none`(渡した空のディレクトリに `.claude.json`・`backups` ができる)。**OAuth の期限切れで更新できない認証は見抜けない**: exit 0・`loggedIn: true` のまま、その後のセッションは「OAuth session expired and could not be refreshed」で失敗した(result は `is_error: true`・`terminal_reason: api_error`)。`plugin list --json` はインストール済みのプラグインの一覧を出す。トップは配列で、要素のキーは `id`(`<名>@<marketplace>`)・`version`・`scope`・`enabled`・`installPath`(導入先のキャッシュのパスで、版を含む)・`installedAt`・`lastUpdated`。`name` のキーは無い。**本体に入っているプラグイン**(id が `<名>@builtin`)も有効な項目として載り、`installPath` のキーが無い(2026-12-31 の実測。2.1.332 で 3 件・2.1.333 で 4 件・2.1.358 で 6 件。通信の条件で件数が変わった回がある)。`builtin` という名前の marketplace は、ホストが予約名として登録を拒む | ローカル実測(2026-09-24・Claude Code 2.1.281 の `auth status --help`・`plugin list --help`)・ローカル実測(2026-09-25〜26・Claude Code 2.1.281。#68 の実走。プローブ P0・P4・手順 3) | 2(無人ループ) |
| **Claude Code** は、Bash ツールのコマンドを呼び出しごとに別のセッションで起動する(そのシェルは PGID = SID = 自分の PID で、ホストのプロセスグループと別)。したがって、ホスト CLI のプロセスグループへのシグナルは、ツールのコマンドが起動した子孫に届かない(導出。`loop.sh` の片付けが、イテレーションの印の環境変数でプロセスを探す理由) | ローカル実測(2026-09-24・Claude Code 2.1.281。`ps -o pid,pgid,sid`) | 2(無人ループ) |
| linked worktree で `git push -u origin <ブランチ>` を実行すると、共有の `config`(`git rev-parse --git-common-dir` の下)に `branch.<ブランチ>.remote=origin` と `branch.<ブランチ>.merge=refs/heads/<ブランチ>` が書かれる。`git gc` は共有の `info/refs` を作る。linked worktree からは、共有の `refs/heads/*`・`config`・`hooks/` を書き換えられる。#68 の実走では、共有の `config` にイテレーションが書いたのは、PR になったイテレーションの `git push -u` によるこの 2 項目(`branch.task/{名}.remote`・`branch.task/{名}.merge`)だけだった | ローカル実測(2026-09-24・git 2.55.0)・ローカル実測(2026-09-25〜26・Claude Code 2.1.281。#68 の実走。手順 7 の X・R) | 2(無人ループ) |
| **Claude Code** の保護パス: `.git`・`.config/git`・`.vscode`・`.idea`・`.husky`・`.cargo`・`.devcontainer`・`.yarn`・`.mvn`・`.claude`(`.claude/worktrees` を除く)のディレクトリと、`.gitconfig`・`.gitmodules`・シェルの設定(`.bashrc`・`.zshrc`・`.profile` など)・`.npmrc`・`.pre-commit-config.yaml`・`.mcp.json`・`.claude.json` などのファイルへの書き込みは、`default`・`acceptEdits` では確認に回り、`dontAsk` では拒否、`auto` では分類器、`bypassPermissions` では許可。settings の `permissions.allow` は保護パスへの書き込みを事前に許可しない(安全の検査が allow ルールより先に走る)。`acceptEdits` が自動で許すファイル操作のコマンド(`mkdir`・`touch`・`mv`・`cp` など)も、保護パスへの書き込みは確認に回る。Bash の出力のリダイレクト先(`>`・`>>`・`2>`)と `tee` の書き込み先も、保護パスの検査に掛かる(スクリプトの中の書き込みはコマンドの行に現れないので掛からない — 導出)。無人のイテレーションの `.claude/reviews/` への書き込みが確認に回り、`--permission-prompts none` で拒否になる根拠(#68 の決定 7) | [Choose a permission mode](https://code.claude.com/docs/en/permission-modes) の「Protected paths」・[Configure permissions](https://code.claude.com/docs/en/permissions) の出力のリダイレクトと `tee` の検査(2026-09-24 確認) | 2(無人ループ) |
| **Claude Code** の自動メモリは `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` で無効化できる。`loop.sh` は、ホストを子プロセスとして起動するときの共通の環境で指定する。機能無効化は任意のファイル操作の禁止ではない。Linux / 2.1.289 の認証済みの実機での確認で設定・リポジトリ・メモリを隔離し、`0` では自動読み込みと保存、`1` では読み込み・保存が行われないことを確認した。実ループと実ホストを組み合わせた通し実行、macOS での機能効果は未確認。下の 2.1.281 の書き込み観測は無効化を入れる前の記録 | [公式 memory](https://code.claude.com/docs/en/memory#enable-or-disable-auto-memory)(2026-10-06 確認)、[Issue #151](https://github.com/Yuki-Maeda-valour/workflow/issues/151)(同日・Linux の隔離した実機での確認。条件と手順は loop.md §8) | 2(無人ループ) |
| **Claude Code** の `PermissionRequest` の hook: 確認に回る呼び出しで呼ばれ、`tool_name`・`tool_input`(共通の入力の `cwd` も)を受け取り、`hookSpecificOutput.decision.behavior` に `allow` / `deny` を返せる。確認を出せないセッション(非対話のバックグラウンドのサブエージェントなど)でも呼ばれ、どの hook も判断を返さなければ拒否になる。一致する hook は並列にすべて動く(利用者の側の hook とも重なる)。`disableAllHooks: true` は hook を止め(管理者設定の hook は管理者設定からだけ止められる)、管理者設定の `allowManagedHooksOnly` は利用者・プロジェクト・ローカル・プラグインの hook を止める。`--permission-prompts none` のもとでは、確認に回る操作は `PermissionRequest` の hook が許さない限り拒否される(許可ルール・`PermissionRequest` の hook・permission mode が先に判断し、何も解決しないものだけを拒否する)。`--permission-prompt-tool <MCP のツール>` でも確認に答えさせられるが、最初のターンの前にその MCP サーバーの接続を待つ(既定 30 秒まで)。#68 の許可の仲介(D22)は hook で行い、`--permission-prompt-tool` は使わない(接続待ちが要らず、`--permission-prompts none` を保てるため)。効き方の実測は下の D22 の行(並列に動くこと・判断を返さない hook のときの拒否・`disableAllHooks`・`allowManagedHooksOnly`・`--permission-prompt-tool` の効き方は未実測) | [Hooks reference](https://code.claude.com/docs/en/hooks)・[Run Claude Code programmatically](https://code.claude.com/docs/en/headless) の「Turn off permission prompts in unattended runs」・[CLI reference](https://code.claude.com/docs/en/cli-reference)(2026-09-24 確認) | 2(無人ループ) |
| **Claude Code** の skill の frontmatter の `disallowed-tools` は、その skill を呼んだ後のターンの残りにも効き、呼び出し側の skill の `Edit` を止める。`-p` の実行は全体が 1 ターンなので、以後の `Edit` がすべて「Permission to use Edit has been denied.」で拒否される(`non_execution_kind: permission-rule`。許可の仲介の hook は呼ばれない)。このため understand-project は frontmatter で `Edit`・`NotebookEdit` を禁じず、本文の原則で読み取り専用を守る。公式文書は、`disallowed-tools` を「その skill が有効な間、使えるツールから外す(次のメッセージを送ると解ける)」、`allowed-tools` を「その skill を呼んだターンの間、確認なしで使えるツール(次のメッセージを送ると消える。ほかのツールは許可の設定のまま)」とする。`allowed-tools` は、skill を呼んだ同じターンで、skill が指示した Bash の呼び出しを hook を通さずに通すことを #193 で実測した(下の 2.1.289 の行。skill の指示と関係の無い呼び出しで効くかは分けて確かめていない) | ローカル実測(2026-09-25・Claude Code 2.1.281。#68 のプローブ P6〈understand-project を呼ばないイテレーションでは `Edit`・`Write` がすべて通る〉・P7〈`Edit` → understand-project → `Edit` で 2 回目だけ拒否〉)・[Extend Claude with skills](https://code.claude.com/docs/en/skills) の frontmatter の項(2026-09-25 確認) | 6・2(無人ループ) |
| **Claude Code** には、プラグインの導入・更新・有効化の時に動く hook が無い(hook が動く時は 33 個。`Setup` は `--init-only` などの起動の引数で動く)。導入・更新の時に自動で動くのは Node.js の依存の導入だけで、プラグインのコードは動かさない。新しい版は、次のセッションの起動か `/reload-plugins` で読み込まれる。`SessionStart` の hook の、JSON でない標準出力は Claude にだけ渡り、JSON の `systemMessage` は利用者に見せる。hook には `CLAUDE_PLUGIN_ROOT`・`CLAUDE_PLUGIN_DATA` が渡る。command の hook の時間の上限の既定は 600 秒 | [Hooks reference](https://code.claude.com/docs/en/hooks)・[Plugin loading reference](https://code.claude.com/docs/en/plugins/loading)・[Plugin manifest reference](https://code.claude.com/docs/en/plugins-reference)(2026-11-07 確認。Claude Code 2.1.319) | 2(無人ループの hook の例外)・道具の版の確かめ(runtime-requirements.md。#431) |
| **Claude Code** の `--bare` は、設定と導入済み plugin の hook・skill・plugin・MCP・自動メモリ・CLAUDE.md の自動の読み込みを飛ばし、OAuth と keychain を読まない(API キーか `--settings` の `apiKeyHelper` が要る)。公式文書は、`--bare` を scripted・SDK の呼び出しに推奨し、将来 `-p` の既定にするとする(原文: "`--bare` is the recommended mode for scripted and SDK calls, and will become the default for `-p` in a future release.")。ホスト CLI の更新だけで、認証が外れうる(#193 の実測では「Not logged in」で失敗した)。起動引数(`--settings`)で渡す許可の仲介の hook がこの起動で動くかは、公式文書に無い(bare で読み込める手段の表は `--settings` を挙げる。2.1.289 の実行ファイルを静的に読むと、bare では設定ファイル・起動引数・管理設定・plugin の hook が動かないとする説明文がある。実ホストでは認証の失敗で観察できず未確認。#107 H31)。`loop.sh` は `--version`・`--help` の出力と実 hook の確認を証明に結び付け、変われば確かめ直すまで使わない | [Run Claude Code programmatically](https://code.claude.com/docs/en/headless) の「Start faster with bare mode」(2026-10-07 確認) | 2(無人ループ) |
| **Claude Code** の環境変数 `CLAUDE_CODE_SIMPLE` と `CLAUDE_CODE_SAFE_MODE` は、どちらもホストの読み込みを変える(hook の自動の読み込みを止める)。`CLAUDE_CODE_SIMPLE=1` は `--bare` と同じで、hook・skill・plugin・MCP・CLAUDE.md の自動の読み込みを止め、OAuth と keychain を読まない(原文: "Disables auto-discovery of hooks, skills, custom commands, subagents, installed plugins, MCP servers, auto memory, and CLAUDE.md." / "Equivalent to passing `--bare`")。`CLAUDE_CODE_SAFE_MODE=1` は安全モードで、CLAUDE.md・skill・plugin・hook・MCP・自動メモリなどを読み込まない(管理設定の hook は残る。子プロセスに引き継がれる)。起動引数で渡す hook が動くかは原文に無い(未確認)。`loop.sh` は起動時の非空を exit 20(`hooks-disabled`)で止め、利用者・Linux 管理設定・cache の `env` にあるこの2キーは、最初の補助ホスト CLI より前に値を問わず exit 20(`host-settings`)で拒否する(#229) | [Environment variables](https://code.claude.com/docs/en/env-vars) の `CLAUDE_CODE_SIMPLE`・`CLAUDE_CODE_SAFE_MODE` の行(2026-10-08 確認) | 2(無人ループ) |
| **Claude Code** の環境変数 `CLAUDE_CODE_SHELL_PREFIX` は、ホストが起動するシェルのコマンド(Bash の道具・hook のコマンド・stdio の MCP サーバの起動など)を包む。PowerShell の hook と exec の形の hook は包まない。`loop.sh` は起動時の非空を exit 20(`shell-prefix`)で止め、利用者・Linux 管理設定・cache の `env` にあるこのキーは、最初の補助ホスト CLI より前に値を問わず exit 20(`host-settings`)で拒否する(#229)。残る実測範囲は [loop.md §10](../plugins/dev-workflow/skills/ship-task/references/loop.md#10-受け入れる限界) | [Environment variables](https://code.claude.com/docs/en/env-vars) の `CLAUDE_CODE_SHELL_PREFIX` の行(2026-10-08 確認) | 2(無人ループ) |
| **Claude Code** の環境変数 `CLAUDE_CONFIG_DIR` は設定ディレクトリ(既定は `~/.claude`)を置き換え、シェル・利用者の設定・管理設定の `env` で設定できる(原文: "Set it in your shell, user settings, or managed settings. Ignored in project and local settings")。公式文書は、設定の `env` の値をプロセスの環境に書き、シェルの値を置き換えるとする(多くのセッションで。例外は settings-reference)。`loop.sh` はキー不在だけ `HOME/.claude` を使い、HOME とともに空でない絶対 NFC パス(NFC は、同じ文字を表す別の並びを一つの形にそろえる Unicode の正規化方式)を要求する。先頭の `//` と `..` 成分は拒否し、内部の `//`・`./`・末尾の `/` は正規化して受け付ける。設定の `env` による読み込み先の変更は、最初の補助ホスト CLI より前に値を問わず exit 20(`host-settings`)で拒否する。ホスト公式の能力と loop が受け入れる条件は別であり、残る将来配信・実測範囲は [loop.md §10](../plugins/dev-workflow/skills/ship-task/references/loop.md#10-受け入れる限界)に記す | [Environment variables](https://code.claude.com/docs/en/env-vars) の `CLAUDE_CONFIG_DIR` の行と「Precedence」の項(2026-10-08 確認) | 2(無人ループ) |
| **Claude Code** の Linux 管理設定は `managed-settings.json` と `managed-settings.d` の非隠し直下 `.json` を扱う。設定の `env` は管理ソース間でもキー単位で補われるため、loop は最終マージだけでなく各保持元を調べる。server 管理設定は起動時と定期的に取得され、`remote-settings.json` の控えを使うが、未取得の応答や cache に保存されない `-p` 用応答はローカル控えだけでは固定できない。`policyHelper` の出力は管理設定を置き換え、server 設定が外れたときに途中で動く場合もある。loop は保持した設定の helper キーを拒否するが、正規 server 管理者を信頼する契約は維持する | [Deploy managed settings](https://code.claude.com/docs/en/managed-settings)・[Configure server-managed settings](https://code.claude.com/docs/en/server-managed-settings)(2026-10-08 確認) | 2(無人ループ) |
| H50 の Linux 実測(Claude Code 2.1.293): 正常設定の `--prove-host` と `--dry-run` は通った。利用者設定と cache の各4禁止キー、計8件は loop が exit 20(`host-settings`)で拒否し、ホスト CLI の呼出しは0件だった。個人プランでの cache 非適用の観察があるため、ホストへの設定適用や許可のすり抜けの実証ではない。他 OS・他プラン・未取得の管理設定へ一般化しない | [Issue #229](https://github.com/Yuki-Maeda-valour/workflow/issues/229)(2026-10-08 実測) | 2(無人ループ) |
| H46 の Linux 実測(Claude Code 2.1.293): 危険な追加定義8件と固定設定3キーの不正な値は、ホスト呼出し0件で拒否した。選択された marketplace 項目の権限追加は補助 CLI の後、セッション0件で拒否した。正常な skill-folder plugin・agent と既知の組込み名と同名の外部 skill は証明を作れた。正常な dry-run も通り、正常 fixture の plugin MCP は起動しなかった。設定・cache を復元し、子孫の停止と fixture の撤去を確認した。管理側は追加 root の fixture で調べ、実 system 設定は変更していない。他 OS・将来の server 応答へ一般化しない | [Issue #231](https://github.com/Yuki-Maeda-valour/workflow/issues/231)(2026-10-08 実測) | 2(無人ループ) |
| Claude Code 2.1.293 では、従来の plugin command(通常・指定 directory・指定 file・対応表の inline/source)は初期応答の `skills` に出ず、`slash_commands` に出た。loop は command を権限検査と呼出名の解決に含め、証明で比較する公開 skill 名から外す。名前だけでは、同名の未知の組込み定義と外部定義の出所を区別できない | [Issue #231](https://github.com/Yuki-Maeda-valour/workflow/issues/231)(2026-10-08 実測) | 2(無人ループ) |
| H47 の 2.1.293 調査では、CLI/settings の裸の Read/Grep/Glob/Write/Edit/NotebookEdit が outside 呼出しを hook なしで通した。比べるために先行 Read を揃えた Edit/NotebookEdit、cwd Read、scope 内の Read と範囲外の拒否、検索道具の復帰と outside の拒否を区別した。道具未提供・未呼出し・先行 Read 不成立を成功に数えない。旧 MultiEdit は互換 parser の回帰テストの対象で、現行ホストの実呼出しを確認したとは扱わない | [Issue #232](https://github.com/Yuki-Maeda-valour/workflow/issues/232)(2026-10-08 調査。実装後の独立検証は同 Issue の記録を参照) | 2(無人ループ) |
| 同じホスト実体の静的解析では、許可規則の括弧内がちょうど `*` の形を道具名だけの規則へ変換する。H47 はこの形も拒否する。既知の入力欄を使う `Read(file_path:*)` 等を path と推定せず拒否するが、任意の `identifier:` を一律に入力欄扱いしない。通常の path の字面・起点は変えない | [Issue #232](https://github.com/Yuki-Maeda-valour/workflow/issues/232)(2026-10-08 静的解析・回帰テスト) | 2(無人ループ) |
| Linux の管理側 command は、2.1.293 の静的な loader 解析で `/etc/claude-code/.claude/commands` を policySettings として読み込む。v4.24.6 ではこの root の保持が漏れていたため、H47 で固定 root と追加 managed root の commands を保持対象へ追加した。正常 command・名前の優先順位・危険な権限と hook の拒否・証明変更の検知は追加 root の fixture で確認する。実 system root を変更した実ホスト確認ではない | [Issue #231](https://github.com/Yuki-Maeda-valour/workflow/issues/231)・[Issue #232](https://github.com/Yuki-Maeda-valour/workflow/issues/232)(2026-10-08 静的解析・回帰テスト) | 2(無人ループ) | <!-- validate-allow: 検査対象となるホストの固定管理パスを外部事実として記録する -->
| **Claude Code** の環境変数 `DISABLE_AUTOUPDATER=1` は自動の更新を止める(原文: "Set to `1` to disable automatic background updates. Manual `claude update` still works.")。native の導入(ホスト CLI を単体の実行ファイルとして入れる導入)の実体は `~/.local/share/claude/versions/<版>` のファイルそのもの(#193 の実ホスト確認で、2.1.289 の ELF を見た)。更新の後の置き場の形は未確認 | [Environment variables](https://code.claude.com/docs/en/env-vars) の `DISABLE_AUTOUPDATER` の行(2026-10-07 確認)・ローカル実測(Issue #193) | 2(無人ループ) |
| **Claude Code** の plugin の mod(ホストの中で動く JavaScript の関数を hook として登録する plugin)が `tool.check` を扱うと、許可規則と `PreToolUse` の hook が決めた後に答え、その答えで置き換えられる(原文: "A mod you install that handles `tool.check` answers after the rules and the `PreToolUse` hooks have decided, and its answer can replace theirs")。管理設定のある PC か、Team・Enterprise のプランのログインでは、既定で deny 規則が mod より強い。それ以外では、mod は deny 規則が拒否する呼び出しも承認できる。`loop.sh` は保持した有効な定義の非空の `modules` をセッション前に拒否する(検査範囲と限界は loop.md §4・§10。#231) | [Configure permissions](https://code.claude.com/docs/en/permissions) の「Extend permissions with hooks」・[Hooks reference](https://code.claude.com/docs/en/hooks) の冒頭(mod の定義。2026-10-07 確認) | 2(無人ループ) |
| **Claude Code** の skill の `allowed-tools` は、その skill を呼んだターンの間、確認なしで使える道具を足す(次のメッセージで消える。ほかの道具は許可の設定のまま)。値は空白かカンマ区切りの文字列か YAML の列。frontmatter は、開きの `---` がファイルの 1 行目のときだけ読み、YAML を解析できなければ項目なしで読み込む(文書の記載。#193 のレビューで 2.1.289 の実行ファイルを静的に読むと、開きの後ろに任意の空白文字を許して行の途中の `---` で閉じる切り出し方と、閉じの前に改行を要する切り出し方の 2 つの正規表現、鍵を `-`・`_` を除いた小文字で比べる表、解析に失敗したときに値を引用して読み直す処理、`allowed-tools` の値を括弧の中かどうかを真偽の 1 つで持って ' ' と ',' で区切る関数(入れ子の括弧では、内側の `)` の後ろで切れる)、command の `.md` を大文字小文字を区別せずに読む走査、設定の許可規則を整えずに読む処理、plugin のマニフェストの `commands` の対応表の `allowedTools`・インラインの `content` を command の `allowed-tools`・frontmatter に合成する処理があった。どれを skill に使うかは一部未確認)。ワークスペースの信頼はこの鍵を制限せず、未信頼のフォルダの `-p` でもプロジェクトの skill の `allowed-tools` を適用する。管理設定の `allowManagedPermissionRulesOnly` は、プロジェクト・個人の skill の `allowed-tools` を無視させる(v2.1.282 以降)。個人・プロジェクトの skill のフォルダは symlink でもよく、対象の `SKILL.md` を読む。claude.ai の skill は `~/.claude/skills/synced/` に落とされ、セッション中も約 10 分ごとに同期される。利用者の設定の `syncClaudeAiSkills: false` で同期を止める。ホストは、bare の起動を除き、skill のディレクトリ(`~/.claude/skills/` など)の追加・編集・削除をセッションの中で拾う(原文: "Claude Code watches skill directories for file changes, except in bare mode." / "Claude Code picks up the change within the current session, without a restart.") | [Extend Claude with skills](https://code.claude.com/docs/en/skills)(「Pre-approve tools for a skill」・frontmatter の項・「Where skills live」・同期の項。2026-10-07 確認) | 2(無人ループ) |
| **Claude Code** の Bash の許可規則は、複合コマンドを分けた各部分に当てる(`&&`・`||`・`;`・`|`・`|&`・`&`・改行。後ろの無い `&&` は分けずに解析できない扱い)。照合の前に包み(`timeout`・`time`・`nice`・`nohup`・`stdbuf`・`command`・`builtin`・`noglob`・フラグの無い `xargs`)と、安全と分かっている環境変数の代入を外す。exec の包み(`watch`・`setsid`・`ionice`・`flock`)と `find` の `-exec`・`-delete` は prefix の規則では承認されず、全体の字面の exact の規則で承認する。末尾の ` *` と `:*` は同値で、裸のコマンドにも当たる。`*` の前の字面は書いたとおりに照合する。単独の `/` で始まる path の規則は、定義した場所で起点が変わる(利用者の設定は `~/.claude`、起動引数は作業ディレクトリ)。`//` は絶対パス。許可規則の道具の名の glob は `mcp__<server>__` の後ろだけ | [Configure permissions](https://code.claude.com/docs/en/permissions)(Wildcard patterns・Compound commands・Wrappers・path の表・Tool name wildcards。2026-10-07 確認) | 2(無人ループ。H34 の包含の判定) |
| **Claude Code** の auto(分類器)のモードに入ると、任意のコード実行を許す広い許可規則(`Bash(*)`・ワイルドカードつきの interpreter(スクリプトを実行するプログラム)・パッケージマネージャの run・委託の道具・`Monitor`)を外す。狭い規則(`Bash(npm test)` など)は残る | [Choose a permission mode](https://code.claude.com/docs/en/permission-modes) の auto の項(2026-10-07 確認) | 2(無人ループ。H34 の `--allow-classifier`) |
| **Claude Code** の許可の仲介の hook と skill の `allowed-tools` の実測(#193。H31・H34): イテレーションと同じ起動(`loop.sh --prove-host`。比べるために直接実行した起動は `--plugin-dir` を除く同じフラグ: `-p --output-format json --setting-sources user --strict-mcp-config --permission-mode acceptEdits --permission-prompts none --settings <hook>`)で、cwd の外への `Write` は `PermissionRequest` の hook に届き、hook の拒否で書かれなかった(記録・結果の拒否の欄・ファイルの無さがそろう)。hook を渡さない起動では、同じ `Write` が自動で拒否され(拒否の欄には載る)、hook の記録は無い。`--bare` は OAuth を読まず「Not logged in」で失敗した。`--permission-mode auto` では、同じ `Write` を分類器が hook を通さずに許し、ファイルが書かれた(このため `loop.sh` は `--allow-classifier` を拒否する。#107 の H48)。利用者の skill の `allowed-tools`(`Bash(python3:*)`・exact・`Bash`)は、スラッシュコマンドで呼んだターンで hook を通らずにコマンドを通した(比べるための、`allowed-tools` を持たない skill では hook に届いて拒否)。`allowed-tools` を持つ skill を Skill の道具で呼ぶと、その呼び出しが `PermissionRequest` に回る(持たない skill は回らない)。許可されると同じく効いた。`loop-permission.py` は Skill を「扱わないツール」で拒否した。cwd の外に書く `touch` は、`Bash(touch:*)` を足しても hook に回った(`Bash` の全体なら通った)。リポジトリ側の skill は `--setting-sources user` で読まれなかった(隔離なしでは読まれた)。`--allowedTools Grep` を足すと、cwd の外の `Grep` が hook を通らずに通った | ローカル実測(2026-10-07・Claude Code 2.1.289 の native のコピー。専用の `CLAUDE_CONFIG_DIR` に claude.ai でログイン。scratch の HOME・リポジトリ。記録は Issue #193) | 2(無人ループ) |
| **Claude Code** の `--setting-sources user`・`--strict-mcp-config`(2026-09-23 決定 16 の手段。#68 の D12)は、リポジトリ側の hook と `.mcp.json` の MCP を効かせない。比べるための起動(隔離のフラグなし。効くはずのものが効くかを見る)では、リポジトリ側の hook(SessionStart・UserPromptSubmit)と `.mcp.json` の MCP がそれぞれ残す印が両方できた。隔離のフラグつきの本番 5 回では、どちらの印もできなかった。利用者の設定(`~/.claude/settings.json`)の hook は、このフラグのもとでも動く(下の D22 の行) | ローカル実測(2026-09-25〜26・Claude Code 2.1.281。#68 の実走。プローブ P0・手順 7) | 2(無人ループ) |
| **Claude Code** のリポジトリ側の skill・エージェント定義・コマンド(#68 の D13)は、`--setting-sources user` のもとでは読まれない(起動時の init のメッセージの一覧で確かめた)。隔離なしでは、`.claude/skills/` の skill が `skills` と `slash_commands` に、`.claude/agents/` の定義が `agents` に、`.claude/commands/` のコマンドが `slash_commands` に出る。隔離あり(2026-09-23 決定 16 のフラグ。`--plugin-dir` つき)では 3 つとも出ず、`mcp_servers` は 0 件(利用者の側の MCP も外れる)、`plugins` には `--plugin-dir` の作業ツリー(`dev-workflow@inline`)が出る。CLAUDE.md・`.claude/rules/` は、隔離なしでは読まれ(入れた合言葉を答えた)、隔離ありでは読まれない。あわせて、プロジェクトの設定を無効にすると、下の階層の `.claude/skills` を探す処理が飛ばされる(実行ファイルのログの文言) | ローカル実測(2026-09-25〜26・Claude Code 2.1.281。#68 の実走。プローブ P1a・P1b・P1)。最後の 1 文は #68 の設計レビューでの checker の調べ(実行ファイルのログの文言) | 2(無人ループ) |
| **Claude Code** の `-p --output-format json` の結果の拒否の欄 `permission_denials` は `{tool_name, tool_use_id, tool_input}` の配列で、`PermissionRequest` の hook の拒否も入る(system の `permission_denied` のメッセージの `decision_reason_type` は、hook の拒否で `hook`、`--permission-prompts none` による自動の拒否で `asyncAgent`)。利用者の設定の `"verbose": true` は `--setting-sources user` のもとでも読まれ、出力は結果 1 つのオブジェクトではなく全メッセージの配列(最後の要素が `type: "result"`)になる。イテレーションの中でバックグラウンドに委託すると、`type: "result"` の要素がターンごとに出て(2 つ目以降は `origin.kind: task-notification`)、拒否はそのターンの要素にだけ載る | ローカル実測(2026-09-25〜26・Claude Code 2.1.281。#68 の実走。プローブ P2b・P3、本番の 1 回目・3 回目、手順 8 の T1) | 2(無人ループ) |
| **Claude Code** の `--permission-mode` と設定の `defaultMode` は、起動引数が勝つ(`--settings` で `defaultMode: bypassPermissions` を渡したとき、`--permission-mode` なしの init の `permissionMode` は `bypassPermissions`、`--permission-mode acceptEdits` つきは `acceptEdits`)。`--permission-prompts none` のもとで確認に回った呼び出しは、「no approval surface in this session; permission request denied automatically」で拒否される(ツールの結果は `is_error: true`。モデルへの文言は再試行しないよう求める) | ローカル実測(2026-09-25〜26・Claude Code 2.1.281。#68 の実走。プローブ P2a・P2b) | 2(無人ループ) |
| `loop.sh` の時間切れと片付け(Claude Code のイテレーション): イテレーションの中で `setsid` で切り離した孫プロセス(確かめるために置いた仕掛けの 2 つ)は、イテレーションの終わりの片付けで止まっていた。`--iteration-timeout 60` のイテレーションは 60 秒で打ち切られ(所要 61 秒)、worktree は lock つきで残り、イテレーションの印を持つプロセスは残らなかった | ローカル実測(2026-09-25〜26・Claude Code 2.1.281。#68 の実走。手順 8 の T1・T2) | 2(無人ループ) |
| #68 の実走の許可リスト(`loop.sh` の `--allowed-tools`): git・gh・rtk・python3・bash・test・sha256sum・読み取り系・echo など。**Claude Code** では利用者の設定の `permissions.allow` も和として効く(`Bash(curl:*)` があると、許可リストに無い `curl --version` も確認に回らずに通った)。許可リストに無いコマンド(`dd`)は確認に回り、許可の仲介が拒否した。`rtk` は、利用者の側の hook が `git` などを `rtk …` に書き換えて許可の仲介に届くため、本番の 1 回目の後に足した | ローカル実測(2026-09-25〜26・Claude Code 2.1.281。#68 の実走。プローブ P3・P5、本番の 1 回目) | 2(無人ループ) |
| **Claude Code** の `PermissionRequest` の hook(#68 の D22 の許可の仲介)の効き方: `--setting-sources user` のもとでも `--settings` の hook が呼ばれる。保護パス(`.claude/reviews/` など)への書き込みは確認に回って hook が判定し、hook が無い、比べるための起動では「no approval surface …」で拒否されて記録も残らない。`reviews-dir.sh` の呼び出しは確認に回らずに通る。`CDPATH= cd -P -- … && pwd -P` は確認に回って hook が判定し、`CDPATH=` も `-P` も付けない `cd` は確認に回らない。入力の `cwd` は `cd` で移った先で、`CDPATH=` も `-P` も付けない `cd` の移動も次の呼び出しに残る(`pwd` が移った先を出す)。イテレーションの中の委託(前景・バックグラウンドのサブエージェント)の Bash も同じ hook を通る。`test`・`[` の偽(終了コード 1)は「Condition is false」(`returnCodeInterpretation`)として扱われ、ツールの結果は `is_error: false`・出力なしで、モデルに偽が見えない(単独の呼び出しのほかの終了コード〈21〉は見える。真偽は `&& echo yes || echo no` で出力に出す)。利用者の側の hook はイテレーションの中でも動く: PreToolUse の hook(rtk)は、扱える形のコマンドを `rtk …` に書き換えて allow を返し(許可の判定と許可の仲介の hook を飛ばす)、リダイレクトつき・`test` などは素通しし、扱いきれない複合のコマンドは書き換えだけして通常の判定に回す(許可の仲介には書き換えた形で届く)。利用者の設定の SessionStart の hook は `.claude/.understand-project-done` を消し、UserPromptSubmit の hook は `CLAUDE.md` か `.claude/project-profile.yml` があるときに作り直して、understand-project を促す文をイテレーションのモデルに入れる。hook の書き込みはツールを通らないので許可の仲介に掛からない。自動メモリの置き場への書き込みは `Write` のツールを通るが、確認に回らずに通るので許可の仲介に掛からない(本番の 1 回目のイテレーション 2) | ローカル実測(2026-09-25〜26・Claude Code 2.1.281。#68 の実走。プローブ P3・P5、本番の 1 回目・3 回目・4 回目) | 2(無人ループ) |
| **Codex Desktop**(Codex のデスクトップアプリ)は、Claude Code のセッションを取り込むときに、リポジトリ側の Claude Code の設定(`.claude/settings.json` の hook・`.mcp.json`)を Codex の形に変換した `.codex/config.toml`・`.codex/hooks.json` を、取り込んだセッションの cwd(イテレーションの worktree)と、同じリポジトリの人のチェックアウトに書いた。プローブ用の別のディレクトリには `AGENTS.md`(CLAUDE.md からのコピー)・`.agents/skills/…`・`.codex/agents/…` を書いた(どれも未追跡)。`loop.sh` では防げない | ローカル実測(2026-09-26・#68 の実走の 4 回目と 5 回目の間) | 2(無人ループ) |
| **gh** の対象のリポジトリ: 引数なしの `gh repo view`・`gh pr create` は、gh が選ぶ既定のリポジトリ(`upstream`・`github` の名のリモートが origin より優先・`GH_REPO`・`gh repo set-default`)を対象にする(scratch の clone で、origin=cli/cli・upstream=git/git のとき、引数なしの `gh repo view` は git/git を返した)。`gh repo view <引数>`・`-R <引数>` は、https・`ssh://`・scp の形の URL と `HOST/OWNER/REPO` を受け付け、引数は `GH_REPO`・`GH_HOST` より優先される。#69 の発見のイテレーションが公開の確認と PR を、#133 のタスクのイテレーションが PR の作成先の確かめ(`gh repo view '<repo>'`)と PR(ship-task の Phase 5 の `gh pr create -R '<repo>'`。`<repo>` は unattended-mode.md §7 の控える値の origin の判定の `repo`)を、push 先に結び付ける根拠(`origin-repo.py` の `repo` を引数で渡す) | ローカル実測(2026-09-26・gh 2.74.0) | 2(無人ループ・発見ループ)・ship-task の Phase 5(無人のタスクのイテレーションの PR) |
| **OpenSSH** の `ssh -G <接続先>` は、接続せずに設定を解いた結果(`hostname`・`port` など)を出す。`Match user` の条件は、接続先にユーザー名を付けたとき(`git@github.com`)だけ効く(`Match user git` で `Port 2222` の設定では、`ssh -G -- git@github.com` は port 2222、`ssh -G -- github.com` は port 22)。`Match exec` のコマンドは `-G` でも実行される。git の実際の接続は、ほかにも `core.sshCommand`・`GIT_SSH_COMMAND`・`GIT_SSH`・`remote.<名>.vcs` で変わる。#69 が ssh の push 先を、上書きの無い `git@github.com` に限った根拠 | ローカル実測(2026-09-26・OpenSSH 8.9p1・git 2.55.0) | 2(発見ループ) |
| **OpenSSH のホスト鍵設定(H44)**: `StrictHostKeyChecking no/off` は変更鍵を許し、`yes`・`ask`・`accept-new` は拒否する。`ssh -G` は yes/no を true/false で出す。新しい鍵の保存先は User の先頭だけで、書き込みの失敗は接続を必ずしも止めない。User の単独 `none` は 0 本へ変換され、未知鍵は拒否される。`HostKeyAlias` は鍵の照合名を変え、`NoHostAuthenticationForLocalhost yes` はローカルの接続先の鍵検証を省きうる。`KnownHostsCommand` や DNS の検証結果は `-G` だけでは分からない | [ssh_config(5)](https://man.openbsd.org/ssh_config)・[ssh.c](https://github.com/openssh/openssh-portable/blob/master/ssh.c)・[sshconnect.c](https://github.com/openssh/openssh-portable/blob/master/sshconnect.c)(2026-10-06 確認)。OpenSSH 8.9p1 の隔離した `-G -F` 設定で出力を確認([Issue #161](https://github.com/Yuki-Maeda-valour/workflow/issues/161)) | 2(H44)・discover-mode.md §3・§10 |
| **Claude Code** の読み取り専用のツール(Read・Glob・Grep)は、作業ディレクトリの中では承認が要らない(公式の表の原文: "Read-only \| File reads, Grep \| No, within the working directory and additional directories")。そのため `loop.sh` のイテレーションの worktree の中を読むこれらのツールは確認に回らず、許可の仲介の hook に届かない(#69 の実走の 2 晩目で、data-audit のイテレーションのメインが Read を 19 回使い、許可の仲介の記録に Read は 0 件だった。届いたのは Write と Bash だけ)。同じ実走で、委託した調査のサブエージェントが Bash の `find . -path './.git' …`・引用符の外のグロブを実行して拒否され、イテレーションが G1 で失敗した。無人のイテレーションの読むだけの調査を、先にツールで行う根拠(unattended-mode.md) | [Configure permissions](https://code.claude.com/docs/en/permissions) の「Permission system」の表(2026-09-26 確認)・ローカル実測(2026-09-26・Claude Code 2.1.281。#69 の実走) | 2(無人ループ) |
| **Claude Code** は、Linux・macOS・WSL では Glob・Grep のツールを既定のツールの集合から外す(原文: "On macOS, Linux, and WSL, Claude Code leaves Glob and Grep out of the default tool set, and Claude searches with find and grep through the Bash tool instead.")。その検索は埋め込みの bfs・ugrep で動き、hook と許可の規則には Bash の呼び出しとして届く。2 つが戻るのは、起動時に `--tools` か `--allowedTools` で Glob か Grep を名指したとき(`--allowedTools` でどちらか 1 つを名指せば両方が戻る。設定ファイルの allow の規則では戻らない)などに限る。ファイルの許可の判定は `Read(path)`・`Edit(path)` の規則だけで行い、`Glob` のパスの規則は受け付けても判定に使わない(`--allowedTools` で渡した `Glob` の規則は起動時の警告の例外。permissions の原文: "If you write a path rule for `Write`, `NotebookEdit`, `Glob`, or the legacy `MultiEdit` tool instead, Claude Code accepts the rule but never consults it, and warns at startup, except for a `Glob` rule passed in `--allowedTools`.")。`Grep` のパスの規則の扱いは文書に無い。`loop.sh` の `--allowed-tools` では、例えば `Glob(docs/**)` のように括弧を付けて検索道具を戻す。括弧の内容を許可するファイル範囲と説明しない。2.1.293 の H47 調査では scoped Glob による Glob/Grep の復帰と outside 呼出しの hook 拒否を観察した。scoped Grep 単独でも指定内/外が hook で拒否された。道具名だけの allow と `Tool(*)` は H47 の起動前検査で拒否する。道具の名だけの規則(`Grep`)を足すと、cwd の外の `Grep` が許可の仲介の hook を通らずに通った(#193 の実ホスト。2.1.289。#107 の H47)。#69 の実走で、この値を足したイテレーションの初期化のツールに Glob・Grep の 2 つが入り、委託した調査のサブエージェント 4 体も Glob・Grep・Read だけを使って Bash を 1 回も実行しなかった(メインは Glob 3・Grep 6・Bash 47、拒否 0。許可の仲介の記録に Glob・Grep は 0 件)。足す前の 1〜2 晩目のイテレーションの記録では、Glob・Grep の使用は 0 件で、調査のサブエージェントの Bash が拒否されてイテレーションが失敗した | [Tools reference](https://code.claude.com/docs/en/tools-reference) の「Glob tool behavior」・[Configure permissions](https://code.claude.com/docs/en/permissions) の「Read and Edit」(2026-09-26 確認)・ローカル実測(2026-09-26・Claude Code 2.1.281。#69 の実走の 2 晩目の再実行)・[Issue #232](https://github.com/Yuki-Maeda-valour/workflow/issues/232)(2026-10-08 調査) | 2(無人ループ) |
| **Claude Code** の委託先の一覧を取る手段(解決表 軸 7)は、2.1.283 の実測で、行ごとに状態を出した(走行中は `running`、完了は `completed`)。2.1.327 の実測では、名前を付けて起動した委託先の行に状態が出なかった | ローカル実測(2026-09-27・Claude Code 2.1.283。#90 の設計レビューで走らせた委託の一覧で、走行中と完了が別の状態で出た。2026-11-19・Claude Code 2.1.327 の実測では、名前を付けて起動した委託先の行に状態が出なかった) | 5-17(解決表 軸 7) |
| **Claude Code** で、名前を付けて起動した委託先は返答の後も一覧に残る(行に状態の欄は無い)/ 止める手段(解決表 軸 11)に名前を渡すと止まり一覧から消える / 止めた委託先へ送ると届く相手がいないと返り、再開しない / 止める手段は走行中の作業も止める / 止める手段は許可が要らない道具 / 前で動く委託(返答が起動の結果として返る形)は返答とともに終わり一覧に残らず、止める手段は「見つからない」と返す / 委託先が返答を終えると待機の知らせが会話に届く | ローカル実測(2026-11-19・Claude Code 2.1.327。名前を付けた試しの委託先を起動し、返答の後に待機の知らせが届くことを見て、止めて一覧と送信を確かめた)と、道具の説明と公式文書 [tools-reference](https://code.claude.com/docs/en/tools-reference) の表(2026-11-19 確認。表に版の記載は無い) | 5-17(解決表 軸 11) |
| **Claude Code** の書き込みツールの挙動(4 つ): 名前が symlink(リンク先の有無を問わない)・FIFO のとき、Write・Edit は**拒否する**(リンク先は変わらない・止まらない)/ 名前がハードリンクのとき、Read の後の Write は**新しい inode に置き換える**(もう一方の名前の中身は変わらない。Read すると先に置かれた中身が文脈に入る)/ **親ディレクトリが symlink のとき、Write は辿る**(警告なし)/ Bash のリダイレクト(`>`)は symlink を辿り、ハードリンクにはその場で書き、FIFO で止まる。外部 implementer が予測できる名前(`.claude/reviews/` の記録)に先に置いたものの扱いの根拠 | ローカル実測(2026-09-28・#118 の現状分析 2。checker も再実測) | external-runners.md §12-6 の既知の限界 |
| **git** の push の送り先の ref: dst を書かない refspec は `remote.<name>.push` の写像に従う。`remote.origin.push = refs/heads/task/x:refs/heads/main` のもとで `git push -u origin task/x` を実行すると `task/x -> main` になり、origin の main が更新された(写像がローカルの設定でも global の設定でも同じ)。完全な refspec(`refs/heads/task/x:refs/heads/task/x`)は写像に従わず、`push.default`・`remote.pushDefault`・`branch.<b>.pushRemote` を変えても origin の `task/x` だけに送った(`remote.origin.mirror=true` のもとでは rc 128)。公式文書の `<refspec>` の項の原文: "unless the `remote.<repository>.push` configuration specifies a different `<dst>`"。無人の push を完全な refspec で実行する根拠(unattended-mode.md §7) | [git-push — Git 公式ドキュメント](https://git-scm.com/docs/git-push) の OPTIONS の `<refspec>`(2026-09-30 確認。ローカルの `man git-push`〈git 2.55.0〉も同じ文)・ローカル実測(2026-09-28・git 2.55.0。Issue #133 の現状分析 1。2026-09-30 に写像と完全な refspec を再実測) | 2(無人ループ・発見ループ) |
| **git** の `push.followTags`: `true`(ローカルでも global でも)のもとでは、完全な refspec の push でも、送る ref から届く注釈つきタグのうち origin に無いものが送られた。`--no-follow-tags` を付けると送られなかった。公式文書の `push.followTags` の項の原文: "You may override this configuration at time of push by specifying `--no-follow-tags`."。無人の push に `--no-follow-tags` を付ける根拠(unattended-mode.md §7) | [git-push — Git 公式ドキュメント](https://git-scm.com/docs/git-push) の `--follow-tags` と CONFIGURATION の `push.followTags`(2026-09-30 確認。ローカルの `man git-push`〈git 2.55.0〉も同じ)・ローカル実測(2026-09-28・git 2.55.0。Issue #133 の現状分析 1。2026-09-30 に global の設定で再実測) | 2(無人ループ・発見ループ) |
| **git** の `git config --worktree`: linked worktree のあるリポジトリで `extensions.worktreeConfig` が無いと、`git config --worktree --list` は rc 128 で、git の出力の原文は "fatal: `--worktree` cannot be used with multiple working trees unless the config extension worktreeConfig is enabled."(改行を空白にした)。linked worktree の中でも、main の作業ツリーでも同じだった。linked worktree が無ければ文書どおり rc 0 で、`--local` と同じ `config` を読み書きした。公式文書の `--worktree` の項の、拡張が無いときの原文は "If not it’s the same as `--local`." で、linked worktree があるときの失敗は git-config・git-worktree の頁に見つからない(この失敗は実測だけ)。`git-config-digest.py`(置き場は `<git-dir>/config.worktree`。`git rev-parse --git-path config.worktree` の値も欄に入れる)と `loop.sh` のイテレーションの後の照合が、`--worktree` を使わずに `config.worktree` を `--file` で読む根拠 | ローカル実測(2026-09-28・git 2.55.0。Issue #133 の現状分析 4。2026-09-30 に main の作業ツリーと linked worktree の無いリポジトリも含めて再実測)・[git-config — Git 公式ドキュメント](https://git-scm.com/docs/git-config) の `--worktree`・[git-worktree](https://git-scm.com/docs/git-worktree) の CONFIGURATION FILE(2026-09-30 確認。ローカルの `man git-config`〈git 2.55.0〉の `--worktree` も同じ文) | 2(無人ループ・発見ループ) |
| **git** は設定ファイルを読んで止まる: 共有の `config`、`extensions.worktreeConfig` があるときの `config.worktree`、`include.path` の先のどれかが FIFO だと、linked worktree から実行した `git rev-parse --git-common-dir`・`git rev-parse --git-path config.worktree` は戻らなかった(`timeout 5` で rc 124)。実測だけ(公式文書の記述は見つけていない)。`git-config-digest.py` が git の子プロセスを 10 秒で打ち切り、前提と push の直前に、git の打ち切りを持たない `origin-repo.py` より先に実行する根拠(unattended-mode.md §1・§7) | ローカル実測(2026-09-28・git 2.55.0。Issue #133 の現状分析 4。2026-09-30 に 3 つとも再実測) | 2(無人ループ・発見ループ) |
| **Git の設定読取**: Linux の Git 2.51.0 と Ubuntu Git 2.34.1(package `1:2.34.1-1ubuntu1.17`)で、固定した builtin の設定再走査・setup・下のリポジトリの refs の読取経路をソースで調べ、隔離した環境での回帰テストと syscall の読取観察を照合した。2.51 の `hasconfig` は remote URL の収集時に最終不成立の先も読み、下のリポジトリの `onbranch` も版によって参照文脈が異なるため、最終的に有効な出典だけの計数では足りない。`implement-guard.sh` は下のリポジトリと生成設定も起動ごとに予約する。12 MiB の不成立 `onbranch` 先や不成立循環、既存 submodule の通常操作を、止めてはいけない正常な例に含めた。2.34.1 は設定パスを返す `git var` が使えないため、取得が必要な既定/非空 system 設定は失敗側に止める。無効化の `GIT_CONFIG_NOSYSTEM`、明示空とリテラル `/dev/null` はこの機能を求めない。確認した版と入力以外の全 Git 版・改変版や全 object I/O の保証に広げない | [Issue #230](https://github.com/Yuki-Maeda-valour/workflow/issues/230)(承認設計・Git ソース調査・Linux の隔離した環境での回帰テスト。最終の独立検証結果は同 Issue の記録を参照) | 7-2・external-runners.md §12-2 |
| **git** の push の `-u` と共有の `config`: linked worktree から `-u` なしの完全な refspec の push(`git push --no-follow-tags --recurse-submodules=no origin 'refs/heads/task/x:refs/heads/task/x'`)を実行すると、global の設定に `branch.autoSetupRebase`(`always`・`remote`・`local`・`never`)か、`push.autoSetupRemote=true` と `push.default=current` があっても(`always` とこの 2 つを併せても)、共有の `config` に `branch.*` を書かなかった。origin の `refs/heads/task/x` と remote-tracking ref は、どれも HEAD と同じになった。同じ push に `-u` を付けると `branch.task/x.remote=origin`・`branch.task/x.merge=refs/heads/task/x` を書き、`branch.autoSetupRebase` が `always`・`remote` のときは `branch.task/x.rebase=true` も書いた(`local`・`never`・設定なし・`push.autoSetupRemote=true` と `push.default=current` では 2 項目)。無人の push に `-u` を付けず、`loop.sh` のイテレーションの後の照合が共有の `config` への追加を許さない根拠(unattended-mode.md §7・loop.md §4) | ローカル実測(2026-09-30・git 2.55.0。Issue #134 の「何が起きているか」〈`-u` つきで `local`・`never` が 2 項目〉・現状分析 5・完了条件 1・追加修正記録〈完了条件 1 を `local`・`never` まで広げた実測: `-u` なしで 0 項目・`-u` つきで 2 項目〉。bare の origin と linked worktree・global と system の設定を scratch へ向けた) | 2(無人ループ・発見ループ) |
| **Claude Code** の質問の仕組み(`AskUserQuestion`)の 1 回の上限と、推奨の印の慣例: 1 回の呼び出しで質問は 1〜4 問、各質問の選択肢は 2〜4 個。公式文書の原文: "Question limits: each `AskUserQuestion` call supports 1-4 questions with 2-4 options each"(質問の形式の表の `options` も "Array of 2-4 choices")。推奨の選択肢は先頭に置き、名前の末尾に「(Recommended)」を付ける慣例がある(ツールの定義の記載。出典の頁を「Recommended」で探したが、この慣例の記載は見つからなかった)。skill は数を本文に書かず、実行時にその仕組みの定義で確かめる(init-project の質問の区切り方)。skill 本文は「質問で確認する」などと書き、道具への対応づけは解決表 §8 に置く。人が読む選択肢の印は「(推奨)」にそろえる(writing-for-people.md の質問と選択肢) | [Handle approvals and user input](https://code.claude.com/docs/en/agent-sdk/user-input) の「Limitations」と質問の形式の表(2026-10-06 確認)・ローカルの観察(2026-10-06・Claude Code 2.1.289 の質問のツールの定義: 1 回に 1〜4 問・選択肢 2〜4 個・推奨の選択肢は先頭に置き、名前の末尾に「(Recommended)」を付ける) | 5-25・init-project の Phase 2 |
| **Claude Code** の応答の中のファイルを開ける形(ターミナル〈CLI〉と、表示のアプリ): ホストがセッションに渡すシステムの情報は、`パス:行番号` の形の参照は多くのターミナルでクリックできるとし、その形を `` ` `` で囲んで示す。応答の文は Markdown として表示する、とも書く。作業ディレクトリの外にある一時ファイル用のフォルダのファイルは、絶対パスを 1 つながりで書くよう求める(短くしたパスは作業ディレクトリから読まれ、行き先が無くなるため)。ほかの、作業ディレクトリの外のファイルも同じと推測される。全画面の表示では、Cmd(macOS)か Ctrl(Linux・Windows)を押しながら URL かファイルのパスをクリックすると開き、道具の出力のパス(Edit・Write の後に出るものなど)は、ファイルマネージャでそのファイルを選んだ状態で開く。Linux と WSL では、`org.freedesktop.FileManager1` の D-Bus のつなぎ口を持つファイルマネージャが無いと、ファイルのパスをクリックしても何も開かない(原文: "needs a file manager that provides the `org.freedesktop.FileManager1` D-Bus interface. Without one, nothing opens")。利用者の報告(2026-11-05): Orca という表示のアプリで Claude Code を使う画面では、会話に出した次の 5 つの形が、すべてクリックで開けた — (1) Markdown のリンクの形(表示名を角括弧、絶対パスを丸括弧で続ける形。作業ディレクトリの外のファイル)(2) `` ` `` で囲んだ `絶対パス:行` (3) 囲まない絶対パス (4) `file://` の URL (5) `` ` `` で囲んだ、作業ディレクトリからの相対の `パス:行`。これは利用者の 1 つの環境での観察で、Claude Code の版は**未確認**。また、Claude Desktop では、プロジェクトの外のパスが開けなかったことが過去にあった(利用者の過去の経験。条件は**未確認**)。どのターミナルで開けるか・`:行番号` でその行へ移るか・Orca のほかの表示で Markdown のリンクの形で手元のファイルが開くか・Web・IDE の拡張での扱いは**未確認**(IDE の拡張の公式文書が開けると書くのは、ファイルを送る道具で送ったファイルの名前だけで、ふつうの応答の中のリンクは書いていない) | このリポジトリの作業セッションと、その委託先のシステムの情報で確認(2026-11-04。Claude Code 2.1.318〈この機械の `claude --version` の値。2026-11-05 確認〉。[Issue #335](https://github.com/Yuki-Maeda-valour/workflow/issues/335))・[Fullscreen rendering](https://code.claude.com/docs/en/fullscreen) の「Use the mouse」・[VS Code](https://code.claude.com/docs/en/vs-code) の「Files Claude sends you」(2026-11-04 確認)・利用者の報告(2026-11-05。Orca での 5 つの形と、Claude Desktop の過去の経験) | 5-25・解決表 §9 |
| **Claude Code** の日本語の文書の、メモリの呼び方: AI が自分で書き残す記憶を「自動メモリ」と呼ぶ(原文: 「**自動メモリ**: あなたの修正と好みに基づいて Claude が自分自身で書くメモ」「自動メモリはマシンローカルです」)。CLAUDE.md などの指示のファイルも「メモリファイル」と呼ぶ(「プロジェクトレベルのメモリファイル」など)。長音は「メモリ」 | [Claude があなたのプロジェクトを記憶する方法](https://code.claude.com/docs/ja/memory)(2026-11-04 確認。[Issue #335](https://github.com/Yuki-Maeda-valour/workflow/issues/335)。調べた経緯は [Issue #333](https://github.com/Yuki-Maeda-valour/workflow/issues/333)) | 5-25・writing-for-people.md の言い換え表 |

**検証済みの範囲**: 実ホスト(Codex / Cursor)での **SKILL.md の読み込み・起動を確認済み**(どの工程まで動いたかの記録は無い)(2026-09-11、ユーザーによる実環境での確認報告)。**CLI ランナーとしての疎通は両 CLI で実測済み**(2026-09-09: codex 0.153.4 を導入・cursor-agent は認証済みで実レビューを取得)。**Codex のエージェント定義本体の置き場所**は公式に明記が無い(上記の `~/.codex/agents/` の TOML がこれにあたると見られるが**未確認**)。

### 7-4. 権威参照ファイル(AGENTS.md)

**正本は `AGENTS.md`、標準構成は `AGENTS.md` のみ**。Codex / Cursor に加えて Claude Code も `AGENTS.md` を直接読むようになったため(v2.1.277 以降。事実と出典は §7-3)、`CLAUDE.md` による橋渡しを標準構成から外した(2026-09-22)。

| ホスト | AGENTS.md | 経路 |
|---|---|---|
| Codex | ネイティブに読む | そのまま |
| Cursor | ネイティブに読む | そのまま。`.cursor/rules` は生成しない(併存できるが実体を 1 つに保つ) |
| Claude Code | **直接読む**(作業ディレクトリまたはその上位に CLAUDE.md 系が無いとき。§7-3) | そのまま。互換形では `CLAUDE.md` の import 経由で読む(互換形を使う場面は下の運用) |

**正常な構成は 2 つ**(検出とドリフト判定の手順は §3):

- **完成形**: `AGENTS.md` のみ(`CLAUDE.md` を持たない)
- **互換形**: `AGENTS.md` + `@AGENTS.md` を import する `CLAUDE.md`(import の下にホスト固有の追記を持つものを含む)。v3.9.0〜v4.2.0 の標準構成であり、`AGENTS.md` を直接読めない環境の橋渡しでもある。二重読みも欠落も起きないため **skills は警告しない**

**正本の選択と、互換形の橋渡しに import を使う理由**(symlink・CLAUDE.md 正本・コピーを採らない理由。2026-09-09 から変更なし):

- **symlink**: Windows では管理者権限か開発者モードが必要(Claude Code 公式が import を推奨)。コピーを伴う配布・チェックアウトでは実体化されて意図が崩れる(本リポジトリでも review-agent.sh の配布で同型の問題を踏んだ)
- **CLAUDE.md を正本にする**: Codex 側に import 構文があるか未確認
- **両方に同じ内容を置く**: ドリフトの再生産。同じ事実が複数箇所にあると同期漏れが起きる(§7-2 と同じ理由)

**運用**:

- **サイズ**: 権威参照ファイルは**最も厳しいホストの上限**(現状 Codex の `project_doc_max_bytes` 既定 32 KiB。実値と出典は §7-3)に収まるよう薄く保つ
- **生成既定**: `/init-project` は `AGENTS.md` のみを生成する。既に `AGENTS.md` だけがあるプロジェクトにも `CLAUDE.md` を足さない
- **ホスト固有の指示の置き場**: `AGENTS.md` には他ホストでも通じる記述だけを置く。Claude Code 固有の指示は `.claude/rules/*.md`(**既定のファイル名は `claude-code.md`**。2026-09-21 決定 13)に置く(`AGENTS.md` の直接の読み込みを止めず、併せて読まれる — 既定値のもと。§7-3。**併存は 2026-09-22 に実機で確認した**〈Claude Code v2.1.278・既定値・上位に CLAUDE.md 系が無い clone。`AGENTS.md loaded` の行と、両ファイルに入れた乱数の合言葉の即答で確認〉)。`.claude/rules/` はホストが自動で読む**指示ファイル**であり、commit して共有する — §5-18 の状態ファイル(揮発性キャッシュ・gitignore 対象)には当たらない。skills がここを読取り・同期の対象外とする(§3)のは、ホストが自動で読むうえ、skill 本文のホスト結合を増やさないため。承知した欠点: rules 内のコマンドが陳腐化しても `/update-doc` では拾えない
- **互換形と Cursor CLI**: Cursor CLI は CLAUDE.md も読む(§7-3)ため、互換形の `CLAUDE.md` に他ホストで有害・無意味になる指示は書かない。`@path` import を展開する記載は Cursor 側に無く(**未検証**)、展開しなければ import 1 行の `CLAUDE.md` は**内容が重複しない**
- **導入済みプロジェクト(互換形)の移行**: **`/init-project` だけが、承認制で完成形への移行を提案する**(他の skill は提案しない)。import のみの `CLAUDE.md` は削除、import + 追記の `CLAUDE.md` は追記を `.claude/rules/` へ移してから削除(追記の中の口調を決めた節は、移行内容の提示で `AGENTS.md` 行きを勧める — `.claude/rules/` へ移すと skill が読まず、「応答の書き方」節から指せないため。§5-25)、**ルートの `AGENTS.md` への symlink の `CLAUDE.md` はリンクの削除だけを行う**(移す内容は無い。2026-09-21 決定 16)。**それ以外のファイルへの symlink は解決先の内容に応じて上の 2 分岐に従い、リンク先は書き換えない**。削除の前に「`AGENTS.md` を直接読めない環境で使う人がいないか」を確認し、いれば残す(`CLAUDE.md` への外部参照があるときは、下の「移行の規律」の提示を経てユーザーが判断する)
- **未移行プロジェクト(`CLAUDE.md` のみ)の移行**: `/init-project` は既存 `CLAUDE.md` を検出したら AGENTS.md への移行を提案する。移行後の既定は完成形(記述を `AGENTS.md` へ移して `CLAUDE.md` を削除。Claude Code 固有の記述だけ `.claude/rules/` へ)。`AGENTS.md` を直接読めない環境で使う人がいる、または `CLAUDE.md` への外部参照(他ツール・CI)があるときだけ、互換形を選べる。互換形を選んだときも、Claude Code 固有の記述は `.claude/rules/` へ移す(`CLAUDE.md` は import 1 行になる。この規則は移行で作る互換形に適用し、既存の互換形の扱いは上の定義のまま。**`AGENTS.md` を直接読めない環境でも `.claude/rules/` が読まれることは公式記載からの推定で未実測** — 決定録の「実装時の確認事項」)
- **移行の規律**(上の 2 つに共通): ユーザーの**明示承認**を得てから実行し、**`--yes` でも省略しない**。**他ツール・CI が `CLAUDE.md` を直接参照している場合に壊れるため、移行提案時に参照の一覧を提示する**。**import を持たない他の CLAUDE.md 系(`CLAUDE.local.md` / `.claude/CLAUDE.md`)がルートに残り、削除後の最終状態が §3 のドリフト判定に当たるなら、承認前に警告する。当たらなくても残るファイルの一覧は提示する。残るファイルには書き込まない**(2026-09-21 決定 15)。これは `/init-project` の「既存を壊さない」原則(`init-project/SKILL.md`)に対する、**ユーザーの明示承認を条件とする例外**である
- **`AGENTS.md` を直接読めない環境**: 検出はせず**案内のみ**。`/init-project` の完了報告と `AGENTS.md` テンプレート冒頭に、`AGENTS.md` を直接読むかの確認方法と互換形の作り方を書く(確認方法の事実と限定は §7-3)。dev-workflow のフローでは `/understand-project` が権威参照ファイルを必ず Read するため、欠落するのは skills を使わないセッションに限られる
- **「PR の前の手順」の節**: `/ship-task` は、PR を開く前の Phase 4.5 で、取り込んだ後の作業ツリーの権威参照ファイルから、見出しが「PR の前の手順」の節を読む([Issue #373](https://github.com/Yuki-Maeda-valour/workflow/issues/373))
  - 節は任意で、無いプロジェクトでは何もしない。`/init-project` の雛形にも入れない
  - 見出しの名前は ship-task が決め、手順の中身(版を上げる・検査のコマンドなど)はプロジェクトが書く。skill 本文にはプロジェクト固有の手順を書かない(§3)。「応答の書き方」節(§5-25)と同じく、skill が名前で指す節である
  - 節の手順は書かれた順に行う。ファイルを変える手順は implementer に任せ、取り込みの後の review に通す。行い方の正本は ship-task の `references/integration.md` §6
  - 節に ship-task が行えない手順(人が行う手順)が残るときは、PR を開かずに止め、その手順と公開に要る値を報告する。Phase 4.5 を行わない実行(`--no-pr`・parent-child・`repo` が null など)で節があるときも、対話では同じく止める
  - 無人のタスクのイテレーションは、取り込みも節の手順も行わない。そのことを PR 本文に書き、merge の前に人が行う。発見のイテレーションの PR 本文は変えない
- **版**: この改訂への追従は **v4.3.0** で出した。マイナーでの旧値廃止(§4 の `source_of_truth`)は §8 の「後方互換な機能追加はマイナー」と緊張するが、影響範囲の小ささ(旧値を持つのは超小規模構成の profile のみ)を理由に承知の上で選択した(§8 の基準は変えない)。移行の注記は README と `CHANGELOG.md` に置く

出典: `docs/minutes/2026-09-09_壁打ち_AI非依存の開発基盤.md`(決定 5・6・13、派生判断 17・18)/ `docs/minutes/2026-09-21_壁打ち_権威参照ファイルの一本化.md`(決定 1〜6・8〜17 と帰結。決定 4・16 の反映先は §3、決定 8・9・17 は §4。2026-09-09 決定 5 の後半を変更)

### 7-5. 委託の解決(どのバックエンドで実行するか)

この節は委託の解決(どのバックエンドで実行するか)を扱う。③ の宣言方法・信頼モデル・implementer の扱いは §7-2 が正本であり再掲しない。ここでの ② はレビュー等の**委託先**としての MCP であり、**ツール接続としての MCP(§7-6)とは別概念**。

- **解決の規定は解決表が正本**(解決順・profile が宣言できる範囲・既定・② の未定・報告義務・解決できないときの縮退・役割語の一覧)。**本節は再掲しない**
- **解決表の置き場**: [`do-task/references/delegation-map.md`](../plugins/dev-workflow/skills/do-task/references/delegation-map.md)(共有アセットとして所有 skill の配下に置き、他 skill は兄弟参照で解決する。§6)。**役割語の一覧・派生名の体系・属性軸・解決順・ホストでの解決・解決できないときの縮退は解決表が正本**であり、本節が自ら持つのは原則(下の「なぜそうするか」)である。**本節の要約併記は v4.0.0(移行完了。§7-7)で終了した** — §7-2 の原則(同じ事実を複数箇所に書かない)に戻し、規定は解決表だけが持つ。**変更の向きは一方向** — 解決表を先に直す(**役割語を増やすときは解決表 §1 に足す**。本節に一覧を生やさない)

**なぜそうするか**:

- **なぜ役割語 + 解決表か** — §3 が禁じる「事実のハードコード」をツール軸でやっている状態の解消。新ホストが増えても解決表にホストの列を 1 つ足すだけで済む。却下: 「役割語 + 既定を括弧書き」(本文にホスト名が残り中途半端)/「ホスト別分岐を本文に書く」(500 行制限を圧迫し、ドリフトの主因を再生産)
- **なぜ順序固定・有効化のみか** — §5-17 のやり取りの範囲の判定と同型で既存の設計哲学に収まる。profile 無しでも動く(§3 の絶対規約)。組み合わせが少なくテストできる。却下: 「profile で順序も指定可能」(組み合わせ爆発で回帰テストが非現実的)/「役割ごとに指定」(役割数 × バックエンド数のマトリクスになる)
- **なぜ ③(CLI)を残すか** — MCP サーバーを提供しないベンダーでは ③ が唯一の経路になるため

出典: `docs/minutes/2026-09-09_壁打ち_AI非依存の開発基盤.md`(決定 1・2・10)

### 7-6. ツール接続としての MCP

**ツール接続としての MCP(本節)と、委託バックエンド ② としての MCP(§7-5)は別概念**。本節は「同じツールにどの AI からも繋ぐ」ための設定生成を扱う。

- **profile で 1 回宣言し、`/init-project` がホスト別の設定を生成する** — `.mcp.json`(Claude Code)と `.codex/config.toml`(Codex)。**スキーマ(キー名・値の形)は §4 の `mcp_servers` を正本とする**(同じ事実を 2 箇所に書かない。§7-2)
- **「1 宣言 → 2 形式」の等価性は完全ではない** — `.codex/config.toml` は**コメント・キー順序・整形を持ち全体 Write が既存を壊す**ため(書き込み手段の実在も前提にしない。§3)append-only で、**不一致の置換**ができず、**他記法が混在するファイルへの追記**もできない(後者は TOML パーサを検出できた環境では解消する)。**限界の一覧と報告義務は生成手順の正本(下記の `mcp-config-generation.md`)**
- **MCP サーバー自体は同梱しない**(理由は下の「なぜそうするか」)
- **完了時の案内は、生成・変更した設定ファイルに応じて出す**。ホストごとの説明と共通の説明を分け、片方だけを生成した場合も必要な説明を欠かさない([Issue #195](https://github.com/Yuki-Maeda-valour/workflow/issues/195))。
- **Serena を自分で設定する選択には、設定先と貼り付け用の設定例を案内する**。案内の手順は [`init-project/SKILL.md`](../plugins/dev-workflow/skills/init-project/SKILL.md) Phase 4-5 に置く。この案内で設定ファイルは書き込まず、既存の生成・承認の規則は変えない([Issue #196](https://github.com/Yuki-Maeda-valour/workflow/issues/196))。
- **生成手順の正本は [`init-project/references/mcp-config-generation.md`](../plugins/dev-workflow/skills/init-project/references/mcp-config-generation.md)**(`.codex/config.toml` の append-only・既存 id の判定と内容比較・退避条件・改行終端・生成後の 2 段階検証とロールバック・貼り付け用スニペット)。本節は方針だけを持ち、手順は再掲しない(§7-2)
- **Codex へ生成するのは `.codex/config.toml` の MCP のみで、カスタムエージェント定義は生成しない** — エージェント編成は §7-5 の ① としてホストに任せるため。公式の定義機構はプロジェクト層でも宣言できると読めるので、「ユーザースコープにしか住まない」ことは理由にしない(事実と出典は §7-3)。なお `codex agents` **サブコマンド**はセッション閲覧であり(実測)、定義は設定ファイル側の機構で行う(§7-3)

**信頼モデル**: §7-2 の信頼モデルの明示的な例外(方針は §7-2)。`/init-project` は解決後の宣言(サーバー名・コマンド・引数)を提示して**ユーザーのセッション内明示承認**を得てから設定ファイルへ生成する。「profile に書かれている = 承認済み」とは扱わない。**宣言が変わるたびに承認を取り直し、`--yes` でも省略しない**(明示承認の要件を運用に当てはめた派生規則。権威参照ファイルの移行と同じ扱い)。

**ゲートは経路ごとに適用範囲が違う**:

- **生成経路(profile → 設定ファイル)**: skill 側の明示承認が、ホストと実行モードによらず働く。**承認を得られない実行(非対話)では生成せず、理由を報告する**(§5-9)
- **設定ファイルを既に持つリポジトリ**(クローン直後・敵対的リポジトリ): 生成を経ないため skill 側の承認は介在せず、**ホスト側のゲートだけが防御になる**。Claude Code は対話セッションでのみ承認を求め(リポジトリにコミットされた一括承認設定は未信頼フォルダでは無視される)、`claude -p` / Agent SDK / クラウド実行では承認なしに読む。Codex はプロジェクトスコープの設定を信頼済みプロジェクトのときだけ読む(§7-3)

したがって **skill 側の承認とホスト側のゲートは互いの代替にならない**。生成した宣言は最終的にホストで実行されるため、これは §7-2 の原則に対する**明示的な例外**である。skill 側の承認が守るのは生成経路だけで、既に設定ファイルを持つリポジトリはこの skill の管轄外(ホスト側のプロジェクト信頼に委ねる)。

**なぜそうするか**:

- **なぜ profile 宣言 → ホスト別生成か** — 「同じ MCP をどの AI からも」を実現する最小の形。§3 の 3 層吸収と同型(1 つの事実 → ホスト別に展開)で、skills 集という性格を保てる。却下: 「検出と案内のみ(決定前の方式)」(AI 非依存化に寄与せず人間の規律依存になる)/「MCP サーバーも同梱」(別プロダクトになり、本文のホスト結合を何も解決しない)
- **なぜ信頼モデルを適用するか** — `.mcp.json` / `.codex/config.toml` / profile はいずれも commit される共有ファイルで、敵対的リポジトリが任意の MCP サーバー(= 任意のコマンド)を宣言できる。同型の任意コード実行を PoC で再現済み
- **なぜカスタムエージェント定義を生成しないか** — 却下: 「承認制でユーザースコープへ生成」(全プロジェクトに影響する変更を 1 プロジェクトの初期化が行う。定義形式の実物も未確認)

出典: `docs/minutes/2026-09-09_壁打ち_AI非依存の開発基盤.md`(決定 3・4・11)

### 7-7. 移行方針(段階移行と後戻りの防止)

この節は本文のホスト結合を解消していく移行の、単位・順序・後戻りの防止・版の刻みを扱う。

- **単位**: 基盤(解決表 + §6 の規約)を先に入れ、その後は skill 単位で移行する
- **順序**: 本文のホスト結合が多い skill から。量は §7 の測定コマンドで着手時に測り直す(語彙の選び方で数値が変わるため、順序を固定列として持たない。現行の測定コマンドは `.claude/` 等を含む広い語彙だが、順序の目安はこれで足り、検査と到達条件は下の「委託の語」で判定する)。決定時点の測定(決定録。範囲・語彙の明記は無い)では init-project が最多、§7 のコマンド(SKILL.md のみ・9 トークン)では do-task が最多
- **委託の語**: 移行の対象・検査・到達条件で使うホスト固有語は `Agent` / `SendMessage` / `ListAgents` / `Explore` / `general-purpose` / モデルエイリアス。**`.claude/` 配下の状態ファイルは別論点(未決)**であり、この語彙に含めない
- **検査範囲**: 各 skill の **skill 直下のファイル(画像を除く)・`references/` 配下・`scripts/` 配下**(`SKILL.md` と `references/` は 2026-09-09 のユーザー判断、`scripts/` と skill 直下への拡張は 2026-09-10 の追加)。**skill 直下を `SKILL.md` に限定しない**のは、`README.md` のようなレイアウト外のファイルに委託の語を置くと到達条件をすり抜けるため。`SKILL.md` だけを対象にすると、references に残るホスト結合(実測で `do-task/references/review-protocol.md` に 18 箇所)が到達条件をすり抜け、v4.0.0 に達してもホスト結合が残る。**`scripts/` を加える理由**: `scripts/` はモデル名を `--model` 引数と `{model}` プレースホルダで外から受け取る設計で、ホスト内蔵の委託機構(`Agent` / `SendMessage` / `ListAgents` / `Explore` / `general-purpose`)は shell / python から呼べないため、呼び出しとして現れることはない(実測 0 件)。スクリプトがホスト内蔵機構との関係を説明する必要が生じた場合は、`external-runners.md`(除外 2 本の 1 つ)を参照する形にし、スクリプト側で機構名を再掲しない — **正当な必要は参照で満たす**のであり、再掲は §7-2 のコピーにあたる。**拡張子の扱いは非対称**: **`references/` は design がドキュメント専用と定めたディレクトリで**ファイル集合が閉じているのでホワイトリスト(`.md`)で絞れる一方、**`scripts/` は任意言語のコードが入り**ファイル集合が開いているのでブラックリスト(画像だけ除外)しか成立しない。副理由として、`references/` の `.md` 限定は #7 が定めた `.bak` 退避イディオムの治具を巻き込まないためでもある。**`templates/` 配下は対象外**とし、理由は 3 ファイルそれぞれ次のとおり — `project-profile.yml.template` は **profile こそがモデルエイリアスの置き場**である(§3)/ `AGENTS.md.template` は**利用者プロジェクトへ生成される成果物**であって skill 本文ではない(**検査の管轄外という意味であり、ホスト固有語を持ってよいという意味ではない。生成物は複数ホストから読まれる(§7-3 の実測)ため、2026-09-10 に役割語と能力の記述へ移行済み。`AGENTS.md` を直接読むかの案内(§7-4)は明示的な例外。⚠ 生成先に解決表は無いので、skill 本文の移行と違って解決表を参照せず能力で書く**) / `specialist-agent.md.template` は **Claude Code 固有のエージェント定義 frontmatter そのもの**で、ホスト非依存化は §7-6 の管轄であり本節の語彙とは別論点
- **検査対象外ファイル(ここが正本)**: [`do-task/references/delegation-map.md`](../plugins/dev-workflow/skills/do-task/references/delegation-map.md)(解決表)と [`do-task/references/external-runners.md`](../plugins/dev-workflow/skills/do-task/references/external-runners.md) の **2 本**。**ホスト固有の解決を持つことがそのファイルの役割**であるため。ファイル側の自己申告は補助に留め、**判別の正本はこの除外集合**とする(自己申告マーカーは検査が判別できる契約にならず、判別規則が設計書に残らない)。`external-runners.md` の該当 2 箇所は ③ CLI と ① 内蔵の相互作用を説明する契約本文であり、役割語化すると意味を失う。この除外集合が無いと下の到達条件(references もゼロ)は到達不能になる。**除外の不変条件**: 解決表は委託の語の検査対象外だが、**モデルエイリアス名だけは自ら 0 件に保つ**(§3 の「解決表はエイリアスの一覧を持たず、指定方法だけを持つ」)。この不変条件は `scripts/validate.py` の機械検査で保つ
- **語彙の限界**: モデルエイリアス 4 語は**単語境界を持たない部分一致**なので、英単語の一部(`affable` / `opuscule` / `sonnets` 等)で**誤検出しうる**。単語境界を付けない理由は、**日本語文字が `\w` に含まれるため `\bopus\b` が『モデルはopus』を取りこぼす**(偽陰性 = 到達条件をすり抜ける危険側)一方、**誤検出は ERROR で落ちる安全側**であること。誤検出が出たら**その語を書き換えるか除外集合に足す**(行単位の免除規則は持たない)。あわせて**大文字小文字を区別する**ため、大文字で書かれた同種の衝突(`Agent` を含む文書名など)は見逃されない。実測(2026-09-10): `IGNORECASE` にすると `SKILL.md` の件数は **73 → 75**(増分 2 件は `init-project/SKILL.md` の概念語 `specialist agent` とファイル名 `specialist-agent.md.template`)
- **後戻りの防止は機械検査とレビュー観点の両方**(理由は下の「なぜそうするか」): `scripts/validate.py` が**全 skill の `SKILL.md`・`references/`・`scripts/` を検査し、未移行 skill を許容リストで除外する**(2026-09-10 のユーザー判断。許容リストは `scripts/validate.py` が持つ。自己申告マーカーではない。未移行 skill = 許容リストに載っている skill。上の除外集合と `templates/` は検査対象から外す)。移行のたびに許容リストから削る。削り忘れは `scripts/validate.py` の逆検査が WARN で知らせる。あわせてこのリポジトリの skill 変更レビューの観点に「ホスト結合の混入」を加える(§6)
- **版の刻み**: 基盤は 3.9.0(解決表が入ってから公開する)。移行は 3.9.x 系で刻み、**委託の語が全 skill の `SKILL.md`・`references/`・`scripts/`(上の除外集合を除く)でゼロになった時点**(= 許容リストが空の状態で `scripts/validate.py` が通る)で **v4.0.0** とする。移行途中の利用者は 3.9.x を使い続けても壊れない

**v4.0.0 に到達した(2026-09-10)**: 到達時の実測は `SKILL.md` **0**(基準 73)/ `references/`(検査対象外の 2 本を除く)**0**(基準 21)/ `scripts/` **0**(基準 0)= **計 0**(基準 94)。許容リストは `set()` で空。**移行は skill ごとに 7 本の PR** で行った — stack-research 1 / data-audit 3 / init-project 7 / update-doc 8 / reflect-decisions 8 / create-task 25 / do-task 42。⚠ **許容リストの定数は空でも残す** — `check_delegation_words()` と `check_migration_allowlist_staleness()` が参照するので、消すと後戻りを防ぐ検査が壊れる。⚠ **到達条件は「委託の語 0」だけでは足りない** — 0 件は「検査が何も見ていない」でも達成されるので、公開前に**委託の語を 1 つ含む治具 skill を置いて ERROR + exit=1 になることを実測する**(#7 で確立した方式。治具は消し忘れると exit=1 で落ちるので必ず気づく)。あわせて **§5 前文・§7-5 の要約併記も v4.0.0 で終了した**(§7-2 の原則に復帰。ホストの事実は解決表 か §7-3 が持つ)

**委託の語による実測(2026-09-09・上の「委託の語」の語彙)**: `SKILL.md` **73** / `references/`(検査対象外の 2 本を除く)**21** / `scripts/` **0** / 計 **94**。内訳は do-task 42(24 + 18)/ create-task 25(22 + 3)/ update-doc 8 / reflect-decisions 8 / init-project 7 / data-audit 3 / stack-research 1。

```bash
V='\bAgent\b|SendMessage|ListAgents|Explore|general-purpose|fable|opus|sonnet|haiku'
for s in plugins/dev-workflow/skills/*/; do grep -oE "$V" "$s/SKILL.md"; done | wc -l          # → 73
grep -rh -oE "$V" plugins/dev-workflow/skills/*/references/ \
  --include='*.md' --exclude='delegation-map.md' --exclude='external-runners.md' | wc -l        # → 21
for s in plugins/dev-workflow/skills/*/scripts; do [ -d "$s" ] && grep -rhoE "$V" "$s"; done | wc -l   # → 0
```

**この値は §7 前文の測定コマンドとその実測値とは別物であり、比較できない**(§7 側は `.claude/` を含む広い語彙で `haiku` を持たず、`\b` 境界も付けていない)。§7 側は移行順序の目安として現行のまま据え置き、**検査と到達条件は本節の語彙と除外集合だけで判定する**。

**エイリアスの世代交代に合わせる更新**: 検査語彙のモデルエイリアスは**スナップショット**であり、世の中に新エイリアスが出たら**次の 5 箇所を同時に更新する**。① 上のコードブロックの測定コマンドの語彙 → ② `scripts/validate.py` の `_MODEL_ALIASES` → ③ 同 `FORBIDDEN_PATTERNS` の日付付きモデル ID → ④ 同 版数 → ⑤ §7-3 の「最上位 / 上位 / 標準とエイリアスの対応」の表。**この順で直す**(design を先に直し、コードを合わせる。§5 の解決表と同じ向き)。⚠ **③④ から ① ② を導出しない** — ③④ は日付付き ID・版数を検出する正規表現で `mythos` を含み、**エイリアス集合の列挙ではない**。**導出はしないが同時に更新する**。⚠ **機械化しない**: 更新のきっかけが外部事象なので、① と ② を突き合わせる検査を足しても**両方が古いまま通る**。⚠ **§5-4 の「固定リストとして扱わない」とは別の話**(あちらは実行時に指定できるエイリアス集合)

**なぜそうするか**:

- **なぜ基盤先行 + skill 単位か** — 各回で検証でき、失敗しても影響が 1 skill に限定される。18 ファイルの変更が 5 反復・66 件の指摘を生んだ実績から分割の価値は実証済み。却下: 「一括(1 タスク・1 PR)」(レビュー不能な規模)/「役割種別で横断」(1 回の変更が全 skill に及び、skill ごとの文脈を見る作業と相性が悪い)
- **なぜ機械検査とレビュー観点の両方か** — 機械検査は測定可能な不変条件になり、段階移行と相性がよい(全 skill を対象にしたまま、未移行 skill を許容リストで除外できる)。リンク検査の拡張で同手法が効くことを実測済み。ただし語彙一致では拾えない文脈依存の結合が残るため、レビュー観点も併用する
- **なぜ完了をメジャーで示すか** — 「AI 非依存の到達点」を版で示せる。却下: 「すべてマイナー」(完了の節目がなく移行が終わらない)/「v4.0.0-rc から」(rc が長期化すると本番利用をためらわれる。このリポジトリに rc 運用の前例がない)

出典: `docs/minutes/2026-09-09_壁打ち_AI非依存の開発基盤.md`(決定 7・8・9 とその補足)

- **このカテゴリに免除規則は無い**: §5-24 の免除マーカーは委託の語検査には効かない。委託の語(ホスト内蔵の委託機構名・モデルエイリアス)は**役割語へ書き換えれば必ず消せる**ので、例外を書く必要がないため。書き換えて消せない語を持つ §7-7-1 とはここが分かれる

### 7-7-1. ホスト CLI 語(委託の語とは別カテゴリ。2026-09-17 追加)

上の「委託の語」は `Agent` / `SendMessage` / `ListAgents` / `Explore` / `general-purpose` / モデルエイリアスというホスト**内蔵**の委託機構名を対象にする。**このカテゴリは、ホスト内蔵の委託機構名以外のホスト結合を広く扱う**(外部 CLI 固有の語に加えて、MCP サーバ名・ホストのツール引数名・ホストの質問の道具名と引数名も含む)。それとは別に、implementer を外部 CLI(Codex / cursor-agent / Gemini)へ委託する経路(#51)を作るにあたり、**ランナー名・サンドボックスモード名・コマンド形・プラグイン/subagent 名**という外部 CLI 固有の語が skill 本文に混入する経路が新たに生まれたため、`scripts/validate.py` に別カテゴリ(`_HOST_CLI_WORDS` / `check_host_cli_words()`)を新設した。**既存の「委託の語」検査(`_DELEGATION_WORDS`)は変更しない**(語彙・スコープ・除外集合のいずれも 1 ビットも変えていない)。

- **対象語(限定を同じ文に置く: 「全域」ではなく検査範囲(下の「検査範囲」— skill 直下 + `references/` 配下の `*.md`、除外 2 本を除く)の実測が 0 件の語だけを入れる。**正当に具体名を持つ行を免除マーカー(§5-24)で外した後に 0 件であればよい**。§7 の測定コマンドと同じ考え方だが範囲が違う)**: `scripts/` / `templates/` を含めた全域では `cursor-agent` が **26 件**(`scripts/` 25 + `templates/` 1)・`gemini` が **6 件**(すべて `scripts/`)実在する(実測 2026-09-17)が、いずれも検査範囲外にあるため対象語として選べる。この **7 系統 14 語**はランナー名(`cursor-agent` / `gemini`)・サンドボックスモード名(`workspace-write` / `danger-full-access`)・コマンド形(`codex exec` / `codex review` / `codex mcp`)・プラグイン/subagent 名(`codex-plugin-cc` / `codex-rescue`)・MCP サーバ名(`claude-in-chrome` / `chrome-devtools`)・ホストのツール引数名(`run_in_background`)・ホストの質問の道具名と引数名(`AskUserQuestion` / `multiSelect`。実測 2026-10-06・Issue #148: 検査範囲で 0 件。skill ツリー〈scripts/・templates/ を含む〉では、除外した解決表の質問の節のほかは 0 件)
- **検査範囲**: 各 skill の **skill 直下のファイル(画像を除く)全部** + **`references/` 配下の `*.md`**(委託の語検査と同じ判断 — skill 直下を `SKILL.md` に限定しないのは、`README.md` のようなレイアウト外のファイルに置くと到達条件をすり抜けるため。既存との差分は「`scripts/` を対象外にする」点だけ)。**`scripts/`(および `templates/`)を対象外にする前提は委託の語検査と共通だが、結論は逆**: 前提(`scripts/` はモデル名や CLI 名を `--model` 引数のように外から受け取る実行層のアダプタである。design §7-2)は共有するが、委託の語検査はこの前提から「ホスト**内蔵**の委託機構名は shell / python から呼べず呼び出しとして現れない(実測 0 件)、だから `scripts/` を対象に含めてよい」と結論し、このカテゴリは同じ前提から「`scripts/` は**外部 CLI** の名前を正当に持つ場所だから対象外にする」と逆の結論になる。`templates/` も同じ理由(CLI 名を正当に持ちうる)で対象外
- **除外ファイル**: 委託の語検査と同じ 2 本(`do-task/references/delegation-map.md` / `do-task/references/external-runners.md`)を共有する。3 本目には増やさない
- **大小の扱いは既存カテゴリと異なる**: このカテゴリは **`re.IGNORECASE` で大小を無視する**。理由は `Codex に実装を委託する` のような**大文字始まりの製品名・コマンド名が最も混入しやすい書き方**であること。既存の「委託の語」は大文字小文字を区別したままなので(§7-7 の「語彙の限界」)、**同じ検査基盤の中に大小の扱いが異なる 2 カテゴリが並存する**。実測(2026-09-17): `Codex exec` / `Cursor-agent` / `Gemini` のような大文字始まりの用例は skill ツリー全域(検査範囲 + `scripts/` + `templates/`)で 0 件のため、`IGNORECASE` にしても誤検出しない。**2026-09-17 決定 23 は「コマンド形・サンドボックスモード名・プラグイン/subagent 名」の 3 系統だけ大小無視と書いているが、ランナー名も同じ理由(大文字始まりの製品名・コマンド名が最も混入しやすい書き方であること。2026-09-17 決定 23 の根拠文自体が `Gemini` を例に挙げている)で含める** — 実装は 7 系統 14 語すべてに `IGNORECASE` を適用する
- **境界の扱い(2026-10-06・Issue #101)**: 通常 12 語(ランナー名・サンドボックスモード名・コマンド形・プラグイン/subagent 名・ホストのツール引数名・ホストの質問の道具名と引数名)は、左右に `[A-Za-z0-9_-]` が隣接しない **ASCII 境界**を付ける。先頭・末尾、日本語(助詞を含む)・空白・句読点・引用符・`/`・`.`・`@` は境界になる。`Geminiに実装を委託する` / `Codex execで委託` / `cursor-agentで実装` を検出し、`my-cursor-agent-wrapper` / `geminibot` / `workspace-writer` / `x-codex-rescue-y` は検出しない。語本体の大小無視は維持し、**境界の文字クラスだけ `(?-i:...)` で大小無視を無効化する** — `re.IGNORECASE` の `[A-Za-z]` は ASCII 外の `İ` / `ı` / `ſ` / `K` にも一致するため。`é` を含む ASCII 外の文字は境界として扱う。Unicode の `\b` は日本語直結を取りこぼすため使わない。コマンド形の `\s+` は複数空白・タブ・全角空白・改行を引き続き許容し、ファイル全体から検索する。一律の `re.ASCII` はこの空白の契約を変えるので付けない。跨行の一致は開始行の行番号・免除マーカーで判定する。委託の語(§7-7)・周辺プロジェクト名(§5-24)は別の境界契約を維持する
- **MCP サーバ名と境界の限界**: MCP 2 語(`claude-in-chrome` / `chrome-devtools`)は左右とも境界の無い部分一致を維持する。`chrome-devtools-mcp` / `chrome-devtools-mcp@latest` のほか、未列挙の接頭・接尾の派生名も検出するため、派生名を別語として追加しない(語数に数えない)。`my-chrome-devtools-wrapper` / `claude-in-chrome-helper` のような合成例も検出する(実在パッケージと主張するものではない)。MCP 語を含む無関係な別語の誤検出は受容し、正当な記述は **理由付き行マーカー**で免除する。一方、通常語の `Gemini2` / `gemini_bot` / `cursor-agent-wrapper` は非検出となる。全ホスト関連パッケージの意味的な判別は保証しない。**§5-24 の免除マーカーはこのカテゴリには効く**(委託の語や除外の不変条件には効かない) — MCP サーバ名は生成する設定の識別子そのもので、役割語へ書き換えて消せないため。免除は一致開始行だけに効き、理由なし・空白だけの理由では免除しない。**ファイルごと除外にはしない**(その先で新しく混入しても捕まらなくなる)
- **質問の道具名と案内(2026-10-06・Issue #148)**: `AskUserQuestion` / `multiSelect` の ERROR は、案内が解決表の質問の節(`delegation-map.md` §8)を指し、ほかの語の案内(external-runners.md へ移す)と分ける。案内は、どのパターンに一致したかで選ぶ。`multiSelect` は大小を無視して照らすので、UI 部品の名前 `MultiSelect` / `multiselect` にも一致する。正当な記述は理由つきのマーカーで外す
- **既知の限界(3 件。理由は各々同じ文に書く)**: ① **単独の `codex` は検査語に入れない** — 設定ファイルパス形 `.codex/config.toml`(実測: `SKILL.md` 21 件 + `references/` 6 件、いずれもパス形)と衝突するため。コマンド形 3 種(`codex exec` / `codex review` / `codex mcp`)で CLI としての混入は検出できる。② **`read-only` は検査語に入れない** — 「読み取り専用」の英語表記という一般語と衝突するため。サンドボックスモード名は 3 値のうち 2 値(`workspace-write` / `danger-full-access`)を検出すれば、モード指定を skill 本文に書く行為自体は検出できる。③ **単独の製品名(`Codex` / `Cursor` / `Claude Code`)は検査語に入れない** — `init-project` に正当な散文用例がある(実測: `Codex` が `SKILL.md` 4 件・`references/` 3 件、`Cursor` が `SKILL.md` 2 件)ため。コマンド形・サンドボックスモード名・プラグイン名を大小無視で検出するため、実際に委託を書こうとすれば多くの場合いずれかに触れるが、**製品名だけの散文は検出されない検出漏れを承知の上で選択している**
- **到達条件**: 配布物の ERROR 0 だけでは取りこぼしなしの証明にならない。既存 skill の一時コピーへ fixture を置き、7 系統それぞれの正例でホスト CLI ERROR 1 件・他カテゴリ ERROR 0 件・exit=1、Issue #101 の誤検出 4 例で全 ERROR 0 件・exit=0 を確認する(回帰テストは、一致が改行をまたがないケースを空白でない区切りの行で並べて 1 回で流し、ケースの行ごとの件数・ほかのカテゴリの ERROR 0 件・終了コードを確かめてよい。一致と免除の印はケースの行に閉じるので、1 ケースずつ流したときと同じことを確かめる。改行をまたぐコマンド形は 1 ケースずつ流す — [Issue #385](https://github.com/Yuki-Maeda-valour/workflow/issues/385))。全 14 語の単独・大小混在・日本語前後直結・句読点等の境界、通常 12 語の英字・数字・`_`・`-` の左だけ／右だけの隣接による非検出、ASCII 外の隣接による検出、MCP 派生名、コマンド内の空白と跨行の開始行判定を回帰テストで固定する。理由付きマーカー・理由なしマーカー・別行マーカー、単独製品名・`.codex/config.toml` 等の非検出、`references/*.md`・skill 直下の `README.md` と非 Markdown ファイルの検出、範囲外と既存除外 2 本の非検出も確認する。修正前の部分一致へ戻した、わざと壊したコピーで誤検出 4 例がすべて失敗することに加え、MCP の境界追加・Unicode `\b` 化・左右片側の境界削除・検査や大小無視の削除・ファイル全体の免除・`SKILL.md` 限定への後戻りも対応するテストで検出する。同じ配布物・走査範囲の免除前／後の `(ファイル, 開始行, 一致文字列)` を修正前後で比較し、意図した陰性以外の消失が無いことを確認する。fixture とわざと壊したコピーを除去し、最後に配布物の検証と全回帰テスト(回帰テストをすべて流すこと)を通し、`git status --short` に fixture 由来のエントリを残さない。質問の道具名と引数名は、案内が解決表の質問の節を指すこと・ほかの語の案内が変わらないこと・大小の変種・マーカー・範囲も、同じテストの中の、比べるための検出するケースと並べて確かめる

出典: `docs/minutes/2026-09-17_壁打ち_implementerの外部委託.md`(決定 23・24)・Issue #54・[Issue #101](https://github.com/Yuki-Maeda-valour/workflow/issues/101)(2026-10-06 のユーザー決定・設計)・[Issue #148](https://github.com/Yuki-Maeda-valour/workflow/issues/148)

## 8. このリポジトリへの還元フロー

1. 各プロジェクトで skill に改善を加えたら、プロジェクト固有部分を profile / 動的検出に置き換えた形でこのリポジトリに反映する
2. `plugins/dev-workflow/` 配下を編集して commit → main を取り込む → バージョンを plugin.json / marketplace.json で上げる(配るプラグインを変えた PR だけ)→ 全回帰テスト(回帰テストをすべて流すこと)を流す → PR を開く → merge。順序と、PR の本文に書く記録は、[AGENTS.md](../AGENTS.md) の「PR から merge までの順序」「PR の前の手順」の節が正本
3. 各プロジェクトでは `/plugin` の更新(marketplace update)で新版を取得

- 版の刻み: 後方互換な機能追加はマイナー、内部の移行・修正はパッチ、AI 非依存の到達点はメジャーで示す(委託の語の移行の版の刻み〈3.9.x → v4.0.0。2026-09-10 に到達〉は §7-7)
- Rust への移行の版の刻み(2026-11-07 に利用者が決めた。計画は [Issue #400](https://github.com/Yuki-Maeda-valour/workflow/issues/400)):
  - 移行の完了は v5.0.0 で示す。v5.0.0 は #400 の段階 7 で出す。段階 7 では、既定を Rust 版に切り替え、製品の Python 版と bash 版を外す。
  - v4 の間(v4.x)は、利用者の既定を Python・bash の旧版のままにする。Rust 版を選ぶ環境変数は `DEV_WORKFLOW_ENGINE` に決めた(2026-11-08。値の扱いは下の節)。段階 0b から試用の入口と実行ファイルを同梱する。段階 0〜6 の配布は、v4 のマイナーかパッチで出す。
  - v4 の最後の版の commit に git の tag を付け、「Python の最速系」(Python 版を速くし終えた最後の版)として残す。
  - 利用者の要件は v5.0.0 で変わる。python3・PyYAML が要らなくなる。Linux カーネル 5.6 以上・macOS 11 以上が要る。
  - なぜ移行の途中で既定を切り替えないか: v4 の途中で、利用者の要件(python3・PyYAML・bash・OS の版)を変えないため。
    - 例外: python3 の下限だけは、v4 の途中の #433 で 3.10 にそろえた(2026-11-07 に利用者が決めた)。理由は 2 つ。製品の一部(`diagnostic-*.py` など)が、既に 3.10 以上を要していた。テストの容器の Python が 3.10 で、下限の版でテストを流すため([Issue #433](https://github.com/Yuki-Maeda-valour/workflow/issues/433)。根拠は [testing.md](testing.md) の「Python の版の決まりの根拠」)。
  - なぜ v5.0.0 を移行の完了にするか: §7-7 の「完了をメジャーで示す」に合わせるため。
  - 却下: 「最初に Rust 版を配る版を v5.0.0 にする」。利用者が最初に挙げた案。v5.0.0 を移行の完了の節目にするため、採らなかった。

### Rust 移行の実装と配布(2026-11-08 決定)

- PR(変更を本流へ取り込む前に確かめてもらう依頼)を、実装の PR と配る PR に分ける。段階 2〜4 は並列に進める。出典は [Issue #400 の「進め方」の節](https://github.com/Yuki-Maeda-valour/workflow/issues/400)(2026-11-08)。
- 段階 0a([Issue #442](https://github.com/Yuki-Maeda-valour/workflow/issues/442))では、`native/`・`.github/workflows/`・検査の補助を作った。`plugins/`・`.claude-plugin/marketplace.json`・`setup.sh` は変えず、版と `CHANGELOG.md` も変えなかった。
- 段階 0b([Issue #443](https://github.com/Yuki-Maeda-valour/workflow/issues/443))から、実行ファイル 3 本と入口を同梱する。人が CI(変更を送るたびに自動で検査する仕組み)の成果物を取り込む。配布を開始する版は、main 取り込み後の v4 の次のマイナーとする。
- 段階 1a([Issue #448](https://github.com/Yuki-Maeda-valour/workflow/issues/448))では、開発用ソースに `resolve-task-dir` と旧版との比較を追加した。この段階では配布物を変えなかった。
- 段階 1b([Issue #450](https://github.com/Yuki-Maeda-valour/workflow/issues/450))では、新コマンドを含む 3 本と検査情報を取り込み、対象の skill と `loop.sh` を共通入口へつなぐ。配布元のソースと、入口を含む公開する SHA の検査は分ける。出所と検査手順は [testing.md](testing.md#段階-1b-の配布と導入の検査) に記す。
- 利用者向けに Rust を自動導入する処理は加えない。v4 の利用者の Python・PyYAML・bash の要件と既存の呼び出し方は維持する。
- [Issue #283](https://github.com/Yuki-Maeda-valour/workflow/issues/283)は、段階 2 で Git 設定の観測を比べるための入力と性質を固定する。廃止済みの #246・#282 の分割計画は再開しない。
  - 製品と既存の拒否条件は変えず、読み取り順序、処理量と時間の上限、変更の再検査、返す値のテストを追加する。
  - Python 内部だけの観察と、移行時に引き継ぐ性質は分ける。Rust 版との比較は未実施である。既存テストとの対応と、不具合を入れた独立コピーの確認方法は [testing.md](testing.md#git-設定の観測を移行へ引き継ぐテスト283) に置く。

`DEV_WORKFLOW_ENGINE` は、段階 0b から同梱する `bin/dev-workflow/launch.sh` が読む。段階 1b では保存先の解決をこの入口へ通す。既定は旧 Python のまま維持する。

| 値 | 1b の入口で選ぶ動作 |
|---|---|
| 未設定 | `resolve-task-dir` は同梱の旧 Python、`diff-snapshot` と `implement-guard` は同梱の旧版の `.sh`([D3](#diff-snapshotとimplement-guardの配布d3))。それ以外の未登録コマンドは終了 2 |
| `legacy` | 未設定と同じ |
| `rust` | Rust 版 |
| 空文字・ほかの値 | 設定の誤りとして終了 2 |

- 切り替えは profile(プロジェクトの設定ファイル)から読まない。Rust 版が使えないときも、自動で旧版へ戻さない。
- 製品の実行ファイルのパスを指定する環境変数は作らない。`DEV_WORKFLOW_TEST_NATIVE_BINARY` は、検査対象の実行ファイルをテストへ明示するためだけに使う。製品の入口は読まない。
- 段階 1b の配布物は `resolve-task-dir` と、段階 0b の `--version`・`--help`・`probe --json`・`probe --self-sha256` を持つ。Rust 実行ファイル自体は Git・外部コマンド・ネットワーク・設定ファイルを使わず、作業フォルダを変えない。
- sh の入口は、Rust の選択時に OS・CPU・最低 OS と、選んだ 1 本のハッシュを外部の道具で検査してから起動する。旧版は同じ配布の `resolve-task-dir.py` を `python3 -B` で起動し、Rust 用の条件を要求しない。条件と試し方は [runtime-requirements.md](../plugins/dev-workflow/skills/do-task/references/runtime-requirements.md#rust-版を試す条件段階-1b) にある。
- `probe` に旧版は無い。入口の `--version`・`--help` も、未設定・`legacy` では終了 2 になる。試しのコマンドが通っても、旧版との同等性や OS の保護機能を確認したとは扱わない。

### タスク保存先の解決(段階 1a)

- `dev-workflow resolve-task-dir --project-root ROOT [--task-dir PATH]` は、旧版の `resolve-task-dir.py` と同じ優先順位で保存先を読み取りだけで解決する。引数・出力・終了値の元になる約束は [task-directory.md](../plugins/dev-workflow/skills/create-task/references/task-directory.md) にある。
- 成功は JSON の標準出力と終了 0、解決失敗は JSON の標準出力と終了 1、候補複数は JSON の標準出力と終了 2 を返す。これらの標準エラーは空にする。引数の誤りは、旧版の `argparse` と同じ順序で検査する。
- 一覧は読めても子の情報を取得する権限がない場合は、旧版との出力の差を認める。旧版は未処理の `PermissionError` を標準エラーへ出し、標準出力は空で終了 1 になる。Rust は同じ対象の権限エラーを JSON の標準出力へ出し、標準エラーは空で終了 1 になる。
  - 利用者が 2026-11-08 に承認した差である。子を持つ管理ルートを `0400` にした専用ケースで検査する。出典は [Issue #448 の技術的考慮事項](https://github.com/Yuki-Maeda-valour/workflow/issues/448)。
- 非 UTF-8 のパスが出力に含まれ、旧版の標準出力が `utf-8:strict` の場合にも差を認める。旧版は `main` の JSON 出力時に未処理の `UnicodeEncodeError` を標準エラーへ出し、標準出力は空で終了 1 になる。
  - Rust は元のバイトを保持した標準出力と、解決結果の終了値を返す。標準エラーは空にする。旧 Python と Rust 本体を変更せず、この出力を維持する。
  - 利用者が 2026-11-09 に承認した差である。`utf-8:strict` と `utf-8:surrogateescape` の専用ケースで検査する。出典は [Issue #448 の技術的考慮事項](https://github.com/Yuki-Maeda-valour/workflow/issues/448)。
- 権限と非 UTF-8 の専用ケースは、通常の一致判定に混ぜない。通常の比較で認める差は、実行名の表示と独立コピーの絶対ルートだけである。ほかの出力と終了値の完全一致を保つ。
- 比較は Python 3.10 系と通常利用者で実行する。Linux 2 種類・Mac 2 種類の CI は Python 3.10.11 を使う。実行前後のファイルが変わらないことも確かめる。詳しい検査は [testing.md](testing.md#タスク保存先の比較段階-1a) にある。
- 旧 Python の実装は残す。段階 1b は配布と入口の接続だけを変更し、この節の解決契約と承認済みの差を維持する。入口は引数・作業場所・標準入出力・終了値を加工せず渡す。
- `loop.sh` は保持したプラグインの入口を使い、起動直前の環境確認、作業場所 `/`、fd 7 の閉鎖、解決失敗を終了 30 にする扱いを維持する。成功後の文字制限・保護パスの確認も変えない。

### 共通の終了値と入出力(C0a)

[Issue #453](https://github.com/Yuki-Maeda-valour/workflow/issues/453)で、C0の最初の共通部品を開発用ソースへ実装した。
#453では、配布物と既存の呼び出し元を変えなかった。D2(#542)からは、製品のCLIの共通の入出力として、配る実行物に入っている。C0aの完了は、C0全体や段階 2 の完了を意味しない。

| 依存順 | 対象 | 状態 |
|---|---|---|
| C0a | 数値の終了値、途中出力と `flush`、生バイトの入出力 | 実装済み。D2(#542)から、製品のCLIの共通の入出力として配る実行物に入っている |
| C0b | 処理量と時間の上限、開いたファイル実体の保持、再検査、必要な比較補助 | #456で実装済み。D2(#542)から、上限の部品(`Budget`)を配る実行物の`environment-guard`が、保持実体の部品(`dev_workflow_platform::fs`)を`loop-state`が使う |
| C0c | 単一子の実行と回収、数値の終了とシグナル終了の区別、必要な比較補助 | #458で実装済み。未配布 |

- `ExitCode` は0〜255を無変換で保持する。数値の終了値をシグナル終了へ変換する処理は加えない。
- `CommandIo` は借用した入力1本と出力2本だけを使う。ファイルやプロセスを開かない。
  - 入力は指定された固定長バッファへ1回だけ読む。先読み・再試行・行解析・文字変換をしない。短読・EOF・入力エラーをそのまま返し、終了値はコマンドが決める。
  - 途中出力は生バイトを書き切り、同じ出力先の `flush` が成功してから返す。呼出順に出力するが、別パイプの読取り側が観測する順序までは保証しない。
- 最初の出力失敗を保持する。コマンドがエラーを無視しても、以後の通常出力と最終出力は出さず、実行入口は終了1を返す。
  - 標準出力の失敗では、既存形式の診断を標準エラーへ一度だけ試みる。標準エラーの失敗では追加診断を出さない。既に出たバイト列は取り消せない。
- `execute` は実際の標準入出力を同じ期間だけ借りる。`execute_to` は借用先を指定する。通常終了時の最終出力は、既存の `emit_to` による標準出力→標準エラーの順を維持する。
- CLIの登録表へ入出力を渡す。`probe` と `resolve-task-dir` は短い変換関数で既存の本体へつなぐ。公開するコマンドと引数は増やさない。
- 共通のCargo設定、CLI入口と登録表、coreの公開する型とテストの変更担当は、タスクごとに1名へ固定する。管理担当と独立レビュー担当は実装担当から分ける。
- コマンド固有の走査規則・保存形式・拒否条件は共通層へ移さない。旧Python、既存の期待値、通常の比較条件も変えない。#448の承認済みの差は保存先の専用比較だけに限定する。
- C0aは処理全体の期限、処理量の上限、ファイル保護、子プロセスの監督を保証しない。出力失敗を無視したコマンドを強制中断する機能も持たない。
- APIの詳細は [native/README.md](../native/README.md#終了コードと入出力c0a)、検査と未確認の条件は [testing.md](testing.md#共通の終了値と入出力の検査c0a) に記す。

### 処理量と時間の上限・保持実体の検査(C0b)

[Issue #456](https://github.com/Yuki-Maeda-valour/workflow/issues/456)で、開発用の共通部品と専用比較を実装した。
#456では、配布物と既存の呼び出し元を変えなかった。D2(#542)からは、上限の部品(`dev_workflow_core::budget`の`Budget`)を配る実行物の`environment-guard`が使い、保持実体の部品(`dev_workflow_platform::fs`の`HeldDir`・`HeldFile`・`FileSnapshot`・`SnapshotMatch`・`FsError`)を`loop-state`が使う。単一子の実行と回収は下のC0cに記す。

- `core::budget` の `Budget` は、呼出元が決めた上限と絶対期限を保持する。既定値・リセット・期限の延長は持たない。
  - 項目数と総バイト数は加算後に上限を検査する。拒否した場合も消費量を戻さない。整数の桁あふれは保持し、後続の両方の加算を拒否する。
  - 期限確認は期限との等値を許す。残時間の取得は正の値だけを許す。加算・1ファイル上限・期限の確認を分け、呼出元が旧版と同じ順に組み合わせる。
- `platform::fs` の `HeldDir`・`HeldFile` は、開いた同じ実体を指すOSの識別子(fd)を所有する。開くときはリンクを辿らず、直前の属性と開いた実体を比べる。
  - `Full` は実体・種類・権限・容量・更新時刻・属性変更時刻を比べる。`DirectoryPath` は実体・種類・権限だけを比べ、子の増減による祖先の容量と時刻の変化を許す。
  - 絶対パスは `.`・`..` を保ったまま各段を辿る。指定ルートへの閉じ込めやパスの正規化は行わない。
  - `HeldFile::begin_read` は、読取り前に使用開始を記録する。本文を読む公開経路は排他的な `ReadSession` だけ。未読・EOF・拒否のいずれでも再使用を許さない。
- `core::fs::read_verified` は同じ `&mut Budget` を借用する。使用開始→宣言サイズの上限→本文読取り→同じ実体の `Full` 再検査の順に進む。
  - 毎回65536バイトを要求し、短読後も続ける。非空の読取りでは期限確認→総量加算→1ファイル上限の順を守る。項目数は加算しない。
  - 宣言サイズで総量を予約せず、実際の読取り長との一致も要求しない。失敗時に途中本文は返さず、消費量は保持する。
  - 最初の拒否後も再呼出しは `AlreadyRead` を返す。追加のOS操作と予算消費は0である。
- 期限は処理の途中で確認する方式である。停止中のOS呼出しを強制中断する保証はない。`NONBLOCK` でFIFOの書き手待ちは防ぐが、ファイルシステムの停止までは防げない。C0cの単一子実行も同じ限界を持つ。
- 親のパスを差し替えた後も、保持した旧親の本文を読める。最終の親パス再検査を一律には追加しない。名前の再検査が必要な呼出元だけが `HeldDir::verify_entry` を使う。
- 製品CLIは増やさない。検査用の接続では、C0aの `execute`・`CommandIo`・`ExitCode` と既存の比較補助を再利用する。

#### #454・R4Sへ引き継ぐ境界

[Issue #454](https://github.com/Yuki-Maeda-valour/workflow/issues/454)の読取り・上限・再検査の要件は、次の範囲まで共通部品で満たした。
R4Sの取得済みバイト列を扱う純粋部品は、下の [R4Sの節](#loop-state用の純粋部品r4s)に記す。#456の時点では、C0bからの接続と、S2Lの用途別の状態観測・走査は後続の作業だった。S2L(#468)で状態観測と走査を実装し、D2(#542)で製品の`loop-state`として登録した。C0bの部品は、D2から製品が使う(保持実体の部品`dev_workflow_platform::fs`を`loop-state`が、上限の部品`Budget`を`environment-guard`が使う)。

| 今回実装・検査した範囲 | 後続の呼出元が決めて守る範囲 |
|---|---|
| 保持した親から同じ実体を読み、開く前後と読取り後の属性を比べる | profileと状態読取りへの接続、対象ごとの比較項目と検査順序 |
| 同じ予算の累積値と絶対期限を引き継ぐ | コマンド全体での作成位置、既定値、走査とGit操作の消費量 |
| `ENOENT` だけを不在とし、`ENOTDIR`・権限エラーなどを区別する | `.claude` やprofileの不在で既定指定を返す条件、固定の診断文 |
| 共通の既定上限を設けず、1 MiBを超える入力もloopの許容範囲で比較する | 各用途の上限を指定する。`secret-profiles` の1 MiBを流用しない。loopの1ファイル64 MiBも共通の既定値にしない |
| 親差替え後に旧本文を返す検査と、明示的な名前の再検査を分ける | 状態の観測全体の後段走査で必要な判定 |
| 検査用の接続は保持した親とファイルのスコープを終え、本文の `Vec<u8>` だけを返す | S2Lでも親fdをYAML解析前に閉じる。R4Sは取得済みbytesだけを解析する |

環境確認用の読取りが持つ総量予約・予定長一致・親全段の自動再検査は、このloop型の読取りへ統合していない。
YAML解析・機密指定・状態保存・走査・子プロセス監督・配布の変更は含まない。
公開APIの詳細は [native/README.md](../native/README.md#処理量と時間の上限保持実体の検査c0b)、固定期待値・旧版との比較・未確認条件は [testing.md](testing.md#処理量と保持実体の検査c0b)に記す。

### 単一子の実行と回収(C0c)

[Issue #458](https://github.com/Yuki-Maeda-valour/workflow/issues/458)で、直接起動する子1個の共通部品と専用比較を開発用ソースへ実装した。
配布物・既存の呼び出し元・旧Python・版・CHANGELOGは変更しない。子孫全体の監督を受け持つR4Qは後続である。

- `core::process::run_child` は、呼出元の `Command`・固定stdin・同じ `&mut Budget`・実行と回収の絶対期限・取消要求を借りる。下位で予算や期限を作り直さない。
- `platform::process` は標準入力・標準出力・標準エラーの3本のパイプを所有する。待たずに読み書きできる設定と `poll` で同時に進める。引数・環境・作業フォルダは呼出元が決める。
- 出力はconsumer(受け取ったバイト列を処理する呼出元の関数)へ渡す。C0aの `CommandIo` へ直接書ける。数値終了はC0aの `ExitCode` を使い、`ChildStatus::Signaled` と区別する。
- stdout/stderr別の上限、保持する途中出力、予算の計数順はconsumerが決める。共通部は項目数・総量・1ファイルの量を自動加算しない。旧loopの超過前拒否と、加算後に拒否する用途を一律化しない。
- stdinの途中閉鎖は `BrokenPipePolicy::Reject` と `Close` を明示的に選ぶ。前者は `InputClosed`、後者は入力を閉じて出力と回収を続ける。送信済み長と早期閉鎖を保持する。
- `RunFailure` は最初の原因、回収済みの終了状態、kill/waitの失敗、回収期限切れ、未回収の `Child` を分けて返す。取消・期限・OS・consumerの原因を後始末の結果で置き換えない。
- 失敗時は親側の3本を閉じ、未回収で生存を確認できた直接子へSIGKILLを1回試みる。回収済みの子へ信号を送らない。
  - cleanupの絶対期限が既に切れていても、初回の非待機確認、必要なKILL、直後の非待機確認だけは行う。通常の待機・再試行では期限を確認し直す。
  - `try_wait` の `EINTR`/`EAGAIN` 以外の失敗後は、開いたパイプの閉鎖以外のOS操作を追加しない。`pending_child` の所有権を呼出元へ返す。呼出元は保持して明示的に回収し、破棄だけを回収と扱わない。
- 成功には直接子の回収と全パイプの終了の両方が必要である。孫が出力パイプを保持すれば元の実行期限で失敗する。パイプを閉じて生存する孫は成功後も残り得る。
- 期限と取消は処理の合間に確認する。consumerの停止やpanic、停止中のOS呼出し、実行順の遅延を期限で中断する機能はない。親死亡後の子の停止・回収も保証しない。親のSIGTERM/SIGINT/SIGHUPを自動で捕捉・再送しない。
- 別の回収処理やSIGCHLDの自動回収との競合、子孫の停止と不在証明は対象外である。R4Qの監督は後続である。YAML解析と機密指定は下のR4Sの純粋部品が扱うが、C0cからの接続と#454の用途別の入出力規則は未実装である。

型と停止順序は [native/README.md](../native/README.md#単一子の実行と回収c0c)、必須比較と保証を確かめた範囲は [testing.md](testing.md#単一子の実行と回収の検査c0c)に記す。

### loop-state用の純粋部品(R4S)

[Issue #454](https://github.com/Yuki-Maeda-valour/workflow/issues/454)は調査と互換条件の記録である。
[Issue #462](https://github.com/Yuki-Maeda-valour/workflow/issues/462)で、R4Sのうちloop-state用YAML解析・機密指定・glob照合を開発用ソースへ実装した。
#462では公開CLI・配布・呼出元を変えなかった。D2(#542)からは、この部品(同梱のYAML解析の`workflow-yaml-parser`を含む)を配る実行物の`loop-state`が使い、文字番号の列(`CodepointString`)を`environment-guard`も使う。
`core::loop_state`は渡された入力だけを使う。ファイル・Git・環境・時刻を読み取らず、外部Pythonを起動しない。

```text
取得済みbytes → UTF-8検査 → ノード作成 → 全ノードの明示重複検査
  → SafeLoader相当の構築 → 全要素の型検査 → glob検査 → 既定3件＋初出順

パスの整数列 ＋ 指定の整数列 → Python 3.10の規則によるglob照合
```

#### 文字表現とYAMLの採用部品

- `CodepointString`は非公開の`Vec<u32>`に、Unicodeの文字番号を順序どおり保持する。0〜0x10FFFFを受け、surrogate(UTF-16の代用符号の値)も失わない。2個のsurrogateを1文字へ合成しない。
- `try_from_codepoints`は値域外だけ`InvalidCodepoint { index, value }`を返す。空列・NULは文字型では受け、用途別に検査する。`String`やJSON文字列へ変換して一致を判定しない。
- YAMLのイベント解析には、`saphyr-parser 0.1.2`の局所修正版`workflow-yaml-parser 0.1.0`を採用した。元版のままでは、surrogate・Unicode改行・アンカー・構文条件・深さ制限が旧版と異なるためである。
- 上流commitは`478b9f76addf0687478113e0dd3a1dba86e4d274`。元crateのSHA-256は`f54c7c96aa2abeb55dbdcda75287722d5e454f020aaa817895d4d62b9785073a`である。
- `MIT OR Apache-2.0`のライセンス原文を保持する。直接依存は`arraydeque =0.5.1`と`thiserror =2.0.21`へ固定し、両方の既定機能を無効にする。間接依存は`Cargo.lock`で固定する。
- `Parser::new_from_iter`を使い、文字列用の最適化経路は使わない。スカラー値の整数列、旧版の文字・構文条件、EOF停止を局所修正した。上流の固定深さ制限と、環境を読む診断出力は含めない。
- この部品はイベントだけを作る。YAML 1.1の型解決と構築は`core::loop_state`が行う。元版・変更ファイル・ライセンス・更新手順は [UPSTREAM.md](../native/crates/yaml-parser/UPSTREAM.md)に残す。更新時も旧版との比較と追加の境界検査を省かない。

#### 受理条件と失敗の順序

1. 入力bytesを厳密なUTF-8と旧Readerの許容文字で検査する。先頭BOMは1個だけ除く。単一文書を解析し、alias(別の場所のノードへの参照)は同じ番号で保持する。
2. 全ノードの各mappingで、str tagの明示キー`secret_paths`が重複すれば拒否する。merge(別のmappingからの取り込み)と構築より前に調べる。使用しない子も訪問する。
3. PyYAML 6.0.3のSafeLoaderと同じ順序で構築する。未知tag、不正binary・日付、通常mappingのキーにできない値の拒否を維持する。SafeLoaderが構築しない子を一律検査しない。
4. 最上位がmappingなら`secret_paths`を得る。不在や最上位がmapping以外なら空配列とする。全要素が空でない文字列かを調べてから、glob(パスのパターン)を検査する。
5. 既定の`.env`・`.env.*`・`.dev.vars`を先頭に置く。完全一致の重複だけを除き、初出順を保つ。パスの正規化は加えない。

- `profile_patterns`の解析・明示重複・構築の失敗は`UnreadableYaml`。非配列・非文字列・空文字列は`NotStringList`。不正な指定は`InvalidGlob`である。
- `ProfileError::message()`は順に`secret_paths を安全に読めない`、`secret_paths が文字列配列でない`、`secret_paths に不正な glob がある`を返す。入力本文を理由へ足さない。
- `//`、`/`だけの指定、U+0000〜001F・007F、`'`・`"`・バッククォート・`$`・`[`・`]`・`{`・`}`を含む指定は拒否する。空白・`.`・`..`・バックスラッシュ・surrogateは独自に拒否しない。
- 明示値はmergeより優先する。merge配列は先頭が優先し、複数mergeキーは旧版の最後が優先する。自己merge・相互mergeも旧構築結果に従う。
- 型解決はYAML 1.1のままである。`yes`・`ON`はbool、`012`・`1:20`はint、`08`・`1e3`はstrになる。引用された値でも、非特定tagの`!`があれば型解決する。
- `LegacyIntLimit`は旧Pythonの整数変換設定を呼出元から受ける。0、または640〜2,147,483,647だけを受け、0は制限なしである。無効な設定は`InvalidLegacyIntLimit`で返す。環境からの既定値や新しい4300桁制限は設けない。YAML版の数字にも同じ設定を使う。

#### glob照合と承認済みの差

| 指定 | 旧Pythonと同じ意味 |
|---|---|
| `*` / `?` | `/`以外を0個以上 / 1文字番号。LFも対象 |
| `**` | LF以外を0個以上。`/`も対象 |
| `**/` | 空、またはLFを跨がない接頭辞と末尾`/` |
| 先頭`/` | rootからだけ一致。無ければLFを跨がない接頭辞の`/`直後も候補 |
| 末尾`/` | 対象自身、または`/`で始まるLFを跨がない子孫 |
| 終端 | 文字列末尾、または最後のLF1個の直前 |

- 指定の前後の`/`を全て除いてから照合の要素へ分ける。先頭・末尾の判定には除く前の指定を使う。空や`/`だけの指定は読み飛ばす。
- 大小文字はCPython 3.10・Unicode 13.0.0の1419組の固定表を使う。Rust標準の小文字化や正規表現の既定動作へ置き換えない。`secret_path`は任意の指定をそのまま照合し、機密指定の検査を追加しない。
- 唯一の承認済み差は、Pythonの実行環境の再帰上限だけで拒否される有限な入力を、Rustが反復処理で受理することである。2026-11-09の利用者の判断を#462へ記録した。新しい深さ・容量の上限は設けない。
- 固定入力`constructor/merge_chain/1100`では、旧版の`RecursionError`による拒否と、Rustの既定3件の受理を別々の期待値で確認する。scalarの自己参照、任意の`RecursionError`、未知の失敗へ許可を広げない。#448で承認した別用途の差も転用しない。
- ファイルの不在判定、C0b/C0cへの接続、S2Lの全7コマンド・状態保存・走査、`secret-profiles`等の他用途、R4Qの移植は含めない。R4A/R4Bの移植は別の節に記す。公開CLI・配布物・呼出元・版・`CHANGELOG.md`は変更しない。

#### 後から見つけた旧版との違い(2026-12-25・R4H-2 #548)

`workflow-yaml-parser`に、旧版(PyYAML)と違う読み方をする所が2つあった。どちらも旧版に合わせて直した。
1つ目は、旧版が読む形を「読めない」で止める。2つ目は、止めるだけでなく、終了0のまま違う中身を読むこともある。

1つ目: 親の鍵と同じ字下げに`|`か`>`が来る形。例は次のとおり。

```yaml
meta:
  b:
  |
    foo
```

- 原因: `fetch_block_scalar`が、`|`・`>`自身を鍵の候補に入れていた。PyYAMLは、同じ段の鍵の候補を消すだけである。
- 直し: PyYAMLと同じ順にした。

2つ目: 列の中の1組の対応表の値が、2つ以上の要素を持つ`{}`の形。例は次のとおり。

```yaml
z: [a: {b: c, d: e}]
```

- 原因: 上流の部品は、列の中の`a: …`に出会うと、省かれた`{`と`}`の印を自分で足していた。その状態を`[`の分しか持たないので、内側の`{}`の`,`で外側の対応表を閉じていた。
- 直し: 省かれた`{`と`}`の印を足す処理と、その状態を無くした。PyYAMLも印を足さず、鍵の印だけを見て構文の側で1組の対応表を作る。同梱の構文の側(`parser.rs`)は、もとから同じ作りである。
- `{}`の分の状態を足す案は採らなかった。PyYAMLに無い状態が残り、似た違いが出る余地も残るためである。

両方に共通すること:

- 期待をPyYAML 6.0.3の結果に固定した単体テストを足した。閉じ忘れや括弧の取り違えが、今までどおり止まることも確かめる。
- 効く範囲: 同じ部品を使うS2L・S3D・製品の`loop-state`のソースにも効く。
- 今のソースには、旧版との差は残っていない(下の「確かめた範囲」の入力で0件)。

v4.56.0とv4.56.1で配った`loop-state`にあった差(D3で作り直した実行ファイルで直る):

- 記録は [Issue #574](https://github.com/Yuki-Maeda-valour/workflow/issues/574) にある。
- `DEV_WORKFLOW_ENGINE=rust`のときだけ起きる。未設定と`legacy`は旧Pythonを使うので起きない。
- 普通の書き方では起きない。`.claude/project-profile.yml`に、上の2つの形のどちらかがあるときだけ起きる。例えば`secret_paths: [private/*]`は、旧版と同じ結果になる。
- 差は次の3種類である。1つ目の形で見つかったのは「読めないで止める」と、理由の文の違いだけだった。

| 差 | 入力の例 | 旧版 | 配布済み |
|---|---|---|---|
| 読めないで止める | `z: [a: {b: c, d: e}]` | 読む | 終了20で止める |
| 機密指定を落とす | `z: [k: &m {x, ? secret_paths : [private/*]}]`の次の行に`<<: *m` | 終了0。`private/*`が入る | 終了0。`private/*`が入らない |
| 旧版が止める物を通す | `secret_paths: [a]`の次の行に`z: [k: {? secret_paths : 1, ? secret_paths : 2}]`(重複した鍵) | 終了20で止める | 終了0で通す |

- 3種類目は、重複した鍵のほかに、文字列の一覧でない`secret_paths`を`<<`で取り込む形でも起きる(例: `z: [k: &m {a, secret_paths}]`の次の行に`<<: *m`)。

確かめた範囲(2026-12-25・作業機のLinux x86_64。終了の区別・理由・読んだ機密指定の一覧を旧版と比べた):

- 実行ファイルでの比較: 同じ`project-profile.yml`を渡し、`snapshot`の結果を3,158件で比べた。配布済みは`linux-x86_64`の1本である。

| 結果 | 配布済み | 今のソース |
|---|---|---|
| 旧版と同じ | 2,824件 | 3,158件 |
| 読めないで止める | 300件 | 0件 |
| どちらも止めるが、理由の文が違う | 30件 | 0件 |
| 旧版が止める物を通す | 3件 | 0件 |
| 機密指定を落とす | 1件 | 0件 |

- 今のソースの部品での比較: 短い文字列の全組み合わせ2,219,072件と、決まった種で作った1,200,008件で、差は0件だった。入力は、`[]`と`{}`・`? `の鍵・アンカーと別名・`<<`・重複した鍵・タグ・2つの文書になる形を含む。
- 配布済みの`linux-arm64`とMacの実行ファイルは未確認である。
- 代表の12件は、旧版の結果を期待にした単体テスト(`single_pair_mappings_keep_secret_patterns_and_duplicates`)で固定した。上の大きい比較は手元だけで流し、CIでは流さない。

公開APIは [native/README.md](../native/README.md#loop-state用の純粋部品r4s)、固定期待・旧Python・Rustの比較と未確認条件は [testing.md](testing.md#loop-state用の純粋部品の検査r4s)に記す。

### 本文の正規化と確認用の値(R4A task-digest)

[Issue #460](https://github.com/Yuki-Maeda-valour/workflow/issues/460)で、`task-digest.py`と同じ本文正規化・確認用の値・引数・入出力を開発用Rustソースへ実装した。
製品CLIの登録表とhelpへは接続していない。`task-digest`のコマンドは、配る実行物に入っていない(D2〈#542〉からは、端末の幅を読む部品`dev_workflow_platform::task_digest::stdout_columns`だけを、配る実行物の`loop-state`が使う)。

- `cli/src/commands/task_digest/`が、UTF-8の確認、本文の正規化、SHA-256の先頭16桁、引数の診断、専用の出力処理を持つ。
- 先頭BOMは1個だけ除く。CRLF・CRをLFへ変え、LFで分割する。各行末の半角スペースとTABだけを除く。
- フェンス全体を検査してから、外側にちょうど1個ある`## 追加修正記録`の節を除く。最初の外側の節より前の可変ヘッダー3種、外側の空行も除く。
- 外側のチェック済み行を未チェックへ変える。字下げはPython3.10の正規表現の空白集合を使う。残る行をLFで連結し、末尾LFを加えずに値を計算する。
- フェンスは旧版独自の規則を保つ。未閉鎖と対応外の外側の字下げを拒否する。Unicodeの正規化や一般的なMarkdown解析は加えない。
- `platform::task_digest`は、リンクを辿る`stat`、`O_NONBLOCK`でのopen、同じfdの`fstat`、同じ実体からの読み取りを行う。通常ファイルへの親・末端リンクを許す。
- 開く前にFIFOへ変われば待たずに拒否する。開いた後のパス変更では元の実体を読む。inode一致、読み取り後の再検査、量や時間の上限は加えない。
- C0aの`CommandIo`と出力の型を使う。共通の`execute_to`へは空の成功出力をsinkへ渡し、実際の出力と終了値は専用処理が決める。C0bのリンク拒否は流用しない。
- 成功は値とLF・終了0、読み取り・UTF-8・構造の拒否は終了1、引数の拒否は終了2である。通常の出力失敗は旧Pythonの診断と終了120を保つ。書き込み・flush・部分出力を分ける。
- `COLUMNS`はPython3.10の整数変換へ合わせる。数字の桁数は符号とunderscoreを除き、Unicode数字と先頭0を含む。既定4300桁を超えればstdoutの端末幅へ戻る。
- 有効な`PYTHONINTMAXSTRDIGITS`の0(無制限)または640以上を反映する。Python起動前の無効設定、Pythonの`-X`と実行中の上限変更APIは再実装しない。
- 端末幅取得だけに既存`rustix`の`termios`を追加する。外部依存の版と自作のunsafeは増やしていない。

#### 承認済みの特殊な入出力3条件

2026-11-09の利用者承認に基づき、次の条件だけ例外の詳細表示を固定診断へ変える。
終了1と空の標準出力は維持する。任意の例外や#448・R4Sの承認済み差へ広げない。

- 書き手を開いた非同期stdinにデータがなく、読み取りが待ちを要求する場合は、`算出できない: 非同期の標準入力にデータがない`とLFを出す。
- バッファなし出力で成功値のstdoutが切断したパイプなら、`算出できない: 標準出力のパイプが閉じている`とLFを出す。
- バッファなし出力でLinuxの`/dev/full`への最初のwriteが`ENOSPC`なら、`算出できない: 標準出力の空き容量がない`とLFを出す。
- stdoutの2条件は、元のstderrが空・成功値・書き込み済み0・最初のwrite失敗に限る。`/dev/full`は実際に書く同じfdの文字デバイスmajor=1・minor=7で確認する。任意writer、別デバイス、flush失敗、部分出力へ広げない。
- `PYTHONUNBUFFERED`は生バイトを旧CPython3.10と同じ規則で読む。未設定・空・先頭ASCII空白と符号を許した末尾までの整数0だけが無効である。末尾空白、非UTF-8、非ゼロ値は有効である。
- stderrの書き込み失敗は通常時120・バッファなし時1を保つ。固定診断は通常のstderrと同じUTF-8・ASCIIの処理を通す。

APIは [native/README.md](../native/README.md#本文の正規化と確認用の値r4a-task-digest)、固定期待との比較と手元実測は [testing.md](testing.md#task-digestの比較r4a)に記す。

### origin判定とGit設定の確認値(R4B)

[Issue #461](https://github.com/Yuki-Maeda-valour/workflow/issues/461)で、`origin-repo.py`と`git-config-digest.py`を開発用Rustソースへ移した。
製品CLIの登録表・help・既存呼出元へは未接続である。2つのコマンドは、配る実行物に入っていない(D2〈#542〉からは、端末の幅を読む部品`dev_workflow_platform::r4b_process::stdout_columns`を配る実行物の`environment-guard`が使い、印字できる文字の表`r4b_support/unicode.rs`を`loop-state`が使う)。

- `cli/src/commands/origin_repo/`がoriginを判定する。JSONは`origin`・`same`・`repo`・`form`・`vcs`・`reason`・`push_url_sha256`の順の7項目を保つ。
- Gitは`remote`→`remote.origin.vcs`→fetch URL→push URL→同一先の判定→必要なTLSまたはSSH設定確認の順に実行する。URL書換えはGitに任せ、拒否後の追加起動を行わない。
- fetch/pushが各1本のときだけpush URLのSHA-256を保持する。認証情報を除いた送信先だけを`repo`へ返し、URL・Git/SSH出力・設定値を診断へ転記しない。
- `cli/src/commands/git_config_digest/`は、Gitが返した3つの所在と、共有`config`・各作業ツリーの`config.worktree`を記述する。
- `lstat`・`readlink`・リンク先の`stat`で不在・通常ファイル・リンク・その他を分ける。ENOENT/ENOTDIRは不在とし、リンク先が通常ファイルの場合だけ項目を読む。
- `git config --file <path> --no-includes --list -z`の順序、重複、値なし/空値を保つ。include宣言は材料へ含めるが、この読取りでは展開しない。
- パス・リンク字面・設定値をASCIIエスケープし、キーをソートした空白なしJSONのSHA-256を作る。表示は`sha256:`と小文字64桁・末尾LF、終了0である。
- `--expect`一致は無出力・終了0、不一致は`git 設定のダイジェストが --expect と一致しない`とLF・終了1。不正形式と読取り失敗は終了2とする。
- `platform::r4b_process::capture`はstdinを`/dev/null`にし、stdout/stderrを同時に読む。originのGitは無期限、SSH設定の展開とdigestの各Gitはそれぞれ10秒である。全体を10秒にはしない。
- 時間切れでは直接子だけをkill/waitし、親のパイプを閉じる。孫のEOFは待たず、子孫全体の停止は保証しない。回収用の新しい期限・容量制限は加えない。C0cへ一律に接続しない。
- 引数の省略・重複・短縮・未知引数は旧argparseの順序を維持する。有効な`COLUMNS`を優先し、未設定・無効・0・負値ではstdoutの実端末幅を使う。端末取得の失敗時だけ80へ戻す。

#### R4Bに限る承認済みの差

出典は#461の2026-11-10の利用者判断である。旧Python・既存テスト・UTF-8設定の通常比較は変更しない。他コマンドの承認差は流用しない。

1. originのGit出力が厳密なUTF-8として読めない場合は、空stdout・終了1・UTF-8の`git の出力を読めない`とLFを返す。Git失敗の終了2へ混ぜない。SSHの解釈失敗は既存の拒否理由を含むJSONと終了0を維持する。
2. stdout/stderrの書き込み・flush故障はC0aで終了1とする。stdout故障の診断は`dev-workflow: 標準出力に書けません: <OSのエラー>`とLFである。診断先も故障すれば診断なしを許し、途中stdoutを空とは定めない。
3. Pythonの文字コード設定だけに由来する文字解釈は、引数・診断・`COLUMNS`・確認値材料のパス/リンク字面を含め、UTF-8と`surrogateescape`へ固定する。不正バイトを保持する扱いであり、originのGit/SSHの厳密なUTF-8検査を緩めない。
   - stdout/stderrは常にUTF-8とする。`PYTHONIOENCODING`・`PYTHONUTF8`・`PYTHONCOERCECLOCALE`・localeによる旧版の例外、エスケープ、分類、折返し、確認値、`--expect`、呼出列の差を個別期待へ固定する。
   - ファイル操作、Git引数、環境変数の生バイトを維持する。非UTF-8のファイル名設定でパス由来の確認値が変わり、Rustへ旧値を渡した場合も、既存の不一致診断と終了1を使う。

専用exampleの`r4b_contract`だけが2モジュールを起動し、C0aの`CommandOutput`・`emit`を使う。
Linux2種・Mac2種のCIは各ビルド2回と署名後Macの両CPUで専用比較を必須とする。検査用実行物は転送用だけに含め、配布物へ入れない。

```text
旧Python2本 ─────┐
                 ├─ 同じ物理入力 → 固定期待・出力・呼出順・入力無変更を確認
r4b_contract ────┘
```

APIは [native/README.md](../native/README.md#origin判定とgit設定の確認値r4b)、検査手順と手元実測は [testing.md](testing.md#r4bの比較)に記す。

### タスク本文の復元の内部部品(R4R)

[Issue #473](https://github.com/Yuki-Maeda-valour/workflow/issues/473)で、旧helper `plugins/dev-workflow/skills/do-task/scripts/restore-taskmd.py` と同じ結果を返す内部部品を、開発用Rustソースへ移した。
製品CLIの登録表・help・既存呼出元(`implement-guard.sh`・SKILL.md など)へは未接続であり、コマンド(`restore-taskmd`)は配る実行物に入っていない。D2(#542)からは、地域設定の書き換え(`coerce_c_locale`)を配る実行物の`environment-guard`・`loop-state`が使い、ファイルの種類の定数(`S_IFDIR`・`S_IFLNK`・`S_IFMT`・`S_IFREG`)を`environment-guard`が使う。
段階3の `implement-guard restore-taskmd`(S3I-A #474)が同じプロセスで呼ぶ予定である。独立コマンド `restore-taskmd` の登録は段階4に残す。

- 引数は `restore` と5つの組(`--source`・`--destination`・`--expected-mode`・`--expected-sha256`・`--cp`)を1回ずつ受け、バイト列で判定する。違えば TERM・INT・HUP の処理を設定せず、`REASON=internal-argument` と終了値33を返す。
- 作業は300秒とする。期限はC0bの `Budget::remaining` で見て、期限ちょうども拒否する。子の停止は TERM 後5秒・KILL 後5秒、後片付けは5秒、監視の間隔は0.05秒である。
- 読み取りの単位は65536バイト、応答の上限は4 MiB、`cp --version` の出力の上限は8192バイトである。
- 退避本文と復元先は、`/` から親の各段をリンクを辿らずに開く。復元先と同じ親に mode 0700 の `.restore-taskmd-<16進32桁>` を作る。
- fd の別名(`/proc/self/fd`、次に `/dev/fd`)で短いコピーを試し、GNU `cp -aL --reflink=never` で準備し、`renameat` で公開する。
  - GNU cp は、旧helperと同じく、`--version` の確認・別名ごとの短いコピー(全部で0〜2回)・本体のコピーの場面で起動する。2026-11-12 02:54の決定(管理担当が利用者の委任で決めた)の文:「R4R #473(restore-taskmd の部品)は、旧版どおり GNU cp を起動してよい。」
    - 決定の理由(要約): `cp --archive` 相当のコピー(mode・時刻・ACL・拡張属性)・cp の診断・Mac の `fd-copy-unavailable` の停止の契約は、Rust の中で同じ結果を作れない(OS ごとの `unsafe` が増える)。そのため「Rust の中で同じ結果を作れないもの」に当たる。本文の復元は呼ばれる回数が少なく、起動の回数を減らす目的にも反しない。
  - このため、2026-11-11 23:19の決定(Rust の中で同じ結果を作れる道具は起動しない。道具の例に cp を含む)は、R4Rの cp には当てない。
- 処理の順は、旧helperの関数の順のまま保つ。失敗から理由への対応と、`TOUCHED` と `TEMP` の決まりも旧helperと同じにする。
- 応答の行の形とC風引用は、旧helperと同じバイト列にする。
  - C風引用は、パスに制御文字(0〜31番と127番)・`"`・`\` があるときだけ、全体の前後に `"` を付ける。
  - 7〜13番は `\a`・`\b`・`\t`・`\n`・`\v`・`\f`・`\r`、`"` は `\"`、`\` は `\\` に書き換える。ほかの制御文字は `\` と8進3桁にする。UTF-8でないバイトはそのまま残す。
- `--cp` は Python 3.10 の `os.path.realpath`(strict でない)と同じ規則で、文字列の上で解決する。リンクの連鎖は991段まで解決し、992段で旧helperの `RecursionError` と同じく `runtime-unavailable` にする。`/bin` がリンクの機械で `/bin/cp` を経るときは、1段多く数える。
- コピーの子は、1回開いた `/dev/null` を0〜2番に使う。`--version` の子は、1番を出力を読むパイプにし、0番と2番に同じ `/dev/null` を使う。
  - どちらの子にも、0〜2番と、コピーの子に渡す2本のほかの fd を継がせない。`SIGPIPE`・`SIGXFSZ` を既定に戻し、mask は親のもの、環境は親の環境のまま継ぐ。
  - 子の準備と exec の失敗は、起動の失敗(`runtime-unavailable`)にする。子の状態の取得の `ECHILD` は、終了値0で終わったと扱う。

#### 旧Pythonの実行時の性質

Rustでも同じにする。CPython 3.10.12のソースと、旧helperの出力先を差し替える実測で確かめた。

- 起動時に `SIGXFSZ` を無視する。`SIGPIPE` はRustの実行時が無視する。書き込みの上限を超えた書き込みは、信号で終わらず `EFBIG` になる。
- PEP 538 の `LC_CTYPE` の書き換えを、部品の開始時にプロセスの環境へ行う。既にあれば同じ位置で置き換え、無ければ末尾に足す。子はその並びのまま継ぐ。
  - Linux(muslで組む)は環境変数だけで決める。`LC_ALL` が空で、`LC_CTYPE`(空なら `LANG`)が空・`C`・`POSIX` なら `C.UTF-8` にする。
  - Mac は旧Pythonと同じlibcで決める。`setlocale(LC_CTYPE, "")` の後の名前が `C` と等しいときだけ書き換える。`POSIX` は含めない。値は `C.UTF-8`・`C.utf8`・`UTF-8` のうち、`nl_langinfo(CODESET)` が空でない最初の名前である。
- `EINTR` は、旧helperが呼ぶPythonの関数ごとに、再試行するかを合わせる。CPython 3.10.12の `posixmodule.c` で確かめた表は、`native/crates/cli/src/commands/restore_taskmd/mod.rs` の先頭にある。
- TERM・INT・HUP の処理は `SA_ONSTACK` だけで設定し、`SA_RESTART` を付けない。`sa_mask` は空である。
- `os.urandom` が `getrandom`(Macは `getentropy`)の ENOSYS・EPERM で `/dev/urandom` に切り替え、その fd を開いたまま保持する動きも合わせる。
- 応答は、Pythonの溜めて書く出力と同じ規則で書く。溜め場所の大きさBは、stdout の `st_blksize`(1以下なら8192)である。
  - 明示の flush の後、Pythonの終了時と同じ順に4つを行う。(1) `flush_io` の flush(失敗を表示しない)。(2) `flush_std_files` の flush(失敗したら2行を出し、終了値を120に決める)。(3) TERM・INT・HUP を既定へ戻す。(4) 閉じる時の2回の flush(失敗を表示しない)。
  - 書く試みは、明示の flush から数えて全部で5回である。実測(2026-11-11、CPython 3.10.12)では、EIO が1・2回なら33・stderrなし・応答は書かれる。3・4回なら120・2行・書かれる。5回なら120・2行・書かれない。
  - 応答がBより長いときに直接の書き込みが失敗すると33を返し、終了時には何も出さない。

#### R4Rでは比べず、S3I-A #474で決めること

Pythonの実行時だけに由来し、検査専用入口では旧版と同じにできない4件である。R4Rは製品の入口を持たないので、ここでは差を認めない。
比較器が旧helperだけを流して記録するのは2つである。下の2の `LANG=xx_YY.UTF-8` は、記録した値を固定期待と照らす。下の3の待たずに書く設定のパイプの `EAGAIN` は、Linuxで結果を表示するだけで照らさない。
ほかはR4Rで記録していないので、S3I-A #474で測る。

1. 起動時に閉じた標準の fd(0〜2)と、フォルダなどの標準の fd。利用者の決定(2026-11-11 17:45)の範囲で扱う。
2. 読み込めない地域設定の名前(`LANG=xx_YY.UTF-8` など)と、`C.UTF-8` の無い環境での `LC_CTYPE`(Linux)。Macは同じlibcで決めるので比べる。
3. UTF-8でない地域設定での書き出しの失敗の1行目、`native/crates/cli/src/commands/restore_taskmd/response.rs` の `describe_errno` が文を持つ6つ(EPIPE・ENOSPC・EIO・EBADF・EFBIG・EDQUOT)のほかの errno の2行目、待たずに書く設定のパイプの `EAGAIN`。
4. 引数の誤りの応答を書く間の SIGINT と、Pythonの起動の途中に届いた信号。

S3I-A #474で決めた結果は、[S3I-Aの節](#r4rで比べなかった4件の結果)にある。

#### 比較から外す1項目(`__CF_USER_TEXT_ENCODING`)

認めた差は、2026-11-12 02:41の決定の`__CF_USER_TEXT_ENCODING`の1件だけである。Macの旧Pythonが子の環境に足す変数を、比較から外す。ほかのコマンドで認めた差は持ち込まない。

- 実測(PR #483のCI・run 43067201954・Macの2機種): 環境を明示して渡した件で、旧helperの子(`cp --version`)にだけ`__CF_USER_TEXT_ENCODING=0x1F5:0x0:0x0`が付いた。Rustの子には付かなかった。
- 原因は、旧Pythonが読み込むmacOSの部品(CoreFoundation)が、環境にこの変数が無いと足すためと推定される。macOS 15のCoreFoundationの中身は未確認である。
- 決定(管理担当が利用者の委任で決めた。すべてのコマンドに当てる)の文:「旧版の処理系や OS の部品が、旧版の子の環境へ自分で足す値(例: Mac の旧 Python〈CoreFoundation〉が子に足す `__CF_USER_TEXT_ENCODING=0x<uid>:0x0:0x0`)は、Rust では再現しない。比較では、その変数だけを子の環境の比較から外す(値と有無を記録する)。」
- Rustはこの変数を足さない。子の環境のほかの値と並びは、旧版に合わせたままである。

`check_r4r.py` は、次のすべてを満たすときだけ、旧の側のcpの子の環境からこの1項目を除いてから比べる(`exclude_cf_encoding`)。

- Mac(darwin)で流している。
- 旧helperを起動したときに渡した環境に、この変数が無い。
  - `env` を指定した起動では、渡した `env` の中身で決める。指定しない起動(環境を受け継ぐ起動)では、起動の直前の比較器の`os.environ`で決める。
  - 渡した環境を記録していないときは、除かない。
- 旧の側のcpの子の環境に、この名前の項目がちょうど1個ある。
- その値が、`0x`と比較器のuidの16進(`format(os.getuid(), 'X')`。大文字・先頭に0を付けない。uid 0は`0`)と`:`を続けた文字列で始まる。小文字の16進など、ほかの形は除かない。

次のときは除かない。旧とRustが違えば不一致にする。

- Linuxで流しているとき。
- 渡した環境にあるとき。旧とRustが同じ値を継ぐので、そのまま比べる。
- Rustの側。渡していないのにRustの子に現れたら、不一致にする。
- ほかの名前・形の違う値・2個以上のとき。

除いたときは、比べる前に、cpの記録ごとに1行を出す。Macの実行の始め(比較器の自己検査より前)には、比較器の`os.environ`にこの変数があるかを1行出す。行の形は次のとおりである。

```text
R4R: 記録(__CF_USER_TEXT_ENCODING を旧の cp の子の環境から除いた): cp <回> 回目: 値 '<値>' / 渡した環境に なし / 旧の子に あり(1 個) / Rust の子に <なし|あり(<数> 個)|記録なし>
R4R: 記録(Mac の比較器の os.environ の __CF_USER_TEXT_ENCODING): <なし|あり(値 '<値>')>
```

- 既存テストの16件の組(旧helperとRustを順に流す組)も、同じ関数(`compare_observed`)で比べる。この組はcpの代わりの観測器を使わないので、cpの記録は両方0件で、除く項目は無い。
- MacのCIでの確かめ(PR #483のCI・run 43085911008・commit `0a44e83`): Mac 2機種の `build` が成功し、`check_r4r.py` は2回のビルドとも `R4R: 合格` だった。除外の記録の行は各回7行で、値は`'0x1F5:0x0:0x0'`・渡した環境に なし・Rust の子に なし だった。Macの実機は未確認である。

```text
旧helper(python3 -I -B restore-taskmd.py restore …) ─┐
                                                    ├─ 同じパスの配置・同じ argv → 終了値・stdout・stderr・ファイル・実体の関係・cp の観測・子の回収を比べる
r4r_contract restore … ──────────────────────────────┘
```

APIは [native/README.md](../native/README.md#タスク本文の復元の内部部品r4r)、比較の手順と件数は [testing.md](testing.md#r4rの比較)に記す。

### loop-stateの状態観測7コマンド(S2L)

[Issue #468](https://github.com/Yuki-Maeda-valour/workflow/issues/468)で、`loop-state.py`の7コマンドを開発用Rustソースへ移した。
#468の時点では、製品CLIの登録表・help・配布物・`loop.sh`などの既存呼出元へは未接続であり、未配布だった(配布は段階1b・プラグインv4.53.0のまま)。D2(#542)で製品の`loop-state`として登録して配り、`DEV_WORKFLOW_ENGINE=rust`の`loop.sh`だけが呼ぶ([D2の節](#loop-stateとenvironment-guardの配布d2))。
試せる入口は、開発用exampleの`loop_state_fixture`だけである。

- 対象は`snapshot`・`stop-control`・`preflight`・`derive-removed-worktree`・`state-digest`・`state-digests`・`compare`。引数・既定値・help・誤引数の診断は、旧`argparse`と同じ順に解析する。
- 終了値は旧版どおり。`Stop`(旧版が想定した停止)は終了20、`compare`の差は終了1、誤引数は終了2である。捕まえない例外は、旧版と同じ形の呼出履歴(traceback)と終了1を出す。
- 状態は`schema7`の12欄で保存する。ASCIIのエスケープ・キー順・区切りの空白なし・末尾LFなしで書き、孤立したsurrogateも失わない。
- 状態の読取りは旧`json.loads(bytes)`の規則を保つ。UTF-8/16/32とBOM、重複キーの最後の値、非有限数、任意精度の整数、`7.0 == 7`などの比較である。
- 保存は`.<名前>.tmp.<pid>`をmode 0600で排他的に作り、flush・fsyncの後に同じ親フォルダからreplaceする。失敗したときに残すファイルと消す順も旧版に合わせた。
- `state-digest`・`state-digests`はJSONを解析せず、生バイトのSHA-256を返す。直接の`OSError`を固定の理由へ変えるのは`state-digests`だけである。

#### 拒否の順序と機密の本文

```text
保存状態 → 管理先(.git・commondir)と候補の確認 → 全出典をGitなしで一致確認
  → 保持したfdを隔離したGitへ渡して解析 → include・条件の判定 → 通常のGit
  → 機密指定の累積 → 属性を先に調べる走査 → 状態の保存
```

- 既存の基準を固定する実行の途中では、保存時に無かった候補と未知のinclude先を、本文を開く前に拒否する。拒否した後にGitや設定を読み直さない。設定値を診断へ転記しない。
- 機密に当たるファイルは属性だけを記録する。機密のリンクの字面も読まない。lstatの後に種類と機密を判定し、必要な通常ファイルだけ本文を読む。
- profileは保持した親から読み、親を閉じてからYAMLを解析する。過去と現在の機密指定を初出順で累積する。
- 保存済みの出典・候補を固定する検査の例外は、旧版と同じく、初回・`--fresh-config-baseline`・親が指定した新しい自分のworktreeの`config.worktree`に限る。停止ファイルの例外も、旧版と同じ正確な指定に限る。
- 捕まえる例外の型・Stopの文・フレームは、旧版の`try`/`except`をすべて対照表で照らして合わせた。パスは旧版と同じく、os.pathの結果の文字列を字面どおりに比べる。

#### 保持fdと単一子の接続

- Gitの子は`platform::loop_state::LoopChild`で起動する。stdinとstderrはDEVNULL、stdoutだけパイプにし、直接の子だけを回収する。`index_snapshot`は3本ともDEVNULLの別の起動を使う。
- 子へ渡すファイルは、保持した通常ファイルか、`MemoryFile`(memfdで作るメモリ上の匿名ファイル)だけである。`/proc/self/fd/<番号>`の組み立てはplatformの中に閉じ、fdの番号を外へ出さない。
- 許可したfdだけを子へ引き継ぎ、無関係のfdは閉じる。親の読取り位置・CLOEXEC・所有権は変えない。
- 子の時間は、10秒と共有の残り時間の早い側である。超過したら、旧版の順で直接の子をkill・waitし、stdoutを閉じる。
- C0cの`DirectChild`・`run_child`には接続しない。パイプの数と回収期限の契約が違うためである。C0cのソースとテストは変えていない。
- 起動する外部の道具はGitだけである(23:19の決定)。

#### 再帰の文脈

- `core::loop_state::legacy_recursion`の`LegacyRecursionContext`は、旧CLIの`<module> → main → snapshot → profile_patterns`の呼出しの深さを表す(`recursion_limit=1000`・`entry_depth=4`)。
- `profile_patterns_for_loop`は、PyYAMLのcompose・重複検査・2回目のcompose・構築・mergeの各段階と、CPython 3.10の一時的な加算を数える。旧版が`RecursionError`で拒否する所で、同じ拒否をする。既存の`profile_patterns`(R4S)は変えていない。
- R4Sの再帰上限の承認済み差(有限な入力を受け付ける)は、S2Lへ転用しない。
- refsとファイルの走査・realpath・状態のJSONの再帰も、旧版が`RecursionError`になる境界を比較で確かめた。Rust自身のスタックの深さや新しい固定の上限は使わない。

#### OSの限界

- Macには`/proc/self/fd`が無い。旧版は、`/proc/self/fd/<番号>`を渡す`git config --file`の解析が失敗するので、`snapshot`・`preflight`を「git の状態読取に失敗した」で拒否する。
  - 前の状態の無い`snapshot`は、その解析の前に、worktreeの一覧と、停止ファイルの確かめ(停止ファイルの引数があるときの`stop_control_from_args`の`os.stat`)を行う。
  - 続けて、名前の順で最初のworktreeだけについて、`rev-parse`・`secret_paths`の読取り・`diff-index`・`config.worktree`とprivate refsの読取り・configの出典の一覧(`git config --show-origin`)を行う。2つ目より後のworktreeには届かない。
  - 前の状態を使う`snapshot`は、worktreeの一覧の前に、保存したconfigの確かめの中のその解析で拒否する。
  - `preflight`も、保存したconfigの確かめの中のその解析で拒否する。
  - Macの旧Pythonには`os.memfd_create`も無い。ただし、memfdを使うincludeIfの条件の判定は、その解析の後なので届かない。
- Rustも同じ所で拒否し、一時ファイルや`/dev/fd`へ切り替えない。
- Linuxの成功を、Macの成功として扱わない。Macでの実際の動作は未確認であり、PRのCIで確かめる。

#### 承認された差と全コマンド共通の決定

- 承認された差は、2026-11-11 12:39の利用者回答による文字コードの固定だけである。R4Bと同じ範囲で、7コマンドすべてに当てる。
  - `PYTHONIOENCODING`・`PYTHONUTF8`・`PYTHONCOERCECLOCALE`・locale・ファイル名の文字コード設定に由来する解釈を、UTF-8と`surrogateescape`へ固定する。Rustは、文字コードの解釈のためには、これらの設定を読まない。
    - D2(#542)の管理担当の回答 Q6 の A: 子へ渡す`LC_CTYPE`の書き換えと`PYTHONCOERCECLOCALE`の2種類の警告は、この固定(11-11 22:24の決定。文字コードの解釈)の対象ではなく、2026-11-12 08:55の決定の側として扱う。Rustは、地域設定と`PYTHONCOERCECLOCALE`を、子の`LC_CTYPE`と警告のためにだけ読み、旧版と同じに再現する(D2の節)。
  - ファイル操作・Gitの引数・環境変数・保存する状態の生バイトは変えない。整数変換の上限・端末幅・バッファの扱い・再帰は旧版どおりである。
- 全コマンド共通の利用者の決定(2026-11-11の17:45・17:58〈21:35に広げた〉・22:24・22:26・22:31・22:38・23:19と、2026-11-12の00:28・00:35・00:42)は、#468の本文の「全コマンド共通の決定の適用」の節に書いた範囲だけを当てた。
  - 出典は決定のファイルである: `rust-decision-startup-fatal-diagnostic.txt`・`rust-decision-script-path-in-diagnostic.txt`・`rust-decision-encoding-utf8.txt`・`rust-decision-runtime-env.txt`・`rust-decision-external-commands.txt`・`rust-decision-failure-modes.txt`・`rust-decision-bash-tools.txt`。
  - 当てたもの: 起動の失敗の`Current thread`の値の形式検査、導入先の固定名`<CPython3.10>/…`と旧スクリプトの固定名`loop-state.py`、本家CPython 3.10.11の行番号、SIGINT・SIGTERM、時間切れの秒の欄、保存の途中の書き込みの失敗、`onbranch`の一時の置き場、Git以外を起動しないこと。
  - 比較の前提の外にしたもの: 記憶域の不足、処理系の資源の上限(RLIMIT_NOFILEなど)で決まる失敗、決定が挙げたPythonの起動を変える環境変数の効果。
- 実装とレビューの間に、旧版との差を新たに認めた所は無い。見つけた差は、すべて旧版へ合わせて直した。
- R4S・R4A・R4B・#448の承認済み差は転用しない。

```text
旧Python(本家3.10.11) ─┐
                        ├─ 同じ物理入力 → 生出力・終了値・状態ファイル・入力無変更を確認
loop_state_fixture ─────┘
```

APIは [native/README.md](../native/README.md#loop-stateの状態観測7コマンドs2l)、比較の手順・件数・時間は [testing.md](testing.md#s2lの比較)に記す。

### R4U(check_links)の文書のリンク検査

[Issue #480](https://github.com/Yuki-Maeda-valour/workflow/issues/480)で、旧版 `plugins/dev-workflow/skills/update-doc/scripts/check_links.py`(93行)と同じ結果を返す専用の部品を、開発用Rustソースへ実装した。
製品CLIの登録表(`native/crates/cli/src/commands/mod.rs`)・help・既存の呼び出し元(update-doc の `SKILL.md`)へは未接続であり、配る実行物にも入っていない。
旧版・`plugins/` の下のテスト・版・`CHANGELOG.md` は変えていない。
旧版の誤検出も変えない。例は、複数行にまたがる `[` から数える行番号と、バッククォートの組の取り違えである。直すなら別のタスクにする。

- `cli/src/commands/check_links/` が専用の処理を持つ。製品の実行物には入らない。検査用の実行物(`native/crates/cli/tests/check_links.rs`・`native/crates/cli/tests/check_links_units.rs`)だけが `#[path]` で読み込む。
- OS の呼び出しは `platform::check_links` に置く。cli 側の処理は `#![forbid(unsafe_code)]` を保つ。
- C0a から使うのは `ExitCode` の型だけである。`CommandIo`・`execute_to`・`emit_to` は、書き込みの時点と失敗の扱いが旧版と違うので使わない。C0b の保持実体・リンクの拒否と、C0c の子の実行は使わない。
- 外部の crate・`rustix` の機能・依存の版は増やしていない。`libc` の crate も使わない(OS の呼び出しの宣言の仕方は [C0b で採用した OS 呼出しの部品](#c0b-で採用した-os-呼出しの部品))。
- 旧版との比較は、CI の必須ジョブ `r4u` で流す。ジョブ `quality`(#603 の前は `build`) の `cargo test --locked` では流さない(2026-11-12 12:59 の決定。Task 3.1c)。

#### 旧版と同じにする動作(要点)

細かい契約の正本は、Issue #480 の「維持する動作」の節である。ここには要点だけを置く。
「本家 3.10.11」は、CPython の公式の v3.10.11 のソースと同じ中身の Python を指す。

- 引数
  - 0個なら、旧版の説明の文(docstring)を stdout へ出して終了2。`PYTHONOPTIMIZE` が2以上なら、旧版と同じく `None` と改行を出す。
  - 1個以上なら、すべてを対象として順に扱う。`-h`・`--`・空文字も対象である。
  - 引数のバイト列は変えない。対象は pathlib の `PurePosixPath` と同じ規則で整えてから、OS の呼び出しにも使う(`a.md/` は `a.md` になる)。
  - 判定は `is_dir` → `is_file` の順で、どちらもリンクを辿る stat を使う。どちらでもない対象は、その時点で stdout へ `WARN: 対象が見つかりません: <引数>` を出す。この行は件数に数えない。
- 走査(`Path.rglob("*.md")`)
  - 本家 3.10.11 の `pathlib.py` と同じ順・同じ OS の呼び出しで行う。パスは文字列を連結した完全なパスで渡す。ディレクトリの fd から辿る呼び出し(openat など)にしない。
  - 集めたパスは、部品の列として Unicode の符号位置の順に並べる。UTF-8 でない名前は、surrogateescape(読めないバイトを U+DC80〜U+DCFF の文字に置く Python の扱い)の値で比べる。
  - 並べた後に、部品のどれかが除外の7個(`.git`・`node_modules`・`dist`・`build`・`.next`・`vendor`・`__pycache__`)と同じパスを外す。対象のパス自身の部品も数える。直接渡したファイルには当てない。
  - 権限の誤り(`PermissionError`)のディレクトリは黙って飛ばす。深さが Python の再帰の上限に当たると、旧版と同じ `RecursionError` の呼出履歴を出して終了1(本家 3.10.11 の Linux では深さ990から)。
- 2種類の照合
  - リンク `\[[^\]]*\]\(([^)\s]+)\)` と、コード中のパス `` `([A-Za-z0-9_.@/-]+/[A-Za-z0-9_.-]+\.[A-Za-z0-9]{1,10})` `` の2つである。
  - 正規表現の外部の部品を使わず、旧版の後戻りと同じ一致を手で組んだ。空白は Python 3.10 の `\s` と同じ集合を使う。
  - 行番号は、一致の始まり(`[` か開きのバッククォートの位置)の行である。
  - 決まった乱数の種で作った12051件の入力で、旧版の関数の結果と比べる。
- 読み取り・解決・存在の確かめ
  - 本文は `open(path, "r", encoding="utf-8", errors="replace")` と同じに読む。読めないバイトは Python 3.10 と同じ範囲で U+FFFD にする。CRLF と CR は LF にそろえ、BOM は残す。FIFO は書き手が来るまで待つ。
  - `/` で始まらないリンクは、本家 3.10.11 の `resolve()`(strict でない)と同じ規則で解決してから、`exists()` で確かめる。`/` で始まるリンクは解決しない。
  - コード中のパスは、ファイルの親の祖先の先頭3個に連結したパスも順に探す。その後、必ず元のパスの `exists()` を確かめる。例外の出る時点を旧版と同じにするためである。
  - OS の誤りの例外は、旧版と同じ種類と本文にする。Linux の OS の文は glibc の文の固定表を使い、Mac は OS の文を使う。配布物が使う musl の文は使わない。パスの repr は Python 3.10(Unicode 13.0)に合わせる。
- 出力と終了値
  - 最後に `検査ファイル数: <数>`・`WARN  <内容>`・`ERROR <内容>`・`結果: ERROR <数> 件 / WARN <数> 件` の順に出す。ERROR が1件以上なら終了1、無ければ終了0。
  - 例外で止まったときは、旧版と同じ呼出履歴を stderr へ出して終了1。終わるときの書き出しが失敗したら終了120。
  - 呼出履歴の `File` の欄は、旧スクリプトを `check_links.py`、標準ライブラリを `pathlib.py`・`posixpath.py`・`genericpath.py` の固定名で出す。行番号とソースの行は、本家 3.10.11 の値である。
- 書き込みの区切りと故障
  - stdout と stderr は、本家 3.10.11 の `TextIOWrapper` と `BufferedWriter` と同じ時点・区切り・中身で書く。
  - stdout は、パイプかファイルなら溜めてから書く。`TextIOWrapper` の区切りは8192バイト、`BufferedWriter` の大きさは stdout の `st_blksize`(1以下なら8192)である。端末なら行ごとに書く。stderr は常に行ごとに書く。
  - `PYTHONUNBUFFERED` は、[R4A](#本文の正規化と確認用の値r4a-task-digest) と同じ規則で有効かを決める。有効なら、書くたびに出す。
  - 終わるときは、旧版と同じ4つの順に行う。(1) stderr・stdout の書き出し(失敗は黙って捨てる)。(2) 呼出履歴。(3) stdout・stderr の書き出し(失敗なら終了120)。(4) 閉じるときの書き出し。
  - 書き込みの失敗は、旧版と同じ例外・呼出履歴・書き込みの試行の回数・終了値にする。対象は、閉じたパイプの EPIPE・`/dev/full` の ENOSPC・`RLIMIT_FSIZE` の途中までの書き込みと EFBIG・待たずに書く設定の EAGAIN である。
  - 呼出履歴を出している間の失敗と SIGINT で、どの部品が欠けるかは、本家 3.10.11 で測った表(`native/fixtures/r4u/step2.json` の `table`。95行)に合わせる。
  - stdout と stderr への書き込みは、すべて libc の `write` を通す。比較器が共有ライブラリを差し込み、記録と故障の注入をするためである。製品の処理の中に、検査専用の分岐は置かない。
- 起動の失敗
  - 旧 Python と同じ順に調べる。`PYTHONHASHSEED` の不正 → `PYTHONINTMAXSTRDIGITS` の不正 → stdin・stdout・stderr がディレクトリか、の順である。
  - どれかに当たれば、旧版と同じ `Fatal Python error: ...` の診断を fd 2 へ直接書き、終了1。診断の `Current thread 0x<16桁>` の値は、実行中のスレッドの `pthread_self()` の値から作る。
  - SIGINT を捕まえる処理を置くのは、2つの環境変数の確かめの後で、標準入出力の確かめの前である(本家 3.10.11 の起動の順)。
  - 起動の前に閉じていた fd 0〜2 への出力は、旧版と同じく黙って捨てる。
- 信号
  - SIGINT は、起動時に既定の動作のときだけ捕まえる。`SA_RESTART` は付けない。
  - 捕まえたら旧版と同じ所で中断し、stdout を書き出して `KeyboardInterrupt` の呼出履歴を出す。最後に既定の動作へ戻し、自分へ SIGINT を送って終わる。
  - 引数0個の応答を書く間と、起動の失敗の診断を書く間に届いた SIGINT も、旧版と同じ結果にする(Task 3.1b。下の 08:55 の項)。
  - SIGTERM は既定の動作で終わる。SIGPIPE と SIGXFSZ は、旧 Python と同じ時点で無視にする。
- 文字コード
  - Python の文字コードの設定(`PYTHONIOENCODING`・`PYTHONUTF8`・`PYTHONCOERCECLOCALE`・地域設定)は読まない。引数・パス・stdout は生のバイトを保ち、stderr は UTF-8 と backslashreplace にする。

#### 実装の途中で決めたこと(2026-11-12。管理担当)

- SIGPIPE の扱いを main の前に控える(03:50)
  - 旧 Python は、`PYTHONHASHSEED`・`PYTHONINTMAXSTRDIGITS` の不正の診断を、親から受け継いだ SIGPIPE の扱いのまま書く。stderr が閉じたパイプなら、旧版は SIGPIPE で終わる。
  - Rust の起動の処理は、main の前に SIGPIPE を無視にする。そのままでは終了1になり、旧版と違う。旧版に合わせて直せる差なので、差を認めずに直した。
  - main の前に元の扱いを控え、この2つの診断を書く間は、元の扱いに戻す。旧 Python が無視にする時点(SIGXFSZ と同じ所)から無視にする。
  - 必須のケースに、親が SIGPIPE を既定にしたときと、無視にしたときの2つを足した。
- main の前の処理は検査用の実行物だけに置く(04:20)
  - 控える関数 `platform::check_links::capture_before_main` は platform に置く。
  - main の前に呼ぶ static(Linux は `.init_array`、Mac は `__mod_init_func`)は、検査用の実行物 `native/crates/cli/tests/check_links.rs` だけに置く。製品の実行物(`dev-workflow`)は変えない。
  - 同じ控えで、起動の前に閉じていた fd 0〜2 も、Python の `is_valid_fd` と同じ方法で記録する。Rust の起動の処理が閉じた fd 0〜2 へ開く `/dev/null` と、呼出元が渡した `/dev/null` を見分けるためである。
  - 控えが無いまま入口の `run` を呼ぶと、何も書かずに panic する(呼出元の誤り)。
  - 04:20 の決定は、後で製品へつなぐときに、配布の担当が製品の入口に同じ static を置くとした。08:55 の決定は製品の入口(`main.rs`)を変えないと定めるので、つなぐときに照らし、止まって聞く(下の 08:55 の項)。
- 呼出履歴を出している間の部品ごとの表(Task 2.3 の最初の作業)
  - 実装担当が本家 3.10.11 で測った。入力は3つ(1段の呼出履歴・前の例外とつながった2段の呼出履歴・`RecursionError`)。故障は4つ(SIGINT・1回だけの失敗・続く失敗・`RLIMIT_FSIZE` の途中で切る)。
  - 全95行を `step2.json` の `table` に置いた。管理担当が設計レビューの実測の例と照らし、すべて一致した。違いは1点で、`PYTHONUNBUFFERED` でも2段の区切りは1回の write だった。
- Mac の確かめ(07:55)
  - push 用の CI の Native(run 43114986888・commit 91bd35d)で、Mac 2種類とも、旧版と Rust の試しの書き込みが記録に現れた。
  - `RLIMIT_FSIZE` の動きは Linux と同じだった(上限まで書き、その後は EFBIG)。
  - 2種類の Mac が測った固定期待(482件)は、機械の欄のほかは同じだった。これを `native/fixtures/r4u/cases-macos.json` に置いた。
- SIGINT のケースを足す(Task 3.1b。commit 80b8cc2・841eb03)
  - 08:55 の決定の当て方を照らし、足りないケースを Task 3.1b で必須のケースに足した。どれも信号の組に入る。
  - 足したのは、引数0個の応答を書く間の SIGINT の6件(`signal-args-none-sigint-{pipe,unbuffered,pty}-{1,last}`)と、起動の失敗の診断を書く間の SIGINT の2件(`signal-env-hashseed-bad-word-sigint`・`signal-stdio-stdin-dir-sigint`)である。
  - FIFO の待ちの途中の SIGINT の7件には、送った時点の確かめ(呼出履歴の最後のフレーム)を足した。
  - 起動の失敗の2件の旧版の実測は、設計の推定どおりだった。`PYTHONHASHSEED` が不正なときは SIGINT で終わり、stderr は `Fatal Python error: ` の20バイトだった。stdin がディレクトリのときは、終了値1で診断の全文を出した。
  - Mac の固定期待には、push 用の CI の run 43152122842(commit 80b8cc2)のログから8件を足した(commit 841eb03)。比較器は、固定期待に無いケースだけを旧版(本家 3.10.11)で測ってログへ出す。`--extract-fixture` は、その値を既存の固定期待へ足す。Rust の出力は使っていない。既存の482件の項目は変えていない。
  - 当て方の中身は、下の 06:58・08:55 の項にある。
- 比較を build から必須ジョブ `r4u` へ移す(Task 3.1c。commit 841eb03)
  - 2026-11-12 12:59 の決定に合わせた。中身は下の 12:59 の項にある。

#### 全コマンド共通の決定の当て方

出典は #400 のコメントである。決定の時刻と #400 のコメントの見出しの対応は、Issue #480 の表にある。
R4U の実装と検査だけに当てる。ほかのコマンドの差へは広げない。広げる必要が出たら止まって聞く。

| 決定の時刻 | 中身 | R4Uでの当て方 |
|---|---|---|
| 2026-11-11 17:45・17:58 | 起動の失敗の `Current thread` の値・診断の旧スクリプトのパス | 値は位置と形式(16桁の16進)だけを比べる。旧スクリプトのパスは `check_links.py` の固定名にする |
| 2026-11-11 21:35 | 固定名を、標準ライブラリなど導入先のパスへ広げる | `pathlib.py`・`posixpath.py`・`genericpath.py` を固定名にする。比較器は3本の SHA-256 を本家 3.10.11 と比べ、違うファイルの欄を含むケースを失敗にする |
| 2026-11-11 22:24・22:26 | 文字コードの固定・標準ライブラリの行番号・途中で切れる出力 | UTF-8 と surrogateescape に固定する(stderr は backslashreplace)。設定で旧版が変わる条件(`PYTHONIOENCODING=utf-8` と UTF-8 でない名前など)は、設定ごとの別の期待で比べる。標準ライブラリの行番号は本家 3.10.11 の値にする。途中で切れる出力は、22:38 の行と同じ作り方で期待を作る |
| 2026-11-11 22:31 | 旧 Python の実行環境・起動を変える環境変数・実行ごとに変わる出力(後の決定では「22:35 の決定」と呼ぶ。同じ決定) | `PYTHONPATH` など一覧の変数と、sitecustomize の効果は再現しない。比較器は子の環境を、許すものを並べて一から作る。SIGINT は安定した部分を、SIGTERM は全バイトを比べる |
| 2026-11-11 22:38 | 固定名で短くなった出力と、途中までの書き込み | 固定名の欄を含む書き込みが途中で切れるケースは、[#471](https://github.com/Yuki-Maeda-valour/workflow/issues/471) の設計の (ア)(イ) と同じ作り方で Rust の期待を作る |
| 2026-11-11 23:19 | 外部の道具を起動しない | 当たる所が無い。旧版も Rust も子を起動しない |
| 2026-11-12 00:28 | 書き込みの途中の失敗・記憶域の不足・一覧に無い Python の環境変数 | 書き込みの区切りは旧版と同じなので、失敗の位置は実装に依らない。このため、`Current thread` の値の欄のほかは、全部の行と write の記録を比べる。記憶域の不足は比較の前提の外。一覧に無い変数(`PYTHONMALLOCSTATS` など)は再現しない。`PYTHONOPTIMIZE` と不正な `PYTHONHASHSEED` は再現する |
| 2026-11-12 00:35 | 中間の書き込みの故障・道具の版・bash の setlocale の警告 | 当たる所が無い。中間のファイルを書かず、bash も外部の道具も使わない |
| 2026-11-12 00:42 | 旧版の処理系自体の資源の上限 | `RLIMIT_AS`・`RLIMIT_NOFILE`・`RLIMIT_CPU`・`RLIMIT_STACK` などは比較の前提の外。比較器は設定せず、受け継いだ値を記録する。`RLIMIT_FSIZE` の書き込みの故障は旧版に合わせる |
| 2026-11-12 02:41 | 旧版の処理系や OS の部品が、子の環境へ自分で足す値 | Mac で、比較器が渡していない `__CF_USER_TEXT_ENCODING`(値が `0x<uid の大文字の16進>:0x…:0x…` の形)だけを、環境の確かめから外して記録する。旧版と Rust の両方の記録に同じ条件を当てる。出力の比べ方は変えない |
| 2026-11-12 06:58 | 競り合い・実行の時刻・プロセスの番号で変わる値の比べ方 | 旧版は一時ファイル・時刻・プロセスの番号を出さない。信号は順序を決めて送るので、06:58 の緩め(残る物の範囲で比べる)は使わない(下の項) |
| 2026-11-12 08:55 | 閉じた fd 0〜2・子へ渡す LC_CTYPE・strerror の表・EAGAIN と起動の途中の信号・bash の ERR の表示・書き出しの失敗 | 下の項のとおり。子へ渡す LC_CTYPE と bash の2項目は当たらない(子を起動せず、bash を使わない) |
| 2026-11-12 09:58 | bash が環境から読み込むほかの変数は再現しない | 当たる所が無い。bash を使わない |
| 2026-11-12 11:57 | 共有ファイルは作業ブランチの上で並行して編集してよい・マージは準備ができた順に1本ずつ | 共有ファイル(この節を含む5つの文書・`native/crates/cli/Cargo.toml`・`native/crates/platform/src/lib.rs`)と、12:59 の決定で変えた CI の4ファイル(`.github/workflows/native.yml`・`native/ci/build.py`・`native/ci/check_workflow.py`・`native/ci/scripts/test_native_ci.py`)は、作業ブランチの上で足すだけにした |
| 2026-11-12 12:59 | 新しいコマンドの比較は build と verify-universal に入れず、コマンドごとの新しい必須ジョブで流す | 比較を必須ジョブ `r4u`(build の後・4機種)へ移した。build には単体テスト(`check_links_units`)と clippy だけが残る(下の項) |

「比較の前提の外」は、旧版と Rust の結果の違いを失敗にしないことを指す。

06:58 の当て方(信号を送る時点):

- 信号は、共有ライブラリが決まった write の直後に送るか、比較器が子の FIFO の待ちに入ったことを確かめてから送る。待ちの確かめは、Linux が `/proc/<pid>/wchan`、Mac がスレッドの状態である。
- Mac の待ちの確かめは推定である(動くスレッドが0で、Unix の呼び出しの回数が0.3秒変わらない)。
- 早すぎた送信のうち、SIGINT の処理を置く前の送信は、最後の行が `KeyboardInterrupt` にならず失敗する。置いた後で FIFO を開く前の送信は、比べる欄では見分けられない。
- これを補うため、FIFO の待ちの途中の SIGINT の7件(`signal-fifo-sigint-*` の6件と `traceback:read-fifo-sigint`)で、呼出履歴の最後のフレームが本家の標準ライブラリの `pathlib.py` の open の行であることを確かめる(Task 3.1b)。比べる欄は 22:35 の決定のまま変えない。
  - このフレームは、送った時点が open の行の中(open の呼び出しの直前の一瞬か、FIFO の待ち)だったことだけを示す。FIFO の待ちに入った後に送った主な根拠は、Linux の wchan と Mac の推定である。
  - open の呼び出しに入った後で、FIFO の待ちに入る前に届いたときは、待ちが EINTR で戻らず、時間切れで失敗する(CPython のコードからの推定)。
- SIGTERM は、待ちの前に WARN を書き出さない形では、送る時点で出力が変わらない。WARN を先に書き出す形(`PYTHONUNBUFFERED`・疑似端末)では、早すぎる送信は固定期待の WARN の行と合わずに失敗する(ケースの作りからの理由。早すぎる送信を起こしての実測はしていない)。

08:55 の当て方:

- 閉じた fd 0〜2
  - 決定は、Rust の標準の初期化(閉じた0〜2を `/dev/null` で開き直す)をそのまま使い、旧版との差を認め、製品の入口(`main.rs`)を変えないと定める。
  - R4U は製品の入口を変えず、標準の初期化もそのまま動く。検査用の実行物だけが、標準の初期化より前に動く控えの処理(`.init_array`・`__mod_init_func` の static)で元の状態を控え、旧版と同じ結果を出す。決定が認めた差を使わないだけで、決定を変えない。
  - Rust の本処理は、控えが済んだことを要求する。製品へつなぐときの入口の扱いは、そのときに 08:55 の決定と照らし、止まって聞く(#480 の範囲の外)。
- strerror(OS の誤りの文)
  - Linux は Rust が固定表を持つ。表は作業機の glibc 2.35 から作った。容器の Ubuntu 24.04(glibc 2.39)の文と、errno 1〜133 ですべて同じことを確かめた(2026-11-12)。表に無い番号は、glibc と同じ `Unknown error <n>` を出す。
  - Mac は実行時に OS の strerror を呼ぶ。決定の表は CI の macOS の文なので、CI の macOS では表と同じ文になる(Mac 2種類の CI の比較で、共有ライブラリで当てた書き込みの失敗のケースの文が旧版と一致した)。ほかの Mac では、その機械の旧版と同じ文になる(決定より厳しい側)。
- EAGAIN
  - 決定は、読み手の速さで変わる実行ごとの出力として、安定した部分だけを比べると定める。
  - R4U のケースは、読み手のいない満杯の非ブロッキングのパイプを渡すか、共有ライブラリで決まった時点に当てる。時点が読み手の速さに依らないので、緩めを使わず全部を比べる(決定より厳しい側)。
- 起動の途中に届いた信号
  - 起動の正常な経路には write も待ちも無く、時点を決めて送れない。このため、正常な経路を狙うケースは作らない。
  - 起動の失敗の経路は、診断を fd 2 へ書く。その1回目の write の直後に SIGINT を送るケースを足した(Task 3.1b)。対象は、値の確かめの側(`PYTHONHASHSEED` が不正。`signal-env-hashseed-bad-word-sigint`)と、標準入出力の確かめの側(stdin がディレクトリ。`signal-stdio-stdin-dir-sigint`)の2つである。
  - この2つは、時点が write で決まり、Python の呼出履歴を出さない。このため、22:35 の緩め(安定した部分だけ)を使わず、stdout・stderr・終了値・信号・write の記録の全部を比べる(決定より厳しい側)。旧版が SIGINT で終わっても、最後の行が `KeyboardInterrupt` であることは求めない。
  - 診断の `Current thread` の値の欄だけは、17:45 の決定のとおり形式を確かめて伏せる(既存の `stdio-stdin-dir` のケースと同じ。write の記録も同じ)。
  - 旧版の結果は、固定期待を作るときの実測で確かめ、設計の推定どおりだった。値の確かめの側は、SIGINT の処理を置く前なので SIGINT で終わった。標準入出力の確かめの側は、置いた後なので印が立つだけで、終了1になった。
- 引数の誤りの応答を書く間の SIGINT
  - 旧版の引数0個の応答(docstring と終了2)を書く間に、共有ライブラリが stdout の1回目と最後の write の直後に SIGINT を送るケースを足した(Task 3.1b。バッファあり・`PYTHONUNBUFFERED`・疑似端末の6件。`signal-args-none-sigint-{pipe,unbuffered,pty}-{1,last}`)。
  - 比べ方は 22:35 の決定の SIGINT の扱いである。旧版が SIGINT で終わったときは、中断の比べ方にする。
- 書き出しの失敗の文
  - `Exception ignored in: <_io.TextIOWrapper name='<stdout>' mode='w' encoding='utf-8'>` の `encoding` は `utf-8` にする(上の文字コードの固定)。

12:59 の当て方:

- R4U の比較(`native/crates/cli/tests/check_links.rs` が起動する比較器 `check_r4u.py` と自己検査 `test_r4u.py`)を、build の `cargo test --locked` から外し、新しい必須ジョブ `r4u` で流す(Task 3.1c)。
  - ジョブ `r4u` は build の後に、Linux 2種類・Mac 2種類の4機種で流れる。中では `python3 -B native/ci/build.py r4u --platform <機械>` が `cargo test --locked -p dev-workflow-cli --test check_links -- --r4u-compare` を流す。
  - テストの実行物は、`--r4u-compare` を受けたときだけ比較器と自己検査を起動する。受けないとき(`--r4u-compare` を付けない `cargo test --locked`)は、`R4U の比較は流していない: ` で始まる1行を出して終了0にする。この1行は比較の合格に数えない。
  - この1行は、比較器の結果の行の頭(`R4U の比較: `)とは別の文字列にした。build のログにこの頭が無いことで、build で比較を流していないことを確かめられる。
  - build に残るのは、単体テスト(`check_links_units`)と `cargo clippy --all-targets` の検査だけである。
- 検査対象は、機械ごとに作る動的リンクのテストの実行物である。配布物でも example でもない。Mac 共通の実行物を作らないので、combine の後の Mac 2機種のジョブは作らない。
- verify-universal は R4U を流していないので変えない。既存のジョブの上限も変えない。ジョブ `r4u` の上限は30分である。最初の実測(run 43157591744)では、最も長い Mac x86_64 でも3分21秒だった。
- 「必須」の意味: main には保護の設定が無い。マージの条件は「PR 用の CI の全ジョブが同じ attempt で成功」なので、ジョブ `r4u` の失敗はマージを止める。`distribution` は、このジョブの成功も待つ(#603)。
- ジョブを足すのに合わせ、`native/ci/check_workflow.py` の許す形と必須の数え方も同じ変更で直した(12:59 の決定の2項目め)。

#### 比べ方

```text
旧Python(本家 3.10.11) ─┐                      ┌ 固定期待(native/fixtures/r4u/)
                         ├─ 同じ入力・同じ環境 ─┼ stdout・stderr・終了値・信号
検査用の Rust 実行物 ────┘  (同じ共有ライブラリ  ├ write(2) の区切りと中身(記録)
                              で記録する)       └ 入力の無変更・新しいファイルが無いこと
```

- 比較器 `native/ci/check_r4u.py` が、旧版・固定期待・Rust の3者を比べる。`cargo test --locked -p dev-workflow-cli --test check_links -- --r4u-compare` で流れ、CI では必須ジョブ `r4u` で流れる。`--r4u-compare` を付けない `cargo test --locked` では流れない。
- 標準ライブラリの行番号を比べるので、本家 3.10.11 と同じ中身の Python が要る。作業機では `R4U_PYTHON` で渡す。
- 必須のケースは508件である。Mac で行わなくてよいケースは、閉じた一覧(`/dev/full` が無い・UTF-8 でない名前を作れない・旧版の試しの書き込みが記録に現れない)だけとする。件数と理由を出し、成功に数えない。
- 信号を送る時点の確かめと、Task 3.1b で足したケースの比べ方は、上の 06:58・08:55 の当て方にある。

API は [native/README.md](../native/README.md#r4ucheck_linksの文書のリンク検査)、比較の流し方と件数は [testing.md](testing.md#check_links-の比較r4u)に記す。
### Markdown の表の XLSX 出力(R4E)

[Issue #482](https://github.com/Yuki-Maeda-valour/workflow/issues/482)で、旧スクリプト `plugins/dev-workflow/skills/export-doc/scripts/md_tables_to_xlsx.py`(Markdown の表を XLSX にする)と同じ結果を返すコマンドを、開発用Rustソースへ移した。
製品CLIの登録表・help・`launch.sh`・既存呼出元(export-doc の `SKILL.md`)へは未接続であり、配る実行物にも入っていない。製品の `dev-workflow md-tables-to-xlsx` は今までどおり「未知のコマンド」で終了2になる。
製品への接続は、後の配布の段(D4)で改めて設計する。

- XLSX(Excel の表計算のファイル。中身は ZIP に入った XML)は Rust が自分で作る。Python と openpyxl(旧版が XLSX を作るのに使う Python の部品)に依存せず、新しい crate も足さない。
- 比べる旧版は、配布元が標準ライブラリに手を加えていない CPython 3.10.11(Ubuntu の Python のように標準ライブラリを変えたものは使わない)に、openpyxl 3.1.5 と et_xmlfile 2.0.0 だけを入れた環境である。lxml(XML の別の部品)は入れない。
- 旧版も Rust も外部の道具を起動しない。

#### 契約の要点

- 引数は、Python 3.10 の argparse と同じ順・同じ文で扱う。
  - `inputs`(1 個以上)・`-o/--output`(必須)・`--source-root`(繰り返し)。短縮・`=` の形・`--`・同じ選択肢の重複(最後が勝つ)も同じにする。
  - 誤りは、使い方の行と `md_tables_to_xlsx.py: error: …` を標準エラーへ出し、終了2。呼出名は固定名 `md_tables_to_xlsx.py` とする。
  - `--help` の折り返しの幅は、`COLUMNS` → 標準出力の端末の幅 → 80 の順で決めて 2 を引く。
  - 折り返しは textwrap(Python の折り返しの部品)の規則で行う。
  - 引数のバイトは surrogateescape(UTF-8 でないバイトを特別な文字で保つ方式)で文字にする。ファイル操作には元のバイトを使う。
- 入力は引数の順に、`is_file()` で調べてから UTF-8 として厳密に読む。
  - 無い入力は、全部を読んだ後に `WARN 入力が存在しない: <引数>` を出す。表が無く、無い入力があれば終了2。表が無いだけなら `表が見つからなかった(出力なし)` と終了1。
  - UTF-8 として壊れた入力と読み取りの誤りは、呼出履歴(traceback。例外が起きた所までの関数の並び)と終了1。位置と理由の文も Python と同じにする。
  - 行の分け方・空白の判定・正規表現は、Python の `str.splitlines()`・`str.isspace()`・`re` と同じ意味にする。
  - Rust の正規表現の部品(regex の crate)は使わない。Rust の Unicode の版で結果が変わる関数も使わない。
- 表の取り出しは旧版と同じにする。コードフェンスは行頭の空白の後の ```` ``` ```` だけを扱う。表の 1 行目は `|` で始まる行だけ。表の名前は `f"{文書名} {見出し}".strip()` である。
- セルの型と書式は openpyxl 3.1.5 と同じにする。
  - 値は 32767 文字で切ってから制御文字を照らす。あれば `IllegalCharacterError` の呼出履歴と終了1で、何も作らない。
  - 2 文字以上で `=` で始まる値は数式、`#N/A` など 7 つの語は誤りの型、ほかはセルの中に直接書く文字列(`inlineStr`)にする。
  - 1 行目は太字、`A2` で固定、列幅は 8〜60。1 行が 18279 列以上なら、`ValueError: Invalid column index 18279` の呼出履歴と終了1。
- シート名は、旧版の `unique_sheet_name`(禁止の文字を空白へ・31 文字で切る・`_2`…)の後に、openpyxl 3.1.5 の `avoid_duplicate_name`(大文字小文字を区別せずに番号を足す)を同じ意味で行う。
  - 大文字小文字の対応と空白の集合は、CPython 3.10.11 から生成した表(文字の分類の表は Unicode の版 13.0.0) `unicode13.rs` で引く。
  - 番号を足して 32 文字以上になったときだけ、`UserWarning` を実行中の最初の 1 回だけ標準エラーへ出す。
- 出力先は、書き込みの前に全件を検査する。
  - 正本(元の文書のディレクトリ)の中・入力そのもの・最後のリンク(出力先の名前そのものがシンボリックリンク)・複数のハードリンク・特殊ファイルは、`ERROR 出力を拒否: <理由>` と終了2。ディレクトリもファイルも作らず、入力を変えない。
  - `posixpath.realpath`・`Path.resolve()` などを同じ意味で実装する。
  - Python の再帰の上限で止まる深さも同じにする。旧版の実測では、無い親の階層は985個で成功・986個で終了2、リンクの連なりは989個で成功・990個で終了2だった。
  - Linux では、4096 バイトを超える現在のディレクトリも、glibc の `getcwd` と同じ手順で得る。
  - errno(OS の誤りの番号)の文は、Linux は glibc の文、Mac は OS の文にする。検査入口が静的に結合する(ライブラリを実行ファイルへ取り込む)musl(小さな C ライブラリ)の文は使わない。
- 各部分の XML のバイトは、openpyxl 3.1.5・et_xmlfile 2.0.0・CPython 3.10.11 の ElementTree が lxml なしで出すものと同じにする。既定テーマ(10140 バイト)と書式は固定のバイトで、openpyxl(MIT ライセンス)から転記した。許諾の表示は `NOTICE.md` にある。
- ZIP の欄は旧版と同じにする。
  - 部分の順は `docProps/app.xml`・`docProps/core.xml`・`xl/theme/theme1.xml`・`xl/worksheets/sheet<N>.xml`…・`xl/styles.xml`・`_rels/.rels`・`xl/workbook.xml`・`xl/_rels/workbook.xml.rels`・`[Content_Types].xml` である。
  - 各部分は方式8(DEFLATE)・版20・作成元3(Unix)・旗0で、隙間なく並べる。外部属性は、ふつうの部分が `0o600<<16`、シートの部分が `0o100600<<16` である。
  - 時刻は、書いた時刻の現地時刻(`localtime_r`)を 2 秒単位で切り捨てる。
  - ZIP64(大きなファイル用の ZIP の拡張)のうち、部分ごとの「展開後の大きさ × 1.05 が 2^31-1 を超える」と部分の数で決まる規則は、zipfile と同じにする。
- 出力先の親は、`Path.mkdir(parents=True, exist_ok=True)` と同じ順で作る。
  - 出力先は `O_RDWR|O_CREAT|O_TRUNC`(モード `0o666`)で開き、失敗したら `O_WRONLY|O_CREAT|O_TRUNC` で開き直す。既存のファイルは同じ実体を切り詰めて上書きする。
  - 成功は `OK <-o の字面> にシート <数> 件を出力` と終了0。
- 出力と故障は、CPython 3.10.11 の入出力と終了処理に合わせる。
  - 標準エラーは行ごとにすぐ書く。
  - 標準出力は、端末でなければ終了時にまとめて書く。端末なら行ごと、`PYTHONUNBUFFERED` ならすぐ書く。
  - 終了時の書き出しの失敗は、`Exception ignored in: <_io.TextIOWrapper name='<stdout>' mode='w' encoding='utf-8'>`・例外の行・終了120。
  - 起動時に閉じていた fd 1・fd 2 は、旧版の `sys.stdout`・`sys.stderr` が無い状態として扱う。
  - `SIGPIPE`・`SIGXFSZ` を無視する。`ulimit -f` を超える書き込みは `EFBIG` になる。
  - 再現する起動の環境変数は、`PYTHONUNBUFFERED`・`PYTHONINTMAXSTRDIGITS`・`PYTHONOPTIMIZE`(2 以上で `--help` の説明文が消える)・不正な `PYTHONHASHSEED`(起動の失敗)である。
  - XLSX の書き込みの失敗の後に、旧版の `ZipFile.__del__` が出す 2 つ目の呼出履歴も出す。
- SIGINT は、起動時に既定の扱いのときだけ、旧版と同じに扱う。起動時に無視されていれば、無視を続ける。
  - 1 回届くと、呼出履歴と最後の行 `KeyboardInterrupt` を標準エラーへ出し、SIGINT で終わる。
  - 標準出力のパイプが一杯で、終了時の書き出しで止まっている間(既定の溜め方)は、旧版の実測と同じにする。
  - 1 回目は何も出さずに書き直す。2 回目で `Exception ignored in: <_io.TextIOWrapper name='<stdout>' …>` と `KeyboardInterrupt: ` を出す。3 回目で SIGINT で終わる。
  - `PYTHONUNBUFFERED=1` では `print` の所で止まり、1 回目で呼出履歴を出して SIGINT で終わる。

#### 認めた差

次の表の差だけを認める。ほかのコマンドで認めた差は持ち込まない。

表と下の文で使う Q1〜Q5 は、2026-11-12 00:28 の決定の問いの番号である。

- Q1: 書き込みの途中の失敗(容量の上限などで、XLSX の書き込みの途中で失敗する場面)。
- Q2: 記憶域の不足と、位置で決まる ZIP64 の欄。
- Q3: Rust は XLSX を圧縮しない。
- Q4: Rust は一時ファイルを使わない。
- Q5: 一覧に無い起動の環境変数(Python 自身の起動を変える変数のうち、再現する一覧に無いもの)。

| 差 | 決定 | 比べ方の要点 |
|---|---|---|
| openpyxl が無い旧版の CSV | 2026-11-11 23:02(R4E だけ) | Rust はいつも XLSX を出し、CSV の経路を移さない。比較は openpyxl がある旧版とだけ行う |
| XLSX のバイト | 同上 | ZIP の構造と、展開した各部分のバイトで比べる。圧縮のバイト列・圧縮後の大きさ・ZIP の時刻・`core.xml` の 2 つの時刻は比べず、形式と実行の前後の範囲を確かめる |
| 圧縮しない(Q3) | 2026-11-12 00:28(R4E だけ) | 圧縮のバイト列と大きさは比べない。容量の上限が両者の大きさの間にあるとき、Rust だけが失敗する差を認める |
| 一時ファイルを使わない(Q4) | 同上(R4E だけ) | 旧版の失敗が一時ファイルによる場面だけ、Rust の期待を、同じ入力を通常の条件で流した旧版の結果にする |
| 書き込みの途中の失敗(Q1) | 同上(全コマンド) | 終了値・空の標準出力・呼出履歴の先頭から `wb.save(checked_out)` の行まで・各呼出履歴の最後の行・入力の無変更・ほかのファイルを作らないことを比べる。最初の書き出しの失敗は、番地のほかの全部の行を比べる |
| 記憶域の不足と、位置で決まる ZIP64 の欄(Q2) | 同上(全コマンド) | 比較の前提の外(ケースを作らない) |
| 一覧に無い起動の環境変数(Q5) | 同上(全コマンド) | `PYTHONMALLOCSTATS` などの効果は比較の前提の外。`PYTHONOPTIMIZE` と不正な `PYTHONHASHSEED` は再現する |
| 文字コードの設定 | 2026-11-11 22:24(全コマンド) | Rust は UTF-8 と surrogateescape に固定する(標準エラーは backslashreplace)。期待は `PYTHONUTF8=1` の旧版の結果 |
| 起動の失敗の `Current thread` | 2026-11-11 17:45(全コマンド) | 位置と形式だけを検査する |
| 実行環境のパス | 2026-11-11 17:58・21:35・22:26・22:38(全コマンド) | 旧スクリプトは固定名、標準ライブラリと site-packages は相対のパスに置き換えて比べる。行番号は CPython 3.10.11 と openpyxl 3.1.5 の値 |
| 起動を変える環境変数・実行ごとに変わる出力 | 2026-11-11 22:31(22:35 に全コマンドへ広げた) | SIGINT は、信号で終わること・終了値・最後の行・それまでの標準出力を比べる。SIGTERM は全バイト。`ZipFile.__del__` の番地は形式だけ |
| 外部の道具 | 2026-11-11 23:19(全コマンド) | 旧版も Rust も起動しない |
| 旧版の処理系の資源の上限 | 2026-11-12 00:42(全コマンド) | `RLIMIT_FSIZE` のほかの上限は設定せず、受け継いだ値を記録する |

R4E だけに当てる 3 つの利用者の決定の文と、補足は次のとおりである。

- CSV の経路(2026-11-11 23:02):「Rust 版の md_tables_to_xlsx は、openpyxl の有無に関わらず、いつも XLSX を出す。XLSX は Rust が自分で作る(Python と openpyxl に依存しない)。」「旧版で openpyxl が無いときに CSV を出す動作との差は認める。」
  - Rust には CSV を選ぶ引数も分岐も作らない。旧版の CSV の経路と、その既存テストは残す。
  - 比較器は、Rust を Python の無い `PATH` で流し、openpyxl のある旧版の XLSX と比べる。`FALLBACK` を出さず、出力名と同じ名前の CSV のディレクトリを作らないことも確かめる。
- Q3:「Rust は XLSX の各部分を圧縮しない(DEFLATE の非圧縮ブロック)。ファイルが旧版より大きくなる差と、空き容量・ulimit -f・ディスクの割り当てが両者の大きさの間にあるときに Rust だけが失敗する差を認める。」
  - DEFLATE の非圧縮ブロックは、形式は DEFLATE のまま、中身を圧縮しない区切りである。Rust は 65535 バイトずつに分けて書き、方式の欄は 8 のままにする。
  - ファイルは旧版の約 3.4 倍(3 行の表)から約 10 倍(2000 行×5 列で値が似た表)になる。設計を確かめたレビュアーの実測で、入力で変わる。
- Q4:「Rust は一時ファイルを使わず、メモリ上で組み立てる。一時ファイルの置き場が使えない・一杯・umask などで旧版だけが失敗する差を認める。シートの部分の外部属性は旧版と同じ値(0o100600<<16)を書き、時刻は書いた時刻にする。」
  - openpyxl は、シートの XML を一時ファイル(`TMPDIR` などの置き場の `openpyxl.XXXXXXXX`)へ書いてから ZIP へ入れる。
  - 比較器は、次の 3 つのどれかに当たるときだけ、旧版の失敗が一時ファイルによると見分ける。
    - 例外の文に、そのケースの一時ファイルの名前が入る。
    - 呼出履歴に `openpyxl/writer/excel.py` の 199・200 行(シートの一時ファイルを書く所)がある。
    - `tempfile.py` の `No usable temporary directory found` が出る。

Q1 の当て方は、R4E の作業をまとめる担当(R4E だけの進行と判断を受け持つ担当。以下の「R4E の作業をまとめる担当」は、この担当だけを指す)が、2026-11-12 00:28 の決定の範囲で決めた。

- 上限で、旧版の XLSX が終わりの記録(`_write_end_record`)で失敗する範囲(3 行の表で約 4404〜4959 バイト。出典は [Issue #482](https://github.com/Yuki-Maeda-valour/workflow/issues/482) の追加修正記録の 2026-11-12 の「決定 Q1 の当て方」で、旧版を上限を変えて流した実測)では、旧版は `zipfile.py` の `close` から始まる例外の連鎖の形になる。Rust は部分の中で失敗して、`ZipFile.__del__` の形になる。
- 理由は、失敗の位置が圧縮で決まること(Q1)と、Rust の XLSX が大きいこと(Q3)の組み合わせである。この範囲で一致するのは、終了値・空の標準出力・最後の行だけである。
- 比較器のケースは、形まで一致する上限(旧版の XLSX の大きさの半分と 0)で流す。

比較器は、差ごとに名前を付けた一覧(`native/fixtures/r4e/cases.json` の `approved_differences`)を持つ。各ケースは当てる差の名前を宣言し、宣言の無い差で一致しなければ失敗にする。XLSX のバイトと実行環境のパスの 2 つは、すべてのケースに当てる。

#### 起動前の状態の記録(製品には入らない)

Rust の標準ライブラリは、`main` の前に、閉じた fd 0〜2 を `/dev/null` で開き、`SIGPIPE` を無視へ変える。旧版の動き(fd 1・fd 2 が閉じた起動での出し方)に合わせるには、その前の状態が要る。

- 記録する関数 `record_startup_state` の本体は、platform の `r4e.rs` に置く。中の unsafe(Rust の安全の検査を外すコード)は platform に閉じる。
- `main` より前に呼ばれる関数の一覧の項目(関数を指す 1 つの静的変数)は、検査専用の入口 `examples/r4e_contract.rs` にだけ置く。
  - 置き場は、Linux が `.init_array`、Mac が `__DATA,__mod_init_func` である。どちらも、実行ファイルの読み込み時に呼ぶ関数の一覧の領域である。
  - `#[used]` を付け、最適化と結合で消えないようにする。
- 項目を置く属性(`link_section`)は unsafe の属性である。そのため、example の先頭は `#![deny(unsafe_code)]` にし、その 1 つの静的変数だけに `#[allow(unsafe_code)]` を付ける。
  - 「platform 以外は `#![forbid(unsafe_code)]`」の決まりの例外は、この 1 か所だけである。`md_tables_to_xlsx` のモジュールは `#![forbid(unsafe_code)]` のままにする。
- platform の木は一覧の項目を持たない(テストの実行ファイルにだけ置く)。release は全体をまとめて最適化する設定(`lto = "fat"`・`codegen-units = 1`)だが、製品の `dev-workflow` の起動前の関数は増えない。
- 確かめた結果(2026-11-12):
  - 製品の `.init_array` の大きさは、R4E の前の main(06a1e23)から作ったものと同じだった(gnu 0x10・musl 0x8)。`--help`・`--version`・`probe`・`resolve-task-dir`・`md-tables-to-xlsx` の起動の結果も、ふつう・fd 0〜2 を閉じた起動・`SIGPIPE` を無視した起動で同じだった。
  - example の記録は、Linux x86_64 の gnu と musl で、fd を閉じた組み合わせ・ディレクトリ・疑似端末・`SIGINT` と `SIGPIPE` を無視した起動のすべてで正しかった。
  - Mac 2 種と Linux aarch64 は、結合の前のオブジェクトに一覧の項目(8 バイト・再配置 1)があることまで、手元で確かめた。実際に呼ばれることは、CI(run 43162803365)で 4 機種とも確かめた(下の「未確認の条件」の節も参照)。
- unsafe を使うのは、platform の `r4e.rs`(起動前の記録・信号の扱い・`localtime_r`・`getcwd`・`pthread_self`・`close`)と、example の 1 つの静的変数だけである。
- C の型・関数・定数は、R4R #473 が platform の依存に足した `libc`(0.2.191)のものを使う。`libc` に Unix 向けの宣言が無い `tzset` だけを手で宣言する。

#### CI のジョブを分けた理由(時間の予算)

R4E の比較(`check_r4e.py`)は、`build` と `verify-universal` に入れず、新しい 2 つの必須のジョブ `r4e`・`r4e-universal` で流す。R4E の作業をまとめる担当が 2026-11-12 に決めた。出典は [Issue #482](https://github.com/Yuki-Maeda-valour/workflow/issues/482) の追加修正記録「2026-11-12: CI の時間を測り直し、R4E の比較を別のジョブにした」である。そこに「管理担当の判断」とある「管理担当」は、R4E の作業をまとめる担当を指す。決めた後に、共有の記録で知らせた。その知らせを受けて、Rust 移行の全体をまとめる担当が 12:59 に、この形をすべての新しいコマンドの決まりにした(下の箇条)。その決定の文(「管理担当が利用者の委任で決めた」)の「管理担当」は、Rust 移行の全体をまとめる担当を指す。旧版との差は生まない。

- 設計は「両方のジョブで、時間の上限の 2 割以上を残す」を予算にした。
- main 942a4de の push の CI(run 43114316373)の Mac Intel で、`build` は 47 分 10 秒(上限 60 分)だった。
  - 内訳は、`check_r4b.py` が 2 回で約 27 分 40 秒、`check_r4r.py` が 1 回 約 54 秒、品質の検査が約 10 分、2 回のビルドが約 1 分 15 秒である。
  - `verify-universal` は 16 分 43 秒(上限 30 分)だった。
- `build` を 48 分までに収めると、R4E の比較に使えるのは約 50 秒しかない。設計が最初に置いた形(`build` で 2 回・`verify-universal` で 1 回)は収まらない。
- `r4e` は `build` の後に、4 機種で `build` の 2 本の `r4e_contract` を比べる(上限 30 分)。`r4e-universal` は `combine` の後に、Mac 2 機種で署名後の 1 本を比べる(上限 30 分)。#516 の後の `r4e` は、2本が同じことを `cmp` で確かめてから、1本目だけで比べる(上限は変えない)。
- `build` には、`r4e_contract` の 2 回のビルドと 2 本の一致・Linux の ELF の検査・example の単体テストが残る(#603 の後は、単体テストは `quality` が流す)。`combine` と `verify-universal` は、既存の処理で `r4e_contract` の結合・署名・確かめを行う。既存のジョブの時間の上限は変えない。
- `distribution` は 2 つのジョブの成功を待つ(`needs` の末尾に足した)。R4B・R4R と同じく、比較が落ちたら配布用 tar を作らない。
- この形は、2026-11-12 12:59 に、Rust 移行の全体をまとめる担当(R4E の作業をまとめる担当とは別の、複数のコマンドの移行を通して利用者から判断を任された担当)が、新しいコマンドの比較のすべてに当てる決まりにした(コマンドごとの必須のジョブ。`build` に足してよいのは example のビルドと単体テストの分だけ。#603 の後は、単体テストは `quality` に入る)。`check_workflow.py` は `native.yml` の必須のジョブの集合を持ち、欠けたら失敗にする。
- PR の前の確かめ用の run(43162803365)では、`build` に増えた時間はばらつきの中で、Mac Intel の `build` は 39 分 30 秒だった。値は [testing.md](testing.md#r4eの比較) にある。

#### 未確認の条件と、配布の段(D4)への引き継ぎ

- Mac の実機と最低の OS の版、数 GB の入力は未確認である。
- Mac 2 機種と Linux aarch64 で起動前の関数が実際に呼ばれることは、CI(run 43162803365)の比較器の事前の確かめで確かめた。
- Mac で流れた比較は 785 件で、すべて一致した。810 件(必須のケース 805 件と固定期待 5 件)のうち、Mac で流さないのは 25 件(Linux だけのケース 24 件と固定期待の⑤)である。
- 未実施の 30 件は、その 25 件に、810 件の外の確かめ 5 件を足したものである。5 件は、`strace` の 2 件・`LC_ALL=C.UTF-8` の事前の確かめ・Linux だけの自己検査 1 件・`generate_expected.py --check` の中の 05 である。内訳は [testing.md](testing.md#r4eの比較) にある。
- 部品が 65535 個を超える ZIP64 の欄と、処理の後半に届いた SIGINT の呼出履歴の行は、旧版と並べて比べていない(実装レビューの抜き打ちでも流せなかった)。
- Linux の検査入口は、静的に結合した musl(小さな C ライブラリ)を使う。
  - そのため、書式の誤った `TZ`(時刻帯の環境変数)などでは、現地時刻が通常の C ライブラリ(glibc)と違いうる。時刻の値は比べないので、比較は 4 つの `TZ`(未設定・`UTC`・`Asia/Tokyo`・`America/New_York`)で範囲を確かめるだけにした。
- D4 で製品へつなぐときは、起動前の状態を製品でどう得るかを改めて設計する。今の記録の仕組みは検査専用の example にしか無く、製品の `dev-workflow` の起動前の関数と起動の動きを変えていない。

```text
旧版(CPython 3.10.11 + openpyxl 3.1.5・lxml なし) ─┐
                                                   ├─ 同じ形の入力(別々の置き場)→ 終了値・stdout・stderr・
r4e_contract(examples。検査専用の入口) ────────────┘   ファイルの状態・ZIP の構造・展開した各部分のバイトを比べる
  │  起動前の記録の項目(1 つの静的変数。unsafe の例外)
  └─ commands/md_tables_to_xlsx/(unsafe なし)
       args → markdown → paths(事前検査)→ workbook・sheet_name・xml → paths(親の作成)→ zip
       pyio・errors(Python の入出力・起動・例外と呼出履歴)を全体で使う
          │ 安全な関数だけを呼ぶ
          ▼
     platform::r4e(起動前の状態・信号・現地時刻・端末の幅・fd の種類・現在地。unsafe はここに閉じる)
```

APIは [native/README.md](../native/README.md#markdown-の表の-xlsx-出力r4e)、比較の手順と件数は [testing.md](testing.md#r4eの比較)に記す。

### 診断の reftable の読み取り(R4D-1)

#481 で、診断 9 本(`diagnostic-*.py`)の Rust 移植(R4D)の 1 つ目の単位を、開発用ソースへ実装した。
製品のコマンドへは登録しない。配布も変えない。呼出元は無い。
(#481 の時点の記述。#485 の後は、R4D-3 の `state`・`paths`・`private` が `Failure` を、`state`・`private` が予算を使う。製品の呼出元は無い。`read_stack` は R4D-3b #544 で使う([R4D-3b の節](#保護記録の結び付けと専用の管理領域r4d-3b))。)
reftable は、Git が参照(ブランチ名などと、その指す先)を表の形のファイルに保存する形式である。
table は reftable の 1 つのファイル、stack は `tables.list` に並んだ table を古い順に重ねた全体である。
section は table の中の、種類ごとのまとまり(参照・object・log など)、block は section の中の 1 つの区切り、varint は長さが変わる整数の書き方、header と footer は table の頭と末尾の管理情報、CRC は誤りを見つけるための検査値である。
index は、目的の block を探すための索引の block、シンボリック参照は、ほかの参照を指す参照(例 `HEAD` → `refs/heads/main`)である。

R4D の単位(Issue は、R4D-1 が #481、R4D-2〜R4D-5 が #484〜#487、R4D-2b が #541、R4D-3b が #544)。
2026-11-27 に、R4D-2 と R4D-3 をそれぞれ 2 つに分けて、単位は 7 つになった。

| 単位 | 対象 |
|---|---|
| R4D-1 | `diagnostic-reftable.py` と、診断の予算の型(`diagnostic-runtime.py` の `LIMITS`・`Failure`・`Budget`) |
| R4D-2 | 厳密な JSON・base64・確認用の値・応答の符号化と `Reader`(#484) |
| R4D-2b | `Runtime` の残り(一時フォルダ・道具の確かめ・子の監督・後始末・送出・信号)と `diagnostic-output.py`(#541) |
| R4D-3 | 保護記録と専用の管理領域(`diagnostic-state.py`・`diagnostic-private.py`・`diagnostic-paths.py`) |
| R4D-3b | R4D-3 の後半(保護記録と実物の結び付け・専用の管理領域・子の起動)(#544) |
| R4D-4 | 除外の計画(`diagnostic-plan.py`・`diagnostic-git.py` の引数の解析と検査・`diagnostic-paths.py` の式の変換と検査・機密指定の読み取り)(#486。[R4D-4 の節](#除外の計画r4d-4)) |
| R4D-5 | 観測と入口(`diagnostic-views.py` の 7 操作・除外の照合・`run` と入口全体)(#487。[R4D-5 の節](#診断の観測と入口r4d-5)) |

- R4D-3 は 2 つに分けた(2026-11-27 の #485 の設計)。前半の R4D-3(#485)はファイルも Git も使わない形式の検査と参照の解決の手順、後半の R4D-3b(#544)は結び付け・専用の管理領域(診断が一時フォルダに作る、保持した管理データだけのコピー)・子の起動である。`diagnostic-paths.py:24-100`(`glob_ere`・`Matcher`・`selected`)は R4D-4 #486 と R4D-5 #487 の範囲である。
- 2026-11-27 に、R4D-2 を 2 つに分けた。R4D-2(#484)は厳密な JSON・base64・確認用の値・応答の符号化と `Reader`、R4D-2b(#541)は `Runtime` の残り(一時フォルダ・道具の確かめ・子の監督・後始末・送出・信号)と `diagnostic-output.py` である([R4D-2 の節](#診断の-json-と上限付きの読み取りr4d-2))。

#### 維持する性質

- 旧版と同じ順で処理する。予算を確かめる位置・読む範囲・失敗の理由の決まり方・閉じる順まで 1 対 1 で合わせる。
  - 入力は呼出元が渡す専用コピーだけを読む。Git は起動しない。
  - 名前と指す先は bytes のまま返す。名前の文法・シンボリック参照の解決・linked worktree(追加の作業場所)の合成は呼出元の仕事である。
  - log と object の section の本文は解釈しない。
- 上限の数値と、失敗の理由の字面と終了値は旧版のまま変えない。
  - 入力の合計 200MiB・参照の名前と指す先 1024 バイト・一覧の 1 行 4096 バイト・varint 10 バイト・読む単位 64KiB。
- 合成の結果は Python の dict と同じ並びにする。上書きは位置を保ち、削除の後に足し直すと末尾に付く。
- 予算は呼出元から受け取ったものを使い、部品の中で作り直さない。

#### 失敗の理由と終了値

| 理由 | 終了値 | 出る場面 |
|---|---|---|
| `invalid-reftable`・`invalid-reftable-varint`・`invalid-reftable-file`・`invalid-reftable-list`・`invalid-reftable-directory`・`invalid-reftable-stack-order`・`changed-reftable`・`reftable-hash-mismatch`・`incomplete-metadata` | 23 | table の解釈・一覧の文法・更新番号の順・読む前後の変化・ハッシュの形式・ENOENT |
| `management-input-limit`・`reftable-io` | 20 | 開いた大きさの合計の超過・ほかの OS の失敗・閉じる失敗 |
| `interrupted`・`time-limit`・`management_output-limit` | 20 | 予算の失敗 |

- 失敗は 3 種類に分ける。reftable の失敗、予算の失敗、旧版で `OSError` でない例外になる入力(パスに NUL を含む。旧版は `ValueError`)である。
- NUL の判定は、旧版と同じく最初の予算の確かめの後に置く。入口での割り当ては R4D-5 で行う。
- ハッシュの形式の検査は、予算の確かめより先に行う。
- 閉じる失敗が 1 つでもあれば、それまでの結果や失敗より優先して `reftable-io`(20)にする。
  - 閉じる順は、table を開いた順 → `tables.list` → フォルダである。
  - 開く途中の失敗のときに閉じる失敗が起きたら、元の失敗の代わりに `reftable-io`(20)になる(旧版の :65-67 と同じ)。

#### 予算の型

- 9 種類の量(`management_copy`・`management_output`・`management_entries`・`worktree_entries`・`body`・`patch_copy`・`git_output`・`stderr`・`json`)と上限は、`LIMITS` と同じ値である。
- 期限は作るときに 1 回だけ決める。量は工程をまたいで累積し、失敗しても戻さない。
- 順は、停止の印 → 残り時間 → 足す → 上限である。時刻は浮動小数の秒で、残り時間は `max(0.0, 期限 - 時計())` である。
- 足し算が桁あふれするときは、使った量を `u64::MAX` に張り付けて `<量の名前>-limit` にする。
- C0b の予算(量が 1 系統)は使わない。
- 検査のときだけ使える差し込み(時計・`management_output` へ足す量・上限の表)は `#[cfg(test)]` に置く。製品の経路から期限や量を変える口は無い。

#### EINTR の扱い

EINTR は、信号で呼び出しが中断されたときの失敗である。旧版の Python 3.10.11 は、CPython v3.10.11 の `Modules/posixmodule.c` と `Python/fileutils.c` で次のとおり確かめた。

- 呼び直す: `os.open`・`os.fstat`・`os.read`。
- 呼び直さない: `os.stat`・`os.lseek`・`os.close`。`os.close` は失敗を `OSError` にする。

足した OS の部品も、開く・状態を取る(fstat)・読む処理だけを呼び直す。パスと名前の調べ(`lstat_path`・`HeldDir::metadata`)と閉じる処理は呼び直さない。

#### 足した OS の部品と自作の unsafe

`crates/platform/src/fs.rs` の既存の関数は変えず、次を足した。C0b の `HeldFile`・`ReadSession`・`read_verified` とは混ぜて使わない。

- `lstat_path(path)`: 最後の段だけリンクを辿らずに調べる。相対パスも受ける。空のパスは検査せずに OS へ渡す。
- `HeldDir::open_path`: `O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC` で開く。
- `HeldDir::snapshot`・`HeldDir::open_plain`・`HeldDir::close`、`PlainFile::snapshot`・`read_at`・`close`。
- 状態は、旧版の 6 欄(dev・ino・mode・size・mtime・ctime)を `FileSnapshot` 全体の一致で比べる(`SnapshotMatch::Full` と同じ比べ方。size と時刻を見ない `DirectoryPath` は使わない)。

閉じる失敗を返すために、`platform/Cargo.toml` で rustix の `try_close` 機能を有効にした。機能の指定は `Cargo.lock` に記録されないので、`Cargo.lock` は変わらない。

- `try_close` は `unsafe` の関数である。R4D-1 で、自作の `unsafe` を `platform/src/fs.rs` の `close_owned` の 1 か所だけ足した。
  - 前の「C0b/C0c/R4A は自作の `unsafe` を増やさない」の記録は、その時点の事実であり、書き換えていない。
  - R4D-1 が足した関数は、どれも安全な関数として公開する(`platform` は `#![deny(unsafe_op_in_unsafe_fn)]` を使う。[段階 0a の決まり](#rust-の構成とビルド入力段階-0a)のとおり)。
- 安全である理由は `SAFETY` の注釈に書いた。自分が所有する fd を `into_raw_fd` で取り出し、1 回だけ閉じる。失敗しても再び使わない。取り出した後に `Drop` で再び閉じる道は無い。
- rustix の文書は「この機能があることは、使うべきだという意味ではない」と書いている。それでも使う理由は、旧版が閉じる失敗を `reftable-io` にし、入出力の故障は旧版に合わせると決めたためである。

#### 比較

旧版と Rust を、同じ入力・同じ予算の条件で比べる。比較器(`native/ci/check_diagnostic_reftable.py`)は、製品の符号化を使わない table と、本物の git が作った reftable の両方を作る。
UTF-8 でない参照名の入力も別に数える。比較の自己検査と流し方は [testing.md](testing.md#r4d-1-の-reftable-の比較)、APIは [native/README.md](../native/README.md#診断の-reftable-の読み取りr4d-1) に記す。
比較のテストには `#[ignore]` の印を付けたので、通常の `cargo test --locked` では流れない(結果は `ignored`)。CI は build の後の必須ジョブ `r4d1` で流す(2026-11-12 12:59 の管理担当の決定。#488)。

### 保護記録の形式の検査と参照の解決(R4D-3)

#485 で、診断 9 本の Rust 移植(R4D)の 3 つ目の単位の前半を、開発用ソースへ実装した。
製品のコマンドへは登録しない。配布・`plugins/` の下・版・`CHANGELOG.md` は変えない。呼出元は、R4D-3b #544([R4D-3b の節](#保護記録の結び付けと専用の管理領域r4d-3b))・R4D-4 #486・R4D-5 #487 の部品だけである。

言葉。
- 保護記録は、旧 `implement-guard.sh` の `take` が作る記録のフォルダ(`guard-*`)である。中に `manifest.tsv` と `snapshot/` がある。
- context は、診断が見る 1 つの Git の作業場所である(最上位の作業場所と、その中に入れた別の作業場所〈submodule〉など)。
- C 形式の引用は、Git と旧 `implement-guard.sh` がパスを書くときの引用である(`"` で囲み、`\n`・`\t`・3 桁の 8 進数などで書く)。
- 参照は、ブランチ名などとその指す先である。REV は利用者が渡す見る版の指定(`HEAD`・object の名前・`refs/` で始まる名前)、実名は利用者が渡すパスの指定である。
- trait は、Rust で、型が持つべき関数の組を決める仕組みである。子の起動と参照の解決の結果を trait で受け取り、本物の実装は R4D-3b が作る。
- 専用の管理領域は、診断が一時フォルダに作る、保持した管理データだけのコピーである(旧版の `Private`)。元の Git 設定を読ませずに Git を起動するために使う。
- N 回目の期限は、予算の N 回目の `check` で期限に当たるように、時計を差し込むことである(R4D-1 の比較の `n` の条件と同じ)。
- 差し替えの部品(stub)は、比較器が旧版の関数を呼ぶときに、ファイルや子の起動の代わりに、決めた値を返す小さな部品である。
- 孤立したサロゲートは、UTF-16 で組になっていない U+D800〜U+DFFF の値である。surrogateescape は、UTF-8 でないバイトを、文字の番号 U+DC80〜U+DCFF の孤立したサロゲートで表す Python の決まりである。

#### 2 つに分けたこと

| 単位 | 対象 |
|---|---|
| R4D-3(#485) | `diagnostic-state.py` の `cfield`・`lines`・`integer`・`State.manifest`・`State.__init__` の記録の読み取り(:67-101)・`State.origins` の形式の部分(:118-138)・`State.ancestors`、`diagnostic-paths.py` の `literal`・`revision`、`diagnostic-private.py` の `valid_ref`・参照のファイルの中身・参照の解決・`head`・`oid`(ファイルを読む所と子を起動する所を除く) |
| R4D-3b(#544) | 保護記録と実物の結び付け、専用の管理領域(`config` と `alternates` の中身を含む)、2 回目からの参照の解決で前の結果を返す所、参照のファイルとフォルダの読み取り、子の起動(trait の本物の実装) |

- R4D-3 の部分は、main にある R4D-1 の部品だけで作れる。旧版の関数を同じ Python の中で呼んで比べられる。
- R4D-3b の部分は、R4D-2 #484 の `Reader` と R4D-2b #541(#484 の設計で R4D-2 から分けた後半。診断の子の監督と応答の送出。#541 で開発用ソースへ移した。未登録・未配布。[R4D-2b の節](#診断の子の監督と応答の送出r4d-2b))の一時フォルダと子の起動を使う。本物の保護記録と、Git の起動を記録する偽の git で比べる。

#### 維持する性質

- 旧版と同じ順で処理する。予算を確かめる位置と回数・失敗の理由と終了値・失敗の種類まで合わせる(同じ入力に 2 つの誤りがあるとき、旧版と同じ方を返す)。
- 予算は呼出元のものを毎回 `&mut Budget` で受け取り、関数の中で作り直さない。
  - 予算を確かめるのは、`manifest.tsv` と `packed-refs` の 1 行ごとと、参照の解決の 1 つの名前ごとだけである。
  - `parse_records` と `parse_origins` は予算を使わない(旧版もこの部分では使わない)。
- bytes は bytes のまま扱い、UTF-8 として解釈しない。文字列は REV と `oid` の値だけである(`CodepointString`。孤立したサロゲートを持てる)。
- 上限の数値を変えない(4096 バイト・1024 バイト・4097 バイト・番号 1999・深さ 40・16777216・桁の上限 4300)。
- 文字コードの設定による差は UTF-8 と surrogateescape に固定し、整数の変換の桁の上限は旧版に合わせる(2026-11-11 22:24 の決定)。
- 参照の値の列 `RefMap` は、Python の dict と同じ並びを持つ(同じ名前は位置を保って置き換える)。N 回目の期限と `symbolic-ref-cycle` のどちらになるかは、たどる順で決まるため。
- `bytes.splitlines()`(LF・CR・CRLF)と、`bytes.strip()`・`bytes.split()`(空白・TAB・LF・VT・FF・CR)の分け方を、旧版と同じにした。

#### 失敗の種類

| 種類 | 旧版 | 出る場面 |
|---|---|---|
| `Error::Failure` | `Failure`(理由と終了値) | `state-schema`・`state-binding`・`old-state`・`context-binding`(22)、`unsupported-format`・`invalid-ref`・`symbolic-ref-cycle`・`incomplete-metadata`・`revision-unavailable`・`git-failed`(23)、`path`・`revision`(2)、予算の `interrupted`・`time-limit`(20) |
| `Error::Value` | `ValueError` | `integer` の桁の上限(4300)を超えた |
| `Error::Unicode` | `UnicodeError` | REV の値の UTF-8 への変換・`rev-parse` の出力の ASCII での読み取り・子へ渡す引数の変換(孤立したサロゲート) |
| `Error::Os(errno)` | `OSError` | R4D-3 の関数は作らない。trait の本物の実装(R4D-3b)が返す |

- 入口で終了値と文に直すのは R4D-5 #487 の仕事である(旧版は `ValueError` と `UnicodeError` を `io`〈20〉にする)。
- 桁の上限は、Python 3.10.11 の `int()` と同じく、`-` の後の数字の数(先頭の 0 を含む)で数える。
  - 旧版は `python3 -I` で起動されるので、`PYTHONINTMAXSTRDIGITS` は効かない(Python の起動の決まりからの推論)。

#### trait で受け取る子の起動と参照の結果

- `GitQuery::run(budget, args, input, limit)`: 子の起動。`args` は、git の場所と Git の安全用のオプションの並び(`SAFE`)を除いた引数である。前に付けるのは R4D-3b の部品である。
- `RefSource::refs(budget)`: 参照の解決の結果(`Resolution`)。`OidSource` は、この 2 つに `head(budget)` を足した trait である。
- 終了値の許す範囲の確かめは、呼ぶ側が行う。`cat-file` は 0 以外を `incomplete-metadata`、`rev-parse` は 0・1・128 の外を `git-failed` にする。
- `GitArg::Text` の bytes への変換(`GitArg::to_bytes`)は、旧版の `subprocess.Popen` と同じく UTF-8 と surrogateescape で行う(U+DC80〜U+DCFF は 1 バイト、ほかのサロゲートは `Error::Unicode`)。

#### 確かめる順の要点

- `parse_records`: `4-meta.txt` の `cwd` が作業場所の実パスと違えば、`config-contexts.txt` を読む前に `state-binding` にする。LF で終わらない記録は、形式名の確かめより先に `state-schema` にする。
- `resolve_refs`: 名前と指す先の文法を全部確かめてから、名前ごとに予算を確かめて解決する。行き着いた名前が 0 件なら `cat-file` を起動しない。
- `head_from_file`: `ref: ` の指す先が文法に合うときだけ参照の解決を呼ぶ。object の名前の `HEAD` では呼ばない。`head_from_reftable` は、呼出元が先に参照の解決を行う。
- `oid`: `refs/` で始まる値は、参照の解決の記録が 1 件以上あるときだけ UTF-8 に変換する(記録が 0 件なら、変換できない値でも `revision-unavailable`)。旧版の :129 の条件は、字面を変えずに Rust へ移した。

#### R4D-3b へ渡す条件

- `GitQuery::run` の本物の実装は、旧版の `rt.process` と同じく、先に `budget.check()`、次に `Text` の引数の変換、次に起動の順で動かす。R4D-3 の比較の差し替えの部品は `check` を呼ばない。
- `RefSource::refs` の本物の実装は、旧版の :135 と同じく 2 回目からは前の結果を返す。参照のファイルとフォルダは、旧版の `os.scandir` の順で `RefMap` に入れる(項目ごとに予算を 1 回確かめる。旧版の :188)。
- files の `HEAD` は、専用の管理領域の `HEAD` の頭の 4097 バイトを読んでから `head_from_file` を呼ぶ。reftable の `HEAD` は、先に参照の解決を行ってから `head_from_reftable` を呼ぶ。
- `State` の組み立ては、旧版の `__init__` の順で、`check_manifest` を `parse_records` より先に呼ぶ。`parse_origins` は記録の読み取りの後に呼ぶ(旧版の :103)。

#### 比較

旧版と Rust を、同じ入力・同じ予算の条件・同じ差し替えの部品で比べる。比較器(`native/ci/check_diagnostic_state.py`)は、旧版の関数を同じ Python の中で直接呼ぶ。差し替えの部品は、旧版のファイルの読み取りと子の起動の代わりだけをする。
比べるのは、成否・失敗の種類と理由と終了値・値・予算の確かめの回数・差し替えの部品の呼出し(引数・標準入力・出力の種類・上限・回数)である。本物の `take` が作った記録(4 つの repo)も比べる。
組と件数と流し方は [testing.md](testing.md#r4d-3-の保護記録と参照の比較)、APIは [native/README.md](../native/README.md#保護記録の形式の検査と参照の解決r4d-3) に記す。
比較のテストには `#[ignore]` の印を付けたので、通常の `cargo test --locked` では流れない(結果は `ignored`)。CI は build の後の必須ジョブ `r4d3` で流す(2026-11-12 12:59 の決定)。
hp-pc(Linux x86_64)で 2026-11-27 に流した比較では、旧版との差は見つからなかった。認めた差は無い。CI の 4 機種(Linux 2 種・Mac 2 種)での比較は、この文書を書いた時点では未確認である(PR の CI で確かめる)。

### 診断の JSON と上限付きの読み取り(R4D-2)

#484 で、R4D の 2 つ目の単位を、開発用ソースへ実装した。製品のコマンドへは登録しない。配布も変えない。製品の呼出元は無い。`Reader` は R4D-2b #541 の `Runtime` が、`Reader` と `json` は R4D-3b #544 の `State` と `Private` が使う([R4D-3b の節](#保護記録の結び付けと専用の管理領域r4d-3b))。
対象は `diagnostic-runtime.py` の :29-70(JSON・base64・確認用の値)・:89-209(`Reader`)・:338-343(`response_bytes`)である。
`Runtime` の残りと `diagnostic-output.py` は R4D-2b(#541)で開発用ソースへ移した(未登録・未配布。[R4D-2b の節](#診断の子の監督と応答の送出r4d-2b))。R4D-2 の部品は子のプロセスも信号も使わず、外部コマンドも起動しない(2026-11-11 23:19 の決定)。

- サロゲートは、UTF-16 で U+10000 以上の文字を 2 つの値で表すときの値(U+D800〜U+DFFF)である。組になっていないものを孤立したサロゲートと呼ぶ。Python の文字列は持てるが、Rust の `String` は持てないので、文字の番号の列(`CodepointString`)で持つ。
- 予算の操作の列は、予算の `check` と `charge` を呼んだ順と値の列である。旧版と Rust でこの列が同じなら、予算を確かめる位置と数える量が同じである。
- 確かめ直し(`verify`)は、読んだファイル・開いたフォルダ・無かったパス・名前の一覧・所有者を最後にもう一度調べ、変わっていれば失敗にすることである。6 欄は、ファイルの状態の dev・ino・mode・size・mtime_ns・ctime_ns である。

#### 維持する性質

- 旧版と同じ順で処理する。予算を確かめる位置・数える量・確かめ直しの順・失敗の理由と終了値を 1 対 1 で合わせる。
- `Reader` は元データへ書かない。開く・調べる・読む・一覧を読む・閉じるだけを行う。
  - リンクは辿らない。各段を `O_NOFOLLOW` で開き、最後の名前は `AT_SYMLINK_NOFOLLOW` で調べる。リンクの拒否は OS の旗で行い、パスの字面で判断しない。
  - パスは bytes のまま扱う。`directory` と `owner` は `os.path.abspath` と同じ組み立て(先頭がちょうど 2 つの `/` を残す)を通し、`read`・`lstat`・`names` の記録の鍵は渡されたパスのままにする。
- 上限の数値(1 回に読む 65536 バイト・既定の 16MiB・予算の 9 種類の上限)と、失敗の理由の字面と終了値は変えない。
- 予算は持たない。各関数が呼出元の 1 つの予算を受ける(旧版の `Reader` と `Runtime` が同じ予算を共有するのと同じ。工程ごとに作り直さない)。
- 記録 5 つ(`files`・`dirs`・`missing`・`sets`・`owners`)は入れた順を保ち、同じ鍵に入れ直すと位置を保って値を置き換える。呼出元が記録を直接扱う 3 つの口(`files` を引く・入れる、`missing` に足す)を持つ。

#### 失敗の種類

| 部品 | 失敗 | 旧版 |
|---|---|---|
| `decode` | `Schema`(`schema`・2)・`Recursion` | `Failure('schema', 2)`・`RecursionError`(`decode` は受けない。入口では `internal`) |
| `encoded` | `Value` | `ValueError`(無限大と NaN・桁の超え) |
| `encoded_unicode` | `Value` | `ValueError`(UTF-8 にできない孤立したサロゲート・桁の超え。無限大と NaN は `Infinity`・`-Infinity`・`NaN` と書き、失敗にしない) |
| `response_bytes` | `Budget`(`interrupted`・`time-limit`・`json-limit`)・`Value` | `Failure`・`ValueError` |
| `unb64`・`keys` | `schema`(2) | `Failure('schema', 2)` |
| `Reader` | 予算と Reader の失敗(`ownership`〈呼出元の終了値〉・`not-regular` 23・`file-limit` 20・`source-changed` 20・予算の 3 つ)・OS の失敗(errno)・NUL | `Failure`・`OSError`・`ValueError` |

- 旧版が `FileNotFoundError` を受ける所は、errno が ENOENT かで分ける。入口での割り当て(終了値と文)は R4D-5 で行う。

#### decode の再帰の深さ

- `decode(raw, caller_depth)` の `caller_depth` は、`decode` を呼ぶ Python のフレームの深さ(そのフレームを含む)である。旧版は Python の再帰の深さが上限 1000 を超えた最初の呼出しで `RecursionError` になる。Rust は旧版の呼出しを 1 つずつ数え、同じ所で `Recursion` を返す。
- 数える呼出しは、本家 3.10.11 の `Lib/json/__init__.py`・`Lib/json/decoder.py`・`Modules/_json.c`・`Objects/exceptions.c` と旧版の :21-27・:49-61 で確かめた。深さ D(`caller_depth`)から呼ぶと、次のとおりになる。
  - `decode` のフレーム D+1、`raw.decode('utf-8')` D+2、`json.loads` のフレーム D+2、`JSONDecoder(**kw)` の `__init__` D+4 と `make_scanner` D+5、`JSONDecoder.decode` D+3、`raw_decode` D+4、scanner の呼出し D+5(B とする)。
  - scanner の中の深さは B から始まり、入れ子の辞書と配列に入るたびに +1(`Py_EnterRecursiveCall`)。辞書の終わりの `unique` は辞書の深さ +1、重なった鍵の `fail` はさらに +1〜+4。`NaN`・`Infinity`・`-Infinity` は lambda のフレーム +1 と `fail` の +1〜+4。
  - `JSONDecodeError` を作る所(C の `raise_errmsg` と `scanstring`・`raw_decode` が `StopIteration` から作る所・`JSONDecoder.decode` の「Extra data」・`loads` の BOM)は、作る所の深さ +1〜+3。`decode` が受けた失敗の `fail('schema', 2)` は D+2〜D+5。
  - 整数の桁の超えの `ValueError` と、受け手での例外の正規化(例外を捕まえるときに、例外の値を作り直す処理)は数えない。正規化の間は、本家の `recursion_headroom`(例外の処理の間だけ再帰の上限を緩める仕組み)が上限を緩める。
- 失敗を作る場所ごとに境界が違う。入れ子に依らない道の境界(最初に `RecursionError` になる D)は、BOM・UTF-8 の誤り・入れ子の無い正しい値が 996、最上位の余分なデータが 995、最上位で値が無い誤り(`raw_decode` が `StopIteration` から作る誤り)が 994 である(比較の J3 で、本家 3.10.11 の旧版から測った値と一致した)。
- 値を渡す呼出元(R4D-4 #486 の `P.load`)は、呼ぶ所が 4 つあり、フレームの深さがそれぞれ違う(`diagnostic-git.py:188`・`:194`、`diagnostic-plan.py:182`〈`--carry-plan`〉・`:220`〈`extend`〉)。深さの値は、`P.load` を移す単位が決めて渡す。
- 整数の桁の上限は 4300、再帰の上限は 1000 に固定する。旧版は `python3 -I` で起動される(`plugins/dev-workflow/skills/do-task/references/diagnostic-git.md:55-57`)ので、`PYTHONINTMAXSTRDIGITS` も効かない(2026-11-11 22:24 の決定の「ほかの差は旧版に合わせる」)。
- 入れ子は明示の列で読み、Rust の再帰を使わない(10 万段の入力も、深さの上限で止まる)。

#### missing の確かめ直しの順

- 旧版の `missing` は Python の集合で、確かめ直しの順が bytes の hash の乱数(Python が起動ごとに変える、文字列や bytes の hash の値の種)で実行ごとに変わる。旧版は `-I` で起動されるので、`PYTHONHASHSEED`(Python の hash の種を決める環境変数)も効かない。
- Rust は入れた順に確かめ直す。2 つ以上の無かったパスが違う理由で失敗する筋書きだけ、旧版の取りうる結果のどれかと同じことを比べる(比較の R7。2026-11-11 22:35 の決定)。

#### 符号化の入れ子の深さを数えない根拠

- `encoded`・`encoded_unicode`・`response_bytes` は入れ子の深さを数えない。旧版の符号化も再帰の上限を持つが、呼出元が渡す値は、呼出元が形を確かめた浅い辞書だけで、上限に届かない。
- 根拠: 計画は `diagnostic-plan.py:25-120` の `schema` が形を確かめ、`:68`・`:269` で符号化する。結果は `diagnostic-git.py:185-203` で作る。入れ子は 10 段未満(結果の `data` の記録の中の `stages` まで)である。

#### 小数の字面

- `float.__repr__` と同じく、最短で元に戻る 10 進にする(指数は 10 の 16 乗以上か 10 の −4 乗未満で使い、整数の値なら `.0` を付ける)。
- 本家の `repr` は、最短の桁の中で、元の値に最も近い 10 進を選ぶ。Rust では次の手順にする。
  1. Rust の `{:e}`(最短の形)で字面を作り、その桁の数を P とする。`{:e}` は、ちょうど 2 の累乗の小数で元に戻る幅が下側だけ半分になることも扱うので、P は本家と同じである。
  2. P 桁で最も近い 10 進(`{:.(P-1)e}`。ちょうど中間は偶数へ丸める)を作る。
  3. 2 が元の値に戻れば 2 を、戻らなければ 1 を使う。
- 2 を使う例: 同じ桁の候補が 2 つ並ぶ中間の値(例 899096400445237.25)では、本家は偶数の側(`…237.2`)を選ぶ。`{:e}` は上の側(`…237.3`)を選ぶ。
- 1 を使う例: ちょうど 2 の累乗の小数(例 2^-24)では、2(`5.9604644775390625e-08` を 16 桁に丸めた `…062e-08`)が下側の半分の幅の外に出て元に戻らない。本家と同じ `5.960464477539063e-08` は 1 である。
- 差の見つかり方: 比較の J4 の乱数の値で、`{:e}` だけの実装に、中間の値の 4 件の差が見つかった(J5 の 12 件も同じ値)。次の「桁を 1 から増やす」実装は、2 の累乗(2^-24・2^-44・2^89 など)で 1 桁長い字面を出すことが、レビューで分かった。
- 上の手順で、本家 3.10.11 の `repr` と、±2^e(e = −1074〜1023)の全部の 4,196 件・乱数で作ったビットの並び 20 万件から NaN と無限大を除いた 199,886 件(除いたのは 114 件)・短い 10 進 10 万件・中間の値 2 件と ±0 の 2 件の、合わせて 304,086 件が一致した(2026-11-27・hp-pc)。J4 にも ±2^e の全部を入れ、J5 にも 16 件を入れた。

#### 閉じる処理

旧版の `os.close` の失敗は `OSError` になり、結果や元の例外に代わる。Rust も返す。閉じる失敗はローカルのファイルでは起こせない見込み(未確認)なので、検査の差し込みで確かめる。

| 閉じる所 | Rust の扱い |
|---|---|
| `directory` で段を進めるときの前の段 | 旧版と同じく閉じる。失敗したら、旧版の `except` が同じ番号をもう一度閉じたのと同じ EBADF を返す(無効になった番号は OS に渡さない。別の物が番号を使い直していた場合に閉じないため)。子は数えない `Drop` で閉じる |
| `directory` の失敗の `except`(子を受け取った後・ほかの失敗) | 今の fd を閉じる。閉じる失敗が元の失敗に代わる |
| `lstat`・`names`・`verify` の 2 と 5 の段の `finally` | 閉じる。記録は閉じる前に済む |
| `read` の `finally` | ファイルを閉じてから親を閉じる。ファイルの close が失敗したら、その失敗を返し、親は数えない `Drop` で閉じる(旧版は閉じずに残すが、結果に表れない) |
| 一覧の複製の fd | 位置を先頭へ戻してから閉じ、失敗は見ない(本家の `ScandirIterator_closedir`) |

#### EINTR と OS の継ぎ目

- `Reader` は OS の呼出しを、モジュールの中の 1 つの継ぎ目を通して行う。旧版と同じく、開く・`fstat`・読むだけを EINTR で呼び直す。`fstatat`・閉じる・一覧・作業場所は呼び直さない(本家 3.10.11 の `os_open_impl`・`os_fstat_impl`・`_Py_read` と `posix_do_stat`・`os_close_impl`)。
- 検査のときだけ(`#[cfg(test)]`)、継ぎ目に故障を足せる(作業場所の値・読み取りの 0 バイトの終わりと I/O の異常・読む途中の追加・開く直前の置き換え・開くと一覧の I/O の異常・作業場所の取得の失敗・N 回目の close の失敗・N 回目の EINTR)。製品の経路から故障を起こす手段は無い。
- 予算の `#[cfg(test)]` の差し込みを 2 つ足した(操作の列の記録と、量を選べる上乗せ)。製品の経路は変えていない。R4D-1 の `management_output` の上乗せは残した。

#### 足した OS の部品と unsafe

- `crates/platform/src/diagnostic.rs` を足した。どの関数も EINTR で呼び直さない(呼び直しは `Reader` の継ぎ目〈OS を呼ぶ 1 つの口〉で行う)。NUL を含む名前は、OS を呼ばずに失敗にする。
  - `/` と、フォルダの fd からの名前を `O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC` で開く。ファイルは `O_RDONLY|O_NONBLOCK|O_NOFOLLOW|O_CLOEXEC` で開く。
  - `fstatat(…, AT_SYMLINK_NOFOLLOW)`(空の名前は検査せずに OS へ渡し、ENOENT)・`fstat`・`read`・閉じる(閉じる失敗を返す)・`geteuid`。
  - 名前の一覧は、fd を `F_DUPFD_CLOEXEC` で複製して読む。Linux は glibc の `readdir` と同じ受け皿の大きさ・d_ino(フォルダの項目が持つ番号)が 0 の項目を飛ばす・ENOENT を終わりとする・明示の位置の移動は、R4G の `r4g/fs.rs` と同じ手順にした(R4G 専用のモジュールなので呼ばない)。
  - 作業場所は rustix の安全な `process::getcwd` を呼び、Linux で ENAMETOOLONG か `/` で始まらない結果なら、glibc と同じく `..` をたどって求める(R4G と同じ手順を、安全な関数だけで書いた)。
- 状態の値は旧版の `os.stat_result` と同じにする。dev は符号付き 64 ビット(本家 3.10.11 の `Modules/posixmodule.c` の `_PyLong_FromDev` は `PyLong_FromLongLong`)、時刻は「秒 × 10 億 + ナノ秒」を 128 ビットで持つ(2262 年より後の時刻も桁あふれさせない)。
- 新しい `unsafe` は足していない。閉じる失敗は、R4D-1 の `fs.rs` の `close_owned` を `pub(crate)` にして使う。`fs.rs` の既存の関数の動きは変えていない。

#### 比較

旧版と Rust を、同じ入力・同じ予算の条件・同じ筋書きで比べる。比較器は `native/ci/check_diagnostic_runtime.py` である。旧版の関数を、比較器と同じ Python の中で固有の名前で読み込んで呼ぶ(R7 の種と R10 の作業場所だけ、子のプロセスで動かす)。
組は J1〜J8(JSON・base64・確認用の値)と R1〜R10(`Reader` の筋書き)の 18 である。件数・前提・流し方は [testing.md](testing.md#r4d-2-の-json-と-reader-の比較)、API は [native/README.md](../native/README.md#診断の-json-と上限付きの読み取りr4d-2) に記す。
比較のテストには `#[ignore]` の印を付けたので、通常の `cargo test --locked` では流れない(結果は `ignored`)。CI は build の後の必須ジョブ `r4d2` で流す(2026-11-12 12:59 の決定)。
旧版との差は無い。`missing` の確かめ直しの順だけは、旧版の取りうる順の 1 つ(入れた順)に固定した(2026-11-11 22:35 の決定。R7 で確かめる)。

### 診断の子の監督と応答の送出(R4D-2b)

[Issue #541](https://github.com/Yuki-Maeda-valour/workflow/issues/541) で、旧 `diagnostic-runtime.py` の `Runtime`(:212-337・:344-382)と `diagnostic-output.py` と同じ動きをする部品を、開発用ソースへ実装した。
製品のコマンドへは登録しない。配布も変えない。呼出元は、R4D-3b #544([R4D-3b の節](#保護記録の結び付けと専用の管理領域r4d-3b))・R4D-4 #486・R4D-5 #487 の部品だけである。

- 監督は、直接の子を起動し、期限と量の上限を見ながら読み書きし、止めて終了状態を受け取ることである。
- 回収は、終わった子の終了状態を `waitpid` で受け取ることである。
- 書く役の子は、完成した応答を標準入力で受け取り、標準出力か標準エラーへ書くだけの子である(旧 `diagnostic-output.py`)。
- 停止の印は、TERM・INT・HUP を受けたことを予算へ伝える真偽値である。
- fd は、開いているファイルの番号である。mask は、そのスレッドで届くのを止めている信号の集合である。

```text
呼出元 ─ Runtime(予算・Reader・子の列・一時フォルダ)
          ├ check_runtime … 一時フォルダを作り、git と GNU の grep を確かめる
          ├ process ……… 子を起動 → 読み書き → 終わりを待つ ─ 失敗 → reap
          ├ emit ………… 書く役の子を起動 → 応答を渡す → 確定 ─ 失敗 → reap
          └ cleanup ……… 残った子を reap → 一時フォルダを消す
reap: 終わりを確かめる → TERM → 最大 5 秒 → KILL → 最初の回収から 10 秒まで
```

#### 維持する性質

- 旧版と同じ順で処理する。予算を確かめる位置・足す量・失敗の理由と終了値を 1 対 1 で合わせる。
- 期限は 2 つとも、最初に使う時に決め、後から作り直さない。回収は 10 秒、後始末は 5 秒である。複数の子と複数回の呼出しで共有する。
- 信号を送るのは、自分が起動し、まだ回収していない直接の子だけである。グループへは送らない。送る前に、もう一度終わりを確かめる。
- 回収できない子が残れば、一時フォルダを消さずに `child-unreaped`(20)にする。
- 子は、旧 `Popen(close_fds=True)` と同じ状態で起動する。3 以上の fd は残さない。SIGPIPE と SIGXFSZ は既定に戻す。無視を受け継いだほかの信号は無視のままにする。mask は起動した側の値にする。
- 待つ時間は、`poll` のミリ秒の単位へ切り上げる。切り捨てると、期限の直前を 0 待ちで空回りし、予算の `time-limit` になるはずの所が子の `child-time-limit` になる。
- `emit` は、応答の一部を書いた後に、別の書く役を起動しない。2 回目の呼出しは何もせず 20 を返す。
- `emit` は、TERM・INT・HUP を止めてから予算を確かめ、結果を決める。決めた後に停止の印が立っても、終了値を変えない。
- 終了値が 0 でない応答は、大きさを `stderr` の量に足す。このときは、停止と期限を確かめない。
- 書く役の子は、受け継いだ fd の旗(`O_NONBLOCK` など)を書き換えない。
- 書く役の子は、書けないときに最大 0.05 秒待ってから書き直す。旧版は `select`、Rust は `poll` で待つ。Mac の `poll` が端末などを扱えず POLLNVAL を返したときは、残りの時間だけ眠る(Mac の実機では未確認)。

#### 失敗の種類

| 旧版 | Rust(`ReaderError`) |
|---|---|
| `Failure`(理由と終了値) | `Failure` |
| `OSError` | `Os(errno)` |
| `ValueError`(NUL を含む引数・`=` を含む環境の名前) | `Nul` |

- `/` を含まない実行ファイルの名前は受けず、EINVAL の `Os` を返す。旧版の呼出元は絶対パスだけを渡す。

#### 当てた決定

| 決定 | この単位での当て方 |
|---|---|
| 2026-11-11 22:24(文字コード) | パス・引数・環境は生のバイトのまま扱う |
| 2026-11-11 22:31(実行環境) | 子の環境は値の集合を比べ、並びは比べない。時間の上限は、実時間で効くことを確かめ、出力の比較は差し込んだ時計で行う |
| 2026-11-11 23:19(外部コマンド) | 起動するのは、`grep`(GNU かの確かめ)と、呼出元が渡すコマンドだけにする。一時フォルダの作成・権限の変更・削除・道具の探索は Rust の中で行う |
| 2026-11-12 00:28・00:42(故障) | 記憶域の不足と、処理系の資源の上限で決まる境目は比べない。書き込みの故障(EFBIG・ENOSPC)は旧版に合わせる |
| 2026-11-12 02:41(Mac の環境変数) | 旧 Python が Mac で子の環境へ足す `__CF_USER_TEXT_ENCODING` だけを、比較から外す |
| 2026-11-12 02:41・08:55(`LC_CTYPE`) | 地域設定が環境変数だけで C に決まる場合の `LC_CTYPE=C.UTF-8` を再現する。駆動役が始めに `coerce_c_locale` を呼び、子に届くことを比べる |
| 2026-11-12 06:58(競り合い) | 順序を決められない筋書き(2 つの上限が同時に当たるなど)は、旧版が取りうる結果のどれかであることを比べる |
| 2026-11-12 08:55(閉じた標準の fd) | Rust は起動時に、閉じた 0〜2 を `/dev/null` で開き直す。閉じた標準出力への `emit` は、旧版が 20、Rust が 0 になる。決定の範囲なので比べない |
| 2026-11-12 12:59(CI の時間) | 比較は `build` に入れず、専用の必須ジョブ `r4d2b` で流す |

- 一時フォルダの入れ子が約 1,000 段を超えるときの Python の再帰の上限と、`realpath` の入れ子のリンクが同じほど深いときの境目は比べない(2026-11-12 00:42 の決定の範囲)。
- 上の決定のほかに、旧版との差は見つかっていない(hp-pc・Linux x86_64。Mac は未確認)。

#### OS の部品と unsafe

- `crates/platform/src/diagnostic_process.rs` を足した。この単位の新しい `unsafe` は、このファイルだけに置いた。
- C0c の `platform::process`・S2E の `environment_guard::spawn`・R4J の `issue_body` は使わない。継いだ fd・信号・標準エラーの扱いが、旧 `Runtime` と違うためである。
- fork の後の子では、メモリの確保・ロック・panic をしない。信号の処理の中では、印を立てるか `_exit` だけを行う。
- 差し込み(検査のときだけ、時計や失敗を作る口)は `#[cfg(test)]` だけに置いた。製品の経路から故障や時計を渡す手段は無い。

#### 比較

旧版と Rust を、1 つの条件ごとに別のプロセスで動かして比べる。比較器は `native/ci/check_diagnostic_supervise.py` である。
条件は 12 組である。件数・前提・流し方は [testing.md](testing.md#r4d-2b-の子の監督と送出の比較)、API は [native/README.md](../native/README.md#診断の子の監督と応答の送出r4d-2b) に記す。

### 保護記録の結び付けと専用の管理領域(R4D-3b)

[Issue #544](https://github.com/Yuki-Maeda-valour/workflow/issues/544) で、旧 `diagnostic-state.py` の `State` の残り(:46-66・:101-104・:139-193)と、旧 `diagnostic-private.py` の `Private` の残り(:20-118・:134-142・:174-195・:196-205)と同じ動きをする部品を、開発用ソースへ実装した。
製品のコマンドへは登録しない。配布・`plugins/` の下・版・`CHANGELOG.md` は変えない。呼出元は、R4D-4 #486 と R4D-5 #487 の部品だけである。

- 結び付けは、保護記録に書かれた作業場所・Git の管理フォルダ・その番号が、今の実物と同じかを確かめることである。
- 論理名は、保護記録に書かれた、リンクを解く前のパスである。実パスは、リンクを解いた後のパスである。
- 専用の管理領域は、診断が一時フォルダに作る、要る管理データだけのコピーである。元の Git の設定を読ませずに Git を起動するために使う。
- object の置き場は、Git の object を持つ `objects` フォルダである。`alternates` は、ほかの置き場のパスを並べたファイルである。
- `gd` は選んだ作業ツリーの Git の管理フォルダ、`common` は作業ツリーどうしで共有する管理フォルダ、`wt` は作業ツリーの根である。

```text
保護記録 ─ State::new ─ 2 つの確認用の値 → 形式 → 実物との照合(origins)→ 作業場所の位置(management)
                          │
                          └ context ─ Private::new ─ <一時フォルダ>/context-<番号>/
                                        ├ gitdir/    HEAD・index・sharedindex.*・refs・reftable
                                        ├ common/    refs・reftable・packed-refs・shallow・logs/refs/stash・config
                                        │   └ objects/info/alternates → 元の object の置き場(読むだけ)
                                        ├ worktree/  空(Git の作業場所)
                                        └ home/      空
              Private ─ refs・head・oid・git ─ Git を起動(環境は決めた 17 個だけ)
              終わりに State::origins をもう一度呼ぶ
```

#### 維持する性質

- 旧版と同じ順で処理する。予算を確かめる位置・足す量・失敗の種類と理由と終了値を 1 対 1 で合わせる。
- 確認用の値の照合は、形式の検査より先に行う。
- `origins` は、使用中の context の `wt`・`gd`・`common` を実パスに置き換える。2 回目は、置き換えた後のパスで引く。
- `config` には決まった中身だけを書く。元の設定(`.git/config`・全体・システム)は Git に読ませない。
- 元のパスを Git に渡すのは、`alternates` の中身だけである。Git が書く object は、専用の管理領域の `objects` へ置かせる。
- `alternates` には、たどった順に書き、元の `objects` を最後に書く。
- 元の作業ツリー・`.git`・保護記録へ書き込まない。
  - 例外は 1 つだけある。sparse index(一部のフォルダをまとめて記録する index)を Git が展開するとき、在る object のファイルの mtime・ctime が新しくなる。中身・権限・ファイルの数は変わらない。
- `write` が作る途中のフォルダは、0777 から umask を引いた権限になる。葉のフォルダだけを 0700 にする(旧版の `os.makedirs` と同じ)。
- `refs` は、成功した結果だけを保持する。失敗の後の呼出しは、初めから読み直す。
- 失敗しても、作りかけの専用の管理領域を片付けない。片付けるのは `Runtime::cleanup` である。

#### 旧版の順の決め方

- 旧版は、照合する論理名を Python の `set` に入れる。確かめる順は実行ごとに変わる。
  - 最後まで通れば、結果は順に依らない。途中で止まると、量と `Reader` の記録と時計の回数が変わる。
- Rust は bytes の順に確かめる。旧版が取りうる順の 1 つなので、旧版との差は増えない。

#### 予算の受け渡し

- R4D-3 の trait は予算を別の引数で受ける。`Runtime::process` は自分の中の予算を使う。どちらも変えていない。
- `Private` は、`Runtime` の予算を取り出して渡し、子を起動する間だけ `Runtime` へ戻す。失敗のときも戻す。停止の印は共有の値なので、入れ替えても信号が届く。
- 引数を変換できないときは、予算を確かめてから `UnicodeError` に当たる失敗を返す。変換できたときは、`Runtime::process` の始めの確かめだけにする。

#### 失敗の種類

| 旧版 | Rust(`state::Error`) |
|---|---|
| `Failure`(理由と終了値) | `Failure` |
| `OSError` | `Os(errno)` |
| `ValueError`(NUL を含むパスと引数・長い数字) | `Value` |
| `UnicodeError` | `Unicode` |

#### 当てた決定

| 決定 | この単位での当て方 |
|---|---|
| 2026-11-11 22:24(文字コード) | パス・引数・環境は生のバイトのまま扱う |
| 2026-11-11 22:31(実行環境) | 子の環境は値の集合を比べ、並びは比べない。時間の上限は、差し込んだ時計で比べる |
| 2026-11-11 23:19(外部コマンド) | 起動するのは `git` だけにする。引数・環境・作業場所・標準入力は旧版と同じにする。ファイルのコピーは Rust の中で行う |
| 2026-11-12 00:28・00:42(故障) | 記憶域の不足と、処理系の資源の上限で決まる境目は比べない。書き込みの故障(EFBIG)は旧版に合わせる |
| 2026-11-12 02:41(Mac の環境変数) | 旧 Python が Mac で子の環境へ足す `__CF_USER_TEXT_ENCODING` だけを、比較から外す |
| 2026-11-12 08:55(`LC_CTYPE`) | 子の環境は全部を指定する。`LC_CTYPE` が子に届かないことを比べる |
| 2026-11-12 12:59(CI の時間) | 比較は `build` に入れず、専用の必須ジョブ `r4d3b` で流す |

- 上の決定のほかに、旧版との差は見つかっていない(hp-pc・Linux x86_64 と、CI の Mac 2 機種)。
- リンクと分かった直後の `readlink` の失敗は比べていない(未確認)。番号を保ったまま失敗させる方法が無いためである。Rust は旧版の `OSError` と同じく `Os` を返す。

#### OS の部品と unsafe

- `crates/platform/src/diagnostic_process.rs` に、新しいファイルを 0600 で作る関数(`create_new`)を足した。在るファイルとリンクは、上書きも辿りもせずに失敗する。
- 新しい `unsafe` は足していない。
- 製品の経路に、故障や時計を差し込む口は無い。

#### 比較

旧版と Rust を、同じ場所の同じ材料に順に当てて比べる。比較器は `native/ci/check_diagnostic_private.py` である。
保護記録は、条件ごとに本物の `take` で作る。Git の起動は、起動された時の状態を記録する検査用の Git で比べる。
条件は 10 組である。件数・前提・流し方は [testing.md](testing.md#r4d-3b-の結び付けと専用の管理領域の比較)、API は [native/README.md](../native/README.md#保護記録の結び付けと専用の管理領域r4d-3b) に記す。

### 除外の計画(R4D-4)

[Issue #486](https://github.com/Yuki-Maeda-valour/workflow/issues/486) で、旧 `diagnostic-plan.py` の全体と、旧 `diagnostic-git.py` の引数の解析・操作の検査(:40-162)と、旧 `diagnostic-paths.py` の式の変換と検査(:24-72)と、旧 `secret-profiles.py` の機密指定の読み取り(:91-153・:162-249)と同じ動きをする部品を、開発用ソースへ実装した。
製品のコマンドへは登録しない。配布・`plugins/` の下・版・`CHANGELOG.md` は変えない。呼出元は、R4D-5 #487 の部品だけである。

- 除外の計画は、診断に出さないパスの指定と、その指定を集めた元の記録を書いた JSON のファイルである。
- 機密指定は、`.claude/project-profile.yml` の `secret_paths` である。
- 方針は、計画の中の、作業ツリーの根 1 つ分の指定である。出典・glob・ERE(`grep -E` の式)を持つ。
- 出典は、機密指定をどの commit かファイルから読んだかの記録である。
- 指紋は、計画を準備したときの、機密指定のファイル・`HEAD`・参照の先の記録である。

```text
引数の列 ─ args::parse ─ request::options ─┐
                                           ├ plan::prepare_initial(最初の計画)
機密指定 ─ profile::current・from_ref ─────┤ plan::extend(出典を足し、操作と指紋を準備する)
                                           └ 計画の型の検査(作った計画も、読んだ計画も同じ)
                                                    │
                    matcher::Matcher::new(式を grep で確かめる)
                                                    │
                    plan::publish(0600 の新しいファイルを 1 つだけ書く)

観測の前(#487): plan::load ─ plan::verify_prepared(指紋が全部同じ)
```

#### 維持する安全の性質

- 除外は足すだけで、減らす口は無い。渡した計画の方針・出典・glob・ERE は、作った計画に、同じ順で全部残る。
- 既定の 3 件(`.env`・`.env.*`・`.dev.vars`)が無い計画は、読まずに止める。
- `--exclude-root management` の方針を作らないときは、その指定を `worktree` の方針へ足す。黙って捨てない。
- 計画の公開は、親が 0700・ファイルが 0600・排他の作成である。在るファイルを上書きせず、リンクを辿らない。
  - 65536 バイトずつ書き、`fsync` し、同じ fd で頭から読み直して sha256 を照らす。最後に親を `fsync` する。
  - 出力先が、保護記録か、全部の context(使っていない submodule も)の作業ツリー・管理フォルダ・共有の管理フォルダと同じか中なら止める。
- 式の検査は、公開より前に終わる。`Matcher` を渡さないと `publish` を呼べない。
- 機密指定が読めないか、誤っているときは止まる。除外を弱めて進まない。
- `verify_prepared` は、機密指定の 6 欄と sha256・`HEAD`・参照の先が、準備したときと同じことを確かめる。違えば `preparation-stale`(22)で止まる。
- 失敗の値(`Stop`)と失敗の文に、パス・指定の字面・ファイルの中身を入れない。

#### 旧版の動作の移し方

- 計画は、型の付いた構造体でなく JSON の値で持つ。旧版は、作った計画と読んだ計画に、同じ検査を同じ順で当てるためである。外へは、検査を通った `Plan` だけを出す。
- 引数の解析は、CPython 3.10 の `argparse` と同じ順で理由を決める。値が空の並びになる `--名前=--` も再現した。
- YAML は、`core::s3d_profile::snapshot_patterns`(#472)で読む。再帰の上限は 998 にする。診断では、読む関数が単体の道具より 2 段深い所で呼ばれるためである。
- `loop_state::profile_patterns`(R4S #462)は使わない。最上位が辞書でないとき・既定の 3 件の追加・重複の扱いが違うためである。
- `plan::load` は、呼ぶ所のフレームの深さを引数で受ける。計画の JSON の入れ子の境目が、呼ぶ所で変わるためである(入口から 992 段、`--carry-plan` から 991 段まで)。

#### 失敗の種類

| 旧版 | Rust(`args::Stop`) |
|---|---|
| `Failure`(理由と終了値)・`OSError`・`ValueError`・`UnicodeError` | R4D-3b と同じ |
| `TypeError`・`AttributeError`・`RecursionError`(入口では `internal`・20) | `Internal` |

#### 当てた決定

| 決定 | この単位での当て方 |
|---|---|
| 2026-11-11 22:24(文字コード) | パス・引数は生のバイトのまま扱う。UTF-8 でない値も旧版と同じに読む |
| 2026-11-11 22:31(実行環境) | 子の環境は値の集合を比べる。時間の上限は、差し込んだ時計で比べる |
| 2026-11-11 23:19(外部コマンド) | 起動するのは `git` と `grep` だけにする。引数・環境・作業場所・標準入力は旧版と同じにする |
| 2026-11-12 00:28・00:42(故障) | 書き込みの故障(EFBIG)は旧版に合わせる。記憶域の不足は比べない |
| 2026-11-12 02:41(Mac の環境変数) | 旧 Python が Mac で子の環境へ足す `__CF_USER_TEXT_ENCODING` だけを、比較から外す |
| 2026-11-12 08:55(`LC_CTYPE`) | 子の環境は全部を指定する。`LC_CTYPE` が子に届かないことを比べる |
| 2026-11-12 12:59(CI の時間) | 比較は `build` に入れず、専用の必須ジョブ `r4d4` で流す |

- 認めた差は足していない。比べた範囲で、旧版との差は 0 件だった(hp-pc の Linux x86_64 と、CI の Mac 2 機種)。Linux arm64 は、この記録を書いた時点では未確認である。
- 旧版との比較をしていない失敗は次のとおり。本物のファイルでは起こせない。
  - `fsync`・`fchmod` の失敗・0 バイトの書き込み・書いた後の照合の不一致(`out-changed`)。`plan.rs` の単体検査で、失敗を外へ出すことと呼び出しの順を確かめる。
  - `close` の失敗。閉じる失敗は本物のファイルで起こせないので、旧版との比較は未実施である。

#### OS の部品と unsafe

- `crates/platform/src/diagnostic_process.rs` に、開いたフォルダの中へ 0600 で排他に作る `create_new_at` と、`fchmod`・`fsync` を足した。
- 新しい `unsafe` は足していない。
- 製品の経路に、故障や時計を差し込む口は無い。公開の書き込みの故障は、`#[cfg(test)]` の中だけで起こす。

#### R4D-5 へ残した範囲

- 入口(`diagnostic-git.py:166-217`)・7 つの観測・`Matcher` の `excluded` と `scope`・`selected`・`run` で操作を解決し直して照らす所は、R4D-4 では移さなかった。#487 で移した([R4D-5 の節](#診断の観測と入口r4d-5))。

#### 比較

比較器は `native/ci/check_diagnostic_plan.py` である。組 `cli` の旧版は、本物の入口 `diagnostic-git.py` を起動する。
条件は 13 組である。件数・前提・流し方は [testing.md](testing.md#r4d-4-の除外の計画の比較)、API は [native/README.md](../native/README.md#除外の計画r4d-4) に記す。

### 診断の観測と入口(R4D-5)

[Issue #487](https://github.com/Yuki-Maeda-valour/workflow/issues/487) で、旧 `diagnostic-views.py` の全体と、旧 `diagnostic-paths.py` の除外の判定(:73-100)と、旧 `diagnostic-git.py` の入口(:164-217)と同じ動きをする部品を、開発用ソースへ実装した。
製品のコマンドへは登録しない。配布・`plugins/` の下・版・`CHANGELOG.md` は変えない。入口の呼出元は、検査の実行物だけである。

- 観測は、準備した計画の 7 つの操作(`status`・`files`・`diff`・`show`・`log`・`refs`・`stashes`)のどれか 1 つを、読み取りだけで行うことである。
- 境界は、中を見ない場所(submodule・入れ子の repo・特別なファイル)である。
- 端点は、比べる物の片側の記録(種類・モード・大きさ・sha256・object の名前)である。

```text
entry::run ─┬ plan ─────── plan::prepare_initial → 式の検査 → 公開
            ├ extend-plan ─ plan::load → 操作の解決 → plan::extend → 式の検査 → 公開
            └ run ───────── plan::load → views::verify(指紋・操作の照合)→ 式の検査
                              → views::observe(名前を集める → 除外の判定 → 残りだけ本文を読む → 照らし直し)
                              → selection::scope(頼まれた範囲の書き方)
              どれも最後に: 応答を作る → 保護記録と読んだファイルの照合 → 後始末 → 書く役の子が送る
```

#### 維持する安全の性質

- 除外に当たる名前では、`cat-file`・ファイルの `open`・`readlink` を 1 つも行わない。
  - 名前も中身も、標準出力・標準エラー・Git の引数・一時フォルダに出さない。例外は旧版と同じで、`grep` の標準入力・式を書く `pattern-<番号>`・専用の管理領域にコピーした索引と参照の記録である。
  - 除外の判定(`selection::excluded`)は、除外した名前の側だけを返す。
- 判定に使った版と、本文を取る版がずれない。木と `HEAD` は準備のときの名前で読む。索引は、`run` のときに 1 回だけコピーした版を使う。作業ツリーのファイルは、読んだ後に照らし直す。
- `run` は、準備した計画の操作だけを行う。`views::verify` を通った値(`Verified`)を渡さないと、`views::observe` を呼べない。
  - 計画そのものの誤りで止まるときは、Git を起動しない。指紋か操作の照合で止まるときは、観測の Git を起動しない。
- 書くのは一時フォルダと、`plan`・`extend-plan` の出力先だけである。元の repo・索引・参照・設定・保護記録・渡した計画は変えない。
- 設定から起動される物(外部の diff・textconv・フィルター・fsmonitor・フック・pager・署名の確かめ・欠けた object の取り寄せ)を動かさない。
- 子の起動と回収は `Runtime` だけで行う。`views` と `entry` は信号を送らない。

#### 旧版の動作の移し方

- 索引と、照らし直す名前は、足した順を保つ入れ物に置く。境界と失敗の理由が、この順で決まるためである。
- Git の答えの数字と文字は、旧版の `int()`・`decode()`・`split()`・`splitlines()` と同じ決まりで読む。
- `grep` へ渡す名前の順は、旧版では集合の順で毎回変わる。Rust は並べ替えて渡す。
- 書く役の子は、入口の呼出元が渡す引数の列で起動する。
  - 検査の実行物は、自分自身のパスと `diagnostic-output` を渡す。Linux では `/proc/self/exe` を使う。
  - 登録するとき(D4)、製品の入口は、自分の実行物を指すパスと、送る役の名前を渡す。パスは、Linux では `/proc/self/exe`、Mac では標準ライブラリの `current_exe` の値にする。
  - 理由: 配布の入口は、確かめた中身を、ファイル名の無い実行物(メモリの上のファイル)として起動することがある。そのときも `/proc/self/exe` は、同じ中身を指す。元のファイルのパスを渡すと、確かめた後に差し替わった物を起動しうる。

#### 失敗の種類

| 旧版 | Rust | 理由と終了値 |
|---|---|---|
| `Failure` | `Error::Failure` | その理由と終了値 |
| `OSError`・`ValueError`・`UnicodeError` | `Error::Os`・`Error::Value`・`Error::Unicode` | `io`・20 |
| ほかの例外 | `Stop::Internal` | `internal`・20 |

- 失敗の後の後始末にも失敗すると、終了値は 20 になり、`TEMP_PATH_B64=` か `TEMP_PATH_UNKNOWN=1` の行を足す。
- 読む途中で止める信号を受けると、何も出さずに 20 で終わる(旧版と同じ)。

#### 当てた決定

| 決定 | この単位での当て方 |
|---|---|
| 2026-11-11 22:24(文字コード) | パス・引数・Git の答えの名前は、生のバイトのまま扱う |
| 2026-11-11 22:31(実行環境) | 子の環境は値の集合を比べる。地域設定を変えた入口の起動も比べる |
| 2026-11-11 23:19(外部コマンド) | 起動するのは `git` と `grep` と、書く役の自分自身だけにする |
| 2026-11-12 02:41(Mac の環境変数) | 旧 Python が Mac で子の環境へ足す `__CF_USER_TEXT_ENCODING` だけを、比較から外す |
| 2026-11-12 08:55(`LC_CTYPE` と、閉じた標準の fd) | 地域設定が C のときの `LC_CTYPE` は、入口が始めに `coerce_c_locale` で足す(書く役の子の環境に現れる)。`git` と `grep` の子の環境は、全部を指定する。地域設定を変えた入口の起動で、旧版と比べる(組 `entry` の `locales`)。起動時に標準の fd(0〜2)が閉じているときの差は、この決定で認めた差で、ここでは比べていない |
| 2026-11-12 12:59(CI の時間) | 比較は `build` に入れず、専用の必須ジョブ `r4d5` で流す |

- 認めた差は足していない。比べた範囲で、旧版との差は 0 件だった(hp-pc の Linux x86_64 と、CI の Mac 2 機種)。Linux arm64 は、この記録を書いた時点では未確認である。
- Rust では起こらないので移していない物は次のとおり。
  - 同梱の Python ファイルが欠けた・壊れたときの停止(`BOOTSTRAP_FAILED`・`OUTPUT_READY`)。
  - Python の機能の有無の確かめ(`check_api`)。`git` と `grep` の確かめは `check_runtime` が行う。
- 旧版の `--under` は、通常のファイルを指すと、何も足さずに続ける。失敗にはしない。Rust も同じにした。
- リンクの指す先だけが変わる場合の照らし直しは、本物のファイルでは起こせない(`lstat` の照らし直しが先に止める)。`views.rs` の単体検査で確かめる。
- 新しい `unsafe` は足していない。製品の経路に、故障や時計を差し込む口は無い。

#### D4 へ残した範囲

- 製品の CLI への登録・配布・呼出元の切り替え。

#### 比較

比較器は `native/ci/check_diagnostic_views.py` である。部品と入口の比較に加えて、旧版のテスト 15 本を両方の版で流す。
条件は 16 組である。件数・前提・流し方は [testing.md](testing.md#r4d-5-の観測と入口の比較)、API は [native/README.md](../native/README.md#診断の観測と入口r4d-5) に記す。

### 保護記録の探索・reviewsの配置・内蔵のGit読取り(R4G)

[Issue #479](https://github.com/Yuki-Maeda-valour/workflow/issues/479)で、旧3本 `plugins/dev-workflow/skills/do-task/scripts/pending-implementation.py`・`reviews-dir.sh`・`implementation-git.py` と同じ結果を返す部品を、開発用Rustソースへ移した。
製品CLIの登録表・help・既存呼出元(SKILL.md・references・`implement-guard.sh`・`implement-agent.sh`)へは未接続であり、配る実行物にも入っていない。版と `CHANGELOG.md` も変えない。
製品への接続は、後続の配布タスク(D3・D4)で行う。`implementation-git` の事前検査をRust版へ切り替えるのは、そのうちD3である。診断9本の移植(R4D)は、`implementation-git` の `SAFE_GIT` の14項目を使う予定である。

```text
旧3本(python3 <script> / bash <script>) ─┐
                                        ├─ 同じ物理入力 → 終了値・標準出力・標準エラー・ファイルの状態・子の起動の列を比べる
r4g_contract <コマンド> … ───────────────┘
```

- 比較元は旧版を残す。旧版は呼出元と同じ形(`python3 <script>`・`bash <script>`)で起動する。
- 検査専用入口 `r4g_contract` だけが、旧版の起動の形に無い値(旧スクリプトの呼出名・旧版の `__file__`・出力の故障・時計・期限)を `--r4g-*` の指定で受ける。製品の引数・環境変数から保護を外す口は作らない。
- 旧版の保護の性質は弱めない。
  - pendingは、Gitを起動せず、候補の中を開かない。
  - implementation-gitは、読取りでindexや状態を更新しない(下の「管理担当の判断」の1を除く)。
  - reviews-dirは、呼出側が承認したfilterの無効化を消さない。

#### 3つのコマンドの契約(要点)

分岐の正本は旧版のコードである。ここは要点だけを書く。

- `reviews-dir`(`ensure`・`save-untracked`・`-h`・`--help`)
  - `.claude` と `.claude/reviews` を、階層ごとにリンクを辿らず検査してから作る。symlinkは `ERROR [symlink]`、ディレクトリでないものは `ERROR [not-directory]` で終了3。
  - `save-untracked` は、基準の時点の未追跡の一覧を一時ファイル `.base-untracked.XXXXXX` へ書き、sha256を計算して `rename(2)` で公開する。止まったときは何も公開せず、一時ファイルを消す。Gitの失敗は終了4、予期しない失敗は `ERROR [internal]` で終了20。
  - 旧版が外部コマンドへ任せる処理(`sed`・`mkdir`・`mktemp`・`git`・sha256の道具・`cut`・`python3`・`mv`・`rm`)は、旧版と同じ外部コマンドを同じ引数・環境・入出力の向きで起動する(下の決定の表の「外部コマンド」)。
  - 子の環境は、旧bashが渡す値の集合(`PWD`・`SHLVL`・`_` を含む)と同じにする。`CDPATH` は外し、`GIT_NO_LAZY_FETCH=1` を足す。呼出側の `GIT_CONFIG_COUNT`・`GIT_CONFIG_KEY_<n>`・`GIT_CONFIG_VALUE_<n>` は外さない。
  - 信号は旧bashと同じに扱う。子を待つ間の `INT` は続け、`TERM`・`HUP` は子の終わりを待たずに終了時の処理(EXITの罠)を動かす。
  - 診断の行番号は、Rustのソースではなく旧版の処理地点に対応する固定の表から出す。
- `pending-implementation`(`scan`)
  - 置き場3か所(`$XDG_STATE_HOME/dev-workflow`・`$HOME/.local/state/dev-workflow`・`$HOME/.cache/dev-workflow`)の直下を、候補の中を開かずに数える。上限は4096件(`entry-limit`)と128候補(`candidate-limit`)、全体5秒(`time-limit`)。
  - 印(`owner-<guard-の後>`)は、通常ファイル・候補と同じuid・64KiB以下のときだけ `O_NOFOLLOW` で開く。印の形式(13キーが1回ずつ・`version` は1・番号は十進など)は、旧 `implement-guard.sh` を正本として同じに検査する。
  - 結果は正準JSON(`sort_keys`・`ensure_ascii`・空白なし)と改行を1回出す。終了値は0・10・11・2・20。`list_sha256` と `identity_sha256` は混ぜない。
  - Gitを起動しない。`GIT_DIR`・`GIT_WORK_TREE`・`GIT_COMMON_DIR` が非空なら決められないとする。
- `implementation-git`(`prepare`・`run` の5操作 `status`・`diff`・`log`・`show`・`ls-files`)
  - 全引数が厳密なUTF-8でNULを含まないことを確かめてから、Python 3.10のargparseと同じ解析をする。helpは各階層の全文と折返しまで同じにする。
  - 事前検査は、兄弟の `diff-snapshot.sh` に当たるスクリプトを `bash <script> --cwd <cwd> --precheck` で起動する(標準入力null・120秒)。Rust版の事前検査への切替えはD3で行う。
  - Gitは `git -C <cwd> <SAFE_GIT> …` を標準入力null・30秒で起動する。子の環境は旧版の `clean_env` と同じ順の辞書にし、`GIT_NO_LAZY_FETCH=1`・`GIT_OPTIONAL_LOCKS=0`・`GIT_TERMINAL_PROMPT=0` を足す。
  - 5操作のargvは旧版の字面と同じ。revisionは `rev-parse --verify --end-of-options <値>^{commit}` で40桁か64桁へ解決する。
  - 最上位の例外は、`OSError`・`ValueError`・`UnicodeError`・`RuntimeError` なら `ERROR [runtime] 実行に失敗: <例外の文>` と終了20、ほかは呼出履歴と終了1にする。

#### 利用者・管理担当の決定とその当て方

R4Gの設計は、2026-11-11 22:31までの決定で確定した(それまでは、設計の中で判断待ちにしていた)。その後の決定(22:38・23:19・00:28・00:35・00:42・02:41・06:58・08:55・09:58・12:59・14:24)は、実装の途中で当てた。決定の原文は、Rust移行の管理担当の記録(`rust-decision-*.txt`)にある。
比較器は、この一覧を `native/ci/r4g_fixtures/decided-differences.json` に持つ(決定20件と、比較の前提の外9件。ここに無い差は不合格にする)。
どれも、Rust移行のすべてのコマンドに当てる決定である。ほかの差へは広げない。広げる必要があれば止まって聞く。

| 決定(日時・決めた人) | 内容 | R4Gでの当て方 |
|---|---|---|
| 文字コード(2026-11-11 22:24・利用者) | 文字コードの設定だけによる差は、UTF-8と `surrogateescape`(UTF-8として読めないバイトを特別な文字に置いて、元へ戻せるようにする方式)に固定する。標準エラーの `backslashreplace` と生バイトは保つ | pending・implementation-gitの入出力をこの固定で作る。旧Pythonの地域設定の強制が足す `LC_CTYPE=C.UTF-8` は、環境変数だけで決まる場合は再現し、入っているlocaleで変わる場合だけ、ケースごとの固定期待に記録する(22:31の回答) |
| 旧bashの実行環境(2026-11-11 22:31・利用者) | 外部コマンドは旧版と同じ引数と環境で起動し、診断は翻訳まで一致させる。bash自身の行は `LC_ALL=C` の英語に固定する。`BASH_ENV`・`BASH_FUNC_<名>%%`・`SHELLOPTS`・`BASHOPTS`・`POSIXLY_CORRECT` の効果は再現しない。子の環境は値の集合を合わせ、並びは比べない | reviews-dirに当てる。比較では、この5つを旧版の環境から除く |
| 旧Pythonの起動の環境変数(2026-11-11 22:31・利用者) | `PYTHONUNBUFFERED` と `PYTHONINTMAXSTRDIGITS` は旧版どおり再現する。`PYTHONPATH`・`sitecustomize`・利用者のsite・`PYTHONHOME`・`PYTHONPROFILEIMPORTTIME`・`PYTHONVERBOSE`・`PYTHONINSPECT`・`PYTHONWARNINGS`・`PYTHONMALLOC`・`PYTHONDEVMODE`・`PYTHONFAULTHANDLER`・`PYTHONTRACEMALLOC`・argparseの翻訳ファイルは再現しない | pending・implementation-gitに当てる。再現しない名前は、比較の環境から外す(比較器が外した名前を1行出す) |
| 実行ごとに変わる出力(2026-11-11 22:31・利用者) | 安定した部分だけを比べる。`SIGINT` での中断は、信号で終わること・終了値・最後の行 `KeyboardInterrupt`・それまでの標準出力・子を残さないことだけを比べる。時間切れの文の残り時間の小数は、表記の形と、0より大きく期限以下であることだけを検査する。5秒の上限は実時間で確かめ、出力の比較は検査専用の注入で同じ時刻を与える。`/proc/self`・`/dev/fd` など自分自身を指すパスは前提の外 | pendingの時計は、検査入口の `--r4g-clock` で旧版の包みと同じ値を与える。本物の単調時計でも、確認点を決めて止めた上で同じ位置の `time-limit` になることを確かめる |
| 実行環境のパスの固定名(2026-11-11 17:58・21:35に拡張・利用者) | 旧スクリプト自身のパス・呼出名・旧版を動かすPythonの標準ライブラリなどの導入先のパスは、固定のファイル名にしてよい。利用者が渡したパスなどへは広げない | 呼出履歴の所在地の欄だけを、位置と出現数を確かめてから固定名へ対応づける |
| 起動の失敗の `Current thread`(2026-11-11 17:45・利用者) | 旧Pythonが起動の時点で落ちる診断の `Current thread` の値は、位置と形式だけを検査する | 標準入出力がディレクトリの起動で当てる |
| 標準ライブラリの行番号と途中までの書き込み(2026-11-11 22:26・22:38の追加・利用者) | 標準ライブラリの行番号は、本家のCPython 3.10.11の値に合わせる。本家と違うPython(配布元の修正が入ったUbuntuのPythonなど)とは、その診断を比べない。比べたときは失敗にし、成功やskipにしない。書き込みが途中のバイト数までしか通らない条件では、所在地を固定名に置き換えた故障なしの旧版の出力を、同じバイト数で切ったものをRustの期待にする。置き換えた書き込みが切れないときは、故障なしの旧版の結果に合わせる(故障ありの旧版との終了値の差、例えば120と1は認める) | `check_r4g.py` が、旧版を動かすPythonの版が3.10.11であることと、標準ライブラリ20ファイルのSHA-256(`cpython-3.10.11-stdlib.json`)が本家のソース配布物の値と一致することを確かめ、違えば失敗で止まる |
| 外部コマンド(2026-11-11 23:19・利用者) | Rustの中で同じ結果を作れる道具は起動しない。ただしR4Gは、設計済みなので例外とし、22:31の決定のまま外部コマンドを旧版と同じに起動してよい(reviews-dirは呼ばれる回数が少ない)。道具がPATHに無い・GNUでない・壊れているときの差は認める | reviews-dirだけ旧版と同じ外部コマンドを起動する。pendingは子を起動しない。implementation-gitの子は旧 `subprocess.run` と同じに起動する(`git` と、事前検査の `bash`) |
| 書き込みの途中の失敗・記憶域・22:31の一覧に無いPythonの環境変数(2026-11-12 00:28・利用者。R4E #482のAを全コマンドへ) | 書き込みの途中の失敗は、位置が実装で変わる場合に限り、安定した部分を比べる。記憶域の不足は前提の外。22:31の一覧に無い旧Pythonの環境変数(`PYTHONMALLOCSTATS`・`PYTHONPLATLIBDIR`・`PYTHONWARNDEFAULTENCODING`・`PYTHONPYCACHEPREFIX`・`PYTHONEXECUTABLE` など)も再現せず、前提の外にする。`PYTHONOPTIMIZE` と不正な `PYTHONHASHSEED` は再現する | R4Gは書き込みの位置を旧版と同じにするので、この決定で当てるケースは0件(全バイトで比べる) |
| 中間の書き込み・道具の版・setlocaleの警告(2026-11-12 00:35・利用者。S3D #472のAを全コマンドへ) | 旧版が一時ディレクトリへ中間のファイルを書く所の故障(一時領域が尽きた・書き込みの上限)で旧版が止まる差は認める。Rustがファイルへ書く所の失敗は旧版に合わせる。bashの実行の失敗の扱いやRustが作る失敗の文面と `SHLVL` などの基準は、CIのUbuntu 24.04の版(bash 5.2.21・coreutils 9.4・findutils 4.9.0・sed 4.9)に固定する。ほかの版との差は認める。入っていないlocaleの指定で出る `setlocale` の警告は、Rustも同じ英語の警告を出す | 比較器が道具の版を確かめ、基準と違う機械ではreviews-dirの比較を失敗にする(Macで同じ版を用意できなければ未実施と記録する)。bash 5.2.21の規則に合わせると、解釈系の無い `#!` の実行の失敗は127になる(5.1・5.3は126)。Macで旧版の前提(bash 4.0以上・大文字と小文字を区別するファイルシステム)が無い組は、名前と理由つきで未実施と記録する(合格に数えない。基準の機械のLinuxで前提が欠ければ失敗)。その機械のbashと比べる単体テストは、bashが5.2.21のときだけ比べる |
| 旧版の処理系の資源の上限(2026-11-12 00:42・管理担当が利用者の委任で決めた) | `RLIMIT_AS`・`RLIMIT_NOFILE`・`RLIMIT_CPU`・`RLIMIT_STACK`・メモリ不足での起動の失敗など、旧版の処理系の資源の使い方で失敗する境目が決まる条件は前提の外にする。`RLIMIT_FSIZE` などの書き込みの故障は含めない | 比較器はこれらを設定せず、受け継いだ値を1行記録する |
| OSが足す子の環境(2026-11-12 02:41・管理担当が利用者の委任で決めた) | 旧版の処理系やOSの部品が子の環境へ自分で足す値(例: Macの旧Pythonの `__CF_USER_TEXT_ENCODING`)は再現しない。比較では、その変数だけを子の環境の比較から外し、値と有無を記録する | implementation-gitとreviews-dirの子の環境の比較に当てる。比較器(`check_r4g.py` の `runtime_added`)は、子の環境の `__CF_USER_TEXT_ENCODING` を、位置を問わず外し、値と有無を記録する(数も位置も確かめない)。`platform` の単体テスト `python_environ_keeps_the_first_value_and_the_insertion_order`(比較器の自己検査ではない)は、旧Pythonの `os.environ` に、Macではちょうど1つ・Linuxでは0個あることを確かめてから、その1組だけを除く(位置は問わない) |
| 順序と時刻とプロセス番号(2026-11-12 06:58・管理担当が利用者の委任で決めた) | 競り合いで結果が変わる場面は、順序を決めた流し方では全部を比べ、決めない流し方では、残るかどうかの一致は求めず、残りうる物の範囲・ほかの出力・終了値を比べて、残った回数を旧版とRustの両方で記録する。実行の時刻で変わる環境変数(`EPOCHSECONDS`・`EPOCHREALTIME`)は、その値の欄だけ、表記の形と、実行の始めから終わりの間にあることを検査する。bashが子の信号での終わりを知らせる行のpidは、番号を伏せて全文を比べ、伏せた番号の並びが、記録した子の番号の並びと等しいことを検査する | reviews-dirの信号の比較に当てる。これで未決は0件になった。比較器は、未決が残れば最終の合格を失敗にする(`--allow-undecided` を付けたときだけ記録して通す) |
| 閉じた標準fdと書き出しの失敗の文(2026-11-12 08:55・管理担当が利用者の委任で決めた。S3I-A #474から。全コマンド) | 起動時に閉じたfd 0〜2は、Rustの標準の初期化(閉じた0〜2を `/dev/null` で開き直す)のまま使い、旧版との差を認める。製品の入口(`main.rs`)は変えない。書き出しの失敗の文の `encoding='…'` はutf-8にする。`OSError` の2行目のerrnoの文(`strerror`)は、基準の機械の表をRustが持って出す(LinuxはCIのUbuntu 24.04のglibc、MacはCIのmacOS)。表に無いerrnoの差は認めて記録する。待たずに書くpipeの `EAGAIN` と起動の途中の信号は、安定した部分だけを比べる。bashのERRの行番号は旧版と同じにする(差は認めない) | fd 0〜2の起動前の状態は記録せず、閉じたfdの旧版の挙動(`sys.stdout` が無い状態など)は再現しない。閉じたfdのケース(決定名 `rust-std-fd-reopen`)の期待は、閉じたfdを `/dev/null`(読み書き)にして流した旧版の結果とし、全部を比べる。`strerror` の表(決定名 `strerror-table`)は、Linuxは容器のglibc 2.39で作った0〜133の表、MacはAppleのLibcの表である。比較のケースで表に無いerrnoが出るものは、今は無い |
| bashの動きを変えるほかの環境変数(2026-11-12 09:58・管理担当が利用者の委任で決めた。S3I-A #474から。全コマンド) | `FUNCNEST`・`GLOBIGNORE`・`EXECIGNORE`・範囲の中の `BASH_COMPAT`・`TMOUT` など、bashが環境から読んで動きを変える変数も、`BASH_ENV` などと同じく効果を再現せず、比較の入力に使わない。対象の一覧は、bash 5.2.21の `variables.c` から作り、比較器に固定する。起動時の警告と子の環境へ渡る値は再現する | 比較器の `BASH_BEHAVIOR_ENV`(`BASH_LOADABLES_PATH`・`CHILD_MAX`・`EXECIGNORE`・`FUNCNEST`・`GLOBIGNORE`・`POSIX_PEDANTIC`・`PS4`・`TIMEFORMAT`・`TMOUT`・`TZ`)と範囲の中の `BASH_COMPAT` を、比較の環境から除く。前提の外の項目は `bash-behavior-env`。Rustは元からこれらの効果を再現しない |
| 呼出元がexportした名前をスクリプトが代入したとき(2026-11-12 14:24・管理担当が利用者の委任で決めた。S3I-A #474から。全コマンド) | 呼出元の環境に旧スクリプトの内部の変数と同じ名前があり、旧bashがその名前を `exec` の時点の値で子へ渡す場合、値をRustで作れるものは再現する。値が旧版の置き場所や旧版が探す処理系の場所で決まるものは再現せず、受け継いだ値をそのまま子へ渡す。その名前だけを子の環境の比較から外し、旧版とRustの値と有無を記録する | reviews-dirで17個(`GIT_PRE`・`TMP`・`ec`・`code`・`reason`・`d`・`SHA_CMD`・`SUB`・`ROOT`・`TOP`・`LIST`・`REVIEWS`・`NAME`・`PUBLISH`・`rc`・`SHA`・`NL`)を再現する。`GIT_PRE` は配列にするので子の環境から消える。比較器は20組で比べ、`REVIEWS_SCRIPT_NAMES` がスクリプトの全代入と一致することを自己検査する。pendingとimplementation-gitは環境を書き換えないので対象外 |

比較の前提の外にした9件は、`decided-differences.json` の `outside_premises` にある(`bash-startup-env`・`python-startup-env`・`self-referring-paths`・`broken-tools`・`intermediate-write-failure`・`memory-exhaustion`・`python-startup-env-more`・`resource-limits`・`bash-behavior-env`)。

- 実時間の境界(120秒・30秒・5秒)は、Linux x86_64の容器で1回ずつ実測した。容器の全体の各回(記録のあるすべての回)で、Gitの30秒は旧版30.0〜30.1秒・Rust 30.0〜30.1秒、事前検査の120秒は旧版120.0〜120.2秒・Rust 120.1秒だった。pendingの5秒は、本物の単調時計で止めた確認点から同じ位置の `time-limit` になった。

#### 管理担当の判断(旧版との差ではなく、設計の記述の読み替え)

1. 完了条件5(読取りでindexや状態を更新しない)は、「statの揃った状態」で確かめる。
   - 旧版の `run diff` は、中身が同じでstatだけが違うファイルがあると、Gitの自動の取り直しで `.git/index` を書き直す。`GIT_OPTIONAL_LOCKS=0` でも書く(`diff`・`diff HEAD`・`diff --stat`。`status`・`show`・`log`・`ls-files` は書かない)。
   - Rustも旧版と同じに動く。設計の「読取りでindexや状態を更新しない」は、この自動の取り直しを除いた意味で読む。
   - 旧版にも `-c diff.autoRefreshIndex=false` を足すかは、旧版の動作を変える話なので、このIssueの範囲の外とする。
2. 壊れた道具(2026-11-11 23:19の決定)をR4Gに当てる範囲は、旧bashが実行形式でない文字のファイル(shebangの無いもの)をスクリプトとして実行する経路だけに限る。Rustで再現できない経路だからである。
   - PATHに無い道具・実行権の無いファイル・解釈系の無い `#!`・2進・ディレクトリは、bash 5.2.21の規則で再現して比べる。Rustは、shebangの無い文字のファイルの経路を起動の失敗(126)にする。
3. 旧bashの `SIGCHLD` の性質は、再現しない事実として記録する(決定の一覧には載せない)。
   - 旧bashは、`SIGCHLD` の関数(`SA_RESTART`)の中で受けた終わらせる信号の処理が、読んでいるpipeが閉じるまで遅れる。Rustはこれを再現しない。
   - 順序を決めた比較では、前提(処理していない `SIGCHLD` が無く、待つ呼出しの中で眠っていること)で避ける。順序を決めない流し方で出力や終了値に差が出たら不合格になる。一時ファイルが残るかどうかの差は、06:58の決定の範囲である。

#### CIの形(2026-11-12 12:59の決定)

- 12:59の決定(管理担当が利用者の委任で決めた。R4E #482の知らせから): 新しいコマンドの比較は、`build` と `verify-universal` に入れず、コマンドごとの新しい必須ジョブで流す。既存のジョブの上限は、理由と実測なしに上げない。ジョブを足すときは、`check_workflow.py` の許す形と必須の数え方も同じPRで直す。理由は、`build` の上限の余裕が小さく、担当が並行して比較を足すと越えるためである。
- R4Gでは、`build` に残すのは `r4g_contract` のビルド(配布でないtarへ入れる)と、exampleの単体検査だけにした(#603 の後は、単体検査は `quality` が流す)。`build`(60分)と `verify-universal`(30分)の上限は、mainのままである。
- 比較は2つのジョブで流す。
  - `r4g`: `build` の後に4機種で、`build` のtarを受け取り、2回のビルドの `r4g_contract` のそれぞれで `check_r4g.py` を流す。上限60分。#516 の後は、2本が同じことを `cmp` で確かめてから、1本目だけで流す(上限は変えない)。
  - `r4g-universal`: `combine` の後にMac 2機種で、署名後の `r4g_contract` を流す。上限30分。
  - `distribution` は、この2つを待つ。落ちたら配布のtarを作らない。
- `check_workflow.py` は、必須のジョブ(`REQUIRED_NATIVE_JOBS`)と、2つのジョブの工程と機種(`R4G_JOBS`)を確かめる。上限の根拠と見込みは [native/ci/README.md](../native/ci/README.md) にある。CIでの実測は未記録である。

#### 比較器の数え方(流し直しと範囲だけの確認)

- 0.05秒の期限の組は、次の2つのどちらかに当たるときに限り、流し直す。上限は20回で、回数を観測に残す。流し直しは、最後に全部の一致を求める。
  - 旧版と結果が同じで、違いが「期限の来た子の起動の記録が末尾に1行あるか」だけのとき(`timeout_record_difference`)。途中の行・2行・欠けた行・ほかの子の記録・中身の違いは、直ちに不合格にする。原因は、記録の代用品が期限より前に記録を書けたかが、負荷で変わるためである。
  - 両方が終了コード20・同じ標準出力で、標準エラーの時間切れの文が1つずつあり、期限の来た工程だけが違うとき(`timeout_stage_difference`)。原因は、どの子で0.05秒の期限が来るかが、負荷で変わるためである。
- 順序を決めない、コマンド置換の群への信号は、06:58の決定(`race-unordered-outcome`)で、残るかどうかの一致を求めず、範囲だけを確かめて回数を記録する(ケース `reviews-dir/comsub-group-race`)。

#### 起動前の状態の記録のマクロ

- Rustの標準ライブラリは、`main` の前に、閉じたfd 0〜2を `/dev/null` で開き、`SIGPIPE` を無視へ変える。旧PythonとBashは `SIGPIPE` を変えないので、旧版と比べるには、変える前の信号の扱いが要る。
- 閉じたfd 0〜2は、標準ライブラリの初期化のとおり `/dev/null` で開いたまま使う(2026-11-12 08:55の決定。旧版との差を認める)。fdの起動前の状態は記録しない。記録するのは、継いだ `SIGPIPE` と、信号ごとの起動前の扱いである。
- `platform` の `r4g_record_startup_state!` を展開した実行ファイルだけが、ローダーが `main` より前に呼ぶ初期化の表(Linuxは `.init_array`、Macは `__DATA,__mod_init_func`)へ記録の関数を載せる。展開してよいのは、検査専用入口 `r4g_contract` の1か所と、`platform` の `startup.rs` の単体テストだけである。
- 製品の実行ファイル `dev-workflow` は、このマクロを展開しない。製品の動作は変わらない。
  - 単位1の確かめ(2026-11-12): 製品のmusl releaseの `.init_array` は、基準も `r4g` ありも8バイトで同じ。製品のバイト列は、`libc` の宣言だけを足した版と比べて、差は `.note.gnu.build-id` だけ。72通りの起動の比較も、すべて同じだった。
  - 942a4deの上でも、同じ確かめ(8 / 8バイト・72通り全部同じ)を繰り返した。
- R4G が足した自作の `unsafe`(Rustの安全検査を外す書き方)は、`native/crates/platform/src/r4g/` の3つのファイル(`startup.rs`・`fs.rs`・`process.rs`)の中だけに置く。`platform` の公開関数は、安全な関数に限る。
  - 例外は、公開する `unsafe` 関数 `record_before_std`(`#[doc(hidden)]`。main の前に、展開した側の `static` から呼ぶ形でだけ使う)と、マクロを展開した側(検査専用入口と上の単体テスト)に生まれる `#[unsafe(link_section)]` の `static` である。マクロは外部のcrateのものなので、展開した側の `#![forbid(unsafe_code)]` には当たらない。`scripts/test_native_r4g.py` が、検査入口の先頭が `#![forbid(unsafe_code)]` であることと、`cli` 側の専用モジュールに `unsafe`・`link_section`・`no_mangle`・`export_name` の字面が無いことを、静的に確かめる。
  - ほかの自作crate(`cli`・`core`)は `#![forbid(unsafe_code)]` のままである。
- 依存は、R4Rの `libc 0.2.191` の宣言をそのまま使う(`default-features` は変えない)。Rustの依存とcrateの共有ファイル(`Cargo.toml`・`Cargo.lock`・`lib.rs`)へのR4Gの差分は、`native/crates/platform/src/lib.rs` の `pub mod r4g;` の1行だけである。CIの定義と補助(`native/ci/`・`.github/workflows/native.yml`)は、別に直した。

APIは [native/README.md](../native/README.md#保護記録の探索reviewsの配置内蔵のgit読取りr4g)、検査手順と手元の実測は [testing.md](testing.md#r4gの比較)に記す。

### implement-guardのGitを呼ばない3コマンドと記録の読み取り(S3I-A)

[Issue #474](https://github.com/Yuki-Maeda-valour/workflow/issues/474)で、`plugins/dev-workflow/skills/do-task/scripts/implement-guard.sh`(以下「旧版」。sha256 `3f31dad7cf30390ade65d3490476dfe65b0568cb9b891b50508483756911b4e9`)のうち、Gitを呼ばない部分を開発用Rustソースへ移した(commit `c4ded694`)。
開発中で、配る実行物に入っていない。製品CLIの登録表・help・既存の呼出元(do-task の SKILL.md と references・`implement-agent.sh`・`diagnostic-state.py`)は変えていない。
`take` の本体は S3I-B #475 で移した([次の節](#implement-guardのtakes3i-b))。`config-check` の全部と、`compare` のGitを呼ぶ前の照合は、S3I-C #476 で移した([S3I-Cの節](#implement-guardのconfig-checkとcompareの照合s3i-c))。`compare` の取り直しと判定は、S3I-C2 #579 で移した([S3I-C2の節](#implement-guardのcompareの取り直しと判定s3i-c2))。

- 移したのは、`taskmd-diff`・`restore-taskmd`・`cleanup` の3つのサブコマンドと、全6サブコマンドの使い方・引数の検査・保護領域の確かめ・記録の読み取りである。
- 検査専用入口 `implement_guard_contract`(cargoのexample)だけが呼ぶ。
- S3I-Aの部分では、Rustは道具を起動しない。起動するのは、本文の復元のGNU `cp` だけである(2026-11-11 23:19・2026-11-12 02:54の決定)。旧版が起動する `stat`・`sha256sum`・`realpath`・`cmp`・`sed`・`rm`・`find`・`grep`・`mktemp` などの結果と、旧版の地点で出る道具の文(`LC_ALL=C` の英語)を、Rustが作る。

#### 維持する契約

- 使い方: 旧版の2〜202行(18733バイト)と同じ文を出す。
  - `-h`・`--help` は、使い方を stderr へ出して終了値0である(旧版の `usage()` は `>&2` で常に stderr へ出す)。
  - 引数の誤りは、`ERROR [usage] …` の行と使い方を stderr へ出して終了値2である。
  - 使い方を出す `sed` の終わり方(終了値4・141・153)も合わせる。
- 保護領域の確かめ: `--state` が保護領域の候補(`XDG_STATE_HOME`・`HOME/.local/state`・`HOME/.cache` の下の `dev-workflow`)の下の `guard-*` か、`/tmp`・`TMPDIR` の下でないか、mode 700か、`manifest.tsv` と `snapshot` のダイジェストが引数と同じかを、旧版の順に確かめる。
  - パスの解決は、`cd -P`・`pwd -P`・GNU `realpath` 9.4・bashの `command -v` の規則で行う。値がちょうど `-` のときは、bashの `cd -` と同じく、起動時にフォルダだった `OLDPWD` へ移る。
- 記録の読み取り: `4-meta.txt`・`taskmd.txt` を、bashの `while IFS=$'\t' read -r` と同じに読む(NULを落とす・改行で終わらない最後の行は読まない)。引用した値は、旧版の `cunquote` の `printf -v` を基準の容器で測った表(13692行)と同じに戻す。
- bashの実行時の再現:
  - 起動時の警告は、`SHLVL`・`BASH_XTRACEFD`・`BASH_COMPAT`・setlocale の順に、旧版と同じ文を出す。setlocaleの判定は、Linuxはglibcの規則(`LOCPATH`・locale-archive・`locale.alias`)を読み、Macは `newlocale` で行う。
  - `ERR` の罠の行(`ERROR [internal] 予期しない失敗(終了コード $ec・行 $LINENO)`)は、旧版の同じ失敗の場所の行番号を出す。失敗の場所と行番号の表は `native/crates/cli/src/commands/implement_guard/sites.rs` にある。
  - 組み込みの `echo`・`printf` の書き込みの失敗は、`implement-guard.sh: line <行>: <命令>: write error: <strerror>` と、その後の `ERR` の罠(終了値20。stderrの失敗は終了値1)にする。glibc 2.39 の行ごとの溜め方(4096バイト・`vfprintf` の128バイト)も合わせる。
  - TERM・INT・HUP の罠は、bashと同じ命令の区切り(組み込みの命令の後と、旧版が前面の道具を起動する所の後)で確かめる。`EXIT` の罠の `rm -rf -- "$WORK"` の後でも確かめる(受けていれば終了値20)。
  - 閉じたパイプ(`SIGPIPE` が既定)と `RLIMIT_FSIZE` を超える書き込み(`SIGXFSZ`)では、`EXIT` の罠(`WORK` を消す)を走らせてから、その信号で終わる。
  - `rm -rf` は、GNU rm 9.4 の fts(GNU rm が使うフォルダ走査の部品)と同じ辿り方をする。
    - フォルダは、親の fd(開いたファイルの番号)から開く。
    - 開くときはリンクを辿らない(`O_NOFOLLOW|O_DIRECTORY`。リンクとフォルダでない物は開けない)。
    - 開いたフォルダが、先に調べた device と inode(ファイルを見分ける2つの番号)と同じかを照らしてから辿る。
    - 消す順と出る文は、旧版と同じである。
- 子の環境(本文の復元の cp の子): bashの取り込みと書き出しの規則(名前の無い項目を落とす・同じ名前は後ろ・`SHLVL`・`PWD`・`OLDPWD`・`IFS`・`LINENO` などの決め直し)を再現する。旧版が export する `LC_ALL=C`・`GIT_NO_LAZY_FETCH=1`・`GIT_OPTIONAL_LOCKS=0` も渡す。
  - 呼出元が旧スクリプトの変数と同じ名前を export していたとき、94個(固定の値の `SP_BASE=implement-guard.sh` を含む)は旧版と同じ値を渡す(2026-11-12 14:24の追加の決定4)。
  - `CAP`・`RP`・`SP_DIR`・`helper`・`helper_dir`・`python_path` の6個は、値が旧版の置き場所か `python3` の場所で決まるので再現しない。Rustは受け継いだ値をそのまま渡し、受け継いでいなければ渡さない(同じ決定)。
- `restore-taskmd` の exec の時点: TERM・INT・HUP を起動時の扱いへ戻す。`SIGCHLD` の扱い(既定か無視)は引き継いだまま保ち、止め(mask。信号を一時的に止める設定)は `SIGCHLD` だけを外す。その後は、R4Rの部品を同じプロセスで呼ぶ(下の「R4Rの部品の使い方」)。

#### 当てた決定と認めた差

設計(Issue #474)の「旧版との差と、決定の当て方」の表の行だけを当てた。表に無い差は認めていない。下は主な行で、表の全部ではない(全部は Issue #474 の表にある)。

- 起動時に閉じた標準の fd(0〜2)(2026-11-12 08:55): Rustの標準の実行時の初期化(閉じた0〜2を `/dev/null` で開き直す)をそのまま使い、旧版との差を認める。比較器は、閉じた起動の旧版とRustの結果を、それぞれの固定期待(32件)と照らす。互いには比べない。
- 書き出しの失敗の文(08:55): errno の文は、Linuxは基準の容器のglibc 2.39から生成のスクリプトで作った全番号の表、Macは libSystem の `strerror_r` をその場で呼ぶ。Pythonの例外の型は CPython 3.10 の対応表に合わせる。
- 実行ごとに変わる出力(2026-11-11 22:31・22:35)と、順序を決めない流し方(2026-11-12 06:58):
  - 旧版の `printf` の `%(` の誤りの文の1文字(書式の後ろのメモリを読む)だけを伏せて比べる。
  - 旧版どうしでも、罠の時点が揺れる地点がある。
    - 規則の2通りは、罠が道具の直後に動いた結果と、次の組み込みの命令の後に動いた結果である。
    - Rustに許すのは、規則の2通りのうち、旧版の測定で実際に出たものだけである。
    - Rustは道具の直後の結果を出す。それが旧版で出たことを、単体テストが確かめる。
  - 旧版の測定の照らし(`--check`)は、2つを確かめる。
    - 揺れない地点の固定期待の結果が、今の測定にも出ること。
    - Rustの結果が、今の測定にも出ること。
  - 固定期待で見ていない結果は、記録に出し、失敗にしない。管理担当が、22:35・06:58の決定と決定の表の範囲と判断した。
  - 規則の外の遅い罠(罠が最後の `printf` の後に動く)は旧版だけに出る。Rustには許さない。起きる仕組みは未確認である。
- 比較の入力に使わない環境変数(2026-11-12 09:58の追加の決定3): `BASH_ENV`・`SHELLOPTS`・`FUNCNEST`・`GLOBIGNORE`・`BASH_ARGV0` など15個と、`BASH_FUNC_`・`LD_`・`MALLOC_`(Macは `DYLD_` も)で始まる名前は、効果を再現せず、比較の入力に使わない。一覧は `native/ci/implement_guard_fixtures/excluded_env.json` に固定した。
- 決定D5と中間の書き込みの故障(00:35): Rustは `python3` と `restore-taskmd.py` を探さない。旧版がその条件で `runtime-unavailable` になる差を認める。`taskmd-diff` の `before.norm`・`after.norm` はRustの中で値として持つ。
- 子の環境に処理系が足す値(02:41): Macの旧Pythonが cp の子に足す `__CF_USER_TEXT_ENCODING` の扱いは、R4Rと同じ決定である。S3I-Aの比較器は、Macでは restore-taskmd の停止の件だけを比べ、cp の子の環境を比べない。
- 旧版の実行環境のパス(2026-11-11 17:58・21:35・22:26・22:38): bashの文の先頭のスクリプトの呼出名は固定名 `implement-guard.sh`、bashの起動時の警告の先頭は固定名 `bash`、旧helperの呼出履歴のファイル名は固定名 `restore-taskmd.py` にする。比較器は既知の欄だけを対応づけ、残りをバイト単位で比べる。途中で切れる出力は、22:26・22:38の3つの場合に分ける。
- bashが子に渡す `BASH_VERSION`(2026-11-12 00:35): 呼出元がこれを export した起動で、Rustは基準の版の値 `5.2.21(1)-release` を渡す。ほかの版のbashとの差は認める。
- 外部の道具(2026-11-11 23:19・2026-11-12 02:54): 道具がPATHに無い・GNUでない・壊れているときの差は認める(S3I-Aの3コマンドでは、Rustは cp のほかの道具を起動しない。`take` が起動する道具は次の節)。
- 記憶域の不足と処理系の資源の上限(2026-11-12 00:28・00:42): 比較の前提の外とする。
- 詰めたFIFOの段の、書き込みの止まりの確かめ方(2026-11-19 03:44。管理担当の判断。出典は Issue #474 の `## 追加修正記録`): 旧版との差ではなく、比較の確かめ方(Task 4.1)の読み替えである。Issue の決定の表と Task 4.1 の本文は変えていない。
  - Linuxで送る前に確かめる `/proc/<pid>/wchan` の値は、`pipe_write` に加えて `anon_pipe_write`・`fifo_pipe_write` も受ける。コンパイラが付ける `.` から後ろの接尾辞は落として比べる。新しいカーネルでは、パイプへの書き込みの待ちがこれらの名前で出る見込みのためである(推測)。
  - 状態が待ち(`S`)であること・その機械の write の番号・fd が詰めたFIFOを指すことも合わせて確かめる。パイプへの書き込みで止まったことを確かめる意図は変えない。
  - 段の始めに1回試し、見分けられなければ問題(失敗)にして段を終える(Task 4.1 と2026-11-12 00:35の決定のとおり、未実施で合格にしない)。write の番号を持たないLinux(x86_64・aarch64 のほか。CIに無い機械)と、Linuxでない機械だけは、未実施と記録する。

#### R4Rで比べなかった4件の結果

[R4Rの節](#r4rでは比べずs3i-a-474で決めること)の4件は、次のように扱った。

1. 起動時に閉じた標準の fd とフォルダの標準の fd: 閉じた fd は08:55の決定で差を認め、固定期待で照らす(上)。stdout か stderr がフォルダのときは、旧helperの `Fatal Python error` と同じ形を出す(2026-11-11 17:45の決定)。比較器の restore-taskmd の群で比べる。
2. 読み込めない地域設定の名前と `LC_CTYPE`: 旧版は `LC_ALL=C` を export してから旧helperを起動するので、PythonのPEP 538 の書き換え(C の地域設定のときに `LC_CTYPE` を UTF-8 の名前へ変える動き)は起きない(08:55の決定の表の行)。比較器は、`LANG`・`LC_CTYPE`・`LC_ALL` を変えた起動で、cp の子の環境が旧版と同じことを確かめる。
3. 書き出しの失敗の文:
   - 1行目は、旧版が `LC_ALL=C` で旧helperを起動するので、地域設定で変わらない(2026-11-11 22:24・2026-11-12 08:55。`encoding='utf-8'` は R4R のまま)。
   - 2行目の errno の文は、生成した全番号の表(Linux)と libSystem(Mac)で出す(08:55)。
   - 待たずに書く設定のパイプの `EAGAIN` は「安定した部分だけを比べる」(22:35)と決めた。比較器のケースには入れていない。
4. 引数の誤りの応答を書く間の SIGINT: 旧helperが応答を書く間は TERM・INT・HUP を止め、止めを戻した所で `KeyboardInterrupt` になる。Rustも同じ所で `KeyboardInterrupt` の2行を出して SIGINT で終わる。比較器は、詰めたFIFO(読み手が読まない名前付きのパイプ)で止めて送り、信号で終わること・終了値・最後の行・それまでの出力を比べる(08:55・22:35)。Pythonの起動の途中に届いた信号は、比較器のケースに入れていない。

#### R4Rの部品の使い方

- 呼ぶのは `restore_taskmd` の公開関数だけで、順は `examples/r4r_contract.rs` と同じである。引数は、旧版が旧helperへ渡す argv と同じ並びをバイト列で組む。
- exec の時点に当たる所で、(1) 罠を戻し `SIGCHLD` の止めだけを外す、(2) プロセスの環境を子の環境に置き換える、(3) `SIGPIPE` を無視にして `restore_taskmd::start()` を呼ぶ、(4) 引き継いだ SIGINT が既定のときだけ `KeyboardInterrupt` の再現を置く、(5) stdout か stderr がフォルダなら `Fatal Python error` で終了値1、の順に行う。
- R4Rの中身(`operation.rs`・`child.rs`・`args.rs`・`realpath.rs`)は変えていない。変えたのは、errno の文の表(新しい `restore_taskmd/errno_text.rs` と生成物の `errno_glibc.rs`)と、Macの `strerror_text`(`platform/src/restore_taskmd.rs`)だけである。

```text
旧版(bash implement-guard.sh <サブコマンド> …) ─┐
                                              ├─ 同じパスの配置・同じ argv・同じ環境 → 終了値・stdout・stderr・記録・印・タスク本文・cp の子の環境・偽の git の起動を比べる
implement_guard_contract <サブコマンド> … ──────┘
```

APIは [native/README.md](../native/README.md#implement-guardのgitを呼ばない3コマンドs3i-a)、比較の手順と件数は [testing.md](testing.md#s3i-aの比較)に記す。

### implement-guardのtake(S3I-B)

[Issue #475](https://github.com/Yuki-Maeda-valour/workflow/issues/475)で、`implement-guard.sh`(以下「旧版」。sha256はS3I-Aと同じ)の `take` の本体を開発用Rustソースへ移した。`take` は、実装を任せる前のリポジトリの状態を、保護領域に記録するサブコマンドである。
この単位では、製品CLIの登録表・help・既存の呼出元・配布物・プラグインの版を変えなかった。D3(#626)で製品の`implement-guard`として登録し、配る([D3の節](#diff-snapshotとimplement-guardの配布d3))。
`config-check` の全部と、`compare` のGitを呼ぶ前の照合は、S3I-C #476 で移した([次の節](#implement-guardのconfig-checkとcompareの照合s3i-c))。

- 検査専用入口は、S3I-Aと同じ `implement_guard_contract` である。
- 記録のファイル・所属の印(どのリポジトリの記録かを示すファイル)・stdout・stderr・終了値を、旧版と同じにした。
- Rustが起動するのは、gitと、退避(元のファイルを記録の中へコピーしておくこと)の `cp -a` だけである。`mktemp`・`stat`・sha256の道具・`find`・`sort` などは起動せず、同じ結果と文をRustが作る。

#### 維持する契約(S3I-B)

- git の起動: 旧版と同じ引数・作業フォルダ・環境の集合・入出力の向き・順・回数にする。
- 設定の出典(どの設定ファイルが効いているか): 旧版は設定の本文を自分で解釈せず、gitの出力で決める。Rustも同じgitを起動する。
  - 下のリポジトリの順は、bash 5.2.21の連想配列(名前で値を引く表)の並びで決まる。その並びも再現する。
  - 読み取り量の上限(全体200 MiB・1ファイル16 MiB)は、旧版と同じ所で同じ額を数える。
- 未追跡ファイル: 2,000件と200 MiBの上限と、退避の順を旧版と同じにする。
- 設定の出力の受け取り: FIFO(名前つきパイプ)でgitの出力を受ける。旧版は、#596から普通のパイプで受ける(差は下の「S3I-B」の「gitの出力の受け方」)。待つのは `select` だけで行い、終わりを1度読んだらもう読まない(#589)。
  - macOSでは、FIFOを `read` の中で待つと、書き手が閉じても止まったままになることがある(実機で再現した)。原因は、`read` が待つ直前にカーネルがロックを一度手放し、その間に閉じた知らせが失われることだと、公開ソースから推測する。
  - `poll` は使わない。macOSの `poll` は、FIFOの書き手が閉じたことを知らせない。
  - 期限は足していない。gitが終わらなければ、旧版と同じく待つ。
- 後始末: 失敗か TERM・INT・HUP で終わるときは、作った記録と所属の印を、旧版と同じ順で消す。
- 書き込みの故障: gitが書くか後で読む中間のファイルは、旧版と同じパスに書き、失敗も合わせる。
- 子の環境: 呼出元が旧版の変数と同じ名前を export していたとき、`take` の経路の338個は、起動の地点ごとに旧版と同じ値を渡す(2026-11-12 14:24の決定)。`take` で再現しない名前は無い。

#### 足した決定(S3I-B)

[S3I-Aで当てた決定](#当てた決定と認めた差)は、`take` にも同じに当てた。次の2つは、このタスクで足した決定である。

| 決定(日時・決めた人) | 内容 | 理由と範囲 |
|---|---|---|
| 退避の `cp -a` を起動する(2026-11-27 15:45・管理担当が利用者の委任で決めた。設計の決定Q1) | GNU `cp` の起動を認めた2026-11-12 02:54の例外(R4R)を、S3I-Bの退避へ広げる。旧版と同じ引数・環境・入出力の向きで起動する | 理由は1つで、`cp -a` と同じコピーのしかた(中身・権限・ナノ秒の時刻・持ち主・拡張属性・ACL・リンクのまま)をRustの中で作れないためである。退避した `taskmd-body` の時刻と拡張属性は、後の `restore-taskmd` が復元先へコピーするので、結果に効く。02:54のもう1つの理由(呼ばれる回数が少ない)は、最大2,001回の退避には当てはまらない。範囲は `taskmd-body` と `files/` の退避だけで、ほかのコマンドへ広げない。cpが無い・起動できない・失敗したときは旧版と同じ所で止まり、Rustのコピーへは切り替えない |
| 旧selftestのM23・M24の失敗を許す(2026-11-27・管理担当の判断) | 旧selftestのRust流しで、この2ケースの6行のFAILを許す。旧版との差としては数えない | M23・M24は、旧版の本文を書き換えたコピーを流して、読み取り量の上限が効くことを確かめる。`take` はRustへ渡るので、書き換えが効かない。S3I-AのJ10と同じ、テストの仕掛けの差である。Rustの側は、上限の検査をわざと外した2つのソース(`t-budget-read`・`t-budget-git`)が不合格になることで確かめる |

#### 認めた差と、比較の前提の外(S3I-B)

ここに無い差は認めていない。全部は Issue #475 の表にある。

- 外部の道具(2026-11-11 23:19):
  - 道具が PATH に無い・GNU でない・壊れているときの差は認める。例は、`link` か `od` が無いと旧版だけが所属の印を書かないこと、旧selftestの偽の道具がRustに効かないことである。
  - 旧版は、設定を調べるために `.git` の一部をコピーするときに `cp -L` を起動する。Rustは起動せず、同じ中身を自分でコピーする。比較器は、旧版の `cp -L` の起動だけを起動の列から外し、外した数を出す。
  - `#!` の無いスクリプトを git か cp として PATH に置いたとき、旧版の再実行は再現しない。Rustは起動の失敗の文を出し、その起動を終了値126にする。
- 中間の書き込みの故障(2026-11-12 00:35): Rustだけが読む中間の物(`untracked.sel.z`・`hooks.list`・`config-before-<n>`・`config-after-<n>`)はメモリに持つ。その書き込みの故障の差を認める。作業用のファイルが途中で差し替わったときも差が出る。これは別の決定(`compare` は2026-12-28、`take` と `config-check` は2026-12-30)で、比較の前提の外にした(下の「後で直した差」)。
- 子を作れない失敗(`fork` の `ENOMEM`・`EAGAIN`。2026-11-12 00:42): 資源の不足なので、比較の前提の外とする。Rustは、止まったままにならずに終わることだけを守る。
  - 終了値254と `fork:` の文は、旧版を測った固定期待4件と合わせてある。
  - `wait_for` の文のプロセス番号は、旧版では待った子、Rustでは直前に作った子である。最初のgitで失敗したとき、Rustはこの文を出さない。
- 実行ごとに変わる値(2026-11-11 22:31・22:35、2026-11-12 06:58): 記録と印の名前の6文字・プロセス番号・時刻は、値を伏せるか、形と範囲を確かめて比べる。
- FIFOの終わりの待ち方(#589): #596より前の旧版は、macOSのFIFOを開く所と読む所でまれに止まった。Rustは、この形では止まらないようにした。
- gitの出力の受け方(#596): 旧版は普通のパイプ、RustはFIFOで受ける。違うのは次の3つだけで、どれも結果(終了値・記録・標準出力)は同じである。
  - gitのfd 1に見えるパイプの名前と、名前で開いたときに付く `O_LARGEFILE`。比較器は、fd 1のこの2つだけをそろえる。
  - 作業用の一時ファイルかFIFOを作れないときのstderrの文。旧版はbashの文、Rustは `mkfifo: cannot create fifo …` を出す。どちらも、そのコマンドが今まで止まっていた所で、同じ終了値で止まる。
  - 置き場に書けず、片付けもできないときに、作業用のフォルダに残る `config-stream-<番号>-<pid>` の種類(旧版は普通のファイル、RustはFIFO)。旧版のファイルに入るのは大きさの数字だけで、設定の中身は入らない。
- 記録の権限の欄: 旧版は権限000を `0` と書く。Rustも同じに書く(差ではない)。読む側の扱いは #543 で決める。
- 連想配列の並びは、機械の文字の符号で変わる。Linux aarch64は符号なしで、x86_64とMacは符号つきである。変わるのはASCIIでない名前の位置だけで、Rustはその機械の符号に従う。bash 5.2.21で両方を測り(aarch64はCPUの模擬で流した)、両方を固定期待にした。
- gitに渡す環境の組を作る途中で、作業用のフォルダへ書けなくなったとき(`take`・`compare`): 終了値・標準出力・最後の `ERROR` の行は同じ。旧版の補助だけが出す途中の文(`予期しない失敗` の行・`write error` の行)は、Rustには出ない。

#### 後で直した差(S3I-B)

#580 で、`take` と `config-check` に残っていた差を、旧版を測って直した(2026-12-30。基準の容器)。`compare` は #579 で直してあり、同じ部品を使う。

| 起こし方 | 旧版の動き(今はRustも同じ) |
|---|---|
| `SIGCHLD`(子の終わりの知らせ)を無視した状態で起動する | 終了0。gitへは無視のまま渡る |
| `LINENO` を渡して起動し、下のリポジトリがある | gitごとに、起動した行の値が渡る |
| 旧版の変数と同じ名前を渡して起動する | gitと `cp` へは、bashが環境を最後に作り直した時点の値と行が渡る(下の「子の環境」) |
| gitか、退避の `cp -a` が信号で終わる | KILL・SEGV・TERM・HUPなら、bashの知らせの行がstderrに出る。INTとPIPEなら出ない |
| 確認用の値を計算するファイルや作業用のファイルを開けない・読めない | `sha256sum`・`cat`・`read`・`rm`・`sort`・`stat` の文が、旧版の行番号で出る |
| 作業用のファイルが空かを見る | リンクの先で見る |
| `6-contexts.txt` の最後の行を書けない(`take`) | そこで止まる |
| 信号の罠の中か、終わりの `rm` の最中の信号で、作業用のフォルダを消せない | 終了値は同じで、`行 300`・`行 301` の文か、bashの内部の文 `pop_var_context: …` が出る |
| gitの出力にNULが混じる | 警告の行番号は、コマンド置換の最後の行である(503・1186・1188・1235・1377・1865 と、2140・2161・2176・2208 など) |

- 子の環境: bashは、export された変数が変わった後の最初の起動かコマンド置換で、環境をまとめて作り直す。次に作り直すまで、子は古い値を見る。Rustは、作り直す地点と、古い値のままの間を旧版と合わせた(`vars.rs`)。
  - 値を入れた変数・`local` の変数がある関数を出ること・`unset` は、作り直しの印を立てる。配列の `local x=()` は立てない。
- `config-check` のsha256の文の差は、`.gitmodules` を開く操作だけを `LD_PRELOAD`(共有ライブラリを差し込む仕組み)で失敗させて、旧版で測った。行386の文が出て、終了33になる。固定期待は `expected_old_compare.json` に置き、Rustの単体テストで照らす。
- 上限つきの読み取りの途中で信号を受けたとき、旧版はgitの終わりを待つ。Rustは、もう読まない出力なので、gitを止めて待ち、それから作業用のフォルダを消す。残る物・終了値・文は同じである。
  - 待つだけにしない理由: FIFOを開く前のgitは、読み手が来ないと終わらない。
  - 逆の順にしない理由: 残ったgitが、消す途中のフォルダに物を作りうる。

比較の前提の外にした形(2026-12-30の全体の管理担当の決定。`compare` の一部の形は2026-12-28の決定):

- 形: 作業用のフォルダ(`take` は `.work`、ほかは `.work-*`)の中の一時の物が、実行の途中で、ほかのプロセスに消される・替えられる・先に別の物を置かれる。
- 違い: 旧版は、物と時点によって、止まるか、stderrに文を出して続く。止まるときの終了値は、`take` は20、`config-check` は33、`compare` は33(`fsmeta.old2`・`fsmeta.new2` では20)である。Rustがメモリに持つ物では、何も替えられていないときと同じ結果になり、その文も出さない。
- 範囲: 終わりに消す一時の物だけ。後のコマンドが読む記録ではない。
- 本当の変化を見逃さないことの確かめ: 同じ時点で設定か追跡中のファイルも本当に変えると、Rustは、変化だけを起こした旧版と同じ値で終わる。3つのサブコマンドのそれぞれで、件を固定した。照合が済んだ後の変化は、両版とも対象の外である。
- 作業用のファイルの種類の検査は足さない。標準入力へのリンクに替わる形は、[S3I-C2の3つ目の形](#認めた差と比較の前提の外s3i-c2)と同じ扱いにする。
- 配布の前に確かめる一覧に入れる物: 下の表の「メモリ」の物と、標準入力へのリンクの2つ。

旧版が作業用のフォルダに書く物の全部(旧版のコードから洗い出し、`strace` で両版の作るファイルを並べて確かめた。2026-12-30)。「途中」は[群「途中」](testing.md#群途中s3i-b)である。

| 名前(作業用のフォルダの中) | 使うコマンド | Rustはどこに持つか | 固定した件 | 件の無い形と理由 |
|---|---|---|---|---|
| `config-before-<n>`・`config-after-<n>` | 3つ | **メモリ** | 「途中」36件 | `config-after-<n>` だけを替える形は無い(本当の変化との組み合わせの4件だけ)。次のgitの時点では旧版がもう読み終えていて、替えても結果が変わらない(測った) |
| `config-plan-record` | `config-check`・`compare` | **メモリ** | 「途中」12件 | `take` は同じ名前を記録の側に書くので、作業用の物は無い |
| `config-stream-<番号>-<pid>`(読めた大きさ) | 3つ | **メモリ**(同じ名前は名前つきパイプに使う) | 「途中」10件 | フォルダに替えた形は、どちらの版も止まる(文だけが違う) |
| `config-stream-<番号>-<pid>-rc`(gitの終了値) | 3つ | **メモリ** | 「途中」10件 | — |
| `hooks.list` | `take`・`compare` | **メモリ** | 「途中」4件(`take` 1・`compare` 3) | `take` は、先にフォルダを置く形だけ(理由1) |
| `untracked.sel.z` | `take`・`compare` | **メモリ** | 「途中」4件(先にフォルダを置く2件と、本当の変化との組み合わせの2件) | ほかの形は理由1 |
| `fsmeta.old`・`fsmeta.raw`・`fsmeta.new` | `compare` | **メモリ** | 元の記録が違う形: 群「F 記録の形」の `4-meta.txt: hooks-digest が違う` など | 旧版はgitを1回も起動しないうちに書いて読むので、先に置く形も作れない |
| `fsmeta.old2`・`fsmeta.new2` | `compare` | **メモリ** | 元の記録が途中で変わる形: 群「O 取り直しの失敗」の `検査と取り直しの間に、記録の 4-meta.txt の hooks-digest が変わる`。「途中」2件(先にフォルダを置く) | ほかの形は理由1 |
| `before.norm`・`after.norm` | `taskmd-diff` | **メモリ** | 無し | gitを起動しないコマンドなので、途中で止められない |
| `config-stream-<番号>-<pid>-over` | 3つ | ファイル | 「途中」4件(標準入力へのリンク) | ほかの形は、`take`・`config-check`・`compare` で1回ずつ測って同じだった |
| `context-<id>-head`・`config-keys.z`・`module-paths.z` | 3つ | ファイル | 「途中」54件(標準入力へのリンク) | ほかの形は理由2 |
| `context-<id>-stage.z` | 3つ | ファイル | 「途中」8件・群「O 読めない作業ファイル」 | — |
| `context-<id>-tree.z`・`context-<id>-held-tree.z`・`config-values.z`・`blob-type`・`blob-size`・`module-<id>.config` | 3つ | ファイル | 無し | 理由2 |
| `context-value.z`・`effective-origins.z` | `take` | ファイル | 無し | 理由2 |
| `context-format` | `take` | ファイル | 「途中」2件 | — |
| `context-diff.bin`・`context-status.z` | `take`・`compare` | ファイル | 「途中」4件・群「O 読めない作業ファイル」 | — |
| `depth.out`・`config-parse/depth-<n>`・`config-parse/repo.git/HEAD` | 3つ | ファイル | 「途中」56件(`take`・`config-check`) | `compare` は `config-check` と同じ部品なので足していない |
| `condition.out`・`config-parse/condition`・`config-parse/marker` | 3つ | ファイル | 「途中」14件(`take`・`config-check`) | 同上 |
| `selector-<n>.git/` の `HEAD`・`index`・`packed-refs` | 3つ | ファイル | 「途中」20件(`take`・`config-check`) | 同上 |
| `selector-<n>.git/` のほかの物(`config`・`refs/`・`objects/`・`sharedindex.*`・`reftable/`)と `config-parse/repo.git/` のほかの物・`selector-home` | 3つ | ファイル | 無し | 理由3 |
| `stage.z`・`index.tmp`・`refs.txt`・`untracked.raw.z`・`git.err` | `take`・`compare` | ファイル | 「途中」11件(`take`)・群「O 読めない作業ファイル」 | — |
| `unmerged.z` | `take`・`compare` | ファイル | 「途中」1件(`take`) | — |
| `untracked.z` | `take`・`compare` | ファイル | 「途中」2件(`take`)・群「O 読めない作業ファイル」の3件(先に別の物を置く) | — |
| `git-env.z`(gitに渡す環境の組) | `take`・`compare` | ファイル(書いた物と同じ中身を読めたときだけ使う) | 「途中」28件(`take` 14・`compare` 14) | 補助が動いている間に消すかフォルダに替えると、両版とも、読み直す所で終了1で止まる。補助が動いていない時点では、消しても次に作り直すので、結果は変わらない。途中で外から別の中身に替える形は、比較の前提の外である |
| `tmp.<英数字>/`(組を作る補助の一時のフォルダ。中は設定の一覧) | `take`・`compare` | **メモリ**(空の `git-env.d/` だけを作る) | 無し | 旧版だけがファイルに置く。途中で外から替える形は、比較の前提の外である(2026-12-30の決定) |
| `new/` の5つのファイル | `compare` | ファイル | 「途中」18件 | — |
| `owner-mark`・`cp.err` | `take` | ファイル | 無し | 理由1 |

- 理由1: 書いてから読むまでにgitの起動が無く、比較器が止められない。先に別の物を置く形は、「メモリ」の物だけ固定した。`owner-mark`・`cp.err` は、先に置く形を作れるが、固定していない(どちらの版もファイルを使う)。替えたときの動きは未確認である。
- 理由2: 書くgitが終わってから読むまでに、次のgitの起動が無い。書いている途中に替えると、書き手が開くのとの順で、旧版の結果が毎回変わる。1つ前のgitで先に置く形は作れるが、固定していない。どちらの版もファイルを使う物で、途中で替える形は、上の「比較の前提の外にした形」(2026-12-30の決定)に入る。替えたときの動きは未確認である。
- 理由3: `refs/` の下は、途中で消してもフォルダにしても、旧版の結果が変わらなかった。`selector-<n>.git/config` は、リポジトリがsha256かreftable(参照を表の形で持つ形式)のときだけ中身があり、ほかは空である。`config-parse/repo.git/config` は、いつも空である。`config`・`objects/`・`sharedindex.*`・`reftable/` を替えたときの動きは未確認である。`selector-home` は空のフォルダで、何も書かない。

#### 未確認の条件(S3I-B)

- Macの本体での動きは未確認である。CIが初めての実行になる。
- #580 で直した差のうち、gitと `cp` の信号の知らせの文・後始末の失敗の文・途中のファイルを替える形は、Linuxだけで比べる。Macの動きは未確認である(内訳は [テストの説明](testing.md#未確認の条件s3i-b))。
- CIでの比較の時間は測っていない。
- 呼出元がPATHを渡さない起動で、`env -u … git` がgitを探す既定の場所は、Macでは確かめていない。Linuxは `/bin:/usr/bin` で、基準の容器で確かめた。Macは、bashのPATHの値で探す形にしてある。

```text
旧版 take ── git・退避の cp -a・ほかの道具 ─┐
                                          ├─ git と cp の起動の列・記録・所属の印・stdout・stderr・終了値を比べる
Rust take ── git・退避の cp -a ────────────┘
```

APIは [native/README.md](../native/README.md#implement-guardのtakes3i-b)、比較の手順と件数は [testing.md](testing.md#s3i-bの比較)に記す。

### implement-guardのconfig-checkとcompareの照合(S3I-C)

[Issue #476](https://github.com/Yuki-Maeda-valour/workflow/issues/476)で、`implement-guard.sh`(以下「旧版」。sha256はS3I-Aと同じ)の `config-check` の全部と、`compare` のGitを呼ぶ前の照合を開発用Rustソースへ移した。照合は、`take` の記録と今のhooks(Gitが自動で実行するスクリプト)・設定を比べることである。
この単位では、製品CLIの登録表・help・既存の呼出元・配布物・プラグインの版を変えなかった。D3(#626)で製品の`implement-guard`として登録し、配る([D3の節](#diff-snapshotとimplement-guardの配布d3))。
`compare` の取り直し(5つの要素をもう一度記録すること)と判定は、S3I-C2 #579 で移した([次の節](#implement-guardのcompareの取り直しと判定s3i-c2))。

- 検査専用入口は、S3I-Aと同じ `implement_guard_contract` である。
- `compare` は、照合で違いがあれば、旧版と同じ結果で終わる。同じだったときだけ、取り直しへ進む。
- 照合でRustが起動するのは、hooksと設定が同じと分かった後の、隔離したgitだけである。`cp` は起動しない。

#### 維持する契約(S3I-C)

- hooksか通常の設定が記録と違えば、**gitを1回も起動せずに止まる**(`GIT_SKIPPED=yes`)。変えられたhooksや設定を、gitに読ませないためである。
  - `compare` は、設定の出典 → hooksと設定のファイルの順に照らす。どちらも同じだったときだけ、隔離したgitで使用先(下のリポジトリなど)を確かめる。
  - 使用先の確かめで違えば、gitを起動する前なら `GIT_SKIPPED=yes`、起動した後なら `GIT_SKIPPED=no` を出す。
  - `config-check` はhooksを見ない(旧版のとおり)。
- 設定の出典の照合で許す違いは、旧版と同じ2つだけである。中身が同じファイルの置き換えと、無かった設定ファイルの途中のフォルダが後からできることである。フォルダの番号・リンク先・種類・中身の違いは許さない。
- 終了値・理由・`CHANGE=` の行の並びを、旧版と同じにする。記録が不正な形のときの文と終了値も合わせる。
- 作業用のフォルダ `.work-*` を消せないときは、終了値1で終わる。`taskmd-diff` も、この単位で旧版に合わせた。
- `SIGCHLD`(子の終わりを知らせる信号)を無視した起動でも、2つのコマンドは旧版と同じに動く。`take` も、#580 で旧版と同じにした。

#### 認めた差と、比較の前提の外(S3I-C)

- 新しく認めた差は無い。信号の競り合いは、2026-11-12 06:58の決定のとおりに比べる。[S3I-Aで当てた決定](#当てた決定と認めた差)と、[S3I-Bで認めた差](#認めた差と比較の前提の外s3i-b)のうち、この2つのコマンドに当たるものだけを当てた。当てた決定は次の表である(日時は日本時間)。

| 事柄 | 決定 | この単位での扱い |
|---|---|---|
| 出力の故障 | 2026-11-12 00:28・08:55 | S3I-Aと同じ。stdoutとstderrの書き出しの失敗を旧版と比べる |
| 起動時の表示と `ERR` の行番号 | 2026-11-12 08:55・09:58 | S3I-Aと同じ。2つのコマンドの行番号を場所の表に足した |
| 外部の道具 | 2026-11-11 23:19 | Rustが起動するのはgitだけ。旧版の `cp -L`・`stat`・`find`・`sort`・`cmp`・`cat`・`mktemp`・`rm`・sha256の道具は起動しない |
| Rustだけが読む中間の物 | 2026-11-12 00:35 | `fsmeta.*`・`hooks.list`・`config-plan-record` はメモリに持つ。その書き込みの故障の差を認める。作業用のファイルの差し替えでも差が出る([S3I-C2の節](#implement-guardのcompareの取り直しと判定s3i-c2))。gitが読む・書く物はディスクに置く |
| 子の環境 | 2026-11-11 22:31、2026-11-12 02:41・06:58・14:24 | S3I-Bと同じ。変数の名前の一覧を、件数とsha256で比較器に固定した |
| 信号 | 2026-11-11 22:31、2026-11-12 06:58 | 両方が起動するgitの地点は旧版と直接比べる。旧版だけが起動する道具の地点は、旧版を測った固定期待と比べる |
| `.work-*` を消せないときの終了値1 | 差ではない | 旧版と同じにした。`taskmd-diff` も直した |

- 旧selftestのRust流しで許すFAILは、S3I-Bと同じM23・M24の6行だけである。旧版の本文を書き換えたコピーを流す確かめなので、書き換えがRustに効かない。

#### 未確認の条件(S3I-C)

- Apple版のgitが追加で読むsystem設定の照合。CIのMacの標準のgitは2.39.5で、`take` がその手前で止まるためである。

次の2つは、PR #586 のCIで確かめた(2026-12-27)。

- 署名した後の実行物の比較: Mac 2機種で、どちらも12件・問題0だった。
- ジョブの時間: `implement-guard-compare` はLinuxのx86_64が9分24秒・arm64が13分02秒、Macのx86_64が2分11秒・arm64が1分03秒だった。`implement-guard-compare-universal` は1分48秒と0分51秒だった。

```text
take の記録 ─ 設定の出典の照合 ─ hooks の照合(compare だけ)─ 隔離した git で使用先の確かめ ─ config-check: CONFIG=same
                  │ 違う               │ 違う                      │ 違う                    └ compare: 取り直しへ(S3I-C2)
                  └ git 0 回で終了 33   └ git 0 回で終了 33          └ 終了 33(git の起動前なら GIT_SKIPPED=yes・起動後なら no)
```

APIは [native/README.md](../native/README.md#implement-guardのconfig-checkとcompareの照合s3i-c)、比較の手順と件数は [testing.md](testing.md#s3i-cの比較)に記す。

### implement-guardのcompareの取り直しと判定(S3I-C2)

[Issue #579](https://github.com/Yuki-Maeda-valour/workflow/issues/579)で、`implement-guard.sh`(以下「旧版」。sha256はS3I-Aと同じ)の `compare` の残りを開発用Rustソースへ移した。これで、旧版の6つのサブコマンドが、検査専用入口 `implement_guard_contract` で最後まで動く。
この単位では、製品CLIの登録表・help・既存の呼出元・配布物・プラグインの版を変えなかった。D3(#626)で製品の`implement-guard`として登録し、配る([D3の節](#diff-snapshotとimplement-guardの配布d3))。

- 移したのは、取り直し(5つの要素をもう一度記録すること)・記録との比較・判定である。照合([S3I-C](#implement-guardのconfig-checkとcompareの照合s3i-c))が同じだったときだけ、ここへ進む。
- S3I-Cで使った境界の印(終了値99)は消した。Rustが99を返したら、どの比較器でも不合格にする。
- Rustが起動するのはgitだけである。`cp` は起動しない。取り直しの後は、gitも起動しない。

#### 維持する契約(S3I-C2)

- 比べるのは、追跡中のファイルの差分・status・下のリポジトリの状態・未追跡のファイル・タスク本文・HEAD・index・ブランチ・refs・stashである。hooksと設定は、取り直しの後にもう一度比べる。
- 判定は、`--run-rc`(実装を受け持つAIのコマンドの終了値)と変化の有無で決まる。

| `--run-rc` | 変化 | `RESULT` | 終了値 |
|---|---|---|---|
| 0 | 有無を問わない | `normal` | 0 |
| 0以外 | あり | `takeover` | 31 |
| 0以外 | なし | `fallback` | 32 |

- 取り直せなければ、`REASON=retake-failed` を出して終了値33で終わる。`normal` などにはならない。
- `RESULT=` は、全部の比較が済んだ後にだけ出す。出す前にTERM・INT・HUPを受けたときは、出さずに終了値20(`.work-*` を消せないときは1)で終わる。
  - 出した後でも、旧版と同じく、終了値が変わることがある。TERM・INT・HUPを受けると20、`.work-*` を消せないと1になる。旧版の罠が無い信号(ALRM・USR1など)では、`RESULT=` の前でも後でも、その信号で終わる。呼出元は、`RESULT=` の行だけでなく終了値も見る。
- `BASE=` の行の `ok` は、退避したファイルが記録と同じと確かめたときだけ付く。種類・モード・中身が違うか、読めなければ `unverified` になる。
- 比較は、置き換える前のバイト列で行う。制御文字を `?` にするのは、表示の行だけである。
- 書き込む場所は、記録のフォルダの `.work-*` の中だけである。ただし旧版と同じく、`write-tree` がGitの内部の物(objects)を作ることがある。
- 旧版の見分けない変化も、そのまま残る。記録したときに読めなかったファイルと、下のリポジトリのフォルダは、種類とモードが同じなら、中身が変わっても未追跡の変化として出ない。

#### 認めた差と、比較の前提の外(S3I-C2)

- [S3I-A](#当てた決定と認めた差)・[S3I-B](#認めた差と比較の前提の外s3i-b)・[S3I-C](#認めた差と比較の前提の外s3i-c)で当てた決定を、同じに当てた。
- 新しく前提の外にしたのは、次の3つの形だけである(2026-12-28の全体の管理担当の決定)。どれも、実行の途中でファイルが差し替わったときにだけ起きる。

**1つ目: 開いたプロセスによって中身が変わる特別なファイル**

- 対象は、開いたプロセスによって中身が変わる特別なファイル(`/proc/self` の下など)へ、実行の途中で設定ファイルが差し替わった形だけである。
- `compare` の作業用のファイル(`.work-*` の中の `context-status.z`・`context-diff.bin`・`context-1-stage.z`・`context-2-stage.z`)が同じように差し替わった形も、同じ理由でRustが33で止まる側なので、同じに扱う。
- ふつうのファイル・リンク・読めないファイルは、今までどおり旧版と比べる。
- この形の動きは、基準の容器で `/proc/self/mem` を使って測った。

| 差し替えた物と時点 | 旧版 | Rust |
|---|---|---|
| 設定ファイル・照合の途中 | 終了値0か31で続ける(33で止まる時点もある) | 終了値33(`config-changed`)で止まる |
| 設定ファイル・照合の後 | 終了値0・31・32のどれか | 旧版と同じ終了値。stderrが1行多い時点と、`CHANGE=` の行のプロセス番号が違う時点がある |
| 上の4つの作業用のファイル・照合の後 | 終了値0・31・32のどれか | 終了値33で止まる |

- `/proc/self/mem` では、旧版が33で止まり、Rustが続けた形は無かった(264組)。逆の形があるのは、下の2つ目と3つ目である。
- 旧版では、bashがファイルを開いた後に `sha256sum` へ入れ替わる。`sha256sum` が読むと空で、bash自身が読むと入出力の誤りになることを確かめた。Rustは自分で開いて読むので、誤りになる。
- 空と読める理由は、入れ替わる前のメモリがもう無いためと推測している。
- 比較器は、群「O 特別なファイル(比較の前提の外)」の14件で、Rustが33で終わることを確かめる。群「O 読めない作業ファイル」の2件は、決まった違いだけを許して旧版と比べる。

**2つ目: `config-before-<n>`・`config-after-<n>` の差し替え**

- 形: 設定ファイルの歩きの前後の記録が、`/dev/null`・`/dev/stdin`・存在しない先などへのリンクに替わる。
- 違い: 旧版は差し替わった物を読んで33で止まる。Rustは0か31で終わる。
- 理由: Rustはこの2つをメモリに持つ(2026-11-12 00:35の決定)。だから差し替えの影響を受けず、差し替えが無いときと同じ結果になる。
- 件数: 差し替えた649組・2,656の比べのうち、72。
- `take` と `config-check` でも、同じ扱いにする。Rustがメモリに持つ物の全部は、[S3I-Bの「後で直した差」](#後で直した差s3i-b)の表にある。

**3つ目: 作業用のファイルが `/dev/stdin` か `/proc/self/fd/0` へのリンクに替わる**

- 違い: `config-keys.z`・`module-paths.z`・`context-0-head`・`config-stream-<番号>-<pid>-over` で、旧版は、途中で止まるか、時間の上限まで終わらない。Rustは終わる。`context-0-head` なら旧版と同じく止まり、ほかの3つなら続ける(変化が無ければ0)。
- 旧版の動きが2通りになる理由(推測。未確認): `dd` から見たリンクの先が、自分の読むパイプになり、書き戻し続ける。gitの出力があれば、上限を超えて止まる。無ければ、来ない入力を待ち続ける。
- Rustは `dd` を起動しない。リンクの先は、起動の最初に標準入力として開いた `/dev/null` になる。だから、同じ所に `/dev/null` へのリンクを置いた旧版と同じ結果になる。
- `take` と `config-check` でも同じ形になる。#580 で、3つのサブコマンドの件数を固定して比較に入れた(19件。2026-12-30の全体の管理担当の決定)。
- リンクに替えるのと同じ時点で本当の変化も起こす形を、39件固定した(2026-12-30の全体の管理担当の決定)。`compare` は変化を見つけて31で終わる(15件)。`context-0-head` では、3つのサブコマンドとも、変化が無いときと同じ値で止まる(24件)。照合が済んだ後の変化は、両版とも対象の外である。
- リンクは、それを書くgitの1つ前のgitで置く。書くgitの所で替えると、書き手が元のファイルを開いた後か前かで、旧版の結果が毎回変わった。
- 訂正(2026-12-30): #579では、「起動した人の標準入力が中身のあるパイプなら、パイプの大きさが0と見えるのでRustが続ける」と書いた。これは誤りだった。どちらの版も、最初に標準入力を `/dev/null` へ替えるので、リンクの先は、起動した人のパイプにならない。
- 本物の名前つきパイプと端末へのリンクに替えた形は、`compare` で測った(2026-12-30。5つの物)。旧版とRustは同じだった。`config-keys.z`・`module-paths.z`・`depth.out`・`condition.out` はどちらも終わらず、`-over` はどちらも0で終わる。

作業用のファイル全部の測定(649組・2,656の比べ)で、Rustが0か31で終わった1,800の比べは、終了値と、`RESULT=`・`REASON=`・`CHANGE=` の種類が、差し替えが無い旧版か、`/dev/null` へのリンクに替えた旧版と同じだった。リポジトリの変化を、Rustだけが見落とした形は無かった。測り方と、その限りは [testing.md](testing.md#作業用のファイルの差し替えの測定s3i-c2手元だけ)にある。

- 作業用のファイルが途中で壊れるか差し替わったときにだけ出る、stderrの文だけの違いは認める(2026-12-28の全体の管理担当の決定)。条件は、終了値・`RESULT=`・`CHANGE=`・後に残る物が旧版と同じで、Rustが変化を見落とさないことである。
  - 途中で無作為に壊した比べで見つけた、stderrの文だけではない違いと、その扱いの根拠は、[testing.md](testing.md#作業用のファイルの差し替えの測定s3i-c2手元だけ)の表にある。
- `take` と `config-check` に残っていた6つの差は、#580 で直した。[S3I-Bの「後で直した差」](#後で直した差s3i-b)にまとめた。
- 両方の版に前からある穴が1つある。照合が済んだ後に、`include` で読まれる設定ファイルの中身が変わっても、旧版もRustも知らせない(`compare` の前に変わっていれば、どちらも33で止まる)。#580 でも動きは変えない(2026-12-30の全体の管理担当の決定)。

#### 未確認の条件(S3I-C2)

- `include` のあるリポジトリで、`config-keys.z` のほかの作業用のファイルを差し替えた形。
- CIでの比較。Linuxは手元の基準の容器で流した。
- Apple版のgitが追加で読むsystem設定の照合([S3I-Cの未確認の条件](#未確認の条件s3i-c)と同じ)。

```text
照合が同じ ─ 取り直し(git)─ 5つの要素とhooks・設定の比較 ─ --run-rc が0 ─────── normal(0)
                │ 失敗                                    └ 0以外 ┬ 変化あり ─ takeover(31)
                └ retake-failed(33)                               └ 変化なし ─ fallback(32)
```

APIは [native/README.md](../native/README.md#implement-guardのcompareの取り直しと判定s3i-c2)、比較の手順と件数は [testing.md](testing.md#s3i-cの比較)に記す。

### diff-snapshotの全モード(S3D)

[Issue #472](https://github.com/Yuki-Maeda-valour/workflow/issues/472)で、`diff-snapshot.sh`の全モードを開発用Rustソースへ移した。
#472では、製品CLIの登録表・help・既存呼出元・版・`CHANGELOG.md`を変えなかった。D3(#626)で製品の`diff-snapshot`として登録し、配る([D3の節](#diff-snapshotとimplement-guardの配布d3))。D2(#542)からは、R4Sの部品が`#[path]`で読み込むYAMLの再帰の上限の部品(`core/src/s3d_profile/parser_budget.rs`と、その中の`legacy_parser.rs`・`legacy_scanner.rs`)が、配る実行物の`loop-state`の中に組み込まれる。製品の`loop-state`はこの部品の入力(`snapshot`)に`None`を渡すので、この部品は動かない。

- 入口は`cli/examples/diff_snapshot_contract.rs`だけである。`cli/src/commands/diff_snapshot/`が、引数・事前検査・承認値・profile・分類・11節・patch公開を受け持つ。
- 対象は通常・`--precheck`・`--print-exclude-ere`・`--exclude-glob`・`--exclude`・`--secret-profile-ref`・`--secret-profile-union-sha256`・`--pre-untracked`系・`--max-untracked-bytes`・`-h`・`--accept`・`--patch-out`・`--patch-base`である。
- 終了値は0/2/4/20/21/22を旧版に合わせる。11節の順序は`追跡差分(stat)`から`gitignore により除外(.gitignore 以外)`までを固定する。
- 対象のルートが決まるまでの`git`(旧版の576行と587行)は、作業場所を指定せずに起動して引き継がせる(#593)。権限の無い作業場所や消えた作業場所からの起動も、LinuxとMac 2機種(Intel・Apple Silicon)で旧版と同じ結果になる。
  - ルートが決まった後の`git`は、ルートをパスで指定する。ルートが無いときのprofile用の`git`は、起動せずに止める。
  - `CALLER_PWD`は旧版の601行の位置で求める。`PWD`も`getcwd`も使えないときは、受け継いだ`PWD`の値を使う。値が無ければ終了1で止まる。
  - 作業場所を取れないときのbashの文(`shell-init`・`chdir`・`job-working-directory`)も、旧版の位置で出す。
- 外部の道具として起動するのは`git`と、GNU ERE照合などに使う`grep`だけである。旧版が起動する`mktemp`・`mkdir`・`cp`・`mv`・`rm`・`find`・`sed`・`sha256sum`などはRustの中で処理する。
  - 旧版が起動する`git`と`grep`は、旧版と同じ引数・環境・入出力の向きで起動する。旧版が出力をファイルへ向ける呼出しは、Rustもファイルへ向ける。
  - 起動しない道具の失敗の診断は、基準の版の英語の文面(`LC_ALL=C`)をRustが作る。文面は`cli/src/commands/diff_snapshot/tools.rs`と固定表`strerror_table.rs`が持つ。
  - 旧版604行のhelperの場所の解決(`dirname`)は行わない。出典は2026-11-12 00:00の#472への回答(「helperの場所は求めない」)である。
- `git`の答えを変数に入れる所は、旧版の読み方に合わせる(#628)。NULは捨てて、旧版と同じ`bash`の文を出す。NULで区切る一覧(`-z`)は、この処理を通さない。旧版が`tr`でNULを捨てる2か所(1321・1324行)は、文を出さない。
  - 偽物の`git`だけで起きる差は、検査が緩む向きの物だけを直す。ほかは比較の前提の外にする(2026-12-31の管理担当の決定)。
- profileは`python3`・`PyYAML`・helperを使わない。`core/src/s3d_profile/`が用途別のYAML受理と、旧Pythonの呼出段数に合わせた再帰条件を持つ。
  - R4M-1(#605)で、深さの数え方の5か所を、旧版に合わせた([直し](#yamlの深い入れ子の1段の差の直し605))。境目の1段で、Rustも拒否するようになった。
  - 既定・現在・refの順の和集合、初出順の重複除去、NUL区切りの確認値は旧版と同じである。
  - `core/src/s3d_profile/codec.rs`は厳密なUTF-8の検査と、孤立surrogateの符号化の失敗位置だけを持つ。codecの表は置かない。
- 機密本文は、Gitが比較のために内部で読むことだけを旧版どおり許す(2026-11-11の利用者決定A)。
  - Markdown・patch・標準出力・標準エラー・ログへ本文を出さない。
  - 機密判定の後に、本文表示・大きさ検査・binary検査・hash計算のために機密本文を開かない。旧版より読取りを増やさない。
- 公開は2ファイル一括の原子的操作ではない。patchを先に公開し、Markdown公開前の失敗ではpatchを除き、公開後の信号では両方を残す旧動作を保つ。
- 比較の基準は、Ubuntu 24.04の版(bash 5.2.21・coreutils 9.4・findutils 4.9.0・sed 4.9・grep 3.11・glibc 2.39)、CPython 3.10.11、PyYAML 6.0.3である。
  - `strerror`の文は、Linuxでは基準のglibc 2.39の固定表(134件)を使う。CIのLinux実行ファイルは静的なmuslで、libcの文がglibcと違うためである。
  - 基準と違う機械では、版に依る欄(Rustが作る道具の文・bash自身の文・`SHLVL`・bashの起動時の警告)だけを失敗か未実施として記録し、成功に数えない。ほかの欄は比べる。

#### S3Dに限る承認済みの差

出典は#472の追加修正記録と、2026-11-11〜11-12の利用者決定である(全コマンド共通の決定を含む)。
旧版・旧自己テストの通常比較は変更しない。ほかのコマンドの承認差は流用せず、ここにない差は認めない。
Git内部の機密本文の読取り(決定A)は、旧版と異なる結果を許すものではない。

1. 旧版の実行環境のパス(旧スクリプト自身の呼出名・`secret-profiles.py`の所在地・旧Pythonの標準ライブラリの導入先・bash起動時の警告の先頭のbash名)は、固定のファイル名にする(11-11 17:58・21:35・22:26)。
   - 書き込みが途中のバイト数までしか通らない故障では、固定名へ置き換えた出力を同じバイト数で切ったものを期待にする。置き換えた書き込みが切れない場合は、故障のない旧版の結果に合わせ、終了値の差(例: 120と1)を認める(11-11 22:38)。
2. 旧Pythonが起動時に落ちる診断の`Current thread`の値は、一致を求めず、位置と形式だけを検査する(11-11 17:45)。
3. Pythonの文字コード設定(`PYTHONIOENCODING`・`PYTHONUTF8`・`PYTHONCOERCECLOCALE`・locale・ファイル名の文字コード)だけで変わる差は、UTF-8と`surrogateescape`へ固定する。標準エラーの`backslashreplace`と生バイトは保つ(11-11 22:24)。
   - 未知のcodec名などによる旧Pythonの起動失敗は、Rustでは起きない差とする。
   - 整数変換の上限・端末幅・出力のバッファ・再帰の上限・入出力の故障・標準入力がディレクトリの起動失敗は、旧版に合わせる。
4. 旧bashと旧Pythonの起動を変える設定の効果は再現せず、比較の前提の外にする(11-11 22:31・11-12 00:28)。
   - bashは`BASH_ENV`・`BASH_FUNC_<名>%%`・`SHELLOPTS`・`BASHOPTS`・`POSIXLY_CORRECT`である。
   - Pythonは`PYTHONPATH`・`sitecustomize`・`PYTHONHOME`・`PYTHONWARNINGS`・`PYTHONMALLOC`・`PYTHONDEVMODE`などと、`PYTHONMALLOCSTATS`・`PYTHONPLATLIBDIR`などである。
   - `PYTHONINTMAXSTRDIGITS`・不正な`PYTHONHASHSEED`・`COLUMNS`は旧版どおり再現する。`PYTHONOPTIMIZE`は出力を変えないことを確かめる。
   - 記憶域の不足と、自分自身を指すパス(`/proc/self`・`/dev/fd`など)も前提の外にする。
   - `RLIMIT_AS`・`RLIMIT_NOFILE`・`RLIMIT_CPU`・`RLIMIT_STACK`など処理系の資源で失敗の境目が決まる条件は前提の外にする。比較器は設定せず、受け継いだ値を記録する(11-12 00:42)。`RLIMIT_FSIZE`の書き込み故障は比べる。
5. 書き込みの途中の失敗(`ENOSPC`・`EFBIG`・`EIO`など)で位置が実装で変わる場合は、終了値・空の標準出力・呼出履歴の先頭から呼出元の行まで・各呼出履歴の最後の行・入力の無変更・ほかのファイルを作らないことを比べる。呼出履歴の内側の行と部分ファイルの中身は比べない(11-12 00:28)。
6. 外部の道具を起動しない差(11-11 23:19)。
   - 道具がPATHに無い・GNUでない・壊れているときの差を認める。
   - 旧helperの`python3`・使い方の`sed`・helperの場所を求める`dirname`は、Rustが起動しない。
   - Rustは、旧版と同じ失敗の診断・終了値・行番号を、基準の版の文面で作る。
7. 中間の書き込みの故障と道具の版(11-12 00:35)。
   - 旧版が一時ディレクトリへ中間のファイルを書く所の故障(一時領域が尽きた・書き込みの上限)で旧版だけが止まる差を認める。Rustが中で持つ値の書き込み故障と、それだけに現れる`PYTHONUNBUFFERED`の効果は再現しない。
   - Rustもファイルへ書く所(`git`の出力や入力をファイルへ向ける呼出し・使い捨てindex・報告とpatchの公開)の失敗は、旧版に合わせる。
   - 基準と違う版の道具の文面と`SHLVL`の差を認める。比較器は版を確かめ、基準と違う機械では失敗か未実施にする。
   - bashのsetlocale警告は、旧版が出す条件(入っていないlocaleを`LC_ALL`に指定したとき)でRustも出す。差は警告の文の言語だけである。
8. 子の環境に旧版の処理系やOSの部品が足す値(Macの旧Pythonが足す`__CF_USER_TEXT_ENCODING`)は再現しない。Macでprofile用`git`の子の環境の比較から、この変数だけを外し、値と有無を記録する(11-12 02:41)。
9. `python3`・`PyYAML`・helperが無い環境では、旧版は終了20で止まる。Rustは製品からPythonへの依存を無くす#400の決定D5に従い、正常な環境と同じ結果を返す。この差は3条件(`python3`なし・profileがあるのに`PyYAML`なし・helperなし)だけに限る。

後から出た全コマンドの決定の当て方(#472の追加修正記録の2026-11-12 07:39・10:58の節による)。

- 06:58(競り合い・実行時刻で変わる環境変数・実行ごとに変わるプロセス番号):
  - 旧bashが前景の子の信号での終わりを知らせる行は`Terminated`・`Hangup`だけで、番号を含まない。番号の照合を当てる場面は無い。
  - 公開の途中の信号は、順序を決めた同期点で流し、全部を比べる。
  - 時刻で変わる環境変数(`EPOCHSECONDS`・`EPOCHREALTIME`)は、旧版が子の環境を組み直した時の値を渡す。比較器は、形と、各実行の始めから終わりの間にあることだけを検査し、ほかは全部を比べる(群`dynamic-*`)。
  - 当てる場面が見つかったときは、その決定を当てて記録する。
- 08:55:
  - 起動時に閉じた標準fd(0〜2)は、開発用exampleが起動前の状態を記録し、旧版どおりに動く。固定入力72件が旧版と一致しており、決定が認める差は使わない。製品の入口へつなぐ配布のタスクでは、決定のとおりRustの標準の初期化を使い、旧版との差を認めてよい。
  - 旧Pythonが子へ足す`LC_CTYPE=C.UTF-8`は起きない。旧版は`LC_ALL=C`をexportしてからhelperを起動するため、旧Pythonのlocaleの強制が働かない。子の環境の集合の比較で確かめる。
  - `strerror`の文は、Linuxは基準のglibc 2.39の固定表、MacはCIのmacOSの`strerror`を使う。表に無いerrnoが出たときは、差を認めて記録する。
  - bashのERRの行番号は旧版と同じ番号を出す(差を認めない)。
- 09:58と起動時の警告・`LINENO`: bashが環境から読み込んで動きを変える変数(`FUNCNEST`・`GLOBIGNORE`・`EXECIGNORE`・範囲の中の`BASH_COMPAT`・`TMOUT`など)は、効果を再現せず、比較の入力に使わない。
  - 対象の一覧は、bash 5.2.21の`variables.c`の初期化と`sv_*`の代入の処理から作り、比較器に固定する。一覧は`native/ci/diff_snapshot_fixtures/bash_behavior_vars.json`に固定した。
  - 起動時の警告(setlocale・`SHLVL`・範囲外の`BASH_COMPAT`・整数でないか閉じた番号の`BASH_XTRACEFD`)と子の環境へ渡る値は、これまでの決定どおり再現する。
  - 子の環境の`LINENO`は、旧bashが子の環境を最後に組み直した行になる。Rustは旧版の行を各起動場所で渡して合わせる。`EPOCHSECONDS`・`EPOCHREALTIME`は子の起動時刻にする。

```text
旧 diff-snapshot.sh ──┐                     ┌─ 終了値・標準出力・標準エラー
(bash+旧helper)       ├─ 同じ物理入力 ────→ ├─ Markdown・patchの生バイト
diff_snapshot_contract ┘                     └─ 入力の無変更・公開状態・子の終了
```

APIは [native/README.md](../native/README.md#diff-snapshotの全モードs3d)、比較の流し方と手元実測は [testing.md](testing.md#s3dの比較)に記す。

### 残り5本の解析補助(R4A)

[Issue #471](https://github.com/Yuki-Maeda-valour/workflow/issues/471)で、旧Pythonの5本を、開発用Rustソースへ移した。
5本は、`resolve-task-store`・`candidate-keys`・`host-argv`・`loop-task-text`・`loop-child-output` である。
製品CLIの登録表・help・配布・既存呼出元(`loop.sh` など)は変えていない。製品の登録表にも配る実行物にも入っていない。

- 検査用の入口は、専用example `r4a_rest_contract` だけである。`commands/mod.rs` の `COMMANDS` へは足していない。
- 旧版は変えていない。Rustの出力と終了値は、旧Pythonと同じバイト列にする。
- 契約の正本は、Issue #471の設計v20である。ここには要点だけを書く。
- 本体からPythonや外部コマンドを起動しない。

| 対象 | 要点 |
|---|---|
| `resolve-task-store` | YAMLは読まず、解析済みの値を検査する。省略・null・空文字は `file`。値の拒否とJSON構文の拒否を区別する |
| `candidate-keys` | 5つの状態の直下のファイルを集める。末端のリンクは除く。本文は厳密なUTF-8。NFCはUnicode 13、空白はPythonの規則 |
| `host-argv` | 許可する引数の集合は閉じている。先頭の `--` を1個だけ除く。重複の判定の順は旧版のまま。終了20。値を診断へ出さない。ホストは起動しない |
| `loop-task-text` | `taskinfo`・`holdcount`・`holdcode` の3つ。UTF-8は置換で復号し、BOMは1個だけ除く。`taskinfo` は、コードフェンスの外のヘッダーの行を見る。`holdcount` と `holdcode` は、各追加修正記録の節の中で、コードフェンスの外の行を見る |
| `loop-child-output` | `result`・`permlog`・`origin-json` の3つ。JSONは旧版の規則。部分出力と部分集計も旧版のまま。permlogだけ、1 MiB・10000行の上限と、リンクを辿らない読取りを持つ |

共通の部品:
- 状態名は `resolve_task_dir::state_file` を再利用する。コードフェンスは `task_digest::normalize::fence_flags` に方針の引数(`FencePolicy`)を足した。
  - `task_digest` の `body` は厳密な方針のままで、出力は変わらない。
  - 5本のうち2本は、緩い方針を使う。
- C0aの入出力型を使う。ただし、出力の失敗を一律に終了1へ変えない。旧Pythonの二段のバッファ(文字の層と書き込みの層)の動きを再現する。
- permlogにC0bの保持実体と検査付き読取りを直結しない。旧版にない属性検査・期限・EOFまでの読取りを増やさないためである。
  - 親と末端を `O_NOFOLLOW` で1段ずつ開く。宣言された大きさだけを読む。
  - 読んだ後の `fstat`・1バイトの追加の読取り・属性の比較の順は、旧版のまま。親は再検査しない。
  - 量は `Budget::check_file_bytes` と `add_items` で数える。
- JSONの重複キー・任意の大きさの整数・浮動小数点・孤立したsurrogate・Python 3.10の文字表現は、旧版のまま保つ。
- 起動時に閉じた標準のfd(0〜2)は、Rust標準の実行時が `/dev/null` で開き直す。fdを記録する部品は持たない。旧版とは別の固定期待で比べる(下の決定7)。
- `strerror` の表は、基準の機械の表を持つ(下の決定7)。基準の機械は、Linuxが CI の Ubuntu 24.04 のglibc、MacがCIのmacOSである。
  - Linuxの表(範囲の外は `Unknown error N`)は、作業機の glibc 2.35(Ubuntu 22.04)で生成した。
    - CIの Linux x86_64(Ubuntu 24.04)と Linux arm64 の旧版の `os.strerror` とは、一致した。commit ab0b9ab の push 用 CI([Native run 43250661920](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/43250661920))のログに `strerror の表: 比較機の旧版の文と一致` がある(必須 case 2034 件の時点)。
  - Macの表は、Apple Libc `Libc-1725.40.4` の `errlst.c` から生成した(範囲の外は `Unknown error: N`)。CIの Mac x86_64 と Mac arm64 の旧版の `os.strerror` とは、一致した(同じ CI のログ)。
  - Macでも、OSの `strerror` は使わない。表は、errnoの文が出るすべての所で使う。
- `PYTHONOPTIMIZE` と不正な `PYTHONHASHSEED` は、旧版どおり再現する(下の決定5)。

#### 認めた旧版との差と、比較の前提の外(利用者の決定の範囲)

次の7つの決定の範囲だけである。範囲を超えて足さない。広げる必要が出たら、止まって聞く。
時刻は日本時間である。「委任」は、利用者の委任で全体の管理担当が決めたものである。

1. 文字コードの設定だけによる差(2026-11-11 15:53の決定。22:24に全コマンドへ広げられた)。
   - `PYTHONIOENCODING`・`PYTHONUTF8`・`PYTHONCOERCECLOCALE`・locale・ファイル名の文字コード設定だけに由来する解釈は、UTF-8と `surrogateescape` に固定する。Rustはこれらの設定を読まない。
   - 標準エラーのerror handlerは、旧版の既定どおり `backslashreplace` を保つ。
   - 出力・読取り・パス・引数・環境変数に当てる。OSや外部へ渡す生バイトは変えない。
   - ソースが明示したUTF-8の厳密な復号と置換、JSON自身の判定は変えない。
   - 未知のcodecなどで旧Pythonが起動に失敗するときも、Rustは通常どおり動く。設定ごとの別の期待で検査する。
2. Pythonの起動失敗(`Fatal Python error`)の診断の `Current thread` の値(2026-11-11 17:45の決定。17:26の標準入力だけの決定を含む)。
   - 値は比べず、位置と形式(`0x` と小文字16進16桁、診断に1回)だけを検査する。診断に `Current thread` の行が無い条件では、全文を比べる。
   - 対象は、条件を確かめた必須caseだけである。ほかの行・標準出力・終了値は全文を比べる。
   - Rustの値は、実行スレッドの `pthread_self()` に当たる値から作る。
   - 全移行コマンドに当てる決定である。実装と検査は、この5本だけで行った。
3. 診断に出る旧版の実行環境のパス(2026-11-11 17:58の決定・21:35の拡張・22:26と22:38の追加)。
   - 旧スクリプトと呼出名、旧版を動かすPythonの標準ライブラリなど導入先のパスは、固定のファイル名にして比べる。
   - 導入先のフレームの行番号とソースの行は、本家のCPython 3.10.11の値に合わせる(22:26)。標準ライブラリの中身が本家と違うPythonでは、そのcaseを失敗にする(成功にもskipにもしない)。
   - 書き込みが途中のバイト数までしか通らない条件(22:26)。
     - 故障のない旧版の出力で、実行環境のパスを固定名に置き換える。
     - それを同じバイト数で切ったものを、Rustの期待にする。
     - 終了値と標準出力は、旧版に合わせる。
   - 固定名に置き換えて短くなった出力に、書き込みが途中までしか通らない故障を当てるとき(22:38)。
     - 旧版の書き込みを固定名に置き換えた上で、同じ故障を当てた結果を、Rustの期待にする。
     - 置き換えた書き込みが切れないときは、故障の無かった旧版の結果(出力・終了値・標準出力)に合わせる。
     - このときの、故障ありの旧版との終了値の差(例: 120と1)を認める。
     - 両方が切れるときは、22:26のとおり、置き換えた出力を同じバイト数で切ったものを期待にする。
   - 利用者が渡したパス・作業場所のパス・例外本文のパス・ほかの可変の値には広げない。
4. 旧Pythonの起動を変える環境変数と、SIGINT・自分自身を指すパス(2026-11-11 22:31の決定。22:35に全コマンドへ)。
   - `PYTHONUNBUFFERED` と `PYTHONINTMAXSTRDIGITS`(有効な値の効果と、不正な値の起動の失敗)は、旧版どおり再現する。
   - `PYTHONPATH`・sitecustomize・利用者のsiteの.pth・`PYTHONHOME`・`PYTHONWARNINGS`などと、argparseの文の翻訳ファイルの効果は、比較の前提の外にする。
   - SIGINTでの中断は、信号で終わること・終了値・最後の行 `KeyboardInterrupt`・それまでの標準出力・子を残さないことを比べる。途中の呼出履歴の行は比べない。SIGTERMは全バイトで比べる。
   - 自分自身を指すパス(`/proc/self`・`/dev/fd` など)は、比較の前提の外にする。
5. 22:31の一覧に無いPythonの環境変数(2026-11-12 00:28の決定)。
   - Python本体の設定・計測・診断のための変数(`PYTHONMALLOCSTATS`・`PYTHONPLATLIBDIR`・`PYTHONWARNDEFAULTENCODING`・`PYTHONPYCACHEPREFIX`・`PYTHONEXECUTABLE` など)の効果は、比較の前提の外にする。
   - `PYTHONOPTIMIZE`(有効な値と不正な値)と不正な `PYTHONHASHSEED` は、旧版どおり再現する。
   - 記憶域の不足は、比較の前提の外にする。
6. 処理系の資源の上限(2026-11-12 00:42の決定。委任)。
   - `RLIMIT_AS`・`RLIMIT_NOFILE`・`RLIMIT_CPU`・`RLIMIT_STACK` などで失敗の境目が決まる条件は、比較の前提の外にする。比較器は設定せず、受け継いだ値を記録する。
   - `RLIMIT_FSIZE` などの書き込みの故障は含めない(これまでどおり比べる)。
7. 起動時に閉じた標準のfdと `strerror`(2026-11-12 08:55の決定。委任)。
   - 閉じた標準のfd(0〜2)は、Rust標準の実行時が `/dev/null` で開き直す。開き直しの差を認める。その後の動きは旧版に合わせる。旧版と別の期待で検査する。
   - `strerror` の文は、基準の機械の表をRustが持つ。基準の機械に無いerrnoの差は認めて記録する。

進め方の決定(契約ではない)。
- 2026-11-12 11:57(全体の管理担当): 共有ファイルは、各担当の作業ブランチで並行して編集してよい。共有ファイルへの変更は、できるだけ足すだけにする。
- 同日 12:59: 新しいコマンドの比較は、`build` と `verify-universal` に入れず、コマンドごとの必須ジョブで流す([testing.md](testing.md#4-種類の-ci-と成果物))。
- どちらも、設計v17〜v20に反映した。

保持した本文を `python -c` で動かす既存の `loop.sh` の方式は変えていない。Rustの配布時に、保持本文をどう検証して起動するかは未決である。

APIは [native/README.md](../native/README.md#残り5本の解析補助r4a)、検査の手順と件数は [testing.md](testing.md#残り5本の解析補助の比較r4a)に記す。

### 候補の採用と改名(R4C)

[Issue #478](https://github.com/Yuki-Maeda-valour/workflow/issues/478)で、旧`adopt-candidate.py`(候補を進行中の名前へ採用する処理)を開発用Rustソースへ移した。
製品CLIの登録表・help・既存呼出元・版・`CHANGELOG.md`は変えていない。製品の登録表にも配る実行物にも入っていない。

- 入口は`cli/examples/adopt_candidate_contract.rs`だけである。`cli/src/commands/adopt_candidate/`が、引数・計画・流れ・診断・出力・検査用の注入を受け持つ。OS操作は`platform/src/adopt_candidate.rs`に置く。
- 契約の正本は、Issue #478の本文(維持する契約・Task 2.1の接続表)である。ここには要点だけを書く。
- 旧版は変えていない。Rustの出力・終了値・残存物は、旧Pythonと同じにする。差は下の一覧にあるものだけである。

契約の要点:

| 区分 | 要点 |
|---|---|
| 引数 | `--root`・`--expect-sha256`・位置引数の候補は必須。`--name`・`--accept`・`--unattended`は任意。短縮・重複・`--`・usageとhelpの折返し・端末幅は、旧`argparse`(Python 3.10)に合わせる。`--unattended`は、何も変えずに拒否する |
| 名前 | 候補は`候補_{名}.md`。採用名の空・`/`・`\`・NUL・改行・`.`・`..`を拒む。rootと候補は旧`Path.absolute()`の字句だけで扱い、OSでリンクを解決しない |
| 候補の読取り | rootと親を、各段リンクを辿らずに開く。末端は`O_RDONLY\|O_NOFOLLOW\|O_NONBLOCK`。開いた後に、通常ファイルで宣言サイズが8MiB以下かを見る。読む単位は最大65536バイトで、宣言サイズ+1まで読む。読んだ後にdev・ino・大きさ・mtime・ctimeと実際に読んだ長さを照らす |
| SHAと候補解析 | 保持するSHAは小文字16進64桁で、本文と一致すること。UTF-8 strictの本文を候補解析へ渡し、`skipped`と`skipped-malformed`だけを拒否する。ほかの指摘は、元の順のまま`warnings`へ返す |
| 衝突 | 候補・進行中・完了・保留・中断の順に、リンクを辿らない`stat`で調べる。元の名前だけ除く。存在する種類を問わず拒否し、不在以外の失敗は握りつぶさない |
| 無人実行 | 入口と、改名の直前に、環境の印を確かめる。印があれば、何も変えずに拒否する |
| Git | rootと全祖先の`.git`の有無を調べる(壊れたリンクも数える)。無ければ、事前検査も追跡の判定もしない。あれば、事前検査(60秒)・`rev-parse --show-toplevel`・`ls-files --error-unmatch`の順に流す。事前検査が非0なら、stderrをUTF-8 replaceで読み、`git の事前検査に通らない: `へ付けて止まる(成功時の出力は捨てる)。`rev-parse --show-toplevel`が非0でも止まる。`ls-files --error-unmatch`が非0なら、未追跡として扱う |
| Gitの起動 | 全`GIT_`を環境から除き、旧版の4変数(`GIT_NO_REPLACE_OBJECTS`・`GIT_NO_LAZY_FETCH`・`GIT_OPTIONAL_LOCKS`・`GIT_TERMINAL_PROMPT`)を足す。旧`SAFE_GIT_PREFIX`を同じ順序で付け、パスはliteral指定にする。子の作業場所は、保持したrootのfdから決める。stdinは継承し、stdoutとstderrだけ捕捉する。各Gitは30秒で打ち切り、直接の子をkillしてwaitする |
| 追跡済みの採用 | 改名前のindexを`ls-files --stage -z`で1件だけ読む(modeは100644か100755・stageは0・OIDは小文字16進40〜64桁)。`git mv`の後に、本文・dev/ino・改名先のindexのmodeとOIDを、改名前へ照らす。未ステージと部分ステージの本文を混ぜない |
| 未追跡の採用 | Linuxは`renameat2`の`RENAME_NOREPLACE`を使う。関数が無い・ENOSYS・EINVALのときだけ、排他的なlinkとunlinkへ移る。Macはlinkとunlinkの経路だけを使う |
| 失敗時の保全 | link直後の確認で先の実体が違うか、statに失敗したときは、先を削除せず残す。元を読み直して確認した後だけ、元をunlinkする。その途中の失敗では、自分が作った先とdev/inoが一致するものだけを削除する。他者の実体と、巻戻しの失敗は残す。元の削除の後の不一致は、自動で戻さない |
| 出力 | 正常時は`path`・`tracked`・`sha256`・`warnings`の順のJSON(`ensure_ascii=False`)とLFで、終了0。捕捉する失敗は`候補の採用を停止: `に続けてstderrへ出し、終了2。引数の誤りは旧版どおり |
| SIGINT | 受け取ったら、直接の子を最大0.25秒待ち、終わらなければkillしてwaitする。最後の行`KeyboardInterrupt`を書き、SIGINTで終わる。SIGINTを無視して起動されたときは、旧Pythonと同じく何も入れない。linkの後の元の読み直しからunlinkの直後までは、旧版の`try`と同じ区間である。ここで届いたものは`KeyboardInterrupt`として扱い、自分が作った先を戻して、停止の文と終了2にする(unlinkの直後の窓では、候補の最後の名前を消しうる。旧版と同じ) |

- 同じ利用者権限で環境の印を消す操作と、最終確認からrename・unlinkまでの間の書き込みは、完全には防げない。この限界は旧版のままで、強い保証へ書き換えない。
- linkとunlinkは原子的ではない。link後に強制終了されると、両方の名前が残りうる。これを成功とは扱わない。
- `unsafe`は`platform/src/adopt_candidate.rs`の安全な関数の中だけに置く(子の`pre_exec`・信号・fdの印・自分の実行ファイルのパス・SIGINT)。`cli`は使わない。
  - 検査専用入口`adopt_candidate_contract`は`#![deny(unsafe_code)]`で、`main`の前に起動前の記録を残す初期化子(S3Dのexampleと同じ形)の1項目だけを許す。
  - `rustix`の機能と依存の版は増やしていない。

#### 依存部品への接続

事前検査(#472のS3D)と候補解析(#471のR4A)は、複製せず、既存の部品を`#[path]`で取り込んでつなぐ。取り込むのは検査専用入口(example)だけで、製品の入口には入れない。

| 旧版 | Rustの接続 | 理由 |
|---|---|---|
| `bash`で旧`diff-snapshot.sh --cwd <root> --precheck`を起動する(60秒・空でないときだけ`--accept`) | 自分の実行物を、`argv[0]`を`diff-snapshot.sh`にして直接の子として起動する。子は`argv[0]`が完全に一致するときだけ、`main`の最初でS3Dの入口`diff_snapshot::main_entry`へ入る。60秒の期限・時間切れの表示・直接の子のkillとwait・環境・cwd・stdinは、Gitの子と同じ専用の起動で旧版に合わせる | 同じプロセスで呼ぶと、期限での直接の子の回収と、SIGINTの0.25秒の待ちを旧版と同じにできない。隣の別の実行物を起動する形は、隣が無い状態と、旧bashの起動の警告を親で作る難しさを生む。製品で1つの実行物に両方が入る形に近く、「隣が無い」状態が起きない |
| `candidate-keys.py`の`check_text(本文, None)`を、`importlib`で読み込んで呼ぶ | `candidate_keys::check_text`を、UTF-8 strictで読めた本文のUnicodeの符号位置の列で呼び、戻りの`problems`を元の順のまま移す。移すのは辞書(キーの順)・文字列・配列だけで、ほかの型が来たら内部の失敗として止める | 取得済みの本文の解析だけを再利用する。R4C自身の文字コードの設定と入出力の故障を、#471のCLIの動作へ置き換えない。`check_text`の経路は`take_sigint`を呼ばず、R4Aの信号の処理を入れない |

- 自分の実行物のパスは、起動したとき(作業場所を変える前)に決める。`/proc`に頼らない。Linuxは`getauxval(AT_EXECFN)`、Macは標準ライブラリの`current_exe`を、起動したときの作業場所で絶対パスにする。決められないときは、停止の文と終了2にする。
- OS部品の子の起動は、実行するパスと`argv[0]`を分けて渡せる(`run_in_dir_with_executable`)。この経路はPATHを探さず、ほかの実行物や旧shellへ切り替えない。
- 読めない親フォルダ・権限の無い作業場所・消えた作業場所の扱いは、旧版と同じである(#616)。本体を相対パスで起動したときの差だけは、下の[承認済みの差](#r4cに限る承認済みの差)の10にある。
  - 旧版もRustも、`/`から1段ずつ読み取り用に開く。通れるが読めない親(所有者でない人から見た0711など)の下では、両方とも`[Errno 13] Permission denied: '<その段の名前>'`と終了2で止まる。
  - 起動したときの作業場所は、引数が絶対パスなら使わない。作業場所が消えていても、権限が無くても、採用は進む。引数が相対パスで、作業場所が消えていれば、両方とも止まる。
- 受け継いだfdは、`/proc/self/fd`(Macは`/dev/fd`)が読めないときも、旧`subprocess`と同じ上限まで閉じる。
- 取り込んだS3DとR4Aの部品の単体検査は、R4Cのexampleの単体検査から外す(`--skip`)。それぞれのexampleの単体検査(ジョブ`quality`の`quality()`。S3DのMacは`s3d`ジョブの型検査)に残す。

#### R4Cに限る承認済みの差

出典は#478の追加修正記録と、2026-11-11〜11-12の利用者決定である(全コマンド共通の決定を含む)。10だけは#616(2026-12-30)が出典である。
旧版・旧テストの通常比較は変更しない。ほかのコマンドの承認差は流用せず、ここにない差は認めない。
差のあるケースは、旧版とRustの個別期待のそれぞれに一致することを確かめ、通常の一致件数に数えない。

1. 旧版の実行環境のパスは、固定のファイル名にする(11-11 17:58・21:35・22:26・22:38)。
   - 対象は、旧スクリプト自身の呼出名(`adopt-candidate.py`)・旧Pythonの標準ライブラリ(`argparse.py`・`pathlib.py`・`re.py`)・事前検査の時間切れの表示の引数列にある旧`diff-snapshot.sh`のパス1要素・中継したBash診断の先頭の呼出名(固定名`diff-snapshot.sh`)である。
   - 標準ライブラリの行番号とソース行は、本家CPython 3.10.11の値に合わせる。比較器は、比較の前に、呼出履歴に出るファイル(3つ)のSHA-256を本家の値と照らし、違えば全体を失敗にする(成功にもskipにもしない。`verify_old_python`)。
   - 途中のバイト数までしか通らない書き込みの故障では、故障のない旧版の出力の固定名への置き換えを、同じバイト数で切ったものを期待にする。置き換えた書き込みが切れないときは、故障のない旧版の結果に合わせ、終了値の差(例: 120と1)を認める。
2. 旧Pythonが起動時に落ちる診断の`Current thread`の値は、一致を求めず、位置と形式だけを検査する(11-11 17:45)。対象は、標準入力・標準出力・標準エラーがディレクトリの条件である。
3. Pythonの文字コード設定だけで変わる差は、UTF-8と`surrogateescape`へ固定する。標準エラーの`backslashreplace`と生バイトは保つ(11-11 22:24)。
   - 未知のcodec名や、文字コードでないcodecによる旧Pythonの起動失敗は、Rustでは起きない。
   - `PYTHONIOENCODING=ascii`・`latin-1`のhelp出力失敗は、旧版は終了1、Rustはhelpを出して終了0とする個別期待に固定する。
   - stdoutのエラー処理がstrictになるUTF-8のlocale(`en_US.UTF-8`・`ja_JP.UTF-8`)では、UTF-8でない名前を含むJSONを書けず、旧版は改名の後に終了2になる。Rustは生バイトのJSONを出して終了0とする。localeが入っていない機械では、名前と理由を付けて未実施にする。
   - 整数の変換の上限・端末幅・出力のバッファ・再帰の上限・入出力の故障・標準入力がディレクトリの起動失敗は、旧版に合わせる。
4. 旧Pythonの起動を変える設定の効果は再現せず、比較の前提の外にする(11-11 22:31・11-12 00:28・00:42)。
   - `PYTHONPATH`・`sitecustomize`・`PYTHONHOME`・`PYTHONWARNINGS`・`PYTHONMALLOC`などと、`PYTHONMALLOCSTATS`・`PYTHONPLATLIBDIR`などである。
   - `PYTHONUNBUFFERED`・`PYTHONINTMAXSTRDIGITS`・`PYTHONOPTIMIZE`・不正な`PYTHONHASHSEED`は、旧版どおり再現する。
   - 記憶域の不足・自分自身を指すパス(`/proc/self`など)・`RLIMIT_AS`・`RLIMIT_NOFILE`・`RLIMIT_CPU`・`RLIMIT_STACK`で失敗の境目が決まる条件も前提の外にする。`RLIMIT_FSIZE`の書き込み故障は比べる。
5. 旧版が起動する道具をRustが起動しない差(11-11 23:19)。
   - `bash`がPATHに無いとき、旧版は`[Errno 2] No such file or directory: 'bash'`で終了2になる。Rustは`bash`を起動しないので、採用に成功する。GNUの道具がPATHに無いときも同じである。
   - 旧`diff-snapshot.sh`が無い・読めないとき、旧版は`bash`の文を`git の事前検査に通らない: `へ付けて終了2になる。Rustは採用に成功する。
   - 旧`candidate-keys.py`など(`task-digest.py`を含む)が無い・壊れているとき(E23。3条件)、旧版は`FileNotFoundError`か`SyntaxError`で止まる(#400の決定D5: 製品からPythonへの依存を無くす)。Rustは採用に成功する。
   - 旧版の停止とRustの採用を、それぞれ個別期待に固定する。補助がそろった旧版と同じ結果になることも確かめる。
6. 道具の版とsetlocale(11-12 00:35)。
   - 基準は、Ubuntu 24.04の版(bash 5.2.21・coreutils 9.4・findutils 4.9.0・sed 4.9)である。基準と違う版の文面と`SHLVL`の差を認める。
   - 比較器は版を確かめる。版に依る欄を持つケースだけが、基準と違う機械でLinuxは失敗、Macは未実施になる。
   - bashのsetlocale警告は、旧版が出す条件でRustも出す。差は警告の文の言語だけである。
7. 子の環境に、旧版の処理系やOSの部品が足す値(11-12 02:41・08:55)。
   - Macの旧Pythonが足す`__CF_USER_TEXT_ENCODING`は再現せず、子の環境の比較から外す(値と有無を記録する)。
   - 旧Pythonのlocaleの強制が環境変数だけで決まるときの`LC_CTYPE=C.UTF-8`と警告は再現する。入っているlocaleで変わるときだけ、差を認める。
8. 起動時に閉じた標準のfd(0〜2)と`strerror`(11-12 08:55)。
   - 閉じたfdは、Rust標準の初期化が`/dev/null`(読み書き)で開き直す。旧Pythonは閉じたまま動き、`sys.stdout`・`sys.stderr`が`None`になる。この差を認め、群E24(36ケース)の個別期待で検査する。
   - 経路は、採用の成功・停止・引数の誤り・help・追跡済みの成功と、事前検査の拒否の中継(`CLOSED_CASES`)である。閉じるfdの組は、経路ごとに0・1・2・(1,2)・(0,1,2)などである。
   - 期待は、前例(R4G〈決定名`rust-std-fd-reopen`〉・R4Aの残り5本)と同じ作り方である。S3I-Aは、閉じたままの旧版とRustを別々の固定期待で照らし、互いには比べない点が違う。
     - Rustの期待は、閉じたfdを`/dev/null`にして流した旧版の結果(終了値・標準出力・標準エラー・作業ツリーの全部)とする。閉じたまま流したRustが、これと全部で一致することを求める。
     - 閉じたまま流した旧版は、旧版の個別期待(終了値と、出た文の全体のバイト列)に固定する。何も閉じない旧版は、固定の文と一致することも確かめる。成功・停止・引数の誤り・helpは全文で一致させる。追跡済みの拒否は、中身が旧版の事前検査の出力なので、終了値・空の標準出力・停止の文の先頭(`候補の採用を停止: git の事前検査に通らない: `)だけを固定する。
     - 旧版の動きの例(閉じたままの旧版)。標準エラーを閉じたとき、停止の文は標準出力へ回る。標準エラーを閉じたとき、引数の誤りは使い方の部分だけが標準出力に出て、終了1になる。標準出力を閉じたとき、helpは標準エラーへ回る。標準出力と標準エラーの両方を閉じたとき、helpは終了1になる。
   - 追跡済みの経路の旧版は、rootのパスの階層の偶奇でも結果が変わる。ケースは偶数と奇数の両方で流す(`closed_expectation`・`old_root_fd`)。
     - 旧`directory()`は`/`から1段ずつopenとcloseを繰り返す。保持するrootのfdは、空いている小さい2つの番号a<bの一方を交互に使い、階層が偶数ならa、奇数ならbになる。
     - rootのfdが1か2になると、子の中で標準出力・標準エラーのpipeがその番号へ上書きされる。起動の前処理(`fchdir`)が失敗し、`Exception occurred in preexec_fn.`の停止の文で終了2になる(成功の経路でも止まる)。
     - この規則はLinuxの本家3.10.11で確かめた。Macは同じ規則で照らし、違えば失敗にする(未確認。PRのCIで確かめる)。
   - errnoの文は、LinuxではCIのUbuntu 24.04のglibcの基準の表(131件)をRustが持つ。MacはOSの`strerror`(旧Pythonと同じ関数)を使う。
     - 表に無いerrnoの差は認めて記録する。Macの実装は旧Pythonと同じ関数なので、この差を生まない。
     - 比較器は、比較の前に、旧Pythonの`os.strerror`を基準の表(Linux 131件・Mac 12件)と照らし、違えば全体を失敗にする(`verify_errno_baseline`)。
     - CIのglibc 2.39・macOSとの照合は未確認である(PRのCIで確かめる)。
9. 競り合いで結果が変わる場面(11-12 06:58)。順序を決めて流すケースは全部を比べる。順序を決めないSIGINTは、旧版・Rustを各20回流し、結果の種類(終了値・残った名前・標準出力の有無・標準エラーの最後の行)を比べる(E17)。Rustの種類が、基準の集合(順序を決めた旧版の種類と固定の3種類)と、旧版の標本の種類の和に収まることを求める。時間で変わるので、標本の種類と回数は記録する。
10. 作業場所の親に通る権限が無い場所からの、本体の相対パスでの起動(#616。2026-12-30)。
    - 旧版は、LinuxでもMacでも、採用の処理が始まる前に異常終了する。形はOSで違う。
      - Linux: 旧Pythonは本体を開けず、`can't open file`の文と終了2で終わる。
      - Mac: 旧Pythonは本体を開けるが、`import argparse`の行で`PermissionError`になり、Tracebackと終了1で終わる。
    - Rustの実行物は、どちらのOSでも同じ場所から起動できる。Gitの外の候補は採用に成功する。Gitの中の候補は、事前検査のために自分を子にできず、`[Errno 13] Permission denied: 'diff-snapshot.sh'`と終了2で止まる。
    - 出典は、全体の管理担当がこの単位に示した決まりである。旧版の側が異常終了で、Rustの側の検査が緩まない差は、件数を固定した比較に入れ、設計とIssueに書けば認めてよい。
    - 認める理由は2つである。旧版は異常終了であること。Rustは指定された候補だけを改名し、確かめ(SHA-256・上書きの禁止・Gitの事前検査)を1つも省かないこと。
    - 群E25の2ケースの個別期待で、LinuxとMacの両方を検査する。Macへ広げたのも、全体の管理担当の回答である(2026-12-30)。

比較の前提の外(差として認めるのではなく、条件が旧版に無い):
- 動き始めた後に、自分の実行物が消えた・置き換わった・権限が変わった。Rustは`[Errno <n>] <基準の表のstrerror>: 'diff-snapshot.sh'`を`候補の採用を停止: `へ付けて終了2で止まり、成功にしない。
- 自分自身を指すパス。`fexecve`などで`/dev/fd/N`として起動されたときの`AT_EXECFN`も含む(11-11 22:31)。
- 資源の上限で失敗の境目が決まる条件(上の4)。
- `bash`が4.0未満の機械。旧版の前提(bash 4.0以上)の外であり、承認済みの差には数えない。基準の機械のLinuxでは失敗、Macで用意できなければ名前と理由を付けて未実施にする。

全コマンドの決定の当て方:
- 22:31(旧Pythonの起動を変える設定・SIGINT・自分自身を指すパス)と00:28(書き込みの途中の失敗・22:31の一覧に無い変数・記憶域の不足)は、比較器の群へ当てた。
- 06:58(競り合い・実行時刻で変わる値・実行ごとに変わるプロセス番号)は、順序を決めない場面にだけ当たる。順序を決めた場面は全部を比べる。
- 09:58と14:24のbashの変数の決定は、事前検査の部品(#472)を通じて当たる。R4C自身はbashの変数を読まない。
- 上の決定の範囲を超える差が必要になったときは、止まって聞く。

進め方の決定(契約ではない)。
- 2026-11-12 11:57: 共有ファイルは、各担当の作業ブランチで並行して編集してよい。足すだけにする。
- 同日12:59: R4Cの比較は、`build`と`verify-universal`に入れず、必須ジョブ`r4c`と`r4c-universal`で流す([testing.md](testing.md#r4cの比較))。

APIは [native/README.md](../native/README.md#候補の採用と改名r4c)、比較の流し方と件数は [testing.md](testing.md#r4cの比較)に記す。

### environment-guardの設定とスクリプトの比較と内部reader(S2E)

[Issue #470](https://github.com/Yuki-Maeda-valour/workflow/issues/470)で、旧`environment-guard.py`(以下、旧guard。無人ループを始めたときと今で、設定とスクリプトが同じかを比べるスクリプト)の9コマンドと、`host-check.py`が使う内部reader(保持した控えから設定・部品・方針の値を読む3つの関数)を、開発用Rustソースへ移した。
#470では、製品CLIの登録表・help・既存の呼出元・配布物・版・`CHANGELOG.md`を変えなかった(未登録・未配布で、配布は段階1b・プラグインv4.53.0のままだった)。D2(#542)で9コマンドを製品の`environment-guard`・`environment-guard-held`として登録して配り、`DEV_WORKFLOW_ENGINE=rust`の`loop.sh`だけが呼ぶ。内部readerは製品から使わない([D2の節](#loop-stateとenvironment-guardの配布d2))。

- 移した物: 9コマンド(`bootstrap`・`verify`・`read`・`exec`・`hook`・`verify-pair`・`host-paths`・`host-settings`・`host-allowlist`)と、内部reader3つ(`read_host_settings`・`read_components`・`component_policy_digest`)のRust API。
- 移していない物: R4H(`host-check.py`の移植)・R4P(`loop-permission.py`の移植)・D2(段階2の配布)の本体。`loop.sh`・3つのSKILL.mdの固定の読み込み器・`host-check.py`・`loop-permission.py`は、旧guardを使い続ける。
- 契約の正本は、Issue #470の本文である。ここには要点だけを書く。旧版は変えていない。Rustの出力・終了コード・控えは、旧Pythonと同じにする。差は下の一覧にあるものだけである。

入口と部品の境界:

| 場所 | 責務 |
|---|---|
| `cli/examples/s2e_contract.rs` | 検査専用の入口。9コマンドと、比較用の内部readerの隠しコマンド3つ(`reader-host-settings`・`reader-components`・`reader-policy-digest`)を動かす。`#![forbid(unsafe_code)]` |
| `cli/src/commands/environment_guard/` | 引数・出力・Pythonの値とJSON・文字列とパス・予算・ファイル操作・部品の木・記録・Git設定・控え・9コマンド・reader。製品の登録表には入れない |
| `platform/src/environment_guard.rs` | 安全でないOS呼出しを閉じる所。ディレクトリ一覧(本体は、#615から`listing.rs`)・`readlinkat`・排他作成・リンクを辿らない`chmod`・子の起動(`fork`と`execve`)・信号・利用者データベース・`main`より前の初期化 |
| `native/ci/check_s2e.py`ほか | 旧版との比較器(`s2e_commands.py`)・比較器自身の検査(`test_s2e.py`)・固定入力と固定期待(`s2e_fixtures/`) |

- `unsafe`は`platform`の中だけに置く。例外は、公開する`unsafe`関数`capture_inherited_sigpipe`(`#[doc(hidden)]`。展開した側の`static`からローダーが呼ぶ形でだけ使う)と、マクロを展開した側(検査専用入口とplatformのテスト)に生まれる`#[unsafe(link_section)]`の`static`である。外部のマクロの展開なので、`#![forbid(unsafe_code)]`には当たらない。`cli`の`environment_guard`は`unsafe`を使わない。
- 隠しコマンドは、検査専用の入口だけにある。`lstat`と`open`の間のような細かい競合を差し込むフックは、`cfg(test)`だけにある。製品の入口にも検査専用の入口にも、注入の入口は無い。

契約の要点:

| 区分 | 要点 |
|---|---|
| 9コマンド | 引数・短縮・重複・`=`・`--help`・未知引数・`type=int`の解析順・`COLUMNS`・usageの折返しは、旧`argparse`(Python 3.10)に合わせる。プログラム名は`environment-guard.py`に固定する。検査の失敗は`ERROR [environment-guard] <理由>`と終了コード20。`host-*`の3つは`ERROR [<固定コード>] ホスト設定を安全に検査できない`と20 |
| 控え | `version 3`のまま。旧版の控えをRustが照合し、Rustの控えを旧版と`host-check.py`の読み方が照合できる。新しい版・欄は作らない。`components`の無い旧形式も、旧版と同じ経路で照合する |
| 観測の順序 | 設定ファイル→設定フォルダ→利用者フォルダ→部品→一覧から足す部品→別名の付与→Git設定(後入れ先出し)。ホスト CLI の本体に入っているpluginの項目(idが`<名>@builtin`で`installPath`の鍵が無い。#634)は、観測するフォルダが無いので部品を足さず、一覧の記録にだけ残す。同じidの2件目以降は、版と`installPath`が同じで、`scope`が`user`・`project`・`local`の互いに違う値のときだけ通し(#634)、部品は1つにまとめ、一覧の記録には全部の件を残す。予算(項目10,000・1ファイル16MiB・総量128MiB・15秒)は観測1回ごとに新しく取り、旧版の`tick`と`reserve`の順に数える。親は1段ずつリンクを辿らずに開き、使った後に全段を照らし直す。照合のたびに控えを読み直す |
| Git設定の解析 | `include`の字面がある本文だけを、保持本文と一致してからGitで解析する(起動時の控えは必ず解析する)。標準エラーは捨て、作業場所は`/`。3秒・出力8MiB・項目10,000で打ち切る |
| 子の起動 | 旧Python 3.10の`subprocess`に合わせ、`fork`と`execve`で起動する(`Command`は使わない)。PATHの探し方・受け継ぐfd(0〜2だけ)・子で`SIGPIPE`と`SIGXFSZ`を既定へ戻す・信号のmaskの受け継ぎ・`SIGCHLD`無視時の戻り値を旧版に合わせる。fork後の子では確保・ロック・Rustの入出力を使わない |
| 親の信号 | `SIGPIPE`・`SIGXFSZ`は旧版と同じく無視する |
| SIGINT | 起動時に既定の扱いのときだけ、旧版の`KeyboardInterrupt`と同じ後始末をする(`exec`の子を最大0.25秒待ってから`kill`、Gitの子を`kill`)。最後の行`KeyboardInterrupt`を出し、信号で終わる。印は、予算の`tick`・`EINTR`・コマンドの正常終了の直後の3か所と、ブロックする待ちの前(`verify-pair`の`go`の待ちと`exec`・`hook`の子の待ち)で見る。印を見てから待ちに入るまでに届いた信号は待ちを`EINTR`で戻さないので、この2つの待ちは、`go`なら約100ミリ秒、子なら最大10ミリ秒の区切りで印を見直す(期限・出力・終了値は変えない。`go`の残りは、入口で決めた単調な時計の期限から区切りごとに計算し、区切りの回数では数えない。区切り1回がMacの`select`で延びても、合計は期限を大きく越えない)。無視されて起動されたときは何もしない |
| 起動時の失敗 | 旧Pythonが起動の時点で止まる経路を、旧版の起動の順に再現する。不正な`PYTHONHASHSEED`→不正な`PYTHONINTMAXSTRDIGITS`→標準入力がディレクトリ→標準出力がディレクトリ→標準エラーがディレクトリ(診断を書けず終了コード1)。診断は標準エラーへ書き、終了コードは1 |
| 受け継いだ`SIGPIPE`の控え | Rustの実行時は`main`の前に`SIGPIPE`を無視へ変える。旧版は、設定の段階の失敗の診断を、受け継いだ扱いのまま書く。そこで、`main`より前に受け継いだ扱いを読んで控える(Linuxは`.init_array`、Macは`__DATA,__mod_init_func`の初期化関数。書き込みも確保もしない。登録は、platformのマクロ`s2e_record_startup_state!`を展開した検査専用入口とplatformのテストの実行ファイルにある。D2(#542)の管理担当の回答 Q2 の A で、製品の`dev-workflow`の`main.rs`にも足した)。控えが無視でなければ、診断を書く前に既定へ戻す。標準エラーが読む側の閉じたパイプのとき、親が`SIGPIPE`を無視していれば終了コード1、既定なら信号13で終わる(旧版と同じ) |
| 再帰の深さ | 旧Python 3.10.12の数え方(Pythonの関数・Cの呼出し・比較のそれぞれ)を測って合わせた。入口の深さは、深さ990段の木が全コマンドで通り、991段は`host-allowlist`だけが落ち、992段は全部が落ちる(旧版と同じ)。コピーの木は992段が通り、993段が落ちる |
| guardのコピー(U2) | Rustの`bootstrap`は、同じ観測で保持した配布物の`skills/ship-task/scripts/environment-guard.py`のバイト列を控える。配布物に無いときは、出力フォルダを作る前に`ERROR [environment-guard] guard の配布元が配布物に無い`と終了コード20で止める。`verify-pair`は、最後に控えの隣のguardのコピーを読み直し、`--guard-sha256`と照らす |
| hook(U3) | 引数の検査・照合・パスの検査・保持値の確認までを旧版どおり行う。その後、判定器を実行せず、`ERROR [environment-guard] hook は R4P まで旧版の判定器で実行する`と終了コード20で止める |
| 内部reader | `reader.rs`のAPIが、Pythonの値と同じ意味の型(`PyValue`)か、旧版の例外と同じ型名・理由の文字列を持つエラーを返す。観測の範囲は旧版と同じ(`read_host_settings`は全体の照合の後に各設定を読み直す。`read_components`は部品の木だけ。`component_policy_digest`は控えのSHA-256と形だけで、ファイルシステムを観測しない) |

#### S2Eに限る承認済みの差

出典は#470の追加修正記録と、2026-11-11〜11-12の利用者決定である(全コマンド共通の決定を含む)。
旧版・旧テストの通常比較は変更しない。ほかのコマンドの承認差は流用せず、ここにない差は認めない。
差のあるケースは、旧版とRustの個別期待のそれぞれに一致することを確かめ、通常の一致件数に数えない。

1. U1(11-11 16:13。S2Eに限る)・22:24の全コマンドの決定: 文字コードの設定だけに由来する解釈(引数・環境変数・ファイル名・標準出力)を、UTF-8と`surrogateescape`へ固定する。標準エラーの`backslashreplace`と生バイトは保つ。
   - 子へ渡す`LC_CTYPE`の書き換えと`PYTHONCOERCECLOCALE`の2種類の警告は、U1・22:24の対象(文字コードの解釈)ではなく、08:55の決定の側である。D2(#542)の Q6 の A で、直接の形では旧版と同じに再現する。`environment-guard-held`は、旧版の`-I`と同じく読まない(D2の節)。
   - 旧版の標準出力はlocaleで変わる(`en_US.UTF-8`はstrict、`C.UTF-8`と`C`は`surrogateescape`)。差が出るのは、`en_US.UTF-8`でUTF-8でない引数を`host-allowlist`へ渡したときなどである。
   - 整数変換の上限・端末幅・buffering・再帰・入出力の故障は、旧版に合わせる。
2. U2(11-11 16:13): 配布物に旧guardが無い入力と、起動したguardが配布物のguardと違う入力(テストのような直接の起動)で、旧版は自分の`__file__`を控えて成功する。Rustは配布物の保持バイト列を使い、無ければ終了コード20。2回目の`bootstrap`で、旧版は1回目のコピーを読み直し、Rustはその時点の配布物を控える(信頼の起点の移動はD2が戻す)。
3. U3(11-11 16:13): Rustの`hook`は、旧版が判定器を実行する入力でも、確認の後に終了コード20になる。開発用ソースだけの差で、製品の経路には出ない。
4. U4(11-11 16:13)・22:31の決定: 捕まえない例外の`Traceback`の見出しの行と最後の行の間の途中の行(Pythonのファイルの所在・行番号・ソースの行)は再現しない。最後の行・因果の区切り・出力の順・終了コードは合わせる。
   - 22:31の決定に従い、`SIGINT`は、信号で終わること・終了コード・最後の行`KeyboardInterrupt`・それまでの標準出力・子を残さないことを比べる。当初の設計の「`SIGINT`ではtracebackを出さない」は、この形へ改めた。
5. U5(11-11 16:13)・22:31・00:28の決定: 基準の起動は、旧guardを`python3 -B <guard>`で直接起動した形にする。
   - Rustが読む`PYTHON*`は、D2の前は3つである(D2の Q6 の A で、直接の形は`PYTHONCOERCECLOCALE`も読み、子の`LC_CTYPE`と警告だけに使う。`environment-guard-held`は`PYTHON*`を読まない)。`PYTHONUNBUFFERED`と`PYTHONINTMAXSTRDIGITS`は、有効な値の効果と不正な値の起動の失敗を再現する。`PYTHONHASHSEED`は、値を使わず、不正な値の起動時の失敗だけを再現する(00:28の決定。簡単に再現でき、出力を変えるため)。
   - `PYTHONOPTIMIZE`は読まない。00:28の決定は「簡単に再現でき、出力を変えるものは再現する」である。旧guardは`assert`を使わず、`__doc__`を読まないので、この変数は出力を変えない。再現する物が無い。旧新が一致することを比較で確かめる(値`1`・`2`・`x`・空)。
   - ほかの`PYTHON*`(`PYTHONPATH`・`PYTHONHOME`・`PYTHONMALLOC`など)は、効果を再現せず、比較の前提の外にする(22:31・00:28)。
   - 読み込み器を経る起動では、旧版は`PYTHON*`を読まず、呼出しが深い。D2で起動の形を決めるときに検査する。
6. U6(11-11 16:13): Linuxのmuslの静的ビルドは、利用者情報を`/etc/passwd`とnscdからだけ引く。旧Python(glibc)はNSS(LDAP・sssdなど)も引くので、そこにだけある利用者の`~user`と、HOMEが無いときの`~`が違いうる。Macは旧版と同じ仕組みを使う。差はGitHubのCIでは出ない。NSSだけの利用者は未確認と記録する。
7. U7(11-11 16:13): 起動時に閉じた標準のfd(0〜2)は、Rust標準の初期化が`/dev/null`で開き直す。旧版は閉じたまま動く(`sys.stdout`・`sys.stderr`が`None`になる)。`exec`の子は、旧版は閉じたまま、Rustは`/dev/null`を受け継ぐ。コマンドごとの個別期待で検査する。
8. 11-11 17:45の決定: 旧Pythonが起動の時点で落ちる診断の`Current thread`の値は、位置と形式だけを検査する(標準入出力がディレクトリの条件)。ほかの全文・行の順・標準出力・終了コードは旧版に合わせる。設定の段階の失敗(`PYTHONHASHSEED`・`PYTHONINTMAXSTRDIGITS`)の診断は`Current thread`の行が無く、旧版と完全に一致するので、通常の一致に数える。
9. 11-11 17:58(21:35に広げた)・22:26・22:38の決定: 旧版の診断に出る旧版の実行環境のパス(旧スクリプト自身のパスと呼出名)は、固定のスクリプト名(`environment-guard.py`)にする。標準ライブラリの行番号が出る比較を足すときは、旧Pythonが本家CPython 3.10.11かを確かめ、違えば失敗にする。
10. 11-12 02:41の決定: Macの旧Python(CoreFoundation)が子の環境へ足す`__CF_USER_TEXT_ENCODING`は、Rustで再現しない。`exec`の子(`python3`・`bash`)とGit設定の解析の子の環境の比較から、この変数だけを外し、値と有無を記録する。ほかの変数・値・並びは旧版に合わせる。旧Pythonが足す`LC_CTYPE=C.UTF-8`のうち、環境変数だけで決まる場合は再現する。
11. 11-12 00:28の決定(差ではない): `RLIMIT_FSIZE`による`bootstrap`の書き込みの失敗(1バイトと20000バイト)は、00:28の決定より強く完全一致を求め、旧新の終了コード・標準出力・標準エラーの全体・出力先の名前を比べる(`run_fsize`)。差は出ず、通常の一致に数える。

全コマンドの決定(11-11 23:19、11-12 00:35・06:58・08:55・09:58・14:24)の当て方は次のとおり。
- 外部の道具は、同じ結果をRustの中で作れないものだけを起動する。S2Eが起動するのは、Git設定の解析の`git`と、`exec`の子(`python3`・`bash`。コマンドの役目そのもの)だけなので、この決定で変わる所は無い。
- S2E自身は`bash`のスクリプトを持たない。`bash`を起動するのは`exec`の子だけで、旧新とも同じものを起動する。Rustがファイルへ書く所(`bootstrap`のコピー・控え)の失敗は旧版に合わせる。
- 競り合いと時刻の決定(06:58)は、順序を決めない`SIGINT`にだけ当たる。順序を決めた場面は全部を比べる。
  - 管理担当の判断(2026-12-27。#540): R4Jの判断(2026-11-28)を、S2Eの`exec`・`verify-pair`の中断にも当てる。止まり所から0.5秒待ち、旧版が待ちに入った後に届くように`SIGINT`を送る。待ちに入る前に届く競り合いは比べない。比べる欄は変えない。
- bashの動きを変える変数の決定(11-12 09:58)は、当たらない。この決定は、旧bashスクリプトが環境から読む変数の扱いである。旧guardはPythonで、bashのスクリプトではない。`exec`の子の`bash`には、旧新とも呼出元の環境を同じに渡す。`BASH_ENV`・`ENV`は、旧guardが監視先のパスとして読む値(`default_specs`)で、固定入力(`gen_cases.py`)のケースで比べる入力に使う。
- 呼出元の環境に旧スクリプトの内部の変数と同じ名前があるときの決定(11-12 14:24)は、当たらない。旧guardはPythonで、環境変数として内部の値を持たない。子へ渡す環境は、呼出元の環境に決まった変数を足すだけである。
- 起動時の標準fd・`LC_CTYPE`・strerrorの決定(11-12 08:55)は、次のとおり当たる。
  - 閉じた標準のfd(0〜2)は、U7と同じ決定である(Rust標準の初期化が`/dev/null`で開き直す)。
  - 子へ渡す`LC_CTYPE`は、上の10項(環境変数だけで決まる場合は再現する)と同じである。
  - errnoの文(strerror)は、基準の機械(Linuxの`glibc`)の表を`errno_table.rs`が持って出す。muslのビルドでは、`musl_strerror_is_replaced_by_the_glibc_table`がglibcの表へ置き換えた文面を確かめる。
    - 表は、Python 3.10の`os.strerror`(glibc)から`gen_unicode_tables.py`が作る。どの版のglibcで作ったかは、生成の記録に無く未確認である。
    - 表の範囲はerrno 0〜140である(`errno_table.rs`)。表に無い番号(負の数と141以上)は`Unknown error N`を出す(`error.rs`の`strerror`)。固定期待(下の単体検査が比べる相手。作業機の`os.strerror`から作った`errno_cases.json`。1〜199)と比べていない番号は、0・負の数・200以上である。errno 0は表(0〜140)にあるが、固定期待には無い(`errno_cases.json`は1から始まる199件)。ほかの番号も、CIのUbuntu 24.04の旧Pythonと同じかは未確認である(下の項)。
    - 比較器に、範囲外のerrnoを出す項目は無い(`s2e_commands.py`・`check_s2e.py`にerrnoを扱う所は無い)。CIの`s2e`の比較は、比較のケースで実際に出るerrnoの文面だけをCIの旧Pythonと比べる。
    - Rustの単体検査`errno_cases_match_python_3_10_on_glibc`は、固定期待(`errno_cases.json`。1〜199の199件)と比べる。表の外の141〜199(59件)も、固定期待(glibcの`Unknown error N`)と比べて一致を確かめる。0・負の数・200以上は比べていない(未確認)。差が出たら、08:55の決定のとおり認めて記録する。
    - 表の全体が08:55の基準(CIのUbuntu 24.04のglibc)と同じかは未確認である。Ubuntu 24.04で、Python 3.10(CIと同じ3.10.11など)を使って`python3 -B native/ci/s2e_fixtures/gen_unicode_tables.py --check --errno-rust native/crates/cli/src/commands/environment_guard/errno_table.rs`を流せば確かめられる(スクリプトは3.10以外では止まる)。`build.py`・`check_s2e.py`・`test_s2e.py`・workflowは、このコマンドを呼ばない(CIでは流していない)。
    - 作業機(Ubuntu 22.04・glibc 2.35・Python 3.10.12)で、読み取りだけの同じ`--check --errno-rust`を流したところ、`errno_table.rs`と一致した(流す前後でファイルのSHA-256は同じだった)。24.04のglibcとの一致ではない。
    - Macは表を持たず、OSの`strerror`をそのまま使う(`error.rs`)。旧Pythonと同じOSの文面になる見込みで、Macでの一致は未確認である。
  - 待たずに書く設定のパイプで空きが無いとき(EAGAIN)の決定は、S2Eでは実機の満杯のパイプを比べない。Rustの単体検査が、偽の書き出し先でEAGAINを固定して確かめる(`output.rs`。番号はOSごと)。起動の途中に届く信号を比べる項目は比較器に無く(`s2e_commands.py`の項目の一覧で確かめる)、その場合の旧新の一致は未確認である。bashの項(ERRの表示・bashの部分の書き込みの失敗)は、旧guardがPythonでbashの部分を持たないので当たらない(`exec`の子のbashは、旧新とも同じものを起動する)。

#### 比較の前提の外

差として認めるのではなく、条件が旧版に無い物である(11-11 22:31・11-12 00:28・00:42)。
- 記憶域の不足と、自分自身を指すパス(`/proc/self`・`/dev/fd`など)。
- 処理系の資源の使い方で失敗の境目が決まる条件(`RLIMIT_AS`・`RLIMIT_NOFILE`・`RLIMIT_CPU`・`RLIMIT_STACK`)。比較器は設定せず、受け継いだ値を記録する。
  - 測った差: 旧版が通る最小の`RLIMIT_NOFILE`は深さ+15、Rustは深さ+17(深さ20・40・60で一定の差2)。理由は未確認で、Rustが走査中か起動時に余分に開く物がある、と推測している(実コードは読んでいない)。
  - `ulimit -n`の既定が小さい機械(Linuxの既定1024)では、深さ990前後の項目が`EMFILE`になりうる。作業機は1048576で、未発生。CIの値は未確認。
- 22:31の一覧に無い`PYTHON*`と、旧版の処理系が環境から読んで動きを変える変数。
- 旧版が待ちに入る前に届く`SIGINT`(`exec`・`verify-pair`の中断。2026-12-27の判断。#540)。
- `RLIMIT_FSIZE`の書き込み故障は、前提の外ではなく、比べる(11項)。

#### R4H・R4P・D2との引き渡し契約

S2E(#470)の時点の引き渡しである。R4Hの本体はR4H-1(#550)・R4H-2(#548)・R4H-3(#549)で、D2の本体は#542で作った。R4Pの本体は#601・#602で作った(製品の`hook`へはまだつないでいない)。

- 控え: 旧新が`version 3`の同じ形式を読み書きする。1回の実行の中で旧版とRustが同じ控えを交互に使える形にする。どの呼出しをどちらにするかは、D2の設計で決めて検査する。
- guardのコピー: Rustの`bootstrap`が控えるのは、配布物のPythonの`environment-guard.py`である(U2)。R4Hを製品へつなぐまで、`host-check.py`と固定の読み込み器は、控えの隣のこのファイルを照合して実行し続ける。
  - Rustの実行ファイル自身の信頼は、控えのguard欄に入れない。D2で、親が配布の`SHA256SUMS`で確かめたSHA-256を別に保持し、照らしたバイト列か実体そのものを起動する(パスを照らしてから同じパスを起動する形にしない)。
- 内部reader(R4H): `reader.rs`の3つのAPIを、R4Hが同じプロセスで呼ぶ。R4Hは返した値だけを使い、ファイルを読み直さない。
  - `host-check.py`の3か所の失敗の変換が同じ結果になることを、旧版を`host-check.py`と同じ深さで呼んで比べた。
  - 控えの隣のguardのコピーを書き換えた入力では、旧readerは書き換えたコピーを実行し、Rustのreaderはコピーを使わない。R4Hでの期待は、2026-12-25に決めた([R4H-3の節](#host-checkのgrantsとcomponent-policyとinit-sanitizer4h-3)の「決めたこと1」)。
    - Rustは、コピーの読み取りとSHA-256の照合を旧版と同じ順・同じ文で行い、コピーは実行しない。
    - コピーだけを書き換えた入力は、旧版と全件比べる。コピーと2つのハッシュ値をそろえて書き換えた入力だけを、比較の前提の外にする。
    - S2Eの比較では、今もこの入力を外し、理由を出力に出している。
  - 実行ファイルとコピーが同じ配布物の物であることは、つなぐ側が確かめる。Rustは、2つの版が違うことを見つけない。
  - `host-check.py`の`verified_components`・`verified_component_digest`が返す値そのものは、Rustのreaderの出力から作れないので、S2Eの比較では比べていない。R4H-3の比較(`check_r4h3.py`の組E)で比べる。
- permission hook(R4P): Rustの`hook`は確認の後に必ず終了コード20になる(U3)。D2は、R4Pの前は、hookの起動列を旧guardのまま残す。R4Pの前に起動列をRustへ向ける変更は、D2の検査で止める(すべての判定が拒否になるため)。
  - R4Pは、Rustの`hook`が同じプロセスでRustの判定器を呼ぶ形と、保持値の確認の形を決める。判定するPythonを、hookの時点のPATHで決めない(判定の強さが弱まるため。U3のBは採らなかった)。
- D2へ渡す条件:
  - 混在の期間も、P1〜P14を守る。失敗を再試行で成功にしない。
  - 固定の読み込み器が加える変換(guardの出力を残し、1行を足して終了コード20にする。hookは拒否のJSONと終了コード0)を、Rustの起動の形でも同じ範囲で保つ。
  - 2回目の受領の`guard_sha256`が1回目と同じことを親が確かめる(U2。信頼の起点を動かさないため)。
  - D2の前は、このソースから作る製品の`dev-workflow`には、`main`より前の処理が入らなかった(登録は検査専用入口とplatformのテストだけ)。D2(#542)の Q2 の A で製品の`main.rs`に登録を足した(D2の節)。2026-11-26に、muslのreleaseを直す前の作りと比べ、`strace -f -e trace=rt_sigaction`の`--version`で、`main`より前の`rt_sigaction(SIGPIPE, NULL, …)`が無くなったこと(標準ライブラリが無視へ変える呼出しだけが残る)と、製品の`.init_array`の大きさがgnu 0x10・musl 0x8(R4Eの前のmainと同じ)であることを確かめた。配布中のv4.53.0も、この処理は無い。D2の前提として渡す。
  - 製品の入口は登録を展開しないので、`inherited_sigpipe()`は`None`になる。製品へつなぐと、親が`SIGPIPE`を無視して標準エラーが閉じたパイプのとき、設定の段階の失敗は信号13で終わる(旧版は終了コード1。製品の経路では未確認〈コードの読みからの推測〉)。D2で、製品の入口での控え方(S3Dの決まりとの関係を含む)か、差として認めるかを決める。
    - D2(#542)で決めた: 製品の入口に控えを足した(Q2 の A。S3Dの決まり〈閉じたfd 0〜2は Rust の標準の初期化のまま〉とは、fdの扱いを変えないので両立する)。製品の経路での旧版との一致は、`check_d2.py`の`startup`・`sigpipe-locale`の群で比べる。
  - スタック: 深さ990段の木の`bootstrap`は、releaseのexampleでスタック1MiBで通り、512KiBで溢れた。旧Pythonは同じ入力で1MiBのとき`SIGSEGV`になった。製品の入口のスタックの大きさをD2で決める。
  - 基準の起動(U5)と違う起動の形を使うときは、その差をD2で検査する。

#### Linuxだけにした比較の項目

比較器は、各項目に「全機種で必須」か「Linuxだけ」の印と理由を付ける。既定は全機種で必須である。
Linuxだけにした項目(`check_s2e.py`の`EXPECTED_LINUX_ONLY`)は37件で、機種ごとの項目数(Linux 238・Macの経路201)とともに完全一致で確かめる。Macでは流さず、未確認と記録する。

| 理由 | 件数 | 項目 |
|---|---|---|
| Rustの`bootstrap`が要る。Macの既定の監視先`/etc`は`/private/etc`へのリンクで、Rustの`bootstrap`は失敗する見込みである。旧版を既定の監視先だけ実パスへ置き換える経路では、Rustの`bootstrap`を1回も起動しない | 25 | 特殊なファイルや設定の拒否11件(`bootstrap-refusals`・`x-special-*`・`x-settings-size-over`・`x-reused-output`・`x-dropin-tree-link`・`x-dotfile-cycle`・`x-git-include-dotdot-symlink`・`x-install-link-agent-kind`)・`bootstrap`の途中の競合6件(`x-race-bootstrap-*`)・上限の端4件(`x-limit-*`)・`x-git-output-over`・`x-sigint-bootstrap`・`x-fsize-bootstrap`・`u2-guard-origin` |
| Macの`PATH_MAX`(1024)では約990段の絶対パスを作れない(推測。Macでは未確認) | 9 | 深さ990前後の流れ。`depth-*`6件・`x-deep-*`3件 |
| `~user`の形(U6)は、Linuxの`/etc/passwd`で測った値。Macの利用者の検索は未確認 | 2 | `x-tilde-forms`・`x-tilde-home-unset` |
| localeの名前が機種で違う。Macの旧版の標準出力のerrorsは`C.UTF-8`の有無で決まる | 1 | `u1-locale` |

- Macの経路では、Linuxだけの印の無い流れの`bootstrap`も、旧版を置き換えた形(`patched`)で作る。そのためMacでは、Rustの`bootstrap`を起動しない。
  - Macで確かめるRustの`bootstrap`の振る舞いは、既定の監視先での失敗の一致(`run_mac_default`)だけになる。
  - `verify`以降は、置き換えた旧版が作った出力一式を、旧版とRustで比べる(`run_patched_sample`と、全機種の流れ)。
- `/dev/full`への出力の故障は、前提の外ではなく、旧版に合わせて比べる。Linuxだけで流すのは、Macに`/dev/full`が無いから(比較器の`has_dev_full`)である。Macの経路では、読む側の閉じたパイプ(`pipe-closed`)だけで比べる。
  - この分は、37項目の印とは別で、比較の件数の差(#470の時の値で、Linux 710・Macの経路660)に入る。
  - 差の内訳(2026-11-26に、`all_cases()`を模擬の有無で数えて確かめた): 差の50件は、すべて`/dev/full`を出力先にしたケースである。`PYTHONUNBUFFERED`の10値ごとに5つの形(`host-paths`の標準出力・`host-paths-error`の標準エラーと両方・`help`の標準出力・`usage-error`の標準エラー)で、10×5=50件である。ほかの差は無い。
  - 9コマンドの項目数の差(Linux 238・Macの経路201)の37件は、この50件とは別の数え方で、`EXPECTED_LINUX_ONLY`の37項目だけである。
  - 9コマンドの項目`u45-copy-output-env`(全機種で流す項目)も、`/dev/full`の切り替え(`s2e_commands.py`の`targets`)を持つ。項目数(37)にも、比較の件数の差(50)にも入らず、Rustを起動した比較の件数(1751・1357)の差に入る。この項目の`/dev/full`の比較は、`PYTHONUNBUFFERED`の4値×`read`と`verify-pair`の2つで8件である(コードの数え方。差の394件のうちの8件。実行して数えてはいない)。
- `/proc/self/fd`は、比較器は使わない。Rustの子の起動が、Linuxでは`/proc/self/fd`、Macでは`/dev/fd`から、開いているfdを列挙する(platformの`enumerate_open_fds`)。
- 旧版の記録(`copy_cases.json`)と、旧版が狙った経路へ届いた固定期待(`check_recorded_old`・`check_old`)との照らし合わせは、Linuxだけで行う。Macの旧版の値は未測定なので、Macの経路では行わず、旧新の一致と、旧新それぞれの個別期待だけで確かめる(Macでは未確認)。
- Linuxの手元で、Macの経路を環境変数`S2E_SIMULATE_MAC=1`で模擬できる。これは比較器の検査用で、Mac実機の確認ではない(終了コード3)。

#### Rustの単体検査でLinuxだけの物

比較器(`check_s2e.py`)の項目とは別に、Rustの単体検査(`cargo test`)にも、Linuxだけで流す物がある。件数は`#[cfg(target_os = "linux")]`の付いた`#[test]`を実物で数えた。どれもMacでは未確認である。件数の表の後ろにある、Macで中身を変えて流す物は、Macの実機のCIで初めて流れる。流れたかどうかを、そのCIの結果で確かめる。

| 場所 | 件数 | 理由 |
|---|---|---|
| `platform`の`fallback_paths_close_a_leaked_fd`・`a_leaked_fd_is_not_inherited_by_the_child` | 2 | 主な理由は`/proc`である。どちらも`stdio_cases(true)`を流し、唯一の例`fds-0-2-only-with-leaked-fd`が`/proc/$$/fd`を読む。Macでは`fds-`の例を飛ばして0件になり、`assert_eq!(…, 1)`が落ちる。ほかに、`close_range`はLinuxのシステムコールであり、漏れたfdを持つ例は、ほかのテストの子へ渡らないよう別プロセスで流す |
| `cli`の`errno_cases_match_python_3_10_on_glibc` | 1 | errnoの文面の固定期待は、Linux(glibc)の旧Python 3.10で測った。Macの文面は未測定。musl(Linuxの静的ビルド)は、別の検査`musl_strerror_is_replaced_by_the_glibc_table`でglibcの表へ置き換えた文面を確かめる |
| `copy_tests.rs` | 12 | 旧版の固定期待との比較など7件(`read`・`exec`・`hook`・`verify-pair`の2件・入口の順序・固定期待の網羅)と、`verified`をパイプへ書き出す順序1件と、別プロセスの信号の検査4件(`SIGINT`3件・受け継いだ`SIGPIPE`の控え1件)。理由は、`bootstrap`の流れ(Macでは失敗する見込み)・子の確認に`/proc/<pid>/stat`と`/proc/thread-self`を使うこと・Linuxで測った固定期待のどれか。1件ごとの理由は確かめていない(未確認) |
| `command_tests.rs` | 7+5 | 旧版の固定期待との流れの比較6件(流れ・`verify`の拒否・`host-settings`と`host-allowlist`・書き換えた状態・`include`の文面と順序・入口の深さ)と、配布物にguardが無いときの停止1件の計7件と、モジュール`races`(細かい競合のフック)の5件。Macでは、既定の監視先`/etc`が`/private/etc`へのリンクのため、`bootstrap`が失敗する見込み(推測。Macでは未確認)。Macの代わりに、既定の監視先での停止の確かめ1件(`bootstrap_with_the_default_etc_paths_stops_on_mac`)がある |

件数のほかに、Macで中身を変えて流す物がある。

- `stdio_env_cwd_and_fd_cases_match_python_3_10`: `/proc/$$/fd`を読む固定期待`fds-0-2-only`を、Macでは除く(通常の6件がMacでは5件)。
- `process_environ_matches_the_old_python_dict_of_os_environ`: PEP 538の足し込みの固定期待(`coerce`)3件を、Macでは除く(11件中8件を流す)。足し込みの値はLinuxで測った。
- `chmod_nofollow_at`の`l`(リンク自身の変更): Linuxは固定期待(`ValueError`)と比べる。Macでは`fchmodat`がリンク自身を変えうるので、結果の種類を比べず、リンクの指す先が変わらないことだけを確かめる。旧版の値は未測定。
- `signal_cases_match_python_3_10`: Linuxは`/proc/self/status`とCの観測用プログラムの2通り、Macは`cc`で組んだCの観測用プログラムだけで信号の状態を読む(`cc`が要る)。

#### CIの形

- 比較は`build`と`verify-universal`に入れず、必須ジョブ`s2e`と`s2e-universal`で流す(2026-11-12 12:59の決定。[testing.md](testing.md#s2eの比較))。
  - `s2e`: `build`の後に4機種で、各ビルド2回の`s2e_contract`をそれぞれ比べる。上限は120分。
  - `s2e-universal`: `combine`の後にMac 2機種で、署名後の実行物を比べる。上限は60分。
  - 内側の上限は1回の比較で50分(3000秒)である。`s2e`は50分×2+準備5分=105分<120分、`s2e-universal`は50分+5分=55分<60分で、どちらもジョブの上限より小さい(S3Dと同じ決め方)。ジョブの上限は、当時の`build`(120分)・`verify-universal`(60分)と同じ枠である。
  - 50分にした理由は、時間の順に次のとおりである(どちらも推測。CIでは未測定)。PRのCIの実測で見直す。
    - 先に、326.1秒(2026-11-25。コマンドに`--no-selftest`が無い回。[testing.md](testing.md#s2eの比較)の時間の表)の見積りで、Mac Intelの1回が約29〜43分になりうる。この上端が当初の内側の上限35分を超えたので、50分にした。
    - 後で測った自己検査つきの310.1秒でも、約27〜41分で、上端は35分を超える。50分には約550秒の余裕がある。
- S2Eを足したときは、`build`の上限(120分)と`verify-universal`の上限(60分)を変えなかった。`build`に足したのは、exampleのビルドと単体検査だけである。#603 の後は、単体検査は`quality`が流す。
  - 当初の設計は`build`60分・`verify-universal`30分を前提にしていたが、これはS2Lの前の値である。今の値と、新しい必須ジョブの形で書き直した。
- `distribution`は、2つの検査の成功も待つ(#603)。必須であることは、マージの条件でも担う。
- CIの機種ごとの時間は、PRのCIで記録してから、上限を見直す。

Macの実機のCIで確かめることは、[CI入口の説明](../native/ci/README.md#s2eの必須比較と検査用実行物)の末尾の一覧にある。
APIは [native/README.md](../native/README.md#environment-guardの設定とスクリプトの比較s2e)、比較の流し方と件数は [testing.md](testing.md#s2eの比較)に記す。

### host-checkの実体の確かめと証明の6コマンド(R4H-1)

[Issue #550](https://github.com/Yuki-Maeda-valour/workflow/issues/550)で、無人ループのホストCLIの証明をする旧`host-check.py`(以下、旧版)の前半の6コマンドと、9コマンド全部の引数の解析を、開発用Rustソースへ移した。
製品CLIの登録表・help・既存の呼出元・配布物・版・`CHANGELOG.md`は変えていない。コマンドは製品の登録表にも配る実行物にも入っていない。D2(#542)の後は、#550がS2Eのファイルに入れた変更(`pyjson.rs`の`Hooks::Pairs`と、`fsio.rs`の`os_err`・`enc`の公開)だけが作り直す配る実行物の`environment-guard`に入り、`host_check`と`platform::r4h`は入らない。

- 移した物: `identity`・`same`・`proof-get`・`proof-match`・`probe-judge`・`proof-write`の6コマンドと、9コマンド全部の引数の解析(旧`argparse`の使い方の誤り・help・`COLUMNS`と端末の幅)。
- この単位で移さなかった物: 残りの3コマンド(`grants`・`component-policy`・`init-sanitize`)の本体。後の2つの単位で移した。
  - 権限の宣言の読み取りと判定の部品は、R4H-2(#548)で移した([R4H-2の節](#host-checkの権限の宣言の読み取りと許可の判定r4h-2))。
  - 3コマンドの本体とS2Eの内部readerの接続は、R4H-3(#549)で移した([R4H-3の節](#host-checkのgrantsとcomponent-policyとinit-sanitizer4h-3))。それまで3コマンドを止めていた境界の印(終了99)は、このとき外した。
- 契約は、Issue #550の本文にある。ここには要点だけを書く。旧版は変えていない。Rustの標準出力と標準エラーの全バイト・終了コード・作ったファイルは、旧版と同じにする。差は、下の2つの表にあるものだけである。

入口と部品の境界:

| 場所 | 受け持つこと |
|---|---|
| `cli/examples/r4h_contract.rs` | 検査専用の入口。`R4H_CONTRACT_*`の環境変数(時計・期限・決まった地点の信号とファイルの変更)と、旧版が読む`COLUMNS`・`LINES`・`TZ`・`TZDIR`を読み、値の構造体で部品へ渡す。`#![forbid(unsafe_code)]` |
| `cli/src/commands/host_check/` | 引数の解析・Pythonの出力の溜め方と終わり方・JSON・`realpath`・ファイルの安全な読み書き・時刻・6コマンド。環境変数を読まない。製品の登録表には入れない |
| `cli/src/commands/environment_guard/`(S2E) | Pythonの値・JSON・例外・出力の部品を使う。#615から、引数の解析の本体(`subcommand_args.rs`)も使う。R4H-1で足したのは、`pyjson.rs`の名前の重複を確かめる読み方(`Hooks::Pairs`)と、`fsio.rs`の2つの関数の公開だけで、S2Eの動きは変えていない |
| `platform/src/r4h.rs` | 安全でないOS呼出しを閉じる所。`renameat`・自分への`SIGTERM`・Macの`tzset`と`localtime_r`と`strftime` |
| `native/ci/check_r4h.py`ほか | 旧版との比較器・比較器自身の検査(`test_r4h.py`)・固定期待と起動の補助(`r4h_fixtures/`) |

- `unsafe`は`platform/src/r4h.rs`の中だけに置く。`cli`は`#![forbid(unsafe_code)]`を保つ。
- 差し込みは検査専用の入口だけにある。部品は差し込みを引数で受け取り、既定は何もしない。

基準の起動と、旧版に効く物:

- 旧版は`python3 -I -B host-check.py <サブコマンド> …`で起動して比べる。製品の唯一の呼出元`loop.sh`と、既存のテスト(`scripts/test_host_check.py`)が、この形で起動するからである。
- `-I`の旧版は、環境変数`PYTHON*`を読まない。だからRustも読まない(`PYTHONCOERCECLOCALE`も読まない)。S2EのU5(`-I`なしの起動を基準にする決定)はS2Eに限る決定で、当てない。
- `-I`でも旧版に効く物は、地域設定・`TZ`・`TZDIR`・`COLUMNS`・`LINES`・標準出力の端末の大きさ・受け継いだ信号の扱い・`umask`・今のフォルダである。

契約の要点:

| 区分 | 要点 |
|---|---|
| 失敗の変換 | 証明が無いときは終了3、旧版の`main`が捕まえる7つの型は終了20と`ERROR [host-check] …`の1行、使い方の誤りは終了2。捕まえない`KeyboardInterrupt`は呼出履歴を標準エラーに出し、`SIGINT`で終わる |
| 出力 | 旧Python 3.10の溜め方(文字の段8,192バイトとバイトの段。`print`は本文と改行を別に書く)と、終わるときの書き出しの失敗(終了120)に合わせる |
| JSON | 重複した名前・`NaN`・BOM・入れ子の上限(旧Pythonの呼び出しの深さで数える)を旧版と同じ順で確かめる |
| `realpath` | Python 3.10の`posixpath.realpath`(strictでない)と同じ順で、リンクを辿る。リンクの連なりの深さの上限も同じ |
| 証明の書き込み | 置き場のフォルダを作り、一時ファイル`.<名>.<pid>.tmp`に本文の全体を書いて`fsync`し、`rename`で置き換え、フォルダを`fsync`する。失敗した再証明では、前の証明のバイト列を変えない |
| 時刻(`probe.date`) | Linuxは、glibc 2.39の`tzset`・`tzfile`・`offtime`の手順をRustで作り直す(muslの`localtime_r`は`TZ=EST5EDT`で旧版と時差が違った)。Macは、旧Pythonと同じlibcの`localtime_r`と`strftime`を呼ぶ |
| `import time` | 旧版の31行目の`import time`(CPython 3.10.11の`init_timezone`)の確かめを、引数の解析の前に同じ順と条件で行う。1月と7月の時差が±48時間の外なら`RuntimeError: invalid GMT offset`、略称の先頭の9バイトがUTF-8でなければ`UnicodeDecodeError`で、どのコマンドも何も読まず・書かずに終了1になる |
| `errno`の文 | Linuxは、CIのUbuntu 24.04のglibcの表をRustが持って出す。MacはOSの文を使う。Linuxの表は、S2Eの`errno_table.rs`の表(0〜140)を、S2Eの`error::strerror`で使う。この表は、R4Gのglibc 2.39(Ubuntu 24.04)の表`r4g_support/strerror.rs`と、0〜140のすべての番号で同じ文だった(2026-11-27に点検役が2つの表を比べた) |

当てた全コマンド共通の決定(#400のコメントと、管理担当の決定の控え):

| 決定 | R4H-1での当て方 |
|---|---|
| 11-11 22:24 文字コードの固定 | 標準出力はUTF-8とsurrogateescape、標準エラーはUTF-8とbackslashreplaceに固定する。旧版は`en_US.UTF-8`などで標準出力がstrictになり、サロゲート(組になっていないU+D800〜U+DFFFの文字)を含む行で終了20になる。この差は認める(比較器の差を認めた場面) |
| 11-12 08:55 起動時に閉じた標準のfd | 閉じた0〜2は、Rustの標準の初期化が`/dev/null`で開き直す。旧版との差は認める(比較器の差を認めた場面) |
| 11-12 08:55 `errno`の文・書き出しの失敗・待たずに書くパイプ・起動の途中に届く信号 | `errno`は上の表のとおり。閉じたパイプ・`/dev/full`・空きが0の待たずに書くパイプは、全部を比べる。起動の途中の`SIGINT`だけは時刻で送り、旧版の各回はファイルの木が変わらないことだけを確かめ、Rustは信号で終わる2つの組だけに入ることを確かめる(Linuxだけ) |
| 11-11 22:31 実行ごとに変わる出力・`SIGINT`・`SIGTERM`・翻訳ファイル・自分自身を指すパス・実時間の期限 | 証明の日時は差し込みの時刻で全バイトを比べ、差し込まない回は形式と時差と時刻の範囲を確かめる。`import time`で止まらずに新しい証明を書いた`check='import'`の回も、新しい証明の日時だけを同じ形で、旧版とRustの両方に確かめる(Macで起きうる。CIのMac x86_64の失敗〈Native 46229998640のjob 141261831555〉からの推測で、未確認)。決まった地点の`SIGINT`・`SIGTERM`は差し込みで送って比べる。翻訳ファイルと`/proc/self`などは比較の前提の外 |
| 11-12 06:58 プロセスの番号・競り合い | 一時ファイルの名前のpidは、その回のpidと同じことを確かめてから伏せる。競り合いは、差し込みで順序を決めて全部を比べる |
| 11-12 00:28 書き込みの途中の失敗・記憶域の不足 | `RLIMIT_FSIZE`の1バイトと本文の途中で止まる書き込みは、残った一時ファイルの中身まで比べる。記憶域の不足は比較の前提の外 |
| 11-12 00:42 処理系の資源の上限 | 比較器は設定せず、受け継いだ値を記録する |
| 11-11 17:45 起動の失敗の`Current thread` | 値は位置と形式だけを確かめる |
| 11-11 17:58 旧スクリプトのパス | `import time`の時点で止まるときの呼出履歴の旧スクリプトのパスを、固定の名前`host-check.py`にする(2026-11-28の検証担当の記録。設計の時点では当たらない決定に入れていた)。Rustは`File "host-check.py", line 31, in <module>`と出し、比較器は旧版の側のパスを置き換えて全バイトで比べる |

当たらない決定:

- 11-11 23:19(外部の道具)と11-12 02:41(子の環境)。この節の6コマンドは、旧版もRustも子を起動しない。R4H-3の3コマンドは`git`を起動することがあるので、R4H-3では当てる。
- 11-12 00:35(bashの道具)・09:58・14:24(bashの変数)。旧版はbashを使わない。
- 11-11 17:58の、標準ライブラリの行番号。`import time`の呼出履歴のほかに旧スクリプトのパスと行番号が出るのは`SIGINT`の呼出履歴の途中の行だけで、比べない。
- S2Eだけに当てた差(U1〜U7)と、ほかのコマンドだけに当てた差。

#### R4Hに限る決定

| 日時 | 決めたこと | 理由 |
|---|---|---|
| 2026-11-27 21:10(管理担当・S4の①) | 型が0個のTZifを`TZ`・`TZDIR`で読ませる入力は、Rustも`RuntimeError: invalid GMT offset`と終了1で止まり、ファイルを作らない。旧版が信号(SIGSEGV・SIGABRT)で終わる回との差と、旧版の呼出履歴の行の細部の差は、比較の前提の外 | 旧版はglibcが配列の外を読み、SIGSEGV・SIGABRT・終了1のどれかで落ちる(24.04の容器で63組のうち17組は、同じ入力でも5回の結果が分かれた)。成功する回は無い。保護のための道具で、旧版が必ず失敗する入力でRustだけが成功すると、止まるべき所で通ってしまう |
| 2026-11-27 21:10(管理担当・S4の②) | 月の番号が2行の表を越えるPOSIXの規則(`M14.5.6`・`M99.1.0`・`M65535.1.0`など)は、比較の前提の外。Rustの今の動き(表の外は0)を単体テストの固定の期待で確かめる。月0・13と、週・曜日が範囲の外の規則は旧版とそのまま比べる | 旧版はlibcの中の関係ないデータを読み、その値はlibcの作り方で変わる(24.04と22.04で違う)。合わせる先が定まらない |
| 2026-11-28(検証担当の記録) | 11-11 17:58の決定を`import time`の呼出履歴に当てる(上の表)。あわせて、時差が±48時間を超える正しい形のTZifと、略称がUTF-8でないときの止まり方を、旧版に合わせて直した | 旧版の決まった動きで、同じ文と終わり方にできる |
| 2026-11-28 10:50(管理担当・S6の(a)) | `TZ`が無く`/etc/localtime`の型が0個のときも、①と同じく止まる。旧版の信号での終わり方との差は、比較の前提の外 | ①と同じ種類の入力で、旧版は毎回失敗する。①の理由がそのまま当たる |
| 2026-11-28 10:50(管理担当・S6の(b)) | 略称にNULが無く、その後に読める続きが無い時刻帯のファイル(版1・末尾の書式を読めない版2・略称の位置が並びの終わり)は、比較の前提の外。Rustの今の動き(並びの終わりで切る)を単体テストの固定の期待で確かめる。比較器が作る時刻帯のファイルは、版2以上の続きを読める形に限る | glibcは略称の並びの外を読む(未定義の読み取り)。合う回があっても、読み取りの結果がたまたま合っただけである(推測) |

- `platform/src/diff_snapshot/fs.rs`の`local_time`に、`#[allow(deprecated)]`を1行だけ足した。`libc`のmuslの対象では`time_t`に非推奨の印が付き、muslの2対象のclippy(`-D warnings`)が落ちたためである。この対象でも値は`i64`のままで、S3Dの動きは変えていない。

#### R4H-1でLinuxだけにした項目

- 比較の場面のうち37件は、Linuxだけの印を付けた(疑似端末の幅・2 GiBの読み切り・実時間の期限・`/dev/full`・待たずに書くパイプ)。理由は比較器の各場面の`linux_only`にある。
- 起動の途中の`SIGINT`の場面と、比較の前提の外の①②は、Linuxだけで流す。①②はglibcの未定義の読み取りに当たる入力で、MacはRustも旧Pythonと同じlibcを呼ぶので当たらない。
- Macで確かめていないこと(CIで初めて流れる): `errno`の番号と文・リンクのerrno・パイプの溜める所の大きさ・`st_dev`の符号・既定の地域設定・Macの件数(組ごとに固定した値)。
- Macは、UTF-8でない名前を作る14件を、理由つきの未実施にすることがある(2026-11-29の管理担当の判断。R4Aの残り・R4D-1・R4D-2・R4U・R4Gなど、ほかの単位の前例と同じ扱い)。
  - 理由: MacのAPFS(Macのファイルの仕組み)は、UTF-8でない名前の作成を`EILSEQ`で拒む。旧版にもRustにも渡せない入力なので、旧版とRustの差を認める話ではない。
  - 対象は、固定の一覧(`check_r4h.py`の`NON_UTF8_NAME_CASES`)の14件である。通常の一致の12件(組B 1件・組E 1件・組F 10件)と、差を認めた場面の2件(`F-approved-locale-get`・`F-approved-locale-write`)。
  - Mac(`sys.platform == 'darwin'`)で、その名前の作成が`EILSEQ`か`EINVAL`で拒まれたときだけ、未実施にする。作れたときは、そのまま流して比べる。
  - ほかのerrno・ほかのOSの拒否と、一覧の外の場面の作成の失敗は、今までどおり失敗にする。Linuxでは未実施を認めない。
  - Macの件数(通常の一致の1,744件。R4H-3 #549で1,717件から27件増えた)は、流した数と未実施の数の和である。組ごとに、和を固定の値と完全一致で比べる。
  - 場面の名前・流し方・模擬の環境変数(`R4H_SIMULATE_EILSEQ`)は、[testing.mdのR4H-1の比較](testing.md#r4h-1の比較)にある。

#### R4H-1のCIの形

- 比較は`build`に入れず、必須ジョブ`r4h`(`build`の後の4機種)と`r4h-universal`(`combine`の後のMac 2機種。署名を確かめ、CPUが`arm64 x86_64`)で流す。上限は50分ずつで、1回の比較の内側の上限は25分(比較器自身の検査を含む)である。R4H-3(#549)を足すときに35分から下げた(根拠は [R4H-3のCIの形](#r4h-3のciの形))。同じジョブの中で、R4H-2・R4H-3の比較を先に流す。
- #516の形: `r4h`は、2回のビルドの`r4h_contract`のバイト列が同じことを`cmp`で確かめ、1回目のビルドだけで比べる。
- ジョブ`quality`(#603の前は`build`)は、`cargo test --locked -p dev-workflow-cli --example r4h_contract -- --skip environment_guard::`を流す。同じexampleに入ったS2Eのテストは、S2Eのexampleの検査に残して外す(`r4h_contract`は、S2Eの入口が持つ`SIGPIPE`の控えのマクロを展開しないので、S2Eのテストの一部が落ちる)。
- `distribution`は、2つの検査の成功も待つ(#603)。

### host-checkの権限の宣言の読み取りと許可の判定(R4H-2)

[Issue #548](https://github.com/Yuki-Maeda-valour/workflow/issues/548)で、旧`host-check.py`(以下、旧版)の422〜974行の関数と定数を、開発用Rustソースへ移した。
移した物は2つ。どちらもファイルを読まず、入力は読み終わったバイト列と値だけである。

- skillとcommandの先頭の設定の欄(frontmatter)から、`allowed-tools`の規則を読む処理。
- 許可の規則の解析と、skillの規則が許可リストより広いかの判定。

3コマンド(`grants`・`component-policy`・`init-sanitize`)の本体は、R4H-3(#549)でつないだ。この単位は部品だけである。
製品CLIの登録表・配布物・既存の呼出元・版・`CHANGELOG.md`は変えていない。旧版も変えていない。

言葉:

- 照らし合わせ: 旧版の`cross_check_yaml`。自前の読み方で読んだ規則と、YAMLとして読んだ規則を比べ、食い違えば止める処理。
- 旧版on・旧版off: PyYAML(PythonのYAMLの部品)を読める環境の旧版と、読めない環境の旧版。
- D5の差: 旧版offが通し、旧版onとRustが照らし合わせで止める入力の差。

```mermaid
flowchart TD
    A["読み終わったバイト列"] --> B["範囲を5通りで読む"]
    B -->|"食い違い + 鍵かエスケープ"| X["Unclearで止める"]
    B --> C["行の形でallowed-toolsを読む"]
    C -->|"解釈が分かれる"| X
    C -->|"鍵もエスケープも無い"| R["規則の列か、なし"]
    C -->|"鍵かエスケープがある"| D["照らし合わせ(R4SのYAMLの部品)"]
    D -->|"食い違い"| X
    D --> R
    R --> F["許可リストに含まれるかの判定"]
    F --> G["許可リストより広い規則の列"]
```

部品の場所:

| 場所 | 受け持つこと |
|---|---|
| `cli/src/commands/host_check/frontmatter.rs` | 旧版の422〜765行。範囲の読み取り・行の形の読み方・照らし合わせ |
| `cli/src/commands/host_check/rules.rs` | 旧版の768〜974行。直接の許可の規則の検査・規則の解析・含まれるかの判定 |
| `core/src/loop_state/host.rs` | 照らし合わせ用のYAMLの読み取り。最上位の対応表の鍵の種類と、`allowed-tools`の値だけを返す。`construct.rs`の末尾の関数を使う |
| `cli/examples/r4h_contract.rs` | 環境変数`R4H_CONTRACT_PARTS=1`のときだけ、標準入力のJSONの行で部品を呼ぶ。変数が無いときの動きは変えていない |

#### 決めたこと(2026-12-25・全体の管理担当の回答)

PyYAMLが無い環境でも、Rustはいつも照らし合わせる。理由は、製品からPythonへの依存を無くす決定(#400のD5)と、S3D #472の「PyYAMLが無い環境でも、正常な環境と同じ結果を返す」で決まるためである。

- 旧版onとの差は1件も認めない。拒否の理由の文と、入力を理由に出さないことも含める。
- 旧版offとの差は、旧版の照らし合わせが止める入力をRustが止めることだけに限る。理由の文は旧版onと同じである。
- `grants`の出力が`yaml=on`になる差は、出力をつないだR4H-3で扱う([R4H-3の認めた差](#r4h-3の認めた差))。
- 逆向き(旧版が止めてRustが通す)は認めない。出たら比較を失敗にする。
- 照らし合わせを省く形は`frontmatter_grants_for_comparison`だけにあり、検査専用の入口からだけ呼ぶ。省く形を製品の経路で選べる引数・環境変数・設定は無い。`test_r4h2.py`が、ほかから呼んでいないことをソースの検索で確かめる。

#### 契約の要点

| 区分 | 要点 |
|---|---|
| 失敗の型 | `Unclear`は`Stop`の子として区別して返す。理由は固定の文だけを持つ型で、入力の規則・値・鍵・パスを入れられない |
| 理由の`kind=` | 旧版の一覧にある語か`component`だけにする。`permission_allow`に一覧に無い種類を直接渡すと、旧版は渡した字面を理由に出し、Rustは`component`と出す。唯一の呼出元`direct_allow_policy`が先に4つの種類に限るので、この入力には到達しない。比較の入力も4つに限る |
| 文字 | 文字番号の列(`Vec<u32>`)で扱い、単独のサロゲート(組になっていないU+D800〜U+DFFFの文字)を保つ。Python 3.10の`re.I`と空白の判定に、全部の文字番号で合わせる |
| 規則の分け方 | `split_rules`はコピーを作らず、S2Eの`environment_guard::settings::split_rules`を呼ぶ |
| 直接の許可の証明 | 規則の値を置かず、SHA-256だけを置く |
| 整数の桁 | 上限は既定の4,300桁に固定する。旧版は`-I`で起動するので`PYTHONINTMAXSTRDIGITS`が効かない |
| 呼び出しの深さ | 再帰の上限1,000で「YAML として読めない」になる境目を、旧版と同じにする。境目は、照らし合わせを呼ぶ深さ(5・6・7)と入れ子の形で変わる |

- R4Sの承認済みの差(深い入れ子をRustが受け付ける。#462)は当てない。受け付けると、旧版が止める入力をRustが通す差になる。
- 記憶域の不足(2026-11-12 00:28)と処理系の資源の上限(同 00:42)は、比較の前提の外である。呼び出しの深さの上限は、この資源の上限には当てず、比べる。

比較の流し方・件数・時間は [testing.mdのR4H-2の比較](testing.md#r4h-2の比較)、APIは [native/README.md](../native/README.md#host-checkの権限の宣言と許可の判定r4h-2)にある。

#### R4H-3への引き継ぎ(#549で済んだ)

- R4H-3は、R4H-1が境界の印で止めていた所に、3コマンドの本体とS2Eの内部readerをつないだ。
- `frontmatter_grants(raw, depth)`の`depth`は、照らし合わせを呼ぶ旧版のフレームの深さである。`.md`は5、pluginのマニフェストの`content`は、`grants`の`try`の中からは6、`checked_component_security`からは7を渡す。
- `Unclear`の理由を固定の1行に置き換えるのは、`grants`の`try`の中だけである。`checked_component_security`から出た`Unclear`は、理由の文をそのまま出す。
- `yaml=`を読む呼出元と、`loop.md`の説明の扱いは、[R4H-3の節](#host-checkのgrantsとcomponent-policyとinit-sanitizer4h-3)の「つなぐ単位への引き渡し」へ移した。
- 3コマンドの比較は、別の比較器`check_r4h3.py`に置いた。控えを作る手順が、R4H-1の比較と違うためである。

#### R4H-2のCIの形

- 新しいジョブは作らない。必須ジョブ`r4h`・`r4h-universal`の中で、`check_r4h2.py`を最初に流す。その後に、R4H-3とR4H-1の比較を流す。
- 上限は4分である。3つの上限の和は、[R4H-3のCIの形](#r4h-3のciの形)にある。

### host-checkのgrantsとcomponent-policyとinit-sanitize(R4H-3)

[Issue #549](https://github.com/Yuki-Maeda-valour/workflow/issues/549)で、旧`host-check.py`(以下、旧版)の残りの3コマンドを、開発用Rustソースへ移した。
これで、9コマンドの全部が検査専用の入口で動く。境界の印(終了99)は無くなった。
製品CLIの登録表・配布物・既存の呼出元・`plugins/`・版・`CHANGELOG.md`は変えていない。旧版とS2Eのファイルも変えていない。
製品の`dev-workflow`に3コマンドを渡すと、今までどおり「未知のコマンド」で終了2になる。

言葉:

- 控え: 旧`environment-guard.py`(以下、旧guard)の`bootstrap`が書く、`version 3`のJSONのファイル。
- コピー: 控えの隣に置かれた、旧guardと同じ中身のファイル。
- 部品: 控えから読み出した、skill・command・agent・pluginのファイル1つ分の値。
- 組: 比較器が流す入力のまとまり。

| コマンド | すること | 成功したときの出力 |
|---|---|---|
| `grants` | 直接の許可と、部品の`allowed-tools`が、許可リストより広くないかを確かめる | `files=<数> yaml=on`の1行 |
| `component-policy` | 部品の安全・名前の重なり・ホストに固定する設定を確かめ、公開名と確認用の値を出す | JSONの1行 |
| `init-sanitize` | `component-policy`と同じ計算の後に標準入力を読み、起動時の出力から残してよい欄だけを出す | JSONの1行 |

```mermaid
flowchart TD
    S["控え(JSON)"] --> L["形とSHA-256を確かめる"]
    L --> C["コピーを読み、SHA-256を照らす"]
    C -->|"違う"| X["旧版と同じ文で終了20"]
    C -->|"同じ"| R["S2EのRustの内部reader(コピーは実行しない)"]
    R -->|"失敗"| F["呼び出しごとの対応表で、固定の理由にする"]
    F --> X
    R --> Q["部品の安全の検査"]
    Q --> G["allowed-toolsの判定"]
    Q --> N["名前空間・固定する設定・確認用の値"]
    G --> O1["grantsの1行"]
    N --> O2["component-policyのJSON"]
    N --> O3["init-sanitizeのJSON"]
```

部品の場所(`cli/src/commands/host_check/`の下):

| ファイル | 受け持つこと |
|---|---|
| `held.rs` | 控えの読み取り・コピーの照合・S2Eの内部readerの呼び出し・失敗の理由の3つの対応表 |
| `manifest.rs` | 重複を拒むJSON・参照のパス・pluginとMCPとmarketplaceの設定の検査・このpluginのhookの除外 |
| `component.rs` | 部品の先頭の欄と安全の検査・agentが使うskill・マニフェストの中の`allowed-tools` |
| `namespace.rs` | 名前の決め方(主名・別名・勝つ定義)と、公開名の一覧 |
| `policy.rs`・`sanitize.rs` | ホストに固定する設定と、その競合・標準入力の読み取りと、残す欄の選び方 |
| `grants.rs`・`refuse.rs` | 2つの本体(`grants`・`component_policy`)・`Unclear`とほかの例外を区別する型 |
| `dispatch.rs`・`mod.rs` | 3コマンドの出力・起動のときの`LC_CTYPE`の書き換え |

#### 決めたこと1: 書き換えたコピー(2026-12-25・全体の管理担当の回答。R4Hに限る)

Rustは、コピーの読み取りとSHA-256の照合を、旧版と同じ順・同じ文で行う。コピーは実行せず、S2EのRustの内部readerを使う。
理由は2つある。書き換えられたコードを実行しなくなる向きの差で、安全の性質を弱めない。Pythonへの依存を無くす決定(#400のD5)にも合う。

- コピーだけを書き換えた入力(`guard_sha256`は元のまま)は、旧版と全件比べる。設定・部品・確認用の値の3つの呼び出しの、それぞれで比べる。
- 比較の前提の外は、次の2つがそろった入力だけである。比較器は、実際のハッシュ値で判定する。
  - コピーのバイト列が、移植元の旧guardと違う。
  - `guard_sha256`と`--expect-sha256`が、書き換えた後の値にそろっている。
- 前提の外の入力で、Rustは、元のコピーのときと同じ結果になる(4 MiBを超えるコピーは、旧版と同じ文で止まる)。コピーの中の処理は動かない。固定の期待と、目印のファイルの有無で確かめる。
- コピーをPythonで実行する入口と、照合を省く入口(引数・環境変数・設定)は無い。`test_r4h3.py`が、ソースの検索で確かめる。
- Rustは、実行ファイルとコピーの版が違うことを見つけない。確かめるのは、つなぐ側である(下の「つなぐ単位への引き渡し」)。
- この決定は、R4P(`loop-permission.py`の移植)へ広げない。

#### 決めたこと2: PyYAMLが無い機械(2026-12-25・全体の管理担当の回答。#548と共通)

- Rustは、いつもYAMLとの照らし合わせをして、`grants`の出力に`yaml=on`と出す。`yaml=off`を出す道は無い。
- PyYAMLがある旧版とは、照らし合わせの結果も出力も同じにする。差は1件も認めない。
- PyYAMLが無い旧版との差は、「照らし合わせが止める入力をRustが止める」と「`yaml=on`の出力」の2つだけである。
- 逆向き(旧版が止めてRustが通す)は認めない。出たら比較を失敗にする。

#### R4H-3の認めた差

比較の場面で認めた差は、次の3種類・7件だけである。比較器の固定の一覧(`APPROVED_CASES`)に無い差は、失敗にする。

| 差 | 旧版 | Rust | 件数 |
|---|---|---|---|
| 閉じた標準入力(fd 0)での`init-sanitize` | `sys.stdin`が無いので`AttributeError`の文で終了20 | `/dev/null`を渡した旧版と同じ文で終了20(2026-11-12 08:55の決定) | 1 |
| PyYAMLが無い旧版の`yaml=`の値 | `yaml=off` | `yaml=on` | 3 |
| PyYAMLが無い旧版と、照らし合わせが止める入力 | 通す | `kind=personal-skill: allowed-tools を解釈できない`で終了20 | 3 |

#### R4H-3の契約の要点

| 区分 | 要点 |
|---|---|
| 検査の順 | 出る理由を決めるので、旧版の順のまま。`init-sanitize`は、方針の計算が通るまで標準入力を読まない |
| 失敗の変換 | 旧版の`main`が捕まえる型は終了20と1行。`grants`の規則の判定の中の`Unclear`だけは、`kind=…: allowed-tools を解釈できない`の1行に置き換える |
| 内部readerの失敗 | 設定18組・部品3組・確認用の値1つの対応表で、固定の理由へ置き換える。表に無い文も、固定の1文にする |
| 秘匿 | 規則・値・欄の中身は、旧版が出さない所に出さない。印の文字列を入れた場面で確かめる |
| 呼び出しの深さ | Pythonの上限1,000に当たる段を、旧版と同じにする。`grants`と`component_policy`は3、控えの照合は4から数える |
| 控えたpluginの読み取り | 1ファイル4 MiBまで。配る実行ファイル3本(`plugin/bin/dev-workflow/<linux-x86_64・linux-arm64・macos-universal>/dev-workflow`)だけは16 MiBまで(#642) |
| 標準入力 | 4 MiBまで。待たずに読むパイプは、読めた分だけを読む。待たずに読む空のパイプは、旧版と同じ`TypeError`の文になる |
| 子の起動 | 保持したGit設定に`include`があると、内部readerが`git config`を起動する。子の環境は旧版に合わせる。Cの地域設定のときの`LC_CTYPE`の書き換えも、旧Pythonと同じ条件で行う |

当てた全コマンド共通の決定は、[R4H-1の表](#host-checkの実体の確かめと証明の6コマンドr4h-1)と同じである。3コマンドで加わる当て方は次のとおり。

- 11-11 22:31(`SIGINT`): 標準入力を待つ間と、読み取りの途中の`SIGINT`は、終わり方・最後の行・それまでの出力だけを比べる。
- 11-11 23:19(外部の道具): `git`が無い・失敗する・読めない出力を返すときの文と終了値も比べる。
- 11-12 02:41と08:55(子の環境): 子の`git`の引数・環境・標準入力を、偽の`git`で記録して比べる。Macの`__CF_USER_TEXT_ENCODING`は比べない。
- 11-12 00:28と00:42(記憶域の不足・資源の上限): 比較の前提の外。呼び出しの深さの上限には当てず、比べる。
- bashの決定(00:35・09:58・14:24)と、S2Eだけの差(U1〜U7)は当てない。

#### つなぐ単位への引き渡し

3コマンドは、検査専用の入口だけで動く。製品へつなぐ単位は、次をする。

- 実行ファイルとコピーが同じ配布物の物であることを、つなぐ側が確かめる。版が食い違う経路を見つけたら、認めずに質問する。
- `ship-task/references/loop.md`には、PyYAMLが使えるときだけ照らし合わせるという説明が2か所ある。「PyYAMLが無ければ、この照合は行わない」の行と、「許可規則はPyYAMLが使える場合に追加照合する」の行である。Rustの経路を配るときに直す。今の利用者は旧版を使うので、今の記述は正しい。
- `yaml=`の値を読む呼出元は、`loop.sh`の`GRANTS_YAML`を決める行だけである。報告の1行に出すだけで、止まるかどうかは分けない。Rustはいつも`yaml=on`なので、報告は「有」になる。
- `loop.sh`は、9コマンドを旧版の`python3 -I -B host-check.py`で起動している。今は変えていない。

#### R4H-3のCIの形

- 新しいジョブは作らない。必須ジョブ`r4h`・`r4h-universal`の中で、R4H-2・R4H-3・R4H-1の順に流す。1つでも失敗すれば、ジョブを失敗にする。
- 上限は、R4H-2が4分、R4H-3が10分、R4H-1が25分である。準備の5分を足して44分で、ジョブの上限50分に収まる。
- R4H-1の上限は、R4H-3を足すときに35分から25分へ下げた。CIの6機種のジョブ全体の実測が、最長で5分50秒だったためである。

比較の流し方・件数・時間は [testing.mdのR4H-3の比較](testing.md#r4h-3の比較)、APIは [native/README.md](../native/README.md#host-checkのgrantsとcomponent-policyとinit-sanitizer4h-3)にある。

### loop-stateとenvironment-guardの配布(D2)

#542(D2)で、S2L(`loop-state`の7コマンド)とS2E(`environment-guard`の9コマンド)を製品の実行ファイル`dev-workflow`に登録し、無人ループの`loop.sh`から使う。
- 呼び出し元は`loop.sh`だけである。`DEV_WORKFLOW_ENGINE=rust`のときだけRustを使い、未設定・`legacy`は旧Pythonのまま動く。v4の既定は旧Pythonで、既定を変えるのは段階7(v5.0.0)である。
- hookの設定・`host-check.py`・`loop-permission.py`・3つのSKILL.mdの固定の読み込み器は変えない。どれも、控えの隣の旧guardのコピーを使い続ける(S2EのU3。R4H・R4Pへ送る。R4Hの9コマンドは#549までに開発用ソースへ移したが、製品へはつないでいない)。
- 出典: #542の本文(設計)と、管理担当の回答(#542のコメント。2026-11-27 13:40・14:20・14:35)。APIと比較器は[native/README.md](../native/README.md#製品への登録と新しい読み込み器d2)、検査の流し方は[docs/testing.md](testing.md#d2の検査)にある。

#### 管理担当が決めたこと(D2に限る)

| 番号 | 決めたこと |
|---|---|
| Q1 | 実行ファイルを照らす新しい読み込み器だけ、読む上限を8 MiBにする。固定の読み込み器の1 MiBは変えない。Mac共通の実行物も8 MiB以下であることを記録する |
| Q2 | 製品の`main.rs`に`s2e_record_startup_state!()`を1行足す(`main`の前に受け継いだ`SIGPIPE`の扱いを読むだけ)。no_mainにはしない |
| Q3 | 空・未知の`DEV_WORKFLOW_ENGINE`は、`loop.sh`の起動の最初で`ERROR [engine] DEV_WORKFLOW_ENGINE は未設定・legacy・rust のいずれかにしてください。`と終了2で止まる(段階1bの30から2へ変わる) |
| Q4 | 起動の失敗が2つ重なると、先に動く新しい読み込み器(`-I`で`PYTHON*`を読まない)が標準入出力の失敗で先に止まる。差として認め、比較の個別の期待にする。失敗が1つだけなら旧版と同じ |
| Q5 | `RLIMIT_FSIZE`のソフトの上限が実行ファイルより小さいときは、memfdへ書く間だけハードの上限まで上げ、起動の前に戻して読み直す。ハードの上限が実行ファイルより小さいときだけ、起動の前に止まる(差として記録する) |
| Q6 | 子へ渡す`LC_CTYPE`と`PYTHONCOERCECLOCALE`の2種類の警告を、S2Lと直接の形のS2Eで再現する(2026-11-12 08:55の決定)。`environment-guard-held`は読まない |

#### 起動の形と信頼の起点

| `loop.sh`の呼び出し | 旧版の起動 | rustの起動(新しい読み込み器を経る) |
|---|---|---|
| 開始時の`host-paths`・`bootstrap`(2か所) | `"$PY_ABS" -B <元の配布物のguard>`・作業場所`/` | `"$PY_ABS" -I -c "$NATIVE_LOADER" environment-guard …`。元の配布物の実行ファイル |
| 2回目の`bootstrap`・`verify`・`verify-pair`・`read`・`host-settings`(2か所)・`host-allowlist`(7か所) | `python3 -I -c "$PY_HELPER" environment-run <sha> <guardのコピー>`・`cd /`・`7>&-` | `python3 -I -c "$NATIVE_LOADER" environment-guard-held …`・`cd /`・`7>&-`。コピーの実行ファイルと、旧guardのコピーの照合 |
| `loop-state`の8か所 | `"$PY_ABS" <loop-state.py>`・`loop.sh`の作業場所・fd 7は開いたまま | `"$PY_ABS" -I -c "$NATIVE_LOADER" loop-state …`。コピーの実行ファイル |

- 起動するPython・作業場所・fd 7は、置き換える旧版の起動と同じにする。`loop.sh`は、呼ぶ所(開始時の2か所と`loop-state`の8か所)で`LOOP_NATIVE_ENGINE`が`rust`かで分け、`rust`の枝だけが関数`native_run`を呼ぶ。`environment_call`は、`rust`の枝を先頭に置く。legacyの行は旧版の字面のままで(基準の行は1行も消していない)、起動する引数の列・作業場所・fdは変わらない。照合(`verify_environment`)の30か所の位置と回数は変えない。
- `loop.sh`の内部の値は、`loop.sh`だけが使う接頭辞の付いた名前(`LOOP_NATIVE_ENGINE`・`LOOP_NATIVE_SHA`・`LOOP_NATIVE_RELATIVE`・`LOOP_NATIVE_SOURCE`・`LOOP_NATIVE_START_GUARD_SHA`)にし、起動の最初で`unset`する。#542の設計の`NATIVE_SHA`は、コードの`LOOP_NATIVE_SHA`である。読み込み器の字面の名前`NATIVE_LOADER`は、`check_d2.py`が読む名前のまま変えない。
- エンジンの選択: 引数の解析と検査の直後、`check_host_session`より前に、`launch.sh`と同じ規則で読む(未設定と空文字は別の設定)。
- 起動時の検査: `ORIGINAL_PLUGIN_ROOT`と`PY_ABS`が決まった後、最初の`host-paths`の前に、元の配布物で`launch.sh`と同じ検査(OS・CPU・Linux 5.6以上・`SHA256SUMS`の形・リンクでないこと・通常ファイルで実行できること・選んだ1本のハッシュ値)をし、選んだ1本のSHA-256を親が`LOOP_NATIVE_SHA`として保持する。失敗は`launch.sh`と同じ文で`die 20 native`。
  - 元の配布物の`bin/dev-workflow`を照らすので、`bin`の無い配置(例: skillsだけを手でコピーした配置)では、`plugin.json`の検査(`plugin-root`)より前に`native`で止まる。`setup.sh --copy`は`bin`もコピーするので、旧版と同じ`plugin-root`で止まる。
- 新しい読み込み器(`loop.sh`の`NATIVE_LOADER`。字面は1か所だけ): 親と末尾をリンクを辿らずに開き、通常ファイルを8 MiB・15秒以内で読んで`LOOP_NATIVE_SHA`と照らす → 封を付けられるmemfdへ書いて4つの封を付ける → 封を確かめ、memfdを読み直して照らし直す → 時間切れの印を0にし、4つの信号(`trap -p`で見分けた受け継ぐ扱い)と`LC_CTYPE`(元の有無と値を引数で渡す)を戻して、memfdのfdを`execve`で起動する。失敗は起動せず、`environment-guard`の形は固定の読み込み器と同じ1行、`loop-state`は`ERROR [dev-workflow] 保持した実行ファイルを安全に起動できない`と終了20。`KeyboardInterrupt`は変換しない。
- 2回目の`bootstrap`の後の照合(U2): `bind_environment`の後の照合に続けて、受領の`guard_sha256`が1回目と同じことと、コピーの実行ファイルが`LOOP_NATIVE_SHA`と同じことを親が確かめる(`check_native_receipt`)。違えば直前の照合と同じ文で`die 20 environment`。ふつうは直前の照合が先に止める。
- Rustの失敗から旧版を流し直さない。製品の実行ファイルのパスを指定する環境変数を作らない(段階1bの約束)。

#### rustの条件

- Linux 5.6以上・memfdを作って実行できること(`vm.memfd_noexec`が2の機械と、memfdの実行を止める仕組みのある機械では`native`か読み込み器の1行で止まる)・`os.execve`がfdを受けるPython・`RLIMIT_FSIZE`のハードの上限が実行ファイル以上(Q5)。利用者向けの説明は[runtime-requirements.md](../plugins/dev-workflow/skills/do-task/references/runtime-requirements.md)にある。

#### R4Pへ引き継ぐ事実(再帰の深さ)

- 旧版の再帰の上限に当たる深さ(設計のレビューでの試し。2026-11-27・Python 3.10.12): 直接の起動998・hookの形996・`loop.sh`の形993。
- 読み込み器を経た形(`environment-guard-held`)は、直接の形より5段浅い所で落ちる。利用者フォルダの深さで、直接の形は990段が全コマンドで通り、読み込み器を経た形は985段まで通る(986段は`host-allowlist`だけ、987段は全部が落ちる)。`check_d2.py`の`depth`の群が境目を固定している。
- hookの形(996)は`loop.sh`の形(993)と違う。R4Pで`hook`をRustへ移すときは、hookの形の境目を測り直す。

#### 製品の使い方の字面

- D2の前(段階1b・v4.53.0): `使い方:`の下に`dev-workflow --version`・`--help`・`probe --json`・`probe --self-sha256`・`resolve-task-dir --project-root ROOT [--task-dir PATH]`の5行。
- D2の後: 上の5行に`dev-workflow loop-state COMMAND [ARGS...]`・`dev-workflow environment-guard COMMAND [ARGS...]`・`dev-workflow environment-guard-held COMMAND [ARGS...]`の3行を足した。`launch.sh`の`legacy`の枝は変えず、未設定・`legacy`で新しい3コマンドを呼ぶと、今までどおり旧版の未登録コマンド(終了2)になる。

#### 検査(#391のP1〜P15)

| 性質 | 確かめる所 |
|---|---|
| P1・P2・P11(信頼の起点・自分を確かめない・窓) | loop-selftestのrustの単位(コピーと元の配布物の実行ファイル・`SHA256SUMS`の改変、過去の状態領域の実行ファイル)・`scripts/test_loop_startup.py`の`NativeLoaderTests`(FIFO・読む途中の差し替え・封の前の書き換え・memfdを作れない・実行できない・時間切れの印) |
| P3・P6・P8・P12・P14・P15 | loop-selftestの全節をrustでも流す単位(`scripts/loop-selftest-rust.tsv`に節ごとの扱いと件数を固定)と`check_d2.py` |
| P4・P5・P10・P13 | 製品の2つの形でS2Eの比較(CIの`d2`) |
| P7・P9 | loop-selftestの`python3`の包みの記録(rustの起動は旧版のguard・loop-stateを起動しない)・`NativeLoaderTests`(fd 7と照合のパイプを渡さない・memfdが残らない) |
| 混在・hook・エンジン・起動時の検査 | loop-selftestのrustの単位・`scripts/test_native_mixed_state.py`(旧 guard のテストの`scripts/test_environment_guard.py`とは分けた。あちらの全メソッドはS2Eの比較器の対応表が数えるため)・`scripts/test_native_launch.py`(`launch.sh`と`loop.sh`の判定が同じ) |

### diff-snapshotとimplement-guardの配布(D3)

[#626](https://github.com/Yuki-Maeda-valour/workflow/issues/626)(D3。段階3)で、S3D(`diff-snapshot`の全モード)とS3I(`implement-guard`の6サブコマンド)を製品の実行ファイル`dev-workflow`に登録し、do-taskとship-taskの手順から共通入口`launch.sh`で起動する。
- `DEV_WORKFLOW_ENGINE=rust`のときだけRustを使う。未設定と`legacy`は、同梱の旧版(`implement-guard.sh`・`diff-snapshot.sh`)を起動する。旧版の2本は1バイトも変えない(SHA256は`scripts/test_native_distribution.py`が固定する)。
- 段階4の旧Pythonの5本(`review-guard.py`・`integrate-guard.py`・`implementer-choice.py`・`adopt-candidate.py`・`implementation-git.py`)が中で起動する`diff-snapshot.sh`は、`rust`でも旧版である。
- 出典は#626の本文(設計)である。起動の形・入口が無い配置の扱い・設定しない人に変わる7つは、[runtime-requirements.md](../plugins/dev-workflow/skills/do-task/references/runtime-requirements.md#diff-スナップショットと実装の前後の保護の起動)を正本とする。検査は[docs/testing.md](testing.md#d3の検査)にある。

```mermaid
flowchart LR
  skill["do-task と ship-task の手順"] -->|"bash launch.sh コマンド名"| entry["共通入口 launch.sh"]
  entry -->|"未設定・legacy"| old["旧版の .sh(変えない)"]
  entry -->|"rust: 閉じた標準出力と標準エラー・OS・CPU・SHA256 を検査"| new["製品の実行ファイル"]
  py["旧 Python の 5 本(段階4)"] -->|"直接起動"| old
```

#### 決めたこと(D3)

| 番号 | 決めたこと | 理由 |
|---|---|---|
| K1 | 手順の起動は`bash "<プラグインルート>/bin/dev-workflow/launch.sh" <名前> …` | 引数・環境変数・プロセス番号・許可の判定が、旧版の直接の起動と同じになる。`sh`の形は、名前に`.`を含む環境変数とexportした関数を落とすことがあり、`bash`だけを許した無人ループで拒否される |
| K2 | 旧版のパスは、物理パスにそろえて渡す | 使い方の表示とエラーの文の中のパスが、直接の起動と同じになる |
| K3 | 旧版の枝は、旧版のファイルが読めるかだけを確かめる | bashの版などの要件とエラーの文を変えない |
| K4 | `rust`の2コマンドだけ、標準出力か標準エラーが閉じていれば、入口が`ERROR [stdio]`と終了1で止める | 旧版が0以外で終わる入力を、Rustが0にしない。確かめは3番への複製で行う(bashは、同じ番号への複製を確かめずに成功にするため)。bashが、閉じた番号に入口のファイル自身を開いたときも、閉じていたと見なす。Macでは`/dev/fd`の番号と元のファイルを`-ef`で比べられないので、代わりに、その番号を追記で開けるかを見る(読み取りだけで開いた入口のファイルでは失敗する) |
| K5 | 受け継いだ`SIGPIPE`の扱いは、製品の入口が控えた値を2つの部品へ渡す | `main`より前の処理を増やさない |
| K6 | 段階4の旧Pythonが中から起動する所は変えない。`restore-taskmd`は単独のコマンドとして登録しない | 段階4の範囲 |
| K7 | 実行ファイルは`opt-level = "s"`(大きさ優先)で作る。照合1回で読む最大は48 MiB以下、Mac共通は8 MiB以下にする | 設定しない人の無人ループの余裕を残す。時間は、今までの設定(3)と比べて1割を超えて遅くならないことを確かめた |
| K11 | 入口が無い配置では、未設定と`legacy`のときだけ旧版を直接起動する。`rust`・空文字・ほかの値は止める | 今動いている配置を止めず、`rust`を選んだ人を黙って旧版で動かさない |
| K13 | `launch.sh`の変数と関数の名前を、`dwl_`で始まる名前に変える | 利用者がexportした同じ名前を書き換えない |
| K14 | `restore_taskmd_supervised`は、第1引数のファイル名が`launch.sh`なら`implement-guard restore-taskmd`を、ほかなら今までどおり`restore-taskmd`を足す | 入口の無い配置と、旧版を直接調べる自己テストが、今のまま動く |
| K15 | 無人ループの`grants`(旧`host-check.py`と、未配布のRust)は、配る実行ファイル3本の決まったパスだけを16 MiBまで読む。ほかのファイルは4 MiBのまま(#642) | Mac共通の実行ファイルが4 MiBを超え、設定しない人の無人ループも始まらなくなる。上限は、控えを作る側(`environment-guard.py`の`MAX_FILE`)と同じにする |

#### 新しく認めた差(D3)

- 次の2つだけである。
- K4: 標準出力か標準エラーを閉じて起動すると、旧版が0で終わる場面(標準エラーを閉じた`compare`など)でも、`rust`は終了1で止まる。記録は作らない。
- Macだけの差: 標準出力の読み手がいなくなり、`SIGPIPE`で終わるとき、旧版はその回に作りかけた物を残し、Rustは消す。
  - `take`では作りかけの記録と所属の印、`compare`では記録の中の作業用のフォルダ(`.work-`で始まる名前)である。先に在った記録は消さない。
  - 原因は、Macのbashがこの信号で終わるときに後始末をしないためと推測する(未確認)。Linuxのbash 5.2.21と5.3.15は、後始末をする。
  - 旧版は信号で終わる(異常終了)。Rustも同じ信号で終わり、消すのは自分がその回に作った物だけなので、検査の判定は緩まない。
  - `check_d3.py`の`e4`が、旧版だけに残る物の場所を固定して比べる。別のコマンドの同じ種類の差は「文字コードの扱い(#583)」の13件にある。
- 移した2つの道具の差は、それぞれの移植で認めた差([S3I-A〜S3I-C2](#認めた差と比較の前提の外s3i-b)・[S3D](#s3dに限る承認済みの差))のままである。
- 実行ファイルを、入口を通さずに直接起動する形は、使い方として案内しない。この形では、閉じた標準入出力の差(2026-11-12 08:55の決定)が残る。

#### 子の終了を待つ間隔(diff-snapshot)

- 登録の後の時間の測定で、未追跡のファイル1件ごとに約50ミリ秒かかり、旧版より約3.6倍遅いことが分かった。
- 子の出力がすべて閉じた後に、終了を拾えるまで25ミリ秒まるごと眠っていたためである。0.1ミリ秒から始めて25ミリ秒まで倍にする形に直した(`native/crates/platform/src/diff_snapshot/process.rs`)。
- 結果・期限・子の回収の経路は変えていない。

#### 同じ配布で直す物

- [#574](https://github.com/Yuki-Maeda-valour/workflow/issues/574): 配布済みの`loop-state`のYAMLの読み取りの差3種類。ソースの直しは#548で済んでいて、実行ファイルを作り直して配る。
- [#609](https://github.com/Yuki-Maeda-valour/workflow/issues/609): `tool-versions.sh`が、起動できない道具を「足りる」と出すことがある件。終了値126・127の出力から版を読まない。実行の権限が無いファイルも「足りる」としない。

#### 戻し方

1. 利用者: `DEV_WORKFLOW_ENGINE`を外すか`legacy`にする。記録の形は同じなので、途中の作業も旧版で続けられる。
2. 入口か手順の不具合: 手順の起動の形と`launch.sh`の枝だけを戻し、次のパッチ版で配る。
3. 実行ファイルの不具合: 直したソースから作り直し、5ファイルを1組で取り替える。PRの全体は戻さない(#574の不具合が戻るため)。

### implement-agentの引数の検査の区間(R4X-1)

[Issue #545](https://github.com/Yuki-Maeda-valour/workflow/issues/545)で、`plugins/dev-workflow/skills/do-task/scripts/implement-agent.sh`(以下「旧版」。sha256 `9486ca0790125567e44f047fbfe2b7db062fe63ef2145fb753f817a814891f58`)の1〜714行と、保護領域の候補が1つも残らないときの725行を、開発用Rustソースへ移した。
開発中で未配布である。製品CLIの登録表・help・既存の呼出元・`plugins/` の下・版・`CHANGELOG.md` は変えていない。R4X-1 は配る物と版を変えない(版は取り込んだ main のまま)。
715行から後の `--dry-run` の終わりまでは、下の [R4X-2 の節](#implement-agentの保護領域の作成からdry-runまでr4x-2)にある。ヘルプ照合から後は [R4X-3 の節](#implement-agentのヘルプ照合から後r4x-3)にある。`review-agent.sh` のランナーを起動する前までは [R4X-4 の節](#review-agentのランナーを起動する前までr4x-4)にある。`review-agent.sh` の起動から後は [R4X-5 の節](#review-agentの起動から後と出力の正規化r4x-5)にある。

- 検査専用入口 `implement_agent_contract`(cargoのexample)だけが呼ぶ。部品は `native/crates/cli/src/commands/implement_agent/`、OS の呼出しは `native/crates/platform/src/implement_agent.rs` にある。
- 境界の印(途中で止める行と終了値99)は、R4X-3 で無くなった。どの起動も、旧版の最後まで動く。
- 製品の入口には止め所の呼び返しを渡さない(何もしない)。比較のための操作は、example だけが受ける先頭の隠しの引数で有効にする(R4G の `--r4g-clock` と同じ形)。
  - `--r4x1-stop <フォルダ>`: フォルダの `point` に書いた止め所(書式は R4X-2 の節)で、`stop-<地点>` の印を書いてから、フォルダの `fifo` の1バイトの合図を待つ。フォルダが使えなければ `ERROR [r4x-1-stop] <理由>` と終了値2。
  - 隠しの引数は、この1つだけである。先頭でない所の `--r4x1-stop` は、旧版と同じく不明な引数として扱う。
- 390・391行の道具の Rust の再現は、隠しの引数を使わずに確かめる。
  - 基準の容器で本物の `dirname`・`basename` を流して測った結果を、固定期待 `native/ci/implement_agent_fixtures/tool_outputs.json`(594件)にした。
  - Rust の単体テスト(`tests.rs` の `tools_match_the_measured_gnu_outputs`)が、固定期待の訳から作った翻訳ファイルで、Rust の再現と照らす(540件)。道具を起動しないので、全 OS で流れる。残りの54件は `ja_JP.eucJP` の地域設定で、決定の表の (2) のとおり Rust が道具を起動する。
  - 比較器の範囲 full は、基準の容器で本物の道具をもう一度流し、固定期待が今も出ることを確かめる(合わなければ失敗)。

#### 維持する契約

- 終了値: 2(usage)・20(internal。ERR の罠・`--cwd` の実体を解けない・候補が1つも残らない)・143・129・130(罠を張った後の TERM・HUP・INT)・1(中止の処理の中の書き込みの失敗)と、信号で終わる場合(罠を張る前の TERM・HUP と、コマンド置換の地点の INT と、既定の SIGPIPE・SIGXFSZ。どれも EXIT の罠を走らせてから、その信号で終わる)。
- stdout: 旧版の道具が stdout へ出す物だけ(`-` で始まるプロンプトのパスの `grep --help` など)。
- stderr: `ERROR [<理由コード>] <説明>` の行・使い方(旧版の2〜98行のコピー `usage.txt`)・bash の文(起動時の警告・書き込みの誤り・`[` の誤り・cwd の誤り・ジョブの知らせ)・旧版の地点で道具が出す文(`dirname`・`basename` の誤りと、その訳)。
- ファイル: 1〜714行で旧版はファイルを作らない(715行から後に作る物は R4X-2 の節)。
- bash の実行時の再現(S3I-A の部品をコピーして、`implement-agent.sh` の罠の時点に合わせた):
  - 罠の時点は3つ: 起動(152行の前)・EXIT の罠の後(152行。bash は終わりの信号に処理を置く)・TERM・HUP・INT の罠の後(517〜519行)。起動時に無視されていた信号には罠を張らない。
  - EXIT の罠の後に EXIT の罠を走らせてから、その信号で終わる信号は、bash 5.2.21 の `sig.c` の終わりの信号の表(`terminating_signals`)に合わせた。
    - Linux: SIGHUP・SIGINT・SIGILL・SIGTRAP・SIGABRT・SIGFPE・SIGBUS・SIGSEGV・SIGSYS・SIGPIPE・SIGALRM・SIGTERM・SIGXCPU・SIGXFSZ・SIGVTALRM・SIGUSR1・SIGUSR2。Mac は SIGEMT も入る。
    - SIGPROF は表の中で `#if 0` なので入らない(EXIT の罠を走らせずに既定で終わる)。表は `platform/src/implement_agent.rs` の `TERMINATING_SIGNALS`(罠の3つを除く)にあり、単体テストが中身を確かめる。
  - 起動したときに、bash と同じく、自分の SIGQUIT を無視にし、SIGCHLD を既定に戻す(bash は自分には `sigchld_handler` を置く)。起動する子には、exec の前に、受け継いだ扱い(無視されていた SIGCHLD・SIGQUIT は無視のまま)を戻す。
  - `trap - TERM HUP INT ERR`(中止の処理)の後に同じ信号をもう一度受けると、bash は EXIT の罠を走らせてから、その信号で終わる。Rust も、罠を外した後に受けた信号を記録し、同じ順で終わる。
  - ERR の罠(`on_err`)の行は、旧版の同じ失敗の場所の行番号を出す。表は `sites.rs` にあり、単体テストが旧版のその行の字面を確かめる。
  - 組み込みの `echo` の書き込みの失敗の文と glibc 2.39 の溜め方、使い方を出す2つの `sed` の終わり方(4・141・153)を合わせる。
  - 起動時の `PWD`・`OLDPWD` の取り込み、`shell-init`・`job-working-directory`・`SHLVL`・`BASH_XTRACEFD`・範囲の外の `BASH_COMPAT`・setlocale の警告の文と順を合わせる。
  - 352行の一時的な `LC_ALL=C` を戻すときの setlocale の警告(行354)と、起動した `grep` が信号で死んだときのジョブの知らせの行(`%5d` の pid・24桁の詰め・`(core dumped) `)を合わせる。
- 論理の cwd を値として持ち、論理の `cd`(`-L`・`-P`・`-e`・`--`・`-`・`HOME`・`OLDPWD`・字面のまま移り直す)と `pwd -P` と 699行の `real_dir` を再現する。Rust はプロセスの cwd を移さない。Mac は、フォルダを固定する間だけ、処理するスレッドの cwd を移す(R4X-2 の節)。
- 道具の文の地域設定: gettext の選び方(`LANGUAGE`・`LC_ALL`・`LC_MESSAGES`・`LANG`・`LOCPATH`。`C`・`POSIX`・`C.UTF-8` では `LANGUAGE` を見ない)と、翻訳ファイル(`coreutils.mo`・`libc.mo`)を実行時に読む。探す順は `/usr/share/locale` の全部の形、次に `/usr/share/locale-langpack` の全部の形である(基準の容器で strace で確かめた)。ASCII の地域設定では、仮名・漢字・ハングルなどを1字ずつ `?` にする。ほかの字を含む訳は、道具を起動して任せる(#583。[文字コードの扱い](#文字コードの扱い583))。
- `dirname`・`basename` は GNU coreutils 9.4 と glibc 2.39 の `getopt_long` の規則(短縮・`=値`・`--help`・`--version` の出力・誤りの文と訳)で Rust が作る。
- bash が子へ渡す環境(352行の `grep` と、決定の表の (2) の `dirname`・`basename`): S3I-A の `childenv` と同じ規則で、表は `implement-agent.sh` 用に作った。`set +o posix` で外れる `POSIXLY_CORRECT` と `unset` した `CDPATH` は渡さない。配列(`CMD`・`WRITE_TOKENS`・`PROBE_TOKENS`)は渡さない。`LOG_SWAP_PY` は受け継いだ値をそのまま渡す。`_` に起動したパスを足す。

#### 当てた決定と、道具を起動する2つの場合

設計(Issue #545)の「旧版との差と、決定の当て方」の表の行だけを当てた。表に無い差は認めていない。

- 旧版の実行環境のパス(2026-11-11 17:58・21:35): bash の文の先頭の呼出名は固定名 `implement-agent.sh`、起動時の警告の先頭は固定名 `bash`。
- 途中で切れる出力(22:26・22:38): 比較器は、置き換えた故障の無い旧版の出力で3つの場合に分ける。
- bash の実行環境(22:31)と追加の決定3(09:58): bash 自身の行は英語。`BASH_ENV` などの効果は再現せず、比較の入力に使わない(`native/ci/implement_agent_fixtures/excluded_env.json`)。
- 旧版の地域設定での bash 自身の行(22:31): 比較器が `bash.mo`・`libc.mo` から作った表で英語へ戻してから比べる(行番号の「1 行:」と「行 1:」の2つの形・ジョブの知らせの詰めの計算し直し・EUC-JP の行を含む)。
- 外部の道具(23:19): Rust は `sed`・`timeout`・`gtimeout`・`python3` を起動しない。`timeout -k 1 1 true` の確かめ(472〜477行)は、この区間では結果を使わないので行わない。道具が PATH に無い・GNU でない・壊れているときの差は認める。
- 道具を起動する2つの場合(23:19 の「Rust の中で同じ結果を作れないもの」):
  1. `-` で始まるプロンプトのパス: `grep -q '[^[:space:]]' <パス>` を、bash と同じ PATH の探し方・bash が子へ渡す環境(`LC_ALL=C` を足す)・stdin と stdout を受け継ぎ stderr を `/dev/null` で起動する。ほかのパスは Rust がファイルを読み、NUL と C の地域設定の空白6文字のほかのバイトがあるかを見る。
  2. `LC_CTYPE` の文字コードの名前が `UTF-8` でも `ANSI_X3.4-1968` でもない地域設定(と、訳が UTF-8 でない翻訳ファイルにあるとき): 390・391行の `dirname`・`basename` を起動して、その stdout・stderr・終了値を使う(R4X-2 の `mktemp` なども同じ当て方にした)。
  - #583 で、文字コードの名前が `ANSI_X3.4-1968` で、訳に、`?` になると確かめていない字があるときも足した([文字コードの扱い](#文字コードの扱い583))。
  - exec の前に、受け継いだ信号の扱いと止め(`SIGCHLD` を除く)へ戻す。exec に失敗したら 126・127 として扱う。
- 道具の版(00:35): 基準は Ubuntu 24.04(bash 5.2.21・coreutils 9.4・sed 4.9・grep 3.11・glibc 2.39)。翻訳の包みは、在ることを確かめて記録するだけにする。
- 競り合いと順序を決めない流し方(06:58 の追加の決定2): 信号は、旧版も Rust も同じ止め所で止めて送り、全部を比べる。止め所ごとに旧版を何回も流し(比較器の段「止め所の揺れ」)、揺れが無いことを確かめた(揺れた地点は無かった)。
- 起動時に閉じた標準の fd(08:55): Rust の標準の初期化をそのまま使い、旧版と Rust をそれぞれの固定期待(`closed_fds.json`。20件)で確かめる。
- bash の ERR の表示と書き出しの失敗の文(08:55): C の地域設定の errno の文は R4R の `restore_taskmd::errno_text` の表を使う。
- 記憶域の不足・処理系の資源の上限(00:28・00:42): 比較の前提の外。`RLIMIT_FSIZE` による書き込みの故障は比べる。core_pattern がファイル名なら、比較器は core を残しうるケースで `RLIMIT_CORE` を0にする。
  - ジョブの知らせの行を比べる2件(`grep--help-知らせ-{C,ja}`)は、旧版と Rust の両方を `RLIMIT_CORE` 1 で流し、`(core dumped)` が付かない形に決める(起動の包み `launcher.c` の `--core1`)。
    - 理由: core の送り先がパイプ(Ubuntu の apport・CI の systemd-coredump)のときは、上限0でも core を送るのが止まらない。そのため、同時に送れる数の上限(`core_pipe_limit`)などで `(core dumped)` の有無が揺れる。Linux は上限1では core を作らない。
    - 上限1は、失敗の境目を変える上限(00:42 の決定の対象)ではなく、旧版と Rust に同じ値を当てる。
  - `(core dumped) ` の付いた形の字面と詰めは、Rust の単体テスト `job_notice_line_matches_bash_format` と比較器の自己検査で確かめる。旧版との比較には、この形のケースは無い。
- 自分自身を指すパス(22:31): 比較器はこの形の入力を持たない。
- 子の環境に処理系が足す値(02:41)・旧スクリプトの内部の変数と同じ名前(14:24): 上の「維持する契約」の子の環境のとおり。

#### 止め所

| 地点 | 旧版の行 | 罠 | 地点の種類 | 罠の無い信号の扱い(基準の容器で測った) |
|---|---|---|---|---|
| `grep` の後 | 352 | 張る前 | 前面の子を待つ | TERM・HUP は子を待たずに EXIT の罠の後にその信号で終わる。INT は子が普通に終われば続く |
| `dirname` の後 | 390 | 張る前 | コマンド置換の中の子を待つ | TERM・HUP・INT とも、EXIT の罠の後にその信号で終わる(INT も SIGINT で終わる。終了値130ではない) |
| `basename` の後 | 391 | 張る前 | コマンド置換の中の子を待つ | 同上 |
| `mkdir` の後(R4X-1 での名前は「境界」) | 715 | 張った後 | 前面の子を待つ | 罠のある信号は、子を待ってから `on_signal`(143・129・130) |

- 715行から後の地点は、R4X-2 の節の表にある。
- 旧版は、比較器が PATH の先頭に置いた観測用の包み(`observer.c`)で止める。Rust は呼び返しで止める。Rust が道具を起動するケースでは、包みが止め、Rust の呼び返しは止めない。
- 実測と設計の記述の違い: 設計の止め所の表は「`grep` の後(354 行の setlocale の警告より前)」と書いた。基準の容器の bash 5.2.21 では、bash は `grep` を fork した直後に一時的な `LC_ALL=C` を戻し(354行の警告)、次に `job-working-directory` の文を出してから子を待つ。Rust は実測に合わせ、この2つを止め所より前に出す(比較器のケース「grepとLC_ALL」と「cwdが消えた」で確かめた)。

#### Mac での比べ方

設計(Issue #545)の「Mac は S3I-A と同じ扱いにする」を、次の形で当てた。

- ケースの一覧は、走っている機械に依らない。機械で分かれるケースは、範囲 full に常に入れ、範囲 mac では Mac で流さない理由(`mac_unperformed.json`。R4X-4 と #583 で足した分を含めて1,793件)で外す。範囲 mac は1023件である(件数は #582 で2件を足した後)。
- Mac で旧版と直接比べるのは、`--mac-old-bash <bash 5.2.21 の絶対パス>` を渡したときだけである(#583)。機械に入っている bash で比べ方が変わらないように、Homebrew の bash が在っても、引数が無ければ使わない。手順は [testing.md](testing.md#mac-の実機で旧版と比べる583) にある。
- 引数を渡さない Mac(CI の Mac の実行機)では、Rust の結果を Mac の固定期待 `native/ci/implement_agent_fixtures/mac_fixed.json` と、旧版との比較と同じ置き換えの規則で比べる。
  - 固定期待は、基準の容器の範囲 full で旧版を流した結果だけから作り、範囲 full のたびに作り直して同じかを確かめる。
  - 範囲 mac の1023件のうち946件を入れる。旧版の結果が Linux と Mac で変わりうる77件(Rust も `grep` を起動する76件・`//` で始まる `dirname` の値の1件)は、名前と理由を付けて Mac の未実施にする。一覧の外の未実施は失敗にする。
  - Linux では `R4X1_SIMULATE_MAC=1` で、この流れを模擬できる(終了値3。合格に数えない)。件数と手順は [testing.md](testing.md#mac-の固定期待旧版を流さない-mac) にある。

#### この区間で旧版との比較では見えない部分

R4X-1 では、論理の `cd` の値・EXIT の罠の中身・翻訳ファイルを探す順・組み込みの書き込みの誤りの文・訳した errno の文を、Rust の単体テストだけで確かめた。R4X-2 で、翻訳ファイルを探す順のほかの4つを、旧版との比較と変異に入れた(R4X-2 の節の「旧版との比較では見えない部分の扱い」)。

```text
旧版(bash implement-agent.sh <引数>) ──┐
                                        ├─ 同じパスの配置・同じ argv・同じ環境・同じ stdin → 終了値・stdout・stderr・ファイルの残り・道具の起動の記録を比べる
implement_agent_contract <引数> ────────┘   (R4X-1・R4X-2 の比較は、937行の手前で両方を止めて比べる)
```

API は [native/README.md](../native/README.md#implement-agentの引数の検査の区間r4x-1)、比較の手順と件数は [testing.md](testing.md#r4x-1の比較) に記す。

### implement-agentの保護領域の作成からdry-runまで(R4X-2)

[Issue #565](https://github.com/Yuki-Maeda-valour/workflow/issues/565)で、R4X-1 と同じ旧版(`implement-agent.sh`。sha256 `9486ca07…`)の715〜936行(保護領域の作成・ログの置き場の固定と開く・記録の頭・プロンプトの長さ・判定1〜3′)と、965〜974行(`--dry-run` の終わり)を、開発用Rustソースへ移した。
開発中で未配布である。製品CLIの登録表・help・既存の呼出元・`plugins/` の下・版・`CHANGELOG.md` は変えていない。
937〜964行のヘルプ照合から後は、下の [R4X-3 の節](#implement-agentのヘルプ照合から後r4x-3)にある。`review-agent.sh` の起動の前までは、[R4X-4 の節](#review-agentのランナーを起動する前までr4x-4)にある。`review-agent.sh` の起動から後は [R4X-5 の節](#review-agentの起動から後と出力の正規化r4x-5)にある。

- 入口は R4X-1 と同じ検査専用の `implement_agent_contract` である。部品の置き場も同じで、`unsafe` は `native/crates/platform/src/implement_agent.rs` の中だけにある。新しい外部の crate は足していない。
- `--dry-run` を付けた起動は、旧版の最後(終了値0)まで動く。
- `--dry-run` を付けない起動は、ログに `- 書き込み範囲(argv 照合): …` の行を書いた後、937行のヘルプ照合へ進む(R4X-3)。R4X-2 の時点では、ここで `[r4x-2-boundary]` の行と終了値99で止めていた。

```text
保護領域(715〜726行) → ログの置き場の固定と開く(735〜862行) → 記録の頭(867〜894行)
  → プロンプトの長さ(899〜902行) → 判定1〜3′(905〜935行) ─┬─ --dry-run あり → 終わりの行と stdout の1行・終了値0(965〜974行)
                                                             └─ --dry-run なし → ヘルプ照合から後(937行から。R4X-3)
```

#### 維持する契約(R4X-2)

- 終了値: 0(dry-run)・2(usage)・3(not-found)・4(self-host)・11(no-writemode)・12(prompt-too-large)・20(internal)・143・129・130(中止)・1(`cleanup` の失敗と、中止の処理の中の書き込みの失敗)と、既定の SIGPIPE・SIGXFSZ での終わり。
- stdout: dry-run の解決後のコマンド1行と、R4X-1 の `grep` の出力だけ。
- stderr: `NOTE: ログ: <パス>`・差し替えの `NOTE`・`ERROR [<理由コード>] …` と、bash と道具の文。
- ログ: 全バイト(日時の値と保護領域の名前の扱いは、下の決定の表)と、ファイルの mode(`0666 & ~umask`)。
- ファイル: 保護領域(mode は `0700 & ~umask`)は、終わるときに消す。候補のフォルダと、固定のために作った階層は残る。
- 置き場の安全の性質: symlink を辿らない・検査と作成の間の差し替えで外へ書かない・上書きしない。
  - Rust は、固定したフォルダ(入って実体を確かめたフォルダ)からの相対の名前で作り・開く。検査と操作の順は旧版と同じである。
- プロセスの cwd は移さない。bash が覚える字面の cwd と、いま居るフォルダを、1つの値として持つ。
  - Linux は、いま居るフォルダの fd を持つ(`O_PATH|O_DIRECTORY` で開き、開いた直後にその fd の `.` を調べて検索の権限を確かめる)。
  - Mac は、フォルダに入って・確かめて・作り・開く間だけ、処理するスレッドの cwd を移す(下の「Mac のフォルダの固定」)。
- `cd -P` と `pwd -P` のパスは、bash 5.2 の `sh_physpath` と同じ規則で解く。C ライブラリの `realpath` は、先頭の `//` を残すもの(musl)と消すもの(glibc)があるので使わない。
  - 先頭のちょうど2つの `/` は残す。`/` を指すリンクの後に `/x` が続くと `//x` になる。
  - リンクの段数の上限は、bash を組んだ機械のヘッダの値(Linux は20、Mac は32)である。Mac の値は実機では未確認。
  - 解けないときは、旧版と同じく、移った先のフォルダの `getcwd` の値を使う。パスの字から引き直さないので、起動時の cwd の親に検索の権限が無いときも、リンクが kernel の上限の40段のときも、旧版と同じになる。例外は、Mac で認めた差(下の「Mac の `getcwd`」)だけである。
    - Linux は、移った先のフォルダを開いた fd から読む。実体のパスが4096バイト以上のときは、下の「パスが長いときの `getcwd`」の手順で組み立てる。
    - Mac は、子プロセスの中でそのフォルダへ移り、本物の `getcwd` を呼ぶ。旧版の `$(pwd -P)` と同じ形である。親の側のスレッドの cwd は移さない(下の「Mac の `getcwd`」)。
    - Mac では、親に検索の権限が無いと、旧版も Rust も失敗する見込みである(Apple の公開ソース `Libc` の `getcwd.c`)。実機では未確認。
- ログは、旧版の `exec 7>` と同じ論理の番号7で書く。プロセスの本物の fd 7 には触れない。

#### 測って分かった旧版の動き

基準の容器(Ubuntu 24.04・bash 5.2.21・coreutils 9.4・glibc 2.39)で測った。Rust はどれも同じにした。

- 相対の `XDG_STATE_HOME`: 保護領域は起動時の cwd の下にできる。ログの置き場の固定に失敗して止まると、`rm -rf` が固定した置き場から相対で探すので、保護領域が残る。
- `cleanup`(150行)の失敗:
  - ERR の罠が残っている終わり方(dry-run の `exit 0`)では、`ERROR [internal] 予期しない失敗(終了コード 1・行 150)` を続けて出し、終了値20になる。
  - `die`・`fail_usage`・`on_err`・中止の処理の後は、終了値が1に変わる。SIGPIPE・SIGXFSZ で終わる途中では、信号のままである。
- 開くときに読み手のいない FIFO が置かれたとき: `open` で待つ。罠のある信号が届くと、待ちをやめて中止の処理に進む。`open` の呼出しは1回だけで、割り込まれてもやり直さない。
- `rm -f`(150行)が黙って成功にする失敗: ENOENT・ENOTDIR・EINVAL・EILSEQ の4つ。基準の容器の GNU rm 9.4 で、`unlinkat` の失敗を差し込んで確かめた。
  - 保護領域の途中が通常ファイルに替わっていても、終了値は変わらない。
  - Mac の BSD の `rm -f` は ENOENT だけを成功にする(Apple の公開ソース `file_cmds` の `rm.c`)。Mac の Rust はこの規則に合わせた。Mac の実機の旧版とは比べていない(未実施のケース6件)。
- `mkdir -p`(715・846行)は、自分で今作った階層へ、symlink を辿らずに下る。もとから在る階層の symlink は辿る。
  - Rust も同じにした。Linux は開いたフォルダの fd から下る。Mac も fd を持ち、読み取り権限が無くて開けない階層だけは、種類を確かめてから字面で下る。
- 899行の `<` は、パイプの中の子が開く。プロンプトが FIFO なら、書き手が来るまで待つ。その間に届いた、罠のある信号は、子が終わってから中止の処理に進む。
- 868行の1つ目のコマンド置換(`dirname`)の間に届いた、罠のある信号:
  - bash は、同じ語の2つ目の `$(…)` の終わりを探す間に罠を走らせようとする。罠の文字列の読み方が崩れ、`implement-agent.sh: trap: line 2: unexpected EOF while looking for matching` で始まる行を出して終了値2で終わる(INT では `trap` が `interrupt trap` になる)。143・129・130 にはならない。
- 入っていない地域設定の `LC_ALL`: モデルの行を書く所で、`line 260`・`line 263` の setlocale の警告が出る。`--model` が無ければ2行、あれば263行の1行である。
- 874行より前(`LOG_FD_OPEN` が0の間)の信号と失敗は、開いたログに何も書かない。空のログが残る。

#### 当てた決定(R4X-2)

R4X-1 の「当てた決定と、道具を起動する2つの場合」を引き継ぎ、設計(Issue #565)の「旧版との差と、決定の当て方」の表の行だけを足した。表に無い差は認めていない。

- 外部の道具(2026-11-11 23:19): Rust は `mkdir`・`chmod`・`mktemp`・`date`・`wc`・`tr`・`rm`・`cut`・`dirname`・`basename`・`python3` を起動しない。文は、旧版の言語の設定に合わせて Rust が作る。
  - R4X-1 の (2) の場合(文字コードが UTF-8 でも ASCII でもない地域設定など)だけ、文を出しうる `mktemp`(726行)・`dirname`・`basename`(868行)・`wc`(899行。文を出すときだけ)・`rm`(150行)を、旧版と同じ引数・環境・入出力で起動する。
  - Mac で、固定したまま終わるときの `rm` は、この場合でも起動しない。この組は Mac では未実施である。
- 実行ごとに変わる出力(2026-11-11 22:31・2026-11-12 06:58): 由来を確かめて伏せ、ほかは全部を比べる。
  - 保護領域の名前: `implement-` の後の6文字だけを伏せる。6文字が `[A-Za-z0-9]` で、ログ・文・木に出る名前が1つに揃うことを確かめる。
  - 実行日時: 値だけを伏せる。形と、始めと終わりの時刻の間にあることを、同じ `TZ`・`TZDIR` で流した本物の `date` で確かめる。
  - `RLIMIT_FSIZE` で途中で切れた欄は、残った字が形と時刻の前の部分に合うことを確かめて伏せる。
- 旧スクリプトの内部の変数と同じ名前(2026-11-12 14:24): 再現しないのは `LOG_SWAP_PY` だけである。`TIMEOUT_BIN` は、472行の時点の PATH から `timeout`・`gtimeout`・空のどれかに決める。ほかの変数は、子を起動する時点の値を渡す。
- `BASH_ENV`(2026-11-11 22:31・2026-11-12 09:58): 比べる入力には使わない。検査と `cd`・開く操作の間で、旧版だけを止める道具として使う。Rust には渡さない。
- 自分自身を指すパス(2026-11-11 22:31): `/dev/fd/7` が使えない環境は、比較の前提の外である。Rust は開いた fd を直接調べる。
- 道具が無い・GNU でない(2026-11-11 23:19): Mac の差し替えの照合で、旧版は `python3` が無いと「差し替えられた」と見なす。Rust は自分で比べるので、その差を認める。
- 中間の書き込み(2026-11-12 00:35): 大きな `DEV_WORKFLOW_HOST_CLI` で、bash が内部の一時ファイルを作れない故障は再現しない。

#### Mac のフォルダの固定(2026-12-25 の決定)

この決定は、R4X-2 #565 の Mac の経路だけに当てる。旧版との差は認めない。

- 方法: `pthread_chdir_np`・`pthread_fchdir_np` で、処理するスレッドの cwd だけを移し、相対の名前で作り・開く。プロセスの cwd は変わらない。
- 理由: フォルダを検索の権限だけで開く `O_SEARCH` は macOS 13 からで、配る最低の版 11.0 では使えない。この方法なら、読み取り権限の無いフォルダ(0333)に入れる旧版の `cd` と、同じ権限の確かめになる。
- 探し方: 2つの関数は実行時に探す(`dlsym`)。無ければ、何も書かずに `ERROR [usage] <置き場の名> を固定できない。この macOS にフォルダを固定する関数が無い` を出し、終了値2で止まる。
  - `<置き場の名>` は旧版の `PIN_LABEL`(「既定のログ置き場 …」か「--log-file の置き場 …」)である。
- 移す範囲: 固定の間と、読めないフォルダを使う1つの操作の間(次の節)だけ移し、抜けるときに必ず外す。移している間は、子を起動せず、ほかの相対のパスの処理もしない。
  - 固定したまま終わるときの保護領域の削除は、固定したフォルダの中の操作に数える。移したまま Rust の中で消し、その後に外す。
- 外せないとき: `ERROR [internal] 起動時のフォルダへ戻せない(スレッドの cwd を外せない)` を出し、終了値20で止まる。その後は子を起動せず、相対のパスに触れない。相対の保護領域は残す。
- 照合: 入った後の実体の確かめは、Linux と同じ強さで行う。
- 未確認: この2つは、Apple の非公開のヘッダ(`private.h`)で宣言された関数である。macOS 11・12 の実機では確かめていない。段階4の配布の前に確かめる。

#### Mac で読めないフォルダの持ち方(2026-12-26 の決定)

この決定は、R4X-2 #565 の Mac の経路だけに当てる。

- 対象: 固定の外で持つフォルダである。`cd "$ORIG_PWD"` で起動時と別の物へ戻った後と、`mkdir -p`・サブシェルの `cd` で下る先がある。
- 持ち方: 読み取りで開けるフォルダは fd だけで持つ。途中で差し替えられても、旧版と同じく元のフォルダを使う。
- 開けないフォルダだけ、パスの字と、入ったときのデバイス番号と inode 番号を一緒に持つ。番号は、入った先の `.` から取る。
- 使うとき: スレッドの cwd でその字へ入り、`.` の番号を照らし、相対の名前で1つの操作をして、必ず外す。
  - 子は、自分で入って番号を照らしてから exec する。違えば何も起動せず、親に知らせる。
  - 保護領域の削除は、照らした後、消し終わるまでそのフォルダに居る。照らせなければ、相対の保護領域を残す。
  - すでに固定している間は、固定を壊さないように断る。
- 1階層ずつ入り、確かめのための字(`/.`・`/..`)を足さない。だから、パスの字の長さの上限(1024バイト)の直前でも、旧版と同じに動く。
- 旧版と違う条件: 開けないフォルダを、途中で差し替えられたとき。旧版は元のフォルダを使い続ける。Rust は、番号が違うか確かめられないと分かった所で、外へ書かずに止まる。
  - `--log-file` の置き場を扱っている間: `ERROR [usage] <置き場の名> を固定できない。置き場の経路が symlink か差し替えられた: <パス>(検査の後に差し替えられたか、同じフォルダと確かめられない)` を出し、終了値2。旧版の `pin_dir` の照合の文と終了値に合わせた。
  - ほかの所: `ERROR [internal] フォルダを固定できない。経路が symlink か差し替えられた: <パス>(検査の後に差し替えられたか、同じフォルダと確かめられない)` を出し、終了値20。862行の照合の失敗と、保護領域を置けない失敗が20だからである。呼び出し側は「ログの置き場」の語で置き場の理由と判定するので、この語は使わない。
  - 気付いたことは覚えて残し、命令の区切りごとに見る。「無い」「失敗した」のまま先へ進まない。
- macOS 11・12 の実機では未確認である。段階4の配布の前に確かめる。

#### Mac の `getcwd`(2026-12-26)

固定の外で持つフォルダ(上の節と同じ)の `getcwd` は、`fork` した子の中で呼ぶ。固定の間の `pwd -P` の照合には使わない。

- 子がすること: フォルダへ移る(fd があれば `fchdir`、無ければ字を1階層ずつ `chdir`)→ 字で移ったら `.` の番号を照らす → `getcwd` を呼ぶ → 値か失敗の番号をパイプに書き、必ず `_exit` で終わる。
- 渡すバッファー: 親が `fork` の前に用意する。始めは64 KiBで、足りないとき(`ERANGE`)だけ、倍にして `fork` からやり直す。上限は1 MiBである。
  - bash は `getcwd(0, 0)` を呼ぶ。大きさが足りていれば、値も失敗の番号も同じになる(Apple の公開ソース `Libc-1752.120.2`・`Libc-1507.100.9` の `getcwd.c`)。
- スレッドの数: Mac の `getcwd` は、親をたどる続きの中で、確保とロックを使う。だから、`fork` の直前に、プロセスのスレッドが1つだけなことを `proc_pidinfo` で確かめる。
- 信号: `fork` の間だけ、全部の信号を止める。親は `fork` の直後に元へ戻すので、届いた信号は失われない。子は止めたまま終わるので、親の信号の処理も後片付けも動かさない。
- 後始末: 親は、答えを最後まで読んでから子を回収する。割り込まれても続ける。パイプは、ほかの子へ漏れない。
- 固定している間は、子を作らずに断る。

認めた差(2026-12-26 の決定。R4X-2 #565 の Mac だけ。実機では未確認。段階4の配布の前に確かめる):

| 条件 | 旧版 | Rust |
|---|---|---|
| a. `getcwd` の子を作れない(パイプか `fork` の失敗)。値を得られないとき(子が途中で死んだ・スレッドが1つと確かめられない・1 MiBでも足りない)も同じ扱い | `fork` の失敗は bash の文を出して止まる | 外へ書かずに止まる |
| b. fd で持つフォルダの検索の権限を、移った後に外された | すでに居るので続く | 子が入れないので、外へ書かずに止まる。道具の子も同じ |

- 止まるときの文と終了値は、上の節の2つと同じである。`--log-file` の置き場を扱っている間は2、ほかは20。
- b では、文字コードが UTF-8 でも ASCII でもないと、後片付けの `rm` を子で起動する。その子がフォルダへ入れなければ、絶対パスの保護領域も残る。
- 信号で終わる途中に差し替えに気付いたときは、終了値(143・129・130)も文も替えない。差し替え先の、相対の保護領域を消さないことだけを守る。上の節の持ち方でも同じである。

#### パスが長いときの `getcwd`(Linux)

実体のパスが4096バイト以上でも、旧版と同じ値か、同じ失敗になる。

- 旧版(bash)は、glibc の `getcwd` を使う。kernel が `ENAMETOOLONG` で答えないときは、glibc が親をたどって値を組み立てる。
- musl の `getcwd` と `/proc/self/fd` の `readlink` には、この続きが無い。だから、Rust が glibc 2.39 の `generic_getcwd`(`sysdeps/posix/getcwd.c`)と同じ手順で組み立てる(platform の `walk_up`)。
  - 持っている fd(起動時の cwd なら、プロセスの cwd)から `..` を順に開き、親の一覧から、デバイス番号と inode 番号が同じフォルダの名前を探す。
  - 始めは一覧の番号が同じ物だけを調べる。マウント点では全部を調べる。見つからなければ、初めから全部を調べ直す。
  - 親を読めないときは `EACCES`、親を検索できないときや名前が見つからないときは、glibc と同じ番号になる。
- 使うのは、`ENAMETOOLONG` のときだけである。ほかの失敗(消したフォルダの `ENOENT` など)と、Mac の経路は変えていない。
- 続きの段も旧版と同じになる(比較器の群「長いパス」)。例:
  - 相対の `--cwd` の先が長い: 値を得て、`--dry-run` は終了値0。
  - 相対の `--prompt-file` の置き場が長い: 899行で長いパスを開けず、終了値20。根の直下に同じ名前のファイルがあっても、それは読まない。
  - 起動時の cwd が長い: 既定のログ置き場は「基点へ入れない」で終了値2。`PWD` が短いリンクで、ログが起動時の cwd の外なら、最後まで進む。

#### 時刻帯の決定(2026-12-25)

879行の `date` に、glibc が決まっていない場所を読む時刻帯を渡す入力は、比較の前提の外に置く。この決定は R4X-2 #565 だけに当てる。前提の外は、次の3種類だけである。

| 入力 | Rust の動き |
|---|---|
| 型が0個の時刻帯のファイル | 日時の値だけを空にして続ける。後の行・終了値・ほかのファイルは、`date` が失敗したときの旧版と同じ。標準エラーには何も出さない |
| 月の番号が表を越える POSIX の規則(`M14.5.6` など) | R4H-1 の部品の値(表の外は0)を使う |
| 略称の並びの外を読むファイル | R4H-1 の部品の値を使う(日時の欄に略称は出ない) |

- 理由: 879行の値は「実行日時」の表示だけで、判定・終了値・ファイルの作成に効かない。本物の `date` を起動しても値が定まらず、一致を確かめられない。
- 実測: 型が0個のファイルを渡すと、本物の `date` は標準エラーに何も出さず、終了値0で `2052-08-21 19:40:23` のような無関係の値を出した。
- R4H-1 の扱い(型が0個なら失敗で止まる)と違う理由: R4H-1 の旧版は、型が0個だと必ず失敗する。ここの旧版は終了値0で続く。止めると、旧版に無い失敗を足すことになる。
- 確かめ方: 3種類とも、止まらない・異常終了しない・範囲の外を読まないことを、単体テストの固定の期待で確かめる。ほかの入力(壊れたファイル・無いファイル・`right/`・月0と13・範囲の外の週と曜日など)は、旧版と比べる。
- 日時の計算は、R4H-1 の `host_check/localtime.rs` をそのまま使う。この単位で足したのは、型が0個だったかを返す関数 `has_no_types` だけである。

#### 文字コードの扱い(#583)

[Issue #583](https://github.com/Yuki-Maeda-valour/workflow/issues/583)で、地域設定の文字コードの扱いを、旧版と `review-agent` の部品(#567 の `bash_text.rs`)にそろえた。
この節の決定は、断りが無ければ全体の管理担当の 2026-12-26 と 2026-12-27 の決定である。

動かす文字コードと、止める所:

- 動かすのは、UTF-8・ASCII・EUC-JP(Linux だけ)・ISO-8859 系の15種(1〜11・13〜16)である。#567 と同じ範囲である。
- ほかの文字コードは、448行(最初の `read`)の所で、理由と直し方の1行を出して終了値20で止める。
  - 外のランナーの起動・ログ・保護領域の作成より前で、信号の罠を置く前である。
  - 448行より前の使い方の誤りは、旧版と同じに出す。版の合わないデータを `LC_ALL` で渡したときだけは、文が違う(旧版だけが `setlocale` の警告を出すなど。終了値と残る物は同じ。件数は [testing.md](testing.md#文字コードの比較583))。`--log-file` があれば、390・391行の `dirname`・`basename` の起動も、旧版と同じに1回ずつ行う。
- 地域設定のデータが壊れているか、機械の glibc に合わないときも、同じ所で同じ終了値で止める。
  - 合うかを確かめられないとき(glibc の版を読めないとき)は止めない。`implement-agent` は、読み違えると危ない値を持たないためである。部品へ渡す「照らす値の一覧」を空にして表す。
- 文字コードの決め方は、部品の `BashText::from_env` を使う。前の `locale::bash_codeset` は消した。
  - `LC_CTYPE` が入っていない名前なら、旧版と同じく `LANG` の文字コードを使う。前の Rust は ASCII と読み、`cd` の失敗の文だけが違った。

```mermaid
flowchart TD
  A["起動・引数の検査(448 行より前)"] -->|使い方の誤り| B["旧版と同じ文・終了値 2"]
  A --> C{"448 行: 文字コードとデータ"}
  C -->|"動かさない文字コード"| D["理由を出して終了値 20<br/>ログ・保護領域は作らない"]
  C -->|"データが壊れているか合わない"| D
  C -->|"UTF-8・ASCII・EUC-JP(Linux だけ)・ISO-8859 系"| E["ログ・保護領域・記録"]
  E -->|"訳に確かめていない字がある"| F["本物の道具を起動して文を任せる"]
  E --> G["dry-run の終わりか境界の印"]
```

旧版との差(件数は、比較器が名前か組ごとに固定する。[件数](testing.md#文字コードの比較583)):

| 差 | 旧版 | Rust | 扱い |
|---|---|---|---|
| 1. 動かさない21種の文字コード | GB18030・BIG5・BIG5-HKSCS・JOHAB・SHIFT_JIS は構文の誤りで終了値2。TCVN5712-1 は glibc の異常終了の後に終了値1。ほかの15種は進む | 448行の所で終了値20 | 止める |
| 2. ISO-8859 系(3を除く14種)の290・792行 | 変数の直後の `・`・`。` の1バイト目を名前の続きと読み、`unbound variable` で終了値1 | ふつうの文と終了値(20・2) | 認める。どちらも止まる。残る物は旧版より多くない |
| 3. `DEV_WORKFLOW_HOST_CLI` の、途中で切れた字の直後の改行 | 改行を区切りと読まず、`codex` を見落として進む | 改行で分けて、終了値4で止まる | 認める。自分自身を起動しないための判定なので、厳しい側を残す |
| 4. `LC_CTYPE` が入っていない名前のとき | `LANG` を使う | 同じ | 旧版に合わせた |
| 5. 切れた字と `\` の並びを含むログの場所 | 別の長い場所や、メモリの中身と見られる名前のフォルダに書く。終わらない形もある | 渡したとおりの1つの場所に書く | 認める。CI では旧版を流さない |
| 6. 標準の地域設定の置き場が空で、`LOCPATH` のデータの版が合わない | 進む | 448行の所で終了値20 | 止める。`implement-agent` だけが進むと、実装が終わった後の `review-agent` で初めて止まるため |
| 7. 標準の置き場に基準があり、`LOCPATH` のデータが壊れているか合わない(205件)。地域設定の名前が入っているかを決められず、データが GBK(22件) | ASCII か EUC-JP で進む | 448行の所で終了値20 | 止める |
| 8. TCVN5712-1 の使い方の誤り(53件) | 標準エラーの文に `0x01` が混ざる | 混ざらない | 認める。終了値・標準出力・起動・残る物は同じ |
| 9. 訳の言語と ASCII の地域設定の組 | 一部の字を近い ASCII の字にする(`»` は `>>`) | 本物の道具を起動して任せる | 旧版に合わせた |

- 差 2 では、`cd` に失敗した後(868行)も、899行の想定外の失敗から290行へ進み、旧版は終了値1で終わる。`cd` の文の1行は、件の地域設定のままの旧版と同じである。
- 差 3 では、値の最後が切れた字のとき(`codex` + 切れた字)は、どちらも終了値0で、ログの候補の欄だけが違う。
  - 旧版が終了値4で止まるのに Rust が進む入力は、認める一覧に関わらず、比較器が不合格にする。
- 差 8 の53件のうち `引数/値なし--runner` の1件は、使い方の文の長さも違う。
  - 旧版の `sed` が終わりの印の行を見つけられず、`ERROR` の1行の後に、スクリプトの2行目から最後の行の手前までを出す。
  - 比較器は、この1件だけを名前で固定し、旧版の全バイトを照らす(2026-12-27 の決定)。終了値・標準出力・起動・残る物が同じことも照らす。

差 3 の、bash の版ごとの結果(2026-12-26・`--dry-run`・30通りを3回ずつ):

| 動かしたもの | 終了値 |
|---|---|
| 旧版 bash 4.4.20 | 30通りとも4 |
| 旧版 bash 5.0.17・5.1.16・5.2.21 | 30通りとも0 |
| 旧版 bash 4.4.23・5.3.20(Alpine。UTF-8 の10通りだけ) | 10通りとも4 |
| 旧版 bash 5.2.37(Alpine。UTF-8 の10通りだけ) | 10通りとも0 |
| 旧版 Mac の `/bin/bash` 3.2.57(実機2機種。UTF-8 の `E3` + 改行 + `codex` の1通りを、地域設定3通りで) | 3回とも4 |
| 旧版 Mac の Homebrew の bash 5.3.20(UTF-8 の15件) | 15件とも4 |
| Rust | すべて4 |

道具の訳を ASCII に変える決まり(差 9):

- Rust の中で `?` にするのは、U+3001〜U+303F・U+3041〜U+309F・U+30A1〜U+30FF・U+4E00〜U+9FFF・U+AC00〜U+D7A3 の5つの範囲だけである。
  - 本物の `iconv -f UTF-8 -t ASCII//TRANSLIT` に1,111,936字を流し、この範囲の字が全部 `?` になることを確かめた(2026-12-27・glibc 2.39)。
- ほかの字を含む訳は、旧版と同じ引数で、本物の道具を起動して任せる。日本語の訳では、起動は増えない。
- `mktemp` と `rm` は、失敗の番号が決まる前に任せるかを決める。そのため、errno 1〜133 の文が全部 Rust の中で作れるかを見る。Rust の中で失敗した後に起動すると、2回目が成功して、旧版と違う結果になりうるためである。
- `wc` は、読み取りに失敗した後で任せる。開いたファイルの読み位置を先頭へ戻してから起動し、道具の終了値と数を使う。
  - 先頭へ戻せなければ(FIFO など)、起動しない。`wc` の失敗の文を英語の原文で標準エラーに出し、読み取りの失敗として止まる(終了値は、起動せずに文を作れたときと同じ)。

- `review-agent` と共用する部品なので、`review-agent` の `cat`・`dirname` の文も同じ決まりになる。
- 917行の判定で止まるとき(終了値4)に起動する `rm` の標準入力は、旧版と同じくパイプにした。旧版は `while … done <<EOF` の中で終わるためである。起動するのは、EUC-JP と ISO-8859 系のときと、訳を任せるときだけである。

旧版では動いていたが、Rust では止まるもの(段階4の配布の前に確かめる):

- 動かす範囲の外の文字コード: GBK・GB2312・EUC-KR・EUC-TW・CP949・KOI8-R・KOI8-U・KOI8-T・CP1251・CP1255・TIS-620・ARMSCII-8・GEORGIAN-PS・PT154・RK1048。
- 差 6 の場面: 標準の地域設定の置き場が空で、版の合わないデータを `LOCPATH` で渡した機械。
- 差 7 の場面: `LOCPATH` を自分で指定し、その中のデータが壊れているか、機械の glibc に合わないとき。本体と別の glibc のデータを使う道具(Nix や Guix など)の環境が当てはまりうると推測する(未確認)。
- 差 7 の22件の場面: データが GBK などで、地域設定の名前が一般の別名の表に無いとき(例: `LC_ALL=zh_CN.foo`)と、選ばれない変数がその名前のとき(例: `LC_CTYPE=ja_JP LANG=zh_CN.CP936`)。
- 差 3 の場面: `DEV_WORKFLOW_HOST_CLI` に、切れた字 + 改行 + ランナーの名前があるとき。
- Mac で、`LC_CTYPE` が入っていない名前、`LANG` が `ja_JP.eucJP` のとき(例: `LC_CTYPE=xx_YY LANG=ja_JP.eucJP`)。旧版は EUC-JP で進む。Rust は、Mac では EUC-JP を動かさないので、448行の所で終了値20で止まる。

Mac:

- 測定: 2026-12-27・Mac の実機2機種(macOS 15・arm64 と x86_64)。旧版は bash 5.2.21(gettext つき)で動かし、Rust は直した版を使った。
  - 件数は、`LC_ALL=C` の919件と、ほかの地域設定13通りの3,185件である。結果は [testing.md](testing.md#mac-の実機で旧版と比べる583) に書く。
- 差 2 と同じ形は、Mac では UTF-8 でも起きる。792行と290行の `unbound variable` で、旧版の終了値は1、Rust は2か20である。792行は、地域設定1通りにつき14件だった。
- 差 3 と同じ形は、UTF-8 の1通りにつき15件だった。旧版は0、Rust は4である。逆向きは0件だった。
- 差 5 と同じ形では、Mac のファイルの仕組みが、その名前のフォルダを作れない。Rust は終了値2で止まり、旧版は別の場所に書いて0になる。
- `ja_JP.eucJP` は動かさない。Mac の旧版は、使い方の誤りの文でも `sed` が失敗し、終了値20になる件がある。
- `LC_ALL=C/C` のように値を `/` でつないだとき、Rust だけが `setlocale` の警告を出す。終了値は同じである。#567 の決定で、組み合わせを調べるのは終えた。
- 起動するコマンドの表示(標準出力)の差は、本物の `cut` を使っても0件だった。長い値・空白・不正なバイトを含む `--model` と `--cwd` で見た。
- 出力先が閉じたパイプ(読み手のいないパイプ)のとき、次の13件で、旧版だけが自分の一時フォルダ(空・mode 0700)を残す。Rust は消す。差として認める(2026-12-27 の決定)。
  - `中止の信号/`: `mktemp[TERM]`・`mktemp[HUP]`・`mktemp[INT]`・`pin-mkdir[TERM]`・`pin-mkdir[HUP]`・`pin-mkdir[INT]` の6件(名前の終わりはどれも `-stderrclosed`)。
  - `書き込みの故障/`: `境界-stderrclosed`・`868のcdの失敗-stderrclosed`・`通常ファイルでない-stderrclosed`・`固定できない-stderrclosed`・`dry-run-stdoutclosed`・`dry-run-stderrclosed`・`dry-run-両方closed` の7件。
  - どちらも同じ信号(`SIGPIPE`)で終わる。違うのは、このフォルダだけである。
  - 測定: 2026-12-27・Mac の実機2機種(macOS 15・arm64 と x86_64)・bash 5.2.21。出力先を閉じる54件を、リポジトリに入れない台本 `closed583.py` で旧版と比べた。`rm` を GNU に替えても、同じ13件だった。
  - 原因は、Mac の bash がこの信号で終わるときに後始末をしないためと推測する(未確認)。
  - この差は CI では見えない。CI の Mac は旧版を動かさず、`--mac-old-bash` の比較も、出力先がファイルでない件を流さないためである。
  - Linux では、同じ54件とも差が0件である。この54件は、CI の Linux の比較に入っている。
  - Rust が消すのは、その回に自分が作ったフォルダだけである。先に在った同じ形の名前のフォルダが残ることは、単体テスト `signal_death_removes_only_the_state_folder_made_by_this_run` で確かめる。
  - 認めるのは、`SIGPIPE` で終わるこの13件だけである。ほかの信号や、終わり方が違う件には広げない。
- Homebrew の bash 5.3.20 では、`LC_ALL=C` の919件で違うのは16件だった。下の `rm` の12件と、`SHLVL` の値の末尾に改行(LF か CR)がある4件である。
  - `SHLVL` の4件は、bash 5.3 だけが末尾の改行を許して数と読む。安全のための判定ではないので、bash 5.2.21 の動きに合わせたままにする。
  - 閉じたパイプで `SIGPIPE` を無視する3件も、bash 5.3.20 だけで旧版の終了値が1になる(Rust は2)。同じ理由で、bash 5.2.21 の動きのままにする。

Mac の標準の `rm` では失敗していた形が進むもの(段階4の配布の前に確かめる):

- 場面: umask が自分の読み取りを禁じるとき(測ったのは777・700・444)。Mac の標準の `rm` は、旧版が作った空の一時フォルダを消せずに失敗する。Linux の GNU の `rm` は消せる。
- 扱い: 差として認める(2026-12-27 の決定)。Rust は、GNU の `rm` と同じ動きのままにする。
- 認めるのは、次の12件だけである。umask の値では決めない。`LC_ALL=C` の919件で違ったのは、この12件だけだった。

| 件(比較の名前) | 旧版(`LC_ALL=C`) | Rust |
|---|---|---|
| `保護領域/umask[777]`・`保護領域/umask[777]-XDG` | 1 | 2 |
| `保護領域/umask[700]`・`保護領域/umask[700]-XDG` | 1 | 2 |
| `既定名のログ/umask[777]-置き場なし` | 1 | 2 |
| `--log-file の置き場/umask[777]`・`--log-file の置き場/umask[777]-外` | 1 | 2 |
| `保護領域/umask[777]-置き場あり`・`保護領域/umask[700]-置き場あり` | 20 | 0 |
| `既定名のログ/umask[777]-両方ある` | 20 | 0 |
| `既定名のログ/umask[444]-置き場なし`・`既定名のログ/umask[444]-両方ある` | 20 | 0 |

- 比較器は、名前・両方の終了値・旧版だけの標準エラー・旧版だけのログの行・旧版だけに残るフォルダを、一覧 `mac_rm_cases.json` に固定する。1つでも違えば不合格にする。
  - 旧版が20で終わる回は、旧版のログの最後にだけ `**結果**: ERROR [internal] …` の行が在る。旧版が1で終わる回は、ログの差が無い。
  - Rust が消すのは、自分が作った一時フォルダだけである。流す前に在った物が、流した後も全部同じことを確かめる。
- 同じ12件は、Linux では旧版と Rust が完全に一致する(基準の容器の範囲 `full`)。Linux では、この差を認めない。
- ほかの地域設定でも、同じ12件の名前に限って認める。旧版の終了値は、地域設定ごとに1つに固定する。
  - 上の表で20の5件は、`LC_ALL=C/C`・`LANG=xx_YY`・`LC_ALL=xx_YY` では20である。
  - 同じ5件は、UTF-8 の5通り(変数なし・`LANG=en_US.UTF-8`・`LANG=ja_JP.UTF-8`・`LC_ALL=en_US.UTF-8`・`LC_CTYPE=UTF-8`)では1である。`rm` の失敗を知らせる290行で、旧版が `unbound variable` になるためである。この文が標準エラーに在ることも必須にする。
  - ISO-8859-1(`LC_ALL=en_US.ISO8859-1`)でも12件を流した。旧版は全部1である。Rust は2(6件)・20(5件)・1(1件。`--log-file の置き場/umask[777]-外` で、旧版と同じ)である。Rust が0で進む件は無い。
- Mac で `rm` だけを GNU の `rm` に替えると、`LC_ALL=C` の919件は旧版と全部同じだった。
- この決定は、ヘルプ照合から後(R4X-3 以降)には広げない。

未確認: 上の表に無い版の bash と、ほかの版の glibc・ヘルプ照合から後(R4X-3 #566 の範囲)。

#### 止め所(R4X-2)

- 入口は R4X-1 と同じ `--r4x1-stop <フォルダ>` である。`point` のファイルには `<地点>` か `<地点>:<何回目>` を書く。省けば1回目である。行を分けて2つ以上書ける。
  - 「何回目」は、その地点に来た回数である。旧版と Rust で同じ数え方をする。
- 名前に `-before` の付く地点は、差し替えと権限の変更に使う。Rust は、その操作の前に止まる。
  - 例外は `open-before` で、読み手のいない FIFO を置いて `open` で待たせ、信号を送るケースにも使う。
- 付かない地点は、信号に使う。Rust は、その操作の後の命令の区切りに止まる(旧版の罠は、動いている道具が終わってから走るため)。
  - 例外は `date` で、信号と、ログ・プロンプト・保護領域の差し替えの両方に使う。
- 旧版は、PATH の観測用の包み(`observer.c`)か、`BASH_ENV` で読み込む関数で止める。どちらも、本物の操作の前に止まる。

| 地点 | 旧版の行 | 旧版の止め方 | 使い方 |
|---|---|---|---|
| `grep`・`dirname`・`basename` | 352・390・391 | 包み | 信号(R4X-1) |
| `mkdir`・`mkdir-before` | 715 | 包み | 信号・候補の差し替え |
| `chmod` | 716 | 包み | 信号 |
| `mktemp`・`mktemp-before` | 726 | 包み | 信号・権限の変更 |
| `pin-cd-before` | 767・789 | `cd` の関数 | 検査の後の差し替え |
| `pin-pwd-before` | 768・791 | `pwd` の関数 | 入った後の差し替え |
| `pin-mkdir`・`pin-mkdir-before` | 779 | 包み(引数の形で見分ける) | 信号・先に物を置く |
| `outside-mkdir`・`outside-mkdir-before` | 846 | 包み(引数の形で見分ける) | 信号・置き場の差し替え |
| `open-before` | 737 | `set` の関数 | ログの場所に物を置く・起動時の cwd の改名・FIFO で待つ間の信号 |
| `prompt-dirname`・`prompt-basename` | 868 | 包み | 信号・プロンプトのフォルダの変更 |
| `date` | 879 | 包み | 信号・ログとプロンプトと保護領域の差し替え |
| `wc` | 899 | 包み | 信号 |
| `bin-basename` | 678・915 | 包み | 信号 |
| `rm`・`rm-before` | 150 | 包み | 信号・保護領域の中へ物を置く |
| `boundary` | 937 の手前 | 観測用の `codex` | 木の比較だけ |

- `boundary` では、旧版が `codex --help` を起動した時点の木と、Rust が境界で止まった時点の木を比べる。旧版の側にだけある空の `help.txt`(939行)は、保護領域の中にちょうど1つあることを確かめてから外す。

#### 旧版との比較では見えない部分の扱い

R4X-1 で単体テストだけだった5つのうち、4つを旧版との比較と変異に入れた。

- 入れた4つ: 論理の `cd` の値(変異 `s1`)・EXIT の罠の中身(`s2`)・組み込みの書き込みの誤りの文(`s3`)・訳した errno の文(`s4`)。
- 単体テストのまま残した1つ: 翻訳ファイルを探す順。
  - 2つの置き場に違う訳を置くには root が要る。比較器と変異の一覧は root 以外で流すので、入れられない。
  - 代わりに、使い捨ての容器で手で確かめた(手順と結果は [testing.md](testing.md#r4x-2の比較))。
- ほかに単体テストだけで確かめるもの: `tokens_in_argv` が偽のときの終了値11(入力からは届かない)・`open` の中の stat と open の間の差し替え(旧版をこの隙間で止める手段が無い)・境界で受けた信号・Mac の関数が無いときと外せないとき。

部品と入口は [native/README.md](../native/README.md#implement-agentの保護領域の作成からdry-runまでr4x-2)、比較の手順・件数・Mac の未実施は [testing.md](testing.md#r4x-2の比較) に記す。

### implement-agentのヘルプ照合から後(R4X-3)

[Issue #566](https://github.com/Yuki-Maeda-valour/workflow/issues/566)で、R4X-1・R4X-2 と同じ旧版(`implement-agent.sh`。sha256 `9486ca07…`)の937〜964行と975〜1054行を、開発用Rustソースへ移した。
中身は、ヘルプ照合(ランナーの `--help` に書き込みのフラグがあるかの確かめ)・プローブ(本実行の前の疎通の確かめ)・本実行・時間切れ・走行中のランナーの止め方・生出力である。
これで `implement-agent.sh` の全部の行が、検査専用の入口で最後まで動く。R4X-2 の境界の印(終了値99)は無くなった。
開発中で未配布である。製品CLIの登録表・help・既存の呼出元・`plugins/` の下・版・`CHANGELOG.md` は変えていない。`review-agent.sh` の起動から後は [R4X-5 の節](#review-agentの起動から後と出力の正規化r4x-5)にある。

- 入口は R4X-1 と同じ検査専用の `implement_agent_contract` である。実際のホストの CLI は呼ばず、偽のランナーで比べる。
- 部品は `runner.rs`(起動と見張り)・`execute.rs`(ヘルプ照合・プローブ・本実行)・`output.rs`(生出力とログの節)と、platform の `runner_process.rs` である。この単位で足した `unsafe` は `runner_process.rs` の中だけにある。新しい外部の crate は足していない。
- `runner.rs` は `implement-agent.sh` に固有の文と行番号を持たない。`review-agent.sh` の移植でも使えるようにするためである。

```text
ヘルプ照合(937〜964行)→ プローブ(975〜1019行)→ 本実行(1021〜1054行)
  どの段も run_timeout(522〜567行)でランナーを起動する
    道 1(timeout か gtimeout が使える): 本体 ── timeout -k 5 <秒> ── codex …   期限は timeout が持つ
    道 2(どちらも使えない。ふつうの Mac): 本体 ── codex …(新しいプロセスグループ)  期限は本体が持つ
  走行中の TERM・HUP・INT → 3 方向へ TERM → 5 秒 → 3 方向へ KILL → ログと生出力 → 終了値 143・129・130
```

#### 維持する契約(R4X-3)

- 終了値: 0・6(probe-failed)・7(probe-timeout)・8(run-failed)・9(run-timeout)・11(no-writemode)・20(internal)・143・129・130(中止)・1(中止の処理の中の失敗)と、信号での終わり。R4X-1・R4X-2 の終了値は変えていない。
- stdout: ランナーの生出力を1バイトも変えずに出す。失敗のときは、得られた分を出す。
- stderr・ログ・ファイル: R4X-2 の契約と同じ。保護領域は、終わるときに消す。
- 期限: ヘルプ照合は20秒、プローブと本実行は引数の秒数である。期限の後は TERM、5秒後に KILL を送る。
- 止める相手: プロセスグループ・直接の子・本体の子の3つ。`setsid` などでグループを抜けた孫には届かない(旧版と同じ)。
- 出力の置き場: 生出力は保護領域に置く。ランナーが書き換えられる `/tmp` には置かない。
- 同じファイルの確かめ: 生出力のコピーは、読むファイルと書き先が同じで、読む位置がファイルの大きさより前なら、1バイトも書かずに終了値1で止まる(基準の `cat`〈coreutils 9.4〉と同じ)。
  - 起きるのは、走行中のランナーが、保護領域の `raw.txt`・`raw.err`・`probe.txt`・`probe.err` を、ログか標準出力のファイルへの symlink・ハードリンクに替えたときである。確かめが無いと、書いた分をまた読むので、書き先が増え続けて終わらない。
  - 書き先の位置は見ない。空のファイルなら、止まらずに終了値0になる。
  - `cat "$RAW_OUT"`(1041・1046・1054行)は、`cat: <パス>: input file is output file` を stderr に出す。ログの節と、プローブの失敗(1006行)の `cat` は、文を捨てて続ける。
- 大きい入力: ヘルプの照合と、プロンプトの長さ・NUL の数え方は、ためずに読みながら行う。この2つで本体が使うメモリは、入力の大きさに比例しない。
  - ランナーの引数にする本文(NUL を除いた分)は、旧版の `$(cat …)` と同じく、全部をメモリに置く。
- ランナーの子へ渡さない物: ログの fd と、元の stdout・stderr を保存した fd(旧版の7・8・9)。呼び出し元が7・8・9を開いていても渡らない。10以上は旧版と同じく渡る。

#### `timeout` を起動する決定(2026-12-26)

全体の管理担当の決定である。R4X-3 #566 に当てる。`timeout`(無ければ `gtimeout`)は、旧版と同じ引数・環境・入出力で起動する。

- 理由: 本体が SIGKILL で消えても期限が守られる性質は、Rust の1つのプロセスでは作れない。
- 条件は次の7つである。
  1. `timeout` が使えないときの道 2 は、Rust の中で作ってよい。旧版より弱くなる所が見つかったら質問する。
  2. ランナーの子へ、旧版の fd 7・8・9 を渡さない。
  3. 中止の信号では、旧版と同じ3方向へ TERM → 5秒 → KILL を送る。2つの道の両方で比べる。
  4. `timeout` を起動した後に本体を SIGKILL で消し、期限でランナーが止まることを、旧版と Rust の両方で確かめる。
  5. 道具の探し方と、確かめに失敗したら道 2 へ進むことを、旧版と同じにする。確かめの `timeout -k 1 1 true` は、`--dry-run` では流さない。
  6. `pkill` を起動しないなら、`pkill -P` と同じ相手に信号が届くことを、Linux と Mac の両方で比べる。
  7. `grep -qw` は、当たりの隣が ASCII でない字のときなどだけ起動する(下の表)。
- 道 2 では、本体が SIGKILL で消えると期限が守られず、ランナーが走り続ける。旧版も同じである。

#### 当てた決定(R4X-3)

R4X-1・R4X-2 の「当てた決定」を引き継ぎ、次の行だけを足した。表に無い差は認めていない。

| 決定 | R4X-3 での当て方 |
|---|---|
| 外部の道具(2026-11-11 23:19) | `date`・`sleep`・`pkill`・`wc`・`tr`・`cat`・`cut` を起動しない。文は、旧版の言語の設定に合わせて Rust が作る。文字コードが UTF-8 でも ASCII でもない地域設定で文を出すときだけ、`cat`・`wc` を起動する(R4X-1 の (2) と同じ) |
| ↳ `sleep` | 本体を fork した代わりの子を、同じプロセスグループに置く。旧版の `sleep` と同じ秒数だけ待って終わる。本体は、旧版の bash が前面の子を待つのと同じ決まりで待つ。グループへの信号(端末の Ctrl-C と同じ届き方)で、旧版と同じ終わり方にするためである |
| ↳ `cat` | 生出力は、本体を fork した代わりの子がコピーする。グループへの信号・閉じたパイプ・大きさの上限での死に方が、旧版の `cat` と同じになる |
| ↳ `pkill -P` | 直接の子を、Linux は `/proc`、Mac は `proc_listpids` で探す。グループへ TERM を送ってから20ミリ秒(`PKILL_START`)待って、直接の子へ TERM を送る。旧版で `pkill` の起動にかかる時間に当たる。すぐに送ると、TERM の罠の中で後始末の子を動かしているランナーで、その子が旧版より早く止まることがある |
| ↳ `grep -qw` | 当たりの前後が ASCII の字か行の端だけなら、Rust が決める。隣が ASCII でないバイトなら、旧版と同じ引数・環境で `grep` を起動する。文字コードが UTF-8 でも ASCII でもなく、`help.txt` に ASCII でないバイトがあるときも起動する |
| ↳ `#!` の無い文字のファイル(道 2) | 旧版の bash は、自分でスクリプトとして動かす。Rust は、本体の起動時の `PATH` の絶対パスの要素から `bash` を探して渡す。相対の要素は使わない(`--cwd` に置かれた `bash` を拾わないため)。2進のファイルは、旧版と同じ決まりで見分け、`bash` を起動せずに同じ文と終了値126を出す |
| 実行ごとに変わる値(2026-11-12 06:58) | 子へ渡る `rt_start` は始めと終わりの時刻の間にあること、`rt_pid`・`CHILD_PID` と知らせの行の番号は記録した子の番号と等しいこと、`rt_waited` は経過の秒数の範囲にあることを確かめて伏せる |
| 競り合い(2026-11-12 06:58) | 「子を起動してから番号を控えるまで」に届いた信号と、KILL の相手の競り合いは、旧版の結果が決まらない。順を決められるケースだけを全部比べる |
| 中間の書き込み(2026-11-12 00:35) | ランナーの出力のファイルと `help.txt` は、Rust もファイルへ書くので、開く失敗と書き込みの失敗を旧版に合わせる。`$(cat …)` と `quote_cmd` の中の値の故障は再現しない |
| 知らせの行の字面(2026-12-26) | 下の「知らせの行」の節 |
| 途中で切れた字(2026-12-26) | 下の「値の中の途中で切れた字」の節 |
| 290行の差(2026-12-26。[#583](https://github.com/Yuki-Maeda-valour/workflow/issues/583)) | 下の「文字コードの範囲」の節 |
| Mac だけの差(2026-12-27) | 下の「Mac だけの差」の節 |

比較の前提の外(2026-11-11 23:19 の決定の「道具が `PATH` に無いときの差は認める」):

- 道 2 で、`codex` が `#!` の無い文字のファイルで、起動時の `PATH` の絶対パスの要素に `bash` が無いとき。旧版は動き、Rust は終了値127の失敗になる。

子を作れない失敗(`fork` の `EAGAIN`・`ENOMEM`)も、比較の前提の外である(2026-11-12 00:42 の決定。処理系の資源の上限)。

- 当たるのは、ランナーか、本体が道具の代わりに置く子(待ち・コピー・読み取り)を作れないときである。
- 旧版の bash は、間を空けて試し直す。途中で作れれば、本実行まで進む。それでも作れなければ、終了値254で終わる。作業機の bash 5.1.16 で測った。基準の 5.2.21 では未測定である。
- Rust は試し直さない。作れなかった子で、動きが分かれる。どれも、止まったままにならない。
  - ランナーか `timeout`: 終了値126で終わる。理由の文は、保護領域の出力のファイルに入り、後始末で消える。stderr に `ERROR` の行は出ない。
    - `timeout` が使えるかの確かめ(472〜477行)で作れないときも、終了値は126である。理由の文は、出力のファイルではなく stderr に出る。
  - 待ち(`sleep` の代わり): 本体が同じ秒数を待って、続ける。
  - 生出力のコピー(`cat` の代わり): 通常ファイルなら、本体がコピーして続ける。ほかは、`cat` の失敗として扱う。
  - FIFO などのプロンプトとヘルプの読み取り: 開けない失敗として扱う。
- この形は比べていない。

#### 強めた所

旧版の競り合いのうち、子が残る側と、違う相手へ送る側だけを、Rust で無くした。終了値と出力は変わらない。

- 本体が受けた信号を取りこぼさない。50ミリ秒ごとに、信号の印と子の終わりを見直す。見落としは、長くても区切り1つ分である。
- 子を起動してから番号を控えるまでの間に信号が届いても、子を止める。旧版は、この短い間だけ子を残しうる。
- KILL の相手の直接の子は、グループへ KILL を送る前にも調べておく。グループの後に、開始の時刻が変わっていない相手へ送る。
  - 先にグループを止めると、`timeout` が消えて子の親が替わり、旧版の `pkill -P` が見つけられないことがある。
  - 本体の子の番号は、KILL まで送り終えてから回収する。番号が別のプロセスに使い回された後には送らない。

道 1 では、ランナーが終わってから本体が気付くまで、最大50ミリ秒遅れる。期限は `timeout` が持つので、ランナーが走る時間は延びない。

#### 旧版と同じ弱い所

直さずに、旧版と同じ動きにした。

- 道 2 で本体が SIGKILL で消えると、期限が効かない。
- 中止の5秒の間に2回目の TERM・HUP を受けるか、グループへの INT・QUIT を受けると、KILL を送らずに終わる。道 1 では、`timeout` の `-k 5` が残りを止める。
- 罠の無い終わりの信号(PIPE・ALRM・USR1・XFSZ など)では、ランナーを止めずに終わる。
- `setsid` などでグループを抜けた孫は残る。

#### 測って分かった旧版の動き(R4X-3)

基準の容器(Ubuntu 24.04・bash 5.2.21・coreutils 9.4・glibc 2.39)で測った。Rust はどれも同じにした。

- 時間切れ: 道 1 は、TERM で終わればすぐ戻る。道 2 は、終わっても必ず5秒待つ。
- ランナーが終了値124で終わると、期限の前でも時間切れとして扱う。
- 137・143で終わると、道 1 だけは、起動から指定の秒数(整数の秒)が過ぎていれば時間切れとして扱う。道 2 は読み替えない。
- 道 2 の期限は、1秒の待ちの回数で数える。だから `9223372036854775807` 秒も通る。
- 走行中の信号: 道 1 はすぐ、道 2 は1秒の待ちが終わってから、中止の処理へ入る。
- 道 2 の期限の後の5秒の間に本体だけへ TERM・HUP・INT を送ると、5秒を待ち切ってから中止の処理へ入り、TERM → 5秒 → KILL をもう一度行う。終了値は143・129・130で、9・7にはならない。
- 本体だけへの2回目の INT は捨てられる。グループへの2回目の INT は、SIGINT で終わり、KILL を送らない。
- ランナーが信号で死ぬと、bash の知らせの行が出力のファイルに入り、ログの「標準エラー」の節に出る。SIGTERM・SIGINT・SIGPIPE では出ない。
  - 道 1 の行番号は534である。道 2 は、待ちに入ってから死ねば522、最初の生死の確かめで終わっていれば564、`kill_tree` の KILL で死ねば478である。
- 子へ渡る `LINENO`: 477行の確かめと、ヘルプ照合の `grep` では、bash が子へ渡す環境を最後に作り直した行の番号になる。起動した行の番号とは限らない。
- 相対の `XDG_STATE_HOME`: 出力のファイルを `--cwd` から相対で開くので失敗する。ランナーを起動せずに終了値6になる。
- プロンプトの NUL: NOTE の後に、bash の警告 `ignored null byte in input` を出して落とす。末尾の改行は全部落ちる。

#### 文字コードの範囲(2026-12-26 の決定)

全体の管理担当の決定である([#583](https://github.com/Yuki-Maeda-valour/workflow/issues/583))。

- 比べる文字コードは、UTF-8・ASCII(`C`・`POSIX`・未設定)・EUC-JP・ISO-8859 系だけである。
- ほかの文字コード(Shift_JIS・GBK・Big5 など)は、448行の所で終了値20で止める。止める処理は #583 で入れた([文字コードの扱い](#文字コードの扱い583))。
- 290行の差を認めた。条件は次のとおりである。

| 項目 | 内容 |
|---|---|
| 起きる条件 | ISO-8859 系(ISO-8859-3 を除く14種)の地域設定で、想定外の失敗の処理(`on_err`)に入ったとき |
| 旧版 | 290行の `$…` の直後の日本語の字の1バイト目を、変数の名前の続きと読む。`unbound variable` の文を出して終了値1で終わる。結果の行も生出力も出さない |
| Rust | `C` の地域設定の旧版と同じく、`ERROR [internal] …` を出して終了値20で終わる |
| 比べ方 | 旧版の終了値が1で、stderr の `unbound variable` の行が290行のときだけ、`C` で流した旧版と Rust を比べる。ほかの差は不合格にする |
| 残る物 | 止まった後の保護領域・ログの置き場・動いている子が、`C` の旧版と同じことも比べる |
| 件数 | 当てはまった件数を比較器が出し、固定した126件と違えば不合格にする |

#### 知らせの行(bash が、信号で死んだ子について出す行)

旧版の仕組み(2026-12-26・bash 5.2.21・小さな台本と旧版の実物で測った):

- 子が死んだ時点で決まる。
  - HUP: 罠を掛けていれば `Hangup` の1行。罠の前と、中止の処理が罠を外した後は、`line <行>: <番号> Hangup … <命令>` の行になる。
  - TERM: いつも `Terminated` の1行。INT・PIPE: 行は出ない。
  - KILL・XFSZ: いつも番号つきの行。core を残したときは `(core dumped)` が付く。
- 罠の中では、行の番号は罠の関数の行、命令の字面は罠に入る前に最後に動いた命令になる。字面は旧版の本文のままで、変数を展開した値は入らない。
- 中止の処理は `2>raw.err` が効いたまま走る。後始末の `rm` の知らせの行は、stderr でなく保護領域の `raw.err` に入る。
- 前面の道具を待つ間に罠のある INT が届くと、その道具と、その後に死んだ道具の行は出ない。前面の道具は、`cat`・道 2 の `sleep 1`・ヘルプ照合の `grep`・後始末の `rm` である。
  - 道 1 は `wait` で待つので、当たらない(INT で止まった後も行が出る)。
  - 中止の処理が罠を外した後の `rm` を待つ間の INT も、当たらない(行が出る)。道 2 で先に INT が届いていたときは出ない。
- TERM を無視したランナーを KILL で止めたときは、478行の知らせの行も `raw.err` に入る。Rust も同じ行を書く。
  - 中止の TERM を受けたランナーが、別の信号(KILL・ALRM)で死んだときも同じである。TERM で死ぬか、`exit 3` で終わるときは出ない。
- 罠を外した後の `rm` を待つ間に TERM・HUP が届くと、旧版はその信号ですぐに終わる。知らせの行は出ない。

比べ方: Rust が今も起動する道具(352行と、946行・957行の `grep`・`dirname`・`basename`・`mktemp`・`wc`・`cat`・`rm`)を、自分を信号で死なせる偽物に替える。HUP・TERM・INT・PIPE・KILL・XFSZ の6つを、罠の前・罠の後・後始末の中・中止の処理が罠を外した後で流す。偽物が死んだ回数も比べ、0回なら不合格にする。

全体の管理担当が認めた差(2026-12-26)は、後始末で動く `rm`・`cat` が信号で死んだときの、知らせの1行の「行の番号と命令の字面」だけである。終了値・道具の起動の回数・ほかの出力・残る物・子の止め方は同じである。

| 種類 | 出る先 | 旧版 | Rust | 固定した件数 |
|---|---|---|---|---|
| `rm`(何も消さずに死ぬ) | stderr | `line 149` と、`exit 0`(dry-run)・`cat "$RAW_OUT"`(成功)・`exit "$code"`(`die`)・`PROMPT_RAW_BYTES=…`(想定外の失敗) | `line 150` と `rm -rf "$STATE_DIR"` | 8 |
| `rm`(一部を消してから死ぬ) | stderr | 同じ | 同じ | 8 |
| `rm`(`raw.err` だけを残して死ぬ) | stderr | 同じ | 同じ | 8 |
| `rm`(`(core dumped)` の付く形) | stderr | 同じ | 同じ | 4 |
| `rm`(何も消さずに死ぬ) | `raw.err` | `line 149` と `wait "$CHILD_PID"` | `line 150` と `rm -rf "$STATE_DIR"` | 11 |
| `rm`(`raw.err` だけを残して死ぬ) | `raw.err` | 同じ | 同じ | 11 |
| `rm`(`(core dumped)` の付く形) | `raw.err` | 同じ | 同じ | 4 |
| 走行中の中止の後の `rm`(すぐ止まる・TERM を無視する) | `raw.err` | `line 149` と、`wait "$CHILD_PID"`(道 1)・`sleep 1`(道 2) | 同じ | 10 |
| `cat` の間の中止の後の `rm` | stderr | `line 149` と、`cat "$2" 2> /dev/null`・`cat "$RAW_OUT"` | 同じ | 4 |
| `rm` を待つ間に信号が届く | stderr | 1行目と同じ | 同じ | 16 |
| `rm` を待つ間に信号が届く | `raw.err` | 走行中の中止と同じ | 同じ | 9 |
| `rm` が、本体へ信号を送ってから死ぬ | stderr | `line 149` と `cat "$RAW_OUT"` | 同じ | 4 |

- 比較器は、旧版の行と Rust の行を、終わり方と信号ごとに固定する。行を取り除いて比べる形にはしない。`raw.err` は、その行を含む全文を固定する。伏せるのは番号だけである。件数が1件でも変われば不合格にする。
- 「一部を消してから死ぬ」形で `raw.err` の差が出ないのは、`raw.err` を先に消すためである。`raw.err` を残す形では11件の差が出る。
- 行の有無が違う形は、認めた差に入れていない。旧版が行を出さない所では、Rust も出さない。
- 中止の後に、Rust の中の `rm` が、消せない文を `raw.err` へ書く途中で大きさの上限に当たる形も、12件を比べる(残り0・3・60バイト × INT・TERM × 2つの道)。道 2 の INT だけは、旧版と同じく終了値153で終わる。ほかは SIGXFSZ で死ぬ。
- 残った `raw.err` を読んで判断する製品のコードは無い。読むのは、その回の `implement-agent.sh` の1040・1045行だけで、後始末より前である。置き場は毎回 `mktemp` で新しく作る。`pending-implementation.py` は `guard-` で始まる名前だけを見る。`loop.sh` は `dev-workflow/loop`、`tool-versions.sh` は `dev-workflow/tool-versions` だけを使う。
- `cat` の差は、「ファイルの大きさの上限」「一瞬の組み込みの命令の間に中止の信号か想定外の失敗」「後始末の `cat` が上限で死ぬ」の3つが重なったときの、1行の字面だけである。
  - 直前の命令が `cat` のときは、字面も含めて旧版と同じである(18件を実物で比べた)。
  - `printf`・`[` などの組み込みの命令の間に信号が届く場合は、止める所を作れないので、実物では比べていない。
- 後始末の `rm` の差は、文字コードが EUC-JP などで Rust が `rm` を起動するときに出る。UTF-8 と ASCII では、Rust の中で消す。
  - Rust の中の処理が、消せない文を書く途中で大きさの上限に当たる形は、実物どうしで比べて同じだった(6件)。同じ stderr が上限にあるので、知らせの行はどちらも書けない。行が書ける形は起こせず、実物では比べていない。
- Rust が出す命令の字面は、固定した一覧(どれも旧版の本文に在る字面)だけであることを、全部のケースで確かめる。
- Mac の信号の番号の読み替え(SIGUSR1 が30など)は、単体テストで確かめる。単体テストは、Mac の実機2機種で合格した(run 52147286834・52147313044。2026-12-28)。Linux と番号が違う信号で実際に死んだ道具の知らせの行は、Mac の実機では未確認である。

#### 道具を待つ間に届く、罠の無い信号(`launch::wait`)

`launch::wait` は、`waitpid` で眠って道具の終わりを待つ。待つ道具は次のとおり(2026-12-26 にコードを読んで確かめた)。

| 所 | 道具 | 起動する条件 |
|---|---|---|
| 352行(`args.rs`。知らせの行に出る番号は354) | `grep -q` | プロンプトのパスが `-` で始まる |
| ログの置き場・絶対パス・記録(`state.rs`・`record.rs`) | `dirname`・`basename` | 文字コードが UTF-8 でも ASCII でもない |
| 保護領域の作成(`state.rs`) | `mktemp -d` | 同じ |
| 946行(2回目のヘルプは957行。`common_run.rs`) | `grep -qw` | 当たりの隣が ASCII でない。または、文字コードが UTF-8 でも ASCII でもなく、ヘルプに ASCII でないバイトがある |
| 899行(`record.rs`) | `wc -c` | 文字コードが UTF-8 でも ASCII でもなく、Rust の読み取りが先に失敗した |
| 1022・1023・1029行(`execute.rs` の `finish`) | `wc -c`・`tr -d '\000'`・`cat <プロンプト>` | 同じ |
| 生出力の `cat`(`output.rs`) | `cat <出力のファイル>` | 文字コードが UTF-8 でも ASCII でもなく、旧版が文を捨てない所で、代わりの子の読み書きが先に失敗したか、入力と書き先が同じファイルだった(Linux だけ)。Mac では、文字コードと失敗の理由によらず起動しない。UTF-8 と ASCII のほかでは、英語の文 `cat: <パス>: <理由>`(書き込みの失敗では `cat: write error: <理由>`)を出し、終了値は1である |
| 後始末(`shell.rs`) | `rm -rf <保護領域>` | 文字コードが UTF-8 でも ASCII でもない |

- `cat` の文のパスは、coreutils 9.4 と同じ決まりで `'…'` で囲む。シェルの特別な字のほかに、`:` があるときも囲む。
  - #566・#567・#583 をまとめた後のレビューで、`:` を囲まない差が見つかり、直した(2026-12-28)。違っていたのは文の引用符だけで、終了値は同じだった(比較の5件で実測)。
- 長く待つ道具は無い。ランナー本体・`timeout`・`gtimeout`(確かめの起動も)・ヘルプの起動・`sleep`・生出力をコピーする代わりの子は、ここで待たない。`runner.rs` が短い間隔で確かめながら待つので、信号を取りこぼさない。
- 道具の終了値を受け取った直後に、罠の無い信号が届いていないかを確かめる。届いていれば、旧版と同じくその信号で終わる。
  - 確かめ方: 偽の `rm` が、本体へ TERM か HUP を送ってから、自分を信号で死なせる(12組)。`rm` を待つ間に比較器が信号を送る形も2組流した。
  - 結果(2026-12-26): 14組を200回ずつ、負荷なしと、CPU を回し続ける処理8本の負荷の下で流した。どちらも、14組とも旧版との不一致は0回だった。`rm` の知らせの行が出た回数は、旧版0回・Rust 0回である。用意が間に合わずにやり直した回も0回だった。
  - 環境は基準の容器(bash 5.2.21)である。Mac の実機では測っていない。
  - 比較器では、CPU 1つと SCHED_BATCH で流す(2026-12-27)。本体が信号に気付く前に道具が終わる順にするためである。この確かめを外した Rust では、`rm` の36回のうち30回、`mktemp` の20回のうち20回が不一致になった。
  - コマンド置換の道具も同じである。偽の `mktemp` が、フォルダを作って本体へ USR1 か ALRM を送り、すぐに終了値0で終わる形では、旧版もその信号で死に、空の保護領域が1つ残る(旧版で30回ずつ測った)。
- 残る点: 罠のある INT が、`rm` か `grep` を fork した後、本体が待ちに入る前に届くと、旧版だけがその道具の知らせの行を出すことがある。
  - 2026-12-27 に見つかった形は、本実行の成功の後始末(文字コードが EUC-JP で、Rust も `rm` を起動する)だけである。行は `line 149` と `cat "$RAW_OUT"` の Killed の1行である。Rust は出さない。
  - 回数(2026-12-27): 旧版は、道 1 で150回に1回と、負荷の下の全件で1回出した。本体が待ちに入って眠ったのを見てから INT を送ると、1,720回で両方とも0回だった。
  - 150回と1,720回の出力は保存していない。負荷の下の1回は、比較器の出力が残り、違いは stderr の1行だけだった。
  - 2026-12-30 に、基準の容器を4つ同時に流すと、また出た。どちらも旧版だけが行を出し、Rust は出さなかった。
    - `rm` を待つ間の INT(道 2): #599 の前の版で、「知らせの行」の群の4回のうち1回。
    - ヘルプ照合の `grep` を待つ間の INT(`知らせの行/grepの間の信号-語[INT]`): #599 の後の版で、120回のうち1回。#599 の前の版では、120回のうち0回だった。行は `line 967` と `grep -qw -- "$WRITE_NAME" "$HELP_OUT"` の Killed の1行である。
  - 原因は、bash が待ちに入る前の INT を、待ちの間の INT と見なさないためと推測する。bash のソースでは確かめていない。
  - 全体の管理担当の決定(2026-12-27)で、Rust は変えない。比較器には、この行を無視する決まりを足さない。待ちに入った後の信号だけを送り、行の有無まで一致させる。
    - `grep` の形も、同じ扱いにする(2026-12-30)。旧版の結果が毎回同じではなく、違いは stderr の知らせの行だけだからである。
- 残る点(Mac だけ): 地域設定によっては、本実行の前後の `cd`(1034・1036行)が失敗したときの bash の文の字面が、旧版と違う。
  - Mac の旧版では、関数の中の `local LC_ALL=C` が、関数を抜けた後も残ることがある(R4X-4 #567 の担当が Mac x86_64 で測った)。`log_model_info`(999行)の後は、文字コードが C のままになる。
  - 名前の書き方: フォルダの名前に ASCII でない字があるときの、1034行の文を Mac の実機2機種(`macos-15-intel`・`macos-15`)で測った(2026-12-27。2機種で同じ結果)。

    | 地域設定 | 旧版 | Rust |
    |---|---|---|
    | `LANG=UTF-8` | `$'…\345…'` の形 | 名前のまま(違う) |
    | `LANG=xx_YY`・`LC_ALL=xx_YY` | `$'…\345…'` の形 | 同じ |
    | `LANG=en_US.UTF-8` | 名前のまま | 同じ |
    | `LANG=ja_JP.UTF-8` | 名前のまま | 同じ |

  - 行番号の書き方: `LANG=ja_JP.UTF-8` では、旧版が `1034 行:`、Rust が `line 1034:` だった(同じ実測)。bash 自身の行を英語に固定する決定(2026-11-11 22:31)の範囲で、新しい差ではない。
  - `LC_ALL=UTF-8` と、1036行の文は未確認である。Linux では、名前の書き方の違いは残らない。
  - Linux で範囲を測った(2026-12-27。基準の容器)。旧版のコピーの `log_model_info` の終わりに、子へ渡さない `LC_ALL=C` を入れ、元の旧版と比べた。
    - 512件のうち、この関数を通ったのは474件だった。`cd` の文だけが違ったのは28件で、どれも名前に ASCII でない字がある件だった。ほかの446件に違いは無かった。
    - 比べた物は、終了値・標準出力・標準エラー・残ったファイルとログ・道具とランナーの起動(引数・フォルダ・環境)・残った子である。`sleep` の回数は比べていない。bash 自身の行は、英語へ戻してから比べた(22:31の決定)。
  - 全体の管理担当の決定(2026-12-27)で、Rust は変えない。比較器には、この差を無視する決まりを足さない。
  - Mac の実機で測ったのは、上の表の5つの地域設定の1034行の文だけである。違うのが `cd` の文だけだという範囲は、Mac の実機では未確認である。
- 残る点: 待ちに入る直前に罠の無い信号が届くと、その道具が終わるまで、止まるのが遅れる。遅れの長さは、実物では測っていない。
  - 352行の `grep` の時間は、プロンプトの大きさに比例する。
  - `cat` は、一度失敗した読み取りが起動し直しで成功し、しかも書き先が詰まっていると、長く待ちうると推測する。旧版の `cat` も同じ所で待つ。

#### 本体だけが先に死んだときの、代わりの子

Rust は、`sleep` や、プロンプトの FIFO を読む道具の代わりに、本体を fork した子を置く。本体だけが KILL や罠の無い信号で死んだときの子の終わり方を、旧版の道具にそろえる。

| 段 | 旧版 | Rust の代わりの子 |
|---|---|---|
| 1022行の `wc`・1023行の `tr` | 書き手が書き終わるまで読み続けて終わる。書き手は全部書ける | パイプの書き込みが失敗しても、終わりまで読み捨てる |
| 1029行の `cat` | 次の書き込みで SIGPIPE で死ぬ。書き手は、読み手がいなくなって失敗する | 同じ |
| 道 2 の `sleep` | 標準入力は `/dev/null`。本体の標準入力の書き手は、待たされずに終わる | 子が fd 0 を閉じる |

- `wc`・`tr` の段で書き手が約3秒開いたままなら、その間は旧版も Rust も子が残り、書き手が閉じると終わる(2026-12-26 の実測)。書き手が閉じるまで残るのは、旧版と同じ動きである。
- 子は、自分が書くパイプの読み口を閉じる。閉じないと、本体が死んでも書き込みが失敗にならず、子が残る。
- KILL と ALRM の両方で、旧版と比べる(FIFO の10件・標準入力の2件)。

#### 値の中の途中で切れた字(R4X-3)

全体の管理担当が、条件つきで認めた差(2026-12-26)である。

- 起きる条件: `--log-file` の置き場のフォルダの名前に「`\` + 途中で切れた1バイト + `\`」(UTF-8 の例: 5C E3 5C)があるとき。
- 旧版: bash 5.2.21 は、`${x%…}`(375・376行の `lex_norm`)の後で、切れた字から後ろを捨てる。ログを `<置き場>/x\/log.md` のような、渡していない場所に作り、NOTE の行にもその場所を書く。
- Rust: 渡した場所に作り、その場所を NOTE の行に書く。終了値は同じ0である。
- 旧版の実測: 125組(値と入れる所の組)を、基準の容器で旧版と Rust を5回ずつ流した(2026-12-26・bash 5.2.21)。5回とも同じ結果で、差は16組(UTF-8 の本実行5・`--dry-run` 5・EUC-JP の本実行6)だけだった。
- 差が出ない所: ログのファイルの名前・`--cwd`・`--prompt-file`・`HOME`・`PATH`・`XDG_STATE_HOME`。
- 起動コマンドの表示では起きない。表示に入る利用者の値は `--model` だけで、344行が英数字と `. _ : @ / + -` のほかの字を拒むためである。
- 比べ方: 旧版は流さず、Rust だけを固定した期待値と比べる(16組 × 3つの形 = 48件。旧版との比較の件数には入れない)。ログのできる場所と NOTE の場所が渡した場所と同じこと、渡した場所に同じ名前のファイルが先に在れば終了値2で止まること、旧版が作る場所のファイルには触れないことを確かめる。字が完全な値の9件は、旧版と比べる。

#### 検査専用の印と止め所(R4X-3)

`--r4x1-stop <フォルダ>` の地点に、次を足した。ランナーが走っている間は、ランナーが書く用意の印で合図する。

| 地点 | 旧版の行 | 使い方 |
|---|---|---|
| `timeout-check` | 473・475行の確かめ(罠を張る前) | 信号 |
| `help-grep` | 946行(2回目のヘルプは957行)の `grep` | 信号 |
| `probe-cat` | 1006行の `cat`(プローブの失敗の生出力) | 信号 |
| `prompt-wc` | 1022行の `wc` | 信号・プロンプトの差し替え |
| `block-cat` | 164行の `cat`(本実行のログの節) | 信号・ログの差し替え |
| `out-cat` | 1054行の `cat` | 信号 |
| `grace-wait` | 486行の `sleep` | 止めずに、待ちに入った印だけを書く |

- フォルダの `waits` に、待ちの代わりの子を置くたびに `<秒数> <番号>` の行を足す。秒数が0の行は、`cat` などの代わりに fork した子の番号である。
- 製品の入口には、どの呼び返しも渡さない。

#### Mac だけの差(R4X-3)

全体の管理担当が認めた差(2026-12-27。2つ目は同じ日の追加の決定)である。`cat` で読むファイルと書き先が、同じファイルの形に限る。Rust が止まり、生出力の中身が失われないことが条件である。

段階4の配布の前に、利用者へ確かめる項目である。中身は「この形で、旧版は書き続けると推測され、Rust は止まる」ことである。

- 書き先が本体の標準出力: 生出力かプローブの出力のファイルが、標準出力の行き先と同じファイルのとき。
- 書き先がログ: 生出力かプローブの出力のファイルが、ログと同じファイルのとき。

- 旧版: Mac の `/bin/cat` には、同じファイルの確かめが無い。書いた分をまた読むので、旧版は書き続けると推測される。`cat` だけの実測からの推測で、旧版そのものを Mac で流して確かめてはいない。
- Rust: Mac でも Linux と同じく止まる。
  - 書き先が標準出力で、旧版が文を捨てない3か所(時間切れの1041行・失敗の1046行・成功の1054行): `cat: <パス>: input file is output file` を stderr に出し、想定外の失敗として終了値20で終わる。
  - 書き先が標準出力で、旧版が文を捨てる3か所: 文を出さずに、残りの処理を続ける。
    - 中止(511行): 終了値は中止の値のままである(TERM なら143)。
    - プローブの失敗(1006行): 終了値は6か7のままである。
    - 想定外の失敗(299行): 終了値は20である。上の3か所で止まった後も、ここを通る。
  - どちらの形でも、標準出力のファイルの中身は、元の大きさと中身のまま残る。
  - 書き先がログ: 文を出さずに、その節のコピーだけをやめて続ける(旧版が文を捨てるため)。ログの前の中身は、1回だけ残る。終了値は、ランナーの失敗や中止の値のままである。
- 測った値(2026-12-27。`macos-15-intel` と、arm64 の `macos-15`): 同じファイル・シンボリックリンク・ハードリンクの3つとも、`ulimit -f` の上限(2,048,000バイト)まで書き続けて止まった。空のファイルは終了値0だった。
  - 上限が無ければディスクが一杯になるまで続くと推測される。確かめていない。
- 比べ方: 件の名前と数(標準出力が12件・ログが6件)を固定する。Mac では旧版と比べず、Rust の終了値・出力・残るファイルを、固定した期待と全バイトで比べる。期待は、基準の容器の旧版(GNU の `cat`)から作った。
- ほかの形: Mac で比べる件の全部で、旧版の `cat` の読むファイルと書き先を、基準の容器で記録した。比べた件の中では、同じファイルになるのは上の形だけだった。比べていない形にも無いとは言えない。

#### Mac の扱い(R4X-3)

- 比べるのは道 2 のケースである。GNU の `timeout` は、Mac に入っているとは限らない。
- bash 4.0 以上が無い Mac では、基準の容器の旧版から作った固定期待と比べる。未実施の件と理由は一覧に固定し、一覧の外の未実施は失敗にする。
- 道 1 の Rust の部分と、直接の子の一覧(本物の `pgrep -P` と比べる)は、単体テストで確かめる。
- Mac の実機2機種(`macos-15-intel`・`macos-15`)で、507件(ログの6件を分ける前の数)のうち500件が一致した(2026-12-27)。残りの7件は、比較器の側の誤りだった。直した後の流し直しでは、2機種とも合格した(2026-12-28。Intel は run 52147286834、arm64 は run 52147313044)。R4X-3 は合格501件・未実施2,939件・Macだけの差18件(不一致0件)、R4X-1・R4X-2 は合格944件・未実施907件だった。
- 期限の実時間: 道 2 は、1秒の待ちの回数で期限を数える。だから、止まるまでの時間は、期限の秒数と5秒の待ちより長い。期限10秒で、応答しないプローブが止まるまでを2回ずつ測った(2026-12-27)。

| 機械 | 旧版 | Rust | bash の `sleep 1` を10回 |
|---|---|---|---|
| Mac(Intel) | 17.02・17.35秒 | 16.86・17.13秒 | 10.68秒 |
| Mac(arm64) | 17.09・17.11秒 | 17.09・17.38秒 | 10.89秒 |
| Linux | 16.08秒 | 16.11秒 | 測っていない |

API は [native/README.md](../native/README.md#implement-agentのヘルプ照合から後r4x-3)、比較の手順と件数は [testing.md](testing.md#r4x-3の比較) に記す。

### review-agentのランナーを起動する前まで(R4X-4)

[Issue #567](https://github.com/Yuki-Maeda-valour/workflow/issues/567)で、`plugins/dev-workflow/skills/do-task/scripts/review-agent.sh`(以下「旧版」。1,198行。sha256 `72bdc2958bf6f14299ee77ab7dd91f2b01de66154fd0ab1a08ba7da7f02a2963`)の1〜927行のうち、ランナーを起動しない部分を、開発用Rustソースへ移した。
開発中で未配布である。製品CLIの登録表・help・既存の呼出元・`plugins/` の下・版・`CHANGELOG.md` は変えていない。
ランナーの起動から後は、下の [R4X-5 の節](#review-agentの起動から後と出力の正規化r4x-5)にある。
旧版は、4.56.1(#607)で978行と1176行の2行だけが変わった(`python3` に `-I -B` を付けた)。どちらもこの節の範囲の外で、行番号は変わらない。

- 移した部分: 引数・使い方・値の検査・既定表と上書きのコマンド・ログの置き場・記録の頭・プロンプトの組み立てと長さ・判定1〜3・`--dry-run` の終わりと、この区間で届いた TERM・HUP・INT の扱い。
- 移していない行: 462〜521行(`timeout` の確かめから後と、起動の関数)・858〜863行(一時フォルダ)・886〜916行(ヘルプ照合)・928行から後。
- 検査専用入口 `review_agent_contract`(cargoのexample)だけが呼ぶ。部品は `native/crates/cli/src/commands/review_agent/` にある。`implement-agent.sh` の部品も読み込んで使う(下の「共用の部品」)。
- 新しい外部の crate は足していない。

```text
引数・値の検査(292〜348行) → --log-file の正規化(355〜381行) → 既定表と上書き(385〜444行。文字コードで止まるのは443行)
  → ログの置き場と開く(655〜781行) → 記録の頭(786〜811行) → プロンプトの組み立てと長さ(817〜856行)
  → 判定1〜3(866〜884行) ─┬─ --dry-run あり → stdout の1行・終了値0(917〜926行)
                          ├─ 既定表のランナー → 889行のヘルプ照合へ(R4X-5)
                          └─ 表に無いランナー → 918行の行をログへ書く → 928行の疎通プローブへ(R4X-5)
```

#### 境界の印(R4X-4)

境界の印(`ERROR [r4x-4-boundary] …` の行と終了値99)は、R4X-5 で無くなった。どの起動も、旧版の最後まで動く。

- 既定表のランナー(`cursor-agent`・`gemini`・`codex`): ログに884行の `- 読み取り専用フラグ(argv 照合): …` を書いた後、889行のヘルプ照合へ進む。
- 表に無いランナー: 918行の `- 読み取り専用フラグ(ヘルプ照合): 未実施(…)` を書いた後、928行の疎通プローブへ進む。
- R4X-4 の比較器は、今もランナーを起動する手前で両方を止めて比べる。そこから後は、R4X-5 の比較器が比べる。

#### 維持する契約(R4X-4)

- 終了値: 0(dry-run・`--help`)・2(usage)・3(not-found)・4(self-host)・5(no-readonly)・12(prompt-too-large)・20(internal)・143・129・130(中止)と、SIGPIPE・SIGXFSZ での終わり。
- 読み取り専用の確かめ: 表に無いランナーは `--readonly-flag` が必須で、起動コマンドの引数の並びにそのフラグが在ることを確かめる。
  - 旧版にも Rust にも、読み取り専用と両立しない語(`--yolo` など)を断る確かめは無い。
- stdout: dry-run の解決後のコマンド1行だけ。`--help` は使い方を出す。
- stderr とログ: 全バイト。ログの日時の値だけは、形と時刻の範囲を確かめてから伏せる。
- 組み立てたプロンプト: 全バイト。末尾の既存の付与ブロックを除いて、最後に1回だけ付ける。
- ログの置き場の安全の性質: symlink を辿らない・検査と作成の間の差し替えで外へ書かない・上書きしない。
  - 起動時の cwd の外にある `--log-file` は、旧版と同じく `mkdir -p` で作り、途中の symlink を辿る。`--cwd` の下でも、起動時の cwd の外なら同じである。`implement-agent.sh` は `--cwd` の下も固定するので、ここだけ動きが違う。
- bash の実行時の再現(罠の時点・書き込みの誤り・子の環境・地域設定の警告)は、R4X-1・R4X-2 の部品と同じである。

#### 判定・起動・表示に使う値

読み取り専用の判定・起動コマンド・表示と記録は、`judge::run` の中の同じ1つの引数の並びから作る。ログの置き場も、照合・作成・表示で同じ1つの値を使う。

- 表示は、改行の後ろの語も省かない。
- 単体テストと比較で、`--ro` か別の語が改行の後ろにある値と、切れた字(途中で終わっている複数バイトの字)と `\` が並ぶ値を確かめる。
- 起動した引数でも同じ値かは、R4X-5 の比較(群「引き継ぎ」「引数」)で確かめる。

#### 文字コードの決め方と字の区切り(R4X-4)

旧版の bash が実際に使う文字コードを求め、その規則で `read`・空白・文字数・`cd` の失敗の文を処理する。部品は `implement_agent/bash_text.rs` である。

| 文字コード | Linux(glibc)の名前 | Mac の名前 |
|---|---|---|
| UTF-8 | `UTF-8` | `UTF-8` |
| ASCII(C・POSIX・未設定・入っていない名前) | `ANSI_X3.4-1968` | `US-ASCII`・名前が決まらないとき |
| EUC-JP | `EUC-JP` | 動かさない(名前は `eucJP`。2026-12-27 の決定) |
| ISO-8859系 | `ISO-8859-1`〜`11`・`13`〜`16` | `ISO8859-1`〜`11`・`13`〜`16` |

- 名前は、環境変数の字でなく、地域設定のデータから読む。`utf8` と `UTF-8` のような書き方の違いは影響しない。
- Mac の実機で規則を突き合わせたのは、UTF-8・ASCII・ISO-8859-1 の3つである(2機種。2026-12-27)。ほかの ISO-8859系は、Mac の実機では未確認である。
- Linux の規則は、基準の容器(Ubuntu 24.04・bash 5.2.21・glibc 2.39)の `mbrtowc` を全部のバイトで測って作った(2026-12-26)。
- Mac は表を使わず、同じ libc の関数を呼ぶ(`crates/platform/src/bash_locale.rs`)。Mac の地域設定の選び方は、下の「[Mac の地域設定の選び方](#mac-の地域設定の選び方2026-12-27-の決定)」にある。
- 決め方は、`LC_ALL`・`LC_CTYPE`・`LANG`・`LC_TIME` の1,296件を bash と突き合わせ、不一致は0件だった(2026-12-26・基準の容器)。

#### 当てた決定(R4X-4)

R4X-1・R4X-2 の「当てた決定」を引き継ぎ、設計(Issue #567)の「旧版との差と、決定の当て方」の表の行だけを当てた。表に無い差は認めていない。

| 決定 | R4X-4 での当て方 |
|---|---|
| 外部の道具(2026-11-11 23:19) | Rust は `cut`・`wc`・`tr`・`date`・`mkdir`・`sed`・`timeout`・`python3` を起動しない。`dirname`・`basename`・`cat` も、次の行の場合のほかは起動しない |
| ↳ 道具を起動する場合 | 文字コードが UTF-8 でも ASCII でもない地域設定では、`dirname`・`basename` を旧版と同じ引数と環境で起動する。`cat`(817行)は、読めなくて文を出すときだけ起動する |
| bash 自身の行(2026-11-11 22:31)・道具の版(2026-11-12 00:35) | bash の行は英語。基準は Ubuntu 24.04 の版 |
| 起動時に閉じた標準の fd(2026-11-12 08:55) | 旧版と Rust を、それぞれの固定期待(`closed_fds.json`。25件)で確かめる |
| 実行ごとに変わる値(2026-11-12 06:58) | 日時の値だけを伏せる。この区間の出力に、一時フォルダの名前は出ない |
| 旧スクリプトの内部の変数(2026-11-12 14:24) | 再現しないのは `LOG_SWAP_PY` だけ |
| `BASH_ENV` など(2026-11-11 22:31・2026-11-12 09:58) | 比べる入力に使わない。`BASH_FUNC_` で渡した関数が `command -v` に当たる動きも含む。Rust は `not-found` で止まる側になる |
| 比較の CI の必須ジョブ(2026-11-12 12:59) | `review-agent`・`review-agent-universal` を足した |
| Mac のフォルダの固定(2026-12-25)・Mac だけの止まる側の差(2026-12-26)・時刻帯の3種類(2026-12-25) | R4X-2 に限る決定だった。2026-12-26 に、元の条件ごと R4X-4 にも当てると決まった |
| ↳ 時刻帯を当てる所 | 798行の「実行日時」の表示だけ |
| 固定値3つの移動(2026-12-26) | `implement_agent` の部品の固定値を `mod.rs` へ移す(下の「共用の部品」) |
| 関数のコピー(2026-12-26) | 共用できない約720行はコピーした。その後、#582 で1か所へまとめた([まとめた部品](#2つの側でまとめた部品と残した違い582)) |
| 動かす文字コード(2026-12-26) | UTF-8・ASCII・EUC-JP・ISO-8859系だけを動かす。ほかは443行(ログの作成・書き込み・ランナーの起動より前)で止まる。`--log-file` があるときの `dirname`・`basename`(373・374行)だけは先に動く |
| 共用の `locale.rs` の直し(2026-12-26) | 直す。`implement-agent` の側の、警告の1行だけの差は認める |
| 残った5つの差(2026-12-26) | 下の「認めた差」の表のとおり |
| 機械に合わない地域設定のデータ(2026-12-26) | glibc の版を読んで照らす。版を読めないときの扱いは、下の一覧の D と「認めた差」 |
| 切れた字と逆斜線(2026-12-26) | `--log-file` のフォルダの値と、起動した場所の名前の差も認める |
| Mac の比べる相手の bash(2026-12-27) | gettext の libintl とつながった bash だけにする。つながっていない bash は範囲の外とする(下の「[Mac の比べる相手の bash](#mac-の比べる相手の-bash2026-12-27-の決定)」) |
| Mac の実機で見つかった5つの差(2026-12-27) | 選び方は旧版に合わせる。EUC-JP は止める。残りは「認めた差」の表のとおり |
| 旧版の bash の版による差(2026-12-26) | 基準の5.2.21と同じ動きに固定する。ほかの版の旧版との差を認める |

- 2026-12-26 と 2026-12-27 の決定は、どれも全体の管理担当の判断である。
- 差を認める共通の条件(2026-12-26)は次の2つで、両方が要る。
  - 旧版が異常終了する・毎回変わる・壊れた地域設定で動いている、のどれかであるか、違いが stderr の文の字面だけである。
  - 読み取り専用の判定が緩まない・本文が欠けない・指定した所の外へ書かない・違うコマンドを起動しない。

#### 旧版では動いていたが Rust では止まるもの

**配布の前に、オーナーに確かめる一覧である。** どれも地域設定が原因で、終了値は20である。

| 番号 | 条件 | 直し方 |
|---|---|---|
| A | 動かさない文字コード(下の16個) | UTF-8 の地域設定を付ける(例: `LC_ALL=C.UTF-8`。Mac は `LC_ALL=en_US.UTF-8`) |
| B | 選んだ地域設定のデータが壊れている | 機械に合う地域設定を `/usr/lib/locale` に入れて `LOCPATH` を外すか、`LC_ALL=C` を付ける |
| C | 標準の置き場 `/usr/lib/locale` に比べる物が無く、`LOCPATH` のデータが機械の glibc に合わない | B と同じ |
| D | C と同じ場面で glibc の版を読めず、判定に使う値に ASCII でない字がある | 機械に合う地域設定を `/usr/lib/locale` に入れるか、`LC_ALL=C` を付ける |
| E | `LC_CTYPE` のデータの文字コードの名前が空 | A と同じ |
| F | Mac で、`LC_CTYPE` が入っていない名前(例: `C.utf8`・`xx_YY`)で、`LANG=ja_JP.eucJP`(`LC_ALL` は無い) | A と同じ |

- A で、旧版は動くが Rust は止まる文字コード: Shift_JIS・GBK・GB2312・EUC-KR・EUC-TW・CP949・KOI8-R・KOI8-U・KOI8-T・CP1251・CP1255・TIS-620・ARMSCII-8・GEORGIAN-PS・PT154・RK1048。
  - Shift_JIS では、旧版の dry-run の stdout の頭に空白が1つ増える。
  - 旧版でも普通の起動が止まるので、一覧に入れない文字コード: GB18030・BIG5・BIG5-HKSCS・JOHAB(631行の構文エラー・終了値2)と、TCVN5712-1(ログを作った後に終了値1)。
  - 旧版の実物を37種の文字コードで流して確かめた(2026-12-26・基準の容器)。表に無い、ほかの文字コードも Rust は止まる。
- Mac で `LC_CTYPE` に GBK の地域設定の名前、`LANG` に `xx_YY` を渡した1件は、旧版が構文エラーの終了値2、Rust が終了値20である。どちらも止まるので、一覧に入れない。
- F は、旧版では最後まで進む。Rust は A と同じ文(名前は `eucJP`)で止まる(2026-12-27 の決定)。
  - Mac の EUC-JP のほかの形は、旧版も437行の構文エラーで動かないので、一覧に入れない。Rust は同じ文と終了値20で止まる。理由は「[Mac の地域設定の選び方](#mac-の地域設定の選び方2026-12-27-の決定)」にある。Linux の EUC-JP は動く。
- D の「判定に使う値」は、`--readonly-flag`(既定表のランナーでは表の値)・起動コマンドの元の値・`--model` の3つである。3つとも ASCII だけなら止まらずに進む。
- 止まる時点: 443行である。ログの作成・ファイルの書き込み・ランナーの起動より前になる。
  - 443行より前の誤り(使い方の誤りなど)は、旧版と同じに先に出る。
  - `--log-file` があるときの、373・374行の `dirname` と `basename` だけは先に動く。どちらもファイルを変えない。

止まるときの文:

```text
A・F: ERROR [codeset] この地域設定の文字コード '<名前>' では動かない。UTF-8 の地域設定を付けて実行する(例: LC_ALL=C.UTF-8。Mac は LC_ALL=en_US.UTF-8)
B・C: ERROR [codeset] 地域設定のデータが壊れているか、この機械の glibc に合わないので動かない。機械に合う地域設定を /usr/lib/locale に入れて LOCPATH を外すか、LC_ALL=C を付けて実行する
D: ERROR [codeset] LOCPATH の地域設定のデータが、この機械に合うかを確かめられない(標準の置き場 /usr/lib/locale に比べる物が無く、libc.so.6 の版も読めない)。判定に使う値に ASCII でない字があるので、読み違えないように止まる。機械に合う地域設定を /usr/lib/locale に入れるか、LC_ALL=C を付けて実行する
E: ERROR [codeset] この地域設定のデータには文字コードの名前が無いので動かない。UTF-8 の地域設定を付けて実行する(例: LC_ALL=C.UTF-8。Mac は LC_ALL=en_US.UTF-8)
```

- A の `<名前>` は、ASCII の印字できる字だけを出し、ほかのバイトは `?` にする。64バイトで切る。

#### 旧版の bash の版によって、止まっていた形が進むもの

**配布の前に、オーナーに確かめる一覧である。** Rust は、どの機械でも基準の bash 5.2.21 と同じに動く。旧版を別の版の bash で使っていた機械では、結果が変わる。

起きる入力は、表に無いランナーの `--command` か `--readonly-flag` に、「切れた字(例: `E3`)のすぐ後に改行」がある値である。

- `read` の動きの違い: bash 5.0・5.1・5.2 は改行の後ろまで読む。4.2・4.4・5.3 は改行で切る。
  - 測った版は、4.2.46・4.4.20・5.0.17・5.1.4・5.2.21・5.2.37・5.3.15 である(2026-12-26)。

旧版 `review-agent.sh --dry-run` の実測(2026-12-26・`LC_ALL=C.UTF-8`・各形1回。`<E3>` は1バイト):

| 入力 | 4.4.20 | 5.0.17 | 5.2.21(Rust も同じ) | 5.3.15 |
|---|---|---|---|---|
| `--command 'mycli <E3><改行>--ro x {prompt}'`・`--readonly-flag '--ro'` | 終了値5 | 終了値0 | 終了値0 | 終了値5 |
| `--command 'mycli --ro <E3><改行>--yolo {prompt}'`・`--readonly-flag '--ro'` | 終了値0。`--yolo` は入らない | 終了値0。`--yolo` が入る | 終了値0。`--yolo` が入る | 終了値0。`--yolo` は入らない |
| `--command 'mycli <E3><改行>--ro {prompt}'`・`--readonly-flag '--ro x'` | 終了値5 | 終了値5 | 終了値5 | 終了値5 |
| `--command 'mycli --ro {prompt}'`・`--readonly-flag '--ro <E3><改行>--zz'` | 終了値5 | 終了値5 | 終了値5 | 終了値5 |

- 1行目は「止まる」から「進む」に、2行目は「`--yolo` を捨てる」から「渡す」に変わる。
- 5.0.17 と 5.2.21 が1行目で進むとき、`--ro` は起動コマンドの中に独立した語で入っている。読み取り専用フラグの無いまま進む形は、この測定では無かった。
- bash 4.2 の旧版と Rust の違いは、`LANG` で地域設定を選んだ測定では44回だった(2026-12-26)。

| 入力の形 | 旧版(bash 4.2) | Rust | 回数 |
|---|---|---|---|
| `--command` の `<E3><改行>--ro x` | 終了値5 | 終了値0 | 12回 |
| `--runner é` | 終了値5 | 終了値2 | 残りの32回に含む |
| EUC-JP の2つの形 | 終了値0 | 終了値20 | 同上 |
| ほか | 同じ終了値 | 表示だけが違う | 同上 |

- 止まっていた形が進むのは、1行目だけである。
- 値が切れた字で終わる形でも、版の違いが出る。Mac(x86_64)で、Homebrew の bash 5.3.20 の旧版と Rust を20件で比べた(2026-12-27。「[認めた差](#認めた差r4x-4)」の、Mac の UTF-8 で273行になる20件)。
  - Rust は20件とも終了値20で止まる(基準の5.2.21を Linux で動かした旧版と同じ)。
  - 5.3.20 の旧版は、8件が終了値0、1件がランナーの起動まで進み、11件が終了値5だった。
  - 例: `--command 'foo --ro <F0>'`・`--readonly-flag '<E3>'`。どれも、Rust が止まる側の差である。
- bash 3.2(Mac 標準の `/bin/bash` の版)では、旧版は動かない。104行から始まる、コマンド置換の中のヒアドキュメント(複数行の文を渡す書き方)を読めず、構文エラー・終了値2で止まる。
  - 引数の検査より前に止まるので、ログも作らず、ランナーも起動しない。Rust は動く。
  - 測ったのは、容器の bash 3.2.57 である(2026-12-27)。
  - Mac の実機でも同じだった(2026-12-27)。macOS 15.8.3 の2機種(arm64・x86_64)の `/bin/bash` 3.2.57 で、どちらも12通りとも構文エラーの終了値2だった。ログもコマンドの起動も無い。

Mac で、gettext(文を訳す部品。地域設定の選び方も変える)の無い bash を使っていた機械も、この一覧に入る。

- 起きる条件: 使える地域設定が1つも無いとき(変数なし・`LANG=xx_YY` など)。旧版は C で動き、Rust は UTF-8 で動く。
- 実測した違いは117件である(Mac arm64)。
  - 33件: 旧版は `no-readonly`・終了値5で止まる。Rust は終了値0で進む。
  - 84件: 終了値は同じ0。起動コマンドの表示と、プロンプトの本文が違う。
- Homebrew の bash は gettext とつながっているので、当たらない。自分で組んだ bash などが当たりうる。どれだけ使われているかは未確認である。
- 範囲の外とした理由と、33件で読み取り専用の指定が残ることは「[Mac の比べる相手の bash](#mac-の比べる相手の-bash2026-12-27-の決定)」にある。
- CI の比較は5.2.21だけで流す。

#### 認めた差(R4X-4)

| 入力の形 | 旧版 | Rust | 比較での固定 |
|---|---|---|---|
| TCVN5712-1 で、443行より前の誤り | stderr の文に `0x01` が混ざる | `0x01` の無い文。終了値と残る物は同じ | 7件。うち2件(値なし・不明な引数)は、旧版の使い方の文が1,196行になる |
| ISO-8859系で、想定外の失敗(273行)か、置き場の実体の不一致(713行) | `$oe_code・行`・`$pd_real。` の次のバイト `E3` を変数名の続きと読み、`unbound variable`・終了値1 | ふつうの文。終了値は20(273行)と2(713行) | 群「ISO-8859 系の失敗」72件(ほかの形も含む)。この2つの行のときだけ、C で流した旧版と比べる |
| Mac の UTF-8 で、想定外の失敗(273行)か、置き場の実体の不一致(713行) | Mac の bash 5.2.21 では、上の行と同じ `unbound variable`・終了値1。713行は、普通の名前でも起きる | ふつうの文。終了値は20(273行)と2(713行) | 名前を固定した26件(273行が20件・713行が6件)。Rust だけが進む件は0件。Homebrew の bash 5.3.20 でも26件を全体で流し、Rust だけが進む件は0件だった(下の実測) |
| Mac で、空白を含む1語が60バイトを超えるか、正しくないバイトを含むときの、起動コマンドの表示とログの行(567行の `cut`) | Mac の本物の `cut` は、UTF-8 では60字で切る。正しくないバイトがあると `Illegal byte sequence` で失敗し、旧版は273行の `unbound variable`・終了値1で落ちる | GNU の `cut` と同じく60バイトで切り、落ちない。そのまま次の判定へ進む | 基準は GNU の `cut` のまま。比較器は、Mac の `cut` だけ `LC_ALL=C` に固定する。本物の `cut` では表示だけの差が15件、旧版の異常終了が20件(下の実測)。読み取り専用の判定にも、渡す引数にも使わない |
| Mac で `LC_ALL=C.utf8`(入っていない名前) | setlocale の警告の末尾が `: Bad file descriptor` | `: No such file or directory`。ほかの入っていない名前と同じ | 差は、この字面だけ |
| Mac で、使えない `LC_ALL` のうち、長い名前(32字から)・`.`・`..`・末尾の `/` など | setlocale の警告の末尾が `: Invalid argument` | `: No such file or directory` | 差は、この字面だけ。x86_64 の1回の実測 |
| Mac で、`/` でつないだ `LC_ALL`・`LC_CTYPE`・`LANG`(例: `C/en_US.UTF-8/C/C/C/C`・`C/C`) | 警告なしで、その並びの `LC_CTYPE` を使う(`C/C` なら1バイトずつ読む) | 入っていない名前と同じ。`LC_ALL` なら警告1行と UTF-8、`LC_CTYPE`・`LANG` なら次の候補か UTF-8(警告は出ない) | 比較のケースには無い。x86_64 の1回の実測 |
| Mac の UTF-8 で、変数の組が下の6組のときの、`cd` の失敗の文(`implement-agent` の側も同じ部品) | bash 5.2.21 では、`cd` の文の代わりに CoreFoundation(macOS の部品)の警告が出る。5.3.20 では出ず、ふつうの文になる | ふつうの `cd` の失敗の文 | 比較のケースには無い。x86_64 の1回の実測 |
| Mac の EUC-JP で、使い方の表示 | Mac の `sed` が `illegal byte sequence` で失敗し、終了値20 | 使い方を出して終了値2。どちらもランナーを起動しない | 2件。名前を固定した。2機種で両方を実測した(2026-12-27・run 52013338366・52023042547) |
| Linux で、`LC_CTYPE=C.UTF-8` と、`LANG` に入っていない名前(`xx_YY`)を渡したときの、`cd` の失敗の文(`implement-agent` の側だけ) | 文字コードは C。名前の ASCII でない字を `\343` のような形で出す | 文字コードを UTF-8 と決め、名前をそのまま出す | 比較のケースには無い。直していない(下の説明) |
| 文字コードとして正しくないバイト列と `\` の両方を含む値 | 下の「切れた字と逆斜線」 | 渡された値をそのまま使う | 685件。旧版は流さず、固定の期待と比べる |
| 上と同じ値が本文に在り、本文の末尾に付与ブロックが既に在る | 下の「本文の中の値の決まらない形」 | 渡された本文をそのまま残し、ブロックは1回だけ | 比較器の `値の決まらない並び[…]` のケースと、単体テストで固定する |
| 子の環境の `LINENO`。下の3つの条件がそろうとき | bash が子を起動した時の行番号 | 旧版と違う値になることがある | 36回分。`LINENO` だけを外し、両方の値を出力に残す |
| glibc の版を読めず、判定に使う値が ASCII だけのとき | C で読む | 選んだ地域設定で読む | `check_review_agent.py` のケースには無い(下の実測) |
| 保管庫(`locale-archive`)の記録の位置が範囲の外に壊れている(`implement-agent` の側だけ) | bash 自身が Segmentation fault で落ちる | 終了値0で最後まで進む | `check_implement_agent.py` のケースには無い。別の測定の18件 |
| 照らして決められない名前を `LC_ALL` で選ぶか、項目の数が合わないデータ(`implement-agent` の側) | setlocale の警告の行を出す | 警告の行を出さない | 108件と、置き場2つの15件 |
| 照らして決められない名前を `LC_TIME` で選ぶ(`implement-agent` の側) | 道具の失敗の文が英語 | 日本語 | 5件(`mktemp` 2・`rm` 2・`wc` 1) |

- Homebrew の bash 5.3.20 での26件の実測(2026-12-27・x86_64。旧版の全体を流した): 5.3.20 では `unbound variable` は出ない。

| 旧版(5.3.20) | Rust | 件数 |
|---|---|---|
| 終了値0 | 終了値20 | 8 |
| ランナーの起動まで進む | 終了値20 | 1 |
| 終了値5 | 終了値20 | 11 |
| 終了値2 | 終了値2 | 6 |

- 本物の Mac の `cut` での実測(2026-12-27・x86_64・bash 5.2.21): 対象は、値が60バイトを超えるか、正しくないバイトを含む1,375件である。旧版を、`LC_ALL=C` の `cut` と本物の `cut` で流して比べた。`cut` を起動したのは333件だった。

| 差の種類 | 件数 | 形 |
|---|---|---|
| 同じ | 298 | |
| 表示の行とログの「コマンド」の行だけ | 15 | 空白を含む語が、3バイトの字を含んで60バイトを超える(境目の前後の57〜63) |
| 旧版の異常終了(Rust は終了値0) | 13 | 空白を含む語に、正しくないバイトがある。60バイトの境目の前後の7件と、`A0`・`ED A0`・不正なバイト+CR・切れた字+CR・切れた字+`\`+U+3000(UTF-8 の2つの地域設定で2件)の6件 |
| 旧版の異常終了(Rust は終了値5) | 7 | `--command` に切れた字+`01`+空白を含む1件と、ランダムな値の6件。Rust は、フラグが無いので止まる |

- 本物の `cut` で旧版が落ちて Rust が進むのは、比べたケースの中ではこの13件の種類だけである。`LC_ALL=C` の `cut` の旧版も、同じ終了値0で進む。
  - 差は、表示の行・ログの行・旧版の異常終了だけだった。それ以外の差は0件である。
  - 26件は、arm64 の Homebrew の bash 5.3.20 でも、上の表と同じ件数だった(run 52017575906)。
  - `cut` の測定は、arm64 でも上の表と同じ内訳だった(gettext つきの bash 5.2.21・run 52023042547)。
- CoreFoundation の警告が出る6組(2026-12-27・x86_64・bash 5.2.21): 変数なし・`LC_CTYPE=xx_YY`・`LC_CTYPE=UTF-8`・`LANG=UTF-8`・`LC_CTYPE=C.UTF-8`・`LC_CTYPE=C.UTF-8 LC_TIME=xx_YY`。
  - 警告は `The process has forked and you cannot use this CoreFoundation functionality safely. You MUST exec().` で始まる。
  - `cd` の失敗だけを起こす小さい台本を、bash で流して測った。旧版の全体と Rust を、この6組で並べて流した測定は無い。
  - 警告の文から、bash が作った子の中で起きると分かる。その子は異常終了したと推測する(終了のしかたは測っていない)。
- Linux の `LC_CTYPE=C.UTF-8 LANG=xx_YY` の差は、`implement-agent` の部品(`bash_codeset`)に前からある。違うのは `cd` の失敗の文の字面だけである。今回の `locale.rs` の直しは Linux の動きを変えない条件なので、直していない。
- ISO-8859-3 では `E3` が字でないので、273行は旧版も C と同じ動きになる。
- `LINENO` の3つの条件: 文字コードが UTF-8 でも ASCII でもない・呼出元が `LINENO` と旧版の内部の変数を両方 export している・子が `dirname` か `basename`。
  - ISO-8859-1 で内部の変数126個を1つずつ試すと、69個で値が違った(2026-12-26・基準の容器)。終了値は同じだった。
- 照らして決められない名前の例は `zh_CN.foo` である。GB2312 か GBK のデータしか無い所で、Rust の別名の表に無い文字コードを頼む形を指す。
  - 終了値・stdout・残る物・ランナーの引数の差は無かった(2026-12-26)。
  - 道具の文の差は、`dirname`・`basename` でも出ると推測する。同じ部品を使うためである(未実測)。
- 保管庫の18件は、`review-agent` の側では全部が終了値20で止まる。
- glibc の版を読めないときの実測(2026-12-26): 4つの地域設定と27通りの引数で108回流し、旧版と違ったのは3回だった。基準の容器(bash 5.2.21)でも、`debian:trixie-slim`(bash 5.2.37)でも同じ3回だった。
  - 3回は、依頼文が「付与ブロック+ASCII でない空白(U+3000 か EUC-JP の `A1 A1`)」で終わる形である。旧版は空白を除けず付与ブロックが2回になり、Rust は1回になる。
  - 上限の近くでは終了値も違う。100,502バイトになる旧版は終了値12、Rust は0だった。
  - 記録の「スキーマ指示」の語と、文の中の引用符の差も、この場合だけ認める。

#### 切れた字と逆斜線

認める範囲は、並びの形の一覧でなく、原因で決める(2026-12-26 の決定)。次の4つをすべて満たす差だけを認める。

- 値に、その文字コードとして正しくないバイト列と `\` の両方が含まれている。
- 旧版の側が、値を失う・途中で切る・違う場所に書く・付与ブロックを二重に付ける・終わらない、のどれかである。
- Rust の側が、渡された値を1バイトも変えずに使う。表示・判定・起動・書き込みの場所が、同じ1つの値である。
- 読み取り専用の判定が、旧版より緩くならない。フラグが無いまま起動する形が無い。

正しい文字だけの値で差が出たら、認めない。

値の中に「途中で切れた字(1バイト)」と `\` が並ぶと、旧版の結果が崩れる。Rust は、渡された値をそのまま使う。旧版の実測は次のとおり(2026-12-26・bash 5.2.21・基準の容器・489件を各12回)。

- 原因は、bash が初期化していないメモリを字として読むためと推測する。
- 2バイトまで読んで切れた字(`E3 81`・`F0 9F`)では出なかった。

| 文字コードと形 | 置き場所 | 旧版の結果 |
|---|---|---|
| UTF-8 の `5C C2 5C`・`5C E3 5C`・`5C E3 5C 5C`・`5C E3 5C 61`・`5C F0 5C` | 起動した場所の中の `--log-file`(相対・絶対・名前の途中)と、起動した場所の名前 | 終わらない(5.2〜8.4秒で上限に当たった) |
| 同じ5つ | 起動した場所の中の `--log-file` の、途中の階層 | 終了値2。渡していない名前のフォルダを残す |
| 同じ5つ | 起動した場所の外の `--log-file` と、起動した場所の途中の階層 | 終了値0。渡した所と違う所にログを作る |
| 同じ5つ | `--command` | 終了値は同じ。表示する起動コマンドだけが違う |
| 同じ5つ | `--readonly-flag` | 終了値は同じ。表示が12回で6〜11通りに変わる |
| UTF-8 の `C2 5C`・`E3 5C`・`E3 5C 5C`・`E3 5C 61`・`F0 5C` | `--log-file` か起動した場所の、途中の階層 | 終了値0。12回とも違う名前のフォルダにログを作る |
| EUC-JP の `5C C6 5C`・`5C C6 5C 61` | ログの置き場 | UTF-8 の1つ目の5つと同じ3通り(終わらない・終了値2・違う所にログ) |
| EUC-JP の `C6 5C` | `--log-file` か起動した場所の、途中の階層 | 終了値0。12回とも違う名前のフォルダにログを作る |

- 「終了値2」の形は、同じ場所なら12回とも同じだった。場所の名前を変えると、12回で12通りになった。
- この並びの `--command` の表示は、別の測定(20回ずつ。2026-12-26)では、UTF-8 の6つの値で9〜12種類になった。
- EUC-JP の `--command`・`--readonly-flag` と、`--log-file` の最後のファイルの名前だけにこの並びがある形は、旧版と同じである。
- この測定で認めたのは、`--log-file` のフォルダの値・相対の `--log-file` のときの起動した場所の名前と、起動コマンドの表示だけである。判定に使う語と起動するコマンドに差は無い。本文の差は、次の「本文の中の値の決まらない形」に書く。
- 比べ方: CI では旧版を流さず、Rust を固定の期待(`backslash_expected.json`。685件)と比べる。実測した489件のうち、外したのは221件、旧版と比べるのは268件である。ほかは、同じ条件に当たるランダムな値などである。
- Rust では、照合・起動・表示・作成の値が同じ1つである。途中の階層が symlink・通常ファイル・書けないときも、普通の名前と同じ理由と終了値で止まる。

#### 本文の中の値の決まらない形

認める範囲は、上の「切れた字と逆斜線」の4つの条件と同じである。測った中で本文に差が出たのは、次の3つがそろうときだけだった。

- 文字コードが UTF-8 である。
- 本文の末尾に、付与ブロックが既に付いている(後ろの空白はあってもよい)。
- 値の決まらない形が、末尾の窓(付与ブロックの長さ+4,096字)に在る。例は `5C E3 5C` と、下の「1字が `\` を2回またぐ形」である。

Rust は、渡された本文をそのまま残す。取り除くのは末尾のブロックと、その後ろの空白だけで、ブロックは1回だけ付く。記録の「スキーマ指示」は「入力末尾の既存ブロックを除去して付与」になる。

旧版の実測は次のとおり(2026-12-26・bash 5.2.21・`C.UTF-8`・各15回。旧版の826〜850行を抜き出して流した)。

| 形の置き場所 | ブロックの後ろ | 旧版の結果 |
|---|---|---|
| ブロックの直前(`78 5C E3 5C`) | 空白なし | 本文がでたらめな値に変わる。15回とも別の値 |
| 本文の1字目(`E3 5C 79 7A`) | 空白なし | 本文が1字目からでたらめな値に変わる。回ごとに別の値 |
| 窓の始まりが `E3 5C` | 空白なし | 本文4,197バイトが107バイトになる。15回とも別の値 |
| 窓の始まりの少し後ろ | 空白なし | 15回とも同じ102バイトに切れて、本文が失われる |
| ブロックと同じ文が本文の途中にも在る | 空白なし | 15回とも同じ値だが、渡した本文と違う |
| 窓の始まりが `E3 5C` のときの本文に、空白を足した物 | 空白あり | 本文が残る |
| 上の、ほかの置き場所 | 空白あり | 既存のブロックを取り除けず、ブロックが二重になる |
| 窓の外 | どちらも | 本文が残る |

- 原因は、bash が初期化していないメモリを字として読むためと推測する。
- 「空白を足した物」で本文が残るのは、窓が1字後ろへずれ、`E3` が窓の外へ出るためと推測する。
- EUC-JP の `5C A4 5C` は、各15回で差が無かった。付与ブロックが EUC-JP では不正なバイトを含むので、旧版もバイトのまま扱う。`A4 5C A2` も、ブロックが在っても並べ替わらない。
- 末尾にブロックが無い本文は、どちらも変わらない。
- `\` を1回だけまたいで1字になる形(UTF-8 の `E3 5C 80 81`)は、値が決まる。ブロックを取り除くと `5C E3 80 81` になり、Rust も旧版と同じである。
- 起動する引数の並びのうち、本文のほかの部分と、読み取り専用の判定は、本文によって変わらない。`{prompt}`・`-p={prompt}`・`--prompt={prompt}`(gemini)と、末尾に足す形(codex)の単体テストで固定する。

#### 1字が逆斜線を2回またぐ形

1字のバイトの間に `\` が2回入る形も、旧版では値が決まらない。旧版の実測は次のとおり(2026-12-26・bash 5.2.21)。UTF-8 は各10回、EUC-JP は各5回である。値の頭には `x` を付けた。

| 値 | 置き場所 | 旧版の結果 |
|---|---|---|
| UTF-8 の `E3 5C 81 5C 81 82`・`F0 5C 9F 5C 9F 98 80` | 本文。ブロックの後ろに空白なし | 本文が5バイトのでたらめな値になる |
| 同じ2つ | 本文。ブロックの後ろに空白あり | 付与ブロックが二重になる |
| 同じ2つ | `--command`・`--readonly-flag` | 終了値は0。起動コマンドの表示が、並びから後ろで消える(`mycli --ro x\` で終わる) |
| 同じ2つ | `--log-file` の途中の階層 | 終了値0。違う名前(`x\`)のフォルダに書く |
| EUC-JP の `8F 5C A2 5C A2 AF` | `--log-file` の途中の階層 | 終了値0。違う名前(`x\`)のフォルダに書く |
| 同じ EUC-JP の値 | 本文・起動コマンドの表示 | 差は無い |

- Rust は、どの置き場所でも、渡された値のまま使う。
- 旧版が本実行で実際に渡す引数も、偽のランナーで1回ずつ測った。上の3つの値と `5C E3 5C` のどれでも、渡された値のままだった。
  - 起動コマンドで壊れるのは表示だけである。Rust の表示は、旧版が実際に渡す引数と同じ値になる。
  - Rust が実際に渡す引数は、R4X-5 の比較(群「引き継ぎ」)で確かめる。

#### 設計(Issue #567)と違う所

- EUC-JP の割り当ての表は、設計の17行でなく18行である(JIS X 0208 が10行・JIS X 0212 が8行)。
- `LC_ALL` の一部の種類だけが使えないとき: 設計は C にすると書いた。実測に合わせ、`LC_CTYPE` が未設定なら、`LC_ALL` の名前を `LC_CTYPE` だけに使う。空の `LC_CTYPE` は未設定に数えない。
- `read` の規則に、設計に無い2つを足した。
  - 切れた字の続きとして読んだ `01` と `7F` には、bash の内部の印が付かない。`E3 01 20` の空白は区切りにならず、`E3 7F` の `7F` は消える。
  - 値を作り直すときの動き(`wide.rs`): 例えば `E3 5C 80 80` は `5C E3 80 80` になる。
- 地域設定のデータの項目の数(`data_items`)は、glibc 2.39 の数である。数が違うだけでは、壊れているとしない。版の違いは、標準の置き場の項目の数か glibc の版と照らして決める(`bash_text.rs` の `count_is_usable`)。
  - 標準の置き場に比べる物が無いときだけ、`libc.so.6` の8つの候補から版を読む。道具は起動しない。読むのは通常のファイルだけで、上限は32 MiB である。
  - 読めない候補が1つでもあるか、候補の版が食い違えば「版を読めない」とする。
- Mac の地域設定の選び方は旧版に合わせ、Mac の EUC-JP は止める。どちらも設計の後に決めた。「[Mac(R4X-4)](#macr4x-4)」の節に書く。
- 止め所の `wc-before`(853行の前)も `Point::MkdirBefore` に読み替えた。設計は `cat`・`cat-before` だけを書いていた。
- #565 の部品は、設計の3か所のほかに `locale.rs` も直した。Mac の直し(2026-12-27)では、`crates/platform/src/implement_agent.rs` も直した。
- R4X-1・R4X-2 の比較の件数は、設計の2,464件でなく2,890件になった(地域設定の426件を足したため)。

#### 共用の部品(R4X-4)

`review_agent/mod.rs` は、`#[path]` で `implement_agent` の部品を読み込む。R4X-4 で変えずに使った部品は `launch`・`paths`・`quoting`・`remove`・`stdio`・`tools`・`wprint` である。

- 固定値3つの移動(commit `7434131`): スクリプト名(`SCRIPT_NAME`)・配列の名前(`ARRAYS`)・ログの既定名の先頭(`LOG_PREFIX`)を、`shell`・`childenv`・`log_place` から `mod.rs` へ移した。
  - `implement-agent` の動きは変わらない。比較2,464件と変異50件で確かめた(2026-12-26)。
- #566 の2つの commit(`695039f0a9650b2250fc19e402a02f1b8ce6102e`・`9051a9390812194096ef08b32711d952b209fb2f`)を取り込んだ。罠のある信号で道具が死んだときの知らせの行と終わり方を、旧版にそろえる直しである。
- `locale.rs`(#565 の部品)を直した。
  - 理由: `zh_CN.CP936` を頼み、`zh_CN` のフォルダだけがあるとき、bash は GBK で動き、Rust は ASCII と決めていた。
  - フォルダの名前でなく、データの文字コードと頼まれた文字コードを、別名の表で照らす。glibc と同じく、記号を除いて比べる。
  - 壊れたデータは「入っていない」とし、次の候補を見る。文字コードの名前が空のデータは、glibc と同じく受ける。
  - 確かめと使用は、同じ1回の読み込みで行う。
  - 別名の表は、動かす文字コードの分だけを、IANA などの公開の名前から作った。
- `locale.rs` の Mac の側も直した(2026-12-27)。`implement-agent` の動きも、Mac だけで変わる。
  - 直す前は、Mac でも glibc の置き場を探し、入っている `LC_ALL=en_US.UTF-8` にも `cannot change locale` の警告を出していた。
  - 直した後は、`newlocale(LC_ALL_MASK, 値)` が成り立たないときだけ警告を出す。警告の末尾は、いつも `: No such file or directory` である。
  - `cd` の失敗の文に使う文字コード(`bash_codeset`)も、下の選び方の規則にした。道具(`dirname` など)の選び方は libSystem の規則なので、変えていない。
- `bash_text.rs` は新しい部品である。`super::locale` と `dev_workflow_platform` のほかを参照しない。`implement-agent` の側の直し(#583)も使う。

| 公開の関数 | 使い方 |
|---|---|
| `BashText::from_env(&lookup)` | 環境から文字コードを決める。動かさないときは `UnsupportedCodeset` を返す |
| `UnsupportedCodeset::message()` | 止まるときの文(A・B・C・E・F)。呼ぶ側が stderr へ出し、`STOP_EXIT`(20)で終わる |
| `unverified_message(&[値, …])` | glibc の版を読めず、渡した値に ASCII でない字があるとき、D の文を返す。値の一覧が空なら、止めない |
| `read_words(値)` | `read -r -a` の語と終了値 |
| `has_space`・`count_characters`・`step`・`character` | `[[:space:]]`・`${#x}`・1字ずつの読み方 |
| `printable_filename(値, &印字できるか)` | `cd` の失敗の文に出す名前 |

- `review-agent` は、`unverified_message` に3つの値(フラグ・起動コマンドの元の値・`--model`)を渡す。`implement-agent` は、空の一覧を渡す決まりである(#583)。
- R4X-4 では、`startup`・`lex_norm`・`real_dir`・`mkdir_parents`・`cd_error`・`usage` など約720行をコピーした。#582 で1か所へまとめたので、今はコピーが無い。形と残した違いは、[まとめた部品](#2つの側でまとめた部品と残した違い582) の節に書く。

#### 止め所(R4X-4)

入口の隠しの引数は、R4X-2 と同じ `--r4x1-stop <フォルダ>` である。`-before` の付く地点は差し替えに、付かない地点は信号に使う。

| 地点 | 旧版の行 | 旧版の止め方 |
|---|---|---|
| `dirname`・`basename` | 373・374 | 包み(PATH に置く観測用の道具) |
| `pin-cd-before` | 688・710 | `cd` の関数 |
| `pin-pwd-before` | 689・712 | `pwd` の関数 |
| `pin-mkdir`・`pin-mkdir-before` | 700 | 包み |
| `open-before` | 657 | `set` の関数 |
| `outside-mkdir`・`outside-mkdir-before` | 765 | 包み |
| `prompt-dirname`・`prompt-basename` | 787 | 包み |
| `date` | 798 | 包み |
| `cat`・`cat-before` | 817 | 包み(引数のある `cat` だけ) |
| `wc`・`wc-before` | 853 | 包み |
| `bin-basename` | 612・618・876 と、567の `cut` | 包み。起動した順に1つの列で数える |
| `boundary` | 889・928 の手前 | 観測用のランナー |

- `cat`・`cat-before`・`wc-before` は、共用の `Point` に無かった。R4X-4 の時点では、入口の表で、この区間で使わない `Mktemp`・`MktempBefore`・`MkdirBefore` に読み替えた。R4X-5 で共用の `Point` に足し、読み替えの表は無くなった。
- 隠しの引数は、ほかに `--r4x4-prompt-out <ファイル>`(組み立てたプロンプトを書く)と `--r4x4-bash-text`(字の扱いの突き合わせ)がある。どれも先頭だけで受ける。先頭でない所では、旧版と同じく不明な引数になる。

#### Mac(R4X-4)

**Mac の2機種(x86_64・arm64)で、比較の全体が合格した。** 測った機械は macOS 15.8.3 で、2026-12-27 に見つかった差を下のとおり扱った。

- x86_64 の実測(run 52013338366・commit `d18c5834`): `review-agent` の比較・字の扱いの突き合わせ・`implement-agent` の比較・自己検査・単体テストが、全部合格した。件数は [testing.md](testing.md#mac-の固定期待と未実施r4x-4) にある。
  - 期待に付ける bash の記録(版と libintl)を使った版でも、x86_64 で全部合格した(run 52026655927・commit `48284106`)。
- arm64 の1回目の実測(run 52017575906・commit `6cf82111`): 確かめ用に組んだ bash に gettext が入っておらず、不一致が出た。原因と扱いは次の節に書く。
- arm64 の2回目の実測(run 52023042547・commit `ebdda139`): gettext つきで組み直した bash で測った。比較3つと単体テストが合格した。
  - 自己検査は103件のうち1件が不合格だった。足した検査の作りの誤りで、直した。
  - x86_64 では、直した版の103件が合格した(run 52026655927。2件を飛ばした)。arm64 では流し直していない。

##### Mac の比べる相手の bash(2026-12-27 の決定)

比べる相手は、gettext の libintl(gettext の共有ライブラリ)とつながった bash だけである。製品の Rust は変えていない。

- 理由: Homebrew の bash はつながっている。gettext の無い bash は、使える地域設定が1つも無いとき C を選ぶ。どちらにも合わせることはできない。
- 測る側: 期待を測る前に、`otool -L` で libintl とつながっていることを確かめる。つながっていなければ、測らずに止める。
- 比べる側: CI の Mac は bash を動かさず、測った期待と比べる。だから、期待に付けた bash の記録(版と libintl)を、比べる前に確かめる。記録が無いか、違えば止める。
- gettext の無い bash との違いを無視する決まりは、比較器に無い。

gettext の無い bash との違い(2026-12-27・Mac arm64・run 52017575906・commit `6cf82111`):

| 旧版(gettext の無い bash 5.2.21) | Rust | 件数 | 形 |
|---|---|---|---|
| `no-readonly`・終了値5 | 終了値0 | 33 | `--command` に、切れた字のすぐ後の改行がある(例: `foo <E3><改行>--ro`) |
| 終了値0 | 終了値0 | 84 | 起動コマンドの表示と、プロンプトの本文が違う。全角の空白などを空白と見るかが違うため、と推測する |

- 合計は117件で、比べた4,500件の中の数である。どれも、使える地域設定が1つも無い組で出た。
- 同じ run の字の扱いの突き合わせでは、1,099,739件のうち2,424件が不一致だった。
- 使える地域設定がある組(`LANG=ja_JP.UTF-8`・`LANG=en_US.UTF-8`・`LC_CTYPE=UTF-8` など)の不一致は0件だった。
- 同じ機械の Homebrew の bash 5.3.20 は、変数なし・`LANG=xx_YY`・`LC_ALL=xx_YY` などで、x86_64 と同じく UTF-8 を選んだ。

33件でも、読み取り専用の指定は起動の引数に入っている。

- 旧版を UTF-8 で実際に起動すると、`foo <E3><改行>--ro` の引数は `<E3>`・`--ro`・本文の3つだった(基準の容器・`C.UTF-8`)。
- Rust は、単体テストで確かめる。判定に使う並びと起動に使う並びが同じで、`--ro` が1つの引数であることを見る。

##### Mac の地域設定の選び方(2026-12-27 の決定)

旧版の bash に合わせる。`locale.rs` の `mac_ctype_name` の1か所で決め、`bash_text.rs` と `bash_codeset` の両方が使う。空の値は、無いのと同じである。

```text
LC_ALL が在る ─┬─ C・POSIX → C(ASCII)
               ├─ 全部の種類が入っている → その値
               ├─ LC_CTYPE の種類だけ入っていて、LC_CTYPE の変数が無い → その値(警告の行も出す)
               └─ どれでもない → en_US.UTF-8(警告の行も出す)
LC_ALL が無い → LC_CTYPE・LANG の順で、C・POSIX か、LC_CTYPE の種類が入っている最初の値
               └─ どれも無い → en_US.UTF-8
```

- 理由: Mac の bash は、gettext の libintl の `setlocale` を使う。使える名前が無いと、Mac の言語の設定から選ぶ。だから、変数が1つも無いとき(cron など)も UTF-8 になる。
- 実測: 変数の組151通りを、Homebrew の bash 5.3.20 と、組んだ5.2.21で測った。選び方は同じだった。Mac の言語の設定を `en_US`・`ja_JP`・`en_JP`・`de_DE` に変えても、選び方は同じだった(x86_64)。言語の設定ごとに、HOME を2通りに変えて測った。Rust の単体テスト2件が、151通りの全部で、選ぶ名前と文字コードを照らす。
- `UTF-8` という名前は、`LC_CTYPE` の種類だけが入っている。`la_LN.ISO8859-1`・`-15`・`-2`・`-4`・`la_LN.US-ASCII`・`sr_RS.ISO8859-2` も同じである。`LC_ALL` に渡すと、旧版は警告を出し、`LC_CTYPE` だけをその値にする。
  - 理由: bash の `set_default_locale_vars` が、`LC_CTYPE` の変数が無いときに、`LC_ALL` の値で `setlocale(LC_CTYPE, …)` を呼ぶ(5.2.21 のソースで確かめた)。
  - `LC_CTYPE` の変数(空を含む)も在る形は、`en_US.UTF-8` にした。未実測である。
- `en_US`・`ja_JP` のように文字コードを書かない名前では、Mac の `nl_langinfo(CODESET)` が空を返す。中身は UTF-8 である。
  - 名前が空のときだけ、`あ`(`E3 81 82`)を1字の U+3042 と読めるなら UTF-8 とする。読めなければ、今までどおり空の名前として扱う。
- `en_us.utf-8`・`ja_JP.utf-8` のような名前は、大文字と小文字を区別しない置き場では見つかる。旧版は UTF-8 で動く(`en_us.utf-8` を実測)。Rust は、大文字と小文字だけが違う `UTF-8` を UTF-8 にそろえる。ほかの名前は変えない。
  - 上の2つの判定は `crates/platform/src/implement_agent.rs` の `mac_codeset_of` の1か所に置いた。道具の文字コード(`ToolLocale`)も同じ判定を使う。
- 未確認: 上の4つのほかの言語の設定。
- gettext を使わずに組んだ bash は、範囲の外である。使える地域設定が1つも無いと C を選ぶ(arm64 で実測。上の節)。

`local LC_ALL=C` を使った関数を抜けた後の、文字コードの残り方(2026-12-27・x86_64・21組・bash 5.2.21 と5.3.20):

- 旧版の `disp_val` と `probe_read` は、関数の中で `local LC_ALL=C` を使う。
- Mac では、全部の種類の名前が使えない形のとき、関数を抜けた後も `C` のまま残る。例は `LANG=xx_YY`・`LANG=UTF-8`・`LC_ALL=xx_YY`・`LC_ALL=UTF-8`・`LC_CTYPE=C.UTF-8 LANG=xx_YY` である。
- 2つの関数を呼ぶのは `log_model_info` だけで、R4X-4 の範囲では、その後ろの処理に影響しない。プローブの後に続く R4X-3 #566 と R4X-5 #568 の範囲には効く。
- `LC_ALL=C grep …` のように1つのコマンドだけに付ける形(`implement-agent.sh` の352行)の後は、残らない。`LC_ALL=la_LN.ISO8859-1` と `LC_CTYPE=ja_JP.eucJP LANG=xx_YY` の2組は、測る台本が途中で止まったので未確認である。
- Linux(基準の容器)では、どちらの形の後も、21組とも変わらなかった。

EUC-JP(`eucJP`)は、Mac では動かさない。443行で終了値20になる。

- 理由: `LC_ALL=ja_JP.eucJP` では、5.2.21 も5.3.20 も旧版の437行の構文エラー(終了値2)で止まる。旧版と照らせない。
- Mac の libc の `eucJP` は、続きのバイトを確かめずに、`\` や改行も1字に取り込む。glibc の EUC-JP とは、字の区切りが違う。
- `LC_CTYPE` に入っていない名前、`LANG` に `ja_JP.eucJP` を渡した形だけは、旧版が最後まで進む。Rust は、この形も止まる(2026-12-27 の決定。「[旧版では動いていたが Rust では止まるもの](#旧版では動いていたが-rust-では止まるもの)」の F)。

##### Mac のほかの扱い

- フォルダの固定・読めないフォルダの持ち方・`getcwd` は、R4X-2 の部品と条件をそのまま使う([Mac のフォルダの固定](#mac-のフォルダの固定2026-12-25-の決定))。
  - 固定する関数が無ければ終了値2、固定を外せなければ終了値20で、外へ書かずに止まる。
  - macOS 11・12 の実機でも未確認である。段階4の配布の前に確かめる。
- `//` で始まる値の `dirname`・`basename` の結果は、GNU と BSD で違いうる。固定期待に入れない(4件。`-` で始まる値を含む)。
- `/var` は `/private/var` へのリンクである。比較の根は実体のパスで持つ。
- Mac で期待が変わりうる件(字の区切りと文字コードが効く3,005件)は、Mac で測る。
  - 本家の `bash-5.2.21.tar.gz` から組んだ bash で、旧版の全体を2回流し、`mac_measured.json` を作る。
  - 字の扱いの突き合わせの結果は、同じ bash で `mac_bash_text.json` に書く。
  - 旧版の bash の行は、訳のデータ(bash の文の日本語訳など)がある機械では訳で出る。Homebrew の bash が入っているかなどで変わる。
  - 訳の有無は、測ったときに確かめ、`mac_measured.json` の `translations` に機種ごとに書く。在れば決まった33件の全部で訳が出ること、無ければ1件も出ないことを求める。違うのは字面だけである。
  - 測った bash の版と libintl も、期待と一緒に機種ごとに書く。
  - 2つとも、Mac の2機種の実機で測った値が入っている。空か、無い機種の比較は、必ず不合格になる。

#### R4X-5(#568)へ渡したこと

どれも [R4X-5 の節](#review-agentの起動から後と出力の正規化r4x-5)で扱った。

- ランナーを起動する所(889行と928行)から後の全部。
- 479・494行の日時(ランナーの期限の計算)。
- 起動する引数でも、判定・起動・表示が同じ1つの値であることの確かめ。
- Mac で、プローブの記録(`log_model_info`)の後に、文字コードが `C` のまま残る形(上の「Mac の地域設定の選び方」)。

部品と入口は [native/README.md](../native/README.md#review-agentのランナーを起動する前までr4x-4)、比較の手順と件数は [testing.md](testing.md#r4x-4の比較) に記す。

### review-agentの起動から後と出力の正規化(R4X-5)

[Issue #568](https://github.com/Yuki-Maeda-valour/workflow/issues/568)で、`review-agent.sh`(以下「旧版」。sha256 は R4X-4 と同じ)の残りを、開発用Rustソースへ移した。
これで旧版の全部の行が、検査専用の入口 `review_agent_contract` で動く。境界の印と終了値99は無くなった。
開発中で未配布である。製品CLIの登録表・help・既存の呼出元・`plugins/` の下・版・`CHANGELOG.md` は変えていない。

- 移した行: 456〜521行(`timeout` の確かめと、起動と止め方)・858〜863行(一時フォルダ)・886〜916行(ヘルプ照合)・928〜972行(疎通プローブと本実行)・974〜1198行(出力の正規化と結果)。
- 起動・見張り・止め方・生出力の節は、R4X-3 の部品(`runner`・`output`・platform の `runner_process`)をそのまま使う。
- 新しい外部の crate は足していない。

```text
判定1〜3 ─┬─ 既定表のランナー   → ヘルプ照合(最大20秒を2回)
          └─ 表に無いランナー   → 「未実施」の行
                ↓
疎通プローブ(既定60秒) → 本実行(既定600秒)
                ↓ 終了値0のときだけ
正規化 ─┬─ PATH に python3 が在る → Rust の中で、旧版の Python と同じ結果を作る(python3 は起動しない)
        ├─ 無くて jq が在る       → jq を旧版と同じ引数で起動する(awk と tr の分は Rust の中)
        └─ どちらも無い           → 生の出力を stdout へ。stderr に normalized:false。終了値0
                ↓ 取り出せなければ終了値10
形の確かめ → 元の verdict の行・正規化後 JSON の節・結果の行 → stdout
```

#### 維持する契約(R4X-5)

- 終了値: 0・2・3・4・5・6・7・8・9・10・12・20・143・129・130 と、信号での終わり。
- stdout: 成功のときの、正規化した JSON か生の出力だけ。最後の出力を書き始める前の失敗と中止では空。
- stderr とログ: 全バイト(日時・一時フォルダの名前・プロセスの番号だけを伏せて比べる)。
- 期限: ヘルプ照合20秒。プローブと本実行は引数の秒数。期限の後に TERM、5秒後に KILL。
- 本実行の終了値が0なら、出力が空でも正規化へ進む。指摘の JSON が無いので終了値10で止まる(python3 も jq も無いときだけ、空の stdout と終了値0)。

#### 安全の性質(R4X-5)

弱まる差は認めない。

1. 読み取り専用: 判定した引数の並びと、起動する引数の並びを、起動の直前に照らす(`judge::same_command`)。違ってよいのは本文の所と、末尾の本文が `-` で始まるときに旧版が足す `--` の1つだけ。違えば起動せずに終了値20で止まる。
2. 渡す環境変数と、渡さない fd(7・8・9)を旧版とそろえる。`jq` にだけは、旧版と同じく7・8・9番を渡す。
3. 時間切れと中止で、プロセスグループ・直接の子・本体の子が全部止まる。回収し終えた番号へは信号を送らない。
4. 失敗・空・途中で切れた出力を、合格や「指摘0件」にしない。
5. 出力・ログ・一時ファイルの置き場は旧版と同じ。正規化で作るファイルは、下の決まりで書く。
6. `python3` は1回も起動しない。`jq` は、旧版が起動するときだけ起動する。

旧版と同じ弱い所は、直さずに同じ動きにした。

- `setsid` でグループを抜けた孫は残る。
- `timeout` も `gtimeout` も使えないとき、本体が SIGKILL で消えると期限が効かない。

#### 正規化で作るファイル(R4X-5)

一時フォルダの中のファイルが普通のファイルでないとき、Rust は止まる(2026-12-28の決定)。
対象は、正規化で作るファイルである。`normalized.json`・`raw_verdict.txt` と、jq の道の `picked.json`・`names.txt`・`inner.*`・`raw.json`・`*.defence`・`jq.err` である。

- 一時フォルダを作った直後に、リンクをたどらずに開いて握る。以後は、握ったフォルダからの名前だけで開く。
- リンクをたどらない・待たない指定で開く。開くと同時に中身を空にする指定は使わない。
- 普通のファイルで、名前が1つだけのときに限り、中身を空にしてから書く(`jq.err` は後ろへ足す)。
- 書くために開く前・読む前・共用の部品がパスで開く直前に、一時フォルダのパスが握ったフォルダを指すかと、ファイルが書いた物と同じかを見る。
- 止まるとき: 終了値10。stderr に `ERROR [parse-failed] 正規化に使う一時フォルダの中のファイルが普通のファイルでない: <名前>(生出力は <ログ>)` の1行。stdout は空。
  - `jq のエラー出力` の節と、中身を出せない `### 正規化後 JSON` の見出しは、ログに書かない。

#### Python の道(R4X-5)

- 旧版の Python(本家 CPython 3.10.11)と同じ結果を、Rust の中で作る。JSON の読み書きは `environment_guard` の `pyjson` を使い、`raw_decode` を足した。`raw_decode` は、構文の誤りでは文を作らず、位置だけを返す(`{` ごとに読んで捨てるため)。
- 読み取り: 全文の後に、`{` ごとに読む。封筒(`result`・`response` など)の中の文字列も、深さ4までたどる。結果の決め方は、旧版の本文(979〜1069行)と同じである。
- 計算は1つのスレッド(スタック128 MB)で行う。本体は20ミリ秒ごとに信号の印を見て、届いていれば計算の終わりを待たずに中止へ入る。計算のスレッドは、ファイルにも標準の入出力にも触れない。
- 例外で終わる入力は2種類ある。どれも終了値10で、呼出履歴(traceback)を stderr に出す。

| 種類 | 起きる条件 | 旧版の Python の本文の行 |
|---|---|---|
| 再帰の上限 | 入れ子が、全文なら995段から、`{` ごとの読み取りは997段から、見つけた物の書き直しは993段から。封筒を1つ入るごとに3段早い(配列の中の封筒は4段) | 41・50・32 |
| 対にならない文字番号 | 採用した指摘に `\ud800` などがある | 91 |

- 時間: 旧版も Rust も、`{` ごとの読み取りは、入れ子の深さの2乗と行の数に比例する。結果は同じである。
  - 900段の辞書×100行(540,200字)で、旧版17.1秒・Rust 11.7秒だった(2026-12-29・作業機)。初めの版の Rust は54.5秒だった。鍵が8個以下の辞書では索引を作らず、鍵のコピーを作らずに探す形に直した。
  - 200段の入れ子で、1段に鍵が8〜9個ある形×40行だけは、Rust のほうが遅い(旧版2.1〜2.3秒・Rust 3.8〜8.5秒)。ほかに探した24の形は、旧版より速いか、差が1割以内だった。

#### jq の道(R4X-5)

- `jq` の5種類の起動を、旧版と同じ引数・環境・標準の3つの fd・順番で、前面の子として行う。数の書き方と誤りの文が `jq` の版で決まるため、Rust の中では作らない。
- 本体だけに届いた TERM・HUP・INT は、走っている `jq` が終わってから中止へ入る。`jq` は殺さず、次の `jq` は起動しない(旧版と同じ)。
- 2つの `awk` と2つの `tr` の処理は Rust の中で行う。NUL は、`awk` の前の `tr` と同じく `\001` に替える。不正なバイトの扱いは、基準の mawk 1.3.4 に合わせた。

#### 変数と `LINENO`(R4X-5)

bash は、受け継いだ名前の変数が変わった後の最初のコマンド置換か子の起動で、子へ渡す環境を作り直す。
`LINENO` を受け継いだとき、子にはその行が見える。`variables.rs` が、代入する名前から作り直す行を決める。

#### 当てた決定(R4X-5)

R4X-1〜R4X-4 の「当てた決定」を引き継ぐ。この単位で足した当て方は次のとおり。表に無い差は認めない。

| 決定・判断 | 当て方 |
|---|---|
| 479・494行の日時(2026-12-28の決定) | `date` を起動せず、壁時計を秒に切り捨てて引く |
| R4X-3・R4X-4 に限った決定(2026-12-28に R4X-5 へも当てると決定) | 同じ部品と同じ行に、元の条件ごと当てる。条件は全部当たった |
| 外部の道具(2026-11-11 23:19) | 起動するのは、`timeout`・`gtimeout`・ランナー・`jq` と、R4X-3・R4X-4 で決めた場合の道具だけ。`python3`・`awk`・`date`・`sleep`・`pkill`・`tr` は起動しない |
| 動かない python3(2026-12-28の決定) | 旧版は止まり、Rust は正しい正規化をする。7つの形を固定の期待で比べる |
| EUC-JP・ISO-8859系の地域設定(2026-12-28の決定) | 旧版は日本語の指摘で終了値10、Rust は成功する。Rust の結果が、同じバイト列を UTF-8 の環境で旧版に渡した結果と同じことを、全件で確かめる |
| jq の道で `awk` が gawk のとき(2026-12-29の決定2つ) | 旧版の結果は `awk` の種類で変わる。Rust は `awk` を起動せず、mawk 1.3.4 の旧版に合わせる。違う形は下の「`awk` の種類で変わる形」のとおり |
| `\udc80`〜`\udcff` | 地域設定によらず、`C.UTF-8` の旧版と同じ(形の確かめで終了値10。並びが正しい UTF-8 になる組だけは、旧版も Rust も終了値0) |
| 旧版のパスと行番号(2026-11-11 17:58・21:35・22:26) | 呼出履歴の標準ライブラリのパスは固定名(`json/decoder.py` の形)。行番号は本家3.10.11の値 |
| Python の起動を変える環境変数(2026-11-11 22:31・2026-11-12 00:28) | 旧版は4.56.1から `python3 -I -B` で起動するので、`PYTHONINTMAXSTRDIGITS`・`PYTHONHASHSEED` などは効かない。Rust も見ない。整数の桁の上限は、いつも4300である |
| python の部品の読み込み元の差(2026-12-28の決定) | 旧版は4.56.1から `-I` を付けて起動するので、差は無くなった。どちらも外のファイルを読まない |
| 中間の書き込みの故障(2026-11-12 00:35) | 書けないときの終わり方は、道とファイルごとに旧版と同じ。Python の呼出履歴のうち、書き込みの失敗の物は出さない |
| 正規化で作るファイル(2026-12-28の決定) | 上の節のとおり |
| 正規化の途中の TERM・HUP・INT(Python の道) | 旧版だけに、`python3` の呼出履歴か bash の知らせの行が出る。終了値・`ERROR [aborted]` の行・止まる子・残る物は同じ。件数を固定した |
| `build_cmd` | 文字コードの規則の差。Mac の実機2機種では、`--command` の84通りを5つの地域設定で流して、ランナーへ渡る引数を記録した(2026-12-28)。420組のうち376組は、旧版と Rust の引数が同じだった。残りの44組は、旧版が終了値1で異常終了し、ランナーを起動しなかった。両方がランナーを起動して引数が違った組は0だった |

`awk` の種類で変わる形(R4X-5):

- 違うのは、python3 が無く、jq が在り、`awk` が gawk のときだけである。gawk は 5.2.1 で、旧版は `extract_json_block` の2か所でだけ `awk` を使う。
- 字が壊れる形: EUC-JP の地域設定で、gawk の旧版は指摘の中の日本語の一部を U+FFFD にする。固定した2件では、判定と指摘の件数は変わらない。Rust は、UTF-8 の環境の旧版と同じ正しい字を出す。`--awk gawk` の検査で2件を固定した。
- 囲みの行の数え方が違う形: UTF-8 の地域設定で、行頭の全角空白(U+3000)の後ろに、バッククォート3つの囲みの印がある行。gawk は全角空白も行頭の空白と見なし、囲みの行と数える。mawk は数えない。
  - 判定が分かれるのは次の形である(`C.UTF-8` と `ja_JP.UTF-8` で同じ)。表の「承認」は `{"verdict":"APPROVED","issues":[]}` である。
  - Rust は、mawk の旧版とも、python3 の在る旧版とも、全部の出力が同じである。そのため認めた。12件(3つの形×2つの地域設定×2つの道)を比較に固定した(群「地域設定」の `全角空白の囲み-…`)。

| 入力の形 | gawk の旧版 | mawk の旧版・python3 の在る旧版・Rust |
|---|---|---|
| 始まりの行(全角空白+印)と同じ行に承認の JSON があり、ほかに JSON が無い | 終了値10(`parse-failed`)。stdout は空 | 終了値0・承認 |

  - ほかの形では、gawk の旧版が成功して、mawk の旧版と Rust が終了値10で止まることもある。
- Mac の旧版が、OS に入っている `awk` でどう動くかは未確認である。

配布の前にオーナーに確かめる一覧(R4X-3・R4X-4 の一覧に足す分):

- Mac で、`raw.txt` が stdout の行き先と同じファイルのとき。または、`raw.txt`・`raw.err`・`probe.txt`・`probe.err` のどれかがログと同じファイルのとき。旧版は書き続けると推測され、Rust は止まる。
- 地域設定が EUC-JP か ISO-8859系のとき。旧版は日本語の指摘で止まり、Rust は正規化に成功する。
- python3 が在るが動かないとき。旧版は止まり、Rust は正規化に成功する。
- python3 が無く、jq が在り、`awk` が gawk のとき。行頭の全角空白の後ろに囲みの印がある形で、gawk の旧版は止まり、Rust は承認になる(Rust は、mawk の旧版と python3 の在る旧版の両方と同じ)。
- 管理担当の記録に置いた物。

#### 2つの側でまとめた部品と、残した違い(#582)

[Issue #582](https://github.com/Yuki-Maeda-valour/workflow/issues/582)で、`implement_agent`(以下「実装側」)と `review_agent`(以下「レビュー側」)の同じ関数を1か所へまとめた。動きは変えていない。

- まとめた関数は、`implement_agent/` の共用のファイルに置く。レビュー側は、`#[path]` で同じファイルを読む。
- 共用のファイルは、側ごとの値を `super::` で読む(`super::sites`・`super::World` など)。そのため、同じソースが、読み込んだ側の値で動く。

| 共用のファイル | 役割 |
|---|---|
| `common_args.rs` | 使い方の文・引数の誤りの文・値の検査の部品 |
| `common_start.rs` | 起動時の動き・起動時の警告・始めの信号の扱い・終了値の決め方・`World` の同じ関数・節目の知らせの型 `Moment` |
| `common_state.rs` | パスとコマンド置換の部品・`--log-file` の置き場・途中のフォルダ作り・`--dry-run` の `timeout` の名前 |
| `common_record.rs` | 日時・プロンプトの絶対パス・記録の1行・コマンドの表示・フラグの照合・dry-run の終わり |
| `common_sites.rs` | 行の表の型と、起動の失敗などの文 |
| `common_run.rs` | `cd` と戻り・ヘルプの語の照合・一時フォルダの名前と作成 |
| `common_tests.rs` | 単体テストの補助と、両側で同じテスト |
| `quoting.rs`・`wide.rs` | 名前の引用と、bash が値を作り直すときの動き |

側ごとの違いは、次の形で渡す。

| 違い | 渡し方 |
|---|---|
| 子へ渡す環境を作り直す時点(子に見える `LINENO` が変わる) | 共用の関数が、節目を `World::note(Moment)` で知らせる。何をするかは、各側の `note` が決める |
| 途中で配列になり、子へ渡らない名前 | 各側の `World::is_array` |
| 切れた字を含むパスの作り直し | 各側の `World::path_text`。実装側は `None` を返し、作り直さない |
| コマンドの表示の空白の判定と、先頭の空白の除き方 | 各側の `judge::shown_command` が、関数で `quote_cmd` へ渡す |
| 行番号と、旧版の文 | 各側の `sites` |
| フラグの名前と値・dry-run の始めの行・一時フォルダの型 | 引数 |

- `Moment` は列挙型である。各側の `note` は全部の値を書き、`_` を使わない。節目を足したときに、片方の側で決め忘れると、組めない。

次の物は、まとめずに各側へ残した。理由は、ソースのコメントにも書いた。

| 残した物 | 理由 |
|---|---|
| `World`・`Context`・`Args` の型と、`World` の `new`・`script_values`・`child_environment`・`rebuild_environment`・`fix_environment` | 持つ値と、環境の作り直しの細かさが違う |
| `Table`・`TABLE`・`read_tokens`・`build_cmd` | 旧版の既定表と、コマンドの組み立て方が違う |
| `effective_bin`・`basename` | レビュー側は、途中の変数と終了値も再現する。包みの名前の一覧 `WRAPPERS` だけをまとめた |
| `help_run`・`help_check` | `help_rc` へ代入する条件・ファイルの fd を閉じる時点・終了値が違う。引数で切り替えると、間違えても気づきにくい |
| `model_line` | レビュー側は、環境の作り直しと途中の変数も再現する。`codex` のほかでは、ファイルを読まない |
| `help_grep_notices`・`sites.rs` の行の表 | 旧版の行と文が違う |
| `judge::run`・`probe`・`real_run`・`execute::run`・`mod.rs` の `run` | 旧版の手順が違う |
| `parse`・`check`・`head`・`main_entry` | 受ける引数・検査の順番・記録の行・始めの処理が違う。中の同じ部品だけをまとめた |
| `make_state_dir`(実装側)・`make_tmp_dir`(レビュー側) | 型・失敗の扱い・作ったフォルダを握ることが違う。中の同じ部品だけをまとめた |

- `make_tmp_dir` には、もう1つ違いがある。文字コードが UTF-8 でも ASCII でもなければ、いつも本物の `mktemp` を起動する。実装側は、失敗の文を Rust の中で作れないときだけ起動する。
- `ln_seg`(`--log-file` の置き場を整えるときの、旧版の作業用の変数)の違いも残した。利用者が同じ名前の変数を渡しているときだけ、子に見える。
  - 置き場が `/` になるとき、実装側の Rust は空にする。旧版とレビュー側は、最後に見た区切り(`..` など)を残す。
  - `/` に書けない普通の利用者では、実装側の旧版も Rust も、ランナーを起動する前に終了値2で止まる。4つの形で流し、結果は同じだった(2026-12-30)。
  - 値は、各側の `state::log_segment` が決める。

共用の関数を足すときは、次の決まりに従う。

- 両側で動きが同じ関数は、共用のファイルだけに置く。各側のファイルへコピーしない。
- 違いが値だけなら引数で、作り直しの時点なら `Moment` で渡す。どちらの側かを共用の関数の中で調べない。
- 足した関数の名前は、`native/ci/agent_shared_mutations.py` の `NAMES`(共用のファイルだけに在るべき名前の一覧)に入れ、両側で確かめる変異を1つ以上足す。一覧の名前が各側のファイルで定義されていれば、検査 `native/ci/test_implement_agent_shared.py` が不合格にする。
- 各側に同じ名前の関数を残すときは、理由をコメントに書く。

R4X-5 で変えた共用の部品:

- `implement_agent` から分けた部品は `common_run.rs`(`cd` と戻り・ヘルプの語の照合・一時フォルダの名前)である。このとき、`implement-agent` の動きは変わらない。比較 3,451件・3,428件と変異 59件・58件で確かめた(2026-12-28)。
- `runner.rs` は、`Mode`・`start`・`wait_foreground` の公開範囲だけを広げた(2026-12-28の決定)。本文は変えていない。

#### FIFO の待ち方(#599)

[Issue #599](https://github.com/Yuki-Maeda-valour/workflow/issues/599)で、`implement_agent` と `review_agent` が FIFO(名前つきパイプ)を読む所を、`select` で待つ形にした。Linux の動きは変えていない。

- 理由: macOS では、FIFO を `read` の中で待つと、書き手が閉じても戻らないことがある(#589 の実測)。macOS の `poll` は、データが来たことだけを知らせ、書き手が閉じたことを知らせない。`select` は両方を知らせる。
- 起きる条件: 始めの確かめ(`[ -f ]`)の後に、プロンプト・出力のファイル・起動するファイルが FIFO に替わったときだけである。普通の使い方では起きない。
- 直した所は次の7つである。

| 読む所 | 読む物 | 待ち方 |
|---|---|---|
| `implement_agent/record.rs` の `count_bytes` | プロンプト(大きさを数える) | `InputReader` |
| `review_agent/prompt.rs` の `read_all` | プロンプト | `InputReader` |
| `implement_agent/args.rs` の `file_has_non_space` | プロンプト(空白だけかを見る) | `InputReader` |
| `implement_agent/output.rs` の `read_from`(両側で使う) | プローブ(試しの起動)の出力 | `InputReader` |
| `implement_agent/runner.rs` の `sample`(両側で使う) | 起動するファイルの先頭 | `InputReader` |
| `start_copy` の子(`cat` の代わり) | FIFO の入力 | `read` のたびに `select` で待つ |
| `start_copy` の `Source::Late` | 待たずに開いた入力 | 最初の `read` の前に、`select` で1回待つ |

- `InputReader` は、作るときに入力の種類を見る。FIFO なら #589 の `FifoReader` で読み、ほかの物は今までどおり `read` だけで読む。種類を調べられないときも、`read` だけで読む。
- 自分で作った普通のパイプと、種類を確かめたファイルだけを読む所(`output.rs` の `copy`・`take`、`normalize/mod.rs` の `read_all`、`wait_readable` など)は変えていない。
- `select` で扱えない番号(1,024 以上)の入力は、今までどおりに読む。`FifoReader` に渡すと `EBADF`(使えない番号の失敗)になり、読めていた入力が読めなくなるためである。`Source::Late` の最初の待ちだけは、`poll` を使う。
  - Mac では、この番号の FIFO だけに、止まる危険が残る。呼出元が1,000個を超えるファイルを開いたまま起動したときに起きうる。

旧版との差:

- Mac の旧版は、FIFO を読むときにまれに止まりうる(同じ読み方の再現からの推測)。Rust は止まらないようにした。#589 の差と同じ種類である。
  - 認める理由: 旧版の側が異常(止まる)である。Rust は、安全のための判定を緩めず、機密を出さず、書く場所も起動する物も変えない。
  - 旧版が止まらない回の結果は、下の1つの形を除いて同じである。
- 終わりを読んだ後に、2人目の書き手が同じ FIFO を開いた形では、Mac の Rust は続きを読まない。
  - 旧版のうち `read -r` だけは、次の周で読み直す。だから、`read_from` が読む表示用の値(モデルの名前など)だけが変わりうる。
  - 理由: 終わりの後に `select` で待つと、2人目が来ないときに止まる。
  - Linux の Rust は読み直すので、差は無い。
- 新しく比較から外したケースは無い。

確かめられること:

- 本体の5か所から `select` の待ちを外しても、Linux の検査は落ちない。見つけられるのは、Mac で流したときだけである。
- Mac の実機2機種では、直す前の形は止まり、直した形は止まらなかった(2026-12-30)。回数と、直しの効き目が未確認の組は [testing.md](testing.md#fifo-の終わりの検査599) にある。

### Issue本文の取得・更新・作成(R4J)

[Issue #498](https://github.com/Yuki-Maeda-valour/workflow/issues/498)で、旧`issue-body.py`(以下、旧版。519行)と同じ結果を返す専用の部品を、開発用Rustソースへ実装した。
旧版は、GitHub CLI(`gh`)を起動してIssue本文を取得し、競合を確かめてから書き換える補助である。
製品CLIの登録表・help・既存の呼出元(skillの本文とreferences)・配布物・版・`CHANGELOG.md`は変えていない。コマンドは製品の登録表にも配る実行物にも入っていない。
旧版・`plugins/`の下のテスト・`scripts/test_issue_body.py`は変えていない。

- 移した物: 旧版の5コマンド(`preflight`・`snapshot`・`update`・`check-checkboxes`・`create`)の全動作。旧版が読み込む旧`origin-repo.py`の`judge`と、旧`task-digest.py`の`read_path`の手順も含む。
- 移していない物: 製品CLIへの登録・`launch.sh`・skillとreferencesの呼出しの切り替え。製品へつなぐときは、入口`run`だけを使う(下の「時間の上限」)。
- 契約の正本(ほかが合わせる元)は、Issue #498の本文の「維持する動作」の節である。ここには要点と、実装の途中で決めたことだけを書く。Rustの出力・終了値・控え・子の呼出しは、旧版と同じにする。差は下の一覧にあるものだけである。
- 実装は6つの単位に分けた。単位1〜5は、commit 1074f82・41eb61d・75125b2・686b36c・9f2d9d5である。単位6(既存テストをRustへ向ける比較の群〈比較器が数えるケースのまとまり〉`existing`と、CIのジョブ`r4j`)はcommit fe8c216である。

入口と部品の境界:

| 場所 | 責務 |
|---|---|
| `cli/src/commands/issue_body/` | 引数・起動と出力と例外の表示・文字列とJSONと日時・ファイル・gh と git と`ssh -G`の呼出し・originの判定・5コマンド。製品の登録表には入れない。`#![forbid(unsafe_code)]` |
| `platform/src/issue_body.rs` | 子の起動と待ちの薄い包み(本体は`r4g/process.rs`。#615でまとめた)、Cの標準エラー(`fprintf`・`fputs`)と同じ書き方の書き込み。安全でないOS呼出しを閉じる所 |
| `cli/tests/issue_body.rs` | 検査専用の入口(`harness = false`)。mainの前に、R4Uの`capture_before_main`を呼ぶ`static`を置く |
| `cli/tests/issue_body_units.rs` | 単体検査(Pythonを使わない) |
| `native/ci/check_r4j.py`・`test_r4j.py`・`r4j_probe.c` | 比較器・比較器の自己検査・起動と記録の道具(親だけに効く書き込みの差し込みを兼ねる。下の「比較器の部品」) |
| `native/fixtures/r4j/values.json` | 単体検査の固定期待(15項目)。比較器が本家3.10.11で毎回作り直して、同じことを確かめる |

- 共有ファイルは足すだけにした(2026-11-12 11:57の決定)。`native/crates/cli/Cargo.toml`の末尾の`[[test]]`(`issue_body`・`harness = false`)と、`native/crates/platform/src/lib.rs`の`pub mod issue_body;`の1行である。
- R4Jが足した`unsafe`は`platform/src/issue_body.rs`の中だけに置く(子の起動と待ちは、#615から`r4g/process.rs`の本体を呼ぶ)。公開するのは安全な関数だけで、公開する`unsafe`関数は足していない。例外は`tests/issue_body.rs`の`static`だけである(R4Uの`tests/check_links.rs`と同じ形。ファイルの根は`#![deny(unsafe_code)]`で、`static`だけに`#[allow(unsafe_code)]`を付ける)。
- 次の部品は`#[path]`で読み込んだ。元のファイルは変えていない。
  - R4Uの`check_links/`の`pyio.rs`・`oserror.rs`・`startup.rs`・`path.rs`・`posix.rs`。
  - `resolve_task_dir/`の`bytes.rs`・`unicode.rs`。
  - R4Aの残りの`r4a_rest_support/`の`json.rs`・`chars.rs`。
- R4Uの`display.rs`・`traceback.rs`は、行の表と例外のつなぎ方(`raise … from`)が違うので、`issue_body`の中に同じ形の部品を作った。
- 本文ダイジェスト(本文から計算した短い値)とフェンス(コードの囲み)の判定は、R4Aの`task_digest::normalize`の`digest`と`fence_flags(…, FencePolicy::Strict)`を使う。定義を増やしていない。

#### R4Jの契約の要点

| 区分 | 要点 |
|---|---|
| 引数 | 本家CPython 3.10.11の`argparse`と同じに受ける(サブコマンド・前方一致・`--opt=値`・`--`・`COLUMNS`・`PYTHONOPTIMIZE`・型`positive`)。誤りは終了2で、git も gh も起動しない。`--<選択肢>=--`は、`argparse`が値の列から`--`を除くので、空の列`[]`になる(下の表) |
| 起動・出力・終了 | R4Uの`run`と同じ順に起動を確かめる。標準出力と標準エラーは、R4Uの`pyio.rs`と同じ2段で溜め、libcの`write`を通して書く。終わりの書き出しの失敗は終了120 |
| 例外の表示 | 呼出履歴は旧版と同じ行を出す。`File`欄は固定名にする。段の表(`traceback.rs`の`frames::ALL`。220行)の各行が、旧版3本と本家3.10.11の標準ライブラリのその行の字面と関数名に合うことを、比較器が毎回確かめる。型の名前は`__main__.IssueError`・`__main__.ExecutionError`である(下の「Issue #498の本文の誤り」) |
| 文字列・JSON・日時 | Pythonの文字列と同じく、符号位置の列で持つ(単独のサロゲートを失わない)。JSONの入れ子の上限は、呼出しの場所ごとに991段(`preflight`の権限)か990段(ほかの場所)。上限の近くの読み取りの誤り7種と定数(`NaN`など)も、旧版と同じ所で`RecursionError`にする。日時はPython 3.10の`datetime.fromisoformat`と同じに読む |
| 子の起動 | 本体は`platform::r4g::process`の`subprocess_run`で、`issue_body.rs`には薄い包みを置く。はじめは`issue_body.rs`へコピーしたが、#615で1か所へまとめた([コマンドをまたいで使う共通の部品](#コマンドをまたいで使う共通の部品615))。PATHの探し方・子へ渡すfd(0〜2だけ)・子の信号・環境・`LC_CTYPE`の書き換えを旧版に合わせる |
| originの判定 | 旧`judge`の手順を、`issue_body/origin.rs`に同じ順で作った。R4Bの部品は使わない(子の起動が旧Pythonと違い、`judge`も非公開のため)。旧版と同じことは、比較の群`origin`で確かめる |
| 時間の上限 | gh は60秒、`ssh -G`は10秒、git は上限なし。入口`run`は固定の値を使う。検査の入口だけが、`run_with_limits`へ短い時間(環境変数`R4J_TEST_LIMITS`)を渡す |
| SIGINT | 子を待つ間に受けたら、旧版と同じく子の終わりを最大0.25秒待ち、まだ動いていればSIGKILLを送る。呼出履歴(比べるのは最初と最後の行)を出し、標準出力の残りを書き出してから、SIGINTで自分を終える(22:31の決定) |
| 各コマンド | 確かめの順と文は旧版のまま。書き込みと作成を試みた後の失敗は、旧版と同じく`IssueError`のときだけ`(…)`で理由を添える |

`update`と`create`で`[]`(空の列)が届く選択肢と、旧版の止まり方(単位5の表。どの行にも比較の件がある。`TypeError`と`AttributeError`は`main`が捕まえず、呼出履歴と終了1になる):

| コマンド | 選択肢 | 旧版の止まり方 |
|---|---|---|
| `update` | `--issue=--` | 控えの番号と必ず違うので、「停止: 指定した Issue 番号と本文の控えの番号が違う」・終了1 |
| `update` | `--expect-task-digest=--` | どの値とも等しくないので、「停止: 承認した本文の値と一致しない。…」・終了1 |
| `update` | `--dir=--` | `pathlib.py`の`os.fspath`の`TypeError` |
| `update` | `--snapshot=--`・`--body-file=--` | 旧`task-digest.py`の`os.stat`の`TypeError` |
| `update` | `--expect-body-sha256=--` | `read_snapshot`の`SHA.fullmatch`の`TypeError` |
| `create` | `--dir=--` | `Path([])`の`TypeError` |
| `create` | `--out=--` | `os.path.lexists([])`の`TypeError` |
| `create` | `--body-file=--` | `update`の`--body-file`と同じ |
| `create` | `--title=--` | `[].strip()`の`AttributeError`(gh は起動しない) |

- ほかのコマンドの選択肢は、単位2〜4の群で比べる。
  - `preflight`の`--dir`は、群`origin`で比べる。
  - `snapshot`の`--issue`・`--dir`・`--out`・`--body-out`・`--approve-body-sha256`・`--edits-since`は、群`snapshot`・`execution`で比べる。
  - `check-checkboxes`の`--snapshot`・`--body-file`・`--expect-body-sha256`は、群`snapshot-file`で比べる。
- `snapshot`の`--issue=--`は、`gh issue view []`を起動する。その後、番号の確かめで「停止: Issue の番号・題名・本文を確認できない」・終了1になる。
  - 単位4のレビューで、Rustだけがpanicして終了101になることを見つけて直した。
- `update`の書き込みの後の失敗のうち、`OSError`の分は届かない。
  - 旧版は、書き込みの後の失敗を`except (IssueError, OSError, UnicodeError)`(旧版:385-391)で捕まえる。
  - 旧版の`gh()`(:106-118)が、子の起動の`OSError`を`IssueError`に変える。だから`OSError`のままでは届かない。
  - 比べたのは、`IssueError`(理由を添える)と`UnicodeError`(添えない)の分である。

#### R4Jで当てた決定

出典は#400の2026-11-11〜12のコメントである。当て方の全文は、Issue #498の「全コマンド共通の決定の当て方」の表にある。
旧版はbashを使わないので、bashだけの決定(22:31のbash自身の行・09:58のbashの変数・14:24の旧スクリプトの内部の変数)は当たらない。
表は決定の時刻の順に並べた(時刻が2つ以上の行は、最初の時刻の所に置いた)。

| 決定の時刻 | R4Jでの当て方 |
|---|---|
| 2026-11-11 17:45 | 起動の失敗の`Current thread`の値は、出る位置と形式だけを確かめる |
| 2026-11-11 17:58・22:26・22:38 | 呼出履歴の`File`欄の旧版のパスは固定名(`issue-body.py`・`origin-repo.py`・`task-digest.py`、標準ライブラリは`lib/python3.10/`からの相対)。標準ライブラリの行番号は本家3.10.11の値 |
| 2026-11-11 22:24 | 引数・環境変数・ファイル名・標準出力はUTF-8とsurrogateescape、標準エラーはbackslashreplaceに固定する。gitと`ssh -G`の`text=True`の復号も、UTF-8の厳密な復号に固定する。子の`LC_CTYPE`と地域設定の警告には、この決定ではなく08:55の決定を当てる(下の管理担当の判断) |
| 2026-11-11 22:31 | `PYTHONUNBUFFERED`と`PYTHONINTMAXSTRDIGITS`は再現する。SIGINTは、信号で終わること・終了値・呼出履歴の最初と最後の行・それまでの標準出力・子を残さないことを比べる。SIGTERMは全バイトを比べる。時間切れの60秒と10秒は実時間で1回ずつ確かめ、出力の比較は検査の入口の短い時間で行う。子の環境は値の集合で比べる |
| 2026-11-11 23:19 | Rustが起動するのは gh・git・ssh だけ。旧版と同じ引数・環境・入出力の向きで起動する |
| 2026-11-12 00:28 | 標準出力・控え・本文のファイルの書き込みの途中の失敗(ENOSPC・EFBIG・EIO・EPIPE)は、番地の欄のほかを全部比べる。記憶域の不足は比べない。`PYTHONOPTIMIZE`(helpの説明文が変わる)と不正な`PYTHONHASHSEED`は再現する。旧版は`-B`で起動する |
| 2026-11-12 00:35 | 当たる所が無い。旧版は一時ファイルを作らず、coreutilsも起動しない。比較器は gh・git・ssh の版を記録する |
| 2026-11-12 00:42 | `RLIMIT_AS`・`RLIMIT_NOFILE`・`RLIMIT_CPU`・`RLIMIT_STACK`は比べない。`RLIMIT_FSIZE`による書き込みの失敗は比べる。Pythonの再帰の上限(1000)は旧版に合わせる |
| 2026-11-12 02:41 | Macの`__CF_USER_TEXT_ENCODING`は比べず、値と有無を記録する |
| 2026-11-12 06:58 | 順序を決めない競り合いでは、残りうる物の範囲・ほかの出力・終了値を比べ、残った回数を記録する。順序を決めた流し方では全部を比べる |
| 2026-11-12 08:55 | 閉じた標準のfdは、Rustの標準の初期化をそのまま使い、比較器は流さない。子へ渡す`LC_CTYPE`の書き換えは、環境変数だけで決まる場合を再現する(`PYTHONCOERCECLOCALE`の`0`と`warn`と2つの警告を含む)。入っていない地域設定の名前の件は、記録だけにして成功に数えない。errnoの文は、LinuxはCIのUbuntu 24.04のglibcの表、MacはOSの文を使う。この決定の3つ(待たずに書く設定のパイプのEAGAIN・Pythonの起動の途中に届いた信号・引数の誤りの応答を書く間のSIGINT)は、件を作っていない(下の「R4Jの未確認の条件」) |
| 2026-11-12 11:57・12:59 | 共有ファイルは足すだけにした。比較は`build`と`verify-universal`に入れず、必須ジョブ`r4j`で流す(下の「CIの形」) |

#### R4Jの管理担当の判断

決定の一覧に答えが無い所を、R4Jの管理担当が決めた。当てる範囲はR4Jだけである。2026-11-13の2つは、全コマンドの決定の一覧へ足すかを、全体の管理担当へ渡す。

1. 兄弟のスクリプト(旧`task-digest.py`・旧`origin-repo.py`)が無い・壊れている旧版の配置は比べない(2026-11-13)。
   - 根拠は、決定の一覧ではなく`docs/design.md` §6である。§6は、兄弟参照は全skillの一括配置が前提で、skillを1本だけ取り出す部分導入はサポートしないと定める。
2. 子の環境の`LC_CTYPE`と、地域設定の書き換えの警告には、22:24の決定ではなく08:55の決定を当てる(2026-11-13)。
   - 22:24は出力の符号化の差を、08:55は子へ渡す値と警告を定める、と読んだ。だから`PYTHONCOERCECLOCALE`の`0`と`warn`の効果を再現する。
   - この判断が覆ったときは、`PYTHONCOERCECLOCALE`を`0`か`warn`にした件だけを比較から外し、Rustの再現を取り除く。ほかの`LC_CTYPE`の書き換えは、08:55の決定のまま残る。
3. 比較器のSIGINTの件は、偽物の記録が現れてから0.5秒待って送る(比較器の`SIGNAL_DELAY`。2026-11-28)。
   - 理由: 記録の直後に送ると、旧版がまだ子の起動の途中(`Popen`の中。子は起動済みで、`communicate`に入る前)にいることがある。そこで届いたSIGINTは、旧版の子を止めずに残す。Rustは残さない。
   - 記録の直後に送る版をCPUに負荷をかけて流したところ、群`sigint`の20回のうち8回で、旧版だけ子が残った(2026-11-27の実測。比較器の注にある)。
   - 22:31の決定(SIGINTで比べる欄)と06:58の決定(順序を決めた流し方では全部を比べる)の範囲とした。起動の途中に届く競り合いは比べない。
4. 子の起動の失敗と「停止:」の書き込みの失敗が重なる件を比べるための、親だけに効く書き込みの差し込みを、比較器の部品として認めた(2026-11-28)。置き場は`r4j_probe.c`の中である(下の「比較器の部品」)。
5. 群`json-depth`の`update`と`create`の、「停止:」の書き込みを失敗させる5件(`trace-delimiter`)も、親だけに効く差し込みに替える(2026-11-28)。単位5で替えた11件と同じ揺れの原因である。

#### Issue #498の本文の誤り

Issue #498の本文(承認済みの設計)は変えず、この節で直す。

- 「維持する動作」の2にある「`__main__`の型は`IssueError`・`ExecutionError`のように接頭辞なし」は誤りである。
- 本家3.10.11の`print_exception`は、`builtins`のほかの型にモジュールの名前を付ける。旧版を`python3 issue-body.py`で起動すると、`__main__.IssueError`・`__main__.ExecutionError`と出る。
- Rustは旧版の実測に合わせて、この名前で出す(`issue_body/errors.rs`の`ISSUE_ERROR`・`EXECUTION_ERROR`)。単位2の実装で見つけた。
- 出るのは、`main`が捕まえた例外の後に別の例外が起きたときの呼出履歴である(例: 「停止:」の書き込みが失敗したとき)。

#### 呼出履歴の段を推測で置いた所(R4J)

次の経路は、旧版と同じ失敗を比較の件で起こせないので、旧版の実測ではなく推測で段を置いた。どれも決定で比べない経路か、比較の件で届かない経路である。
段の行番号は本家3.10.11の`subprocess.py`のものである。置いた所は`issue_body/subprocess.rs`である。

| 経路 | 置いた段 | 比べない根拠 |
|---|---|---|
| `/dev/null`を開く失敗 | 503(`run`)・971(`__init__`)・1796(`_execute_child`の`fork_exec`)。旧版の`_get_handles`の段とは違いうる | 2026-11-12 00:42の決定(資源の上限の件は比べない) |
| パイプを作る失敗・`fork`の失敗 | 上と同じ3段 | 2026-11-12 00:42の決定 |
| 子の出力の読み取りと回収の失敗 | 505(`run`の`communicate`)・1154(`communicate`) | 決定の出典は無い。起きる経路を比較の件で作れない(コードの注) |
| 子を待つ間のSIGINT | 505・1154 | 2026-11-11 22:31の決定(呼出履歴は最初と最後の行だけを比べる) |
| 子を起動する前に届いていたSIGINT | 503だけ(子を起動しない) | 2026-11-11 22:31の決定 |

- 後の変更で推測の段を足すときは、この表に足す。

#### 比較器の部品(Issue #498の「変更箇所と時点」への補足)

Issue #498の「変更箇所と時点」の比較器の行(`check_r4j.py`・`test_r4j.py`・`r4j_probe.c`)の中身を補う。

- `r4j_probe.c`は、1つの実行物が、置かれた名前で3つの役を兼ねる。
  - 起動の道具: 標準入出力の向き・fd 3・資源の上限・信号の扱いとmaskを決めた状態にしてから、試す処理を起動する。設定は`--pid-file`・`--stdin`・`--stdout`・`--stderr`・`--fd3`・`--rlimit-fsize`・`--signal`・`--block`・`--setenv`・`--rmdir-cwd`・`--rawenv`。
  - 記録の道具(gh・git・sshの名前で置く): 呼ばれた子の状態(argv・作業ディレクトリ・環境の各項目・fd・信号のmaskと無視する信号・umask・`RLIMIT_FSIZE`・標準入力)を記録してから、偽物の本体を起動する。
  - 検査対象を起動し直す役(名前が`fixture-`で始まる。比較器の自己検査だけが使う)。
- `--rlimit-fsize <数>`は、柔らかい上限だけを変え、固い上限は受け継いだままにする(単位4)。記録の道具は、元の値を記録してから、自分の柔らかい上限を固い上限まで上げて、記録を書く。上限で記録の書き込みが止まらないようにするためである。
- 検査の入口の引数`--issue-body-frames`は、呼出履歴の段の表(`frames::ALL`。220行)をJSONで出す。比較器は、比較の初めに、各行の字面と関数名が旧版3本と本家3.10.11の標準ライブラリのその行に合うことを確かめる。
- 比較器の引数`--write-values-fixture`は、手元で使う物である。`R4J_PYTHON`で、単体検査の固定期待`native/fixtures/r4j/values.json`を作り直して書く。CIでは使わない(比較器は、毎回作り直して、ファイルと同じことだけを確かめる)。
- 比較器は、件の置き場を指す`<root>`の印を、置き場の実体のパス(`os.path.realpath`)に置き換える(`with_root`。PR #564の直し)。
  - 置き換えるのは、件が与える引数(`run_side`のargv)・件が与える環境の値(`PATH`を含む)・`--rawenv`の項目の3つである。
  - 雛形のファイル(作業のフォルダの中身など)は`os.path.join`で作るので、置き換えの対象ではない。
  - Macの`/var`は`/private/var`へのリンクで、`getcwd`は実体のパスを返すためである。
  - このため、Macでリンクを含むパスを旧版とRustに渡す比較は無くなった。比べる範囲が狭くなったのであって、比べ方を緩めたのではない。
- 信号を送る前に、比較器は、送る先(起動の道具のpid)がまだ動いている自分の子かを確かめる(`running_child`)。
  - Linuxは、`os.waitid`(回収しない`WNOWAIT`)で見る。
  - MacのPythonには`os.waitid`が無い。Macでは、共通の補助`support_native.run_command`で`ps -o stat=,ppid= -p <pid>`を起動する。状態が`Z`(回収前のゾンビ)でなく、親のpidが比較器自身のときだけ真にする(PR #564の直し。Macの実機では未確認)。
  - 自己検査は、Macの枝で、自分自身のpidでは偽・動いている子では真・ゾンビでは偽・回収した後も偽になることを確かめる。
- 親だけに効く書き込みの差し込み: `r4j_probe.c`を`R4J_PARENT_SHIM`を定めて共有ライブラリとして組んだもの(`r4j_parent_shim.so`、Macは`.dylib`)。比較器が一時フォルダで`cc`で組む。
  - 動き: `write`のたびに`getpid()`を、起動の道具が書いたpidのファイル(`R4J_SHIM_PID_FILE`)の値と比べる。違えば何もせず、本物の`write`へ渡す。共有の状態を書かないので、`vfork`の子の中でも安全である。
  - `R4J_SHIM_RULES`(`fd=<番号>,prefix=<16進>,errno=<番号>`)で、そのfdへの、その字で始まる最初の1回だけを失敗させる。`R4J_SHIM_LOG`には、書き込みごとに`w`、失敗させた回に`f`の1行を足す。
  - 作った理由(単位3): R4Uの差し込み(`r4u_write_shim.c`)は、旧版のPythonが子を起動する`vfork`の子の中の書き込み(起動の失敗を親へ知らせるパイプ)にも効く。記録のfdが閉じられた子の中で止まるので、旧版だけが`SubprocessError`に変わる。
  - 使う件: 「停止:」の書き込みを失敗させる25件(群`child`の9件・`update`の5件・`create`の3件・`url`の3件・`json-depth`の5件)。比較器は、件ごとに失敗させた書き込み(`f`)がちょうど1回かを確かめ、標準エラーを全バイト比べる。差し込みが試す処理の書き込みを通すことは、比較の初めに試しの1回で確かめる(`probe_parent_shim`。Linuxで効かなければ失敗。Macでは閉じた一覧の3)。
  - 単位5で、群`update`・`create`・`url`の「停止:」の11件を、R4Uの差し込みから親だけの差し込みへ替えた。R4Uの差し込みが偽物の記録の道具にも入り、記録が混ざる揺れが出たためである。失敗させるのは、前と同じくfd 2への「停止」で始まる最初の1回である。単位6で、群`json-depth`の`update`と`create`の5件も、同じ理由で替えた(上の管理担当の判断5)。
  - 記録: 本文を gh の標準入力へ書く件で、差し込みが数える書き込みの回数(`w`)は、旧版がRustより1回多い。Linuxでは、Rustは標準入力へ、libcを通さずに書く(`rustix::io::write`)からである。Macでの回数は未確認である。比べるのは、失敗させた1回と出力だけで、`w`の数は比べない。標準入力の書き込みの故障は、設計の範囲の外である。

#### R4Jの比較の前提の外

差として認めるのではなく、比べない条件である。

- 兄弟のスクリプトが無い・壊れている旧版の配置(上の管理担当の判断1)。
- 起動の時に閉じた標準のfd(08:55)・記憶域の不足(00:28)・`RLIMIT_AS`・`RLIMIT_NOFILE`・`RLIMIT_CPU`・`RLIMIT_STACK`(00:42)。
- 決定の一覧に無い`PYTHON*`(00:28・22:31)。`PYTHONPATH`など。
- 入っていない地域設定の名前(`xx_YY.UTF-8`など。08:55)。旧版だけが`LC_CTYPE`を書き換える。比較器は旧版とRustの結果を記録だけにして、成功に数えない。作業機では5件だった(群`startup`の4件・`child`の1件。件の数は、その機械に入っている名前で変わる)。
- 子を起動する途中に届くSIGINT(22:31・06:58。上の管理担当の判断3)。
- 標準入力の書き込みの故障(上の「比較器の部品」)。

#### R4JのCIの形

- 比較は`build`と`verify-universal`に入れず、必須ジョブ`r4j`で流す(2026-11-12 12:59の決定)。
  - `build`の後に、4機種(Linux 2種類・Mac 2種類)で流す。R4Uの`r4u`と同じく、`build`の成果物を受け取らず、ジョブの中で検査用の実行物を作る。
  - 中では`python3 -B native/ci/build.py prepare`の後に、`python3 -B native/ci/build.py r4j --platform <機械>`が、Python 3.10.11を`R4J_PYTHON`に渡して`cargo test --locked -p dev-workflow-cli --test issue_body -- --r4j-compare`を流す。
  - #516の「2回のビルドのバイト列を比べて1回目だけで流す」形は、成果物を受け取るジョブの形なので当たらない。
- ジョブの上限は30分である。比較1回の上限20分(`tests/issue_body.rs`の全体の1200秒。自己検査は比較器と同時に流れ、同じ上限の中に入る)+準備とビルド約7分+余裕3分で決めた。
  - 準備とビルドの約7分は見込みである(R4Uのジョブの全体が最も長い機械で3分21秒〈run 43157591744〉の約2倍。未確認)。
  - CIの実測(機種ごとの時間・runの番号・Macの未実施の件数)は未確認である(PRのCIで確かめる)。手元のLinux x86_64では、`build.py r4j --platform linux-x86_64`が終了0で、全体2分51秒だった(ビルドを含む。2026-11-28)。
  - 収まらないときは、比較器の同時に流す数を直す。それでも収まらなければ、止まってIssueに書く(理由と実測なしに上限を上げない)。
- `distribution`は、このジョブの成功も待つ(#603)。必須であることは、マージの条件でも担う。
- `check_workflow.py`は、既存の行を書き換えない`r4j`だけの4行で、操作の名前・必須のジョブ(`REQUIRED_NATIVE_JOBS`)・上限30分・比較の前のPython 3.10.11を確かめる。`test_native_ci.py`の`R4JConnectionTests`(10件)が、その形を確かめる。
  - `REQUIRED_NATIVE_JOBS`は、main `7bc3631`を取り込んだ後に30個である。`r4j`は、`d2`・`d2-universal`の直前に置いた。並びの最後の4つは`d2`・`d2-universal`・`implement-agent`・`implement-agent-universal`である。
  - `check_workflow.py`の注は「末尾へ足す」だが、mainの`D2ConnectionTests`が並びの最後の4つを`("d2", "d2-universal", "implement-agent", "implement-agent-universal")`と確かめるので、末尾には置けない。
- ジョブ`quality`(#603の前は`build`)の`cargo test --locked`では、比較は流れない。検査の入口は`R4J の比較は流していない: `で始まる1行を出して終了0にする。この1行は、比較の合格に数えない。

#### R4Jの未確認の条件

- Macでの動き。PR #564の最初のCI(Native 46346532648)で、ジョブ`r4j`のMac 2種類(x86_64・arm64)は不合格だった。
  - 2,535件のうち、一致2,436・不一致41・未実施53・記録だけ5だった(2種類とも同じ数)。
  - 不一致の内訳は、地域設定の警告を差し込みで失敗させる群`output`の29件・群`sigint`の11件・群`origin`のUTF-8でない名前の1件である。
  - 直した後のMacの結果は未確認である(次のPRのCIで確かめる)。Macで分かったことと、まだ確かめることは次のとおりである。
  - 分かった事実: 共有ライブラリの差し込み(R4Uの差し込みと親だけの差し込み)は、2種類とも旧版とRustの書き込みに効いた(`probe_shim`・`probe_parent_shim`の行が「効く」)。
  - 分かった事実: 未実施の53件は、どれも閉じた一覧の1と2だった(`/dev/full`の52件・UTF-8でない名前の1件)。直した後の未実施の件数は未確認である。
  - Cの標準エラーの書き込み(`write_c_stderr`)は、次の3つに分けて書く。
    - 分かった事実: 上のCIで、旧版のCの標準エラー(地域設定の書き換えの警告の`fprintf`・`fputs`)は、`write`の差し替え(`DYLD_INSERT_LIBRARIES`)を通らなかった。
    - 推測: その書き込みは`__write_nocancel`を通る。RustのMacの枝も、`__write_nocancel`で書く(`issue_body.rs`の先頭の注)。
    - 未確認: Rustの新しい形(`#[cfg(target_os = "macos")]`の枝が`__write_nocancel`を宣言して呼ぶ形)がMacでリンクでき、旧版と合うか(次のPRのCIで確かめる)。手元にMacのSDKが無く、作業機ではリンクを確かめていない。
  - `select.PIPE_BUF`が512バイトであること(推測。未確認)。
- 2026-11-12 08:55の決定の3つは、R4Jの比較器に件が無い。この3つの場面で旧版とRustが合うかは未確認である。
  - 待たずに書く設定のパイプのEAGAIN: 件は0件である(比較器と`r4j_probe.c`に、待たずに書く設定のパイプを作る所が無い)。
  - Pythonの起動の途中に届いた信号と、引数の誤りの応答を書く間のSIGINT: 件は0件である。群`sigint`の11件は、どれも偽の gh・git・`ssh -G`の記録が現れた後(子を待つ間)に送る。
  - 件を作っていない理由: Issue #498の設計の件の一覧(Task 1.4〜5.2)が、この3つを求めていない。
  - 標準出力と標準エラーの書き手は、R4Uの`pyio.rs`を読み込んだ物である。R4Uの比較器は、この3つの件を流している([R4Uの08:55の当て方](#r4ucheck_linksの文書のリンク検査))。
  - ただし、R4Jの経路(`issue_body`の起動の順と呼出履歴)で同じになるかは、確かめていない。
- PR用の必須CIと、最新のmainを含む最終のSHAでの全回帰テスト(回帰テストをすべて流すこと)。どちらも未確認である(管理担当がPRの前とPRのCIで確かめる)。
- 製品の入口へつないだときの動作。製品へつなぐときは、mainの前に`capture_before_main`を呼ぶ`static`が製品の入口にも要る。08:55の決定(製品の入口を変えない)と照らし、そのときに止まって聞く(R4Uと同じ)。
  - D2(#542)で、製品の`main.rs`にS2Eの控え(`s2e_record_startup_state!`)が入った。R4Uの`capture_before_main`を呼ぶ`static`は、製品の入口にまだ無い(main `9cfa51d`と`7bc3631`を取り込んだ後の`main.rs`で確かめた)。

APIは [native/README.md](../native/README.md#issue本文の取得更新作成r4j)、比較の流し方と件数は [testing.md](testing.md#r4jの比較)、CIの入口は [native/ci/README.md](../native/ci/README.md#r4jの必須比較)に記す。


### 実装の担当の選択の保存(R4K)

[Issue #588](https://github.com/Yuki-Maeda-valour/workflow/issues/588)で、旧`implementer-choice.py`(以下、旧版。820行)と同じ結果を返す専用の部品を、開発用Rustソースへ実装した。
旧版は、利用者が選んだ実装の担当と、リポジトリの中身を外部へ渡してよいという承認を、利用者の設定に保存する補助である。
コマンドは製品の登録表にも配る実行物にも入っていない。版と`CHANGELOG.md`は変えていない。
旧版・`plugins/`の下・`scripts/test_implementer_choice.py`・製品の`main.rs`・既存の共通の部品も変えていない。

- 移した物: 旧版の3つのコマンド(`status`・`record`・`secret-set`)の全動作。`secret-set`が子として起動する2本の補助(`secret-profiles.py --cwd`と`diff-snapshot.sh --print-exclude-ere`)の動作も含む。
- 移していない物: 製品への登録・`launch.sh`・skillからの呼出しの切り替え・`secret-profiles.py`の`--ref`の形。
- 契約の正本(ほかが合わせる元)は、[external-runners.md](../plugins/dev-workflow/skills/do-task/references/external-runners.md)の§12-10である。移し方の正本は、Issue #588の本文である。ここには要点と、実装で決めたことだけを書く。
- 比較の基準にした旧版(`plugins/dev-workflow/skills/do-task/scripts/`)のSHA-256は次のとおり。
  - `implementer-choice.py`: `1d5ae653a25e7345932532c483aae2219a86518cdb2c0dc7a94159d42c2c45fb`
  - `secret-profiles.py`: `5f0b2dbb4ebbe48bbbab45745b666b29f3e76700c914efbbf598baf453b45794`
  - `diff-snapshot.sh`: `fb5cd51906780495d0af7bb87a187c4b90cd10df8fdb94712d46607f9538414e`

| 場所 | 責務 |
|---|---|
| `cli/src/commands/implementer_choice/` | 引数・判定・保存ファイル・リポジトリの鍵・機密ファイルの集合・子の起動と打ち切り。`#![forbid(unsafe_code)]` |
| `cli/examples/implementer_choice_contract.rs` | 検査専用の入口(以下、検査入口)。子の2つのモードと、検査だけの差し込みを持つ。mainの前に、R4Uの`capture_before_main`を呼ぶ`static`を置く |
| `native/ci/check_implementer_choice.py`・`test_implementer_choice.py` | 比較器(旧版とRust版の結果を比べる道具)と、その自己検査 |
| `native/ci/implementer_choice_mutations.py` | わざと壊したコピーを比較器が不合格にすることの確かめ |
| `native/ci/implementer_choice_fixtures/` | 比較の件・固定期待・起動した道具の記録係・代わりの`grep` |

`platform`と`core`には何も足していない。R4K専用の`unsafe`は、検査入口の`static`だけである。

#### R4Kの契約の要点

```mermaid
flowchart TD
  E[検査入口] --> A[引数の解析]
  A -->|status の短い形・record の選択だけ| ST[置き場と保存ファイルを読む]
  A -->|status の長い形・record の承認つき| R[git でリポジトリの鍵と最上位を調べる]
  R --> C[外部 CLI の設定の値を作る] --> ST
  ST -->|status| J[判定: external・internal・ask・verify]
  ST -->|record| W[値の確かめ 22 → 21 → 一時ファイル → fsync → 改名 → 親の fsync]
  A -->|secret-set| G[git で最上位を調べる]
  G --> P["子: 自分の実行物(argv0 = secret-profiles.py)"]
  P --> D["子: 自分の実行物(argv0 = diff-snapshot.sh)"]
  D --> L[git ls-files] --> K[grep の確かめ] --> M[grep -Eiz] --> O[件数・パス・型・値を 1 行で出す]
```

| 区分 | 要点 |
|---|---|
| 終了値 | 0・2(使い方の誤り)・20(調べられない・使えない)・21(承認の組の値が違う)・22(保存ファイルの値が違う)。ほかに、信号での終わり・120(終わりの書き出しの失敗)・1(捕まえない例外) |
| 出力 | 標準出力は1行のJSONだけである(`--help`を除く)。0以外では空にする。標準エラーは理由の1行である。`status`は、保存ファイルを使えない理由も標準エラーに書く |
| 確かめの順 | 使い方の誤り(2)→ リポジトリの鍵など(20)→ 置き場と保存ファイル(20)→ 保存ファイルの値(22)→ 組の値(21)。`save`(保存の処理)に入る前の失敗では、何も作らない |
| 保存ファイル | 鍵の順・字下げ・末尾の改行まで、旧版と1バイトも違わない。片方が書いたファイルを、もう片方が読める。読んだ承認の鍵の順は、そのまま書き直す |
| 上限 | 保存ファイル1 MiB・1つの鍵の承認8件・鍵64個・設定の項目2,000個・設定の中身16 MiB・`--launch` 4,096バイト |
| `save`の失敗 | 作ったフォルダは残る。改名の後の親の`fsync`が失敗すると、終了20でも、保存ファイルは新しい中身になる。どちらも旧版どおりである |
| 子の環境 | 継いだGitの対象の指定と設定の注入を外す。`GIT_NO_LAZY_FETCH=1`・`GIT_OPTIONAL_LOCKS=0`・`GIT_TERMINAL_PROMPT=0`を足す |
| 子の待ち | 新しいセッションで起動し、60秒でプロセスグループごと止める。期限は、標準出力の終わりと、直接の子の終わりの両方にかける。型の子の中のgitだけは、10秒で直接の子を止める |

#### 安全の性質(R4K)

次の7つは、旧版より弱めない。

1. `decision`を、旧版が`ask`か`internal`にする入力で`external`にしない。
2. 承認の組のどれか1つでも変わったら聞き直す。組は、リポジトリの鍵と`repo_id`・ランナー(外部のAIのコマンド)・起動の1行・機密ファイルの集合・ランナーの設定である。
3. `secret-set`が、求められないときに、空や短い集合を成功として出さない。
4. 保存ファイルと置き場の検査を、1つも落とさない。検査は、持ち主・権限・symlink・大きさ・壊れたJSON・`/tmp`と`$TMPDIR`とリポジトリの中の禁止である。
5. `record`は、値の不一致(21・22)を見つけたら保存しない。`save`に入る前なら、フォルダも作らない。途中で止まっても、保存ファイルは古い中身か新しい中身のどちらかになる。
6. 出力の改行(CR・LF)を`\r`・`\n`の字にし、表示の行を偽れないようにする。JSONはASCIIだけで出す。
7. 終わらせる信号を、回収した番号へ送らない。`killpg`と`kill`は、直接の子を回収する前だけに送る。

- 1と2のために、`external`を作る所は`judge`の1か所だけにした。組の全部が一致した承認が残ったときだけ通る。
- 7のために、まだ回収していない子の番号を、複製できない型`Unreaped`に持たせた。回収する関数がこの値を受け取って手放すので、回収した後に信号を送るコードは書けない。

#### 子を別のプロセスにした理由(R4K)

Rustは、旧版が起動するPythonとbashの代わりに、自分の実行物を子として起動する。
子の`argv[0]`は`secret-profiles.py`か`diff-snapshot.sh`にする。`PATH`は探さない。R4C・R4Nと同じ形である。

- `secret-profiles.py`: 同じプロセスの中で呼ぶと、YAMLの読み取りが長引いても60秒で止められない。異常終了も親まで止める。子にすれば、どちらも終了20になる。
- `diff-snapshot.sh`: S3Dの入口は、正規表現を標準出力へ直接書く。中で呼ぶには、S3Dの部品の公開の範囲を変える必要がある。中の`grep`には時間の上限も無い。子にすれば、S3Dを1行も変えずに60秒で止められる。
- `git`と`grep`は、旧版と同じ引数・環境・入出力で起動する。同じ結果をRustの中で作れないためである。
- 自分のパスは、起動した直後にR4Cの`own_executable_path`で決める。決められなければ、`secret-set`は終了20にする。

#### 旧版より強めた所(R4K)

`SIGCHLD`(子の終了の知らせ)を無視した状態で起動されたとき:

- 旧版は、Linuxのこの状態では子の終了値を受け取れず、失敗した子も0とみなす。`git ls-files`が失敗しても、0件の集合を成功として出す(設計のレビューで実測)。安全の性質の3に反する。
  - Macのカーネルは、`SIGCHLD`を無視した親の子を自動で回収しない。旧版も本当の終了値を読むので、差が無い(IntelとAppleのMacの実機で、`git`が失敗する件を確かめた)。
- Rustは、入口と2つの子のモードの最初で、`SIGCHLD`を既定の扱いへ戻す。戻せなければ終了20にする。
- 子の終了値を受け取れなかったときも、0とみなさず終了20にする。

`grep`の確かめ:

- 旧版は、bash 4.0以上が無い機械では終了20で止まる。Rustはbashを使わないので、その先の`grep -Eiz`まで進む。
- `-z`を「NUL区切り」と読まない`grep`では、一覧の全体が1行に見え、当たりが無いことになりうる。確かめが無いと、0件の集合を成功として出す。安全の性質の3に反する。
- そこで、一覧を渡す前に、`x`・`.env`・`y`をNULで区切った入力で1回確かめる。正規表現・引数・環境は本番と同じである。既定の型`.env`がいつも入っているので、`.env`は必ず当たる。
- 合格の条件は次の全部である。1つでも欠ければ、終了20で止める。
  - 終了値が0で、出力がNULで終わる。
  - NULで分けた項目が、どれも入力の物で、入力の順に並ぶ。`x`と`y`は、利用者の型に当たることがあるので、出てもよい。
  - `.env`がちょうど1個ある。
- 一覧が空のときは、旧版と同じく`grep`を1回も起動しない。
- `grep`の起動は旧版より1回増える。出力・終了値・ファイルは変わらない。

#### R4Kで認めた差

次の表に無い差は認めない。どの行でも、旧版が`external`でないのにRustが`external`になることは無い。

| 差 | 旧版 | Rust | 検査が緩まない理由 |
|---|---|---|---|
| Python・PyYAML・bashが無い・古い・壊れている機械(#400のD5・2026-11-11 23:19) | 終了20 | ふつうの機械と同じ結果 | 正しい集合を出しても、同じ集合を人が承認していなければ`external`にならない |
| リンクの連鎖の深さの境目 | 短い形の`status`で989段まで成功し、990段から終了20 | 991段まで成功し、992段から終了20 | Rustが旧版より先に止まる段は無い。間の段では正しく解決し、その後の置き場の検査は同じである |
| `-z`をNUL区切りと読まない`grep`と、bash 3.2の機械 | bashの版で終了20 | `grep`の確かめで終了20 | 違うのは標準エラーの文だけである |
| `-z`をNUL区切りと読まない`grep`と、bash 4.0以上の機械(2026-11-11 23:19) | 0件・終了0を出しうる | 終了20 | Rustの方が厳しい |
| `SIGCHLD`を無視した起動で、子が失敗したとき | 失敗を成功とみなし、壊れた結果を出しうる | 終了20 | Rustの方が厳しい。Linuxだけの差である。Macでは旧版も本当の終了値を読むので、差が無い |
| `SIGCHLD`を無視した起動で、機密の当たりが0件のとき | `grep`の終了値1を0と読み違え、終了20 | 0件・終了0 | 本当の終了値で決める。普通の起動の旧版と同じ結果である。この差の原因も、Linuxだけにある |
| `SIGCHLD`を無視した起動で、子が受け継ぐ`SIGCHLD`の扱い | 無視 | 既定 | 子の普通の動きに戻る |
| 正規表現を作る子の中の`grep -Eqz`・`-Eiqz`の`SHLVL`(旧版を動かすbashが5.2.21でないときだけ。2026-11-12 00:35) | bashの版で変わる(5.1.16では0) | 5.2.21と同じ値(5.1.16の機械では1) | 違うのは、中の`grep`へ渡る値だけである。終了値・出力・ファイルは一致を求める。基準と違う版の機械では、全件の比較を不合格にする |
| 正規表現を作る子の中の`grep -Eqz`・`-Eiqz`のfd 2の種類(2026-12-27) | `/dev/null` | パイプ | 違うのは、捨てる文の行き先だけである(下の1つ目) |
| 標準入力を読まずに終わる偽物の`grep -Eiqz`が、短い文を出し、終了値1・2で終わるとき(2件。2026-12-27) | 毎回同じ結果 | 旧版と同じか、終了20。流すたびに変わる | 違うときは、集合を出さずに止まる(下の2つ目) |
| 標準入力を読まずに終わる偽物の`grep -Eiqz`が、終了値0で終わるとき(短い文と1 MiBの2件。2026-12-27) | 流すたびに変わる。短い文では、40回に1回、一覧を成功として出した | 毎回、終了20。40回とも止まった | Rustは、集合を出さずに止まる側だけになる(下の3つ目) |

最後の3行は、設計の後に比較で見つかり、全体の管理担当が2026-12-27の一連の決定で、条件つきで認めた。
fd 2の行と終了値1・2の行の原因は、S3D(#472)の共通の部品にある。部品は変えていない。終了値0の行は、旧版の側も流すたびに変わる。

正規表現を作る子の中の`grep`のfd 2:

- 原因: S3Dの部品は、中の`grep`の標準エラーを自分で受け取る作りである。
- 比較から外すのは、この2つの形の`grep`の、fd 2の種類だけである。旧版が`/dev/null`、Rustがパイプであることは、毎回確かめる。fd 0・1とほかのfd・引数・環境・作業フォルダ・起動の回数と順は、完全な一致を求める(環境の例外は、次の`SHLVL`だけである)。`git`や本番の`grep -Eiz`には広げない。
- 中の`grep`の環境の`SHLVL`(bashの入れ子の深さ)の値は、旧版を動かすbashが基準の版(5.2.21)でないときだけ、比較から外す(2026-11-12 00:35の決定)。S3Dの部品は5.2.21に合わせてある。bash 5.1.16では、旧版が0、Rustが1になる。5.2.21では完全な一致を求める。`_`・`PWD`・`OLDPWD`は、どの版でも比べる。
  - 基準と違う版のLinuxでは、ほかに違いが無くても、全件の比較を不合格にする。成功やskipにしない。合格はbash 5.2.21の機械(CIのUbuntu 24.04か、その容器)で取る。
- `grep`が標準エラーに文を出す場合は、偽物の`grep`の24件で確かめる。組は、2つの形 × 標準入力を読むか読まないか × 短い文か1 MiB × 終了値0・1・2である。1 MiBは、パイプの容量を超える量である。
- 24件を、負荷8本の下で40回ずつ流した(2026-12-27)。止まったままになる件は無かった。下の2件と2件のほかの20件は、旧版との完全な一致を求める。

標準入力を読まずに終わる偽物の`grep -Eiqz`(終了値1・2):

- 当たるのは、名前を固定した2件だけである(短い文・終了値1・2)。旧版は毎回同じで、Rustだけが流すたびに変わる。
- 許す形は次の2つだけである。
  - 旧版と全部同じ。
  - 終了20・標準出力が空・標準エラーが決まった1行(`diff-snapshot.sh の終了コード -13`)と完全に一致・ファイルの変化なし。最後の起動が`grep -Eiqz`である。旧版を流すLinuxでは、落ちるまでの起動が旧版の始めの部分と同じことも確かめる。Macは旧版の`secret-set`を流さないので、最後の起動の形だけを確かめる。
- 原因: S3Dの部品は、`SIGPIPE`(読み手のいないパイプへ書いたときの信号)を既定の扱いへ戻してから、`grep`へ書く(`platform/src/diff_snapshot/signals.rs`)。`grep`が先に終わると、書いた側の子が信号で終わる。

標準入力を読まずに終わる偽物の`grep -Eiqz`(終了値0):

- 当たるのは、名前を固定した2件だけである(短い文と1 MiB)。
- 原因: 旧版は、途中の失敗も失敗とみなす設定(`pipefail`)で、`printf`の出力を`grep`へ渡す。`grep`が読まずに終わると`printf`が失敗し、「当たり」が「外れ」に変わることがある。
- 旧版は毎回流す。終了値が20か0のほかなら、不合格にする。
- Rustは毎回、終了20・標準出力が空・標準エラーが決まった1行・ファイルの変化なしを求める。fd 2の種類と2つの子の起動も確かめる。
- 起動の1回ずつは、`git`も含めて旧版と比べない。旧版の起動の回数と順が、流すたびに変わるためである。中の`grep`の起動の回数は、次のとおり確かめる。

| 標準エラーの終了コード | 当たる件 | 中の`grep`の起動の回数 |
|---|---|---|
| 2 | 2件とも | 6回ちょうど(型の確かめの1回と、固定の5つのパス) |
| -13 | 短い文の件だけ | 2〜6回で、最後が`grep -Eiqz`。どのパスの書き込みで落ちるかで変わる |

- 短い文の件をRustだけで600回流した分布は、[testing.md](testing.md#本物のgrepの測定r4k)にある。600回とも終了20で、標準出力は空だった。

本物の`grep`での測定:

- 本物の`grep`では起きないことを測った(GNU grep 3.7・Linux・2026-12-27)。`-q`は当たった時点で終わるので、そこを確かめるためである。
  - 当たる・当たらない × 最短・最長のパスの4組を、負荷8本の下で200回ずつ、2度流した。計1,600回で、`-13`は0回だった。
  - 比べるために同じ負荷で流した偽物では、200回中5回と3回出た。
  - 中の`grep`へ渡るパスは、コードに固定された5つだけである。最も長い物は10バイトの`src/app.ts`である。
- Macの標準の`grep`(BSD grep 2.6.0-FreeBSD)でも、同じ4組を200回ずつ流した。Intelで3度(計2,400回。2026-12-27)、Appleで1度(計800回。2026-12-28)で、`-13`はどちらも0回だった。
  - 同じ負荷の偽物では、200回中、Intelで22回・11回・15回、Appleで15回出た。
  - 今後の測定で1回でも`-13`が出たら認めず、部品を先に直すかを質問する。
- S3Dの共通の部品の書き込みを直すことは、#588の「残り」の候補である。

#### R4Kで当てた決定

出典は#400の「全コマンド共通の決定」のコメントである。当て方の全文は、Issue #588の「旧版との差と、決定の当て方」にある。

| 決定 | R4Kでの当て方 |
|---|---|
| D5・11-11 23:19 | Python・PyYAML・bash・補助のスクリプトを使わない。旧版だけが止まる機械の差を、群`tools`の個別の期待で確かめる |
| 11-11 17:45 | 起動の失敗の`Current thread`の値は、位置と形だけを比べる |
| 11-11 17:58・21:35・22:26・22:38 | 呼出履歴(失敗した所までの関数の並び)のパスは固定名、標準ライブラリの行番号は3.10.11の値にする |
| 11-11 22:24 | 引数・環境変数・パス・出力をUTF-8と`surrogateescape`に固定する |
| 11-11 22:31 | `PYTHONUNBUFFERED`と`PYTHONINTMAXSTRDIGITS`は再現する。`SIGINT`は最初と最後の行を、`SIGTERM`は全バイトを比べる。bashの起動を変える環境変数は再現しない |
| 11-12 00:28 | 書き込みの失敗は旧版に合わせる。`PYTHONOPTIMIZE`と不正な`PYTHONHASHSEED`は再現する。`PYTHONOPTIMIZE`が2以上なら、旧版と同じく、どのコマンドも`AttributeError`の呼出履歴と終了1で止まる |
| 11-12 00:35 | 中間の値の書き込みの故障は再現しない。正規表現を作る子の中の`grep`の`SHLVL`は、bash 5.2.21を基準にする。比較器は版を確かめ、違う版のLinuxでは全件の比較を不合格にする |
| 11-12 00:42 | `RLIMIT_AS`などの資源の上限は比べない(下の「比較の前提の外」) |
| 11-12 02:41 | Macの`__CF_USER_TEXT_ENCODING`を、子の環境の比較から外す |
| 11-12 06:58 | 競り合いの件は、途中で止める差し込みで順序を決めて比べる。`approved_at`は、差し込みで同じ時刻を与える。時刻を与えない件では、形と、始めから終わりの間にあることを見る |
| 11-12 08:55 | 閉じたfd 0〜2は、`/dev/null`を渡した旧版と一致させる。`LC_CTYPE`の書き換えと警告は、環境変数だけで決まる場合を再現する |
| 11-12 09:58・14:24 | bashが読む変数の効果は再現しない。子の環境に旧スクリプトの内部の変数は無いので、14:24は当たらない |
| 11-12 12:59 | 比較は必須のジョブで流す |
| 2026-12-27の一連の決定(R4Kに限る) | 正規表現を作る子の中の`grep`のfd 2の種類と、標準入力を読まずに終わる偽物の`grep -Eiqz`の4件(終了値1・2の短い文の2件と、終了値0の2件)を、条件つきで認める。本物の`grep`で違いが出たときと、Rustが一覧を成功として出したときは、認めずに質問する |

比較の前提の外(比べない条件)は、次のとおりである。

- `RLIMIT_AS`などの資源の上限と、スタックの上限を絞った起動。
  - 設定のフォルダ`.codex`は再帰で歩く。スタックの上限を1 MiBに絞ると、約2,000段の深さでRustが異常終了する。出力は無い。通常の8 MiBでは、旧版と同じ結果である。
  - JSONの深い入れ子も、512 KiB以下に絞ると同じく異常終了する。
  - 異常終了では標準出力が空なので、`external`や機密ファイルの集合を成功として出すことは無い。
- 旧版が子を起動している途中に届く`SIGINT`。比較器は、子の道具が動き始めた印から0.5秒待って送る。
- 同時に2つの`record`が動いたときの排他。旧版と同じく、後から書いた方が残る(§12-10-3)。

#### R4KのCIの形

- `r4k`は`build`の後に4機種で、`r4k-universal`は`combine`の後にMacの2機種で流す。どちらも必須である。上限はどちらも15分である。
- `build`に足したのは、検査入口のビルドと単体検査だけである。#603 の後は、単体検査は`quality`が流す。`verify-universal`には足していない。
- 検査入口は配布物に入れない。`distribution`は、2つの検査の成功も待つ(#603)。
- Linuxの機種には、bash 5.2.21が要る(Ubuntu 24.04の版)。違う版なら、比較器が不合格にする。
- Macでは、`secret-set`を固定期待と比べる。差を認めた件でも、置き場が流す前と同じことと、残った道具が旧版の数以下であることを求める。

#### 製品へつなぐときの注意(R4K)

- 入口は、`implementer_choice::run`(差し込みは`NoHooks`)と、型の子の`helper::run`と、正規表現の子のS3Dの`diff_snapshot::main_entry`の3つである。
- 製品の`main`の最初に、`argv[0]`が`secret-profiles.py`か`diff-snapshot.sh`に完全に一致するときだけ、子の入口へ入る分かれ道が要る。無いと、`secret-set`が正しく動かない。
- 正規表現の子は、`diff_snapshot::main_entry`の前に`reset_child_signal`を呼び、`SIGCHLD`を既定へ戻す。`run`と`helper::run`は、自分の最初で戻す。
- mainの前に`capture_before_main`を呼ぶ`static`も要る。無いと、`run`は何も書かずにpanicする。08:55の決定(製品の入口を変えない)と合うかを、つなぐときに確かめる。
- 差し込みの環境変数の名前は、検査入口だけが持つ。製品へ持ち込まない。

#### R4Kの未確認の条件

- CIの本番の2つのジョブ(`r4k`・`r4k-universal`)の結果と時間。
- 署名後のMac共通の実行物での比較。その機種だけのビルド(署名なし)では、IntelとAppleのどちらも全件が合格した。
- 最新のmainを含む最終のSHAでの全回帰テスト(回帰テストをすべて流すこと)。
- 製品の入口へつないだときの動作。

APIは [native/README.md](../native/README.md#実装の担当の選択の保存r4k)、比較の流し方と件数は [testing.md](testing.md#r4kの比較)、CIの入口は [native/ci/README.md](../native/ci/README.md#r4kの必須比較と検査用実行物)に記す。

### R4Q(品質の実行の子の監督)

[Issue #494](https://github.com/Yuki-Maeda-valour/workflow/issues/494)で、旧版 `plugins/dev-workflow/skills/ship-task/scripts/check-process.py`(337行)と `loop-supervisor.py`(152行)と同じ結果を返す専用の部品を、開発用Rustソースへ実装した。
2本は、品質コマンド(書式・型・テストなどの検査のコマンド)の子を監督し、子孫を最後まで止めて回収する。
製品CLIの登録表(`native/crates/cli/src/commands/mod.rs`)・help・配布・既存の呼び出し元(`review-guard.py`・`loop.sh`)へは未接続であり、未配布である。D2(#542)が広げた配る実行物にも入っていない。
旧版・`plugins/` の下のテスト・版・`CHANGELOG.md` は変えていない。

- 保証の範囲は広げない。
  - Linux: 監督が所有する子孫(subreaper の下へ来たもの)だけを回収する。同じ利用者の権限で監督を攻撃する場合の隔離ではない。
  - Linux 以外(Mac): 元のプロセスグループだけを回収する。子孫が setsid(新しいセッションを作って群を抜けること)で群を抜けた場合は保証しない(`original-process-group-only`)。
  - Rust にしたことで、この範囲が広がったとは書かない。
- 内部の CLI・結果の記録・回収の失敗の終了値97・親による記録の照合は、旧版と相互に使える形で保つ。旧版の親が Rust の監督を、Rust の親が旧版の監督を使える。
- 契約の正本は Issue #494 の本文(維持する動作・比べ方の決まり)である。ここには要点だけを書く。

#### 部品の置き場

| 場所 | 受け持ち |
|---|---|
| `platform/src/r4q_process.rs` | OS の部品(subreaper・親の死の通知・pidfd・`waitpid`・プロセスグループへの信号・信号の処理の置き方・子の起動) |
| `cli/src/commands/r4q_python/` | Python の再現の純粋な部品(argparse・数値・JSON・文の形) |
| `cli/src/commands/loop_supervisor/` | loop-supervisor の CLI と `supervise` |
| `cli/src/commands/check_process/` | check-process の監督(anchor と linux worker)と、親の `run_command` |
| `cli/tests/r4q.rs`・`cli/tests/r4q_units.rs` | 検査用の実行物と、固定期待・差し替えの単体テスト |

- 製品の実行物には入らない。検査用の実行物だけが読み込む。
- `native/Cargo.toml`・`native/Cargo.lock`・`platform/Cargo.toml`・`main.rs`・`commands/mod.rs`・help は変えていない。外部の crate と `rustix` の機能は足していない。
- OS の呼び出しは platform の `r4q_process.rs` に置き、既存の `libc` の crate で書く。`pidfd_open` と `pidfd_send_signal` は `libc::syscall` で呼ぶ。ほかの crate は `forbid(unsafe_code)` を保つ。

#### C0c との関係

- C0c の `run_child` と `DirectChild` は、子の3本の標準入出力を必ずパイプにし、回収は std の `Child::try_wait` だけである。旧版は出力をファイルへ直接書かせ、`waitpid(-1)` で子孫を回収するので、R4Q の子の起動と回収に `run_child` は使えない。
- そこで次のように読んだ(R4Q の管理担当が決めた読み方)。
  - C0c のコードと契約は変えない。
  - 回収した子の終わり方は、C0c の公開の型 `core::process::ChildStatus` で持つ。旧版の returncode(数値か、負の信号の番号)へは、この型から変える。
  - C0c が後続へ残した範囲(子孫・プロセスグループ・親の信号の捕捉・親の死)を、R4Q が受け持つ。
  - 「回収済みの子へ信号を送らない」と「回収を確かめるまで成功にしない」は、C0c と同じ形で守る。
  - 「最初の原因を後始末の結果で置き換えない」は当てない。旧版の POSIX の方式は、後始末の誤りで最初の誤りを置き換えるので、旧版に合わせる。
- この読み方は、全体の管理担当の依頼(C0c の部品を土台にする)より狭い。R4Q の完了の報告で、全体の管理担当へ知らせる。

#### 旧版と同じにする動作(要点)

- loop-supervisor の CLI
  - 引数の全体が `--check` 1個のときだけ、確かめだけをする。成功は出力なしの終了0。失敗は `子プロセスの監督に必要な Linux subreaper・pidfd を使えない` と終了97。
  - ほかは argparse(Python 3.10.11)と同じ読み方で、誤りの文・終了2・`-h` の出力も旧版と同じにする。
  - 97の文は `子プロセスの回収を確認できない: ` に Python の `str(exc)` と同じ文を続ける。
  - 記録のファイルを最初に `O_EXCL` で作り、最後に1回の write と fsync で書く。
- supervise(Linux)
  - subreaper(親を失った孫を自分の下へ引き取る設定)と、親が死んだときに届く信号の設定を置く。コマンドを新しいセッションで起動し、所有する子孫へ pidfd(プロセスを番号ではなく参照で指す仕組み)で信号を送る。
  - 主の待ちは0.02秒刻み。片付けは TERM を約20ミリ秒ごとに送り直し、猶予(grace)の後に KILL を送る。
  - 監督は1本のスレッドで動かす(`waitpid(-1)` と親の死の通知の前提)。
- check-process の監督
  - `--linux` は記録のファイルを先に作って supervise を使う。起動の失敗は returncode 127 の記録にする。
  - anchor(群が消えないように最後まで残しておく親のプロセス)は、コマンドを起動して待ち、通知の行を1回の write で書いた後、KILL でだけ終わる。
- 親の `run_command`
  - 返す辞書の鍵・順・型・値を旧版と同じにする。誤りは、回収を確かめられない(`RecoveryError`)・停止の信号を受けた(`Interrupted`)・包まずに外へ出る例外の3つに分ける。
  - 記録の照合の順と条件(通常ファイル・4096バイト以下・`nonce`・`clean`・型)と、`linux_command` の判定の順を同じにする。
  - Linux の方式は pidfd で信号を送り、pidfd が無いときに POSIX の方式へ切り替えない。POSIX の方式は、最後の KILL まで anchor を回収しない。
- 子の起動は、std の `Command` を使わず、platform の部品が旧 `subprocess.Popen` と同じ結果にする(信号の mask の受け継ぎ・SIGPIPE と SIGXFSZ を既定へ・0〜2のほかの fd を閉じる・PATH の候補へ順に試す・環境の並び)。std の `Command` は、信号の mask を空にし、SIGCHLD を無視で受け継いだときに起動の失敗で panic するため使えない。
- 停止の信号(TERM・INT・HUP)の扱い(比較で見つけて、Rust を旧版に合わせた)
  - 同時に届いた信号は、旧版の Python と同じく、信号の処理では印だけを立て、後で小さい番号から順に扱う。
  - 信号の処理は代わりのスタックを使わない(`SA_ONSTACK` を付けない)。付けると、3つの信号が入れ子になったときに、Rust の主のスレッドの小さな代わりのスタックを越えて落ちた。
- Python の起動の再現(Rust の監督の側): SIGPIPE と SIGXFSZ の無視・C の地域設定のときの `LC_CTYPE=C.UTF-8`・`PYTHONINTMAXSTRDIGITS`・`PYTHONUNBUFFERED`・`PYTHONOPTIMIZE`・不正な `PYTHONHASHSEED` の起動の失敗。

#### 旧版の不具合に当たる動きも合わせる

- SIGCHLD を無視の設定で受け継いで起動したとき、旧版は次の動きになる(本家 3.10.11 で実測した)。Rust も同じ動きにする。
  - loop-supervisor と check-process の `--linux`: 子が自動で回収されるので、期限まで待った後に `KeyError: <品質コマンドの pid>` の呼出履歴を出して終了1になる。記録は0バイトで残る。
  - anchor と親の `Popen.wait`・`poll`: 回収する子が無い(ECHILD)ときに returncode 0 とする。このため POSIX の方式では、`sh -c 'exit 3'` が returncode 0 と報告される。
  - Mac では、同じ起動で POSIX の方式が 3 を返した。確かめたのは、PR #552 の1回目の PR 用の CI(Native の run 45962269782)の macos-x86_64 の1回だけである(旧版どうしの組が 3 で、Rust の3つの組も同じ結果だった)。macos-arm64 は、監督の argv の頭の不一致で先に落ちたので未確認で、PR 用の CI で確かめる。
    - anchor の `wait` が品質コマンドの終了値を受け取ったと推測される(未確認)。exec の後に SIGCHLD の無視が残るかは、POSIX では決まっていない。
    - 比較の固定期待は OS ごとに持つ。
- 旧版が失敗を成功と報告するのは、安全の性質を弱める不具合である。決定の一覧に、この差を認める決定は無い。09:58 の決定(環境の設定で崩れる動きを再現しない)は bash の環境変数だけが対象なので、広げない。
- 直すなら、旧版と Rust を一緒に直す別のタスクにする。R4Q の完了の報告で、後続の候補として管理担当へ渡す。

#### 後で使う側と API の境目

| 使う側 | 使う部品 | R4Q で作らないもの |
|---|---|---|
| R4V(review-guard) | `check_process::run_command`・`StopSignals`・3つの誤りの型(`RunError`)・Python の int と float を表す値(`PyNumber`)。旧版の review-guard と同じ結果にするには、`caller_frames` を3、`recursion_limit` に呼出元の再帰の上限を渡す | review-guard の本体 |
| 段階5(loop.sh) | loop-supervisor の CLI(`--check` と監督)・`supervise`・記録の書き方・platform の pidfd と `/proc/<pid>/stat` の (ppid, starttime) の読み方 | loop.sh の `supervisor-control`(監督の照合と停止)と `supervisor-result`(記録の照合)の Rust 版 |

- `run_command` は、長く生きるスレッド(ふつうは main のスレッド)から呼ぶ。親の死の通知は、監督を起動したスレッドが終わると届くため。
- `waitpid(-1)` を使う監督は、ほかの回収処理(SIGCHLD の自動の回収・別のスレッドの wait)と同じプロセスで動かさない。
- API の型と関数の形は [native/README.md](../native/README.md#r4q品質の実行の子の監督) にある。

#### 全コマンド共通の決定の当て方(R4Q)

決定の一覧は R4U の節([上](#r4ucheck_linksの文書のリンク検査))の表と同じで、R4Q は次のとおりに当てる(時刻は決定の時刻)。

- 17:45・17:58・21:35: 起動の失敗の診断の `Current thread` の値は、位置と形式だけを確かめる。呼出履歴の旧スクリプトのパスと、usage・help・誤りの prog は、固定名 `check-process.py`・`loop-supervisor.py` にする。`TimeoutExpired` の文の監督の argv は `['python3', '-B', 'check-process.py', '--linux', …]` の形にする。利用者が渡したパス(記録・出力のファイル・作業フォルダ)は固定名にしない。
- 22:24・22:26・22:38: argv の解釈と出力は UTF-8 と surrogateescape に固定する。argparse の書き出しの失敗の呼出履歴には標準ライブラリの行が出るので、比較に使う Python は本家 3.10.11 と同じ中身にする(下の「比較」)。途中で切れる出力は、固定名にしてから同じバイト数で切る。
- 22:31・06:58: 旧 Python の実行環境の変数のうち、`PYTHONUNBUFFERED` と `PYTHONINTMAXSTRDIGITS` は再現し、ほか(`PYTHONPATH` など)は再現せず比較器が環境から外す。実行ごとに変わる値(親が作る `nonce`・pid・pgid・sid・TERM を送り直す回数)は、形と関係を確かめてから伏せて比べる。POSIX の方式の grace=0 の時間切れで品質コマンドが受けた TERM の数は、TERM の直後に KILL が来るので順序を決めない競り合いで決まる。一致を求めず、両方とも旧版の取りうる範囲の 0 か 1 であることを確かめて、両方の数を記録する(06:58。Linux の方式の grace=0 は TERM を送らないので、0 回をそのまま比べる)。POSIX の方式で grace=0 のときに TERM を送らない誤りは、実プロセスでは見分けられないので、差し替えの比較の `inj-rc-posix-timeout-grace0`(`killpg(TERM)`・`sleep(0)`・`killpg(KILL)` の呼出しの並び)と、`r4q_units.rs` の否定の検査で見つける。
- 23:19: Rust は品質コマンドのほかに何も起動しない。親は、渡された監督を起動する。
- 00:28・00:35・00:42: 記録の write の EFBIG と途中までの書き込みは、`RLIMIT_FSIZE` の実プロセスのケースで全部を比べる。ENOSPC と EIO は、OS の操作を差し替えた単体の比較で当てる。処理系の資源の上限は比較の前提の外。
- 02:41: Mac の旧 Python が品質コマンドの環境へ足す `__CF_USER_TEXT_ENCODING` は、Rust では足さない。品質コマンドが見る環境の比較からこの変数だけを外し、値と有無を記録する。
- 08:55: 閉じた fd 0〜2で直接起動した監督は、Rust の標準の初期化をそのまま使い、旧版との差を認める。errno の文は、基準の機械の表を Rust が持って出す。
  - Linux は R4U の固定表を使う。
  - Mac は、CI の macOS 15 の 2機種で確かめた範囲(errno 1〜107)の表を新しく持つ。ほかの版の macOS で同じ文になるかは未確認で、保証の外とする。
  - 比較器は errno 0〜1024 の全番号で、表と旧版の `os.strerror` が同じことを確かめる。
- 09:58・14:24: bash を使わないので当たらない。上の SIGCHLD の動きへは広げない。
- 12:59: 比較は `build` と `verify-universal` に入れず、必須ジョブ `r4q` で流す。

R4Q で認めた旧版との差は、`__CF_USER_TEXT_ENCODING`(02:41)と、閉じた fd 0〜2で直接起動した監督(08:55)だけである。ほかの差は認めない。

#### 比較

- 比べる相手は3つである。旧版(本家 3.10.11)・固定期待(`native/fixtures/r4q/`)・Rust。両側が同じ誤りをしても、固定期待と違えば見つける。
- 実プロセスのケースは、親(旧版・Rust)× 監督(旧版・Rust)の4つの組で、返す辞書・誤りの文・記録と出力のファイル・品質コマンドが見る状態・残るプロセスを比べる。
  - 実プロセスで起こせない経路(OS の操作と時計の差し替えが要るもの)は、`native/fixtures/r4q/injected.json` の固定期待と、Rust の単体テスト `r4q_units.rs` で比べる。
  - 旧版の関数の mock(Python の中の差し替え)から固定期待を作るスクリプトが `gen_injected.py` である。比較器は、これを流し直して固定期待とバイト列で同じことを確かめる。
  - 固定期待は、どの機械で作っても同じバイト列にする。waitpid の状態は、旧版がそのまま使う `os.waitstatus_to_exitcode` の結果が Linux と Mac の wait の macro で同じになる値に限り、`gen_injected.py` がほかを拒む。Mac の `WIFSTOPPED` は、停止の信号の番号が 0x13(Mac の SIGCONT)の状態を外すと推測される(未確認。Mac の SDK のヘッダーは読んでいない。Mac の CI の自己検査 `test_wait_meaning_matches_this_machine` で本物と照らす)。推測の根拠は、この定義で旧版を流すと、PR #552 の1回目の PR 用の CI の Mac 2台と同じ1件だけが違ったことである。停止の状態には、0x13 でない 21(Linux の SIGTTIN)を使う。
- 時間切れを待つケースは、品質コマンドの用意(状態の記録と TERM の受け口)が時間切れより前に済んだ回だけを比べる(#577)。
  - 済んだかは、親が時間切れを数える時計と同じ時計の時刻で確かめる。済んでいない回は、合格にも未実施にもしない。時間切れを 1.5秒・6.5秒・25.5秒の順に長くして、基準の組から流し直す。最後まで済まなければ不合格にする。
  - 用意の前に監督が TERM で終わると、Mac は、終了済みで未回収のプロセスだけの群への KILL を `EPERM` で返す。旧版の親と Rust の親の両方で起きる(Native の run 51850336093 の Mac 2機種の実測)。この誤りは、流し直すかを決めるときだけに認め、合格の条件には使わない。
  - 対象のケースと確かめる順は [testing.md](testing.md#r4qの比較) にある。
- 比べる欄を緩めるのは、Issue #494 の「緩める欄の閉じた一覧」の欄だけである。一覧に無い欄を緩める比較器は、自己検査(`test_r4q.py`)が不合格にする。
- 監督の argv は、Linux は `/proc/<pid>/cmdline` で、Mac は品質コマンドの代わりの `r4q_probe` が `sysctl` の KERN_PROCARGS2 で親の argv を NUL 区切りのまま読む(`ps -o command=` の出力は引数を空白で連ねるので、切れ目を戻せないため。PR #552 の1回目の PR 用の CI(Native の run 45962269782)で、Mac 2台とも親の argv を読めた)。親が生きているはずのケースで読めなければ、旧版と Rust の両方が読めなくても不合格にする。
  - Mac の framework 版の Python(CI の macos-arm64)は、`bin/python3` の起動用のプログラム(本家の `Mac/Tools/pythonw.c`)が、argv の1つ目を `Python.app` の中の実行物に替えて、同じ pid のまま移る。このため、品質コマンドが読む旧版の監督の argv の1つ目は、旧版の親が渡した `sys.executable` と違う。
  - 比較器は、比較の前に1回だけ旧版の Python を起動し、子の `r4q_probe` が読んだ1つ目が、決まった1つの値(framework 版は `<base_prefix>/Resources/Python.app/Contents/MacOS/<PYTHONFRAMEWORK>`、ほかは `R4Q_PYTHON` そのもの)と同じことと、`sys.executable` が `R4Q_PYTHON` と同じことを確かめる。旧版の頭の1つ目は、この値だけを受ける。
- 比較に使う Python は、CPython 3.10.11 で、標準ライブラリの固定の一覧が本家と同じ中身で、Linux では `os.pidfd_open` と `signal.pidfd_send_signal` があるものである。
  - 作業機の uv の 3.10.11 には pidfd が無く、Ubuntu の 3.10.12 は `argparse.py` の行番号が違う。どちらも使えず、失敗にする(skip にしない)。
  - 作業機では、本家のソース(`Python-3.10.11.tgz`)から作った 3.10.11 を `R4Q_PYTHON` で渡す。作り方は [testing.md](testing.md#r4qの比較) にある。
  - CI は `actions/setup-python` の 3.10.11 を使う。4機種(Linux 2種・Mac 2種)の確かめで、標準ライブラリの固定の一覧66件が本家と同じだった。Linux 2種は pidfd があり、Mac 2種は pidfd が無い(Mac では使わない)。
- 必須のケースの件数: Linux は832件。内訳は、前提の strerror の確かめ1・差し替え(`inj-`)198・`ls-` 75・`cp-` 46・`rc-` 408・`probe-` 72・`py-` 29・`loop-` 3。Mac は589件。Linux の832件から Linux の方式の248件(`rc-linux-*` 212件・`probe-linux-*` 36件)を外し、Mac だけの5件(`ls-mac-setup` 1件・`rc-linux-reject-*` 4件)を足した数である(832−248+5=589)。Mac で流さない閉じた一覧の `ls-` の37件は、一覧に残して未実施として数える。Mac で出るはずの未実施は、`ls-` 37件・`py-stderr-devfull` 1件と、条件つきの `rc-posix-directory-non-utf8-*` 4件(UTF-8 でない名前を作れないとき)と `rc-posix-anchor-killed-after-notice-*` 4件(pause に入ったことを期限内に確かめられないとき)まで。Mac の589件は、PR #552 の1回目の PR 用の CI(Native の run 45962269782)で Mac 2台とも流した。固定期待の OS 依存などで落ちたので直した。直した後の結果は Issue #494 と PR の本文に書く。
- ケースの一覧は、件数と SHA-256 を比較器の `CASE_LIST` に固定している。欠けと重なりは不合格にする。
- 自己検査の件数: 70件(3件は #610、1件は #623 で足した)。
- 比較は、テストの引数 `--r4q-compare` を付けたときだけ流れる。`--r4q-compare` を付けない `cargo test --locked`(CI のジョブ `quality`)では、`R4Q の比較は流していない: ` で始まる1行を出して終了0になる。この1行は比較の合格に数えない。
- CI では必須ジョブ `r4q`(`build` の後・Linux 2種・Mac 2種)で流す(2026-11-12 12:59 の決定)。`distribution` は、このジョブの成功も待つ(#603)。Mac 共通の実行物は比べないので、`combine` の後のジョブは作らない。ジョブの上限はいま60分、`build.py` の `R4Q_TIMEOUT` は3300秒である。CI の4機種の所要時間と、ジョブ `r4q` の上限をこの値に決めた理由は、Issue #494 と PR の本文に書く。作業機の Linux x86_64 の所要時間は [testing.md](testing.md#r4qの比較) にある。

契約の全文は Issue #494 の本文にある。APIは [native/README.md](../native/README.md#r4q品質の実行の子の監督)、比較の流し方と件数は [testing.md](testing.md#r4qの比較)に記す。

### 確認済みSHAの公開(R4N)

[Issue #546](https://github.com/Yuki-Maeda-valour/workflow/issues/546)で、旧`publish-guard.py`(以下、旧版。329行)と同じ結果を返す専用の部品を、開発用Rustソースへ実装した。
旧版は、確かめたcommitのSHAだけを送り(push)、送った先を確かめてからPRを開く補助である。
コマンドは製品の登録表にも配る実行物にも入っていない。版と`CHANGELOG.md`は変えていない。
旧版・`plugins/`の下・`scripts/test_publish_guard.py`・製品の`main.rs`も変えていない。

- 移した物: 旧版の2つの経路(PRを開く経路と`--push-only`)の全動作。旧版が子として起動する2本の確かめの手順も含む。
- 移していない物: 製品への登録・`launch.sh`・skillからの呼出しの切り替え。
- 契約の正本(ほかが合わせる元)は、Issue #546の本文である。ここには要点と、実装で決めたことだけを書く。
- 比較の基準にした旧版(`plugins/dev-workflow/skills/ship-task/scripts/`)のSHA-256は次のとおり。
  - `publish-guard.py`: `413f2f6123f50827b3048bc0b971a9845cd34bda73f14876e628c1968cbcf45d`(397行。この節の行番号は、移した時の329行の版〈`85f9c2a9…`〉の番号である)
  - `origin-repo.py`: `e79358bbae40561296c1bee56954fea59da5f8af867c1cb86846d4ebf4ffd64e`
  - `git-config-digest.py`: `811e7e50d5ba4e82bcf1709e72c1649e725d7bcc10dbf1b60c1c378f3370526a`

| 場所 | 責務 |
|---|---|
| `cli/src/commands/publish_guard/` | 引数・起動と出力と例外の表示・確かめ・送信・本文・PRの作成と照合。`#![forbid(unsafe_code)]` |
| `platform/src/publish_guard.rs` | 子の起動と待ちの薄い包み(本体は`r4g/process.rs`。#615でまとめた)、本文を開く操作と読む操作。R4Nの`unsafe`はここと、下の検査入口の`static`だけに置く |
| `cli/examples/publish_guard_contract.rs` | 検査専用の入口(以下、検査入口)。mainの前に、R4Uの`capture_before_main`を呼ぶ`static`を置く |
| `native/ci/check_r4n.py`・`test_r4n.py` | 比較器(旧版とRust版の結果を比べる道具)と、その自己検査 |
| `native/ci/r4n_fault_shim.c`・`r4n_state_probe.c` | 旧版へ故障を起こす共有ライブラリと、偽の道具の起動時の状態を書く記録係 |

#### R4Nの契約の要点

```text
--push-only: SHA → 設定の確認値 → origin の判定 → push URL の確認値 → push → 送り先の確かめ → PUSH_ONLY
PR を開く  : SHA → 固定値・base・repo の形 → origin の判定 → 設定の確認値 → push → 送り先の確かめ
             → (--set-upstream なら追跡設定)→ 本文の読み込み → gh pr create → URL → gh api → 照合 → URL を出す
```

| 区分 | 要点 |
|---|---|
| 引数 | 本家CPython 3.10.11の`argparse`と同じに受ける。必須は`--dir`・`--sha`・`--branch`・`--config-digest`。誤りと、フォルダでない`--dir`は終了2 |
| 終了値 | 旧版の`Failed`は終了1と1行の文。旧版の文は33種類ある。出力の書き出しの失敗は終了120 |
| 失敗の後 | 再試行しない。違うPRができても閉じない。本文の誤りは、旧版と同じく送った後に見つかって止まる |
| 子の環境 | gitと、確かめの子と、ghに、`GIT_NO_LAZY_FETCH=1`と`GIT_TERMINAL_PROMPT=0`を足した環境を渡す |
| 時間の上限 | git・gh・確かめの子は30秒。`ssh -G`と、設定の確認値のgitは10秒。originの判定のgitは上限なし |
| 追跡設定 | `--set-upstream`は、環境変数`DEV_WORKFLOW_LOOP_ITER`が空でなければ拒否する |
| 本文 | `--dir`から`O_NOFOLLOW`で1段ずつ開く。通常ファイル・1 MiBまで・厳密なUTF-8だけを受ける。読む前後の`fstat`で、変わっていないことを確かめる |
| 照合 | PRのURLは3.10.11の`urlparse`と同じに読む。`gh api`のJSONの入れ子の上限は992段である |
| 子の待ち | 時間切れでは直接の子だけをSIGKILLで止めて回収する。孫は止めない。SIGINTでは最大0.25秒待ってからSIGKILLを送る。SIGTERMは捕まえない |

#### 確かめの子を別のプロセスにした理由(R4N)

確かめの子とは、旧版が`origin-repo.py`と`git-config-digest.py`を起動して作る子のプロセスである。
Rustは、Pythonの代わりに自分の実行物を直接の子として起動する。
子の`argv[0]`は`origin-repo.py`か`git-config-digest.py`にする。`PATH`は探さない。

- 同じプロセスの中で確かめると、次の2つの動きを同じにできない(Issue #546の設計の時の実測)。
  - 親だけがSIGTERMを受けた後も、旧版の子は判定を続ける。
  - SIGINTの0.25秒の待ちの後は、子だけがSIGKILLを受け、孫が残る。
- 根拠は、製品からPythonへの依存を無くす決定(#400のD5)と、2026-11-11 23:19の決定である。R4Cと同じ形である。
- 子の中の手順は、R4Bのoriginの判定と設定の確認値のコピーである。子の起動だけを替えた。R4Bの`judge`と`digest`は公開されておらず、標準ライブラリの`Command`を使うためである。
- `ssh -G`の失敗は、判定の`reason`に入る。PRの経路は不一致で止まる。`--push-only`は3つの欄だけを見るので進む。
- 自分のパスは、起動した直後にR4Cの`own_executable_path`で決める。決められなければ、旧版の「外部コマンドを起動できない」の失敗にする。

#### 設計から変えた所(R4N)

- `pyio.rs`(Pythonの出力の書き方をコピーした部品)は、R4Uの物を`#[path]`で読み込まず、コピーにした。
  - 変えたのは、`raw_write`の`os::write`の1か所だけである。検査で故障を起こす包み`fault::write`へ替えた。
  - 原本には差し替えの口が無い。muslの静的な実行物には、共有ライブラリの差し込みも効かない。
  - 原本との差がこの1か所だけであることは、単体検査が確かめる。
- 端末の幅が0のときは、0のまま使う。設計に書いた「80にする」は、Python 3.11からの動きである。
- `--<選択肢>=--`は、旧`argparse`が空の列`[]`にする。
  - `--dir=--`・`--sha=--`・`--config-digest=--`・`--gh=--`は、旧版と同じ`TypeError`の呼出履歴(失敗した所までの関数の並び)と終了1になる。
  - `--gh=--`だけは、送信(push)と本文の読み込みの後に止まる。旧版と同じである。
  - `--branch`・`--repo`・`--base`・`--body-file`・`--title`・`--push-url-digest`では、旧版の文で止まる。

#### R4Nで当てた決定と認めた差

出典は#400の2026-11-11〜13のコメントである。当て方の全文は、Issue #546の「全コマンド共通の決定の当て方」にある。
旧版はbashを使わないので、bashだけの決定(22:31のbash自身の行・09:58・14:24)は当たらない。
利用者に新しく聞いた質問は無い。「委任」は、利用者の委任で管理担当が決めた決定である。

| 決定 | R4Nでの当て方 |
|---|---|
| D5・11-11 23:19 | 旧版の補助2本のPythonを起動しない。兄弟のスクリプトが無い・壊れている・symlinkから起動して見つからない配置と、子のPythonを起動できない場合の差を認める。群`layout`の個別の期待で確かめる |
| 11-11 17:45 | 起動の失敗の`Current thread`の値は、位置と形だけを比べる |
| 11-11 17:58・21:35・22:26・22:38 | 旧版のパスは固定名、標準ライブラリの行番号は3.10.11の値にする。途中で切れる出力は、固定名にした出力を同じバイト数で切る |
| 11-11 22:24 | 引数・環境変数・ファイル名・出力・子の出力の復号・ghへ渡す本文をUTF-8に固定する |
| 11-11 22:31 | `PYTHONUNBUFFERED`と`PYTHONINTMAXSTRDIGITS`は再現する。SIGINTは安定した部分を、SIGTERMは全バイトを比べる。検査だけに短い時間の上限を渡す。決定の一覧にあるほかの環境変数は再現しない |
| 11-12 00:28 | `PYTHONOPTIMIZE`と不正な`PYTHONHASHSEED`は再現する。記憶域の不足は比べない |
| 11-12 00:35 | 当たる所が無い(中間のファイルを書かず、bashもcoreutilsも使わない) |
| 11-12 00:42(委任) | `RLIMIT_AS`などの資源の上限は比べない。`RLIMIT_FSIZE`の書き込みの失敗は旧版に合わせる |
| 11-12 02:41(委任) | Macの`__CF_USER_TEXT_ENCODING`を、子の環境の比較から外して記録する |
| 11-12 06:58(委任) | 順序を決めて送る信号の件は全部を比べる。群全体へ送るSIGINTは各20回流し、残る子を範囲で比べて回数を記録する |
| 11-12 08:55(委任) | 閉じたfd 0〜2は、`/dev/null`を渡した旧版と一致させる。`LC_CTYPE`と警告は、環境変数だけで決まる場合を再現する。入っている地域設定で変わる値と、表に無いエラー番号の文は、差を認めて記録する |
| 11-12 11:57・12:59、11-13 04:23 | 共有ファイルは足すだけにする。mergeは1本ずつ行う。比較は必須のジョブで流す |

R4Nに限る管理担当の判断(2026-11-27)は、次の3つである。

- 確かめの子を、自分の実行物で作る(上の節)。
- 子へ渡す`LC_CTYPE`と警告には、22:24ではなく08:55の決定を当てる。R4Jと同じ読み方である。
- `pyio.rs`はコピーにする(上の節)。

信号を送る時点についての管理担当の判断(2026-12-27。#585)は、次のとおりである。

- SIGINTは、偽の道具の印から0.5秒待って送る。旧版が子の待ちに入った後に届くようにするためである。R4Jの2026-11-28の判断と同じ形である。
- 旧版が子を起動している途中に届くSIGINTは比べない。旧版との差は、新しく認めない。

比較の前提の外(比べない条件)は、次のとおりである。

- 記憶域の不足と、`RLIMIT_AS`・`RLIMIT_NOFILE`・`RLIMIT_NPROC`などの資源の上限。
- 上の表で「再現しない」とした環境変数。旧版の子のPythonだけに効く場合も含む。
- 旧版の配置が壊れている場合の、旧版との一致(Rustの結果は個別の期待で確かめる)。
- 旧版が子を起動している途中に届くSIGINT(上の2026-12-27の判断)。
- SIGINTを2回送る5件で、2回目の時点によって標準エラーの形だけが変わった回(2026-12-28の管理担当の決定。#597)。上限まで測り直す。条件は[testing.md](testing.md#信号と時間切れの件の比べ方r4n)にある。

#### R4NのCIの形

- `r4n`は`build`の後に4機種で、`r4n-universal`は`combine`の後にMacの2機種で流す。どちらも必須である。
- `build`に足したのは、検査入口のビルドと単体検査だけである。#603 の後は、単体検査は`quality`が流す。`verify-universal`には足していない。
- 検査入口は配布物に入れない。`distribution`は、2つの検査の成功も待つ(#603)。

#### 製品へつなぐときの注意(R4N)

- 入口は`run`と、確かめの子の`helper::run`だけを使う。どちらも時間の上限が固定で、検査用の環境変数を読まない。
- `run_with_limits`・`helper::run_with_test_limits`・`install_test_hooks`は、検査だけの口である。製品から呼ばない。
- 製品の`main.rs`には、`argv[0]`が`origin-repo.py`か`git-config-digest.py`に完全に一致するときだけ`helper::run`へ入る分かれ道が要る。この分かれ道が無いと、確かめの子が正しく動かない。
- mainの前に`capture_before_main`を呼ぶ`static`も要る。08:55の決定(製品の入口を変えない)と合うかを、つなぐときに確かめる。

#### R4Nの未確認の条件

CIの2つのジョブは、4機種と署名後のMac 2機種で合格した(2026-12-26のNativeのrun 51907012373・attempt 4・commit `eb818aa`)。
Linuxのx86_64とarm64は1,400件、Macの実機は1,378件が合格し、21件が未実施である。機種ごとの時間は [native/ci/README.md](../native/ci/README.md#r4nの必須比較と検査用実行物) にある。
未実施の21件は、Macに無い`/dev/full`を使う件である。扱いは [docs/testing.md](testing.md#macで未実施にする件r4n) にある。

次は未確認である。

- 最新のmainを含む最終のSHAでの全回帰テスト(回帰テストをすべて流すこと)。
- `SIGINT`を送る前の0.5秒の待ち(#585)を足した後の、Macの実機とLinux arm64での比較と、CIの時間。
- 製品の入口へつないだときの動作。

APIは [native/README.md](../native/README.md#確認済みshaの公開r4n)、比較の流し方と件数は [testing.md](testing.md#r4nの比較)、CIの入口は [native/ci/README.md](../native/ci/README.md#r4nの必須比較と検査用実行物)に記す。

### loop-startupの起動先の解決(R4L)

[Issue #547](https://github.com/Yuki-Maeda-valour/workflow/issues/547)で、旧`loop-startup.py`(以下、旧版。Gitを起動せずに、`loop.sh`の起動先と状態の置き場を決めるスクリプト)を、開発用Rustソースへ移した。
製品CLIの登録表・help・既存の呼出元・配布物・版・`CHANGELOG.md`は変えていない。未登録・未配布であり、コマンドは製品の登録表にも配る実行物にも入っていない。

- 移した物: 引数の解析・起動先の解決(`resolve`)・起動先の固定(`--bind`)・`--reject-inflight`と、旧Pythonの起動・入出力・信号・例外の出方。
- 移していない物: 製品への接続(配布の段階D4)。`loop.sh`は旧版を使い続ける。製品の`dev-workflow loop-startup`は、今までどおり「未知のコマンド」で終了コード2になる。
- 契約の正本は、Issue #547の本文である。ここには要点だけを書く。旧版は変えていない。Rustの出力・終了コード・保存ファイルは、旧版と同じにする。差は下の「R4Lに限る決定と残った差」と「全コマンド共通の決定の当て方」にあるものだけである。

入口と部品の境界:

| 場所 | 責務 |
|---|---|
| `cli/examples/loop_startup_contract.rs` | 検査専用の入口。R4Gの`r4g_support`とS2Eの`environment_guard`の一部を、変えずに`#[path]`で取り込む。`#![deny(unsafe_code)]`で、起動前の登録の1項目だけを許す |
| `cli/src/commands/loop_startup/` | 本体。製品の登録表には入れない。ファイルごとの役割は下の表 |
| `platform/src/loop_startup.rs` | R4L専用のOS操作。`flock`・排他作成・`EINTR`をそのまま返す`close`・信号の処理・信号のマスク・受け継いだ`SIGPIPE`の控え |
| `native/ci/check_loop_startup.py`ほか | 旧版との比較器・比較器自身の検査(`test_loop_startup.py`)・固定期待(`loop_startup_fixtures/`) |

本体のモジュールの分け方(旧版の関数の分け方に合わせた。旧版の行との対応は、`mod.rs`の`CORRESPONDENCE`にあり、単体検査が旧版の行と照らす):

| ファイル | 受け持ち |
|---|---|
| `args.rs` | 旧`argparse`相当の引数・help・usage・端末の幅 |
| `observe.rs` | `Observation`(管理パスの観察。1段ずつ開く・刻み・期限・終わりの再確認) |
| `resolve.rs` | 起動先の解決・保存ファイルの読取り・`--bind`の保存 |
| `runtime.rs` | `main`の振り分けと、終わりの順 |
| `pathops.rs` | `os.path`の再現と、再帰の深さの数え方 |
| `system.rs` | OSと時計の呼出し1回ずつの層 |
| `error.rs`・`jsonmap.rs`・`sources.rs` | 例外と呼出履歴(Traceback)・`json`の誤りとフレームの対応・呼出履歴に出すソースの行 |
| `stream.rs`・`finalize.rs` | 標準出力と標準エラーの溜め方・終了の処理の書き出し |
| `early.rs`・`marks.rs` | `main`の前の警告と起動の失敗の診断・届いた`SIGINT`の印の持ち方 |
| `faults.rs` | 検査専用の故障と差し替え |

- `sources.rs`は標準ライブラリのソースの行を持つ。そのため、CPythonのライセンスのファイル`CPYTHON-LICENSE`を同じフォルダに置く。
- 観察・解決・保存は、`system.rs`の層だけでファイルと時計に触れる。

契約の要点:

| 区分 | 要点 |
|---|---|
| 引数 | Python 3.10.11の`argparse`と同じに解析する。誤りは終了コード2。`--bind`で4つの`--expect-*`のどれかが無ければ、ファイルに触る前に終了コード20で止める |
| 観察 | `/`から1段ずつ、リンクを辿らず待たずに開く。同じOSの操作を、同じ順・同じ引数で行う。開いたfdは最後まで持ち、逆の順に閉じる。終わりに、記録した全部をもう一度比べる |
| 読まない物 | Gitを起動しない。`config`・includeの先・`inflight`の`meta`と`base.json`・`last-verified.json`・`stop-mark.md`の本文を開かない |
| 上限 | 観察1回ごとに、刻みは512回まで(513回目で止める)、時間は5秒まで。`--bind`は2つ目の観察を作り、数え直す |
| 失敗 | 決まった理由で止まるときは`ERROR [<符号>] <理由>`と終了コード20。符号は`bare`・`not-toplevel`・`not-git`・`startup-state`の4つ。`OSError`と`ValueError`は、理由を「管理パスを安全に確認できない」に固定する |
| 成功 | JSONを1行出す。キーの順・区切り・`\uXXXX`の形は、旧版の`json.dumps`と同じにする |
| 保存ファイル | `O_EXCL`・mode 0600で作り、ファイルと親フォルダを`fsync`する。途中で止まったときに残る物(無し・0バイト・途中まで・全部)も、旧版と同じにする。保存済みなら書かない |
| 保存ファイルの読取り | `json.loads(bytes)`と同じに読む(文字コードの判定・重複したキー・整数の桁の上限・入れ子の深さ)。値の比べ方はPythonの`!=`と同じにする |
| 捕まえない例外 | 呼出履歴のフレーム・行番号・ソースの行・連鎖まで旧版と同じにし、終了コード1にする。ファイル名は、旧版が`loop-startup.py`、標準ライブラリが`<CPython3.10>/…`の固定名 |

信号の扱い:

- `SIGPIPE`と`SIGXFSZ`は、旧版と同じく無視する。`SIGTERM`は既定のままにする。
- 受け継いだ`SIGINT`が既定のときだけ、R4L専用の処理へ替える。無視を受け継いだら、無視のままにする。
- 届いた`SIGINT`は、旧版の`KeyboardInterrupt`と同じ呼出履歴を出し、`SIGINT`で終わる。`KeyboardInterrupt`にした時点で印を消し、次の`SIGINT`もまた処理する。
  - S2Lの信号の部品は、印を一度立てると消せない。そのため使わず、R4L専用に作った。S2Lのファイルは変えていない。
- 旧版が例外を消して続ける所は2つある。Rustも同じ所で続ける。
  - 溜めた標準出力の`flush_io`(終了の前の書き出し)のwriteに届いたとき。
  - `Python runtime initialized with LC_CTYPE=C …`の警告のwriteに届いたとき。旧版は同じ文をfd 2へ直接もう1回書く。
  - 消すのは、そのwriteの間に立った印だけである。前後に立った印まで消すと、旧版の中断を成功にしてしまう。`marks.rs`が、印を立った時で分けて持つ。
- 本体は、128MiBのスタックを持つ別スレッドで動く。深い再帰(リンクの連鎖・JSONの入れ子)を、Rustの本物の再帰で動かすためである。
  - 主スレッドは、本体のスレッドを作る前に`SIGINT`を止める。本体のスレッドが、受け継いだマスク(止めている信号の集まり)へ戻して`SIGINT`を受ける。
  - 本体のスレッドが終わった後に届いた`SIGINT`は保留になる。主スレッドは、`join`の後にマスクを戻し、`SIGINT`で終わる。
  - 起動時から`SIGINT`を止めていたときは、旧版と同じく、届いても終わらない。
- Rustの標準ライブラリは、`main`の前に`SIGPIPE`を無視へ変える。そこで、受け継いだ扱いを`main`より前に控える(`record_startup_sigpipe`)。
  - 登録は、検査専用の入口だけにある。製品の`main.rs`には、D2(#542)で入ったS2Eの控え(`s2e_record_startup_state!`)だけがある。
  - D4で製品へつなぐときは、R4Lの部品が受け継いだ扱いを読める形が、製品にも要る(同じ登録を足すか、S2Eの控えを読むかは、D4で決める)。無いと、`SIGPIPE`の無視を受け継いだ起動で、地域設定の警告と設定の失敗の診断の書き方が旧版と変わる。

待たずに書く設定のパイプが満杯のとき(`EAGAIN`)の扱い:

- R4L専用の`stream.rs`が、CPython 3.10の`BufferedWriter`と`TextIOWrapper`の動きを、`EAGAIN`を含めて再現する。ほかの単位と共有する`r4g_support::python_io`は変えていない。
- 溜める形(ふつう)で、最後まで書けないとき: 終了コードは120になる。標準エラーに、`Exception ignored in: <…>`と`BlockingIOError: [Errno 11] write could not complete without blocking`の2行を出す(Macの番号は35)。標準エラーが満杯のときは、2行も出ない。
- `PYTHONUNBUFFERED=1`のとき: 例外にならない。入る分だけ書き、終了コードはふつうの値になる。
- 起動の失敗の診断(`Fatal Python error: …`): 失敗した小片だけを捨てて次へ進む。`EAGAIN`も同じである。
- その中の`IsADirectoryError: …`の行(標準入出力がディレクトリのとき): `EAGAIN`なら、その小片だけを捨てて次へ進む。`ENOSPC`と`EIO`では、打ち切って改行だけを試す。
- 空きの大きさと出力の長さごとの結果の表は、Issue #547の「Python の入出力・起動・信号・例外」の節にある。

地域設定の置き換えの警告(`Python detected LC_CTYPE=C: LC_CTYPE coerced to …`)の書き方:

- 旧版は、この警告をCの`fprintf`で、溜めない`stderr`へ書く。書く回数はglibcの版で変わる。基準は、CIのUbuntu 24.04のglibc 2.39である(11-12 00:35の決定)。
- Linuxでは、128バイトごとに書く(144バイトの警告は128 + 16の2回)。途中で失敗したら(`ENOSPC`・`EIO`・`EINTR`)、残りを書かずに起動を続ける。1回の書き込みが途中までなら、その128バイトの残りだけを続けて書く。
- Macでは1回で書く。macOSの動きは推測で、未確認である。
- 旧CPython 3.10.11のソースで`fprintf`と`vfprintf`の呼出しを調べた。R4Lが再現する範囲に、128バイトを超える物はこの警告のほかに無い。起動の失敗の診断は`write`を直接呼び、もう1つの警告の書き直しは`fputs`(1回で書く)を使う。

検査専用の差し込み:

- 環境変数は2つある。どちらも、読むのは検査専用の入口(`loop_startup_contract.rs`)だけである。
  - `DEV_WORKFLOW_R4L_TEST_HOOKS`: 台本の時計(決めた時刻を順に返す時計)・故障・ファイルの差し替えを書いたファイルのパス。
  - `DEV_WORKFLOW_R4L_TEST_PADDING`: 動きを変えない系呼出しを先に行う回数。straceで故障を入れる位置が、2つのスレッドで重ならないようにする。
- 本体の公開の入口`loop_startup::main`は、差し込みを受け付けない。実時間の時計と、本物のファイルだけを使う。差し込みを渡せるのは、検査専用の`main_with_hooks`だけである。
- `scripts/test_native_loop_startup.py`が、`DEV_WORKFLOW_R4L_TEST_HOOKS`の名前を持つのがexampleだけであることと、起動前の登録が1か所だけであることを、静的に確かめる。

#### 全コマンド共通の決定の当て方(R4L)

ほかのコマンドだけに認めた差は当てない。ここと次の節に無い差は認めない。

| 決定 | R4Lでの当て方 |
|---|---|
| 11-11 17:45 | 起動の失敗の診断の`Current thread`の値は、位置と形だけを比べる |
| 11-11 17:58・21:35 | 旧版の実行環境のパスは、固定名にする。利用者が渡したパスには広げない |
| 11-11 22:24 | 引数とパスはUTF-8と`surrogateescape`、標準エラーは`backslashreplace`にする。比較は、UTF-8になる地域設定だけで行う |
| 11-11 22:26・22:38 | 行番号は本家CPython 3.10.11のもの。`ulimit -f`で切れる出力は、固定名に置き換えた旧版の出力を、同じバイト数で切った物を期待にする |
| 11-11 22:31 | `PYTHONUNBUFFERED`と`PYTHONINTMAXSTRDIGITS`を再現する。5秒の期限は台本の時計で比べ、実時間でも効くことを別に確かめる |
| 11-11 23:19 | 外部の道具は起動しない(旧版も起動しない) |
| 11-12 00:28 | 書き込みの失敗は全部を比べる。`PYTHONOPTIMIZE`(helpの説明の文)と不正な`PYTHONHASHSEED`は再現する。記憶域の不足は前提の外 |
| 11-12 00:42 | `RLIMIT_NOFILE`などで決まる失敗は前提の外。比較器は設定せず、受け継いだ値を記録する。再帰の上限(1000)は資源ではないので、境目を同じにする |
| 11-12 06:58 | 中断の後に残る保存ファイルは、旧版の残しうる物の範囲に収まることを比べる |
| 11-12 08:55 | 起動時に閉じていた標準のfd(0〜2)は、Rustの標準の初期化のままにする。起動の途中に届いた信号は、安定した部分だけを比べる。読み手が読まないパイプの`EAGAIN`は、結果が決まるので旧版と同じにする |

11-12 00:35(道具の版)の決定は、glibcの版だけに当てる(上の「地域設定の置き換えの警告」)。認める差は、基準でない版のglibcで動く旧版(2.36までは1回で書く)との、この警告のwriteの区切りの差だけである。書く文字は同じである。比較器は、glibcが2.39でない機械では、この区切りを比べる2件を理由つきの不合格にする。02:41・02:54・09:58・14:24の決定は、R4Lが外部の道具も子も起動しないので当たらない。

#### R4Lに限る決定と残った差

2026-12-25に調整役が決めた。R4Lだけに当て、ほかのコマンドへ広げない。

- 比べる物: Rustにも対応する系呼出しがある位置(write・`close`・端末の幅の問い合わせなど)に届く`SIGINT`の1回と、決めた2回の組。終わり方(信号で終わるか・終了コード)まで、旧版と同じにする。
- 比較の外にする物: 標準出力と標準エラーのwriteに、それより多く重ねた`SIGINT`(書き込みの失敗と同時の物を含む)。
  - 次の2つは、比較の外でも確かめる。旧版が失敗で終わるときに、Rustが終了コード0で終わらない。Rustが残すロックと途中のファイルが、旧版より多くない。
- `loop.sh`は、4か所の呼出しのすべてで、0以外の終了と信号での終了を`die 20 startup-state`で止める。そのため、下の差はどれも、`loop.sh`が止まる向き(安全の側)である。

残った差は次の3つである。

1. 旧版の本体に入る前の、標準ライブラリの読み込みの途中に届いた`SIGINT`。
   - 旧版は、届いた位置で、終了コード1・`SIGINT`での終わり・例外を消して続ける(終了コード0)の3通りになる。Rustは`SIGINT`で終わる。
   - Rustには対応する系呼出しが無いので、比べる事例を作れない(11-12 08:55の決定の、起動の途中の信号)。
   - Rustが、旧版の失敗を成功にすることは無い。
2. 重ねた`SIGINT`(比較の外にした物)。
   - 代表の224組(28の起動×8通りの重ね方)に、終わり方の違う組は無かった。代表の組のほかは確かめていない。
3. `SIGINT` 1回の例外。旧版が本体に入った後の、標準ライブラリの読み込みの間に届いた1回で、旧版だけが例外を捨てて続ける場合。
   - 差の向きは1つだけである。旧版は`Exception ignored in: …`を出して終了コード0で成功し、Rustは`SIGINT`で終わって失敗する。失敗を成功として扱うことは無い。
   - 時刻を決めて`SIGINT`を送る実測では、この間に当たった1140回のうち1回だけ起きた(`fnmatch`の読み込み中)。
   - 系呼出しの位置94か所への注入では、再現しない。届く時刻で変わるので、決まった事例を作れない。
   - 同じ間でも、旧版が`SIGINT`で終わった場合は、終わり方まで比べる。
   - 比較器は、当たったときに黙って合格にしない。旧版とRustの形が決めた形と一致するかを確かめ、件数を別に出す。形が違えば不合格にする。

#### 比較のジョブ(R4L)

- 比較は`build`と`verify-universal`に入れず、必須ジョブ`r4l`(4機種・上限60分)と`r4l-universal`(Mac 2機種・上限55分)で流す(2026-11-12 12:59の決定)。`distribution`は、2つの検査の成功も待つ(#603)。
- 流し方・件数・時間は [testing.md](testing.md#r4lの比較)、APIは [native/README.md](../native/README.md#loop-startupの起動先の解決r4l)、CIの入口は [native/ci/README.md](../native/ci/README.md#r4lの必須比較と検査用実行物)に記す。

### 許可の仲介の判定(R4P-1)

[Issue #601](https://github.com/Yuki-Maeda-valour/workflow/issues/601)で、旧`loop-permission.py`(以下、旧版)の判定のうち、`git`・`gh`・設定とスクリプトの比較の例外を除く全部を、開発用Rustソースへ移した。
旧版は、無人ループ(`loop.sh`)の許可の仲介である。AIのCLIが道具を使う前に呼ばれ、`allow`(許可)か`deny`(拒否)を返す。
製品CLIの登録表・help・既存の呼出元・配布物・版・`CHANGELOG.md`は変えていない。未登録・未配布であり、コマンドは製品の登録表にも配る実行物にも入っていない。

- 移した物: 環境変数と入力のJSONの読み取り・応答と記録・`--is-protected`・パスの解決と保護パス・コマンドの字句と構文の読み取り・コマンドの先頭に付ける`cd`・Write/Edit/Read系の道具・ファイル操作・`sed`/`find`/`awk`・許可リスト。
- 移していない物: 次の2つである。
  - `git`の判定と起動・originの確かめ・`gh`・レビュー入力の確かめ・設定とスクリプトの比較の例外。R4P-2(#602)で移した([次の節](#許可の仲介の判定の残りr4p-2))。
  - 製品への接続と、`loop.sh`のhookの切り替え。`loop.sh`は旧版を使い続ける。
- 旧版のファイルは変えていない。比較器は、旧版のSHA-256を固定し、違えば比べずに不合格にする。

入口と部品の境界:

| 場所 | 責務 |
|---|---|
| `cli/examples/loop_permission_contract.rs` | 検査専用の入口。S2Eの`environment_guard`とR4Hの`host_check`を、変えずに`#[path]`で取り込む。`#![forbid(unsafe_code)]` |
| `cli/src/commands/loop_permission/` | 本体。製品の登録表には入れない。ファイルごとの役割は下の表 |
| `platform/src/loop_permission.rs` | R4P専用のOS操作。記録のファイルを、開いた親フォルダから追記で開く関数だけ |
| `native/ci/check_loop_permission.py`ほか | 旧版との比較器・比較器自身の検査(`test_loop_permission_native.py`)・変異(`loop_permission_mutations.py`)・場面と、旧版を動かす側(`loop_permission_fixtures/`) |

| ファイル | 受け持ち |
|---|---|
| `mod.rs` | 道具ごとの振り分け・判定1回の流れ・失敗の受け止め・`--is-protected`・差し込みの受け口 |
| `input.rs` | 環境変数と標準入力のJSON |
| `paths.rs` | 拒否の型・パスの解決・保護パス・溜めた拒否 |
| `lex.rs` | 字句と構文の読み取り |
| `words.rs`・`transfer.rs`・`effect.rs`・`scripts.rs` | パスとして読む単語とファイル操作・`sed`/`find`/`awk` |
| `bash.rs` | 許可リスト・先頭に付ける`cd`・Bashのコマンドごとの判定 |
| `output.rs` | 応答と記録 |
| `chars.rs`・`char_tables.rs` | 文字の種類の判定(`chars.rs`)と、`sed`の区切りの文字の判定に使う表(`char_tables.rs`。生成物) |
| `fold.rs` | 比べに使う、文字の形のそろえ方 |

自作の`unsafe`は足していない。`rustix`の機能と、依存の版も増やしていない。

```mermaid
flowchart TD
  I[標準入力の JSON・環境変数] -->|読めない・足りない| D0[deny]
  I --> T{道具}
  T -->|Write・Edit など| W[書き込み先が決まった状態ファイルか]
  T -->|Read・Glob・Grep| R[対象がプラグインルートの中か]
  T -->|Bash| L[字句と構文の読み取り]
  T -->|ほか| D0
  L -->|読めない| D0
  L --> C[先頭に付ける cd]
  C --> K{コマンドごと}
  K -->|git・gh・設定とスクリプトの比較| B[R4P-2 の節の判定]
  K -->|ほか| P[パス・向け先・許可リスト]
  W & R & P & B --> J[判定をまとめる]
  D0 & J --> O[記録に 1 行足す] --> E[応答を 1 回で書く・終了 0]
```

#### 契約(R4P-1)

次の5つは、弱まる差を認めない。

1. 旧版が`deny`にする入力を、Rustが`allow`にしない。
2. 旧版が応答を出さずに落ちる入力を、Rustが`allow`にしない。
3. 応答は、判定と記録が終わった後に、1回で書く。途中で落ちたときに、`allow`の応答が出ていない。
4. 記録に、旧版より多くの値を出さない。閉じた標準入力だけは、`/dev/null`を渡した旧版と同じ1行を書く。
5. 判定のために、ファイルを作らない・変えない。起動するコマンドは、R4P-2の節の4つの形だけである。

応答と記録:

- 応答は`hookSpecificOutput.decision.behavior`の`allow`か`deny`である。`deny`には理由と固定の文が付く。どちらも終了0である。
- 拒否の種類は2つである。保護パスへの書き込みだけが理由なら`protected`、ほかは`other`。両方あれば`other`にする。
- 記録は、環境変数`DEV_WORKFLOW_LOOP_PERMLOG`が指すファイルへ、JSONを1行足す。欄は`time`・`tool_name`・`cwd`・`decision`・`kind`・`reason`・`subject`(先頭500文字)の順である。
  - 親をルートから1段ずつ、リンクをたどらずに開く。ファイルは、追記・リンク拒否・待たない開き方・権限0600で開く。
  - 通常ファイルで、足した後の大きさが1,048,576バイト以下のときだけ、1回の`write`で書く。
  - 記録できなくても、判定は変えない。
- `--is-protected <パス>`は、0(保護パスの下)・1(下でない)・2(使い方の誤り)で終わる。

失敗の受け止め:

- 判定と記録の途中の異常終了を受け止め、`deny`・終了0にする。記録の途中なら、判定が`allow`でも`deny`にする。標準エラーには何も書かない。
- `--is-protected`の途中の異常終了は、終了101・空の標準出力・空の標準エラーにする。`loop.sh`は、0と1のほかを停止と読む。
- `SIGINT`が届いたら、応答を書かずに、旧版と同じく信号で終わる。

#### 認めた差(R4P-1)

下の件数は、比較器がLinuxで流す件のうち、その差に当たる数である。この表に無い差を見つけたら、認めずに管理担当へ聞く。

| 差 | 件数 | 根拠 |
|---|---|---|
| 旧版が応答を出さずに落ちる入力(下の5種類)は、`deny`・終了0にする。理由は`判定を最後まで行えない`で、標準エラーは空、記録は書かない | 組B 45・組D 57(次の行の5件を除く) | 2026-12-28の全体の管理担当の決定(R4Pに限る) |
| 標準入力が読めない(フォルダなど)ときと、時刻帯の設定が不正で旧版の`import time`が失敗するときも、上と同じ`deny`にする。どちらも、旧版が判定を始める前に落ちる | 標準入力が読めない2・時刻帯が不正3(組D) | 同上 |
| 起動時に閉じていた標準入力・標準出力・標準エラーは、`/dev/null`を渡した旧版と比べる。閉じた標準入力では`deny`になり、記録も1行書く(旧版は終了1で落ちる) | 14(組D) | [全コマンドの決定](#利用者管理担当の決定とその当て方)の2026-11-12 08:55 |
| Unicodeの版で、数字・英数字かどうかが分かれる文字は、`deny`の側に読む。`sed`の区切りは2つの表の両方を英数字と見る。`sed`の番地は3.10.11の表だけを数字と見る | 0(単体検査で見る) | 2026-12-28の全体の管理担当の決定(R4Pに限る) |
| JSONの入れ子とリンクの連なりで旧版が落ちる境目は、hookと同じ形の旧版の値に合わせる。直接の起動の旧版とは、境目がずれる | 20(組D。入れ子12・リンクの連なり8) | 2026-12-28に決めた設計(#601)。実際の判定は、すべてhookの形で動くためである |

旧版が応答を出さずに落ちる5種類:

| 種類 | 旧版 |
|---|---|
| 記録に入る文字列に、対になっていないサロゲート(U+D800〜U+DFFF)がある | 記録の符号化で終了1 |
| 入力か許可リストのJSONの入れ子が深すぎる | `RecursionError`で終了1 |
| 許可リストの`kind`が`prefix`で、`words`が長さの無い値(0でない整数・小数・真) | `TypeError`で終了1 |
| シンボリックリンクの長い連なり | パスの解決の`RecursionError`で終了1 |
| `worktree`かプラグインルートの環境変数が相対パスで、起動時の作業フォルダが消えている | `FileNotFoundError`で終了1 |

- 無人ループの中では、旧版のこの失敗を、hookの固定の読み込み器が捕まえて`deny`の応答に替える。
- 入れ子の境目(CPython 3.10.11で実測):

| 起動の形 | 入力のJSON | 許可リスト |
|---|---|---|
| hookと同じ形(読み込み器と`environment-guard.py`を通す)。Rustはこの値に合わせる | 986段まで通る | 985段まで通る |
| 旧版の直接の起動 | 992段まで通る | 991段まで通る |

- リンクの連なりで旧版が落ちるのは、作業フォルダとプラグインの場所を解く経路だけである。境目は経路ごとにhookの形の値に合わせた。例えば作業フォルダは、985段まで通り、986段で落ちる(Rustは`deny`にする)。
- 残りの経路は、旧版もRustも、リンクが40段を超えると決まった理由で`deny`にする。

#### 全コマンド共通の決定の当て方(R4P-1)

ほかのコマンドだけに認めた差は当てない。

| 決定 | R4P-1での当て方 |
|---|---|
| 11-11 22:24 | 文字コードは、UTF-8と`surrogateescape`に固定する。記録と応答は、厳密なUTF-8で書く |
| 11-11 22:31・11-12 00:28 | 判定のhookは`-I`で起動するので、旧版もRustも`PYTHON*`を読まない。`--is-protected`は`-I`が無いので、不正な`PYTHONHASHSEED`・`PYTHONINTMAXSTRDIGITS`を旧版どおり終了1にする。標準の入出力がフォルダのときと、時刻帯の設定が不正なときも、旧版どおり終了1にする |
| 11-12 08:55 | 閉じた標準のfd(0〜2)は、上の表のとおり |

`--is-protected`の起動の失敗の終了値は、旧版と同じである。

比較の前提の外:

- 記憶域の不足と、処理系の資源の上限で決まる失敗(11-12 00:28・00:42)。

#### 比較のジョブ(R4P-1)

- 比較は`build`と`verify-universal`に入れず、必須ジョブ`r4p`(4機種)と`r4p-universal`(Mac 2機種)で流す(2026-11-12 12:59の決定)。上限は25分ずつである。Macの分は、まとめたジョブの`mac-intel-9`・`mac-apple-6`の中で流す。`distribution`は、`r4p`とこの2つのジョブを待つ。
- 流し方・件数・時間は [testing.md](testing.md#r4p-1の比較)、APIは [native/README.md](../native/README.md#許可の仲介の判定r4p-1)、CIの入口は [native/ci/README.md](../native/ci/README.md#r4p-1の必須比較と検査用実行物)に記す。

### 許可の仲介の判定の残り(R4P-2)

[Issue #602](https://github.com/Yuki-Maeda-valour/workflow/issues/602)で、旧`loop-permission.py`(以下、旧版)の判定の残りを、開発用Rustソースへ移した。これで、旧版の判定の全部が、検査専用の入口で動く。
R4P-1が置いた境界の印(終了99)は、無くなった。製品CLIの登録表・配布物・版・`CHANGELOG.md`は変えていない。未登録・未配布である。

- 移した物: `git`の判定と起動・originの確かめ・`gh`の判定・レビュー入力の確かめ・設定とスクリプトの比較の例外。
- 移していない物: 製品への接続と、`loop.sh`のhookの切り替え。
- 比べる旧版の版は、R4P-1と同じで、比較器`native/ci/check_loop_permission.py`の`LEGACY_SHA256`に固定する。違えば、比べずに不合格にする。

ファイルは`cli/src/commands/loop_permission/`に足した。

| ファイル | 受け持ち |
|---|---|
| `git.rs` | 全体のオプション・副コマンドごとの受け付ける形・書き込みの対象・pushの形 |
| `git_child.rs` | `git`の子の起動と答えの読み取り・originの確かめの子の起動 |
| `gh.rs` | `gh`の受け付ける形・PRとcommitの本文の入力の確かめ |
| `environment.rs` | 設定とスクリプトの比較の例外。固定の本文と、保持した値の照らし |
| `place.rs` | `git`とスクリプトが動く場所の確かめ |

```mermaid
flowchart TD
  C[コマンド 1 つ] --> N{名前}
  N -->|git| G1[単語と全体のオプション] --> G3{副コマンド}
  G3 -->|読み取り| G4[列挙したオプションだけ]
  G3 -->|書き込み| G5[通常ファイル 1 件か] --> GC[git の子 2 回・上限 3 秒ずつ]
  G3 -->|push| G6[固定の行き先か] --> OC[origin の子・上限 10 秒]
  G3 -->|commit| RI[レビュー入力の確かめ]
  N -->|gh| H[列挙した引数だけ] --> RI
  N -->|設定とスクリプトの比較| E[固定の本文・保持した値・控えの照合]
  G4 & GC & OC & RI & H -->|通る| A[許可リストへ]
  E -->|通る| Y[allow]
  G4 & GC & OC & RI & H & E -->|通らない・時間切れ・読めない| D[deny]
```

#### 契約(R4P-2)

R4P-1の5つの契約を、そのまま守る。加えて、次を守る。

1. 起動する子は、下の表の5つの形だけである。引数・環境・時間の上限は、旧版と同じにする。
2. 子の時間切れ・起動の失敗・0でない終了・読めない出力は、`deny`にする。設定の問い合わせだけは、終了コード1(設定なし)で先へ進み、0とほかの値を`deny`にする。
3. 子の途中で`SIGINT`が届いたら、子を止めて回収し、応答を書かずに信号で終わる。
4. 設定とスクリプトの比較の例外は、許可リストを通さずに`allow`にする。固定の本文と、保持した値に一致する`verify`だけが当たる。

| 子 | 引数 | 上限 |
|---|---|---|
| 索引の問い合わせ | `git -C <worktree> <安全用のオプション> ls-files --stage -z -- <相対パス>` | 3秒 |
| HEADの問い合わせ | `git -C <worktree> <安全用のオプション> ls-tree -r -z HEAD -- <相対パス>` | 3秒 |
| 設定の問い合わせ | `git -C <作業フォルダ> <安全用のオプション> config --get format.outputDirectory` | 3秒 |
| 設定の一覧 | `git -C <Gitが動く場所> <安全用のオプション> config --null --show-origin --includes --list` | 3秒 |
| originの確かめ | 自分の実行物を、`argv[0]`を`origin-repo.py`にして`--dir <worktree>`で起動する | 10秒 |

- `git`の子には、受け取った環境の全部を渡し、`GIT_NO_LAZY_FETCH`は`1`、`GIT_ALLOW_PROTOCOL`は`none`にする(あれば置き換える)。標準入力と標準エラーは`/dev/null`である。
- 設定の問い合わせは、`format-patch`に`-o`も`--stdout`も無いときだけ流す。標準出力も`/dev/null`にし、終了コードだけを見る。
- 設定の一覧は、`git`が前後の部分の判定に関わるときに、`git`が動く場所ごとに1回だけ流す。0でない終了・時間切れ・形の違う答え・UTF-8でないhookの名前は`deny`にする。ほかの値の文字コードは問わない。
  - 答えから、設定にあるhookの名前と、設定を読んだファイル(`include`の先を含む。まだ無い先も含む)を取り出す。
  - 打ち消していないhookがあるときなどは、`git`の前後の部分を厳しく判定する。条件は旧版と同じである。
  - 打ち消しは、`-c hook.<名前>.enabled=false`の形だけを受け付ける。名前は、ASCIIの英数字と`.`・`_`・`-`だけである。`push`の共通オプションは、この形を除いてから、固定の並びと比べる。
- Macの`/usr/bin/git`は、本物の`git`を探してから起動する仲介である。これを使う人は、最初の1回が3秒を超えると`deny`になりうる(旧版も同じ)。
- 索引とHEADの問い合わせは、1つ目の終わりを待ってから、2つ目を起動する。答えの中身は、2つとも動かした後に見る。1つ目が時間切れか起動の失敗なら、2つ目は起動しない。
- originの子は、自分の実行ファイルのパスを直接起動する。PATHを探さない。中身はR4N(#546)の確かめの子である。
- 旧版の子がPythonの起動の失敗で落ちる環境(不正な`PYTHONHASHSEED`・`PYTHONINTMAXSTRDIGITS`)と、旧版の子のファイルが読めない配置では、`deny`にする。
- `gh pr view`の番号は、CPython 3.10.11の数字の表だけで読む。

#### 認めた差(R4P-2)

新しく認めた差は無い。R4P-1の表の差(旧版が応答を出さずに落ちる入力を`deny`にするなど)だけを、同じ形で当てる。

- 共通の決定の当て方: 子の起動でも、旧版の子(Python)の起動を変える環境変数のうち、不正な`PYTHONHASHSEED`・`PYTHONINTMAXSTRDIGITS`だけを再現して`deny`にする。
  - ほかの`PYTHON*`(`PYTHONHOME`・`PYTHONPATH`・`PYTHONMALLOC`・`PYTHONUTF8`・`PYTHONIOENCODING`など)の効果は、比較の前提の外にする(2026-11-11 22:24・22:31、2026-11-12 00:28の決定)。旧版の子がこれらで落ちるときも、Rustの子は動き、originを実際に確かめて答える。
- 旧版の子のファイルは、読めるかだけを見る。中身が同じ配布物の物であることは、製品へつなぐ単位が確かめる。
- 設定とスクリプトの比較で、控えのファイルが開く前後で替わったときの拒否は、旧版と Rust 版の比較では通せない(比較器の`UNREACHABLE`)。
- 長い1語では、OSのパスの上限を超える接尾辞を開かない。判定は変わらない。

#### 比較のジョブ(R4P-2)

- R4P-1の必須ジョブ`r4p`・`r4p-universal`の中で、R4P-1の比較器の次に流す。ジョブの上限は25分である(足した時は20分のままだった)。
- 流し方・件数・時間は [testing.md](testing.md#r4p-2の比較)、APIは [native/README.md](../native/README.md#許可の仲介の判定の残りr4p-2)、CIの入口は [native/ci/README.md](../native/ci/README.md#r4p-1の必須比較と検査用実行物)に記す。

### review-guardの土台とstart・take・seal(R4V-1)

[Issue #590](https://github.com/Yuki-Maeda-valour/workflow/issues/590)で、旧`review-guard.py`(以下、旧版。レビューした物・検査した物・commitする物が同じかを確かめるスクリプト)の土台と3コマンドを、開発用Rustソースへ移した。
製品CLIの登録表・help・既存の呼出元・配布物・版・`CHANGELOG.md`は変えていない。未登録・未配布であり、コマンドは製品の登録表にも配る実行物にも入っていない。

- 移した物: 安全なファイルの読み書き・`git`と`grep`の起動・記録の形・対象の集合の取り方・`start`・`take`・`seal`と、8コマンド全部の引数の解析(誤りの文とhelpを含む)。
- R4V-1で移していない物: 残りの5コマンド(`verify`・`run-checks`・`attest`・`finalize`・`pr-evidence`)の本体と、製品への接続。
  - このうち4コマンドは[R4V-2](#review-guardのverifyattestfinalizepr-evidencer4v-2)、`run-checks`は[R4V-3](#review-guardのrun-checksr4v-3)で移した。今は、8コマンドとも本体がある。
- 旧版は、移植では変えていない。今の旧版は1,501行で、SHA-256は`12a02062cbf9d89970bd9decae0a4031ed30a13a64caf77187ecd3264688ead1`である。比較器は、この値と違えば比較の前に止まる。
  - R4V-1〜3の節の行番号は、移した時の1,450行の版(`99da0094…`)の番号である。今の番号は、Rustの注釈と`native/ci/review_guard_fixtures/`の一覧にある。
- 契約の正本は、Issue #590の本文と、[review-protocol.md](../plugins/dev-workflow/skills/do-task/references/review-protocol.md)の「review/commit 照合」である。R4V-2・R4V-3へ渡す入口の表・ファイルの分担・受領書の形は、この節も正本である。
- Rustの標準出力・標準エラー・終了コード・作ったファイルは、旧版と同じにする。差は、下の「決定の当て方」と「認めた差」の表にあるものだけである。
- `#418`・`#506`(旧版の不具合のIssue)は、この移植では直していない。旧版と同じ動きのままである。

#### 単位の分け方と、移した範囲(R4V)

| 単位 | 旧版の行 | 中身 |
|---|---|---|
| R4V-1(#590) | 1〜899・1379〜1450と、`check_current`の一部 | 土台・`start`・`take`・`seal`・8コマンドの引数 |
| R4V-2(#591) | 902〜1064・1302〜1376 | `verify`・`attest`・`finalize`・`pr-evidence` |
| R4V-3(#592) | 1067〜1299 | `run-checks`(品質コマンドの実行と、出力の値を伏せる処理) |

旧版の行と、移した先(`native/crates/cli/src/commands/review_guard/`)の対応:

| 旧版の行 | 中身 | 移した先 |
|---|---|---|
| 28〜47 | 固定の値・`GuardError` | `mod.rs` |
| 50〜166 | 安全な読み書き(`open_directory`〜`create_bytes`) | `files.rs` |
| 169〜188・241〜262・1431〜1434 | `git`・`excluded_paths`・`compile_excludes` | `child.rs` |
| 191〜238 | 管理ルートとパスの検査 | `paths.rs` |
| 265〜477・615〜629・690〜711 | 作業ツリー・index・tree・無視の規則・タスクMD・品質入口の一覧 | `collect.rs` |
| 480〜534・799〜813 | `digest_json`・`current`・`observation`・`binding`・`print_state` | `state.rs` |
| 537〜581・632〜676 | 記録の書き込みと読み取り | `store.rs` |
| 584〜612 | `precheck`・`public_path` | `precheck.rs`・`paths.rs` |
| 679〜687・714〜768 | 本文ダイジェスト・本文の出どころ | `source.rs` |
| 771〜796・816〜868・871〜899 | `start`・`take`・`read_context`・`seal` | `start.rs`・`take.rs`・`seal.rs` |
| 908〜910・983〜987・999〜1000・1016〜1025・1045〜1053 | `check_current`のうち、本文の状態の遷移が無い`pre-stage`が通る所 | `check.rs` |
| 1379〜1450 | 引数の表・`main` | `args.rs`・`mod.rs` |

```mermaid
flowchart TD
  Z[時刻帯の確かめ] -->|壊れている| X2[呼出履歴・終了 1]
  Z --> A[引数の解析]
  A -->|誤り・help| X0[終了 2・0]
  A --> B[事前検査: 自分の実行物を子にして S3D の入口へ入る]
  B -->|拒否・時間切れ・実行物の変化| X1[ERROR・終了 2]
  B --> C{コマンド}
  C -->|run-checks| M[R4V-3 の節の図]
  C -->|R4V-2 の 4 つ| V[R4V-2 の節の図]
  C -->|start| S1[対象の集合を取る] --> S2[start.json を作る]
  C -->|take| T1[開始の記録を確かめる] --> T2[対象の集合を 2 回取って比べる] --> T3[manifest.json を作る]
  C -->|seal| L1[記録と今の集合を比べる] --> L2[レビュー入力を含めて、もう 1 回取って比べる] --> L3[manifest.json を置き換える]
  S1 & T1 & T2 & L1 & L2 -->|変化・不正| X1
```

#### 入口と部品の境界(R4V-1)

| 場所 | 受け持つこと |
|---|---|
| `cli/examples/review_guard_contract.rs` | 検査専用の入口。`R4V_CONTRACT_*`の環境変数(差し込み・上限・解析の結果の出力)を読む。`argv[0]`が`diff-snapshot.sh`に完全に一致するときだけ、`main`の最初でS3Dの入口へ入る。先頭の引数が`--review-guard-check-process`に完全に一致するときだけ、[監督の子の入口](#監督の子の入口r4v-3)へ入る(R4V-3で足した) |
| `cli/src/commands/review_guard/` | 本体。製品の登録表には入れない。検査専用の環境変数を読まない |
| `cli/src/commands/environment_guard/subcommand_args.rs` | サブコマンドを持つ旧`argparse`の再現の本体。引数の表を渡して使う。表に依らない(#615でS2Eの下へ移した) |
| `platform/src/review_guard.rs` | 事前検査の子の起動(`run`。シェルを使わず、`PATH`も探さない)。フォルダの一覧(`Listing`)は、#615で`platform/src/listing.rs`へ移した |
| `native/ci/check_review_guard.py`ほか | 旧版との比較器・変異(わざと入れる不具合)を流す入口・場面と固定の期待(`review_guard_fixtures/`) |

- 値・JSON・文字・例外・出力の部品はS2Eのもの、`git`と`grep`の起動はR4Nの`publish_guard::run`、本文ダイジェストはR4Aのもの、事前検査の中身はS3Dのものを使う。どれも変えていない。
- `subcommand_args.rs`と`platform/src/review_guard.rs`は、R4V-1の時点では、既存の部品を変えずに新しく書いた。前から在る部品と重なる引数の解析とフォルダの一覧は、#615で1か所へまとめた([コマンドをまたいで使う共通の部品](#コマンドをまたいで使う共通の部品615))。
  - `subcommand_args.rs`を書いた理由: 8サブコマンド・繰り返せる引数・必須・選択肢・整数・既定値の全部を、変更なしで扱える部品が無かった。
  - `platform/src/review_guard.rs`の`run`を書いた理由: 標準入力を継ぎ、標準出力と標準エラーの両方を受け取り、3番以上の記述子を渡さない起動の部品が無かった。R4V-3の`run-checks`は、この部品ではなくR4Qの部品を使う。
  - `Listing`を書いた理由: S2Eの`environment_guard::scan_dir`は、開いてすぐ読む。そのため、旧版の`os.scandir`と同じ所(開いた後・読む前)に、差し込みの地点を置けなかった。

#### 契約の要点(R4V-1)

| 区分 | 要点 |
|---|---|
| 失敗の変換 | 旧版の`main`が捕まえる型(`GuardError`・`OSError`・`SubprocessError`・`ValueError`・`KeyError`・`TypeError`)は、`ERROR: <文>`と終了2。`binascii.Error`は`ValueError`の下位の型として捕まえる。ほかの例外は呼出履歴と終了1、`KeyboardInterrupt`は`SIGINT`で終わる |
| 読み取り | 親をルートから1段ずつ、リンクをたどらずに開く。1件64 MiB・15秒まで。開く前・開いた後・読んだ後・名前での取り直しの4回で実体を比べ、最後に親フォルダも比べる |
| 書き込み | 新しいファイルは権限0600で、在れば失敗する開き方をし、`fsync`する。記録のフォルダは0700。在るファイルを上書きしない |
| `manifest.json`の置き換え | `seal`だけが行う。`.review-guard-<24桁の16進>`へ書いてから置き換える。失敗しても、この一時ファイルは消す |
| 機密 | 機密指定のファイルと、無視されたファイル(`.gitignore`・`.gitattributes`を除く)の中身を読まない。indexとtreeにすでにある値だけは、旧版と同じく記録に残す。標準出力と標準エラーには出さない |
| 子の起動 | 起動するのは`git`・`grep`と、自分の実行物(事前検査)だけ。上限は`git`と`grep`が30秒、事前検査が120秒。`bash`と`python3`は起動しない。`run-checks`だけは、ほかに計画の品質コマンドと、コピーを作る`git`も起動する([R4V-3](#review-guardのrun-checksr4v-3)) |
| 相互の読み取り | 旧版が作った記録とRustが作った記録の、どちらを読んでも同じ判定になる |
| スタック | 本体は128 MiBのスタックを持つ別スレッドで動く。旧版の再帰の上限まで入れ子のJSONを読むためである |
| 入れ子の深さ | 字下げのJSONを書くとき(`store.rs`の`encode`)に止まる深さの境目は、本家CPython 3.10.11で動かした旧版と同じである(R4V-2で直した)。境目は、Pythonの版で変わりうる |
| ↳ 比較で確かめる範囲 | `seal`の件(`F-depth-seal-*`)が書く側(`encode`)を確かめるのは、最後に書ける段の3件だけである。1段越えた3件は、旧版もRustも記録を読む側で止まる。1段越えた書く側は、`attest`の20件が確かめる |
| 時刻帯 | `main`の最初に、時刻帯のファイルを読んで確かめる(R4V-2で足した)。旧版が`import time`で読む時点と同じで、引数の解析より前である。壊れていれば、8コマンドとも呼出履歴と終了1で止まる |

境界の印(本体の無いコマンドを、決まった1行と終了コード99で止める仕組み)は、もう無い。R4V-1の時点では5コマンドが止まり、R4V-2とR4V-3が本体に置き換えた。

#### 安全の性質(R4V-1)

実行物の取り直し(差し替わった実行物の結果を、合格にしないための確かめ):
- 事前検査の子は、自分の実行物である。起動の直後に、その装置・番号・大きさ・更新時刻・変更時刻を控える。
- 子を起動する直前と、子が終わった後に取り直す。1つでも違えば、`ERROR: 自分の実行ファイルが起動の後に変わった`と終了2で止まる。消えていれば、確かめられない理由を出して終了2で止まる。
- Linuxでは、最初の控えを、動いている実体(`/proc/self/exe`)の装置・番号とも比べる。`/proc`が無いときとMacでは、この比べを省く。
- 見つけられない場面は2つある。
  - Macと`/proc`の無いLinuxで、起動してから控えを取るまでの間に差し替えたとき。
  - 親フォルダの改名やリンクの張り替えで差し替え、確かめの間に元へ戻したとき。実行物の変更時刻が変わらないためである。
- 旧版は、隣のスクリプトの差し替わりを確かめずに動かす。だから、この限界があっても、旧版より弱くはならない。

回収した番号へ信号を送らない:
- 直接の子を回収した後は、その番号へ信号を送らない。回収の記録と送信を1か所(`Direct`)で管理し、回収を記録した後は、送信の関数が何もしない。
- 回収できない子は、成功にしない。

上書きしない・途中の実行を成功にしない:
- 上書きは`seal`の`manifest.json`だけである。リポジトリの外やリンクの先へ書かない決まりも、旧版と同じである。
- `SIGINT`は、ファイルと子の呼び出しの前後・標準出力へ書く前・`main`から返る直前に確かめる。届いていれば、一時ファイルを消してから信号で終わる。

`SIGCHLD`(子の終わりを親に知らせる信号)を無視した起動:
- 旧版は、子の終了コードを受け取れず、失敗した子を成功と読む。Rustは最初に既定へ戻し、本当の終了コードを読む。戻せなければ、`ERROR: 子の終わりを受け取れない`と終了2で止まる。
- 子へ渡る扱いは次のとおりで、比較器が固定の期待と照らす:

| 起動 | 事前検査の子へ渡った扱い | `git`と`grep`へ渡った扱い |
|---|---|---|
| 旧版(無視して起動) | 無視 | 無視 |
| Rust(無視して起動) | 既定 | 既定 |
| 両方(ふつうの起動) | 既定 | 既定 |

- 子が全部成功する`start`・`take`・`seal`は、扱いが違っても、旧版と結果が完全に一致した。
- Rustが子へ既定で渡すのは、意図どおりである(R4V-1の単位の判断。2026-12-28)。
  - 無視を渡すと、事前検査の子(S3Dの部品)が、正常なリポジトリでも`git の呼び出しに失敗した(終了コード 127)`と終了20で止まる(2026-12-28にLinuxで測った)。
  - S3I-C(#476)の`config-check`と`compare`が使う`wait_for_children`は、自分は既定へ戻し、子へは無視を渡す。自分を既定へ戻す点は、R4Vも同じである。
  - 子へ渡す扱いだけは変えた。正常な流れを旧版と一致させるほうを採ったためである。

#### R4V-2とR4V-3へ渡す入口

名前と受け渡す値を、R4V-1で固定した。値の型は`PyValue`・`PyDict`(旧版の辞書と同じ、キーの順と型を保つ値)、失敗は`PyException`である。

| 入口(`review_guard::`) | 受け取る値 → 返す値 | 使う単位 |
|---|---|---|
| `Guard` | 1回の実行の状態: 差し込み・上限・環境・`task_source`・`task_root`・標準出力と標準エラー。旧版の2つの大域変数に当たる | 2・3 |
| `seal::read_context(guard, args)` | 引数 → `Context { root, saved, patterns }` | 2・3 |
| `check::check_current(guard, args, context)` | 引数と`Context` → 一致したか(`bool`) | 2・3 |
| `state::current(guard, root, task, reviews, patterns)` | → 今の対象の集合(`PyDict`) | 2 |
| `state::observation(data)`・`state::digest_json(value)` | 辞書 → 比べる欄だけの辞書・64桁の値 | 2・3 |
| `store::load_json(guard, path, expected, label)` | パスと呼び出し側が持つsha256 → 辞書。sha256の指定が無ければ、旧版と同じ文で止まる | 2・3 |
| `store::dumps_indented(value)`・`store::b64encode(raw)`・`store::b64decode(text)` | → 字下げ2のJSONの文字(最後の改行なし)・文字・生バイト | 2・3 |
| `store::safe_output(guard, path, root)` | 出力先の確かめ → なし | 2・3 |
| `store::output_json(guard, path, data, root, label)` | → 書いた生バイトのsha256 | 2・3 |
| `files::read_regular(guard, path, label)`・`files::create_bytes(guard, path, raw)` | → 生バイト・なし | 2・3 |
| `files::sorted_names(guard, site, path)` | フォルダのパス → 名前の一覧(文字番号の順)。中で`platform`の`listing::Listing`を使い、差し込みの地点`site`は「開く」までを囲む | 2・3 |
| `paths::public_path(guard, root, path, patterns, label)`・`paths::rel_path(root, path, label)` | → なし・相対パス | 2・3 |
| `child::git(guard, cwd, args, input, missing_ok)`・`child::excluded_paths(guard, paths, patterns)` | → 標準出力・当たったパスの集合 | 2・3 |
| `source::checked_digest(guard, raw)` | 生バイト → 本文ダイジェスト(`PyValue`)。差し込みの地点`BODY_DIGEST`を通る。旧版の`body_digest`の呼び出し(R4V-2では978行)を移すときは、こちらを使う | 2 |
| `source::body_digest(raw)` | 生バイト → 本文ダイジェスト。差し込みの地点を通らない計算だけの関数で、`checked_digest`が中で使う | — |

`check::check_current`の分担:
- R4V-1は、`--task-transition`・`--expected-task`・`--expect-task-sha256`のどれも無い(空文字も無いとみなす)`pre-stage`だけを書いた。
  - 中身は、`seal`を済ませていない記録の拒否・今の集合の取り直し・記録との比べ・レビュー入力の比べである。
  - 比べる前に、両方の`ignored`から、`commit_paths`と対象のMDを除く(旧版の1016〜1018行)。
  - 遷移が無いのに`--expected-task`か`--expect-task-sha256`があれば、旧版と同じ`task 遷移の無い期待バイト指定`で止まる。
- 残り(遷移・`stage`・`commit`・根拠の読み取り)は、[R4V-2](#review-guardのverifyattestfinalizepr-evidencer4v-2)が`check.rs`に足した。関数の名前と受け渡す値は変えていない。
- R4V-3は`check.rs`を変えていない。`run-checks`に`--mode stage`・`--mode commit`・`--task-transition`を付けた場面も、R4V-3が比較に足した。

#### R4V-2とR4V-3のファイルの分担

| 単位 | 書くファイル | 触らないファイル |
|---|---|---|
| R4V-2 | `verify.rs`・`attest.rs`・`finalize.rs`・`evidence.rs`・`check.rs`・`review_guard_fixtures/r4v2_*` | `run_checks.rs`・`mask.rs`・`review_guard_fixtures/r4v3_*`・土台のファイル |
| R4V-3 | `run_checks.rs`・`mask.rs`・`review_guard_fixtures/r4v3_*` | `verify.rs`・`attest.rs`・`finalize.rs`・`evidence.rs`・`check.rs`・`review_guard_fixtures/r4v2_*`・土台のファイル |

- 上の表の`.rs`と`mod`の宣言は、R4V-1で置いた。空の枠は、もう残っていない。
- R4V-2とR4V-3は、管理担当が認めた範囲で、この表の外のファイルも変えた([R4V-2が変えた物](#分担の表から変えた物r4v-2)・[R4V-3が変えた物](#分担の表から変えた物r4v-3))。

両方が足すファイルと、足す場所:

| ファイル | R4V-2 | R4V-3 |
|---|---|---|
| 境界の印の場面と、機種ごとの固定の件数 | `r4v2_cases.py`の4コマンドの分を、本体の場面へ替えた | `r4v3_cases.py`の`run-checks`の分を、本体の場面へ替えた |
| Macの2つのジョブへの割り当て(`PARTS`・`PART_OVERRIDES`・`EXPECTED_PART_COUNTS`。[手順](#r4vのciの形)) | `r4v2_cases.py`の3つの表 | `r4v3_cases.py`の3つの表 |
| 固定の期待`expected/` | `r4v2.json` | `r4v3.json` |
| CIの上限(`native.yml`・`build.py`・`check_workflow.py`・`test_native_ci.py`) | 後に確定した単位が、合計で測り直して1回だけ変える | 同じ。測り直した結果、上限は変えない(Macの分け方だけを変えた。[R4V-3のCI](#ciの分け方r4v-3)) |
| `inject.rs` | `sites::r4v2`の一覧 | `sites::r4v3`の一覧 |
| `examples/review_guard_contract.rs` | `verify`の代わりの検査専用の口を消し、R4Hの部品`host_check`を読み込んだ | 末尾の「R4V-3の取り込み」の塊でR4Qの部品`check_process`を読み込み、`main`の最初に監督の子への分かれ道を足した |
| `check_review_guard.py` | 変えない(3つの`r4v<番号>_cases.py`を読み、件数を足し上げる) | `--part`の分ける数の表`PART_SPLITS`と、本ごとの件数を出す1行と、`thin`の件の一部を2本目へ回す`split_number`と、Macだけの件`C-child-state`を足した |
| 旧版への差し込み | `r4v2_wrap.py`に書く。共通の`wrap.py`が読む | `r4v3_wrap.py`に書く。共通の`wrap.py`が読む |
| 文書のR4Vの節 | 「R4V-2」の小さい節を足した | 「R4V-3」の小さい節を足した |

- 土台のファイルを直す必要が出たら、直さずに管理担当へ質問する。

#### 受領書の形(R4V-3が書き、R4V-2のattestが読む)

受領書は、`run-checks`の結果のJSONである。旧版の1288〜1299行と1316〜1323行のとおりに固定する。

| 項目 | 値 |
|---|---|
| `kind` | 文字列`direct-checks` |
| `review_binding_sha256` | 記録の同じ名前の値 |
| `clean_checkout` | `true` |
| `plan_sha256` | `--expect-checks-sha256`の値(計画のJSONの生バイトのsha256) |
| `results` | 計画の順の配列。空にしない。時間切れの後のコマンドは入らない |
| ↳ `name`・`argv` | 計画の値のまま(文字列・文字列の配列) |
| ↳ `exit_code` | 整数。時間切れのときは`null`で、`error`に`timeout`を足す |
| ↳ `stdout_sha256`・`stderr_sha256` | 伏せる前の出力の全体のsha256 |
| ↳ `recovery_method`・`recovery_scope` | 回収の方式と、確かめた範囲 |
| ↳ `kept_output` | 失敗したコマンドだけ。`stdout`・`stderr`ごとに`file`(名前だけ)・`sha256`(残した中身)・`total_bytes`・`kept_from_byte` |

- 書き方は、保存するJSONの形(キーの順に並べる・字下げ2・ASCIIだけ・最後に改行)と同じである。`store::output_json`を使う。
- 受領書のsha256は、改行を含むファイルの生バイトの全体から取る。`CHECKS_SHA256=<値>`の行で標準出力に出す。
- `attest`が確かめるもの:
  - 呼び出し側が持つsha256・`kind`・`review_binding_sha256`。
  - `clean_checkout`が真偽値の真で、`results`が空でない配列であること。
  - 各`name`が文字列、`argv`が配列、`exit_code`が整数(真偽値は不可)か`error`が`timeout`であること。
- 承認の記録では、全部の`exit_code`が0でなければ止まる。
- 見本を`review_guard_fixtures/receipts/`に3つ置いた。`review_binding_sha256`などの、場面ごとに変わる値は差し込み欄にしてある。R4V-2は`attest`の入力に、R4V-3は出力の形の期待に、同じ見本を使う。

| 見本 | phase | 旧版の`attest`の結果 |
|---|---|---|
| `success`(全部成功) | `implementation` | 終了0・`EVIDENCE_SHA256=` |
| `failed-implementation`(失敗あり・時間切れあり) | `implementation` | 終了2・`直接検証結果が揃っていないか失敗している` |
| `failed-hold`(失敗あり・時間切れあり) | `hold` | 終了0。区分は`UNAPPROVED` |

#### 決定の当て方(R4V-1)

全コマンド共通の決定(#400)を、次のとおり当てた。

| 決定(日時) | R4V-1での当て方 |
|---|---|
| 外部の道具(2026-11-11 23:19) | `git`と`grep`は、旧版と同じ引数・環境・標準入力・順番で起動する。旧版の`bash`と隣のスクリプトの代わりに、自分の実行物を子にする |
| ↳ `bash`か隣の`diff-snapshot.sh`が無い配置 | 旧版は事前検査を動かせず、終了2で止まり、記録を作らない。Rustは事前検査を行って動く。比較器の14件(`B-layout-*`)で確かめる。Rustの終了コード・出力・作った記録・`git`と`grep`の起動の列が、ふつうの配置の旧版と同じことを比べる(環境の`PATH`だけは除く)。事前検査が拒む物と承認の要る物は、この配置でも同じ文で止まり、記録を作らない |
| ↳ `task-digest.py`の読み込み | 旧版を`-B`なしで起動すると、`create-task/scripts/__pycache__`を作る。Rustは作らない。比較は`-B`で流す |
| 旧スクリプトと標準ライブラリの表示(2026-11-11 17:58〜22:38) | 旧版の文の中の`review-guard.py`と`diff-snapshot.sh`のパスを、固定の名前にする。時間切れの文は`Command '['bash', 'diff-snapshot.sh', '--cwd', …]' timed out after 120 seconds`と出す。呼出履歴の途中の行は、下の「認めた差」のとおり比べない |
| 起動の失敗の`Current thread`(2026-11-11 17:45) | 値は伏せ、位置と形だけを比べる |
| 文字コードと、閉じた標準の入出力(2026-11-11 22:24・2026-11-12 08:55) | 文字コードはUTF-8に固定する。起動時に閉じた0〜2は、Rustの標準の初期化が`/dev/null`で開き直す。旧版は、文をもう片方の口へ出す。この差は、固定の期待で確かめる3件(`I-stderr-close-error`・`I-stderr-close-usage`・`I-stdout-close-help`)だけである。どれもファイルは作らない。終了コードは、使い方の誤りで標準エラーが閉じているときだけ違う(旧版は1、Rustは2)。ほかの2件は同じである |
| `PYTHON*`・信号・時間の上限(2026-11-11 22:31・2026-11-12 00:28) | 旧版は`-I`を付けずに起動する。`PYTHONUNBUFFERED`・`PYTHONINTMAXSTRDIGITS`・`PYTHONOPTIMIZE`・不正な`PYTHONHASHSEED`は、旧版の出力を変えるので再現する。ほかは比較の前提の外。時間の上限は、検査専用の差し込みで短くして確かめる |
| 書き込みの途中の失敗(2026-11-12 00:28・00:35)・資源の上限(2026-11-12 00:42) | `RLIMIT_FSIZE`と`/dev/full`は比べる。記憶域と記述子の不足で決まる境目は、比較の前提の外 |
| 利用者の登録情報(2026-11-11 16:13のU6) | S2Eの決定をR4V-1〜3にも当てる(2026-12-27の管理担当の決定)。`HOME`が無く、LDAPなどにだけ登録された利用者では、旧版は進み、LinuxのRustは止まる。LDAPの実環境は未確認 |
| ↳ 登録情報を引けないとき | 必ず止まり、記録を作らない。`XDG_CONFIG_HOME`があっても、ホームの場所を先に求める。旧版は`RuntimeError`の呼出履歴と終了1で、Rustも終了1である。文だけを変えて「`HOME`を設定すれば進める」と書く |
| Macの環境変数(2026-11-12 02:41) | `__CF_USER_TEXT_ENCODING`は比較から外す |
| 競り合い(2026-11-12 06:58) | 差し込みで順序を決めて、全部を比べる。時点を決めない`SIGINT`は、`start`・`take`・`seal`の3件で、各版に20回ずつ送る。結果が、下の表の種類のどれかに入ることを確かめる。回数は記録するだけで、合否には使わない |

#### 時点を決めないSIGINTの結果の種類(R4V-1)

| 種類 | 旧版 | Rust | 中身 |
|---|---|---|---|
| 信号で終わった | 認める | 認める | `SIGINT`で終わる。標準出力は、ふつうの出力の途中までである |
| 終わった後に届いた | 認める | 認める | 終了0で、出力と記録がふつうの起動と同じ |
| Pythonの起動の途中 | 認める | 認めない | 旧版のスクリプトに入る前に、`KeyboardInterrupt`と終了1で止まる。出力と記録は無い |
| Pythonが終わりの処理で信号を捨てた | 認める | 認めない | 終了0で、出力と記録はふつうの起動と同じ。標準エラーに`Exception ignored in`が出る |
| 信号で終わり、一時ファイルが残った | 認める | 認めない | `.review-guard-<24桁の16進>`が残る |
| 二重に閉じて、信号が隠れた | 認める | 認めない | 終了2で、標準出力は無い。標準エラーは、`ERROR: `で始まり`[Errno 9] Bad file descriptor`で終わる1行だけ |

- 旧版だけに認める種類は4つである。
  - 「Pythonの起動の途中」と「Pythonが終わりの処理で信号を捨てた」は、旧版のスクリプトの外で起きる。
  - 「信号で終わり、一時ファイルが残った」と「二重に閉じて、信号が隠れた」は、旧版のスクリプトの後始末の隙間で起きる。
- 「二重に閉じて、信号が隠れた」は、旧版の`open_directory`(68〜72行)で起きる。閉じた直後に信号を受けると、後始末が同じ番号をもう一度閉じる。そのエラーが`KeyboardInterrupt`を隠す。
  - 2026-11-12の06:58と08:55の決定の範囲で、旧版だけに認める(R4V-1の単位の判断。2026-12-28)。
- 記録は、正しい中身の物だけを認める。例外は空の`start.json`で、両版で認める。`start`は最後の名前へ直に書くので、書く前に止まると空のファイルが残るためである。
- どの種類にも当てはまらない結果は、不合格にする。

#### 認めた差(R4V-1)

表に無い差は、次の2つを両方満たすときだけ、件数を固定した比較に入れて認める。
- (a) 旧版の側が、異常終了・毎回変わる結果・壊れたデータのどれかである。または、違いが文の字面だけである。
- (b) Rustの側で、安全のための判定が弱くならない・機密のファイルが出ない・指定と違う場所へ書かない・指定と違うコマンドを起動しない。

| 差 | 件 | 理由 |
|---|---|---|
| 実行中に実行物が消えた・変わったとき、Rustは止まる | `B-exe-<変化>-<時点>`の8件(`B-exe-unchanged`は旧版と一致を比べる件で、含まない) | 差し替えを見つける確かめを省かない(2026-12-27の管理担当の決定)。Rustが厳しい側 |
| `SIGCHLD`を無視した起動で子が失敗したとき、旧版は進み、Rustは止まる | `B-sigchld-precheck-refused`・`B-sigchld-precheck-killed`・`B-sigchld-git-fails`の3件 | 旧版は失敗を見落とす。Rustが厳しい側(2026-12-27の管理担当の決定)。R4V-2・R4V-3でも同じ扱いにする。Rustが進む側の差は認めない。例外は、[R4V-3で認めた1種類](#決定の当て方と認めた差r4v-3)だけである |
| 欄の型が違う記録を読んだときの文 | `F-start-type-*`・`F-state-type-*`の222件のうち、旧版が止まる184件 | 壊れたデータ。両版とも出力とファイルを残さずに止まり、終了コードと、`git`と`grep`の起動の列が同じことを比べる。比べないのは文だけである。旧版が進む38件は、Rustも同じ結果になることを全部比べる |
| `quality_paths`に数と文字列が混ざった記録を読んだときの文 | `F-start-item-quality_paths-mixed`の1件 | 旧版の文は、型の名前の順が実行ごとに変わる(R4V-1の単位の判断。2026-12-28。上の(a)と(b)に当たる)。両版とも終了2で止まり、記録を作らない。どちらの文も、出うる2通りのどちらかであることを確かめる |
| 捕まえない例外の呼出履歴の、途中の行(ファイル名・行番号・ソースの行)を、Rustは出さない | `tracebacks.json`のうち、R4V-1の75件 | 違いは文の字面だけ(R4V-1の単位の判断。2026-12-27)。比べるものは下のとおり |

Linuxと動きが違う件は、Macだけの期待を5件に固定した(`r4v1_cases.py`の`MAC_ONLY`)。終了値は、Intel Macの旧版の実測である(run 52145169357)。#593を直した版は、`--part`なしの全件がMac 2機種で合格した(Intelはrun 52479189867・2026-12-29。Apple Siliconはrun 52678641171・2026-12-30)。
- `SIGCHLD`を無視した起動の3件: Macでは、旧版も子の失敗を受け取って終了2で止まる。差が無いので、ふつうの比べにした。
- `B-launch-unreadable-cwd`・`B-launch-unreadable-parent`: Macでは、旧版も終了2で止まる。文は両版で同じなので、ふつうの比べにした。
- Macだけ文が違うという認めた差(`B-launch-unreadable-*`の4件)は、#593で無くなった。

型の違う記録のうち、次の303件は差を認めない。文まで全部、旧版と同じことを比べる:
- `take`と`seal`へ渡す記録の、一覧の要素と本文の出どころの値の型が違う90件(`F-start-item-*`・`F-state-item-*`。上の表の1件を除く)。
- `check_current`へ渡す記録の、欄か要素の型が違う213件(`F-check-type-*`・`F-check-item-*`・`F-check-set-*`)。

呼出履歴で比べるもの:
- 見出しの行・最後の行(例外の名前と文)・区切りの文・その順・前後の行は、全バイトを比べる。
- 旧版の途中の行に、狙いの関数の名前があることを確かめる。
- Rustが、見出しと最後の行の間に、余分な行を出さないことを確かめる。
- 呼出履歴を認める件は、`review_guard_fixtures/tracebacks.json`に固定した。一覧に無い件で、どちらかが呼出履歴を出せば、不合格にする。

`grep`の標準エラーは、旧版は`/dev/null`へ向け、Rustは受けてから捨てる。結果に出ない内部の作りなので、差に数えない。

#### 配布の前に利用者へ確かめる項目(R4V)

- `SIGCHLD`を無視して起動したとき、Linuxの旧版は子の失敗を見落として進み、Rustは止まる。Macの旧版は、2機種とも止まった。
- `HOME`が無く、利用者がLDAPなどにだけ登録されているとき、旧版は進み、LinuxのRustは止まる。`HOME`を設定すれば進める。LDAPの実環境は未確認である。
- `SIGCHLD`を無視してLinuxで`run-checks`を起動すると、品質コマンドを起動できたときは、旧版は必ず止まる。Rustは、本当の終了値で受領書を書く(R4V-3で足した)。
- 先頭の引数に`--review-guard-check-process`を渡すと、旧版は引数の誤りと終了2で止まる(`-h`も付けると、ヘルプと終了0)。Rustは、監督の子として動く(R4V-3で足した)。
- Macで、Rustは環境変数`__CF_USER_TEXT_ENCODING`の値を伏せず、旧版より少なく伏せる([差の中身](#旧版より少なく伏せる差r4v-3)。R4V-3で足した)。

確かめるのは、この5件である。

#### R4VのCIの形

- 比較は`build`・`verify-universal`に入れず、必須ジョブ`r4v`(`build`の後の4機種)と`r4v-universal`(`combine`の後のMac 2機種)で流す。R4V-2・R4V-3も、この1組を使う。
- Macだけ、比較を2つのジョブに分ける(2026-12-28の管理担当の決定)。`r4v`のMac 2機種は`thin`、`r4v-universal`は`universal`の分を流す。Linuxの`r4v`は分けず、全件を流す。
  - 両方で流す群: A・B・J。`thin`だけ: C・E。`universal`だけ: D・F・G・H・I。
  - MacのCIは、Mac共通の実行ファイルで全件を流していない。R4V-1の確定する版の`--part`なしの全件は、CPUごとの実行ファイルで、Mac 2機種とも合格した(run 52188602902・2026-12-28)。比較器・場面・Rustを変えたら、確定の前にもう1回ずつ手で流す。Intelは同じ実行ファイルの全部の本で、Appleは同じPRに入れる後の単位の回で代えてよい([条件](testing.md#r4v-1のmacの比較の分け方))。
  - 比較器自身の検査は、`thin`の1本目だけが流す。ほかの本は、同じ機種のその本に任せる。
  - `thin`と`universal`のそれぞれを何本に分けるかは、`check_review_guard.py`の表`PART_SPLITS`が決める。Intel Macは`thin` 2本・`universal` 3本、Appleは1本ずつである([R4V-3で決めた](#ciの分け方r4v-3))。
- どちらも`mac-tools`を待つ。旧版がGNUの`grep`と`bash`を使うためである。
- `r4v`は、2回のビルドの`review_guard_contract`が同じことを`cmp`で確かめ、1回目のビルドだけで比べる(#516の形)。
- 変異はCIで流さず、手元で流す。
- `distribution`は、2つの検査の成功も待つ(#603)。

R4V-2・R4V-3が、自分の場面をMacの2つのジョブへ割り当てる手順:
1. 自分の`r4v<番号>_cases.py`の表`PARTS`に、自分の単位の群を足す。ほかの単位の表と、比較器の本体は変えない。比較器が、3つの単位の表を集める。
2. 群ごとに、`both`(両方)・`thin`・`universal`のどれかを書く。件数や並び順では割らない。
   - `both`にできるのは、比較器の`SHARED_GROUPS`にある群(A・B・J)だけである。ほかの群を`both`にすると不合格になる。
   - 1つの群の中で分けたいときだけ、件の名前を`PART_OVERRIDES`に書いて上書きする。
3. 同じファイルの固定の件数を直す。全件は`EXPECTED_COUNTS`、`thin`・`universal`ごとは`EXPECTED_PART_COUNTS`である。
4. 比較器を流す。割り当ての漏れと、決めた群のほかの重なりは、不合格になる。
5. Intel Macで群ごとの時間を測り、2つのジョブの時間が近くなるように割り当てを見直す。
6. CIの上限を決め直す。直すのは、後に確定した単位が1回だけである(上の「両方が足すファイル」の表)。
7. 確定の前に、`--part`なしの全件を、Mac 2機種で1回ずつ手で流す。Intelは同じ実行ファイルの全部の本で、Appleは同じPRに入れる後の単位の、確定する版の1回で代えてよい。Appleが合格するまで、そのPRを開かない([条件](testing.md#r4v-1のmacの比較の分け方)。1回だけの例外も同じ所に書いた)。

比較の手順・件数・時間は [testing.mdのR4V-1の比較](testing.md#r4v-1の比較)、APIは [native/README.md](../native/README.md#review-guardの土台とstarttakesealr4v-1) にある。

### review-guardのverify・attest・finalize・pr-evidence(R4V-2)

[Issue #591](https://github.com/Yuki-Maeda-valour/workflow/issues/591)で、旧`review-guard.py`(旧版)の4コマンドを、開発用Rustソースへ移した。未登録・未配布である。
製品CLIの登録表・help・既存の呼出元・配布物・版・`CHANGELOG.md`・旧版は変えていない。
土台・共通の決定・CIの形・受領書の形は、[R4V-1の節](#review-guardの土台とstarttakesealr4v-1)が正本である。この節には、R4V-2で足した物だけを書く。
Intel Macの2本は合格した(2026-12-28)。Appleは、#592の版でまとめて流し、R4V-2の場面の不一致は0件だった(2026-12-30。[時間と、PRを開く条件](testing.md#r4v-2の時間))。

- `verify`: 今の対象が、レビューした記録と同じかを答える。
- `attest`: レビューの返答と受領書(検査の結果を書いたJSON)を確かめて、根拠のファイルを作る。
- `finalize`: 完了か保留を書き込んだ後の、タスクの本文を作る。
- `pr-evidence`: commitの後に、PRの本文へ貼る検証の文を出す。

```mermaid
flowchart TD
  R["read_context<br/>記録を、呼び出し側が持つ sha256 で読む"] --> C{check_current}
  C -->|遷移の指定あり| X["根拠を読み、期待する本文を作り直して<br/>渡された本文と全バイトで比べる"]
  C -->|遷移なしの stage か commit| P["根拠を読む"]
  C -->|遷移なしの pre-stage| N["今の集合を取り直す"]
  X -->|pre-stage| N
  X -->|stage か commit| P
  P --> N
  N --> M{記録と同じか}
  M -->|いいえ| B["verify: 不一致・終了 1<br/>ほかの 3 つ: 誤り・終了 2・ファイルなし"]
  M -->|はい| O["4 コマンドの本体"]
```

#### 移した範囲と移した先(R4V-2)

| 旧版の行 | 中身 | 移した先(`review_guard/`) |
|---|---|---|
| 902〜926・983〜996・999〜1053 | indexの期待値・期待する本文の確かめ・`compare`と`check_current`の残り | `check.rs` |
| 929〜939・1356〜1376 | 根拠の読み取り(`evidence`)・`pr-evidence` | `evidence.rs` |
| 942〜980・1342〜1353 | 本文の変換(`final_bytes`)・`finalize` | `finalize.rs` |
| 1056〜1064 | `verify` | `verify.rs` |
| 1302〜1339 | `attest` | `attest.rs` |

段階(`--mode`)ごとに比べる物:

| 段階 | 記録と比べる物 | 加えて比べる物 |
|---|---|---|
| `pre-stage` | 17欄(`observation`)の全部とレビュー入力 | なし |
| `stage` | 17欄から`head`・`head_tree`・`index_tree`・`index`を除いた13欄とレビュー入力 | 機密のパスのindexが元のHEADと同じ・indexがcommitの候補とちょうど同じ・HEADとtreeが動いていない |
| `commit` | `stage`と同じ | 機密のパスとindexは`stage`と同じ・HEADのtreeが候補と同じ・HEADの親が、記録のHEADただ1つ |

- 遷移(完了か保留への書き換え)があるときは、対象のMDの名前と中身が、期待する本文のとおりに変わったことも比べる。権限は変わらないことを比べる。
- 外部の本文(Issueなど)では、遷移の後もタスクの名前は変わらない。

#### 安全の性質(R4V-2)

次の5つは、弱くなる差を1件も認めない。

1. レビューの後・検査の後に対象が変わったことを、旧版と同じだけ見つける。index・commitの親・tree・機密のパスのindex・タスクの遷移を含む。
2. 記録・根拠・受領書・返答・期待する本文の改竄と取り違えを、呼び出し側が持つsha256で見つける。在るファイルを上書きしない。
3. 承認の無い物・途中で止まった検査・別の対象の受領書を、合格として通さない。
4. 機密指定のファイルの中身と、個人の情報を、公開用の文に出す範囲を、旧版より広げない。
5. 旧版が作った物とRustが作った物の、どちらを読んでも同じ判定になる。

- 根拠は、使うたびに読み直してsha256と照らす。前の回に読んだ値を使い回さない。
- 比べた後の作業ツリーの変化は、旧版も見つけない。Rustも同じである。

#### 決定の当て方と認めた差(R4V-2)

[R4V-1の決定の表](#決定の当て方r4v-1)と、[差を認める2つの条件](#認めた差r4v-1)を、そのまま当てる。R4V-2で足した物は次のとおり。

| 差 | 件 | 当てる決定と理由 |
|---|---|---|
| `SIGCHLD`を無視した起動で`git`が失敗したとき、旧版は進み、Rustは終了2で止まってファイルを作らない | `B-sigchld-git-fails-verify`・`-attest`・`-finalize`・`-pr-evidence`の4件(Linuxだけ) | R4V-1と同じ(2026-12-27の管理担当の決定)。Rustが厳しい側。Macの旧版は子の失敗を見落とさないので、差が無い |
| 捕まえない例外の呼出履歴の、途中の行を、Rustは出さない | `tracebacks.json`のうち、R4V-2の80件(`F-*-json-deep`が3件・`F-depth-*-over`が23件・`I-broken-zone-*`が17件〈Macで流すのは9件〉・`I-sigint-*`が37件) | R4V-1と同じ。違いは文の字面だけ。どの件も、合格や成功に見える終わり方をしないことを確かめる |
| 時刻帯の3種類(下の表) | 比較の前提の外 | #550・#565と同じ決定を当てた(2026-12-28の管理担当の回答)。Rustの単体テストの固定の期待だけで確かめる |

書き込みか出力が始まった後に`SIGINT`が届く17件は、旧版でもファイルか成功の行が残る。この17件だけは、両版とも`SIGINT`で終わり、出力と残るファイルが同じことを確かめる。名前は`r4v2_lines.json`の`after_output`に固定した。

時刻帯の3種類:

| 入力 | Rustの動き |
|---|---|
| 型が0個の時刻帯のファイル | 必ず`RuntimeError: invalid GMT offset`と終了1で止まり、ファイルを作らない。旧版はCライブラリの決まっていない場所を読むので、終わり方が機械で変わりうる |
| 月の番号が表を越える規則(`M14.5.6`など) | R4Hの部品の値(表の外は0)を使う |
| 略称にNULも続きも無いファイル | R4Hの部品の値を使う。日付の欄に略称は出ない |

- 時差が48時間を越えるファイルと、略称がUTF-8でないファイルは、差を認めない。8コマンドで旧版と比べる。
  - 48時間を越える9件は、LinuxでもMac 2機種でも、旧版と一致した。
  - 略称がUTF-8でない8件は、Linuxだけで流す。Macの旧版は、このファイルでも止まらずに進む。それだけではMacの確かめが減るので、両版が同じに進むことを比べる`I-odd-zone-*`の8件を足した。Macでの略称はUTF-8でない物で、時差は0以外である。`run-checks`の1件は、R4V-2の時点ではRustの側を境界の印で照らした。R4V-3が、ふつうの比べへ替えた([説明](testing.md#r4v-2の比較))。
- 根拠の`record_date`は、実行した機械の現地の日付である。LinuxはR4Hの部品で`TZ`・`TZDIR`・`/etc/localtime`を読み、MacはOSの関数を使う。

#### 差し込みの地点(R4V-2)

`inject.rs`の`sites::r4v2`に4つ足した。旧版の側は`r4v2_wrap.py`にある。

| 地点 | 場所(旧版の行) | 対象のパス |
|---|---|---|
| `evidence` | 根拠を読む関数の前後(929) | 読む根拠のファイル |
| `final_bytes` | 本文の変換の前後(942) | なし |
| `compare` | 比べの前後(999) | なし |
| `attest:today` | 現地の日付を取る所の前後(1337) | なし |

集合の取り直し・書き込み・出力の地点は、R4V-1の物を使う。

#### 分担の表から変えた物(R4V-2)

[分担の表](#r4v-2とr4v-3のファイルの分担)の外で変えた物は次のとおり。2026-12-28に、管理担当が認めた。

| 変えた物 | 理由 |
|---|---|
| `mod.rs`: `Hooks`の`verify`(検査専用の代わりの本体)を消した | 本物の`verify`で同じ場面を流せるため |
| `mod.rs`: `main`の最初に、時刻帯の確かめ(R4Hの`import_time`)を足した | 旧版は、壊れた時刻帯では8コマンドとも引数を読む前に止まる。直す前のRustは進み、`start`が記録を作った |
| `store.rs`: `encode`の、入れ子の深さの数え方を直した | 直す前は、旧版の`attest`が書ける990段の配列で、Rustが止まった。決まりは[契約の要点](#契約の要点r4v-1)の「入れ子の深さ」にある |
| `examples/review_guard_contract.rs`・`build.py`・`test_native_ci.py`: R4Hの`host_check`を読み込み、その単体テストを`--skip`で外す | 時刻帯の部品を使うため。外したテストは、`r4h_contract`で全部流れる |
| `tracebacks.json`: R4V-2の80件を足した | 上の「認めた差」のとおり |
| `mutations/r4v1.json`: `check-binding-type`の1件の、当てる先を`verify.rs`へ移した | 前の当て先(検査専用の口)が無くなったため。狙いの場面と件数は変えていない |
| 文書のR4Vの節のうち、事実でなくなった行 | 境界の印と`check_current`の分担が変わったため |

- 土台の2つの直し(`encode`と`import_time`)だけを入れた版で、R4V-1の場面を流し直した。比較の全件(5,088件)は合格し、変異165件の生き残りは0件だった(2026-12-28・Linux。[時間](testing.md#r4v-2の時間))。

比較の手順・件数・時間は [testing.mdのR4V-2の比較](testing.md#r4v-2の比較)、APIは [native/README.md](../native/README.md#review-guardのverifyattestfinalizepr-evidencer4v-2) にある。

### integrate-guardの土台とcheck・exclude・worktree(R4M-1)

[Issue #605](https://github.com/Yuki-Maeda-valour/workflow/issues/605)で、旧`integrate-guard.py`(以下、旧版。レビュー済みの作業ブランチへ取り込み先をmergeし、入った物を確かめるスクリプト)の土台と、リポジトリを変えない3コマンドを、開発用Rustソースへ移した。
製品CLIへの登録・配布・版・`CHANGELOG.md`・旧版・既存の呼出元は変えていない。コマンドは製品の登録表にも配る実行物にも入っていない。

- 移した物: 引数(6コマンド全部)・`git`と`grep`の起動・取り込みの照合・作業ツリーとJSONの安全な読み取り・`check`・`exclude`・`worktree`。
- 一緒に移した物: 機密のパスの一覧を作る`secret-profiles.py --cwd <フォルダ> [--ref <SHA>]…`。独立した部品`secret_profiles`にした。診断が使う`inspected`と`check`の差し込み口は移していない。
- この単位で移していない物: `merge`・`stage-resolved`・`commit`の本体と、originの確かめ。[R4M-2](#integrate-guardのmergestage-resolvedcommitr4m-2)(#606)で移した。
- 今の旧版は1,077行で、SHA-256は`ce5c14a601adf87f455edee6cd9f6766715efde12aa7225ae6131cfd7247becd`である。R4M-1・R4M-2の節の行番号は、移した時の993行の版(`541d66af…`)の番号である。旧`secret-profiles.py`のSHA-256は`5f0b2dbb4ebbe48bbbab45745b666b29f3e76700c914efbbf598baf453b45794`である。比較器は、どちらかが違えば比較の前に止まる。
- 契約の正本は、[integration.md](../plugins/dev-workflow/skills/ship-task/references/integration.md)の§4と、Issue #605の本文である。
- Macの比較は、IntelとAppleの2機種とも、`--part mac`の1,876件のうち1,869件(認めた差の38件を含む)が合格し、不一致は0件である。残りの7件は、OSがUTF-8でない名前を拒んだので未実施である。その後のMacの全件とMac共通の実行ファイルの結果は、[R4M-2の節](#integrate-guardのmergestage-resolvedcommitr4m-2)にある([R4M-1の実測](testing.md#r4m-1のmac))。

```mermaid
flowchart TD
  X["integrate_guard_contract(検査専用の入口)"] --> A{"argv[0]"}
  A -->|diff-snapshot.sh| S["S3Dの部品"]
  A -->|secret-profiles.py| P["secret_profiles"]
  A -->|ほか| M["時刻帯・引数・--dir・時間の環境変数の確かめ"]
  M -->|"merge・stage-resolved・commit"| Z["R4M-2で移した本体"]
  M -->|"check・exclude・worktree"| C["事前検査の後に、照合の本体"]
  C -->|"自分の実行物を子にする"| S
  C -->|"excludeだけ"| P
```

#### 移した範囲と移した先(R4M-1)

移した先は、書いていなければ`native/crates/cli/src/commands/integrate_guard/`である。

| 旧版の行 | 中身 | 移した先 |
|---|---|---|
| 1〜85・920〜993 | 定数・失敗の型・出力・`main` | `mod.rs`(引数の表は`args.rs`) |
| 88〜111・121〜126 | 子の起動・事前検査 | `child.rs` |
| 129〜169・233〜239(`tree_entries`)・267〜339・496〜497 | `git`の出力の読み取り・取り込みの照合 | `readers.rs`・`mod.rs` |
| 174〜228 | 除外の判定・glob(パスの型)からERE(`grep`の正規表現)への変換・除外の列 | `secrets.rs` |
| 344〜477 | 作業ツリーとJSONの読み取り・中身の照合 | `files.rs`(番号の計算は`sha1.rs`) |
| 828〜915 | 3コマンドの本体 | `check.rs`・`exclude.rs`・`worktree.rs` |
| 旧`secret-profiles.py` | 機密指定の部品 | `../secret_profiles/`(既定の指定・和集合・commitの中のprofileの読み取りは、#615から`core`の`s3d_profile/union.rs`) |

`secret_profiles/process.rs`の`docstrings_removed`・起動と終わり方の処理と、`integrate_guard/child.rs`の`Executable`は、既存の部品を変えずに新しく書いた。`review_guard/`の部品とほぼ同じ処理だが、文と控える時点が違うので、#615でもまとめずに残した([残した物](#まとめずに残した物615))。

#### 契約の要点(R4M-1)

| 区分 | 要点 |
|---|---|
| 終了値 | 0(成功)・1(拒否か失敗)・2(引数)・4(機密の重なり)。3(レビューが要る)は`merge`だけなので、R4M-2で移した |
| 出力 | 標準出力にJSONの1行、標準エラーに失敗の文を出す。欄の順と、失敗のときに残る欄は旧版と同じ |
| 時刻帯 | 引数を読む前に、時刻帯のファイルを確かめる。壊れていれば、6コマンドとも呼出履歴と終了1で止まる。`secret_profiles`も同じ |
| 起動する外部の道具 | `git`と`grep`だけ。`bash`と`python3`は起動しない |
| 自分の実行物を子にする所 | 事前検査・EREへの変換・機密指定。`argv[0]`が`diff-snapshot.sh`か`secret-profiles.py`と完全に一致するときだけ、子の入口に入る |
| 子の環境 | `grep`のほかの子に、`GIT_NO_LAZY_FETCH=1`・`GIT_TERMINAL_PROMPT=0`・`GIT_LITERAL_PATHSPECS=1`を付ける。`grep`には`LC_ALL=C`だけを足す |
| 時間の上限 | `git` 30秒・事前検査120秒・EREへの変換30秒・`grep` 30秒・機密指定30秒。機密指定の中の`git`は10秒 |
| 大きさの上限 | 作業ツリーの1ファイル64 MiB・JSON 16 MiB・profile 1 MiB |
| 並べ替え | Pythonの文字番号の順。UTF-8でない名前では、バイト列の順と違う |
| SHA-1 | gitの番号と合わせるための計算である。セキュリティの用途には使わない。外部の部品は足さず、`sha1.rs`に書いた |

境界の印(まだ移していないコマンドが止まるときの、終了99の1行)は、R4M-2で消した。今は、どのコマンドも終了99で終わらない。

#### 安全の性質(R4M-1)

次の6つは、弱くなる差を1件も認めない。

1. 旧版が拒否する入力を、Rustが成功にしない。例外は、下の表の「道具」と「PyYAML」の10件だけである。
2. `--reviewed-sha`・`--base-sha`・JSONのファイルのSHA-256の照合を省かない。
3. 除外は増やす向きだけを許す。前の指定を落とさず、並べ替えない。
4. 機密指定のファイルを開かない。
5. リポジトリを変えない。`git status`がindexの時刻の控えを書き直すことがあるのは、旧版と同じ`git`の動きである。
6. 旧版とRustのどちらが作ったJSONでも、もう一方が読んで同じ判定になる。

- 自分の実行物は、起動の前に装置・番号・大きさ・時刻を控え、子の前と後で照らす。変わっていれば止まる。
- 子の標準エラーは利用者へ出さない。認証の入ったURLを含むことがあるためである。
- `SIGCHLD`(子の終わりを親に知らせる信号)を無視して起動されたら、既定へ戻して、子の本当の終了値を読む。

#### YAMLの深い入れ子の1段の差の直し(#605)

`project-profile.yml`に約490段の入れ子があるとき、境目の1段だけ、旧版は拒否し、Rustは成功にしていた。R4M-1の中で直した。管理担当の決定は2026-12-29の2回で、1回目は1か所、2回目は残りの4か所を許した。

- 原因: Rustの深さの数え方が、旧版(PyYAML 6.0.3)の呼び出しの重なりより浅かった。
- 直した所: 下の表の、数え方の5か所。ファイルは`native/crates/core/src/s3d_profile/legacy_scanner.rs`の1つだけで、`legacy_parser.rs`と`parser_budget.rs`は変えていない。

| 場所 | 前 → 後 | 旧版の呼び出しの重なり(括弧は、数え始めの関数からの段) |
|---|---|---|
| 引用符の無い値の後の改行 | +3 → +4 | `scan_plain` → `scan_plain_spaces`(1)→ `scan_line_break`(2)→ `prefix`(3)→ `len`(4) |
| 引用符の文字列の中の、2 つ目以降の改行 | +4 → +5 | `scan_flow_scalar` → `scan_flow_scalar_spaces`(1)→ `scan_flow_scalar_breaks`(2)→ `scan_line_break`(3)→ `prefix`(4)→ `len`(5)。1 つ目の改行は `scan_flow_scalar_breaks` を通らないので +4 のまま |
| `\|` と `>` の文字列 | +3 → +4 | `scan_block_scalar` → `scan_block_scalar_ignored_line`(1)→ `scan_line_break`(2)→ `prefix`(3)→ `len`(4)。改行が無くても、`scan_block_scalar_indentation`(1)→ `get_mark`(2)→ 型の呼び出し(3)→ `Mark.__init__`(4)で同じ |
| `%` を含むタグ | +5 → +7 | `fetch_more_tokens` → `fetch_tag`(1)→ `scan_tag`(2)→ `scan_tag_uri`(3)→ `scan_uri_escapes`(4)→ `get_mark`(5)→ 型の呼び出し(6)→ `Mark.__init__`(7) |
| 後で key になりうる項目が残っているとき | +1 → +2 | `need_more_tokens` → `stale_possible_simple_keys`(1)→ 行番号の比較(2)。項目が無ければ比較をしないので +1 のまま |

- 動きが変わる物: R4M-1の入口と、**S3D(`diff-snapshot.sh`の移植。#605の時点では未配布)**。
- 動きが変わらない物: 配布済みの`loop-state`。52の形・640点で、直す前と後の出力と終了値が同じだった。
- 再発を見つける物: `core`の単体テスト5本(原因ごとに1本)と、比較の群K(42の形・6つの入口・506件)。
- 違いの数: 境目の広い測定1,888件で、直す前は148件、直した後は0件。乱数で混ぜた3,377件でも0件だった。
- 終わりの線: 「旧版が拒否してRustが成功」がまた見つかったら、1段ずつ直さずに、管理担当へ質問する。
- 直した版の確かめは [testing.md](testing.md#yamlの直しの確かめr4m-1) にある。

#### 決定の当て方(R4M-1)

全コマンド共通の決定(#400)を、次のとおり当てた。

| 決定(日時) | R4M-1での当て方 |
|---|---|
| 外部の道具(2026-11-11 23:19) | `bash`か、隣の`diff-snapshot.sh`・`secret-profiles.py`が無い配置では、旧版は止まり、Rustは動く |
| PyYAML(#400のD5・2026-12-25) | PyYAMLが無い環境では、profileがあると旧版は止まり、Rustは読む。同じ入力で、PyYAMLがある旧版とRustが一致することも確かめる |
| 呼出履歴の表示(2026-11-11 17:58〜22:38・17:45) | パスは固定名にする。途中の行はRustが出さないので比べない。見出しと最後の行は全バイトを比べる |
| 文字コード(2026-11-11 22:24・2026-11-12 08:55) | UTF-8に固定する |
| `PYTHON*`・信号・時間(2026-11-11 22:31・2026-11-12 00:28) | `PYTHONUNBUFFERED`・`PYTHONINTMAXSTRDIGITS`・`PYTHONOPTIMIZE`・不正な`PYTHONHASHSEED`は再現する。ほかは比較の前提の外 |
| 書き込みの失敗(2026-11-12 00:28・00:35)・資源の上限(00:42) | `/dev/full`と閉じたパイプは比べる。記憶域と記述子の不足で決まる境目は、比較の前提の外 |
| Macの環境変数(2026-11-12 02:41) | `__CF_USER_TEXT_ENCODING`は比較から外す。子が書いた控えでは、R4Rと同じ条件を満たす旧版の1行だけを外す。Rustの同じ控えにもあるときは、外さずに比べる |
| 競り合い(2026-11-12 06:58) | 差し込みで順序を決めて全部を比べる。時点を決めない`SIGINT`は3コマンドに20回ずつ送り、結果の種類の範囲で比べる |
| 時刻帯の3種類(2026-12-29の管理担当の決定) | [R4V-2の表](#決定の当て方と認めた差r4v-2)の3種類は、比較の前提の外。Rustの単体テストの固定の期待で確かめる。ほかの壊れた時刻帯は旧版と比べる |

時点を決めない`SIGINT`の結果の種類は、[R4V-1の表](#時点を決めないsigintの結果の種類r4v-1)と同じである。
`worktree`の旧版だけは、「二重に閉じて、信号が隠れた」が別の形になる。終了1で、標準エラーが`作業ツリーの中身が HEAD と違う`になる。

#### 認めた差(R4M-1)

件の名前は、`integrate_guard_fixtures/`の`accepted.json`と`refused.json`に固定した。増えても減っても不合格になる。

| 差 | 件(Linux) | 当てる決定と理由 |
|---|---|---|
| 道具か隣のスクリプトが無い配置で、旧版は止まり、Rustは成功する | 7件(`B-layout-no-bash-*`・`-no-snapshot-script-*`・`-no-secret-script-exclude`) | 上の「外部の道具」 |
| PyYAMLが無い環境で、旧版は止まり、Rustは成功する | 3件(`B-layout-no-yaml-exclude`・`F-no-yaml`・`F-no-yaml-of-ref`) | 上の「PyYAML」 |
| 実行中に実行物が消えた・変わったとき、旧版は成功し、Rustは止まる | 28件(`B-exe-*`) | R4Vの決定(2026-12-27)と同じ。Rustが厳しい側 |
| `SIGCHLD`を無視した起動で子が失敗したとき、旧版は進み、Rustは止まる | 7件(`B-sigchld-*`) | R4Vの決定(2026-12-27)と同じ。旧版は失敗を見落とす |

- 権限0の作業場所か、権限0の親の下からの起動の差(`I-cwd-unreadable-*`・`I-cwd-parent-unreadable-*`)は、S3Dの部品が原因だった。[Issue #593](https://github.com/Yuki-Maeda-valour/workflow/issues/593)で直り、R4M-2の分も合わせた12件を、ふつうの比べへ戻した(2026-12-30。Macも、2機種の全件で合格した〈2026-12-31〉)。
- 上の表の件数は、R4M-1の分である。R4M-2で足した件は [R4M-2の表](#認めた差r4m-2) にある。
- 旧版が拒否してRustが成功する件は、2つの表の件のほかに0件であることを、比較器が確かめる。
- Linuxで`SIGCHLD`を無視して起動した`worktree`は、両版とも`途中の merge が残っている`で必ず止まる。差は無い。
- Macだけの期待を持つ件が19件ある。2機種とも、期待と一致した([実測と直した所](testing.md#r4m-1のmac))。

#### R4M-2へ渡す入口

R4M-2(#606)は次の関数を使った。引数の型を広げたのは`rev_parse`だけである。足した物は [R4M-2の節](#移した範囲と移した先r4m-2) にある。

| 渡す物 | 使い方 |
|---|---|
| `mod.rs`の`Guard`・`Limits` | 1回の実行の状態と上限。`net`は、値の確かめだけを済ませてある。使うのはR4M-2である |
| `mod.rs`の`Stop`・`Failure`・`Guard::finish` | 失敗と成功の終わり方。`Stop`は終了値・`result`・`reason`・欄を持つので、終了3も表せる |
| `child.rs`の`git`・`git_rc`・`own` | 足す引数と上限を受け取る。`own`は、`argv[0]`の名前を渡して自分の実行物を起動する。originの確かめの子にも使う |
| `child.rs`の`precheck`と、`Guard`の`child_status_lost` | `merge`で終了1を答えとして使う所も、Linuxではこの控えを見て、旧版と同じ拒否にする |
| `readers.rs`の`verify_integration` | 最後の引数`parents`で、親を確かめるかを選ぶ |
| `readers.rs`の`rev_parse`・`commit_exists`・`tree_entries`・`merge_bases`・`raw_diff`・`status_entries`・`merge_head` | そのまま使う |
| `secrets.rs`の`secret_globs`・`extend_columns`・`excluded_paths` | `secret_globs`は、commitを渡さない形でも使える |
| `files.rs`の`read_entry`・`read_json_file`・`content_mismatches` | そのまま使う |

#### 比較のジョブ(R4M-1)

- 比較は`build`・`verify-universal`に入れず、必須ジョブ`r4m`(`build`の後の4機種)と`r4m-universal`(`combine`の後のMac 2機種)で流す。
- Linuxは全件、Macは`--part mac`の一覧だけを流す。一覧は`integrate_guard_fixtures/mac_cases.json`に固定した。Macの2つのジョブは同じ一覧を流し、実行ファイルだけが違う。
- どちらも`mac-tools`を待つ。旧版がGNUの`grep`と`bash`を使うためである。
- `distribution`は、2つの検査の成功も待つ(#603)。変異(わざと入れる不具合)はCIで流さず、手元で流す。
- Macの分は、まとめたジョブの表(#603)に入れた。Intelは`mac-intel-tools-2`(`r4m`)と`mac-intel-tools-3`(`r4m-universal`)、Appleは`mac-apple-tools-2`(2つとも)で流す。Intelは比較1回が24分なので、2つを同じジョブに入れず、ほかの操作とも混ぜない。

比較の手順・件数・時間は [testing.mdのR4M-1の比較](testing.md#r4m-1の比較)、APIは [native/README.md](../native/README.md#integrate-guardの土台とcheckexcludeworktreer4m-1) にある。

### integrate-guardのmerge・stage-resolved・commit(R4M-2)

[Issue #606](https://github.com/Yuki-Maeda-valour/workflow/issues/606)で、旧`integrate-guard.py`(以下、旧版)の、リポジトリを変える3コマンドを、開発用Rustソースへ移した。これで、旧版の6コマンドが検査専用の入口で全部動く。
製品CLIへの登録・配布・版・`CHANGELOG.md`・旧版・既存の呼出元は変えていない。コマンドは製品の登録表にも配る実行物にも入っていない。

- 移した物: `merge`(取り込み先をmergeして、レビューが要るかを決める)・`stage-resolved`(解いた衝突をステージする)・`commit`(取り込みのcommitを作る)と、originの確かめ。
- 土台・安全の性質・決定の当て方は、[R4M-1の節](#integrate-guardの土台とcheckexcludeworktreer4m-1)のとおりである。この節には、足した物だけを書く。
- 旧版の動きを変えずに移した。旧版の不具合の修正は、この移植の範囲ではない。
- 契約の正本は、[integration.md](../plugins/dev-workflow/skills/ship-task/references/integration.md)の§4と、Issue #606の本文である。
- Macの比較は、2機種とも`--part mac`の2,020件のうち2,007件(認めた差の41件を含む)が合格し、不一致は0件である。残りの13件は、OSがUTF-8でない名前を拒んだので未実施である。5本目の束の版では、CPUごとの実行ファイルで、Macの全件6,237件も2機種で流した。6,224件(認めた差の75件を含む)が合格し、不一致は0件、未実施は同じ13件である。Mac共通の実行ファイル(`r4m-universal`)は、PR #625のCIで、`--part mac`の2,020件を2機種で流した。2,007件が合格し、不一致は0件、未実施は同じ13件である。Mac共通の実行ファイルでの全件は未実施である([実測](testing.md#r4m-2の時間とmac))。

```mermaid
flowchart TD
  M["merge"] --> F["前提の確かめ・originの確かめ・fetch"]
  F -->|"取り込む物が無い"| U["up-to-date・終了0"]
  F -->|"機密のファイルを両方が変えた"| X["secret-overlap・終了4"]
  F -->|"失敗"| E["終了1。mergeは始めない"]
  F --> G["git merge(commitはまだ作らない)"]
  G -->|"待つ間のSIGINT"| K["中断せずに終わる。途中の状態が残りうる"]
  G -->|"終わった・失敗・時間切れ"| H["1回目のMERGE_HEADの確かめ"]
  H -->|"確かめ自身の失敗・SIGINT"| K
  H -->|"MERGE_HEADが無い"| N["中断せずに終了1"]
  H -->|"MERGE_HEADがある"| V["事前検査・機密・差分の確かめ"]
  V -->|"衝突・祖先が複数・差分が違う"| R["needs-review・終了3。途中の状態を残す"]
  V -->|"失敗・時間切れ(git mergeの時間切れも)・SIGINT"| A["git merge --abort の後に、終了1か4"]
  V -->|"変わりなし"| C["commitを作る・merged・終了0"]
  R --> S["stage-resolved(衝突したときだけ)"] --> T["commit"]
  R --> T
```

#### 移した範囲と移した先(R4M-2)

移した先は`native/crates/cli/src/commands/integrate_guard/`である。

| 旧版の行 | 中身 | 移した先 |
|---|---|---|
| 582〜775(`commit_merge`を除く) | `merge`の本体・中断・名前のぶつかり | `merge.rs` |
| 543〜577・624〜652・780〜823 | 結果のファイルの照合・commitの作成・`stage-resolved`・`commit` | `resolve.rs` |
| 480〜493・500〜501・514〜540 | 作業ツリーの状態・機密の照合・衝突の印 | `state.rs` |
| 242〜264 | indexの読み取りと要約 | `index.rs` |
| 67〜68 | 取り込みの`git`に足すオプション(`MERGE_FLAGS`) | `child.rs` |
| 114〜118 | originの確かめの子の起動 | `child.rs`の`origin_repo` |
| 504〜511 | originの判定 | `origin.rs` |

- originの確かめは、R4N(#546)の部品を子として起動する。R4Nの部品は変えていない。
- R4M-1が渡した関数のうち、引数の型を広げたのは`readers.rs`の`rev_parse`だけである。UTF-8でない`--base`を渡すため、文字列とバイト列の両方を受ける。今までの呼び出しの動きは変わらない。R4M-1の比較の全件で確かめた。
- R4M-1の部品には、次も足した。
  - `mod.rs`: `Stop`に足す欄と、処理中だった元の例外のつなぎ方。出力の深さと桁の上限。検査専用の入口が決める通信の上限。`check_branch`は、`--base`も確かめる`check_name`に変えた。
  - `child.rs`: 通信の上限を使う`net`・`net_rc`。
  - `secrets.rs`の`lines`を足し、`readers.rs`の`words`・`records`・`at_tab`をほかの部品から使えるようにした。

#### 契約の要点(R4M-2)

| 区分 | 要点 |
|---|---|
| 終了値 | 0(`up-to-date`・`merged`・`resolved`・`committed`)・1(拒否か失敗)・2(引数)・3(`needs-review`。`merge`だけ)・4(機密の重なり) |
| 起動する外部の道具 | 本体は`git`と`grep`だけ。originの子は、`git`と、送信先がsshの形のときの`ssh -G`を起動する。どちらも旧版と同じ |
| 自分の実行物を子にする所 | R4M-1の3つに、originの確かめを足した。`argv[0]`が`origin-repo.py`と完全に一致するときだけ、子の入口に入る |
| 時間の上限 | fetch・merge・中断・commitは`INTEGRATE_GUARD_NET_TIMEOUT`(既定120秒)、ほかの`git`は30秒、originの子は30秒 |
| 標準出力の欄 | どこで止まったかで、出る欄が変わる。欄に値が入る時点は旧版と同じ |

途中で止まったときに残る状態:

| 止まった所 | 残る状態 |
|---|---|
| fetchの後・`git merge`の前 | 取り込み先の参照だけが進む |
| `git merge`を待っている間の`SIGINT` | 途中の状態が残りうる。中断しない |
| 1回目の`MERGE_HEAD`の確かめ自身が、時間切れ・起動の失敗・`SIGINT`で止まった | 途中の状態が残る。中断しない |
| 1回目の確かめで、`MERGE_HEAD`が無かった | 中断せずに終了1。`git merge`が時間内に終わり、`HEAD`・ブランチ・追跡しているファイルが元のままなら、文は`取り込みを始められない(作業ツリーは変わっていない)`。ほかは`取り込みの途中の状態が残った` |
| `merge`の1回目の確かめの後から、commitができる前まで | `git merge --abort`で戻す。`SIGINT`と時間切れでも同じである。`git merge`自身の時間切れも、`MERGE_HEAD`があればここに入る |
| `needs-review`(終了3) | 途中の状態を残す。中断しない |
| 中断の失敗・中断の間の`SIGINT` | 途中の状態が残る。失敗なら終了1、`SIGINT`なら信号で終わる |
| commitができた後の失敗・`SIGINT`・時間切れ | 作ったcommitが残る。`MERGE_HEAD`がもう無いので、中断は何もしない |
| `stage-resolved`の`git add`の途中の失敗 | 前のパスはステージされたまま残る |
| `commit`が、commitを作る前に失敗した | 途中の状態が残る。中断しない |
| `SIGTERM`・`SIGKILL` | 後始末をしない |

- 表は、旧版の動きをそのまま移した物である。どの行も、残るindex・作業ツリー・`MERGE_HEAD`・参照を旧版と比べた。
- `SIGINT`で本体が終わるとき、起動の途中の子は、両版とも残ることがある。

#### 安全の性質(R4M-2)

R4M-1の6つに、次を足す。弱くなる差は1件も認めない。

1. 衝突の解消の後と、中身が変わった後に、レビューが要る印を消さない。`merge`の途中を残す所で、勝手に取り消さない。
2. 途中で止めたとき・信号・時間切れのときに残る状態が、旧版と同じである。例外は、認めた差の表の件と、その下の「両版とも止まるが結果が違う件」だけである。
3. 結果のファイルのSHA-256の照合を省かない。照合したバイト列を、そのまま読む。
4. 利用者の`git`の設定の扱いが、旧版と同じである。Rustが新しく外部のプログラムを起動しない。

R4M-1の安全の性質の5(リポジトリを変えない)は、`check`・`exclude`・`worktree`だけに当てる。

#### 認めた差(R4M-2)

差の種類は、R4M-1と同じである。新しい種類は無い。件の名前は、同じ`accepted.json`と`refused.json`に固定した。

| 差 | 足した件(Linux) |
|---|---|
| 道具か隣のスクリプトが無い配置で、旧版は止まり、Rustは成功する | 8件(`B-layout-no-*`) |
| PyYAMLが無い環境で、旧版は止まり、Rustは成功する | 1件(`B-layout-no-yaml-merge`) |
| 実行中に実行物が消えた・変わったとき、旧版は成功し、Rustは止まる | 28件(`B-exe-*`) |
| `SIGCHLD`を無視した起動で子が失敗したとき、旧版は進み、Rustは止まる | 2件(`B-sigchld-stage-precheck-refused`・`B-sigchld-commit-precheck-refused`) |

- R4M-1と合わせると、旧版だけが止まってよい件は19件、Rustだけが止まってよい件は65件である。ほかに0件であることを、比較器が確かめる。

R4M-2で足した`SIGCHLD`の件には、両版とも止まるが結果が違う物が、ほかに7件ある。どれも、Linuxで`SIGCHLD`を無視した起動で、子が失敗したときである。旧版は子の失敗を見落として先へ進み、後の確かめで止まる。Rustは失敗した所で終了1で止まる。
両版とも成功しないので、上の19件と65件には数えない。両版の結果を、別々の固定の期待と比べる。
道具か隣のスクリプトが無い配置でも、両版とも止まり、標準エラーの文だけが違う件がある(`B-layout-no-bash-*-refused`・`B-layout-no-origin-script-merge-refused`)。残る状態は同じである。

| 件(`B-sigchld-`の後ろ) | 標準エラーの文のほかの違い |
|---|---|
| `merge-precheck-refused` | 無い |
| `stage-add-first-fails`・`stage-add-second-fails` | 残るindexが違う。旧版は、失敗した`git add`の後のパスも、ステージか削除の記録をする。JSONの`problem_paths`に、残ったパスが入る(Rustは空) |
| `stage-remove-fails` | 残るindexは同じである。JSONの`problem_paths`に、残ったパスが入る(Rustは空) |
| `commit-write-tree-fails` | commitを作ってブランチを進めてから、終了1で止まる。Rustは何も変えない |
| `commit-commit-fails` | 無い |
| `commit-listing-fails` | 終了値が4、JSONの`result`が`secret-overlap`になり、`problem_paths`にパスが入る(Rustは1・`error`・空)。どちらも何も変えない |

- `git merge`の後に実行物が変わったときは、Rustも中断して、旧版の失敗と同じ状態に戻す。
- Linuxで`SIGCHLD`を無視して起動した`merge`は、両版とも必ず終了1で止まり、何も変えない。文は`途中の merge が残っている`である。事前検査が拒否したときだけ、Rustは先に事前検査の文で止まる。
- 旧版の事前検査の`bash`は、コマンドの出力を受けるために孫のプロセスを作る。Rustには、この孫が無い。
  - 事前検査の`git`の親へ`SIGINT`を送ると、違いが出ることがある。旧版ではその親が孫の`bash`のことがあり、そのときは続ける。Rustではいつも本体の直接の子なので、止まる。プロセスの作りの違いなので、比較の範囲の外とする。
  - 本体の直接の子に届いたときは、両版とも終了1で止まる。この形は比較に入れた。

比較の手順・件数・時間は [testing.mdのR4M-2の比較](testing.md#r4m-2の比較)、APIは [native/README.md](../native/README.md#integrate-guardのmergestage-resolvedcommitr4m-2) にある。

### コマンドをまたいで使う共通の部品(#615)

[Issue #615](https://github.com/Yuki-Maeda-valour/workflow/issues/615)で、別々のコマンドのRust版が持っていた4種類の処理のうち、下の図の範囲を、種類ごとに1か所へまとめた。動きは変えていない。ほかに残した物は[表](#まとめずに残した物615)にある。

```mermaid
flowchart LR
  S2E --> A[引数の解析]
  R4H --> A
  R4V --> A
  R4M --> A
  R4G --> P[子の起動]
  R4J --> P
  R4N --> P
  R4K --> U[機密指定の和集合]
  R4M --> U
  R4D4[R4D-4] --> U
  S3D --> U
  S2E --> L[フォルダの一覧]
  R4K --> L
  R4V --> L
```

R4M・R4V・R4P(originの確かめ)は、R4Nの包みを通して子を起動する。

| 部品(`native/crates/`の下) | 旧版の元 | 使う側の違いの渡し方 |
|---|---|---|
| `cli/src/commands/environment_guard/subcommand_args.rs` | サブコマンドを持つ`argparse` | 引数の表(`Table`・`Opt`)で渡す |
| `platform/src/r4g/process.rs`の`subprocess_run` | `subprocess.run` | 標準入力・時間の上限・環境・決めた実行ファイルを引数で渡す。起動の間のSIGINTを見るかは、列挙型`StartInterrupt`で渡す |
| `core/src/s3d_profile/union.rs` | `secret-profiles.py`の、入出力を持たない所 | gitへの問い合わせを関数で渡す |
| `platform/src/listing.rs` | `os.scandir(fd)` | 「開く」と「読む」を分け、1件ずつ呼ぶ側の関数へ渡す |

- `StartInterrupt`には既定値が無い。呼ぶ側は、SIGINTを見るか見ないかを必ず書く。
- R4JとR4Nは、`platform`の`issue_body`と`publish_guard`に、同じ名前の薄い包みを残した。`cli`の呼ぶ側は変えていない。

#### まとめずに残した物(#615)

| 種類 | 残した物 | 理由 |
|---|---|---|
| 引数の解析 | R4J・R4K・R4G・S2L・R4D-4・R4Qなど、ほかの`argparse`の再現 | 文字の型と返す物が違う |
| 子の起動 | S2Eの`spawn` | 配布済みの製品の中にある。ほかのfdを閉じる手段・信号のマスク・後始末が違う |
| 子の起動 | R4Cの`run_in_dir_with_executable` | 信号の処理の中で子を止めて回収する。寄せると、割込みの後に子が残りうる |
| 子の起動 | R4Vの`platform::review_guard::run` | 標準入力を継ぎ、回収できない子を誤りにする。ほかは終了値0にする |
| 子の起動 | R4VとR4Mの、実行ファイルの控え・失敗の変換・起動と終わり方 | 文・差し込みの口・控える時点が違う。まとめて減る行は少ない |
| 子の起動 | R4D-2b・R4Q・R4R・旧bashの子・標準ライブラリで起動する所 | 作業場所・セッション・上限などが、それぞれの旧版に合わせてある |
| 機密指定 | gitの起動と、失敗の文と終了値 | 環境・上限・文が、使う側ごとに違う |
| 機密指定 | 空のtreeかの判定と、object formatの答えの空白の扱い | 答えの読み方が、使う側ごとに違う。R4Kは0x0bを空白に数えない |
| 機密指定 | R4D-4の、今のprofileの読み取りと計画への足し方 | 予算と`EINTR`の扱いが違う。計画のJSONへ足す |
| 機密指定 | `core/src/loop_state/`の既定の3つと検査 | 旧`loop-state.py`の別の処理である |
| 一覧 | `loop_state.rs`の`DirectoryNames` | 配布済みの製品。Macでの先頭への戻し方が違う |
| 一覧 | `r4g/fs.rs`・`diagnostic.rs` | glibcの読み方を自前で再現している |
| 一覧 | `implement_agent.rs`・`r4e.rs` | `getcwd`の再現である。項目の番号を見て、途中で先頭へ戻す |
| 一覧 | `implement_guard.rs`の`tree_list` | 項目の種類も返し、先頭へ戻さない |

#### コピーを戻さないための検査(#615)

- `native/ci/scripts/test_shared_parts.py`は、まとめた処理の定義が、決めたファイルに1か所だけ在ることを確かめる。部品を足すときは、`DEFINITIONS`に1行足す。
- 部品を変えたら、`native/ci/shared_mutations.py`の変異を流し、使う側の全部が見つけることを確かめる。1つの側だけで見つかる変異は不合格になる。
- 機密指定の部品か旧版を変えたら、`native/ci/secret_union_cases.py --check`も流す。

流し方は[testing.mdの共通の部品の変異](testing.md#共通の部品の変異615)にある。

### CIのジョブの分け方とまとめ方(#603)

Mac の CI の待ちを減らすために、`build` を 3 つに分け、Mac の検査をまとめ、S3D の比較を同時に流す。検査は減らさない。
出典は [Issue #603](https://github.com/Yuki-Maeda-valour/workflow/issues/603) である。形・表・足す手順の正本は [CI の入口の説明](../native/ci/README.md#ciのジョブの分け方とまとめ方603)、S3D の同時実行は [testing.md](testing.md#s3dの同時実行603) にある。

決めたこと:
- `build` を、ビルドだけの `build`(操作 `build-only`)・`quality`・`build-probe` に分ける。
  - 後ろのジョブは、tar があれば始められる。前は、Mac Intel で 82.5 分の `build` が全部終わるまで待っていた。
  - 上限は、Mac Intel の見込み(計算。約 9 分・約 32 分・約 43 分)の 2 倍を 5 分単位に切り上げて、20 分・65 分・90 分にした。
- Mac の検査を、約 40 分までのジョブにまとめる。Mac は同時に 5 台までなので、件数が多いと割り当ての待ちと準備が増えるためである。
  - Linux の検査はまとめない。
  - 流し直しの単位は大きくなる。割り当ての回数が減ることと引き換えである。
- まとめたジョブは、表(`MAC_BUNDLES`)から作る。`check_workflow.py` は、表から作った形と完全に同じときだけ、1 操作 1 ジョブの形に開き、今までの検査を当てる。違えば不合格にする。
- `distribution` は、検査のジョブを全部待つ。前は、一部の比較を待たずに配布用の tar を作っていた。
- 手順の `if` は、まとめたジョブの `if: ${{ !cancelled() }}` だけを許す。1 つの検査が落ちても残りを流すためである。`if` を許す一般の決まりは足さない。
- 道具を入れる検査と入れない検査は、同じジョブに混ぜない。bash 4.0 以上の有無で比べ方が変わる比較があるためである。
- S3D の比較は、時間と信号を確かめない群だけを同時に流す。比較 1 回の上限(Linux 60 分・Mac 120 分)は変えない。

直す前の値と見込み(「直す前」は run 52217449335〈PR #598〉のジョブの時間を基にした計算。「まとめた後」も計算。「直した後」だけが実測):

| 形 | 全体の所要 | Mac の合計 | Mac の件数(Intel・Apple) |
|---|---|---|---|
| 直す前 | 264 分 | 1,056 分 | 40・40 |
| まとめた後(S3D が速くならない場合) | 215 分 | 1,017 分 | 17・14 |
| まとめた後(S3D が 1.3 倍の速さ) | 208 分 | 966 分 | 17・14 |
| まとめた後(S3D が 1.6 倍の速さ) | 197 分 | 933 分 | 17・14 |
| 直した後(実測。`r4k`・`r4v` を含む) | 未測定 | 1,079 分 | 19・16 |

- 「直した後(実測)」は、#603 を入れた PR #612 の run 52677720730 の値である。4 回に分けて流したので、流し直しのない全体の所要は未測定である。
- Mac 5 台を、この CI だけで使えた場合の値である。割り当ての失敗と、ほかの PR の待ちは入れていない。
- 「直す前」と「まとめた後」の行には、`r4k`・`r4v` を入れていない。見込みを作った時は、CI で測っていなかったためである。`r4v`・`r4v-universal` を足すと、機種ごとに 2 件増え、合わせて 35 件になる。
- R4X-5(#568)を足した後は、`review-agent` の 2 つを別のまとめたジョブにしたので、機種ごとに 1 件増え、合わせて 37 件になる。
- R4V-3(#592)で Intel Mac の `r4v` を 2 本、`r4v-universal` を 3 本に分けたので、Intel が 3 件増え、合わせて 40 件になる(Intel 23・Apple 17)。
- `r4m`・`r4m-universal`(#605)も、分と件数に入れていない。足すと Intel が 2 件、Apple が 1 件増え、上の R4X-5・R4V-3 の分と合わせて 43 件になる(Intel 25・Apple 18。2026-12-30 に `native.yml` を数えた)。
- `r4d4`・`r4d5` は、main に先に入った検査なので、件数と分に入れてある。
- 実測は [testing.md の時間の記録](testing.md#ciの時間の記録603) に書く。

### 配布しない PR で流す Mac の比較(#630)

配布しない PR では、Mac の「旧版との比較」を、変えた部品の分だけ流す。Mac の CI の待ちを減らすためである。
出典は [Issue #630](https://github.com/Yuki-Maeda-valour/workflow/issues/630) である。流す範囲・表の直し方・merge の条件・main の回を止める手順の正本は [CI の入口の説明](../native/ci/README.md#配布しない-pr-で流す-mac-の比較630) にある。

決めたこと:
- 配布の PR・main への push・手での起動は、全部を流す。Linux は、どの回でも全部を流す。
- 共通の部品を変えたときは、使う比較の全部ではなく、代表だけを Mac で流す。
  - 使う比較の全部へ広げると、過去の PR 5 件中 3 件で、今の時間の 6 割を超えたためである。
  - Mac でだけ、代表に選ばなかった比較が壊れる変更は、配布の PR か main の回まで見つからない。これを認めた(2026-12-31)。
- 表は手で書き、コードから読んだ依存と毎回照らす。表だけでは直し忘れに気づけず、依存だけでは代表を選べないためである。
- 迷う場合は、全部を流す。行の無いファイル・割り当てられない `build.py` の違い・途中の失敗は、どれも全部にする。
- PR が表を書き換えて、自分の比較を減らすことはできない。前からあるファイルには、main の表と PR の表の両方を当てる。
- 比べる相手は、CI が取ってきた今の main である。GitHub の出来事の記録にある main の SHA は、古いことがあるので使わない。
- `check_workflow.py` の今までの決まりは、選ぶ仕組みを外した「全部の形」に、1 つも緩めずに当てる。
- 飛ばされたジョブは、GitHub の画面では、選ばなかった物と前の失敗で飛ばされた物の見分けが付かない。`native-result` が、計画と照らして見分ける。
- `distribution` は、全部の回だけで動かす。
- main の全部の回は、次の PR で Mac が要れば止めてよい。止めた範囲は #400 に残し、配布の PR で確かめる。

採らなかった案:
- 手順の `if` だけで飛ばす案。Mac の機械を短い時間でも取り、`mac-tools` の飛ばしが Linux に伝わる問題も残る。
- 流す機種の一覧(`matrix`)を式で作る案。今の形の検査が、行を字面で読めなくなる。

設計から変えた所:
- `platform` の `fs` と `process` の代表は、設計の表では `s3d`・`r4g` だった。`r4g` はどちらも使わないと分かったので、`fs` は `s3d`・`d2`、`process` は `s3d`・`r4q` にした。
- 表の例外(`exceptions`)は、設計では 6 件だった。単体検査の 3 件は、比較が使わないファイルと正しく読めるようになったので、名前だけが出る 3 件に減った。
- `diff_snapshot` の代表に `d3-snapshot` を、`implement_guard` の代表に `d3-guard` を足した。設計の後に、D3(#626)のジョブができたためである。配る実行ファイルの比較なので、開発用の実行ファイルの比較とは別に流す。
- 旧版の診断のテスト(`scripts/test_diagnostic_*.py`)の 15 本は、`r4d5` が全部流すので、`r4d5` を流す側に入れた。
- 同じ名前のファイルが 2 つ以上あるときは、設計では全部を使うと数える。場面のフォルダの物だけは、名前を書いたフォルダに当たる物があれば、名前の出てこないほかの場面のフォルダの物を数えない。`cases.json` のような名前が、多くの比較にあるためである。名前を書いたフォルダは、中身の全部を使うと数える。
- `build.py` と `check_workflow.py` のトップで、読み込んだ時にほかの物を変えうる文の違いは、全部を流す理由にした。足してよいのは、名前を決めるだけの代入と関数・今ある名前を隠さない `import` と、名前の一覧への `+=`(`build.py` だけ)である。

### review-guardのrun-checks(R4V-3)

[Issue #592](https://github.com/Yuki-Maeda-valour/workflow/issues/592)で、旧`review-guard.py`(旧版)の`run-checks`を、開発用Rustソースへ移した。これで8コマンドとも本体がそろった。未登録・未配布である。
製品CLIの登録表・help・既存の呼出元・配布物・版・`CHANGELOG.md`・旧版は変えていない。R4Qの部品も変えていない。
土台・共通の決定・CIの形・受領書の形は、[R4V-1の節](#review-guardの土台とstarttakesealr4v-1)が正本である。この節には、R4V-3で足した物だけを書く。
Macの確かめは、2機種とも済んだ(2026-12-30。[時間と流し方](testing.md#r4v-3の時間))。

`run-checks`は、レビューした対象だけを検証用のフォルダへコピーし、計画の品質コマンドを流し、結果を受領書に書く。

```mermaid
flowchart TD
  A["timeout の検査・記録の読み取り・集合の比べ(1 回目)"] --> P["計画を sha256 と照らして読む・出力先が空いているか確かめる"]
  P --> K["一時フォルダを 2 つ作る<br/>clean(検証用のコピー)・checks(診断)"]
  K --> S["停止の信号の記録を始める"]
  S --> W["レビューした対象だけをコピーする<br/>git init・add・update-index・commit"]
  W --> L{次のコマンド}
  L --> R["R4Q の監督で流す<br/>前と後に、自分の実行ファイルが変わっていないか見る"]
  R -->|終了| L
  R -->|時間切れ| D
  L -->|もう無い| D["2 つのフォルダを消す"]
  R -->|回収を確かめられない・停止の信号・実行ファイルの変化| H["2 つのフォルダを残し、場所を文に出す<br/>終了 2・受領書なし"]
  D --> C{"集合の比べ(2 回目)"}
  C -->|違う| N["終了 2・受領書なし"]
  C -->|同じ| M["失敗したコマンドの出力を、値を伏せて残す"]
  M --> J["受領書を書く<br/>全部 0 なら終了 0・ほかは 1"]
```

#### 移した範囲と移した先(R4V-3)

| 旧版の行 | 中身 | 移した先(`review_guard/`) |
|---|---|---|
| 1067〜1078 | 隣の`check-process.py`の読み込み | 移さない。R4Qの部品`check_process`を直接使う |
| 1080〜1158 | 伏せる値の表と、値を伏せる処理 | `mask.rs`。旧版の中で使われない1行の関数`mask_output`は移さない |
| 1161〜1180 | 残す範囲と、残す出力のパス | `mask.rs`・`run_checks.rs` |
| 1183〜1299 | `run_checks` | `run_checks.rs` |

旧版の動きのうち、間違えやすい所(どれも同じにした):
- 計画のコマンドの形は、そのコマンドを流す直前に見る。1つ目を流した後に、2つ目の形の誤りで止まることがある。
- 時間切れの後は、残りのコマンドを流さない。
- 2回目の集合の比べは、フォルダを消した後に行う。出力を残すのは、その後である。
- 流す間に記録か計画のファイルが差し替わっても、見つけない。最初にsha256と照らして1回だけ読み、その中身のまま続ける。
- タスクの本文がリポジトリの中にあるとき、`--task-transition`を付けると必ず終了2で止まる。もう無い、遷移の前のパスをコピーしようとするためである。
- 受領書の`stdout_sha256`・`stderr_sha256`は、伏せる前の全体の値である。残す出力は、行の頭から始まる末尾の1 MiB以内である。

#### 監督の子の入口(R4V-3)

旧版は、隣の`check-process.py`を子にして品質コマンドを監督する。Rustは、自分の実行ファイルを子にする。
先頭の引数(コマンド名の次)が`--review-guard-check-process`に完全に一致するときだけ、R4Qの入口へ入る。

| 渡し方 | 旧`review-guard.py` | Rust |
|---|---|---|
| 先頭にこの引数と`-h` | ヘルプ・終了0 | 旧`check-process.py`に`-h`を渡したときと同じ(ヘルプ・終了0) |
| 先頭にこの引数だけ | 引数の誤り・終了2 | 旧`check-process.py`を引数なしで起動したときと同じ(引数の誤り・終了2) |
| 先頭にこの引数と、監督の正しい引数 | 引数の誤り・終了2 | 旧`check-process.py`に同じ引数を渡したときと同じ |
| 2つ目より後ろ | 引数の誤り・終了2 | 旧版と同じ |
| 前か後ろに文字が付いた形・`=`の付いた形・途中まで書いた短い形 | 引数の誤り・終了2 | 旧版と同じ |

- できることは、旧`check-process.py`を直接呼ぶのと同じ範囲である。終了値・標準出力・標準エラー・残ったファイルを、直接呼んだ結果と比べる。
- 事前検査の子と違い、`argv[0]`では見分けない。R4Qの部品は、`argv[0]`に起動するパスを入れるためである。
- R4Qの入口へ入る前に、時刻帯のファイルを確かめる。壊れていれば、旧`check-process.py`と同じく、呼出履歴と終了1で止まる。
- 使う側は、`main`より前に標準の入出力の状態を控える登録(`capture_before_main`)が要る。製品のCLIへ登録する単位でも要る。

#### 安全の性質(R4V-3)

次の5つは、弱くなる差を認めない。例外は、3の中の1件だけである。

1. 流す前と流した後の、対象の変化を見つける。流した対象と受領書は結び付いている。
2. 途中で止まった検査(時間切れ・信号・起動の失敗)は、合格の受領書を残さない。
3. 伏せる範囲を、旧版より少なくしない。伏せる前の値を、受領書・画面・残るファイルに、旧版より広く出さない。
   - 例外は、2026-12-29に管理担当が認めた、Macの`__CF_USER_TEXT_ENCODING`の値の1件だけである([差の中身](#旧版より少なく伏せる差r4v-3))。ほかは認めない。
4. 検証用のコピーは、元の作業ツリーとindexを変えない。指定と違う場所へ書かず、指定と違うコマンドを起動しない。
5. 回収した子の番号へ信号を送らない。子と孫を、旧版より多く残さない。

自分の実行ファイルの確かめ:
- 監督を起動する直前と、監督が返った直後に、`main`の最初に取った控え([R4V-1の安全の性質](#安全の性質r4v-1))と比べる。
- 違えば、`ERROR: 自分の実行ファイルが起動の後に変わった; 検証用コピーを保持: <パス>; 診断: <パス>`と終了2で止まる。確かめられないときも、同じ形で止まる。
- 受領書・残した出力・成功の行は作らない。どちらの時点でも、監督の子と孫は残っていない。

一時フォルダと削除:
- 置き場の候補の順・名前の先客の扱い・権限0700は、旧`tempfile.mkdtemp`と同じである。名前は乱数で作る。
- 名前を固定できるのは、検査専用の入口の`R4V_CONTRACT_TEMP_NAMES`だけである。製品の経路に、名前を外から決める手段は無い。
- 削除は、旧`shutil.rmtree`の、フォルダの記述子を使う方式と同じにした。リンクの先へは入らず、最初の誤りで止まる。旧版が再帰の上限で止まる深さでは、同じ深さで止まる。
- 2つ目のフォルダを作れないと、1つ目は残る。旧版と同じである。

停止の信号:
- 記録を始めた後は、`SIGINT`・`SIGTERM`・`SIGHUP`を記録し、コピーと`git`の途中では止めない。止まるのは、コマンドの前・後と、最後の確かめである。
- 最後の確かめの後、記録をやめる前に届いた信号では、止まらない。2つのフォルダを黙って残し、受領書を書く。両版に前からある動きで、この単位では直さない(2026-12-28の管理担当の回答)。
- 記録の前と後の`SIGINT`は、R4V-1と同じ扱いである。

フォルダを残すか消すか:

| 起きたこと | フォルダ | 文に場所を出すか |
|---|---|---|
| 回収を確かめられない・信号で止まった・実行ファイルの変化 | 残す | 出す |
| 信号を受けた後の、`OSError`か`git`の失敗 | 残す | 出す |
| 信号を受けた後の、旧版自身の誤り(`GuardError`) | 残す | 出さない |
| 信号を受けていないときの、ほかの誤り | 消す | 出さない |

#### 決定の当て方と認めた差(R4V-3)

[R4V-1の決定の表](#決定の当て方r4v-1)と、[差を認める2つの条件](#認めた差r4v-1)を、そのまま当てる。R4V-3で足した物は次のとおり。

| 差 | 件 | 当てる決定と理由 |
|---|---|---|
| 隣の`check-process.py`か`loop-supervisor.py`が無い配置で、旧版は止まり、Rustは動く | `B-layout-no-check-process`・`B-layout-no-loop-supervisor`(後の1件はLinuxだけ) | 外部の道具の決定(2026-11-11 23:19)。Rustの受領書と残した出力が、ふつうの配置の旧版と全バイトで同じことを確かめる |
| ↳ `bash`か隣の`diff-snapshot.sh`が無い配置 | `B-layout-no-bash-run-checks`・`B-layout-no-script-run-checks`と、それぞれの`-refused`の4件 | R4V-1の`B-layout-*`と同じ |
| 先頭の引数が監督の子の印のとき、旧版は引数の誤りで止まり、Rustは監督の子として動く | `B-monitor-argument-only`・`B-monitor-argument-with-command`(後の1件はLinuxだけ)と、直接呼んで比べる`B-monitor-*`の22件 | 2026-12-28の管理担当の回答。範囲は[上の表](#監督の子の入口r4v-3)のとおり |
| 壊れた時刻帯で監督の子の入口を呼んだとき、旧版の起動の仕方だけが違う | `B-monitor-broken-zone` | 差ではなく、比べ方の都合である。旧版の側は旧`check-process.py`を直接起動し、両版を同じ固定の値と照らす |
| 実行中に実行ファイルが消えた・変わったとき、Rustは止まり、旧版は最後まで進む | `I-exe-<変化>-<before か after>-<何番目のコマンド>`の16件(`I-exe-unchanged`は一致を比べる件で、含まない) | R4V-1と同じ(2026-12-27の管理担当の決定)。Rustが厳しい側 |
| `SIGCHLD`を無視した起動で`git`が失敗したとき、旧版は見落として進み、Rustは止まる | `B-sigchld-git-fails-run-checks`・`B-sigchld-copy-git-fails`の2件(Linuxだけ) | R4V-1と同じ(2026-12-27の管理担当の決定)。Rustが厳しい側 |
| `SIGCHLD`を無視した起動で品質コマンドを起動できたとき、旧版は必ず回収の失敗で止まり、Rustは本当の終了値で受領書を書く | `B-sigchld-command-success`・`-failure`・`-timeout`の3件(Linuxだけ) | 2026-12-28の管理担当の回答。上の行の決定への例外で、この差だけに当てる。Rustは本当の終了値を書くので、失敗を成功と書くことがない |
| **Rustは、旧版より少なく伏せる**(Macだけ)。環境変数`__CF_USER_TEXT_ENCODING`の値が品質コマンドの出力に出たとき、旧版は伏せ、Rustはそのまま残す | `C-child-state`(Macだけ、行の形を固定して比べる) | 2026-12-29の管理担当の決定。[下の説明](#旧版より少なく伏せる差r4v-3)のとおり |
| 開けるファイルの数の上限が低いとき、深いフォルダを消す処理で、Rustは旧版より2段浅い所で止まる | 比較の件には入れていない(境目の値が環境で動くため) | 2026-12-29の管理担当の決定。Rustは止まる側で、合格の受領書を残さない。900段のフォルダで測ると、結果が違うのは上限905と906だけだった(旧版は成功し、Rustは「Too many open files」で終了2)。上限256と902〜904では両版とも終了2で止まり、受領書は無く、文の中のパスの深さだけが違う。907と1,024では両版とも成功した。Rustは2個多く開いている。原因は、標準出力と標準エラーを1個ずつ複製して持つためと推測する |
| 捕まえない例外の呼出履歴の、途中の行を、Rustは出さない | `tracebacks.json`のうち、R4V-3の24件(`B-monitor-broken-zone`・`D-link-into-a-loop`・`F-plan-json-deep-*`が2件・`G-remove-deep-*over`が2件・`I-sigint-*`が18件) | R4V-1と同じ。違いは文の字面だけ |
| Macで、品質コマンドが監督を`KILL`で止めたとき、止まる文が回によって違い、両版で出やすさも違う | `I-recovery-monitor-killed`と同じ止め方をしたとき | 2026-12-30の管理担当の決定。違いは文の字面だけで、終了2と受領書なしは同じ。[下の説明](#監督をkillで止めたときの文の差r4v-3)のとおり |
| 残した診断の`recovery.json`の、照合用の値 | 監督を途中で止める件など | 毎回変わる結果。64桁の16進であることを確かめて伏せる |
| 残したコピーの`.git`の、時刻で変わる値 | フォルダが残る件 | 毎回変わる結果。`git ls-files -s`・`git ls-tree -r HEAD`と、commitの件名・作者で比べる |

- `SIGCHLD`を無視した3件では、品質コマンドが子を1つ残す。Rustの受領書と残した出力の全バイトと、残る子が、ふつうの起動の旧版と同じことを確かめる。起動できないコマンド(`B-sigchld-command-not-started`)では差が無く、ふつうの比べで固定した。
- Macでは、`SIGCHLD`を無視した失敗の1件を、2機種の実機で、旧版とRustのそれぞれを20回ずつ流して測った。2機種とも全部一致し、両版とも本当の終了値を書いた(Intelはrun 52505769125、Appleはrun 52657869801)。
- 受領書を書き始めた後に`SIGINT`が届く4件は、旧版でも受領書が残る。名前は`r4v3_lines.json`の`after_output`に固定した。
- Macでは、新しいセッションへ逃げた孫を、旧版もRustも止めない。両版で同じことを見る。

#### 旧版より少なく伏せる差(R4V-3)

Rustは、Macで、旧版より少なく伏せる。伏せないのは、環境変数`__CF_USER_TEXT_ENCODING`の値だけである。

- 起きること: 品質コマンドの出力にこの値が出ると、Rustは、残す出力のファイル(`<受領書>.<番号>.stdout`・`.stderr`)に、値をそのまま書く。旧版は`<環境変数 __CF_USER_TEXT_ENCODING>`に替える。
- 起きる理由: Macの部品が、旧Python自身の環境にこの変数を足す。旧版は、自分の環境の値を伏せるので、足された値も伏せる。Rustの環境には足されない。
- 値の中身: `0x<16進>:0x<16進>:0x<16進>`の形で、利用者番号と文字の設定である。秘密の値ではない。
- 起動した人の環境に初めからこの変数があれば、Rustも伏せる。`C-child-state-given-encoding`で、両版とも伏せることを確かめる。
- 決定(2026-12-29・管理担当): 製品は変えず、差を固定して比べる。旧版の動きは、利用者が渡した環境変数ではなく、Macの部品が足した値によるからである。Rustで値を推測して組み立てることはしない。
- 比べ方: Macの`C-child-state`だけで、CPUの種類ごとに1つの形へ固定する。形が違えば不一致にする。Linuxでは、どちらの形も使わない。

  | CPU | 旧版の行 | Rustの行 |
  |---|---|---|
  | Intel(`x86_64`) | 伏せた形がちょうど1行 | 上の値の形がちょうど1行 |
  | Apple(`arm64`) | 伏せた形がちょうど1行 | 0行 |

  - ほかの行は、全バイトの一致を求める。残したファイル・受領書・標準出力のsha256のつながりも、両版で確かめる。
  - この差で変わる値は、Appleでは4つである(2026-12-30の管理担当の決定)。Intelで変わるのは、初めの2つだけである。
    1. 残した出力の、この変数の行
    2. 受領書の`kept_output`の`sha256`(残した出力のsha256)
    3. 受領書の`total_bytes`(伏せる前の出力の長さ)。差は、足された1行の長さとちょうど同じ
    4. 受領書の`stdout_sha256`(伏せる前の出力のsha256)
  - 受領書の中身が変わるので、標準出力に出る受領書のsha256も変わる。受領書から計算し直した値と同じことを、両版で確かめる。
  - Appleでは、残した出力の伏せ字を元の値へ戻し、長さとsha256を計算し直す。その2つが受領書の3と4の値と合うことを、両版で確かめる。
- 実測(Intel Mac・2026-12-29・run 52498473468): 品質コマンドの生の出力は、4回とも両版で全バイト同じだった。違ったのは、伏せた後のこの1行だけである。
- 実測(Apple・2026-12-30・run 52660338925): 生の出力は、4回とも、旧版にだけこの1行(38バイト)があった。Rustが起動した品質コマンドの環境には、この変数が無い。
  - 推測: 旧版では、旧Pythonの環境に足された値が品質コマンドへ引き継がれる。Intelでは、品質コマンドの側の道具も自分で足す。Appleの道具は足さない。
  - Appleでも、品質コマンド自身がこの変数を足して出力すれば、Rustは値を伏せないと推測する(実測していない)。
- 段階3・4の配布の前に、この差をオーナーに見せて確かめる。

#### 監督をKILLで止めたときの文の差(R4V-3)

Macで、品質コマンドが監督を`KILL`で止めると、本体は次のどちらかの文で止まる。どちらになるかは回によって変わる。終了2・受領書なし・2つのフォルダが残ることは、どちらでも同じである。

Intel Macで、直す前の`I-recovery-monitor-killed`を各版40回ずつ流した回数(run 52605051071・2026-12-30):

| 止まる文 | 旧版 | Rust |
|---|---|---|
| `Operation not permitted`を含む文 | 39回 | 4回 |
| `anchor`が終了通知の前に失われた、という文 | 1回 | 36回 |

- 原因は推測である。本体が最後にプロセスの群へ`KILL`を送るとき、群の残りが全部終わった後なら1つ目、まだ動いていれば2つ目の文になる。本体がそこへ着く速さが、両版で違う。
- 場面は、毎回同じ文になる形へ直した。`I-recovery-monitor-killed`の品質コマンドは`TERM`を無視して残るので、必ず2つ目の文になる。`I-recovery-monitor-killed-after-failure`では、残る物が先に終わるので、必ず1つ目の文になる。どちらも両版40回ずつで確かめた。
- 場面を直しても、製品の差は残っている。字面だけの差として認める。
- 決定(2026-12-30・管理担当): 製品は変えず、場面を直す。

#### 待ちの間のエラー出力を比べない場面(R4V-3)

次の8場面では、品質コマンドのシェルが、最後の待ちに入る前にエラー出力を捨てる(`exec 2>/dev/null`)。待ちの間のエラー出力は比べない。

- `I-signal-int-ignored-by-the-command`
- `I-signal-term-ignored-by-the-command`
- `I-signal-hup-ignored-by-the-command`
- `I-signal-twice`
- `I-signal-and-success`
- `I-child-ignores-term`
- `I-timeout-ignores-term`
- `I-recovery-monitor-killed`(理由は上の節。`waiting`の行が無い回は、両版とも不合格にする)

- 理由: Intel Macの`I-signal-twice`で、旧版だけ、40回のうち3回、残したエラー出力に`Killed: 9`の行が1行出た(run 52539741580・2026-12-29)。Rustは40回とも出なかった。この行を書くのは、品質コマンドのシェルである。
  - 出るかどうかは、`TERM`を無視したシェルと、その子の`sleep`の、どちらが先に`KILL`で止まるかで決まると推測する。監督の動きの差ではない。
  - 一覧の中のほかの6場面(`I-recovery-monitor-killed`を除く)では、この行は出ていない。`KILL`を待つ同じ形なので、一緒に直した。
- 捨てる前に、シェルはエラー出力へ`waiting`の1行を書く。残したエラー出力の比較が、空どうしの比較にならないようにするためである。
- 監督は、品質コマンドのエラー出力をファイルへ直に書かせる。パイプの終わりを待つ所は無いので、途中で捨てても監督の動きは変わらない。
- 終了値・標準出力・待ちの前のエラー出力・残る物・残るプロセスは、今までどおり比べる。
- 決定(2026-12-30・管理担当): 比較の側でこの行を除くのではなく、場面のコマンドを直す。

`I-signal-twice`と`I-signal-and-success`は、見たい動きがLinuxで起きていなかったので、同じときに直した。
- 起きていなかったこと: Linuxの監督は、品質コマンドの直接の子にだけ`TERM`を送る。孫の`sleep`は止まらないので、シェルの`wait`が返らなかった。2つ目の信号は送られず、終了0にも進んでいなかった。
- 直し方: シェル自身が`TERM`を受けてから、次へ進む。待つのは500回(約5秒)までで、届かなければ終了9で終わる。
- 起きたことの確かめ: `I-signal-twice`は「2つ目の`INT`を送った」、`I-signal-and-success`は「信号の後に終了0へ進んだ」の印を残す。旧版とRustのどちらかで印が無ければ、不合格にする。
- `I-signal-and-success`は、信号の後の成功を合格にする変異(`receipt-after-a-signal`)を、1場面だけで見つける(Linux)。

#### 時点を決めないSIGINTの結果の種類(R4V-3)

`I-race-sigint-run-checks`の1件で、各版に40回ずつ送る。[R4V-1の表](#時点を決めないsigintの結果の種類r4v-1)と同じく、並びに無い結果は不合格にし、回数は記録するだけである。

| 種類 | 旧版 | Rust | 中身 |
|---|---|---|---|
| 次の確かめで止まった | 認める | 認める | 終了2・2つのフォルダが残る・受領書なし・文は`終了通知 2 を受けた` |
| 監督が信号の準備をする前に終わった | 認める | 認める | 終了2・2つのフォルダが残る・受領書なし・文は`監督が正常に終了しなかった`。Macだけは、`品質プロセスの回収を確認できない: [Errno 1] Operation not permitted`も認める |
| 最後の確かめの後に届いた | 認める | 認める | 終了0・フォルダが残る・正しい受領書 |
| 受領書を書き始めた後に届いた | 認める | 認める | 信号で終わる・フォルダは消えている・受領書は正しい中身か、作っただけの空 |
| 信号で終わった | 認める | 認める | `SIGINT`で終わる・受領書なし |
| 終わった後に届いた | 認める | 認める | 終了0・フォルダは消えている・正しい受領書 |
| 信号で終わり、事前検査の一時フォルダが残った | 認める | 認める | `SIGINT`で終わる・受領書なし・一時フォルダの置き場の直下に、`tmp.`と英数字10字の名前の本物のフォルダが1つだけ残る |
| Pythonの起動の途中・Pythonが終わりの処理で信号を捨てた | 認める | 認めない | R4V-1の表と同じ |
| 二重に閉じて、信号が隠れた | 認める | 認めない | 終了2・フォルダは消えている・受領書は無いか、正しい中身。空や途中までの受領書は認めない |

- 「監督が信号の準備をする前に終わった」は、本体が受けた信号を監督へ渡すために起きる。両版で起きた。
  - Macだけの文は、終わった監督だけのプロセスの群へ`KILL`を送ると、Macが拒むために出ると推測する。
  - 回数: Intel Macの各160回で、旧版9回・Rust 1回(run 52624496386・2026-12-30)。Linuxでこの文が出たら不合格にする。
  - 時点を決めない`SIGINT`のほかの場面(`I-race-sigint-start`・`-take`・`-seal`)は、監督を起動しないので、この文を認めない。
  - 決定(2026-12-30・管理担当): 止まり方の条件は緩めず、文だけを足す。
- 「二重に閉じて、信号が隠れた」は、受領書を書いた後に親のフォルダの番号を閉じる所でも起きる。約280回に1回だった。
- 「信号で終わり、事前検査の一時フォルダが残った」は、事前検査の途中に届いたときに起きる。
  - 両版とも、`diff-snapshot`の子の終わりを最大0.25秒待ってから`KILL`で止める。遅い機械では、子が自分の一時フォルダを消す前に止まる。
  - 回数: Intel Macの各160回で、旧版25回・Rust 1回(run 52605051071・2026-12-30)。Linuxで`git`を遅くした各40回で、旧版7回・Rust 6回。
  - 残った物が2つ以上・別の名前・ファイルやリンク・受領書がある・作業場所に変化がある回は、不合格にする。
  - この種類を認めても待ちが無くなる後戻りを見逃さないように、`I-sigint-precheck-wait`を足した。子が信号の0.05秒後までは動き、約3秒後にはいないことを、両版で見る。止められずに残った子は約3秒後に印`late`を書くので、その約1秒後まで待ってから、印が無いことを確かめる。子は、信号の後に何も起動しない。遅いMacで、起動だけで待ちを使い切らないようにするためである。待ちを0にする変異(`sigint-without-a-wait`)と、子を止めずに終わる変異(`sigint-without-a-kill`)を、この場面が見つける。
  - 待ちが0.05秒から0.25秒の間に縮む変化は、この場面では見つからない。`native/crates/platform/src/review_guard.rs`の単体テスト`a_running_child_is_waited_for_a_quarter_second_after_an_interrupt`が、待ちの長さを0.25秒に固定する。待ちを0.1秒に変えると、このテストが落ちる。
  - 決定(2026-12-30・管理担当)。

#### 差し込みの地点(R4V-3)

`inject.rs`の`sites::r4v3`に9つ足した。旧版の側は`r4v3_wrap.py`にある。

| 地点 | 場所(旧版の行) | 対象のパス |
|---|---|---|
| `run_checks:mkdtemp` | 一時フォルダを作る前後(1209・1210) | なし |
| `run_checks:copy` | 1件をコピーする前後(1220〜1233) | コピー元のファイル |
| `run_checks:git` | コピーを作る`git`の前後(1239・1241・1244・1248) | なし |
| `run_checks:command` | 品質コマンド1件ごとの前後(1257) | なし |
| `run_checks:signals` | 信号の記録をやめる前後(1214の`with`の終わり) | なし |
| `run_checks:rmtree` | フォルダを消す前後(1280・1281) | なし |
| `check_current` | 集合の比べの前後(1191・1282) | なし |
| `kept_part` | 残す範囲を決める所の前後(1287) | なし |
| `output_json` | 受領書を書く前後(1298) | なし |

- Rustだけの地点を2つ足した。監督を起動する直前の`exe:before-monitor`と、監督が返った後の`exe:after-monitor`である。

#### 分担の表から変えた物(R4V-3)

[分担の表](#r4v-2とr4v-3のファイルの分担)の外で変えた物は次のとおり。1〜14番は2026-12-28に、15番は2026-12-29と2026-12-30に、16番と17番は2026-12-30に、管理担当が認めた。

| 番号 | 変えた物 | 要点 |
|---|---|---|
| 1 | `mod.rs` | 自分の実行ファイルの控えを`run_checks`へ渡す。監督の子の印を定数で公開する。境界の印と、使う所の無くなった関数を消した |
| 2 | `precheck.rs` | `Executable::verified`を、`review_guard`の中から呼べるようにした。中身は変えていない |
| 3 | `inject.rs`とexampleの`Actions` | 一時フォルダの名前を、検査のときだけ固定する関数`temp_name`を足した |
| 4 | `examples/review_guard_contract.rs` | `check_process`を読み込み、`main`の最初に監督の子への分かれ道を足した。`check_process`の単体テストは、このexampleでも流す |
| 5 | `harness.py`・`selftest.py` | `Step.after`(起動の後に、両方の版で動かして戻り値も比べる関数)と、`Case.kinds`(時点を決めない`SIGINT`の結果を分ける関数)を足した。自己検査を3件足した(ほかの番号の分も合わせて、R4V-3の時点で59件。今の件数は[testing.md](testing.md#r4v-3の件数)にある) |
| 6 | `tracebacks.json` | R4V-3の24件を足した |
| 7 | 文書のR4Vの節のうち、事実でなくなった行 | 境界の印と、全件の件数が変わったため |
| 8 | exampleと`scripts/test_native_s2e.py` | `main`より前の登録を1つ足した。許す登録は、字面を固定した2つの組だけである |
| 9 | `lines.json`・`mutations/r4v1.json` | 消した場面`B-boundary-run-checks`を`F-plan-sha-empty`に付け替えた(各1か所)。消した場面が確かめていたほかの物は、`F-plan-sha-short`・`F-plan-relative`・`C-timeout-default`が受け持つ |
| 10 | `selftest.py` | 「表に無い群」を断る検査で試す群を、`G`から`A`に替えた。R4V-3が群Gに場面を足したためである |
| 11 | `check_review_guard.py`・`selftest.py` | `--part`の分ける数を、表`PART_SPLITS`の1か所で変えられる形にした。自己検査を2件足した |
| 12 | `r4v2_cases.py` | 境界の印の期待を作る関数`boundary`を消した。`run-checks`の本体ができて、使う所が無くなったためである。`I-odd-zone-run-checks`は、ふつうの比べへ替えた |
| 13 | `native.yml`・`build.py`・`check_workflow.py`・`test_native_ci.py` | Intel Macの比較を5本に分け、行の本の名前を表`PART_SPLITS`と照らす検査とテストを足した([CIの分け方](#ciの分け方r4v-3)) |
| 14 | `check_review_guard.py`・`selftest.py` | 本ごとの件数を1行出す。CIの検査が作る本の名前が、比較器の名前と同じことも確かめる |
| 15 | `harness.py`・`check_review_guard.py`・`selftest.py` | `Step.encoding_line`と、`C-child-state`の比べ方`check_raw_output`・`same_but_encoding`を足した。Macだけの件の一覧に、この1件を足した([差の中身](#旧版より少なく伏せる差r4v-3)) |
| 16 | `check_review_guard.py`・`selftest.py` | 関数`split_number`で、Intel Macの`thin`の1本目の件の一部を2本目へ回す |
| 17 | `native/crates/platform/src/review_guard.rs` | `SIGINT`の後の待ちの長さを固定する単体テストを1件足した。製品のコードは変えていない |


#### CIの分け方(R4V-3)

2026-12-28に、管理担当が次のとおり決めた。上限(分)は変えていない(下の「時間の上限」)。

| 機種 | `r4v` | `r4v-universal` |
|---|---|---|
| Linux 2機種 | 分けずに全件(1本ずつ) | 流さない |
| Intel Mac | `thin-1`・`thin-2` | `universal-1`・`universal-2`・`universal-3` |
| Apple | `thin` | `universal` |

- 理由: R4V-2のIntel Macの実測は、`thin`が1,527秒(合格)、`universal`が1,956秒(全件を流し終えたが、不合格の回)だった([runと不合格の中身](testing.md#r4v-3の時間))。この2つは、分け方を決めた時の見積もりの元の値である。`universal`の確定の回は別にあり、2,049秒で合格した([R4V-2の時間](testing.md#r4v-2の時間))。元の値から見込むと、R4V-3の場面を足した`universal`は、2本に分けても約1,830秒と約2,070秒になる(推測)。
- 件数は減らしていない。[本ごとの件数](testing.md#r4v-3の件数)と[時間の見込み](testing.md#r4v-3の時間)は、テストの文書にある。
- 件の行き先は、件の名前のsha256を本の数で割った余りで決める。
  - `thin`だけは、1本目の件の4件に1件ほど(割った商が4で割り切れる件)を2本目へ回す。1本目は比較器自身の検査も流すので、その分だけ長いからである。
  - 決めた理由: Intelの`thin-1`は1,783秒かかり、1,800秒まで17秒しか無かった(2026-12-29)。`thin-2`は1,092秒だった。ならした後は、`thin-1`が1,117秒、`thin-2`が1,267秒だった(PR #625のCI。run 52846096397。手順の全体)。
- 比較器自身の検査は、`thin`の1本目(Intelは`thin-1`、Appleは`thin`)だけが流す。
- 時間の上限(2026-12-30): 1本が1,920秒を超えたら、管理担当へ質問する。前の目安の1,800秒から上げた。
  - 1,920秒は、比較器が実際に止まる上限(2,400秒)の8割である。上限までに2割以上の余裕を残す(管理担当の決定)。
  - 上げた理由: Appleの2本の見込みは約1,600〜1,700秒(推測)で、1,800秒に近すぎた。本を増やすと、Macのジョブが増える。
  - 比較器の上限2,400秒・外側の42分・ジョブの60分は変えない。1,920秒の本も、ジョブの60分に収まる。

CIが全部の本を1回ずつ流すことを、機械が確かめる。比較器の`check_parts`が見るのは、比較器の中の分け方だけだからである。
- `check_workflow.py`は、`native.yml`の行の(ジョブ・機種・本の名前)を、`PART_SPLITS`から作った一覧と照らす。不足・余分・重複は、どれも不合格にする。
- `build.py`は、行の本の名前を`--part`で受け取る。その機種で許されない名前なら、比較の前に止まる。Linuxの行には本の名前が無く、全件を流す。
- 1行を消す・同じ本を2回書く・`PART_SPLITS`の数だけを変えると不合格になることを、`test_native_ci.py`の`R4VConnectionTests`が確かめる。
- 比較器は、本ごとの件数を1行出す。偏りに気づくための行で、合否には使わない。
- 本の数を変えるときは、`PART_SPLITS`と`native.yml`の行を合わせて変える。

配布の前に利用者へ確かめる項目は、R4V-3の3件を足して[R4Vの一覧](#配布の前に利用者へ確かめる項目r4v)に置いた。
比較の手順・件数・時間は [testing.mdのR4V-3の比較](testing.md#r4v-3の比較)、APIは [native/README.md](../native/README.md#review-guardのrun-checksr4v-3) にある。

### Rust の構成とビルド入力(段階 0a)

- `native/Cargo.toml` は、`native/` 内の `crates/cli`・`crates/core`・`crates/platform`・R4Sの `crates/yaml-parser` をまとめる。公開コマンドへ移植する機能は `native/crates/cli/src/commands/<名前>/mod.rs` に追加する。試しの `probe.rs` は単独ファイルとする。
- Rust は `native/rust-toolchain.toml` で `1.99.1` に固定する。`rustfmt`・`clippy` を用意し、`Cargo.lock` を共有する。内部の版 `0.1.0` は配布プラグインの版と分ける。
- `platform` 以外の自作 crate(Rust の部品単位)では `#![forbid(unsafe_code)]` を使う。`platform` は `#![deny(unsafe_op_in_unsafe_fn)]` を使い、安全な関数だけを外へ公開する。
  - 例外は、R4U の `platform::check_links::capture_before_main` と、R4G の `platform::r4g::startup::record_before_std`(`#[doc(hidden)]`)と、S2E の `platform::environment_guard::capture_inherited_sigpipe`(`#[doc(hidden)]`)である。いずれも main の前に static から呼ぶ形でだけ使う([C0b で採用した OS 呼出しの部品](#c0b-で採用した-os-呼出しの部品))。
- ビルドの設定は `native/Cargo.toml`・`native/.cargo/`・`native/ci/` に置く。`.github/workflows/native.yml` の実行コマンドは `native/ci/` のスクリプトを呼ぶだけにする。
- ビルド先は `CARGO_TARGET_DIR` でリポジトリの外に置く。導入と必須の検査は [AGENTS.md の Rust の検査](../AGENTS.md#rust-の検査段階-0a)、4 種類の CI と比較の補助は [testing.md](testing.md#rust-の開発と検査段階-0a) に記す。
- ソース入力の SHA256(内容の違いを確かめるための値)は、`native/` の Git 追跡ファイルだけから作る。パス順に、リポジトリ直下からの相対パス・Git のモード・作業中の本文を、それぞれの長さと一緒に計算へ入れる。
  - 通常ファイルは本文を読み、リンクは参照先の名前を読む。生成物・未追跡ファイル・`native/` の外の変更は含めない。
  - `native/crates/core/source_input.rs` と `native/ci/source_input_hash.py` が同じ形で計算する。`check_probe.py` は実行ファイルの値を Python の計算値と比べる。
  - `native/crates/core/build.rs` は Git でリポジトリ直下と追跡一覧を求める。Git が無い・一覧が取れない・空の場合は止める。追跡ファイル全部と Git の index(次の commit に載せる内容の置き場)を再計算の監視対象にする。
- 実行ファイルには入力の SHA256 と Rust の版を埋め込む。commit の SHA・時刻・CI の実行番号は入れない。同じソース・依存・道具・設定なら、異なる commit でも同じバイト列を作る方針とする。
- `build-info.json` は `schema_version`・`source_commit`・`source_input_sha256`・`cargo_lock_sha256`・`rustc` を持つ。`targets` に対象ごとの道具と設定、`ci` に実行番号と URL、`artifacts` に 3 本の相対パスと SHA256 を記録する。
- `native/ci/make_dist.py` は、3 本と `SHA256SUMS`・`build-info.json` の 5 ファイルを作る。`scripts/validate.py` の `check_native_bundle(path, "artifact")` に通してから、CI が `native-dist.tar` にまとめる。
- 0b の配布物は `plugins/dev-workflow/bin/dev-workflow/` に置き、`launch.sh` を足した 6 ファイルとする。`check_native_bundle(path, "distribution")` は実行せずに形式・権限・容量・ハッシュ・記録の一致を検査する。
  - 0b から配布フォルダを必須にする。`check_native_distribution()` は、フォルダの欠落・一組の不足・リンクの異常を ERROR にする。
  - 検査は配布物の内部の一致だけを求める。開発中の `native/` と古い配布物の違いは不正にしない。配布へ取り込むときは `source_input_hash.py` を使い、ビルド元の入力と 3 本を比べる。
  - 静的な形式検査だけで、入口の動作を確認したとは扱わない。0b では `launch.sh` の実行テストと、配布した版の導入確認も行う。

### Rust で使う部品の候補(段階 0 では依存に加えない)

- 段階 0 のYAML候補は `saphyr-parser`だった。R4Sでは局所修正版とPyYAMLとの比較を実装した。採用した版と条件は [R4Sの節](#文字表現とyamlの採用部品)にある。0a の `probe` は YAML を読まない。
- OS を呼ぶ部品の候補は `rustix`。Linux の権限を制限する Landlock には `landlock`、macOS で変化の通知を受ける kqueue には `nix` を候補とする。
- これらは候補の記録だけで、段階 0 では依存に追加しない。0a の直接依存は `serde`・`serde_json`・`sha2` だけ。出典は [Issue #442 の Task 3.1](https://github.com/Yuki-Maeda-valour/workflow/issues/442)。

#### C0b で採用した OS 呼出しの部品

- 2026-11-09のC0bで `rustix` を採用した。段階 0 の候補記録は上に残す。`native/Cargo.toml` で `=1.1.6` に固定し、`platform` だけに `fs` と既定の `std` を追加した。
- R4Aのtask-digestではstdoutの端末幅取得に`termios`を加えた。
- C0cでは匿名パイプの待機確認に `event` を加えた。起動・単一子KILL・回収は `std::process` を使う。C0cの時点では `rustix` の `process`・ネットワーク機能は有効にせず、依存の版と自作のunsafeは増やさない(後のタスクが `process` を有効にした。今の一覧は `native/crates/platform/Cargo.toml` にある)。
- R4R(#473)では、既存の `Cargo.lock` の版の `libc 0.2.191` を `platform` の直接依存に加え、R4Rの自作の `unsafe` を `native/crates/platform/src/restore_taskmd.rs` だけに置いた。cli と検査専用入口は `unsafe` を使わない。
  - 旧helperの `_posixsubprocess` と同じ子の準備が要るためである。子だけの `RLIMIT_FSIZE`、`close_range` か列挙した fd への exec の時に閉じる印、`SIGPIPE`・`SIGXFSZ` の既定、mask、`execv` は、exec の前に子の中で動く。`std::process::Command` の `pre_exec` と `libc` でしか書けない。
  - std の `execvp` は ENOEXEC で `/bin/sh` へ切り替えるので、旧helperと同じ `execv` を自分で呼ぶ。
  - 最初の信号だけを記録する処理(`sigaction`)と mask、子への信号、乱数、Mac の地域設定の判定(`setlocale`・`nl_langinfo`)、環境の `LC_CTYPE` の書き換えも、同じ理由で同じファイルに置く。
  - `rustix` の機能と、依存の版は増やしていない。
- S2L(#468)では、依存を増やさず、自作の `unsafe` とCの関数の宣言(`extern "C"`)を `native/crates/platform/src/loop_state.rs`・`loop_state_signal.rs`・`loop_state_watch.rs` と、テストの `loop_state_tests.rs` に置いた。cli・core と検査専用入口の `loop_state_fixture` は `unsafe` を使わない。
  - `loop_state.rs`: Gitの子の準備を `pre_exec` の中で行う。旧CPythonの`subprocess`と同じく `SIGPIPE`・`SIGXFSZ` を既定へ戻し、許したfdだけを引き継ぐ(Linuxは `close_range` の `syscall`、使えなければディレクトリの列挙。`signal`・`fcntl`・`getrlimit`・`syscall`・`open`・`close` と、Macの `__getdirentries64` を直接呼ぶ)。
    - `syscall`: Linuxの `close_range`(番号436)と、fdの列挙の `getdents64`(x86_64は217、arm64は61)に使う。
    - `__getdirentries64`: Macのfdの列挙(`/dev/fd`)に使う。Apple Libcの非公開のexportで、公開APIではない。Macでの実際のリンクと動作は、まだCIで確かめていない(PRのCIで確かめる)。
  - `loop_state_signal.rs`: 起動時の信号の初期化(`signal`・`siginterrupt`・`sigaction`)、起動の失敗の診断に使う主スレッドの識別子(`pthread_self`)、SIGINTによる終了(`kill`・`getpid`)。
  - `loop_state_watch.rs`: Linuxの `inotify`(`inotify_init1`・`inotify_add_watch`)で、テストが持つフォルダのopenだけを監視する(製品の経路では使わない)。
- R4U(#480)は `libc` の crate を使わない。`rustix` の今の機能に無い呼び出し(`sigaction`・`kill`・`getpid`・`pthread_self` など)と libc の `write` を、`native/crates/platform/src/check_links.rs` の中で `unsafe extern "C"` として宣言し、安全な関数で包んだ。`sigaction` の構造体は OS ごとに宣言する。
  - stdout と stderr への書き込みに libc の `write` を使うのは、Linux の `rustix` が libc を通らない(`linux_raw`)ためである。libc を通らないと、比較器が共有ライブラリを差し込んで、記録も故障の注入もできない。
  - 例外が3つある。main の前に static から呼ぶ `capture_before_main`(R4U)と、R4G の `record_before_std` と、S2E の `capture_inherited_sigpipe` だけは、`pub unsafe extern "C" fn` として公開する。直接は呼ばない。
  - 検査用の実行物 `native/crates/cli/tests/check_links.rs` は `#![deny(unsafe_code)]` の中で、main の前に呼ぶ static の `link_section` のためだけに `unsafe_code` を許す。cli の `commands/check_links/` は `#![forbid(unsafe_code)]` のまま。
  - `rustix` の機能と、依存の版は増やしていない。
- R4G(#479)でも、R4Rの `libc 0.2.191` の宣言をそのまま使った。R4G が足した自作の `unsafe` は、`native/crates/platform/src/r4g/` の `startup.rs`・`fs.rs`・`process.rs` だけに置く(`restore_taskmd.rs` には足さない)。旧Pythonの `subprocess`・旧bashの子の起動と信号・起動前の状態の記録が、`std::process::Command` と `rustix` だけでは書けないためである。`rustix` の機能と依存の版は増やしていない。
- S3I-A(#474)では、自作の `unsafe`(OS の呼び出し)を `native/crates/platform/src/implement_guard.rs` の安全な関数の中に置いた。cli は `unsafe` を使わない。
  - 例は、信号の扱いと mask・`raise`・umask・fd の差し替えと種類(`dup2`・`fstat`・`fcntl`・`BorrowedFd::borrow_raw`)・環境の読み取りと置き換え(`environ`・`clearenv`・`setenv`)・利用者の番号とログインのシェル(`getuid`・`geteuid`・`getpwuid`)・`faccessat`・`pthread_self`・Macの `newlocale` と、S3I-B(#475)が足した子の起動(`fork`・`execve`・`waitpid`)・`mkfifo` である。これは全部の並びではない。全部は、そのファイルの `unsafe` の所(`grep -n unsafe`)で見る。
  - Macの errno の文の `strerror_r` は、R4Rの `native/crates/platform/src/restore_taskmd.rs` の `strerror_text` に足した(S3I-Aが足した `unsafe`)。
  - 検査専用入口 `implement_guard_contract.rs` は `#![deny(unsafe_code)]` で、初期化の表への登録(Linuxは `.init_array`、Macは `__DATA,__mod_init_func`)の1項目だけを許す。`main` の前に、引き継いだ `SIGPIPE` の扱いなどを記録するためである。製品の実行ファイルはこの関数を参照しない。
  - `rm -rf` の走査は、`rustix` の `openat`・`Dir::new`(開き直さずに読む)・`statat`・`unlinkat` で書いた。`rustix` の機能と、依存の版は増やしていない。
  - S3I-B(#475)は、旧bashと同じ子の起動(継いだfdを閉じない・信号の扱いを戻す・起動の失敗の文)のために、同じファイルへ `unsafe` を足した。`std::process::Command` では同じ形にできないためである。`rustix` の機能と、依存の版は増やしていない。
- R4L(#547)では、自作の `unsafe` を `native/crates/platform/src/loop_startup.rs` の安全な関数の中に置いた。信号の扱いとマスク・`SIGINT` での終わり・`EINTR` をそのまま返す `close` と、検査用の3つ(名前付きパイプの作成・`SIGINT`を止めているかの問い合わせ・系呼出しの回数をずらす `shift_call_counts`)に使う。cli の `commands/loop_startup/` は `unsafe` を使わない。
  - `main` の前に呼ばれる `record_startup_sigpipe` は、安全な `pub extern "C" fn` である。登録の `static` は、検査専用入口 `loop_startup_contract.rs` だけにある。
  - `rustix` の機能と、依存の版は増やしていない。
- [公式の `openat`](https://docs.rs/rustix/1.1.6/rustix/fs/fn.openat.html)と [公式の `statat`](https://docs.rs/rustix/1.1.6/rustix/fs/fn.statat.html)は、保持した親の識別子を受ける。所有する型で閉鎖を管理でき、自作の危険なOS呼出しを増やさずに済むため選んだ。
- 依存の根拠は [1.1.6のパッケージ](https://docs.rs/crate/rustix/1.1.6/source/Cargo.toml.orig)と、配布ソースの [OS呼出し実装](https://github.com/bytecodealliance/rustix/blob/4a563ad698b2c20ff848515821023d2265a788d0/src/backend/libc/fs/syscalls.rs)・[ビルド設定](https://github.com/bytecodealliance/rustix/blob/4a563ad698b2c20ff848515821023d2265a788d0/build.rs)である。Linuxは `linux_raw`、Macは `libc` の既定を使う。
- `Cargo.lock` に必要な間接依存を加え、既存依存の版は上げていない。Rustは1.99.1のまま。YAMLは後のR4Sで局所修正版を採用した。Landlock・kqueueの部品は未採用である。
- Mac向けのソースや型検査だけでは動作を確認したことにしない。Linux2種・Mac2種のCIで実ファイル検査を必須にする。C0bのMac実機と最低OSでの動作は未確認である。

### 公開経路の安全用のオプション

公開、commit、index 操作を含む Git 呼出は hook、fsmonitor、署名、filter を無効化する共通の安全用のオプションを使い、品質確認を hook に委ねない。公開 helper は保持した完全 SHA を送信し、origin・設定・remote SHA・作成 PR を照合する。同じ OS 利用者の任意プログラムを隔離するものではないため、保持値と結果は worktree 外で照合する。
