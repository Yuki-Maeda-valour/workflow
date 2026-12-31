//! サブコマンドを持つ旧版の道具の `argparse`(Python 3.10.11)の再現。引数の表を渡して使う。
//!
//! 入れてある機能は、旧版の表が使う物だけ: `store`・`store_true`・`append`・`required`・`choices`・`type=int`・
//! `default`・`nargs=REMAINDER` の位置引数・`--help`・サブコマンド。旧 `argparse` が既定で受け付ける形(長い名前の省略と曖昧の誤り・`=` の形・`-h`・`--`・負の数の形の値・
//! 知らない引数の誤り)も同じに扱う。
//!
//! 表は、この本体に依らない。表は各側の `args.rs` にある(S2E の `environment_guard`・R4H の `host_check`・R4V-1 の
//! `review_guard`・R4M-1 の `integrate_guard`)。翻訳ファイルの効果は再現しない(全コマンド共通の決定)。
//!
//! `environment_guard/` の中に置くのは、文字列と値の型をここに頼るためと、`mod commands` を持たない検査専用の入口が
//! この部品ごと取り込めるようにするため。読み込みは `super::` にする。
use super::pystr::{cps, decimal, parse_int, repr};
use super::pyvalue::{PyDict, PyInt, PyValue};
use super::runtime::StreamKind;
use dev_workflow_core::loop_state::CodepointString;
use std::collections::{BTreeMap, HashMap};

type Cps = Vec<u32>;

const DASH: u32 = 0x2d;
const EQUALS: u32 = 0x3d;
const HELP_TEXT: &str = "show this help message and exit";

/// `add_argument` の `action`。
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Action {
    Store,
    Append,
    /// `store_true`(値を取らない。既定は偽)。
    StoreTrue,
}

/// `add_argument` の `default`。
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Default {
    None,
    /// `default=[]`(`append` だけが使う)。
    EmptyList,
    Str(&'static str),
    Int(i64),
}

/// `add_argument("--…", …)` の 1 行。値の名前(`dest`)は、名前の `-` を `_` にした物。
#[derive(Clone, Copy, Debug)]
pub struct Opt {
    pub flag: &'static str,
    pub action: Action,
    pub required: bool,
    pub choices: &'static [&'static str],
    pub int: bool,
    pub default: Default,
}

impl Opt {
    /// `add_argument(flag)`。
    pub const fn store(flag: &'static str) -> Self {
        Self {
            flag,
            action: Action::Store,
            required: false,
            choices: &[],
            int: false,
            default: Default::None,
        }
    }

    /// `add_argument(flag, action="append")`。
    pub const fn append(flag: &'static str) -> Self {
        Self {
            action: Action::Append,
            ..Self::store(flag)
        }
    }

    /// `add_argument(flag, action="store_true")`。
    pub const fn store_true(flag: &'static str) -> Self {
        Self {
            action: Action::StoreTrue,
            ..Self::store(flag)
        }
    }

    pub const fn required(self) -> Self {
        Self {
            required: true,
            ..self
        }
    }

    pub const fn choices(self, choices: &'static [&'static str]) -> Self {
        Self { choices, ..self }
    }

    pub const fn int(self) -> Self {
        Self { int: true, ..self }
    }

    pub const fn default(self, default: Default) -> Self {
        Self { default, ..self }
    }

    fn dest(&self) -> String {
        self.flag.trim_start_matches('-').replace('-', "_")
    }

    /// `_format_action_invocation`(値を取る名前は、値の名前を付ける)。
    fn invocation(&self) -> String {
        match self.action {
            Action::StoreTrue => self.flag.to_owned(),
            _ => format!("{} {}", self.flag, self.metavar()),
        }
    }

    fn metavar(&self) -> String {
        if self.choices.is_empty() {
            self.dest().to_uppercase()
        } else {
            choices_text(self.choices)
        }
    }
}

/// `add_parser(name)` の 1 つ。
#[derive(Clone, Debug)]
pub struct Command {
    pub name: &'static str,
    pub options: Vec<Opt>,
    /// `add_argument(name, nargs=argparse.REMAINDER)` の名前。
    pub remainder: Option<&'static str>,
}

/// 道具 1 つの引数の表。`add_subparsers(dest="command", required=True)` の形だけを扱う。
#[derive(Clone, Debug)]
pub struct Table {
    /// `os.path.basename(sys.argv[0])`(旧スクリプトの固定名)。
    pub prog: &'static str,
    /// `description`。`None` は説明なし。`textwrap` の `--` での切り方は扱わない(使う表が無い)。
    pub description: Option<&'static str>,
    pub commands: Vec<Command>,
}

/// 引数の値 1 つ。
#[derive(Clone, Debug, Eq, PartialEq)]
pub enum ArgValue {
    Str(CodepointString),
    Int(PyInt),
    /// `--x=--` の値(旧 `argparse` は `--` を落とし、空の一覧を値にする)。
    EmptyList,
}

fn codepoints(value: &[u32]) -> CodepointString {
    CodepointString::try_from_codepoints(value.to_vec()).expect("文字番号は範囲内")
}

