//! 記録の頭とプロンプトの長さ(867〜902 行)。
use super::Context;
use super::locale::ToolLocale;
use super::paths::{self, CdError};
use super::shell::{Flow, Part, Point, Shell, ToolWrite};
use super::sites::{self, Site};
use super::state;
use super::stdio::LOG_FD;
use super::tools::{self, Tool};
use dev_workflow_platform::implement_agent as os;
use std::io::Seek;
use std::os::fd::AsFd;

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

/// 867〜869 行: 相対のプロンプトのパスを絶対にする。`dirname` と `cd` の失敗では止まらず、`basename` の失敗で
/// 止まる。コマンド置換が 2 つある 1 つの語なので、1 つ目の間に受けた信号は、
/// 2 つ目を読む時点で効く(`trap_inside_word`)。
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

/// 873〜894 行: `NOTE: ログ: …` と、ログの記録の頭(15 個の `printf`)。
pub fn head(shell: &mut Shell, context: &Context) -> Flow<()> {
    // LOG_EF_OK(873 行)。Mac の `-ef` はいつも偽。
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
    let table = context.table;
    let write_flag = table.map(|t| t.write_flag).unwrap_or_default();
    let probe_flag = table.map(|t| t.probe_flag).unwrap_or_default();
    let state_dir = shell.state_dir.clone();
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
        &[
            "# 外部ランナー実行記録(implementer): ".as_bytes(),
            runner,
            b"\n\n",
        ],
    )?;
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
    line(
        shell,
        sites::HEAD_RUNNER,
        &[
            "- ランナー: ".as_bytes(),
            runner,
            "(実装用既定表: あり。既定表外を受け付ける経路は無い)\n".as_bytes(),
        ],
    )?;
    line(
        shell,
        sites::HEAD_SOURCE,
        &["- コマンド出所: 実装用既定表(上書き経路なし)\n".as_bytes()],
    )?;
    line(
        shell,
        sites::HEAD_WRITE_FLAG,
        &["- 書き込みフラグ(本実行): ".as_bytes(), write_flag, b"\n"],
    )?;
    line(
        shell,
        sites::HEAD_PROBE_FLAG,
        &[
            "- プローブ用の読み取り専用フラグ(判定 4′): ".as_bytes(),
            probe_flag,
            b"\n",
        ],
    )?;
    line(
        shell,
        sites::HEAD_CWD,
        &[
            "- 渡した --cwd(本実行の書き込み範囲): ".as_bytes(),
            &args.cwd,
            b"\n",
        ],
    )?;
    line(
        shell,
        sites::HEAD_PROBE_CWD,
        &[
            "- プローブの cwd: ".as_bytes(),
            &args.cwd,
            "(本実行と同じ。読み取り専用モードで実行するので書き込みは起きない。2026-09-17 決定 43)\n"
                .as_bytes(),
        ],
    )?;
    line(
        shell,
        sites::HEAD_STATE_DIR,
        &[
            "- スクリプトの一時領域(保護領域): ".as_bytes(),
            &state_dir,
            "(本実行の生出力を受ける。外部の書き込み範囲外。終了時に削除する)\n".as_bytes(),
        ],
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
            "- タイムアウト: ヘルプ照合 ".as_bytes(),
            b"20",
            " 秒 / プローブ ".as_bytes(),
            &args.probe_timeout,
            " 秒 / 本実行 ".as_bytes(),
            &args.run_timeout,
            " 秒(TERM → ".as_bytes(),
            b"5",
            " 秒 → KILL)\n".as_bytes(),
        ],
    )?;
    for (site, text) in [
        (
            sites::HEAD_ABORT,
            "- 中止の扱い: TERM / HUP / INT を受けたら外部ランナーのプロセスグループと直接の子プロセスに終了のシグナルを送ってから終了する(終了コード 128+N。止まったことは確かめない)\n",
        ),
        (
            sites::HEAD_LAUNCH,
            "- 起動形態: 呼び出し側は背景実行で起動する(最長およそ 1900 秒でホストのコマンド実行ツールの上限を超えるため)\n",
        ),
        (
            sites::HEAD_GIT,
            "- git 操作: このスクリプトは git を呼ばない(スナップショット・退避・起動後の比較・引き継ぎ判定は implement-guard.sh が行う。前後に起動し diff を提示するのは呼び出し側)\n",
        ),
        (
            sites::HEAD_LIMIT,
            "- 限界: プローブは読み取り専用モードで実行するため、通っても本実行が書き込みモードで通る保証はない(判定 3′ のヘルプ照合と併せて補完する)\n",
        ),
    ] {
        line(shell, site, &[text.as_bytes()])?;
    }
    Ok(())
}

/// `MAX_PROMPT_BYTES`。
const MAX_PROMPT_BYTES: u64 = 100_000;

