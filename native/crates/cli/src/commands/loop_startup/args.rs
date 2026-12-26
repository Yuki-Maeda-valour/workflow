//! `loop-startup.py` の Python 3.10 の argparse 相当。解析の順序・usage・help・端末の幅を旧版に合わせる。
//!
//! 型紙: `adopt_candidate/args.rs`(R4C。別の単位の非公開の部品。この単位の引数・文字列の型に合わせて作り直した)。
//! 引数は生バイトのまま持ち(surrogateescape)、出す文は文字番号の列で作る。
//! help と使い方の誤りは、書き出しの列(どの流れへ・何を)で返す。書き出しが失敗したときの例外のフレーム
//! (argparse の呼出履歴。使い方の誤りは、`ArgumentError` の処理中の例外を含む)も、一緒に返す。
use super::error::{Exc, Frame};
use super::resolve::PathArg;
use super::sources as src;
use crate::r4g_support::pyint;
use crate::r4g_support::python_io::Stream;
use crate::r4g_support::text::{PyText, decimal, decode, from_str, repr};

/// argparse の prog(旧スクリプトのファイル名)。
pub const PROG: &str = "loop-startup.py";
/// 旧版の `__doc__`(`description` になる)。
const DOC: &str = "Git を起動せず、現在の worktree と既存の中断印の場所を解決する。\n\n設定、include、中断したイテレーションの JSON/meta は読まない。返却値は現在の管理構造の\n観察であり、中断記録を信頼したり、同 UID の改竄を隔離する証明ではない。";

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Action {
    Help,
    Repo,
    StateBase,
    Bind,
    RejectInflight,
    ExpectTop,
    ExpectRepoAdmin,
    ExpectCommon,
    ExpectManagementSha256,
}

/// `_option_string_actions` の登録順。ambiguous の一覧と省略の判定がこの順に従う。
const OPTION_STRINGS: [(&[u8], Action); 10] = [
    (b"-h", Action::Help),
    (b"--help", Action::Help),
    (b"--repo", Action::Repo),
    (b"--state-base", Action::StateBase),
    (b"--bind", Action::Bind),
    (b"--reject-inflight", Action::RejectInflight),
    (b"--expect-top", Action::ExpectTop),
    (b"--expect-repo-admin", Action::ExpectRepoAdmin),
    (b"--expect-common", Action::ExpectCommon),
    (
        b"--expect-management-sha256",
        Action::ExpectManagementSha256,
    ),
];

impl Action {
    fn takes_value(self) -> bool {
        !matches!(self, Action::Help | Action::Bind | Action::RejectInflight)
    }

    /// `ArgumentError` の `argument_name`。
    fn display(self) -> &'static str {
        match self {
            Action::Help => "-h/--help",
            Action::Repo => "--repo",
            Action::StateBase => "--state-base",
            Action::Bind => "--bind",
            Action::RejectInflight => "--reject-inflight",
            Action::ExpectTop => "--expect-top",
            Action::ExpectRepoAdmin => "--expect-repo-admin",
            Action::ExpectCommon => "--expect-common",
            Action::ExpectManagementSha256 => "--expect-management-sha256",
        }
    }
}

/// 解析後の値。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Arguments {
    pub repo: PathArg,
    pub state_base: PathArg,
    pub bind: bool,
    pub reject_inflight: bool,
    pub expect_top: Option<PathArg>,
    pub expect_repo_admin: Option<PathArg>,
    pub expect_common: Option<PathArg>,
    pub expect_management_sha256: Option<PathArg>,
}

/// 書き出しが失敗したときの例外の作り方(argparse の呼出履歴)。
#[derive(Clone, Debug)]
pub struct Trace {
    /// 書き込みの呼出しから外側へ(内側から外側の順)。旧スクリプトの `main` の 1 つ手前まで。
    pub frames: Vec<Frame>,
    /// 例外の処理中に書いたときの、処理中の例外(`ArgumentError`)。
    pub context: Option<Exc>,
}

