//! Python の道(978〜1072 行)の計算。旧版の Python の本文を、CPython 3.10.11 と同じ結果になるように Rust で行う。
//! ファイルにも標準の入出力にも触れない(読み書きは `normalize::with_python`)。
//!
//! - 候補の順: 全文 → コードフェンスの中 → `{` ごとの読み取り。
//! - フェンスの正規表現(986 行)は、後戻りの無い手順に置き換えた(`Fences`)。
//! - `{` ごとの読み取りは、旧版のように文字列へ直してから読み直さない。往復で値は変わらず、読み直しの深さの上限は、
//!   直すとき(`json.dumps`)の上限より緩い。直すときの上限だけを、別に確かめる。
//! - 再帰の上限: `find_in_text` の深さ d のフレームは 2 + d。`json` の部品(`pyjson`)に、呼ぶフレームの深さを渡す。
use super::trace::{self, Frame, Raised};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyjson::{self, DumpOptions, Hooks, PyCtx, RawError};
use crate::commands::environment_guard::pystr;
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};
use std::sync::atomic::{AtomicBool, Ordering};

/// 封筒の鍵(981 行)。
pub const ENVELOPE_KEYS: [&str; 7] = [
    "result", "response", "output", "text", "content", "message", "stdout",
];
/// 封筒をたどる深さの上限(1000・1021 行)。
const LIMIT: usize = 4;
/// `find_in_text` の深さ 0 のフレームの深さ(`<module>` が 1)。
const TEXT_FRAME: usize = 2;

/// 旧版の Python の終わり方。
#[derive(Debug)]
pub enum Outcome {
    /// 見つからない(`sys.exit(1)`)。
    Missing,
    /// 捕まえない例外。
    Raised(Raised),
    Found {
        /// `raw_verdict.txt` に書く文字列。
        verdict: Vec<u32>,
        /// `print` へ渡す JSON(改行は付かない)。
        json: Vec<u32>,
    },
}

/// 途中で終わる理由。
#[derive(Debug)]
enum Halt {
    Raised(Raised),
    /// 取り消された。
    Cancelled,
}

type Step<T> = Result<T, Halt>;

fn within(mut halt: Halt, frame: Frame) -> Halt {
    if let Halt::Raised(raised) = &mut halt {
        raised.frames.push(frame);
    }
    halt
}

/// `open(…, encoding="utf-8", errors="replace").read()`。
pub fn read_text(data: &[u8]) -> Vec<u32> {
    let text = String::from_utf8_lossy(data);
    let mut out = Vec::with_capacity(text.len());
    let mut chars = text.chars().peekable();
    while let Some(c) = chars.next() {
        // 改行の読み替え(`newline=None`)。
        if c == '\r' {
            if chars.peek() == Some(&'\n') {
                chars.next();
            }
            out.push(u32::from('\n'));
        } else {
            out.push(u32::from(c));
        }
    }
    out
}

/// `find_in_text` と、その後の組み立て。`max_digits` は整数の桁の上限。
pub fn normalize(text: &[u32], max_digits: usize, cancelled: &AtomicBool) -> Outcome {
    let search = Search {
        max_digits,
        cancelled,
    };
    let found = match search.find_in_text(text, 0) {
        Ok(Some(found)) => found,
        // 取り消した側は、結果を見ない。
        Ok(None) | Err(Halt::Cancelled) => return Outcome::Missing,
        Err(halt) => {
            return match within(halt, trace::MODULE_FIND) {
                Halt::Raised(raised) => Outcome::Raised(raised),
                Halt::Cancelled => Outcome::Missing,
            };
        }
    };
    match search.compose(&found) {
        Ok((verdict, json)) => Outcome::Found { verdict, json },
        // 読めた値の深さと桁は、書き直しの上限より手前なので、ここへは来ない(実測)。来ても、指摘 0 件にはしない。
        Err(_) => Outcome::Missing,
    }
}

struct Search<'a> {
    max_digits: usize,
    cancelled: &'a AtomicBool,
}

