//! 旧版の `build_parser()`(implementer-choice.py:781-800)の `parse_args()`。本家 3.10.11 の `argparse.py` の分類と消費の
//! 順を写した。
//!
//! - 主の parser は `-h`・`--help` と、副の parser を選ぶ位置引数(`dest="command"`・必須)だけを持つ。位置引数の型は
//!   `(-*A[-AO]*)` なので、最初の値から後ろは全部、副の parser へ渡る(`--` も除かれずに残る)。
//! - どの parser も `allow_abbrev=False`。長い名前の省略形は受けない。`-hx` のような短い名前の束ねは残る。
//! - 誤りは、旧版の `Parser.error` が usage を出さずに `使い方の誤り: <文>`・終了 2 にする。
//! - 知らない名前と余った値は、副の parser の後で、主の parser が `unrecognized arguments` にする(主の分が先に並ぶ)。
//! - 値は文字列か、`--x=--` で `--` が除かれた空の list。
use super::pyjson::chars::{self, PyStr};
use super::text::lit;

/// 名前の値(`Namespace` の 1 つの属性)。文字列は、渡されたバイト列のまま持つ。
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Value {
    Str(Vec<u8>),
    /// `--x=--` の `[]`。
    EmptyList,
}

/// 3 つのコマンド。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Command {
    Status,
    Record,
    SecretSet,
}

/// 選択肢の並び(`add_parser` の順)。
pub const COMMANDS: [(&str, Command); 3] = [
    ("status", Command::Status),
    ("record", Command::Record),
    ("secret-set", Command::SecretSet),
];

/// 値を 1 つ取る名前と、必須か(`add_argument` の順)。
const STATUS: &[(&str, bool)] = &[
    ("--runner", false),
    ("--project", false),
    ("--launch", false),
    ("--secret-set-sha256", false),
];
const RECORD: &[(&str, bool)] = &[
    ("--choice", true),
    ("--expect-store-sha256", true),
    ("--project", false),
    ("--launch", false),
    ("--secret-set-sha256", false),
    ("--expect-tuple-sha256", false),
];
const SECRET_SET: &[(&str, bool)] = &[("--cwd", true)];

impl Command {
    pub fn options(self) -> &'static [(&'static str, bool)] {
        match self {
            Command::Status => STATUS,
            Command::Record => RECORD,
            Command::SecretSet => SECRET_SET,
        }
    }
}

/// 解析の結果(`argparse.Namespace`)。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Namespace {
    pub command: Command,
    values: Values,
}

impl Namespace {
    /// 与えられた値。同じ名前が重なれば、後の値。
    pub fn get(&self, option: &str) -> Option<&Value> {
        self.values
            .iter()
            .rev()
            .find(|(name, _)| *name == option)
            .map(|(_, value)| value)
    }

    /// 必須の名前の値(解析が通っていれば必ずある)。
    pub fn required(&self, option: &str) -> &Value {
        self.get(option).expect("必須の引数は解析が確かめた")
    }
}

/// 解析が値を返さずに終わる結果。
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Exit {
    /// `-h`・`--help`。None は主の parser。
    Help(Option<Command>),
    /// `error(message)`。
    Error(PyStr),
}

const DASH: u32 = b'-' as u32;
const HELP: [&str; 2] = ["-h", "--help"];

/// 名前の動作。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Action {
    Help,
    /// 値を 1 つ取る名前(`options` の番号)。
    Store(usize),
}

type Options = &'static [(&'static str, bool)];

fn lookup(options: Options, name: &[u32]) -> Option<Action> {
    if HELP.iter().any(|help| lit(help) == name) {
        return Some(Action::Help);
    }
    options
        .iter()
        .position(|(option, _)| lit(option) == name)
        .map(Action::Store)
}

/// `_parse_optional` が返す組。動作が無いのは、名前の形で未知の物。
#[derive(Clone, Debug)]
struct Optional {
    action: Option<Action>,
    option_string: PyStr,
    explicit: Option<PyStr>,
}

