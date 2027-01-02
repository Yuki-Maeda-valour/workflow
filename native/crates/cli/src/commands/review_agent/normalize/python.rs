//! Python の道(978〜1072 行)の計算。旧版の Python の本文を、CPython 3.10.11 と同じ結果になるように Rust で行う。
//! ファイルにも標準の入出力にも触れない(読み書きは `normalize::with_python`)。
//!
//! - `verdict` か `issues` を持つ辞書を全部集める(`Search::found`)。どれも決まった形で、結果が同じときだけ返す。
//! - 文字列の中の名前の数え方(981〜988 行の正規表現)は、後戻りの無い手順に置き換えた(`names`・`size`)。
//! - 再帰の上限: `<module>` のフレームの深さが 1。`json` の部品(`pyjson`)に、呼ぶフレームの深さを渡す。
use super::trace::{self, Frame, Raised};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyjson::{self, DumpOptions, Hooks, PyCtx, RawError};
use crate::commands::environment_guard::pystr;
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};
use std::sync::atomic::{AtomicBool, Ordering};

/// 辞書と列をたどる深さの上限(991 行)。
const LIMIT: usize = 4;
/// 文字列の中を探す深さの上限(1016 行)。
const TEXT_LIMIT: usize = 3;
/// 最初の `search` のフレームの深さ(`<module>` が 1)。
const TEXT_FRAME: usize = 2;

/// 旧版の Python の終わり方。
#[derive(Debug)]
pub enum Outcome {
    /// 結果を 1 つに決められない(`sys.exit(1)`)。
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
    /// `sys.exit(1)` か、取り消された。
    Stopped,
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

/// `search` と、その後の組み立て。`max_digits` は整数の桁の上限。
pub fn normalize(text: &[u32], max_digits: usize, cancelled: &AtomicBool) -> Outcome {
    let mut search = Search {
        max_digits,
        cancelled,
        found: Vec::new(),
    };
    if let Err(halt) = search.search(text, 0, TEXT_FRAME) {
        return match within(halt, trace::MODULE_SEARCH) {
            Halt::Raised(raised) => Outcome::Raised(raised),
            // 取り消した側は、結果を見ない。
            Halt::Stopped => Outcome::Missing,
        };
    }
    // 組み立ての例外: 読めた値の深さと桁は、書き直しの上限より手前なので、ここへは来ない。来ても、止まる側にする。
    let made: Option<Vec<_>> = search
        .found
        .iter()
        .map(|found| search.compose(found).ok().flatten())
        .collect();
    let mut made = made.unwrap_or_default().into_iter();
    match made.next() {
        Some((verdict, json)) if made.all(|(_, other)| other == json) => {
            Outcome::Found { verdict, json }
        }
        _ => Outcome::Missing,
    }
}

/// `verdict` か `issues` を持つ辞書か。
fn judges(value: &PyValue) -> Option<&PyDict> {
    value
        .as_dict()
        .filter(|dict| dict.contains_str("verdict") || dict.contains_str("issues"))
}

struct Search<'a> {
    max_digits: usize,
    cancelled: &'a AtomicBool,
    /// 見つけた辞書(旧版の `found`)。
    found: Vec<PyDict>,
}

