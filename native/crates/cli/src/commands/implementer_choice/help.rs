//! 旧版の parser の `--help` の文(本家 3.10.11 の `argparse.HelpFormatter`・`RawDescriptionHelpFormatter` と `textwrap`)。
//!
//! parser の形は固定なので、usage の部品と各引数の名前は `args.rs` の表から作る。幅の扱い(usage の折り返し・help の
//! 折り返し・help の位置)は `HelpFormatter` の計算をそのまま写した。
//! - 幅は `shutil.get_terminal_size().columns - 2`(`width` を受け取る。負の値もありうる)。
//! - 主の parser の説明文は `RawDescriptionHelpFormatter` なので折らない。副の parser に説明文は無い。
//! - help の文には、語の中で切れる `-`(英字 2 つの後で、後ろも英字 2 つ)が無い。長い語は `-` の後でも切れる。
use super::args::{COMMANDS, Command};

/// `prog`(旧版が固定で渡す)。
const PROG: &str = "implementer-choice.py";
/// `__doc__.split("\n\n")[0]`(PYTHONOPTIMIZE が 2 以上なら、旧版はここで止まる)。
pub const DOC: &str = "実装の担当の選択を利用者の設定に保存し、聞き直す時を決める補助(契約の正本は external-runners.md §12-10)。";
const HELP_OPTION: (&str, &str) = ("-h, --help", "show this help message and exit");
/// 字下げの幅(`indent_increment`)。
const INDENT: i128 = 2;

fn command_help(command: Command) -> &'static str {
    match command {
        Command::Status => "保存した選択を読む(--project などを付けると承認の記録と照らす)",
        Command::Record => "選択(と承認)を保存する",
        Command::SecretSet => "外部に見える機密ファイルの集合を出す",
    }
}

fn len(text: &str) -> i128 {
    text.chars().count() as i128
}

fn spaces(count: i128) -> String {
    " ".repeat(usize::try_from(count).unwrap_or(0))
}

/// 値の名前(`dest.upper()`)。
fn metavar(option: &str) -> String {
    option
        .trim_start_matches('-')
        .replace('-', "_")
        .to_uppercase()
}

/// 位置引数の名前(`{status,record,secret-set}`)。
fn choices() -> String {
    let names: Vec<&str> = COMMANDS.iter().map(|(name, _)| *name).collect();
    format!("{{{}}}", names.join(","))
}

/// `get_lines`。`prefix` があれば、1 行目は `usage: ` の後ろに続く(字下げを落とす)。
fn get_lines(
    parts: &[String],
    indent: i128,
    prefix: Option<i128>,
    text_width: i128,
) -> Vec<String> {
    let mut lines: Vec<String> = Vec::new();
    let mut line: Vec<&str> = Vec::new();
    let mut line_len = prefix.unwrap_or(indent) - 1;
    for part in parts {
        if line_len + 1 + len(part) > text_width && !line.is_empty() {
            lines.push(format!("{}{}", spaces(indent), line.join(" ")));
            line.clear();
            line_len = indent - 1;
        }
        line.push(part);
        line_len += len(part) + 1;
    }
    if !line.is_empty() {
        lines.push(format!("{}{}", spaces(indent), line.join(" ")));
    }
    if prefix.is_some()
        && let Some(first) = lines.first_mut()
    {
        *first = first.trim_start_matches(' ').to_owned();
    }
    lines
}

/// `_format_usage` の結果(`usage: …` と空行)。
fn usage_section(width: i128, prog: &str, optionals: &[String], positionals: &[String]) -> String {
    let prefix = "usage: ";
    let mut words = vec![prog.to_owned()];
    words.extend_from_slice(optionals);
    words.extend_from_slice(positionals);
    let usage = words.join(" ");
    if len(prefix) + len(&usage) <= width {
        return format!("{prefix}{usage}\n\n");
    }
    // `len(prefix) + len(prog) <= 0.75 * text_width`(整数の幅では、4 倍して比べても同じ)。
    let lines = if 4 * (len(prefix) + len(prog)) <= 3 * width {
        let indent = len(prefix) + len(prog) + 1;
        let mut first = vec![prog.to_owned()];
        first.extend_from_slice(optionals);
        let mut lines = get_lines(&first, indent, Some(len(prefix)), width);
        lines.extend(get_lines(positionals, indent, None, width));
        lines
    } else {
        let indent = len(prefix);
        let mut lines = vec![prog.to_owned()];
        let all = [optionals, positionals].concat();
        let joined = get_lines(&all, indent, None, width);
        if joined.len() > 1 {
            lines.extend(get_lines(optionals, indent, None, width));
            lines.extend(get_lines(positionals, indent, None, width));
        } else {
            lines.extend(joined);
        }
        lines
    };
    format!("{prefix}{}\n\n", lines.join("\n"))
}

/// 1 つの引数の行(字下げ・名前・help の文)。
struct Item {
    indent: i128,
    name: String,
    help: Option<&'static str>,
}

/// `HelpFormatter` の幅の計算(`_action_max_length` まで決まった後)。
struct Layout {
    help_position: i128,
    help_width: i128,
}

