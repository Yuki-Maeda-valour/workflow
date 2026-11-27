//! R4A の Python の文字列の部品(`chars.rs`)を `#[path]` で読み込む子モジュール。
//! 単位 5 で、同じ子モジュールへ `json.rs` を足す(`json.rs` は `super::chars` を使う)。

// surrogateescape の復号・repr・int() の読み方・Unicode の表を使う。ほかの関数は単位 5 の JSON で使う。
#[allow(dead_code)]
#[path = "../r4a_rest_support/chars.rs"]
pub mod chars;
