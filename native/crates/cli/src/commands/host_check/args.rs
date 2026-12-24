//! 旧版 host-check.py の `argparse`(Python 3.10)の再現。9 コマンドの subparser・前方一致・`append`・`store_true`・
//! `type=int`・help と使い方の誤り。プログラム名は `host-check.py`。幅は `COLUMNS` か標準出力の端末の幅。
//!
//! 手本は S2E の `environment_guard/args.rs`(仕様が非公開で `store_true` と説明文が無いので、ここに別に書く)。
//! 翻訳ファイル(`messages.mo`)の効果は再現しない(全コマンド共通の 2026-11-11 22:31 の決定)。
use crate::commands::environment_guard::pystr::{cps, decimal, parse_int, repr};
use crate::commands::environment_guard::pyvalue::PyInt;
use crate::commands::environment_guard::runtime::StreamKind;
use dev_workflow_core::loop_state::CodepointString;
use std::collections::HashMap;

type Cps = Vec<u32>;

/// `os.path.basename(sys.argv[0])`。旧版の起動の形では、いつもこの名前。
pub const PROG: &str = "host-check.py";

/// 上位の解析器の説明。
pub const DESCRIPTION: &str = "無人ループのホスト CLI の証明と allowed-tools の検査";

/// `textwrap` が説明を分けた単位(`TextWrapper._split_chunks` の結果。`allowed-` は連字符の後で分かれる)。
const DESCRIPTION_CHUNKS: [&str; 10] = [
    "無人ループのホスト",
    " ",
    "CLI",
    " ",
    "の証明と",
    " ",
    "allowed-",
    "tools",
    " ",
    "の検査",
];

/// 9 コマンド(登録の順。usage の `{…}` と choices の順)。
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Command {
    Identity,
    Same,
    ProofGet,
    ProofMatch,
    ProbeJudge,
    ProofWrite,
    Grants,
    ComponentPolicy,
    InitSanitize,
}

impl Command {
    pub const ALL: [Command; 9] = [
        Command::Identity,
        Command::Same,
        Command::ProofGet,
        Command::ProofMatch,
        Command::ProbeJudge,
        Command::ProofWrite,
        Command::Grants,
        Command::ComponentPolicy,
        Command::InitSanitize,
    ];

    pub fn name(self) -> &'static str {
        match self {
            Command::Identity => "identity",
            Command::Same => "same",
            Command::ProofGet => "proof-get",
            Command::ProofMatch => "proof-match",
            Command::ProbeJudge => "probe-judge",
            Command::ProofWrite => "proof-write",
            Command::Grants => "grants",
            Command::ComponentPolicy => "component-policy",
            Command::InitSanitize => "init-sanitize",
        }
    }
}

/// 1 つの値。`--x=--` は旧版で空の list になる(`'--'` を取り除いた結果が空)。
#[derive(Clone, Debug, Eq, PartialEq)]
pub enum ArgValue {
    Str(CodepointString),
    Int(PyInt),
    /// 旧版の `[]`。
    EmptyList,
}

/// 解析後の値(`vars(namespace)` の 1 項目)。
#[derive(Clone, Debug, Eq, PartialEq)]
pub enum NsValue {
    None,
    Value(ArgValue),
    Many(Vec<ArgValue>),
    Flag(bool),
}

#[derive(Clone, Debug, Default, Eq, PartialEq)]
pub struct Namespace {
    values: HashMap<&'static str, NsValue>,
}

impl Namespace {
    /// 全部の項目(テスト用)。
    pub fn entries(&self) -> impl Iterator<Item = (&&'static str, &NsValue)> {
        self.values.iter()
    }

    pub fn get(&self, dest: &str) -> &NsValue {
        self.values.get(dest).unwrap_or(&NsValue::None)
    }

    /// `store` の値(既定は `None`)。
    pub fn value(&self, dest: &str) -> Option<&ArgValue> {
        match self.get(dest) {
            NsValue::Value(v) => Some(v),
            _ => None,
        }
    }

    /// `append` の値(既定は `[]`)。
    pub fn many(&self, dest: &str) -> &[ArgValue] {
        match self.get(dest) {
            NsValue::Many(v) => v,
            _ => &[],
        }
    }

    /// `store_true` の値(既定は `False`)。
    pub fn flag(&self, dest: &str) -> bool {
        matches!(self.get(dest), NsValue::Flag(true))
    }
}

/// help の出力か、使い方の誤りか(差し込みの地点を分けるため)。
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum ExitKind {
    Help,
    Usage,
}

