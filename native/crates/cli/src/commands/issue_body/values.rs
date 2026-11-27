//! 旧版の文字列・正規表現・日時・等価(「維持する動作」の 3・4・5)。
//!
//! - 文字列は Python の `str` と同じく符号位置の列([`PyStr`])で持つ(孤立 surrogate を失わない)。
//! - 表は Python 3.10(Unicode 13.0.0)の値。`str.isspace`・10 進の数字・`str.isprintable` は R4U の
//!   `resolve_task_dir/unicode.rs` と R4A の `r4a_rest_support/chars.rs` の表を使い、改行の区切り・NFKC の 19 字・
//!   `lower()` で ASCII になる字はここに置く。どれも単体検査が `native/fixtures/r4j/values.json`
//!   (比較器が本家 3.10.11 で作り直して一致を確かめる)と照らす。
//! - 正規表現(旧版 :25-29)は、使う所の照らし方(`fullmatch`・`match`)ごとに手で写す。
use super::r4a::json::PyJson;

pub type PyStr = Vec<u32>;

pub fn from_str(text: &str) -> PyStr {
    text.chars().map(u32::from).collect()
}

/// 正しい符号位置だけの列を UTF-8 の文字列にする(孤立 surrogate があれば None)。
pub fn to_string(text: &[u32]) -> Option<String> {
    text.iter().map(|&code| char::from_u32(code)).collect()
}

/// `str.isspace()`(Unicode 13.0.0 で 29 字)。
pub fn is_space(code: u32) -> bool {
    super::unicode_space(code)
}

/// `\d`(Unicode の 10 進の数字。sre の `SRE_UNI_IS_DIGIT` は `Py_UNICODE_ISDECIMAL`)。
pub fn is_digit(code: u32) -> bool {
    super::decimal(code).is_some()
}

/// `str.splitlines` の区切り(`\r\n` は 1 つ)。
pub const LINE_BREAKS: [u32; 10] = [
    0x0a, 0x0b, 0x0c, 0x0d, 0x1c, 0x1d, 0x1e, 0x85, 0x2028, 0x2029,
];

pub fn is_line_break(code: u32) -> bool {
    LINE_BREAKS.contains(&code)
}

/// `str.splitlines(keepends)`。
pub fn splitlines(text: &[u32], keepends: bool) -> Vec<&[u32]> {
    let mut lines = Vec::new();
    let mut start = 0;
    let mut at = 0;
    while at < text.len() {
        if is_line_break(text[at]) {
            let mut end = at + 1;
            if text[at] == 0x0d && text.get(at + 1) == Some(&0x0a) {
                end += 1;
            }
            lines.push(if keepends {
                &text[start..end]
            } else {
                &text[start..at]
            });
            start = end;
            at = end;
        } else {
            at += 1;
        }
    }
    if start < text.len() {
        lines.push(&text[start..]);
    }
    lines
}

/// `str.strip()`(Unicode の空白)。
pub fn strip(text: &[u32]) -> &[u32] {
    let start = text
        .iter()
        .position(|&c| !is_space(c))
        .unwrap_or(text.len());
    let end = text
        .iter()
        .rposition(|&c| !is_space(c))
        .map_or(start, |i| i + 1);
    &text[start..end.max(start)]
}

/// `str.lower()` で ASCII になる字だけを小文字にする(A〜Z と U+212A KELVIN SIGN)。比べ先が ASCII なら同じ結果。
pub fn lower_for_ascii(text: &[u32]) -> PyStr {
    text.iter()
        .map(|&c| match c {
            0x41..=0x5a => c + 0x20,
            0x212a => u32::from(b'k'),
            _ => c,
        })
        .collect()
}

/// `str.lower()` で ASCII の小文字になる、ASCII でない字(本家 3.10.11 で全符号位置を数えた)。
pub const NON_ASCII_LOWER_TO_ASCII: [u32; 1] = [0x212a];

/// `str.casefold()`(対象は LOGIN を通った ASCII の値なので、ASCII の小文字化と同じ)。
pub fn casefold_ascii(text: &[u32]) -> PyStr {
    text.iter()
        .map(|&c| {
            if (0x41..=0x5a).contains(&c) {
                c + 0x20
            } else {
                c
            }
        })
        .collect()
}

/// NFKC で `/`・`?`・`#`・`@`・`:` を含む字(19 字。`urlsplit` の `_checknetloc` が使う。単位 5)。
pub const NFKC_NETLOC_SEPARATORS: [u32; 19] = [
    0x2047, 0x2048, 0x2049, 0x2100, 0x2101, 0x2105, 0x2106, 0x2a74, 0xfe13, 0xfe16, 0xfe55, 0xfe56,
    0xfe5f, 0xfe6b, 0xff03, 0xff0f, 0xff1a, 0xff1f, 0xff20,
];

fn ascii(code: u32, set: &[u8]) -> bool {
    code < 0x80 && set.contains(&(code as u8))
}

fn alnum(code: u32) -> bool {
    code < 0x80 && (code as u8).is_ascii_alphanumeric()
}

