//! 引数の解析と検査(R4D-4)。旧版 `diagnostic-git.py` の `parser_input`(:40-99)と同じ順で処理する。
//!
//! 旧版が使う標準の `argparse`(CPython 3.10.11)の、値の分類・消費の順・副命令・`--` の扱いを写す。略した名前は許さない。
//! 引数の誤りの理由は、どれも `arguments`(2)である。引数の値を、失敗の文に入れない。
//!
//! 引数は bytes で受け、UTF-8 と surrogateescape で文字の番号の列にする。
use super::budget::Failure;
use super::json::{Int, MAX_STR_DIGITS, Value};
use super::private::GitArg;
use super::reader::ReaderError;
use super::state::{Error, is_lower_hex};
use dev_workflow_core::loop_state::CodepointString;
use std::collections::{HashMap, HashSet};

const ARGUMENTS: Failure = Failure::new("arguments", 2);
const DUPLICATE: Failure = Failure::new("duplicate-argument", 2);
const HASH: Failure = Failure::new("hash", 2);
const CONTEXT_ID: Failure = Failure::new("context-id", 2);
const PATH: Failure = Failure::new("path", 2);

/// この単位の失敗。値(パス・指定の字面・ファイルの中身)は持たない。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Stop {
    /// 旧版の `Failure`・`ValueError`・`UnicodeError`・`OSError`。
    Error(Error),
    /// 旧版の `TypeError`・`AttributeError`・`RecursionError`(入口では `internal`)。
    Internal,
}

impl From<Error> for Stop {
    fn from(error: Error) -> Self {
        Stop::Error(error)
    }
}

impl From<Failure> for Stop {
    fn from(failure: Failure) -> Self {
        Stop::Error(Error::Failure(failure))
    }
}

impl From<ReaderError> for Stop {
    fn from(error: ReaderError) -> Self {
        Stop::Error(Error::from(error))
    }
}

/// 値を 1 つ取る引数の値。
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Word {
    Text(CodepointString),
    /// `--名前=--` の値。`argparse` は `--` を取り除くので、文字列でなく空の並びになる。
    Empty,
}

impl Word {
    /// Python の真偽(空の文字列と空の並びは偽)。
    pub fn is_true(&self) -> bool {
        matches!(self, Word::Text(text) if !text.as_codepoints().is_empty())
    }

    fn is(&self, expected: &str) -> bool {
        matches!(self, Word::Text(text) if is_text(text, expected))
    }
}

/// 1 段目の副命令。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Mode {
    Plan,
    ExtendPlan,
    Run,
}