impl Trace {
    /// 書き込みの失敗(`io`)に、この呼出履歴と文脈を付ける。
    pub fn apply(&self, io: Exc) -> Exc {
        let mut exc = io.extend(&self.frames);
        if let Some(context) = &self.context {
            exc = exc.during(context.clone());
        }
        exc
    }
}

/// 1 回の `file.write(message)`。
#[derive(Clone, Debug)]
pub struct Write {
    pub stream: Stream,
    pub text: PyText,
    pub trace: Trace,
}

/// help か使い方の誤りで、`SystemExit(code)` になる。
#[derive(Clone, Debug)]
pub struct Exit {
    pub code: i32,
    pub writes: Vec<Write>,
}

// ---- 端末の幅 ----

/// `shutil.get_terminal_size()` の `COLUMNS` と `LINES` の読み方(`int(os.environ[name])`。0 以下・不正は端末への問い合わせへ進む)。
pub fn configured_dimension(value: Option<&[u8]>, max_digits: u64) -> Option<i64> {
    let text = decode(value?);
    let value = pyint::parse(&text, max_digits).ok()?;
    if value.negative || value.digits == "0" {
        return None;
    }
    Some(value.to_i64().unwrap_or(i64::MAX))
}

/// argparse が使う幅(端末の桁数 - 2)。端末の幅は、使うときだけ取る(端末の幅が 0 なら 0)。
pub fn layout_width(
    columns_env: Option<&[u8]>,
    max_digits: u64,
    terminal: impl FnOnce() -> usize,
) -> i64 {
    let columns = configured_dimension(columns_env, max_digits)
        .unwrap_or_else(|| i64::try_from(terminal()).unwrap_or(i64::MAX));
    columns.saturating_sub(2)
}

// ---- usage と help ----

fn char_len(text: &str) -> i64 {
    i64::try_from(text.chars().count()).unwrap_or(i64::MAX)
}

fn get_lines(parts: &[&str], indent: &str, prefix: Option<&str>, text_width: i64) -> Vec<String> {
    let mut lines = Vec::new();
    let mut line: Vec<&str> = Vec::new();
    let mut line_len = prefix.map_or(char_len(indent), char_len) - 1;
    for part in parts {
        if line_len + 1 + char_len(part) > text_width && !line.is_empty() {
            lines.push(format!("{indent}{}", line.join(" ")));
            line.clear();
            line_len = char_len(indent) - 1;
        }
        line.push(part);
        line_len += char_len(part) + 1;
    }
    if !line.is_empty() {
        lines.push(format!("{indent}{}", line.join(" ")));
    }
    if prefix.is_some() && !lines.is_empty() {
        let first = &mut lines[0];
        *first = first[indent.len()..].to_owned();
    }
    lines
}

/// `usage: …` の部品(`_format_usage` の `opt_parts`)。
const OPT_PARTS: [&str; 11] = [
    "[-h]",
    "--repo",
    "REPO",
    "--state-base",
    "STATE_BASE",
    "[--bind]",
    "[--reject-inflight]",
    "[--expect-top EXPECT_TOP]",
    "[--expect-repo-admin EXPECT_REPO_ADMIN]",
    "[--expect-common EXPECT_COMMON]",
    "[--expect-management-sha256 EXPECT_MANAGEMENT_SHA256]",
];