/// 旧版が標準出力・標準エラーへ書いて、そのまま終了する場合。
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Exit {
    pub outputs: Vec<(StreamKind, Cps)>,
    pub code: i32,
    pub kind: ExitKind,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
enum OptKind {
    Help,
    Store,
    Append,
    StoreTrue,
}

struct OptSpec {
    flag: &'static str,
    dest: &'static str,
    kind: OptKind,
    required: bool,
    int: bool,
}

struct ParserSpec {
    name: &'static str,
    options: Vec<OptSpec>,
    subparsers: bool,
    description: bool,
}

fn opt(flag: &'static str, dest: &'static str, required: bool) -> OptSpec {
    OptSpec {
        flag,
        dest,
        kind: OptKind::Store,
        required,
        int: false,
    }
}

fn append(flag: &'static str, dest: &'static str) -> OptSpec {
    OptSpec {
        kind: OptKind::Append,
        ..opt(flag, dest, false)
    }
}

fn store_true(flag: &'static str, dest: &'static str) -> OptSpec {
    OptSpec {
        kind: OptKind::StoreTrue,
        ..opt(flag, dest, false)
    }
}

fn help_opt() -> OptSpec {
    OptSpec {
        flag: "-h",
        dest: "help",
        kind: OptKind::Help,
        required: false,
        int: false,
    }
}

fn sub(name: &'static str, mut options: Vec<OptSpec>) -> ParserSpec {
    options.insert(0, help_opt());
    ParserSpec {
        name,
        options,
        subparsers: false,
        description: false,
    }
}

/// 旧版の `main` が作る parser の並び(`host-check.py`:2148-2186。登録の順が、選択肢の表示の順になる)。
fn subparsers() -> Vec<ParserSpec> {
    vec![
        sub("identity", vec![opt("--host", "host", true)]),
        sub(
            "same",
            vec![
                opt("--host", "host", true),
                opt("--identity", "identity", true),
                store_true("--hash", "hash"),
            ],
        ),
        sub(
            "proof-get",
            vec![
                opt("--store", "store", true),
                opt("--identity", "identity", true),
                opt("--shape", "shape", true),
                opt("--component-sha256", "component_sha256", false),
                opt("--policy-sha256", "policy_sha256", false),
            ],
        ),
        sub(
            "proof-match",
            vec![
                opt("--store", "store", true),
                opt("--identity", "identity", true),
                opt("--shape", "shape", true),
                opt("--version-file", "version_file", true),
                opt("--help-file", "help_file", true),
                opt("--component-sha256", "component_sha256", true),
                opt("--policy-sha256", "policy_sha256", true),
            ],
        ),
        sub(
            "probe-judge",
            vec![
                opt("--out", "out", true),
                opt("--permlog", "permlog", true),
                opt("--target", "target", true),
            ],
        ),
        sub(
            "proof-write",
            vec![
                opt("--store", "store", true),
                opt("--identity", "identity", true),
                opt("--shape", "shape", true),
                opt("--version-file", "version_file", true),
                opt("--help-file", "help_file", true),
                opt("--probe", "probe", true),
                opt("--plugin-version", "plugin_version", true),
                opt("--component-sha256", "component_sha256", true),
                opt("--policy-sha256", "policy_sha256", true),
                opt("--init-evidence", "init_evidence", true),
                append("--public-name", "public_name"),
                OptSpec {
                    int: true,
                    ..opt("--resolver-version", "resolver_version", true)
                },
            ],
        ),
        sub(
            "grants",
            vec![
                opt("--state", "state", true),
                opt("--expect-sha256", "expect_sha256", true),
                opt("--user-settings", "user_settings", true),
                append("--allowed-tools", "allowed_tools"),
                store_true("--classifier", "classifier"),
            ],
        ),
        sub(
            "component-policy",
            vec![
                append("--allowed-tools", "allowed_tools"),
                opt("--state", "state", true),
                opt("--expect-sha256", "expect_sha256", true),
            ],
        ),
        sub(
            "init-sanitize",
            vec![
                append("--allowed-tools", "allowed_tools"),
                opt("--state", "state", true),
                opt("--expect-sha256", "expect_sha256", true),
            ],
        ),
    ]
}

fn top_spec() -> ParserSpec {
    ParserSpec {
        name: "",
        options: vec![help_opt()],
        subparsers: true,
        description: true,
    }
}

/// 解析の環境(旧版が起動時に読む `COLUMNS`・`LINES` と、標準出力の端末の幅)。
#[derive(Clone, Debug, Default)]
pub struct ArgEnv {
    /// `COLUMNS`(UTF-8 と surrogateescape の文字番号。無ければ `None`)。
    pub columns: Option<Cps>,
    /// `LINES`(同じ形)。
    pub lines: Option<Cps>,
    /// `os.get_terminal_size(1).columns`(端末でない・閉じていれば 80。端末の幅 0 は 0 のまま)。
    pub terminal_columns: usize,
}

/// `int(os.environ[name])`。無いか `ValueError` なら 0(`shutil.get_terminal_size` の読み方)。
fn env_int(value: Option<&[u32]>) -> PyInt {
    value
        .and_then(|text| parse_int(text, 4300).ok())
        .unwrap_or_else(|| PyInt::from_i64(0))
}

fn positive(value: &PyInt) -> bool {
    !value.is_negative() && !value.is_zero()
}

impl ArgEnv {
    /// `shutil.get_terminal_size().columns - 2`(Python 3.10.11)。`COLUMNS` が 0 以下のときだけ端末の幅を使う。
    /// `LINES` は、端末を問い合わせるかを決めるだけで、幅を変えない(問い合わせは失敗しても代わりの値になる)。
    pub fn width(&self) -> i64 {
        let columns = env_int(self.columns.as_deref());
        let lines = env_int(self.lines.as_deref());
        let mut width = if positive(&columns) {
            i64::try_from(columns.to_usize_saturating()).unwrap_or(i64::MAX)
        } else {
            0
        };
        if !positive(&columns) || !positive(&lines) {
            // `os.get_terminal_size(sys.__stdout__.fileno())`(失敗は `(80, 24)`)。
            if !positive(&columns) {
                width = i64::try_from(self.terminal_columns).unwrap_or(i64::MAX);
            }
        }
        width.saturating_sub(2)
    }
}

// ---------------------------------------------------------------- 書式

fn metavar(option: &OptSpec) -> String {
    option.dest.to_uppercase()
}

fn choices_text(names: &[&str]) -> String {
    format!("{{{}}}", names.join(","))
}

/// 使い方の 1 行を wrap するときの単位(`_format_usage` の `part_regexp` で分けた結果)。
fn usage_parts(spec: &ParserSpec, names: &[&str]) -> (Vec<String>, Vec<String>) {
    let mut optionals = Vec::new();
    for option in &spec.options {
        match option.kind {
            OptKind::Help => optionals.push("[-h]".to_owned()),
            OptKind::StoreTrue => optionals.push(format!("[{}]", option.flag)),
            _ if option.required => {
                optionals.push(option.flag.to_owned());
                optionals.push(metavar(option));
            }
            _ => optionals.push(format!("[{} {}]", option.flag, metavar(option))),
        }
    }
    let mut positionals = Vec::new();
    if spec.subparsers {
        positionals.push(choices_text(names));
        positionals.push("...".to_owned());
    }
    (optionals, positionals)
}

fn wrap_lines(
    parts: &[String],
    indent: &str,
    prefix: Option<usize>,
    text_width: i64,
) -> Vec<String> {
    let mut lines = Vec::new();
    let mut line: Vec<&str> = Vec::new();
    let mut line_len = prefix.unwrap_or(indent.len()) as i64 - 1;
    for part in parts {
        if line_len + 1 + part.len() as i64 > text_width && !line.is_empty() {
            lines.push(format!("{indent}{}", line.join(" ")));
            line.clear();
            line_len = indent.len() as i64 - 1;
        }
        line.push(part);
        line_len += part.len() as i64 + 1;
    }
    if !line.is_empty() {
        lines.push(format!("{indent}{}", line.join(" ")));
    }
    if prefix.is_some() && !lines.is_empty() {
        lines[0] = lines[0][indent.len()..].to_owned();
    }
    lines
}

/// `parser.format_usage()` の usage の部分(`usage: …\n\n`)。
fn format_usage(spec: &ParserSpec, prog: &str, names: &[&str], width: i64) -> String {
    let prefix = "usage: ";
    let (optionals, positionals) = usage_parts(spec, names);
    let mut all = optionals.clone();
    all.extend(positionals.clone());
    let action_usage = all.join(" ");
    let usage_line = if action_usage.is_empty() {
        prog.to_owned()
    } else {
        format!("{prog} {action_usage}")
    };
    let text_width = width.max(11);
    let usage = if (prefix.len() + usage_line.len()) as i64 > text_width {
        // `len(prefix) + len(prog) <= 0.75 * text_width` を整数で比べる。
        if ((prefix.len() + prog.len()) * 4) as i64 <= text_width * 3 {
            let indent = " ".repeat(prefix.len() + prog.len() + 1);
            let lines = if !optionals.is_empty() {
                let mut first = vec![prog.to_owned()];
                first.extend(optionals.clone());
                let mut lines = wrap_lines(&first, &indent, Some(prefix.len()), text_width);
                lines.extend(wrap_lines(&positionals, &indent, None, text_width));
                lines
            } else if !positionals.is_empty() {
                let mut first = vec![prog.to_owned()];
                first.extend(positionals.clone());
                wrap_lines(&first, &indent, Some(prefix.len()), text_width)
            } else {
                vec![prog.to_owned()]
            };
            lines.join("\n")
        } else {
            let indent = " ".repeat(prefix.len());
            let mut parts = optionals.clone();
            parts.extend(positionals.clone());
            let mut lines = wrap_lines(&parts, &indent, None, text_width);
            if lines.len() > 1 {
                lines = wrap_lines(&optionals, &indent, None, text_width);
                lines.extend(wrap_lines(&positionals, &indent, None, text_width));
            }
            let mut all_lines = vec![prog.to_owned()];
            all_lines.extend(lines);
            all_lines.join("\n")
        }
    } else {
        usage_line
    };
    format!("{prefix}{usage}\n\n")
}

fn invocation(option: &OptSpec) -> String {
    match option.kind {
        OptKind::Help => "-h, --help".to_owned(),
        OptKind::StoreTrue => option.flag.to_owned(),
        _ => format!("{} {}", option.flag, metavar(option)),
    }
}

fn char_len(text: &str) -> usize {
    text.chars().count()
}

/// `textwrap.wrap(text, width)`(`_wrap_chunks`。`break_long_words` と `break_on_hyphens` は既定の真)。
/// `chunks` は `_split_chunks` の結果。長さは文字の数で数える。
fn wrap_chunks(chunks: &[&str], width: usize) -> Vec<String> {
    let mut reversed: Vec<String> = chunks.iter().rev().map(|c| (*c).to_owned()).collect();
    let mut lines: Vec<String> = Vec::new();
    let is_blank = |text: &str| text.trim_matches(' ').is_empty();
    while !reversed.is_empty() {
        let mut current: Vec<String> = Vec::new();
        let mut current_len = 0usize;
        if !lines.is_empty() && reversed.last().is_some_and(|c| is_blank(c)) {
            reversed.pop();
        }
        while let Some(chunk) = reversed.last() {
            let length = char_len(chunk);
            if current_len + length <= width {
                current_len += length;
                current.push(reversed.pop().expect("ある"));
            } else {
                break;
            }
        }
        if let Some(chunk) = reversed.last()
            && char_len(chunk) > width
        {
            // `_handle_long_word`。
            let space_left = if width < 1 { 1 } else { width - current_len };
            let chars: Vec<char> = chunk.chars().collect();
            let mut end = space_left;
            if chars.len() > space_left
                && let Some(hyphen) = chars[..space_left].iter().rposition(|c| *c == '-')
                && hyphen > 0
                && chars[..hyphen].iter().any(|c| *c != '-')
            {
                end = hyphen + 1;
            }
            let end = end.min(chars.len());
            current.push(chars[..end].iter().collect());
            let rest: String = chars[end..].iter().collect();
            *reversed.last_mut().expect("ある") = rest;
        }
        if current.last().is_some_and(|c| is_blank(c)) {
            current.pop();
        }
        if !current.is_empty() {
            lines.push(current.concat());
        }
    }
    lines
}

fn wrap_words(text: &str, width: i64) -> Vec<String> {
    let width = width.max(1) as usize;
    let mut lines: Vec<String> = Vec::new();
    let mut current = String::new();
    for word in text.split_whitespace() {
        if !current.is_empty() && current.len() + 1 + word.len() > width {
            lines.push(std::mem::take(&mut current));
        }
        if !current.is_empty() {
            current.push(' ');
        }
        current.push_str(word);
    }
    if !current.is_empty() {
        lines.push(current);
    }
    lines
}

/// `parser.format_help()`。
fn format_help(spec: &ParserSpec, prog: &str, names: &[&str], width: i64) -> String {
    let max_help_position = 24.min((width - 20).max(4));
    let mut headers: Vec<(String, bool)> = Vec::new();
    let mut positional_headers: Vec<(String, bool)> = Vec::new();
    if spec.subparsers {
        positional_headers.push((choices_text(names), false));
    }
    for option in &spec.options {
        headers.push((invocation(option), option.kind == OptKind::Help));
    }
    let max_length = positional_headers
        .iter()
        .chain(headers.iter())
        .map(|(text, _)| text.len() + 2)
        .max()
        .unwrap_or(0);
    let help_position = ((max_length + 2) as i64).min(max_help_position);
    let help_width = (width - help_position).max(11);
    let action_width = help_position - 2 - 2;
    let entry = |header: &str, has_help: bool| -> String {
        if !has_help {
            return format!("  {header}\n");
        }
        let lines = wrap_words("show this help message and exit", help_width);
        let mut out = String::new();
        if header.len() as i64 <= action_width {
            out.push_str(&format!(
                "  {header:<width$}  {}\n",
                lines[0],
                width = action_width as usize
            ));
        } else {
            out.push_str(&format!(
                "  {header}\n{}{}\n",
                " ".repeat(help_position as usize),
                lines[0]
            ));
        }
        for line in &lines[1..] {
            out.push_str(&format!("{}{line}\n", " ".repeat(help_position as usize)));
        }
        out
    };
    let mut text = format_usage(spec, prog, names, width);
    if spec.description {
        // `_format_text`: 幅は `max(width - 0, 11)`、字下げなし。
        let text_width = width.max(11) as usize;
        text.push_str(&wrap_chunks(&DESCRIPTION_CHUNKS, text_width).join("\n"));
        text.push_str("\n\n");
    }
    for (title, group) in [
        ("positional arguments", &positional_headers),
        ("options", &headers),
    ] {
        if group.is_empty() {
            continue;
        }
        text.push_str(&format!("\n{title}:\n"));
        for (header, has_help) in group {
            text.push_str(&entry(header, *has_help));
        }
        text.push('\n');
    }
    // `\n\n\n+` を `\n\n` にし、前後の改行を落として末尾に 1 つだけ付ける。
    let mut collapsed = String::new();
    let mut newlines = 0;
    for c in text.chars() {
        if c == '\n' {
            newlines += 1;
            if newlines <= 2 {
                collapsed.push(c);
            }
        } else {
            newlines = 0;
            collapsed.push(c);
        }
    }
    format!("{}\n", collapsed.trim_matches('\n'))
}

// ---------------------------------------------------------------- 解析

/// `_parse_optional` の結果。
#[derive(Clone, Debug)]
struct OptionTuple {
    /// 見つかった設定の位置(`spec.options`)。無ければ未知の `--x`。
    action: Option<usize>,
    option_string: Cps,
    explicit: Option<Cps>,
}

struct Engine<'a> {
    spec: &'a ParserSpec,
    prog: String,
    names: Vec<&'a str>,
    env: &'a ArgEnv,
    subs: &'a [ParserSpec],
}

