//! 旧版の parser(publish-guard.py:301-313)の `parse_args()`。本家 3.10.11 の `argparse.py` の分類と消費の順を写した。
//!
//! 文字は符号位置の列(`PyStr`。引数は surrogateescape で復号したもの)で扱う。
//! - 分類(`_parse_known_args` の最初の for。1880-1916 行): `--` の後は全部が値。ほかは `_parse_optional` で名前か値かを
//!   決める。前方一致が 2 つ以上なら、その場で `ambiguous option` の `error()`。
//! - 消費(`consume_optional`。1949-2023 行): 値を 1 つ取る名前は、`=` で付けた値か、次の値を取る。値を取らない名前に
//!   `=` で付けた値は `ignored explicit argument`。短い名前の束ね(`-hb`)は、続きを短い名前として読む。
//!   `-h` を消費した時点で help を出して終わる。
//! - 必須の引数の欠け(2107 行)の後に、残った引数の `unrecognized arguments`(1836 行)。
//! - 値は文字列か、`=--` で `--` が除かれた空の list(`_get_values` の 2433-2436 行と 2479-2482 行)。
use super::pyjson::chars::{self, PyStr};
use super::text::lit;
use super::traceback::{Cause, ErrorOrigin};

/// 名前の値(`Namespace` の 1 つの属性)。
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Value {
    Str(PyStr),
    /// `--x=--` の `[]`(`_get_values` が `--` を除いた空の list)。
    EmptyList,
}

/// 値の行き先。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Dest {
    Help,
    Dir,
    Sha,
    Branch,
    Repo,
    Base,
    ConfigDigest,
    BodyFile,
    Title,
    Gh,
    SetUpstream,
    PushOnly,
    PushUrlDigest,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Kind {
    Help,
    Store,
    StoreTrue,
}

struct Action {
    options: &'static [&'static str],
    dest: Dest,
    kind: Kind,
    required: bool,
}

const fn action(
    options: &'static [&'static str],
    dest: Dest,
    kind: Kind,
    required: bool,
) -> Action {
    Action {
        options,
        dest,
        kind,
        required,
    }
}

/// `parser._actions` の並び(足した順)。
const ACTIONS: [Action; 13] = [
    action(&["-h", "--help"], Dest::Help, Kind::Help, false),
    action(&["--dir"], Dest::Dir, Kind::Store, true),
    action(&["--sha"], Dest::Sha, Kind::Store, true),
    action(&["--branch"], Dest::Branch, Kind::Store, true),
    action(&["--repo"], Dest::Repo, Kind::Store, false),
    action(&["--base"], Dest::Base, Kind::Store, false),
    action(&["--config-digest"], Dest::ConfigDigest, Kind::Store, true),
    action(&["--body-file"], Dest::BodyFile, Kind::Store, false),
    action(&["--title"], Dest::Title, Kind::Store, false),
    action(&["--gh"], Dest::Gh, Kind::Store, false),
    action(
        &["--set-upstream"],
        Dest::SetUpstream,
        Kind::StoreTrue,
        false,
    ),
    action(&["--push-only"], Dest::PushOnly, Kind::StoreTrue, false),
    action(
        &["--push-url-digest"],
        Dest::PushUrlDigest,
        Kind::Store,
        false,
    ),
];

/// `parser._option_string_actions` の並び(dict の挿入の順)と、その動作の番号。
fn option_strings() -> impl Iterator<Item = (&'static str, usize)> {
    ACTIONS
        .iter()
        .enumerate()
        .flat_map(|(index, action)| action.options.iter().map(move |name| (*name, index)))
}

fn lookup(name: &[u32]) -> Option<usize> {
    option_strings()
        .find(|(option, _)| lit(option) == name)
        .map(|(_, index)| index)
}

/// `_get_action_name`(`'/'.join(option_strings)`)。
fn action_name(index: usize) -> String {
    ACTIONS[index].options.join("/")
}

