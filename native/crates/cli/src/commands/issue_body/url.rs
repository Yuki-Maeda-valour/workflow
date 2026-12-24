//! 本家 3.10.11 の `urllib.parse.urlsplit`(`urllib/parse.py` の 436〜491 行)と、旧版の `run_create` の
//! URL の確かめ(:430-435)の写し。
//!
//! - `\t`・`\r`・`\n` を除く(`_UNSAFE_URL_BYTES_TO_REMOVE`)。3.10.11 には先頭の C0 制御文字と空白を除く処理は無い。
//! - `:` の前が全部 `scheme_chars` なら、その部分を ASCII の小文字にして scheme にする。
//! - `//` で始まれば、`/`・`?`・`#` の最初の位置までを netloc にし、`[` と `]` の片方だけなら
//!   `ValueError("Invalid IPv6 URL")`。
//! - `#` の後を fragment、`?` の後を query に分ける(どちらも最初の 1 つで分ける)。
//! - `_checknetloc`: netloc が ASCII でなければ、`@`・`:`・`#`・`?` を除いた字を NFKC にしたときに `/?#@:` の
//!   どれかが現れれば `ValueError`。現れうる字は 19 個([`NFKC_NETLOC_SEPARATORS`])。それ以外の字が NFKC で
//!   変わっても、この 5 字は現れない。
//!
//! [`NFKC_NETLOC_SEPARATORS`]: super::values::NFKC_NETLOC_SEPARATORS
use super::traceback::{Frame, frames as f};
use super::values::{NFKC_NETLOC_SEPARATORS, PyStr, from_str};

/// `SplitResult`。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Split {
    pub scheme: PyStr,
    pub netloc: PyStr,
    pub path: PyStr,
    pub query: PyStr,
    pub fragment: PyStr,
}

/// `urlsplit` の `ValueError`(段は `urlsplit` の中の段。呼出側が自分の段の後ろに足す)。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct SplitError {
    pub frames: Vec<Frame>,
    pub message: String,
}

fn is_scheme_char(code: u32) -> bool {
    matches!(code, 0x61..=0x7a | 0x41..=0x5a | 0x30..=0x39 | 0x2b | 0x2d | 0x2e)
}

fn position(text: &[u32], code: char) -> Option<usize> {
    text.iter().position(|&c| c == u32::from(code))
}

/// `urlsplit(url)`(scheme の既定は空、`allow_fragments=True`)。
pub fn urlsplit(url: &[u32]) -> Result<Split, SplitError> {
    let mut url: PyStr = url
        .iter()
        .copied()
        .filter(|&code| !matches!(code, 0x09 | 0x0d | 0x0a))
        .collect();
    let mut scheme = Vec::new();
    if let Some(i) = position(&url, ':')
        && i > 0
        && url[..i].iter().all(|&code| is_scheme_char(code))
    {
        scheme = url[..i]
            .iter()
            .map(|&code| {
                if (0x41..=0x5a).contains(&code) {
                    code + 0x20
                } else {
                    code
                }
            })
            .collect();
        url = url[i + 1..].to_vec();
    }
    let mut netloc = Vec::new();
    if url.starts_with(&from_str("//")) {
        let end = ['/', '?', '#']
            .iter()
            .filter_map(|&delimiter| url[2..].iter().position(|&c| c == u32::from(delimiter)))
            .map(|at| at + 2)
            .min()
            .unwrap_or(url.len());
        netloc = url[2..end].to_vec();
        url = url[end..].to_vec();
        let open = position(&netloc, '[').is_some();
        let close = position(&netloc, ']').is_some();
        if open != close {
            return Err(SplitError {
                frames: vec![f::URLSPLIT_IPV6],
                message: "Invalid IPv6 URL".to_owned(),
            });
        }
    }
    let mut fragment = Vec::new();
    if let Some(at) = position(&url, '#') {
        fragment = url[at + 1..].to_vec();
        url.truncate(at);
    }
    let mut query = Vec::new();
    if let Some(at) = position(&url, '?') {
        query = url[at + 1..].to_vec();
        url.truncate(at);
    }
    // _checknetloc(netloc)
    if !netloc.is_empty()
        && netloc.iter().any(|&code| code >= 0x80)
        && netloc
            .iter()
            .filter(|&&code| !matches!(code, 0x40 | 0x3a | 0x23 | 0x3f))
            .any(|code| NFKC_NETLOC_SEPARATORS.contains(code))
    {
        let shown: String = netloc
            .iter()
            .map(|&code| char::from_u32(code).unwrap_or('\u{fffd}'))
            .collect();
        return Err(SplitError {
            frames: vec![f::URLSPLIT_CHECK, f::CHECKNETLOC_RAISE],
            message: format!(
                "netloc '{shown}' contains invalid characters under NFKC normalization"
            ),
        });
    }
    Ok(Split {
        scheme,
        netloc,
        path: url,
        query,
        fragment,
    })
}

/// `re.fullmatch(r"/([^/]+)/([^/]+)/issues/([1-9][0-9]*)", path)` の 3 つの組。
pub fn issue_path(path: &[u32]) -> Option<(PyStr, PyStr, PyStr)> {
    let rest = path.strip_prefix(&[u32::from(b'/')][..])?;
    let first = position(rest, '/')?;
    let (owner, rest) = (&rest[..first], &rest[first + 1..]);
    let second = position(rest, '/')?;
    let (name, rest) = (&rest[..second], &rest[second..]);
    let digits = rest.strip_prefix(&from_str("/issues/")[..])?;
    let ok = !owner.is_empty()
        && !name.is_empty()
        && digits.first().is_some_and(|&c| (0x31..=0x39).contains(&c))
        && digits.iter().all(|&c| (0x30..=0x39).contains(&c));
    ok.then(|| (owner.to_vec(), name.to_vec(), digits.to_vec()))
}
