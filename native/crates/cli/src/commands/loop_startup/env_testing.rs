//! 取り込んだ S2E のファイル(`pyjson`・`pystr`・`pypath`・`pyvalue`・`error`)の単体テストが使う補助。
//!
//! 元のファイル: `commands/environment_guard/testing.rs`(S2E)。そのまま取り込むと、`specs`・`gitconfig`・`budget`・`fsio` など
//! S2E の大半(R4L が使わない部品)まで連れてくるので、取り込んだ 5 つのファイルのテストが使う 6 つの関数だけをコピーした
//! (中身は元のまま。コピーしたのは `fixture!`・`cps_of`・`to_typed`・`error_of`・`from_hex`・`with_big_stack`)。
//! 固定期待は、元と同じ `native/ci/s2e_fixtures/` を読む(複製しない)。この補助を使うのは、`cargo test` のときだけ。
use serde_json::Value;

/// `native/ci/s2e_fixtures/<名前>` を JSON として読む。
macro_rules! fixture {
    ($name:literal) => {
        serde_json::from_str::<serde_json::Value>(include_str!(concat!(
            "../../../../../ci/s2e_fixtures/",
            $name
        )))
        .expect(concat!($name, " が JSON でない"))
    };
}
pub(crate) use fixture;

/// 文字番号の配列。
pub fn cps_of(value: &Value) -> Vec<u32> {
    value
        .as_array()
        .expect("配列")
        .iter()
        .map(|v| u32::try_from(v.as_u64().expect("数")).expect("範囲内"))
        .collect()
}

use super::error::PyException;
use super::pystr::to_string;
use super::pyvalue::{PyValue, float_repr};
use serde_json::json;

/// 固定期待の「型の印つき」の形。bool・int・float・str・list・dict・none を区別する。
pub fn to_typed(value: &PyValue) -> Value {
    match value {
        PyValue::None => json!({"t": "none"}),
        PyValue::Bool(b) => json!({"t": "bool", "v": b}),
        PyValue::Int(i) => json!({"t": "int", "v": i.to_decimal(0).unwrap()}),
        PyValue::Float(f) => json!({"t": "float", "v": float_repr(*f)}),
        PyValue::Str(s) => json!({"t": "str", "v": s.as_codepoints()}),
        PyValue::Bytes(b) => json!({"t": "bytes", "v": b}),
        PyValue::List(items) => {
            json!({"t": "list", "v": items.iter().map(to_typed).collect::<Vec<_>>()})
        }
        PyValue::Dict(dict) => json!({
            "t": "dict",
            "v": dict.iter().map(|(k, v)| json!([to_typed(k), to_typed(v)])).collect::<Vec<_>>()
        }),
    }
}

/// 固定期待の `{"error": {"type", "msg"}}` と比べる形。
pub fn error_of(error: &PyException) -> Value {
    json!({"type": error.type_name, "msg": to_string(error.message.as_codepoints())})
}

pub fn from_hex(text: &str) -> Vec<u8> {
    (0..text.len() / 2)
        .map(|i| u8::from_str_radix(&text[i * 2..i * 2 + 2], 16).unwrap())
        .collect()
}

/// 入れ子が 1000 段近い入力を、debug ビルドでも溢れない大きさのスタックで流す。
pub fn with_big_stack(test: impl FnOnce() + Send + 'static) {
    std::thread::Builder::new()
        .stack_size(256 * 1024 * 1024)
        .spawn(test)
        .expect("スレッドを作れる")
        .join()
        .unwrap_or_else(|panic| std::panic::resume_unwind(panic));
}