impl Search<'_> {
    fn ctx(&self, depth: usize) -> PyCtx {
        PyCtx {
            depth,
            max_str_digits: self.max_digits,
        }
    }

    /// `find`(1000〜1016 行)。
    fn find(&self, value: &PyValue, depth: usize) -> Step<Option<PyDict>> {
        if depth > LIMIT {
            return Ok(None);
        }
        let look = |inner: &PyValue, frame: Frame| {
            match inner {
                PyValue::Str(text) => self.find_in_text(text.as_codepoints(), depth + 1),
                _ => self.find(inner, depth + 1),
            }
            .map_err(|halt| within(halt, frame))
        };
        match value {
            PyValue::Dict(dict) => {
                if dict.contains_str("verdict") || dict.contains_str("issues") {
                    return Ok(Some(dict.clone()));
                }
                let envelope = ENVELOPE_KEYS.iter().filter_map(|key| dict.get_str(key));
                for inner in envelope {
                    if let Some(got) = look(inner, trace::FIND_IN_DICT)? {
                        return Ok(Some(got));
                    }
                }
                for (key, inner) in dict.iter() {
                    let known = key.as_str().is_some_and(|key| {
                        ENVELOPE_KEYS
                            .iter()
                            .any(|name| is(key.as_codepoints(), name))
                    });
                    if known {
                        continue;
                    }
                    if let Some(got) = look(inner, trace::FIND_IN_DICT)? {
                        return Ok(Some(got));
                    }
                }
                Ok(None)
            }
            PyValue::List(items) => {
                for inner in items {
                    if let Some(got) = look(inner, trace::FIND_IN_LIST)? {
                        return Ok(Some(got));
                    }
                }
                Ok(None)
            }
            _ => Ok(None),
        }
    }

    /// `find_in_text`(1019〜1034 行)。
    fn find_in_text(&self, text: &[u32], depth: usize) -> Step<Option<PyDict>> {
        if depth > LIMIT {
            return Ok(None);
        }
        if let Some(got) = self.try_text(text, depth)? {
            return Ok(Some(got));
        }
        for (start, end) in Fences::new(text) {
            let inner = text.get(start..end).unwrap_or_default();
            if let Some(got) = self.try_text(inner, depth)? {
                return Ok(Some(got));
            }
        }
        for (at, _) in text.iter().enumerate().filter(|(_, c)| **c == BRACE) {
            if self.cancelled.load(Ordering::Relaxed) {
                return Err(Halt::Cancelled);
            }
            let rest = text.get(at..).unwrap_or_default();
            let ctx = self.ctx(TEXT_FRAME + depth + 1);
            let value = match pyjson::raw_decode(rest, ctx) {
                Ok((value, _)) => value,
                Err(RawError::Decode(_)) => continue,
                Err(RawError::Raised(error)) if error.is_instance("ValueError") => continue,
                Err(RawError::Raised(error)) => {
                    let mut frames = Vec::new();
                    if fails_in_init(
                        &error,
                        rest,
                        ctx.depth + 2,
                        &|ctx| match pyjson::raw_decode(rest, ctx) {
                            Err(RawError::Decode(at)) => Some(at),
                            _ => None,
                        },
                        ctx,
                    ) {
                        frames.push(trace::ERROR_INIT);
                    }
                    frames.extend([
                        trace::RAW_DECODE,
                        trace::CANDIDATES_DECODE,
                        trace::TEXT_CANDIDATES,
                    ]);
                    return Err(Halt::Raised(Raised::new(error, &frames)));
                }
            };
            // `json.dumps` が通る段の数(993 - d)。
            if nesting(&value) > pyjson::RECURSION_LIMIT - (ctx.depth + 4) {
                let error = PyException::recursion(" while encoding a JSON object");
                return Err(Halt::Raised(Raised::new(
                    error,
                    &[
                        trace::ITERENCODE,
                        trace::ENCODE,
                        trace::DUMPS,
                        trace::CANDIDATES_DUMPS,
                        trace::TEXT_CANDIDATES,
                    ],
                )));
            }
            if let Some(got) = self.descend(&value, depth)? {
                return Ok(Some(got));
            }
        }
        Ok(None)
    }

    /// 1 つの候補(1023〜1033 行)。
    fn try_text(&self, candidate: &[u32], depth: usize) -> Step<Option<PyDict>> {
        if self.cancelled.load(Ordering::Relaxed) {
            return Err(Halt::Cancelled);
        }
        let candidate = pystr::strip(candidate);
        if candidate.is_empty() {
            return Ok(None);
        }
        let ctx = self.ctx(TEXT_FRAME + depth);
        let value = match pyjson::loads_str(candidate, Hooks::None, ctx) {
            Ok(value) => value,
            Err(error) if error.is_instance("ValueError") => return Ok(None),
            Err(error) => {
                let mut frames = Vec::new();
                if fails_in_init(
                    &error,
                    candidate,
                    ctx.depth + 4,
                    &|ctx| decode_error_at(&pyjson::loads_str(candidate, Hooks::None, ctx).err()?),
                    ctx,
                ) {
                    frames.push(trace::ERROR_INIT);
                }
                frames.extend([
                    trace::RAW_DECODE,
                    trace::DECODE,
                    trace::LOADS,
                    trace::TEXT_LOADS,
                ]);
                return Err(Halt::Raised(Raised::new(error, &frames)));
            }
        };
        self.descend(&value, depth)
    }

    /// `got = find(obj, depth + 1)` と `if got:`。
    fn descend(&self, value: &PyValue, depth: usize) -> Step<Option<PyDict>> {
        self.find(value, depth + 1)
            .map_err(|halt| within(halt, trace::TEXT_FIND))
    }

    /// `as_text`(1037〜1045 行)。`None` は空の文字列。
    fn as_text(&self, value: &PyValue) -> Result<Vec<u32>, PyException> {
        Ok(match value {
            PyValue::None => Vec::new(),
            PyValue::Bool(true) => pystr::cps("true"),
            PyValue::Bool(false) => pystr::cps("false"),
            PyValue::Str(text) => text.as_codepoints().to_vec(),
            _ => pyjson::dumps(value, DumpOptions::ALLOWLIST, self.ctx(TEXT_FRAME))?,
        })
    }

    /// 1051〜1072 行: (元の verdict, 印字する JSON)。
    fn compose(&self, found: &PyDict) -> Result<(Vec<u32>, Vec<u32>), PyException> {
        let mut norm = Vec::new();
        let issues = found.get_str("issues").and_then(PyValue::as_list);
        for item in issues
            .unwrap_or_default()
            .iter()
            .filter_map(PyValue::as_dict)
        {
            // `it.get(a) or it.get(b) or <既定>`。
            let text = |keys: &[&str], default: &str| -> Result<PyValue, PyException> {
                let default = PyValue::from(default);
                let value = keys
                    .iter()
                    .filter_map(|key| item.get_str(key))
                    .find(|value| value.truthy())
                    .unwrap_or(&default);
                string(self.as_text(value)?)
            };
            let mut issue = PyDict::new();
            issue.insert_str("file", text(&["file", "path"], "")?);
            let line = item.get_str("line").cloned().unwrap_or(PyValue::None);
            issue.insert_str("line", line);
            issue.insert_str("category", text(&["category"], "")?);
            issue.insert_str("severity", text(&["severity"], "minor")?);
            issue.insert_str("description", text(&["description", "issue"], "")?);
            issue.insert_str("suggestion", text(&["suggestion", "fix"], "")?);
            norm.push(PyValue::Dict(issue));
        }
        let raw_verdict = self.as_text(found.get_str("verdict").unwrap_or(&PyValue::None))?;
        let verdict = match known_verdict(&raw_verdict) {
            Some(verdict) => verdict,
            None if norm.is_empty() => "APPROVED",
            None => "CHANGES_REQUESTED",
        };
        let mut result = PyDict::new();
        result.insert_str("verdict", PyValue::from(verdict));
        result.insert_str("issues", PyValue::List(norm));
        let mut json = Vec::new();
        self.indented(&PyValue::Dict(result), 0, &mut json)?;
        Ok((raw_verdict, json))
    }

    /// `json.dumps(…, ensure_ascii=False, indent=2)`。深さの上限には届かない(実測)。
    fn indented(
        &self,
        value: &PyValue,
        level: usize,
        out: &mut Vec<u32>,
    ) -> Result<(), PyException> {
        let line = |out: &mut Vec<u32>, level: usize| {
            out.push(u32::from('\n'));
            out.extend(std::iter::repeat_n(u32::from(' '), level * 2));
        };
        let scalar =
            |value: &PyValue| pyjson::dumps(value, DumpOptions::ALLOWLIST, self.ctx(TEXT_FRAME));
        match value {
            PyValue::List(items) if !items.is_empty() => {
                out.push(u32::from('['));
                for (index, item) in items.iter().enumerate() {
                    if index > 0 {
                        out.push(u32::from(','));
                    }
                    line(out, level + 1);
                    self.indented(item, level + 1, out)?;
                }
                line(out, level);
                out.push(u32::from(']'));
            }
            PyValue::Dict(dict) if !dict.is_empty() => {
                out.push(BRACE);
                for (index, (key, item)) in dict.iter().enumerate() {
                    if index > 0 {
                        out.push(u32::from(','));
                    }
                    line(out, level + 1);
                    out.extend(scalar(key)?);
                    out.extend([u32::from(':'), u32::from(' ')]);
                    self.indented(item, level + 1, out)?;
                }
                line(out, level);
                out.push(u32::from('}'));
            }
            _ => out.extend(scalar(value)?),
        }
        Ok(())
    }
}

