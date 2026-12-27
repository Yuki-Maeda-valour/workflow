//! 診断(R4D)の内部部品。登録しない内部部品であり、製品のコマンドの表にも入口にも載せない。
//!
//! R4D-1 の範囲は `budget`(診断の予算)と `reftable`(専用コピーの reftable の読み取り)だけである。
//! 検査は `tests/diagnostic_reftable.rs` が `#[path]` で読み込む。
//!
//! R4D-3 の範囲は `state`(保護記録の形式の検査)・`paths`(実名と REV の検査)・`private`(参照の名前・中身・解決)である。
//! ファイルの読み書きも Git の起動もしない(子の起動と参照の解決の結果は trait で受け取る)。
//! 検査は `tests/diagnostic_state.rs` が `#[path]` で読み込む。結び付け・専用の管理領域・子の起動の本物の実装は、同じファイルに R4D-3b(#544)が足した。
//!
//! R4D-2 の範囲は `json`(厳密な JSON・base64・確認用の値・応答の符号化)と `reader`(上限付きの読み取り)である。
//! 旧版との比較は `tests/diagnostic_runtime.rs` が `#[path]` で読み込む。
//!
//! R4D-2b の範囲は `runtime`(子の監督・一時フォルダと道具の確かめ・後始末・応答の送出)と `output`(書く役の子の本体)である。
//! OS の操作は `platform::diagnostic_process` に置く。旧版との比較は `tests/diagnostic_supervise.rs` が `#[path]` で読み込む。
//!
//! R4D-3b の範囲は `state` の `State`(保護記録と実物の結び付け)と、`private` の `Private`(専用の管理領域・そこだけを読ませる
//! Git の起動・参照と `HEAD` と object の名前の読み取り)である。旧版との比較は `tests/diagnostic_private.rs` が `#[path]` で読み込む。
//!
//! R4D-4(#486)の範囲は `args`(引数の解析)・`request`(操作の指定の検査と解決)・`profile`(機密指定の読み取り)・`matcher`(式の
//! 変換と検査)・`plan`(除外の計画の型・追加・指紋・公開)である。旧版との比較は `tests/diagnostic_plan.rs` が `#[path]` で読み込む。
//!
//! R4D-5(#487)の範囲は `selection`(除外の判定と範囲の選択)・`views`(7 つの操作の観測)・`entry`(引数から応答の送出までの
//! 入口)である。旧版との比較は `tests/diagnostic_views.rs` が `#[path]` で読み込む。登録と配布は D4 で行う。

pub mod budget;
pub mod reftable;

pub mod paths;
pub mod private;
pub mod state;

// R4D-2
pub mod json;
pub mod reader;

// R4D-2b
pub mod output;
pub mod runtime;

// R4D-4
pub mod args;
pub mod matcher;
pub mod plan;
pub mod profile;
pub mod request;

// R4D-5
pub mod entry;
pub mod selection;
pub mod views;
