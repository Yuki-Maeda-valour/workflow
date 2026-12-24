//! R4A の残り(#471)の `r4a_rest_support/` の 2 本を、この子のモジュールに読み込む(元のファイルは変えない)。
#[path = "../r4a_rest_support/chars.rs"]
pub mod chars;
#[path = "../r4a_rest_support/json.rs"]
pub mod json;
