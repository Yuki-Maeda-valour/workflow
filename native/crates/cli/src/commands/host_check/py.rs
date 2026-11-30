//! 旧版が使う Python 3.10 の値と文字列の処理(S2E の部品に無いもの)。
//!
//! - `str()`・`repr()`(値全般。`proof-match` の出力と `probe-judge` の誤りの文に出る)。
//!   入れ子の深さの `RecursionError` は、6 コマンドの経路では起きない(JSON を読む所の上限が先に効く。
//!   例: 証明の `host_version` は全体の入れ子 993 までなので最大 992 段、`str()` を呼ぶ `load_proof` の深さ 3 に
//!   足しても 996 で、上限 1000 に届かない)。だから `str()` は深さを数えない。
//! - UTF-8 の strict の符号化(`'…'.encode()`)と `UnicodeEncodeError` の文、`decode('utf-8', 'replace')`、
//!   `str.splitlines()`、`one_line`。
//! - `strict_json`(`object_pairs_hook` だけの `json.loads`)。
//! - `set()` の `unhashable type`(`len(set(value))`)・`sorted`(文字番号の順)・`re.fullmatch` の 2 つの形。
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyjson::{Hooks, PyCtx, enter_call, loads_bytes};
use crate::commands::environment_guard::pystr::{
    EncodeFailure, cps, encode_error, replace_controls, repr, truncate,
};
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue, float_repr};
use dev_workflow_core::loop_state::CodepointString;

/// `int` の 10 進の桁数の上限(`-I` の旧版は `PYTHONINTMAXSTRDIGITS` を読まない)。
pub const MAX_STR_DIGITS: usize = 4300;

/// `PyCtx`(呼出し側のフレームの深さ)。
pub fn ctx(depth: usize) -> PyCtx {
    PyCtx::new(depth)
}

/// `str(value)`。
pub fn py_str(value: &PyValue) -> Result<Vec<u32>, PyException> {
    match value {
        PyValue::Str(text) => Ok(text.as_codepoints().to_vec()),
        other => py_repr(other),
    }
}

/// `repr(value)`。
pub fn py_repr(value: &PyValue) -> Result<Vec<u32>, PyException> {
    Ok(match value {
        PyValue::None => cps("None"),
        PyValue::Bool(true) => cps("True"),
        PyValue::Bool(false) => cps("False"),
        PyValue::Int(int) => cps(&int.to_decimal(MAX_STR_DIGITS)?),
        PyValue::Float(float) => cps(&float_repr(*float)),
        PyValue::Str(text) => repr(text.as_codepoints()),
        PyValue::Bytes(bytes) => bytes_repr(bytes),
        PyValue::List(items) => {
            let mut out = vec![0x5b];
            for (index, item) in items.iter().enumerate() {
                if index > 0 {
                    out.extend(cps(", "));
                }
                out.extend(py_repr(item)?);
            }
            out.push(0x5d);
            out
        }
        PyValue::Dict(dict) => {
            let mut out = vec![0x7b];
            for (index, (key, item)) in dict.iter().enumerate() {
                if index > 0 {
                    out.extend(cps(", "));
                }
                out.extend(py_repr(key)?);
                out.extend(cps(": "));
                out.extend(py_repr(item)?);
            }
            out.push(0x7d);
            out
        }
    })
}

/// `repr(bytes)`(この単位の経路には出ない。値の形を閉じるために持つ)。
fn bytes_repr(bytes: &[u8]) -> Vec<u32> {
    let quote = if bytes.contains(&b'\'') && !bytes.contains(&b'"') {
        b'"'
    } else {
        b'\''
    };
    let mut out = String::from("b");
    out.push(quote as char);
    for &byte in bytes {
        match byte {
            b'\\' => out.push_str("\\\\"),
            b'\t' => out.push_str("\\t"),
            b'\n' => out.push_str("\\n"),
            b'\r' => out.push_str("\\r"),
            _ if byte == quote => {
                out.push('\\');
                out.push(byte as char);
            }
            0x20..=0x7e => out.push(byte as char),
            _ => out.push_str(&format!("\\x{byte:02x}")),
        }
    }
    out.push(quote as char);
    cps(&out)
}

