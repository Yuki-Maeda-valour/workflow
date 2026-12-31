//! 旧版 environment-guard.py の引数の表と、値の読み口。プログラム名は `environment-guard.py`。幅は `COLUMNS` か
//! 端末の幅(U5)。解析の本体(`argparse` の再現)は `subcommand_args.rs`。
use super::subcommand_args::{self, Command, Default, Opt, Table};
pub use super::subcommand_args::{ArgEnv, ArgValue, Exit};

type Cps = Vec<u32>;

pub const PROG: &str = "environment-guard.py";

/// 解析後の値(`value`・`many`・`words` で読む)。`command` は [`Parsed`] の欄で、ここには入らない。
pub type Namespace = subcommand_args::Parsed;

/// 解析の結果。
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Parsed {
    pub command: String,
    pub namespace: Namespace,
}

fn required(flag: &'static str) -> Opt {
    Opt::store(flag).required()
}

/// `action="append", default=[]`。
fn append(flag: &'static str) -> Opt {
    Opt::append(flag).default(Default::EmptyList)
}

fn state_opts() -> Vec<Opt> {
    vec![required("--state"), required("--expect-sha256")]
}

fn command(name: &'static str, options: Vec<Opt>) -> Command {
    Command {
        name,
        options,
        remainder: None,
    }
}

/// 旧版の `main` が作る parser の並び(登録の順が、選択肢の表示の順になる)。
fn table() -> Table {
    let mut commands = vec![command(
        "bootstrap",
        vec![
            required("--root"),
            required("--output"),
            Opt::store("--inventory"),
            append("--setting"),
            append("--config"),
            append("--shell"),
            append("--skills-dir"),
            append("--settings-dir"),
            append("--managed-dir"),
        ],
    )];
    for name in ["verify", "exec", "read", "hook"] {
        let mut options = state_opts();
        options.push(Opt::store("--current-inventory"));
        if name != "verify" {
            options.push(required("--path"));
        }
        commands.push(Command {
            // `exec` の `argv` は、最初の `--` を残したまま渡る(外すのは使う側の `copy.rs`)。
            remainder: (name == "exec").then_some("argv"),
            ..command(name, options)
        });
    }
    let mut pair = state_opts();
    pair.extend([
        required("--current-inventory"),
        required("--guard-sha256"),
        required("--go-timeout").int(),
    ]);
    commands.push(command("verify-pair", pair));
    commands.push(command("host-settings", state_opts()));
    let mut allowlist = state_opts();
    allowlist.push(append("--allowed-tools"));
    commands.push(command("host-allowlist", allowlist));
    commands.push(command("host-paths", Vec::new()));
    Table {
        prog: PROG,
        description: None,
        commands,
    }
}

/// `parse_args(args)`。
pub fn parse_args(args: &[Cps], env: &ArgEnv) -> Result<Parsed, Exit> {
    let namespace = subcommand_args::parse_args(&table(), args, env)?;
    Ok(Parsed {
        command: namespace.command.to_owned(),
        namespace,
    })
}

#[cfg(test)]
mod tests {
    use super::super::pystr::{cps, decode_fs, encode_backslashreplace, encode_fs, to_string};
    use super::super::runtime::StreamKind;
    use super::super::testing::{cps_of, fixture, from_hex, namespace_json};
    use super::*;
    use dev_workflow_core::loop_state::CodepointString;

    fn env(columns: Option<&str>, terminal: usize) -> ArgEnv {
        ArgEnv {
            columns: columns.map(cps),
            terminal_columns: terminal,
            max_str_digits: 4300,
        }
    }

    fn run(args: &[&str], columns: Option<&str>) -> Result<Parsed, Exit> {
        let args: Vec<Cps> = args.iter().map(|a| cps(a)).collect();
        parse_args(&args, &env(columns, 80))
    }

    #[test]
    fn a_simple_command_parses() {
        let parsed = run(&["verify", "--state", "/s", "--expect-sha256=abc"], None).unwrap();
        assert_eq!(parsed.command, "verify");
        assert_eq!(
            parsed.namespace.value("state"),
            Some(&ArgValue::Str(CodepointString::from("/s")))
        );
        assert_eq!(parsed.namespace.value("current_inventory"), None);
    }

    #[test]
    fn missing_arguments_and_unknown_commands_exit_with_2() {
        let exit = run(&[], None).unwrap_err();
        assert_eq!(exit.code, 2);
        let stderr = exit
            .outputs
            .iter()
            .map(|(_, t)| to_string(t))
            .collect::<String>();
        assert!(stderr.ends_with(
            "environment-guard.py: error: the following arguments are required: command\n"
        ));
        let exit = run(&["nope"], None).unwrap_err();
        assert!(
            to_string(&exit.outputs[1].1).contains("argument command: invalid choice: 'nope' (choose from 'bootstrap', 'verify', 'exec', 'read', 'hook', 'verify-pair', 'host-settings', 'host-allowlist', 'host-paths')")
        );
    }

    fn expected_bytes(case: &serde_json::Value, name: &str) -> Vec<u8> {
        match case[name].as_str() {
            Some(text) => text.as_bytes().to_vec(),
            None => from_hex(case[format!("{name}_hex")].as_str().unwrap()),
        }
    }

    #[test]
    fn argparse_cases_match_python_3_10() {
        let cases = fixture!("argparse_cases.json");
        let cases = cases.as_array().unwrap();
        assert!(cases.len() > 1500, "{}", cases.len());
        let mut exits = 0;
        let mut successes = 0;
        for case in cases {
            let args: Vec<Cps> = case["args"]
                .as_array()
                .unwrap()
                .iter()
                .map(|hex| decode_fs(&from_hex(hex.as_str().unwrap())))
                .collect();
            let env = ArgEnv {
                columns: case["columns"].as_array().map(|_| cps_of(&case["columns"])),
                terminal_columns: 80,
                max_str_digits: 4300,
            };
            let label = format!("{} {}", case["args_text"], case["columns_text"]);
            match parse_args(&args, &env) {
                Ok(parsed) => {
                    successes += 1;
                    assert_eq!(case["exit"], serde_json::Value::Null, "{label}");
                    assert_eq!(namespace_json(&parsed), case["namespace"], "{label}");
                }
                Err(exit) => {
                    exits += 1;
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
        assert!(exits > 1000 && successes > 20, "{exits} {successes}");
    }
}