impl ArgValue {
    /// `str(value)`。空の一覧は `[]`。
    pub fn py_str(&self) -> Cps {
        match self {
            ArgValue::Str(value) => value.as_codepoints().to_vec(),
            ArgValue::Int(value) => cps(&value.to_decimal(0).expect("上限なし")),
            ArgValue::EmptyList => cps("[]"),
        }
    }
}

/// `Namespace` の 1 欄。
#[derive(Clone, Debug, Eq, PartialEq)]
pub enum NsValue {
    None,
    One(ArgValue),
    Many(Vec<ArgValue>),
    /// `store_true` の値。
    Flag(bool),
    /// `REMAINDER` の値(`--` も残る。外すかは使う側が決める)。
    Words(Vec<CodepointString>),
}

/// `parse_args` の結果。欄は、選んだサブコマンドの表の全部。
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Parsed {
    pub command: &'static str,
    values: BTreeMap<String, NsValue>,
}

fn py_value(value: &ArgValue) -> PyValue {
    match value {
        ArgValue::Str(value) => PyValue::Str(value.clone()),
        ArgValue::Int(value) => PyValue::Int(value.clone()),
        ArgValue::EmptyList => PyValue::List(Vec::new()),
    }
}

impl Parsed {
    /// 欄の値。表に無い欄は `None`(旧 `getattr(args, name, None)`)。
    pub fn get(&self, dest: &str) -> Option<&NsValue> {
        self.values.get(dest)
    }

    /// `store` の値(指定も既定も無ければ `None`)。
    pub fn value(&self, dest: &str) -> Option<&ArgValue> {
        match self.get(dest) {
            Some(NsValue::One(value)) => Some(value),
            _ => None,
        }
    }

    /// `append` の値。欄が無いときと、値が `None`(表に既定の無い `append`)のときは空。
    pub fn many(&self, dest: &str) -> &[ArgValue] {
        match self.get(dest) {
            Some(NsValue::Many(items)) => items,
            _ => &[],
        }
    }

    /// `REMAINDER` の位置引数の値。
    pub fn words(&self, dest: &str) -> &[CodepointString] {
        match self.get(dest) {
            Some(NsValue::Words(words)) => words,
            _ => &[],
        }
    }

    /// `store_true` の値(既定は `False`)。
    pub fn flag(&self, dest: &str) -> bool {
        matches!(self.get(dest), Some(NsValue::Flag(true)))
    }

    /// 全部の欄(固定の期待の検査が使う)。
    pub fn entries(&self) -> impl Iterator<Item = (&str, &NsValue)> {
        self.values
            .iter()
            .map(|(dest, value)| (dest.as_str(), value))
    }

    pub fn set(&mut self, dest: &str, value: NsValue) {
        self.values.insert(dest.to_owned(), value);
    }

    /// `vars(args)`。
    pub fn to_dict(&self) -> PyDict {
        let mut dict = PyDict::new();
        dict.insert_str("command", PyValue::from(self.command));
        for (dest, value) in &self.values {
            let value = match value {
                NsValue::None => PyValue::None,
                NsValue::One(value) => py_value(value),
                NsValue::Many(items) => PyValue::List(items.iter().map(py_value).collect()),
                NsValue::Flag(value) => PyValue::Bool(*value),
                NsValue::Words(words) => {
                    PyValue::List(words.iter().cloned().map(PyValue::Str).collect())
                }
            };
            dict.insert_str(dest, value);
        }
        dict
    }
}

/// 解析の途中で終わるとき(誤り・ヘルプ)の出力と終了値。
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Exit {
    /// `write` の順。
    pub outputs: Vec<(StreamKind, Cps)>,
    pub code: i32,
}

/// 旧版が起動時に読む幅の元と、整数の桁の上限。
#[derive(Clone, Debug)]
pub struct ArgEnv {
    /// `COLUMNS`(無ければ `None`)。
    pub columns: Option<Cps>,
    /// 標準出力の端末の幅(端末でなければ 80)。
    pub terminal_columns: usize,
    /// `PYTHONINTMAXSTRDIGITS`(0 は無制限)。
    pub max_str_digits: usize,
}

impl ArgEnv {
    /// `shutil.get_terminal_size().columns - 2`。`COLUMNS` が 0 以下か読めないときだけ端末の幅を使う。
    pub fn width(&self) -> i64 {
        let columns = self
            .columns
            .as_deref()
            .and_then(|value| parse_int(value, self.max_str_digits).ok())
            .filter(|value| !value.is_negative() && !value.is_zero())
            .map_or(self.terminal_columns, |value| value.to_usize_saturating());
        i64::try_from(columns).unwrap_or(i64::MAX) - 2
    }
}

// ---------------------------------------------------------------- 書式

fn length(text: &str) -> i64 {
    text.chars().count() as i64
}

fn spaces(count: i64) -> String {
    " ".repeat(usize::try_from(count).unwrap_or(0))
}

fn choices_text(names: &[&str]) -> String {
    format!("{{{}}}", names.join(","))
}