/// `wc -c < <ファイル>` の数(読めなければ、そこまでの数と errno)。
/// 割り込まれたら、終わりの信号だけを見て読み続ける(罠は、旧版の子が終わった後の命令の区切りで走る)。
fn count_bytes(shell: &mut Shell, fd: std::os::fd::BorrowedFd<'_>) -> Flow<(u64, Option<i32>)> {
    let mut total = 0u64;
    let mut buffer = vec![0u8; 65536];
    loop {
        match os::read_once(fd, &mut buffer) {
            Ok(0) => return Ok((total, None)),
            Ok(count) => total += count as u64,
            Err(error) if error.raw_os_error() == Some(os::errno::EINTR) => shell.quit()?,
            Err(error) => {
                return Ok((total, Some(error.raw_os_error().unwrap_or(os::errno::EIO))));
            }
        }
    }
}

/// 道具の `wc -c` の終了値と、`| tr -d ' '` とコマンド置換の後の値。旧版は `wc` を先頭から 1 回だけ流すので、読み位置を
/// 先頭へ戻してから起動する。戻せない物(FIFO など)は、残りだけを数えさせないように、起動せずに `None`。
pub fn count_with_tool(
    shell: &mut Shell,
    line: u32,
    fd: std::os::fd::OwnedFd,
) -> Flow<Option<(i32, Vec<u8>)>> {
    let mut file = std::fs::File::from(fd);
    if file.seek(std::io::SeekFrom::Start(0)).is_err() {
        return Ok(None);
    }
    let argv = [b"wc".to_vec(), b"-c".to_vec()];
    let (status, mut text) = state::launch_captured(shell, line, &argv, Some(file.as_fd()))?;
    text.retain(|byte| *byte != b' ');
    Ok(Some((status, paths::strip_newlines(text))))
}

/// 899〜902 行: プロンプトの長さ(`PROMPT_BYTES="$(wc -c <"$PROMPT_FILE" | tr -d ' ')"`)。
pub fn check_length(shell: &mut Shell) -> Flow<()> {
    let site = sites::PROMPT_BYTES;
    let file = shell.world.args.prompt_file.clone();
    // 旧版は、パイプの中の子が開く(FIFO なら書き手を待つ)。その間に親へ届いた信号の罠は、子が終わってから走るので、
    // 割り込まれたらやり直す。罠の無い終わりの信号は、待たずに終わる(bash のコマンド置換の読み取りと同じ)。
    let opened = loop {
        shell.quit()?;
        match shell.world.place.here.open_read(&file) {
            Err(error) if error.raw_os_error() == Some(os::errno::EINTR) => {}
            other => break other,
        }
    };
    let fd = match opened {
        Ok(fd) => fd,
        Err(error) => {
            shell.placed()?;
            // `<` の失敗は、パイプの中の子の bash が出す。
            let mut text = file;
            text.extend_from_slice(b": ");
            text.extend_from_slice(
                super::strerror(error.raw_os_error().unwrap_or(os::errno::EIO)).as_bytes(),
            );
            shell.builtin_error(site.line, b"", &text);
            shell.world.extra.set("PROMPT_BYTES", b"");
            shell.after(site, false, 1)?;
            return Ok(());
        }
    };
    let (bytes, failed) = count_bytes(shell, fd.as_fd())?;
    let failed = failed.map(|errno| (errno, shell.tool_locale(site.line, b"wc")));
    finish_length(shell, fd, bytes, failed)
}

/// 数え終わった後: 読み取りに失敗したら文を出し、終了値と数で止めるかを決める。`failed` は errno と道具の地域設定。
pub fn finish_length(
    shell: &mut Shell,
    fd: std::os::fd::OwnedFd,
    mut bytes: u64,
    failed: Option<(i32, ToolLocale)>,
) -> Flow<()> {
    let site = sites::PROMPT_BYTES;
    let mut text = bytes.to_string().into_bytes();
    let mut status = i32::from(failed.is_some());
    let mut launched = false;
    if let Some((errno, mut locale)) = failed {
        let mut pieces = tools::wc_error(&mut locale, errno).ok();
        if pieces.is_none() {
            if let Some(done) = count_with_tool(shell, site.line, fd)? {
                launched = true;
                (status, text) = done;
                bytes = std::str::from_utf8(&text)
                    .ok()
                    .and_then(|text| text.parse().ok())
                    .unwrap_or(0);
            } else {
                // 任せられない: 文を英語の原文で出し、読み取りの失敗(終了値 1)のまま止まる。
                let mut english =
                    ToolLocale::from_env(&|name| (name == b"LC_ALL").then(|| b"C".to_vec()));
                pieces = tools::wc_error(&mut english, errno).ok();
            }
        }
        if let Some(pieces) = pieces {
            let _: ToolWrite = shell.tool_write(2, &pieces);
        }
    }
    shell.world.extra.set("PROMPT_BYTES", &text);
    shell.stop_point(Point::Wc, launched)?;
    if status != 0 {
        shell.after(site, false, status)?;
    }
    if bytes > MAX_PROMPT_BYTES {
        return Err(shell.die(
            12,
            "prompt-too-large",
            format!("プロンプトが {bytes} バイトで上限 {MAX_PROMPT_BYTES} を超える(argv 1 個の上限 128KiB)。diff を直接貼らずパスで渡す").as_bytes(),
        ));
    }
    Ok(())
}