/// `REPO.fullmatch`(`[A-Za-z0-9.-]+/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+\Z`)。
pub fn is_repo(text: &[u32]) -> bool {
    let parts: Vec<&[u32]> = text.split(|&c| c == u32::from(b'/')).collect();
    parts.len() == 3
        && parts.iter().all(|part| !part.is_empty())
        && parts[0].iter().all(|&c| alnum(c) || ascii(c, b".-"))
        && parts[1..]
            .iter()
            .all(|part| part.iter().all(|&c| alnum(c) || ascii(c, b"._-")))
}

/// `SHA.fullmatch`(`[0-9a-f]{64}\Z`)。
pub fn is_sha(text: &[u32]) -> bool {
    text.len() == 64 && text.iter().all(|&c| ascii(c, b"0123456789abcdef"))
}

/// `LOGIN.fullmatch`(`[A-Za-z0-9][A-Za-z0-9_.-]*(?:\[bot\])?\Z`)。
pub fn is_login(text: &[u32]) -> bool {
    let Some((&first, rest)) = text.split_first() else {
        return false;
    };
    if !alnum(first) {
        return false;
    }
    let suffix = from_str("[bot]");
    let body = rest.strip_suffix(suffix.as_slice()).unwrap_or(rest);
    body.iter().all(|&c| alnum(c) || ascii(c, b"_.-"))
}

/// `EDIT_TIME.fullmatch`(`\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z\Z`。`\d` は Unicode の 10 進の数字)。
pub fn is_edit_time_text(text: &[u32]) -> bool {
    let pattern = b"dddd-dd-ddTdd:dd:dd";
    if text.len() < pattern.len() + 1 || text.last() != Some(&u32::from(b'Z')) {
        return false;
    }
    for (index, &p) in pattern.iter().enumerate() {
        let code = text[index];
        let ok = if p == b'd' {
            is_digit(code)
        } else {
            code == u32::from(p)
        };
        if !ok {
            return false;
        }
    }
    let middle = &text[pattern.len()..text.len() - 1];
    match middle.split_first() {
        None => true,
        Some((&dot, digits)) => {
            dot == u32::from(b'.') && !digits.is_empty() && digits.iter().all(|&c| is_digit(c))
        }
    }
}

/// 時刻の値(UTC。`+00:00` を付けた `datetime.fromisoformat` の結果)。並べると時刻の順になる。
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct EditTime {
    pub year: u32,
    pub month: u32,
    pub day: u32,
    pub hour: u32,
    pub minute: u32,
    pub second: u32,
    pub microsecond: u32,
}

fn days_in_month(year: u32, month: u32) -> u32 {
    match month {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        _ if (year.is_multiple_of(4) && !year.is_multiple_of(100)) || year.is_multiple_of(400) => {
            29
        }
        _ => 28,
    }
}

/// `edit_time`(旧版 :211-217)の値の部分。`EDIT_TIME` に一致し、`fromisoformat` が読めれば Some。
///
/// 本家 3.10.11 の `datetime.fromisoformat` は UTF-8 のバイトで読むので、ASCII でない数字は拒む。小数秒は
/// 3 桁か 6 桁だけを受ける(`parse_hh_mm_ss_ff`)。年 1〜9999・月・日・時 0〜23・分と秒 0〜59 を確かめる。
pub fn edit_time(value: &PyJson) -> Option<EditTime> {
    let PyJson::String(text) = value else {
        return None;
    };
    if !is_edit_time_text(text) || text.iter().any(|&c| c >= 0x80) {
        return None;
    }
    let number = |range: std::ops::Range<usize>| -> u32 {
        text[range]
            .iter()
            .fold(0, |n, &c| n * 10 + (c - u32::from(b'0')))
    };
    let year = number(0..4);
    let month = number(5..7);
    let day = number(8..10);
    let hour = number(11..13);
    let minute = number(14..16);
    let second = number(17..19);
    let fraction = &text[19..text.len() - 1];
    let microsecond = match fraction.len() {
        0 => 0,
        4 => number(20..23) * 1000,
        7 => number(20..26),
        _ => return None,
    };
    let valid = (1..=9999).contains(&year)
        && (1..=12).contains(&month)
        && (1..=days_in_month(year, month)).contains(&day)
        && hour <= 23
        && minute <= 59
        && second <= 59;
    valid.then_some(EditTime {
        year,
        month,
        day,
        hour,
        minute,
        second,
        microsecond,
    })
}

/// `CHECKBOX.match(line)`(`^([ \t]*)- \[([ xX])\](?=\s|$)`)。一致すれば (group(2) の位置, group(2) の字)。
pub fn checkbox(line: &[u32]) -> Option<(usize, u32)> {
    let indent = line
        .iter()
        .take_while(|&&c| c == u32::from(b' ') || c == u32::from(b'\t'))
        .count();
    let rest = &line[indent..];
    let head = from_str("- [");
    if !rest.starts_with(&head) {
        return None;
    }
    let mark = *rest.get(3)?;
    if !ascii(mark, b" xX") || rest.get(4) != Some(&u32::from(b']')) {
        return None;
    }
    // `(?=\s|$)`: 続く字が空白か、文字列の終わり(`$` の最後の改行の前は `\s` に含まれる)。
    match rest.get(5) {
        None => Some((indent + 3, mark)),
        Some(&next) if is_space(next) => Some((indent + 3, mark)),
        Some(_) => None,
    }
}