/// `_format_usage` の中の `get_lines`。
fn usage_lines(parts: &[String], indent: i64, prefix: Option<i64>, text_width: i64) -> Vec<String> {
    let mut lines = Vec::new();
    let mut line: Vec<&str> = Vec::new();
    let mut line_len = prefix.unwrap_or(indent) - 1;
    for part in parts {
        if line_len + 1 + length(part) > text_width && !line.is_empty() {
            lines.push(format!("{}{}", spaces(indent), line.join(" ")));
            line.clear();
            line_len = indent - 1;
        }
        line.push(part);
        line_len += length(part) + 1;
    }
    if !line.is_empty() {
        lines.push(format!("{}{}", spaces(indent), line.join(" ")));
    }
    if prefix.is_some()
        && let Some(first) = lines.first_mut()
    {
        *first = first.split_off(spaces(indent).len());
    }
    lines
}

/// `textwrap` の `letter`(`[^\d\W]`)。
fn letter(ch: Option<&char>) -> bool {
    ch.is_some_and(|ch| ch.is_alphabetic() || *ch == '_')
}

/// `TextWrapper._split`(`break_on_hyphens` が真)。語は、前後に字が 2 つずつある `-` の後でも分ける。
fn split_chunks(text: &str) -> Vec<String> {
    let chars: Vec<char> = text.chars().collect();
    let at = |index: usize, back: usize| index.checked_sub(back).and_then(|i| chars.get(i));
    let mut chunks = Vec::new();
    let mut start = 0;
    while start < chars.len() {
        let space = chars[start] == ' ';
        let mut end = start + 1;
        while end < chars.len() && (chars[end] == ' ') == space {
            let hyphen = !space && chars[end] == '-';
            let behind = (letter(at(end, 2)) && letter(at(end, 1)))
                || (letter(at(end, 3)) && at(end, 2) == Some(&'-') && letter(at(end, 1)));
            let ahead = letter(chars.get(end + 1))
                && (letter(chars.get(end + 2))
                    || (chars.get(end + 2) == Some(&'-') && letter(chars.get(end + 3))));
            end += 1;
            if hyphen && behind && ahead {
                break;
            }
        }
        chunks.push(chars[start..end].iter().collect());
        start = end;
    }
    chunks
}

/// `textwrap.wrap(' '.join(text.split()), width)`(`HelpFormatter._split_lines`・`_fill_text`)。`width` は 1 以上。
fn wrap(text: &str, width: i64) -> Vec<String> {
    let words: Vec<&str> = text
        .split([' ', '\t', '\n', '\r', '\x0b', '\x0c'])
        .filter(|word| !word.is_empty())
        .collect();
    let mut chunks = split_chunks(&words.join(" "));
    chunks.reverse();
    let blank = |chunk: &String| chunk.chars().all(|c| c == ' ');
    let mut lines = Vec::new();
    while !chunks.is_empty() {
        let mut current: Vec<String> = Vec::new();
        let mut current_len = 0;
        if !lines.is_empty() && chunks.last().is_some_and(blank) {
            chunks.pop();
        }
        while let Some(chunk) = chunks.pop_if(|chunk| current_len + length(chunk) <= width) {
            current_len += length(&chunk);
            current.push(chunk);
        }
        if let Some(last) = chunks.last_mut()
            && length(last) > width
        {
            // `_handle_long_word`: 入る所まで切る。その中に `-` があれば、最後の `-` の後で切る。
            let chars: Vec<char> = last.chars().collect();
            let mut end = usize::try_from(width - current_len).unwrap_or(0);
            if let Some(hyphen) = chars[..end].iter().rposition(|&c| c == '-')
                && chars[..hyphen].iter().any(|&c| c != '-')
            {
                end = hyphen + 1;
            }
            current.push(chars[..end].iter().collect());
            *last = chars[end..].iter().collect();
        }
        if current.last().is_some_and(blank) {
            current.pop();
        }
        if !current.is_empty() {
            lines.push(current.concat());
        }
    }
    lines
}

// ---------------------------------------------------------------- 解析

/// `_parse_optional` の結果。`option` は表の位置(`HELP` は `-h`)、`None` は知らない名前。
#[derive(Clone, Debug)]
struct OptionTuple {
    option: Option<usize>,
    name: Cps,
    explicit: Option<Cps>,
}

/// `flags` の中での `-h`・`--help` の位置。
const HELP: usize = usize::MAX;

/// 位置引数(サブコマンド)を取った結果。
struct Chosen {
    command: &'static str,
    values: BTreeMap<String, NsValue>,
    unrecognized: Vec<Cps>,
}

/// 1 つの `ArgumentParser`。`commands` があるのは最上位だけ。
struct Parser<'a> {
    prog: String,
    description: Option<&'static str>,
    options: &'a [Opt],
    commands: &'a [Command],
    remainder: Option<&'static str>,
    env: &'a ArgEnv,
}

/// `^-\d+$|^-\d*\.\d+$`(`\d` は Unicode の十進数字。`$` は末尾の改行の前にも一致する)。
fn negative_number(arg: &[u32]) -> bool {
    let arg = arg.strip_suffix(&[0x0a]).unwrap_or(arg);
    let Some(rest) = arg.strip_prefix(&[DASH]) else {
        return false;
    };
    let digits = |text: &[u32]| text.iter().all(|&c| decimal(c).is_some());
    let after = match rest.iter().position(|&c| c == 0x2e) {
        Some(dot) if digits(&rest[..dot]) => &rest[dot + 1..],
        Some(_) => return false,
        None => rest,
    };
    !after.is_empty() && digits(after)
}