/// 解析の結果(`argparse.Namespace`)。値を取る名前で、与えられず既定が None のものは None。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Namespace {
    pub dir: Option<Value>,
    pub sha: Option<Value>,
    pub branch: Option<Value>,
    pub repo: Option<Value>,
    pub base: Option<Value>,
    pub config_digest: Option<Value>,
    pub body_file: Option<Value>,
    pub title: Option<Value>,
    pub gh: Option<Value>,
    pub set_upstream: bool,
    pub push_only: bool,
    pub push_url_digest: Option<Value>,
}

impl Default for Namespace {
    fn default() -> Self {
        Self {
            dir: None,
            sha: None,
            branch: None,
            repo: None,
            base: None,
            config_digest: None,
            body_file: None,
            title: None,
            // `parser.add_argument("--gh", default="gh")`。
            gh: Some(Value::Str(lit("gh"))),
            set_upstream: false,
            push_only: false,
            push_url_digest: None,
        }
    }
}

impl Namespace {
    fn store(&mut self, dest: Dest, value: Value) {
        let slot = match dest {
            Dest::Dir => &mut self.dir,
            Dest::Sha => &mut self.sha,
            Dest::Branch => &mut self.branch,
            Dest::Repo => &mut self.repo,
            Dest::Base => &mut self.base,
            Dest::ConfigDigest => &mut self.config_digest,
            Dest::BodyFile => &mut self.body_file,
            Dest::Title => &mut self.title,
            Dest::Gh => &mut self.gh,
            Dest::PushUrlDigest => &mut self.push_url_digest,
            Dest::Help | Dest::SetUpstream | Dest::PushOnly => return,
        };
        *slot = Some(value);
    }

    fn store_true(&mut self, dest: Dest) {
        match dest {
            Dest::SetUpstream => self.set_upstream = true,
            Dest::PushOnly => self.push_only = true,
            _ => {}
        }
    }
}

/// 解析が終わらずに終わる結果。
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Exit {
    /// `-h`・`--help`(`print_help()` の後に `exit()`)。
    Help,
    /// `error(message)`。`argument` は、捕まえた `ArgumentError` の投げた所(`ErrorOrigin::Argument` のときだけ)。
    Error {
        message: PyStr,
        origin: ErrorOrigin,
        argument: Option<Cause>,
    },
}

fn error(message: PyStr, origin: ErrorOrigin) -> Exit {
    Exit::Error {
        message,
        origin,
        argument: None,
    }
}

/// `ArgumentError(action, message)` を `parse_known_args` が捕まえて `error(str(err))` にしたもの。
fn argument_error(index: usize, message: PyStr, cause: Cause) -> Exit {
    let mut text = lit(&format!("argument {}: ", action_name(index)));
    text.extend(message);
    Exit::Error {
        message: text,
        origin: ErrorOrigin::Argument,
        argument: Some(cause),
    }
}

/// `_parse_optional` が返す組(動作の番号・名前・`=` で付けた値)。動作が無いのは、名前の形で未知の物。
#[derive(Clone, Debug)]
struct Optional {
    action: Option<usize>,
    option_string: PyStr,
    explicit: Option<PyStr>,
}

fn starts_with(text: &[u32], prefix: &[u32]) -> bool {
    text.len() >= prefix.len() && text[..prefix.len()] == *prefix
}

fn split_once_eq(text: &[u32]) -> Option<(PyStr, PyStr)> {
    let at = text.iter().position(|&code| code == u32::from(b'='))?;
    Some((text[..at].to_vec(), text[at + 1..].to_vec()))
}

const DASH: u32 = b'-' as u32;

