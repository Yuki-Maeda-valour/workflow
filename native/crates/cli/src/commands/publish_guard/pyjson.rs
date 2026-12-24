//! R4A の Python の文字列の部品を `#[path]` で読み込む子モジュール(`chars.rs`・`text.rs`)。
//! `json.rs`(Python の `json.loads` の写し。単位 3 の origin の判定と、単位 5 の照合の JSON)も、同じ子モジュールへ読み込む
//! (`json.rs` と `text.rs` は `super::chars` を使う)。

// surrogateescape の復号・repr・int() の読み方・Unicode の表を使う。ほかの関数は単位 5 の JSON で使う。
#[allow(dead_code)]
#[path = "../r4a_rest_support/chars.rs"]
pub mod chars;

// 厳密な UTF-8 の復号と `UnicodeDecodeError` の文(`decode_strict`・`DecodeError::message`)だけを使う。
#[allow(dead_code)]
#[path = "../r4a_rest_support/text.rs"]
pub mod text;

// `loads_text`・`PyJson`・`JsonPolicy` を使う(`dumps` などは使わない)。
#[allow(dead_code)]
#[path = "../r4a_rest_support/json.rs"]
pub mod json;
