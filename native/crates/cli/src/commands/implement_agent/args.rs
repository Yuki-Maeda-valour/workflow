//! 引数(319〜332 行)・使い方(`usage` 308 行・`need_val` 310〜317 行)・値の検査(336〜365 行)と、
//! 352 行の空白だけかの確かめ(`grep` の起動を含む)。
use super::childenv::ScriptValues;
use super::common_args::{
    check_cwd, check_names, check_prompt, check_seconds, check_zero, missing_value,
    unknown_argument, with_value,
};
use super::launch;
use super::shell::{Flow, Point, Shell};
use super::sites;
use dev_workflow_platform::implement_agent as os;
use std::ffi::OsString;
use std::os::fd::AsFd;
use std::os::unix::ffi::OsStrExt;

/// 使い方の文(旧版の 2 行目から `# --- end usage ---` の前の行まで。バイト列そのもの)。
pub const USAGE: &[u8] = include_bytes!("usage.txt");

/// 検査した引数(旧版の変数の値)。
// `review_agent` の側とは、旧版が受ける引数と、変数が違うので、まとめない。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Args {
    pub runner: Vec<u8>,
    pub model: Vec<u8>,
    pub prompt_file: Vec<u8>,
    pub cwd: Vec<u8>,
    pub log_file: Vec<u8>,
    pub probe_timeout: Vec<u8>,
    pub run_timeout: Vec<u8>,
    pub dry_run: bool,
}

impl Default for Args {
    fn default() -> Self {
        Self {
            runner: Vec::new(),
            model: Vec::new(),
            prompt_file: Vec::new(),
            cwd: Vec::new(),
            log_file: Vec::new(),
            probe_timeout: b"60".to_vec(),
            run_timeout: b"1800".to_vec(),
            dry_run: false,
        }
    }
}

