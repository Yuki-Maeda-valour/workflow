//! `cd` の失敗の文・日時・プロンプトの絶対パス・記録の頭の部品・コマンドの行・フラグの照合・dry-run の終わり。
use super::common_start::Moment;
use super::common_state::{comsub_value, path_tool};
use super::paths::{self, CdError};
use super::shell::{Exit, Flow, Part, Point, Shell};
use super::sites::{self, Site};
use super::stdio::LOG_FD;
use super::tools::Tool;

/// 組み込みの `cd` の失敗の文(bash 5.2.21)。
pub(super) fn cd_error(shell: &mut Shell, line: u32, error: &CdError) {
    match error {
        CdError::Help => {}
        CdError::Option(letter) => {
            shell.builtin_error(
                line,
                b"cd",
                &[b"-", &[*letter][..], b": invalid option"].concat(),
            );
            shell.raw_stderr_line(b"cd: usage: cd [-L|[-P [-e]] [-@]] [dir]");
        }
        CdError::HomeNotSet => shell.builtin_error(line, b"cd", b"HOME not set"),
        CdError::OldpwdNotSet => shell.builtin_error(line, b"cd", b"OLDPWD not set"),
        CdError::Os(name, errno) => {
            let mut text = super::quoting::printable_filename(name, &shell.world.bash_codeset);
            text.extend_from_slice(b": ");
            text.extend_from_slice(super::strerror(*errno).as_bytes());
            shell.builtin_error(line, b"cd", &text);
        }
    }
}

/// implement-agent.sh の 867〜869 行・review-agent.sh の 786〜788 行: 相対のプロンプトのパスを絶対にする。
/// `dirname` と `cd` の失敗では止まらず、`basename` の失敗で止まる。
/// コマンド置換が 2 つある 1 つの語なので、1 つ目の間に受けた信号は、2 つ目を読む時点で効く(`trap_inside_word`)。
pub fn absolute_prompt(shell: &mut Shell) -> Flow<()> {
    let file = shell.world.args.prompt_file.clone();
    if file.first() == Some(&b'/') {
        return Ok(());
    }
    let line = sites::ABSOLUTE_PROMPT.line;
    let (_, stdout, launched) = path_tool(shell, Tool::Dirname, line, &file)?;
    shell.stop_only(Point::PromptDirname, launched);
    shell.quit()?;
    let dir = comsub_value(shell, line, stdout);
    let place = &shell.world.place;
    let moved = paths::cd(&place.here, &place.logical, &dir);
    let after = paths::pwd_after_cd(&moved);
    let pwd_error = after.is_none().then(|| paths::pwd_error(&moved)).flatten();
    shell.placed()?;
    let mut value = moved.stdout;
    if let Some(error) = &moved.error {
        cd_error(shell, line, error);
    } else {
        if let Some(errno) = moved.lost {
            shell.getcwd_error(b"cd", errno);
        }
        if let Some(path) = after {
            value.extend_from_slice(&path);
            value.push(b'\n');
        } else if let Some(errno) = pwd_error {
            shell.getcwd_error(b"pwd", errno);
        }
    }
    let mut value = comsub_value(shell, line, value);
    value.push(b'/');
    shell.trap_inside_word()?;
    let (status, stdout, launched) = path_tool(shell, Tool::Basename, line, &file)?;
    shell.stop_only(Point::PromptBasename, launched);
    shell.quit()?;
    value.extend_from_slice(&comsub_value(shell, line, stdout));
    shell.world.args.prompt_file = value;
    shell.world.note(Moment::PromptFile);
    shell.after(sites::ABSOLUTE_PROMPT, status == 0, status)?;
    Ok(())
}

/// `date '+%Y-%m-%d %H:%M:%S'` の出力(改行を除く)。型が 0 個の時刻帯のファイルでは空(2026-12-25 の決定)。
#[cfg(not(target_os = "macos"))]
pub fn date_text(tz: Option<&[u8]>, tzdir: Option<&[u8]>, now: i64) -> Vec<u8> {
    let mut glibc = crate::commands::host_check::localtime::Glibc::new(tz, tzdir);
    let time = glibc.localtime(now);
    if glibc.has_no_types() {
        return Vec::new();
    }
    let Some(time) = time else {
        return Vec::new();
    };
    format!(
        "{:04}-{:02}-{:02} {:02}:{:02}:{:02}",
        time.year + 1900,
        time.mon + 1,
        time.mday,
        time.hour,
        time.min,
        time.sec
    )
    .into_bytes()
}

/// Mac の `date` は libSystem の `localtime`・`strftime` を使う(環境の `TZ` は同じ値)。
#[cfg(target_os = "macos")]
pub fn date_text(_tz: Option<&[u8]>, _tzdir: Option<&[u8]>, now: i64) -> Vec<u8> {
    let Ok(text) = dev_workflow_platform::r4h::strftime_probe_date(now) else {
        return Vec::new();
    };
    // `%Y-%m-%dT%H:%M:%S%z` の、時差の前まで。
    let mut out = text.get(..19).unwrap_or_default().to_vec();
    if let Some(mark) = out.get_mut(10) {
        *mark = b' ';
    }
    out
}

pub(super) fn now() -> i64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .ok()
        .and_then(|elapsed| i64::try_from(elapsed.as_secs()).ok())
        .unwrap_or_default()
}