/// `one_line(text, limit)` = `re.sub(r'[\x00-\x1f\x7f]', ' ', str(text))[:limit]`。
pub fn one_line(value: &PyValue, limit: usize) -> Result<Vec<u32>, PyException> {
    Ok(one_line_text(&py_str(value)?, limit))
}

/// 文字列の `one_line`。
pub fn one_line_text(text: &[u32], limit: usize) -> Vec<u32> {
    truncate(&replace_controls(text), limit).to_vec()
}

/// `text.encode('utf-8')`(strict)。surrogate の連なりの最初から終わりまでが `UnicodeEncodeError` の範囲。
pub fn encode_strict(text: &[u32]) -> Result<Vec<u8>, PyException> {
    let mut out = Vec::with_capacity(text.len());
    for (index, &code) in text.iter().enumerate() {
        if (0xd800..=0xdfff).contains(&code) {
            let end = text[index..]
                .iter()
                .position(|c| !(0xd800..=0xdfff).contains(c))
                .map_or(text.len(), |i| index + i);
            return Err(encode_error(&EncodeFailure {
                start: index,
                end,
                text: text[index..end].to_vec(),
            }));
        }
        let c = char::from_u32(code).expect("surrogate 以外は有効");
        let mut buffer = [0; 4];
        out.extend_from_slice(c.encode_utf8(&mut buffer).as_bytes());
    }
    Ok(out)
}

/// `raw.decode('utf-8', 'replace')`(読めない列ごとに U+FFFD を 1 つ。最大の部分列の規則)。
pub fn decode_replace(raw: &[u8]) -> Vec<u32> {
    String::from_utf8_lossy(raw)
        .chars()
        .map(u32::from)
        .collect()
}

/// `str.splitlines()` が行の区切りにする文字(`\r\n` は 1 つの区切り)。
fn is_line_break(code: u32) -> bool {
    matches!(
        code,
        0x0a | 0x0b | 0x0c | 0x0d | 0x1c | 0x1d | 0x1e | 0x85 | 0x2028 | 0x2029
    )
}

/// `str.splitlines()`(区切りを残さない。最後の区切りの後に空の行を作らない)。
pub fn splitlines(text: &[u32]) -> Vec<&[u32]> {
    let mut lines = Vec::new();
    let mut start = 0;
    let mut index = 0;
    while index < text.len() {
        if is_line_break(text[index]) {
            lines.push(&text[start..index]);
            if text[index] == 0x0d && text.get(index + 1) == Some(&0x0a) {
                index += 1;
            }
            index += 1;
            start = index;
        } else {
            index += 1;
        }
    }
    if start < text.len() {
        lines.push(&text[start..]);
    }
    lines
}

/// `re.fullmatch('[0-9a-f]{64}', text)`(大文字は外れる)。
pub fn is_hex64(text: &[u32]) -> bool {
    text.len() == 64
        && text
            .iter()
            .all(|&c| (0x30..=0x39).contains(&c) || (0x61..=0x66).contains(&c))
}

/// `re.fullmatch('[0-9a-f]{64}', value)` の引数が文字列でないとき(Python 3.10 の `re` の `TypeError`)。
pub fn fullmatch_hex64(value: &PyValue) -> Result<bool, PyException> {
    match value {
        PyValue::Str(text) => Ok(is_hex64(text.as_codepoints())),
        PyValue::Bytes(_) => Err(PyException::type_error(
            "cannot use a string pattern on a bytes-like object",
        )),
        _ => Err(PyException::type_error(
            "expected string or bytes-like object",
        )),
    }
}

/// `NAME.fullmatch(name)`(`[a-z0-9][a-z0-9:_-]*\Z`。ASCII だけ)。
pub fn is_name(text: &[u32]) -> bool {
    let lower_digit = |c: u32| (0x61..=0x7a).contains(&c) || (0x30..=0x39).contains(&c);
    match text.split_first() {
        Some((&first, rest)) => {
            lower_digit(first)
                && rest
                    .iter()
                    .all(|&c| lower_digit(c) || c == 0x3a || c == 0x5f || c == 0x2d)
        }
        None => false,
    }
}