impl Args {
    /// 子を起動する時点のスクリプトの変数(352 行の時点)。
    pub fn script_values(&self) -> ScriptValues {
        let mut values = ScriptValues::default();
        values.set("RUNNER", &self.runner);
        values.set("MODEL", &self.model);
        values.set("PROMPT_FILE", &self.prompt_file);
        values.set("CWD", &self.cwd);
        values.set("LOG_FILE", &self.log_file);
        values.set("PROBE_TIMEOUT", &self.probe_timeout);
        values.set("RUN_TIMEOUT", &self.run_timeout);
        values.set("HELP_TIMEOUT", b"20");
        values.set("KILL_GRACE", b"5");
        values.set("MAX_PROMPT_BYTES", b"100000");
        values.set("DRY_RUN", if self.dry_run { b"1" } else { b"0" });
        for name in [
            "STATE_DIR",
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

/// 引数の解析(319〜332 行)。argv はプログラム名を除いたもの。
pub fn parse(shell: &mut Shell, argv: &[OsString]) -> Flow<Args> {
    let words: Vec<&[u8]> = argv.iter().map(|a| a.as_bytes()).collect();
    let mut args = Args::default();
    let mut index = 0usize;
    while let Some(&word) = words.get(index) {
        let remaining = words.len() - index;
        let slot: Option<&mut Vec<u8>> = match word {
            b"--runner" => Some(&mut args.runner),
            b"--prompt-file" => Some(&mut args.prompt_file),
            b"--cwd" => Some(&mut args.cwd),
            b"--model" => Some(&mut args.model),
            b"--log-file" => Some(&mut args.log_file),
            b"--probe-timeout" => Some(&mut args.probe_timeout),
            b"--run-timeout" => Some(&mut args.run_timeout),
            b"--dry-run" => {
                args.dry_run = true;
                index += 1;
                continue;
            }
            _ => None,
        };
        let Some(slot) = slot else {
            return Err(unknown_argument(shell, word));
        };
        if remaining < 2 {
            return Err(missing_value(shell, word));
        }
        *slot = words.get(index + 1).copied().unwrap_or_default().to_vec();
        index += 2;
    }
    Ok(args)
}

/// 値の検査(336〜365 行)。プロンプトが空か空白だけのときと、`--cwd` が無いときに止まるのは、この側だけ。
pub fn check(shell: &mut Shell) -> Flow<()> {
    let args = shell.world.args.clone();
    check_names(shell, &args)?;
    // 347〜351 行。
    check_prompt(shell, &args)?;
    if !super::paths::non_empty(&args.prompt_file) {
        return Err(shell.fail_usage(&with_value("プロンプトファイルが空: ", &args.prompt_file)));
    }
    // 352〜354 行。
    if !has_non_space(shell)? {
        return Err(shell.fail_usage(&with_value(
            "プロンプトファイルが空白文字だけでできている: ",
            &args.prompt_file,
        )));
    }
    // 356〜360 行。
    if args.cwd.is_empty() {
        return Err(shell.fail_usage(
            "--cwd が必要です(実装経路では省略できない。書き込み範囲を呼び出し側が明示する)"
                .as_bytes(),
        ));
    }
    check_cwd(shell, &args)?;
    // 362〜365 行。
    check_seconds(shell, &args)?;
    check_zero(shell, &args)
}

/// 352 行: `LC_ALL=C grep -q '[^[:space:]]' "$PROMPT_FILE" 2>/dev/null` が一致したか。
/// パスが `-` で始まれば GNU `grep` を起動し(決定の表の (1))、そうでなければ Rust がファイルを読む。
/// bash は子を作った直後に一時的な `LC_ALL=C` を戻し(354 行の setlocale の警告)、次にジョブの
/// cwd を決め(`job-working-directory` の文)、それから子を待つ(基準の容器で測った順)。
fn has_non_space(shell: &mut Shell) -> Flow<bool> {
    let path = shell.world.args.prompt_file.clone();
    let launched = path.first() == Some(&b'-');
    let child = if launched {
        let argv = vec![
            b"grep".to_vec(),
            b"-q".to_vec(),
            b"[^[:space:]]".to_vec(),
            path.clone(),
        ];
        Some(launch::start(
            shell,
            &launch::Command {
                name: b"grep",
                argv: &argv,
                line: sites::GREP.line,
                temporary: &[("LC_ALL", b"C")],
                stdout: os::ChildOut::Inherit,
                stderr: os::ChildErr::DevNull,
                stdin: None,
            },
        ))
    } else {
        None
    };
    after_fork(shell)?;
    let matched = match child {
        Some(started) => {
            let status = launch::wait(shell, started, launch::Kind::Foreground)?;
            launch::notify(shell, sites::GREP_END.line, &status, GREP_TEXT);
            shell.after_foreground(status.signal() == Some(os::SIGINT))?;
            status.code() == Some(0)
        }
        None => {
            let matched = file_has_non_space(&path);
            shell.stop_point(Point::Grep, false)?;
            matched
        }
    };
    Ok(matched)
}

/// `p->command` の字面(ジョブの知らせの行の最後)。
pub const GREP_TEXT: &[u8] = b"LC_ALL=C grep -q '[^[:space:]]' \"$PROMPT_FILE\" 2> /dev/null";

/// 子を作った後の bash の動き(一時的な代入を戻す・ジョブの cwd を決める)。
fn after_fork(shell: &mut Shell) -> Flow<()> {
    if let Some(value) = shell.world.startup_lc_all.clone()
        && let Some((text, errno)) = shell.world.bash_locale.set_lc_all(&value)
    {
        let mut text = text;
        if errno != 0 {
            text.extend_from_slice(b": ");
            text.extend_from_slice(super::strerror(errno).as_bytes());
        }
        shell.internal_warning(sites::GREP_END.line, &text);
    }
    shell.job_working_directory();
    Ok(())
}

/// ファイルに、NUL と C の地域設定の空白 6 文字のほかのバイトがあるか(GNU grep は NUL を行の区切りとして
/// 扱う。読めなければ一致しない)。
pub fn file_has_non_space(path: &[u8]) -> bool {
    let Ok(file) = std::fs::File::open(std::path::Path::new(std::ffi::OsStr::from_bytes(path)))
    else {
        return false;
    };
    let mut input = os::InputReader::new(file.as_fd());
    let mut buffer = vec![0u8; 65536];
    loop {
        match input.read_once(&mut buffer) {
            Ok(0) => return false,
            Ok(n) => {
                if buffer
                    .get(..n)
                    .unwrap_or_default()
                    .iter()
                    .any(|b| !matches!(b, 0 | b' ' | b'\t' | b'\n' | 11 | 12 | b'\r'))
                {
                    return true;
                }
            }
            Err(error) if error.kind() == std::io::ErrorKind::Interrupted => continue,
            Err(_) => return false,
        }
    }
}
