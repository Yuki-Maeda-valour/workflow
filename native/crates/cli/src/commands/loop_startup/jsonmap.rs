//! `pyjson` の誤り(型と文)を、旧スクリプトの呼出履歴のフレームつきの例外にする対応表。
//!
//! 旧版の `json.loads(bytes)` の誤りは、種類ごとに通る標準ライブラリのフレームが違う(本家 CPython 3.10.11 で実測)。
//!
//! | 誤り | フレーム(外側から内側) |
//! |---|---|
//! | 文字コードの変換の失敗(`UnicodeDecodeError`) | `json/__init__.py` 341 の後に、`utf_8_sig.py` 23(BOM 付きの UTF-8)・`utf_16_le.py`/`utf_16_be.py` 16(BOM の無い UTF-16)・`utf_32_le.py`/`utf_32_be.py` 11(BOM の無い UTF-32)。BOM の無い UTF-8 と、BOM のある UTF-16 と UTF-32 は、`encodings` のフレームが出ない |
//! | `Expecting value`(最上位でも入れ子の中でも。C の解析器の `StopIteration` を `raw_decode` が直す) | `loads` 346 → `decode` 337 → `raw_decode` 355 |
//! | `Extra data` | `loads` 346 → `decode` 340 |
//! | C の解析器の誤り(`Expecting ':' delimiter`・`RecursionError`・桁数の `ValueError` など) | `loads` 346 → `decode` 337 → `raw_decode` 353 |
use super::error::{Class, Exc};
use super::sources;
use crate::environment_guard::error::PyException;
use crate::environment_guard::pyjson::{Encoding, detect_encoding};

/// `raw` を `json.loads` に渡して `error` を得たときの、旧版の例外にする。
/// 呼んだ側(`read_binding`)のフレームは、呼んだ側が足す。
pub fn exception(error: &PyException, raw: &[u8]) -> Exc {
    let message = error.message.as_codepoints().to_vec();
    let (class, module) = match error.type_name.as_str() {
        "JSONDecodeError" => (Class::Value, Some("json.decoder")),
        "RecursionError" => (Class::Recursion, None),
        _ => (Class::Value, None),
    };
    let mut exc = Exc {
        class,
        module,
        name: error.type_name.clone(),
        message: message.clone(),
        frames: Vec::new(),
        chain: None,
    };
    match error.type_name.as_str() {
        "UnicodeDecodeError" => {
            match detect_encoding(raw) {
                Encoding::Utf8Sig => exc.frames.push(sources::ENC_UTF8SIG_23),
                Encoding::Utf16Le => exc.frames.push(sources::ENC_UTF16LE_16),
                Encoding::Utf16Be => exc.frames.push(sources::ENC_UTF16BE_16),
                Encoding::Utf32Le => exc.frames.push(sources::ENC_UTF32LE_11),
                Encoding::Utf32Be => exc.frames.push(sources::ENC_UTF32BE_11),
                Encoding::Utf8 | Encoding::Utf16 | Encoding::Utf32 => {}
            }
            exc.frames.push(sources::JSON_LOADS_341);
        }
        "JSONDecodeError"
            if message.starts_with(&"Extra data".chars().map(u32::from).collect::<Vec<_>>()) =>
        {
            exc.frames.push(sources::JSON_DECODE_340);
            exc.frames.push(sources::JSON_LOADS_346);
        }
        // C の解析器は、値の無い所で `StopIteration` を投げ、`raw_decode` が `Expecting value` に直す(入れ子の中でも同じ)。
        "JSONDecodeError"
            if message
                .starts_with(&"Expecting value".chars().map(u32::from).collect::<Vec<_>>()) =>
        {
            exc.frames.push(sources::JSON_RAW_DECODE_355);
            exc.frames.push(sources::JSON_DECODE_337);
            exc.frames.push(sources::JSON_LOADS_346);
        }
        _ => {
            exc.frames.push(sources::JSON_RAW_DECODE_353);
            exc.frames.push(sources::JSON_DECODE_337);
            exc.frames.push(sources::JSON_LOADS_346);
        }
    }
    exc
}

#[cfg(test)]
mod tests;