/// `_negative_number_matcher.match`(`^-\d+$|^-\d*\.\d+$`。`\d` は Unicode の 10 進の数字、`$` は最後の LF の前でも一致)。
pub fn negative_number_like(text: &[u32]) -> bool {
    let exact = |text: &[u32]| {
        if text.first() != Some(&DASH) {
            return false;
        }
        let rest = &text[1..];
        let digits = |part: &[u32]| {
            part.iter()
                .all(|&code| chars::decimal_value(code).is_some())
        };
        if !rest.is_empty() && digits(rest) {
            return true;
        }
        match rest.iter().position(|&code| code == u32::from(b'.')) {
            Some(dot) => digits(&rest[..dot]) && dot + 1 < rest.len() && digits(&rest[dot + 1..]),
            None => false,
        }
    };
    exact(text) || (text.last() == Some(&10) && exact(&text[..text.len() - 1]))
}

/// `_parse_optional`。名前でなければ None。
fn parse_optional(options: Options, arg: &[u32]) -> Option<Optional> {
    if arg.first() != Some(&DASH) {
        return None;
    }
    if let Some(action) = lookup(options, arg) {
        return Some(Optional {
            action: Some(action),
            option_string: arg.to_vec(),
            explicit: None,
        });
    }
    if arg.len() == 1 {
        return None;
    }
    if let Some(at) = arg.iter().position(|&code| code == u32::from(b'='))
        && let Some(action) = lookup(options, &arg[..at])
    {
        return Some(Optional {
            action: Some(action),
            option_string: arg[..at].to_vec(),
            explicit: Some(arg[at + 1..].to_vec()),
        });
    }
    // `_get_option_tuples`: `allow_abbrev=False` でも、短い名前の後ろに続く値(`-hx`)だけは当たる。
    if arg[1] != DASH && lit(HELP[0]) == arg[..2] {
        return Some(Optional {
            action: Some(Action::Help),
            option_string: arg[..2].to_vec(),
            explicit: Some(arg[2..].to_vec()),
        });
    }
    if negative_number_like(arg) || arg.contains(&u32::from(b' ')) {
        return None;
    }
    Some(Optional {
        action: None,
        option_string: arg.to_vec(),
        explicit: None,
    })
}

/// 分類の結果(`arg_strings_pattern` と `option_string_indices`)。
struct Pattern {
    kinds: Vec<u8>,
    optionals: Vec<Option<Optional>>,
}

fn classify(options: Options, argv: &[PyStr]) -> Pattern {
    let mut kinds = Vec::with_capacity(argv.len());
    let mut optionals = vec![None; argv.len()];
    let mut after_dashes = false;
    for (index, arg) in argv.iter().enumerate() {
        if after_dashes {
            kinds.push(b'A');
        } else if *arg == lit("--") {
            kinds.push(b'-');
            after_dashes = true;
        } else {
            optionals[index] = parse_optional(options, arg);
            kinds.push(if optionals[index].is_some() {
                b'O'
            } else {
                b'A'
            });
        }
    }
    Pattern { kinds, optionals }
}

fn argument_error(options: Options, action: Action, message: PyStr) -> Exit {
    let name = match action {
        Action::Help => HELP.join("/"),
        Action::Store(index) => options[index].0.to_owned(),
    };
    let mut text = lit(&format!("argument {name}: "));
    text.extend(message);
    Exit::Error(text)
}

/// `ignored explicit argument %r`。
fn ignored(value: &[u32]) -> PyStr {
    let mut message = lit("ignored explicit argument ");
    message.extend(chars::repr(value));
    message
}