/// `extend-plan` の中の操作と、その引数。
#[derive(Clone, Debug, PartialEq)]
pub struct Operation {
    pub name: &'static str,
    pub path: Vec<Word>,
    pub under: Vec<Word>,
    /// `--path`・`--under` のほかの値(既定の値も入る)。空の並びは `Value::List`。
    pub values: Vec<(&'static str, Value)>,
}

/// 検査を通った引数。
#[derive(Clone, Debug, PartialEq)]
pub struct Args {
    pub mode: Mode,
    pub cwd: Vec<u8>,
    pub state: Vec<u8>,
    pub manifest_sha256: String,
    pub snapshot_sha256: String,
    /// 0 以上。
    pub context_id: Int,
    pub plan: Option<Vec<u8>>,
    pub plan_sha256: Option<String>,
    pub out: Option<Vec<u8>>,
    pub base_ref: Option<Word>,
    pub start_ref: Option<Word>,
    pub start_kind: Option<Word>,
    pub branch_ref: Option<Word>,
    pub exclude_root: Option<Word>,
    pub context_start: bool,
    /// 引き継ぐ計画のパスと、確認用の値。
    pub carry_plan: Option<(Vec<u8>, String)>,
    pub profile_ref: Vec<Word>,
    pub exclude_glob: Vec<CodepointString>,
    pub exclude: Vec<CodepointString>,
    pub operation: Option<Operation>,
}

// ---------------------------------------------------------------- 文字

pub(super) fn text_of(points: Vec<u32>) -> CodepointString {
    // 値は、文字の番号の列の一部か、1 文字ずつ読んだ番号なので、範囲を外れない。
    CodepointString::try_from_codepoints(points).unwrap_or_else(|_| CodepointString::from(""))
}

pub(super) fn is_text(value: &CodepointString, expected: &str) -> bool {
    value
        .as_codepoints()
        .iter()
        .copied()
        .eq(expected.chars().map(u32::from))
}

/// 引数の bytes を、UTF-8 と surrogateescape で文字の番号の列にする。
fn decode(raw: &[u8]) -> CodepointString {
    let mut points = Vec::with_capacity(raw.len());
    for chunk in raw.utf8_chunks() {
        points.extend(chunk.valid().chars().map(u32::from));
        points.extend(chunk.invalid().iter().map(|&byte| 0xdc00 + u32::from(byte)));
    }
    text_of(points)
}

/// `os.fsencode(value)`。
pub(super) fn fs_encode(value: &CodepointString) -> Result<Vec<u8>, Error> {
    GitArg::Text(value.clone()).to_bytes()
}

/// `hex64(value)`(小文字の 16 進でちょうど 64 桁)なら、その文字列。
fn hex64(value: &Word) -> Option<String> {
    let Word::Text(text) = value else { return None };
    hex_text(text, 64)
}

/// 小文字の 16 進で、ちょうど `width` 桁なら、その文字列。
pub(super) fn hex_text(text: &CodepointString, width: usize) -> Option<String> {
    let points = text.as_codepoints();
    if points.len() != width {
        return None;
    }
    let raw: Vec<u8> = points
        .iter()
        .map(|&point| u8::try_from(point).unwrap_or(0))
        .collect();
    is_lower_hex(&raw, width).then(|| raw.into_iter().map(char::from).collect())
}

/// 10 進の数字の 0 の番号(Unicode 13.0 の `Nd`。どれも 10 個続く)。
const DECIMAL_ZEROS: [u32; 65] = [
    0x30, 0x660, 0x6f0, 0x7c0, 0x966, 0x9e6, 0xa66, 0xae6, 0xb66, 0xbe6, 0xc66, 0xce6, 0xd66,
    0xde6, 0xe50, 0xed0, 0xf20, 0x1040, 0x1090, 0x17e0, 0x1810, 0x1946, 0x19d0, 0x1a80, 0x1a90,
    0x1b50, 0x1bb0, 0x1c40, 0x1c50, 0xa620, 0xa8d0, 0xa900, 0xa9d0, 0xa9f0, 0xaa50, 0xabf0, 0xff10,
    0x104a0, 0x10d30, 0x11066, 0x110f0, 0x11136, 0x111d0, 0x112f0, 0x11450, 0x114d0, 0x11650,
    0x116c0, 0x11730, 0x118e0, 0x11950, 0x11c50, 0x11d50, 0x11da0, 0x16a60, 0x16b50, 0x1d7ce,
    0x1d7d8, 0x1d7e2, 0x1d7ec, 0x1d7f6, 0x1e140, 0x1e2f0, 0x1e950, 0x1fbf0,
];

fn decimal(point: u32) -> Option<u8> {
    let at = DECIMAL_ZEROS.partition_point(|&zero| zero <= point);
    let value = point - DECIMAL_ZEROS[at.checked_sub(1)?];
    (value < 10).then_some(value as u8)
}

/// `int()` が前後から取り除く空白。ASCII は C の `isspace` の 6 つだけで、0x1c〜0x1f は入らない。
fn is_space(point: u32) -> bool {
    matches!(
        point,
        0x09..=0x0d
            | 0x20
            | 0x85
            | 0xa0
            | 0x1680
            | 0x2000..=0x200a
            | 0x2028
            | 0x2029
            | 0x202f
            | 0x205f
            | 0x3000
    )
}

/// Python の `int(text)`。前後の空白・符号・数字の間の 1 つの下線・Unicode の 10 進の数字を許す。
/// 数字が 4300 桁(先頭の 0 も数える)を超えれば失敗。
fn parse_int(text: &CodepointString) -> Option<Int> {
    let points = text.as_codepoints();
    let start = points.iter().position(|&point| !is_space(point))?;
    let end = points.iter().rposition(|&point| !is_space(point))? + 1;
    let (negative, body) = match points[start] {
        0x2b => (false, &points[start + 1..end]),
        0x2d => (true, &points[start + 1..end]),
        _ => (false, &points[start..end]),
    };
    let mut digits = String::new();
    for part in body.split(|&point| point == u32::from('_')) {
        if part.is_empty() {
            return None;
        }
        for &point in part {
            digits.push(char::from(b'0' + decimal(point)?));
        }
    }
    if digits.len() > MAX_STR_DIGITS {
        return None;
    }
    let digits = digits.trim_start_matches('0');
    match (digits, negative) {
        ("", _) => Int::parse("0"),
        (_, true) => Int::parse(&format!("-{digits}")),
        (_, false) => Int::parse(digits),
    }
}

// ---------------------------------------------------------------- argparse

/// 引数の動作。
#[derive(Clone, Copy, Debug)]
enum Kind {
    /// 値を 1 つ取り、1 回だけ書ける。選択肢が空なら、どの値でもよい。
    Text(&'static [&'static str]),
    /// `int()` で読む値を 1 つ取り、1 回だけ書ける。
    Number,
    /// 値を 1 つ取り、何回でも書ける。
    Append,
    /// 値を取らず、1 回だけ書ける。
    Flag,
    /// 値を 2 つ取り、1 回だけ書ける。
    Pair,
}

