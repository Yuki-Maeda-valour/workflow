//! 旧版の `json_object`(:126-133)と `json.loads` の入れ子の上限(「維持する動作」4)。
//!
//! - 読み手は R4A の `r4a_rest_support/json.rs` の `loads_text`。`JsonPolicy.depth` に、呼出しの場所で通る入れ子の
//!   段の数(「1000 − 呼出しの場所での Python の段の数 − 1」。`read_snapshot` は 990)を当てる。越えると
//!   `RecursionError`(配列か辞書の文)になる。定数(`NaN` など)は、開いた入れ物の数が上限と同じなら
//!   `RecursionError`(`… while calling a Python object`)になる(R4A の `constant`)。
//! - 上限の近くの読取りの誤り: 旧版の C の走査器は、走査の途中の誤り(下の [`DEEP_ERRORS`] の 7 種)の例外を、
//!   `JSONDecodeError` の型を呼んで作る。その呼出しは再帰の数を使う(型の呼出しで +1・`__init__` の段で +2・
//!   その中の C の呼出しで +3)。誤りの所の開いた入れ物の数を c、上限を L として、r = L − c が 0・1・2 なら、
//!   `JSONDecodeError` ではなく `RecursionError` になる(r = 0 と 2 は `… while calling a Python object`、
//!   r = 1 は文の後ろなし。r = 2 だけ `json/decoder.py` の 32 行の段が足される。本家 3.10.11 の実測)。
//!   c は、誤りの位置の手前までを、文字列の中(`\` の逃がしを含む)を飛ばして読み、`[`・`{` で 1 足し、
//!   `]`・`}` で 1 引いた数(位置の字は数えない。閉じた入れ物は数えない)。
use super::errors::{PyError, utf8_decode_error};
use super::r4a::json::{self as r4a_json, JsonFailure, JsonPolicy, PyJson};
use super::traceback::{Exception, Frame, Raised, frames as f};

/// 走査の途中で `raise_errmsg` が作る誤り(上限の近くで `RecursionError` に替わる)。
pub const DEEP_ERRORS: [&str; 7] = [
    "Expecting ',' delimiter",
    "Expecting ':' delimiter",
    "Expecting property name enclosed in double quotes",
    "Invalid control character at",
    "Unterminated string starting at",
    "Invalid \\escape",
    "Invalid \\uXXXX escape",
];

/// `read_snapshot` の `json.loads` で通る入れ子の段の数(`<module>`・`main`・`run`・`run_update`・`read_snapshot`・
/// `json_object`・`loads`・`decode`・`raw_decode` の 9 段。1000 − 9 − 1)。
pub const SNAPSHOT_DEPTH: usize = 990;
/// `preflight` の `permission`(`<module>`・`main`・`run`・`permission`・`json_object`・`loads`・`decode`・
/// `raw_decode` の 8 段。1000 − 8 − 1)。単位 3 で使う。
pub const PREFLIGHT_PERMISSION_DEPTH: usize = 991;
/// `update`・`create` の `permission`(`run` と `permission` の間に `run_update`・`run_create` が入って 9 段)。単位 5。
pub const PERMISSION_DEPTH: usize = 990;
/// `fetch` の 3 つの gh の応答(どのコマンドからでも 9 段)。単位 4・5。
pub const FETCH_DEPTH: usize = 990;

/// 誤りの位置の手前の、開いた入れ物の数。
pub fn open_containers(text: &[u32], position: usize) -> usize {
    let mut depth: usize = 0;
    let mut in_string = false;
    let mut at = 0;
    while at < position.min(text.len()) {
        let code = text[at];
        if in_string {
            if code == u32::from(b'\\') {
                at += 2;
                continue;
            }
            if code == u32::from(b'"') {
                in_string = false;
            }
        } else {
            match code {
                0x22 => in_string = true,
                0x5b | 0x7b => depth += 1,
                0x5d | 0x7d => depth = depth.saturating_sub(1),
                _ => {}
            }
        }
        at += 1;
    }
    depth
}

/// `json.loads` の失敗。
#[derive(Debug)]
pub enum LoadsError {
    /// `ValueError`(`JSONDecodeError` を含む)。段は `json_object` の 128 行から。
    Value(Raised),
    /// `RecursionError`(捕まえない)。段は `loads` から(呼出元が前に足す)。
    Recursion(Vec<Frame>, Exception),
}

fn recursion(message: &str) -> Exception {
    Exception::new("RecursionError", message)
}