/// `_negative_number_matcher.match`(`^-\d+$|^-\d*\.\d+$`。`\d` は Unicode の 10 進の数字、`$` は最後の LF の前でも一致)。
fn negative_number_like(text: &[u32]) -> bool {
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

/// `_get_option_tuples`(2253-2296 行)。
fn option_tuples(arg: &[u32]) -> Vec<Optional> {
    let mut result = Vec::new();
    if arg[1] == DASH {
        let (prefix, explicit) = match split_once_eq(arg) {
            Some((prefix, explicit)) => (prefix, Some(explicit)),
            None => (arg.to_vec(), None),
        };
        for (option, index) in option_strings() {
            if starts_with(&lit(option), &prefix) {
                result.push(Optional {
                    action: Some(index),
                    option_string: lit(option),
                    explicit: explicit.clone(),
                });
            }
        }
    } else {
        let short_prefix = &arg[..2];
        let short_explicit = arg[2..].to_vec();
        for (option, index) in option_strings() {
            let option = lit(option);
            if option == short_prefix {
                result.push(Optional {
                    action: Some(index),
                    option_string: option,
                    explicit: Some(short_explicit.clone()),
                });
            } else if starts_with(&option, arg) {
                result.push(Optional {
                    action: Some(index),
                    option_string: option,
                    explicit: None,
                });
            }
        }
    }
    result
}

/// `_parse_optional`(2195-2251 行)。名前でなければ None。前方一致が 2 つ以上なら `error()`。
fn parse_optional(arg: &[u32]) -> Result<Option<Optional>, Exit> {
    if arg.first() != Some(&DASH) {
        return Ok(None);
    }
    if let Some(index) = lookup(arg) {
        return Ok(Some(Optional {
            action: Some(index),
            option_string: arg.to_vec(),
            explicit: None,
        }));
    }
    if arg.len() == 1 {
        return Ok(None);
    }
    if let Some((option, explicit)) = split_once_eq(arg)
        && let Some(index) = lookup(&option)
    {
        return Ok(Some(Optional {
            action: Some(index),
            option_string: option,
            explicit: Some(explicit),
        }));
    }
    let mut tuples = option_tuples(arg);
    if tuples.len() > 1 {
        let names: Vec<String> = tuples
            .iter()
            .map(|tuple| super::text::to_string(&tuple.option_string))
            .collect();
        let mut message = lit("ambiguous option: ");
        message.extend_from_slice(arg);
        message.extend(lit(&format!(" could match {}", names.join(", "))));
        return Err(error(message, ErrorOrigin::Ambiguous));
    }
    if let Some(tuple) = tuples.pop() {
        return Ok(Some(tuple));
    }
    if negative_number_like(arg) {
        return Ok(None);
    }
    if arg.contains(&u32::from(b' ')) {
        return Ok(None);
    }
    Ok(Some(Optional {
        action: None,
        option_string: arg.to_vec(),
        explicit: None,
    }))
}

/// 値の数(`_match_argument`)。値を取らない動作は 0、値を 1 つ取る動作は次の型が `A` なら 1(違えば誤り)。
fn match_argument(index: usize, pattern: &[u8]) -> Result<usize, Exit> {
    match ACTIONS[index].kind {
        Kind::Help | Kind::StoreTrue => Ok(0),
        Kind::Store if pattern.first() == Some(&b'A') => Ok(1),
        Kind::Store => Err(argument_error(
            index,
            lit("expected one argument"),
            Cause::ExpectedOne,
        )),
    }
}

/// `parser.parse_args()`。
pub fn parse(argv: &[PyStr]) -> Result<Namespace, Exit> {
    // 分類。
    let mut pattern: Vec<u8> = Vec::with_capacity(argv.len());
    let mut optionals: Vec<Option<Optional>> = vec![None; argv.len()];
    let mut after_dashes = false;
    for (index, arg) in argv.iter().enumerate() {
        if after_dashes {
            pattern.push(b'A');
        } else if *arg == lit("--") {
            pattern.push(b'-');
            after_dashes = true;
        } else {
            match parse_optional(arg)? {
                None => pattern.push(b'A'),
                Some(optional) => {
                    optionals[index] = Some(optional);
                    pattern.push(b'O');
                }
            }
        }
    }
    let mut namespace = Namespace::default();
    let mut seen = [false; ACTIONS.len()];
    let mut extras: Vec<PyStr> = Vec::new();
    let indices: Vec<usize> = (0..argv.len())
        .filter(|&i| optionals[i].is_some())
        .collect();
    let mut start = 0;
    let max = indices.last().copied();
    while max.is_some_and(|max| start <= max) {
        let next = *indices
            .iter()
            .find(|&&index| index >= start)
            .expect("max 以下の名前がある");
        if optionals[start].is_none() {
            extras.extend(argv[start..next].iter().cloned());
            start = next;
        }
        start = consume_optional(
            argv,
            &pattern,
            start,
            optionals[start].clone().expect("名前の位置"),
            &mut namespace,
            &mut seen,
            &mut extras,
        )?;
    }
    extras.extend(argv[start..].iter().cloned());
    let missing: Vec<String> = ACTIONS
        .iter()
        .enumerate()
        .filter(|(index, action)| action.required && !seen[*index])
        .map(|(index, _)| action_name(index))
        .collect();
    if !missing.is_empty() {
        return Err(error(
            lit(&format!(
                "the following arguments are required: {}",
                missing.join(", ")
            )),
            ErrorOrigin::Required,
        ));
    }
    if !extras.is_empty() {
        let mut message = lit("unrecognized arguments: ");
        for (index, extra) in extras.iter().enumerate() {
            if index > 0 {
                message.push(u32::from(b' '));
            }
            message.extend_from_slice(extra);
        }
        return Err(error(message, ErrorOrigin::Extra));
    }
    Ok(namespace)
}

/// `consume_optional`。次に見る位置を返す。
fn consume_optional(
    argv: &[PyStr],
    pattern: &[u8],
    start: usize,
    optional: Optional,
    namespace: &mut Namespace,
    seen: &mut [bool],
    extras: &mut Vec<PyStr>,
) -> Result<usize, Exit> {
    let Optional {
        mut action,
        mut option_string,
        mut explicit,
    } = optional;
    let mut tuples: Vec<(usize, Vec<PyStr>)> = Vec::new();
    let stop;
    loop {
        let Some(index) = action else {
            extras.push(argv[start].clone());
            return Ok(start + 1);
        };
        if let Some(value) = explicit.clone() {
            let count = match_argument(index, b"A")?;
            if count == 0 && option_string[1] != DASH && !value.is_empty() {
                tuples.push((index, Vec::new()));
                option_string = vec![option_string[0], value[0]];
                let rest = value[1..].to_vec();
                match lookup(&option_string) {
                    Some(next) => {
                        action = Some(next);
                        explicit = (!rest.is_empty()).then_some(rest);
                    }
                    None => {
                        return Err(argument_error(
                            index,
                            ignored(&value),
                            Cause::ExplicitBundled,
                        ));
                    }
                }
            } else if count == 1 {
                stop = start + 1;
                tuples.push((index, vec![value]));
                break;
            } else {
                return Err(argument_error(index, ignored(&value), Cause::ExplicitLong));
            }
        } else {
            let first = start + 1;
            let count = match_argument(index, &pattern[first..])?;
            stop = first + count;
            tuples.push((index, argv[first..stop].to_vec()));
            break;
        }
    }
    for (index, values) in tuples {
        take_action(index, values, namespace, seen)?;
    }
    Ok(stop)
}

/// `ignored explicit argument %r`。
fn ignored(value: &[u32]) -> PyStr {
    let mut message = lit("ignored explicit argument ");
    message.extend(chars::repr(value));
    message
}

/// `take_action`(`_get_values` と動作の呼出し)。
fn take_action(
    index: usize,
    mut values: Vec<PyStr>,
    namespace: &mut Namespace,
    seen: &mut [bool],
) -> Result<(), Exit> {
    seen[index] = true;
    if let Some(position) = values.iter().position(|value| *value == lit("--")) {
        values.remove(position);
    }
    let action = &ACTIONS[index];
    match action.kind {
        Kind::Help => Err(Exit::Help),
        Kind::StoreTrue => {
            namespace.store_true(action.dest);
            Ok(())
        }
        Kind::Store => {
            let value = match values.pop() {
                Some(value) => Value::Str(value),
                None => Value::EmptyList,
            };
            namespace.store(action.dest, value);
            Ok(())
        }
    }
}