#[derive(Clone, Copy, Debug)]
struct Action {
    /// `--` を除いた名前。
    name: &'static str,
    kind: Kind,
    required: bool,
}

/// 読んだ値。
#[derive(Clone, Debug)]
enum Held {
    Word(Word),
    Number(Option<Int>),
    Words(Vec<Word>),
    Flag,
    Pair(CodepointString, CodepointString),
}

type Namespace = HashMap<&'static str, Held>;

/// 1 つの引数の分類(`_parse_optional`)。
enum Token {
    /// 最初の `--`。
    Dashes,
    /// 値か副命令。
    Plain,
    /// 名前。知らない名前なら `None`。2 つ目は `=` でつないだ値。
    Option(Option<Action>, Option<CodepointString>),
}

const fn text(name: &'static str, required: bool) -> Action {
    Action {
        name,
        kind: Kind::Text(&[]),
        required,
    }
}

const fn option(name: &'static str, kind: Kind) -> Action {
    Action {
        name,
        kind,
        required: false,
    }
}

const NUMBER_ID: Action = Action {
    name: "context-id",
    kind: Kind::Number,
    required: true,
};

const PLAN_ACTIONS: &[Action] = &[
    text("cwd", true),
    text("state", true),
    text("manifest-sha256", true),
    text("snapshot-sha256", true),
    NUMBER_ID,
    text("out", true),
    text("base-ref", false),
    text("start-ref", false),
    text("start-kind", false),
    text("branch-ref", false),
    text("exclude-root", false),
    option("context-start", Kind::Flag),
    option("carry-plan", Kind::Pair),
    option("profile-ref", Kind::Append),
    option("exclude-glob", Kind::Append),
    option("exclude", Kind::Append),
];

const EXTEND_ACTIONS: &[Action] = &[
    text("cwd", true),
    text("state", true),
    text("manifest-sha256", true),
    text("snapshot-sha256", true),
    NUMBER_ID,
    text("plan", true),
    text("plan-sha256", true),
    text("out", true),
];

const RUN_ACTIONS: &[Action] = &[
    text("cwd", true),
    text("state", true),
    text("manifest-sha256", true),
    text("snapshot-sha256", true),
    NUMBER_ID,
    text("plan", true),
    text("plan-sha256", true),
];