pub fn usage(width: i64) -> String {
    const PREFIX: &str = "usage: ";
    let opt_parts = OPT_PARTS;
    let text = format!("{PROG} {}", opt_parts.join(" "));
    let text_width = width.max(11);
    let body = if char_len(PREFIX) + char_len(&text) > text_width {
        let prog_len = char_len(PROG);
        let prefix_len = char_len(PREFIX);
        let lines = if (prefix_len + prog_len) * 4 <= text_width * 3 {
            let indent = " ".repeat((prefix_len + prog_len + 1) as usize);
            let with_prog = [&[PROG][..], &opt_parts[..]].concat();
            get_lines(&with_prog, &indent, Some(PREFIX), text_width)
        } else {
            let indent = " ".repeat(PREFIX.len());
            let lines = get_lines(&opt_parts, &indent, None, text_width);
            [vec![PROG.to_owned()], lines].concat()
        };
        lines.join("\n")
    } else {
        text
    };
    format!("{PREFIX}{body}\n")
}

/// `textwrap.wrap(text, width)`(3.10)。`text` は、空白の並びを 1 つの ` ` にして前後を削った文(argparse が先にそうする)で、
/// 語の中に `-` が無いので、塊は「語」と「空白 1 つ」が交互に並ぶだけになる。`_wrap_chunks` と `_handle_long_word` と同じ順に詰める
/// (行より長い語は、今の行の残りを埋めてから切る。幅は 11 以上なので、`width < 1` の枝は要らない)。
fn wrap_words(text: &str, width: i64) -> Vec<String> {
    let width = width.max(1) as usize;
    let mut chunks: std::collections::VecDeque<Vec<char>> = std::collections::VecDeque::new();
    for (index, word) in text.split(' ').enumerate() {
        if index > 0 {
            chunks.push_back(vec![' ']);
        }
        if !word.is_empty() {
            chunks.push_back(word.chars().collect());
        }
    }
    let mut lines: Vec<String> = Vec::new();
    while !chunks.is_empty() {
        let mut line: Vec<Vec<char>> = Vec::new();
        let mut length = 0usize;
        // 行の最初が空白なら捨てる(文の先頭だけは捨てない)。
        if !lines.is_empty() && chunks.front().is_some_and(|c| c.iter().all(|x| *x == ' ')) {
            chunks.pop_front();
        }
        while let Some(next) = chunks.front() {
            if length + next.len() <= width {
                length += next.len();
                line.push(chunks.pop_front().unwrap());
            } else {
                break;
            }
        }
        // 行が埋まり、次の塊がどの行にも収まらない(幅より長い)なら、今の行の残りを埋めて切る。
        if chunks.front().is_some_and(|c| c.len() > width) {
            let room = width - length;
            let long = chunks.front_mut().unwrap();
            let rest = long.split_off(room.min(long.len()));
            let head = std::mem::replace(long, rest);
            line.push(head);
            length = line.iter().map(Vec::len).sum();
        }
        // 行の最後が空白なら捨てる。
        if line.last().is_some_and(|c| c.iter().all(|x| *x == ' ')) {
            line.pop();
        }
        let _ = length;
        if !line.is_empty() {
            lines.push(line.into_iter().flatten().collect());
        }
    }
    lines
}

/// 旧版の `format_help()`。`description` が偽なら、`__doc__` が無い場合(`PYTHONOPTIMIZE=2` 以上)の help になる。
pub fn help_text(width: i64, description: bool) -> String {
    let text_width = width.max(11);
    let max_help_position = 24.min((width - 20).max(4));
    // 最長の呼出し表記 `--expect-management-sha256 EXPECT_MANAGEMENT_SHA256`(51)+ 字下げ 2 は、いつも最大の位置を超える。
    let help_position = (51 + 2).min(max_help_position);
    let help_width = (width - help_position).max(11);
    let action_width = help_position - 4;
    let pad = |n: i64| " ".repeat(n.max(0) as usize);

    let mut text = usage(width);
    text.push('\n');
    if description {
        let normalized = DOC.split_ascii_whitespace().collect::<Vec<_>>().join(" ");
        text.push_str(&wrap_words(&normalized, text_width).join("\n"));
        text.push_str("\n\n");
    }
    text.push_str("options:\n");
    let help_lines = wrap_words("show this help message and exit", help_width);
    let header = "-h, --help";
    if char_len(header) <= action_width {
        text.push_str(&format!(
            "  {header}{}  {}\n",
            pad(action_width - char_len(header)),
            help_lines[0]
        ));
    } else {
        text.push_str(&format!(
            "  {header}\n{}{}\n",
            pad(help_position),
            help_lines[0]
        ));
    }
    for line in &help_lines[1..] {
        text.push_str(&format!("{}{line}\n", pad(help_position)));
    }
    text.push_str("  --repo REPO\n  --state-base STATE_BASE\n  --bind\n  --reject-inflight\n");
    text.push_str("  --expect-top EXPECT_TOP\n  --expect-repo-admin EXPECT_REPO_ADMIN\n");
    text.push_str("  --expect-common EXPECT_COMMON\n");
    text.push_str("  --expect-management-sha256 EXPECT_MANAGEMENT_SHA256\n");
    text
}