// ---------------------------------------------------------------- 等価

/// JSON の値の Python の `==`。`contained` が真なら、入れ物の中の比べ方(`PyObject_RichCompareBool` が先に
/// 同じオブジェクトかを見る)。`json.loads` の `NaN` は 1 つの共有のオブジェクトなので、入れ物の中の `NaN` どうしは
/// 等しく、じかに比べる `NaN == NaN` は偽。
pub fn py_eq(left: &PyJson, right: &PyJson, contained: bool) -> bool {
    use PyJson::*;
    match (left, right) {
        (Null, Null) => true,
        (String(a), String(b)) => a == b,
        (Array(a), Array(b)) => {
            a.len() == b.len() && a.iter().zip(b).all(|(x, y)| py_eq(x, y, true))
        }
        (Object(a), Object(b)) => {
            a.len() == b.len()
                && a.iter().all(|(key, x)| {
                    b.iter()
                        .find(|(other, _)| other == key)
                        .is_some_and(|(_, y)| py_eq(x, y, true))
                })
        }
        (Float(a), Float(b)) if a.is_nan() && b.is_nan() => contained,
        _ => match (number(left), number(right)) {
            (Some(a), Some(b)) => numbers_equal(&a, &b),
            _ => false,
        },
    }
}

/// 数の値(真偽値は 0 と 1)。
enum Number<'a> {
    Int { negative: bool, digits: &'a [u8] },
    Float(f64),
}

fn number(value: &PyJson) -> Option<Number<'_>> {
    match value {
        PyJson::Bool(false) => Some(Number::Int {
            negative: false,
            digits: b"0",
        }),
        PyJson::Bool(true) => Some(Number::Int {
            negative: false,
            digits: b"1",
        }),
        PyJson::Int { negative, digits } => Some(Number::Int {
            negative: *negative,
            digits,
        }),
        PyJson::Float(value) => Some(Number::Float(*value)),
        _ => None,
    }
}

/// 先頭の 0 を除いた 10 進の数字(0 は空)。
fn trimmed(digits: &[u8]) -> &[u8] {
    let start = digits
        .iter()
        .position(|&d| d != b'0')
        .unwrap_or(digits.len());
    &digits[start..]
}

fn numbers_equal(left: &Number<'_>, right: &Number<'_>) -> bool {
    match (left, right) {
        (
            Number::Int {
                negative: a,
                digits: x,
            },
            Number::Int {
                negative: b,
                digits: y,
            },
        ) => {
            let (x, y) = (trimmed(x), trimmed(y));
            x == y && (x.is_empty() || a == b)
        }
        (Number::Float(a), Number::Float(b)) => a == b,
        (Number::Int { negative, digits }, Number::Float(f))
        | (Number::Float(f), Number::Int { negative, digits }) => {
            int_equals_float(*negative, digits, *f)
        }
    }
}

/// 整数と小数を厳密な値で比べる(Python の `float_richcompare`)。小数を整数へ、整数を倍精度へ丸めない。
pub fn int_equals_float(negative: bool, digits: &[u8], value: f64) -> bool {
    if !value.is_finite() || value.fract() != 0.0 {
        return false;
    }
    let digits = trimmed(digits);
    if digits.is_empty() {
        return value == 0.0;
    }
    if negative != value.is_sign_negative() {
        return false;
    }
    float_integer_digits(value.abs()) == digits
}

/// 整数の値の倍精度(有限・小数部なし・0 以上)の 10 進の数字(先頭の 0 なし。0 は空)。
fn float_integer_digits(value: f64) -> Vec<u8> {
    if value == 0.0 {
        return Vec::new();
    }
    let bits = value.to_bits();
    let exponent = ((bits >> 52) & 0x7ff) as i32;
    let mantissa = if exponent == 0 {
        (bits & ((1 << 52) - 1)) << 1
    } else {
        (bits & ((1 << 52) - 1)) | (1 << 52)
    };
    let shift = exponent - 1075;
    // 値 = mantissa × 2^shift(整数なので、shift が負のときは割り切れる)。
    let mut limbs: Vec<u32> = Vec::new();
    let mut start = if shift >= 0 {
        mantissa
    } else {
        mantissa >> (-shift)
    };
    while start > 0 {
        limbs.push((start % 1_000_000_000) as u32);
        start /= 1_000_000_000;
    }
    for _ in 0..shift.max(0) {
        let mut carry = 0u64;
        for limb in limbs.iter_mut() {
            let next = u64::from(*limb) * 2 + carry;
            *limb = (next % 1_000_000_000) as u32;
            carry = next / 1_000_000_000;
        }
        if carry > 0 {
            limbs.push(carry as u32);
        }
    }
    let mut text = String::new();
    for (index, limb) in limbs.iter().rev().enumerate() {
        if index == 0 {
            text.push_str(&limb.to_string());
        } else {
            text.push_str(&format!("{limb:09}"));
        }
    }
    text.into_bytes()
}