impl Parser<'_> {
    /// `_option_string_actions` の並び。
    fn flags(&self) -> Vec<(Cps, usize)> {
        let mut flags = vec![(cps("-h"), HELP), (cps("--help"), HELP)];
        flags.extend(
            self.options
                .iter()
                .enumerate()
                .map(|(index, option)| (cps(option.flag), index)),
        );
        flags
    }

    fn command_names(&self) -> Vec<&'static str> {
        self.commands.iter().map(|command| command.name).collect()
    }

    /// `format_usage` の `usage: …\n\n`。
    fn usage(&self) -> String {
        let prefix = length("usage: ");
        let mut optionals = vec!["[-h]".to_owned()];
        for option in self.options {
            if option.required {
                optionals.extend([option.flag.to_owned(), option.metavar()]);
            } else {
                optionals.push(format!("[{}]", option.invocation()));
            }
        }
        let positionals = if self.remainder.is_some() {
            vec!["...".to_owned()]
        } else if self.commands.is_empty() {
            Vec::new()
        } else {
            vec![choices_text(&self.command_names()), "...".to_owned()]
        };
        let everything = [optionals.clone(), positionals.clone()].concat();
        let whole = format!("{} {}", self.prog, everything.join(" "));
        let text_width = self.env.width();
        let usage = if prefix + length(&whole) <= text_width {
            whole
        } else if (prefix + length(&self.prog)) * 4 <= text_width.saturating_mul(3) {
            let indent = prefix + length(&self.prog) + 1;
            let first = [vec![self.prog.clone()], optionals].concat();
            let mut lines = usage_lines(&first, indent, Some(prefix), text_width);
            lines.extend(usage_lines(&positionals, indent, None, text_width));
            lines.join("\n")
        } else {
            let mut lines = usage_lines(&everything, prefix, None, text_width);
            if lines.len() > 1 {
                lines = usage_lines(&optionals, prefix, None, text_width);
                lines.extend(usage_lines(&positionals, prefix, None, text_width));
            }
            lines.insert(0, self.prog.clone());
            lines.join("\n")
        };
        format!("usage: {usage}\n\n")
    }

    /// `print_help` で終わる。
    fn help(&self) -> Exit {
        let width = self.env.width();
        let mut invocations = vec!["-h, --help".to_owned()];
        invocations.extend(self.options.iter().map(Opt::invocation));
        let positional = match self.remainder {
            Some(name) => Some(name.to_owned()),
            None => (!self.commands.is_empty()).then(|| choices_text(&self.command_names())),
        };
        let longest = invocations
            .iter()
            .chain(&positional)
            .map(|text| length(text) + 2)
            .max()
            .unwrap_or(0);
        let position = (longest + 2).min(24.min((width - 20).max(4)));
        let help = wrap(HELP_TEXT, (width - position).max(11));
        let mut text = self.usage();
        if let Some(description) = self.description {
            text.push_str(&wrap(description, width.max(11)).join("\n"));
            text.push_str("\n\n");
        }
        if let Some(positional) = positional {
            text.push_str(&format!("positional arguments:\n  {positional}\n\n"));
        }
        text.push_str("options:\n");
        for (index, invocation) in invocations.iter().enumerate() {
            text.push_str(&format!("  {invocation}"));
            if index == 0 {
                let gap = position - 4 - length(invocation);
                if gap >= 0 {
                    text.push_str(&format!("{}  {}", spaces(gap), help[0]));
                } else {
                    text.push_str(&format!("\n{}{}", spaces(position), help[0]));
                }
                for line in &help[1..] {
                    text.push_str(&format!("\n{}{line}", spaces(position)));
                }
            }
            text.push('\n');
        }
        Exit {
            outputs: vec![(StreamKind::Stdout, cps(&text))],
            code: 0,
        }
    }

    /// `parser.error(message)`。
    fn error(&self, message: &[u32]) -> Exit {
        let usage = format!("{}\n", self.usage().trim_end_matches('\n'));
        let mut tail = cps(&format!("{}: error: ", self.prog));
        tail.extend_from_slice(message);
        tail.push(0x0a);
        Exit {
            outputs: vec![
                (StreamKind::Stderr, cps(&usage)),
                (StreamKind::Stderr, tail),
            ],
            code: 2,
        }
    }

    /// `ArgumentError(action, message)`。
    fn argument_error(&self, option: usize, message: &str, shown: Option<&[u32]>) -> Exit {
        let name = if option == HELP {
            "-h/--help"
        } else {
            self.options[option].flag
        };
        let mut text = cps(&format!("argument {name}: {message}"));
        if let Some(shown) = shown {
            text.extend(repr(shown));
        }
        self.error(&text)
    }

    /// `_check_value` の誤り。
    fn invalid_choice(&self, name: &str, value: &[u32], choices: &[&str]) -> Exit {
        let mut message = cps(&format!("argument {name}: invalid choice: "));
        message.extend(repr(value));
        let shown: Vec<String> = choices.iter().map(|choice| format!("'{choice}'")).collect();
        message.extend(cps(&format!(" (choose from {})", shown.join(", "))));
        self.error(&message)
    }

    fn option_tuples(&self, arg: &[u32]) -> Vec<OptionTuple> {
        let long = arg.get(1) == Some(&DASH);
        let (prefix, explicit) = match arg.iter().position(|&c| c == EQUALS) {
            Some(at) if long => (&arg[..at], Some(arg[at + 1..].to_vec())),
            _ => (arg, None),
        };
        let mut found = Vec::new();
        for (flag, option) in self.flags() {
            if !long && flag == arg[..2] {
                found.push(OptionTuple {
                    option: Some(option),
                    name: flag,
                    explicit: Some(arg[2..].to_vec()),
                });
            } else if flag.starts_with(prefix) {
                found.push(OptionTuple {
                    option: Some(option),
                    name: flag,
                    explicit: explicit.clone(),
                });
            }
        }
        found
    }

    /// `_parse_optional`。`Ok(None)` は位置引数。
    fn parse_optional(&self, arg: &[u32]) -> Result<Option<OptionTuple>, Exit> {
        if arg.first() != Some(&DASH) {
            return Ok(None);
        }
        let exact = |name: &[u32], explicit: Option<Cps>| {
            self.flags()
                .into_iter()
                .find(|(flag, _)| flag == name)
                .map(|(name, option)| OptionTuple {
                    option: Some(option),
                    name,
                    explicit,
                })
        };
        if let Some(found) = exact(arg, None) {
            return Ok(Some(found));
        }
        if arg.len() == 1 {
            return Ok(None);
        }
        if let Some(at) = arg.iter().position(|&c| c == EQUALS)
            && let Some(found) = exact(&arg[..at], Some(arg[at + 1..].to_vec()))
        {
            return Ok(Some(found));
        }
        let mut tuples = self.option_tuples(arg);
        if tuples.len() > 1 {
            let mut message = cps("ambiguous option: ");
            message.extend_from_slice(arg);
            message.extend(cps(" could match "));
            let names: Vec<&[u32]> = tuples.iter().map(|tuple| tuple.name.as_slice()).collect();
            message.extend(names.join(&cps(", ")[..]));
            return Err(self.error(&message));
        }
        if let Some(tuple) = tuples.pop() {
            return Ok(Some(tuple));
        }
        if negative_number(arg) || arg.contains(&0x20) {
            return Ok(None);
        }
        Ok(Some(OptionTuple {
            option: None,
            name: arg.to_vec(),
            explicit: None,
        }))
    }

    /// `take_action`(`_get_values` と動作)。
    fn take(
        &self,
        index: usize,
        raw: &[u32],
        values: &mut BTreeMap<String, NsValue>,
    ) -> Result<(), Exit> {
        let option = &self.options[index];
        let value = if raw == [DASH, DASH] {
            ArgValue::EmptyList
        } else if option.int {
            match parse_int(raw, self.env.max_str_digits) {
                Ok(value) => ArgValue::Int(value),
                Err(_) => {
                    return Err(self.argument_error(index, "invalid int value: ", Some(raw)));
                }
            }
        } else {
            if !option.choices.is_empty() && !option.choices.iter().any(|c| cps(c) == raw) {
                return Err(self.invalid_choice(option.flag, raw, option.choices));
            }
            ArgValue::Str(codepoints(raw))
        };
        let slot = values.entry(option.dest()).or_insert(NsValue::None);
        match (option.action, slot) {
            (Action::Append, NsValue::Many(items)) => items.push(value),
            (Action::Append, slot) => *slot = NsValue::Many(vec![value]),
            (_, slot) => *slot = NsValue::One(value),
        }
        Ok(())
    }

    /// `consume_optional`。戻り値は次の位置。
    fn consume_optional(
        &self,
        start: usize,
        args: &[Cps],
        pattern: &[char],
        tuple: &OptionTuple,
        state: &mut State,
    ) -> Result<usize, Exit> {
        let Some(option) = tuple.option else {
            state.extras.push(args[start].clone());
            return Ok(start + 1);
        };
        if option == HELP {
            return Err(match tuple.explicit.as_deref() {
                None => self.help(),
                // `-hX`: 次の 1 字も短い名前なら続け、違えば誤り。短い名前は `-h` だけ。
                Some(explicit) if tuple.name.get(1) != Some(&DASH) && !explicit.is_empty() => {
                    let mut rest = explicit;
                    while rest.first() == Some(&u32::from('h')) && rest.len() > 1 {
                        rest = &rest[1..];
                    }
                    if rest == cps("h") {
                        self.help()
                    } else {
                        self.argument_error(HELP, "ignored explicit argument ", Some(rest))
                    }
                }
                Some(explicit) => {
                    self.argument_error(HELP, "ignored explicit argument ", Some(explicit))
                }
            });
        }
        if self.options[option].action == Action::StoreTrue {
            if let Some(explicit) = &tuple.explicit {
                let message = "ignored explicit argument ";
                return Err(self.argument_error(option, message, Some(explicit)));
            }
            state.seen.push(option);
            let dest = self.options[option].dest();
            state.values.insert(dest, NsValue::Flag(true));
            return Ok(start + 1);
        }
        let (value, stop) = match &tuple.explicit {
            Some(explicit) => (explicit, start + 1),
            None if pattern.get(start + 1) == Some(&'A') => (&args[start + 1], start + 2),
            None => return Err(self.argument_error(option, "expected one argument", None)),
        };
        state.seen.push(option);
        self.take(option, value, &mut state.values)?;
        Ok(stop)
    }

    /// `consume_positionals`。位置引数はサブコマンド 1 つだけ(`nargs=PARSER`)。
    fn consume_positionals(
        &self,
        start: usize,
        args: &[Cps],
        pattern: &[char],
        state: &mut State,
    ) -> Result<usize, Exit> {
        if let Some(name) = self.remainder {
            if !std::mem::replace(&mut state.rest_taken, true) {
                let words = args[start..].iter().map(|word| codepoints(word)).collect();
                let words = NsValue::Words(words);
                state.values.insert(name.to_owned(), words);
                return Ok(args.len());
            }
            return Ok(start);
        }
        let selected = &pattern[start..];
        let skip = selected.iter().take_while(|&&c| c == '-').count();
        if self.commands.is_empty() || state.chosen.is_some() || selected.get(skip) != Some(&'A') {
            return Ok(start);
        }
        let name = &args[start];
        let Some(command) = self.commands.iter().find(|c| cps(c.name) == *name) else {
            return Err(self.invalid_choice("command", name, &self.command_names()));
        };
        let parser = Parser {
            prog: format!("{} {}", self.prog, command.name),
            description: None,
            options: &command.options,
            commands: &[],
            remainder: command.remainder,
            env: self.env,
        };
        let sub = parser.parse_known(&args[start + 1..])?;
        state.chosen = Some(Chosen {
            command: command.name,
            values: sub.values,
            unrecognized: sub.extras,
        });
        Ok(args.len())
    }

    /// `parse_known_args`。
    fn parse_known(&self, args: &[Cps]) -> Result<State, Exit> {
        let mut state = State::default();
        for option in self.options {
            let value = match option.default {
                _ if option.action == Action::StoreTrue => NsValue::Flag(false),
                Default::None => NsValue::None,
                Default::EmptyList => NsValue::Many(Vec::new()),
                Default::Str(value) => NsValue::One(ArgValue::Str(codepoints(&cps(value)))),
                Default::Int(value) => NsValue::One(ArgValue::Int(PyInt::from_i64(value))),
            };
            state.values.insert(option.dest(), value);
        }
        // 引数の種類(`O` 名前・`A` 値・`-` 区切り)。
        let mut pattern: Vec<char> = Vec::new();
        let mut found: HashMap<usize, OptionTuple> = HashMap::new();
        for (index, arg) in args.iter().enumerate() {
            if pattern.contains(&'-') {
                pattern.push('A');
            } else if arg == &[DASH, DASH] {
                pattern.push('-');
            } else if let Some(tuple) = self.parse_optional(arg)? {
                found.insert(index, tuple);
                pattern.push('O');
            } else {
                pattern.push('A');
            }
        }
        let last = found.keys().copied().max();
        let mut start = 0;
        while last.is_some_and(|last| start <= last) {
            let next = (start..)
                .find(|i| found.contains_key(i))
                .expect("last まで");
            if start != next {
                let end = self.consume_positionals(start, args, &pattern, &mut state)?;
                if end > start {
                    start = end;
                    continue;
                }
                state.extras.extend_from_slice(&args[start..next]);
                start = next;
            }
            start = self.consume_optional(start, args, &pattern, &found[&start], &mut state)?;
        }
        let stop = self.consume_positionals(start, args, &pattern, &mut state)?;
        state.extras.extend_from_slice(&args[stop..]);
        let mut missing: Vec<&str> = Vec::new();
        for (index, option) in self.options.iter().enumerate() {
            if option.required && !state.seen.contains(&index) {
                missing.push(option.flag);
            }
        }
        if !self.commands.is_empty() && state.chosen.is_none() {
            missing.push("command");
        }
        if !missing.is_empty() {
            let message = format!(
                "the following arguments are required: {}",
                missing.join(", ")
            );
            return Err(self.error(&cps(&message)));
        }
        Ok(state)
    }
}