// ---- 失敗の出し方 ----

/// `parser.error(message)`: usage を標準エラーへ、続けて `prog: error: メッセージ`。終了コード 2。
/// `site` は、`error` を呼んだ所のフレーム(内側から外側の順。`error` の 1 つ外側から)。
fn error(width: i64, message: &PyText, site: Vec<Frame>, context: Option<Exc>) -> Exit {
    let first = Trace {
        frames: [
            vec![
                src::ARG_PRINT_MESSAGE_2573,
                src::ARG_PRINT_USAGE_2562,
                src::ARG_ERROR_2592,
            ],
            site.clone(),
        ]
        .concat(),
        context: context.clone(),
    };
    let second = Trace {
        frames: [
            vec![
                src::ARG_PRINT_MESSAGE_2573,
                src::ARG_EXIT_2580,
                src::ARG_ERROR_2594,
            ],
            site,
        ]
        .concat(),
        context,
    };
    let mut line = from_str(&format!("{PROG}: error: "));
    line.extend_from_slice(message);
    line.push(10);
    Exit {
        code: 2,
        writes: vec![
            Write {
                stream: Stream::Stderr,
                text: from_str(&usage(width)),
                trace: first,
            },
            Write {
                stream: Stream::Stderr,
                text: line,
                trace: second,
            },
        ],
    }
}

/// `ArgumentError` を `parse_known_args` が捕まえて `self.error(str(err))` を呼ぶ(呼出履歴は 1869)。
fn argument_error(width: i64, action: Action, message: &[u32], raise_site: Frame) -> Exit {
    let mut text = from_str(&format!("argument {}: ", action.display()));
    text.extend_from_slice(message);
    let cause = Exc::argument_error(text.clone())
        .push(raise_site)
        .push(src::ARG_PARSE_KNOWN_BODY_2079)
        .push(src::ARG_PARSE_KNOWN_1866);
    // `raise_site` は `consume_optional`(1987・2001)か `_match_argument` の内側(2174)。
    let cause = if raise_site == src::ARG_MATCH_2174 {
        // `_match_argument` の 2174 は、`consume_optional` の 2009 から呼ばれる。
        let mut cause = cause;
        cause.frames.insert(1, src::ARG_CONSUME_2009);
        cause
    } else {
        cause
    };
    error(
        width,
        &text,
        vec![src::ARG_PARSE_KNOWN_1869, src::ARG_PARSE_ARGS_1833],
        Some(cause),
    )
}

fn help_exit(width: i64, description: bool) -> Exit {
    Exit {
        code: 0,
        writes: vec![Write {
            stream: Stream::Stdout,
            text: from_str(&help_text(width, description)),
            trace: Trace {
                frames: vec![
                    src::ARG_PRINT_MESSAGE_2573,
                    src::ARG_PRINT_HELP_2567,
                    src::ARG_HELP_CALL_1106,
                    src::ARG_TAKE_ACTION_1943,
                    src::ARG_CONSUME_2019,
                    src::ARG_PARSE_KNOWN_BODY_2079,
                    src::ARG_PARSE_KNOWN_1866,
                    src::ARG_PARSE_ARGS_1833,
                ],
                context: None,
            },
        }],
    }
}

