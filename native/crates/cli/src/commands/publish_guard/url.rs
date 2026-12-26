//! 旧版の `exact_pr_url`(publish-guard.py:219-231)。`gh pr create` の出力から、固定リポジトリの PR の URL 1 件を取り出す。
//!
//! - `urlparse` は本家 CPython 3.10.11 の `urllib/parse.py` の写し(`\t`・`\r`・`\n` だけを消す。先頭の制御文字は消さない。
//!   角括弧は片方だけのときだけ誤り)。
//! - 数字の表と、NFKC で区切りの字を含む 19 字の表は、本家 3.10.11(Unicode 13.0.0)から作った。固定期待
//!   `native/fixtures/r4n/unicode.json`・`url.json` は、比較器 `native/ci/check_r4n.py` が本家で作り直して照らす。
use super::child::Stop;
use super::publish::{is_line_boundary, strip};
use super::pyjson::chars::{self, PyStr};
use super::text;
use super::traceback::{Exception, Raised, Site, UrlCall};

const NOT_ONE_LINE: &str = "PR 作成結果が URL 1 件でない";
const NOT_THE_REPOSITORY: &str = "PR 作成結果が固定リポジトリの URL 1 件でない";

/// `str.isdigit()` が真で、`int()` が読めない字(10 進の数字でない数字。上付き・丸付きなど)の範囲。
const DIGIT_NOT_DECIMAL: [(u32, u32); 20] = [
    (0xb2, 0xb3),
    (0xb9, 0xb9),
    (0x1369, 0x1371),
    (0x19da, 0x19da),
    (0x2070, 0x2070),
    (0x2074, 0x2079),
    (0x2080, 0x2089),
    (0x2460, 0x2468),
    (0x2474, 0x247c),
    (0x2488, 0x2490),
    (0x24ea, 0x24ea),
    (0x24f5, 0x24fd),
    (0x24ff, 0x24ff),
    (0x2776, 0x277e),
    (0x2780, 0x2788),
    (0x278a, 0x2792),
    (0x10a40, 0x10a43),
    (0x10e60, 0x10e68),
    (0x11052, 0x1105a),
    (0x1f100, 0x1f10a),
];

/// NFKC で `/`・`?`・`#`・`@`・`:` のどれかを含む字(その 5 字を除く)。`_checknetloc` の誤りになる。
const NFKC_DELIMITERS: [u32; 19] = [
    0x2047, 0x2048, 0x2049, 0x2100, 0x2101, 0x2105, 0x2106, 0x2a74, 0xfe13, 0xfe16, 0xfe55, 0xfe56,
    0xfe5f, 0xfe6b, 0xff03, 0xff0f, 0xff1a, 0xff1f, 0xff20,
];

/// `str.isdigit()` の 1 文字版(Unicode 13)。
pub fn is_digit(code: u32) -> bool {
    chars::decimal_value(code).is_some()
        || DIGIT_NOT_DECIMAL
            .iter()
            .any(|&(start, end)| (start..=end).contains(&code))
}

/// `urlparse` の結果(6 欄)。
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct ParsedUrl {
    pub scheme: PyStr,
    pub netloc: PyStr,
    pub path: PyStr,
    pub params: PyStr,
    pub query: PyStr,
    pub fragment: PyStr,
}

/// `urlparse` の `ValueError`。
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum UrlError {
    /// `Invalid IPv6 URL`(parse.py:483)。
    Ipv6,
    /// NFKC の確かめ(parse.py:433)。値は netloc。
    Nfkc(PyStr),
}

const fn code(byte: u8) -> u32 {
    byte as u32
}

fn find(text: &[u32], byte: u8) -> Option<usize> {
    text.iter().position(|&item| item == code(byte))
}

/// `text.split(c, 1)`(区切りがあるとき)。無ければ全体と空。
fn split_once(text: &[u32], byte: u8) -> (&[u32], &[u32]) {
    match find(text, byte) {
        Some(at) => (&text[..at], &text[at + 1..]),
        None => (text, &[]),
    }
}

/// `scheme_chars`(ASCII の英数字と `+-.`)。
fn scheme_char(item: u32) -> bool {
    u8::try_from(item).is_ok_and(|byte| byte.is_ascii_alphanumeric() || b"+-.".contains(&byte))
}

/// `uses_params`(parse.py:58-60)。
fn uses_params(scheme: &[u32]) -> bool {
    [
        "", "ftp", "hdl", "prospero", "http", "imap", "https", "shttp", "rtsp", "rtspu", "sip",
        "sips", "mms", "sftp", "tel",
    ]
    .iter()
    .any(|name| text::lit(name) == scheme)
}

