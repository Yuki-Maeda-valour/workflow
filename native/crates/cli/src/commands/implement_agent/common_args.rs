//! 使い方の文・引数の誤りの文・値の検査の部品。使い方の文(`args::USAGE`)と、検査を並べる順番は、各側に在る。
use super::args::Args;
use super::shell::{Exit, Flow, Shell, write_piece};
use super::sites::{self, Site};
use super::stdio::Writer;
use dev_workflow_platform::implement_agent as os;

/// `echo "<文>" >&2; usage; trap - ERR; exit 2`(`need_val` と不明な引数)。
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

/// `usage`(implement-agent.sh の 308 行・review-agent.sh の 290 行):
/// `sed -n '2,/^# --- end usage ---$/p' "$0" | sed '$d' >&2`。2 本目の `sed` の書き方(GNU sed 4.9 は stdout を溜めて書く。溜め場所は `st_blksize` と 8192 の小さい方)を再現する。
/// `sed` は bash の罠の信号を受けないので、`EINTR` は書き直す。失敗の終了値は、`sed` の
/// `couldn't write` の 4(引き継いだ `SIGPIPE`・`SIGXFSZ` が既定なら、書き込みで信号を受けて終わる)。
/// pipefail なので、パイプラインの終了値は 2 本目の `sed` の値。
pub fn usage(shell: &mut Shell) -> Flow<()> {
    // パイプラインの 2 つの子を作った後に、ジョブの cwd を決める。
    shell.job_working_directory();
    let status = write_usage(shell);
    shell.after(sites::USAGE, status == 0, status)?;
    Ok(())
}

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
    for line in super::args::USAGE.split_inclusive(|b| *b == b'\n') {
        let body = line.strip_suffix(b"\n").unwrap_or(line);
        for item in [body, line.get(body.len()..).unwrap_or_default()] {
            if item.is_empty() {
                continue;
            }
            let mut left = item.len();
            while buffered + left > capacity {
                left -= capacity - buffered;
                buffered = capacity;
                let chunk = super::args::USAGE
                    .get(written..written + buffered)
                    .unwrap_or_default();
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
        let chunk = super::args::USAGE
            .get(written..written + buffered)
            .unwrap_or_default();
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
fn outside(value: &[u8], allowed: &dyn Fn(u8) -> bool) -> bool {
    value.iter().any(|b| !allowed(*b))
}

fn quoted(prefix: &str, value: &[u8]) -> Vec<u8> {
    let mut text = prefix.as_bytes().to_vec();
    text.push(b'\'');
    text.extend_from_slice(value);
    text.push(b'\'');
    text
}

pub(super) fn with_value(prefix: &str, value: &[u8]) -> Vec<u8> {
    let mut text = prefix.as_bytes().to_vec();
    text.extend_from_slice(value);
    text
}

/// 不明な引数(`parse` の `*)`)。
pub(super) fn unknown_argument(shell: &mut Shell, word: &[u8]) -> Exit {
    let text = with_value("ERROR [usage] 不明な引数: ", word);
    usage_error(shell, sites::UNKNOWN_ECHO, &text)
}

/// 値の無い引数(`need_val`)。
pub(super) fn missing_value(shell: &mut Shell, word: &[u8]) -> Exit {
    let mut text = with_value("ERROR [usage] ", word);
    text.extend_from_slice(" に値が必要です".as_bytes());
    usage_error(shell, sites::NEED_VAL_ECHO, &text)
}

/// `--runner` と `--model` の字(implement-agent.sh の 336〜346 行・review-agent.sh の 321〜331 行)。
pub(super) fn check_names(shell: &mut Shell, args: &Args) -> Flow<()> {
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
    Ok(())
}

/// `--prompt-file` の指定と、ファイルが在るか(347〜349 行・332〜333 行)。
pub(super) fn check_prompt(shell: &mut Shell, args: &Args) -> Flow<()> {
    if args.prompt_file.is_empty() {
        return Err(shell.fail_usage("--prompt-file が必要です".as_bytes()));
    }
    if !super::paths::is_file(&args.prompt_file) {
        return Err(shell.fail_usage(&with_value("プロンプトファイルが無い: ", &args.prompt_file)));
    }
    Ok(())
}

/// 指定された `--cwd` が、移動できるフォルダか。
pub(super) fn check_cwd(shell: &mut Shell, args: &Args) -> Flow<()> {
    if !super::paths::is_dir(&args.cwd) {
        return Err(shell.fail_usage(&with_value("--cwd が存在しない: ", &args.cwd)));
    }
    if !super::paths::executable(&args.cwd) {
        return Err(shell.fail_usage(&with_value(
            "--cwd に検索(実行)権限が無くて移動できない: ",
            &args.cwd,
        )));
    }
    Ok(())
}

/// 秒数が数字だけか(362〜363 行・345〜346 行)。
pub(super) fn check_seconds(shell: &mut Shell, args: &Args) -> Flow<()> {
    for value in [&args.probe_timeout, &args.run_timeout] {
        if value.is_empty() || outside(value, &|b| b.is_ascii_digit()) {
            let name = if std::ptr::eq(value, &args.probe_timeout) {
                "--probe-timeout"
            } else {
                "--run-timeout"
            };
            return Err(shell.fail_usage(format!("{name} は正の秒数").as_bytes()));
        }
    }
    Ok(())
}

/// 秒数が 0 でないか(364〜365 行・347〜348 行)。
pub(super) fn check_zero(shell: &mut Shell, args: &Args) -> Flow<()> {
    for (value, name, site) in [
        (
            &args.probe_timeout,
            "--probe-timeout",
            sites::PROBE_TIMEOUT_TEST,
        ),
        (&args.run_timeout, "--run-timeout", sites::RUN_TIMEOUT_TEST),
    ] {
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
