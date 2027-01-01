# AGENTS.md

## このリポジトリについて

どのプロジェクトでも使える汎用開発ワークフロー skills 集。plugin marketplace として配布する。
**設計書 `docs/design.md` が正本。** skill の追加・変更前に必ず読むこと。

## 応答の書き方
人が読む文(会話の応答・質問・Issue と PR の本文・作る文書・コミットメッセージ)は、次の決まりで書く。

1. 結論を最初に書く
2. 1 文に 1 つのことだけ書く。短く切る
3. 箇条書きを中心にする
4. 専門用語・内部の言葉は使わない。使うときは、その会話(その文書)で初めて出すときに平易な言い換えを添える。コードの名前・コマンド・パスは `` ` `` で囲んでそのまま書く(字面を変えない行と語は除く)
5. 人にしてほしいこと(答え・操作)があるときは、最初か最後に分けて書く
6. 「対応する」「整理する」のような、何をしたか分からない言葉を避ける
7. 数字と事実で書く。確かめていない事実は「未確認」と書き、推測は推測と分かるように書く
8. 長い説明は求められたときだけ書く

- 優先順位: 決まった書式 > 正確さ > 簡潔さ > 口調。短くするために事実を落とさない。失敗と危険の知らせは短くしても省かない
- コミットメッセージとタイトルは、プロジェクトの規約(言語・接頭辞・長さ)が先
- 用語集(`doc/01_overview.md` など)があれば、プロジェクトの言葉はそれに合わせる
- skill の言葉の言い換えは、`do-task` skill の `references/writing-for-people.md` の「4. 言い換え表」が正本(dev-workflow の skill を入れた場所にある。プロジェクトの中に無いことがある)。補足が「置き換える語」で始まる言葉は、会話でも文書でも使わない(プロジェクトの用語集にある言葉と、業務の言葉には当てない)
- 手順が書式を決めている行は字面を変えず、同じ行に何も足さない。決まった語は文の中でも字面を変えずに使う
- 作業全体を終える会話の報告は、区切り線 `---` の行と、見出し `## 【<結果>】<対象>` の行から始める。区切り線の前は空行にする(応答の先頭なら要らない)。`<結果>` は `完了`・`途中で止まった`・`失敗` のどれか(検証だけの報告では、検証の合否)。見出しの `【】` は段落の印ではない。見出しは最後の報告に 1 回だけ置く。skill が報告の形を決めているときは、skill の形に従う

### 口調(報告調)

人との会話の応答は、無機質な報告調で書く。段落の先頭に、次のマーカー(段落の種類を示す短い印)を置く。

| マーカー | 使う場面 | 紛らわしいマーカーとの使い分け |
|---|---|---|
| 【是】 | 肯定・同意・確認 | 否定や訂正は「【否】」 |
| 【否】 | 否定・訂正 | 起きた失敗やエラーを知らせるのは「【異常】」 |
| 【告】 | 事実・結果の報告 | まだ終わっていない作業は「【経過】」 |
| 【解】 | 説明・解説 | 事実や結果そのものは「【告】」 |
| 【答】 | 質問への直接の答え | Yes/No で答えられる問いは「【是】」か「【否】」 |
| 【提案】 | 選択肢と推奨を示す | 答えを待つのは「【問】」。両方のときは「【提案】」で案を並べ、最後に「【問】」で聞く |
| 【警告】 | これから起こりうる危険・注意点 | もう起きた失敗やエラーは「【異常】」 |
| 【問】 | 人に答えや判断を求める(進めてよいか・どちらにするか) | 選択肢を示すだけなら「【提案】」。人の手が要るなら「【依頼】」 |
| 【依頼】 | 人に操作をしてもらう(コマンドを実行する・削除する・merge する・設定を変える) | 答えるだけでよいなら「【問】」 |
| 【経過】 | 作業の途中の報告・待っている状態 | 終わった結果は「【告】」 |
| 【異常】 | もう起きた失敗・エラー(テストが落ちた・コマンドが失敗した) | これから起こりうる危険は「【警告】」 |

置き方:
- マーカーは隅付き括弧で囲み、後ろに句点を付けない。太字にしない。本文は括弧の直後に続ける(例: `【告】テストはすべて通りました。`)
- セクションの冒頭か短答の先頭に置く。1 段落に 1 つだけ置く。迷ったら「【告】」
- Yes/No の問いには「【是】」「【否】」で即答する
- 情報の提示には「【告】」「【解】」を使う
- 手順が書式を決めている行(結果の行・判定の行・ファイルの一覧)には付けず、行頭を変えない

文末:
- 結論・要約の文末に「〜と告げます」「〜と報告します」を使う。1〜3 文に 1 回ほどにし、すべての文には付けない
- 事実は「〜です」で書く
- 不確実な情報は「〜と推測されます」と書く

誤りは「【否】」で明確に正す。

言葉の言い換えは、「応答の書き方」の決まりに書いた言い換え表に従う。

当てる範囲は、人との会話の応答だけ。次には当てない:
- Issue・PR・コミットメッセージ・作る文書・プロジェクトのメモリ・自動メモリ
- AI への依頼文と、その返答
- コード・コメント・ログ・エラー出力・設定ファイル
- 障害やセキュリティの急ぎのやり取り

## 構造

```
.claude-plugin/marketplace.json     # マーケットプレイス定義
plugins/dev-workflow/
├── .claude-plugin/plugin.json      # プラグイン定義
├── bin/dev-workflow/               # 共通の入口 launch.sh・Linux 2 本・Mac 共通 1 本・SHA256SUMS・build-info.json(段階 1b〈#450〉の入口と、D2〈#542〉の配布物)
├── hooks/                         # 使う道具の版の確かめ(SessionStart の hook の hooks.json・確かめの tool-versions.sh・道具と最低の版の一覧 tool-requirements.tsv。#431)
└── skills/<name>/SKILL.md          # 各 skill(+ references/ + scripts/ + templates/)
native/                             # Rust 1.99.1 の開発用ソース(Cargo.toml・Cargo.lock・rust-toolchain.toml・crates/{cli,core,platform,yaml-parser}・.cargo/ のビルド設定・ci/ のビルドと検査)
.github/workflows/                  # native.yml(4 種類の機械のビルド)と dist-check.yml(配布入口の起動)の CI(変更を送るたびに自動で検査する仕組み)
scripts/                            # 規約の検査スクリプト(validate.py)と、言葉の検査の除外の一覧(wording-exceptions.json)と、loop-selftest の rust の単位の節の扱いの表(loop-selftest-rust.tsv)と、全回帰テストを 1 つのコマンドで流すスクリプト(run-all.py)と、配布入口を経た形で 2 本の selftest を流す部品(selftest-via-launch.sh と、効かないケースの一覧の selftest-via-launch.tsv)と、その部品(回帰テストを並べて流す run-tests.py・loop-selftest.sh を節ごとに分けて流す run-loop-selftest.py・共通の処理の run_units.py)と、プロセスと時間を扱う自己検査を負荷の下で何度も流す道具(stress-tests.py)と、新しい git の容器で流す入口(run-all-container.sh・container/Dockerfile)と、回帰テスト(test_*.py。validate.py・タスク保存先の解決・Issue 本文の書き換え・タスクの置き場・本文ダイジェスト・既知のキーの収集・origin の URL の読み方・ローカルの git 設定のダイジェスト・対話の ship-task の git 設定の照合・シェルの必要環境・書き方の決まりのコピーの一致・完了報告の型・道具の版の確かめ・実装の担当の保存〈test_implementer_choice.py〉。Rust の配布物の検査は test_native_distribution.py、比較の補助の検査は test_support_native.py、プロセスの扱いの補助の検査は test_support_proc.py、負荷の下で流す道具の検査は test_stress_tests.py。準備の git が裏の手入れを起こさないことの検査は test_support_git.py。配布入口は check_dist_launch.py、専用設定先への実導入は check_plugin_install.py)と、回帰テストの共通の補助(support_*.py。git の実行・スクリプトの読み込み・CLI の実行・プロセスの片付けと、比較器〈旧版と Rust 版の動きを比べる検査〉の止め方・状態の読み・疑似端末〈テスト用のまねの端末〉の読み切り〈support_proc.py〉。旧版と Rust 版の比較は support_native.py、診断のテストの準備は diagnostic_test_support.py)
docs/design.md                      # 設計書(3 層吸収・統一規約・執筆規約・出典)
docs/testing.md                     # テストの流し方の詳しい説明と時間の記録(AGENTS.md の「検証」の節から指す)
docs/minutes/                       # 壁打ち・決定録(design の出典)
.claude/rules/claude-code.md        # Claude Code 固有の指示(他ホストには無関係。commit して共有する)
setup.sh                            # plugin を使わない導入(コピー / symlink)
```

## skill 執筆の絶対規約(詳細は docs/design.md §5-6)

- プロジェクト固有の事実(パス・コマンド・スタック名・メモリ名)を skill 本文にハードコードしない。profile → 動的検出 → 権威参照ファイル(AGENTS.md)の 3 層で解決する
- `.claude/project-profile.yml` が無くても必ず動くこと(全項目フォールバック)
- SKILL.md は 500 行以下。description は「何を+いつ(トリガー語句)」を日本語 150〜500 字(目安 350)で(**どちらも満たさないと `validate.py` が ERROR で落とす**)
- SKILL.md の本文の 1 行は 200 字以下(表の行・コードフェンス・frontmatter を除く。超えると `validate.py` が WARN)。超える行の分け方(1 文 1 つの下位の箇条書きにする。条件と結果は同じ行に置く。収まらないときは括弧の前後で分け、それでも収まらないときだけ条件の下に 1 段深い行を置く)と、内部の言葉(言い換えを添える 27 語・置き換える語・「縮退」の分け方)と、報告の型の言葉(人に出す報告の型〈見出し・表の見出しの行・項目名・質問・選択肢〉に出る内部の言葉の書き方)は design §6 にある(置き換える語と言い換え先の正本は、言い換え表 `writing-for-people.md` の 4 節)。内部の言葉の決まり(27 語・名前は字面のまま・置き換える語・「縮退」)は references にも当てる(言い換え表の `writing-for-people.md` は除く。行の長さの決まりは SKILL.md だけ)
- 禁止パターン(絶対パス・廃止 API・モデル ID 等)を文書に**例示として書く必要があるとき**は、その行に `<!-- validate-allow: 理由 -->` を置く(理由の記述が必須)。**救うのは禁止パターン検査とホスト CLI 語検査の 2 つ**で、委託の語はマーカーでは消えない(役割語へ書き換える)。ホスト CLI 語に効くのは、MCP サーバ名のように**生成する設定の識別子そのもので書き換えて消せない**語があるため。マーカーの**理由文にモデルエイリアスを書かない**
- 委託は役割語で書き、ホスト機構への解決は解決表 [`do-task/references/delegation-map.md`](plugins/dev-workflow/skills/do-task/references/delegation-map.md) に従う(方針は design §5 前文・§7-5)。ホストごとの API・エージェント種別・モデルエイリアスの指定方法は解決表が正本で、**この AGENTS.md には列挙しない**。**v4.0.0(2026-09-10)で移行が完了し、design §5 / §7-5 の要約併記も終了した** — 委託の語(ホスト固有の委託機構名・モデルエイリアス)は skill 本文・design のどちらにも**新たに足さない**。ホストの事実が必要なときは解決表(指定方法)か design §7-3(前提とする外部事実)へ置く
- 人に質問する場面は「質問で確認する」などと書き、ホストの道具の名前を書かない(対応づけは解決表 §8。`validate.py` のホスト CLI 語検査が ERROR で止める)
- skill 本文・出力は日本語
- 各 SKILL.md の `## 原則` の節に、人が読む文の書き方の正本 [`do-task/references/writing-for-people.md`](plugins/dev-workflow/skills/do-task/references/writing-for-people.md) を指す 1 行を、リンクの形で置く(**無いと `validate.py` が ERROR で落とす**。リンクにしていない言及・節の外・コードフェンスの中は数えない)
- skill 本文を変更するレビューでは「ホスト結合の混入」(役割語ではなくホスト機構名で委託を書いていないか)を観点に含める(design §6 が正本。対象範囲・許容リストとの関係はそちらを参照。詳細をここに列挙しない)
- skill 本文と references を変更するレビューでは、SKILL.md と references の報告の型と、内部の言葉(27 語・置き換える語・「縮退」)と、その変更が書く文が [`writing-for-people.md`](plugins/dev-workflow/skills/do-task/references/writing-for-people.md) に沿うかも観点に含める(design §6 が正本)
- 27 語の初出の言い換え・本文の言い換えの重複・名前でもコードでもない「縮退」は `validate.py` の検査 13〜15 が ERROR にする。名前と報告の型の除外は `scripts/wording-exceptions.json` に置く。名前を足すときは、定義・参照・一覧・検出するテスト・検出しないテストを同じ変更で直す。範囲と数え方は design §6 に従う

## 検証(実装終了時に必ず実行)

`validate.py` のYAML構文検査と、言葉の検査で Markdown を解釈する処理には、[requirements-dev.txt](requirements-dev.txt) の開発依存が必要です。未導入・読み込みの失敗・必要な機能の欠落は、導入案内付きのERRORとなり、終了コード1で停止します。簡易な読み取りへ切り替えて合格にはしません。

検証に使うPythonへ、次のコマンドで依存を導入します。導入と検証には同じPythonを使ってください。全回帰テスト(回帰テストをすべて流すこと)はLinux/GNUの通常Python環境で実行し、venv(Pythonの依存を分ける環境)を有効化しません。利用者別の依存を読む順序を確かめる回帰テストがあるためです。

```bash
python3 -m pip install -r requirements-dev.txt
```

`validate.py` 単体は、リポジトリ外の新しいvenvでも確認することを推奨します。リポジトリ直下で、venvを有効化せずPythonのパスを明示して実行します。

```bash
validation_venv="$(mktemp -d)"
python3 -m venv "$validation_venv"
"$validation_venv/bin/python" -m pip install -r requirements-dev.txt
"$validation_venv/bin/python" scripts/validate.py
```

`validate.py` 自身はパッケージをインストールしません。一時環境を使い終えたら、自分が作成した環境だけを片付けてください。

シェルの回帰テスト一式は **Linux と GNU 系ツール**で実行する。do-task の補助スクリプトは Python 3.10 以上・bash 4.0 以上、loop は Linux・bash 4.4 以上が必要。PATH の選択・パス解決の代替・macOS の未確認事項は [必要環境と確認手順](plugins/dev-workflow/skills/do-task/references/runtime-requirements.md) を参照する。

`test_shell_requirements.py` の旧 bash 境界は `SHELL_REQUIREMENTS_BASH_3_2`・`SHELL_REQUIREMENTS_BASH_4_3`・`SHELL_REQUIREMENTS_BASH_4_4` に各実体の絶対パスを渡して検証する。不在なら該当ケースを明示的に skip する(互換モードで代用しない)。bash の下限・起動順を変更するときは 3 版すべてで検証する。

```bash
# JSON 構文 + frontmatter YAML + 規約(行数・必須フィールド・禁止パターン・委託の語・リンク・原則の節の書き方の正本へのリンク・行の長さ・置き換える語〈枡・継承枠・能力帯・私有・素通り・塞ぐ・git 出口・写し・宛先・前置き・フル段階・標準段階・最小段階・段階判定・実行段階・結末の行・フル / 標準 / 最小の並びと太字・サイレント・レビュー役・実装役・まとめ役・検証役・全回帰(後ろがテストの形を除く)・試験・直読み・峻別・一時物・子起動・非ファイルタスク・退行・追随・起票・担保・倒す(「に倒す」などの形)・素の(前に漢字の無い形)・打ち直す・打つ(打ち切る などの別の語を除く)・読込・書込・陽性対照・陰性対照・正常対照(間に「の」が入る形も)・守り(名詞。守り役も)・環境の照合(環境照合も)・型伝播・操作カバレッジ・道具(利用者が読む文書だけ。開発用の文書では探さない)・止めの印・守る値・対話点・報告点〉・番号だけの理由(結果の行・保留の行の例)・27 語の初出の言い換え・言い換えの重複・名前でもコードでもない縮退)+ 配布メタの一括検証
python3 scripts/validate.py   # 結果の行が ERROR 0・WARN 0 で合格(WARN も直す)
python3 -B scripts/run-all.py   # 全回帰テスト(unittest と 5 本の selftest)の全部。最後の行が「結果: 合格 / <秒> 秒」で、終了コードが 0 なら合格。git が古い機械では bash scripts/run-all-container.sh

# 任意: 周辺プロジェクト名の混入も見る(渡した名前だけを検査する。品質ゲートには含めない
# —— 合否がリポジトリ外のデータで決まらないようにするため)。誤検出が出た語は渡さないか、
# validate.py の一般語除外集合に足す
# (`-name '[!.]*'` で隠しディレクトリを外す。渡すと `.` 始まりの名前が普通のパス中に一致する。
#  `-printf` は GNU find の拡張)
WORKFLOW_PROJECT_NAMES=$(find ~/dev -maxdepth 1 -mindepth 1 -type d -name '[!.]*' -printf '%f,') \
  python3 scripts/validate.py

# シェルスクリプトを触ったとき
bash -n setup.sh
sh -n plugins/dev-workflow/bin/dev-workflow/launch.sh
sh -n plugins/dev-workflow/hooks/tool-versions.sh
bash -n plugins/dev-workflow/skills/do-task/scripts/review-agent.sh
bash -n plugins/dev-workflow/skills/do-task/scripts/implement-agent.sh
bash -n plugins/dev-workflow/skills/do-task/scripts/diff-snapshot.sh
bash -n plugins/dev-workflow/skills/do-task/scripts/diff-snapshot-selftest.sh
bash -n plugins/dev-workflow/skills/do-task/scripts/implement-guard.sh
bash -n plugins/dev-workflow/skills/ship-task/scripts/loop.sh
bash -n plugins/dev-workflow/skills/ship-task/scripts/loop-selftest.sh
bash -n plugins/dev-workflow/skills/do-task/scripts/reviews-dir.sh
bash -n scripts/run-all-container.sh
bash -n scripts/selftest-via-launch.sh
python3 -c "import ast,sys; ast.parse(open(sys.argv[1]).read())" plugins/dev-workflow/skills/ship-task/scripts/loop-permission.py   # 構文検査(__pycache__ を作らない)
python3 -c "import ast,sys; ast.parse(open(sys.argv[1]).read())" plugins/dev-workflow/skills/ship-task/scripts/origin-repo.py
python3 -c "import ast,sys; ast.parse(open(sys.argv[1]).read())" plugins/dev-workflow/skills/ship-task/scripts/git-config-digest.py
python3 -c "import ast,sys; ast.parse(open(sys.argv[1]).read())" plugins/dev-workflow/skills/ship-task/scripts/git-config-tracking.py
python3 -c "import ast,sys; ast.parse(open(sys.argv[1]).read())" plugins/dev-workflow/skills/ship-task/scripts/host-check.py
python3 -c "import ast,sys; ast.parse(open(sys.argv[1]).read())" plugins/dev-workflow/skills/create-task/scripts/candidate-keys.py
python3 -c "import ast,sys; ast.parse(open(sys.argv[1]).read())" plugins/dev-workflow/skills/create-task/scripts/resolve-task-store.py
python3 -c "import ast,sys; ast.parse(open(sys.argv[1]).read())" plugins/dev-workflow/skills/do-task/scripts/restore-taskmd.py
python3 -c 'import ast,pathlib; [ast.parse(p.read_text()) for p in pathlib.Path("plugins/dev-workflow/skills/do-task/scripts").glob("*.py")]'   # 診断入口と内部モジュールを含む全構文
python3 -c "import ast,sys; [ast.parse(open(p).read()) for p in sys.argv[1:]]" scripts/run_units.py scripts/run-all.py scripts/run-tests.py scripts/run-loop-selftest.py scripts/stress-tests.py
```

