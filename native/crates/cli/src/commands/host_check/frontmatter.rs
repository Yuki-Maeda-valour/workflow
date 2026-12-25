//! frontmatter(skill と command の先頭の設定の欄)の `allowed-tools` の読み取り(旧版の 422〜765 行。R4H-2・#548)。
//!
//! - 関数の名前・検査の順・理由の文は旧版と同じ。文字列は文字番号の列(`&[u32]`)で扱う。
//! - 旧版の `cross_check_yaml` は PyYAML があるときだけ照らし合わせる。ここでは、いつも照らし合わせる
//!   (2026-12-25 の決定)。照らし合わせを省く形は [`frontmatter_grants_for_comparison`] だけにあり、検査専用の入口からだけ呼ぶ。
//! - 拒否の理由は固定の文だけで、入力の規則・値・鍵を入れられない型([`Refusal`])にする。
use super::py::{MAX_STR_DIGITS, decode_replace};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pystr::{cps, is_space, strip};
use crate::commands::environment_guard::settings::split_rules;
use dev_workflow_core::loop_state::host::{GrantValue, HostDocument, Unreadable, host_frontmatter};
use dev_workflow_core::loop_state::legacy_recursion::LegacyRecursionContext;
use dev_workflow_core::loop_state::{CodepointString, LegacyIntLimit};

/// 文字番号の列。
type Cps = Vec<u32>;

const LF: u32 = 0x0a;
const CR: u32 = 0x0d;
const TAB: u32 = 0x09;
const SPACE: u32 = 0x20;
const BACKSLASH: u32 = 0x5c;

/// 鍵の字面(`-` と `_` を除いた形)。
const KEY_LETTERS: &str = "allowedtools";
/// 旧版の `GRANT_KEY`。
const GRANT_KEY: &str = "allowed-tools";
/// 旧版の `INDICATORS`。
const INDICATORS: &str = "\"'{[?&*!<%@`|>-:,#";
/// 旧版の `cross_check_yaml` が受ける範囲の文字数の上限。
const MAX_REGION: usize = 65536;