/// 既定の値。
#[derive(Clone, Copy)]
enum Default {
    Text(&'static str),
    Number(i64),
}

type OptionRow = (&'static str, Kind, Default);

/// 操作の名前・`--path` と `--under` を取るか・ほかの引数。
const OPERATIONS: &[(&str, bool, &[OptionRow])] = &[
    (
        "status",
        true,
        &[(
            "untracked",
            Kind::Text(&["no", "names"]),
            Default::Text("names"),
        )],
    ),
    (
        "files",
        true,
        &[(
            "kind",
            Kind::Text(&["tracked", "untracked", "all"]),
            Default::Text("tracked"),
        )],
    ),
    (
        "diff",
        true,
        &[
            ("left", Kind::Text(&[]), Default::Text("index")),
            ("right", Kind::Text(&[]), Default::Text("worktree")),
            (
                "format",
                Kind::Text(&["records", "patch"]),
                Default::Text("records"),
            ),
            ("context", Kind::Number, Default::Number(3)),
        ],
    ),
    (
        "show",
        true,
        &[
            ("rev", Kind::Text(&[]), Default::Text("HEAD")),
            (
                "format",
                Kind::Text(&["records", "patch", "blob"]),
                Default::Text("patch"),
            ),
        ],
    ),
    (
        "log",
        true,
        &[
            ("to", Kind::Text(&[]), Default::Text("HEAD")),
            ("limit", Kind::Number, Default::Number(20)),
            (
                "format",
                Kind::Text(&["oneline", "fuller"]),
                Default::Text("oneline"),
            ),
        ],
    ),
    ("refs", false, &[]),
    (
        "stashes",
        false,
        &[("limit", Kind::Number, Default::Number(20))],
    ),
];

/// `^-\d+$|^-\d*\.\d+$`(`$` は、末尾の改行の前にも一致する)。
fn looks_negative(points: &[u32]) -> bool {
    let Some((&0x2d, body)) = points.split_first() else {
        return false;
    };
    let body = body.strip_suffix(&[0x0a]).unwrap_or(body);
    let digits = |part: &[u32]| part.iter().all(|&point| decimal(point).is_some());
    match body.iter().position(|&point| point == u32::from('.')) {
        None => !body.is_empty() && digits(body),
        Some(at) => at + 1 < body.len() && digits(&body[..at]) && digits(&body[at + 1..]),
    }
}

fn find(actions: &[Action], points: &[u32]) -> Option<Action> {
    let name = points.strip_prefix(&[0x2d, 0x2d])?;
    actions
        .iter()
        .find(|action| name.iter().copied().eq(action.name.bytes().map(u32::from)))
        .copied()
}

/// `_parse_optional` の順の分類。
fn classify(actions: &[Action], word: &CodepointString) -> Token {
    let points = word.as_codepoints();
    if points.first() != Some(&0x2d) {
        return Token::Plain;
    }
    if let Some(action) = find(actions, points) {
        return Token::Option(Some(action), None);
    }
    if points.len() == 1 {
        return Token::Plain;
    }
    if let Some(at) = points.iter().position(|&point| point == u32::from('='))
        && let Some(action) = find(actions, &points[..at])
    {
        return Token::Option(Some(action), Some(text_of(points[at + 1..].to_vec())));
    }
    if looks_negative(points) || points.contains(&0x20) {
        return Token::Plain;
    }
    Token::Option(None, None)
}

/// 値の変換と選択肢の検査の後に、重なりを確かめて持つ(`take_action`)。
fn take(
    held: &mut Namespace,
    action: Action,
    mut values: Vec<CodepointString>,
) -> Result<(), Stop> {
    let word = |values: Vec<CodepointString>| {
        let first = values.into_iter().next();
        first
            .filter(|value| !is_text(value, "--"))
            .map_or(Word::Empty, Word::Text)
    };
    let value = match action.kind {
        Kind::Text(choices) => {
            let value = word(values);
            if let Word::Text(text) = &value
                && !choices.is_empty()
                && !choices.iter().any(|choice| is_text(text, choice))
            {
                return Err(ARGUMENTS.into());
            }
            Held::Word(value)
        }
        Kind::Number => Held::Number(match word(values) {
            Word::Text(text) => Some(parse_int(&text).ok_or(ARGUMENTS)?),
            Word::Empty => None,
        }),
        Kind::Append => {
            let value = word(values);
            match held.get_mut(action.name) {
                Some(Held::Words(words)) => words.push(value),
                _ => {
                    held.insert(action.name, Held::Words(vec![value]));
                }
            }
            return Ok(());
        }
        Kind::Flag => Held::Flag,
        Kind::Pair => {
            let (Some(second), Some(first)) = (values.pop(), values.pop()) else {
                return Err(ARGUMENTS.into());
            };
            Held::Pair(first, second)
        }
    };
    if held.contains_key(action.name) {
        return Err(DUPLICATE.into());
    }
    held.insert(action.name, value);
    Ok(())
}

/// 残りの引数を受ける副命令の解析。値は、知らない引数があったか。
type Command<'a> = &'a mut dyn FnMut(&[CodepointString], &mut Namespace) -> Result<bool, Stop>;

/// `_parse_known_args`。値は、知らない引数があったか。副命令は、残りの引数を全部受ける。
fn parse_known(
    actions: &[Action],
    mut command: Option<Command<'_>>,
    words: &[CodepointString],
    held: &mut Namespace,
) -> Result<bool, Stop> {
    let mut tokens = Vec::with_capacity(words.len());
    for word in words {
        if tokens.iter().any(|token| matches!(token, Token::Dashes)) {
            tokens.push(Token::Plain);
        } else if is_text(word, "--") {
            tokens.push(Token::Dashes);
        } else {
            tokens.push(classify(actions, word));
        }
    }
    let is_plain = |at: usize| matches!(tokens.get(at), Some(Token::Plain));
    let last = tokens
        .iter()
        .rposition(|token| matches!(token, Token::Option(..)));
    let mut unknown = false;
    let mut at = 0;
    while last.is_some_and(|last| at <= last) {
        let Token::Option(action, joined) = &tokens[at] else {
            // 名前の前の値。副命令がまだなら、ここからの全部を渡す。
            if let Some(command) = command.take() {
                unknown |= command(&words[at..], held)?;
                at = words.len();
            } else {
                unknown = true;
                at += 1;
            }
            continue;
        };
        let Some(action) = *action else {
            unknown = true;
            at += 1;
            continue;
        };
        let count = match action.kind {
            Kind::Flag => 0,
            Kind::Pair => 2,
            Kind::Text(_) | Kind::Number | Kind::Append => 1,
        };
        let values = match joined {
            Some(value) if count == 1 => vec![value.clone()],
            None if (1..=count).all(|step| is_plain(at + step)) => {
                words[at + 1..=at + count].to_vec()
            }
            _ => return Err(ARGUMENTS.into()),
        };
        at += 1 + if joined.is_some() { 0 } else { count };
        take(held, action, values)?;
    }
    if at < words.len() {
        // 名前が無くなった後の値。`--` だけが残れば、副命令は始まらない。
        match command.take() {
            Some(command) if (at..words.len()).any(is_plain) => {
                unknown |= command(&words[at..], held)?;
            }
            _ => unknown = true,
        }
    }
    if actions
        .iter()
        .any(|action| action.required && !held.contains_key(action.name))
    {
        return Err(ARGUMENTS.into());
    }
    Ok(unknown)
}

/// `--path`・`--under` の次の値が `-` で始まり `--` で始まらなければ、`=` でつなぐ。
fn join_values(argv: &[Vec<u8>]) -> Vec<CodepointString> {
    let words: Vec<CodepointString> = argv.iter().map(|raw| decode(raw)).collect();
    let mut out = Vec::with_capacity(words.len());
    let mut at = 0;
    while at < words.len() {
        let word = &words[at];
        at += 1;
        if (is_text(word, "--path") || is_text(word, "--under"))
            && let Some(next) = words.get(at)
            && next.as_codepoints().first() == Some(&0x2d)
            && next.as_codepoints().get(1) != Some(&0x2d)
        {
            let mut joined = word.as_codepoints().to_vec();
            joined.push(u32::from('='));
            joined.extend_from_slice(next.as_codepoints());
            out.push(text_of(joined));
            at += 1;
        } else {
            out.push(word.clone());
        }
    }
    out
}

/// 操作の引数を読む。
fn parse_operation(
    words: &[CodepointString],
    held: &mut Namespace,
    chosen: &mut Option<Operation>,
) -> Result<bool, Stop> {
    let Some(&(name, scoped, rows)) = OPERATIONS
        .iter()
        .find(|(name, ..)| words.first().is_some_and(|word| is_text(word, name)))
    else {
        return Err(ARGUMENTS.into());
    };
    let mut actions = Vec::new();
    if scoped {
        actions.extend(["path", "under"].map(|name| option(name, Kind::Append)));
    }
    actions.extend(rows.iter().map(|&(name, kind, _)| option(name, kind)));
    let unknown = parse_known(&actions, None, &words[1..], held)?;
    let values = rows
        .iter()
        .map(|&(name, _, default)| {
            let value = match held.remove(name) {
                Some(Held::Word(Word::Text(text))) => Value::Str(text),
                Some(Held::Number(Some(number))) => Value::Int(number),
                Some(_) => Value::List(Vec::new()),
                None => match default {
                    Default::Text(text) => Value::str(text),
                    Default::Number(number) => Value::Int(Int::from(number)),
                },
            };
            (name, value)
        })
        .collect();
    *chosen = Some(Operation {
        name,
        path: words_of(held, "path"),
        under: words_of(held, "under"),
        values,
    });
    Ok(unknown)
}

fn words_of(held: &mut Namespace, name: &str) -> Vec<Word> {
    match held.remove(name) {
        Some(Held::Words(words)) => words,
        _ => Vec::new(),
    }
}

fn word_of(held: &mut Namespace, name: &str) -> Option<Word> {
    match held.remove(name) {
        Some(Held::Word(word)) => Some(word),
        _ => None,
    }
}

/// 引数を読み、値を検査する。`argv` は、プログラムの名前を除いた引数の列。
pub fn parse(argv: &[Vec<u8>]) -> Result<Args, Stop> {
    let words = join_values(argv);
    let mut held = Namespace::new();
    let mut mode = None;
    let mut operation = None;
    let mut command = |words: &[CodepointString], held: &mut Namespace| {
        let is = |name: &str| words.first().is_some_and(|word| is_text(word, name));
        let rest = words.get(1..).unwrap_or_default();
        if is("plan") {
            mode = Some(Mode::Plan);
            parse_known(PLAN_ACTIONS, None, rest, held)
        } else if is("extend-plan") {
            mode = Some(Mode::ExtendPlan);
            let mut inner = |words: &[CodepointString], held: &mut Namespace| {
                parse_operation(words, held, &mut operation)
            };
            parse_known(EXTEND_ACTIONS, Some(&mut inner), rest, held)
        } else if is("run") {
            mode = Some(Mode::Run);
            parse_known(RUN_ACTIONS, None, rest, held)
        } else {
            Err(ARGUMENTS.into())
        }
    };
    let unknown = parse_known(&[], Some(&mut command), &words, &mut held)?;
    let Some(mode) = mode.filter(|_| !unknown) else {
        return Err(ARGUMENTS.into());
    };
    if mode == Mode::ExtendPlan && operation.is_none() {
        return Err(ARGUMENTS.into());
    }
    check(mode, operation, held)
}

/// 確認用の値(在れば)を確かめる。
fn hash_of(held: &mut Namespace, name: &str) -> Result<Option<String>, Stop> {
    word_of(held, name)
        .map(|word| hex64(&word).ok_or_else(|| HASH.into()))
        .transpose()
}

/// パス(在れば)が、空でなく NUL を含まないことを確かめる。
fn path_of(held: &mut Namespace, name: &str) -> Result<Option<Vec<u8>>, Stop> {
    match word_of(held, name) {
        None => Ok(None),
        Some(Word::Text(text))
            if !text.as_codepoints().is_empty() && !text.as_codepoints().contains(&0) =>
        {
            Ok(Some(fs_encode(&text)?))
        }
        Some(_) => Err(PATH.into()),
    }
}

/// 解析の後の検査(旧版の :77-98)。
fn check(mode: Mode, operation: Option<Operation>, mut held: Namespace) -> Result<Args, Stop> {
    let held = &mut held;
    // 必須の引数は、解析の終わりに確かめてある。
    let manifest_sha256 = hash_of(held, "manifest-sha256")?.ok_or(ARGUMENTS)?;
    let snapshot_sha256 = hash_of(held, "snapshot-sha256")?.ok_or(ARGUMENTS)?;
    let plan_sha256 = hash_of(held, "plan-sha256")?;
    let context_id = match held.remove("context-id") {
        Some(Held::Number(Some(number))) => number,
        // 旧版の `[]<0`(`TypeError`)。
        _ => return Err(Stop::Internal),
    };
    if context_id.as_str().starts_with('-') {
        return Err(CONTEXT_ID.into());
    }
    let cwd = path_of(held, "cwd")?.ok_or(ARGUMENTS)?;
    let state = path_of(held, "state")?.ok_or(ARGUMENTS)?;
    let out = path_of(held, "out")?;
    let plan = path_of(held, "plan")?;
    let base_ref = word_of(held, "base-ref");
    let start_ref = word_of(held, "start-ref");
    let start_kind = word_of(held, "start-kind");
    let branch_ref = word_of(held, "branch-ref");
    let exclude_root = word_of(held, "exclude-root");
    let context_start = held.contains_key("context-start");
    let profile_ref = words_of(held, "profile-ref");
    let globs = words_of(held, "exclude-glob");
    let expressions = words_of(held, "exclude");
    let mut carry_plan = None;
    if mode == Mode::Plan {
        let given = |word: &Option<Word>| word.as_ref().is_some_and(Word::is_true);
        let kinds = ["new-invocation", "resume-invocation"];
        let bad = if context_start {
            [&base_ref, &start_ref, &start_kind, &branch_ref]
                .into_iter()
                .any(given)
        } else {
            !given(&base_ref)
                || !given(&start_ref)
                || !start_kind
                    .as_ref()
                    .is_some_and(|word| kinds.iter().any(|kind| word.is(kind)))
        };
        if bad {
            return Err(ARGUMENTS.into());
        }
        let management = exclude_root
            .as_ref()
            .is_some_and(|word| word.is("management"));
        if exclude_root
            .as_ref()
            .is_some_and(|word| !management && !word.is("context"))
            || (exclude_root.is_none() && !(globs.is_empty() && expressions.is_empty()))
            || (management && context_id.as_str() != "0")
        {
            return Err(ARGUMENTS.into());
        }
        if let Some(Held::Pair(path, sha)) = held.remove("carry-plan") {
            let sha = hex_text(&sha, 64).ok_or(HASH)?;
            carry_plan = Some((fs_encode(&path)?, sha));
        }
    }
    // UTF-8 で書けない式を、後の検査まで持ち越さない。
    let strict = |words: Vec<Word>| -> Result<Vec<CodepointString>, Stop> {
        words
            .into_iter()
            .map(|word| match word {
                Word::Text(text) if super::paths::encode_utf8(&text).is_ok() => Ok(text),
                Word::Text(_) => Err(ARGUMENTS.into()),
                // 旧版の `[].encode`(`AttributeError`)。
                Word::Empty => Err(Stop::Internal),
            })
            .collect()
    };
    let exclude = strict(expressions)?;
    let exclude_glob = strict(globs)?;
    Ok(Args {
        mode,
        cwd,
        state,
        manifest_sha256,
        snapshot_sha256,
        context_id,
        plan,
        plan_sha256,
        out,
        base_ref,
        start_ref,
        start_kind,
        branch_ref,
        exclude_root,
        context_start,
        carry_plan,
        profile_ref,
        exclude_glob,
        exclude,
        operation,
    })
}

/// 文字列の並びに、同じ物が 2 つあるか。
pub(super) fn has_duplicates<'a>(items: impl Iterator<Item = &'a CodepointString>) -> bool {
    let mut seen = HashSet::new();
    items.into_iter().any(|item| !seen.insert(item))
}

#[cfg(test)]
mod tests {
    use super::*;

