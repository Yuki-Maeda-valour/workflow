# Rust の土台と共有の約束

このフォルダには、段階 0a(#442)の土台、段階 1a(#448)の保存先解決、C0a(#453)の共通入出力、C0b(#456)の上限と保持実体の検査、C0c(#458)の単一子の実行と回収を実装しています。
R4Sのうちloop-state用YAML・機密指定・globの純粋部品は、#454の調査を基に#462で追加しました。
S3I(#474・#475・#476・#579)の`implement-guard`の6サブコマンドと、S3D(#472)の`diff-snapshot`の全モードは、D3(#626)で製品の登録表に足しました([D3の節](#diff-snapshotとimplement-guardの製品への登録d3))。
`resolve-task-dir` は段階 1b で配布済みです。S2Lの`loop-state`とS2Eの設定とスクリプトの比較(無人ループを始めたときと今で、設定とスクリプトが同じかを比べる検査。`environment-guard`)は、製品の登録表に接続済みです(下の段落)。
  - D2(#542)からは、この2つが使う次の部品も配る実行物に入っています: C0aの共通入出力・C0bの`Budget`と保持実体の部品(`dev_workflow_platform::fs`)・R4Sの純粋部品と`workflow-yaml-parser`・task-digestとR4Bの`stdout_columns`・R4Bの`r4b_support/unicode.rs`・R4Rの`coerce_c_locale`と`S_IF*`の定数・S3DのYAMLの再帰の上限の部品(`s3d_profile/parser_budget.rs`。R4Sの部品が読み込む。製品では動かない)。
  - D3(#626)からは、S3DとS3Iの部品と、S3Iが使うR4Rの部品(`commands/restore_taskmd`)・R4Xの`wait_once`も入っています。
  - C0cの部品と、task-digest・R4B・R4Rのコマンド(`restore-taskmd`)と、R4Gの部品は、開発用ソースだけにあり、製品の登録表にも配る実行物にも入っていません。どれも既存のCLIへ未接続です。
R4U(#480)の文書のリンク検査の部品も開発用ソースだけにあり、既存のCLIへ未接続・未配布です。
R4Aの残り5本(#471)の解析補助も開発用ソースだけにあり、既存のCLIへ未接続・未配布です。
D2(#542)で、S2Lの`loop-state`とS2Eの`environment-guard`(直接の形)・`environment-guard-held`(読み込み器を経た形)を、製品の登録表に足しました([D2の節](#製品への登録と新しい読み込み器d2))。
  - D2(#542)から、配る実行物に入っています。呼ぶのは、`DEV_WORKFLOW_ENGINE=rust`のときの`loop.sh`だけです。未設定・`legacy`では、旧版のPythonを使います。
R4H(#548・#549・#550)の`host-check.py`の9コマンドは、開発用ソースだけにあります。製品の登録表にも配る実行物にも入っていません。
R4J(#498)のIssue本文の取得・更新・作成の部品は、開発用ソースだけにあります。製品の登録表にも配る実行物にも入っていません。
R4K(#588)の実装の担当の選択の保存の部品も、開発用ソースだけにあります。製品の登録表にも配る実行物にも入っていません。
R4N(#546)の確認済みSHAの公開の部品も、開発用ソースだけにあります。製品の登録表にも配る実行物にも入っていません。
R4V-1(#590)のreview-guardの土台と`start`・`take`・`seal`の部品と、R4V-2(#591)の`verify`・`attest`・`finalize`・`pr-evidence`の部品も、開発用ソースだけにあります。製品の登録表にも配る実行物にも入っていません。
R4M-1(#605)のintegrate-guardの土台と`check`・`exclude`・`worktree`の部品と、機密指定の部品`secret_profiles`と、R4M-2(#606)の`merge`・`stage-resolved`・`commit`の部品も、開発用ソースだけにあります。製品の登録表にも配る実行物にも入っていません。
現在の配布状況は [README.md](../README.md) を参照してください。
内部の版は `0.1.0` です。配布プラグインの版とは別に管理します。
`probe --json` は実行環境とビルド情報を JSON で返します。
`probe --self-sha256` は自己の実行ファイル全体の SHA256 を返します。
どちらも末尾改行付きの標準出力と終了 0 を返します。
不正な引数は終了 2、自己のファイルを読めない場合などの実行時エラーは終了 1 です。
既存のCLIは実行時に外部コマンド・ネットワーク・設定ファイルを使わず、状態ファイルを作りません。

## タスク保存先の解決(段階 1a)

`dev-workflow resolve-task-dir --project-root ROOT [--task-dir PATH]` で保存先を解決します。

- `--project-root` は必須です。`--task-dir` の省略と空文字は区別します。
- 成功は JSON の標準出力と終了 0、解決失敗は JSON の標準出力と終了 1、候補複数は JSON の標準出力と終了 2 です。これらの標準エラーは空です。
- 引数の検査は Python 3.10 の旧版に合わせます。ファイルの作成・変更、タスク本文の読み取りは行いません。
- 一覧を読めても子の情報を取得できない権限条件では、旧版の未処理の `PermissionError` と Rust の JSON エラーの差を認めます。
- 非 UTF-8 のパスを `utf-8:strict` で出力すると、旧版は JSON 出力時に `UnicodeEncodeError` で終了します。Rust は元のバイトを保ちます。この差を認める条件と出力先は [設計の記録](../docs/design.md#タスク保存先の解決段階-1a)にあります。
- 旧版との通常の比較、権限と非 UTF-8 の専用検査は [検査手順](../docs/testing.md#タスク保存先の比較段階-1a)にあります。

## 部品とコマンドの登録

- `crates/cli`: 引数を `OsString` のまま受け取る入口です。
- `crates/core`: 終了コード・入出力処理・処理量と時間の上限・検査付き読取り・単一子実行・loop-stateの純粋部品・ビルド情報を持ちます。
- `crates/platform`: OS 固有の処理を置く境界です。C0bの保持実体と属性検査、C0cの直接子とパイプの操作、R4Rのタスク本文の復元が使うOSの操作(`restore_taskmd`)、S2Lの保持入力・保存・直接子の接続(`loop_state`)と起動時の信号の初期化(`loop_state_signal`)、Linuxのテスト用のopenの監視(`loop_state_watch`)を持ちます。
  - S3I-AとS3I-Bの検査専用入口が使うOSの操作(`implement_guard`)も持ちます。
  - R4Gの起動前の状態の記録・fd相対の読取り・旧版と同じ子の実行(`r4g`)も持ちます。
  - R4Jの旧`subprocess.run`と同じ子の起動と待ち・Cの標準エラーと同じ書き込み(`issue_body`)も持ちます。
  - R4Nの旧`subprocess.run`と同じ子の起動と待ち・PRの本文を開いて読む操作(`publish_guard`)も持ちます。
- `crates/yaml-parser`: R4S用の固定したYAML解析部品です。上流の版と局所修正は [UPSTREAM.md](crates/yaml-parser/UPSTREAM.md)にあります。
- `platform` 以外の自作 crate(Rust の部品単位)は `#![forbid(unsafe_code)]` を使います。
- `platform` は `#![deny(unsafe_op_in_unsafe_fn)]` を使います。公開する関数は安全な関数に限ります。
  - 例外は、R4U の `check_links::capture_before_main` と、R4G の `r4g::startup::record_before_std`(`#[doc(hidden)]`)と、S2E の `environment_guard::capture_inherited_sigpipe`(`#[doc(hidden)]`)です。いずれも main の前に static から呼ぶ形でだけ使います([R4U の節](#r4ucheck_linksの文書のリンク検査))。
  - S2E の `capture_inherited_sigpipe` は、D2(#542)から製品の入口 `src/main.rs` も、マクロ `s2e_record_startup_state!` で載せます。

`crates/cli/src/commands/mod.rs` の `COMMANDS: &[Command]` が名前と関数の固定表です。
`Command` は `name: &'static str` と `run: fn(&[OsString], &mut CommandIo<'_>) -> CommandResult` を持ちます。
関数へ渡す引数にはコマンド名を含めません。同じ実行期間の入出力も渡します。
登録済みの `probe` と `resolve-task-dir` は、短い変換関数から既存の本体を呼びます。
D2(#542)で足した `loop-state`・`environment-guard`・`environment-guard-held` は、標準出力と標準エラーへ旧版と同じ順に直接書き、終了コードだけを返します(最終出力は空)。
  - 製品の bin のテストのビルド(`cfg(test)`)では、2 つのモジュールを組みません。登録表の名前と呼出し口だけを持つ小さな置き換えを使います。2 つのモジュールの単体テストは、検査専用の入口(`cargo test --example loop_state_fixture`・`--example s2e_contract`)で流します。
`resolve-task-dir` は `commands/resolve_task_dir/` に置きます。今後の機能も `commands/<名前>/mod.rs` に追加します。
`probe.rs` は段階 0 の試しのコマンドとして単独ファイルに置きます。

`--version` と `--help` は `main.rs` が受け持ちます。
引数なし、未知のコマンド、ほかの引数を伴う全体のオプションは終了 2 です。
コマンド固有の引数検査は各関数が受け持ちます。

## 終了コードと入出力(C0a)

`dev_workflow_core` は次の型と関数を公開します。

| 名前 | 約束 |
|---|---|
| `ExitCode` | `new(u8)` と `as_u8()` で0〜255を保持・返却する。`SUCCESS`・`RUNTIME`・`USAGE` は0・1・2 |
| `CommandOutput` | 最終の `stdout: Vec<u8>`・`stderr: Vec<u8>` と `code: ExitCode`。`stdout(...)` は標準出力と終了0を作る |
| `CommandResult` | `Result<CommandOutput, CommandError>`。`Ok` でも任意のu8終了値と最終出力を返せる |
| `CommandError` | `Runtime(String)` と `Usage(String)`。`runtime(...)`・`usage(...)` で作れる |
| `CommandIo::read_input(&mut [u8])` | 指定バッファへ1回だけ読み、`io::Result<usize>` を返す。先読み・再試行・文字変換をしない |
| `CommandIo::write_stdout(&[u8])`・`write_stderr(&[u8])` | 生バイトを `write_all` し、同じ出力先の `flush` 成功後に `Ok(())` を返す |
| `execute(command)` | 実際の標準入出力を借用し、`execute_to` を呼ぶ。CLIが使う入口 |
| `execute_to(input, stdout, stderr, command)` | `&mut dyn Read` と2本の `&mut dyn Write` を借用する。処理へ `&mut CommandIo` を渡し、最終の `ExitCode` を返す |
| `emit(result)` | 標準出力・標準エラーへ書き、`ExitCode` を返す |
| `emit_to(result, stdout, stderr)` | 書き込み先を指定する同じ処理。テストにも使う |

```text
main -> execute -> 登録表の関数(args, io)
                    |-- 途中出力 -> flush -> 入力待ち
                    `-- CommandResult -> emit_to -> ExitCode
```

- `CommandIo` は借用した入出力だけを使います。ファイルやプロセスは開きません。
- 入力の短読・EOF・エラーはそのまま返します。`Interrupted` も再試行しません。入力エラーを保持して終了1にせず、コマンドが終了値を選びます。
- 途中出力は呼出順に行います。別パイプの読取り側が観測する順序までは保証しません。最終出力は既存の標準出力→標準エラーの順です。
- `CommandOutput` のバイト列には接頭辞や改行を追加しません。無出力の停止や固定の文言も、そのまま表せます。
- `CommandError` は標準エラーへ `dev-workflow: <理由>\n` の形で書きます。
- `resolve-task-dir` の解決失敗は `CommandOutput` で JSON の標準出力を返します。既存の `probe` の出力と終了値は変えません。
- 書き込みと `flush` はどちらも確認します。`BrokenPipe` も終了 1 です。
- 最初の出力失敗を保持します。後続の通常出力は書込みも `flush` もせずエラーを返します。コマンドが失敗を無視しても、実行入口は最終出力を止めて終了1にします。
- 標準出力の失敗では、標準エラーへ `dev-workflow: 標準出力に書けません: <理由>\n` を一度だけ試みます。標準エラーの失敗では追加診断を出しません。既に出たバイト列は取り消せません。
- 数値の終了値をシグナル終了と同一視しません。シグナル変換、時間や処理量の上限、ファイル保護、子プロセス監督はC0aに含みません。失敗を無視したコマンドの強制中断もしません。

C0bのファイル保護と上限、C0cの単一子実行は下の節に記します。子孫全体の監督は後続のR4Qの責務です。
分割と依存順は [設計の記録](../docs/design.md#共通の終了値と入出力c0a)、実プロセスでの確認は [検査手順](../docs/testing.md#共通の終了値と入出力の検査c0a)にあります。
#448の権限・非UTF-8出力の差は、保存先の専用比較だけに適用します。

`build_info` の定数は `NATIVE_VERSION`・`SOURCE_INPUT_SHA256`・`RUSTC` です。
`RUSTC` は `rustc --version` の末尾改行を除いた値です。
`--version` は `dev-workflow 0.1.0 (source_input_sha256: <小文字64桁>)\n` を返します。
`--help` は `--version`・`--help`・`probe --json`・`probe --self-sha256`・`resolve-task-dir`・`loop-state`・`environment-guard`・`environment-guard-held` の 8 つの使い方を表示します(後ろの 3 つは D2〈#542〉で足しました)。

## 処理量と時間の上限・保持実体の検査(C0b)

[Issue #456](https://github.com/Yuki-Maeda-valour/workflow/issues/456)で、共通部品を実装しました。
#456では既存のCLIへ接続しませんでした。D2(#542)からは、上限の部品(`Budget`)を製品の`environment-guard`が使い、保持実体の部品(`HeldDir`・`HeldFile`・`FileSnapshot`・`SnapshotMatch`・`FsError`)を製品の`loop-state`が使います。YAML解析、機密指定の解釈、状態の走査、子プロセス監督は含みません。

### 呼出元が持つ上限と期限

`dev_workflow_core::budget` は次の型を公開します。

| 名前 | 約束 |
|---|---|
| `BudgetLimits` | `items`・`total_bytes`・`file_bytes` を `u64` で渡す。既定値は持たない |
| `Budget::new(limits, deadline)` | 呼出元の絶対期限 `Instant` と上限を保存し、累積値を0から始める |
| `items()`・`bytes()`・`deadline()`・`limits()` | 現在の値を返す。累積値のリセットや期限の延長は公開しない |
| `check_time()` | 現在時刻が期限を超えると拒否する。期限との等値は受け付ける |
| `remaining()` | 正の残時間を返す。期限との等値と超過は拒否する |
| `add_items(n)`・`add_bytes(n)` | 指定値を加えてから、それぞれの上限を検査する。超過した消費量も戻さない |
| `check_file_bytes(n)` | 1ファイルの上限だけを検査する。累積値は増やさない |
| `BudgetError` | `Deadline`・`Items`・`FileBytes`・`TotalBytes`・`Overflow` を区別する |

- 加算と1ファイル上限の検査は、自動では時刻を検査しません。呼出元が必要な順で組み合わせます。
- 数値が収まらない加算は `Overflow` です。値を折り返さず、それ以後は項目数とバイト数の両方の加算を拒否します。
- 読取りへは同じ `&mut Budget` を渡します。複数ファイルの途中で累積値と期限を作り直しません。
- 期限は、処理が明示的に時刻を確認する方式です。停止中のOS呼出しを期限で中断する保証はありません。C0cもこの限界を持ちます。

### 同じフォルダとファイルを保持する型

`dev_workflow_platform::fs` は、開いた実体を指すOSの識別子(fd)を型の内側に保持します。
所有する型の破棄で閉じます。識別子の取出し・複製や読取り位置の変更は公開しません。

| 名前 | 約束 |
|---|---|
| `FileSnapshot` | `dev`・`ino`・`mode`・`size` と、秒・ナノ秒に分けた `mtime`・`ctime` を保持する |
| `SnapshotMatch::Full` | 実体を識別する `dev`・`ino`、種類と権限の `mode`、容量、更新時刻、属性変更時刻をすべて比べる |
| `SnapshotMatch::DirectoryPath` | `dev`・`ino`・種類・権限を比べる。子の増減で変わるフォルダの容量と時刻は比べない |
| `HeldDir::open_absolute(path)` | 絶対パスの各段をリンクを辿らず開き、直前の属性と `DirectoryPath` で比べる |
| `HeldDir::metadata(name)` | 保持した親を基準に、リンクを辿らず子の属性を取得する |
| `HeldDir::open_dir(name, expected, comparison)` | 同じ親から子フォルダを開き、指定した比較項目で直前値を検査する |
| `HeldDir::verify_entry(name, expected, comparison)` | 保持した親の下の名前を再検査する。必要な呼出元が明示的に使う |
| `HeldFile::open_at(parent, name, expected)` | 同じ親から通常ファイルを開く。直前値と開いた実体を `Full` で比べる |
| `HeldFile::snapshot()`・`verify_unchanged()` | 同じ保持実体の属性を取得する・開いた時点から変わらないことを検査する |
| `HeldFile::begin_read()` | 本文を読む前に使用開始を記録し、排他的な `ReadSession` を1回だけ作る |
| `ReadSession` | `read_chunk(&mut [u8])`・`opened_snapshot()`・`verify_unchanged()` を公開する。本文はこの型だけが読める |
| `FsError` | `Io`・`InvalidInput`・`NotRegular`・`NotDirectory`・`Changed`・`AlreadyRead` を区別する |

- パスと名前は非UTF-8のバイトを保ちます。子の名前は空・`/`・NULを拒否します。
- `open_absolute` は `.`・`..` を消さず、実体を順に辿ります。パスの正規化や指定ルートへの閉じ込めは行いません。
- 開くときは `NOFOLLOW`・`NONBLOCK`・`CLOEXEC` を指定します。FIFOで書き手を待ちません。
- `FsError::Io` はOSのエラー種別と数値を保ちます。`is_not_found()` が真になるのは `ENOENT` だけです。`ENOTDIR`・`EACCES` などを不在へまとめません。
- 使用開始後は、未読のままセッションを破棄しても、空読取り・EOF・失敗の後でも `AlreadyRead` です。
- 親のパスが差し替わっても、保持した旧親から旧本文を読めます。最後に親のパスを必ず再検査する条件は追加しません。

### 検査付き読取り

`dev_workflow_core::fs::read_verified(&mut HeldFile, &mut Budget)` は `Result<Vec<u8>, ReadError>` を返します。
`ReadError` は `Fs(FsError)` と `Budget(BudgetError)` を区別します。

```text
保持した親 -> 子の属性 -> リンクを辿らず開く -> Full で比較
                                               |
使用開始を記録 -> 宣言サイズの上限 -> 65536 バイトずつ読む
                                               |
非空の読取り -> 期限 -> 総バイト加算 -> 1ファイル上限
                                               |
EOF -> 同じ実体を Full で再検査 -> 本文だけを返す
```

- 最初に使用開始を記録します。宣言サイズや期限などで最初の呼出しが拒否されても、再呼出しは `AlreadyRead` です。OSの追加呼出しも予算の追加消費もありません。
- 毎回65536バイトを要求します。残り予算に合わせて短くしません。短読後もEOFまで続けます。
- 非空の読取りごとに、期限確認→実際の総バイト加算→今回のファイルの累積バイト上限の順で検査します。EOFでは加算しません。
- 項目数の加算、宣言サイズによる総量の予約、実読取り量と宣言サイズの一致判定は行いません。
- `Interrupted` は期限を確認して再試行します。それ以外の読取り失敗は返します。
- EOFの後は同じ実体の属性を再検査します。途中で失敗した場合は本文を返さず、消費量も戻しません。

#454の既定値・不在の扱い・YAML解析前の閉鎖など、後続の呼出元へ残す責務は [設計の記録](../docs/design.md#処理量と時間の上限保持実体の検査c0b)にあります。
旧版との53組の比較、新APIの1件、比較器の自己テスト19件と必須の実行経路は [検査手順](../docs/testing.md#処理量と保持実体の検査c0b)にあります。

## 単一子の実行と回収(C0c)

[Issue #458](https://github.com/Yuki-Maeda-valour/workflow/issues/458)の部品は、直接起動した子1個だけを実行・停止・回収します。
子孫全体の停止や不在を保証するAPIではありません。配布物・既存の呼び出し元・旧Python・版・CHANGELOGは変更していません。

`dev_workflow_core::process` の入口は次の形です。

```rust
pub fn run_child<E>(
    command: &mut Command,
    input: ChildInput<'_>,
    budget: &mut Budget,
    deadlines: ChildDeadlines,
    cancel: &AtomicBool,
    consumer: impl FnMut(OutputStream, &[u8], &mut Budget) -> Result<(), E>,
) -> Result<ChildOutcome, RunFailure<E>>
```

| 型・引数 | 約束 |
|---|---|
| `Command` | `std::process::Command`。呼出元が引数・環境・作業フォルダを決める。3本の標準入出力だけをパイプへ上書きする |
| `ChildInput` | 借用する固定 `bytes: &[u8]` と `broken_pipe: BrokenPipePolicy`。空入力と全送信後はstdinを閉じる |
| `BrokenPipePolicy` | 未送信bytesがあるときのEPIPEや子終了を、`Reject`は `InputClosed`、`Close`は入力閉鎖後の続行とする |
| `ChildDeadlines` | `execution`・`cleanup` は呼出元が作る絶対時刻 `Instant`。`cleanup < execution` を起動前に拒否する |
| `cancel` | 呼出元の `AtomicBool` がtrueなら取消。OSの信号を捕捉する設定ではない |
| `OutputStream`・`ChildStream` | 前者は `Stdout`/`Stderr`、後者は入出力失敗の `Stdin`/`Stdout`/`Stderr` を区別する |
| `ChildStatus` | `Exited(ExitCode)` と `Signaled(i32)`。0〜255の数値と実際の信号番号を変換せず分ける |
| `ChildOutcome` | 回収した `status`、`input_written: usize`、`input_closed_early: bool`。未送信分を送信済みとしない |
| `RunCause<E>` | `InvalidDeadlines`・`Cancelled`・`Deadline`・`Spawn`・`Setup`・`Poll`・`InputClosed`・`Io { stream, error }`・`Wait`・`Consumer(E)` |
| `RunFailure<E>` | `cause`、任意の `status`、入力の送信量と早期閉鎖、`kill_error`・`wait_error`、`cleanup_expired`、`pending_child: Option<Child>` |

### 入出力・予算・期限

- consumer(受け取ったバイト列を処理する呼出元の関数)へ非空の出力だけを渡します。C0aの `CommandIo` へ直接書き、途中の `flush` も使えます。失敗は `Consumer(E)` として返します。
- 同じC0bの `&mut Budget` を渡します。共通部は項目数・総量・1ファイルの量を加算しません。stdout/stderr別の上限、計数順、出力の保持と破棄はconsumerが決めます。受理した途中出力と消費量は失敗後も戻しません。
- 起動前の順序は不正な期限→取消→実行残時間です。実行期限は `Budget::deadline()` と `execution` の早い方です。下位で予算・期限を作り直したり延長したりしません。
- 3本を待たずに読み書きできる設定にします。`poll`の待ちは残時間と20msの短い方です。1周回にstdin・stdout・stderrを各1操作、最大65536bytesずつ進めます。
- 各出力内のバイト順序を保ちます。stdoutとstderrをまたぐ順序は定めません。子の回収と全パイプの終了を確認してから成功を返します。
- 数値0以外や信号終了でも、入出力と回収が完了すれば `Ok` になり得ます。用途別の成否と最終の終了コードは呼出元が決めます。

### 失敗時の停止と未回収の所有権

```text
実行失敗 -> 親側3パイプを閉じる -> 未回収なら終了確認
  生存を確認 -> 直接子へKILLを1回 -> 固定のcleanup期限内で回収
  非再試行のwait失敗 / 回収期限切れ -> 最初の原因と未回収Childを返す
```

- 回収済みの子へ信号を送りません。最初の原因と、後の `kill_error`/`wait_error` を分けて保持します。KILL失敗後に終了を確認できても、成功へ変えません。
- cleanup期限が既に切れていても、初回の非待機確認、必要なKILL、直後の非待機確認だけは行います。待機後・再試行前は絶対期限を確認します。回収不能なら `cleanup_expired=true` と未回収の所有権を返します。
- `try_wait` は `EINTR`/`EAGAIN` だけを期限内で再試行します。それ以外の失敗後は、残るパイプの閉鎖以外のOS操作を追加しません。通常実行中なら `cause=Wait` と `wait_error` に同じエラー情報を残します。cleanup中なら元の原因を保ちます。
- `pending_child` は親側のパイプを閉じた `std::process::Child` です。呼出元が保持し、明示的に追加回収してください。型の破棄だけで回収済みにはなりません。非再試行のwait失敗で返す `cleanup_expired` は、その時点で期限へ達したかを示します。
- 孫が出力パイプを保持すると、元の実行期限で失敗します。直接子の終了状態は保持します。パイプを閉じて生きる孫は、直接子の成功後も残り得ます。
- 期限と取消は処理の合間に確認します。consumerの停止・panic、停止中のOS呼出し、実行順の遅延を強制中断しません。親死亡後の停止・回収も保証しません。
- 親のSIGTERM/SIGINT/SIGHUPの捕捉・再送、他の回収処理やSIGCHLDの自動回収との競合は対象外です。プロセスグループ(信号をまとめて送れるプロセスの集まり)と子孫全体の監督はR4Qへ残します。
- YAML解析・機密指定・状態保存・走査へは接続していません。取得済みbytesを扱うR4Sの純粋部品は下に記します。#454の用途別の入出力上限・検査順序は後続の呼出元が受け持ちます。

設計判断は [design.md](../docs/design.md#単一子の実行と回収c0c)、専用比較と未確認条件は [testing.md](../docs/testing.md#単一子の実行と回収の検査c0c)にあります。

## loop-state用の純粋部品(R4S)

`dev_workflow_core::loop_state`は、渡された入力だけでYAML解析・機密指定・glob(パスのパターン)照合を行います。
ファイル・Git・環境・時刻を読み取らず、外部Pythonを起動しません。
#462では公開CLI・配布・呼出元を変えませんでした。D2(#542)からは、この部品(同梱のYAML解析の`workflow-yaml-parser`を含む)を製品の`loop-state`が使い、文字番号の列(`CodepointString`)を製品の`environment-guard`も使います(配る実行物に入っています)。

| 公開API | 入力と結果 |
|---|---|
| `CodepointString::try_from_codepoints(Vec<u32>)` | Unicodeの文字番号を保持。0〜0x10FFFF以外は`InvalidCodepoint { index, value }` |
| `CodepointString::as_codepoints()` | 保持した`&[u32]`を返す。`From<&str>`も使える |
| `LegacyIntLimit::from_python_value(i64)` | 0、または640〜2,147,483,647を受ける。無効値は`InvalidLegacyIntLimit { value }` |
| `profile_patterns(raw: &[u8], int_limit: LegacyIntLimit)` | 取得済みUTF-8 bytesを解析し、`Result<Vec<CodepointString>, ProfileError>`を返す |
| `canonical_secret_patterns(&PatternInput)` | 指定の型とglobを検査し、同じ結果型で既定3件と初出順の指定を返す |
| `default_secret_patterns()` | `.env`・`.env.*`・`.dev.vars`を順に返す |
| `secret_path(&CodepointString, &[CodepointString])` | パスが指定のいずれかに一致するかを`bool`で返す |

- `CodepointString`の内部は非公開の`Vec<u32>`です。surrogate(UTF-16の代用符号の値)も1個ずつ保持します。空列やNULは文字型では受け、機密指定の検査で判断します。JSONを通して2個を1文字へ合成しません。
- `PatternInput`は`NotList`または`List(Vec<PatternItem>)`です。要素は`Text(CodepointString)`と`Other`に分けます。全要素の型検査を終えてからglobを検査します。
- `ProfileError`は解析・構築失敗の`UnreadableYaml`、配列や文字列の型違いの`NotStringList`、不正な指定の`InvalidGlob`です。`message()`は順に`secret_paths を安全に読めない`、`secret_paths が文字列配列でない`、`secret_paths に不正な glob がある`を返します。
- `LegacyIntLimit`の0は制限なしです。呼出元が旧Pythonの整数変換設定を渡します。環境を読む既定構築や、新しい4300桁制限はありません。
- `profile_patterns`は全ノードの明示重複を構築前に検査します。続いて旧SafeLoaderの構築順序とmergeを再現します。SafeLoaderが構築しない子まで一律に拒否しません。
- `secret_path`は指定の正規化や機密指定の検査を加えません。大小文字はCPython 3.10・Unicode 13.0.0の固定表を使い、LFと`/`の扱いも旧版のままです。
- 唯一の承認済み差は、Pythonの再帰上限だけによる拒否です。有限な入力をRustの反復処理では受け付けます。新しい深さ・容量上限は設けません。scalarの自己参照や未知の失敗は許可しません。
- ファイルの不在判定、C0b/C0cへの接続、S2Lの全7コマンド・状態保存・走査、R4A/B・R4Q、他用途の移植は含みません。公開CLI・配布物・呼出元・版・`CHANGELOG.md`も変更していません。

調査元は [Issue #454](https://github.com/Yuki-Maeda-valour/workflow/issues/454)、実装契約は [Issue #462](https://github.com/Yuki-Maeda-valour/workflow/issues/462)です。
構文・順序・globの規則と承認の範囲は [design.md](../docs/design.md#loop-state用の純粋部品r4s)、必須比較と未確認条件は [testing.md](../docs/testing.md#loop-state用の純粋部品の検査r4s)にあります。

## 本文の正規化と確認用の値(R4A task-digest)

#460で、旧`task-digest.py`と同じ結果を返す専用部品を実装しました。
製品CLIの登録・help・配布・既存の呼び出し元には接続していません。D2(#542)からは、端末の幅を読む`dev_workflow_platform::task_digest::stdout_columns`だけを、製品の`loop-state`が使います。

- `crates/cli/src/commands/task_digest/normalize.rs`の`body`が正規化本文を返し、`digest`が`sha256:`とSHA-256の先頭16桁を返します。
- 同じ専用モジュールの`run`は`CommandIo`から入力を借り、`CommandOutput`を返します。`execute_to`はC0aを入力専用に使い、実出力は`output::emit_fd_to`へ渡します。共通の出力処理へ替えないでください。
- `platform::task_digest::RegularPath::inspect`はリンクを辿って通常ファイルを確認します。`open`は待たずに開いて同じfdの種類を調べ、`RegularFile::read_chunk`はその実体だけを読みます。
- `stdout_columns`はstdoutの端末幅を調べます。`is_linux_full`は実際のwriterと同じfdの種類・デバイス番号を調べます。パスを開き直しません。
- `COLUMNS`はPythonの整数変換の桁数上限を含めて判定します。有効な`PYTHONINTMAXSTRDIGITS`の0または640以上を反映し、既定は4300です。
- 特殊な入出力3条件だけ、終了1と空stdoutを維持して旧例外の詳細を固定診断へ変えます。通常の出力失敗は終了120、stderr書込み失敗はバッファなし時1を保ちます。
- [専用テスト](crates/cli/tests/task_digest.rs)だけが専用部品を参照します。`cargo test --locked`の通常起動でPython比較と自己検査へ必ず進みます。

正規化規則、ファイルの保証範囲、限定差の厳密な条件は [design.md](../docs/design.md#本文の正規化と確認用の値r4a-task-digest)にあります。
件数と手元Linux実測、4機種の必須経路、未確認条件は [testing.md](../docs/testing.md#task-digestの比較r4a)にあります。

## origin判定とGit設定の確認値(R4B)

#461で旧Python2本に対応する専用モジュールを実装しました。製品CLIの登録・help・配布・既存呼出元は変えていません。D2(#542)からは、端末の幅を読む`dev_workflow_platform::r4b_process::stdout_columns`を製品の`environment-guard`が、印字できる文字の表`r4b_support/unicode.rs`を製品の`loop-state`が使います。

- `crates/cli/src/commands/origin_repo::run`は、`--dir`を受けて7項目のorigin判定を返します。Gitは無期限、`ssh -G -- git@github.com`だけ10秒です。接続は行いません。
- `crates/cli/src/commands/git_config_digest::run`は、設定の所在・種類・リンク字面・順序付き項目のASCII JSONからSHA-256を作ります。各Gitは10秒です。
- `--expect`一致は無出力・終了0、不一致は既存診断・終了1、不正形式と読取り失敗は終了2です。
- `crates/cli/src/commands/r4b_support/`は専用の引数・文字化・JSON・Git引数を持ちます。ファイル操作とGitへ渡す引数・環境の生バイトは保ちます。
- `platform::r4b_process::capture(&mut Command, Option<Duration>)`は、`Captured { code, stdout, stderr }`または`Failure::{Timeout, Io}`を返します。信号終了は負の番号です。
- stdinは`/dev/null`です。時間切れでは直接子だけをkill/waitし、親のパイプを閉じます。孫のEOFや読取りスレッドを待ちません。子孫全体の停止を保証せず、C0cへ一律に接続しません。
- `platform::r4b_process::metadata`・`read_link`が生パスで不在・種類・リンク字面を調べます。C0bのリンク拒否・実体保持・再検査は追加しません。
- 有効な`COLUMNS`を優先します。無効・0・負値・未設定なら`stdout_columns`で実端末幅を調べ、取得失敗時だけ80へ戻ります。
- `crates/cli/examples/r4b_contract.rs`が`args_os()`からコマンド名を除いて各`run`へ渡します。最終出力はC0aの`emit`へ渡します。`R4B_OUTPUT_FAULT`はこの検査入口だけの故障注入です。

承認済みの差は [設計のR4B節](../docs/design.md#r4bに限る承認済みの差)に限ります。
originのGitの不正UTF-8は空stdout・終了1・固定診断、SSHの不正UTF-8は従来の拒否JSONです。
書き込み/flush故障はC0a・終了1で、途中出力と診断先故障を分けます。
Pythonの文字コード設定による引数・表示幅・パス材料等の解釈差はUTF-8＋`surrogateescape`へ固定し、標準出力と標準エラーは常にUTF-8です。
originのGit/SSH出力は厳密なUTF-8のままで、旧版の通常比較を緩めません。

[必須の実行手順と検証範囲](../docs/testing.md#r4bの比較)に従ってください。
通常の`cargo test --locked`だけではexampleの単体検査と旧版比較は完了しません。

## タスク本文の復元の内部部品(R4R)

#473で旧helper `restore-taskmd.py` と同じ結果を返す部品を実装しました。製品CLIの登録表・help・配布・既存呼出元(`implement-guard.sh` など)は変えていません。D2(#542)からは、地域設定の書き換え(`coerce_c_locale`)を製品の`environment-guard`・`loop-state`が使い、ファイルの種類の定数(`S_IFDIR`・`S_IFLNK`・`S_IFMT`・`S_IFREG`)を製品の`environment-guard`が使います(定数は`platform/src/environment_guard.rs`が再公開し、`coerce_c_locale`は同じファイルの同じ名前の関数が呼びます)。
段階3の `implement-guard restore-taskmd`(S3I-A #474)が同じプロセスで呼ぶ予定です。

- `crates/platform/src/restore_taskmd.rs` は、保持した親の fd を使う `openat`・`fstatat`・`mkdirat`・`unlinkat`・`renameat` などを、1回だけ呼ぶ安全な関数で公開します。`EINTR` を再試行するかは呼出元が決めます。
- 同じファイルは、TERM・INT・HUP の最初の1つだけを記録する処理、3つの信号の mask、`SIGXFSZ` の無視、子への信号、OSの乱数と `/dev/urandom` への切り替え、`/dev/null` の `O_RDWR` の1回の open、環境の `LC_CTYPE` の書き換えを持ちます。
- 子の起動は `spawn(program, args, devnull, ChildKind)` です。`ChildKind::Version` は stdout だけをパイプにします。`ChildKind::Copy` は2本の fd を同じ番号で継がせ、`RLIMIT_FSIZE` を soft・hard とも N にします。
  - 子の中では fd を閉じません。`close_range` → 親で列挙した fd → `sysconf(_SC_OPEN_MAX)` までの番号の順に、exec の時に閉じる印を付けます。最後に、親で用意した argv で `execv` を呼びます。
  - 子の準備と exec の失敗は、起動の失敗として返します。`SIGCHLD` を無視した起動で std が panic しても、表示を出さずに起動の失敗として返します。
- `crates/cli/src/commands/restore_taskmd/` は、引数(`args.rs`)・`--cp` の解決(`realpath.rs`)・本体(`operation.rs`)・子の状態(`child.rs`)・応答と書き出し(`response.rs`)を持ちます。
  - `mod.rs` の先頭に、旧helperの関数との対応表と、`EINTR` の扱いの表があります。cli 側に `unsafe` はありません。
- S3I-A が使う入口は次のとおりです。
  - `start()` は、引数の検査の前に `SIGXFSZ` を無視し、`LC_CTYPE` を書き換えます。ほかのスレッドが無い時に1回だけ呼びます。
  - `parse_request(&[OsString]) -> Result<Request, ArgumentError>`、`Restore::new(Request)`(300秒の期限の起点)、`Restore::run() -> (u8, Vec<u8>)`、`checkpoint_before_output()`、`handlers_installed()` です。
  - 書き出しの1段目 `emit(&mut Output<W>, Option<&mut Restore>, u8, &[u8]) -> (u8, Emitted)` は、TERM・INT・HUP を止めて応答を確定し、書き込みと明示の flush を行い、mask を戻します。
  - `Emitted` は、書けた・溜めた物が残った・直接の書き込みで失敗した・mask を設定できない、を分けます。
  - 2段目は、`exit_flush` が Python の終了時の (1)(2) の flush を行い、(2) の失敗を返します。呼出元は `unraisable_lines` の2行を `write_stderr_lines` で出し、終了値を120にします。その後に `exit_close` が (3) 処理を既定へ戻すことと、(4) 閉じる時の2回の flush を行います。
  - 呼出元は、継承可能な fd を増やしてから呼びません。TERM・INT・HUP を止めた mask のままでも呼びません。
- `crates/cli/examples/r4r_contract.rs` は検査専用入口です。`args_os()` からプログラム名を除いた argv を、旧helperと同じ形で受けます。故障を注入する環境変数や、時間を縮める入口はありません。
- Rust の単体テストは、Linuxで57件(Macは26件)です。`cargo test --locked -p dev-workflow-cli --example r4r_contract` だけで流れます。Linuxだけの31件は `crates/cli/src/commands/restore_taskmd/tests.rs` の `#[cfg(target_os = "linux")]` の件です。旧テストのうち内部を差し替える46件の対応先は、`native/ci/r4r_test_map.json` にあります。

認めた差は、2026-11-12 02:41の決定の`__CF_USER_TEXT_ENCODING`の1件だけです。Macの旧Pythonが子の環境に足す変数を、比較から外します。Rustはこの変数を足しません。
契約と、R4Rでは比べない4件は [設計のR4R節](../docs/design.md#タスク本文の復元の内部部品r4r)にあります。
[比較の手順と件数](../docs/testing.md#r4rの比較)に従ってください。通常の`cargo test --locked`だけでは、exampleの単体検査と旧版比較は完了しません。

## loop-stateの状態観測7コマンド(S2L)

#468で、旧`loop-state.py`の7コマンドに対応する専用モジュールを実装しました。D2(#542)で製品の登録表へ足しました(`dev-workflow loop-state <引数>`)。`DEV_WORKFLOW_ENGINE=rust`のときの`loop.sh`が、新しい読み込み器を経て呼びます。

- 検査専用の入口は`crates/cli/examples/loop_state_fixture.rs`です。`args_os()`の最初の要素(実行ファイルの名前)を除いて、`commands/loop_state/mod.rs`の`main`へ渡し、その終了値で終わります。製品の`loop-state`も、コマンド名の後の引数を同じ`main`へ渡します。
- D2で、起動の処理を旧版に合わせて直しました。
  - 設定の段階の起動の失敗(`PYTHONHASHSEED`・`PYTHONINTMAXSTRDIGITS`)の診断は、`main`の前に控えた受け継いだ`SIGPIPE`の扱いで書きます(読む側の閉じたパイプで、受け継いだ扱いが既定なら信号13)。そのため検査専用の入口も、マクロ`s2e_record_startup_state!`を展開します。
  - `SIGXFSZ`を無視にするのは、設定の段階の検査の後、標準入出力の検査の前です(旧版と同じ位置。`LegacyRuntime::from_environment_with`)。書けるファイルの大きさの上限が小さい通常ファイルへ設定の段階の失敗を書くと、旧版と同じく信号25で終わります。
  - `PYTHONCOERCECLOCALE`(無し・`0`・`1`・`warn`)を読み、子へ渡す`LC_CTYPE`を旧版と同じく書き換えます。1つ目の警告(`Python detected LC_CTYPE=C …`)は起動の失敗より前に、受け継いだ`SIGPIPE`の扱いで書きます。2つ目の警告(`LC_ALL`が`C`・`POSIX`のときの`Python runtime initialized with LC_CTYPE=C …`)は、起動の検査の後に標準エラーへ書きます。書けずにバッファへ残った分は、終わりのflushの失敗(終了値120)になります(`LegacyRuntime::stderr_pending`)。
  - 判定と警告の文は`crates/platform/src/environment_guard.rs`の`coerce_c_locale_reading_setting`・`write_before_signal_setup`にあります(S2Eの直接の形と共通。R4Rの部品は変えていません)。

| 置き場 | 主な部品と役目 |
|---|---|
| `crates/cli/src/commands/loop_state/mod.rs` | 7コマンドの振り分けと、`Stop`(終了20)・捕まえない例外(終了1)の出し分け |
| 同`args.rs`・`runtime.rs`・`output.rs` | 旧`argparse`の解析とhelp。文字コードをUTF-8と`surrogateescape`へ固定する`LegacyRuntime`。書き込みの途中と終了時のflushの失敗を分ける出力 |
| 同`json.rs`・`error.rs` | `PyValue`・`PyInteger`(文字番号・任意精度整数・非有限数を保つJSONの値)。`LegacyException`(例外の型・理由・因果・フレームと、旧版と同じ形の呼出履歴) |
| 同`state.rs`・`legacy_file.rs`・`budget.rs` | 状態の読取りと保存、保持した親からのopen。`TextIOWrapper`と`BufferedWriter`の区切り。旧`Budget`の計数順 |
| 同`snapshot.rs`・`preflight.rs`・`config.rs`・`scan.rs` | 状態の観測の順序、管理先・候補・出典の事前の検査、設定のグラフ、属性を先に調べる走査と機密指定 |
| 同`control.rs`・`compare.rs` | `stop-control`・`derive-removed-worktree`と、`compare`の差の診断 |
| 同`process.rs`・`interrupt.rs`・`legacy_tempfile.rs` | `run_git`と`index_snapshot`、SIGINTの後始末、`onbranch`の一時の置き場(`tempfile.mkdtemp`と同じ候補と名前) |
| 同`realpath.rs`・`walk_recursion.rs`・`walk_regex.rs` | `posixpath.realpath`と、走査・glob照合の旧CPythonの呼出しの深さ |
| `crates/platform/src/loop_state.rs` | `LoopChild`(stdoutだけパイプの直接の子)、`MemoryFile`(memfd)、`InheritedInput`・`LoopArg`・`MemoryPart`、保持した親からの列挙・リンク・保存 |
| `crates/platform/src/loop_state_signal.rs` | 起動時の信号の初期化(SIGINT・SIGXFSZ)と、起動の失敗の診断に使う主スレッドの識別子 |
| `crates/platform/src/loop_state_watch.rs` | Linuxの実際のopenの監視。テストが持つフォルダだけを見る |
| `crates/core/src/loop_state/legacy_recursion.rs`・`legacy_parser.rs`・`legacy_scanner.rs` | `LegacyRecursionContext`と`profile_patterns_for_loop`。PyYAMLのcompose・構築とCPython 3.10の呼出しの深さを数える |

- fdの番号・所有権・読取り位置は、`platform`の外へ出しません。`/proc/self/fd/<番号>`の組み立ても`platform`の中に閉じます。
- `crates/platform/src/fs.rs`へ足したのは、`pub(crate)`のfdの借用と、openとfstatの後に旧版の比較の呼出しを挟む`pub(crate)`の入口です。既存のC0b・C0cのAPIの動作は変えていません。
- 保持したフォルダの属性は、R4D-1(#481)が足した`HeldDir::snapshot`で取ります。fstatがEINTRで中断されたら呼び直します(旧版の`os.fstat`も呼び直します)。
- 既存の`core::loop_state::profile_patterns`(R4S)の結果は変えていません。S2Lは`profile_patterns_for_loop`を使います。
- 単体テストは`*_tests.rs`と各モジュールの`tests`にあります。`check_loop_state_units.py`が必須の名前と件数で照らします(D2で1件、環境の組の扱いで3件を足して61件)。

契約・拒否の順序・承認された差は [design.md](../docs/design.md) のS2Lの節にあります。
[testing.md](../docs/testing.md) のS2Lの比較の節(手順・件数・時間)に従ってください。通常の`cargo test --locked`だけでは旧版との比較は完了しません。

## R4U(check_links)の文書のリンク検査

#480で、旧版 `plugins/dev-workflow/skills/update-doc/scripts/check_links.py` と同じ結果を返す専用の部品を実装しました。
製品CLIの登録表・help・配布・既存の呼び出し元は変えていません。未登録・未配布です。
製品の実行物(`dev-workflow`)には入りません。検査用の実行物だけが `#[path]` で読み込みます。

### 入口

- `crates/cli/src/commands/check_links::run(args: &[OsString]) -> ExitCode` が入口です。
  - `python3 check_links.py <引数…>` で旧版を起動したときと同じ動作をして、終了値を返します。`args` にプログラム名は含めません。
  - 出力は、実行の途中で、Python と同じ動きをする書き手(`pyio`)が書きます。C0a の `CommandIo`・`execute_to`・`emit_to` は使いません。
  - SIGINT で中断したときは、既定の動作に戻して自分へ SIGINT を送ります。それでも終わらなければ130を返します。
  - main の前の控え(下の `capture_before_main`)が無いときは、何も書かずに panic します(呼出元の誤り)。
- 同じフォルダの部品は次のとおりです。

| モジュール | 受け持ち |
|---|---|
| `legacy` | 旧版の `main`・`iter_md_files` を同じ順で行う |
| `fsops` | pathlib・posixpath を通す OS の呼び出し(`is_dir`・`is_file`・`exists`・`rglob`・`read_bytes`・`resolve`) |
| `matcher` | 2種類の照合(`links`・`code_paths`・`line_number`・`link_target`・`code_skipped`)。一般的な正規表現は使わない |
| `path`・`posix` | `PurePosixPath` の整え方・`parent`・`parents`・並べ方と、posixpath の `isabs`・`join`・`split`・`normpath` |
| `text` | `errors="replace"` の UTF-8 の読み取りと改行のそろえ方(`decode`) |
| `oserror` | errno から選ぶ例外の種類と、Linux の glibc の文の固定表 |
| `traceback`・`display` | 呼出履歴の定型(固定名と本家 3.10.11 の行番号)と、呼出履歴・`Exception ignored`・起動の失敗の診断の書き方 |
| `pyio` | `sys.stdout`・`sys.stderr` に当たる書き手(`TextIOWrapper` と `BufferedWriter` と同じ溜め方) |
| `startup` | 起動時の環境変数の読み方(`PYTHONHASHSEED`・`PYTHONINTMAXSTRDIGITS`・`PYTHONUNBUFFERED`・`PYTHONOPTIMIZE`) |

- `crates/cli/src/commands/resolve_task_dir/bytes.rs`(surrogateescape の符号位置と repr)と `crates/cli/src/commands/resolve_task_dir/unicode.rs`(`str.isprintable` の表)を `#[path]` で読み込みます。元のファイルは変えていません。

### platform の部品

`crates/platform/src/check_links.rs` は、本家 3.10.11 の旧版と同じ OS の呼び出しを、1回ずつ行います。

- ファイル: `stat`・`lstat`・`readlink`・`getcwd`・`scandir`・`open_read`(`ReadFile::meta`・`isatty`・`tell`・`read`)・`fstat_std`・`isatty_std`・`os_strerror`(Mac だけが使う)・`write`。
  - パスは、文字列を連結した完全なパスで受けます。ディレクトリの fd から辿る呼び出し・リンクの拒否・量の上限は加えません。
  - 開く・読む・書くは EINTR を自動で繰り返しません。呼出元が、Python と同じ所で SIGINT の印を見て、繰り返すかを決めます。
  - 大きさと回数も旧版に合わせます。`getcwd` は1024バイトずつ広げます。`readlink` は MAXPATHLEN(Linux 4096・Mac 1024)で1回だけ呼びます。一覧は、Linux が glibc の opendir と同じ大きさの `getdents64`、Mac が libc の `opendir`・`readdir` です。
  - `write` は libc の `write` を1回だけ呼びます。stdout と stderr への書き込みは、すべてこれを通します。
- 信号: `ignore_sigpipe_and_sigxfsz`・`install_sigint`・`take_interrupt`・`interrupt_pending`・`finish_sigint`・`exit_by_sigint`・`thread_ident`(`pthread_self` の値)。
  - `install_sigint` は、起動時に SIGINT が既定の動作のときだけ、印を立てる処理を `SA_RESTART` なしで置きます。
- main の前の控え: `capture_before_main`・`captured_before_main`・`sigpipe_ignored_at_start`・`std_valid_at_start`・`restore_start_sigpipe`。
  - `capture_before_main` は、親から受け継いだ SIGPIPE の扱いと、fd 0〜2 が使えるか(Python の `is_valid_fd` と同じ方法)を読むだけです。扱いも fd も errno も変えません。
  - platform が公開する関数のうち、`unsafe` なのはこの関数と、R4G の `r4g::startup::record_before_std` と、S2E の `environment_guard::capture_inherited_sigpipe` だけです(いずれも `pub unsafe extern "C" fn`)。直接は呼ばず、main の前に static から呼びます。
- `rustix` に無い `sigaction`・`kill`・`getpid`・`pthread_self` などと libc の `write` は、このファイルの中で `unsafe extern "C"` として宣言し、安全な関数で包みます。`libc` の crate は使いません。

### main の前に呼ぶ static

入口を持つ実行物は、main の前に `capture_before_main` を呼ぶ static を置きます。今は検査用の実行物 `crates/cli/tests/check_links.rs` と、R4J の `crates/cli/tests/issue_body.rs` と、R4Q の `crates/cli/tests/r4q.rs` と、R4N の `crates/cli/examples/publish_guard_contract.rs` だけが置いています。
Rust の起動の処理は、main の前に SIGPIPE を無視にし、閉じた fd 0〜2 へ `/dev/null` を開きます。その前に控えるためです。
製品へつなぐときは、製品の入口にも同じ static が要ります(2026-11-12 04:20 の決定)。08:55 の決定は製品の入口(`main.rs`)を変えないと定めるので、つなぐときに照らし、止まって聞きます([設計の R4U 節](../docs/design.md#r4ucheck_linksの文書のリンク検査))。

```rust
#[cfg(target_os = "linux")]
#[allow(unsafe_code)]
#[used]
#[unsafe(link_section = ".init_array")]
static CAPTURE_BEFORE_MAIN: unsafe extern "C" fn() = capture_before_main;

#[cfg(target_os = "macos")]
#[allow(unsafe_code)]
#[used]
#[unsafe(link_section = "__DATA,__mod_init_func,mod_init_funcs")]
static CAPTURE_BEFORE_MAIN: unsafe extern "C" fn() = capture_before_main;
```

### 検査用の実行物

- `crates/cli/tests/check_links.rs`(`harness = false`)は、引数で動きを変えます。
  - `--check-links-fixture <引数…>`: 実際の標準入出力で、検査対象として `run` を呼びます。
  - `--check-links-matcher <生成入力の JSON>`: 2種類の照合を全件に当てた結果を JSON で出します。
  - `--r4u-compare`(`cargo test --locked -p dev-workflow-cli --test check_links -- --r4u-compare`): `native/ci/check_r4u.py --fixture <自分>` と `native/ci/test_r4u.py` を同時に起動します。どちらかの失敗・未実行・時間切れ(全体900秒)でテストを落とします。
  - 引数なし(`--r4u-compare` を付けない `cargo test --locked`。CI のジョブ `quality`): 比較を流さず、`R4U の比較は流していない: ` で始まる1行(流し方を添える)を出して終了0にします。この1行は比較の合格に数えません。
  - ほかの引数は受け付けません。
- `crates/cli/tests/check_links_units.rs` は、文字列だけの部品を固定期待(`native/fixtures/r4u/` の `units.json`・`linux.json`・`matcher-corpus.json`)と比べます。18件です。

契約と全コマンド共通の決定の当て方は [設計の R4U 節](../docs/design.md#r4ucheck_linksの文書のリンク検査)にあります。
[比較の流し方と件数](../docs/testing.md#check_links-の比較r4u)に従ってください。流し方の要点は、[ビルドと検証](#ビルドと検証)の R4U の段落にあります。
## Markdown の表の XLSX 出力(R4E)

#482で、旧スクリプト `md_tables_to_xlsx.py`(export-doc が使う、Markdown の表を XLSX にするスクリプト)と同じ結果を返す専用モジュールを実装しました。
製品CLIの登録表・help・`launch.sh`・配布・既存呼出元(export-doc の `SKILL.md`)は変えていません。製品の `dev-workflow md-tables-to-xlsx` は「未知のコマンド」で終了2のままです。製品への接続は、後の配布の段(D4)で行います。

`crates/cli/src/commands/md_tables_to_xlsx/` のファイルと役割は次のとおりです。

| ファイル | 役割 |
|---|---|
| `mod.rs` | 入口 `run(&[OsString], &StartupState) -> ExitCode` と、旧版の `main()` の順(引数 → 入力 → 出力先の事前検査 → ブック → 親の作成 → ZIP → `OK` の行)。届いた SIGINT を確かめる所の一覧も、ここにあります |
| `args.rs` | Python 3.10 の argparse と同じ解析・誤りの出し方・`--help`。折り返しの幅は `COLUMNS` → 標準出力の端末の幅 → 80 から 2 を引き、textwrap の規則で折り返します |
| `markdown.rs` | 入力の `is_file()`・UTF-8 の厳密な読み取り・行の分割・表の取り出し。Python の `re` の意味を、正規表現の部品(regex の crate)を使わない手書きの照合で保ちます |
| `sheet_name.rs` | 旧版の `unique_sheet_name` と、openpyxl 3.1.5 の `avoid_duplicate_name`(大文字小文字を区別しない重複の番号) |
| `paths.rs` | 出力先の事前検査(`output_paths`・`physical_directory`・`posixpath.realpath`・`Path.resolve` など)・Python の再帰の上限の深さ・親の作成(`Path.mkdir`) |
| `workbook.rs` | ブックの組み立て。セルの型・32767 文字の切り詰め・制御文字と 18279 列の誤り・列幅・シート名の `UserWarning` |
| `xml.rs` | 各部分の XML のバイト(属性と文字のエスケープ・サロゲートの `&#NNNNN;`)。`app.xml` の文と書式は openpyxl から転記しました |
| `zip.rs` | ZIP の書き出し(CRC-32・DEFLATE の非圧縮ブロック・中央ディレクトリ・ZIP64 の規則)・出力先の開き方・書き込みの失敗と `ZipFile.__del__` の呼出履歴 |
| `pyio.rs` | Python の標準出力と標準エラーの溜め方・`print`・起動を変える環境変数・例外の表示・終了処理 |
| `errors.rs` | 例外の型と文・`repr`・errno の文の表(Linux は glibc の文、Mac は OS の文)・呼出履歴の段の表(固定名・行番号・関数・ソースの行) |
| `unicode13.rs` | 生成物です。手で直しません。CPython 3.10.11(Unicode 13.0.0)の小文字化・語末のシグマの判定・`re.I` で同じと見なす文字の組・空白の表で、`native/fixtures/r4e/generate_unicode13.py` が作ります |
| `theme1.xml` | 既定テーマのバイト(10140 バイト)。`xml.rs` が `include_bytes!` で埋め込みます |
| `NOTICE.md` | openpyxl 3.1.5(MIT ライセンス)から転記した部分と、許諾の全文 |

- `printable`(`repr` のエスケープ)と `decimal`(10 進数字の値)は、R4B の `r4b_support/unicode.rs` を `#[path]` で取り込み、読み取りだけで使います。
- 新しい crate は足していません。XLSX と ZIP は自前で作ります。

`crates/platform/src/r4e.rs` は、R4E 専用の OS の部品です。Linux と Mac の、64 ビットの x86_64 と aarch64 だけで組みます。

- C の型・関数・定数は `libc` の crate のものを使います。`libc` 0.2.191 に Unix 向けの宣言が無い `tzset` だけを、手で宣言します。

- 起動前の状態: `record_startup_state()`(`main` より前に呼ばれる一覧からだけ呼ぶ)と `startup_state() -> Option<StartupState>`。
  - `StartupState` は、fd 0〜2 の起動の時点の状態(開いていたか・種類、Python 3.10 がその fd を使うか)と、継いだ `SIGPIPE`・`SIGINT` の扱いを持ちます。
  - 記録が無いときは `None` で、既定値を作りません。
- fd: `fd_kind`・`is_terminal`(Linux は glibc と同じく `tcgetattr` で判定)・`terminal_columns`・`stdout_terminal_columns`・`write_once`(`write` を 1 回だけ)・`close_checked`(`close(2)` の誤りを返す)・`block_size`。
- 信号: `ignore_sigxfsz`・`set_sigpipe_ignored`・`install_python_sigint -> SigintSetup`・`sigint_pending`・`take_sigint`・`sigint_count`・`restore_default_sigint`・`resend_sigint_by_default`。
  - SIGINT の扱いは、起動時に既定のときだけ置きます。`SA_RESTART` を付けないので、書き込みなどの待ちは `EINTR` で戻ります。
- 時刻と実行中の thread: `local_time`(`localtime_r`)・`utc_time`・`current_thread_id`(`pthread_self`)。
- 現在のディレクトリ: `current_dir`。Linux は glibc の `getcwd` と同じ手順で、4096 バイトを超える現在地も得ます。Mac は OS の `getcwd` を使います。

unsafe の置き場は、次の 2 つだけです。

- platform の `r4e.rs` の中。公開するのは安全な関数だけです。
- `crates/cli/examples/r4e_contract.rs` の、起動前の関数の一覧の項目(1 つの静的変数 `RECORD_STARTUP_STATE`)。
  - Linux は `.init_array`、Mac は `__DATA,__mod_init_func` に置きます。項目を置く属性(`link_section`)が unsafe の属性なので、example の先頭は `#![deny(unsafe_code)]` にし、この 1 つだけに `#[allow(unsafe_code)]` を付けます。
  - `md_tables_to_xlsx` の木は `#![forbid(unsafe_code)]` です。platform の木は一覧の項目を持たない(テストの実行ファイルを除く)ので、製品の `dev-workflow` の起動前の関数は増えません。

`crates/cli/examples/r4e_contract.rs` は検査専用の入口です。

- `md_tables_to_xlsx` を `#[path]` で取り込み、`args_os()` からプログラム名を除いた argv を、旧版と同じ形で受けて `run` へ渡します。出力は Python と同じ出し方で、C0a の `emit` は使いません。
- 起動前の記録が無ければ、`r4e_contract: 起動前の記録がありません` を出して終了70にします(旧版が返さない値です)。
- 検査専用の隠れた環境変数が 2 つあります。どちらも、値があるときだけ働き、本体を動かさずに終わります。
  - `R4E_CONTRACT_STARTUP_PROBE`: 起動前の記録と今の fd の種類を、`r4e-startup <要約> now=<種類>` の 1 行で出します。値は `1`(標準出力)・`stderr`(標準エラー)・`file:<パス>`(そのファイル)です。
  - `R4E_CONTRACT_FRAMES`: 呼出履歴の段の表を、JSON の行で標準出力へ出します。比較器が旧版の環境の実物と照らすのに使います。
  - 故障を注入する環境変数や、時間を縮める入口はありません。
- Rust の単体テストは、Linux x86_64 で 114 件です(Mac の件数は未確認)。`cargo test --locked -p dev-workflow-cli --example r4e_contract` だけで流れます。platform の `r4e.rs` の検査は、通常の `cargo test --locked` で流れます。

認めた差は、決定の表にあるものだけです。R4E だけに当てる差は、CSV の経路を移さないこと・XLSX を圧縮しないこと・一時ファイルを使わないことです。
契約と認めた差の一覧は [設計のR4E節](../docs/design.md#markdown-の表の-xlsx-出力r4e)にあります。
[比較の手順と件数](../docs/testing.md#r4eの比較)に従ってください。通常の`cargo test --locked`だけでは、exampleの単体検査と旧版比較は完了しません。

## 診断の reftable の読み取り(R4D-1)

#481 で、旧 Python の `diagnostic-reftable.py` と診断の予算の型に対応する内部部品を実装しました。reftable は、Git が参照(ブランチ名などと、その指す先)を表の形のファイルに保存する形式です。table はその 1 つのファイル、stack は `tables.list` に並んだ table を古い順に重ねた全体です。
製品 CLI の登録・help・配布・既存の呼出元は変えていません。製品の呼出元はまだありません。`Failure` は R4D-3(#485)の `state`・`paths`・`private` が使います。予算(`Budget`)は `state` と `private` が使います。`read_stack` は R4D-3b(#544。reftable の参照の読み取り)で使います。契約は [設計のR4D-1節](../docs/design.md#診断の-reftable-の読み取りr4d-1) にあります。

- `crates/cli/src/commands/diagnostic_git/budget.rs`
  - `Budget`: `new()`(期限 300 秒)・`check()`・`charge(Kind, u64)`・`remaining()`・`stop_flag()`・`request_stop()`・`used(Kind)`。
  - `Kind`: 9 種類の量。`name()`・`limit_reason()`・`default_limit()`・`from_name()` を持ちます。
  - `Failure { reason, code }`: 理由の字面と終了値です。
- `crates/cli/src/commands/diagnostic_git/reftable.rs`
  - `read_stack(path: &OsStr, hash_format: &str, budget: &mut Budget) -> Result<Stack, ReadError>`: パスは相対パスも受けます。ハッシュの形式は `sha1` か `sha256` です。
  - `Stack`: 旧版の dict と同じ並びで、`iter()`・`get()`・`len()` を持ちます。`Entry { name, oid, target }` の名前と指す先は bytes です。
  - `ReadError`: `Reftable(Failure)`・`Budget(Failure)`・`Other("ValueError")`(パスに NUL を含む)の 3 種類です。
- `crates/platform/src/fs.rs` に足した部品
  - `lstat_path(path)`: 最後の段だけリンクを辿らずに調べます。
  - `PlainFile`: `snapshot()`・`read_at(offset, buf)`・`close()` を持ちます。
  - `HeldDir::open_path`・`snapshot`・`open_plain`・`close`: `close` は閉じる失敗を返します。
  - R4D-1 が足した自作の `unsafe` は、`close_owned` の 1 か所です。

`diagnostic_git` は `commands/mod.rs` に登録していません。検査は `tests/diagnostic_reftable.rs` が `#[path]` で読み込みます。

必須の比較は [テストの手順](../docs/testing.md#r4d-1-の-reftable-の比較) に従ってください。
比較のテストには `#[ignore]` の印を付けたので、通常の `cargo test --locked` では流れません(結果は `ignored`)。比較は、次のコマンドか `build.py r4d1` で流します。

```sh
(cd native && cargo test --locked -p dev-workflow-cli --test diagnostic_reftable -- --ignored --exact rust_matches_the_legacy_reftable_reader_on_every_input)
```

比較は、reftable を作れる git(2.45 以上)と Python 3.10 系・root 以外を使います。

## 保護記録の形式の検査と参照の解決(R4D-3)

#485 で、旧 Python の `diagnostic-state.py`・`diagnostic-paths.py`・`diagnostic-private.py` のうち、ファイルも Git も使わない部分に対応する内部部品を実装しました。
製品 CLI の登録・help・配布・既存の呼出元は変えていません。呼出元は、R4D-3b #544([R4D-3b の節](#保護記録の結び付けと専用の管理領域r4d-3b))・R4D-4 #486・R4D-5 #487 の部品だけです。契約は [設計のR4D-3節](../docs/design.md#保護記録の形式の検査と参照の解決r4d-3) にあります。

- `crates/cli/src/commands/diagnostic_git/state.rs`
  - `Error`: `Failure(Failure)`・`Value`(旧版の `ValueError`)・`Unicode`(`UnicodeError`)・`Os(i32)`(`OSError`)。`From<Failure>` を持ちます。
  - `cfield(raw) -> Result<Vec<u8>, Failure>`・`lines(raw) -> Result<Vec<&[u8]>, Failure>`・`integer(raw, minimum, maximum) -> Result<i64, Error>`(桁の上限 4300 を超えれば `Error::Value`)。
  - `check_manifest(raw, budget) -> Result<(), Error>`: `manifest.tsv` の形式です。各行の先に予算を確かめます。
  - `parse_records(meta, contexts, cwd, context_id) -> Result<Records, Error>`: `4-meta.txt` と `config-contexts.txt` を読みます。`cwd` は作業場所の実パス、`context_id` は 0 以上で `u64` に収まる番号だけ `Some` です。
  - `Records { cwd, toplevel, contexts }`・`Context`(番号・親・深さ・有効・作業ツリー・gitdir・共通の gitdir・`HashFormat`・`Backend`・持っている object の名前)・`Records::ancestors(n) -> Option<Vec<usize>>`。
  - `parse_origins(raw) -> Result<Origins, Error>`: `config-origins.txt` の形式です。`Origins { groups, admin }` を返します。
- `crates/cli/src/commands/diagnostic_git/paths.rs`
  - `literal(raw, under) -> Result<(), Failure>`・`revision(value: Option<&CodepointString>) -> Result<(), Error>`(`None` は文字列でない値)。
- `crates/cli/src/commands/diagnostic_git/private.rs`
  - `valid_ref(name) -> bool`・`RefMap`(Python の dict と同じ並び。`insert`・`get`・`iter`)。
  - `parse_packed_refs(raw, width, budget, into)`・`parse_loose_ref(raw, width)`: `raw` は呼出元が読んだ中身です。`parse_loose_ref` と `head_from_file` は、旧版の `read(4097)` と同じく頭の 4097 バイトだけを見ます(長ければ切ります)。
  - trait `GitQuery`(`run`)・`RefSource`(`refs`)・`OidSource`(`head` を足したもの)と、引数の `GitArg`(`Bytes`・`Text`。`to_bytes` は UTF-8 と surrogateescape で変換します)。
  - `resolve_refs(common, local, same_dir, budget, git) -> Result<Resolution, Error>`・`head_from_file(raw, width, budget, refs)`・`head_from_reftable(resolution)`・`oid(value, unborn, width, budget, source)`。
  - `Resolution { records, head }`・`RefRecord { name, oid, target, resolved }`・`Head { target, oid }`。

検査は `tests/diagnostic_state.rs` が `#[path]` で読み込みます。3 つのファイルの単体検査は、`diagnostic_state` と `diagnostic_reftable` の両方の実行物の中で流れます。

必須の比較は [テストの手順](../docs/testing.md#r4d-3-の保護記録と参照の比較) に従ってください。
比較のテストには `#[ignore]` の印を付けたので、通常の `cargo test --locked` では流れません(結果は `ignored`)。比較は、次のコマンドか `build.py r4d3` で流します。

```sh
(cd native && cargo test --locked -p dev-workflow-cli --test diagnostic_state -- --ignored --exact rust_matches_the_legacy_state_and_ref_checks_on_every_input)
```

比較は、Python 3.10 系(整数の桁の上限 4300)・root 以外と、本物の `take` のための bash 4.0 以上・git 2.45 以上を使います。

## 診断の JSON と上限付きの読み取り(R4D-2)

#484 で、旧 Python の `diagnostic-runtime.py` の厳密な JSON・base64・確認用の値・応答の符号化(:29-70・:338-343)と、上限付きの読み取り `Reader`(:89-209)に対応する内部部品を実装しました。
製品 CLI の登録・help・配布・既存の呼出元は変えていません。製品の呼出元はまだありません。`Reader` は R4D-2b #541 の `Runtime` が、`Reader` と `json` は R4D-3b #544 の `State` と `Private` が使います([R4D-3b の節](#保護記録の結び付けと専用の管理領域r4d-3b))。`Runtime` の残りと `diagnostic-output.py` は R4D-2b(#541)で開発用ソースへ移しました(未登録・未配布。[R4D-2b の節](#診断の子の監督と応答の送出r4d-2b))。契約は [設計のR4D-2節](../docs/design.md#診断の-json-と上限付きの読み取りr4d-2) にあります。

- `crates/cli/src/commands/diagnostic_git/json.rs`
  - `Value`: `Null`・`Bool`・`Int`・`Float(f64)`・`Str(CodepointString)`・`List`・`Dict` です。整数と真偽値は別の型です。
  - `Int`: 任意の大きさの整数です。10 進の正規の字面で持ちます。`parse(&str)`・`as_str()`・`to_i64()` と、`i64`・`u64`・`i128` からの変換を持ちます。
  - `Dict`: 入れた順を保つ鍵と値の列です。同じ鍵を入れると、位置を保って値を置き換えます。`insert`・`get`・`get_str`・`iter`・`keys`・`len` を持ちます。
  - `decode(raw: &[u8], caller_depth: usize) -> Result<Value, DecodeError>`: `DecodeError` は `Schema`(`schema`・2)と `Recursion`(旧版の `RecursionError`)です。`caller_depth` は、呼ぶ Python のフレームの深さです。
  - `encoded(&Value)`・`encoded_unicode(&Value) -> Result<Vec<u8>, EncodeError>`: 旧版の `encoded` と、`diagnostic-plan.py:22` の `json.dumps(…, ensure_ascii=False, …)` と同じバイトです。
  - `response_bytes(&Value, &mut Budget) -> Result<Vec<u8>, ResponseError>`: 区切りごとに予算の `json` へ足し、最後に改行の 1 を足します。`ResponseError` は `Budget(Failure)`・`Value` です。
  - `b64`・`unb64`・`digest`・`keys`・`fingerprint`(`Fingerprint` の 6 欄)・`metadata`・`float_repr` を持ちます。
- `crates/cli/src/commands/diagnostic_git/reader.rs`
  - `Reader`: `owner(budget, path, info, code)`・`check_owner`・`directory(budget, path) -> Dir`・`lstat(budget, path, missing)`・`read(budget, path, limit, kind, missing)`・`names(budget, path, kind, record)`・`verify(budget)` を持ちます。予算は持たず、毎回受けます。
  - 記録を読む口(`files()`・`dirs()`・`missing()`・`sets()`・`owners()`)と、直接扱う 3 つの口(`file_record`・`put_file_record`・`add_missing`)を持ちます。
  - `ReaderError`: `Failure(Failure)`・`Os(errno)`・`Nul`(パスの段に NUL。旧版の `ValueError`)の 3 種類です。`is_not_found()` は旧版の `FileNotFoundError` です。
  - `Dir`: `directory` が返す開いたフォルダです。`close()` は閉じる失敗を返します。
  - 既定の値は `DEFAULT_READ_LIMIT`(16MiB)・`DEFAULT_READ_KIND`・`DEFAULT_NAMES_KIND`・`DEFAULT_OWNER_CODE`(22)です。パスの組み立ての `normpath`・`dirname`・`basename` も公開します。
- `crates/cli/src/commands/diagnostic_git/budget.rs` に、検査のときだけ使う差し込みを 2 つ足しました(`set_test_log`・`take_test_log` と、`set_test_bias(Kind, u64)`)。製品の経路は変えていません。
- `crates/platform/src/diagnostic.rs`(新規): `open_root`・`open_dir_at`・`open_file_at`・`stat_at`・`fstat`・`read`・`close`・`names`・`geteuid`・`getcwd`・`errno_name` と、状態の値 `Stat` です。どれも安全な関数です。新しい `unsafe` は足していません(`fs.rs` の `close_owned` を `pub(crate)` にして使います)。

`diagnostic_git` は `commands/mod.rs` に登録していません。検査は `tests/diagnostic_runtime.rs` が `#[path]` で読み込みます。3 つの検査のファイル(`crates/cli/tests/diagnostic_reftable.rs`・`crates/cli/tests/diagnostic_state.rs`・`crates/cli/tests/diagnostic_runtime.rs`)はどれも `mod.rs` の全体を `#[path]` で読み込むので、`budget`・`reftable`・`json`・`reader` と R4D-3 の 3 つのファイルの単体検査は、`diagnostic_reftable`・`diagnostic_state`・`diagnostic_runtime` の 3 つの実行物のすべてで流れます。

必須の比較は [テストの手順](../docs/testing.md#r4d-2-の-json-と-reader-の比較) に従ってください。
比較のテストには `#[ignore]` の印を付けたので、通常の `cargo test --locked` では流れません(結果は `ignored`)。比較は、次のコマンドか `build.py r4d2` で流します。

```sh
(cd native && cargo test --locked -p dev-workflow-cli --test diagnostic_runtime -- --ignored --exact rust_matches_the_legacy_runtime_parts_on_every_input)
```

比較は、Python 3.10 系・root 以外を使います。`requirements-dev.txt` の依存は要りません。

## 診断の子の監督と応答の送出(R4D-2b)

#541 で、旧 Python の `diagnostic-runtime.py` の `Runtime` と `diagnostic-output.py` に対応する内部部品を実装しました。
製品 CLI の登録・help・配布・既存の呼出元は変えていません。呼出元は、R4D-3b #544([R4D-3b の節](#保護記録の結び付けと専用の管理領域r4d-3b))・R4D-4 #486・R4D-5 #487 の部品だけです。契約は [設計のR4D-2b節](../docs/design.md#診断の子の監督と応答の送出r4d-2b) にあります。

- `crates/cli/src/commands/diagnostic_git/runtime.rs`
  - `Runtime::new(budget)`: 予算の停止の印を、TERM・INT・HUP の処理につなぎます。2 つ作ると、後から作った方の印だけが信号で立ちます。
  - `check_runtime()`: 一時フォルダを作り、`git` と GNU の `grep` を確かめます。
  - `process(&Request) -> Result<(i32, Vec<u8>), ReaderError>`: 子を監督し、終了値と標準出力を返します。信号で終わった子は負の番号です。
    - `Request::new(argv)` の既定は、入力なし・環境の受け継ぎ・30 秒(`DEFAULT_TIMEOUT`)・`git_output` の量です。実行ファイルは `/` を含むパスで渡します。
  - `reap(index)`: 1 つの子を止めて、終了状態を受け取ります。
  - `cleanup()`: 残った子を回収し、一時フォルダを消します。`Drop` では、子を止めず、一時フォルダも消しません。呼出元が必ず `cleanup()` を呼んでください。
  - `emit(raw, code, writer) -> u8`: `writer` は、書く役の子を起動する引数の列です。最後に `stdout` か `stderr` を足して起動します。どの失敗も 20 を返します。
- `crates/cli/src/commands/diagnostic_git/output.rs`
  - `run(args) -> u8`: 書く役の子の本体です。引数はちょうど 1 つで、`stdout` か `stderr` です。
- `crates/cli/src/commands/diagnostic_git/budget.rs` に、`time()`・`deadline()`・`limit(Kind)`・`add_unchecked(Kind, u64)` を足しました。`add_unchecked` は、停止と期限を確かめずに量を足し、合計を返します。既存の関数は変えていません。
- `crates/platform/src/diagnostic_process.rs`(新規): 起動(`spawn`)・子(`Child`)・パイプの読み書きと待ち(`read`・`write`・`wait_ready`・`wait_writable`)・信号の処理と mask・一時フォルダの確かめの OS の操作です。どれも安全な関数です。この単位の新しい `unsafe` は、このファイルの中だけにあります。
  - `Child` を落としても、止めも待ちもしません。

単体検査は、`runtime`・`output`・`budget` が `diagnostic_runtime` などの 3 つの実行物で、`diagnostic_process` が `dev-workflow-platform` で流れます。
`tests/diagnostic_supervise.rs` は `harness = false`(標準のテストの枠を使わない設定)なので、単体検査は流れません。

必須の比較は [テストの手順](../docs/testing.md#r4d-2b-の子の監督と送出の比較) に従ってください。比較は `--r4d2b-compare` を付けたときだけ流れます。

```sh
(cd native && cargo test --locked -p dev-workflow-cli --test diagnostic_supervise -- --r4d2b-compare)
```

比較は、Python 3.10 系・root 以外・C コンパイラ `cc` を使います。`requirements-dev.txt` の依存は要りません。

## 保護記録の結び付けと専用の管理領域(R4D-3b)

#544 で、旧 Python の `diagnostic-state.py` の `State` と `diagnostic-private.py` の `Private` の残りに対応する内部部品を実装しました。R4D-3 の部品と同じファイルに足しています。
製品 CLI の登録・help・配布・既存の呼出元は変えていません。呼出元は、R4D-4 #486 と R4D-5 #487 の部品だけです。契約は [設計のR4D-3b節](../docs/design.md#保護記録の結び付けと専用の管理領域r4d-3b) にあります。

- `crates/cli/src/commands/diagnostic_git/state.rs`
  - `State::new(state, cwd, manifest_sha256, snapshot_sha256, context_id, &mut Runtime)`: 保護記録を読み、確認用の値・形式・実物の順に確かめます。
    - 値は `path`・`cwd`・2 つの確認用の値・`records`・`origin_bytes`・`management` です。使用中の context の `wt`・`gd`・`common` は、実パスに置き換えてあります。
  - `contexts()`・`ancestors(n)`: context の並びと、根から `n` までの番号です。
  - `origins(&mut Runtime, raw)`: 記録を今の実物と照らします。診断の結果を作った後に、`origin_bytes` を渡してもう一度呼びます。
  - `Management::to_json()`: 作業場所の位置を、旧版の辞書と同じ JSON の値にします。
- `crates/cli/src/commands/diagnostic_git/private.rs`
  - `Private::new(&mut Runtime, &Context, safe)`: 専用の管理領域を作ります。`safe` は Git の安全用のオプションの並びです。先に `Runtime::check_runtime()` で一時フォルダと `git` を決めておいてください。
    - 読める値は `context`・`width`・`safe`・`path`・`gd`・`common`・`work`・`home`・`env`・`odb` です。
  - `command(…, allow, limit)`・`git(…, limit)`・`profile_backend(…)`: Git を起動します。許さない終了値は `git-failed` です。
  - `write(target, raw)`: 専用の管理領域の中に、新しいファイルを 0600 で作ります。
  - `refs()`・`head()`・`oid(value, unborn)`: 参照の解決・`HEAD`・REV の object の名前です。`Resolution::to_json()` と `Head::to_json()` は、旧版の値と同じ JSON の値です。
  - どの関数も `&mut Runtime` を受けます。失敗しても、作りかけの物を片付けません。片付けは `Runtime::cleanup()` で行ってください。
- `crates/cli/src/commands/diagnostic_git/reader.rs` に、開いたフォルダの番号を読む `Dir::identity()` を足しました。
- `crates/platform/src/diagnostic_process.rs` に、新しいファイルを 0600 で作る `create_new(path)` を足しました。新しい `unsafe` はありません。

単体検査は、`state`・`private` が `diagnostic_runtime` などの 3 つの実行物で、`diagnostic_process` が `dev-workflow-platform` で流れます。
`tests/diagnostic_private.rs` は `harness = false` なので、単体検査は流れません。

必須の比較は [テストの手順](../docs/testing.md#r4d-3b-の結び付けと専用の管理領域の比較) に従ってください。比較は `--r4d3b-compare` を付けたときだけ流れます。

```sh
(cd native && cargo test --locked -p dev-workflow-cli --test diagnostic_private -- --r4d3b-compare)
```

比較は、Python 3.10 系・root 以外・C コンパイラ `cc`・bash 4.0 以上・git 2.45 以上を使います。Mac では GNU の `stat`・`find`・`grep` も使います。`requirements-dev.txt` の依存は要りません。

## 除外の計画(R4D-4)

#486 で、旧 Python の `diagnostic-plan.py`・`diagnostic-git.py`(引数の解析と操作の検査)・`diagnostic-paths.py`(式の変換と検査)・`secret-profiles.py`(機密指定の読み取り)に対応する内部部品を実装しました。
製品 CLI の登録・help・配布・既存の呼出元は変えていません。呼出元は、R4D-5 #487 の部品だけです。契約は [設計のR4D-4節](../docs/design.md#除外の計画r4d-4) にあります。

- `crates/cli/src/commands/diagnostic_git/args.rs`
  - `parse(argv)`: `plan`・`extend-plan`・`run` の引数を読みます。`argv` はコマンド名を除いた生のバイトです。
  - `Stop`: この単位の失敗です。`Failure`・`Os`・`Value`・`Unicode` のほかに、旧版の `internal` に当たる `Internal` があります。
- `crates/cli/src/commands/diagnostic_git/request.rs`
  - `options(&Operation)`・`validate_options(…)`・`resolve(…)`・`validate_request(…)`: 操作の指定を作り、確かめ、REV を object の名前にします。
  - `same(left, right)`: 旧版の `==` と同じ決まりで、JSON の値を比べます。
- `crates/cli/src/commands/diagnostic_git/profile.rs`
  - `current(…)`・`from_ref(…)`: 今のファイルと、commit の中の機密指定を読みます。`patterns(raw)` は、中身から指定の並びを取り出します。
- `crates/cli/src/commands/diagnostic_git/matcher.rs`
  - `Matcher::new(&mut Runtime, &State, Plan)`: 計画の全部の式を `grep` で確かめます。先に `Runtime::check_runtime()` で一時フォルダと `grep` を決めておいてください。
  - `matches(…)` は、式に当たる名前を返します。`glob_ere(glob)` は、glob を ERE に直します。
- `crates/cli/src/commands/diagnostic_git/plan.rs`
  - `load(…, depth)`: 計画を読みます。`depth` は、旧版で同じ関数を呼ぶ所のフレームの深さです。
  - `prepare_initial(…)`・`extend(…)`: 最初の計画を作り、出典を足して操作を準備します。context ごとの `Private` は `Privates` が 1 回だけ作ります。
  - `publish(&mut Runtime, &State, &Matcher, out)`: 計画を、新しい 0600 のファイルに書きます。`Matcher` を通っていない計画は渡せません。
  - `verify_prepared(…)`: 観測の直前に、指紋を今の実物と照らします。
  - `created_response(…)`・`extended_response(…)`: 応答の値です。送るのは呼び出し側です。
- `crates/platform/src/diagnostic_process.rs` に、開いたフォルダの中へ 0600 で排他に作る `create_new_at(dir, name)` と、`fchmod`・`fsync` を足しました。新しい `unsafe` はありません。

単体検査は、5 つの部品が `diagnostic_runtime` で、`diagnostic_process` が `dev-workflow-platform` で流れます。
`tests/diagnostic_plan.rs` は `harness = false` なので、単体検査は流れません。

必須の比較は [テストの手順](../docs/testing.md#r4d-4-の除外の計画の比較) に従ってください。比較は `--r4d4-compare` を付けたときだけ流れます。

```sh
(cd native && R4D4_PYTHON=<python の絶対パス> cargo test --locked -p dev-workflow-cli --test diagnostic_plan -- --r4d4-compare)
```

比較は、R4D-3b と同じ道具と、`requirements-dev.txt` の依存(PyYAML 6.0.3)を使います。

## 診断の観測と入口(R4D-5)

#487 で、旧 Python の `diagnostic-views.py`・`diagnostic-paths.py`(除外の判定)・`diagnostic-git.py`(入口)に対応する内部部品を実装しました。
製品 CLI の登録・help・配布は変えていません。入口の呼出元は、検査の実行物だけです。契約は [設計のR4D-5節](../docs/design.md#診断の観測と入口r4d-5) にあります。

- `crates/cli/src/commands/diagnostic_git/selection.rs`
  - `excluded(&mut Matcher, &mut Runtime, &[Vec<u8>])`: 除外に当たる名前だけを返します。
  - `scope(…)`: 頼まれた範囲を応答の形にします。除外に当たる名前は `null` にします。
  - `selected(path, &Scopes)`: 名前が、頼まれた範囲に入るかを返します。
- `crates/cli/src/commands/diagnostic_git/views.rs`
  - `verify(…)`: 準備した計画の指紋と操作を、今の実物と照らします。値(`Verified`)は、ここでしか作れません。
  - `observe(…, &Verified)`: 7 つの操作のどれかを観測し、応答の `data` と警告を返します。
- `crates/cli/src/commands/diagnostic_git/entry.rs`
  - `run(argv, writer)`: 診断を 1 回行い、応答を送って、終了値を返します。
  - `argv` は、コマンド名を除いた生のバイトです。`writer` は、書く役の子を起動する引数の列です。自分自身のパスと、`output::run` を呼ぶ名前を渡します。
  - ほかのスレッドが無い時に、1 つのプロセスで 1 回だけ呼びます。

単体検査は `diagnostic_runtime` で流れます。`tests/diagnostic_views.rs` は `harness = false` なので、単体検査は流れません。

必須の比較は [テストの手順](../docs/testing.md#r4d-5-の観測と入口の比較) に従ってください。比較は `--r4d5-compare` を付けたときだけ流れます。

```sh
(cd native && R4D5_PYTHON=<python の絶対パス> cargo test --locked -p dev-workflow-cli --test diagnostic_views -- --r4d5-compare)
```

比較は、R4D-4 と同じ道具と依存を使います。Linux では `strace` も使います。

## 保護記録の探索・reviewsの配置・内蔵のGit読取り(R4G)

#479で旧 `pending-implementation.py`・`reviews-dir.sh`・`implementation-git.py` と同じ結果を返す部品を実装しました。製品CLIの登録表・help・配布・既存呼出元は変えていません。
製品への接続は、後続の配布タスク(D3・D4)で行います。`implementation-git` の事前検査をRust版へ切り替えるのは、そのうちD3です。契約と決定済みの差は [設計のR4G節](../docs/design.md#保護記録の探索reviewsの配置内蔵のgit読取りr4g)にあります。

- `crates/cli/src/commands/` の専用モジュールは4つです。どれも `mod.rs` から `lines.rs` などの部品を持ちます。
  - `pending_implementation/`: `scan`。`scan.rs`(置き場の走査)・`mark.rs`(印の検査)・`report.rs`(結果のJSONと標準エラーの行)・`system.rs`(OS呼出しの差替え口)・`lines.rs`(旧版の行の固定表)。
  - `reviews_dir/`: `ensure`・`save-untracked`。`shell.rs`(旧bashの子の起動・信号・EXITの罠)・`locale.rs`(`LC_ALL=C` の英語の診断)・`lines.rs`(旧版の行番号の固定表)。
  - `implementation_git/`: `prepare`・`run`の5操作。`args.rs`(Python 3.10のargparseと同じ解析)・`help.rs`(helpの全文と折返し)・`path.rs`(`--cwd` と物理パス)・`lines.rs`(呼出履歴の固定表)。
  - `r4g_support/`: 旧Python 3.10と旧bashの入出力・診断・起動失敗の再現部品。`python_io.rs`(`TextIOWrapper` と同じ時点の書き込み)・`python_startup.rs`(起動の環境変数と起動の失敗の診断)・`bash.rs`・`json.rs`(正準JSON)・`pyint.rs`(`int()` の受理条件)・`strerror.rs`(glibcとlibSystemの英語の文面)・`text.rs`・`traceback.rs`。R4Bの `bytes.rs`・`unicode.rs` は変更せず `#[path]` で取り込みます。
- `crates/cli/examples/r4g_contract.rs` は検査専用入口です。形は `r4g_contract [--r4g-… の指定]… <コマンド> [引数]…` で、コマンドは `pending-implementation`・`reviews-dir`・`implementation-git` です。
  - `--r4g-…` の指定は、旧版の起動の形に無い値を検査のときだけ渡す口です。製品のコマンドには接続しません。指定は `--r4g-script-name`・`--r4g-script-file`・`--r4g-output-fault`・`--r4g-clock`・`--r4g-pending-fault`・`--r4g-deadlines`・`--r4g-mutation` です。
  - 製品の登録表(`COMMANDS`)には載せません。製品の引数・環境変数から保護を外す口はありません。
  - 起動前の記録のマクロ `r4g_record_startup_state!` を展開するのは、この入口と `platform` の `startup.rs` の単体テストだけです。
- `crates/platform/src/r4g/` はR4G専用のOS部品です。R4G が足した自作の `unsafe` は、この3つのファイルだけに置きます(`pub mod r4g;` を `lib.rs` に足しました)。
  - `startup.rs`: 標準ライブラリが `main` の前に変える前の、`SIGPIPE` と信号の扱いの記録と戻し(fd 0〜2は記録しません。2026-11-12 08:55の決定)。旧Pythonの `SIGINT` の扱い。
  - `fs.rs`: fd相対の `openat`・`fstatat`・readdir・`..`・上限付きの読取り・長いパスでも得られる現在のディレクトリ。
  - `process.rs`: 旧 `subprocess` と旧bashと同じ子の実行(継承したfdを閉じる・PATHの探索とerrno・環境の辞書・信号の設定とmask)・旧bashの信号の扱いとコマンド置換のサブシェル。
- `implementation_git::SAFE_GIT`(14項目)と `safe_git_argv()` は、診断9本の移植(R4D)が使う予定の定数です。
- 比較は `native/ci/check_r4g.py` が行います。決定済みの差の一覧は `native/ci/r4g_fixtures/decided-differences.json` にあります。
- Rustの単体テストは、`cargo test --locked -p dev-workflow-cli --example r4g_contract` で52件、`cargo test --locked -p dev-workflow-platform --target x86_64-unknown-linux-musl` の44件(R4Rなどの分を含む)です(手元のLinux x86_64。Macは未確認)。

`libc` は、R4Rが宣言した `0.2.191` をそのまま使います(R4Gは版も機能も変えません)。Rustの依存とcrateの共有ファイル(`Cargo.toml`・`Cargo.lock`・`crates/platform/src/lib.rs`)へのR4Gの差分は、`crates/platform/src/lib.rs` の `pub mod r4g;` の1行だけです。
[比較の手順と件数](../docs/testing.md#r4gの比較)に従ってください。通常の `cargo test --locked` だけでは、exampleの単体検査と旧版比較は完了しません。

## implement-guardのGitを呼ばない3コマンド(S3I-A)

#474で、`implement-guard.sh` のうちGitを呼ばない `taskmd-diff`・`restore-taskmd`・`cleanup` の3つと、全6サブコマンドの使い方・引数の検査・保護領域の確かめ・記録の読み取りを実装しました。D3(#626)で製品の登録表に足しました([D3の節](#diff-snapshotとimplement-guardの製品への登録d3))。`take` は S3I-B #475 で移しました([下の節](#implement-guardのtakes3i-b))。`config-check` の全部と `compare` の照合は、[S3I-C #476](#implement-guardのconfig-checkとcompareの照合s3i-c) で移しました。`compare` の残りは、[S3I-C2 #579](#implement-guardのcompareの取り直しと判定s3i-c2) で移しました。

- `crates/cli/src/commands/implement_guard/` に部品があります。
  - `mod.rs`: 入口 `main_entry` と、旧版の関数との対応表(先頭)。
  - `shell.rs`・`stdio.rs`・`sites.rs`: bashの実行時の再現(組み込みの `echo`・`printf` の書き出しと失敗・`ERR`・`EXIT`・TERM・INT・HUP の罠・罠を確かめる区切り)と、失敗の場所と行番号の表。
  - `args.rs`・`usage.txt`: 引数の検査と使い方の文(旧版の2〜202行)。
  - `paths.rs`・`state.rs`・`meta.rs`: パスの解決(`cd -P`・GNU `realpath`・`command -v`)・保護領域の確かめ・記録の読み取り。
  - `text.rs`: C風の引用と戻し、GNU coreutils の引用(`quote`・`quoteaf`)。
  - `taskmd_diff.rs`・`restore.rs`・`cleanup.rs`: 3つのサブコマンドの本体。`cleanup.rs` の `rm -rf` は、親の fd から辿ります。
  - `childenv.rs`: 本文の復元の cp の子の環境。
  - `tests.rs`: 単体テスト(23件)。旧版を測った固定期待(`native/ci/implement_guard_fixtures/expected_old.json`)と同じ地点を、差し込み点で起こして照らします。
    - 故障の固定期待と照らす1件(`faults_match_the_measured_old_version`)は、Linuxだけで流します。Linuxで測ったerrnoの文が、Macの文と違うためです。Macでは22件です。
- `restore.rs` は、exec の時点に当たる所で、R4Rの公開関数(`start`・`parse_request`・`Restore`・`emit`・`exit_flush`・`exit_close` など)を、`examples/r4r_contract.rs` と同じ順に、同じプロセスで呼びます。R4Rの中身は変えていません。errno の文は `restore_taskmd/errno_text.rs`(Linuxは生成物の `errno_glibc.rs`、Macは `platform` の `strerror_text`)から出します。
- `crates/platform/src/implement_guard.rs` は、起動の前の記録・信号の扱いと mask・umask・`/dev/null` への差し替え・fd の種類・環境の置き換え・`faccessat`・地域設定の判定・`rm -rf` の走査(`openat`・getdents・`fstatat`・`unlinkat`)を、安全な関数で公開します。
  - S3I-A の OS の呼び出し(`libc` の関数と `unsafe`)は、このファイルの安全な関数の中だけにあります。例は、信号の扱いと mask・`raise`・umask・fd の差し替えと種類(`dup2`・`fstat`・`fcntl`・`BorrowedFd::borrow_raw`)・環境の読み取りと置き換え(`environ`・`clearenv`・`setenv`)・利用者の番号とログインのシェル(`getuid`・`geteuid`・`getpwuid`)・`faccessat`・`pthread_self`・Macの `newlocale` と、S3I-Bが足した子の起動(`fork`・`execve`・`waitpid`)・`mkfifo` です。全部の並びではありません。全部は、そのファイルの `unsafe` の所で見てください。
  - Macの errno の文の `strerror_r` は、R4Rの `platform/src/restore_taskmd.rs` の `strerror_text` に足しました(S3I-A が足した `unsafe`)。
- `crates/cli/examples/implement_guard_contract.rs` は検査専用入口です。`args_os()` からプログラム名を除いた argv を、旧版と同じ形で受けます。
  - `#![deny(unsafe_code)]` の中で、初期化の表への登録(Linuxは `.init_array`、Macは `__DATA,__mod_init_func`)の1項目だけを `#[allow(unsafe_code)]` にしています。`main` の前に、引き継いだ `SIGPIPE` の扱いなどを記録するためです。製品の実行ファイルはこの関数を参照しないので、`main` の前に何も走りません。
  - 故障を注入する環境変数や、時間を縮める入口はありません。差し込み点は単体テストの中だけで働きます。
- Rustの単体テストは、`cargo test --locked -p dev-workflow-cli --example implement_guard_contract` で流れます(S3I-Aの時点のLinuxで83件。R4Rの件を含む。S3I-Bを足した後は115件)。platformの6件(S3I-Bを足した後は12件、#589の後は14件)は `cargo test --locked` で流れます。

契約と当てた決定は [設計のS3I-A節](../docs/design.md#implement-guardのgitを呼ばない3コマンドと記録の読み取りs3i-a)にあります。
[比較の手順と件数](../docs/testing.md#s3i-aの比較)に従ってください。通常の`cargo test --locked`だけでは、exampleの単体検査と旧版比較は完了しません。

## implement-guardのtake(S3I-B)

#475で、`implement-guard.sh`(以下「旧版」)の `take`(実装を任せる前の状態を保護領域に記録するサブコマンド)の本体を実装しました。D3(#626)で製品の登録表に足しました([D3の節](#diff-snapshotとimplement-guardの製品への登録d3))。`config-check` の全部と `compare` の照合は、[S3I-C #476](#implement-guardのconfig-checkとcompareの照合s3i-c) で移しました。

- `crates/cli/src/commands/implement_guard/` に、S3I-Aの部品と並べて置きました。
  - `take.rs`: `take` の本体。旧版と同じ順に進みます。
  - `git.rs`: gitと、退避(元のファイルを記録の中へコピーしておくこと)の `cp -a` の起動。子の環境・PATHの探し方・入出力の向き・起動の失敗の文を旧版に合わせます。
  - `base.rs`・`owner.rs`: 記録の置き場の解決と作成・所属の印(どのリポジトリの記録かを示すファイル)。
  - `snapshot.rs`・`untracked.rs`: gitで取る5つの要素の記録・未追跡ファイルの列挙と上限と退避。
  - `vars.rs`・`take_vars.rs`: 旧版の変数のうち、子の環境に出るものの再現。
  - `config_origins/`: 設定の出典(どの設定ファイルが効いているか)の収集。`assoc.rs`(bashの連想配列の並び)・`budget.rs`(読み取り量の上限)・`bounded.rs`(上限つきの読み取り)・`parser.rs`・`roots.rs`・`walk.rs`・`context.rs`・`selector.rs`・`effective.rs` に分けました。
  - `take_tests.rs`: 単体テスト。旧版を測った固定期待(`native/ci/implement_guard_take_fixtures/`)と照らします。
- S3I-Aの `mod.rs`・`shell.rs`・`sites.rs`・`state.rs`・`cleanup.rs` に、`take` の入口・後始末・失敗の場所の表を足しました。
- `crates/platform/src/implement_guard.rs` に、子の起動(`fork`・`execve`・`waitpid`)と `mkfifo` などの安全な関数を足しました。
  - FIFO(名前つきパイプ)を読むときは `FifoReader` を使います。`read` の中で待つと、macOSではまれに止まります(#589)。
- 検査専用入口は、S3I-Aと同じ `crates/cli/examples/implement_guard_contract.rs` です。`take` は本体まで動きます。
- Rustの単体テストは、S3I-Aと同じ `cargo test --locked -p dev-workflow-cli --example implement_guard_contract` で流れます(Linuxで115件。S3I-AとR4Rの83件を含みます)。

契約と認めた差は [設計のS3I-B節](../docs/design.md#implement-guardのtakes3i-b)にあります。
[比較の手順と件数](../docs/testing.md#s3i-bの比較)に従ってください。通常の`cargo test --locked`だけでは、exampleの単体検査と旧版比較は完了しません。

## implement-guardのconfig-checkとcompareの照合(S3I-C)

#476で、`implement-guard.sh`(以下「旧版」)の `config-check` の全部と、`compare` のGitを呼ぶ前の照合を実装しました。記録と今のhooks・設定を比べ、違えばgitを1回も起動せずに止まる部分です。D3(#626)で製品の登録表に足しました([D3の節](#diff-snapshotとimplement-guardの製品への登録d3))。`compare` の取り直しと判定は、[S3I-C2 #579](#implement-guardのcompareの取り直しと判定s3i-c2) で移しました。

- `crates/cli/src/commands/implement_guard/` に、次の部品を足しました。
  - `config_check.rs`: `config-check` の本体と、`compare` の入口。照合が同じだった `compare` は、`compare.rs` へ進みます。
  - `hooks_config.rs`: hooksと設定の照合(`check_hooks_config`)と、変わった物を `CHANGE=` の行にする部分。
  - `config_origins/verify.rs`: 設定の出典と使用先の照合。前半はファイルを読むだけで、gitを起動しません。
  - `verify_tests.rs`: 単体テスト。旧版を測った固定期待(`native/ci/implement_guard_compare_fixtures/`)と照らします。
- `config_origins/` の `walk.rs`・`context.rs`・`roots.rs` に、記録と比べる枝を足しました。
- `crates/platform/src/implement_guard.rs` に、`SIGCHLD` を無視した起動でも子の終わりを待てるようにする `wait_for_children` を足しました。#580 からは `take` も使います。
- 検査専用入口は、S3I-Aと同じ `crates/cli/examples/implement_guard_contract.rs` です。
- Rustの単体テストは、S3I-Aと同じ `cargo test --locked -p dev-workflow-cli --example implement_guard_contract` で流れます(Linuxで158件。S3I-A・S3I-B・S3I-C2・R4Rの分を含みます)。

契約と認めた差は [設計のS3I-C節](../docs/design.md#implement-guardのconfig-checkとcompareの照合s3i-c)にあります。
[比較の手順と件数](../docs/testing.md#s3i-cの比較)に従ってください。

## implement-guardのcompareの取り直しと判定(S3I-C2)

#579で、`implement-guard.sh`(以下「旧版」)の `compare` の残りを実装しました。作業ツリーとGitの情報をもう一度記録し、`take` の記録と比べて、`RESULT=` と終了値を決める部分です。D3(#626)で製品の登録表に足しました([D3の節](#diff-snapshotとimplement-guardの製品への登録d3))。

- `crates/cli/src/commands/implement_guard/` に、次の部品を足しました。
  - `compare.rs`: 取り直し・要素ごとの比較・退避の確かめ・判定。
  - `compare_tests.rs`: 単体テスト。
- `take` と共通の部品(`snapshot.rs`・`untracked.rs`・`meta.rs`・`take.rs` など)に、`compare` の枝を足しました。`compare` の枝は、`cp` を起動しません。
- gitが信号で終わったときの知らせの行と、作業ファイルを読めないときの文は、`shell.rs` の `job_notice`・`sha256_notice` などの部品で出します。#580 からは、`take`・`config-check`・`compare` の3つが同じ部品を使います。
- 検査専用入口は、S3I-Aと同じ `crates/cli/examples/implement_guard_contract.rs` です。

契約と認めた差は [設計のS3I-C2節](../docs/design.md#implement-guardのcompareの取り直しと判定s3i-c2)にあります。
[比較の手順と件数](../docs/testing.md#s3i-cの比較)に従ってください。

## diff-snapshotの全モード(S3D)

#472で、旧`diff-snapshot.sh`の全モードに対応する専用モジュールを実装しました。D3(#626)で製品の登録表に足しました([D3の節](#diff-snapshotとimplement-guardの製品への登録d3))。D2(#542)からは、R4Sの部品が`#[path]`で読み込むYAMLの再帰の上限の部品(`core/src/s3d_profile/parser_budget.rs`と、その中の`legacy_parser.rs`・`legacy_scanner.rs`)が、製品の`loop-state`の中に組み込まれます。製品の`loop-state`はこの部品の入力(`snapshot`)に`None`を渡すので、この部品は動きません。

- `crates/cli/src/commands/diff_snapshot::execute(Vec<OsString>, Signals)`は、`CommandOutput`を返します。`main_entry()`は引数を`args_os()`から取り、信号の受け口を入れて最終の標準エラーを出します。
- `crates/cli/examples/diff_snapshot_contract.rs`が`main_entry()`だけを呼びます。製品の`dev-workflow`には登録しません。`#![deny(unsafe_code)]`で、起動前の信号とfdの状態を記録する`.init_array`の初期化子だけを例外にしています。
- 専用モジュールは、引数(`args`・`helper_args`)・GNU ERE(`ere`)・安全なGit実行(`git`)・事前検査(`precheck`)・承認値(`approval`)・profile(`secret_profiles`)・追跡と未追跡の分類(`tracked`・`untracked`)・11節(`report`)・出力(`output`)・公開(`publish`)に分かれます。
- `git::Git`の`root`は、対象のルートが決まるまで「無し」です。そのときの`git`は、作業場所を引き継いで起動します。`profile`は、ルートが無ければ起動せずにエラーを返します(#593)。
- 外部に起動するのは`git`と`grep`だけです。ほかの道具の処理と失敗の診断は`tools`が持ち、旧版の行番号・文面(`LC_ALL=C`の英語)・終了値に合わせます。`strerror_table`はglibc 2.39の固定表(134件)です。
- 生バイトの引数・パス・Git出力を`to_string_lossy`で変えません。`legacy_text`は、旧Pythonの`PYTHONINTMAXSTRDIGITS`・不正な`PYTHONHASHSEED`・標準入力がディレクトリのときの起動失敗とUTF-8の診断を受け持ちます。文字コード設定は読みません。
- `typed_tests`(`cfg(test)`)は、Rustの型で操作を差し替えて、公開の前後・信号・profileの差替え・時刻・書き込みの故障を検査します。通常の入口にはこの差替えを有効にする引数や環境変数がありません。

#### platformの専用部品

- `platform::diff_snapshot::fs`は、保持したディレクトリからのprofile読取り(`current_profile`)・読取りと同時のhash(`read_and_hash`)・生パスの`read_link`と`open_size`・標準fdへの書き込み(`write_standard`)・開始時の場所の保存と復帰(`SavedDirectory`)・OSの`strerror`(`os_strerror`)を持ちます。
- `platform::diff_snapshot::process`は、旧bashが子の環境へ渡す`LINENO`(`Lineno`)、profile用`git`の10秒つきの取得(`profile_capture`)・期限なしの取得(`capture`)・パイプ(`pipeline`)・bashが子へ渡す環境の再現(`Shell`・`export`)を持ちます。
- `platform::diff_snapshot::signals::Signals`が、旧bashの信号と終了値を再現します。`locale::lc_all`は、`LC_ALL`に指定したlocaleが入っているかをglibcの規則(Linux)かDarwinの`newlocale`(Mac)で判定し、muslの`setlocale`には聞きません。
- `Operations`・`Audit`・`AuditScope`・`FaultScope`は、検査用の操作の差替え・読取りの記録・故障の注入です。通常は`NativeOperations`・`NoAudit`が使われます。
- 残るlibcの直接呼出しの理由は`platform/src/diff_snapshot/mod.rs`の冒頭にあります。`rustix`には`process`・`rand`・`stdio`の機能を足しました。`Cargo.lock`は変わりません。

#### coreの専用部品

- `core::s3d_profile::snapshot_patterns(raw, SnapshotYamlPolicy)`は、1つのprofileの`secret_paths`相当を、`CodepointString`の一覧か`SnapshotProfileError`で返します。既定の追加と重複除去はしません。
- `SnapshotYamlPolicy::python_3_10(LegacyIntLimit)`は、CPython 3.10.11・PyYAML 6.0.3の再帰条件を使います。`recursion`は旧処理の呼出段数を数え、実スタックの深さを使いません。`legacy_scanner`と`legacy_parser`が、token取得の順と状態遷移を再現します。
- `validate_glob`はglob1件を検査します。`codec`は、厳密なUTF-8の検査と孤立surrogateの符号化の失敗位置だけを持ちます。
- `loop_state`には、用途別の入口が必要とする型情報と解析段階の観測を足しました(共有ファイル。既存の入口の受理条件と結果は変えません)。

契約と承認済みの差は [設計のS3D節](../docs/design.md#s3dに限る承認済みの差)にあります。
比較の流し方・版に依る欄・手元実測は [testing.md](../docs/testing.md#s3dの比較)にあります。
通常の`cargo test --locked`だけでは、旧版との比較は完了しません。

## 残り5本の解析補助(R4A)

#471で旧Pythonの5本(`resolve-task-store`・`candidate-keys`・`host-argv`・`loop-task-text`・`loop-child-output`)と同じ結果を返す部品を実装しました。
製品CLIの登録表・help・配布・既存呼出元(`loop.sh` など)は変えていません。未登録・未配布です。

- 本体は `crates/cli/src/commands/<名前>/mod.rs` にあります。ハイフンは下線にします(例: `candidate_keys`)。
  - 共通の部品は `commands/r4a_rest_support/` です(引数の解析 `args`・文字 `chars`・JSON `json`・NFC `nfc`・例外の表示 `exception`・二段のバッファ `runtime`・標準入出力と終了の工程 `stream`・起動前の拒否 `startup`)。
  - Unicode 13の表と `strerror` の表は `r4a_rest_support/unicode/` にあり、生成器(`generate*.py`)が同じ場所にあります。
- 入口の関数は、どれも `main(&mut Program, ...)` の形です。引数はバイトと文字番号を保つ `PyStr` で受けます。
  - `resolve_task_store::main(program, &Env, &[PyStr])`・`resolve(Option<&PyJson>)`(解析済みの値の判定)。
  - `candidate_keys::main(program, &Env, &[PyStr])`・`check_text(&[u32], Option<&[u32]>)`・`normalize_key`。
  - `host_argv::main(program, &[PyStr])`・`validate(&[PyStr]) -> Result<(), Failure>`。
  - `loop_task_text::main(program, &[PyStr])`。
  - `loop_child_output::main(program, &[PyStr], 整数の桁の上限, &mut dyn PermlogHooks)`。
- `crates/platform/src/r4a_rest.rs` は、R4Aだけが使うOSの操作を、安全な関数で公開します。
  - 標準fdの種別と大きさ(`standard_fd_info`・`standard_fd_kind`)、端末幅(`terminal_size`)、スレッドの値(`pthread_identity`)。
  - 生の1回の入出力(`write_once`・`read_once`)。`EINTR` は、SIGINTを受け取っていなければ再試行します。受け取っていれば `INTR` を返します。
  - SIGINT(`install_sigint_handler`・`sigint_pending`・`take_sigint`・`exit_by_sigint`)。受け継いだ扱いが `SIG_DFL` のときだけ受け手を入れます。`SIG_IGN` はそのまま残します。
  - ファイルの読取り(`read_file`)と、permlogの読取り(`read_permlog`)。permlogは、親と末端をリンクを辿らずに1段ずつ開きます。
  - `PermlogHooks` は、検査が競合や `close` の失敗を差し込む口です。製品は `NoHooks` を渡し、何も起こしません。
- `crates/cli/examples/r4a_rest_contract.rs` は検査専用入口です。第1引数に5本の名前を取ります。
  - 検査専用の補助が3つあります(`strerror`・`chartable`・`nfc`)。
  - 環境変数で故障や競合を差し込む部品(`R4A_FAULT`・`R4A_RACE`・`R4A_CLOSE_FAIL`)は、このexampleの中にだけあり、製品の入口にはありません。
- 製品の `commands/mod.rs` には、5本を登録していません。
- Rustの単体テストは、`cargo test --locked -p dev-workflow-cli --example r4a_rest_contract` が48件、`-p dev-workflow-platform --example r4a_rest_platform` が7件です。

認めた旧版との差と、比較の前提の外は、利用者の決定7つ(2026-11-11 15:53・17:45・17:58〜22:38、22:31、2026-11-12 00:28・00:42・08:55)の範囲だけです。時刻つきの一覧は [設計のR4A節](../docs/design.md#認めた旧版との差と比較の前提の外利用者の決定の範囲)にあります。
契約は [設計のR4A節](../docs/design.md#残り5本の解析補助r4a)にあります。
[比較の手順と件数](../docs/testing.md#残り5本の解析補助の比較r4a)に従ってください。通常の `cargo test --locked` だけでは、旧版との比較は完了しません。

## 候補の採用と改名(R4C)

#478で、旧`adopt-candidate.py`(候補を進行中の名前へ採用する処理)と同じ結果を返す部品を実装しました。
製品CLIの登録表・help・配布・既存呼出元は変えていません。未登録・未配布です。

- 本体は`crates/cli/src/commands/adopt_candidate/`にあります。役割は次のとおりです。
  - `args`: 旧`argparse`(Python 3.10)相当の引数の解析・usage・help・端末幅。引数は生バイトのまま持ちます。
  - `paths`: `Path.absolute()`と`PurePosixPath`の字句だけの扱い。OSでリンクを解決しません。
  - `plan`: OSを触る前の順序(環境の印→無人実行→rootと候補の絶対化→相対化→候補名→採用名)。
  - `flow`: 旧`adopt()`の流れ。OS・候補解析・事前検査は、`Ops`・`Candidates`・`Precheck`の3つのtraitの向こうに置きます。
  - `candidate`・`index`: 保持SHAと読み直しの比較(本文とdev/ino)、改名前後のindex(stageが0の1件)の解析と比較。
  - `diagnostics`・`output`: 停止の文と旧Pythonの例外の表示、errnoの文(Linuxは基準の表、MacはOSの`strerror`)、正常時のJSON。
  - `runtime`・`program`: 旧Pythonの起動の失敗・環境変数の効果・標準出力の二段のバッファと出力の故障、`main()`全体。
  - `real`: 実際のOS操作(`RealOps`)と、事前検査(`SelfPrecheck`)。
  - `inject`: 検査専用の注入(下)。
- `crates/platform/src/adopt_candidate.rs`は、R4Cだけが使うOS操作を、安全な関数で公開します。
  - 保持したディレクトリ(`open_chain`)と、旧版と同じ手順の候補の読取り(`read_candidate`・`read_candidate_with`)。
  - リンクを辿らない`stat`(`stat_nofollow`)、無上書きの改名(`rename_noreplace`・`classify_rename`)、排他的な`link_noreplace`と`unlink`。
  - 保持したrootのfdから作業場所を決める子の実行(`run_in_dir`)。stdinは継承し、stdoutとstderrだけ捕捉します。
  - 実行するパスと`argv[0]`を分ける子の実行(`run_in_dir_with_executable`)。事前検査が、自分の実行物を`argv[0]=diff-snapshot.sh`で起動するために使います。
  - 自分の実行物の絶対パス(`own_executable_path`)。起動したとき(作業場所を変える前)に決めます。
  - SIGINT(`install_interrupt_handler`・`interrupt_protection`・`interrupted`・`interrupt_exit`)と、標準fdの調べ・書込み(`write_standard`・`standard_is_directory`・`standard_is_terminal`・`standard_blksize`)。
- `crates/cli/examples/adopt_candidate_contract.rs`は検査専用入口です。
  - S3Dの`diff_snapshot`と、R4Aの`candidate_keys`とその依存(`r4a_rest_support`・`resolve_task_dir`・`task_digest`)を`#[path]`で取り込みます(複製しません)。R4Aの`r4a_rest_contract`と同じ形で、exampleの中に`mod commands`の置き場を作ります。
  - 子のモード: `main`の最初に`argv[0]`だけを見ます。`diff-snapshot.sh`と完全に一致するときは、R4Cの設定(信号・起動時の調べ・注入の読取り)より前に、S3Dの入口`diff_snapshot::main_entry`へ入ります。事前検査は、この形で自分自身を子として起動します。
  - 候補解析は、`CandidateKeys`が`candidate_keys::check_text(本文, None)`を呼び、戻りの`problems`を元の順のまま移します。辞書・文字列・配列以外が来たら内部の失敗として止めます。
  - `#![deny(unsafe_code)]`で、`main`の前に起動前の状態を記録する初期化子の1項目だけを許します(S3Dのexampleと同じ)。
- 注入の仕組み: 環境変数`R4C_FAULT_SPEC`が指すJSONの仕様を、`Ops`と`Precheck`の境界(`Injected`・`InjectedPrecheck`)が読みます。
  - 旧版の比較用の道具が、旧テストと同じ点に差し込む操作を、Rustも同じ点へ差し込みます。点`start`では、`R4C_FAULT_NOTIFY`と`R4C_FAULT_WAIT`のfdで、比較器と同期します。
  - 仕様の書き方は`native/ci/adopt_candidate_fixtures/fault_scenarios.json`と`check_adopt_candidate.py`にあります。
  - この環境変数は、このexampleだけにあります。製品の入口にはありません。
- 製品の`commands/mod.rs`には、登録していません。
- 既知の窓: forkの直後から`prepare_child`の信号のmaskの設定までの短い間に届いたSIGINTは、子へ届くのが少し遅れます(2026-11-12の実装レビュー4回目のトリアージで決めました)。旧版にも似た窓があり、0.25秒の待ちの中に収まります。
- Rustの単体テストは、`cargo test --locked -p dev-workflow-cli --example adopt_candidate_contract -- --skip diff_snapshot:: --skip candidate_keys:: --skip r4a_rest_support:: --skip resolve_task_dir_definition:: --skip task_digest_definition::`です。取り込んだS3DとR4Aの部品の単体テストは、それぞれのexampleの単体検査(ジョブ`quality`の`quality()`。S3DのMacは`s3d`ジョブの型検査)に残すので外します。件数は未確認です。

認めた旧版との差と、比較の前提の外は、全コマンドの決定の範囲と、#616で足した1つ(作業場所の親に通る権限が無い場所からの、本体の相対の起動)だけです。時刻つきの一覧は [設計のR4C節](../docs/design.md#r4cに限る承認済みの差)にあります。
契約は [設計のR4C節](../docs/design.md#候補の採用と改名r4c)にあります。
[比較の手順と件数](../docs/testing.md#r4cの比較)に従ってください。通常の`cargo test --locked`だけでは、旧版との比較は完了しません。

## environment-guardの設定とスクリプトの比較(S2E)

#470で、旧`environment-guard.py`(以下、旧guard)の9コマンドと内部reader(`host-check.py`が使う3つの関数)と同じ結果を返す部品を実装しました。
D2(#542)で、製品の登録表へ2つの起動の形を足しました(`run_product`)。内部readerは製品へ入れていません(呼び出し元の`host-check.py`は、控えの隣の旧guardのコピーのreaderを使います)。

- `dev-workflow environment-guard <引数>`(直接の形・`Form::Direct`): S2Eの比較の基準(U5)の`python3 -B <guard>`と同じ結果を返します。
  - D2で、`PYTHONCOERCECLOCALE`と2種類の地域設定の警告を足しました(S2Lと同じ部品。1つ目は起動の失敗より前、2つ目は起動の検査の後に`PyStream`の標準エラーへ書きます)。
- `dev-workflow environment-guard-held <引数>`(読み込み器を経た形・`Form::Held`): `loop.sh`の`py environment-run`(`python3 -I -c <補助> environment-run <sha> <guard> …`)と同じ結果を返します。
  - `PYTHON*`を読みません(`PYTHONCOERCECLOCALE`も読まず、`LC_CTYPE`は環境変数だけで書き換えます)。
  - 0以外の`SystemExit`(`main`の戻り値・`argparse`の終了2・`exec`の子の終了コード)と捕まえない例外は、guardの出力を残し、固定の読み込み器の1行(`ERROR [environment-guard] 保持した検査用コピーを安全に実行できない`)を足して終了20にします。`hook`は、代わりに拒否のJSONと終了0です(`output::run_main_held`)。
  - 変換しない物: 終了0・`KeyboardInterrupt`・`verify-pair`の`os._exit(20)`(本体の戻り値`OS_EXIT_20`)。`-c`の起動なので、直接の形の`main`の後の`flush_io`はありません。
  - 呼出しの深さは、直接の形より5段深くします(`dispatch::HELD_EXTRA_DEPTH`)。旧版の境目(利用者フォルダは985段まで通り、986段は`host-allowlist`だけが落ち、987段は全部が落ちる。照合のコピーの木は、987段では`RecursionError`にならずに照合が失敗し、988段は`RecursionError`で照合が失敗する)を`native/ci/check_d2.py`が比べます。
- `run_process`は、引数の列・端末の幅・起動の形を受け取ります。検査専用の入口は`args_os().skip(1)`と`Form::Direct`を渡します。

- 本体は`crates/cli/src/commands/environment_guard/`にあります。役割は次のとおりです。
  - `args`・`output`・`runtime`・`error`・`errno_table`・`startup`: 旧`argparse`(Python 3.10)相当の引数の解析・usage・help、旧Pythonのbuffering・途中のflush・終了時のflush失敗(終了コード120)、旧版の例外の型名と理由、`errno`の文(Linuxはglibcの表)、`PYTHONUNBUFFERED`・`PYTHONINTMAXSTRDIGITS`・`PYTHONHASHSEED`の扱い、旧Pythonが起動時に止まる経路(診断を標準エラーへ書き、終了コード1)。
  - `pyvalue`・`pyjson`・`pyops`・`pystr`・`pypath`・`unicode_tables`: Pythonの値と等しさ、JSONの読み書き(用途ごとの読取り3種と書き出し5種)、文字列(空白・NFC・切り詰め)、`Path`と`expanduser`。Unicodeの表は、Python 3.10(Unicode 13.0.0)から作ります。
  - `budget`・`fsio`・`depth`: 観測1回ごとの予算(項目10,000・1ファイル16MiB・総量128MiB・15秒)、リンクを辿らないファイル操作と親の照らし直し、旧Pythonの再帰の深さの数え方。
  - `component`・`record`・`gitconfig`・`specs`・`inventory`・`settings`・`snapshot`・`state`・`entry`: 部品の木・記録・Git設定の解析(旧版と同じ順序の観測と拒否)・控え`version 3`の値と照合。
  - `bootstrap`・`copy`・`pair`・`dispatch`: `bootstrap`、`read`・`exec`・`hook`、`verify-pair`と、コマンドの振り分け。
  - `reader`: 内部reader3つ(`read_host_settings`・`read_components`・`component_policy_digest`)のAPI。Pythonの値と同じ意味の型(`PyValue`)か、旧版の例外と同じ型名と理由を持つエラーを返します。
- `crates/platform/src/environment_guard.rs`は、S2Eだけが使うOS操作を、安全な関数で公開します(例外は、`main`より前に呼ぶ`unsafe`関数`capture_inherited_sigpipe`だけです)。
  - ディレクトリ一覧(本体は、#615から`listing.rs`)・`readlinkat`・排他作成・`fchmod`・リンクを辿らない`chmod`・`fsync`・`mkdirat`・標準入力の期限つき待ち(`poll`。Macの`verify-pair`は旧版の`select`と同じ呼出しを使う)。`go`の待ち(`wait_readable_interruptible`)は約100ミリ秒に区切り、待ちの前と区切りごとに`SIGINT`の印を見ます。残りの時間は、入口で決めた期限(単調な時計)から区切りごとに計算し、区切りの回数では数えません(区切り1回が延びても、合計は期限を大きく越えません)。子の`wait`も、`WNOHANG`と最大10ミリ秒の休みで印を見直します(印を見てから待ちに入るまでに届いた信号を取りこぼさないため)。
  - 子の起動(`fork`と`execve`。PATHの探し方・受け継ぐfd・子の信号の設定を旧Pythonの`subprocess`に合わせます)と、`SIGINT`・`SIGXFSZ`の扱い、利用者データベースの読取り(`~user`)。
  - `unsafe`は、この1ファイルの関数の中だけに置きます(各所に安全の理由を書きました)。ただし、初期化の表への登録の`static`だけは、マクロを展開した側(下の5つの入口とplatformのテスト)に生まれます(下の`main`より前の初期化を参照)。`cli`の`environment_guard`は`unsafe`を使いません。
- `crates/cli/examples/s2e_contract.rs`は検査専用入口です。`#![forbid(unsafe_code)]`で、9コマンドを動かします。
  - 隠しコマンド: 引数が`reader-`で始まるときだけ、内部reader3つを呼び、返した値を型の印つきの1行のJSONで出します。`reader-host-settings <state> <sha256> [呼出し側の深さ]`・`reader-components …`・`reader-policy-digest …`です。比較器が、旧版の同じ関数の値と比べます。
  - 製品の入口には、この隠しコマンドも、注入の入口もありません。
- 細かい競合(`lstat`と`open`の間・`EINTR`の注入など)は、`cfg(test)`のフックだけで差し込みます。フックは製品と同じ関数の中にあり、フックを外した経路は製品と同じコードを通ります。単体検査は`observe_tests.rs`・`race_tests.rs`・`command_tests.rs`・`copy_tests.rs`にあります。
- `main`より前の初期化は、検査専用入口(`examples/s2e_contract.rs`・`examples/loop_state_fixture.rs`・`examples/review_guard_contract.rs`・`examples/integrate_guard_contract.rs`)と、D2からの製品の入口(`src/main.rs`)と、platformのテストにだけあります。platformのマクロ`s2e_record_startup_state!`を展開した実行ファイルだけが、初期化の表へ`capture_inherited_sigpipe`を載せます(Linuxは`.init_array`、Macは`__DATA,__mod_init_func`)。この関数が、`main`より前に、受け継いだ`SIGPIPE`の扱いを`sigaction`で読んで控えます。
  - 展開してよいのは、この5つの入口に1か所ずつと、`environment_guard.rs`の`#[cfg(test)]`のテストのモジュールの中だけです。`scripts/test_native_s2e.py`が、展開の場所・別名・許可の外からの関数の参照を静的に確かめます。
  - `examples/review_guard_contract.rs`と`examples/integrate_guard_contract.rs`の2つは、S3Dの起動前の印も自分で登録するので、`#![deny(unsafe_code)]`です。同じ検査が、`unsafe`と登録がその`static`の1か所だけであることも確かめます。ほかの3つは`#![forbid(unsafe_code)]`です。
  - 展開した側のcrateに`#[unsafe(link_section)]`の`static`が生まれます(外部のマクロの展開なので、`#![forbid(unsafe_code)]`には当たりません)。対応外のOSでは何も登録せず、`inherited_sigpipe()`は`None`です(`compile_error!`にしません。控えが無い機種は既定へ戻す、という今までの動きを変えないためです)。
  - Rustの標準ライブラリは、`main`の前に`SIGPIPE`を無視へ変えるので、受け継いだ値はこの時点でしか読めません。
  - 初期化関数は、確保・ロック・Rustの入出力を使いません。控えは`inherited_sigpipe()`で読みます。設定の段階の起動の失敗の診断を書く前に、控えが無視でなければ既定へ戻すために使います。
  - Macでは、CIの`s2e-universal`・`d2-universal`が、署名後の実行物を両CPUで比べます。
- 製品の`commands/mod.rs`には、D2で`environment-guard`・`environment-guard-held`を登録しました。隠しのreaderコマンドと注入の入口は登録していません。
- D2(#542)から、このソースから作る製品の`dev-workflow`には、`main`より前の処理が1つ入ります(`capture_inherited_sigpipe`。受け継いだ`SIGPIPE`の扱いを読むだけで、書き込みも確保もしません)。
  - 2026-11-27に、muslのreleaseで確かめました。`strace -f -e trace=rt_sigaction dev-workflow --version`の最初の呼出しが`rt_sigaction(SIGPIPE, NULL, …)`(読むだけ)で、その後に標準ライブラリが`SIGPIPE`を無視へ変えます。
  - 製品の`.init_array`の大きさは、muslで0x10です(D2の前のソースは0x8)。
  - `probe`・`resolve-task-dir`の結果が変わらないことは、`native/ci/check_probe.py`・`check_resolve_task_dir.py`で確かめます。
  - 2026-11-26までの記録: D2の前のソースの製品には、`main`より前の処理が入らなかった(gnu 0x10・musl 0x8。R4Eの前のmainと同じ)。
- Rustの単体テストは、`cargo test --locked -p dev-workflow-cli --example s2e_contract`です。作業機のdebugで、glibcは193件、muslは194件が通りました(2026-11-26。`go`の待ちの検査を足した後)。D2で読み込み器を経た形の検査を4件足し、glibcは197件が通りました(2026-11-27)。

認めた旧版との差と、比較の前提の外は、利用者の決定(U1〜U7と全コマンドの決定)と、`SIGINT`を送る時点についての管理担当の判断(2026-12-27。#540)の範囲だけです。時刻つきの一覧と契約は [design.md](../docs/design.md) のS2Eの節にあります。
[testing.md](../docs/testing.md) のS2Eの比較の節(手順と件数)に従ってください。通常の`cargo test --locked`だけでは、旧版との比較は完了しません。

## 製品への登録と新しい読み込み器(D2)

#542(D2)で、S2LとS2Eを製品の登録表に足し、`loop.sh`に新しい読み込み器を入れました。
`DEV_WORKFLOW_ENGINE=rust`のときの`loop.sh`だけが、新しい読み込み器を経て3つのコマンドを呼びます。未設定・`legacy`では、旧版のPythonを使います。

| コマンド | 置き換える旧版の起動 | 読む`PYTHON*` |
|---|---|---|
| `dev-workflow loop-state <引数>` | `"$PY_ABS" <loop-state.py> <引数>`(`loop.sh`の8か所) | `PYTHONHASHSEED`・`PYTHONINTMAXSTRDIGITS`・`PYTHONUNBUFFERED`と、D2で足した`PYTHONCOERCECLOCALE` |
| `dev-workflow environment-guard <引数>` | `"$PY_ABS" -B <guard> <引数>`(開始時の`host-paths`・`bootstrap`) | S2EのU5の3つと`PYTHONCOERCECLOCALE` |
| `dev-workflow environment-guard-held <引数>` | `python3 -I -c "$PY_HELPER" environment-run <sha> <guard> <引数>`(残りの7か所) | 読まない(旧版は`-I`) |

- 実行ファイルの大きさと比較の時間の記録は、[docs/testing.md](../docs/testing.md) にあります。
- スタックの大きさはOSの既定(`RLIMIT_STACK`)に任せます(`main`のスレッドで動かします)。

### 新しい読み込み器

- 字面は`loop.sh`の`NATIVE_LOADER`の1か所だけです(`read -r -d '' NATIVE_LOADER <<'PY'`)。引数の並びと手順は、その直前のコメントにあります。
- 起動は`<Python> -I -c "$NATIVE_LOADER" <形> <元のLC_CTYPEの有無> <値> <受け継ぐ信号> <SHA-256> <実行ファイル> <guardのSHA-256か-> <guardか-> <引数>`です。
  - 親と末尾をリンクを辿らずに開き、通常ファイルを8 MiB・15秒以内で読んで、SHA-256を照らします(`ENVIRONMENT_LOADER`と同じ開き方)。
  - 封を付けられるmemfd(`MFD_EXEC`。`EINVAL`なら付けずに作り直す)へ書き、4つの封を付けます。`RLIMIT_FSIZE`のソフトの上限が足りなければ、書く間だけハードの上限まで上げ、封の後に戻して読み直します。
  - 封を確かめ、memfdを読み直して照らし直します。時間切れの印を0にし、`SIGALRM`・`SIGINT`・`SIGPIPE`・`SIGXFSZ`と`LC_CTYPE`を`loop.sh`から受け継いだ値へ戻して、memfdのfdを`execve`で起動します。
  - 失敗は起動せず、`environment-guard`の形は`ERROR [environment-guard] 保持した検査用コピーを安全に実行できない`、`loop-state`は`ERROR [dev-workflow] 保持した実行ファイルを安全に起動できない`と終了20です。`KeyboardInterrupt`は変換しません。
  - `environment-guard-held`のときは、旧guardのコピーも同じ開き方(1 MiB)で照らし、実行はしません。
  - memfd・封の名前を持たないPython(uvが入れるpython-build-standaloneなど)では、Linuxの番号と`ctypes`の`memfd_create`を使います。`os.execve`がfdを受けないPythonと、memfdを作る手段が無いPythonでは、起動せずに上と同じ1行と終了20で止まります(パスで起動し直しません)。

### 旧版との比較

| 入口 | 確かめること |
|---|---|
| `native/ci/check_s2e.py --fixture <s2e_contract> --product` | Rustの側を製品の`environment-guard`(直接の形)にしてS2Eの比較を流す。隠しのreaderを使う項目は`--fixture`の検査専用の入口のまま |
| `native/ci/check_s2e.py --fixture <s2e_contract> --product --form held` | 旧版を`loop.sh`の`py environment-run`の形、Rustを新しい読み込み器を経た製品の`environment-guard-held`にして、9コマンドの流れ・read・exec・hook・verify-pairの流れ・上限の端・出力の故障を比べる(Linuxだけ)。旧版の固定期待には、固定の読み込み器の変換を当てる |
| `native/ci/check_loop_state.py --product` | Rustの側を製品の`loop-state`にしてS2Lの比較を流す(`--fixture`と同時には指定しない) |
| `native/ci/check_d2.py` | 新しい読み込み器を経た製品の3つの形を、旧版の`loop.sh`の起動の形と比べる(Linuxだけ) |

- 3つとも、製品を`DEV_WORKFLOW_TEST_NATIVE_BINARY`で渡します。未設定・空・相対・不在・実行不能なら失敗です。
- D2で、S2EとS2Lの比較器(検査専用の入口でも製品でも流れる)にも、地域設定の場面を足しました。
  - S2E: `check_s2e.py`の`locale_cases`と、`s2e_commands.py`の項目`x-locale-copy`(全機種で必須)です。
    - `locale_cases`は、`PYTHONCOERCECLOCALE`の4つ × 代表の地域設定6組と、警告が出る2組 × 起動の失敗3つ × 親の`SIGPIPE` × 標準エラーの24組です。
    - `x-locale-copy`は、108組の地域設定で、`exec`のbashの子が受けた環境の全体を比べます。
  - S2L: `loop_state_decision_cases.py`の4つの群です。
    - `locale_coercion`: 108組の地域設定で`snapshot`を流し、gitの子が受けた`LC_CTYPE`を比べます。
    - `locale_sigpipe`: 警告が出る2組 × 起動の失敗 × 親の`SIGPIPE` × 標準エラーの24組です。
    - `startup_sigpipe`: 設定の段階の失敗 × 親の`SIGPIPE`の4組です。
    - `startup_sigxfsz`: 書けるファイルの大きさの上限0の通常ファイルへ、設定の段階の失敗と警告を書く4組です。
- `check_d2.py`の群は次のとおりです。群ごとの件数を固定しています。
  - 通常の9コマンドとloop-stateの入力・起動の失敗(`SIGXFSZ`を含む)・`RLIMIT_FSIZE`・閉じたfd 0〜2。
  - 受け継いだ`SIGPIPE`と地域設定の警告・地域設定の組(27組 × `PYTHONCOERCECLOCALE`の4つ × 3つの形)。
  - 起動の失敗の重なり(標準入力・標準出力がディレクトリ)・再帰の深さの境目・`KeyboardInterrupt`。
  - 読み込み器の性質(`cat`の実体を照らして起動し、戻した信号・`LC_CTYPE`・上限を読む。memfdの名前を持たないPythonと、`os.execve`がfdを受けないPythonの形も、名前を消した前置きで再現する)・比較器の自己検査。
  - `--standalone-python <Python>`を渡すと、そのPython(例: uvのpython-build-standalone)で読み込み器を動かす群を足します。
  - 最後の行は、旧新の一致・旧新それぞれの個別の期待・旧版と比べない固定の確かめ・比較器の自己検査の数を出し、その和が総数です。
- 個別の期待(旧新それぞれ)にするのは、次の場面だけです。
  - 起動の失敗が2つ重なり、新しい読み込み器(`-I`で`PYTHON*`を読まない)が先に標準入出力の失敗で止まる場面。
  - 書けるファイルの大きさのハードの上限が実行ファイルより小さく、新しい読み込み器が起動の前に止まる場面。
  - U3(`hook`)・U7(閉じたfd)。
- CIでは、新しい必須ジョブ`d2`と`d2-universal`で流します(`build.py d2`・`d2-universal`)。
  - `d2`: Linux 2機種・`build`の後。直接の形と読み込み器を経た形のS2E・S2L・`check_d2.py`を流します。上限は150分です。
  - `d2-universal`: Mac 2機種・`combine`の後。直接の形のS2EとS2Lだけを流します。上限は90分です。
  - 上限は、内側の上限の和と準備の5分より長くしました。

## diff-snapshotとimplement-guardの製品への登録(D3)

#626(D3)で、S3DとS3Iを製品の登録表に足しました。契約と決めたことは[設計書](../docs/design.md#diff-snapshotとimplement-guardの配布d3)にあります。

| コマンド | 呼ぶ部品 | 引数 |
|---|---|---|
| `dev-workflow diff-snapshot [ARGS...]` | `diff_snapshot::main_entry_with(argv)` | コマンド名を除いた引数を渡します。検査専用の入口は、起動時の引数を自分で読む`main_entry()`のままです |
| `dev-workflow implement-guard COMMAND [ARGS...]` | `implement_guard::main_entry(argv)` | 同じ |

- 標準出力と標準エラーは、部品が旧版と同じ順に直接書きます。登録表は終了コードだけを受け取ります。
- 受け継いだ`SIGPIPE`の扱いは、製品の入口が控えた値(`environment_guard::inherited_sigpipe()`)を、`adopt_inherited_pipe`で2つの部品へ渡します。控えが無いときは、部品の既定のままです。
- 閉じた標準出力と標準エラーは、共通入口`launch.sh`が止める前提です。直接起動すると、旧版が0以外で終わる場面で0を返すことがあります。
- `restore_taskmd`は部品として実行ファイルに入りますが、単独のコマンドとしては登録しません。
- 比較器の流し方は[docs/testing.md](../docs/testing.md#d3の検査)、CIのジョブは[native/ci/README.md](ci/README.md)にあります。

## host-checkの実体の確かめと証明(R4H-1)

#550で、旧`host-check.py`の前半の6コマンド(`identity`・`same`・`proof-get`・`proof-match`・`probe-judge`・`proof-write`)と、9コマンド全部の引数の解析と同じ結果を返す部品を実装しました。
製品CLIの登録表・help・配布・既存呼出元は変えていません。未登録・未配布です。

- 本体は`crates/cli/src/commands/host_check/`にあります。役割は次のとおりです。
  - `args`: 9コマンドの旧`argparse`(Python 3.10)と同じ引数の解析・使い方の誤り・help(`COLUMNS`と端末の幅)。#615から、解析の本体はS2Eの下の`subcommand_args.rs`で、ここには引数の表と読み口があります。
  - `runtime`・`py`: 旧版の`main`の失敗の変換(終了3・20・2)、捕まえない例外の報告、差し込みの受け口(`Inject`。既定の`Plain`は何もしません)、旧版の31行目の`import time`の確かめの位置、Pythonの`str()`と`repr()`。
  - `fs`・`realpath`: リンクを辿らない読み書き・一時ファイルと`rename`・`fsync`の順、Python 3.10の`posixpath.realpath`。
  - `localtime`: 証明の日時(`time.strftime('%Y-%m-%dT%H:%M:%S%z')`)と、`import time`の確かめ(`import_time`)。Linuxはglibc 2.39の時刻帯の手順をRustで作り直し、MacはOSのlibcを呼びます。
  - `identity`・`proof`・`probe`・`dispatch`: 6コマンドの本体と、コマンドの振り分け。残りの3コマンドの本体は、R4H-3(#549)で足した部品です。下のR4H-3の節に書きます。
  - `frontmatter`・`rules`: R4H-2(#548)で足した部品です。次の節に書きます。
- Python の値・JSON・例外・出力の部品は、S2E(`commands/environment_guard/`)のものを使います。S2Eに足したのは、`pyjson.rs`の名前の重複を確かめる読み方(`Hooks::Pairs`)と、`fsio.rs`の`os_err`・`enc`の公開だけです。
- `crates/platform/src/r4h.rs`は、R4H-1だけが使うOS操作を安全な関数で公開します。`renameat`・自分への`SIGTERM`(`raise_terminate`)・Macの`strftime_probe_date`と`local_zone`(`tzset`・`localtime_r`・`strftime`)です。`unsafe`は、このファイルの関数の中だけに置きます。
- `crates/cli/examples/r4h_contract.rs`は検査専用の入口です。`#![forbid(unsafe_code)]`で、9コマンドを動かします。
  - 環境変数`R4H_CONTRACT_NOW`・`R4H_CONTRACT_MONOTONIC`・`R4H_CONTRACT_MAX_SECONDS`・`R4H_CONTRACT_AT`(決まった地点の信号とファイルの変更)を読むのは、この入口だけです。部品は差し込みを引数で受け取ります。
  - 旧版が読む`COLUMNS`・`LINES`・`TZ`・`TZDIR`も、この入口が読んで値の構造体で渡します。
  - 製品の入口には、差し込みの入口がありません。
- 製品の`commands/mod.rs`には、登録していません。
- Rustの単体テストは、`cargo test --locked -p dev-workflow-cli --example r4h_contract -- --skip environment_guard::`です(2026-11-28に作業機で55件が通りました)。
  - 同じexampleに入ったS2Eのテストは`--skip`で外します。S2Eのテストは`s2e_contract`で流します。
  - 自分へ`SIGINT`を送るテストは、テストの実行ファイルを起動し直して別プロセスで流します(プロセスで1つの`SIGINT`の印を、ほかのテストと取り合わないため)。

認めた旧版との差と、比較の前提の外は、全コマンド共通の決定と、R4Hに限る管理担当の決定(2026-11-27 21:10・2026-11-28 10:50)の範囲だけです。時刻つきの一覧は [設計のR4H-1の節](../docs/design.md#r4hに限る決定)にあります。
契約は [設計のR4H-1の節](../docs/design.md#host-checkの実体の確かめと証明の6コマンドr4h-1)にあります。
[比較の手順と件数](../docs/testing.md#r4h-1の比較)に従ってください。通常の`cargo test --locked`だけでは、旧版との比較は完了しません。

## host-checkの権限の宣言と許可の判定(R4H-2)

#548で、旧`host-check.py`の422〜974行と同じ結果を返す部品を実装しました。ファイル・環境変数・時刻を読まず、Pythonを起動しません。
製品CLIの登録表・配布・既存の呼出元は変えていません。未登録・未配布です。

| 公開API | 入力と結果 |
|---|---|
| `host_check::frontmatter::frontmatter_grants(raw, depth)` | 読み終わったバイト列から`allowed-tools`の規則の列を返す。宣言が無ければ`None`。いつもYAMLと照らし合わせる。`depth`は旧版の`cross_check_yaml`のフレームの深さ(5・6・7) |
| `host_check::frontmatter::frontmatter_grants_for_comparison(raw, depth, cross)` | 照らし合わせを省く形も選べる。検査専用の入口からだけ呼ぶ |
| `host_check::frontmatter::Refusal` | 拒否。`Unclear`・`UnclearKind`・`Stop`。理由は固定の文だけ。`PyException`へ変えられる |
| `host_check::rules::direct_allow_policy(settings, allowed_tools)` | 直接の許可の証明(規則の値は置かず、SHA-256だけ)と、許可リストの列を返す |
| `host_check::rules::parse_rule(rule)` | 規則を列挙型`Rule`(`Unknown`・`All`・`Exact`・`Prefix`・`Tool`・`Scoped`)にする |
| `host_check::rules::judge_rules(…)` | 許可リストより広い規則の列を返す |
| `dev_workflow_core::loop_state::host::host_frontmatter(text, int_limit, recursion)` | YAMLとして読み、最上位が空・対応表でない・対応表のどれかと、`allowed-tools`の値を返す。読めなければ`Unreadable` |

- ほかの関数(`scalar`・`flow_items`・`host_split`・`covered`など)も、旧版と1つずつ比べるために公開しています。
- 文字列は文字番号の列(`Vec<u32>`)で渡します。規則の分け方はS2Eの`settings::split_rules`を使います。
- `r4h_contract`は、環境変数`R4H_CONTRACT_PARTS=1`のときだけ、標準入力のJSONの行(`{"id", "op", "args"}`)ごとに部品を呼び、`{"id", "ok"}`か`{"id", "error": [型, 文]}`を返します。引数がある・知らない`op`・引数の過不足は、終了97で止まります。
- 単体テストは、R4H-1と同じ`cargo test --locked -p dev-workflow-cli --example r4h_contract -- --skip environment_guard::`で流れます(R4H-1の分を含めて66件。2026-12-25に作業機で数えました)。

契約と決定は [設計のR4H-2の節](../docs/design.md#host-checkの権限の宣言の読み取りと許可の判定r4h-2)、比較は [testing.mdのR4H-2の比較](../docs/testing.md#r4h-2の比較)にあります。

## host-checkのgrantsとcomponent-policyとinit-sanitize(R4H-3)

#549で、旧`host-check.py`の残りの3コマンドと同じ結果を返す部品を実装しました。Pythonを起動しません。
製品CLIの登録表・配布・既存の呼出元は変えていません。未登録・未配布です。

| 公開API | 入力と結果 |
|---|---|
| `host_check::grants::grants(cx, host, args, depth)` | 控え・許可リスト・利用者の設定のパスから、調べたファイルの数を返す。許可リストより広ければ止める |
| `host_check::grants::component_policy(…)` | 控えと許可リストから、名前空間・固定する設定・確認用の値を持つ`ComponentPolicy`を返す |
| `host_check::sanitize::read_bounded_stdin()` | 標準入力を4 MiBまで読む。`std::io::stdin()`は使わず、fd 0を直接読む |
| `host_check::sanitize::sanitize_supervisor(raw, public_names, depth)` | 起動時の出力から、残してよい欄だけを返す |
| `host_check::held::load_state(…)` | 控えを読み、SHA-256と形を確かめる |
| `host_check::held::verified_host_settings(…)`・`verified_components(…)`・`verified_component_digest(…)` | コピーを読んでSHA-256を照らし、S2Eの内部readerを呼ぶ。失敗は固定の理由に置き換える。コピーは実行しない |
| `host_check::namespace::component_namespace(components, depth)` | 部品の列から、主名・別名・公開名を決める |
| `host_check::component::checked_component_security(components, depth)` | 部品の列の、先頭の欄・hook・MCP・マニフェストの安全を確かめる |
| `host_check::refuse::Refuse` | 失敗。`Unclear`とほかの例外を区別する。`PyException`へ変えられる |

- `depth`は、旧版で呼ぶ側のフレームの深さです。`main`は2です。
- `host`は、環境変数・今のフォルダ・利用者の検索を渡す値です。検査用の入口は、S2Eの`HeldProcessHost`(`-I`の起動に合う形)を渡します。
- 保持したGit設定に`include`があると、S2Eの内部readerが`git config`を起動します。
  - そのため`run_process`は、旧Pythonと同じ条件で、起動の最初に`LC_CTYPE`を書き換えます。`PYTHONCOERCECLOCALE`は読みません。
- YAMLとの照らし合わせと、コピーの照合を省く引数・環境変数・設定はありません。
- 実行ファイルとコピーが同じ配布物の物かは確かめません。つなぐ側が確かめます。
- `r4h_contract`は、環境変数`R4H_CONTRACT_PARTS=3`のときだけ、標準入力のJSONの行ごとに部品を呼びます(`examples/r4h3/parts.rs`)。知らない`op`・引数の過不足は、終了97で止まります。
- 単体テストは、R4H-1と同じ`cargo test --locked -p dev-workflow-cli --example r4h_contract -- --skip environment_guard::`で流れます(R4H-1・R4H-2の分を含めて112件。2026-12-25に作業機で数えました)。

契約と決定は [設計のR4H-3の節](../docs/design.md#host-checkのgrantsとcomponent-policyとinit-sanitizer4h-3)、比較は [testing.mdのR4H-3の比較](../docs/testing.md#r4h-3の比較)にあります。

## implement-agentの引数の検査の区間(R4X-1)

#545で、`implement-agent.sh` の1〜714行(引数・使い方・値の検査・`--log-file` の語彙の正規化・既定表・指標・保護領域の候補の解決の始め)と、候補が1つも残らないときの725行を実装しました。製品CLIの登録表・help・配布・既存の呼出元は変えていません。715行から後は、次の [R4X-2 の節](#implement-agentの保護領域の作成からdry-runまでr4x-2)にあります。

- `crates/cli/src/commands/implement_agent/` に部品があります。
  - `mod.rs`: 入口 `main_entry(argv, stop)` と、旧版の行との対応表(先頭)。境界の印は、R4X-3 で無くなりました。起動したときに、bash と同じく自分の SIGQUIT を無視にし、SIGCHLD を既定に戻します。
  - `shell.rs`・`stdio.rs`・`sites.rs`: bash の実行時の再現(3つの罠の時点・組み込みの `echo` の書き出しと失敗・`on_err`・`die`・`fail_usage`・`on_signal`・EXIT の罠・止め所)と、失敗の場所と行番号の表。`die`・`on_err`・`on_signal` はログの状態(`LogState`)を値で持ち、開いた後はログにも書きます(R4X-2)。
  - `args.rs`・`usage.txt`: 引数・使い方(旧版の2〜98行)・値の検査・352行の空白だけかの確かめ。
  - `paths.rs`: `[ -f ]` などの判定・論理の `cd`・`pwd -P`(bash 5.2 の `sh_physpath` と同じ解き方)・`real_dir`・bash のコマンドの探し方。
  - `locale.rs`・`tools.rs`: glibc の setlocale・`LC_CTYPE` の文字コード・gettext の選び方と翻訳ファイルの読み方・訳した errno の文、`dirname`・`basename`(GNU coreutils 9.4 と glibc の `getopt_long`)。
  - `childenv.rs`・`launch.rs`: bash が子へ渡す環境(R4X-2 の区間の変数を含む)と、道具の起動(決定の表の (1)(2) の場合だけ)・待ち方・ジョブの知らせの行。
  - `state.rs`: 実装用既定表と形の検査・保護領域の候補(作成は R4X-2)。`--log-file` の正規化は、#582 で `common_state.rs` へ移しました。
  - `common_*.rs`・`quoting.rs`・`wide.rs`: `review-agent` と共用する部品です([一覧](#2つの側で共用する部品582))。
  - `tests.rs`: 単体テスト(#545 の時点で21件。既定表の形の崩れ G1・G4・行番号の表・使い方の写し・gettext と翻訳ファイル〈2つの所に分かれた翻訳ファイルを含む〉・`dirname`・`basename` の固定期待・論理の `cd` の固定期待・EXIT の罠の時点・罠を外した後の2回目の信号・`SHLVL` の数の読み方・書き込みの誤りの文・訳した errno の文)。`locale.rs` の4件・`tools.rs` の4件と合わせて29件です(2026-11-27)。
- `crates/platform/src/implement_agent.rs` は、起動の前の記録(信号の扱いと止め)・信号の扱いと受けた印・`raise`・fd の `fstat`・`write`・`read`・環境の読み取り・`getpwuid`・`faccessat`・道具の起動(`fork`・`dup2`・`execve`・`waitpid`・`pipe`)・Mac の `newlocale` と `nl_langinfo_l` を、安全な関数で公開します。R4X-1 の `unsafe` は、このファイルの中だけにあります。
- `crates/cli/examples/implement_agent_contract.rs` は検査専用入口です。`args_os()` からプログラム名を除いた argv を、旧版と同じ形で受けます。
  - `#![deny(unsafe_code)]` の中で、初期化の表への登録(Linuxは `.init_array`、Macは `__DATA,__mod_init_func`)の1項目だけを `#[allow(unsafe_code)]` にしています。製品の実行ファイルはこの関数を参照しません。
  - 先頭の隠しの引数 `--r4x1-stop <フォルダ>`(止め所で合図を待つ。地点は23個)は、この実行物だけが受けます。隠しの引数は、この1つだけです。
  - `dirname`・`basename` の Rust の再現は、隠しの引数で流さず、単体テストが固定期待 `native/ci/implement_agent_fixtures/tool_outputs.json`(基準の容器で本物の道具を測った594件)と照らします。
- 比較器は、`--mac-old-bash` を渡さない Mac では、Rust の結果を Mac の固定期待(`native/ci/implement_agent_fixtures/mac_fixed.json`。R4X-2 と #582 を足して946件。基準の容器で旧版を流して作る)と比べます。範囲 mac の残りの77件は、名前と理由を付けて未実施にします。扱いは [設計のR4X-1節](../docs/design.md#mac-での比べ方) にあります。
- Rust の単体テストは、`cargo test --locked -p dev-workflow-cli --example implement_agent_contract -- --skip environment_guard:: --skip host_check::` で流れます(Linux で192件〈R4X-3 と #583 を足した後。2026-12-28〉。R4R の60件を含む)。外した2つの部品のテストは、`s2e_contract` と `r4h_contract` で流れます。platform の15件(終わりの信号の表・受けた印・子の信号の扱い・Mac の `getcwd` の子の7件・Linux の長いパスの `getcwd` の1件・Mac のフォルダの持ち方の4件。子の信号の扱いの1件と長いパスの1件は Linux だけ)は `cargo test --locked` で流れます。

契約と当てた決定は [設計のR4X-1節](../docs/design.md#implement-agentの引数の検査の区間r4x-1)にあります。
[比較の手順と件数](../docs/testing.md#r4x-1の比較)に従ってください。通常の`cargo test --locked`だけでは、exampleの単体検査と旧版比較は完了しません。

## implement-agentの保護領域の作成からdry-runまで(R4X-2)

#565で、`implement-agent.sh` の715〜936行(保護領域の作成・ログの置き場の固定と開く・記録の頭・プロンプトの長さ・判定1〜3′)と、965〜974行(`--dry-run` の終わり)を実装しました。未登録・未配布です。製品CLIの登録表・help・配布・既存の呼出元は変えていません。937行のヘルプ照合から後は、次の [R4X-3 の節](#implement-agentのヘルプ照合から後r4x-3)にあります。

- #583 で、文字コードの扱いを `review-agent` の部品 `bash_text.rs` にそろえました([契約](../docs/design.md#文字コードの扱い583))。
  - 起動時に `BashText::from_env` で決め、`World.bash_codeset` に持ちます。
  - `state.rs` の `check_codeset` が、動かさない文字コードと、合わない地域設定のデータを、448行の所で終了値20で止めます。
  - `record.rs` の `count_with_tool`・`finish_length` は、`wc` の訳を Rust の中で作れないときに、本物の `wc` を先頭から起動します。先頭へ戻せなければ起動しません。
  - `shell.rs` の `loop_stdin` は、917行の判定で止まるときに起動する `rm` の標準入力です。
- 入口は R4X-1 と同じ `main_entry(argv, stop)` と、検査専用の `implement_agent_contract` です。
  - `--dry-run` を付けると、旧版の最後(終了値0)まで動きます。
  - 付けなければ、937行のヘルプ照合へ進みます(R4X-3)。
- `crates/cli/src/commands/implement_agent/` に足した部品:
  - `state.rs`: 候補の `mkdir -p`・`chmod 700`・除外の判定と、`mktemp -d`(`make_state_dir`)。`timeout_name` は、子の環境の `TIMEOUT_BIN` の値を決めます。
  - `log_place.rs`: `open_log`(既にあるファイルを壊さずに開く規則)・`pin_dir`(置き場の固定)・既定名の番号・`--log-file` の置き場・起動時の cwd へ戻る操作。
  - `record.rs`: 記録の頭・プロンプトの長さ。プロンプトの絶対パスと実行日時は、#582 で `common_record.rs` へ移しました。
  - `judge.rs`: `shown_command`(コマンドの表示)・`effective_bin`・判定1〜3′。`quote_cmd` と dry-run の終わりは、#582 で `common_record.rs` へ移しました。
  - `remove.rs`: `rm -rf` の再現。symlink を辿らず、いま居るフォルダから相対で探します。
  - `quoting.rs`・`wprint.rs`・`cd_help.txt`: 文に出す値の引用・印字できる字の表・`cd --help` の文。
  - `shell.rs`: ログへの書き込み(`log_line`)・差し替えの照合(`note_log_swap`)・モデルの行(`log_model_info`)・止め所の23地点(R4X-3 で足した分は、次の節)。
- `crates/platform/src/implement_agent.rs` の `Cwd` は、「フォルダに入る」「その中の相対の名前の操作」「起動時の cwd へ戻る」を閉じた型です。
  - Linux はフォルダの fd、Mac は処理するスレッドの cwd を使います。どちらかは、呼出側に見せません。
  - Mac で読めないフォルダは、パスの字と番号(デバイス・inode)で持ち、使うたびに照らします。違えば `Cwd::trouble` に残り、`Shell::placed` が命令の区切りで止めます。
  - Mac の `getcwd` は、`fork` した子の中でフォルダへ移って呼びます(`Cwd::path`)。親のスレッドの cwd は移しません。
  - Linux は、パスが4096バイト以上のときだけ、glibc と同じ手順で親をたどって組み立てます(`Cwd::path` と `getcwd`)。
  - Mac の `pthread_chdir_np`・`pthread_fchdir_np` は、実行時に `dlsym` で探します。Apple の非公開のヘッダの関数で、macOS 11・12 の実機では未確認です。
  - `open_log` は、`open` を1回だけ呼びます。割り込まれてもやり直しません。
- 実行日時は、R4H-1 の `host_check/localtime.rs` を使います。足したのは、型が0個だったかを返す `has_no_types` だけです。Mac は platform の `r4h::strftime_probe_date` を使います。
- 新しい外部の crate は足していません。`unsafe` は `crates/platform/src/implement_agent.rs` の中だけにあります。

契約と当てた決定は [設計のR4X-2節](../docs/design.md#implement-agentの保護領域の作成からdry-runまでr4x-2)にあります。
[比較の手順と件数](../docs/testing.md#r4x-2の比較)に従ってください。

## implement-agentのヘルプ照合から後(R4X-3)

#566で、`implement-agent.sh` の937〜964行と975〜1054行(ヘルプ照合・プローブ・本実行・時間切れ・走行中のランナーの止め方・生出力)を実装しました。これで `implement-agent.sh` の全部の行が動きます。未登録・未配布です。製品CLIの登録表・help・配布・既存の呼出元は変えていません。

- 入口は R4X-1 と同じ `main_entry(argv, stop)` と、検査専用の `implement_agent_contract` です。
  - `main_entry_with(argv, stop, wait)` は、待ちに入った印の呼び返し(`runner::WaitHook`)も受けます。検査専用の入口だけが使います。
- `crates/cli/src/commands/implement_agent/` に足した部品:
  - `runner.rs`: `run_timeout` の2つの道(`timeout` で起動する形と、Rust が期限を数える形)・`kill_tree`・道具の確かめ(`find_tool`)・137と143の読み替え(`normalize`)・起動の失敗の文。旧版のスクリプトに固有の文と行番号は `sites::RUN` から読みます。
  - `execute.rs`: ヘルプ照合・プローブ・本実行。語の境目の判定は `find_word` です。隣が ASCII でない字のときなどだけ、`grep` を起動します。
  - `output.rs`: `cat` の再現・ログの生出力の節(`log_block`)・プローブの出力の読み取り(`probe_read`・`disp_val`)・プロンプトの読み取り。
- `crates/platform/src/runner_process.rs` は、次の操作を安全な関数で公開します。この単位の `unsafe` は、このファイルの中だけにあります。

| 関数 | 中身 |
|---|---|
| `start(&Launch)` | ランナーの起動。旧版の fd 7・8・9 を閉じ、信号の扱いと止めを決めてから exec します。exec の失敗の番号は、パイプで親へ返します |
| `has_ended(pid)`・`collect(pid)` | 回収せずに終わりを見る関数と、回収する関数 |
| `pause(limit)`・`wait_readable(fd, limit)` | 信号でも戻る短い待ち |
| `start_nap(seconds)`・`start_copy(source, to, reader)` | 旧版の `sleep`・`cat` の代わりに、本体を fork した子(`Worker`) |
| `open_now(cwd, name)` | 入力を、FIFO でも待たずに開きます(Mac は今までどおり待ちます) |
| `copies_onto_itself(from, to)` | 入力と書き先が同じファイルかの確かめ(GNU `cat` 9.4 と同じ条件)。書き続けてディスクを埋めないために使います |
| `children(parent)`・`is_same(kin)` | 直接の子の一覧(Linux は `/proc`、Mac は `proc_listpids`)と、開始の時刻が変わっていないかの確かめ |
| `send(target, signal)` | 番号かグループへの信号の送信 |

- 待ちは50ミリ秒の区切りです。区切りごとに、受けた信号の印と子の終わりを見直します。印を見てから `waitpid` で眠る形は、直後の信号を見落とすので使いません。
- 本体の子は、KILL まで送り終えてから回収します。番号が別のプロセスに使い回された後に送らないためです。
- `--r4x1-stop <フォルダ>` を付けると、待ちの代わりの子を置くたびに、フォルダの `waits` へ `<秒数> <番号>` の行を足します。秒数が0の行は、`cat` などの代わりの子です。止め所の地点は6つ増えました([設計のR4X-3節](../docs/design.md#検査専用の印と止め所r4x-3))。
- 単体テストは、R4X-1 と同じ `cargo test --locked -p dev-workflow-cli --example implement_agent_contract -- --skip environment_guard:: --skip host_check::` で流れます(R4X-1〜R4X-3 と #583 の合計は Linux で192件。Mac の件数は、#583 と合わせた後は未確認。2026-12-28)。`runner_process.rs` の Linux の9件(Mac は8件)は `cargo test --locked` で流れます。
- 新しい外部の crate は足していません。

契約と当てた決定は [設計のR4X-3節](../docs/design.md#implement-agentのヘルプ照合から後r4x-3)にあります。
[比較の手順と件数](../docs/testing.md#r4x-3の比較)に従ってください。

## review-agentのランナーを起動する前まで(R4X-4)

#567で、`review-agent.sh` の1〜927行のうち、ランナーを起動しない部分(引数・上書きのコマンド・ログの置き場・記録の頭・プロンプトの組み立て・判定1〜3・`--dry-run` の終わり)を実装しました。未登録・未配布です。製品CLIの登録表・help・配布・既存の呼出元は変えていません。ランナーの起動から後は、次の R4X-5 の節にあります。

- 入口は `main_entry(argv, stop, wait, prompt_out)` です。`wait` は R4X-5 で足しました。検査専用の `review_agent_contract` だけが呼びます。
  - `stop` は止め所の呼び返し、`prompt_out` は組み立てたプロンプトを書くファイルです。どちらも `None` なら何もしません。
  - `--dry-run` を付けると、旧版の最後(終了値0)まで動きます。
  - 付けなければ、ランナーの起動へ進みます(R4X-5)。境界の印と終了値99は無くなりました。
- `crates/cli/src/commands/review_agent/` の部品:

| ファイル | 中身 |
|---|---|
| `mod.rs` | 入口・旧版の行との対応表(先頭)・子の環境・固定値(`SCRIPT_NAME`・`ARRAYS`・`LOG_PREFIX`) |
| `args.rs`・`usage.txt` | 引数・使い方(旧版の2〜71行)・値の検査 |
| `state.rs` | 既定表・上書きの決まり・コマンドの組み立て・文字コードで止まる所(443行。`--log-file` があるときの `dirname`・`basename` だけは先に動く) |
| `record.rs` | 記録の頭 |
| `prompt.rs`・`schema.txt` | プロンプトの組み立て・付与ブロック・長さの判定 |
| `judge.rs` | 判定1〜3・コマンドの表示 |
| `sites.rs` | 失敗の場所と、旧版の行番号の表 |
| `tests.rs` | 単体テスト |

- `implement_agent` の `childenv`・`launch`・`locale`・`log_place`・`paths`・`quoting`・`remove`・`shell`・`stdio`・`tools`・`wprint` を、`#[path]` で読み込んで使います。#582 でまとめた部品は、[一覧](#2つの側で共用する部品582)に書きます。使わない公開の関数の警告は、読み込みの宣言で止めています。
- `implement_agent/bash_text.rs` は、旧版の bash が使う文字コードの決め方と、字の区切りの規則です。`implement_agent/mod.rs` と `review_agent/mod.rs` の両方が読み込みます(#583 から)。
  - `BashText::from_env(&lookup)` で文字コードを決めます。動かさないときは `UnsupportedCodeset` を返します。
  - 呼ぶ側は `message()` を stderr へ出し、`STOP_EXIT`(20)で終わります。
  - 地域設定のデータが機械に合うかを確かめられないときは、`unverified_message(&[値, …])` に判定に使う値を渡します。`Some` なら、その文を出して止まります。空の一覧なら `None` です。
  - Mac の選び方は、`locale.rs` の `mac_ctype_name` だけで決めます。Mac では EUC-JP も動かしません。glibc の選び方(`choose`)は Linux だけで組み込みます。
  - `implement-agent` の側の直し(#583)も使います。
- `crates/platform/src/bash_locale.rs` は、Mac の libc の関数(`newlocale`・`mbrtowc_l`・`iswspace_l`・`iswprint_l`・`isspace_l`・`isprint_l`・`nl_langinfo_l`)を安全な関数で公開します。Mac だけで組み込みます。全部の種類が入っているかは、`crates/platform/src/implement_agent.rs` の `mac_all_installed` で確かめます。文字コードの名前は、同じファイルの `mac_codeset_of` で読みます(`en_US` のように名前が空のときは、`あ` を読んで UTF-8 かを決めます)。Mac の2機種(x86_64・arm64)の実機で、直した後の比較と単体が全部合格しました(2026-12-27)。
- `crates/cli/examples/review_agent_contract.rs` は検査専用入口です。隠しの引数は、先頭にあるときだけ受けます。
  - `--r4x1-stop <フォルダ>`: 止め所で合図を待ちます。`cat`・`cat-before`・`wc-before` は、R4X-5 で共用の `Point` に足しました(それまでは、入口の表で別の地点に読み替えていました)。
  - `--r4x4-prompt-out <ファイル>`: 853行の時点で、組み立てたプロンプトを書きます。
  - `--r4x4-bash-text`: 標準入力の値ごとに、字の扱いの結果を出します。ほかの引数と組にしません。
- Rust の単体テストは、`cargo test --locked -p dev-workflow-cli --example review_agent_contract -- --skip environment_guard:: --skip host_check::` で流れます(Linux で128件。2026-12-27)。
- 新しい外部の crate は足していません。

契約・止まる条件・認めた差は [設計のR4X-4節](../docs/design.md#review-agentのランナーを起動する前までr4x-4)にあります。
[比較の手順と件数](../docs/testing.md#r4x-4の比較)に従ってください。通常の`cargo test --locked`だけでは、exampleの単体検査と旧版比較は完了しません。

## review-agentの起動から後と出力の正規化(R4X-5)

#568で、`review-agent.sh` の456〜521行と858〜1198行(起動と止め方・一時フォルダ・ヘルプ照合・疎通プローブ・本実行・出力の正規化・結果)を実装しました。これで `review-agent.sh` の全部の行が動きます。未登録・未配布です。製品CLIの登録表・help・配布・既存の呼出元は変えていません。

- 入口は R4X-4 と同じ `review_agent_contract` です。`main_entry(argv, stop, wait, prompt_out)` の `wait` は、待ちに入った印の呼び返し(`runner::WaitHook`)で、検査専用の入口だけが使います。
- `crates/cli/src/commands/review_agent/` に足した部品:

| ファイル | 中身 |
|---|---|
| `execute.rs` | 一時フォルダ・ヘルプ照合・疎通プローブ・本実行・モデルと版の行 |
| `normalize/mod.rs` | 正規化の道の選び方・正規化で作るファイル(`Room`)・形の確かめ・結果 |
| `normalize/python.rs` | Python の道の計算。旧版の Python(本家 CPython 3.10.11)と同じ結果を作る |
| `normalize/trace.rs` | Python が捕まえない例外で終わるときの呼出履歴 |
| `normalize/jq.rs` | jq の道。`jq` の起動と、2つの `awk` の処理 |
| `variables.rs` | スクリプトの変数と、bash が子へ渡す環境を作り直す行(`LINENO`) |

- `judge::same_command` が、判定した引数の並びと起動する並びを、起動の直前に照らします。
- `implement_agent` の `common_run`・`output`・`runner` も、`#[path]` で読み込んで使います。
  - `common_run.rs` は、`cd` と戻り・ヘルプの語の照合・一時フォルダの名前の部品で、`implement-agent.sh` と `review-agent.sh` の Rust 版が使います。#582 で、一時フォルダを作る部品も足しました。
- `environment_guard` の2つのファイルを変えました。製品の `environment-guard` も使う部品です。配布物は変えていないので、次の配布から入ります。
  - `pyjson.rs`: `raw_decode` を足しました。フックの無い読み取り(`parse_object`)は、読んだ順に辞書へ直接入れます。
  - `pyvalue.rs` の `PyDict`: キーから位置を引く索引を、項目が8個を超えたときだけ作ります。探すときに鍵のコピーを作りません。
  - 結果は変わりません。旧版の Python・直す前の Rust・直した後の Rust を5,349件で比べて違いは0件、S2E の比較758件も合格しました(2026-12-29)。
- `crates/platform/src/review_agent.rs` は、次の操作を安全な関数で公開します。

| 関数 | 中身 |
|---|---|
| `look`・`identity` | リンクをたどらずに種類・リンクの数・番号を調べます |
| `open_to_write`・`open_to_read` | 握ったフォルダからの名前だけで開きます。普通のファイルで、名前が1つのときだけ渡します |
| `raise`・`reserve_saved`・`with_saved` | `jq` の起動の間だけ、7・8・9番に、ログ・元の標準エラー・元の標準出力を置きます |

- 止め所の地点は8つ増えました(`cat`・`cat-before`・`wc-before`・`normalize`・`jq`・`norm-written`・`verdict-cat`・`norm-cat`)。前の3つは R4X-4 で読み替えていた名前です。`<地点>-child` と書くと、その地点の後で最初に代わりの子を置いた所で止まります。
- 単体テストは、R4X-4 と同じ `cargo test --locked -p dev-workflow-cli --example review_agent_contract -- --skip environment_guard:: --skip host_check::` で流れます(Linux で151件。2026-12-28)。platform の6件は `cargo test --locked` で流れます。
- 新しい外部の crate は足していません。

契約・安全の性質・認めた差は [設計のR4X-5節](../docs/design.md#review-agentの起動から後と出力の正規化r4x-5)にあります。
[比較の手順と件数](../docs/testing.md#r4x-5の比較)に従ってください。

### 2つの側で共用する部品(#582)

`implement_agent` と `review_agent` で動きが同じ関数は、`crates/cli/src/commands/implement_agent/` の次のファイルだけに置きます。`review_agent/mod.rs` は、`#[path]` で読み込みます。

| ファイル | 主な関数と型 |
|---|---|
| `common_args.rs` | `usage`・`unknown_argument`・`missing_value`・`check_names`・`check_prompt`・`check_cwd`・`check_seconds`・`check_zero` |
| `common_start.rs` | `Moment`・`startup`・`trace_fd_warning`・`prepare_signals`・`exit_code`・`strerror`・`World::environment` |
| `common_state.rs` | `path_tool`・`comsub_value`・`launch_captured`・`pwd_comsub`・`real_dir`・`lex_norm`・`log_file`・`mkdir_parents`・`dry_run_timeout` |
| `common_record.rs` | `absolute_prompt`・`cd_error`・`log_note`・`record_line`・`head_date`・`quote_cmd`・`words_in_argv`・`dry_run` |
| `common_sites.rs` | `Site`・`Notice`・`RunLines`・`RUN` |
| `common_run.rs` | `enter`・`leave`・`grep`・`help_has`・`mktemp_needs_tool`・`mktemp_inside` |
| `common_tests.rs` | 単体テストの補助と、両側で同じ11個のテスト |
| `quoting.rs`・`wide.rs` | 文に出す名前の引用・bash が値を作り直すときの動き |

- 各側の `World` は、`note`・`is_array`・`path_text` を持ちます。共用の関数は、環境を作り直す節目を `World::note(Moment)` で知らせます。
- 各側の `state::log_segment` と `judge::shown_command` も、側ごとの違いを受け持ちます。
- 両側で同じ関数を足すときは、共用のファイルだけに置きます。

まとめなかった物と理由は、[設計の #582 の節](../docs/design.md#2つの側でまとめた部品と残した違い582)にあります。

### 種類の分からない入力の読み方(#599)

利用者が渡したパスは、FIFO(名前つきパイプ)のことがあります。macOSでは、FIFOを `read` の中で待つと、まれに止まります(#589)。

- 本体で読むときは、`crates/platform/src/implement_agent.rs` の `InputReader` を使います。1つの入力を、同じ `InputReader` で終わりまで読みます。`std::io::Read` も使えます。
- `cat` の代わりの子(`runner_process::start_copy`)は、FIFOなら `read` のたびに `select` で待ちます。
- `read_once` を直接使うのは、パイプか普通のファイルと分かっている所だけです。
- 番号が1,024以上の入力は `select` で扱えないので、今までどおり `read` で読みます。Macでは、この形のFIFOだけに、止まる危険が残ります。

旧版との差は[設計の #599 の節](../docs/design.md#fifo-の待ち方599)、テストの流し方は[テストの #599 の節](../docs/testing.md#fifo-の終わりの検査599)にあります。

## Issue本文の取得・更新・作成(R4J)

#498で、旧`issue-body.py`(GitHub CLI〈`gh`〉でIssue本文を取得・更新・作成する補助)の5コマンドと同じ結果を返す部品を実装しました。
製品CLIの登録表・help・配布・既存の呼出元は変えていません。未登録・未配布です。
製品の実行物(`dev-workflow`)には入りません。検査用の実行物だけが`#[path]`で読み込みます。

### 入口(R4J)

- `crates/cli/src/commands/issue_body::run(args: &[OsString]) -> ExitCode`が入口です。
  - `python3 issue-body.py <引数…>`で旧版を起動したときと同じ動作をして、終了値を返します。`args`にプログラム名は含めません。
  - gh は60秒、`ssh -G`は10秒で時間切れにします(`Limits::PRODUCT`)。git は上限なしで待ちます。
  - SIGINTで中断したときは、既定の動作に戻して自分へSIGINTを送ります。それでも終わらなければ130を返します。
  - mainの前の控え(R4Uの`capture_before_main`)が無いときは、何も書かずにpanicします(呼出元の誤り。文は`NOT_CAPTURED`)。
- `run_with_limits(args: &[OsString], limits: Limits) -> ExitCode`は、`run`と同じ動作で、gh と`ssh -G`の時間の上限だけを`limits`にします。
  - 検査の入口だけが使います。製品へつなぐときは`run`だけを使います。
- `Limits { gh: Duration, ssh: Duration }`は、gh と`ssh -G`の時間の上限です。
  - `Limits::PRODUCT`: 60秒と10秒です(旧版の`TIMEOUT = 60`と、旧`origin-repo.py`の`SSH_TIMEOUT = 10`)。
  - `Limits::from_test_value(value: &[u8]) -> Option<Limits>`: 環境変数`R4J_TEST_LIMITS`の値(`<gh の秒>,<ssh の秒>`)を読みます。
    - 各秒は`(0|[1-9][0-9]*)(\.[0-9]{1,3})?`に一致し、0より大きい数です。gh は60秒未満、ssh は10秒未満だけを受けます。
    - 形が違う・0・製品の既定より短くないときは`None`です。秒の変換は`Duration::try_from_secs_f64`で、失敗も`None`にします(panicしません)。
  - `TEST_LIMITS_ERROR`: 拒否したときに検査の入口が標準エラーへ出す1行です。
- 同じフォルダの部品は次のとおりです。

| モジュール | 受け持ち |
|---|---|
| `legacy` | 旧版の`main`(:471-515)と`run`(:450-462)。5コマンドの本処理を旧版の順で行う |
| `args` | 本家3.10.11の`argparse`のうち、旧版のparserで起きる分岐(サブコマンド・前方一致・`--opt=値`・`--`・`COLUMNS`の幅・`PYTHONOPTIMIZE`・usageとhelpの折り返し) |
| `coerce` | 旧Pythonの起動の時の`LC_CTYPE`の書き換え(PEP 538)と2つの警告。書き換えはplatformの`restore_taskmd::coerce_c_locale`を呼ぶ |
| `display`・`traceback` | 呼出履歴・`Exception ignored`・起動の失敗の診断の書き方と、旧版と本家3.10.11の段の表(`frames::ALL`。220行)。`raise … from`のつなぎも書く |
| `errors` | 旧版の例外(`PyError`)と、`main`の`except`のどれに当たるか(`Catch`)。型の名前は`__main__.IssueError`・`__main__.ExecutionError` |
| `values`・`pyjson` | 文字列(`splitlines`・`strip`・正規表現・NFKCの19字)・日時(`fromisoformat`)・Pythonの等価と、`json_object`(呼出しの場所ごとの入れ子の上限) |
| `files` | 本文の読み取り(`read_text`・旧`read_path`)、出力先の確かめ(`output_available`)と保存 |
| `snapshot` | 控えの値の確かめ(`actor_login`・`edit_time`・`snapshot()`・`read_snapshot`) |
| `checkbox` | `check-checkboxes`(フェンス〈コードの囲み〉の判定はR4Aの`fence_flags`の`Strict`) |
| `subprocess` | 旧`subprocess.run`の呼出しと、それが投げる例外の形(gh・git・`ssh -G`) |
| `gh` | 旧版の`gh()`と`permission`。gh に渡す環境(`GH_PROMPT_DISABLED=1`・`GH_PAGER=cat`を足す) |
| `origin` | 旧版の`resolve_repo`と、旧`origin-repo.py`の`judge`の手順 |
| `fetch` | 旧版の`fetch`(`issue view`・`api user`・`api graphql`のページ送り) |
| `url` | 本家3.10.11の`urllib.parse.urlsplit`と、作成したIssueのURLの確かめ |
| `r4a` | R4Aの残り(#471)の`r4a_rest_support/`の`json.rs`・`chars.rs`を読み込む子のモジュール |

- 次のファイルを`#[path]`で読み込みます。元のファイルは変えていません。
  - R4Uの`check_links/`の`pyio.rs`・`oserror.rs`・`startup.rs`・`path.rs`・`posix.rs`。
  - `resolve_task_dir/`の`bytes.rs`(surrogateescapeの符号位置とrepr)・`unicode.rs`(`str.isprintable`と10進の数字の表)。
- 本文ダイジェスト(本文から計算した短い値)とフェンスの判定は、`crate::commands::task_digest::normalize`を使います。検査の入口が`mod commands`の木を作ります(R4Aの残りの`candidate_keys`と同じ形)。
- 根の`mod.rs`は、ほかに`code_points`・`repr`・`printable`・`decimal`・`unicode_space`・`strerror`(Linuxはglibcの文の固定表〈R4Uの`oserror.rs`〉、MacはOSの文)を公開します。読み込んだR4Uの部品が`super::`で呼ぶためです。

### platform の部品(R4J)

`crates/platform/src/issue_body.rs`は、R4Jだけが使うOSの操作を、安全な関数で公開します。

- `run(command: &Command<'_>, interrupted: &mut dyn FnMut() -> bool) -> Result<Completed, RunError>`: 旧`subprocess.run(args, env=…, input=…, stdout=PIPE, stderr=PIPE, timeout=…)`と同じ子の起動と待ちです。
  - `Command { args, env, input, timeout }`: `args`の先頭が実行するプログラムの名前で、子の`argv[0]`にもなります。`input`が`None`なら標準入力は`/dev/null`(`O_RDWR`)、`timeout`が`None`なら上限なしです。
  - `Environment::Mapping(&PythonEnviron)`は gh に渡す`os.environ`の辞書、`Environment::Inherit(&[Vec<u8>])`は git と ssh に渡す生の環境の項目の列です(名前を確かめず、そのまま`execve`に渡します)。
  - `interrupted`は、旧Pythonの「信号を受けた印」を読む関数です。R4J は`platform::check_links::take_interrupt`をつなぎます(印はR4Uの1つだけにそろえます)。
  - 本体は、R4Gの`r4g::process::subprocess_run`の1つだけです。ここには薄い包みを置きます(#615で、コピーをなくしました)。起動の間のSIGINTは見ません(`StartInterrupt::Ignore`)。
  - 待ちはスレッドを使わず`poll`で行います。fork の後の子では、確保もpanicもせず、async-signal-safeなlibcの呼出しだけで`execve`か`_exit`へ進みます。
- `write_c_stderr(data: &[u8]) -> usize`: バッファなしのCの標準エラー(`fprintf`・`fputs`)と同じ書き方で、fd 2へ書きます。旧Pythonが地域設定の警告を書く形です。
  - Linuxは、glibcの標準入出力と同じく、libcの`write`を通らない`rustix`で書きます(共有ライブラリの差し込みを通りません)。
  - Macは、libSystemの中の`__write_nocancel`で書きます(PR #564の直しの後の形)。
    - 分かった事実: PR #564のMac x86_64・arm64のCI(Native 46346532648)で、旧版のCの標準エラー(地域設定の書き換えの警告の`fprintf`・`fputs`)は、`write`の差し替え(`DYLD_INSERT_LIBRARIES`)を通りませんでした。
    - 推測: その書き込みは`__write_nocancel`を通ります。Rustも、Macでは`__write_nocancel`で書きます。
    - 未確認: Rustの新しい形(`#[cfg(target_os = "macos")]`の枝が`__write_nocancel`を宣言して呼ぶ形)がMacでリンクでき、旧版と合うかは、次のPRのCIで確かめます。手元にMacのSDKが無く、作業機ではリンクを確かめていません。
- `Errno`(`i32`)と、R4Gの公開の型(`Completed`・`ExecFailure`・`ExecStage`・`PythonEnviron`・`RunError`・`SpawnError`・`Status`・`TimeoutStage`・`ValueError`・`environ_entries`・`python_executable_list`)をそのまま公開し直します。
- 公開する`unsafe`関数はありません。`unsafe`はこのファイルの中だけに置きます。

### 検査用の実行物(R4J)

- `crates/cli/tests/issue_body.rs`(`harness = false`)は、引数で動きを変えます。
  - mainの前に、R4Uの`capture_before_main`を呼ぶ`static`を置きます(R4Uの`tests/check_links.rs`と同じ形。R4Uの節の「main の前に呼ぶ static」)。
  - `--issue-body-fixture <引数…>`: 実際の標準入出力で、検査対象として`run`を呼びます。
    - 環境に`R4J_TEST_LIMITS`があるときだけ、`Limits::from_test_value`で読んだ値で`run_with_limits`を呼びます。
    - 値の形が違えば、`run`を呼ばずに、標準出力なし・終了2・標準エラーに`TEST_LIMITS_ERROR`の1行で止まります。
  - `--issue-body-frames`: 呼出履歴の段の表(`frames::ALL`)をJSONで出します。比較器が、旧版3本と本家3.10.11の標準ライブラリの行と照らします。
  - `--r4j-compare`(`cargo test --locked -p dev-workflow-cli --test issue_body -- --r4j-compare`): `native/ci/check_r4j.py --fixture <自分>`と`native/ci/test_r4j.py`を、PATHの`python3`で同時に起動します。どちらかの失敗・未実行・時間切れ(全体1200秒)でテストを落とします。旧版を動かすPythonは、環境変数`R4J_PYTHON`で比較器に渡します。
  - 引数なし(`--r4j-compare`を付けない`cargo test --locked`。CIのジョブ`quality`): 比較を流さず、`R4J の比較は流していない: `で始まる1行(流し方を添える)を出して終了0にします。この1行は、比較の合格に数えません。
  - ほかの引数は受け付けません。
- `crates/cli/tests/issue_body_units.rs`は、Pythonを使わない単体検査です。部品の表と折り返しと数の読み方を、旧版と本家3.10.11の実測の固定期待(`native/fixtures/r4j/values.json`)と比べます。流れる検査は46件です(fe8c216。このファイルの`#[test]`35件と、読み込んだ部品の単体検査11件。レビュアー2名が流して、46件の合格を確かめました)。
- `native/fixtures/r4j/values.json`は、本家3.10.11で作った表の固定期待(15項目)です。作り直すのは`python3 -B native/ci/check_r4j.py --write-values-fixture`(`R4J_PYTHON`が要る)です。比較器は、毎回作り直して、ファイルと同じことを確かめます。
- 製品の`commands/mod.rs`には、登録していません。

契約と当てた決定は [設計のR4J節](../docs/design.md#issue本文の取得更新作成r4j)にあります。
[比較の手順と件数](../docs/testing.md#r4jの比較)に従ってください。`--r4j-compare`を付けない`cargo test --locked`だけでは、旧版との比較は完了しません。

## 実装の担当の選択の保存(R4K)

#588で、旧`implementer-choice.py`(選んだ実装の担当と、外部へ渡してよいという承認を、利用者の設定に保存する補助)の3コマンド`status`・`record`・`secret-set`と同じ結果を返す部品を実装しました。
未登録・未配布です。製品CLIの登録表・help・配布・既存の呼出元は変えていません。
検査入口(検査専用の実行物)だけが`#[path]`で読み込みます。

### 入口(R4K)

`crates/cli/src/commands/implementer_choice/`にあります。

- `run(args: &[OsString], hooks: &dyn Hooks) -> ExitCode`: 旧版を`python3 implementer-choice.py <引数…>`で起動したときと同じ動作をします。`args`にプログラム名は含めません。
  - 製品へつなぐときは、`hooks`に`hooks::NoHooks`を渡します。検査用の環境変数の名前は、このフォルダにはありません。
  - 最初に`SIGCHLD`(子の終了の知らせ)を既定の扱いへ戻します。戻せなければ終了20です。
  - mainの前の控え(R4Uの`capture_before_main`)が無いときは、何も書かずにpanicします(呼出元の誤り。文は`NOT_CAPTURED`)。
- `helper::run(args: &[OsString], scrub: &[&str]) -> ExitCode`: 機密のパスの型を集める子の入口です。旧版が起動する`secret-profiles.py --cwd <フォルダ>`の代わりです。
  - `--ref`の形は受けません。`scrub`は、環境のコピーから消す名前です。製品では空にします。
  - 終了値は、0(成功)・1(捕まえない例外)・2(使い方の誤り)・20(profileかgitの失敗)です。書き出しの失敗は120です。
- 正規表現を作る子の入口は、S3Dの`diff_snapshot::main_entry`です。呼ぶ前に`reset_child_signal() -> bool`で`SIGCHLD`を既定へ戻します。
- 子の`argv[0]`は、`helper::SECRET_PROFILES`(`secret-profiles.py`)と`secret_set::DIFF_SNAPSHOT`(`diff-snapshot.sh`)です。`main`の最初に、この2つに完全に一致するときだけ子の入口へ入る分かれ道が要ります。

| モジュール | 受け持ち |
|---|---|
| `args`・`help` | 本家3.10.11の`argparse`の分岐と、helpの折り返し |
| `choice` | `status`と`record`。判定の表`judge`と、承認の追加と上限`add_approval` |
| `store` | 置き場の検査・保存ファイルの読み取りと検査・書き出しの形・保存 |
| `files` | パスの解決・symlinkをたどらない読み取り・一時ファイルからの置き換え |
| `repo` | リポジトリの鍵・外部CLIの設定の値・承認の組の値 |
| `secret_set`・`helper` | `secret-set`の本体と`grep`の確かめ・型を集める子 |
| `part` | 子の起動・打ち切り・環境の掃除・Gitの安全用のオプション`SAFE_GIT` |
| `hooks` | 検査だけの差し込みの口 |
| `traceback` | 呼出履歴(失敗した所までの関数の並び)の段の表 |

主な型は次のとおりです。

- `Stop`: 本処理を止める物です(旧版の例外)。`Failure`(文と終了値)・`Unusable`・`Os`・`Io`・`Named`・`Interrupt`があります。
- `choice::Decision`: 判定です(`Verify`・`Internal`・`Ask`・`External`)。`External`を作るのは`judge`だけです。
- `store::Store`・`store::Data`・`store::Approval`: 置き場を読んだ結果・保存ファイルの中身・1つの承認です。`Store::read`は何も作りません。
- `repo::Repo`: リポジトリの鍵と設定の値です。`tuple_sha256`が承認の組の値を返します。機密ファイルの集合が`unknown`なら`None`です。
- `part::Plan`・`part::Outcome`・`part::OnTimeout`: 起動する子・終わり方・期限が来たときの止め方です。
  - `GroupThenDrain`は、新しいセッションで起動し、プロセスグループごと止めて、終わりまで読みます。
  - `DirectOnly`は、直接の子だけを止めます。型の子の中のgitだけが使います。
- `part::Unreaped`: まだ回収していない直接の子です。複製できません。`reap`が値を受け取って手放すので、回収した後に信号を送れません。

ほかの部品は、変えずに使います。

- `#[path]`で読み込む物: R4Nの`display`・`fault`・`locale`・`pyio`・`pyjson`・`text`、R4Uの`oserror`・`startup`、R4Rの`realpath`。検査入口は、S2Eの`environment_guard`(JSONと値)とS3Dの`diff_snapshot`も読み込みます。
- `platform`の物: R4Qの`r4q_process`(子の起動と回収)・`diagnostic_process`(読み書きの待ち)・`environment_guard`と`restore_taskmd`と`r4h`(ファイルの操作)・R4Cの`own_executable_path`など。R4Kのために`platform`へ足した物はありません。

### 検査入口(R4K)

`crates/cli/examples/implementer_choice_contract.rs`は、次の順で動きを決めます。

1. `argv[0]`が`secret-profiles.py`か`diff-snapshot.sh`に完全に一致すれば、子の入口へ入ります。
2. `DEV_WORKFLOW_R4K_TEST_HOOKS`があれば、その値を絶対パスとして、差し込みのJSONを読みます。
3. `implementer_choice::run`を呼びます。

JSONの鍵はどれも省けます。知らない鍵・違う形・読めないファイルは、終了97にします。

| 鍵 | 働き |
|---|---|
| `now` | `approved_at`に使うUTCの秒 |
| `euid_offset` | 実行者の番号に足す数 |
| `realpath` | `"abspath"`なら、symlinkを解かずに正規化だけする |
| `record` | 2つの子を起動する直前に、起動に使う指定(`part::Plan`の引数・環境・新しいセッションかどうか)を1行のJSONで足すファイル |
| `child_hooks` | 真なら、2つの子へ同じパスを`DEV_WORKFLOW_R4K_TEST_HOOKS_CHILD`で渡す |
| `stop`(`at`・`ready`・`go`) | その点で`ready`を作り、`go`ができるまで待つ。上限は60秒 |
| `fail`(`at`・`errno`) | その点の操作を行わずに失敗させる |

- 点の名前は、`hooks::Point::ALL`の14個です。`fail`が使えるのは、`mkdir`・`write`・`fsync-file`・`rename`・`fsync-dir`の5個です。
- 読んだ名前は、環境のコピーから消します。gitとgrepの環境を旧版と同じにするためです。
- `#![deny(unsafe_code)]`で、mainの前に`capture_before_main`を呼ぶ`static`の1項目だけを許します。
- 単体検査は、`cargo test --locked -p dev-workflow-cli --example implementer_choice_contract -- --skip environment_guard:: --skip diff_snapshot::`で流します。取り込んだS2EとS3Dのテストは、元のexampleで流します。

契約・認めた差・製品へつなぐときの注意は [設計のR4K節](../docs/design.md#実装の担当の選択の保存r4k)にあります。
Linuxでの比較には、bash 5.2.21(Ubuntu 24.04の版)が必要です。違う版では、全件の比較は不合格で終わります。
[比較の手順と件数](../docs/testing.md#r4kの比較)に従ってください。`cargo test --locked`だけでは、旧版との比較は完了しません。

## R4Q(品質の実行の子の監督)

#494で、旧版 `plugins/dev-workflow/skills/ship-task/scripts/check-process.py` と `loop-supervisor.py` と同じ結果を返す専用の部品を実装しました。
製品CLIの登録表・help・配布・既存の呼び出し元(`review-guard.py`・`loop.sh`)は変えていません。未登録・未配布です。
製品の実行物(`dev-workflow`)には入りません。検査用の実行物(`crates/cli/tests/r4q.rs`)だけが読み込みます。

### 入口

- `crates/cli/src/commands/loop_supervisor::run(args: &[OsString]) -> u8` が、`python3 loop-supervisor.py <引数…>` と同じ動作をして終了値を返します。`args` にプログラム名は含めません。
- `crates/cli/src/commands/check_process::run(args: &[OsString]) -> u8` が、`python3 check-process.py <引数…>`(監督の内部 CLI。anchor と linux worker)と同じ動作をして終了値を返します。
- `check_process::run_command::run_command(request: &RunRequest, stop: &StopSignals) -> Result<Vec<(PyValue, PyValue)>, RunError>` が、旧版の親の `run_command` と同じ結果を返します。
  - `RunRequest` は、argv・cwd・env(渡した順。渡さないこともできる)・timeout・directory・grace・method・keep・監督の起動の仕方(`Monitor`)・JSON の整数の桁の上限・呼出元のフレームの数と再帰の上限を持ちます。
  - timeout と grace は、Python の int と float を区別する値(`PyNumber`)で渡します。`--timeout` の字面を旧版の `str(timeout)` と同じにするためです。
  - 返す値は、順序付きの辞書を表す `PyValue` の並びです。鍵の順と型を旧版と同じにします。
  - 誤りは `RunError` の3つです。`Recovery`(回収を確かめられない)・`Interrupted`(停止の信号を受けた)・`Unwrapped`(旧版が包まずに外へ出す例外の型の名前と文)。
  - `StopSignals::enter()` が TERM・INT・HUP の最初の1つを記録する処理を置き、drop で前の処理へ戻します。
- 呼び出し側は、長く生きるスレッド(ふつうは main のスレッド)から `run_command` を呼びます。親の死の通知は、監督を起動したスレッドが終わると届くためです。

### 部品

| 場所 | 受け持ち |
|---|---|
| `crates/platform/src/r4q_process.rs` | OS の部品。subreaper と親の死の通知・pidfd(`libc::syscall`)・`waitpid`・プロセスグループへの信号・信号の処理の置き方と戻し方・子の起動(fork と exec の誤りを返すパイプ・信号の mask の受け継ぎ・PATH の候補へ順に試す・0〜2のほかの fd を閉じる) |
| `crates/cli/src/commands/r4q_python/` | Python の再現の純粋な部品。argparse・`int()`・`float()`・`json.dumps`・`json.loads(bytes)`・`OSError` などの文・`TimeoutExpired` の文・pathlib の整え方・呼出履歴の定型 |
| `crates/cli/src/commands/loop_supervisor/` | loop-supervisor の CLI と `supervise`。OS の操作と時計は trait(差し替えのための型の約束)で受け、製品は本物の実装を使う |
| `crates/cli/src/commands/check_process/` | check-process の監督と、親の `run_command` |

- `unsafe` は `platform/src/r4q_process.rs` の安全な関数の中だけに置きます。`cli` の R4Q の部品は `#![forbid(unsafe_code)]` です。
- 子の起動は std の `Command` を使いません。std は子の信号の mask を空にし、SIGCHLD を無視で受け継いだときの起動の失敗で panic するためです。
- 外部の crate・`rustix` の機能・依存の版は増やしていません。
- 回収した子の終わり方は、C0c の公開の型 `core::process::ChildStatus` で持ちます。C0c の `run_child` は、子の標準入出力が必ずパイプになるので使いません([設計](../docs/design.md#c0c-との関係))。

### 検査用の実行物

`crates/cli/tests/r4q.rs`(`harness = false`)は、引数で動きを変えます。

- `--r4q-loop-supervisor <旧版と同じ引数…>`: loop-supervisor として動きます。
- `--r4q-check-process <旧版と同じ引数…>`: check-process の監督として動きます。
- `--r4q-run-command <要求の JSON のパス>`: `run_command` を呼び、結果か誤りを JSON で出します。
- `--r4q-strerror <最大>`: errno 0〜最大の文を JSON で出します(比較器が0〜1024で、旧版の `os.strerror` と照らします)。
- `--r4q-compare`(`cargo test --locked -p dev-workflow-cli --test r4q -- --r4q-compare`): `native/ci/check_r4q.py --rust <自分>` と `native/ci/test_r4q.py` を起動します。どちらかの失敗・未実行・時間切れでテストを落とします。`PR_SET_CHILD_SUBREAPER` は設定しません。
- 引数が無いとき: 比較を流さず、`R4Q の比較は流していない: ` で始まる1行(流し方を添える)を出して終了0にします。比較の合格には数えません。
- ほかの引数は受け付けません。

単体テストは `crates/cli/tests/r4q_units.rs`(harness あり)です。固定期待(`native/fixtures/r4q/units.json`)と、OS の操作と時計を差し替えた比較(`native/fixtures/r4q/injected.json`)を照らします。

### 保証の範囲

- Linux は、監督が所有する子孫だけを回収します。同じ利用者の権限の完全な隔離ではありません。
- Linux 以外は、元のプロセスグループだけを回収します。子孫が setsid で群を抜けた場合は保証しません。
- Rust にしたことで、この範囲は広がっていません。旧版の不具合に当たる動き(SIGCHLD を無視で受け継いだ起動)も、旧版と同じにしています。

認めた旧版との差と、比較の前提の外は、全コマンドの決定の範囲だけです。時刻つきの一覧は [設計のR4Q節](../docs/design.md#全コマンド共通の決定の当て方r4q)にあります。
契約は [設計のR4Q節](../docs/design.md#r4q品質の実行の子の監督)にあります。
[比較の手順と件数](../docs/testing.md#r4qの比較)に従ってください。通常の`cargo test --locked`だけでは、旧版との比較は完了しません。

## 確認済みSHAの公開(R4N)

#546で、旧`publish-guard.py`(確かめたcommitのSHAだけを送り、PRを開く補助)と同じ結果を返す部品を実装しました。
未登録・未配布です。製品CLIの登録表・help・配布・既存の呼出元は変えていません。
検査入口(検査専用の実行物)だけが`#[path]`で読み込みます。

### 入口(R4N)

`crates/cli/src/commands/publish_guard/`にあります。

- `run(args: &[OsString]) -> ExitCode`: 旧版を`python3 publish-guard.py <引数…>`で起動したときと同じ動作をします。`args`にプログラム名は含めません。
  - 時間の上限は`Limits::PRODUCT`です。gitとghと確かめの子は30秒、`ssh -G`と設定の確認値のgitは10秒です。
  - 検査用の環境変数を読みません。
- `helper::run(helper, args)`: 確かめの子の入口です。確かめの子とは、originの判定か設定の確認値を求めるために、自分の実行物を起動した子のプロセスです。
  - `helper::Helper::from_argv0`が、`argv[0]`から役を決めます。`origin-repo.py`か`git-config-digest.py`に完全に一致するときだけ値を返します。
- 製品へつなぐときは、この2つの入口だけを使います。`main`の最初に`from_argv0`の分かれ道も要ります。
- 次は検査だけの口です。製品から呼びません。
  - `run_with_limits(args, limits)`: 時間の上限を受けます。`Limits::parse_test`が`R4N_TEST_LIMITS`の値を読みます。
  - `helper::run_with_test_limits`: 確かめの子へ短い上限を渡します。
  - `install_test_hooks`: 故障の規則と、環境のコピーから消す名前を渡します。

| モジュール | 受け持ち |
|---|---|
| `args`・`help` | 本家3.10.11の`argparse`の分岐と、helpの折り返し |
| `legacy`・`publish` | 旧版の`main`と、2つの経路・送信・送り先の確かめ・追跡設定 |
| `body`・`url`・`created` | PRの本文の読み込み・URLの読み取り・PRの作成と照合 |
| `helper`・`origin`・`digest` | 確かめの子の入口と、R4Bからコピーした2つの手順 |
| `child` | 旧版の`run`と`git`。子が投げる例外の形 |
| `locale`・`display`・`traceback` | 地域設定の書き換えと警告・例外の表示・呼出履歴の段の表 |
| `pyio`・`fault` | 出力の書き方と、検査で故障を起こす包み |
| `pyjson`・`text` | R4Aの残りのJSONと文字の部品の読み込みと、文字列の補助 |

- `pyio.rs`は、R4Uの同じ名前のファイルのコピーです。違うのは、書き込みを`fault::write`へ通す1か所だけです。R4Uの側を直したら、コピーも直します。ずれると単体検査が落ちます。
- R4Uの`oserror.rs`・`startup.rs`と、R4Bの`r4b_support/`と、R4Aの残りの部品は`#[path]`で読み込みます。元のファイルは変えていません。

### platform の部品(R4N)

`crates/platform/src/publish_guard.rs`は、R4Nだけが使うOSの操作を、安全な関数で公開します。

- `run(command, timeout, interrupted) -> Result<Completed, RunError>`: 旧`subprocess.run`と同じ子の起動と待ちです。
  - `ChildCommand { args, env, executable, input }`: `executable`があれば、そのパスだけを実行します。`args`の先頭は子の`argv[0]`です。`executable`が`None`なら、子の環境の`PATH`から探します。
  - `input`は標準入力へ渡す本文です。`None`なら`/dev/null`です。
  - `timeout`が`None`なら、上限なしで待ちます。
  - 本体は、R4Gの`r4g::process::subprocess_run`の1つだけです。ここには薄い包みを置きます(#615で、コピーをなくしました)。起動の間のSIGINTも見ます(`StartInterrupt::Watch`)。
- `open_body_root`・`open_body_directory`・`open_body_file`・`fstat_body`・`read_body`: 本文を、symlinkをたどらずに1段ずつ開いて読みます。
- `is_dir`・`stdout_terminal_columns`: フォルダかの確かめと、端末の幅です。幅が0なら0のまま返します。
- `append_newline_to_body`・`stop_self`: 検査入口の故障の規則だけが使います。
- 公開する`unsafe`関数はありません。

### 検査入口(R4N)

`crates/cli/examples/publish_guard_contract.rs`は、次の順で動きを決めます。

1. `argv[0]`が確かめの子の名前なら、確かめの子の入口へ入ります。
2. `R4N_CONTRACT_FRAMES`があれば、呼出履歴の段の表をJSONで出して終わります。
3. `R4N_TEST_LIMITS=<git>,<gh>,<ssh>,<設定の確認値のgit>`があれば、その秒を上限にします。製品の上限より短い正の数だけを受けます。
4. `R4N_FAULT`があれば、書き込み・読み込み・`fstat`の故障の規則にします。

3と4は、値の形が違えば、標準出力なし・標準エラーの1行・終了2で止まります。
単体検査は、`cargo test --locked -p dev-workflow-cli --example publish_guard_contract -- --skip diff_snapshot::`で流します。

契約と当てた決定は [設計のR4N節](../docs/design.md#確認済みshaの公開r4n)にあります。
[比較の手順と件数](../docs/testing.md#r4nの比較)に従ってください。`cargo test --locked`だけでは、旧版との比較は完了しません。

## loop-startupの起動先の解決(R4L)

#547で、旧`loop-startup.py`(Gitを起動せずに、`loop.sh`の起動先と状態の置き場を決めるスクリプト)と同じ結果を返す部品を実装しました。
製品CLIの登録表・help・配布・既存呼出元は変えていません。未登録・未配布です。

- 本体は`crates/cli/src/commands/loop_startup/`にあります。役割は次のとおりです。
  - `args`: 旧`argparse`(Python 3.10)相当の引数の解析・usage・help・端末の幅。引数は生バイトのまま持ちます。
  - `observe`: `Observation`。`/`から1段ずつ、リンクを辿らず待たずに開きます。刻みは512回、時間は5秒までです。
  - `resolve`: 起動先の解決(`resolve`)・保存ファイルの読取り(`read_binding`)・保存(`bind`)。
  - `runtime`: `main`の振り分け(`python_main`)と、終わりの順(`finish`)。
  - `system`・`pathops`: OSと時計の呼出し1回ずつの層と、`os.path`の再現・再帰の深さの数え方。
  - `error`・`jsonmap`・`sources`: 例外と呼出履歴・`json`の誤りとフレームの対応・呼出履歴に出すソースの行。`sources.rs`は`gen_sources.py`が作るので、手で直しません。
  - `stream`・`finalize`: 標準出力と標準エラーの溜め方(満杯のパイプの`EAGAIN`を含む)と、終了の処理の書き出し。
  - `early`・`marks`: `main`の前の警告と起動の失敗の診断・届いた`SIGINT`の印の持ち方。
  - `faults`: 検査専用の故障と差し替え(下)。
- 入口は2つです。
  - `loop_startup::main(args)`: 公開の入口。実時間の時計と、本物のファイルだけを使います。検査専用の環境変数を読みません。
  - `loop_startup::main_with_hooks(args, hooks)`: 検査専用の入口。exampleだけが使います。
- `crates/platform/src/loop_startup.rs`は、R4Lだけが使うOS操作を、安全な関数で公開します。
  - ファイル: `open_at`・`create_exclusive_at`・`fsync`・`try_lock_exclusive`・`unlock`・`close_keeping_eintr`。`close_keeping_eintr`は、`EINTR`を成功に直さずに返します。
  - 信号の処理(`signal`モジュール): `startup`・`take_pending`・`restore_default`・`exit_by_interrupt`。`take_pending`は、届いた`SIGINT`の印を、消しながら受け取ります。
  - 信号のマスク: `block_interrupt_in_this_thread`と`restore_signal_mask_in_this_thread`。本体のスレッドだけが`SIGINT`を受けるようにします。
  - 起動前の控え: `record_startup_sigpipe`と`startup_sigpipe`。受け継いだ`SIGPIPE`の扱いを、`main`より前に控えます。
  - 検査だけが使う物: `make_fifo`・`shift_call_counts`・`interrupt_is_blocked_in_this_thread`。
- `crates/cli/examples/loop_startup_contract.rs`は検査専用入口です。
  - R4Gの`r4g_support`と、S2Eの`environment_guard`の一部(JSON・値・文字列・パスなどの7ファイル)を、変えずに`#[path]`で取り込みます。
  - `#![deny(unsafe_code)]`で、起動前の登録の`static`の1項目だけを許します(Linuxは`.init_array`、Macは`__DATA,__mod_init_func`)。S2Eのマクロは使いません。
  - 登録は、このexampleだけにあります。製品の`main.rs`にあるのは、D2(#542)で入ったS2Eの控えだけです。製品へつなぐD4では、R4Lの部品が受け継いだ扱いを読める形が、製品にも要ります。
- 検査専用の差し込みは、環境変数で渡します。2つは一緒に使いません。
  - `DEV_WORKFLOW_R4L_TEST_HOOKS`: 台本の時計・故障・差し替えを書いたファイルのパス。形は`faults.rs`の`parse_hooks`にあります。
  - `DEV_WORKFLOW_R4L_TEST_PADDING`: `main:<数>`・`body:<数>`・`none:<数>`。動きを変えない系呼出しを先に行い、straceの注入の回数をずらします。
- 製品の`commands/mod.rs`には、登録していません。
- Rustの単体テストは、`cargo test --locked -p dev-workflow-cli --example loop_startup_contract -- --skip r4g_support:: --skip environment_guard::`です。`loop_startup`の88件が通りました。取り込んだ部品の単体テストは、R4GとS2Eのexampleの検査に残します。platformの`loop_startup`は9件です。
- Macの実機では、`r4l`の2機種で1088件が旧版と一致しました(2026-12-26)。376件はMacでは流しません。署名後の`r4l-universal`の2機種も、同じ1088件が一致しました(2026-12-26のNativeのrun 51907012373)。

認めた旧版との差と、比較の前提の外は、全コマンドの決定と、R4Lに限る決定の範囲だけです。一覧は [設計のR4L節](../docs/design.md#r4lに限る決定と残った差)にあります。
契約は [設計のR4L節](../docs/design.md#loop-startupの起動先の解決r4l)にあります。
[比較の手順と件数](../docs/testing.md#r4lの比較)に従ってください。通常の`cargo test --locked`だけでは、旧版との比較は完了しません。

## 許可の仲介の判定(R4P-1)

#601で、旧`loop-permission.py`(無人ループの許可の仲介)の判定のうち、`git`・`gh`・設定とスクリプトの比較の例外を除く部分の部品を実装しました。残りはR4P-2(#602)で移しました([次の節](#許可の仲介の判定の残りr4p-2))。
製品CLIの登録表・help・配布・既存呼出元は変えていません。未登録・未配布です。版と`CHANGELOG.md`も変えていません。

- 本体は`crates/cli/src/commands/loop_permission/`にあります。役割は次のとおりです。
  - `mod`: 判定1回(`judge`)・プロセスの入口(`run_process`)・差し込みの受け口(`Probe`。既定の`Plain`は何もしません)。
  - `input`: 環境変数の値の構造体(`Environ`。`from_process`と`new`で作ります)・許可リストを含む設定(`Settings`・`load_env`)・標準入力のJSON(`load_input`・`read_stdin`)。
  - `paths`: 判定の失敗の型(`Stop`・`Denied`・`Kind`)・パスの判定と溜めた拒否を持つ`Ctx`・保護パス(`is_protected`)。
  - `lex`: 字句の読み取り(`tokenize`)と、コマンドへの組み立て(`parse`)。文字ごとの引用の印を`Word`が持ちます。
  - `words`・`transfer`・`effect`・`scripts`: パスとして読む単語・代入・ファイル操作と、`sed`・`find`・`awk`。
  - `bash`: 許可リスト・先頭に付ける`cd`・コマンドごとの判定(`decide_bash`)。
  - `output`: 判定の結果(`Verdict`)・応答(`response`・`unfinished_response`)・記録(`record_line`・`append_record`)。
  - `chars`・`char_tables`: 文字の種類の判定と、`sed`の区切りの文字の判定に使う表。`char_tables.rs`は`native/ci/loop_permission_fixtures/gen_char_tables.py`が作るので、手で直しません。
  - `fold`: 比べに使う、文字の形のそろえ方です。
- 入口は2つです。
  - `judge(raw, environ, probe)`: 標準入力のバイト列と環境変数の値を受け取り、`Judged`(終了値・標準出力・標準エラー・書いた記録の行など)を返します。記録のファイルへは、この中で書きます。
  - `run_process(args, probe)`: 引数なしの判定と`--is-protected <パス>`を、プロセスの標準入出力で動かし、終了値を返します。
- Pythonの値・JSON・例外・出力の部品はS2E(`commands/environment_guard/`)、パスの解決と時刻の部品はR4H(`commands/host_check/`)のものを、変えずに使います。
- `crates/platform/src/loop_permission.rs`は、R4Pだけが使うOS操作です。公開するのは`open_append_at`の1つです。開いた親フォルダから、追記・新規作成・リンク拒否・待たない開き方・権限0600で、記録のファイルを開きます。`unsafe`は使いません。
- `crates/cli/examples/loop_permission_contract.rs`は検査専用の入口です。`#![forbid(unsafe_code)]`です。検査専用の差し込みは、この入口だけが環境変数から読みます。値を読めないときは終了97です。
  - `LOOP_PERMISSION_CONTRACT_NOW`: 記録の時刻(UNIX時刻の秒)。
  - `LOOP_PERMISSION_CONTRACT_PANIC`: わざと異常終了を起こす地点(`decide`・`record`・`is-protected`)。
  - `LOOP_PERMISSION_CONTRACT_BATCH=1`: 標準入力の1行1件のJSONを読み、1件ごとに1行のJSONを返します。形はファイルの冒頭にあります。
- 製品の`commands/mod.rs`には、登録していません。
- Rustの単体テストは、`cargo test --locked -p dev-workflow-cli --example loop_permission_contract -- --skip environment_guard:: --skip host_check:: --skip publish_guard::`です(R4P-2の分と合わせて39件)。取り込んだ部品の単体テストは、S2E・R4H・R4Nのexampleの検査に残します。platformの`loop_permission`は1件です。

契約と認めた差は [設計のR4P-1の節](../docs/design.md#許可の仲介の判定r4p-1)にあります。
[比較の手順と件数](../docs/testing.md#r4p-1の比較)に従ってください。通常の`cargo test --locked`だけでは、旧版との比較は完了しません。

## 許可の仲介の判定の残り(R4P-2)

#602で、旧`loop-permission.py`の`git`・`gh`・設定とスクリプトの比較の例外の判定を実装しました。未登録・未配布です。版と`CHANGELOG.md`も変えていません。

- 本体は`crates/cli/src/commands/loop_permission/`にあります。
  - `git`: `git`の判定(`check_git`)と、`git`の単語をパスとして読む検査(`check_git_words_as_paths`)。
  - `git_child`: 書き込みの対象の問い合わせ(`is_single_source`)・設定の問い合わせ(`configures_patch_folder`)・originの確かめ(`origin_is`)。
  - `gh`: `gh`の判定(`check_gh`)と、レビュー入力の確かめ(`review_input`)。
  - `environment`: 設定とスクリプトの比較の例外(`environment_command`)と、固定の本文(`LOADER`)。
  - `place`: `git`とスクリプトが動く場所の確かめ。
- `git`の子の起動・時間の上限・回収は、S2Eの`dev_workflow_platform::environment_guard`を使います。originの確かめの子は、R4Nの`dev_workflow_platform::publish_guard::run`と`commands/publish_guard/helper.rs`を使います。どちらも変えていません。
- originの確かめでは、自分の実行ファイルを`argv[0]` = `origin-repo.py`で起動します。そのため、入口の`main`は、最初に`argv[0]`を見て`publish_guard::helper::run`へ入る必要があります。exampleは、そうしています。
- `Probe::environ`は、判定に使う環境変数を差し替える受け口です。exampleは、検査専用の差し込みの変数を、子へ渡す環境から外すために使います。

契約は [設計のR4P-2の節](../docs/design.md#許可の仲介の判定の残りr4p-2)、比較は [比較の手順と件数](../docs/testing.md#r4p-2の比較)にあります。

## review-guardの土台とstart・take・seal(R4V-1)

#590で、旧`review-guard.py`(レビューした物・検査した物・commitする物が同じかを確かめるスクリプト)の土台と、`start`・`take`・`seal`と、8コマンド全部の引数の解析を実装しました。
製品CLIの登録表・help・配布・既存呼出元は変えていません。未登録・未配布です。
`verify`・`attest`・`finalize`・`pr-evidence`の本体は[R4V-2](#review-guardのverifyattestfinalizepr-evidencer4v-2)、`run-checks`の本体は[R4V-3](#review-guardのrun-checksr4v-3)で足しました。

- 本体は`crates/cli/src/commands/review_guard/`にあります。役割は次のとおりです。
  - `mod`: `main`の流れ・例外の文への変換・1回の実行の状態(`Guard`)・上限の値(`Limits`)。
  - `args`: 8コマンドの引数の表。
  - `precheck`・`child`: 事前検査(自分の実行物の子と、実行物の取り直し)と、`git`・`grep`の起動。
  - `files`・`paths`・`store`: 安全な読み書き・パスの検査・記録と字下げのJSONとbase64。
  - `collect`・`state`・`source`: 対象の集合・記録の比べと値の計算・本文の出どころと本文ダイジェスト。
  - `start`・`take`・`seal`・`check`: 3コマンドの本体と、記録と今の集合の比べ(`check_current`)。
  - `inject`: 決まった地点で変化を起こす差し込みの口。既定の`Plain`は何もしません。
  - `verify`・`attest`・`finalize`・`evidence`: R4V-2の4コマンドの本体。
  - `run_checks`・`mask`: R4V-3の`run-checks`の本体と、出力の値を伏せる処理。
- 起動の入口は`review_guard::run_process(arguments, hooks)`です。戻り値は終了コードです。
  - 引数を読む前に、時刻帯のファイルを読んで確かめます(R4V-2で足しました)。壊れていれば、どのコマンドも終了コード1で止まります。
  - `Hooks::default()`は、差し込みなしで、旧版の上限(1件64 MiB・15秒、事前検査120秒、`git`と`grep`は30秒)です。
  - `CHILD_NAME`(`diff-snapshot.sh`)は、事前検査の子の`argv[0]`です。使う側の`main`は、この名前に完全に一致するとき、最初にS3Dの入口へ入る必要があります。
  - 使う側の`main`は、監督の子の入口への分かれ道も要ります([R4V-3](#review-guardのrun-checksr4v-3))。
- R4V-2・R4V-3へ渡す関数の名前と値は、[設計の入口の表](../docs/design.md#r4v-2とr4v-3へ渡す入口)に固定しました。
- `crates/cli/src/commands/environment_guard/subcommand_args.rs`は、サブコマンドを持つ旧`argparse`(Python 3.10.11)の再現です。crateの中で使えます(`pub(crate)`)。S2E・R4H・R4V・R4Mが使います(#615で、3つの再現を1つにまとめました)。
  - 使う側は、`Table`(道具の名前・説明・コマンド)と、`Opt`(`store`・`append`・`store_true`・`required`・`choices`・`int`・`default`)の表を渡します。
  - 長い名前の省略・曖昧なときの誤り・`=`の形・`-h`・`--`・負の数の形の値・知らない引数の誤りも、旧版と同じに扱います。
- `crates/platform/src/review_guard.rs`は、事前検査の子の起動を、安全な関数で公開します。
  - `run(path, argv, timeout, interrupted)`: 渡されたパスだけを直接起動し、`Finished`(終了コード・標準出力・標準エラー)か`Failure`(`Spawn`・`Timeout`・`Interrupted`・`Os`)を返します。
  - 作業場所・標準入力・環境は受け継ぎ、3番以上の記述子は渡しません。子を回収した後は、その番号へ信号を送りません。
- `crates/platform/src/listing.rs`は、開いたフォルダの名前の一覧です(#615で、S2EとR4Vのコピーを1つにまとめました)。
  - `Listing::open(fd)`・`Listing::read()`: 一覧の「開く」と「読む」を分けた部品です。`.`と`..`は返しません。終わると、失敗しても読む位置を先頭へ戻します。
    - Linuxの`open`は中身を読みません。Macの`open`は、最初の一塊を読みます。
    - S2EとR4Kは、`environment_guard::scan_dir`から同じ部品を使います。まとめずに残した物は、[設計の表](../docs/design.md#まとめずに残した物615)にあります。
- `crates/cli/examples/review_guard_contract.rs`は検査専用の入口です。次の環境変数は、この入口だけが読みます。値の形が違えば、本体を動かさずに終了コード97で止まります。

| 環境変数 | 働き |
|---|---|
| `R4V_CONTRACT_AT`・`R4V_CONTRACT_LOG` | 決まった地点で変化を起こす指定と、その記録の置き場 |
| `R4V_CONTRACT_MAX_FILE_BYTES`・`R4V_CONTRACT_MAX_READ_SECONDS` | 1件の読み取りの上限(バイト・秒) |
| `R4V_CONTRACT_PRECHECK_TIMEOUT`・`R4V_CONTRACT_CHILD_TIMEOUT` | 事前検査と、`git`・`grep`の時間の上限(秒) |
| `R4V_CONTRACT_PRECHECK_STUB` | 事前検査の子が、S3Dの代わりに実行するファイルの絶対パス |
| `R4V_CONTRACT_NO_PASSWD=1` | 利用者の登録情報が無いことにする |
| `R4V_CONTRACT_TEMP_NAMES` | `run-checks`の一時フォルダの名前。8文字の名前のJSONの配列で、前から使う。使い切ったら終了コード97で止まる(R4V-3で足した) |
| `R4V_CONTRACT_ARGS=1` | 解析の結果をJSONの1行で出して終わる。R4V-2・R4V-3の後も残す |

- 製品の`commands/mod.rs`には、登録していません。
- Rustの単体テストは、R4V-1の時点で`review_guard_contract`の39件でした(2026-12-28)。取り込んだ部品のテストを外す`--skip`の並びは、[比較の手順](../docs/testing.md#r4v-1の比較)にあります。`platform`の`review_guard`は、R4V-1の時点で7件、今は8件です(R4V-3で1件足しました)。

認めた旧版との差は [設計のR4V-1の節](../docs/design.md#認めた差r4v-1)、契約は [同じ節の先頭](../docs/design.md#review-guardの土台とstarttakesealr4v-1)にあります。
[比較の手順と件数](../docs/testing.md#r4v-1の比較)に従ってください。通常の`cargo test --locked`だけでは、旧版との比較は完了しません。

## review-guardのverify・attest・finalize・pr-evidence(R4V-2)

#591で、旧`review-guard.py`の4コマンドの本体を実装しました。未登録・未配布です。
入口・部品・検査専用の環境変数は、[R4V-1の節](#review-guardの土台とstarttakesealr4v-1)と同じです。ここには、`review_guard/`に足した関数だけを書きます。

| 関数 | 受け取る値 → 返す値 |
|---|---|
| `check::check_current(guard, args, context)` | 引数と`Context` → 一致したか。`pre-stage`・`stage`・`commit`と遷移の全部を扱います |
| `check::new_task_path(saved, mode)` | 記録と遷移 → 遷移の後のタスクのパス。外部の本文では変わりません |
| `evidence::evidence(guard, args, context)` | 根拠のファイルを、`--expect-evidence-sha256`と照らして読む → 辞書。呼ぶたびに読み直します |
| `finalize::final_bytes(guard, saved, proof, mode)` | 記録・根拠・遷移(`complete`か`pending`) → 書き換えた後の本文の生バイト |
| `verify::verify`・`attest::attest`・`finalize::finalize`・`evidence::pr_evidence` | `(guard, args)` → 終了コード。4コマンドの本体です |

- 現地の日付と時刻帯の確かめは、R4Hの`host_check::localtime`(`probe_date`・`import_time`)を使います。変えていません。
- Rustの単体テストは、R4V-2の時点で`review_guard_contract`の63件でした(Linux・R4V-1の分を含む・2026-12-28)。

契約と認めた差は [設計のR4V-2の節](../docs/design.md#review-guardのverifyattestfinalizepr-evidencer4v-2)、比較の件数は [testing.md](../docs/testing.md#r4v-2の比較)にあります。

## review-guardのrun-checks(R4V-3)

#592で、旧`review-guard.py`の`run-checks`の本体と、出力の値を伏せる処理を実装しました。未登録・未配布です。
土台の部品と検査専用の環境変数は、[R4V-1の節](#review-guardの土台とstarttakesealr4v-1)と同じです。ここには、`review_guard/`に足した物だけを書きます。

| 名前 | 受け取る値 → 返す値 |
|---|---|
| `run_checks::run_checks(guard, executable, args)` | 1回の実行の状態・自分の実行ファイルの控え・引数 → 終了コード |
| `mask::mask_table(environ, copies)` | `GIT_`の変数を除く前の環境と、コピーのパス → 伏せる値の表(`Table`) |
| `mask::kept_part(tail, total, table)` | 出力の末尾・全体の長さ・表 → 伏せた後の残す中身と、その始まりの元の位置 |
| `CHECK_PROCESS_ARGUMENT` | 監督の子の印。値は`--review-guard-check-process`です |
| `check_process_arguments(arguments)` | 引数の全部 → 先頭が印に完全に一致するときだけ、残りの引数 |
| `check_process_child(arguments, run)` | 残りの引数と、R4Qの入口(`check_process::run`) → 終了コード。入る前に時刻帯を確かめます |
| `inject::Inject::temp_name()` | → 次の一時フォルダの名前の8文字。既定の`None`では、乱数で作ります |

- 使う側の`main`は、`run_process`より前に`check_process_arguments`を呼び、値が返れば`check_process_child`へ入る必要があります。
- 使う側は、`main`より前に`capture_before_main`を呼ぶ`static`も置きます。監督の子の入口が、標準の入出力の最初の状態を読むためです。`review_guard_contract.rs`の末尾に例があります。
- 品質コマンドの起動と回収は、[R4Qの部品](../docs/design.md#r4q品質の実行の子の監督)を使います。変えていません。
- Rustの単体テストは、`review_guard_contract`の82件です(Linux・R4V-1とR4V-2の分を含む・2026-12-28)。

契約と認めた差は [設計のR4V-3の節](../docs/design.md#review-guardのrun-checksr4v-3)、比較の件数は [testing.md](../docs/testing.md#r4v-3の比較)にあります。

## integrate-guardの土台とcheck・exclude・worktree(R4M-1)

#605で、旧`integrate-guard.py`(取り込み先をmergeした結果を確かめるスクリプト)の土台と、`check`・`exclude`・`worktree`と、6コマンド全部の引数の解析を実装しました。
旧`secret-profiles.py`の`--cwd`・`--ref`の処理も、独立した部品として実装しました。
製品CLIの登録表・help・配布・版・`CHANGELOG.md`・既存呼出元は変えていません。未登録・未配布です。
`merge`・`stage-resolved`・`commit`の本体は、[R4M-2](#integrate-guardのmergestage-resolvedcommitr4m-2)で足しました。

- `crates/cli/src/commands/integrate_guard/`の役割は次のとおりです。
  - `mod`: `main`の流れ・出力・1回の実行の状態(`Guard`)・上限の値(`Limits`)・失敗の型(`Stop`・`Failure`)。
  - `args`: 6コマンドの引数の表。解析の本体は`environment_guard/subcommand_args.rs`です。
  - `child`: `git`・`grep`・自分の実行物の子の起動と、実行物の取り直し。
  - `readers`・`secrets`・`files`: `git`の出力の読み取りと取り込みの照合・除外の列・作業ツリーとJSONの読み取り。
  - `sha1`: gitの番号と合わせるための計算。セキュリティの用途には使いません。
  - `check`・`exclude`・`worktree`: 3コマンドの本体。
  - `inject`: 決まった地点で変化を起こす差し込みの口。既定の`Plain`は何もしません。
- 起動の入口は`integrate_guard::run_process(arguments, hooks)`です。戻り値は終了コードです。
- `crates/cli/src/commands/secret_profiles/`は、機密のパスの一覧を作る部品です。`integrate_guard`を参照しません。和集合の本体は、`core`の`s3d_profile::union`です(#615)。
  - 入口は`secret_profiles::run_process(arguments, hooks)`です。入出力は旧`secret-profiles.py --cwd <フォルダ> [--ref <SHA>]…`と同じです。
  - `process`は、旧Pythonの起動・標準の出力・子の起動・終わり方の部品です。`integrate_guard`も使います。
- 使う側の`main`は、`argv[0]`が`diff-snapshot.sh`(`child::DIFF_SNAPSHOT`)に完全に一致するときはS3Dの入口へ、`secret-profiles.py`(`secret_profiles::NAME`)に完全に一致するときは`secret_profiles`へ、最初に入る必要があります。
- `crates/platform/src/integrate_guard.rs`は、フォルダを開く`open_directory(path)`だけを公開します。
- `crates/cli/examples/integrate_guard_contract.rs`は検査専用の入口です。次の環境変数は、この入口だけが読みます。値の形が違えば、本体を動かさずに終了コード97で止まります。

| 環境変数 | 働き |
|---|---|
| `R4M_CONTRACT_INJECT`・`R4M_CONTRACT_LOG` | 決まった地点で変化を起こす指定のファイルと、その記録の置き場 |
| `R4M_CONTRACT_OPENED` | 作業ツリーから開くファイルと、読むリンクの名前を書き足すファイル |
| `R4M_CONTRACT_FILE_LIMIT`・`R4M_CONTRACT_JSON_LIMIT` | 大きさの上限(バイト) |
| `R4M_CONTRACT_GIT_TIMEOUT`・`_PRECHECK_TIMEOUT`・`_TOOL_TIMEOUT`・`_GREP_TIMEOUT`・`_SECRET_GIT_TIMEOUT` | 時間の上限(秒。後の4つも`R4M_CONTRACT`で始まります) |
| `R4M_CONTRACT_PRECHECK_STUB`・`_ERE_STUB`・`_SECRET_STUB` | 子が、部品の代わりに実行するファイルの絶対パス(後の2つも`R4M_CONTRACT`で始まります) |
| `R4M_CONTRACT_ARGS=1` | 解析の結果をJSONの1行で出して終わる |

- YAMLの読み取りは、S3Dの`core/src/s3d_profile/`を使います。深さの数え方を5か所(`legacy_scanner.rs`の1ファイルだけ)直したので、S3D(#605の時点では未配布)の動きも境目の1段で変わります。`loop-state`の動きは変わりません([直し](../docs/design.md#yamlの深い入れ子の1段の差の直し605))。
- Rustの単体テストは、R4M-1の時点で`integrate_guard_contract`の63件です(Linux・2026-12-29)。

契約・認めた差・R4M-2へ渡す入口は [設計のR4M-1の節](../docs/design.md#integrate-guardの土台とcheckexcludeworktreer4m-1)、流し方と件数は [testing.md](../docs/testing.md#r4m-1の比較)にあります。
通常の`cargo test --locked`だけでは、旧版との比較は完了しません。

## integrate-guardのmerge・stage-resolved・commit(R4M-2)

#606で、旧`integrate-guard.py`の残りの3コマンドを実装しました。6コマンドが、検査専用の入口で全部動きます。
製品CLIの登録表・help・配布・版・`CHANGELOG.md`・既存呼出元は変えていません。未登録・未配布です。

- `crates/cli/src/commands/integrate_guard/`に足したファイルの役割は次のとおりです。
  - `merge`: `merge`の本体。中断(`git merge --abort`)の範囲を、1つの関数に閉じています。
  - `resolve`: `stage-resolved`と`commit`の本体・結果のファイルの照合・commitの作成。commitの作成は`merge`も使います。
  - `state`: 作業ツリーの状態・機密の照合・衝突の印。
  - `index`: indexの項目の読み取りと、要約の計算。
  - `origin`: originの確かめ。自分の実行物を子にします。
- `mod`は、振り分けに3コマンドを足し、境界の印(終了コード99)を消しました。`readers`の`rev_parse`は、文字列とバイト列の両方を受けます。
- 使う側の`main`は、`argv[0]`が`origin-repo.py`(`child::ORIGIN_REPO`)に完全に一致するとき、R4Nの`publish_guard`のoriginの入口へ、最初に入る必要があります。
- 検査専用の入口`integrate_guard_contract`に、次の環境変数を足しました。

| 環境変数 | 働き |
|---|---|
| `R4M_CONTRACT_NET_TIMEOUT` | fetch・merge・中断・commitの時間の上限(秒)。`INTEGRATE_GUARD_NET_TIMEOUT`より先に効きます |
| `R4M_CONTRACT_ORIGIN_STUB` | originの子が、部品の代わりに実行するファイルの絶対パス |

- Rustの単体テストは、R4M-1の分と合わせて81件です(Linux・2026-12-29)。

契約と認めた差は [設計のR4M-2の節](../docs/design.md#integrate-guardのmergestage-resolvedcommitr4m-2)、流し方と件数は [testing.md](../docs/testing.md#r4m-2の比較)にあります。

## ソース入力の SHA256

Task 2.2 の Python の計算も、次のバイト列をそのまま使います。
実装は `crates/core/source_input.rs` です。実行ファイルからは呼びません。

1. `CARGO_MANIFEST_DIR` から `git rev-parse --show-toplevel` でリポジトリ直下を求めます。
2. その直下で `git ls-files -s -z -- native` を実行します。`-z` はパスの区切りを NUL にします。
3. stage が `0` の項目だけを認めます。Git のモードと相対パスを取り出します。
4. 相対パスは `native/` を含むリポジトリ直下からのパスです。UTF-8 のバイト列の昇順で並べます。
5. 本文は作業ツリーから読みます。index(ステージした内容の置き場)の本文とオブジェクト名はハッシュに入れません。
6. 以下の順で連結したバイト列の SHA256 を取り、小文字の16進数64桁にします。

```text
ASCII("dev-workflow-source-input-v1") || 0x00 || U64BE(ファイル数)
各ファイルをパス順に:
    U64BE(パスのバイト数) || UTF8(相対パス)
    U64BE(モードのバイト数) || ASCII(Git のモード)
    U64BE(本文のバイト数) || 本文
```

`U64BE(n)` は符号なし64ビット整数を8バイトのビッグエンディアン(上位のバイトから先に並べる方式)で表した値です。
`||` はバイト列の連結です。追加の改行や区切りはありません。モードは6文字なので長さは常に6です。
空の本文も長さ0を入れます。本文の改行や文字コードは変えません。

照合用の例は1ファイルだけの `native/a`・モード `100644`・本文 `b"hello\0\n"` です。
期待値は `64c7696a322f08896afd9e2f6e7d824dc1c780f16282b89d40fdacfbd79c3f06` です。

- モード `100644`・`100755` は通常ファイルの本文を読みます。
- モード `120000` はリンク先の名前のバイト列を読みます。リンク先の本文は読みません。
- Linux と macOS のパスを対象にします。パスが UTF-8 でない場合と制御文字を含む場合は拒否します。
- 重複パス、空要素、`.`・`..`、競合中の項目、上記以外のモードは拒否します。
- 親フォルダがリンクの場合と、Git のモードと実体の種類が違う場合も拒否します。
- git の不在、コマンドの失敗、空の一覧、本文の読み取り失敗ではビルドを止めます。
- 追跡していないファイルと `native/` の外のファイルは含めません。生成物は追跡しないでください。
- commit の SHA・時刻・CI の実行番号は含めません。ビルド情報の定数にも置きません。

Git の全呼び出しに `base-commit.md` の安全用のオプションを同じ順で付けます。
`GIT_NO_LAZY_FETCH=1` と `GIT_TERMINAL_PROMPT=0` も付けます。
`build.rs` は追跡ファイル全部と `git rev-parse --git-path index` が示すパスを `cargo:rerun-if-changed` に渡します。
相対パスはすべて同じリポジトリ直下を基準に解決します。

## ビルドと検証

Rust は `rust-toolchain.toml` で `1.99.1` に固定しています。
`Cargo.lock` は共有します。直接依存は `sha2`・`serde`・`serde_json`・C0bの `rustix`・R4Rの `libc 0.2.191`(`platform` だけ。R4Gも同じ宣言を使い、版も機能も変えません)と、R4Sのローカル部品 `workflow-yaml-parser 0.1.0`です。
`rustix` は `=1.1.6` に固定し、`platform` だけで使います。機能は、workspace の `fs`・C0cの `event`・task-digestの`termios`と既定の `std` に、`platform` の `process`・`rand`・`stdio`(S3D #472 で足しました)と `try_close`(R4D-1 #481 で足しました)を加えたものです。`process` は子の起動には使わず、自分のプロセスの値の関数(`getcwd`・`geteuid`・`getrlimit`・`fchdir`)だけを使います。子の起動・KILL・回収は `std::process` です。`rustix` のネットワーク機能は有効にしません。
R4Rも子を `std::process::Command` で起動します。ただし、子だけの `RLIMIT_FSIZE`・余分な fd を継がせない印・子の信号の既定と mask・旧版と同じ `execv` は、exec の前に子の中で動く処理が要ります。そのため `platform` の `restore_taskmd` だけが `pre_exec` と `libc` を使います。最初の信号を記録する処理と mask、Mac の地域設定の判定、環境の `LC_CTYPE` の書き換えも、同じファイルの `unsafe` に置きます。`rustix` の採用の根拠と、R4Rが `libc` と `unsafe` を使う理由は、[設計の記録](../docs/design.md#c0b-で採用した-os-呼出しの部品)にあります。
R4D-1(#481)は、閉じる失敗を返すために `platform` で `try_close` 機能も有効にしました。R4D-1 が足した自作の `unsafe` は、`platform/src/fs.rs` の `close_owned` の 1 か所です。理由は [設計のR4D-1節](../docs/design.md#診断の-reftable-の読み取りr4d-1) にあります。
R4D-2(#484)の `platform/src/diagnostic.rs` は、`platform` で既に有効な rustix の `process` 機能の `getcwd`・`geteuid` と、`fs` の一覧の読み取り(Linux は `RawDir`、Mac は `Dir`)を使います。新しい機能も自作の `unsafe` も足していません(閉じる失敗は R4D-1 の `close_owned` を使います)。理由は [設計のR4D-2節](../docs/design.md#診断の-json-と上限付きの読み取りr4d-2) にあります。
R4Gも `platform` の `libc` を使います。R4G が足した自作の `unsafe` は、`platform` の `r4g` の3つのファイル(`startup.rs`・`fs.rs`・`process.rs`)だけに置き、`restore_taskmd` には足しません。理由と範囲は [設計のR4G節](../docs/design.md#保護記録の探索reviewsの配置内蔵のgit読取りr4g)にあります。
S3I-Aが起動するのは、本文の復元の GNU `cp` だけです(R4R の部品が起動します)。S3I-Bが起動するのは、gitと退避の `cp -a` だけです(`platform` の `implement_guard` の `fork` と `execve` で起動します。`rustix` の機能と依存の版は増やしていません)。`platform` の `implement_guard` が、検査専用入口の OS の呼び出しに `libc` と `unsafe` を使います(並びの例は上の S3I-A の節)。Macの `strerror_text` は `restore_taskmd` に足しました。`rm -rf` の走査は `rustix` の `openat`・`Dir`・`statat`・`unlinkat` を使い、`unsafe` を増やしていません。
R4Jも `platform` の `libc` を使います。R4J が足した自作の `unsafe` は、`platform/src/issue_body.rs` の1ファイルだけに置きます(標準入出力への書き込み。子の起動と待ちは、#615 から `r4g/process.rs` の本体を呼びます)。例外は、検査用の実行物 `crates/cli/tests/issue_body.rs` の、main の前に呼ぶ static の `#[unsafe(link_section)]` です(R4U と同じ形。Linux 用と Mac 用の2つの定義があり、組み込まれるのはどちらか1つ。`#[allow(unsafe_code)]` はこの static だけに付けます)。公開する `unsafe` 関数は足していません。範囲は [設計のR4J節](../docs/design.md#issue本文の取得更新作成r4j)にあります。
R4Nも `platform` の `libc` を使います。R4N が足した自作の `unsafe` は、`platform/src/publish_guard.rs` の1ファイルに置きます(子の起動と待ちは、#615 から `r4g/process.rs` の本体を呼びます)。例外は、検査用の実行物 `crates/cli/examples/publish_guard_contract.rs` の、main の前に呼ぶ static の属性です(R4J と同じ形)。公開する `unsafe` 関数は足していません。
YAML部品は `saphyr-parser 0.1.2`の局所修正版です。`arraydeque =0.5.1`・`thiserror =2.0.21`を固定し、ライセンス原文を保持します。[出典と更新手順](crates/yaml-parser/UPSTREAM.md)に従い、自動で上流の新版へ替えないでください。
共有の `Cargo.toml`・`Cargo.lock`・CLI入口と登録表・coreの公開する型とテストは、タスクごとに変更担当を1名へ固定してください。

次のコマンドは `native/` で実行します。
新しいソースは先に Git の追跡へ加える必要があります。空の一覧ではビルドしません。

```sh
export CARGO_TARGET_DIR="$(mktemp -d)"
cargo fmt --check
cargo clippy --all-targets --locked -- -D warnings
cargo test --locked
cargo build --release --locked --target x86_64-unknown-linux-musl
```

`cargo test --locked` は、C0bの実ファイル比較、C0cの実子比較、R4Sとtask-digestの固定期待・旧Python・Rustの比較も実行します。`python3`がPython 3.10系であり、root以外の利用者であることが必須です。
Cコンパイラ `cc` も必須です。`platform` の単体検査が、小さなCのプログラムを組むためです(例: R4Nの記録係 `native/ci/r4n_state_probe.c`)。
事前にリポジトリ直下で、同じPythonを使い `python3 -m pip install -r requirements-dev.txt` を実行してください。R4SはUnicode 13.0.0とPyYAML 6.0.3を要求します。
専用比較を省略して合格にはしません。Mac実機と最低OSでのC0b/C0c/R4Sの動作は未確認です。R4SのLinux実装検証と、未実行のPR用必須CIは [検査記録](../docs/testing.md#loop-state用の純粋部品の検査r4s)で区別しています。
R4Uの比較は、`--r4u-compare` を付けない `cargo test --locked` では流れません(`check_links` のテストは `R4U の比較は流していない: ` で始まる1行を出して終了0)。流すときは `R4U_PYTHON` に本家(CPythonの公式の版)と同じ中身の Python 3.10.11 を渡し、Cコンパイラ `cc` を用意して、`cargo test --locked -p dev-workflow-cli --test check_links -- --r4u-compare` を流してください。渡さずに作業機の Ubuntu の 3.10.12 で流すと失敗します。CIでは必須ジョブ `r4u` が流します。[手順](../docs/testing.md#check_links-の比較r4u)を参照してください。
R4Jの比較は、`--r4j-compare` を付けない `cargo test --locked` では流れません(`issue_body` のテストは `R4J の比較は流していない: ` で始まる1行を出して終了0)。流すときは `R4J_PYTHON` に本家と同じ中身の Python 3.10.11 を渡し(必須。PATHの`python3`では代えません)、Cコンパイラ `cc` を用意して、`cargo test --locked -p dev-workflow-cli --test issue_body -- --r4j-compare` を流してください。CIでは必須ジョブ `r4j` が流します。[手順](../docs/testing.md#r4jの比較)を参照してください。

release の設定は `codegen-units=1`・`opt-level="s"`(大きさ優先。D3〈#626〉まで`3`)・`lto="fat"`・`strip="symbols"`・`debug=0`・`incremental=false` です。
panic の設定は既定のままです。Linux のリンカーは Rust の musl 向けの既定を使います。
`.cargo/config.toml` と `.cargo/rustc-wrapper.sh` がソース・依存・出力先の絶対パスを固定名へ置き換えます。
wrapper は bash 3.2 以上で動きます。Cargo が渡す `CARGO_BIN_EXE_dev-workflow` もコンパイラへ引き継ぎます。
CI(変更ごとの自動検査)から `RUSTFLAGS` や最適化設定を渡す必要はありません。
外部の設定や環境変数でビルドの設定を上書きしないでください。
再現性の比較は同じ道具と設定を使い、別々の空の `CARGO_TARGET_DIR` で作った最終実行ファイルに `cmp` を使います。

テストでは、一時リポジトリの `native/` の外のファイルを変更し、計算値が不変であることを確認します。
追跡した本文・パス・Git のモードの変更では計算値が変わることも確認します。