const BRACE: u32 = 0x7b;

/// 文字番号の列が、その ASCII の語と同じか。
fn is(text: &[u32], word: &str) -> bool {
    text.len() == word.len()
        && text
            .iter()
            .zip(word.bytes())
            .all(|(c, b)| *c == u32::from(b))
}

fn string(text: Vec<u32>) -> Result<PyValue, PyException> {
    dev_workflow_core::loop_state::CodepointString::try_from_codepoints(text)
        .map(PyValue::Str)
        .map_err(|_| PyException::value_error("文字番号が範囲の外"))
}

/// 入れ物の段の数。
fn nesting(value: &PyValue) -> usize {
    match value {
        PyValue::List(items) => 1 + items.iter().map(nesting).max().unwrap_or(0),
        PyValue::Dict(dict) => 1 + dict.values().map(nesting).max().unwrap_or(0),
        _ => 0,
    }
}

/// `raw_verdict.upper()` が当たる語。大文字にすると 2 つの語の字になるのは、ASCII のほかに `ſ`・`ﬅ`・`ﬆ` だけ。
pub fn known_verdict(text: &[u32]) -> Option<&'static str> {
    let mut upper = Vec::with_capacity(text.len());
    for c in text {
        match c {
            0x61..=0x7a => upper.push(c - 0x20),
            0x17f => upper.push(u32::from('S')),
            0xfb05 | 0xfb06 => upper.extend([u32::from('S'), u32::from('T')]),
            _ => upper.push(*c),
        }
    }
    ["APPROVED", "CHANGES_REQUESTED"]
        .into_iter()
        .find(|word| is(&upper, word))
}