    const HEX: &str = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";

    fn run(words: &[&str]) -> Result<Args, Stop> {
        parse(
            &words
                .iter()
                .map(|word| word.as_bytes().to_vec())
                .collect::<Vec<_>>(),
        )
    }

    const COMMON: [&str; 10] = [
        "--cwd",
        "/w",
        "--state",
        "/s",
        "--manifest-sha256",
        HEX,
        "--snapshot-sha256",
        HEX,
        "--context-id",
        "0",
    ];

    fn plan(more: &[&str]) -> Result<Args, Stop> {
        let mut words = vec!["plan"];
        words.extend(COMMON);
        words.extend(["--out", "/o"]);
        words.extend(more);
        run(&words)
    }

    const START: [&str; 6] = [
        "--base-ref",
        "b",
        "--start-ref",
        "s",
        "--start-kind",
        "new-invocation",
    ];

    fn started(more: &[&str]) -> Result<Args, Stop> {
        plan(&[&START[..], more].concat())
    }

    fn extend(more: &[&str]) -> Result<Args, Stop> {
        let mut words = vec!["extend-plan"];
        words.extend(COMMON);
        words.extend(["--plan", "/p", "--plan-sha256", HEX, "--out", "/o"]);
        words.extend(more);
        run(&words)
    }

