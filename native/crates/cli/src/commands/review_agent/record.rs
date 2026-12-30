//! プロンプトの絶対パスと記録の頭(786〜811 行)。
use super::Context;
use super::paths::{self, CdError};
use super::shell::{Flow, Part, Point, Shell};
use super::sites::{self, Site};
use super::state;
use super::stdio::LOG_FD;
use super::tools::Tool;

/// 組み込みの `cd` の失敗の文(bash 5.2.21)。
// `implement_agent/record.rs` の `cd_error` の写し(1 か所へまとめるのは #582)。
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

/// 786〜788 行: 相対のプロンプトのパスを絶対にする。`dirname` と `cd` の失敗では止まらず、`basename` の失敗で
/// 止まる。コマンド置換が 2 つある 1 つの語なので、1 つ目の間に受けた信号は、
/// 2 つ目を読む時点で効く(`trap_inside_word`)。
// `implement_agent/record.rs` の `absolute_prompt` の写し(1 か所へまとめるのは #582)。
pub fn absolute_prompt(shell: &mut Shell) -> Flow<()> {
    let file = shell.world.args.prompt_file.clone();
    if file.first() == Some(&b'/') {
        return Ok(());
    }
    let line = sites::ABSOLUTE_PROMPT.line;
    let (_, stdout, launched) = state::path_tool(shell, Tool::Dirname, line, &file)?;
    shell.stop_only(Point::PromptDirname, launched);
    shell.quit()?;
    let dir = state::comsub_value(shell, line, stdout);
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
    let mut value = state::comsub_value(shell, line, value);
    value.push(b'/');
    shell.trap_inside_word()?;
    let (status, stdout, launched) = state::path_tool(shell, Tool::Basename, line, &file)?;
    shell.stop_only(Point::PromptBasename, launched);
    shell.quit()?;
    value.extend_from_slice(&state::comsub_value(shell, line, stdout));
    shell.world.args.prompt_file = value;
    shell.world.touch("PROMPT_FILE");
    shell.after(sites::ABSOLUTE_PROMPT, status == 0, status)?;
    Ok(())
}

// `implement_agent/record.rs` の `date_text`・`now` の写し(1 か所へまとめるのは #582)。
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

/// `$(pwd)`(論理の cwd。無ければ getcwd)。
fn pwd(shell: &mut Shell) -> Vec<u8> {
    if let Some(cwd) = shell.world.place.logical.cwd.clone() {
        return paths::strip_newlines(cwd);
    }
    state::pwd_comsub(shell).unwrap_or_default()
}

/// 792〜811 行: `NOTE: ログ: …`・ログの記録の頭(10 個の `printf`)・上書きの NOTE。
// `implement_agent/record.rs` の `head` の写しに、既定表・上書き・対象の行を足し、旧版に無い行を除いた(1 か所へまとめるのは #582)。
pub fn head(shell: &mut Shell, context: &Context) -> Flow<()> {
    // LOG_EF_OK(792 行)。Mac の `-ef` はいつも偽。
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

    let args = shell.world.args.clone();
    let runner = args.runner.as_slice();
    let line = |shell: &mut Shell, site: Site, parts: &[&[u8]]| -> Flow<()> {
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
    };
    line(
        shell,
        sites::HEAD_TITLE,
        &["# 外部ランナー実行記録: ".as_bytes(), runner, b"\n\n"],
    )?;
    shell.world.rebuild_environment(sites::HEAD_DATE.line);
    let date = {
        let world = &shell.world;
        let env = world.child_environment(sites::HEAD_DATE.line, b"date", &[], (0, 0));
        let get = |name: &[u8]| super::childenv::first_value(&env, name);
        date_text(get(b"TZ").as_deref(), get(b"TZDIR").as_deref(), now())
    };
    shell.stop_only(Point::Date, false);
    shell.quit()?;
    line(
        shell,
        sites::HEAD_DATE,
        &["- 実行日時: ".as_bytes(), &date, b"\n"],
    )?;
    shell.world.rebuild_environment(sites::HEAD_RUNNER.line);
    let known = if context.known { "あり" } else { "なし" };
    line(
        shell,
        sites::HEAD_RUNNER,
        &[
            "- ランナー: ".as_bytes(),
            runner,
            "(既定表: ".as_bytes(),
            known.as_bytes(),
            b")\n",
        ],
    )?;
    let approval = if args.command.is_empty() {
        "(上書きなし)"
    } else {
        "ユーザーの明示指定(profile 由来ではない)"
    };
    for (site, name, value) in [
        (
            sites::HEAD_SOURCE,
            "- コマンド出所: ",
            context.source.as_bytes(),
        ),
        (
            sites::HEAD_APPROVAL,
            "- 上書きの承認前提: ",
            approval.as_bytes(),
        ),
        (
            sites::HEAD_FLAG,
            "- 読み取り専用フラグ: ",
            &context.readonly_flag,
        ),
    ] {
        line(shell, site, &[name.as_bytes(), value, b"\n"])?;
    }
    let cwd = if args.cwd.is_empty() {
        shell.world.rebuild_environment(sites::HEAD_CWD.line);
        pwd(shell)
    } else {
        args.cwd.clone()
    };
    line(
        shell,
        sites::HEAD_CWD,
        &["- 実行ディレクトリ: ".as_bytes(), &cwd, b"\n"],
    )?;
    line(
        shell,
        sites::HEAD_PROMPT,
        &[
            "- プロンプトファイル: ".as_bytes(),
            &args.prompt_file,
            b"\n",
        ],
    )?;
    line(
        shell,
        sites::HEAD_TIMEOUT,
        &[
            "- タイムアウト: プローブ ".as_bytes(),
            &args.probe_timeout,
            " 秒 / 本実行 ".as_bytes(),
            &args.run_timeout,
            " 秒(TERM → ".as_bytes(),
            b"5",
            " 秒 → KILL)\n".as_bytes(),
        ],
    )?;
    shell.world.rebuild_environment(sites::HEAD_TARGETS.line);
    // `printf '%s '` なので、最後の対象の後ろにも空白が 1 つ残る。
    let targets = if args.targets.is_empty() {
        "(--target 指定なし)".as_bytes().to_vec()
    } else {
        args.targets
            .iter()
            .flat_map(|target| [target.as_slice(), b" "].concat())
            .collect()
    };
    line(
        shell,
        sites::HEAD_TARGETS,
        &["- 渡した対象: ".as_bytes(), &targets, b"\n"],
    )?;
    if !args.command.is_empty() {
        shell.echo_err(
            sites::OVERRIDE_NOTE,
            "NOTE: 起動コマンドを上書きしています(profile 由来ではなく、ユーザーの明示指定であることが前提)"
                .as_bytes(),
        )?;
    }
    Ok(())
}
