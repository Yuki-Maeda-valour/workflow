# 必要環境と確認手順

Phase 0 の事前検査より前に、使用するシェルとツールを確認する。profile の有無によらず適用する。

## ツールの最低の版と、確かめる時

ツールと最低の版は、プラグインの [`hooks/tool-requirements.tsv`](../../../hooks/tool-requirements.tsv) に 1 つにまとめてある。確かめのスクリプトはこの一覧を読む。下の表は、この一覧のコピーで、`scripts/test_tool_versions.py` が一覧と同じかを確かめる。
プラグインを使わない導入(`setup.sh`)では、skills と共通実行ファイルの `bin/dev-workflow/` を置く。
hook は配置しないので、一覧と確かめのスクリプトは、このリポジトリの `plugins/dev-workflow/hooks/` にある。

<!-- tool-requirements:start -->
| ツール | 最低の版 | 区分 | 使う所 |
|---|---|---|---|
| git | 2.42 | 必須 | 全体。2.42 は無人ループと外部の実装担当 |
| bash | 4.0 | 必須 | do-task の補助スクリプト |
| bash | 4.4 | 条件つき | 無人ループ(loop.sh) |
| python3 | 3.10 | 必須 | 補助スクリプト全般と診断 |
| PyYAML | - | 条件つき | profile(.claude/project-profile.yml)があるとき |
| jq | 1.6 | 任意 | python3 が無いときだけ、外部のレビュアーの出力を読む |
| GNU coreutils | - | 必須 | 補助スクリプト全般 |
| GNU coreutils | 8.30 | 条件つき | タスク本文の復元(restore-taskmd) |
| GNU findutils | - | 必須 | 補助スクリプト全般 |
| GNU grep | - | 必須 | 補助スクリプト全般と診断 |
| flock・setsid | - | 条件つき | 無人ループ(Linux だけ) |
<!-- tool-requirements:end -->

- `-` は、版を問わないこと。GNU のツールは、GNU の版であることだけを確かめる(`--version` の最初の行に `(GNU <パッケージ>)` がある)。
- 区分: `必須` は誰でも要る。`条件つき` は、使う所の条件に当たる人だけ要る。`任意` は、無くても代わりの道がある(無くても足りない数に数えない)。
- 確かめる時:
  - プラグインを入れた後と、版を上げた後の、最初の起動。プラグインの `SessionStart` の hook(`hooks/hooks.json`)が、`hooks/tool-versions.sh --session-start` を呼ぶ。2 回目の起動からは確かめない。
  - 前に確かめた版は `${XDG_STATE_HOME:-$HOME/.local/state}/dev-workflow/tool-versions/checked-version` に残す。消すと、次の起動で確かめ直す。
  - `setup.sh`(プラグインを使わない導入)は、導入の最後に確かめる。
  - 手で確かめるには、`sh <プラグインのルート>/hooks/tool-versions.sh` を流す。
  - 無人ループのセッション(`DEV_WORKFLOW_LOOP_ITER` が空でない)では、確かめない。