/// `_parse_known_args` の途中の状態。
#[derive(Default)]
struct State {
    values: BTreeMap<String, NsValue>,
    /// 取った名前(`seen_actions`)。
    seen: Vec<usize>,
    extras: Vec<Cps>,
    chosen: Option<Chosen>,
    /// `REMAINDER` を取り終えたか。
    rest_taken: bool,
}

/// `parser.parse_args(sys.argv[1:])`。
pub fn parse_args(table: &Table, args: &[Cps], env: &ArgEnv) -> Result<Parsed, Exit> {
    let parser = Parser {
        prog: table.prog.to_owned(),
        description: table.description,
        options: &[],
        commands: &table.commands,
        remainder: None,
        env,
    };
    let state = parser.parse_known(args)?;
    let chosen = state.chosen.expect("必須の位置引数は揃っている");
    let extras = [state.extras, chosen.unrecognized].concat();
    if !extras.is_empty() {
        let mut message = cps("unrecognized arguments: ");
        message.extend(extras.join(&0x20));
        return Err(parser.error(&message));
    }
    Ok(Parsed {
        command: chosen.command,
        values: chosen.values,
    })
}

#[cfg(test)]
mod tests {
    use super::super::pystr::to_string;
    use super::*;

    fn env(columns: usize) -> ArgEnv {
        ArgEnv {
            columns: None,
            terminal_columns: columns,
            max_str_digits: 4300,
        }
    }

