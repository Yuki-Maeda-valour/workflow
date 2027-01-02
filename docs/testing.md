# テストの流し方(詳しい説明と時間の記録)

結論: 全回帰テスト(回帰テストをすべて流すこと)は `python3 -B scripts/run-all.py` の 1 つのコマンドで流す。
- 要点は [AGENTS.md](../AGENTS.md) の「検証」の節にある。この文書は、詳しい説明・決まり・時間の記録を持つ。
- 以前は、6 つのコマンドを別々に同時に始めていた。unittest は CPU の数の半分、loop-selftest は 4 分の 1 の枠(同時に動かすプロセスの数)を別々に持ち、先に終わった側の枠を、ほかが使えなかった。

```mermaid
flowchart LR
  RT[run-tests.py] --> U[run_units.py 共通の処理]
  RL[run-loop-selftest.py] --> U
  RA[run-all.py] --> U
  RA --> RT
  RA --> RL
  RC[run-all-container.sh] --> RA
```

## Rust の開発と検査(段階 0a)

Rust の検査は、既存の全回帰テストとは別に流す。段階 0a([Issue #442](https://github.com/Yuki-Maeda-valour/workflow/issues/442))で開発用の土台を作り、段階 0b([Issue #443](https://github.com/Yuki-Maeda-valour/workflow/issues/443))から入口と実行ファイル 3 本を同梱する。CI(変更を送るたびに自動で検査する仕組み)も、このソースの検査を続ける。
利用者向けの試し方と必要環境は [runtime-requirements.md](../plugins/dev-workflow/skills/do-task/references/runtime-requirements.md#rust-版を試す条件段階-1b) にある。
段階 1a([Issue #448](https://github.com/Yuki-Maeda-valour/workflow/issues/448))で検査した `resolve-task-dir` を、段階 1b([Issue #450](https://github.com/Yuki-Maeda-valour/workflow/issues/450))で配布する。共通入口・既存の呼び出し元・導入後の検査は、下の「段階 1b の配布と導入の検査」にある。

### Rust 1.99.1 の導入と外部の出力先

- `rustup`(Rust の版を入れて管理する道具)が無ければ、[Rust 公式の導入手順](https://rust-lang.org/tools/install/)で開発者が導入する。利用者への自動導入は加えない。
- [AGENTS.md の Rust の検査](../AGENTS.md#rust-の検査段階-0a)に、`rustup toolchain install 1.99.1` と、必要な `rustfmt`・`clippy` を入れるコマンドを置く。`native/rust-toolchain.toml` が使う版を選ぶため、全体の既定の版は変えなくてよい。
- Rust のビルドと依存の管理には Cargo を使う。依存の版を固定する `native/Cargo.lock` を共有し、ビルド・clippy(よくある誤りの検査)・テストに `--locked` を付ける。
- `CARGO_TARGET_DIR` は、リポジトリの外の空のフォルダにする。`mktemp -d` で作る例は `AGENTS.md` にある。`TMPDIR` を変えている場合も、作られる場所がリポジトリの外か確かめる。
- `native/target/` は無視する設定だが、通常の出力先には使わない。既存テストがコピーしたり走査したりする対象へ、ビルドの生成物を混ぜないため。
- `native/` の新しいソースは、Git の追跡対象に加えてからビルドする。入力の計算は Git の一覧を使う。Git が無い・一覧が取れない・空の場合はビルドを止める。
- `native/ci/build.py` は `CARGO_TARGET_DIR` を使い、未設定なら `RUNNER_TEMP/native-ci` を使う。どちらも指定が無ければ止める。リポジトリ内の出力先も拒否する。
- `RUSTFLAGS` などでビルド設定を上書きしない。最適化と絶対パスの置き換えは `native/Cargo.toml`・`native/.cargo/`、CI の設定は `native/ci/` に置く。

### 必須の検査と実行ファイルの指定

- コマンドの一覧は [AGENTS.md の Rust の検査](../AGENTS.md#rust-の検査段階-0a)にある。書式・clippy・Rust テスト、CI の定義と補助、配布物と比較の補助のテストをすべて流す。
- `native/ci/build.py test` は `native/ci/scripts/test_native_ci.py` を流す。Rust のビルドをせず、CI の補助を検査する。
- `scripts/test_native_distribution.py` と `scripts/test_support_native.py` は、既存の `scripts/run-all.py` にも自動で集められる。形式や比較の補助の検査にはテスト用の作り物を使う。
- 段階 0b では配布物を必須にし、`scripts/test_native_launch.py` で実際の配布物も起動する。これらの検査に Cargo は不要だが、配布物 3 本の欠落は失敗にする。
- 今回のソースから作った実行ファイルの検査は、`DEV_WORKFLOW_TEST_NATIVE_BINARY` にその実体を指定し、`native/ci/check_probe.py` と `native/ci/check_resolve_task_dir.py` で流す。配布した版の起動確認とは分ける。
  - 未設定・空文字・不在・実行不能は失敗にする。検査を飛ばさず、配布済みの実行ファイルへも切り替えない。
  - `check_probe.py` は `--version`・`--help`・`probe --json`・`probe --self-sha256` の出力と終了コードを確かめる。不正な引数の拒否、実行 CPU、自己の SHA256(内容の違いを確かめるための値)、作業フォルダの無変更も確かめる。
  - `check_resolve_task_dir.py` は、下の「タスク保存先の比較(段階 1a)」の条件で旧版と比べる。
  - `source_input_hash.py` で現在のソース入力を独立に計算し、`probe --json` の `source_input_sha256` と比べる。
- `run-all.py` は Cargo と `native/ci/` の検査を実行しない。`run-all-container.sh` も Cargo や外部ビルドの環境変数を渡さない。Mac で Linux 専用の全回帰テストを流さない。

### 共通の終了値と入出力の検査(C0a)

[Issue #453](https://github.com/Yuki-Maeda-valour/workflow/issues/453)の検査は、開発用ソースに追加した入出力の契約を確かめる。
配布物、C0bのファイル保護・上限、C0cの子プロセス監督の検査を完了したとは扱わない。

- `cargo test --locked` は、C0a時点で通常のRustテスト44件と、実プロセスを使う検査1件を実行する。4種類のCIでも同じコマンドを必須にする。
- `native/crates/core/src/output.rs` は、全256種類の終了値、無出力、非UTF-8とNUL、部分書込み、0バイト書込み、書込みと `flush` の失敗を検査する。
  - 途中の出力失敗を無視しても終了1になることを確かめる。後続出力の禁止と、診断の出力先・字面・回数も確認する。
  - 固定長バッファの範囲、短読、EOF、入力エラーを確認する。`Interrupted` も再試行せず返し、コマンドが専用の終了値を選べることを確かめる。
- `native/crates/cli/src/main.rs` は、登録表を通した引数と入出力の受け渡しを検査する。既存コマンドの引数・出力・終了値・無変更の検査も維持する。
- `native/crates/core/tests/command_io.rs` は、`harness = false` で登録した同じテスト実行物を子として起動する。外部サービスや孫プロセスは起動しない。
  - 子は標準出力・標準エラーを明示的な `BufWriter` で包む。改行のない途中出力を両方受け取るまで、親は入力を送らない。子が終了していないことも確認する。
  - 親は非UTF-8とNULを含む入力を送り、最終出力の生バイトと終了237を厳密に比較する。シグナル終了は合格にしない。
  - 途中出力の受信と子の終了待ちには、共通の20秒の期限を設ける。各出力の後半は最大128バイトまで読み、余分な出力を受理しない。
  - 失敗・時間切れでも直接の子へ `kill` と `wait` を行い、読取りスレッドを回収する。このテスト用の後片付けを製品の子プロセス監督とは扱わない。
- 今回作った実行ファイルで `check_probe.py` と `check_resolve_task_dir.py` を実行する。Linuxでの既存714件の比較と、下のMacで省略を許す条件を維持する。
  - `scripts/support_native.py` は変更しない。#448の承認済みの差を別コマンドへ広げず、通常の比較条件と比較補助のテストを維持する。
- PR前の全回帰テストは、管理担当が他の編集・検証を止めて単独で流す。最新mainを含む最終SHAと結果をPR本文へ記録する。
- その公開SHAに対するLinux・Macの必須CIの成功を確認してからマージする。手元のRust検査をPR用CIの成功と扱わない。
- C0aのMac実機と最低OSでの動作は未確認。MacのCI実行環境と、利用者の実機・最低OSでの実測は分けて記録する。

### 処理量と保持実体の検査(C0b)

[Issue #456](https://github.com/Yuki-Maeda-valour/workflow/issues/456)で、開発用の上限・保持実体・再検査を追加した。
#456では配布物を変えなかった。D2(#542)からは、上限の部品(`dev_workflow_core::budget`の`Budget`)を配る実行物の`environment-guard`が使い、保持実体の部品(`dev_workflow_platform::fs`)を`loop-state`が使う。C0cの検査は下の節に記す。#456の時点では、YAML解析・機密指定・状態走査は未着手だった(R4S #462 と S2L #468 で実装し、D2 から配る実行物に入っている)。
契約と後続の責務は [design.md](design.md#処理量と時間の上限保持実体の検査c0b)、公開APIは [native/README.md](../native/README.md#処理量と時間の上限保持実体の検査c0b)にある。

- `cargo test --locked` は、C0b時点で通常のRustテスト64件を実行する。C0aの44件を残し、予算4件・読取り10件・保持実体6件を加えた。
- 通常のテストに加え、`harness = false` の `command_io` と `held_file` を実行する。後者は次の経路を必須にする。

```text
cargo test --locked
  -> held_file
     -> python3 -B check_c0b.py --fixture 今回の held_file 実行物
        -> test_c0b.py の自己テスト19件
        -> 旧PythonとRustの53組 + 新APIの1件 = 54ケース
```

- 実行する `python3` は3.10系、利用者はroot以外を必須とする。CIのPythonは3.10.11。別の版・root・比較器の不在・起動失敗・検査失敗を合格にしない。
- 入口を単独で確認する場合も、今回ビルドした `held_file` の実行物を `--fixture` に渡す。製品CLIや配布した実行ファイルでは代用しない。
- `held_file` は180秒以内に比較器の終了を待ち、失敗時も直接の子を停止・回収する。比較器は既存の `support_native.run_command` を使い、比較ごとに10秒、Rustの接続1回に5秒の上限を付ける。製品用の子プロセス監督は追加していない。
- この経路は既存 `build.py` の `cargo test --locked` に含まれる。Linux2種・Mac2種の4環境で必須となる。CI定義と `build.py` を変更せず、既存の検査経路へ加えた。

#### 固定期待値と旧版の比較

- `native/ci/check_c0b.py` は、実際の `loop-state.py` の `Budget`・`open_dir_path`・`read_at` を呼ぶ。旧版とRustを同じ初期入力の独立コピーで動かす。
- 両方を、それぞれ固定期待値と比較してから互いに比べる。同じ誤りを返しても合格にならない。明示的な名前の再検査1件は新APIだけの検査として分ける。
- 接続の出力は、固定6キーのJSON1件と改行1個に限定する。キーは `case`・`outcome`・`body_hex`・`error`・`usage`・`deadline_unchanged`。本文の生バイト、失敗種別、OSのエラー番号、項目数とバイト数、期限の不変を確認する。
- 旧版の `Stop` は決めた文言・発生段階だけを対応させる。IOの例外型とOSのエラー番号も限定する。未知の例外、余分な出力、終了失敗、時間切れを正常な拒否に置き換えない。
- `scripts/support_native.py` は変更せず、既存の比較とファイル内容・種類・権限の記録を再利用する。C0bの失敗種別の比較は専用比較器に閉じ、#448の承認済みの差を広げない。
- 空・非UTF-8・複数ブロックの本文、上限の前後と等値、期限切れ、借用した予算の累積、親と末尾のリンク、権限、不在、FIFO・socketを検査する。
  - 総量の残りが1バイトでも65536バイトを要求するケースと、1 MiBを超えてloopの上限内に収まるケースを含む。
  - 開く前の差替え、読取り中の縮小・伸長・同長上書き・権限変更、親差替え後の旧本文、祖先の子だけが変わる条件を含む。
- 通常の一時ルートは準備時に物理的な絶対パスへ確定する。検査対象として作る意図的なリンクは解決せず渡す。
  - 途中変更は属性を控えた後や開いた後の境界に固定し、待ち時間で競合の位置を決めない。
  - 時刻のケースは先に `mtime` を固定する。保持実体の属性を控えた後に本文を書き換え、`mtime` だけを戻す。`ctime` の変化を最大2秒で確かめる。`ctime` 自体を任意値へ戻す検査ではない。
  - socketは作業場所を変えず、入力の下の短い相対名で作る。長い一時ルートでもOSのsocketパス長制限に当たらず、通常ファイルの拒否まで検査できる。
- 各コピーの処理直前・直後に、`dev`・`ino`・`mode`・`size`・`mtime_ns`・`ctime_ns` を追加で比べる。通常読取りで変わる `atime` は対象外である。
  - 特殊ファイル・権限制限の準備後から、後片付けで復元する前までを観察する。意図した変更はケースごとにパスと属性を限定し、ほかの属性を消して合格にしない。
  - 内容が同じでも、更新時刻だけの変更と、同じ権限・内容・更新時刻の別実体への置換を拒否する。移動した旧実体の識別情報も確認する。
- `native/ci/test_c0b.py` の自己テスト19件は、誤った本文・消費量・失敗種別・段階・JSON形式・終了失敗などを拒否する。長いsocketパス、時刻だけの変更、別実体への置換、権限復元前の変更検出も含む。
- Rustの単体検査では、短読・割込み・途中IOエラー、整数の桁あふれ、初回拒否後の再使用禁止も確かめる。接続の前後では開いた識別子の数と内容が戻ることを確認する。
- Macで実在する非UTF-8名の作成が `EILSEQ` または `EINVAL` で拒否された場合だけ、そのケースを理由付きで未実施と記録する。それ以外の拒否条件や比較を緩めない。

C0bのMac実機と最低OSでの動作は未確認である。別OS向けの型検査、CI、利用者の実機確認は分けて記録する。
公開前の全回帰テストとPR用必須CIは、最終の公開SHAで別途確認する。上の検査経路の説明や手元での合格は、その成功やマージ済みを示すものではない。

### 単一子の実行と回収の検査(C0c)

[Issue #458](https://github.com/Yuki-Maeda-valour/workflow/issues/458)の専用比較は、新APIの保証と旧版の一致を分けて確かめる。
契約は [design.md](design.md#単一子の実行と回収c0c)、公開APIは [native/README.md](../native/README.md#単一子の実行と回収c0c)にある。

```text
cargo test --locked
  -> child_process (harness = false)
     -> python3 -B check_c0c.py --fixture 今回の child_process 実行物
        -> test_c0c.py の自己検査33件
        -> 新APIの固定期待 + 適用できる旧run_gitとの比較
```

- `native/crates/core/Cargo.toml` の `child_process` は、この経路を必ず実行する。Python3.10系・非rootを要求する。検査の不在・失敗・外側timeoutを省略して合格にしない。
- 単独の再確認は `native/` で `cargo test --locked -p dev-workflow-core --test child_process` を使う。製品CLIや配布した実行物では代用しない。
- `native/ci/build.py` の `cargo test --locked` に含まれるため、Linux2種・Mac2種のCIで必須となる。CI定義や既存のprobe・保存先比較を置き換えていない。
- 2026-11-09のLinux実装検証では、通常のRustテスト80件、C0c専用305ケースと比較器25件が成功した。C0aの入出力、C0bの54ケースと比較器19件、保存先比較714件も維持した。
  - C0cのPR用必須CIは、この実装検証時点では未実行である。4環境へ検査を必須化したことと、実際の成功は分ける。Mac実機・最低OSでの動作は未確認である。

#### 返却直後の回収確認

- 検査用の接続は、各 `run_child` 返却直後に標準入出力で通知・応答を行う。外側の検査は接続が生存中に実PIDの不在を測る。応答が届くまで、接続は次の実行や終了へ進まない。
- 同じ予算を2回使う `borrow-twice` は両回を確認する。終了状態だけから不在を作らず、接続終了後のOSによる回収を製品の回収成功に混ぜない。
- 途中flushの検査は、C0aの `CommandIo` から `ready` を受けた後に入力の続行を許す。子と接続が生存中であることを確認し、最後の生bytesと終了237も比較する。
- パイプを保持する孫と、パイプを閉じて生きる孫を分ける。製品返却時に直接子は不在、孫は生存していることを確かめる。孫は検査の `support_proc` で別に停止・回収する。
- 外側の実行は `support_native.run_command` を使う。通常ケースは15秒、途中flushの外側は12秒、Cargoの接続全体は360秒を上限にする。この検査用監督を製品APIへ持ち込まない。

#### 固定期待・旧版比較・誤合格の拒否

- 全256種類の数値終了、SIGTERM/SIGKILLとの区別、空・NUL・非UTF-8・複数パイプ容量の入出力を比較する。stdin詰まり、EPIPE両方針、出力別上限の直前・等値・超過、予算の事前消費と連続使用も含む。
- 消費量と途中出力の固定値は、短い1回の書き込みか受信確認で順序を決める。実pipeの途中送信長はOS依存のため、固定入力長未満・早期閉鎖・方針別結果を検査する。内部検査では短い書き込み2回後のEPIPEで送信量2を厳密に確かめる。
- Rustの内部検査はsetup/poll/read/write/wait/killの故障、再試行、取消、consumer拒否、最初の原因と回収失敗の保持を確かめる。cleanup期限後の例外は初回確認・必要なKILL・直後確認だけとし、待機やEINTR/EAGAINで期限を越えた後の追加OS操作0も確認する。
- 非再試行のwait失敗後の追加OS操作0、回収済みの子へ信号を送らないこと、未回収 `Child` のPID・親パイプ閉鎖・呼出元の明示waitを確認する。
- 旧版比較8ケースは、実際の `loop-state.py::run_git` を変更せず呼ぶ。双方を固定期待と比べた後で互いに比較する。旧loopの総量超過は加算前に拒否する。新APIだけの取消・回収型などを旧版互換とは記録しない。
- 長い物理一時パス、空白・日本語のcwdを通常入力として使う。短いパスへ回避しない。非UTF-8の実在cwdと実行物も旧版・Rust・固定期待へ一致させる。
  - `git` 固定の旧関数には、同じ実行物を指すリンクを使う。検査用実行物が `-C` を適用し、両者の作業フォルダを同じにする。Popenの観測用差替えは、引数を変えず実Popenを呼び、終了状態だけを記録する。
  - Macで実在名の事前作成が `EILSEQ` になった場合だけ、当該ケースを理由付きで未実施にする。作成できた入力の差は許可しない。本文の非UTF-8は省略しない。
- 入力の種類・権限・内容・リンク先と `dev`/`ino`/`size`/`mtime`/`ctime` を実行前後で比べる。通常読取りで変わる `atime` だけを対象外にする。
- 最終観測は終了0・stderr空・JSON1件に限定する。全階層の余分・欠落・重複キー、整数へのbool混入、誤ったstatus・bytes・原因・errno・消費量・入力量・回収状態を拒否する。
- 自己検査33件は、両版同じ想定外失敗・両版timeout・入力変更・旧版だけの起動失敗と誤bytesを拒否する。未回収、返却後の自然終了、連続実行1回目の未回収も成功へ変えない。
  - #469で8件を足した。
  - 子のPID(プロセスの番号)の記録が無いまま返却されたとき、`FileNotFoundError` ではなく、理由(記録のファイルの名前・計画を送る直前から返却の通知までのミリ秒・`execution_ms`)を含む `ValueError` で落ちることを確かめる。記録が無いこと以外の読み取りの失敗は、そのまま上へ出ることも確かめる。
  - 子が記録を書くまでの時間の値の欠落と余分も拒否する。
  - 子(`--child`)と接続の中継(`--fixture-driver`。計画を検査用の実行物へ渡し、返却の通知に答えるPythonのプロセス)の経路が、重いモジュールを読むことを拒否する。
  - 期限の4ケースの値が2000ミリ秒でないこと、回収の期限との差が1000ミリ秒未満であることを拒否する。`C0c 記録までの時間:` の要約の行の字面も固定する。

公開前の全回帰テストは管理担当が他の編集・レビュー・検証を止めて流す。最新mainを含む最終SHAと結果をPRへ記録する。
同じSHAの `pull_request` イベントでLinux・Macの必須CIがすべて成功したことを確認する。手元の検査や `push` イベントの成功で代用しない。

#### 期限のケースと全体の上限(#469)

- [Issue #469](https://github.com/Yuki-Maeda-valour/workflow/issues/469)で、期限の4ケースの期限を2000ミリ秒に、比較全体の上限を360秒にした。ケースの数・観点・失敗の検出と、製品のコードは変えていない。
- 期限の4ケースは `deadline-close-outputs`・`deadline-output`・`stdin-stall`・`grandchild-holds-pipe` である。期限の時点で、子が狙った状態(出力を閉じる・パイプを持つなど)にいることを前提にする。

起きたこと:

- Mac IntelのCIで、期限500ミリ秒の `deadline-close-outputs` と `deadline-output` が、返却の通知の時点で子のPIDの記録が無く、`FileNotFoundError` で落ちた。落ちた回は4回である。
  - [run 42903347183](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/42903347183)のattempt 1・2(`deadline-close-outputs`)、[run 42661324232](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/42661324232)と[run 42661301486](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/42661301486)(`deadline-output`)。
- 比較全体の180秒の上限に当たった回も1回あった([run 42670836970](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/42670836970)。`C0c checker timed out`)。

原因:

- 検査用の実行物は、計画を読んで解釈した後に期限の起点(`started`)を取り、その後に子を起動する。
- 子は、使わない重いモジュール(`unittest`・`unittest.mock` など)を読んでから、PIDの記録を書いていた。子は期限の起点の後に起動するので、読む時間の分だけ記録が遅れた。
- 接続の中継も同じモジュールを読んでいた。中継は読み込みを終えてから検査用の実行物を起動して計画を送るので、この読み込みは期限の起点より前に終わる。各ケースの時間を延ばしていた(比較全体の上限に関わる)。
- 手元のLinux x86_64で、1つのCPUに負荷のPythonを8本置くと、同じ `FileNotFoundError` で落ちた。子が記録を書く前に期限が来て、製品は契約どおりに子を止めて回収していた。
- Mac Intelの落ちた回も、記録より先に期限が来たためと推測する。遅い機械だけで散発的に落ちたことが根拠で、Mac Intelでは未確認である。落ちた回は最終観測を読む前に止まり、製品が返した値が記録に無い。

直したこと:

- 子(`--child`)・旧版比較の起動の入口(`--c0c-child`)・接続の中継(`--fixture-driver`)・途中flushの中継(`--stream-driver`)の経路では、重いモジュールを読まない。
  - 判定は `check_c0c.py` の `main()` の振り分けと同じ条件である。比較器として読み込んだときは全部を読む。
- 期限の4ケースの期限は、定数 `DEADLINE_CASE_MS`(2000ミリ秒)にした。
- 比較全体の上限は360秒にした(`native/crates/core/tests/child_process.rs`)。時間切れの失敗扱いと、子の停止・回収は変えていない。
- 子を起動したケースで、記録が無いまま返却されたときは、理由と時間を含む `ValueError` にする。失敗のまま扱い、待ち直しもやり直しもしない。
  - 文には、記録のファイルの名前・計画を送る直前から返却の通知までのミリ秒・`execution_ms` が入る。
  - 製品が期限まで待ったなら、このミリ秒は `execution_ms` 以上になる。未満なら、期限より前に返ったことになる。
- 子が記録を書くまでの時間を測り、最後の `C0c: … 成功` の行の直前に、`C0c 記録までの時間:` の要約を1行出す。

要約の行の意味:

- 起点は、接続の中継が計画を送り終えた時点である。検査用の実行物が期限の起点(`started`)を取る時点とほぼ同じか、それより前になる。大きい計画では、解釈の分だけ前になる。
- 小さい計画では、中継が時刻を取るまでの遅れの分だけ、値が小さくなりうる。
- 終わりは、子が記録を書いた時点(記録のファイルの更新時刻)である。
- 値は表示だけに使い、合否には使わない。子を起動したケースで値が無いことと、起動しないケースで値があることだけは失敗にする。
- 値は、入力なしと入力ありの2組に分ける。入力ありの4ケース(`echo`・`stdin-stall`・`epipe-reject`・`epipe-close`)は60万字の計画を持ち、検査用の実行物がそれを読んで解釈する時間が値に入るためである。

値の根拠と実測:

- 修正前は、2026-11-09〜11の25のrun(再実行を含む27の実行回。C0cを含む回だけ)を集計した。
  - Mac Intelは27回のうち2回が、C0cより前のtask-digestの比較の時間切れ(#465で直した件)でC0cに届かなかった。
  - Mac IntelはC0cまで届いた25回のうち、成功20回・失敗5回だった。
  - 成功の所要は、最小93.3秒・中央131.6秒・最大169.9秒だった。180秒に対する余裕は10.1秒だった。
  - ほかの3種類の機械は27回とも成功した。最大はLinux x86_64が86.0秒、Linux arm64が77.5秒、Mac arm64が81.4秒だった。
- 手元のLinux x86_64では、子が記録を書くまでの中央が、修正前は70〜76ミリ秒、修正後は39ミリ秒だった。
  - 1つのCPUに負荷8本で、修正前は落ち、修正後は305ケースと自己検査33件が通った(231秒)。
- 修正後は、[実装commit 2d40e1aのpush](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/42961347883)(attempt 1・9ジョブ成功)で、4種類の機械の値を読んだ。所要は、ログの `Running tests/child_process.rs` の行から `C0c: … 成功` の行までの時刻の差である。

| 機械 | C0cの所要 | 入力なし(件数・中央・最大) | 入力あり(件数・最大) | 期限のケース4件の最大 |
|---|---:|---|---|---:|
| Linux x86_64 | 36.1秒 | 291件・37.9ms・42.1ms | 4件・95.1ms | 94.0ms |
| Linux arm64 | 34.5秒 | 291件・30.2ms・34.1ms | 4件・115.4ms | 115.4ms |
| Mac arm64 | 32.3秒 | 289件・30.5ms・76.0ms | 4件・157.9ms | 157.9ms |
| Mac Intel | 48.2秒 | 289件・49.7ms・237.5ms | 4件・135.3ms | 112.6ms |

- 入力なしの件数は、最後の行のケース数から14を引いた数である。14は、子を起動しない9件・途中flushの1件・入力ありの4件である。
  - Macでは `P2:` の行が出て、最後の行のケース数が303になる。入力なしは303−14の289件である。
  - `P2:` の行は、MacのEILSEQ(非UTF-8の名前を作れないエラー)で、非UTF-8名の2ケースを流さなかったことを示す。
- 期限2000ミリ秒は、Mac Intelの入力なしの最大237.5ミリ秒の約8.4倍である。設計の条件は4倍以上である。
  - 入力なしの最大を使うのは、子の起動の道が全ケースで同じためである。
  - 入力ありの最大は4種類の機械の中で157.9ミリ秒(Mac arm64の `stdin-stall`)で、設計の条件の1000ミリ秒以下を満たす。
- 上限360秒は、修正前の成功の最大169.9秒の2倍以上(約2.1倍)である。修正後のMac Intelの48.2秒に対しては約7.5倍である。
- 公開するSHAのpush用とpull_request用のCIの値は、PRの本文に書く。この文書の版には、その版自身のCIの値を書けないためである。(#469 の時点の書き方。#495 から、作業ブランチでは push 用の CI は流れないので、PR の本文には pull_request 用の CI の値を書く。今の決まりは「4 種類の CI と成果物」の節にある)

### loop-state用の純粋部品の検査(R4S)

[Issue #454](https://github.com/Yuki-Maeda-valour/workflow/issues/454)の全15表209行を、[Issue #462](https://github.com/Yuki-Maeda-valour/workflow/issues/462)の固定入力へ対応づけた。
契約は [design.md](design.md#loop-state用の純粋部品r4s)、公開APIは [native/README.md](../native/README.md#loop-state用の純粋部品r4s)にある。

```text
cargo test --locked
  -> loop_state_profile (harness = false)
     -> python3 -B check_r4s.py --bridge 今回のテスト実行物
        -> test_r4s.py の自己検査20件
        -> 固定期待値・旧Python・Rustの3方向の比較
        -> Unicode全域・JSON境界・旧用途・入力の無変更
```

- リポジトリ直下で`python3 -m pip install -r requirements-dev.txt`を実行する。Cargoが起動する同じ`python3`へ入れる。Python 3.10系・Unicode 13.0.0・PyYAML 6.0.3・非rootを必須とし、不在・別版・失敗を省略して合格にしない。
- 単独の再確認は`native/`で`cargo test --locked -p dev-workflow-core --test loop_state_profile`を使う。`CARGO_TARGET_DIR`はリポジトリ外にする。公開CLIや配布済み実行物には比較用の入口を追加していない。
- 通常の純粋部品の比較は公開APIを使う。ノード観測だけは同じ内部ソースをテスト用接続から参照する。tag・文字番号・順序・aliasの同一性を比べ、使われない値の変化も検出する。
- 期待値は実行中の旧版から生成しない。固定期待値と旧Python、固定期待値とRust、旧PythonとRustを別々に比較する。原本634件の内容とSHA-256を保持し、追加ケースは別ファイルに置く。

| 対象 | 件数と確認内容 |
|---|---|
| 固定原本 | 634件。公開API571件とノード63件 |
| レビューで追加した境界 | 218件。109入力それぞれのprofile結果とノード結果 |
| 管理担当が追加した境界 | 56件。28入力それぞれのprofile結果とノード結果 |
| JSON保存の境界 | 4件。保存前の2個のsurrogateと保存・再読後の1文字を区別。保存前後を使う照合8件もRustと比較 |
| 他用途の旧結果 | 94件。`secret-profiles`88件とhost6件。Rustへの移植件数には含めない |
| 大小文字 | PythonとRustの内部テストで0〜0x10FFFFの全域を1419組の固定表と比較。公開matcherでも同値の全5716方向を比較 |
| 比較器の自己検査 | 20件。実装故障10種と、内部故障5種による子プロセスの非0終了を含む |

- 原本は`native/fixtures/r4s/cases.json`、追加は`regressions.json`と`manager-regressions.json`である。元表の対応と他用途・後続の責務も同じフォルダに保存する。入力はbytesの16進表現と文字番号の整数列で保持する。
- TABと合法な引用内TAB、複数の宣言、EOF、暗黙キーの旧1024文字条件、block末尾、flow構文、整数上限、非特定tagと改行を追加検査する。入力・タグ・構築結果のどれかだけの一致で合格にしない。
- 旧版の`Stop`等が包んだ原因は、入力IDごとの固定した例外の型・メッセージ・発生箇所・cause/contextと照合する。想定外の`RuntimeError`や`ValueError`をYAMLの正当な拒否へ変えない。両版が同じ不明な失敗を返しても不合格とする。
- 唯一の差は`approved-differences.json`の`constructor/merge_chain/1100`である。Python再帰上限による拒否とRust受理を別期待で比べる。scalar自己参照や任意の`RecursionError`を一括して認めず、#448の別用途の差も転用しない。
- 接続の実終了・stderr・時間切れ・JSONの形式を検査する。各比較batchの外側は120秒、Cargoからの全体は300秒を上限とする。これは検査用の停止条件であり、純粋APIの上限ではない。
- 長い物理一時パスを使い、入力の内容・種類・権限・リンク先・実体番号・サイズ・更新時刻を前後で比較する。通常読取りで変わる`atime`だけを対象外にする。状態保存は旧版のJSON境界検査だけであり、Rustの製品処理へは追加していない。
- `native/ci/build.py`の標準のCargoテストから、4機種のジョブ`quality`(#603の前は`build`)で必須実行する。`prepare`は同じPythonへ開発依存を入れる。`reproduce`や配布済み実行物の検査は、このCargo経路の代わりにならない。

2026-11-10のLinux実装検証では、上記の比較、書式・clippy・Cargoテスト・ビルド、既存の保存先714件、通常Pythonと新しいvenvでの規約検査が成功した。
実装commitは`c43b49efe91818c9217999052bfaf8c237a402f4`である。管理担当が単独で行った全回帰テストは1898.1秒で合格した。
unittestは2128件、失敗0・エラー0・skip44。loop3615・review345・implement360・diff983・guard1773はすべて失敗0である。
この時点でR4SのPR用必須CIは未実行であり、Mac実機・最低OSでの動作も未確認である。
文書更新と最新mainを含む最終SHAでは、全回帰テストと同じSHAのLinux・Macの`pull_request`必須CIを別途確認する。

### task-digestの比較(R4A)

#460の開発用実装は、旧Python・固定期待・Rustで正規化本文、値、生の入出力と終了値を比較する。
契約は [design.md](design.md#本文の正規化と確認用の値r4a-task-digest)、APIは [native/README.md](../native/README.md#本文の正規化と確認用の値r4a-task-digest)にある。

- `cargo test --locked`は、`cli`の`harness = false`の`task_digest`を起動する。引数なしの入口から`check_task_digest.py --fixture <今回のテスト実行物>`と自己検査`test_task_digest.py`を必須実行する。
- Python3.10系・非rootを要求する。実行物不在、0件、欠落、時間切れ、両側の想定外失敗、自己検査の失敗とskipを拒否する。配布済みの実行物へ切り替えない。
- 既存`test_task_digest.py`の37観点と16固定値、BASEの`sha256:21eefa756f838e54`を再利用する。BOM、改行、空白、フェンス内外と不正フェンス、可変ヘッダー、記録節、チェック行を比較する。
- 引数・非UTF-8のargv/パス・UTF-8不正・リンク・非通常ファイル・短読・途中失敗も比較する。端末幅は実PTYを使う。
- `COLUMNS`の4300/4301桁、符号、underscore、Unicode数字、先頭0を確認する。有効な`PYTHONINTMAXSTRDIGITS`の0・640・5000と各境界も固定期待と比較する。
- stat後/open後の通常ファイルとFIFOへの差し替えを同期する。交換が1回だけ行われたこと、元実体の読取り、fd解放を確認する。入力の本文・種類・mode・リンク先・実体番号・size・mtime・ctimeを比較し、通常読取りで変わり得るatimeは除く。
- UTF-8 strict/surrogateescapeとASCIIを使い、閉じたstdout/stderr、両出力不能、書込み・flush失敗を比べる。合成writerは実旧版との互換件数へ加えない。
- 承認済みの非同期stdin・バッファなし切断stdout・バッファなしLinux`/dev/full`は、通常一致件数と分けて双方の診断を固定する。旧例外のソース位置・種類・末尾も確認する。Linux以外の`/dev/full`は理由と件数を未実施として出す。
- `PYTHONUNBUFFERED`の固定49値と、代表11値×文字コード・実出力条件を別に確認する。各条件の欠落、余分な出力、別の例外、誤値、診断差、時間切れを自己検査で拒否する。

#### 比較全体の上限(#465)

- 比較全体の上限は900秒。通常の子実行は15秒、差し替え比較は通知待ちと応答後の待機にそれぞれ15秒を設ける。これらの期限、全比較件数、時間切れの失敗扱いと子の停止・回収は変更しない。
- [PR #464の検証](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/42806167952)(attempt 1)では、比較開始から合格までMac arm64は173.7秒、Linux x86_64は198.3秒、Linux arm64は176.7秒、Mac Intelは267.1秒だった。
- 旧上限300秒では、Mac Intelの成功実測に対する余裕は32.9秒だった。[同じSHAのpush](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/42806066674)と[マージ後mainのpush](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/42808207949)は、いずれもMac Intelで300秒の時間切れとなった。
- [#465](https://github.com/Yuki-Maeda-valour/workflow/issues/465)で900秒を採用した。成功最大実測の3.37倍で、余裕は632.9秒。失敗した回の完了時間は不明なため、600秒案より余裕を取る。Cargo検査自体の1800秒上限より短く、正常時の所要時間は増やさない。
- 比較器の並列化は行わない。共用入力と変更前後の検査を保つための追加設計を避け、今回の変更を全体上限に絞る。修正後のMac Intelの所要時間と余裕は、同じSHAのPR用CIで別途記録する。

#### 手元のLinux実装検証(2026-11-10)

実装commitは`1b75f044f0cd0bd5e6d6bff025ebc67867bb22b3`である。
Linux x86_64・Python3.10.12・通常利用者で、13項目の品質検査が成功した。
書式・clippy・Cargoテスト・開発/releaseビルド、workflowとCI補助、規約、既存テスト、今回のreleaseによるprobe/保存先比較、ソース入力の値を含む。

- 正規化本文・stdin・fileは各654件、引数325件、PTY54起動、ファイル操作30件、同期差し替え8起動、読取り2件、出力32件、閉じたstderr18件が成功した。これらは比較器が出した分類別件数である。
- 承認済み3条件は各3件の計9件、対照7条件は各3件の計21件が成功した。通常の一致件数と分ける。
- 合成writerは32条件であり、実旧版との互換件数へ含めない。環境設定の固定表49条件、実stdout/stderr165条件が成功した。
- 比較器の自己検査33件が成功した。専用比較の未実施は0件である。
- この手元実測はMac・Linux arm64・最低OS・実機、UTF-8/ASCII以外の出力文字コードの動作確認を含まない。

#### 4機種CIで必須となる経路

4機種のジョブ`quality`(#603の前は`build`)は、Python3.10.11と同じPythonへの開発依存を用意し、`quality()`の`cargo test --locked`で専用比較を必ず実行する。
`build.py test`、`reproduce`、配布物の検査はこの専用比較の代わりにならない。
上の手元実測はPR用CIの成功を意味しない。公開する同じSHAの`pull_request`必須CIと全回帰テストは、管理担当が別に記録する。

### R4Bの比較

#461のorigin判定とGit設定の確認値は、製品CLIへ未登録・未配布の開発用実装である。D2(#542)からは、端末の幅を読む部品(`stdout_columns`)を配る実行物の`environment-guard`が、印字できる文字の表(`r4b_support/unicode.rs`)を`loop-state`が使う。
[契約と承認済みの差](design.md#origin判定とgit設定の確認値r4b)、[専用部品と入口](../native/README.md#origin判定とgit設定の確認値r4b)を参照する。
Python3.10系・非rootを必須とし、今回のソースから作った検査用実行物を絶対パスで渡す。
通常の`cargo test --locked`だけでは、exampleの単体検査と旧版比較は完了しない。

リポジトリ直下で、同じPythonへ開発依存を入れてから実行する。出力先はリポジトリ外に置く。
次はLinux x86_64の例であり、他機種はその機械のRust対象名へ変える。

```bash
python3 -m pip install -r requirements-dev.txt
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && cargo test --locked -p dev-workflow-cli --example r4b_contract)
(cd native && cargo build --release --locked -p dev-workflow-cli --bin dev-workflow --example r4b_contract --target x86_64-unknown-linux-musl)
python3 -B native/ci/check_r4b.py --fixture "$CARGO_TARGET_DIR/x86_64-unknown-linux-musl/release/examples/r4b_contract"
python3 -B -m unittest discover -s native/ci -p 'test_r4b.py'
```

- `--fixture`の省略・空・相対パス・不在・実行不能・通常ファイル以外を拒否する。配布済み実行物やPATHへ切り替えない。
- 比較器の自己検査16件、変更していない旧版テスト46件、追加比較23件を実行する。0件・欠落・未実行・skip・時間切れ・想定外の失敗を合格にしない。
- 既存46件はorigin29件とdigest17件である。Python内部を差し替える元の検査は残し、Rust側の対応観測を追加比較で補う。
- 同じ物理入力で固定期待・旧Python・Rustを比べる。Git/SSHの引数・順序・stdin、出力全バイト・終了値を確認する。
- 入力の内容・種類・モード・リンク字面・mtime/ctime/dev/inoを前後で比べる。読取りで変わるatimeは除く。外部リンク先と隔離HOMEも対象にする。
- 文字コード設定14種で引数・診断・表示幅・パス材料・`--expect`を個別に固定する。通常のUTF-8一致を専用の差の許可へ渡さない。
- PTY(標準出力を端末につなぐ検査)は幅30/80と`COLUMNS`の優先順位を調べる。幅60の上書きも独立した期待値で確認し、CRLFを含む実バイトを比較する。
- originの10秒超のGit成功、各Git/SSHの10秒制限、直接子の生存/終了と孫のstdout/stderr保持の組合せを検査する。返却直後の直接子不在と、検査側での孫の停止・後片付けを確認する。
- Gitの不正UTF-8、書込み/flush故障、途中出力、診断先故障、権限、リンク、非通常ファイルを分ける。別例外・誤値・機密混入・誤った呼出列や入力変更を自己検査が拒否する。

この比較は実10秒の境界を含むため約9分かかる。短い自己検査16件の成功だけで全比較の代わりにはしない。
既存の比較器をまとめて確認するときも、各`test_*.py`は別プロセスで実行する。
`native/ci/test_task_digest.py`と`scripts/test_task_digest.py`を、同じPythonプロセスへ同じ名前で読み込まない。

#### 手元のLinux実装検証(2026-11-11)

実装commitは`afd8af1cf26c91fbec3a7ffb16df56d4d6274d53`である。
管理担当の確定5では、Linux x86_64・Python3.10.12・通常利用者で品質14項目がすべて成功した。

- R4B比較器12件、既存46件、追加23件が成功した。追加23件は542.248秒であり、設定別の複数条件を各テストの中で実行している。
- exampleの単体検査8件が成功した。
- C0b/C0c/R4S/task-digest/R4Bの比較器を別プロセスで実行し、それぞれ19/25/20/33/12件が成功した。
- 今回のreleaseによるprobeと保存先比較714件、規約検査のERROR 0・WARN 0も成功した。
- この記録はMac・Linux arm64・最低OS実機の動作、PR用CI、最新mainを含む最終SHAの全回帰テストの成功を意味しない。これらは未確認であり、後続工程で別に記録する。

CIの必須接続は [4 種類の CI と成果物](#4-種類の-ci-と成果物)の節と [CI入口の説明](../native/ci/README.md#r4bの必須比較と検査用実行物)にある。
R4Bの検査用実行物はCI内の転送だけに含め、配布用の`native-dist.tar`には含めない。

### R4Rの比較

#473のタスク本文の復元の内部部品のコマンド(`restore-taskmd`)は、製品CLIへ未登録・未配布の開発用実装である。D2(#542)からは、地域設定の書き換え(`coerce_c_locale`)を配る実行物の`environment-guard`・`loop-state`が使い、ファイルの種類の定数(`S_IFDIR`・`S_IFLNK`・`S_IFMT`・`S_IFREG`)を`environment-guard`が使う。
[契約とR4Rでは比べない4件](design.md#タスク本文の復元の内部部品r4r)、[部品と入口](../native/README.md#タスク本文の復元の内部部品r4r)を参照する。
Python3.10系・非rootと、Cコンパイラ(`cc`)を必須とする。`cc` が無ければ、比較器は省略せずに失敗する。
通常の`cargo test --locked`だけでは、exampleの単体検査と旧版比較は完了しない。

リポジトリ直下で実行する。出力先はリポジトリ外に置く。次はLinux x86_64の例であり、他機種はその機械のRust対象名へ変える。

```bash
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && cargo test --locked -p dev-workflow-cli --example r4r_contract)
(cd native && cargo build --release --locked -p dev-workflow-cli --example r4r_contract --target x86_64-unknown-linux-musl)
python3 -B native/ci/check_r4r.py --fixture "$CARGO_TARGET_DIR/x86_64-unknown-linux-musl/release/examples/r4r_contract"
python3 -B -m unittest discover -s native/ci -p 'test_r4r.py'
```

- `--fixture`の省略・空・相対パス・不在・実行不能・通常ファイル以外を拒否する。配布済み実行物やPATHへ切り替えない。
- 比べる配置は、一時フォルダの実体のパスに置く。`check_r4r.py` が開始時に、一時フォルダの置き場をリンクを含まないパスへ変える(`use_real_tempdir`)。同じプロセスで流す既存のテストにも効く。
  - Macの既定の一時フォルダ(`/var/folders/…`)は、`/var` が `/private/var` へのリンクである。
  - 旧helperとRustは親の各段をリンクを辿らずに開くので、リンクを含むパスでは退避本文を開けず、`taskmd-body` で止まる。比べたい経路に届かない。
- 同じパスの配置で、旧helper(`python3 -I -B`)を流してから配置を戻し、Rustを流す。比べるのは次のとおりである。
  - 終了値、stdout、stderr。
  - 復元先と退避本文の内容・`st_mode`・uid・gid・mtimeのns・user xattr・POSIX ACLと、一時フォルダの残り。
  - 実体の関係(実行前に作った復元先のハードリンクと開いた fd が、旧い中身を保つか)。
  - cp の観測(argv[0]・argv・環境の並び・`RLIMIT_FSIZE`・開いた fd と flags・信号の mask と既定)と、子の回収。
- 正規化は2つだけである。stdout の一時フォルダの16進32桁と、cp の argv の fd 番号(継いだ fd の番号と一致することを別に確かめる)。
- 子の環境の比較から外すのは、2026-11-12 02:41の決定の`__CF_USER_TEXT_ENCODING`の1項目だけである。Macの旧Pythonが子の環境に足す変数で、Rustは足さない。決定の文と実測は [設計のR4R節](design.md#タスク本文の復元の内部部品r4r)にある。
  - 除くのは、次のすべてを満たすときだけである(`check_r4r.py` の `exclude_cf_encoding`)。
    - Macで流している。
    - 旧helperを起動したときに渡した環境に、この変数が無い。`env` を指定しない起動(環境を受け継ぐ起動)では、起動の直前の比較器の`os.environ`で決める。渡した環境を記録していないときは除かない。
    - 旧の側のcpの子の環境に、この名前の項目がちょうど1個ある。
    - 値が`0x<比較器のuidの大文字の16進>:`で始まる(先頭に0を付けない)。小文字の16進など、ほかの形は除かない。
  - Rustの側は一切除かない。Linux・渡した環境にあるとき・ほかの名前・形の違う値・2個以上のときも除かない。どれも、旧とRustが違えば不一致である。
  - 除いたときは、比べる前に、cpの記録ごとに1行を出す。Macの実行の始め(自己検査より前)には、比較器の`os.environ`にこの変数があるかを出す。行の形は次のとおりである。

    ```text
    R4R: 記録(__CF_USER_TEXT_ENCODING を旧の cp の子の環境から除いた): cp <回> 回目: 値 '<値>' / 渡した環境に なし / 旧の子に あり(1 個) / Rust の子に <なし|あり(<数> 個)|記録なし>
    R4R: 記録(Mac の比較器の os.environ の __CF_USER_TEXT_ENCODING): <なし|あり(値 '<値>')>
    ```

  - 既存の16件の組も、同じ関数(`compare_observed`)で比べる。この組はcpの代わりの観測器を使わないので、cpの記録は両方0件で、除く項目は無い。
- 比べ方が違う所は2つある。
  - 既存テストが旧helperを直接起動する4件(`check_r4r.py` の `DIRECT`)は、終わった時のファイルを値でなく回の中の関係で比べる(`end_state`。復元先と退避本文が等しいか・元のままか・一時フォルダの数など)。
  - 監督役の bash が出す終了の知らせの行は、信号の語だけに縮めて比べる(`runner_stderr`)。ほかの行は字面のまま比べる。
- cp の欄が違ったときは、違いの中身を不合格の文に出す。env の値を出すのは `LC_*`・`LANG`・`LANGUAGE`・`__CF_USER_TEXT_ENCODING`・`__PYVENV_LAUNCHER__` だけで、ほかは名前だけを出す。
- Mac の `LC_CTYPE` の記録は、比べる前に旧と Rust の両方の値を出す。
- cp の代わりの観測器は、環境を変えない小さなCのプログラムである。比較器の中のソースを、実行時に `cc` で組む。
  - 記録はソケットで比較器へ送る。子に `RLIMIT_FSIZE` がかかるので、ファイルへは書かない。
  - 組んだ直後に決めた argv と環境で起動し、変えずに記録することを確かめる。PythonやshはLC_CTYPEや環境の並びを変えるので、観測器に使わない。
- 既存の64件は、名前の一覧を固定の件数とsha256で照らし、16・2・46に分ける(2は、呼び出し側を確かめる件。#626で1件足した)。
  - 旧helperを起動し内部を差し替えない16件は、元のままのクラス(L)と、`HELPER` をRustへ差し替えたクラス(R)で流す。Rは同じパスで旧helperとRustを順に流して比べ、既存の検査をRustの結果に当てる。
  - 旧helperどうしを同じ手順で比べる回も流し、比べ方が揺れないことを確かめる。Linuxでは各回34件(L16・R16・呼び出し側の2件)である。
  - Rの各件で、入口の起動の回数が、比べた組の数と直接起動の記録の数の和と等しいことを照らす。
  - 呼び出し側を確かめる2件は、Linuxで元のまま流す。比較の件数には数えない。
  - 内部を差し替える46件は、Rustの単体テストへ対応表(`native/ci/r4r_test_map.json`)で結ぶ。Linuxだけが28件、両方が18件、再現できない件は0件である。対応表は `cargo test … -- --list` と `-- --list --ignored` の出力と照らす。
- Macは16件を、既存の検査を当てる4件・結果だけを比べる8件・省く4件に分ける。3組が重ならずに16件を覆うことを照らす。ACLの件はMacでも流し、既存の省略で省かれたことを確かめる。
- 追加の境界はLinuxで25件である。引数・`--cp`・ファイル・起動の状態・環境・書き出しの失敗・信号と、旧helperの出力先を差し替える実験3件を含む。Macでは9件を流す。
  - 各件に旧helperの固定期待を置き、旧helperどうしの比較だけで合格にしない。
  - 出力先を差し替える実験3件(`check_r4r.py` の `FlushExperiment`)は、旧helperだけを流して固定期待で照らす。Rust側の同じ条件は、exampleの単体テスト(`test_exit_flush_order_and_counts` など)で確かめる。
  - Macでは、3件のうち `test_partial_direct_write_then_two_failures_is_33` だけが、`--version` だけに答える観測器を cp に使う(`gnu_cp`。Linuxは本物のGNU cp)。Macの cp はBSD版で `--version` に答えず、旧helperが一時フォルダを作る前に止まり、応答が4096バイトより長くならないためである。
  - 同じ件で応答を長くする深い親のパスは、MacのPATH_MAX(1024バイト)より長い。そのため、1段ずつ相対で作り、相対で片付ける。
  - ほかの2件は変えていない。`test_valid_arguments_term_during_close_flush_ends_by_term_after_two_lines` は本物の cp(`real_cp()`)を使い、`test_short_response_flush_count` は cp を使わない。
  - 読み込めない地域設定の名前(`LANG=xx_YY.UTF-8`)は、Linuxで旧helperだけを流し、固定期待で照らす。Rustとは比べない。
  - 待たずに書く設定のパイプの `EAGAIN` は、25件の外で、Linuxで旧helperだけを流して結果を表示する。固定期待とは照らさず、Rustとも比べない。
- 比較器の自己検査19件を、`check_r4r.py` の中から必ず流す。壊した結果・時間切れ・実行不能・0件・入口の未起動・対応表の欠け・`cc` が無い・観測器の失敗と環境の書き換えを、すべて失敗にすることを確かめる。
  - `__CF_USER_TEXT_ENCODING` の除外の3件は、条件の1つでも欠けた記録とRustの側を除かないこと・記録の行・渡した環境の決め方を確かめる。Linuxでも流せる合成の記録と、旧helperの実際の起動で確かめる。
  - Macの分岐をLinuxで模擬する2件は、Macの成功には数えない。
  - `--cp` がリンクを含むパスでも、何も変えない包みは違わず、argv[0] を変える包みだけが違うことを照らす。リンクを含む一時フォルダの置き場が、実体のパスへ変わることも照らす。
- 段は、自己検査・既存の2回(旧helperどうし・Rust)・追加の境界・`EAGAIN` の記録の順に流す。
  - ある段が落ちても、後の段を省かずに流す。最後に、落ちた段の名前を出して終了値1で不合格にする。自己検査が落ちた回の比較は、合格に数えない。
  - 各段の失敗は `R4R: 不合格(<段>)` の行に出す。落ちた件の名前と例外の行も、出力を捨てる自己検査を含めて出す。1回のCIで多くの原因を見るためである。

#### 手元のLinux実装検証(2026-11-11)

実装commitは`a95ba64d32dfe2e17c44ab8c07c95b41c3edb195`である。Linux x86_64・Python3.10.12・通常利用者・coreutils 8.32で、チェックリストの検査がすべて成功した。

- `check_r4r.py` は、自己検査16件・既存33件の2回(旧helperどうし・Rust)・追加25件が成功した。全体で約100秒である。
- `cargo test --locked` の110件(platformのR4R検査10件を含む)が成功した。通常の `cargo test --locked` は example の単体検査を流さない。
- `cargo test --locked -p dev-workflow-cli --example r4r_contract` の57件が成功した。
- 旧helperの既存テスト63件、probe、保存先比較714件、`check_r4b.py`、`build.py test` の74件、規約検査のERROR 0・WARN 0も成功した。
- `/proc` の無いLinuxでの旧helperとRustの一致は、事前レビューのレビュアーが手元で測った。比較器には入れていない。`/proc` を隠す手段(`unshare` など)がCIの実行機で使えるかは未確認である。platformの検査では、列挙できない経路を強制して確かめる。
- この記録はMac・Linux arm64・最低OS実機の動作、PR用CI、最新mainを含む最終SHAの全回帰テストの成功を意味しない。

#### 手元のLinux検証(2026-11-12・除外の追加)

比較器のcommitは`0a44e83`である(手元で流した2つのファイルと同じ中身であることを確かめた)。Linux x86_64・Python3.10.12・通常利用者で流した。

- `python3 -B -m unittest discover -s native/ci -p 'test_r4r.py'` の19件が成功した。
- `check_r4r.py` は、自己検査19件・既存33件の2回・追加25件が成功した。全体で約122秒である。Linuxなので、除外の記録の行は0行だった。
- `build.py test` の74件と `check_workflow.py` も成功した。

#### 未確認の条件

- Macの実機と最低のOSの版、MacのGNU cpの実体。
- 本物のGNU cpでのMacの止まり方は、設計の推測である。GNUを名乗る観測器とBSDのcpでの止まり方は、run 43085911008で確かめた(下の記録)。
- Macで `test_normal_existing_and_absent_binary_empty_modes_and_names` が、APFSがUTF-8でない名前を拒むために `OSError` になりうる(推測)。
- Macの errno の文(特に EDQUOT の69・`Disc quota exceeded`)は推測である。Macの比較(`check_r4r.py` の `MAC_CONTRACT`)に書き出しの失敗の件が無いので、R4Rでは確かめていない。
- Linuxのcoreutils 8.30・8.31・9.0〜9.6・9.8以降。手元で確かめたのは8.32である。
- Mac x86_64でのR4Rの比較だけの時間。Mac arm64は、run 43085911008で1回あたり約69秒だった。

#### PR用CIの記録(run 43040473054)

[PR #483のCI](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/43040473054)(attempt 1・head `958ff5dba1e5d3c3bf794c3d8986176042dd5e5f`)の結果である。

- Linux 2機種の `build` は成功した。`check_r4r.py` の全段を含む。
- Mac 2機種(`macos-15` のarm64・`macos-15-intel`)の `build` は、比較器の自己検査16件のうち4件で落ちた。
  - CIの記録の `AssertionError` で原因を確かめたのは3件である。
    - `cp.argv0` の2件: 包みが `--cp` を解決せずに argv[0] にしたので、一時フォルダの `/var` のリンクで旧helperと食い違った。
    - ACL の照合の1件: 自己検査がLinuxの経路を確かめる所で、OSを指定していなかった。
  - 残りの1件(`test_mac_branches_simulated_on_linux_not_counted_as_mac_success`)は、出力を捨てていたので、記録に理由が無い。
    - 原因はコードからの推定である。リンクを含む親では、旧helperとRustが退避本文を開けずに `taskmd-body` で止まる。
    - Linuxで一時フォルダをリンク経由にすると、同じ件が同じ形で落ちることは確かめた。
  - 比較器を直した。直した後のMacのCIは、下の run 43067201954 である。
  - この回の比較器は自己検査で止まったので、この回ではMacの比較の本体は流れていない。
- 観測器を `cc` で組む自己検査は、Mac 2機種でも成功した。4機種のGitHubの実行機に `cc` があることを、この回で確かめた。

#### PR用CIの記録(run 43067201954)

[PR #483のCI](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/43067201954)(head `c152f49b2b70e920d145513d25cfe950eaa17aba`)の結果である。

- Macの比較の本体が流れた。自己検査16件と、既存18件の2回は合格した。
- 追加の境界は、`__CF_USER_TEXT_ENCODING` の差で7件が落ちた。環境を明示して旧helperを起動した件で、旧helperの子(`cp --version`)にだけ `__CF_USER_TEXT_ENCODING=0x1F5:0x0:0x0` が付いた。
- Macの `LC_CTYPE` の値は、旧helperとRustで一致した。
  - `env={}` と `LANG=C` は `C.UTF-8` にした。
  - `LC_CTYPE=POSIX` は `POSIX` のままだった。
  - `LANG=POSIX` と `LC_ALL=C` は `LC_CTYPE` を足さなかった。
- この結果で、2026-11-12 02:41の決定の1項目を比べる対象から外した([設計のR4R節](design.md#タスク本文の復元の内部部品r4r))。

#### PR用CIの記録(run 43085911008)

[PR #483のCI](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/43085911008)(head `0a44e83183a744b641c7dbf326ea871cb0dfe29b`。除外を入れた後)の結果である。

- Linux 2機種とMac 2機種の `build` が成功した。
- Macの `check_r4r.py` は、2回のビルドとも `R4R: 合格` で終わった(自己検査19件・既存18件の2回・追加9件)。
- 除外の記録の行は、各回7行出た。値は `'0x1F5:0x0:0x0'`・渡した環境に なし・Rust の子に なし だった。
- Macの実行の始めの記録では、比較器の `os.environ` にこの変数があった(値 `'0x1F5:0x0:0x0'`)。
- `test_mac_stops` の3つの組と `test_version_answers` が、Mac 2機種で合格した。Macの止まり方は、旧helperとRustで同じで、固定の期待どおりだった。
  - GNUを名乗る観測器では、`33`・`fd-copy-unavailable`・`TOUCHED=none`・`TEMP=removed` だった。
  - BSDのcpでは、`33`・`runtime-unavailable`・`TOUCHED=none`・`TEMP=none` だった。
- `build` の工程全体は、Mac x86_64 が44分46秒、Mac arm64 が28分35秒だった(上限60分)。
- `verify-universal` は、Mac 2機種で成功した(arm64が13分9秒、x86_64が17分8秒。上限30分)。
- `distribution` の工程は、20:21:25Zから待ちのまま始まらなかった。run は21:00:48Zに失敗で終わった。ほかの工程はすべて成功した。
  - 始まらなかったのは、GitHub側の実行機の割り当ての問題と推測する。根拠は次の2つである。
    - 2026-11-11の20:40Z前後に、管理担当の `gh run view 43085911008` と `gh api …/runs/43085911008/jobs` の呼び出しが、何度かHTTP 502を返した(管理担当の実行の記録)。
    - mainのpush用のNativeのrun 42988322539(`06a1e23`)とrun 42929357050(`0241db3`)では、`distribution` が成功している。完了はそれぞれ2026-11-11T09:30:37Zと2026-11-11T01:10:54Zである(管理担当がGitHubのAPIのjobsで確かめた)。
- 同じcommitのpush用のrun 43085900763でも、`distribution` は待ちのまま始まらなかった。この run の Mac x86_64 の `verify-universal` は26分39秒で成功した(上限まで残り約3分)。

CIの必須接続は [4 種類の CI と成果物](#4-種類の-ci-と成果物)の節と [CI入口の説明](../native/ci/README.md#r4rの必須比較と検査用実行物)にある。
R4Rの検査用実行物はCI内の転送だけに含め、配布用の`native-dist.tar`には含めない。

### S2Lの比較

#468の`loop-state`の7コマンドは、#468の時点では製品CLIへ未登録・未配布の開発用実装だった。D2(#542)で製品に登録して配った(下の「D2の検査」)。
[契約と承認された差](design.md#loop-stateの状態観測7コマンドs2l)、[専用部品と入口](../native/README.md#loop-stateの状態観測7コマンドs2l)を参照する。
本家CPython 3.10.11・PyYAML 6.0.3・非rootを必須とし、今回のソースから作った`loop_state_fixture`を絶対パスで渡す。
通常の`cargo test --locked`だけでは、旧版との比較は完了しない。

リポジトリ直下で、同じPythonへ開発依存を入れてから実行する。出力先はリポジトリ外に置く。
次はLinux x86_64の例であり、他機種はその機械のRust対象名へ変える。

```bash
python3 -m pip install -r requirements-dev.txt
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && cargo build --release --locked -p dev-workflow-cli --example loop_state_fixture --target x86_64-unknown-linux-musl)
fixture="$CARGO_TARGET_DIR/x86_64-unknown-linux-musl/release/examples/loop_state_fixture"
python3 -B native/ci/check_loop_state.py --fixture "$fixture"
python3 -B native/ci/test_loop_state.py --fixture "$fixture"
python3 -B native/ci/check_loop_state_units.py
python3 -B native/ci/check_loop_state_mutations.py
```

| 入口 | 確かめること |
|---|---|
| `check_loop_state.py` | 同じ物理入力で旧版とRustを起動し、生の標準出力・標準エラー・終了値・状態ファイル・入力の無変更を比べる。部品は`loop_state_arguments.py`・`loop_state_contract_cases.py`・`loop_state_encoding.py`・`loop_state_encoding_matrix.py`・`loop_state_yaml_cases.py`・`loop_state_decision_cases.py`ほか |
| `test_loop_state.py` | 比較器の自己検査27件。出力・終了値・保存結果の不一致、外す環境変数の残り、固定名の対応づけの誤りを拒否することを確かめる |
| `check_loop_state_units.py` | 検査用exampleのRustテスト61件を、必須の名前・件数・未実行0で照らす。外部の`CARGO_TARGET_DIR`が必要 |
| `check_loop_state_mutations.py` | ソースのコピーへ誤りを21種類入れ(設定のグラフ10・安全の観測とYAML11)、指定した検査が落ちることを確かめる |

- 件数は比較器が数え、1件でも欠ければ失敗にする。0件・skip・時間切れ・想定外の失敗を合格にしない。
- Macの列は、比較器が機種ごとに要求する件数である。Macでの実行は未確認である。
  - MacのAPFSは、UTF-8でない名前と、大文字小文字だけが違う名前を作れない。
  - Macでは、これらの名前を作る部分を、飛ばすか、置き換えて比べる。どちらも`S2L_OS_BOUNDARY`の行を出す。
  - 飛ばす物と置き換える物の一覧は、比較器と`check_loop_state_units.py`に決めてある。
  - 飛ばすのは、比較器の5件(契約3件・決定2件)と、`check_loop_state_units.py`の2件である。
  - 置き換えて比べるのは、比較器の2件と、`check_loop_state_units.py`の1件である。
    - 引数の1件は、ファイルを作らずに、同じ生のバイトの引数で比べる。
    - 文字コード設定の1件は、作るファイルとディレクトリの名前の生のバイトを`xff`にして比べる。
    - `i01`の1件は、大文字の名前を別の根に作り直して、同じ検査を流す。
  - Macでは、`S2L_OS_BOUNDARY`の行の名前と扱いが一覧とちょうど同じでなければ、失敗にする。
  - Linuxでは、その行が1件でも出れば、失敗にする。

| 群 | Linux | Mac |
|---|---|---|
| 旧版のテストのメソッドと比較 | 57メソッド・183比較 | 行わない(Linuxの固定期待のため) |
| 引数・疑似端末(PTY) | 404・40 | 404・40 |
| 契約(値・例外・パス・出力の故障) | 610 | 473 |
| 文字コード設定・YAMLの境界・文字コードの組 | 35・80・126 | 35・80・126 |
| 全コマンド共通の決定と点検の比較 | 357 | 220 |

- Macでは、旧版が`/proc/self/fd/<番号>`を渡す`git config --file`の解析の失敗で、`snapshot`・`preflight`を拒否する。全7コマンドの拒否と成功を、個別の期待で比べる。
- 決定の比較は、起動の失敗の`Current thread`・`PYTHONHASHSEED`・`PYTHONOPTIMIZE`・SIGINT・SIGTERM・時間切れ・保存の途中の書き込みの失敗・`onbranch`の一時の置き場・Git以外を起動しないことを含む。
- 実装レビューの指摘と、実装担当の点検(os.pathの字面・`try`/`except`の全数・パスの比較と鍵)で見つけた差も、恒久の比較に入れた。直す前のRustでは不一致になることを確かめてある。
- 旧スクリプトと既存の検査は変えていない。Ubuntuの3.10.12では、旧Python単独の`scripts/test_loop_state.py`の65テストと、`scripts/check_loop_state_mutations.py`の10変異だけを流す。

#### 比較に使うPython

- 旧版とRustの比較は、本家CPython 3.10.11で流す。導入先のフレームを含むcaseでは、標準ライブラリ12本のSHA-256を、CPythonの`v3.10.11`タグの`Lib/`の値と照らす。違えば、そのcaseを失敗にする(成功にもskipにもしない)。
- CIは`actions/setup-python`の3.10.11を使う。手元では、python.orgのソースから建てた3.10.11を使った。
- uvで入れる3.10.11の配布物は`os.memfd_create`を持たないため、この比較には使えない。
- 比較器は、決定が比較の前提の外にした環境変数を外して起動し、子の環境に残っていれば失敗にする。sitecustomize・利用者のsiteの`.pth`・argparseの翻訳ファイルが無いことも確かめる。
- 資源の上限(RLIMIT_NOFILEなど)を下げた旧新の比較はしない(2026-11-12 00:42の決定)。受け継いだ値を記録するだけである。書き込みの失敗のcaseだけ`RLIMIT_FSIZE`を使う。

#### 手元のLinux実装検証(2026-11-12)

実装commitは`ba643c3eb3225305d9c1bb5e967f3bc813fae046`である。
管理担当が、レビューした中身だけを取り出した別のコピーで品質検査24件を流し、すべて終了値0だった。

- 作業機(Linux x86_64・16 CPU)での所要時間は、`check_loop_state.py`が176〜235秒、`cargo test --locked`が約170〜190秒、`check_loop_state_mutations.py`が約30〜40秒だった。
- R4Bの比較は同じ回で約460秒だった。
- CIの`build`(当時の上限120分)・`verify-universal`(60分)の上限の中で、S2Lの比較を含めて完走するかは未確認である。Macでの実際の動作、Linux arm64、最低OSも未確認であり、PRのCIで確かめる。
- この記録は、PR用CIと、最新mainを含む最終SHAの全回帰テストの成功を意味しない。

#### 試験の repo の自動の手入れによる揺れ(#517・2026-11-25 の記録)

- 検査用の Rust テスト `loop_state::safety_tests::m04_changed_include_rejected_before_any_parser` が、CI の Linux arm64 で1回落ちた(PR #515 の run 45388257894 の attempt 1・job 138424979408・git 2.56.1)。
  - 落ちたのは確かめる中身ではなく、テスト用の監視(inotify)を作る所(`loop_state_watch.rs` の `Watch::new`)だった。木を並べた後に、並べた要素が消えていた(`NotFound`)。
- 原因(手元で仕組みを確かめた。CI の回がこれによるかは推測):
  - 新しい git(2.47 以降の既定)は、`commit` の後に自動の手入れ(`git maintenance run --auto --detach`)を後ろへ切り離して走らせる。手入れは `.git/objects/maintenance.lock` を、`commit` が戻る前に作り、後ろで消す。
  - 試験の repo を作る `Fixture` の `commit` の直後に子のテストが監視を作ると、並べた lock が監視を付ける前に消えて落ちる。
  - 容器(git 2.56.0)で、空の repo に1回 commit すると、その後0.5秒の間に lock が見えたのは50回中37回だった。手入れを止める指定を付けると0回だった。
  - 同じ容器で、直す前の版(main `01998b1`)の m04 を同時64個で1000回流すと、3回落ちた(`OS_WATCH_ADD: …/.git/objects/maintenance.lock` が2回、CI と同じ `NotFound` が1回)。設計の時の同じ条件の回は1回だった。
- 直し(`native/crates/cli/src/commands/loop_state/safety_tests.rs`・`native/crates/platform/src/loop_state_watch.rs`):
  - 試験の repo を作る git(`Fixture` の git)に、`-c maintenance.auto=false -c gc.auto=0`(`NO_AUTO_MAINTENANCE`)を付けた。R4G の比較器(`check_r4g.py`)と同じ指定である。S2L の比較器(`loop_state_encoding.py`)も同じ2つを付けている(さらに `maintenance.autoDetach=false` も付ける)。repo の設定には書かない。製品の git の指定(`process::SAFE_GIT`)は変えていない。
  - 指定が効いていることを `GIT_TRACE` で確かめるテスト `fixture_git_never_starts_background_maintenance` を足した。指定の無い commit が手入れを起こすことも、対照として確かめる。
  - 監視を作る所の失敗の文に、パスと OS の誤りを出すようにした(`OS_WATCH_LIST`・`OS_WATCH_ADD`)。要素は飛ばさず、落とす動きは変えていない。パスが出ることを確かめる `platform` の単体テスト `missing_root_names_the_path` を足した。
- 確かめたこと:
  - 検査用 example の Rust テストは56件から57件、変異の前の基準(`loop_state::safety_tests::`)は26件から27件になった。
  - わざと入れる誤り(変異)で確かめた: `Fixture` の git から指定を外すと、新しいテストが `FIXTURE_NO_MAINTENANCE` で落ちる。
  - 直した後の m04 を、同じ容器で同時64個で1000回流し、落ちた回は0だった。
- 手元で流すときの Python: S2L の検査用 example の Rust テスト(`check_loop_state_units.py` など)は、`os.memfd_create` を持つ Python 3.10 系で流す。uv の3.10.11には無く、`config_tests` の1件が旧版の照らしで落ちる(上の「比較に使うPython」と同じ理由。直す前の版〈main `01998b1`〉でも同じ)。

### check_links の比較(R4U)

#480 の文書のリンク検査は、製品CLIへ未登録・未配布の開発用実装である。
[契約と全コマンド共通の決定の当て方](design.md#r4ucheck_linksの文書のリンク検査)、[部品と入口](../native/README.md#r4ucheck_linksの文書のリンク検査)を参照する。
比較は、テストの引数 `--r4u-compare` を付けたときだけ流れる。`--r4u-compare` を付けない `cargo test --locked`(CI のジョブ `quality`)では流れない。
CI では必須ジョブ `r4u` で流れる(2026-11-12 12:59 の決定。Task 3.1c)。別に作る検査用の実行物(example)は無い。

```text
cargo test --locked                                   (CI の build。比較は流さない)
  -> check_links(harness = false。crates/cli/tests/check_links.rs)
     -> 「R4U の比較は流していない: 」で始まる 1 行を出して終了 0(比較の合格に数えない)
  -> check_links_units(文字列だけの部品の単体検査 18 件)

cargo test --locked -p dev-workflow-cli --test check_links -- --r4u-compare
                                                      (CI のジョブ r4u の build.py r4u)
  -> check_links(全体の上限 900 秒)
     -> python3 -B native/ci/check_r4u.py --fixture <今回のテスト実行物>
        -> 旧版(R4U_PYTHON)・固定期待・Rust の 3 者の比較 508 件
     -> python3 -B native/ci/test_r4u.py(比較器の自己検査 86 件。上と同時に流す)
```

#### 流し方

要るものは次のとおりである。どれかが欠けると、省かずに失敗する。

- 本家 CPython 3.10.11 と同じ中身の Python(旧版を動かす)。`R4U_PYTHON` で渡す。無ければ PATH の `python3` を使う。
  - 呼出履歴の標準ライブラリの行番号とソースの行を比べるためである。比較器は `pathlib.py`・`posixpath.py`・`genericpath.py` の SHA-256 を本家と比べ、違うファイルの欄を含むケースを失敗にする。成功にも skip にもしない。
  - 作業機の Ubuntu の 3.10.12 は、`posixpath.py` だけが本家と違う。`R4U_PYTHON` を渡さずに流すと失敗する。
  - 比較器は、3.10.11 でない Python では注意の行を出す。C の部分の動きの差(例: 3.10.12 は、書き込みの失敗が続くときの試行が1回多い)でも落ちうるためである。
  - CI が `actions/setup-python` で入れる 3.10.11(Linux 24.04 の x64・arm64、Mac の x64・arm64)と、uv で入れる 3.10.11 は、3本とも本家と同じ中身だった(2026-11-11 に配布物を取り寄せて照らした)。
- 比較器と自己検査を動かす PATH の `python3`。
- root 以外の通常利用者。root では失敗する。
- C コンパイラ `cc`。書き込みを記録する共有ライブラリを、比較器が一時フォルダで組む。
- 開ける fd の上限(`ulimit -n` の soft)が64以上。

リポジトリ直下で実行する。出力先はリポジトリの外に置く。

```bash
uv python install 3.10.11
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && R4U_PYTHON="$(uv python find 3.10.11)" cargo test --locked -p dev-workflow-cli --test check_links -- --r4u-compare)
(cd native && cargo test --locked -p dev-workflow-cli --test check_links_units)
python3 -B native/ci/test_r4u.py
python3 -B -m unittest discover -s scripts -p 'test_check_links.py'
```

- `--r4u-compare` を付けない `cargo test --locked` では比較が流れない。`check_links` のテストは `R4U の比較は流していない: ` で始まる1行を出して終了0になる。これを比較の合格の代わりにしない。
- 手元の Linux x86_64(本家と同じ中身の 3.10.11)では、commit 80b8cc2 で合格508件・固定期待と比べた507件・自己検査79件だった(2026-11-12。管理担当の記録)。
- `check_r4u.py --fixture <check_links のテスト実行物> --only <ケースのID>` は、調べるための部分実行である。旧版と Rust の結果を表示し、必ず終了2で終わる(合格にしない)。
- `scripts/test_check_links.py` は、旧版だけを固定期待 `legacy-cases.json`(40件)と比べる。7件のテストで、作業機の Python 3.10.12 でも約1.4秒で終わる(2026-11-12 の実測)。`run-all.py` が集める。標準ライブラリの行番号に頼る呼出履歴は比べない(比較器で比べる)。
- `native/ci/test_r4u.py` は、作業機の Python 3.10.12 でも `R4U_PYTHON` なしで流れる(commit 841eb03 の79件。2026-11-12 の実測で約16秒)。

#### 比べる中身

- 同じ入力・同じ環境で、旧版と Rust を1回ずつ動かす。stdout・stderr・終了値・信号・write の記録を、旧版と Rust で比べ、さらに両方を固定期待と比べる。両側が同じ誤りをしても見つけるためである。
- 呼出履歴の `File` の欄は、旧スクリプトと本家の標準ライブラリのパスだけを固定名にしてから比べる。書き込みの区切りと行の始まりで呼出履歴の形を読み、フレームの行のパスの欄だけに当てる。利用者が渡したパス・作業場所のパス・例外の本文のパスは置き換えない。
- `Current thread 0x<16桁>` の値は、起動の失敗のケースだけで、位置と形式を見る。値そのものは比べない。
- 固定名の欄を含む書き込みが途中で切れるケースは、2026-11-11 22:26・22:38 の決定(#471 の設計の (ア)(イ))のとおりに Rust の期待を作ってから比べる。
- 子の環境は、許すものを並べて一から作る。`PATH`・`LC_ALL=C` と、ケースが与える7つ(`PYTHONOPTIMIZE`・`PYTHONHASHSEED`・`PYTHONINTMAXSTRDIGITS`・`PYTHONUNBUFFERED`・`LANG`・`PYTHONIOENCODING`・`PYTHONUTF8`)と、共有ライブラリの3つ(`LD_PRELOAD` か `DYLD_INSERT_LIBRARIES`・`R4U_SHIM_LOG`・`R4U_SHIM_RULES`)だけである。
  - 子の中で共有ライブラリが環境変数の名前を記録する。ほかの変数が残っていたら失敗にし、ケースが与えた変数が消えていたら失敗にする。
  - Mac では、比較器が渡していない `__CF_USER_TEXT_ENCODING` だけを、値の形が合うときに確かめから外して記録する(2026-11-12 02:41 の決定)。
- 旧 Python は、比べる前に1回起動して調べる。`sys.stdout` が UTF-8 と surrogateescape、`sys.stderr` が UTF-8 と backslashreplace でなければ失敗にする。
- Mac の framework の Python(CI の Mac arm64 は python.org の pkg)は、起動用のプログラムを通さず、本体を直接起動する。起動用のプログラムは `__PYVENV_LAUNCHER__` を足して本体を起動し直すが、この変数は比較の前提の外だからである。
- 入力の木が実行の前後で変わらないことと、作業フォルダに新しいファイルができないことを確かめる。
- 資源の上限(`RLIMIT_AS`・`RLIMIT_NOFILE`・`RLIMIT_CPU`・`RLIMIT_STACK`・`RLIMIT_FSIZE`)は設定せず、受け継いだ値を記録の行に出す。`RLIMIT_FSIZE` は、ケースが与えるときだけ子に設定する。
- 2種類の照合は、決まった乱数の種で作った12051件の入力で比べる。旧版の関数は1回の Python の起動でまとめて当て、Rust は `--check-links-matcher` で全件を当てる。
- その OS の固定期待に無いケースがあるとき(ケースを足したとき)は、そのケースだけを旧版で測ってログの終わりに出し、ほかが全部合格でも不合格にする。固定期待にあるケースは、今までどおり固定期待と比べる(下の「固定期待を作り直す手順」)。
- 1件の想定外の例外でも、残りのケースは流す。最後に `R4U の比較: 合格 <数> 件 / 全 <数> 件・未実施 <数> 件・不合格 <数> 件・固定期待と比べた <数> 件 / <OS> / 旧 Python <版>(<パス>)/ <秒> 秒` の行を出す。

信号のケースの比べ方(2026-11-12 06:58・08:55 の決定の当て方。Task 3.1b):

- 信号は、共有ライブラリが決まった write の直後に送るか、比較器が子の FIFO の待ちを確かめてから送る。待ちの確かめは、Linux が `/proc/<pid>/wchan`(`fifo_open` か `wait_for_partner`)、Mac が `proc_pidinfo` で読むスレッドの状態(動くスレッドが0で、Unix の呼び出しの回数が0.3秒変わらない。推定)である。
- SIGINT は 22:35 の決定の安定した部分(信号で終わること・終了値・最後の行・それまでの stdout・子が残らないこと)を比べる。呼出履歴の途中の行は比べない。SIGTERM は全バイトを比べる。
- FIFO の待ちの途中の SIGINT の7件(`signal-fifo-sigint-*` の6件と `traceback:read-fifo-sigint`)は、旧版と Rust の stderr の呼出履歴の最後のフレームが `File "pathlib.py", line 1119, in open` であることも確かめる。違えば失敗にする。比べる欄は変えない。
  - このフレームは、open の行の中で止まったことだけを示す。FIFO の待ちに入った後に送った根拠は、wchan と Mac の推定の判定である。
- 引数0個の応答を書く間の SIGINT の6件(`signal-args-none-sigint-{pipe,unbuffered,pty}-{1,last}`)は、共有ライブラリが stdout の1回目と最後の write の直後に送る(バッファあり・`PYTHONUNBUFFERED`・疑似端末)。旧版が SIGINT で終わったときは、中断の比べ方にする。
- 起動の失敗の診断の1回目の write の直後の SIGINT の2件(`signal-env-hashseed-bad-word-sigint`・`signal-stdio-stdin-dir-sigint`)は、`env-hashseed-bad-word` と `stdio-stdin-dir` と同じ入力に `fd=2,nth=1,action=sigint` を当てる。中断の比べ方を使わず、stdout・stderr・終了値・信号・write の記録の全部を比べる。`Current thread` の値の欄だけは、形式を確かめて伏せる。
  - 旧版の実測: `PYTHONHASHSEED` が不正なときは SIGINT で終わり、stderr は `Fatal Python error: ` の20バイトだった。stdin がディレクトリのときは、終了値1で診断の全文を出した。

#### 件数(push 用の CI の Native・ジョブ `r4u`・run 43157591744・commit 841eb03)

[run 43157591744](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/43157591744) の attempt 2 の4種類のジョブ `r4u` の結果である。
括弧の中は、固定期待とも比べた件数である。

| 組 | 件数 | Linux 2種類 | Mac 2種類 |
|---|---|---|---|
| 基本 | 1 | 合格1(1) | 合格1(1) |
| 引数 | 18 | 合格18(18) | 合格17・未実施1(17) |
| 走査 | 18 | 合格18(17) | 合格17・未実施1(16) |
| 本文 | 27 | 合格27(27) | 合格27(27) |
| コード中のパス | 17 | 合格17(17) | 合格17(17) |
| 出力 | 41 | 合格41(41) | 合格41(41) |
| 故障 | 50 | 合格50(50) | 合格39・未実施11(39) |
| 部分書込み(固定名の欄) | 24 | 合格24(24) | 合格24(24) |
| 信号 | 34 | 合格34(34) | 合格34(34) |
| 段階ごとの失敗と中断 | 235 | 合格235(235) | 合格235(235) |
| 文字コードの設定 | 6 | 合格6(6) | 合格3・未実施3(3) |
| 環境変数 | 36 | 合格36(36) | 合格36(36) |
| 照合の生成入力 | 1(12051入力) | 合格1(1) | 合格1(1) |
| 計 | 508 | 合格508(507) | 合格492・未実施16・不合格0(491) |

- 組の名前は、比較器が出す「組ごとの件数:」の行の名前である。
- Task 3.1b で足した8件は、どれも信号の組に入る(26件から34件)。
- Linux は未実施を認めないので、合格すれば全508件が合格になる。固定期待と比べた件数(507件)は、固定期待の中身で決まる。
- 固定期待を持たないケースは `walk-permission-abort` の1件だけである。結果が readdir の順に依るので、旧版と Rust の一致だけで比べる。
- 4種類とも、旧版と Rust の試しの書き込みが記録に現れた。記録を比べずに合格にしたケースは0件だった。
- 4種類とも、`RLIMIT_FSIZE` の動きは同じだった(上限まで書き、その後は EFBIG)。
- 比較器の自己検査は、4種類とも79件・失敗0件・skip0件だった。文字列だけの部品の単体検査(`check_links_units`)は、ジョブ `build`(#603 で `quality` に分ける前)の中で18件が成功した。
- ジョブ `build`(#603 で `quality` に分ける前)のログには `R4U の比較は流していない: ` で始まる行があり、`R4U の比較: ` で始まる行は無かった。

#### Mac で行わなかったケース(閉じた一覧)

Mac で行わなくてよいのは、次の3つの条件に当たるケースだけである。ほかの未実施は失敗にする。Linux では未実施を認めない。

- `/dev/full` が無い: run 43157591744 で11件(`fault-*-devfull-*` の10件と `traceback:exit-flush-devfull`)。
- UTF-8 でない名前の作成が EILSEQ か EINVAL で拒否される: 5件(`args-non-utf8`・`legacy:walk-sort-non-utf8`・`encoding-lang-c-utf8-non-utf8-name`・`encoding-pythonioencoding-utf8-strict-non-utf8-name`・`encoding-pythonutf8-zero`)。
- 旧版の試しの書き込みが記録に現れない: 0件。

未実施のケースは、件数と理由を出し、成功に数えない。

#### 自己検査(`test_r4u.py`)

86件である。0件・skip・失敗のどれかがあれば終了1にする。次を不合格にすることを確かめる。

- 呼出履歴の固定名: 利用者の入力に置いた偽の `File` の行や作業場所のパスの置き換え、固定名の誤り、行番号の差、本家と違う標準ライブラリの欄。
- `Current thread` の値: 欠け・不正な形・2回、起動の失敗でないケースへの形式の確かめの転用。
- ケースの一覧と結果: 欠け・重なり・0件・余分、固定期待と旧版と Rust のどれかとの食い違い、両側の同じ誤り、入力の変更、余計な出力、時間切れ、書き込みの記録に現れない検査対象、手順2の表の欄の欠け。
- 環境: 許した変数の外の変数が子に届くこと、基準の環境でない旧 Python、`__PYVENV_LAUNCHER__`、条件の欠けた `__CF_USER_TEXT_ENCODING`。
- Mac: 閉じた一覧に無い未実施、Mac の固定期待が無いこと、機械の欄のほかが違う固定期待をまとめること。
- 実際の子: 旧版をそのまま動かす偽の検査対象で、比べるためのケース(合格するはずの組)が合格し、壊した組が不合格になる。
- 送った時点の確かめ: FIFO の待ちの途中の SIGINT の7件すべてで最後のフレームを確かめること、`pathlib.py` の open の行でないフレームで終わる呼出履歴(Task 3.1b)。
- 疑似端末の読み切り(#519): 「読むもの無し」の直後に子の最後の出力と終わりが重なる順番での取りこぼし、読みの境目で分かれた目印の見落とし、目印が出ない・書けないのに読み切れたとすること(`execute` を含む)、端末に出力が残ったまま目印を書くこと。捕まえた出力と書き込みの記録が合わないときの失敗の文に、旧版か Rust か・2つの長さ・最初に違う位置が無いこと。
- 固定期待に無いケース: 欠けたケースだけを旧版で測り、ほかが全部合格でも不合格にすること。足す値が既存の項目を変える形、既存の項目のバイト列が変わる形(2種類の Mac のログを通した往復も確かめる)。

#### 書き込みの記録と故障の注入

- 比較器が、`native/ci/r4u_write_shim.c` を一時フォルダで `cc` で組む。組めなければ、比較全体を失敗にする。
- Linux は `LD_PRELOAD`、Mac は `DYLD_INSERT_LIBRARIES` と `__DATA,__interpose` で `write` を置き換える。旧版と Rust の両方へ、同じ形で差し込む。
- write の1回ごとに、fd・長さ・戻り値・errno・当てた動作・中身を記録する。記録はパイプ(`R4U_SHIM_LOG=fd:<数>`)へ書くので、`RLIMIT_FSIZE` の影響を受けない。
- 故障は `R4U_SHIM_RULES` の規則で当てる。当てる write は、fd ごとの回数か、中身の頭(何回目か)で選ぶ。動作は、失敗・途中まで書く・書いた後に自分へ SIGINT・合計の上限・その位置で切ってその後を失敗にする、などである。
- 手順2(呼出履歴を出している間)のケースは、当てる write を回数ではなく呼出履歴の部品の種類で選ぶ。
- Rust の stdout と stderr の書き込みは libc の `write` を通るので、検査用の実行物(動的リンク)でも記録できる。製品の中に、検査専用の書き込みの差し替えは無い。

#### 固定期待を作り直す手順

固定期待は `native/fixtures/r4u/` に置く。旧版の SHA-256 が変わると、比較器は「旧版が変わった」で失敗する。そのときは、旧版の変更に合わせて作り直す。

| ファイル | 中身 | 作り方 |
|---|---|---|
| `legacy-cases.json` | OS に依らない旧版のケース40件。`scripts/test_check_links.py` と比較器が使う | 生成の道具は無い。入力と期待を直接書いてある |
| `cases-linux.json` | 全ケースの一覧282件(OS に依らない)と、Linux の固定期待281件 | Linux で `R4U_PYTHON=<3.10.11> python3 -B native/ci/check_r4u.py --measure-cases` |
| `step2.json` | 手順2の実測225件と、部品ごとの表95行(Linux) | Linux で `R4U_PYTHON=<3.10.11> python3 -B native/ci/check_r4u.py --measure-step2` |
| `cases-macos.json` | Mac の固定期待490件(手順2の225件を含む)と、未実施16件の理由 | 下の手順で、Mac の CI のログから取り出す |
| `units.json`・`linux.json` | 文字列だけの部品・呼出履歴の定型と、glibc の文の固定表 | Linux で `"$R4U_PYTHON" -B native/fixtures/r4u/gen_unit_fixtures.py` |
| `matcher-corpus.json` | 照合の生成入力12051件と、旧版の正規表現の結果 | `python3 -B native/fixtures/r4u/gen_matcher_corpus.py`。Python 3.10 系なら同じバイト列になる(`test_check_links.py` が流し直して確かめる) |

- `--measure-cases` と `--measure-step2` は、本家と同じ中身の 3.10.11 でないと止まる。
- Mac の固定期待は、手元に Mac が無くても作れる。形は2つある。
  - 全体の形: `cases-macos.json` が無いとき。比較器は全部のケースを旧版で測って出す。`--extract-fixture` は新しいファイルを書く。既にあるファイルは上書きしない(作り直すときは消してから流す)。
  - 足す形: 固定期待に無いケースがあるとき(ケースを足したとき)。比較器は、固定期待にあるケースを固定期待と比べ、無いケースだけを旧版で測って出す。`--extract-fixture` は、既存の項目を1バイトも変えずに、足りないケースの項目とケースの一覧だけを足す。
- 手順は次のとおりである。
  1. 全体の形は `cases-macos.json` を外した commit を、足す形はケースを足した commit を、CI で流す。
     - その commit は、PR の pull_request 用の run か、手で起動する run(`workflow_dispatch`。打ち切られない)で流す。
     - 手で起動するときは、その commit を先頭にしたブランチを選んで起動する(PR でないときは、選んだブランチの先頭の commit を取り出すため。例: `gh workflow run native.yml --ref <ブランチ>`。この入口で流したことは未確認)。
     - PR で流すときは、2 種類の Mac のログを保存するまで、その PR に新しい SHA を送らない。
     - 送ると run が打ち切られ、ログが残らないことがある。
  2. Mac の比較器は、測った値を `===== R4U の固定期待 cases-macos.json ここから =====` と `===== R4U の固定期待 cases-macos.json ここまで(sha256 <値>)=====` の行の間に出し、不合格で終わる。
  3. 2種類の Mac の、比較を流した工程(Task 3.1c の後はジョブ `r4u`)のログを、行頭が時刻だけの形で保存する。例: `gh api --allow-escape-sequences repos/<所有者>/<リポジトリ>/actions/jobs/<工程の番号>/logs > <ファイル>`。`gh run view --log` の形(行頭に工程の名前が付く)は読めない。
  4. `python3 -B native/ci/check_r4u.py --extract-fixture <arm64 のログ> <x86_64 のログ>` を流す。
  5. 比較器は、各 JSON の SHA-256 を終わりの行と照らし、機械の欄のほかが同じことを確かめてから、`native/fixtures/r4u/cases-macos.json` に書く(足す形では、足す値と既存の固定期待の測った条件と機械が同じことも確かめる)。
  6. 比較器が「JSON の SHA-256 が終わりの行と違う(ほかの出力が混ざった)」で止まったときは、区切りの間で JSON の行の形でない行(標準エラーの混ざり)だけを除いたコピーを作る。コピーの JSON の SHA-256 が終わりの行と一致することを確かめてから、コピーを渡す。値は変えない。
- Mac の固定期待は、旧版(本家 3.10.11)の実測だけから作る。Rust の出力は使わない。
- 今の `cases-macos.json` は、次の2つから作った。どちらのログも、比較を build の中で流していた形(Task 3.1c の前)である。
  - run 43114986888(commit 91bd35d)の2種類の Mac のログ: 全体の形の482件。
  - run 43152122842(commit 80b8cc2)の2種類の Mac のログ: 足す形の8件(Task 3.1b のケース。commit 841eb03 で足した)。
    - x86_64 のログは、区切りの間に標準エラーの6行(空行・Rust の panic と不合格の行・`RUST_BACKTRACE` の案内・cargo の error・`build.py` の ERROR)が混ざり、`--extract-fixture` が SHA-256 の不一致で止まった。
    - その6行だけを除いたコピー(`ci-43152122842-macos-x86_64.cleaned.log`)で、終わりの行の SHA-256 と一致することを確かめてから足した。値は変えていない。
    - 2026-11-12 に、80b8cc2 の `cases-macos.json` へ同じ2つのログから取り出し直し、841eb03 の `cases-macos.json` とバイト列が同じことを確かめた。除く前の x86_64 のログでは、比較器が SHA-256 の不一致で止まることも確かめた。

#### 疑似端末の読み切りの揺れ(#519・2026-11-25 の記録)

- CI の Mac x86_64 で、疑似端末のケース `output-16384-pty-unbuffered` が1回落ちた(PR #518 の Native run 45453052532 の attempt 1・job 138689711174・ジョブ `r4u (macos-x86_64, macos-15-intel)`・git 2.55.0・旧 Python 3.10.11)。失敗の行は `捕まえた疑似端末の出力と書込みの記録が合わない` だった。流し直した attempt 2 では合格した。
- 原因(手元で仕組みを確かめた。CI の回がこれによるかは推測):
  - 疑似端末を読む `read_pty` は、`select` が0.05秒「読むもの無し」で戻った後に、子が終わった知らせ(`stop`)を見て、立っていれば終わっていた。
  - その間に子が最後の出力を書いて終わり、親が `stop` を立てると、最後の出力を読まずに終わる。
  - `select` を差し替えてこの順番を決めて起こすと、書いた9バイトを1バイトも読まずに終わった。実際の子(64バイトずつ256回書く Python)で、同時24本・計1,440回流した回では、欠けた回は0回だった(Linux x86_64)。
  - 欠けたのか余計なものが入ったのかは、当時の失敗の文に出なかったので未確認。
- 直し(`native/ci/check_r4u.py`):
  - R4A の残りの比較器の前例に合わせ、子が終わった後に、親が開けている子の側の端(slave)へ、改行の無い一意の目印を書き、目印が出るまで読む。目印は結果から外す。
  - 目印を書くかは、`select` の前に読んだ `stop` で決める。`stop` を見た後に始めた `select` が空なら、端末に読み残しは無いので、目印の書き込みは止まらない。`select` の後に読んだ `stop` で決めると、出力が残ったまま目印を書き、端末の空きが足りないと書き込みが止まる(設計レビューで、作業機で確かめた)。
  - 目印が期限(`PTY_MARKER_TIMEOUT` = 20秒)までに出ないか、読み取りが失敗したか、目印の前に端末が閉じたか、目印の書き込みが失敗したら、理由を付けて不合格にする。
  - `check_capture` の失敗の文に、旧版か Rust か・捕まえた長さ・記録の長さ・最初に違う位置と前後16バイトずつの中身を出す。
  - 前例の `check_r4a_rest.py`(`read_terminal_until_marker`)も、`select` が空で戻った後に子の終わりを見て、目印を書く(コードで確かめた)。その時点で子の出力が端末に残っていると、目印の書き込みが止まり、期限の確かめへ戻らないおそれがある(推測。R4A の比較器では流していない)。別の Issue(#522)にした。#522 で、子の終わりを `select` の前に読む形に直した(記録は R4A の残りの節の「疑似端末の読み切りで、目印の書き込みが止まりうる順番(#522)」)。
- 確かめたこと:
  - 自己検査は79件から86件になった。直す前の `check_r4u.py` では、足した7件がすべて落ちる。
  - わざと入れる誤り(変異)8個で、それぞれ名前を挙げたテストが落ちる(Issue #519 の完了条件 2)。
  - 作業機(Linux x86_64・旧 Python 3.10.11)の `--r4u-compare` は、合格508件 / 全508件・不合格0件だった。
- その後(#532): `read_pty` の読み切りの中身は、共通の補助 `scripts/support_proc.py` の `read_until_marker` へ移した。順番(`stop` を `select` の前に読む)・待ち(0.05 秒)・目印の期限(`PTY_MARKER_TIMEOUT`)・`notes` の文は変えていない(「プロセスの扱いの補助(support_proc.py)」)。

#### R4U の時間の記録

run 43157591744(commit 841eb03)の attempt 2 の値である。比較と自己検査は、ジョブ `r4u` の中で同時に流れる。

| 機械 | 比較(`check_r4u.py`) | 自己検査(79件) | ジョブ `r4u` の全体 | ジョブ `build` の全体 |
|---|---|---|---|---|
| Linux x86_64 | 77.1秒 | 7.8秒 | 1分50秒 | 21分54秒 |
| Linux arm64 | 93.1秒 | 7.6秒 | 2分5秒 | 25分16秒 |
| Mac arm64 | 109.2秒 | 18.4秒 | 2分52秒 | 24分15秒 |
| Mac x86_64 | 125.1秒 | 20.0秒 | 3分21秒 | 35分12秒 |

- 比較と自己検査の全体の上限900秒に対し、最も長い Mac x86_64 でも125.1秒だった。
- ジョブ `r4u` の上限30分に対し、最も長い Mac x86_64 でも3分21秒だった。上限は、この最初の実測で確かめた。
- 子の実行は、Linux で1059回、Mac で1041回だった(旧版と Rust の合計。照合の生成入力を除く)。
- ジョブ `build`(#603 で `quality` に分ける前)の中の `check_links_units` は、4種類とも18件が成功し、0.28〜0.40秒だった。
- attempt 1 は、build (macos-x86_64) が成果物の保存で `Failed to CreateArtifact: Unable to make request: ENOTFOUND`(GitHub 側の通信の失敗)で止まった(41分36秒)。失敗したジョブだけを再実行した attempt 2 で、全13ジョブが成功した。
  - attempt 2 で流れたのは、Mac x86_64 の `build` と、その後のジョブである。ほかの3つの `build` の値は、attempt 1 で成功したジョブのものである。
- Task 3.1c の前(run 43118591090・commit 5b142a1。必須のケースは500件)は、比較が `build` の中で流れていた。そのときの比較は Linux x86_64 で58.4秒、Mac x86_64 で170.2秒で、Mac x86_64 の `build` の全体は43分29秒(上限60分)だった。
- 手元の Linux x86_64(本家と同じ中身の 3.10.11)では、Task 3.1b の前の実装の途中の記録で、比較1回が65〜73秒だった。

#### 未確認の条件

- 最新の main と合わせた後の CI。管理担当が、取り込んだ後の CI で次を確かめる(#480 の「実装の commit の後の手順」)。
  - ジョブ `quality`(#603 の前は `build`) のログに `R4U の比較は流していない: ` で始まる行があり、`R4U の比較: ` で始まる行が無いこと。
  - ジョブ `r4u` の時間が、上限30分に余裕を持って収まること。収まらないなら止まって聞く。
- Mac の実機と最低の OS の版での動作。確かめたのは GitHub の実行機(`macos-15` の arm64・`macos-15-intel`)だけである。
- readdir が種類を返さないファイルシステム(DT_UNKNOWN)での、子のディレクトリの判定の経路。比較のケースでは通っていない。
- PR 用の必須 CI と、最新の main を含む最終 SHA での全回帰テスト(回帰テストをすべて流すこと)。上の記録は push 用の CI である。
- 製品の入口へつないだときの動作。製品へつなぐときは、main の前に呼ぶ static が製品の入口にも要る。08:55 の決定(製品の入口を変えない)と照らし、そのときに止まって聞く([設計の R4U 節](design.md#r4ucheck_linksの文書のリンク検査))。

CI での必須の経路(ジョブ `r4u` と `build.py r4u`)は、[CI入口の説明](../native/ci/README.md#check_links-の必須比較r4u)にある。
R4U は検査用の実行物を別に作らない。CI の転送と、配布用の `native-dist.tar` は変わらない。
### R4Eの比較

#482のMarkdownの表のXLSX出力は、製品CLIへ未登録・未配布の開発用実装である。
[契約と認めた差](design.md#markdown-の表の-xlsx-出力r4e)、[部品と入口](../native/README.md#markdown-の表の-xlsx-出力r4e)を参照する。
比較器(`native/ci/check_r4e.py`)は、Python3.10系・非rootで流す。旧版を動かす Python は、別に用意する CPython 3.10.11 の venv(Python の部品を分ける環境)である。
Linuxでは `strace`(プログラムの起動を記録する道具)を必須とする。無い・動かない(ptrace が禁止された容器など)ときは、比較器は省略せずに失敗する。
通常の`cargo test --locked`だけでは、exampleの単体検査と旧版比較は完了しない。

旧版用の venv は、CPython 3.10.11 から作り、`native/ci/r4e-requirements.txt` を入れる。

- `r4e-requirements.txt` は、openpyxl 3.1.5 と et_xmlfile 2.0.0 の配布ファイルを SHA-256 で固定する。lxml は入れない(旧版の出力が lxml の有無で変わるため)。
- 比較器は、旧版用の Python が CPython 3.10.11・openpyxl 3.1.5・et_xmlfile 2.0.0 で、lxml を読み込めないことを確かめる。違えば skip せずに失敗する。
- 呼出履歴の行番号は CPython 3.10.11 と openpyxl 3.1.5 の値で比べる。配布元が標準ライブラリに手を加えた Python(Ubuntu の Python など)は使えない。
- 手元の実測では、uv で入れた python-build-standalone の CPython 3.10.11 を使った。

リポジトリ直下で実行する。出力先と venv はリポジトリ外に置く。次はLinux x86_64の例であり、他機種はその機械のRust対象名へ変える。

```bash
export CARGO_TARGET_DIR="$(mktemp -d)"
legacy_venv="$(mktemp -d)"
<CPython 3.10.11 の python> -m venv "$legacy_venv"
"$legacy_venv/bin/python" -m pip install --no-deps --require-hashes -r native/ci/r4e-requirements.txt
(cd native && cargo test --locked -p dev-workflow-cli --example r4e_contract)
(cd native && cargo build --release --locked -p dev-workflow-cli --example r4e_contract --target x86_64-unknown-linux-musl)
python3 -B native/ci/check_r4e.py --fixture "$CARGO_TARGET_DIR/x86_64-unknown-linux-musl/release/examples/r4e_contract" \
  --legacy-python "$legacy_venv/bin/python"
python3 -B -m unittest discover -s native/ci -p 'test_r4e.py'
```

- `--fixture` と `--legacy-python` の省略・空・相対パス・不在・通常ファイル以外・実行不能を拒否する。配布済み実行物やPATHへ切り替えない。
- ほかの引数は次のとおりである。
  - `--temp-parent <絶対パス>`: 一時の置き場を作る親。無ければ環境変数 `R4E_TEMP_PARENT`、それも無ければ tempfile の既定を使う。置き場は 1 つだけ作り、終わったらその 1 つだけを消す。
  - `--jobs <数>`: 同時に流すケースの数。既定は使える CPU の数である。
  - `--only <ID の正規表現>`: 途中の確かめ用。選んだケースが全部一致しても、最後の行は `一部だけ: …` で終了3になり、合格にしない。
- 最後の行が `合格: <件数> 件(未実施 <件数> 件)/ <秒> 秒` で、終了0なら合格である。不一致・未実行・想定外の失敗・時間切れ・0 件は、`不合格: …` で終了1。
  - その前に、`生成器:` の3行・`固定期待:`・`検査入口:`・`旧版:`・`資源の上限(受け継いだ値。比較の前提の外):` の行と、`未実施:`・`不一致:`・`時間の長いケース(旧版):` の行を出す。
  - `時間の長いケース(旧版):` の行は、一致と不一致のケースのうち、旧版の経過の長い順に上位 5 件を `<ID> <秒> 秒(Rust <秒> 秒)` の形で並べる。合格の回にも出るので、1 件あたりの上限(300 秒)までの余裕を機種ごとに見られる(#531)。
  - ケースの旧版と Rust の起動の時間切れは、`不一致: <ID>: 時間切れ(上限 <秒> 秒): 旧版 <真偽>(<秒> 秒)/ Rust <真偽>(<秒> 秒)。旧版の止める前の様子: …` の 1 行だけで出す。「ケースの作り方の誤り」とは出さない。Rust が時間切れなら `Rust の止める前の様子: …` が付く(両方なら両方)。止める前の様子は、2 秒あけて 2 回取ったプロセスグループの `ps` の行(状態・CPU 時間・経過・常駐メモリ・コマンド。Linux では `/proc` の utime+stime も)と、負荷の平均と CPU の数である。待つ間に子が終わったときは、2 回目をその時点で取り、`止める前に終わった(終了値 <値>)` を足す(止める信号が `EPERM` なら、そのことも足す)。2 回の間に CPU 時間が増えていれば動いていた(遅かった)、増えていなければ止まっていた、負荷の平均が CPU の数より大きければ CPU の取り合いで遅かった、と読める(#531)。
  - 通常の条件の旧版・上限を測る実行・起動前の記録の時間切れは、今までどおり別の文で出る(#532 では扱わなかった。#539 で上限と並べ方を決めるときに扱う)。
  - 時間切れの道で止める信号は、#532 から共通の補助の `signal_group` で送る(Mac で回収前の終了済みだけが残るプロセスグループの `EPERM` を、期限つきで送り直す)。
- 比較器は、次の順に流す。どれかが失敗すると、その場で `不合格:` で止まる(固定期待と必須のケースの不一致は、全部を流してから数える)。
  1. 比較器の自己検査 `native/ci/test_r4e.py`(58 件)。落ちた件か、未実施の件があれば止まる。
  2. 旧版用の Python の確かめ(上の版と部品)。
  3. 生成器3本の `--check`(下)。`generate_unicode13.py` は数十秒かかるので、ケースと並べて流し、まとめる前に待つ。
  4. `native/fixtures/r4e/cases.json` の形・決定済みの差の名前・作ったときの旧版のスクリプトの SHA-256 の確かめ。
  5. Linuxだけ: `strace -f -e trace=execve` が `/bin/true` で動き、`execve` が1行になること。
  6. 検査入口の事前の確かめ。隠しの切り替え `R4E_CONTRACT_STARTUP_PROBE` で、ふつう・fd 1 を閉じた・fd 2 を閉じた起動の3通りの記録が `main` の前に取られたことを確かめる。`R4E_CONTRACT_FRAMES` で、呼出履歴の段の表(固定名・行番号・関数・ソースの行)が、旧版の環境の実物のファイルと同じことを確かめる。
  7. Linuxだけ: `LC_ALL=C.UTF-8` の旧版が、`PYTHONUTF8=1` の旧版と同じ結果になること(文字コードの期待の前提)。
  8. 固定期待5 件と、必須のケース805 件。
- 比べ方は次のとおりである。
  - 旧版用と Rust 用に、同じ長さの名前の別々の置き場(`work`・`home`・`tmp`)を作り、同じ手順で同じ形の入力を置く。出力の中の置き場のパスは、決まった印へ置き換えてから比べる。
  - 環境は、旧版が `PYTHONUTF8=1`・`TZ`・`PATH`・`HOME`・`TMPDIR`(後の2つは置き場の中)だけで、Rust はそこから `PYTHONUTF8` を除いたものである。umask は既定で `022`。
  - 終了値・標準出力・標準エラー(実行環境のパスを固定名と相対のパスへ置き換えた後)。
  - 入力の無変更。実行の前後で、入力の種類・モード・内容・リンクの字面・dev・ino・mtime・ctime が変わらないこと(読み取りで変わる atime は除く)。作ったファイルとディレクトリの一覧と、`TMPDIR` に何も残らないことも比べる。
  - XLSX は、自前の ZIP の読み取りで比べる。部分の順・名前・版・旗・方式・CRC-32・展開後の大きさ・内部と外部の属性・追加の欄・注記・ローカルヘッダと中央ディレクトリの一致・隙間なく並ぶことと、展開した各部分のバイトである。
  - `docProps/core.xml` の2つの時刻は、形式と実行の前後の範囲を確かめてから、決まった印へ置き換えて比べる。ZIP の時刻は、実行の前後の現地時刻の範囲に入ることだけを確かめる。
  - 旧版と Rust の XLSX を、旧版用の Python の `zipfile.testzip()` と `openpyxl.load_workbook` で開き、読めるかどうかが同じことを比べる。
  - 子に設定する資源の上限は `RLIMIT_FSIZE` だけで、`setrlimit` でバイト単位に設定する。ほかの上限は受け継いだ値のまま流し、結果の行に記録する。
  - Linuxの外部の道具のケースでは、Rust を `strace -f -e trace=execve` の下で流し、最初の1行(Rust 自身の起動)を除いた `execve` の行が0であることも確かめる。
- 認めた差の判定は、各ケースが宣言した差の名前(`cases.json` の `approved_differences`)だけに当てる。宣言の無い差で一致しなければ失敗にする。
  - XLSX のバイトと実行環境のパスの2つは、すべてのケースに当てる。比較の前提の外の差(Q2・Q5)は、ケースが宣言すると失敗にする。
  - 一時ファイルを使わない差(Q4)は、旧版の失敗が一時ファイルによると3つの条件で見分けたときだけ当てる。当たれば、同じ入力を通常の条件で流した旧版の結果を、Rust の期待にする。
  - 書き込みの途中の失敗(Q1)のケースは、名指しした3行の表だけで流す。`RLIMIT_FSIZE` は次の3通りである。半分と+512バイトは、旧版を先に通常の条件で流して測った大きさから決める。
    - 0(最初の書き出しで失敗する。番地のほかの全部の行を比べる)。
    - 旧版の XLSX の大きさの半分(両方が途中で失敗する)。
    - 旧版の XLSX の大きさ+512バイト(旧版は成功し、Rust だけが失敗する。Q3 も当てる)。512バイトは、`core.xml` の時刻で旧版の圧縮後の大きさが数バイト変わる分である。
  - SIGINT のケースは、信号で終わること・終了値・最後の行・それまでの標準出力を比べる。`ZipFile.__del__` の番地は形式だけを比べる。

件数は、必須のケース805 件と固定期待5 件の、計810 件である。

- 必須のケースの分類ごとの件数は、引数455・環境61・入出力の故障57・入力37・出力先32・信号32・表の取り出し30・既存テストからの転記27・セルの型と値22・シート名22・生成したケース20・書き込みの失敗7・外部の道具2・CSV の経路の扱い1 である。
  - 既存テストからの転記27 件は、`scripts/test_export_doc.py` の13 件のうち11 件の場面から作った。CSV の経路だけの2 件は転記しない(Rust に CSV の経路が無いため)。
  - 生成したケース20 件は、決まった種(482)から作る20組×16個=320個の Markdown を、1組1回の起動で流す。
- 固定期待5 件は、旧版の出力(終了値・標準出力・標準エラー・展開した各部分)を `native/fixtures/r4e/expected/` に固定したものである。旧版の環境がずれたときに気づくために置く。
  - ① 1つの表の基本形。② 複数の表と重複名。③ 数式・誤りの型・空のセル・右の空セル。④ 長い値・CJK・前後の空白・`<br>`。⑤ UTF-8 でないファイル名のシート名と、エスケープの要る見出し。
  - テーマと書式の SHA-256 も固定する。
- Linuxだけのケースは、必須の24 件と固定期待の⑤である。
  - UTF-8 でないファイル名の3 件(Mac の標準のファイルシステムは作れない)と、`/dev/full` の3 件(Mac に無い)。
  - 標準エラーへの書き込みで止まったことを `/proc/<pid>/syscall` と `wchan` で確かめる信号の18 件(Mac に無い)。
- Macでは、Linuxだけのケースを流さず、件数つきで「未実施」と記録する。Linuxだけの事前の確かめ(7)と、外部の道具の2 件の `strace` の確かめも「未実施」に数える。
  - 810 件のうちMacで流さないのは25 件である(Linuxだけのケース24 件と、固定期待の⑤)。だから、流れて一致するのは785 件(810-25)である。
  - 未実施は、その25 件に、810 件の外の確かめ5 件を足した30 件である。5 件は、`strace` の2 件・`LC_ALL=C.UTF-8` の事前の確かめ・Linuxだけの自己検査1 件・`generate_expected.py --check` の中の05である。
  - 「固定期待の⑤」は比較の1 件である。「`generate_expected.py --check` の中の05」は生成器の確かめの中の1 件で、数え方が別である。
  - CIの実測(下の表)は `合格: 785 件(未実施 30 件)` である。数え方は `check_r4e.py` の `summarize` が決める(流して一致した件数と、未実施の行の数)。
  - Macで1 件も流れなければ失敗にする。

比較器の自己検査(`test_r4e.py`、58 件)は、比較器が次のものを合格にしないことを確かめる。

- 時間切れ(#531): 時間切れを「ケースの作り方の誤り」と出すこと・時間切れの行に上限と両側の経過と止める前の様子が無いこと・止めた後に様子を取ること・止める前の 2 秒の間に子が終わったときに時間切れにしないこと・パイプを持つ孫と持たない孫を止め残すこと・止める前の様子を `Run` の欄に入れ忘れること・時間の長いケースの行が無いか、未実施と想定外の失敗のケースを数えること。
- 壊した結果(セル・型・太字・列幅・固定・シート名・部分の順・ZIP の欄・時刻の範囲・終了値・出力・入力の変更)。
- 宣言の無い差と、対象外の差(利用者が渡したパスの置き換え・入力の本文の偽の `File` の行)。
- 0 件・未実行・想定外の失敗・`--only` の回。
- 旧版の環境の違い・起動前の記録の無い検査入口・旧版の実物と違う呼出履歴の段の表。
- Q4 の見分けには、旧版の実際の標準エラーを入力として入れる。2つ目の呼出履歴が `get_stream` の形・2つ目が無い形(umask `277`・`477`)・`No usable temporary directory found` の3通りである。
  - Q1 の実際の標準エラー(2つ目が `ZipFile.__del__` の形)を、一時ファイルによると見分けないことを確かめる。
  - 一時ファイルによる失敗を、Q1 の比べ方で合格にしないことも確かめる。

生成物は、生成器の `--check` で、固定したファイルと一致することを確かめる。比較器も最初に同じ3本を流す。

```bash
python3 -B native/fixtures/r4e/generate_cases.py --check
python3 -B native/fixtures/r4e/generate_expected.py --legacy-python "$legacy_venv/bin/python" --check
"$legacy_venv/bin/python" -I -B native/fixtures/r4e/generate_unicode13.py --check
```

- `generate_cases.py` は、2回作って同じバイトになり、`cases.json` と一致するかを確かめる。どの Python 3.10 以上でもよい。
- `generate_expected.py` は、置き場を作り直して旧版を流し、印へ置き換えた後の内容が、保存した固定期待とバイト単位で一致するかを確かめる。
- `generate_unicode13.py` は、CPython 3.10.11(`unicodedata` 13.0.0)で流す。Unicode の表 `unicode13.rs` を作り直し、固定したファイルと一致するかを確かめる。違う版の Python では、何も書かずに失敗する。

#### 手元のLinux実装検証(2026-11-12)

実装commitは`acef6ca798341a4a7e26f02c2c542db4f8ff4237`である。基準は main 942a4de。Linux x86_64・通常利用者で流した。旧版用の Python は CPython 3.10.11、この機械の `python3` は 3.10.12、`strace` は 5.16 である。

- `check_r4e.py` は、musl の release と gnu の debug の `r4e_contract` で、どちらも `合格: 810 件(未実施 0 件)` だった。約40〜60秒である(同じ機械で並べて動く処理の量で変わる)。
- 比較器の自己検査50 件、exampleの単体テスト114 件、生成器3本の `--check`、`build.py test` の91 件が成功した。
- この記録はMac・Linux arm64・最低OS実機の動作、PR用CI、最新mainを含む最終SHAの全回帰テストの成功を意味しない。

#### CIの必須接続と時間

- R4E の比較は、新しい2つの必須のジョブで流す。理由(`build` の時間の予算)は [設計のR4E節](design.md#markdown-の表の-xlsx-出力r4e) にある。
  - `r4e`: `build` の後に、4機種で、`build` の2本の `r4e_contract` のそれぞれで比べる。上限30分。#516 の後は、2本が同じことを `cmp` で確かめてから、1本目だけで比べる。
  - `r4e-universal`: `combine` の後に、Mac 2機種で、署名後の1本で比べる。上限30分。
  - `distribution` は、2つのジョブの成功を待つ(`needs` の末尾に足した)。R4E の比較が落ちたら配布用 tar を作らない。
- 旧版用の venv は、各ジョブで Python 3.10.11 から `r4e-requirements.txt` で作る。Linuxのジョブは、`strace` を入れて動くことを最初に確かめる。
- `check_workflow.py` は、`native.yml` の必須のジョブの集合(`REQUIRED_NATIVE_JOBS`)が欠けていないことと、`r4e`・`r4e-universal` の工程と機種を確かめる。ほかの担当がジョブを足すときは、この集合の末尾に足す。
- `check_r4e.py` は、Linux だけのケースの ID(24 件)と固定期待(⑤)を固定の集合で持つ。`cases.json` の `linux_only` と違えば、Linux でも Mac でも失敗する。Mac で黙って未実施が増えないようにするため。
- 時間の実測は、PR の前に同じ内容の確かめ用 commit(`3bde8a8`。マージしないブランチ)で流した [Native run 43162803365](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/43162803365)(attempt 1・15ジョブ成功)の値である。`distribution` の `needs` と上の2つの固定は、この run の後に足した。PR の CI の値は PR の本文に記す。

| ジョブ | 機種 | 比較の結果の行(2本ある所は1本目・2本目) | ジョブの時間 |
|---|---|---|---|
| `r4e` | Linux x86_64 | `合格: 810 件(未実施 0 件)`(98秒・98秒) | 3分55秒 |
| `r4e` | Linux arm64 | `合格: 810 件(未実施 0 件)`(63秒・64秒) | 2分46秒 |
| `r4e` | Mac arm64 | `合格: 785 件(未実施 30 件)`(66秒・64秒) | 2分57秒 |
| `r4e` | Mac x86_64 | `合格: 785 件(未実施 30 件)`(315秒・291秒) | 11分18秒 |
| `r4e-universal` | Mac arm64 | `合格: 785 件(未実施 30 件)`(65秒) | 1分43秒 |
| `r4e-universal` | Mac x86_64 | `合格: 785 件(未実施 30 件)`(242秒) | 5分14秒 |

- Mac の未実施 30 件は、810 件のうちの25 件(Linux だけのケース24 件・固定期待の⑤)と、810 件の外の5 件(strace の2 件・`LC_ALL=C.UTF-8` の事前の確かめ・Linux だけの自己検査1 件・`generate_expected.py --check` の中の05)である。Mac arm64 の `r4e` のログ(run 43162803365 の job 131011961184)の「未実施:」の行で数えた。2026-11-12 に、R4E の作業をまとめる担当と文書のレビュアーが、1 本の比較あたり 30 行あることを確かめた(job には比較が 2 回流れるので、job 全体では 60 行)。
- Mac 2機種と Linux arm64 でも、比較器の事前の確かめ(`検査入口: 起動前の記録 3 通り…が一致`)が通った。起動前の関数は4機種で呼ばれている。
- `build` に増えた時間は、ばらつきの中だった。Mac x86_64 で、example の単体テストが約5秒、release のビルドが1回29〜31秒(R4E の前の main の run 43114316373 では35〜37秒)。`build` の全体は Mac x86_64 が39分30秒、Mac arm64 が28分32秒、Linux arm64 が29分33秒、Linux x86_64 が26分9秒だった(上限60分)。
- 確かめ用の run の前に、Mac と CI の Linux だけで出る失敗を4つ直した(テストの子の信号の届き方・テストの errno の番号・比較器の自己検査の skip の数え方・`/proc` の `wchan` の名前に頼った判定)。経緯は [Issue #482](https://github.com/Yuki-Maeda-valour/workflow/issues/482) の追加修正記録にある。

#### 旧版の時間切れ(#531・2026-11-26 の記録)

- 2026-11-26 に、CI の Mac x86_64 で、ケース `tables/columns-18278`(18,278 列の表)の旧版が 1 件あたりの上限 300 秒に当たり、比較が落ちた(main の push〈PR #528 の merge〉の Native run 45677569119 の attempt 1・`r4e-universal (macos-x86_64, macos-15-intel)`・job 139463316274)。
  - 記録の行は `旧版の終了値が想定(終了 0)と違う: ('signal', 'SIGKILL')。ケースの作り方の誤り` と `時間切れ: 旧版 True / Rust False` の 2 行で、同じ 1 回の時間切れから出ていた。
  - 失敗した回は、同じジョブの合格した回より全体に約 1.8〜2 倍遅かった(`経過: 800 / 805 件` が 414 秒。合格した 3 回は 199〜227 秒)。
- 手元(Linux x86_64・本家 CPython 3.10.11・openpyxl 3.1.5)では、このケースの旧版は 1 本だけで 11〜26 秒かかり、ほぼすべてが CPU 時間だった(最大 RSS 63 MB)。16,385 列と 18,279 列も 20 秒ほどかかる。
  - CI で 300 秒に当たった理由(遅かったのか止まっていたのか)は、当時の記録からは決められない(未確認)。
- 直し(`native/ci/check_r4e.py`): 上の「最後の行」の説明のとおり、時間切れを「ケースの作り方の誤り」と出さず、上限・両側の経過・止める前の様子を 1 行で出す。合格の回にも、旧版の経過の長いケースを出す。
  - 上限(300 秒)・並べ方(`case_weight`。`wide_table` のケースを最初に流す)・比べる中身は変えていない。上限や並べ方を変えるかは、`時間の長いケース(旧版):` の記録で余裕が分かってから決める。
  - 上限を過ぎた時点で時間切れと決める。止めるのは 2 秒後で、その間も出力を読み続け、止める信号は必ずプロセスグループへ送る。待つ間に旧版が終わっても時間切れのまま(上限を実質延ばさない)。
- 確かめ:
  - 再現(作業機。Linux x86_64): main のコピーの上限を 5 秒にして `--only '^tables/columns-18278$'` を流すと、上の 2 行が出た。直した後のコピーでは、時間切れの 1 行だけが出て、2 回の様子(CPU 時間 5.02 秒 → 7.05 秒。動いていた)と負荷の平均が入った。
  - 上限を変えずに全体を流すと、`合格: 810 件(未実施 0 件)/ 44 秒` で、`時間の長いケース(旧版):` の 1 位は `tables/columns-18278` の 17.2 秒だった(作業機)。
  - テストを 8 件足した(50 件から 58 件)。直す前の比較器では、孫を止める 2 件を除く 6 件が `AssertionError` で落ちる(孫を止める 2 件は、直す前も上限で必ず止めるので通る。直しで弱めないための確かめ)。
  - わざと入れる誤り(変異)で確かめた: 7 つのどれでも、名前を挙げたテストが落ちる(Issue #531 の完了条件 2)。
  - Mac での様子の行の実物と、Mac x86_64 の `tables/columns-18278` の秒数は未確認。PR の CI の記録で確かめる。

#### 未確認の条件

- Macの実機と最低のOSの版、数 GB の入力。
- 部品が65535個を超える ZIP64 の欄(旧版で現実的な時間で流せない。数と大きさで決まる規則は `zip.rs` の `count_needs_zip64` にある)。
- 処理の後半(起動から約300ミリ秒より後)に届いた SIGINT の呼出履歴の行(Rust がその前に終わるので、並べて比べられない)。

CIの必須接続は [CI入口の説明](../native/ci/README.md)にある。
R4Eの検査用実行物はCI内の転送だけに含め、配布用の`native-dist.tar`には含めない。

### R4D-1 の reftable の比較

#481 の診断の reftable の読み取りは、製品 CLI へ未登録・未配布の開発用実装である。
[契約](design.md#診断の-reftable-の読み取りr4d-1)、[API](../native/README.md#診断の-reftable-の読み取りr4d-1) を参照する。

- 言葉: reftable は、Git が参照(ブランチ名などと、その指す先)を表の形のファイルに保存する形式である。
  - table は reftable の 1 つのファイル、stack は `tables.list` に並んだ table を古い順に重ねた全体である。
  - section は table の中の、種類ごとのまとまり(参照・object・log など)である。block は section の中の 1 つの区切りである。
  - varint は長さが変わる整数の書き方である。
  - header と footer は table の頭と末尾の管理情報、CRC は誤りを見つけるための検査値である。
  - index は、目的の block を探すための索引の block である。
  - シンボリック参照は、ほかの参照を指す参照である(例 `HEAD` → `refs/heads/main`)。
- G1 の table は次の 9 個である。
  - T1: 版 1 の sha1。T2: 版 2 の sha1。T3: 版 2 の sha256。
  - T4: シンボリック参照と、UTF-8 でない名前を含む。
  - T5 と T6: 削除の印を含む 2 段の stack の、古い table と新しい table。
  - T7: 2 段の index。Rust の検査の定数 `T7_TABLE` と同じバイト列である。
  - T8: 本物の git の sha1。T9: 本物の git の sha256。

#### 流し方と前提

比較のテストには `#[ignore]` の印を付けたので、通常の `cargo test --locked` では流れない(結果は `ignored`)。比較は、下のコマンドの `-- --ignored --exact …` の行か `build.py r4d1` で流す。CI は `r4d1` のジョブで流す。専用の実行物は要らない。

```bash
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && cargo test --locked -p dev-workflow-cli --test diagnostic_reftable -- --ignored --exact rust_matches_the_legacy_reftable_reader_on_every_input)
python3 -B native/ci/build.py r4d1 --platform <機械>
python3 -B -m unittest discover -s native/ci -p 'test_diagnostic_reftable.py'
```

- 前提は Python 3.10 系・root 以外の利用者・reftable を作れる git 2.45 以上である。欠ければ失敗にする(skip にしない)。
- 比較器は標準ライブラリだけを使う。`requirements-dev.txt` の依存は要らない。
- 古い git のために別の git の場所を渡す口は無い。
- git 2.56.0 で確かめた。2.45〜2.55 は手元では未確認である。
- 流れは、比較器の `--generate` が入力と旧版の結果を作る → Rust が同じ条件で動かす → `--compare` が全件を並びまで比べる、である。
- `--compare` は、自己検査 21 件の合格、件数の下限、読んだ後に入力が変わっていないこと、T7 の定数の一致も確かめる。
- 差し込みを入れた Rust の結果では、「量」の条件の入力だけを `--compare --expect-mismatch` で流し、不一致が出ることで比較が働くことを確かめる。
- 比較の検査 1 回の中の、すべての起動の上限は 900 秒である。比較器は git の各呼び出しに 60 秒の上限を付ける。

#### 入力の組と件数

予算の条件は「通常」「期限切れ」「停止」「N 回目の確かめで期限」「`management_output` の上限を L にする」である。

| 組 | 入力 | 件数(hp-pc の実際の値) |
|---|---|---|
| G1 | T1〜T9(合計 4,740 バイト)の全ての長さの切り詰めと、各位置の 1 バイトの変異 | 切り詰め 4,749・変異 18,960 |
| G1h | header と footer の欄の各バイトの変異(footer の header と CRC は作り直す) | 2,352 |
| G2 | 既存の 12 件の検査と同じ内容・2001 件以上の参照・空の stack・log だけの table・一覧の文法の異常・順の異常 | 36 |
| G3 | 上限と順の境界(合計 200MiB・一覧の 1 行 4096 バイト・名前と指す先 1024 バイト・varint) | 14 |
| G4 | ファイルの代わりのリンクや FIFO・権限・リンクを含むパス・相対パス・NUL・空のパス・誤ったハッシュの形式 | 24 |
| G5 | 予算だけの操作(9 種類の境界・桁あふれ・期限の固定・停止の印) | 24 |
| G6 | 本物の git の stack(10 リポジトリ。共有の stack 10・linked worktree の stack 4) | 14 |
| G7 | UTF-8 でないバイトを名前に含むフォルダの下の stack(Linux だけ) | 1 |

- T8(本物の git の sha1)は 450 バイト、T9(本物の git の sha256)は 2,735 バイトである。T9 の ref index・object・log・log index の位置はどれも 0 でない。
- 件数の下限は、G1・G1h・G6 は式と一致、G2〜G5 は一覧の長さと一致、性質(`git-*`・`nonutf8-*`・`table-object-section`)は 1 以上である。入力は合計 26,174 件で、不一致は 0 件だった。
- Mac(APFS)は G7 の入力を作れず、`R4D-1 作れなかった入力: g7-nonutf8-directory(darwin)` の行を出す(run 43146215798 の Mac 2 つで確かめた)。
- 本物の git は `GIT_TEST_REFTABLE_AUTOCOMPACTION=false` で自動の圧縮を止め、複数の table と削除の印を残す。
- 旧版の実行の回数は合計 193,905 回で、上限 300,000 回の内側である。うち G1 の切り詰めが 97,809 回、変異が 76,895 回、G1h が 18,382 回で、ほかの組(G2〜G4・G6・G7)が 819 回である(和は合計と合う)。
- 設計の見積もりと実測の差は次のとおりである。
  - 見積もり: 旧版の実行は約 20 万回、G1 は約 5.5KB、T9 は git 2.56.0 で 2,857 バイト。
  - 実測: 旧版の実行は 193,905 回、T1〜T9 の合計は 4,740 バイト、T9 は 2,735 バイト。
  - T9 の差の理由は未確認である。設計の 2,857 バイトは、検証担当が `git refs optimize`(table をまとめる操作)の後の table で測った値で、生成器の作り方(1 回の `update-ref --stdin` が作った table を取り出す)と違うためと推測される。
  - 目安(hp-pc で 120 秒以内・Mac Intel で 400 秒以内)は満たした。hp-pc の要約の行は最大 34.2 秒、Mac Intel は 136.4 秒である。
- 上限を超えたときは、設計の順(T1〜T8 の変異の「量」の条件を減らす → 全件を当てる変異の table を 1 つにする)で減らす。今回は減らしていない。

#### 時間の記録(hp-pc。Linux x86_64・git 2.56.0)

- 2026-11-11〜12 に hp-pc で流した 6 回の観測値である。ほかの担当が同時に走っていたかは未確認である。物差しは CI の表と同じに分ける。
  - 比較器の要約の行の秒(生成と比べる処理。Rust の実行を含まない): 25.1〜34.2 秒。
  - 旧版の生成: 15〜18.7 秒。
  - Rust の実行: 8.1〜9.4 秒(ほかに約 9.6 秒の回があった)。
  - 比較の検査の関数そのものの時間は別に測っていない(要約の行の秒と Rust の実行の和は約 33〜44 秒で、下の `diagnostic_reftable` 全体の時間の大半を占める)。
- `cargo test --locked -p dev-workflow-cli --test diagnostic_reftable` 全体(22 件)は 36〜47 秒だった。
- `cargo test --locked` 全体は、ビルドを含めて 2 分 32 秒〜2 分 49 秒だった。
- 上の `cargo test` の値は、#481 の時点の手元で、比較を通常の `cargo test --locked` で流していたときに測った値である。#488 の後、比較は `r4d1` のジョブか `build.py r4d1` で流す。`r4d1` のジョブの時間は PR の本文に書く。
- 自己検査(`native/ci/test_diagnostic_reftable.py`)は 8〜9 秒である。
- 上限との余裕(CI の Mac Intel の `cargo test` 全体は 2026-11-11 の main で約 528 秒だった)。
  - この 528 秒は、2026-11-11 の main(#481 より前)の値である。R4D-1 の比較は含まない(`task_digest` の比較の約 416 秒を含む)。
  - #488 の後、比較は `r4d1()` の 1 回 1,800 秒の上限と、比較の 900 秒の上限の両方が効く。CI では、checkout と `prepare` の後に `r4d1()` が始まるので、`r4d1()` の 1,800 秒より先に、ジョブの上限 30 分に当たる。
  - build のジョブ全体の上限は 120 分(`.github/workflows/native.yml` の `build`。S2L #468 の前は 60 分)である。R4R #473 の merge(942a4de)の push の [Native の run 43114316373](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/43114316373) で、Mac x86_64 の build のジョブは 47 分 10 秒だった。

#### 期限の検査の測定値

実時間の期限の検査は、期限 2 秒・待つ長さの上限 10 秒で、読み取りの k 回目の後に期限を過ぎるまで待ち、次の確かめが `time-limit` になることを確かめる。k は先頭・中央・末尾(T7 の stack は読み取り 25 回)である。

- hp-pc で、予算を作ってから k 回目の読み取りに着くまでの時間は、k=1/13/25 で 0.009〜0.024 / 0.078〜0.139 / 0.095〜0.219 ミリ秒だった(観測した全部の回)。
- 値は `cargo test` のログに `R4D-1 期限の検査:` の行で残る。
- 期限の 2 秒は、#469 の決まり(CI での実測の最大の 4 倍以上)に合わせた。

#### CI の値(commit dbb5888 の push。Native の run 43146215798・attempt 1・全ジョブ成功)

[Native の run 43146215798](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/43146215798) の build のジョブの値である。#481 の時点では、比較は build のジョブの中で流していた。以降の表の時間は、その時点の測定値である。

| 機械 | git | 比較の時間(要約の行) | 旧版の生成 | Rust の実行 | `diagnostic_reftable` 全体 | 期限の検査 k=1/13/25(ミリ秒) | build のジョブ全体 |
|---|---|---|---|---|---|---|---|
| linux-x86_64(ubuntu-24.04) | 2.56.0 | 46.9 秒・入力 26174 件・不一致 0 | 30.7 秒(193,905 回) | 14.5 秒 | 69.48 秒 | 0.021 / 0.142 / 0.165 | 25 分 04 秒 |
| linux-arm64(ubuntu-24.04-arm) | 2.56.0 | 37.6 秒・入力 26174 件・不一致 0 | 24.0 秒(193,905 回) | 11.9 秒 | 66.13 秒 | 0.009 / 0.107 / 0.128 | 26 分 10 秒 |
| macos-arm64(macos-15) | 2.56.0 | 65.2 秒・入力 26173 件・不一致 0 | 47.0 秒(193,904 回) | 26.1 秒 | 103.95 秒 | 0.024 / 0.401 / 0.589 | 27 分 36 秒 |
| macos-x86_64(macos-15-intel) | 2.55.0 | 136.4 秒・入力 26173 件・不一致 0 | 98.2 秒(193,904 回) | 40.1 秒 | 201.12 秒 | 2.342 / 0.244 / 1.483 | 38 分 51 秒 |

- 4 つとも、差し込みの回は「不一致 6689 件・期待どおり失敗」、比較器の自己検査は 21 件合格だった。
- Mac の 2 つでは `R4D-1 作れなかった入力: g7-nonutf8-directory(darwin)` の行が出て、`g7-nonutf8-directory=0` だった。
  - 入力は Linux より 1 件少ない 26173 件、旧版の実行も 1 回少ない 193,904 回である。
  - Linux の 2 つは `g7-nonutf8-directory=1` だった。
- Mac Intel の git は 2.55.0 で、T9 を含む入力の生成が通った(生成器の大きさと section の確かめを通過)。2.45〜2.54 は未確認のままである。
- 期限の検査の最大は、Mac Intel の k=1 の 2.342 ミリ秒だった。その 4 倍(約 9.4 ミリ秒)は期限 2 秒より十分小さいので、期限は 2 秒のままにする。
- verify-universal のジョブは、Mac Intel が 17 分 44 秒、Mac arm64 が 11 分 20 秒だった。

上限との余裕。
- 比較器の上限 900 秒に対し、最大は Mac Intel の 136.4 秒(`diagnostic_reftable` 全体は 201 秒)だった。
- build のジョブの最大は 38 分 51 秒で、当時の上限 60 分に対し約 21 分の余裕があった。
- ただし、R4R #473 の merge(942a4de)の push の [Native の run 43114316373](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/43114316373) で、Mac Intel の build のジョブは 47 分 10 秒だった(R4R の比較が加わったためと推測される)。
  - R4D-1 の分(`diagnostic_reftable` 全体の約 3 分 21 秒)を足すと、約 50 分 31 秒の見積もりになる(推測)。この見積もりは、比較を build のジョブで流す #481 の形の値である。
  - #488 で比較を `r4d1` のジョブへ移した。build のジョブからは、比較の分が減ると推測される。Mac Intel では、比較器の要約の行 136.4 秒と Rust の実行 40.1 秒を含む約 3 分である(推測。上の CI の値の表から取った。`diagnostic_reftable` 全体は 201 秒)。単体テスト 21 件とビルドは残る。
  - 実測は、PR の CI で確かめて PR の本文に書く。

### R4D-3 の保護記録と参照の比較

#485 の保護記録の形式の検査・実名と REV の検査・参照の名前と中身と解決は、製品 CLI へ未登録・未配布の開発用実装である。
[契約](design.md#保護記録の形式の検査と参照の解決r4d-3)、[API](../native/README.md#保護記録の形式の検査と参照の解決r4d-3) を参照する。
後半(保護記録と実物の結び付け・専用の管理領域・子の起動・本物の `take` の記録での `State` 全体の比較)は [R4D-3b の比較](#r4d-3b-の結び付けと専用の管理領域の比較)(#544)で比べる。

#### 流し方と前提

比較のテストには `#[ignore]` の印を付けたので、通常の `cargo test --locked` では流れない(結果は `ignored`)。比較は、下のコマンドの `-- --ignored --exact …` の行か `build.py r4d3` で流す。CI は `r4d3` のジョブで流す。専用の実行物は要らない。

```bash
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && cargo test --locked -p dev-workflow-cli --test diagnostic_state -- --ignored --exact rust_matches_the_legacy_state_and_ref_checks_on_every_input)
python3 -B native/ci/build.py r4d3 --platform <機械>
python3 -B -m unittest discover -s native/ci -p 'test_diagnostic_state.py'
```

- 前提は Python 3.10 系・root 以外の利用者・`sys.get_int_max_str_digits()` が 4300 であることである。欠ければ失敗にする(skip しない)。
- 本物の `take` の組(T)は、Linux では bash 4.0 以上と git 2.45 以上も前提にする。欠ければ失敗にする。
- Mac では、`take` の前に、PATH の bash(4.0 以上)・git(2.45 以上)と、旧 `implement-guard.sh` が要る GNU の `stat`・`find`・`grep` を確かめる。
  - 足りなければ `R4D-3 作れなかった入力: T(darwin・<足りない物>)` の行を出し、その機械では T の下限を 0 にする(4 つの repo をまとめて外す)。
  - brew で道具は入れない。T は、本物の `take` が作った記録が形式の検査(`check_manifest`・`parse_records`・`parse_origins`)を旧版と同じ結果で通るかの確かめである。
  - 関数ごとの比較(F〜Q)は 4 機種すべてで流すので、Mac で T が欠けても、比べる関数の範囲は減らない。CI の Mac で T を流せたかは、PR の本文に書く。
- 比較器は標準ライブラリだけを使う。`requirements-dev.txt` の依存は要らない。
- 流れは、比較器の `--generate` が入力と旧版の結果(`cases.json`)を作る → Rust が同じ条件で動かす → `--compare` が全件を比べる、である。
  - `--compare` は、比較器の自己検査(`native/ci/test_diagnostic_state.py`。21 件)も中で流す。
  - M の組の 1 件の理由を変えた Rust の結果を `--compare --expect-mismatch` へ渡し、不一致が出ることで比較が働くことを確かめる。
- 比較の検査 1 回の中の、すべての起動の上限は 900 秒である。`build.py r4d3` の 1 回の上限は 1,800 秒、ジョブの上限は 30 分である(R4D-1 と同じ)。
- 比較器は、本物の `take` と記録を作るための git を `scripts/support_native.py` の `run_command` で起動し、120 秒・60 秒の上限を付ける。
- 本物の `take` の保護領域は、実 HOME の下の新しい 0700 のフォルダに作り、終わったら消す(`take` は /tmp・TMPDIR・repo の下の保護領域を拒むため)。
- 乱数の入力は、種を固定した `random.Random(485)` で作る。

#### 入力の組と件数

予算の条件は「通常」「停止の印」「N 回目の確かめで期限」である。M・K・R の組は、各入力で、通常の回数 k に対して N=1〜k+1 の全部と停止の印を流す。ほかの組は通常だけを流す。

| 組 | 対象 | 件数の下限 | 件数(hp-pc の実際の値) |
|---|---|---|---|
| F | `cfield` | 400 | 1,072 |
| L | `lines`・`integer` | 80 | 112 |
| M | `check_manifest` | 300 | 386 |
| C | `parse_records` | 200 | 443 |
| O | `parse_origins` | 120 | 161 |
| A | `ancestors` | 20 | 71 |
| P | `literal`・`revision` | 200 | 213 |
| V | `valid_ref` | 100 | 114 |
| K | `parse_packed_refs`・`parse_loose_ref` | 120 | 128 |
| R | `resolve_refs` | 200 | 226 |
| H | `head_from_file`・`head_from_reftable` | 60 | 118 |
| Q | `oid` | 80 | 89 |
| T | 本物の `take` の記録(files・sha256・reftable・linked worktree) | 4(Linux) | 4 |

- 件数は入力の数である。1 つの入力を予算の条件の数だけ流しても 1 件と数える。比べた結果の数(入力 × 条件)は `R4D-3 比べた結果:` の行に出る。
- hp-pc では、入力は合計 3,137 件、比べた結果は 9,304 件で、不一致は 0 件だった。`R4D-3 予算の条件:` は M=386・K=128・R=226 だった。
- 件数の下限に加え、各組の名前付きの入力(境目の入力。比較器の `REQUIRED_TAGS`)が 1 件以上あることも確かめる。
- `parse_records` と `parse_origins` は、予算の確かめの回数を比べない(旧版は `State.__init__` の中の `manifest` と、`origins` の後の結び付けで予算を使うため)。
  - 比較器は、旧版の `origins` の回数が `candidate` の数と同じことを別に確かめる。
- T の 3 つの関数(`check_manifest`・`parse_records`・`parse_origins`)の旧版の結果は、どれも成功でなければならない。

#### 旧版の CLI の検査との分担

- 旧版のテスト `scripts/test_diagnostic_state.py`(`:30`・`:50` など)は、壊した記録を旧版の CLI へ渡して終了値 22 を確かめる。
- これらは、CLI の比較(R4D-5 #487)で比べる。R4D-3 の比較は、同じ形式の検査を関数の単位で比べる。

#### 変異の確かめ(手元だけ)

hp-pc で、Rust に 1 か所ずつ誤りを入れて比較を流し、どれも不一致になることを確かめた(2026-11-27。入れた誤りは戻した。件数は O の `distinct-names` を足した後で、C の `row-order-*` を足す前の入力の値)。

| 入れた誤り | 不一致 |
|---|---|
| `integer` の桁の上限を 4299 にする | 10 件 |
| `resolve_refs` の `cat-file` の名前を並べ替えない | 196 件 |
| `rev-parse` の出力の上限を 4095 にする | 61 件 |
| `check_manifest` の 1 行目の予算の確かめを省く | 1,270 件 |
| `oid` で記録が 0 件でも値を UTF-8 に変換する | 1 件 |
| 同じフォルダのとき、共有の値を入れ直さない | 241 件 |
| `parse_origins` の名前の重なりを大文字と小文字を区別せずに見る | 1 件 |

- 最後の誤りは、O の組に大文字と小文字だけが違う名前が無かったため、最初は見つけられなかった。名前付きの入力 `distinct-names` を足して見つけられるようにした。

#### 旧版のコピーでの確かめる順の入れ替え(手元だけ)

C の組が、`State.__init__` の context の行(:82-91)の確かめる順を見分けられるかを、旧版のコピーで確かめた(2026-11-27・hp-pc)。
- コピーは作業場所の外の一時フォルダに作り、確かめた後に消した。旧版そのものは変えていない。
- 入れ替えたコピーで C の入力を動かし、元の旧版の結果と比べた。Rust は元の旧版と全件一致したので、違った件数は、比較器が出す不一致の件数と同じになる。
- 実装の独立レビューで、C の 363 件ではどの入れ替えも見分けられないと分かった。同じ行に結果の違う 2 つの誤りを持つ入力(名前 `row-order-*`。80 件)を足した。

| 入れ替え | 足す前の 363 件 | 足した 80 件 |
|---|---|---|
| (1) :85 の `cfield` を :86 の形式の確かめの後へ | 0 件 | 10 件(`row-order-cfield-format`) |
| (2) :82 の `integer` を読む順を逆に | 0 件 | 20 件(`row-order-integers`) |
| (3) :89 の第 11 欄の確かめを :90 の `integer(f[11])` の後へ | 0 件 | 10 件(`row-order-held-size`) |
| (4) :91 の第 13 欄の確かめを :90 の前へ | 0 件 | 10 件(`row-order-size-kind`) |
| (5) :83 の番号と親の確かめを、深さと有効の `integer` より先に | 0 件 | 10 件(`row-order-binding-integers`) |
| (6) `cfield` を :82 の `integer` より先に | 0 件 | 10 件(`row-order-cfield-integers`) |

- 入れ替えないコピー(対照)では、どちらも 0 件だった。
- 足した 80 件はどれも、2 つの誤りを 1 つずつ入れると旧版の結果が違う(`state-schema` と `value-error`、`state-schema` と `unsupported-format`)ことも確かめた。結果が同じになる 2 つの誤りは無い。
- `row-order-cfield-size`(引用の誤りと第 12 欄の 4301 桁)は、`cfield` を :90 の後へ動かす入れ替えを見分けるための入力である。

#### 時間の記録(hp-pc。Linux x86_64・git 2.56.1・Python 3.10.12)

- 2026-11-27 に流した観測値である。ほかの担当が同時に走っていた(負荷平均は 6〜19)。
- 生成(旧版の実行 9,224〜9,304 回と、本物の `take` 4 回): 2.7〜10.2 秒。本物の `take` と記録の読み取りは 1 つ 0.5〜2.9 秒だった。
- Rust の実行: 0.5〜1.3 秒。
- 比較器の要約の行の秒(生成と、比べる処理と自己検査): 15.7〜35.2 秒。
- 比較のテスト全体(`diagnostic_state` の比較の 1 件): 17.0〜37.7 秒(長い方は負荷平均 19 のとき)。比較器の自己検査(`test_diagnostic_state.py`)を単独で流すと 11〜23 秒だった。
- 設計の見積もり(旧版の実行は 60 秒以内・比較は 120 秒以内)より短かった。
- CI の 4 種類の機械での時間は、この文書を書いた時点では未確認である。PR の CI で測って PR の本文に書く。

### R4D-2 の JSON と Reader の比較

#484 の診断の厳密な JSON・base64・確認用の値・応答の符号化と `Reader` は、製品 CLI へ未登録・未配布の開発用実装である。
[契約](design.md#診断の-json-と上限付きの読み取りr4d-2)、[API](../native/README.md#診断の-json-と上限付きの読み取りr4d-2) を参照する。

- 言葉: 筋書きは、比較器が作るフォルダの木と、その上で `Reader` に行わせる操作と、途中でファイルを変える操作の並びである。
  - 予算の操作の列は、予算の `check` と `charge` を呼んだ順と値の列である(`charge` の記録の後に、その中の `check` の記録が並ぶ)。
  - 二分探索は、範囲を半分ずつに狭めて境目を探すやり方である。

#### 流し方と前提

比較のテストには `#[ignore]` の印を付けたので、通常の `cargo test --locked` では流れない(結果は `ignored`)。比較は、下のコマンドの `-- --ignored --exact …` の行か `build.py r4d2` で流す。CI は `r4d2` のジョブで流す。

```bash
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && cargo test --locked -p dev-workflow-cli --test diagnostic_runtime -- --ignored --exact rust_matches_the_legacy_runtime_parts_on_every_input)
python3 -B native/ci/build.py r4d2 --platform <機械>
python3 -B -m unittest discover -s native/ci -p 'test_diagnostic_runtime.py'
```

- 前提は Python 3.10 系・root 以外の利用者・`sys.get_int_max_str_digits()` が 4300・`sys.getrecursionlimit()` が 1000 である。欠ければ失敗にする(skip にしない)。
  - 比較器は `python3 -B` で起動されるので、環境の `PYTHONINTMAXSTRDIGITS`(整数の桁の上限を決める環境変数)が同じプロセスの旧版の上限を変えうる。上の確かめで、その場合を失敗にする。
  - 比較器は標準ライブラリだけを使う。`requirements-dev.txt` の依存は要らない。git も要らない。
- 流れは、比較器の `--generate` が入力と筋書きの一覧(`cases.json`)と旧版の結果(`legacy.json`)を作る → Rust が同じ入力と筋書きを動かす → `--compare` が全件を並びまで比べる → 差し込みの回を `--compare --expect-mismatch` で比べる、である。
  - R の筋書きの木は、比較器が決めた同じ絶対パスに、旧版の後に消して、Rust の前に作り直す(作り直しは Rust のテストが仕様から行う)。J8 の `stable/` だけは作り直さない。筋書きの根は `os.path.realpath` でリンクを解いたパスにする(Mac の `/tmp` と `/var` はリンクのため)。
  - 差し込みの回は、R9 の 1 つの筋書きの `management_copy` に足す量を 1 多くし(予算の `set_test_bias`)、J3 の 1 点の深さに 1 を足す。2 件とも不一致になることを確かめる。
  - `--compare` は、比較器の自己検査(`native/ci/test_diagnostic_runtime.py` の 19 件)の合格・件数の下限・項目の名前の一覧も確かめる。
- 上限は、比較のテストを始めてからの経過時間で 900 秒、`build.py r4d2` で 1,800 秒、ジョブで 30 分である(R4D-1 と同じ)。CI では、ジョブの 30 分が先に効く。
  - 900 秒は、子(比較器・R10 の子)を待つ間に確かめる。経過時間には、Rust の実行時間も含む。過ぎたら、待っている直接の子を止めて回収し、失敗にする。
- R7 の旧版は、`-I` も `-E` も付けず、環境を辞書で渡した子のプロセス(`support_native.run_command`)で、`PYTHONHASHSEED`(Python の hash の種を決める環境変数)を 0 から順に変えて流し、2 通りの結果がそろうまで種を増やす(上限 64)。本物の旧版は `-I` で起動されるので、種は毎回の乱数(Python が起動ごとに変える、文字列や bytes の hash の値の種)になり、どの種の結果も起こりうる。
- R10 は、旧版も Rust も子のプロセスを短い場所で起動し、子の中で 1 段ずつ相対パスで作業場所を移る(4096 バイトを超えるパスは、起動の作業場所にもパスを使う mkdir にも渡せないため)。Rust の子は、比較のテストが起動する補助のテスト `r10_child_runs_scenarios_in_its_own_working_directory` で、標準出力と標準エラーはパイプで受け止める。
- 受け継いだ資源の上限(`RLIMIT_NOFILE`・`RLIMIT_STACK`・`RLIMIT_AS`)は、要約の `R4D-2 資源の上限:` の行に出す。比較器は設定しない(2026-11-12 00:42 の決定)。
- 自己検査は、時間とプロセスを扱う所の待つ条件を出来事(子の終わり)で決める。J3 は呼出しの深さを測るので、自己検査の小さい組は子のプロセスで作る(unittest の呼出しは C の関数の呼出しを含み、深さの測り方の確かめが失敗にするため)。

#### 入力の組と件数

| 組 | 入力 | 下限 | 件数(hp-pc の実際の値) |
|---|---|---|---|
| `j1-decode-corpus` | 名前付きの一覧(全部の型・空白・BOM・後ろのデータ・制御文字・`\` の書き方・サロゲート・UTF-8 の誤り・数・桁 4300 と 4301・`NaN` など・重複の鍵・空) | 一覧の長さ | 78 |
| `j2-decode-random` | 種を記録した乱数の正しい文書 2,000 件(深さ 8 以下)と、それぞれの 1 バイトの変異 2 件 | 6,000 | 6,000 |
| `j3-decode-depth` | 入れ子の道 13 × 深さ 4 点 × 境界とその前後(3 件)、入れ子に依らない道 5(BOM・UTF-8 の誤り・余分なデータ・正しい値・最上位で値が無い誤り)× 境界とその前後(3 件) | 168 | 171 |
| `j4-encode` | 乱数の値 2,000 件(入れ子 8 段まで)と名前付きの一覧(±2^e〈e = −1074〜1023〉の全部の 4,196 件を含む 4,234 件) | 2,000 + 一覧の長さ | 6,234 |
| `j5-response` | J4 の符号化できる値(2 の累乗を除く)・2 の累乗 16(±2^e。e は −1074・−1022・−44・−24・0・53・89・1023)・診断の結果の形 3・無限大の位置 4 × 9 条件(通常・`json` の上限=合計と合計−1・停止・期限切れ・N 回目の 4 点) | 入力の数 × 9 | 17,631 |
| `j6-base64` | `unb64` の名前付きの一覧・乱数の正規と非正規の各 500 件・文字列でない値、`b64` の 72 件 | 1,000 + 一覧の長さ + 72 | 1,110 |
| `j7-keys` | 鍵の過不足・型の違う値・区切りの違う名前 | 一覧の長さ | 22 |
| `j8-metadata` | `stable/` の通常ファイル・空のファイル・時刻が 2400 年のファイル | 一覧の長さ | 3 |
| `r1-read-limit` | 大きさ 6 通り × 上限 3 通り(大きさ 0 は 2 通り)× 量 3 通り + 16MiB の 2 件 | 53 | 53 |
| `r2-paths` | 絶対・相対・`..`・`.`・先頭の `//`・末尾の `/`・空・NUL 2・UTF-8 でない名前 | 10 | 10 |
| `r3-links-types` | 最後の名前のリンク・途中の段のリンク・FIFO・フォルダの `read`・ファイルの `directory`・無い親 2・権限 2 | 9 | 9 |
| `r4-owner` | 実行者でない持ち主の `/` と `/usr` × 終了値 3 × 状態を渡す・渡さない、自分のファイルの後の 3・同じパスへ 2 回・`//` の 2 | 18 | 18 |
| `r5-names` | 空・1 件・2,000 件・2,001 件・`worktree_entries`・`record` の真と偽・変更の後の 2 回目 | 8 | 8 |
| `r6-verify` | 置き換え・`chmod`・1 バイトの追加・時刻・無かったパスの作成・名前の追加と削除・フォルダの改名とリンクへの置き換えと削除・変更なし・直接の口 2 | 13 | 13 |
| `r7-missing-order` | 無かったパス 2 つが違う理由(ENOTDIR と `source-changed`)で失敗する筋書き | 1 | 1 |
| `r8-injection` | 読み取りなどの故障 7・閉じる所 9 | 16 | 16 |
| `r9-budget` | 3 つの筋書き × 8 条件(期限切れ・停止・N 回目の 4 点・量の上限 L と L−1) | 24 | 24 |
| `r10-cwd` | 相対パスの読み取り・4096 バイトを超える作業場所・消えた作業場所 | 3 | 3 |

- 入力は合計 31,404 件で、不一致は 0 件だった(hp-pc・Linux x86_64)。
- J3 の件数は 13 × 4 × 3 + 5 × 3 = 171 である。下限の 168 は、設計のときの入れ子に依らない道 4 本(13 × 4 × 3 + 4 × 3)の数である。5 本目(`flat-missing-value`)の入力が欠けたら、項目の名前の一覧(`REQUIRED_TAGS`)の確かめが止める。
- 作れない入力は、`R4D-2 作れなかった入力: <名前>(<OS の名前>)` の行を出し、件数の下限から外す。Linux では作れなければ失敗にする。
  - 対象は、UTF-8 でない名前(`r2-paths` の `non-utf8`。Mac の APFS は作れない)・2400 年の時刻(`j8-metadata` の `year-2400`)・4096 バイトを超える作業場所(`r10-cwd` の `deep`)の 3 つである。Mac でどれが作れないかは、CI で確かめて PR の本文に書く(未確認)。
- J3 の境界(hp-pc。比較器の自然な深さは 11)は、入れ子の道が呼出しの深さと 1 対 1 でずれ、入れ子に依らない道は BOM・UTF-8 の誤り・正しい値が 996、余分なデータが 995、最上位で値が無い誤り(`raw_decode` が `StopIteration` から作る誤り)が 994 だった。各点で `caller_depth + r` が 999(r は同じ場所から積めた普通の関数の段数)であることも確かめた。
- R の結果は、操作ごとの結果・記録(鍵の並びと、内容の sha256・名前の列・所有者の終了値。`missing` は並べ替えた集合)・予算の操作の列を比べる。dev・ino・時刻は、木を作り直すと変わるので R では比べず、J8 で比べる。
- R7 のほかは、確かめ直しの時点の 1 つの `Reader` の `missing` を 1 件までにする。比較器が確かめ、2 件以上の筋書きは失敗にする(旧版の `missing` の順は実行ごとに変わり、予算の操作の列が揺れるため。自己検査に 1 件ある)。

#### 旧版のテストの対応表

`scripts/test_diagnostic_runtime.py` の 23 件を、R4D-1・R4D-2・R4D-2b(#541)に割り振る。R4D-2 の 6 件には、同じ性質の Rust の検査を置いた(`json.rs`・`reader.rs` の `mod tests`)。R4D-2b の 15 件は #541 で移した(未登録・未配布)。確かめる所は[R4D-2b の対応表](#旧版のテストの対応表r4d-2b-の-15-件)にある。

| 旧版の検査(行) | 単位 | Rust の検査 |
|---|---|---|
| `test_each_quantity_allows_boundary_and_rejects_one_more`(:71) | R4D-1 | `budget::tests::every_quantity_allows_the_boundary_and_rejects_one_more` |
| `test_budget_uses_original_deadline_and_stop_flag`(:85) | R4D-1 | `budget::tests::deadline_is_fixed_at_creation_and_stop_is_checked_first` |
| `test_reader_limit_and_exact_contents`(:96) | R4D-2 | `reader::tests::read_limit_and_exact_contents` |
| `test_reader_rejects_replacement_mode_change_missing_creation_and_set_changes`(:103) | R4D-2 | `reader::tests::verify_rejects_replacement_mode_change_missing_creation_and_set_changes` |
| `test_reader_refuses_final_and_parent_symlinks`(:121) | R4D-2 | `reader::tests::read_refuses_final_and_parent_symlinks` |
| `test_reader_catches_growth_during_read`(:130) | R4D-2 | `reader::tests::read_catches_growth_during_read` |
| `test_reader_rejects_short_read_and_growth_at_exact_limit`(:157) | R4D-2 | `reader::tests::read_rejects_short_read_at_exact_limit` |
| `test_json_limit_stops_before_a_complete_response_is_returned`(:163) | R4D-2 | `json::tests::json_limit_stops_before_a_complete_response_is_returned` |
| `test_writer_short_writes_interrupts_and_eagain`(:143) | R4D-2b | [R4D-2b の対応表](#旧版のテストの対応表r4d-2b-の-15-件) |
| `test_process_output_and_stderr_budgets_stop_children`(:171) | R4D-2b | [R4D-2b の対応表](#旧版のテストの対応表r4d-2b-の-15-件) |
| `test_expired_global_budget_still_reaps_and_cleans`(:183) | R4D-2b | [R4D-2b の対応表](#旧版のテストの対応表r4d-2b-の-15-件) |
| `test_term_ignoring_child_is_killed_and_reaped_after_deadline`(:194) | R4D-2b | [R4D-2b の対応表](#旧版のテストの対応表r4d-2b-の-15-件) |
| `test_unreaped_child_retains_private_area_and_does_not_restart_stop_budget`(:206) | R4D-2b | [R4D-2b の対応表](#旧版のテストの対応表r4d-2b-の-15-件) |
| `test_cleanup_failure_keeps_area_and_does_not_restart_cleanup_budget`(:224) | R4D-2b | [R4D-2b の対応表](#旧版のテストの対応表r4d-2b-の-15-件) |
| `DiagnosticOutputTests` の 9 件(:258・:269・:288・:313・:334・:347・:362・:380・:387) | R4D-2b | [R4D-2b の対応表](#旧版のテストの対応表r4d-2b-の-15-件) |

- 旧版のテストは変えていない。23 件は全回帰テスト(`run-all.py`)と `python3 -B scripts/run-tests.py test_diagnostic_runtime.py` で流れる。

#### 時間の記録

- 2026-11-27 に hp-pc(Linux x86_64・16 CPU)で流した観測値である。ほかの担当が同時に走っていた(負荷平均は 4〜16)。
  - 今の組(入力 31,404 件。±2^e を足した後)の 3 回: 比較のテストの関数そのもの(`finished in`)は 15.0〜15.5 秒、比較器の要約の行の秒(生成と比べる処理と自己検査。Rust の実行を含まない)は 8.8〜9.3 秒、旧版の生成は 7.3〜7.9 秒、Rust の実行(デバッグのビルド)は 4.9 秒だった。
  - 完了条件 1 を確かめた回(本家 3.10.11 の venv・2026-11-27 17:44): 比較のテストの関数は 41.46 秒、要約の行の秒は 23.6 秒、旧版の生成は 19.4 秒、Rust の実行は 14.2 秒だった(入力 31,404 件・不一致 0 件)。そのときの負荷は記録していない。ほかの担当のビルドと並行していたと推測される。
  - 前の組(入力 27,061 件)の 5 回: 比較のテストの関数は 15.7〜35.8 秒、要約の行の秒は 9.2〜21.5 秒、旧版の生成は 7.8〜21.1 秒、Rust の実行は 5.1〜12.2 秒だった(負荷の違いと推測される)。
  - 旧版の生成は、設計の見積もり(60 秒以内。推測)の内側だった。
  - 比較器の Python は、本家 3.10.11 と Ubuntu の 3.10.12 の両方で、不一致 0 件だった(どちらも 31,404 件)。
  - `build.py r4d2 --platform linux-x86_64`(空の出力先からビルド)は、全体で 20〜21 秒だった。
- 自己検査(`native/ci/test_diagnostic_runtime.py` の 19 件)は、1 回 1.2〜4.3 秒だった。
  - 負荷をかけて 20 回ずつ流した組は、全部合格した。18 件の版で 2 組(4 つを同時に 5 回ずつ流した組と、CPU を使い続ける 8 つのプロセスを足して 2 つを同時に 10 回ずつ流した組)、19 件の版で 1 組(後者と同じ形。負荷平均は 4〜11)である。
- `cargo test --locked` 全体(書式と clippy を含む)は 202〜251 秒だった。比較のテストと R10 の補助のテストは `ignored` になる。
- CI の 4 種類の機械の時間は未測定である。R4D-1 の倍率(Mac Intel の比較の時間は hp-pc の約 4 倍)から、Mac Intel で 1 回 2〜3 分と推測する。上限(比較のテストの中で 900 秒・`build.py r4d2` で 1,800 秒・ジョブで 30 分)の内側である。実測は、PR の CI で確かめて PR の本文に書く。

### R4D-2b の子の監督と送出の比較

#541 の診断の子の監督・一時フォルダと道具の確かめ・後始末・応答の送出は、製品 CLI へ未登録・未配布の開発用実装である。
[契約](design.md#診断の子の監督と応答の送出r4d-2b)、[API](../native/README.md#診断の子の監督と応答の送出r4d-2b) を参照する。

- 駆動役は、比較器が起動し、1 つの条件を実行して結果を JSON に書くプログラムである。旧版用(Python)と Rust 用がある。
- 探り役は、起動された時の状態(引数・環境・fd・信号の扱い)を書き出す、検査用の小さな C のプログラムである。

#### 流し方と前提

```bash
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && cargo test --locked -p dev-workflow-cli --test diagnostic_supervise -- --r4d2b-compare)
python3 -B native/ci/build.py r4d2b --platform <機械>
python3 -B -m unittest discover -s native/ci -p 'test_diagnostic_supervise.py'
```

- 比較のテストは、`--r4d2b-compare` を付けないと流れない。素の `cargo test --locked` では、`R4D-2b の比較は流していない: ` で始まる 1 行を出して終了 0 になる。この行は比較の合格とは数えない。
- 前提は Python 3.10 系・root 以外の利用者・C コンパイラ `cc` である。欠ければ失敗にする(飛ばさない)。使う Python は、環境変数 `R4D2B_PYTHON`(無ければ `python3`)で選ぶ。
  - git と `requirements-dev.txt` の依存は要らない。道具の確かめの条件は、検査用のスクリプトを `git`・`grep` として置く。
- 比較器は、始めに自己検査を流す。1 件でも落ちれば、比較をせずに失敗にする。
- 両方の駆動役は、探り役を通して起動する。環境は条件ごとに明示する。信号の扱いと mask は既定に戻してから、条件が指定した分だけを変える。
  - 比較器を `nohup` から流しても、受け継いだ SIGHUP の無視は条件に混ざらない(混ざると、書く役の SIGHUP の条件が落ちる。自己検査に 1 件ある)。
- 並べて流す条件の数は 4 までである。どの条件の後も、駆動役と記録した子が残っていないことを確かめる。
- 手元で一部だけを流すときは、比較器に `--native <駆動役> --only <組か条件の名前の始まり>` を渡す。要約の行は出ず、合格とは数えない。

#### 条件の組と件数

| 組 | 条件 | 件数(hp-pc) |
|---|---|---|
| `spawn` | 環境・作業場所・地域設定・余分な fd・信号の扱いと mask の受け継ぎ | 23 |
| `spawn-error` | 起動できない実行ファイル・作業場所・NUL・不正な環境の名前 | 11 |
| `io` | 入力の大きさ・入力を読まない子・先に出力を閉じる子・終了値・信号で終わる子 | 18 |
| `limits` | 量の上限のちょうどと 1 つ超え・2 つの上限が同時に当たる | 11 |
| `deadline` | 期限切れと停止済みの予算・予算の期限 20 回・子の期限(省いたときの 30 秒を含む)・TERM を無視する子・パイプを閉じてから回収する順 | 32 |
| `signals` | 子を待つ間の TERM・INT・HUP | 7 |
| `reap-clock` | 差し込んだ時計と、終わらない子 | 9 |
| `cleanup` | 入れ子・リンク・FIFO・読めないフォルダ・消せないフォルダ・回収できない子 | 13 |
| `runtime-tmp` | 一時フォルダの候補の選び方・保護する場所・権限 | 24 |
| `runtime-tools` | `PATH` の探し方・使えない `git` と `grep`・`grep` へ渡す引数と環境と作業場所 | 19 |
| `emit` | 応答の大きさ(280MiB まで)・送出先の種類・期限・信号・確定の前後の 4 つの時点・失敗する書く役・書く役が受け継ぐ状態(引数・環境・作業場所・fd・信号・mask) | 60 |
| `writer` | 書く役だけの起動・引数の誤り・書き込みの故障・信号 | 26 |

- 入力は合計 253 件で、不一致は 0 件だった(hp-pc・Linux x86_64・Python 3.10.12)。
- Linux だけの条件は、`emit` の 2 件・`writer` の 1 件・`runtime-tmp` の 1 件である。組ごとの下限は比較器の `MINIMUM` と `LINUX_ONLY` にあり、割れば失敗にする。
- Mac の入力は 249 件である(2026-12-25 の CI の実測。commit `c2c2e1d` の run 51693067338 の job 160167525280 と 160168178980)。
  - この回は、2 機種とも同じ 22 件が不一致だった。どちらも比較器の側の原因である。
    - `spawn` の 21 件: 旧 Python が Mac で子の環境へ足す `__CF_USER_TEXT_ENCODING` を、環境の比較からは外したが、読んだ量(`used.git_output`)からは引いていなかった。
    - `runtime-tmp/umask-0777` の 1 件: 比較器が、残ったリンクを読めずに止まった。
  - 比較器を直した後は、2 機種とも 249 件で、不一致は 0 件だった(PR #571 の CI の run 51853231122)。
- Mac では、外した変数の項目が占めたバイト数を探り役の出力から数え、`used.git_output` から引く。ほかの量の差は不一致のままにする。
  - 外した回数と値の種類は、流し終わりに `R4D-2b で比較から外した __CF_USER_TEXT_ENCODING: ` で始まる 1 行に出す(Mac だけ)。
- Mac の `umask-0777` は、両版とも `EACCES` で止まり、子を起動せず、一時フォルダが残ることを求める。Mac はリンクの権限にも umask を当て、リンク先の名前を読むのに読む権限を求めるためである(実機では未確認)。
  - 比較器は、残った `link` と `probe` の元の権限を控えてから、読める権限へ戻して木を読む。元の権限も両版で比べる。
- 途中で止まる条件(期限・信号・閉じたパイプ)で届く量は、実行ごとに変わる。量は比べず、届いた分が応答の先頭と同じことを両方で確かめる。

- `limits/both-over` は、2026-12-26 に手元で 1 回、不一致になった(253 件中 1 件。#581)。原因は比較器の側にあり、直した。
  - 起きたこと: 子が SIGTERM(-15)ではなく、SIGPIPE(-13。読む相手のいないパイプへ書いた時の信号)で終わった。
  - 原因: 監督する側は、量の上限を超えると、読み口を閉じてから SIGTERM を送る。子は標準出力と標準エラーへ 2 回に分けて書く。この間に 2 回目を書くと、SIGPIPE で終わる。旧版でも Rust でも起きる。
  - 直し方: 探り役に、読み口が閉じられていたら書くのをやめて次へ進む動作(`out-until-closed`・`err-until-closed`)を足し、この条件で使う。
  - 求める終わり方は `-15` のまま変えていない。`-13` は今も不一致になる。自己検査が、閉じた後に書く順を決まった形で作って確かめる。

#### 旧版のテストの対応表(R4D-2b の 15 件)

| 旧版の検査(`scripts/test_diagnostic_runtime.py` の行) | 確かめる所 |
|---|---|
| `test_writer_short_writes_interrupts_and_eagain`(:143) | `output.rs` の単体・組 `writer` の EAGAIN |
| `test_process_output_and_stderr_budgets_stop_children`(:171) | 組 `limits` |
| `test_expired_global_budget_still_reaps_and_cleans`(:183) | 組 `deadline` の期限切れの予算と予算の期限 |
| `test_term_ignoring_child_is_killed_and_reaped_after_deadline`(:194) | 組 `deadline` の TERM を無視する子 |
| `test_unreaped_child_retains_private_area_and_does_not_restart_stop_budget`(:206) | 組 `reap-clock` の 2 回・組 `cleanup` の回収できない子 |
| `test_cleanup_failure_keeps_area_and_does_not_restart_cleanup_budget`(:224) | 組 `cleanup` の `rmdir` の失敗と 2 回目 |
| `test_complete_large_output_and_failure_exit_are_preserved`(:258) | 組 `emit` の 10MiB と、終了値 0・22 |
| `test_full_280_mib_json_is_allowed_within_original_deadline`(:269) | 組 `emit` の 280MiB |
| `test_already_nonblocking_sink_retries_without_changing_flags`(:288) | 組 `emit` の EAGAIN の出る fd |
| `test_stdout_and_stderr_full_pipes_are_bounded_and_flags_unchanged`(:313) | 組 `emit` の詰まったパイプ |
| `test_partial_stdout_survives_epipe_without_second_writer`(:334) | 組 `emit` の途中で閉じたパイプ |
| `test_actual_signals_stop_partial_send_and_reap_direct_child`(:347) | 組 `emit` の送る間の TERM・INT・HUP |
| `test_regular_file_and_tty_are_accepted`(:362) | 組 `emit` のファイルと端末 |
| `test_already_expired_budget_does_not_spawn_output_child`(:380) | 組 `emit` の期限切れ |
| `test_signal_and_mask_failures_respect_commit_boundary`(:387) | 組 `emit` の確定の前後の 4 つの時点 |

- 旧版のテストは変えていない。

#### 時間の記録

- 2026-12-25 に hp-pc(Linux x86_64・16 CPU)で流した観測値である。ほかの担当が同時に走っていた(負荷平均は 12〜18)。
- 比較の全体(253 件)は 24.4〜28.1 秒だった。長い組は、`deadline`(のべ約 58 秒)と `emit`(のべ約 24 秒)である。のべは、並べて流した条件の秒の合計である。
- CI の 4 種類の機械の時間は未確認である。PR の CI で確かめる。

### R4D-3b の結び付けと専用の管理領域の比較

#544 の保護記録と実物の結び付け・専用の管理領域・その中での Git の起動は、製品 CLI へ未登録・未配布の開発用実装である。
[契約](design.md#保護記録の結び付けと専用の管理領域r4d-3b)、[API](../native/README.md#保護記録の結び付けと専用の管理領域r4d-3b) を参照する。

- 駆動役は、比較器が起動し、1 つの条件を実行して結果を JSON に書くプログラムである。旧版用(Python)と Rust 用がある。
- 検査用の Git(`native/ci/r4d3b_git.c`)は、起動された時の状態(引数・環境・作業場所・標準入力・fd)を記録し、決めた答えを返すか、本物の Git に代わる C のプログラムである。

#### 流し方と前提

```bash
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && cargo test --locked -p dev-workflow-cli --test diagnostic_private -- --r4d3b-compare)
python3 -B native/ci/build.py r4d3b --platform <機械>
python3 -B -m unittest discover -s native/ci -p 'test_diagnostic_private.py'
```

- 比較のテストは、`--r4d3b-compare` を付けないと流れない。素の `cargo test --locked` では、`R4D-3b の比較は流していない: ` で始まる 1 行を出して終了 0 になる。この行は比較の合格とは数えない。
- 前提は Python 3.10 系・root 以外の利用者・C コンパイラ `cc`・bash 4.0 以上・git 2.45 以上である。Mac では GNU の `stat`・`find`・`grep` も要る。欠ければ失敗にする(飛ばさない)。
  - 使う Python は、環境変数 `R4D3B_PYTHON`(無ければ `python3`)で選ぶ。`requirements-dev.txt` の依存は要らない。
- 比較器は、始めに自己検査を流す。1 件でも落ちれば、比較をせずに失敗にする。
- 作る物は、実 HOME の下の新しい 0700 のフォルダ 1 つ(`r4d3b-` で始まる名前)の中だけに置く。本物の `take` が `/tmp` の下の保護領域を拒むためである。終わりに、そのフォルダだけを消す。
- 並べて流す条件の数は 4 までである。どの条件の後も、駆動役と子が残っていないことを確かめる。
- 手元で一部だけを流すときは、比較器に `--native <駆動役> --only <組か条件の名前の始まり>` を渡す。要約の行は出ず、合格とは数えない。

#### 比べ方

- 1 つの条件の材料(repo・保護記録)を 1 回だけ作り、同じ場所で旧版 → Rust の順に流す。一時フォルダも同じパスを使う。だから、パスの置き換えは行わない。
- 比べるのは、操作ごとの結果・`State` と `Private` の値・9 種の量・時計の回数・子の終了値・`Reader` の記録・専用の管理領域の木・検査用の Git の記録である。
- 両版の前後で、元の repo・object の置き場・保護記録が変わらないことを確かめる。
  - sparse index の 2 件だけ、`objects` の下のファイルの mtime・ctime を外す(Git が展開するときに新しくする)。中身・権限・増減は外さない。
  - 結び付けの後に材料を変える条件は、名前の変更だけで行い、旧版の後に逆の順で戻す。触ったパスの ctime と、その親の mtime・ctime だけを外す。
- 旧版が照合する論理名の順は、実行ごとに変わる。旧版の駆動役は、旧 `diagnostic-state` の名前 `set` に、たどる順を bytes の順にした子クラスを入れる。旧版のファイルは変えない。
  - `bind` と `origins` の全条件は、差し替えない旧版でも流す。成功の結果と失敗の種類が、差し替えた旧版と同じことを確かめる。
- 時計の回数は、`deadline` の組だけで比べる。本物の Git を起動すると、待つ間の回数が毎回変わるためである。この組は、数える間に子を起動しない。
- 期限の条件は、「N 回目の時計の呼出しで期限が切れる」を N = 1 から、期限に当たらなくなるまで流す。最後の回のほかは、全部 `time-limit` で止まることを確かめる。
- 不一致の表示では、決めた 17 個のほかの環境変数は名前だけを出す。

#### 条件の組と件数

| 組 | 条件 | 件数(hp-pc) |
|---|---|---|
| `bind` | 結び付けから終わりの照合までの全部。形式 4 通り・linked worktree・split index・sparse index・alternates 6 段・shallow・submodule・コミットの無い repo など | 21 |
| `state-error` | 記録のフォルダの形・確認用の値・形式の誤り・16MiB の境・番号の違い・使用中でない 0 番 | 55 |
| `origins` | 記録の後の実物の変化(1 回目の前と後)・記録の側の変化 | 41 |
| `management` | 作業場所の位置と、記録の後に無くなった作業場所 | 8 |
| `env` | 受け継いだ環境変数と、壊れた元の設定が Git に届かないこと | 13 |
| `private-error` | 壊れた `.git`・深さ 40 と 41・読めないファイル・umask・ファイルの大きさの上限・量の上限・根を指す context・NUL を含むパスへの書き込み | 51 |
| `odb` | `alternates` の書き方・根を指す行・輪・段数 40 と 41・形式の誤り | 30 |
| `git-reply` | Git の答えの形・大きさの上限・終了値・信号・起動できない Git | 46 |
| `refs` | 参照と `HEAD` の中身の誤り・大きさの境・`cat-file` の答え・2 回目の呼出し・名前から commit を読む | 93 |
| `deadline` | 期限を 1 回ずつずらした結び付け・専用の管理領域の作成・参照の読み取り。停止の印 | 11 |

- 入力は合計 369 件で、不一致は 0 件だった(hp-pc・Linux x86_64・Python 3.10.12・git 2.56.1・bash 5.1.16。2026-12-26)。
- Linux だけの条件は、UTF-8 でない名前の 2 件(`bind/non-utf8-names`・`odb/non-utf8-path`)である。組ごとの下限は比較器の `MINIMUM` と `LINUX_ONLY` にあり、割れば失敗にする。
- Mac では 367 件を流す。Mac arm64・Mac x86_64 とも、不一致は 0 件だった(Native run 51905877494。2026-12-26)。`__CF_USER_TEXT_ENCODING` を外した回数は、2 機種とも 0 回だった。
- `readlink` の失敗は比べていない(未確認)。リンクと分かった直後の `readlink` を、番号を保ったまま失敗させる方法が無い。

#### 時間の記録

- 2026-12-26 に hp-pc(16 CPU)で流した観測値である。比較の全体は、条件が 361 件のときの 4 回で 52.0 秒・73.8 秒・52.6 秒・76.1 秒(73.8 秒の回の終わりの負荷平均は 18.8)、369 件のときの 1 回で 112.4 秒(ほかの比較と同時に流した)だった。自己検査(32 件)は 0.5 秒だった。
- 組ごとの、条件の時間を足した秒(73.8 秒の回)は、`state-error` が 68.3 秒、`origins` が 60.0 秒、`deadline` が 44.8 秒、`bind` が 38.1 秒で、ほかは 18 秒以下だった。
- 上限は、比較のコマンドで 1,800 秒、ジョブで 30 分である。ジョブの上限は、始めは 30 分だった。Intel の Mac で足りなかったので一時 60 分に上げ、#569 で 30 分に戻した。
  - 60 分に上げた根拠は、Native run 51901933578(条件が Mac で 359 件・自己検査が 31 件のときの版)の実測である。
  - Mac x86_64 は、30 分の上限で打ち切られた。`brew install bash grep coreutils findutils` に約 24 分かかった。Homebrew が Intel の Mac 用の出来上がった部品を一部しか配っておらず、bash・coreutils・openssl などをソースから組むためである。
  - Mac x86_64 の比較は、自己検査の合格の後、4 分 10 秒流れた所で打ち切られた。
  - Mac arm64 の比較は、359 件・不一致 0 件で、122.4 秒だった。
- 上限を 60 分にした後の Native run 51905877494(367 件の版)では、2 機種とも合格した。
  - Mac x86_64 は、ジョブの全体が 31 分 6 秒、`brew install` が約 23 分、比較が 395.6 秒だった。
  - Mac arm64 は、ジョブの全体が 4 分 19 秒、比較が 172.2 秒だった。
- その後、#569 で Intel の Mac の道具の準備を 1 回にまとめ、ジョブの上限を 30 分に戻した([時間](#intel-mac-の比較の道具の準備569))。
- Linux の CI の時間は、x86_64 が、ジョブの全体で 1.9 分、比較(369 件・不一致 0 件)で 66.6 秒だった(run 52019874916)。arm64 は未確認である。

#### 旧版のテストの対応表(R4D-3b)

| 旧版の検査(`scripts/` のファイルの行) | 確かめる所 |
|---|---|
| `test_diagnostic_state.py:58` 記録のリンクと権限 | 組 `state-error` |
| `test_diagnostic_state.py:67` 管理の実体の置き換え | 組 `origins` |
| `test_diagnostic_state.py:108` 所有者 | 組 `bind` の `Reader` の記録。所有者が違うときの失敗は #484 で比べた |
| `test_diagnostic_protection.py:22` 最初からすべての Git が専用の管理領域を使う | 検査用の Git の記録(組 `bind`・`env`・`git-reply`・`refs`・`odb`) |
| `test_diagnostic_io_boundaries.py:188` 記録が FIFO | 組 `state-error` |
| `test_diagnostic_matrix.py:36`・`:43` 確認用の値の違いと記録の変化 | 組 `state-error` |
| `test_diagnostic_matrix.py:379` `GIT_OBJECT_DIRECTORY` | 組 `env` |
| `test_diagnostic_view_edges.py:216` linked worktree の reftable の専用の参照 | 組 `bind` |
| `test_diagnostic_formats.py:31`・`:43`・`:56`・`:63`・`:200`・`:240`・`:256`・`:285`・`:307` 形式ごとの動作 | 組 `bind`・`refs` |
| `test_diagnostic_formats.py:73`・`:128`・`:138`・`:149`・`:161` sparse index と object の時刻 | 組 `bind` の sparse index の 2 件と、元の物の検査 |
| `test_diagnostic_formats.py:167`・`:297` alternates | 組 `bind`・`odb` |
| `test_diagnostic_submodules.py:29`・`:46`・`:77` submodule と `.git` のリンク | 組 `bind` |
| `test_diagnostic_input_boundaries.py:183` 記録の 16MiB の境 | 組 `state-error` |
| `test_diagnostic_input_boundaries.py:222` 参照の名前の長さと深さ 40 | 組 `private-error`・`refs` |

- 旧版のテストは変えていない。

### R4D-4 の除外の計画の比較

#486 の引数の解析・操作の検査・機密指定の読み取り・式の検査・除外の計画の作成と公開は、製品 CLI へ未登録・未配布の開発用実装である。
[契約](design.md#除外の計画r4d-4)、[API](../native/README.md#除外の計画r4d-4) を参照する。

#### 流し方と前提

```bash
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && R4D4_PYTHON=<python の絶対パス> cargo test --locked -p dev-workflow-cli --test diagnostic_plan -- --r4d4-compare)
python3 -B native/ci/build.py r4d4 --platform <機械>
python3 -B -m unittest discover -s native/ci -p 'test_diagnostic_plan.py'
```

- 比較のテストは、`--r4d4-compare` を付けないと流れない。素の `cargo test --locked` では、`R4D-4 の比較は流していない: ` で始まる 1 行を出して終了 0 になる。この行は比較の合格とは数えない。
- 前提は [R4D-3b の比較](#r4d-3b-の結び付けと専用の管理領域の比較) と同じで、次の 2 つが加わる。欠ければ失敗にする(飛ばさない)。
  - `python3 -I -B` で読める PyYAML 6.0.3(`requirements-dev.txt`)。利用者別の置き場に入れた物は読めない。
  - 整数の桁の上限が 4300 の Python 3.10 系。
  - 使う Python は、環境変数 `R4D4_PYTHON`(無ければ `python3`)で選ぶ。`build.py r4d4` では、PATH の先頭にその Python を置く。
- 作る物は、実 HOME の下の新しい 0700 のフォルダ 1 つ(`r4d4-` で始まる名前)の中だけに置く。終わりに、そのフォルダだけを消す。
- 並べて流す条件の数は 4 までである。
- 手元で一部だけを流すときは、比較器に `--native <駆動役> --only <組か条件の名前の始まり>` を渡す。要約の行は出ず、合格とは数えない。

#### 比べ方

- 材料の作り方・検査用の Git・元の物の検査は、`check_diagnostic_private.py` を読み込んで使う。`grep` の記録にも、同じ検査用のプログラムを使う。
- 1 つの条件の材料を 1 回だけ作り、同じ場所で旧版 → Rust の順に流す。出力先のフォルダも同じ物を使う。旧版の後は、できたファイルだけを別の場所へ移す。だから、応答の中のパスも、置き換えずに全部比べる。
- 比べるのは、操作ごとの結果・計画のバイト・9 種の量・時計の回数・子の終了値・`Reader` の記録・出力先と一時フォルダの木・`git` と `grep` の起動の記録である。
- 組 `cli` の旧版は、本物の入口 `diagnostic-git.py` である。標準出力・標準エラー・終了値・計画ファイルを比べる。量と一時フォルダは比べない(一時フォルダの名前を入口が決めるため)。
- 比較から外す値は、次の 3 つだけである。
  - 途中で名前を変えて触った機密指定のファイルの ctime(`current` を 2 回呼ぶ条件だけ)。
  - 流している間に作った計画を次の操作で読む条件(`extend/twice`)の、その計画の `ino`・`mtime`・`ctime`。中身の sha256 は比べる。
  - Mac の `__CF_USER_TEXT_ENCODING`。
- 旧版との比較のほかに、それぞれの版の結果だけで、安全の性質を確かめる。
  - 渡した計画の方針・出典・glob・ERE が、作った計画に同じ順で全部残る。
  - `--exclude`・`--exclude-glob` の指定が、足した方針に入っている。
  - 作業場所の下に機密指定を置いた条件では、`worktree` と `management` の方針の glob が、決めた並びとちょうど同じである。欠けと、方針どうしの混ざりを見つける。
  - 公開したファイルは 0600、親は 0700、sha256 は返した値と同じ。失敗したときは、出力先に何も増えない(作った後の失敗を調べる条件を除く)。
  - 機密のファイルと、機密指定の注釈に書いた目印が、計画・応答・標準エラー・一時フォルダ・子への入力のどこにも無い。誤った指定に書いた目印が、失敗の文に無い。

#### 条件の組と件数

| 組 | 条件 | 件数(hp-pc) |
|---|---|---|
| `args` | 引数の列(必須の不足・知らない引数・重なり・空の並び・`int()` の字面・UTF-8 でない値・理由の順) | 1742 |
| `options` | 7 つの操作の値と誤り・2 つの誤りを重ねた組・型の違う値の等しさ | 3155 |
| `glob` | 式の変換と、glob の検査の境 | 2216 |
| `yaml` | R4S と #472 の固定の入力・再帰の 421 件と、その前後の深さ | 1256 |
| `profile` | 今のファイルと、commit の中の機密指定の形・大きさの境・読む間の変化・Git の答えの誤り・作業場所の下の機密指定の誤り | 93 |
| `matcher` | 全部に当たる式・誤った式・改行と NUL・先祖の式・`grep` の終了値と起動の失敗 | 28 |
| `plan-error` | 計画の欄を 1 つずつ変えた入力・JSON の誤り・深い入れ子・件数と長さと 16 MiB の境 | 3068 |
| `prepare` | 最初の計画(形式・submodule の引き継ぎ・出典の組・追加の指定・起点の誤り・作業場所の下の機密指定) | 83 |
| `extend` | 7 つの操作・REV の形・機密指定を減らした後の追加・2 回続けた追加・方針の欠け・作業場所の下の機密指定の変化 | 64 |
| `prepared` | 準備した計画の照合(機密指定・`HEAD`・参照・指紋の書き換え・作業場所の下の機密指定だけの変化) | 51 |
| `publish` | 出力先の場所と権限・在る物・umask・大きさの上限・16 MiB の境 | 62 |
| `cli` | 本物の入口との比較(成功と、理由ごとの失敗) | 76 |
| `deadline` | 期限を 1 回ずつずらした読み込み・公開・最初の計画。停止の印 | 7 |

- 入力は合計 11,901 件である。入力だけの条件は、入力の数で数える。
  - hp-pc(Linux x86_64・Python 3.10.12・git 2.56.1)で全件を流し、不一致は 0 件だった(2026-12-27)。負荷を掛けるプロセス 8 本と並べた 3 回も、どれも不一致 0 件だった。
  - この 4 回は、下の Mac の落ちを直す前の版の値である。直した後の版でも全件を 1 回流し、不一致は 0 件だった。
- Linux だけの条件は、UTF-8 でない名前へ公開する 1 件(`publish/non-utf8-name`)である。組ごとの下限は比較器の `MINIMUM` と `LINUX_ONLY` にあり、割れば失敗にする。
- Mac x86_64 の 1 回目(run 51983331076・commit `7015f140`)は、72 件が不一致だった。旧版と Rust 版の失敗は同じで、原因は比較器の側にあった。
  - `cli` の 68 件: Mac の GNU grep は、実体の名前が `ggrep` である。比較器は実体のフォルダを PATH にしたので、`grep` という名前が見つからなかった。`git` と `grep` の名前のリンクを置いたフォルダを、PATH にするように直した。
  - `matcher/65536-bytes`・`publish/70000-bytes`・`publish/200000-bytes`・`publish/over-16mib` の 4 件: 1 続きの長い文字の式で、GNU grep が 30 秒を超えた。長さは変えずに、式を文字の組(`[…]`)の形に直した。
- 直した後の Mac x86_64(run 51991050384・commit `be56b0f9`)は、11,900 件で不一致 0 件だった。Linux arm64 は、この記録を書いた時点では未確認である。
- 直した後の Mac arm64(run 52008754179・commit `4a0ec687`)は、3 回目で 11,900 件・不一致 0 件だった。
  - 1 回目は 1 件が不合格だった。`cli/error-endpoints` の材料を作る所で、本物の `take` の中の `dd` が TERM の信号で終わった。旧版と Rust 版を流す前の失敗で、信号の送り手は未確認である。
  - 2 回目は機械の割り当ての失敗で、テストは流れていない。
- `fsync`・`fchmod`・`close` の失敗と、書いた後の照合の不一致は、旧版との比較をしていない(未実施)。`close` のほかは、`plan.rs` の単体検査で確かめる。

#### 時間の記録

- 2026-12-26 に hp-pc(16 CPU)で流した観測値である。比較の全体(11,859 件)は、2 回で 243.2 秒・194.5 秒だった。1 回目は、ほかの担当が同時に走っていた(終わりの近くの負荷平均は 12.9)。自己検査は、この版では 30 件、42 件を足した版では 31 件である。
- 組ごとの、条件の時間を足した秒(243.2 秒の回)は、`yaml` が 173.6 秒、`publish` が 162.1 秒、`cli` が 97.3 秒、`profile` が 86.3 秒、`extend` が 81.2 秒、`prepare` が 77.0 秒で、ほかは 68 秒以下だった。
- 全件 11,901 件の版は、hp-pc で 196.9 秒だった(2026-12-27)。負荷を掛けるプロセス 8 本と並べた 3 回は、276.6 秒・275.9 秒・271.7 秒だった。
- Mac x86_64 では、道具の用意に 22.5 分、比較に 1,663.8 秒かかった(run 51983331076。72 件が不一致だった回)。
- ここまでの時間は、どれも長い式の形を直す前の版の値である。
- 直した後の全件は、hp-pc で 163.7 秒、Mac x86_64 で 1,851.4 秒だった。Mac x86_64 の 1 回は、道具の用意とビルドを含めて約 62 分だった(run 51991050384)。Mac arm64 の比較は 652.2 秒だった(run 52008754179)。
- 上限は、比較のコマンドで 2,700 秒、ジョブで 90 分である。始めは 1,800 秒と 60 分だった。上の Mac x86_64 の時間では余裕が足りないので、上げた。
- CI の Linux 2 機種の時間は未確認である。

#### 旧版のテストの対応表(R4D-4)

| 旧版の検査(`scripts/` のファイルの行) | 確かめる所 |
|---|---|
| `test_diagnostic_contexts.py:45`・`:65`・`:75` 親子の引き継ぎ・別の記録の計画 | 組 `prepare`・`plan-error` |
| `test_diagnostic_contract.py:24` 起点を先に持つ | 対象外(skill の文書の文言の検査。動作を見ない) |
| `test_diagnostic_contract.py:150` 計画と操作の鍵 | 組 `prepare`・`options` |
| `test_diagnostic_formats.py:212` `management` の座標の profile | 組 `prepare`・`matcher`(名前の照合の結果は #487) |
| `test_diagnostic_protection.py:130` 広げた計画に除外が残る | 組 `extend`・`prepared`(`run` の観測は #487) |
| `test_diagnostic_matrix.py:31` 準備していない計画 | 組 `prepared` |
| `test_diagnostic_input_boundaries.py:222` 参照の名前 1024 と 1025 バイト | 組 `options`・`extend`(管理領域の深さ 40 は #544 で比べた) |
| `test_diagnostic_input_boundaries.py:29`・`:79`・`:91`・`:108` 開始の 4 つの形・`management` の座標・追加だけの profile・1 MiB の境 | 組 `prepare`・`matcher`・`profile`・`yaml` |
| `test_diagnostic_input_boundaries.py:128` 準備の後の変化 | 組 `prepared` |
| `test_diagnostic_input_boundaries.py:166`・`:198` 16 MiB と 2000 件・ERE の長さ | 組 `plan-error`・`publish` |
| `test_diagnostic_matrix.py:43`・`:53`・`:60`・`:66`・`:79`・`:89`・`:110` 計画の値・在る出力先・引数・操作・REV・実名 | 組 `plan-error`・`publish`・`args`・`options` |
| `test_diagnostic_matrix.py:131`・`:148`・`:165`・`:176`・`:186`・`:367` 除外の維持と合わせ方・準備のやり直し・誤った profile・厳密な JSON | 組 `extend`・`prepare`・`prepared`・`profile`・`yaml`・`plan-error` |
| `test_diagnostic_protection.py:17`・`:53`・`:68`・`:74`・`:94`・`:104`・`:114`・`:121`・`:145` 除外の確認用の値・出力先・リンクの計画・commit と親の profile・追加の指定・複数行の ERE・件数の上限・誤った計画 | 組 `extend`・`publish`・`plan-error`・`prepare`・`matcher`・`args`・`options` |
| `test_diagnostic_publication.py:19`・`:56`・`:108`・`:117`・`:123` 出力先の確かめ | 組 `publish` |
| `test_diagnostic_io_boundaries.py:145` 公開の失敗 | 書き込みの誤りは組 `publish`。0 バイトの書き込み・2 つの `fsync`・読み直しの不一致は `plan.rs` の単体検査 |
| `test_diagnostic_state.py:108`・`:119` 計画と出力先の所有者 | `Reader` の記録(`owners`)。所有者が違うときの失敗は #484 で比べた |

- 旧版のテストは変えていない。

### R4D-5 の観測と入口の比較

#487 の除外の判定・7 つの操作の観測・診断の入口は、製品 CLI へ未登録・未配布の開発用実装である。
[契約](design.md#診断の観測と入口r4d-5)、[API](../native/README.md#診断の観測と入口r4d-5) を参照する。

#### 流し方と前提

```bash
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && R4D5_PYTHON=<python の絶対パス> cargo test --locked -p dev-workflow-cli --test diagnostic_views -- --r4d5-compare)
python3 -B native/ci/build.py r4d5 --platform <機械>
python3 -B -m unittest discover -s native/ci -p 'test_diagnostic_views.py'
```

- 比較のテストは、`--r4d5-compare` を付けないと流れない。素の `cargo test --locked` では、`R4D-5 の比較は流していない: ` で始まる 1 行を出して終了 0 になる。この行は比較の合格とは数えない。
- 前提は [R4D-4 の比較](#r4d-4-の除外の計画の比較) と同じで、Linux では、記録のできる `strace` が加わる。欠ければ失敗にする(飛ばさない)。
  - 使う Python は、環境変数 `R4D5_PYTHON`(無ければ `python3`)で選ぶ。`build.py r4d5` では、PATH の先頭にその Python を置く。
- 作る物は、実 HOME の下の新しい 0700 のフォルダ 1 つ(`r4d5-` で始まり `.noindex` で終わる名前)の中だけに置く。終わりに、そのフォルダだけを消す。
- 並べて流す条件の数は 4 までである。
- 手元で一部だけを流すときは、比較器に `--native <駆動役> --only <組か条件の名前の始まり>` を渡す。要約の行は出ず、合格とは数えない。

#### 比べ方

- 材料と前後の検査は、`check_diagnostic_private.py` と `check_diagnostic_plan.py` を読み込んで使う。準備した計画は旧版が 1 回だけ作り、両方の版に同じ物を渡す。
- 検査用の Git は `r4d5_git.c` である。決めた回の呼び出しで、ファイルを変える・決めた答えを返す・親へ信号を送る・消せないフォルダを作る、を行う。
- 部品の比較では、戻り値・失敗の種類と理由と終了値・9 種の量・子の終了値・`Reader` の記録・一時フォルダの木・`git` と `grep` の起動の記録を比べる。
- 入口の比較では、本物の `diagnostic-git.py` と、Rust の入口の、標準出力・標準エラー・終了値・残った一時フォルダ・作った計画・道具の起動の記録を比べる。
- 時計を呼んだ回数は、子を起動しない区間だけで比べる(組 `limits` の `sweep`)。子を待つ間は、回数が毎回変わるためである。
- 比較から外す値は、次の 5 つだけである。
  - `grep` へ渡す名前の順。名前の集合として比べる。
  - 入口が作る一時フォルダの名前の、毎回変わる 8 文字。残った一時フォルダのファイルの中身にそのパスが出る所も、同じに揃える。
  - 観測の間に変えたファイルの記録の `ino`・`mtime`・`ctime`(組 `change` と、組 `entry` の `changed-record` だけ)。
  - 開くことを確かめる対照のファイルの記録の `ctime`(組 `stale` の `current-head`・`current-branch` だけ)。検査が、版ごとに atime を古くするためである。
  - Mac の `__CF_USER_TEXT_ENCODING`。
- 旧版との比較のほかに、それぞれの版の結果だけで、安全の性質を確かめる。
  - 除外に当たる名前と中身に入れた目印が、応答・標準エラー・一時フォルダの `patch-*`・道具の引数に無い。字面・16 進・base64 を探し、`_b64` で終わる欄は復号した中身も探す。
  - 除外に当たる境界の名前が、応答の `records` と `boundaries` に無い。
  - 除外に当たる object の名前が、Git の引数に無い。
  - 除外に当たるファイルの atime が変わらない(atime の付く場所だけ)。Linux では、`strace` の記録に、除外に当たる名前の `open` と `readlink` が無い(印を付けた条件だけ。Rust の版で見る)。
  - 計画の後に HEAD・ブランチ・profile が変わって止まる条件では、選んだファイルの本文を開かない。atime は両方の版で、`strace` の記録は Rust の版で見る(組 `stale`)。古くない計画では同じファイルを開くことも、対照として確かめる。
  - 一時フォルダを、守る場所(作業ツリー・保護記録・gitdir・共通の管理の場所)の中に作らない。守る場所と、それを指すリンクを `TMPDIR` に渡して、本物の入口で見る(組 `entry` の `places` で始まる 3 つの条件)。
    - 作ってから消した物も見つける。どちらの版でも、Git の記録にある一時フォルダのパスと、Linux では `strace` の `mkdir` の記録を見る。
    - `places-gitdir` は、gitdir を共通の管理の場所の外へ移した linked worktree を使う。ふつうの配置では、gitdir が共通の管理の場所の中に在り、gitdir だけを守る場所に入れ忘れた誤りが見えないためである。
  - 計画の誤りで止まる条件では Git の起動が 0 件、指紋で止まる条件では観測の Git の起動が 0 件である。
  - 元の repo・保護記録・計画の木が変わらない。プロセスが残らない。
  - 設定から起動される物を仕掛けた repo で、仕掛けが動かず、応答が、仕掛けの無い repo と同じである。仕掛けが動くことは、ふつうの Git で先に確かめる。

#### 件数

| 組 | おもな条件 | 件数 |
|---|---|---:|
| `selection` | 既定の式・`.git` の段・方針ごとの式・方針の根の内と外 | 11 |
| `status` | 変更・衝突・境界・sparse・旗・sha256・reftable・linked worktree・コミットの無い repo | 67 |
| `files` | `tracked`・`untracked`・`all`、特別なファイル、深さの上限 | 23 |
| `diff` | 端点の組み合わせ・文脈の行数・衝突・境界・sparse・名前 | 51 |
| `show` | REV と親・`blob`・`patch` | 26 |
| `log` | `--path` と `--under`・merge・件数の上限 | 36 |
| `refs` | 参照の種類・壊れた参照・reftable | 9 |
| `stashes` | stash の有無・上限・記録だけがある場合 | 10 |
| `selection-errors` | 範囲の指定の誤りと、除外に当たる指定 | 62 |
| `git-answer` | 形の崩れた Git の答え | 162 |
| `change` | 観測の途中で変わるファイルと、`--under` の根のフォルダ | 24 |
| `limits` | 量の上限の境・時間の上限・子の時間切れ | 56 |
| `config` | 設定から起動される物の仕掛け | 13 |
| `stale` | 渡す計画の誤り・計画の後の HEAD とブランチと索引と profile の変化・本文を開かないこと・操作の解決のやり直し | 24 |
| `entry` | 入口の 3 つの副命令・引数の誤り・信号・送り先の失敗・後始末の失敗・地域設定・一時フォルダの置き場 | 215 |
| `legacy-tests` | 旧版のテスト 15 本 | 734 |

- 入力は合計 1,523 件である。観測・入口の起動・旧版のテストの中で比べた起動の数で数える。
  - hp-pc(Linux x86_64・Python 3.10.11・git 2.56.1)で全件を流し、不一致は 0 件だった(2026-12-27)。
  - Linux arm64 は、この記録を書いた時点では未確認である。
  - Mac は、PR の前に使い捨てのブランチで流した。入力は 1,506 件である。
    - 直す前は、Intel(`macos-15-intel`)で 15 の条件、Apple(`macos-15`)で 6 の条件が不一致だった。原因と直し方は次の 2 つの項目に書く。
    - 直した後は、Apple(842.6 秒。run 52082877318)でも Intel(1,570.2 秒。run 52084668369)でも、不一致は 0 件だった。
- Mac で、除外に当たるファイルの atime の検査が落ちた(2026-12-27)。比較のフォルダの置き方を変えた。
  - 起きたこと: 旧版だけで落ちた条件と、Rust の版だけで落ちた条件が混ざった。Intel の 1 回と Apple の 1 回で、落ちた条件も違った。
  - 原因は、Mac の Spotlight(ファイルの中身を索引にする仕組み)が読んだことだと推測する。下の実験と、直した後の Apple の結果が根拠である。比較のファイルを開いたプロセスは、直接は確かめていない。
  - 直し方: 比較の一時フォルダの名前を `.noindex` で終わらせた。検査の条件は変えていない。
  - 実験で開いたプロセス: Apple の機械で、確かめ用のファイルを開いたプロセスを `fs_usage` で記録した。Spotlight の `mds` と `mdworker_shared` の名前があった。
  - 実験で変わった atime: 誰も読まないファイルを 375 個ずつ作り、80 秒の間、atime を見た。ふつうの名前のフォルダでは 351 個、`.metadata_never_index` を置いたフォルダでは 350 個、`.noindex` で終わるフォルダでは 0 個で atime が変わった。
- 後始末に失敗した入口の、残った一時フォルダの `gitdir/commondir` の中身が、Mac で不一致になった(2026-12-27。Intel の `entry/failures` の 2 件)。原因は比較器の側にあり、直した。
  - 原因: 中身に、毎回変わる一時フォルダの名前が入る。Linux では後始末がこのファイルを先に消すので、見えなかった(推測)。
  - 直し方: 中身にある、その一時フォルダのパスだけを、決まった字面にしてから比べる。
- 子の出力が上限を超える条件(`limits/amounts` と `git-answer/objects`)は、2026-12-27 に手元で 1 回、不一致になった(負荷を掛けた 3 回目。2 つの条件)。原因は比較器の側にあり、直した。
  - 起きたこと: 上限を超えた子の終了値が、旧版でも Rust でも、0 と -15(SIGTERM)のどちらにもなった。
  - 原因: 子は、上限を超える量を書いた後に自分で終わる。親の SIGTERM が間に合うかは、機械の混み方で変わる。
  - 直し方: 上限を超える子を、信号が来るまで終わらない動作(`r4d5_git.c` の `hold`)にした。上限で止まった観測の最後の子が -15 でなければ、両方の版で同じでも失敗にする。
- Linux だけの入力は 17 件である。組ごとの下限は比較器の `MINIMUM`・`LINUX_ONLY`・`LEGACY_LINUX_ONLY` にあり、割れば失敗にする。
  - `entry/full`(`/dev/full`)の 3 件と、`entry/bytes`(UTF-8 でない名前)の 12 件。
  - 旧版のテスト 1 本(`test_literal_glob_magic_dash_and_non_utf8_paths`)の 2 件。Mac では、このテストが、UTF-8 でない名前の部分を自分で飛ばす。Mac で認める「飛ばした」は、この 1 本だけである。

#### 旧版のテストの対応(R4D-5)

- 組 `legacy-tests` は、`scripts/test_diagnostic_*.py` の 15 本を、比較器の子の Python で流す。`scripts/` の下は変えない。
  - 診断の CLI の起動(`subprocess.run`)を受けて、同じ引数で旧版 → Rust の順に起動し、標準出力・標準エラー・終了値・作った計画を比べる。テストへは Rust の結果を返す。
  - `subprocess.Popen` で直接起動するテストは、Rust だけを起動する。同じテストを、旧版だけでも 1 回流す。
- Python の中を差し替えるテストと文書だけを見るテストは、Rust に替えられない。
  - 比較器の `REPLACED` に、テストの名前と、代わりに確かめる所を並べた(59 件)。
  - 一覧に無いテストが Rust を起動しないか、一覧のテストが Rust を起動するようになると、失敗にする。

#### 時間の記録

- hp-pc(16 CPU)で、全件(1,523 件)は 241.2 秒だった(2026-12-27。`build.py r4d5` の比較の時間)。
- 一時フォルダの置き場などの 38 件を足す前(1,485 件)に、CPU を使い続ける処理 8 本と並べた 3 回は、259.9 秒・262.0 秒・261.4 秒で、どれも不一致 0 件だった。
- 上限は、比較のコマンドで 3,600 秒、ジョブで 90 分である。道具の用意は R4D-4 と同じである。
- CI の Mac の比較の時間は、Apple が 842.6 秒(run 52082877318)、Intel が 1,570.2 秒(run 52084668369)だった。CI の Linux 2 機種の時間は未確認である。

### R4Gの比較

#479の3コマンド(`pending-implementation`・`reviews-dir`・`implementation-git`)は、製品CLIへ未登録・未配布の開発用実装である。
[契約と決定済みの差](design.md#保護記録の探索reviewsの配置内蔵のgit読取りr4g)、[部品と入口](../native/README.md#保護記録の探索reviewsの配置内蔵のgit読取りr4g)を参照する。
通常の `cargo test --locked` だけでは、exampleの単体検査と旧版比較は完了しない。

次の条件を必須とする。足りなければ、比較器は失敗する。例外(未実施と記録して通すもの)は各行に書く。

- Python 3.10系・非root。
- 旧版を動かすPythonは、本家のCPython 3.10.11。`check_r4g.py` は、版と標準ライブラリ20ファイルのSHA-256(`native/ci/r4g_fixtures/cpython-3.10.11-stdlib.json`。python.orgの `Python-3.10.11.tgz` から作った値)を確かめる。UbuntuのPython 3.10.12では、`R4G比較は本家のCPython 3.10.11で実行してください` で止まる。
- 道具の版は、CIのUbuntu 24.04の版(bash 5.2.21・coreutils 9.4・findutils 4.9.0・sed 4.9)。reviews-dirの4節は、基準と違うLinuxでは失敗にする。Macで基準の版が無いときは、4節を流さず、テストごとに未実施と記録する(2026-11-12 00:35の決定)。
- Linuxでは、`strace` と、`/proc` を隠す手段(`unshare -rm` と `mount`。利用者の名前空間を作れること)。`--require-strace` を付けたときだけ、`strace` が使えなければ失敗にする(付けなければ、その対照は未実施と記録する)。`strace` の記録で、pendingが候補とその下を開かないこと・Gitを起動しないことを確かめる。`--require-userns` を付けると、名前空間を作れない機械は未実施でなく失敗にする(CIのLinuxは両方を付ける。名前空間を作れない手元の機械では付けず、その組を未実施と記録する)。
- 旧版の前提(bash 4.0以上・大文字と小文字を区別するファイルシステム)。基準の機械(Linux)で欠ければ、比較器は失敗する。Macで欠けるときは、2026-11-12 00:35の決定のとおり、前提を要る組を名前と理由つきで未実施と記録する(合格に数えない。S3I-Aと同じ扱い)。対象は次の15件である。代用品の事前検査の組は、どの機械でも流す。
  - 既存の `PendingOwnerTests` の `take` を使う3件。
  - 既存の `RealRepositoryTests` の全部6件。
  - `IgContract` の実の事前検査の組4件。
  - `IgReadonly` の実の事前検査の組2件。
- 一時フォルダのパスは短くする。既存テストが一時フォルダの下に作るAF_UNIXのソケットのパスは、Linuxで107バイト、Macで103バイトまでである。超えると、比較器が流す前に止まる。

リポジトリ直下で実行する。出力先はリポジトリ外に置く。次はLinux x86_64の例であり、他機種はその機械のRust対象名へ変える。

```bash
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && cargo test --locked -p dev-workflow-cli --example r4g_contract)
(cd native && cargo test --locked -p dev-workflow-platform)
(cd native && cargo build --release --locked -p dev-workflow-cli --example r4g_contract --target x86_64-unknown-linux-musl)
TMPDIR=/tmp/r4g python3 -B native/ci/check_r4g.py \
  --fixture "$CARGO_TARGET_DIR/x86_64-unknown-linux-musl/release/examples/r4g_contract" --require-strace --require-userns
python3 -B -m unittest discover -s native/ci -p 'test_r4g.py'
python3 -B -m unittest discover -s scripts -p 'test_native_r4g.py'
```

- `TMPDIR` は、短い名前の、自分だけが書けるフォルダにする(例の `/tmp/r4g` は先に作る)。
- `check_r4g.py --fixture` は、実行できるRustの実行ファイル(ELFかMach-O)の絶対パスだけを受ける。旧版のスクリプトや、ほかの実行ファイルは拒否する。引数なしの起動が、入口の固定の文を返すことも確かめる。
- `native/ci/test_r4g.py` は、比較器の自己検査73件である。`scripts/test_native_r4g.py` は、その自己検査の `Comparator`(本家のPythonも `strace` も使わない検査)に、`unsafe` と `link_section` を置く場所の静的な確認などを足し、外部のRustのビルドなしで全回帰テストへつなぐ76件である(`scripts/run-all.py` が自動で集める)。
- Cargoと `native/ci/` の検査は、`run-all.py` に含まれない。
- 比較の始めに、`R4G: 機械: <OS> <カーネルの版> <CPU>(待つ所の名前は WCHAN_NAMES で受け付ける)` と、`R4G: 旧版の前提: bash 4.0 以上 <パスか無し>・ファイル名の大文字と小文字を<区別する|区別しない>` の行を出す(前提が欠けるときは、行の末尾に未実施にする組を並べる)。PATHの外にbash 4.0以上があれば、PATHの先頭へ足して、旧版とRustの両方に同じbashを使わせる。
- 待つ所の同期は、`/proc/<pid>/wchan` の名前を表 `WCHAN_NAMES` で受け付ける。pipeの読みは `pipe_read` と `anon_pipe_read`(Linux v6.15で名前が変わった。CIのカーネルで確認する)、子を待つのは `do_wait`、FIFOは `wait_for_partner` と `fifo_open`、眠りは `hrtimer_nanosleep` である。表に無い名前では、理由つきで止まる。
- 単体テストのうち、その機械のbashと比べるもの(`platform` の `bash_exec_failure_matches_bash`・`bash_lookup_matches_bash`・`bash_spawn_matches_bash_for_inherited_fds_and_signals`・`diagnostics_match_bash_in_the_c_locale`・長い `#!` の組)は、bashが5.2.21のときだけ比べる。ほかの版では「その機械のbashとは比べなかった」を出す。`cli` の `installed_locales_match_locale_a` はLinuxだけで比べる。

#### 容器(Ubuntu 24.04)と本家のCPython 3.10.11の用意

道具の版の基準に合わせるため、手元ではUbuntu 24.04の容器で流した。作業機hp-pc(Python 3.10.12・bash 5.1.16・coreutils 8.32・findutils 4.8.0・sed 4.8)の本体では、reviews-dirの比較が基準違いで失敗する。

- 容器の中身: `ubuntu:24.04` に `git`・`strace`・`ca-certificates`・`locales`・`language-pack-ja`・`language-pack-ja-base` を入れ、利用者 uid 1000 で実行した。道具の版は、bash 5.2.21・coreutils 9.4・findutils 4.9.0・sed 4.9・git 2.43.0である。
- 起動の指定: `--network none`。`/proc` を隠す組が `unshare -rm` と `mount` を使うため、`--security-opt seccomp=unconfined --security-opt apparmor=unconfined` を付けた。短い `TMPDIR` を取り付ける。
- 本家のCPython 3.10.11は、`uv`(0.11.8)の `cpython-3.10.11-linux-x86_64-gnu` を、作業場所の外の場所へ入れて使い、`PATH` の先頭に `python3` として置いた。版・実装・20ファイルのSHA-256がすべて一致した。
- 日本語の翻訳(`locale-langpack`)が容器に入っているので、`mkdir` などの診断は日本語になる。reviews-dirの外部コマンドの診断は、旧版と同じ外部コマンドを起動するので、翻訳まで一致する。
- CIの `actions/setup-python` の3.10.11が、この確かめを通るかは未確認である(CIの最初の実行で確かめる)。

#### `strace` と `/proc` を隠す組

- Linuxの準備は、`r4g`・`r4g-universal` の工程の始め(`r4g_prepare()` から `prepare_r4g_linux()`)だけで行う。`strace` が無ければ `apt-get` で入れ、GitHubのUbuntu 24.04がAppArmorで止めている利用者の名前空間を `sysctl` で許す。`prepare`・`build`・`reproduce`・`distribution` では行わない。
- `/proc` を隠す組は、新しい利用者とマウントの名前空間で `/proc` を空の `tmpfs` で隠し、reviews-dirの `ensure`・`save-untracked`・使い方の誤りが、旧版もRustも動くことを比べる(コマンド置換のサブシェルの `fork` を含む)。
- 名前空間を作れない機械(容器の既定のseccomp・利用者の名前空間の制限など)では、この組を「未実施」と記録する。合格には数えない。

#### 未実施の数え方と最終の行

- テスト全体を流せなかったとき(Linuxだけの組をMacで流せない・名前空間を作れない機械など)は、合格の件数から引く。
- テストの一部の組(`/dev/full` の組など)だけを流せないときは、ほかの組が流れるので件数から引かず、未実施の件数にだけ入れる。
- 未実施は、1件ずつ `R4G: 未実施: <テスト>(<組>): <理由>` の行に出す。
- 最後の行は `R4G: 合格(N 件・未実施 M 件・strace の対照: <実施|未実施(この機械では使えない)>)` である。未実施の件数が、CIの期待と合っているかは、CIの最初の実行で確かめる(未確認)。
- 管理担当の確認待ちの項目(未決。比較器の `UNDECIDED_ITEMS`)が残れば、最終の合格を失敗にする。未決が無いときは `R4G: 未決: 0 件` を出す(現在はこの形)。残ったときは `R4G: 未決(管理担当の確認待ち。合格に数えない): …` を出し、最後に標準エラーへ `R4G: 不合格: 未決が <数> 件残っている(--allow-undecided を付けたときだけ記録して続ける)` を出して失敗にする。`--allow-undecided` は、残っても記録して通す切替えで、品質の検査には使わない。

#### 決定済みの差の一覧

- `native/ci/r4g_fixtures/decided-differences.json` が、旧版とRustの差として扱ってよいものを持つ。決定20件(各項目に決定の日時・出典・対象のコマンド・対象のケース)と、比較の前提の外9件である。決定の内容は [設計のR4G節](design.md#利用者管理担当の決定とその当て方)にある。
- 一覧に無い差は不合格にする。ケースが決定を当てるときは、決定の名前を指す(`applied`)。一覧に無い名前・その決定の対象でないコマンド・対象でないケースは、`Difference` として不合格にする。
- 2026-11-12 09:58の追加の決定(bashの動きを変えるほかの環境変数)は `bash-behavior-env`、14:24の追加の決定4(呼出元がexportした名前の子の値)は、決定の一覧ではなくケース(`reviews-dir` の20組と、自己検査の `REVIEWS_SCRIPT_NAMES`)で当てている。どちらも [設計のR4G節](design.md#利用者管理担当の決定とその当て方) に内容がある。

#### Macの前提の直し(PR #496のCIの失敗から)

製品の差ではなく、テストの前提がLinuxだけだったものを直した。Macの全体の結果と時間は、CIの後に記録する(未確認)。

- `SIGCHLD` を無視して起動した親の子は、Linuxでは自動で回収される(`ECHILD`)。Macのカーネルは回収しないので、期待をMacでは終了値のとおりにした。旧Pythonの子の終了値の確かめも同じ。
- APFSはUTF-8でない名前を作れない。Macは `-é`(非ASCIIのUTF-8の名前)を使う。UTF-8でない名前を作る既存テスト1件は、Macで未実施と記録し、UTF-8の名前だけの同じ入力の組をどの機械でも比べる。
- Macの一時フォルダ(`/private/var/…`)は長く、`#!` の行がMacの `/bin/bash` 3.2の読む長さを超えた。木を `/tmp` の下に作る。
- Macの旧Pythonが自分の環境へ足す `__CF_USER_TEXT_ENCODING` は、2026-11-12 02:41の決定のとおり再現せず、比較で除く。
  - 比較器(`check_r4g.py` の `runtime_added`)は、子の環境の `__CF_USER_TEXT_ENCODING` を、位置を問わず外し、値と有無を記録する。数も位置も確かめない。
  - `platform` の単体テスト `python_environ_keeps_the_first_value_and_the_insertion_order`(比較器の自己検査ではない)は、旧Pythonの `os.environ` に、Macではちょうど1つ・Linuxでは0個あることを確かめてから、その1組だけを除いて比べる。位置は問わない。
- Xcodeの仲介の `python3` は使わない。
- 比較器は、Macの端末(pty)の読み取りで、子の側のfdを子が終わるまで開いておく。xnuでは、子の側の最後のcloseで、たまった出力を捨てうるためである(`check_r4g.py` の `pty_run` の説明)。
- 比較器は、試験用のrepoを作るgitに `-c maintenance.auto=false -c gc.auto=0` を付ける。新しいgitはcommitの後に手入れ(maintenance・gc)を後ろへ切り離して走らせ、比較器の読み取りと競う(Mac arm64のCIで、読む途中に `.git/objects/maintenance.lock` が消えて落ちた)ためである(`check_r4g.py` の `NO_AUTO_MAINTENANCE` の説明)。
- 旧Pythonの地域設定の強制で `POSIX` を `C` と同じに扱うのはLinuxだけで、Macでは扱わない。Rustは、Linuxで `C.UTF-8`、Macでは `/usr/share/locale/<名前>/LC_CTYPE` がある最初の名前(`C.UTF-8`・`C.utf8`・`UTF-8`)を選び、無ければ強制しない(製品の `python_startup.rs` の `coerced_locale()`)。

#### 手元の実測(Linux x86_64の容器、2026-11-12)

比較したのは、mainの `942a4ded2b92fa4d5f517aeacdd399d63ed57a0c` の上の、R4Gの実装commit `9ebbf500c7c314693a7698baa9e4bc3aa3324679` に対応する作業場所である(最終の検証SHAでの再実行は未実施)。容器は、Ubuntu 24.04・本家のCPython 3.10.11・root以外で、`--require-strace --require-userns` を付けた。

- `check_r4g.py` の全体は、190件・未実施0件・`strace` の対照は実施で、合格した。時間は904〜983秒である(負荷が10〜13の手元。CPUを2つと4つに絞った回を同時に流した回は976秒と983秒)。
  - その後、旧版の前提の直しと、実の事前検査と代用品の両方を流す形にした後の全体は、198件・未実施0件で、約827秒だった(記録の値。件数と時間が延びた)。比較器のMacの端末(pty)の読み取りの直しの後の、容器の全体は、200件・未実施0件・711秒だった(記録の値)。試験用のrepoを作るgitに自動の手入れを起こさない指定を付けた後の全体は、201件・未実施0件・678秒だった(記録の値)。群への信号の前に待つ処理を、群の一覧を取り直して顔ぶれが同じときだけ待ち終わる形に直した後の全体は、202件・未実施0件・663秒だった(記録の値。CIのカーネル7.0の機械で、一覧の後に生まれた子を漏らす競合が出たため)。Macの全体の結果と時間は、CIの後に記録する(未確認)。
  - 時計で決まる分は約181秒である(本物の期限の Git 30秒と事前検査120秒を、旧版とRustの両方で待つ分と、本物の時計の上限の節)。
- `cargo test --locked`(ワークスペース全体): 138件が成功した(記録の値。run-checks の最後の実行〈実装commitの前〉で、`cargo test` とexampleは終了コード0だった。件数は記録していない)。
- `cargo test --locked -p dev-workflow-cli --example r4g_contract`: 52件が成功した(記録の値)。
- `native/ci/test_r4g.py` 60件・`scripts/test_native_r4g.py` 63件・`native/ci/build.py test` 120件が成功した(main cb1a8ee〈#497〉を取り込んだ後のソース〈ff06947〉で再実行した。#497が `test_native_ci.py` にテストを足したため、115件から増えた。`test_r4g.py`・`test_native_r4g.py` の件数は、記録の値)。
- 書式・clippyは、この機械と、aarch64-apple-darwin・x86_64-apple-darwin・aarch64/x86_64-unknown-linux-muslの型検査で警告0だった(記録の値)。Macの実行は未確認である。
- 製品(musl release)の `check_probe.py`・`check_resolve_task_dir.py` の714件が成功した。`.init_array` と起動の比較は、基準と同じだった(8 / 8バイト・72通り全部同じ。記録の値)。

#### 未確認の条件

- CIの実測(`r4g`・`r4g-universal` の4機種と署名後のMacの時間と、上限〈60分・30分〉に収まること)。CIの実測は未記録である。見込みは [native/ci/README.md](../native/ci/README.md) にある(未確認の推測)。
- CIの `actions/setup-python` の3.10.11が、本家の確かめを通ること。
- Macの実機・最低OSの版での動作と、Macで基準の道具(bash 5.2.21など)を用意できるか。
- 作業機の本体(bash 5.1.16など)での全体の合格(基準違いで失敗する設計である)。
- 全回帰テスト(`run-all.py`)と、最新のmainを取り込んだ後の最終の検証。

#### 自己検査の孫の確かめの揺れ(#511)

- 比較器の自己検査 `test_pty_run_reads_everything_the_child_wrote_before_exiting` が、CI の Linux arm64 で 1 回落ちた(run 45094423658 の attempt 2・job 137459403833・カーネル 7.0.0-1017-azure)。
  - 落ちたのは最後の確かめ(`self.assertFalse(self.m.pid_alive(pid))`)。待ちの条件の `pid_alive` が「死んだ」と読んで抜けた後に、確かめの `pid_alive` が「生きている」と読んだ。
  - このテストの所要は約 4.1 秒で、合格の回と同じだった。10 秒の待ちの上限には届いていない。
- 原因の候補(推測。未確認):
  - (a) Linux は、終わったプロセスを回収している途中の短い間、`/proc/<pid>/stat` に状態 `X` を出す。直す前の `pid_alive` は `X` を「生きている」と読んでいた。手元(x86_64・カーネル 6.8)で、親を失った孫を SIGKILL で止めて読み続けると、400 回中 47 回で `Z` の後に `X` が見えた。
  - (b) 番号の再利用。(c) `/proc` の読みの一時的な失敗(`process_state` は読みの失敗をすべて「無い」にする)。
  - 手元で、テストと同じ「待つ → もう一度読む」読み方を 1500 回流すと、「生きている」は 0 回だった(再現していない)。
- 直し(`native/ci/check_r4g.py`・`native/ci/test_r4g.py`):
  - 死んだと読む状態の組 `DEAD_STATES` に `X` を足し、`pid_alive` はその組で判定する。比較の観測(代用品が残っていたか)も、回収の途中の代用品を「残っていた」と読まなくなる。
  - 死ぬのを待って最後の読みで判定する `wait_process_dead` を足した。テストはそれで判定し、1 回だけ読み直して見張る(仮説が外れていたときに原因を隠さない)。
  - 落ちたときは、待ちで読んだ状態の並び・読み直した状態・待った秒数と、`process_report` の情報(`/proc/<pid>/stat` の行・`status` の状態と親と信号の欄・`cmdline`・`wchan`。Mac は `ps -ww` の行)を失敗の文に出す。読み直しが生きていて `cmdline` が孫でなければ (b)、孫のままなら (c) かほかの原因と見分ける。
  - 待ちの上限(10 秒)と `pty_run` の時間切れ(0.5 秒)は変えていない。
- テストを 3 件足した。`native/ci/test_r4g.py` は 60 件から 63 件、`scripts/test_native_r4g.py` は 63 件から 66 件、CI の比較器が流す `Comparator` は 59 件から 62 件になった。
  - main の版の比較器では、足した 3 件が落ちる(`X` の場合の判定が FAIL、2 件は関数が無いので ERROR)。
  - わざと入れる誤り(変異)で確かめた: `DEAD_STATES` を `(None, 'Z')` に戻すと 2 件、`wait_process_dead` が抜けた後にもう 1 回読む形にすると 1 件が FAIL になる。
  - 直した後、手元で `test_pty_run_reads_everything_the_child_wrote_before_exiting` を 20 回流して 20 回合格した(直す前も手元では落ちない。通常の経路を壊さないことの確かめ)。

#### 自己検査の状態の文字の比べ方の揺れ(#524・2026-11-26 の記録)

- 2026-11-25 に、比較器の自己検査 `test_process_report_collects_the_state_and_says_when_missing` が、CI の Mac x86_64 で 1 回落ちた(main の push〈PR #520 の merge〉の Native run 45539632217 の attempt 1・`r4g (macos-x86_64, macos-15-intel)`・job 138980658513)。
  - 失敗は `native/ci/test_r4g.py` の `AssertionError: 'S' != 'R'`。流し直した attempt 2 では合格した。
- 原因(コードを読んで確かめた。CI の回がこれによるかは推測): Mac の形(`ps` で読む形)の確かめが、自分のプロセスの状態の文字を `process_report` と `process_state` の 2 回の `ps` で読み、同じかを比べていた。
  - テストのプロセスは、`ps` を起動して待つ間は眠っていて(`S`)、その前後は走っている(`R`)。どちらの文字になるかは、`ps` が読んだ瞬間で決まる。
  - Linux の機械で `sys.platform` を `darwin` に差し替えて読むと、状態の欄は `S` だった(CI の回と同じ文字)。
- 直し(`native/ci/test_r4g.py` だけ。比較器の本体 `check_r4g.py` は変えていない):
  - 自分の行(`ps` の形。`pid <番号>: <pid> <ppid> <pgid> <stat> <args>`)は、`pid <番号>:` に続く `ps` の出力の 1〜3 番目の欄が自分・親・プロセスグループの番号で、4 番目の欄の 1 文字目が `ps` の状態の文字の 1 つであることを確かめる。状態の文字は、macOS の `ps` と procps(Linux の `ps`)の文字を合わせた `D`・`I`・`R`・`S`・`T`・`t`・`U`・`W`・`X`・`Z`。2 回目の読みとは比べない。
  - 2 回の読みの比べは、SIGSTOP で状態が止まった状態(`T`)に決まる子で行う。`wait_state` で止まった状態を待ってから、`process_report` の状態の欄と `process_state` が同じことを確かめる。
  - Linux の形(`/proc` で読む形)は、自分の `/proc` を自分で読む間は `R` に決まる(推測)ので、2 回の読みを比べたままにした。
  - Linux の機械では、`ps` の形も `sys.platform` を差し替えた `subTest` で流す。今までは Mac の CI でしか流れていなかった。
- テストの件数は変えていない(`test_r4g.py` 63 件・`test_native_r4g.py` 66 件・CI の比較器が流す `Comparator` 62 件のまま)。
  - Linux の機械で、直す前のテストに `sys.platform` を `darwin` にする差し替えと、自分の番号への `process_state` だけ `R` を返す差し替えを入れると、`'S' != 'R'` で落ちる(`darwin` の差し替えが無いと、Linux の形の分かれ道を通るので落ちない)。直した後のテストは、同じ差し替えでも通る。
  - わざと入れる誤り(変異)で確かめた: `ps` の欄から `stat` を外す・`pgid` と `stat` を入れ替える・`process_state` が別の欄を読む・Linux の形の `State` の行を外す・`status` を自分の番号から読む、の 5 つのどれでも、直したテストが落ちる(Issue #524 の完了条件 2)。
  - Mac の実機の動きは、PR の CI の Mac の `r4g`・`r4g-universal` の自己検査で見る(この記録を書いた時点では未確認)。

#### 遅い機械で旧版だけが5秒の上限に当たる揺れ(#595)

- CI の Intel Mac で、`PendingCheckpoints.test_signals_at_checkpoints` が 1 回落ちた(Native の run 52129215753)。旧版だけが、製品の「走査全体の5秒の上限」に当たった(`time-limit`)。
  - 機械が遅かったためと推測する(負荷は測っていない)。製品の上限と、旧版・Rust の動きは変えていない。
- 故障や信号を包みで差し込む回は、進まない時計(`[0.0]`)を旧版と Rust の両方に渡す。時計を指定した回(上限そのものを確かめる回)は、今までの値のままである。
  - `test_sigint_while_stdout_pipe_is_blocked` も同じ時計を使う。この回は、上限に当たったことを外から見分けられないためである。
- 本物の時計で動く回は、旧版だけが上限に当たったとき、両方の版を測り直す(`check_r4g.py` の `pending_rerun`)。
  - 測り直しは 3 回まで(合計 4 回)。4 回続けば不合格にする。
  - 旧版の標準エラーの `pending-implementation: time-limit ` で始まる行で見分ける。無ければ、標準出力の JSON の `issues` の `code` を見る。終了値 11 はほかの理由でも出るので使わない。
  - Rust だけが上限に当たった回と、ほかの不一致は、1 回も測り直さずに不合格にする。両方が当たった回も測り直さず、そのまま比べる。
  - 旧版だけが上限に当たった回でも、Rust が時間切れか、その件が許さない終わり方(終了値20の`internal-error`・panic・想定外の信号など)なら、測り直さずに不合格にする。
  - 回数と理由と、比べなかった回のRustの終了値は、`R4G: 観測: pending の測り直し ` で始まる行に出す。不合格の回では、不合格の文に入れる。
- `test_real_clock_limit_with_a_stopped_process` は、本物の時計のまま残した。止める前に旧版が上限に達した回だけを、同じ上限で測り直す。
- 残る所:
  - 標準出力と標準エラーの両方を読めない回では、測り直しが効かない。
  - 既存のテストの 2 件(`PendingOwnerTests` の `test_mark_kinds_size_and_format_stop_with_reason`・`test_take_mark_still_stops_overlapping_or_unknown_work`)は、呼出しの前後が 5 秒未満であることを本物の時計で確かめる。遅い機械では落ちうる。
- 自己検査を 10 件足した。`native/ci/test_r4g.py` は 63 件から 73 件、`scripts/test_native_r4g.py` は 66 件から 76 件、CI の比較器が流す `Comparator` は 62 件から 72 件になった。

### S3I-Aの比較

#474の `implement-guard.sh` のGitを呼ばない部分は、#474の時点では製品CLIへ未登録・未配布の開発用実装だった。D3(#626)で製品に登録して配る(下の「D3の検査」)。
[契約と当てた決定](design.md#implement-guardのgitを呼ばない3コマンドと記録の読み取りs3i-a)、[部品と入口](../native/README.md#implement-guardのgitを呼ばない3コマンドs3i-a)を参照する。

- 比較はPython3.10系・root以外の通常利用者で行い、Cコンパイラ(`cc`)を要る。どれかが欠ければ、比較器は省略せずに失敗する。
- 版に依る欄(道具の文・bashの文・`strerror` の文など)があるので、範囲 `full` は基準の環境で流す。基準はCIのUbuntu 24.04(bash 5.2.21・coreutils 9.4・findutils 4.9.0・sed 4.9・grep 3.11・glibc 2.39・CPython 3.10.11)で、手元ではこれと同じ版の容器を使う。基準と違う機械では、範囲 `full` を失敗にする(skip にしない)。
- 通常の`cargo test --locked`だけでは、exampleの単体検査と旧版比較は完了しない。
- exampleの単体テストのうち、故障の固定期待(`expected_old.json` の故障の13件)と照らす `faults_match_the_measured_old_version` は、Linuxだけで流す。
  - この固定期待は、Linux(glibc 2.39)の旧版に `LD_PRELOAD` で故障を起こして測った。errno の文(例: EBUSY の `Device or resource busy`)が、Macの `strerror_r` の文(`Resource busy`)と違う。
  - Macでは、故障の差し込み点の確かめが無い。

リポジトリ直下で実行する。出力先はリポジトリ外に置く。

```bash
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && cargo test --locked -p dev-workflow-cli --example implement_guard_contract)
(cd native && cargo build --release --locked -p dev-workflow-cli --example implement_guard_contract --target x86_64-unknown-linux-musl)
python3 -B native/ci/check_implement_guard.py --fixture "$CARGO_TARGET_DIR/x86_64-unknown-linux-musl/release/examples/implement_guard_contract"
python3 -B -m unittest discover -s native/ci -p 'test_implement_guard.py'
python3 -B native/ci/implement_guard_measure.py --check      # 旧版の測定の照らし(手元だけ。約20〜24分。2026-11-12 の 3 回で 1228〜1459 秒)
python3 -B native/ci/implement_guard_mutations.py            # Rust のソースへの変異の確かめ(手元だけ)
```

- `--fixture` の省略・空・相対パス・不在・実行不能・通常ファイル以外を拒否する。配布済み実行物やPATHへ切り替えない。
- 旧版(sha256 `3f31dad7…`)と旧helper(`0f33bf55…`)の sha256 と、使い方の文が旧版の2〜202行と同じことを、最初に照らす。違えば失敗する。
- 範囲は `--scope full|mac|signed` で選ぶ。省略はLinuxが `full`、Macが `mac` である。
  - `full`: 下の群の全部と、ほかの段の全部。
  - `mac`: 引数と使い方・保護領域の確かめ・記録の読み取り・taskmd-diff・restore-taskmd の停止(8件)・cleanup。Macで比べられないケース(`/dev/full`・UTF-8でない名前・mode 1700・GNUの道具の文が出るケースなど)は外し、群ごとの件数と理由を「未実施」の行に出す。bash 4.0以上が無いMacでは、旧版との比較を未実施と記録し、Linuxで旧版を測った固定期待(13件)と照らす。
    - 旧版の `take` は、bash 4.0以上が無いと `bash 4.0 以上が必要` で止まる。そこで、13件のうち配置の要る8件の記録は、比較器が旧版の `take` と同じ形で、Python(`PyTake`)で書く。範囲 `signed` でも同じである。
    - Pythonで書く記録は、比較器の配置(1つのリポジトリ。下のリポジトリ・`.gitmodules`・unmerged が無い)だけを写す。写していない配置では、推し量らずに止める。
  - `signed`: 署名後の実行物が動くことの確かめ(引数と使い方・保護領域の確かめ・`taskmd-diff` の `same` の3件)。
- 比較器の自己検査(`test_implement_guard.py`。39件)を、どの範囲でも比較器の中から流す。OSで成り立たない件と、bash 4.0以上が無いときに旧版を起動する件は、skip にして理由を「未実施」の行に出す。
  - 39件には、詰めたFIFOの段の15件と、準備の git が手入れを起こさないことの確かめ1件(#600)を含む。
    - 見分け方の6件: x86_64・aarch64・`wchan` が `0` の3通りの `/proc` の中身を、偽の `/proc` として与える。`wchan` の名前の集合・`wchan` の `.` から後ろの接尾辞を落とすこと(`pipe_write.isra.0` は見分け、`pipe_writer` は見分けない)・名前の欄の `)`・write の番号を持たない機械・ケースの並びの48件も確かめる。
    - 段の始めの試しの4件: 本物の試しで見分けられること。試しの子・FIFOの詰め方・期限・`wchan` の名前の集合を差し替えて、書かせる前に止まったと見なした・止まらずに終わった・期限の中で見分けられない、の各経路が問題になること。
    - 段と main の配線の5件: 試しの失敗が問題になり、ケースを流さないこと。write の番号を持たない機械では未実施になり、その行を出すこと。待ち切りの上限で残りを流さないこと。試しの失敗が結果の行の問題に数えられること。未実施が未実施の一覧と結果の行に入ること。
  - 39件には、bash 4.0以上が無いMacをまねる1件を含む。偽の bash 3.2(版を聞かれると3を返し、ほかの起動には `bash 4.0 以上が必要` と終了値2を返す)をPATHの先頭に置き、範囲 `mac` と `signed` を別のプロセスで流す。固定期待の13件がすべて比べられて合格することを確かめる。Macでは流さない(本物の範囲 `mac`・`signed` が同じ道を通る)。
- 比べるのは、終了値(信号で終わればその番号)・stdout・stderr・記録の中のファイル・所属の印・タスク本文・cp の観測器が記録した子の環境と argv・偽の `git` の起動の回数である。
  - 置き換えるのは、旧版の実行環境のパスの既知の欄(bashの文の先頭の呼出名など)・`Current thread` の値・一時フォルダの16進32桁・`printf` の `%(` の誤りの文の1文字だけである。
  - 子の環境は、追加の決定4の6個(`CAP`・`RP`・`SP_DIR`・`helper`・`helper_dir`・`python_path`)だけを両方の集合から外して比べる。外した名前ごとの旧版とRustの有無と値は、`S3I-A: 決定 4 の名前の記録:` の行にケースごとに出す。Rustの側は、受け継いだ値と同じか、受け継いでいなければ無いことを確かめる。
- ケースの一覧(範囲ごとに、群ごとの件数とラベルの一覧の sha256)は `native/ci/implement_guard_fixtures/case_lists.json` に固定する。ほかの固定期待と一覧も、同じフォルダに件数と sha256 で固定する。

範囲 `full` の群ごとの件数(2026-12-28。S3I-C2 #579 で `compare` の残りを移した後):

| 群 | 比べた件数 |
|---|---|
| 引数と使い方 | 117 |
| 保護領域の確かめ | 159 |
| 記録の読み取り | 67 |
| taskmd-diff | 31 |
| restore-taskmd | 49 |
| cleanup | 19 |
| 出力の故障 | 118 |
| 起動の状態 | 39 |
| 旧版の記録の相互読み | 15 |
| Git と道具の不起動 | 3 |
| 合計 | 617 |

- 境界の印(まだ移していない所で止まる印。終了値99)は、S3I-C2 #579 で消した。Rustが99を返したら、どの件でも不合格にする。
  - 合計の617件は、印があったときの「比べた件数」と「印の件数」の合計と同じである。`take` の本体の比較は [S3I-Bの比較](#s3i-bの比較)にある。
- 群のほかの段: 決定D5の3件・PATHを絞ったRustの3件・詰めたFIFO(読み手が読まないパイプ)で止めて TERM・INT・HUP を送る48件・Pythonで書く記録の14件の配置・strace(プロセスの起動を記録する道具)の3件・`/dev/null` を開けない起動の4件・fd 0〜2を閉じた起動の32件(旧版とRustをそれぞれの固定期待で照らす)。
  - Pythonで書く記録の段(`run_record_writer`)は、bash 4.0以上が無いMacで比較器が書く記録が、旧版の `take` の記録と同じことを確かめる。配置は、固定期待のうち配置の要る8件と、保護領域の置き場の候補を変えた `taskmd-diff`・`cleanup` の6件(`..` を含む `XDG_STATE_HOME`・HOMEの `.local/state`・HOMEの `.cache`)である。
    - 同じ配置で、旧版の `take` の後に記録をPythonで書き直す。記録の中のファイル(名前・種類・mode・リンクの数・中身)・所属の印・`take` の stdout と stderr を比べる。
    - 旧版の `take` の記録を旧版で読んだ結果と、Pythonの記録を旧版とRustで読んだ結果(終了値・stdout・stderr)が同じことを確かめる。固定期待の8件は、その固定期待とも比べる。
  - 詰めたFIFOの段は、段の始めに1回だけ、書き込みで止まったことを `/proc` から見分けられるかを試す。ケースと同じ起動器で bash の小さな子を起こし、詰めたFIFOへ書かせる。書かせる前の0.5秒は止まったと見なさず子も終わらないこと、書かせてから10秒の中で見分けられることを確かめる。
    - 見分け方(設計の Task 4.1 と、2026-11-19 03:44 の管理担当の判断。Issue #474 の追加修正記録): `/proc/<pid>/stat` の状態が `S`(割り込める待ち)で、`/proc/<pid>/syscall` の番号が機械の write(x86_64 は1、aarch64 は64)で、その fd(1か2)が詰めたFIFOを指し、`/proc/<pid>/wchan` がパイプへの書き込みで待つ関数の名前(`pipe_write`・`anon_pipe_write`・`fifo_pipe_write`)のどれかである。
    - `wchan` は、コンパイラが付ける `.` から後ろの接尾辞(例: `pipe_write.isra.0`)を落として比べる(同じ判断)。
    - `anon_pipe_write` と `fifo_pipe_write` は、新しいカーネル(Linux 6.14 以降と推測)で関数の名前が変わる見込みへの読み替えである(推測。未確認)。
    - 試しで見分けられなければ、問題(失敗)に数え、段のケースを流さずにすぐ終える。問題の文には、最後に読んだ `stat`・`syscall`・`wchan` の値を出す。試しの子を書かせる前に止まったと見なしたときと、試しの子が止まらずに終わったときも、問題に数える(比較器の誤り)。
    - write の番号を持たない機械(x86_64・aarch64 のほかのLinux。CIに無い機械)と、Linuxでない機械だけは、段を流さずに未実施と記録する(同じ判断)。
    - 見分けられるのに、ケースの片側でも止まりを確かめられなければ、問題に数える。問題の文に、最後に読んだ値を出す。止まりを見分けられずに15秒を待ち切った片側が4回になったら、残りのケースを流さずに問題にする。
  - strace の段は、strace が無いか ptrace(他のプロセスを見張る仕組み)が使えなければ、未実施と記録する。試し(`/bin/true` を記録する)が20秒で終わらないか、strace を起動できないときも、未実施と記録する。
  - `/dev/null` を開けない起動は、利用者の名前空間(`unshare -U -m`。権限なしで、そのプロセスだけのファイルの見え方を作る仕組み)を作れる機械だけで流す。作れなければ、未実施と記録する。名前空間の試しが20秒で終わらないか、起動できないときも、未実施と記録する。手元の基準の容器では、`--security-opt seccomp=unconfined --security-opt apparmor=unconfined` を付けて流した。
- 旧selftestは、旧版流しとRust流しの2通りで流す(群Lの変異は含めない)。Rust流しは、`take`・`taskmd-diff`・`restore-taskmd`・`cleanup` と使い方をRustへ、`config-check`・`compare` を旧版へ渡す包みを使う。
  - 確かめの行は611行で、全部がRustを通る。Rustを通った行の最低件数(611)を固定する(S3I-Bの前は583行。`take` は旧版へ渡していた)。
  - Rust流しで FAIL を許すのは、固定の一覧(`selftest_allowed.json`)の82行だけである(S3I-Bの前は28行)。増えた行は、`take` で起動しなくなった道具の偽が効かない行などである。一覧の外の FAIL と、一覧の中の PASS は失敗にする。
- 管理担当の検証(2026-11-12 22:45に終わった回。機密と既存の未追跡を持ち込まない検証用コピー)では、範囲 `full` が旧版と比べた597件・境界20件・未実施0・不一致0・532秒で合格した。
- 実装担当の回(2026-11-13。CIの直しの後。手元の基準の容器)では、範囲 `full` が旧版と比べた597件・境界20件・未実施0・不一致0・554秒で合格した。Pythonで書く記録の段は20.8秒だった。
- 実装担当の回(2026-11-19。詰めたFIFOの段の見分け方の直しの後。手元の基準の容器)では、範囲 `full` が旧版と比べた597件・境界20件・未実施0・不一致0・問題0・650.6秒で合格した。詰めたFIFOの段は48件・49.1秒だった(試しは0.5秒。`wchan` は `pipe_write`)。比較器の自己検査は38件・31.0秒だった。
- 実装担当の回(2026-12-25。S3I-Bの `take` を移した後。手元の基準の容器)では、範囲 `full` が旧版と比べた599件・境界18件・未実施0・不一致0・問題0・536.2秒で合格した。管理担当の最後の回(ほかの検査と同時に流した)は、同じ件数で694.8秒だった。

#### 旧版の測定の照らし(手元だけ)

- `implement_guard_measure.py` は、比較器で同じ時点を作れない結果を、旧版で測って固定期待(`expected_old.json`)にする。CIでは流さない(2026-11-12 12:59の決定)。旧版か道具の版が変わったときに、手元の基準の容器で測り直す。
- 信号(道具の地点): 旧版が起動する道具の偽(Cで組んだ観測器)をPATHの先頭に置いて止め、TERM・INT・HUP を送って結果を測る。201地点(Rustの地点は192。決定D5の道具の地点が9)を、地点ごとに6回流す。
  - Rustの結果(罠が道具の直後に動いた結果)が出なければ、30回まで増やす。それでも出なければ失敗にする。
  - 規則の2通りは、Rustの単体テストが書き出す(`S3IA_EXPORT_RULE_OUTCOMES=<書き先> cargo test --locked -p dev-workflow-cli --example implement_guard_contract signals_at_tool_points`)。`--write <出力> --rules <書き先>` で固定期待を作る。
- 起こせない失敗: `LD_PRELOAD` の部品で、旧版の `mkdir`・`unlinkat`・`read`・`getdelim` を失敗させて13件を測る。測れない3件は、固定期待に「未測定」と理由を書く(`exec </dev/null` の失敗は比較器の段で直接比べる・checks-only の cmp が中間のファイルを読むときの誤りはRustに地点が無い・旧helperの exec は bash の地点ではない)。
- 照らし(`--check`。値を省くと `expected_old.json`)は、揺れない地点の固定期待の結果と、Rustの結果が今の測定にも出ることを確かめる。固定期待で見ていない結果は `S3I-A 測定: 記録:` の行に出し、失敗にしない(旧版どうしの競り合い。[設計のS3I-A節](design.md#当てた決定と認めた差))。
  - 管理担当の検証の回: 201地点・揺れた4地点・旧版を1206回流して1228秒で合格した(固定期待で見ていない結果を1地点で記録)。
  - 実装担当の回(2026-11-12): 今の照らし方の回は1422秒で合格した(固定期待で見ていない結果を4地点で記録)。前の照らし方(固定期待に無い結果を失敗にする)の2回は、それぞれ別の地点で、6回の固定期待に無かった結果を見て落ちた。
  - 測り直し(`--write`)は、1459秒だった(201地点・揺れた4地点・旧版1206回)。

#### 変異の確かめ(手元だけ)

- `implement_guard_mutations.py` は、`native/ci/implement_guard_fixtures/mutations/` の変異37個(S3I-Aの `a`・`e`・`f`・`m` の4つと、[S3I-B](#s3i-bの比較)の `t-` で始まる8つと、[S3I-C](#s3i-cの比較)の `c-` で始まる9つと、S3I-C2の `r-` で始まる16個)を1つずつ当てたコピーを組む。CIでは流さない。cargo 1.99.1 が要る。
  - S3I-Aの4つは、比較器の狙った群と、旧selftestのRust流しが落ちることを確かめる。
  - `t-` の8つは、takeの比較器の狙った群が落ちることを確かめる。`t-linked`(#580)は、作業用のファイルがリンクに替わっていたら `compare` が変化を無かったことにする変異で、群「途中」が見張る。`t-budget-read` と `t-budget-git` は旧selftestのRust流し、`t-mark` はRustの単体テストも落ちることを確かめる。
  - a: ダイジェストの照合を外す。f: チェックの正規化で任意の1文字を受ける。m: `..` の正規化を外す。e: R4Rの段の検査を外す(親のリンクを辿らない開き方と、段ごとの確かめの両方)。
- 実装担当の回(2026-11-12・572秒)では、4つとも落ちた。比較器の不一致は a 24件・e 29件・f 2件・m 2件、Rust流しの一覧の外の FAIL は 4・5・4・4行だった。管理担当の検証の回も合格した。

#### 未確認の条件

- Macの実機・CIでの比較(範囲 `mac`・`signed`)・最低のOSの版。範囲 `mac` のうち、Macで比べないとしたケースの一部(mode 1700・NULを含む印など)は、Macでの違いを推測で決めた。
- MacのCIの実行機に bash 4.0以上があるか。無ければ、旧版との比較は固定期待の13件だけになる。
- Macで、Pythonで書く記録の8件が固定期待と合うか。旧版の `take` の記録と同じことは、Linuxでだけ確かめた。
- CIのUbuntuの実行機の strace と ptrace の有無、利用者の名前空間を作れるか(作れなければ、その段は未実施と記録される)。
- CIのLinuxの実行機で、詰めたFIFOの段の試しが見分けられるか。2026-11-12のCI(run 43308024054)では、x86_64 と aarch64 の両方で、段が約23分かかって上限に当たった。
  - 時間から、どの件も見分けられなかったと推測される(打ち切りで問題の行は出ていない)。
  - aarch64 は、前の見分け方が syscall の番号を1(x86_64 の write)に決めていたので、見分けられなかったと推測される。
  - x86_64 で見分けられなかった理由は未確認である。新しいカーネルで `wchan` の関数の名前が変わったためという説明は、推測である。
  - aarch64 の見分け方は、単体の自己検査でだけ確かめた。
- 4機種のCIの `implement-guard`・`implement-guard-universal` のジョブの時間。
- 旧版の規則の外の遅い罠が起きる仕組み。

CIの接続は [CI入口の説明](../native/ci/README.md#s3i-aの必須比較と検査専用入口)にある。検査専用入口はCI内の転送だけに含め、配布用の`native-dist.tar`には含めない。

### S3I-Bの比較

#475の `implement-guard.sh` の `take` は、#475の時点では製品CLIへ未登録・未配布の開発用実装だった。D3(#626)で製品に登録して配る(下の「D3の検査」)。
[契約と認めた差](design.md#implement-guardのtakes3i-b)、[部品と入口](../native/README.md#implement-guardのtakes3i-b)を参照する。

- 比較は、Python3.10系・root以外の通常利用者・Cコンパイラ(`cc`)で行う。
- 範囲 `full` は、[S3I-Aの比較](#s3i-aの比較)と同じ基準の環境(Ubuntu 24.04の版)で流す。道具の版が違えば失敗にする。
- `strace`(プロセスの起動を記録する道具)は、`--require-strace` を付けると必須になる。

リポジトリ直下で実行する。出力先はリポジトリ外に置く。

```bash
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && cargo test --locked -p dev-workflow-cli --example implement_guard_contract)
(cd native && cargo build --release --locked -p dev-workflow-cli --example implement_guard_contract --target x86_64-unknown-linux-musl)
python3 -B native/ci/check_implement_guard_take.py --require-strace --fixture "$CARGO_TARGET_DIR/x86_64-unknown-linux-musl/release/examples/implement_guard_contract"
```

- 合格は、`S3I-B: 結果(…)` の行が `問題 0 件` で、終了値が0のときである。
- `--group`・`--case`・`--skip-selftest` は開発用の絞り込みである。終了値は3で、合格に数えない。
- `S3IB_SIMULATE_NO_BASH4=1` は、bash 4.0以上が無いMacの流れをLinuxでまねる。終了値は3で、Macの合格に数えない。

#### 比べるもの(S3I-B)

- 終了値・stdout・stderr・記録の全部のファイル(種類・権限・中身。退避したファイルは時刻と拡張属性も)・所属の印。
- gitとcpの起動の列。順・回数・引数・環境の集合・作業フォルダ・開いているfd・信号の扱い・umaskを見る。
  - 記録するのは、PATHの先頭に置いた観測器(起動を記録してから本物を動かす小さなCのプログラム)である。
  - 旧版だけが起動する `cp -L` は外し、外した数を出す。
- 終わった後の置き場に残ったもの。旧版とRustで同じことを確かめる。終了値が0でなければ、置き場のフォルダのほかに何も残らないことも確かめる。
- 起動の場所の表32件(`launch_sites.json`)。どの起動も表に当たり、範囲 `full` では表の全部が1回は起動されること。

#### 範囲と件数(S3I-B)

- `full`(Linuxの既定): 下の群の全部。
- `mac`(Macの既定): bash 4.0以上があれば、出力の故障・信号・`strace` の確かめなどを除いて旧版と比べる。除いたものは「未実施」の行に理由を出す。
  - bash 4.0以上が無ければ、旧版との比較を未実施と記録する。代わりに、`signed` の3件と、7つの配置でRustの記録のつじつまを確かめる。Mac の標準の `cp`(BSD)での `restore-taskmd` は、旧版の補助と同じく、終了値33・`REASON=runtime-unavailable` で止まり、本文を変えないことを確かめる。
- `signed`: 署名後の実行物の確かめ(引数の誤り・`take`・`taskmd-diff` の3件)。
- 比較器の自己検査(`test_implement_guard_take.py`。77件)は、どの範囲でも始めに流す。旧版と比べた件数には足さない。
- `take` が120秒の期限に当たったときと、比較の途中の確かめで失敗したときは、`take` を止める前に、どこで止まったかの記録を不合格の文に足す(`native/ci/hang_report.py`。#589)。合否と期限は変えない。
  - 記録するのは、止まったプロセスと子孫の一覧・待っている関数・開いているファイル・最後の3回の起動である。起動は、`take` の比較器ではgitとcpを合わせて、`compare` の比較器ではgitとcpを別々に数える。
  - Macは `sample` と `lsof`、Linuxは `/proc` を使う。`sample` が利用者の権限で取れなければ、パスワードを聞かない `sudo -n` で1回だけ取り直す(rootで動く。見るのは、止まったプロセスと子孫だけ)。
  - 記録は、道具1回が15秒、全体が40秒までで打ち切る。集められない項目には、その理由を書く。
- FIFO(名前つきパイプ)の終わりを受け取れずに止まらないことは、`platform` の単体テスト `fifo_reader_always_gets_the_end_when_the_writer_closes` が確かめる(#589)。書き手が閉じる時点をずらして60,000回読む。500回に1回は、FIFOに入りきらない20万バイトを書く。止まると、30秒から60秒で、何回目か・開くのを待ったのか・終わりを待ったのかを出して不合格になる。ほかのテストの子が読み口のコピーを持つと揺れるので、専用の子のプロセスで流す。止まる形はmacOSだけで起きるので、Linuxの合格はこの件の確かめにならない。CIの `build`(Mac 2機種)が流す。

範囲 `full` の群ごとの件数(2027-01-01。`case_lists.json` に固定した件数と、比較器の実測):

| 群 | 旧版と比べた件数 | それ以外で確かめた件数 |
|---|---|---|
| 記録 | 26 | 0 |
| 失敗 | 54 | 0 |
| 設定の出典 | 68 | 0 |
| 子の環境 | 34 | 2 |
| 元のリポジトリ | 4 | 0 |
| 相互読み | 28 | 0 |
| 出力の故障 | 20 | 0 |
| 信号 | 159 | 0 |
| 起動するもの | 0 | 2 |
| 書けない | 67 | 0 |
| 途中 | 506 | 0 |
| 旧selftest | 0 | 1 |
| 合計 | 966 | 5 |

- 設定の出典: 読み取り量の上限の境目を、ちょうど通る量と1バイト多い量で比べる。境目は、変更の無いリポジトリで16地点、HEADが無い・stashがある・衝突が残る・下のリポジトリの配置で10地点である。
- 信号: 代表の2つの配置で、起動の場所ごとの最初の1回を止め、TERM・INT・HUP を送る。S3I-C #476からは、旧版へは、bashが子の終わりを待つ所に落ち着いてから送る(理由は [S3I-Cの比較](#比べるものs3i-c))。
- 失敗のうち、退避の `cp -a` が信号で終わる12件(タスク本文と未追跡のファイルに、信号を6つずつ)は、Macでは流さない。
- 子の環境のうち `LINENO` と一緒に旧版の変数名を渡す11件は、総当たりで違いが出た形の代表である。総当たりは、旧版の338個の名前を1つずつと、全部を一度に渡す339通りで、gitと `cp` へ渡る環境を旧版と並べる。実行ごとに変わる名前は伏せ、`_`(起動した道具のパス)と `NEW_MARK_ID`(新しく作った印の番号。実行ごとに変わる)は除いた。この2つは、比較器の「旧スクリプトの変数と同じ名前を全部渡す」の件で比べる(2026-12-30。`take` は8つの配置、`config-check` と `compare` は6つの配置で流し、違いは0だった)。比較器には入れていない(手元だけ)。
- 相互読み: 旧版とRustの記録を、旧版とRustの後続のコマンドが読めることを確かめる。`compare` は、変化が無い形(`--run-rc` 0)とある形(`--run-rc` 1)の両方で、旧版と同じかを見る(S3I-C2 #579 で2件を足した)。
- 旧selftest: `take` を通る84ケースを、旧版流しとRust流しの2通りで流す。確かめの行は1,061行で、Rustを通った行は1,010行(最低件数も1,010。2027-01-01)である。許すFAILは、固定の一覧の10行(P4の4行・M23の3行・M24の3行)だけである。
- 実装担当の回(2026-12-25・基準の容器)の時間は、984秒(331件とほかの5件で合格)と1,150秒(330件とほかの5件で、問題が1件あり不合格。直した後が984秒の回)だった。どちらも、「失敗」の3件と比較器の中の自己検査を足す前の値である。足した後の管理担当の回(同じ日。ほかの検査と同時に流した)は、334件とほかの5件・問題0で1,160.7秒だった。#580 の後の管理担当の回(2026-12-30。ほかの検査と同時に流した)は、841件とほかの5件・問題0で1,352.4秒だった。後で39件を足す前の値である。

#### 群「途中」(S3I-B)

#580 で足した群(`native/ci/implement_guard_midway.py`)である。決めた回のgitの起動で止めて何かを起こし、旧版とRustを並べる。範囲 `full` だけで流す。

| 起こすこと | サブコマンド | 件 |
|---|---|---|
| gitを信号で終わらせる | `take` 114・`config-check` 36 | 150 |
| 消せない物を置いて、本体へ信号を送る | `take` 12・`config-check` 6 | 18 |
| ファイルを消す・フォルダにする・開けなくする・`/dev/null` へのリンクにする | `take` 118・`config-check` 52・`compare` 32 | 202 |
| メモリに持つ物を替える | `take` 14・`config-check` 15・`compare` 18 | 47 |
| 標準入力へのリンクに替える | `take` 6・`config-check` 6・`compare` 7 | 19 |
| メモリに持つ物を替え、本当の変化も起こす | `take` 4・`config-check` 5・`compare` 22 | 31 |
| 標準入力へのリンクに替え、本当の変化も起こす | `take` 8・`config-check` 8・`compare` 23 | 39 |
| 合計 | `take` 276・`config-check` 128・`compare` 102 | 506 |

- `compare` は、ほかの比較器が比べない4つの形(メモリに持つ物・標準入力へのリンク・取り直した5つのファイル・gitに渡す環境の組)だけを流す。
- どのファイルに件があり、無い物はなぜ無いかは、[設計の表](design.md#後で直した差s3i-b)にある。
- 比べるのは、終了値・stdout・stderr・gitの起動の列・置き場に残った物である。伏せるのは、信号を送ったgitの番号・作業用のフォルダの名前・残った `config-stream-*` の名前の中のプロセス番号・gitに渡す環境を作る補助の一時のフォルダの名前(Rustの `git-env.d` にそろえる)の4つだけ。
- 件の一覧と旧版の結果は、`implement_guard_take_fixtures/midway.json` に固定した。旧版も毎回流して、固定と同じかを照らす。
  - `config-plan-record` をフォルダか開けない物に替える5件だけは、行1515の文の数を固定しない。1回以上出て、ほかの行が出ないことを確かめる。旧版は、設定ファイルのパスをたどるフォルダ1段ごとに1行書くので、数が比較の置き場(`HOME` の下)の深さで変わる。
  - 基準の容器で、`HOME` を2段・7段・8段にして測った(2026-12-30)。gitの8回目の件は60・90・96(48+6×段数)、9回目の件は12・17・18(10+段数)だった。
  - 直した後の「途中」の、その時の450件は、2段(CIの `/home/runner` と同じ。利用者番号も替えた)と8段の両方で合格した。
- KILLは、代表の配置(下のリポジトリとstash)の起動の全部の回で流す(`take` 53回・`config-check` 11回)。ほかの信号は、回ごとに替えて流す。
- Rustがメモリに持つ物の件では、Rustの結果を「何も替えない旧版」と比べる。同じ時点で本当の変化も起こす件では、変化だけを起こした旧版と比べる。Rustの側でも、まだ無いことを確かめてから同じ物を置く(消す・開けなくする件は、無い物なので起こさない)。
- 標準入力へのリンクの件では、旧版は途中で止まるか、8秒の上限まで終わらない。Rustの結果は、同じ所に `/dev/null` へのリンクを置いた旧版と比べる。
- 標準入力へのリンクに替え、同じ時点で本当の変化(設定・追跡中のファイル・下のリポジトリの設定・その中のファイル)も起こす件では、Rustの終了値を固定し、`/dev/null` へのリンクと同じ変化を起こした旧版とも比べる。旧版に標準入力へのリンクを置く回は流さない(変化の無い19件で固定してある)。
  - `compare` の15件は、変化を見つけて31で終わる。`context-0-head` の24件は、変化が無いときと同じ20か33で止まる。
  - 照合が済んだ後の変化は、両版とも対象の外なので入れていない。
- 旧版の文が毎回変わる形は入れていない。gitの出力がパイプのときの空のファイルは、右側がこれから書く保存先なので、替えるのと書くのの順で文が変わる。
- 件の一覧を作り直すには、`implement_guard_midway.measure` を使う(旧版だけを流す)。
- 直す前の実行物(基準 `6c0ce19f`)で流すと、はじめの411件のうち84件(`take` 69・`config-check` 15)が不合格になった。後で足した39件(標準入力へのリンクと本当の変化)は、この流しに入っていない。

#### 旧版の測定の照らし(S3I-B。手元だけ)

比較器で同じ時点を作れない結果は、旧版を測った固定期待と、Rustの単体テストで照らす。CIでは流さない。

```bash
python3 -B native/ci/implement_guard_measure.py --check-take
python3 -B native/ci/implement_guard_measure.py --check-take-signals --rust-test-binary <単体テストの実行物>
```

- `<単体テストの実行物>` は、`cargo test --locked -p dev-workflow-cli --example implement_guard_contract --no-run` が出すパスである。
- `--check-take`: 故障20件・記録8件・上限つきの読み取りの境目12件・設定を調べるためのコピー8件。実装担当の回(2026-12-25)は52秒、管理担当の最後の回は68秒で一致した。
- `--check-take-signals`: 旧版だけが起動する道具の地点の信号228件と、Rustだけの6件(`mkfifo`)。分ける前の234件の回は、旧版を1,404回流して1,274秒(管理担当の最後の回は1,391秒)で一致した。結果が揺れた地点は0件だった。
- 群「書けない」(`native/ci/implement_guard_unwritable.py`): gitの起動の直前に作業用のフォルダを書けなくして、`take`・`config-check`・`compare` を旧版と並べる。`check_implement_guard_take.py` の全範囲(`--scope full`)だけで流す。67地点である(55地点だった2026-12-29の回は、作業機の上の基準の容器で約19秒)。
  - 比べるのは、終了値・標準出力・残る物の名前と種類と権限と中身である(67地点: `take` 36・`config-check` 6・`compare` 25)。その回の `git` まで進まない側があれば不合格にする。
  - そろえるのは、残った `config-stream-<番号>-<pid>` の種類(旧版は普通のファイル、RustはFIFO)と、gitに渡す環境を作る補助の一時のフォルダの名前(Rustの `git-env.d` にそろえる)の2つだけである。前の物は、15地点(`take` 7・`config-check` 4・`compare` 4)で固定した。旧版のファイルの中身は、空か数字だけでなければ不合格にする。
  - ほかの残り方の違いは #596 の前からある。地点ごとに `unwritable.json` で固定した。
  - `compare` の後半の13地点は、S3I-C2 #579 が入った後に測って足した(2026-12-29。その時の `compare` は19地点)。13地点とも、終了値と標準出力は旧版と同じだった。残り方の違いは、前からある5・6地点目と同じ物だけである。
- `mkfifo` の20件は、Rustの単体テストだけで照らす: 旧版は #596 から `mkfifo` を起動しない。Rustは起動し続ける。
  - 内訳は、`take` の信号6件・`config-check` と `compare` の信号12件・道具の失敗2件である。置き場は `native/ci/implement_guard_fixtures/rust_only_mkfifo.json`。
  - 期待の値は、直す前の旧版で測った値。直した旧版には無い地点。
  - 単体テストの件数の下限は、旧版と比べる分(228・843・45)と、Rustだけの分(6・12・2)に分けた。`mkfifo` を分けたときの旧版と比べる分は、228・699・44だった。

#### わざと壊す確かめ(S3I-B。手元だけ)

- `implement_guard_mutations.py` は、Rustのソースを1か所わざと壊したコピーを作り、比較が不合格になることを確かめる。`--only <名前>` で1つずつ流せる。
- `t-` で始まる物は8つである。
  - `take` 用の7つ: `t-unmerged`・`t-limit`・`t-mark`・`t-digest`・`t-index`・`t-budget-read`・`t-budget-git`。2026-12-25の回で、7つとも不合格になった。
  - `compare` 用の1つ: `t-linked`(#580)。2026-12-30の回で、群「途中」が不合格になった。落ちたのは、`config-keys.z` か `module-paths.z` を標準入力へのリンクに替え、本当の変化も起こす12件だけだった。

#### 未確認の条件(S3I-B)

- Macの本体での比較。CIが初めての実行になる。Linuxの模擬(10件・問題0)は、Macの合格に数えない。
- CIのジョブ `implement-guard-take`・`implement-guard-take-universal` の時間。
- 呼出元がPATHを渡さない起動で、Macの `env -u … git` がgitを探す既定の場所。
- #580 で足した物のうち、Macで流していない物:
  - 群「途中」と群「書けない」。Linuxの範囲 `full` だけで流す。
  - `LINENO` と変数名を渡す件。Macの範囲に入れたが、まだ流していない。
  - 上限つきの読み取りの途中で信号を受ける単体テストの2つ。どちらも `/proc/self/task` を使うが、Macには無い。
    - gitを起動した直後の信号: 終了値・出力・残った物は確かめる。残った子の数だけを見ない。
    - gitの終わりを待つ間の信号(`a_signal_while_waiting_for_the_bounded_git_leaves_no_child`): 何も確かめずに終わる。
  - 後始末の失敗の文と、信号の知らせの文の字面。

CIの接続は [CI入口の説明](../native/ci/README.md#s3i-bの必須比較と検査専用入口)にある。

### S3I-Cの比較

#476の `implement-guard.sh` の `config-check` と `compare` の照合、#579(S3I-C2)の `compare` の取り直しと判定は、その時点では製品CLIへ未登録・未配布の開発用実装だった。D3(#626)で製品に登録して配る(下の「D3の検査」)。同じ比較器で、最後まで比べる。
契約と認めた差は、[設計のS3I-C節](design.md#implement-guardのconfig-checkとcompareの照合s3i-c)と [S3I-C2節](design.md#implement-guardのcompareの取り直しと判定s3i-c2)にある。部品と入口は [native/README.md](../native/README.md#implement-guardのcompareの取り直しと判定s3i-c2)を参照する。

- 必要な環境は、[S3I-Bの比較](#s3i-bの比較)と同じである。
- 群「E 使用先の違い」のreftable(Gitが参照を表の形のファイルに保存する形式)の3件は、git 2.45以上で流す。古いgitでは「未実施」と出す。
  - 基準の容器(git 2.43)では未実施になる。2026-12-28に、gitだけを2.56.0に替えた容器でも全件を流した。旧版と比べた組は2906で、未実施0・問題0だった。

リポジトリ直下で実行する。ビルドは [S3I-Bの比較](#s3i-bの比較)のコマンドと同じである。

```bash
python3 -B native/ci/check_implement_guard_compare.py --require-strace --fixture "$CARGO_TARGET_DIR/x86_64-unknown-linux-musl/release/examples/implement_guard_contract"
```

- 合格は、`S3I-C: 結果(…)` の行が `問題 0 件` で、終了値が0のときである。
- `--group`・`--case`・`--skip-self-tests`・`--old-reader` は開発用の絞り込みである。終了値は3で、合格に数えない。

#### 比べるもの(S3I-C)

- 1つの配置で、旧版とRustの `take` を続けて流す。変更を1回だけ当て、2つの記録を旧版とRustの両方で読む(4通り)。
  - 配置をコピーし直さない。コピーするとフォルダの番号が変わり、それだけで `config-changed` になるためである。
- 毎回比べるのは、終了値・stdout・stderr・gitの起動の列(順・回数・引数・環境の集合・作業フォルダ・fd・信号・umask)・記録のバイト・元のリポジトリとHOMEの前後である。
- 旧版が `GIT_SKIPPED=yes` を出した件は、旧版とRustのどちらもgitの起動が0回であることを確かめる。起動の指定を変えていない件は、Linuxでは `strace` で、Rustの `execve` が最初の1回だけであることも見る(2026-12-27の回は282件)。件数は固定で、`config-check` が248組・`compare` が338組である。
- 信号の件では、旧版へは、bashが子の終わりを待つ所に落ち着いてから送る。Rustへは、gitを止めた直後に送る。
  - bash 5.2は、子を待ち始める途中でSIGINTを受けると、まれに止まったままになるか、受けたSIGINTを失う。小さいbashだけの試しで、9,026回のうち5回止まった(2026-12-26)。
  - 送る時点を決めて全部を比べるのは、2026-11-12 06:58の決定の「順序を決めた流し方」である。
- 信号の件は、止める地点(隔離したgitの起動)の数も、旧版とRustの両方で測って固定の数と照らす。
  - `/etc/gitconfig` があると、中身が空でも地点が1つ増える。GitHubのLinuxの機械にはあり、基準の容器には無い。
  - そのため、機械の `/etc/gitconfig` は読ませない。`GIT_CONFIG_SYSTEM` で配置の中のファイルを指し、ファイルがある配置と無い配置の両方を、どの機械でも流す。
  - 2026-12-27に、`/etc/gitconfig` が無い容器とある容器の両方で全件を流し、どちらも問題0だった。
- `compare` は、`RESULT=` を出して終わるまでを比べる。Rustが、消した境界の印の終了値99を返したら不合格にする。
- 群L〜Pの件は、旧版の結果の名前(`RESULT`・変化の分類・`BASE` の値・取り直しの失敗の理由)の期待を必ず持つ。変更が当たらなかった件を、合格にしないためである。
- 取り直しの間の変化は、元のリポジトリへの最初のgitを止めて当てる。読むたびに、同じ実体のまま元へ戻す。
- ステージがある件では、`write-tree` が増やすGitの内部の物の名前が、旧版とRustで同じことも見る。
- 読む量の上限の境目は、置き場のパスの長さと、機械の `/etc/gitconfig` の大きさで動く。上限を4つに分けた件は、置き場のパスを128バイトにそろえ、機械の `/etc/gitconfig` を読ませない。`HOME` が長すぎてそろえられないときは、不合格で止まる。
  - 手元では、CIの機械に似せた置き場(`HOME=/home/runner`)でも全件を流した(2026-12-28。`/etc/gitconfig` が空の形と、`safe.directory` を書いた形。どちらも問題0)。

#### 範囲と件数(S3I-C)

- `full`(Linux): 下の群の全部と、旧selftest・閉じたfd・Macの固定期待の照らし。
- `mac`(Mac): 名前つきの5件(`same`・`config`・`hooks`・`missing`・`malformed`)を、基準の容器で旧版から書き出した固定期待と比べる。Rustの `take` の記録を読む件・NFD(濁点を分けて書く文字の形)の名前の件も流す。
  - Macの標準の `/usr/bin/git` の件は、期待をgitの版で分ける。版は出力に1行出し、読めなければ不合格にする。2.42以上(プラグインが求める下限)なら、`CONFIG=same` などを確かめる。
  - 2.42より古ければ、`git var GIT_CONFIG_SYSTEM` を知らないので、`take` が旧版と同じ文と終了値20で止まることを確かめる。続けて、旧版の案内にある `GIT_CONFIG_NOSYSTEM=1` を付けて、`CONFIG=same` などを確かめる。
  - 2026-12-26のCIのMac 2機種の `/usr/bin/git` は、どちらも2.39.5(Apple Git-154)だった。
  - そのため、Apple版のgitが追加で読むsystem設定の照合は、CIでは確かめていない(未確認)。旧版も、この版では同じ所で止まる。
  - 2.42以上のgitが標準の機械でも古いほうの期待を確かめるため、その1つの失敗だけを足したgitのまねでも流す。
- `signed`: 署名後の実行物の確かめ。名前つきの5件と、Rustの `take` の記録を読む2件である。
- 比較器の自己検査(`test_implement_guard_compare.py`。85件。1件は #600 で足した)は、どの範囲でも始めに流す。

範囲 `full` の群ごとの件数(2027-01-01。git 2.43の基準の容器):

- 旧版と直接比べる20群(A〜F・I・K〜Pと、Hのうち閉じたfdを除く4群)の件数は、`case_lists.json` に固定する。
- 閉じたfd・J・旧selftestの件数は、比較器の中で決めた数と照らす。標準のgitの件は、gitの版で4件か5件になる。

| 群 | 件 | 旧版と比べた組 |
|---|---|---|
| A 同じ | 24 | 96 |
| B 設定の違い | 38 | 152 |
| C 許す違い | 17 | 68 |
| D hooks の違い | 26 | 104 |
| E 使用先の違い | 24 | 96 |
| F 記録の形 | 120 | 480 |
| H 信号 | 48 | 540 |
| H 出力の故障 | 100 | 200 |
| H 子の環境 | 13 | 50 |
| H 起動の状態 | 24 | 96 |
| H 閉じた fd | 48 | 0 |
| I 予算 | 9 | 160 |
| J Mac | 18 | 0 |
| J Mac(古い git のまね) | 5 | 0 |
| J Mac(固定期待) | 16 | 0 |
| J Mac(旧版の固定期待) | 16 | 0 |
| J Mac(標準の git) | 4 | 0 |
| J 旧版(古い git のまね) | 1 | 0 |
| K 計画だけが変わる | 7 | 28 |
| L 判定 | 4 | 72 |
| L 起動するもの | 2 | 0 |
| M 変化 | 118 | 236 |
| N 記録 | 105 | 210 |
| O 予算 | 4 | 88 |
| O 信号で終わる git | 75 | 150 |
| O 取り直しの失敗 | 27 | 78 |
| O 特別なファイル(比較の前提の外) | 14 | 0 |
| O 読めない作業ファイル | 24 | 50 |
| P 名前と表示 | 34 | 68 |
| 境界の印が無い | 2 | 0 |
| 旧 selftest | 71 | 0 |
| 合計 | 1038 | 3022 |

- 旧版と比べた組のほかに、195件を確かめる(旧selftest 71・閉じたfd 48・Macの固定期待とMac用の確かめ 60・比較の前提の外の特別なファイル 14・境界の印が無いことの確かめ 2)。
- 時間は、手元の基準の容器で608秒だった(2026-12-28)。CPUを4個に絞ると約1,195秒だった(2026-12-27。後から足した件を含まない)。

#### 作業用のファイルの差し替えの測定(S3I-C2。手元だけ)

`compare` の途中で、`.work-*` の中のファイルをリンクに差し替え、旧版とRustの結果を比べた(2026-12-28。基準の容器)。この測定そのものは比較器に入れていない。差の出る形は、#580 で群「途中」に入れた([S3I-Bの「途中」](#群途中s3i-b))。

| 測定 | 組 | 比べ | Rustが0か31で、旧版が違う終了値 |
|---|---|---|---|
| 全部の作業用のファイル(HEADが動いた229・追跡中のファイルが変わった210・照合の後に設定が変わった210) | 649 | 2,656 | 96 |
| `include.path` と `includeIf` のあるリポジトリの `config-keys.z` | 90 | 360 | 0 |

- 差し替えの先は、Rustが `/dev/stdin`(1行目では `/proc/self/fd/0` も)、旧版が `/dev/null` である。`--run-rc` は0と1で比べた。
- 1行目の96の中身は、次の2つである。
  - `config-before-<n>`・`config-after-<n>`: 72。Rustはメモリに持つので、差し替えの影響を受けない。
  - `config-keys.z`: 24。比べる相手を誤っていた(2026-12-30に訂正)。どちらの版も最初に標準入力を `/dev/null` へ替えるので、リンクの先は、渡したパイプでなく `/dev/null` だった。中身のあるファイルに替えた旧版(33で止まる)と比べていた。`/dev/null` へのリンクに替えた旧版と比べると、差は無い。
- 2行目は、変化なし・`include` で読まれるファイルの中身・`include` の行の追加・行の削除を、照合の後に起こした。`compare` の前に起こした形は、どちらの版もgitを起動せずに33で止まるので、差し替えが起きず、数に入れない。
  - 差し替えが効いていることは、存在しない先へのリンクで確かめた。どちらの版も33で止まった(gitの1〜13回目の後)。
- 限り:
  - 1行目の時点は、次のgitまでにそのファイルが使われる時点だけにまとめた。
  - 1行目の `selector-*.git` の下の48組は、差し替えが当たらない流しを含む。
  - 比べたのは、終了値と、`RESULT=`・`REASON=`・`CHANGE=` の種類である。`CHANGE=` の行のパスと、同じ種類の行の数は比べていない。
  - 差の出る `config-before-<n>`・`config-after-<n>`・`config-keys.z`・`context-0-head` だけは、行の全体でも比べ直した(192の比べ)。Rustが0か31で終わった144は、`CHANGE=` の行のパスと数も、差し替えが無い旧版と同じだった。残りの48は、Rustが33で止まった。

ほかに、レビューを受け持ったAIが、作業用のファイル・リポジトリ・記録を途中で無作為に壊して、旧版とRustの `compare` を956件比べた(2026-12-28)。リポジトリの変化をRustだけが見落とした形は無かった(下の未確認の6件を除く)。

stderrの文だけではない違いは、次の3つと、上の表の `/dev/stdin` などで旧版が終わらない形だった。3つとも終了値は同じである。

| 形 | 違う所 | 扱いと根拠 |
|---|---|---|
| 10回目のgitの後に、`.git/config` が `/proc/self/status` へのリンクに替わる | `REASON=` の行。旧版は `retake-failed`、Rustは `config-changed`(どちらも33) | 比較の前提の外の[1つ目の形](design.md#認めた差と比較の前提の外s3i-c2)(開いたプロセスで中身が変わるファイル) |
| `context-diff.bin`・`new/2-status.z` が `/proc/self/status` へ、`context-1-stage.z`・記録の `5-stash.txt` が `/proc/uptime` へのリンクに替わる | `CHANGE=` の行の値(確認用の値か、読んだ中身) | 版の差ではない。読むたびに中身が変わるので、旧版どうしの2回でも値が違う |
| `.work-*` に書けなくなる | 消せずに残る中間の物が旧版だけ多い。その `rm` の文も旧版だけに出る | Rustだけが読む中間の物をメモリに持つ決定(2026-11-12 00:35) |

- 2行目は、4つの形を、`--run-rc` 0と1で、旧版2回とRust 1回ずつ測り直した(24回)。違うのは `CHANGE=` の行の値だけだった。終了値・`RESULT=`・`CHANGE=` の行の数と種類とパス・後に残る物・stderrは同じだった。
- 956件の限り:
  - 台本と1件ごとの結果は残っていない。件数は、流したときの合計の行から数えた。
  - 284件は、機械のメモリ不足と時間帯が重なった。
  - `/dev/full` へのリンクに替えた6件は、結果を比べられていない。流し直していないので、未確認である。
    - 4件(記録の `4-meta.txt`、`.work-*` の `new/2-status.z`・`context-diff.bin`・`new/1-diff.bin`)は、旧版もRustも25秒の上限で時間切れになった。
    - メモリ不足の時間帯の2件(記録の `4-meta.txt`・`5-stash.txt`)は、旧版が時間切れになり、Rustは強制終了(-9)になった。強制終了の原因は記録に無い。

#### 旧版の測定の照らし(S3I-C。手元だけ)

```bash
python3 -B native/ci/implement_guard_measure.py --check-compare --rust-test-binary <単体テストの実行物>
```

- 旧版だけが起動する道具の地点の信号843件(281地点に3種類)・道具の失敗45件(ほかに、Rustだけの `mkfifo` の12件・2件がある。S3I-Bの節の説明)・記録の `root` の行の5つの形(10件)・消せない `.work-*`(33件)を測り、固定期待とRustの単体テストの両方で照らす。`mkfifo` を分ける前の711件・46件は、2026-12-28に、信号の3種類と道具の失敗の4つに分けて流し、どれも一致した(合計1,287秒)。
  - 1件(`config-check` が `.gitmodules` を開けないときのsha256の文)は、#580 で足した。2026-12-30に、道具の失敗だけを測り直した(312秒)。前からある44件・33件・10件は、固定期待と同じだった。
  - 分けた後の699件・44件は、2026-12-29に、4.56.1の旧版で測り直した。33件・10件も含めて全部一致し、揺れた地点は0件だった(1,251秒)。同じ日に、S3I-Bの `--check-take`(道具の失敗20件・40秒)と `--check-take-signals`(228件・1,137秒)も一致した。
  - 2027-01-01に、信号の144件(gitに渡す環境を作る補助と、gitを起動する `env` の48地点)を足して測り直した。前からある地点は減っておらず、揺れた地点は0件だった。旧版が起動する補助の中の道具は、地点に数えない。
- 記録のダイジェスト(中身から計算した確認用の値)を作る `sha256sum` は、並行して動く。何回目の起動かが回ごとに変わるので、この地点だけは回数を照らさない。結果とRustの地点は照らす。
- 作業フォルダ(`HOME` の下に作る)の階層が固定期待を測ったときより深いと、`stat` の回数が増えて「地点が違う」になる。S3I-Bの `--check-take-signals` も同じである。2026-12-27に、1階層深い場所で流して不合格になった。

#### わざと壊す確かめ(S3I-C。手元だけ)

- `implement_guard_mutations.py` の `c-` で始まる9つである。hooksの照合を飛ばす・設定の照合を飛ばす・使用先の照合を先に置く・フォルダの番号の違いを許す・中身の違いを許す・途中のリンクを許す・記録に無い下のリポジトリを許す・`.gitmodules` の中身の名前(Gitが中身から計算するOID)の違いを許す・gitを使った印を立てない。2026-12-27の回で、9つとも不合格になった。
- 照合を飛ばす2つは、旧selftestの `compare` だけをRustへ渡した流しでも、一覧の外のFAILが出ることを確かめる。
- S3I-C2の変異は、`r-` で始まる16個である。10個はそれぞれの要素の比較を飛ばす。残りは、タスク本文のパスを渡さない・変化があっても `fallback` にする・退避の確かめを必ず `ok` にする・表示の置き換えを外す・取り直しの後の再照合を外す・衝突の残るリポジトリで早く戻る、である。
  - どれも、比較器の狙った群で、`compare` の読みが旧版と違うことを確かめる。Rustの単体テストだけが落ちる変異は、合格に数えない。
- 2026-12-28に、`implement_guard_mutations.py` の36個を1つずつ流し、36個とも決めた見張りが落ちた。

CIの接続は [CI入口の説明](../native/ci/README.md#s3i-cの必須比較と検査専用入口)にある。

### S3Dの比較

#472の`diff-snapshot.sh`の実装は、#472の時点では製品CLIへ未登録・未配布だった。D3(#626)で製品に登録して配る(下の「D3の検査」)。D2(#542)からは、R4Sの部品が`#[path]`で読み込むYAMLの再帰の上限の部品(`core/src/s3d_profile/parser_budget.rs`と、その中の`legacy_parser.rs`・`legacy_scanner.rs`)が、配る実行物の`loop-state`の中に組み込まれる。製品の`loop-state`はこの部品の入力(`snapshot`)に`None`を渡すので、この部品は動かない。
[契約と承認済みの差](design.md#diff-snapshotの全モードs3d)、[専用部品と入口](../native/README.md#diff-snapshotの全モードs3d)を参照する。
比較は旧`diff-snapshot.sh`・旧`secret-profiles.py`と、今回のソースから作った検査用実行物`diff_snapshot_contract`を同じ物理入力で動かして行う。

必要な道具は次のとおり。1つでも欠けたら、比較の前に失敗する(省略や切替をしない)。
- Python 3.10.11系(3.10以外は拒否)と、同じPythonへの`PyYAML` 6.0.3。root以外の利用者で実行する。
- GNU版の`bash`・`grep`・`sort`・`sha256sum`・`find`・`touch`・`head`。`grep -Eiqz --`と`sort -z`のNUL機能が使えること。
- 実`git-lfs`。スタブは拒否する。Git 2.45以上。
- `strace`(Linuxだけ。機密本文の読取りの監査に使う)。

```bash
python3 -m pip install -r requirements-dev.txt
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && DEV_WORKFLOW_S3D_TYPED_REPORT="$CARGO_TARGET_DIR/s3d-typed.json" \
  cargo test --locked -p dev-workflow-cli --example diff_snapshot_contract -- --nocapture)
(cd native && cargo build --release --locked -p dev-workflow-cli --example diff_snapshot_contract --target x86_64-unknown-linux-musl)
DEV_WORKFLOW_TEST_DIFF_SNAPSHOT_BINARY="$CARGO_TARGET_DIR/x86_64-unknown-linux-musl/release/examples/diff_snapshot_contract" \
DEV_WORKFLOW_S3D_TYPED_REPORT="$CARGO_TARGET_DIR/s3d-typed.json" \
  python3 -B native/ci/check_diff_snapshot.py --parallel --report "$CARGO_TARGET_DIR/s3d-comparison.json"
python3 -B -m unittest discover -s native/ci -p 'test_diff_snapshot.py'
python3 -B -m unittest discover -s native/ci/scripts -p 'test_s3d_ci.py'
```

- 出力先はリポジトリの外に置く。他機種は、その機械のRust対象名へ変える。`DEV_WORKFLOW_TEST_DIFF_SNAPSHOT_BINARY`は検査専用で、未設定・空・不在・実行不能なら失敗にする。配布済みの実行物へ切り替えない。
- `--parallel`は、全部の比較を、6組を同時に流して短くする。CIもこの形で流す。付けなければ、今までどおり全部を順に流す。詳しくは「S3Dの同時実行」の節にある。
- `--only <群>`で1つの群だけを流せる(`vectors`・`selftest`・`read-audit`・`profile`・`parser`・`platform`・`publication`・`output-faults`・`fd`・`raw-env`・`entry-signals`・`review`・`partial`・`launch-table`・`path-reduced`・`fixed-extra`・`launch-cwd`)。作業の途中の確認用であり、全体の合格にはならない。
- 群`launch-cwd`(#593)は、起動元の作業場所の場面37件である。権限の無いフォルダ・消えた作業場所・名前やsymlinkが変わる作業場所から起動して比べる。
  - 終了値は件ごとに固定する。出力・報告・patchに加えて、起動の後の場面のフォルダ全体(`.git`の中を除く)を比べる。
  - 不一致が出ても37件を最後まで流し、不一致の名前を全部出してから不合格にする。流した件と未実施の件を合わせて37件でなければ不合格にする。
  - 使い方の文の3件(`removed-no-pwd-usage`・`-help`・`-missing-value`)は、`sed`とbashの出力の順が決まらない。`job-working-directory`の行の列と、残りの全バイトを別々に比べる。
  - Macは、IntelとApple Siliconの2機種の比較が合格である。
  - Macの期待は、`launch_cwd.py`の`MAC_CODES`(`parent-no-pwd`の終了1。Linuxは0)と`MAC_SAME`(残りの36件)にある。`MAC_NOT_RUN`は空である。どれにも無い件は、Macでは失敗にする。
- 群`output-faults`は、#593の次の13件を含む。
  - `output-removed-*`の4件: 消えた作業場所から起動し、標準エラーを閉じた場合と`/dev/full`の場合を比べる(`PWD`ありの`--precheck`と、`PWD`無しの`--print-exclude-ere`)。
  - `output-mkdir-*`の9件: 出力先の親を作れないときの`mkdir`の理由の文を比べる。最後の親と途中のそれぞれで、通常ファイル・切れたsymlink・自分を指すsymlink・入れないフォルダの中を指すsymlinkを比べる。残りの1件は、通常ファイルの下を指す最後の親を比べる。
  - Macは、IntelとApple Siliconの2機種の比較が合格である。
  - Macでは、`/dev/full`の2件は理由`no-dev-full`の未実施にし、ほかの11件を比べる。
  - `output-removed-precheck-closed`は、Macの期待が終了1である(Linuxは0。`output_faults.py`の`MAC_CODES`)。
- 型report(Rustの型で操作を差し替えた検査の結果のJSON)は、exampleの単体検査が`DEV_WORKFLOW_S3D_TYPED_REPORT`のパスへ作る。比較器はソース入力の値・manifestの値・期待するIDの集合と照らす。古いreportは使えず、`s3d_ci.typed_report`が毎回消してから作る。
- 比較器は、旧自己テストをリポジトリ外へコピーして使う。元のSHA-256と変更ブロックを確かめ、旧自己テストは編集しない。
- bashの動きを変える変数(09:58の決定)を比較の入力に使わないことは、`native/ci/diff_snapshot_fixtures/bash_behavior_vars.json`(bash 5.2.21の`variables.c`の初期化と`sv_*`の代入から作った27件の一覧と、外した名前63件の理由)を比較器が固定する。`closed_env.check`が起動のたびに一覧の変数を止める。
- 起動時の警告(範囲外の`BASH_COMPAT`・整数でないか閉じた番号の`BASH_XTRACEFD`・`SHLVL`・setlocale)は、群`startup-env`が旧版の警告と全バイトで比べる。実行中に値が変わる変数は、群`dynamic-*`が形と時刻の範囲を検査し、`LINENO`は旧版が子の環境を組み直した行に合わせて比べる。
- 比べるものは、終了値・標準出力・標準エラー・Markdown・patchの生バイト・元のindexと設定と入力の無変更・公開状態・子の終了・Rustが起動した子の列である。広い正規化で差を消さない。
- 件数の下限は、旧71観点・旧assertion 926件・固定入力468件(承認済みの設計〈Issue #472本文〉の「専用検査の固定入力」の表19行の下限の合計。引数/モード39・GNU ERE/glob 170・表示byte 72・公開36・開始時の信号状態9・profile取得16の6行が342件で、部分出力17・継承した`GIT_*` 40・子の環境6などの13行を足した数)・型report 218件である。未到達・重複・0件・欠落・skip・時間切れ・誤った実装(変異)の見逃しを合格にしない。
- Linuxでは、`strace`で親と全子のopen・read・mmap・close・子の生成を追い、合成した機密本文への余分な読取りがないことを旧版の呼出しと照合する。Macは操作の到達記録と子の起動記録を別欄で確かめる。Linuxの結果をMacの成功に数えない。

#### `strace`の記録の、2行に分かれた呼出し(#614)

- `strace -f`は、ほかのプロセスの行が挟まると、1つの呼出しを2行に分けて書く(`<unfinished ...>`と`<... resumed>`)。つなぐと、閉じ括弧の前に空白が残る(例: `rename("a", "b" )             = 0`)。
- S3Dの読取り監査(`read_audit.py`)は、この空白を許す。許すのは空白だけで、名前・引数・結果は今までどおり全部読む。
  - 直す前は、`link`と`rename`が分かれると「hardlink/renameを解釈できません」で止まった。
  - `fchdir`が分かれても止まった。`chdir`が分かれると、作業フォルダの変化を読み落としたまま進んだ。今は、`chdir`を読めなければ止まる。
- 読めないときは、その行を失敗の文に出す。引用符のある`read`の行だけは、本文が入っているかもしれないので出さない。監査の`strace`は、`read`の中身を記録しない設定(`raw=read,pread64`)で流すので、機密の本文は出ない。
- 直した所は、ほかに4つある。
  - `check_implement_agent.py`の`execve_env`(`check_review_agent.py`も使う): 道具の起動が分かれると、起動を読めず、正しい動きを不合格にする形だった。
  - `check_implement_guard_take.py`の`exited_126`: 終わりの`exit_group`が分かれると、終了値を読めず、正しい動きを不合格にする形だった。
  - `check_loop_startup.py`の`trace_lines`: 記録を読む所の一部だけが、分かれた行をつないでいた。残りの所では、分かれた呼出しが比較から抜けた。今は、読むときに必ずつなぐ。結果の前の空白の数の違いも、比べる前に落とす。
  - `check_diagnostic_views.py`の`trace_problems`: 除外に当たる名前が結果の側にだけ出る呼出しは、分かれると見つけられなかった。
  - この4つが、これまでの比較で実際に起きたかは未確認である。
- 分かれた行で誤らないので、直さなかった所は次のとおり。
  - 始まりの行と終わりの行を、プロセスの番号で対応づけて読む: `check_implement_guard_take.py`の`direct_children`。
  - 終わりの行だけでも読める: `check_diagnostic_views.py`の`opened`。始まりの行だけを読む: 同じファイルの`temps_in_trace`。
  - `execve`の始まりの行だけを読む: `check_implement_guard.py`・`check_implement_guard_compare.py`・`check_r4e.py`。
  - プロセスごとに別のファイルへ書く(`-ff`): `check_r4g.py`・`write_cuts.py`。
  - `strace`を使えるかの確かめは、1つのプロセスの記録だけを読む: `build.py`・`check_implement_guard.py`・`check_implement_agent.py`・`check_diagnostic_views.py`・`check_r4e.py`。
- 手元の確かめ(2026-12-30。strace 5.16と6.8のそれぞれ): 名前の変更とリンクを、ほかのプロセス3本と同時に流した。分かれた2,250行のうち、直す前は1,800行で止まり、直した後は全部を読めた。
- 直したきっかけは、PR #612のCIで、Linux x86_64の`s3d`の1件(`audit-mutant-hardlink-hash`)が、上の文で止まったことである。
  - CIの`strace`の記録は残っていないので、行が分かれていたことは推測である。
  - 手元で読取り監査を10回流したが、直す前の形でも止まらなかった(2026-12-30。同時に4本。直した後も10回とも合格)。
- テストは、`test_diff_snapshot.py`・`test_implement_agent.py`・`test_implement_guard_take.py`・`test_loop_startup.py`・`test_diagnostic_views.py`にある。直しを1つずつ戻すと、どれもテストが落ちる。

#### 版に依る欄

- 基準は、Ubuntu 24.04の版(bash 5.2.21・coreutils 9.4・findutils 4.9.0・sed 4.9・grep 3.11・glibc 2.39)である。基準の値は`native/ci/diff_snapshot_fixtures/launch_sites.json`の`base_versions`にある。
- 比較器は旧版を動かす道具の版を確かめ、記録する。基準と違う機械では、`cases.json`の`version_fields`に載る欄(Rustが作る道具の文・bash自身の文・`SHLVL`・bashの起動時の警告)だけを、比べずに失敗として記録する。ほかの欄は比べる。
- Linuxの専用比較は基準の版の機械(CIの`ubuntu-24.04`と`ubuntu-24.04-arm`)で流し、未実施も失敗も認めない。
- Macは基準の版を用意できないため、版に依る欄・`strace`が要る欄・`/proc`が要る欄を未実施として記録する。成功に数えない。
- 作業機(基準でない機械)で全体の比較が終了1で終わるのは、版に依る欄だけが失敗するためである。これは基準の版での合格ではない。基準の版の確認は、同じ版の容器かCIで行う。

#### 手元の実測(2026-11-12)

実装担当の記録である。この表の時点(2026-11-12)では、実装commitは作成済みで、PR・CIでの実行は未実施だった。Rust 1.99.1・Git 2.56.0。CIでの結果は「CIでの扱い」にある。

| 環境 | 全体の比較 | 結果 |
|---|---|---|
| 基準の版の容器(静的musl・Python 3.10.11・PyYAML 6.0.3) | 1,068秒 | 終了0 |
| 作業機(Linux x86_64・基準でない) | 974〜1,448秒(負荷で変わる) | 終了1。失敗は版に依る欄の154件だけ |

- 容器の1回目は1,415秒・終了0だった。測定値の定数を直す前である。
- 作業機の1,448秒の回は、高負荷で`review-check-rules-exits`の旧版の一時領域が残って止まった。その群だけを流し直すと合格した。
- 作業機でそろって成功した検査: `cargo fmt --check`・`clippy -D warnings`・`cargo test --locked`(121件)・exampleの単体検査12件・型report 218件・`test_s3d_ci.py` 18件・`test_native_ci.py` 75件・`build.py test` 93件・`check_workflow.py`・`validate.py`・`claude plugin validate`。
- 容器ではCのリンカが無く、`cargo`は未実施である。
- `cargo test --locked`は、`TMPDIR`のパスが長いと既存の`task_digest`のAF_UNIXのパス長で落ちる(S3Dと無関係)。短い`TMPDIR`で流す。
- Python 3.10.11の専用環境では、C0cのfd-inheritanceの1件が環境起因で落ちる(素のHEADでも同じ)。R4Rの`check_r4r.py`は、Python 3.10.12では成功し、3.10.11の専用環境では旧helper側の`select`の境界1件が落ちた(変更と無関係と推定。未確認)。
- Mac実機での比較・Linux arm64・署名後Macでの比較は、手で起動したNativeのrun 45133632158(commit 0ab63ea)で成功した。時間は「CIでの扱い」の表にある。
- 最終SHAの全回帰テストの結果は、PRの本文に書く。

#### S3Dの同時実行(#603)

`--parallel`は、時間と信号を確かめない群を6組に分けて同時に流し、残りの群を1つずつ順に流す。比べる場面は、引数なしの起動と同じである。
組の表は`native/ci/diff_snapshot_fixtures/parts.py`にある。

```mermaid
flowchart LR
  P["親(--parallel)"] --> A["6組を別のプロセスで流す(--part)"]
  A --> M["記録を確かめて合わせる"]
  M --> S["残りの群を順に流す"]
  S --> F["full: 全部の群の結果を照らす"]
```

- 同時に流す側(`PARTS`)は、次の6組である。
  - `profile-1`〜`profile-4`: `profile`の場面を4つに分けた物。4は固定で、CPUの数では変えない。
  - `raw-env`: 群`raw-env`。
  - `small`: 群`vectors`・`read-audit`・`parser`・`platform`・`launch-table`。
- 順番に流す側(`SERIAL`)と理由は、次のとおり。機械が混むと結果が変わりうる群を、ここに置く。

| 群 | 順番に流す理由 |
|---|---|
| `path-reduced` | `review`と`partial`の場面をもう一度流す |
| `selftest` | 子を止める信号と25秒の待ちを含む |
| `publication` | 公開の途中の信号を含む |
| `output-faults`・`fd` | `SIGPIPE`の設定を含む |
| `entry-signals` | 入口で待つ間の信号を含む |
| `review` | 時間切れを含む |
| `partial` | `SIGXFSZ`の設定を含む |
| `launch-cwd` | 起動の間に、作業場所の権限の変更・削除・改名をする |
| `fixed-extra` | 信号と実時間の上限を含み、ほかの群が動かした番号を使う |
| `full` | 全部の群の結果を照らす |

- 同時の数は、使えるCPUの数と4の小さい方である(`job_count`)。
- 記録(JSON)の`parallel`に、CPUの数・同時の数・組ごとの秒が残る。秒は合否に使わない。
- 親は、組ごとに終了値・場面の件数・場面の一覧のsha256・実行物・道具の版を確かめる。1つでも違えば不合格にする。
- 1つの組が落ちても、ほかの組は最後まで流す。落ちた組の出力は、組の名前を付けて出す。
- 記録の`finished_scopes`に、最後まで流れた群の名前を、流れた順に残す。予定した群と過不足か重複があれば、不合格にする。
  - 比較器(`check_finished`)は、予定した群を起動の形で決める。引数なしは全部の群、`--parallel`の親は順番に流す側の群、`--part`はその組の群、`--only`はその1つである。
  - CIの`s3d_ci.check_report`も、順番に流す側の群が1回ずつあることと、6組の記録がそろっていることを確かめる。

固定の件数とsha256を作り直す手順(場面を足したか減らしたとき):
1. 直した場面が入る組を、`--part <組> --report <ファイル>`で流す。環境変数は、全部の比較と同じ物を渡す。
2. 最後に出る`組 <名前>: 場面 <件数> / <sha256> / …`の値を、`parts.py`の`EXPECTED`へ書く。
3. 件数の増減が、足した場面の数と同じかを確かめる。合わないときは、値を書き換えずに理由を調べる。
4. `small`は、LinuxとMacで値が違う。Macには`strace`が無く、`read-audit`の12件が流れないためである。両方の値を直す。
5. `python3 -B -m unittest discover -s native/ci -p 'test_diff_snapshot.py'`と、全部の比較を流す。

上限に当たったときの止め方:
- `s3d_ci.run_limited`が、比較の親へ`SIGTERM`を送り、30秒待つ。終わらなければ`SIGKILL`を送る。どちらでも、その回は不合格である。
- 親は、動いている組と落ちた組の名前と出力を出す。その後に、自分の子孫を全部止めて、終了値143で終わる。
  - 出力を書く時間は、1回につき5秒までである。書けなくても、後始末へ進む。
- 子孫は、`ps`で親子の関係をたどって探す。場面の子が別のプロセスグループにいるためである。自分の子孫でないプロセスには、信号を送らない。
- `ps`が無い機械では、比較を始める前に止まる。
- 止める途中で`ps`を使えなくなったときは、動いている組だけを、プロセスの番号で止める。このときは、組の子が残ることがある。そのことを知らせる文を出す。

時間は、[CIの時間の記録](#ciの時間の記録603)にある。

#### Mac 2機種の実測(2026-12-29〜30・#593)

Mac 2機種とも、S3Dの比較とR4Vの比較は合格である。環境は、2機種ともmacOS 15.8.3・bash 5.3.20である。

- Intel Macで流した物は、確かめ用のcommit `64324125`(S3D)と`2c064ff7`(R4V)である(2026-12-29)。
- Apple Silicon(arm64)で流した物は、確かめ用のcommit `6a115278`である(2026-12-30)。
- `native/`の中身は、3つのcommitと`c7647461`で同じである。

| 機種 | 流した物 | 結果 |
|---|---|---|
| Intel | S3Dの全件(run 52464706238) | ジョブは不合格・比較は合格(比較器の終了値0・4,010秒。起動元の場面37件を含む) |
| Intel | R4Vの`--part`なしの全件(run 52479189867) | 5,633件・`R4V: 合格`・終了0・4,352秒 |
| Apple Silicon | S3Dの全件(run 52671941242) | ジョブも比較も合格(比較は2,248秒。起動元の場面37件を含む) |
| Apple Silicon | R4Vの`--part`なしの全件(run 52678641171) | 5,633件・`R4V: 合格`・終了0・2,282秒 |

- Intel MacのS3Dのジョブで落ちたのは、Linux専用の自己検査1件(`test_diff_snapshot.py`の`test_sync_descriptors_avoid_the_legacy_fixed_numbers_even_with_only_0_to_2_open`。`/proc/self/fd`を読む)である。
  - この検査は、確かめ用の台本が余分に流した物で、CIのMacでは流れない。#593では変えていない。
- Apple SiliconのS3Dの比較は、成功225件・追加1,167件・旧assertion 926件・起動元の場面37件である。CIの記録の検査(`s3d_ci.check_report`)も通った。
- S3Dの比較の未実施は、2機種とも198件である。理由の件数も同じで、版(`version`)155件・`strace` 22件・大文字と小文字を区別しない置き場(`case-insensitive-store`)10件・`no-dev-full` 6件・日本語の環境(`japanese-environment`)3件・`proc` 2件である。
- 実行ファイルのsha256は、次のとおりである。
  - Intel(S3Dのrunの記録の値)
    - S3D(`diff_snapshot_contract`): `74bfdc27eddffb9a09a5b67d9762bb3a98960505dcec994ccfde90654f4f2e1a`
    - R4V(`review_guard_contract`): `d528ac2289bb6cb086ec984fb97aa82c719f8dc0e89bd12c58794caddd20bff8`
  - Apple Silicon
    - S3D(`diff_snapshot_contract`): `5645ed1026ea92918173891e33c0402b02a36fe61e962ea4f19a1ef5d7a72ffd`
    - R4V(`review_guard_contract`): `4565df48902f38298f962d515f7ba2cff920fd74978dee15acb90d5fcf1c7967`
- MacとLinuxで旧版の動きが違う件は、次のとおりである。どれもRust版は旧版と同じ結果である。新しく認めた差は0件である。Apple Siliconも、Intelと同じ期待で合格した。
  - `parent-no-pwd`: 親の権限が0で`PWD`が無いと、Macでは`getcwd`が失敗し、両版とも601行で終了1になる(Linuxは0)。残りの36件は、Linuxと同じ終了値である。
  - `output-removed-precheck-closed`: Macの`git init`が`core.ignorecase`を設定に書く。両版とも、閉じた標準エラーへ注意の行を書けず、終了1になる(Linuxは0)。
  - R4Vの`B-launch-unreadable-*`の4件: 文だけの差が無くなり、ふつうの比べになった。`-cwd`と`-parent`は、Macの旧版が終了2で止まる期待だけを残す。Macだけの期待は、7件から5件になった。

#### CIでの扱い

出典は2026-11-12 12:59の決定である。比較は既存の`build`と`verify-universal`へ入れず、新しい必須ジョブで流す。

- `build`は、`diff_snapshot_contract`を作り、検査物の転送とMac結合に含める。`make_dist.py`の配布一覧と`native-dist.tar`には入れない。
  - exampleの単体検査(12件)は、Linux 2機種の`quality`だけで流す(#603の前は`build`)。Macの`quality`ではbrewを入れない。
  - S3Dを足したときは、`build`と`verify-universal`の上限を変えなかった。そのときは120分・60分だった。
- `s3d`は`build`の後に、4機種で流す。2回のビルドが同じことを`cmp`で確かめてから、1回目のビルドで全体の比較を行う(#516。前は各ビルド2回それぞれで比べていた)。上限は270分である(2回の時の値のまま)。
  - 各機種で、GNU道具(Macはbrew。Intel Macは[`mac-tools`の成果物](#intel-mac-の比較の道具の準備569))と実`git-lfs`(Linuxは`strace`も)を用意し、型reportを作る。
- `s3d-universal`は`combine`の後に、Mac 2機種で流す。署名後の一致したexampleを実際のMacで比較する。上限は150分である。
- `distribution`は、`s3d`・`s3d-universal`の成功も待つ(#603)。S3Dのexampleは、配布物(`native-dist.tar`)に入らない。
  - #603の前は、最長270分の比較を待たないように、`needs`に入れていなかった。
  - 必須であることは、マージの条件でも担う。マージの条件には、PRの先頭のSHAの、打ち切られていないrunの最新のattempt(やり直しの回)だけを数える。そのattemptで`native-result`が`success`であることが要る(#630。前は全ジョブの成功。[今の条件](../native/ci/README.md#必須の印-native-result))。失敗したジョブだけをやり直したattemptも数える。
- 比較1回の上限は、Linuxが60分、Macが120分である(`native/ci/s3d_ci.py`の`COMPARISON_LIMITS`)。
  - ジョブの上限は4機種で共通である。Macの比較1回の上限×回数に、準備の30分を足した値である(#516 で `s3d` の比較は1回になったが、上限は2回の時の値のまま)。`s3d`は2×120+30=270分、`s3d-universal`は1×120+30=150分である。
  - 根拠の1つ目は、Issue #472の設計である。時間の上限は、新旧の専用比較の実測の後に決める。既存の必須の比較を減らして時間内に収めない。
  - 根拠の2つ目は、手で起動したNativeのrun 45118443441(commit 6a43412)である。Mac x86_64の`s3d`で、比較の1回目が当時の上限60分(3,600秒)を超えて止まった。
  - 120分にした後のrun 45133632158では、比較1回の最長はLinuxが1,261秒(Linux arm64)、Macが3,901秒(Mac x86_64)だった。上限は、それぞれの約2.9倍と約1.85倍である。Macは2倍に届かない。
- `native.yml`のジョブの定義は15個で、matrixを展開した実行は41件である(2026-11-23に、mainを取り込んだ後の`native.yml`を数えた)。
  - 内訳は、`policy`1・`build`4・`combine`1・`verify-universal`2・`distribution`1・`r4d1`4・`r4u`4・`r4e`4・`r4e-universal`2・`implement-guard`4・`implement-guard-universal`2・`r4g`4・`r4g-universal`2・`s3d`4・`s3d-universal`2である。
- `check_workflow.py`は、`native.yml`のS3Dのジョブを次のとおり確かめる。S3Dのジョブの`needs`は、`check_mac_tools`が確かめる(#569)。
  - `REQUIRED_NATIVE_JOBS`で、`s3d`・`s3d-universal`のジョブの欠落を拒否する。
  - `check_s3d_jobs`で、比較のジョブが1つずつあること・matrixの機種(`s3d`は4機種、`s3d-universal`はMac 2機種)・コマンドの形・Linuxの比較が基準の版の機械(Ubuntu 24.04)で流れることを確かめる。
  - 上限(270分・150分)と、比較の前のPython 3.10.11も確かめる。
- `test_s3d_ci.py`の`S3DWorkflowTests`は、`native.yml`の`needs`と機種を確かめる。見るのは、`mac_scope_form.py`で戻した「全部の形」である(`s3d`は`build`と`mac-tools`、`s3d-universal`は`combine`と`mac-tools`)。
  - 実物の`native.yml`では、#630から、Linuxの`s3d`は`build`だけを待つ。Macの分の`s3d-mac`が、`build`と`mac-tools`を待つ。
  - ジョブ・工程・機種を抜く変異と、コマンドの形・ジョブの重複・上限・Python・Linuxの機械を変える変異を、`check_workflow.py`が拒否することも確かめる。
- 配布一覧へのexampleの混入は、`test_s3d_ci.py`の`S3DCiTests`(`test_example_is_transferred_and_never_distributed`)が拒否する。
- `test_native_ci.py`の`S3DConnectionTests`は1件である。exampleの単体検査をLinuxの`quality()`だけで流し、道具を入れないことを確かめる。
- 接続を抜く変異21件をすべて検出したのは、2026-11-12の手元の記録である(`test_s3d_ci.py` 18件・`test_native_ci.py` 75件の時点)。今のテストでは数え直していない。
- CIでの実測は、手で起動したNativeのrun 45133632158(commit 0ab63ea)の値である。6件とも成功した。
  - PRがmainと衝突していて、PR用のCIが流れなかった。そのため、`workflow_dispatch`(手で起動する入口)で起動した。

| ジョブ | 機種 | 時間 | 上限 | 余裕 |
|---|---|---|---|---|
| `s3d` | Linux x86_64 | 26.4分 | 270分 | 243.6分 |
| `s3d` | Linux arm64 | 43.0分 | 270分 | 227.0分 |
| `s3d` | Mac arm64 | 80.1分 | 270分 | 189.9分 |
| `s3d` | Mac x86_64 | 132.4分 | 270分 | 137.6分 |
| `s3d-universal` | Mac arm64 | 44.7分 | 150分 | 105.3分 |
| `s3d-universal` | Mac x86_64 | 65.0分 | 150分 | 85.0分 |

### 残り5本の解析補助の比較(R4A)

#471の5本は、製品CLIへ未登録・未配布の開発用実装である。
[契約と認めた差](design.md#残り5本の解析補助r4a)、[APIと入口](../native/README.md#残り5本の解析補助r4a)を参照する。
旧版との比較は、通常の `cargo test --locked` には入っていない。次の手順で別に流す。

必要な環境:
- 比較用の旧Pythonは、本家のCPython 3.10.11である。`argparse.py` など5本の標準ライブラリのSHA-256を、比較器が照合する。
  - 標準ライブラリの中身が本家3.10.11と違うPython(配布元の修正が入ったUbuntuの3.10.12など)では、導入先のフレームを含むcaseが失敗する。
  - CIは `actions/setup-python` の3.10.11を使う。
- root以外の通常利用者で流す。Cコンパイラ(`cc`)が要る。無ければ、比較器は省略せずに失敗する。
- 比較器は、自分を動かしたPython(`sys.executable`)で旧版を動かす。そのため、比較器を本家3.10.11のPythonで起動する。
  - 環境変数 `R4A_REST_PYTHON` は、比較器は読まない。旧版は、どこでも `sys.executable` で動かす。
  - `test_r4a_rest.py` だけが読む。手元の絶対パスが固定期待に入っていないかの検査で、探す文字列に、その Python の導入先のフォルダを足すためである。
  - CIの `build.py` は、`setup-python` のPythonで比較器を起動する。
- 出力先は、リポジトリの外に置く。

リポジトリ直下で流す。次はLinux x86_64の例である。`<本家3.10.11のPython>` は、その実行ファイルの絶対パスである。

```bash
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && cargo test --locked -p dev-workflow-cli --example r4a_rest_contract)
(cd native && cargo test --locked -p dev-workflow-platform --example r4a_rest_platform)
(cd native && cargo build --release --locked -p dev-workflow-cli --example r4a_rest_contract --target x86_64-unknown-linux-musl)
<本家3.10.11のPython> -B native/ci/check_r4a_rest.py --strict-pending \
  --fixture "$CARGO_TARGET_DIR/x86_64-unknown-linux-musl/release/examples/r4a_rest_contract"
```

- 比較器は、比較の前に自己検査(`native/ci/test_r4a_rest.py`)を流す。
  - 自己検査が落ちても、本体の比較は流す。終了コードは1のままで、最後の行(`結果: 自己検査が失敗した。…`)で必ず知らせる。目的は、1回の実行で、自己検査と比較の両方の結果を得ることである。
  - 自己検査を流さない条件は、次の3つである。
    - `--no-selftest` を付けたとき。
    - `--list-cases` か `--write-required` を付けたとき。
    - 環境変数 `R4A_REST_IN_SELFTEST` があるとき。この変数は、自己検査の中の子の比較器だけが使う。正式の検査では設定しない。
- `--fixture` の省略・不在・実行不能を拒否する。配布済みの実行物やPATHへ切り替えない。
- `--only <補助>` は作業の途中の部分比較である。全件合格とは言わない。正式の検査とCIでは使わない。
- 比較器と子は、使い捨ての一時フォルダの中で動く。リポジトリには何も残さない。

件数(2026-11-23。疑似端末の読み切りを目印にした後の作業機の実測。Linux x86_64):
- 必須case: 2034件。`native/ci/r4a_rest_fixtures/required_cases.json` が正本で、実行した集合と完全に一致しなければ失敗にする。
- 補助ごとの内訳は、`resolve-task-store` 719・`loop-child-output` 415・`candidate-keys` 384・`loop-task-text` 306・`host-argv` 210である。
- 固定の一覧は、次の3つである。
  - `requires_linux`: 86件(`resolve-task-store` 54・`candidate-keys` 12・`loop-child-output` 9・`loop-task-text` 8・`host-argv` 3)。
  - `requires_shim`: 247件(`resolve-task-store` 135・`loop-child-output` 42・`candidate-keys` 30・`loop-task-text` 23・`host-argv` 17)。
  - `requires_raw_name`: 2件(`candidate-keys` 1・`loop-task-text` 1)。
- 比較の結果は、2034/2034の合格。接続待ち0・未実施0・捕捉不能10(標準出力などがディレクトリのとき。空の観測に読み替えず、見える出力と終了値だけを比べた)。
- 境界の組: 21組。21組のすべてで、旧版の出力が境界で変わることを確かめた。
- 比較器の自己検査: 117件(2026-11-25 の #513 で2件、2026-11-26 の #522 で1件足した)。
- Rustの単体検査: `cargo test --locked` の全体が117件。platformの `r4a_rest` の7件を含む。cliの48件は、`--example r4a_rest_contract` を付けたときだけ流れる。
- 実測時間(2026-11-23。自己検査114件の時点の作業機): 自己検査が約45秒、比較が約95秒だった(作業機の負荷でばらつく。以前の比較は約100〜123秒)。自己検査は、絞り込み(`--case`)の前は約1319秒(93件)だった。

比べ方:
- 旧版・Rust・固定期待の3つを使う。旧版の診断に出る実行環境のパスは、構造(Tracebackのフレームの行)で解析して固定名にする。
- 入力のファイルは、比べる前後で変わっていないことを確かめる(種類・mode・大きさ・時刻・内容)。
- 文字コードの設定ありの旧版は、記録した固定期待(`charset_expectations.json`)と照らす。起動時に閉じたfdは、旧版と別の固定期待(`closed_fd_expectations.json`)で照らす。
- 起動失敗の診断は、`Current thread` の行だけ位置と形式を検査し、ほかは全文を比べる。対象外のcaseには広げない。
- SIGINTは、標準入力のread・FIFOのopen・満杯のpipeへのwriteの途中と、受け継いだ `SIG_IGN` の場合を比べる。

境界の組(前・等値・後):
- 整数の桁・JSONの深さ・permlogの1 MiBと10000行と明細100件・切り詰めの上限など、21組を比べる。
- 規則は2つである。
  - `accept`(受け付けの境界): 前と等値の出力が同じで、等値と後の出力が違う。ちょうど「等値と後の間」で変わることを求める。
  - `cap`(切り詰め): 前 < 等値 = 後の長さである。後は上限で切られる。
- 出力に入力の量がそのまま出る組は、境界に関わる部分だけで判定する。`line=` の行の数と、`reference-error=` の有無である。
- 規則に当たらない組は、境界を見分けられない入力を作った比較器の誤りとして、失敗にする。
- `--only` の無い全件の比較では、確かめた組の数が定義した組の数と同じことを求める。
- 入力の桁数・ファイルの大きさ・行数・件数・入れ子の深さ・文字数は、比較器の中で `assert` で確かめる。

待ちの確かめ(信号のcase):
- Linuxでは、子が待ちの状態に入ってから信号を送る。`/proc/<pid>/syscall` の番号と引数で確かめる(x86_64とaarch64)。
  - 標準入力のreadはfd 0のread、満杯のpipeはfd 1のwrite、FIFOのopenはopen系の呼び出しである。
  - FIFOは、状態(`/proc/<pid>/stat`)が `S` であることも求める。`/proc/<pid>/wchan` が読めるときは、wchanの名前とも照らす。
  - `syscall` が読めない機械は、wchanの名前だけで確かめる。
- 時間切れのときは、見えた値(wchan・syscall・stat・cmdline・machine・kernel)を失敗の文に出す。
- Linux以外には確かめる手段が無い。この種のcaseは、Linux以外では未実施にする(`requires_linux`)。

子のプロセスの回収:
- 比較器が起動するすべての子(旧版・Rust・自己検査の中の子の比較器)は、新しいプロセスグループで起動して記録する。
- 時間切れと例外では、グループへSIGTERMを送り、少し待ってからSIGKILLで止める。時間の上限つきで出力を読み切る。
  - 親が終わったのに、グループに残った子が出力のpipeを持ち続けるときは、その子を止めて、失敗として記録する。
- すべての子の環境に、走りごとの印 `R4A_REST_RUN` を入れる。
  - 自己検査の中の子の比較器は、親の印にコンマで自分の印を足す。親は、どの子孫も自分の印で見つけられる。
  - 別のsessionに切り離された子も、印で見つけて止める。Linuxは `/proc/<pid>/environ`、Macは `ps -E` で探す。
  - 実行物のパスと「親がinit」には頼らない。印の無い同じ実行物や、引数にパスを持つだけのプロセスは止めない。
- 比較器の終わりに、記録したグループと印を持つプロセスが残っていないことを確かめる。残っていれば、止めてから、終了コード1の失敗にする。最後の行は `結果: 子のプロセスが残っていた(N 件)…` である。
- 外からSIGTERMを受けたときは、記録したグループへSIGTERM、少し待ってからSIGKILLを送り、印による掃除と作業フォルダ(`r4a-rest-scratch-*`・`r4a-rest-compare-*`)の削除をしてから終わる。
- Linuxでは、比較器が先に死んだ(外からSIGKILLされた)ときに、子もSIGKILLで死ぬ(`PR_SET_PDEATHSIG`)。Macには無い。
- 空と確かめたグループは、記録から外す。PermissionErrorのグループは、自分の子と見なさない。
- 自己検査で、次を確かめる。時間切れ・例外・SIGTERMで何も残らないこと。切り離された子が、印で止まること。PDEATHSIGを外した形(自己検査の中だけの環境変数 `R4A_REST_NO_PDEATHSIG`)でも、SIGTERMの経路で何も残らないこと。

自己検査の絞り込み(`--case`):
- 比較器に、検査専用の絞り込み `--case <ID>`(繰り返せる)がある。指定したcaseだけを比べる。
- `--only` と同じ部分比較で、全件合格とは言わない。未知のIDは、終了コード1の失敗にする。CIの `build.py` は、この引数を渡さない。
- 端から端までの自己検査(子の比較器を起動する所)は、確かめたいcaseだけを流す。確かめる振る舞いは弱めていない。
- `--case` の走りでは、必須の集合の一致と未実施の固定の一覧は、指定したcaseだけで照らす。
- 境界の組の数・拒まれた名前の集合・故障の上限の位置は、`--case` の走りでは確かめない(部分比較のため)。全件の比較だけで確かめる。CIの正式の比較は `--case` を使わないので、これらを全件で確かめる。
- 絞った自己検査が選ぶcaseは、`requires_linux` と `requires_raw_name` に当たらないことを、自己検査が確かめる。意図して当てる3件(`candidate/collect-raw-name`・`task/non-utf8-path`・`fault/store-trace-budget-60`)は、固定の許可の一覧にある。
- localeの7件(`charset/locale-ja_JP.eucJP/` で始まるID)は、確かめの外にする(IDの前方一致)。Macでも、Rustと設定なしの旧版の比較は流れるためである。
- Macの条件をLinuxでまねる検査(`OsConditionMimicry`)は、Linuxだけで流す。本物のMacでの確かめは、本体の比較が担う。

差込みと診断:
- 故障の差込みは、Linuxが `LD_PRELOAD`、Macが `cc -dynamiclib` と `DYLD_INSERT_LIBRARIES` である。旧版に効くことを、OSごとの固定の期待にしている(Linux・Macとも「効く」)。`cc` が無い・ビルドの失敗・効きの期待違いは、どのOSでも失敗である。
- 差込みは、診断用に、見た呼び出しの要点を記録する(環境変数 `R4A_CALLS`)。write(fd 0・1・2・その他の回数とバイト数)・read・open・closeの回数である。
- 故障のcaseが失敗したときは、この記録を失敗の文に付ける。故障なしの旧版と故障ありの旧版の分である。
- Tracebackの数が違うときは、標準エラーの先頭300バイトも出す。

OSごとの固定の未実施(Mac):
- 未実施は、成功に数えない。件数を出す。固定の一覧のとおりなら、`結果: 未完(…)` で終了コード0にする。一覧と違えば、失敗(終了コード1)にする。
- `requires_linux`(86件): `/dev/full` を使うcaseと、待ちの状態を `/proc` で確かめる信号のcase。
- `requires_raw_name`(2件): UTF-8でないファイル名のファイルに頼るcase(`candidate/collect-raw-name`・`task/non-utf8-path`)。
  - macOS(APFS)は、このファイル名を `EILSEQ` で拒む。
  - 拒まれる名前の集合は、OSごとに固定している。実際に拒まれた集合が違えば失敗にする。Linuxでは1つも拒まれない。
  - `store` を使うほかのcaseは、この名前を使わず、全OSで比べる。
- locale(7件、caseのIDで固定): `charset/locale-ja_JP.eucJP/*` の旧版の固定期待の照らしだけを、未実施にする。記録した機械と、localeの有無が違うときである。
  - Rustと、設定なしの旧版の比較は、未実施にせず必ず流す。
  - 未実施の理由に、旧版の出力の要点(終了値・バイト数・SHA-256の先頭16桁・先頭48バイト)を出す。後でMacの固定期待を記録するためである。

自己検査の補足:
- 起動時に閉じたfdの判定は、`/proc` を使わない。
- Macの条件(`EILSEQ` と、localeがあること)を、Linuxでまねる環境変数が2つある(`R4A_REST_SIMULATE_EILSEQ`・`R4A_REST_SIMULATE_LOCALE`)。
  - 自己検査の中(`R4A_REST_IN_SELFTEST` がある)でだけ受け付ける。それ以外で設定されていたら、終了コード1で失敗にする。正式の検査では設定しない。
  - Linuxでまねた全件の比較は、終了コード0・`結果: 未完`・未実施9件(locale 7件と `requires_raw_name` 2件)だった(2026-11-12)。一覧と同じ件数である。

OSごとの期待(Macの旧版の出力を根拠にする。commit ab0b9ab の push 用 CI、[Native run 43250661920](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/43250661920)):
- 故障のcase 3件(`fault/candidate-check-budget-40`・`…-short-fail-20`・`…-budget-0`)のTracebackの期待は、OSごとにする。
  - Linuxは、標準出力のbufferが小さく、書込みの途中でOSErrorになる。Tracebackは1つである。
  - Macの旧版の標準エラーは、`Exception ignored in: <_io.TextIOWrapper name='<stdout>' …>` と `OSError: [Errno 28] No space left on device` の2行だけだった。Tracebackは無い。
  - 差込みの記録では、故障なしの旧版は、fd 1へ1回で9065バイトを書いた。Macの旧版は、標準出力を終了時のflushでまとめて書いたと見られる。標準出力のbufferがLinuxより大きいためと推測する(未確認)。
  - 無バッファ(`PYTHONUNBUFFERED`)のcaseは、Macも同じTracebackである。
  - Rustのbufferの大きさの決め方は、旧版と同じである(コードで確かめた)。`st_blksize` が1より大きければそれ、でなければ8192である。Rustと旧版の比較は、OSごとの期待のもとで必ず流す。
- `child/legacy/permlog: symlink` の固定期待のerrnoの番号は、OSごとにする。ELOOPは、Linuxが40、Macが62である。旧テストの表は変えない。Macでは、比較器が固定期待の文の番号を62に置き換え、旧版とRustの両方の結果を、そのまま、置き換えた期待と照らす。
- この2つは、commit e74acea で直した。直した後のMacの結果は未確認である(次のCIで確かめる)。

CIで確かめた事実(commit ab0b9ab の push 用 CI、[Native run 43250661920](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/43250661920)。必須 case 2034 件・自己検査 80 件の時点。子の回収の仕組みの前):
- Linux x86_64(Ubuntu 24.04)・Linux arm64: `r4a-rest` は成功した。
  - `strerror` の表は、旧版の `os.strerror` と一致した(ログの `strerror の表: 比較機の旧版の文と一致`)。Linux arm64も一致した。
  - 差込みは旧版に効いた。比較は2回とも2034/2034で、2回のビルドの両方が合格した。
  - Linux x86_64: 自己検査 80件が1055.9秒、比較が117.1秒と116.7秒。ジョブは約22分である。
  - Linux arm64: 自己検査 80件が1026.5秒、比較が98.2秒と99.7秒。ジョブは約21分である。
- Mac x86_64・Mac arm64: 本体の比較が初めて流れた。ジョブは失敗した。
  - `strerror` の表は、旧版の `os.strerror` と一致した(Apple Libc `Libc-1725.40.4` の表)。差込み(`DYLD_INSERT_LIBRARIES`)は、旧版に効いた。
  - 比べたcaseは1935/2034である。未実施は95件で、固定の一覧のとおりだった(`requires_linux` 86・`requires_raw_name` 2・localeの7)。
  - 不一致は4件で、どれも旧版の固定期待の照らしだった。上の「OSごとの期待」の2つである(故障のcase 3件とELOOPのerrno 1件)。
  - Mac x86_64: 自己検査 80件が1286.1秒、比較1回目が298.8秒。2回目の比較の前に落ちた。
  - Mac arm64: 自己検査 80件が850.1秒、比較1回目が140.2秒。
- Mac 2機種の自己検査は、3件が落ちた。Linuxで Macをまねる検査(`OsConditionMimicry`)が、本物のMacで落ちた。Linuxだけで流すようにした。
- Mac 2機種で、終わりに `r4a_rest_contract` が各12個残った(`Terminate orphan process`)。
  - 同じことが、commit 33d51ec の push 用 CI([Native run 43202903830](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/43202903830))でも起きた。どちらも、子の回収の仕組みの前の版である。
  - 確かめた事実: commit 33d51ec のCIのMacでは、本体の比較が流れず、自己検査だけが流れた。その中で、各12個が残った。
  - ab0b9ab でも、Mac 2機種で各12個だった。残ったpidの範囲は、次のとおりである。
    - commit 33d51ec: Mac x86_64が10661〜14602、Mac arm64が7489〜13422。
    - commit ab0b9ab: Mac x86_64が9640〜15088、Mac arm64が7867〜14664。
  - ab0b9ab では、自己検査と本体の比較の両方が流れた。本体の比較でも残ったかは未確認である(pidの範囲は、自己検査と比較に分けてログに出ない)。
  - 自己検査が起動した子の比較器や偽の実行物が、時間切れや失敗で止められたとき、その下のRustが残った経路と推測する(未確認)。
  - 上の「子のプロセスの回収」の仕組みが、この経路を止める。次のCIで、残りが0個になるかを確かめる。
- Linux x86_64のcommit 33d51ec の CI は、待ちの確かめの時間切れで18件が落ちた(`/proc` の `wchan` の名前に頼った確かめ。`syscall` に変えた直しの前)。ab0b9ab では、2機種とも合格した。

CIで確かめた事実(commit e74acea の push 用 CI、[Native run 43296607476](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/43296607476)。必須 case 2034 件・自己検査 105 件の時点):

| ジョブ | 結果 | 自己検査 | 比較 | 残った子 | 時間 |
|---|---|---|---|---|---|
| `r4a-rest` Linux x86_64 | 成功 | 105件 38.0秒 | 2034/2034 92.5秒・93.4秒(合格) | 0 | 約4分 |
| `r4a-rest` Linux arm64 | 成功 | 105件 43.6秒 | 2034/2034 136.2秒・140.9秒(合格) | 0 | 約6分 |
| `r4a-rest` Mac x86_64 | 成功 | 105件 67.9秒 | 1939/2034・未実施95件 343.8秒・240.9秒(`結果: 未完`・終了コード0) | 0 | 約12分 |
| `r4a-rest` Mac arm64 | 失敗 | 105件 43.5秒 | 1回目 1939/2034 208.3秒(未完)・2回目 1938/2034 396.7秒・不一致1件 | 0 | 約12分 |
| `r4a-rest-universal` Mac x86_64 | 失敗 | 105件 70.6秒 | 1938/2034 370.9秒・不一致1件 | 0 | 約8分 |
| `r4a-rest-universal` Mac arm64 | 取り消し | - | - | - | 機械が割り当たらなかった |

- Mac x86_64の未実施95件は、固定の一覧のとおり(`requires_linux` 86・`requires_raw_name` 2・localeの7)だった。終了コード0の `結果: 未完(…)` で終わった。
- 残った子は、どのログにも無かった(commit 33d51ec と ab0b9ab では、Macで各12個残った)。
- `strerror` の表は4機種で一致し、差込みは効いた。
- Macの自己検査105件は、2機種で「OK (skipped=7)」で合格した。skipした7件は、Linuxだけで意味のある検査である。Macで初めて流れた、`ps -E` で印を探す検査と `pgrep` を使う検査も、通った。
- 不一致の2件は、Rustと旧版の差ではなく、比較器の不安定さだった。次の2つの直しを入れた。
  - 疑似端末の読み残し: Mac arm64の2回目で、`pty/host-error-stderr-tty-60` の新の標準エラーが空だった(同じ機械の1回目は合格)。親が、子の起動の直後に、端末の口(slave)を閉じていたためと推測する。Macでは、子が終わって最後のslaveが閉じると、masterの読み残しが消えることがある、と推測する(確かめていない)。親は、子が終わってmasterを読み切るまで、slaveを開けておくようにした。読み切りの判定は、時間に頼らない。子が終わった後に、親が持つslaveへ一意の目印(改行を含まない)を書き、masterから目印が出るまで読む。目印は結果から外す。期限までに出なければ失敗にする。旧版とRustの両方に同じ形である。
  - 時間切れ(子1つの上限): universal の Mac x86_64で、`child/legacy/origin-json: reason-huge`(旧版が5 MBのJSONを標準入力で読む)が、子1つの上限15秒に当たった。当時は、遅い機械のためと考えて、上限を60秒にした。commit 63e111a のCIと手元の確かめで、入力の渡し方の不具合が見つかった(後の「入力の渡し方の直し」を参照)。e74acea の15秒の時間切れも、同じ原因と推測する(未確認。同じ渡し方の誤りが、e74acea の比較器にもあった)。上限60秒は、そのまま残す。比較全体の上限(900秒)は変えない。失敗の文に、かかった秒数を出す。
- 疑似端末の直しの後の結果は、commit 63e111a のCIで確かめた(下の結果を参照)。

commit 63e111a の push 用 CI([Native run 45097810895](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/45097810895))の結果:
- `build` 4機種・`combine`・`r4a-rest` 4機種(Linux 2・Mac 2)・`r4a-rest-universal` の Mac arm64 は、成功した。Mac arm64で前に落ちた疑似端末のcaseも通った。
- `r4a-rest-universal` の Mac x86_64 は、1件が落ちた。自己検査111件は合格した(105.1秒)。比べたcaseは1938/2034、未実施95件、402.9秒だった。
  - 不一致: `child/legacy/origin-json: reason-huge: 時間切れ(60秒。かかった秒数 60.3)`(旧版の側)。手元で同じ5 MBの入力を旧版へ直接渡すと、0.04秒で終わった。遅さではない。
  - 原因は、比較器の入力の渡し方だった。`communicate_group` が、入力を `communicate` の1回目の0.2秒の呼出しだけで渡し、2回目からは入力なしで呼んでいた。CPython 3.10.11 の `subprocess` は、最初の0.2秒で書き切れなかった残りを、2回目から送らず、標準入力も閉じない。旧版は読み続けて止まり、上限で時間切れになった。
  - e74acea のCIの「15秒の時間切れ」も、同じ原因と推測する(未確認)。

入力の渡し方の直し:
- 入力は、`communicate` の再呼出しに頼らず、書き込み専用のthreadが、最後まで書いて標準入力を閉じる。出力の読み取りは、これまでどおり `communicate` が行う。
- 時間切れ・走りの印での掃除・残った子の扱いは、変えていない。
- 自己検査で、8 MBの入力を、読み始める前に0.5秒眠る子へ渡して、最後まで届くことを確かめる。修正前の形が同じ子で止まることも確かめる(検査の足場の確認)。

未確認(CI の結果を見てから書く):
- 入力の渡し方を直した後の、`r4a-rest` 4機種と `r4a-rest-universal` 2機種の結果。
- `r4a-rest-universal` の Mac x86_64 で、`child/legacy/origin-json: reason-huge` が通るか。
- 必須 case 2034 件・自己検査 117 件での、各機種の自己検査と比較の時間。

自己検査の、印で子を探す確かめの揺れ(#513):
- 自己検査 `test_a_marked_process_in_another_session_is_found_and_stopped` が、CI の Linux arm64 で1回落ちた(PR #512 の run 45307421246 の attempt 1・job 138194586040)。
  - 落ちたのは最初の確かめ(`self.assertIn(child.pid, found)`)で、失敗の文は `AssertionError: 2637 not found in []`。印を持つプロセスが1つも見つからなかった。
  - 落ちたジョブだけを流し直した attempt 2 では合格した。
- 原因(手元で仕組みを確かめた。CI の回がこれによるかは推測):
  - 直す前のテストは、子(`sleep 300`)を `Popen` で起こした直後に、`marked_processes` で印を探していた。
  - Linux では、`Popen` が戻った時点で、子の新しいプログラムの環境の領域がまだ無いことがある。そのときの `/proc/<pid>/environ` は空で、印が見えない。
  - 設計の時の手元の実測(x86_64・カーネル 6.8・Python 3.10.12): `Popen` の直後に `environ` を1回読むと、3000回中2860回が空だった。
  - テストと同じ走査(`/proc` の全部。約400個)では、500回とも見つかった。走査の速い機械をまねて、`/proc` の一覧を子だけに差し替えると、500回中446回で見つからなかった(設計の時の実測。CI と同じ形)。
  - #511(回収の途中の状態 `X`)と同じ種類で、こちらはプロセスの始まりの側である。#511 の直しは当てはまらない。
- 直し(`native/ci/test_r4a_rest.py` だけ。比較器の本体 `check_r4a_rest.py` は変えていない):
  - 印を受け継ぐ子を起こす `start_marked_child` を足した。子は、自分のプログラムを始めた後に、標準出力へ合図の1行を出す。テストは、合図を受けてから探す。
  - 合図の待ちの上限30秒は、合図が来ないときに止まらないための安全の上限である。待ち時間を延ばして隠す直しではない。合図が来なければ、子の調べを付けて落とす。
  - 子の調べを1行にする `process_snapshot` を足した。Linux は `/proc/<pid>/stat` の状態・`environ` の長さ・印の有無・コマンドの先頭、Mac は `ps` の状態とコマンド・`ps -E` での印の有無を出す。
  - 見つからなかったときは、走査の直前と直後の子の調べと、もう1回の走査の結果を、失敗の文に出す。次に落ちたときに、読み込みの途中か・子が先に終わったか・`marked_processes` の誤りかを見分けるためである。
- テストを2件足した(114件から116件)。
  - わざと入れる誤り(変異)で確かめた: `start_marked_child` を、合図を待たずに `Popen` の直後に子を返す形にすると、`test_a_started_marked_child_already_shows_the_mark` が FAIL になる。
  - 走査の速い機械をまねた手元の確かめ(直した後の確かめの回。本家 CPython 3.10.11・500回ずつ): 直す前の起こし方は208回見つからず、`start_marked_child` の後に探すと0回だった。
  - 直す前の起こし方で見つからない回数は、回ごとにばらつく(設計の時は446回、この回は208回)。
  - 直した後、手元で `test_a_marked_process_in_another_session_is_found_and_stopped` を20回流して20回合格した(直す前も手元ではふつう落ちない。通常の経路を壊さないことの確かめ)。

疑似端末の読み切りで、目印の書き込みが止まりうる順番(#522・2026-11-26 の記録):
- CI で落ちた記録ではなく、#519(R4U の疑似端末の読み切りの直し)の設計レビューで見つけた恐れである。CI でこの形で止まった記録は見ていない(未確認)。
- 直す前の `read_terminal_until_marker` は、`select` が「読むもの無し」で戻った後に、子が終わったかを見て(`process.poll()`)、終わっていれば子の側の端(slave)へ終わりの目印を書いていた。
  - その間に子が最後の出力を書いて終わると、目印を書く時点で、子の出力が端末に残っている。端末の空きが足りないと `os.write` が止まり、読むのは同じスレッドだけなので戻らない(期限の確かめはループの先頭にだけある)。
- 作業機(Linux x86_64・カーネル 6.8・Python 3.10.12)での確かめ:
  - `select` を差し替えて、最初の呼び出しで子の出力をまねた N バイトを書き、偽の子を「終わった」にする順番を起こした。N が 9・4,096・8,192・10,000〜10,450 バイトのどれでも、直す前の関数は、目印を書く時点で端末に読み残しがあった。直した形では読み残しは無かった。
  - 1 つのプロセスで何回も試した回のうち、N = 12,000 バイトの 1 回で、直す前の関数の目印の書き込みが止まった(5 秒たっても戻らない)。新しいプロセスで同じ N を試すと、子の出力をまねた書き込み自体が端末に入りきらず、止まる場面を毎回は作れなかった。止まるかは、端末の中の溜め方で変わると推測する。
  - #519 の設計レビューの記録では、R4U 用に同じ順番で作った読み方は、出力が 17,978〜17,982 バイトのときに止まった。
- 直し(`native/ci/check_r4a_rest.py`): 子の終わりを `select` の前に読み(`finished`)、`select` が空で `finished` が真のときだけ目印を書く(#519 の R4U と同じ形)。終わりを見た後に始めた `select` が空なら、端末に読み残しは無い。期限・`select` の 0.02 秒・失敗の扱い・比べる中身は変えていない。
- テストを1件足した(116件から117件)。`test_output_written_after_an_empty_wait_is_read_before_the_marker` は、`select`・`os.write`・`os.read`(1 回に 4 バイト)を差し替えて順番を決め、目印を書く時点で読み残しが無いことを確かめる。
  - 直す前の比較器では、`AssertionError: [True] != [False]` で落ちる。
  - わざと入れる誤り(変異)で確かめた: 終わりを `select` の後に読む・読んだ回でも目印を書く・読み残しを確かめずに先に書く、の 3 つのどれでも、足したテストが落ちる(Issue #522 の完了条件 2)。
- その後(#532): `read_terminal_until_marker` の読み切りの中身は、共通の補助 `scripts/support_proc.py` の `read_until_marker` へ移した。順番・待ち(0.02 秒)・全体の期限・失敗の文は変えていない。目印を書けないときは、今までと同じ errno の `OSError` を投げる(「プロセスの扱いの補助(support_proc.py)」)。

CIの必須ジョブ(2つ)は、[CI入口の説明](../native/ci/README.md#r4a残り5本の必須比較と検査用実行物)と[4 種類の CI と成果物](#4-種類の-ci-と成果物)にある。
- 専用exampleはCI内の転送物に含め、配布用の `native-dist.tar` には含めない。
- 既存のtask-digest・R4B・R4R・保存先解決の比較は、この変更でも通る(2026-11-12。task-digestは `cargo test` の中、保存先解決は714件)。

### R4Cの比較

#478の候補の採用と改名(旧`adopt-candidate.py`)は、製品CLIへ未登録・未配布の開発用実装である。
[契約と承認済みの差](design.md#候補の採用と改名r4c)、[APIと入口](../native/README.md#候補の採用と改名r4c)を参照する。
比較は、旧`adopt-candidate.py`と、今回のソースから作った検査用実行物`adopt_candidate_contract`を、同じ種類の使い捨て入力で動かして行う。
旧版・Rust・固定期待の3つを使う。両側が同じ誤値でも、固定期待と違えば失敗にする。

必要な環境は次のとおり。欠けたときに止まる単位は、2つに分かれる(省略や切替をしない)。

比較の前に、全体を失敗にするもの:
- 比較器のPythonは3.10系で、root以外の利用者であること。
- 比較用の旧Pythonは、本家のCPython 3.10.11であること(`verify_old_python`)。
  - 版と、標準ライブラリ3ファイル(`argparse.py`・`pathlib.py`・`re.py`)のSHA-256を、本家の値と照らす。
  - 中身が本家と違うPython(配布元の修正が入ったUbuntuの3.10.12など)は、診断の比較をせず、全体を失敗にする。
- 旧Pythonの`os.strerror`が、基準のerrnoの表(Linux 131件・Mac 12件)と同じこと(`verify_errno_baseline`)。
- `--fixture`と`--diff-snapshot-fixture`が、絶対パスで実行できること。2つは別の実行物であること。

ケースごとに、失敗か未実施にするもの:
- 旧版の事前検査が起動する`bash`は4.0以上で、`grep`・`find`・`mktemp`・`sort`はGNU版であること。基準の版の容器(Ubuntu 24.04)で流す。満たさないとき、Linuxは失敗、Macは名前と理由を付けて未実施にする。
- 道具の版が基準の版(Ubuntu 24.04の版)と同じであること(版に依るケースだけ)。違うとき、Linuxは失敗、Macは未実施にする。
- Linuxでは、`/proc`を隠す利用者の名前空間(`unshare -rm`)を作れること。`--require-userns`が無ければ、作れないとき未実施にする。付けて`/proc`を隠す組を作れないときは、E19b・E20bを未実施にせず失敗にする。
- `diff_snapshot_contract`(S3Dの検査用実行物)は、同じ成果物から作ったものを渡す。子のモードの基準に使う。

一時フォルダの祖先にGitが無いこと(`check_no_git_ancestor`)は、`TMPDIR`の場所の確かめである。止まり方は2段になる。
- 比較器が最初に流す自己検査(`test_adopt_candidate.py`)の`test_git_ancestor_of_the_scratch_folder_is_refused`が、`setUp`が`TMPDIR`の下に作った自分の一時フォルダで、この関数を呼ぶ。祖先に`.git`があると、この自己検査が失敗する。
  - `main()`の最初の`run_suite`が、`ADOPT: 不合格: 未実行・失敗・省略したケースがある`と終了コード1で止まる。
  - `verify_old_python`も、本体の比較も流れない。比較の前に全体を失敗にするものと同じ扱いになる。
- 本体の各ケースも、一時フォルダを作るとき(`Side.__init__`と、自分で作る各群)に、同じ関数で確かめる。
- 対処は、`TMPDIR`をGitの外へ指定することである。

```bash
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && cargo test --locked -p dev-workflow-cli --example adopt_candidate_contract -- \
  --skip diff_snapshot:: --skip candidate_keys:: --skip r4a_rest_support:: \
  --skip resolve_task_dir_definition:: --skip task_digest_definition::)
(cd native && cargo build --release --locked -p dev-workflow-cli \
  --example adopt_candidate_contract --example diff_snapshot_contract --target x86_64-unknown-linux-musl)
<本家3.10.11のPython> -B native/ci/check_adopt_candidate.py \
  --fixture "$CARGO_TARGET_DIR/x86_64-unknown-linux-musl/release/examples/adopt_candidate_contract" \
  --diff-snapshot-fixture "$CARGO_TARGET_DIR/x86_64-unknown-linux-musl/release/examples/diff_snapshot_contract" \
  --old-python <本家3.10.11のPythonの絶対パス>
```

- 上の手元の手順には`--require-userns`を付けない。付けるのはCIのLinuxだけである(CIの`r4c`が、Linuxの機種で付ける)。手元のLinuxで付けるときは、`unshare -rm`を使えるようにしてから流す。

- 出力先はリポジトリの外に置く。他機種は、その機械のRust対象名へ変える。
- 比較器の引数は次のとおり。
  - `--fixture`(必須): `adopt_candidate_contract`の絶対パス。未指定・不在・実行不能なら失敗にする。配布済みの実行物やPATHへ切り替えない。
  - `--diff-snapshot-fixture`(必須): 同じ成果物の`diff_snapshot_contract`の絶対パス。
  - `--old-python`: 旧版を動かすPython。省略すると、比較器を動かしたPythonを使う。
  - `--require-userns`: Linuxで`/proc`を隠す組を作れないときに、未実施にせず失敗にする。CIのLinuxだけが付ける。手元とMacでは付けず、名前と理由を付けて未実施にする。
  - `--evidence`: 機種で変わる旧版の診断の生出力を、`ADOPT-EVIDENCE`の行で出す。CIは付ける。固定期待は、この証拠を見てから確定する。
- 比較器は、比較の前に自己検査(`native/ci/test_adopt_candidate.py`。74件。2026-12-30に`loadTestsFromModule`で数えた)を流す。落ちたら本体の比較へ進まない。
- 旧テストの27メソッドは、`OLD_TEST_MAP`の観点の表へ1回ずつ載せる。載っていないメソッドは失敗にする。
- 旧版は変えず、旧テスト(`scripts/test_adopt_candidate.py`・`scripts/test_safe_git_callers.py`)も変えない。

件数(E25を足した後の、基準の版の容器の値。2026-12-30・#616。本家CPython 3.10.11・muslのrelease・`--require-userns`あり。終了値0):

| 区分 | 件数 |
|---|---|
| 旧版の固定期待との照合 | 440件一致 |
| 基準(S3Dの実行物)の照合 | 16件一致 |
| Rustの固定期待との一致 | 461件 |
| 承認済みの差の個別期待(通常の一致件数とは別) | 旧版117件・Rust45件が一致 |
| 依存部品の未接続で不通過 | 0件 |
| 未実施(機械で作れない入力。`NOT_RUN`) | 1件(容器に`en_US.UTF-8`が無い) |
| Rustの側のそれ以外の不一致 | 0件 |

- 承認済みの差の件数は、比較器の`TALLY`の`approved_old`・`approved_native`の値である。内訳は次のとおり。
  - 旧版117件: E24が36ケース×3回(閉じたままの旧版・`/dev/null`にした旧版・何も閉じない旧版)の108件と、E21の`bash-missing` 1件と、E23の3件。
  - Rust45件: E24が36ケース(閉じたままのRust)と、E21の`bash-missing` 1件と、E23の3件。
  - どちらも、E25の2件と、基準の版だけで流れるE21の版に依る3ケースが加わる。
  - E25を足す前の作業機の値は、旧版411件・基準16件・Rust432件・承認済みの差 旧版112件/Rust40件だった(2026-11-24。`383bbdc`)。旧版とRustは、E25の28件のほかに1件ずつ増えた。作業機では失敗する、版に依るE20cの分である。
  - 文字コード・localeの承認済みの差(E14)は、この件数に入らない。最後の行の`承認済みの差 N 件`に入る。`en_US.UTF-8`・`ja_JP.UTF-8`のうち入っていないlocaleごとに、1ケース(最大2ケース)が未実施になる。UTF-8でない名前のファイルを作れない機械(Macで拒まれる見込み)では、その場合もlocaleごとに未実施になり、実際のerrnoを理由に付ける。Linuxでは作れないと失敗にする。
- Macで未実施になる入力が1つ増える: 注入のE06「PATHを消す」(`E06-no-path-uses-the-default-search`)。既定の探索パスの`bash`が4.0未満(Macの`/bin/bash`は3.2)などで、旧版が事前検査の停止(終了2・停止の文)になったときだけ、旧版の側を未実施に数える。Rustの側は固定期待と照らす。Linuxでは失敗のまま。
- 固定の未実施(`UNIMPLEMENTED`)は5項目で、機械で作れない入力の未実施(`NOT_RUN`)とは別である。理由は次のとおり。
  - 短読(`read`が要求より短く返す): 普通のファイルのreadは短く返さない。読取りの塊の境目は、platformの単体テストで固定する。
  - openの後の親ディレクトリ自身の差替え: 注入を、rootの直下の1成分だけに限る決定のため、rootの外を書き換える差替えは作れない。
  - 標準エラーの書き込みが失敗した後に、空きが戻って呼出履歴が出る場合: 旧版は失敗した例外の呼出履歴を標準エラーへ書き直す。Rustは呼出履歴の中身ではなく、溜めに残ることだけを模す。書けないままの場合(上限・満杯・閉じたpipe)は旧版と一致を確かめた。待たずに書くpipeの`EAGAIN`や、空きが戻る`ENOSPC`は、作れる入力が無い。
  - Macでの子の受け継いだfd: `/proc`が無く、fdの数の直接検査はLinuxだけである。信号の状態は、platformの単体テストがMacでも検査する。
  - UTF-8でないlocale(例: `ja_JP.eucJP`)での引数とパスの解釈: 作業機に該当のlocaleが無い。入っている機種でだけ実行できる。
- 機種で変わる診断の固定期待は、CIの証拠(`--evidence`)を管理担当が確かめるまで「仮の期待」である。次のケースが、仮の期待に入る(比較器の`PROVISIONAL_RUN`に足す所で確かめた)。
  - E01b: 起動の失敗と環境変数の13ケース(`PYTHONOPTIMIZE=1`・`2`を含む)。
  - E13a: helpと引数の誤りの出力の故障。`/dev/full`がある機械で20ケース。
  - E14: 文字コードの4ケース(未知のcodec・文字コードでないcodec・`ascii`のhelp・`latin-1`のhelp)。
  - E13c: 本物の端末の標準出力(help)。
  - 仮の期待と固定の未実施が必ず入るので、最後の行は`合格`ではなく`検査は通過(ただし…合格とは出さない)`になる。終了値は0である。
  - 仮の期待は38件である(2026-12-30・基準の版の容器)。
- 観点A05(`candidate_keys_normal_and_skip_attack`)は、比較器の検査が無い。候補解析は、E04とE04bで旧版と比べる。
- 旧テストの観点は、27メソッドの全部と追加の群(E01〜E25)に対応づける。比較器の自己検査(`test_adopt_candidate.py`)と、全回帰テストに入る`scripts/test_native_adopt_candidate.py`が、観点の表・引数の固定期待・errnoの表・固定のJSON表の一致を確かめる。

時間: 作業機で比較1回あたり約228秒である(E24を足した後。足す前は約215秒。作業機の負荷でばらつく)。E25を足した後は、基準の版の容器(CPU 4)で228秒だった。CIの時間は、下の「CIでの扱い」に書いた。

基準の版でない機械での結果:
- 版に依るケースは、基準(Ubuntu 24.04の版)と違う機械で、設計どおり失敗する(Macでは未実施にする)。対象は、E20c(旧`bash`の起動の警告の中継)と、E21のうち版に依る3ケース(旧`diff-snapshot.sh`が無い・読めない、GNUの道具がPATHに無い)である。
- 作業機(Ubuntu 22.04・bash 5.1.16)では、この4ケースが失敗した。基準の版の容器(Ubuntu 24.04)では通った。
- 事前検査が成功するだけのケースなど、版に依る欄の無いケースは、旧版の前提をそろえたどの機械でも比べる。
- 作業機で全体の比較が終了1で終わるのは、この4ケースが失敗するためである。基準の版での合格ではない。基準の版の確認は、同じ版の容器かCIで行う。

CIでの扱い(出典は2026-11-12 12:59の決定。ジョブの形と実行物は[CI入口の説明](../native/ci/README.md#r4cの必須比較と検査用実行物)にもある):
- 比較は`build`と`verify-universal`へ入れず、必須ジョブ`r4c`と`r4c-universal`で流す。
  - `r4c`は`build`の後に、4機種で、各ビルド2回の`adopt_candidate_contract`を比べる。Linuxでは`--require-userns`を付ける。
  - `r4c-universal`は`combine`の後に、Mac 2機種で、署名後の一致した実行物を比べる。
  - 上限は、`r4c`が35分、`r4c-universal`が60分である。`build.py`の`prepare_r4c`(`r4c`・`r4c-universal`が比較の前に呼ぶ)が、S3Dの`s3d`と同じ道具の準備(Macはbrewのbash・GNUの道具・git-lfs。Intel Macのbash・GNUの道具は[`mac-tools`の成果物](#intel-mac-の比較の道具の準備569))をする。Linuxでは、`/proc`を隠す組をAppArmorの制限から外す。
- 上限は、30分から60分へ上げた。
  - 2026-12-25に、PR #552のCI(Nativeのrun 51659784503)で、macos-x86_64の`r4c`が30分の上限で時間切れになった。
  - この回は、道具の準備だけで約22分かかった。
  - 理由は、HomebrewにIntel Mac向けのビルド済みが無く、readline・bash・coreutils・openssl@4などをソースから組み立てたためである。
  - 2026-11-30のmainのrun 46405935880では、同じ準備は約7秒で、ジョブ全体は15分だった。
  - 60分での実測(Nativeのrun 51951514854)は、macos-x86_64の`r4c`が42.9分、macos-x86_64の`r4c-universal`が28.2分だった。
  - #569で道具の準備を1回にまとめ、`r4c`は35分に下げた。`r4c-universal`は、まとめた後の時間を測っていないので60分のままである。
- `distribution`は、`r4c`・`r4c-universal`の成功も待つ(#603)。例の実行物は配布物に入らない。必須であることは、マージの条件でも担う。
- `build`には、exampleのビルドと単体検査だけを足した。単体検査は、#603 の後は`quality`が流す。Macの`quality`でも流れる。
  - 単体検査は、取り込んだS3DとR4Aの部品の検査を外す。外す名前は5つ(`build.py`の`ADOPT_IMPORTED_SKIPS`)。
  - `diff_snapshot::`: S3Dの部品。単体検査は、Linuxはジョブ`quality`の`quality()`(`s3d_ci.unit_test`)、Macは`s3d`ジョブの型検査に残す。
  - `candidate_keys::`・`r4a_rest_support::`・`resolve_task_dir_definition::`・`task_digest_definition::`: R4Aの部品。単体検査は、ジョブ`quality`の`quality()`のR4Aのexample`r4a_rest_contract`の検査に残す。
  - `--skip`は名前の一部に一致したものを外す。そのため、R4Cの検査の名前に、この5つを含めない。
  - S3DとR4Aの部品を取り込んだことによる、exampleのビルドと`build`の時間の増加は、未測定である。PRのCIで機種ごとに記録する。
- `native.yml`のジョブの定義は19個で、matrixを展開した実行は53件である(2026-11-24に、`r4a-rest`・`r4a-rest-universal`・`r4c`・`r4c-universal`を含めて数えた)。
- `check_workflow.py`は、`r4c`・`r4c-universal`のジョブの欠落・機種・`needs`・上限・比較の前のPythonの手順の順を確かめる。
- `test_native_ci.py`の`AdoptConnectionTests`は、exampleの単体検査の`--skip`の5つ・2つのジョブの比較の呼び出し・workflowの形・exampleが配布一覧に入らないこと(`test_example_is_built_but_never_distributed`)を確かめる。

自己検査の補足:
- 起動の失敗の診断では、`Current thread`の行だけ位置と形式を検査し、ほかは全文を比べる。
- 事前検査の子の引数・環境・cwd・stdinは、旧版は`PATH`の先頭に置いた`bash`の観測用の包み(記録した後、`exec`で本物に置き換わる)で記録する。Rustは自分自身を子にするので包みを挟めない。引数・cwd・stdinは単体テストで確かめ、環境の値の集合とcwdは、子が起動する`git`の観測用の包みで旧版と比べる。
- `argv[0]`が`diff-snapshot.sh`と完全に一致するときだけ入る子のモードは、同じ入力の`diff_snapshot_contract`と、出力と終了値が同じことを確かめる(E19。SIGINTを無視して起動したケース・途中のSIGINT・ファイルの大きさの上限のケースを含む)。
- 順序を決めないSIGINT(E17)は、旧版・Rustを各20回流し、結果の種類(終了値・残った名前・標準出力の有無・標準エラーの最後の行)を記録する。Rustの種類が、基準の集合(順序を決めた旧版の種類と固定の3種類)と旧版の標本の種類の和に収まることを求める。順序を決めたケースは全部を比べる。
- E24(起動時に閉じた標準のfd)は、閉じたfdを`/dev/null`にして流した旧版の結果をRustの期待にする(承認済みの差の個別期待。経路・期待の作り方・階層の偶奇の規則は[設計](design.md#r4cに限る承認済みの差)の8)。旧版の個別期待と一緒に、承認済みの差の区分で数える。追跡済みの経路は、rootの階層の偶数と奇数の両方で流す。基準の版の容器ではE24の36ケースが通った。
- E25(読めない親・作業場所。#616)は、28場面で旧版とRustを同じ固定期待と照らす。比べるのは、終了値・標準出力・標準エラー・残るファイル(作業場所を含む)・Gitのindexである。
  - 場面は、親・root・途中のフォルダ・候補・`.git`の権限を変えた形(使う値は0・0111・0311・0444・0555のうちの一部)と、作業場所とその親の権限を変えた形・作業場所の消失と、`PATH`の先頭の読めないフォルダである。候補の追跡の有無と、引数の絶対・相対も組み合わせる。
  - このほかに、作業場所の親に通る権限が無い場所からの、本体の相対の起動を2ケース流す。[設計](design.md#r4cに限る承認済みの差)の10の個別期待で、承認済みの差に数える。
    - Rustの期待は、LinuxとMacで同じである。旧版の期待は、OSで分ける。
    - Macの旧版は、終了1・空の標準出力・Tracebackの`import argparse`の行・最後の例外の種類(`PermissionError`)で固定する。行番号と標準ライブラリの場所は、Pythonの版で変わるので固定しない。
  - 機械で変わる文は、期待を先に決めてから比べる。書けないフォルダの中の改名は、Linuxでは`renameat2`の文、Macでは`link`の文になる。`git mv`の失敗の文は、gitの版で2通りあるので、その機械の`git mv`を直接流して選ぶ。
  - Macの2機種(macOS 15.8.3。Apple SiliconとIntel)で、28場面と、承認済みの差の2ケースが、旧版・Rustとも合格した(2026-12-30。[run 52719187181](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/52719187181))。
    - 旧版の最後の行は、2機種とも`PermissionError: [Errno 13] Permission denied`だった。
    - rootかその親に読む権限が無い、相対パスの引数の2場面(`cwd-root-parent-111-relative`・`cwd-root-111-relative`)の文も、Linuxと同じだった。
    - R4Cの比較の全件も、5本目の束の版で、Mac 2機種で流した(2026-12-31)。不一致は0件だった(Intel 471秒・Apple 305秒)。承認済みの差46件・仮の期待29件・未実施38件が残るので、比較器は「合格」と出さずに、終了0で終わる。CPUごとの実行ファイルで流した。Mac共通の実行ファイル(`r4c-universal`)も、PR #625のCI([run 52846096397](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/52846096397))で、2機種とも同じ結果だった。
      - Intelは[run 52806619424](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/52806619424)の試行2、Apple Siliconは[run 52836192267](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/52836192267)の試行2である。
  - 変異は6件を手元で流し、全部をE25が落とした(2026-12-30)。フォルダを`O_PATH`で開く・作業場所を先に開く・作業場所のパスを先に求める・停止の文から名前を落とす・errnoを変える・`PATH`の探索を権限の失敗で打ち切る、の6件である。
  - 場面を選ぶ前に、基準の版の容器(Ubuntu 24.04)で408件を測った(2026-12-30)。親・root・途中のフォルダの権限7種(0・0111・0311・0444・0555・0644・0711)の組と、候補・`.git`・作業場所の組を合わせた378件に、違いは無かった。このうち108件は、`..`を含む相対パスのために、権限に届く前に両方とも止まる(66件は`親への参照を含むパスは使えない`、42件は`is not in the subpath`)。`..`の無い相対パスは、作業場所をrootに置いた形で測った。残りの30件は、`PATH`の15件が一致し、本体の相対の起動の15件のうち6件だけが違った。違った6件の形が、上の2ケースである。

### S2Eの比較

#470のenvironment-guardの設定とスクリプトの比較(無人ループを始めたときと今で、設定とスクリプトが同じかを比べる検査)の9コマンドと内部reader(旧`environment-guard.py`)は、#470の時点では製品CLIへ未登録・未配布の開発用実装だった。D2(#542)で9コマンドを製品に登録して配った(内部readerは製品から使わない。下の「D2の検査」)。
[契約と承認済みの差](design.md#environment-guardの設定とスクリプトの比較と内部readers2e)、[APIと入口](../native/README.md#environment-guardの設定とスクリプトの比較s2e)を参照する。
比較は、旧`environment-guard.py`(旧guard)と、今回のソースから作った検査用実行物`s2e_contract`を、同じ物理入力で順に動かして行う。
旧版・Rust・固定期待の3つを使う。両側が同じ誤値でも、固定期待と違えば失敗にする。
これは、Linuxの経路の9コマンドに当たる。Macの経路(と模擬)では、旧版の記録(`copy_cases.json`)と、旧版が狙った経路へ届いた固定期待との照らし合わせ(`check_recorded_old`・`check_old`)を行わない。Macの旧版の値が未測定だからである。Macの9コマンドは、旧新の一致と、旧新それぞれの個別期待(認めた差)で確かめる。Macの実機では未確認。

必要な環境は次のとおり。

- 比較器のPythonは3.10系で、root以外の利用者であること。違えば、比較の前に止まる。CIは`actions/setup-python`で3.10.11に固定する。手元の3.10.12でも通った(2026-11-25)。
- `requirements-dev.txt`の依存は、比較には要らない。比較器(`check_s2e.py`・`s2e_commands.py`・`test_s2e.py`・`scripts/support_native.py`)と旧guard・`gen_cases.py`の`import`は、標準ライブラリだけである(2026-11-25に`import`の行を読んで確かめた)。`scripts/support_proc.py`は#540から読み込む。この`import`も標準ライブラリだけである(2026-12-27に`import`の行を確かめた)。`host-check.py`は任意の`import yaml`(`yaml_loader()`。無ければ`None`)を持つが、比較が通る`verified_*`の経路では呼ばない(2026-11-26に確かめた)。CIの`build.py prepare`が依存も入れるのは、`prepare`の共通の手順だからで、S2Eの比較のためではない。`prepare`が要る理由は、受け取ったtarの記録を照らす`read_record`→`identity()`が`rustc 1.99.1`を使うことである。
- `git`・`python3`・`bash`がPATHにあること。`exec`の子と、Git設定の解析の比較が使う。
- `cc`(Cコンパイラ)は、比較の手順(`cargo test -p dev-workflow-cli --example s2e_contract`と`check_s2e.py`)には要らない。使うのは、`platform`crateの単体検査`signal_cases_match_python_3_10`(ワークスペースの`cargo test --locked`)だけで、信号の状態を読む小さなCのプログラムを組む。Macでは必須で、`xcode-select --install`で入れる。Linuxは、無ければ`/proc/self/status`だけで流す。
- 旧guardは変えない。比較器は、旧guardのバイト列のSHA-256(`69be485e8cad2433503123d3027154ad0aba4e87c4ad3f68203ab9ae4d7486b9`)を確かめる。

```bash
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && cargo test --locked -p dev-workflow-cli --example s2e_contract)
(cd native && cargo build --release --locked -p dev-workflow-cli --example s2e_contract)
python3 -B native/ci/check_s2e.py \
  --fixture "$CARGO_TARGET_DIR/release/examples/s2e_contract"
```

- 出力先はリポジトリの外に置く。他機種は、その機械のRust対象名へ変える(CIは、`build`が作った2本をそれぞれ流す)。
- 比較器の引数は次のとおり。
  - `--fixture`(必須): `s2e_contract`の絶対パス。未指定・不在・実行不能なら失敗にする。配布済みの実行物やPATHへ切り替えない。
  - `--no-selftest`: 比較器自身の検査(`test_s2e.py`)を省く。省いたことを`S2E: 比較器自身の検査は省いた(--no-selftest。…)`の行と、件数の行の`自己検査 省略(--no-selftest)`の欄に出す。CIの`s2e`の2回目の比較だけが付ける(1回目は必ず流す)。
  - `--write-mapping`: 既存テストの対応表(`s2e_fixtures/test_mapping.md`)を作り直す。対応表を直したときだけ使う。
  - 環境変数`S2E_SIMULATE_MAC=1`: Linuxから、Macの経路を模擬する(下)。
- 最後の行が`S2E: 合格`で、終了コードが0なら合格である。件数の行は、最後の行より前にある。
- 未起動・時間切れ・件数0を合格にしない。Rustを起動した比較が、どの項目にも1件以上必要である。`--no-selftest`で省いた検査は、省いたことを出力に出す。

Macの経路の模擬(`S2E_SIMULATE_MAC=1`):
- 旧版の`bootstrap`を、既定の監視先だけ実パスへ置き換えた形(`patched`)で流し、Linuxだけの印の項目を流さず、`/dev/full`が無いものとして扱う。
- 比較器の検査用であり、Mac実機の確認ではない。Linuxの必須項目を流していないので、最後の行は`S2E: 模擬の合格(…Linux の合格ではない。…)`で、終了コードは3である。終了コード3は「模擬としては合格」を表す。CIは、この環境変数を外して流す(`s2e_probe()`)。

Macの経路の`bootstrap`:
- Macでは、既定の監視先`/etc`が`/private/etc`へのリンクで、旧版もRustも`bootstrap`で失敗する見込みである(推測。Mac実機は未確認)。
- そこで、Linuxだけの印の無い流れの`bootstrap`も、旧版を置き換えた形(`patched`)で作る。Rustの`bootstrap`は起動しない。
- そのため、MacでのRustの`bootstrap`の確かめは、既定の監視先での失敗どうしの一致(`run_mac_default`)だけになる。
- `verify`以降は、置き換えた旧版が作った出力一式を、旧版とRustで比べる。

件数(2026-11-25に、作業機のLinux x86_64で、releaseの`s2e_contract`・Python 3.10.12・非rootで`check_s2e.py`を流した2回(Linuxと、`S2E_SIMULATE_MAC=1`の模擬)の値。この表の値は、2026-11-25夜〜11-26の再測でも同じ件数の行になった):

| 区分 | Linux | Macの経路の模擬 |
|---|---|---|
| 比較 | 710件(通常の一致691・認めた差19。うちU4が8) | 660件(通常の一致645・認めた差15。うちU4が4) |
| 未実装の印・予定の枠 | 0件・0件 | 0件・0件 |
| 比較器自身の検査(`test_s2e.py`。この行だけは、#540で8件・#623で2件を足した後の値) | 94件 | 94件 |
| 9コマンドの項目 | 233項目(全機種で必須197・Linuxだけ36) | 197項目 |
| Rustを起動した比較 | 1751件 | 1357件 |
| 起動の一致 | 1062件 | 775件 |
| 読取りだけのコマンドの前後確認(別に数える) | 1583件 | 1460件 |
| `bootstrap`の出力一式のバイト比較と受領の確認 | 542件 | 171件 |
| 相互読取り | 368件 | 170件 |
| 内部readerの値の比較 | 495件 | 450件 |
| 認めた差(旧新それぞれの固定期待) | 19件 | 14件 |
| 比較から外した物(理由を出力に出す) | 8件 | 2件 |
| 既存テストの対応表 | 117件(旧新の両方で比較54・Rustの検査へ置換51・対象外12) | 同じ |
| 対応表が指す名前(比較のケースとRustのテスト)の確認 | 256件 | 256件 |

- 上の表は、2026-11-25〜26の値である。項目を足した後の2026-12-31の値(4.57.0の版・Linux x86_64)は、比較758件(通常の一致739・認めた差19)・9コマンドの項目238(全機種で必須201・Linuxだけ37)・Rustを起動した比較1,914件・既存テストの対応表120件・対応表が指す名前の確認259件・比較器自身の検査94件だった。
- 上の表の各列は、その回の`check_s2e.py`の件数の行で確かめた。Macの経路の列は、Linuxの`S2E_SIMULATE_MAC=1`の模擬の値で、Mac実機の値ではない(Mac実機は未確認)。
- 機種ごとの項目数(今はLinux 238・Macの経路201)は、グループごとに完全一致で確かめる。`EXPECTED_ITEMS`と、Linuxだけの印の項目の名前の一覧(`EXPECTED_LINUX_ONLY`。37件)が正本である。
- Linuxだけにした37件の理由と、Macで未確認の点は、[設計](design.md#linuxだけにした比較の項目)にある。
- 比較から外した物(Linuxで8件)は、旧版と同じ入力を作れない物と、比べない理由のある物である。理由は出力の`比較から外した物:`の行に出る。
  - U6(NSSだけの利用者の`~user`と、HOMEが無いときの`~`)は未確認と記録する。
  - 上限の端の流れ4件は、readerを比べない(端の外の流れで比べる)。
  - `x-source-guard-changed`は、guardのコピーを書き換えた入力でのreaderの差である。期待は2026-12-25に決め、R4H-3の比較で確かめる([決めたこと1](design.md#決めたこと1-書き換えたコピー2026-12-25全体の管理担当の回答r4hに限る))。S2Eの比較では、今も外している。
  - `hook-after-verify`は、`cfg(test)`の差し込み点でだけ作れるので、Rustの検査(`copy_tests.rs`)で確かめる。
- Rustの単体検査(`cargo test --locked -p dev-workflow-cli --example s2e_contract`)は、作業機のreleaseで193件が通った(2026-11-25)。
- 受け継いだ`RLIMIT_NOFILE`は、比較器が設定せず、`S2E: 受け継いだ RLIMIT_NOFILE(…)`の行で記録する(作業機はsoft・hardとも1048576)。

比較の中身(要点):
- 同じ物理入力を、旧版とRustで順に流す。読取りだけのコマンドは、前後で入力の内容・属性・リンクが変わらないことも確かめる。
- `bootstrap`は、旧版の出力先を退避してから同じ出力先でRustを流し、控えと受領のバイト列を置き換えなしで比べる。受領の`sha256`が、その実行の控えの生バイトのSHA-256と一致することも別に確かめる。
- 相互読取り: 旧版の控えをRustが照合し、Rustの控えを旧版が照合する。内部readerは、`host-check.py`と同じ呼出しの深さで旧版を呼び、Rustの隠しコマンドの出力と比べる。
- 競合(偽の`git`が解析中に設定を変える・`go`待ちの間の書換え・2回の照合の間のguardのコピーの書戻しなど)は、公開CLIとOSの観測点で再現する。
- 上限の端(項目数の足し数・読取りバイト数の足し数)は、旧版を上限の定数だけ変えて流して測る。項目数の足し数は、一時フォルダの深さで変わるので、毎回旧版で測る(`calibrate_entry_edge`。作業機では9,880〜9,904を観測した)。読取りバイト数の足し数は67,042,031だった(2026-11-25の実測)。測った足し数は、出力の`測った値:`の行に出る。
- U1〜U7などの認めた差は、通常の一致の件数に入れず、旧新それぞれの固定期待を別に検査する。認めていない差は不合格にする。

中断(`SIGINT`)を送る時点と、プロセスグループの確かめ(#540):
- `exec`と`verify-pair`の中断は、止まり所を見つけてから0.5秒待って送る(`s2e_commands.py`の`SIGNAL_DELAY`)。止まり所は、`exec`では子が観測用のファイルを書いた時、`verify-pair`では`verified`が出た時である。
  - 理由: 旧版が`select`(`go`を待つ所)に入る直前に`SIGINT`が届くと、待ちが中断されない。旧版は`go`の期限まで待ち続け、比較が30秒の上限で落ちる。
  - 待つ間にguardが終わったら、送らずに「SIGINT を送る前に終わった」で不合格にする。
  - 0.5秒より長く旧版が止まるほど機械が混むと、同じ形が起きうる。そのときは不合格になり、誤って合格にはならない。
- `bootstrap`と`verify`の中断は、待たずに送る。旧版のGitの待ちは最長0.1秒で回るので、この形は起きない。
- 中断の後にプロセスグループが消えたかは、3秒待ち、消えなければ`group_gone`で確かめ直す(Macの`EPERM`だけ最大5秒)。`EPERM`を「無い」と読み替えない。期限を過ぎても`EPERM`なら「子が残った」と数え、不合格にする。
- 時間の増え方(2026-12-27。作業機のLinux x86_64。ほかの検査も動いていた): 待ちは、比較で4回・2.0秒、前からある自己検査で18回・9.0秒である。足した自己検査8件は、合わせて約17秒だった。合計で約28秒増える。内側の上限(50分)は変えない。
- Macの実機で揺れが無くなったかは未確認である。

比較器自身の検査(`native/ci/test_s2e.py`。94件):
- 不具合を1つずつ入れた偽のRustを、比較器が不合格にすることを確かめる。入れるのは、順序・予算・再照合・include・Gitの起動回数・部品の集合・guardのコピー・受領のJSON・readerの型・読取りだけの前後確認・出力の途中書き込み・SIGINTの後始末・子の残りなどである。
- 比較器は、最初にこの検査を流す。落ちたら本体の比較へ進まない(`--no-selftest`を付けたときを除く)。
- 検査を足すときの決まり: 壊し方ごとに、落ちた比較の文面を`assertRaisesRegex`で固定する。

固定期待の作り直し:
- 固定期待(`native/ci/s2e_fixtures/*.json`)は、Python 3.10(Unicode 13.0.0)から作る。作り直すのは、旧版か契約を変えたときだけである。
- `gen_cases.py`は、Linux・root以外・Python 3.10系で流す(CIでは流さない)。Linux以外では、`main2`の領域が理由を出して止まる(Macの疑似端末の挙動は未確認)。

```bash
python3 -B native/ci/s2e_fixtures/gen_cases.py --check          # 既存の固定期待が今のPythonから作った内容と同じか
python3 -B native/ci/s2e_fixtures/gen_cases.py --only <領域>     # 作り直す(領域の名前は`gen_cases.py`の`AREAS`)
python3 -B native/ci/s2e_fixtures/gen_unicode_tables.py --check \
  --rust native/crates/cli/src/commands/environment_guard/unicode_tables.rs \
  --errno-rust native/crates/cli/src/commands/environment_guard/errno_table.rs \
  --expect native/ci/s2e_fixtures
```

- 既存テストの対応表を直したときは、`python3 -B native/ci/check_s2e.py --write-mapping`で`test_mapping.md`を作り直す。

時間(手元の作業機。Linux x86_64・16コア)。記録にある、最後まで流れた測定のうち、次の 14 回を表に並べる。
- 全体は、同じ回の比較・9コマンド・比較器自身の検査の和である。表の「残り」は、全体から比較と9コマンドを引いた値である。
- 日時は日本時間。始めはコマンドを起動した記録の時刻、終わりは結果を受け取った記録の時刻である(終わりは、結果を受け取った記録だけを使う。結果を出すコマンドの中の`uptime`の時刻は使わない)。始めに秒を足した値と、0〜約9秒の範囲で合う(差が最も大きいのは311.7秒の回の約8.5秒。結果を10秒ごとに確かめたため)。
- 負荷平均は`uptime`の1・5・15分の値である。記録に無い値は「未記録」と書く。

| 日時(2026-11-25〜26) | 流し方 | 秒 | 内訳(比較・9コマンド・残り) | 流す直前の負荷平均 | 終わりの負荷平均 |
|---|---|---|---|---|---|
| 11-25 19:15〜19:20 | Mac の経路の模擬の全体 | 311.7 | 19.4・157.1・135.2 | 未記録 | 未記録 |
| 11-25 20:46〜20:53 | Linux の全体 | 458.0 | 21.0・250.2・186.8 | 未記録 | 未記録 |
| 11-25 20:53〜20:58(始めは終わりから秒を引いた計算値) | Linux の`--no-selftest` | 269.9 | 21.2・248.6・自己検査なし | 未記録 | 未記録 |
| 11-25 21:55〜22:03 | Linux の全体 | 477.4 | 21.0・267.4・189.0 | 未記録 | 未記録 |
| 11-25 22:06〜22:11 | Linux の`--no-selftest` | 275.0 | 21.0・253.9・自己検査なし | 未記録 | 未記録 |
| 11-25 22:11〜22:16 | Mac の経路の模擬の全体 | 326.1 | 19.4・170.8・135.9 | 未記録 | 未記録 |
| 11-25 23:04〜23:14 | Linux の`--no-selftest` | 563.6 | 56.4・506.9・自己検査なし | 3.68・2.06・1.40(23:04:13。始めの45秒前) | 45.38・26.42・13.58(23:14:29。終わりの約7秒後) |
| 11-25 23:14〜23:21 | Mac の経路の模擬の`--no-selftest` | 406.2 | 51.0・354.9・自己検査なし | 45.38・26.42・13.58(前の回の終わり。約9秒前) | 50.56・44.92・27.10(23:21:24) |
| 11-25 23:29〜23:48 | Linux の全体 | 1114.1 | 67.9・654.0・392.2 | 50.55・48.06・35.83(23:29:28。始めの約1秒前) | 51.95・51.47・46.71(23:48:04) |
| 11-25 23:48〜23:54 | Mac の経路の模擬の`--no-selftest` | 374.3 | 59.9・314.2・自己検査なし | 51.95・51.47・46.71(前の回の終わり。約22秒前) | 16.56・41.24・44.89(23:54:45。終わりの約2秒後) |
| 11-25 23:54〜11-26 00:02 | Linux の全体 | 447.5 | 22.9・236.3・188.3 | 16.56・41.24・44.89(23:54:45。始めの約5秒前) | 1.02・9.67・27.81(00:02:17) |
| 11-26 00:02〜00:07 | Linux の`--no-selftest` | 315.8 | 23.2・292.4・自己検査なし | 1.02・9.67・27.81(前の回の終わり。9.3秒前) | 1.20・4.09・19.96(00:07:42) |
| 11-26 00:07〜00:10 | Mac の経路の模擬の`--no-selftest` | 177.0 | 20.6・156.3・自己検査なし | 1.20・4.09・19.96(前の回の終わり。7.9秒前) | 0.86・2.59・16.50(00:10:47) |
| 11-26 00:21〜00:27 | Mac の経路の模擬の全体 | 310.1 | 20.4・157.6・132.1 | 0.55・0.50・8.15(00:21:56) | 0.76・0.71・6.02(00:27:10。終わりと同じ時刻) |

表の注:
- 「前の回の終わり」と書いた4回(406.2・374.3・315.8・177.0秒)は、始める直前の`uptime`が記録に無いので、前の回の終わりの`uptime`を使った。
- 記録には、表に無い回(最後まで流れた回と、途中で止まった回)もある。
- 563.6秒の回を流している間に、別のMacの経路の模擬の`--no-selftest`が2回(23:02:21〜23:07:00・23:07:03〜23:12:37)動いていた。
- 269.9秒の回は、単独の起動の記録が無い(458.0秒の回と同じコマンドで続けて起動した)。始めの20:53は、終わりの記録の時刻から秒を引いた計算値である。
- 311.7・326.1秒の回は、コマンドに`--no-selftest`が無い(記録で確かめた)。
- 流している間の負荷平均は、記録に無い。
- 比較器の版は、回によって違う。結果の行に「自己検査 N 件」が出た回で確かめた値は次のとおりである。
  - 311.7・458.0秒の回は81件。477.4・326.1・1114.1秒の回は84件。
  - ほかの回(`--no-selftest`の回と、件数の行が記録に見つからなかった447.5・310.1秒の回)は、版が未確認である。

表から分かることと、分からないことは次のとおりである。
- 同じ流し方でも、秒が大きく違う回がある(例: Linuxの全体は447.5〜1114.1秒)。
- 理由は、回ごとの機械の負荷と推測する。流している間の負荷は記録に無いので、確かめていない。
- 下のCIの見積りは、手元の310.1秒(流す直前の負荷平均は0.55)に、手元からCIへの倍率を当てたもので、CIの混み具合は含まない。

CIでの扱い(出典は2026-11-12 12:59の決定。ジョブの形と実行物は[CI入口の説明](../native/ci/README.md#s2eの必須比較と検査用実行物)にもある):
- 比較は`build`と`verify-universal`へ入れず、必須ジョブ`s2e`と`s2e-universal`で流す。
  - `s2e`は`build`の後に、4機種で、各ビルド2回の`s2e_contract`を比べる。上限は120分。
  - `s2e-universal`は`combine`の後に、Mac 2機種で、署名後の1本を比べる。上限は60分。
  - 内側の上限(1回の比較)は50分(3000秒。`build.py`の`S2E_TIMEOUT`)である。`s2e`は50分×2+準備5分=105分<120分、`s2e-universal`は50分+5分=55分<60分で、どちらもジョブの上限より小さい。ジョブの上限は、当時の`build`(120分)・`verify-universal`(60分)と同じ枠である。
  - S2Eを足したときは、`build`の上限(120分)と`verify-universal`の上限(60分)を変えなかった。`build`には、exampleのビルドと単体検査だけを足した。#603 の後は、単体検査は`quality`が流す。
- `distribution`は、`s2e`・`s2e-universal`の成功も待つ(#603)。
- `native.yml`のジョブの定義は21個で、matrixを展開した実行は59件である(2026-11-25に、`s2e`・`s2e-universal`を含めて数えた)。
- R4D-3(#485)の`r4d3`を足した後の`native.yml`は、ジョブの定義が22個で、matrixを展開した実行が63件である(2026-11-27に数えた)。増えたのは、`r4d3`の定義1個・実行4件である。
- R4D-2(#484)の`r4d2`を足した後は(R4D-3 #485の`r4d3`の後)、`native.yml`のジョブの定義は23個で、matrixを展開した実行は67件である(2026-11-29に、mainを取り込んだ後の`jobs`と各ジョブの`strategy.matrix.include`から数え直した)。増えたのは、`r4d2`の定義1個・実行4件である。
- `check_workflow.py`は、`s2e`・`s2e-universal`のジョブの欠落・機種・`needs`・上限(120分・60分)を確かめる。`test_native_ci.py`の`S2EConnectionTests`は、`build.py`の流れ・署名とCPUの確かめ・workflowの形・比較の2回目が`--no-selftest`を付けること・内側の上限とジョブの上限の関係を確かめる。
- `scripts/test_native_s2e.py`(10件。`scripts/run-all.py`が自動で集める)は、起動前の登録のマクロ`s2e_record_startup_state!`の展開が、5つの入口(`examples/s2e_contract.rs`・`examples/loop_state_fixture.rs`・`examples/review_guard_contract.rs`・`examples/integrate_guard_contract.rs`・製品の`src/main.rs`)の1か所ずつと`environment_guard.rs`の`#[cfg(test)]`のテストのモジュールの中だけであることを、静的に確かめる(別名・別の括弧・許可の外からの`capture_inherited_sigpipe`の参照・テストのモジュールの外の展開は拒む)。置き場は、R4Gの`scripts/test_native_r4g.py`と同じ。この検査を足したとき、比較器自身の検査(`test_s2e.py`)の84件は変えていない(#540の後は92件)。
  - 10件のうち2件はR4V-1(#590)、1件はR4V-3(#592)、1件はR4M-1(#605)で足した。
    - `examples/review_guard_contract.rs`の`unsafe`と登録が、決まった字面の2つの`static`だけであることを確かめる。1つはS3Dの起動前の印、もう1つはR4Qの監督の子が使う、標準の入出力の状態の控えである。R4V-2までは1つだった。
    - 3つ目の登録・同じ登録の2回目・欠け・字面の違いは、どれも不合格になる。ほかの3つの入口(`examples/s2e_contract.rs`・`examples/loop_state_fixture.rs`・製品の`src/main.rs`)が、この2つの登録の関数を使わないことも確かめる。
    - R4M-1(#605)からは、`examples/integrate_guard_contract.rs`も、入口ごとの一覧で同じように確かめる。こちらは、S3Dの起動前の印の1つだけである。控えの登録を足すと不合格になる。
- 製品の`dev-workflow`に`main`より前の処理が入らないことは、2026-11-26に、muslのreleaseを直す前の作りと比べて確かめた(`strace -f -e trace=rt_sigaction <bin> --version`で`rt_sigaction(SIGPIPE, NULL, …)`が無くなった。`.init_array`はgnu 0x10・musl 0x8)。製品へ印を置く変更を止めるのは、次の2つである。`scripts/test_native_s2e.py`は、マクロの展開の場所と、`link_section`・`.init_array`・`__mod_init_func`の場所(マクロの本体の中だけ)を確かめる。platformの単体テスト`inherited_sigpipe_is_recorded_before_main`は、初期化関数が呼ばれた回数(1回)を確かめる。`LoaderInitializer`(`native/ci/test_diff_snapshot.py`)は`environment_guard.rs`を名前で外し、印が「ある」ことしか見ないので、このファイルの登録は止めない。

CIの時間の見積り(推測。CIでは未測定):
- 既存の記録で確かめた倍率は次のとおりである。
  - R4E: CIのMac x86_64は315秒で、CIのLinux x86_64(98秒)の3.2倍(上の「R4Eの比較」の表)。手元のLinuxの約40〜60秒(「手元のLinux実装検証」)に対しては約5.3〜7.9倍。
  - R4Aの残り5本: CIのMac x86_64の比較1回目は298.8秒で、CIのLinux x86_64(117.1秒)の2.55倍(「CIで確かめた事実」)。
  - 自己検査(R4Aの残り5本): CIのMac x86_64は、作業機の約1.2倍(1286秒と1077秒)。
- 見積りの元は、自己検査を含むMacの経路の模擬の310.1秒(2026-11-26。流す直前の負荷平均は0.55・0.50・8.15。上の表)である。`s2e-universal`の1回と、`s2e`の1回目は、自己検査を流すので、この条件に当たる。`--no-selftest`付きの177.0秒は、`s2e`の2回目の条件で、`s2e-universal`と1回目には当たらない。
- CIのLinuxからMac x86_64への倍率(2.55〜3.2倍)を310.1秒に当てると、1回は約790〜990秒(約13〜17分)になる(手元とCIのLinuxが同じ速さという仮定。未確認)。
- 手元からCIのMac x86_64への倍率(R4Eの約5.3〜7.9倍)を310.1秒に当てると、約1,640〜2,450秒(約27〜41分)になる。この倍率はMac x86_64だけに当たる値で、Mac arm64の倍率は確かめていない(Mac arm64とLinuxの機種には当たらない)。
  - 内側の上限50分は、時間の順に次の2段で決めた。
    - 先に、326.1秒(2026-11-25。上の表。コマンドに`--no-selftest`が無い回)に同じ倍率を当てると約29〜43分になり、上端が当初の内側の上限35分(2,100秒)を超えたので、50分(3,000秒)にした。
    - 後で測った自己検査つきの310.1秒でも、上端は約2,450秒(約41分)で35分を超える。50分(3,000秒)には約550秒(約9分。326.1秒の見積りなら約425秒で約7分)の余裕がある。
  - 倍率が上端を超えるか、CIの機械が混むと、足りないおそれがある。上限の値は、ここでは変えない。
  - 177.0秒(自己検査を含まない)に同じ倍率を当てると約16〜23分で、Mac x86_64(Mac Intel)の`s2e`の2回目の見積り(推測)になる。Mac arm64とLinuxの機種には、この倍率は当たらない。どちらの見積りも、PRのCIの実測で確かめる。
- 50分を超えるかどうかは、PRのCIで機種ごとの時間を記録して決める。超えるときは、内側の上限・ジョブの上限・`check_workflow.py`を同じPRで直す案を、設計に追記してレビューに通す。既存の上限は、理由と実測なしに変えない。

### R4H-1の比較

#550のhost-checkの6コマンドと9コマンドの引数の解析(旧`host-check.py`)は、製品CLIへ未登録・未配布の開発用実装である。
[契約と決定](design.md#host-checkの実体の確かめと証明の6コマンドr4h-1)、[APIと入口](../native/README.md#host-checkの実体の確かめと証明r4h-1)を参照する。
比較は、旧`host-check.py`(旧版)と、今回のソースから作った検査専用の入口`r4h_contract`を、同じ入力で順に動かして行う。
生の終了コード・標準出力・標準エラー・ファイルの木(中身・種類・権限・残った一時ファイル)を比べる。

必要な環境は次のとおり。

- 比較器を動かすPythonは本家のCPython 3.10.11で、root以外の利用者であること。比較器は、このPythonで旧版を`-I -B`で起動する。違えば比較の前に止まる。旧版のSHA-256と、旧版が読み込む標準ライブラリの`.py`のSHA-256を確かめる(`r4h_fixtures/stdlib.json`)。CIは`actions/setup-python`で3.10.11に固定する。
- 地域設定`en_US.UTF-8`があること(差を認めた場面が使う。無ければ止まり、skipにしない)。CIの`r4h`のジョブは、無ければ`locale-gen`で作る。
- Linuxでは、疑似端末の場面にutil-linuxの`script`、`/etc/localtime`を差し替える場面に`unshare -rm`(利用者とマウントの名前空間)と`/etc/localtime`が要る。CIは`--require-userns`を付け、名前空間を作れなければ失敗にする。付けないときは、その18件を未実施と記録する。
- 起動の途中の`SIGINT`の場面(Linuxだけ)は、孤児を引き取って回収するinitが要る。initの無い容器では失敗にする(`docker run --init`で流す)。
- `requirements-dev.txt`の依存は、比較には要らない(比較器と旧版の`import`は標準ライブラリだけ)。

```bash
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && cargo test --locked -p dev-workflow-cli --example r4h_contract -- --skip environment_guard::)
(cd native && cargo build --release --locked -p dev-workflow-cli --example r4h_contract)
<本家 CPython 3.10.11 の python3> -B native/ci/check_r4h.py \
  --fixture "$CARGO_TARGET_DIR/release/examples/r4h_contract" --require-userns
```

- 出力先はリポジトリの外に置く。ほかの機種は、その機械のRust対象名へ変える(CIは、`build`が作った2本が同じことを確かめてから、1回目の1本で流す。#516)。
- `--skip environment_guard::`は、同じexampleに入ったS2Eのテストを外す。S2Eのテストは`s2e_contract`で流す(`r4h_contract`では、S2Eの入口の`SIGPIPE`の控えが無いので一部が落ちる)。
- 比較器の引数は次のとおり。
  - `--fixture`(必須): `r4h_contract`の絶対パス。不在・実行不能なら失敗にする。
  - `--require-userns`: Linuxで、`/etc/localtime`を差し替える名前空間を作れなければ失敗にする。
  - `--no-selftest`: 比較器自身の検査(`test_r4h.py`)を省く。省いたことを出力に出す。CIは付けない。
  - `--only <名前の一部>`: 場面を絞って流す。合格の判定はしない(終了コードは0以外)。
  - `--jobs <数>`: 同時に流す場面の数(既定は8とCPUの数の小さい方)。
  - `--write-stdlib`・`--check-stdlib`: 標準ライブラリの一覧を作り直す・作り直した結果と同じかを確かめる。
- 最後の行が`R4H-1: 合格`で、終了コードが0なら合格である。未起動・時間切れ・件数0は合格にしない。場面の組ごとの件数を、機種ごとに固定した値と完全一致で確かめる。

件数(2026-12-25に、作業機のLinux x86_64で、gnuのreleaseの`r4h_contract`・本家CPython 3.10.11・非rootで流した値):

| 区分 | Linux | Mac(固定した値。実機は未確認) |
|---|---|---|
| 通常の一致(組A 引数の解析・B `identity`と`same`・C `proof-get`と`proof-match`・D `probe-judge`・E `proof-write`と時刻・F 信号と出力の失敗) | 1,781件(A 1,090・B 119・C 173・D 57・E 244・F 98) | 1,744件(A 1,072・B 117・C 173・D 57・E 244・F 81) |
| Linuxだけの印の場面 | 37件 | 流さない |
| 相互の読み・差を認めた場面 | 12件・14件 | 同じ |
| 旧テストの対応(`scripts/test_host_check.py`の14件) | 14件 | 同じ |
| 比較器自身の検査(`test_r4h.py`) | 35件 | 35件 |
| 比較の前提の外(①型が0個のTZif・②表を越える月) | ① 72件・② 8件 | 流さない |
| 起動の途中の`SIGINT` | 6系列×3回 | 流さない |

- 差を認めた場面と、比較の前提の外は、通常の一致の件数に数えない。
- R4H-3(#549)で、通常の一致の組Aが27件増えた(Linuxは1,754件から1,781件、Macは1,717件から1,744件)。
  - 3件は、境界の印の確かめを、同じ引数での旧版との比較に替えた物である。境界の印の確かめは無くなった。
  - 24件は、3コマンドの本体が無かったので比較から外していた引数である。引数の固定期待の16件と、組Aのほかの場面の8件に分かれる。
- この節の2026-11-29までの記録にある1,754件・1,717件・1,742件・1,705件は、増える前の値である。
- ①は、旧版の終わり方の組と回数を出力に出す。24.04の容器の1回では、SIGSEGV 56回・SIGABRT 2回・終了1(Rustと同じ4行)14回だった。旧版はどの回もファイルを作らなかった。Rustは72件とも終了1・4行の標準エラー・出力なしの固定の期待と同じだった。
- ②は、旧版と比べず、Rustの証明の日時を固定の期待と照らす。
- `check='import'`の場面で、旧版が`import time`で止まらずに新しい証明を書いた回は、新しい証明の日時だけを`check='date'`と同じ形(形式・実行の始めから終わりの間・時差が同じ)で、旧版とRustの両方に照らす。11-11 22:31の決定(実行ごとに変わる出力)の当て方で、差を認める話ではない。照らした回は`R4H-1: import time を通った回の日時を照らした: <場面>`の行を出す。`import time`で止まる回は、今までどおり全バイトで比べる。
  - Macで`import time`が通る回があると見込んだのは、CIのMac x86_64の失敗(Native 46229998640のjob 141261831555。`E-import-name-bad-write`と見られる証明の、先頭200文字の後ろの違い)からの推測で、未確認である。Linuxでは、`IMPORT_FILES`の9件は`import time`で止まる。
- 比較器自身の検査は、Macで落ちた所の直し(2026-11-29)で27件から35件になった。足した8件は、下のMacの未実施の確かめ4件と、`import time`を通った回の日時の確かめ3件と、ファイルの木の違う所の表示の確かめ1件である。
  - 同じ直しで、リンクの権限の期待を機械ごとに決める形にした(Linuxは0o777、Macは作ったときのumaskで決まる`0o777 & ~umask`)。PR #560のCI(Native run 46215579627)で、Mac x86_64(job 141211642698)とMac arm64(job 141211642727)の両方が、同じ検査で、期待の0o777と実際の0o755が違って落ちたためである。
  - CIのMac arm64で使う本家3.10.11は、`mkfifoat`を持たないと判断した。根拠は、公開の配布物`actions/python-versions`の3.10.11(3.10.11-11114431484)の`pyconfig.h`である。arm64(python.orgのuniversal2のpkg)は`/* #undef HAVE_MKFIFOAT */`で、x64は`#define HAVE_MKFIFOAT 1`だった(2026-11-29に読んだ)。
  - そのため、Mac arm64では、比較器の木の写し(`copy_tree`)が名前付きパイプを写せない見込みである(推測)。自己検査は、`os.mkfifo`が`os.supports_dir_fd`に無い機械では、写せないことを確かめてから残りを比べる。比較で写す元に、名前付きパイプを置く場面は無い。
  - PR #560のCIは、その前のリンクの権限の確かめで落ちたので、名前付きパイプの写しまで進んでいない。Macでこの道が通るかは未確認である。

Macで未実施になりうる場面(2026-11-29の管理担当の判断。ほかの単位の前例と同じ扱い):
- MacのAPFS(Macのファイルの仕組み)は、UTF-8でない名前の作成を`EILSEQ`で拒む。旧版にもRustにも渡せない入力なので、旧版とRustの差を認める話ではない。
- 対象は、固定の一覧(`check_r4h.py`の`NON_UTF8_NAME_CASES`)の14件だけである。
  - 通常の一致の12件: `B-odd-name`(組B 1件)・`E-realpath-surrogate`(組E 1件)・`F-python-env-0-surrogate`〜`F-python-env-9-surrogate`(組F 10件)。
  - 差を認めた場面の2件: `F-approved-locale-get`・`F-approved-locale-write`。
- 比較器は、場面の準備の前に、その場面が作るUTF-8でない名前を、場面の作業フォルダで実際に作ってみる。
  - Mac(`sys.platform == 'darwin'`)で、作成が`EILSEQ`か`EINVAL`で拒まれたときだけ、その場面を理由つきの未実施にする。
  - 作れたときは、名前を消して、そのまま流して比べる。
  - ほかのerrno・ほかのOSの拒否と、一覧の外の場面の作成の失敗は、今までどおり失敗にする。Linuxでは未実施を認めない。
- 未実施の場面は、`R4H-1: 未実施(Mac は UTF-8 でない名前を作れない): <場面>。名前 <バイト列>・errno <番号>(<名前>)`の行を1件ずつ出し、成功に数えない。
- 件数の確かめは、組ごとに「流した数 + 未実施の数」を、機種ごとの固定の値と完全一致で比べる。
  - Macの通常の一致の1,744件は、この和である。APFSで12件が未実施になれば、流すのは1,732件になる(推測。CIで確かめる)。
  - 未実施が一覧の外・認めたerrnoの外・重複・Mac以外のときは、失敗にする(`check_not_run`)。
  - 標準ライブラリの一覧を作る・確かめる道(`--write-stdlib`・`--check-stdlib`)は、未実施を捨てない。未実施の場面があるか、まねた回なら、一覧を書かず・照らさずに、未実施の行を出して止まる(まねた回は終了2、それ以外は「一覧は Linux で作る」として終了1)。
- `R4H_SIMULATE_EILSEQ=1`は、LinuxでMacの拒否をまねる環境変数である。
  - 比較器だけが読む。子の環境には入らず、Rustは読まない。CIでは設定しない。1のほかの値は止める。
  - まねた回は、不一致が無くても合格にせず、最後の行を`R4H-1: 模擬の確かめ: 不一致なし(…。正式の合格ではない)`にして、終了2にする。
  - 2026-11-29に作業機(hp-pc・Linux x86_64・`--jobs 4`・muslのreleaseの`r4h_contract`)でまねた回は、終了2・不一致0件だった。通常の一致は1,742件で、未実施は12件(B 1・E 1・F 10)、和は1,754件だった。差を認めた場面は12件と未実施2件だった。
  - 同じ日の、まねない回は`R4H-1: 合格`で、通常の一致は1,754件・未実施は0件だった(件数は変わらない)。

時間の記録(1回の比較。比較器自身の検査を含む):

| 機械 | 時間 |
|---|---|
| 作業機(hp-pc)の22.04・負荷の平均20〜29 | 146.8秒 |
| 作業機の24.04の容器・負荷の平均23 | 91.8秒 |
| 作業機の22.04・負荷の平均3〜4(場面を60件足した後) | 116.7秒 |
| 作業機の24.04の容器で4本を並べて5回ずつ(負荷の平均30〜40) | 1回219〜230秒(20回のうち19回が合格。落ちた1回は`E-store-slash`の日時の秒の揺れで、日時を伏せて比べる形に直した) |
| 上の直しの後、同じく4本を並べて5回ずつ(負荷の平均 約28〜29) | 1回142〜236秒(20回とも合格) |
| 場面を60件足した後(1,694件から1,754件)、同じく4本を並べて5回ずつ(負荷の平均13〜32) | 1回139〜238秒(20回とも合格) |

- 2026-12-25に作業機(22.04・負荷の平均 約20)で、3コマンドの27件を足した後の1回は69.7秒だった。
- 1回の内側の上限は25分である。CIの6機種のジョブ全体の実測が、最長で5分50秒だったためである(2026-12-25に、mainの直近の回で確かめた値)。
  - R4H-3(#549)を足すまでは35分だった。CIの実測が無いときに、負荷の下の最大の238秒×8 = 約31.7分から見積もった値である。8は、S2Eが見積もったCIのMacの遅さ(手元の5.3〜7.9倍)の上端から取った。
- 比較器自身の検査のうち、プロセスと時間を扱う`test_r4h.FakeExecutables`・`test_r4h.Launcher`(9件)にも、#532の決まり(下の「負荷の下で何度も流す確かめ(stress-tests.py)」)を当てた。2026-11-29に、作業機(hp-pc・Linux x86_64)で`<本家 CPython 3.10.11> -B scripts/stress-tests.py --dir native/ci --repeat 100 --jobs 8 --load 8 --timeout 300 test_r4h.FakeExecutables test_r4h.Launcher`を流した。結果は、100回中、合格100回・失敗0回で、全体で249.1秒(1回の平均19.2秒)だった。
  - 決まりの値(同時16・負荷16)を8にしたのは、2026-11-28 12:05の全体の管理担当の決まり(負荷の処理は8本まで・機械全体で同時に1本・1回15分まで)に合わせたためである。この決まりは作業機を11本の担当で分け合っていた時に決まり、担当を減らした後もそのまま当てる(2026-11-28 18:32の記録)。
  - 2回目(Macの直しの後。`import time`を通った回の日時の確かめの2件を足し、`test_an_unchanged_fake_passes`に`subTest`を付けた後): 対象は11件(`FakeExecutables` 6件・`Launcher` 5件)である。2026-11-29に、作業機(hp-pc・Linux x86_64)で、同じコマンド(`<本家 CPython 3.10.11> -B scripts/stress-tests.py --dir native/ci --repeat 100 --jobs 8 --load 8 --timeout 300 test_r4h.FakeExecutables test_r4h.Launcher`)を流した。結果は、100回中、合格100回・失敗0回で、全体で272.1秒(1回の平均21.0秒)だった。同時8・負荷8にした理由は、上の行と同じ12:05の決まりである。
- `native.yml`の必須ジョブ`r4h`・`r4h-universal`は、上限50分ずつである。`check_workflow.py`は、2つのジョブの欠落・機種・`needs`・上限・比較の前のPythonの手順の順を確かめる。`test_native_ci.py`の`R4HConnectionTests`は、exampleの単体検査の`--skip`・#516の形(`cmp`が1回だけ・比べるのは1回目だけ・2本が違えば比べない)・Macの署名とCPU・workflowの形・exampleが配布一覧に入らないことを確かめる。
- R4H-1(#550)の`r4h`・`r4h-universal`を足した後の`native.yml`は、ジョブの定義が25個で、matrixを展開した実行が73件である(2026-11-29に、R4D-2(#484)の`r4d2`を含むmain `047c060`を取り込んだ後に数えた)。R4Hで増えたのは、`r4h`の定義1個・実行4件と、`r4h-universal`の定義1個・実行2件である。その前にR4D-2で増えたのは、`r4d2`の定義1個・実行4件である(main `8897476`の22個・63件から、main `047c060`の23個・67件へ)。

### R4H-2の比較

#548の、旧`host-check.py`の権限の宣言の読み取りと許可の判定(422〜974行)は、部品だけの開発用実装である。製品CLIへ未登録・未配布である。
[契約と決定](design.md#host-checkの権限の宣言の読み取りと許可の判定r4h-2)、[API](../native/README.md#host-checkの権限の宣言と許可の判定r4h-2)を参照する。

比較は、同じ入力を4つに渡して行う。1回の起動でJSONの行を多数流す。

| 旧版 | Rust | 差の扱い |
|---|---|---|
| 旧版on(PyYAML 6.0.3がある環境) | YAMLとの照らし合わせをする形 | 1件も認めない |
| 旧版off(`import yaml`が本当に失敗する別プロセス) | 照らし合わせを省く形(比較だけに使う) | 1件も認めない |

必要な環境は、本家のCPython 3.10.11・PyYAML 6.0.3(`requirements-dev.txt`)・root以外の利用者である。違えば比較の前に止まる。旧版のSHA-256も確かめる。

```bash
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && cargo build --release --locked -p dev-workflow-cli --example r4h_contract)
<本家 CPython 3.10.11 の python3> -B native/ci/check_r4h2.py \
  --fixture "$CARGO_TARGET_DIR/release/examples/r4h_contract"
```

- 最後の行が`R4H-2: 合格`で、終了コードが0なら合格である。
- 比較の前に、比較器自身の検査(`test_r4h2.py`)を必ず流す。省く引数は無い。
- 比較器の引数は次のとおり。
  - `--fixture`(必須): `r4h_contract`の絶対パス。
  - `--seed <数>`: 別の種で流す。固定した件数・一覧との比較だけを省く。最後の行は`R4H-2(別の種): 不一致 0`になり、合格の行とは分かれる。
  - `--scale <倍>`: `--seed`のときだけ、組C・Dの件数を増やす。
  - `--record`: 旧テストの入力(`r4h2_cases.json`)を記録し直す。手動だけで使う。
  - `--write-d5`: PyYAMLの有無で結果が変わる入力の一覧(`r4h2_d5.json`)を作り直す。手動だけで使う。

件数(固定の種548。2026-12-25に作業機のLinux x86_64・gnuのreleaseの`r4h_contract`で流した値。組ごとに固定し、違えば失敗にする):

| 組 | 件数 | 入力 |
|---|---|---|
| A | 437件 | 旧テスト(`scripts/test_host_check.py`)の、対象の関数を直接呼ぶ入力。実際の`SKILL.md`を読む1つのテストは、skillを足すたびに変わるので入れない |
| B | 2,897件 | 手で選んだ境目。改行の種類・BOM・エスケープ・65,536文字・整数4,300桁・日付・重複した鍵・親の鍵と同じ字下げの`|`と`>`・`[]`と`{}`の入れ子の52の形・入れ子の深さの境目36件など |
| C | 20,000件 | 決まった種から作るfrontmatter。約4分の1は、`[]`と`{}`を再帰で入れ子にした形(`鍵: 値`・`? 鍵 : 値`・タグ・アンカー・改行・注釈・末尾の`,`・括弧の崩れ)。結果の種類ごとに件数の下限を固定する |
| D | 16,000件 | 決まった種から作る規則・許可リスト・設定。単独のサロゲートと、並んだ2つのサロゲートを含む |
| E | 18件 | 全部の文字番号(0〜0x10FFFF)の走査。空白・鍵の字面・規則の名前に使える文字など |

- 合計は39,352件で、旧版on・旧版offのどちらとも不一致は0件だった。
- 旧版onだけが止める入力(D5の差)は5,848件だった(組A・B 275件・組C 5,573件)。
  - 組A・Bは`id`と理由の文を1件ずつ、組Cは件数と一覧のSHA-256で、固定した一覧と照らす。
  - 種に関係なく全件で、「旧版offは通り、旧版onの理由が照らし合わせの文」であることを確かめる。逆向き(旧版offが止めて旧版onが通す)は0件だった。1件でも出れば失敗にする。
- 旧版の`raise`は、行の番号ごとに1回以上通す。48か所を通した。到達できない2か所(値のタブ・字下げのタブ。先に別の検査が止める)は、理由つきの一覧で固定する。
- 入れ子の深さの境目は、固定の数を使わない。比較器が、深さ(5・6・7)と6つの形の組ごとに旧版で測り、最後に通る段と次の段の両側を比べる。
- 印の文字列を規則・値・鍵に入れ、拒否の理由に出ないことを確かめる。印を入れて拒否された入力は1,009件だった。
- 比較器自身の検査は18件である。旧版のコピーの1か所を変えた物62個を流し、どれも比較で見つかることも確かめる。
- `[]`と`{}`の入れ子の組は、YAMLの部品の2つ目の直しの前の実行物で差を見つけることを確かめた。固定の種で、組Bの32件と組Cの113件が不一致になった。どれも、旧版onが通してRustが止める差だった。

別の種で流した結果(CIに入れる前の確かめ。2026-12-25・作業機・`--scale 16`・負荷の平均 約25):

| 種 | 件数 | 不一致 | 時間(比較器自身の検査を含む) |
|---|---|---|---|
| 1 | 579,352件 | 0件 | 168.3秒 |
| 2 | 579,352件 | 0件 | 175.4秒 |
| 3 | 579,352件 | 0件 | 167.1秒 |

- 合計は1,738,056件である。組A・B・Eは種で変わらない。種で変わる組C・Dの合計は1,728,000件である。

時間と上限:

- 固定の種の1回は41.3秒だった(比較器自身の検査22.4秒を含む。作業機・負荷の平均 約26)。
- 上限は、比較器の内側の期限が220秒、`build.py`の`R4H2_TIMEOUT`が4分である。
- CIでは、必須ジョブ`r4h`・`r4h-universal`の中で、最初に流す(その後にR4H-3・R4H-1)。新しいジョブは作っていない。`test_native_ci.py`の`R4HConnectionTests`が、順・上限の和・失敗の伝わり方を確かめる。
- Mac実機とLinux arm64での結果と時間は未確認で、PRのCIで確かめる。

YAMLの部品(`workflow-yaml-parser`)の2つの直し(`|`・`>`と、列の中の1組の対応表)は、R4S・S2L・S3Dの比較でも確かめる(手順は、それぞれの節にある)。S3Dの全体の比較は、2つの直しの後に基準の版の容器(Ubuntu 24.04・bash 5.2.21・Git 2.56.1・Python 3.10.11・PyYAML 6.0.3・静的musl)で流し、終了0・1,081秒・外部比較の成功225件だった(2026-12-25)。

### R4H-3の比較

#549の`grants`・`component-policy`・`init-sanitize`(旧`host-check.py`の残りの3コマンド)は、製品CLIへ未登録・未配布の開発用実装である。
[契約と決定](design.md#host-checkのgrantsとcomponent-policyとinit-sanitizer4h-3)、[API](../native/README.md#host-checkのgrantsとcomponent-policyとinit-sanitizer4h-3)を参照する。
比較は2段で行う。移した関数を1つずつ比べる段と、3コマンドを起動して終了コード・標準出力・標準エラー・フォルダが変わらないことを比べる段である。

必要な環境は次のとおり。違えば比較の前か、その場面で失敗にする(飛ばさない)。

- 本家のCPython 3.10.11・PyYAML 6.0.3(`requirements-dev.txt`)・root以外の利用者。旧`host-check.py`と旧`environment-guard.py`のSHA-256も確かめる。
- `git`と、地域設定`en_US.UTF-8`。子の`git`の場面が使う。

```bash
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && cargo build --release --locked -p dev-workflow-cli --example r4h_contract)
<本家 CPython 3.10.11 の python3> -B native/ci/check_r4h3.py \
  --fixture "$CARGO_TARGET_DIR/release/examples/r4h_contract"
```

- 最後の行が`R4H-3: 合格`で、終了コードが0なら合格である。
- 比較器の引数は次のとおり。CIは`--fixture`だけを渡す。
  - `--fixture`(必須): `r4h_contract`の絶対パス。
  - `--seed <数>`・`--scale <倍>`: 組Cの種と件数を変える。
  - `--mutants all`: わざと壊したコピーを、手元だけの分も含めて全部流す。
  - `--no-selftest`・`--only <組の名前>`: 一部だけ流す。終了3で、合格にはならない。
  - `--record`: 旧テストの入力(組A)を記録し直す。手動だけで使う。
- 環境変数`R4H3_SIMULATE_MAC=1`は、LinuxでMacの経路を流す。不一致が無くても終了3で、合格にはならない。

件数(固定の種549。2026-12-25に作業機のLinux x86_64・gnuのreleaseの`r4h_contract`で流した値。B・G(旧テスト)・G(loop)・壊したコピーは、4.57.0で場面を足した後の値。組ごとに固定し、違えば失敗にする):

| 組 | 件数 | 入力 |
|---|---|---|
| A | 224件 | 旧テスト(`scripts/test_host_check.py`)が、対象の関数を直接呼ぶ入力 |
| B | 30,104件 | 手で選んだ境目。旧版のこの範囲の`raise`を、行ごとに1回以上通す。通せない1か所は、理由つきの一覧で固定する |
| C | 46,500件 | 決まった種から作る入力。関数ごとに、結果の種類の件数の下限を固定する |
| D | 3,336件 | 入れ子の深さの境目。旧版で最後に通る段を測り、1段手前から、結果が変わらなくなるまでを比べる |
| E | 1,581件 | 旧guardの`bootstrap`が作った控えを使い、控えの照合と、2つの本体を直接呼ぶ |
| F | 394件 | 失敗の理由の対応表(156件)と、内部readerの戻りの形(238件) |
| G(旧テスト) | 529件 | 旧テストのうち57件を動かし、その中の3コマンドの起動をRustと照らす |
| G(loop) | 422件 | `loop-selftest.sh`の9節から作った148場面。うち11件は、控えを作る段階で止まる場面 |
| G(変化) | 150件 | 控えた後に、設定・部品・リンク・Git設定を変える |
| G(差し込み) | 133件 | 読み取りの途中で、控えかコピーを変える。`SIGINT`も含む |
| G(コピー) | 39件 | コピーだけの書き換え |
| G(標準入力) | 42件 | 大きさ・文字・壊れた形・空のパイプ・待つ間の`SIGINT` |
| G(git) | 51件 | `git`が無い・失敗する・偽の`git`で見る引数と環境。地域設定は空・`C`・`en_US.UTF-8` |
| G(PyYAML) | 54件 | PyYAMLがある旧版(27件)と、無い旧版(27件) |
| G(秘匿・名前・深さ) | 98件 | 印の文字列(42件)・UTF-8でない名前(6件)・3コマンドの深さの境目(50件) |

- 合計は83,657件で、旧版との不一致は0件だった(4.57.0の前は83,569件)。
- コピーだけの書き換えは80件だった。関数の比較が3つの呼び出しに13件ずつ、コマンドの比較が設定13件・部品26件・確認用の値2件である。
- 比較の前提の外は21件(関数12件・コマンド9件)だった。通常の件数に数えない。
- 差を認めた場面は7件だった。閉じた標準入力が1件、PyYAMLが無い旧版の`yaml=`の値が3件、照らし合わせが止める入力が3件である。逆向きの差は0件だった。
- 旧テストの3つのクラスの94件は、全部に置き場がある。関数の比較35件・コマンドの場面57件・理由つきの対象外2件である。割り当ての無い名前は失敗にする。
- `loop-selftest.sh`の9節の139行は、82行を場面に結び付け、57行を理由つきで外した。節の行が増えたり変わったりすれば、失敗にする。
- 比較器自身の検査(`test_r4h3.py`)は38件である。
- わざと壊したコピー(旧版の1か所を変えた物)も流し、どれも比較で見つかることを確かめる。毎回流すのは59個で、手元だけの分を含めると187個である。見逃しは0だった。
- 一部の場面では、旧版のプロセスを使い回す。標準入力の形・起動のしかた・地域設定を変えない場面だけである。使い回した結果は、15件を素の起動と毎回照らす。
  - 深さの境目を見る場面には使わない。旧版は、毎回素の起動で動かす。使い回しに戻れば、比較器自身の検査が失敗する。
  - 使い回すプロセスとのやり取りには、書き込みと読み取りの両方に時間の上限がある。過ぎたらプロセスを止め、場面の名前を付けて失敗にする。

旧テストか、`loop-selftest.sh`の対象の節を変えたら、`r4h_fixtures/r4h3_cases.json`の一覧も直す。

別の流し方の結果(2026-12-25・同じ作業機):

| 流し方 | 件数 | 不一致 | 時間 | 流し終えた時の負荷の平均 |
|---|---|---|---|---|
| 種20261225・`--scale 21`(CIに入れる前の確かめ) | 1,013,569件 | 0件 | 255.8秒 | 約20 |
| 種549・`--scale 3 --mutants all` | 176,569件 | 0件 | 70.3秒 | 約25 |
| 種1 | 83,569件 | 0件 | 52.3秒 | 約27 |
| 種20261225 | 83,569件 | 0件 | 54.5秒 | 約27 |
| `R4H3_SIMULATE_MAC=1`(Linuxでの模擬) | 83,563件 | 0件 | 27.3秒 | 約5 |

負荷の平均が約20以上の回は、同じ作業機で別の重い検査が動いていた。時間は、混み具合で変わる。

Macの件数:

- 固定した値は、4.57.0の版で83,621件である(固定値の和。前の版は、Linuxでの模擬の値で83,563件)。4.57.0の版の実機は未確認である。
- Linuxとの差は、UTF-8でない名前の6件だけである。MacのAPFS(Macのファイルの仕組み)は、この名前の作成を拒む。比較器は、`EILSEQ`で拒まれたときだけ、2つの場面を未実施と記録する。
- 素の旧`bootstrap`は、Macの`/etc`がリンクなので控えを作れない。だから、`/etc`の監視先だけを実パスに替えた旧版で控える。控えに入るコピーは、元のバイト列のままである。
- 旧テストをMacで流した記録は無い。閉じた標準入力・`SIGINT`の時点・時間も、実機では未確認である。

時間と上限:

- 固定の種の1回は、ほかの重い検査が無いとき26.6秒だった(比較器自身の検査2.9秒を含む。作業機・16 CPU・子は7本まで・負荷の平均 約3)。負荷の平均が約25のときは54.5秒だった。
- CPUの時間は、ほかの重い検査が無いとき合計で約194秒、負荷の平均が約25のとき約312秒だった。
- CIのMacでの1回は、194秒を元に約2.0〜6.4分と見積もる(推測)。4 CPUと、手元の2.5〜7.9倍の遅さを仮定した。混んだときの312秒を元にすると約3.3〜10.3分で、長い方は下の上限を超える。
- 上限は、比較器の内側の期限が570秒、`build.py`の`R4H3_TIMEOUT`が10分である。
- CIでは、必須ジョブ`r4h`・`r4h-universal`の中で、R4H-2・R4H-3・R4H-1の順に流す。新しいジョブは作っていない。`test_native_ci.py`の`R4HConnectionTests`が、順・上限の和・失敗の伝わり方を確かめる。
- Mac実機とLinux arm64での結果と時間は未確認で、PRのCIで確かめる。

### R4X-1の比較

#545 の `implement-agent.sh` の引数の検査の区間(1〜714行と725行)は、製品CLIへ未登録・未配布の開発用実装である。
[契約と当てた決定](design.md#implement-agentの引数の検査の区間r4x-1)、[部品と入口](../native/README.md#implement-agentの引数の検査の区間r4x-1)を参照する。

同じ比較器とジョブを、R4X-2(#565)で広げた。この節の件数・時間・上限は、断りが無いものは #545 の時点の記録である。今の値は [R4X-2の比較](#r4x-2の比較)にある。

必要な環境は次のとおり(R4X-2 で足した物は R4X-2 の節)。どれかが欠ければ、比較器は省略せずに失敗する。

- Python 3.10 系と、root 以外の通常利用者。
- C コンパイラ `cc`。比較器が観測用の包み(`native/ci/implement_agent_fixtures/observer.c`)と起動の包み(`launcher.c`)を組む。組めなければ比較全体を失敗にする(R4U・R4R と同じ要件)。
- 範囲 `full`(Linux の既定): 基準の版(Ubuntu 24.04 の bash 5.2.21・coreutils 9.4・sed 4.9・grep 3.11・glibc 2.39)。違う Linux では失敗にする。
  - 日本語の包み(`locales`・`language-pack-ja`・`language-pack-ja-base`。`bash.mo`・`coreutils.mo`・`libc.mo` と `ja_JP.UTF-8`)・`localedef`(比較器が `ja_JP.eucJP` を `LOCPATH` の下に作る)・`strace`(包みの有無の段で `grep` の子の環境を照らす)。
  - 手元では基準の容器(`s3ia-ubuntu2404:local`。`docker run --init` と `--security-opt seccomp=unconfined`)で流す。
- 範囲 `mac`(Mac の既定): `--mac-old-bash <bash 5.2.21 の絶対パス>` を渡したときだけ、旧版と Rust を直接比べる(#583。[手順](#mac-の実機で旧版と比べる583))。
  - 渡さなければ(CI も)、機械に入っている bash に依らず、S3I-A と同じく、Rust の結果を Mac の固定期待 `implement_agent_fixtures/mac_fixed.json` と比べる。下の「Mac の固定期待」を参照する。

リポジトリ直下で実行する。出力先はリポジトリ外に置く。

```bash
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && cargo test --locked -p dev-workflow-cli --example implement_agent_contract -- --skip environment_guard:: --skip host_check::)
(cd native && cargo build --release --locked -p dev-workflow-cli --example implement_agent_contract --target x86_64-unknown-linux-musl)
python3 -B native/ci/check_implement_agent.py --fixture "$CARGO_TARGET_DIR/x86_64-unknown-linux-musl/release/examples/implement_agent_contract"
python3 -B -m unittest discover -s native/ci -p 'test_implement_agent.py'
python3 -B native/ci/implement_agent_mutations.py --fixture <上の implement_agent_contract の絶対パス>   # 変異(手元だけ。cargo が要る)
```

- `--skip` は、実行物が読み込む別の部品のテストを外す指定である。その2つは、`s2e_contract` と `r4h_contract` の行で流す。
- `--fixture` の省略・空・相対パス・不在・実行不能・通常ファイル以外を拒否する。配布済み実行物や PATH へ切り替えない。
- 旧版の sha256(`9486ca07…`)と、使い方の文(`usage.txt`)が旧版の2〜98行と同じことを、最初に照らす。違えば失敗する。
- 旧版と Rust は、同じ絶対パスの作業フォルダ(ケースごとに作り直す)で順に流す。並べて流す数は `-j`(既定は CPU の数)。
- プロセスの止め方と生死の確かめ方は、共通の補助 `scripts/support_proc.py`(#532。「[プロセスの扱いの補助(support_proc.py)](#プロセスの扱いの補助support_procpy)」)を使う。
  - 止めるための送信(時間切れと片付け)は `signal_group(<pgid>, SIGKILL, reap=process.poll)` の1か所(`stop_group`)にまとめた。止め所で試す信号は、`os.kill` でその1つのプロセスへ送り、`reap` を渡さない。
  - 残った観測用の包みと道具の終わりは、`wait_state` と `DEAD_STATES`(`None`・`Z`・`X`)で、1回の読みで決める(`wait_gone`)。
- 比べるのは、終了値(信号で終わればその番号)・stdout・stderr・作業フォルダと保護領域の候補の下の全エントリ(種類・mode・中身・リンク先)・PATH の観測用の包みが記録した道具の起動(argv・環境・fd 0〜2 の種類・信号の扱いと止め・cwd)・止め所の印である。
  - 置き換えるのは、bash の文の先頭の旧版のパス(固定名)と、旧版の bash 自身の訳した行(英語へ戻す。戻せない行は失敗)と、ジョブの知らせの行の pid(伏せて、記録した子の pid と同じかを確かめる)だけ。
  - 境界に届くケースでは、937行の手前で旧版(観測用の `codex`)と Rust の両方を止め、その時点の stdout・stderr と木を比べてから、両方をその場で止める(R4X-2・R4X-3 の節)。
  - 途中で切れる出力(`RLIMIT_FSIZE`)は、故障の無い旧版も流し、2026-11-11 22:26・22:38 の3つの場合で期待を作る。
- 範囲 `full` の段: 20の群(R4X-1 の12と R4X-2 の8)・道具の固定期待(基準の容器で本物の `dirname`・`basename` をもう一度流し、固定期待 `tool_outputs.json` と同じかを確かめる。594件。Rust の再現は、単体テスト `tools_match_the_measured_gnu_outputs` が同じ固定期待と照らす)・起動時に閉じた fd(旧版と Rust をそれぞれの固定期待 `closed_fds.json` で照らす。20件)・止め所の揺れ(止め所のケースの旧版を3回ずつ流し、結果が1通りであること)・包みの有無(包みの無い旧版と結果が同じこと。`grep` の子の環境は strace の記録で照らす)。
- 道具の固定期待 `tool_outputs.json` は、11の地域設定(C・C.UTF-8・ja_JP.UTF-8・ASCII の ja・`LANGUAGE` の並び・`LOCPATH`・ja_JP.eucJP など)と、2つの道具と27の値(54の組)で、本物の `dirname`・`basename` の stdout・stderr・終了値と、使った訳(`coreutils` 32件・`libc` 4件)を持つ。旧版か道具の版が変わったときは、基準の容器で `--write-tool-fixture <出力先>` を流して作り直す(合格に数えない)。
- ケースの一覧(範囲ごと・群ごとの件数と名前の sha256)は `case_lists.json`、Mac で流さないケースと理由は `mac_unperformed.json` に固定する。範囲 `full` のたびに、今の結果から作り直した Mac の一覧と同じかを確かめる。一覧の外の未実施は失敗にする。
  - ケースの一覧は、走っている機械に依らない(Linux でも Mac でも同じ一覧を作る)。機械で分かれるケース(`/dev/full`・日本語の地域設定・`localedef` で作る地域設定など)は、範囲 `full` には常に入れ、範囲 `mac` では Mac で流さない理由で外す。自己検査 `test_case_lists_do_not_depend_on_the_machine` が、Mac に差し替えて作った一覧が `case_lists.json` と同じことを確かめる。
- 最後の行が `合格: <N> 件(未実施 <M> 件)` で、終了値が0なら合格である。部分実行(`--groups`・`--case`)は合格に数えない(終了値3)。
  - 範囲 `full` では、未実施が1件でもあれば不合格にする。`strace` で execve を記録できないときと、`locale -a` に `ja_JP.utf8` が無いときも、不一致として数えて不合格にする。
  - CI の Linux の機種の `implement-agent` では、`build.py` が、比較器の最後の行が `未実施 0 件` であることも確かめる。

範囲 `full` の群ごとの件数(2026-11-27・基準の容器。#545 の時点):

| 群 | 比べた件数 | 境界の印の件数 |
|---|---|---|
| 引数 | 60 | 8 |
| runner と model | 24 | 3 |
| プロンプトのファイル | 116 | 42 |
| --cwd | 61 | 25 |
| 時間 | 33 | 6 |
| --log-file の正規化 | 76 | 28 |
| 候補の解決の始め | 25 | 17 |
| 中止の信号 | 60 | 11 |
| 書き込みの故障 | 130 | 31 |
| bash の起動 | 101 | 16 |
| 地域設定 | 163 | 8 |
| 想定外の失敗 | 8 | 0 |
| 群の合計 | 857 | 195 |

- 結果の行の件数は、群の857件・道具の固定期待594件・起動時に閉じた fd 20件の合計 1471件である。止め所の揺れ(141回)と包みの有無(181件。strace で照らした111件)は、件数の行に出し、結果の行の件数には数えない。
- 2026-11-27 の独立レビューの指摘で足したケース(群の834件から857件へ。23件):
  - 引数: 先頭の `--r4x1-tool`(隠しの引数でないので、旧版と同じく不明な引数になる)。1件。
  - bash の起動: `SHLVL` が `7` と改行・`999` と改行・`7` と CR・`7` と TAB・改行と `7` の5つと、その `-` で始まるプロンプト(`grep` を起動する)版。10件。
  - 中止の信号: 起動時に SIGCHLD が無視のときの、`-` で始まるプロンプトの `grep` の起動・境界まで・`ja_JP.eucJP` の `dirname` の起動(誤りで止まる形と通る形)。4件。
  - 書き込みの故障: 起動した `grep` の出力が `RLIMIT_FSIZE` に当たるケース(上限1000バイト。stderr は、SIGXFSZ が既定の4件はファイル、無視する4件はパイプ。`--help` と `--version`・C と `LANG=ja_JP.UTF-8`・SIGXFSZ の無視の有無)。8件。
    - ジョブの知らせの行が出るのは、`--help` で SIGXFSZ が既定の2件(C・ja)だけである。この2件は、旧版と Rust の両方の stderr に知らせの行がちょうど1つあり、伏せた pid が1つであることも確かめる(`expect_grep_notice`。環境の違いで `grep` が死ななくなったら失敗にする)。
    - この2件は、起動の包みの `--core1` で `RLIMIT_CORE` を1にする。Linux は上限1では core を作らないので、知らせの行に `(core dumped) ` が付かないことが決まる。上限0では、パイプの core_pattern(Ubuntu の apport)へ core を送り、同時に死ぬ数の上限(`core_pipe_limit`。作業機は10)などで `(core dumped)` の有無が揺れた(基準の容器の全体の比較で、旧版だけに付かない回が出た)。`(core dumped) ` の字面と詰めは、Rust の単体テスト `job_notice_line_matches_bash_format` と、比較器の自己検査が確かめる。
    - 残りの6件は、信号で死なない形の確かめである。`--version` の出力(C で409バイト)は1000バイトに届かない。SIGXFSZ を無視すると、`grep -q` は書き込みに失敗しても終了値0で終わり、旧版は先へ進む。
    - SIGXFSZ を無視する4件の stderr は、上限の当たらないパイプで受ける。
      - この4件は、868行の `cd` の失敗の文まで進む。その行の先頭のスクリプトのパスの長さは、旧版と Rust で違う。
      - ファイルで受けると、上限に届く行が根のパスの長さで分かれる。CI の短いパスで、`--help`・C の1件が落ちた(PR #576 の CI。2026-12-25)。
      - stderr の上限は、`境界-FSIZE…` などのケースで確かめる。
- 範囲 `mac` を Linux で試すと(bash 4.0 以上がある Mac と同じ流れ)、`合格: 443 件(未実施 415 件)` だった(Mac の実機では未確認)。bash 4.0 以上が無い Mac の流れは、上の「Mac の固定期待」の模擬で確かめる。
- 変異の一覧(`implement_agent_fixtures/mutations/`。12の群ごとに1つ以上、15件)は、全部で比較器が不合格になった(2026-11-27・基準の容器・117秒。再レビューの直しの後は118秒)。2026-11-27 の指摘で、ジョブの知らせの行(`launch::notify`)を狙う2件(`(core dumped) ` を付ける条件を逆にする・詰めを1つずらす)を足した。
- 時間(基準の容器・16 CPU): 3回で 22.9秒・18.3秒・16.7秒(全部合格)。
  - 差し戻し3の後の3回は 31.6秒・30.5秒・32.1秒、管理担当の1回は 38.3秒だった(全部 `合格: 1471 件(未実施 0 件)`。ほかの作業で混んだ機械)。最長は 38.3秒である。
- CI の時間は、run 46088618352(commit 209bbc4。6ジョブすべて成功)を、時間を測る1回目の run とした。
  - 前の測定の run 45974821589(commit 052a49f)は使わない。Mac の4ジョブが、比較器の不具合(Mac で作ったケースの一覧が Linux の固定と違い、bash 4.0 以上が無いので比べた件数が0件)で途中で落ち、比較の時間を測れていないためである。その run のジョブの時間(最長は Mac x86_64 の implement-agent の110秒。14:34:45Z〜14:36:35Z)を含めても、2倍は5分に収まる。

| ジョブ | 機種 | ジョブの時間 | 比較の工程の前まで | 比較器の全体 |
|---|---|---|---|---|
| implement-agent | linux-x86_64 | 55秒 | 22秒 | 21.3秒 |
| implement-agent | linux-arm64 | 63秒 | 20秒 | 22.5秒 |
| implement-agent | macos-arm64 | 56秒 | 41秒 | 9.3秒 |
| implement-agent | macos-x86_64 | 82秒 | 58秒 | 16.9秒 |
| implement-agent-universal | macos-x86_64 | 89秒 | 68秒 | 11.4秒 |
| implement-agent-universal | macos-arm64 | 44秒 | 32秒 | 6.4秒 |

- Linux の比較の工程(`build.py implement-agent`)は、日本語の包みを入れる時間を含めて31〜41秒だった。
- #545 では、ジョブの上限を、`implement-agent`・`implement-agent-universal` とも5分にした(今は30分と15分。[R4X-3の節](#時間と上限r4x-3))(`check_workflow.py` の `R4X1_TIMEOUTS` と、`native.yml` の `timeout-minutes`)。
  - 決め方は設計どおり、基準の容器の3回の最長と、CI の1回目の run の機種ごとの時間の、最長の2倍を5分単位に切り上げた値である。
  - 最長は、`implement-agent` が82秒(macos-x86_64)、`implement-agent-universal` が89秒(macos-x86_64)である。2倍の164秒・178秒は、どちらも5分に切り上がる。
  - 前の仮の値(30分・20分)は、CI の実測が出る前の値だった。
- 比較器の内側の上限(`build.py` の `implement_agent_timeout`)は、ジョブの上限(`R4X1_TIMEOUTS` の1か所)から、準備の2分(`IMPLEMENT_AGENT_PREPARE_MINUTES`)と余りの1分(`IMPLEMENT_AGENT_SPARE_MINUTES`)を引いて決める。
  - #545 の時点の値は、どちらのジョブも (5 − 2 − 1) × 60 = 120秒だった。
  - 準備の2分の根拠: 比較の工程の前までの最長は68秒(Mac。日本語の包みは入れない)である。Linux は、最長22秒に包みを入れる約16秒を足して約38秒である。どちらも2分に収まる。
  - 「比較の工程の前まで」は、ジョブの始まりから比較の工程の始まりまでの時間である(例: implement-agent-universal・macos-x86_64 は 10:03:09Z から 10:04:17Z までの68秒)。
  - 余りの1分は、比較の後の自己検査(`test_implement_agent.py`。Linux は Mac の経路の模擬を含めて数秒)とジョブの後始末に充てる。
  - 120秒は、比較器の最長 38.3秒(基準の容器)の3倍より長い。CI の比較器の最長は 22.5秒(linux-arm64)である。
  - どちらのジョブも「内側の上限 + 準備 < ジョブの上限」(120秒 + 120秒 < 300秒)になる。`test_native_ci.py` の `test_inner_timeout_plus_preparation_is_shorter_than_each_job_limit` が、この大小と、比較器にそのジョブの内側の上限を渡すことを確かめる。ジョブの上限を変えると、内側の上限も合わせて変わる。
- 完了条件2(CPU の数と同じ数の `python3 -c 'while True: pass'` を背景で動かしたまま5回): 基準の容器(16 CPU。busy loop 16本)で、5回とも `合格: 1448 件(未実施 0 件)` だった(50.3秒・52.1秒・51.3秒・50.4秒・51.5秒。2026-11-27)。終わった後に、起動した16本の pid だけを止めた。
  - 2026-11-27 の指摘の直しの後も、同じ形で5回とも `合格: 1471 件(未実施 0 件)` だった(70.1秒・67.8秒・64.4秒・69.1秒・73.4秒。ほかの作業で混んだ機械)。
  - 再レビューの指摘(ジョブの知らせの2件の `--core1` と確かめ)の直しの後も、5回とも合格だった(68.0秒・69.9秒・55.8秒・55.0秒・52.1秒)。

#### Mac の固定期待(旧版を流さない Mac)

- 2026-11-27 の測定の CI(run 45974821589)では、Mac の4ジョブがすべて落ちた。bash 4.0 以上が無いので比べた件数が0件になり、Mac で作ったケースの一覧も Linux の固定と違ったためである。
- 今は、`--mac-old-bash` を渡さない Mac では、Rust の結果を Mac の固定期待と比べる。置き換えの規則は、旧版との比較と同じ(`compare_sides`)。
- 固定期待は、基準の容器の範囲 `full` で旧版を流した結果だけから作る(Rust の出力は使わない)。範囲 `full` のたびに作り直して、固定したファイルと同じかを確かめる(違えば失敗)。
- #545 の時点では、範囲 `mac` の443件を、固定期待に入れる344件と、理由を付けて入れない99件に分ける。入れない99件は、Mac の未実施として名前と理由を出す。
  - Rust も `grep` を起動するケース(`-` で始まるプロンプトのパス。Mac の BSD の `grep` の結果と起動の記録を、Linux の GNU の `grep` の旧版と照らせない): 98件。
  - `dirname`・`basename` の値が `//` で始まるケース(`//` で始まる値の結果は、POSIX が処理系に任せている): 1件。
  - 入れる条件は、ほかに、途中で切れる出力でないこと・C ライブラリの errno の文が出ないこと(glibc と Mac の libSystem で文が違いうる)。#545 の時点では、この2つに当たるケースは無かった。
  - 旧版が起動する `grep`(`-` で始まらないパス)と `dirname`・`basename`(`-` と `//` で始まらない値)は、Rust が起動しない形なので入れる。起動の記録は、argv と、親が旧版かだけを持つ。
- 固定期待の件数は、群ごとに、引数 60・runner と model 24・プロンプトのファイル 38・--cwd 61・時間 27・--log-file の正規化 29・候補の解決の始め 25・中止の信号 27・書き込みの故障 14・bash の起動 39 である。範囲 `mac` の10の群のどれにも1件以上ある(地域設定と想定外の失敗の群は、範囲 `mac` に無い)。
- #545 の時点の Mac の最後の行は `合格: 344 件(未実施 514 件)` である(未実施は、Mac で流さないケースの414件・固定期待に入れない99件・範囲 `full` だけの段の1行)。測定の CI(run 46088618352)の Mac の4ジョブで、この行を確かめた(Linux の2ジョブは `合格: 1471 件(未実施 0 件)`)。
- 作り方(旧版か道具の版が変わったとき。基準の容器で流す。合格に数えない):

```bash
python3 -B native/ci/check_implement_agent.py --fixture <implement_agent_contract の絶対パス> --write-mac-fixed <出力先>/mac_fixed.json
cp <出力先>/mac_fixed.json native/ci/implement_agent_fixtures/mac_fixed.json
```

- Linux で Mac の流れを確かめる模擬: `R4X1_SIMULATE_MAC=1` を付けて範囲 `mac` を流す。機械を Mac と見なし、旧版を流さない扱いで、Mac の固定期待と比べる。
  - symlink の mode は、機械で違う。Linux は常に0777、Mac は作ったときの umask が効く(比較器の umask 022 では0755)。
    - 比べる前に、固定期待の0777を、その機械で比較器が作った symlink の mode に替える。mode も今までどおり比べる。
    - 模擬は、symlink の mode を0755と読む。替えずに比べると、49件が不一致になる(2026-12-26)。
    - Mac の実機で確かめたこと: 直す前の commit `edcaeef` を流した CI(run 51776518600・`macos-15-intel`・2026-12-26)で、943件中50件が不一致だった。symlink の mode が0755だった49件と、`realpath` が先頭の `//` を消した `bash の起動/PWD[//]` の1件で、模擬の50件と同じである。ほかの893件は一致した。
    - 直した後の commit `f2176215` の中身では、Mac の実機2機種とも `合格: 944 件(未実施 907 件)` で、不一致は0件だった(run 51849644776・2026-12-26。全体は arm64 が26.0秒、x86_64 が55.9秒)。
      - 同じジョブの自己検査は、47件中1件(`test_a_tree_longer_than_the_path_limit_is_read_and_removed`)が落ちた。一時フォルダの `/var` が `/private/var` へのリンクで、実体のパスが8バイト長く、`1532 != 1524` になった。
      - 根を実体のパスで持つ形に直した。Linux では、`TMPDIR` をリンクのパスにして同じ失敗を再現し、直した後の合格を確かめた。
      - 直した後の自己検査は、R4X-3 の流し直しのジョブで、Mac の実機2機種とも合格した(98件中2件は skip。run 52147286834・52147313044。2026-12-28)。
  - 模擬の合格は終了値3で、合格に数えない。最後の行は、#545 の時点で `R4X-1: 模擬の合格(Mac の経路の模擬。Linux の合格でも、Mac の実機の確認でもない): 344 件(未実施 514 件)` だった(2026-11-28・基準の容器・全体1.6秒と3.4秒の2回。作業機の上でも約3秒で合格)。
  - 自己検査 `test_mac_simulation_compares_rust_with_the_mac_fixed` が、模擬が終了値3・不一致0件・比べた件数が0件でないことを確かめる。`R4X1_TEST_FIXTURE` に実行物の絶対パスを渡した Linux だけで流れる(渡さなければ skip)。CI の Linux の `implement-agent` では `build.py` が渡す。CI の比較と自己検査には `R4X1_SIMULATE_MAC` を渡さない。

```bash
R4X1_SIMULATE_MAC=1 python3 -B native/ci/check_implement_agent.py --fixture <implement_agent_contract の絶対パス>   # 終了値3が模擬の合格
R4X1_TEST_FIXTURE=<implement_agent_contract の絶対パス> python3 -B -m unittest discover -s native/ci -p 'test_implement_agent.py'
```

### R4X-2の比較

#565 の `implement-agent.sh` の715〜936行と965〜974行(保護領域の作成から `--dry-run` の終わりまで)は、製品CLIへ未登録・未配布の開発用実装である。
[契約と当てた決定](design.md#implement-agentの保護領域の作成からdry-runまでr4x-2)、[部品と入口](../native/README.md#implement-agentの保護領域の作成からdry-runまでr4x-2)を参照する。
比較器・検査専用入口・CI のジョブは R4X-1 と同じで、群を8つ足した。

必要な環境は、R4X-1 の比較の一覧に次を足す。どれかが欠ければ、比較器は省略せずに失敗する。

- フランス語の包み `language-pack-fr`・`language-pack-fr-base`(#583。群「文字コード」が、訳を道具に任せる形で使う)。`review-agent` の比較には入れない。入れると、`LANGUAGE=fr:ja` の件の旧版の文が変わる。
- 時刻帯のデータ `tzdata` と `tzdata-legacy`(`right/` の地域)。手元の測定は `s3ia-ubuntu2404:local` に2つ(どちらも 2026f-0ubuntu0.24.04.1)を足したイメージで行った。
- 比較の根のフォルダが、`/tmp` と `TMPDIR` の外にあること。旧版が、この2つの下の候補を保護領域に使わないためである。根が `/tmp` の下なら、始める前に失敗する。
- コマンドは R4X-1 の比較の節と同じである。

#### 比べ方

- 旧版の最初の `mkdir` で止める仕組みを、937行の手前の境界の仕組みに替えた(R4X-3 で、Rust の境界の印と終了値99を無くし、両方をその場で止める形にした)。「旧版はファイルを変えない」という確かめは、終わった後の木を両方で比べる形に替えた。
- 読めないフォルダとファイルは、mode を記録してから所有者の権限だけを一時的に足して中を読み、元の mode へ戻す。
- 境界の木は、止まっている間に取るので権限を変えない。0333 の置き場のログは `--dry-run` のケースで比べる。
- 日時と、保護領域の名前の6文字だけを伏せる。伏せる前に、形・範囲・名前が1つに揃うことを確かめる。

#### 件数

範囲 `full` の群ごとの件数(2026-12-27・基準の容器とフランス語の包み。どの群も不一致0件)。「境界の件数」は、937行の手前で止めて比べた件数である:

| 群 | 比べた件数 | 境界の件数 |
|---|---|---|
| 引数 | 60 | 4 |
| runner と model | 24 | 3 |
| プロンプトのファイル | 116 | 14 |
| --cwd | 64 | 6 |
| 時間 | 33 | 6 |
| --log-file の正規化 | 76 | 16 |
| 候補の解決の始め | 25 | 13 |
| 中止の信号 | 208 | 11 |
| 書き込みの故障 | 228 | 3 |
| bash の起動 | 102 | 16 |
| 地域設定 | 704 | 10 |
| 想定外の失敗 | 8 | 0 |
| 保護領域 | 74 | 2 |
| 既定名のログ | 82 | 3 |
| --log-file の置き場 | 83 | 3 |
| 記録と dry-run | 113 | 4 |
| プロンプトの長さ | 17 | 2 |
| 判定 | 58 | 1 |
| 長いパス | 72 | 2 |
| 差し替え | 139 | 7 |
| 文字コード | 530 | 0 |
| 群の合計 | 2816 | 126 |

- 結果の行は `合格: 3430 件(未実施 0 件)` である。群の2816件・道具の固定期待594件・起動時に閉じた fd 20件の合計である。
- 地域設定の270件は、#567(R4X-4)で696件に([R4X-4 の節](#r4x-4の比較))、#583 で704件になった。文字コードの530件は #583 で足した([文字コードの比較](#文字コードの比較583))。下の項の群の件数は、足した時点の値である。
- 結果の行に数えない段: Mac の地域設定の型3件・止め所の揺れ1443回・包みの有無187件(strace で照らした117件)・`BASH_ENV` の関数の有無63件。
- 範囲 `mac` を Linux で、引数なしで流すと、旧版と直接比べて `合格: 1021 件(未実施 1794 件)` になる(2026-12-27)。
- 実装レビューの指摘で9件を足した(群の1762件から1771件へ)。
  - 保護領域の途中を通常ファイルへ替える6件: dry-run の終わり・長いプロンプト・TERM・HUP・INT・固定の失敗(相対の `XDG_STATE_HOME`)。
  - プロンプトを FIFO に替え、書き手を待つ間に TERM・HUP・INT を送る3件。信号の後も待ち続けることを確かめてから、書き手を開く。
- 移った先のフォルダの `getcwd` で決まる値の4件を、2026-12-26 に足した(1771件から1775件へ)。既存のケースの値は変わっていない。
  - 起動時の cwd の親の権限が0000で、`--cwd` が `.` と `sub` の2件。
  - `--cwd` が40段のリンクの1件と、相対の `--prompt-file` の置き場が21段のリンクの1件。
- 起動時の cwd を途中で消したときの3件を、2026-12-26 に足した(1775件から1778件へ)。`getcwd` の失敗の文が、旧版と Rust で全バイト同じことを確かめる。既存のケースの値は変わっていない。
  - `--cwd` が `.` で、708行の `real_dir` が `pwd: error retrieving current directory: …` を出す1件(終了値20)。
  - 868行の相対の `--prompt-file` で、`cd: …` と `pwd: …` の2行が出る1件。
  - `PWD` が `/proc/self/cwd` で、862行と、その失敗の文の中の `pwd -P` が、`pwd: …` を1行ずつ出す1件(終了値20)。
  - 861行の `cd` の文を出すケースは無い。出るのは、起動時のフォルダが在るかの確かめに失敗し、直後の同じ絶対のパスへの `chdir` が成功したときだけである。2つの間に止め所は無い。
- 実体のパスが長いフォルダの72件(群「長いパス」)を、2026-12-26 に足した(1778件から1850件へ)。既存のケースの値は変わっていない。
  - 長さは、根のパスの長さに依らず、決めた値(4094・4095・4096・4097・5000バイト)ちょうどになる。kernel が答えるのは4095バイトまでである。
  - 見る場面: 相対と絶対の `--cwd`・相対と絶対の `--prompt-file`・起動時の cwd。起動時の cwd は、`PWD` の3種(無い・短いリンク・違うフォルダ)と、ログの置き場・相対の `XDG_STATE_HOME`・親の権限(読めない・0000)を組み合わせる。
  - `相対のプロンプト[.dockerenv]` は、容器の根の直下に在る空のファイル `/.dockerenv` と同じ名前を使う。実体を解けないと、そちらを読んで終了値0になる。
  - 比較器の木の取り方と片付けは、フォルダの fd でたどる形に変えた。上限を超える深さの中も比べて、消せる。
- 完了条件3〜8は、比較器の `完了条件N-R4X2` の名前のケース(6件)で毎回確かめる。

#### main とのケース名の突き合わせ

R4X-1 のケースを減らしていないことを、2026-12-25 に確かめた(下の表は、2026-12-26 に79件〈7件と72件〉を足す前の件数)。

- 手順: main `7937d33` の比較器と新しい比較器のそれぞれで `all_cases('full')`・`all_cases('mac')` の `name` を1行ずつ書き出し、並べ替えて `comm` で比べる。

| 範囲 | main | 共通 | main だけ | 新しい一覧 |
|---|---|---|---|---|
| `full` | 857 | 833 | 24 | 1771 |
| `mac` | 443 | 395 | 48 | 1020 |

- `full` の「main だけ」の24件は、全部 `中止の信号/boundary[…]` から `中止の信号/mkdir[…]` への名前替えである。減ったケースは無い。
- `mac` の「main だけ」の48件の内訳:
  - 名前替え18件。
  - Mac の未実施へ移した30件(`-` で始まるプロンプトのパス28件・`grep` の stdout の故障2件)。先まで進むようになり、GNU の道具の文が出るためである。範囲 `full` では今も比べている。

#### 旧版の自己検査(#545 の一覧)との対応

`implement-agent-selftest.sh` の項目のうち、#545 で「R4X-2 で使う」と決めたものを、次のケースで比べる。

| 項目 | 内容 | 比較器のケース |
|---|---|---|
| C1 | ランナーが見つからない | `判定/codexが無い` |
| C2 | 自ホストの拒否 | `判定/CODEX_SANDBOX` |
| E3・E3b | プロンプトの長さの超過と、判定の前に CLI を起動しないこと | `プロンプトの長さ/100001`(起動の記録も比べる)・`…/100001-codexなし` |
| E4b | `--log-file` の置き場を作れない | `--log-file の置き場/外-途中がファイル` |
| E4c | 既定のログ置き場を作れない | `既定名のログ/起動時のcwdの権限[555]`・`既定名のログ/.claudeの権限[555]-reviewsなし` |
| F1 | `--dry-run` は起動しない | `記録と dry-run/完了条件3-R4X2`・`記録と dry-run/model` |
| H2(解決先) | 保護領域が `/tmp`・`TMPDIR`・`--cwd` の下でない | `保護領域//tmpの下`・`保護領域/XDGがTMPDIRの下`・`保護領域/XDGが--cwdの下` |
| H3 | 保護領域を解決できなければ起動しない | `保護領域/全部がファイル`・`保護領域/全部がファイル-境界` |
| H4 | 立っている指標を全部見る | `判定/CLAUDECODE+CODEX_SANDBOX`・`判定/HOST_CLI[複数行]` など |
| I1 | 既定名の番号の空き | `既定名のログ/番号[2番まで]` など10件 |
| I2 | 空白・改行・グロブ文字を含むパス | `保護領域/空白と改行を含むパス`・`記録と dry-run/--cwdが空白と改行`・`--log-file の置き場/改行を含む名`・`--log-file の正規化/値[*]` |
| J | 明示したログのパスに既存のエントリが在る | `--log-file の正規化/既存[symlink]`・`[通常ファイル]`・`[先の無いsymlink]`・`[フォルダ]` |
| K(既定名の置き場) | FIFO か `/dev/null` を指す symlink が先に在る | `既定名のログ/番号[FIFO]`・`既定名のログ/番号[/dev/nullのsymlink]` |
| K(ログのパス) | `NOTE: ログ: <絶対パス>` の1行 | ログを開く全部のケース(stderr を全バイトで比べる) |
| K(ERR のログ) | ログを開いた後の想定外の失敗を、ログにも書く | `差し替え/date[プロンプトを消す]` |
| L | 置き場の経路の symlink と差し替え | `既定名のログ/reviewsがsymlink`・`既定名のログ/.claudeがsymlink`・`--log-file の置き場/途中がsymlink`・`差し替え/pin-mkdir-before:2[symlinkを置く]`・`差し替え/pin-cd-before:3[外のsymlinkへ]`・`差し替え/open-before[置き場を改名してsymlink]`・`--log-file の置き場/外-途中がsymlink`・`既定名のログ/reviewsの権限[555]` など |
| M8・M9 | 起動の前に終わったときのモデルの行 | `記録と dry-run/model`・`判定/codexが無い-model` |

#### Mac の固定期待と未実施

- 作り方と比べ方は R4X-1 の「Mac の固定期待」と同じである。固定期待に、旧版が変えたエントリ(パス・種類・mode・リンク先・中身の sha256)を足した。
- 範囲 `mac` の1021件のうち、944件を固定期待に入れた。#582 で2件(判定・bash の起動)を足し、今は1023件のうち946件である。残りの77件は、Rust も `grep` を起動する76件と、`//` で始まる `dirname` の値の1件で、未実施にする。
- 固定期待の件数(群ごと): 中止の信号145・差し替え104・--log-file の置き場83・既定名のログ81・保護領域70・--cwd 61・引数60・判定58・記録と dry-run 54・bash の起動40・プロンプトのファイル38・--log-file の正規化29・書き込みの故障28・時間27・候補の解決の始め25・runner と model 24・プロンプトの長さ17・地域設定2。想定外の失敗の8件は、範囲 `mac` に無い。
- 範囲 `mac` に入れない1793件の理由(`mac_unperformed.json`):

| 理由 | 件数 |
|---|---|
| 日本語の包みと GNU の地域設定(Mac で用意できない) | 730 |
| 文字コードの群(訳のデータと地域設定を、基準の容器で用意する) | 530 |
| bash 自身の行が出る(文は基準の bash で決まる) | 100 |
| 書き込みの途中で切れる位置が glibc の溜め方に依る | 88 |
| GNU の道具の文が出る | 80 |
| パスの長さの上限が違う(Linux は4096バイト、Mac は1024バイト) | 72 |
| ログを `RLIMIT_FSIZE` で切る位置が、根のパスの長さに依る | 59 |
| `/dev/full` が無い | 47 |
| glibc に固有の時刻帯(`right/`・壊れたファイル・不正な書式) | 33 |
| 罠を張る前の信号の時点を、基準の bash で測った | 19 |
| GNU grep の NUL と8ビットの字の扱いに依る | 10 |
| 起動時に cwd が消えたときの文が glibc に依る | 9 |
| 保護領域の途中がフォルダでない(GNU の `rm -f` は成功し、BSD の `rm -f` は失敗する) | 6 |
| setgid・setuid の付いたフォルダ | 4 |
| 子の環境の表を、基準の bash で測った | 3 |
| 起動時の cwd の親に検索の権限が無いと、Mac の `getcwd` は失敗する見込み(Apple の公開ソース) | 2 |
| リンクが40段(Mac の kernel の上限は32段) | 1 |

- 模擬(`R4X1_SIMULATE_MAC=1`)の最後の行は `… 950 件(未実施 1876 件)` で、終了値は3である(2026-12-27)。
  - 950件は、固定期待の944件と、Mac の地域設定の実測の固定期待のうち、Linux でも選び方が同じ6件である。
  - #582 で固定期待が2件増えた(946件)。足した後の模擬は、不一致が無く `952 件(未実施 1876 件)` だった(2026-12-30)。
  - 1876件は、1793件・77件・範囲 `full` だけの段の1行と、Mac の実機だけで比べる地域設定の5件である。
  - Mac の実機の最後の行は、2機種とも `合格: 955 件(未実施 1871 件)` だった(2026-12-27)。
- 権限5種(0333・0444・0555・0000・0755)の置き場・差し替え・相対の `XDG_STATE_HOME` と固定の失敗か信号との組は、固定期待に入っている。symlink の mode を除いて、CI の Mac(`macos-15-intel`)でも一致した(2026-12-26)。

#### 文字コードの比較(#583)

契約と差の表は [design.md](design.md#文字コードの扱い583) にある。

群「文字コード」の530件の組(件数は比較器が固定する):

| 組 | 件数 | 比べる相手 |
|---|---|---|
| 動かさない21種の文字コード × 3つの形 | 63 | `--dry-run` と付けない起動は、決まった1行・終了値20・起動なし・残る物なし。使い方の誤りは旧版 |
| 同じ形で `--log-file` がある | 21 | 上に、`dirname`・`basename` の1回ずつの起動を足す |
| TCVN5712-1 の使い方の誤り | 53 | 旧版(`0x01` を除く) |
| ISO-8859 系の290・792行 | 56 | `LC_ALL=C` の旧版。件の地域設定の旧版の終了値も照らす |
| ISO-8859 系の普通の件 | 30 | 旧版 |
| `DEV_WORKFLOW_HOST_CLI` の切れた字 + 改行 | 30 | `LC_ALL=C` の旧版(終了値4)。件の地域設定の旧版が0で進むことも照らす |
| `DEV_WORKFLOW_HOST_CLI` の普通の件 | 92 | 旧版。`codex` + 切れた字の件だけは、ログの候補の欄を `LC_ALL=C` の旧版と比べる |
| 切れた字と `\` を含むログの場所 | 136 | 同じ長さで、普通の名前の旧版。変わった名前では旧版を流さない |
| `LC_ALL`・`LC_CTYPE`・`LANG`・`LC_MESSAGES` の組 | 40 | 旧版。上の組に当たる件は、上と同じ形 |
| 訳を道具に任せる | 9 | 旧版(起動の回数・引数・親・標準の入出力も) |

- 群「地域設定」の234件も、448行の所で止まる形と比べる。壊れているか合わない `LOCPATH` のデータの205件と、GBK の29件(旧版も GBK で動く7件・旧版は別の文字コードで進む22件)である。名前は `codeset_cases.json` に固定する。
- TCVN5712-1 の `引数/値なし--runner` の1件は、旧版と Rust の両方の形を全バイトで固定する。
  - 旧版: `ERROR` の1行と、スクリプトの2行目から最後の行の手前まで。
  - Rust: `ERROR` の1行と、使い方の文の全部。`LC_ALL=C` で流した旧版の標準エラーと同じことを、毎回照らす。
- 旧版が終わらない形(切れた字 + `\` の相対の `--log-file`)は、比較器が旧版に流さない。
- 道具の固定期待 `tool_outputs.json` の設定 `fr:ja` は、`xx:ja` に替えた。翻訳ファイルの無い言語の次に `ja` を使う形で、フランス語の包みを入れても変わらないようにするためである。群「地域設定」にも `LANGUAGE=xx:ja` の8件を足した。値は変わっていない。
- 時間(2026-12-27・基準の容器とフランス語の包み): 16 CPU の作業機で72.7秒。CPU を4つに限ると 75.6秒。今は R4X-3 の比較器と同じ上限(1620秒)を分け合い、合計で収まる([R4X-3の節](#時間と上限r4x-3))。

手元だけの測定。台本はリポジトリに入れない。旧版は、時間・メモリ・書き込み先を区切った容器の中で流す。「比べていない」件のうち GBK の分は、旧版が725行の構文の誤りで落ち、台本がその文を読めなかった。下の結果は、最後の版の実行物で2026-12-27に測った(bash の版の行のほかは、bash 5.2.21・glibc 2.39・coreutils 9.4)。

| 測定 | 件の作り方 | 期待 | 最後の版の結果 |
|---|---|---|---|
| 40通りの地域設定 × 232件 | 比較の件を `C` で流し、文と終了値の形が違う物を1件ずつ選んだ190件と、足した42件 | 差の表のほかの差が0件 | 9,280件のうち、表のほかの差は0件。GBK の7件は比べていない |
| 変数の組 3,000件 | 同じ選び方の150件 × `LC_ALL`・`LC_CTYPE`・`LANG` の組20通り | 差の表のほかの差が0件 | 表のほかの差は0件 |
| 版の合わないデータ 2,364件 | glibc 2.17 の `localedef` で作った UTF-8・EUC-JP・ISO-8859-1・GBK の788件 × 変数3つ。標準の置き場は空にする | 差 2・3・6 と、448行より前の文だけの差のほかが0件 | 期待どおり。分類は下の表。GBK の8件は比べていない。合う版の788件は、GBK のほかは直す前の Rust と同じ |
| ログの場所 1,760件 | 切れた字と `\` の並びを含む値 | 渡したとおりの1つの場所に書く | Rust は全部、普通の名前のときと終了値・文・場所が同じ |
| bash の版7つ × 30通り | `DEV_WORKFLOW_HOST_CLI` の切れた字 + 改行 + `codex` | Rust は全部4。旧版は design.md の表 | 期待どおり。旧版が止まり Rust が進む形は0件 |
| 訳の言語 | 13言語 × 148件と、13言語 × 道具の失敗18件(どちらも `LC_CTYPE=C`) | 道具の文の差0件 | 道具の文の差は0件。148件のうち13件ずつは、bash 自身が訳した文が英語でないので、比べていない |

版の合わないデータ 2,364件の分類(変数ごとに788件):

| 分類 | `LANG` | `LC_ALL` | `LC_CTYPE` |
|---|---|---|---|
| 旧版と同じ | 276 | 0 | 589 |
| 448行の所で終了値20(ログは残らない) | 512 | 508 | 124 |
| 448行より前で終わり、標準エラーの文だけが違う(終了値は同じ) | 0 | 248 | 0 |
| 差 2 の形(旧版1・Rust 20) | 0 | 28 | 55 |
| 差 3 の形(旧版0・Rust 4 が8件、ログの候補の欄だけが8件) | 0 | 0 | 16 |
| 比べていない(GBK) | 0 | 4 | 4 |

- 448行で止める枝を外した Rust は、この分類と合わず不合格になる。448行の所で止まる件が、`LANG` と `LC_ALL` で0件になる。`LC_ALL` では、終了値の違う件が95件出る。`LC_CTYPE` の結果は、枝の有無で変わらない。

#### Mac の実機で旧版と比べる(#583)

CI では流さない。Mac の実機と、旧版を動かす bash 5.2.21(gettext つき)が要る。

- bash 5.2.21 は、専用の置き場を指定して組む: `./configure --prefix=<ほかで使わない置き場> CPPFLAGS="-I$I/include" LDFLAGS="-L$I/lib" --with-libintl-prefix="$I"`(`I` は `brew --prefix gettext` の出力)。
  - 組んだ後に、`otool -L ./bash` に `libintl` が在ることと、`strings ./bash | grep share/locale` が専用の置き場を指すことを確かめる。
  - 理由: `--prefix` を付けないと、bash は訳を `/usr/local/share/locale` から探す。Intel の Mac で Homebrew の bash を入れると、そこに訳のファイルが置かれる(実体は `/usr/local/Cellar/bash/5.3.20/share/locale/ja/LC_MESSAGES/bash.mo`)。
  - 訳のファイルがある機械では、旧版の290行の文(`unbound variable`)が日本語になる。違うのは文の言葉だけで、終了値は同じである(5件とも旧版1・Rust 0)。
  - この5件は `LANG=ja_JP.UTF-8` の件で、一覧の英語の文と合わないので、2 の比較が不合格になる。認める形は増やさない。
  - 確かめ(2026-12-27・x86_64): Homebrew の bash を入れた後、`--prefix` なしの bash は同じ5件で不合格、専用の置き場の bash は不一致0件だった。訳のファイルを外すと、文は英語に戻った。

```bash
python3 -B native/ci/check_implement_agent.py --scope mac --fixture <実行物の絶対パス>                                  # 1. 固定期待と比べる
python3 -B native/ci/check_implement_agent.py --scope mac --fixture <実行物の絶対パス> --mac-old-bash <bash 5.2.21 の絶対パス>   # 2. 旧版と比べる
python3 -B native/ci/check_implement_agent.py --scope mac --fixture <実行物の絶対パス> --mac-old-bash <bash の絶対パス> --mac-rm <GNU の rm の絶対パス>   # 3. rm を替える
```

- `--mac-old-bash`: 版が5.2.21でなければ、引数の誤り(終了値2)で止まる。範囲 `full` と模擬では使えない。
  - 範囲 `mac` の1023件のうち920件を、`LC_ALL=C` を足して旧版と比べる。
  - 残りの103件は、地域設定・出力の長さの上限・出力先・信号の時点を件が決めるので、名前と理由を出して未実施にする。
  - Mac の標準の `rm` の差の12件は、[決まった差](design.md#文字コードの扱い583)を一覧 `mac_rm_cases.json` と照らす。
  - 同じ12件を、ほかの地域設定8通りでも流す(96件)。`LC_ALL=C/C` では、Rust だけの `setlocale` の警告の行も固定する。
- `--mac-rm`: 観測用の包みが呼ぶ本物の `rm` を替える。`--mac-old-bash` が無ければ、引数の誤りで止まる。
  - 流すのは `LC_ALL=C` の920件だけで、差を1件も認めない。差が在れば、名前と数を出して不合格にする。
- 一覧は、2機種の実測(2026-12-27)から作った。Rust の出力からは作っていない。`LC_ALL=C` のほかの8通りのうち64組は、測る前に決定から置いた値だった。直した版の実測で、全部が一覧と一致した。
- 自己検査で確かめること: 一覧から1件を抜く・足す・終了値を逆にする・文を欠けさせる・ログの差を足すか消す・残るフォルダを変えると、どれも不合格になる。
  - Linux の CI では、読めないフォルダを消さずに失敗する `rm` のまねで、本物の旧版と Rust を12件 × 3通り(`LC_ALL=C`・`LANG=xx_YY`・`LC_ALL=xx_YY`)流し、一覧と同じ差になることも確かめる。まねを使わなければ、差は0件である。
- Linux での予行(2026-12-27・基準の容器): `--mac-old-bash /usr/bin/bash --mac-rm /usr/bin/rm` は `合格: 919 件(未実施 1897 件)` だった。`--mac-rm` を付けないと、差が無いので、一覧の108組が全部不合格になる。

直した版の Mac の結果(2026-12-27・macOS 15。3 は `rm` を Homebrew の coreutils の物に替えた):

| 回 | 期待する最後の行 | arm64 | x86_64 |
|---|---|---|---|
| 1. 固定期待 | `合格: 955 件(未実施 1871 件)` | 同じ | 同じ |
| 2. 旧版 | `合格: 1015 件(未実施 1897 件)` | 同じ | 同じ |
| 3. GNU の `rm` | `合格: 919 件(未実施 1897 件)` | 同じ | 同じ |

- 2 の結果は、2機種とも、専用の置き場で組んだ bash で1015件を全部流した物である。

リポジトリに入れない台本でも、`LC_ALL=C` のほかの地域設定13通り × 245件(3,185件)を測った(2026-12-27・bash 5.2.21)。245件は、`LC_ALL=C` の919件から終了値と文の形が違う物を1件ずつ選んだ213件と、足した32件(`DEV_WORKFLOW_HOST_CLI` の切れた字など)である。2機種の数は同じで、[design.md](design.md#文字コードの扱い583) に挙げた差のほかは0件だった。

| 地域設定 | 違う件数(1通りにつき) | 内訳 |
|---|---|---|
| UTF-8 の5通り・`LANG=xx_YY`・`LC_ALL=xx_YY` | 46(`LC_ALL=xx_YY` は47) | 差 3 の形20(旧版0・Rust 4 が15、ログの候補の欄だけが5)・792行14・`rm` の12。`LC_ALL=xx_YY` の残り1件は、両方に付く警告の行の数え方 |
| `LC_ALL=C/C` | 245 | Rust だけの警告の行。`rm` の12件を含む |
| `LC_ALL=en_US.ISO8859-1` | 65 | 792行14・`rm` の場面11・道具の起動の数え方40(Rust は自分で消すので `rm` を起動しない。結果は同じ) |
| `LC_ALL=ja_JP.eucJP` | 199 | 448行の所で止まる件と、旧版の `sed` の失敗 |
| `LC_ALL=ja_JP.SJIS`・`LC_ALL=zh_CN.GBK` | 245 | 448行の所で止まる196件と、旧版の構文の誤りで文だけが違う49件 |
| `LC_CTYPE=xx_YY LANG=ja_JP.eucJP` | 200 | 448行の所で止まる196件と、文か `dirname` の起動の回数だけが違う4件 |

#### 自己検査と変異

- 自己検査 `test_implement_agent.py` は79件である(2026-12-27 の76件に、#613 の1件と #621 の2件を足した。76件は、#583 の77件から、境界の印を比べる2件を `test_review_agent.py` へ移し、R4X-3 の1件を足した数)。パスの長さの上限を超える木を取って消せることも見る。伏せ方の誤り(名前が2つ・日時が範囲の外・切れた欄)・境界の木の余分なファイル・0333 のフォルダの中のログの違い・mode の復元・`BASH_ENV` の関数・Mac の固定期待の木の違い・時刻帯のデータの要件・境界の後の変化・Rust が `wc` を起動しないこと・Mac の symlink の mode の置き換えと模擬の読み方を足した。
- `cd -P`・`pwd -P` のパスの解き方は、比較の `bash の起動/PWD[//]` と、単体テスト `physpath_matches_measured_bash` で確かめる。
  - 単体テストの期待値は、bash 5.2.21 と 5.1.16 の `cd -P`・`pwd -P` と、bash 5.2 の `pathphys.c` を組んだ物で測った。
  - 直す前は、musl の実行物では一致し、glibc の実行物では `PWD[//]` が不一致だった。直した後は、どちらの模擬も不一致0件である(2026-12-26)。
- 移った先の `getcwd` は、上で足した4件と、次の単体テストで確かめる。
  - `getcwd_after_a_failed_physpath_is_the_moved_folder`・`getcwd_does_not_need_the_parent_to_be_searchable`・`descended_folder_knows_its_own_path`・`unreadable_folder_is_resolved_by_getcwd`・`relative_prompt_follows_links_over_the_bash_limit`。
  - platform の7件は、Mac の `getcwd`(子プロセスの中で呼ぶ)を、Linux でも Mac でも流す。
    - `getcwd_in_child_finds_the_real_path`: 深いフォルダ・リンク・根・マウント点・消したフォルダの値か失敗の番号を、同じ所で呼んだ本物の `getcwd` と比べる。消したフォルダの番号を比べるのは Linux だけである。
    - `getcwd_in_child_has_the_same_length_limit`: `PATH_MAX` を超えるパス。本物の `getcwd` と同じ結果になる(glibc は値、musl は失敗)。
    - `getcwd_in_child_needs_the_same_permissions`: 読めないフォルダと、親の権限4種。
    - `getcwd_in_child_leaves_nothing_behind`: 1ミリ秒ごとの信号の中で200回呼ぶ。値が正しい・信号の記録が残る・fd と子が残らない・信号の止めが元のまま、を見る。子を作れないとき・スレッドが1つでないか数えられないとき・固定の間は、値を返さずに断ることも見る。
    - `getcwd_in_child_grows_the_buffer_only_when_it_is_too_small`: 2バイトから始めて、足りる大きさまでやり直す。上限でも足りなければ断る。
    - `broken_answer_of_the_child_is_an_error`: 空・種類だけ・長さより短いか長い答え。
    - `child_killed_half_way_is_collected_and_leaves_a_broken_answer`: 途中まで書いて止められた子を回収し、答えを欠けた物として扱う。
  - テストの枠組みは自分のスレッドを作る。だから、テストだけが `test_threads::pretend` で、スレッドの数を差し替える。この口は release の実行物に無い。製品のソースが使わないことは `thread_count_hook_is_used_only_by_tests` で確かめる。
  - `getcwd_failure_after_cd_is_reported_like_bash` は、`getcwd` の失敗の文を見る。期待は、同じフォルダで呼んだ本物の `getcwd` の結果から作る。Mac だけ文が出る見込みである(実機は未確認)。
  - 認めた差は、次の3件で文の全バイトと終了値と、外に何も作らないことを固定する。
    - `getcwd_child_that_cannot_be_made_stops_without_writing`(a): 708行・候補・`--log-file` の接頭辞・868行。どの OS でも流す。
    - `folder_closed_after_moving_stops_on_mac`(b): Mac だけが止まる。Linux では、値を得て続くことを見る。
    - `folder_held_by_fd_stops_when_the_child_cannot_enter`(b。platform): `getcwd` の子と道具の子を、Linux でも Mac の形で流す。
  - `cwd_over_the_path_limit_is_resolved` は、実体のパスが長い `--cwd` で、値を得て続くことを見る。
  - platform の `long_paths_are_built_from_the_parents_like_glibc`(Linux だけ)は、`PATH_MAX` を超えるパスの値と、親の権限(0311・0600・0000)・cwd の権限0600・消したフォルダの失敗の番号を固定する。glibc では、同じ所で呼んだ本物の `getcwd` とも比べる。短いパス・根・マウント点で組み立てた値も、本物と比べる。
- Mac で読めないフォルダの差し替え(2026-12-26 の決定)は、比較のケースに足していない。旧版は元のフォルダを使い続け、Rust は止まるので、固定期待と比べられないためである。次の単体テストで確かめる。
  - platform の3件は、Mac の持ち方を Linux でも流す。Linux では、子のテスト実行物のプロセスの cwd で、スレッドの cwd の代わりをする。
    - `folder_held_by_text_is_checked_by_number_on_every_use`: 相対の名前を使う操作12種(書く・読む・下る・`getcwd`・子の起動・後片付け)を、差し替えの有無と、2つの持ち方で流す。
    - `folder_held_by_text_never_breaks_a_pin`: 固定の間の入れ子・外せないとき・固定する関数が無いとき。
    - `folder_held_by_text_reaches_the_path_limit`: OS の上限ちょうどのパス。
  - `signal_keeps_its_code_and_text_when_the_folder_was_swapped` は、信号で終わる途中に差し替えに気付いても、終了値と文が替わらないことを見る。
  - cli の3件(`unreadable_folder_swapped_while_making_folders_stops`・`folder_swapped_after_going_back_stops`・`replaced_folder_is_not_taken_for_a_missing_one`)は、止まる文と終了値と、差し替え先に何も起きないことを見る。前の2件は、Mac では止まり、Linux では旧版と同じく元のフォルダを使う。
- 変異は61件である(R4X-1 の15件と、R4X-2 で足した35件と、#583 で足した8件と、#613 で足した3件)。
  - #613 の3件は、使い方の文の警告を、文の後に書く・書かない・前と後に2回書く、である(`v1`〜`v3`)。
  - #583 の8件は、止める枝を外す・データの問題で止めない・止める所をログの後に移す・`LC_CTYPE` が無いときに `LANG` を見ない・`DEV_WORKFLOW_HOST_CLI` を旧版と同じ分け方にする・ISO-8859 系で後始末をしない・ASCII の字を全部 `?` にする・ログを開く場所だけを別の値にする、である。
  - 2026-12-27 に、58件を何回かに分けて基準の容器で流し、全部で比較器が不合格になった。8件の不一致の数は、順に 69・205・69・10・30・153・9・64 件だった。
- #565 の時点の50件の記録: 34件目の `s5-moved-getcwd`(移った先の `getcwd` を `realpath` に戻す)は、2026-12-26 に単独で流し、`--cwd` の64件のうち2件が不一致になった。ほかの48件は、2026-12-25 に基準の容器で通しで流し、全部で比較器が不合格になった(ビルドを含めて8分27秒)。
  - 35件目の `s6-long-getcwd`(移った先の長いパスを組み立てない)は、2026-12-26 に単独で確かめ、群「長いパス」の72件のうち31件が不一致になった。一覧に入れていないが、起動時の cwd の分を外すと51件が不一致になった。
- 翻訳ファイルを探す順は、変異の一覧に入れず、使い捨ての容器で手で確かめた(2026-12-25)。
  - 手順: 容器の訳は、後に探す `/usr/share/locale-langpack` にある。root が、先に探す `/usr/share/locale/ja/LC_MESSAGES/coreutils.mo` に違う訳を置く。その後、root 以外の利用者で「地域設定」の群を流す。
  - 結果: その時点の270件が一致した。探す順を逆にした Rust では、10件が不一致になった。
  - 一覧に入れない理由: 訳を置くには root が要り、比較器は root 以外で流すためである。

#### 時間と上限

- 比較器の全体(基準の容器・16 CPU・ほかの作業で混んだ機械): 3回で42.8秒・43.0秒・41.8秒だった。どれも合格である。
- CPU を4つに絞ると109.5秒、Mac の模擬を2つに絞ると13.0秒だった。どちらも合格である。
- #565 では、ジョブの上限を、`implement-agent` は5分から10分に上げ、`implement-agent-universal` は5分のままにした。今は30分と15分である([R4X-3の節](#時間と上限r4x-3))(`check_workflow.py` の `R4X1_TIMEOUTS` と `native.yml`)。
  - 比較器の内側の上限は、ジョブの上限から準備の2分と余りの1分を引いた値で、このときは420秒と120秒だった。
  - `implement-agent` の根拠: CI の Linux の実行機と同じ4 CPU で109.5秒かかり、2倍の219秒は、前の内側の上限120秒に収まらない。
  - `implement-agent-universal` の根拠: 模擬の13.0秒の2倍は、120秒に収まる。
  - `implement-agent` の Mac 2機種の比較器の全体は、CI で26.0秒(arm64)と55.9秒(x86_64)だった(run 51849644776・2026-12-26)。
  - Linux のジョブと `implement-agent-universal` の CI の時間は未確認である。PR の CI の1回目で測り、R4X-1 と同じ決め方(最長の2倍を5分単位に切り上げ)で見直す。
- 止め所の揺れ: CPU を回し続ける処理を8本動かしたまま、`--stability 20` を1回流した(2026-12-25・基準の容器)。旧版を420の地点・入力の組で20回ずつ、計8400回流し、どの組も結果は1通りだった。全体は217.3秒で、比較も合格した。
  - これはレビューの直しの前(`合格: 2376 件` の時点)の記録である。その後に足した11件の止め所のケースは、この20回ずつの確かめを流していない。
  - 揺れた地点が無いので、2026-11-12 06:58 の追加の決定2(出た結果のどれかを許す)は使っていない。
- 完了条件2: 同じ8本を動かしたまま、2026-12-25 のソース(`合格: 2385 件`)を5回続けて流し、5回とも `合格: 2385 件(未実施 0 件)` だった(2026-12-25・基準の容器。64.9秒・60.1秒・56.1秒・54.4秒・72.5秒)。
  - レビューの直しの前にも同じ形で5回流し、5回とも `合格: 2376 件(未実施 0 件)` だった(93.8〜106.4秒)。このときは、変異の確かめと `cargo test` も同じ機械で動いていた。
  - 終わった後に、起動した8本の pid だけを止めた。
- 自己検査の負荷の確かめ: Mac の経路の模擬の自己検査(`StageTest.test_mac_simulation_compares_rust_with_the_mac_fixed`)を、`scripts/stress-tests.py` の `--dir native/ci --repeat 100 --jobs 8 --load 8` で流し、100回とも合格した(2026-12-25・基準の容器・251.0秒)。
  - `/tmp` の下では比較器が始まらない。`R4X1_WORK` に `/tmp` の外のフォルダを、`R4X1_TEST_FIXTURE` に実行物の絶対パスを渡す。

### R4X-3の比較

#566 の `implement-agent.sh` の937〜964行と975〜1054行(ヘルプ照合から後)は、製品CLIへ未登録・未配布の開発用実装である。
[契約と当てた決定](design.md#implement-agentのヘルプ照合から後r4x-3)、[部品と入口](../native/README.md#implement-agentのヘルプ照合から後r4x-3)を参照する。

比較器は2つに分かれる。

| 比較器 | 見る範囲 |
|---|---|
| `check_implement_agent.py`(R4X-1・R4X-2) | 937行の手前まで。`--dry-run` を付けない起動は、937行の手前で両方を止め、その時点の木・stdout・stderr を比べる |
| `check_implement_agent_run.py`(R4X-3) | 最後まで。上の比較器で途中で止めている126件も、成功する台本で最後まで流す |

必要な環境は、R4X-1・R4X-2 の比較と同じである。偽のランナー `native/ci/implement_agent_run_fixtures/runner.c` も `cc` で組む。実際のホストの CLI は呼ばない。

```bash
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && cargo build --release --locked -p dev-workflow-cli --example implement_agent_contract --target x86_64-unknown-linux-musl)
f="$CARGO_TARGET_DIR/x86_64-unknown-linux-musl/release/examples/implement_agent_contract"
python3 -B native/ci/check_implement_agent.py --fixture "$f"
python3 -B native/ci/check_implement_agent_run.py --fixture "$f"
R4X1_TEST_FIXTURE="$f" python3 -B -m unittest discover -s native/ci -p 'test_implement_agent*.py'
python3 -B native/ci/implement_agent_mutations.py --set run --fixture "$f"   # 変異(手元だけ。cargo が要る)
```

- 最後の行が `合格: <N> 件(未実施 0 件)` で、終了値が0なら合格である。`--groups`・`--case`・`--part` を付けた部分実行は、合格に数えない(終了値3)。
- `-j` は用意(CPU を使う所)を同時に行う数、`--wide` は待っているケースを含めて同時に流す数である。
- 変異の道具の引数は、[R4X-5 の節](#変異の流し方582)に書く。

#### 比べ方(R4X-3)

- 比べる物: 終了値・stdout・stderr・残るファイル・ログの全バイトと、偽のランナーの記録である。
  - 偽のランナーは、起動のたびに、引数・環境・cwd・開いている fd とその実体・信号の扱い・親とグループの番号・始めの時刻を記録する。
  - 配置・起動の包み・伏せ方・木の比べ方は、R4X-1・R4X-2 の比較器から import して使う。
- 道具の起動: `date`・`sleep`・`pkill`・`wc`・`tr`・`cat`・`cut` の包みを `PATH` に置く。Rust が起動するはずの無い道具を起動したら不合格にする。
- 残ったランナー: 終わった後の偽のランナーと孫を両方で数える。Rust の方が多ければ不合格にする。残った物は、記録した番号だけを止める。
  - Rust が `sleep`・`cat` などの代わりに置く子も、待ちの印に書かれた番号で数える。番号の使い回しで間違えないように、本体のセッションに居ることも見る。
  - 本体だけが死ぬ形では、プロンプトの FIFO の書き手の終わり方(全部書けた・読み手がいない・読まれない)と、標準入力の書き手がすぐ終われるかも比べる。

時間に頼るケースは、時間で待たず、印で合図する。

- 走行中の信号は、偽のランナーが信号の扱いと孫を用意した後に書く印を見てから送る。
- 5秒の待ちの間の信号は、「待ちに入った印」を見てから送る。旧版の側は `sleep` の包みが、Rust の側は止め所の呼び返しが書く。旧版は、bash が子の待ちに入って眠っていることも確かめてから送る。
- 用意が間に合わない回は、合格にも不合格にも数えない。両方を長い期限(3 → 6 → 12秒)でやり直し、回数を出す。最後まで間に合わなければ失敗にする。
  - 固定期待の `mac_fixed.json` は、そのケースの最初の期限(多くは3秒。5秒と11秒もある)で作った物なので、エラーの文とログにその秒数を持つ。やり直した回の結果は、秒数を最初の期限へ読み替えてから照らす(`at_first`。#620)。当てる所は、Mac の比較と、Linux の全件で `mac_fixed.json` を確かめる所と、2つの比較器が旧版だけを流す所である。
    - 読み替えるのは、その回に渡した期限と同じ秒数だけである。製品が違う秒数を出せば、不合格になる。やり直した回に最初の期限の秒数(例: 6秒で流した回の「3 秒」)が出ていても、渡した期限ではないので不合格になる。
  - 遅れが測れない回、つまり Rust の側だけが信号や期限を待たずに終わった回は、やり直さずに不合格にする。
    - 信号を送る側(比較器)の遅れは、次の信号を送れるかを見た時刻をすべて控えて測る(`missed`。#622)。
    - 信号を送る前に終わった回のうち、段の期限か5秒の待ちを使い切った回は、今までどおりやり直す。ほかの回をやり直すのは、次の3つがすべて当てはまるときだけである。
      - 偽のランナーが、本体に `TERM` で止められずに、自分で終わった。
      - 本体が、それまで待っていた。道 2 では、本体が書く最後の待ちの印で見る(1秒の待ちの印なら、その1秒に待ちが長引く分の0.3秒を足した時刻。道具の代わりの子の印なら、書いた時刻。その時刻が、偽のランナーの終わりより後である)。道 1 には待ちの印が無いので、比較器が本体の終わりに気づいた時刻で見る。
      - 用意の印の後に、見回りが続けて止まった時間が、信号を送れる窓以上である。`起動時に無視…-道2` の窓は、短いときで0.5秒である。窓が何度も来る回では、止まらない見回りが「1秒 + 窓」続いていれば、送れたはずなのでやり直さない。
    - 次の形では、本体が早く終わる誤りと比較器の遅れが重なった回を、やり直すことがある。遅れの無い回でも同じ誤りが起きれば、不合格になる。
      - 道 1: 見回りが止まると、本体の終わりに気づく時刻も遅れる。
      - 道 2: 最後の1秒の待ちの途中で本体が落ちた形と、その待ちの終わりから0.3秒以内に偽のランナーが終わった形は、本体がまだ居たと数える。
  - やり直した回は、側と理由の種類ごとに `やり直した理由:` の行へ数を出す。
- 期限の下限(期限より前に止めない)は両方で、上限(用意の印 + 期限 + 5秒 + 余り)は Rust だけで確かめる。余りは、5秒と期限の1割の大きい方である。
  - 道 2 では、1秒の待ちの回数でも確かめる。期限の回数より少ないか、ランナーを見つけた後の回数が期限の回数より多ければ、不合格にする。秒数の余りに隠れる「期限が2倍」のような誤りを見つけるためである。
  - 上限だけを超えた回は、ほかのケースが終わった後に1回だけ流し直す。もう一度超えたら不合格にする。
- `TERMの後始末` のケースでは、TERM の罠の中で動く短い後始末の子が、止められずに終わるかを見る。
  - 旧版でも、`pkill` が速く起動すると、この子は止められる。だから、旧版で止められた回と、Rust で15ミリ秒以上生きてから止められた回は、結果の決まらない競り合いとしてやり直す。15ミリ秒より短ければ不合格にする。
  - 後始末の子を TERM の前から置く形も流す。この形なら、直接の子へすぐに TERM を送る誤りを必ず見つけられる。
- `孫がsetpgidで、ランナーは走り続ける` のケースでは、直接の子が、KILL を待たずに TERM で終わることを両方で確かめる。ランナーが先に終わる形では、旧版の `pkill -P` も空振りするので、違いが見えない。

#### 件数(R4X-3)

範囲 `full` の群ごとの件数(2026-12-27・基準の容器。どの群も不一致0件):

| 群 | 件数 | 主な入力 |
|---|---|---|
| 引き継ぎ | 126 | R4X-1・R4X-2 の比較で途中で止めているケースの全部 |
| 引き継ぎ(道 2) | 102 | 上のうち、道 2 でも意味が変わらない物 |
| ヘルプ照合 | 83 | 1回目・2回目・2つに分かれる・語の境目・日本語の隣・時間切れ |
| プローブ | 58 | 終了値・空の出力・モデルと版の読み取り |
| 本実行 | 83 | 生出力・終了値・信号・core・プロンプトの形 |
| 時間切れ | 72 | 2つの道 × プローブと本実行 × TERM の受け方・孫・137と143 |
| 走行中の信号 | 205 | 送り先(本体だけ・グループ)× 2つの道 × 段 × 信号・2回目の信号・罠の無い信号(自分で終わるランナーの1件を含む。#582) |
| 本体の SIGKILL | 10 | 道 1 は期限で止まる。道 2 は残る。5秒の待ちの間に死んでも、本体の標準入力の書き手を待たせない |
| 起動 | 144 | fd・環境・`timeout` の故障・大きい秒数・起動の失敗・2進のファイル |
| 走行中の差し替え | 98 | ログ・プロンプト・`--cwd`・起動時の cwd・保護領域。プロンプトが FIFO で、`wc`・`tr`・`cat` の段の途中で本体だけが死ぬ形(書き手がすぐ書き終わる形と、約3秒開いたままの形)。パスに `:` があるプロンプトと `raw.txt` を、`cat` の前に消すか読めなくする形 |
| 同じファイル | 58 | 走行中のランナーが、保護領域の `raw.txt`・`raw.err`・`probe.txt`・`probe.err` を、ログか標準出力のファイルへの symlink・ハードリンクに替える形。成功・失敗・出力なし・中止・時間切れ・想定外の失敗 |
| 大きい入力 | 19 | 32 MiB のヘルプ・プローブの出力・穴あきのプロンプト。読む区切り(65,536バイト)をまたぐ語 |
| 書き込みの故障 | 102 | `/dev/full`・閉じたパイプ・`RLIMIT_FSIZE`・保護領域を消せない |
| 地域設定 | 79 | `cat`・`wc`・`cd`・起動の失敗・知らせの行・`dirname` の出力の NUL(#582) |
| 止め所の信号 | 27 | 設計の止め所の表の地点 × TERM・HUP・INT と差し替え |
| 文字コード | 1820 | 動かす文字コード(UTF-8・ASCII・EUC-JP・ISO-8859 系)。#583 |
| 知らせの行 | 350 | 自分を信号で死なせる偽の道具(`grep`・`dirname`・`basename`・`mktemp`・`wc`・`cat`・`rm`)× 6つの信号 × 罠の状態。前面の道具を待つ間に INT・TERM・HUP が届く形。`mktemp` が終わる直前に、罠の無い USR1・ALRM が届く形。中止の TERM を受けたランナーの死に方。`cat` と `rm` が大きさの上限で死ぬ形 |
| 置き場の字 | 9 | `--log-file` の置き場の名前の `\`(下の「切れた字」の対照) |
| 完了条件 | 8 | Issue の完了条件3〜5・7を2つの道で |
| 合計 | 3453 | |

- 群「同じファイル」と「大きい入力」は、書けるファイルの大きさに上限を付けて流す(4 MiB と 64 MiB。`RLIMIT_FSIZE`)。コピーが終わらない誤りがあっても、ディスクを使い切らずに不合格になる。旧版は上限に届かない。
- 「大きい入力」の9件では、Rust の本体の常駐メモリの最大が 16 MiB を超えたら不合格にする。
  - 測るのは、本実行のランナーの用意の印を見た後の `/proc/<番号>/status` の `VmHWM` である。子を回収するときの `ru_maxrss` は、起動した Python の大きさを含むので使わない。
  - Linux だけで測る。`RLIMIT_AS` は使わない(2026-11-12 00:42 の決定)。
  - 改行の無い大きいプローブの出力は入れていない。旧版の `read` も1行をためる。
  - 直す前の Rust は、ヘルプで約34 MB、プロンプトで約101 MB だった(2026-12-27)。「同じファイル」は58件のうち44件が不一致だった。
- 完了条件6(本体の SIGKILL)は、群「本体の SIGKILL」で確かめる。
- 結果の行に出す件数は、ほかに「290行の認めた差」がある。`C` の旧版と比べた件数で、126件に固定した。違えば不合格にする。
- 「知らせの行の認めた差」の件数も出す。旧版と Rust の行を両方固定し、種類ごとの件数を固定した。違えば不合格にする。種類と理由は[設計](design.md#implement-agentのヘルプ照合から後r4x-3)の「知らせの行」にある。
  - stderr の行: 何も消さない8・一部を消す8・`raw.err` を残す8・`(core dumped)` の付く形4。
  - 残った `raw.err` の全文: 何も消さない11・`raw.err` を残す11・`(core dumped)` の付く形4。
  - 中止と重なる形の stderr の行: `cat` の間の中止4・`rm` の間の信号16・`rm` が送る信号4。
  - 中止と重なる形の `raw.err` の全文: 走行中の中止10・`rm` の間の信号9。
- 信号と道具の終わりが重なる形は、順番が決まる物だけを比べる。包みが止まった印を見て信号を送り、`kill` が戻ってから道具を進めるか、偽の `rm` が本体へ信号を送ってから自分を死なせる。
  - 偽の `rm`・`mktemp` が信号を送ってから終わる20件は、CPU 1つと SCHED_BATCH(起こされた処理が、走っている処理を押しのけない設定)で流す。本体が信号に気付く前に道具が終わる順になり、その順でだけ出る見落としを見つけられる。
  - 1組だけを何回も流すときは `--case <組の名前> --repeat <回数>` を付ける。組ごとに、不一致の回数と、知らせの行が出た回数を出す(合格に数えない。不一致があれば終了値1、無ければ3)。
  - `(core dumped)` の付くケースは、コアの上限を明示し、1件ずつ流す。同時に流すと、カーネルの `core_pipe_limit` を超えて付記が消えることがあるためである。
- 「切れた字の置き場」の48件は、合計に入れない。旧版は流さず、Rust だけを固定した期待値と比べる。旧版の結果は毎回同じとは限らないためである。範囲 `full` だけで流す。
- 「文字コード」の群で、未設定の地域設定(文字コードは `C` と同じ ASCII)と、ISO-8859-1 のほかの ISO-8859 系は、ヘルプ照合・想定外の失敗・ふつうの入力の46件ずつだけを流す。
  - 理由: 旧版だけを226の入力 × 20通りの地域設定で流し、ほかの入力の結果が文字コードで変わらないことを確かめた(2026-12-26)。
- 作らなかったケース: 中止の間に stderr が書けないもの4件(閉じたパイプ・`/dev/full` × 2つの道)。
  - 理由: `NOTE: ログ: …` の行を stderr へ書けずに終了値20で止まり、本実行まで進まない。中止の信号を送る所が無い。止まることは `書き込みの故障/成功-stderrdevfull` などで比べている。
- ケースの一覧は `case_lists.json`、R4X-1・R4X-2 の126件の名前は `inherited.json` に固定する。違えば失敗する。
  - 旧版かケースを変えたときは、基準の容器で `--write-case-lists <出力先>`・`--write-mac-fixed <出力先>` を流して作り直す(合格に数えない)。
- R4X-1・R4X-2 の道具の固定期待 `tool_outputs.json` は、Rust が引く訳の一覧を持つ。`cat` の「同じファイル」の文を足したので、作り直した。訳が1つ増え、594件の測定値は変わらない。
- R4X-1・R4X-2 の比較器のケースは減らしていない。範囲 `full` と `mac` の名前(合わせて2,875行)が、変える前の比較器と同じことを確かめた。最後の行は、#566 のブランチ(#583 を取り込む前)では `合格: 2464 件(未実施 0 件)` のままだった。今は3430件である。

#### 旧版の自己検査(#545 の一覧)との対応(R4X-3)

`implement-agent-selftest.sh` の項目のうち、#545 で「R4X-3 で使う」と決めたものを、次のケースで比べる。

| 項目 | 内容 | 比較器のケース |
|---|---|---|
| A1・A2 | 必須の引数だけ・任意の引数の全部での成功 | `完了条件/3-道1`・`引き継ぎ/…`・`本実行/--model[ふつう]`・`時間切れ/実行の期限が長い-道1` |
| C3 | ヘルプに書き込みのフラグが無い | `ヘルプ照合/空`・`ヘルプ照合/フラグだけ`・`ヘルプ照合/値だけ` |
| C4 | 下の命令のヘルプにだけ出る | `ヘルプ照合/2回目で見つかる` |
| C5 | ヘルプが応答しない | `ヘルプ照合/時間切れ-1回目-道1` など4件 |
| D1 | プローブは読み取り専用、本実行は書き込み。cwd は `--cwd` | `完了条件/3-道1`(2つの段の引数と cwd の記録を比べる) |
| D2 | ログに判定・コマンド・cwd・生出力が残る | 全部のケース(ログを全バイトで比べる) |
| D3 | プローブの失敗・空の出力・無応答 | `プローブ/終了値1`・`プローブ/空の出力-道1`・`時間切れ/probe-TERMを無視-道1` |
| E1・I3 | 本実行の失敗・成果を残した失敗 | `本実行/終了値1`・`本実行/生出力[改行なし]-失敗` |
| E2 | 本実行の時間切れ | `時間切れ/run-TERMで終わる-道1` |
| E5 | TERM を無視するランナーの時間切れ(2つの道) | `完了条件/4-道1`・`完了条件/4-道2` |
| H1 | 走行中の TERM・HUP・INT で、ランナーを残さない | 群「走行中の信号」・`完了条件/5-道1`・`完了条件/5-道2` |
| H2(残り) | 生出力を本実行から偽造されない | `走行中の差し替え/raw.txtを先に置く`・`走行中の差し替え/raw.txtを消す` |
| K(走行中の差し替え・差し替えの照合) | ログのパスを替えても、開いたファイルに書き、NOTE を出す | `走行中の差し替え/ログ[symlink]-run`・`ログ[ハードリンク]-run`・`ログ[fd7のsymlink]-run`・`止め所の信号/block-catでログを改名` |
| K(ERR の生出力) | 本実行の後の想定外の失敗でも、生出力を残す | `書き込みの故障/成功-stdoutdevfull`・`走行中の差し替え/raw.txtを消す` |
| K(ERR の行数) | サブシェルの中の失敗を1回だけ報告する | `走行中の差し替え/プロンプト[消す]` |
| K(子プロセスに渡す fd) | ログの fd を渡さない | `起動/fd-道1`・`起動/fd-道2`・`完了条件/7-道1`・`完了条件/7-道2` |
| M1〜M4・M6・M10 | モデルと版の読み取り | `プローブ/読み取り[stderrの両方]`・`[stdoutの両方]`・`[値なし]`・`[制御文字]`・`[C1]`・`[201字]`・`[stderrが先]` |
| M5 | `--model` を渡したとき | `プローブ/--modelあり` |
| M7 | プローブが失敗しても読む | `プローブ/失敗でも読む` |
| M11 | プローブの間の中止 | `走行中の信号/本体-道1-probe-TERM-終わる` |
| M12 | 想定外の失敗でも、結果の行より前に1回だけ書く | `走行中の差し替え/プロンプト[消す]` |

#### Mac の固定期待と未実施(R4X-3)

- bash 4.0 以上が無い Mac では、基準の容器の旧版から作った固定期待 `mac_fixed.json` と比べる。3453件のうち501件である。ほかに、下の「Mac だけの差」の6件がある。
- 固定期待の件数: 文字コード190・走行中の信号105・引き継ぎ(道 2) 91・時間切れ35・起動32・ヘルプ照合11・本実行10・プローブ8・本体の SIGKILL 6・知らせの行6・完了条件3・書き込みの故障2・走行中の差し替え2。同じファイル・大きい入力・地域設定・止め所の信号・置き場の字は無い。
- 本体が死んだ後の標準入力の書き手の終わり方は、Mac では比べない(終了値・残る物などは比べる)。
- `rm -rf` の失敗の行(`rm: cannot remove …`)の並びは、Mac の固定期待では名前の順にそろえて比べる。消す順はフォルダを読む順で、ファイルシステムが決めるためである。行の数と字面は全部比べる。Linux で旧版と Rust を比べるときは、並びも比べる。
- 「Mac だけの差」の18件は、合格にも未実施にも数えない。`Mac だけの差として認めた形(…): <数> 件(不一致 0 件)` の行を、書き先が標準出力の12件とログの6件に分けて出す。内容は[設計](design.md#mac-だけの差r4x-3)にある。
  - ログの6件: 群「同じファイル」の道 2 の6件である。Linux では、3453件の中で旧版と比べる。Mac の期待は、`mac_fixed.json` の `itself` に置く。
    - どの件が当たるかは、旧版の `cat` の読むファイルと書き先が同じかを包みが記録して決める。名前と数が固定と違えば不合格にする。
    - Mac で比べる件の全部を測り、当たるのはこの6件だけだった(2026-12-28)。R4X-1・R4X-2 の件は、出力の `cat` まで進まない。
    - ログの前の中身が1回だけ残ることも確かめる(Linux も同じ)。
  - 標準出力の12件: `raw.txt` か `probe.txt` を、標準出力と同じファイルに替える形である。合計の3453件には入れない。シンボリックリンクとハードリンク × 6つの形で、どれも道 2 である。
    - 文を出して終了値20になる3つ: 始めから中身がある・その失敗・位置0。
    - 文を捨てて続ける3つ: 中止(TERM。終了値143)・プローブの失敗(終了値6)・想定外の失敗(プロンプトが無い。終了値20)。
    - 想定外の失敗は、プローブの間に `raw.txt` を替え、プロンプトを消して作る。本実行の前に止まるので、299行の `cat` だけを通る。
    - 中止の信号は、ランナーの用意の印と、本体が待ちに入った印の両方を見てから送る。
    - 負荷の下の繰り返し(2026-12-28。作業機で、CPU を使い続ける処理を32本足した。基準の容器): Linux の比較を15回、Mac の模擬を10回流し、25回とも12件が一致した。やり直しは0回だった。
  - 標準出力の12件の期待は `mac_same_file.json` に固定する。名前・数・結果のどれかが違えば不合格にする。作り直すときは、基準の容器で `--write-mac-same <出力先>` を流す(合格に数えない)。
  - Linux の範囲 `full` では、旧版・Rust・固定期待の3つを比べる。Mac とその模擬では、旧版を流さない。
  - 生出力の中身が、元の大きさと中身のままであることも確かめる。Linux の「同じファイル」の8件でも、同じことを確かめる。
  - 日本語と EUC-JP の2件は、Mac では流さない(道 1 の未実施に入っている)。文字コードが UTF-8 でも ASCII でもない形で、Mac の Rust が本物の `cat` を起動しないことは、単体テスト `mac_never_starts_the_real_cat` で確かめる。Mac の枝を Linux でも流せる。
- 旧版を Mac で流さないための確かめ: 「同じファイル」と「Mac だけの差」のケースで、Mac か大きさの上限なしで旧版を流そうとすると、起動する前に不合格にする。今の Mac の範囲では、旧版を1件も流さない。
- 不一致のときは、違ったファイルの中身(2,048バイトまで)と、ランナーの起動の記録と、`PATH` の要素ごとの `codex` の実体を出す。合否は変えない。
- Mac で流さない2946件の理由(`mac_fixed.json` の `unperformed`):

| 理由 | 件数 |
|---|---|
| 道 1(GNU の timeout が Mac に入っているとは限らない) | 2732 |
| 日本語の包みと GNU の地域設定(Mac で用意できない) | 68 |
| ログに bash か GNU の道具の文が出る(基準の版) | 39 |
| bash 自身の行が出る(文は基準の bash 5.2.21 で決まる) | 29 |
| 書き込みの途中で切れる位置は glibc の stdio の溜め方に依る(基準の版) | 22 |
| Rust も grep を起動する(Mac の BSD の grep の結果を、GNU の grep の旧版と照らせない) | 18 |
| 壊れた timeout の文と結果は基準の版で測った | 14 |
| 子の環境の表は基準の bash 5.2.21 で測った(基準の版) | 6 |
| GNU の道具の文が出る(Mac は BSD の道具) | 5 |
| 信号の番号が Linux と Mac で違う(終了値に出る) | 5 |
| SIGCHLD の扱いは OS に依る | 3 |
| C ライブラリの errno の文が出る(glibc と Mac の libSystem で文が違いうる) | 2 |
| RLIMIT_FSIZE の位置か core の有無が機械に依る | 2 |
| /dev/full が無い | 1 |

- 模擬(`R4X1_SIMULATE_MAC=1`)は、501件と「Mac だけの差」の18件のすべてが一致した(2026-12-28)。
- Mac の実機2機種(`macos-15-intel`・`macos-15`)では、507件(ログの6件を分ける前の数)のうち7件が不一致だった(2026-12-27)。2機種で同じ7件で、どれも比較器の側の誤りだった。直した後の流し直しでは、2機種とも合格した(2026-12-28。Intel は run 52147286834、arm64 は run 52147313044)。R4X-3 は合格501件・未実施2,939件・Macだけの差18件(不一致0件)、R4X-1・R4X-2 は合格944件・未実施907件だった。
  - 6件(`知らせの行/中止でランナーが死ぬ-…-道2`): `raw.err` の `rm` の失敗の5行の並びが違った。旧版と Rust の sha256 は、同じ5行の2通りの並びの値と一致した。
  - 1件(`起動/PATH[相対が先]-道2`): 偽のランナーが、相対の symlink で起動されると、自分の設定を見つけられなかった。Mac は、起動に使われたパスをそのまま返すためである。symlink を解いた絶対パスにして使うように直した。
- ASCII でない名前のフォルダへの `cd` の失敗(1034行)は、比較器の外で Mac の実機2機種を測った(2026-12-27)。5つの地域設定のうち、名前の書き方が違ったのは `LANG=UTF-8` だけ、行番号の書き方が違ったのは `LANG=ja_JP.UTF-8` だけである。`LC_ALL=UTF-8` は未確認である。表は[設計](design.md#implement-agentのヘルプ照合から後r4x-3)の「残る点」にある。
- 道 1 の Rust の部分は、単体テストで、引数を記録して中の命令を起動する小さなスクリプトを `timeout` の代わりに置いて確かめる。

#### 自己検査と変異(R4X-3)

- 自己検査 `test_implement_agent_run.py` は、2つの比較器の分を合わせて142件である(#613 の1件・#620 の3件・#621 の2件・#622 の8件を含む。`test_implement_agent.py` の79件と、これの63件。基準の容器で全件合格。2026-12-31)。`R4X1_TEST_FIXTURE` に実行物の絶対パスを渡さないか、Linux でないときは、1件(Mac の経路の模擬)を飛ばす。次の誤りを不合格にすることを見る: 残ったランナーが1つ多い・fd 7 が渡る・期限を過ぎて走る・ログが1バイト違う・Mac の固定期待が違う・290行と知らせの行の件数が違う・知らせの行に展開した後の値が入る・切れた字の置き場が違う。常駐メモリの上限を超えるか測れない形も不合格にする。用意が間に合わない回を合格に数えないことと、起動が遅いランナーで落ちないことと、2組の変異の字面が今のソースの1か所だけに当たることも見る。
- 変異は59件である(`implement_agent_run_fixtures/mutations/`)。59件とも、今のソースで比較器が不合格にした(2026-12-27・基準の容器)。
  - 58件は、まとめて流して不合格にした。`m16` は、その回では見逃された。末尾の改行を落とす処理が `execute.rs` へ移り、変異が元の場所を壊していたためである。字面を今の場所に合わせて流し直し、不合格にした。
  - `m57` は同じファイルの確かめを外す。`m58` は入力を全部ためる。`m59` は区切りをまたぐ語を見落とす。
  - 初めは5件(`m02`・`m10`・`m39`・`m40`・`m49`)が見逃された(2026-12-27)。`m49` は、上の「CPU 1つ」で流す形にして、不合格にできるようになった。`m02`・`m10`・`m40` は、「比べ方」の2つのケースと待ちの回数の確かめを足して、不合格にできるようになった。
  - `m39` は、変異の側を替えた。元の形(信号の確かめを1か所外す)は、直後にもう1度同じ確かめがあるので、動きが変わらない。今の形は、受けた信号を捨てる。
  - 1件ごとに Rust のソースの字面を1か所替えて組み、その変異が当たる群かケースだけを流す。
- R4X-1・R4X-2 の変異50件も、今のソースで流し直した。50件とも、比較器が不合格にした(2026-12-27)。2件(`q4`・`r7`)は、Rust の書き方が変わって字面が当たらなくなっていたので、意味を変えずに字面だけを合わせた。
  - 境界の行を消す変異 `r8-boundary-line-lost` は、境界の行が無くなったので、境界の手前の stderr の1行(`NOTE: ログ: …`)を落とす形に替えた。

- 単体テスト `the_help_search_does_not_wait_for_an_open_writer` の揺れを直した(2026-12-28)。製品のコードは変えていない。
  - 原因はテストの側の2つである。止めた書き手の子が、遅れて FIFO を閉じること。2つの照合の間に、書き手がいない時があること。どちらも、照合が「書き手が終わった」と読んで、当たりを見逃した。
  - 直し: 書き手を止めた後に FIFO を作り直す。次の書き手は、書き直す間も FIFO を開いたままにする。
  - 同じ混み具合の作業機で、3通りを混ぜて37,560回ずつ流した。失敗は、直す前が182回、FIFO の作り直しだけの形が119回、両方の直しが0回だった。
  - 確かめる中身は弱くなっていない。直した後のテストは、当たりの後も最後まで読む変異と、書き手を待ち続ける変異の、どちらも不合格にした。
- `cat` の文のパスの引用(2026-12-28 に足した):
  - 単体テスト `quotef_matches_the_measured_cat_for_every_ascii_symbol` は、`/` を除く ASCII の記号32個(空白を含む)を、語の途中・先頭・末尾・1字だけの4つの位置で確かめる。期待は、基準の coreutils 9.4 の `cat` で測った。
  - 比較の5件は、パスに `:` があるプロンプトと `raw.txt` を、`cat` の前に消すか読めなくする。直す前の Rust では5件とも不一致で、直した後は5件とも、文も終了値も旧版と一致した。
  - 5件を20回ずつ流した回(基準の容器)は、100件とも一致した。5件とも道 1 なので、Mac では流さない。

#### 時間と上限(R4X-3)

- 比較器の全体(基準の容器・16 CPU。2026-12-27): 184秒で、`合格: 3446 件(未実施 0 件)` だった。組み立てと、ほかの比較器を同時に流した値である。R4X-1・R4X-2 の比較器は `合格: 2464 件(未実施 0 件)` だった。
  - 群「同じファイル」「大きい入力」の77件を足す前(3,369件のとき)の3回は、183.7秒・181.4秒・186.7秒だった。
- 完了条件2: CPU を回し続ける処理を8本動かしたまま、5回続けて `合格: 3446 件(未実施 0 件)` だった(2026-12-27。1回192〜193秒。組み立ての確かめを含む)。
  - 77件を足す前の3,369件でも、5回続けて合格した(190.7〜191.3秒)。このときは、R4X-1・R4X-2 の比較器も、同じ負荷の下で5回とも `合格: 2464 件(未実施 0 件)` だった(53.2〜53.3秒)。
  - 比較器を直す前の負荷の回で、1回だけ1件が不一致になった。旧版の側の揺れで、[設計](design.md#implement-agentのヘルプ照合から後r4x-3)の「残る点」に書いた。上の回は、どれも直した後に始めから流した。
- ジョブの上限は、`implement-agent` を10分から30分に、`implement-agent-universal` を5分から15分に上げた(`check_workflow.py` の `R4X1_TIMEOUTS` と `native.yml`)。内側の上限は1620秒と720秒である。
  - `implement-agent` の根拠: 4 CPU に絞ると、R4X-3 の比較器(3,446件)が704.9秒(半分ずつ流した合計)、R4X-1・R4X-2 の比較器が51.1秒かかった。合計の2倍の1,512秒は、1620秒に収まる。#583 の件を足した後の R4X-1・R4X-2 の比較器は75.6秒で、合計の2倍は約1,561秒になり、同じく収まる。
  - `implement-agent-universal` の根拠: 2 CPU の Mac の模擬は、220.6秒と7.6秒だった。合計の2倍の456秒は、720秒に収まる。
  - CI の時間は未確認である。PR の CI の1回目で測り、R4X-1 と同じ決め方(最長の2倍を5分単位に切り上げ)で見直す。
- 止め所の揺れ(2026-12-27・基準の容器。負荷は足していない): 旧版だけを、信号を送るケースごとに20回(5秒の待ちの間に送るケースは60回)流した。合計13,120回で、揺れは0件、用意が間に合わない回も0だった。
  - この測定だけは、上の77件を足す前のままである。
  - 全体を8つに分けて流した(`--part <0〜7>/8 --stability 20 --grace-stability 60 --wide 260`)。時間の合計は1,758.6秒である。1つにまとめて流した最初の回は、880秒の上限に当たって止まったので数えない。
  - 揺れの測定は終了値3で終わる。測定で問題が無かった印で、比較の合格ではない。

### R4X-4の比較

#567 の `review-agent.sh` の1〜927行(ランナーを起動しない部分)は、製品CLIへ未登録・未配布の開発用実装である。
[契約と当てた決定](design.md#review-agentのランナーを起動する前までr4x-4)、[部品と入口](../native/README.md#review-agentのランナーを起動する前までr4x-4)を参照する。

比較器は2つある。どちらの最後の行も合格の行で、終了値が0なら合格である。

- `native/ci/check_review_agent.py`: 旧版と Rust の全体を比べる。土台は `check_implement_agent.py` で、この比較器だけのコピーとして読み込む。
- `native/ci/check_bash_text.py`: 字の扱いと文字コードの決め方を、bash 5.2.21 と突き合わせる。

#### 必要な環境(R4X-4)

R4X-1・R4X-2 の比較の一覧と同じ物が要る。どれかが欠ければ、比較器は省略せずに失敗する。

- Python 3.10 系・root 以外の通常利用者・Cコンパイラ `cc`。
- 範囲 `full`(Linux): 基準の版(Ubuntu 24.04・bash 5.2.21・coreutils 9.4・glibc 2.39)・日本語の包み・`localedef`・`strace`・時刻帯のデータ(`tzdata`・`tzdata-legacy`)。
- 利用者とマウントの名前空間(`unshare -rm`)。`check_bash_text.py` が、標準の置き場 `/usr/lib/locale` に空の tmpfs を重ねるために使う。作れなければ不合格になる。
- 手元の容器には、`--security-opt seccomp=unconfined` と `--security-opt apparmor=unconfined` の両方を付ける。
  - 理由: docker の既定の seccomp は `unshare` を、既定の AppArmor の設定は名前空間の中の `mount` を止める。片方だけでは `unshare -rm` と tmpfs が通らない。
  - CI の Ubuntu 24.04 の実行機では、`build.py` が `kernel.apparmor_restrict_unprivileged_userns=0` にしてから流す(R4G・R4C と同じ)。
- 比較の根は、`/tmp` と `TMPDIR` の外に要る。置き場は環境変数 `R4X4_WORK` で渡す。無ければ `RUNNER_TEMP` を使う。
- 手元の測定は、R4X-2 と同じイメージで行った。

#### 流し方(R4X-4)

リポジトリ直下で実行する。出力先はリポジトリの外に置く。

```bash
export CARGO_TARGET_DIR="$(mktemp -d)"
export R4X4_WORK=<自分だけが書ける、/tmp の外の絶対パス>
(cd native && cargo test --locked -p dev-workflow-cli --example review_agent_contract -- --skip environment_guard:: --skip host_check::)
(cd native && cargo build --release --locked -p dev-workflow-cli --example review_agent_contract --target x86_64-unknown-linux-musl)
fixture="$CARGO_TARGET_DIR/x86_64-unknown-linux-musl/release/examples/review_agent_contract"
python3 -B native/ci/check_bash_text.py --fixture "$fixture" --bash /usr/bin/bash
python3 -B native/ci/check_review_agent.py --fixture "$fixture"
python3 -B -m unittest discover -s native/ci -p 'test_check_bash_text.py'
R4X4_TEST_FIXTURE="$fixture" python3 -B -m unittest discover -s native/ci -p 'test_review_agent.py'
python3 -B native/ci/review_agent_mutations.py --fixture "$fixture"   # 変異(手元だけ。cargo が要る)
```

- `--fixture` の省略・空・相対パス・不在・実行不能を拒否する。
- 旧版の sha256 と、使い方の文・付与ブロックの文が旧版と同じことを、最初に照らす。
- 部分だけ流す指定: `--groups=<群,群>`・`--case <名前の一部>`・`--stages`。どれも合格に数えない(終了値3)。
- `--old-only` は、Rust を使わずに旧版を2回流して比べる(終了値3)。
- 同時に流す数は `-j` で決める。上限は8である。

#### 比べ方(R4X-4)

- 比べる物: 終了値・stdout・stderr・作業フォルダの全エントリ(種類・mode・中身・リンク先)・組み立てたプロンプト・止め所で止めた時の木・道具の起動の記録。
- 組み立てたプロンプト: 853行へ届いた全部のケースで、全バイトを比べる。
  - 旧版は、853行の `wc -c` の標準入力を、観測用の包みがコピーする。Rust は `--r4x4-prompt-out <ファイル>` へ書く。
- 道具の起動: 旧版は、決まった地点と引数であることを確かめる。Rust は、文字コードが UTF-8 でも ASCII でもない地域設定の `dirname`・`basename` と、文を出すときの `cat` と、`--dry-run` でないときの `timeout` の確かめ(456〜461行。R4X-5 から)だけを起動する。
- 境界: 旧版は、観測用のランナーが最初に起動されたときに止める。Rust は止め所 `boundary` で止める。
  - 旧版の側にだけある一時フォルダは、ちょうど1つで、中身が空であることを確かめてから外す。
- 伏せるのは、ログの実行日時の値だけである。形と時刻の範囲を、本物の `date` で確かめる。

#### 件数(R4X-4)

範囲ごとの、群の件数である(2026-12-27 に、ケースの一覧を作って数えた。`case_lists.json` と同じ)。「固定の期待」は、旧版を流さずに Rust を `backslash_expected.json` と比べる件で、`full` の中に含む。

| 群 | `full` | `mac` | 固定の期待 |
|---|---|---|---|
| 起動 | 100 | 32 | 0 |
| 引数 | 87 | 87 | 0 |
| ランナーとモデル | 84 | 84 | 0 |
| 上書き | 58 | 58 | 0 |
| 値の読み方 | 1830 | 1060 | 649 |
| 語の引用 | 219 | 219 | 0 |
| プロンプトのファイルと --cwd | 124 | 86 | 0 |
| 時間 | 45 | 38 | 0 |
| --log-file | 168 | 111 | 0 |
| 既定名のログ | 75 | 74 | 0 |
| 記録と dry-run | 90 | 61 | 0 |
| プロンプトの組み立て | 1047 | 1047 | 36 |
| 判定 1 | 208 | 198 | 0 |
| 判定 2 | 141 | 119 | 0 |
| 判定 3 | 117 | 117 | 0 |
| 差し替え | 162 | 127 | 0 |
| 中止の信号 | 176 | 131 | 0 |
| 書き込みの故障 | 271 | 79 | 0 |
| 地域設定 | 544 | 232 | 0 |
| 文字コードの決め方 | 577 | 543 | 0 |
| 動かさない文字コード | 126 | 10 | 0 |
| ISO-8859 系の失敗 | 72 | 4 | 0 |
| 子の環境 | 61 | 0 | 0 |
| 群の合計 | 6382 | 4517 | 685 |

- 範囲 `full` の結果の行: `合格: 6402 件(未実施 0 件)`(2026-12-27・基準の容器・commit `eead94bb`)。群の6,377件と、起動時に閉じた fd の25件を数える。
  - R4X-5 で、群「起動」に `BASH_XTRACEFD` の7〜9番(閉じた番号)の3件を足した。#582 で、群「--log-file」に先の無いリンクと後ろの誤りが重なる1件を、群「起動」に起動時の警告を閉じたパイプへ書く1件を足した。今の群の合計は6,382件で、結果の行は `合格: 6407 件(未実施 0 件)` である。
- 範囲 `full` の境界の印の件数: 199件(同じ回)
- 結果の行に数えない段(同じ回): 文字コードの目印10件・道具の包みを通した `cut` 3件・`implement-agent.sh` との動きの違い1件・`BASH_ENV` の関数の有無138件・包みの有無88件(strace で照らす)・止め所の揺れ430件(旧版を2回ずつ)である。
- `check_bash_text.py` の結果の行: Linux は `合格: 1535281 件(不一致 0 件)` である(2026-12-27・基準の容器・musl の実行物・commit `eead94bb`)。Mac の決めた件数は1,099,739件で、Mac の2機種の実機で `合格: 1099739 件(不一致 0 件)` だった(2026-12-27・x86_64 は run 52013338366、arm64 は run 52023042547)。
  - 件数が決めた数と違えば不合格になる。
- 完了条件3〜9・13・14は、`完了条件N` の名前のケースで毎回確かめる。条件10は群「子の環境」の `完了条件10` である。

#### 固定の期待の作り方(R4X-4)

| ファイル(`native/ci/review_agent_fixtures/`) | 中身 | 作る指定 |
|---|---|---|
| `case_lists.json` | 群ごとの件数と名前の sha256 | `--write-case-lists <出力先>` |
| `closed_fds.json` | 起動時に閉じた fd の25件(旧版と Rust のそれぞれ) | `--write-closed-fds <出力先>` |
| `backslash_expected.json`・`backslash_measured.json` | 切れた字と逆斜線の、Rust の期待685件と、旧版の実測489件 | `--write-backslash <期待> <記録>` |
| `mac_unperformed.json` | Mac で流さない1,865件と理由 | `--write-mac-list <出力先>` |
| `mac_fixed.json` | Mac の固定期待1,396件 | `--write-mac-fixed <出力先>` |
| `mac_admitted.json` | Mac だけで認めた差と、件数を固定した件の名前(手で書く) | 無し |
| `mac_unbound.json` | Mac の UTF-8 で旧版が273行で落ちる20件の、Rust の期待(基準の容器の旧版から作る) | `--write-mac-unbound <出力先>` |
| `mac_measured.json` | Mac で測る期待(`cases`)と、測った bash に訳のデータが在ったか(`translations`)と、測った bash の版と libintl(`bash`)。どれも機種ごと。arm64・x86_64 の各3,005件 | `--write-mac-measured <出力先> --bash <bash 5.2.21 の絶対パス>`(Mac) |
| `mac_bash_text.json` | 字の扱いの、Mac の bash の結果と、測った bash の版と libintl。2機種分 | `check_bash_text.py --bash <bash 5.2.21 の絶対パス> --write-mac <出力先>`(Mac) |

- どの指定も合格に数えない。旧版か道具の版が変わったときに流す。
- `backslash_expected.json` は、Rust の出力を使わずに作る。並びを普通の語に替えて旧版を流し、結果の中の語だけを元の並びへ戻す。
  - 旧版の実測は、2026-12-26 に bash 5.2.21 で489件を各12回流した。旧版が終わらないことがあるので、上限を付けた(CPU 5秒・全体20秒・メモリ 1 GiB・ファイル 16 MiB)。
  - 2026-12-31 に旧版を替えて測り直した。期待685件と、旧版と比べる件の区分は同じだった。値の決まらない形の記録は、旧版を替えなくても、作業フォルダの名前の長さなどで変わる(終了値が変わる件もある)。測った回どうしを比べるときは、名前の長さをそろえる。
  - 固定の期待と比べる形: UTF-8 は、`\`+切れた字1バイト+`\`(どの置き場所でも)と、ログのフォルダの最後でない階層の頭の、切れた字1バイト+`\`。EUC-JP は、ログの置き場にある物だけ。
  - 当たる件数と形は、自己検査が固定する。
- 本文の中の値の決まらない形([認めた差](design.md#本文の中の値の決まらない形))は、本文を旧版と比べず、渡した本文を固定の期待にする(群「プロンプトの組み立て」の `値の決まらない並び[…]`)。Rust の単体テスト `undecided_values_keep_the_given_prompt`・`undecided_values_in_the_prompt_do_not_change_the_command` でも固定する。
- 1字が `\` を2回またぐ形は、Rust の単体テストで、本文・起動コマンド・`--readonly-flag`・`--log-file` の値が渡したまま使われることを確かめる。フラグが起動コマンドに無い形は、終了値5で止まることも確かめる。

#### 旧版の自己検査との対応(R4X-4)

`review-agent-selftest.sh` の項目のうち、この区間で終わる物は、次のケースで比べる。番号の無い項目は、見出しの語で書いた。

| 項目 | 内容 | 比較器のケース |
|---|---|---|
| 6 | ランナーが見つからない | `判定 1/codexが無い`・`判定 1/fooが無い-境界の起動` |
| 7 | 自ホストの拒否 | `判定 2/CLAUDECODE-claude` |
| 8 | 読み取り専用フラグが起動コマンドに無い | `記録と dry-run/完了条件4` |
| 9 | 表に無いランナーで `--readonly-flag` が無い | `上書き/表に無い+flagなし` |
| 10・11 | 既定表のランナーへの上書きの拒否 | `上書き/完了条件6`・`上書き/既定表+flag`・`上書き/既定表+両方` |
| 13〜15 | 使い方の誤り | 群「時間」・`引数/値なし[--runner]`・`ランナーとモデル/runner['a b'3]`・`ランナーとモデル/model['--model'7]` |
| 16(省略の扱い) | 空の `--model`・`--target` | `引数/空[--model]`・`引数/空[--target]` |
| 17 | `--dry-run` は起動しない | `記録と dry-run/完了条件3` |
| 18・18b・46 | プロンプトの長さの超過 | `プロンプトの組み立て/cutf8[ちょうど100001]`・`--log-file/長いプロンプト` |
| 22・32 | 既定表のコマンドと `{model}` | `ランナーとモデル/既定表[codex]`・`…[gemini]`・`…[cursor-agent]` と、それぞれの `-model` |
| 28 | `env` を挟んだ自ホストの判定 | `判定 2/実体の名[env A=1 codex --ro]` |
| 33 | `名前=値` の形のフラグ | `判定 3/2語-a=b` |
| 35 | ログの置き場を作れない | `--log-file/外-途中がファイル`・`既定名のログ/起動時のcwdの権限[555]` |
| 35a・K(ERR のログ) | 想定外の失敗 | `差し替え/cat-before[プロンプトを消す]`・`差し替え/dirname[cwdを消す]` |
| 42〜44・47 | 付与ブロックの付け方 | `プロンプトの組み立て/cutf8[ブロックなし]`・`…[ブロックあり]`・`…[ブロックあり]-対象`・`…[ブロック+ASCIIの空白]`・`…[ブロックが途中]` |
| 45 | 長い末尾の空白 | `プロンプトの組み立て/cutf8[空白4095]`〜`…[空白4097]` |
| ログ置き場に書けない | 番号の衝突と区別して止まる | `既定名のログ/番号[書けない置き場]` |
| 採番 | リンク先の無い symlink は次の番号へ | `既定名のログ/番号[先の無いsymlink]` |
| `--cwd` 必須 | 省略か空なら止まる | `プロンプトのファイルと --cwd/--cwd省略`・`…/--cwd[空]` と、それぞれの `-dry-run` |
| `CDPATH`・検索権限 | 相対の `--cwd`・入れない `--cwd` | `プロンプトのファイルと --cwd/--cwd[CDPATHの相対]`・`…/--cwdの権限[600]` |
| 明示のログ(既存のエントリ) | 既存の物を開かない | `--log-file/既存[通常ファイル]`・`…[フォルダ]`・`…[先の無いsymlink]`・`…[/dev/nullのsymlink]` |
| 開く前の失敗 | ログを作らずに止まる | `上書き/表に無い+flagなし` |
| 既定名の置き場 | FIFO・`/dev/null` の symlink が先に在る | `既定名のログ/番号[FIFO]`・`既定名のログ/番号[/dev/nullのsymlink]` |

- 35a は、旧版の自己検査では `dirname` だけを失敗させる。Rust は `dirname` を起動しないので、同じ形では比べられない。ほかの想定外の失敗で、終了値20と行番号を比べる。
- 45 は、60,000文字の空白を使う。比較器は、末尾を見る範囲の境目(4096文字)の前後を使う。
- ほかの項目(起動した後の成功・失敗・時間切れ・出力の読み取り・走行中の中止と差し替え)は、[R4X-5の比較](#r4x-5の比較)で比べる。

#### Mac の固定期待と未実施(R4X-4)

**Mac の2機種(x86_64・arm64)で、比較の全体が合格した。** 見つかった差の扱いは [設計](design.md#mac-の地域設定の選び方2026-12-27-の決定)にある。

x86_64 の実測(2026-12-27):

| 流した物 | 結果 |
|---|---|
| 直す前の `check_review_agent.py`(全体の比較の2回目) | 3,642件のうち1,621件が不一致 |
| 直した後の1回目の `check_review_agent.py`(run 52003285165・commit `193d5296`) | 22群の4,476件で、結果の違いは0件。最後の行は不合格 |
| `check_bash_text.py`(同じ run) | `合格: 1099739 件(不一致 0 件)` |
| `check_implement_agent.py`(同じ run) | `合格: 955 件(未実施 1333 件)` |
| Rust の単体テスト(同じ run) | `review_agent_contract` 85件・`implement_agent_contract` 101件が合格 |
| 自己検査(同じ run) | `test_check_bash_text.py` は26件が合格。`test_review_agent.py` は、その時点の99件のうち失敗2・エラー1 |
| 比較器を直した後の `check_review_agent.py`(run 52013338366・commit `d18c5834`) | `合格: 4511 件(未実施 1867 件)` |
| `check_bash_text.py`(run 52013338366) | `合格: 1099739 件(不一致 0 件)` |
| `check_implement_agent.py`(run 52013338366) | `合格: 955 件(未実施 1333 件)` |
| Rust の単体テスト(run 52013338366) | 85件と101件が合格 |
| 自己検査(run 52013338366) | 26件と102件が合格(後のほうは2件を飛ばした) |

- 1回目(run 52003285165)の最後の行が不合格だった理由は、比較器の側にある。Mac で測る期待のうち35件を書けず、一覧がそろわなかった。
  - 訳の有無で文が変わる33件と、273行の `unbound variable` の2件である。書けた期待は2,970件だった。
  - 訳の有無は、`translations` に書く形へ直した。run 52013338366 の bash には、訳のデータが無かった。訳がある bash の全体の実測は、まだである。
- 本物の Mac の `cut` と、Homebrew の bash 5.3.20 での測定も、認める差のほかは0件だった。件数と形は [設計](design.md#認めた差r4x-4)にある。
  - 測る指定: `--measure-real-cut <出力JSON>` と `--measure-unbound <出力JSON>`。どちらも `--bash` が要り、合格に数えない。
- 言語の設定を `en_US`・`ja_JP`・`en_JP`・`de_DE` に変えた測定では、文字コードの選び方が同じだった(run 51999366575)。

- 比べる相手の bash は、gettext の libintl とつながった物だけである([決定と理由](design.md#mac-の比べる相手の-bash2026-12-27-の決定))。
  - 期待を測る指定は、始める前に `otool -L` で確かめる。つながっていなければ、測らずに止まる。
  - CI の Mac は bash を動かさない。期待に付けた bash の記録(版・libintl)を、比べる前に確かめる。記録が無いか、違えば止まる。
  - この記録を使った版は、x86_64 で全部合格した(2026-12-27・run 52026655927・commit `48284106`)。
    - `review-agent` の比較: 4,511件(159秒)
    - 字の扱い: 1,099,739件
    - `implement-agent` の比較: 955件
    - 単体テスト: 85件と101件
    - 自己検査: 27件と103件(2件を飛ばした)
  - その後に、自己検査を1件足し、`--bash` を渡した比較でも記録を確かめる形へ直した。この版も、Mac の2機種で合格した(2026-12-27。arm64 は run 52076718699、x86_64 は run 52077267540。確かめ用の commit `09dadd41` は、`25b0fac2` に CI の定義の差だけを足した物)。
    - どちらも、`review-agent` の比較 `合格: 4511 件(未実施 1867 件)`・自己検査28件と103件(2件を飛ばした)。
    - この2つの run では、`implement-agent` の比較と自己検査は流していない。
  - gettext の無い bash との違いを無視する決まりは無い。

arm64 の実測(2026-12-27・run 52023042547・commit `ebdda139`・gettext つきで組んだ bash 5.2.21):

| 流した物 | 結果 |
|---|---|
| `check_review_agent.py` | `合格: 4511 件(未実施 1867 件)`。120.5秒 |
| `check_bash_text.py` | `合格: 1099739 件(不一致 0 件)` |
| `check_implement_agent.py` | `合格: 955 件(未実施 1333 件)` |
| Rust の単体テスト | 85件と101件が合格 |
| 自己検査 | `test_check_bash_text.py` は27件が合格。`test_review_agent.py` は103件のうち1件が不合格 |

- 不合格の1件は、足した検査の作りの誤りだった。x86_64 では、直した版の103件が合格した(run 52026655927。2件を飛ばした)。arm64 では流し直していない。

arm64 の1回目の実測(2026-12-27・run 52017575906・commit `6cf82111`)。組んだ bash 5.2.21 に gettext が入っていなかったので、`review-agent` の合否には使わない。

| 流した物 | 結果 |
|---|---|
| `check_review_agent.py` | 4,500件のうち117件が不一致(旧版が終了値5・Rust が0の33件と、終了値は同じ0で表示と本文が違う84件) |
| `check_bash_text.py` | 1,099,739件のうち2,424件が不一致 |
| `check_implement_agent.py` | `合格: 955 件(未実施 1333 件)` |
| Rust の単体テスト | 85件と101件が合格 |
| 自己検査 | 26件が合格。102件のうち失敗1(測った期待が11件少ないため) |

- 範囲 `mac` の4,517件の内訳:

| 扱い | 件数 |
|---|---|
| Mac で測る期待(`mac_measured.json`)と比べる | 3,005 |
| 基準の容器で旧版から作った固定期待(`mac_fixed.json`)と比べる | 1,396 |
| 機械に依らない固定の期待と比べる(切れた字と逆斜線・動かさない文字コードなど) | 112 |
| 固定期待に入れない(`dirname`・`basename` の値が `-` か `//` で始まる) | 4 |

- `mac_measured.json` は、機種(arm64・x86_64)ごとに持つ。空のままの比較は、必ず不合格になる。
  - 訳のデータの有無も、`translations` に機種ごとに書く。在れば決まった33件の全部で bash の行が訳になり、無ければ1件もならない。
  - 2機種の期待は、訳のデータが無い状態で測った。測り直すときは、比べる bash を `./configure --prefix=<ほかで使わない置き場>` を付けて組む。付けないと `/usr/local/share/locale` を見るので、Intel の Mac では、Homebrew の bash を入れた後に文が日本語になりうる(#583 の実測)。
- 結果の行(期待): `合格: 4513 件(未実施 1870 件)`。#582 で2件足した。足した後は、Mac の実機では未確認である。R4X-4 の時点は、2機種とも `合格: 4511 件(未実施 1867 件)` だった。
  - 未実施の1,870件は、下の表の1,865件・上の表の4件・基準の版の道具で測る段(目印・起動時に閉じた fd・包みの有無など)をまとめた1件の合計である。
- 範囲 `mac` に入れない1,865件の理由(`mac_unperformed.json`):

| 理由 | 件数 |
|---|---|
| UTF-8 でないバイトの名前(APFS が拒む) | 830 |
| GNU の道具の文が出る(Mac は BSD の道具) | 284 |
| `localedef` で作る地域設定 | 175 |
| 子の環境と道具の起動の記録を、基準の bash と道具で測った | 159 |
| `localedef` と `LOCPATH` が要る地域設定(フォルダの形・壊れたデータ) | 96 |
| 書き込みの途中で切れる位置が glibc の溜め方に依る | 78 |
| `/dev/full` が無い | 70 |
| bash 自身の行が出る(文は基準の bash で決まる) | 54 |
| ログを `RLIMIT_FSIZE` で切る位置が、根のパスの長さに依る | 46 |
| glibc に固有の時刻帯 | 29 |
| 起動時に cwd が消えたときの文が glibc に依る | 22 |
| 罠の前の信号の時点を、基準の bash で測った | 18 |
| 子の環境の表を、基準の bash で測った | 2 |
| `/proc` が無い | 1 |
| setgid の付いたフォルダ | 1 |

Linux での Mac の経路の模擬は、旧版の測定を先に行い、その結果を渡して流す。

```bash
R4X4_SIMULATE_MAC=1 python3 -B native/ci/check_review_agent.py --write-mac-measured <出力先>/measured.json --bash /usr/bin/bash   # 終了値3で書けている
R4X4_SIMULATE_MAC=1 python3 -B native/ci/check_review_agent.py --fixture "$fixture" --mac-measured <出力先>/measured.json   # 終了値3が模擬の合格
```

- 模擬の合格は、合格に数えない。Mac の実機の確認でもない。
- 自己検査 `test_mac_route` が、同じ流れと、測った期待が空なら不合格になることを確かめる。`R4X4_TEST_FIXTURE` を渡した Linux だけで流れる。

#### 旧版の警告と使い方の文の順番(#613)

作業フォルダが消えていて `PWD` も無い旧版は、使い方の文を出すときに、親の bash が `job-working-directory` の警告を1行出す。使い方の文は、親が作った2つの `sed` が出す。親と子は並行に動くので、機械が混むと、警告が使い方の文の後に回る。

- 手元(bash 5.2.21・3 CPU・同時12本)では、旧版の15,050回のうち10回で後に回った。使い方の文の途中に割り込んだ回は無かった(2026-12-30)。同じ条件の Rust は、10,050回とも文の前だった。
- CI では、PR #612 の `implement-agent`(linux-x86_64)で1件落ちた(run 52623930829)。
- `implement-agent` と `review-agent` の比較器は、旧版の側だけ、警告が使い方の文の直後に回った形を認める(`usage_order`)。文の中身・行の数・終了値は全部比べる。Rust の側は、警告が前の1通りだけを合格にする。
- `review-agent` の比較器は、Linux だけで認める。Mac では、作業フォルダが消えた件を流さない。
- 警告が欠けた形・2回出た形・使い方の文の途中に割り込んだ形は、旧版でも不合格にする。
- 当たる件は3つである: `implement-agent` の `cwdが消えた[PWDなし]-usage`、`review-agent` の `cwdが消えた[PWDなし]-usage` と `cwdが消えた[PWDなし]-不明な引数`。

親の bash の書き込みと子の出力が並行になる所を、旧版の2つのスクリプトと全部の件で調べた(2026-12-30)。

- 調べ方は2つである。スクリプトを読むことと、旧版の親の書き込みを1回ごとに20ミリ秒遅らせて比較を全部流すことである(`strace` の `delay_enter`)。
- 遅らせると警告が後に回った件は、上の3件だけだった。流したのは、`implement-agent` の3,428件と3,451件、`review-agent` の6,402件である。
- ほかの所で起きない理由は次のとおり。
  - `grep` などの多くの子は、標準エラーを `/dev/null` へ向けている。
  - 記録を書く `cat` は、標準エラーへ書かない。
  - 作業フォルダが消えた起動は、`pwd -P` の失敗(`implement-agent.sh` の387行・`review-agent.sh` の370行)で終わるので、ランナーの起動には届かない。
- `review-agent.sh` の `--help` も、同じ形で並行になる。作業フォルダが消えた `--help` の比較の件は無いので、比較器は落ちない。件を足すときは、`usage_order` も直す(`ERROR [usage]` の行が無いため)。
- 遅らせた回には、順番と関係の無い不一致も出た。どれも遅らせ方のせいと見て、比較器は変えていない。
  - `implement-agent` の `grepとLC_ALL[INT]` の1件(2つの比較器で同じ件): 比較器が送る信号が、遅らせた書き込みの途中に届き、旧版が先に終わった。遅らせない比較では起きていない。
  - Mac 用の固定の期待との照らし: `strace` の下では、警告の頭の bash の名前がフルパスになる。
  - `implement-agent` の `bashの特別な変数-道2` の1件: `strace` の下では、変数 `BASH` のパスが変わる。
- 後から足した2つの比較器も調べた(2026-12-30)。同じ直しが要る所は無かった。
  - R4X-5(`check_review_agent_run.py`): 同じ遅らせ方で全7,950件を流した。不一致は46件で、45件は警告の頭の bash の名前がフルパスになるためだった。名前をそろえて、その46件がある群を流し直すと、残りは `bashの特別な変数-道2` の1件(上と同じ理由)だけだった。
  - R4V(`check_review_guard.py`): 旧版の `review-guard.py` は、子の標準エラーをパイプか `/dev/null` へ向けるので、親の文と並行にならない(スクリプトを読んで確かめた)。
    - `run-checks` が使う `check-process.py` も同じである。品質コマンドの標準出力と標準エラーは、別々の一時ファイルへ書く。`review-guard.py` が自分の標準エラーへ書くのは、子を止めた後である。
    - 監督は、品質コマンドと同じ一時ファイルへ 1 行だけ書くことがある。書くのは、品質コマンドを起動する前か、止めた後だけである。
  - どちらの比較器も、`strace` の記録を自分では読まない。

#### 自己検査と変異(R4X-4)

- `test_check_bash_text.py` は28件、`test_review_agent.py` は108件である(R4X-5 の `timeout` の確かめの1件と、#613 の1件を含む。その前の106件は、103件に、R4X-3 で `implement-agent` の側から移した境界の印の2件と、2つの `sed` の記録の順の1件を足した数である)。
  - commit `eead94bb` の時点の26件と102件は、基準の容器で全部合格した(2026-12-27。45.2秒と179.1秒)。
  - その後に2件と1件を足した。Mac の比べる相手の bash の確かめのためである。
- 認めた差は、自己検査が件数と条件を固定する。TCVN5712-1 の7件・`LINENO` の3つの条件・切れた字と逆斜線の形である。
- 変異は42本である(`review_agent_fixtures/mutations/`。#613 で、使い方の文の警告の3本を足した)。必ず入れる27本が欠けるか、変異の無い群があれば失敗する。足す前の39本の全部で、比較器が不合格になった(2026-12-27・基準の容器。頭の名前ごとに11回に分けて流した)。
  - `--list` で一覧を出し、`--only <名前の頭>` で一部だけを流す。CI では流さない。
- Rust の単体テストは、Linux で128件である(2026-12-27。上の `cargo test` の行で流す)。
  - Mac の地域設定の選び方は、実測の表の151通りを、名前(`mac_names_are_chosen_like_the_measured_bash`)と文字コード(`mac_codesets_are_chosen_like_the_measured_bash`)の2件で照らす。どちらも Linux でも流れる。
  - Mac の実機だけで流れる単体は、本物の地域設定で警告と文字コードを照らす(`mac_warnings_and_codesets_follow_newlocale`・`mac_codesets_are_read_from_the_installed_locales`)。`en_US`・`ja_JP`・`la_LN.ISO8859-1` を含む。x86_64 の実機で合格した(2026-12-27・run 52013338366)。
  - `LC_CTYPE` が入っていない名前で `LANG=ja_JP.eucJP` の形は、`mac_eucjp_from_lang_stops_when_lc_ctype_is_not_installed` で、止まることと文を確かめる。
  - Mac では EUC-JP を動かさないので、EUC-JP の行は「環境から決めると止まる」ことを確かめる形になる(`BashText::fixed_if_supported`)。
  - 2026-12-27 に Mac で落ちた2件(`schema_length_depends_on_the_codeset`・`cut_characters_between_backslashes_keep_the_given_command`)は、glibc の EUC-JP の期待を Mac にも当てていたことが原因だった。直した後は、x86_64 の実機で85件が合格した(2026-12-27・run 52003285165)。

#### `implement-agent` の比較に足した件(R4X-4)

共用の `locale.rs` を直したので、`check_implement_agent.py` の群「地域設定」に426件を足した(270件から696件へ)。ほかの群の件数は変わっていない。

- 足した物: フォルダで配る形の地域設定(別名・壊れたデータ・項目の数が合わないデータ)と、`ja_JP.utf8` と GBK の `zh_CN` だけがある置き場。
- 結果: `合格: 2890 件(未実施 0 件)` だった(2026-12-26・基準の容器・43.4秒)。群の2,276件・道具の固定期待594件・閉じた fd 20件の合計である。
- 認めた差の件は、名前と件数を固定した。旧版だけに警告の行が出る108件と15件、道具の文の言語が違う5件である。
- 道具を起動する件の一覧を `implement_agent_fixtures/folder_launches.json` に置いた。
- Mac で流さない件は829件から1,255件になった。増えた426件は、全部が「日本語の包みと GNU の地域設定」である。Mac の固定期待(`mac_fixed.json`)の944件は変わらない。
- Mac の実機では、このほかに、地域設定の11件(`mac_locale_fixed.json`)を足して流す。警告の行が出るかと、`cd` の失敗の文を照らす。2026-12-27 の x86_64 では1件(`LC_ALL=en_US`)が不一致だった。文字コードの名前が空になる件を直した。
  - 直した後の x86_64 では `合格: 955 件(未実施 1333 件)` だった(944件と11件の合計。run 52003285165)。大文字と小文字だけが違う `utf-8` の直しを足した版でも、955件が合格した(run 52011816490。commit `88756661` になる直前の版)。arm64 でも955件が合格した(run 52017575906)。
- 自己検査 `test_implement_agent.py` は47件から55件になった。変異は50件のままである。

#### 時間と上限(R4X-4)

- `check_review_agent.py` の全体: 113.6秒(2026-12-27・基準の容器・commit `eead94bb`)
- `check_bash_text.py` の全体: 41秒(2026-12-27・基準の容器。ビルドと容器の起動を含む)
- `test_mac_route` は、単独で流して179秒だった(2026-12-26・基準の容器・ほかの処理と同時)。そのときの測る期待2,818件を、旧版で2回ずつ流したためである。今は3,005件で、測り直していない。
- 変異の全部: 1,569秒(2026-12-27・基準の容器。11回に分けて流した合計。ほかの処理と同時)
- CPU を回し続ける処理を8本動かしたままの5回: 5回とも `合格: 6402 件(未実施 0 件)`。194.6〜196.6秒(2026-12-27・基準の容器・commit `3356a289`)
- CI のジョブの上限は、R4X-4 の時点では `review-agent` が30分、`review-agent-universal` が20分だった。
  - 内訳は、準備の2分・自己検査と後始末の余り6分・残りの22分と12分(2つの比較器を合わせた内側の上限)だった。
  - 今の値は、R4X-5 の比較を同じジョブに足したので、[R4X-5 の時間と上限](#時間と上限r4x-5)のとおり。
  - 実測(2026-12-27)は次のとおり。内側の上限は、比較の実測の3倍より長い。

| 流した物 | Mac x86_64 の CI | Mac arm64 の CI | 作業機の基準の容器 |
|---|---|---|---|
| 比較2つ(`check_bash_text.py`・`check_review_agent.py`)の合計 | 195秒 | 132秒 | 172秒 |
| 自己検査2つの合計 | 176秒 | 未確認(28件のほうは27件の時に56秒。103件のほうは1件が不合格の回だけ) | 219秒 |

- 2つのジョブそのものの時間と、Linux arm64 の時間は未確認である。Mac arm64 の値は run 52023042547 の物である。
- 2つを足した後の `native.yml` は、ジョブの定義が40個で、matrix を展開した実行が119件である(2026-12-26 に数えた)。

### R4X-5の比較

#568 の `review-agent.sh` の起動から後と出力の正規化は、製品CLIへ未登録・未配布の開発用実装である。
[契約と当てた決定](design.md#review-agentの起動から後と出力の正規化r4x-5)、[部品と入口](../native/README.md#review-agentの起動から後と出力の正規化r4x-5)を参照する。

比較器は2つに分かれる。

| 比較器 | 見る範囲 |
|---|---|
| `check_review_agent.py`(R4X-4) | ランナーを起動する手前まで。`--dry-run` を付けない起動は、最初の起動の手前で両方を止め、その時点の木・stdout・stderr を比べる |
| `check_review_agent_run.py`(R4X-5) | 最後まで。上の比較器で途中で止めている件も、成功する台本で最後まで流す |

#### 必要な環境(R4X-5)

R4X-4 の比較の一覧と同じ物に、次を足す。どれかが欠ければ、比較器は省略せずに失敗する。

- Linux の `jq`・`libjq1` は、`dpkg-query` の版が `1.7.1-3ubuntu0.24.04.4` であること。違えば不合格になる。
- Linux の `mawk` は `1.3.4.20240123-1build1` であること。旧版に渡す `awk` は、機械の `awk` の先によらず `/usr/bin/mawk` に固定する。無ければ不合格になる。
- `--awk gawk` の検査だけは、`gawk` の `1:5.2.1-2ubuntu0.1` も要る。
- 偽のランナー `native/ci/review_agent_run_fixtures/runner.c` と観測用の包み `observer.c` も `cc` で組む。実際のホストの CLI は呼ばない。
- 旧版の側の `python3` は、比較器を動かしている Python である。CI は本家 CPython 3.10.11 で流す。

#### 流し方(R4X-5)

R4X-4 の流し方の塊に続けて、同じ環境変数と実行物で流す。

```bash
python3 -B native/ci/check_review_agent_run.py --fixture "$fixture"
python3 -B native/ci/check_review_agent_run.py --fixture "$fixture" --awk gawk   # gawk の旧版で字が壊れる 2 件だけ。最後の行は `合格(gawk): 2 件(不一致 0 件)`
R4X4_TEST_FIXTURE="$fixture" python3 -B -m unittest discover -s native/ci -p 'test_review_agent_run.py'
python3 -B native/ci/review_agent_mutations.py --set run --fixture "$fixture"   # 変異(手元だけ。cargo が要る)
```

- 最後の行が `合格: <N> 件(未実施 0 件)` で、終了値が0なら合格である。
- `--groups`・`--case`・`--shard`・`--old-only` を付けた回は、合格に数えない(終了値3)。
- `--shard` で分けた組は、`--result` で書き、`--merge` でまとめて全件の合否を出す。
- R4X-5 の比較器も、作業場所は `R4X4_WORK` で受ける。短いパスを渡す。作業場所のパスが長い(約90字)と、ファイルの大きさの上限を当てる件で旧版の通る道が変わり、「旧版が通った道が固定と違う」の2件が不一致になる(2026-12-30)。

#### 比べ方(R4X-5)

- 比べる物は R4X-3 と同じである。終了値・stdout・stderr・残るファイル・ログの全バイトと、偽のランナーの記録(引数・環境・cwd・fd・信号の扱い・グループ)を比べる。
- 時間に頼る件は、R4X-3 と同じく印で合図する。残ったランナーと孫の数え方も同じである。
- 正規化の道は、`PATH` に置く道具で決める。
  - `python3` が在る: 旧版の側は「記録してから本物を呼ぶ」包み。Rust の側は本物の無い包みで、起動されたら不合格にする。
  - `jq` だけ: 両方とも「記録してから本物を呼ぶ」包み。引数・環境・回数を比べる。
  - どちらも無い: 2つとも `PATH` に置かない。旧版の自己検査に無い環境である。
- 文字コードの設定で旧版と分かれる件は、`python3` の子だけを `C.UTF-8` にした旧版と比べる。件の環境のままの旧版が、終了値10で止まるか、同じ stdout で終わることも確かめる。
- 群「正規化で作るファイル」の306件のうち270件は、Rust だけを、手で決めた期待 `rust_expected.json` と比べる(残りの36件は旧版と比べる)。一時フォルダの中のファイルが普通のファイルでないとき、Rust は止まる。
  - 270件は、道 1 の135件と、同じ形の道 2 の135件(名前の終わりが `-道2`)である。道 2 の分は Mac でも流す。
  - 道 2 の jq の件は、決まった答えを返す偽の jq を使う。
- 群「引き継ぎ」の37件も Rust だけを見る。ランナーの起動の並びと引数の全部・残るファイル・本文の sha256 を、決めた期待と比べる。
- 件の名前と数・旧版が通った道・認めた差の件数を固定する。どれかが違えば不合格にする。

#### 件数(R4X-5)

範囲 `full` の群ごとの件数である(`case_lists.json` と同じ)。

| 群 | 件数 | 主な入力 |
|---|---|---|
| 引き継ぎ | 199 | R4X-4 の比較で途中で止めている件を、道 1 で最後まで流す |
| 引き継ぎ(道 2) | 162 | 同じ件を、`timeout` の無い道 2 で流す |
| 引数 | 210 | 3つの既定表のランナーと上書き × プロンプトの形。`--` を挟むか・モデルの置き場 |
| ヘルプ照合 | 243 | フラグと値の有無・1回目と2回目・信号での死に方・時間切れ |
| プローブ | 64 | 空の出力・失敗・モデル名と CLI の版の読み取り |
| 本実行 | 98 | 終了値・信号での死に方・生出力の形・大きい出力 |
| 時間切れ | 72 | TERM を無視する子・孫・後始末の子 |
| 走行中の信号 | 205 | HUP・INT・TERM × 段 × 送り先(本体かグループ)。自分で終わるランナーの1件を含む(#582) |
| 本体の SIGKILL | 10 | 本体だけが死んだ後に残る物 |
| 起動 | 189 | 起動できないランナー・fd・信号の扱い・`TMPDIR`・`PATH` |
| LINENO と変数 | 34 | 子へ渡す環境の行番号と、受け継いだ名前の変数 |
| 走行中の差し替え | 91 | 走行中に `--cwd`・一時フォルダ・ログ・出力のファイルを替える |
| 同じファイル | 58 | 出力のファイルがログと同じファイル |
| 大きい入力 | 15 | ヘルプの区切りをまたぐ語・大きい出力 |
| Python の道 | 1407 | フェンス・封筒・深さ・数・サロゲート・verdict の値・`PYTHON` で始まる環境変数の28通り×2 |
| Python の道(乱数) | 3000 | 固定の種から作る入力 |
| 動かない python3 | 14 | 在るが動かない `python3` |
| jq の道 | 549 | 上と同じ入力・jq の段ごとの失敗 |
| 偽の jq | 14 | 決まった答えを返す jq(Mac でも流す) |
| どちらも無い | 62 | 生の出力をそのまま出す道 |
| 正規化の途中 | 228 | 正規化の途中の信号と差し替え |
| 正規化で作るファイル | 306 | 270件は Rust だけ・36件は旧版と比べる |
| 書き込みの故障 | 348 | 書けない一時ファイル・閉じた stdout・`/dev/full`・大きさの上限 |
| 地域設定 | 220 | UTF-8・C・EUC-JP・ISO-8859-1・入っていない名前・全角空白で始まる囲みの行 |
| 知らせの行 | 324 | 子が信号で死んだときに旧版の bash が出す行 |
| 計算の時間 | 3 | 計算の途中の信号 |
| 完了条件 | 20 | 完了条件3〜7 |
| 合計 | 8145 | 旧版との比較7,835件・Rust だけ310件 |

- 全件の結果: `合格: 7950 件(未実施 0 件)`。386秒だった(2026-12-29・基準の容器。旧版は 4.56.1)。#582 で2件足した。返答の形を足した後は `合格: 8145 件(未実施 0 件)` で、412秒だった(2026-12-31・基準の容器)。
- 旧版だけの全件を3回流した。34件を足す前の7,554件で、違いは0件だった(2026-12-28・基準の容器・約9分)。足した34件は、旧版だけを5回流し、違いは0件だった。2026-12-29 に足した12件と、4.56.1 の旧版に合わせて足した56件は、旧版だけを繰り返し流してはいない。2026-12-31 に、旧版と比べる7,835件を旧版だけで3回流し、違いは0件だった。
- 認めた差の件数(旧版の側で測って固定。2026-12-31):

| 認めた差 | 件数 |
|---|---|
| `python3` の子だけを `C.UTF-8` にした旧版と比べた | 108 |
| そのうち、件の環境のままの旧版が終了値10で止まった | 94 |
| ISO-8859 系で、`C` の旧版と比べた | 3 |
| 旧版の `python3` だけが出す文を外した(中断) | 16 |
| 旧版の `python3` だけが出す文を外した(書き込み) | 10 |
| 知らせの行の番号と字面(後始末の `rm`) | 86 |

- `LINENO` と変数の組み合わせは、別に1,100件の候補を1回ずつ流して探した。初めは14件が違い、Rust を直した後は0件だった(2026-12-28)。代表の34件だけを比較器に入れた。

#### 固定の期待の作り方(R4X-5)

| ファイル(`native/ci/review_agent_run_fixtures/`) | 中身 | 作り方 |
|---|---|---|
| `case_lists.json` | 群ごとの件数と名前の sha256 | `--write-case-lists <出力先>` |
| `paths.json` | 旧版が通った道ごとの件数と、認めた差の件数 | `--old-only 3 --shard …` の組を `--merge … --write-fixed <フォルダ>` |
| `notices.json` | 旧版の bash の知らせの行 | 同上 |
| `mac_fixed.json` | Mac の期待と、流さない件の理由 | 同上。4 KB を超える stdout は、長さ・sha256・先頭200字で固定する |
| `inherited.json` | 引き継ぎの群の元の件 | R4X-4 の比較器のケースから選んだ一覧 |
| `rust_expected.json` | 群「正規化で作るファイル」の期待 | 手で決める。自動では作り直さない |

- `mac_fixed.json` と `paths.json` は旧版の結果だけから作る。Rust の出力は使わない。

#### 旧版の自己検査との対応(R4X-5)

`review-agent-selftest.sh` の項目のうち、起動から後と正規化の物は、次のケースで比べる。番号の無い項目は、見出しの語で書いた。

| 項目 | 内容 | 比較器のケース |
|---|---|---|
| 1・2 | 成功と、封筒とコードフェンス | `完了条件/3・4-python3-道1`・`Python の道/封筒の中がフェンス[response]` |
| 3 | 不正な JSON | `完了条件/5-JSONの無い文-道1`・`完了条件/5-途中で切れた-道1` |
| 4・12・20 | 時間切れと、TERM を無視する子 | `時間切れ/probe-TERMを無視-道2`・`時間切れ/実行の期限が長い-道1` |
| 5・30 | 疎通の失敗と空の出力 | `プローブ/終了値1`・`プローブ/空の出力-道1` |
| 16・31・32 | 空のモデル・`--target`・`--cwd` の渡し方 | `引数/codex+空のmodel[ふつう]`・`引数/codex+model[ふつう]`・群「引き継ぎ」 |
| 19 | 本実行だけの失敗 | `本実行/終了値1` |
| 21・37 | 既定表のランナーの成功と、下の命令のヘルプ | `ヘルプ照合/1回目で見つかる-道2`・`ヘルプ照合/2回目で見つかる-道2` |
| 23〜26・36 | jq の道と JSONL | `jq の道/JSONL`・`jq の道/issues[辞書]-別の語`・`jq の道/封筒[response]` |
| 27 | `timeout` の無い道の時間切れ | `時間切れ/run-TERMを無視-道2` |
| 34 | ヘルプの時間切れ | `ヘルプ照合/時間切れ-1回目-道1` |
| 35b・K 節 | 想定外の失敗の出力先とログの fd | `起動/fd-道2`・`地域設定/想定外の失敗[eucJP]`・群「走行中の差し替え」 |
| 38 | 形の壊れた正規化の結果 | `jq の道/jqが失敗-形の確かめ[壊れた出力で成功]-封筒`・`偽の jq/形の確かめが失敗` |
| 39〜41 | cursor-agent の `--trust` と `--mode ask` | `引数/cursor-agent[ふつう]`(起動の並びの全部を比べる) |
| 42〜47 | 付与ブロックが本実行まで届く | `引数/codex[付与ブロックつき]`・`引き継ぎ/プロンプトの組み立て/cutf8[境界]` |
| `-` で始まるプロンプト | `--` を挟む・gemini の等号の形 | `引数/codex[-で始まる]`・`引数/gemini[-で始まる]` |
| 相対の `TMPDIR` | 一時フォルダの場所がずれない | `起動/TMPDIR[相対]-道2` |
| 中止 | 走行中の TERM・HUP で子を残さない | `完了条件/7-TERM-道1`・群「走行中の信号」 |
| M1〜M11 | モデル名と CLI の版の読み取り | `プローブ/cursor-agentのモデル[stderr]`・`プローブ/読み取り[C1]-道2`・`プローブ/失敗でも読む`・群「走行中の信号」 |

- 48 と M13 は、文書とスクリプトの字面の同期を見る項目である。旧版を変えていないので、比較には入れない。

#### Mac の固定期待と未実施(R4X-5)

- Mac では、基準の容器の旧版から作った `mac_fixed.json` と比べる。流すのは1,204件(固定期待と比べる1,069件と、Rust だけの135件)、流さないのは6,936件、Mac だけの差として認めた形は5件である。
- 流さない件の理由は、件ごとに `unperformed` に書いた。主な理由は次のとおり。
  - `timeout` の要る道 1(Mac に GNU の `timeout` が入っているとは限らない)。
  - 基準の版の bash・GNU の道具・glibc の文や、日本語の包み・`localedef` の要る地域設定。EUC-JP・ISO-8859 系の件もここに入る。
  - 本物の jq(Mac の版が決まっていない。偽の jq の14件で比べる)。
- Mac の実機の結果: x86_64 と arm64 とも `合格: 1136 件(未実施 6741 件)`(2026-12-28)。その後に足した12件と56件は、Mac では流さない件である。今の1,204件は、Linux での模擬だけが合格した(2026-12-31)。Mac の実機では未実施である。時間は x86_64 が322秒(run 52291888584)、arm64 が446秒(run 52304158881)だった。
  - x86_64 の1回目(run 52283589076)では、14件が不一致になり、自己検査も1件落ちた。どちらも検査の側の誤りだった。jq の親を表す字の型が、固定期待から戻すときに変わっていた。自己検査は、Linux の地域設定の名前を直書きしていた。直した後に、上の結果になった。
  - ランナーへ渡る引数も、2機種で記録した(`--command` の84通り×5つの地域設定)。376組は旧版と同じだった。残りの44組は、旧版が異常終了してランナーを起動しなかった。うち24組は Mac の本物の `cut` の `Illegal byte sequence` による。20組では、Rust は終了値20で止まる。

#### 自己検査と変異(R4X-5)

- 自己検査 `test_review_agent_run.py`: 67件(#620 の2件と #622 の1件を含む。2026-12-31)。旧版の `python3` の起動に `-I` か `-B` が無ければ不合格になることも確かめる。Mac の固定期待を通した記録が、値も型も元のまま戻ることも確かめる。
- 変異は68件である(`review_agent_run_fixtures/mutations/`)。68件とも、比較器が結果の違いで見つけた(2026-12-31・基準の容器。8組に分けて流した)。2026-12-29 までは56件だった。
  - 初めは55件で、2件を見逃した。変異を当てる件が、その変異の通る所とずれていた。当てる件を直し、元の変異の1つは別の件に当てて残したので、56件になった。
  - 1件ごとに Rust のソースの字面を1か所替えて組み、その変異が当たる群かケースだけを流す。時間切れと比較器の例外だけの不一致は、検出に数えない。
  - 安全の性質を壊す変異を含む。読み取り専用のフラグを落とす・判定と違う並びを起動する・KILL を送らない・見つからないときに「指摘0件」を返す・リンクをたどって書く、など。
- 共用の部品を変えたので、`implement-agent` の比較器と変異も流し直した。R4X-3 の比較 3,451件・R4X-1 と R4X-2 の比較 3,428件・字の扱い 1,535,281件が合格した。変異は、起動から後の59件と、その前の58件を、全部検出した(2026-12-28・基準の容器)。
- R4X-4 の比較器は、境界の扱いだけを変えた。起動の群に `BASH_XTRACEFD` の7〜9番の3件を足し、件数は6,405件になった。基準の容器で `合格: 6405 件(未実施 0 件)`、140秒だった(2026-12-28)。変異39件も、すべて見つけた(2026-12-29)。
- Rust の単体テスト: `review_agent` 151件・`implement_agent` 192件・platform 6件(2026-12-28・Linux)。

#### 変異の流し方(#582)

`implement_agent_mutations.py` と `review_agent_mutations.py` は、共通の部品 `agent_mutations.py` を使う。引数は同じである。

| 一覧 | 道具と引数 | 件数 |
|---|---|---|
| R4X-1・R4X-2 | `implement_agent_mutations.py` | 61件 |
| R4X-3 | `implement_agent_mutations.py --set run` | 59件 |
| R4X-4 | `review_agent_mutations.py` | 42件 |
| R4X-5 | `review_agent_mutations.py --set run` | 68件 |

```bash
# 4組に分けて流す例。K を 0〜3 に替え、組ごとに別の置き場を渡す
python3 -B native/ci/review_agent_mutations.py --set run --fixture "$fixture" --shard 0/4 --target <組ごとの置き場の絶対パス>
```

- 変異の道具は、ソースのコピーの中だけで変異を当てる。作業ツリーは書き換えない。
  - 長い一覧は、`--shard <K>/<N>` で N 組に分ける(K は0から)。全部の組を足すと、元の一覧と同じになる。
  - 同時に流す組には、組ごとに別のビルドの置き場を `--target <リポジトリの外の絶対パス>` で渡す。渡さなければ、組ごとに作って最後に消す。
  - `--shard` か `--only` を付けた回は、合格に数えない(最後の行は `部分実行(合格に数えない): …`。不合格が無ければ終了値3)。`--list` は、流さずに一覧を出す。
  - 検出に数えるのは、比較器が結果の違いを出したときだけである。時間切れと比較器の例外だけの不一致は数えない(実装側も #582 からこの決まりにした)。
  - FIFO を開いて待つケースでは、Rust だけが待ち続けるか、Rust だけが待たずに終わる誤りを、眠っている所(`/proc/<番号>/wchan`)を見て、時間切れでなく結果の違いとして出す。Linux だけで見る(Mac には、眠っている所を見分ける物が無い)。
- 決まりを変えて検出に数えなくなった5件は、変異を弱めずに、比較器かケースを直した(2026-12-30)。
  - `r3-retry-open`・`r10-prompt-open-eintr`: 上の、FIFO を開いて待つ所の見張りで見つける。
  - `m03-no-kill`: 今あるケース `時間切れ/run-孫がsameで無視-道2` に替えた。
  - `m25-wait-to-kill`: ケース `走行中の信号/本体-道2-2回目TERM` に、本体が終わった後に、ランナーと5秒の待ちの子が残ることの確かめを足した。
  - `m33-pipe-no-wake`: ランナーが8秒で自分から終わるケースを1件足した。R4X-5 でも流す。
- 自己検査は `test_implement_agent_shared.py` の30件である。CI では、`implement-agent` のジョブが `test_implement_agent*.py` の指定で流す。

#### 両側で確かめる変異(#582)

共用の部品の変異は、`agent_shared_mutations.py` が、両側の実行物と両側の比較器で確かめる。一覧は `agent_shared_mutations/` の65件である。

- 「共用のファイルだけに在るべき名前」(道具の `NAMES` の63個)の1つずつに、変異が1つ以上ある。
- 1件につき、コピーの中で両側の実行物を1回の cargo で組む。片方の側だけの検出は、合格にしない。
- 比較器の仕組みで起こせない物だけは例外にし、理由と単体テストの名前を一覧に書く。変異を当てると、そのテストが落ちることを確かめる。
  - 例外は `s-default-world` の1件である。`World` の始めの値は、両側の本体が使う前に替えるので、実行物の動きに出ない。
- 今までのケースでは、違いが片方の側にしか出ない条件が4つ、どちらの側にも出ない条件が1つ(`s-pipe-ignored`)あった。違いが出ない側の比較器へケースを足し、両側で確かめる。

| 変異 | 足した側 | 足したケース |
|---|---|---|
| `s-pipe-ignored` | 実装側(R4X-1・R4X-2) | `bash の起動/BASH_XTRACEFD[99]-正常-stderrclosed` |
| `s-pipe-ignored` | レビュー側(R4X-4) | `起動/BASH_XTRACEFD[99]-正常-stderrclosed` |
| `u-mktemp-always-inside` | レビュー側(R4X-5) | `起動/TMPDIR[無い]-ASCIIへ変えられない訳` |
| `t-dangling-link` | レビュー側(R4X-4) | `--log-file/既存[先の無いsymlink]-後ろにも誤り` |
| `s-default-path` | 実装側(R4X-1・R4X-2) | `判定/PATHなし-居るフォルダにcodex` |
| `t-nul-note-lost` | 実装側(R4X-3) | `地域設定/dirnameの出力にNUL[eucJP]` |

- `TMPDIR[無い]-ASCIIへ変えられない訳` は、Rust も本物の `mktemp` を起動する件である。文字コードが ASCII の件で `mktemp` の起動を許すのは、この1件だけ(ケースの `launches`)で、回数・引数・環境を旧版と比べる。

- 必要な環境は、R4X-5 の基準の容器に、フランス語の包み `language-pack-fr`・`language-pack-fr-base` を足した物である。
  - 実装側の比較器はフランス語の包みを求める。レビュー側は、`LANGUAGE=fr:ja` の件の旧版の文が変わるので、この一覧ではその件を狙わない。

```bash
# 8組に分けて流す例。K を 0〜7 に替え、同時に流す組には別の置き場を渡す
python3 -B native/ci/agent_shared_mutations.py --implement "$implement" --review "$review" --shard 0/8 --target <組ごとの置き場の絶対パス>
```

写しが戻ることは、自己検査 `test_implement_agent_shared.py` が、2つのフォルダの Rust のソースを読んで防ぐ。次のどれかがあれば不合格になる。

- 上の名前の定義が、各側のファイルに在る(実装する型と名前の組で照らす)。
- 10行以上で中身が同じ関数が、2か所に在る(名前とコメントと空白は比べない)。
- `implement_agent/` に、各側のファイルか、両側が読むファイルかの分類が無いファイルが在る。
- `common_` のファイルに、変異の一覧に無い関数が在る。

#### FIFO の終わりの検査(#599)

`implement_agent` と `review_agent` が、FIFO(名前つきパイプ)の終わりを受け取れずに止まらないことを、単体テストで確かめる。書き手が閉じる時点を1回ごとにずらし、何も書かずに閉じる形と、書いてから閉じる形を、別のテストで流す。

| テスト | 在る所 | 既定の回数 |
|---|---|---|
| `input_reader_ends_when_the_writer_closes_*`(2個) | `platform` | 20,000回 |
| `copy_by_path_ends_…`・`late_copy_ends_…`(4個) | `platform` | 4,000回 |
| `count_bytes_ends_…`・`blank_check_ends_…`・`probe_reading_ends_…`・`program_head_ends_…`(8個) | `implement_agent_contract` | 20,000回 |
| `prompt_ends_when_the_writer_closes_*`(2個) | `review_agent_contract` | 20,000回 |

ほかに、次の3個を足した。

- `input_reader_reads_high_numbers`・`high_numbers_are_copied_to_the_end`: 番号が1,024以上の FIFO と普通のファイルを、最後まで読む。
- `input_reader_reads_again_after_the_end`(Linux だけ): 終わりの後に来た2人目の書き手の続きを読む。

```bash
# 回数を増やして流す例(native/ で流す)
R4X_FIFO_ROUNDS=60000 cargo test --locked -p dev-workflow-platform --lib -- --test-threads=1 input_reader_ends
R4X_FIFO_ROUNDS=20000 cargo test --locked -p dev-workflow-platform --lib -- --test-threads=1 copy_by_path_ends late_copy_ends
R4X_FIFO_ROUNDS=60000 cargo test --locked -p dev-workflow-cli --example implement_agent_contract -- --test-threads=1 ends_when_the_writer
R4X_FIFO_ROUNDS=60000 cargo test --locked -p dev-workflow-cli --example review_agent_contract -- --test-threads=1 ends_when_the_writer
```

- 回数は、環境変数 `R4X_FIFO_ROUNDS` で変える。
- 止まると、見張りが30秒から60秒で `FIFO を待ったまま止まった(<何回目> 回目)` を出し、不合格にする。代わりの子(`cat` などの仕事をする、fork だけの子)と書き手も止める。
- わざと書き手を開いたままにした形で、14個とも不合格になることを確かめた(2026-12-30・Linux。`review_agent` の2個は、同じ補助を使うので流していない)。
- `Source::Late` の待ちを消した形では、`late_copy_ends_…` の2個と、前からある `a_late_fifo_is_opened_without_waiting_and_read_by_the_child` が落ちた。
- 回数を増やした回は、全部合格した(2026-12-30・Linux)。時間は、上の例の順に7.4秒・53.4秒・18.5秒・5.8秒だった(テストを組む時間を除く)。
- 止まる形は macOS だけで起きる。だから、Linux の合格は、本体の5か所の確かめにならない。5か所の待ちを外しても、Linux では合格する。
- Mac の実機2機種で、直す前と後を流した(run 52767657066・2026-12-30。上の表の16個のテスト。このうち `input_reader_…` の2個は、直した後だけにある)。
  - 直す前: Intel は14個の全部で止まった。Apple Silicon は7個で止まり、7個は再現しなかった。
  - Apple Silicon で再現しなかった7個は、`program_head` の2個、`prompt` の「何も書かずに閉じる形」、`copy_by_path`・`count_bytes`・`blank_check`・`probe_reading` の「書いてから閉じる形」である。この機種では、この7個の直しの効き目は未確認である。
  - 直した後: 2機種とも、16個の全部が止まらなかった(上の例と同じ回数)。番号が1,024以上の2個も合格した。
- Mac の CI で「プロンプトのFIFOで待つ」の6件(`check_implement_agent.py` と `check_review_agent.py` に3件ずつ)が時間切れになったら、この原因を先に疑う。

#### 時間と上限(R4X-5)

CI の Linux の実測(run 52370312436・2026-12-29。commit `df4ed649` と同じ `native/`)は次のとおり。Mac は 2026-12-28 の実測である。

| 流した物 | Linux x86_64 | Linux arm64 | Mac x86_64 | Mac arm64 | 作業機の基準の容器 |
|---|---|---|---|---|---|
| R4X-4 の比較 | 232秒 | 217秒 | — | — | 140秒 |
| R4X-5 の比較 | 1,322秒 | 1,354秒 | 322秒 | 446秒 | 339秒(56件を足した後は386秒) |
| 自己検査3本 | 41+359+4秒 | 71+333+5秒 | — | — | — |

- Linux 2機種の結果(4.56.1 の旧版に合わせて56件を足す前)は、どちらも `合格: 7894 件(未実施 0 件)`・`合格: 6405 件(未実施 0 件)`・`合格(gawk): 2 件(不一致 0 件)`・字の扱い 1,535,281件・自己検査 28件と107件と63件の合格だった。
- ジョブの上限は、`review-agent` が85分、`review-agent-universal` が35分である(`check_workflow.py` の `R4X4_TIMEOUTS`)。
  - 内訳は、準備の2分・自己検査と後始末の余り10分・残りの73分と23分(比較器を合わせた内側の上限)である。
  - Linux の比較の合計は、長いほうの arm64 で約28分だった。
- CPU を回し続ける処理を8本動かしたままの5回: 群「時間切れ」「走行中の信号」「本体の SIGKILL」の286件が、5回とも不一致0件だった。95〜99秒(2026-12-29・基準の容器)。
- 直す前の run 52324089580 では、x86_64 の3件が不合格だった。900段の辞書×100行の計算が60.9秒かかり、比較器の1回の上限60秒に当たったためである。上限は延ばさず、Rust を速くした。今は12.5秒(x86_64)と10.5秒(arm64)である。
- 1 MB の入力の1件は、301回のうち2回だけ約9秒かかった(ふだんは0.6秒)。メモリの置かれ方によると推測される。捨てる誤りの文を作らない形に Rust を直し、256回で最大0.1秒になった(CPU の時間。2026-12-29・作業機)。上限の5秒は変えていない。

### R4Jの比較

#498のIssue本文の取得・更新・作成(旧`issue-body.py`の5コマンド)は、製品CLIへ未登録・未配布の開発用実装である。
[契約と当てた決定](design.md#issue本文の取得更新作成r4j)、[APIと入口](../native/README.md#issue本文の取得更新作成r4j)を参照する。
比較は、テストの引数`--r4j-compare`を付けたときだけ流れる。`--r4j-compare`を付けない`cargo test --locked`(CIのジョブ`quality`)では流れない。
CIでは必須ジョブ`r4j`で流れる(2026-11-12 12:59の決定)。別に作る検査用の実行物(example)は無い。
比較器は、ケースを群(ケースのまとまり)に分けて数える。

```text
cargo test --locked                                   (CI の build。比較は流さない)
  -> issue_body(harness = false。crates/cli/tests/issue_body.rs)
     -> 「R4J の比較は流していない: 」で始まる 1 行を出して終了 0(比較の合格に数えない)
  -> issue_body_units(Python を使わない単体検査)

cargo test --locked -p dev-workflow-cli --test issue_body -- --r4j-compare
                                                      (CI のジョブ r4j の build.py r4j)
  -> issue_body(全体の上限 1200 秒)
     -> python3 -B native/ci/check_r4j.py --fixture <今回のテスト実行物>
        -> 旧版(R4J_PYTHON)と Rust の比較 2,528 件
        -> 検査の入口の固定期待とだけ比べる群 timeout-limits の 6 件
        -> 群 existing の 1 件(既存のテスト scripts/test_issue_body.py の 96 件を、Rust へ向けて流す)
     -> python3 -B native/ci/test_r4j.py(比較器の自己検査 73 件。上と同時に流す)
```

#### 流し方と要る物(R4J)

要る物は次のとおりである。どれかが欠けると、省かずに失敗する(skipにしない)。

- 本家CPython 3.10.11と同じ中身のPython(旧版を動かす)。`R4J_PYTHON`で渡す。必須で、無ければ失敗する(R4Uと違い、PATHの`python3`を代わりに使わない)。
  - 比較器は、版と実装(CPython 3.10.11)と、動きに関わる標準ライブラリ17本(`json/`の4本・`argparse.py`・`subprocess.py`・`pathlib.py`・`urllib/parse.py`など)のSHA-256を、本家3.10.11の値と比べる。違えば失敗する。
  - 旧版3本(`issue-body.py`・`task-digest.py`・`origin-repo.py`)のSHA-256も、比較器に固定した値と比べる。旧版が変わったら失敗する。
  - Macのframeworkの Python は、起動用のプログラムを通さず、本体を直接起動する(R4Uの`check_r4u.direct_executable`を使う)。
- 比較器と自己検査を動かすPATHの`python3`(`tests/issue_body.rs`が起動する)。比較器はこの版を確かめない。CIは3.10.11である。ほかの版での動きは未確認。
- root以外の通常利用者。rootでは失敗する。
- Cコンパイラ`cc`。比較器が一時フォルダで、`r4j_probe.c`(起動と記録の道具と、親だけに効く書き込みの差し込み)と`r4u_write_shim.c`(R4Uの書き込みの差し込み)を組む。
- 本物の git・gh・ssh は使わない。比較は偽物だけで行う。PATHにあれば、版を記録の行(`道具の版(比べるのは偽物だけ。記録のため): …`)に出すだけである。

リポジトリ直下で実行する。出力先はリポジトリの外に置く。

```bash
uv python install 3.10.11
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && R4J_PYTHON="$(uv python find 3.10.11)" cargo test --locked -p dev-workflow-cli --test issue_body -- --r4j-compare)
(cd native && cargo test --locked -p dev-workflow-cli --test issue_body_units)
python3 -B native/ci/test_r4j.py
python3 -B -m unittest discover -s scripts -p 'test_issue_body.py'
```

- `--r4j-compare`を付けない`cargo test --locked`では、比較が流れない。`issue_body`のテストは、`R4J の比較は流していない: `で始まる1行を出して終了0になる。これを比較の合格の代わりにしない。
- 合格の条件は、最後の行が`R4J の比較: 合格 <数> 件(一致 <数>・不一致 0・未実施 <数>・記録だけ <数>)・<秒> 秒`で、終了0であることである。最後の行の前に、群ごとに`群 <名前>(<題>): <数> 件(一致 …・不一致 …・未実施 …・記録だけ …)・延べ <秒> 秒`の行が出る。
- 比較器の引数は次のとおり。
  - `--fixture <実行物>`: 検査対象。`--r4j-compare`を受けた検査の入口が、自分のパスを渡す。
  - `--only <IDの頭>`: 調べるための部分実行。IDの頭が合う件だけを流し、その件の群だけを数える。合う件が0件なら失敗する。CIでは使わない。
  - `--write-values-fixture`: `R4J_PYTHON`で、単体検査の固定期待`native/fixtures/r4j/values.json`を作り直して書く。旧版か、表を作る比較器の処理を変えたときだけ使う。ふだんの比較では、比較器が毎回作り直して、ファイルと同じことを確かめる(違えば失敗)。
- 検査の入口の引数`--issue-body-frames`は、呼出履歴の段の表(220行)をJSONで出す。比較器は、各行の字面と関数名が、旧版3本と本家3.10.11の標準ライブラリのその行に合うことを確かめる。
- `scripts/test_issue_body.py`は、旧版を流す既存のテストである(96件。`run-all.py`が集める)。比較器は、同じテストをRustの検査入口へ向けても流す(群`existing`。下の「群existing」)。ファイルは変えていない。

#### 群と件数(R4J)

群の件数が0なら、比較器は失敗にする(流し忘れを合格にしない)。
件数は、commit fe8c216の比較器の件の一覧(`all_cases()`)を作業機で数えた値である。

| 単位 | 群 | 中身 | 件数 |
|---|---|---|---|
| 1 | `args` | 引数の誤りの全種類・前方一致・`--opt=値`・`--`・不正な`--issue` | 173 |
| 1 | `help` | 親と5つの子のhelp・`COLUMNS`の値・疑似端末 | 121 |
| 1 | `startup` | 起動の失敗(不正な`PYTHONHASHSEED`・`PYTHONINTMAXSTRDIGITS`・標準入出力がディレクトリ)と、`LC_CTYPE`の書き換えと2つの警告 | 139 |
| 1 | `output` | 標準出力と標準エラーの書き込みの失敗(`/dev/full`・閉じたパイプ・差し込み。溜めるときと`PYTHONUNBUFFERED`のとき)と、警告の書き込みの失敗 | 308 |
| 2 | `checkbox` | `check-checkboxes` | 85 |
| 2 | `snapshot-file` | 控えと本文のファイルの拒否 | 346 |
| 2〜5 | `json-depth` | JSONの入れ子の上限と上限+1・上限の近くの読み取りの誤り・定数 | 700(控え70・`preflight`の権限70・`fetch`の3つの応答210・`update`の210・`create`の140) |
| 3 | `child` | 子の起動(PATH・環境・fd・信号・地域設定) | 71 |
| 3 | `origin` | originの判定 | 111 |
| 3 | `preflight` | `preflight`の応答 | 53 |
| 3 | `timeout` | 短い時間での時間切れ | 11 |
| 3 | `timeout-real` | 実時間の時間切れ(gh の60秒・`ssh -G`の10秒) | 2 |
| 3 | `timeout-limits` | `R4J_TEST_LIMITS`の拒否(固定期待。旧版と比べない) | 6 |
| 3 | `sigint` | SIGINTとSIGTERM | 11 |
| 4 | `snapshot` | `snapshot`の取得と保存 | 96 |
| 4 | `execution` | 実行の確かめ(`--for-execution`) | 30 |
| 4 | `history` | 編集履歴とページ送り | 113 |
| 5 | `update` | `update` | 60 |
| 5 | `create` | `create` | 42 |
| 5 | `url` | 作成したIssueのURL(`urlsplit`) | 56 |
| 6 | `existing` | 既存のテスト`scripts/test_issue_body.py`の96件をRustへ向けて流す(下の「群existing」) | 1 |
| | 計 | | 2,535 |

- 判定は群の種類で3つに分ける。
  - `existing`と`timeout-limits`を除く群: 旧版とRustの結果が全件で一致する(決定で比べないとした欄は、その規則で一致する)。
  - `timeout-limits`: 検査の入口の結果が固定期待と全件で一致する(終了2・標準出力なし・診断の1行・gh も git も起動しない)。
  - `existing`: 既存のテストの期待と全件で一致し、差し替えた`SCRIPT`を起動したテストがちょうど91件である。
- 単位6のcommit(fe8c216)の記録: 2,535件で一致2,530・記録だけ5・不一致0・未実施0(作業機のLinux x86_64)。単位5(9f2d9d5)は2,534件で一致2,529・記録だけ5だった。
- 記録だけの5件は、入っていない地域設定の名前の件である(2026-11-12 08:55の決定。群`startup`の4件と`child`の1件)。件の数は、その機械に入っている名前で変わる。
- 群`checkbox`と`snapshot-file`は、単位2のcommitの記録(83件・344件)から、単位5で2件ずつ増えた(新しい控えの分)。
- CIの機種ごとの件数と未実施の件数は未確認である(PRのCIで確かめる)。

#### 比べる中身(R4J)

- 1件は、旧版とRustを、同じ絶対パスのフォルダで順に起動する。
  - 起動の前に毎回、作業のフォルダ・偽の gh の状態・偽の git と ssh の設定を、同じ雛形から作り直す。
  - 旧版とRustには、同じ引数と同じ環境を渡す。
- 比べる欄は次のとおりである。
  - 終了値と信号・標準出力と標準エラーのバイト列。
  - 作ったファイル(名前・種類・mode・中身)と、入力が変わらないこと。
  - 偽の gh・git・ssh の呼出しの記録(argv・標準入力・環境の値の集合・fd・信号のmaskと扱い・作業ディレクトリ・umask・`RLIMIT_FSIZE`)。
  - 終わった後に子が残らないこと。
- 置き換えてから比べる欄は、決定で比べないとした次の3つだけである。
  - 呼出履歴の`File`欄の、旧版と標準ライブラリのパス(固定名にする)。
  - 起動の失敗の`Current thread`の値(形式だけを確かめる)。
  - Macの`__CF_USER_TEXT_ENCODING`(値と有無を記録する)。
- 子(旧版・Rust)の起動の仕方は次のとおりである。
  - 比較器は、`r4j_probe.c`の起動の道具を、`scripts/support_native.py`の`run_command`で起動する。
  - 起動の道具が、標準入出力の向き・fd 3・資源の上限・信号の扱いとmaskを作ってから、試す処理を起動する。
  - 疑似端末の件だけは、`subprocess.Popen`とR4Uの`check_r4u.read_pty`で流す。
  - 残った子は、`scripts/support_proc.py`で確かめて片付ける。
- 書き込みの故障は2つの差し込みで当てる。
  - R4Uの`r4u_write_shim.c`: fdごとの回数か中身の頭で当てる。旧版とRustの両方へ、同じ形で差し込む。
  - 親だけに効く差し込み(`r4j_parent_shim.so`・`.dylib`): 試す処理(親)の中だけで効く。
    - 「停止:」の書き込みを失敗させる25件で使う(群`child`の9件・`update`の5件・`create`の3件・`url`の3件・`json-depth`の5件)。
    - 件ごとに、失敗させた書き込みがちょうど1回かを確かめ、標準エラーを全バイト比べる。
    - 仕組みと作った理由は、[設計の比較器の部品](design.md#比較器の部品issue-498の変更箇所と時点への補足)にある。
- 時間切れの比較は、検査の入口の短い時間で行う(2026-11-11 22:31の決定)。
  - Rustには`R4J_TEST_LIMITS=<gh の秒>,<ssh の秒>`を渡す。旧版にも同じ環境で渡す(旧版は読まない。子が受け継ぐ環境を同じにするため)。
  - 旧版は、`issue-body.py`の`TIMEOUT = 60`と`origin-repo.py`の`SSH_TIMEOUT = 10`の2行だけを、同じ値に置き換えたコピーを起動する。
  - コピーは、比較器の一時フォルダに、原本と同じ並びで置く。
  - 比較器は、原本から2行だけを置き換えたことを確かめてから使う。
- 上限は次のとおりである。どの上限の時間切れも合格にしない。
  - 1回の起動は30秒。群`timeout-real`の gh の件は90秒(60秒の時間切れ+余裕)、`ssh -G`の件は40秒(Issue #498のTask 1.3の値)。
  - 1件(旧版とRustの組)は、2回の起動の上限の和に準備の10秒を足した値(gh の実時間の件は190秒)。群`existing`の1件は900秒。
  - 全体は1200秒(`tests/issue_body.rs`の`DEADLINE`)。R4Uの全体900秒+実時間の2件を直列に流した合計+余裕で決めた。
- 群`timeout-real`は、`R4J_TEST_LIMITS`を渡さずに流す。出力の全部を比べ、加えて所要時間が、gh は60〜80秒、`ssh -G`は10〜30秒の範囲にあることを確かめる。
  - 単位6で、1回の起動の上限を設計の値に合わせた(gh 100秒→90秒・`ssh -G` 60秒→40秒。単位3では100秒・60秒で作っていた)。所要時間の範囲のほうが上限より狭いので、合否は変わらない。

#### 群existing(既存のテストをRustへ向ける)

- 比較器は、`scripts/test_issue_body.py`を読み込み、モジュールの`SCRIPT`だけを、Rustの検査入口を起動する小さなコピーに差し替えて、全部のテストを流す(Issue #498のTask 6.1)。
  - 差し替えたスクリプトは、SIGPIPEとSIGXFSZを既定へ戻してから、検査入口を`--issue-body-fixture <引数…>`で起動する(旧Pythonが起動の時に無視へ変えた扱いを、Rustへ受け継がせないため)。
  - 期待値の計算に使う`ISSUE_BODY`(`raw_sha`・`body_digest`)は、旧版のまま使う。
- 合格の条件は次の4つである。
  - 96件のテストが全部通る(落ちた・飛ばした・予期しない成功が0件)。
  - 差し替えた`SCRIPT`を起動したテストが、ちょうど91件である。数えないのは、`check_checkboxes`を直接呼ぶ4件と、偽の gh をじかに起動する1件である。
  - テストの外の起動が0回である。テストのIDは`startTest`から`stopTest`の間だけ持ち、外(`setUpClass`など)で1回でも起動すれば不合格にする。
  - 900秒の上限に当たらない。
- 旧版に向けた通常の実行(`run-all.py`)は、今までどおり残る。

#### 完了条件3の件(snapshot-basic)

- Issue #498の完了条件3の件`snapshot-basic`は、旧版とRustの比較に加えて、両方の出力を1つずつ固定の期待と比べる(commit fe8c216)。
- 確かめるのは、終了0・標準出力が1行のJSONで鍵が14個の決まった順(`body`が無い)・`repo`などの値・`o.json`と`b.md`があること・`b.md`の中身・偽の gh の呼出しの順(`issue view`→`api user`→`api graphql`)である。
- 2つのファイルのmodeは、`0o600`から、比較器を起動した環境のumaskを除いた値と比べる(umask 022なら`0600`)。比較器は、起動の時に1回だけumaskを読む。

#### 信号のケースの比べ方(R4J)

- SIGINTは、2026-11-11 22:31の決定の欄を比べる。信号で終わること・終了値・呼出履歴の最初の行と最後の行`KeyboardInterrupt`・それまでの標準出力・子を残さないことである。呼出履歴の途中の行は比べない。
- SIGTERMは全バイトを比べる。旧版もRustも子を残すので、比較器は残った子を数えて記録し、片付ける。
- 送る時点は、偽物の記録が現れてから0.5秒後である(比較器の`SIGNAL_DELAY`。2026-11-28の管理担当の判断)。
  - 記録の直後に送ると、旧版がまだ`Popen`の中にいて、旧版だけ子が残ることがある。記録の直後に送る版をCPUに負荷をかけて流したところ、群`sigint`の20回のうち8回で起きた(2026-11-27の実測。比較器の注にある)。
  - 送った後に、比較器が`<件>/ctl/signaled`を作る。偽物の応答(`until`)は、これを待ってから終わる。

#### Macで行わないケース(R4Jの閉じた一覧)

Macで流さなくてよいのは、次の3つの条件に当たる件だけである。ほかの未実施は失敗にする。Linuxでは未実施を認めない。

1. `/dev/full`を使う件(Macに`/dev/full`が無い)。同じ書き込みの失敗は、差し込みと`RLIMIT_FSIZE`(起動の道具の`--rlimit-fsize`)の件で確かめる。
2. UTF-8でない名前のファイル・フォルダを作る件(APFSはUTF-8でない名前を作れない)。UTF-8でない引数・環境変数の件は流す。
3. 共有ライブラリの差し込みが、旧版かRustの書き込みに効かないと分かった件。比較器が試しの1回で効くかを確かめ(`probe_shim`・`probe_parent_shim`)、その結果を記録の行に出す。

- 未実施の件は、件数と理由を出し、成功に数えない。
- PR #564の最初のCI(Native 46346532648。直す前)のMac 2種類(x86_64・arm64)で分かったことは、次のとおりである。
  - 差し込みは、2種類とも効いた。`probe_shim`と`probe_parent_shim`の行が、どちらも「効く」(旧版2回・Rust2回の書き込みを記録した)だった。
  - 未実施は53件で、どれも閉じた一覧の中だった(1の`/dev/full`が52件・2のUTF-8でない名前が1件)。
- 直した後のMacの未実施の件数は、未確認である(次のPRのCIで確かめる)。
- 閉じた一覧の2で数える件は、直した後に増える見込みである(推測)。
  - 直す前は、件のフォルダの親を作る所(`os.makedirs`)で拒否された件が、比較器の例外として不一致になっていた(群`origin`の`origin-dir-non-utf8`の1件)。
  - 直した後は、親のフォルダを作るときに拒否された件も、閉じた一覧の2の未実施にする。

#### 自己検査(`test_r4j.py`)

67件である(commit fe8c216)。0件・skip・失敗のどれかがあれば終了1にする。次を確かめる。

- 単体: 固定名の対応づけ・`Current thread`の形式・比べる欄・群の数え方(0件の群・重なったID)・呼出しの記録の形・道具の起動の設定・段の表の照らし方・`values.json`の食い違い。
- 実際の子: `r4j_probe.c`と`r4u_write_shim.c`を一時フォルダで組み、旧版と、旧版をそのまま動かす偽の検査対象(合格するはずの組)と、1つの欄だけを変える偽の検査対象を比べる。変える欄は、終了値・信号での終わり方・標準出力の1バイト・標準エラーだけ・ファイルのmode・余分なファイル・入力ファイルの書き換え・呼出しの順・gh のargv・標準入力・子の環境(`GH_PAGER`を落とす)・子へ渡すfd(fd 3)・子の信号のmask(空にする)・作業ディレクトリ・残った子・時間切れである。
  - 単位3の分として、git の子の環境に余分な変数を足す(`git-env`)・`ssh -G`を起動せずに時間切れにする(`ssh-skipped`)・SIGINTを飲み込んで別の終了値で終わる(`sigint-swallow`)・`R4J_TEST_LIMITS`を読まない(`limits-ignored`)偽物もある。
  - どれも不合格になることを確かめる。
- 差し込み: 効かない差し込みは、試しの1回が効かないと言ったときだけ未実施にすること。親だけの差し込みが親の中だけで効くこと。効かない偽の差し込みを不合格にすること。
- 起動と記録の道具: 作業ディレクトリを消して起動すること・記録の道具が記録の後に`RLIMIT_FSIZE`の柔らかい上限を上げること・生の環境の項目をそのまま渡すこと。

#### 負荷の下の確かめ(R4J)

Issue #498のTask 1.3は、プロセスと時間を扱う自己検査を、CPUに負荷をかけた状態で20回続けて流し、毎回合格することを求める。

- 負荷の下の20回は、単位1〜4で、時間と信号を扱う所(子の起動・時間切れ・SIGINTの群とplatformの部品)を作ったときと変えたときに流した。どれも20回中20回合格した(実装担当の報告)。
- 単位1・単位2: 比較器の自己検査(`test_r4j.py`)を、CPUに負荷をかけて20回続けて流し、20回中20回合格した(実装担当の報告と、管理担当の依頼文の記録)。
- 単位3: platformの`issue_body`の検査・群`timeout`・`timeout-limits`・`sigint`の28件・`test_r4j.py`を流した。レビューの指摘を直した後も、20回中20回合格した。
- 単位4: platformのcrateの全部の検査・群`timeout`(実時間の群`timeout-real`の2件は除く)・`timeout-limits`・`sigint`・`test_r4j.py`を流した。単位4の2回目の直しは、時間と信号を扱う所を変えていないので流していない。
- 単位5・単位6: 時間と信号を扱う所を変えていないので、負荷の下の20回は流していない(実装担当の報告)。
- 負荷の本数の決まり(8本まで・機械全体で同時に1本・共有の記録に始めと終わり・15分まで)は、2026-11-28 12:05の全担当への決まりである。
  - 単位1〜3の負荷の下の確かめは、この決まりができる前に流した。
  - R4Jの実装担当へこの決まりを伝えたのは、13:17(単位5の依頼の時)である。
  - 単位1〜4で負荷を何本にしたかは、記録に無い(未確認)。
  - これから負荷の下の確かめを流すときは、この決まりに従う。

#### R4Jの時間の記録

- 作業機(Linux x86_64)の`--r4j-compare`の比較1回は、次のとおりだった(実装担当の報告)。
  - 単位3の途中: 1,562件で141.6秒。
  - 単位5の1回目のレビューの前: 2,517件で151.3秒。
  - 単位6のcommitの前後: 2,535件で約144〜164秒(`native/ci/README.md`の記録の163.5秒を含む)。`build.py r4j --platform linux-x86_64`は終了0で、全体2分51秒(ビルドを含む。2026-11-28)。
- 群`timeout-real`の2件は、延べ140.8秒だった(単位3)。ほかの群と同時に流すので、全体の秒には足し算で効かない。
- CIの機種ごとの時間とrunの番号は未確認である(PRのCIで確かめる)。

#### R4JのCIのジョブの数

- R4J(#498)の`r4j`を足した後の`native.yml`は、ジョブの定義が30個で、matrixを展開した実行が87件である(2026-11-30に、R4X-1(#545)の`implement-agent`・`implement-agent-universal`を含むmain `7bc3631`を取り込んだ後に数えた。1回目の取り込み〈D2(#542)を含むmain `9cfa51d`〉の後は28個・81件だった)。R4Jで増えたのは、`r4j`の定義1個・実行4件である。
- R4D-2b(#541)の`r4d2b`を足した後の`native.yml`は、ジョブの定義が31個で、matrixを展開した実行が91件である(2026-12-25に、main `7937d33`の上で数えた)。増えたのは、`r4d2b`の定義1個・実行4件である。#475の`implement-guard-take`・`implement-guard-take-universal`(定義2個・実行6件)と、#494の`r4q`(定義1個・実行4件)を含めて数えた値は、定義34個・実行101件である。`check_workflow.py`の`REQUIRED_NATIVE_JOBS`も34個である(どちらも2026-12-25に数えた)。
- R4D-3b(#544)の`r4d3b`を足した後の`native.yml`は、ジョブの定義が35個で、matrixを展開した実行が105件である(2026-12-26に、main `ad7b99b`の上で数えた)。増えたのは、`r4d3b`の定義1個・実行4件である。`REQUIRED_NATIVE_JOBS`も35個である。
- R4D-4(#486)の`r4d4`を足した後の`native.yml`は、ジョブの定義が36個で、matrixを展開した実行が109件である(2026-12-26に、R4D-3bの`168a5f2`の上で数えた)。増えたのは、`r4d4`の定義1個・実行4件である。`REQUIRED_NATIVE_JOBS`も36個である。
- R4D-5(#487)の`r4d5`を足した後の`native.yml`は、ジョブの定義が37個で、matrixを展開した実行が113件である(2026-12-27に、R4D-4の`ab28314a`の上で数えた)。増えたのは、`r4d5`の定義1個・実行4件である。`REQUIRED_NATIVE_JOBS`も37個である。

#### R4Jの未確認の条件

- Macの実機の動き。CIの`r4j`のMacの回で確かめる(上の閉じた一覧と、[設計の未確認の条件](design.md#r4jの未確認の条件))。
- 比較器と自己検査を、3.10.11でない`python3`で動かしたときの動き。
- PR用の必須CIと、最新のmainを含む最終のSHAでの全回帰テスト(回帰テストをすべて流すこと)。
- 製品の入口へつないだときの動作。

CIでの必須の経路(ジョブ`r4j`と`build.py r4j`)は、[CI入口の説明](../native/ci/README.md#r4jの必須比較)にある。
R4Jは検査用の実行物を別に作らない。CIの転送と、配布用の`native-dist.tar`は変わらない。


### R4Kの比較

#588の実装の担当の選択の保存(旧`implementer-choice.py`)は、製品CLIへ未登録・未配布の開発用実装である。
[契約と認めた差](design.md#実装の担当の選択の保存r4k)、[APIと入口](../native/README.md#実装の担当の選択の保存r4k)を参照する。
比較は`cargo test --locked`では流れない。比較器`check_implementer_choice.py`を直接流すか、CIの必須ジョブ`r4k`・`r4k-universal`で流す。
比較器は、旧版とRustの検査入口(検査専用の実行物`implementer_choice_contract`)を、同じリポジトリと同じパスで順に起動して比べる。

```text
check_implementer_choice.py
  -> 前提の確かめ(版・標準ライブラリ・旧版 3 本の SHA-256・件の一覧・差し込みの名前・ランナーの一覧)
  -> 自己検査 test_implementer_choice.py(48 件)
  -> 比較 1529 件(1 件ごとに、旧版 → 設定の置き場の作り直し → Rust)
  -> 利用者の本物の保存ファイルの場所が変わっていないことの確かめ
```

#### 流し方と要る物(R4K)

どれかが欠けると、省かずに失敗する(skipにしない)。

- 比較器を動かす本家CPython 3.10.11とPyYAML 6.0.3。比較器は、このPythonで旧版を動かす。標準ライブラリ20本のSHA-256を、本家の値と照らす。
- root以外の通常利用者。
- Cコンパイラ`cc`。起動した道具の記録係(`recorder.c`)を作る。
- `git`・`grep`・`bash`・`python3`・`sh`。Linuxでは、GNUの`grep`と`/dev/full`も要る。
- Linuxでは、旧版を動かすbash 5.2.21(2026-11-12 00:35の決定の基準の版)。基準と違うbashのLinuxでは、全件の比較は不合格で終わる。合格は、bash 5.2.21の機械(CIのUbuntu 24.04か、その容器)で取る。
  - 違う版の機械でも、`SHLVL`のほかの全部の欄を比べる。ほかに違いが無ければ、最後の行は`不合格: bash <版> では中の grep の SHLVL を比べられない(基準は 5.2.21。ほかの違いは無い: <件数> 件)`になる。
  - `--only`で一部だけを流すことは、違う版の機械でもできる(終了3)。
  - 容器で流すときは、`docker run`に`--init`を付ける。親を失ったプロセスを回収する物が容器の中に無いと、止めた道具の番号が残り、`道具か、その親の番号 <番号> が残っている`で不合格になる。
  - 容器の中の`HOME`は、`/tmp`の外に置く。旧版が`/tmp`の下の置き場を断るので、比較器は始める前に止まる。

リポジトリ直下で実行する。出力先とvenv(Pythonの依存を分ける環境)はリポジトリの外に置く。次はLinux x86_64の例である。

```bash
uv python install 3.10.11
r4k_venv="$(mktemp -d)"
"$(uv python find 3.10.11)" -m venv "$r4k_venv"
"$r4k_venv/bin/python" -m pip install -r requirements-dev.txt
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && cargo test --locked -p dev-workflow-cli --example implementer_choice_contract -- \
  --skip environment_guard:: --skip diff_snapshot::)
(cd native && cargo build --release --locked --target x86_64-unknown-linux-musl \
  -p dev-workflow-cli --example implementer_choice_contract)
"$r4k_venv/bin/python" -B native/ci/check_implementer_choice.py \
  --fixture "$CARGO_TARGET_DIR/x86_64-unknown-linux-musl/release/examples/implementer_choice_contract"
```

- 合格の条件は、最後の行が`合格: 1529 件(未実施 0 件)`で、終了0であること。違いがあれば、`違い: `の行を出して終了1にする。
- 単体検査は34件である。`--skip`は、同じ実行物に取り込んだS2EとS3Dのテストを外す。その2つは、元のexampleの行で流す。

| 引数 | 働き |
|---|---|
| `--fixture <絶対パス>` | 検査入口。無い・実行できないなら失敗にする |
| `-j <数>` | 同時に流す件の数。既定はCPUの数(上限4) |
| `--only <名前の始め>` | 名前がこの字で始まる件だけを流す。自己検査は流さない。違いが無くても終了3で、合格の代わりにしない |
| `--max-failures <数>` | 違う件がこの数を超えたら、残りを始めない |
| `--self-compare` | Rustの代わりに旧版をもう1回流す。比較器を直すときに使う。違いが無くても終了3 |
| `--write-expectations` | 旧版だけを流して、固定期待`cases.json`を作り直す。Linuxで全部の件から作る。終了3 |
| `--measure-real-grep <回数>`・`--load <本数>` | 比べずに、本物の`grep`を測る(下の「本物の`grep`の測定」)。合格でも終了3 |

#### 群と件数(R4K)

群は、ケースのまとまりである。件数と名前の一覧のSHA-256は`cases.json`で固定する。違うときと、0件の群があるときは不合格にする。

| 群 | 中身 | 件数 |
|---|---|---|
| `args` | 使い方の誤り・`--help`の幅・名前と16進の境目・`--launch`の4,096と4,097バイト | 183 |
| `short` | `status`の短い形の判定・`approval_count` | 30 |
| `long` | 判定の表の10行・組の5つを1つずつと2つずつ変える | 43 |
| `store` | 壊れた保存ファイル・持ち主・権限・種類・大きさの境目・深い入れ子 | 246 |
| `place` | `HOME`と`XDG_CONFIG_HOME`・`/tmp`・`$TMPDIR`・リポジトリの中・リンクの連鎖 | 106 |
| `repo` | worktree・サブモジュール・bare・symlink越しと相対の`--project`・`GIT_*`の注入 | 49 |
| `config` | `.codex`の有無・並び・symlink・2,000項目と16 MiBの境目・読めない権限 | 35 |
| `record` | 作る・選び直す・承認し直す・9件目・65個目・21・22・大きさの境目・umask | 55 |
| `crash` | 保存の途中の11の点でのSIGKILL・書き込みと`fsync`と改名と`mkdir`の失敗・`RLIMIT_FSIZE` | 51 |
| `race` | 読む間と書く直前の、書き換え・差し替え・symlinkへの入れ替え | 39 |
| `secret` | profileの形・無視された物・大文字小文字・`--cwd`の形・当たりが2万件 | 127 |
| `part` | 子の打ち切り・終了値・出力の形の崩れ・起動できない・標準エラーに文を出す`grep`の24件 | 118 |
| `runtime` | Pythonの起動の環境変数・標準入出力の故障・閉じたfd・信号・`SIGCHLD`を無視した起動 | 140 |
| `tools` | PyYAMLが無い・bashが無い・bash 3.2の代わりの物・`-z`を読まない`grep` | 7 |
| `random` | 固定したシード値から作る、保存ファイルと引数の組み合わせ | 300 |
| 合計 | 15群 | 1529 |

#### 比べる中身(R4K)

- 終了値・標準出力・標準エラーの全バイト。旧版の呼出履歴のパスは、固定名にしてから比べる。
- 残ったファイルの名前・種類・権限・中身・リンクの数。設定の置き場のほかが変わったら不合格にする。
- 起動した`git`・`grep`の記録。引数・環境・作業フォルダ・標準入力の中身・umask・信号の扱い・開いているfd・セッションとプロセスグループの先頭かどうかを比べる。比べない物は、下の「起動の記録の例外」だけである。
  - `PATH`の先頭に、Cで書いた記録係を置く。記録してから、本物へ替わるか、決めた動きをする。
  - `python3`・`bash`・`sh`の所にも置く。Rustが1回でも起動したら不合格にする。
- 2つの子(自分の実行物)の引数・環境・新しいセッションかどうか。旧版は起動器が、Rustは差し込みが記録する。Rustの記録は、起動に使う指定そのもの(`part::Plan`)から作る。
  - 記録とは別に、子の中の`git`と、正規表現を作る子の中の`grep`が、親である子の新しいセッションの中にいることを、起動した道具の側から測って比べる。
- 止めた後に残った道具の数。Rustが旧版より多ければ不合格にする。`secret-set`の件では、旧版の数を固定期待の`left`に置く。
- `secret-set`の件では、旧版も置き場を変えないこと(流す前と同じこと)。
- 旧版の結果と、固定期待`cases.json`・件ごとに手で書いた終了値。旧版の動きが変わったら不合格にする(流すたびに変わる2件は、下の決まりで確かめる)。

伏せる値は、時刻を与えない2件(`record-create-approval-real-time`・`record-update-approval-real-time`)の`approved_at`と、それで変わる`store_sha256`だけである。伏せる前に、残ったファイルから計算した値と同じことを確かめる。

全部の件で、差の種類に関係なく次を守る。

- 旧版が`external`でないのにRustが`external`なら、不合格にする。
- 旧版の`secret-set`が失敗でRustが成功したら、名前で決めた例外のほかは不合格にする。例外は`tools-no-yaml`・`tools-no-bash`・`tools-old-bash`・`runtime-sigchld-no-match`と、Macだけの`tools-mac-system-grep`の5件で、集合が期待と同じことも求める。
- `grep`の確かめは、本番の直前に、本番と同じ形でちょうど1回あることを求める。

認めた差の確かめ方は次のとおりである。差の中身は [設計](design.md#r4kで認めた差)にある。

- 決まった結果の差は、件ごとに旧版とRustの期待を1つずつ持つ。違いが無くなったときも不合格にする。
  - `runtime-sigchld-git-fails`だけは、本物のMacでは差が無い。Macのカーネルは、`SIGCHLD`を無視した親の子を自動で回収せず、旧版も本当の終了値を読むためである。
  - そこで、本物のMacでは普通の件と同じ全部の一致を求め、Rustの期待も満たすことを求める。模擬はLinuxのカーネルで動くので、Linuxと同じ扱いにする。
- 標準入力を読まずに終わる偽物の`grep -Eiqz`のうち、終了値1・2の短い文の2件(`part-grep-noise-unread-Eiqz-short-exit-1`・`part-grep-noise-unread-Eiqz-short-exit-2`)は、旧版と全部同じか、決まった形の終了20(終了コード-13)だけを受ける。その形でも、ファイルの変化なしを求める。
- 終了値0の2件(`part-grep-noise-unread-Eiqz-short-exit-0`・`part-grep-noise-unread-Eiqz-1-mib-exit-0`)は、旧版も流すたびに変わる。固定期待には、旧版の結果の代わりに、変わる件だという印と、残った道具の数だけを置く。
  - 旧版は毎回流し、終了値が20か0のほかなら不合格にする。
  - Rustには、終了20・標準出力が空・決まった1行・ファイルの変化なしと、中の`grep`の起動の回数を求める。終了コード2の回は6回ちょうど、-13の回(短い文の件だけ)は2〜6回で最後が`grep -Eiqz`である。
- 偽物の`grep`の24件のうち、残りの20件は、fd 2の種類と、下の`SHLVL`のほかの完全な一致を求める。

起動の記録の例外(旧版と同じことを求めない所)は、次のとおりである。

| 当たる所 | 比べない物 | 代わりに確かめること |
|---|---|---|
| 正規表現を作る子の中の`grep -Eqz`・`-Eiqz` | fd 2の種類 | 旧版が`/dev/null`、Rustがパイプであること(毎回) |
| 同じ`grep`(旧版を動かすbashが5.2.21でないときだけ。全件の回は合格にしない) | 環境の`SHLVL`の値 | `SHLVL`があること。`_`・`PWD`・`OLDPWD`を含むほかの環境は比べる |
| 終了値1・2の偽物の2件が、-13で終わった回 | 落ちた後の起動 | Linuxでは、落ちるまでの起動が旧版の始めの部分と同じで、最後が`grep -Eiqz`であること。Macは旧版を流さないので、最後の起動の形だけ |
| 終了値0の偽物の2件 | 起動の1回ずつ(`git`も含む) | 中の`grep`の回数・-13で終わった回の最後の形・fd 2の種類・2つの子の起動・残ったファイル |
| `SIGCHLD`を無視して起動した件 | `SIGCHLD`の欄の一致 | 旧版が無視、Rustが既定であること |
| `grep`の確かめの時点で止まる件 | 旧版の本番の`grep` | ほかの起動は旧版と同じであること |
| 差を認めて期待を固定した件と、Macの`secret-set` | 起動の1回ずつ | 固定の期待と同じ結果であること・残ったファイル・残った道具の数・Rustが`python3`・`bash`・`sh`を起動しないこと・中の`grep`のfd 2の種類。Macの`secret-set`では、2つの子と中の`grep`のセッションも見る |

- Rustだけにある`grep`の確かめの1回は、上の決まりで確かめてから、起動の記録から外す。
- Macの`__CF_USER_TEXT_ENCODING`は、どの起動でも環境の比較から外す(2026-11-12 02:41の決定)。
- bashの版は、旧版が使うbashの`BASH_VERSINFO`から取る。取れなければ不合格にする。
- `SHLVL`を比べなかった回は、`bash <版>: 中の grep の SHLVL は比べていない(基準は 5.2.21)`の行を、最後の行より前に出す。全件の回は、ほかに違いが無くても不合格(終了1)にする。

#### 利用者の設定に触れないための確かめ(R4K)

- 件の`HOME`・`XDG_CONFIG_HOME`・`TMPDIR`は、使い捨ての場所へ必ず向ける。
- 始めと終わりに、利用者の本物の保存ファイルとそのフォルダを`lstat`する。有無・番号・権限・大きさ・時刻が変わっていれば不合格にする。中身は読まない。
- 作業の場所は`/tmp`の外に作る。旧版が、`/tmp`の下の置き場を拒むためである。手元では`~/.cache/workflow-test-r4k/`、CIでは`RUNNER_TEMP`の下に作り、終わったら自分が作った分だけを消す。

#### 差し込み(R4K)

検査入口だけが、環境変数`DEV_WORKFLOW_R4K_TEST_HOOKS`(指示を書いたJSONのファイルの絶対パス)を読む。旧版の側は、起動器`legacy_hooks.py`が同じJSONを同じ意味で当てる。鍵の一覧は [native/README.md](../native/README.md#検査入口r4k)にある。

- 途中で止める件・失敗させる件・時刻や実行者の番号を与える件で使う。形が違えば終了97にする。
- リンクの連鎖・深い入れ子のJSON・呼出履歴を出す件・信号の件では、旧版を起動器なしで流す。起動器の分だけ呼び出しの段が増え、旧版の再帰の上限が早く来るためである。
- この名前を持つソースが検査入口だけであることを、比較器が毎回確かめる。
- 件`runtime-child-hooks`は、差し込みの名前が`git`と`grep`の環境に漏れないことを確かめる。

#### 本物のgrepの測定(R4K)

標準入力を読まずに終わる`grep`では、Rustが終了20で止まることがある。本物の`grep`では起きないことを、次で測る。

```bash
"$r4k_venv/bin/python" -B native/ci/check_implementer_choice.py \
  --fixture <implementer_choice_contract の絶対パス> --measure-real-grep 200 --load 8
```

- 最後の行が`測定だけ: 800 回で -13 は 0 回(合格ではない)`で、終了3なら、起きなかったことになる。
- 組は、当たる・当たらない × 最短のパス`x`(1バイト)・最長のパス`src/app.ts`(10バイト)の4つである。中の`grep`へ渡るパスは、コードに固定された5つだけである。
- 比べるために、標準入力を読まずに終わる偽物も同じ負荷で流す。Linuxでは、これが1回も落ちなければ、測定に感度が無いとして不合格にする。

| 機械 | `grep` | 負荷 | 本物の`-13` | 偽物の`-13` |
|---|---|---|---|---|
| Linux x86_64(2026-12-27) | GNU grep 3.7 | 8本 | 4組 × 200回を2度(計1,600回)で0回 | 200回中5回と3回 |
| Mac x86_64(CIの`macos-15-intel`。2026-12-27) | BSD grep 2.6.0-FreeBSD | 8本 | 4組 × 200回を3度(計2,400回)で0回 | 200回中22回・11回・15回 |
| Mac arm64(CIの`macos-15`。2026-12-28) | BSD grep 2.6.0-FreeBSD | 8本 | 4組 × 200回(計800回)で0回 | 200回中15回 |

終了値0の短い文の件(`part-grep-noise-unread-Eiqz-short-exit-0`)を、Rustだけで600回流した分布は次のとおりである(Linux x86_64・2026-12-27)。600回とも終了20で、標準出力は空だった。

| 終わり方 | 中の`grep`の起動の回数 | 回数 |
|---|---|---|
| 終了コード2 | 6回 | 118 |
| 終了コード-13 | 2回 | 166 |
| 終了コード-13 | 3回 | 118 |
| 終了コード-13 | 4回 | 96 |
| 終了コード-13 | 5回 | 66 |
| 終了コード-13 | 6回 | 36 |

- 終了コード-13の回は、合わせて482回である。
- 型の確かめの1回の後に、固定の5つのパスを順に当てる。どのパスの書き込みで落ちるかで、回数が2〜6回に分かれる。

#### 自己検査とわざと壊したコピー(R4K)

- 自己検査は48件である。1つだけ違う結果を渡し、比較器がそれぞれ不合格にすることを確かめる。比較器が比較の前に必ず流す。飛ばした件があれば不合格にする。
- わざと壊したコピー(1件に1つの不具合を入れたRustのソース)は99件である。判定の条件・置き場の検査・上限・保存の順・子の止め方・機密ファイルの集合の確かめを、1つずつ壊す。
- 全部を比較器が不合格にすることを、次で確かめる。リポジトリのソースは変えない。CIでは流さず、手元で全部を流す。

```bash
"$r4k_venv/bin/python" -B native/ci/implementer_choice_mutations.py --work <リポジトリの外の空のフォルダ>
```

- 合格の条件は、最後の行が`合格: 99 件の変異を、全部見つけた`で、終了0であること。2026-12-27に手元で99件の全部を1回で流し、全部見つけた。
- ほかに、結果に出ないので数えない物が2つある。名前と理由は、流すたびに`見分けられない変異(数えない): `の行に出る。

#### Macで流さない件(R4K)

- `status`と`record`の群は、Macでも旧版と直接比べる。
- `secret-set`の件は、Linuxで旧版から取った固定期待と比べる。Macには、bash 4.0以上とGNUの`grep`が無いためである。
  - 固定期待で比べるどの件でも(差を認めた件を含む)、置き場が流す前と同じことと、残った道具の数が固定期待の`left`以下であることを求める。
  - `grep`は、Pythonで書いた代わりの物`fake_grep.py`を使う。本物と同じ答えを返すことは、Linuxの群`secret`の件で毎回確かめる。
- 次の件はMacでは流さない。比較器は件名と理由を`未実施: `の行に出す。合格の件数には数えない。
  - 本物のMacでは、1499件を流し、31件が未実施になる。合格の最後の行は`合格: 1499 件(未実施 31 件)`である。
  - Linuxでの模擬(`R4K_SIMULATE_MAC=1`)では、1498件を流し、32件が未実施になる。模擬にはMacに元からある`grep`が無いので、`tools-mac-system-grep`を未実施に数えるためである。
  - どちらも足すと1530件になる。`tools-mac-system-grep`はMacだけの件で、Linuxの1529件の一覧に入っていないためである。

| 理由 | 件 | 件数 |
|---|---|---|
| `devfull` | 出力の行き先が`/dev/full`の件(Macに`/dev/full`が無い) | 24 |
| `rawname` | UTF-8でない名前のファイルを作る件 | 7 |
| `system-grep` | `tools-mac-system-grep`(Macに元からある`grep`で`secret-set`を流す)。模擬のときだけ未実施 | 1 |

- `tools-mac-system-grep`は、終了0・標準出力が正しい集合(旧版から作った`secret-declared`の固定期待と同じ)・標準エラーが空の1つだけを受ける。終了20も不合格にする。残ったファイル・残った道具の数・2つの子の起動の確かめは、ほかの`secret-set`の件と同じである。
  - 本物のMacでは、流した件に数える。2026-12-27にIntelのMacで動きを記録し、その結果に固定した。AppleのMacでも同じ結果だった。旧版は、Macのbash 3.2では終了20になる(差の種類は`tools-old-bash`と同じ)。
  - 模擬では、その機械の`grep`で同じ道を流して違いを見るが、件数は未実施に数える。
- Linuxでは1件も外さない。`/dev/full`が無ければ不合格にする。
- `R4K_SIMULATE_MAC=1`を付けると、Macの経路をLinuxで流せる。合格しても終了3で、Macの合格の代わりにしない。
- Macの実機では、Intel(`macos-15-intel`。2026-12-27に2回)とApple(`macos-15`。2026-12-28に1回)のどちらも`合格: 1499 件(未実施 31 件)`だった。検査入口の単体検査は34件とも合格だった。
  - 確かめ用のブランチで、その機種だけのビルド(署名なし)を流した。
  - その前のIntelの1回目では、`runtime-sigchld-git-fails`の1件だけが不合格だった。違いが無いことを、差を認めた件の誤りと数えたためである。上のとおり期待を直した。

#### 旧版の回帰テストとの対応(R4K)

`scripts/test_implementer_choice.py`の41件は変えていない。どの件で同じ動きを比べるかは、次のとおりである。

| 旧版のテスト | 比較の件 |
|---|---|
| `test_short_status_separates_internal_from_verify` | `short-absent-codex`・`short-internal-codex`・`short-runner-codex` |
| `test_store_sha256_follows_the_raw_bytes` | `short-runner-codex`・`short-space-after-codex` |
| `test_short_status_without_runner_does_not_judge_mismatch` | `short-other-plain`・`short-other-codex` |
| `test_approval_count_is_the_total_of_all_keys` | `short-counted-*` |
| `test_status_creates_nothing` | `short-absent-*`・`long-row-unset`・`long-row-secret-unknown`・`place-home-only`(残ったファイルの比較) |
| `test_judgment_table_rows` | `long-row-*`の10件 |
| `test_runner_config_changes_ask_again` | `long-row-config-changed`・`config-absent`・`config-file`・`config-empty-dir` |
| `test_symlink_in_the_config_tree_stops` | `config-link-*`・`record-config-link` |
| `test_runner_without_a_config_list_stops` | `long-no-config-list-*`・`record-no-config-list`・`record-create-runner` |
| `test_runner_config_is_read_from_top_to_project` | `config-from-top-to-project`・`config-beside-is-ignored`・`config-below-is-ignored`・`repo-subfolder*` |
| `test_runner_config_over_the_item_limit_stops` | `config-items-2000`・`config-items-2001` |
| `test_runner_config_walk_stops_at_the_limit` | 単体検査`the_walk_stops_at_the_item_limit_without_reading_the_rest`・`config-items-3000` |
| `test_runner_config_over_the_byte_limit_stops` | `config-bytes-*` |
| `test_tuple_sha256_is_the_documented_join` | 群`long`・`config`(`tuple_sha256`の値の一致)・`long-row-secret-unknown` |
| `test_worktree_shares_the_key_and_a_replaced_repo_does_not` | `repo-worktree`・`repo-worktree-approves-main`・`repo-same-path-other-repo` |
| `test_project_that_is_not_git_stops` | `repo-not-git`・`repo-missing`・`record-no-git-before-22` |
| `test_record_creates_the_store_with_private_modes` | `record-create-*`・`record-umask-*` |
| `test_choice_only_keeps_the_approvals` | `record-reselect-keeps-approvals` |
| `test_reapproval_updates_only_approved_at` | `record-reapprove`・`record-update-approval-real-time` |
| `test_ninth_approval_drops_the_oldest` | `record-ninth-*` |
| `test_sixty_fifth_key_drops_the_oldest_key` | `record-key-65-drops-oldest`・`record-key-65-same-times`。`record-key-65-own-is-oldest`(自分の鍵がいちばん古くても残す)は、旧版のテストに無い形を足した |
| `test_store_larger_than_one_mebibyte_after_writing_is_not_written` | `record-size-over-unicode`・`record-size-over`・`record-size-exact` |
| `test_tuple_mismatch_stops_without_creating` | `record-tuple-mismatch-*` |
| `test_store_mismatch_stops_without_writing` | `record-store-mismatch-*`・`record-both-mismatch-is-22`・`args-usage-record-no-expect` |
| `test_symlinked_config_home_can_save` | `place-link-config-record` |
| `test_broken_or_unsafe_store_files` | 群`store`の`text-*`・`value-*`・`repos-*`・`field-*`・`mode-*`・`kind-*`・`size-*` |
| `test_directory_owned_by_someone_else` | `store-owner*`(実行者の番号をずらす差し込み) |
| `test_symlink_swapped_in_after_resolution` | `place-swapped-link*`(パスの解決を差し替える差し込み) |
| `test_store_under_tmp_tmpdir_or_project` | `place-tmp*`・`place-tmpdir*`・`place-inside-repo-*` |
| `test_no_absolute_home_means_no_store` | `place-both-relative*`・`place-both-unset*` |
| `test_ignored_and_declared_secret_paths_are_listed` | `secret-declared` |
| `test_rooted_glob_is_anchored_at_the_top_not_the_management_root` | `secret-rooted` |
| `test_many_ignored_files_do_not_change_the_result` | `secret-many-ignored` |
| `test_sha256_does_not_depend_on_the_order` | `secret-order` |
| `test_tracked_and_untracked_secrets_are_sorted_together` | `secret-tracked-and-untracked` |
| `test_no_match_is_the_empty_sha256` | `secret-no-match` |
| `test_broken_store_does_not_stop_secret_set` | `secret-broken-store` |
| `test_not_git_stops` | `secret-not-git`・`secret-missing` |
| `test_part_that_does_not_finish_is_cut_off` | `part-hang-git-secret`・`part-hang-git-long`・`part-hang-git-record` |
| `test_runner_config_dirs_cover_the_default_table` | 比較器の`check_sources`(Rustの一覧が旧版と同じこと)。旧版と既定表の一致は、旧版のテストが確かめる |
| `test_usage_errors_exit_two_without_side_effects` | `args-usage-*` |

#### R4Kの時間の記録

| 流した物 | 機械 | 時間 |
|---|---|---|
| 比較1529件(4並列。2026-12-27。bash 5.1.16の機械なので、今の決まりでは合格にならない) | Linux x86_64 | 82秒 |
| 比較1529件(4並列。2026-12-27。基準の版の容器、bash 5.2.21。合格) | Linux x86_64 | 76秒 |
| 比較1499件(2026-12-27。2回) | Mac x86_64(CIの`macos-15-intel`) | 222秒・279秒 |
| 比較1499件(2026-12-28) | Mac arm64(CIの`macos-15`) | 133秒 |
| 本物の`grep`の測定(800回と対照200回。2026-12-27。3回) | Mac x86_64(CIの`macos-15-intel`) | 87秒・64秒・83秒 |
| 本物の`grep`の測定(800回と対照200回。2026-12-28) | Mac arm64(CIの`macos-15`) | 61秒 |
| わざと壊したコピー99件(2026-12-27) | Linux x86_64 | 5分53秒 |

#### R4KのCIのジョブと上限

- `r4k`は`build`の後の4機種、`r4k-universal`は`combine`の後のMac 2機種である。
- 上限は、どちらも15分である。式は、比較10分×1回+準備3分+余り2分である。
- 比較の上限は、Macの実機での最長279秒の2倍を、5分単位に切り上げた値である。準備(ジョブの始まりから`build.py prepare`の終わりまで)は、4回の実測で41〜68秒だった。本番のジョブがする成果物の受け取りは測っていない。
- 式と根拠は [CI入口の説明](../native/ci/README.md#r4kの必須比較と検査用実行物)にある。
- 2つを足した後の`native.yml`は、ジョブの定義が44個で、matrixを展開した実行が130件である。`REQUIRED_NATIVE_JOBS`は43個である(2026-12-27に数えた)。

#### R4Kの未確認の条件

- CIの本番の2つのジョブ(`r4k`・`r4k-universal`)の結果と時間。
- 署名後のMac共通の実行物での比較。
- 最新のmainを含む最終のSHAでの全回帰テスト(回帰テストをすべて流すこと)。
- 製品の入口へつないだときの動作。

### R4Qの比較

#494 の品質の実行の子の監督(旧 `check-process.py` と `loop-supervisor.py`)は、製品CLIへ未登録・未配布の開発用実装である。
[契約と全コマンド共通の決定の当て方](design.md#r4q品質の実行の子の監督)、[部品と入口](../native/README.md#r4q品質の実行の子の監督)を参照する。
比較は、テストの引数 `--r4q-compare` を付けたときだけ流れる。`--r4q-compare` を付けない `cargo test --locked`(CI のジョブ `quality`)では流れない。
CI では必須ジョブ `r4q` で流れる(2026-11-12 12:59 の決定)。別に作る検査用の実行物(example)は無い。

```text
cargo test --locked                                   (CI の build。比較は流さない)
  -> r4q(harness = false。crates/cli/tests/r4q.rs)
     -> 「R4Q の比較は流していない: 」で始まる 1 行を出して終了 0(比較の合格に数えない)
  -> r4q_units(固定期待と差し替えの単体テスト)

cargo test --locked -p dev-workflow-cli --test r4q -- --r4q-compare
                                                      (CI のジョブ r4q の build.py r4q)
  -> r4q
     -> python3 -B native/ci/check_r4q.py --rust <今回のテスト実行物>
        -> 旧版(R4Q_PYTHON)・固定期待・Rust の比較 832 件(Linux)
     -> python3 -B native/ci/test_r4q.py(比較器の自己検査 70 件)
```

#### 流し方

要るものは次のとおりである。どれかが欠けると、省かずに失敗する。

- 本家 CPython 3.10.11 と同じ中身で、Linux では pidfd(`os.pidfd_open` と `signal.pidfd_send_signal`)がある Python。旧版を動かす。`R4Q_PYTHON` で渡す。
  - 標準ライブラリの行番号を比べるので、比較器は、旧版の動きに関わる標準ライブラリの固定の一覧を、本家の SHA-256 の表と照らす。違えば失敗にする(skip にしない)。
  - 作業機の uv の 3.10.11 には pidfd が無い。作業機の Ubuntu の 3.10.12 は `argparse.py` の行番号が違う。どちらも失敗する。
  - CI は `actions/setup-python` の 3.10.11 を使う。Linux 2種は pidfd がある。
- 作業機では、本家のソースから 3.10.11 を作る。`libffi-dev` が要る。
  - 本家のソース `Python-3.10.11.tgz` を、空の一時フォルダへ取り出す。
  - 取り出したフォルダで `./configure --prefix=<リポジトリの外の置き場> --without-ensurepip` → `make` → `make install` を流す。
  - 置き場の `bin/python3.10` を `R4Q_PYTHON` に渡す。
  - 作った Python は、`argparse.py`・`subprocess.py`・`json`・`signal.py`・`pathlib.py`・`posixpath.py` を含む8ファイルが、CI の 3.10.11 と同じ中身だった。
- root 以外の通常利用者。
- C コンパイラ `cc`。品質コマンドの代わりに動く観測用のプログラム `r4q_probe.c` を、比較器が一時フォルダで組む。
- 比較器と自己検査を動かす PATH の `python3`(3.10系)。
- `TMPDIR`(リポジトリの外の、自分だけが書けるフォルダ。CI は `RUNNER_TEMP`)。比較器と自己検査は、この下にだけ一時フォルダを作り、作って控えた正確なパスだけを消す。どちらも無ければ止まる(`/tmp` などの共有の場所へは作らない)。

リポジトリ直下で実行する。出力先はリポジトリの外に置く。

```bash
export CARGO_TARGET_DIR="$(mktemp -d)"
rustup target add --toolchain 1.99.1 x86_64-unknown-linux-musl
(cd native && TMPDIR=<リポジトリの外の、自分だけが書けるフォルダ> R4Q_PYTHON=<本家のソースから作った 3.10.11 の python3.10> \
  cargo test --locked --target x86_64-unknown-linux-musl -p dev-workflow-cli --test r4q -- --r4q-compare)
TMPDIR=<同じフォルダ> R4Q_PYTHON=<同じ python3.10> python3 -B native/ci/test_r4q.py
(cd native && cargo test --locked -p dev-workflow-cli --test r4q_units)
```

- Linux は、配布と同じ musl の対象で作る(CI の `build.py r4q` も同じ)。
- `--r4q-compare` を付けない `cargo test --locked` では比較が流れない。`r4q` のテストは `R4Q の比較は流していない: ` で始まる1行を出して終了0になる。これを比較の合格の代わりにしない。
- `--r4q-compare` の入口は `PR_SET_CHILD_SUBREAPER` を設定しない。自己検査の、比較器を KILL した後の補助の回収の確かめが、この前提を使うためである。
- 作業機は、通常の環境か `docker run --init` の容器で流す。子を回収する者のいない環境(init の無い容器など)では、自己検査の確かめが失敗として見つかる。
- 手元の Linux x86_64 での結果: 比較832件・未実施0件・自己検査70件(3件は #610、1件は #623 で足した)。時間は下の「件数と時間」にある。

#### 比べる中身

- 実プロセスのケースは、旧版と Rust を同じ入力・同じ環境で流し、旧版の親・Rust の親 × 旧版の監督・Rust の監督の4つの組で比べる。返す辞書・誤りの文・出力のファイル・記録のバイト列・品質コマンドが見る状態・残るプロセスを見る。
  - 監督の argv は、Linux は `/proc/<pid>/cmdline` で、Mac は `r4q_probe` が `sysctl` の KERN_PROCARGS2 で親の argv を NUL 区切りのまま読む(`ps -o command=` は引数を空白で連ねるので、切れ目を戻せないため)。PR #552 の1回目の PR 用の CI(Native の run 45962269782)で、Mac 2台とも親の argv を読めた。親が生きているはずのケースで読めなければ、両側とも読めなくても不合格にする。
  - Mac の framework 版の Python では、旧版の監督の argv の1つ目が `Python.app` の中の実行物になる。比較器は、比較の前に1回だけその値を確かめて(`旧版の Python の実行物` の行に出す)、旧版の頭の1つ目として、その値だけを受ける。
  - loop.sh の `supervisor-result` を、`scripts/test_loop_supervisor.py` と同じ形で loop.sh から取り出し、旧版と Rust の記録の両方に当てる。
- 実プロセスで起こせない経路(記録の ENOSPC と EIO・pid の再使用・`/proc` の読取りの失敗・EPERM が続く・時計に依る回数など)は、OS の操作と時計を差し替えた単体の比較で比べる。
  - 固定期待は `native/fixtures/r4q/injected.json`(旧版の関数の mock で `gen_injected.py` が作る)。Rust の単体テスト `r4q_units.rs` が、ケースごとに照らす。
  - 比較器は、`R4Q_PYTHON` で `gen_injected.py` を流し直し、`injected.json` とバイト列で同じことを確かめる。
  - Linux と Mac で同じバイト列にするため、`gen_injected.py` は、OS で番号の違う errno と、Linux と Mac の wait の macro で `os.waitstatus_to_exitcode` の結果が違う waitpid の状態を拒む。
  - 自己検査の `InjectedGeneratorTests` が、この拒否(`0x137f`・`0xff`・`0x1157f`・int32 の外などを拒み、21(Linux の SIGTTIN)の停止の `0x157f` を通す)と、その機械の OS の判定が本物の `os.waitstatus_to_exitcode` と同じことを確かめる。Mac の判定(Mac の SDK のヘッダーを読まずに写したもの。未確認)は、Mac の CI のこの検査で本物と照らす。
- 緩める欄は、Issue #494 の閉じた一覧の欄だけである。比較器は、緩めた欄の名前と件数をケースごとに出す。
  - 例: POSIX の方式の grace=0 の時間切れで品質コマンドが受けた TERM の数は、TERM の直後に KILL が来る競り合いで決まるので、両方とも0か1であることを確かめて両方の数を記録する(06:58)。Linux の方式の grace=0 は0回をそのまま比べる。POSIX の方式で grace=0 のときに TERM を送らない誤りは、差し替えの `inj-rc-posix-timeout-grace0` の呼出しの並びで見つける。
  - 例: 群の外の書き手が書き続けるケース(`rc-posix-outside-writer-*`)も、順序を決めない流し方である(06:58)。比べずに記録する欄は、`stdout_sha256`・`stdout_bytes`・`stdout_tail`・最後の stdout のファイルである。これらは、伏せる前に、旧版の残しうる範囲にあることを確かめる。辞書になった組は、`stdout_*` の3つの値を、組の名前を付けて出す。
    - 最後の stdout のファイルの全バイトが、品質コマンドが書く `o` か、群の外の書き手が書く `w` だけ(組ごとに数を記録する)。長さは、結果が辞書でも誤りでも、始めの印の時点の長さ(10)以上。旧版はこのファイルを1回だけ切り詰め(`check-process.py:242`)、読むだけで書かない(`:215-230`)。
    - 辞書の `stdout_bytes` は、始めの印の時点の長さ(10)以上で、最後の stdout のファイルの長さ以下(ファイルは伸びるだけ)。`stdout_tail` は `o` か `w` だけで、長さは keep と `stdout_bytes` の小さい方。`stdout_sha256` は64桁の小文字の16進。
    - 組ごとに、結果が次のどちらかであることを確かめ、組どうしで辞書か誤りかの一致は求めない。どちらになったかを組ごとに記録し、件数を出す。
      - 辞書: 上の欄を伏せた後に、旧版が返す決まった辞書(`clean` true・`returncode` 0・`timed_out` false・`signal` 0・`recovery_method` `posix-process-group`・`recovery_scope` `original-process-group-only`・空の stderr の欄。鍵の有無と並びを含む)と全部が同じ。辞書になった組は、基準の組が誤りでも、どの組もこの値と比べる。
      - 誤り: `停止後の品質出力が短くなった` の `RecoveryError`(型と文の全部)。
    - 形が同じ組どうしは全部を比べ、形が違えば結果の欄のほかを全部比べる。
- 旧版の不具合に当たる動き(SIGCHLD を無視で受け継いだ起動。[設計](design.md#旧版の不具合に当たる動きも合わせる))は、旧版と同じ結果になることを、ケースで比べる。旧版の親 × Rust の監督の組は `rc-posix-sigchld-ignored-legacy-rust` で流す。
- 実時間で効く上限は、実プロセスのケースで確かめる。品質コマンドの所要時間は、期限の10分の1以下か10倍以上にする。
- 時間切れを待つケースは、品質コマンドの代わり(`r4q_probe`)の用意が、時間切れより前に済んだことを時刻で確かめてから比べる(#577)。
  - 理由: 親は監督を起動した直後から時間切れを数える。機械が遅いと、用意の前に時間切れになり、旧版どうしでも結果が揺れる。
  - 対象: `rc-*-timeout-term`・`rc-*-timeout-ignore-term`・`rc-*-timeout-grace0`(Linux と POSIX の両方の方式)。Linux だけのケースは、`ls-timeout-term`・`ls-timeout-ignore-term`・`ls-timeout-grace0`・`ls-grace-nan`・`loop-timeout`・`rc-linux-supervisor-stopped`・`ls-sigchld-ignored`・`cp-linux-sigchld-ignored`・`rc-linux-sigchld-ignored`。
  - 用意の印: `r4q_probe` が、TERM の受け口を置いた後、眠る前に、時刻を `ready` に書く。`rc-linux-supervisor-stopped` は、監督を止めた時刻の `stopped` も見る。
  - 時計は、親が時間切れを数える時計と同じにする(Linux は CLOCK_MONOTONIC、Mac は CLOCK_UPTIME_RAW)。
  - 1回の起動ごとに、次の順に確かめる。
    1. 起動から終わりまでが「時間切れ + POSIX の方式の grace」より短ければ、不合格。
    2. 印がすべて「起動の前の時刻 + 時間切れ」より前なら、全部を比べる。
    3. 印が無いか遅ければ、結果が決まった形(時間切れの辞書か記録など)で、残ったプロセスが無いことを確かめて、流し直す。違えば不合格。`rc-linux-supervisor-stopped` だけは、残ったプロセスを止めてから流し直す。
  - Mac の POSIX の方式では、`rc-` のケースで、残ったプロセスがちょうど1件のときだけの例外がある(#610)。次のすべてに当たれば、残りを止めてから、上と同じ上限つきの流し直しに入れる。
    - 印が無いか遅い回で、結果が「プロセスグループの不在を確認できない」の誤りである。
    - 残った1件は、群の長ではなく、普通に動いている(状態が `S`・`R`・`I`。終わりかけと、割り込めない待ちは当たらない)。その群の長は、もう居ない。
    - 理由(推測): Mac の `killpg` は、群の一覧を写し取ってから1つずつ送る。その間に `fork` で生まれた子には、KILL が届かない。旧版と Rust 版は同じ手順で止めるので、どちらでも起きうる。
    - 合格の条件は変えない。ほかの形の残りと2件以上は、今までどおり不合格にする。流し直した回の行に、残ったプロセスの pid・親・群・状態を出す。
    - Mac で同じ失敗が再び出ないかは、CI で見る(未確認)。
  - 決まった形のうち、`EPERM` の誤りは、Mac の POSIX の方式で、`state.json` も用意の印も無い回だけに認める。流し直すかを決めるときだけに使い、合格の条件には使わない。
  - 時間切れは 1.5秒 → 6.5秒 → 25.5秒の順に長くする。長くしたら、基準の組から流し直す。25.5秒でも済まなければ、理由を出して不合格にする。
  - 流し直しのたびに `流し直し(` で始まる行を出す。最後の結果の行の前に、流し直した回数を出す。
- Mac で行わなくてよいケースは、閉じた一覧(`/dev/full` が無い・UTF-8 でない名前を作れない・setup の後で結果が決まる `ls-` のケース・anchor の KILL の通知の後で推定が成り立たないとき)だけである。この一覧に無い未実施は失敗にする。
- 子の環境は、前提の外の変数(`PYTHONPATH` など)を外して起動する。入力のファイルが変わらないことと、残るプロセスが無いこと(保証の外のケースは、旧版と同じこと)も確かめる。
- 一時フォルダは、比較器が作って控えた正確なパスだけを消す。

#### 件数と時間

- 必須のケースの件数: Linux は832件。内訳は、前提の strerror の確かめ1・差し替え(`inj-`)198・`ls-` 75・`cp-` 46・`rc-` 408・`probe-` 72・`py-` 29・`loop-` 3。
  - Mac は589件。Linux の832件から Linux の方式の248件(`rc-linux-*` 212件・`probe-linux-*` 36件)を外し、Mac だけの5件(`ls-mac-setup` 1件・`rc-linux-reject-*` 4件)を足した数である(832−248+5=589)。PR #552 の1回目の PR 用の CI(Native の run 45962269782)で Mac 2台とも流した。固定期待の OS 依存などで落ちたので直した。直した後の結果は Issue #494 と PR の本文に書く。
  - Mac で流さない閉じた一覧の `ls-` の37件は、一覧に残して未実施として数える。Mac で出るはずの未実施は、`ls-` 37件・`py-stderr-devfull` 1件と、条件つきの `rc-posix-directory-non-utf8-*` 4件(UTF-8 でない名前を作れないとき)と `rc-posix-anchor-killed-after-notice-*` 4件(pause に入ったことを期限内に確かめられないとき)まで。
  - ケースの一覧は、件数と SHA-256 を比較器の `CASE_LIST` に固定している。欠けと重なりは不合格になる。
- 自己検査の件数: 70件。作業機の Linux で、43件の時に58.1秒(ほかの作業で混んだ時〈負荷平均約20〉は107.5秒)。50件の時は、負荷平均約7〜9で62.3秒(`--r4q-compare` の全体は173秒・比較器166.8秒)、単独で流すと負荷平均約9〜16で73.7秒。52件にした後は77.7秒(`--r4q-compare` の全体は190秒・比較器184.8秒。終わりの負荷平均約16)。55件にした後は、自己検査だけを流して79.8秒(終わりの負荷平均約12)。66件にした後(#577)は、自己検査だけを流して121.7秒(終わりの負荷平均約0.5)、負荷平均約17の時は160.5秒。69件にした後(#610)は、自己検査だけを流して137.8秒。
- 手元の Linux x86_64 の所要時間: `--r4q-compare` の全体(比較器と自己検査を並べて流す)は2分39秒(比較器158.7秒・自己検査57.9秒)。ほかの作業で混んだ時(負荷平均約10)は3分5秒(比較器185.0秒)。`build.py r4q --platform linux-x86_64` の全体は、混んだ時に3分11秒。さらに混んだ時(負荷平均約20)は、`--r4q-compare` が4分21秒(比較器257.1秒・自己検査108.2秒)、`build.py r4q` が4分32秒だった(差し替えのケースを1件足した後の832件)。未実施は0件。
  - 用意の確かめを足した後(#577): 比較器だけを流して240.0秒(流し直し0回)。自己検査と並べて流すと、比較器284.8秒・自己検査163.4秒(終わりの負荷平均約18)。
- CI の4機種の所要時間と、ジョブ `r4q` の上限をこの値に決めた理由は、Issue #494 と PR の本文に書く。上限はいま60分(ジョブ)、`R4Q_TIMEOUT` は3300秒である。最も長い所要時間が上限の3分の2を超えたときは、上限を直す。
- Mac の CI の errno の表の確かめ(108〜1024が `Unknown error: <n>` になること・SDK の `ELAST` が表の最後の番号 107 を超えないこと)は、Issue #494 と PR の本文に書く。
- 比較に要る時間は、作業機の Linux x86_64 は実測(上の値)。CI の4機種は PR 用の CI で測り、Issue #494 と PR の本文に書く。

### R4Nの比較

#546の確認済みSHAの公開(旧`publish-guard.py`)は、製品CLIへ未登録・未配布の開発用実装である。
[契約と当てた決定](design.md#確認済みshaの公開r4n)、[APIと入口](../native/README.md#確認済みshaの公開r4n)を参照する。
比較は`cargo test --locked`では流れない。比較器`check_r4n.py`を直接流すか、CIの必須ジョブ`r4n`・`r4n-universal`で流す。
比較器は、旧版とRustの検査入口(検査専用の実行物`publish_guard_contract`)を同じ入力で起動して比べる。

```text
check_r4n.py
  -> 自己検査 test_r4n.py(127 件)
  -> 前提の確かめ(版・標準ライブラリ・代役〈偽の道具と手元の送り先〉・差し込み・固定期待)
  -> 比較 1,405 件(--jobs N なら N 個の子の比較器に分ける)
  -> まとめ(全ケースがちょうど 1 回・0 件の群が無い・旧版の文 33 種類の網羅)
```

#### 流し方と要る物(R4N)

どれかが欠けると、省かずに失敗する(skipにしない)。

- 比較器を動かすPython 3.10系。
- 旧版を動かす本家CPython 3.10.11。標準ライブラリ20本のSHA-256を、本家の値と照らす。
- root以外の通常利用者。
- Cコンパイラ`cc`と`git`。`cc`は、差し込みの共有ライブラリと記録係(偽の道具の起動時の状態を書くプログラム)を作る。
- `--require-netns`を付けるときは、ネットワークの名前空間(通信先を分けるLinuxの仕組み)を作れるLinux。CIのLinuxでは必ず付ける。

リポジトリ直下で実行する。出力先はリポジトリの外に置く。

```bash
uv python install 3.10.11
old_python="$(uv python find 3.10.11)"
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && cargo test --locked -p dev-workflow-cli --example publish_guard_contract -- --skip diff_snapshot::)
(cd native && cargo build --release --locked -p dev-workflow-cli --example publish_guard_contract)
"$old_python" -B native/ci/check_r4n.py \
  --binary "$CARGO_TARGET_DIR/release/examples/publish_guard_contract" \
  --old-python "$old_python" --require-netns --jobs 4
```

- 合格の条件は、最後の行が`R4N: 合格(単位 6 まで・1405 件・<秒> 秒)`で、終了0であること。
- `--only <ケース名>`は1件だけ、`--through-unit <N>`は単位N(実装を分けた6つの区切り)までの件だけを流す。どちらも調べるための部分実行で、全部の合格の代わりにしない。
- 検査入口の単体検査(43件)は、ふつうの`cargo test --locked`では流れない。上のように`--example`を付けて流す。
- `platform`の`publish_guard`の単体検査は、`cargo test --locked`で流れる。記録係を作るので`cc`が要る。

#### 群と件数(R4N)

群は、ケースのまとまりである。件数は、比較器のケースの一覧(`all_cases()`)を数えた値で、全部を流した記録と同じである。

| 単位 | 群と件数 | 計 |
|---|---|---|
| 1(引数・起動・出力) | `args` 52・`help` 242・`startup` 47・`output` 180・`closed-fd` 8・`timeout-limits` 22 | 551 |
| 2(子の起動・SHA) | `child` 15・`local` 65・`decode` 89・`timeout-git` 7・`timeout-real-git` 1・`sigint-git` 9・`sigterm-git` 2 | 188 |
| 3(送る前の確かめ) | `origin` 49・`digest` 18・`pushurl` 10・`layout` 6・`timeout-child` 10・`timeout-real-child` 3・`sigint-child` 14・`sigterm-child` 9 | 119 |
| 4(送信と送り先) | `push` 37・`remote` 48・`tracking` 17・`pushonly` 82 | 184 |
| 5(本文とPR) | `body` 57・`pr` 109・`url` 100・`json` 72・`timeout-gh` 8・`timeout-real-gh` 1・`sigint-gh` 11・`sigterm-gh` 2・`sigterm-body` 2 | 362 |
| 6(既存のテスト) | `existing` 1 | 1 |
| 合計 | 35群 | 1,405 |

- `existing`は、`scripts/test_publish_guard.py`の22件を検査入口へ向けて流す1件である。流れたテストがちょうど22件でないときと、飛ばしたテストがあるときは不合格にする。
- `closed-fd`は、fdを閉じて起動したRustを、同じfdに`/dev/null`を渡した旧版と比べる。
- `layout`と`timeout-limits`は、旧版と比べずに個別の期待と照らす件を含む。

#### 比べる中身(R4N)

- 終了値・標準出力・標準エラーの全バイト。旧版の実行環境のパスは固定名にしてから比べる。
- 偽の道具の呼出しの記録。引数・環境・作業フォルダ・信号の扱い・fd・標準入力を比べる。プロセスの番号と、環境の並びは比べない。
- 送り先の参照と、作業ツリーの設定と参照。
- 残る子の有無。
- 送ったかどうかと、ghを呼んだかどうか。この2つは、旧版とRustの両方を、ケースの期待とも照らす。
- 呼出履歴(失敗した所までの関数の並び)の段の表。旧版と本家の標準ライブラリの行に合うことを、毎回確かめる。
- 単体検査の固定期待(`native/fixtures/r4n/`の4本)。本家3.10.11で毎回作り直し、同じことを確かめる。

書き込み・読み込み・`fstat`の故障は、旧版には`r4n_fault_shim.c`の共有ライブラリで、Rustには環境変数`R4N_FAULT`で、同じ規則を渡して起こす。

#### 本物へ送らないための確かめ(R4N)

旧版は本当に送る道具なので、旧版とRustのどちらを起動する前にも、全ケースで次を確かめる。1つでも違えば止まる。

- 子の環境は、許す物だけを並べて一から作る。`HOME`は空の一時フォルダにする。機械全体のgitの設定も読まない。
- `git-remote-https`・`ssh`・`gh`は偽物である。
  - 偽の`git-remote-https`と偽の`ssh`は、`o/r`への送信だけを、手元のbare(作業ツリーの無いリポジトリ)へつなぐ。ほかの依頼は断る。
  - `PATH`の偽の`gh`は、呼ばれたら失敗して記録する。応答を返す偽の`gh`は、`--gh`で渡す。
- originのURLは許可の一覧にある物だけである。一覧に無いURLの件は、送る前に必ず止まる形であることを確かめる。
- `ssh`を上書きする設定が無いか、偽の`ssh`を指す。
- `--dir`と`--gh`になりうる値は、前方一致と`=`の形も含めてすべて拾って確かめる。
- 起動の直前に、gitの設定が確かめた時から変わっていないことを見る。
- Linuxでは、外へつながらないネットワークの名前空間の中で流す。Macには同じ仕組みが無いので、ほかの確かめだけで守る。

#### 信号と時間切れの件の比べ方(R4N)

- 信号は、偽の道具が待ちに入った印を待ってから送る。本文を読む間の件は、読み込みの前で自分を止める故障を使う。
- SIGINTは、印から0.5秒待って送る(`check_r4n.py`の`SIGNAL_DELAY`)。送る前に、試す処理がまだ動いていることを確かめる。
  - 理由: 印の直後に送ると、旧版がまだ子の起動の途中にいることがある。そこで届くと、旧版だけに子が残る(#585)。
  - 子の起動の途中に届く競り合いは比べない。R4Jと同じ形である。[設計](design.md#r4nで当てた決定と認めた差)に判断を記す。
  - 偽の道具の眠りが短い7件では、偽の道具が、信号を送った知らせ(`<印>.sent`)を最大60秒待ち、その後から眠る(#623)。送るのが遅れても、信号の前に終わらない。眠りは、`-finish` の4件が1.5秒、`-ignored` の3件のうち2件が1秒である。
  - 残りの1件(`sigint-gh-create-ignored`)の眠りは0.5秒である。
    - 理由: この件の親はSIGINTを無視し、眠りの残りと後の処理が済んでから終わる。その合計を、区分の境目の2秒から離すためである。
    - 残りが1秒だったときは、負荷なしで1.15秒、負荷ありで1.70〜2.23秒だった(2026-12-27)。後の処理が約0.15秒から約1秒に延び、旧版とRustのどちらも境目をまたいだ。
  - SIGKILLを送るのが遅れて、偽の道具が先に自分で終わった回(親が終わるまでが1.4秒以上)だけ、旧版とRustの両側を流し直す(#623)。時間の区分の違いでの流し直しと合わせて、最初を含めて3回までである。3回目も片側だけが先に終わっていれば、不合格にする。
  - SIGTERMの件と、読み込みの前で止める件では待たない。送る時点で結果が変わらないか、時点が決まっているためである。
  - SIGINTを送る起動は、全件で296回ある。待ちの合計は148秒である。3〜4個に分けて流すので、CIでは約40〜50秒増えると推測する(実測は未確認)。
- 送り先は、親だけ・確かめの子だけ・群全体(同じプロセスグループの全部)の3通りである。2回目の信号は0.05秒後に送る。
- SIGINTの標準エラーは、最初と最後の行だけを比べる。SIGTERMは全部を比べる。
- 親だけへ1回送るSIGINTは、終わるまでの時間の区分(0.24秒未満・2秒まで・2秒より長い)も比べる。区分が違った回は、両側を測り直す([決まり](#時間に左右される検査の測り直し618))。
- 群全体へのSIGINTは、旧版とRustを各20回流す。残る子を範囲で比べ、回数を記録する。
- 比べない条件(#597。2026-12-28の管理担当の決定): SIGINTを2回送る5件だけは、標準エラーが終了の処理の形(旧版だけ)か途中で切れた形の回を比べず、上限まで測り直す。
  - 理由: 2回目のSIGINTは、機械の速さによって、旧版のPythonの終了の処理か、標準エラーを書く途中に届く。
  - 当てる件は、`sigint-child-group2`と、親だけへ2回送る4件(`sigint-git-{rev-parse,cat-file}-twice`・`sigint-gh-{create,api}-twice`)である(`check_r4n.py`の`RERUN_LIMITS`)。
  - 終了の処理の形は、`Exception ignored in:`より前が、同じ側の「ふつう」の回のどれかの全文と同じで、後ろが`threading.py`の段だけの呼出履歴のものである。
  - 途中で切れた形は、最後の改行を1つ除くと、基準の全文の先頭からの一部分(全文より短い)になるものである。改行だけの回を含む。
    - 基準の全文は、同じ側の「ふつう」の回で一番多く出た全文1つである。同数なら長い方、それも同じなら先に出た方にする。途中の文字が抜けた回を基準にしないためである。
    - 書く途中で止まると、処理系は残りを捨て、改行を1つ書いて終わるためである。
    - 改行の無い一部分・まったくの空・全文の後に余分な改行が1つある出力は、当たらない。
  - どちらの形かは、「ふつう」の回がそろった後に決める。
  - 測り直した回も、終了値・標準出力・呼出しの記録・送り先・残る子は、今までどおり確かめる。違えば不合格にする。
  - Rustが終了の処理の形を出した回と、どちらの形でもない回は、不合格にする。
  - 上限は、`sigint-child-group2`が旧版とRustで5回ずつ、ほかの4件が旧版で1回である。4件のRustは測り直さない。上限を上げる前に、管理担当に聞く。
  - 測り直した回数は、0回でも`記録: `の行に出す。測り直した回の標準エラーは全文を出す。不合格の回では、不合格の文に入れる。
  - 残る所:
    - まれな2つの形(`KeyboardInterrupt: <exception str() failed>`・`OSError: Signal 2 ignored due to race condition`)は認めず、不合格のままである。7,865 回で 3 回(Python 3.10.12 の小さい親子)だった。
    - Rust版の、最後の改行だけが無い全文は、不合格のままである。2,912回で1回出た(Linuxのdebugビルド。間隔は、標準エラーを書く時点に寄せた)。
    - 途中の文字が抜けた出力は、今までどおり「ふつう」として通る。Rustの2,912回で8回出た。旧版の683回でも出た。
    - 旧版で`  File "`の直前の改行が抜けた回は、整える処理が不合格にする。683回で1回出た。
    - 旧版の「ふつう」の全文は1種類ではない。基準でない側の全文が途中で切れた回は、改行だけの回のほかは、「ふつう」として通るか、不合格になる。
    - 1回だけ流す4件は、照らす相手が、測り直しで流した「ふつう」の1回だけである。測り直しが効くのは、主に改行だけの回である。
    - リリース版とMacでの形は未確認である。
- 標準エラーが理由の不合格では、標準エラーの全文を不合格の文に出す(全部の件)。
- 確かめの子の信号と時間切れの件は、残る子を直後と11秒後(Macは20秒後)の2回数える。
- 群への送信は、`support_proc.signal_group`で行う。Macは、終了済みの子だけが残る群へ`EPERM`を返すためである。
- 時間切れの件は、短い上限を渡す。旧版の側は、上限の4行だけを置き換えたコピーを使う。Rustの側は`R4N_TEST_LIMITS`で渡す。
- `timeout-real-*`の5件は、上限を渡さずに製品の値で待つ。

#### `--jobs`と自己検査(R4N)

- `--jobs <N>`は、ケースを重い順にN個の子の比較器へ配る。子は、自分の一時フォルダ・代役・bareを持つ。
- まとめた後に、選んだ全ケースがちょうど1回ずつ流れたことを確かめる。
- 群ごとの秒は、1件ごとの時間の合計である。並べて流しても短くならない。
- 自己検査は127件である。比較器が毎回、比較の前に流す。飛ばしたテストがあれば不合格にする。
- 自己検査は、比べる欄を1つだけ変えた偽の実装を、比較器が不合格にすることも確かめる。

#### Macで未実施にする件(R4N)

- 標準出力か標準エラーの行き先が`/dev/full`の21件は、Macでは流さない。Macに`/dev/full`が無いためである。
- 比較器は、件名と理由を`未実施: `の行に出す。合格の件数には数えない。
- Linuxでは1件も外さない。`/dev/full`が無ければ不合格にする。
- 書けない出力の確かめは、読み手を閉じたpipeの15件がMacにも残る。
- `url-int-e2big`は、Linuxだけで作る件である。Macには、1つの引数の長さの上限が無いためである。
- そのため、Macの件数は1,383件と未実施の21件になる。
- 旧版が git に渡す環境を作る補助(`diff-snapshot.sh --git-env`)は、bash 4.0以上を要る。無いMacでは、補助だけを代用品(`native/ci/git_env_standin.py`)に置き換え、旧版のほかの所はそのまま動かす。S2Lの比較も同じである。
  - 代用品と本物が同じ組を出すことは、Linuxの`native/ci/scripts/test_git_env_standin.py`が確かめる。本物の補助は、Linuxの比較が使う。
  - Linuxでは使わない。bash 4.0以上が無ければ失敗にする。
  - `DEV_WORKFLOW_TEST_NO_BASH4=1`を付けると、bash 4.0以上が無いMacの流れをLinuxでまねる。終了値は3で、合格に数えない。

#### 記録の行の数は、一時フォルダの置き場で変わる(R4N)

比較器は、決定で差を認めた件などを`記録: `の行に出す。この行の数は、合否に関わらない。
同じコードでも、一時フォルダ(`TMPDIR`)の置き場で2件変わる。

- 理由: 旧版の呼出履歴には、旧版のコピーのパスが2回入る。パスが長いと、旧版の出力だけが600バイトの上限で切れる。
- 変わる件: `output-dir-list-write2-budget-600-buffered`と`output-dir-list-write2-budget-600-unbuffered`。
- 実測(単位3): 長い置き場では旧版の出力が686バイトで、記録は15件だった。`/tmp`では588バイトで、13件だった。
- どちらの置き場でも、この2件は比べられて合格した。
- 全部の1,400件を`/tmp`で流した回の記録は、gnuもmuslも18件だった。
  - #597の後は、測り直した回数の行が5件増える。測り直した回があれば、その数だけさらに増える。
- 置き場のパスが長すぎると、偽の道具の`#!`の行の長さの上限に当たり、比較器が止まる。

#### R4Nの時間の記録

作業機(Linux x86_64・16 CPU)で、2026-12-25までに流した記録である。どれも自己検査を含み、合格した。

| 実行物 | 範囲 | 時間 | 条件 |
|---|---|---|---|
| musl | 単位6まで・1,400件 | 1,161.1秒 | `--jobs 6`・ほかの処理と同時 |
| gnu | 単位6まで・1,400件 | 1,110.8秒 | `--jobs 6`・ほかの処理と同時・単位6のレビューの1回目の版 |
| gnu | 単位5まで・1,399件 | 806.2秒 | `--jobs 6` |
| musl | 単位5まで・1,399件 | 1,024.9秒 | 単位5のレビューの1回目の版 |
| gnu | 単位3まで・808件 | 2,570.4秒 | `--jobs`なし |
| gnu | 単位3まで・808件 | 520.5〜543.6秒 | `--jobs`あり・3回 |

- 単位3までの件数は、その時点の数である。後の単位で件を足したので、上の表の単位1〜3の合計とは違う。
- 自己検査は、96件だった時点で、上のmuslの1,400件の回で106.1秒だった。
- 単位6の最後の版は、gnuでも新しい作業ツリーで1回流し、合格した(時間は控えていない)。

#### 負荷の下の確かめ(R4N)

時間と信号を扱うテストは、CPUに負荷をかけて20回続けて流した。

- 単位1〜5では、選んだテストが20回とも合格した。
- 対象は、自己検査と、`platform`の子の待ちの単体検査である。単位3からは、その単位で足した物か変えた物だけを流した。
- 単位6で足した8件も、20回とも合格した。

#### R4NのCIのジョブと上限

- `r4n`は`build`の後の4機種、`r4n-universal`は`combine`の後のMac 2機種である。
- 上限は、どちらも110分である。式は、比較90分×1回+準備5分+余裕15分である。
- `--jobs`は、機械のCPUの数にする(上限4)。
- CIの実測(2026-12-26のNativeのrun 51907012373・attempt 4)では、自己検査を含む比較が、Linuxで916.5秒(x86_64)と700.5秒(arm64)だった。Macの4つのジョブは1,810.9〜1,954.0秒だった。
- 90分は、最も長い1,954.0秒の約2.8倍である。根拠と機種ごとの表は [CI入口の説明](../native/ci/README.md#r4nの必須比較と検査用実行物)にある。
- 2つを足した後の`native.yml`は、#475・#494・#541の分も含めて、ジョブの定義が36個で、matrixを展開した実行が107件である(2026-12-25に数えた)。

#### R4Nの未確認の条件

PR用の必須CIでは、`r4n`の4機種と`r4n-universal`のMac 2機種が合格した(上の「R4NのCIのジョブと上限」のrun。commit `eb818aa`)。
Linuxのx86_64とarm64は1,400件、Macの実機は1,378件が合格し、21件が未実施である。

次は未確認である。

- 最新のmainを含む最終のSHAでの全回帰テスト(回帰テストをすべて流すこと)。
- SIGINTを送る前の0.5秒の待ち(#585)を足した後の、Macの実機とLinux arm64での比較と、CIの時間。

### R4Lの比較

#547のloop-startupの起動先の解決(旧`loop-startup.py`)は、製品CLIへ未登録・未配布の開発用実装である。
[契約と残った差](design.md#loop-startupの起動先の解決r4l)、[APIと入口](../native/README.md#loop-startupの起動先の解決r4l)を参照する。
比較は、旧版と、今回のソースから作った検査用実行物`loop_startup_contract`を、同じ物理入力で順に動かして行う。
終了コード・標準出力・標準エラー・保存ファイル(バイト列とmode)・入力の無変更を比べる。Linuxでは、OSへの操作の並びも比べる。

必要な環境は次のとおり。

- 比較器のPythonは、本家のCPython 3.10.11であること。比較器を動かしたPythonで旧版を動かす。標準ライブラリの23ファイルのSHA-256も確かめる。3.10.12などでは、比較の前に止まる。
- root以外の利用者であること。
- Linuxでは、`strace`(プログラムがOSに頼む操作を記録し、故障を入れる道具)とinotify(ファイルの変化の通知)が要る。無ければ失敗にする。手元の`strace`は5.16である。
- Linuxでは、`ulimit -n`(同時に開けるファイルの数)のsoftの上限が1540以上であること。深い木の6件が1024を超え、最大1540を使う。上限が1024の環境では、足りない事例が未実施になり、不合格になる。手元は1048576、CIのLinuxは65536である(2026-11-30のNativeのrun 46405935880の、S2Eの比較器の記録)。
- Linuxで全件に合格するには、基準の版の環境(Ubuntu 24.04・glibc 2.39)が要る。
  - glibcの版で変わるのは、地域設定の置き換えの警告を書く`I`の2件だけである。glibcが2.39でない機械では、この2件が「基準の glibc 2.39 でない」の理由で不合格になる。飛ばさない。
  - 手元の作業機(glibc 2.35)では、1464件のうち1462件が一致し、2件がこの理由で不合格になる。全件は容器で確かめる。
- dockerの容器で流すときは、次の3つを守る。
  - `--security-opt seccomp=unconfined`を付ける。比較器は、`K`の読み込みの間と出力の前後の`SIGINT`の事例で、`personality`(プロセスの動き方を変えるOSの呼出し)を使ってアドレスの乱数化を止める。許されないと、この事例が「アドレスの乱数化を止められない」の理由で不合格になる。
  - `--cap-add SYS_PTRACE`を付けて、`strace`を動かせるようにする。
  - `/tmp`をtmpfs(メモリの上のファイルの置き場)にしない。tmpfsではi-nodeの番号が1から増え、番号の桁が途中で変わる。そのため出力の長さを決められず、長さを決める`I`の48件が不合格になる(2026-12-25に確かめた)。
- `requirements-dev.txt`の依存・Git・Cコンパイラは、比較には要らない。

```bash
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && cargo test --locked -p dev-workflow-cli --example loop_startup_contract -- --skip r4g_support:: --skip environment_guard::)
(cd native && cargo build --release --locked -p dev-workflow-cli --example loop_startup_contract --target x86_64-unknown-linux-musl)
<本家 CPython 3.10.11 の python> -B native/ci/check_loop_startup.py \
  --fixture "$CARGO_TARGET_DIR/x86_64-unknown-linux-musl/release/examples/loop_startup_contract"
```

- 終了コードが0なら合格である。Linuxでは、`事例:`の行の不一致・未実施・fdの上限による未実施が、どれも0であることが条件である。
- 比較器の引数は次のとおり。
  - `--fixture`(必須): `loop_startup_contract`の絶対パス。未指定・不在・実行不能なら失敗にする。
  - `--only E,G,K`: 流す事例の文字。付けると、比較器自身の検査は流れない。
  - `--match <部分文字列>`: 名前にその文字列を含む事例だけを流す。`,`で区切る。
  - `--no-selftest`: 比較器自身の検査を省く。省いたことを出力に出す。CIでは付けない。
  - `--write-mac-list`・`--write-fd-need`: 固定の一覧を作り直す(保守用)。
- 比較器自身の検査だけを流すときは、`<本家 CPython 3.10.11 の python> -B -m unittest discover -s native/ci -p 'test_loop_startup.py'`を使う。

件数(2026-12-25。Ubuntu 24.04の容器のLinux x86_64・releaseのmusl。全件が一致した):

| 文字 | 事例 | 件数 |
|---|---|---|
| A | 引数・help・端末の幅 | 716 |
| B | 成功 | 35 |
| C | 決まった理由での停止とOSの故障 | 37 |
| D | 刻み・大きさ・深さの境目 | 59 |
| E | 5秒の期限 | 12 |
| F | 保存ファイル | 24 |
| G | 検査中の差し替え | 20 |
| H | 読まないこと | 3 |
| I | 入出力の故障 | 240 |
| J | 起動の環境変数 | 122 |
| K | 信号 | 107 |
| L | OSへの操作の並びと、`loop.sh`での値の取り出し | 89 |
| 計 | | 1464 |

- 1つの事例の中で、多くの位置を流す物がある。
  - `SIGINT`の掃き出し(系呼出しの位置を1つずつ順に試すこと): 777位置。書き込みの故障: 908組。
  - 標準ライブラリの読み込みの間の`SIGINT`: 旧版3040位置・Rust 412位置(旧版の数は、Pythonのビルドとglibcの版で変わる。作業機では1696)。「`SIGINT` 1回の例外」に当たった件数は0件。
  - 出力の前後の`SIGINT`(旧版/Rust): 最初のwriteの前が6/55、最後のwriteから既定に戻すまでが14/26、既定に戻した後が10/66。
- 待たずに書くパイプの事例は80件である。
- 比較器自身の検査は103件である。純粋な検査が73件、本家CPython 3.10.11と`strace`が要る検査(旧版をわざと壊したコピーによる検査など)が30件である。どれもglibcの版に依らず、作業機でも全件が通る。
- Rustの単体検査は、exampleの`loop_startup`が88件、platformの`loop_startup`が9件である。
- `scripts/test_native_loop_startup.py`は78件である。純粋な検査72件と、起動前の登録の静的な検査6件で、`scripts/run-all.py`が集める。

Macの経路:

- Macでは、1464件のうち376件を飛ばし、1088件を流す。飛ばすのは、`strace`・inotify・`/dev/full`などが要る事例である。
  - 内訳は、I 173・K 95・L 89・C 15・H 3・E 1である。
  - 名前の一覧は`native/ci/loop_startup_fixtures/mac-unsupported.json`にある。飛ばした事例が一覧とちょうど同じときだけ合格にし、成功の件数に数えない。
- fdの上限が足りない事例は、別に「fdの上限による未実施」と数える。要る数の一覧は`fd-need.json`にある(51件。最大1540)。Macでは不合格にしないが、成功に数えない。CIのMacのsoftの上限は10240(同じrunの記録)である。`r4l`のMac 2機種では、この未実施は0件だった。`r4l-universal`の2機種でも0件だった(2026-12-26のNativeのrun 51907012373)。
- 比較器自身の検査は、本家CPythonと`strace`が要る30件と、Linuxのパイプの大きさを使う1件を飛ばし、72件を流す。
- Macの`/tmp`は`/private/tmp`へのリンクで、事例の根が1段深い。比較器は、根が1段深くても`/`からの要素の数が同じになるように木を作る。
- Macでは1つのパスが1024バイトまでである。比較器は、900バイトを超えるパスの木を、親フォルダからの相対で作る・読む・消す。旧版とRustに渡す引数は、長い絶対パスのままである。
- パイプの`st_blksize`が大きい機械では、長い出力を作るパスの一部を制御文字の名前に代える。要素の数が刻みの上限(512回)を超えないようにするためである。Linuxの4096では使わない。
- 1つの事例が例外(時間切れ・準備の失敗)で流れなくても、比較器はその事例を不合格として記録し、残りを流す。最後の終了コードは1である。
- 最初のPRのCI(2026-12-25・`9f46cdf`)では、`build`のMac 2機種で単体検査2件が落ちた。`ENOLCK`の番号と一時フォルダの深さを、Linuxの値で決めていたためである。本体は変えずに、検査を直した。
- 2回目のPRのCI(2026-12-25・`4701e81`)では、`build`は4機種とも成功した。`r4l`のLinuxのx86_64で7件、arm64で33件が落ちた。原因は3つである。
  - 5件: 古い`.pyc`の書き直しに故障が当たった。比較器を直した(下の「揺れの対策」)。
  - 2件: glibc 2.39は、地域設定の置き換えの警告を128 + 16バイトの2回で書く。Rustを基準の版に合わせた([設計](design.md#loop-startupの起動先の解決r4l))。
  - 26件(arm64だけ): アドレスの乱数化で、系呼出しの並びが毎回変わった。比較器を直した(下の「揺れの対策」)。
- MacのCIのパイプの`st_blksize`の値は、`r4l`の2機種とも16384だった(下の「時間」の節の記録)。`r4l-universal`の2機種も16384だった。

旧版との残った差([設計](design.md#r4lに限る決定と残った差)に理由がある):

1. 旧版の本体に入る前の読み込みの途中に届いた`SIGINT`は、比べる事例が無い。旧版は、終了コード1・`SIGINT`・続ける(終了コード0)の3通りになる。Rustは`SIGINT`で終わる。
2. 重ねた`SIGINT`は、代表の224組に、終わり方の違う組は無かった。ほかの組は確かめていない。違う組が出たら、組の名前と終わり方をここに書く。
3. 本体に入った後の読み込みの間の`SIGINT` 1回で、旧版だけが続けることがある。
   - 時刻を決めて送った実測では、当たった1140回のうち1回だった。系呼出し94か所への注入では再現しない。
   - 差の向きは「旧版は成功・Rustは失敗」だけである。

揺れの対策:

- 本体のスレッドが先に終わると、主スレッドの`join`の待ち(`FUTEX_WAIT_PRIVATE`)が`strace`の記録に出ないことがある。比較器は、この待ちを区間の目印に使う。
- 記録は、待ちが無いとき(`MissingWait`)だけ、最初の回を含めて8回まで取り直す(`LOAD_ATTEMPTS`)。記録のほかの問題は、すぐ不合格にする。
- `SIGINT`を入れる回が狙った位置に当たらないときも、記録を取り直して、合わせて8回まで試す。当たらなければ不合格にする。
- 旧版に`.pyc`(解析済みのPythonのファイル)を書かせない。比較の起動の環境に`PYTHONDONTWRITEBYTECODE=1`を入れる。
  - CIのPythonは`.pyc`が古い。旧版が`.pyc`を書き直すと、1回目のwriteへの故障が、標準エラーでなくその書き直しに当たる。
  - 書き出しの故障の事例(`I`)は、故障が標準出力か標準エラーに当たったことと、当たった回数が旧新で同じことを確かめる。1回も当たらなければ不合格にする。2回目のwriteが無い2件(`引数 -h --bad の 2 回目`とその`PYTHONUNBUFFERED=1`)だけは、0回でよい。
  - 比べる前に1回だけ、旧版が読む部品を読み込んで`.pyc`を作り直す。書けない置き場でも、比較の結果は変わらない。
- `SIGINT`を系呼出しの位置ごとに入れる`K`の26件(読み込みの間と、出力の前後)は、記録の回も故障の回も、アドレスの乱数化を止めて流す。
  - arm64の共有ライブラリは64KiBにそろえてある。読み込みの余りを返す`munmap`の回数と大きさが、置かれたアドレスで変わり、狙った位置に当たらなくなるためである。
  - x86_64で、64KiBにそろえて組んだCPython 3.10.11を使って確かめた。乱数化を止める前は26件のうち24件が落ち、止めた後は26件とも合格した。
  - 直した版は、CIのarm64の実機でも全件が一致した(下の「時間」の表の後の記録)。
- 待ちが無い記録になった頻度は、700回のうち2〜5回だった(2つの実行物で700回ずつ測り、2回と5回)。
- 記録し直しを足した後に、`出力の前後の SIGINT`の事例を36回流した。5回で記録し直しが1回ずつ起き、36回ともすべて合格した。

負荷の下の20回:

- プロセスと時間を扱う事例(E・G・Kの139件)と、比較器自身の検査を、CPUの1つに絞って20回流す。同じCPUに負荷を2つ置く。
- 事例は2つの組に分ける。組1は57件、組2は`SIGINT`の掃き出しの82件である。
- PRを開く前に、組1と比較器自身の検査を20回、組2を4回流す。組2の残りの16回は、PRのCIを待つ間に流す。合計20回が終了コード0になるまでmergeしない。
- 1回でも落ちたら、流し直して済ませない。原因を調べて直す。Rust・比較器・事例のどれかを変えたら、0回から数え直す。

リポジトリ直下で、root以外の利用者で流す。`F`は`loop_startup_contract`の絶対パス、`PY`は本家CPython 3.10.11である。
`GROUP`は`1`・`2`・`self`(比較器自身の検査)、`TIMES`は回数、`PARTS`は分ける数、`PART`は何番目か(0から)である。`self`は`PART=0 PARTS=1`だけで流す。

```bash
taskset -c <CPU> env F=<絶対パス> PY=<python> GROUP=1 TIMES=1 PART=0 PARTS=1 bash -s <<'EOF'
case "$GROUP" in 1|2) ;; self) [ "$PART/$PARTS" = 0/1 ] || { echo 不合格; exit 1; } ;; *) echo 不合格; exit 1 ;; esac
[ "$TIMES" -ge 1 ] && [ "$PARTS" -ge 1 ] && [ "$PART" -ge 0 ] && [ "$PART" -lt "$PARTS" ] || { echo 不合格; exit 1; }
if [ "$GROUP" != self ]; then
  names="$(PYTHONPATH=native/ci "$PY" -B -c "import sys, check_loop_startup as c
group, part, parts = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
two = ('sweep', 'loading', 'edges', 'held', 'stacked', 'double')
names = [i['name'] for i in c.plan() if i['letter'] in 'EGK' and (i['kind'] in two) == (group == '2')]
# --match は部分一致なので、名前が別の名前の一部になる事例は、その別の事例と同じ部分に入れる
heads = [n for n in names if not any(m != n and m in n for m in names)]
mine = [n for n in names if next(k for k, h in enumerate(heads) if h in n) % parts == part]
assert len(names) == {'1': 57, '2': 82}[group] and mine, len(names)
assert mine == [n for n in names if any(m in n for m in mine)]
print('組 %s の %d 件のうち %d 件' % (group, len(names), len(mine)), file=sys.stderr)
print(','.join(mine))" "$GROUP" "$PART" "$PARTS")" || { echo 不合格; exit 1; }
fi
cpu="$(taskset -pc $$ | sed -E 's/.*: *//; s/[-,].*//')"
loads=""
trap 'kill $loads 2>/dev/null' EXIT
for n in 1 2; do taskset -c "$cpu" sh -c 'while :; do :; done' & loads="$loads $!"; done
rc=0; t0="$(date +%s)"
for i in $(seq "$TIMES"); do
  for p in $loads; do kill -0 "$p" 2>/dev/null || { echo "失敗: $i 回目の前に負荷が無い"; rc=1; }; done
  [ "$rc" = 0 ] || break
  s="$(date +%s)"
  if [ "$GROUP" = self ]; then
    taskset -c "$cpu" "$PY" -B -m unittest discover -s native/ci -p 'test_loop_startup.py' || { echo "失敗: $i 回目(自己検査)"; rc=1; break; }
  else
    taskset -c "$cpu" "$PY" -B native/ci/check_loop_startup.py --fixture "$F" --only E,G,K --match "$names" --no-selftest || { echo "失敗: $i 回目(比較)"; rc=1; break; }
  fi
  echo "$i 回目: $(( $(date +%s) - s )) 秒"
done
kill $loads; wait $loads 2>/dev/null
echo "全体: $(( $(date +%s) - t0 )) 秒"
[ "$rc" = 0 ] && echo 合格 || { echo 不合格; exit 1; }
EOF
```

結果(2026-12-25〜26。作業機hp-pc・Linux x86_64・16 CPU。commit `3b21606`のRust・比較器・事例):

| 対象 | 件数 | 回数 | 失敗 | 分けた数 | 部分ごとの最長の秒数 |
|---|---|---|---|---|---|
| 組1 | 57 | 20 | 0 | 1 | 92 |
| 組2 | 82 | 20 | 0 | 10 | 65・226・173・248・183・69・28・62・16・66 |
| 比較器自身の検査(コピーを使わない物) | 72 | 20 | 0 | 1 | 28以下 |
| 比較器自身の検査(コピーによる物) | 30 | 20 | 0 | 5 | 189・181・88・86・91 |

- 4つのCPUで並べて流した。どのCPUにも、負荷を2つ置いた(合わせて8つ)。
- 比較器自身の検査は、時間を短くするため、テストの名前で6つに分けて流した。上のコマンドの`self`は、分けずに全部を流す。
- 比較器を直す前の回は、この20回に数えていない。

`scripts/stress-tests.py`での確かめ(#532の決まり。2026-12-25・同じ作業機):

- 対象は、流した時に27件あったコピーによる検査(`test_loop_startup.CopyTests`)のうち23件である。
- コマンド(リポジトリ直下から): `<本家 CPython 3.10.11 の python> -B scripts/stress-tests.py --dir native/ci --repeat 25 --jobs 8 --load 8 --timeout 800 <23件の名前>`
- 4回に分けて流し、合わせて100回で失敗は0回だった。時間は373 + 415 + 411 + 404 = 1603秒である。
- 同時の数と負荷は、全担当の決まり(2026-11-28 12:05。負荷の処理は8本まで)の上限の8にした。#532の決まりの16より少ない。
- 残りの次の4件は、1回が15秒以上かかるので(混んだ機械での実測で18〜71秒)、ここでは流していない。上の負荷の下の20回で確かめた。
  - `test_an_unchanged_copy_passes`
  - `test_a_copy_that_writes_around_the_buffer_is_found_by_the_blocked_pipe_cases`
  - `test_the_hooks_variable_only_works_when_it_is_given`
  - `test_swallowing_a_sigint_after_a_call_is_found_by_the_k_cases_and_the_sweep`
- CIのLinuxで落ちた比較を直したとき(2026-12-25)に足した、子を起動する次の2件も、同じ同時の数と負荷で100回流した。失敗は0回で、時間は11秒である(`--repeat 100 --timeout 300`)。
  - `test_the_compared_runs_write_no_bytecode_and_the_warming_does`
  - `test_the_randomizing_is_stopped_only_when_asked_and_reaches_the_target_under_strace`

固定期待の作り直し:

- 作り直すのは、旧版か契約を変えたときだけである。リポジトリ直下で、本家CPython 3.10.11で流す。CIでは流さない。
- `native/ci/loop_startup_fixtures/`の`gen_arg_cases.py`・`gen_scenarios.py`・`gen_sources.py`・`gen_d_boundary.py`・`gen_fd_need.py`を使う。引数は、各ファイルの冒頭にある。かかる時間は、`gen_arg_cases.py`・`gen_d_boundary.py`(約25分)・`gen_fd_need.py` の冒頭だけにある。
- `gen_d_boundary.py`を流した後は、`gen_fd_need.py`も流す。事例の名前が変わるためである。
- 事例を足すか名前を変えたら、`check_loop_startup.py --write-mac-list`で、Macで飛ばす一覧を作り直す。

時間(作業機のLinux x86_64。比較器自身の検査を含む1回):

| 条件 | 秒 | 内訳 |
|---|---|---|
| 空いた機械(1460件・自己検査88件の時点) | 602 | 比較 約402・自己検査 約200 |
| Ubuntu 24.04の容器(1464件・自己検査101件。ほかの比較と並べて流した) | 659 | 比較 約450・自己検査 205 |
| 負荷平均25〜30の混んだ機械(1464件。3回) | 1015・1023・1046 | 自己検査は262〜285 |

CIの4機種の時間(2026-12-26。Nativeのrun 51803868072・commit `3b21606`。手動で流した。Linuxは1464件一致・自己検査102件合格。Macは1088件一致・未実施376件・自己検査71件合格):

| 機械 | 比較の「所要」の秒 | そのうち自己検査の秒 |
|---|---|---|
| `ubuntu-24.04`(x86_64) | 954 | 259 |
| `ubuntu-24.04-arm`(arm64) | 789 | 230 |
| `macos-15-intel`(x86_64) | 485 | 26 |
| `macos-15`(arm64) | 175 | 7 |

- Macの前提の記録(2機種とも同じ): `RLIMIT_NOFILE`のsoftの上限は10240、fd 1のパイプの`st_blksize`は16384。fdの上限による未実施は0件。

`r4l-universal`の時間(2026-12-26。PR用のNativeのrun 51907012373・attempt 4・commit `eb818aa`。2機種とも1088件一致・未実施376件・自己検査71件合格。前提の記録は上の2機種と同じ):

| 機械 | 比較の「所要」の秒 | そのうち自己検査の秒 |
|---|---|---|
| `macos-15-intel`(x86_64) | 464 | 25 |
| `macos-15`(arm64) | 198 | 7 |

CIの形:

- `r4l`は、`build`の後に4機種で流す。`build`の2回のビルドの`loop_startup_contract`が同じことを確かめ、1回目だけを比べる(#516の形)。上限は60分である。
- `r4l-universal`は、`combine`の後にMac 2機種で流す。署名と2種類のCPUを確かめ、署名後の1本を比べる。上限は55分である。
- どちらも、比較器自身の検査を含めて1回だけ流す。1回の上限は2400秒(40分。`build.py`の`R4L_TIMEOUT`)である。
- ジョブの上限は、1回の上限に準備の見込み(`r4l`は10分・`r4l-universal`は5分)を足した値より大きくした。準備の見込みは推測である。
- `build`と`verify-universal`の上限は変えていない。`build`には、exampleのビルドと単体検査だけを足した。#603 の後は、単体検査は`quality`が流す。
- `native.yml`のジョブの定義は32個で、matrixを展開した実行は93件である(2026-12-25に、main `7937d33`にR4Lを足した形で数えた)。#475・#494・#541・#546の分も含めると、38個・113件である。R4Lで増えたのは、`r4l`の定義1個・実行4件と、`r4l-universal`の定義1個・実行2件である。
- 上限を決めたときのMacの時間の見積りは、1回が約1530秒(約25分)だった(推測)。実測は上の表のとおり、それより短い。
  - 元の値は、LinuxでMacと同じ事例の集合(当時1068件)を流した178秒と、純粋な自己検査の10秒である。
  - これに、R4Eで記録した倍率(CIのMac x86_64は手元の5.3〜7.9倍)の上限を当てた。
- `r4l-universal`は、464秒と198秒で終わった(上の表)。1回の上限の2400秒より短い。上限は変えていない。

### R4P-1の比較

#601の許可の仲介の判定(旧`loop-permission.py`)は、製品CLIへ未登録・未配布の開発用実装である。
[契約と認めた差](design.md#許可の仲介の判定r4p-1)、[APIと入口](../native/README.md#許可の仲介の判定r4p-1)を参照する。
比較は、旧版と、今回のソースから作った検査用実行物`loop_permission_contract`に、同じ入力を渡して行う。
標準出力の全バイト・終了コード・標準エラー・記録の行の全バイトを比べる。組B・D・Eでは、判定の前後で、記録を除く場面のフォルダが変わらないことも確かめる。

必要な環境は次のとおり。

- 比較器のPythonは、本家のCPython 3.10.11であること。違えば、比べずに不合格にする。比較器を動かしたPythonで旧版を動かす。
- root以外の通常利用者であること。中を読めないフォルダの場面があるためである。
- `git`があること。判定が起動する`git`は、旧版とRustのどちらも本当に動く。
- `strace`・名前空間・特別な地域設定・`requirements-dev.txt`の依存・dockerは、比較には要らない。

```bash
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && cargo test --locked -p dev-workflow-cli --example loop_permission_contract -- --skip environment_guard:: --skip host_check:: --skip publish_guard::)
(cd native && cargo test --locked -p dev-workflow-platform loop_permission)
(cd native && cargo build --release --locked -p dev-workflow-cli --example loop_permission_contract --target x86_64-unknown-linux-musl)
<本家 CPython 3.10.11 の python> -B native/ci/check_loop_permission.py \
  --fixture "$CARGO_TARGET_DIR/x86_64-unknown-linux-musl/release/examples/loop_permission_contract"
```

- 最後の行が`R4P: 合格`で、終了コードが0なら合格である。
- 「旧版がdeny・Rustがallow」「旧版が落ちてRustがallow」「旧版がallow・Rustがdeny」を別々に数える。1件でもあれば不合格である。前の2つは、ほかの差より先に出す。
- 比較の前に、比較器自身の検査を必ず流す。検査に飛ばした物があれば不合格にする。
- 場面のコマンドの文字列は、判定させるだけで実行しない。場面は使い捨てのフォルダで流し、本物の無人ループの記録・状態・設定には触らない。
- 比較器の引数は次のとおり。
  - `--fixture`: `loop_permission_contract`の絶対パス。`--measure`のほかでは必須である。
  - `--seed <数>`: 組Cだけを、別の種(乱数の出発の値)で流す。最後の行は`R4P(別の種): 不一致 0`になる。
  - `--legacy <パス>`: 旧版の置き場。プラグインと旧版のテストを含む、同じ形の木の中の物を渡す。SHA-256が固定した値と同じ物だけを使う。
  - `--groups B,E`: 一部の組だけを流す。合格に数えない。
  - `--count <数>`: 組Cの件数。`--seed`か`--groups`と一緒に使う。
  - `--as-darwin`: Macの場面と件数をLinuxで流す。模擬なので合格に数えず、終了3になる。
  - `--measure`: 入れ子とリンクの連なりの境目を測り直して、表の形で出す(保守用)。

#### 組と件数(R4P-1)

件数は、組とOSごとに比較器の`EXPECTED`へ固定し、違えば不合格にする。`scripts/test_loop_permission*.py`を変えたら、組Aの件数も数え直して、`EXPECTED`とこの節の表を直す。

| 組 | 中身 | Linuxの件数 | Macの件数 |
|---|---|---|---|
| A | 旧版のテスト(`scripts/test_loop_permission.py`・`_tree.py`)を流し、`decide`の呼出しごとに、同じファイルの状態でRustも呼ぶ。シェルの読み方のテスト(`_shell.py`)の例2,346件も、判定だけを比べる | 4,834 | 4,789 |
| B | 手で選んだ場面。拒否の行・境目の値・`allow`の種類・許可リストの順・再帰の削除など | 3,410 | 3,410 |
| C | 決まった種(601)から、構文の部品を組み合わせて作る場面 | 120,000 | 12,000 |
| D | 1件ずつの起動。Bの代表・落ちる入力の5種類・2つの境目・中身の数の上限・時刻・標準入出力の異常・`PATH`の無い環境・`SIGINT`・`--is-protected`・異常終了 | 851 | 313 |
| E | 記録。大きさの境目・パスの形・親のリンク・通常ファイルでない先・権限・文字番号の符号化 | 97 | 95 |

| 組(Linux) | `allow` | `deny` | 旧版が落ちる |
|---|---|---|---|
| A | 2,318 | 2,516 | 0 |
| B | 1,225 | 2,140 | 45 |
| C | 44,288 | 75,712 | 0 |
| D | 241 | 460 | 62 |
| E | 43 | 47 | 0 |

- 組Dの851件(Linux)の残り88件は、応答が見えない件(標準出力を付け替えたもの)10・`SIGINT`の信号3・わざと起こす異常終了3・`--is-protected` 72である。
- 組Eの97件(Linux)の残り7件は、権限のマスクとファイルの大きさの上限を変えて、1件ずつ起動する件である。
- 組DのMacの313件では、時刻帯の誤りのファイルの3件と、ちょうど48時間のずれの1件を、`allow`にも`crash`(旧版が落ちる)にも入れずに`bad-zone`として数える。Macの実機では、旧版が落ちずに通る形があるためである。落ちるかは固定せず、旧版とRustの一致だけを見る。
- 組Aで外す呼出しは、Linuxで27件・Macで26件である。ファイルの読み方・子の起動・時計・上限の値を、テストが旧版の中だけで差し替えている間の呼出しで、差し替えがRustに効かないためである。子の起動だけを差し替えた呼出しは、子を起動しなかった件を比べる。
- 組Aのシェルの例は、比較器がシェルで実行することは無い。実際のシェルと比べるのは、旧版のテスト自身である。
- 組AのうちMacで流さないテストは、3件である。
- 組Cは、`allow`を25%以上にする。固定の種での割合はLinuxで36.9%である。
- 組Cの別の種の結果は、種7・20261228・987654321のどれも、120,000件で不一致0である。
- `git`・`gh`・設定とスクリプトを比べるコマンドの細かい場面は、[R4P-2の比較](#r4p-2の比較)で比べる。
- フォルダの中身の数の上限は、ちょうどの20,000個と、1つ上の20,001個で見る。
- リンクの連なりは、作業フォルダとプラグインの場所の4経路だけで旧版が落ちる。残りの28経路は、40段を超えると決まった理由で拒否する。どちらも、最後に通る段と次の段を比べる。
- 旧版が落ちる件は、Rustの決まった`deny`の応答・終了0・空の標準エラー・記録なしと照らす。
- 閉じた標準入力・標準出力・標準エラーは、2026-11-12 08:55の決定のとおり、`/dev/null`を渡した旧版と比べる(組Dの14件)。
- 前の件の状態が残らないことを確かめる。組Bの全部と、組Cの先頭の12,000件は、件の順を入れ替えてもう1回流す。組Dの件は、1プロセスで続けて流す形でも同じ結果になることを見る(プロセスの起動の状態で決まる件を除く)。
- 判定が起動する`git`は、比較器が`PATH`を渡して探させる。比べる前に1回、時間の上限の外で動かす。
  - `PATH`が無いと、Macでは`/usr/bin/git`(本物の`git`を探してから起動する中継ぎのコマンド)を使う。探す時間が判定の上限(3秒)を超えると、答えが`deny`に変わる。
  - `PATH`の無い環境は、組Dの3件(Macは2件)で見る。2件は、`git`を起動しない件と、`git`がいつも失敗する設定の件である。起動が遅くても、答えは変わらない。
  - 残りの1件は、既定の場所の`git`が動いて`allow`になる件で、Linuxだけで流す。Macでは、`PATH`が無いまま`git`が成功する形を比べていない。
- 旧版の拒否の行は、2本の比較器が、重ならず漏れもなく受け持つ(`GIT_FUNCTIONS`・`GIT_PREFIXES`)。この比較器の範囲は、全部を1回以上通す(93か所)。通さない行は3か所で、理由つきの表(比較器の`UNREACHABLE`)に固定する。
- 比較器自身の検査は、28件である。
- Rustの単体検査は、exampleの`loop_permission`が39件(R4P-2の分を含む)、platformの`loop_permission`が1件である(2026-12-29)。

#### 変異の流し方(R4P-1)

変異は、Rustのソースをわざと壊し、比較器が不合格にすることを確かめる検査である。CIでは流さず、手元で流す。

```bash
<本家 CPython 3.10.11 の python> -B native/ci/loop_permission_mutations.py --list
<本家 CPython 3.10.11 の python> -B native/ci/loop_permission_mutations.py --fixture <loop_permission_contract の絶対パス>
```

- `--only <名前,…>`で一部だけを、`--part 1/4`のように書くと、分けて同時に流せる。
- 変異ごとに、「壊す字面が決まった数だけある」「ビルドが通る」「狙った組の比較が、狙った種類の違いを出す」の3つを見る。1つでも満たさなければ不合格にする。
- リポジトリのソースは書き換えない。コピーとビルド先は、`TMPDIR`の下の自分のフォルダに作り、終わったら消す。
- `--legacy <パス>`は、比較器と同じである。
- 変異は122個で、比較器が見つけたのは122個である(2027-01-01。作業機のLinuxの、基準の版の容器)。

#### R4P-1のCIのジョブと時間

- `r4p`は`build`の後の4機種、`r4p-universal`は`combine`の後のMac 2機種(署名後の1本)である。どちらも必須である。
- ジョブの上限は、25分ずつである。
  - R4P-1とR4P-2の2本の比較器の、起動の合計に掛ける上限は1080秒(`build.py`の`R4P_TIMEOUT`)、比較器の中の期限はR4P-1が1020秒・R4P-2が660秒(`INNER_TIMEOUT`)である。
  - 1080秒に準備の見込みの5分(推測)を足しても23分で、25分より短い。
  - 前は720秒と20分だった。IntelのMacの2本の合計が、見積りで410〜590秒になったので延ばした(推測。Macでは未測定)。
- `build`には、exampleのビルドと単体検査と、文字の表の照らし合わせだけを足した。`build`と`verify-universal`の上限は変えていない。
- Macの分は、まとめたジョブの`mac-intel-9`と`mac-apple-6`の中で流す([まとめ方](../native/ci/README.md#ciのジョブの分け方とまとめ方603))。この2つのジョブの上限は、140分から180分になり、R4Pの上限を延ばして190分になった。
- `native.yml`のジョブの定義は62個、機種ごとに数えた実行は116個(うちMacは46個)、必須のジョブの一覧(`REQUIRED_NATIVE_JOBS`)は59個になった(2026-12-31に、段階3の配布の形の上で数えた)。増えたのは、Linuxの`r4p`の定義1個・実行2個である。 #630を取り込んだ後は、定義が67個、実行が117個である(Macの46個と、必須の59個は同じ。2026-12-31に数えた)。

| 環境 | 比較の時間 |
|---|---|
| 作業機のLinux x86_64 | 311.2秒(自己検査37.1秒・組C 205.4秒を含む。2026-12-29。ほかの重い検査と同時)。参考の値: 83.2秒(2026-12-28。ほかの重い検査が少ないとき) |
| CIのLinux(x86_64・arm64) | 未確認 |
| Mac x86_64(Intel) | 未確認。参考の値: 186.7秒(自己検査46.3秒を含む。2026-12-28、確かめ専用のブランチの実行 52298133225) |
| Mac arm64(Apple Silicon) | 未確認 |

- 表の「参考の値」は、今のソースより前の版で測った。
- 今のソースでは、Macの2機種とも、実機での比較の合格と時間は未確認である。
- 前の版の結果: IntelのMacの実機(上の実行)では、組A〜Eの不一致は0件で、比較は合格した。ジョブの全体は約8分だった。

### R4P-2の比較

#602の、許可の仲介の判定の残り(`git`・`gh`・設定とスクリプトの比較の例外)の、旧版との比較である。未登録・未配布の開発用実装である。
[契約](design.md#許可の仲介の判定の残りr4p-2)、[APIと入口](../native/README.md#許可の仲介の判定の残りr4p-2)を参照する。
必要な環境と、比べる物(応答・終了コード・標準エラー・記録・場面の前後)は、[R4P-1の比較](#r4p-1の比較)と同じである。`git`も要る。

```bash
<本家 CPython 3.10.11 の python> -B native/ci/check_loop_permission_git.py --fixture <loop_permission_contract の絶対パス>
```

- 最後の行が`R4P-2: 合格`で、終了コードが0なら合格である。
- 場面は、使い捨てのGitのリポジトリと、引数と環境を記録する偽の`git`・`gh`で作る。コマンドの文字列は判定させるだけで、実行しない。通信しない。
- 旧版と違う判定は、種類ごとに数える。「旧版がdeny・Rustがallow」「旧版が落ちてRustがallow」を、ほかより先に出す。1件でもあれば不合格である。
- 比較器の引数は、R4P-1と同じ`--fixture`・`--legacy`・`--seed`・`--groups`・`--count`・`--as-darwin`である。旧版のSHA-256の固定も、R4P-1の比較器の値を使う。

| 組 | 中身 | Linuxの件数(`allow`・`deny`) | Macの件数(`allow`・`deny`) |
|---|---|---|---|
| G1 | 副コマンドとオプションの表・全体のオプション・動く場所 | 11,741(1,100・10,641) | 11,741(1,094・10,634) |
| G2 | 本物のリポジトリでの、書き込みの対象 | 11,064(3,523・7,541) | 2,213(669・1,538) |
| G3 | 偽の`git`の答え・失敗・時間切れ・PATHの形・設定のhookの問い合わせの答え | 815(436・379) | 283(154・129) |
| G4 | pushの行き先と、originの子 | 252(52・200) | 127(24・103) |
| G5 | `gh`とレビュー入力 | 398(92・306) | 398(92・300) |
| G6 | 設定とスクリプトの比較の例外 | 256(51・205) | 256(51・205) |
| G7 | 決まった種(602)から作る場面 | 24,000(7,035・16,965) | 3,000(890・2,110) |
| G8 | 1件ずつの起動・`SIGINT`・リンクの連なり | 417(63・325) | 197(60・108) |

- 組G8の残りは、旧版が落ちる25件と、`SIGINT`の4件(索引・HEAD・設定・originの子の途中)である。旧版が落ちる件は、Rustの決まった`deny`の応答と照らす。
- 組G3では、起動した子の引数・環境・標準入出力・回数も比べる。
- 組G3・G4の時間切れは、待てば通る答えを返す`git`で作る。上限が延びると`allow`になるので、違いとして見つかる。
- Macでは、大文字と小文字だけが違う名前を見る場面(組G1の13件・G2の6件・G5の6件)を、`allow`・`deny`の数の固定から外す。Macのファイルシステムは区別しないのが標準で、判定がLinuxと違いうるためである。旧版との比べは、ほかの場面と同じに行う。
  - 組G8の「リンク40段の先へ`git format-patch -o`」の1件も、同じ扱いにする。OSがたどるリンクの数の上限が、Linuxは40・macOSは32だからである。手元のMac(Apple M1・macOS 27.3)では、旧版もRustも`deny`だった。
- Macの件数は、Linuxでの模擬(`--as-darwin`)で数えた。実機での合格は未確認である。
- 組G7の別の種の結果は、種11・12・13のどれも、24,000件で不一致0である。
- この比較器が受け持つ旧版の拒否の行は、73か所を1回以上通す。届かない行は4か所で、理由つきの表(比較器の`UNREACHABLE`)に固定する。
- 比較器を途中で止めると、`TMPDIR`に`r4p2-`で始まる場面のフォルダが残る。自分が流した回の物だと確かめてから消す。
- 比較器自身の検査は12件、Rustの単体検査は、R4P-1の分と合わせて`loop_permission`が39件である。

変異は、`native/ci/loop_permission_git_mutations.py`にある。当て方と合否の決まりは、[R4P-1の変異](#変異の流し方r4p-1)と同じである。

```bash
<本家 CPython 3.10.11 の python> -B native/ci/loop_permission_git_mutations.py --list
<本家 CPython 3.10.11 の python> -B native/ci/loop_permission_git_mutations.py --fixture <loop_permission_contract の絶対パス> --part 1/6
```

- 変異は148個で、比較器が148個の全部を見つけた(2027-01-01。作業機のLinuxの、基準の版の容器)。
  - `check_script_places`の、`-`で始まるリンクの検査を外す変異は、入れていない。`check_words_as_paths`が先に同じ検査をするので、外しても結果が変わらない。

| 環境 | 比較の時間(自己検査を含む) |
|---|---|
| 作業機のLinux x86_64 | 約65〜125秒(2026-12-29。混み具合で変わる) |
| CIのLinux・Macの2機種 | 未確認 |

### R4V-1の比較

#590のreview-guardの土台と`start`・`take`・`seal`(旧`review-guard.py`)は、製品CLIへ未登録・未配布の開発用実装である。
[契約と認めた差](design.md#review-guardの土台とstarttakesealr4v-1)、[APIと入口](../native/README.md#review-guardの土台とstarttakesealr4v-1)を参照する。
比較は、旧`review-guard.py`(旧版)と、今回のソースから作った検査専用の入口`review_guard_contract`を、同じパスの同じ中身の使い捨てリポジトリで、順に動かして行う。
終了コード・標準出力・標準エラー・作業ツリーと`.git`と記録の木(中身・種類・権限・残った一時ファイル)を比べる。本体が直接起動した`git`と`grep`の引数・環境・標準入力・順番も比べる。

必要な環境は次のとおり。どれかが欠けると、省かずに失敗する。

- 本家のCPython 3.10.11で、root以外の利用者であること。比較器は、自分を動かしたPythonで旧版を`-B`で起動する。標準ライブラリのSHA-256(`r4h_fixtures/stdlib.json`)と、旧版のSHA-256も確かめる。
- Linuxでは、そのPythonにpidfd(`os.pidfd_open`と`signal.pidfd_send_signal`)があること。旧版の`run-checks`が使う。uvの3.10.11には無い。作り方は[R4Qの比較](#r4qの比較)の「流し方」にある。
- `git`・GNUの`grep`・`bash`・Cコンパイラ`cc`。`cc`は、`git`と`grep`の起動を記録する小さいプログラム(`probe.c`)を組むのに使う。
- 道具を探す場所は、Linuxでは`/usr/bin:/bin`に固定し、Macでは比較器の`PATH`を使う。Macでは、GNUの`grep`と`bash`を先に置いた`PATH`で流す。
- `requirements-dev.txt`の依存・`strace`・利用者の名前空間は要らない。
- 一時フォルダは、tmpfs(メモリ上の置き場。`/dev/shm`など)に置かない。R4VとR4Mの比較に当てる。tmpfsでは、中身の無い大きなファイルの使用ブロック数が、読むだけで変わるためである(どのプログラムが読んだかは未確認)。

```bash
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && cargo test --locked -p dev-workflow-cli --example review_guard_contract -- \
  --skip environment_guard:: --skip diff_snapshot:: --skip task_digest_definition:: \
  --skip paths::bytes:: --skip paths::resolver:: --skip paths::unicode:: --skip host_check::)
(cd native && cargo build --locked -p dev-workflow-cli --example review_guard_contract)
<本家 CPython 3.10.11 の python3> -B native/ci/check_review_guard.py \
  --fixture "$CARGO_TARGET_DIR/debug/examples/review_guard_contract"
```

- 全件の合格は、最後の行が`R4V: 合格`で、終了コードが0のときだけである。`--part`の回の合格は、最後の行が`R4V: 合格(thin の分だけ。残り <件数> 件は universal のジョブ)`の形になる(`universal`の回は、2つの名前が入れ替わる。x86_64では、流した本の名前と、残りの本の名前の全部が並ぶ)。
- `--skip`は、同じexampleに取り込んだ部品のテストを外す。外す名前は7つである(`host_check::`はR4V-2で足した)。外したテストは、それぞれの部品のexampleで流す。R4V自身のテストは、R4V-1の時点で39件だった(2026-12-28)。R4V-3で取り込んだ`check_process`のテストは外さない。今の件数は[R4V-3の件数](#r4v-3の件数)にある。
- 比較器の引数は次のとおり。
  - `--fixture <絶対パス>`: 今回ビルドした`review_guard_contract`。不在・実行不能・相対パスなら失敗にする。
  - `--groups A,B`・`--only <名前の一部>`: 絞って流す。`--only`はコンマで区切って複数書け、`=<名前>`は完全一致になる。
  - `--part <本の名前>`: 全件を分けた1本を流す。名前はCPUで決まる。x86_64では`thin-1`・`thin-2`・`universal-1`〜`universal-3`、arm64では`thin`・`universal`である。ほかの絞り込みと一緒には使えない。MacのCIだけが使う([分け方](#r4v-1のmacの比較の分け方))。手で流す全件と、Linuxでは付けない。
  - `--legacy-pair`: Rustの代わりに、旧版を2回流して比べる。`--fixture`とは一緒に使わない。
  - `--write-expected`: 旧版の固定の期待を作り直す。Linuxだけで動く。`--fixture`は要らない。`--groups`と`--only`の絞り方は、ふつうの比較と同じである。選んだ件が0件なら、何も書かずに失敗にする。
  - `--jobs <数>`: 同時に流す場面の数(既定は4とCPUの数の小さい方)。`--slowest <数>`: 遅い場面を並べる。
- 絞った回と`--legacy-pair`の回は、合格の判定をしない。不一致が無ければ終了2、不一致があるか0件なら終了1である。
- 1回の内側の上限は40分(`INNER_TIMEOUT`)である。上限に当たると、流し終えた群・途中の群(終わった件数と全件数)・途中の件の名前を出して、不合格で終わる。手元では、環境変数`R4V_COMPARISON_TIMEOUT`(秒)で変えられる。

#### R4V-1の件数

件数は、`r4v1_cases.py`・`r4v2_cases.py`・`r4v3_cases.py`の`EXPECTED_COUNTS`に、機種ごとに固定してある。違えば不合格になる。
この節の件数は、R4V-1の時点の値である。今の全件の件数は[R4V-3の件数](#r4v-3の件数)にある。

| 群 | 中身 | Linux | Mac |
|---|---|---|---|
| A | 引数(8コマンドの誤りの文・help・解析の結果) | 3,388件 | 3,388件 |
| B | 事前検査と起動の場面・5コマンドの境界の印 | 94件 | 92件 |
| C | 正常な流れ(`start`→`take`→`seal`) | 67件 | 67件 |
| D | 止める所 | 168件 | 168件 |
| E | 変化の検出 | 410件 | 410件 |
| F | 記録の改竄(型の違う記録を含む) | 708件 | 708件 |
| G | 書き込みの安全 | 81件 | 81件 |
| H | 旧版とRustの記録の相互の読み取り | 23件 | 23件 |
| I | 起動と終わり方 | 143件 | 137件 |
| J | 受領書の見本 | 6件 | 6件 |
| 合計 | | 5,088件 | 5,080件 |

- 場面のファイルごとの内訳(Linux)は、`r4v1`が4,765件、`r4v2`が319件(B 5・E 83・F 228・J 3)、`r4v3`が4件(B 1・J 3)である。`seal`の後の変化と、R4V-2・R4V-3のための場面を、後の2つに置いた。
- 場面は1,746件で、群Aの残り3,342件は、まとめて流す引数である。まとめて流す引数は、固定の期待を持たず、その場で流した旧版の結果と比べる。
- Macで流さないのは8件である。消えた作業場所の2件(群B)と、`/dev/full`の6件(群I)で、理由は各場面の`linux_only`にある。
- Macで未実施にできるのは、UTF-8でない名前を作る`C-odd-names`の1件だけである。2026-12-28の全件では、2機種とも未実施になった(errno 92。Macの`EILSEQ`)。名前の作成が`EILSEQ`か`EINVAL`で拒まれたときだけ認める。Linuxでは未実施を認めない。
- `bash`か、隣の`diff-snapshot.sh`が無い配置の14件(`B-layout-*`)は、旧版をもう1回、ふつうの配置で流す。Rustの結果を、その旧版の結果と比べる。
- 群Fのうち、型の違う記録の場面は次のとおり。
  - `take`と`seal`へ渡す記録の、欄の型が違う222件(`F-start-type-*`・`F-state-type-*`)。旧版が止まる184件は、文だけを比べない。終了コードと、`git`と`grep`の起動の列の一致も比べる。
  - `take`と`seal`へ渡す記録の、一覧の要素と本文の出どころの値の型が違う90件(`F-start-item-*`・`F-state-item-*`。次の1件を除く)。文まで全部比べる。
  - `quality_paths`に数と文字列が混ざった1件(`F-start-item-quality_paths-mixed`)。旧版の文は、実行ごとに2通りのどちらかになる。両版の文が、その2通りのどちらかであることを確かめる。
  - `check_current`へ渡す記録の、欄か要素の型が違う213件(`F-check-type-*`が115件・`F-check-item-*`が80件・`F-check-set-*`が18件)。文まで全部比べる。
- Macだけの期待を持つ場面は5件である(`r4v1_cases.py`の`MAC_ONLY`)。旧版かRustが、MacでLinuxと違う動きをする場面である。#593を直した版は、全件がMac 2機種で合格した(Intelはrun 52479189867・2026-12-29。Apple Siliconはrun 52678641171・2026-12-30)。
  - 旧版が終了2で止まる2件(Linuxと違う): `B-launch-unreadable-cwd`・`-parent`。
  - 旧版と同じになる3件: `B-sigchld-precheck-refused`・`B-sigchld-precheck-killed`・`B-sigchld-git-fails`。
- `E-walk-late-file`(一覧を開いた後に足したファイル)は、Intel Macの最初の回で不一致だった。原因は、Rustの差し込みの地点が、旧版と違って一覧を開く前に在ったことである。
  - Macの`fdopendir`は、開いた時に最初の一塊を読む。旧版は足したファイルを見ず、Rustだけが見た。Rustの地点を「開いた後・読む前」へ直した。Linuxは読む時に見るので、この違いが出なかった。
  - 直した後は、Mac 2機種とも一致した(run 52163656135・2026-12-28)。
- 時点を決めない`SIGINT`の3件(`I-race-sigint-start`・`-take`・`-seal`)は、起動から終わりまでを等分した時点で、各版に20回ずつ送る。認める結果の種類は[設計の表](design.md#時点を決めないsigintの結果の種類r4v-1)にある。種類ごとの回数は出力に出すだけで、合否には使わない。
- 旧版の1〜899行で止まる所(`raise GuardError`)は80行ある。78行に1件以上の場面がある。残りの2行(226・234)には到達できない。理由は`lines.json`にある。
- 変化の検出で比べる17欄(`observation`)のうち、15欄に、その欄が変わる場面がある。残りの2欄(`root`・`exclude_patterns`)は、比べる前の検査が先に止める。理由は`fields.json`にある。

固定の期待(旧版の結果の控え):
- `review_guard_fixtures/expected/`にある。`r4v1.json`が1,423件、`r4v2.json`が319件、`r4v3.json`が4件で、合わせて1,746件である。
- 旧版の結果も、毎回この期待と照らす。旧版が期待と違えば不合格になる。
- Macでは、道具とOSの文が違いうるので、終了コード・例外の型・旧版の行・違った欄だけを照らす。旧版とRustの比べは、Macでも全バイトで行う。
- 作り直すときは、Linuxで`--write-expected`を流し、差を人が読んでからcommitする。

比較器自身の検査は、R4V-1の時点で49件で、比較の前に流れる(`review_guard_fixtures/selftest.py`)。今の件数は[R4V-3の件数](#r4v-3の件数)にある。`--part`の回は、`thin`の1本目だけが流す([理由](#r4v-1のmacの比較の分け方))。ほかの本では、`R4V: 自己検査は流していない。thin のジョブに任せた`で始まる1行が出る(x86_64では`thin-1`になる)。飛ばした検査があれば不合格にする。件数0・未起動・時間切れ・件数の違い・差し込みの空振り・期待と違う旧版の結果を、合格にしないことを確かめる。

#### R4V-1の変異

変異は、比較器が見逃さないかを確かめるために、わざと入れる不具合である。作業ツリーは変えず、一時フォルダのコピーに1つずつ当ててビルドする。

```bash
<本家 CPython 3.10.11 の python3> -B native/ci/check_review_guard_mutations.py \
  --fixture "$CARGO_TARGET_DIR/debug/examples/review_guard_contract"
```

- 比較と同じ環境と、cargo 1.99.1が要る。ビルドは`--offline`なので、依存を先に取ってあること(上のビルドで取れる)。
- `--only <名前の先頭,…>`は絞って流す。合格の判定はせず、不合格が無ければ終了2になる。`R4V_MUTATION_WORK`で、作業フォルダを作る場所を変えられる。
- 一覧は`review_guard_fixtures/mutations/r4v1.json`の166件である。入口は`mutations/`の一覧を全部流すので、今は[R4V-2の87件](#r4v-2の変異)と[R4V-3の52件](#r4v-3の変異)も流れる。
- `check-binding-type`の1件は、R4V-2で、当てる先を`verify.rs`へ移した。狙いの場面と件数は変えていない。
- `line-634`の1件は、R4V-3で、狙いの場面を`B-boundary-run-checks`から`F-plan-sha-empty`へ替えた。前の場面が無くなったためで、件数は変えていない。

| 種類 | 件数 |
|---|---|
| 止まる行の確かめを外す(到達できる78行の全部) | 81件 |
| `take`・`seal`の比べから、欄を外す | 15件 |
| `check_current`の比べから、欄を外す | 15件 |
| 値の計算(`TARGET_SHA256`)から、欄を外す | 17件 |
| `check_current`のほかの確かめを外す | 3件 |
| `check_current`へ渡した記録の型の誤りを見落とす(`commit_paths`と`ignored`の要素・`review_binding_sha256`) | 3件 |
| 開き方・権限・`fsync`・2回目の取り直し・機密の読み取り・実行物の取り直しなど | 26件 |
| 事前検査に`bash`か隣のスクリプトを使う・無いときに事前検査を飛ばす | 4件 |
| 無視された`SIGCHLD`を、そのまま子へ渡す | 1件 |

- R4V-1の時点の合格は、終了コードが0で、最後の行が`R4V 変異: 合格: 165 件・生き残りか数えない物 0 件・<秒> 秒`のときである。
- 比べた結果が違ったときだけ、見つけたと数える。ビルドの失敗・差し込みの空振り・旧版の側の違い・Rustの異常終了は数えず、不合格にする。
- CIでは流さない。

#### R4V-1のMacの比較の分け方

Macでは、全件が1つのジョブの時間に収まらない。だから、MacのCIだけ、比較を2つのジョブに分ける(2026-12-28の管理担当の決定)。Intel Macは、R4V-3で、それぞれをさらに分けた(下の`PART_SPLITS`の項)。

| 群 | `r4v`のMac 2機種(`thin`) | `r4v-universal`(`universal`) |
|---|---|---|
| A・B・J | 流す | 流す |
| C・E | 流す | 流さない |
| D・F・G・H・I | 流さない | 流す |

- `thin`はCPUごとのビルドの実行ファイル、`universal`は2つのCPUを1本にまとめて署名した実行ファイルで流す。
- **MacのCIは、Mac共通の実行ファイルで全件を流していない。** 流さないのは、群CとEである。CPUごとの実行ファイルでは、群D・F・G・H・Iを流さない。
- Linuxの`r4v`は分けず、2機種とも全件を流す。
- R4V-1の時点のMacの件数は、`thin`が3,963件、`universal`が4,603件である。両方で流す3,486件を引くと、全件の5,080件になる。
- 比較器自身の検査は、`thin`の1本目だけが流す。ほかの本は流さず、同じ機種のその本に任せる。
  - 理由は、Macの1本を約25分に収めるためである。Intel Macでは、この検査だけで210秒かかる。
  - どの本も必須のジョブなので、検査は減らない。`thin`の1本目で検査が落ちれば、CIは不合格になる。
- 割り当ては、`r4v<番号>_cases.py`の表`PARTS`に、群の名前で書く。件数や並び順では割らない。表と、足し方は[設計のCIの形](design.md#r4vのciの形)にある。
- `thin`と`universal`のそれぞれを何本に分けるかは、`check_review_guard.py`の表`PART_SPLITS`で決める(R4V-3で足した)。
  - CPUごとに数を持つ。Intel Macは`thin` 2本・`universal` 3本、Appleは1本ずつである([決定と理由](design.md#ciの分け方r4v-3))。
  - 2以上にすると、`--part`の名前は`thin-1`・`thin-2`の形になる。件の行き先は、件の名前のsha256を本の数で割った余りで決まる。`thin`だけは、1本目の4件に1件ほどを2本目へ回す。場面を足しても、ほかの件の行き先は変わらない。
  - 数を変えるときは、`native.yml`の行も合わせる。違えば`check_workflow.py`が不合格にする。
- 比較器が、場面を流す前に次を確かめる。1つでも外れれば不合格にする。
  - 1つの種類の中の本どうしに重なりが無く、合わせるとその種類の全件になる。
  - 2つの種類を合わせると、全件と過不足なく同じである。
  - 重なるのは、「両方」と決めた群だけである。
  - どちらにも入らない群と件、表に無い単位と群が無い。
  - どの本にも、`start`・`take`・`seal`がRustでふつうに成功する件が1件以上ある。
  - `thin`と`universal`の件数が、単位と機種ごとの固定の値(`EXPECTED_PART_COUNTS`)と同じである。
- `build.py`は、`native.yml`の行の本の名前を比較器へ渡す。その機種で許されない名前なら、比較の前に止まる。Linuxの行には本の名前が無く、全件を流す。取り違えと渡し忘れは、`test_native_ci.py`の`R4VConnectionTests`が見つける。

確定する版の全件の記録:
- R4V-1の確定する版の`--part`を付けない全件を、Mac 2機種(IntelとApple)で1回ずつ手で流し、どちらも`R4V: 合格`だった(run 52188602902・確かめ用のcommit `865e4323`・2026-12-28)。
  - 5,080件で、不一致は0件、比較器自身の検査は49件合格である。未実施は`C-odd-names`の1件だけである。
  - CPUごとにビルドした実行ファイルで流した。
- 比較器・場面・Rustを変えたら、確定の前に、Mac 2機種の`--part`を付けない全件をもう1回ずつ流す。最後の行が`R4V: 合格`で、終了コードが0であることを確かめる。
- Intel Macの全件は、`thin`と`universal`の全部の本(今は5本。R4V-2までは`thin`と`universal`の2本だった)を流して代えてよい。
  - 条件は、どの本も、同じcommitから作った同じ実行ファイル(CPUごとの物。sha256が同じ)で流すことである。
  - 全部の本を合わせると全件になることは、比較器の`check_parts`が、場面を流す前に確かめる。
- Apple Siliconの全件は、同じPRに入れる後の単位の、確定する版で1回流せば、前の単位の分に代えてよい。
  - 後の単位の版が、前の単位の場面を全部含むためである。
  - 合格するまで、そのPRを開かない。
- CIの2つのジョブが緑になっただけでは、どちらの代わりにもならない。`thin`と`universal`を、別の実行ファイルで流すためである。
- 例外(6本目の束のPRの1回だけ。2026-12-31の全体の管理担当の決定。ほかのPRには使えない): R4Vの、1つの実行ファイルでのMac 2機種の全件を、PRを開く前から後に回す。
  - 対象は、#629で比較器を変えた分と、Apple Siliconでまだ流していない全件である。
  - 後に回した全件は、`review-guard`を配る段階4の配布のPRを開く前に、その時の版で、2機種とも1回ずつ流す。それまでに合格しなければ、配布しない。
  - この束のPRのCIでは、件は全部流れる。ただし、`thin`と`universal`を別の実行ファイルで流すので、1つの実行ファイルで通した全件にはならない。このPRでは、そこを確かめられない。
  - 根拠: Intelは、同じ実行ファイルで5本とも合格した(run 52827649828・ソースは`01338d30`)。run全体の結果は、R4Vの後のジョブを取り消したので`cancelled`である。その後に変わったのは、比較の置き場の名前と作り方・起動を組めないときの文・自己検査3件だけである。R4VのRust・場面・件数・期待は変わっていない。
  - Mac 2機種の全部の本がPRのCIで合格するまで、mergeしない。比較が始まった後の不合格は、流し直さずに管理担当へ質問する。
  - runの番号と結果は、PRの本文と#629に書く。

#### R4V-1の時間とCIの上限

この節の時間と件数は、R4V-1の時点の値である。後の値は[R4V-2の時間](#r4v-2の時間)と[R4V-3の時間](#r4v-3の時間)にある。

2026-12-28に、作業機(hp-pc・Linux x86_64・4並列)で、本家のソースから作った、pidfdのあるCPython 3.10.11を使って流した値(比較器自身の検査は49件):

| 流した物 | 件数 | 時間 | 結果 |
|---|---|---|---|
| 旧版とRustの比較の全件(自己検査を含む) | 5,088件 | 235.6秒 | `R4V: 合格` |
| ↳ そのうち、比較器自身の検査 | 49件 | 35.7秒 | 合格 |
| `--part thin`(自己検査を含む) | 3,965件 | 136.8秒 | `R4V: 合格(thin の分だけ。残り 1123 件は universal のジョブ)` |
| `--part universal`(自己検査なし) | 4,611件 | 122.0秒 | `R4V: 合格(universal の分だけ。残り 477 件は thin のジョブ)` |
| 旧版どうし(`--legacy-pair`) | 5,088件 | 201.0秒 | 不一致0件(合格の判定はしない回) |
| 変異 | 165件 | 624秒 | 生き残り0件 |

- `thin`は、`SIGINT`の種類「二重に閉じて、信号が隠れた」を足す前の比較器で流した。`thin`に、時点を決めない`SIGINT`の件は無い。
- 旧版どうしと変異は、比較器自身の検査が48件の版で流した値である。
- この種類を足す前の全件の1回は、`I-race-sigint-seal`の旧版の結果がこの種類に当たり、不合格になった。足した後は、全件も、3件を各版300回ずつ流した回も、不一致は0件だった。

Mac 2機種の全件の実測(run 52163656135・2026-12-28。`--part`なしの5,080件。CPUごとにビルドした実行ファイルで流した):

| 流した物 | Intel(`macos-15-intel`・4並列) | Apple(`macos-15`・3並列) |
|---|---|---|
| 結果 | `R4V: 合格`・不一致0件 | `R4V: 合格`・不一致0件 |
| 比較器自身の検査(48件) | 210秒 | 91秒 |
| 群A(まとめて流す引数) | 71秒 | 14秒 |
| 群A(場面) | 7秒 | 2秒 |
| 群B | 68秒 | 34秒 |
| 群C | 323秒 | 195秒 |
| 群D | 159秒 | 74秒 |
| 群E | 825秒 | 544秒 |
| 群F | 682秒 | 390秒 |
| 群G | 150秒 | 90秒 |
| 群H | 162秒 | 85秒 |
| 群I | 137秒 | 90秒 |
| 群J | 16秒 | 11秒 |
| 全体 | 2,810秒 | 1,620秒 |

- 群の時間は、流し終えた時刻の差である。
- この版の比較器自身の検査は48件である。R4V-1の確定した版は49件で、今の件数は[R4V-3の件数](#r4v-3の件数)にある。この版は、不安定になりうる所の直しと、`universal`で自己検査を流さない形を含まない。
- 確定する版の全件(run 52188602902・2026-12-28)は、Intelが全体2,604秒・自己検査197秒、Appleが全体1,803秒・自己検査89秒だった。
  - 上の表の回と比べて、Intelは206秒短く、Appleは183秒長い。
  - 上の群ごとの表と、下の計算値は、run 52163656135の値のままである。CIの上限の計算も、最も遅いIntelの`thin`のままである。
- 遅い理由は、プログラムの起動の数である。1件で約540回起動する(Linuxで`E-before-take-content`の1件を`strace`で数えると559回だった。旧版とRustの両方と、件の準備を含む)。Intel Macで、起動1回の平均は`git`が13.4ミリ秒、`grep`が7.5ミリ秒、`bash`が12.5ミリ秒だった(run 52145169357)。

分けたときの時間は、上の値を足した計算値である。分けた形でのMacの実測ではない。

| ジョブ | 足した物 | Intel | Apple |
|---|---|---|---|
| `thin` | 自己検査・A・B・C・E・J | 約1,520秒 | 約890秒 |
| `universal` | A・B・D・F・G・H・I・J | 約1,450秒 | 約790秒 |

CIの上限は、最も遅いIntel Macの`thin`から決めた。約1,520秒の1.5倍は38分で、内側の40分に収まる。

| 上限 | 値 | 置き場 |
|---|---|---|
| 比較器の内側 | 40分 | `check_review_guard.py`の`INNER_TIMEOUT` |
| 比較器の外側 | 42分 | `build.py`の`R4V_TIMEOUT` |
| 準備 | 15分 | `check_workflow.py`の`R4V_PREPARATION_MINUTES` |
| ジョブ`r4v`・`r4v-universal` | 60分ずつ | `native.yml`・`check_workflow.py`の`R4V_TIMEOUTS` |

- 準備は、Intel Macの実測で、取得から単体検査まで約3.6分だった(道具の組み立ての約25分を除く。CIでは`mac-tools`のジョブが組み立てる)。
- 内側を外側より2分短くした。途中経過を出してから終わらせるためである。
- 外側の42分に準備の15分を足すと57分で、ジョブの上限に収まる。
- `native.yml`のジョブの定義は44個、機種ごとに数えた実行は130個になった(2026-12-28に数えた)。増えたのは、`r4v`の定義1個・実行4件と、`r4v-universal`の定義1個・実行2件である。必須のジョブの一覧(`REQUIRED_NATIVE_JOBS`)は43個である。R4V-3で行を増やした後の数は[R4V-3の時間](#r4v-3の時間)にある。

### R4V-2の比較

#591の`verify`・`attest`・`finalize`・`pr-evidence`は、製品CLIへ未登録・未配布の開発用実装である。
[契約と認めた差](design.md#review-guardのverifyattestfinalizepr-evidencer4v-2)、[APIと入口](../native/README.md#review-guardのverifyattestfinalizepr-evidencer4v-2)を参照する。
比較器・必要な環境・コマンド・合格の条件は、[R4V-1の比較](#r4v-1の比較)と同じである。1回の起動で、R4V-1〜3の場面を全部流す。
Intel Macの2本は合格した(2026-12-28)。Appleは、#592の版でまとめて流し、R4V-2の場面の不一致は0件だった(2026-12-30。[時間と、PRを開く条件](#r4v-2の時間))。

流し方の違いは次のとおり。
- 群Eの`seal`の後の場面と、`check_current`へ渡す記録の場面は、本物の`verify`で流す。R4V-1の時点では、検査専用の口で流していた。
- `attest`を流す場面は、現地時刻が正午ごろになる`TZ`を、準備で1回だけ計算して使う。旧版とRustの間に日付が変わる揺れを避けるためである。
- 壊れた時刻帯・入れ子の深さ・閉じた標準出力の場面は、旧版を差し込みの包みなしで起動する。包みが、時刻帯を先に読み、呼出しの段も増やすためである。
- 略称がUTF-8でない時刻帯のファイルは、機種で旧版の動きが違う。Linuxの旧版は止まり、Macの旧版は止まらずに進む。
  - `I-broken-zone-not-utf8-*`(8件)は、止まることを比べる。時差は0で、Linuxだけで流す。
  - それだけではMacの確かめが減るので、`I-odd-zone-*`の8件を足した。両版が同じに進むことを比べる。
  - 足した8件の略称は、MacではUTF-8でない物、LinuxではUTF-8の日本語である。時差は0以外にした。0だと、ファイルが読まれずにUTCになった時と見分けられないためである。
  - 足した8件では、時差がファイルのとおりに読まれたことを、件ごとに旧版と同じPythonで確かめる。Intel Macでは、略称は`__`と読まれた。
  - `I-odd-zone-run-checks`は、R4V-2の時点では、Rustの側を境界の印(終了99)で照らした。R4V-3が本体を移したので、今はほかの7件と同じく、旧版とふつうに比べる。
- 比較器は、場面を並べるときに条件の一覧`r4v2_lines.json`を確かめる。旧版の行・固定の期待・変異の名前のどれかと合わなければ、流す前に止まる。`--write-expected`の回だけは確かめない。

#### R4V-2の件数

件数は、2026-12-28に`EXPECTED_COUNTS`から数えた。合計は、3つのファイルを足した、R4V-2の時点の全件である。今の全件は[R4V-3の件数](#r4v-3の件数)にある。

| 群 | R4V-2で流す中身 | R4V-2 Linux | R4V-2 Mac | 合計 Linux | 合計 Mac |
|---|---|---|---|---|---|
| A | なし | 0件 | 0件 | 3,388件 | 3,388件 |
| B | 事前検査の拒否(8件)・`SIGCHLD`を無視した起動 | 16件 | 12件 | 105件 | 99件 |
| C | `attest`から`pr-evidence`までの正常な流れ | 14件 | 14件 | 81件 | 81件 |
| D | 止める所と、機密のパスの確かめ | 74件 | 74件 | 242件 | 242件 |
| E | 変化の検出 | 218件 | 218件 | 545件 | 545件 |
| F | 記録・根拠・受領書・返答の改竄と、本文の変換の入力 | 457件 | 457件 | 937件 | 937件 |
| G | 出力先の安全 | 22件 | 22件 | 103件 | 103件 |
| H | 旧版とRustを1工程ずつ交互にした流れ | 6件 | 6件 | 29件 | 29件 |
| I | `SIGINT`・標準出力・日付・壊れた時刻帯・ふつうでない略称の時刻帯 | 78件 | 66件 | 221件 | 203件 |
| J | 受領書の見本 | 3件 | 3件 | 6件 | 6件 |
| 合計 | | 888件 | 872件 | 5,657件 | 5,633件 |

Macの2つのジョブの分け方は、R4V-2の時点では[R4V-1と同じ](#r4v-1のmacの比較の分け方)だった。`--part`ごとの件数は次のとおり。

| `--part` | R4V-2 Linux | R4V-2 Mac | 合計 Linux | 合計 Mac |
|---|---|---|---|---|
| `thin` | 251件 | 247件 | 4,125件 | 4,119件 |
| `universal` | 656件 | 640件 | 5,031件 | 5,007件 |
| 両方で流す件 | 19件 | 15件 | 3,499件 | 3,493件 |

- 群Eの内訳は、`seal`の後が75件、`verify`の指定の違いが8件、`stage`が41件、`commit`が33件、遷移のある段階が31件、ステージかcommitの後の`pre-stage`が2件、取得の途中と比べた後の変化が28件である。
- 群Fの内訳は、`check_current`へ渡す記録が228件、本文の変換の入力が32件、入れ子の深さの境目の前後が46件(`attest`が40件・`seal`が6件)、根拠・受領書・返答などの改竄と型の違いが151件である。
- 群Iの内訳は、`SIGINT`が37件、壊れた時刻帯が17件(Macでは9件)、標準出力が12件(Macでは8件)、ふつうでない略称の時刻帯が8件、日付が4件である。
- Macで流さないのは、R4V-2では16件である。`B-sigchld-git-fails-*`の4件、`I-stdout-full-*`(`/dev/full`)の4件、`I-broken-zone-not-utf8-*`の8件で、理由は各場面の`linux_only`にある。
- 固定の期待は、`r4v1.json`が1,423件、`r4v2.json`が888件、`r4v3.json`が4件で、合わせて2,315件だった(R4V-2の時点)。群Aの残り3,342件は、まとめて流す引数である。
- 呼出履歴を認める件(`tracebacks.json`)は、R4V-2の時点で155件で、R4V-1が75件、R4V-2が80件である。
- 条件の一覧`r4v2_lines.json`には、次の全部に、1件以上の場面と変異がある。到達できない条件は無い。
  - 止まる行(`raise GuardError`)が23行・48条件。
  - 機密のパスの確かめ(`public_path`)の呼び出しが4か所。
  - 不一致を返す所が9か所・20条件。

R4V自身の単体テストは、R4V-2の時点で`review_guard_contract`の63件である(Linux・2026-12-28)。Macでは、環境の`TZ`を渡して時刻帯を変える4件を組まないので、59件になる(コードから数えた値)。

#### R4V-2の変異

- 一覧は`review_guard_fixtures/mutations/r4v2.json`の87件である。流すコマンドは[R4V-1の変異](#r4v-1の変異)と同じで、R4V-1の165件と合わせて252件である。今は[R4V-3の52件](#r4v-3の変異)も流れる。

| 種類 | 件数 |
|---|---|
| 止まる行の条件を外す(`cond-*`) | 47件 |
| 不一致を返す条件を外す(`miss-*`) | 18件 |
| 機密のパスの確かめを外す(`secret-*`) | 4件 |
| 根拠を使い回す・根拠を読まない・親を1つ目だけ見る・権限を見ない・真偽値を通す・壊れた時刻帯で進む(`named-*`) | 7件 |
| 保留の理由の形・行の分け方・囲み・日付・機密のパスのindexの値の見方をゆるめる(`form-*`) | 9件 |
| 入れ子の深さの境目を1段ずらす(`depth-*`) | 2件 |

- R4V-2の時点の合格は、終了コードが0で、最後の行が`R4V 変異: 合格: 252 件・生き残りか数えない物 0 件・<秒> 秒`のときである。
- 全件を流した結果は、生き残り0件・1,027秒だった(2026-12-28・Linux x86_64の作業機)。
- 移した`check-binding-type`は、確定の回では、狙いの場面`F-check-type-review_binding_sha256-null`で見つかった。前の2回は`F-check-type-review_binding_sha256-number`だった。どちらも狙いの場面で、先に見つかる方は流す回で変わる。どの回も、旧版は終了2、Rustは終了0だった。

#### R4V-2の時間

Linuxの値は、2026-12-28に、Linux x86_64の作業機で、デバッグ版の実行ファイルを4並列で流した実測である。

| 流した物 | 件数 | 時間と結果 |
|---|---|---|
| Linuxの比較の全件(自己検査を含む) | 5,657件 | 298.9秒(引数まで45.7秒)・不一致0件・`R4V: 合格`・終了0 |
| Linuxの変異の全件 | 252件 | 1,027秒・生き残り0件 |
| 土台の直しだけを入れた版の、R4V-1の場面の比較(Linux) | 5,088件 | 213.0秒・`R4V: 合格` |
| ↳ 同じ版の、R4V-1の変異(Linux) | 165件 | 614秒・生き残り0件 |
| Intel Macの`--part thin` | 4,119件 | 1,527秒・`R4V: 合格(thin の分だけ。残り 1514 件は universal のジョブ)`・終了0(run 52271801115) |
| ↳ 流した実行ファイルのsha256 | | `3789a23ccfad89f7a82b8f48f6052b89600c58ecda0d9681a972984e25c370b8` |
| Intel Macの`--part universal` | 5,007件 | 2,049秒・`R4V: 合格(universal の分だけ。残り 626 件は thin のジョブ)`・終了0(run 52286097746) |
| ↳ 流した実行ファイルのsha256 | | `thin`と同じ値 |
| Apple Siliconの、`--part`なしの全件 | 5,633件 | R4V-3の版の全件(6,292件)でまとめて流した。R4V-1とR4V-2の分は、R4V-3で場面を替えたので5,629件になり、不一致は0件だった(run 52660338925・2026-12-30) |
| Intel Macの`--part`なしの全件(#593を直した版・2026-12-29) | 5,633件 | 4,352秒・`R4V: 合格`・終了0(run 52479189867・確かめ用のcommit `2c064ff7`) |

- R4V-2のMacの確かめは、Intel Macの`thin`と`universal`の2本で終わりにする。Appleの全件は、R4V-2だけでは流さず、R4V-3(#592)の確定する版で1回流して代える(2026-12-28の管理担当の決定)。R4V-2とR4V-3をまとめたPRは、その合格まで開かない。
- 代え方の決まりは[全件の代え方](#r4v-1のmacの比較の分け方)にある。Intel Macの2本は、sha256が同じ実行ファイルで流した。
  - 確かめ用のcommitは、`thin`が`ed9dcc6b`、`universal`が`6b3a6926`で違う。`native/`の下の違いは、場面のファイル`r4v2_cases.py`と固定の期待`expected/r4v2.json`だけである。
  - commitが違うのは、代え方の条件の例外である(2026-12-28の管理担当の決定)。直したのは、`thin`で流さない群Iの場面と、その期待と件数だけである。Rustのソースと実行ファイルのsha256は同じなので、`thin`は流し直さない。
  - `thin`の未実施は`C-odd-names`の1件だけである(UTF-8でない名前を、OSが拒んだ)。
  - `thin`も`universal`も、内側の上限を5,400秒に延ばして流した。
- 1回目の`universal`(run 52271838809)は、`I-broken-zone-not-utf8-*`の8件の不一致で不合格だった。場面の期待がLinuxの動きだけだったためで、旧版とRustの差ではない。場面を直してから流し直した。
- 時差が48時間を越える9件は、Mac 2機種でも旧版と一致した(AppleはR4V-3の版で流した)。
- Intel Macの`universal`の2,049秒は、目安の2,000秒を越えた。分け方とCIの上限はR4V-2では変えていない。分け方は#592が5本に変えた([決定と理由](design.md#ciの分け方r4v-3))。
- CIの上限は変えていない。後に確定した単位が、合計で測り直して1回だけ変える([分担の表](design.md#r4v-2とr4v-3のファイルの分担))。

### R4V-3の比較

#592の`run-checks`は、製品CLIへ未登録・未配布の開発用実装である。
[契約と認めた差](design.md#review-guardのrun-checksr4v-3)、[APIと入口](../native/README.md#review-guardのrun-checksr4v-3)を参照する。
比較器・必要な環境・コマンド・合格の条件は、[R4V-1の比較](#r4v-1の比較)と同じである。
Macの確かめは、2機種とも済んだ(2026-12-30。[時間と流し方](#r4v-3の時間))。

流し方の違いは次のとおり。
- 起動の後に、両方の版で同じ関数(`Step.after`)を動かし、戻り値も比べる。見るのは、一時フォルダの置き場に残った物と、品質コマンドが番号を書いたプロセスの残りである。残ったプロセスへ信号は送らない。
- 一時フォルダの名前は、ふつうは固定する(`R4V_CONTRACT_TEMP_NAMES`)。乱数の名前のままの場面も流し、名前を伏せて比べる。
- 監督の子の入口は、旧`check-process.py`とRustの実行ファイルを、包みを通さずに直接起動して比べる。
- 比較器は、場面を並べるときに条件の一覧`r4v3_lines.json`を確かめる。旧版の行・固定の期待・変異の名前のどれかと合わなければ、流す前に止まる。`--write-expected`の回だけは確かめない。

#### R4V-3の件数

件数は、2027-01-01に`EXPECTED_COUNTS`から数え直した。合計は、R4V-1〜3の3つのファイルを足した、今の全件である。

| 群 | R4V-3で流す中身 | R4V-3 Linux | R4V-3 Mac | 合計 Linux | 合計 Mac |
|---|---|---|---|---|---|
| A | なし | 0件 | 0件 | 3,388件 | 3,388件 |
| B | 監督の子の入口・道具の無い配置・`SIGCHLD`を無視した起動・事前検査の拒否 | 50件 | 28件 | 156件 | 128件 |
| C | 正常な流れ・コピーする物の種類・段階と遷移・値を伏せる処理 | 107件 | 107件 | 188件 | 188件 |
| D | 止める所と、`git`の4種の失敗 | 56件 | 56件 | 308件 | 308件 |
| E | 変化の検出 | 142件 | 142件 | 687件 | 687件 |
| F | 記録と計画の改竄・計画の`name`と`argv`の値 | 104件 | 103件 | 1,041件 | 1,040件 |
| G | 出力先・書き込みの失敗・一時フォルダ・削除 | 90件 | 89件 | 193件 | 192件 |
| H | 旧版とRustを1工程ずつ交互にした流れ | 24件 | 24件 | 53件 | 53件 |
| I | 停止の信号・残ろうとする子・回収の失敗・実行ファイルの変化・標準の入出力・ふつうでない略称の時刻帯 | 124件 | 111件 | 345件 | 314件 |
| J | 受領書の見本を、Rustで作る | 3件 | 3件 | 6件 | 6件 |
| 合計 | | 700件 | 663件 | 6,365件 | 6,304件 |

`thin`と`universal`の種類ごとの件数は次のとおり。1種類の全部の本を合わせた数である。

| 種類 | R4V-3 Linux | R4V-3 Mac | 合計 Linux | 合計 Mac |
|---|---|---|---|---|
| `thin` | 302件 | 280件 | 4,425件 | 4,397件 |
| `universal` | 451件 | 414件 | 5,490件 | 5,429件 |
| 両方で流す件 | 53件 | 31件 | 3,550件 | 3,522件 |

Macの本ごとの件数は次のとおり([分け方](design.md#ciの分け方r4v-3))。R4V-1〜3の合計で、2027-01-01に比較器の関数で数え直した。

| 機種 | 本 | 場面 | まとめて流す引数 | 合計 |
|---|---|---|---|---|
| Intel | `thin-1` | 373件 | 1,253件 | 1,626件 |
| Intel | `thin-2` | 682件 | 2,089件 | 2,771件 |
| Intel | `universal-1` | 704件 | 1,129件 | 1,833件 |
| Intel | `universal-2` | 695件 | 1,127件 | 1,822件 |
| Intel | `universal-3` | 688件 | 1,086件 | 1,774件 |
| Apple | `thin` | 1,055件 | 3,342件 | 4,397件 |
| Apple | `universal` | 2,087件 | 3,342件 | 5,429件 |

- 比較器は、流すCPUの本ごとの件数を、`R4V: 本ごとの件数(`で始まる1行に出す。偏りに気づくための行で、合否には使わない。

- 群Bの内訳は、監督の子の入口が36件、道具の無い配置が6件、`SIGCHLD`を無視した起動が6件、事前検査の拒否が2件である。
- 群Cの内訳は、値を伏せる処理が44件、遷移が21件、`stage`と`commit`が10件、本文の置き場と段階の種類が8件、ほかが24件である。
  - Macの`C-child-state`だけは、伏せ字の差を固定して比べる。理由と形は[設計](design.md#旧版より少なく伏せる差r4v-3)にある。
- 群Eの内訳は、流す前が36件、流す間が28件、コピーの途中が18件、`stage`が18件、`commit`が15件、遷移が8件、ほかの時点が19件である。
- 群Fの内訳は、記録が41件、計画のファイルが40件、`argv`の値が16件、`name`の値が7件である。
- 群Gの内訳は、一時フォルダが24件、削除が22件、出力先が21件、先に在るファイルが12件、書き込みの失敗が10件、ファイルの大きさの上限が1件である。
- 群Iの内訳は、差し込みで送る`SIGINT`と`SIGTERM`が26件ずつ、実行ファイルの変化が17件、コマンドと`git`の途中の信号などが16件、回収の失敗が12件、事前検査の途中の`SIGINT`の待ちが1件、ふつうでない略称の時刻帯が1件、ほかが25件である。
  - 8件は、最後の待ちの間のエラー出力を比べない。[一覧と理由](design.md#待ちの間のエラー出力を比べない場面r4v-3)は設計にある。
  - 時刻帯の1件は`I-odd-zone-monitor`である。ふつうでない略称の時刻帯で、`run-checks`が監督の子まで動いて成功することを、LinuxとMacの両方で比べる。
- 値を伏せる部品は、決まった種の乱数で作った12,000組を旧版の関数に渡し、結果のsha256を`r4v3_mask.json`に固定した。Rustの単体テストが同じ入力を作って照らす。`C-mask-parts`は、固定の値が旧版と同じことを毎回見る。
- 固定の期待は、`r4v1.json`が1,435件、`r4v2.json`が888件、`r4v3.json`が700件で、合わせて3,023件である。群Aの残り3,342件は、まとめて流す引数である。
- 呼出履歴を認める件(`tracebacks.json`)は179件で、R4V-1が75件、R4V-2が80件、R4V-3が24件である。
- 比較器自身の検査は65件である。R4V-3で10件、4本目の束で2件、#623で1件、#629で3件を足した。
  - 1件は、`run-checks`を`SIGINT`で切ったとき、Rustのエラー出力が決まった2行だけでなければ不合格にする。
  - もう1件は、次の2つの場面で認める名前の範囲を確かめる。
- 比較の置き場の名前(`r4v-`の後の8文字)は、数字だけの乱数で作る(#629)。旧版は、作業場所の絶対パスも除外の式に当てる。英字を含む乱数では、`C-patterns`の式`a{2,}`に約0.5%の割合で当たり、旧版が止まっていた。
  - 置き場の親(`TMPDIR`)のパスに`aa`があると、今も`C-patterns`は毎回不合格になる。自己検査を流す回では、自己検査が先に不合格になる。
- 前の起動が記録を作らず、次の起動を組めないときは、どちらの版か・終了値・標準出力・標準エラーを、不一致の行に出す。
- `G-remove-read-only-copy`と`G-remove-diagnostics-read-only`は、書けないフォルダを消して止まる場面である。エラーの文に出る名前は、ファイルシステムの並び順で変わる。
  - 固定の期待は、そのフォルダの直下に残った名前のどれかなら合格とする。名前の一覧は、旧版を流した後のフォルダから取る。文の形・終了値・残った物は固定のままである。
  - 旧版とRustの文は、ほかの場面と同じに1文字ずつ比べる。
- `C-writes-in-the-copy`の品質コマンドがコピーの中で行うcommitには、裏の手入れを止める指定を付けた(#600と同じ指定)。コピーを消すのと重なるのを防ぐためである。
- Rustの単体テストと比較には、開けるファイルの数の上限(`ulimit -Sn`)が1,048,576の環境を使う。`systemd-run --user`は1,024で始まるので、`-p LimitNOFILE=1048576`を付ける。深いフォルダを消すテストは約990個を同時に開くので、1,024では並んで動くほかのテストが落ちる(2026-12-29に6件)。

Macで流さないのは、R4V-3では37件である。理由は各場面の`linux_only`にある。

| 件 | 件数 | 理由 |
|---|---|---|
| `B-monitor-linux-*`の15件・`B-monitor-argument-with-command`・`B-layout-no-loop-supervisor` | 17件 | Linuxだけの監督の方式を使う |
| `I-recovery-record-*`の10件・`G-remove-diagnostics-are-gone` | 11件 | Macの監督の方式には、回収の記録のファイルが無い |
| `B-sigchld-*`のうち、`B-sigchld-command-not-started`のほか | 5件 | Macの旧版は子の失敗を見落とさないので、差が無い |
| `I-stdout-full-*`の2件・`I-stderr-full-failed` | 3件 | `/dev/full`が無い |
| `F-argv-too-long` | 1件 | 1つの引数の長さの上限が、MacのOSで違う |

- Linuxで流さない場面は無い。Macで`SIGCHLD`を無視した失敗の1件は、比較の場面に入れず、実機で別に測る([設計](design.md#決定の当て方と認めた差r4v-3))。
- Macで未実施にできるのは、UTF-8でない名前を作る`C-copy-odd-names`の1件だけである。認める条件はR4V-1の`C-odd-names`と同じである。

条件の一覧`r4v3_lines.json`:
- 旧版の1067〜1299行で止まる所(`raise GuardError`)は9行・26条件ある。23条件に、1件以上の場面と変異がある。
- 残りの3条件には到達できない。どれも、前の行が先に止める。
  - 整数でない`--timeout`。引数の解析が先に止める。
  - 信号の後の`ValueError`。起こすには記録が壊れている必要があり、1回目の比べが先に止める。
  - 監督を起動した後の、その他の誤り。監督の部品が、全部を回収の失敗に替える。

R4V自身の単体テストは、`review_guard_contract`の82件である(Linux・2026-12-28)。R4V-3で19件増えた。`check_process`の2件も、この数に入る。Macでは4件を組まないので、78件になる(コードから数えた値)。

#### R4V-3の変異

- 一覧は`review_guard_fixtures/mutations/r4v3.json`の52件である。流すコマンドは[R4V-1の変異](#r4v-1の変異)と同じで、R4V-1の166件・R4V-2の87件と合わせて305件を流す。

| 種類 | 件数 |
|---|---|
| 止まる行の条件を外す(`cond-*`) | 21件 |
| 値を伏せる処理をゆるめる(`mask-*`) | 10件 |
| 時間切れ・起動の失敗・失敗したコマンド・`git`の失敗を見落とす、信号の後に受領書を書く、信号の番号を早く読む、時間切れの後も続ける | 7件 |
| 回収か信号の後にフォルダを消す・場所を文に出さない・リンクをたどって消す・誤りの後も消し続ける・フォルダの権限を広げる | 6件 |
| 実行ファイルの確かめを、前だけか後だけにする | 2件 |
| 計画を照らさない・対象の外をコピーする・`GIT_`の変数を残す | 3件 |
| 監督の子の入口を、前方の一致で見分ける | 1件 |
| 事前検査の途中の`SIGINT`で、子を待たずに止める・子を止めずに終わる | 2件 |

- 合格は、終了コードが0で、最後の行が`R4V 変異: 合格: 305 件・生き残りか数えない物 0 件・<秒> 秒`のときである。
  - `--only`で組に分けて流すと、合格の回でも、最後の行は`部分実行(合格に数えない)`、終了コードは2になる。そのときは、全部の組で生き残りか数えない物が0件で、一覧の名前が組の記録に全部あることを確かめる。
- 2026-12-30に、Linux x86_64の作業機で、303件を`--only`で4組に分けて全部流した。生き残りか数えない物は0件だった。
  - 303件の名前が4つの記録に全部あることを、一覧と照らして確かめた。
  - `--only`は名前の先頭の一致で選ぶので、9件は2つの組で流れた(延べ312件)。
  - その後に、最後のレビューで`sigint-without-a-kill`の1件を足し、場面`I-sigint-precheck-wait`を強めた。この場面が見つける2件だけを流し、どちらも見つかった。

#### R4V-3の時間

Linuxの比較と変異の値は、2026-12-30の、場面が全部そろった版の結果である。その後に、Appleだけの比べ方と自己検査1件を直した。Linuxでは使わない比べ方なので、自己検査だけを流し直した(2026-12-30の管理担当の決定)。最後のレビューで場面`I-sigint-precheck-wait`を強めた後は、Linuxの群I(345件・不一致0件・54秒)と、自己検査(59件・合格)と、この場面が見つける変異2件を流した。容器の全回帰テストの値は、R4V-2の確定した版を取り込む前の版(commit `ea415823`)の結果である。

| 流した物 | 件数 | 時間と結果 |
|---|---|---|
| Linuxの比較の全件(自己検査を含む) | 6,353件 | 499秒(自己検査58件の83秒を含む)。不一致0件・最後の行は`R4V: 合格`・終了コード0 |
| ↳ 直した後の自己検査だけ | 59件 | 130秒・合格(ほかの軽い検査と並べて流した) |
| Linuxの変異の全件(同じ版。後から足した1件を除く) | 303件 | 4組で414秒・431秒・450秒・488秒。生き残りか数えない物は0件 |
| Linuxの群ごとの時間 | | 下の表 |
| Intel Macの`thin-1`(自己検査を含む。時間をならす前の分け方) | 2,221件 | 1,783.4秒(自己検査55件の393.5秒を含む)・合格(run 52505769125) |
| ↳ 時間をならした後 | 1,626件 | 1,117秒・合格(PR #625のCI。run 52846096397。手順の全体) |
| Intel Macの`thin-2`(ならす前の分け方) | 2,174件 | 1,092.2秒・合格(run 52519336898) |
| ↳ 時間をならした後 | 2,769件 | 1,267秒・合格(同上) |
| Intel Macの`universal-1` | 1,827件 | 909秒・合格(run 52583684118) |
| Intel Macの`universal-2` | 1,819件 | 1,042秒・合格(run 52639861503) |
| Intel Macの`universal-3` | 1,771件 | 1,122秒・合格(run 52649215798) |
| Apple Siliconの、`--part`なしの全件([R4V-2の分](#r4v-2の時間)も兼ねる) | 6,292件 | 3,260秒(自己検査58件の148秒を含む)。不一致は`C-child-state`の1件(run 52660338925。下の説明) |
| ↳ 直した後の、群Cだけ | 188件 | 474秒・不一致0件(run 52675069488)。UTF-8でない名前の2件は、Macでは作れないので未実施 |
| ↳ 直した後の、自己検査だけ | 59件 | 133秒・合格(run 52678665767) |
| 強めた場面`I-sigint-precheck-wait`だけ(Mac 2機種) | 1件を10回ずつ | 2機種とも不一致0件(Intelはrun 52685129955、Appleはrun 52690862096) |
| `SIGCHLD`を無視した失敗の1件(Mac 2機種で、各版20回) | | 2機種とも、両版の20回が全部一致(Intelはrun 52505769125、Appleはrun 52657869801) |
| 容器の全回帰テスト(commit `ea415823`・`-j 12`・メモリの上限24 GB) | | 1,351秒・合格 |
| ↳ その前の回(`-j`なしで16個を同時。ほかの条件は同じ) | | 1,401秒・不合格1件 |

- Intel Macの5本は、sha256が同じ実行ファイル(`c28e21e98f48cffe8e7695c8b47fc761783243b60b5c32d57895073604251b4f`)で流した。
  - 本によって、比較器と場面の版が違う。違いは、群Iの場面・分け方・自己検査・変異の一覧・`C-child-state`の比べ方で、Rustの製品のコードは同じである。先に合格した本は、直した群Iの場面を含まないので流し直していない(2026-12-30の管理担当の決定)。
  - `universal-2`に入る`I-sigint-precheck-wait`は、その後に強めた。子を止めたことを見るまで待つようにしただけである。強めた形は、同じ実行ファイルで、この場面だけを流した。
  - `C-child-state`は、先に流した`thin`に入る。Intelの形は、生の出力の長さの照合を別に書き足しただけで、合否は変わらない。前の版も、長さを含む受領書の全バイトを比べていた。
  - `thin`の2本は、時間をならす前の分け方で流した。2本を合わせた`thin`の全件は、ならした後と同じである。
- Appleの全件の不一致1件は、`C-child-state`の比べ方がIntelの形だけだったためである([差の中身](design.md#旧版より少なく伏せる差r4v-3))。比較の側を直し、自己検査と群Cだけを流した(2026-12-30の管理担当の決定)。Rustの製品のコードは変えていない。
- 全回帰テストの不合格1件は、`loop-selftest`の`signals`の節である。30秒の待ちの間に、イテレーションが始まらなかった。
  - 原因は、機械の混雑と推測する。再現はしていない。詳しい記録は[#592のコメント](https://github.com/Yuki-Maeda-valour/workflow/issues/592#issuecomment-8148652447)にある。

Linuxの2つの全件の流し方(2026-12-30・x86_64の作業機):
- 比較(4並列)と変異(2並列の組を同時に2つ)を、並べて流した。

Linuxの比較の、群ごとの時間は次のとおり。各件の秒の和なので、4並列の全体の時間より長い。群Aは、まとめて流す引数を除く。

| 群 | 各件の秒の和 |
|---|---|
| A | 6.3秒 |
| B | 82.9秒 |
| C | 229.7秒 |
| D | 107.9秒 |
| E | 395.3秒 |
| F | 322.0秒 |
| G | 87.9秒 |
| H | 126.7秒 |
| I | 225.3秒 |
| J | 11.6秒 |

R4V-3の場面だけの時間(2026-12-28・Linux x86_64の作業機。群Eの場面を1件足す前の測定):
- 4並列で群ごとに流した時間の和は、`thin`に入る群が約77秒、`universal`に入る群が約119秒だった。
- 1件ずつ流し、かかった時間とCPUの時間を比べた。Macで流す659件(足す前の件数)の和は約1,050秒で、待つだけの時間は約17%だった。
  - 1秒を超えて待つのは22件で、合わせて約66秒である。長いのは、時点を決めない`SIGINT`・`git`の途中の`SIGINT`・時間切れの場面である。
  - 4並列なら約16秒なので、待ち時間を短くする直しはしない。

Intel Macの1本ごとの、流す前の見込み(推測。実測は上の表):

| 本 | 見込み |
|---|---|
| `thin-1` | 約1,640秒(自己検査の見込みの約250秒を含む) |
| `thin-2` | 約1,370秒 |
| `universal-1` | 約1,290秒 |
| `universal-2` | 約1,345秒 |
| `universal-3` | 約1,275秒 |

- もとにした値は、分け方を決めた時にあった、R4V-2のIntel Macの実測である(2026-12-28・4並列・CPUごとの実行ファイル)。
  - `thin`: 1,527秒・合格(run 52271801115)。
  - `universal`: 1,956秒・不合格(run 52271838809の2回目)。全件を流し終えたが、`I-broken-zone-not-utf8-*`の8件が不一致だった。時間は、この不合格の回の値である。
  - `universal`の確定の回は別にある。場面を直してから流し、2,049秒で合格した(run 52286097746。[R4V-2の時間](#r4v-2の時間))。見込みは、この値では計算し直していない。
- 自己検査の実測は、R4V-2の49件で172秒だった。約250秒は、R4V-3で54件に増えた分を見込んだ推測である。
- Appleの2本は、PR #625のCI(run 52846096397)で、`thin`が1,679秒(試行2)、`universal`が1,769秒だった。どちらも合格した回の、手順の全体の時間である。
- 1本が1,920秒を超えたら、管理担当へ質問する。分け方と上限の決定と理由は[設計](design.md#ciの分け方r4v-3)にある。

`native.yml`の、機種の行まで数えた実行は、130個から133個になった(2026-12-28に数えた)。そのうちIntel Macは、40個から43個になった。`r4v`が5個、`r4v-universal`が4個である。ジョブの定義は44個のままである。

### R4M-1の比較

#605の`integrate-guard`の土台と`check`・`exclude`・`worktree`と、機密指定の部品`secret_profiles`は、製品CLIへ未登録・未配布の開発用実装である。
[契約と認めた差](design.md#integrate-guardの土台とcheckexcludeworktreer4m-1)、[APIと入口](../native/README.md#integrate-guardの土台とcheckexcludeworktreer4m-1)を参照する。
比較は、旧`integrate-guard.py`・旧`secret-profiles.py`と、検査専用の入口`integrate_guard_contract`を、同じパスの同じ中身の使い捨てリポジトリで、順に動かして行う。通信はしない。
終了値・標準出力・標準エラー・index・作業ツリー・`.git`の参照・残った一時ファイルと、直接起動した`git`と`grep`の引数・環境・標準入力・順番を比べる。

必要な環境は次のとおり。どれかが欠けると、省かずに失敗する。

- 本家のCPython 3.10.11で、root以外の利用者であること。比較器は、自分を動かしたPythonで旧版を起動する。
- 同じPythonへのPyYAML 6.0.3。
- `git`・GNUの`grep`・`bash` 4.0以上・Cコンパイラ`cc`。Macでは、GNUの`grep`と`bash`を先に置いた`PATH`で流す。

```bash
export CARGO_TARGET_DIR="$(mktemp -d)"
(cd native && cargo test --locked -p dev-workflow-cli --example integrate_guard_contract -- \
  --skip environment_guard:: --skip diff_snapshot:: --skip host_check:: --skip publish_guard::)
(cd native && cargo build --locked -p dev-workflow-cli --example integrate_guard_contract)
<本家 CPython 3.10.11 の python3> -B native/ci/check_integrate_guard.py \
  --fixture "$CARGO_TARGET_DIR/debug/examples/integrate_guard_contract"
```

- 全件の合格は、最後の行が`R4M: 合格`で、終了コードが0のときだけである。
- `--part mac`は、Macの一覧だけを流す。合格の行は`R4M: 合格(Mac の一覧の <件数> 件だけ。残り <件数> 件は Linux で流す)`である。
- `--groups A,B`・`--only <名前の一部>`(`=<名前>`は完全一致)・`--legacy-pair`(旧版を2回流す)は、合格の判定をしない。不一致が無ければ終了2、不一致があるか0件なら終了1である。
- `--write-expected`は、旧版の固定の期待を作り直す。Linuxだけで動く。
- 内側の上限は40分である。手元では、環境変数`R4M_COMPARISON_TIMEOUT`(秒)で変えられる。
- `--skip`は、取り込んだ部品のテストを外す。外したテストは、それぞれの部品のexampleで流れる。残る単体テストは81件(R4M-1の時は63件)で、全部合格した(2026-12-29・Linux)。

#### R4M-1の件数

件数は`integrate_guard_fixtures/counts.json`に、機種ごとに固定した。違えば不合格になる。
この節と、後の「変異」「時間」「Mac」の節の件数は、R4M-1の時の値である。今の件数は [R4M-2の件数](#r4m-2の件数) にある。

| 群 | 中身 | Linux 全件 | Mac 全件 | `--part mac` |
|---|---|---|---|---|
| A | 6コマンドの引数・`--dir`・時間の環境変数・壊れた時刻帯 | 1,913件 | 1,905件 | 432件 |
| B | 境界の印・事前検査・実行物の変化・`SIGCHLD`・道具の無い配置 | 128件 | 128件 | 113件 |
| C | `check` | 148件 | 148件 | 31件 |
| D | `exclude` | 181件 | 181件 | 129件 |
| E | `worktree` | 234件 | 234件 | 210件 |
| F | 機密指定の部品と、旧`secret-profiles.py`の直接の比べ | 570件 | 560件 | 255件 |
| G | 読み取りの途中の変化 | 362件 | 362件 | 362件 |
| H | 止まる行 | 107件 | 107件 | 47件 |
| I | 標準の入出力・信号・`PYTHON*`・作業場所 | 218件 | 196件 | 196件 |
| J | 旧版とRustのJSONの相互の読み取り | 15件 | 15件 | 15件 |
| K | 深い入れ子のprofileの境目 | 506件 | 506件 | 86件 |
| 合計 | | 4,382件 | 4,342件 | 1,876件 |

- 群Aのうち1,664件は、まとめて流す引数である。固定の期待(`expected.json`)は2,212件ある。
- 群Kは、42の形を6つの入口で、旧版が読める最後の段と、読めない最初の段の2点ずつ比べる(504件)。残りの2件は、profileを読まない`check`と`worktree`である。段は`edges.json`に固定した。
- 止まる行の一覧`lines.json`は81行である。76行に場面があり、5行は到達できない理由を書いた。
- 呼出履歴を認める件(`tracebacks.json`)は123件である。
- 旧版だけが止まってよい件は10件、Rustだけが止まってよい件は35件である([認めた差](design.md#認めた差r4m-1))。#593の前は41件だった。
- 比較器自身の検査は36件で、比較の前に流れる。

#### R4M-1の変異

変異(わざと入れる不具合)は、作業ツリーのコピーで1つずつビルドして流す。CIでは流さない。

```bash
<本家 CPython 3.10.11 の python3> -B native/ci/check_integrate_guard_mutations.py \
  --fixture "$CARGO_TARGET_DIR/debug/examples/integrate_guard_contract"
```

- 一覧は`integrate_guard_fixtures/mutations/`の134件である。`integrate-guard.json`が93件、`secret-profiles.json`が41件である。
- 85件は、止まる行の確かめを外す。残りの49件は、リンクをたどる・機密のファイルを読む・上限を外す・実行物の確かめを外す・列の順を変える・子の環境を落とす・入れ子の深さを1段ずらす、などである。
- 変異を作れない6行は、理由を同じファイルの`no_line`に書いた。
- `--only <名前の先頭,…>`は絞って流す。`--check`は、ビルドせずに一覧の過不足だけを確かめる。どちらも合格に数えない(終了2)。
- 合格は、終了コードが0で、最後の行が`R4M 変異: 合格: <件数> 件・生き残りか数えない物 0 件・<秒> 秒`のときである。

#### YAMLの直しの確かめ(R4M-1)

[深い入れ子の1段の差の直し](design.md#yamlの深い入れ子の1段の差の直し605)を入れた版で、2026-12-29に次を流した。

| 流した物 | 結果 |
|---|---|
| S3Dの全体の比較(Ubuntu 24.04の容器・git 2.56.0) | 合格・955秒 |
| R4Sの比較 | 合格 |
| S2Lの比較(検査用の実行物と製品) | どちらも合格・約310秒ずつ |
| S2Lの自己検査・単体テスト・変異21件 | 合格 |
| 境目の広い測定1,888件(値の形118 × 入れ物8 × `secret_paths`の前後2通り) | 直す前は148件が違い、直した後は0件 |
| 値と入れ物を乱数で混ぜた、境目の比べ3,377件(467件と2,910件の2回) | 不一致0件 |
| `loop-state`の、直す前と後の比べ(52の形・640点) | 出力と終了値の違い0件 |
| `core`の単体テスト(原因ごとに5本) | 合格 |

広い測定と乱数の比べは手元だけで流した。繰り返し流す検査は、`core`の単体テストと群Kである。

#### R4M-1の時間とCIの上限

| 流した物 | 件数 | 時間と結果 |
|---|---|---|
| Linuxの比較の全件(自己検査36件を含む) | 4,382件 | 合格・212秒 |
| Linuxの変異の全件(Macの不一致で比較器と場面を直す前の版) | 134件 | 526秒 |
| Intel Macの`--part mac`(直す前の版・自己検査35件の92.8秒を含む) | 1,876件 | 不一致2件・1,034秒 |
| Apple Macの`--part mac`(直す前の版・自己検査35件の47.8秒を含む) | 1,876件 | 不一致7件・509秒 |
| Apple Macの`--part mac`(直した版・自己検査36件の56.2秒を含む) | 1,876件 | 合格・558秒 |
| Intel Macの`--part mac`(直した版・自己検査36件の106.4秒を含む) | 1,876件 | 不一致5件・1,185秒 |
| Apple Macの`--part mac`(確定した版・自己検査36件の44.0秒を含む) | 1,876件 | 合格・437秒 |
| Intel Macの`--part mac`(確定した版・自己検査36件の98.9秒を含む) | 1,876件 | 合格・970秒 |

- Macの行の1,876件は、一覧の件数である。合格した3回は、どれもうち7件が未実施で、流して合格したのは1,869件である。1,869件は、認めた差の38件を含む。
- 不一致で終わった3回の記録には、未実施の件数が無い。比較器は、不一致があると、未実施の一覧を出す前に止まる。

| 上限 | 値 | 置き場 |
|---|---|---|
| 比較器の内側 | 40分 | `check_integrate_guard.py`の`INNER_TIMEOUT` |
| 比較器の外側 | 42分 | `build.py`の`R4M_TIMEOUT` |
| 準備 | 15分 | `check_workflow.py`の`R4M_PREPARATION_MINUTES` |
| ジョブ`r4m`・`r4m-universal` | 60分ずつ | `native.yml`・`check_workflow.py`の`R4M_TIMEOUTS` |

- 上限はR4Vと同じ値にした。最も長かった比較は、Intel Macの1,185秒(約20分)である。内側の上限の40分は、その約2倍である。
- 目標は1本15分である。Intel Macは、最後の回も970秒(約16分)で、目標を約1分超えた。
- `native.yml`のジョブの定義は46個、機種ごとに数えた実行は136個になった(2026-12-29に数えた)。増えたのは、`r4m`の定義1個・実行4件と、`r4m-universal`の定義1個・実行2件である。必須のジョブの一覧(`REQUIRED_NATIVE_JOBS`)は45個である。
- #603のまとめ方を取り込んだ後は、Macの分を`mac-intel-tools-2`・`mac-intel-tools-3`・`mac-apple-tools-2`で流す。R4X-5(#568)とR4V-3(#592)も入れた後のジョブの定義は57個、機種ごとに数えた実行は107個、必須のジョブの一覧は53個である(2026-12-30に数えた)。まとめた形での時間は、PR #625のCIで測った([実測](#ciの時間の記録603))。

#### R4M-1のMac

Intel・Appleの2機種とも、`--part mac`の1,876件のうち1,869件が合格した(2026-12-29・run 52449033355・commit `d074f99d`)。1,869件は、[認めた差](design.md#認めた差r4m-1)の38件を含む。内訳は、旧版が拒否してRustが成功した10件と、旧版が成功してRustが拒否した28件である。不一致は0件である。残りの7件は、OSがファイルの名前を拒んだので未実施である。どちらの種類の差も、この38件のほかに0件である。CPUごとの実行ファイルで流した。

R4M-1の版では、次の3つがMacで未実施だった。後の2つのその後の結果は、[R4M-2の時間とMac](#r4m-2の時間とmac)にある。

- UTF-8でない名前の7件。`E-names-not-utf8`・`E-names-not-utf8-changed`・`E-names-not-utf8-secret`・`E-names-not-utf8-untracked`と、`J-worktree-{new-to-new,new-to-old,old-to-new}-odd-names`である。2機種とも、ファイルを作る所でerrno 92になった。Linuxでは比べている。
- Mac共通の実行ファイルでの比較(`r4m-universal`)。
- 全件(Macの一覧の外の2,466件を含む4,342件)の比較。

合格までの回は、次のとおり。

| 回 | commit | Intel | Apple |
|---|---|---|---|
| run 52411708663 | `142ed66d` | 不一致2件(`E-untracked-order`・`I-long-output-300-pipe-closed`) | — |
| run 52419648583の試行3 | `78e284a2` | — | 不一致7件(上の回の2件と、`B-child-precheck-*`の3件・`B-child-secret`・`B-child-ere`) |
| run 52431207470 | `c1434552` | 不一致5件(`B-child-*`の5件) | 合格 |
| run 52449033355 | `d074f99d` | 合格 | 合格 |

不一致の7件は、どれも旧版とRustの新しい差ではない。比較器と場面を、次のとおり直した。

| 直した所 | 理由と直し方 |
|---|---|
| 比較器の自己検査の、照らす欄 | 固定の期待と照らす欄は、Macでは終了値・型・行の3つだけである。自己検査が、Linuxと同じ6つを求めていた。機種ごとの欄に合わせた |
| `grep`の単体テスト | `-z`の`^`が、名前の中の改行の後にも当たるかは、`grep`の実装で違う。Macに元からある`grep`は当たる。旧版も同じ`grep`を呼ぶので差ではない。Macでは、この1つの名前の答えだけを決めない |
| `E-untracked-order` | `Z`と`z/1`は、名前の大小を区別しない置き場では同時に作れない。`Z`を`Y`に替えた |
| `I-long-output-300-pipe-closed` | 出力は6,356バイトである。標準出力の入れ物の大きさ(パイプの`st_blksize`)は、Linuxが4,096、Macが16,384である。入れ物に収まると終了120、収まらないと終了0になる。Macだけの期待(終了120)を足した |
| `B-child-*`の5件 | Macの旧Pythonが子の環境へ足す`__CF_USER_TEXT_ENCODING`の1行が、子の書いた控えに残っていた。2026-11-12 02:41の決定で外す。`git`と`grep`の記録では外していたが、控えには当てていなかった |

`B-child-*`の5件は、機種で控えの中身が違う。

- Apple: 旧版の控えにだけ、この1行がある。最後の回では、5件とも旧版から外して比べた。
- Intel: Rustの控えにも、同じ1行がある。最後の回では、5件とも外さずに、全バイトで比べた。
- Intelだけにある理由: 控えを書くGNUの`env`が、自分で足している。同じ回で、`env -i A=1`の形で道具だけを動かして確かめた。Intelの`env`だけが、この1行を出した。`/usr/bin/env`・`bash`・`/bin/bash`・`/bin/sh`と、AppleのGNUの`env`は出さなかった。
- 製品のRustのコードは、この変数を足さない。
- Rustだけにある・値か数か位置が違うときは、不合格にする。

`B-child-*`の控えから旧版の1行を外すのは、次を全部満たすときだけである。控えごとに決める。外したか、両方にあったかと、値は、`R4M: 子の控えの`で始まる行に出る。

- Macで流していて、比較器が渡した環境に、この変数が無い。
- 旧版の控えに、ちょうど1行ある。値は`0x<uidの大文字の16進>:0x…:0x…`の形である。
- Rustの同じ控えには無い。

Macだけの期待を持つ件は19件である。

- 次の18件は、Macで流す前に、旧版の結果を`guard_cases.py`に固定した。2機種とも、固定した期待と一致した。
  - `SIGCHLD`を無視した起動の12件(`B-sigchld-*`)。
  - 権限0の作業場所か、権限0の親の下からの起動の6件(`I-cwd-unreadable-*`・`I-cwd-parent-unreadable-*`)。
- 残りの1件は`I-long-output-300-pipe-closed`である。2機種とも、期待の終了120と一致した。
- Macの実測が期待と違えば、不合格になり、両版の実測が出る。実測に合わせて期待を書き直すだけにせず、理由を調べて直す。
- Macで流さない件は40件である。`/dev/full`が22件、消えた作業場所が7件、略称がUTF-8でない時刻帯が11件である。
- 上のUTF-8でない名前の7件は、OSが名前を拒んだときだけ「未実施」になってよい。Linuxでは1件も認めない。

### R4M-2の比較

#606の`merge`・`stage-resolved`・`commit`の比較である。比較器・必要な環境・流し方・合格の条件は、[R4M-1の比較](#r4m-1の比較)と同じである。違う所だけを書く。
[契約と認めた差](design.md#integrate-guardのmergestage-resolvedcommitr4m-2)、[APIと入口](../native/README.md#integrate-guardのmergestage-resolvedcommitr4m-2)を参照する。

- 使い捨てのリポジトリと、手元のbareのoriginで両版を流す。GitHubへは送らない。
- originのURLは、`remote get-url`だけに答える中継で、`github.com`の形に見せる。ほかの引数は、本物の`git`へ渡す。
- commitの時刻を固定し、作ったcommitの番号と参照の記録も一致させる。
- 残る状態は、参照・参照の記録・`MERGE_HEAD`などの`.git`の直下のファイル・残った`*.lock`・objectの番号・作業ツリーを比べる。indexは、項目・印・段と、拡張の名前で比べる。
- originの子が起動した`git`と`ssh`も、同じ列に入れて比べる。`ssh`は、決めた答えを返す偽物に替える。

途中で止める場面の作り方:

- 中継`guard_relay.c`が、決めた`git`の決めた回の前か後に、眠る・失敗の終了値を返す・信号を送る。決めた動作が無い起動では、本物の`git`へそのまま替わる。
- 狙いの時点に届いたことを、`MERGE_HEAD`の有無・ブランチの先頭・`git`の終了値で照らす。届いていなければ不合格になる。
- 記録用の包みの規則(子の失敗や出力の差し替え)も、狙いの回数に届かなければ不合格になる。
- 信号で本体が落ちる場面では、起動した`git`が全部終わってから、木を写す。
- `I-sigint-to-precheck-child-1`・`-2`は、事前検査が`git`を待つ間に、本体の直接の子だけへ`SIGINT`を送る。両版とも終了1で、作業場所の全部のファイルが起動の前と同じである。各50回くり返して、不一致は0件だった。
  - 送り先の子を`/proc`で選ぶので、Linuxだけで流す。
  - **この信号の仕組みそのものは、Macで確かめていない。** Macの自己検査が確かめるのは、Linuxの外でこの仕組みを使うと、比較器が起動の前に断ることだけである。
- `SIGINT`の試しをシェルの`&`で背景に流すと、`SIGINT`が無視の設定になり、結果が変わる。比較器は、最初に既定へ戻す。

#### R4M-2の件数

件数は、R4M-1の分と合わせて`counts.json`に固定した。下の表は、R4M-1の時から変わった群だけである。

| 群 | 中身 | Linux 全件 | Mac 全件 | `--part mac` |
|---|---|---|---|---|
| B | 事前検査・実行物の変化・`SIGCHLD`・道具の無い配置 | 196件 | 196件 | 116件 |
| G | 読み取りの途中の変化 | 635件 | 635件 | 388件 |
| H | 止まる行・決めた出力の読み取り | 315件 | 315件 | 55件 |
| I | 標準の入出力・信号・`PYTHON*`・作業場所 | 350件 | 317件 | 236件 |
| J | 旧版とRustのJSONの相互の読み取り | 33件 | 33件 | 17件 |
| L | `merge`の前提・origin・fetch | 307件 | 307件 | 21件 |
| M | `merge`の本体 | 214件 | 213件 | 26件 |
| N | 中断 | 113件 | 113件 | 7件 |
| O | `stage-resolved` | 248件 | 248件 | 10件 |
| P | `commit` | 375件 | 375件 | 9件 |
| 合計(変わらない群を含む) | | 6,338件 | 6,286件 | 2,028件 |

- 群L〜Pは新しい。ほかの群には、同じ種類の場面を3コマンドの分だけ足した。
- R4M-1の固定の期待で変わったのは、境界の印だった`A-net-*`の9件だけである。`B-boundary-*`の15件は、本当の動きの比べに置き換えたので無くなった。
- 旧版だけが止まってよい件は19件、Rustだけが止まってよい件は65件である。#593の前は77件だった。R4M-2で足した`SIGCHLD`の件には、両版とも止まるが結果が違う物が、ほかに7件ある([内訳](design.md#認めた差r4m-2))。
- 比較器自身の検査は46件で、比較の前に流れる。
- 単体テストは81件である(Linux)。`--skip`の並びに`publish_guard::`が増えた。

#### R4M-2の変異

- 変異は、R4M-1の分を含めて279件である(2027-01-01)。
- 全件を一度に流すほかに、`--shard <i>/<n>`で組に分けて流せる。組ごとに別のコピーと出力先を使うので、同時に流せる。どの組も合格に数えない(終了2)。全部の組が`生き残りか数えない物 0 件`で終われば、全件の合格と同じである。
- 足した変異の種類は、`check_integrate_guard_mutations.py`の`REQUIRED`に固定した。中断の範囲・終了3で中断しないこと・`SIGINT`の扱い・2回目の事前検査・commitの後の照合などである。

#### R4M-2の時間とMac

| 流した物 | 件数 | 時間と結果 |
|---|---|---|
| Linuxの比較の全件(自己検査46件を含む。変異の1組と同時に流した) | 6,289件 | 合格・501秒 |
| Linuxの変異の全件(3組に分けた) | 269件 | 合格・379/504/358秒 |
| 基準の版の容器(Ubuntu 24.04・bash 5.2.21・git 2.43.0)での、群Iの信号の場面 | 138件 | 不一致0件・約26秒(部分実行) |
| Intel Macの`--part mac`(自己検査46件の287秒を含む) | 2,020件 | 合格・1,440秒(job全体は約32分) |
| Apple Macの`--part mac`(自己検査46件の104秒を含む) | 2,020件 | 合格・667秒(job全体は約15分) |

- Macは、2機種とも`--part mac`の2,020件のうち2,007件(認めた差の41件を含む)が合格し、不一致は0件である(2026-12-30・Intelはrun 52560609630の試行2、Appleはrun 52623087058の試行3・commit `cf75882d`)。CPUごとの実行ファイルで流した。`cf75882d`は確かめ専用のcommitで、`f074e7d5`との差は`native.yml`だけである。
  - 認めた差の41件の内訳は、旧版が拒否してRustが成功した11件と、旧版が成功してRustが拒否した30件である。
  - 件数は、R4M-1の一覧の1,861件(境界の印の15件を除く)に159件を足した2,020件である。
- 残りの13件は、OSがUTF-8でない名前を拒んだ(errno 92)ので未実施である。
  - [R4M-1の7件](#r4m-1のmac)に、`L-base-not-utf8-exists`・`M-collision-not-utf8`・`M-conflict-not-utf8`・`M-shape-not-utf8`・`O-solve-not-utf8`・`P-solve-not-utf8`の6件を足した物である。
  - 比較器は、この13件の外の未実施を不合格にする。Linuxでは未実施を1件も認めない。Linuxの全件の合格は、この13件を含む。
- `--part mac`の1回目のIntelの回(run 52510008807)は、比較の前に止まった。自己検査の1件が、Macで飛ばされたためである。その検査を、Macでは断ることを確かめる形に直した。
- 5本目の束の版では、Macの全件も2機種で流した(2026-12-31。CPUごとの実行ファイル)。
  - 6,237件のうち6,224件が合格し、不一致は0件である。6,237件は、Linuxの全件6,289件から、Linuxだけで流す52件を除いた数である。
  - 認めた差の75件を含む。内訳は、旧版が拒否してRustが成功した19件と、旧版が成功してRustが拒否した56件である。
  - 未実施は、上と同じ13件である。
  - Intelは3,955秒([run 52806619424](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/52806619424)の試行2・ソースは`01b02305`)、Appleは1,522秒([run 52836192267](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/52836192267)の試行2・ソースは`13cf56d6`)だった。2つのソースのtreeは同じである。
  - #593で直って、ふつうの比べへ戻した12件も、この全件に入る。
- Mac共通の実行ファイル(`r4m-universal`)は、PR #625のCIで、`--part mac`の2,020件を2機種で流した。2,007件が合格し、不一致は0件、未実施は同じ13件である。Mac共通の実行ファイルでの全件は未実施である。時間は、Intelが1,449秒、Appleが658秒だった([run 52846096397](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/52846096397))。
- 上限は、R4M-1と同じ値のままである。
- Macだけの期待を持つ件を18件足した。流す前に旧版の結果を見込みで固定した。2機種とも、18件すべてが見込みと一致した。
- Linuxだけで流す件は、R4M-1の40件に12件を足して52件である。`I-sigint-to-precheck-child-1`・`-2`もここに入る。
- Intel Macの時間の目標は、比較1回で20分までである。実測は24分(1,440秒)で、目標を4分超えた。組には分けていない。比較の上限は、内側が40分、外側が42分である。

### 共通の部品の変異(#615)

`native/ci/shared_mutations.py`は、[共通の部品](design.md#コマンドをまたいで使う共通の部品615)へ変異(わざと入れる不具合)を1つずつ当て、使うコマンドの側の全部が見つけることを確かめる。CIでは流さない。部品を変えたら、手元で流す。

```bash
python3 -B native/ci/shared_mutations.py --check
python3 -B native/ci/shared_mutations.py --python <本家 CPython 3.10.11 の絶対パス> [--only <種類か、idの頭>] [--shard <K>/<N>] [--target <ビルドの置き場の絶対パス>]
python3 -B native/ci/secret_union_cases.py --helper plugins/dev-workflow/skills/do-task/scripts/secret-profiles.py --check
```

| 種類 | 件数 | 確かめる側 |
|---|---|---|
| `listing`(フォルダの一覧) | 7 | S2E・R4K・R4V |
| `args`(引数の解析) | 7 | S2E・R4H・R4V・R4M |
| `secret`(機密指定の和集合) | 16 | 部品の単体テスト・S3D・R4K・R4M・R4D-4 |
| `spawn`(子の起動) | 18 | R4G・R4J・R4N・R4M・R4V |

- R4Pも、R4Nの包みを通して子を起動するが、変異の側には入れていない。`r4g/process.rs`か`publish_guard.rs`の子の起動を変えたら、[R4P-2の比較](#r4p-2の比較)も流す。
- 側ごとに、旧版との比較か、名前を選んだ単体テストで見つける。比較で起こせない側は、一覧の`exceptions`に理由と代わりの単体テストを書く。変えた所を通らない側は、`not_used`に理由を書く。
- 時間切れ・比較器の例外・Rustの異常終了・組めないこと・流れたテストが0件のことは、検出に数えない。
- `--check`は、一覧の形と字面だけを確かめる。問題が無くても終了値3で、合格に数えない。
- `--only`か`--shard`を付けた回は、全部を検出しても終了値3で、合格に数えない。不合格は終了値1である。
- `--python`のPythonには、PyYAML 6.0.3が要る。Linuxではpidfdも要る([作り方](#r4qの比較))。S3Dの側には、`PATH`に`git-lfs`も要る。ほかに要る物は、使う比較器と同じである。
- `secret_union_cases.py`は、機密指定の部品の固定の期待(`union_cases.json`)を旧版から作り直して比べる。旧版か場面を変えたら、`--check`を付けずに流して書き直す。

### 4 種類の CI と成果物

CI の定義は `.github/workflows/native.yml` にある。対象と同じ OS・CPU でビルドする。

#603 で、ジョブの形を変えた。正本は [CI の入口の説明](../native/ci/README.md#ciのジョブの分け方とまとめ方603) にある。
- `build` を、`build`(操作 `build-only`)・`quality`・`build-probe` の 3 つのジョブに分けた。
- Mac の検査を、21 のジョブにまとめた(#603 の時点では 15。R4X-5 で 2 つ、R4M〈#605〉で 3 つ、D3〈#626〉で 1 つ増えた)。この文書に「ジョブ `r4n` を 4 機種で流す」とあるとき、Mac の分は、まとめたジョブの手順として流れる。
- `distribution` は、検査のジョブを全部待つ。
- 配布しない PR では、Mac の比較を、変えた部品の分だけ流す(#630)。正本は [CI の入口の説明](../native/ci/README.md#配布しない-pr-で流す-mac-の比較630) にある。


| 機械 | `build.py --platform` の値 | Rust の対象名 | 最終ファイル |
|---|---|---|---|
| `ubuntu-24.04` | `linux-x86_64` | `x86_64-unknown-linux-musl` | `linux-x86_64/dev-workflow` |
| `ubuntu-24.04-arm` | `linux-arm64` | `aarch64-unknown-linux-musl` | `linux-arm64/dev-workflow` |
| `macos-15-intel` | `macos-x86_64` | `x86_64-apple-darwin` | `macos-universal/dev-workflow` に結合 |
| `macos-15` | `macos-arm64` | `aarch64-apple-darwin` | 同上 |

- 最初の `policy` は、CI の定義と補助のテストを流す。`quality` は表の 4 種類すべてで書式・clippy・Rust テストを必須にする。
- `prepare --platform <表の値>` は Rust `1.99.1`・`rustfmt`・`clippy`・対象の標準ライブラリと、同じPythonへの`requirements-dev.txt`の依存を入れる。`build --platform <表の値>`(手元用。CI は `build-only`・`quality`・`build-probe` に分けて流す)はR4Sの専用比較を含む必須検査、2 回のビルド、今回作った製品用実行ファイルの `check_probe.py` と `check_resolve_task_dir.py` による検査、検査専用の `r4b_contract` と `r4r_contract` の比較を行う。品質検査では、R4Rのexampleの単体検査と対応表の照合も行う。S2Lでは、品質検査で `check_loop_state_units.py` と `check_loop_state_mutations.py` を流し、各回の `loop_state_fixture` を `check_loop_state.py` と `test_loop_state.py` で比べる。
- R4A残り5本(#471)から、品質検査では、exampleの単体検査2本(`-p dev-workflow-cli --example r4a_rest_contract`・`-p dev-workflow-platform --example r4a_rest_platform`)も行う。
- 上限は、`build`が20分・`quality`が65分・`build-probe`が90分・`verify-universal`が60分である(#603)。#603の前は、3つを1つにした`build`が120分だった(S2L #468の前は`build`が60分・`verify-universal`が30分)。下は、分ける前の`build`の記録である。比較ごとの期限や時間切れの失敗扱いは変えない。
  - 2026-11-11のMac Intelの[実行記録](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/42903337858/job/130134906190)では、R4Bの1回目は自己検査0.738秒・旧版46件50.638秒・追加23件787.250秒で成功した。合計838.626秒である。
  - `build`は品質検査と2回のビルドに加え、製品用とR4B用を各2回比較する。従来の40分では2回目の追加比較中に工程全体が打ち切られたため、60分に延ばす。
  - `verify-universal`は署名検査の後、製品用のprobe・保存先比較とR4B比較を各1回行う。R4Bだけで約14分の実測があり、従来の15分では残りの比較や準備の余裕がないため30分に延ばす。新上限でのMacの完走は、run 43085911008とrun 43085900763で確かめた(時間は下のR4Rの行)。
  - R4Rの比較は、`build` では各回、`verify-universal` では1回加わる。手元のLinux x86_64では1回約100秒だった。上限は変えていない。
    - Macの `build` は、run 43085911008で60分の上限の中で終わった(x86_64が44分46秒、arm64が28分35秒)。
    - R4Rの比較だけの時間は、Mac arm64で1回あたり約69秒だった(`check_r4r.py --fixture` の起動から `R4R: 合格` まで。2回とも)。Mac x86_64の比較だけの時間は未確認である。
    - `verify-universal` は、PR用のrun 43085911008で、Mac arm64が13分9秒、Mac x86_64が17分8秒で成功した(上限30分)。
    - 同じcommitのpush用のrun 43085900763では、Mac x86_64の `verify-universal` が26分39秒で成功した。上限まで残り約3分だった。
  - S2L(#468)は、`build`の各回の比較と`quality()`の単体・変異の検査、`verify-universal`の比較1回を足す。比較は手元のLinux x86_64でも1回176〜235秒かかる。
    - R4Rのpush用のrun 43085900763では、Mac Intelの`build`が48.2分(上限60分)、`verify-universal`が26.6分(上限30分)を使っていた。S2Lを足すと上限を超えるおそれが高いため、`build`を120分、`verify-universal`を60分に延ばす。
    - 新しい上限でのMacの完走と所要時間は未確認であり、PRのCIで確かめる。
- 旧版との比較を行う `quality`・`build-probe`・`verify-universal` と、R4Gの `r4g`・`r4g-universal` の各工程は、checkout 直後の検査の後に `actions/setup-python` で Python 3.10.11 を用意する。製品の Python 3.10 以上という下限は変えない。
- 2 回のビルドは、同じソース・依存・道具・設定を使い、別々の空の出力先で行う。ビルドの形は `cargo build --release --locked -p dev-workflow-cli --bin dev-workflow --example r4b_contract --example r4r_contract --example loop_state_fixture --target <Rust の対象名>`。
  - S3I-A(#474)で、検査専用の `implement_guard_contract` も同じ2回のビルドに加わった(`--example implement_guard_contract`)。その比較は `build` と `verify-universal` では流さず、別のジョブ `implement-guard`(`build` の後・4機種)と `implement-guard-universal`(`combine` の後・Mac 2機種)で流す。上限はそれぞれ45分と20分である([S3I-Aの比較](#s3i-aの比較)・[CI入口の説明](../native/ci/README.md#s3i-aの必須比較と検査専用入口))。
  - R4G(#479)で、検査専用の `r4g_contract` も同じ2回のビルドに加わった(`--example r4g_contract`)。その比較は `build` と `verify-universal` では流さず、別のジョブ `r4g`(`build` の後・4機種)と `r4g-universal`(`combine` の後・Mac 2機種)で流す。上限はそれぞれ60分と30分である([R4Gの比較](#r4gの比較)・[CI入口の説明](../native/ci/README.md#r4gの必須比較と検査用実行物))。
- R4A(#471)から、同じビルドに `--example r4a_rest_contract` も足す(`build.py` の `EXAMPLES`)。
- R4A残り5本(#471)の専用比較は、`build`・`verify-universal` には入れず、必須の2ジョブで流す。
  - `r4a-rest`: `build` の後。4機種で、同じ機種の2回のビルドの `r4a_rest_contract` が同じことを `cmp` で確かめてから、1回目を比べる(#516)。上限は60分(2回の時の値のまま)。
  - `r4a-rest-universal`: `combine` の後。Mac 2機種で、署名後の同じ実行物を各CPUで比べる。上限は45分。
  - どちらも、`actions/setup-python` の3.10.11の後に `build.py prepare` を流す。
  - 上限は、比較1回の上限(900秒)×回数 + 自己検査の見込み(900秒)+ 準備と余裕で決めた(`r4a-rest` は2回の時の値。#516 で比較は1回になった)。
  - 自己検査は、絞り込み(`--case`)で短くなった。作業機の実測は、約1319秒(93件、絞り込みの前)から約42秒(105件)になった。
  - CIの実測は、次のとおりである(commit ab0b9ab、自己検査80件、絞り込みの前)。
    - 自己検査: Linux x86_64が1055.9秒、Linux arm64が1026.5秒、Mac x86_64が1286.1秒、Mac arm64が850.1秒。
    - 比較1回: Linux x86_64が約117秒、Linux arm64が約99秒、Mac x86_64が298.8秒、Mac arm64が140.2秒。
  - 絞り込み後の自己検査は、作業機の約42秒(commit e74acea の時点、105件)に、CIのMac x86_64の遅さ(同じ80件で作業機の約1.2倍: 1286秒と1077秒)をあてはめると、約50秒になる(見込み。未確認)。
  - 見込みの合計(Mac x86_64): `r4a-rest` は 298.8秒×2 + 約50秒 = 約650秒(約11分。比較2回の時の見込み。#516 の後は1回)、`r4a-rest-universal` は 298.8秒 + 約50秒 = 約350秒(約6分)になる。準備とダウンロードは含まない(Linuxでは約30秒、Mac x86_64では約74秒だった。commit ab0b9ab のジョブの始めから、`r4a-rest` の手順までの時間)。
  - 最悪の場合(比較が上限900秒を使い切る)でも、`r4a-rest` は 900秒×2 + 約50秒 = 約31分(上限60分。比較2回の時の見込み)、`r4a-rest-universal` は 900秒 + 約50秒 = 約16分(上限45分)である。どちらも上限の内で、余裕は大きい。
  - 上限(60分・45分)を下げるかは、絞り込み後のCIの実測が出てから決める。今は変えない。
  - R4A残り5本を足した後の`native.yml`は、ジョブの定義が17個、matrixを展開した実行が47件である(2026-11-24に数えた)。増えたのは、`r4a-rest`の定義1個・実行4件と、`r4a-rest-universal`の定義1個・実行2件である。
- Linux は Rust に付属する musl(実行時に必要な C の処理を提供する部品)を使い、共有ライブラリを要しない実行ファイルを作る。`musl-gcc` や C の追加依存は導入しない。
  - 実行前に ELF(Linux の実行ファイル形式)の CPU、動的ローダー指定の不在、共有ライブラリ依存の不在を検査する。2 回のバイト列は `cmp` で比べる。Mac も、CPU ごとの 2 回のバイト列を `cmp` で比べる(#516)。
- Mac の両方で `MACOSX_DEPLOYMENT_TARGET=11.0` を指定する。`combine` が 2 回分をそれぞれ `lipo` で結合し、`codesign --sign -` で簡易署名を付ける。
  - 識別子は `org.dev-workflow.native`、署名の時刻は `--timestamp=none` に固定する。署名を検査してから SHA256 を取り、署名後の 2 本を `cmp` で比べる。
  - `verify-universal` は、同じ最終ファイルを Intel と Apple Silicon の両方へ渡し、`check_probe.py` と `check_resolve_task_dir.py` を実行する。署名し直さない。R4BとR4Rの検査用実行物も同じ結合・署名・比較を通し、両CPUで専用比較を実行する。S2Lの `loop_state_fixture` も同じ結合・署名・比較を通し、両CPUで `check_loop_state.py` と `test_loop_state.py` を流す。
  - R4Gの検査用実行物 `r4g_contract` も同じ結合・署名・`cmp` を通す。両CPUでの比較は `verify-universal` ではなく `r4g-universal` で流す。
- R4Gの比較は `build` と `verify-universal` に入れず、必須ジョブ `r4g`(`build` の後・4 機種・上限60分)と `r4g-universal`(`combine` の後・Mac 2 機種・署名後・上限30分)で流す。`distribution` の `needs` にも加える。[R4Gの比較](#r4gの比較)と [native/ci/README.md](../native/ci/README.md#r4gの必須比較と検査用実行物) を参照する。
- `distribution` は、Linux 2 本と署名後の Mac 1 本に `SHA256SUMS`・`build-info.json` を加えた 5 ファイルを作る。`make_dist.py` が成果物の形式検査に通してから、`native-dist.tar` にまとめる。
- 転送は tar(複数のファイルを 1 つにまとめる形式)を使い、実行してよい印を保つ。Mac の両方で最終ファイルの起動が通るまで、配布用 tar は作らない。
- `check_workflow.py` は `.github/workflows/` の全 `*.yml`・`*.yaml` を検査する。定義は JSON と共通の YAML の書き方に限る。通常の YAML のブロック表記や、重複するキーは拒否する。
  - イベントは `pull_request`・`push`・`workflow_dispatch` の 3 つ。
    - push 用は main だけで流れる。作業ブランチへ送っても流れない。
    - pull_request 用は PR ごとに流れる。同じ PR に新しい SHA が来ると、古い SHA の流れを打ち切る(`concurrency`。同じ組の流れを 1 本に絞る設定)。
    - main の push 用と、手で起動した流れは、打ち切らない。
    - `check_workflow.py` は、`push` と `concurrency` を決めた 1 つの形だけ許す。どのワークフローも、この `concurrency` を必ず持つ(無いと拒む)。
      - `push` は `branches: ["main"]` だけ。
      - `concurrency` は `check_workflow.py` の `CONCURRENCY` と同じ字面だけ。組の名前は、ワークフローの名前・イベントの種類・PR の番号か run の番号。
    - 作業ブランチでは push 用の CI が流れない。PR の本文に書く CI の値は、PR の先頭の SHA の pull_request 用の run から取る。
    - 打ち切られた run の結果は `cancelled` になる。merge の条件には、PR の先頭の SHA の、打ち切られていない run の最新の attempt(やり直しの回)だけを数える。打ち切られた run は、SHA に関係なく数えない(同じ SHA のまま PR を閉じて開き直すと、先頭の SHA にも打ち切られた run が残る)。
    - 古い SHA の pull_request 用の run は、やり直し(re-run)しない。やり直すと同じ組に入り、動いている先頭の SHA の run を打ち切るため。やり直すのは、PR の先頭の SHA の run だけ。
    - ワークフローの名前を重ねない。組の名前に入るため、重なると同じ PR の 2 本が互いを打ち切る。`check_workflow.py` が拒む。
    - `name` は、書くなら空でない文字列だけ。
  - 権限は `contents: read` だけ。
  - 各処理はソース取得の直後にこの検査を流す。PR のソース SHA とリポジトリを明示し、`persist-credentials: false` を付ける。
  - 外部 Action は完全な commit SHA に固定する。キャッシュの Action・`pull_request_target`・秘密情報・書き込み権限は使わない。
  - ビルド設定は CI の定義に直接書かず、`native/ci/` のスクリプトに置く。採用した Action の確認記録は [native/ci/README.md](../native/ci/README.md#ワークフローの検査)にある。
- `r4d1` のジョブは、`build` の後に、4 機種で R4D-1 の旧版との比較だけを流す。
  - 上限は 30 分である。`build.py r4d1 --platform <表の値>` が、`quality()` と同じ環境で比較のコマンドを 1 回流す。
  - 比較のテストがちょうど 1 件合格したことを確かめる。0 件・飛ばし・別のテストの合格・時間切れは、合格にしない。
  - `distribution` は、このジョブの成功も待つ(#603)。必須であることは、`native-result` の成功を確かめてから merge する決まりでも担う(#630。前は全ジョブの成功)。
- `r4d3` のジョブ(R4D-3 #485)は、`r4d1` と同じ形で、`build` の後に 4 機種で R4D-3 の旧版との比較だけを流す。上限は 30 分である。`distribution` は、このジョブの成功も待つ(#603)。
  - `build.py r4d3` は、比較のテストがちょうど 1 件合格したことを確かめる。自己検査の行は比較器の標準エラーに出るので、`build.py` では確かめず、比較のテストが確かめる。
- `r4d2` のジョブは、`build` の後に、4 機種で R4D-2 の旧版との比較だけを流す([R4D-2 の比較](#r4d-2-の-json-と-reader-の比較))。
  - 上限は 30 分である。`build.py r4d2 --platform <表の値>` が、`quality()` と同じ環境で比較のコマンドを 1 回流し、比較のテストがちょうど 1 件合格したことを確かめる。
  - 比較のテストの実行物を 1 回作り、比較を 1 回だけ流す(配る実行物を 2 回作って比べるジョブではない。比較を 2 回流さない #516 の決まりと同じ)。`distribution` は、このジョブの成功も待つ(#603)。
- `r4d2b` のジョブ(R4D-2b #541)は、`build` の後に、4 機種で R4D-2b の旧版との比較だけを流す([R4D-2b の比較](#r4d-2b-の子の監督と送出の比較))。
  - 上限は 30 分である。`build.py r4d2b --platform <表の値>` が、`quality()` と同じ環境で比較のコマンドを 1 回流し、要約の行がちょうど 1 行で不一致 0 件なことを確かめる。`distribution` は、このジョブの成功も待つ(#603)。
- `r4d3b` のジョブ(R4D-3b #544)は、`build` の後に、4 機種で R4D-3b の旧版との比較だけを流す([R4D-3b の比較](#r4d-3b-の結び付けと専用の管理領域の比較))。
  - 上限は 30 分である([時間の記録](#r4d-3b-の結び付けと専用の管理領域の比較))。`build.py r4d3b --platform <表の値>` が、比較のコマンドを 1 回流し、要約の行がちょうど 1 行で不一致 0 件なことを確かめる。`distribution` は、このジョブの成功も待つ(#603)。
  - Mac では、先に bash と GNU の道具を用意し(arm64 は `brew install`、Intel は[`mac-tools` の成果物](#intel-mac-の比較の道具の準備569))、GNU の道具だけを足した `PATH` を使う。`git` の実体が変わらないことも確かめる。
- `r4d4` のジョブ(R4D-4 #486)は、`build` の後に、4 機種で R4D-4 の旧版との比較だけを流す([R4D-4 の比較](#r4d-4-の除外の計画の比較))。
  - 上限は 90 分である。Mac の道具の用意は `r4d3b` と同じ関数で行う(Intel は[`mac-tools` の成果物](#intel-mac-の比較の道具の準備569))。`build.py r4d4 --platform <表の値>` が、比較のコマンドを 1 回流し、要約の行がちょうど 1 行で不一致 0 件なことを確かめる。`distribution` は、このジョブの成功も待つ(#603)。
- `r4d5` のジョブ(R4D-5 #487)は、`build` の後に、4 機種で R4D-5 の旧版との比較だけを流す([R4D-5 の比較](#r4d-5-の観測と入口の比較))。
  - 上限は 90 分である。Mac の道具の用意は `r4d3b` と同じ関数で行う(Intel は[`mac-tools` の成果物](#intel-mac-の比較の道具の準備569))。Linux では、`strace` が無ければ入れ、1 回記録できることを始めに確かめる。
  - `build.py r4d5 --platform <表の値>` が、比較のコマンドを 1 回流し、要約の行がちょうど 1 行で不一致 0 件なことを確かめる。`distribution` は、このジョブの成功も待つ(#603)。
- CI は成果物までを作り、PR 作成や push はしない。段階 0b 以降も、配布への取り込みは人が行う。
- S2L(#468)の検査用実行物`loop_state_fixture`も、`build`・`reproduce`の2回のビルドに`--example loop_state_fixture`で含める。各回で`check_loop_state.py`と`test_loop_state.py`を流す。
  - `quality()`は、各OSで1回、`check_loop_state_units.py`と`check_loop_state_mutations.py`を流す。
  - `verify-universal`は、署名後の同じ`loop_state_fixture`を両CPUで比べる。`package`は配布用へ渡さない。
  - 手元の比較は1回176〜235秒だった。CIの上限の中で完走するかは未確認である。
- 新しいコマンドの比較は、`build` と `verify-universal` に入れず、コマンドごとの必須のジョブで流す(2026-11-12 12:59 の、Rust 移行の全体をまとめる担当(R4E の作業をまとめる担当とは別の、複数のコマンドの移行を通して利用者から判断を任された担当)の決定。R4E #482 の形)。`build` に足してよいのは、example のビルドと単体テストの分だけである。
  - #603 の後は、ビルドは `build`、単体テストは `quality` に入る。Mac の分は、まとめたジョブに操作として足す([ジョブを足す手順](../native/ci/README.md#ジョブを足す手順))。
  - 下の個数は、それぞれを足した時点の記録である。
  - R4E は `r4e`(`build` の後・4 機種・`build` の 2 本)と `r4e-universal`(`combine` の後・Mac 2 機種・署名後の 1 本)の 2 つを足した。上限はどちらも 30 分。`distribution` の `needs` の末尾に 2 つを足し、R4E の比較が落ちたら配布用 tar を作らない。
  - `check_workflow.py` は、`build.py` の `r4e`・`r4e-universal` のコマンドを許し、上限 30 分と、比較の前の Python 3.10.11 を求める。`native.yml` には、必須のジョブの集合(`REQUIRED_NATIVE_JOBS`)が欠けていないことも求める。ジョブを足す担当は、この集合の末尾に足す。
  - マージの条件(その時は、同じ SHA の `pull_request` の CI の全ジョブの成功。#630 からは `native-result` の成功)で数えた Native のジョブは、R4U・R4D-1・R4E の後は 23 個になる。内訳は `policy` 1・`build` 4・`combine` 1・`verify-universal` 2・`distribution` 1・`r4d1` 4・`r4u` 4・`r4e` 4・`r4e-universal` 2 である。
  - S3I-A(#474)の `implement-guard`(`build` の後・4 機種)と `implement-guard-universal`(`combine` の後・Mac 2 機種)を足した後は 29 個になる。内訳は、上の 23 個に `implement-guard` 4・`implement-guard-universal` 2 を足したものである。
  - S3I-A の取り込みの後は、`REQUIRED_NATIVE_JOBS` が 11 個になった(`policy`・`build`・`combine`・`verify-universal`・`distribution`・`r4u`・`r4d1`・`r4e`・`r4e-universal`・`implement-guard`・`implement-guard-universal`)。比較のジョブの一覧は `COMPARISON_JOBS` の 1 つにまとめ、`r4e`・`r4e-universal` の `needs`(`build`・`combine`)も確かめる。
  - R4J(#498)の `r4j`(`build` の後・4 機種・上限 30 分)を足し、main `7bc3631` を取り込んだ後は、`REQUIRED_NATIVE_JOBS` が 30 個になった。並びの最後の6つは `r4h-universal`・`r4j`・`d2`・`d2-universal`・`implement-agent`・`implement-agent-universal` である。そのときは `distribution` の `needs` に入れなかった(#603 で入れた)。
    - `r4j` を末尾でなく `d2` の直前に置いたのは、main の `D2ConnectionTests` が並びの最後の4つを `("d2", "d2-universal", "implement-agent", "implement-agent-universal")` と確かめるためである(`check_workflow.py` の注の「末尾へ足す」とは違う置き方)。
  - S3I-B(#475)の `implement-guard-take`(`build` の後・4 機種・上限 60 分)と `implement-guard-take-universal`(`combine` の後・Mac 2 機種・上限 20 分)を足し、main `7937d33` を取り込んだ後は、`REQUIRED_NATIVE_JOBS` とジョブの定義が 32 個、機種ごとに数えた実行が 93 個になる(2026-12-25 に `native.yml` を数えた)。`r4q`(#494)の入った main `6b0c936` を取り込んだ後は、33 個と 97 個になる(同じ日に数えた)。`REQUIRED_NATIVE_JOBS` では `s2e-universal` の直後に置き、`distribution` の `needs` では末尾に足した。
  - R4N(#546)の `r4n`(`build` の後・4 機種)と `r4n-universal`(`combine` の後・Mac 2 機種)を末尾に足した。`REQUIRED_NATIVE_JOBS` とジョブの定義は、main `7937d33` の上では 32 個だった。#475・#494・#541 の分も含めると 36 個で、機種ごとに数えた実行は 107 個である(どちらも 2026-12-25 に数えた)。上限はどちらも 110 分である。そのときは `distribution` の `needs` に入れなかった(#603 で入れた)。
  - R4L(#547)は `r4l`(`build` の後・4 機種・1 回目のビルドだけ・上限60分)と `r4l-universal`(`combine` の後・Mac 2 機種・署名後・上限55分)を足した。そのときは `distribution` の `needs` に入れなかった(#603 で入れた)([R4Lの比較](#r4lの比較))。
    - `REQUIRED_NATIVE_JOBS` とジョブの定義は、main `7937d33` の上では 32 個だった。#475・#494・#541・#546 の分も含めると 38 個で、機種ごとに数えた実行は 113 個である(2026-12-25 に数えた)。`r4l`・`r4l-universal` は、`r4j` と同じ理由で `d2` の直前に置いた。
  - S3I-C(#476)の `implement-guard-compare`(`build` の後・4 機種・上限 60 分)と `implement-guard-compare-universal`(`combine` の後・Mac 2 機種・上限 20 分)を、main `ad7b99b` に足した後は、ジョブの定義が36個、機種ごとに数えた実行が107個になる(2026-12-27 に `native.yml` を数えた)。`REQUIRED_NATIVE_JOBS` では `implement-guard-take-universal` の直後に置いた。
  - R4D-3b(#544)の `r4d3b` と S3I-C(#476)の2つを、#548・#549・#565 の入った `3aba747` の上でまとめた後は、`REQUIRED_NATIVE_JOBS` とジョブの定義が 41 個、機種ごとに数えた実行が 123 個になる(2026-12-27 に `native.yml` を数えた)。
  - R4K(#588)の `r4k`(`build` の後・4 機種)と `r4k-universal`(`combine` の後・Mac 2 機種)を、`mac-tools`(#569)の入った `ba2a2f8` の上で足した後は、ジョブの定義が 44 個、機種ごとに数えた実行が 130 個、`REQUIRED_NATIVE_JOBS` が 43 個になる(2026-12-27 に数えた)。上限はどちらも 15 分である。`REQUIRED_NATIVE_JOBS` では `r4j` の直後に置いた。そのときは `distribution` の `needs` に入れなかった(#603 で入れた)([R4Kの比較](#r4kの比較))。

#### 比較のジョブの2回目の比較をやめた(#516・2026-11-25 の記録)

- 移植のまとまりごとの、旧版との比較のジョブ(`s3d`・`r4g`・`r4e`・`r4a-rest`・`implement-guard`)は、`build` の tar の `1/` と `2/` が同じことを `cmp` で確かめてから、`1/` だけで比べる(`build.py` の `same_builds`)。2本が違えば、比較を呼ばずに止まる。
- `reproduce` は、4機種とも、2回のビルドの全部の実行物を `cmp` で比べる。前は Linux だけで、Mac の CPU ごとの2本は直接比べていなかった(`combine` が束ねて署名した後の2本だけを比べていた)。
- 比較1回の中身(旧版との完全な一致・件数・固定の一覧)と、ジョブの時間の上限は変えていない。
- 失うもの: 同じ実行ファイルを2回比べて、時々しか出ない差(比較器や機械の揺れ、Rust 版の時々の誤り)に当たる試しの1回分。
  - 実例: commit e74acea の push 用 CI(run 43296607476)で、`r4a-rest` の Mac arm64 は1回目が合格し、2回目だけが疑似端末の読み残しで落ちた(上の R4A の節)。
  - 1回の CI でのこの試しの数は、Linux の各機種で2から1に、Mac の各 CPU で3(`1/`・`2/`・署名後)から2(`1/`・署名後)に減る。減ったのは `s3d`・`r4g`・`r4e`・`r4a-rest` の4つである(`implement-guard` は前から1回目だけを比べていたので変わらず、比較の前の `cmp` だけが足された)。
  - 補う手段: 変更のたびに PR 用と main の push 用の CI が流れる。Mac は署名後の比較(`*-universal`)が残る。
- `r4c`(R4C #478。#516 の設計の後に main に入った)は、#516 の範囲に入れていない。R4C の設計のとおり、今も2回のビルドの両方で比べる。`reproduce` の `cmp` は `adopt_candidate_contract` も比べる。同じ形にするかは Issue #525 で決める。
- 直す前の時間(main `01998b1` の push 用の Native の run 45396522756・attempt 1): 全体 227 分、Mac の成功したジョブの合計 604 分、`s3d (macos-x86_64)` 147.1 分、`s3d (macos-arm64)` 68.1 分。直した後の時間は、PR の CI で測って PR の本文と Issue #516 に記録する(この文書を書いた時点では未確認)。

### ビルド入力の記録

- `native/crates/core/build.rs` がソース入力の SHA256 と Rust の版を埋め込む。実行時に Git や外部コマンドを起動して情報を求めない。
- 入力は `native/` の追跡ファイルだけ。相対パス・Git のモード・作業中の本文をパス順に計算する。生成物と `native/` の外の変更は含めない。計算するバイト列の形は [native/README.md の「ソース入力の SHA256」](../native/README.md#ソース入力の-sha256)にある。
- commit の SHA・時刻・CI の実行番号を実行ファイルへ埋め込まない。時刻の設定は `SOURCE_DATE_EPOCH=0`、Mac は `ZERO_AR_DATE=1` も使う。絶対パスは `native/.cargo/` の設定で固定名へ置き換える。
- `build-info.json` にソースの commit、入力と `Cargo.lock` の SHA256、Rust の版、対象ごとの道具と設定、CI の実行番号と URL、3 本の相対パスと SHA256 を残す。
  - `targets` には Cargo・リンカー(部品を実行ファイルにまとめる道具)・musl・Xcode・SDK(OS 用の開発道具一式)などの版を記録する。`signing` には Mac の署名設定と道具の情報を残す。
  - OS のラベルだけで道具が固定されたとは扱わない。ソース・依存・Rust の記録が違う成果物は組み合わせない。
- `validate.py` は配布物の内部の一致を検査し、現在の開発ソースとの一致は要求しない。配布へ取り込むときは `source_input_hash.py` を使い、取り込む 3 本とビルド元の入力を比べる。

### 旧版と Rust 版の差分テストの補助

`scripts/support_native.py` は標準ライブラリだけを使う。ほかの `support_*.py` を読み込まず、呼び出し側が必要な補助を組み合わせる。

| 関数 | 使い方と確かめる内容 |
|---|---|
| `require_native_binary()` | `DEV_WORKFLOW_TEST_NATIVE_BINARY` の実行可能な通常ファイルを求める。指定の不備は失敗にする |
| `run_command(argv, cwd=..., env=..., input=..., timeout=...)` | 引数の配列で起動する。終了コード・標準出力と標準エラーのバイト列・時間切れを返す |
| `snapshot_tree(path)` | 相対パスごとに種類・権限・内容の SHA256 を記録する。リンク先へは進まない |
| `compare_runs(legacy_argv, native_argv, initial_tree=..., work_dir=...)` | 同じ初期状態を 2 つのフォルダへコピーし、旧版と Rust 版の結果とファイルの変化を比べる |

- `compare_runs()` の `work_dir` は、まだ存在しない、`initial_tree` の外の場所を渡す。戻り値の `legacy_cwd`・`native_cwd` は検査のために残り、呼び出し側が片付ける。
- 比べるのは終了コード、出力のバイト列、ファイルの作成・変更・削除、実行権限を含む権限。`allow_differences` は、この比較だけで差を認める項目名と判定関数を指定する。
- 時刻や絶対パスを出力全体から一括で消さない。時間切れを許される差にしない。
- 時間切れでは、同じプロセスグループ(信号をまとめて送れるプロセスの集まり)へ終了信号を送り、直接の子を回収する。グループを抜けた子は停止の対象外。孫以降の回収は、その親か OS が受け持つ。
  - Mac で、プロセスグループへ送る信号が `EPERM` になったときは、直接の子が終わっていれば回収し、最大 5 秒、0.02 秒ごとに送り直す。送れたか、プロセスグループが無くなれば(`ESRCH`)戻る。5 秒たっても `EPERM` なら、今までどおり `PermissionError` を投げる。Linux などは待たずに投げる(#526・#527)。
- Git の状態と、正常終了後の子プロセスの残存は、呼び出し側で `support_git.py`・`support_proc.py` を組み合わせて確かめる。補助は実行を隔離する仕組みではない。比較器の止め方・状態の読み・疑似端末の読み切りは、下の「[プロセスの扱いの補助(support_proc.py)](#プロセスの扱いの補助support_procpy)」にある。
- `probe` に旧版は無い。補助のテストと `check_probe.py` が通っても、旧版との同等性を確認したとは扱わない。

#### Mac のプロセスグループへの信号の EPERM(#526・#527・2026-11-26 の記録)

- 2026-11-25 に、CI の Mac で、R4C の比較器の自己検査 `test_stub_that_times_out_or_deletes_a_third_party_entry_fails` が 2 回落ちた。どちらも、`run_command` の時間切れの後の KILL で、`os.killpg` が `PermissionError: [Errno 1] Operation not permitted` を投げた。
  - このテストは、`#!/bin/sh` の後に `sleep 30` の 1 行だけのスタブを、`run_command(..., timeout=1)` で動かす(`native/ci/test_adopt_candidate.py` :190-193・:222-224)。
  - 1 回目(#526): main の push(merge commit `da8eac8`)の Native run 45580448719 の attempt 1・`r4c (macos-arm64, macos-15)`・job 139121200731。例外の後始末の KILL でも、同じ `PermissionError` が出た。
  - 2 回目(#527): PR #521(commit `5c0c5e6`。R4C の比較器と `support_native.py` に触れていない)の Native run 45585747341 の attempt 1・`r4c-universal (macos-x86_64, macos-15-intel)`・job 139192523345。例外の後始末の KILL は通った。
- 原因: Mac(XNU)は、回収前の終了済みのプロセス(ゾンビ)だけが残るプロセスグループへの `killpg` に、`ESRCH` ではなく `EPERM` を返す(製品の #289 で見つけた応答と同じ)。`_signal_group` は `ProcessLookupError`(`ESRCH`)だけを受け止めていた。
  - CI の 2 回は、TERM で終わったスタブの `sleep` が、引き取った先(launchd)で回収される前の一瞬に KILL が当たったと推測する(未確認。Mac で手元に再現していない)。2 回目で、後始末の KILL の時点に `EPERM` が消えていたことは、この見立てに合う。
- 直し(`scripts/support_native.py` の `_signal_group`): 上の「旧版と Rust 版の差分テストの補助」の時間切れの箇条のとおり、Mac の `EPERM` だけを期限つきで送り直す。`EPERM` を「プロセスグループが無い」とは読み替えない。期限を過ぎても `EPERM` なら、止められない子か、回収されない終了済みの子(親がプロセスグループの外にいる)が残るとみて投げる。
  - `EPERM` が続くと、本線の KILL と後始末の KILL で 5 秒ずつ待ち、失敗が見えるまで最大約 10 秒かかる。
  - 比較器が自分で `os.killpg` を呼ぶ所(例: `check_r4g.py`・`check_r4e.py`・`check_adopt_candidate.py`)は変えていない。Mac で同じ `EPERM` が起きうる(推測。CI で落ちた記録は #526・#527 のほかに見ていない)。#532 で、R4G・`test_r4g.py`・R4E・R4C・R4B の送信を `support_proc.signal_group` に移した(下の「プロセスの扱いの補助(support_proc.py)」)。ほかの比較器の同じ形は #557 で扱う。S2E の比較器は #540 で移した。
- テスト: `scripts/test_support_native.py` に 6 件を足した(27 件から 33 件)。
  - `SignalGroupTest`(5 件): 偽の時計と偽の `killpg` で、Mac の `EPERM` を送り直すこと・期限で投げること・Linux では待たないこと・`ESRCH` では送り直さないことを確かめる。
  - `MacZombieGroupTest`(1 件。`/proc` を読むので Linux だけ): 回収前の直接の子だけが残るプロセスグループを本物のプロセスで作り、Mac の規則(全員がゾンビなら `EPERM`)を `/proc` でまねた `killpg` で、`run_command` が例外を投げずに戻ることを確かめる。
  - 直す前の `support_native.py` では、4 件が `AssertionError` で落ちることを確かめた。
  - わざと入れる誤り(変異)で確かめた: 送り直しをやめる・Mac の確かめを外す・`EPERM` で送り直さずに戻る・`process.poll()` を外す・期限の確かめを外す、の 5 つのどれでも、名前を挙げたテストが `AssertionError` で落ちる(Issue #526 の完了条件 2)。
- `scripts/test_support_native.py` は CI では流れない(全回帰テストで、Linux でだけ流れる)。Mac の実機の動きは、PR の CI の Mac の `r4c`・`r4c-universal` の自己検査で見る(この記録を書いた時点では未確認。時々しか起きない揺れなので、1 回の合格だけで直ったとは扱わない)。

### プロセスの扱いの補助(support_proc.py)

`scripts/support_proc.py` は、プロセスの不在の確かめと片付け(#388)に加えて、比較器の止め方・状態の読み・疑似端末の読み切りを持つ(#532)。標準ライブラリだけを使い、ほかの `support_*.py` を読み込まない。`native/ci` の比較器は、`Path(__file__).resolve().parents[2] / 'scripts'` を `sys.path` に足して読み込む。

| 関数 | 使い方と確かめる内容 |
|---|---|
| `signal_group(pgid, number, *, reap=None)` | `os.killpg` と同じに送る(Linux の動きは同じ)。最初の `ESRCH` は `ProcessLookupError` を投げる。Mac の `EPERM`(送れる生きたプロセスが無いプロセスグループ。回収前の終了済みだけが残るプロセスグループ)だけ、`reap` を呼び、0.02 秒ごとに最大 5 秒(`ZOMBIE_GROUP_WAIT`)送り直す。送り直しで `ESRCH` になれば戻る。期限を過ぎても `EPERM` なら投げる |
| `group_gone(pgid, *, wait=ZOMBIE_GROUP_WAIT, reap=None)` | 信号 0 でプロセスグループの有無を読み、`(不在か, 見た結果)` を返す。`EPERM` を不在と読まない。Mac の `EPERM` だけ `wait` 秒まで読み直す |
| `process_state(pid)`・`DEAD_STATES` | 状態の 1 文字(Linux は `/proc`、ほかは `ps`。1 回の読み)。`DEAD_STATES` は `None`・`Z`・`X`(回収の途中)を死んだと読む |
| `wait_state(pid, accept, timeout, *, read=None)` | 0.005 秒ごとに読み、`(合ったか, 最後の状態)` を返す。例外は投げない(失敗の文は呼び出し側が決める) |
| `read_until_marker(master, slave, finished, *, prefix, select_wait, deadline=None, marker_timeout=None)` | 疑似端末を目印で読み切り、`MarkerRead(data, reason, errno, written)` を返す。子の終わりを `select` の前に読み、`select` が空で終わっていたときだけ目印を書く。例外は投げない |

- 使い分け:
  - `assert_absent_now` は、製品が「止めて回収した」と返した直後の確かめで、生きていれば待たずに失敗にする(`EPERM` は OS を問わず 1 秒だけ確かめ直す)。
  - `group_gone` は、比較器が止めた後のプロセスグループの確かめで、孫の終了済みを引き取った側が回収するのを待つ(Mac だけ 5 秒)。
- 試す信号(比べる場面そのものの信号)には `reap` を渡さない。止めるための送信(時間切れ・例外・`finally`)で、この後に直接の子を回収する所は `reap=process.poll` を渡す。
- `scripts/support_native.py` は、ほかの補助を読み込まない決まりなので、`_signal_group`(#526)をコピーとして持つ。最初の `ESRCH` の扱い(`_signal_group` は黙って戻り、`signal_group` は `ProcessLookupError` を投げる)のほかは同じ動きをすることを、`scripts/test_support_proc.py` の `SignalGroupParityTest` が確かめる。
- `scripts/test_support_proc.py` の `KillpgCallSitesTest` は、移した比較器(R4A の残り・R4U・R4G・`test_r4g.py`・R4E・`test_r4e.py`・R4C・R4B・R4X-1〈#545〉・S2E〈#540〉など。一覧は `CALL_SITES`)に、`PermissionError` か `OSError` を受け止める `try` の本体の外に、`signal_group` を通さない `os.killpg` が無いことと、ファイルごとの `signal_group(` の数と `reap=` の数を確かめる。
- R4A の残りの `kill_group`・`group_alive` は、記録したプロセスグループの番号が使い回されて他人のプロセスグループになったときに、止めたり残っていると数えたりしないため、`PermissionError` を「自分の子のプロセスグループではない」と読む。この決まりは変えていない。

#### 負荷の下で何度も流す確かめ(stress-tests.py)

- プロセスと時間を扱う自己検査を足すか直すときは、`scripts/stress-tests.py` で、同時 16・負荷 16(作業機の 16 CPU の 2 倍の混み)で、100 回以上流して失敗 0 を確かめる(#532)。
  - 例: `python3 -B scripts/stress-tests.py --repeat 200 --jobs 16 --load 16 test_support_proc.ProcessStateTest`
  - `native/ci` のテストは `--dir native/ci` を付けて、`test_r4g.Comparator.<テスト>` の形で渡す。R4A の残りの自己検査は、本家 CPython 3.10.11 で道具を起動し、`R4A_REST_FIXTURE` を渡す(子は道具を動かした Python で流れる)。
  - 1 回ずつ別のセッションで流し、終わった後と時間切れ(`--timeout`。既定 3600 秒)のときに、その回のプロセスグループへ SIGKILL を送り、直接の子を回収する(孫の回収は、その親か OS が受け持つ)。`--load` の負荷の子は 1 つの別のプロセスグループで動かし、終わりに止めて、`group_gone` で残りが無いことを確かめる。
  - 全部合格なら終了 0、1 回でも落ちれば(時間切れも)終了 1。止める合図を受けたときは 130(負荷のプロセスグループが残れば 1)。
- 1 回あたり 1% で落ちる揺れを、200 回で 87%、100 回で 63% の確率で見つける。移す前のコードでも同じ混みで流して比べる。移す前も 0 回なら、その混みが元の揺れを起こせるとは言い切らない。
- 道具の自己検査は `scripts/test_stress_tests.py`(5 件)。

#### 比較器の止め方を共通の補助にまとめた(#532・2026-11-28 の記録)

- 2026-11-23〜26 に、CI の揺れの Issue が 10 件できた(Rust の入れ直しの #509・#523 を含む)。比較器の自己検査の揺れの多くは、止め方・生死の確かめ方・疑似端末の読み切り方を、比較器ごとに別々に書いていたことによる(#511・#519・#522・#524・#526・#531 の直し。状態の文字を 2 回読んで比べない形は、製品の loop-selftest の #435 でも直した)。
- 移した所: `signal_group(` は 30 か所(R4G 11・`test_r4g.py` 2・R4C 13・R4E 3・R4B 1)、うち `reap=` は 20 か所。R4A の残りの信号 0 の確かめ 1 か所を `group_gone` へ、R4A の残りと R4U の目印の読み切りを `read_until_marker` へ、R4G の状態の読みを `process_state`・`wait_state` へ移した。R4E の自己検査の孫の止まりの確かめは、`DEAD_STATES` で決める形にした(Linux の `/proc` は回収の途中に `X` を出すため)。
- 比べる中身・ケース・件数・上限の秒数は変えていない。移す前と移した後で、比較器の自己検査の件数(`test_r4a_rest.py` 117・`test_r4u.py` 86・`test_r4g.py` 63・`test_native_r4g.py` 66・`test_r4e.py` 58・`native/ci/test_adopt_candidate.py` 66・`test_r4b.py` 16)と、手元の比較(R4A の残り 2034/2034・R4E 810 件・R4B 合格〈自己検査 16・旧版のテスト 46・追加の比較 23〉・R4U 508/508)は同じだった。
- 負荷の下の確かめ(作業機の Linux x86_64・同時 16・負荷 16):
  - 揺れた自己検査 4 つ(R4U の `PtyReaderTests`・R4A の `PtyReadAll`・R4G の `test_process_report_collects_the_state_and_says_when_missing`・R4E の `TimedOutRuns`)は、移す前と移した後のどちらでも、100 回ずつ流して失敗 0 だった。移す前も 0 回なので、この混みが元の揺れを起こせるとは言い切らない。
  - 共通の補助のテスト 3 クラス(`ProcessStateTest`・`ReadUntilMarkerTest`・`MacZombieGroupTest`)は、移した後に 200 回流して失敗 0 だった(移す前は関数が無いので流していない)。
- テスト: `scripts/test_support_proc.py`(37 件)と `scripts/test_stress_tests.py`(5 件)を足した。直す前のコードでは、`test_support_proc.py` の足したテストが `AssertionError` で落ちることを確かめた。
- わざと入れる誤り(変異)22 通りで、名前を挙げたテストが `AssertionError` で落ちることを確かめた(Issue #532 の完了条件 2)。
- Mac で揺れが減ったかは未確認。merge の後の main の push の CI と、その後の PR の CI で、移した比較器の自己検査が落ちたら新しい Issue にする。移さなかった所(`diff_snapshot_fixtures/`・`loop_state_*`・`check_loop_state.py`・`test_loop_state.py`・`run_units.py`・`test_git_config_digest.py` の `killpg`、時間に頼る疑似端末の読み)と、#511・#513 の自己検査を `stress-tests.py` で流して揺れを測ることは #557 で扱う。
  - S2E の比較器(`s2e_commands.py`・`check_s2e.py`)は #540 で移した。止めるための送信を、それぞれの `stop_group` の 1 か所にまとめた。`signal_group(` は合わせて 34 か所、うち `reap=` は 24 か所になった(R4X-1 と R4N の 1 か所ずつを含む)。中断の後の確かめは `wait_absent` と `group_gone` へ移した。Mac の実機で揺れが無くなったかは未確認。
  - D2(#542)の `native/ci/check_d2.py` が直接呼ぶ `os.killpg`(2 か所)も移さなかった。`check_d2.py` は Linux の `d2` のジョブだけで流れる(`build.py` の `d2_probe` は `linux` が真のときだけ呼ぶ)ので、Mac の `EPERM` に当たらない。ほかの比較器の同じ形は #557 で扱う。

### 時間に左右される検査の測り直し(#618)

機械が一時的に遅れると、旧版とRustが同じでも、時間の条件だけが外れる回がある。次の検査は、その回だけを測り直す。

決まり:

- 測り直しは、時間の条件が外れた回だけ。最初の1回を含めて3回までで、3回とも外れたら不合格にする。
- 値・終了値・出力・後始末の違いは、測り直さない。1回でも違えば不合格にする。
- S2L・R4D-2b・R4Nの比較は、旧版とRustの両側を同じ回数だけ測り直す。R4Cの`trap-fast`は、旧版とRustを別々に確かめる検査なので、外れた側だけを流し直す。
- 測り直した回は、標準エラー(`check_r4n.py` は記録の行にも)へ、`測り直し`か`流し直`を含む行で出す。

| 検査 | 測り直す回 | 測り直さずに不合格にする回 |
|---|---|---|
| `gitconfig.rs`・`restore_taskmd/tests.rs`・`publish_guard.rs` の期限の単体テスト | 子が番号を書く前に期限が来た回(期限を延ばして測り直す)。`tick`の間隔のテストだけは、終わりが遅すぎた回も(同じ期限で測り直す) | 期限より早く終わった回・ほかのテストの遅すぎた回・理由や後始末の違い |
| `publish_guard.rs` の `interrupts_match_subprocess` | 比較元かRustの時間が、決めた幅から外れた回(両側を流し直す) | 結果の違い |
| `test_native_ci.py` の孫を止める2件 | 孫が番号を書く前に期限が来た回。期限を1・5・15秒と延ばす | 期限より早い終わり・期限から19秒以上の遅れ |
| `loop_state_decision_cases.py` の時間を比べる4件 | 終わりが遅すぎた回(両側を測り直す) | 期限より早い終わり・終了値や出力の違い |
| `check_diagnostic_supervise.py` の `deadline/budget-00`〜`budget-19` | 予算が子の起動の前に切れた回(両側を流し直す) | ほかの欄にも違いがある回 |
| `check_adopt_candidate.py` の `trap-fast` と `adopt_candidate.rs` の同じ形の単体テスト | 親が0.24秒以上待っても、子の片付けが終わらなかった回 | 親が0.24秒より早く終わり、片付けの印が無い回 |
| `check_r4n.py` の、SIGINTから終わるまでの時間の区分 | 旧版とRustの区分が違う回(両側を測り直す) | 旧版が待ったのに、Rustが0.24秒より早く終わった回(SIGINTを無視して起動する件を除く)・区分のほかの違い |

- `r4v` の自己検査 `test_a_race_with_a_broken_record_is_refused` は、測り直さない形で直した(#617)。偽物の旧版が、信号が届くまで終わらない。起動の長さの測りが外れても、信号は必ず動いている間に届く。
- ほかの時間に左右される検査は、落ちたら同じ決まりで直す。

2回目の直し(#623)では、1.5秒以下の遅れで落ちうる検査を直した。

- 初めに、固定の秒数の待ちを、相手の状態を見る待ちに替えた。補助は `scripts/support_proc.py` にまとめた。

| 補助 | 待つ物 |
|---|---|
| `wait_writing` | 相手が、詰まったパイプへの書き込みで止まる |
| `wait_taken` | 送った信号を、相手が受け取る(無視して捨てる場合を含む) |
| `wait_gone` | 相手が消える。終わる途中の物は、残った物と数えずに待つ |

- `wait_writing` と `wait_taken` は、Linuxでは `/proc` を見る。`/proc` の無いMacでは、`ps` の値が0.3秒変わらないことで代える。
- 合図で待てない検査だけを、測り直す。決まりは上と同じ(最初の1回を含めて3回まで・時間の条件が外れた回だけ)である。

| 検査 | 直し方 | 測り直さずに不合格にする回 |
|---|---|---|
| `check_r4q.py` の、詰まった書き込みへの `SIGINT` | 書き込みで止まったことを見てから送り、受け取りを見てから読む | — |
| `check_r4q.py` の、TERMから終わるまでの下限 | TERMの受け取りが遅れたと測れた回だけ流し直す | 受け取りが遅れていないのに早く終わった回・TERMを受けていない回 |
| `check_r4q.py` のLinuxの `timeout-ignore-term` の2種類 | 猶予を0.5秒から1.5秒に延ばした | TERMの送り直しが2回より少ない回 |
| `check_implement_guard.py` の、詰めたFIFOへの信号 | 信号の受け取りを見てから、FIFOを読み出す | — |
| `check_r4r.py` の `test_full_pipe_term_then_reader_closed` | 書き込みで止まったことと、受け取りを見る | — |
| `check_r4n.py` の `SIGINT` の件 | 偽の道具は、信号を送った知らせの後から眠る。SIGKILLが遅れて道具が先に終わった回だけ、両側を流し直す | 親が1.4秒より早く終わったのに、道具が自分で終わった回・ほかの違いがある回 |
| `check_r4j.py` の短い上限の件 | 偽の `gh` か `ssh` が動く前(両方がすぐ終わる件は、最後まで終わる前)に上限が来た回だけ、上限を延ばして両側を流し直す | 上限より早い終わり・偽の道具が動いた後の違い |
| S2Eの `cp-pair` など、`go` の期限が短い件 | `go` を送るのが期限より遅れたと測れた回だけ流し直す | 期限の中で送った回の違い |
| R4Vの `D-git-timeout`・`D-grep-timeout` | 上限に当たる子が動く前に終わった回だけ、上限を延ばして流し直す | 子が動いた後の違い |
| S3Dの、プロセスの群への信号の件 | 起こされたパイプの要素が、起動を終えたことを見てから送る。bashが要素を起こすまでの0.3秒の待ちは残る | — |
| `check_implementer_choice.py` の残った物の数え方 | 終わる途中の物だけなら、消えるまで20秒まで待つ | 動いている物が残った回 |
| `check_diagnostic_supervise.py` の `deadline/budget-pipes-closed` | 予算が子の起動の前に切れた回だけ、両側を流し直す | ほかの欄にも違いがある回 |
| `test_timing.rs`(`issue_body.rs`・`r4g/process.rs` の時間切れの段の比較) | 子が期限の中で進めなかった回と、終わりが1秒以上遅れた回だけ、両側を、延ばした期限で測り直す | 期限より早い終わり・段と出力のほかの違い |
| `copy_tests.rs` の `SIGINT` の2件 | 用意が終わった合図の0.5秒後に送る | — |
| 自己検査(`test_r4g.py`・`test_r4e.py`・`test_implement_guard_take.py`・R4Vの `selftest.py`・`scripts/test_review_guard.py`) | 子や孫が動いた合図を見てから、時間を数える | 値の違い |

- 猶予を延ばしたのは、`timeout-ignore-term` の2種類だけである。同じ信号は、受け取る前に何度送っても1回にまとまる。受け取りが遅れると、猶予の中で2回受けたことを確かめられない。比べる値と「2回以上」の期待は変えていない。
- 1.5秒より長い遅れで落ちうる検査と、落ちる窓がごく狭い検査は、直していない。一覧は Issue #623 にある。

### タスク保存先の比較(段階 1a)

- `native/ci/check_resolve_task_dir.py` は Python 3.10 系で実行する。別の版では終了 1 になる。実際に使ったパッチ版を合格の行に出す。CI の比較用の版は 3.10.11 に固定する。
- `scripts/test_task_directory.py` の旧版の 29 件は維持する。専用の比較入口は引数、候補の順序、リンク、非 UTF-8 と制御文字、権限の境界を追加で確かめる。
- 通常の比較では、標準出力・標準エラーのバイト列と終了コードを比べる。旧版の `sys.argv[0]` の表示名だけを `dev-workflow resolve-task-dir` にそろえる。独立コピーの絶対ルート以外は出力から取り除かず、ヘルプの折返しも比較する。
- 実行後の 2 つのコピーが互いに同じだけでなく、初期状態とも同じことを確かめる。内容・種類・権限・リンクを含む。
- 権限の検査は root 以外の通常利用者で行う。root では終了 1 になり、合格にも skip にもしない。実行直後の種類と制限中の権限、元に戻した後の全体が変わらないことを確かめる。
- 一覧を読めても子の情報を取得できない権限条件では、[design.md の承認済みの差](design.md#タスク保存先の解決段階-1a)を専用ケースで確かめる。子を持つ管理ルートを `0400` にし、旧版の未処理の `PermissionError`・`errno.EACCES`・対象パスと、Rust の JSON のキー・文言・対象パスを検査する。両版とも終了 1 だが、旧版は標準エラー、Rust は標準出力へ出す。反対側の出力は空にする。
- 非 UTF-8 の出力も、同じ設計書に記した承認済みの差を専用ケースで確かめる。通常の比較の条件と `scripts/support_native.py` の `compare_runs` は変えない。
  - 両版の子プロセスへ、`PYTHONIOENCODING=utf-8:strict` と `PYTHONIOENCODING=utf-8:surrogateescape` をそれぞれ指定する。
  - 旧版の実際の `sys.stdout.encoding` と `sys.stdout.errors` を検査する。モジュールの読み込み・引数・作業フォルダ・環境・Python の起動オプションは、旧版の本実行と同じにする。
  - `strict` の旧版は、独立に組み立てた期待 JSON 文字列から `UnicodeEncodeError` を求める。`encoding`・対象文字・位置・`reason` を含む例外文と、`main` の JSON 出力箇所を含む呼び出し経路の全文を一致させる。候補複数の場合は、その前に出る既知の `ResolutionError` も含む。標準出力は空、終了値は 1 を必須とする。
  - Rust の標準出力は、解決処理を呼ばずに作る独立した期待バイト列と完全一致させる。元のバイトの保持・解決結果の終了値・空の標準エラーを検査する。
  - `surrogateescape` では、独立コピーの絶対ルートの差だけを除き、両版の出力バイト・標準エラー・終了値を完全一致させる。旧版の出力も独立した期待バイト列で確かめる。
  - 両モードで初期状態と各コピーの実行前後を比べ、内容・種類・権限・リンクが変わらないことを確かめる。
- 生バイトの明示値 `x\xff` は、すべての対象 OS で両モードの検査を必須にする。非 UTF-8 の実在ルートと候補名も両モードで検査する。
  - Mac の APFS が実在名の作成を `EILSEQ` で拒む場合だけ、その理由を出力して実在ルートと候補名の検査を省く。明示値の検査は省かない。名前の作成以外の失敗や、別の OS・エラーは省略理由にしない。
  - 引数解析の非 UTF-8 エラーは、通常の完全一致の比較を続ける。
- `native/ci/scripts/test_native_ci.py` は、専用判定が別の例外・発生箇所・出力先・終了値・期待バイトの変化を拒否することを確かめる。実際の出力設定の違いとファイルの変更も拒否する。通常の比較が同じ旧版の例外を許さないことも検査する。
- この比較は `run-all.py` に含めない。今回作った実行ファイルと、配布に採用する実行ファイルをそれぞれ指定し、Rust の検査として別に流す。

### 段階 1b の配布と導入の検査

配布元の検査と、公開する状態での検査を分ける。配布元の CI が成功していても、共通入口・呼び出し元・導入後の検査を省かない。

配布元は [Native CI run 42503942205](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/42503942205) である。必須 9 件がすべて成功した同じ run の `native-dist.tar` から、次の 5 ファイルを同時に取り込む。古い失敗 run や、手元で再ビルドしたファイルを混ぜない。

| `plugins/dev-workflow/bin/dev-workflow/` 内のファイル | 権限 |
|---|---|
| `linux-x86_64/dev-workflow` | `0755` |
| `linux-arm64/dev-workflow` | `0755` |
| `macos-universal/dev-workflow` | `0755` |
| `SHA256SUMS` | `0644` |
| `build-info.json` | `0644` |

| 出所の記録 | 値 |
|---|---|
| ソースの commit | `3b9dfcc273f89898e13a2ccfb31f863c9a510fee` |
| `native/` のソース入力の SHA256 | `a91c5b6bfd19352949fafec455a19f0340d8816ff102e9883aa8ec028a12742c` |
| `native/Cargo.lock` の SHA256 | `56e9fddd70e2d0df59ce1a254a044c082c6f5ce9b4d2b2efd521b413628f598a` |
| `native-dist.tar` の SHA256 | `e46a68b8592962ffc667639e3f69df1807136ec505aa28f5fc37f5e982438b0b` |

- `build-info.json` のソース・道具・run・対象・各実行ファイルの SHA256 を、上の出所と照合する。アーカイブの名前・種類・権限も確かめる。`launch.sh` はこの 5 ファイルに含まれず、プラグイン側のコードとして検査する。
- 配布元の比較は、Linux の各 CPU で 2 回のビルドごとに 714 件が成功した。Mac は各 CPU の 2 回のビルドと、結合・署名後の各 CPU で 710 件が成功した。
  - Mac の APFS が非 UTF-8 の実在ルート・候補名を `EILSEQ` で拒んだ 4 件だけを省略した。生バイトの明示値は、両方の出力設定で検査した。Mac を 714 件成功とは記録しない。
- `DEV_WORKFLOW_ENGINE` が未設定・`legacy` の場合は、同梱の旧 Python を使う。`rust` の場合だけ Rust を使う。空文字・未知の値は終了 2 にし、Rust の失敗から旧版へ自動で戻さない。
- 共通入口の検査は、引数・作業場所・標準入出力・終了値の保持も含む。`0400` と非 UTF-8 出力の承認済みの差は上の比較条件を使い、通常の比較を緩めない。
- `scripts/test_native_launch.py` は、エンジンの選択、実行ファイルや道具の欠落、改変、リンクからの起動、引数などを検査する。`scripts/test_setup.py` はコピー・リンクの導入と、元の配置を取り除いたコピーからの起動も検査する。
- `scripts/check_dist_launch.py` は実際の配布入口を起動する。保存先の 5 条件を未設定・`legacy`・`rust` で試す 15 件と、従来の 4 コマンドを必須にする。独立に組み立てた期待 JSON のバイト列と、実行前後のファイルの内容・種類・権限を比べる。
  - Mac では署名と両 CPU 向けの形式も検査する。`.github/workflows/dist-check.yml` は Linux arm64・Mac Intel・Mac Apple Silicon の 3 件を実行する。Linux x86_64 は手元で同じ入口を流す。

リポジトリ直下から、配布入口と配布物の比較を流す。比較には Python 3.10 系を使い、root 以外の通常利用者で実行する。下の実行ファイルの指定は Linux x86_64 用である。

```bash
python3 -B scripts/check_dist_launch.py --root .
DEV_WORKFLOW_TEST_NATIVE_BINARY="$PWD/plugins/dev-workflow/bin/dev-workflow/linux-x86_64/dev-workflow" \
  python3 -B native/ci/check_resolve_task_dir.py
```

実際のプラグイン導入には `claude` CLI を使う。`scripts/check_plugin_install.py` が一時フォルダを作り、専用の `CLAUDE_CONFIG_DIR` を渡して marketplace 登録・user scope への導入・導入先の取得を行う。利用者の通常の設定先と `HOME` は変えない。

```bash
python3 -B scripts/check_plugin_install.py --root .
```

- 導入元は検査対象を commit したリポジトリにする。作業ブランチの commit 前に確かめる場合は、検査対象だけを専用の一時コピーへ移して検証用 commit を作り、作業ブランチに未レビューの commit を作らない。
- 一覧から得た導入先が専用の設定先の内側にあり、元のリポジトリとは別の場所であることを確かめる。リンク・特殊ファイルを拒否し、全項目の内容・権限・ハッシュを元のプラグインと照合してから起動する。
- 導入先でも保存先解決の 15 件と従来の 4 コマンドを実行する。起動後にも元と導入先の無変更を確かめる。一時の設定先は終了時に片付ける。
- 最終の版を付けた後にも実導入を流し直す。`scripts/test_check_plugin_install.py` の代用 CLI による検査だけでは、実導入の合格とは扱わない。

2026-11-09 時点の記録は次のとおりである。実装 commit は `b613108953be65dc02de2491a2dbe3f9b3d0df27`。公開する最終 commit の結果は、全回帰テストと最終 CI の完了後に PR 本文へ記録する。

| 検査 | 確認した結果と範囲 |
|---|---|
| Linux x86_64 の配布入口 | 保存先解決 15 件・従来の 4 コマンドが合格 |
| 通常利用者の Python 3.10.12 での比較 | 配布物と今回のソースから作った実行ファイルの両方で 714 件が合格 |
| Linux x86_64 の実プラグイン導入 | 検証用 commit `4e9cf1f9442534e33e70db3da68851e220a210e2` で、149 項目の内容・権限が一致した。導入先の保存先解決 15 件と従来の 4 コマンドが合格 |
| 導入先の Linux x86_64 の SHA256 | `9bcb0e3bc2bc6555d559255d7b7c7531456955d04372faef43136b77165e70d7`。配布の記録と一致 |
| 今回の Mac 実機への再導入 | 未確認。段階 0b の実機記録は [README.md](../README.md#e-rust-版を試す段階-1b) に分けて残す |
| Linux カーネル 5.6・macOS 11 の最低 OS | 実機では未確認。入口の版の判定と、現在の CI 環境での検査とは分ける |
| 公開する最終 commit の Native CI・Distribution launch・全回帰テスト | この時点では未実行。配布元 CI の成功を代わりに使わない |

### D2の検査

#542(D2)で、`loop.sh`の`DEV_WORKFLOW_ENGINE=rust`の経路を検査する。設計と管理担当の回答は [docs/design.md](design.md#loop-stateとenvironment-guardの配布d2)、比較器の群は [native/README.md](../native/README.md#製品への登録と新しい読み込み器d2) にある。

| 検査 | 置き場 | 確かめること |
|---|---|---|
| loop-selftestのrustの単位 | `scripts/run-loop-selftest.py --engine rust`・`run-all.py`の`loop-rust:`の単位 | 全52節を`LOOP_SELFTEST_ENGINE=rust`で流す。節ごとの扱いと「D2: 」で始まる確かめの件数・置き換えた legacy の確かめの件数は`scripts/loop-selftest-rust.tsv`に固定し、`run-all.py`が節ごとに、rustの件数から足した件数を引き、置き換えた件数を足した数がlegacyの件数と同じかを確かめる |
| `python3`の包み | `loop-selftest.sh`の`$SAFEBIN/python3` | 新しい読み込み器と旧版のguard・loop-stateの起動を記録する。`DEV_WORKFLOW_ENGINE`がrustでない起動の新しい読み込み器と、rustの起動の旧版の起動が無いことを最後に確かめる(合格のときは件数を増やさない) |
| 読み込み器の単体 | `scripts/test_loop_startup.py`の`NativeLoaderTests`・`HookStaysLegacyTests` | `RLIMIT_FSIZE`(戻ったこと・上げられない・戻せない)・FIFO・リンク・8 MiBを超える・読む途中の差し替え・封の前の書き換え・`MFD_EXEC`の`EINVAL`・memfdを作れない・実行できない・時間切れの印と信号・`KeyboardInterrupt`・`LC_CTYPE`・fd 7と照合のパイプ・2回目の`bootstrap`の後の確かめ・hookをRustへ向けたわざと壊したコピー |
| 混在 | `scripts/test_native_mixed_state.py`(旧 guard のテストの`scripts/test_environment_guard.py`とは分けた。あちらの全メソッドはS2Eの比較器の対応表が数えるため) | 配る実行ファイル(`SHA256SUMS`で照らしてコピーする)が書いた控えを、旧guardの直接の形・固定の読み込み器・`host-check.py`が照合でき、逆も照合できる |
| 起動時の検査 | `scripts/test_native_launch.py` | `launch.sh`の模擬の全場面(Macの組と入口の位置の失敗を除く)で、`loop.sh`の`native_check`が同じ判定をする |
| 配布と導入 | `scripts/check_dist_launch.py`・`scripts/check_plugin_install.py`・`scripts/test_setup.py`・`scripts/test_native_distribution.py` | 新しい3コマンドをrustで起動し(Python 3.10系なら旧版の使い方とバイト列まで比べる)、未設定・`legacy`は終了2のまま。`setup.sh`のコピー(元の配布元を移した後)とリンクの導入で、rustの経路が保持したコピーから起動し、使う直前の改変を拒む |
| 旧版との比較 | `native/ci/check_d2.py`(CIの`d2`) | 新しい読み込み器を経た製品と、旧版の`loop.sh`の起動の形 |

#### loop-selftestの節の扱い(3つの分類)

- 52節のうち51節が「同じ期待で通る」(`same`)、stopsの1節が「Rustに同じ故障を入れる検査へ置き換える」(`replace`)である。「legacyだけ」(`legacy`)の節は無い。
  - stopsで置き換えたのは、skillsだけをコピーした`bin`の無い配置の2件(legacyは`plugin-root`と終了20)である。rustは起動時に元の配布物の`bin`を照らすので、同じ配置で`native`と終了20になる(rustを選んだときだけの動きで、旧Python版との差ではない。管理担当の判断。2026-11-28)。rustの単位では、終了20・`ERROR [native]`の1行・補助CLIも読み込み器も起動しないことを「D2: 」の3件で確かめる。`bin`も置いた配置(`setup.sh --copy`と同じ)は、両方のエンジンで`plugin-root`と終了20を確かめる。
- 実装の前(HEAD `4b6ec04`)のlegacyの単位は、PASS 3615件・FAIL 0件だった(2026-11-28。この作業機・git 2.56.1・Python 3.10.12・`-j 4`・946.7秒)。
- D2でlegacyの単位に足した確かめは3件で、legacyの単位の件数は3618件になる。
  - stopsの`bin`も置いたコピーの配置の2件(上)。
  - argvの1件: 利用者がexportした`ENGINE`を、変えずに子へ渡す(`loop.sh`の内部の値は`LOOP_NATIVE_*`の名前にした)。
  - ほかの確かめの数と期待は、D2の前と同じにした。段階1bの期待(空・未知の`DEV_WORKFLOW_ENGINE`の30)は、Q3のAのとおり2へ直した。
- rustの単位だけで足した確かめ(名前が「D2: 」で始まる)は132件である。rustの単位の件数は、legacyの単位の件数から置き換えた2件を引き、132件を足した数になる。

| 節 | 足した件数 | 確かめること |
|---|---|---|
| stops | 46(置き換えた legacy の2件を除く) | `bin`の無い配置で`native`と終了20(上)。エンジンの誤りとホストの中が重なると`[engine]`と終了2。起動時の検査の8場面(`SHA256SUMS`の欠け・リンク、CPUのフォルダのリンク、実行ファイルの欠け・実行できない・違う、別のCPU、最低の版の未満)で、`loop.sh`は`native`と終了20、`launch.sh`は同じ文と終了1 |
| link | 4 | `setup.sh --link`の配置で、開始時はcloneの実行ファイル、後は保持したコピー。コピーの実行ファイルの改変を拒む |
| argv | 3 | hookは旧guardのコピーと固定の読み込み器のまま。Rustが書いた控えを、旧guardの固定の読み込み器とhookの判定器が照合できる |
| between | 16 | 一方のエンジンが書いた最後に照合に通った状態を、もう一方のエンジンが読む(両方の順)。一方の`--prove-host`の証明が、もう一方で一致する |
| environment | 63 | コピーの実行ファイルの1バイト・リンク・FIFO・8 MiBを超える大きさ(完了条件4)と、元の配布物の実行ファイル・`SHA256SUMS`の改変。2回目の`bootstrap`の前の改変で、両方のエンジンが同じ文と終了20(完了条件5)。開始時の2か所は元の配布物、後はこの実行の保持したコピーを同じSHA-256で照らし、過去の状態領域の実行ファイルを使わない |

#### 配る実行物の出所(Task 3.1)

配布元は [Native CI run 46266768677](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/46266768677) の `native-dist.tar`(`distribution` のジョブ。成果物の番号 15320803654。SHA256 `e07046873651c44605b4e3128f8795e38465261139918eea57783cf3b612380b`)である(task/rust-d2 の `dd43985ae360115ae191e6362544bad3897e108d`。R4H #550 を含む main `4432567` を取り込んだ commit・`workflow_dispatch`)。tar を新しい空のフォルダに展開し、5 ファイルが `SHA256SUMS` の照合に通ることと、`build-info.json` のソース入力の SHA256 が取り込んだ後の作業ツリーで `source_input_hash.py` を流した値と同じことを確かめた。次の 5 ファイルを同時に取り込む。手元で作ったファイルを混ぜない。
- 必須ジョブの結果: attempt 1 で completed・success。77 ジョブすべて成功した(流し直しなし)。
- 前に取り込んだ物(Native CI run 46239619366 の `native-dist.tar`。SHA256 `ac53f81b6ab3a56780c1aa92426f141e3720e15db4aca018fff3f69571766187`。ソースは `5bf8634b46394d4da5e1f555180151a285db7c81`・ソース入力の SHA256 `43d2ed5976c18000563401700c8639743dd3b9bf04848825dab041d152007b9d`)は、R4H #550 の取り込みで `native/` の製品のソースが変わったので、この物に置き換えた。

| `plugins/dev-workflow/bin/dev-workflow/` 内のファイル | 権限 | 大きさ | SHA256 |
|---|---|---|---|
| `linux-x86_64/dev-workflow` | `0755` | 2,425,720 B | `4c9d55bdc742a386aca9796bbe6200ecdafd7ad2de52399761b1fe2dd933b77a` |
| `linux-arm64/dev-workflow` | `0755` | 2,036,056 B | `00bd7bbda0050c56e8c0dd9008f46baf9193e949a6920d00e9bec788da74c6aa` |
| `macos-universal/dev-workflow` | `0755` | 4,190,208 B | `0d004b41689c63b6a0e2f8a754efc48ea72cd69e1d64cbccc0270fabdf500bde` |
| `SHA256SUMS` | `0644` | 278 B | `bea652abb54b734a96aa08af975cdd3dcb973cbee210f79d1997ab383579cdde` |
| `build-info.json` | `0644` | 12,770 B | `310d3bd98ed84bf146fc0e8a0c5a27a33e0d311a1366a942e199765f52388be8` |

| 出所の記録 | 値 |
|---|---|
| ソースの commit | `dd43985ae360115ae191e6362544bad3897e108d` |
| `native/` のソース入力の SHA256 | `edfbae69ae8e0ed9bc63bb8291e91acdf31b34e382520697131a0244e1bfe813`(取り込んだ後の作業ツリーで `source_input_hash.py` を流した値と同じ) |
| `native/Cargo.lock` の SHA256 | `de49321f39814160446e77b1b7068d7b962dc58265ae6fc1f3ac7129b0faf211` |
| `rustc` | `rustc 1.99.1 (58cf8f9c3 2026-10-13)` |
| `native-dist.tar` の SHA256 | `e07046873651c44605b4e3128f8795e38465261139918eea57783cf3b612380b` |

- 3本の合計は 8,651,984 B で、段階 1b(1,834,576 B)より 6,817,408 B 増えた。Mac共通は 4,190,208 B で、新しい読み込み器の上限 8 MiB(8,388,608 B)以下である(Q1 の条件)。
- guardの観測1回の量と時間(完了条件10。2026-11-28・この作業機。前に取り込んだ物で測った。今回の3本も大きさは同じ):
  - 取り込んだ後のプラグインのファイルは114個・13,065,852 B(`__pycache__`を除く)。観測1回で数える量の最大は、その3倍(配布元・導入先・marketplaceの配布元)の39,197,556 B(37.38 MiB)で、48 MiB以下(全体の上限64 MiBまで26.62 MiBの余裕)である。
  - 専用の`CLAUDE_CONFIG_DIR`へ実際に導入し、その一覧(dev-workflowの1行)を`--inventory`に渡した`bootstrap`の後の`verify`は、Rustが0.199秒(起動の後の最初)・0.193秒・0.158秒、旧Pythonが0.180秒・0.245秒・0.254秒だった(`bootstrap`はRust 0.614秒・旧Python 0.556秒)。どれも7.5秒以下である。実行ファイルを含む木は2つ(この導入では、marketplaceの配布元が配布元と同じリポジトリ)。
- CIのジョブの時間(run 46266768677。UTC)。上限は `d2` が150分、`d2-universal` が90分である。`distribution` は 17:16:14〜17:16:51(37秒)だった。前に取り込んだ物の run 46239619366 では、4本が9分49秒〜15分38秒だった。

| ジョブ | 時間 | 上限との余裕 |
|---|---|---|
| `d2 (linux-x86_64)` | 14:17:45〜14:29:28(11分43秒) | 138分17秒 |
| `d2 (linux-arm64)` | 14:20:02〜14:35:07(15分5秒) | 134分55秒 |
| `d2-universal (macos-arm64)` | 16:44:36〜16:53:40(9分4秒) | 80分56秒 |
| `d2-universal (macos-x86_64)` | 16:21:41〜16:37:44(16分3秒) | 73分57秒 |

#### 流し方

リポジトリ直下から流す。配る実行ファイルは、リポジトリの`plugins/dev-workflow/bin/dev-workflow/`のものを`SHA256SUMS`で照らして使う(`DEV_WORKFLOW_TEST_NATIVE_BINARY`を使うのは`check_d2.py`だけ)。

```bash
python3 -B scripts/run-loop-selftest.py --engine rust                 # rust の単位(全節)
python3 -B scripts/run-loop-selftest.py --engine rust environment link  # 選んだ節だけ
python3 -B scripts/run-tests.py test_loop_startup.py test_native_mixed_state.py test_native_launch.py test_setup.py
python3 -B scripts/check_dist_launch.py --root .
python3 -B scripts/check_plugin_install.py --root .
```

- 全回帰テスト(`run-all.py`)は、legacyとrustの両方の単位を流す。結果の行は7行(`結果(run-loop-selftest.py の rust の分)`を足した)。
- 全回帰テストの全体の時間は 969.2 秒だった(2026-11-29・段 B〈D2 の 2 つ目の作業。`loop.sh`・検査・文書を変え、配る実行物を取り込んだ〉の作業ツリー〈基準 `4b6ec04`〉・容器の入口・使い回しなし)。1,800 秒(容器の入口の上限 3,600 秒の半分。超えたら流す節を絞るかを決める値)を下回った。`結果(` の内訳の行は控えていない。
- 2026-11-28の作業の途中の試し(手元で作った実行ファイルを検査用のコピーにだけ置いた。合格には数えない。配る実行物を取り込んだ後に流し直して記録する):
  - D2の確かめを足す前のrustの単位: PASS 3614件・FAIL 1件(stopsの`setup.sh --copy`の治具。上のとおり直した)・`-j 5`で1048.5秒。
  - D2の確かめを足した後(legacyとrustを`-j 4`ずつ同時に流した。load の平均 30〜80): legacyの単位はPASS 3615件・FAIL 0件・2111.4秒(`python3`の包みの記録の確かめも合格)。rustの単位はPASS 3733件・FAIL 1件・2100.2秒。
    - 落ちた1件は、killの節の`KILL(longsleep): イテレーションが始まらない`(背景の`loop.sh`がイテレーションを始めるのを30秒待つ確かめが、混んだ機械で時間切れになった)。killの節だけをrustで流し直すと、PASS 76件・FAIL 0件(legacyと同じ件数)だった。
    - 節ごとの確かめの数は、killの節を除き、rustから足した件数を引くとlegacyと同じだった。「D2: 」の確かめの件数は表と同じだった。
    - この試しは、上の3件(legacy)と`bin`の無い配置の置き換えを足す前のものである。

#### 負荷の下の確かめ(#532 の決まり)

D2で足したか直した「プロセスと時間を扱う自己検査」を、`scripts/stress-tests.py`で負荷の下で何度も流した。7回の呼び出しの全部で、失敗は0回だった。

- 流した日と環境: 2026-11-29・この作業機(Linux x86_64・16 CPU)・Python 3.10.12・作業ブランチの先頭 `06af063`(main `047c060` を取り込んだ後)。
- 混み: 全担当の決まり(2026-11-28 12:05)の上限の、同時8・負荷8にした(#532 の例の同時16・負荷16より軽い)。機械全体で同時に1本だけ流し、始めと終わりを共有の記録に書いた。
- 上限: 1回の上限は300秒(`--timeout 300`)。1回の呼び出しは15分(`timeout 900`)までにし、収まらない見込みのものはクラスごとに分けた。
- コマンド(リポジトリ直下から): `python3 -B scripts/stress-tests.py --repeat <回数> --jobs 8 --load 8 --timeout 300 <名前…>`

| 呼び出し | 名前(`scripts`の下のunittestの名前) | 回数 | 失敗 | 時間(1回の平均) |
|---|---|---|---|---|
| 1 | `test_loop_startup.NativeLoaderTests`(14件)・`test_native_mixed_state`(1件)・`test_setup.SetupTests.test_rust_loop_path_runs_from_the_held_copy_after_copy_and_link_installs`・`test_run_loop_selftest.RunLoopSelftestTest`のrustの5件(`test_rust_engine_`で始まる3件・`test_legacy_only_sections_are_not_run_in_the_rust_unit`・`test_compare_engines_counts_added_and_removed_checks`) | 200 | 0 | 149.0秒(6.0秒) |
| 2 | `test_native_launch.NativeLaunchMockTest`(32件。全場面で`native_check`との判定の比べを足した) | 100 | 0 | 355.7秒(27.6秒) |
| 3 | `test_loop_startup.HookStaysLegacyTests`(1件) | 100 | 0 | 393.1秒(30.4秒) |
| 4 | `test_loop_startup.StartupShellTests.test_compared_record_replacement_cannot_become_the_next_baseline`(差し込む所を2つに直した) | 100 | 0 | 730.4秒(56.5秒) |
| 5 | `test_check_dist_launch.DistLaunchTest`(24件。旧版の使い方を作る準備と、3コマンドの2件を足した) | 100 | 0 | 698.2秒(54.0秒) |
| 6 | `test_run_all.RunAllTest`(29件。治具にrustの単位の表を足し、結果の行を7行に直した) | 100 | 0 | 262.7秒(20.3秒) |
| 7 | `test_run_all.RunAllReuseTest`(29件。同じ) | 100 | 0 | 467.0秒(36.2秒) |

- 選び方: D2の差分で足したか直したテストのうち、子のプロセスを起こすか、時間の上限か信号を扱うものを選んだ。
- 選ばなかったもの:
  - 子を起こさない確かめ: `test_native_distribution.py`の`NativeD2DistributionTest`・`test_run_loop_selftest.py`の`RustTableTest`・`test_native_s2e.py`・`test_pr_procedure.py`・`native/ci/scripts/test_native_ci.py`のD2の分(`build.py`の呼び出しを模擬で置き換える)。
  - 期待の値だけを直した`test_check_plugin_install.py`と、注記だけを直した`native/ci/test_diff_snapshot.py`。
  - 比較器(`check_d2.py`・`check_s2e.py`・`check_loop_state.py`)はCIの比較で流れる物で、自己検査ではない。
- どれも新しく足したか、D2で期待を直したテストなので、#532のような「移す前のコード」と同じ混みで比べることはしていない。

### D3の検査

#626(D3)で配る`implement-guard`と`diff-snapshot`を検査する。設計は [docs/design.md](design.md#diff-snapshotとimplement-guardの配布d3)、CIの必須ジョブは [native/ci/README.md](../native/ci/README.md#d3の必須比較配る実行ファイル) にある。

| 検査 | 置き場 | 確かめること |
|---|---|---|
| 入口を経た形の比較 | `native/ci/check_d3.py` | 旧版の直接の起動と、`launch.sh`(未設定・`legacy`・`rust`)を、一時コピーで比べる。終了値・標準出力・標準エラー・作った物・子の環境変数・プロセス番号を見る。群ごとの件数は下の表 |
| `implement-guard`の比較 | `check_implement_guard.py`・`check_implement_guard_take.py`・`check_implement_guard_compare.py`の`--product` | 今までの比較を、配る実行ファイルの`dev-workflow implement-guard`で流す |
| `diff-snapshot`の比較 | `check_diff_snapshot.py --product` | 今までの全件を、配る実行ファイルの`dev-workflow diff-snapshot`で流す |
| 起動の検査 | `scripts/test_native_launch.py` | 入口の誤りの場面・閉じた標準出力と標準エラー・利用者がexportした名前 |
| 配布と導入 | `scripts/check_dist_launch.py`・`check_plugin_install.py`・`test_setup.py`・`test_native_distribution.py` | 配った物と導入した先で、2つのコマンドが動く。旧版の2本のSHA256が変わっていない。#574の3つの入力が直っている |
| 混在 | `scripts/test_native_mixed_state.py` | 旧版の`take`の記録をRustが使え、逆も使える。`--precheck`の承認の値が両方の版で同じ |
| 許可 | `scripts/test_loop_permission.py`・loop-selftestの`perm` | 無人ループの許可の判定が、旧版の起動の形と新しい形で同じ |
| 配る大きさ(#642) | loop-selftestの`binsize`・`test_host_check.py`・`test_native_distribution.py` | 3本が1本8 MiB(配れる上限)でも、無人ループの証明と`--dry-run`が最後まで通る。3本のほかが4 MiB、3本が16 MiBを超えれば止まる。配布物の全部のファイルが、無人ループの読める上限の中にある |
| 入口を経たselftest | `scripts/selftest-via-launch.sh`・`.tsv`と`run-all.py`の`launch-unset:`・`launch-rust:`の単位 | 2本のselftestを、入口を経て未設定と`rust`で流す。落ちる確かめは、理由と一緒に`.tsv`に固定し、過不足があれば不合格にする |

```bash
export DEV_WORKFLOW_TEST_NATIVE_BINARY=<配る実行ファイルの絶対パス>
python3 -B native/ci/check_d3.py --parallel         # 全部の群を、組に分けて並べて流す。--only <群> は終了コード 3 で、合格に数えない
python3 -B native/ci/check_implement_guard.py --product --scope full
python3 -B native/ci/check_implement_guard_take.py --product --scope full --require-strace
python3 -B native/ci/check_implement_guard_compare.py --product --scope full --require-strace
python3 -B native/ci/check_diff_snapshot.py --parallel --product --report <記録の絶対パス>
python3 -B native/ci/check_d3_mutations.py          # わざと壊した版の確かめ(手元だけ)
```

- Pythonは3.10.11(PyYAML 6.0.3)で、`PATH`の`python3`も同じ物にする。旧版が`PATH`の`python3`を起動するためである。`umask 022`・root以外で流す。
- 範囲`full`は、基準の版(Ubuntu 24.04)で流す。`diff-snapshot`の比較は、git 2.45以上・`git-lfs`・型検査の記録も要る([S3Dの比較](#s3dの比較))。

#### `check_d3.py`の群と件数

| 群 | 件数 | 確かめること |
|---|---|---|
| `e1` | 90 | 未設定と`legacy`が、旧版の直接の起動と同じ |
| `e2` | 64 | `rust`が、認めた差のほかは旧版と同じ。消えた作業場所の20件(`PWD`の有無)を含む |
| `e3` | 294 | 標準入出力を閉じた7通りと、閉じていない出力先の6通り(通常のファイル・追記・`/dev/null`・`2>&1`・ソケット・端末。止まらないこと)。標準入力だけを閉じた形は、全部の場面で比べる。`rust`は、標準出力か標準エラーが閉じていれば終了1で、道具を起動せず、何も作らない |
| `e4` | 60 | `SIGPIPE`の受け継ぎと、読み手が閉じたときの終わり方。Macの旧版だけが残す作りかけの物は、決めた場所だけを認める |
| `e5` | 74 | 設定しない人に変わる7つのうちの4つ(変数・`BASH_ENV`・消えた作業場所・起動時の表示) |
| `broken` | 12 | 壊れた配布物で、旧版へ切り替えずに止まる |
| `yaml` | 3 | #574の3つの入力 |
| `selftest` | 10 | 比べる仕組み自身の確かめ |

#### 製品の形で流さない件数

- 標準入出力を閉じて直接起動する比較は、製品の形では流さない。製品は入口が先に止める前提で、`check_d3.py`の`e3`が入口を経た形で比べる。検査専用の実行ファイルでは、今までどおり流す。
- 件数は固定し、変われば失敗にする: `check_implement_guard.py` 16件・`check_implement_guard_compare.py` 24件(`check_implement_guard_take.py`には閉じた起動の比較が無い)・`check_diff_snapshot.py` 45件(`fd` 36・`output-faults` 9)。

#### 流した記録(2026-12-31)

- 環境: 作業機(Linux x86_64・16 CPU)の容器(Ubuntu 24.04・bash 5.2.21・git 2.43.0。`diff-snapshot`とreftableの3項目はgit 2.56)・Python 3.10.11。
- 対象: 作業機で作ったx86_64の実行ファイル(3,110,056バイト)。CIで作った配布物ではない。

| 検査 | 結果 | 時間 |
|---|---|---|
| `check_implement_guard.py --product` | 旧版と比べた617件・不一致0件 | 449.6秒 |
| `check_implement_guard_take.py --product` | 旧版と比べた880件・問題0件 | 1,321.4秒 |
| `check_implement_guard_compare.py --product` | 旧版と比べた2,898組・問題0件。reftableの3項目は、git 2.56で別に流して12組・失敗0件 | 2,716.5秒 |
| `check_diff_snapshot.py --parallel --product` | 外部比較225件・追加1,167件・旧assertion 926件・点検(群`review`)68件など。不一致0件 | 450.7秒 |
| `check_d3.py` | 1回の通しで571項目が合格 | 431.2秒 |

- 上の3つの`check_implement_guard*.py`は並べて流したので、時間は単独で流すより長い。
- `check_diff_snapshot.py`の行は、#628の直しの後に流し直した結果である(実行ファイルは3,110,056バイト)。ほかの4行は、直す前の実行ファイルの結果である。#628で変えたのは`diff-snapshot`のソースだけである。
- 負荷の下の確かめ(容器ではなく作業機。bash 5.1.16): `check_d3.py --only e4`を、8本ずつ同時に合わせて104回流し、失敗は0回だった(719秒)。`diff-snapshot`の子の待ちの単体の検査も100回流し、失敗は0回だった。
- Mac・arm64と、CIで作った配布物での比較は、次の「配る実行物の出所(D3)」に書いた。

#### 配る実行物の出所(D3)

配布元は [Native CI run 53190094654](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/53190094654) の `native-dist.tar`(成果物の番号 18437785536・attempt 2)である。ソースは task/release-stage3 の `1a9db057593441f197ed657055933fa97cc2c1aa`。5 ファイルを同時に取り込み、手元で作ったファイルは混ぜていない。`SHA256SUMS` との照合に通ることと、ソース入力の SHA256 が作業ツリーの値と同じことを確かめた。
- 必須ジョブの結果: 114 ジョブすべて成功した。1 回目の `s3d (macos-arm64)` だけは、機械の割り当てに失敗して手順が 1 つも始まらなかったので、run の完了後に、失敗したジョブだけを流し直した(attempt 2)。

| `plugins/dev-workflow/bin/dev-workflow/` 内のファイル | 権限 | 大きさ | SHA256 |
|---|---|---|---|
| `linux-x86_64/dev-workflow` | `0755` | 3,118,248 B | `d0b3737bfd0d3a272a7c2c5e2c9f9f61efe20769fd051467ac2ec67af06a77b1` |
| `linux-arm64/dev-workflow` | `0755` | 2,626,192 B | `c9594cf23c1b156f198efa45b48ac8e5675d021f2febf380548a1510da201e0c` |
| `macos-universal/dev-workflow` | `0755` | 5,444,192 B | `b2e931791db42f3319c6c0865fd0e43ce95d68450cf4ad2b9527c99b92d43f6d` |
| `SHA256SUMS` | `0644` | 278 B | `7c9b6161066df6ce4fee61c49ad98ad75209c9c185322b82cd18eb140ac21bff` |
| `build-info.json` | `0644` | 13,362 B | `240e59a7833e47eb62492062f5607b9d4b81bf14b6053b1a4a7c7e7203330e47` |

| 出所の記録 | 値 |
|---|---|
| ソースの commit | `1a9db057593441f197ed657055933fa97cc2c1aa` |
| `native/` のソース入力の SHA256 | `fe9555440fd9f86d70b01ff8a0ffe46fe2139d6cd9df5d207893578bc4712756` |
| `native/Cargo.lock` の SHA256 | `de49321f39814160446e77b1b7068d7b962dc58265ae6fc1f3ac7129b0faf211` |
| `rustc` | `rustc 1.99.1 (58cf8f9c3 2026-10-13)` |
| `native-dist.tar` の SHA256 | `94fc6500aff067874a9d8dbc65a57807018a3158257b5b07f437506ca58a9860` |

- 3 本の合計は 11,188,632 B で、4.56.0(8,651,984 B)より 2,536,648 B 増えた。Mac 共通は 5,444,192 B で、読み込み器の上限 8 MiB(8,388,608 B)以下である。
- 取り込んだ後のプラグインのファイルは 114 個・15,663,360 B(`__pycache__` を除く)。設定とスクリプトの比較 1 回で数える量の最大は、その 3 倍の 46,990,080 B(44.81 MiB)で、上限の 128 MiB まで 83.19 MiB の余裕がある。
- この CI で、配る物と同じ実行ファイルを 4 種類の機械で旧版と比べた。全部合格した。

| ジョブ | 比べた物 | 時間 |
|---|---|---|
| `d3-guard (linux-x86_64)` | `implement-guard` の比較器 3 本と `check_d3.py` | 58分29秒 |
| `d3-guard (linux-arm64)` | 同じ | 73分26秒 |
| `mac-intel-tools-4`(`d3-guard-universal`) | 同じ(Mac 共通の実行ファイル。比較の範囲は `signed`) | 23分53秒 |
| `mac-apple-tools-1`(`d3-guard-universal` を含む 4 組) | 同じ(Mac 共通の実行ファイル。比較の範囲は `signed`) | 29分21秒 |
| `d3-snapshot (linux-x86_64)` | `check_diff_snapshot.py --product` の全件 | 15分29秒 |
| `d3-snapshot (linux-arm64)` | 同じ | 9分20秒 |
| `d3-snapshot-universal (macos-x86_64)` | 同じ(Mac 共通の実行ファイル) | 61分46秒 |
| `d3-snapshot-universal (macos-arm64)` | 同じ(Mac 共通の実行ファイル) | 24分32秒 |

#### 旧版との時間の比べ(2026-12-31)

11回ずつ流した中央値である(`--print-exclude-ere`などの速い3つは300回ずつも流した)。測定は1回で、機械が違えば値も変わる。

| 操作 | 旧版 | Rust |
|---|---|---|
| `implement-guard take` | 3,047ミリ秒 | 391ミリ秒 |
| `implement-guard compare` | 2,319ミリ秒 | 112ミリ秒 |
| `implement-guard config-check` | 1,116ミリ秒 | 36ミリ秒 |
| `diff-snapshot`の生成 | 3,657ミリ秒 | 1,094ミリ秒 |
| `diff-snapshot --precheck` | 418ミリ秒 | 37ミリ秒 |
| `diff-snapshot --print-exclude-ere` | 8.3ミリ秒 | 9.8ミリ秒 |

- 大きさ優先(`opt-level = "s"`)のx86_64は3,110,056バイト、前の設定(`3`)では3,814,568バイトだった。ほかの操作も含めて、大きさ優先で1割を超えて延びたのは、11回ずつの測定の`loop-state state-digest`(2.0→2.2ミリ秒・1.14倍)だけである。300回ずつ2度流し直すと、1.02倍と1.00倍だった。

### Git 設定の観測を移行へ引き継ぐテスト(#283)

[Issue #283](https://github.com/Yuki-Maeda-valour/workflow/issues/283)は、[Rust 移行計画 #400](https://github.com/Yuki-Maeda-valour/workflow/issues/400)の段階 2 に渡す入力と性質を固定する。
製品の `loop-state.py` は変えない。廃止済みの #246・#282 の分割計画は再開しない。
Rust 版の実装と比較は、この確認に含まない。

- `scripts/test_loop_state.py` の既存 `LoopStateTest` の 57 メソッドは維持する。
- 新しい `ConfigSnapshotContractTest` の 8 メソッドは、実物の Git とファイルを使う。
- 新規分は Git の初期化前から `HOME`・`XDG_CONFIG_HOME`・global 設定を一時フォルダへ向け、system 設定を無効にする。継承した `GIT_*` を外す。
- 環境、時計、包んだ関数は、例外が起きても元へ戻す。既存クラスの準備や期待値は変えない。

| 確かめる性質 | 既存の確認 | 追加する確認(`test_config_snapshot_` から始まるメソッド) |
|---|---|---|
| 保存済みの設定を通常 Git より前に拒否 | `test_held_global_config_link_is_checked_before_normal_git_discovery` と、保存済み候補・管理先・各作業場所の事前検査 | 同じ入力は増やさない |
| 根と有効な include を実効 Git より先に読む | 通常 include、条件付き include、同じ実体と別親の正常例 | `orders_reads_conditions_rechecks_and_candidates`。必要な前後関係と、全出典の再検査後に候補を調べる順序 |
| 後方の local remote で条件が有効になる | `test_hasconfig_uses_later_local_remote_and_boolean_without_value_is_normal` | `drains_nested_hasconfig_queue`。global → A → B と、処理中に増えた条件も末尾まで読むこと |
| 循環を実効 Git より前に拒否 | 同じ実体でも別の親なら循環としない正常例 | `rejects_normal_and_deferred_cycles_before_effective_git`。通常 include と、遅れて有効になる条件の循環 |
| 処理量の上限 | refs、Git 出力、フォルダ列挙、全体の項目・総量・1 ファイル上限 | `passes_same_budget_through_every_phase` と `keeps_callers_item_and_byte_consumption`。同じ `Budget` と事前消費の維持 |
| 時間の上限 | 制限値を渡す既存の実行 | `keeps_callers_deadline_at_late_phases`。実効 Git の直前・直後・候補の直前で、呼出し元の期限を超えれば拒否 |
| 読み取り後の変更 | 設定リンクの差替え、実行間の基準更新、読み取り中の変更 | `rejects_origin_change_after_effective_git`。実効 Git の直後に include を変えると拒否 |
| 返す値 | スナップショットの安定性と出典を含むこと | `returns_exact_values_and_ordered_candidates`。3 項目、実効設定の SHA256、出典のパス順、候補の種類・存在/不在・順序 |

追加した順序の確認は `config_snapshot` の中に限る。
保存済み状態を使うときは、その前に候補と出典を照らし合わせる。
`snapshot` 全体の最初の Git と、`config_snapshot` の根の取得を混同しない。

- SHA256 の期待値は、包んだ元の Git が返した生バイトから独立に計算する。製品の返却値から正解を作らない。
- 処理量の境界は同じ一時入力で実測する。固定した一時パスの長さや機械ごとのバイト数は期待にしない。
- 期限の検査は製品が参照する時計だけを差し替える。Git やテスト実行側の時計は変えず、長い待機もしない。
- 再検査の対象は候補の根に含まれない include とする。再検査を外した不具合を、最後の候補検査が偶然拒否しないようにする。
- 静的な循環を最初から置くと、Git 自身が `--no-includes` や `--file` の起動準備で先に拒否する。
  - Python 内部の循環判定には、既知の include を `safe_config_file` が読む間だけ実ファイルへ循環の辺を書く。
  - 元の関数が保持したファイル記述子(開いた実体への参照)から解析した直後に、`finally` で元の入力へ戻す。返る行や製品の辞書は加工しない。
  - 次の Git は非循環の実ファイルを読み、製品は実際に解析した辺から循環を検出する。循環を外した同じファイル構成は成功する。
  - 循環の検査を外すと、実効 Git の呼出しへ到達した時点でテストを失敗にする。後の再検査の不一致は、この検出の根拠にしない。

#### 独立コピーに不具合を入れる確認

```bash
python3 -B scripts/run-tests.py test_loop_state.py
python3 -B scripts/check_loop_state_mutations.py
```

`check_loop_state_mutations.py` は元の新規 8 件と無変更コピーの成功を確かめる。
続いて、元と書込みを共有しない新しいコピーを作り、次の 7 種類・10 件を 1 件ずつ検査する。

| 種類 | コピーへ入れる不具合 | 必須の失敗理由 |
|---|---|---|
| 順序 | 実効 Git を探索より前へ移す | `CONFIG_ORDER`。有効な出典の読取より先に実効 Git が始まった |
| 待ち行列 | 開始時の要素数だけで処理を終える | `CONFIG_QUEUE`。B が実効出典に現れたのに事前検査されなかった |
| 共有上限 | 途中で `Budget` を新しく作る | `CONFIG_BUDGET_ID`。呼出し元の入れ物ではなくなった |
| 期限 | 途中で期限を 60 秒延ばす | `CONFIG_DEADLINE`。期限超過なのに拒否されなかった |
| 循環 | 遅れて有効になった辺の循環検査を削る | `CONFIG_CYCLE`。実効 Git の呼出しへ到達した |
| 再検査 | 実効 Git 後の出典の再検査を削る | `CONFIG_RECHECK`。変更後なのに拒否されなかった |
| 返す値(4 件) | キー変更、SHA256 変更、出典の逆順、不在候補を存在へ変更 | `CONFIG_KEYS`・`CONFIG_DIGEST`・`CONFIG_ORIGINS_ORDER`・`CONFIG_CANDIDATES` の各検査失敗 |

- 差替え場所は 1 か所に限る。0 か所や複数なら止める。
- テスト名、検査失敗の印、実行件数、終了コードを確認する。構文エラー、読み込み失敗、検査の省略、時間切れは成功と数えない。
- 各行の JSON に、元とコピーの SHA256、テストの SHA256、失敗した検査、終了コード、所要時間を残す。
- 最後に元の製品の内容とモード、テストの内容が不変かを確かめる。一時コピーは処理を終えたら片付ける。
- この入口は開発者が明示して実行する。`run-all.py` による新規 8 件の通常実行とは分ける。

#### 段階 2 で使う範囲

- 同じ include 構成、条件、変更の時点と、成功値・拒否・外部から指定した処理量と時間の上限を引き継ぐ。
- Python の関数名、オブジェクトの同一性、工程別の消費数、循環を投入する内部の時点は、Python 内部だけの観察である。Rust へ同じ構成を要求しない。
- 独立コピーでは絶対パス、`dev`・`ino`・時刻が異なる。実効 Git の出力に出典パスを含むため、`effective_sha256` も単純一致できない。
- 比較時は同じ入力場所を使うか、値ごとに根拠がある対応を設計する。出力全体の一括正規化や広い差分許可で、安全の確認を消さない。
- 今回の成功だけで Rust 版との同等性を確認したとは扱わない。
- #448 側と全回帰テストを同時に流さない。公開前は管理担当が実行権を確認し、確認済みの commit を指定して全回帰テストを流す。

### CI の Rust の入れ直し(#509・#523)

- CI の Linux arm64 の機械(`ubuntu-24.04-arm`)で、`build.py prepare` の `rustup toolchain install 1.99.1` がときどき失敗していた。
  - 記録の行は `info: recovering from a partially installed toolchain` の後に、`error: failed to install component: 'clippy-preview-aarch64-unknown-linux-gnu', detected conflict: 'bin/cargo-clippy'`(run 45094423658・job 137431062394)。
  - 起きたのは、2026-11-12〜11-23 に少なくとも 12 回と、2026-11-24 の 1 回。#509 の調べの範囲では、すべて Linux arm64 のジョブだった。2026-11-25 には Mac arm64 でも出た(下の #523 の記録)。
- rustup 1.29.3 のソースでは、この行は、入れた部品の一覧(`lib/rustlib/components`)が空なのに、前の設定(`multirust-config.toml`)が部品を持つときに出る。一覧に無い部品のファイルは消さないので、残ったファイルが入れ直す部品とぶつかる。
- 手元の使い捨ての `RUSTUP_HOME`(x86_64・rustup 1.29.3)で、1.99.1 を入れた後に `components` を空にし、`multirust-channel-manifest.toml` と `update-hashes/<名前>` を消すと、同じ形で失敗した(`detected conflict: 'bin/cargo-fmt'`。ぶつかるファイルは、先に届いた部品で変わる)。
- 直し(`native/ci/build.py` の `prepare`): CI の機械(`GITHUB_ACTIONS` が `true`)で、入れる前に `rustup --version` と `rustup toolchain list` を流す。1.99.1 があれば、状態の 1 行を出してから `rustup toolchain uninstall 1.99.1` を流す。
  - どれも `RUSTUP_AUTO_INSTALL=0` とリポジトリ直下で流す。手元で確かめると、`native/` の中では、一覧のコマンドも `native/rust-toolchain.toml` の道具を入れ直そうとして、同じぶつかりを起こした。
  - 同じ手元の状態で、直した関数の後の `install` は終了コード 0 で終わり、`rustfmt`・`clippy` が入った。
  - #509 では CI の Linux arm64 だけに当てた。#523 で、CI の 4 機種に広げた(下の記録)。
- 機械に入れかけの 1.99.1 がある理由は未確認。次に当たったとき、CI の記録の次の 2 つで調べる。
  - `rustup --version` の出力。
  - 状態の 1 行(`components` の状態・`multirust-config.toml` の部品の名前・`bin/cargo-clippy` と `update-hashes/<名前>` の有無・3 つの更新時刻〈UTC〉)。
- テスト: `native/ci/scripts/test_native_ci.py` の `BuildTests` に 6 件を足した。`build.py test` は 183 件から 189 件になり、`GITHUB_ACTIONS=true` を付けても通る。main の版の `build.py` では、並びが変わらないことのテストを除く 5 件が落ちることを確かめた。

#### CI の Mac arm64 でも出た(#523・2026-11-25 の記録)

- CI の Mac arm64 でも同じ形で失敗した(Native run 45539632217 の attempt 1・`verify-universal (macos-arm64, macos-15)`・job 138981770435)。流し直した attempt 2 では合格した。
  - 記録の行は `info: recovering from a partially installed toolchain` → `info: removing previous version of component …`(`rustc`・`cargo`・`rust-std`・`rust-docs`・`rustfmt`・`clippy`)→ `error: failed to install component: 'clippy-preview-aarch64-apple-darwin', detected conflict: 'bin/cargo-clippy'`。
  - 前に入れかけた物の設定に `rust-docs` があった。このリポジトリは `minimal` の profile で入れるので、`rust-docs` を入れない。入れかけの物は、このリポジトリの工程の外で入ると推測する(未確認)。
- 直し(#523): 消す処理を呼ぶ条件を、`GITHUB_ACTIONS` が `true` の CI の 4 機種にした。手元の機械では、今までどおり消さない。消す処理の中身は変えていない。
  - x86_64 の 2 機種では、#509 の調べと run 45539632217 の記録の範囲で、この失敗を見ていない(ほかは未確認)。それでも外す根拠が無いので当てた。
  - 同じ run の x86_64 の 2 ジョブ(job 138980658435・138980658513)の `prepare` は `downloading 5 components` で、1.99.1 が無かった。無い機械で増えるのは、`rustup --version` と `rustup toolchain list` の 2 つの呼び出しだけ。
- テスト: `BuildTests` の `prepare` のテストを、4 機種で消す場合・Mac arm64 で飛ばす場合と止まる場合・手元の機械の 4 機種に直した。関数の数は同じで、`build.py test` は 198 件のまま。`GITHUB_ACTIONS` なしと `GITHUB_ACTIONS=true` の両方で通る。
  - 直す前の `build.py` では、3 つのテスト関数の 9 つの場合(`subTest`。1 つのテスト関数の中で分けて確かめる場合)が `AssertionError` で落ちることを確かめた(`FAILED (failures=9)`)。
  - わざと入れる誤り(変異)で確かめた: 条件から `GITHUB_ACTIONS` の確かめを外す(いつでも消す)と、`test_prepare_order_is_unchanged_outside_ci` の 4 機種が落ちる。
  - `GITHUB_ACTIONS` を決めずに `prepare` を呼んでいたテスト(`test_native_ci.py` 3 か所・`test_s3d_ci.py` 1 か所)は、`GITHUB_ACTIONS` を消してから呼ぶ。CI で `GITHUB_ACTIONS=true` のまま `build.py test` を流しても、確かめる中身が変わらない。

### Intel Mac の比較の道具の準備(#569)

- #603 から、Mac の `r4c`・`r4d3b`・`r4c-universal` は、`mac-intel-tools-1`・`mac-apple-tools-1` の手順として流れる。下は #569 のときの記録である。
- Native の CI の `mac-tools` のジョブが、Intel Mac の bash と GNU の道具を 1 回だけ用意する。`s3d`・`s3d-universal`・`r4c`・`r4c-universal`・`r4d3b`・`r4d4`・`r4d5`・`r4v`・`r4v-universal`・`r4m`・`r4m-universal` は、同じ run の成果物から受け取る(`r4d4`・`r4d5` は #486・#487、`r4v`・`r4v-universal` は #590、`r4m`・`r4m-universal` は #605 で足した。下の表と本数は、#569 のときの 5 つのジョブの記録である)。形・止まり方・流し直し・ジョブを足す手順は [CI の入口の説明](../native/ci/README.md#intel-mac-の比較の道具を-1-回だけ用意する569) にある。
- 理由: Homebrew に、Intel Mac 向けの出来上がった部品が一部しか無い。`bash`・`coreutils`・`openssl@4`・`readline`・`libunistring` の 5 つを、5 つのジョブがそれぞれソースから組み立てていた。

前と後の時間(Intel Mac。ジョブの全体は、機械の割り当ての待ちを含まない):

| ジョブ | 前: 道具の準備 | 前: 全体 | 後: 道具の準備 | 後: 全体 |
|---|---|---|---|---|
| `mac-tools` | — | — | 22.8 分 | 23.6 分 |
| `r4c` | 27.6 分 | 42.9 分 | 18.5 秒 | 16.5 分 |
| `r4d3b` | 約 23 分 | 31.1 分 | 15.8 秒 | 10.4 分 |
| `r4c-universal` | 21.0 分 | 28.2 分 | 未確認 | 未確認 |
| `s3d` | 22.6 分 | 98.4 分 | 未確認 | 未確認 |
| `s3d-universal` | 23.0 分 | 101.0 分 | 未確認 | 未確認 |

- 前は、Native の run 51951514854(`r4d3b` だけは run 51905877494)。後は、確かめ用の縮めた Native の run 52019874916(2026-12-27)で、`r4c` は事実を出す手順の 33 秒を含む。
- run 52019874916 は、元からつながった版を外す処理と、つないだ後の実体の確かめを足す前の版で流した。足した後の版の確かめは、[Issue #569](https://github.com/Yuki-Maeda-valour/workflow/issues/569) に記録する。
- 前は、5 つのジョブの準備の合計が約 117 分だった。後は、1 回の 22.8 分と、受け取りの 5 回になる。残りの 3 つのジョブは、PR の CI で確かめる。
- 比較の件数は、前と同じだった。`r4c` は、比較 2 回とも、旧版の固定期待の一致 385 件・Rust の固定期待の一致 403 件・不一致 0 件。`r4d3b` は、入力 367 件・不一致 0 件。
- 道具の版も、前と同じだった(bash 5.3.20・grep 3.12・coreutils 9.12_1・findutils 4.11.0)。
- 成果物は 43.9 MB(tar は 136.8 MB)で、道具のフォルダは依存を含めて 13 個である。
- 流し直しも、同じ run で確かめた。
  - 1 回目に `mac-tools` をわざと失敗させると、後ろのジョブは飛ばされた。失敗したジョブだけの流し直しで、全部が流れた。
  - 2 回目に Intel Mac の `r4d3b` だけをわざと失敗させると、次の流し直しは、前の回の成果物を使って合格した。
  - Linux x86_64 の `r4d3b` は、成果物を受け取らずに合格した(1.9 分)。
- 上限(分)は、`check_workflow.py` が確かめる。
  - `mac-tools` は 60。準備の最長 27.6 分の 2 倍(55.2 分)を、5 分単位に切り上げた。
  - `r4c` は 60 から 35 へ、`r4d3b` は 60 から 30 へ下げた。全機種の実測の最長(16.5 分・10.4 分)の 2 倍を、5 分単位に切り上げた。ただし、準備が延びる前の 30 分より短くしない。`r4d3b` の Linux arm64 は未測定である。
  - `r4c-universal`・`s3d`・`s3d-universal` は、受け渡しの後の全体をまだ測っていないので変えていない。
- `native.yml` のジョブの定義は 42 個、機種ごとに数えた実行は 124 個になった(2026-12-27 に数えた)。増えたのは `mac-tools` の 1 個だけである。必須のジョブの一覧(`REQUIRED_NATIVE_JOBS`)は 41 個のまま変えていない。`mac-tools` は、形の検査が別に確かめる。
- R4D-4(#486)の `r4d4` と R4D-5(#487)の `r4d5` も、受け取る側に足した(6 つ目と 7 つ目)。ジョブの定義は 44 個、機種ごとに数えた実行は 132 個、必須のジョブの一覧は 43 個になった(2026-12-27 に数えた)。
  - `r4d4` の道具の準備は、前は 22.5 分だった(run 51983331076)。受け取る形にした後の時間は、`r4d4`・`r4d5` とも未確認なので、上限は 90 分のまま変えていない。
- `review-agent`・`review-agent-universal`(#567)を足した後は、ジョブの定義が 46 個、機種ごとに数えた実行が 138 個、必須のジョブの一覧が 45 個である(2026-12-28 に数えた)。この2つと `implement-agent` の2つは、Homebrew の道具を使わないので、`mac-tools` を待たない。
- #603 の形に `r4d4`・`r4d5` を取り込んだ後は、ジョブの定義が 50 個、機種ごとに数えた実行が 95 個(うち Mac は 35 個)、必須のジョブの一覧が 49 個である(2026-12-29 に `native.yml` を数えた)。`r4d4`・`r4d5` はまとめず、4 機種とも 1 操作 1 ジョブで流す。
- 上の2つと R4K(#588)・R4V-1(#590)をまとめた後は、ジョブの定義が 51 個、機種ごとに数えた実行が 97 個(うち Mac は 35 個)、必須のジョブの一覧が 51 個である(2026-12-29 に `native.yml` を数えた)。`review-agent`・`review-agent-universal` の Mac の分は、このときは `mac-intel-8` と `mac-apple-3` で流した。
- R4X-5(#568)を足した後は、`review-agent` の 2 つを `mac-intel-9` と `mac-apple-6` に分けた。上限の合計が 360 分を超えたためである。ジョブの定義が 53 個、機種ごとに数えた実行が 99 個(うち Mac は 37 個)、必須のジョブの一覧が 51 個である(2026-12-29 に `native.yml` を数えた)。
- R4V-3(#592)で Intel Mac の `r4v` を 2 本、`r4v-universal` を 3 本に分けた後は、機種ごとに数えた実行が 102 個(うち Mac は 40 個)である。ジョブの定義と必須のジョブの一覧は変わらない(2026-12-30 に `native.yml` を数えた)。

### 配布しない PR で流す Mac の比較の効き目(#630)

`python3 -B native/ci/mac_scope.py plan --base <main> --head <PR の先頭> --table native/ci/mac_scope.json` を、過去の PR 5 件に当てた(2026-12-31)。
時間は計算である。run 52846096397 のジョブの時間を当てた。まとめたジョブは、準備の全部と、選んだ手順の時間を足した。

| PR | 流す比較(29 個中) | Mac の合計(全部なら 1,234 分) | 割合 |
|---|---|---|---|
| #598 | 5 個 | 318 分 | 26% |
| #604 | 2 個 | 207 分 | 17% |
| #612 | 全部 | 1,234 分 | 100% |
| #619 | 16 個 | 980 分 | 79% |
| #625 | 7 個 | 688 分 | 56% |

- #612 は、CI の流し方そのものを作り直した PR なので、全部になる。
- どの PR も、Mac の `build`・`quality`・`build-probe`・`combine` の時間を含む。
- D3 の比較(`d3-guard`・`d3-snapshot`)と R4P の比較(`r4p`)は、当時まだ無かったので、個数にも時間にも入れていない。
- CI での実測は未確認である。この仕組みが main に入った後の、最初の配布しない PR で測る。

検査は `native/ci/scripts/test_mac_scope.py` にある。`build.py test` が毎回流す。ネットワークは使わない。

- 計画・表の変更・中身の差・表とコードの照らし・ジョブの形・判定・飛ばしの伝わり方を確かめる。
- 手元で分けて流すときは、クラスの名前を渡す(例: `python3 -B native/ci/scripts/test_mac_scope.py ContentTests`)。

依存の読み取りは、cargo の依存の記録(`.d` ファイル)とも 1 回照らした(2026-12-31・Linux x86_64)。

- 製品・検査専用の入口・結合テストの 35 個で、cargo が挙げた `cli` のファイルと `#[path]` で読み込む `core` のファイルに、読み取りから漏れた物は 0 件だった。
- `platform` と、`core` のふつうのモジュールは、この照らしでは確かめていない。cargo は crate(Rust の部品の単位)の全部のファイルを挙げるので、比較ごとの使い方が分からないためである。
- Mac だけで組むファイルも、Linux の記録には出ないので確かめていない。

### CIの時間の記録(#603)

#603 は、`build` を分け、Mac の検査をまとめ、S3D の比較を同時に流した。形は [CI の入口の説明](../native/ci/README.md#ciのジョブの分け方とまとめ方603)、理由と見込みの表は [design.md](design.md#ciのジョブの分け方とまとめ方603) にある。

直す前の実測(run 52217449335。PR #598):

| 項目 | Mac Intel | Mac Apple |
|---|---|---|
| ジョブの件数 | 40 | 40 |
| ジョブの合計 | 694 分 | 365 分 |
| `build` の全体 | 82.5 分 | 42.8 分 |
| `build` の中の品質の検査 | 約 31 分 | 約 11 分 |
| `build` の中の 2 回のビルド | 7.7 分 | 3.4 分 |
| `build` の中の旧版との比較 | 約 41 分 | 約 28 分 |

- Mac Apple の 365 分は、機械の割り当てを 15 分待って止まった 1 件を含む。この 1 件では、検査は動いていない。
- S3D の比較の秒は、次のとおりだった(同じ run)。

| 機種 | `s3d` | `s3d-universal` | 2 つの比 |
|---|---|---|---|
| Mac Intel | 5,443 秒 | 4,005 秒 | 1.36 倍 |
| Mac Apple | 2,198 秒 | 1,833 秒 | 1.20 倍 |

- 2 つのジョブは、同じ場面を比べる。ただし、実行物(CPU ごと / 署名後の Mac 共通)と機械が違う。差は 1.36 倍・1.20 倍だった(原因は未確認)。
- だから、S3D の倍率は、別の run の秒とは比べない。同じ機械で、同時に流す形(`--parallel`)と順番の形(引数なし)を続けて流して比べる。
- Mac は、同時に 5 台まで動く。

直した後の値:

- S3D の比較(手元の計算): 同時に流す側の 469 秒が 2.3 分の 1 になり、順番に流す側の 369 秒は変わらない。全体では約 1.5 倍の速さになる。Mac の倍率ではない。
- 新しい 3 つの操作の Mac Intel の見込み(計算): `build-only` 約 9 分・`quality` 約 32 分・`build-probe` 約 43 分。
- S3D の実測は、次の表のとおりである。どれも、同じ機械で 2 つの形を続けて流した。

| 機械 | 順番の形 | 同時に流す形 | 倍率 | 同時に流す側の群だけ |
|---|---|---|---|---|
| Mac Apple(CI。Apple M1 の仮想機械・CPU 3 個・同時に 3 組) | 2,086.5 秒 | 1,454.7 秒 | 1.43 倍 | 583.1 秒(順番の形では約 1,266 秒) |
| Mac Intel(CI。Intel Core i7-8700B・CPU 4 個・同時に 4 組) | 4,982.7 秒 | 3,345.0 秒 | 1.49 倍 | 1,469.3 秒(順番の形では約 3,166 秒) |
| 参考: 基準の容器(Ubuntu 24.04・CPU 16 個・同時に 4 組) | 968.4 秒 | 585.4 秒 | 1.65 倍 | 157.6 秒 |

- Mac Apple の値は、run 52309967857 の物である。レビューの指摘を直す前の比較器で測った。
  - 件数・番号・未実施 180 件は、2 つの形で同じだった。
  - 組の秒: `profile-1` 269・`profile-2` 339・`profile-3` 275・`profile-4` 314・`raw-env` 244・`small` 79。
- 基準の容器の値は、参考の値である。横でほかの検査が動いていた。件数・番号・未実施・版に依る欄は、2 つの形で同じだった。
- Mac Intel の値は、run 52307330842 の物である。レビューの指摘を直す前の比較器で測った。
  - 件数・番号・未実施 180 件は、2 つの形で同じだった。
  - 組の秒: `profile-1` 814・`profile-2` 979・`profile-3` 823・`profile-4` 959・`raw-env` 655・`small` 195。
- 参考: 決めた条件(Mac で 1.3 倍以上)には、2 機種とも届いた。

分けた 3 つの操作の実測(検査の手順だけの秒。run 52479402966・2026-12-29):

| 操作(上限) | Mac Intel | Mac Apple |
|---|---|---|
| `build-only`(20 分) | 412 秒(上限の 34%) | 179 秒(上限の 15%) |
| `quality`(65 分) | 1,769 秒(上限の 45%) | 下の PR #612 の実測を見る |
| `build-probe`(90 分) | 2,526 秒(上限の 47%) | 下の PR #612 の実測を見る |

- `build-only` は、別の run 52494104951 では Intel 639 秒(上限の 53%)・Apple 281 秒(上限の 23%)だった。

まとめたジョブの実測(run 52479402966。ジョブ全体の所要。`mac-apple-tools-1` は 2 回目の実行の値で、1 回目は機械の割り当てが失敗した):

| ジョブ | 全体 | 中の検査 | 結果 |
|---|---|---|---|
| `mac-apple-tools-1` | 1,067 秒 | `r4c` 586 秒・`r4d3b` 145 秒・`r4c-universal` 286 秒 | 合格 |
| `mac-intel-tools-1` | 1,577 秒 | `r4c` 509 秒・`r4d3b` 532 秒・`r4c-universal` 449 秒 | 不合格 |

- `mac-intel-tools-1` は、`r4c` の 42 件のうち E19c の 1 件がエラーになった。準備の書き込みの `BrokenPipeError` である(Mac で時々起きる揺れ。#538)。
  - 旧版・Rust・基準の照合の不一致は 0 件だった。
  - #538 を直した後の PR #612 の CI(run 52677720730)では、`mac-intel-tools-1` が合格した。
- 1 つの検査が落ちた時の動きは、run 52479402966 で実際に起きたこの不合格で、次の 3 つを確かめた。
  - 後の `r4d3b`・`r4c-universal` は、最後まで流れて合格した。
  - ジョブは不合格になった。
  - 見張りのジョブ `distribution-ok`(確かめ専用。2 回目の実行の状態で、待つ 6 件のうち不合格は `mac-intel-tools-1` だけ)は動かなかった。
- わざと 1 つの検査を落とす形は、未実施である(run 52494104951。`combine` の機械の割り当てが失敗し、手順は 0 件だった)。
- Apple のまとめたジョブで検査が落ちた時の動きは、まだ見ていない(Intel と同じ表から作る形である)。
- `mac-tools` は 1,916 秒だった。

PR #612 の CI の実測(run 52677720730・2026-12-30。ジョブ全体の所要。どれも合格した回の値):

| ジョブ | 所要 | ジョブ | 所要 |
|---|---|---|---|
| `mac-intel-1` | 38.9 分 | `mac-apple-1` | 46.9 分 |
| `mac-intel-2` | 39.0 分 | `mac-apple-2` | 40.1 分 |
| `mac-intel-3` | 34.8 分 | `mac-apple-3` | 57.8 分 |
| `mac-intel-4` | 36.9 分 | `mac-apple-4` | 38.4 分 |
| `mac-intel-5` | 36.4 分 | `mac-apple-5` | 19.4 分 |
| `mac-intel-6` | 41.5 分 | `mac-apple-tools-1` | 18.7 分 |
| `mac-intel-7` | 34.9 分 | `quality`(Apple) | 14.8 分 |
| `mac-intel-8` | 46.6 分 | `quality`(Intel) | 27.2 分 |
| `mac-intel-tools-1` | 35.0 分 | `build-probe`(Apple) | 30.2 分 |
| `mac-tools` | 24.7 分 | `build-probe`(Intel) | 51.7 分 |

- Mac のジョブは 35 件(Intel 19・Apple 16。`combine` の約 1 分を含む)で、合計は約 1,079 分だった。割り当てを待った時間は入れていない。
- まとめたジョブで、目安の 40 分を大きく超えたのは、`mac-apple-3`・`mac-apple-1`・`mac-intel-8` である。
- 割り当ての失敗と、不合格 1 件(#617)の流し直しで、4 回に分けて流した。始めから最後の成功までは約 6 時間 3 分だった。
- 流し直しのない全体の所要は、未測定である。

PR #625 の CI の実測(run 52846096397・2026-12-31。ジョブ全体の所要。どれも合格した回の値):

| ジョブ | 所要 | ジョブ | 所要 |
|---|---|---|---|
| `mac-intel-1` | 38.4 分 | `mac-apple-1` | 46.2 分 |
| `mac-intel-2` | 38.9 分 | `mac-apple-2` | 40.8 分 |
| `mac-intel-3` | 38.5 分 | `mac-apple-3` | 49.1 分(試行 2) |
| `mac-intel-4` | 39.1 分 | `mac-apple-4` | 35.7 分 |
| `mac-intel-5` | 40.9 分 | `mac-apple-5` | 23.0 分(試行 2) |
| `mac-intel-6` | 36.3 分 | `mac-apple-6` | 23.0 分(試行 2) |
| `mac-intel-7` | 35.1 分 | `mac-apple-tools-1` | 20.5 分 |
| `mac-intel-8` | 33.0 分 | `mac-apple-tools-2` | 21.1 分 |
| `mac-intel-9` | 23.8 分 | `mac-intel-tools-2` | 25.0 分 |
| `mac-intel-tools-1` | 31.9 分 | `mac-intel-tools-3` | 25.7 分 |
| `mac-tools` | 24.9 分 |  |  |

- `mac-intel-tools-2`・`mac-intel-tools-3`・`mac-apple-tools-2`(#605)は、PR の CI では、この run で初めて測った。
- 目安の 40 分を大きく超えたのは、`mac-apple-3` と `mac-apple-1` である。
- まとめたジョブのうち、試行 1 では、`mac-apple-3`・`mac-apple-5`・`mac-apple-6` が取り消された。手順は 0 件だった。試行 2 で合格した。

## 全回帰テストのコマンド(run-all.py)

使い方(リポジトリ直下で実行する):

```bash
python3 -B scripts/run-all.py                      # 全部を流す
python3 -B scripts/run-all.py -j 8                 # 同時に流す枠の数(既定は使える CPU の数。1 未満は引数の誤り)
python3 -B scripts/run-all.py --log-dir DIR        # 全部の単位の出力を DIR/<鍵の : と / を _ にした名前>.log に残す
python3 -B scripts/run-all.py --weights-file PATH  # 重みの記録の置き場
python3 -B scripts/run-all.py --plan               # 流さずに、始める順を出して終わる
python3 -B scripts/run-all.py --reuse              # 入力が前の合格と同じ単位を流さず、前の結果を使う(容器の中だけ。下の「結果の使い回し」)
python3 -B scripts/run-all.py --reuse-file PATH    # 使い回しの記録の置き場
```

- 終了コード: 合格なら 0。ほかは 1。引数の誤りは 2。止めたときは 128 + シグナル(プロセスに止めるなどを伝える合図)の番号(最後の `結果:` の行は出さない)。
- `--log-dir` のフォルダが無いときは、引数の誤り。止めた単位の出力も、出力が閉じた後に残す。
- `run-all.py` は、環境変数をそのまま各単位へ渡す(容器の入口の話は、下の「容器の入口」の節)。
  - loop-selftest の各プロセスには、環境に無いときだけ `LOOP_SELFTEST_TIMEOUT=6000`・`RUN_TIMEOUT=600` を足す。`LOOP_SELFTEST_ONLY` は節ごとに上書きする。
  - `LOOP_SELFTEST_PROGRESS` を妨げない。

### 単位と鍵

| 部 | 単位 | 鍵(重みの記録の鍵) | 表示名 |
|---|---|---|---|
| unittest | `run-tests.py` の全ファイルとシャード(1 つのテストのファイルを分けた、別々に流す単位) | `unittest:<ファイル>`(分けたときは `unittest:<ファイル>[<番号>/<数>]`。番号は 1 から) | `unittest <ファイル>`(分けたときは `unittest <ファイル> [<番号>/<数>]`) |
| loop-selftest | 全部の節と、節の外だけのプロセス | `loop:<節>`・`loop:(節の外だけ)` | `loop-selftest <節>`・`loop-selftest (節の外だけ)` |
| loop-selftest の rust の単位(D2・#542) | `scripts/loop-selftest-rust.tsv` で legacy だけでない節と、節の外だけのプロセス | `loop-rust:<節>`・`loop-rust:(節の外だけ)` | `loop-selftest rust <節>`・`loop-selftest rust (節の外だけ)` |
| implement-guard-selftest | 下の「implement-guard の分け方」の単位 | `implement-guard:<単位>`(1 本のときは `implement-guard`) | `implement-guard-selftest.sh --only <単位>`(1 本のときは `implement-guard-selftest.sh`) |
| diff-snapshot-selftest | 1 本 | `diff-snapshot` | `diff-snapshot-selftest.sh` |
| review-agent-selftest・implement-agent-selftest | 枠の外で 1 本ずつ | `review-agent`・`implement-agent` | `review-agent-selftest.sh`・`implement-agent-selftest.sh` |

- 枠の外の 2 本は、待ちが主(CPU の時間 ÷ 壁時計が 0.08・0.04)なので、枠を使わせず、最初に始める。
- 部ごとの件数は、2 つのランナーの関数で照らし合わせる(unittest はシャードの総数と配った件数、loop は節の外の差し引きと節ごとに 1 件以上)。
  - implement-guard は、分けたとき単位ごとに 1 件以上。各 selftest は、結果の行があり、FAIL が 0 で、終了コードが 0。

### 重み

- 始める順は、重みの大きい順(同じなら与えた順)。重みは、重みの記録 → 表 → 既定の 200 秒の順に引く。
  - 表: unittest は `run-tests.py` の `WEIGHTS`(分けたファイルは「ファイルの重み ÷ 分ける数」)、loop の節は `run-loop-selftest.py` の `WEIGHTS`。implement-guard の単位・`implement-guard`(781 秒)・`diff-snapshot`(81 秒)・`loop:(節の外だけ)`(14 秒)は、`run-all.py` の定数。
  - 重みの記録にも表にも無い単位は、200 秒として早めに始める。軽い単位を早く始めても損は数秒。重い単位を最後に始めると、全体がその分延びる(`test_integrate_guard.py` が 2026-11-06 に起こした)。
- 重みの記録の置き場は `${XDG_CACHE_HOME:-~/.cache}/workflow-run-all/weights.json`(`--weights-file` で変える。フォルダが無ければ作る)。
  - `~/.cache/dev-workflow` と `~/.local/state/dev-workflow` の下には置かない(`pending-implementation.py scan` が走査する置き場のため)。
  - 形は `{"version": 1, "weights": {"<鍵>": <秒>}}`。
  - 成功した単位だけを書く。前の値があれば、前の値と今回の時間の平均にする(混み具合の揺れを均す)。止めた回は書かない。
  - 同じフォルダの一時ファイルに書いてから、置き換える。
  - 読めない・形が違うときは `注意: 重みの記録を読めない(…)` を出し、書けないときは `注意: 重みの記録を書けない(…)` を出して続ける。どちらも合否に効かせない。
- 回帰テスト(`scripts/test_run_all.py`)は、本物の HOME の記録に書かない(置き場を一時フォルダに向ける)。

### implement-guard の分け方

- `bash implement-guard-selftest.sh --list` が終了コード 0 で 1 行以上を返せば、その各行を単位にして、`--only <行>` で流す。
  - `--list` の単位は、群(A〜K・P)・M1〜M27・N1〜N14・わざと壊したコピーごとの L-a〜L-z。
  - 単位の和がケースをちょうど 1 回ずつ覆うことは、`--list` 自身が確かめる(覆わなければ終了コード 0 以外で終わる)。L-a〜L-z の分け方は selftest だけが知るので、`run-all.py` は書き直さない。
  - `run-all.py` は、行に空白・`,` が無いことと、同じ行が 2 つ無いことだけを確かめる。破っていれば、次の頭文字の一覧で流す。
- `--list` が終了コード 0 以外か、1 行も返さなければ、`ALL_CASES` の頭文字の一覧で流す。
  - `ALL_CASES` は `^ALL_CASES="([^"]*)"` で読み、空白で分けて ID の一覧にする(この道だけが読む)。
  - 流す前に、単位の一覧が `ALL_CASES` の全部の ID をちょうど 1 回ずつ覆うかを確かめる。規則は selftest の `want()` と同じ(`L` 以外の 1 文字は、その頭文字の全部。ほかは完全一致)。
  - 読めない・覆わないときは、1 本で流す。
- 頭文字の一覧か 1 本で流したときは、始めと最後に `警告: implement-guard-selftest.sh を <頭文字の一覧 | 1 本> で流した(<理由>)` を出す。
  - ただし、`--list` が無い版(終了コード 0 以外で、標準エラーが `ERROR: 不明な引数: --list` の 1 行だけ)で頭文字の一覧にしたときは出さない。
- どの形でも、件数を足し合わせて照らす。
- 毎回覆いを確かめる理由: `--list` や `ALL_CASES` の読み取りがケースを落としても、件数の照合(単位ごとに 1 件以上)では気づけないため。
- 各単位は、別のプロセスで、自分の一時フォルダと保護領域(`selftest-guard-XXXXXX`)を作る。置き場を先に作れば、取り合う物は無い。
- `implement-guard-selftest.sh` 自身の使い方(2026-11-07 の #386)。
  - `--list`: `--only` に渡せる単位を 1 行に 1 つ出す(79 行。群 12・M のケース 27・N のケース 14・L の変異 26)。何も作らない。ほかの引数と一緒には渡せない(終了コード 1)。
  - `--only <単位>`: その単位だけを流す。変異は 1 つずつ流せる(`--only L-<記号>`)。
  - `--check-units <単位,単位,...>`: 渡した単位が、全ケースをちょうど 1 回ずつ覆うかを見る(0 か 1 で終わる)。何も作らない。
  - 単位を足すときは、`MUT_IDS`(変異の記号)と `ALL_CASES`(ケース ID)を直す。`--list` が覆いを確かめ、崩れていれば終了コード 1 になる。

### 始める前の確かめ

- `~/.local/state/dev-workflow` が無ければ作り、`置き場を作った: <パス>` を出す(`--plan` では作らない)。終わっても消さない。
  - `test_pending_implementation.py` と implement-agent・implement-guard の selftest は、この置き場を「無ければ作り、空なら消す」。
  - 置き場が無いまま同時に流すと、一方が消した直後に、他方が中に作れず落ちることがある(既知の取り合い。implement-guard の selftest は、置き場を作り直して 3 回まで試すようにした。implement-agent の selftest と `test_pending_implementation.py` は直していない)。
  - 同時に動くほかの流しが中に作ろうとする所で消すと、取り合いが戻る。そのため、最後に消さない。
- `git --version` を読み、`git: <出力>` を出す。
  - 2.42 より古ければ `警告:` の行を出す(最後の結果の行の前にも、もう一度出す。`--plan` では、最後の単位の行の後)。
  - 2.42 以上 2.45 未満なら `注意:` の行を出す(reftable の確かめ 3 件が skip になる)。
  - 版を読めなければ `警告: git の版を読めない(…)` を出す。
- 流している Python の版を読み、`git:` の行の後に `python: <sys.version の 1 行目>` を出す(版に加えて、ビルドの日付とコンパイラも見える)。
  - 3.10 より古ければ `警告:` の行を出す(git と同じく、最後の結果の行の前にも、もう一度出す。`--plan` では、最後の単位の行の後)。
  - 3.10 でなければ(3.11 以降)、`注意:` の行を出す(下限の版で動くかを確かめたことにならない)。
  - 版では止めない。終了コードと最後の結果の行は変わらない。
- `--plan` の出力は、1 行目が `計画: …`。その後に `git:`・`python:` と警告・注意の行、枠の外の単位(`枠の外  <表示名>`)、枠の単位を始める順に `<順番> <重み> 秒 <記録|表|既定> <表示名>` が続く。

### git の版の警告の根拠

| 版 | 起きること | 根拠 |
|---|---|---|
| 2.36 より古い | loop 系の回帰テストが、変更と関係なく落ちる | `loop.sh` が `git worktree list --porcelain -z` を使う。回帰テストは `loop.sh` を起動する |
| 2.42 より古い | 製品の `loop.sh` が `git var GIT_CONFIG_SYSTEM` を使えない | 2.39.5 は使い方の誤り(終了コード 129)、2.43.0 は `/etc/gitconfig` を返す(容器で確かめた)。回帰テストはこの処理を通らない(`loop-selftest.sh` が `GIT_CONFIG_SYSTEM` を export し、`test_loop_startup.py` が `GIT_CONFIG_NOSYSTEM=1` を付ける) |
| 2.45 より古い | reftable の確かめ 3 件が skip になる | `test_diagnostic_formats.py`・`test_diagnostic_view_edges.py` |

- 全部が通ると確かめたのは 2.56.0(容器のイメージ `workflow-test:jammy-gitppa-md`)。2.36〜2.55 で全部通るかは未確認。
- 作業機の git 2.34.1 では、loop 系のテストが変更と関係なく落ちる。

### Python の版の決まりの根拠

結論: 製品の下限とテストの容器の Python は、どちらも 3.10。3.11 以降は、測ると遅くなったので採らない([Issue #433](https://github.com/Yuki-Maeda-valour/workflow/issues/433))。

- 版は 3.10。製品の下限([runtime-requirements.md](../plugins/dev-workflow/skills/do-task/references/runtime-requirements.md) の「実行環境」)と、テストの容器(`workflow-test:run-all-*`)の Python 3.10.12 が同じ版になる。
  - 3.10 は Ubuntu 22.04 の標準の python3。
- 3.11 以降は遅くなった(2026-11-07 に測った)。
  - 条件: 容器(Ubuntu 22.04・git 2.56.0)、CPU 0-11、ほかの容器は 0 個。Python の版だけを替えた。各 2〜3 回の中央値(秒)。どの回も合格。
  - 3.10.12 は Ubuntu の配るもの、3.11.18・3.12.16・3.13.18・3.14.10 は deadsnakes の PPA(Ubuntu 向けに新しい Python を配る、公式でない置き場)のもの。作り方(最適化の指定など)の違いがどれだけ効いたかは未確認。

| 単位 | 3.10.12 | 3.11.18 | 3.12.16 | 3.13.18 | 3.14.10 |
|---|---|---|---|---|---|
| loop-selftest の host 節 | 78.7 | 82.4(+5%) | 88.0(+12%) | 79.2(+6%。別の日の回の比) | 104.5(+33%) |
| `test_loop_startup.py` の 1/12 | 23.1 | 24.0(+4%) | 26.1(+13%) | +8%(別の回の比) | 29.2(+26%) |
| implement-guard の M24 | 19.0 | 19.8 | 20.1 | 19.2 | 19.8 |

- この条件では、新しい版ほど遅かった。全回帰テストは python3 を約 6.8 万回起動し、CPU 時間の 69% を使う。新しい版は 1 回の起動が重いと推測される(作り方の違いの分は未確認)。
- 3.10 以外の版で流すと、3.11 以降にしか無い構文や API(`except*`・`tomllib`・`typing.Self`・`datetime.UTC` など)を使っても落ちず、見逃す。だから `run-all.py` は `注意:` を出す。PR の前は Python 3.10 の容器(`bash scripts/run-all-container.sh`)で流す。
- 3.10 より古い版で `run-all.py` 自体が起動できるかは、確かめていない。起動できない版では、警告の行より前に止まりうる。
- 新しい版(3.11〜3.14)で無くなった標準ライブラリは、使っていなかった(2026-11-07 に 1 回だけ点検した。対象は commit d14a734 の `plugins/`・`scripts/`・`setup.sh` で、シェルと文書に埋め込んだ Python も含む)。探したのは、無くなったモジュールの import(`distutils`・`imp`・`asyncore` など 25 個)・無くなった API(`assertEquals`・`SafeConfigParser`・`ast.Num` など)・非推奨のもの(`datetime.utcnow`・`pkg_resources` など)で、どれも 0 件だった。
- 新しい版で動かすこと(テスト)は、確かめていない。この点検を繰り返す検査(テスト・`validate.py` の検査)は足していない。

### 結果の使い回し(`--reuse`)

結論: 作業の途中に全回帰テストを流し直すときは、`bash scripts/run-all-container.sh --worktree -- --reuse` で、入力が前の合格と同じ単位を流さず、前の結果を使える。PR の前と merge の前には使わない。

- 目的: 変えた所に関係する単位だけを流し、作業の途中の待ち時間を減らす。
- 使う場面: 作業の途中の流し直し。容器の入口に `-- --reuse` を付ける。
- 使わない場面: PR の前と merge の前(AGENTS.md の「検証」「PR の前の手順」)。いつも `--reuse` を付けずに、全部を新しく流す。
  - 使い回した回の最後の行は `結果: 合格(<数> 個の単位は使い回した)/ <秒> 秒` になる。合格の条件(`結果: 合格 / <秒> 秒`)と字面が違うので、合格の条件に当たらない。
- 既定(`--reuse` なし)は、今までと同じく全部を新しく流す。出力の行も終了コードも変わらない。

容器の中だけで働く理由:

- 使い回しと記録は、容器の入口(`run-all-container.sh`)の中だけで働く。`run-all.py` は、環境変数 `RUN_ALL_IMAGE` が `<名前>@sha256:<64 桁の小文字の 16 進>` の形のときだけ、容器の中と見なす。
- テストは、環境変数・PATH のコマンド・git の設定・umask(新しく作るファイルから除く権限)などで、skip や合否を変える。
  - ホストでは、これらが利用者やセッションごとに違う。変わったかを鍵で拾いきれない(例: 環境変数が指すスクリプトの、同じフォルダのファイル)。
  - 容器の中では、イメージの ID が道具・設定・PATH のコマンドを決める。環境変数は入口が決める(ホストから渡すのは、秒数の 3 つだけ)。リポジトリの中身は、入口が毎回作り直す。
- ホストで `--reuse` を付けると、`注意: 使い回せない(ホストで流しているので、使い回さない)。全部の単位を新しく流す` を出して、全部を新しく流す。ホストの回は、既定の回も記録しない。
- `RUN_ALL_IMAGE` の形が違う(`不明` を含む)ときは、`注意: 使い回せない(容器のイメージの ID が分からない)。全部の単位を新しく流す` を出す。
- 入口は、イメージの ID を読めないときと、`--image` を渡したときに、`RUN_ALL_IMAGE=不明` を渡す。
  - そのため、`--image` を渡した回は、容器の中でも使い回さない。
  - 入口が作らないイメージは、環境変数などの中身を入口が決めないため(例: イメージの環境変数が、取り付けた記録のフォルダの中のファイルを指しうる)。

鍵(使い回してよいかを決める値):

- 鍵は、次の 4 つから作る。1 文字でも変われば鍵が変わり、その単位を流す。
  - 単位の範囲のファイルとディレクトリ: 中身の sha256(中身から計算する 64 桁の値。中身が 1 文字でも違えば変わる)・権限・持ち主(uid・gid)・種類。
  - 道具の版: `RUN_ALL_IMAGE` の値(容器のイメージの ID)・`git --version`・Python の版と実行ファイル・`bash --version` の 1 行目・umask・利用者とグループの番号。
  - 環境変数: 全部から、`HOSTNAME`(容器の ID。毎回変わる)・`PWD`・`OLDPWD`・`SHLVL`・`_`・`RUN_ALL_IMAGE`(道具の版の側に入れる)を除いたもの。
  - 単位の鍵の名前(`unittest:test_x.py` など)と、記録の形の版。
- 入力の一覧は、リポジトリ直下からたどった全部のディレクトリとファイル。1 回の計算で 1 回だけ取る。git は使わない(一覧に git の版や設定が効かない)。
  - `.gitignore` で無視されたファイルと、空のディレクトリも入れる。リポジトリ全体をコピーするテストがあるため。
  - 名前が `.git` のものだけは、どの深さでも除く(容器の入口は、流すたびに `git init` と commit をする)。
  - 特別なファイル(FIFO〈名前付きのパイプ〉・ソケット〈プロセスどうしの通信の口〉・デバイス)は、種類だけを入れる(中身を読まない)。
  - 一覧を読めないディレクトリ・読めないファイルがあれば、鍵を作らない。
- シンボリックリンク(別のパスを指すファイル)は、リンクの文字列とリンク先で分ける。
  - リンク先が、同じ範囲の部品の中の通常のファイル: リンクの文字列とリンク先のパスを入れる(中身は部品の側で入る)。
  - リンク先が無い: 「壊れている」と入れる。
  - リンク先がディレクトリ・部品の外(リポジトリの中でも外でも): その部品の範囲は決まらない。コピーすると中身をたどり、部品の外の変化は部品のハッシュ値に入らないため。
- 流す前に `__pycache__` という名前のディレクトリがあれば、鍵を作らない。`.pyc` の中身と、元のファイルの更新時刻で、読まれ方が変わるため。容器の入口が渡す中身には `__pycache__` が無い。

範囲(単位ごとの入力の範囲。粗く、広く取る):

| 部 | 範囲 | 理由 |
|---|---|---|
| loop・implement-guard・diff-snapshot・review-agent・implement-agent・`launch-unset`・`launch-rust`(入口を経た selftest。#626) | `runner` + `top` + `plugins` | bash の selftest が読む本物のファイルは `plugins/dev-workflow/` の下だけ。`.claude-plugin/` も足す。ランナーと、作業場所から Python が読みうるモジュールも足す |
| unittest | `all`(リポジトリの全部。無視されたファイルも) | `docs/`・`AGENTS.md` を読むテストや、無視されたファイルも含めてリポジトリ全体をコピーするテストがある。テストのファイルごとに読む範囲を確かめる仕組みが無い |
| 上に無い部 | 無し(使い回さない) | 範囲が決まらない単位は流す |

- 範囲の部品(どれも入力の一覧の一部。部品ごとにハッシュ値を 1 回だけ作る):
  - `runner`: `scripts/` の下の全部から、`scripts/` の直下の `test_*.py` を除いたもの(ランナー・`scripts/container/`・補助のファイル)と、`requirements-dev.txt`。ランナーは `scripts/` を読み込みの起点にするので、`scripts/json.py` のような名前のファイルでも動きが変わる。テストのファイルは読み込まない。
  - `top`: リポジトリ直下の、Python のモジュールになりうるファイル(例: `json.py`)と、直下の Python のパッケージ(`__init__` のファイルを持つディレクトリ。例: `json/`)の下の全部。単位はリポジトリ直下を作業場所にして起動し、`loop-selftest.sh` は作業場所で `python3 -c` を流すため。
    - 直下のリンクのうち、ディレクトリかリポジトリの外を指すもの(例: 外のパッケージのディレクトリを指す `json`)も入れる。中を確かめられないので、`top` の範囲は決まらない(bash の selftest は使い回さない)。
  - `plugins`: `plugins/` と `.claude-plugin/` の下。
  - `all`: 入力の一覧の全部。
- 単位が起動するファイル(`entry`)が、範囲の中の通常のファイルでないときも、範囲は決まらない。
- 例: `docs/` だけを変えたら、unittest は流し、bash の selftest は使い回す。`plugins/` の下を変えたら、全部を流す。
- 範囲を決めるときの決まり:
  - 単位の動きを変える引数を `run-all.py` に足すときは、その引数を鍵に入れる(#398 が足す引数など)。
  - 容器の入口が渡す環境変数を足すときは、環境変数はすでに鍵に入る。
  - 新しい部を足すときは、`run-all.py` の `SCOPES` と、上の範囲の表を直す。範囲の表に無い部は使い回さない。
  - bash の selftest が `plugins/` の外を読むようにしたら、範囲の表を直す。

使い回すとき・記録するとき:

- 使い回すのは合格だけ。記録の中で、同じ鍵のいちばん新しい結果が合格のときだけ使う。
  - 失敗も記録する。同じ鍵で後から落ちたら、前の合格は使わない(混んだ機械では、同じ中身でも時間切れで落ちることがある)。
  - 範囲が決まらない単位は、いつも流す。
- 新しく流す理由は、単位ごとに 1 つ: `範囲が決まらない`・`前の回が失敗`・`記録が無い`・`道具の版が違う`・`環境変数が違う`・`入力のファイルが違う`。
- 部ごとの件数は、使い回した単位の結果も含めて照らし合わせる(`結果(` の 9 行と `異常:` の決まりは同じ)。
- 流し終えた後に、入力の一覧をもう一度取る。範囲の部品のハッシュ値が流す前と同じ単位だけを、流す前の鍵で記録する。
  - 流している間に入力が変わった単位は、どちらの中身を確かめたかが分からないので、記録しない。
  - 流している間に Python が書く `__pycache__` の下は、比べるときに除く。
- 容器の中の既定の回(`--reuse` なし)も、新しく流した単位の結果を記録する(次の `--reuse` の回が使う)。止めた回は書かない。
- 重みの記録には、新しく流して合格した単位の時間だけを書く。`--log-dir` は、新しく流した単位のログだけを書く。

記録:

- 置き場は `${XDG_CACHE_HOME:-~/.cache}/workflow-run-all/results.json`(`--reuse-file` で変える)。
  - 重みの記録と同じフォルダ。作業ツリーの外なので、作業ツリーを汚さない。
  - 容器の入口は、このフォルダを容器へ取り付けている。容器の中でも、回をまたいで使える。
  - 作業ツリーの中に置くと、容器の入口が渡す中身に入らない。容器の中で書いても、容器と一緒に消える。
- 形は `{"version": 1, "units": {"<単位の鍵>": [<記録>, …]}}`。
  - 記録は `input`・`tools`・`env`・`files`(どれも 64 桁の 16 進)・`ok`(真偽)・`seconds`・`at`(終わった時刻。UTC の ISO 8601)・`code`・`extra`(件数)・`output`(出力を zlib〈データを縮める仕組み〉で縮めて、base64〈データを英数字と一部の記号(`+`・`/`・`=`)だけの文字列にする形〉にしたもの。失敗の記録では空)。
  - 出力も記録するのは、loop の部の集計が、各節の出力の `PASS` の名前を照らすため。
  - 同じ単位の鍵・同じ `input` の記録は、終わった時刻のいちばん新しい 1 つだけを残す(書く順ではない)。1 つの単位の鍵あたり、新しい順に 8 個までを残す。
- 錠: 同じフォルダの `results.json.lock` を `flock`(ファイルに錠をかけ、ほかのプロセスの読み書きと重ならないようにする仕組み)で取る。読むときは共有の錠、書くときは排他の錠。取れるまで待つ。
  - 複数の作業が、同じフォルダを容器へ取り付けて同時に流すため。錠が無いと、後に書いた回が、先に書いた回の新しい失敗を消し、古い合格が戻りうる。
  - 書く回は、排他の錠を取ってから読み直し、今回の記録を足し、一時ファイルに書いて置き換えてから、錠を外す。錠を持たずに、記録のファイルを書く・消す・置き換えることはしない。
  - 錠を持つのは読み書きの間だけ。持ったプロセスが終われば、錠は外れる。
- 無効の印: 同じフォルダの `results.json.void`(中身は空。更新時刻だけを使う)。
  - 記録を書けない回に、新しく流して落ちた単位があれば、印を作るか、更新時刻を今にする。
  - 印があれば、読むときも書くときも、印の更新時刻から 1 秒後までに終わった記録を捨てる。印は消さない。
  - 1 秒の余裕は、ファイルの更新時刻が時計より少し前に丸められることがあるため(印の直前に終わった記録を、確実に捨てる)。
  - 理由: 書けないまま同じ鍵の古い合格が残ると、次の `--reuse` の回が使いうる。記録のファイルを消しても、後から書くほかの回が、古い合格を書き戻しうる。
- 読めない・形が違うときは `注意: 使い回しの記録を読めない(<パス>: <理由>)。全部の単位を新しく流す` を出し、流した後に正しい形で書き直す。1 つの記録の形が違うときは、その記録だけを捨てる。
- 書けないときは `注意: 使い回しの記録を書けない(<パス>: <理由>)。今回の結果は記録しない` を出して続ける(合否に効かせない)。印も作れなければ、`注意: 使い回しの記録を無効にできない(<パス>: <理由>)。次の --reuse の回の前に、記録のファイルを消す` を出す。
- 記録は、同じ利用者なら書き換えられる。重みの記録と同じく、利用者自身の物として信じる(PR の前と merge の前の回は、記録を読まない)。

報告の行(`--reuse` の回。鍵を作れないときは、注意の行だけを出す):

- 始めの注意の後に `使い回し: 入力が前の合格と同じ <n> 個の単位は流さない(新しく流すのは <m> 個)`(`n` が 0 でも出す)。
- `m` が 1 以上なら `新しく流す理由: <理由> <数> 個・…`(0 個の理由は出さない)。
- 使い回した単位ごとに、元の順で `使い回し <秒> 秒  <表示名>  <件数>`(秒は記録の値)。
- `<m> 個の単位を、同時に <j> 個まで流す(枠の外: <名前の並び | なし>)` は、新しく流す単位だけを数える。
- `結果(` の 9 行の前に `使い回した単位: <n> 個 / 新しく流した単位: <m> 個`。
- 最後の行は、`n` が 1 以上で合格なら `結果: 合格(<n> 個の単位は使い回した)/ <秒> 秒`。`n` が 0 なら `結果: 合格 / <秒> 秒`。不合格の行は同じ。
- `--plan --reuse` は、`計画:` の行の後に、使い回しと理由の行と、使い回す単位ごとの `使い回し  <表示名>` を出す。始める順の一覧には、新しく流す単位だけを並べる。単位のプロセスを始めず、記録も書かない。
- `--reuse` の無い回の出力は変わらない(使い回しの行・注意の行を出さない。記録を書けないときの `注意:` だけは、重みと同じく出す)。

限界(鍵に入らないもの):

- 流している間にファイルを変え、終わる前に元に戻したこと。
- ファイルの更新時刻と、拡張属性(ACL など)。
- 日付や時刻、混み具合で結果が変わるテスト。前の回の合格を使うので、今流せば落ちるかは分からない。PR の前と merge の前は全部を新しく流すので、そこで分かる。
- 記録のフォルダに書けないあいだに落ちた単位。書けるようになった後の回が、それより前の合格を使いうる。書けないときは、毎回注意の行を出す。
- 容器の入口を通さずに `RUN_ALL_IMAGE` を手で設定したときの、ホストの状態(`--image` を渡した回は、入口が `不明` を渡して使い回さない)。
- ホストの利用者の uid が 1000(容器の `tester`)でないと、容器から記録を書けない(重みの記録と同じ。下の「容器の入口」)。

## 容器の入口(run-all-container.sh)

```bash
bash scripts/run-all-container.sh [--commit <rev> | --worktree] [--image <名前>] [--cpuset-cpus <一覧>] [--name <名前>] [--timeout <秒>] [--log-dir <ホストのフォルダ>] [-- <run-all.py の引数>…]
```

- 既定は `--commit HEAD`。`git archive <rev>` で取り出した中身を、標準入力で容器へ渡す。commit していない変更は混ぜない。
- `--worktree`: 追跡しているファイルと、無視されていない未追跡のファイル(実在するものだけ)を渡す。無視されたファイル(`.env` など)は渡さない。
- 容器の中で、中身を `~/w` に展開し、`git init` と 1 回の commit をする(`review-guard.py` の検証用のコピーと同じ形)。次の行を出してから、`timeout <秒> python3 -B scripts/run-all.py <引数>` を流す。
  - `git --version` と `python3 --version` の出力。
  - `容器の /tmp: <findmnt -no FSTYPE,OPTIONS /tmp の出力>`。tmpfs が exec で取り付けられていると、`noexec` が出ない。
  - `容器の /tmp での実行: できる`(`/tmp` に置いた小さなスクリプトを実行できたとき。できなければ `できない` を出して、終了コード 1 で止まる)。
- `--timeout` の既定は 3600 秒(`0` なら timeout を付けない)。時間切れの終了コードは 124。
- イメージは、`scripts/container/Dockerfile` と `requirements-dev.txt` の中身の sha256 の先頭 12 桁を名前に入れる(`workflow-test:run-all-<12 桁>`)。無ければ作る。どちらかを変えれば、次の回に作り直す。
  - 作るときは、一時フォルダに 2 つのファイルだけを置いて `docker build` する(リポジトリ全体を送らない)。
  - `--image` を渡せば、そのイメージを使う(作らない)。
  - git は PPA(`ppa:git-core/ppa`)の最新で、版を固定できない。流した版は、PR の本文の「流した環境」の行に残す。
  - `PyYAML`・`markdown-it-py`・`mdurl` は、root でシステムの置き場に入れる。利用者別の依存を読む順序を確かめるテストがあるため、利用者別の置き場には入れない。
- イメージの ID(`docker image inspect --format '{{.Id}}'`)を読む。読めれば、容器は名前でなく ID で起動する(`--image` を渡したときも)。
  - 名前が途中で別のイメージを指しても、鍵に入れた ID のイメージで流すため。
  - `--image` を渡さずに ID を読めたときは、`イメージの ID: <ID>` を出し、容器の `run-all.py` へ `RUN_ALL_IMAGE=<名前>@<ID>` を渡す(結果の使い回しの鍵に入る。上の「結果の使い回し」)。
  - ID を読めないときは、`注意: イメージの ID を読めない。容器の中では結果を使い回さない` を出し、名前で起動して `RUN_ALL_IMAGE=不明` を渡す。
  - `--image` を渡したときは、ID を読めても `RUN_ALL_IMAGE=不明` を渡し、`注意: --image を渡したので、容器の中では結果を使い回さない` を出す(容器の中では使い回さない)。起動は、ID を読めれば ID で行う。
  - `RUN_ALL_IMAGE` は、入口が自分で決めて渡す値で、ホストの環境変数ではない。`渡す環境変数:` の行には数えない。
- 作業の途中に結果を使い回すときは、`bash scripts/run-all-container.sh --worktree -- --reuse` と書く(PR の前と merge の前には使わない)。
- `docker run --rm -i --init --tmpfs /tmp:rw,exec,nosuid,nodev,size=16g`
  - `/tmp` を tmpfs にするのは、速く、終われば消えるため。既定の noexec では、テストが `/tmp` に置くスタブを実行できないので、exec にする。
  - `--init` は、容器の最初のプロセスがシグナルを子プロセスへ渡し、終わった子プロセスを回収するため。
  - `--cpuset-cpus`・`--name` は、渡されたときだけ付ける。
- 重みの記録と使い回しの記録は、ホストの `${XDG_CACHE_HOME:-~/.cache}/workflow-run-all` を作り、容器の `/home/tester/.cache/workflow-run-all` に取り付けて、回をまたいで使う。
  - 作れなければ `注意: 重みの記録のフォルダを作れない(<パス>)。容器の中だけで記録する` を出し、取り付けずに続ける。
  - 限界: ホストの利用者の uid が 1000(容器の `tester`)でないと、容器から書けない。そのときは `run-all.py` が `注意: 重みの記録を書けない(…)` と `注意: 使い回しの記録を書けない(…)` を出し、流す結果には効かない。
  - 取り付け先の親の `/home/tester/.cache` は、イメージの中で `tester` の持ち物として作っておく(無いと、docker が root の持ち物で作り、`tester` は `~/.cache` に書けなくなる)。
- `--log-dir <ホストのフォルダ>`: 容器の `/home/tester/run-all-logs` に取り付け、`run-all.py` に `--log-dir /home/tester/run-all-logs` を渡す。フォルダが無ければ引数の誤り。
- docker の既定の context が違う機械では、`DOCKER_CONTEXT=<名前> bash scripts/run-all-container.sh …` で流す。
- 容器へ渡すホストの環境変数は、`LOOP_SELFTEST_TIMEOUT`・`RUN_TIMEOUT`・`LOOP_STARTUP_CASE_TIMEOUT` の 3 つだけ。
  - ホストで設定されているものだけを、`docker run -e <名前>` で渡す(値はコマンド行に出さない)。ほかの環境変数は渡さない。
  - 渡した名前を、容器の外で `渡す環境変数: <名前の並び>`(無ければ `渡す環境変数: なし`)の 1 行に出す。
- 終了コードは、容器の中のコマンドの終了コード(時間切れは 124)。引数の誤りは 2。

## 2 つのランナー(部分だけ流すとき)

作業の途中に一部だけ流す入口として、2 つのランナーは使い方・出力の行・終了コード・`-j` の既定を変えずに残している。子プロセスの起動と止め方・並べ方・失敗の出力は、`scripts/run_units.py` が持つ。

### run-tests.py(unittest)

回帰テスト(`scripts/test_*.py`)は `scripts/run-tests.py` で流す。

- 作業の途中は、変えたファイルに関係するテストのファイルだけを流す。例: `python3 -B scripts/run-tests.py test_validate.py test_writing_rules.py`
  - 関係するテストのファイルは、`grep -l '<変えたファイルの名前>' scripts/test_*.py` で探す。
- merge の前は、`run-all.py` で全部を流す(AGENTS.md の「検証」の節)。

- テストのファイルごとに別のプロセスを起動する。同時に流すのは、使える CPU の数の半分まで。数は `-j <数>` で変える。
  - 数を増やしすぎるか、機械が混むと、`test_loop_startup.py` のテストが時間切れで落ちることがある。たいていは、失敗の文の先頭に `時間切れ:` が出る(出ないと分かっている 1 つは下に書いた。ほかに無いかは確かめていない)。
    - `時間切れ: <秒> 秒の上限に当たった` は、1 通りの確かめ(`run_case` の 1 回)の上限に当たった。上限は既定で 300 秒。`LOOP_STARTUP_CASE_TIMEOUT=<秒>` を付けて延ばすか、数を減らして流し直す。
      - 1 回の `loop.sh` の上限(`RUN_TIMEOUT`)は、1 通りの上限より短ければ、1 通りの上限と同じにする。先に 1 通りの上限に当たり、この文が出る。
      - 止めた後に、別のプロセスグループの `loop.sh` が、渡した `RUN_TIMEOUT` の秒数より短い間、残ることがある。この秒数は、ふつうは 1 通りの上限と同じ。環境の `RUN_TIMEOUT` が上限より大きいとき(例: 600 を export している)は、その秒数になる。
    - `時間切れ: 起動の印 <名前> が 100 秒待っても現れない` は、背景で起動した `loop.sh` が、100 秒たっても CLI のスタブ(テストで CLI の代わりに起動するスクリプト)を起動せず、まだ動いていた。
      - この 100 秒は延ばせない。`loop-selftest.sh` が背景の `loop.sh` を 150 秒で止めるため、それより短くしている。
      - ほかの重い処理が止まるのを待ってから流し直す。
    - `背景の loop.sh が起動の印 <名前> の前に終わった(終了コード <数>)` は、時間切れではない。背景の `loop.sh` が、CLI のスタブを起動する前に終わった。流し直さずに、続く出力で理由を調べる。
    - `時間切れ:` が出ない時間切れ: 背景の `loop.sh` が、CLI のスタブを起動した後に `loop-selftest.sh` の 150 秒(`start_bg`)で止められた。
      - `test_term_during_next_child_does_not_reuse_a_prior_verified_state` の終了コード 92 になる(背景の `loop.sh` の終了コードが 143 でなく 137)。
    - ほかにも短い上限がある。当たるかは未確認(出力が残っている回〈下の表の 7 回目の 13 件と、#224 の作業の全回帰テストの 5 件〉では当たっていない): `loop-selftest.sh` の `COMMON_ARGS` が `loop.sh` に渡す `--net-timeout 10` と、`test_loop_startup.py` の `wait_dead "$CHILD" 5`(`test_stop_file_with_inflight_requires_confirmation_then_stops_normally` の終了コード 79 と、`test_term_during_next_child_does_not_reuse_a_prior_verified_state` の終了コード 93)。
- 重いファイルは、その中のテストを複数のプロセスに分けて流す。分ける数は `run-tests.py` の `SHARDS` にある。
- 失敗したプロセスの出力は、最後にまとめて出る。
- 限界: 入れ子の実行で、内側の別のグループの子孫が合図を無視すると、外側の SIGKILL の後に残ることがある。そのときは、残ったプロセスを pid を指定して止める。
- 件数と結果は、1 つのプロセスで順に流す `python3 -m unittest discover -s scripts -p 'test_*.py'` と同じ。
- プロセスと時間を扱う自己検査を足すか直すときは、`scripts/stress-tests.py` で負荷の下で何度も流し、失敗 0 を確かめる(上の「負荷の下で何度も流す確かめ(stress-tests.py)」)。
- テストのファイルを足すときは、ほかのテストと同じパスの一時フォルダ・ポートを使わない。`HOME` の下に作るときは、一意な名前のフォルダにする。同時に流すと取り合うため。
- テストの共通の処理は、`scripts/` の `support_*.py`(共通の補助)を使う(#388)。名前を `test_` で始めないので、discover は拾わない。
  - `support_git.py`: テストが git を流す関数。git の自動の保守(`maintenance`・`gc`)を止めて流す。
    - 一時フォルダの準備に git を使うときは、保守を止める指定 `QUIET` を付ける(`support_git.git` で流すか、`*support_git.QUIET` を足す)。
      - 理由: git は commit の後に、裏で保守を始める。保守が作って消すファイル(`maintenance.lock`)と、テストの `.git` の削除や移動が競り合うと、テストがまれに落ちると推測する(#600)。
      - `support_git` を読み込まない所(`test_loop_state.py`・S3D の `fixed_extra.py`・Rust の `take_tests.rs`)は、同じ 3 つの指定を定数で持つ。
    - `git push` の受け側には、`-c` の指定が届かない(git が、受け側を起動する前に指定を消す)。受け側のリポジトリの設定に `receive.autogc=false` を書く(`test_integrate_guard.py`・`test_publish_guard.py`)。
    - `assert_quiet(self, <準備の関数>)` は、準備の git を記録し、commit があること・保守の起動が 0 回であること・対照(指定の無い commit)は保守を起動することを確かめる。
      - `test_support_git.py` と、比較器の自己検査(`test_implement_guard.py`・`test_implement_guard_compare.py`・`test_diff_snapshot.py`)が使う。`git_in` は、`take_tests.rs` の中のテストが同じことを確かめる。
  - `support_load.py`: 製品のスクリプトの読み込み(`__pycache__` を書かない)と、`__pycache__` を除いたコピー。
  - `support_cli.py`: CLI(コマンドとして起動する入口)の実行・確かめが外れたときの文・同じプロセスでの `main` の呼び出し。
  - `support_proc.py`: プロセスの不在の確かめと片付けと、比較器の止め方・状態の読み・疑似端末の読み切り(#532)。使い方は上の「プロセスの扱いの補助(support_proc.py)」にある。
  - `support_native.py`: 旧版と Rust 版の出力・終了コード・ファイルの比較。使い方は上の「旧版と Rust 版の差分テストの補助」にある。
  - 診断のテストの準備は `diagnostic_test_support.py`(共通の補助とは別のファイル)。
  - dotted の形(`python3 -m unittest scripts.<名前>`)では、`import support_*` が失敗する。`diagnostic_test_support.py` も同じく読み込めない。
  - dotted の形で流す手順がある `test_check_process.py`・`test_review_guard.py` と、`test_support_native.py`・`test_support_proc.py`・`test_support_git.py`・`test_stress_tests.py`・`test_loop_startup.py`・`test_loop_permission.py`・`test_loop_permission_tree.py` は、失敗したときに `from scripts import support_*` で読み込み直す。

### run-loop-selftest.py(loop-selftest)

`loop-selftest.sh` は `scripts/run-loop-selftest.py` で、節ごとに分けて並べて流す。

- 節は、`loop-selftest.sh` の最上位(ほかの `if` や関数の中でない所)に、行頭の 1 行で書いた `if want <節>; then` で始まるまとまり(2026-11-07 で 52 個。重かった 6 節を 28 節に分けた。4.57.0 で `binsize` を足して 53 個)。1 つの節を 1 つのプロセスで流す(`LOOP_SELFTEST_ONLY=<節>`)。
- 作業の途中は、変えた所に関係する節だけを流してよい。例: `python3 -B scripts/run-loop-selftest.py perm d22`
  - 節の名前は `grep '^if want' plugins/dev-workflow/skills/ship-task/scripts/loop-selftest.sh` で見る。
- `--engine rust`(D2・#542)は、各プロセスに `LOOP_SELFTEST_ENGINE=rust` を渡して、loop.sh を `DEV_WORKFLOW_ENGINE=rust` で流す。節の扱いは `scripts/loop-selftest-rust.tsv` に固定する(上の「D2の検査」)。
- 同時に流すのは、使える CPU の数の 4 分の 1 まで。数は `-j <数>` で変える。
  - 既定を小さくしているのは、`run-tests.py`(CPU の数の半分)と同時に流すため。足しても CPU の数を超えない。
  - 全回帰テストで `-j 6` にすると、全体は 143 秒短くなったが、2 つ落ちた(2026-11-05 の容器。16 CPU・load の平均 17.7)。
    - judge の節: 17 個のタスクを 1 回で回す `loop.sh` の起動が、そのときの値の `RUN_TIMEOUT=300` に当たった(`期待 0・実際 124`)。
    - `test_loop_startup.py` の 1 件: 片付けの途中で、git が裏で動かす保守の処理とファイルを取り合った。
  - judge の節(judge・judge-fail・judge-hang)で `期待 0・実際 124` か `期待 0・実際 137` が出たら、`-j` を減らすか、`RUN_TIMEOUT` を延ばして流し直す。
- 節の外の確かめ 2 件(最初のスタブの証明 1 件と、最後の後片付けの 1 件)は、どのプロセスでも流れる。
  - そのため、どの節も選ばないプロセスを 1 つ足して、その件数を測る。合計では 1 回分だけ数える。
  - 差し引くのは、節の外の確かめが、どのプロセスでも同じ名前で PASS したときだけ。
- 件数と結果は、1 本で流す `bash plugins/dev-workflow/skills/ship-task/scripts/loop-selftest.sh` と同じ。
  - 2026-11-05 に容器で確かめた。PASS の件数は次のとおり。
    - 1 本で流す: 3547〜3548 件。
    - 節を 1 つずつ順に流す: 3547 件。
    - 分けて並べて流す(下の表で loop-selftest が合格した 1・3・4・6・8 回目): 3546〜3547 件。
  - 確かめの名前の一覧を 1 本で流したときと比べたのは、節を 1 つずつ順に流した回と、下の表の 1・6・8 回目。3・4 回目は件数だけを比べた(節ごとの出力を残していない)。
  - 比べた回では、名前の一覧は同じだった。違うのは「人の確認後にテスト用に起動したプロセスを片付けた」の数だけだった。
    - この確かめは、その時に生きている、テスト用に起動したプロセスの数だけ出るので、1 本で流しても揺れる(1 本で 63〜64 件・分けて 62〜63 件。`-j 6` で流した参考の回は 64 件)。
  - 重かった 6 節を 28 節に分けた後(2026-11-07、容器)に、分ける前の 6 節と比べた。
    - 28 節を 1 つずつ順に流した PASS は 976 件(節の外の 3 件は 1 回分)。分ける前の 6 節を同じ容器で流した PASS は 961 件。
    - 確かめの名前の一覧を比べた(`pid <数字>` と、候補の名前の 12 桁の値は置き換えた)。差は、足した 14 件と、揺れる 1 件(上の「人の確認後にテスト用に起動したプロセスを片付けた」)だけ。
    - 足した 14 件は、judge の 17 個のタスクを 4 回の起動に分けたため。
      - 4 件の確かめ(判定・人のチェックアウトの 2 件・報告に許した項目の一覧を出さない)が、増えた 3 回の起動の分で 12 件。
      - 時間切れのイテレーションの後も次のイテレーションへ進むことを見るために足した、新しいタスク `fail-late-j` の判定の 2 件。
    - 28 節を `LOOP_SELFTEST_ONLY` で選んで 1 本で流した(2026-11-07)。PASS 976 件 / FAIL 0 件。名前の一覧は、節ごとに流した和と同じだった。
    - 分ける前の 6 節を 1 本で流した回(PASS 962 件)との差は、足した 14 件だけだった(この回は「人の確認後にテスト用に起動したプロセスを片付けた」の数も同じ)。
- 次のときは「異常:」を出し、終了コード 1 で終わる。
  - 節の形を読めない。流す前に止まる。形は、bash 自身にファイルを読ませて確かめる(先に `bash -n` で読めることを確かめ、それから定義だけして、実行はしない)。
    - bash で読めない(構文の誤り・余分な `}` など)。
    - want を、最上位の `if want <節>; then` の外で呼んでいる(`elif want`・入れ子の `if want`・`want <節> && …`・`X=1 want …`・`time -p want …`・複数行の `$( … )` やバッククォートの中・`coproc want …`・`trap 'want …' …` など)。
    - 最上位の `if want <節>; then` に `else` か `elif` がある。その側は、ほかの全部のプロセスで流れ、1 本で流すと流れないため。
    - 最上位の `if want` が、行頭の 1 行の `if want <節>; then` の形でない(名前を引用符で囲む・変数で渡す・`then` を次の行に書く)。
    - どれかの所が、2 つのプロセスで流れるか、どのプロセスでも流れない形になっている(単独の節を 2 つ見る `if want <節> || want <節>` など)。
  - 結果の行(`結果: PASS <数> 件 / FAIL <数> 件`)が無い。時間切れ(終了コード 124)などのとき。
  - 節の確かめが 1 件も流れていない。
  - 節の外の確かめが、どれかのプロセスで落ちた。差し引きをやめ、最後の行は `結果: 件数は不明(上の「異常:」を見る)/ <秒> 秒` になる。
- 失敗したプロセスの出力は、最後にまとめて出る。全部のプロセスの出力を残すときは `--log-dir <フォルダ>` を付ける。
- 節を足すときは、次の決まりを守る。
  - 行頭に `if want <節>; then` と 1 行で書き、対の `fi` も行頭に置く。名前は引用符で囲まない。
  - 最上位の `if want <節>; then` の行のほかでは、want を呼ばない。その `if` に `else`・`elif` を付けない。
  - 節の中では、ほかの節が作った変数・関数・ファイルを使わない。分けて流すと、ほかの節は流れないため。
  - `run-loop-selftest.py` が流す前に止めるのは、正規表現が見つける形(上の「節の形を読めない」に挙げた形など)。
    - 正規表現で見るので、見つけられない書き方もありうる(例: 変数に入れた名前で呼ぶ `f=want; $f <節>`・実行中に組み立てた文字列を `eval` する)。
    - 止まらなくても、決まりを破れば件数が合わなくなる。決まりを守れば、どれも書かずに済む。
    - 呼び出しでない文字列でも止まることがある(例: コードの行の `echo "(want delta)"`、ヒアドキュメントの中の `we (want to) go`・`| want x |`・Python の `if want != got:`・`while want != 0:`)。そのときは、言い回しか変数の名前を変える(Python の変数名は want 以外にする)。
- 限界: 止めたときに、`loop-selftest.sh` が別のプロセスグループで起動した子プロセス(`loop.sh` など)が、`RUN_TIMEOUT` の秒数まで残ることがある。そのときは、残ったプロセスを pid を指定して止める。
  - `loop-selftest.sh` の一時フォルダ(`mktemp -d` で作る。既定は `/tmp/tmp.*`)も、後片付けが走らずに残ることがある。
  - 残った一時フォルダは、中断の行の後に `残った一時フォルダ(<節>。確かめてから消す): <パス>` と出る。中を確かめてから消す。
  - この表示の前に、止めた全部のプロセスの出力が閉じるのを、時間で切らずに待つ。別のプロセスグループの子プロセスが標準出力を開いたまま残ると、その子プロセスが終わるまで待つ。

#### hooks の節の揺れ(#435・2026-11-25 の記録)

- `hooks` の節が、混んだ全回帰テストの容器で時々落ちた(2026-11-07 に #431 の全回帰テストで見つけた)。落ち方は次の 3 つだった。
  - 止める印の「構造差分」の文が無い・節の終わりの「印つきのプロセスが残っていない」の 2 件(#431 で見つけた形)。
  - 節の終わりの「印つきのプロセスが残っていない」だけ。
  - `内部の失敗: 30(期待 30・実際 10)` の一群と、節の終わりの確かめ。
- 形は、どのテストのイテレーションで信号が届かなかったかで変わる、と仕組みから読んでいる(推測)。設定を書き換えるスタブ(`internal2`)なら 1 つ目、ほかのテストなら 2 つ目、設定を書き換えないスタブ(`internal`)なら 3 つ目になる。テストごとの記録は、2026-11-25 に同時 32 個で 96 回流した回(2 回落ちた)の `internal2` だけである。
- 原因(容器で再現し、記録で確かめた。2026-11-07 の回がこれによるかは推測):
  - 製品の `loop.sh` の補助 `supervisor-control` の `term`・`kill` は、信号を送る前に、監督(`loop-supervisor.py`)の `/proc/<pid>/stat` を `pidfd_open` の前後で 2 回読む。直す前は、(親 PID・開始時刻・状態の文字)の組が同じかを比べていた。
  - 状態の文字(`R`・`S`)は、監督が 20 ミリ秒ごとに眠って起きるたびに変わる。混んだ機械では 2 回の読みの間に変わり、補助は TERM を送らずに「消えた」(終了コード 3)で戻った。
  - `loop.sh` は、`term` の後、`--kill-grace` の秒数(`loop.sh` の変数 `KILL_GRACE`)+ 7 秒で、監督を SIGKILL する。`hooks` の節は `--kill-grace 2` で流すので名目は 9 秒で、記録では 11.0〜16.0 秒だった。監督は後片付けをせずに死ぬので、イテレーションの子が残り、止める印の理由が「残ったプロセス」になった。
  - 2026-11-07 の回の出力には、`loop.sh` が監督を SIGKILL したときの bash の知らせ(`Killed`)と、残ったプロセスがあった。上の流れと合う。
  - 容器(`workflow-test:run-all-8d79dffe3580`・git 2.56.0)で、main `01998b1` のコピーの `hooks` の節を同時 48 個で 192 回、3 回流した。落ちたのは 2 回・4 回・6 回だった。
  - 3 回とも、コピーにだけ調べの記録を足した(リポジトリは変えていない)。1 回目は監督の後片付けの時間と、`loop.sh` が補助の `term`・`kill` を呼んだ時刻、2 回目はさらに監督の起動と信号を記録した。
  - 3 回目(6 回落ちた回)は、さらに補助に、2 回の読みが食い違ったときの記録を足した。落ちた 6 回のすべてで、2 回の読みの状態の文字が `R` と `S` で入れ替わっていた。食い違いの記録は 6 件だけで、落ちた回と一対一だった。
- 直し(`loop.sh` の `cmd_supervisor_control`。配るプラグインの修正なので、`CHANGELOG.md` に節を足した):
  - 後の比較を (親 PID・開始時刻) だけにした。PID の再利用は今までどおり見分ける(`loop-supervisor.py` の `identity` と同じ比べ方。[`references/loop.md`](../plugins/dev-workflow/skills/ship-task/references/loop.md) の停止時の照合の約束とも同じ)。前の読みの `Z`(プロセスが終わって、回収を待っている状態)の確かめは変えていない。
  - `scripts/test_loop_supervisor.py` に、2 つのテストを足した。どちらも `term`・`kill` の両方で確かめる。
    - `test_state_change_after_pidfd_open_still_signals`: 状態の文字だけが変わっても信号を送る。
    - `test_parent_change_after_pidfd_open_does_not_signal`: 後の読みで親 PID が変わったら送らない。
- 確かめたこと:
  - 直す前の `loop.sh` では、`test_state_change_after_pidfd_open_still_signals` が `term`・`kill` とも終了コード 3 で落ちる。
  - わざと入れる誤り(変異)で確かめた。後の比較を `!= before` に戻すと `test_state_change_after_pidfd_open_still_signals` が、開始時刻だけにすると `test_parent_change_after_pidfd_open_does_not_signal` が落ちる。
  - 直した後に容器で `hooks` の節を繰り返し流して、落ちないかは未確認(この記録を書いた時点)。Issue #435 の完了条件 3 で、main を取り込んだ後の版で流し、結果は PR と Issue に書く。

## 全回帰テストの手順の経緯(run-all.py の前)

`run-all.py` の前は、次の手順で流していた。

1. `mkdir -p ~/.local/state/dev-workflow` で置き場を作る(今は `run-all.py` が作る)。
   - `test_pending_implementation.py` と implement-agent・implement-guard の selftest は、この置き場を「無ければ作り、空なら消す」。
   - 置き場が無いまま同時に流すと、一方が消した直後に、他方が中に作れず落ちることがある(既知の取り合い。implement-guard の selftest は、置き場を作り直して 3 回まで試すようにした。implement-agent の selftest と `test_pending_implementation.py` は直していない)。
2. 次の 6 つを同時に始める。
   - `LOOP_SELFTEST_TIMEOUT=6000 RUN_TIMEOUT=600 python3 -B scripts/run-loop-selftest.py`
   - `python3 -B scripts/run-tests.py`
   - review-agent・implement-agent・diff-snapshot・implement-guard の selftest(`bash plugins/dev-workflow/skills/do-task/scripts/<名前>-selftest.sh` の 4 つ)
3. 6 つすべての終了コードが 0 なら合格。

- `run-loop-selftest.py` を単独で流すときは、`LOOP_SELFTEST_TIMEOUT=6000 RUN_TIMEOUT=600` を自分で付ける(`run-all.py` は、環境に無いときだけ足す)。
  - `LOOP_SELFTEST_TIMEOUT` は、1 つのプロセス(節 1 つ)の全体の上限の秒数。既定は 1500 秒。
  - `RUN_TIMEOUT` は、止まった `loop.sh` を打ち切るまでの秒数(`loop.sh` の 1 回の起動ごと)。既定は 150 秒。
    - `loop-selftest.sh` で `RUN_TIMEOUT` を使うのは、`timeout -k 5 "${RUN_TIMEOUT:-150}"` の 1 か所だけ。延ばしても、確かめる中身は変わらない。
  - 600 にするのは、並べて流すと 1 つの節が遅くなるため。分ける前の judge の節(17 個のタスクを 1 回の `loop.sh` で回す)は、300 秒を超えることがあった。分けた後は、1 回の `loop.sh` の起動が 4 回に分かれ、1 回が短くなった(judge は 7 個・judge-fail は 6 個・judge-hang は 2 回で 2 個と 3 個。新しいタスクを 1 個足したので計 18 個)。
    - 2026-11-05 の容器で、`RUN_TIMEOUT=300` では judge の節が FAIL 19 件になった(`期待 0・実際 137`。300 秒の後の SIGKILL で止められた。下の表の 2 回目)。
    - `RUN_TIMEOUT=600` では 6 つとも合格した(下の表の 3・4・8 回目)。ただし、混んだ機械では 600 でも落ちることがある(5・7 回目と、表の下を見る)。
  - 1 本で流す `bash plugins/dev-workflow/skills/ship-task/scripts/loop-selftest.sh` には、前から `LOOP_SELFTEST_TIMEOUT=6000 RUN_TIMEOUT=300` を付けてきた(下の表の「変える前」は、この値で測った)。
  - 既定の上限のままだと、混んだ機械では変更前の main でも、時間切れ(rc 124)や「判定」の群の FAIL 15 件になった(2026-11-05、別の作業で 1 本で流したときの実測)。

## 時間の記録

### 2026-11-05(6 つを別々に同時に流していた時代)


- 2026-11-05 の容器での時間。変えた後の回は、流した順に番号を付けた。「ほかのコンテナ」は、同じ機械で動いていた、ほかのセッションのコンテナの数で、いつ見た数かも書いた:

| 流し方 | `RUN_TIMEOUT` | ほかのコンテナ | 全体 | unittest | loop-selftest | 結果 |
|---|---|---|---|---|---|---|
| 変える前: `run-tests.py` と、`bash loop-selftest.sh` を含む 5 本を同時に流す | 300 | 流している間に 30 秒ごとに見て 0〜2 個(3980 秒の回は未記録) | 3847〜3980 秒 | 513〜525 秒 | 3847〜3980 秒 | すべて合格 |
| 変えた後の 1 回目: 上の 6 つを同時に流す | 300 | 流している間に 30 秒ごとに見て 0〜1 個 | 1335 秒 | 534 秒 | 1335 秒 | すべて合格(loop-selftest は PASS 3546 件) |
| 変えた後の 2 回目: 同上 | 300 | 未記録 | 1481 秒 | 685 秒 | 1481 秒(judge の節は 634 秒) | judge の節が FAIL 19 件。ほかの 5 つは合格 |
| 変えた後の 3 回目: 同上 | 600 | 未記録 | 1410 秒 | 595 秒 | 1409 秒 | すべて合格(loop-selftest は PASS 3546 件) |
| 変えた後の 4 回目: 同上 | 600 | 未記録 | 1314 秒 | 588 秒 | 1312 秒 | すべて合格(loop-selftest は PASS 3547 件) |
| 変えた後の 5 回目: 同上 | 600 | ほかのセッションの全回帰テストのコンテナが動いていた(数は未記録。load の平均 17) | 2060 秒 | 1074 秒 | 2059 秒 | 落ちた(表の下) |
| 変えた後の 6 回目: 同上 | 600 | 始めた時 0 個 | 1511 秒 | 731 秒 | 1509 秒 | unittest の 1 件が落ちた(表の下)。loop-selftest は合格(PASS 3547 件) |
| 変えた後の 7 回目: 同上 | 600 | 途中から 2 個(load の平均は最大 31) | 2832 秒 | 1065 秒 | 2830 秒 | 落ちた(表の下) |
| 変えた後の 8 回目: 同上 | 600 | 始めた時 0 個 | 1475 秒 | 569 秒 | 1474 秒 | すべて合格(loop-selftest は PASS 3547 件) |

- 混んだ機械では、`RUN_TIMEOUT=600` でも時間切れで落ちる。落ちたら、ほかの重い処理が止まるのを待ってから流し直す。
  - 5 回目: judge でない humanconfig の節が FAIL 3 件。`test_loop_startup.py` が 19 件失敗し、`test_shell_requirements.py` が 1 件エラーになった。ほかの 4 本は合格。
  - 7 回目: judge の節が FAIL 9 件(`期待 0・実際 124`。1 回の起動が `RUN_TIMEOUT=600` に当たった)。`test_loop_startup.py` が 13 件落ちた(12 件は中の時間切れ 100 秒の後の SIGKILL〈`-9`〉、1 件は終了コード 91)。
  - `test_loop_startup.py` の落ち方を、出力が残っている回について Issue #352 で調べた。7 回目の 13 件と、#224 の作業の全回帰テストの 5 件は、どれも時間切れだった。5・6 回目は出力が残っておらず、理由は未確認。
    - `-9` と終了コード 124 は、1 通りの確かめの上限(当時 100 秒)に当たった。#352 で既定を 300 秒に延ばし、`LOOP_STARTUP_CASE_TIMEOUT` で変えられるようにした。
    - 終了コード 91 は、起動の印を待つ上限(当時 35 秒)に当たった。#352 で 100 秒に延ばした。
- 6 回目は、loop-selftest は合格し、`test_loop_startup.py` の 1 件(HUP の場合)だけが落ちた。始めた時のほかのコンテナは 0 個、load の平均は 4.19。落ちた理由(時間切れかどうか)は未記録(unittest の出力を残していない)。

- implement-guard-selftest(ほかの 4 本で最長)は、変える前に 811 秒、変えた後の 1 回目に 880 秒だった。
- 変えた後も、全体の時間は loop-selftest で決まる。
  - 節を 1 つずつ順に流した時間の和は 4065 秒(30 節の 4054 秒と、節の外だけのプロセスの 11 秒)。
  - 4 つずつ並べると、各節が遅くなる。1 回目は、31 プロセスの時間の和が 5289 秒(1.3 倍)になり、全体は 1335 秒だった。
  - 分ける前は、最も重い節は discover(順に流して 639 秒・並べて 904 秒)。次は breakers(437 秒)・judge(393 秒)・humanconfig(327 秒)。
  - 分けた後(2026-11-07 に順に流して)は、最も重い節が discover-stop(150 秒)。28 節の和は約 2100〜2200 秒。同じ機械でほかのセッションも動いていたので、値は回ごとに揺れる(`run-loop-selftest.py` の `WEIGHTS` のコメントを見る)。
  - `bash loop-selftest.sh` を 1 本で、ほかのテストと同時でなく流すと 3718 秒。

### 2026-11-06 の実測と模擬(run-all.py を作る前の調べ)

- 6 つとも合格した(容器・16 CPU)。全体は 1092 秒で、loop-selftest の節の和 4330 秒 ÷ 4 枠で決まった。

| 部 | 時間 |
|---|---|
| loop-selftest | 1092 秒 |
| unittest | 560 秒 |
| implement-guard-selftest | 781 秒 |
| implement-agent-selftest | 293 秒 |
| review-agent-selftest | 188 秒 |
| diff-snapshot-selftest | 81 秒 |

- unittest の全体の終わり(560 秒)を決めたのは、`test_integrate_guard.py`(447 秒に始まり 560 秒に終わった)。重みの表に無く、最後に始まったため。
- 件数: unittest 1780 件・loop-selftest 3546〜3548 件・review-agent 343 件・implement-agent 344 件・diff-snapshot 983 件・implement-guard 1731 件。
- 全部の単位を 1 つの共通の枠(16 枠でも 12 枠でも)に入れ、重い順に始めると、実測の時間で模擬して 781 秒になる(implement-guard-selftest を 1 本で流すとき。その後は、最も重い単位で止まる)。
  - 模擬に使った単位の時間は、6 本を同時に流したとき(CPU の時間 ÷ 壁時計の合計が約 11.3、load の平均 12.6)に測った値。1 つの枠に詰めると合計が上がり、単位の時間は延びうる。
  - 時間切れまでの余裕: `test_loop_startup.py` の最長のテスト 159 秒に対して 1 通りの上限 300 秒。judge の節の最長の 1 回 254 秒に対して `RUN_TIMEOUT` 600 秒。
- 全回帰テストの番では、load の平均と最大、`test_loop_startup.py` の各シャードと judge の節の時間を記録する。時間切れで落ちたら、`-j` を減らして流し直し、既定を下げる案を報告に書く。