impl Search<'_> {
    fn ctx(&self, depth: usize) -> PyCtx {
        PyCtx {
            depth,
            max_str_digits: self.max_digits,
        }
    }

    fn check(&self) -> Step<()> {
        if self.cancelled.load(Ordering::Relaxed) {
            return Err(Halt::Stopped);
        }
        Ok(())
    }

    /// `find`(990〜1005 行)。`frame` は、このフレームの深さ。
    fn find(&mut self, value: &PyValue, depth: usize, frame: usize) -> Step<()> {
        if depth > LIMIT {
            return Ok(());
        }
        if let Some(dict) = judges(value) {
            let mut rest: Vec<&PyValue> = dict.values().collect();
            while let Some(inner) = rest.pop() {
                if judges(inner).is_some() {
                    return Err(Halt::Stopped);
                }
                match inner {
                    PyValue::Dict(dict) => rest.extend(dict.values()),
                    PyValue::List(items) => rest.extend(items),
                    _ => {}
                }
            }
            self.found.push(dict.clone());
            return Ok(());
        }
        let mut look = |inner: &PyValue| match inner {
            PyValue::Str(text) => self
                .search(text.as_codepoints(), depth + 1, frame + 1)
                .map_err(|halt| within(halt, trace::FIND_SEARCH)),
            _ => self
                .find(inner, depth + 1, frame + 1)
                .map_err(|halt| within(halt, trace::FIND_FIND)),
        };
        match value {
            PyValue::Dict(dict) => dict.values().try_for_each(&mut look),
            PyValue::List(items) => items.iter().try_for_each(&mut look),
            _ => Ok(()),
        }
    }

    /// `held`(1007〜1013 行)。
    fn held(&mut self, value: &PyValue, text: &[u32], depth: usize, frame: usize) -> Step<bool> {
        let before = self.found.len();
        self.find(value, depth, frame + 1)
            .map_err(|halt| within(halt, trace::HELD_FIND))?;
        let kept = self.found.get(before..).unwrap_or_default();
        if kept.is_empty() {
            return Ok(false);
        }
        let mut written = 0;
        for dict in kept {
            // 書き出すのは、内包表記のフレームの中。
            let value = PyValue::Dict(dict.clone());
            let json = pyjson::dumps(&value, DumpOptions::ALLOWLIST, self.ctx(frame + 1));
            written += size(&json.map_err(|error| {
                Halt::Raised(Raised::new(
                    error,
                    &[
                        trace::ITERENCODE,
                        trace::ENCODE,
                        trace::DUMPS,
                        trace::HELD_EACH,
                        trace::HELD_DUMPS,
                    ],
                ))
            })?);
        }
        if size(text) > written {
            return Err(Halt::Stopped);
        }
        Ok(true)
    }

    /// `search`(1015〜1036 行)。
    fn search(&mut self, text: &[u32], depth: usize, frame: usize) -> Step<()> {
        if depth > TEXT_LIMIT {
            return Ok(());
        }
        self.check()?;
        if let Some(value) = self.whole(pystr::strip(text), frame)? {
            let held = self.held(&value, text, depth + 1, frame + 1);
            if held.map_err(|halt| within(halt, trace::SEARCH_WHOLE))? {
                return Ok(());
            }
        }
        let mut done = 0;
        for (at, _) in text.iter().enumerate().filter(|(_, c)| **c == BRACE) {
            if at < done {
                continue;
            }
            self.check()?;
            let rest = text.get(at..).unwrap_or_default();
            let Some((value, length)) = self.piece(rest, frame)? else {
                continue;
            };
            let read = rest.get(..length).unwrap_or_default();
            let held = self.held(&value, read, depth + 1, frame + 1);
            if held.map_err(|halt| within(halt, trace::SEARCH_HELD))? {
                if names(text.get(done..at).unwrap_or_default()) > 0 {
                    return Err(Halt::Stopped);
                }
                done = at + length;
            }
        }
        if names(text.get(done..).unwrap_or_default()) > 0 {
            return Err(Halt::Stopped);
        }
        Ok(())
    }

    /// `json.loads(text.strip())`。`ValueError` なら `None`。
    fn whole(&self, text: &[u32], frame: usize) -> Step<Option<PyValue>> {
        let ctx = self.ctx(frame);
        let error = match pyjson::loads_str(text, Hooks::None, ctx) {
            Ok(value) => return Ok(Some(value)),
            Err(error) if error.is_instance("ValueError") => return Ok(None),
            Err(error) => error,
        };
        let again = |ctx| decode_error_at(&pyjson::loads_str(text, Hooks::None, ctx).err()?);
        let mut frames = Vec::new();
        if fails_in_init(&error, text, ctx.depth + 4, &again, ctx) {
            frames.push(trace::ERROR_INIT);
        }
        frames.extend([
            trace::RAW_DECODE,
            trace::DECODE,
            trace::LOADS,
            trace::SEARCH_WHOLE,
        ]);
        Err(Halt::Raised(Raised::new(error, &frames)))
    }

    /// `DECODER.raw_decode(text[m.start():])`。値と読んだ長さ。`ValueError` なら `None`。
    fn piece(&self, rest: &[u32], frame: usize) -> Step<Option<(PyValue, usize)>> {
        let ctx = self.ctx(frame);
        let error = match pyjson::raw_decode(rest, ctx) {
            Ok(read) => return Ok(Some(read)),
            Err(RawError::Decode(_)) => return Ok(None),
            Err(RawError::Raised(error)) if error.is_instance("ValueError") => return Ok(None),
            Err(RawError::Raised(error)) => error,
        };
        let again = |ctx| match pyjson::raw_decode(rest, ctx) {
            Err(RawError::Decode(at)) => Some(at),
            _ => None,
        };
        let mut frames = Vec::new();
        if fails_in_init(&error, rest, ctx.depth + 2, &again, ctx) {
            frames.push(trace::ERROR_INIT);
        }
        frames.extend([trace::RAW_DECODE, trace::SEARCH_DECODE]);
        Err(Halt::Raised(Raised::new(error, &frames)))
    }

    /// `as_text`(1038〜1046 行)。`None` は空の文字列。
    fn as_text(&self, value: &PyValue) -> Result<Vec<u32>, PyException> {
        Ok(match value {
            PyValue::None => Vec::new(),
            PyValue::Bool(true) => pystr::cps("true"),
            PyValue::Bool(false) => pystr::cps("false"),
            PyValue::Str(text) => text.as_codepoints().to_vec(),
            _ => pyjson::dumps(value, DumpOptions::ALLOWLIST, self.ctx(TEXT_FRAME))?,
        })
    }

    /// 1050〜1064 行: (元の verdict, 印字する JSON)。決まった形でなければ `None`。
    #[allow(clippy::type_complexity)]
    fn compose(&self, found: &PyDict) -> Result<Option<(Vec<u32>, Vec<u32>)>, PyException> {
        let raw_verdict = self.as_text(found.get_str("verdict").unwrap_or(&PyValue::None))?;
        let Some(verdict) = known_verdict(&raw_verdict) else {
            return Ok(None);
        };
        let items = match found.get_str("issues") {
            None | Some(PyValue::None) => &[],
            Some(PyValue::List(items)) => items.as_slice(),
            Some(_) => return Ok(None),
        };
        let mut norm = Vec::new();
        for item in items {
            let Some(item) = item.as_dict() else {
                return Ok(None);
            };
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
        let mut result = PyDict::new();
        result.insert_str("verdict", PyValue::from(verdict));
        result.insert_str("issues", PyValue::List(norm));
        let mut json = Vec::new();
        self.indented(&PyValue::Dict(result), 0, &mut json)?;
        Ok(Some((raw_verdict, json)))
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
const QUOTE: u32 = 0x22;
const SLASH: u32 = 0x5c;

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

/// 文字列の頭が、その ASCII の語か。続きを返す。
fn after<'a>(text: &'a [u32], word: &str) -> Option<&'a [u32]> {
    let (head, tail) = text.split_at_checked(word.len())?;
    is(head, word).then_some(tail)
}

