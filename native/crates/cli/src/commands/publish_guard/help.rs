//! 旧版の parser の usage と help の文(本家 3.10.11 の `argparse.HelpFormatter` と `textwrap`)。
//!
//! parser の形は固定(publish-guard.py:301-313)なので、usage の部品と各引数の名前は定数で持つ。幅の扱い(usage の
//! 折り返し・説明文と help の折り返し・help の位置)は `HelpFormatter` の計算をそのまま写した。
//! - 幅は `shutil.get_terminal_size().columns - 2`(`width` を受け取る。負の値もありうる)。
//! - 説明文と help の文は、空白を 1 つに詰めてから `textwrap` で折る。`break_on_hyphens` が真なので、
//!   `Git-config` の `-` の後でも切れる。文は ASCII で `--` を含まない(em-dash の規則は当たらない)。

/// `prog`(`os.path.basename(sys.argv[0])`。旧スクリプトの固定名。2026-11-11 17:58 の決定)。
pub const PROG: &str = "publish-guard.py";

/// `_format_actions_usage(optionals)` を部品の正規表現(`\(.*?\)+(?=\s|$)|\[.*?\]+(?=\s|$)|\S+`)で分けたもの。
/// 角括弧の無い必須の引数は、名前と値の名前が別の部品になる(argparse の振る舞いのまま)。
const OPT_PARTS: [&str; 17] = [
    "[-h]",
    "--dir",
    "DIR",
    "--sha",
    "SHA",
    "--branch",
    "BRANCH",
    "[--repo REPO]",
    "[--base BASE]",
    "--config-digest",
    "CONFIG_DIGEST",
    "[--body-file BODY_FILE]",
    "[--title TITLE]",
    "[--gh GH]",
    "[--set-upstream]",
    "[--push-only]",
    "[--push-url-digest PUSH_URL_DIGEST]",
];

/// help の `options:` の各行の名前(`_format_action_invocation`)と help の文。
const ACTIONS: [(&str, Option<&str>); 13] = [
    ("-h, --help", Some("show this help message and exit")),
    ("--dir DIR", None),
    ("--sha SHA", None),
    ("--branch BRANCH", None),
    ("--repo REPO", None),
    ("--base BASE", None),
    ("--config-digest CONFIG_DIGEST", None),
    ("--body-file BODY_FILE", None),
    ("--title TITLE", None),
    ("--gh GH", None),
    ("--set-upstream", None),
    ("--push-only", None),
    ("--push-url-digest PUSH_URL_DIGEST", None),
];

/// `options` の節の字下げ(`indent_increment`)。
const INDENT: i128 = 2;

fn len(text: &str) -> i128 {
    text.chars().count() as i128
}

fn spaces(count: i128) -> String {
    " ".repeat(usize::try_from(count).unwrap_or(0))
}

/// `_format_usage` の結果(`usage: ...` と空行の 2 つの改行まで)。`text_width` は `width - 0`(根の節)。
fn usage_section(width: i128) -> String {
    let prefix = "usage: ";
    let usage = format!("{PROG} {}", OPT_PARTS.join(" "));
    let text_width = width;
    if len(prefix) + len(&usage) <= text_width {
        return format!("{prefix}{usage}\n\n");
    }
    let get_lines = |parts: &[&str], indent: &str, with_prefix: bool| -> Vec<String> {
        let mut lines: Vec<String> = Vec::new();
        let mut line: Vec<&str> = Vec::new();
        let mut line_len = if with_prefix {
            len(prefix) - 1
        } else {
            len(indent) - 1
        };
        for part in parts {
            if line_len + 1 + len(part) > text_width && !line.is_empty() {
                lines.push(format!("{indent}{}", line.join(" ")));
                line.clear();
                line_len = len(indent) - 1;
            }
            line.push(part);
            line_len += len(part) + 1;
        }
        if !line.is_empty() {
            lines.push(format!("{indent}{}", line.join(" ")));
        }
        if with_prefix && let Some(first) = lines.first_mut() {
            *first = first.chars().skip(indent.chars().count()).collect();
        }
        lines
    };
    // `len(prefix) + len(prog) <= 0.75 * text_width`(整数の text_width では、4 倍して比べても同じ)。
    let lines = if 4 * (len(prefix) + len(PROG)) <= 3 * text_width {
        let indent = spaces(len(prefix) + len(PROG) + 1);
        let mut parts = vec![PROG];
        parts.extend_from_slice(&OPT_PARTS);
        get_lines(&parts, &indent, true)
    } else {
        let indent = spaces(len(prefix));
        let mut lines = get_lines(&OPT_PARTS, &indent, false);
        if lines.len() > 1 {
            lines = get_lines(&OPT_PARTS, &indent, false);
        }
        let mut all = vec![PROG.to_owned()];
        all.extend(lines);
        all
    };
    format!("{prefix}{}\n\n", lines.join("\n"))
}