    fn reason(result: Result<Args, Stop>) -> &'static str {
        match result {
            Ok(_) => "ok",
            Err(Stop::Error(Error::Failure(failure))) => {
                assert_eq!(failure.code, 2);
                failure.reason
            }
            Err(Stop::Internal) => "internal",
            Err(other) => panic!("{other:?}"),
        }
    }

    #[test]
    fn the_shapes_of_names_and_values_follow_argparse() {
        for (more, expected) in [
            (&[][..], "ok"),
            (&["--branch-ref=x"], "ok"),
            (&["--branch", "x"], "arguments"),
            (&["--branch-ref"], "arguments"),
            (&["--branch-ref", "-x"], "arguments"),
            (&["--branch-ref", "-"], "ok"),
            (&["--branch-ref", ""], "ok"),
            (&["--branch-ref", "-1"], "ok"),
            (&["--branch-ref", "-.5"], "ok"),
            (&["--branch-ref", "-1."], "arguments"),
            (&["--branch-ref", "-1\n"], "ok"),
            (&["--branch-ref", "-\u{ff11}"], "ok"),
            (&["--branch-ref", "-a b"], "ok"),
            (&["--branch-ref", "--none=a b"], "ok"),
            (&["--branch-ref", "--base-ref=a b"], "arguments"),
            (&["--branch-ref", "--", "x"], "arguments"),
            (&["--"], "arguments"),
            (&["x"], "arguments"),
            (&["--help"], "arguments"),
            (&["--context-start=x"], "arguments"),
            (&["--context-start="], "arguments"),
            (&["--carry-plan", "p", HEX], "ok"),
            (&["--carry-plan", "p"], "arguments"),
            (&["--carry-plan=p", HEX], "arguments"),
            (&["--carry-plan", "p", "x"], "hash"),
        ] {
            assert_eq!(reason(started(more)), expected, "{more:?}");
        }
        for words in [
            &[][..],
            &["none"],
            &["--", "plan"],
            &["-x", "plan"],
            &["-1", "plan"],
        ] {
            assert_eq!(reason(run(words)), "arguments", "{words:?}");
        }
    }