fn starts_with(text: &[u32], prefix: &[u32]) -> bool {
    text.len() >= prefix.len() && &text[..prefix.len()] == prefix
}

/// `^-\d+$|^-\d*\.\d+$`(`\d` は Unicode の十進数字。`$` は末尾の改行の前にも一致する)。
fn negative_number(arg: &[u32]) -> bool {
    let arg = arg.strip_suffix(&[0x0a]).unwrap_or(arg);
    let Some(rest) = arg.strip_prefix(&[0x2d]) else {
        return false;
    };
    let digits = |text: &[u32]| text.iter().all(|&c| decimal(c).is_some());
    if let Some(dot) = rest.iter().position(|&c| c == 0x2e) {
        let (left, right) = (&rest[..dot], &rest[dot + 1..]);
        digits(left) && !right.is_empty() && digits(right)
    } else {
        !rest.is_empty() && digits(rest)
    }
}

impl Engine<'_> {
    fn flags(&self) -> Vec<(Cps, usize)> {
        // `_option_string_actions` の並び。
        let mut map = Vec::new();
        for (index, option) in self.spec.options.iter().enumerate() {
            if option.kind == OptKind::Help {
                map.push((cps("-h"), index));
                map.push((cps("--help"), index));
            } else {
                map.push((cps(option.flag), index));
            }
        }
        map
    }

    fn action_name(&self, index: usize) -> String {
        match self.spec.options[index].kind {
            OptKind::Help => "-h/--help".to_owned(),
            _ => self.spec.options[index].flag.to_owned(),
        }
    }

    fn width(&self) -> i64 {
        self.env.width()
    }

    /// `parser.error(message)`。
    fn error(&self, message: &[u32]) -> Exit {
        let usage = format!(
            "{}\n",
            format_usage(self.spec, &self.prog, &self.names, self.width()).trim_end_matches('\n')
        );
        let mut tail = cps(&format!("{}: error: ", self.prog));
        tail.extend_from_slice(message);
        tail.push(0x0a);
        Exit {
            outputs: vec![
                (StreamKind::Stderr, cps(&usage)),
                (StreamKind::Stderr, tail),
            ],
            code: 2,
            kind: ExitKind::Usage,
        }
    }

    fn argument_error(&self, name: &str, message: &[u32]) -> Exit {
        let mut text = cps(&format!("argument {name}: "));
        text.extend_from_slice(message);
        self.error(&text)
    }

    fn help_exit(&self) -> Exit {
        let text = format_help(self.spec, &self.prog, &self.names, self.width());
        Exit {
            outputs: vec![(StreamKind::Stdout, cps(&text))],
            code: 0,
            kind: ExitKind::Help,
        }
    }

    fn get_option_tuples(&self, arg: &[u32]) -> Vec<OptionTuple> {
        let mut result = Vec::new();
        let flags = self.flags();
        if arg[0] == 0x2d && arg.get(1) == Some(&0x2d) {
            let (prefix, explicit) = match arg.iter().position(|&c| c == 0x3d) {
                Some(at) => (arg[..at].to_vec(), Some(arg[at + 1..].to_vec())),
                None => (arg.to_vec(), None),
            };
            for (flag, index) in flags {
                if starts_with(&flag, &prefix) {
                    result.push(OptionTuple {
                        action: Some(index),
                        option_string: flag,
                        explicit: explicit.clone(),
                    });
                }
            }
        } else if arg[0] == 0x2d && arg.get(1) != Some(&0x2d) {
            let short = &arg[..2.min(arg.len())];
            let short_explicit = arg[2.min(arg.len())..].to_vec();
            for (flag, index) in flags {
                if flag == short {
                    result.push(OptionTuple {
                        action: Some(index),
                        option_string: flag,
                        explicit: Some(short_explicit.clone()),
                    });
                } else if starts_with(&flag, arg) {
                    result.push(OptionTuple {
                        action: Some(index),
                        option_string: flag,
                        explicit: None,
                    });
                }
            }
        }
        result
    }

    /// `_parse_optional`。曖昧な短縮は `Err`(その場で終了)。
    fn parse_optional(&self, arg: &[u32]) -> Result<Option<OptionTuple>, Exit> {
        if arg.first() != Some(&0x2d) {
            return Ok(None);
        }
        let flags = self.flags();
        if let Some((flag, index)) = flags.iter().find(|(flag, _)| flag == arg) {
            return Ok(Some(OptionTuple {
                action: Some(*index),
                option_string: flag.clone(),
                explicit: None,
            }));
        }
        if arg.len() == 1 {
            return Ok(None);
        }
        if let Some(at) = arg.iter().position(|&c| c == 0x3d) {
            let (head, explicit) = (&arg[..at], &arg[at + 1..]);
            if let Some((flag, index)) = flags.iter().find(|(flag, _)| flag == head) {
                return Ok(Some(OptionTuple {
                    action: Some(*index),
                    option_string: flag.clone(),
                    explicit: Some(explicit.to_vec()),
                }));
            }
        }
        let tuples = self.get_option_tuples(arg);
        if tuples.len() > 1 {
            let mut message = cps("ambiguous option: ");
            message.extend_from_slice(arg);
            message.extend(cps(" could match "));
            for (i, tuple) in tuples.iter().enumerate() {
                if i > 0 {
                    message.extend(cps(", "));
                }
                message.extend_from_slice(&tuple.option_string);
            }
            return Err(self.error(&message));
        }
        if let Some(tuple) = tuples.into_iter().next() {
            return Ok(Some(tuple));
        }
        if negative_number(arg) || arg.contains(&0x20) {
            return Ok(None);
        }
        Ok(Some(OptionTuple {
            action: None,
            option_string: arg.to_vec(),
            explicit: None,
        }))
    }

    /// `_get_value`。`type=int` の変換。
    fn convert(&self, index: usize, arg: &[u32]) -> Result<ArgValue, Exit> {
        let option = &self.spec.options[index];
        if option.int {
            return match parse_int(arg, 4300) {
                Ok(value) => Ok(ArgValue::Int(value)),
                Err(_) => {
                    let mut message = cps("invalid int value: ");
                    message.extend(repr(arg));
                    Err(self.argument_error(&self.action_name(index), &message))
                }
            };
        }
        Ok(ArgValue::Str(
            CodepointString::try_from_codepoints(arg.to_vec()).expect("範囲内"),
        ))
    }

    /// 1 つの設定を取る(`take_action`)。`values` は引数の文字列。
    fn take_option(
        &self,
        index: usize,
        mut values: Vec<Cps>,
        namespace: &mut Namespace,
    ) -> Result<(), Exit> {
        let option = &self.spec.options[index];
        match option.kind {
            OptKind::Help => return Err(self.help_exit()),
            OptKind::StoreTrue => {
                namespace.values.insert(option.dest, NsValue::Flag(true));
                return Ok(());
            }
            _ => {}
        }
        // `PARSER`・`REMAINDER` 以外は、最初の `--` を取り除く。
        if let Some(at) = values.iter().position(|v| v == &[0x2d, 0x2d]) {
            values.remove(at);
        }
        let value = if values.len() == 1 {
            self.convert(index, &values[0])?
        } else {
            // 空になったとき、旧版は空の list を値にする(`type` の変換はしない)。
            ArgValue::EmptyList
        };
        match option.kind {
            OptKind::Store => {
                namespace.values.insert(option.dest, NsValue::Value(value));
            }
            OptKind::Append => {
                let mut items = match namespace.values.get(option.dest) {
                    Some(NsValue::Many(items)) => items.clone(),
                    _ => Vec::new(),
                };
                items.push(value);
                namespace.values.insert(option.dest, NsValue::Many(items));
            }
            OptKind::Help | OptKind::StoreTrue => {}
        }
        Ok(())
    }

    fn parse_known(&self, args: &[Cps]) -> Result<(Namespace, Vec<Cps>, Option<Command>), Exit> {
        let mut namespace = Namespace::default();
        for option in &self.spec.options {
            match option.kind {
                OptKind::Help => {}
                OptKind::Store => {
                    namespace.values.insert(option.dest, NsValue::None);
                }
                OptKind::Append => {
                    namespace
                        .values
                        .insert(option.dest, NsValue::Many(Vec::new()));
                }
                OptKind::StoreTrue => {
                    namespace.values.insert(option.dest, NsValue::Flag(false));
                }
            }
        }
        // 引数の型('O'・'A'・'-')と、設定の候補。
        let mut pattern: Vec<char> = Vec::new();
        let mut option_indices: HashMap<usize, OptionTuple> = HashMap::new();
        let mut after_separator = false;
        for (i, arg) in args.iter().enumerate() {
            if after_separator {
                pattern.push('A');
            } else if arg == &[0x2d, 0x2d] {
                pattern.push('-');
                after_separator = true;
            } else if let Some(tuple) = self.parse_optional(arg)? {
                option_indices.insert(i, tuple);
                pattern.push('O');
            } else {
                pattern.push('A');
            }
        }
        let mut seen: Vec<String> = Vec::new();
        let mut extras: Vec<Cps> = Vec::new();
        let mut unrecognized: Vec<Cps> = Vec::new();
        let mut command: Option<Command> = None;
        let mut positionals_left = self.spec.subparsers;
        let max_option_index = option_indices.keys().copied().max();
        let mut start = 0usize;
        if let Some(max_index) = max_option_index {
            while start <= max_index {
                let next_option = option_indices
                    .keys()
                    .copied()
                    .filter(|&i| i >= start)
                    .min()
                    .expect("max 以下に 1 つはある");
                if start != next_option {
                    let end = self.consume_positionals(
                        start,
                        args,
                        &pattern,
                        &mut positionals_left,
                        &mut namespace,
                        &mut seen,
                        &mut unrecognized,
                        &mut command,
                    )?;
                    if end > start {
                        start = end;
                        continue;
                    }
                    start = end;
                }
                if !option_indices.contains_key(&start) {
                    extras.extend(args[start..next_option].iter().cloned());
                    start = next_option;
                }
                start = self.consume_optional(
                    start,
                    args,
                    &pattern,
                    &option_indices,
                    &mut namespace,
                    &mut seen,
                    &mut extras,
                )?;
            }
        }
        let stop = self.consume_positionals(
            start,
            args,
            &pattern,
            &mut positionals_left,
            &mut namespace,
            &mut seen,
            &mut unrecognized,
            &mut command,
        )?;
        extras.extend(args[stop.min(args.len())..].iter().cloned());
        // 必須の設定が揃っているか。
        let mut required = Vec::new();
        for (index, option) in self.spec.options.iter().enumerate() {
            if option.required && !seen.iter().any(|name| name == option.dest) {
                required.push(self.action_name(index));
            }
        }
        if self.spec.subparsers && !seen.iter().any(|n| n == "command") {
            required.push("command".to_owned());
        }
        if !required.is_empty() {
            let message = cps(&format!(
                "the following arguments are required: {}",
                required.join(", ")
            ));
            return Err(self.error(&message));
        }
        extras.extend(unrecognized);
        Ok((namespace, extras, command))
    }

    #[allow(clippy::too_many_arguments)]
    fn consume_optional(
        &self,
        start: usize,
        args: &[Cps],
        pattern: &[char],
        option_indices: &HashMap<usize, OptionTuple>,
        namespace: &mut Namespace,
        seen: &mut Vec<String>,
        extras: &mut Vec<Cps>,
    ) -> Result<usize, Exit> {
        let tuple = option_indices[&start].clone();
        let mut action = tuple.action;
        let mut option_string = tuple.option_string;
        let mut explicit = tuple.explicit;
        let mut taken: Vec<(usize, Vec<Cps>)> = Vec::new();
        let stop;
        loop {
            let Some(index) = action else {
                extras.push(args[start].clone());
                return Ok(start + 1);
            };
            let takes_argument = matches!(
                self.spec.options[index].kind,
                OptKind::Store | OptKind::Append
            );
            if let Some(explicit_arg) = explicit.clone() {
                // 引数を取らない設定の数は 0、取る設定は 1。
                let count = usize::from(takes_argument);
                if count == 0 && option_string.get(1) != Some(&0x2d) && !explicit_arg.is_empty() {
                    taken.push((index, Vec::new()));
                    let next = vec![option_string[0], explicit_arg[0]];
                    let rest = explicit_arg[1..].to_vec();
                    let flags = self.flags();
                    if let Some((flag, found)) = flags.iter().find(|(flag, _)| flag == &next) {
                        option_string = flag.clone();
                        action = Some(*found);
                        explicit = if rest.is_empty() { None } else { Some(rest) };
                    } else {
                        let mut message = cps("ignored explicit argument ");
                        message.extend(repr(&explicit_arg));
                        return Err(self.argument_error(&self.action_name(index), &message));
                    }
                } else if count == 1 {
                    stop = start + 1;
                    taken.push((index, vec![explicit_arg]));
                    break;
                } else {
                    let mut message = cps("ignored explicit argument ");
                    message.extend(repr(&explicit_arg));
                    return Err(self.argument_error(&self.action_name(index), &message));
                }
            } else {
                let from = start + 1;
                if takes_argument {
                    if pattern.get(from) != Some(&'A') {
                        return Err(self.argument_error(
                            &self.action_name(index),
                            &cps("expected one argument"),
                        ));
                    }
                    stop = from + 1;
                    taken.push((index, vec![args[from].clone()]));
                } else {
                    stop = from;
                    taken.push((index, Vec::new()));
                }
                break;
            }
        }
        for (index, values) in taken {
            seen.push(self.spec.options[index].dest.to_owned());
            self.take_option(index, values, namespace)?;
        }
        Ok(stop)
    }

    #[allow(clippy::too_many_arguments)]
    fn consume_positionals(
        &self,
        start: usize,
        args: &[Cps],
        pattern: &[char],
        positionals_left: &mut bool,
        namespace: &mut Namespace,
        seen: &mut Vec<String>,
        unrecognized: &mut Vec<Cps>,
        command: &mut Option<Command>,
    ) -> Result<usize, Exit> {
        if !*positionals_left {
            return Ok(start);
        }
        // `PARSER` の nargs(`-*A[-AO]*`)。
        let selected = &pattern[start.min(pattern.len())..];
        let skip = selected.iter().take_while(|&&c| c == '-').count();
        if selected.get(skip) != Some(&'A') {
            return Ok(start);
        }
        let count = selected.len();
        *positionals_left = false;
        let values: Vec<Cps> = args[start..start + count].to_vec();
        seen.push("command".to_owned());
        *command = Some(self.take_subparsers(values, namespace, unrecognized)?);
        Ok(start + count)
    }

    fn take_subparsers(
        &self,
        values: Vec<Cps>,
        namespace: &mut Namespace,
        unrecognized: &mut Vec<Cps>,
    ) -> Result<Command, Exit> {
        let name = &values[0];
        let Some(position) = self.subs.iter().position(|s| cps(s.name) == *name) else {
            let mut message = cps("invalid choice: ");
            message.extend(repr(name));
            message.extend(cps(" (choose from "));
            for (i, s) in self.subs.iter().enumerate() {
                if i > 0 {
                    message.extend(cps(", "));
                }
                message.extend(repr(&cps(s.name)));
            }
            message.push(0x29);
            return Err(self.argument_error("command", &message));
        };
        let spec = &self.subs[position];
        let engine = Engine {
            spec,
            prog: format!("{} {}", self.prog, spec.name),
            names: Vec::new(),
            env: self.env,
            subs: &[],
        };
        let (sub_namespace, extras, _) = engine.parse_known(&values[1..])?;
        for (key, value) in sub_namespace.values {
            namespace.values.insert(key, value);
        }
        unrecognized.extend(extras);
        Ok(Command::ALL[position])
    }
}