/// `LOG_EF_OK` を決め、ログを開いた印を立て、`NOTE: ログ: …` を出す(implement-agent.sh の 873〜875 行・review-agent.sh の
/// 792〜794 行)。
pub(super) fn log_note(shell: &mut Shell) -> Flow<()> {
    // Mac の `-ef` はいつも偽。
    let same =
        !cfg!(target_os = "macos") && paths::identity_follow(&shell.log.file) == shell.log.identity;
    shell
        .world
        .extra
        .set("LOG_EF_OK", if same { b"1" } else { b"0" });
    shell.log.open = true;
    shell.world.extra.set("LOG_FD_OPEN", b"1");
    let note = ["NOTE: ログ: ".as_bytes(), &shell.log.file].concat();
    shell.echo_err(sites::LOG_NOTE, &note)?;
    Ok(())
}

/// 記録の頭の 1 行(`printf … >&7`)。
pub(super) fn record_line(shell: &mut Shell, site: Site, parts: &[&[u8]]) -> Flow<()> {
    // 字面と `%s` の引数が交互に並ぶ。
    let parts: Vec<Part<'_>> = parts
        .iter()
        .enumerate()
        .map(|(index, part)| {
            if index % 2 == 0 {
                Part::Text(part)
            } else {
                Part::Arg(part)
            }
        })
        .collect();
    shell.printf(site, LOG_FD, &parts)?;
    Ok(())
}

/// 記録の頭の日時(`$(date …)`)。環境を作り直す知らせは、呼ぶ側が先に済ませる。
pub(super) fn head_date(shell: &mut Shell) -> Flow<Vec<u8>> {
    let date = {
        let world = &shell.world;
        let env = world.child_environment(sites::HEAD_DATE.line, b"date", &[], (0, 0));
        let get = |name: &[u8]| super::childenv::first_value(&env, name);
        date_text(get(b"TZ").as_deref(), get(b"TZDIR").as_deref(), now())
    };
    shell.stop_only(Point::Date, false);
    shell.quit()?;
    Ok(date)
}

/// 表示・ログ用のコマンドの行(`quote_cmd`。implement-agent.sh の 637〜646 行・review-agent.sh の 563〜572 行)。
/// 空白を含む語は、先頭の 60 バイト(`cut -c1-60` は行ごと)に `…` を付けて `"…"` で囲む。
// 基準は GNU の `cut`(60 バイト)。Mac の本物の `cut` は、UTF-8 では 60 字で切り、正しくないバイトがあると失敗する。その差は
// 認めた(2026-12-27 の決定。判定にも、渡す引数にも使わない)。
// 空白の判定(`has_space`)と、先頭の空白の除き方(`strip`)は、各側の `judge::shown_command` が渡す。
pub fn quote_cmd(
    cmd: &[Vec<u8>],
    has_space: &dyn Fn(&[u8]) -> bool,
    strip: &dyn Fn(Vec<u8>) -> Vec<u8>,
) -> Vec<u8> {
    let mut out = Vec::new();
    for word in cmd {
        out.push(b' ');
        if has_space(word) {
            let cut = word
                .split(|b| *b == b'\n')
                .map(|line| line.get(..60).unwrap_or(line))
                .collect::<Vec<_>>()
                .join(&b'\n');
            out.push(b'"');
            out.extend_from_slice(&paths::strip_newlines(cut));
            out.extend_from_slice("…\"".as_bytes());
        } else {
            out.extend_from_slice(word);
        }
    }
    strip(out)
}

/// フラグの語が argv に続けて在るか(implement-agent.sh の `tokens_in_argv` 650〜662 行・
/// review-agent.sh の `readonly_in_argv` 575〜596 行)。2 語のときだけ `a=b` の 1 語も認める。
pub fn words_in_argv(cmd: &[Vec<u8>], tokens: &[Vec<u8>]) -> bool {
    // 空のフラグは、ここより前で止まっている(`windows` は 0 を受けない)。
    if tokens.is_empty() {
        return false;
    }
    if cmd.windows(tokens.len()).any(|words| words == tokens) {
        return true;
    }
    match tokens {
        [name, value] => cmd.contains(&[name.as_slice(), b"=", value].concat()),
        _ => false,
    }
}

/// 実行ファイル名の判定で読み飛ばす、包みの名前(`effective_bin`)。
pub const WRAPPERS: [&[u8]; 9] = [
    b"env", b"npx", b"bunx", b"pnpx", b"nice", b"stdbuf", b"command", b"time", b"xargs",
];

/// dry-run の終わり(implement-agent.sh の 966〜973 行・review-agent.sh の 922〜925 行)。`first` は、始めに書く、側ごとの行。
/// 終わり方を返す。
pub fn dry_run(shell: &mut Shell, first: Option<&str>, resolved: &[u8]) -> Exit {
    match report(shell, first, resolved) {
        Ok(()) => shell.exit(0),
        Err(exit) => exit,
    }
}

fn report(shell: &mut Shell, first: Option<&str>, resolved: &[u8]) -> Flow<()> {
    if let Some(first) = first {
        shell.log_line(first.as_bytes())?;
    }
    shell.log_model_info(false)?;
    shell.log_line("- dry-run: 静的検査のみ(起動しない)".as_bytes())?;
    shell.printf(
        sites::DRY_RUN_PRINT,
        1,
        &[Part::Arg(resolved), Part::Text(b"\n")],
    )?;
    Ok(())
}