    #[test]
    fn a_repeated_name_stops_at_the_second_value_but_an_unknown_name_waits() {
        for (more, expected) in [
            (
                &["--branch-ref", "a", "--branch-ref", "b"][..],
                "duplicate-argument",
            ),
            (
                &["--none", "--branch-ref", "a", "--branch-ref", "b"],
                "duplicate-argument",
            ),
            (&["--branch-ref", "a", "--branch-ref"], "arguments"),
            (
                &["--branch-ref=--", "--branch-ref=--"],
                "duplicate-argument",
            ),
            (&["--context-id", "x"], "arguments"),
            (&["--context-id", "1"], "duplicate-argument"),
            (
                &["--context-start", "--context-start"],
                "duplicate-argument",
            ),
            (&["--profile-ref", "a", "--profile-ref", "a"], "ok"),
        ] {
            assert_eq!(reason(started(more)), expected, "{more:?}");
        }
        for (more, expected) in [
            (
                &["status", "--untracked", "x", "--untracked", "no"][..],
                "arguments",
            ),
            (
                &["status", "--untracked", "no", "--untracked", "x"],
                "arguments",
            ),
            (
                &["status", "--untracked", "no", "--untracked", "no"],
                "duplicate-argument",
            ),
            (
                &["--none", "log", "--limit", "1", "--limit", "2"],
                "duplicate-argument",
            ),
            (
                &["log", "x", "--limit", "1", "--limit", "2"],
                "duplicate-argument",
            ),
        ] {
            assert_eq!(reason(extend(more)), expected, "{more:?}");
        }
    }

