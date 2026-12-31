//! `secret-profiles.py` の引数(旧版 252〜255 行)。サブコマンドの無い `argparse`(Python 3.10.11)の再現。
use super::process::Cps;
use crate::commands::environment_guard::pyops::{lit, text};
use crate::commands::environment_guard::pystr::{cps, decimal, parse_int, repr};
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};
use crate::commands::environment_guard::runtime::StreamKind;
use crate::commands::environment_guard::subcommand_args::{ArgEnv, Exit};

const PROG: &str = "secret-profiles.py";
const HELP_TEXT: &str = "show this help message and exit";
const DASH: u32 = 0x2d;
const EQUALS: u32 = 0x3d;

/// 解析した引数。値は文字列か、`--x=--` の空の一覧。
#[derive(Clone, Debug)]
pub struct Args {
    pub cwd: PyValue,
    pub refs: Vec<PyValue>,
}

impl Args {
    /// `vars(args)`。
    pub fn to_dict(&self) -> PyDict {
        let mut dict = PyDict::new();
        dict.insert_str("cwd", self.cwd.clone());
        dict.insert_str("ref", PyValue::List(self.refs.clone()));
        dict
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
enum Opt {
    Help,
    Cwd,
    Ref,
}

/// `_option_string_actions` の並び。
const FLAGS: [(&str, Opt); 4] = [
    ("-h", Opt::Help),
    ("--help", Opt::Help),
    ("--cwd", Opt::Cwd),
    ("--ref", Opt::Ref),
];

/// `shutil.get_terminal_size().columns - 2`。
fn width(env: &ArgEnv) -> i64 {
    let columns = env
        .columns
        .as_deref()
        .and_then(|value| parse_int(value, env.max_str_digits).ok())
        .filter(|value| !value.is_negative() && !value.is_zero())
        .map_or(env.terminal_columns, |value| value.to_usize_saturating());
    i64::try_from(columns).unwrap_or(i64::MAX) - 2
}

fn length(text: &str) -> i64 {
    text.chars().count() as i64
}

/// `_format_usage` の中の `get_lines`(字下げの無い行)。
fn fold(parts: &[&str], start: i64, indent: i64, limit: i64) -> Vec<String> {
    let mut lines: Vec<String> = Vec::new();
    let mut line: Vec<&str> = Vec::new();
    let mut used = start - 1;
    for part in parts {
        if used + 1 + length(part) > limit && !line.is_empty() {
            lines.push(line.join(" "));
            line.clear();
            used = indent - 1;
        }
        line.push(part);
        used += length(part) + 1;
    }
    lines.push(line.join(" "));
    lines
}

/// `format_usage()`(末尾の改行は 1 つ)。
fn usage(env: &ArgEnv) -> String {
    let parts = ["[-h]", "--cwd", "CWD", "[--ref REF]"];
    let whole = [&[PROG][..], &parts].concat();
    let limit = width(env);
    let prefix = length("usage: ");
    let head = prefix + length(PROG);
    let (lines, indent) = if prefix + length(&whole.join(" ")) <= limit {
        (vec![whole.join(" ")], 0)
    } else if head * 4 <= limit.saturating_mul(3) {
        (fold(&whole, prefix, head + 1, limit), head + 1)
    } else {
        let mut lines = vec![PROG.to_owned()];
        lines.extend(fold(&parts, prefix, prefix, limit));
        (lines, prefix)
    };
    let gap = format!("\n{}", " ".repeat(usize::try_from(indent).unwrap_or(0)));
    format!("usage: {}\n", lines.join(&gap))
}

fn help(env: &ArgEnv) -> Exit {
    let limit = width(env);
    let first = "-h, --help";
    let position = (length(first) + 4).min(24.min((limit - 20).max(4)));
    let mut wrapped = vec![String::new()];
    for word in HELP_TEXT.split(' ') {
        let line = wrapped.last_mut().expect("1 行以上");
        if line.is_empty() {
            line.push_str(word);
        } else if length(line) + 1 + length(word) <= (limit - position).max(11) {
            line.push(' ');
            line.push_str(word);
        } else {
            wrapped.push(word.to_owned());
        }
    }
    let margin = format!("\n{}", " ".repeat(usize::try_from(position).unwrap_or(0)));
    // 名前が説明の位置に届けば、説明は次の行から始まる。
    let gap = if length(first) <= position - 4 {
        "  "
    } else {
        &margin
    };
    let shown = format!(
        "{}\noptions:\n  {first}{gap}{}\n  --cwd CWD\n  --ref REF\n",
        usage(env),
        wrapped.join(&margin)
    );
    Exit {
        outputs: vec![(StreamKind::Stdout, cps(&shown))],
        code: 0,
    }
}

/// `parser.error(message)`。
fn error(env: &ArgEnv, message: &[u32]) -> Exit {
    let tail = [&lit(&format!("{PROG}: error: ")), message, &[0x0a]].concat();
    Exit {
        outputs: vec![
            (StreamKind::Stderr, cps(&usage(env))),
            (StreamKind::Stderr, tail),
        ],
        code: 2,
    }
}

/// `^-\d+$|^-\d*\.\d+$`(`$` は末尾の改行の前にも一致する)。
fn negative_number(arg: &[u32]) -> bool {
    let arg = arg.strip_suffix(&[0x0a]).unwrap_or(arg);
    let digits = |text: &[u32]| text.iter().all(|&c| decimal(c).is_some());
    let mut parts = arg[1..].splitn(2, |&c| c == 0x2e);
    let whole = parts.next().unwrap_or_default();
    let last = parts.next().unwrap_or(whole);
    digits(whole) && !last.is_empty() && digits(last)
}

/// 名前として読んだ引数: 名前(知らなければ `None`)・当たった書き方・`=` の後ろ。
type Named = (Option<Opt>, &'static str, Option<Cps>);

/// `_parse_optional`。`None` は位置引数。
fn parse_optional(env: &ArgEnv, arg: &[u32]) -> Result<Option<Named>, Exit> {
    let exact = |name: &[u32]| FLAGS.iter().find(|(flag, _)| cps(flag) == name);
    if arg.first() != Some(&DASH) {
        return Ok(None);
    }
    if let Some((flag, option)) = exact(arg) {
        return Ok(Some((Some(*option), flag, None)));
    }
    if arg.len() == 1 {
        return Ok(None);
    }
    let split = arg.iter().position(|&c| c == EQUALS);
    if let Some(at) = split
        && let Some((flag, option)) = exact(&arg[..at])
    {
        return Ok(Some((Some(*option), flag, Some(arg[at + 1..].to_vec()))));
    }
    let long = arg[1] == DASH;
    let mut found: Vec<Named> = Vec::new();
    for (flag, option) in FLAGS {
        let name = cps(flag);
        let (prefix, explicit) = match split.filter(|_| long) {
            Some(at) => (&arg[..at], Some(arg[at + 1..].to_vec())),
            None => (arg, None),
        };
        if !long && name == arg[..2] {
            found.push((Some(option), flag, Some(arg[2..].to_vec())));
        } else if name.starts_with(prefix) {
            found.push((Some(option), flag, explicit));
        }
    }
    if found.len() > 1 {
        let names: Vec<&str> = found.iter().map(|(_, flag, _)| *flag).collect();
        let message = [
            &lit("ambiguous option: "),
            arg,
            &lit(&format!(" could match {}", names.join(", "))),
        ]
        .concat();
        return Err(error(env, &message));
    }
    if let Some(found) = found.pop() {
        return Ok(Some(found));
    }
    if negative_number(arg) || arg.contains(&0x20) {
        return Ok(None);
    }
    Ok(Some((None, "", None)))
}

/// `-h` に続きが付いた形。続きも `h` だけならヘルプ、違えば誤り。
fn help_with(env: &ArgEnv, flag: &str, explicit: &[u32]) -> Exit {
    let mut rest = explicit;
    if flag == "-h" && !explicit.is_empty() {
        while rest.len() > 1 && rest[0] == u32::from('h') {
            rest = &rest[1..];
        }
        if rest == cps("h") {
            return help(env);
        }
    }
    let message = lit("argument -h/--help: ignored explicit argument ");
    error(env, &[message, repr(rest)].concat())
}

/// `parser.parse_args(sys.argv[1:])`。
pub(crate) fn parse(args: &[Cps], env: &ArgEnv) -> Result<Args, Exit> {
    // 引数の種類は、どれも使う前に決まる(後ろの誤りが、前のヘルプより先に出る)。
    let mut kinds: Vec<Option<Named>> = Vec::new();
    let mut separator = args.len();
    for (index, arg) in args.iter().enumerate() {
        let after = index > separator;
        if !after && *arg == [DASH, DASH] {
            separator = index;
        }
        let plain = after || separator == index;
        kinds.push(if plain {
            None
        } else {
            parse_optional(env, arg)?
        });
    }
    let (mut cwd, mut refs, mut extras) = (None, Vec::new(), Vec::new());
    let mut index = 0;
    while index < args.len() {
        let current = index;
        index += 1;
        let Some((option, flag, explicit)) = &kinds[current] else {
            extras.push(args[current].clone());
            continue;
        };
        let option = match option {
            None => {
                extras.push(args[current].clone());
                continue;
            }
            Some(Opt::Help) => {
                return Err(match explicit {
                    None => help(env),
                    Some(explicit) => help_with(env, flag, explicit),
                });
            }
            Some(option) => option,
        };
        let raw = match explicit {
            Some(explicit) => explicit,
            None if index < args.len() && index != separator && kinds[index].is_none() => {
                index += 1;
                &args[index - 1]
            }
            None => {
                let message = format!("argument {flag}: expected one argument");
                return Err(error(env, &cps(&message)));
            }
        };
        // 旧 `argparse` は値の `--` を落とし、空の一覧を値にする。
        let value = if *raw == [DASH, DASH] {
            PyValue::List(Vec::new())
        } else {
            text(raw.clone())
        };
        match option {
            Opt::Ref => refs.push(value),
            _ => cwd = Some(value),
        }
    }
    let Some(cwd) = cwd else {
        let message = "the following arguments are required: --cwd";
        return Err(error(env, &cps(message)));
    };
    if !extras.is_empty() {
        let message = [lit("unrecognized arguments: "), extras.join(&0x20)].concat();
        return Err(error(env, &message));
    }
    Ok(Args { cwd, refs })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::commands::environment_guard::pyops::as_text;
    use crate::commands::environment_guard::pystr::to_string;

    fn run(columns: usize, args: &[&str]) -> Result<Args, String> {
        let args: Vec<Cps> = args.iter().map(|arg| cps(arg)).collect();
        let env = ArgEnv {
            columns: None,
            terminal_columns: columns,
            max_str_digits: 4300,
        };
        parse(&args, &env).map_err(|exit| {
            let text: String = exit.outputs.iter().map(|(_, t)| to_string(t)).collect();
            format!("{}|{text}", exit.code)
        })
    }

    #[test]
    fn values_keep_their_order_and_the_dashes_become_an_empty_list() {
        let args = run(
            80,
            &["--re", "a", "--cwd=x", "--ref=", "--ref=--", "--cw", "y"],
        )
        .unwrap();
        assert_eq!(as_text(&args.cwd), Some(&cps("y")[..]));
        let refs: Vec<_> = args.refs.iter().map(as_text).collect();
        assert_eq!(refs, [Some(&cps("a")[..]), Some(&[]), None]);
    }

    #[test]
    fn usage_errors_and_help_follow_argparse() {
        let usage = "usage: secret-profiles.py [-h] --cwd CWD [--ref REF]\n";
        for (args, tail) in [
            (&["--ref"][..], "argument --ref: expected one argument"),
            (&["--cwd", "--"], "argument --cwd: expected one argument"),
            (&["x"], "the following arguments are required: --cwd"),
            (
                &["--cwd", "a", "x", "--no", "--", "-y"],
                "unrecognized arguments: x --no -- -y",
            ),
            (&["--"], "the following arguments are required: --cwd"),
            (
                &["-hx"],
                "argument -h/--help: ignored explicit argument 'x'",
            ),
        ] {
            let found = run(80, args).unwrap_err();
            let expected = format!("2|{usage}secret-profiles.py: error: {tail}\n");
            assert_eq!(found, expected, "{args:?}");
        }
        let help = format!(
            "0|{usage}\noptions:\n  -h, --help  show this help message and exit\n  --cwd CWD\n  --ref REF\n"
        );
        assert_eq!(run(80, &["-hh"]).unwrap_err(), help);
        let narrow = run(40, &["--cwd"]).unwrap_err();
        assert!(
            narrow.starts_with("2|usage: secret-profiles.py [-h] --cwd\n                          CWD\n                          [--ref REF]\n"),
            "{narrow}"
        );
        let narrow = run(20, &["--cwd"]).unwrap_err();
        assert!(
            narrow.starts_with(
                "2|usage: secret-profiles.py\n       [-h] --cwd\n       CWD\n       [--ref REF]\n"
            ),
            "{narrow}"
        );
    }
}