// ---- 解析 ----

fn negative_number(bytes: &[u8]) -> bool {
    // Python の正規表現の `$` は末尾の LF 1 個の直前にも一致する。判定だけで外す。
    let bytes = bytes.strip_suffix(b"\n").unwrap_or(bytes);
    let Ok(text) = std::str::from_utf8(bytes) else {
        return false;
    };
    let Some(rest) = text.strip_prefix('-') else {
        return false;
    };
    let digit = |c: char| decimal(c as u32).is_some();
    if let Some((left, right)) = rest.split_once('.') {
        left.chars().all(digit) && !right.is_empty() && right.chars().all(digit)
    } else {
        !rest.is_empty() && rest.chars().all(digit)
    }
}

/// `_parse_optional` の結果。`action` が None なら未知のオプション。
#[derive(Clone)]
struct OptionTuple {
    action: Option<Action>,
    option_string: Vec<u8>,
    explicit: Option<Vec<u8>>,
}

fn exact(option: &[u8]) -> Option<Action> {
    OPTION_STRINGS
        .iter()
        .find(|(name, _)| *name == option)
        .map(|(_, action)| *action)
}

fn option_tuples(arg: &[u8]) -> Vec<OptionTuple> {
    let mut result = Vec::new();
    if arg.len() >= 2 && arg[1] == b'-' {
        let (prefix, explicit) = match arg.iter().position(|&byte| byte == b'=') {
            Some(at) => (&arg[..at], Some(arg[at + 1..].to_vec())),
            None => (arg, None),
        };
        for (name, action) in OPTION_STRINGS {
            if name.starts_with(prefix) {
                result.push(OptionTuple {
                    action: Some(action),
                    option_string: name.to_vec(),
                    explicit: explicit.clone(),
                });
            }
        }
    } else if arg.len() >= 2 {
        // 先頭 2 文字(`-` と 1 文字)が `-h` のときだけ、短い指定として一致する。
        for (name, action) in OPTION_STRINGS {
            if arg.starts_with(b"-h") && name == b"-h" {
                result.push(OptionTuple {
                    action: Some(action),
                    option_string: name.to_vec(),
                    explicit: Some(arg[2..].to_vec()),
                });
            } else if name.starts_with(arg) {
                result.push(OptionTuple {
                    action: Some(action),
                    option_string: name.to_vec(),
                    explicit: None,
                });
            }
        }
    }
    result
}

fn parse_optional(arg: &[u8], width: i64) -> Result<Option<OptionTuple>, Exit> {
    if arg.is_empty() || arg[0] != b'-' {
        return Ok(None);
    }
    if let Some(action) = exact(arg) {
        return Ok(Some(OptionTuple {
            action: Some(action),
            option_string: arg.to_vec(),
            explicit: None,
        }));
    }
    if arg.len() == 1 {
        return Ok(None);
    }
    if let Some(at) = arg.iter().position(|&byte| byte == b'=')
        && let Some(action) = exact(&arg[..at])
    {
        return Ok(Some(OptionTuple {
            action: Some(action),
            option_string: arg[..at].to_vec(),
            explicit: Some(arg[at + 1..].to_vec()),
        }));
    }
    let mut tuples = option_tuples(arg);
    if tuples.len() > 1 {
        let joined = tuples
            .iter()
            .map(|tuple| tuple.option_string.as_slice())
            .collect::<Vec<_>>()
            .join(&b", "[..]);
        let mut message = from_str("ambiguous option: ");
        message.extend(decode(arg));
        message.extend(from_str(" could match "));
        message.extend(decode(&joined));
        return Err(error(
            width,
            &message,
            vec![
                src::ARG_PARSE_OPTIONAL_2230,
                src::ARG_PARSE_KNOWN_BODY_1910,
                src::ARG_PARSE_KNOWN_1866,
                src::ARG_PARSE_ARGS_1833,
            ],
            None,
        ));
    }
    if let Some(tuple) = tuples.pop() {
        return Ok(Some(tuple));
    }
    if negative_number(arg) || arg.contains(&b' ') {
        return Ok(None);
    }
    Ok(Some(OptionTuple {
        action: None,
        option_string: arg.to_vec(),
        explicit: None,
    }))
}