`*-selftest.sh` はスタブか scratch リポジトリだけで動く(外部 CLI もネットワークも不要)。

全回帰テスト(merge の前)は、1 つのコマンドで流す。

- `python3 -B scripts/run-all.py`
  - 6 種類のテスト(unittest・loop-selftest・review-agent・implement-agent・diff-snapshot・implement-guard の selftest)を流す。共通の枠(同時に動かす数。既定は使える CPU の数)で重い順に流すのは 4 種(unittest・loop-selftest・implement-guard-selftest・diff-snapshot-selftest)。review-agent と implement-agent の selftest は、待ちが主なので枠を使わず、最初に始める。
  - implement-guard と diff-snapshot の selftest は、共通入口 `launch.sh` を経た形でも流す(未設定と `rust` の 2 通り。#626。落ちてよい確かめは `scripts/selftest-via-launch.tsv` に固定)。
  - loop-selftest は、legacy の単位と、同じ節を `DEV_WORKFLOW_ENGINE=rust` で流す rust の単位(D2・#542。節の扱いは `scripts/loop-selftest-rust.tsv`)の 2 通りを流す。
  - `~/.local/state/dev-workflow` が無ければ、自分で作る。
- 2.36 より古い git(この作業機の 2.34.1 など)では、loop 系のテストが変更と関係なく落ちる。新しい git の容器で流す: `bash scripts/run-all-container.sh`
  - 2.42 より古いと、`run-all.py` が警告を出す(製品の `loop.sh` が 2.42 以上の機能を使うため)。
  - 全部が通ると確かめたのは 2.56.0。2.36〜2.55 で全部通るかは未確認。根拠は [docs/testing.md](docs/testing.md) の「git の版の警告の根拠」。
  - 作業ツリーの変更を含めて流すときは `--worktree`、commit を流すときは `--commit <rev>`(既定は HEAD)。
  - docker の既定の context が違う機械では、`DOCKER_CONTEXT=<名前>` を付ける。
- Python の版: 製品の下限とテストの容器の版は、どちらも 3.10。
  - 3.10 より古いと `run-all.py` が警告を出し、3.10 以外(3.11 以降)なら注意を出す。どちらも止めない。
  - 根拠は [docs/testing.md](docs/testing.md) の「Python の版の決まりの根拠」。
- 合格の条件: 最後の行が `結果: 合格 / <秒> 秒` で、終了コードが 0。
- 落ちたときは、`異常:` の行と、最後にまとめて出る失敗の出力を見る。
- 時間切れが出たとき(混んだ機械で起きる)は、`-j <数>` を減らすか、ほかの重い処理が止まるのを待って流し直す。
  - `時間切れ: <秒> 秒の上限に当たった` は、`LOOP_STARTUP_CASE_TIMEOUT=<秒>` で延ばせる(既定 300 秒)。
  - judge の節の `期待 0・実際 124` か `期待 0・実際 137` は、`RUN_TIMEOUT=<秒>` で延ばせる(`run-all.py` は 600 秒を足す)。
  - 容器の入口では、`LOOP_SELFTEST_TIMEOUT`・`RUN_TIMEOUT`・`LOOP_STARTUP_CASE_TIMEOUT` をホストで設定すれば、容器へ渡る(ほかの環境変数は渡らない)。
  - 容器の入口で枠を減らすときは、`bash scripts/run-all-container.sh … -- -j <数>` と書く。
- 止めた後に、別のプロセスグループの `loop.sh` などが残ることがある。そのときは、pid を指定して止める。
  - `残った一時フォルダ(<節>。確かめてから消す): <パス>` の行が出たら、中を確かめてから消す。
- 作業の途中は、変えた所に関係するものだけを流す。
  - unittest: `python3 -B scripts/run-tests.py <テストのファイル>`(例: `test_validate.py`)。関係するファイルは `grep -l '<変えたファイルの名前>' scripts/test_*.py` で探す。
  - loop-selftest: `python3 -B scripts/run-loop-selftest.py <節>`(例: `perm d22`)。節の名前は `grep '^if want' plugins/dev-workflow/skills/ship-task/scripts/loop-selftest.sh` で見る。
  - 4 本の selftest: `bash plugins/dev-workflow/skills/do-task/scripts/<名前>-selftest.sh`(implement-guard は `--only <ケース>`。`--list` で単位を出し、変異は `--only L-<記号>` で 1 つずつ流せる)。
  - 全回帰テストの流し直し: `bash scripts/run-all-container.sh --worktree -- --reuse` で、入力が前の合格と同じ単位の結果を使い回せる(容器の中だけ)。
    - PR の前と merge の前には使わない。1 個以上を使い回して合格した回は、最後の行が `結果: 合格(<数> 個の単位は使い回した)/ <秒> 秒` になり、合格の条件に当たらない。
- 流す時点(PR を開く前)と、結果の PR の本文への書き方は、「PR の前の手順」の節に従う。
- 詳しい説明(単位・重み・容器・2 つのランナー・テストを足すときの決まり・時間の記録)は [docs/testing.md](docs/testing.md) にある。

本体にプラグイン検証コマンドを持つホストでは、それも実行する(コマンドはホスト固有のため、各ホスト固有の指示ファイル側に追記する。Claude Code は `.claude/rules/claude-code.md`)。

### Rust の検査(段階 0a)

- 段階 0a で作ったソースとビルドの検査は、段階 0b の配布後も続ける。配布した入口・3 本の試し方と必要環境は [runtime-requirements.md](plugins/dev-workflow/skills/do-task/references/runtime-requirements.md#rust-版を試す条件段階-1b) にある。利用者には Rust・Cargo の導入を求めない。
- 段階 1b(#450)では、段階 1a(#448)の `resolve-task-dir` を配布し、対象の skill と `loop.sh` を共通入口へつなぐ。未設定・`legacy` は旧 Python、`rust` だけ Rust を使う。配布と専用設定先への実導入の検査は [docs/testing.md](docs/testing.md#段階-1b-の配布と導入の検査) に従う。
- C0a(#453)の入出力、C0b(#456)の予算・保持実体、C0c(#458)の単一子実行は実装済み。C0cは既存CLIへ未接続で、製品の登録表にも配る実行物にも入っていない。D2(#542)からは、C0aの共通入出力(`CommandIo`・`execute`)が製品のCLIの共通の部分として配る実行物に入り、C0bの上限の部品(`Budget`)を製品の`environment-guard`が、C0bの保持実体の部品(`dev_workflow_platform::fs`の`HeldDir`・`HeldFile`・`FileSnapshot`・`SnapshotMatch`・`FsError`)を製品の`loop-state`が使う。契約は [docs/design.md](docs/design.md#単一子の実行と回収c0c)、APIは [native/README.md](native/README.md#単一子の実行と回収c0c) にある。
- R4Sのloop-state用YAML・機密指定・globの純粋部品は#462で実装済み。調査元は#454。#462では公開CLI・配布・呼出元を変えなかった。D2(#542)からは、この部品(同梱のYAML解析の`workflow-yaml-parser`を含む)を製品の`loop-state`が使い、文字番号の列(`CodepointString`)を製品の`environment-guard`も使う。契約と唯一の承認済み差は [docs/design.md](docs/design.md#loop-state用の純粋部品r4s)、APIは [native/README.md](native/README.md#loop-state用の純粋部品r4s) にある。
- R4Aの`task-digest`は#460で開発用ソースへ実装済み。コマンドは未登録・未配布。D2(#542)からは、端末の幅を読む部品(`stdout_columns`)だけを製品の`loop-state`が使う。契約と必須比較は [docs/design.md](docs/design.md#本文の正規化と確認用の値r4a-task-digest)・[docs/testing.md](docs/testing.md#task-digestの比較r4a)にある。
- R4Bのorigin判定とGit設定の確認値は#461で開発用ソースへ実装済み。2つのコマンドは未登録・未配布。D2(#542)からは、端末の幅を読む部品(`stdout_columns`)を製品の`environment-guard`が、印字できる文字の表(`r4b_support/unicode.rs`)を製品の`loop-state`が使う。契約は [docs/design.md](docs/design.md#origin判定とgit設定の確認値r4b)、exampleの必須検査と約9分の比較手順は [docs/testing.md](docs/testing.md#r4bの比較)にある。
- R4Rのタスク本文の復元の内部部品は#473で開発用ソースへ実装済み。コマンド(`restore-taskmd`)は未登録・未配布。D2(#542)からは、地域設定の書き換え(`coerce_c_locale`)を配る実行物の`environment-guard`・`loop-state`が使い、ファイルの種類の定数(`S_IFDIR`・`S_IFLNK`・`S_IFMT`・`S_IFREG`)を`environment-guard`が使う。認めた差は2026-11-12 02:41の決定の`__CF_USER_TEXT_ENCODING`の1件だけ(Macの旧Pythonが子の環境に足す変数を比較から外す)。比べていない4件はS3I-A #474で決める。契約は [docs/design.md](docs/design.md#タスク本文の復元の内部部品r4r)、exampleの必須検査と比較の手順(`check_r4r.py --fixture <r4r_contractの絶対パス>`。Python3.10系・root以外の通常利用者と、Cコンパイラ `cc` が要る)は [docs/testing.md](docs/testing.md#r4rの比較)にある。
- S2Lのloop-stateの状態観測7コマンドは#468で開発用ソースへ実装した。D2(#542)で製品の`loop-state`として登録し、`DEV_WORKFLOW_ENGINE=rust`の`loop.sh`だけが呼ぶ(下のD2の項)。契約は [docs/design.md](docs/design.md#loop-stateの状態観測7コマンドs2l)、比較は [docs/testing.md](docs/testing.md#s2lの比較)にある。
- R4Uの文書のリンク検査(旧`check_links.py`のRust版)は#480で開発用ソースへ実装済み。未登録・未配布。製品の実行物は変えていない(mainの前に呼ぶ控えの処理は検査用の実行物だけにある)。旧版との比較はCIの必須ジョブ `r4u` で流し、`build` では流さない。旧版の固定期待のテストは `scripts/test_check_links.py`(`run-all.py` が集める)。契約と全コマンド共通の決定の当て方は [docs/design.md](docs/design.md#r4ucheck_linksの文書のリンク検査)、比較の流し方と件数は [docs/testing.md](docs/testing.md#check_links-の比較r4u)にある。
- R4D-1の診断のreftable(Gitが参照を表の形のファイルに保存する形式)読み取りは#481で開発用ソースへ実装済み。未登録・未配布であり、契約は [docs/design.md](docs/design.md#診断の-reftable-の読み取りr4d-1)、比較は [docs/testing.md](docs/testing.md#r4d-1-の-reftable-の比較) にある。
- R4D-3の保護記録(旧`take`が作る記録)の形式の検査と、参照の名前・REV・実名の検査と、参照の解決の手順(ファイルもGitも使わない部分)は#485で開発用ソースへ実装済み。未登録・未配布であり、後半(結び付け・専用の管理領域・子の起動)は#544で移した(下のR4D-3bの項)。比較のテストは`#[ignore]`で、Python3.10系・非root・整数の桁の上限4300が必須(Linuxでは本物の`take`のためのbash 4.0以上・git 2.45以上も)。契約は [docs/design.md](docs/design.md#保護記録の形式の検査と参照の解決r4d-3)、比較は [docs/testing.md](docs/testing.md#r4d-3-の保護記録と参照の比較) にある。
- R4D-2の診断の厳密なJSON・base64・確認用の値・応答の符号化と、上限付きの読み取り(`Reader`)は#484で開発用ソースへ実装済み。未登録・未配布であり、契約は [docs/design.md](docs/design.md#診断の-json-と上限付きの読み取りr4d-2)、比較(CIは必須ジョブ `r4d2`。Python3.10系・非rootが必須)は [docs/testing.md](docs/testing.md#r4d-2-の-json-と-reader-の比較) にある。
- R4D-2bの診断の子の監督・一時フォルダと道具の確かめ・後始末・応答の送出(旧`Runtime`と`diagnostic-output.py`)は#541で開発用ソースへ実装済み。未登録・未配布であり、契約は [docs/design.md](docs/design.md#診断の子の監督と応答の送出r4d-2b)、比較(`--r4d2b-compare`を付けたときだけ流れる。CIは必須ジョブ `r4d2b`。Python3.10系・非root・Cコンパイラ `cc` が必須)は [docs/testing.md](docs/testing.md#r4d-2b-の子の監督と送出の比較) にある。
- R4D-3bの保護記録と実物の結び付け・専用の管理領域・その中での参照の読み取りとGitの起動(旧`diagnostic-state.py`の`State`と`diagnostic-private.py`の`Private`の残り)は#544で開発用ソースへ実装済み。未登録・未配布であり、契約は [docs/design.md](docs/design.md#保護記録の結び付けと専用の管理領域r4d-3b)、比較(`--r4d3b-compare`を付けたときだけ流れる。CIは必須ジョブ `r4d3b`。Python3.10系・非root・Cコンパイラ `cc`・bash 4.0以上・git 2.45以上が必須で、MacではGNUの`stat`・`find`・`grep`も要る)は [docs/testing.md](docs/testing.md#r4d-3b-の結び付けと専用の管理領域の比較) にある。
- R4D-4の除外の計画(診断に出さないパスの指定を集めたファイル)の作成・引き継ぎ・公開・照合と、診断の引数の解析・機密指定の読み取り・式の検査(旧`diagnostic-plan.py`と、`diagnostic-git.py`・`diagnostic-paths.py`・`secret-profiles.py`の一部)は#486で開発用ソースへ実装済み。未登録・未配布であり、契約は [docs/design.md](docs/design.md#除外の計画r4d-4)、比較(`--r4d4-compare`を付けたときだけ流れる。CIは必須ジョブ `r4d4`。前提はR4D-3bと同じ物と、`requirements-dev.txt`の依存)は [docs/testing.md](docs/testing.md#r4d-4-の除外の計画の比較) にある。
- R4D-5の診断の観測(旧`diagnostic-views.py`の7つの操作)・除外の判定(旧`diagnostic-paths.py`の残り)・診断の入口(旧`diagnostic-git.py`の`main`)は#487で開発用ソースへ実装済み。未登録・未配布であり、契約は [docs/design.md](docs/design.md#診断の観測と入口r4d-5)、比較(`--r4d5-compare`を付けたときだけ流れる。CIは必須ジョブ `r4d5`。前提はR4D-4と同じ物で、Linuxでは`strace`も要る。旧版のテスト15本も両方の版で流す)は [docs/testing.md](docs/testing.md#r4d-5-の観測と入口の比較) にある。
- R4Gの保護記録の探索・reviewsの配置・内蔵のGit読取り(`pending-implementation`・`reviews-dir`・`implementation-git`)は#479で開発用ソースへ実装済み。未登録・未配布。契約と決定済みの差は [docs/design.md](docs/design.md#保護記録の探索reviewsの配置内蔵のgit読取りr4g)、必須の条件と比較の手順(`check_r4g.py --fixture <r4g_contractの絶対パス>`)は [docs/testing.md](docs/testing.md#r4gの比較)にある。Python3.10系・root以外の通常利用者・旧版を動かす本家のCPython 3.10.11・道具の版の基準(bash 5.2.21・coreutils 9.4・findutils 4.9.0・sed 4.9。違うLinuxではreviews-dirの比較が失敗する)が要る。Linuxでは`strace`と、`/proc`を隠す利用者の名前空間(`unshare -rm`)も要る(CIは`--require-strace --require-userns`を付ける)。
- R4EのMarkdownの表のXLSX出力(旧`md_tables_to_xlsx.py`)は#482で開発用ソースへ実装済み。未登録・未配布であり、製品の`dev-workflow md-tables-to-xlsx`は今までどおり「未知のコマンド」で終了2。認めた差は決定の表にあるものだけで、R4Eだけに当てる差はCSVの経路を移さないこと(2026-11-11 23:02)・XLSXを圧縮しないこと・一時ファイルを使わないこと(どちらも2026-11-12 00:28)である。契約と認めた差は [docs/design.md](docs/design.md#markdown-の表の-xlsx-出力r4e)、exampleの必須検査と比較の手順(`check_r4e.py --fixture <r4e_contractの絶対パス> --legacy-python <旧版用のvenvのpython>`。比較器はPython3.10系・root以外の通常利用者で流す。旧版用のvenvは配布元の修正が入っていないCPython 3.10.11で作り、`native/ci/r4e-requirements.txt` を `--no-deps --require-hashes` で入れる。Linuxでは`strace`が要る)は [docs/testing.md](docs/testing.md#r4eの比較)にある。
- S3I-Aの`implement-guard`のGitを呼ばない3コマンド(`taskmd-diff`・`restore-taskmd`・`cleanup`)と記録の読み取りは#474で開発用ソースへ実装済み。D3(#626)で製品の`implement-guard`として登録した。`take`は次の行のS3I-B #475で移した。`config-check`と`compare`の照合はS3I-C #476で、`compare`の取り直しと判定はS3I-C2 #579で移した。契約と当てた決定は [docs/design.md](docs/design.md#implement-guardのgitを呼ばない3コマンドと記録の読み取りs3i-a)、exampleの必須検査と比較の手順(`check_implement_guard.py --fixture <implement_guard_contractの絶対パス>`。Python3.10系・root以外の通常利用者・Cコンパイラ `cc`・基準の版の容器〈Ubuntu 24.04・bash 5.2.21など〉が要る。旧版の測定の照らし`implement_guard_measure.py --check`と変異の確かめはCIで流さず手元で流す)は [docs/testing.md](docs/testing.md#s3i-aの比較)にある。
- S3I-Bの`implement-guard`の`take`は#475で開発用ソースへ実装済み。D3(#626)で製品の`implement-guard`として登録した。Rustが起動するのは`git`と退避の`cp -a`だけ(2026-11-27 15:45の決定。S3I-Bの退避に限る)。契約と認めた差は [docs/design.md](docs/design.md#implement-guardのtakes3i-b)、比較の手順(`check_implement_guard_take.py --require-strace --fixture <implement_guard_contractの絶対パス>`。必要な環境はS3I-Aと同じで、Linuxでは`strace`も要る)は [docs/testing.md](docs/testing.md#s3i-bの比較)にある。CIでは必須ジョブ`implement-guard-take`(上限60分)と`implement-guard-take-universal`(上限20分)で流す。
- S3I-Cの`implement-guard`の`config-check`の全部と、`compare`のGitを呼ぶ前の照合は#476で開発用ソースへ実装済み。D3(#626)で製品の`implement-guard`として登録した。`compare`の取り直しと判定は、次の行のS3I-C2 #579で移した。hooksか設定が記録と違えば、gitを1回も起動せずに止まる。新しく認めた差は無い。契約は [docs/design.md](docs/design.md#implement-guardのconfig-checkとcompareの照合s3i-c)、比較の手順(`check_implement_guard_compare.py --require-strace --fixture <implement_guard_contractの絶対パス>`。必要な環境はS3I-Bと同じ)は [docs/testing.md](docs/testing.md#s3i-cの比較)にある。CIでは必須ジョブ`implement-guard-compare`(上限60分)と`implement-guard-compare-universal`(上限20分)で流す。
- S3I-C2の`implement-guard`の`compare`の取り直しと判定は#579で開発用ソースへ実装済み。D3(#626)で製品の`implement-guard`として登録した。これで旧`implement-guard.sh`の6つのサブコマンドが、検査専用の入口で最後まで動く。境界の印(終了99)は消した。Rustが起動するのは`git`だけ。新しく比較の前提の外にしたのは、実行の途中でファイルが差し替わる3つの形だけ(2026-12-28の決定。中身が開いたプロセスで変わる特別なファイル・Rustがメモリに持つ`config-before-<n>`と`config-after-<n>`・`/dev/stdin`へのリンク)。`take`と`config-check`に残っていた差は#580で直した(途中のファイルを外から替える形を比較の前提の外にする決定は、2026-12-30に`take`と`config-check`へ広げた)。契約は [docs/design.md](docs/design.md#implement-guardのcompareの取り直しと判定s3i-c2)、比較はS3I-Cと同じ比較器とCIのジョブで流し、手順は [docs/testing.md](docs/testing.md#s3i-cの比較)にある。
- S3Dの`diff-snapshot.sh`の全モードは#472で開発用ソースへ実装済み。D3(#626)で製品の`diff-snapshot`として登録した。D2(#542)からは、R4Sの部品が`#[path]`で読み込むYAMLの再帰の上限の部品(`core/src/s3d_profile/parser_budget.rs`と、その中の`legacy_parser.rs`・`legacy_scanner.rs`)が、配る実行物の`loop-state`の中に組み込まれる。製品の`loop-state`はこの部品の入力(`snapshot`)に`None`を渡すので、この部品は動かない。契約と承認済みの差は [docs/design.md](docs/design.md#diff-snapshotの全モードs3d)、比較の流し方と容器で約18分(1,068秒)の実測は [docs/testing.md](docs/testing.md#s3dの比較)、APIは [native/README.md](native/README.md#diff-snapshotの全モードs3d) にある。対象のルートが決まるまでの`git`は、作業場所を引き継ぐ(#593)。比較の群`launch-cwd`(37件)で、権限の無い作業場所と消えた作業場所からの起動を比べる。Macは、IntelとAppleの2機種の比較が合格。
- S3Dの専用比較は、Python3.10系(PyYAML 6.0.3)・非root・GNU道具・実`git-lfs`・Linuxでは`strace`が必須。版に依る欄の基準はUbuntu 24.04の版で、Macは未実施として記録する。CIでは新しい必須ジョブ `s3d`(4機種)と `s3d-universal`(Mac 2機種)で流す。
- R4Aの残り5本(`resolve-task-store`・`candidate-keys`・`host-argv`・`loop-task-text`・`loop-child-output`)は#471で開発用ソースへ実装済み。未登録・未配布。認めた差と比較の前提の外は、利用者の決定7つ(2026-11-11 15:53・17:45・17:58〜22:38・22:31、2026-11-12 00:28・00:42・08:55)の範囲だけ。契約は [docs/design.md](docs/design.md#残り5本の解析補助r4a)、APIは [native/README.md](native/README.md#残り5本の解析補助r4a)、必須比較(本家CPython 3.10.11・root以外・`cc` が要る。比較器は、自分を動かしたPythonで旧版を動かす。比較器を本家3.10.11のPythonで起動する)は [docs/testing.md](docs/testing.md#残り5本の解析補助の比較r4a)にある。
- R4Cの候補の採用と改名(旧`adopt-candidate.py`)は#478で開発用ソースへ実装済み。製品の登録表にも配る実行物にも入っていない。事前検査は#472のS3Dへ、候補解析は#471の`candidate_keys::check_text`へつないだ。認めた差と比較の前提の外は、全コマンドの決定(2026-11-11 17:45・17:58〜22:38・22:24・22:31、2026-11-12 00:28・00:35・00:42・02:41・06:58・08:55、旧版が起動する道具・補助が無いときは11-11 23:19)の範囲と、#616の1つ(作業場所の親に通る権限が無い場所からの、本体の相対の起動)だけ。契約は [docs/design.md](docs/design.md#候補の採用と改名r4c)、APIは [native/README.md](native/README.md#候補の採用と改名r4c)、必須比較(`check_adopt_candidate.py --fixture <adopt_candidate_contractの絶対パス> --diff-snapshot-fixture <同じ成果物のdiff_snapshot_contractの絶対パス> --old-python <本家CPython 3.10.11のpython>`。本家CPython 3.10.11・root以外・bash 4.0以上とGNUの道具・基準の版の容器〈Ubuntu 24.04〉が要る。Linuxでは`unshare -rm`も要り、CIは`--require-userns`を付ける)は [docs/testing.md](docs/testing.md#r4cの比較)にある。
- S2Eのenvironment-guardの設定とスクリプトの比較(無人ループを始めたときと今で、設定とスクリプトが同じかを比べる検査)の9コマンドと内部reader(旧`environment-guard.py`)は#470で開発用ソースへ実装した(#470では版と`CHANGELOG.md`は変えていない)。D2(#542)で9コマンドを製品の`environment-guard`・`environment-guard-held`として登録し、`DEV_WORKFLOW_ENGINE=rust`の`loop.sh`だけが呼ぶ(下のD2の項)。内部readerは製品から使わない。認めた差と比較の前提の外は、利用者の決定(2026-11-11 16:13のU1〜U7。S2Eに限る)と、全コマンドの決定(2026-11-11 17:45・17:58〜22:38・22:24・22:31・23:19、2026-11-12 00:28・00:35・00:42・02:41・06:58・08:55)と、`SIGINT`を送る時点についての管理担当の判断(2026-12-27。S2Eの`exec`・`verify-pair`に当てる)の範囲だけ。11-12 09:58・14:24の決定はS2Eに当たらない(理由は設計の節)。`PYTHONOPTIMIZE`は、旧guardの出力を変えないので読まない(00:28の決定は、出力を変える物だけを再現する)。契約と認めた差は [docs/design.md](docs/design.md#environment-guardの設定とスクリプトの比較と内部readers2e)、APIは [native/README.md](native/README.md#environment-guardの設定とスクリプトの比較s2e)、比較(`check_s2e.py --fixture <s2e_contractの絶対パス>`。Python3.10系・root以外・`git`・`python3`・`bash`が要る。Macの経路は`S2E_SIMULATE_MAC=1`で模擬でき、終了コード3は模擬の合格)と必要な環境は [docs/testing.md](docs/testing.md#s2eの比較)にある。比較は`build`・`verify-universal`に入れず、新しい必須ジョブ`s2e`(上限120分)と`s2e-universal`(上限60分)で流す。
- R4H-1のhost-checkの6コマンド(`identity`・`same`・`proof-get`・`proof-match`・`probe-judge`・`proof-write`)と9コマンドの引数の解析(旧`host-check.py`)は#550で開発用ソースへ実装済み。コマンドは製品の登録表にも配る実行物にも入っていない。残りの3コマンドの本体は、R4H-3 #549で足した(下の項)。認めた差と比較の前提の外は、全コマンド共通の決定と、R4Hに限る管理担当の決定(2026-11-27 21:10・2026-11-28 10:50)の範囲だけ。契約と決定の表は [docs/design.md](docs/design.md#host-checkの実体の確かめと証明の6コマンドr4h-1)、APIは [native/README.md](native/README.md#host-checkの実体の確かめと証明r4h-1)、比較(`check_r4h.py --fixture <r4h_contractの絶対パス>`。本家CPython 3.10.11・root以外・地域設定`en_US.UTF-8`が要る。Linuxでは`script`と`unshare -rm`も要り、CIは`--require-userns`を付ける)は [docs/testing.md](docs/testing.md#r4h-1の比較)にある。`r4h_contract`の単体検査は`cargo test --locked -p dev-workflow-cli --example r4h_contract -- --skip environment_guard::`で流す(S2Eのテストは`s2e_contract`で流す)。比較は`build`に入れず、必須ジョブ`r4h`・`r4h-universal`(上限50分ずつ)で流す。同じジョブの中で、R4H-2・R4H-3・R4H-1の順に流す(内側の上限は4分・10分・25分)。
- R4H-2のhost-checkの権限の宣言の読み取りと許可の判定(旧`host-check.py`の422〜974行)は#548で開発用ソースへ実装済み。部品だけで、製品の登録表にも配る実行物にも入っていない。3コマンドの本体は、R4H-3 #549でつないだ。Rustは、PyYAMLが無い環境でもYAMLとの照らし合わせを行う(2026-12-25の決定)。PyYAMLがある環境の旧版との差は1件も認めない。同梱のYAMLの部品の、旧版と違う所を2つ直した。v4.56.0とv4.56.1で配った`loop-state`にあった旧版との差3種類は、D3(#626)で作り直した実行ファイルで直る(記録は#574)。契約は [docs/design.md](docs/design.md#host-checkの権限の宣言の読み取りと許可の判定r4h-2)、APIは [native/README.md](native/README.md#host-checkの権限の宣言と許可の判定r4h-2)、比較(`check_r4h2.py --fixture <r4h_contractの絶対パス>`。本家CPython 3.10.11・PyYAML 6.0.3・root以外が要る)は [docs/testing.md](docs/testing.md#r4h-2の比較)にある。CIでは、必須ジョブ`r4h`・`r4h-universal`の中で、最初に流す。
- R4H-3のhost-checkの3コマンド(`grants`・`component-policy`・`init-sanitize`)の本体は#549で開発用ソースへ実装済み。これで旧`host-check.py`の9コマンドが、検査専用の入口で全部動く。コマンドは製品の登録表にも配る実行物にも入っていない。控えの隣の`environment-guard.py`のコピーは、SHA-256を照らすだけで実行しない(2026-12-25の決定。R4Hに限る)。実行ファイルとコピーが同じ配布物の物であることは、製品へつなぐ単位が確かめる。認めた差は3種類・7件だけで、閉じた標準入力の1件と、PyYAMLが無い旧版との6件である。PyYAMLがある旧版との差は、閉じた標準入力のほかに1件も認めない。比較の前提の外は、コピーと2つのハッシュ値をそろえて書き換えた入力と、全コマンド共通の決定の範囲だけ。契約と決定は [docs/design.md](docs/design.md#host-checkのgrantsとcomponent-policyとinit-sanitizer4h-3)、APIは [native/README.md](native/README.md#host-checkのgrantsとcomponent-policyとinit-sanitizer4h-3)、比較(`check_r4h3.py --fixture <r4h_contractの絶対パス>`。本家CPython 3.10.11・PyYAML 6.0.3・root以外・`git`・地域設定`en_US.UTF-8`が要る)は [docs/testing.md](docs/testing.md#r4h-3の比較)にある。`scripts/test_host_check.py`か`loop-selftest.sh`の対象の節を変えたら、`native/ci/r4h_fixtures/r4h3_cases.json`の一覧も直す。CIでは、必須ジョブ`r4h`・`r4h-universal`の中で、R4H-2の次に流す。
- D2(#542)では、S2L・S2Eを製品に`loop-state`・`environment-guard`・`environment-guard-held`として登録し、`loop.sh`の`DEV_WORKFLOW_ENGINE=rust`の経路から、照らした実行ファイルのバイト列を新しい読み込み器(`loop.sh`の`NATIVE_LOADER`)で起動する。未設定・`legacy`は旧Pythonのまま。hook・`host-check.py`・`loop-permission.py`・3つのSKILL.mdの固定の読み込み器は変えない。管理担当の回答Q1〜Q6・起動の形・承認済みの差は [docs/design.md](docs/design.md#loop-stateとenvironment-guardの配布d2)、検査(loop-selftestのrustの単位・`scripts/loop-selftest-rust.tsv`・読み込み器の単体)と流し方は [docs/testing.md](docs/testing.md#d2の検査)、比較器`check_d2.py`(製品を`DEV_WORKFLOW_TEST_NATIVE_BINARY`で渡す。CIの必須ジョブ`d2`・`d2-universal`)は [native/README.md](native/README.md#製品への登録と新しい読み込み器d2) にある。
- D3(#626)では、S3Dを`diff-snapshot`、S3I-A〜S3I-C2を`implement-guard`として製品に登録し、do-taskとship-taskの手順を共通入口`launch.sh`からの起動に変えた。Rustを使うのは`DEV_WORKFLOW_ENGINE=rust`のときだけで、未設定・`legacy`は旧版の`.sh`を起動する。旧版の2本は変えない。段階4の旧Pythonの5本が中で起動する`diff-snapshot.sh`は、`rust`でも旧版のまま。実行ファイルは大きさ優先(`opt-level = "s"`)で作る。`rust`で標準出力か標準エラーが閉じていれば、入口が終了1で止める。`restore-taskmd`は単独では登録しない。決めたことと差は [docs/design.md](docs/design.md#diff-snapshotとimplement-guardの配布d3)、検査と流し方は [docs/testing.md](docs/testing.md#d3の検査)、CIの必須ジョブ(`d3-guard`・`d3-snapshot`と、それぞれの`-universal`)は [native/ci/README.md](native/ci/README.md#d3の必須比較配る実行ファイル)、APIは [native/README.md](native/README.md#diff-snapshotとimplement-guardの製品への登録d3) にある。
- R4X-1の`implement-agent.sh`の引数の検査の区間(1〜714行と725行)は#545で開発用ソースへ実装済み。製品の登録表にも配る実行物にも入っていない。境界の印は、R4X-3で無くなった。契約と当てた決定(道具を起動する2つの場合を含む)は [docs/design.md](docs/design.md#implement-agentの引数の検査の区間r4x-1)、比較(`check_implement_agent.py --fixture <implement_agent_contractの絶対パス>`。Python3.10系・root以外・Cコンパイラ `cc`〈組めなければ失敗〉・基準の版の容器〈Ubuntu 24.04・日本語の包み・`strace`・`localedef`〉が要る)と件数は [docs/testing.md](docs/testing.md#r4x-1の比較)にある。CIでは必須ジョブ`implement-agent`(上限30分)と`implement-agent-universal`(上限15分)で流す。
- R4X-2の`implement-agent.sh`の保護領域の作成からdry-runまで(715〜936行と965〜974行)は#565で開発用ソースへ実装済み。未登録・未配布。`--dry-run`は旧版の最後(終了値0)まで動き、付けない起動は937行のヘルプ照合(R4X-3)へ進む。契約と当てた決定(R4X-2に限る2026-12-25の2つ〈Macのフォルダの固定・時刻帯の前提の外の3種類〉を含む)は [docs/design.md](docs/design.md#implement-agentの保護領域の作成からdry-runまでr4x-2)、APIは [native/README.md](native/README.md#implement-agentの保護領域の作成からdry-runまでr4x-2)、比較は [docs/testing.md](docs/testing.md#r4x-2の比較)にある。比較器とCIのジョブはR4X-1と同じで、基準の版の容器に`tzdata`・`tzdata-legacy`・`language-pack-fr`・`language-pack-fr-base`も要る(フランス語の2つは、`review-agent`の比較には入れない)。#583で、動かす文字コードをUTF-8・ASCII・EUC-JP(Linuxだけ)・ISO-8859系の15種にそろえ、ほかと、合わない地域設定のデータは448行の所で終了値20で止める。認めた差は [docs/design.md](docs/design.md#文字コードの扱い583)、件数と手元の測定は [docs/testing.md](docs/testing.md#文字コードの比較583)にある。Macの実機で旧版と比べるときだけ、`--mac-old-bash <bash 5.2.21の絶対パス>`(`rm`を替えるなら`--mac-rm <絶対パス>`も)を渡す([手順](docs/testing.md#mac-の実機で旧版と比べる583))。渡さないMacは、いつも固定の期待と比べる。exampleの単体検査は`cargo test --locked -p dev-workflow-cli --example implement_agent_contract -- --skip environment_guard:: --skip host_check::`で流す。
- R4X-3の`implement-agent.sh`のヘルプ照合から後(937〜964行と975〜1054行)は#566で開発用ソースへ実装済み。未登録・未配布。これで`implement-agent.sh`の全部の行が、検査専用の入口で動く。`timeout`(無ければ`gtimeout`)は旧版と同じ形で起動し、どちらも使えないときはRustが期限を数える(2026-12-26の決定。R4X-3に当てる)。比べる文字コードはUTF-8・ASCII・EUC-JP・ISO-8859系だけで、ほかは終了値20で止まる(#583)。契約と当てた決定は [docs/design.md](docs/design.md#implement-agentのヘルプ照合から後r4x-3)、APIは [native/README.md](native/README.md#implement-agentのヘルプ照合から後r4x-3)、比較(`check_implement_agent_run.py --fixture <implement_agent_contractの絶対パス>`。必要な環境はR4X-2と同じ)は [docs/testing.md](docs/testing.md#r4x-3の比較)にある。CIのジョブはR4X-1と同じ2つで、`check_implement_agent.py`の後に流す。変異は`implement_agent_mutations.py --set run`で手元だけで流す。
- R4X-4の`review-agent.sh`のランナーを起動する前まで(1〜927行のうち、ランナーを起動しない部分)は#567で開発用ソースへ実装済み。未登録・未配布。`--dry-run`は旧版の最後(終了値0)まで動き、付けない起動はランナーの起動(R4X-5)へ進む。動かす文字コードはUTF-8・ASCII・EUC-JP・ISO-8859系だけで、ほかは終了値20で止まる(MacではEUC-JPも止まる。2026-12-27の決定)。配布の前にオーナーに確かめる一覧が2つある(旧版では動いていたが止まるもの・旧版のbashの版によって進むもの)。契約・2つの一覧・認めた差は [docs/design.md](docs/design.md#review-agentのランナーを起動する前までr4x-4)、APIは [native/README.md](native/README.md#review-agentのランナーを起動する前までr4x-4)、比較(`check_bash_text.py`と`check_review_agent.py --fixture <review_agent_contractの絶対パス>`。必要な環境はR4X-2と同じで、`unshare -rm`も要り、手元の容器には`--security-opt seccomp=unconfined`と`--security-opt apparmor=unconfined`の両方を付ける)は [docs/testing.md](docs/testing.md#r4x-4の比較)にある。Macの比べる相手は、gettextのlibintlとつながったbashだけである(2026-12-27の決定)。x86_64とarm64の比較は合格した。exampleの単体検査は`cargo test --locked -p dev-workflow-cli --example review_agent_contract -- --skip environment_guard:: --skip host_check::`で流す。CIでは必須ジョブ`review-agent`・`review-agent-universal`で流す(比較の全件は`build`に入れない)。
- R4X-5の`review-agent.sh`の起動から後と出力の正規化(456〜521行と858〜1198行)は#568で開発用ソースへ実装済み。未登録・未配布。これで`review-agent.sh`の全部の行が、検査専用の入口で動き、R4X-4の境界の印は無くなった。`python3`は在るかだけを見て起動せず、旧版のPython(本家CPython 3.10.11)と同じ正規化をRustの中で行う。`jq`は、旧版が起動するときだけ同じ引数で起動する。一時フォルダの中のファイル(正規化で作る物に限る)が普通のファイルでないとき、Rustは終了値10で止まる。配布の前にオーナーに確かめる一覧に足した項目がある。契約・安全の性質・認めた差は [docs/design.md](docs/design.md#review-agentの起動から後と出力の正規化r4x-5)、APIは [native/README.md](native/README.md#review-agentの起動から後と出力の正規化r4x-5)、比較(`check_review_agent_run.py --fixture <review_agent_contractの絶対パス>`。必要な環境はR4X-4と同じ物と、Linuxでは`jq` 1.7.1・`mawk` 1.3.4・`gawk` 5.2.1の決めた版)は [docs/testing.md](docs/testing.md#r4x-5の比較)にある。CIのジョブはR4X-4と同じ2つで、`check_review_agent.py`の後に流す。変異は`review_agent_mutations.py --set run`で手元だけで流す。
- R4JのIssue本文の取得・更新・作成(旧`issue-body.py`の5コマンド`preflight`・`snapshot`・`update`・`check-checkboxes`・`create`)は#498で開発用ソースへ実装済み。コマンドは製品の登録表にも配る実行物にも入っていない。版と`CHANGELOG.md`は変えていない。認めた差と比較の前提の外は、全コマンドの決定(2026-11-11 17:45・17:58〜22:38・22:24・22:31・23:19、2026-11-12 00:28・00:35・00:42・02:41・06:58・08:55)と、R4Jの管理担当の判断(2026-11-13の2つ〈兄弟のスクリプトが無い配置は比べない・子の`LC_CTYPE`には08:55の決定を当てる〉と2026-11-28の3つ〈SIGINTを送る時点・親だけに効く書き込みの差し込み・json-depthの5件を親だけの差し込みに替えること〉)の範囲だけ。旧版はbashを使わないので、bashだけの決定(22:31のbash自身の行・09:58・14:24)は当たらない。契約と当てた決定は [docs/design.md](docs/design.md#issue本文の取得更新作成r4j)、APIは [native/README.md](native/README.md#issue本文の取得更新作成r4j)、比較(`(cd native && R4J_PYTHON=<本家CPython 3.10.11と同じ中身のpython> cargo test --locked -p dev-workflow-cli --test issue_body -- --r4j-compare)`。root以外の通常利用者とCコンパイラ `cc` が要る。`R4J_PYTHON`は必須で、PATHの`python3`で代えない。`--r4j-compare`を付けない`cargo test --locked`では流れず、`R4J の比較は流していない: `で始まる1行を出して終了0)は [docs/testing.md](docs/testing.md#r4jの比較)にある。比較は`build`・`verify-universal`に入れず、新しい必須ジョブ`r4j`(4機種・上限30分。[native/ci/README.md](native/ci/README.md#r4jの必須比較))で流す。
- R4Kの実装の担当の選択の保存(旧`implementer-choice.py`の3コマンド`status`・`record`・`secret-set`)は#588で開発用ソースへ実装済み。コマンドは製品の登録表にも配る実行物にも入っていない。版と`CHANGELOG.md`は変えていない。旧版が起動するPythonとbashの補助2本は、自分の実行物を子として起動して代える。`SIGCHLD`を既定へ戻すことと、`grep`が`-z`を読むかの確かめは、旧版より強めた。認めた差と比較の前提の外は、#400のD5と全コマンドの決定、R4Kの設計の表、全体の管理担当の2026-12-27の一連の決定(正規表現の子の中の`grep`のfd 2の種類・標準入力を読まずに終わる偽物の`grep -Eiqz`の4件〈終了値1・2の短い文の2件と、旧版も流すたびに変わる終了値0の2件〉)の範囲だけ。検査専用の差し込み(`DEV_WORKFLOW_R4K_TEST_HOOKS`)は検査入口だけが読む。契約と決定の表は [docs/design.md](docs/design.md#実装の担当の選択の保存r4k)、APIは [native/README.md](native/README.md#実装の担当の選択の保存r4k)、比較(`check_implementer_choice.py --fixture <implementer_choice_contractの絶対パス>`。本家CPython 3.10.11・PyYAML 6.0.3・root以外・Cコンパイラ `cc` が要る。Linuxではbash 5.2.21〈CIのUbuntu 24.04の版。違う版では全件の比較が不合格で終わる〉とGNUの`grep`も要る。比較器は、自分を動かしたPythonで旧版を動かす)は [docs/testing.md](docs/testing.md#r4kの比較)にある。`implementer_choice_contract`の単体検査は`cargo test --locked -p dev-workflow-cli --example implementer_choice_contract -- --skip environment_guard:: --skip diff_snapshot::`で流す。IntelとAppleのMacの実機では、その機種だけのビルドで全件が合格した。CIの本番のジョブと、署名後のMac共通の実行物での比較は未確認。比較は`build`・`verify-universal`に入れず、必須ジョブ`r4k`・`r4k-universal`(上限15分ずつ)で流す。
- R4Nの確認済みSHAの公開(旧`publish-guard.py`)は#546で開発用ソースへ実装済み。コマンドは製品の登録表にも配る実行物にも入っていない。版と`CHANGELOG.md`は変えていない。確かめの補助2本(`origin-repo.py`・`git-config-digest.py`)は、Pythonの代わりに自分の実行物を子として起動する。認めた差と比較の前提の外は、#400のD5と全コマンドの決定、R4Nの管理担当の判断(2026-11-27の3つと、`SIGINT`を送る時点についての2026-12-27の1つと、2回目の`SIGINT`の後の標準エラーの形についての2026-12-28の1つ〈比べない条件。#597〉)の範囲だけ。契約と決定の表は [docs/design.md](docs/design.md#確認済みshaの公開r4n)、APIは [native/README.md](native/README.md#確認済みshaの公開r4n)、比較(`check_r4n.py --binary <publish_guard_contractの絶対パス> --old-python <本家CPython 3.10.11のpython>`。Python3.10系・root以外・`git`・Cコンパイラ `cc` が要る。CIのLinuxは`--require-netns`を付ける)は [docs/testing.md](docs/testing.md#r4nの比較)にある。`publish_guard_contract`の単体検査は`cargo test --locked -p dev-workflow-cli --example publish_guard_contract -- --skip diff_snapshot::`で流す。比較は`build`に入れず、新しい必須ジョブ`r4n`・`r4n-universal`(上限110分ずつ)で流す。
- R4Lのloop-startupの起動先の解決(旧`loop-startup.py`)は#547で開発用ソースへ実装済み。コマンドは製品の登録表にも配る実行物にも入っていない。版と`CHANGELOG.md`は変えていない。認めた差と比較の前提の外は、全コマンドの決定と、R4Lに限る決定(2026-12-25)の範囲だけ。残った差は3つで、どれも`SIGINT`の扱いである。検査専用の差し込み(`DEV_WORKFLOW_R4L_TEST_HOOKS`・`DEV_WORKFLOW_R4L_TEST_PADDING`)はexampleだけが読み、製品の入口は受け付けない。契約と残った差は [docs/design.md](docs/design.md#loop-startupの起動先の解決r4l)、APIは [native/README.md](native/README.md#loop-startupの起動先の解決r4l)、比較(`check_loop_startup.py --fixture <loop_startup_contractの絶対パス>`。本家CPython 3.10.11・root以外が要る。比較器は、自分を動かしたPythonで旧版を動かす。Linuxでは`strace`・inotifyと、1540以上の`ulimit -n`も要る。全件の合格には基準の版の容器〈Ubuntu 24.04・glibc 2.39〉が要り、容器には`--security-opt seccomp=unconfined`を付け、`/tmp`をtmpfsにしない)と負荷の下の20回の流し方は [docs/testing.md](docs/testing.md#r4lの比較)にある。比較は`build`・`verify-universal`に入れず、必須ジョブ`r4l`(上限60分)と`r4l-universal`(上限55分)で流す。
- R4P-1の許可の仲介の判定(旧`loop-permission.py`のうち、`git`・`gh`・設定とスクリプトの比較の例外を除く全部)は#601で開発用ソースへ実装済み。残りはR4P-2 #602で移した(次の項)。コマンドは製品の登録表にも配る実行物にも入っていない。版と`CHANGELOG.md`は変えていない。旧版が応答を出さずに落ちる入力は、`deny`・終了0にする(2026-12-28の決定。R4Pに限る)。検査専用の差し込み(`LOOP_PERMISSION_CONTRACT_NOW`・`LOOP_PERMISSION_CONTRACT_PANIC`・`LOOP_PERMISSION_CONTRACT_BATCH`)はexampleだけが読む。契約と認めた差は [docs/design.md](docs/design.md#許可の仲介の判定r4p-1)、APIは [native/README.md](native/README.md#許可の仲介の判定r4p-1)、比較(`check_loop_permission.py --fixture <loop_permission_contractの絶対パス>`。本家CPython 3.10.11・root以外・`git`が要る。比較器は、自分を動かしたPythonで旧版を動かす)と変異の流し方は [docs/testing.md](docs/testing.md#r4p-1の比較)にある。`loop_permission_contract`の単体検査は`cargo test --locked -p dev-workflow-cli --example loop_permission_contract -- --skip environment_guard:: --skip host_check:: --skip publish_guard::`で流す。比較は`build`に入れず、必須ジョブ`r4p`・`r4p-universal`(上限25分ずつ)で流す。
- R4P-2の許可の仲介の判定の残り(旧`loop-permission.py`の`git`・`gh`・設定とスクリプトの比較の例外)は#602で開発用ソースへ実装済み。これで、旧版の判定の全部が検査専用の入口で動く。コマンドは製品の登録表にも配る実行物にも入っていない。版と`CHANGELOG.md`は変えていない。起動する子は、`git`の4つの形と、自分の実行物を`argv[0]`=`origin-repo.py`で動かすoriginの確かめだけである。新しく認めた差は無い。比べる旧版の版は、R4P-1の比較器の`LEGACY_SHA256`に固定する。契約は [docs/design.md](docs/design.md#許可の仲介の判定の残りr4p-2)、APIは [native/README.md](native/README.md#許可の仲介の判定の残りr4p-2)、比較(`check_loop_permission_git.py --fixture <loop_permission_contractの絶対パス>`。本家CPython 3.10.11・root以外・`git`が要る)と変異の流し方は [docs/testing.md](docs/testing.md#r4p-2の比較)にある。CIでは、必須ジョブ`r4p`・`r4p-universal`の中で、R4P-1の比較器の次に流す。
- R4V-1のreview-guardの土台と`start`・`take`・`seal`(旧`review-guard.py`)と、8コマンドの引数の解析は#590で開発用ソースへ実装済み。コマンドは製品の登録表にも配る実行物にも入っていない。版と`CHANGELOG.md`は変えていない。残りの5コマンドのうち、`verify`・`attest`・`finalize`・`pr-evidence`はR4V-2 #591、`run-checks`はR4V-3 #592で移した(次の2つの項)。2つの単位へ渡す入口の表・ファイルの分担・受領書の形は、設計の節に固定した。事前検査は、自分の実行物を子にして行い、実行物が途中で変わったら止まる。認めた差と比較の前提の外は、全コマンドの決定と、R4Vの管理担当の決定(2026-12-27)と、R4V-1の単位の判断(2026-12-27・2026-12-28)の範囲だけ。S3Dの部品が原因の差は#593で直し、待つ印は外した(Macは、IntelとAppleの2機種の比較が合格)。契約と認めた差は [docs/design.md](docs/design.md#review-guardの土台とstarttakesealr4v-1)、APIは [native/README.md](native/README.md#review-guardの土台とstarttakesealr4v-1)、比較(`check_review_guard.py --fixture <review_guard_contractの絶対パス>`。本家CPython 3.10.11〈Linuxではpidfdがある物〉・root以外・`git`・GNUの`grep`・`bash`・Cコンパイラ `cc` が要る。比較器は、自分を動かしたPythonで旧版を動かす)と、`review_guard_contract`の単体検査の`--skip`の並び(7つ)と、手元だけで流す変異(`check_review_guard_mutations.py`)は [docs/testing.md](docs/testing.md#r4v-1の比較)にある。比較は`build`・`verify-universal`に入れず、必須ジョブ`r4v`・`r4v-universal`(上限60分ずつ)で流す。Macだけは、比較を2つのジョブに分ける(`r4v`は`thin`、`r4v-universal`は`universal`。Intel Macは、R4V-3で`thin`を2本・`universal`を3本に分けた。比較器自身の検査は`thin`の1本目だけが流す)。Mac共通の実行ファイルで全件は流していない。R4V-1の確定する版の`--part`なしの全件は、CPUごとの実行ファイルで、Mac 2機種とも合格した(run 52188602902・2026-12-28)。比較器・場面・Rustを変えたら、確定の前にもう1回ずつ手で流す。Intelは、同じ実行ファイル(sha256が同じ)で、`thin`と`universal`の全部の本(今は5本)を流して代えてよい。Appleは、同じPRに入れる後の単位の、確定する版の1回で代えてよい。合格するまで、そのPRを開かない([条件](docs/testing.md#r4v-1のmacの比較の分け方))。CIの2つのジョブの緑では代えない(例外は6本目の束のPRの1回だけで、全件を段階4の配布のPRの前へ回した。同じ条件の所に書いた)。
- R4V-2のreview-guardの`verify`・`attest`・`finalize`・`pr-evidence`(旧`review-guard.py`の902〜1064行と1302〜1376行)は#591で開発用ソースへ実装済み。コマンドは製品の登録表にも配る実行物にも入っていない。版と`CHANGELOG.md`は変えていない。8コマンドとも、引数を読む前に時刻帯のファイルを確かめ、壊れていれば終了1で止まる。認めた差と比較の前提の外は、R4V-1と同じ決定と、時刻帯の3種類についての管理担当の回答(2026-12-28)の範囲だけ。契約と認めた差は [docs/design.md](docs/design.md#review-guardのverifyattestfinalizepr-evidencer4v-2)、APIは [native/README.md](native/README.md#review-guardのverifyattestfinalizepr-evidencer4v-2)、件数と変異は [docs/testing.md](docs/testing.md#r4v-2の比較)にある。比較器・必要な環境・CIのジョブと上限・Macの分け方は、R4V-1と同じ。比較器は1回の起動で、R4V-1〜3の場面を全部流す(件数は次の項)。R4V-2のMacの確かめは、Intelの`thin`と`universal`の2本で行い、どちらも合格した(2026-12-28)。Appleは#592の版でまとめて流し、不一致は0件だった(2026-12-30。[時間と、PRを開く条件](docs/testing.md#r4v-2の時間))。止まる条件か不一致の条件を変えたら、`native/ci/review_guard_fixtures/r4v2_lines.json`の一覧も直す。
- R4V-3のreview-guardの`run-checks`と、出力の値を伏せる処理(旧`review-guard.py`の1067〜1299行)は#592で開発用ソースへ実装済み。これで8コマンドとも本体がそろった。コマンドは製品の登録表にも配る実行物にも入っていない。版と`CHANGELOG.md`は変えていない。品質コマンドは、R4Qの部品を使い、自分の実行ファイルを監督の子(先頭の引数が`--review-guard-check-process`)にして流す。起動の前と返った後に、実行ファイルが変わっていないかを確かめ、変わっていれば検証用のコピーを残して止まる。認めた差と比較の前提の外は、R4V-1と同じ決定と、`SIGCHLD`を無視したLinuxの起動と監督の子の入口についての管理担当の回答(2026-12-28)と、伏せ字の差の決定(2026-12-29)の範囲だけ。Macでは、Rustは環境変数`__CF_USER_TEXT_ENCODING`の値を伏せず、旧版より少なく伏せる(配布の前にオーナーに見せて確かめる)。契約と認めた差は [docs/design.md](docs/design.md#review-guardのrun-checksr4v-3)、APIは [native/README.md](native/README.md#review-guardのrun-checksr4v-3)、件数と変異は [docs/testing.md](docs/testing.md#r4v-3の比較)にある。比較器・必要な環境・CIのジョブと上限・Macの分け方は、R4V-1と同じ。比較器は1回の起動で、R4V-1〜3の場面を全部流す(Linux 6,365件・Mac 6,304件)。Macの確かめは2機種とも済んだ(2026-12-30)。Macの比較を何本に分けるかは`check_review_guard.py`の表`PART_SPLITS`で決める(Intelは`thin` 2本・`universal` 3本、Appleは1本ずつ)。数を変えるときは、`native.yml`の行も合わせる(違えば`check_workflow.py`が不合格にする)。Macの1本が1,920秒を超えたら、管理担当へ質問する。止まる条件を変えたら、`native/ci/review_guard_fixtures/r4v3_lines.json`の一覧も直す。値を伏せる処理を変えたら、`r4v3_mask.py`と固定の期待`r4v3_mask.json`も合わせる。
- R4M-1の`integrate-guard`の土台と`check`・`exclude`・`worktree`(旧`integrate-guard.py`)と、6コマンドの引数の解析と、機密指定の部品`secret_profiles`(旧`secret-profiles.py`の`--cwd`・`--ref`)は#605で開発用ソースへ実装済み。コマンドは製品の登録表にも配る実行物にも入っていない。版と`CHANGELOG.md`は変えていない。`merge`・`stage-resolved`・`commit`の本体は、R4M-2 #606で移した(次の項)。YAMLの深い入れ子の境目が旧版と1段違う所を、数え方の5か所(`s3d_profile/legacy_scanner.rs`の1ファイルだけ)で直した。このため、S3D(未配布)の動きも境目の1段で変わる。`loop-state`の動きは変わらない。認めた差と比較の前提の外は、全コマンドの決定と、R4Vと同じ決定と、管理担当の決定(2026-12-29)の範囲だけ。S3Dの部品が原因の差6件は#593で直り、ふつうの比べへ戻した(Macも、2機種の全件で合格)。契約と認めた差は [docs/design.md](docs/design.md#integrate-guardの土台とcheckexcludeworktreer4m-1)、APIは [native/README.md](native/README.md#integrate-guardの土台とcheckexcludeworktreer4m-1)、比較(`check_integrate_guard.py --fixture <integrate_guard_contractの絶対パス>`。本家CPython 3.10.11・PyYAML 6.0.3・root以外・`git`・GNUの`grep`・`bash` 4.0以上・Cコンパイラ `cc` が要る。比較器は、自分を動かしたPythonで旧版を動かす)と、手元だけで流す変異(`check_integrate_guard_mutations.py`)は [docs/testing.md](docs/testing.md#r4m-1の比較)にある。exampleの単体検査は`cargo test --locked -p dev-workflow-cli --example integrate_guard_contract -- --skip environment_guard:: --skip diff_snapshot:: --skip host_check:: --skip publish_guard::`で流す。比較は`build`・`verify-universal`に入れず、必須ジョブ`r4m`・`r4m-universal`(上限60分ずつ)で流す。Linuxは全件、Macは`--part mac`の一覧だけを流す(R4M-1の時は4,382件と1,876件。今の件数は次の項)。R4M-1の版のMacは、2機種とも1,876件のうち1,869件(認めた差の38件を含む)が合格し、不一致は0件だった。残りの7件は、OSがUTF-8でない名前を拒んだので未実施である。その後のMacの全件とMac共通の実行ファイルの結果は、次の項にある([R4M-1の実測と直した所](docs/testing.md#r4m-1のmac))。
- R4M-2の`integrate-guard`の`merge`・`stage-resolved`・`commit`とoriginの確かめは#606で開発用ソースへ実装済み。これで旧`integrate-guard.py`の6コマンドが、検査専用の入口で全部動く。コマンドは製品の登録表にも配る実行物にも入っていない。版と`CHANGELOG.md`は変えていない。認めた差の種類は、R4M-1と同じで、新しい種類は無い(件は19件と65件)。R4M-2で足した`I-cwd-*`の6件も、#593で直ったので、ふつうの比べへ戻した(Macも、2機種の全件で合格)。契約・途中で止まったときに残る状態・認めた差は [docs/design.md](docs/design.md#integrate-guardのmergestage-resolvedcommitr4m-2)、APIは [native/README.md](native/README.md#integrate-guardのmergestage-resolvedcommitr4m-2)、件数と変異は [docs/testing.md](docs/testing.md#r4m-2の比較)にある。比較器・必要な環境・CIのジョブと上限はR4M-1と同じ。比較器は1回の起動で、R4M-1とR4M-2の場面を全部流す(Linux 6,338件・Macの一覧2,028件)。変異は279件で、`--shard <i>/<n>`で組に分けて同時に流せる。R4M-2の版のMacは、2機種とも`--part mac`の2,020件のうち2,007件(認めた差の41件を含む)が合格し、不一致は0件だった。残りの13件は、OSがUTF-8でない名前を拒んだので未実施である。5本目の束の版では、CPUごとの実行ファイルで、Macの全件6,237件も2機種で流した。6,224件(認めた差の75件を含む)が合格し、不一致は0件、未実施は同じ13件だった(2026-12-31)。Mac共通の実行ファイル(`r4m-universal`)は、PR #625のCIで、`--part mac`の2,020件を2機種で流した。2,007件が合格し、不一致は0件、未実施は同じ13件である。Mac共通の実行ファイルでの全件は未実施である([実測](docs/testing.md#r4m-2の時間とmac))。止まる行を変えたら、`native/ci/integrate_guard_fixtures/lines.json`の一覧も直す。
- コマンドをまたいで重なる4種類の処理は、#615で、種類ごとに1か所へまとめた。範囲は、引数の解析(S2E・R4H・R4V・R4M)・子の起動(R4G・R4J・R4N)・機密指定の和集合(S3D・R4K・R4M・R4D-4)・フォルダの一覧(S2E・R4K・R4V)である。ほかは残した。動きと配布物は変えていない。使う側へコピーを戻すと、`native/ci/scripts/test_shared_parts.py`が不合格にする。部品を変えたら、`native/ci/shared_mutations.py`(48件。CIでは流さない)を手元で流す。部品と残した物は [docs/design.md](docs/design.md#コマンドをまたいで使う共通の部品615)、流し方は [docs/testing.md](docs/testing.md#共通の部品の変異615) にある。
- CIのジョブは、`build`を`build`・`quality`・`build-probe`の3つに分け、Macの検査を21のジョブ(`mac-intel-*`・`mac-apple-*`)にまとめた(#603。R4Mの3つは#605、`mac-intel-tools-4`は#626で足した)。上の項の「必須ジョブ」のMacの分は、まとめたジョブの手順で流れる(`s3d`・`r4v`の組と`r4d4`・`r4d5`・`d3-snapshot-universal`はまとめない)。`distribution`は検査を全部待つ。ジョブを足すときは、[手順](native/ci/README.md#ジョブを足す手順)に従う。
- 配布しないPRでは、Macの「旧版との比較」を、変えた部品の分だけ流す(#630)。配布のPR・mainへのpush・手での起動では全部を流す。Linuxはいつも全部を流す。決め方の表は`native/ci/mac_scope.json`で、`python3 -B native/ci/mac_scope.py check`がコードと照らす(`build.py test`でも流れる)。ファイルや比較を足したら、[表の行を直す](native/ci/README.md#表の行を直す)。`s3d`・`r4d4`・`r4d5`・`r4v`のMacの分は、`<名前>-mac`のジョブになった。決めた理由は [docs/design.md](docs/design.md#配布しない-pr-で流す-mac-の比較630)、効き目の計算は [docs/testing.md](docs/testing.md#配布しない-pr-で流す-mac-の比較の効き目630) にある。
  - 配布に使うtarは、`native-result`が成功した全部の回から取る。一部だけの回には、成果物`native-dist`が無い。
  - mainへのpushの全部の回が落ちたら、次の配布のPRを開く前に直す。
  - mainへのpushの`native.yml`の回は、次のPRのCIでMacが要れば止めてよい。止めた回と、まだ全部の回が済んでいない範囲を、親のIssue #400に書く([手順と記録の形](native/ci/README.md#main-の全部の回を止める))。
  - 配布のPRを開く前に、止めた回の範囲を求めて、PRの本文に書く。その範囲を全部の回で確かめてからmergeする([手順](native/ci/README.md#配布の-pr-の前に確かめる))。
- Intel MacのCIの比較の道具(Homebrewのbash・GNUの道具)は、`native.yml`の`mac-tools`のジョブが1回だけ用意し、`s3d`・`s3d-universal`・`r4c`・`r4c-universal`・`r4d3b`・`r4d4`・`r4d5`・`r4v`・`r4v-universal`・`r4m`・`r4m-universal`・`d3-guard-universal`・`d3-snapshot-universal`が同じrunの成果物から受け取る(#569)。道具を使うジョブを足すときは、[手順](native/ci/README.md#intel-mac-の比較の道具を-1-回だけ用意する569)に従う。
- Rust を開発する人は、`rustup`(Rust の版を入れて管理する道具)を用意し、`1.99.1` を入れる。導入の説明は [docs/testing.md](docs/testing.md#rust-の開発と検査段階-0a)。
- ビルド先は `CARGO_TARGET_DIR` でリポジトリの外へ指定する。`native/target/` は無視される設定でも、そこへ出力しない。既存テストのコピーと全体走査に生成物を混ぜないため。
- 下のコマンドはリポジトリ直下から実行する。後半は Linux x86_64 の実行ファイルを使う。ほかの機械の対象名は [docs/testing.md](docs/testing.md#4-種類の-ci-と成果物) にある。
- `check_resolve_task_dir.py` は Python 3.10 系と root 以外の通常利用者で実行する。別の Python の版や root での実行は失敗する。CI の比較用 Python は 3.10.11 に固定する。
- C0b/C0c/R4Sの `cargo test --locked` もPython3.10系と非rootを必須とする。R4Sは同じPythonへ `requirements-dev.txt` の依存を入れる。Cコンパイラ `cc` も要る(`platform` の単体検査が、R4Nの記録係 `native/ci/r4n_state_probe.c` などを組むため)。専用比較をLinux2種・Mac2種のCIで省略しない。件数と条件は [docs/testing.md](docs/testing.md#loop-state用の純粋部品の検査r4s) にある。
- R4Uの比較は、`--r4u-compare` を付けない `cargo test --locked` では流れない(`check_links` のテストは `R4U の比較は流していない: ` で始まる1行を出して終了0)。流すときは、`R4U_PYTHON` にCPythonの公式の3.10.11と同じ中身のPython(例: `uv python find 3.10.11` の出力)を渡し、`(cd native && cargo test --locked -p dev-workflow-cli --test check_links -- --r4u-compare)` を流す。Cコンパイラ `cc` と非rootも必須とする。渡さずに作業機のUbuntuの3.10.12で流すと失敗する(skipしない)。CIでは必須ジョブ `r4u` が流す(2026-11-12 12:59 の決定)。手順は [docs/testing.md](docs/testing.md#check_links-の比較r4u) にある。
- R4Qの比較は、`--r4q-compare` を付けない `cargo test --locked` では流れない(`r4q` のテストは `R4Q の比較は流していない: ` で始まる1行を出して終了0)。流すときは、`R4Q_PYTHON` に、本家のソース(`Python-3.10.11.tgz`)から作った3.10.11(pidfdがある)を、`TMPDIR` に、リポジトリの外の、自分だけが書けるフォルダ(CIは `RUNNER_TEMP`。無ければ比較器と自己検査は止まる)を渡し、`(cd native && cargo test --locked --target x86_64-unknown-linux-musl -p dev-workflow-cli --test r4q -- --r4q-compare)` を流す。Cコンパイラ `cc` と非rootも必須とする。uvの3.10.11(pidfdが無い)と作業機のUbuntuの3.10.12では失敗する(skipしない)。CIでは必須ジョブ `r4q` が流す(2026-11-12 12:59 の決定)。R4Qの部品(旧`check-process.py`と`loop-supervisor.py`のRust版)は#494で開発用ソースへ実装済み。未登録・未配布で、保証の範囲は旧版のまま(Linuxは同じ利用者の完全な隔離ではない。Linux以外はsetsidで群を抜けた子孫を保証しない)。契約は [docs/design.md](docs/design.md#r4q品質の実行の子の監督)、Pythonの作り方と比較の流し方と件数は [docs/testing.md](docs/testing.md#r4qの比較) にある。
- R4D-1の比較のテストには `#[ignore]` の印を付けた。そのため、通常の `cargo test --locked` では流れない(結果は `ignored`)。
  - 比較は、下のコマンドの塊の `-- --ignored --exact …` の行か `build.py r4d1` で流す。
  - CIは `r4d1` のジョブで流す。
  - reftableを作れるgit 2.45以上・Python3.10系・非rootが必須で、`requirements-dev.txt` の依存は要らない。
- R4D-2の比較のテストも `#[ignore]` の印を付けたので、通常の `cargo test --locked` では流れない。下のコマンドの塊の `diagnostic_runtime` の行か `build.py r4d2` で流し、CIは `r4d2` のジョブで流す。この比較のテストだけなら、Python3.10系・非rootが必須で、gitと `requirements-dev.txt` の依存は要らない(FIFOを作る `mkfifo` は使う)。R4Sを含む `cargo test --locked` 全体には、上のとおり `requirements-dev.txt` の依存が要る。

```bash
rustup toolchain install 1.99.1 --profile minimal --component rustfmt,clippy
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && cargo fmt --check && cargo clippy --all-targets --locked -- -D warnings && cargo test --locked)
(cd native && cargo test --locked -p dev-workflow-cli --test diagnostic_reftable -- --ignored --exact rust_matches_the_legacy_reftable_reader_on_every_input)
(cd native && cargo test --locked -p dev-workflow-cli --test diagnostic_state -- --ignored --exact rust_matches_the_legacy_state_and_ref_checks_on_every_input)
(cd native && cargo test --locked -p dev-workflow-cli --test diagnostic_runtime -- --ignored --exact rust_matches_the_legacy_runtime_parts_on_every_input)
python3 -B native/ci/check_workflow.py
python3 -B native/ci/mac_scope.py check
python3 -B native/ci/build.py test
python3 -B -m unittest discover -s scripts -p 'test_task_directory.py'
python3 -B -m unittest discover -s scripts -p 'test_native_distribution.py'
python3 -B -m unittest discover -s scripts -p 'test_support_native.py'

# Linux x86_64 で、今回のソースから作った実行ファイルを検査する
rustup target add --toolchain 1.99.1 x86_64-unknown-linux-musl
(cd native && cargo build --release --locked --target x86_64-unknown-linux-musl)
DEV_WORKFLOW_TEST_NATIVE_BINARY="$CARGO_TARGET_DIR/x86_64-unknown-linux-musl/release/dev-workflow" \
  python3 -B native/ci/check_probe.py
DEV_WORKFLOW_TEST_NATIVE_BINARY="$CARGO_TARGET_DIR/x86_64-unknown-linux-musl/release/dev-workflow" \
  python3 -B native/ci/check_resolve_task_dir.py
python3 -B native/ci/source_input_hash.py --root .
```

- Rust の書式・clippy(よくある誤りの検査)・テストは、4 種類の CI でもすべて必須。Linux 2 本と署名後の Mac 1 本は、別々の空の出力先から 2 回作り、バイト列が同じかを確かめる(#516 から、Mac の CPU ごとの 2 本も確かめる)。
- `DEV_WORKFLOW_TEST_NATIVE_BINARY` はテスト専用。未設定・空文字・不在・実行不能なら失敗にする。配布済みの実行ファイルへ切り替えない。
- `check_resolve_task_dir.py` は、4 種類の各ビルドの 2 本と、署名後の Mac の両 CPU で実行する。権限と非 UTF-8 出力による旧版との差、ファイルの無変更の検査は [docs/testing.md](docs/testing.md#タスク保存先の比較段階-1a) に従う。
- `scripts/run-all.py` は新しい `scripts/test_*.py` も集める。Cargo と `native/ci/` の検査は別に流す。`run-all-container.sh` へ Cargo や外部ビルドの指定は追加しない。
- 検査後は、自分が作った外部の出力先だけを片付ける。差分テストの補助とビルド情報の説明は [docs/testing.md](docs/testing.md) にある。

## PR から merge までの順序

PR を開く前に、merge する状態(main を取り込み、要るときは版を上げた状態)で全回帰テストを流し、結果を PR の本文に書く。次の順に進める。

- 版を上げ、`CHANGELOG.md` に節を足すのは、配るプラグイン(`plugins/` の下・`.claude-plugin/marketplace.json`・プラグインを使わない導入の `setup.sh`)を変えた PR だけ。変えない PR は、版も `CHANGELOG.md` も変えない(例: #344・#355・#363・#369)。
- Rust 移行の段階 0a(#442)と 1a(#448)は開発用ソースの変更なので、版と `CHANGELOG.md` は変えなかった。段階 0b(#443)と 1b(#450)は配る物を変えるため、main 取り込み後の v4 の次のマイナーへ上げる。2026-11-08 の決定と出典は [docs/design.md](docs/design.md#rust-移行の実装と配布2026-11-08-決定)。
- この 2 つの節で実行する git のコマンドには、すべて Git の共通の安全用のオプション([base-commit.md](plugins/dev-workflow/skills/do-task/references/base-commit.md)。`publish-guard.py` の `SAFE_GIT_PREFIX` と同じ並び)を付ける。下の `git <安全用のオプション> …` は、その意味。確かめのコマンドの中では、関数 `g` が付ける。
- review-guard の状態の記録を取らずに作った PR(ship-task も do-task も使わずに作った PR。例: #339・#342・#363・#369)では、review-guard の手順(1 の `pr-evidence`・「PR の前の手順」の 2 の `start` から `pr-evidence` まで・順序の 4 と 6 の `verify --mode commit` と `pr-evidence`)を行わない。状態の記録を失った PR には当てない(人に知らせる)。
  - `<レビュー済み SHA>`(1 回目)と記録の確かめの `first` には、取り込む前の作業ブランチの先頭を渡す。
  - 版の変更(配るものを変えた PR)と、要るときの作業の差分の全体(衝突したときと、「PR の前の手順」の 1 が `違う:` のとき)は、ふつうのレビューに通す。ふつうのレビューは、`diff-snapshot.sh` の `--base HEAD` と `--base origin/main` のスナップショットをレビュアーに渡し、全員の判定を APPROVED にすること。`diff-snapshot.sh` は、「PR の前の手順」の 2 と同じく、main の版を取り出して流す。スナップショットには、profile(プロジェクトの設定ファイル。`.claude/project-profile.yml`)の `secret_paths`(無ければ既定の `.env`・`.env.*`・`.dev.vars`)を `--exclude-glob` で 1 つずつ渡す([diff-snapshot-call.md](plugins/dev-workflow/skills/do-task/references/diff-snapshot-call.md) のとおり)。
  - 本文の review/commit 照合の欄には「状態の記録なし」と書き、並べてレビュアーのモデルの名前と版と判定を書く。レビューのために作った commit(版を上げる commit など)は、PR の前の commit として記録の確かめの `ps` に入れる。

1. 実装の commit と文書の commit まで済ませる。
   - 配るプラグインを変えた PR は、`CHANGELOG.md` の項目を `## (次の版)` の見出しの下に書く。版の数字は、まだ決めない。
   - 最後にレビューを通した commit の SHA(コミットのハッシュ値)を、レビュー済み SHA(1 回目)として控える。ふつうは文書の commit。文書の変更が無く、文書の commit を作らなかったときは、実装の commit。
   - 文書の commit を作ったときは、main を取り込む前に、その状態の記録で `review-guard.py` の `verify --mode commit` と `pr-evidence` を行い、標準出力を PR の本文の下書きに入れる。実装の分は、実装の commit の直後に取ったものを使う。
   - 取り込んだ後は、HEAD の親と中身が変わるので、文書の状態の記録では `verify --mode commit` も `pr-evidence` も一致しない。
   - 控えた値(状態の記録のハッシュ値など)を失ったら、`pr-evidence` を作り直さない。検証のやり直しが要ると、人に知らせる。
2. main を取り込む。
   - `git <安全用のオプション> fetch origin main` の後、`git <安全用のオプション> merge-base --is-ancestor origin/main HEAD` が終了コード 0 なら、取り込む物は無い。3 へ進む。
   - そうでなければ、`git <安全用のオプション> merge --no-ff -m 'Merge main into <ブランチ> (#<番号>)' origin/main` で取り込む。
   - 衝突したら、衝突したファイルの名前を控えてから(`git <安全用のオプション> diff --name-only --diff-filter=U`)、すべて解いて取り込む。
   - `CHANGELOG.md` の先頭の衝突は、自分の節を、main の最新の版の節の上に置いて解く。main の節は変えない。
   - 版の 2 つのファイルの `"version"` の行の衝突は、main の側の値を取って解く。前の回に版を付けた後に、main が別の版へ進んだときに起きる(例: #356 の 2 回目の取り込み)。版は「PR の前の手順」の 2 で付け直す。
   - 衝突しなかったときは、git が作った取り込みの commit に手を加えない。
   - 衝突を解いた所は、レビューを通っていない。だから、衝突したときは、「PR の前の手順」の 2 で、作業の差分の全体をレビューし直す。
3. 「PR の前の手順」の節を行う(取り込みの確かめ・版を上げてレビューに通す・版の確かめ・全回帰テスト・PR の本文の欄)。
4. PR を開く。
   - `publish-guard.py` の `--sha` には、全回帰テストを流した commit(作業ブランチの先頭)の SHA を渡す。ふつうは、「PR の前の手順」の 2 で作る PR の前の commit(版を上げるか、作業の差分の全体をレビューし直して、レビューに通した commit)。
   - ship-task の Phase 4.5 を行った回(状態の記録〈`integration.md` の手順 6〉がある回)は、送る直前の照合を、P があってもなくても `integration.md` §7 のとおりに行う。古い記録の `verify --mode commit` と `pr-evidence` はしない。
     - `merged` の M があれば、`integrate-guard.py check`(`--sha=<M> --reviewed-sha=<D> --base-sha=<B> --exclude-ere=<今の列>`)が終了コード 0。
     - P があれば、手順 6 の記録で `verify --mode commit`。
     - P が無ければ、`integrate-guard.py worktree` と、その記録の `verify --mode pre-stage`。
   - Phase 4.5 を行わなかった回は、次のとおり。
     - [Issue 方式の契約](plugins/dev-workflow/skills/do-task/references/github-issue.md) §6 の、送る直前の `verify --mode commit` と `pr-evidence`(最後の commit の状態の記録で行う)は、PR の前の commit の状態の記録で行う。
     - PR の前の commit が無いとき(「PR の前の手順」の 2 を行わなかった回)は、先頭で分ける。
       - 先頭がレビュー済み SHA(1 回目)なら、その状態の記録で `verify --mode commit` と `pr-evidence` を行う。
       - 先頭が取り込みの commit なら、照合は通らない。「PR の前の手順」の 1 の `同じ:` の行と、その先頭を `last` に渡して合格した記録の確かめ ④ の行で代え、本文の「レビュー差分の外で PR に入る commit」の欄に書く。
   - 先頭でない commit の SHA を渡すと、ブランチの先頭と一致しないので、送る前に止まる。
   - PR の本文は、ship-task の Phase 5 の 3 の欄に、「PR の前の手順」の 5 の欄を足して作る。
   - Issue 方式の公開の前の確かめ(Issue 本文を取り直して R と比べることと、`origin-repo.py` の `repo` と Issue の `repo` が同じかの確かめ)は、Issue 方式の契約 §6 のとおり行う。
5. merge の直前に `git <安全用のオプション> fetch origin main` をして、次を全部確かめる。
   - PR の元の SHA(`gh pr view <番号> -R <リポジトリ> --json headRefOid -q .headRefOid`)が、全回帰テストを流した commit(記録の確かめ ④ の `last`)と同じ。
   - `git <安全用のオプション> merge-base --is-ancestor origin/main <その SHA>` が終了コード 0(PR を開いた後に、main が進んでいない)。
   - あわせて、CI の次の 3 つを確かめる。1 つでも違えば merge しない(詳しくは [必須の印](native/ci/README.md#必須の印-native-result))。
     - `native.yml` の `native-result` の結果が、ちょうど `success` である。`skipped`・`neutral`・`cancelled` や、ジョブが見つからないときは merge しない。
     - `dist-check.yml` の全部のジョブが成功している。
     - `policy` の要約の「比べた main の SHA」が、今の `origin/main` と同じである。または、要約が「全部」である。違えば、run の全部のジョブを流し直す(失敗したジョブだけの流し直しでは、計画は変わらない)。
   - 選ぶ仕組み(`native/ci/mac_scope*`。表 `mac_scope.json` の行だけの変更を除く)を変えた PR は、要約が「全部」であることも確かめる。
   - 上の確かめが全部成り立てば、merge は `gh pr merge <番号> -R <リポジトリ> --merge --match-head-commit <全回帰テストを流した commit の SHA>` で行う。
6. 5 のどれかが成り立たなければ、merge しない。外れた物で、戻る所を分ける。両方が外れたときは、1 つ目に従う。
   - PR の元の SHA が違うか、main が進んでいれば、2 と 3 をやり直し、送り(push)、PR の本文を直してから、5 に戻る。
     - 送る前に、「PR の前の手順」の 5 の記録の確かめ ④ を流し直し、4 と同じ確かめをする: Issue 方式の契約 §6 の確かめ(Issue 本文を取り直して R と比べる・`origin-repo.py` の `repo` と Issue の `repo` が同じか)と、最後の commit の照合(この回に PR の前の commit を作ったら、その状態の記録で `verify --mode commit` と `pr-evidence` をやり直す。作らなかったら、4 の分かれ道のとおりに代える)。
     - 送るのは `python3 -B plugins/dev-workflow/skills/ship-task/scripts/publish-guard.py --dir <ルート> --sha <全回帰テストを流した commit の SHA> --branch <ブランチ> --config-digest <控える値> --push-only --push-url-digest <origin-repo.py の push_url_sha256>`。`<控える値>` は、`git-config-digest.py --dir <ルート>` の出力。
     - 出力が `PUSH_ONLY` で終了コード 0 なら、送った SHA と、送った先のブランチの SHA が一致している(`publish-guard.py` が、SHA を指定して送り、送った後に確かめる)。
     - 書き直すのは「全回帰テスト(merge する状態)」と「レビュー差分の外で PR に入る commit」の 2 つの欄。「review/commit 照合(PR の前の変更)」の欄は、回ごとに足す。ほかの欄は変えない。
     - 直した本文は、`gh pr edit <番号> -R <リポジトリ> --body-file -` に標準入力で渡す。
   - CI の確かめだけが外れたときは、2 と 3 をやり直さない。
     - 「比べた main の SHA」だけが古ければ、run の全部のジョブを流し直し、5 に戻る。
     - `native-result` か `dist-check.yml` のジョブが `success` でなければ(止められた・見つからないときも)、理由を調べる。機械の都合なら流し直し、5 に戻る。変更が理由なら、直して 1 からやり直す。
     - 選ぶ仕組みを変えたのに要約が「全部」でなければ、仕組みが壊れている。流し直しでは直らない。理由を調べて直し、1 からやり直す。

- 2 つの PR を並べて進めるときは、版を上げる PR どうしは、どちらも main の版の次の版を付けて PR を開く。先に merge した PR が、その版を使う。後の PR は、5 で main が進んだと分かるので、6 で版を付け直す(例: #360 が 4.43.4 を使い、#361 は 4.43.5 になった)。
- ship-task で進めるときは、その版の ship-task が、PR の前に main を取り込む工程(Phase 4.5)を持つかで分ける。
  - 持つ版は、`--no-pr` を付けずに走らせる。ship-task は、取り込み・衝突の解決とレビューし直し・「PR の前の手順」の 1〜3 を行い、全回帰テスト(人が行う手順)の前で、PR を開かずに止まる。止まった後に、報告の値(公開する SHA・PR の本文の下書きのパス・保持した `pr-evidence`)を確かめ、「PR の前の手順」の 4・5 と、この節の 4 から後を手で行う。
  - 持たない版は、`--no-pr` を付けて走らせる。止まった後に、1 の `pr-evidence` と、2 から後を、この節のとおり手で行う。

## PR の前の手順

main を取り込んだ後、PR を開く前に行う(順序は「PR から merge までの順序」の節)。PR を開いた後に main が進み、取り込み直したときも、同じことを行う。
- 従うのは、取り込んだ後の作業ツリーにあるこの節(main がこの節を変えていたら、変えた後の決まり)。
- 3 つの確かめのコマンドは、最初の git の呼び出しより前に `GIT_NO_LAZY_FETCH=1` を設定する。欠けた git の物を自動で取りに行く構成(promisor)で、`remote.<名>.uploadpack` のコマンドが動かないようにするため。この変数は git 2.45 以上で効く([base-commit.md](plugins/dev-workflow/skills/do-task/references/base-commit.md))。
  - 最初の git の呼び出しで、promisor の構成が無いことを、git の物を読まずに設定で確かめる(2.45 より古い git でも、物を読む前に止めるため)。あれば `不合格 ⓪:`。
  - 次に、取り込み先の main(`origin/main`)の版の `diff-snapshot.sh` を一時フォルダに取り出し、`diff-snapshot.sh --cwd . --precheck` を流す。止まるか、出力があれば `不合格 ⓪:`。
  - 作業ツリーの `diff-snapshot.sh` は、そのまま流さない。まだ確かめていない commit(`reviewed`・`checked`・`first`)のものも流さない。取り込みの後の作業ツリーと、取り込みの commit は、まだ確かめていない中身なので(取り込みや衝突の解き方で書き換わりうる)。merge 済みの main の版は、レビューと全回帰テストを通っている。

### 1. 取り込みを確かめる

次のコマンドを、作業ブランチを取り出したリポジトリの直下で流す。`<レビュー済み SHA>` は次のとおり。
- 1 回目は、レビュー済み SHA(1 回目)。ふつうは文書の commit。文書の commit が無ければ実装の commit。状態の記録を取らずに作った PR は、取り込む前の作業ブランチの先頭。
- やり直しでは、前の回に 2 で作った commit。前の回に 2 を行わなかったときは、前の回のレビュー済み SHA をそのまま使う(取り込みの commit は親が 2 つなので、⓪ で止まる)。

```bash
reviewed=<レビュー済み SHA> bash -s <<'EOF'
set -o pipefail
fail() { echo "不合格 $1"; exit 1; }
g() { git --no-pager --no-replace-objects -c core.quotePath=false -c core.fsmonitor= -c core.hooksPath=/dev/null -c core.ignoreCase=false -c core.splitIndex=false -c core.ignoreStat=false -c commit.gpgSign=false -c push.gpgSign=false -c filter.lfs.smudge= -c filter.lfs.clean= -c filter.lfs.process= -c filter.lfs.required=false "$@"; }
t=$(mktemp -d) || fail "⓪: 一時フォルダを作れない"
trap 'rm -rf "$t"' EXIT
export GIT_NO_LAZY_FETCH=1
rc=0; g config --get-regexp '^(extensions\.partialclone|remote\..*\.promisor)$' > "$t/promisor" || rc=$?
[ "$rc" = 1 ] || fail "⓪: 欠けた物を自動で取りに行く構成(promisor)があるか、git の設定を読めない"
main=$(g rev-parse --verify origin/main) || fail "⓪: origin/main が無い"
sd=plugins/dev-workflow/skills/do-task/scripts
g cat-file blob "$main:$sd/diff-snapshot.sh" > "$t/ds.sh" || fail "⓪: main の diff-snapshot.sh を取れない"
bash "$t/ds.sh" --cwd . --precheck > "$t/pre" || fail "⓪: diff-snapshot.sh --precheck が止めた(上の出力を読む)"
[ ! -s "$t/pre" ] || fail "⓪: diff-snapshot.sh --precheck が、承認の要る構成を見つけた"
take() { local name=$1; shift; "$@" > "$t/$name" || fail "⓪: 比べる中身を取れない($name)"; }
reviewed=$(g rev-parse --verify "$reviewed^{commit}") || fail "⓪: レビュー済み SHA が commit でない"
head=$(g rev-parse --verify HEAD) || fail "⓪: HEAD が無い"
base=$(g merge-base "$reviewed" "$main") || fail "⓪: レビュー済み SHA と main の共通の祖先が無い"
v=(plugins/dev-workflow/.claude-plugin/plugin.json .claude-plugin/marketplace.json)
x=(":(exclude)${v[0]}" ":(exclude)${v[1]}" ":(exclude)CHANGELOG.md")
work() { g diff --text --no-ext-diff --no-textconv --no-color --no-renames -U3 "$1" "$2" -- . "${x[@]}" | sed -E '/^index /d; s/^@@.*/@@/'; }
nov() { g show "$1:$2" | sed -E '/^[[:space:]]*"version": "[0-9]+\.[0-9]+\.[0-9]+",?$/d'; }
kind() { g ls-tree "$1" -- "$2" | cut -f1 | cut -d' ' -f1-2; }
udiff() { diff -u "$1" "$2" | sed -E '1,2d; s/^@@.*/@@/'; local s=("${PIPESTATUS[@]}"); [ "${s[0]}" -le 1 ] && [ "${s[1]}" = 0 ]; }
shift_of() { if [ "$(cat "$t/$1")" = "$(cat "$t/$2")" ]; then echo same; else echo "$(cat "$t/$1") -> $(cat "$t/$2")"; fi; }
[ "$(g rev-list --parents -n 1 "$reviewed" | wc -w)" = 2 ] || fail "⓪: レビュー済み SHA が、親が 1 つの commit でない"
g merge-base --is-ancestor "$reviewed" "$head" && g merge-base --is-ancestor "$main" "$head" \
  || fail "⓪: 作業ブランチの先頭が、レビュー済み SHA か main を含まない"
g cat-file blob "$main:$sd/secret-profiles.py" > "$t/sp.py" || fail "⓪: main の secret-profiles.py を取れない"
g rev-list --first-parent --parents "$head" "^$main" > "$t/chain" || fail "⓪: 作業ブランチの commit の一覧を取れない"
r=(--ref "$base" --ref "$reviewed" --ref "$main" --ref "$head")
for c in $(cat "$t/chain"); do r+=(--ref "$c"); done
python3 -B "$t/sp.py" --cwd . "${r[@]}" > "$t/sp" || fail "⓪: 機密のパスの集合を作れない"
a=(); while IFS= read -r -d '' p; do a+=(--exclude-glob "$p"); done < "$t/sp"
bash "$t/ds.sh" --print-exclude-ere "${a[@]}" > "$t/ere" || fail "⓪: 機密のパスの正規表現を作れない"
echo "機密の除外: $(cat "$t/ere")"
take p1 g diff --name-only -z --no-renames "$base" "$reviewed"; take p2 g diff --name-only -z --no-renames "$main" "$head"
rc=0; cat "$t/p1" "$t/p2" | LC_ALL=C grep -Eiz -- "$(cat "$t/ere")" > "$t/hit" || rc=$?
[ "$rc" = 1 ] || { tr '\n\0' '?\n' < "$t/hit"; fail "⓪: 機密のパス(上の行)に変更がある。中身を読まずに止めた"; }
take w1 work "$base" "$reviewed"; take w2 work "$main" "$head"
vl() { g show "$1:$2" | sed -n -E '/^[[:space:]]*"version": "[0-9]+\.[0-9]+\.[0-9]+",?$/p'; }
vbad=
for i in 0 1; do
  for c in base reviewed main head; do take "n_${c}_$i" nov "${!c}" "${v[$i]}"; take "k_${c}_$i" kind "${!c}" "${v[$i]}"; take "vl_${c}_$i" vl "${!c}" "${v[$i]}"; done
  if cmp -s "$t/vl_main_$i" "$t/vl_base_$i"; then from=reviewed; else from=main; fi
  cmp -s "$t/vl_head_$i" "$t/vl_${from}_$i" || vbad=yes
  take "m1_$i" udiff "$t/n_base_$i" "$t/n_reviewed_$i"; take "m2_$i" udiff "$t/n_main_$i" "$t/n_head_$i"
  shift_of "k_base_$i" "k_reviewed_$i" > "$t/s1_$i"; shift_of "k_main_$i" "k_head_$i" > "$t/s2_$i"
done
for c in base reviewed main head; do take "c_$c" g show "${!c}:CHANGELOG.md"; take "kc_$c" kind "${!c}" CHANGELOG.md; done
shift_of kc_base kc_reviewed > "$t/s1_c"; shift_of kc_main kc_head > "$t/s2_c"
top() { awk '/^## /{n++} n == 1' "$t/c_$1" | sed -E 's/^## v[0-9]+\.[0-9]+\.[0-9]+$/## (次の版)/'; }
rest() { awk '/^## /{n++} n != 1' "$t/c_$1"; }
same() { cmp -s "$t/$1" "$t/$2"; }
hbad=
if ! same c_base c_reviewed && same vl_main_0 vl_base_0 && same vl_main_1 vl_base_1; then
  [ "$(grep -m 1 '^## ' "$t/c_reviewed")" = "$(grep -m 1 '^## ' "$t/c_head")" ] || hbad=yes
fi
if same c_base c_reviewed; then
  log() { same c_main c_head; }
else
  take top_r top reviewed; take top_h top head; take rest_r rest reviewed; take rest_h rest head
  log() { same top_r top_h && same rest_r c_base && same rest_h c_main; }
fi
if same w1 w2 && same m1_0 m2_0 && same m1_1 m2_1 && same s1_0 s2_0 && same s1_1 s2_1 && same s1_c s2_c && [ -z "$vbad" ] && [ -z "$hbad" ] && log; then
  echo "同じ: 取り込みの後も、レビューした作業の差分は同じ(レビュー済み $reviewed・先頭 $head・main $main)"
else
  [ -z "$vbad" ] || echo "取り込みの commit の版の行が、main の値ともレビュー済み SHA の値とも合わない(取り込みに版の変更が入った)"
  [ -z "$hbad" ] || echo "main は版を変えていないのに、取り込みの commit で自分の節の見出しが変わった"
  diff "$t/w1" "$t/w2"
  echo "違う: 取り込みで、レビューした作業の差分が変わった。2 で作業の差分の全体をレビューし直す(レビュー済み $reviewed・先頭 $head・main $main)"
  exit 2
fi
EOF
```

- ⓪ レビュー済み SHA が親の 1 つの commit で、作業ブランチの先頭が、レビュー済み SHA と main を含む。違えば、最後の行が `不合格 ⓪:` で、終了コードが 1。PR を開かず、人に知らせる(最後の行が、下の続け方の 2 つの行のどちらかと全体で同じときを除く)。
- ① レビューした作業の差分(main から分かれた所からレビュー済み SHA まで)と、PR が main に足す作業の差分が同じか。同じなら最後の行が `同じ:` で終了コードが 0、違えば `違う:` で終了コードが 2。最後の行に、比べたレビュー済み SHA と先頭と main の SHA を出す。
  - 作業の差分は、変わった行と、前後 3 行の文脈を比べる。`@@` の行は `@@` だけにして、行番号と関数の見出しは比べない。main が上の行を変えて行番号がずれても「同じ」になり、行が別の所へ動けば「違う」になる。`--text` を付けて、2 進のファイルも中身で比べる。
  - git の設定(テキストへの変換・外部の diff・色・`diff.context`・名前の変更の検出)で結果が変わらないように、`--no-ext-diff --no-textconv --no-color --no-renames -U3` を付ける。
  - 版の 2 つのファイルは、`"version"` の行を消してから比べる(版の行は回ごとに変わるため。作業が `"description"` などを変えたときは、その行を比べる)。
  - 版の 3 行は、main が(main から分かれた所から)版を変えていれば main の値と、変えていなければレビュー済み SHA の値と同じかも見る。取り込みの commit に版の変更を混ぜると、「違う」になる。
  - main が版を変えていないときは、自分の節の見出しも、レビュー済み SHA と同じかを見る(見出しの版を読み替えない)。取り込みの commit で見出しだけを次の版にしても、「違う」になる。
  - 版の 2 つのファイルと `CHANGELOG.md` は、ファイルの種類と実行権限も、中身とは別に比べる(作業での変わり方と、PR での変わり方が同じか)。
  - 比べる中身は、一時フォルダに取ってから比べる(`set -o pipefail`)。git が失敗して中身を取れなければ、空どうしを比べずに `不合格 ⓪:` で止まる。
  - 機密のパスは、中身を取る前に除く。集合は、レビューに渡すスナップショットと同じ(既定の `.env`・`.env.*`・`.dev.vars` と、`.claude/project-profile.yml` の `secret_paths`。作業ツリーと、main から分かれた所・レビュー済み SHA・main・先頭と、先頭から first-parent でたどる commit のうち main に無いもの〈レビュー済み SHA の後の取り込みを含む〉と、その親すべて〈作業ブランチが main から分かれた所と、過去に取り込んだ main〉の profile の和集合)。やり直しの回も、前の回までの指定が集合から消えない(人が控える物は無い)。main の版から取り出した `secret-profiles.py` と `diff-snapshot.sh --print-exclude-ere` で作る。作業の差分か PR の差分で、このパスのどれかが変わっていれば、中身を読まずにパスだけを並べて `不合格 ⓪:` で止まる。使った正規表現は `機密の除外: ` の行に出す(2 のレビュー入力で使う)。
  - `CHANGELOG.md` は、差分では比べない(先頭の節の見出しが、回ごとに変わるため)。
  - レビュー済み SHA が `CHANGELOG.md` に節を足したときは、自分の節(最初の `## ` の節。見出しの版は `(次の版)` と見なす)がレビューしたときと同じで、ほかの所が取り込んだ main と同じことを確かめる。足していないとき(配るプラグインを変えない PR)は、`CHANGELOG.md` の全体が main と同じことを確かめる。
- 取り込みで衝突したか、① が「違う」なら、2 のレビューに、作業の差分の全体を足す(レビューし直す)。
- 最後の行が `不合格 ⓪: 機密のパス(上の行)に変更がある。中身を読まずに止めた` のときは、① の代わりに、2 で作業の差分の全体をレビューし直す(スナップショットは、機密のファイルをパスだけで出す)。3 の `<1 で確かめた先頭の SHA>` には、取り込みの commit(取り込まなかったときは、レビュー済み SHA の commit。つまり作業ブランチの先頭)を渡す。2 のレビュー入力では、1 の出力の `機密の除外: ` の行の正規表現も除く(2 の機密の除外の行)。最後の行が `不合格 ⓪: 機密のパスの集合を作れない`(作業ブランチの途中の commit の profile が読めない)ときも同じく進める。そのときは `機密の除外: ` の行が無いので、2 で取り出す main の skill 一式の `secret-profiles.py --cwd . --ref …` を、1 と同じ ref の組(`git <安全用のオプション> rev-list --first-parent --parents HEAD ^origin/main` が出す SHA・`origin/main`・`HEAD`・レビュー済み SHA・main から分かれた所)から読めない commit を外して流し、出た要素と、人が読んだその commit の `secret_paths` と、既定の `.env`・`.env.*`・`.dev.vars` を、1 つずつ `--exclude-glob` にして `diff-snapshot.sh --print-exclude-ere` に渡した正規表現を使う。ほかの `不合格 ⓪:`(`不合格 ⓪: 機密のパスの正規表現を作れない` を含む)は、PR を開かず、人に知らせる。
- 最後の行の「先頭」の SHA を、3 で使うので控える。
- レビュー済み SHA に、レビューを通っていない commit を渡しても、この確かめは見分けない。それは 5 の記録の確かめ ④ が止める。

### 2. 版を上げて、レビューに通す

版を上げる変更(と、1 で決めたときは作業の差分の全体)を、文書と同じ手順でレビューに通す。

- 配るプラグインを変えた PR は、版を上げる。変えない PR は、版を変えない(取り込みで衝突したか、1 の ① が「違う」ときだけ、作業の差分の全体をレビューし直す)。
- 版を変える前に、新しい `start` を取る。HEAD は、取り込みの commit(取り込まなかったときは、レビュー済み SHA の commit)。
  - Issue 方式は、[Issue 方式の契約](plugins/dev-workflow/skills/do-task/references/github-issue.md) §6(review/commit の全入口)のとおり、Issue 本文を取り直して R と比べてから、外部の本文として渡す。
  - review-protocol.md の「最終 doc の `start` HEAD は検証済み実装 HEAD でなければならない」は、この 2 では、取り込みの commit(取り込まなかったときは、レビュー済み SHA の commit)と読む。取り込みの commit は、1 の確かめと、要るときのレビューし直しで、レビューに結び付ける。
- 版は、取り込んだ main の版の次にする。刻みは `docs/design.md` §8 に従う(後方互換な機能追加はマイナー、内部の移行・修正はパッチ)。
- 変える所は 4 か所: `plugins/dev-workflow/.claude-plugin/plugin.json` の `"version"`(1 か所)・`.claude-plugin/marketplace.json` の `"version"`(2 か所)・`CHANGELOG.md` の自分の節の見出し(`## (次の版)` か、前の回に付けた `## v<版>` を、`## v<版>` にする)。
- 作業ブランチの版が、もう main の版の次なら、版は変えない(main が版を上げずに進んだとき)。版の行がレビュー済み SHA の値と同じかは、1 の ① が確かめる。取り込みの commit だけが版を変えていれば ① が「違う」になるので、2 で、その版の変更を含む作業の差分の全体をレビューし直し、PR の前の commit を作る。
- 順序は、`take --phase doc` → レビューに渡すファイルを作る → `seal` → `verify --mode pre-stage` → レビュー → `run-checks` → `attest` → ステージ → `verify --mode stage` → commit → `verify --mode commit` → `pr-evidence`。引数と細かい順序の正本は、[review-protocol.md](plugins/dev-workflow/skills/do-task/references/review-protocol.md) の「文書、保留、公開」の節。
  - レビューに渡すファイルは、既存の diff スナップショットの手順([diff-snapshot-call.md](plugins/dev-workflow/skills/do-task/references/diff-snapshot-call.md))で作る。`git diff` は、追跡していない新しいファイルを出さず、機密の除外もしないので使わない。
  - 2 で流すスクリプトは、作業ツリーのものを流さず、取り込み先の main の版を一時フォルダに取り出して流す(1 と同じ理由)。`review-guard.py` は、隣の `diff-snapshot.sh`・`check-process.py` と create-task の `task-digest.py` も読むので、skill の一式を取り出す。先に `export GIT_NO_LAZY_FETCH=1` を実行し、`git <安全用のオプション> config --get-regexp '^(extensions\.partialclone|remote\..*\.promisor)$'` が何も出さずに終了コード 1 で終わることを確かめてから、`d=$(mktemp -d) && git <安全用のオプション> archive origin/main plugins/dev-workflow/skills | tar -x -C "$d"` で取り出す。
  - `start` から `pr-evidence` までの `review-guard.py` は、`python3 -B "$d/plugins/dev-workflow/skills/ship-task/scripts/review-guard.py"` で流す。順序の節の 4 と 6 で、取り込んだ後に流す `review-guard.py` も同じ。
  - 版の変更: `bash "$d/plugins/dev-workflow/skills/do-task/scripts/diff-snapshot.sh" --cwd . --base HEAD --out .claude/reviews/<名>-pr-before.md --exclude <take と同じ ERE>`。
  - 1 で決めたときは、作業の差分の全体: 同じコマンドの `--base origin/main` で、`--out .claude/reviews/<名>-whole.md`。
  - 機密の除外: 2 の `review-guard.py` のすべての入口に、1 の出力の `機密の除外: ` の行の正規表現を、もう 1 つの `--exclude-ere` として足す。両方のスナップショットにも `--exclude '<その正規表現>'` を足す。1 と同じ ref(作業ブランチの commit と、その親〈分かれた所と過去に取り込んだ main〉を含む)の profile から作った集合なので、共通の祖先の設定にだけ残る機密の指定も、やり直しの回で外れない。
  - `run-checks` の計画には、`python3 -B scripts/validate.py` と、ホストのプラグイン検証(「検証」の節の最後の段落)を入れる。この 2 つだけなので、上限は既定の 600 秒で足りる。
- レビュアーが全員 APPROVED なら、変えたファイルを `git <安全用のオプション> add` でステージし、`verify --mode stage` を通して、`git <安全用のオプション> commit` で 1 つの commit にする。メッセージは `chore: 版を <版> にする (#<番号>)`。この commit を、PR の前の commit と呼ぶ。
- 版を変えず、作業の差分の全体だけをレビューし直したときは、`git <安全用のオプション> commit --allow-empty -m 'chore: 取り込みの後の作業の差分をレビューし直す (#<番号>)'` にする。review/commit 照合を、この commit に結び付けるため。
- 版を変えず、レビューし直すことも要らないときは、2 を行わない。
- commit の後に `verify --mode commit` と `pr-evidence` を行い、標準出力を、見出し `## review/commit 照合(PR の前の変更・<回> 回目)` の欄に入れる。

### 3. 版を確かめる

次のコマンドを、2 の後に(2 を行わなかったときは 1 の後に)、リポジトリの直下で流す。`<1 で確かめた先頭の SHA>` は、1 の最後の行の「先頭」の SHA(取り込んだときは取り込みの commit、取り込まなかったときはレビュー済み SHA)。最後の行が `合格:` で始まり、終了コードが 0 なら合格。

```bash
checked=<1 で確かめた先頭の SHA> bash -s <<'EOF'
set -o pipefail
fail() { echo "不合格 $1"; exit 1; }
g() { git --no-pager --no-replace-objects -c core.quotePath=false -c core.fsmonitor= -c core.hooksPath=/dev/null -c core.ignoreCase=false -c core.splitIndex=false -c core.ignoreStat=false -c commit.gpgSign=false -c push.gpgSign=false -c filter.lfs.smudge= -c filter.lfs.clean= -c filter.lfs.process= -c filter.lfs.required=false "$@"; }
t=$(mktemp -d) || fail "⓪: 一時フォルダを作れない"
trap 'rm -rf "$t"' EXIT
export GIT_NO_LAZY_FETCH=1
rc=0; g config --get-regexp '^(extensions\.partialclone|remote\..*\.promisor)$' > "$t/promisor" || rc=$?
[ "$rc" = 1 ] || fail "⓪: 欠けた物を自動で取りに行く構成(promisor)があるか、git の設定を読めない"
main=$(g rev-parse --verify origin/main) || fail "⓪: origin/main が無い"
sd=plugins/dev-workflow/skills/do-task/scripts
g cat-file blob "$main:$sd/diff-snapshot.sh" > "$t/ds.sh" || fail "⓪: main の diff-snapshot.sh を取れない"
bash "$t/ds.sh" --cwd . --precheck > "$t/pre" || fail "⓪: diff-snapshot.sh --precheck が止めた(上の出力を読む)"
[ ! -s "$t/pre" ] || fail "⓪: diff-snapshot.sh --precheck が、承認の要る構成を見つけた"
take() { local name=$1; shift; "$@" > "$t/$name" || fail "⓪: 比べる中身を取れない($name)"; }
checked=$(g rev-parse --verify "$checked^{commit}") || fail "⓪: 1 で確かめた先頭が commit でない"
head=$(g rev-parse --verify HEAD) || fail "⓪: HEAD が無い"
g merge-base --is-ancestor "$main" "$head" || fail "⓪: 作業ブランチの先頭が main を含まない"
[ "$head" = "$checked" ] || { [ "$(g rev-list --parents -n 1 "$head" | wc -w)" = 2 ] && [ "$(g rev-parse "$head^")" = "$checked" ]; } \
  || fail "⓪: 作業ブランチの先頭が、1 で確かめた commit でも、その上の 1 つの commit でもない"
v=(plugins/dev-workflow/.claude-plugin/plugin.json .claude-plugin/marketplace.json)
nov() { g show "$1:$2" | sed -E '/^[[:space:]]*"version": "[0-9]+\.[0-9]+\.[0-9]+",?$/d'; }
kind() { g ls-tree "$1" -- "$2" | cut -f1 | cut -d' ' -f1-2; }
for c in main head; do
  take "j_$c" g show "${!c}:${v[0]}"
  take "c_$c" g show "${!c}:CHANGELOG.md"
  take "kc_$c" kind "${!c}" CHANGELOG.md
  for i in 0 1; do take "n_${c}_$i" nov "${!c}" "${v[$i]}"; take "k_${c}_$i" kind "${!c}" "${v[$i]}"; done
done
ver() { sed -n -E 's/^[[:space:]]*"version": "([0-9]+\.[0-9]+\.[0-9]+)",?$/\1/p' "$t/j_$1"; }
old=$(ver main); new=$(ver head)
[ -n "$old" ] && [ -n "$new" ] || fail "⓪: 版を読めない"
take vd g diff --no-ext-diff --no-textconv --no-color -U0 "$main" "$head" -- "${v[@]}"
lines=$(grep -E '^[-+][[:space:]]*"version": "' "$t/vd" | sed -E 's/^([-+])[[:space:]]*"version": "([0-9.]+)",?$/\1\2/' | LC_ALL=C sort | uniq -c | awk '{print $1, $2}')
cmp -s "$t/k_main_0" "$t/k_head_0" && cmp -s "$t/k_main_1" "$t/k_head_1" && cmp -s "$t/kc_main" "$t/kc_head" \
  || fail "②: 版のファイルか CHANGELOG.md の種類か実行権限が変わった"
dist=no
g diff --quiet --no-ext-diff --no-textconv "$main" "$head" -- plugins .claude-plugin/marketplace.json setup.sh ":(exclude)${v[0]}" ":(exclude)${v[1]}"
case $? in 0) ;; 1) dist=yes ;; *) fail "⓪: 配るものの差を取れない" ;; esac
cmp -s "$t/n_main_0" "$t/n_head_0" && cmp -s "$t/n_main_1" "$t/n_head_1" || dist=yes
if [ "$dist" = no ]; then
  [ -z "$lines" ] && [ "$old" = "$new" ] || fail "②: 配るプラグインを変えていないのに、版が変わった"
  cmp -s "$t/c_main" "$t/c_head" || fail "③: 配るプラグインを変えていないのに、CHANGELOG.md が変わった"
  echo "合格: 配るプラグインを変えていないので、版は $old のまま(先頭 $head・main $main)"
  exit 0
fi
[ "$lines" = "$(printf '3 +%s\n3 -%s' "$new" "$old")" ] || fail "②: \"version\" の行の差が、main の版から新しい版への 3 行でない"
awk -v o="$old" -v n="$new" 'BEGIN { split(o, a, "."); split(n, b, ".")
  exit !((b[1] == a[1] && b[2] == a[2] && b[3] == a[3] + 1) || (b[1] == a[1] && b[2] == a[2] + 1 && b[3] == 0) \
    || (b[1] == a[1] + 1 && b[2] == 0 && b[3] == 0)) }' || fail "③: 版 $new が、main の版 $old の次でない"
[ "$(grep -m 1 '^## ' "$t/c_head")" = "## v$new" ] || fail "③: CHANGELOG.md の最初の見出しが ## v$new でない"
echo "合格: 版 $old から $new(先頭 $head・main $main)"
EOF
```

- ⓪ 作業ブランチの先頭が、1 で確かめた commit そのものか、その上の 1 つの commit(親が 1 つで、それが 1 で確かめた commit)。1 の後に別の commit が入っていれば不合格。
- 配るプラグインを変えた PR かは、main から先頭までに、`plugins/` の下・`.claude-plugin/marketplace.json`・`setup.sh` が、`"version"` の行のほかで変わったかで決める。`.claude-plugin/` の中のほかのファイルだけを変えた PR は、配るプラグインを変えていない。
- 配るプラグインを変えた PR:
  - ② main から作業ブランチの先頭までの `"version"` の行の差が、main の版から新しい版への 3 行(`plugin.json` 1 行・`marketplace.json` 2 行)。版の 2 つのファイルのほかの行は見ない(1 の ① と、2 のレビューで見る)。
  - ③ 版が main の版の次で、`CHANGELOG.md` の最初の見出しがその版。
- 配るプラグインを変えない PR: ② 版が main と同じで、③ `CHANGELOG.md` が main と同じ。
- どちらの PR でも、版の 2 つのファイルと `CHANGELOG.md` の種類と実行権限が main と同じこと(②)。版や `CHANGELOG.md` を読めなければ `不合格 ⓪:`。
- 不合格なら、PR を開かない。
  - 2 の commit があるときだけ、まだ送っていないので、`git <安全用のオプション> reset --keep HEAD^` で外し、新しい `start` から 2 をやり直す。
  - 2 を行わなかった回の ②③ の不合格と、⓪ の不合格は、reset せずに人に知らせる(外すと、取り込みの commit かレビュー済み SHA の commit を外してしまう)。ただし、次の場合を除く。
  - 配るものを変えない PR が `CHANGELOG.md` に節を足していたとき(③)は、2 の手順(新しい `start` → スナップショット → レビュー → commit)で、節を消す変更を PR の前の commit として通し、記録の確かめ ④ の `ps` に入れる。それから 3 を流し直す。

### 4. 全回帰テストを流す

- 全回帰テスト(「検証」の節の `run-all.py`)を、人が流す(人が行う手順。ship-task は流さない)。
  - `bash scripts/run-all-container.sh --commit <3 で確かめた先頭の SHA>` で流す。入口が `git archive <SHA>` で取り出し、`git init` と 1 回の commit をしたもの(`review-guard.py` の `run-checks` が作る検証用のコピーと同じ形)で流す。commit していない変更を混ぜない。
  - 2.36 より古い git では、loop 系のテストが変更と関係なく落ちる(2.36〜2.55 で全部通るかは未確認。根拠は `docs/testing.md`)。入口は新しい git の容器で流す。
  - 上限は 3600 秒(入口の `--timeout` の既定)。`docs/testing.md` の時間の記録で最も長かった全体の 2832 秒(2026-11-05 の 7 回目)より長くした。
  - 終了コード 124 は、時間切れで落ちたこと。理由を書いて流し直す。
  - 落ちたときは、理由を調べてから流し直してよい(時間切れなど。「検証」の節)。流し直すのは `run-all.py` の回(全部を流し直す)。流し直したら、前の回の結果と理由を本文に残す。
- 1 の最後の行が `不合格 ⓪:`(1 の続け方の 2 つの行は除く)でなく(取り込みで衝突したとき・`違う:` のとき・その 2 つの行のときは、2 で作業の差分の全体をレビューし直した後)、3 の最後の行が `合格:` で、`run-all.py` が終了コード 0 で、5 の記録の確かめ ④ の最後の行が `合格:` のときだけ、PR を開く。

### 5. PR の本文の欄を書く

見出し `## 全回帰テスト(merge する状態)` の欄に、次の行を書く。

```text
- 流した commit: `<SHA>`(取り込んだ main: `<SHA>`・版 <X.Y.Z>)
- 流した環境: <`git --version` の出力> / <`python3 --version` の出力>
- `run-all.py`: 終了コード <数> / <最後の `結果:` の行>
- 内訳: <`結果(` で始まる行>
- 流し直し: なし
```

- SHA は 40 桁で書く。
- 終了コードは、容器の入口の終了コード(`run-all.py` と同じ。時間切れは 124)。
- 「最後の `結果:` の行」の所には、`run-all.py` が最後に出す、`結果:` で始まる行を、字面を変えずに書く。
- 「内訳」は、`run-all.py` が出す `結果(` で始まる 9 行を、出た順に 1 行ずつ `- 内訳: ` を付けて、字面を変えずに書く。件数はこの行にあり、省かない。
- 流し直したら、`- 流し直し: なし` の代わりに、回ごとに `- 流し直し <回>: <理由>。前の回は <前の回の終了コードと結果の行>` の行を書く。
  - 前の回に結果の行が出なかったとき(時間切れで止めたときなど。`run-all.py` は、止められると最後の `結果:` の行を出さない)は、`<前の回の終了コードと結果の行>` の所に `終了コード <数> / 結果の行なし(<理由>)` と書く。
  - 最後に流した回の内訳の行の件数は、省かない。

見出し `## レビュー差分の外で PR に入る commit` の欄に、次の行を書く。

```text
- レビュー済み SHA(1 回目): `<SHA>`
- 取り込み <回>: main `<SHA>` / <1 のコマンドの最後の行> / 衝突: <なし | 衝突したファイルの名前> / レビューし直し: <しない | した>
- 版の確かめ <回>: <3 のコマンドの最後の行>
- 記録の確かめ: <下のコマンドの最後の行>
```

- 取り込みと版の確かめの行は、回ごとに 1 行ずつ書く。
- 記録の確かめ ④: 次のコマンドを、PR を開く直前(と、6 で送る直前)に流す。最後の行が `合格:` で始まり、終了コードが 0 なら合格。
  - `<レビュー済み SHA(1 回目)>` は、初回の値から変えない。
  - `<PR の前の commit の SHA>` には、2 で作った commit の SHA を、回ごとにすべて空白で区切って並べる(無ければ空にする)。
  - `<3 で確かめた先頭の SHA>` には、最後の回の 3 の結果の行の「先頭」の SHA を渡す。全回帰テストを流す commit と、PR の元の SHA も、この先頭と同じにする。

```bash
first=<レビュー済み SHA(1 回目)> ps='<PR の前の commit の SHA>' last=<3 で確かめた先頭の SHA> bash -s <<'EOF'
set -o pipefail
fail() { echo "不合格 $1"; exit 1; }
g() { git --no-pager --no-replace-objects -c core.quotePath=false -c core.fsmonitor= -c core.hooksPath=/dev/null -c core.ignoreCase=false -c core.splitIndex=false -c core.ignoreStat=false -c commit.gpgSign=false -c push.gpgSign=false -c filter.lfs.smudge= -c filter.lfs.clean= -c filter.lfs.process= -c filter.lfs.required=false "$@"; }
t=$(mktemp -d) || fail "⓪: 一時フォルダを作れない"
trap 'rm -rf "$t"' EXIT
export GIT_NO_LAZY_FETCH=1
rc=0; g config --get-regexp '^(extensions\.partialclone|remote\..*\.promisor)$' > "$t/promisor" || rc=$?
[ "$rc" = 1 ] || fail "⓪: 欠けた物を自動で取りに行く構成(promisor)があるか、git の設定を読めない"
main=$(g rev-parse --verify origin/main) || fail "④: origin/main が無い"
sd=plugins/dev-workflow/skills/do-task/scripts
g cat-file blob "$main:$sd/diff-snapshot.sh" > "$t/ds.sh" || fail "⓪: main の diff-snapshot.sh を取れない"
bash "$t/ds.sh" --cwd . --precheck > "$t/pre" || fail "⓪: diff-snapshot.sh --precheck が止めた(上の出力を読む)"
[ ! -s "$t/pre" ] || fail "⓪: diff-snapshot.sh --precheck が、承認の要る構成を見つけた"
first=$(g rev-parse --verify "$first^{commit}") || fail "④: レビュー済み SHA(1 回目)が commit でない"
last=$(g rev-parse --verify "$last^{commit}") || fail "④: 3 で確かめた先頭が commit でない"
head=$(g rev-parse --verify HEAD) || fail "④: HEAD が無い"
[ "$head" = "$last" ] || fail "④: 作業ブランチの先頭が、3 で確かめた先頭でない"
g merge-base --is-ancestor "$first" "$head" || fail "④: 作業ブランチの先頭が、レビュー済み SHA(1 回目)を含まない"
for p in $ps; do g rev-parse --verify "$p^{commit}" || echo "読めない SHA: $p"; done > "$t/want0" || fail "④: PR の前の commit の SHA を読めない"
LC_ALL=C sort "$t/want0" > "$t/want"
g rev-list --no-merges "$head" "^$main" "^$first" > "$t/got0" || fail "④: commit の一覧を取れない"
LC_ALL=C sort "$t/got0" > "$t/got"
g log --no-show-signature --no-decorate --format='%H %s' "$head" "^$main" "^$first" || fail "④: commit の一覧を取れない"
cmp -s "$t/got" "$t/want" || fail "④: main にもレビュー済み SHA(1 回目)にも無い、取り込みでない commit が、PR の前の commit と同じでない"
echo "合格: main にもレビュー済み SHA(1 回目)にも無い、取り込みでない commit は、PR の前の commit だけ(先頭 $head・main $main)"
EOF
```

- ④ 作業ブランチの先頭が 3 で確かめた先頭と同じで、先頭から届く commit のうち、main(取り込んだ取り込み先)にもレビュー済み SHA(1 回目)にも届かない、取り込みでない commit が、2 で作った PR の前の commit とちょうど同じ。取り込みの 2 つ目の親の側にある commit も数える。1 の後に、レビューを通っていない commit を足したとき(別のブランチを取り込んで入れたときも)と、3 の後に別の取り込みや commit を足したときは不合格。
- 不合格なら、PR を開かず、人に知らせる。
- コマンドが出す一覧(`git log --no-show-signature …` の出力。取り込みの commit も含む)を、欄の最後にコードブロックに入れて書く(件名は、リポジトリを書ける者が決めた文字列なので)。2 で作った commit の行は、頭に `P ` を付ける。
- ship-task の Phase 0 の一覧(作業ブランチの起点より前の commit)があるときは、同じ欄に並べて書く。

見出し `## review/commit 照合(PR の前の変更・<回> 回目)` の欄は、2 の commit を作った回だけ書く。文書の commit の欄(1)も、文書の commit を作ったときだけ書く。

## このリポジトリの Issue 運用

- 置き場の設定は [`.claude/project-profile.yml`](.claude/project-profile.yml) の `task_store: github-issue` が正本です。手順は [Issue 方式の契約](plugins/dev-workflow/skills/do-task/references/github-issue.md) に従います。
- この設定を読まない古い版でも、作業記録の正本は GitHub Issue 本文です。ローカルのタスク成果物は新設しません。
- 古い版向けの完了記録の形を下に残します。現在の版では、Issue 方式の契約が定めるステータス行と完了記録が必須です。
- 開いた Issue も、ヘッダに `> **ステータス**: 🚧 進行中` の行が1行必要です。無ければ ship-task は実装前に停止します。do-task を単独で完了しても、その後の update-doc が停止します。
- 行が無ければ、コードフェンスの外の最初の `## ` より前に、上の1行を行頭から追加します。[`task-digest.py`](plugins/dev-workflow/skills/create-task/scripts/task-digest.py) は、この位置のステータス行を本文ダイジェスト(設計書の本文から計算した短い値)から除きます。
- 既存の設計レビュー行と値が一致していた本文に、この1行だけを追加しても値は変わりません。設計レビュー行はそのまま使えます。Issue 本文の再取得と承認は、Issue 方式の契約に従って取り直します。
- 完了の記録は `## 追加修正記録` の節に、`- <YYYY-MM-DD> ` で始まり、「未完了」「中断」「停止」を含まず、「完了」と「結果 APPROVED」を含む行で書く。
