# ビルドと CI の入口

このフォルダは Rust のビルドと検査を受け持ちます。段階 1a(#448)からタスク保存先の旧版との比較も行います。
配るプラグインは変更しません。最後に作る `native-dist.tar` は入口を含まない 5 ファイルです。

## コマンド

リポジトリ直下から実行します。CIの補助はPython 3.10以上と標準ライブラリを使います。R4Sの比較には`requirements-dev.txt`の開発依存も必要です。
旧版との比較を含む `build`・`quality`・`build-probe`・`reproduce`・`verify-universal` は、Python 3.10 系と root 以外の通常利用者での実行が必要です。
`r4d1` も、Python 3.10 系と root 以外の通常利用者での実行が必要です。
`r4d1` には、reftable(Git が参照を表の形のファイルに保存する形式)を作れる git 2.45 以上も必要です。欠ければ失敗にします。
`r4d3` も、Python 3.10 系(整数の桁の上限 4300)と root 以外の通常利用者での実行が必要です。Linux では、本物の `take` のための bash 4.0 以上と git 2.45 以上も必要です。欠ければ失敗にします。
`r4d2` も、Python 3.10 系と root 以外の通常利用者での実行が必要です。
`r4d2b` には、Python 3.10 系・root 以外の通常利用者・C コンパイラ `cc` が必要です。欠ければ失敗にします。
`r4d3b` には、Python 3.10 系・root 以外の通常利用者・C コンパイラ `cc`・bash 4.0 以上・git 2.45 以上が必要です。Mac では GNU の `stat`・`find`・`grep` も必要です。欠ければ失敗にします。
`r4d4` には、`r4d3b` と同じ物と、`requirements-dev.txt` の依存(`python3 -I` で読める PyYAML 6.0.3)が必要です。欠ければ失敗にします。
`r4d5` には、`r4d4` と同じ物が必要です。Linux では、記録のできる `strace` も必要です。欠ければ失敗にします。
`r4a-rest`・`r4a-rest-universal` も、Python 3.10 系と root 以外の通常利用者での実行が必要です。
`CARGO_TARGET_DIR` にはリポジトリの外のフォルダを指定してください。
CI は、検査を `build-only`・`quality`・`build-probe` に分けて流します。Mac の検査は、いくつかを 1 つのジョブにまとめます。形は [CIのジョブの分け方とまとめ方](#ciのジョブの分け方とまとめ方603) にあります。
CIの`build.py`呼出しは、コマンド名を先に置き、その後にオプションを指定します。オプション先行形と`--`を先に置く形はCI定義の検査で拒否します。
CI では `RUNNER_TEMP/native-ci` が既定です。`CARGO_HOME` は呼び出し側の値を保ちます。

```sh
python3 -B native/ci/check_workflow.py
python3 -B native/ci/mac_scope.py check
python3 -B native/ci/source_input_hash.py --root .
python3 -B native/ci/build.py test
python3 -B native/ci/build.py prepare --platform linux-x86_64
python3 -B native/ci/build.py build --platform linux-x86_64
python3 -B native/ci/build.py build-only --platform linux-x86_64
python3 -B native/ci/build.py quality --platform linux-x86_64
python3 -B native/ci/build.py r4d1 --platform linux-x86_64
python3 -B native/ci/build.py r4d3 --platform linux-x86_64
python3 -B native/ci/build.py r4d2 --platform linux-x86_64
python3 -B native/ci/build.py r4d2b --platform linux-x86_64
python3 -B native/ci/build.py r4d3b --platform linux-x86_64
python3 -B native/ci/build.py r4d4 --platform linux-x86_64
python3 -B native/ci/build.py r4d5 --platform linux-x86_64
```

- `prepare`: 実行中のPythonで`pip install -r requirements-dev.txt`を行い、Rust `1.99.1`・`rustfmt`・`clippy`・対象の標準ライブラリを用意します。
  - CIの4機種(環境変数 `GITHUB_ACTIONS` が `true`)では、入れる前に、残っている 1.99.1 を消します(Linux arm64 は #509、ほかの3機種は #523)。機械に入れかけの 1.99.1 が残っていると、`rustup toolchain install` が `detected conflict` で失敗するためです。
  - そのとき、`rustup --version` と `rustup toolchain list` を、自動導入を止めて(`RUSTUP_AUTO_INSTALL=0`)リポジトリ直下で流します。`native/` の中では、`native/rust-toolchain.toml` の指定で、rustup が入れかけの道具を入れ直そうとするためです。
  - 1.99.1 が一覧にあれば、`rustup show home` の下の状態を 1 行で標準エラーへ出してから、`rustup toolchain uninstall 1.99.1` を流します。状態の行は、入れかけになる理由を後で調べる材料です。
  - 手元の機械(`GITHUB_ACTIONS` が `true` でない)では消しません。rustup の失敗は、どの工程でも止めます。
- `build-only`・`quality`・`build-probe`: `build` を 3 つに分けた操作です(#603)。CI はこの 3 つを流します。
  - `build-only`: 2 回ビルドし、2 本が同じことと記録を確かめてから、tar を作ります。
  - `quality`: 書式・clippy・Rust テストなど、`quality()` の検査を流します。
  - `build-probe`: `build-only` の tar を受け取り、記録と照らしてから、2 本それぞれを旧版と比べます。`build-only` の成果物が要るので、手元では `build` を使います。
- `build`: 手元用の操作です。上の 3 つと同じ検査を、1 回で流します。CI では流しません。書式・clippy・Rust テストの後に 2 回ビルドします。RustテストにはR4Sとtask-digestの専用比較も含まれます。各回の製品用実行物を `check_probe.py` と `check_resolve_task_dir.py` で検査します。R4BとR4Rのexample単体検査、R4Rの対応表の照合、各回の `r4b_contract`・`r4r_contract` の専用比較も必須です。S2Lの単体と変異の検査(`check_loop_state_units.py`・`check_loop_state_mutations.py`)と、各回の `loop_state_fixture` の比較(`check_loop_state.py`・`test_loop_state.py`)も必須です。
- `reproduce`: 書式・clippy・Rust テストを省き、2 回のビルドと比較、各回の製品用実行物とR4B・R4R検査用実行物の上記の検査を行います。各回の `loop_state_fixture` の比較(`check_loop_state.py`・`test_loop_state.py`)も行います。
- `combine`: Mac の 2 回分をそれぞれ `lipo` で結合します。固定識別子で簡易署名し、署名を検査してから `cmp` で比べます。
- `verify-universal`: 同じ最終 Mac ファイルを受け取り、署名の検査と `check_probe.py`・`check_resolve_task_dir.py` を行います。R4B・R4R検査用実行物の署名検査と専用比較も行います。Intel と Apple Silicon の両方で実行し、署名し直しません。S2Lの `loop_state_fixture` も、署名検査と比較(`check_loop_state.py`・`test_loop_state.py`)を行います。
- CIの上限は、`build`が20分・`quality`が65分・`build-probe`が90分・`verify-universal`が60分です(#603)。決め方は [分け方の節](#ciのジョブの分け方とまとめ方603) にあります。#603の前は、3つを1つにした`build`が120分でした(S2L #468の前は`build`が60分・`verify-universal`が30分)。次は、分ける前の`build`の記録です。Mac IntelでR4Bの1回の比較に838.626秒かかり、2回比較する`build`が従来の40分で打ち切られたため延ばしました。署名後の工程も製品用比較とR4B比較を各1回行うため、従来の15分から延ばしました。[実測と根拠](../../docs/testing.md)を参照してください。Macの`build`は、run 43085911008で当時の上限60分の中で終わりました(x86_64が44分46秒、arm64が28分35秒)。`verify-universal`は、run 43085911008でMac arm64が13分9秒、Mac x86_64が17分8秒で成功しました(上限30分)。同じcommitのpush用のrun 43085900763では、Mac x86_64が26分39秒で、上限まで残り約3分でした。2つのrunとも`distribution`の工程は待ちのまま始まらず、GitHub側の実行機の割り当ての問題と推測しています。推測の根拠(HTTP 502の記録と、mainの過去のrunの`distribution`の成功)は [testing.md](../../docs/testing.md#pr用ciの記録run-43085911008) にあります。
- `r4a-rest`: `build`の後に、同じ機種の2回のビルド(`1/`・`2/`)の`r4a_rest_contract`が同じことを`cmp`で確かめてから、`1/`を専用比較します(R4A残り5本。2回目の比較は#516でやめました)。Linux 2種・Mac 2種です。
- `r4a-rest-universal`: `combine`の後に、署名後のMac共通の`r4a_rest_contract`を、Intel/Apple Siliconの両CPUで専用比較します(署名し直しません)。
- `r4c`: `build`の後に、同じ機種の2回のビルドの`adopt_candidate_contract`を、同じ番号の`diff_snapshot_contract`と組にして専用比較します(R4C)。Linux 2種・Mac 2種です。
- `r4c-universal`: `combine`の後に、署名後のMac共通の`adopt_candidate_contract`を、Intel/Apple Siliconの両CPUで専用比較します(署名し直しません)。
- `r4l`: `build`の後に、同じ機種の2回のビルドの`loop_startup_contract`が同じことを`cmp`で確かめてから、`1/`を専用比較します(R4L)。Linux 2種・Mac 2種です。
- `r4l-universal`: `combine`の後に、署名後のMac共通の`loop_startup_contract`を、Intel/Apple Siliconの両CPUで専用比較します(署名し直しません)。
- `r4p`: `build`の後に、同じ機種の2回のビルドの`loop_permission_contract`が同じことを`cmp`で確かめてから、`1/`を専用比較します(R4P-1・R4P-2)。Linux 2種・Mac 2種です。
- `r4p-universal`: `combine`の後に、署名後のMac共通の`loop_permission_contract`を、Intel/Apple Siliconの両CPUで専用比較します(署名し直しません)。
- `r4v`: `build`の後に、同じ機種の2回のビルドの`review_guard_contract`が同じことを`cmp`で確かめてから、`1/`を専用比較します(R4V)。Linux 2種・Mac 2種です。Linuxは全件、Macは`thin`の分だけを流します。Intel Macは`thin-1`・`thin-2`の2本に分けます。
- `r4v-universal`: `combine`の後に、署名後のMac共通の`review_guard_contract`を、Intel/Apple Siliconの両CPUで専用比較します(署名し直しません)。`universal`の分だけを流します。Intel Macは`universal-1`〜`universal-3`の3本に分けます。
- `r4m`: `build`の後に、同じ機種の2回のビルドの`integrate_guard_contract`が同じことを`cmp`で確かめてから、`1/`を専用比較します(R4M)。Linux 2種・Mac 2種です。Linuxは全件、Macは`--part mac`の一覧だけを流します。
- `r4m-universal`: `combine`の後に、署名後のMac共通の`integrate_guard_contract`を、Intel/Apple Siliconの両CPUで専用比較します(署名し直しません)。`r4m`のMacと同じ一覧を流します。
- `package`: Linux 2 本と最終 Mac 1 本を集め、`make_dist.py` の検査を通して tar に包みます。
- `d2`・`d2-universal`: D2(#542)の製品の実行ファイルでの比較の必須ジョブです([D2の節](#d2の必須比較製品の実行ファイル))。
- `d3-guard`・`d3-guard-universal`・`d3-snapshot`・`d3-snapshot-universal`: D3(#626)の、配る実行ファイルでの2つの道具の比較の必須ジョブです([D3の節](#d3の必須比較配る実行ファイル))。
- `r4d1`: `build` の後の必須ジョブです。上限は 30 分です。次の比較のコマンドを `quality()` と同じ環境で流し、比較のテストがちょうど 1 件合格したことを確かめます。比較のテストには `#[ignore]` の印があり、通常の `cargo test` では流れません(結果は `ignored`)。
  - `cargo test --locked -p dev-workflow-cli --test diagnostic_reftable -- --ignored --exact rust_matches_the_legacy_reftable_reader_on_every_input`
- `r4d3`: `build` の後の必須ジョブです(R4D-3 #485)。上限は 30 分です。`r4d1` と同じく、次の比較のコマンドを `quality()` と同じ環境で流し、比較のテストがちょうど 1 件合格したことを確かめます。比較のテストには `#[ignore]` の印があり、通常の `cargo test` では流れません(結果は `ignored`)。
  - `cargo test --locked -p dev-workflow-cli --test diagnostic_state -- --ignored --exact rust_matches_the_legacy_state_and_ref_checks_on_every_input`
- `r4d2`: `build` の後の必須ジョブです。上限は 30 分です。`r4d1` と同じく、次の比較のコマンドを `quality()` と同じ環境で 1 回流し、比較のテストがちょうど 1 件合格したことを確かめます。
  - `cargo test --locked -p dev-workflow-cli --test diagnostic_runtime -- --ignored --exact rust_matches_the_legacy_runtime_parts_on_every_input`
- `r4d2b`: `build` の後の必須ジョブです(R4D-2b #541)。上限は 30 分です。次の比較のコマンドを `quality()` と同じ環境で 1 回流し、要約の行がちょうど 1 行で不一致 0 件なことを確かめます。
  - `cargo test --locked -p dev-workflow-cli --test diagnostic_supervise -- --r4d2b-compare`
- `r4d3b`: `build` の後の必須ジョブです(R4D-3b #544)。上限は 30 分です。次の比較のコマンドを 1 回流し、要約の行がちょうど 1 行で不一致 0 件なことを確かめます。Mac では、先に bash と GNU の道具を用意します(arm64 は brew、Intel は[ジョブ `mac-tools` の成果物](#intel-mac-の比較の道具を-1-回だけ用意する569))。
  - `cargo test --locked -p dev-workflow-cli --test diagnostic_private -- --r4d3b-compare`
- `r4d4`: `build` の後の必須ジョブです(R4D-4 #486)。上限は 90 分です。次の比較のコマンドを 1 回流し、要約の行がちょうど 1 行で不一致 0 件なことを確かめます。Mac の道具の用意は `r4d3b` と同じです。
  - `cargo test --locked -p dev-workflow-cli --test diagnostic_plan -- --r4d4-compare`
- `r4d5`: `build` の後の必須ジョブです(R4D-5 #487)。上限は 90 分です。次の比較のコマンドを 1 回流し、要約の行がちょうど 1 行で不一致 0 件なことを確かめます。Linux では、先に `strace` を用意し、1 回記録できることを確かめます。Mac の道具の用意は `r4d3b` と同じです。
  - `cargo test --locked -p dev-workflow-cli --test diagnostic_views -- --r4d5-compare`

- `mac-tools`: Intel Mac の比較の道具を 1 回だけ用意します([節](#intel-mac-の比較の道具を-1-回だけ用意する569))。

Linux で指定する名前は `linux-x86_64`・`linux-arm64` です。
Mac は `macos-x86_64`・`macos-arm64` です。対象と同じ OS・CPU でビルドします。
転送の材料は `--downloads <フォルダ>` で指定できます。既定は出力先の `downloads/` です。

2 回のビルドは別々の空のフォルダを使います。
最適化とパスの置き換えは `native/Cargo.toml`・`native/.cargo/` の設定を使います。
`RUSTFLAGS` などの外部上書きは拒否します。
Mac の両方で `MACOSX_DEPLOYMENT_TARGET=11.0`・`ZERO_AR_DATE=1` を指定します。
時刻は `SOURCE_DATE_EPOCH=0` に固定します。実行番号や commit は実行ファイルへ入れません。

Linux では Rust に付属する musl を使います。`musl-gcc` や C の追加依存は導入しません。
ELF の CPU、動的ローダー指定の不在、共有ライブラリ依存の不在を実行前に検査します。
musl の版は Rust `1.99.1` の [musl-toolchain.sh](https://github.com/rust-lang/rust/blob/1.99.1/src/ci/docker/scripts/musl-toolchain.sh) と
[musl.sh](https://github.com/rust-lang/rust/blob/1.99.1/src/ci/docker/scripts/musl.sh) の `1.2.5` です。
Rust 側の修正を含む実体を識別できるように、付属する各ファイルの SHA256 も記録します。

## CIのジョブの分け方とまとめ方(#603)

Mac の CI は、同時に 5 台までしか動きません。小さいジョブが多いと、割り当ての待ちと準備の回数が増えます。
そこで `build` を 3 つに分け、Mac の検査を 21 のジョブにまとめました(R4M の 3 つは #605、`mac-intel-tools-4` は #626 で足しました)。検査は減らしていません。
決めた理由・見込み・実測は [design.md](../../docs/design.md#ciのジョブの分け方とまとめ方603) と [testing.md](../../docs/testing.md#ciの時間の記録603) にあります。

```mermaid
flowchart LR
  policy --> build["build<br>build-only"]
  policy --> quality
  policy --> tools["mac-tools"]
  build --> probe["build-probe"]
  build --> linux["Linux の検査<br>1 操作 1 ジョブ"]
  build --> combine
  build --> cpu["s3d・r4d4・r4d5・r4v"]
  tools --> cpu
  combine --> bundles["Mac のまとめたジョブ<br>mac-intel-*・mac-apple-*"]
  combine --> uni["s3d-universal・r4v-universal<br>d3-snapshot-universal"]
  tools --> uni
  tools -- "tools のある物だけ" --> bundles
  quality & probe & linux & cpu & combine & bundles & uni --> distribution
```

図は、流す物を選ぶ前の形です。配布しない PR では、`policy` が選んだ Mac の比較だけが流れます([下の節](#配布しない-pr-で流す-mac-の比較630))。
`s3d`・`r4d4`・`r4d5`・`r4v` の Mac の行は、`<名前>-mac` のジョブに分かれています。`mac-tools` を待つのは Mac のジョブだけです。

### ジョブの形

| ジョブ | 操作 | 待つジョブ | 上限 |
|---|---|---|---|
| `build` | `build-only` | `policy` | 20 分 |
| `quality` | `quality` | `policy` | 65 分 |
| `build-probe` | `build-probe` | `build` | 90 分 |

- どれも 4 機種で流します。ほかのジョブは、`build` の tar ができれば始まります。`quality` と `build-probe` は待ちません。
- `distribution` は、検査のジョブを全部待ちます。どれか 1 つが落ちたら、配布用の tar を作りません。
  - 直接には待たない検査のジョブは、`mac-tools` だけです。ほかのジョブを通して待ちます。
- Linux の検査は、1 つの操作が 1 つのジョブのままです。
- Mac の検査は、次の表のジョブにまとめました。ほかの節に「ジョブ `r4n` を 4 機種で流す」とあるとき、Mac の分は、まとめたジョブの中の手順として流れます。
  - Mac だけの `verify-universal` や `r4n-universal` なども同じです。ジョブの名前としては残りません。
  - ほかの節にある、まとめた操作のジョブの上限は、まとめたジョブの上限を計算する元の値です。
- ほかの節に、`build` が単体検査や R4B・R4R・S2L の比較を流すとあるとき、CI では、単体検査は `quality`、比較は `build-probe` が流します。
- まとめないジョブは、次のとおりです(`s3d`・`r4d4`・`r4d5`・`r4v` は、`native.yml` では Linux の分と `<名前>-mac` の 2 つに分かれます)。`build`・`quality`・`build-probe`・`s3d`・`s3d-universal`・`d3-snapshot-universal`・`r4d4`・`r4d5`・`r4v`・`r4v-universal`・`combine`・`mac-tools` です。

### まとめ方の表

正本は `check_workflow.py` の `MAC_BUNDLES` です。見込みは計算で、準備を含みます。

| ジョブ | 操作 | 見込み(計算。実測と書いた行は実測) | 上限 |
|---|---|---|---|
| `mac-intel-1` | `r4n`・`r4e`・`implement-guard`・`implement-guard-compare-universal` | 40 分 | 225 分 |
| `mac-intel-2` | `r4n-universal`・`r4q` | 40 分 | 190 分 |
| `mac-intel-3` | `s2e`・`r4l` | 40 分 | 200 分 |
| `mac-intel-4` | `verify-universal`・`r4j`・`r4d2`・`r4d3` | 40 分 | 170 分 |
| `mac-intel-5` | `d2-universal`・`r4g-universal`・`implement-guard-compare` | 40 分 | 200 分 |
| `mac-intel-6` | `s2e-universal`・`r4g`・`implement-agent` | 40 分 | 170 分 |
| `mac-intel-7` | `r4h`・`r4h-universal`・`r4a-rest-universal`・`r4l-universal`・`implement-guard-take` | 40 分 | 280 分 |
| `mac-intel-8` | `r4a-rest`・`r4d1`・`r4u`・`r4e-universal`・`r4d2b`・`implement-guard-universal`・`implement-agent-universal`・`implement-guard-take-universal`・`r4k`・`r4k-universal` | 33.0 分(実測。run 52846096397 の job 全体。うち `r4k` の 2 つは 6.5 分) | 285 分 |
| `mac-intel-9` | `review-agent`・`review-agent-universal`・`r4p`・`r4p-universal` | 23.8 分(実測。run 52846096397 の job 全体。`r4p` の 2 つを足す前)と `r4p` の 2 つ(未測定) | 190 分 |
| `mac-intel-tools-1` | `r4c`・`r4d3b`・`r4c-universal` | 32 分 | 145 分 |
| `mac-intel-tools-2` | `r4m` | 25.0 分(実測。run 52846096397 の job 全体。前の run 52560609630 では約 32 分) | 80 分 |
| `mac-intel-tools-3` | `r4m-universal` | 25.7 分(実測。run 52846096397 の job 全体) | 80 分 |
| `mac-intel-tools-4` | `d3-guard-universal` | 32 分(計算。`check_d3.py` は 27.4 分の実測〈run 53164201472〉) | 140 分 |
| `mac-apple-1` | `r4n`・`r4a-rest-universal`・`r4u`・`implement-agent`・`implement-guard-universal`・`implement-guard-compare` | 40 分 | 315 分 |
| `mac-apple-2` | `r4n-universal`・`r4a-rest`・`r4q`・`implement-guard`・`implement-guard-take` | 40 分 | 355 分 |
| `mac-apple-3` | `s2e`・`verify-universal`・`s2e-universal`・`implement-agent-universal`・`implement-guard-compare-universal` | 40 分 | 295 分 |
| `mac-apple-4` | `d2-universal`・`r4g`・`r4g-universal`・`r4h`・`r4h-universal`・`r4d2b`・`implement-guard-take-universal` | 40 分 | 350 分 |
| `mac-apple-5` | `r4j`・`r4l`・`r4l-universal`・`r4k`・`r4k-universal`・`r4e`・`r4e-universal`・`r4d1`・`r4d3`・`r4d2` | 23.0 分(実測。run 52846096397 の job 全体。うち `r4k` の 2 つは 3.7 分) | 345 分 |
| `mac-apple-6` | `review-agent`・`review-agent-universal`・`r4p`・`r4p-universal` | 23.0 分(実測。run 52846096397 の job 全体。`r4p` の 2 つを足す前)と `r4p` の 2 つ(未測定) | 190 分 |
| `mac-apple-tools-1` | `r4c`・`r4d3b`・`r4c-universal`・`d3-guard-universal` | 34 分(計算。うち `check_d3.py` は 9.2 分の実測〈run 53164201472〉) | 265 分 |
| `mac-apple-tools-2` | `r4m`・`r4m-universal` | 21.1 分(実測。run 52846096397 の job 全体) | 140 分 |

- 1 つが約 40 分までになるように組みました。
  - R4M(#605・#606)は、Intel の比較 1 回が 24 分です。2 つを同じジョブに入れず、ほかの操作とも混ぜません。
  - 見込みは、R4X-3(#566)の比較を `implement-agent` に足す前の計算です。足した後のジョブ全体の時間は、run 52846096397 で `mac-intel-6` が 36.3 分、`mac-apple-1` が 46.2 分でした。
  - `review-agent` の 2 つは、R4X-5(#568)の比較を足して 1 回が約 10 分になりました。ほかのジョブは約 40 分まで埋まっているので、2 つだけのジョブに分けました。空きがあるので、後から `r4p` の 2 つ(#601・#602)を足しました。
- 上限は、準備 15 分 + 操作ごとの上限の合計 + 5 分です。360 分以上になると、`check_workflow.py` が止めます。
- どれも `combine` を待ちます。CPU ごとの tar と署名後の tar を両方受け取ります。
- 名前に `-tools-` があるジョブだけが、bash と GNU の道具を入れます。道具を入れる操作と入れない操作は混ぜません。`check_r4g.py` などは、機械に bash 4.0 以上があるかで比べ方が変わるためです。

### 手順の `if` を許す範囲

- まとめたジョブの検査の手順には、`if: ${{ !cancelled() }}` を付けます。1 つの検査が落ちても、残りの検査を流すためです。
  - `native.yml` では、その操作が計画に入っているか(`contains(…)`)も条件に足します。字面は `mac_scope_form.py` が作ります。
- 前の手順が落ちた事実は変わりません。1 つでも落ちれば、ジョブは不合格です。
- 手順の中でも同じです。比較器の群や、`build.py` が続けて起動する比較は、1 つが落ちても残りを流します(`stages.py`)。
  - 落ちた所は `不合格(段 <名前>・<秒> 秒): <理由>` の行で出ます。最後に、落ちた段の名前を並べて不合格で終わります。
  - `check_d3.py` は、自分の形で出します。違いのある場面の件数と、落ちた組の名前です。
  - 1 回の CI で、誤りを全部見つけるためです。
- 準備が落ちたときも、検査の手順は動いて落ちます。成功には見えません。
- 許すのは、`MAC_BUNDLES` から作った形と完全に同じジョブだけです。ほかのジョブの手順に `if` を書くと、`check_workflow.py` が止めます。

### ジョブを足す手順

1. 今の書き方のジョブを `native.yml` に足します。`build.py` の操作と `check_workflow.py` の上限も、今までどおり足します。
2. `check_workflow.py` の `NATIVE_OPERATIONS` に 1 行足します。書くのは、機種・待つジョブ・受け取る tar・道具の要否です。
3. `python3 -B native/ci/check_workflow.py --write-bundles` を流します。`distribution` の `needs` に入ります。
4. Mac の分をまとめるときは、ジョブから Mac の行を消し、`MAC_BUNDLES` に操作の名前を足して、3 をもう 1 回流します。Mac だけの操作は、ジョブごと消します。
5. 比較を足したときは、`mac_scope.json` に行を足します([表の行を直す](#表の行を直す))。比較が使う共通の部品の行にも、`run` に足すかを決めてから、`python3 -B native/ci/mac_scope.py check --write` を流します。
6. `python3 -B native/ci/check_workflow.py` と `python3 -B native/ci/build.py test` を流します。

- 2 と 3 の入れ忘れは、`check_workflow.py` の不合格の文で分かります。
- まとめたジョブの中身は、手で直しません。表を直して `--write-bundles` を流します。
- 上限が 360 分以上になるときは、空きのあるまとめたジョブへ移すか、新しいまとめたジョブを作ります。

### 4 機種の検査の抜けと重なりを確かめる(`mac_coverage.py`)

```sh
python3 -B native/ci/mac_coverage.py --before <直す前の commit>
python3 -B native/ci/mac_coverage.py --before <直す前の commit> --before origin/main
```

- 直す前の版の `native.yml` と今の `native.yml` で、(機種・操作)の一覧を比べます。名前に `mac` とありますが、Linux 2 種・Mac 2 種の 4 機種を全部比べます。`check_workflow.py` の表は使いません。
- 「抜け」か「重なり」があれば、終了コード 1 です。「足した操作」だけなら 0 です。
- `--before` は何回でも書けます。書いた版の一覧の和と比べます。
- 直す前の `build` は、`build-only`・`quality`・`build-probe` の 3 つに開いて数えます。
- main を取り込んだ後は、`--before origin/main` も足します。取り込みで検査が抜けていないかを見るためです。取り込む前に足すと、main にだけある操作が「抜け」に出ます。

### 流し直し

- まとめたジョブが 1 つ落ちると、流し直しはそのジョブの全部の操作になります。見込みは最長で約 40 分です(計算)。run 52846096397 の実測の最長は、`mac-apple-3` の 49.1 分でした。
- 引き換えに、Mac の割り当ての回数は、2 機種の合計で 80 回から 31 回に減ります(計算。#603 の時の値で、`r4v` と `r4m` は入れていません。数え方は design.md の見込みの表)。

## 配布しない PR で流す Mac の比較(#630)

配布しない PR では、Mac の「旧版との比較」を、変えた部品の分だけ流します。配布の PR・main への push・手での起動(`workflow_dispatch`)では、全部を流します。
Linux の比較は、どの回でも全部流します。Mac の `build`・`quality`・`build-probe`・`combine` も、どの回でも流します。
理由と決めたことは [design.md](../../docs/design.md#配布しない-pr-で流す-mac-の比較630)、効き目の計算は [testing.md](../../docs/testing.md#配布しない-pr-で流す-mac-の比較の効き目630) にあります。

```mermaid
flowchart LR
  diff["PR と今の main の差"] --> plan["policy の最後の手順<br>mac_scope.py plan"]
  table["mac_scope.json"] --> plan
  plan -- "流すジョブと操作" --> mac["Mac の比較のジョブ<br>if で選ぶ"]
  plan -- "全部の回だけ" --> tar["distribution"]
  linux["Linux の比較・build・quality<br>いつも流す"] --> result
  mac --> result["native-result<br>mac_scope.py judge"]
  tar --> result
  plan --> result
```

| ファイル | 役割 |
|---|---|
| `mac_scope.json` | 決め方の表。パスの頭ごとに、流す比較(`run`)と、使うが流さない比較(`not_run`)を書く |
| `mac_scope.py` | コマンド。`plan`(流す物を決める)・`judge`(結果を照らす)・`check`(表とコードを照らす)・`restore`(選ぶ仕組みを外す) |
| `mac_scope_deps.py` | 比較がどのファイルを使うかを、コードから読む |
| `mac_scope_form.py` | `native.yml` の「全部の形」と「選ぶ形」を行き来する |

- 「比較」は、2 回分をまとめた名前です。`r4n` を選ぶと、操作 `r4n` と `r4n-universal` が、Intel と Apple の両方で流れます。
- 下の各節に「全ジョブの成功を確かめる」とあるのは、`native-result` の成功を確かめることです。

### 全部を流すとき

次のどれかに当たると、理由を要約に書いて、全部を流します。

- `pull_request` でない、取り込み先が main でない、または別のリポジトリからの PR。
- 今の main を取れない、main に表が無い、または途中で失敗した。
- 配布する物(`plugins/`・`.claude-plugin/`・`setup.sh`)を変えた。
- 選ぶ仕組み(`mac_scope*`。表の行を除く)を変えた。
- 表の `"all"` の行に当たるファイル、または行の無いファイルを変えた。
- `native.yml` の土台・`build.py` の共通の処理・`platform` と `core` の `lib.rs` を変えた(`lib.rs` は、`mod` の行を足すだけなら数えません)。
- `build.py` か `check_workflow.py` のトップに、読み込んだ時にほかの物を変えうる文(`if`・呼び出し・属性や添字への代入・飾りの付いた関数・クラスなど)を足した、変えた、消した。名前を決めるだけの代入と関数は、使う比較だけを流します。ほかに足してよいのは、今ある名前を隠さない `import` と、`build.py` の名前の一覧(`EXAMPLES`・`CI_BINARIES`・`BUILD_FILES`)への `+=` だけです。

次の 5 つのファイルは、表に行を置かず、中身の差で決めます: `native.yml`・`build.py`・`check_workflow.py`・`platform/src/lib.rs`・`core/src/lib.rs`。

### 共通の部品は代表だけを流す

多くの比較が使う部品を変えたときは、使う比較の全部ではなく、表で決めた代表だけを Mac で流します。
流さなかった比較は、`policy` の要約の「変えたファイルを使うのに、Mac で流さない比較」に出ます。心配なときは、手で起動すれば全部を流せます。

```sh
gh workflow run native.yml -R <リポジトリ> --ref <ブランチ>
```

見落としうる場面:

- 共通の部品の変更が、代表に選ばなかった比較を Mac でだけ壊した。
- コードの読み取りが拾えない使い方があり、表の誤りを見つけられなかった。
- GitHub の Mac の機械の更新で、変えていない比較が壊れた。
- PR が選ぶ仕組みそのものを壊した。

どれも、main への push の全部の回か、配布の PR の全部の回で見つかります。

### 表の行を直す

新しいファイルを足すと、行が無ければ `check` が不合格にします。

1. `python3 -B native/ci/mac_scope.py check` を流します。`build.py test` でも毎回流れます。
2. 不合格の文に出たファイルの行を、`mac_scope.json` に足します。いちばん長く一致した行が使われます。
   - 部品そのもののファイルは、その部品の比較を `run` に書きます。
   - ほかの比較も使う部品は、その部品を実際に動かす比較から、代表を選びます。
   - 流す比較が空の行は、ファイルの完全な名前だけを書けます。フォルダは `docs/` だけです。
3. `python3 -B native/ci/mac_scope.py check --write` を流します。`not_run` だけを書き直します。
   - `not_run` が増えたら、代表のままでよいかを見直します。
4. 名前だけが出て、比較が使わないファイルは、`exceptions` に理由を書きます。

### PR の前に手元で見る

```sh
python3 -B native/ci/mac_scope.py plan --base origin/main --head HEAD
```

- 流す比較・理由・流さない比較が出ます。`--base` と `--head` は、GitHub Actions の中では使えません。
- `--table <表>` を足すと、表が無かった頃の古い PR にも当てられます。

### 必須の印 `native-result`

`native-result` は、計画と全部のジョブの結果を照らします。前のジョブが落ちても、止められても、飛ばされても動きます。

| 計画 | 結果 | 判定 | 要約の言葉 |
|---|---|---|---|
| 流す | `success` | 合格 | 流した |
| 流す | `failure`・`cancelled` | 不合格 | 失敗した・止められた |
| 流す | `skipped` | 不合格 | 前の失敗で飛ばされた |
| 流さない | `skipped` | 合格 | 選ばなかった |
| 流さない | ほかの結果 | 不合格 | 計画と違う |

- まとめたジョブは、中の操作の結果も 1 つずつ照らします。
- `if` を付けないジョブ(Linux の比較など)は、`success` だけが合格です。

merge の条件は次の 3 つです。

1. `native-result` の結果が、ちょうど `success` である。`skipped`・`neutral`・`cancelled` や、ジョブが見つからないときは、merge しません。
2. `dist-check.yml` の全部のジョブが成功している。
3. `policy` の要約の「比べた main の SHA」が、merge の直前の `origin/main` と同じである。または、その回が全部を流した回である。
   - 違えば、run の全部のジョブを流し直します(`gh run rerun <run の番号> -R <リポジトリ>`)。`policy` から計画が作り直されます。
   - 失敗したジョブだけの流し直し(`--failed`)では、計画は変わりません。

選ぶ仕組み(`mac_scope*`。表 `mac_scope.json` の行だけの変更を除く)を変えた PR は、要約が「全部」であることも、merge の前に確かめます。仕組みが壊れると、全部にする判断も一緒に壊れうるためです。「全部」でなければ、流し直しでは直りません。理由を調べて直します。

### 配布用の tar を取る回

`distribution` は、全部の回だけで動きます。一部の回には、成果物 `native-dist` がありません。
配布に使う tar は、`native-result` が成功した全部の回から取ります。

### main の全部の回を止める

merge の後の main の全部の回は、次の PR の CI で Mac が要れば、止めてもかまいません。代わりは、配布の PR の全部の回か、手での起動です。
止めてよいのは、main への push で起きた `native.yml` の回だけです。`dist-check.yml` の回・手で起動した回・PR の回は止めません。
止めた回の `native-result` は、不合格か `cancelled` になります。これは正しい表示です。

1. もう失敗した物があるかを見ます。ジョブと手順の両方の `conclusion` を調べます。まとめたジョブは、中の操作が落ちても、終わるまで実行中に見えるためです。
   ```sh
   gh run view <run の番号> -R <リポジトリ> --json jobs
   ```
2. `gh run cancel <run の番号> -R <リポジトリ>` で止めます。
3. run が終わってから、1 をもう一度行います。
4. 失敗があれば、原因を調べます。検査の不合格なら、次の配布の PR を開く前に直します。
5. 親の Issue #400 に、次の形のコメントを 1 件足します。

```text
main の全部の回を止めた
- 止めた回: <run の URL>(commit `<40 桁の SHA>`)
- 確かめ済みの commit: `<40 桁の SHA>`(<全部の回の run の URL>)
- まだ全部の回が済んでいない範囲: `<確かめ済みの SHA>..<止めた commit の SHA>`
- 止まるまでに失敗していたジョブと操作: <なし | 名前と原因>
- 理由: <Mac を使う PR の番号>
```

「確かめ済みの commit」は、main の commit のうち、次のどちらかを満たす、いちばん新しい物です。

- その commit の全部の回(push か手での起動)で、`native-result` が `success`。
- その commit と tree(ファイルの中身の全体)が同じ commit の全部の回で、`native-result` が `success`。

一部だけを流した回は数えません。コメントが無いか、run の一覧と食い違うときは、run の一覧と tree から求め直した値を使います。

### 配布の PR の前に確かめる

git のコマンドには、`AGENTS.md` の決まりの安全用のオプションを付けます。

1. PR を開く前に、`git <安全用のオプション> fetch origin main` の後、確かめ済みの commit `<L>` を求めます。`git <安全用のオプション> log --first-parent <L>..origin/main` で、まだ全部の回が済んでいない commit を出します。
2. その範囲の main の回に、検査の不合格が残っていないことを見ます。`cancelled` のジョブの中の、失敗した手順も見ます。残っていれば、直すまで PR を開きません。
3. PR の本文に、範囲 `<L>..<origin/main の SHA>` と、確かめ方を書きます。範囲が空なら「なし」と書きます。確かめ方は次のどちらかです。
   - 開く前に、main で手での起動をして、`native-result` が `success` になった。
   - この PR の全部の回で確かめる。
4. merge の前に、3 で選んだ回の `native-result` が `success` で、要約が「全部」であることを見ます。どちらかが違えば merge しません。
5. merge の後に、確かめた範囲と回の URL を #400 に書きます。

### 選ぶ仕組みを外す

旧版を外して、比較が無くなったときに行います。

1. `python3 -B native/ci/mac_scope.py restore` を流します。`native.yml` が全部の形に戻ります。
2. `check_workflow.py` の呼び出しと、`test_native_ci.py`・`test_s3d_ci.py` の補助の利用を外します。`mac_scope*` の 4 ファイルと `test_mac_scope.py` を消します。
3. `AGENTS.md` の merge の条件を、全部のジョブの成功に戻します。この節と、`docs/` の節を消します。

## Intel Mac の比較の道具を 1 回だけ用意する(#569)

Intel Mac の比較で使う bash と GNU の道具は、ジョブ `mac-tools` が 1 回だけ用意します。道具を使う 13 の操作は、同じ run の成果物から受け取ります。
Homebrew に、Intel Mac 向けの出来上がった部品が一部しか無く、残りをソースから組むと 1 回に 21〜28 分かかるためです。

```mermaid
flowchart LR
  policy --> tools["mac-tools<br>brew install を 1 回"]
  tools -- "成果物 mac-tools-macos-x86_64" --> jobs["s3d-mac・r4v-mac・r4d4-mac・r4d5-mac・s3d-universal・r4v-universal・d3-snapshot-universal<br>mac-intel-tools-4(d3-guard-universal)<br>mac-intel-tools-1(r4c・r4d3b・r4c-universal)<br>mac-intel-tools-2・mac-intel-tools-3(r4m・r4m-universal)"]
  policy --> build --> jobs
  build --> combine --> jobs
  combine --> distribution["distribution(道具を受け取らない)"]
```

- 部品は `mac_tools.py`、入口は `build.py mac-tools --platform macos-x86_64` です。Intel Mac だけで動きます。
- 用意する側(`pack`): `brew install bash grep coreutils findutils` の後に、依存を含む道具のフォルダを `mac-tools.tar` にまとめます。
  - `mac-tools.json` に、commit・ソース入力の値・`run_id`・道具の版・代表の道具の `--version`・tar の SHA-256 を書きます。
  - 入れていない道具のライブラリを読む物か、道具のフォルダの外を指すリンクがあれば、止まります。
- 受け取る側(`restore`): `s3d_ci.prepare_tools` と `prepare_r4d3b` が、Intel Mac のときだけ呼びます。
  - 記録と tar を確かめてから、`/usr/local/Cellar` に置き、`brew link --overwrite` でつなぎます。元からつながっている版は、先に外します。
  - 置いた後に、`/usr/local/bin` の代表の道具の実体と、`--version` を、記録と比べます。
- 止まり方: 成果物が無い・commit か `run_id` が違う・SHA-256 が違う・版が違う、のどれでも比較の前に失敗します。`brew install` をやり直して別の版で進むことはありません。
- #603 から、Mac の `r4c`・`r4d3b`・`r4c-universal` は、`mac-intel-tools-1` と `mac-apple-tools-1` の手順として流れます。Linux の `r4c`・`r4d3b` のジョブは残ります。
- 受け取る手順は、`pattern` に合う成果物が無くても失敗しません。Linux と arm64 の Mac は、何も受け取らずに今までどおり準備します。
- `check_workflow.py` の `check_mac_tools` が、次を確かめます。まとめたジョブは、1 操作 1 ジョブの形に開いてから確かめます。
  - `mac-tools` の形が、決めた 1 つの形(`MAC_TOOLS_JOB`)と同じこと。
  - 受け取るのが、決めた 11 のジョブ(`MAC_TOOLS_JOBS`)だけなこと。配る成果物を作る `build`・`combine`・`distribution` へは渡しません。
  - 11 のジョブが、検査・`prepare`・自分の比較のほかのコマンドを流さず、成果物を保存しないこと。

流し直し:

- `mac-tools` が失敗すると、道具を使う Mac のジョブ(名前に `-tools-` があるまとめたジョブと `<名前>-mac` を含む。arm64 の分も)と `distribution` は飛ばされます。Linux の分は流れます(#630)。`native-result` は不合格になります。失敗したジョブだけの流し直し(`gh run rerun <run> --failed`)で、`mac-tools` と、飛ばされたジョブが流れます。
- 比較のジョブだけが失敗したときの流し直しは、前の回の成果物を使います。`mac-tools` は流れません。
- 成果物を残す期間は 7 日です。過ぎた後は、run の全体を流し直します。

道具を使うジョブを足すとき([ジョブを足す手順](#ジョブを足す手順) のほかに行います):

1. `check_workflow.py` の `MAC_TOOLS_JOBS` に、ジョブの名前と、`mac-tools` のほかに待つジョブを足します。`NATIVE_OPERATIONS` の行は、道具の要否を `True` にします。まとめるときは、名前に `-tools-` があるジョブに入れます。
2. `native.yml` のジョブの `needs` に `mac-tools` を足し、比較の直前に、受け取る手順(`MAC_TOOLS_DOWNLOAD`)を置きます。
3. `build.py` で、`s3d_ci.prepare_tools` か `prepare_r4d3b` を呼びます。
4. `test_native_ci.py` の `MacToolsConnectionTests.JOBS` に同じ組を足し、そのジョブの `needs` のテストの期待を直します。
5. `python3 -B native/ci/check_workflow.py` と `python3 -B native/ci/build.py test` を流します。足し忘れは、どちらかが止めます。

時間の記録と上限の根拠は [testing.md](../../docs/testing.md#intel-mac-の比較の道具の準備569) にあります。

## R4Sの必須比較

- #454の調査を基に、#462でloop-state用の純粋部品を実装しました。`core`の`loop_state_profile`テストが、標準の`cargo test --locked`から`check_r4s.py --bridge <今回のテスト実行物>`を必ず起動します。
- 4機種のジョブ`quality`はPython 3.10.11を用意し、`prepare`でPyYAML 6.0.3を含む開発依存を入れます。比較はUnicode 13.0.0と非rootも要求します。依存不在や失敗を省略しません。
- 比較対象は固定634件、追加218件と56件、JSON境界4件、旧用途94件、Unicode全域と公開matcherの5716方向です。自己検査20件には実装故障10種を含みます。内部例外が旧版の既知の拒否へ変わって見える場合も不合格にします。
- 旧用途94件の確認はRustへの移植ではありません。Pythonの再帰上限だけの承認済み差を、固定した入力と別期待で検査します。[比較の契約と手順](../../docs/testing.md#loop-state用の純粋部品の検査r4s)に従ってください。
- `build.py test`はCI補助の検査です。R4Sの実比較はCargoの経路で行います。`reproduce`はRustテストを省くため、その代わりにはなりません。公開CLIや配布物に比較用の入口はありません。
- 2026-11-10のLinux実装検証は成功しました。この時点でR4SのPR用必須CIは未実行です。4環境へ検査を必須化したことと、その成功を分けて記録します。Mac実機・最低OSも未確認です。

## task-digestの必須比較(R4A)

- #460の専用入口は[専用テスト](../crates/cli/tests/task_digest.rs)です。`harness = false`の通常起動で`check_task_digest.py --fixture <今回のテスト実行物>`と比較器の自己検査を必ず実行します。製品CLIへは登録していません。
- 4機種のジョブ`quality`は、Python3.10.11・非rootで`quality()`の`cargo test --locked`からこの比較を実行します。0件、時間切れ、入力欠落、比較器の失敗やskipを成功にしません。
- 旧Pythonと固定期待に対し、本文・値・生の入出力・終了値・入力無変更を比較します。承認済みの特殊入出力3条件と対照、環境設定の境界は通常件数と分けます。
- `COLUMNS`の4300/4301桁と、有効な`PYTHONINTMAXSTRDIGITS`の無制限・最小値・上書き値も実PTYで比較します。
- `build.py test`と`reproduce`、配布物のprobe/保存先比較は、この専用比較の代わりになりません。
- 2026-11-10の手元Linux x86_64・Python3.10.12では専用比較と自己検査33件が成功し、未実施0件でした。Mac等の成功はこの実測から判断しません。[分類別件数・限定差・未確認条件](../../docs/testing.md#task-digestの比較r4a)を参照してください。

## 成果物と他 Task との結合

`build-info.json` の必須項目は次の形です。
`artifacts` と `SHA256SUMS` はコピー後の 3 本から同時に作ります。

```json
{
  "schema_version": 1,
  "source_commit": "40 桁の commit SHA",
  "source_input_sha256": "64 桁の SHA256",
  "cargo_lock_sha256": "64 桁の SHA256",
  "rustc": "rustc --version の出力",
  "targets": {
    "x86_64-unknown-linux-musl": {"linker": "版", "sdk": "付属ライブラリの説明"},
    "aarch64-unknown-linux-musl": {"linker": "版", "sdk": "付属ライブラリの説明"},
    "x86_64-apple-darwin": {"linker": "版", "sdk": "版"},
    "aarch64-apple-darwin": {"linker": "版", "sdk": "版"}
  },
  "ci": {"run_id": "実行番号", "run_url": "実行の URL"},
  "artifacts": [
    {"path": "linux-x86_64/dev-workflow", "sha256": "64 桁の SHA256"},
    {"path": "linux-arm64/dev-workflow", "sha256": "64 桁の SHA256"},
    {"path": "macos-universal/dev-workflow", "sha256": "64 桁の SHA256"}
  ]
}
```

対象ごとの記録には Rust・Cargo・リンカー・musl・Xcode・SDK・設定を加えます。
`signing` には固定識別子、署名時刻を付けない設定、署名に使った道具の SHA256 と OS・Xcode の版を置きます。
対象間でソースの commit・入力・Cargo.lock・Rust の版が違う材料は組み合わせません。
tar の取り出しではファイル名と数を限定します。リンクや権限違い、容量超過を拒否します。

- `make_dist.py` はリポジトリ直下の `scripts/validate.py` を `importlib` で読みます。
  `check_native_bundle(path, "artifact")` が返す問題の一覧が空のときだけ出力先を作ります。
  入力の実行権限を自動修復しません。実行ファイルを検査のために起動しません。
- `check_probe.py` は `scripts/support_native.py` の `require_native_binary()`・`run_command()`・`snapshot_tree()` を使います。
  実行ファイルの指定が無い場合は失敗します。
  ソース入力の独立した計算値、実行 CPU、自己ハッシュ、出力、終了コード、作業フォルダの無変更を確かめます。
- `check_resolve_task_dir.py` は、旧 Python 版と今回作った版の出力・終了値・ファイルの無変更を比較します。実行ファイルの指定が無い・不正な場合や、Python 3.10 系でない場合は終了 1 です。
  通常利用者での権限検査と、承認済みの `0400`・非 UTF-8 出力の差は [検査手順](../../docs/testing.md#タスク保存先の比較段階-1a)に従います。
  非 UTF-8 は `utf-8:strict` と `utf-8:surrogateescape` の専用ケースで検査し、通常の比較の条件を維持します。
- 配布物のテストは、偽の ELF・Mach-O を材料に組み立て、実際の `validate.py` の関数で検査します。
  実行補助との結合テストは、テスト用の実行ファイルを実際の `support_native.py` で起動します。
  Rust の実行ファイルの確認は、各ビルドの後に `check_probe.py` と `check_resolve_task_dir.py` で行います。

単体テストは担当範囲の中に置いています。次のどちらでも実行できます。
リポジトリ直下の `scripts/test_*.py` への自動収集とは別に、CI の最初の job が必ず実行します。

```sh
python3 -B native/ci/build.py test
(cd native/ci && python3 -B -m unittest discover -s scripts -p 'test_native_ci.py')
```

非 UTF-8 の専用ケースをまとめて確かめるテスト内だけで、`PYTHONNODEBUGRANGES=1` を指定します。
Python 3.11 以降の子プロセスでも、例外表示の位置の印を抑え、Python 3.10 と同じ表示を検査するためです。
設定値もテストで確かめます。実バイナリの比較を Python 3.10 系に限る条件は変えません。

## R4Bの必須比較と検査用実行物

#461の2コマンドは未登録・未配布です。D2(#542)からは、端末の幅を読む部品(`stdout_columns`)を製品の`environment-guard`が、印字できる文字の表(`r4b_support/unicode.rs`)を製品の`loop-state`が使います。[契約](../../docs/design.md#origin判定とgit設定の確認値r4b)と [実行手順・手元実測](../../docs/testing.md#r4bの比較)を参照してください。

- `quality()`は通常のCargo検査に加え、`cargo test --locked -p dev-workflow-cli --example r4b_contract`を実行します。
- Linux2種・Mac2種の`build`/`reproduce`は、別々の空の出力先から4本(製品用`dev-workflow`と、検査用の`r4b_contract`・`r4r_contract`・`loop_state_fixture`)を各2回作ります。4本の一覧は`build.py`の`CI_BINARIES`で、R4RとS2Lも同じ一覧で作って転送します。
- 各回に`check_r4b.py --fixture <今回作ったr4b_contractの絶対パス>`を必須実行します。通常の製品CLIへR4Bを登録して代用しません。
- Linuxでは4本のELFを検査し、各2回のバイト列を比較します。Macも、CPUごとの各2回のバイト列を比較します(#516)。さらに4本を各2回結合・署名し、署名後のバイト列を比較します。
- `verify-universal`は同じ署名後の4本を受け取り、Intel/Apple Siliconの両CPUで`r4b_contract`の専用比較を実行します。専用比較の失敗は工程全体の失敗です。
- 転送用の固定一覧(`BUILD_FILES`)は`1/dev-workflow`・`1/r4b_contract`・`1/r4r_contract`・`1/loop_state_fixture`・`2/dev-workflow`・`2/r4b_contract`・`2/r4r_contract`・`2/loop_state_fixture`と`record.json`です。
- Mac結合後の転送一覧(`UNIVERSAL_FILES`)は`dev-workflow`・`r4b_contract`・`r4r_contract`・`loop_state_fixture`と`record.json`です。欠落・余分なファイル・ハッシュや権限の違いを拒否します。
- R4A残り5本(#471)の`r4a_rest_contract`も、同じ一覧(`CI_BINARIES`・`BUILD_FILES`・`UNIVERSAL_FILES`)で作って転送します。
- R4C(#478)の`adopt_candidate_contract`も、同じ一覧で作って転送します。配布一覧(`make_dist.BINARY_PATHS`)には入れません。
- `package`は製品用のLinux2本とMac1本だけを配布用へ渡します。`r4b_contract`は`native-dist.tar`の5ファイルへ入りません。配布済みのプラグインも変更しません。
- 比較はPython3.10系・非rootで行います。自己検査16件・既存46件・追加23件を必須実行し、追加比較だけで約9分かかります。短い自己検査だけで置き換えません。

R4Bの上記経路はコード上で必須にしました。今回の手元Linux品質検証と、未確認の4機種CI・Mac実機・最低OS・最終全回帰テストは区別します。

## R4Rの必須比較と検査用実行物

#473のタスク本文の復元のコマンド(`restore-taskmd`)は未登録・未配布です。D2(#542)からは、地域設定の書き換え(`coerce_c_locale`)を製品の`environment-guard`・`loop-state`が使い、ファイルの種類の定数(`S_IFDIR`・`S_IFLNK`・`S_IFMT`・`S_IFREG`)を製品の`environment-guard`が使います。[契約](../../docs/design.md#タスク本文の復元の内部部品r4r)と [実行手順・手元実測](../../docs/testing.md#r4rの比較)を参照してください。

- `quality()`は通常のCargo検査に加え、`cargo test --locked -p dev-workflow-cli --example r4r_contract`を実行します。
- 続けて `r4r_map()` が、同じexampleの `-- --list` と `-- --list --ignored` の出力を取り、`check_r4r.py --map-list <一覧> --map-ignored <一覧>` で対応表と照らします。46件の全件・その機械で流す対応先の存在・`#[ignore]` の不在を確かめます。
- Linux2種・Mac2種の`build`/`reproduce`は、`r4r_contract`を4本の1つとして各2回作ります。ELFの検査・バイト列の比較・Macの結合と署名・転送の一覧は、[R4Bの節](#r4bの必須比較と検査用実行物)にまとめてあります。
- 各回に`check_r4r.py --fixture <今回作ったr4r_contractの絶対パス>`を必須実行します(`r4r_probe()`)。通常の製品CLIへR4Rを登録して代用しません。
- `verify-universal`は同じ署名後の`r4r_contract`を受け取り、Intel/Apple Siliconの両CPUで専用比較を実行します。専用比較の失敗は工程全体の失敗です。
- `package`は製品用のLinux2本とMac1本だけを配布用へ渡します。`r4r_contract`は`native-dist.tar`の5ファイルへ入りません。配布済みのプラグインも変更しません。
- 比較はPython3.10系・非rootで行い、Cコンパイラ(`cc`)を要ります。`cc` が無ければ省略せずに失敗します。
  - 4機種の実行機に`cc`があることは、[PR #483のCI](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/43040473054)(attempt 1)で確かめました。Linux 2機種は比較が成功し、Mac 2機種は観測器を組む自己検査が成功しました。
- Linuxでは自己検査19件・既存34件(#626の前は33件)の2回・追加25件を必須実行します。手元のLinux x86_64では、2026-11-11に約100秒(自己検査16件の時点)、2026-11-12に約122秒でした。Macでは自己検査19件・既存18件の2回・追加9件を流します。Macの`build`の工程全体は、run 43085911008でx86_64が44分46秒、arm64が28分35秒でした(上限60分)。R4Rの比較だけの時間は、Mac arm64で1回あたり約69秒でした。Mac x86_64の比較だけの時間は未確認です。
- Macでは、旧helperの子にだけ付く`__CF_USER_TEXT_ENCODING`の1項目を、条件をすべて満たすときだけ旧の側から除いて比べます(2026-11-12 02:41の決定)。Rustの側は除きません。条件と記録の行は [testing.md](../../docs/testing.md#r4rの比較) にあります。
- 比べる配置は、一時フォルダの実体のパスに置きます。Macの`/var`は`/private/var`へのリンクで、リンクを含むパスでは旧helperとRustが退避本文を開けずに止まるからです。
- Macの出力先を差し替える実験3件のうち、`test_partial_direct_write_then_two_failures_is_33`だけが、`--version`だけに答える観測器をcpに使います。MacのcpはBSD版で`--version`に答えないからです。ほかの2件は変えていません(1件は本物のcp、1件はcpを使わない)。
- 自己検査が落ちても、後の段(既存の2回・追加の境界・`EAGAIN`の記録)を省かずに流し、最後に終了値1で失敗します。落ちた件の名前と例外の行は、`R4R: 不合格(<段>)`の行に出ます。
- `policy`の`build.py test`は、`quality()`・`r4r_probe()`・`verify_universal()`の接続と、検査用実行物が配布物へ入らないことを確かめます。

R4Rの上記経路はコード上で必須にしました。今回の手元Linux品質検証と、未確認のMac実機・最低OS・最終全回帰テストは区別します。
上のPR用CI(run 43040473054)では、Mac 2機種が比較器の自己検査で落ちました。直した後のrun 43067201954ではMacの比較の本体が流れ、追加の境界の7件が`__CF_USER_TEXT_ENCODING`の差で落ちました。この1項目を除くようにした後のrun 43085911008では、Mac 2機種の`build`が成功しました。記録は [testing.md](../../docs/testing.md#pr用ciの記録run-43040473054) と、その後の2回の節にあります。

## S2Lの必須比較と検査用実行物

#468の`loop-state`の7コマンドは、D2(#542)で製品の登録表へ足しました。D2(#542)から配る実行物に入っていて、`DEV_WORKFLOW_ENGINE=rust`のときの`loop.sh`だけが呼びます。[契約](../../docs/design.md)と [実行手順・件数・時間](../../docs/testing.md)を参照してください。

- `quality()`は、各OSで1回、`check_loop_state_units.py`(Rustテスト61件。D2で1件、環境の組の扱いで3件を足した)と`check_loop_state_mutations.py`(誤りを入れた21種類)を流します。
- D2で、比較器の決定の比較に`locale_coercion`(108組)・`locale_sigpipe`(24組)・`startup_sigpipe`(4組)・`startup_sigxfsz`(4組)を足しました(`decision_groups`)。製品の`loop-state`で比べる入口は`check_loop_state.py --product`です([D2の節](#d2の必須比較製品の実行ファイル))。
- 安全の観測のRustテスト(`safety_tests.rs` の `Fixture`)が試験のrepoを作る git には、後ろの自動の手入れを止める指定を付けます(#517)。手入れが作って消す`.git/objects/maintenance.lock`が、テスト用の監視を作る途中に消えて落ちたためです。記録は[testing.md](../../docs/testing.md)にあります。
- Linux2種・Mac2種の`build`/`reproduce`は、製品用`dev-workflow`・検査用`r4b_contract`・`r4r_contract`と同じ2回のビルドで、検査用`loop_state_fixture`も作ります。
- 各回に`check_loop_state.py --fixture <今回作ったloop_state_fixtureの絶対パス>`と`test_loop_state.py --fixture <同じパス>`を必須実行します。
- Linuxは4本のELFを検査し、各2回のバイト列を比べます。Macも、CPUごとの各2回のバイト列を比べます(#516)。さらに4本を各2回結合・署名し、署名後のバイト列を比べます。
- `verify-universal`は、署名後の同じ`loop_state_fixture`を、Intel・Apple Siliconの両CPUで比べます。専用比較の失敗は工程全体の失敗です。
- 転送用の固定一覧は、`CI_BINARIES`の4本(`dev-workflow`・`r4b_contract`・`r4r_contract`・`loop_state_fixture`)の各2回と`record.json`です。Mac結合後は4本と`record.json`です。
- `package`は製品用だけを配布用へ渡します。`loop_state_fixture`は`native-dist.tar`の5ファイルへ入りません。
- 比較は本家CPython 3.10.11・PyYAML 6.0.3・非rootで行います。件数の欠け・skip・時間切れを成功にしません。
- 自己検査`test_loop_state.py`の27件は、比較器が不一致・外す環境変数の残り・固定名の誤った対応づけを拒否することを確かめます。
- 手元の比較は1回176〜235秒でした。CIの工程の上限(当時の値。`build`120分・`verify-universal`60分)の中で完走するかは未確認です。
- 上限はS2Lで延ばしました。R4Rのpush用のrun 43085900763で、Mac Intelの`build`が48.2分(上限60分)、`verify-universal`が26.6分(上限30分)を使っており、S2Lの比較を足すと超えるおそれが高いためです。[根拠](../../docs/testing.md)を参照してください。

## check_links の必須比較(R4U)

#480の文書のリンク検査の部品は未登録・未配布です。[契約](../../docs/design.md#r4ucheck_linksの文書のリンク検査)と [流し方・件数・時間](../../docs/testing.md#check_links-の比較r4u)を参照してください。

- 比較は、2026-11-12 12:59 の決定のとおり、`build` と `verify-universal` に入れず、必須ジョブ `r4u` で流します(Task 3.1c)。
- 入口は [専用テスト](../crates/cli/tests/check_links.rs)(`harness = false`)です。
  - テストの引数 `--r4u-compare` を受けたときだけ、`check_r4u.py --fixture <今回のテスト実行物>` と `test_r4u.py` を起動します。どちらかの失敗・未実行・時間切れ(全体900秒)でテストが落ちます。
  - 引数が無いとき(ジョブ`quality`の`quality()` が流す、`--r4u-compare` を付けない `cargo test --locked`)は、`R4U の比較は流していない: ` で始まる1行を出して終了0にします。比較の合格には数えません。比較器の結果の行の頭 `R4U の比較: ` とは別の文字列です。
- ジョブ `quality`(#603 の前は `build`)に残るのは、単体テスト(`check_links_units`)と `cargo clippy --all-targets` の検査だけです。`reproduce` と `verify-universal` は R4U を流しません。
- R4U は検査用の実行物を別に作りません。`CI_BINARIES`・`BUILD_FILES`・`UNIVERSAL_FILES` と、配布用の `native-dist.tar` の5ファイルは変わりません。

### ジョブ `r4u` と `build.py r4u`

```sh
python3 -B native/ci/build.py prepare --platform linux-x86_64
python3 -B native/ci/build.py r4u --platform linux-x86_64
```

- `.github/workflows/native.yml` の末尾のジョブ `r4u` は、`build` の後に、`build` と同じ4機種の matrix(`fail-fast` なし)で流れます。上限は30分です。最初の実測(run 43157591744)では、最も長い機械でも3分21秒でした。
- 手順は5つです。checkout・`check_workflow.py`・`actions/setup-python` の 3.10.11 の3つは、`build` と同じです。続けて `build.py prepare --platform <機械>` と `build.py r4u --platform <機械>` を流します。
- `build` の成果物は受け取りません。ジョブの中で、検査対象のテストの実行物を作ります。Mac 共通の実行物を作らないので、`combine` の後のジョブはありません。
- `distribution` は、このジョブの成功も待ちます(#603)。main に保護の設定は無く、PR 用の CI の全ジョブの成功がマージの条件なので、`r4u` の失敗はマージを止めます。
- `build.py r4u` は、`--platform` が必須です。Rust が `1.99.1` で、実行中の Python が CPython 3.10.11 であることを確かめます。どちらかが違えば、比較の前に止まります。
- 確かめた後、その Python を `R4U_PYTHON` に渡して、`cargo test --locked -p dev-workflow-cli --test check_links -- --r4u-compare` を流します。出力先は、作業フォルダの中の一時フォルダです。比較の失敗は工程全体の失敗です。

### `check_workflow.py` と `test_native_ci.py`

- `check_workflow.py` は、次の3つの集合に `r4u` を入れました。
  - `native_build_command` が受け付ける操作の名前。ここから欠けると、ジョブ `r4u` の手順を正しい形の `build.py` の呼び出しとして読めず、`native.yml` の検査で不合格になります。
  - `native_timeouts` のジョブ `r4u` の上限(30分)。上限の違うジョブ `r4u` を拒みます。
  - `comparison_indices` が数える比較の操作。比較の前に、`actions/setup-python` の手順がちょうど1つあることを確かめます。Python 3.10.11 を用意しないジョブ `r4u` を拒みます。
- `native_timeouts` と `comparison_indices` から `r4u` が欠けても、`check_workflow.py` は今の `native.yml` を合格にします。上限の違うジョブ `r4u` や、Python 3.10.11 を用意しないジョブ `r4u` も通してしまいます。この欠けは、`build.py test`(`test_native_ci.py` の `R4UConnectionTests`)が見つけます。
- `build.py` では、操作の選択肢と、`--platform` が要る操作の集合に `r4u` を入れました。
- `scripts/test_native_ci.py` の `R4UConnectionTests` の10件が、次を確かめます。
  - `build.py r4u` が、Rust と Python を確かめてから、その Python を `R4U_PYTHON` に渡して比較を流すこと。違う Rust や Python では比較の前に止まること。比較の失敗が工程の失敗になること。
  - `build.py` の `main` が `r4u` に `--platform` を求め、`r4u` だけを呼ぶこと。操作 `build` と `quality` が、`--r4u-compare` を付けない `cargo test --locked` を流すこと。
  - `native.yml` のジョブ `r4u` が、`build` の後に4機種で、上限30分・5手順の形で流れ、`distribution` の `needs` に入ること(#603)。
  - `check_workflow.py` の3つの集合の `r4u` が、どれも欠かせないこと。1つずつ除いた版で確かめます。操作の名前を除いた版は、今の `native.yml` を不合格にします。上限と比較の操作を除いた版は、壊れた形(上限の違うジョブ `r4u`・Python 3.10.11 を用意しないジョブ `r4u`)を通し、今の版はそれを拒みます。
- `build.py test` は80件です(2026-11-12 の手元の実測。commit 841eb03)。

### `check_r4u.py`

旧版(本家 CPython 3.10.11)・固定期待・Rust の検査用の実行物を比べる比較器です。

| 使い方 | 中身 |
|---|---|
| `--fixture <実行物>` | 必須のケース508件を比べ、ケースの ID ごとの結果と、組ごとの件数を出す |
| `--fixture <実行物> --only <ID>` | 調べるための部分実行。結果を表示し、終了2で終わる(合格にしない) |
| `--measure-cases [--out <ファイル>]` | その OS の旧版で、ケースごとの固定期待(`cases-linux.json` か `cases-macos.json`)を作る |
| `--measure-step2 [--out <ファイル>]` | 呼出履歴を出している間の失敗と SIGINT の部品ごとの表(`step2.json`)を作る |
| `--extract-fixture <ログ…> [--out <ファイル>]` | 比較器が CI のログへ出した旧版の値を取り出す。既定の書き先は `cases-macos.json`。全体の形は新しく書き(既にあれば上書きしない)、足す形は既存の項目を変えずに足りないケースだけを足す |

- 旧版を動かす Python は `R4U_PYTHON`(無ければ PATH の `python3`)です。版と、`pathlib.py`・`posixpath.py`・`genericpath.py` の SHA-256 を出します。本家と違うファイルの欄を含むケースは失敗にします。
- Mac の framework の Python は、起動用のプログラムを通さず、本体を直接起動します。
- 子の環境は、許すものを並べて一から作ります。子の中の環境変数の名前は、共有ライブラリが記録します。余分な変数と欠けた変数は失敗です。
- root では失敗します。開ける fd の上限(soft)が64より小さいときも失敗します。
- その OS の固定期待が無いときと、固定期待に無いケースがあるときは、ほかが全部合格でも不合格です。
  - 固定期待が無いときは全部のケースを、無いケースがあるときはそのケースだけを、旧版で測ります。測った値は区切りの行の間に出すので、`--extract-fixture` で取り出せます。
  - 同じ OS の複数の機械のログを渡すと、機械の欄のほかが同じことを確かめて1つにします。ログは行頭が時刻だけの形で渡します(`gh run view --log` の形は読めません)。
- Mac で行わなくてよいのは、閉じた一覧(`/dev/full` が無い・UTF-8 でない名前を作れない・旧版の試しの書き込みが記録に現れない)のケースだけです。件数と理由を出し、成功に数えません。
- 信号は、共有ライブラリが決まった write の直後に送るか、子の FIFO の待ちを確かめてから送ります(Linux は `/proc/<pid>/wchan`、Mac は `proc_pidinfo` で読むスレッドの状態)。
- FIFO の待ちの途中の SIGINT の7件では、旧版と Rust の呼出履歴の最後のフレームが `pathlib.py` の open の行(`File "pathlib.py", line 1119, in open`)であることも確かめます(Task 3.1b)。

### `test_r4u.py`

`check_r4u.py` の自己検査です。86件です。0件・skip・失敗のどれかがあれば終了1です。
固定名の対応づけ、`Current thread` の形式、部分書き込みの期待、ケースの一覧、未実施の扱い、子の環境の組み立て、旧 Python の確かめを単体で確かめます。
送った時点の確かめ(最後のフレーム)と、固定期待に無いケースの扱い(旧版で測って不合格にすること・既存の項目を変えずに足すこと)も確かめます。
実際の子でも、合格するはずの組が合格し、余計な出力・入力の変更・両側の同じ誤り・時間切れ・記録に現れない検査対象・許さない変数を拒むことを確かめます。
疑似端末の出力を、子が終わった後に書く目印まで読み切ること(目印が出ないか書けなければ不合格)と、捕まえた出力と書き込みの記録が合わないときの失敗の文に、旧版か Rust か・2つの長さ・最初に違う位置を出すことも確かめます(#519)。

### `r4u_write_shim.c`

write(2) の呼び出しを1回ずつ記録し、決めた故障と SIGINT を当てる共有ライブラリです。比較の専用で、製品には入りません。

- 比較器と自己検査が、一時フォルダで `cc -O1 -Wall -Wextra -Werror -fPIC` で組みます。Linux は `-shared`(と `-ldl`)、Mac は `-dynamiclib` です。組めなければ比較全体が失敗です。
- Linux は `LD_PRELOAD`、Mac は `DYLD_INSERT_LIBRARIES` と `__DATA,__interpose` で `write` を置き換えます。旧 Python と Rust の両方へ、同じ形で差し込みます。
- 設定は環境変数で渡します。
  - `R4U_SHIM_LOG`: 記録の書き先です。`fd:<数>` なら受け継いだ fd(パイプ)、ほかはファイルのパス(追記)です。比較器はパイプを使うので、`RLIMIT_FSIZE` の影響を受けません。
  - `R4U_SHIM_RULES`: `;` で区切った規則です。当てる write は、fd ごとの回数(`nth`)か、中身の頭(`prefix`)と何回目か(`occ`)で選びます。
  - 動作は `fail`(失敗)・`short`(途中まで書く)・`sigint`(書いた後に自分へ SIGINT)・`quota`(合計の上限)・`cut`(その位置で切り、その後を失敗にする)・`budget`(上限をまたぐ write だけを失敗にする。`RLIMIT_FSIZE` がこう動く OS のための模擬で、CI の4種はどれも当たらなかった)です。`persist=1` で当て続けます。
- 記録の1行は、1回の write の fd・要求の長さ・戻り値・errno・当てた動作・中身(16進)です。
- プログラムの始まりに、受け継いだ環境変数の名前を1行記録します。値は `__CF_USER_TEXT_ENCODING`・`__PYVENV_LAUNCHER__` だけを記録します。
- exec の連鎖でも記録を続けます(Mac の framework の起動用のプログラムが本体を起動し直すときなど)。
- ファイルへ記録するときは、記録用の fd を200以上へ移します。起動の前に閉じていた fd 0〜2 を使わないためです。

### CI の記録(run 43157591744)

push 用の CI の Native(commit 841eb03)の attempt 2 のジョブ `r4u` の結果です。
attempt 1 は、build (macos-x86_64) の成果物の保存が GitHub 側の通信の失敗(`ENOTFOUND`)で止まりました。失敗したジョブだけを再実行した attempt 2 で、全13ジョブが成功しました。

- Linux 2種は、508件がすべて合格しました(固定期待と比べた507件)。
- Mac 2種は、合格492件・未実施16件・不合格0件でした(固定期待と比べた491件)。未実施は閉じた一覧の2条件だけです(`/dev/full` が無い11件・UTF-8 でない名前を作れない5件)。
- 4種とも、旧版と Rust の試しの書き込みが記録に現れました。自己検査は79件がすべて合格しました。
- ジョブ `build`(#603 で `quality` に分ける前)では比較が流れませんでした(`R4U の比較は流していない: ` の行があり、`R4U の比較: ` の行はありません)。
- ジョブ `r4u` の時間は、最も長い Mac x86_64 でも3分21秒でした(上限30分)。機械ごとの時間は [testing.md](../../docs/testing.md#check_links-の比較r4u) の「R4U の時間の記録」にあります。
- Task 3.1c の前(run 43118591090・commit 5b142a1)は比較が `build` の中で流れ、Mac x86_64 の `build` は43分29秒でした(上限60分)。

## R4D-1の必須比較

#481 の診断の reftable の比較は、build の後の専用ジョブ `r4d1` で流します(#488)。4 機種(Linux 2 種・Mac 2 種)で、`build.py r4d1 --platform <機械>` を流します。
- 通常の `cargo test --locked` では、比較のテストは流れません。`quality()` も比較を流しません。
- `r4d1()` は、`quality()` と同じ環境(`build_environment()`・Python 3.10.11・root 以外)で比較のコマンドを 1 回流します。標準出力は 1 行ずつ CI のログに出します。
- 比較のテストがちょうど 1 件合格したことを確かめます。0 件・飛ばし・別のテストの合格・時間切れは、合格にしません。
- `distribution` は、このジョブの成功も待ちます(#603)。必須 CI の全ジョブの成功を確かめてから merge する決まり([testing.md](../../docs/testing.md#共通の終了値と入出力の検査c0a))があるので、必須です。
  - この決まりは、CI が自動で止めるものではありません。merge の前に、管理担当が `r4d1` を含む全ジョブの成功を確かめます。
- 件数と時間は [testing.md](../../docs/testing.md#r4d-1-の-reftable-の比較) にあります。

## R4D-3の必須比較

#485 の保護記録の形式の検査と参照の解決の比較は、build の後の専用ジョブ `r4d3` で流します。4 機種(Linux 2 種・Mac 2 種)で、`build.py r4d3 --platform <機械>` を流します。
- 通常の `cargo test --locked` では、比較のテストは流れません。`quality()` も比較を流しません。
- `r4d3()` は、`quality()` と同じ環境(`build_environment()`・Python 3.10.11・root 以外)で比較のコマンドを 1 回流します。1 回の上限は 1,800 秒(`R4D3_TIMEOUT`)で、ジョブの上限 30 分が先に効きます。標準出力は 1 行ずつ CI のログに出します。
- 比較のテストがちょうど 1 件合格したことを確かめます。0 件・飛ばし・別のテストの合格・時間切れは、合格にしません。
- `build.py` が控えるのは cargo test の標準出力だけです。比較器の自己検査の行(標準エラー)は、比較のテスト(`tests/diagnostic_state.rs`)が確かめます。
- 比較器は `native/ci/check_diagnostic_state.py`、その自己検査は `native/ci/test_diagnostic_state.py` です。自己検査は、印の環境変数 `R4D3_NO_SELFTEST` が無いときの `--compare` の中で流れます。
- Mac で、本物の `take` の組(T)に要る bash・git の版と GNU の `stat`・`find`・`grep` が足りなければ、`R4D-3 作れなかった入力: T(darwin・<足りない物>)` の行が出ます。その行の名前は PR の本文に書きます。
- `distribution` は、このジョブの成功も待ちます(#603)。merge の前に、管理担当が `r4d3` を含む全ジョブの成功を確かめます。
- `check_workflow.py` は、`build.py r4d3` のコマンド・必須のジョブ・上限 30 分(`R4D3_TIMEOUTS`)・比較の前の Python 3.10.11 を確かめます。`test_native_ci.py` の `R4D3Tests` は、ジョブの形・上限・要約の行の確かめ・`main()` の呼び分けを確かめます。
- 件数と時間は [testing.md](../../docs/testing.md#r4d-3-の保護記録と参照の比較) にあります。

## R4D-2の必須比較

#484 の診断の厳密な JSON・base64・確認用の値・応答の符号化と上限付きの読み取り(`Reader`)の比較は、build の後の専用ジョブ `r4d2` で流します。4 機種(Linux 2 種・Mac 2 種)で、`build.py r4d2 --platform <機械>` を流します。
- 通常の `cargo test --locked` では、比較のテストは流れません。`quality()` も比較を流しません。
- `r4d2()` は、`quality()` と同じ環境(`build_environment()`・Python 3.10.11・root 以外)で比較のコマンドを 1 回流します。標準出力は 1 行ずつ CI のログに出します。上限は 1,800 秒(`R4D2_TIMEOUT`)で、CI ではジョブの上限 30 分が先に効きます。
- 比較のテストがちょうど 1 件合格したことを確かめます。0 件・飛ばし・別のテストの合格・時間切れは、合格にしません。比較のテストが起動する R10 の子(自分の実行物)の標準出力は、比較のテストが受け止めるので、`test result:` の行は 1 行です。
- 比較のテストの実行物を 1 回作り、比較を 1 回だけ流します(#516 の決まりと同じ)。
- `distribution` は、このジョブの成功も待ちます(#603)。merge の前に、管理担当が `r4d2` を含む全ジョブの成功を確かめます。
- 件数と時間は [testing.md](../../docs/testing.md#r4d-2-の-json-と-reader-の比較) にあります。

## R4D-2bの必須比較

#541 の診断の子の監督と応答の送出の比較は、build の後の専用ジョブ `r4d2b` で流します。4 機種(Linux 2 種・Mac 2 種)で、`build.py r4d2b --platform <機械>` を流します。
- 通常の `cargo test --locked` では、比較は流れません。`quality()` も比較を流しません。
- 比較器は `check_diagnostic_supervise.py`、自己検査は `test_diagnostic_supervise.py`、検査用の C のプログラムは `r4d2b_probe.c` です。比較器が、始めに自己検査を流し、`cc` で C のプログラムを組みます。
- `r4d2b()` は、`R4D-2b の比較: 入力 <件数> 件・不一致 0 件・<秒> 秒` の行がちょうど 1 行あることを確かめます。0 件・不一致・一部だけの実行・時間切れは、合格にしません。
- 上限は 1,800 秒(`R4D2B_TIMEOUT`)で、CI ではジョブの上限 30 分が先に効きます。
- `distribution` は、このジョブの成功も待ちます(#603)。merge の前に、管理担当が `r4d2b` を含む全ジョブの成功を確かめます。
- 件数と時間は [testing.md](../../docs/testing.md#r4d-2b-の子の監督と送出の比較) にあります。

## R4D-3bの必須比較

#544 の保護記録の結び付けと専用の管理領域の比較は、build の後の専用ジョブ `r4d3b` で流します。4 機種(Linux 2 種・Mac 2 種)で、`build.py r4d3b --platform <機械>` を流します。
- 通常の `cargo test --locked` では、比較は流れません。`quality()` も比較を流しません。
- 比較器は `check_diagnostic_private.py`、自己検査は `test_diagnostic_private.py`、検査用の Git は `r4d3b_git.c` です。比較器が、始めに自己検査を流し、`cc` で検査用の Git を組みます。
- Mac では、`r4d3b()` が bash と GNU の道具を用意し(arm64 は `brew install`、Intel は `mac-tools` の成果物。#569)、`s3d_ci.environment()` の `PATH` を使います。本物の `take` が、新しい bash と GNU の道具を使うためです。`git` の実体が、入れる前と違えば失敗にします。
- `r4d3b()` は、`R4D-3b の比較: 入力 <件数> 件・不一致 0 件・<秒> 秒` の行がちょうど 1 行あることを確かめます。0 件・不一致・一部だけの実行・時間切れは、合格にしません。
- 比較のコマンドの上限は 1,800 秒(`R4D3B_TIMEOUT`)、ジョブの上限は 30 分です。ジョブの上限が先に効きます。
- ジョブの上限は、Intel の Mac で brew が部品をソースから組むのに約 24 分かかったため、一時 60 分でした。#569 で道具の準備を 1 回にまとめ、30 分に戻しました。
- 比較器は、実 HOME の下に新しいフォルダを 1 つ作り、終わりに消します。
- `distribution` は、このジョブの成功も待ちます(#603)。merge の前に、管理担当が `r4d3b` を含む全ジョブの成功を確かめます。
- 件数と時間は [testing.md](../../docs/testing.md#r4d-3b-の結び付けと専用の管理領域の比較) にあります。

## R4D-4の必須比較

#486 の除外の計画の比較は、build の後の専用ジョブ `r4d4` で流します。4 機種(Linux 2 種・Mac 2 種)で、`build.py r4d4 --platform <機械>` を流します。
- 通常の `cargo test --locked` では、比較は流れません。`quality()` も比較を流しません。
- 比較器は `check_diagnostic_plan.py`、自己検査は `test_diagnostic_plan.py` です。材料と検査用の Git は、R4D-3b の `check_diagnostic_private.py` と `r4d3b_git.c` を使います。
- Mac の道具の用意は、`prepare_r4d3b()` を呼びます(arm64 は `brew install`、Intel は `mac-tools` の成果物。#569)。旧版が YAML を読むので、`prepare` が入れる `requirements-dev.txt` の依存も要ります。
- `r4d4()` は、`R4D-4 の比較: 入力 <件数> 件・不一致 0 件・<秒> 秒` の行がちょうど 1 行あることを確かめます。0 件・不一致・一部だけの実行・時間切れは、合格にしません。
- 比較のコマンドの上限は 2,700 秒(`R4D4_TIMEOUT`)、ジョブの上限は 90 分です。
- 比較器は、実 HOME の下に新しいフォルダを 1 つ作り、終わりに消します。
- `distribution` は、このジョブの成功も待ちます(#603)。merge の前に、管理担当が `r4d4` を含む全ジョブの成功を確かめます。
- 件数と時間は [testing.md](../../docs/testing.md#r4d-4-の除外の計画の比較) にあります。

## R4D-5の必須比較

#487 の観測と入口の比較は、build の後の専用ジョブ `r4d5` で流します。4 機種(Linux 2 種・Mac 2 種)で、`build.py r4d5 --platform <機械>` を流します。

- 通常の `cargo test --locked` では、比較は流れません。`quality()` も比較を流しません。
- 比較器は `check_diagnostic_views.py`、自己検査は `test_diagnostic_views.py`、検査用の Git は `r4d5_git.c` です。材料は、R4D-3b と R4D-4 の比較器の物を使います。
- Linux では `r4d5_strace()` が、`strace` が無ければ入れ、1 回記録できることを確かめます。Mac の道具の用意は、`prepare_r4d3b()` を呼びます(arm64 は `brew install`、Intel は `mac-tools` の成果物。#569)。
- `r4d5()` は、`R4D-5 の比較: 入力 <件数> 件・不一致 0 件・<秒> 秒` の行がちょうど 1 行あることを確かめます。0 件・不一致・一部だけの実行・時間切れは、合格にしません。
- 比較のコマンドの上限は 3,600 秒(`R4D5_TIMEOUT`)、ジョブの上限は 90 分です。
- 比較器は、実 HOME の下に新しいフォルダを 1 つ作り、終わりに消します。
- `distribution` は、このジョブの成功も待ちます(#603)。merge の前に、管理担当が `r4d5` を含む全ジョブの成功を確かめます。
- 件数と時間は [testing.md](../../docs/testing.md#r4d-5-の観測と入口の比較) にあります。

## R4Gの必須比較と検査用実行物

#479の3コマンド(pending-implementation・reviews-dir・implementation-git)は未登録・未配布です。契約と決定済みの差は #479 と `native/ci/r4g_fixtures/decided-differences.json` にあります。
比較(`check_r4g.py`)は、`build`と`verify-universal`では流しません。別の2つのジョブ`r4g`・`r4g-universal`で流します(2026-11-12 12:59の決定)。

```sh
python3 -B native/ci/build.py r4g --platform linux-x86_64
python3 -B native/ci/build.py r4g-universal --platform macos-arm64
```

- `quality()`は通常のCargo検査に加え、`cargo test --locked -p dev-workflow-cli --example r4g_contract`を実行します。R4Gのほかの分は、`quality`が流すこの単体検査と、`build`が作る`r4g_contract`だけです(#603の前は、どちらも`build`)。
- Linux2種・Mac2種の`build`/`reproduce`は、`r4g_contract`を`CI_BINARIES`の1つとして各2回作り、tarに入れます。転送の一覧(`BUILD_FILES`・`UNIVERSAL_FILES`)にも入ります。ELFの検査・バイト列の比較・Macの結合と署名は、[R4Bの節](#r4bの必須比較と検査用実行物)にまとめてあります。
- `r4g`: `build`の後に4機種で流します。`build`のtarを受け取り、2回のビルドの`r4g_contract`が同じことを`cmp`で確かめてから、`1/`で`check_r4g.py --fixture <受け取ったr4g_contractの絶対パス>`を流します(`r4g_probe()`。2回目の比較は#516でやめました)。
- `r4g-universal`: `combine`の後にMac2機種で流します。署名後のtarを受け取り、`r4g_contract`の署名と2種類のCPUを確かめてから比較します。Linuxの名前を渡すと失敗します。
- 2つのジョブは、`prepare`でRustと開発依存を用意し(受け取ったtarの記録を照らすときにRustの版を読むため)、tarを受け取ってから比較します。比較の失敗は工程全体の失敗です。
- `distribution`の`needs`の末尾に`r4g`と`r4g-universal`を足しました。R4Gの比較が落ちたら配布のtarを作りません(R4B・R4Rと同じ)。
- `check_workflow.py`は、`native.yml`に必須のジョブ(`REQUIRED_NATIVE_JOBS`)と、2つのジョブの`build.py`の工程と機種(`R4G_JOBS`。`r4g`は4機種・`r4g-universal`はMac2機種)を確かめます。
- Linuxの`r4g`は、始めに(`prepare_r4g_linux()`)straceが無ければ`apt-get`で入れ、GitHubのUbuntu 24.04がAppArmorで止めている利用者の名前空間を`sysctl`で許します(/proc を隠す組が使う)。`prepare`・`build`・`reproduce`・`distribution`では行いません。Linuxの`r4g_probe()`は`--require-strace --require-userns`を付け、straceの記録の比較と名前空間を必須にします。手元の名前空間を作れない機械では`--require-userns`を付けずに流し、その組を「未実施」と記録します(合格の件数に数えません)。
- `r4g_probe()`は、短い一時フォルダ(`/tmp/r4g…`)を`TMPDIR`に渡します。既存テストが一時フォルダの下に作るAF_UNIXのソケットのパスは、Macで103バイトまでです(Linuxは107)。Macの既定の`TMPDIR`では超えるので、比較器が始めに止まります。1回の上限は3600秒です(`R4G_TIMEOUT`)。
- `package`は製品用のLinux2本とMac1本だけを配布用へ渡します。`r4g_contract`は`native-dist.tar`の5ファイルへ入りません。
- Linuxだけの組: `/dev/full`の出力先・pipeの大きさの指定・/procを読む観測・/procを隠す組。Macではこれらを「未実施」と記録し、最後の行に`未実施 N 件`として出します。
- reviews-dirの4節は、道具の版の基準(bash 5.2.21・coreutils 9.4・findutils 4.9.0・sed 4.9。2026-11-12 00:35の決定)がある機械だけで流します。Ubuntu 24.04の実行機は基準と同じ版です。Macは基準の版が無いので、4節を「未実施」と記録します。Linuxで版が違えば失敗にします。
- reviews-dirの信号の比較は、Linuxでは`/proc/<pid>/wchan`でシェルと群の全員が待つ呼出しの中にいるのを確かめてから信号を送ります。Mac(とLinux以外)は読めないので0.5秒待つだけです。Macではreviews-dirの節は未実施ですが、implementation-gitの信号の組でも使い、0.5秒待つだけです。基準の道具を用意したMacでreviews-dirを流して揺れたときは、落ちた組の群の状態(比較器が添える)を記録し、Linuxの結果を正とします。
- reviews-dirは、呼出元が旧スクリプトの変数と同じ名前をexportしたときに旧bashが子へ渡す値も再現し、比較します(2026-11-12 14:24の決定4。名前の一覧は`check_r4g.py`の`REVIEWS_SCRIPT_NAMES`)。
- 比較はPython3.10.11・非rootで行います。

ジョブの上限(`check_workflow.py`の`R4G_TIMEOUTS`)は、`r4g`が60分、`r4g-universal`が30分です。理由は次の実測と見込みです。

- 手元の測定(Linux x86_64の容器、2026-11-12): 16 CPUで1回あたり約620〜700秒でした。CPUを2つに絞った回と4つに絞った回を同時に流すと、976秒と983秒でした(どちらも合格190件)。
- 1回のうち約181秒は時計で決まります(本物の期限 Git 30秒・事前検査120秒を旧版とRustの両方で待つ分と、本物の時計の上限の節)。
- `r4g`(2回): Linuxは1回約17〜20分と見込みます(GitHubの実行機を手元の2〜4 CPUの1〜1.2倍と見る。未確認の推測)。2回で約34〜40分、`prepare`とstraceの用意に約3分を足して約37〜43分です。上限の2割を残すと約54分になるので、60分にしました。比較は#516で1回になりましたが、上限は2回の時の値のままです。
- Macはreviews-dirの4節とLinuxだけの組が無く、1回あたり約11〜15分と見込みます(Mac Intelは時計で決まらない分を手元の1.55倍と見る。R4BのMac Intelの実測838秒と手元の約9分から)。2回で約22〜30分、`prepare`に約5分を足して約27〜35分で、60分に収まります(比較は#516で1回になりました)。
- `r4g-universal`(1回): Mac Intelで約11〜15分と`prepare`の約5分で約16〜20分です。2割を残すと約25分になるので、30分にしました。
- 4機種と署名後のMacのCIでの時間と成功は未確認です。最初のCIで実測して記録します。

`policy`の`build.py test`は、`quality()`の単体検査・`r4g_probe()`(Linuxの`--require-strace --require-userns`・短い`TMPDIR`・上限)・`r4g`と`r4g-universal`の流れ(4機種・2本の一致の確かめと1回目の比較〈#516〉・署名とCPUの確かめ・Linuxの準備はこの2つだけ)・`build`と`verify-universal`が比較を流さないこと・ワークフローの2つのジョブの形と上限・`distribution`の`needs`・必須のジョブの一覧と機種の確かめ・検査用実行物が配布物へ入らないことを確かめます。

R4Gの上記経路はコード上で必須にしました。今回の手元Linux品質検証と、未確認の4機種CI・Mac実機・最低OS・最終全回帰テストは区別します。

## ワークフローの検査

`.github/workflows/` の全 `*.yml`・`*.yaml` を検査します。
標準ライブラリで曖昧さなく読むため、YAML のうち JSON と共通の書き方だけを使います。
通常の YAML のブロック表記・アンカーなどは検査不能として失敗させます。
JSON の重複キーも拒否します。新しい CI も同じ形式で追加してください。

- イベントは `pull_request`・`push`・`workflow_dispatch` の 3 つです。
  - push 用は main だけで流れます。作業ブランチへ送っても流れません。
  - pull_request 用は PR ごとに流れます。同じ PR に新しい SHA が来ると、古い SHA の流れを打ち切ります(`concurrency`。同じ組の流れを 1 本に絞る設定)。
  - main の push 用と、手で起動した流れは、打ち切りません。
  - `check_workflow.py` は、`push` と `concurrency` を決めた 1 つの形だけ許します。どのワークフローも、この `concurrency` を必ず持ちます(無いと拒みます)。
    - `push` は `branches: ["main"]` だけです。
    - `concurrency` は `check_workflow.py` の `CONCURRENCY` と同じ字面だけです。組の名前は、ワークフローの名前・イベントの種類・PR の番号か run の番号です。
  - 作業ブランチでは push 用の CI が流れません。PR の本文に書く CI の値は、PR の先頭の SHA の pull_request 用の run から取ります。
  - 打ち切られた run の結果は `cancelled` になります。merge の条件には、PR の先頭の SHA の、打ち切られていない run の最新の attempt(やり直しの回)だけを数えます。打ち切られた run は、SHA に関係なく数えません(同じ SHA のまま PR を閉じて開き直すと、先頭の SHA にも打ち切られた run が残ります)。
  - 古い SHA の pull_request 用の run は、やり直し(re-run)しません。やり直すと同じ組に入り、動いている先頭の SHA の run を打ち切るためです。やり直すのは、PR の先頭の SHA の run だけです。
  - ワークフローの名前を重ねません。組の名前に入るため、重なると同じ PR の 2 本が互いを打ち切ります。`check_workflow.py` が拒みます。
  - `name` は、書くなら空でない文字列だけです。
- 権限は `contents: read` だけです。秘密情報・書き込み権限・キャッシュを渡しません。
- checkout は PR のソース SHA とリポジトリを明示します。`persist-credentials: false` を必須にします。
- 各 job は checkout の直後に `check_workflow.py` を呼びます。
- 旧版との比較を行う工程は、その検査の後、比較の前に `actions/setup-python` で Python 3.10.11 を用意します。指定は `python-version` だけとし、キャッシュは追加しません。
- `run` は `native/ci/` のスクリプト 1 本を呼ぶだけです。ビルド設定は書きません。
  - 例外は 2 行だけです。1 つ目は、段階 0b(#443)の配布の確かめの 1 行 `python3 -B scripts/check_dist_launch.py --root .` です。配布 commit の浅い clone で、配った入口を起動します。`native/` の外に置くのは、0b で `native/`(ソース入力)を変えないためです。2 つ目は `python3 -B scripts/test_loop_permission_shell.py` で、許可の判定の読み方を、その機械の `bash` と比べます。どちらも、字面が少しでも違えば拒みます。
- Mac の 2 種類の実行確認が成功するまで、配布用 tar を作りません。

外部 Action は 2026-11-08 に `gh api` でタグを解決しました。
採用した SHA の commit API と、その SHA の `action.yml` が存在することも確認しました。

| Action | タグ | 確認した commit SHA |
|---|---|---|
| `actions/checkout` | `v4` | `11d5960a326750d5838078e36cf38b85af677262` |
| `actions/upload-artifact` | `v4` | `ea165f8d65b6e75b540449e92b4886f43607fa02` |
| `actions/download-artifact` | `v4` | `d3f86a106a0bac45b974a628896c90dbdf5c8093` |
| `actions/setup-python` | `v7.1.0` | `6d4fd22b20465ccc0f7354476588e8df7c9ca0e0` |

Python 3.10.11 は [公式の配布物](https://github.com/actions/python-versions/releases/tag/3.10.11-11114431484)に Linux 24.04 の x64・arm64 と Darwin の x64・arm64 がそろいます。
製品の Python 3.10 以上という下限は変えません。

確認に使う API は `repos/actions/<名前>/commits/<タグ>`、`repos/actions/<名前>/commits/<SHA>`、
`repos/actions/<名前>/contents/action.yml?ref=<SHA>` です。
更新するときは 3 つを確認してから `check_workflow.py` の記録とワークフローを同時に変えます。

## R4Eの必須比較と検査用実行物

#482の部品(Markdownの表をXLSXにする旧版のスクリプトの移植)は未登録・未配布です。検査用の入口は`r4e_contract`(cargoのexample)です。
比較(`check_r4e.py`)は、`build`と`verify-universal`では流しません。別の2つのジョブ`r4e`・`r4e-universal`で流します。

```sh
python3 -B native/ci/build.py r4e --platform linux-x86_64
python3 -B native/ci/build.py r4e-universal --platform macos-arm64
```

- `quality()`は通常のCargo検査に加え、`cargo test --locked -p dev-workflow-cli --example r4e_contract`を実行します。
- Linux2種・Mac2種の`build`/`reproduce`は、`r4e_contract`を`CI_BINARIES`の1つとして各2回作ります。
  - Linuxでは静的なELFかを検査し、2本のバイト列を比べます。
  - Macでは`reproduce`がCPUごとの2本のバイト列を比べ(#516)、`combine`が2回分を結合・署名し、署名後のバイト列を比べます。`verify-universal`は署名と2種類のCPUを確かめます。
  - 転送の一覧(`BUILD_FILES`・`UNIVERSAL_FILES`)にも入ります。欠落・余分なファイル・ハッシュや権限の違いを拒否します。
- `r4e`: `build`の後に4機種で流します。`build`のtarを受け取り、2回のビルドの`r4e_contract`が同じことを`cmp`で確かめてから、`1/`で比較します(2回目の比較は#516でやめました)。
- `r4e-universal`: `combine`の後にMac2機種で流します。署名後のtarを受け取り、`r4e_contract`の署名と2種類のCPUを確かめてから比較します。Linuxの名前を渡すと失敗します。
- 2つのジョブの工程全体の上限は、どちらも30分です。
- 2つのジョブは、次の順に進めます。
  1. `prepare`でRustと開発依存を用意します。受け取ったtarの記録を照らすときに、Rustの版を読むためです。
  2. Linuxでは`sudo apt-get update`と`sudo apt-get install -y strace`の後、`strace -f -e trace=execve -o <一時のファイル> /bin/true`を流します。`execve`の行がちょうど1行でなければ止めます。比較器もLinuxでは`strace`を必須にしています。
  3. 実行中のPythonがCPython 3.10.11かを確かめます。違えば止めます。
  4. 作業用の一時フォルダに、旧版用のvenv(Pythonの部品を分ける環境)を作ります。部品は`pip install --no-deps --require-hashes -r native/ci/r4e-requirements.txt`で入れます(openpyxl 3.1.5・et_xmlfile 2.0.0。lxmlは入れません)。
  5. `check_r4e.py --fixture <受け取ったr4e_contractの絶対パス> --legacy-python <venvのpython> --temp-parent <作業用の一時フォルダ>`を流します。最後の行(`合格: <件数> 件(未実施 <件数> 件)/ <秒> 秒`)がCIの記録に残ります。比較の失敗は工程全体の失敗です。
- 比較はPython3.10系・非rootで行います。
- `package`は製品用のLinux2本とMac1本だけを配布用へ渡します。`r4e_contract`は`native-dist.tar`の5ファイルへ入りません。
- `distribution`の`needs`の末尾に`r4e`と`r4e-universal`を足しました。R4Eの比較が落ちたら配布物を作りません(R4B・R4Rと同じ)。
- `check_workflow.py`は、`native.yml`だけに必須のジョブの検査(`REQUIRED_NATIVE_JOBS`の7つ)を当てます。ジョブを足すときは、この一覧の末尾へ足します。
- `check_r4e.py`は、Linuxだけのケース24件(`LINUX_ONLY_CASES`)と、Linuxだけの固定期待(`LINUX_ONLY_FIXED`)を固定します。`cases.json`の`linux_only`がこれと違えば、LinuxでもMacでも失敗です。

別のジョブにした理由は、時間の予算です(2026-11-12の管理担当の決定)。

- main 942a4deのpushのCI(run 43114316373)で、Mac Intelの`build`は47分10秒(上限60分)でした。`verify-universal`は16分43秒(上限30分)でした。
- `build`の内訳は、`check_r4b.py`が1回約13分50秒(2回で約27分40秒)、`check_r4r.py`が1回約54秒、品質の検査が約10分でした。
- 上限の2割を残す予算では、`build`にR4Eの比較を足せる時間は約50秒しかありません。
- R4Eの比較は、手元のLinux x86_64で1回約40〜70秒です。`build`で2回・`verify-universal`で1回流す形は収まりません。
- 別のジョブにした後も残る分は、`r4e_contract`のreleaseビルド2回とexampleの単体検査です。releaseビルドは`build`(操作`build-only`)、単体検査は`quality`が流します(#603の前は、どちらも`build`)。この分は、手元のLinux x86_64で約25秒増えました(releaseビルド1回あたり約8秒、exampleの単体検査約9秒)。Mac Intelでの増え方は未確認です。

4機種と署名後のMacのCIでの成功は未確認です。

## S3I-Aの必須比較と検査専用入口

- 比較器`check_implement_guard.py`は、新しい2つのジョブ`implement-guard`(`build`の後・4機種)と`implement-guard-universal`(`combine`の後・Mac2機種)で流します。`build`と`verify-universal`では流しません(2026-11-12 12:59の決定)。
- 4機種と署名後のMacのCIでの成功は未確認です。

比較はPython3.10系・root以外の利用者で行い、Cコンパイラ(`cc`)を要ります。#474の部品(`implement-guard.sh`のGitを使わない部分の移植)は未登録・未配布です。検査専用入口は`implement_guard_contract`(cargoのexample)です。[契約](../../docs/design.md#implement-guardのgitを呼ばない3コマンドと記録の読み取りs3i-a)と [実行手順・件数](../../docs/testing.md#s3i-aの比較)を参照してください。

- `quality()`は通常のCargo検査に加え、`cargo test --locked -p dev-workflow-cli --example implement_guard_contract`を実行します。Macでは、この単体テストがerrnoの文を全番号と表の外の1000で`os.strerror`と照らします。
- Linux2種・Mac2種の`build`/`reproduce`は、`implement_guard_contract`を`CI_BINARIES`の1つとして各2回作ります。
  - Linuxでは、静的にリンクした実行ファイル(ELF。共有ライブラリを読まない形)かを検査し、2本のバイト列を比べます。
  - Macでは`reproduce`がCPUごとの2本のバイト列を比べ(#516)、`combine`が2回分を結合・署名し、署名後のバイト列を比べます。`verify-universal`は署名と2種類のCPUを確かめます。
  - 転送の一覧(`BUILD_FILES`・`UNIVERSAL_FILES`)にも入ります。
- `implement-guard`: `build`のtarを受け取り、1本目の`implement_guard_contract`で比較器を流します。2本が同じバイト列であることは、比較の前にこのジョブが`cmp`で確かめます(#516。`reproduce`も4機種で確かめます)。範囲はLinuxが`full`、Macが`mac`です(比較器が機械で決めます)。
- `implement-guard-universal`: 署名と2種類のCPUを確かめてから、範囲`signed`で比較器を流します。Linuxの名前を渡すと失敗します。
- 起動の記録の確かめ: Linuxでは`strace`(プロセスの起動〈`execve`〉を記録する道具。ptraceという仕組みを使う)で、Rustの入口が`cp`のほかを起動しないことを確かめます。CIでは`strace`を入れません。実行機に無いかptraceが使えなければ、比較器はその確かめを未実施と記録します。
- `/dev/null`を開けない起動: 利用者の名前空間(`unshare -U -m`。権限なしで、そのプロセスだけのファイルの見え方を作る仕組み)を作れる機械だけで流します。作れなければ、比較器が未実施と記録します。
- 詰めたFIFOの信号: 段の始めに1回だけ、書き込みで止まったことを`/proc`から見分けられるかを試します。
  - 見分け方は、状態が`S`・syscallの番号が機械のwrite(x86_64は1、aarch64は64)・そのfdが詰めたFIFOを指す・`wchan`がパイプへの書き込みで待つ関数の名前(`pipe_write`・`anon_pipe_write`・`fifo_pipe_write`)のどれか、のすべてです。後の2つの名前は、新しいカーネルの名前への読み替えです(推測)。
  - `wchan`は、コンパイラが付ける`.`から後ろの接尾辞(例: `pipe_write.isra.0`)を落として比べます。名前の集合と接尾辞の扱いは、2026-11-19 03:44の管理担当の判断(Issue #474の追加修正記録)によります。
  - 書かせてから10秒の中で見分けられなければ失敗にし、段のケースを流しません。問題の文に、最後に読んだ`stat`・`syscall`・`wchan`の値を出します。
  - writeの番号を持たないLinux(CIに無い機械)と、Linuxでない機械だけは、未実施と記録します。
  - aarch64の見分け方は、単体の自己検査でだけ確かめました。
- strace と名前空間の試しは、20秒で終わらないか、起動できなければ未実施と記録します。使えない機械で長く止まらないようにするためです。
- 比較器は、範囲ごとのケースの一覧(群ごとの件数とラベルの一覧のsha256。`implement_guard_fixtures/case_lists.json`)と、Linuxではerrnoの文の表(`gen_strerror.py --check`)も照らします。
- 上限は`implement-guard`が45分、`implement-guard-universal`が20分です。手元の所要時間の2倍以上にしました。`build`と`verify-universal`の上限は変えていません。
  - 手元(基準の容器・Linux x86_64・2026-11-12)の範囲`full`は、実装担当の回で700秒と727秒、管理担当の検証の回(commit `c4ded694`)で532秒でした(比較器の自己検査と旧selftestの2通りを含みます。実装担当の回は、ほかの検査と同時に流しました)。
  - CIの直しの後(2026-11-13・実装担当の回)の範囲`full`は、554秒でした(比較器の自己検査23件と、Pythonで書く記録の段を含みます)。
  - 詰めたFIFOの段の見分け方の直しの後(2026-11-19・実装担当の回)の範囲`full`は、650.6秒でした(比較器の自己検査38件・31.0秒と、詰めたFIFOの段の48件・49.1秒を含みます)。
  - 45分(2700秒)は、最も長い727秒の約3.7倍で、2倍以上の目安を満たします。
  - 範囲`signed`は、実装担当の回(2026-11-13)で25秒でした(比較器の自己検査23件を含みます)。20分は、その2倍以上です。
  - CIの4機種とMacでの時間は未確認です。
- `package`は製品用のLinux2本とMac1本だけを配布用へ渡します。`implement_guard_contract`は`native-dist.tar`の5ファイルへ入りません。
- `distribution`の`needs`に2つのジョブを足しました。全ジョブの成功がマージの条件なので、2つのジョブも必須です。`check_workflow.py`の`REQUIRED_NATIVE_JOBS`・`COMPARISON_JOBS`(R4Eと共通の比較のジョブの一覧)が、ジョブ・工程・機種・`needs`を確かめます。
- 取り込みの後(main d63703f。R4E #482 を含む)は、`REQUIRED_NATIVE_JOBS`が11個です。`COMPARISON_JOBS`は、`r4e`・`r4e-universal`の`needs`(`build`・`combine`)も確かめます。

CIのジョブの手元での再現(リポジトリ直下):

```sh
python3 -B native/ci/build.py implement-guard --platform linux-x86_64
python3 -B native/ci/build.py implement-guard-universal --platform macos-arm64
```

次の2つはCIでは流しません。旧版か道具の版が変わったときに、手元の基準の容器で流します。

```sh
python3 -B native/ci/implement_guard_measure.py --check   # 旧版の測定の照らし(値を省くと implement_guard_fixtures/expected_old.json)
python3 -B native/ci/implement_guard_mutations.py         # Rust のソースへの変異の確かめ
```

## S3I-Bの必須比較と検査専用入口

- 比較器`check_implement_guard_take.py`は、新しい2つの必須ジョブ`implement-guard-take`(`build`の後・4機種)と`implement-guard-take-universal`(`combine`の後・Mac2機種)で流します。`build`と`verify-universal`では流しません(2026-11-12 12:59の決定)。
- #475の`take`は開発用で、未登録・未配布です。検査専用入口は、S3I-Aと同じ`implement_guard_contract`です。新しい実行物は増やしていません。
- CIでの成功と所要時間は未確認です。

比較はPython3.10系・root以外の利用者で行い、Cコンパイラ(`cc`)が要ります。[契約](../../docs/design.md#implement-guardのtakes3i-b)と [実行手順・件数](../../docs/testing.md#s3i-bの比較)を参照してください。

- `implement-guard-take`: `build`のtarを受け取り、2本の`implement_guard_contract`が同じバイト列かを`cmp`で確かめてから、1本目で比較します。範囲はLinuxが`full`、Macが`mac`です。
  - Linuxでは`--require-strace`を付けます。`strace`(プロセスの起動を記録する道具)が使えなければ失敗にします。
- `implement-guard-take-universal`: 署名と2種類のCPUを確かめてから、範囲`signed`(3件)で流します。Linuxの名前を渡すと失敗します。
- どの範囲でも、始めに比較器の自己検査(`test_implement_guard_take.py`。77件)を流します。失敗か0件なら不合格です。
- `hang_report.py`は、`take`が時間切れになったときなどに、どこで止まったかの記録を不合格の文に足します(#589)。合否は決めません。
- 観測器`implement_guard_take_observer.py`は、gitとcpの起動を記録する小さなCのプログラムを作ります。記録した後に、本物のgitかcpを動かします。信号の比較では、起動の直前で止める役も持ちます。
- 上限は、ジョブが`implement-guard-take`60分・`implement-guard-take-universal`20分です。比較1回は3000秒(`build.py`の`IMPLEMENT_GUARD_TAKE_TIMEOUT`)で、ジョブの60分より先に効きます。
  - 根拠は、手元の基準の容器(Linux x86_64・範囲`full`)の実測984〜1,161秒です(2026-12-25)。3000秒は、長いほうの約2.6倍です。#580で件を足した後は1,352秒です(2026-12-30。ほかの検査と同時に流した回。841件のとき)。3000秒は約2.2倍なので、上限は変えません。その後に39件を足しました。足した39件とリンクの19件の合わせて58件は、単独で80秒です。
- `distribution`の`needs`の末尾に2つのジョブを足しました。main `7937d33`を取り込んだ後の`check_workflow.py`の`REQUIRED_NATIVE_JOBS`は32個、`r4q`の入ったmain `6b0c936`を取り込んだ後は33個です。`IMPLEMENT_GUARD_TAKE_JOBS`が、機種・工程・`needs`を確かめます。
- `implement_guard_contract`は、`native-dist.tar`の5ファイルへ入りません。

CIのジョブの手元での再現(リポジトリ直下):

```sh
python3 -B native/ci/build.py implement-guard-take --platform linux-x86_64
python3 -B native/ci/build.py implement-guard-take-universal --platform macos-arm64
```

次はCIでは流しません。旧版か道具の版が変わったときに、手元の基準の容器で流します。

```sh
python3 -B native/ci/implement_guard_measure.py --check-take                                   # 旧版の故障と記録の測定の照らし
python3 -B native/ci/implement_guard_measure.py --check-take-signals --rust-test-binary <単体テストの実行物>   # 旧版の信号の測定の照らし
python3 -B native/ci/implement_guard_mutations.py --only t-digest                               # Rust のソースをわざと壊す確かめ(名前を 1 つずつ)
```

## S3I-Cの必須比較と検査専用入口

- 比較器`check_implement_guard_compare.py`は、2つの必須ジョブ`implement-guard-compare`(`build`の後・4機種)と`implement-guard-compare-universal`(`combine`の後・Mac2機種)で流します。`build`と`verify-universal`では流しません(2026-11-12 12:59の決定)。
- #476の`config-check`と`compare`の照合、#579(S3I-C2)の`compare`の取り直しと判定は開発用で、未登録・未配布です。検査専用入口は、S3I-Aと同じ`implement_guard_contract`です。
- S3I-C2(#579)は、同じ比較器と同じジョブに群を足しました。ジョブの数と上限は変えていません。

比較はPython3.10系・root以外の利用者で行い、Cコンパイラ(`cc`)が要ります。[契約](../../docs/design.md#implement-guardのconfig-checkとcompareの照合s3i-c)と [実行手順・件数](../../docs/testing.md#s3i-cの比較)を参照してください。

- `implement-guard-compare`: `build`のtarを受け取り、2本の`implement_guard_contract`が同じバイト列かを`cmp`で確かめてから、1本目で比較します。範囲はLinuxが`full`(`--require-strace`つき)、Macが`mac`です。
- `implement-guard-compare-universal`: 署名と2種類のCPUを確かめてから、範囲`signed`で流します。Linuxの名前を渡すと失敗します。
- 上限は、ジョブが60分と20分です。比較1回は3000秒と900秒(`build.py`の`IMPLEMENT_GUARD_COMPARE_TIMEOUT`・`IMPLEMENT_GUARD_COMPARE_UNIVERSAL_TIMEOUT`)で、ジョブの上限より先に効きます。手元の基準の容器の実測は608秒です(2026-12-28)。
- `implement_guard_contract`は、`native-dist.tar`の5ファイルへ入りません。

CIのジョブの手元での再現(リポジトリ直下):

```sh
python3 -B native/ci/build.py implement-guard-compare --platform linux-x86_64
python3 -B native/ci/build.py implement-guard-compare-universal --platform macos-arm64
```

## R4A残り5本の必須比較と検査用実行物

- 5本(`resolve-task-store`・`candidate-keys`・`host-argv`・`loop-task-text`・`loop-child-output`)の移植は、未登録・未配布です。
- 実行物は開発用の `r4a_rest_contract` です。
- 契約は [設計のR4A節](../../docs/design.md#残り5本の解析補助r4a)、APIは [native/README.md](../README.md#残り5本の解析補助r4a)、手順と件数は [testing.md](../../docs/testing.md#残り5本の解析補助の比較r4a)にあります。
- 必須caseは2034件です。比較器の自己検査(`test_r4a_rest.py`)は117件です。境界の組は21組です。

- `quality()`は、`cargo test --locked -p dev-workflow-cli --example r4a_rest_contract`と、`-p dev-workflow-platform --example r4a_rest_platform`を実行します。
- 専用比較(`check_r4a_rest.py --strict-pending`)は`build`・`verify-universal`には入れず、必須の2ジョブで流します。
  - `r4a-rest`: `build`の後。4機種で、同じ機種の`1/`と`2/`の`r4a_rest_contract`が同じことを`cmp`で確かめてから、`1/`を比べます(#516)。比較器の自己検査は、その1回の比較で流します。
  - `r4a-rest-universal`: `combine`の後。Mac 2機種で、署名後のMac共通の実行物を各CPUで比べます。
  - どちらも、`actions/setup-python`の3.10.11の後に`build.py prepare`を流します。`build.py`は、そのPythonで比較器を起動します。比較器は、自分を動かしたPythonで旧版を動かします(環境変数`R4A_REST_PYTHON`は、比較器は読みません)。
- 比較器は、比較の前に自己検査117件を流します。落ちても、本体の比較は流し、終了コードは1のままです。最後の行で自己検査の失敗を知らせます。
- 自己検査は、検査専用の絞り込み`--case <ID>`で短くなりました。絞り込んだ走りは、`--only`と同じ部分比較です。CIの`build.py`は、この引数を渡しません。
- 作業機での実測は、自己検査が約45秒(絞り込みの前は約1319秒)、比較が約95秒です(2026-11-23、自己検査114件の時点。作業機の負荷でばらつきます。以前の比較は約100〜123秒)。
- 比較器が起動するすべての子は、グループで記録し、走りごとの印`R4A_REST_RUN`で終わりに確かめます。残っていれば、止めて終了コード1にします。
  - 時間切れと例外ではグループごとSIGTERM、少し待ってからSIGKILLです。外からSIGTERMを受けたときは、作業フォルダも消してから終わります。LinuxはPDEATHSIGも使います。
  - Macの`r4a-rest`で、終わりに`r4a_rest_contract`が各12個残りました。commit 33d51ecとab0b9abの、どちらのpush用CIも、この仕組みの前の版です。
  - 確かめた事実: commit 33d51ecのCIのMacでは、本体の比較が流れず、自己検査だけが流れました。その中で、各12個が残りました。
  - ab0b9abでも、Mac 2機種で各12個でした。pidの範囲は、33d51ecがMac x86_64で10661〜14602・Mac arm64で7489〜13422、ab0b9abがMac x86_64で9640〜15088・Mac arm64で7867〜14664です。
  - ab0b9abでは自己検査と本体の比較の両方が流れました。本体の比較でも残ったかは未確認です(pidの範囲は、自己検査と比較に分けてログに出ません)。
  - 自己検査が起動した子が止められたとき、その下のRustが残った経路と推測します(未確認)。次のCIで、0個になるかを確かめます。
- 上限は、比較1回の上限(900秒)×回数 + 自己検査の見込み(900秒)+ 準備と余裕で決めました。`r4a-rest`は60分、`r4a-rest-universal`は45分です(`r4a-rest`は2回の時の値のままです。比較は#516で1回になりました)。
  - CIの実測(commit ab0b9ab、自己検査80件、絞り込みの前、[Native run 43250661920](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/43250661920))は、自己検査がLinux x86_64で1055.9秒、Linux arm64で1026.5秒、Mac x86_64で1286.1秒、Mac arm64で850.1秒でした。
  - 比較1回は、Linux x86_64が約117秒、Linux arm64が約99秒、Mac x86_64が298.8秒、Mac arm64が140.2秒でした。
  - 絞り込み後の自己検査は、作業機の約42秒(commit e74acea の時点、105件)に、Mac x86_64の遅さ(同じ80件で作業機の約1.2倍)をあてはめると約50秒になります(見込み。未確認)。
  - 見込みの合計(Mac x86_64)は、`r4a-rest`が約11分(比較2回の時の見込み。#516の後は1回)、`r4a-rest-universal`が約6分です。準備とダウンロードは含みません(Linuxでは約30秒、Mac x86_64では約74秒でした。ab0b9abのジョブの始めから、`r4a-rest`の手順までの時間です)。
  - 最悪の場合(比較が上限900秒を使い切る)でも、約31分(`r4a-rest`。比較2回の時の見込み)と約16分(`r4a-rest-universal`)で、上限の内です。上限は、絞り込み後のCIの実測が出てから見直します。今は変えません。
- `r4a_rest_contract`は転送用の成果物に入りますが、配布物には入りません(`make_dist.BINARY_PATHS`に無いことを検査します)。
- Macの`strerror`は、Apple Libc `Libc-1725.40.4`の表(`errno_macos.rs`)を使い、OSの`strerror`は使いません。比較器が、旧版の`os.strerror`と表を照らします(違えば失敗)。
  - 一致しました。Linux x86_64・Linux arm64・Mac x86_64・Mac arm64のすべてです(commit ab0b9ab の push 用 CI、[Native run 43250661920](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/43250661920))。
- Macの故障の差込みは、`fault_shim.c`を`cc -dynamiclib`で作り、`DYLD_INSERT_LIBRARIES`で旧版に当てます。差込みが効くことを、OSごとの固定の期待にしています(Linux・Macとも「効く」)。commit ab0b9ab の push 用 CI では、Linux x86_64・Linux arm64・Mac x86_64・Mac arm64のすべてで、旧版に効きました。`cc`が無い・ビルドの失敗・効きの期待違いは、どのOSでも失敗です。CIで効かないと分かったときに、期待を固定し直します。
- `/dev/full`を使う満杯の出力と、待ちの状態を`/proc`で確かめる信号のcase(`requires_linux`、86件)は、Linuxだけで流します。
- Macの未実施は、固定の一覧のとおりのときだけ`結果: 未完(…)`で終了コード0にします。件数を出し、成功には数えません。一覧と違えば失敗です。
  - `requires_raw_name`(2件): UTF-8でないファイル名に頼るcaseです。macOS(APFS)は、この名前を`EILSEQ`で拒みます。拒まれる名前の集合も、OSごとに固定します。
  - locale(7件、caseのIDで固定): 旧版の`ja_JP.eucJP`の固定期待の照らしだけを未実施にします。Rustと、設定なしの旧版の比較は必ず流します。
- Macの本体の比較は、commit ab0b9ab の push 用 CI で、初めて流れました(Mac x86_64・Mac arm64とも1935/2034、未実施95件。固定の一覧のとおり)。
  - 不一致は4件で、どれも旧版の固定期待の照らしでした。OSごとの期待にして直しました(commit e74acea)。
  - 故障のcase 3件は、Macの旧版の標準エラーが`Exception ignored in: <_io.TextIOWrapper name='<stdout>' …>`の2行になるためです。Tracebackの期待は、Macでは無しです。原因のbufferの大きさは推測です(未確認)。
  - permlogのsymlinkの固定期待は、ELOOPのerrnoがMacで62です(Linuxは40)。
  - Macの自己検査は、Linuxでまねる検査3件が落ちました。Linuxだけで流すようにしました。
- commit e74acea の push 用 CI([Native run 43296607476](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/43296607476))の結果です。
  - `r4a-rest`は、Linux 2機種とMac x86_64が成功しました。Macは`結果: 未完`の終了コード0で、未実施95件は固定の一覧のとおりでした。
  - 自己検査(105件)は、Linux x86_64が38.0秒、Linux arm64が43.6秒、Mac x86_64が67.9秒、Mac arm64が43.5秒でした。比較1回は、Linuxが約93〜141秒、Mac x86_64が240.9〜343.8秒、Mac arm64が208.3〜396.7秒でした。
  - 残った子は、どのログにも無く、0個でした。
  - Macの自己検査105件は、2機種で「OK (skipped=7)」で合格しました。skipした7件は、Linuxだけで意味のある検査です。Macで初めて流れた`ps -E`で印を探す検査と`pgrep`を使う検査も、通りました。
  - Mac arm64の`r4a-rest`と、`r4a-rest-universal`のMac x86_64は、比較器の不安定さで失敗しました。Rustと旧版の差ではありません。
    - 疑似端末の読み残し: 親が子の起動の直後にslaveを閉じると、Macではmasterの読み残しが消えることがあると推測します。親は、子が終わって読み切るまでslaveを開けておくようにしました。読み切りの判定は時間に頼らず、子が終わった後にslaveへ一意の目印を書き、masterから目印が出るまで読みます(出なければ失敗)。
    - 子1つの上限: 旧版が5 MBのJSONを標準入力で読むcaseが、子1つの上限15秒に当たりました。当時は遅い機械のためと考えて、上限を60秒にしました。commit 63e111aのCIと手元の確かめで、入力の渡し方の不具合が見つかりました(次の項)。e74acea の15秒の時間切れも、同じ原因と推測します(未確認。同じ渡し方の誤りが、e74acea の比較器にもありました)。上限60秒はそのまま残し、失敗の文にかかった秒数を出します。比較全体の上限(900秒)は変えません。
  - `r4a-rest-universal`のMac arm64は、機械が割り当たらず、取り消されました。
- commit 63e111a の push 用 CI([Native run 45097810895](https://github.com/Yuki-Maeda-valour/workflow/actions/runs/45097810895))では、`build` 4機種・`r4a-rest` 4機種・`r4a-rest-universal`のMac arm64が成功しました。`r4a-rest-universal`のMac x86_64は1件(`child/legacy/origin-json: reason-huge`の時間切れ)が落ちました。
  - 原因は、比較器の入力の渡し方でした。`communicate`の1回目の0.2秒で書き切れなかった大きな入力の残りが、2回目から送られず、標準入力も閉じられませんでした。遅さではありません(手元で同じ入力を旧版へ直接渡すと0.04秒でした)。
  - 直し: 入力は、書き込み専用のthreadが最後まで書いて標準入力を閉じます。8 MBの入力を、眠ってから読む子へ渡す自己検査を足しました。
- 次は未確認です。CIの結果を見てから書きます。
  - 入力の渡し方を直した後の、`r4a-rest` 4機種と`r4a-rest-universal` 2機種の結果。
  - `r4a-rest-universal`のMac x86_64で、`child/legacy/origin-json: reason-huge`が通るか。
  - 必須case 2034件・自己検査117件での、各機種の時間。
- 自己検査で、印で子を探す確かめが、子の始まる前に探して落ちることがありました(#513)。子の合図を受けてから探す形に直しました。記録は[testing.md](../../docs/testing.md#残り5本の解析補助の比較r4a)にあります。
- 疑似端末の読み切りで、端末に子の出力が残ったまま終わりの目印を書き、書き込みが止まりうる順番がありました(#522)。子の終わりを `select` の前に読む形に直しました(#519 の R4U と同じ形)。記録は[testing.md](../../docs/testing.md#残り5本の解析補助の比較r4a)にあります。
- 詳しい仕組み(境界の組・待ちの確かめ・子の回収・`--case`・OSごとの期待・差込みの診断`R4A_CALLS`・Macの条件のまね)は、[testing.md](../../docs/testing.md#残り5本の解析補助の比較r4a)にあります。

## R4Cの必須比較と検査用実行物

- 候補の採用と改名(旧`adopt-candidate.py`。#478)の移植は、未登録・未配布です。
- 実行物は開発用の`adopt_candidate_contract`です。事前検査のために、同じ成果物の`diff_snapshot_contract`(S3Dの検査用実行物)も比較の入力にします。
- 契約は [設計のR4C節](../../docs/design.md#候補の採用と改名r4c)、APIは [native/README.md](../README.md#候補の採用と改名r4c)、手順と件数は [testing.md](../../docs/testing.md#r4cの比較)にあります。
- 旧版との比較は、固定期待の照合(旧版440件・基準16件)・Rust461件・承認済みの差(旧版117件・Rust45件。E24の36ケースとE25の2ケースを含む)・未接続0件でした(2026-12-30・基準の版の容器)。
  - 作業機(Ubuntu 22.04・bash 5.1.16)の回は、版に依る4ケース(E20cと、E21のうち3ケース)が失敗し、終了1でした。基準の版の容器(Ubuntu 24.04)では通りました。
  - 作業機で比較1回は約228秒です。件数と内訳は [testing.md](../../docs/testing.md#r4cの比較)にあります。

- `quality()`は、`cargo test --locked -p dev-workflow-cli --example adopt_candidate_contract`を、取り込んだS3DとR4Aの部品の単体検査を外して実行します。
  - 外す名前は、`build.py`の`ADOPT_IMPORTED_SKIPS`の5つ(`diff_snapshot::`・`candidate_keys::`・`r4a_rest_support::`・`resolve_task_dir_definition::`・`task_digest_definition::`)です。S3DとR4Aの部品の単体検査は、それぞれのexampleの単体検査(ジョブ`quality`の`quality()`。S3DのMacは`s3d`ジョブの型検査)に残します。
  - `--skip`は名前の一部に一致したものを外すので、R4Cの検査の名前に、この5つを含めません。
- 専用比較(`check_adopt_candidate.py`)は`build`・`verify-universal`には入れず、必須の2ジョブで流します(2026-11-12 12:59の決定)。
  - `r4c`: `build`の後。4機種で、同じ機種の`1/`と`2/`の`adopt_candidate_contract`を、同じ番号の`diff_snapshot_contract`と組にして比べます。Linuxでは`--require-userns`を付けます。
  - `r4c-universal`: `combine`の後。Mac 2機種で、署名後のMac共通の実行物を各CPUで比べます(署名し直しません)。
  - どちらも、`actions/setup-python`の3.10.11の後に`build.py prepare`を流します。比較器は、自分を動かしたPythonで旧版を動かします(`--old-python`の既定)。
  - どちらも、比較の前に`prepare_r4c`が道具を用意します。旧版の事前検査が`bash`で旧`diff-snapshot.sh`を動かすためです。
    - S3Dの`s3d`と同じ道具の準備(`s3d_ci.prepare_tools`。Macはbrewのbash・GNUの道具・git-lfs。Intel Macのbash・GNUの道具は`mac-tools`の成果物〈#569〉)と、GNUの道具だけのPATH(`s3d_ci.environment`)です。
    - Linuxでは、`/proc`を隠す利用者の名前空間(`unshare -rm`)を、GitHubのUbuntu 24.04のAppArmorの制限から外します(R4Gと同じ。`kernel.apparmor_restrict_unprivileged_userns=0`)。
  - 比較は`adopt_probe`が流します。`--evidence`を付け、機種で変わる旧版の診断の生出力を、その機種のログへ残します。
- 比較器は、旧版の前提(bash 4.0以上とGNUの`grep`・`find`・`mktemp`・`sort`)を確かめて記録します。前提が無い組は、基準の機械のLinuxでは失敗、Macで用意できなければ名前と理由を付けて未実施にします。成功にもskipにもしません。
- 版に依るケース(E20cと、E21のうち3ケース)は、基準(CIのUbuntu 24.04の版)と違う機械で、Linuxは失敗、Macは未実施にします。版に依る欄の無いケースは、どの機械でも比べます。
- 上限は、`r4c`が35分、`r4c-universal`が60分です(`check_workflow.py`が確かめます)。
  - 作業機の比較1回は約228秒です。`r4c`は1機種で比較2回、`r4c-universal`は1回です。
  - 2026-12-25に、PR #552のCI(Nativeのrun 51659784503)で、macos-x86_64の`r4c`が前の上限の30分で時間切れになりました。そのため、60分に上げました。#569で道具の準備を1回にまとめ、`r4c`は35分に下げました。
  - 時間の内訳は、[testing.md](../../docs/testing.md#r4cの比較)にあります。
- `adopt_candidate_contract`と`diff_snapshot_contract`は、転送用の成果物に入りますが、配布物には入りません(`make_dist.BINARY_PATHS`に無いこと)。`adopt_candidate_contract`は`test_native_ci.py`が、`diff_snapshot_contract`は`test_s3d_ci.py`が確かめます。
- errnoの文は、Linuxだけが基準の表(glibc。131件)をRustが持ちます。MacはOSの`strerror`(旧Pythonと同じ関数)を使います。
  - 比較器は、比較の前に、旧Pythonの`os.strerror`を基準の表(Linux 131件・Mac 12件)と照らし、違えば失敗にします(`verify_errno_baseline`)。
  - Rustの表(`diagnostics.rs`)と比較器の基準の表の一致は、全回帰テストの`scripts/test_native_adopt_candidate.py`が確かめます。
  - CIのglibc 2.39・macOSとの照合は未確認です(PRのCIで確かめます)。
- 詳しい仕組み(件数・版に依る欄・順序を決めないSIGINT・事前検査の観測の包み・子のモード)は、[testing.md](../../docs/testing.md#r4cの比較)にあります。

## S2Eの必須比較と検査用実行物

#470の設定とスクリプトの比較(無人ループを始めたときと今で、設定とスクリプトが同じかを比べる検査)の9コマンドは、D2(#542)で製品の登録表へ足しました(`environment-guard`・`environment-guard-held`)。D2(#542)から配る実行物に入っていて、`DEV_WORKFLOW_ENGINE=rust`のときの`loop.sh`だけが呼びます。内部readerは製品に入れていません。検査用の入口は`s2e_contract`(cargoのexample)です。比較器は`check_s2e.py`(部品は`s2e_commands.py`。自己検査は`test_s2e.py`。固定期待は`s2e_fixtures/`)です。製品で比べる入口は`check_s2e.py --product`(直接の形)と`--product --form held`(読み込み器を経た形)です([D2の節](#d2の必須比較製品の実行ファイル))。

- 契約は [設計のS2E節](../../docs/design.md)、APIは [native/README.md](../README.md#environment-guardの設定とスクリプトの比較s2e)、手順と件数は [testing.md](../../docs/testing.md)にあります。

```bash
python3 -B native/ci/build.py s2e --platform linux-x86_64
python3 -B native/ci/build.py s2e-universal --platform macos-arm64
```

- `quality()`は、`cargo test --locked -p dev-workflow-cli --example s2e_contract`を実行します。S2Eのほかの分は、`quality`が流すこの単体検査と、`build`が作る`s2e_contract`だけです(#603の前は、どちらも`build`)。
- Linux2種・Mac2種の`build`/`reproduce`は、`s2e_contract`を`CI_BINARIES`の1つとして各2回作り、tarに入れます(`BUILD_FILES`・`UNIVERSAL_FILES`にも入ります)。Macの結合と署名は[R4Bの節](#r4bの必須比較と検査用実行物)と同じです。
- 比較(`check_s2e.py`)は`build`・`verify-universal`には入れず、必須の2ジョブで流します(2026-11-12 12:59の決定)。
  - `s2e`: `build`の後に4機種で流します。`build`のtarを受け取り、2回のビルドの`s2e_contract`のそれぞれで`check_s2e.py --fixture <絶対パス>`を流します(`s2e_probe()`)。
  - `s2e-universal`: `combine`の後にMac2機種で流します。署名後のtarを受け取り、署名と2種類のCPUを確かめてから比較します。Linuxの名前を渡すと失敗します。
  - どちらも`actions/setup-python`の3.10.11の後に`build.py prepare`を流します(`requirements-dev.txt`を入れます)。`prepare`はRustと開発依存を用意します。受け取ったtarの記録を照らす`read_record`→`identity()`が`rustc 1.99.1`を要るためです。比較器はPython3.10系・非rootでなければ止まります。
  - `s2e_probe()`は環境変数`S2E_SIMULATE_MAC`を外して流します。比較器は、模擬の合格を終了コード3(Linuxの合格ではない)で返すので、CIでは合格にしません。
- `distribution`は、2つの検査の成功も待ちます(#603)。必須のジョブの一覧(`REQUIRED_NATIVE_JOBS`)には足したので、ジョブが無いと`check_workflow.py`が失敗します。
- `check_workflow.py`は、`s2e`(4機種・`build`の後)と`s2e-universal`(Mac2機種・`combine`の後)の工程・機種・`needs`(`S2E_JOBS`)と、上限(`S2E_TIMEOUTS`)を確かめます。`test_native_ci.py`の`S2EConnectionTests`が、`build.py`の流れ・署名とCPUの確かめ・ワークフローの形を確かめます。
- Linuxだけの項目の扱い: 比較器が各項目に付けた「Linuxだけ」の印(`EXPECTED_LINUX_ONLY`の36項目)は、Macでは流しません(流さなかった名前と理由は出力に出ます)。理由は、Rustの`bootstrap`が要ること・`PATH_MAX`・`~user`・localeの名前です([設計](../../docs/design.md)に表があります)。`/dev/full`は、36項目の印とは別に`has_dev_full()`で切り替え、Macの経路では`pipe-closed`だけで比べます。機種ごとの項目数は完全一致で確かめます。
  - 手元のLinuxからMacの経路を模擬するには`S2E_SIMULATE_MAC=1`を付けます(比較器の検査用。Mac実機の確認ではありません)。
- 比較器自身の検査(`test_s2e.py`。秒は、各回の全体から比較と9コマンドを引いた「残り」で、[testing.md](../../docs/testing.md)の「時間」の表にある)は、`s2e`の1回目だけ流します。2回目は`s2e_probe(fixture, selftest=False)`が`check_s2e.py --no-selftest`を付けて省き、比較器が「比較器自身の検査は省いた」と出力します(件数の行の自己検査の欄は「省略(--no-selftest)」。最後の行は`S2E: 合格`です)。`s2e-universal`は1回なので必ず流します。
- 件数(手元のLinux x86_64で`check_s2e.py`を流した値):
  - 比較: 758件(通常の一致739・認めた差19。4.57.0の版。#470の時は710件)。比較器自身の検査: 94件(#540で8件、#623で2件を足しました)。
  - `exec`と`verify-pair`の中断の比較は、止まり所を見つけてから0.5秒待って`SIGINT`を送ります(#540)。理由と時間の増え方は[testing.md](../../docs/testing.md#s2eの比較)にあります。
  - 9コマンドの旧新比較: Linux 233項目(全機種で必須197・Linuxだけ36)、Macの経路197項目。D2で項目`x-locale-copy`(全機種で必須。108組の地域設定)を足して、Linux 234項目・Macの経路198項目になりました。4.57.0で4項目を足し、Linux 238項目・Macの経路201項目です。比較のケースにも`locale_cases`の48件を足しました。機種ごとの項目数は完全一致で確かめ、どの項目もRustを起動した比較が1件以上なければ不合格です(Rustを起動した比較は、4.57.0の版で計1914件。#470の時は1751件)。
  - 既存テストの対応表: 120件。対応表が指す比較のケースとRustのテストの名前: 259件(4.57.0の版)。
- `gen_cases.py`(`s2e_fixtures/`)はCIで流しません。固定期待を作り直す人がLinuxで流します(`--check`もLinuxで流します)。Linux以外では`main2`の領域が理由を出して止まります。Macの疑似端末の挙動は未確認です。
- 注意(機種を問わない): コンテナのPID 1が子を回収しない機械では、`left`が旧新とも真になる誤判定が出ないことを確かめます。
- 1回の比較の上限(内側の上限`S2E_TIMEOUT`)は3000秒(50分)です。

ジョブの上限(`check_workflow.py`の`S2E_TIMEOUTS`)は、`s2e`が120分、`s2e-universal`が60分です。当時の`build`(120分)・`verify-universal`(60分)と同じ枠にしました。S3Dと同じ形で、内側の上限×比較の回数+準備(約5分)が、ジョブの上限より小さくなるように決めました(内側の上限が先に効きます)。
- `s2e`(2回): 50分×2+5分=105分<120分。`s2e-universal`(1回): 50分+5分=55分<60分。
- 測った値(手元の作業機)は、回ごとの表にまとめました([testing.md](../../docs/testing.md)の「時間」)。CIの見積りに使ったMacの経路の模擬の値は、次の3つです。
  - 自己検査つきのMacの経路の模擬: 310.1秒(2026-11-26)。
  - 前の見積りの元: 326.1秒(2026-11-25。コマンドに`--no-selftest`が無い回)。
  - `--no-selftest`付きのMacの経路の模擬: 177.0秒。
- Linuxの見積りには、表のLinuxの全体の447.5〜477.4秒の回と、`--no-selftest`の269.9〜315.8秒の回を使いました(1114.1秒・563.6秒の回は使っていません)。
- 倍率の出典([testing.md](../../docs/testing.md)の「CIの時間の見積り」に値と節があります): R4Eは手元の40〜60秒に対しCIのMac x86_64が315秒(約5.3〜7.9倍)で、CIのLinux x86_64の98秒の3.2倍でした。R4Aの残りはMac x86_64が298.8秒、Linux x86_64が117.1秒で、2.55倍でした。
- 見積り(推測。CIでは未測定): 元の値は、自己検査を含むMacの経路の模擬310.1秒(2026-11-26)です。`s2e-universal`の1回と`s2e`の1回目は自己検査を流すので、この条件に当たります。
  - 手元からCIのMac x86_64への倍率(R4Eの5.3〜7.9倍)を当てると、1回は約1,640〜2,450秒(約27〜41分)です。この倍率はMac x86_64だけに当たる値で、Mac arm64の倍率は確かめていません。以前の元の326.1秒(コマンドに`--no-selftest`が無い回)なら約29〜43分です。
  - CIのLinuxからMac x86_64への倍率(2.55〜3.2倍)を当てると約13〜17分です(手元とCIのLinuxが同じ速さという仮定。未確認)。
  - 内側の上限50分は、時間の順に決めました。先に、326.1秒の見積りの上端(約43分)が当初の35分を超えたので50分にしました。後で測った自己検査つきの310.1秒でも、上端は約2,450秒(約41分)で35分を超えます。50分には約550秒(約9分。326.1秒なら約7分)の余裕があり、倍率が上端を超えるかCIが混むと足りないおそれがあります。上限の値は変えていません。
  - 177.0秒(自己検査を含まない)に同じ倍率を当てると約16〜23分で、Mac x86_64(Mac Intel)の`s2e`の2回目の見積り(推測)になります。Mac arm64とLinuxの機種には、この倍率は当たりません。どちらの見積りも、PRのCIの実測で確かめます。Linuxは、手元の値で1回約7.5〜8分(表の447.5〜477.4秒の回)、2回目は約4.5〜5.3分(表の269.9〜315.8秒の回)です。CIのLinuxが手元と同じ速さという仮定です(未確認)。
- 既存のジョブ(当時の`build`の120分・`verify-universal`の60分など)の上限は変えていません。`build`に足したのは、`s2e_contract`のビルドと単体検査(#603 の後は`quality`が流します)と、D2で製品の`dev-workflow`に組んだS2L・S2Eのモジュールのビルドです。
  - D2で、`build-probe`の各回(#603の前は`build`)と`verify-universal`が流すS2Lの比較(`build.py`の`loop_state_probe`)の決定の比較が140件増えました(`locale_coercion`108・`locale_sigpipe`24・`startup_sigpipe`4・`startup_sigxfsz`4)。
  - 時間の記録は[testing.md](../../docs/testing.md)にあります。
- PRのCIで機種ごとの時間を記録してから、上限を見直します。50分を超えるときは、内側の上限・ジョブの上限・`check_workflow.py`を同じPRで直します。

Macの実機のCIで確かめることは次のとおりです(Linuxの手元では確かめられていません)。
- `/bin/bash`3.2で、環境の全体を書き出す手順(`compgen -e`・`${!v}`・`printf '%s=%s\0'`)がLinuxと同じ形になること。
- 旧Pythonが足すPEP 538の`LC_CTYPE`が、Rustの`coerce_c_locale`と一致すること。比較器の`no-lcctype`の4手順が通ること。
- 偽のRustの`sigint-leave-group`・`sigint-hold-pipes`を使う自己検査が、Macでも通ること。
- `other_outputs`が`bootstrap`のたびに`out/`の下を2回読むので、Macでの所要時間が延びていないこと。
- 既定の監視先(`/etc`は`/private/etc`へのリンク)で、旧版とRustの`bootstrap`がどちらも失敗すること(`run_mac_default`。推測が外れるとMacの`s2e`・`s2e-universal`が落ちます)。
- 旧版の`bootstrap`を置き換えた経路(`patched`)で作った出力一式での、`verify`以降の旧新比較が通ること(`run_patched_sample`)。
- Macで使うlocaleの名前(`LANG_NAME`=`en_US.UTF-8`)で比較が通ること。U1は、CIのLinuxに`en_US.UTF-8`が無いと「比較から外した物」として合格になるので、実行ログの「比較から外した物」の行で確かめます。
- 子の環境の`__CF_USER_TEXT_ENCODING`を比較から外す扱い(2026-11-12 02:41の決定。Macの旧Pythonが子の環境に足す変数)で、ほかの変数・値・並びが旧版と一致すること。
- `go`の待ちの上限`GO_TIMEOUT_MAC`の境目: 100000000以下と100000002以上を使います。100000001は旧版でも揺れると推測しています(未確認)。
- 機種ごとの項目数(Mac 197項目。今の値は`check_s2e.py`の`EXPECTED_ITEMS`)が完全一致し、項目ごとにRustを起動した比較が1件以上あること。
- 木の深さの端の比較は、Macでは流しません(`DEEP_REASON`でLinuxだけの印)。Macの`PATH_MAX`(1024)では約990段の絶対パスを作れないという推測で、Macでは未確認のままです。

## R4H-1の必須比較と検査用実行物

- `check_r4h.py`は、#550のhost-checkの6コマンドと9コマンドの引数の解析の比較器です。旧版と`r4h_contract`を同じ入力で順に流し、全バイトを比べます。
  - 比較器自身の検査は`test_r4h.py`です。比較の前に流します(`--no-selftest`で省けますが、CIは省きません)。
  - 固定期待と起動の補助は`r4h_fixtures/`にあります。引数の解析の固定期待(`args_cases.json`。旧版から`gen_args.py`で作ります。`gen_args.py --check`で、今の旧版から作った内容と同じかを確かめます)・旧版への差し込みの包み(`wrap.py`)・起動の形を整える補助(`launch.py`)・旧テストの対応(`test_mapping.json`)・標準ライブラリの一覧(`stdlib.json`)です。
- 流し方・必要な環境・件数・時間は [testing.md の R4H-1 の比較](../../docs/testing.md#r4h-1の比較)にあります。
- CIでは、新しい必須ジョブ`r4h`(`build`の後の4機種)と`r4h-universal`(`combine`の後のMac 2機種)で流します。
  - `build.py r4h`: 2回のビルドの`r4h_contract`が同じことを`cmp`で確かめてから、1回目の1本で比べます(#516)。
  - `build.py r4h-universal`: 署名と、CPUが`arm64 x86_64`であることを確かめてから比べます。
  - Linuxでは、比較の前に、AppArmorが止めている利用者の名前空間を許し(R4Gと同じ)、地域設定`en_US.UTF-8`が無ければ作ります(`r4h_prepare`)。比較器には`--require-userns`を付けます。
  - 上限: ジョブは50分ずつ(`check_workflow.py`の`R4H_TIMEOUTS`)です。内側の上限の25分(`build.py`の`R4H_TIMEOUT`)は、比較器の起動の全体(比較器自身の検査・通常の場面・特別な場面)に掛かります。比較器は、通常の場面を流す間だけ、起動から25分の期限(`INNER_TIMEOUT`)を見て止まります。
  - 25分の根拠: CIの6機種のジョブ全体の実測が、最長で5分50秒でした(2026-12-25に、mainの直近の回で確かめた値)。
    - R4H-3(#549)を足すまでは35分でした。CIの実測が無いときに、手元の最大の238秒×8 = 約31.7分から見積もった値です。
- ジョブ`quality`(#603の前は`build`)は、`r4h_contract`の単体検査を`-- --skip environment_guard::`で流します(S2Eのテストは`s2e_contract`で流します)。
- `r4h_contract`は配布物に入れません(`make_dist.py`の配る物の一覧に無いことを、`test_native_ci.py`の`R4HConnectionTests`が確かめます)。

## R4H-2の必須比較

- `check_r4h2.py`は、#548の権限の宣言の読み取りと許可の判定の比較器です。旧版をPyYAMLがある環境と無い環境の2つで流し、Rustの部品と全件比べます。
  - 比較器自身の検査は`test_r4h2.py`です。比較の前に必ず流し、省く引数はありません。
  - 固定期待は`r4h_fixtures/`にあります。旧版の側の入口(`r4h2_driver.py`)・旧テストの入力(`r4h2_cases.json`)・PyYAMLの有無で結果が変わる入力の一覧(`r4h2_d5.json`)です。CIはこの2つのJSONを読むだけです。
- 新しいジョブは作っていません。`build.py`の`r4h_probe`が、`r4h`・`r4h-universal`の中で`check_r4h2.py`を最初に流し、その後に`check_r4h3.py`と`check_r4h.py`を流します。1つでも失敗すれば、ジョブを失敗にします。
- 上限: `build.py`の`R4H2_TIMEOUT`は4分で、比較器自身の検査と比較の合計に掛かります。比較器の内側の期限は220秒です。ジョブ全体の上限の和は、下のR4H-3の節にあります。
- 流し方・件数・時間は [testing.md の R4H-2 の比較](../../docs/testing.md#r4h-2の比較)にあります。

## R4H-3の必須比較

- `check_r4h3.py`は、#549の`grants`・`component-policy`・`init-sanitize`の比較器です。移した関数を1つずつ比べ、3コマンドの起動も全バイトで比べます。
  - 比較器自身の検査は`test_r4h3.py`です。比較と同時に流します。`--no-selftest`で省けますが、終了3になり、合格にはなりません。CIは省きません。
  - 固定の入力は`r4h_fixtures/`にあります。旧版の側の入口(`r4h3_driver.py`)と、旧テストの入力・場面の対応・わざと壊したコピーの一覧(`r4h3_cases.json`)です。CIはJSONを読むだけです。
- 新しいジョブは作っていません。`build.py`の`r4h_probe`が、`r4h`・`r4h-universal`の中で、`check_r4h2.py`・`check_r4h3.py`・`check_r4h.py`の順に流します。1つでも失敗すれば、ジョブを失敗にします。
- 上限: `build.py`の`R4H3_TIMEOUT`は10分です。比較器の内側の期限は570秒で、先に理由を出して止まります。
  - 4分(R4H-2)・10分(R4H-3)・25分(R4H-1)・準備の5分の和は44分で、ジョブの上限50分に収まります。
- Macの経路の模擬(`R4H3_SIMULATE_MAC=1`)は、手元だけで使います。終了3で、合格にはなりません。CIでは設定しません。
- 流し方・件数・時間は [testing.md の R4H-3 の比較](../../docs/testing.md#r4h-3の比較)にあります。

## D2の必須比較(製品の実行ファイル)

#542(D2)で製品の登録表に足した`loop-state`・`environment-guard`・`environment-guard-held`を、製品の実行ファイルで旧版と比べます。`loop.sh`の新しい読み込み器の字面は、`check_d2.py`が実行のたびに`loop.sh`から読みます。

```bash
python3 -B native/ci/build.py d2 --platform linux-x86_64
python3 -B native/ci/build.py d2-universal --platform macos-arm64
```

- `d2`: `build`の後にLinux 2機種で流します。`build`のtarの2回のビルドの`dev-workflow`が同じことを`cmp`で確かめてから、1回目の製品で次の4つを流します(`d2_probe()`)。
  - `check_s2e.py --fixture <1回目のs2e_contract> --product --no-selftest`(隠しのreaderを使う項目だけ検査専用の入口。比較器自身の検査は`s2e`ジョブで流すので省く)
  - `check_s2e.py --fixture <同じ> --product --form held --no-selftest`(読み込み器を経た形。旧版は`loop.sh`の`py environment-run`の形、Rustは新しい読み込み器を経た`environment-guard-held`。9コマンドの流れ・read・exec・hook・verify-pairの流れ・上限の端の138項目と、出力の故障114件)
  - `check_loop_state.py --product`
  - `check_d2.py`(新しい読み込み器はmemfdを使うのでLinuxだけ)
- `d2-universal`: `combine`の後にMac 2機種で流します。署名後のMac共通の`dev-workflow`と`s2e_contract`の署名と2種類のCPUを確かめてから、`check_s2e.py --product --no-selftest`と`check_loop_state.py --product`を流します。Linuxの名前を渡すと失敗します。
- 製品は環境変数`DEV_WORKFLOW_TEST_NATIVE_BINARY`で渡します。`S2E_SIMULATE_MAC`は外します。
- 読み込み器を経た形の比較(`--form held`)で流す群は、flow・copy・limitです(`s2e_commands.py`の`HELD_GROUPS`)。この形が直接の形と違うのは、`PYTHON*`を読まないこと・終了の変換・5段深い呼出し・作業場所`/`・読み込み器が先に照らす旧guardのコピーだけです。流さない群と理由は次のとおりです。
  - flow-deep: 呼出しが5段深いので、直接の形の境目の入力では境目が合わない。読み込み器を経た形の境目は`check_d2.py`のdepthが比べる。
  - extra: 旧版の起動の仕方(配布物の外のguard・guardの無い配布物)に依る入力を含む(U2)。本体の観測は直接の形の比較で比べる。
  - race: 競合を差し込む点の一部(判定器を読む前の窓など)は、`cfg(test)`と検査専用の入口にしか無い。本体の観測は直接の形の比較で比べる。
  - signal: SIGINTの扱いは、読み込み器が受け継いだ扱いへ戻すので、起動の形に依らない。読み込み器を経た形は`check_d2.py`のsigintが比べる。
  - failure: `RLIMIT_FSIZE`は、新しい読み込み器が先にmemfdへ書くので、`check_d2.py`のfsizeが3つの形で比べる。
  - u1: 文字コードの設定による解釈(U1)は、起動の形に依らない。
  - u2: guardの出所(U2)は、直接の形の`bootstrap`の差。
  - u45: `PYTHONUNBUFFERED`・`PYTHONINTMAXSTRDIGITS`は、読み込み器を経た形では読まない(旧版は`-I`)。
  - u7: 閉じたfdは、`check_d2.py`のfdsが3つの形で比べる。
  - locale: 地域設定は、`check_d2.py`が3つの形で比べる。
  - mac: Macの経路の項目。読み込み器を経た形はLinuxだけ。
  - 内部readerの値: 起動の形に依らない(直接の形の比較で比べる。flowの中のreaderの比較も流さない)。
- 比較は`build`・`verify-universal`に入れません(2026-11-12 12:59の決定)。`distribution`は、2つの検査の成功も待ちます(#603)。必須のジョブの一覧(`REQUIRED_NATIVE_JOBS`)の末尾に足したので、ジョブが無いと`check_workflow.py`が失敗します。
- `check_workflow.py`は、工程・機種・`needs`(`D2_JOBS`)と上限(`D2_TIMEOUTS`)を確かめます。`test_native_ci.py`の`D2ConnectionTests`が、`build.py`の流れ・署名とCPUの確かめ・ワークフローの形・`check_d2.py`の字面の読み方を確かめます。
- 上限は、内側の上限の和と準備(約5分)より長くします(S3Dと同じ形)。
  - `d2`: S2E 50分(`S2E_TIMEOUT`)+ 読み込み器を経た形のS2E 30分(`D2_HELD_TIMEOUT`)+ S2L 30分(`run`の既定)+ D2 20分(`D2_TIMEOUT`)+ 5分 = 135分 < 150分。
  - `d2-universal`: 50分 + 30分 + 5分 = 85分 < 90分。
- 手元とCIの時間と、上限との余裕の記録は[testing.md](../../docs/testing.md)にあります。
- `check_d2.py`の群と件数: basic 52・startup 17・fsize 18・fds 15・sigpipe-locale 80・locale 324・q4 30・depth 24・sigint 4・loader 29・selftest 3。群ごとの件数を固定し、違えば失敗です。
  - `--only <群>`で一部だけを流すと、最後の行は合格ではなく、終了コードは3です。
  - `--standalone-python <Python>`を渡すと、memfdの名前を持たないそのPythonで読み込み器を動かす群(3件)を足します(CIでは渡さない。CIでは、名前を消した前置きで同じ形を`loader`の群が再現します)。

## D3の必須比較(配る実行ファイル)

#626(D3)で製品の登録表に足した`implement-guard`と`diff-snapshot`を、配る実行ファイルそのもので旧版と比べます。検査専用の実行ファイルのジョブ(`implement-guard*`・`s3d*`)も残します。

```bash
python3 -B native/ci/build.py d3-guard --platform linux-x86_64
python3 -B native/ci/build.py d3-guard-universal --platform macos-arm64
python3 -B native/ci/build.py d3-snapshot --platform linux-x86_64
python3 -B native/ci/build.py d3-snapshot-universal --platform macos-arm64
```

| 操作 | 機種 | 使う実行ファイル | 流す比較 |
|---|---|---|---|
| `d3-guard` | Linux 2 種 | `build`の1回目の`dev-workflow`(2回が同じことを`cmp`で確かめる) | `check_implement_guard.py`・`check_implement_guard_take.py`・`check_implement_guard_compare.py`の`--product`、`check_d3.py --parallel` |
| `d3-guard-universal` | Mac 2 種 | 署名後のMac共通の`dev-workflow`(署名と2種類のCPUを確かめる) | 同じ。比較の範囲は`signed` |
| `d3-snapshot` | Linux 2 種 | `d3-guard`と同じ | `check_diff_snapshot.py --product`の全件 |
| `d3-snapshot-universal` | Mac 2 種 | `d3-guard-universal`と同じ | 同じ |

- 製品は環境変数`DEV_WORKFLOW_TEST_NATIVE_BINARY`で渡します。配らないMacのCPUごとの実行ファイルでは流しません。機種が違えば、比べる前に失敗します。
- `check_d3.py`は、共通入口`launch.sh`を経た形を、旧版の直接の起動と比べます。Macでは、`implement-guard`の3本を流し終えてから、bash 4以上とGNUの道具を用意して流します。3本は、今までのジョブと同じ道具で流すためです。
- 上限: `d3-guard`は50分 × 3 + 20分 + 5分 = 175分 < 180分です。`d3-guard-universal`は15分 × 3 + 50分 + 15分(道具の用意)= 110分 < 120分です。IntelのMacの`check_d3.py --parallel`は1,643秒でした(run 53164201472)。`d3-snapshot`の2つは、S3Dの1回分と同じ形の150分です。
- `d3-snapshot-universal`は、重いので、まとめずに別のジョブにします。
- `check_workflow.py`は、工程・機種・`needs`(`D3_JOBS`)と上限(`D3_TIMEOUTS`)を確かめます。`test_native_ci.py`の`D3ConnectionTests`が、`build.py`の流れとワークフローの形を確かめます。
- 手元とCIの時間の記録は[testing.md](../../docs/testing.md#d3の検査)にあります。

## R4X-1の必須比較と検査専用入口

- 比較器`check_implement_agent.py`(R4X-1 と [R4X-2](#r4x-2で足した比較))と`check_implement_agent_run.py`([R4X-3](#r4x-3で足した比較))を、2つのジョブ`implement-agent`(`build`の後・4機種)と`implement-agent-universal`(`combine`の後・Mac2機種)で流します。`build`と`verify-universal`では流しません(2026-11-12 12:59の決定)。比較の後に、比較器の自己検査(`test_implement_agent*.py`)も流します。
- #545 の測定のCI(run 46088618352・commit 209bbc4)で、6ジョブすべてが成功しました。Linuxは`合格: 1471 件(未実施 0 件)`、Macは`合格: 344 件(未実施 514 件)`です。

比較はPython3.10系・root以外の利用者で行い、Cコンパイラ(`cc`)を要ります。#545の部品は未登録・未配布です。検査専用入口は`implement_agent_contract`(cargoのexample)です。[契約](../../docs/design.md#implement-agentの引数の検査の区間r4x-1)と [実行手順・件数](../../docs/testing.md#r4x-1の比較)を参照してください。

- `quality()`は、`cargo test --locked -p dev-workflow-cli --example implement_agent_contract -- --skip environment_guard:: --skip host_check::`を実行します(外した2つは、それぞれのexampleの行で流します)。
- `build`/`reproduce`は、`implement_agent_contract`を`CI_BINARIES`の1つとして各2回作ります(`CI_BINARIES += …` の行)。転送の一覧(`BUILD_FILES`・`UNIVERSAL_FILES`)にも入ります。
- `implement-agent`: Linuxでは比較の前に、日本語の包み(`locales`・`language-pack-ja`・`language-pack-ja-base`)と`strace`と時刻帯のデータ(`tzdata`・`tzdata-legacy`)とフランス語の包み(`language-pack-fr`・`language-pack-fr-base`。#583)を、足りないときだけ`apt-get`で入れます(S3Dの`s3d_ci.py`と同じ形)。入れた後も`bash`・`coreutils`・`libc`の日本語の翻訳ファイル・`ja_JP.UTF-8`・`strace`・`localedef`・`cc`・`Asia/Tokyo`・`right/Asia/Tokyo`・`fr_FR.UTF-8`・`coreutils`と`libc`のフランス語の翻訳ファイルのどれかが無ければ失敗にします。`build`のtarを受け取り、2本が同じバイト列であることを`cmp`で確かめてから、1本目で比較します(#516)。範囲はLinuxが`full`、Macが`mac`です(比較器が機械で決めます)。Linuxでは、比較器の最後の行が`未実施 0 件`であることも確かめます(`build.py`の`IMPLEMENT_AGENT_FULL_LINE`)。
- `implement-agent-universal`: 署名と2種類のCPUを確かめてから、範囲`mac`で比較します。Linuxの名前を渡すと失敗します。
- Macの実行機では、比較器は、Rustの結果をMacの固定期待(`implement_agent_fixtures/mac_fixed.json`。946件)と比べます。機械に bash 4.0 以上が在っても同じです。旧版と比べるのは、手元で `--mac-old-bash` を渡したときだけです(#583。[手順](../../docs/testing.md#mac-の実機で旧版と比べる583))。 Macの実機では、地域設定の11件(`mac_locale_fixed.json`)が加わります(R4X-4)。
- Linuxの機種の自己検査には、`build.py`が実行物の絶対パス(`R4X1_TEST_FIXTURE`)を渡し、Macの経路の模擬(`R4X1_SIMULATE_MAC=1`)も流します。CIの比較には`R4X1_SIMULATE_MAC`を渡しません。
- 上限は`implement-agent`が30分、`implement-agent-universal`が15分です(`check_workflow.py`の`R4X1_TIMEOUTS`)。R4X-2 で5分・5分から10分・5分に、R4X-3 で30分・15分に上げました。根拠は [testing.md](../../docs/testing.md#時間と上限r4x-3)にあります。
- 比較器の内側の上限は、ジョブの上限から準備の2分と余りの1分を引いた値です(`build.py`の`implement_agent_timeout`。今は1620秒と720秒)。
- `package`は製品用のLinux2本とMac1本だけを配布用へ渡します。`implement_agent_contract`は`native-dist.tar`の5ファイルへ入りません。
- `distribution`の`needs`の末尾に2つのジョブを足しました。`check_workflow.py`の`REQUIRED_NATIVE_JOBS`の末尾と`COMPARISON_JOBS`の末尾にも足しました。

CIのジョブの手元での再現(リポジトリ直下):

```sh
python3 -B native/ci/build.py implement-agent --platform linux-x86_64
python3 -B native/ci/build.py implement-agent-universal --platform macos-arm64
```

次はCIでは流しません。旧版か道具の版が変わったときに、手元の基準の容器で流します(cargo が要ります)。

```sh
python3 -B native/ci/implement_agent_mutations.py --fixture <implement_agent_contract の絶対パス>   # Rust のソースへの変異の確かめ(61件)
```

- 一覧を分けて流す `--shard` と、ビルドの置き場を渡す `--target` の使い方は、[testing.md](../../docs/testing.md#変異の流し方582) にあります(R4X-3・R4X-4・R4X-5 の変異も同じです)。

### R4X-2で足した比較

#565 の区間(保護領域の作成から `--dry-run` の終わりまで)は、新しいジョブを足さず、上の2つのジョブで流します。[契約](../../docs/design.md#implement-agentの保護領域の作成からdry-runまでr4x-2)と [件数](../../docs/testing.md#r4x-2の比較)を参照してください。

- 期待する最後の行は、Linux が `合格: 3430 件(未実施 0 件)`、Mac が `合格: 957 件(未実施 1871 件)` です(#582 で2件足した後。Mac の実機では未確認)。
  - Linux の行は、手元の基準の容器で確かめました(2026-12-27)。CI ではどちらの行も未確認です(PR の CI で確かめます)。
  - #583 より前の Mac の行 `合格: 944 件(未実施 907 件)` は、`implement-agent` の実機2機種で確かめました(run 51849644776・2026-12-26、run 52147286834・52147313044・2026-12-28)。
  - #565 の時点の自己検査47件は、PR #584 の CI の Mac の4ジョブで合格しました(run 51951514854)。R4X-3 を足した後の自己検査は1件が落ち、直しました。直した後は、2機種とも合格しました(run 52147286834・52147313044)。#583 と合わせた後の自己検査(76件と、R4X-3 の52件)は、Mac の CI では未確認です。
- フランス語の包みは、`review-agent` のジョブには入れません。入れると、`LANGUAGE=fr:ja` の件の旧版の文が変わります。
- 比較の根は、`/tmp` と `TMPDIR` の外に要ります。CI では `RUNNER_TEMP` の下を使います。
- Mac の2つのジョブは、フォルダの固定(スレッドの cwd を移す方法)を、置き場の権限5種・差し替え・信号のケースで固定期待と比べます。

### R4X-3で足した比較

#566 の区間(ヘルプ照合から後)も、新しいジョブを足さず、同じ2つのジョブで流します。[契約](../../docs/design.md#implement-agentのヘルプ照合から後r4x-3)と [件数](../../docs/testing.md#r4x-3の比較)を参照してください。

- `build.py`の`IMPLEMENT_AGENT_CHECKERS`の順に、`check_implement_agent.py`・`check_implement_agent_run.py`を流します。内側の上限は2つの合計に当てます(2つ目には、1つ目が使った残りを渡します)。
- `check_implement_agent_run.py`の期待する最後の行は、Linux が `合格: 3453 件(未実施 0 件)`、Mac が `合格: 501 件(未実施 2946 件)` です。Linux は CI では未確認です。Mac は実機2機種で7件が不一致になり、比較器を直しました(2026-12-27)。直した後は、2機種とも合格しました(run 52147286834・52147313044。2026-12-28)。
- その前に出る`Mac だけの差として認めた形…`の行(Mac は標準出力の12件とログの6件の2行、Linux は標準出力の12件の1行。どれも不一致0件が合格)は、合格にも未実施にも数えません。不一致が1件でもあれば、全体を不合格にします。
- 偽のランナー(`implement_agent_run_fixtures/runner.c`)を`cc`で組みます。実際のホストの CLI は呼びません。
- Mac では、`timeout`の無い形(道 2)だけを固定期待(`implement_agent_run_fixtures/mac_fixed.json`)と比べます。
- 変異の確かめは CI では流しません。手元で`python3 -B native/ci/implement_agent_mutations.py --set run --fixture <絶対パス>`を流します(59件)。

## R4X-4の必須比較と検査専用入口

#567 の `review-agent.sh` の部品は未登録・未配布です。検査専用入口は`review_agent_contract`(cargoのexample)です。[契約](../../docs/design.md#review-agentのランナーを起動する前までr4x-4)と [実行手順・件数](../../docs/testing.md#r4x-4の比較)を参照してください。

- 比較は`build`・`verify-universal`に入れず、必須の2つのジョブで流します(2026-11-12 12:59の決定)。

| ジョブ | 順 | 機種 | 上限 |
|---|---|---|---|
| `review-agent` | `build`の後 | 4機種 | 85分 |
| `review-agent-universal` | `combine`の後 | Mac 2機種 | 35分 |

- 上限は`check_workflow.py`の`R4X4_TIMEOUTS`と`native.yml`に書きます。実測から決めました([docs/testing.md](../../docs/testing.md#時間と上限r4x-5))。
- 3つの比較器を合わせた内側の上限は、ジョブの上限から準備の2分と、自己検査などの余りの10分(`REVIEW_AGENT_SPARE_MINUTES`)を引いた値です(`build.py`の`review_agent_timeout`。73分と23分)。
- ジョブの中の順序(`build.py`の`review_agent`・`review_agent_universal`):
  1. 準備: R4X-1 と同じです(Linuxは日本語の包み・`strace`・時刻帯のデータ)。Linuxで`kernel.apparmor_restrict_unprivileged_userns`が0でなければ、`sudo sysctl -w`で0にします(R4G・R4Cと同じ)。
  2. tarを受け取ります。`review-agent`は、2本が同じバイト列であることを`cmp`で確かめます。`review-agent-universal`は、署名と2種類のCPUを確かめます。
  3. `check_bash_text.py`: Linuxは`--bash /usr/bin/bash`、Macは`--expected native/ci/review_agent_fixtures/mac_bash_text.json`を付けます。
  4. `check_review_agent.py`: `review-agent`では、範囲を比較器が機械で決めます(Linuxは`full`、Macは`mac`)。`review-agent-universal`は`--scope mac`を付けます。
  5. `check_review_agent_run.py`(R4X-5。下の節)。Linuxでは、続けて`--awk gawk`の検査も流します。
  6. 自己検査`test_check_bash_text.py`・`test_review_agent.py`・`test_review_agent_run.py`。Linuxでは`R4X4_TEST_FIXTURE`に実行物の絶対パスを渡します。
- 最後の行が合格の形でなければ、`build.py`が失敗にします。Linuxの比較は`未実施 0 件`、字の扱いは`不一致 0 件`であることも確かめます。
  - 期待する最後の行は、Linuxが`合格: 6407 件(未実施 0 件)`、Macが`合格: 4513 件(未実施 1870 件)`です(R4X-5 で3件、#582 で2件を足しました。足した後の Mac の実機は未確認)。
- `mac_bash_text.json`と`mac_measured.json`には、Macの2機種(arm64・x86_64)の実機で測った値が入っています。空か、無い機種の比較は、必ず不合格になります。
  - `mac_measured.json`には、測った期待(`cases`)と、測ったbashに訳のデータが在ったか(`translations`)と、測ったbashの版とlibintl(`bash`)を、機種ごとに書きます。
  - 期待は、gettextのlibintlとつながったbash 5.2.21だけで測ります。CIのMacはbashを動かさないので、この記録を比べる前に確かめ、無いか違えば止まります。
- CIの比較には`R4X4_SIMULATE_MAC`を渡しません(模擬は合格に数えないため)。
- `quality()`は、`cargo test --locked -p dev-workflow-cli --example review_agent_contract -- --skip environment_guard:: --skip host_check::`を実行します。
- `build`/`reproduce`は、`review_agent_contract`を`CI_BINARIES`の1つとして各2回作ります。配布用の`native-dist.tar`には入りません。
- `distribution`の`needs`の末尾に、2つのジョブを足しました。

比較器の引数:

| 引数 | 使い方 |
|---|---|
| `check_review_agent.py --fixture <絶対パス>` | 全件の比較。`--scope {full,mac}`・`-j <数>`(上限8)を付けられます |
| `--groups <群,群>`・`--case <名前の一部>`・`--stages`・`--old-only` | 一部だけの確かめ。合格に数えません(終了値3) |
| `--write-case-lists`・`--write-closed-fds`・`--write-backslash`・`--write-mac-list`・`--write-mac-fixed`・`--write-mac-measured`・`--write-mac-unbound` | 固定ファイルを作り直します。合格に数えません |
| `--measure-unbound <JSON>`・`--measure-real-cut <JSON>` | 測定だけ。`--bash`が要ります(後のほうはMacだけ)。合格に数えません |
| `check_bash_text.py --fixture <絶対パス> --bash <絶対パス>` | その場でbash 5.2.21を流して比べます。Macでは`--write-mac <JSON>`を足すと、結果を書きます |
| `check_bash_text.py --fixture <絶対パス> --expected <JSON>` | Macだけ。書いた結果と比べます |

CIのジョブの手元での再現(リポジトリ直下):

```sh
python3 -B native/ci/build.py review-agent --platform linux-x86_64
python3 -B native/ci/build.py review-agent-universal --platform macos-arm64
```

次はCIでは流しません。手元の基準の容器で流します(cargo が要ります)。

```sh
python3 -B native/ci/review_agent_mutations.py --fixture <review_agent_contract の絶対パス>   # Rust のソースへの変異の確かめ(42本)
```

## R4X-5の必須比較

#568 の比較は、新しいジョブを足さず、R4X-4 の `review-agent`・`review-agent-universal` の中で、`check_review_agent.py` の次に流します。[契約](../../docs/design.md#review-agentの起動から後と出力の正規化r4x-5)と [実行手順・件数](../../docs/testing.md#r4x-5の比較)を参照してください。

- 比較器は `check_review_agent_run.py --fixture <review_agent_contractの絶対パス>` です。自己検査 `test_review_agent_run.py` も同じジョブで流します。
- Linux では、準備で `jq`・`libjq1`(`1.7.1-3ubuntu0.24.04.4`)・`mawk`(`1.3.4.20240123-1build1`)・`gawk`(`1:5.2.1-2ubuntu0.1`)を入れます。比較の旧版は、`awk` に mawk を使います。CI の Linux の `awk` の先は gawk なので、固定しないと旧版の結果が変わります(run 52324089580)。版が違えば不合格になります。Ubuntu がこの版を配らなくなると、CI は止まります。そのときは、新しい版で旧版の側を測り直して値を替えます。
- 最後の行が合格の形でなければ、`build.py` が失敗にします。期待する最後の行は、Linux が `合格: 8145 件(未実施 0 件)`、Mac が `合格: 1204 件(未実施 6936 件)` です。
- 上限は `check_workflow.py` の `R4X4_TIMEOUTS` と `native.yml` に書きます。85分と35分です。実測は [docs/testing.md](../../docs/testing.md#時間と上限r4x-5) にあります。
- 比較の CI には `R4X5_SIMULATE_MAC` を渡しません(模擬は合格に数えないため)。
- 変異の確かめは CI では流しません。手元で `python3 -B native/ci/review_agent_mutations.py --set run --fixture <絶対パス>` を流します(68件)。
- 共用の関数の変異を両側の比較器で確かめる `agent_shared_mutations.py` も、CI では流しません([手順](../../docs/testing.md#両側で確かめる変異582)。65件)。
- コマンドをまたいで使う部品の変異を流す `shared_mutations.py` も、CI では流しません([手順](../../docs/testing.md#共通の部品の変異615)。48件)。一覧の形と字面は、自己検査 `scripts/test_shared_parts.py` が毎回確かめます。

| 引数 | 使い方 |
|---|---|
| `--groups <群,群>`・`--case <名前の一部>`・`--shard <組>/<数>` | 一部だけの確かめ。合格に数えません(終了値3) |
| `--old-only <回数>` | 旧版だけを流し、揺れが無いかを見ます(終了値3) |
| `--awk gawk` | gawk の旧版で字が壊れる2件だけの検査。最後の行は `合格(gawk): 2 件(不一致 0 件)` です。Linux のジョブで必ず流します |
| `--result <JSON>`・`--merge <JSON…> --write-fixed <フォルダ>` | 分けて流した結果をまとめ、固定ファイルを作り直します |

## R4Jの必須比較

#498 の `issue-body.py` の移植(5 コマンド)は未登録・未配布です。検査用の入口は `cargo test --test issue_body`(`harness = false`)で、製品の CLI には登録しません。比較器は `check_r4j.py`(起動と記録の道具は `r4j_probe.c`、自己検査は `test_r4j.py`、固定期待は `native/fixtures/r4j/`)です。

```bash
python3 -B native/ci/build.py r4j --platform linux-x86_64
```

- 比較は `build`・`verify-universal` に入れず、必須のジョブ `r4j` で流します(2026-11-12 12:59 の決定)。`build` の後に 4 機種で流し、`build` の成果物は受け取りません(`r4u` と同じ形)。`actions/setup-python` の 3.10.11 の後に `build.py prepare` を流し、`build.py r4j` がジョブの中で検査用の実行物を作ります。
- `build.py r4j` は、Rust が 1.99.1 で CPython が 3.10.11 であることを確かめてから、`R4J_PYTHON` にその Python を渡して `cargo test --locked -p dev-workflow-cli --test issue_body -- --r4j-compare` を流します。比較の失敗は致命です。ジョブ `quality` の `cargo test --locked` は比較の引数を渡さないので、`R4J の比較は流していない: ` の 1 行を出すだけです。
- 比較器は、旧版と Rust を同じ入力・同じ偽の gh・git・ssh で起動して全バイトで比べる群と、検査の入口の固定期待の群 `timeout-limits` と、既存のテスト `scripts/test_issue_body.py` を Rust の検査入口へ向けて流す群 `existing`(差し替えた `SCRIPT` を起動したテストがちょうど 91 件)を流します。比較器と自己検査は同時に流れ、全体の上限は 1200 秒です。
- ジョブの上限は 30 分です。式は `build.py` の `R4J_COMMAND` の横にあります: 比較 1 回の上限 20 分 + 準備とビルド約 7 分(R4U のジョブの全体が最も長い機械の 3 分 21 秒〈run 43157591744〉の約 2 倍の見込み。未確認)+ 余裕 3 分。
- 実測(手元の Linux x86_64。CI の実測は PR の CI で記録する): `build.py r4j` の全体 2 分 51 秒(ビルドを含む。2026-11-28)、比較 2535 件(一致 2530・記録だけ 5)・163.5 秒。
- `distribution` は、このジョブの成功も待ちます(#603)。`check_workflow.py` は、操作の名前(`r4j`)・必須のジョブ・上限 30 分・比較の前の Python 3.10.11 を、既存の行を書き換えない r4j だけの行で確かめます(`test_native_ci.py` の `R4JConnectionTests`)。


## R4Kの必須比較と検査用実行物

#588 の `implementer-choice.py`(実装の担当の選択の保存)の移植は未登録・未配布です。検査専用の入口は `implementer_choice_contract`(cargo の example)で、製品の CLI には登録しません。

- 契約は [設計のR4K節](../../docs/design.md#実装の担当の選択の保存r4k)、APIは [native/README.md](../README.md#実装の担当の選択の保存r4k)、手順と件数は [testing.md](../../docs/testing.md#r4kの比較)にあります。

```bash
python3 -B native/ci/build.py r4k --platform linux-x86_64
python3 -B native/ci/build.py r4k-universal --platform macos-arm64
```

| ファイル | 役割 |
|---|---|
| `check_implementer_choice.py` | 比較器。旧版とRustを同じ入力で流して比べます |
| `test_implementer_choice.py` | 比較器の自己検査。比較器が、比較の前に自分で流します |
| `implementer_choice_mutations.py` | わざと壊したコピーを、比較器が不合格にすることの確かめ。CIでは流しません |
| `implementer_choice_fixtures/cases.py`・`cases.json` | 件の一覧と、旧版から作った固定期待 |
| `implementer_choice_fixtures/legacy_hooks.py`・`launch.py` | 旧版へ差し込みを当てる起動器と、標準入出力・信号・上限を整える補助 |
| `implementer_choice_fixtures/recorder.c`・`fake_grep.py` | 起動した道具の記録係と、Macで使う代わりの `grep` |

- 比較は `build`・`verify-universal` に入れず、必須の 2 つのジョブで流します(2026-11-12 12:59 の決定)。`build` に足したのは、`implementer_choice_contract` のビルドと単体検査だけです。#603 の後は、単体検査は `quality` が流します。
  - 単体検査は、取り込んだ部品の検査を外して流します。外す名前は、`build.py` の `R4K_IMPORTED_SKIPS` の 2 つ(`environment_guard::`・`diff_snapshot::`)です。
  - `r4k`: `build` の後の 4 機種です。2 回のビルドが同じことを `cmp` で確かめてから、1 回目の 1 本で比べます(#516)。
  - `r4k-universal`: `combine` の後の Mac 2 機種です。署名と、CPU が `arm64 x86_64` であることを確かめてから比べます。
- 旧版は、`actions/setup-python` の 3.10.11 と、`build.py prepare` が入れる PyYAML 6.0.3 で動かします。版が違えば、比較器が止まります。
- Linux では、bash 5.2.21(Ubuntu 24.04 の版)が必要です(2026-11-12 00:35 の決定)。違う版では、ほかに違いが無くても、全件の比較は不合格で終わります。
- ジョブの上限は、どちらも 15 分です(`check_workflow.py` の `R4K_TIMEOUTS`)。式は、比較の上限 10 分(`build.py` の `R4K_TIMEOUT`)× 1 回 + 準備 3 分(`R4K_PREPARE_MINUTES`)+ 余り 2 分(`R4K_SPARE_MINUTES`)です。
  - 比較の上限は、実機での最長 279 秒の 2 倍を 5 分単位に切り上げた値です。比較は、Intel の Mac(`macos-15-intel`)で 222 秒と 279 秒、Apple の Mac(`macos-15`)で 133 秒でした。準備(ジョブの始まりから `build.py prepare` の終わりまで)は、4 回の実測で 41〜68 秒でした。本番のジョブがする成果物の受け取りは測っていません。
  - この実測は、確かめ用のブランチで、その機種だけのビルド(署名なし)を流した物です。CI の本番の 2 つのジョブの時間は未確認です。
- Mac では、`secret-set` の件を固定期待と比べます。bash 4.0 以上と GNU の `grep` が無いためです。どの件でも、置き場が流す前と同じことと、残った道具が旧版の数(固定期待の `left`)以下であることも確かめます。元からある `grep` の件(`tools-mac-system-grep`)は、本物の Mac では流した件に数えます。流さない件と理由は [testing.md](../../docs/testing.md#macで流さない件r4k) にあります。
- `mac-tools` の成果物は使いません(#569 の道具を待つと、ジョブの始まりが遅くなるため)。
- `distribution` は、2 つの検査の成功も待ちます(#603)。必須のジョブの一覧(`REQUIRED_NATIVE_JOBS`)には、`r4j` のすぐ後ろに足しました。ジョブが無いと `check_workflow.py` が失敗します。
- `check_workflow.py` は、操作の名前・上限・比較の前の Python 3.10.11・機種・`needs` を確かめます。`test_native_ci.py` の `R4KConnectionTests` は、`build.py` の流れと、これらの検査が壊れた形を拒むことを確かめます。
- `implementer_choice_contract` は配布物に入れません。

## R4Qの必須比較と検査用実行物

#494の品質の実行の子の監督(旧`check-process.py`と`loop-supervisor.py`)は未登録・未配布です。検査用の入口は、テストの実行物`r4q`(`crates/cli/tests/r4q.rs`。`harness = false`)で、製品のCLIには登録しません。
契約は [設計のR4Q節](../../docs/design.md#r4q品質の実行の子の監督)、APIは [native/README.md](../README.md#r4q品質の実行の子の監督)、手順と件数は [testing.md](../../docs/testing.md#r4qの比較)にあります。

- 比較は、2026-11-12 12:59の決定のとおり、`build`と`verify-universal`に入れず、必須ジョブ`r4q`で流します。
  - テストの引数`--r4q-compare`を受けたときだけ、`check_r4q.py --rust <今回のテスト実行物>`と`test_r4q.py`を起動します。どちらかの失敗・未実行・時間切れでテストが落ちます。
  - 引数が無いとき(ジョブ`quality`の`quality()`が流す、`--r4q-compare`を付けない`cargo test --locked`)は、`R4Q の比較は流していない: `で始まる1行を出して終了0にします。比較の合格には数えません。
- ジョブ`quality`(#603の前は`build`)に残るのは、単体テスト(`r4q_units`)と`cargo clippy --all-targets`の検査だけです。`reproduce`と`verify-universal`はR4Qを流しません。
- R4Qは検査用の実行物を別に作らず、`CI_BINARIES`・`BUILD_FILES`・`UNIVERSAL_FILES`と、配布用の`native-dist.tar`の5ファイルは変わりません。

```bash
python3 -B native/ci/build.py r4q --platform linux-x86_64
```

### ジョブ`r4q`と`build.py r4q`

- `.github/workflows/native.yml`のジョブ`r4q`は、`build`の後に、4機種(Linux 2種・Mac 2種。`fail-fast`なし)で流れます。`build`の成果物は使わず、ジョブの中で検査用の実行物を1回だけ作って比べます(`r4u`と同じ形)。2回目の比較はありません。
- 上限はいま60分(ジョブ)、`R4Q_TIMEOUT`は3300秒です。最も長いジョブの所要時間が上限の3分の2を超えたときは、上限を直します。CIの4機種の所要時間と、上限をこの値に決めた理由は、Issue #494とPRの本文に書きます。
- 手順は、checkout・`check_workflow.py`・`actions/setup-python`の3.10.11・`build.py prepare --platform <機械>`・`build.py r4q --platform <機械>`です。
- `distribution`は、このジョブの成功も待ちます(#603)。Mac共通の実行物は比べないので、`combine`の後のジョブも作りません。
- `build.py r4q`は、`--platform`が必須です。
  - Rustが`1.99.1`であることを確かめます。
  - 比べるPython(`R4Q_PYTHON`。無ければ実行中のPython)を確かめます。CPython 3.10.11・標準ライブラリの固定の一覧が本家と同じ・Linuxでは`os.pidfd_open`と`signal.pidfd_send_signal`があること(自分への pidfd と signal 0 の呼出しも含む)です。確かめの結果は、比較の前にログへ出します。違えば比較の前に止まります。
  - Mac 2種は、`xcrun`でSDKの`sys/errno.h`の`ELAST`を読み、errnoの文の表の最後の番号(107)を超えないことを確かめます。
  - 確かめた後、その Python を`R4Q_PYTHON`に渡して、`cargo test --locked -p dev-workflow-cli --test r4q -- --r4q-compare`を流します。Linuxは配布と同じmuslの対象(`--target <CPU>-unknown-linux-musl`)で流します。
  - 全体の上限は`R4Q_TIMEOUT`(3300秒。ジョブの上限より短くします)です。
- `check_workflow.py`と`scripts/test_native_ci.py`は、ジョブ`r4q`の形(`build`の後・4機種・上限・手順)と、必須のジョブの数え方を確かめます。

### `check_r4q.py`と`test_r4q.py`

- 比較器`check_r4q.py`は、旧版・固定期待(`native/fixtures/r4q/`)・Rustを比べます。部品は`r4q_legacy_parent.py`(旧版の親)・`r4q_fake_monitor.py`(偽の監督)・`r4q_probe.c`(品質コマンドの代わりに動く観測用のプログラム。`cc`で組みます)です。
  - 旧版の親は、review-guardと同じく`importlib`で`check-process.py`を読み込んで`run_command`を呼びます。
  - 偽の監督は、本物の監督が書かない記録と通知(壊れた JSON・nonce の違いなど)を、親へ返すために使います。
  - Mac用の確かめと、Macで行わなくてよいケースの閉じた一覧は、[testing.md](../../docs/testing.md#r4qの比較)にあります。
  - 時間切れを待つケースは、`r4q_probe.c`の`--ready`が書く時刻で、用意が時間切れより前に済んだことを確かめてから比べます(#577)。済んでいない回は、時間切れを長くして基準の組から流し直し、最後まで済まなければ不合格にします。決まりは[testing.md](../../docs/testing.md#r4qの比較)にあります。
- 自己検査`test_r4q.py`は、わざと誤った Rust の代わり(旧版のコピーを1か所だけ変えたもの)を`--rust`へ渡し、比較器が不合格にすることを確かめます。ケースの欠落・重複・0件・skip・時間切れ・両側の同じ誤り・基準でない Python・外すべき変数の残り・残った一時フォルダとプロセスも、不合格にします。
  - 品質コマンドか監督の始まりを遅らせて、流し直して合格すること、いつも遅ければ不合格になることを確かめます。TERM を送らない誤りと、早く止める誤りが、流し直しで隠れないことも確かめます(#577)。
  - 比較器を KILL した後も、補助が保持した子が30秒以内に回収されることを、Linuxで確かめます。
- 件数: 必須のケースはLinuxが832件、Macが589件(PR #552の1回目のPR用のCI〈Nativeのrun 45962269782〉で、Mac 2台とも流しました。固定期待のOS依存などで落ちたので直しました。直した後の結果は、Issue #494とPRの本文に書きます)。自己検査は70件です。ケースの一覧は、件数とSHA-256を比較器の`CASE_LIST`に固定し、欠けと重なりは不合格にします。

## R4Nの必須比較と検査用実行物

#546 の `publish-guard.py`(確認済み SHA の公開)の移植は未登録・未配布です。検査専用の入口は `publish_guard_contract`(cargo の example)です。比較器は `check_r4n.py`、比較器の自己検査は `test_r4n.py` です。

```bash
python3 -B native/ci/build.py r4n --platform linux-x86_64
python3 -B native/ci/build.py r4n-universal --platform macos-arm64
```

- 比較は `build`・`verify-universal` に入れず、必須の 2 つのジョブで流します(2026-11-12 12:59 の決定)。`build` に足したのは、`publish_guard_contract` のビルドと単体検査(`cargo test --locked -p dev-workflow-cli --example publish_guard_contract -- --skip diff_snapshot::`。#603 の後は `quality` が流します)だけです。
  - `r4n`: `build` の後の 4 機種です。2 回のビルドが同じことを `cmp` で確かめてから、1 回目の 1 本で比べます(#516)。
  - `r4n-universal`: `combine` の後の Mac 2 機種です。署名と、CPU が `arm64 x86_64` であることを確かめてから比べます。
- 旧版は、`actions/setup-python` の 3.10.11 で動かします。版か標準ライブラリが本家と違えば、比較器が止まります。
- Linux では、比較の前に、AppArmor が止めている利用者の名前空間を許します(`r4n_prepare`。R4G・R4C と同じ)。比較器には `--require-netns` を付けます。ネットワークの名前空間を作れなければ失敗です。Mac には同じ仕組みが無いので付けません。
- 比較器の自己検査は、比較器が比較の前に自分で流します。ジョブでは別に流しません。
- 比較器の `--jobs` は、機械の CPU の数(上限 4。`build.py` の `R4N_MAX_JOBS`)です。CI では、Mac arm64 が 3、ほかの 3 機種が 4 になりました(下の run)。短い時間の上限と信号のケースは、起動が遅れると境目に近づくため、CPU の数より多くは流しません。
- ジョブの上限は、どちらも 110 分です(`check_workflow.py` の `R4N_TIMEOUTS`)。式は、比較の上限 90 分(`build.py` の `R4N_TIMEOUT`)× 1 回 + 準備 5 分 + 余裕 15 分です。
  - CI の実測(2026-12-26。Native の run 51907012373・attempt 4・commit `eb818aa`)は次のとおりです。6 つとも合格しました。

    | ジョブ | 比較の時間(自己検査を含む) | そのうち自己検査 | 件数 | ジョブ全体 |
    |---|---|---|---|---|
    | `r4n` Linux x86_64(`--jobs 4`) | 916.5 秒 | 75.2 秒 | 1,400 件 | 約 16 分 |
    | `r4n` Linux arm64(`--jobs 4`) | 700.5 秒 | 43.9 秒 | 1,400 件 | 約 12 分 |
    | `r4n` Mac x86_64(`--jobs 4`) | 1,954.0 秒 | 210.6 秒 | 1,378 件(未実施 21 件) | 約 34 分 |
    | `r4n` Mac arm64(`--jobs 3`) | 1,812.0 秒 | 136.7 秒 | 1,378 件(未実施 21 件) | 約 31 分 |
    | `r4n-universal` Mac x86_64(`--jobs 4`) | 1,937.8 秒 | 216.5 秒 | 1,378 件(未実施 21 件) | 約 34 分 |
    | `r4n-universal` Mac arm64(`--jobs 3`) | 1,810.9 秒 | 122.3 秒 | 1,378 件(未実施 21 件) | 約 31 分 |

  - 90 分(5,400 秒)は、最も長い 1,954.0 秒の約 2.8 倍です。`r4l` の前例(実測の最長 954 秒に対して 2,400 秒)は約 2.5 倍です。
  - この実測は、`SIGINT` を送る前の 0.5 秒の待ち(#585)を足す前の値です。足した後は、約 40〜50 秒増えると推測します(未確認)。
  - 手元の Linux x86_64 の実測(2026-12-25。自己検査を含む)は次のとおりです。

    | 流し方 | 件数 | 全体の時間 | CPU 時間(user + sys) |
    |---|---|---|---|
    | 16 CPU・`--jobs 6`(群 `existing` の前) | 1,399 件 | 806 秒 | 2,046 秒 |
    | 4 CPU に絞る(`taskset`)・`--jobs 4`・ほかの処理と同時 | 1,400 件 | 1,729 秒 | 約 3,121 秒 |

  - Mac は、残った子を後から数える時点(`RESIDUE_LATER`)が 20 秒後です(Linux は 11 秒後)。親が止まった後も続く確かめの子が、遅い Mac でも後の git を起動し終えてから数えるためです。
- 比較器の中の上限は次のとおりです。上の 6 つのジョブ(子の比較器の上限が見積もりの 6 倍の時点)は、どれにも当たらずに合格しました。2 倍にした後の CI は未確認です。
  - 1 回の起動の上限は 120 秒です(`check_r4n.py` の `RUN_TIMEOUT`)。手元の最長は、実時間の 30 秒を待つ件で約 31 秒、ほかで約 6 秒です。
  - 群 `existing` の上限は 900 秒です。手元の最長は約 12 秒、CI の最長は 17.3 秒です。
  - 子の比較器の上限は、900 秒 + 見積もりの 2 倍です(`WORKER_BASE`・`WORKER_FACTOR`)。比較の上限より先に当たる値にします。子が自分で片付けて止まるためです。

    | `--jobs` | 子の上限 | 猶予 2 分を足した値 | 自己検査と準備の見込み 10 分も足した値 |
    |---|---|---|---|
    | 3(Mac arm64) | 約 73 分 | 約 75 分 | 約 85 分 |
    | 4(ほか) | 約 58 分 | 約 60 分 | 約 70 分 |

  - 自己検査を除いた Mac の実測(約 28〜29 分)に対する余裕は、Mac arm64 が約 2.6 倍、Mac x86_64 が約 2.0 倍です。
  - `test_r4n.py` が、どちらの `--jobs` でも 90 分に収まることを確かめます。
- Mac の未実施は 21 件です。理由は「`/dev/full` が無い」だけです(標準出力か標準エラーの行き先が `/dev/full` のケース)。
  - 比較器は、件名と理由を 1 行ずつ出し、最後の行に `未実施 21 件(成功に数えない)` と書きます。合格の件数には数えません。
  - Mac で流すのは 1,383 件です。Linux の 1,405 件との差は、この 21 件と、Linux だけで作る 1 件(`url-int-e2big`。Mac には 1 つの引数の長さの上限が無い)です。
  - 書けない出力の確かめは、読み手を閉じた pipe のケース(15 件)が Mac にも残ります。
  - Linux では外しません。`/dev/full` が無ければ不合格です。件数は `test_r4n.py` で固定しています。
- 群 `existing` は、既存の `scripts/test_publish_guard.py` の 22 件を検査入口に向けて流します。比較の 1 件として数えます。流れたテストがちょうど 22 件でないとき、飛ばしたテストがあるときは不合格です。
- `distribution` は、2 つの検査の成功も待ちます(#603)。必須のジョブの一覧(`REQUIRED_NATIVE_JOBS`)の末尾に足したので、ジョブが無いと `check_workflow.py` が失敗します。merge の前に、管理担当が 2 つのジョブを含む全ジョブの成功を確かめます。
- `check_workflow.py` は、操作の名前・上限・比較の前の Python 3.10.11・機種・`needs` を確かめます。`test_native_ci.py` の `R4NConnectionTests` は、`build.py` の流れと、これらの検査が壊れた形を拒むことを確かめます。
- `publish_guard_contract` は配布物に入れません。

## R4Lの必須比較と検査用実行物

#547のloop-startupの起動先の解決(旧`loop-startup.py`)は未登録・未配布です。検査用の入口は`loop_startup_contract`(cargoのexample)で、製品のCLIには登録しません。

- 契約は [設計のR4L節](../../docs/design.md#loop-startupの起動先の解決r4l)、APIは [native/README.md](../README.md#loop-startupの起動先の解決r4l)、手順と件数は [testing.md](../../docs/testing.md#r4lの比較)にあります。

```bash
python3 -B native/ci/build.py r4l --platform linux-x86_64
python3 -B native/ci/build.py r4l-universal --platform macos-arm64
```

比較器のファイルは次のとおりです。

| ファイル | 役割 |
|---|---|
| `check_loop_startup.py` | 比較器。事例A〜Lの1464件を、旧版とRustで流して比べます |
| `loop_startup_launch.py` | 起動の入口。標準入出力・上限・信号の扱い・環境を準備し、求められたらアドレスの乱数化を止めてから、対象へ`execve`します |
| `loop_startup_trace.py` | `strace`の記録の読取りと、故障を入れる位置の計算 |
| `loop_startup_hooks.py` | 旧版に、検査専用の差し込み(時計・故障・差し替え)を与える包み |
| `loop_startup_probe.py` | 旧版の計装(刻みと、開いたfdの数の記録) |
| `test_loop_startup.py` | 比較器自身の検査(103件) |
| `loop_startup_fixtures/` | 固定期待・Macで飛ばす事例の一覧・要るfdの数・作り直しのスクリプト |

- `quality()`は、`cargo test --locked -p dev-workflow-cli --example loop_startup_contract`を、取り込んだ部品の単体検査を外して実行します。外す名前は、`build.py`の`R4L_IMPORTED_SKIPS`の2つ(`r4g_support::`・`environment_guard::`)です。
- Linux2種・Mac2種の`build`/`reproduce`は、`loop_startup_contract`を`CI_BINARIES`の1つとして各2回作り、tarに入れます。配布物には入りません。
- 比較は`build`・`verify-universal`には入れず、必須の2ジョブで流します(2026-11-12 12:59の決定)。
  - `r4l`: `build`の後に4機種で流します。2回のビルドが同じことを`same_builds`で確かめてから、`1/`だけを比べます。Linuxで`strace`が無ければ、`apt-get`で入れます。
  - `r4l-universal`: `combine`の後にMac 2機種で流します。署名と2種類のCPUを確かめてから比べます。Linuxの名前を渡すと失敗します。
  - どちらも、`actions/setup-python`の3.10.11の後に`build.py prepare`を流します。比較器は、自分を動かしたPythonで旧版を動かします。本家の3.10.11でなければ止まります。
  - どちらも、比較器自身の検査を省かずに、1回だけ流します。
- `distribution`は、2つの検査の成功も待ちます(#603)。必須のジョブの一覧(`REQUIRED_NATIVE_JOBS`)には足しました。
- `check_workflow.py`は、2つのジョブの機種と`needs`(`R4L_JOBS`)・上限(`R4L_TIMEOUTS`)・比較の前のPython 3.10.11を確かめます。`test_native_ci.py`の`R4LConnectionTests`が、`build.py`の流れとワークフローの形を確かめます。
- 上限は、`r4l`が60分、`r4l-universal`が55分です。比較器1回の上限(`R4L_TIMEOUT`)は2400秒(40分)です。
  - 準備の見込み(`R4L_PREPARATION_MINUTES`)は、`r4l`が10分、`r4l-universal`が5分です。40分に足した値は50分と45分で、どちらもジョブの上限より小さいです。
  - Ubuntu 24.04の容器の実測は659秒、CIの実測(2026-12-26)はLinuxが954秒・789秒、Macが485秒・175秒です。根拠は [testing.md](../../docs/testing.md#r4lの比較)にあります。
- Linuxで全件に合格するには、CIと同じ版の環境(Ubuntu 24.04・glibc 2.39)が要ります。違う版の機械では、`I`の2件が理由つきで不合格になります。
  - dockerの容器で流すときは、`--security-opt seccomp=unconfined`(アドレスの乱数化を止めるため)と`--cap-add SYS_PTRACE`を付け、`/tmp`をtmpfsにしません。
- 比較器は、比べる前に旧版の標準ライブラリの`.pyc`を1回だけ作り直します。比べる起動では、旧版に`.pyc`を書かせません。
- Macでは、固定の一覧(`mac-unsupported.json`)の376件を飛ばします。飛ばした事例が一覧とちょうど同じときだけ合格にし、成功に数えません。Linuxでは、未実施は0件が必須です。

`r4l`のMac 2機種(2026-12-26のNativeのrun 51803868072)と、`r4l-universal`の2機種(同じ日のNativeのrun 51907012373・attempt 4)で、次の3つを確かめました。

- ジョブが上限の中で終わること。`r4l`の比較は485秒(x86_64)と175秒(arm64)、`r4l-universal`の比較は464秒(x86_64)と198秒(arm64)でした。
- パイプの`st_blksize`の値。比較器が始めに出力します。どれも16384でした。
- fdの上限による未実施が0件であること。softの上限はどれも10240で、要る数の最大1540より大きいためです。

## R4P-1の必須比較と検査用実行物

#601の許可の仲介の判定(旧`loop-permission.py`)は未登録・未配布です。検査用の入口は`loop_permission_contract`(cargoのexample)で、製品のCLIには登録しません。

- 契約は [設計のR4P-1の節](../../docs/design.md#許可の仲介の判定r4p-1)、APIは [native/README.md](../README.md#許可の仲介の判定r4p-1)、手順と件数は [testing.md](../../docs/testing.md#r4p-1の比較)にあります。

```bash
python3 -B native/ci/build.py r4p --platform linux-x86_64
python3 -B native/ci/build.py r4p-universal --platform macos-arm64
```

比較器のファイルは次のとおりです。

| ファイル | 役割 |
|---|---|
| `check_loop_permission.py` | 比較器。組A〜Eを、旧版とRustで流して比べます |
| `test_loop_permission_native.py` | 比較器自身の検査(28件) |
| `loop_permission_mutations.py` | 変異(ソースをわざと壊し、比較器が気づくかを見る検査)。CIでは流しません |
| `loop_permission_fixtures/driver.py` | 旧版を動かす側(R4P-1・R4P-2で共通)。1つのプロセスの中で、旧版の`main`を件ごとに呼びます |
| `loop_permission_fixtures/world.py`・`fixed_cases.py`・`random_cases.py` | 使い捨ての場面・手で選んだ場面・決まった種から作る場面 |
| `check_loop_permission_git.py` | R4P-2(#602)の比較器。組G1〜G8を、旧版とRustで流して比べます |
| `test_loop_permission_git_native.py` | R4P-2の比較器自身の検査(12件) |
| `loop_permission_git_mutations.py` | R4P-2の変異。CIでは流しません |
| `loop_permission_git_fixtures/` | R4P-2の場面(使い捨てのGitのリポジトリ・偽の`git`) |
| `loop_permission_fixtures/gen_char_tables.py` | `char_tables.rs`(`sed`の区切りの文字の判定に使う表)の生成と照らし合わせ |

- `quality()`は、`cargo test --locked -p dev-workflow-cli --example loop_permission_contract`を、取り込んだ部品の単体検査(`environment_guard::`・`host_check::`・`publish_guard::`)を外して実行します。その後に`gen_char_tables.py --check`を流します。
- Linux2種・Mac2種の`build`/`reproduce`は、`loop_permission_contract`を`CI_BINARIES`の1つとして各2回作り、tarに入れます。配布物には入りません。
- 比較は`build`・`verify-universal`には入れず、必須の2ジョブで流します(2026-11-12 12:59の決定)。
  - `r4p`: `build`の後に4機種で流します。2回のビルドが同じことを`same_builds`で確かめてから、`1/`だけを比べます。
  - `r4p-universal`: `combine`の後にMac 2機種で流します。署名と2種類のCPUを確かめてから比べます。Linuxの名前を渡すと失敗します。
  - どちらも、`actions/setup-python`の3.10.11の後に`build.py prepare`を流します。比較器は、自分を動かしたPythonで旧版を動かします。本家の3.10.11でなければ、比べずに不合格にします。
  - どちらも、R4P-1とR4P-2の2本の比較器を、比較器自身の検査を省かずに、1回ずつ続けて流します。OSの道具は足しません。
- Macの分は、`mac-intel-9`・`mac-apple-6`の中の手順として流れます([まとめ方](#ciのジョブの分け方とまとめ方603))。`distribution`は、`r4p`とこの2つのジョブを待ちます。必須のジョブの一覧(`REQUIRED_NATIVE_JOBS`)は59個です。
- `check_workflow.py`は、2つのジョブの機種と`needs`・上限(`R4P_TIMEOUTS`)・比較の前のPython 3.10.11を確かめます。`test_native_ci.py`の`R4PConnectionTests`が、`build.py`の流れとワークフローの形を確かめます。
- 上限は、どちらのジョブも25分です。
  - 2本の比較器の、起動の合計に掛ける上限(`R4P_TIMEOUT`)は1080秒、比較器の中の期限は、R4P-1が1020秒、R4P-2が660秒です。
  - 準備の見込み(`R4P_PREPARATION_MINUTES`)は5分です(推測)。1080秒に足した値は23分で、ジョブの上限より小さいです。
- 今のソースでは、Macの2機種とも比較の合格と時間は未確認です。CIのLinuxの時間も未確認です。
  - 参考の値: 今のソースより前の版では、IntelのMacの比較は186.7秒で、合格でした(自己検査46.3秒を含む。2026-12-28、確かめ専用のブランチの実行 52298133225)。

## R4V-1の必須比較と検査用実行物

#590のreview-guardの土台と`start`・`take`・`seal`(旧`review-guard.py`)は未登録・未配布です。検査用の入口は`review_guard_contract`(cargoのexample)で、製品のCLIには登録しません。

- 契約は [設計のR4V-1の節](../../docs/design.md#review-guardの土台とstarttakesealr4v-1)、APIは [native/README.md](../README.md#review-guardの土台とstarttakesealr4v-1)、手順と件数は [testing.md](../../docs/testing.md#r4v-1の比較)にあります。

```bash
python3 -B native/ci/build.py r4v --platform linux-x86_64
python3 -B native/ci/build.py r4v-universal --platform macos-arm64 --part universal
```

比較器のファイルは次のとおりです。`check_review_guard.py`と`check_review_guard_mutations.py`のほかは、`review_guard_fixtures/`にあります。

| ファイル | 役割 |
|---|---|
| `check_review_guard.py` | 比較器。群A〜Jの、Linux 6,365件・Mac 6,304件(R4V-1〜3の合計)を、旧版とRustで流して比べます。Macの比較を何本に分けるかは、表`PART_SPLITS`で決めます(Intelは`thin` 2本・`universal` 3本、Appleは1本ずつ) |
| `check_review_guard_mutations.py`・`mutations/` | 変異(わざと入れる不具合)305件(R4V-1が166件・R4V-2が87件・R4V-3が52件)を流す入口と、一覧。CIでは流しません |
| `r4v1_cases.py`・`r4v2_cases.py`・`r4v3_cases.py` | 場面と、機種ごとの固定の件数と、Macの2つのジョブへの割り当て(`PARTS`)。`r4v2_cases.py`はR4V-2(#591)が書きました。`r4v3_cases.py`はR4V-3(#592)が書きました |
| `args_cases.py`・`args_batch.py` | 引数の群の入力と、まとめて流す補助 |
| `harness.py`・`repos.py`・`launch.py`・`probe.c` | 起動と比べ・使い捨てのリポジトリ・起動の形・`git`と`grep`の起動の記録 |
| `wrap.py`・`r4v2_wrap.py`・`r4v3_wrap.py`・`inject_actions.py` | 旧版への差し込みと、地点で起こす動作 |
| `expected/`・`lines.json`・`fields.json`・`tracebacks.json` | 旧版の固定の期待・止まる行の一覧・比べる欄の一覧・呼出履歴を認める件の一覧 |
| `receipts/`・`receipts.py` | 受領書の見本3つと、形の確かめ |
| `selftest.py` | 比較器自身の検査(65件)。比較の前に流れます(`--part`の回は、`thin`の1本目だけが流します) |

- `quality()`は、`cargo test --locked -p dev-workflow-cli --example review_guard_contract`を、取り込んだ部品の単体テストを外して実行します。外す名前は、`build.py`の`R4V_IMPORTED_SKIPS`の7つです。
- Linux 2種・Mac 2種の`build`/`reproduce`は、`review_guard_contract`を`CI_BINARIES`の1つとして各2回作り、tarに入れます。配布物には入りません。
- 比較は`build`・`verify-universal`には入れず、必須の2ジョブで流します。
  - `r4v`: `build`と`mac-tools`の後に4機種で流します。2回のビルドが同じことを`cmp`で確かめてから、`1/`だけを比べます。
  - `r4v-universal`: `combine`と`mac-tools`の後にMac 2機種で流します。署名と2種類のCPUを確かめてから比べます。Linuxの名前を渡すと失敗します。
  - Macは、比較を2つのジョブに分けます。`r4v`は`thin`、`r4v-universal`は`universal`の分です。Intel Macは、それぞれを2本と3本に分けます。`native.yml`の行が本の名前(`part`)を持ち、`build.py`が`--part`で比較器へ渡します。その機種で許されない名前なら、比較の前に止まります。Linuxの行には本の名前が無く、全件を流します。
  - 比較器自身の検査は、`thin`の1本目(Intelは`thin-1`)だけが流します。Macの1本の時間を短くするためです。どの本も必須のジョブなので、検査は減りません。
  - Mac共通の実行ファイルで全件は流していません。R4V-1の確定する版の`--part`なしの全件は、CPUごとの実行ファイルで、Mac 2機種とも合格しました(run 52188602902・2026-12-28)。比較器・場面・Rustを変えたら、確定の前にもう1回ずつ手で流します。Intelは、同じ実行ファイルで全部の本(今は5本)を流して代えられます。Appleは、同じPRに入れる後の単位の、確定する版の1回で代えられます。合格するまで、そのPRを開きません([分け方と決まり](../../docs/testing.md#r4v-1のmacの比較の分け方))。
  - どちらも、比較の前に`s3d_ci.prepare_tools`で道具を用意し、`s3d_ci.environment`の`PATH`で流します。旧版がGNUの`grep`と`bash`を使うためです。
- `distribution`は、2つの検査の成功も待ちます(#603)。必須のジョブの一覧(`REQUIRED_NATIVE_JOBS`)には足しました。
- `check_workflow.py`は、2つのジョブの行(機種と本の名前。`PART_SPLITS`から作った一覧と照らし、不足・余分・重複を不合格にします)と`needs`(`R4V_JOBS`)・上限(`R4V_TIMEOUTS`)・比較の前のPython 3.10.11・道具の受け取りを確かめます。`test_native_ci.py`の`R4VConnectionTests`が、`build.py`の流れ・行ごとの`--part`・ワークフローの形を確かめます。
- 上限は、ジョブが60分ずつ、比較器1回の外側(`R4V_TIMEOUT`)が42分、比較器の内側(`INNER_TIMEOUT`)が40分、準備(`R4V_PREPARATION_MINUTES`)が15分です。
  - R4V-1の時点で、最も遅いIntel Macの`thin`は約1,520秒です。1.5倍の38分が、内側の40分に収まります。1,520秒は、Mac 2機種の全件の実測(2026-12-28)から出した計算値です。分けた形でのMacの実測ではありません([実測と計算](../../docs/testing.md#r4v-1の時間とciの上限))。

## R4V-2の必須比較

#591の`verify`・`attest`・`finalize`・`pr-evidence`は、[R4V-1の必須比較](#r4v-1の必須比較と検査用実行物)と同じ2つのジョブ・同じ比較器・同じ実行物で流れます。R4V-2では、ジョブ・上限・Macの分け方を変えていません。
Intel Macの2本は合格しました(2026-12-28)。Appleは、#592の版でまとめて流し、R4V-2の場面の不一致は0件でした(2026-12-30。[時間と、PRを開く条件](../../docs/testing.md#r4v-2の時間))。

- R4V-2の場面は、Linuxが888件、Macが872件です。R4V-2の時点の全件は、Linuxが5,657件、Macが5,633件で、Macの1本は、`thin`が4,119件、`universal`が5,007件でした。今の件数は[R4V-3の必須比較](#r4v-3の必須比較)にあります。
- R4V-2の担当のファイルは、`r4v2_cases.py`・`r4v2_wrap.py`・`r4v2_lines.json`・`expected/r4v2.json`・`mutations/r4v2.json`です。
- `r4v2_lines.json`は、止まる条件・機密のパスの確かめ・不一致を返す条件ごとの、場面と変異の一覧です。比較器が、流す前に旧版・固定の期待・変異と照らします。
- 群ごとの件数・変異・時間は [testing.md](../../docs/testing.md#r4v-2の比較)、契約は [設計のR4V-2の節](../../docs/design.md#review-guardのverifyattestfinalizepr-evidencer4v-2)にあります。

## R4V-3の必須比較

#592の`run-checks`は、[R4V-1の必須比較](#r4v-1の必須比較と検査用実行物)と同じ2つのジョブ・同じ比較器・同じ実行物で流れます。Intel Macの比較を、2本から5本に分けました。測り直した結果、上限は変えません。
Macの確かめは、2機種とも済みました(2026-12-30。[時間と流し方](../../docs/testing.md#r4v-3の時間))。

- 比較の全件は、R4V-1〜3の合計で、Linuxが6,365件、Macが6,304件です。そのうちR4V-3は、700件と663件です。
- Macの種類ごとの件数は、`thin`が4,397件、`universal`が5,429件です。Appleは、これを1本ずつで流します。
- Intel Macの1本は、`thin-1`が1,626件、`thin-2`が2,771件、`universal-1`が1,833件、`universal-2`が1,822件、`universal-3`が1,774件です。
- R4V-3の担当のファイルは、`r4v3_cases.py`・`r4v3_wrap.py`・`r4v3_lines.json`・`r4v3_mask.py`・`r4v3_mask.json`・`expected/r4v3.json`・`mutations/r4v3.json`です。
- `r4v3_lines.json`は、止まる条件ごとの、場面と変異の一覧です。比較器が、流す前に旧版・固定の期待・変異と照らします。
- `r4v3_mask.py`は、値を伏せる処理の固定の期待`r4v3_mask.json`を、旧版から作ります。Rustの単体テストも、同じ期待と照らします。
- `quality()`の単体検査は、R4V-3で取り込んだ`check_process`のテストも流します。`R4V_IMPORTED_SKIPS`は7つのままです。
- 本の数を変えるときは、`check_review_guard.py`の`PART_SPLITS`と`native.yml`の行を合わせて変えます。決定と理由は[設計](../../docs/design.md#ciの分け方r4v-3)にあります。
- 群ごとの件数・変異・時間は [testing.md](../../docs/testing.md#r4v-3の比較)、契約は [設計のR4V-3の節](../../docs/design.md#review-guardのrun-checksr4v-3)にあります。

## R4M-1・R4M-2の必須比較と検査用実行物

`integrate-guard`の6コマンド(#605の`check`・`exclude`・`worktree`と、#606の`merge`・`stage-resolved`・`commit`)は未登録・未配布です。検査用の入口は`integrate_guard_contract`(cargoのexample)で、製品のCLIには登録しません。

- R4M-2(#606)は、同じ比較器とジョブに件を足しました。契約は [設計のR4M-2の節](../../docs/design.md#integrate-guardのmergestage-resolvedcommitr4m-2)、件数は [testing.md](../../docs/testing.md#r4m-2の比較)にあります。
- R4M-1の契約は [設計のR4M-1の節](../../docs/design.md#integrate-guardの土台とcheckexcludeworktreer4m-1)、APIは [native/README.md](../README.md#integrate-guardの土台とcheckexcludeworktreer4m-1)、手順と件数は [testing.md](../../docs/testing.md#r4m-1の比較)にあります。

```bash
python3 -B native/ci/build.py r4m --platform linux-x86_64
python3 -B native/ci/build.py r4m-universal --platform macos-arm64
```

比較器のファイルは次のとおりです。初めの2つのほかは、`integrate_guard_fixtures/`にあります。起動と比べの土台は、R4Vの`review_guard_fixtures/`を変えずに使います。

| ファイル | 役割 |
|---|---|
| `check_integrate_guard.py` | 比較器。群A〜Pの、Linux 6,338件・Mac 6,286件(`--part mac`は2,028件)を持ちます |
| `check_integrate_guard_mutations.py`・`mutations/` | 変異(わざと入れる不具合)279件を流す入口と、一覧。`--shard <i>/<n>`で組に分けられます。CIでは流しません |
| `guard_cases.py`・`guard_f_cases.py`・`guard_edges.py` | 場面。順に、群A〜EとG〜J・機密指定の部品(群F)・深い入れ子の境目(群K) |
| `guard_merge_cases.py`・`guard_resolve_cases.py`・`guard_stop_cases.py` | R4M-2の場面。順に、`merge`・`stage-resolved`と`commit`・途中で止まる場面と終わり方 |
| `guard_relay.c` | 本物の`git`の前に立つ中継。決めた回だけ、眠る・失敗する・信号を送ります |
| `guard_args_cases.py`・`guard_args_batch.py` | まとめて流す引数の入力と、流す補助 |
| `guard_harness.py`・`guard_repos.py`・`guard_launch.py`・`guard_wrap.py` | 起動と比べ・使い捨てのリポジトリ・起動の形・旧版への差し込み |
| `expected.json`・`edges.json`・`lines.json`・`tracebacks.json` | 旧版の固定の期待・境目の段・止まる行の一覧・呼出履歴を認める件 |
| `accepted.json`・`refused.json`・`counts.json`・`mac_cases.json` | 旧版だけが止まってよい件・Rustだけが止まってよい件・固定の件数・Macで流す件 |
| `guard_selftest.py` | 比較器自身の検査(46件)。比較の前に流れます |

- `quality()`は、`integrate_guard_contract`の単体テストを、取り込んだ部品のテストを外して実行します。外す名前は、`build.py`の`R4M_IMPORTED_SKIPS`の5つです。
- Linux 2種・Mac 2種の`build`/`reproduce`は、`integrate_guard_contract`を`CI_BINARIES`の1つとして各2回作り、tarに入れます。`combine`は、Macの2本を結合して署名します。配布物には入りません。
- 比較は`build`・`verify-universal`には入れず、必須の2ジョブ`r4m`・`r4m-universal`で流します。どちらも`mac-tools`の道具を使います。
- `distribution`は、2つの検査の成功も待ちます(#603)。必須のジョブの一覧(`REQUIRED_NATIVE_JOBS`)には足しました。
- Macの分は、[まとめ方の表](#まとめ方の表)の`mac-intel-tools-2`・`mac-intel-tools-3`・`mac-apple-tools-2`で流します。
- 上限は、ジョブが60分ずつ、比較器の外側(`R4M_TIMEOUT`)が42分、内側(`INNER_TIMEOUT`)が40分、準備(`R4M_PREPARATION_MINUTES`)が15分です。R4Vと同じ値です。目標は1本15分です。Intel Macの比較だけは、1回で20分までです(#606)。
- `check_workflow.py`は、2つのジョブの機種と`needs`(`R4M_JOBS`)・上限(`R4M_TIMEOUTS`)・道具の受け取りを確かめます。`test_native_ci.py`の`R4MConnectionTests`が、`build.py`の流れ・機種ごとの`--part`・ワークフローの形を確かめます。
- R4M-2の版のMacの比較は、2機種とも`--part mac`の2,020件のうち2,007件(認めた差の41件を含む)が合格し、不一致は0件です(Intel 1,440秒・Apple 667秒)。残りの13件は、OSがUTF-8でない名前を拒んだので未実施です。
- 5本目の束の版では、CPUごとの実行ファイルで、Macの全件6,237件も2機種で流しました。6,224件(認めた差の75件を含む)が合格し、不一致は0件、未実施は同じ13件です(Intel 3,955秒・Apple 1,522秒)。Mac共通の実行ファイル(`r4m-universal`)は、PR #625のCIで、`--part mac`の2,020件を2機種で流しました。2,007件が合格し、不一致は0件、未実施は同じ13件です。Mac共通の実行ファイルでの全件は未実施です([実測](../../docs/testing.md#r4m-2の時間とmac))。
- R4M-1の版では、2機種とも`--part mac`の1,876件のうち1,869件(認めた差の38件を含む)が合格し、不一致は0件です(Intel 970秒・Apple 437秒)。残りの7件は、OSがUTF-8でない名前を拒んだので未実施です。その後のMacの全件とMac共通の実行ファイルの結果は、上の行にあります([R4M-1の実測と直した所](../../docs/testing.md#r4m-1のmac))。