/// `consume_optional`。値を `values` へ入れ、次に見る位置を返す。未知の名前は `extras` へ入れる。
fn consume_optional(
    options: Options,
    help: Option<Command>,
    argv: &[PyStr],
    pattern: &Pattern,
    start: usize,
    values: &mut Values,
    extras: &mut Vec<PyStr>,
) -> Result<usize, Exit> {
    let Optional {
        action,
        mut option_string,
        mut explicit,
    } = pattern.optionals[start].clone().expect("名前の位置");
    let Some(action) = action else {
        extras.push(argv[start].clone());
        return Ok(start + 1);
    };
    match action {
        Action::Help => {
            // 値を取らない。短い名前の束ねの続きは、短い名前として読む(知っているのは `-h` だけ)。
            while let Some(value) = explicit.take() {
                if option_string[1] == DASH || value.is_empty() || value[0] != u32::from(b'h') {
                    return Err(argument_error(options, action, ignored(&value)));
                }
                option_string = lit(HELP[0]);
                explicit = (value.len() > 1).then(|| value[1..].to_vec());
            }
            Err(Exit::Help(help))
        }
        Action::Store(index) => {
            let (value, next) = match explicit {
                Some(value) => (value, start + 1),
                None if pattern.kinds.get(start + 1) == Some(&b'A') => {
                    (argv[start + 1].clone(), start + 2)
                }
                None => {
                    return Err(argument_error(
                        options,
                        action,
                        lit("expected one argument"),
                    ));
                }
            };
            // `_get_values` は `--` を除く(`--x=--` だけで起きる)。
            let value = if value == lit("--") {
                Value::EmptyList
            } else {
                Value::Str(chars::to_os_bytes(&value).expect("引数は surrogateescape で戻せる"))
            };
            values.push((options[index].0, value));
            Ok(next)
        }
    }
}

/// 受け取った順の、鍵と値。
type Values = Vec<(&'static str, Value)>;

/// 副の parser の `parse_known_args`。値と、余った引数を返す。
fn parse_command(command: Command, argv: &[PyStr]) -> Result<(Values, Vec<PyStr>), Exit> {
    let options = command.options();
    let pattern = classify(options, argv);
    let mut values = Vec::new();
    let mut extras = Vec::new();
    let mut start = 0;
    while let Some(next) = (start..argv.len()).find(|&index| pattern.optionals[index].is_some()) {
        extras.extend(argv[start..next].iter().cloned());
        start = consume_optional(
            options,
            Some(command),
            argv,
            &pattern,
            next,
            &mut values,
            &mut extras,
        )?;
    }
    extras.extend(argv[start..].iter().cloned());
    let missing: Vec<&str> = options
        .iter()
        .filter(|(name, required)| *required && !values.iter().any(|(given, _)| given == name))
        .map(|(name, _)| *name)
        .collect();
    if !missing.is_empty() {
        return Err(required_error(&missing.join(", ")));
    }
    Ok((values, extras))
}

fn required_error(names: &str) -> Exit {
    Exit::Error(lit(&format!(
        "the following arguments are required: {names}"
    )))
}

/// `build_parser().parse_args(argv)`。
pub fn parse(argv: &[Vec<u8>]) -> Result<Namespace, Exit> {
    let argv: Vec<PyStr> = argv.iter().map(|arg| super::text::decode_os(arg)).collect();
    let pattern = classify(&[], &argv);
    let mut extras: Vec<PyStr> = Vec::new();
    let mut start = 0;
    // 位置引数(`-*A[-AO]*`)が当たる所まで、名前を消費する。
    while start < argv.len() && pattern.optionals[start].is_some() {
        start = consume_optional(
            &[],
            None,
            &argv,
            &pattern,
            start,
            &mut Vec::new(),
            &mut extras,
        )?;
    }
    let rest = &argv[start..];
    if !pattern.kinds[start..].contains(&b'A') {
        // 残りは無いか `--` だけ(`--` の後ろの名前は全部値になるので、名前は残らない)。
        return Err(required_error("command"));
    }
    let Some(&(_, command)) = COMMANDS.iter().find(|(name, _)| lit(name) == rest[0]) else {
        let mut message = lit("argument command: invalid choice: ");
        message.extend(chars::repr(&rest[0]));
        let names: Vec<String> = COMMANDS
            .iter()
            .map(|(name, _)| format!("'{name}'"))
            .collect();
        message.extend(lit(&format!(" (choose from {})", names.join(", "))));
        return Err(Exit::Error(message));
    };
    let (values, unknown) = parse_command(command, &rest[1..])?;
    extras.extend(unknown);
    if !extras.is_empty() {
        let mut message = lit("unrecognized arguments:");
        for extra in &extras {
            message.push(u32::from(b' '));
            message.extend_from_slice(extra);
        }
        return Err(Exit::Error(message));
    }
    Ok(Namespace { command, values })
}
