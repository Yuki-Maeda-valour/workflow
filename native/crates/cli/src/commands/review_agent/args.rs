//! 引数(292〜317 行)・使い方(`usage` 290 行・`need_val` 292〜299 行)・値の検査(321〜348 行)。
use super::childenv::ScriptValues;
use super::prompt;
use super::shell::{Exit, Flow, Shell, write_piece};
use super::sites::{self, Site};
use super::stdio::Writer;
use dev_workflow_platform::implement_agent as os;
use std::ffi::OsString;
use std::os::unix::ffi::OsStrExt;

/// 使い方の文(旧版の 2 行目から `# --- end usage ---` の前の行まで。バイト列そのもの)。
pub const USAGE: &[u8] = include_bytes!("usage.txt");

/// 引数(旧版の変数の値)。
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
// `implement_agent/args.rs` の `parse` の写しに、`--command`・`--readonly-flag`・`--target`・`-h`・`--help` を足した(1 か所へまとめるのは #582)。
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
                let text = with_value("ERROR [usage] 不明な引数: ", word);
                return Err(usage_error(shell, sites::UNKNOWN_ECHO, &text));
            }
        };
        let Some(value) = words.get(index + 1) else {
            let mut text = with_value("ERROR [usage] ", word);
            text.extend_from_slice(" に値が必要です".as_bytes());
            return Err(usage_error(shell, sites::NEED_VAL_ECHO, &text));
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

/// `echo "<文>" >&2; usage; trap - ERR; exit 2`(`need_val` と不明な引数)。
// `implement_agent/args.rs` の `usage_error` の写し(1 か所へまとめるのは #582)。
fn usage_error(shell: &mut Shell, echo: Site, line: &[u8]) -> Exit {
    if let Err(exit) = shell.echo_err(echo, line) {
        return exit;
    }
    if let Err(exit) = usage(shell) {
        return exit;
    }
    shell.err_trap = false;
    shell.exit(2)
}

/// `usage` 290 行: `sed -n '2,/^# --- end usage ---$/p' "$0" | sed '$d' >&2`。2 本目の `sed` の書き方
/// (GNU sed 4.9 は stdout を溜めて書く。溜め場所は `st_blksize` と 8192 の小さい方)を再現する。
/// `sed` は bash の罠の信号を受けないので、`EINTR` は書き直す。失敗の終了値は、`sed` の
/// `couldn't write` の 4(引き継いだ `SIGPIPE`・`SIGXFSZ` が既定なら、書き込みで信号を受けて終わる)。
/// pipefail なので、パイプラインの終了値は 2 本目の `sed` の値。
// `implement_agent/args.rs` の `usage` の写し(1 か所へまとめるのは #582)。
pub fn usage(shell: &mut Shell) -> Flow<()> {
    // パイプラインの 2 つの子を作った後に、ジョブの cwd を決める。
    shell.job_working_directory();
    let status = write_usage(shell);
    shell.after(sites::USAGE, status == 0, status)?;
    Ok(())
}

// `implement_agent/args.rs` の `write_usage` の写し(1 か所へまとめるのは #582)。
fn write_usage(shell: &mut Shell) -> i32 {
    let capacity = match shell.io.blksize(2) {
        Some(size) if size > 0 && size < 8192 => size as usize,
        _ => 8192,
    };
    let mut errno = 0;
    let mut writer = Writer {
        io: shell.io.as_mut(),
        errno: &mut errno,
    };
    // sed は行と改行を 1 回ずつ fwrite する。満杯になった所で溜め場所の全部を書く。
    let mut buffered = 0usize;
    let mut written = 0usize;
    let mut failed_items = None;
    for line in USAGE.split_inclusive(|b| *b == b'\n') {
        let body = line.strip_suffix(b"\n").unwrap_or(line);
        for item in [body, line.get(body.len()..).unwrap_or_default()] {
            if item.is_empty() {
                continue;
            }
            let mut left = item.len();
            while buffered + left > capacity {
                left -= capacity - buffered;
                buffered = capacity;
                let chunk = USAGE.get(written..written + buffered).unwrap_or_default();
                if !write_retrying(&mut writer, chunk) {
                    failed_items = Some(item.len());
                    break;
                }
                written += buffered;
                buffered = 0;
            }
            if failed_items.is_some() {
                break;
            }
            buffered += left;
        }
        if failed_items.is_some() {
            break;
        }
    }
    if failed_items.is_none() && buffered > 0 {
        let chunk = USAGE.get(written..written + buffered).unwrap_or_default();
        if !write_retrying(&mut writer, chunk) {
            failed_items = Some(0);
        }
    }
    let Some(items) = failed_items else {
        return 0;
    };
    let errno = *writer.errno;
    if let Some(signal) = shell.child_died() {
        return 128 + signal;
    }
    let mut message = if items == 0 {
        b"sed: couldn't flush stdout: ".to_vec()
    } else {
        format!(
            "sed: couldn't write {items} item{} to stdout: ",
            if items == 1 { "" } else { "s" }
        )
        .into_bytes()
    };
    message.extend_from_slice(super::strerror(errno).as_bytes());
    message.push(b'\n');
    let mut ignored = 0;
    let mut quiet = Writer {
        io: shell.io.as_mut(),
        errno: &mut ignored,
    };
    let _ = write_piece(&mut quiet, 2, &message);
    let _ = shell.child_died();
    4
}

/// `sed` の書き込み(`EINTR` は書き直す)。
// `implement_agent/args.rs` の `write_retrying` の写し(1 か所へまとめるのは #582)。
fn write_retrying(writer: &mut Writer<'_>, data: &[u8]) -> bool {
    let mut done = 0usize;
    while done < data.len() {
        match writer.io.write(2, data.get(done..).unwrap_or_default()) {
            Ok(n) => done += n,
            Err(error) if error.raw_os_error() == Some(os::errno::EINTR) => continue,
            Err(error) => {
                *writer.errno = error.raw_os_error().unwrap_or(os::errno::EIO);
                return false;
            }
        }
    }
    true
}

/// bash の `case` の `*[!<集合>]*`(1 バイトでも集合の外があるか)。
// `implement_agent/args.rs` の `outside` の写し(1 か所へまとめるのは #582)。
fn outside(value: &[u8], allowed: &dyn Fn(u8) -> bool) -> bool {
    value.iter().any(|b| !allowed(*b))
}

// `implement_agent/args.rs` の `quoted` の写し(1 か所へまとめるのは #582)。
fn quoted(prefix: &str, value: &[u8]) -> Vec<u8> {
    let mut text = prefix.as_bytes().to_vec();
    text.push(b'\'');
    text.extend_from_slice(value);
    text.push(b'\'');
    text
}

// `implement_agent/args.rs` の `with_value` の写し(1 か所へまとめるのは #582)。
fn with_value(prefix: &str, value: &[u8]) -> Vec<u8> {
    let mut text = prefix.as_bytes().to_vec();
    text.extend_from_slice(value);
    text
}

/// 値の検査(321〜348 行)。
// `implement_agent/args.rs` の `check` の写しに、`--dry-run` で `--cwd` を省ける決まりを足し、空と空白だけのプロンプトの検査を除いた(1 か所へまとめるのは #582)。
pub fn check(shell: &mut Shell) -> Flow<()> {
    let args = shell.world.args.clone();
    // 321〜324 行。
    if args.runner.is_empty() {
        return Err(shell.fail_usage("--runner が必要です".as_bytes()));
    }
    if outside(&args.runner, &|b| {
        b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-')
    }) {
        return Err(shell.fail_usage(&quoted(
            "--runner は英数字・ドット・ハイフン・アンダースコアのみ: ",
            &args.runner,
        )));
    }
    // 326〜331 行。
    if !args.model.is_empty() {
        if args.model.first() == Some(&b'-') {
            return Err(shell.fail_usage(&quoted(
                "--model に '-' で始まる値は使えない(フラグへの化けを防ぐ): ",
                &args.model,
            )));
        }
        if outside(&args.model, &|b| {
            b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b':' | b'@' | b'/' | b'+' | b'-')
        }) {
            return Err(shell.fail_usage(&quoted(
                "--model に使える文字は英数字と . _ : @ / + - のみ: ",
                &args.model,
            )));
        }
    }
    // 332・333 行(空のファイルは通す)。
    if args.prompt_file.is_empty() {
        return Err(shell.fail_usage("--prompt-file が必要です".as_bytes()));
    }
    if !super::paths::is_file(&args.prompt_file) {
        return Err(shell.fail_usage(&with_value("プロンプトファイルが無い: ", &args.prompt_file)));
    }
    // 334〜343 行。`--dry-run` のときだけ `--cwd` を省ける。
    if !args.cwd.is_empty() {
        if !super::paths::is_dir(&args.cwd) {
            return Err(shell.fail_usage(&with_value("--cwd が存在しない: ", &args.cwd)));
        }
        if !super::paths::executable(&args.cwd) {
            return Err(shell.fail_usage(&with_value(
                "--cwd に検索(実行)権限が無くて移動できない: ",
                &args.cwd,
            )));
        }
    } else if !args.dry_run {
        return Err(shell.fail_usage(
            "--cwd が必要です(レビュー経路は一時ツリーで起動する。external-runners.md §9-1 の手順で作る)"
                .as_bytes(),
        ));
    }
    // 345〜348 行。
    let timeouts = [
        (
            &args.probe_timeout,
            "--probe-timeout",
            sites::PROBE_TIMEOUT_TEST,
        ),
        (&args.run_timeout, "--run-timeout", sites::RUN_TIMEOUT_TEST),
    ];
    for (value, name, _) in timeouts {
        if value.is_empty() || outside(value, &|b| b.is_ascii_digit()) {
            return Err(shell.fail_usage(format!("{name} は正の秒数").as_bytes()));
        }
    }
    for (value, name, site) in timeouts {
        let positive = match super::childenv::legal_number(value) {
            Some(number) => number > 0,
            None => {
                // `[: <値>: integer expression expected` と終了値 2。
                let mut text = value.to_vec();
                text.extend_from_slice(b": integer expression expected");
                shell.builtin_error(site.line, b"[", &text);
                false
            }
        };
        shell.checkpoint()?;
        if !positive {
            return Err(shell.fail_usage(
                format!("{name} に 0 は指定できない(無制限/即 kill で意味が反転する)").as_bytes(),
            ));
        }
    }
    Ok(())
}