/// 解析の結果。
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Parsed {
    pub command: Command,
    pub namespace: Namespace,
}

/// `parser.parse_args(sys.argv[1:])`。
pub fn parse_args(args: &[Cps], env: &ArgEnv) -> Result<Parsed, Exit> {
    let subs = subparsers();
    let top = top_spec();
    let names: Vec<&str> = subs.iter().map(|s| s.name).collect();
    let engine = Engine {
        spec: &top,
        prog: PROG.to_owned(),
        names,
        env,
        subs: &subs,
    };
    let (namespace, extras, command) = engine.parse_known(args)?;
    if !extras.is_empty() {
        let mut message = cps("unrecognized arguments: ");
        for (i, extra) in extras.iter().enumerate() {
            if i > 0 {
                message.push(0x20);
            }
            message.extend_from_slice(extra);
        }
        return Err(engine.error(&message));
    }
    let command = command.expect("必須の位置引数が揃っている");
    Ok(Parsed { command, namespace })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::commands::environment_guard::pystr::{
        decode_fs, encode_backslashreplace, encode_fs,
    };
    use serde_json::{Value, json};

    fn from_hex(text: &str) -> Vec<u8> {
        (0..text.len() / 2)
            .map(|i| u8::from_str_radix(&text[i * 2..i * 2 + 2], 16).unwrap())
            .collect()
    }

    fn typed(value: &ArgValue) -> Value {
        match value {
            ArgValue::Str(s) => json!({"t": "str", "v": s.as_codepoints()}),
            ArgValue::Int(i) => json!({"t": "int", "v": i.to_decimal(0).unwrap()}),
            ArgValue::EmptyList => json!({"t": "list", "v": []}),
        }
    }

    fn namespace_json(parsed: &Parsed) -> Value {
        let mut map = serde_json::Map::new();
        for (dest, value) in parsed.namespace.entries() {
            let typed_value = match value {
                NsValue::None => json!({"t": "none"}),
                NsValue::Value(v) => typed(v),
                NsValue::Many(items) => {
                    json!({"t": "list", "v": items.iter().map(typed).collect::<Vec<_>>()})
                }
                NsValue::Flag(b) => json!({"t": "bool", "v": b}),
            };
            map.insert((*dest).to_owned(), typed_value);
        }
        Value::Object(map)
    }

    fn expected_bytes(case: &Value, name: &str) -> Vec<u8> {
        match case[name].as_str() {
            Some(text) => text.as_bytes().to_vec(),
            None => from_hex(case[format!("{name}_hex")].as_str().unwrap()),
        }
    }

    fn env_of(case: &Value, name: &str) -> Option<Vec<u32>> {
        case[name].as_str().map(|hex| decode_fs(&from_hex(hex)))
    }

    #[test]
    fn argparse_cases_match_the_legacy_host_check() {
        let fixture: Value = serde_json::from_str(include_str!(
            "../../../../../ci/r4h_fixtures/args_cases.json"
        ))
        .expect("JSON");
        let cases = fixture["cases"].as_array().unwrap();
        assert!(cases.len() > 5000, "{}", cases.len());
        let (mut helps, mut usages, mut successes) = (0, 0, 0);
        for case in cases {
            let args: Vec<Cps> = case["args"]
                .as_array()
                .unwrap()
                .iter()
                .map(|hex| decode_fs(&from_hex(hex.as_str().unwrap())))
                .collect();
            let env = ArgEnv {
                columns: env_of(case, "columns"),
                lines: env_of(case, "lines"),
                terminal_columns: 80,
            };
            let label = format!("{} {} {}", case["args"], case["columns"], case["lines"]);
            match parse_args(&args, &env) {
                Ok(parsed) => {
                    successes += 1;
                    assert_eq!(case["exit"], Value::Null, "{label}");
                    assert_eq!(parsed.command.name(), case["command"], "{label}");
                    assert_eq!(namespace_json(&parsed), case["namespace"], "{label}");
                }
                Err(exit) => {
                    let (mut out, mut err) = (Vec::new(), Vec::new());
                    for (stream, text) in &exit.outputs {
                        match stream {
                            StreamKind::Stdout => out.extend_from_slice(text),
                            StreamKind::Stderr => err.extend_from_slice(text),
                        }
                    }
                    assert_eq!(
                        i64::from(exit.code),
                        case["exit"].as_i64().unwrap(),
                        "{label}"
                    );
                    if exit.kind == ExitKind::Help {
                        helps += 1;
                    } else {
                        usages += 1;
                    }
                    assert_eq!(
                        encode_fs(&out).unwrap(),
                        expected_bytes(case, "stdout"),
                        "{label}"
                    );
                    assert_eq!(
                        encode_backslashreplace(&err),
                        expected_bytes(case, "stderr"),
                        "{label}"
                    );
                }
            }
        }
        assert!(
            helps > 1700 && usages > 2000 && successes > 50,
            "{helps} {usages} {successes}"
        );
    }

    #[test]
    fn the_width_follows_shutil_get_terminal_size() {
        let env = |columns: Option<&str>, lines: Option<&str>, terminal: usize| ArgEnv {
            columns: columns.map(cps),
            lines: lines.map(cps),
            terminal_columns: terminal,
        };
        assert_eq!(env(None, None, 80).width(), 78);
        assert_eq!(env(Some("100"), None, 80).width(), 98);
        assert_eq!(env(Some("0"), None, 50).width(), 48);
        assert_eq!(env(Some("abc"), Some("10"), 50).width(), 48);
        assert_eq!(env(Some("40"), Some("0"), 50).width(), 38);
        // 端末の幅 0 は 0 のまま(3.10 の決まり)。
        assert_eq!(env(None, None, 0).width(), -2);
    }

    #[test]
    fn values_of_each_kind_are_kept() {
        let args: Vec<Cps> = [
            "proof-write",
            "--store=/s",
            "--identity",
            "{}",
            "--shape",
            "x",
            "--version-file",
            "/v",
            "--help-file",
            "/h",
            "--probe",
            "{}",
            "--plugin-version",
            "1",
            "--component-sha256",
            "c",
            "--policy-sha256",
            "p",
            "--init-evidence",
            "{}",
            "--public-name",
            "a",
            "--public-name=--",
            "--resolver-version",
            " ١ ",
        ]
        .iter()
        .map(|a| cps(a))
        .collect();
        let parsed = parse_args(&args, &ArgEnv::default()).unwrap();
        assert_eq!(parsed.command, Command::ProofWrite);
        assert_eq!(
            parsed.namespace.many("public_name"),
            &[
                ArgValue::Str(CodepointString::from("a")),
                ArgValue::EmptyList
            ]
        );
        assert_eq!(
            parsed.namespace.value("resolver_version"),
            Some(&ArgValue::Int(PyInt::from_i64(1)))
        );
        let args: Vec<Cps> = ["same", "--host", "/h", "--identity", "i", "--hash"]
            .iter()
            .map(|a| cps(a))
            .collect();
        let parsed = parse_args(&args, &ArgEnv::default()).unwrap();
        assert!(parsed.namespace.flag("hash"));
    }
}