/// `format_help()` の最後の整え(3 つ以上の改行を 2 つにし、前後の改行を落として 1 つ足す)。
fn finish(help: &str) -> String {
    let mut out = String::with_capacity(help.len());
    let mut newlines = 0;
    for ch in help.chars() {
        if ch == '\n' {
            newlines += 1;
            continue;
        }
        if newlines > 0 {
            out.push_str(if newlines >= 3 {
                "\n\n"
            } else {
                &"\n\n"[..newlines]
            });
            newlines = 0;
        }
        out.push(ch);
    }
    if newlines > 0 {
        out.push_str(if newlines >= 3 {
            "\n\n"
        } else {
            &"\n\n"[..newlines]
        });
    }
    format!("{}\n", out.trim_matches('\n'))
}

/// `format_usage()`(`print_usage` が書く文)。
pub fn usage(width: i128) -> String {
    finish(&format!("\n{}\n", usage_section(width)))
}

/// `format_help()`(`print_help` が書く文)。`description` は `__doc__`(`PYTHONOPTIMIZE` が 2 以上なら None)。
pub fn help(width: i128, description: Option<&str>) -> String {
    let mut items = usage_section(width);
    if let Some(description) = description {
        // `_format_text`: 幅は `max(width - current_indent, 11)`。
        items.push_str(&fill(description, (width).max(11)));
        items.push_str("\n\n");
    }
    // 位置引数の節は空なので何も出さない。`options` の節。
    let max_help_position = 24.min((width - 20).max(INDENT * 2));
    let action_max_length = ACTIONS
        .iter()
        .map(|(name, _)| len(name) + INDENT)
        .max()
        .unwrap_or(0);
    let help_position = (action_max_length + 2).min(max_help_position);
    let help_width = (width - help_position).max(11);
    let action_width = help_position - INDENT - 2;
    let mut section = String::new();
    for (name, text) in ACTIONS {
        let Some(text) = text else {
            section.push_str(&format!("{}{name}\n", spaces(INDENT)));
            continue;
        };
        let indent_first = if len(name) <= action_width {
            section.push_str(&format!(
                "{}{name}{}  ",
                spaces(INDENT),
                spaces(action_width - len(name))
            ));
            0
        } else {
            section.push_str(&format!("{}{name}\n", spaces(INDENT)));
            help_position
        };
        let lines = wrap(&collapse(text), help_width);
        for (index, line) in lines.iter().enumerate() {
            let indent = if index == 0 {
                indent_first
            } else {
                help_position
            };
            section.push_str(&format!("{}{line}\n", spaces(indent)));
        }
    }
    items.push_str(&format!("\noptions:\n{section}\n"));
    finish(&format!("\n{items}\n"))
}

/// `_whitespace_matcher.sub(' ', text).strip()`(ASCII の `\s+` を 1 つの空白にし、前後の空白を落とす)。
fn collapse(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut space = false;
    for ch in text.chars() {
        if matches!(ch, ' ' | '\t' | '\n' | '\r' | '\x0b' | '\x0c') {
            space = true;
            continue;
        }
        if space && !out.is_empty() {
            out.push(' ');
        }
        space = false;
        out.push(ch);
    }
    out
}