/// `JSONDecodeError` の文の `(char N)` の N。ほかの例外なら `None`。
fn decode_error_at(error: &PyException) -> Option<usize> {
    if error.type_name != "JSONDecodeError" {
        return None;
    }
    let message = pystr::to_string(error.message.as_codepoints());
    let (_, tail) = message.rsplit_once("(char ")?;
    tail.strip_suffix(')')?.parse().ok()
}

/// 上限の手前の構文の誤りが、`JSONDecodeError` を作る関数(`json/decoder.py` の 32 行)の中で上限に当たったか。
///
/// 構文の誤りは、上限の手前の 3 段で別の文の `RecursionError` に替わる。そのうち一番浅い段だけに、32 行のフレームが付く。
/// 同じ文は、上限ちょうどの段の `NaN`・`Infinity` と、上限ちょうどの段の構文の誤りでも出る。見分け方: 1 段浅い所から
/// 読んだことにすると、一番浅い段だけは、ふつうの構文の誤りになる。定数でも、そうなることがある(定数を通り越して、後ろの
/// 誤りに当たる)ので、誤りの手前に、上限ちょうどの段の定数が無いことも確かめる。`outside` は、入れ物の外の再帰の深さ。
fn fails_in_init(
    error: &PyException,
    text: &[u32],
    outside: usize,
    again: &dyn Fn(PyCtx) -> Option<usize>,
    ctx: PyCtx,
) -> bool {
    if *error != PyException::recursion(" while calling a Python object") {
        return false;
    }
    let shallower = PyCtx {
        depth: ctx.depth - 1,
        ..ctx
    };
    let Some(end) = again(shallower) else {
        return false;
    };
    let deepest = pyjson::RECURSION_LIMIT - outside;
    let mut level = 0usize;
    let mut quoted = false;
    let mut escaped = false;
    for c in text.iter().take(end).filter_map(|c| char::from_u32(*c)) {
        if quoted {
            match c {
                _ if escaped => escaped = false,
                '\\' => escaped = true,
                '"' => quoted = false,
                _ => {}
            }
            continue;
        }
        match c {
            '"' => quoted = true,
            '[' | '{' => level += 1,
            ']' | '}' => level = level.saturating_sub(1),
            // 誤りの手前は正しい JSON なので、文字列の外の `N` と `I` は、定数の頭だけ。
            'N' | 'I' if level == deepest => return false,
            _ => {}
        }
    }
    true
}

