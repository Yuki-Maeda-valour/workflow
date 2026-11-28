//! R4A の Python の文字列の部品を `#[path]` で読み込む子モジュール(`chars.rs`・`text.rs`)。
//! 単位 5 で、同じ子モジュールへ `json.rs` を足す(`json.rs` と `text.rs` は `super::chars` を使う)。

// surrogateescape の復号・repr・int() の読み方・Unicode の表を使う。ほかの関数は単位 5 の JSON で使う。
#[allow(dead_code)]
#[path = "../r4a_rest_support/chars.rs"]
pub mod chars;

// 厳密な UTF-8 の復号と `UnicodeDecodeError` の文(`decode_strict`・`DecodeError::message`)だけを使う。
#[allow(dead_code)]
#[path = "../r4a_rest_support/text.rs"]
pub mod text;