/// `json.loads(text)`。`depth` は呼出しの場所の上限、`int_max_digits` は整数の桁数の上限(0 は上限なし)。
pub fn loads(text: &[u32], depth: usize, int_max_digits: u64) -> Result<PyJson, LoadsError> {
    let policy = JsonPolicy {
        int_max_digits: usize::try_from(int_max_digits).unwrap_or(usize::MAX),
        depth,
    };
    let scan = vec![f::LOADS, f::DECODE, f::RAW_DECODE_SCAN];
    match r4a_json::loads_text(text, policy) {
        Ok(value) => Ok(value),
        Err(failure @ JsonFailure::Recursion { .. }) => {
            Err(LoadsError::Recursion(scan, recursion(&failure.message())))
        }
        Err(failure @ JsonFailure::IntDigits { .. }) => Err(LoadsError::Value(Raised::single(
            [vec![f::JSON_OBJECT_LOADS], scan].concat(),
            Exception::new("ValueError", failure.message()),
        ))),
        Err(failure @ JsonFailure::Decode { .. }) => {
            let JsonFailure::Decode {
                message, position, ..
            } = failure
            else {
                // 届かない: この腕は JsonFailure::Decode の値だけを受ける。
                unreachable!("JsonFailure::Decode を受けた")
            };
            if DEEP_ERRORS.contains(&message) {
                let remaining = depth.checked_sub(open_containers(text, position));
                match remaining {
                    Some(0) => {
                        return Err(LoadsError::Recursion(
                            scan,
                            recursion(
                                "maximum recursion depth exceeded while calling a Python object",
                            ),
                        ));
                    }
                    Some(1) => {
                        return Err(LoadsError::Recursion(
                            scan,
                            recursion("maximum recursion depth exceeded"),
                        ));
                    }
                    Some(2) => {
                        return Err(LoadsError::Recursion(
                            [scan, vec![f::DECODER_INIT]].concat(),
                            recursion(
                                "maximum recursion depth exceeded while calling a Python object",
                            ),
                        ));
                    }
                    _ => {}
                }
            }
            let frames = match message {
                "Unexpected UTF-8 BOM (decode using utf-8-sig)" => {
                    vec![f::JSON_OBJECT_LOADS, f::LOADS_BOM]
                }
                "Extra data" => vec![f::JSON_OBJECT_LOADS, f::LOADS, f::DECODE_EXTRA],
                "Expecting value" => vec![
                    f::JSON_OBJECT_LOADS,
                    f::LOADS,
                    f::DECODE,
                    f::RAW_DECODE_VALUE,
                ],
                _ => [vec![f::JSON_OBJECT_LOADS], scan].concat(),
            };
            Err(LoadsError::Value(Raised::single(
                frames,
                Exception::new("json.decoder.JSONDecodeError", failure.message()),
            )))
        }
    }
}

/// `json_object(raw)`。`raw` は `bytes`、`outer` は `json_object` を呼んだ段まで(`<module>` から)。
/// 成功すれば辞書の値。
pub fn json_object(
    raw: &[u8],
    outer: &[Frame],
    depth: usize,
    int_max_digits: u64,
) -> Result<PyJson, PyError> {
    let with = |more: &[Frame]| [outer, more].concat();
    let text = match std::str::from_utf8(raw) {
        Ok(text) => super::values::from_str(text),
        Err(_) => {
            // 届かない: すぐ上の from_utf8 が失敗したので、復号の誤りの位置がある。
            let exception = utf8_decode_error(raw).expect("復号に失敗した");
            return Err(PyError::issue_from(
                Raised::single(vec![f::JSON_OBJECT_LOADS], exception),
                with(&[f::JSON_OBJECT_RAISE]),
                "JSON として読めない応答または控え",
            ));
        }
    };
    match loads(&text, depth, int_max_digits) {
        Ok(value @ PyJson::Object(_)) => Ok(value),
        Ok(_) => Err(PyError::issue(
            with(&[f::JSON_OBJECT_NOT_DICT]),
            "JSON の応答または控えがオブジェクトでない",
        )),
        Err(LoadsError::Value(cause)) => Err(PyError::issue_from(
            cause,
            with(&[f::JSON_OBJECT_RAISE]),
            "JSON として読めない応答または控え",
        )),
        Err(LoadsError::Recursion(frames, exception)) => Err(PyError::uncaught(Raised::single(
            [outer, &[f::JSON_OBJECT_LOADS], &frames].concat(),
            exception,
        ))),
    }
}

/// 辞書の値の鍵(同じ鍵が続けば、後の値が残る。位置は最初の鍵)。
pub fn get<'a>(object: &'a PyJson, key: &str) -> Option<&'a PyJson> {
    let PyJson::Object(entries) = object else {
        return None;
    };
    let key = super::values::from_str(key);
    entries
        .iter()
        .find(|(name, _)| *name == key)
        .map(|(_, value)| value)
}