/// 頭の `\` を飛ばした続きと、飛ばした数。
fn slashes(text: &[u32]) -> (&[u32], usize) {
    let count = text.iter().take_while(|c| **c == SLASH).count();
    (text.get(count..).unwrap_or_default(), count)
}

/// 頭が、どれかの語か。続きを返す。
fn any<'a>(text: &'a [u32], words: &[&str]) -> Option<&'a [u32]> {
    words.iter().find_map(|word| after(text, word))
}

/// `SPACE` の 1 回分。空白は JSON の 4 字だけ。
fn space(text: &[u32]) -> Option<&[u32]> {
    match text.split_first() {
        Some((c, rest)) if matches!(*c, 0x20 | 0x09 | 0x0a | 0x0d) => return Some(rest),
        _ => {}
    }
    const WORDS: [&str; 9] = [
        "n", "r", "t", "u0020", "u0009", "u000a", "u000A", "u000d", "u000D",
    ];
    let (rest, count) = slashes(text);
    (count > 0).then(|| any(rest, &WORDS)).flatten()
}

/// `NAMES` が、ここから当たるか。当たれば続きを返す。
fn name(text: &[u32]) -> Option<&[u32]> {
    let rest = any(text, &["\"", "\\u0022"])?;
    let rest = any(rest, &["verdict", "issues"])?;
    let mut rest = any(slashes(rest).0, &["\"", "u0022"])?;
    while let Some(next) = space(rest) {
        rest = next;
    }
    after(rest, ":").or_else(|| {
        let (rest, count) = slashes(rest);
        (count > 0)
            .then(|| any(rest, &["u003a", "u003A"]))
            .flatten()
    })
}

/// `len(NAMES.findall(text))`。
fn names(text: &[u32]) -> usize {
    let mut count = 0;
    let mut rest = text;
    while let Some((c, next)) = rest.split_first() {
        rest = next;
        if matches!(*c, QUOTE | SLASH)
            && let Some(end) = name(text.get(text.len() - next.len() - 1..).unwrap_or_default())
        {
            count += 1;
            rest = end;
        }
    }
    count
}

/// 名前の数と、`\u00XX` で逃がした英数字と `\` の数(`size`。987〜988 行)。
pub fn size(text: &[u32]) -> usize {
    let escaped = |at: &[u32]| {
        let digits = after(at, "\\u00").and_then(|rest| rest.get(..2))?;
        let digit = |c: &u32| char::from_u32(*c).and_then(|c| c.to_digit(16));
        let code = digit(digits.first()?)? * 16 + digit(digits.get(1)?)?;
        let code = u8::try_from(code).ok()?;
        (code.is_ascii_alphanumeric() || code == b'\\').then_some(())
    };
    let escapes = text
        .iter()
        .enumerate()
        .filter(|(at, c)| **c == SLASH && escaped(text.get(*at..).unwrap_or_default()).is_some());
    names(text) + escapes.count()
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