    fn first() -> Table {
        Table {
            prog: "one.py",
            description: Some("説明の first-word と\n  続き"),
            commands: vec![
                Command {
                    name: "go",
                    options: vec![
                        Opt::store("--path").required(),
                        Opt::append("--pattern"),
                        Opt::store("--count").int().default(Default::Int(7)),
                        Opt::store("--mode")
                            .choices(&["fast", "slow"])
                            .default(Default::Str("fast")),
                        Opt::append("--name").default(Default::EmptyList),
                    ],
                    remainder: None,
                },
                Command {
                    name: "stop",
                    options: vec![],
                    remainder: None,
                },
            ],
        }
    }

    /// 1 つ目の表と、名前・選択肢・必須の付け方が違う表。
    fn second() -> Table {
        Table {
            prog: "two.py",
            description: None,
            commands: vec![Command {
                name: "run-all",
                options: vec![
                    Opt::append("--pattern").required(),
                    Opt::store("--mode").choices(&["x"]).required(),
                ],
                remainder: None,
            }],
        }
    }

    fn run(table: &Table, args: &[&str]) -> Result<Parsed, String> {
        let args: Vec<Cps> = args.iter().map(|arg| cps(arg)).collect();
        parse_args(table, &args, &env(80)).map_err(|exit| {
            let text: String = exit.outputs.iter().map(|(_, t)| to_string(t)).collect();
            format!("{}|{text}", exit.code)
        })
    }

