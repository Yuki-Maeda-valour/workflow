//! 旧版 host-check.py の引数の表と、値の読み口。9 コマンド。プログラム名は `host-check.py`。幅は `COLUMNS` か
//! 標準出力の端末の幅。解析の本体(`argparse` の再現)は S2E の `environment_guard/subcommand_args.rs`。
//! 翻訳ファイル(`messages.mo`)の効果は再現しない(全コマンド共通の 2026-11-11 22:31 の決定)。
use crate::commands::environment_guard::runtime::StreamKind;
pub use crate::commands::environment_guard::subcommand_args::ArgValue;
use crate::commands::environment_guard::subcommand_args::{self, Default, Opt, Table};

type Cps = Vec<u32>;

/// `os.path.basename(sys.argv[0])`。旧版の起動の形では、いつもこの名前。
pub const PROG: &str = "host-check.py";

/// 上位の解析器の説明。
pub const DESCRIPTION: &str = "無人ループのホスト CLI の証明と allowed-tools の検査";

/// 旧版を `-I` で起動するので、整数の桁の上限は起動の環境に依らず既定の 4300。
const MAX_STR_DIGITS: usize = 4300;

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

/// 解析後の値(`value`・`many`・`flag` で読む)。
pub type Namespace = subcommand_args::Parsed;

/// 解析の結果。
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Parsed {
    pub command: Command,
    pub namespace: Namespace,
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

fn required(flag: &'static str) -> Opt {
    Opt::store(flag).required()
}

/// `action="append", default=[]`。
fn append(flag: &'static str) -> Opt {
    Opt::append(flag).default(Default::EmptyList)
}

fn sub(name: &'static str, options: Vec<Opt>) -> subcommand_args::Command {
    subcommand_args::Command {
        name,
        options,
        remainder: None,
    }
}

/// 旧版の `main` が作る parser の並び(`host-check.py`:2148-2186。登録の順が、選択肢の表示の順になる)。
fn table() -> Table {
    let commands = vec![
        sub("identity", vec![required("--host")]),
        sub(
            "same",
            vec![
                required("--host"),
                required("--identity"),
                Opt::store_true("--hash"),
            ],
        ),
        sub(
            "proof-get",
            vec![
                required("--store"),
                required("--identity"),
                required("--shape"),
                Opt::store("--component-sha256"),
                Opt::store("--policy-sha256"),
            ],
        ),
        sub(
            "proof-match",
            vec![
                required("--store"),
                required("--identity"),
                required("--shape"),
                required("--version-file"),
                required("--help-file"),
                required("--component-sha256"),
                required("--policy-sha256"),
            ],
        ),
        sub(
            "probe-judge",
            vec![
                required("--out"),
                required("--permlog"),
                required("--target"),
            ],
        ),
        sub(
            "proof-write",
            vec![
                required("--store"),
                required("--identity"),
                required("--shape"),
                required("--version-file"),
                required("--help-file"),
                required("--probe"),
                required("--plugin-version"),
                required("--component-sha256"),
                required("--policy-sha256"),
                required("--init-evidence"),
                append("--public-name"),
                required("--resolver-version").int(),
            ],
        ),
        sub(
            "grants",
            vec![
                required("--state"),
                required("--expect-sha256"),
                required("--user-settings"),
                append("--allowed-tools"),
                Opt::store_true("--classifier"),
            ],
        ),
        sub(
            "component-policy",
            vec![
                append("--allowed-tools"),
                required("--state"),
                required("--expect-sha256"),
            ],
        ),
        sub(
            "init-sanitize",
            vec![
                append("--allowed-tools"),
                required("--state"),
                required("--expect-sha256"),
            ],
        ),
    ];
    Table {
        prog: PROG,
        description: Some(DESCRIPTION),
        commands,
    }
}

/// 解析の環境(旧版が起動時に読む `COLUMNS`・`LINES` と、標準出力の端末の幅)。
#[derive(Clone, Debug, std::default::Default)]
pub struct ArgEnv {
    /// `COLUMNS`(UTF-8 と surrogateescape の文字番号。無ければ `None`)。
    pub columns: Option<Cps>,
    /// `LINES`(同じ形)。
    pub lines: Option<Cps>,
    /// `os.get_terminal_size(1).columns`(端末でない・閉じていれば 80。端末の幅 0 は 0 のまま)。
    pub terminal_columns: usize,
}

impl ArgEnv {
    /// 解析の本体へ渡す形。`LINES` は、旧版の `shutil.get_terminal_size` が端末を問い合わせるかを決めるだけで、幅を
    /// 変えない(問い合わせは失敗しても代わりの値になる)ので、ここで捨てる。
    fn shared(&self) -> subcommand_args::ArgEnv {
        let ArgEnv {
            columns,
            lines: _,
            terminal_columns,
        } = self;
        subcommand_args::ArgEnv {
            columns: columns.clone(),
            terminal_columns: *terminal_columns,
            max_str_digits: MAX_STR_DIGITS,
        }
    }

    /// `shutil.get_terminal_size().columns - 2`(Python 3.10.11)。`COLUMNS` が 0 以下のときだけ端末の幅を使う。
    pub fn width(&self) -> i64 {
        self.shared().width()
    }
}

/// `parser.parse_args(sys.argv[1:])`。
pub fn parse_args(args: &[Cps], env: &ArgEnv) -> Result<Parsed, Exit> {
    let namespace =
        subcommand_args::parse_args(&table(), args, &env.shared()).map_err(|exit| Exit {
            kind: if exit.code == 0 {
                ExitKind::Help
            } else {
                ExitKind::Usage
            },
            outputs: exit.outputs,
            code: exit.code,
        })?;
    let command = Command::ALL
        .into_iter()
        .find(|command| command.name() == namespace.command)
        .expect("表の名前は列挙と同じ");
    Ok(Parsed { command, namespace })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::commands::environment_guard::pystr::{
        cps, decode_fs, encode_backslashreplace, encode_fs,
    };
    use crate::commands::environment_guard::pyvalue::PyInt;
    use crate::commands::environment_guard::subcommand_args::NsValue;
    use dev_workflow_core::loop_state::CodepointString;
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
                NsValue::One(v) => typed(v),
                NsValue::Many(items) => {
                    json!({"t": "list", "v": items.iter().map(typed).collect::<Vec<_>>()})
                }
                NsValue::Flag(b) => json!({"t": "bool", "v": b}),
                // R4H の表は `REMAINDER` を持たない。
                NsValue::Words(_) => unreachable!("REMAINDER の欄は無い"),
            };
            map.insert(dest.to_owned(), typed_value);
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

    #[test]
    fn the_int_digit_limit_does_not_follow_the_environment() {
        let parse = |digits: usize| {
            let value = format!("--resolver-version={}", "9".repeat(digits));
            let args: Vec<Cps> = ["proof-write", &value].iter().map(|a| cps(a)).collect();
            let exit = parse_args(&args, &ArgEnv::default()).unwrap_err();
            exit.outputs.last().expect("誤りの行").1.clone()
        };
        let last = |digits| String::from_iter(parse(digits).into_iter().filter_map(char::from_u32));
        // 上限の中の値は変換でき、残りの必須の引数の不足で止まる。
        assert!(last(4300).contains("the following arguments are required: --store"));
        assert!(last(4301).contains("argument --resolver-version: invalid int value: "));
    }
}