    #[test]
    fn an_empty_list_is_a_missing_value_only_where_the_legacy_program_tests_the_truth() {
        let args = started(&["--branch-ref=--"]).unwrap();
        assert_eq!(args.branch_ref, Some(Word::Empty));
        assert!(!args.branch_ref.unwrap().is_true());
        for name in ["--base-ref=--", "--start-ref=--", "--start-kind=--"] {
            assert_eq!(reason(plan(&["--context-start", name])), "ok");
        }
        assert_eq!(
            reason(plan(&["--context-start", "--base-ref", "x"])),
            "arguments"
        );
        assert_eq!(reason(started(&["--profile-ref=--"])), "ok");
        assert_eq!(reason(started(&["--exclude=--"])), "arguments");
        let context = ["--exclude-root", "context"];
        for name in ["--exclude=--", "--exclude-glob=--"] {
            assert_eq!(
                reason(started(&[&context[..], &[name]].concat())),
                "internal"
            );
        }
        assert_eq!(reason(started(&["--exclude-root=--"])), "arguments");
        let mut words = vec!["run", "--context-id=--"];
        words.extend(&COMMON[..8]);
        words.extend(["--plan", "/p", "--plan-sha256", HEX]);
        assert_eq!(reason(run(&words)), "internal");
        words[4] = "--state=--";
        words.remove(5);
        assert_eq!(reason(run(&words)), "internal");
        words[1] = "--context-id=0";
        assert_eq!(reason(run(&words)), "path");
    }

    #[test]
    fn operations_take_the_rest_and_keep_their_defaults() {
        let args = extend(&[
            "diff",
            "--path",
            "-x",
            "--under",
            ".",
            "--left=--",
            "--context",
            "\u{ff11}_0",
        ])
        .unwrap();
        let operation = args.operation.unwrap();
        assert_eq!(operation.path, [Word::Text("-x".into())]);
        assert_eq!(operation.under, [Word::Text(".".into())]);
        assert_eq!(
            operation.values,
            [
                ("left", Value::List(vec![])),
                ("right", Value::str("worktree")),
                ("format", Value::str("records")),
                ("context", Value::Int(Int::from(10_i64))),
            ]
        );
        for (more, expected) in [
            (&[][..], "arguments"),
            (&["none"], "arguments"),
            (&["--", "status"], "arguments"),
            (&["--"], "arguments"),
            (&["status", "--path", "--under"], "arguments"),
            (&["status", "--path", "--", "x"], "arguments"),
            (&["refs", "--path", "x"], "arguments"),
            (&["status", "--plan", "x"], "arguments"),
        ] {
            assert_eq!(reason(extend(more)), expected, "{more:?}");
        }
    }

    #[test]
    fn integers_are_read_like_python() {
        let read =
            |text: &str| parse_int(&CodepointString::from(text)).map(|n| n.as_str().to_owned());
        for (text, expected) in [
            (" \t12\u{3000}", Some("12")),
            ("+1_0", Some("10")),
            ("-007", Some("-7")),
            ("-0", Some("0")),
            ("\u{0663}", Some("3")),
            ("", None),
            (" ", None),
            ("1__0", None),
            ("_1", None),
            ("1_", None),
            ("+ 1", None),
            ("\u{ff0b}1", None),
            ("\u{1c}1", None),
            ("1\0", None),
            ("1.0", None),
        ] {
            assert_eq!(read(text).as_deref(), expected, "{text:?}");
        }
        assert_eq!(read(&"9".repeat(4300)).unwrap().len(), 4300);
        assert_eq!(read(&"0".repeat(4301)), None);
        assert!(DECIMAL_ZEROS.is_sorted());
    }

    #[test]
    fn the_checks_after_the_parse_keep_their_order() {
        let with = |changes: &[(usize, &'static str)]| {
            let mut words = vec!["run"];
            words.extend(COMMON);
            words.extend(["--plan", "/p", "--plan-sha256", HEX]);
            for &(at, value) in changes {
                words[at] = value;
            }
            reason(run(&words))
        };
        assert_eq!(with(&[]), "ok");
        assert_eq!(with(&[(6, "x"), (10, "-1"), (2, "")]), "hash");
        assert_eq!(with(&[(14, "x"), (10, "-1")]), "hash");
        assert_eq!(with(&[(10, "-1"), (2, "")]), "context-id");
        assert_eq!(with(&[(2, "a\0b")]), "path");
        assert_eq!(with(&[(12, "")]), "path");
    }

    #[test]
    fn bytes_that_are_not_utf8_are_kept_in_paths_and_refused_in_expressions() {
        let mut words: Vec<Vec<u8>> = vec![b"plan".to_vec()];
        words.extend(COMMON.map(|word| word.as_bytes().to_vec()));
        words[2] = b"/\xff\xed\xa0\x80".to_vec();
        words.extend(START.map(|word| word.as_bytes().to_vec()));
        words.extend([b"--out".to_vec(), b"/o".to_vec()]);
        assert_eq!(parse(&words).unwrap().cwd, b"/\xff\xed\xa0\x80");
        words.extend([
            b"--exclude-root".to_vec(),
            b"context".to_vec(),
            b"--exclude=\xff".to_vec(),
        ]);
        assert_eq!(reason(parse(&words)), "arguments");
    }
}