    fn text(value: &str) -> ArgValue {
        ArgValue::Str(CodepointString::from(value))
    }

    fn last_line(result: Result<Parsed, String>) -> String {
        result
            .unwrap_err()
            .trim_end()
            .lines()
            .last()
            .unwrap()
            .to_owned()
    }

    fn one(value: &str) -> Option<NsValue> {
        Some(NsValue::One(text(value)))
    }

    #[test]
    fn values_defaults_and_repeats_follow_the_table() {
        let parsed = run(
            &first(),
            &[
                "go",
                "--pa",
                "",
                "--name=a",
                "--name",
                "-5",
                "--count= 1_0 ",
            ],
        );
        // `--pa` は `--path` と `--pattern` に当たる。
        assert_eq!(
            last_line(parsed),
            "one.py go: error: ambiguous option: --pa could match --path, --pattern"
        );
        let parsed = run(
            &first(),
            &[
                "go",
                "--path",
                "",
                "--name=a",
                "--name",
                "-5",
                "--c= 1_0 ",
                "--patt=--",
            ],
        )
        .unwrap();
        assert_eq!(parsed.command, "go");
        assert_eq!(parsed.get("path").cloned(), one(""));
        assert_eq!(parsed.get("mode").cloned(), one("fast"));
        assert_eq!(
            parsed.get("count"),
            Some(&NsValue::One(ArgValue::Int(PyInt::from_i64(10))))
        );
        assert_eq!(
            parsed.get("name"),
            Some(&NsValue::Many(vec![text("a"), text("-5")]))
        );
        assert_eq!(
            parsed.get("pattern"),
            Some(&NsValue::Many(vec![ArgValue::EmptyList]))
        );
        assert_eq!(parsed.get("absent"), None);
    }

    #[test]
    fn a_second_table_is_not_bound_to_the_first() {
        let parsed = run(&second(), &["run-all", "--m", "x", "--p", "1", "--p", "2"]).unwrap();
        assert_eq!(parsed.command, "run-all");
        assert_eq!(parsed.get("mode").cloned(), one("x"));
        assert!(
            matches!(parsed.get("pattern"), Some(NsValue::Many(items)) if items.len() == 2),
            "{parsed:?}"
        );
        assert_eq!(
            last_line(run(&second(), &["go"])),
            "two.py: error: argument command: invalid choice: 'go' (choose from 'run-all')"
        );
        assert_eq!(
            last_line(run(&second(), &["run-all"])),
            "two.py run-all: error: the following arguments are required: --pattern, --mode"
        );
        assert_eq!(
            run(&second(), &["--help"]).unwrap_err(),
            "0|usage: two.py [-h] {run-all} ...\n\npositional arguments:\n  {run-all}\n\noptions:\n  -h, --help  show this help message and exit\n"
        );
    }