/// 旧版の `Unclear`(`Stop` の子)と `Stop`。理由の文は固定の文だけを持つ。
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Refusal {
    Unclear(&'static str),
    /// `kind=<kind>: <文>` の `Unclear`。`kind` は旧版の一覧にある語か `component`。
    UnclearKind(&'static str, &'static str),
    Stop(&'static str),
}

impl Refusal {
    /// 旧版の `str(exc)`。
    pub fn message(self) -> String {
        match self {
            Self::Unclear(text) | Self::Stop(text) => text.to_owned(),
            Self::UnclearKind(kind, text) => format!("kind={kind}: {text}"),
        }
    }

    /// 旧版の例外の型の名前。
    pub fn type_name(self) -> &'static str {
        match self {
            Self::Unclear(_) | Self::UnclearKind(..) => "Unclear",
            Self::Stop(_) => "Stop",
        }
    }
}

/// `main` が受ける `Stop`。`Unclear` は `Stop` の子で、`main` は `str(exc)` をそのまま出すので、型名は `Stop` で持つ。
impl From<Refusal> for PyException {
    fn from(refusal: Refusal) -> Self {
        Self::stop(&refusal.message())
    }
}

fn unclear<T>(text: &'static str) -> Result<T, Refusal> {
    Err(Refusal::Unclear(text))
}

fn is_blank(c: u32) -> bool {
    c == SPACE || c == TAB
}

/// `c in text`(`text` は ASCII の固定の文)。
fn one_of(c: u32, text: &str) -> bool {
    text.chars().any(|x| u32::from(x) == c)
}

fn trim_start(text: &[u32], drop: impl Fn(u32) -> bool) -> &[u32] {
    let start = text.iter().position(|&c| !drop(c)).unwrap_or(text.len());
    &text[start..]
}

fn trim_end(text: &[u32], drop: impl Fn(u32) -> bool) -> &[u32] {
    let end = text.iter().rposition(|&c| !drop(c)).map_or(0, |i| i + 1);
    &text[..end]
}

fn starts(text: &[u32], prefix: &str) -> bool {
    let mut rest = text.iter();
    prefix.chars().all(|c| rest.next() == Some(&u32::from(c)))
}

fn equals(text: &[u32], other: &str) -> bool {
    text.iter().copied().eq(other.chars().map(u32::from))
}

fn contains(text: &[u32], part: &str) -> bool {
    (0..text.len()).any(|i| starts(&text[i..], part))
}

/// `line.strip()` が空。
fn is_empty_line(line: &[u32]) -> bool {
    line.iter().all(|&c| is_space(c))
}

fn join(lines: &[&[u32]]) -> Cps {
    lines.join(&LF)
}

// ---------------------------------------------------------------- 鍵の字面(`KEY_GUARD`)

/// `KEY_GUARD` の `index` 番目の字に `c` が当たるか(Python 3.10 の `re.I`。`s` は U+017F にも当たる)。
pub fn key_letter(index: usize, c: u32) -> bool {
    let Some(&letter) = KEY_LETTERS.as_bytes().get(index) else {
        return false;
    };
    c == u32::from(letter)
        || c == u32::from(letter.to_ascii_uppercase())
        || (letter == b's' && c == 0x17f)
}

/// `KEY_GUARD` の前の文字の除外 `[A-Za-z]` に `c` が当たるか(`re.I` で大小文字を畳むので、ASCII の外の 4 文字も当たる)。
pub fn key_guard_letter(c: u32) -> bool {
    matches!(c, 0x41..=0x5a | 0x61..=0x7a | 0x130 | 0x131 | 0x17f | 0x212a)
}

/// `text` の `at` から始まる鍵の字面の終わり。
fn key_end(text: &[u32], at: usize) -> Option<usize> {
    if at > 0 && key_guard_letter(text[at - 1]) {
        return None;
    }
    let mut end = at;
    for index in 0..KEY_LETTERS.len() {
        if index > 0 {
            while text.get(end).is_some_and(|&c| c == 0x2d || c == 0x5f) {
                end += 1;
            }
        }
        if !text.get(end).is_some_and(|&c| key_letter(index, c)) {
            return None;
        }
        end += 1;
    }
    Some(end)
}

/// `len(KEY_GUARD.findall(text))`。
pub fn key_guard_count(text: &[u32]) -> usize {
    let (mut at, mut count) = (0, 0);
    while at < text.len() {
        if let Some(end) = key_end(text, at) {
            count += 1;
            at = end;
        } else {
            at += 1;
        }
    }
    count
}

/// `KEY_GUARD.search(text) is not None`。
pub fn has_key_text(text: &[u32]) -> bool {
    (0..text.len()).any(|at| key_end(text, at).is_some())
}

/// 旧版の `frontmatter_grants` の中の `suspicious`(鍵の字面かエスケープがある)。
fn suspicious(text: &[u32]) -> bool {
    has_key_text(text) || text.contains(&BACKSLASH)
}

// ---------------------------------------------------------------- 規則の切り方と値

/// `host_split(value)`。
pub fn host_split(value: &[u32]) -> Vec<Cps> {
    let (mut rules, mut current, mut inside) = (Vec::new(), Vec::new(), false);
    let mut flush = |current: &mut Cps| {
        let rule = strip(current);
        if !rule.is_empty() {
            rules.push(rule.to_vec());
        }
        current.clear();
    };
    for &ch in value {
        if ch == 0x28 {
            inside = true;
        } else if ch == 0x29 {
            inside = false;
        }
        if !inside && (ch == SPACE || ch == 0x2c) {
            flush(&mut current);
        } else {
            current.push(ch);
        }
    }
    flush(&mut current);
    rules
}

/// `split_both(value)`。
pub fn split_both(value: &[u32]) -> Result<Vec<Cps>, Refusal> {
    let rules = split_rules(value);
    if host_split(value) != rules {
        return unclear("allowed-tools の値の切り方が 2 通りある(入れ子の括弧など)");
    }
    Ok(rules)
}

/// `scalar(text)`。
pub fn scalar(text: &[u32]) -> Result<Cps, Refusal> {
    let (Some(&first), Some(&last)) = (text.first(), text.last()) else {
        return Ok(Vec::new());
    };
    if text
        .iter()
        .any(|&c| (is_space(c) && c != SPACE) || c < 0x20 || c == 0x7f)
    {
        return unclear("値に空白以外の空白文字か制御文字がある");
    }
    for (quote, reason) in [
        (0x22, "二重引用の値を解釈できない"),
        (0x27, "一重引用の値を解釈できない"),
    ] {
        if first == quote {
            if text.len() < 2
                || last != quote
                || text[1..text.len() - 1].contains(&quote)
                || (quote == 0x22 && text.contains(&BACKSLASH))
            {
                return unclear(reason);
            }
            return Ok(text[1..text.len() - 1].to_vec());
        }
    }
    if one_of(first, INDICATORS)
        || contains(text, ": ")
        || contains(text, " #")
        || contains(text, "\t#")
        || last == 0x3a
    {
        return unclear("値を解釈できない(YAML の記号・注釈・入れ子)");
    }
    Ok(text.to_vec())
}

/// `flow_items(text)`(呼び出し元は `[` で始まる文だけを渡す)。
pub fn flow_items(text: &[u32]) -> Result<Vec<Cps>, Refusal> {
    let count = |c: u32| text.iter().filter(|&&x| x == c).count();
    if text.last() != Some(&0x5d)
        || count(0x5b) != 1
        || count(0x5d) != 1
        || text.contains(&0x7b)
        || text.contains(&0x7d)
    {
        return unclear("フロー列を解釈できない");
    }
    // `text[1:-1]`。1 文字の `]` は、上の `[` の数の検査で止まっている。
    let inner = strip(&text[1..text.len() - 1]);
    if inner.is_empty() {
        return Ok(Vec::new());
    }
    let (mut items, mut current, mut quote): (Vec<Cps>, Cps, Option<u32>) =
        (Vec::new(), Vec::new(), None);
    for &ch in inner {
        if let Some(open) = quote {
            current.push(ch);
            if ch == open {
                quote = None;
            }
        } else if (ch == 0x22 || ch == 0x27) && is_empty_line(&current) {
            quote = Some(ch);
            current.push(ch);
        } else if ch == 0x2c {
            items.push(strip(&current).to_vec());
            current.clear();
        } else {
            current.push(ch);
        }
    }
    if quote.is_some() {
        return unclear("フロー列の引用が閉じていない");
    }
    items.push(strip(&current).to_vec());
    if items.iter().any(Vec::is_empty) {
        return unclear("フロー列に空の要素がある");
    }
    items.iter().map(|item| scalar(item)).collect()
}

/// `leading_blank(ch)`。
pub fn leading_blank(c: u32) -> bool {
    is_space(c) || c == 0xfeff || c == 0x200b
}

/// 列の要素は 1 つの規則だけ(ブロック列とフロー列で同じ検査)。
fn single_rules(items: &[Cps]) -> Result<Vec<Cps>, Refusal> {
    items
        .iter()
        .map(|item| {
            let parts = split_both(item)?;
            let rule = strip(item);
            if parts.len() != 1 || parts[0] != rule {
                return unclear("allowed-tools の列の要素が 1 つの規則でない");
            }
            Ok(rule.to_vec())
        })
        .collect()
}

// ---------------------------------------------------------------- frontmatter の範囲

/// `HOST_FRONTMATTER[0]`: `---[\s\ufeff]*\n(.*?)---`(`.` は改行を含む)。
pub(super) fn host_region_loose(text: &[u32]) -> Option<&[u32]> {
    if !starts(text, "---") {
        return None;
    }
    let run = text[3..]
        .iter()
        .position(|&c| !(is_space(c) || c == 0xfeff))
        .map_or(text.len(), |i| i + 3);
    // 空白の連なりの最後の改行から読む。前の改行へ戻っても、その間に `---` は無い。
    let start = text[3..run].iter().rposition(|&c| c == LF)? + 4;
    let end = (start..text.len()).find(|&i| starts(&text[i..], "---"))?;
    Some(&text[start..end])
}

/// `HOST_FRONTMATTER[1]`: `---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)`(`.` は改行を含む)。
pub(super) fn host_region_lines(text: &[u32]) -> Option<&[u32]> {
    /// `\r?\n` の長さ。
    fn line_break(text: &[u32]) -> Option<usize> {
        match text {
            [LF, ..] => Some(1),
            [CR, LF, ..] => Some(2),
            _ => None,
        }
    }
    if !starts(text, "---") {
        return None;
    }
    let after_blanks = |from: usize| text.len() - trim_start(&text[from..], is_blank).len();
    let opened = after_blanks(3);
    let start = opened + line_break(&text[opened..])?;
    let closes = |at: usize| {
        line_break(&text[at..]).is_some_and(|width| {
            let mark = at + width;
            starts(&text[mark..], "---") && {
                let rest = &text[after_blanks(mark + 3)..];
                rest.is_empty() || line_break(rest).is_some()
            }
        })
    };
    let end = (start..text.len()).find(|&at| closes(at))?;
    Some(&text[start..end])
}

/// `normalize_region(region)`(`None` は呼び出し元が除く)。
pub fn normalize_region(region: &[u32]) -> Cps {
    let lines: Vec<&[u32]> = region
        .split(|&c| c == LF)
        .map(|line| trim_end(line, |c| c == CR))
        .collect();
    trim_end(trim_start(&join(&lines), |c| c == LF), |c| c == LF).to_vec()
}

/// 開きか閉じの行か(`line.rstrip('\r').rstrip(' \t') == '---'`)。
fn is_fence(line: &[u32]) -> bool {
    equals(trim_end(trim_end(line, |c| c == CR), is_blank), "---")
}

/// `frontmatter_region(text)`。
pub fn frontmatter_region(text: &[u32]) -> Option<Cps> {
    let lines: Vec<&[u32]> = text.split(|&c| c == LF).collect();
    if !is_fence(lines[0]) {
        return None;
    }
    let end = (1..lines.len()).find(|&i| is_fence(lines[i]))?;
    Some(join(&lines[1..end]))
}

// ---------------------------------------------------------------- 入口

/// 照らし合わせをするか。省く側は、PyYAML の無い旧版との比較だけに使う。
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum CrossCheck {
    Always,
    Skip,
}

/// `frontmatter_grants(raw)`。`depth` は旧版の `cross_check_yaml` のフレームの深さ(`.md` は 5。plugin のマニフェストの
/// `content` は、`grants` の `try` の中からは 6、`checked_component_security` からは 7)。
pub fn frontmatter_grants(raw: &[u8], depth: usize) -> Result<Option<Vec<Cps>>, Refusal> {
    grants(raw, depth, CrossCheck::Always)
}

/// 比較だけに使う入口(検査専用の `r4h_contract` のほかから呼ばない。`test_r4h2.py` が確かめる)。
pub fn frontmatter_grants_for_comparison(
    raw: &[u8],
    depth: usize,
    cross_check: CrossCheck,
) -> Result<Option<Vec<Cps>>, Refusal> {
    grants(raw, depth, cross_check)
}

fn grants(raw: &[u8], depth: usize, cross_check: CrossCheck) -> Result<Option<Vec<Cps>>, Refusal> {
    let decoded = decode_replace(raw);
    let text = decoded.strip_prefix(&[0xfeff]).unwrap_or(&decoded);
    let core = trim_start(text, leading_blank);
    if !starts(core, "---") {
        return Ok(None);
    }
    let ours = frontmatter_region(core);
    let mut regions: Vec<&[u32]> = ours.as_deref().into_iter().collect();
    for candidate in [text, core] {
        regions.extend(host_region_loose(candidate));
        regions.extend(host_region_lines(candidate));
    }
    let any_suspicious = regions.iter().any(|region| suspicious(region));
    if any_suspicious {
        let mut normalized = regions.iter().map(|region| normalize_region(region));
        let first = normalized.next();
        if normalized.any(|region| Some(region) != first) {
            return unclear(
                "frontmatter の範囲の読み方が 2 通り以上あり、allowed-tools かエスケープがある",
            );
        }
    }
    if ours.is_none() && (has_key_text(text) || any_suspicious) {
        return unclear(
            "frontmatter の始まりか終わりを行の形で読めないのに、allowed-tools の字面かエスケープがある",
        );
    }
    let found = parse_frontmatter_lines(core)?;
    if let Some(ours) = &ours
        && suspicious(ours)
        && cross_check == CrossCheck::Always
    {
        cross_check_yaml(ours, found.as_deref(), depth)?;
    }
    Ok(found)
}

// ---------------------------------------------------------------- YAML との照らし合わせ

/// `repair_like_host(region)`。
pub fn repair_like_host(region: &[u32]) -> Cps {
    let repaired: Vec<Cps> = region.split(|&c| c == LF).map(repair_line).collect();
    repaired.join(&LF)
}

fn repair_line(line: &[u32]) -> Cps {
    let rest = trim_start(line, |c| c == TAB);
    let mut out = vec![SPACE; (line.len() - rest.len()) * 2];
    out.extend_from_slice(rest);
    // `^([A-Za-z0-9_-]+):[ \t]+(.*)$`
    let key = out
        .iter()
        .position(|&c| {
            !(matches!(c, 0x30..=0x39 | 0x41..=0x5a | 0x61..=0x7a) || c == 0x5f || c == 0x2d)
        })
        .unwrap_or(out.len());
    if key == 0 || out.get(key) != Some(&0x3a) {
        return out;
    }
    let after = &out[key + 1..];
    let value = trim_start(after, is_blank);
    if value.len() == after.len() || value.first().is_none_or(|&c| one_of(c, "'\"[{|>&*!")) {
        return out;
    }
    let mut quoted = out[..key].to_vec();
    quoted.extend(cps(": '"));
    for &c in value {
        quoted.push(c);
        if c == 0x27 {
            quoted.push(c);
        }
    }
    quoted.push(0x27);
    quoted
}

/// `yaml.safe_load(region)`。`depth` は `cross_check_yaml` のフレームの深さ。
fn load(region: &[u32], depth: usize) -> Result<HostDocument, Unreadable> {
    // 範囲は UTF-8 から読んだ文なので、単独のサロゲートは無い。
    let text: String = region
        .iter()
        .map(|&c| char::from_u32(c).ok_or(Unreadable))
        .collect::<Result<_, _>>()?;
    let limit = i64::try_from(MAX_STR_DIGITS)
        .ok()
        .and_then(|value| LegacyIntLimit::from_python_value(value).ok())
        .ok_or(Unreadable)?;
    let recursion = LegacyRecursionContext {
        entry_depth: depth,
        ..LegacyRecursionContext::cpython310_pyyaml603()
    };
    host_frontmatter(&text, limit, recursion)
}

/// `cross_check_yaml(region, found)`(PyYAML のある環境の動き)。
pub fn cross_check_yaml(
    region: &[u32],
    found: Option<&[Cps]>,
    depth: usize,
) -> Result<(), Refusal> {
    if region.len() > MAX_REGION || (region.contains(&0x26) && region.contains(&0x2a)) {
        return unclear("allowed-tools を持つ frontmatter が大きすぎるか、アンカーと別名を使う");
    }
    let document = match load(region, depth) {
        Ok(document) => document,
        Err(Unreadable) if has_key_text(region) => {
            return unclear("allowed-tools のある frontmatter を YAML として読めない");
        }
        Err(Unreadable) => load(&repair_like_host(region), depth).map_err(|Unreadable| {
            Refusal::Unclear("エスケープのある frontmatter を YAML として読めない")
        })?,
    };
    let codepoints = |text: &CodepointString| text.as_codepoints().to_vec();
    let rules = match document {
        HostDocument::Empty => None,
        HostDocument::NotMapping => {
            return unclear("YAML として読むと frontmatter が対応表でない");
        }
        HostDocument::Mapping {
            foreign_key: true, ..
        } => {
            return unclear("YAML として読むと allowed-tools の鍵が違う形で現れる");
        }
        HostDocument::Mapping { grant: None, .. } => None,
        HostDocument::Mapping {
            grant: Some(value), ..
        } => Some(match value {
            GrantValue::Null => Vec::new(),
            GrantValue::Text(text) => host_split(text.as_codepoints()),
            GrantValue::List(items) => items
                .iter()
                .map(|item| strip(&codepoints(item)).to_vec())
                .collect(),
            GrantValue::Other => {
                return unclear("YAML として読むと allowed-tools の値が文字列か文字列の列でない");
            }
        }),
    };
    if rules.as_deref() != found {
        return unclear("YAML として読んだ allowed-tools と食い違う");
    }
    Ok(())
}

// ---------------------------------------------------------------- 行の形の読み方

/// `parse_frontmatter_lines(text)`。
pub fn parse_frontmatter_lines(text: &[u32]) -> Result<Option<Vec<Cps>>, Refusal> {
    let lines: Vec<&[u32]> = text
        .split(|&c| c == LF)
        .map(|line| line.strip_suffix(&[CR]).unwrap_or(line))
        .collect();
    let closes = |line: &[u32]| equals(trim_end(line, is_blank), "---");
    let Some(start) = lines
        .iter()
        .position(|line| !line.iter().all(|&c| is_blank(c)))
    else {
        return Ok(None);
    };
    if !closes(lines[start]) {
        if starts(lines[start], "---") && has_key_text(text) {
            return unclear("frontmatter の始まりの行を解釈できない");
        }
        return Ok(None);
    }
    let Some(end) = (start + 1..lines.len()).find(|&i| closes(lines[i])) else {
        if has_key_text(&join(&lines[start + 1..])) {
            return unclear("frontmatter が閉じていない");
        }
        return Ok(None);
    };
    if end == start + 1 {
        let later = (start + 2..lines.len())
            .find(|&i| closes(lines[i]))
            .unwrap_or(lines.len());
        if has_key_text(&join(&lines[start + 2..later])) {
            return unclear("空の frontmatter の後ろに allowed-tools がある(読み方が 2 通りある)");
        }
        return Ok(None);
    }
    let block = &lines[start + 1..end];
    let joined = join(block);
    let key_text = has_key_text(&joined);
    let suspicious = key_text || joined.contains(&BACKSLASH);
    if suspicious
        && joined
            .iter()
            .any(|c| matches!(c, 0x0d | 0x85 | 0x2028 | 0x2029 | 0x09 | 0x0b | 0x0c))
    {
        return unclear(
            "allowed-tools かエスケープのある frontmatter に、改行の読み方が分かれうる文字かタブがある",
        );
    }
    if key_text
        && block
            .iter()
            .any(|line| starts(trim_start(line, |c| c == SPACE), "#"))
    {
        return unclear("allowed-tools を持つ frontmatter に注釈の行がある");
    }
    let first = block
        .iter()
        .find(|line| !is_empty_line(line) && !starts(trim_start(line, is_blank), "#"));
    if first.is_some_and(|line| is_blank(line[0])) {
        if suspicious {
            return unclear("frontmatter の最上位が字下げされている");
        }
        return Ok(None);
    }
    let mut found: Option<Vec<Cps>> = None;
    let mut i = 0;
    while i < block.len() {
        let line = block[i];
        i += 1;
        if is_empty_line(line) || starts(trim_start(line, |c| c == SPACE), "#") {
            continue;
        }
        if is_blank(line[0]) {
            continue; // ほかの鍵の入れ子(allowed-tools の値の行は下で読む)
        }
        if one_of(line[0], INDICATORS) {
            if suspicious {
                return unclear(
                    "frontmatter の行を解釈できない(引用の鍵・フロー・アンカー・タグ・マージ・指示)",
                );
            }
            continue;
        }
        let colon = line.iter().position(|&c| c == 0x3a);
        let Some((key, rest)) = colon
            .map(|at| (&line[..at], &line[at + 1..]))
            .filter(|(_, rest)| rest.first().is_none_or(|&c| is_blank(c)))
        else {
            if has_key_text(line) {
                return unclear("allowed-tools に似た行を解釈できない");
            }
            continue;
        };
        let key = trim_end(key, |c| c == SPACE);
        if !has_key_text(key) {
            continue;
        }
        if !equals(key, GRANT_KEY) {
            return unclear("allowed-tools に似た鍵がある");
        }
        if found.is_some() {
            return unclear("allowed-tools の鍵が重複している");
        }
        let rest = trim_end(trim_start(rest, is_blank), is_blank);
        let Some(&head) = rest.first() else {
            found = Some(block_items(block, &mut i)?);
            continue;
        };
        if rest.contains(&TAB) && head != 0x22 && head != 0x27 {
            return unclear("値にタブがある");
        }
        found = Some(match head {
            0x5b => single_rules(&flow_items(rest)?)?,
            0x7c | 0x3e => {
                return unclear("allowed-tools のブロックスカラーは解釈しない");
            }
            _ => split_both(&scalar(rest)?)?,
        });
        while i < block.len()
            && (is_empty_line(block[i]) || block[i].first().is_some_and(|&c| is_blank(c)))
        {
            if !is_empty_line(block[i]) && !starts(trim_start(block[i], is_blank), "#") {
                return unclear("allowed-tools の値が複数行にまたがる");
            }
            i += 1;
        }
    }
    if key_guard_count(&joined) != usize::from(found.is_some()) {
        return unclear("allowed-tools の字面が最上位の鍵のほかにもある");
    }
    Ok(found)
}

/// `allowed-tools:` の値の行(ブロック列)。`i` は読んだ所まで進める。
fn block_items(block: &[&[u32]], i: &mut usize) -> Result<Vec<Cps>, Refusal> {
    let (mut items, mut indent): (Vec<Cps>, Option<&[u32]>) = (Vec::new(), None);
    while let Some(&next) = block.get(*i) {
        if is_empty_line(next) {
            *i += 1;
            continue;
        }
        let is_item = |line: &[u32]| starts(line, "- ") || equals(line, "-");
        if !is_blank(next[0]) && !is_item(next) {
            break;
        }
        let lead = &next[..next.len() - trim_start(next, is_blank).len()];
        if lead.contains(&TAB) {
            return unclear("字下げにタブがある");
        }
        let body = trim_start(next, |c| c == SPACE);
        if starts(body, "#") {
            *i += 1;
            continue;
        }
        if !is_item(body) {
            return unclear("allowed-tools のブロック列を解釈できない");
        }
        if *indent.get_or_insert(lead) != lead {
            return unclear("allowed-tools のブロック列の字下げが揃っていない");
        }
        let value = if body.len() == 1 {
            Vec::new()
        } else {
            let text = trim_start(&body[2..], |c| c == SPACE);
            scalar(trim_end(text, |c| c == SPACE))?
        };
        if value.is_empty() {
            return unclear("allowed-tools のブロック列に空の要素がある");
        }
        items.push(value);
        *i += 1;
    }
    single_rules(&items)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::commands::environment_guard::pystr::to_string;

    fn read(text: &str) -> Result<Option<Vec<String>>, &'static str> {
        match frontmatter_grants(text.as_bytes(), 5) {
            Ok(rules) => Ok(rules.map(|rules| rules.iter().map(|rule| to_string(rule)).collect())),
            Err(Refusal::Unclear(reason)) => Err(reason),
            Err(other) => panic!("{other:?}"),
        }
    }
    fn rules(items: &[&str]) -> Result<Option<Vec<String>>, &'static str> {
        Ok(Some(items.iter().map(|&s| s.to_owned()).collect()))
    }

    // 期待は旧版(PyYAML あり)の結果。
    #[test]
    fn allowed_tools_are_read_in_every_plain_form() {
        for (text, expected) in [
            ("# title\n\nallowed-tools: Bash\n", Ok(None)),
            ("---\nname: x\ndisallowed-tools: Edit\n---\n", Ok(None)),
            (
                "---\nallowed-tools: Read, Bash(git status:*)\n---\n",
                rules(&["Read", "Bash(git status:*)"]),
            ),
            (
                "---\nallowed-tools: [Read, \"Bash(git add *)\"]\n---\n",
                rules(&["Read", "Bash(git add *)"]),
            ),
            (
                "---\r\nallowed-tools:\r\n- Read\r\n- 'Grep'\r\nname: x\r\n---\r\n",
                rules(&["Read", "Grep"]),
            ),
            ("---\nallowed-tools:\n---\n", rules(&[])),
            (
                "\u{feff}\u{feff}\n---\nallowed-tools : Read\n---\n",
                rules(&["Read"]),
            ),
            // 親の鍵と同じ字下げのブロックスカラー(YAML の部品の修正が要る形)。
            (
                "---\nmeta:\n  b:\n  |\n    foo\nallowed-tools: Read\n---\n",
                rules(&["Read"]),
            ),
        ] {
            assert_eq!(read(text), expected, "{text:?}");
        }
    }

    #[test]
    fn refusals_keep_the_order_and_the_text() {
        for (text, reason) in [
            (
                "---\nallowed-tools: Read\n---\r\r\nx\n---\n",
                "frontmatter の範囲の読み方が 2 通り以上あり、allowed-tools かエスケープがある",
            ),
            (
                "----\nallowed-tools: Read\n---\n",
                "frontmatter の始まりか終わりを行の形で読めないのに、allowed-tools の字面かエスケープがある",
            ),
            (
                "---\nx: a\tb\nq: a\\b\n---\n",
                "allowed-tools かエスケープのある frontmatter に、改行の読み方が分かれうる文字かタブがある",
            ),
            (
                "---\n# c\nallowed-tools: Read\n---\n",
                "allowed-tools を持つ frontmatter に注釈の行がある",
            ),
            (
                "---\nallowed_tools: Read\nallowed-tools: Read\n---\n",
                "allowed-tools に似た鍵がある",
            ),
            (
                "---\nallowed-tools: Grep((x) y)\n---\n",
                "allowed-tools の値の切り方が 2 通りある(入れ子の括弧など)",
            ),
            (
                "---\nallowed-tools: Read\nx: a: b\n---\n",
                "allowed-tools のある frontmatter を YAML として読めない",
            ),
            (
                "---\nq: [\\\n---\n",
                "エスケープのある frontmatter を YAML として読めない",
            ),
            (
                "---\nallowed-tools: 1\n---\n",
                "YAML として読むと allowed-tools の値が文字列か文字列の列でない",
            ),
            (
                "---\nq: a\\b\n1: x\n---\n",
                "YAML として読むと allowed-tools の鍵が違う形で現れる",
            ),
            (
                "---\na\\b\n---\n",
                "YAML として読むと frontmatter が対応表でない",
            ),
            (
                "---\nx: &a b\nallowed-tools: Read\ny: *a\n---\n",
                "allowed-tools を持つ frontmatter が大きすぎるか、アンカーと別名を使う",
            ),
        ] {
            assert_eq!(read(text), Err(reason), "{text:?}");
        }
    }

    #[test]
    fn the_region_limit_counts_codepoints() {
        let at = |size: usize| {
            let line = "allowed-tools: Read";
            let fill = "あ".repeat(size - line.len() - "d: \n".len());
            read(&format!("---\nd: {fill}\n{line}\n---\n"))
        };
        assert_eq!(at(MAX_REGION), rules(&["Read"]));
        assert_eq!(
            at(MAX_REGION + 1),
            Err("allowed-tools を持つ frontmatter が大きすぎるか、アンカーと別名を使う")
        );
    }

    #[test]
    fn a_repaired_document_is_read_again() {
        assert_eq!(read("---\nq: a\\n b: it's\nz: 1\n---\n"), Ok(None));
        assert_eq!(
            to_string(&repair_like_host(&cps(
                "\t\ta: b\nq:  it's: x \nz: [a\nk:v"
            ))),
            "    a: b\nq: 'it''s: x '\nz: [a\nk:v"
        );
    }

    #[test]
    fn key_text_follows_the_case_folding_of_python() {
        for (text, count) in [
            ("ALLOWED_-tool\u{17f}", 1),
            ("xallowed-tools", 0),
            (
                "\u{130}allowedtools \u{131}allowedtools \u{17f}allowedtools \u{212a}allowedtools",
                0,
            ),
            ("\u{e9}allowedtools 1allowedtools", 2),
            ("allowedtoolsallowedtools", 1),
            ("allowed -tools", 0),
        ] {
            assert_eq!(key_guard_count(&cps(text)), count, "{text}");
            assert_eq!(has_key_text(&cps(text)), count > 0, "{text}");
        }
    }

    #[test]
    fn refusals_become_the_stop_of_main() {
        let kinds = Refusal::UnclearKind("cli", "x");
        assert_eq!(
            (kinds.type_name(), kinds.message()),
            ("Unclear", "kind=cli: x".to_owned())
        );
        assert_eq!(Refusal::Stop("x").type_name(), "Stop");
        let error = PyException::from(kinds);
        assert!(error.is_stop());
        assert_eq!(error.detail(), "kind=cli: x");
    }
}