struct Parser<'a> {
    args: Vec<&'a [u8]>,
    pattern: Vec<u8>,
    options: std::collections::BTreeMap<usize, OptionTuple>,
    width: i64,
    description: bool,
    extras: Vec<&'a [u8]>,
    repo: Option<PathArg>,
    state_base: Option<PathArg>,
    bind: bool,
    reject_inflight: bool,
    expect_top: Option<PathArg>,
    expect_repo_admin: Option<PathArg>,
    expect_common: Option<PathArg>,
    expect_management_sha256: Option<PathArg>,
}

impl<'a> Parser<'a> {
    /// `_get_values`: 先頭の `--` を 1 個だけ除き、1 個残れば文字列、0 個なら空のリスト。
    fn values(strings: &[&[u8]]) -> PathArg {
        let mut strings = strings.to_vec();
        if let Some(at) = strings.iter().position(|value| *value == b"--") {
            strings.remove(at);
        }
        match strings.as_slice() {
            [one] => PathArg::Text(one.to_vec()),
            _ => PathArg::EmptyList,
        }
    }

    fn store(&mut self, action: Action, value: PathArg) {
        match action {
            Action::Repo => self.repo = Some(value),
            Action::StateBase => self.state_base = Some(value),
            Action::ExpectTop => self.expect_top = Some(value),
            Action::ExpectRepoAdmin => self.expect_repo_admin = Some(value),
            Action::ExpectCommon => self.expect_common = Some(value),
            Action::ExpectManagementSha256 => self.expect_management_sha256 = Some(value),
            Action::Help | Action::Bind | Action::RejectInflight => {}
        }
    }