/// `urllib.parse.urlparse(url)`(parse.py:366-399・437-491)。
pub fn urlparse(url: &[u32]) -> Result<ParsedUrl, UrlError> {
    let url: PyStr = url
        .iter()
        .copied()
        .filter(|&item| !matches!(item, 0x09 | 0x0a | 0x0d))
        .collect();
    let mut parsed = ParsedUrl::default();
    let mut rest = url.as_slice();
    if let Some(at) = find(rest, b':').filter(|&at| at > 0)
        && rest[..at].iter().all(|&item| scheme_char(item))
    {
        parsed.scheme = rest[..at]
            .iter()
            .map(|&item| match item {
                0x41..=0x5a => item + 0x20,
                other => other,
            })
            .collect();
        rest = &rest[at + 1..];
    }
    if rest.starts_with(&[code(b'/'), code(b'/')]) {
        let end = rest[2..]
            .iter()
            .position(|&item| b"/?#".map(code).contains(&item))
            .map_or(rest.len(), |at| at + 2);
        parsed.netloc = rest[2..end].to_vec();
        rest = &rest[end..];
        if find(&parsed.netloc, b'[').is_some() != find(&parsed.netloc, b']').is_some() {
            return Err(UrlError::Ipv6);
        }
    }
    let (before, fragment) = split_once(rest, b'#');
    let (path, query) = split_once(before, b'?');
    if parsed
        .netloc
        .iter()
        .any(|item| NFKC_DELIMITERS.contains(item))
    {
        return Err(UrlError::Nfkc(parsed.netloc));
    }
    parsed.fragment = fragment.to_vec();
    parsed.query = query.to_vec();
    // `_splitparams`: 最後の `/` の後の、最初の `;` で分ける。
    let last = path
        .iter()
        .rposition(|&item| item == code(b'/'))
        .unwrap_or(0);
    match find(&path[last..], b';').filter(|_| uses_params(&parsed.scheme)) {
        Some(at) => {
            parsed.path = path[..last + at].to_vec();
            parsed.params = path[last + at + 1..].to_vec();
        }
        None => parsed.path = path.to_vec(),
    }
    Ok(parsed)
}

/// `int(text)`(`text` は `isdigit()` が真の字だけ)。値は、先頭の 0 を落とした 10 進の桁(0 は `0`)。
/// 失敗は `ValueError` の文。桁の数え方は、10 進の数字でない字の手前まで(先頭の 0 も数える)。
pub fn int_digits(text: &[u32], max_digits: usize) -> Result<Vec<u8>, String> {
    let digits: Vec<u8> = text
        .iter()
        .map_while(|&item| chars::decimal_value(item))
        .map(|value| b'0' + value as u8)
        .collect();
    if max_digits != 0 && digits.len() > max_digits {
        return Err(format!(
            "Exceeds the limit ({max_digits}) for integer string conversion: value has {} digits; use sys.set_int_max_str_digits() to increase the limit",
            digits.len()
        ));
    }
    if digits.len() != text.len() || text.is_empty() {
        // `%.200R`: repr の先頭 200 字だけを出す。
        let shown = chars::repr(text);
        return Err(format!(
            "invalid literal for int() with base 10: {}",
            text::to_string(&shown[..shown.len().min(200)])
        ));
    }
    let start = digits
        .iter()
        .position(|&digit| digit != b'0')
        .unwrap_or(digits.len() - 1);
    Ok(digits[start..].to_vec())
}

/// `exact_pr_url` の戻り値(URL の行と、PR の番号の 10 進の桁)。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct PrUrl {
    pub url: PyStr,
    pub number: Vec<u8>,
}

fn value_error(call: UrlCall, value: String) -> Stop {
    Stop::Raised(Raised::single(
        Site::Url(call),
        Exception {
            type_name: "ValueError",
            value,
        },
    ))
}