    #[test]
    fn errors_have_the_legacy_text() {
        for (args, expected) in [
            (
                vec![],
                "one.py: error: the following arguments are required: command",
            ),
            (
                vec!["go", "--path"],
                "one.py go: error: argument --path: expected one argument",
            ),
            (
                vec!["go", "--path", "--"],
                "one.py go: error: argument --path: expected one argument",
            ),
            (
                vec!["go", "--path", "a", "--count", "x"],
                "one.py go: error: argument --count: invalid int value: 'x'",
            ),
            (
                vec!["go", "--path", "a", "--mode", "x"],
                "one.py go: error: argument --mode: invalid choice: 'x' (choose from 'fast', 'slow')",
            ),
            (
                vec!["stop", "b", "--zz", "c"],
                "one.py: error: unrecognized arguments: b --zz c",
            ),
            (
                vec!["--zz", "stop", "b"],
                "one.py: error: unrecognized arguments: --zz b",
            ),
            (
                vec!["stop", "-hx"],
                "one.py stop: error: argument -h/--help: ignored explicit argument 'x'",
            ),
            (
                vec!["stop", "--help=x"],
                "one.py stop: error: argument -h/--help: ignored explicit argument 'x'",
            ),
            (
                vec!["--", "stop"],
                "one.py: error: argument command: invalid choice: '--' (choose from 'go', 'stop')",
            ),
        ] {
            let result = run(&first(), &args);
            assert!(result.as_ref().unwrap_err().starts_with("2|"), "{args:?}");
            assert_eq!(last_line(result), expected, "{args:?}");
        }
        assert!(
            run(&first(), &["stop", "-hh"])
                .unwrap_err()
                .starts_with("0|")
        );
    }

    #[test]
    fn help_wraps_the_description_after_hyphens() {
        assert_eq!(wrap("a first-word b", 8), ["a first-", "word b"]);
        assert_eq!(wrap("abcdefgh", 3), ["abc", "def", "gh"]);
        assert_eq!(wrap("a-1-bc de", 4), ["a-1-", "bc", "de"]);
        let help = run(&first(), &["-h"]).unwrap_err();
        assert!(help.contains("\n\n説明の first-word と 続き\n\npositional arguments:\n"));
    }

    /// `store_true` と `REMAINDER` を持つ表。
    fn third() -> Table {
        Table {
            prog: "three.py",
            description: None,
            commands: vec![
                Command {
                    name: "run",
                    options: vec![Opt::store_true("--hash"), Opt::store("--state")],
                    remainder: Some("argv"),
                },
                Command {
                    name: "check",
                    options: vec![Opt::store_true("--hash")],
                    remainder: None,
                },
            ],
        }
    }

    #[test]
    fn store_true_takes_no_value() {
        let parsed = run(&third(), &["check"]).unwrap();
        assert_eq!(parsed.get("hash"), Some(&NsValue::Flag(false)));
        assert!(!parsed.flag("hash"));
        // 省略した名前でも立つ。続く語は値にならない。
        let parsed = run(&third(), &["check", "--ha", "--hash"]).unwrap();
        assert!(parsed.flag("hash"));
        assert!(matches!(
            parsed.to_dict().get_str("hash"),
            Some(PyValue::Bool(true))
        ));
        assert_eq!(
            last_line(run(&third(), &["check", "--hash", "x"])),
            "three.py: error: unrecognized arguments: x"
        );
        for (arg, shown) in [("--hash=", "''"), ("--ha=1", "'1'")] {
            assert_eq!(
                last_line(run(&third(), &["check", arg])),
                format!(
                    "three.py check: error: argument --hash: ignored explicit argument {shown}"
                )
            );
        }
        assert_eq!(
            run(&third(), &["check", "-h"]).unwrap_err(),
            "0|usage: three.py check [-h] [--hash]\n\noptions:\n  -h, --help  show this help message and exit\n  --hash\n"
        );
    }

    #[test]
    fn remainder_takes_the_rest_and_keeps_the_double_dash() {
        let words = |parsed: &Parsed| -> Vec<String> {
            parsed
                .words("argv")
                .iter()
                .map(|word| to_string(word.as_codepoints()))
                .collect()
        };
        let parsed = run(
            &third(),
            &["run", "--state", "s", "--", "ls", "--hash", "--"],
        )
        .unwrap();
        assert_eq!(words(&parsed), ["--", "ls", "--hash", "--"]);
        assert!(!parsed.flag("hash"));
        // 最初の値の後は、名前の形でも残りに入る。
        let parsed = run(&third(), &["run", "ls", "--state", "s", "-h"]).unwrap();
        assert_eq!(words(&parsed), ["ls", "--state", "s", "-h"]);
        assert_eq!(parsed.value("state"), None);
        // 値が無ければ空。
        assert_eq!(
            run(&third(), &["run", "--hash"]).unwrap().get("argv"),
            Some(&NsValue::Words(Vec::new()))
        );
        let help = run(&third(), &["run", "-h"]).unwrap_err();
        assert!(
            help.starts_with("0|usage: three.py run [-h] [--hash] [--state STATE] ...\n\n"),
            "{help}"
        );
        assert!(
            help.contains("\n\npositional arguments:\n  argv\n\n"),
            "{help}"
        );
    }
}