    fn consume_optional(&mut self, start: usize) -> Result<usize, Exit> {
        let OptionTuple {
            mut action,
            mut option_string,
            mut explicit,
        } = self.options[&start].clone();
        // (動作, 引数) の順。help は取った時点で終了するので、最初の help だけ意味を持つ。
        let mut taken: Vec<(Action, Vec<&'a [u8]>)> = Vec::new();
        let stop;
        loop {
            let Some(current) = action else {
                self.extras.push(self.args[start]);
                return Ok(start + 1);
            };
            if let Some(value) = explicit.clone() {
                let count = usize::from(current.takes_value());
                if count == 0 && option_string[1] != b'-' && !value.is_empty() {
                    taken.push((current, Vec::new()));
                    if value[0] == b'h' {
                        action = Some(Action::Help);
                        option_string = b"-h".to_vec();
                        explicit = (value.len() > 1).then(|| value[1..].to_vec());
                    } else {
                        return Err(argument_error(
                            self.width,
                            current,
                            &ignored_explicit(&value),
                            src::ARG_CONSUME_1987,
                        ));
                    }
                } else if count == 1 {
                    stop = start + 1;
                    self.store(current, Self::values(&[value.as_slice()]));
                    // 明示値の取り込みは動作の実行順に影響しないので、すぐ保存してよい。
                    break;
                } else {
                    return Err(argument_error(
                        self.width,
                        current,
                        &ignored_explicit(&value),
                        src::ARG_CONSUME_2001,
                    ));
                }
            } else {
                let from = start + 1;
                let count = if current.takes_value() {
                    if self.pattern.get(from) == Some(&b'A') {
                        1
                    } else {
                        return Err(argument_error(
                            self.width,
                            current,
                            &from_str("expected one argument"),
                            src::ARG_MATCH_2174,
                        ));
                    }
                } else {
                    0
                };
                stop = from + count;
                taken.push((current, self.args[from..stop].to_vec()));
                break;
            }
        }
        for (action, strings) in taken {
            match action {
                Action::Help => return Err(help_exit(self.width, self.description)),
                Action::Bind => self.bind = true,
                Action::RejectInflight => self.reject_inflight = true,
                _ => {
                    let value = Self::values(&strings);
                    self.store(action, value);
                }
            }
        }
        Ok(stop)
    }
}

/// `ignored explicit argument %r`。
fn ignored_explicit(value: &[u8]) -> PyText {
    let mut message = from_str("ignored explicit argument ");
    message.extend(repr(&decode(value)));
    message
}

/// 旧 `parser.parse_args()` と同じ結果・同じ失敗の出力にする。`description` は help に説明の段落を出すか。
pub fn parse(args: &[Vec<u8>], width: i64, description: bool) -> Result<Arguments, Exit> {
    let strings: Vec<&[u8]> = args.iter().map(Vec::as_slice).collect();
    let mut pattern = Vec::new();
    let mut options = std::collections::BTreeMap::new();
    let mut separated = false;
    for (index, value) in strings.iter().enumerate() {
        if separated {
            pattern.push(b'A');
        } else if *value == b"--" {
            pattern.push(b'-');
            separated = true;
        } else if let Some(tuple) = parse_optional(value, width)? {
            options.insert(index, tuple);
            pattern.push(b'O');
        } else {
            pattern.push(b'A');
        }
    }
    let mut parser = Parser {
        args: strings.clone(),
        pattern,
        options,
        width,
        description,
        extras: Vec::new(),
        repo: None,
        state_base: None,
        bind: false,
        reject_inflight: false,
        expect_top: None,
        expect_repo_admin: None,
        expect_common: None,
        expect_management_sha256: None,
    };
    let last_option = parser.options.keys().next_back().copied();
    let mut start = 0usize;
    if let Some(last) = last_option {
        while start <= last {
            let next = *parser.options.range(start..).next().unwrap().0;
            // 位置引数が無いので、位置引数を食べる段は何も食べない。
            if !parser.options.contains_key(&start) {
                let skipped = parser.args[start..next].to_vec();
                parser.extras.extend(skipped);
                start = next;
            }
            start = parser.consume_optional(start)?;
        }
    }
    let rest = parser.args[start..].to_vec();
    parser.extras.extend(rest);

    let mut missing: Vec<&str> = Vec::new();
    if parser.repo.is_none() {
        missing.push("--repo");
    }
    if parser.state_base.is_none() {
        missing.push("--state-base");
    }
    if !missing.is_empty() {
        return Err(error(
            width,
            &from_str(&format!(
                "the following arguments are required: {}",
                missing.join(", ")
            )),
            vec![
                src::ARG_PARSE_KNOWN_BODY_2107,
                src::ARG_PARSE_KNOWN_1866,
                src::ARG_PARSE_ARGS_1833,
            ],
            None,
        ));
    }
    if !parser.extras.is_empty() {
        let mut message = from_str("unrecognized arguments: ");
        for (index, extra) in parser.extras.iter().enumerate() {
            if index > 0 {
                message.push(32);
            }
            message.extend(decode(extra));
        }
        return Err(error(width, &message, vec![src::ARG_PARSE_ARGS_1836], None));
    }
    Ok(Arguments {
        repo: parser.repo.unwrap(),
        state_base: parser.state_base.unwrap(),
        bind: parser.bind,
        reject_inflight: parser.reject_inflight,
        expect_top: parser.expect_top,
        expect_repo_admin: parser.expect_repo_admin,
        expect_common: parser.expect_common,
        expect_management_sha256: parser.expect_management_sha256,
    })
}

#[cfg(test)]
mod tests;