/// 旧版の `exact_pr_url(text, repo)`。`repo` は `repo_parts` の 3 つ(ホスト・owner・name)。
pub fn exact_pr_url(output: &[u32], repo: [&[u32]; 3], max_digits: usize) -> Result<PrUrl, Stop> {
    let lines: Vec<&[u32]> = output
        .split(|&item| is_line_boundary(item))
        .map(strip)
        .filter(|line| !line.is_empty())
        .collect();
    let [url] = lines.as_slice() else {
        return Err(Stop::Failed(NOT_ONE_LINE));
    };
    let parsed = urlparse(url).map_err(|error| match error {
        UrlError::Ipv6 => value_error(UrlCall::Ipv6, "Invalid IPv6 URL".to_owned()),
        UrlError::Nfkc(netloc) => value_error(
            UrlCall::Nfkc,
            format!(
                "netloc '{}' contains invalid characters under NFKC normalization",
                text::to_string(&netloc)
            ),
        ),
    })?;
    let [host, owner, name] = repo;
    let pieces: Vec<&[u32]> = parsed.path.split(|&item| item == code(b'/')).collect();
    let number = match pieces.as_slice() {
        [first, second, third, fourth, fifth]
            if parsed.scheme == text::lit("https")
                && parsed.netloc == host
                && parsed.params.is_empty()
                && parsed.query.is_empty()
                && parsed.fragment.is_empty()
                && first.is_empty()
                && *second == owner
                && *third == name
                && *fourth == text::lit("pull")
                && !fifth.is_empty()
                && fifth.iter().all(|&item| is_digit(item)) =>
        {
            int_digits(fifth, max_digits).map_err(|text| value_error(UrlCall::Number, text))?
        }
        _ => return Err(Stop::Failed(NOT_THE_REPOSITORY)),
    };
    if number == b"0" {
        return Err(Stop::Failed(NOT_THE_REPOSITORY));
    }
    Ok(PrUrl {
        url: url.to_vec(),
        number,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[derive(serde::Deserialize)]
    struct UnicodeFixture {
        version: String,
        digit: Vec<(u32, u32)>,
        decimal_zero: Vec<u32>,
        space: Vec<(u32, u32)>,
        line_boundary: Vec<(u32, u32)>,
        nfkc_delimiter: Vec<u32>,
    }

    fn within(ranges: &[(u32, u32)], item: u32) -> bool {
        ranges
            .iter()
            .any(|&(start, end)| (start..=end).contains(&item))
    }

    #[test]
    fn unicode_tables_match_the_fixture_at_every_code_point() {
        let fixture: UnicodeFixture =
            serde_json::from_str(include_str!("../../../../../fixtures/r4n/unicode.json")).unwrap();
        assert_eq!(fixture.version, chars::UNICODE_VERSION);
        assert_eq!(fixture.nfkc_delimiter, NFKC_DELIMITERS);
        let mut zeros = Vec::new();
        for item in 0..0x11_0000 {
            assert_eq!(is_digit(item), within(&fixture.digit, item), "{item:x}");
            assert_eq!(
                chars::is_space(item),
                within(&fixture.space, item),
                "{item:x}"
            );
            assert_eq!(
                is_line_boundary(item),
                within(&fixture.line_boundary, item),
                "{item:x}"
            );
            if chars::decimal_value(item) == Some(0) {
                zeros.push(item);
            }
        }
        assert_eq!(zeros, fixture.decimal_zero);
    }

    #[derive(serde::Deserialize)]
    struct UrlFixture {
        repo: String,
        cases: Vec<UrlCase>,
        parse: Vec<ParseCase>,
    }

    #[derive(serde::Deserialize)]
    struct UrlCase {
        text: String,
        max_digits: usize,
        /// `ok`(URL と番号)・`failed`(文)・`raised`(例外の型と文と、いちばん内側の段の行番号)。
        result: Vec<String>,
    }

    #[derive(serde::Deserialize)]
    struct ParseCase {
        url: String,
        /// 6 欄か、`ValueError` の文 1 つ。
        result: Vec<String>,
    }

    fn fixture() -> UrlFixture {
        serde_json::from_str(include_str!("../../../../../fixtures/r4n/url.json")).unwrap()
    }

    #[test]
    fn exact_pr_url_matches_the_fixture() {
        let fixture = fixture();
        assert!(fixture.cases.len() >= 80);
        let repo = text::lit(&fixture.repo);
        let parts: Vec<&[u32]> = repo.split(|&item| item == code(b'/')).collect();
        for case in fixture.cases {
            let got = match exact_pr_url(
                &text::lit(&case.text),
                [parts[0], parts[1], parts[2]],
                case.max_digits,
            ) {
                Ok(found) => vec![
                    "ok".to_owned(),
                    text::to_string(&found.url),
                    String::from_utf8(found.number).unwrap(),
                ],
                Err(Stop::Failed(message)) => vec!["failed".to_owned(), message.to_owned()],
                Err(Stop::Raised(raised)) => vec![
                    "raised".to_owned(),
                    raised.0[0].exception.type_name.to_owned(),
                    raised.0[0].exception.value.clone(),
                    raised.0[0].frames.last().unwrap().line.to_string(),
                ],
                Err(other) => panic!("{other:?}"),
            };
            assert_eq!(got, case.result, "{:?}", case.text);
        }
    }

    #[test]
    fn urlparse_matches_the_fixture() {
        let fixture = fixture();
        assert!(fixture.parse.len() >= 40);
        for case in fixture.parse {
            let got = match urlparse(&text::lit(&case.url)) {
                Ok(found) => [
                    found.scheme,
                    found.netloc,
                    found.path,
                    found.params,
                    found.query,
                    found.fragment,
                ]
                .iter()
                .map(|part| text::to_string(part))
                .collect(),
                Err(UrlError::Ipv6) => vec!["Invalid IPv6 URL".to_owned()],
                Err(UrlError::Nfkc(netloc)) => vec![format!(
                    "netloc '{}' contains invalid characters under NFKC normalization",
                    text::to_string(&netloc)
                )],
            };
            assert_eq!(got, case.result, "{:?}", case.url);
        }
    }
}