/// `len(set(items))`。list・dict の要素は、最初に当たった所で `TypeError: unhashable type: '…'`。
/// `1`・`1.0`・`True` は 1 つに、JSON の `NaN` の定数は同じ物として 1 つにまとまる。
pub fn set_len(items: &[PyValue]) -> Result<usize, PyException> {
    let mut seen = PyDict::new();
    for item in items {
        seen.insert(item.clone(), PyValue::None)?;
    }
    Ok(seen.len())
}

/// `sorted(list_of_str)`(文字番号の順)。
pub fn sorted_strs(items: &[CodepointString]) -> Vec<CodepointString> {
    let mut sorted = items.to_vec();
    sorted.sort_by(|a, b| a.as_codepoints().cmp(b.as_codepoints()));
    sorted
}

/// `hashlib.sha256(raw).hexdigest()`。
pub fn sha256_hex(raw: &[u8]) -> String {
    use sha2::{Digest, Sha256};
    format!("{:x}", Sha256::digest(raw))
}

/// 旧版の `strict_json(raw, label)`(`host-check.py`:1114-1133)。`depth` は `strict_json` を呼ぶフレームの深さ。
///
/// `json.loads(raw, object_pairs_hook=pairs)`。鍵の重複は、その object を閉じたときに
/// `Unclear('<label> の JSON の鍵が重複している')`。`ValueError`(`JSONDecodeError`・桁の上限)と
/// `UnicodeDecodeError` は `Unclear('<label> を JSON として読めない')`。`RecursionError` は捕まえない。
/// `Unclear` は `Stop` の子で、`main` は `str(exc)` をそのまま出すので、型名は `Stop` で持つ。
pub fn strict_json(
    raw: &[u8],
    duplicate: &'static str,
    unreadable: &str,
    depth: usize,
) -> Result<PyValue, PyException> {
    // `strict_json` のフレーム。
    enter_call(
        depth + 1,
        crate::commands::environment_guard::pyjson::Call::Frame,
    )?;
    match loads_bytes(raw, Hooks::Pairs { duplicate }, ctx(depth + 1)) {
        Ok(value) => Ok(value),
        Err(error) if error.is_stop() => Err(error),
        Err(error) if error.is_instance("ValueError") => {
            // `raise Unclear(...) from None`: 型の呼出し。
            enter_call(
                depth + 2,
                crate::commands::environment_guard::pyjson::Call::Native,
            )?;
            Err(PyException::stop(unreadable).without_context())
        }
        Err(error) => Err(error),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::commands::environment_guard::pyjson::loads_str;
    use crate::commands::environment_guard::pystr::to_string;

    fn parse(text: &str) -> PyValue {
        loads_str(&cps(text), Hooks::None, ctx(3)).unwrap()
    }

    fn text(value: &PyValue) -> String {
        to_string(&py_str(value).unwrap())
    }

    #[test]
    fn str_follows_python_for_json_values() {
        // 旧版の証明を書き換えて試した値(調べものの old-front.md §3.4)。
        assert_eq!(
            text(&parse(
                r#"[1, "a\n", {"k": 1.5e300}, true, null, 1e16, 1e-5, 0.1, -0.0, Infinity, NaN]"#
            )),
            r"[1, 'a\n', {'k': 1.5e+300}, True, None, 1e+16, 1e-05, 0.1, -0.0, inf, nan]"
        );
        assert_eq!(
            text(&parse(r#"{"b": 1, "a": "it's", "c": "\"q\""}"#)),
            r#"{'b': 1, 'a': "it's", 'c': '"q"'}"#
        );
        assert_eq!(
            text(&parse(r#"{"b": 1, "b": 2, "a": 3}"#)),
            "{'b': 2, 'a': 3}"
        );
        assert_eq!(text(&parse("12345678901234567890")), "12345678901234567890");
        assert_eq!(text(&parse("null")), "None");
        assert_eq!(text(&parse(r#""x\u0000""#)), "x\u{0}");
        assert_eq!(text(&parse("[]")), "[]");
        assert_eq!(text(&parse("{}")), "{}");
        assert_eq!(text(&parse(r#"["\udcffé "]"#)), r"['\udcffé\xa0']");
        assert_eq!(text(&parse("0.0")), "0.0");
        assert_eq!(text(&parse("-Infinity")), "-inf");
    }

    #[test]
    fn one_line_replaces_controls_then_cuts_codepoints() {
        let mut long = "a\tb\u{0}c\u{7f}d\u{80}e f".to_owned();
        long.push_str(&"x".repeat(200));
        let value = PyValue::from(long.as_str());
        let out = one_line(&value, 120).unwrap();
        assert_eq!(out.len(), 120);
        assert_eq!(
            to_string(&out[..10]),
            "a b c d\u{80}e f".chars().take(10).collect::<String>()
        );
        assert_eq!(one_line(&PyValue::None, 200).unwrap(), cps("None"));
        assert_eq!(
            one_line_text(&[0xdcff, 0x0a, 0x2028], 200),
            vec![0xdcff, 0x20, 0x2028]
        );
    }

    #[test]
    fn strict_encoding_reports_the_surrogate_run() {
        assert_eq!(encode_strict(&cps("aé")).unwrap(), "aé".as_bytes());
        let error = encode_strict(&[0x61, 0x62, 0x63, 0xdcff]).unwrap_err();
        assert_eq!(error.type_name, "UnicodeEncodeError");
        assert_eq!(
            to_string(error.message.as_codepoints()),
            "'utf-8' codec can't encode character '\\udcff' in position 3: surrogates not allowed"
        );
        let error = encode_strict(&[0x61, 0x62, 0x63, 0xdcff, 0xd800, 0x61]).unwrap_err();
        assert_eq!(
            to_string(error.message.as_codepoints()),
            "'utf-8' codec can't encode characters in position 3-4: surrogates not allowed"
        );
    }

    #[test]
    fn replace_decoding_and_splitlines_follow_python() {
        assert_eq!(
            decode_replace(b"a\xffb\xed\xa0\x80c"),
            cps("a\u{fffd}b\u{fffd}\u{fffd}\u{fffd}c")
        );
        let joined = cps("a\nb\r\nc\rd\x0be\x0cf\x1cg\x1dh\x1ei\u{85}j\u{2028}k\u{2029}l\n");
        let lines: Vec<String> = splitlines(&joined).iter().map(|l| to_string(l)).collect();
        assert_eq!(
            lines,
            ["a", "b", "c", "d", "e", "f", "g", "h", "i", "j", "k", "l"]
        );
        assert_eq!(splitlines(&cps("")).len(), 0);
        assert_eq!(splitlines(&cps("\n")), vec![&[] as &[u32]]);
        assert_eq!(splitlines(&cps("a\n\nb")).len(), 3);
        assert_eq!(splitlines(&cps("a\r")).len(), 1);
        // U+001F は区切りでない。
        assert_eq!(splitlines(&cps("a\u{1f}b")).len(), 1);
    }

    #[test]
    fn names_digests_sets_and_sorting() {
        assert!(is_hex64(&cps(&"0a".repeat(32))));
        assert!(!is_hex64(&cps(&"0A".repeat(32))));
        assert!(!is_hex64(&cps(&"0".repeat(63))));
        assert!(fullmatch_hex64(&parse(&"1".repeat(64))).is_err());
        assert_eq!(
            fullmatch_hex64(&parse("1"))
                .unwrap_err()
                .message
                .as_codepoints(),
            cps("expected string or bytes-like object")
        );
        assert!(is_name(&cps("a:b_c-1")));
        assert!(!is_name(&cps("")));
        assert!(!is_name(&cps("-a")));
        assert!(!is_name(&cps("A")));
        assert!(!is_name(&cps("a\n")));
        assert_eq!(
            set_len(parse("[1, 1.0, true, 2]").as_list().unwrap()).unwrap(),
            2
        );
        assert_eq!(
            set_len(parse("[NaN, NaN, 0, -0.0]").as_list().unwrap()).unwrap(),
            2
        );
        let error = set_len(parse(r#"["a", {}, []]"#).as_list().unwrap()).unwrap_err();
        assert_eq!(
            to_string(error.message.as_codepoints()),
            "unhashable type: 'dict'"
        );
        let names = [
            CodepointString::from("b"),
            CodepointString::from("a"),
            CodepointString::from("é"),
            CodepointString::from("Z"),
        ];
        let sorted: Vec<String> = sorted_strs(&names)
            .iter()
            .map(|s| to_string(s.as_codepoints()))
            .collect();
        assert_eq!(sorted, ["Z", "a", "b", "é"]);
    }

    #[test]
    fn strict_json_rejects_duplicates_when_the_object_closes() {
        const DUP: &str = "init の縮約証拠 の JSON の鍵が重複している";
        const BAD: &str = "init の縮約証拠 を JSON として読めない";
        let read = |raw: &[u8]| strict_json(raw, DUP, BAD, 2);
        assert!(read(br#"{"a": NaN, "b": [1]}"#).is_ok());
        let error = read(br#"{"a": {"b": 1, "b": 2}, x}"#).unwrap_err();
        assert_eq!(to_string(error.message.as_codepoints()), DUP);
        let error = read(br#"{"a": 1, "a": 2"#).unwrap_err();
        assert_eq!(to_string(error.message.as_codepoints()), BAD);
        let error = read(format!("[{}]", "9".repeat(4301)).as_bytes()).unwrap_err();
        assert_eq!(to_string(error.message.as_codepoints()), BAD);
        // 先頭の U+FEFF(UTF-8 の BOM)は utf-8-sig として受ける。
        assert!(read("\u{feff}{}".as_bytes()).is_ok());
    }

    #[test]
    fn comparisons_and_truth_follow_python() {
        // 旧版の `!=`・`in`・`or` が使う、Python の比べ方と真偽。
        assert!(parse("2.0").py_eq(&parse("2")));
        assert!(parse("true").py_eq(&parse("1")));
        assert!(!parse("NaN").py_eq(&parse("NaN")));
        assert!(!parse("\"2\"").py_eq(&parse("2")));
        assert!(parse("[1, 2.0]").py_eq(&parse("[1.0, 2]")));
        for falsy in ["0", "0.0", "\"\"", "[]", "{}", "false", "null"] {
            assert!(!parse(falsy).truthy(), "{falsy}");
        }
        for truthy in ["NaN", "-0.5", "\"0\"", "[0]", "{\"a\": 0}", "true"] {
            assert!(parse(truthy).truthy(), "{truthy}");
        }
    }

    #[test]
    fn strict_json_depth_follows_the_legacy_table() {
        // `--init-evidence`(main → strict_json): 配列は 993 まで、object は 992 まで。
        let run = |raw: Vec<u8>| strict_json(&raw, "dup", "bad", 2);
        let nested = |open: &str, close: &str, n: usize| {
            let mut raw = open.repeat(n).into_bytes();
            raw.extend(close.repeat(n).into_bytes());
            raw
        };
        std::thread::Builder::new()
            .stack_size(256 * 1024 * 1024)
            .spawn(move || {
                assert!(run(nested("[", "]", 993)).is_ok());
                let error = run(nested("[", "]", 994)).unwrap_err();
                assert_eq!(
                    to_string(error.message.as_codepoints()),
                    "maximum recursion depth exceeded while decoding a JSON array from a unicode string"
                );
                let object = |n: usize| {
                    let mut raw = "{\"a\": ".repeat(n - 1).into_bytes();
                    raw.extend(b"{}");
                    raw.extend("}".repeat(n - 1).into_bytes());
                    raw
                };
                assert!(run(object(992)).is_ok());
                let error = run(object(993)).unwrap_err();
                assert_eq!(error.type_name, "RecursionError");
                assert_eq!(
                    to_string(error.message.as_codepoints()),
                    "maximum recursion depth exceeded"
                );
            })
            .unwrap()
            .join()
            .unwrap();
    }
}