/// ```` ```(?:json)?\s*(.+?)``` ````(986 行)の、1 つ目の括弧の範囲。後戻りをしない。
///
/// 1. 次の ```` ``` ```` を s とする。`json` が続けば s + 7 を先に、だめなら s + 3 を、中身の始まりの候補 a とする。
/// 2. a から空白を全部飛ばして w。w + 1 から後の最初の ```` ``` ```` を e とし、在れば、中身は w から e まで。
/// 3. e が無く、w に ```` ``` ```` が在り、空白が 1 字以上在れば、中身は最後の空白の 1 字。
/// 4. どちらの a でもだめなら、s + 1 から続ける。
pub struct Fences<'a> {
    text: &'a [u32],
    at: usize,
}

const FENCE: [u32; 3] = [0x60; 3];
const JSON: [u32; 4] = [0x6a, 0x73, 0x6f, 0x6e];

impl<'a> Fences<'a> {
    pub fn new(text: &'a [u32]) -> Self {
        Self { text, at: 0 }
    }

    fn fence_from(&self, start: usize) -> Option<usize> {
        self.text
            .get(start..)?
            .windows(FENCE.len())
            .position(|window| window == FENCE)
            .map(|found| start + found)
    }

    /// 中身の範囲と、次に探す位置。
    fn content(&self, start: usize) -> Option<((usize, usize), usize)> {
        let rest = self.text.get(start..)?;
        let blank = rest
            .iter()
            .position(|c| !pystr::is_space(*c))
            .unwrap_or(rest.len());
        let word = start + blank;
        if let Some(end) = self.fence_from(word + 1) {
            return Some(((word, end), end + FENCE.len()));
        }
        let closed = self.text.get(word..).is_some_and(|t| t.starts_with(&FENCE));
        (closed && blank > 0).then(|| ((word - 1, word), word + FENCE.len()))
    }
}

impl Iterator for Fences<'_> {
    type Item = (usize, usize);

    fn next(&mut self) -> Option<(usize, usize)> {
        loop {
            let start = self.fence_from(self.at)?;
            let after = start + FENCE.len();
            let named = self
                .text
                .get(after..)
                .is_some_and(|rest| rest.starts_with(&JSON));
            let found = named
                .then(|| self.content(after + JSON.len()))
                .flatten()
                .or_else(|| self.content(after));
            match found {
                Some((range, next)) => {
                    self.at = next;
                    return Some(range);
                }
                None => self.at = start + 1,
            }
        }
    }
}

/// 形の確かめ(1177〜1179 行)の Python: UTF-8 の JSON で、辞書で、`verdict` が文字列で、`issues` が列か。
pub fn has_shape(data: &[u8], max_digits: usize) -> bool {
    let ctx = PyCtx {
        depth: 2,
        max_str_digits: max_digits,
    };
    let Ok(text) = pyjson::decode_utf8(data, false) else {
        return false;
    };
    let Ok(PyValue::Dict(found)) = pyjson::loads_str(&text, Hooks::None, ctx) else {
        return false;
    };
    found.get_str("verdict").is_some_and(PyValue::is_str)
        && found.get_str("issues").and_then(PyValue::as_list).is_some()
}

/// `open(…, "w", encoding="utf-8").write(text)` の符号化。
pub fn encode_strict(text: &[u32]) -> Result<Vec<u8>, PyException> {
    let surrogate = |c: &u32| (0xd800..=0xdfff).contains(c);
    if let Some(start) = text.iter().position(surrogate) {
        let run = text.iter().skip(start).take_while(|c| surrogate(c)).count();
        return Err(pystr::encode_error(&pystr::EncodeFailure {
            start,
            end: start + run,
            text: text.get(start..start + run).unwrap_or_default().to_vec(),
        }));
    }
    pystr::encode_fs(text).map_err(|failure| pystr::encode_error(&failure))
}