- 足りないときは、表の下に直し方が出る。起動は止めない。各 skill の使う直前の確かめ(この文書の下の節)は、今までどおり動く。
- git の 2.42 の根拠は、`git var GIT_CONFIG_SYSTEM`(2.42 で足された)。外部の実装担当の `implement-guard.sh take` と、無人ループの起動時の控えが使う。`GIT_CONFIG_NOSYSTEM=1` か `GIT_CONFIG_SYSTEM=/dev/null` で流すときは呼ばない。ほかに、無人ループは `git worktree list --porcelain -z`(2.36)を使う。根拠の原文は [#431](https://github.com/Yuki-Maeda-valour/workflow/issues/431)。
- 一覧の行にしない、条件つきの git の版:
  - 部分クローン(欠けた git の物を自動で取りに行く構成。promisor)のリポジトリ: 2.45(`GIT_NO_LAZY_FETCH`)。2.45 より古いと、`diff-snapshot.sh` が終了コード 22 で止める([base-commit.md](base-commit.md))。
  - reftable のリポジトリ: 2.45。
  - sparse-checkout で、作業ツリーに無いファイルがあるリポジトリ: 2.41(`git sparse-checkout check-rules`)。足りなくても止まらず、承認が要るだけ。
- PyYAML の版は問わない。使う `safe_load`・`compose`・`SafeLoader`・`MappingNode`・`SequenceNode` は、PyYAML 3.10 にもある。

## Rust 版を試す条件(段階 1b)

Rust 版は試用である。保存先の解決・diff スナップショット・実装の前後の保護は、共通入口から起動し、未設定では旧版を使う。
Python 3.10 以上・PyYAML・bash など、上の条件は引き続き適用する。利用者による Rust・Cargo の導入は不要である。

### 設定と終了コード

配布した `bin/dev-workflow/launch.sh` を起動する。`resolve-task-dir` などは `sh`、`diff-snapshot` と `implement-guard` は `bash` で起動する(理由は[起動の形](#diff-スナップショットと実装の前後の保護の起動))。選択に使う設定は環境変数 `DEV_WORKFLOW_ENGINE` だけである。

| 設定・状況 | 入口の動き |
|---|---|
| 未設定・`legacy` | `resolve-task-dir` は同梱の旧 Python を、`diff-snapshot` と `implement-guard` は同梱の旧版(`.sh`)を起動する。未登録コマンドは `ERROR [legacy-unavailable]` と Rust 指定の案内を標準エラーへ出して終了 2 |
| `rust` | OS・CPU・配布物を検査し、選んだ 1 本を起動する。`diff-snapshot` と `implement-guard` は、標準出力か標準エラーが閉じていれば、先に `ERROR [stdio]` を出して終了 1(標準エラーが閉じていれば、文は出ない) |
| 空文字・ほかの値 | `ERROR [engine]` を標準エラーへ出して終了 2。未設定とは区別する |
| 対応外・OS の版が下限未満・検査不能・配布物の欠落や不正・ハッシュ不一致 | 理由を標準エラーへ出して終了 1。実行ファイルを起動しない |
| Rust 起動後 | Rust の出力と終了コードをそのまま返す。不明なコマンド・不正な引数は終了 2 |

- 旧版の `diff-snapshot` と `implement-guard` は、旧版のファイルが読めるかだけを入口が確かめる。bash の版などは旧版が確かめる。
- 旧版の `resolve-task-dir` は Python だけを必要とし、Rust 用の OS・CPU・ハッシュを計算するツールや配布バイナリを検査しない。Python または旧スクリプトが無ければ終了 1 で止める。
- `resolve-task-dir --help` と解決後の出力・終了値は選んだ実装からそのまま返す。保存先の契約は [task-directory.md](../../create-task/references/task-directory.md) に従う。
- `probe` に旧版は無い。入口の `--version`・`--help` も未設定・`legacy` では終了 2 になる。
- 起動前に止まるとき、標準出力は空である。Rust が失敗しても旧版を自動で実行しない。
- profile から選択を読まない。任意の実行ファイルを指定する設定も無い。テスト専用の `DEV_WORKFLOW_TEST_NATIVE_BINARY` は入口から読まない。

### OS・CPU と、ハッシュを計算するツール

| OS と最低の版 | `uname -m` の値 | `bin/dev-workflow/` 内で選ぶ実行ファイル | 第一候補のツール |
|---|---|---|---|
| Linux カーネル 5.6 以上 | `x86_64` | `linux-x86_64/dev-workflow` | `sha256sum` |
| Linux カーネル 5.6 以上 | `aarch64`・`arm64` | `linux-arm64/dev-workflow` | `sha256sum` |
| macOS 11 以上 | `x86_64`・`arm64` | `macos-universal/dev-workflow` | `shasum -a 256` |

- Mac の 1 本は universal(Intel と Apple Silicon の両方で動く形)である。Windows と、表に無い OS・CPU は使えない。
- 入口は POSIX sh(共通の仕様に従う `sh`)と `uname`・`awk`・`wc` を使う。Mac では `sw_vers` も使う。この入口だけのために GNU 系ツールを加える必要は無い。
- OS の版は Linux で `uname -r`、Mac で `sw_vers -productVersion` から読む。読めない場合も終了 1 で止める。
- SHA256(ファイルの内容の違いを確かめるための値)は、表のツールが無いときだけ `openssl dgst -sha256` で計算する。両方とも無ければ止める。
- 選んだツールの計算失敗や不正な出力でも止める。失敗後に別のツールへ切り替えない。
- `SHA256SUMS` は固定の 3 行を検査する。各行は小文字の 16 進数 64 桁・半角空白 2 個・表の相対パスで、表の順に並ぶ。改行は LF で、末尾にも改行を置く。
- 起動時に内容のハッシュを計算するのは、選んだ 1 本だけである。通常ファイルで実行権限を持ち、一覧とハッシュが一致した場合だけ起動する。
- setup のリンク方式では `bin/dev-workflow` 自体がリンクでもよい。その物理的な位置を基準にする。その下の `SHA256SUMS`・3 種類の OS と CPU のフォルダ・実行ファイルにリンクがあれば止める。
- 入口はファイルを作らず、ネットワークへ接続しない。利用者の作業フォルダ・引数の区切り・標準入出力を保って起動する。
- `build-info.json` を含む一組全体の形式・権限・容量・ハッシュ・記録の検査は、配布時の `validate.py` が行う。
- SHA256 は破損の検出に使う。配布者の身元は証明しない。同じ利用者権限で、検査後から起動までに内容を差し替える操作を完全には防がない。

### setup の配置と更新

`setup.sh` は、skills と同じ設定フォルダの `bin/dev-workflow/` に、入口・3 本・`SHA256SUMS`・`build-info.json` を一緒に置く。

| モード | skills の配置先 | 共通実行ファイルの配置先 | 方式 |
|---|---|---|---|
| `--link <プロジェクト>`・`--copy <プロジェクト>` | `<プロジェクト>/.claude/skills/` | `<プロジェクト>/.claude/bin/dev-workflow/` | `--link` はリンク、`--copy` はコピー |
| `--global` | `~/.claude/skills/` | `~/.claude/bin/dev-workflow/` | リンク |
| `--agents <プロジェクト>`・`--agents-copy <プロジェクト>` | `<プロジェクト>/.agents/skills/` | `<プロジェクト>/.agents/bin/dev-workflow/` | `--agents` はリンク、`--agents-copy` はコピー |
| `--agents-global` | `~/.agents/skills/` | `~/.agents/bin/dev-workflow/` | リンク |

- リンク方式は同じ配布元を指す。コピー方式は実行権限を保ち、元のリポジトリを取り出したフォルダを消しても使える。
- 書き込み前に、skills と bin の配置先を全件検査する。配布元と重なる配置や、削除すると配布元を失う配置は拒否する。他の `bin/` の中身は変えない。
- `--force` なしでは、既存の内容・権限が一致するか、同じ配布元へのリンクなら残す。違う版が混ざる場合は、何も変えず終了 1 になる。
- 各 skill と `bin/dev-workflow` の末尾のリンク切れは、`--force` で置き換えられる。配置先の親フォルダのリンク切れは、`--force` でも拒否する。
- `--force` は管理対象の skills と `bin/dev-workflow/` をそろえて上書きする。更新前に、自分で変えた管理対象を控える。
- `--list` は一覧を出すだけで、ファイルを作らない。配布元に `bin/dev-workflow/` が無い旧版では、その旨を出して skills だけを置く。

### 導入先での試し方

`installed_plugin` に実際のプラグイン導入先を入れる。導入方法はリポジトリの `README.md` にある。
setup の場合は、上の表の設定フォルダ(`.claude` または `.agents`)を入れる。

```sh
installed_plugin='<実際の導入先>'
DEV_WORKFLOW_ENGINE=legacy sh "$installed_plugin/bin/dev-workflow/launch.sh" resolve-task-dir --project-root "<管理ルート>"
DEV_WORKFLOW_ENGINE=rust sh "$installed_plugin/bin/dev-workflow/launch.sh" resolve-task-dir --project-root "<管理ルート>"
DEV_WORKFLOW_ENGINE=rust sh "$installed_plugin/bin/dev-workflow/launch.sh" --version
DEV_WORKFLOW_ENGINE=rust sh "$installed_plugin/bin/dev-workflow/launch.sh" --help
DEV_WORKFLOW_ENGINE=rust sh "$installed_plugin/bin/dev-workflow/launch.sh" probe --json
DEV_WORKFLOW_ENGINE=rust sh "$installed_plugin/bin/dev-workflow/launch.sh" probe --self-sha256
```

- 保存先解決は既定の `docs/tasks` などを返すだけで作成しない。
- 後半の 4 コマンドとも終了 0 になることを確かめる。`--version` の値は Rust 実行ファイル内部の版で、配布プラグインの版とは別である。
- `probe --json` の `ok` が `true` で、`os`・`arch` が実行した環境と一致することを確かめる。
- `source_input_sha256`・`rustc` を `build-info.json` と比べる。`probe --self-sha256` の値は、選ばれた 1 本の `SHA256SUMS` の値と比べる。
- 成功しても、旧版との同等性や OS の保護機能を確かめたことにはならない。無人ループは引き続き Linux 専用である。
- 配布した版の確認状況は `README.md` の「Rust 版を試す(段階 1b)」に記す。CI(変更を送るたびに自動で検査する仕組み)での起動、実機でのプラグイン導入、最低 OS での確認は分けて記録する。

### 無人ループで試す条件(D2)

`loop.sh` は、`DEV_WORKFLOW_ENGINE=rust` のときだけ、設定とスクリプトの比較(無人ループを始めたときと今で、設定とスクリプトが同じかを比べる検査。`environment-guard`)と状態の観測(`loop-state`)に Rust 版を使う。未設定・`legacy` では、今までどおり旧 Python を使う。

| 設定・状況 | `loop.sh` の動き |
|---|---|
| 未設定・`legacy` | 旧 Python で動く。Rust の実行ファイルを照らさず、起動しない |
| `rust` | 起動時に、元の配布物で `launch.sh` と同じ検査をし、選んだ 1 本の SHA256 を控える。以後は、照らした実行ファイルのバイト列をメモリ上の封をしたファイルへコピーし、そのファイルから起動する |
| 空文字・ほかの値 | 起動の最初で `ERROR [engine]` と終了 2(`--prove-host`・`--dry-run` も同じ)。段階 1b では終了 30 だった |
| 起動時の検査の失敗 | `launch.sh` と同じ文を `ERROR [native]` で出して終了 20 |
| 照らした実行ファイルを起動できない | 決めた 1 行と終了 20。設定とスクリプトの比較は `ERROR [environment-guard] 保持した検査用コピーを安全に実行できない`、状態の観測は `ERROR [dev-workflow] 保持した実行ファイルを安全に起動できない`。旧 Python へ戻さない |

`rust` の条件は次のとおりである。足りないときは、上の 1 行か `native` で止まる。

- Linux カーネル 5.6 以上(`loop.sh` は Linux だけで動く)。
- memfd(メモリ上の名前の無いファイル)を作り、そのファイルから実行できること。`vm.memfd_noexec` が 2 の機械と、memfd からの実行を止める仕組みのある機械では使えない。
- `os.execve` がファイルの番号を受け取る Python 3.10 以上。memfd を作る関数を持たない Python(uv が入れる版など)では、C ライブラリの `memfd_create` を直接呼んで作る。ファイルの番号で起動できない Python では止まる(パスで起動し直さない)。
- 書けるファイルの大きさの上限(`ulimit -f`)のハードの上限が、実行ファイル(Linux で約 2.4 MB)以上であること。
  - ソフトの上限だけが小さいときは、書く間だけハードの上限まで上げ、起動の前に元へ戻す。
  - ハードの上限も小さいときは、起動の前に止まる。旧 Python は、配布物のコピーを書く所で `environment` で止まる(管理担当が認めた差)。
- hook・`host-check.py`・`loop-permission.py`・3 つの SKILL.md の固定の読み込み器は、`rust` でも旧 Python のまま動く。
- 試し方: `DEV_WORKFLOW_ENGINE=rust bash <ship-task の scripts>/loop.sh --repo <リポジトリ> --dry-run` で起動時の検査までを確かめ、続けて通常どおり流す。理由コードと止まり方は [loop.md](../../ship-task/references/loop.md) にある。

### diff スナップショットと、実装の前後の保護の起動

`diff-snapshot`(基準からの変更を 1 つの Markdown にまとめるコマンド)と `implement-guard`(外部の実装担当の前後で、作業ツリーの変化を調べるコマンド)の起動の形は、ここを正本(ほかが合わせる元)とする。

```bash
bash "<プラグインルート>/bin/dev-workflow/launch.sh" diff-snapshot <引数...>
bash "<プラグインルート>/bin/dev-workflow/launch.sh" implement-guard <サブコマンド> <引数...>
```

- `<プラグインルート>` は、do-task のフォルダ(`SKILL.md` があるフォルダ)の 2 つ上の絶対パスである。`setup.sh` で入れたときも同じ形になる。
- 引数・標準出力・終了値は、旧版の `diff-snapshot.sh`・`implement-guard.sh` の直接の起動と同じである。文書の中の `diff-snapshot.sh`・`implement-guard.sh`・`diff-snapshot`・`implement-guard`(`implement-guard cleanup` のように後ろに引数が付く書き方も)は、コマンドの名前として読み、起動はこの形で行う。
- `sh` ではなく `bash` で起動する。`sh` の実体によっては、名前に `.` を含む環境変数と、export した bash の関数が、旧版へ渡らない。無人ループの許可の判定も、`bash` の形なら旧版の直接の起動と同じになる。
- 入口が止めたときの終了値は 1 か 2 で、標準エラーが `ERROR [<理由>]` で始まる。各手順の表に無い終了値として、止めて報告する。旧版へ切り替えない。
- 途中で `DEV_WORKFLOW_ENGINE` が変わってもよい。記録の形・承認の値・機密指定の確認の値は、両方の版で同じである。
- `review-guard.py`・`integrate-guard.py`・`publish-guard.py`・`implementer-choice.py`・`adopt-candidate.py`・`implementation-git.py` が中で使う `diff-snapshot.sh` は、`rust` を設定しても旧版である。そのため、これらには bash 4.0 以上と `mktemp`・`rm` などの基本のツールが要る。

手で一部だけをコピーしたなどで `<プラグインルート>/bin/dev-workflow/launch.sh` が無いときは、`printenv DEV_WORKFLOW_ENGINE` の終了値と出力で分ける。

| `printenv DEV_WORKFLOW_ENGINE` | 扱い |
|---|---|
| 終了値 1(未設定)か、出力が `legacy` | 旧版を直接起動する(`bash {do-task の}scripts/diff-snapshot.sh …`・`bash {do-task の}scripts/implement-guard.sh …`)。報告に「共通入口が無いので、旧版を直接起動した」と書く |
| `rust`・空文字・ほかの値 | 起動せずに止め、入口が無いことを報告する |

`DEV_WORKFLOW_ENGINE` を設定していない人に変わるのは、次の 7 つである。

| 変わる所 | 前(旧版の直接の起動) | 今(共通入口) |
|---|---|---|
| `DEV_WORKFLOW_ENGINE` が空文字か知らない値 | 旧版で動く | 終了 2 で止まる |
| `BASH_ENV`(bash が起動時に読むファイル)を設定している | 1 回読まれる | 入口の分が 1 回増える。旧版の `implement-guard take` では、git に渡す環境を作る補助も読むので、合わせて 4 回になり、中のリポジトリ(サブモジュール)1 個ごとに 2 回増える |
| 起動の前に作業場所が消えた | bash の警告が 1 行 | 2 行。終了値は同じ |
| bash の起動時の表示を増やす設定をしている(入っていない地域設定・範囲外の `BASH_COMPAT`・無効な `BASH_XTRACEFD`・`xtrace` か `verbose` を入れて export した `SHELLOPTS`) | 旧版の分だけが標準エラーに出る | 入口の分も出る。終了値は同じ。`xtrace` と `BASH_XTRACEFD=1` を重ねると、入口が終了 1 で止まる |
| 旧版の `.sh` の字面だけを許す許可の設定をしている | 許される | コマンドの名前まで書いて許す設定が要る(`bash "<プラグインルート>/bin/dev-workflow/launch.sh" diff-snapshot …` と `bash "<プラグインルート>/bin/dev-workflow/launch.sh" implement-guard …`。使うコマンドの分だけ)。入口はほかのコマンドも起動するので、名前を省いて許さない |
| 旧版の名前(`diff-snapshot.sh`・`implement-guard.sh`)を書いて止める設定をしている(拒否・毎回の確認・コマンドの字面を見る hook) | 止まる | 起動の字面に旧版の名前が出ないので、当たらなくなる見込み(実際のホストでは未確認)。止め続けるには、上の行の 2 つの形を止める規則を足す。旧版の名前の規則も残す |
| 無人ループの設定とスクリプトの比較で読む量 | 最大 37.4 MiB(4.56.0) | 最大 約 45 MiB(4.57.0)。実行ファイルが大きくなった分だけ増えた。上限は、合計 64 MiB から 128 MiB へ、1 ファイル 8 MiB から 16 MiB へ上げた(ほかのプラグインの分も入る) |

### 失敗したときに戻す手順

1. Rust の試用を止める場合は `unset DEV_WORKFLOW_ENGINE`、または `export DEV_WORKFLOW_ENGINE=legacy` を実行し、既存の skill を使う。`probe` は旧版に無いので、終了 2 のままである。
2. 配布物の欠落・ハッシュ不一致・実行権限の欠落なら、確認済みの一組を再導入する。検査を省略したり、壊れたファイルに合わせてハッシュ一覧を書き換えたりしない。
3. setup で入れ直す前に、上書きする管理対象だけを控える。同じ配布元から元の導入モードに `--force` を付け、skills と `bin/dev-workflow/` を同じ版にそろえる。他の `bin/` は削除しない。
4. 親フォルダのリンク切れなら、その配置を直してから導入をやり直す。Mac の隔離属性(ダウンロードしたファイルに macOS が付ける印)が理由で起動できない場合は、属性を削除して合格にせず、未確認として記録する。

## 実行環境

- 開始前の `pending-implementation.py scan` は **Python 3.10 以上・POSIX** が必要。標準ライブラリだけを使う。非 Git・内蔵・検証のみ・profile なしでも適用する。
  - `os.open`・`os.close`・`os.fstat`、`O_DIRECTORY`・`O_NOFOLLOW`・`O_CLOEXEC`、fd(開いたディレクトリを指す番号)を受ける `os.scandir` が必要。
  - 所属の印・`.git` ファイル・`HEAD`・`commondir` を読むため、`os.read`・`O_NONBLOCK`(書き手を待たずに開く)と、`os.open` の `dir_fd` も必要。
  - `os.stat` の `dir_fd` と `follow_symlinks=False`、`st_dev`・`st_ino`・`st_mode`・`st_uid`・`st_size`・`st_mtime_ns`・`st_ctime_ns`、`os.fsencode`・`os.fsdecode`・`time.monotonic` も必要。
  - helper は起動時の機能検査と実利用時の未対応を 11/`scan-unavailable` にする。`listdir` や shell での代行へ切り替えない。
  - Python 不在・helper 不在・起動不能・解釈失敗なら停止する。JSON を受け取れた扱いにせず、検査を省いて続行しない。引数・結果・人の確認の正本は [external-runners.md](external-runners.md) §12-9。
  - 3.10 で動く構文・API だけを使い、3.11 以降にしか無いもの(`except*`・`tomllib`・`typing.Self`・`datetime.UTC` など)を使わない。テストの容器(3.10.12)で全回帰テストを流して確かめる。既存の macOS 実測はこの新しい helper の実機確認を含まない。

- Git 対象の内蔵 implementer(実装を受け持つ AI)へ委託(作業を別の AI に任せること)する前は、次の確認を独立した bash で実行する。`$1` は解決した do-task の `scripts` ディレクトリとする。PATH で選んだ同じ Python 実体を使う。エントリポイントと通常の Git は起動しない。

<!-- implementation-git-runtime-check:start -->
```bash
implementation_scripts=$1
implementation_python=$(command -v python3) || { echo 'ERROR: python3 が無い' >&2; exit 20; }
"$implementation_python" -I -B - "$implementation_scripts" <<'PYTHON' || exit 20
import argparse, ast, hashlib, json, os, pathlib, re, subprocess, sys
if sys.version_info < (3, 10):
    raise RuntimeError("Python 3.10 以上が必要")
print("Python", sys.version.split()[0])
root = pathlib.Path(sys.argv[1])
for name in ("implementation-git.py", "diff-snapshot.sh"):
    path = root / name
    if not path.is_file() or not os.access(str(path), os.R_OK):
        raise RuntimeError("依存ファイルを読めない: " + name)
    source = path.read_text(encoding="utf-8")
    if name.endswith(".py"):
        ast.parse(source, filename=str(path))
PYTHON
```
<!-- implementation-git-runtime-check:end -->

  使う標準ライブラリが増えたら、この import 一覧も更新する。現在の `--precheck` は他の同梱 helper を呼ばないため、必須ファイルは上の2本とする。
  `secret-profiles.py` は通常の snapshot の `--secret-profile-ref` 用であり、この入口の必要条件には含めない。事前検査は bash 経由で読むため実行ビットは要求しない。bash・GNU のツールは下記の既存確認も通す。
  Python の不在・起動不能・import や構文確認の失敗、依存の不在・読み込みの失敗・起動不能では、理由を報告する。内蔵 implementer の起動・再依頼をせず停止する。
  本文の照合(照らし合わせて確かめること)にある「Python が無ければ報告して続行」の例外は適用しない。補助スクリプトを通さない Git の直接の実行、shell での代行、外部実装への切り替えでは続行しない。環境の修復後に確認からやり直す。
  `prepare` または `run` で後から必要環境の喪失が判明しても、その読取りは停止して委託元へ報告する。既に動く担当や子孫の自動停止を保証しない。
  profile が無い場合・一部 skill だけの導入でも同じ条件とする。非 Git は既存の判定に従い、この要件を適用しない。引数と停止後の扱いは [implementation-git.md](implementation-git.md) を読む。

- 実装の担当の保存の [implementer-choice.py](../scripts/implementer-choice.py)([external-runners.md](external-runners.md) §12-10)は **Python 3.10 以上・POSIX** が必要。標準ライブラリだけを使う。
  - 置き場を `/` から symlink をたどらずに開くため、`os.open` の `O_NOFOLLOW`・`O_DIRECTORY` と `dir_fd`、`os.stat` の `dir_fd` と `follow_symlinks=False` を使う。
  - 外部 CLI のリポジトリの設定のフォルダを 1 項目ずつ歩くため、`os.scandir` に開いたディレクトリの fd を渡す(`os.scandir in os.supports_fd` が真であること)。
  - 長い形の `status`・4 つの値つきの `record`・`secret-set` は git を使う(最低の版は上の表。`rev-parse --path-format=absolute` を使う)。
  - `secret-set` は、さらに隣の `secret-profiles.py`(profile があるときは PyYAML)と、`diff-snapshot.sh`(bash 4.0 以上)と、GNU `grep`(`-z`)を使う。
  - 満たさないときは、0 以外の終了コード(多くは 20)か、`secret-set` の失敗(機密の集合が `unknown`)になる。どちらのときも、外部の実装担当を使うかを質問で聞く(聞かずに外部で実装しない)。

- `diff-snapshot.sh` と `implement-guard.sh` は連想配列を使うため **bash 4.0 以上**が必要。`--help` と `--precheck` にも同じ要件がかかる。`command -v bash` と `bash --version` で、PATH から選ぶ実体と版を確認する。ログインシェルの版だけでは判断しない。
- 本体の必要なツールは GNU coreutils・GNU findutils・GNU grep。実行名 `realpath`・`readlink`・`sha256sum`・`sort`・`grep`・`find` などで PATH から選ぶ。特に `grep -z`・`sort -z` と、gitlink 検査の `find -mindepth/-maxdepth/-quit` が必要。導入しても別名や PATH の後ろにあれば選ばれないため、`command -v <実行名>` と `<実行名> --version` を記録する。
  - `implement-guard.sh take` は、記録の外に所属の印を書くのに `link`(GNU coreutils・macOS の `/bin/link`)と `od` を PATH から選ぶ。無ければ印を書かず、`NOTE: 所属の印を書けない:` を出して `OWNER_MARK=no` で続ける。
- `diff-snapshot-selftest.sh` は bash 4.0 以上と GNU coreutils・GNU findutils・GNU grep が必要。冒頭で `sha256sum`・`touch -d`・`find -maxdepth/-quit`・`head -c`・`grep -z`・`sort -z` を検査し、不足は rc 2 / `ERROR [requirements]` で止まる。後で時刻固定が失敗しても rc 2 で停止する。必要なツールの不足と、時刻を固定できても stat キャッシュの隠蔽を再現できない正当な fixture 不成立を区別する。
- 回帰テスト一式の必要環境は **Linux と GNU 系ツール**。無人ループ `loop.sh` は **Linux・bash 4.4 以上**が必要で、`setsid`・`flock`・`/proc` を使う。詳しくは [../../ship-task/references/loop.md](../../ship-task/references/loop.md) を読む。

## 設定を戻さずに使う診断

[diagnostic-git.md](diagnostic-git.md) の `diagnostic-git.py` は Python 3.10 以上・POSIX を必要とする。ほかの補助スクリプトと同じ下限(上の「実行環境」)。

- 信頼する配布コピーの絶対パスへ `python3 -I` を使う。同梱モジュールも同じコピーの絶対パスから読み、作業場所や `PYTHONPATH` の同名ファイルを使わない。
- Git は既存の安全用のオプションと版要件、GNU `grep` は `-E -z -f` と `LC_ALL=C` が必要。実体を固定する。
  - 起動時に `grep --version` の最初の行が `(GNU grep)` を含むことを確かめ、違えば `runtime-unavailable`(終了値 20)で止まる(BSD grep は通さない。[#303](https://github.com/Yuki-Maeda-valour/workflow/issues/303))。
- `os.O_NOFOLLOW`・`O_DIRECTORY`・`O_NONBLOCK`、bytes の名前、`open/stat/readlink` の `dir_fd`、`fstat`、fd からのディレクトリ列挙、単調時計が必要。
- `subprocess.Popen` と直接の子プロセスの停止・回収、専用のpipeの有限送受信、`signal.pthread_sigmask` と TERM・INT・HUP が必要。Git より前に存在と専用領域の正常操作を検査し、不足は元データを変えず終了20で止める。
- profile が1つでもあれば既存 `secret-profiles.py` と同じ PyYAML が必要。すべて不在なら PyYAML を要求しない。
- OS 名だけで拒否しない。新しい診断の macOS 実機は未確認であり、下記の既存実測には含めない。
- 全操作300秒・Git/grep各30秒・直接の子プロセスの TERM5秒＋KILL5秒・後始末5秒を使う。最終出力も残り時間に含む。GNU `timeout` は診断の新しい必須条件にしない。
- 完成応答だけを直接の子プロセスへ渡し、専用のpipeを監督する。共有する stdout/stderr の flags は変更しない。無応答・非0・不正応答は結果不明として停止する。
- 通常の読み手停止は監督で打ち切る。OS の入出力が戻らない場合、同じ利用者権限での改変、元のオブジェクト保存先の同時更新、任意子孫の完全停止は保証しない。

## タスク本文の復元

`implement-guard.sh restore-taskmd` は Python 3.10 以上と同梱 `restore-taskmd.py` を追加で必要とする。他のサブコマンドの要件は変えない。OS 名で拒否せず、次の機能を起動時と専用領域内の試しで確認する。

- `os.O_DIRECTORY`・`O_NOFOLLOW`・`O_NONBLOCK`・`O_CLOEXEC`、`open`・`stat`・`mkdir`・`unlink`・`rmdir` の `dir_fd`、`stat` の `follow_symlinks=False`、`fstat`、`replace` の `src_dir_fd` / `dst_dir_fd`。
- `subprocess.Popen` の `close_fds=True` / `pass_fds`、直接の子プロセスの `poll` / `wait` / `terminate` / `kill`、`signal.pthread_sigmask` と TERM・INT・HUP、単調時計、`resource.RLIMIT_FSIZE` / `setrlimit`。
- GNU `cp` の固定した実体。GNU coreutils 8.30 以上が必要(`--reflink=never` を受け付ける版。coreutils の NEWS による)。`cp` には `--reflink=never`(複製の共有をしない指定)を渡す。`--version` を8KiB・5秒で検査する。fd 別名は `/proc/self/fd`、次に `/dev/fd` を試す。開いた通常ファイルと同じ device/inode を指すことと、短いコピーの内容・mode・inode を確認する。 <!-- validate-allow: OS が提供する fd 別名を必要機能として明記するため -->
  - `--reflink=never` を渡す理由: GNU `cp` 9 系は、複製の共有を禁じないと、書き込みの上限(`RLIMIT_FSIZE`)の位置でカーネルのコピーを呼び、`SIGXFSZ`(書き込みの上限を越えたときの信号)で止まる。上限は緩めない。
  - 確かめた版(2026-11-01、[Issue #285](https://github.com/Yuki-Maeda-valour/workflow/issues/285) で直した後): Linux の 8.32(Ubuntu 22.04)と 9.7(Debian trixie)で復元できる。macOS の 9.12 は `fd-copy-unavailable` で止まり、対象を変えない。
  - 確かめていない版: Linux の 8.30・8.31・9.0〜9.6・9.8 以降と、8.30 より前。
  - 8.30 より前の `cp` は `--reflink=never` を受け付けない(NEWS による)。そのときは、どの別名でも試しのコピーが失敗し、`fd-copy-unavailable` で止まる。
    - この止まる動きは、`--reflink=never` を断って終了値 1 で終わる `cp` の代わりの実行物のテスト(`scripts/test_restore_taskmd.py`)で確かめた。8.30 より前の実機では未確認。
- 必須 API や実行物が無ければ、対象を変えず `runtime-unavailable` で停止する。fd 別名を通した短いコピーが、どの別名でも成り立たなければ、対象を変えず `fd-copy-unavailable` で停止する。対象親内の試しの失敗も対象へ公開しない。一時ファイルやフォルダの残存・回収状態は `TEMP` で報告する。通常のパスコピーへ戻さない。
- Linux の実測は Python 3.10.12。mode・同一所有者の uid/gid・ns mtime・利用可能な通常の user xattr・POSIX ACL を GNU `cp -a` と比較する。読取り後の atime 不変、特権属性、異なる所有者、SELinux 属性の新たな保証はしない。
- macOS では、`/dev/fd/<番号>` を `stat` で調べた device 番号が、開いたファイル(`fstat`)と違う(inode は同じ)。
  - 補助の `restore-taskmd.py` は、専用領域内の試しでこの食い違いを見つけ、`cp` を起動する前に `fd-copy-unavailable` で止まり、対象を変えない(#285 で直した後に Mac の実機で確認)。
  - GNU `cp` を直接起動しても「コピー中に差し替えられた」と断る(`cp: skipping file '/dev/fd/3', as it was replaced while being copied`)。
  - 通常のパスでのコピーへは戻さない。そのため、正常な復元は macOS では確かめられない。実機の確認の記録は [Issue #271](https://github.com/Yuki-Maeda-valour/workflow/issues/271) に置く。Linux の別名切替のテストは macOS の実測に数えない。
- Python パッケージの追加はない。API の有無と実際の操作を検査し、不足は無変更で止める。構文・API の不要な版引上げはしない。

公開入口全体は GNU `timeout` で必ず監督する。次の関数を呼出側で定義する。第1引数は共通入口 `launch.sh`、残りは既存の各引数とする。入口の無い配置([起動の形](#diff-スナップショットと実装の前後の保護の起動))では、第1引数を同梱 `implement-guard.sh` にする。`timeout` が無ければ `gtimeout` を選ぶ。GNU 版・必要オプションを確認できなければ復元を起動しない。

<!-- restore-taskmd-supervision:start -->
```bash
restore_taskmd_supervised() {
  local supervisor banner probe guard_script
  guard_script="$1"; shift
  supervisor="$(type -P timeout)" || supervisor="$(type -P gtimeout)" || {
    printf '%s\n' '復元を起動しない: GNU timeout が必要です。' >&2
    return 125
  }
  banner="$("$supervisor" --version 2>/dev/null)" || return 125
  case "$banner" in 'timeout (GNU coreutils)'*) ;; *) return 125 ;; esac
  probe="$(type -P true)" || return 125
  "$supervisor" --signal=TERM --kill-after=5s 1s "$probe" </dev/null >/dev/null 2>&1 || return 125
  case "${guard_script##*/}" in
    launch.sh) set -- implement-guard restore-taskmd "$@" ;;
    *) set -- restore-taskmd "$@" ;;
  esac
  "$supervisor" --signal=TERM --kill-after=5s 330s bash "$guard_script" "$@"
}
```
<!-- restore-taskmd-supervision:end -->

呼出しは `restore_taskmd_supervised <launch.sh> --cwd <管理ルート> --state <保護領域> --manifest-sha256 <hex> --snapshot-sha256 <hex>` とし、各値を独立した引数で渡す。shell 文字列へ組み立てず、`--foreground` を足さない。
330秒後の TERM と追加5秒後の KILL は、今回起動したプロセスグループ(信号をまとめて送れるプロセスの集まり。`--foreground` を付けない GNU `timeout` が作るもの)だけを対象とする。保存 PID や他の利用者プロセスを探索しない。124・137・監督の失敗・欠落/不正な応答は `TOUCHED=unknown / TEMP=unknown` として止め、自動再実行や推測した一時ファイルやフォルダの削除をしない。通常の pipe 送出待ちも打ち切る。カーネル I/O が KILL でも終了しない場合は335秒以内の停止確認を保証せず、停止未確認として保持する。

結果形式、300秒の作業予算、子プロセスの停止・回収、同じ UID の競合限界は [external-runners.md](external-runners.md) §12-2 が正本。

## 品質コマンドの監督

`review-guard.py run-checks` は、[check-process.py](../../ship-task/scripts/check-process.py) から品質コマンドを起動する。
停止とコピー保持の手順は [review-protocol.md](review-protocol.md#品質コマンドの停止とコピーの保持)が正本。

- **Linux**: `subreaper`(親が終了した子孫を引き取る仕組み)、`/proc`、`pidfd`(特定のプロセスを指す参照)が必要。Python の `os.pidfd_open`・`signal.pidfd_send_signal` を使う。専用プロセスで既存の [loop-supervisor.py](../../ship-task/scripts/loop-supervisor.py) を使い、子孫の終了と回収を確認する。必要な機構を使えなければ停止し、自動で他 POSIX の方式へ切り替えない。
- **他の POSIX 環境**: 専用のプロセスグループを停止し、そのプロセスグループの不在を確認する。プロセスグループの番号を保持する親は、最後の停止信号まで回収しない。番号の再利用で別の処理を止めることを避ける。
  - 親の回収後は signal 0 による確認だけを行う。`EPERM` は不在とせず、既存の 5 秒の期限内で再確認する。`ESRCH` だけを不在とし、期限内に確認できなければコピーを保持して止まる。
  - 検証の親は、プロセスグループの停止(最後の `SIGKILL`・anchor の回収・不在の確認)を終えるまで、anchor(品質コマンドを起動し、プロセスグループの停止まで残る補助プロセス)の通知(anchor が品質コマンドの終了値を書いて知らせるパイプ)の読み口(読む側)を閉じない。
    - anchor は、品質コマンドが `TERM`(停止の信号)で終わった後も、通知を書いて `SIGKILL` まで残る。
    - プロセスグループの全員が `TERM` で終わっても、時間切れは時間切れになる。検証の親への `TERM`・`INT`・`HUP` は、停止の信号を受けた結果(`終了通知 N を受けた`)になる。([Issue #289](https://github.com/Yuki-Maeda-valour/workflow/issues/289) で直した)
  - 限界: 次の 3 つの場合がある。どの場合も、`EPERM` をプロセスグループの不在とは扱わない。
    - anchor 自身が失われた(異常終了・外からの強制終了)後に、プロセスグループの全員が `TERM` で終わる場合: macOS はプロセスグループへの `SIGKILL` を `EPERM` で返し、診断の文が `Operation not permitted` になる。コピーを保持して終了値 2 で止まる結果は変わらない。
    - anchor の起動中(`TERM`・`INT`・`HUP` を受け流す処理を置く前。Python の起動中)に、検証の親が停止の信号を受ける場合: `TERM` で anchor 自身が終わり、同じく診断の文が `Operation not permitted` になる。終了値 2・コピー保持は、停止の信号の本来の結果と同じ。
    - `TERM` から `SIGKILL` までの待ち(既定 0.2 秒)の間に、検証の親が強制終了される(`SIGKILL` など)場合: プロセスグループへの `SIGKILL` が送られない。anchor と、`TERM` を無視したプロセスグループの一員(品質コマンドやその子孫)が、親を失ったまま残る。
      - anchor は `TERM`・`INT`・`HUP` では止まらない。
      - 通常終了の経路でも、品質コマンドが自分で終わった後から `SIGKILL` までの間に検証の親が強制終了されると、同じことが起きる。
      - 検証の親が終わるので、コピーは消えない。保持先も診断も表示されない。見つけ方と止め方は次のとおり。
      - 残った anchor とプロセスグループ: anchor のコマンド行は `check-process.py` と `--anchor-fd` を含み、親は 1(launchd)。プロセスグループの番号は anchor の番号と同じ。同じプロセスグループに、`TERM` を無視した品質コマンドやその子孫が残る場合がある。
      - 残った処理は、プロセスグループの番号ではなく、一員を 1 つずつ止める。`ps -axo pid,ppid,pgid,command` で、プロセスグループの番号が anchor の番号と同じで、コマンド行がその検証のもの(anchor は `check-process.py` と `--anchor-fd` を含む。品質コマンドは計画のコマンド)であることを確かめてから、その番号へ `kill -KILL` を送る。anchor は `TERM`・`INT`・`HUP` では止まらない。
      - プロセスグループの番号で送らない理由: anchor が通知を書き終えたかを外から確かめられず、確かめてから送るまでの間に anchor が終わってプロセスグループの番号が再利用されうるため。
      - 1 つずつ送る場合も、確かめてから送るまでの間に番号が再利用されうる(ほかの手動の停止と同じ限界)。
      - 送った後に、そのプロセスグループの番号の一員が残っていないことを `ps` で確かめる。
      - 消えなかったコピー: `TMPDIR` の下の `review-guard-clean-*`(検証用コピー)と `review-guard-checks-*`(出力の置き場)。その検証が起動した処理の停止を確かめてから消す。
      - そのうえで、[review-protocol.md](review-protocol.md#品質コマンドの停止とコピーの保持) の「品質コマンドの停止とコピーの保持」に従い、検証を最初からやり直す。
- 他 POSIX で `setsid` などによりプロセスグループの外へ移った子孫は保証外。切離しを行う検証には、Linux の監督か OS の隔離を使う。Linux でも、同じ利用者権限による監督の改変などを完全に隔離するものではない。
- 検証用コピーを作る `git commit` には `-c maintenance.auto=false -c gc.auto=0` を渡し、Git の裏の保守処理を起動させない。([Issue #292](https://github.com/Yuki-Maeda-valour/workflow/issues/292) で直した)
  - 裏の保守処理: `git commit` が終わる前に起動する `git maintenance run --auto`(古い Git では `gc --auto`)。親から離れて動き続ける。
  - 保守処理は、1 つずつのファイルで置かれたオブジェクト(loose object)を、1 つのパック(まとめたファイル)へ詰め直す。
  - それまでは、保守処理が検証用コピーの `.git` へ書き、検証用コピーの削除が `Directory not empty` で落ちることがあった。`run-checks` は終了値 2 で止まり、受領書(結果の JSON)を書かず、検証用コピーが残った。Mac の Git 2.54 で確かめた。
  - Linux の Git 2.51・2.34 でも、レビューした中身の loose object が多いとき(`.git/objects/17` に 28 個以上。全体でおよそ 7,000 個以上)に同じことが起きうる。同じ設定で防ぐ。
  - 設定は引数で渡し、その 1 回の `git commit` にだけ効かせる。品質コマンドに渡す環境変数と、検証用コピーの `.git/config` は変えない。
  - 限界: 品質コマンドが自分で検証用コピーの中で `git commit` などを実行すると、同じ保守処理が起きる。macOS など Linux 以外の POSIX では、プロセスグループの外の子孫と同じく保証外。Linux の監督は、親が終わった子孫として止める見込み(未確認)。
  - 限界: Git 2.29 より前の Git は未確認(`gc.auto=0` も渡すが、動きは確かめていない)。
- Linux 上で他 POSIX のプロセスグループ方式を実行した回帰テストは通過した。これは macOS 実機の確認ではない。macOS 実機の回帰テストは、下の「macOS の実測と再確認手順」の回帰テストの手順で回す。Python の追加パッケージは不要。

## パス解決の代替と限界

- snapshot の `abs_maybe` は `realpath -m` → `readlink -f` → `cd -P` の順で試す。`cd -P` はディレクトリ専用で、通常ファイルや不存在の末尾には同じ結果を保証しない。ただし通常の出力親は `mkdir -p` の後に正規化するため、新規の親がこの差だけで失敗するとは限らない。
- guard の `real_path` は通常ファイルを扱うため `cd -P` を代替にしない。`realpath` と `readlink -f` の両方が使えず正規化できなければ `take` は rc 30 / `ERROR [taskmd]` で安全側に停止する。
- これらは既存の best-effort の代替。bash だけを導入しても BSD コマンド全体の互換性を保証しない。必要なツールが不足する場合は実行を止め、選ばれた実体を確認する。

## macOS の実測と再確認手順

[Issue #226](https://github.com/Yuki-Maeda-valour/workflow/issues/226) で macOS 26.6.2 / arm64 の実機を確認した。
Python 3.14.4、Git 2.54.0 / Apple Git-157、Bash 5.3.20、GNU coreutils 9.12・findutils 4.11・grep 3.12 を使用した。
実行条件・結果・独立レビューは同 Issue に記録する。ほかの OS 版や BSD コマンド全般の互換性は保証しない。

- 通常の終了値 0 / 7 と出力の hash、残った元のプロセスグループの停止、無関係な処理の生存を実測した。
- macOS ではプロセスグループの停止直後の不在確認が一時的に `EPERM` となり、直後に `ESRCH` へ変わる場合があった。旧実装はコピーを保持して停止した。初回の成功だけで安定動作と判断せず、修正後も下記の手順で再確認する。
- `setsid` でプロセスグループの外へ移った子プロセスは、元のプロセスグループの停止とコピー削除の後も動いた。プロセスグループの外の子孫と同じ利用者権限での完全な隔離は保証しない。
- 入力・状態・一時領域には、親を含め symlink(別のパスを指すリンク)のない物理パスを選ぶ。macOS の `/var`・`/tmp` の別名は拒否される場合がある。 <!-- validate-allow: macOS の標準パスにあるリンクの注意を説明するため -->
  - 手で確かめるときは、今までどおり `TMPDIR` も物理パスの書き込み可能なディレクトリに選ぶ。
  - 下の「品質コマンドの監督と検証用コピーの回帰テストを Mac で回す手順」のテストは、一時領域の名前を自分で物理パスに解決して使う。`TMPDIR` の指定は要らない。製品のリンクの親の拒否は変えない。
- Apple Git の追加の system 設定: `implement-guard.sh take` は、`git version` が Apple Git の形を返し、`git --man-path` から導入先を求められる Git では、system 設定を外さずに通る。([Issue #241](https://github.com/Yuki-Maeda-valour/workflow/issues/241))
  - 仕組み: Apple Git は、system 設定が有効(`GIT_CONFIG_NOSYSTEM` が未設定か偽)のとき、`/etc/gitconfig` より先に `<Git の導入先>/share/git-core/gitconfig` を読む。`GIT_CONFIG_SYSTEM` の値(`/dev/null`・空・任意のファイル)には関係なく読む。
  - 候補にする条件: `git version` の出力が `git version X (Apple Git-N)` の形(`N` は `137.1` のように小数点を含んでもよい)。`take` は `git --man-path` の値から末尾の `/share/man` を外して導入先を求め、その下の `share/git-core/gitconfig` を保持候補(起動前に控えて、後で変化を照らす設定ファイルの一覧)に入れる。ファイルが無くても入れる(後から作られたら検出するため)。
  - 受け付ける `git --man-path` の値は、改行を含まず `/…/share/man` の形のものだけ。空・相対パス・末尾が `/share/man/`・導入先が空になる値・コマンドの失敗は、終了値 20 で止める。
  - `GIT_CONFIG_NOSYSTEM` が真(`1`・`true` など)なら入れない。`GIT_CONFIG_NOSYSTEM`・`GIT_CONFIG_SYSTEM` と利用者の Git 設定は書き換えない。system 設定を自動で外すことも、未知の読み込み先を後から許可することもしない。
  - 候補にした追加の設定は、ほかの候補と同じく、内容変更・新設・削除・リンクへの差し替えを、Git を呼ぶ前に検出する(`config-check` と `compare` は終了値 33)。
  - 追加の設定を正当に変えたときは、保護領域を `cleanup` で消してから `take` し直す。
  - 実機で確かめた構成(2026-10-30): macOS 26.6.2 / arm64、Git 2.54.0(Apple Git-157)。`xcode-select -p` は `/Library/Developer/CommandLineTools`。`/usr/bin/git` は実体を選んで起動する小さなプログラムで、実体は `/Library/Developer/CommandLineTools/usr/bin/git`。読み込み先は `/Library/Developer/CommandLineTools/usr/share/git-core/gitconfig`。本体を別の場所 `P/bin/git` へ複製すると `P/share/git-core/gitconfig` を読み、`git --man-path` も `P/share/man` を返した。
  - 未確認の構成: Xcode.app の Git(この Mac に Xcode.app は無い)、Apple Git-157 以外の版、Intel(x86_64)の Mac。Git 2.42 より前の Apple Git も未確認。
  - 保持候補に無い読み込み先を Git が読むとき、または Apple Git の導入先・system 設定の場所を求められないとき、`take` は終了値 20 で止める。診断の 1 行目は `ERROR [internal] 設定の出典を安全に収集・保存できない: <原因>`。原因は、読み込み先のパス・出典の種類・Apple Git の導入先を確定できない・system 設定の場所を問い合わせられない、のどれか。続く `NOTE:` の行に、選べる実行条件を出す。設定の値・本文と Git の stderr は出さない。
    - 条件 1: その読み込み先が system 設定として読まれるなら、system 設定を外す影響を確かめたうえで、`take` から `cleanup` までを同じ `GIT_CONFIG_NOSYSTEM=1` の環境で実行する。
    - 条件 2: 設定の読み込み先をすべて保持候補にできる Git を `PATH` で選ぶ。
    - 条件 3(system 設定の場所を問い合わせられないときだけ): `/etc/gitconfig` などの system 設定を読まなくてよいなら、`take` から `cleanup` までを同じ `GIT_CONFIG_SYSTEM=/dev/null` の環境で実行する。
  - `git var GIT_CONFIG_SYSTEM` が無い Git(2.42 より前と推測。未確認)の Apple Git: system 設定を有効のまま既定の環境で `take` を通すことはできず、終了値 20 で止まる。`GIT_CONFIG_SYSTEM=/dev/null` を指定すれば通る。その場合も追加の設定は候補に入る(古い Apple Git の実機では未確認)。
  - 限界: `take` のときに求めた場所だけを照らす。`take` の後に Git の実体を切り替える操作(`xcode-select`・`DEVELOPER_DIR`・`PATH` の変更)は検出しない。切り替えたときは `cleanup` してから `take` し直す。これは既存の `git var GIT_CONFIG_SYSTEM` と同じ限界。
  - 追加の属性ファイル(`share/git-core/gitattributes`)は設定の出典に影響しないため扱わない。
- `implement-guard-selftest.sh` を Mac で回す手順(2026-10-30 に確認):
  - 環境: GNU coreutils・findutils・grep を `PATH` の先頭に置く。`sed` は BSD 版(`/usr/bin/sed`)のまま使える。`TMPDIR` は symlink を含まない物理パスにする。`GIT_CONFIG_NOSYSTEM` は指定せず、system 設定は有効のまま回す。
  - 実機の分岐: ケース `M26` は、Apple Git の Mac では実機の分岐を動かし、Apple Git を模した分岐は `NOTE:` の行を出して省く(数えない)。Apple Git でない環境では逆になる。
    - 変異 `e`(わざと壊したコピーでテストが落ちるかを見るテストのうち、復元の補助の階層検査を外すもの)は、元の対象の `J1` が `REASON=fd-copy-unavailable` で通らない Mac では、`NOTE:` の行を出して省く(数えない。[#296](https://github.com/Yuki-Maeda-valour/workflow/issues/296))。
    - `J8`(非 UTF-8 の名前の復元)は、非 UTF-8 の名前を断るファイルシステム(APFS)では `NOTE:` の行を出して省く(数えない。[#301](https://github.com/Yuki-Maeda-valour/workflow/issues/301))。
    - 変異 `b` は、Mac でも省かずに数える。`G7` の復元の行は元の対象でも落ちるので、`G7` の config-changed・hooks-changed の「git の呼び出しが 0 回」の 2 行が落ちることで見つけたと判定する([#300](https://github.com/Yuki-Maeda-valour/workflow/issues/300))。
  - 結果: 下の「Mac の結果」に書く。シェルの回帰テスト一式の正式な必要環境は Linux のままで、Mac の結果は Linux の代わりにしない。
- Mac の結果(Issue #241、2026-10-30、macOS 26.6.2 / arm64、Git 2.54.0〈Apple Git-157〉、Bash 5.3.20、GNU coreutils 9.12・findutils 4.11.0・grep 3.12、system 設定は有効のまま): FAIL 44 行(下の 2 種類だけ)。PASS の件数と所要時間は Issue #241 の検証の記録に書く。
  - `M11`・`M25`・`M26`・`M27` と、変異 `x`・`y`・`z`・`w`(わざと壊したコピーでテストが落ちるかを見るテスト)の行に FAIL は無い。`M26` の実機の分岐は `NOTE:` ではなく PASS の行で動く。
  - 残る FAIL 44 行は、Apple Git の設定とは別の原因で、修正前から落ちていたもの。
    - `restore-taskmd`(`J1`・`J2`・`J3`・`J6`・`J8`・`B10`・`B12`・`G7`・`M6` の 40 行): 2026-11-01 に [Issue #285](https://github.com/Yuki-Maeda-valour/workflow/issues/285) で Linux 側を直した。macOS は `fd-copy-unavailable` で止まるので、この 40 行は残る(macOS の扱いは [#271](https://github.com/Yuki-Maeda-valour/workflow/issues/271) が確かめる)。原因は環境で違う。
      - Mac(GNU coreutils 9.12。直す前〈2026-10-30〉の記録): `/proc` が無く、`/dev/fd` の別名で `cp: skipping file '/dev/fd/3', as it was replaced while being copied` になる。書き込みの上限の有無には関係しない。
        - この文言は `cp` を直接起動したときのもの。補助は直す前も、`cp` を起動する前の別名の確認(device 番号の食い違い)で止まっていた(終了値 33・`REASON=runtime-unavailable`)。
      - Linux(Debian trixie・GNU coreutils 9.7。直す前〈2026-10-30〉の記録): 書き込みの上限を付けた `cp -aL` が `SIGXFSZ` で止まり、38 行が落ちる。直した後は、復元系のケース(`--only J1,…,J10,B10,B12,G7,M6`)の FAIL が 0 件になった(PASS 198 件)。
      - `J8` は、非 UTF-8 の名前を APFS が作れないことも重なり、Mac では 2 行多い。
    - `M17` の 4 行: 200 MiB の出力のテストが、外側の 90 秒で時間切れになっていた。
      - 2026-10-31 に [Issue #286](https://github.com/Yuki-Maeda-valour/workflow/issues/286) で直した。直した後の Mac の `M17` は 4 件 PASS で、3 回とも 3〜4 秒で終わった。直した後の Mac の FAIL は 40 行(`restore-taskmd` 系だけ)。
  - 修正前の Mac の FAIL 64 行(スイートを `GIT_CONFIG_NOSYSTEM=1` で回した基準。system 設定を有効のままの修正前の実行は、Issue #241 の 2026-10-26 のコメントで FAIL 812 件)のうち、`M11`・`M25` の 19 行と変異 `w` の 1 行(BSD 版の `sed` が原因)が直り、新しく落ちた行は無い。
  - 2026-11-02 に #301 で `J8` を省くようにした後の Mac の FAIL は 32 行(`B10` 2・`B12` 4・`G7` 1・`J1` 6・`J2` 8・`J3` 4・`J6` 5・`M6` 2)。`J8` の 8 行は数えない。その前は、前提が無いまま比べた 3 行(`元bytesへ復元`・`選択リンク文字列不変`・`Git呼出0`)が PASS になっていた。
- 品質コマンドの監督と検証用コピーの回帰テストを Mac で回す手順([Issue #239](https://github.com/Yuki-Maeda-valour/workflow/issues/239)):
  - 対象: `scripts/test_check_process.py` と `scripts/test_review_guard.py`。実プロセスと実 CLI(`start → take → seal → run-checks`)で、終了値 0 / 7 と出力の hash、親の終了・時間切れ・`TERM`・`INT`・`HUP`・プロセスグループの外へ移る子プロセス、検証用コピーの削除と保持を確かめる。
  - コマンド: リポジトリの最上位で次を実行する。`<scratch>` は記録を置く作業用のフォルダ。`-v` の結果は標準エラーに出るので、標準エラーもログへ送る。

    ```bash
    python3 -m unittest -v scripts.test_check_process scripts.test_review_guard 2>&1 | tee <scratch>/run.log
    ```

  - 必要環境: Python 3.10 以上・Git・`PATH` で選ばれる `bash` が 4.0 以上(実 CLI がまず `diff-snapshot.sh --precheck` を起動する。Mac 標準の `/bin/bash` 3.2 では止まる)。`command -v bash` と `bash --version` を記録する。
    - `TMPDIR` の指定は要らない。
    - GNU 系ツールは要らない。2026-10-31 の実行は、`PATH` で選ばれる `grep`・`sed`・`sort`・`find`・`realpath` が BSD 版のままで成功した。
  - 期待の件数(2 本の合計 146 件。`test_review_guard.py` 118 件・`test_check_process.py` 28 件):
    - macOS: `Ran 146 tests`、最後の行が `OK (skipped=13)`。飛ばし 13 件はすべて `Linux 専用: `(`CheckProcessLinuxTest` 11 件・`CheckLifecycleTest` 2 件)。成功 133 件。
      - `skipUnless` の付け方から数えた値で、Mac では未確認。Mac で回したら実数に直す。
    - Linux: `Ran 146 tests`、最後の行が `OK (skipped=13)`。飛ばし 13 件はすべて `macOS 専用: `(`CheckProcessDarwinTest` 9 件・`CheckLifecycleTest` 3 件・`CliProcessLifecycleTest` 1 件)。成功 133 件。
      - 2026-11-19 に Linux(Git 2.56.1・Python 3.10.12)で回して確かめた。
  - 所要時間の目安: 4〜5 分(2026-10-31、macOS 26.6.2 / arm64 の 4 回の実行で 250〜276 秒)。
  - 数え方:
    - `grep -c "skipped 'Linux 専用: " <scratch>/run.log` と `grep -c "skipped 'macOS 専用: " <scratch>/run.log` で、OS ごとの飛ばしを数える。
    - 最後の行と `Ran N tests` の N を記録する。成功の数は、N から飛ばしを引いた数。
    - 1 件のテストの中で複数の通り方(`TERM`・`INT`・`HUP` など)を順に回すものは、1 件と数える。
    - 最後の行の `failures=` は、落ちた `subTest` を 1 回ずつ数える。落ちたときは、`failures=` の数と、落ちたテストの名前と `subTest` の値の両方を記録する。
    - `Linux 専用: ` の飛ばしを、Mac の成功の根拠にしない。
  - テストの領域の名前(頭が `wf-proc-test-`)は、次のクラスのテストが起動するプロセス(実 CLI・anchor・品質コマンドとその子プロセスと孫プロセス・無関係なプロセス)のコマンド行に入る: `CliProcessLifecycleTest`・`CheckLifecycleTest`・`CheckProcessDarwinTest`・`CheckProcessCommonTest`。実行の後に `ps -axww -o pid=,pgid=,command= | grep -F wf-proc-test- | grep -v grep` を実行し、出力が無いことを確かめる。
    - 次のプロセスのコマンド行には入らないので、この確認では見つからない: `prove()` など、製品の置き場(`check-process.py` のパス)・品質コマンドの引数・`TMPDIR` のどれにもテストの領域を使わない `run-checks` が起動する anchor と品質コマンド、製品が中で短く起動する `grep`。
    - ただし、`ReviewGuardTest` の次の 10 件の `run-checks` は、anchor(Linux では監督)と品質コマンドがこの確認で見つかる。
      - `test_cli_run_checks_keeps_exit_codes_and_output_hashes`・`test_run_checks_clean_copy_commit_starts_no_background_maintenance`。
      - #368 で足した 8 件: `test_run_checks_keeps_masked_output_of_failed_command_only`・`test_run_checks_keeps_last_mebibyte_from_a_line_start`・`test_run_checks_keeps_output_of_timed_out_command`・`test_hold_checks_keep_output_out_of_pr_evidence_and_task_record`・`test_run_checks_all_pass_keeps_receipt_shape_and_writes_no_output`・`test_run_checks_masks_real_path_of_copy_under_linked_tmpdir`・`test_run_checks_notice_lines_stay_one_line_each`・`test_run_checks_keeps_masked_output_within_one_mebibyte`。
      - この 10 件は、品質コマンドの引数にテストの領域のパスを渡し、`TMPDIR` もテストの領域に置く。
      - anchor と Linux の監督のコマンド行は、品質コマンドの引数をそのまま含む。Linux の監督のコマンド行は、出力の置き場(`TMPDIR` の下)の `--result` のパスも含む。
    - ただし、`ReviewGuardTest` の `test_run_checks_inside_reviewed_code_does_not_create_bytecode` の `run-checks` は、anchor(Linux では監督)だけがこの確認で見つかる。品質コマンドは見つからない。
      - このテストは、製品をテストの領域へコピーし、コピーした `review-guard.py` で `run-checks` を回す。
      - `review-guard.py` は、自分と同じフォルダの `check-process.py` を使う。
      - anchor と Linux の監督のコマンド行は、その `check-process.py` の絶対パスを含む。
    - ただし、`ReviewGuardTest` の `test_run_checks_keeps_empty_output_of_command_that_cannot_start` の `run-checks` は、anchor(Linux では監督)だけがこの確認で見つかる。
      - 品質コマンドは、テストの領域の中の無いパスなので起動しない。anchor と Linux の監督のコマンド行は、そのパスをそのまま含む。
    - `ReviewGuardTest` の `test_run_checks_refuses_used_output_paths_before_running` の `run-checks` は、コマンドを流す前に止まるので、anchor も品質コマンドも起動しない。
    - #368 で足したテストの並びは、Linux で 1 件ずつ回しながら確かめた(2026-11-06)。macOS の並びは未確認。
      - 品質コマンドはすぐ終わるので、上の `ps` を繰り返すだけでは捕まえにくい(8 件中 2 件)。`/proc/<pid>/cmdline`(`ps` の `command` と同じ中身)を続けて読むと、8 件とも見つかった。
  - anchor の消失を確かめるテストは、プロセスグループに `TERM` を無視する子プロセスを置く。上の「品質コマンドの監督」の限界のとおり、anchor が失われた後にプロセスグループの全員が `TERM` で終わると、診断の文が `Operation not permitted` に替わるため。
  - 時間切れ・停止の信号を確かめるテストの、`TERM` を無視する子プロセスは、`SIGKILL` で止まることを確かめるために置く。
  - #289 で直した不具合の回帰テスト(`CheckProcessDarwinTest` の `test_issue289_term_obeying_timeout_is_timed_out`・`test_issue289_term_obeying_parent_signal_is_interrupted`):
    - プロセスグループの全員が `TERM` で終わる品質コマンドで、時間切れは `timed_out` が真になることを確かめる。検証の親への `TERM`・`INT`・`HUP` は `Interrupted`(`終了通知 N を受けた`)になることを確かめる。
    - どちらも、anchor が `SIGKILL` まで残る(anchor の終了値が `-9`)ことを確かめる。
    - 読み口を先に閉じる形(直す前)へ戻ると、回収の失敗(`Operation not permitted`)で落ちる。
    - 直す前(v4.28.3)の再現の実測(2026-10-31、macOS 26.6.2 / arm64、`run_command(..., method='posix')`): `grace=.05` で、`time.sleep(3)` を期限 0.3 秒で 3 回中 3 回。`TERM`・`INT`・`HUP` で各 1 回中 1 回。時間切れと停止の信号で 25 回中 25 回(CPU に 16 本の負荷をかけても 25 回中 25 回)。`grace` が 0.2 秒で 8 回中 8 回。
  - Linux の後始末の順のテスト(`CheckProcessLinuxTest` の `test_posix_term_obeying_command_keeps_anchor_until_kill`): Linux は、終了済みの一員だけが残るプロセスグループへの `SIGKILL` を拒まないので、anchor の終了値で順を確かめる。直す前は 97、直した後は `-9`。
  - #292 で直した不具合の回帰テスト(`ReviewGuardTest` の `test_run_checks_clean_copy_commit_starts_no_background_maintenance`):
    - 詰め直しが必ず起きる中身で `run-checks` を回し、検証用コピーの `.git/objects` が変わらないことを確かめる。
      - 中身は、blob(ファイルの中身のオブジェクト)の名前が `17` で始まるファイル 28 個。
      - 品質コマンドが 3 秒の間、検証用コピーのパックの有無と `.git/objects/17` の数を見る。
    - 受領書の終了値 0、`run-checks` の終了値 0、検証用コピーと出力の置き場が残らないことも確かめる。
    - Mac と Linux の両方で動く(飛ばしの印を付けない)。
    - 直す前(v4.28.4)は落ちる。落ちる理由は次のどれか。
      - 受領書の終了値 5: 品質コマンドの起動の時点で、保守処理がもう詰め直していた。
      - 受領書の終了値 4: 品質コマンドが見ている間に、詰め直しが始まった。
      - `run-checks` の終了値 2: 検証用コピーの削除が `Directory not empty` で落ちた。
    - 直す前の実測(2026-10-31): Mac(Git 2.54.0〈Apple Git-157〉)と Linux の容器(Ubuntu 22.04・Git 2.51.0)で各 3 回中 3 回、受領書の終了値 5 で落ちた。
    - 受領書の終了値 3 は前提の崩れ(`.git/objects/17` が 28 個より少ない)。黙って通らない。
  - 結果は Issue #239 に記録する。
- 無人ループとシェルの回帰テスト一式は引き続き Linux 専用。Linux 上の Darwin スタブの成功や Linux 専用テストの skip は、macOS の成功根拠にしない。
- 読み取り専用の診断(`diagnostic-*.py`)の Python のテストを Mac で回す手順([Issue #303](https://github.com/Yuki-Maeda-valour/workflow/issues/303)):
  - 対象: `scripts/test_diagnostic_*.py` と `scripts/test_secret_profiles.py`。
  - コマンド: リポジトリの最上位で、discover の形(`python3 -m unittest discover -s scripts -t scripts -p <ファイル>`)で回す。
    - dotted の形(`python3 -m unittest scripts.<名前>`)では、テストの補助 `diagnostic_test_support.py` を読み込めない。どの OS でも同じ。
  - 環境:
    - GNU grep を `PATH` の先頭に置く。無いと、診断を起動するテストの多くが `runtime-unavailable` で落ちる。
    - `PATH` で選ばれる `bash` を 4.0 以上にする。テストの準備が `implement-guard.sh take` を起動するため。Mac 標準の `/bin/bash` 3.2 では落ちる。
  - `TMPDIR` は、既定(`/var/folders/…`)でも、物理パスでも、長いパスでもよい。
  - 非 UTF-8 の名前の小さな試し(`subTest`。1 つのテストの中の小さな試し)は、APFS(macOS のファイルシステム)が名前を作れないので省かれる。`-v` を付けて回すと、理由の文 `このファイルシステムは非 UTF-8 の名前を作れない(EILSEQ。macOS の APFS など)` が出る。
  - これはテストでの確かめで、上の「設定を戻さずに使う診断」の「新しい診断の macOS 実機は未確認」の確認には数えない。

再確認は使い捨てリポジトリで次の順に行う。

1. 実機の OS 版、`command -v bash`・`bash --version`、GNU のツールの実行パスと版を記録し、PATH を選ぶ。
2. scratch リポジトリで do-task の事前検査 → snapshot(新規出力親 1 階層・複数階層・既存 symlink 拒否) → guard の `take` / `compare` / `cleanup` を確認する。create-task の保存先 resolver と本文 digest も scratch で確認する。system 設定は有効のまま(`GIT_CONFIG_NOSYSTEM` を指定しない)で確かめ、`take` が終了値 0 で通ること、`snapshot/config-origins.txt` に Apple Git の追加の設定の行があることも見る。
3. 標準 bash では do-task の bash 要件が明示されること、標準・導入 bash の両方で loop が Linux 専用エラー rc 20 となり、状態生成・git 操作・ホスト起動がないことを確認する。macOS 上で loop 本体や loop-selftest の成功は要求しない。
4. 品質検証(手順 4〜6)は、上の「品質コマンドの監督と検証用コピーの回帰テストを Mac で回す手順」のコマンドで確かめられる。Python の版も記録する。手で行う確認は、回帰テストで足りないとき(新しい OS 版の初回など)の補助として残す。手で行うときは、同じ scratch で [review-protocol.md](review-protocol.md#reviewcommit-照合) の `start` → `take` → `seal` → `run-checks` を行う。終了値 0 と 7 の計画で、終了値と出力の hash が保たれることを確認する。
5. 次に、3 秒で自己終了する子プロセスを作る品質コマンドと、外側の scratch に印を書く後続コマンドを計画へ入れる。`--timeout 1` で、元のプロセスグループが消えてから戻ること、後続の印が無いこと、コピーが削除されることを確認する。通常終了した親が子プロセスを残す場合も、次のコマンドと重複しないことを確かめる。
6. 子プロセスの起動を確認してから、検証の親へ `TERM`・`INT`・`HUP` をそれぞれ送る。プロセスグループの停止、コピー保持、後続未起動、終了値 2 を確かめる。この確認で起動した処理は、失敗時も自分で終了・回収する。

実機がなければ「実施不能(実機なし)／未確認」と記録し、上記の手順を引き継ぐ。
