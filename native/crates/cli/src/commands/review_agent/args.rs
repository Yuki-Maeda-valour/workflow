//! 引数(292〜317 行)・使い方(`usage` 290 行・`need_val` 292〜299 行)・値の検査(321〜348 行)。
use super::childenv::ScriptValues;
use super::common_args::{
    check_cwd, check_names, check_prompt, check_seconds, check_zero, missing_value,
    unknown_argument, usage,
};
use super::prompt;
use super::shell::{Flow, Shell};
use std::ffi::OsString;
use std::os::unix::ffi::OsStrExt;

/// 使い方の文(旧版の 2 行目から `# --- end usage ---` の前の行まで。バイト列そのもの)。
pub const USAGE: &[u8] = include_bytes!("usage.txt");

/// 引数(旧版の変数の値)。
// `implement_agent` の側とは、旧版が受ける引数と、変数が違うので、まとめない。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Args {
    pub runner: Vec<u8>,
    /// `COMMAND_TMPL`。
    pub command: Vec<u8>,
    pub model: Vec<u8>,
    /// `READONLY_FLAG_ARG`。
    pub readonly_flag: Vec<u8>,
    pub prompt_file: Vec<u8>,
    pub cwd: Vec<u8>,
    pub log_file: Vec<u8>,
    pub probe_timeout: Vec<u8>,
    pub run_timeout: Vec<u8>,
    pub targets: Vec<Vec<u8>>,
    pub dry_run: bool,
}

impl Default for Args {
    fn default() -> Self {
        Self {
            runner: Vec::new(),
            command: Vec::new(),
            model: Vec::new(),
            readonly_flag: Vec::new(),
            prompt_file: Vec::new(),
            cwd: Vec::new(),
            log_file: Vec::new(),
            probe_timeout: b"60".to_vec(),
            run_timeout: b"600".to_vec(),
            targets: Vec::new(),
            dry_run: false,
        }
    }
}

impl Args {
    /// 子を起動する時点のスクリプトの変数のうち、82〜134 行で決まる物(後で替わる物は `World::extra`)。
    pub fn script_values(&self) -> ScriptValues {
        let mut values = ScriptValues::default();
        values.set("RUNNER", &self.runner);
        values.set("COMMAND_TMPL", &self.command);
        values.set("MODEL", &self.model);
        values.set("READONLY_FLAG_ARG", &self.readonly_flag);
        values.set("PROMPT_FILE", &self.prompt_file);
        values.set("CWD", &self.cwd);
        values.set("LOG_FILE", &self.log_file);
        values.set("PROBE_TIMEOUT", &self.probe_timeout);
        values.set("RUN_TIMEOUT", &self.run_timeout);
        values.set("HELP_TIMEOUT", b"20");
        values.set("KILL_GRACE", b"5");
        values.set("MAX_PROMPT_BYTES", b"100000");
        values.set("DRY_RUN", if self.dry_run { b"1" } else { b"0" });
        values.set("SCHEMA_BLOCK", prompt::schema_block());
        for name in [
            "READONLY_FLAG",
            "TMP_DIR",
            "CHILD_PID",
            "RAW_OUT",
            "PROBE_OUT",
            "PROBE_ERR",
            "DISP",
            "PR_VAL",
            "PR_SRC",
        ] {
            values.set(name, b"");
        }
        for name in [
            "MODEL_INFO_LOGGED",
            "LOG_FD_OPEN",
            "LOG_SWAP_NOTED",
            "LOG_EF_OK",
        ] {
            values.set(name, b"0");
        }
        values
    }
}

/// 引数の解析(301〜317 行)。argv はプログラム名を除いたもの。結果は `World::args` に入れる。
/// `--command`・`--readonly-flag`・`--target`・`-h`・`--help` は、この側だけに在る。
pub fn parse(shell: &mut Shell, argv: &[OsString]) -> Flow<()> {
    let words: Vec<&[u8]> = argv.iter().map(|a| a.as_bytes()).collect();
    let mut args = Args::default();
    let mut index = 0usize;
    while let Some(&word) = words.get(index) {
        let mut target = Vec::new();
        let (name, slot): (&'static str, &mut Vec<u8>) = match word {
            b"--runner" => ("RUNNER", &mut args.runner),
            b"--command" => ("COMMAND_TMPL", &mut args.command),
            b"--model" => ("MODEL", &mut args.model),
            b"--readonly-flag" => ("READONLY_FLAG_ARG", &mut args.readonly_flag),
            b"--prompt-file" => ("PROMPT_FILE", &mut args.prompt_file),
            b"--target" => ("TARGETS", &mut target),
            b"--cwd" => ("CWD", &mut args.cwd),
            b"--probe-timeout" => ("PROBE_TIMEOUT", &mut args.probe_timeout),
            b"--run-timeout" => ("RUN_TIMEOUT", &mut args.run_timeout),
            b"--log-file" => ("LOG_FILE", &mut args.log_file),
            b"--dry-run" => {
                args.dry_run = true;
                shell.world.touch("DRY_RUN");
                index += 1;
                continue;
            }
            b"-h" | b"--help" => {
                usage(shell)?;
                return Err(shell.exit(0));
            }
            _ => {
                return Err(unknown_argument(shell, word));
            }
        };
        let Some(value) = words.get(index + 1) else {
            return Err(missing_value(shell, word));
        };
        *slot = value.to_vec();
        shell.world.touch(name);
        // 空の `--target` は無視する。
        if !target.is_empty() {
            args.targets.push(target);
        }
        index += 2;
    }
    shell.world.args = args;
    Ok(())
}

/// 値の検査(321〜348 行)。空のプロンプトは通し、`--dry-run` のときだけ `--cwd` を省ける。
pub fn check(shell: &mut Shell) -> Flow<()> {
    let args = shell.world.args.clone();
    check_names(shell, &args)?;
    // 332・333 行。
    check_prompt(shell, &args)?;
    // 334〜343 行。
    if !args.cwd.is_empty() {
        check_cwd(shell, &args)?;
    } else if !args.dry_run {
        return Err(shell.fail_usage(
            "--cwd が必要です(レビュー経路は一時ツリーで起動する。external-runners.md §9-1 の手順で作る)"
                .as_bytes(),
        ));
    }
    // 345〜348 行。
    check_seconds(shell, &args)?;
    check_zero(shell, &args)
}