/// `_fill_text`(`textwrap.fill(text, width)`。字下げは無い)。
fn fill(text: &str, width: i128) -> String {
    wrap(&collapse(text), width).join("\n")
}

/// `textwrap` の `letter`(`[^\d\W]`。ASCII では英字と `_`)。
fn letter(ch: Option<char>) -> bool {
    ch.is_some_and(|ch| ch.is_alphabetic() || ch == '_')
}

/// `TextWrapper._split`(`break_on_hyphens` が真の `wordsep_re`)。空白の連なりは 1 つの部品。語は、
/// `-(?: (?<=lt{2}-) | (?<=lt-lt-)) (?= lt -? lt)` に当たる `-` の後で分ける(後読みは文の全体で見る)。
fn split(text: &str) -> Vec<String> {
    let chars: Vec<char> = text.chars().collect();
    let at = |index: isize| -> Option<char> {
        usize::try_from(index)
            .ok()
            .and_then(|index| chars.get(index).copied())
    };
    let space = |ch: char| matches!(ch, ' ' | '\t' | '\n' | '\r' | '\x0b' | '\x0c');
    let mut chunks = Vec::new();
    let mut start = 0;
    while start < chars.len() {
        if space(chars[start]) {
            let mut end = start;
            while end < chars.len() && space(chars[end]) {
                end += 1;
            }
            chunks.push(chars[start..end].iter().collect());
            start = end;
            continue;
        }
        let mut end = start + 1;
        loop {
            if end >= chars.len() || space(chars[end]) {
                break;
            }
            let i = end as isize;
            if chars[end] == '-' {
                let behind = (letter(at(i - 2)) && letter(at(i - 1)))
                    || (letter(at(i - 3)) && at(i - 2) == Some('-') && letter(at(i - 1)));
                let ahead = letter(at(i + 1))
                    && (letter(at(i + 2)) || (at(i + 2) == Some('-') && letter(at(i + 3))));
                if behind && ahead {
                    end += 1;
                    break;
                }
            }
            end += 1;
        }
        chunks.push(chars[start..end].iter().collect());
        start = end;
    }
    chunks
}

/// `TextWrapper.wrap(text)`(字下げなし・`drop_whitespace`・`break_long_words`・`break_on_hyphens` が真)。
fn wrap(text: &str, width: i128) -> Vec<String> {
    let mut chunks = split(text);
    chunks.reverse();
    let mut lines: Vec<String> = Vec::new();
    while !chunks.is_empty() {
        let mut current: Vec<String> = Vec::new();
        let mut current_len: i128 = 0;
        if chunks.last().is_some_and(|chunk| chunk.trim().is_empty()) && !lines.is_empty() {
            chunks.pop();
        }
        while let Some(chunk) = chunks.last() {
            let size = len(chunk);
            if current_len + size <= width {
                current_len += size;
                current.push(chunks.pop().unwrap_or_default());
            } else {
                break;
            }
        }
        if chunks.last().is_some_and(|chunk| len(chunk) > width) {
            handle_long_word(&mut chunks, &mut current, current_len, width);
        }
        if current.last().is_some_and(|chunk| chunk.trim().is_empty()) {
            current.pop();
        }
        if !current.is_empty() {
            lines.push(current.concat());
        }
    }
    lines
}

/// `TextWrapper._handle_long_word`。
fn handle_long_word(
    chunks: &mut [String],
    current: &mut Vec<String>,
    current_len: i128,
    width: i128,
) {
    let space_left = if width < 1 { 1 } else { width - current_len };
    let Some(last) = chunks.last_mut() else {
        return;
    };
    let chars: Vec<char> = last.chars().collect();
    let mut end = usize::try_from(space_left).unwrap_or(0).min(chars.len());
    if len(last) > space_left {
        // 最後の `-` の後で切る(その前に `-` でない字があるときだけ)。
        if let Some(hyphen) = chars[..end].iter().rposition(|&ch| ch == '-')
            && hyphen > 0
            && chars[..hyphen].iter().any(|&ch| ch != '-')
        {
            end = hyphen + 1;
        }
    }
    current.push(chars[..end].iter().collect());
    *last = chars[end..].iter().collect();
}