impl Layout {
    fn new(width: i128, items: &[Item]) -> Self {
        let max_help_position = 24.min((width - 20).max(INDENT * 2));
        // `add_argument` は、副の引数の名前も、節の字下げで数える。
        let longest = items
            .iter()
            .map(|item| len(&item.name) + INDENT)
            .max()
            .unwrap_or(0);
        let help_position = (longest + 2).min(max_help_position);
        Self {
            help_position,
            help_width: (width - help_position).max(11),
        }
    }

    /// `_format_action`。
    fn format(&self, item: &Item) -> String {
        let action_width = self.help_position - item.indent - 2;
        let Some(help) = item.help else {
            return format!("{}{}\n", spaces(item.indent), item.name);
        };
        let mut out = format!("{}{}", spaces(item.indent), item.name);
        let first = if len(&item.name) <= action_width {
            out.push_str(&spaces(action_width - len(&item.name) + 2));
            0
        } else {
            out.push('\n');
            self.help_position
        };
        for (index, line) in wrap(help, self.help_width).iter().enumerate() {
            let indent = if index == 0 {
                first
            } else {
                self.help_position
            };
            out.push_str(&format!("{}{line}\n", spaces(indent)));
        }
        out
    }
}

/// `format_help()`(`print_help` が書く文)。`command` が None なら主の parser。
pub fn help(width: i128, command: Option<Command>) -> String {
    let mut optionals = vec!["[-h]".to_owned()];
    let mut options = vec![Item {
        indent: INDENT,
        name: HELP_OPTION.0.to_owned(),
        help: Some(HELP_OPTION.1),
    }];
    let Some(command) = command else {
        let positionals = [choices(), "...".to_owned()];
        let mut subs = vec![Item {
            indent: INDENT,
            name: choices(),
            help: None,
        }];
        subs.extend(COMMANDS.iter().map(|(name, command)| Item {
            indent: INDENT * 2,
            name: (*name).to_owned(),
            help: Some(command_help(*command)),
        }));
        let count = subs.len();
        subs.append(&mut options);
        let layout = Layout::new(width, &subs);
        let usage = usage_section(width, PROG, &optionals, &positionals);
        let body = |items: &[Item]| {
            items
                .iter()
                .map(|item| layout.format(item))
                .collect::<String>()
        };
        return format!(
            "{usage}{DOC}\n\npositional arguments:\n{}\noptions:\n{}",
            body(&subs[..count]),
            body(&subs[count..])
        );
    };
    let name = COMMANDS
        .iter()
        .find(|(_, item)| *item == command)
        .map_or("", |(name, _)| *name);
    for (option, required) in command.options() {
        let value = metavar(option);
        // 必須の名前は角括弧が無いので、名前と値の名前が別の部品になる(argparse の振る舞いのまま)。
        if *required {
            optionals.extend([(*option).to_owned(), value.clone()]);
        } else {
            optionals.push(format!("[{option} {value}]"));
        }
        options.push(Item {
            indent: INDENT,
            name: format!("{option} {value}"),
            help: None,
        });
    }
    let layout = Layout::new(width, &options);
    let usage = usage_section(width, &format!("{PROG} {name}"), &optionals, &[]);
    let body: String = options.iter().map(|item| layout.format(item)).collect();
    format!("{usage}options:\n{body}")
}

/// `textwrap.wrap(text, width)`(字下げなし。文は空白 1 つずつで区切ってあり、前後に空白が無い)。
fn wrap(text: &str, width: i128) -> Vec<String> {
    let mut chunks: Vec<String> = Vec::new();
    for word in text.split(' ') {
        if !chunks.is_empty() {
            chunks.push(" ".to_owned());
        }
        chunks.push(word.to_owned());
    }
    chunks.reverse();
    let mut lines: Vec<String> = Vec::new();
    while !chunks.is_empty() {
        let mut current: Vec<String> = Vec::new();
        let mut current_len: i128 = 0;
        if chunks.last().is_some_and(|chunk| chunk == " ") && !lines.is_empty() {
            chunks.pop();
        }
        while let Some(chunk) = chunks.last() {
            let size = len(chunk);
            if current_len + size > width {
                break;
            }
            current_len += size;
            current.extend(chunks.pop());
        }
        if let Some(last) = chunks.last_mut()
            && len(last) > width
        {
            break_long_word(last, &mut current, current_len, width);
        }
        if current.last().is_some_and(|chunk| chunk == " ") {
            current.pop();
        }
        if !current.is_empty() {
            lines.push(current.concat());
        }
    }
    lines
}

/// `TextWrapper._handle_long_word`。
fn break_long_word(word: &mut String, current: &mut Vec<String>, current_len: i128, width: i128) {
    let space_left = if width < 1 { 1 } else { width - current_len };
    let chars: Vec<char> = word.chars().collect();
    let mut end = usize::try_from(space_left).unwrap_or(0).min(chars.len());
    if len(word) > space_left {
        // 最後の `-` の後で切る(その前に `-` でない字があるときだけ)。
        if let Some(hyphen) = chars[..end].iter().rposition(|&ch| ch == '-')
            && hyphen > 0
            && chars[..hyphen].iter().any(|&ch| ch != '-')
        {
            end = hyphen + 1;
        }
    }
    current.push(chars[..end].iter().collect());
    *word = chars[end..].iter().collect();
}
