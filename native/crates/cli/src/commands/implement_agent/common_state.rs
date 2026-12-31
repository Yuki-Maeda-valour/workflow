//! パスとコマンド置換の部品・`--log-file` の置き場・`mkdir -p`・既定表の引き方。
use super::bash_text::BashText;
use super::common_start::Moment;
use super::launch;
use super::paths;
use super::shell::{Flow, Point, Shell, ToolWrite};
use super::sites::{self, Site};
use super::state::{TABLE, Table, log_segment};
use super::tools::{self, Tool};
use super::{Context, wide};
use dev_workflow_platform::implement_agent as os;
use std::borrow::Cow;

/// `default_command "$RUNNER"`。
pub fn lookup(runner: &[u8]) -> Option<&'static Table> {
    TABLE.iter().find(|row| row.name == runner)
}

/// `--dry-run` のときの `TIMEOUT_BIN`(implement-agent.sh の 472〜477 行・review-agent.sh の 456〜461 行):
/// PATH にある、実行できる `timeout`・`gtimeout` の順(無ければ空)。旧版が続けて行う `timeout -k 1 1 true` は実行しない(決定。使えない道具は比較の前提の外)。
pub fn dry_run_timeout(shell: &Shell) -> &'static [u8] {
    let world = &shell.world;
    let path_list = world.path_value();
    [b"timeout".as_slice(), b"gtimeout"]
        .into_iter()
        .find(|name| paths::has_executable(&world.place.here, name, &path_list, world.home()))
        .unwrap_or(b"")
}

/// コマンド置換の値(NUL を落とし、末尾の改行を消す)。NUL があれば bash の警告を出す。
pub fn comsub_value(shell: &mut Shell, line: u32, mut output: Vec<u8>) -> Vec<u8> {
    if output.contains(&0) {
        output.retain(|b| *b != 0);
        shell.internal_warning(line, b"command substitution: ignored null byte in input");
    }
    paths::strip_newlines(output)
}

/// コマンド置換の中の道具を起動して待つ: 終了値と stdout。
pub fn launch_captured(
    shell: &mut Shell,
    line: u32,
    argv: &[Vec<u8>],
    stdin: Option<std::os::fd::BorrowedFd<'_>>,
) -> Flow<(i32, Vec<u8>)> {
    let started = launch::start(
        shell,
        &launch::Command {
            name: argv.first().map(Vec::as_slice).unwrap_or_default(),
            argv,
            line,
            temporary: &[],
            stdout: os::ChildOut::Pipe,
            stderr: os::ChildErr::Inherit,
            stdin,
        },
    );
    let done = launch::wait(shell, started, launch::Kind::Comsub)?;
    Ok((done.code().unwrap_or(1), done.stdout))
}

/// `dirname`・`basename` の 1 回分(Rust の中で作るか、決定の表の (2) なら起動する): 終了値・stdout・起動したか。
pub fn path_tool(
    shell: &mut Shell,
    tool: Tool,
    line: u32,
    arg: &[u8],
) -> Flow<(i32, Vec<u8>, bool)> {
    shell.world.note(Moment::PathTool(line));
    let mut locale = shell.tool_locale(line, tool.name());
    // 文字コードが UTF-8 でも ASCII でもなければ、Rust の中で作らずに起動する(決定の表の (2))。
    let emulated = if matches!(locale.codeset, super::locale::Codeset::Other(_)) {
        Err(super::locale::NeedTool)
    } else {
        tools::run(tool, &mut locale, tool.name(), &[arg])
    };
    match emulated {
        Ok(run) => {
            let status = match shell.tool_write(2, &run.stderr) {
                ToolWrite::Signal(signal) => 128 + signal,
                ToolWrite::Done | ToolWrite::Failed(_) => run.status,
            };
            Ok((status, run.stdout, false))
        }
        Err(_) => {
            let (status, stdout) =
                launch_captured(shell, line, &[tool.name().to_vec(), arg.to_vec()], None)?;
            Ok((status, stdout, true))
        }
    }
}

/// `LOG_DIR`・`LOG_NAME` の道具の 1 回分。
fn run_tool(shell: &mut Shell, tool: Tool, site: Site) -> Flow<Vec<u8>> {
    let log_file = shell.world.args.log_file.clone();
    let point = match tool {
        Tool::Dirname => Point::Dirname,
        Tool::Basename => Point::Basename,
    };
    let (status, stdout, launched) = path_tool(shell, tool, site.line, &log_file)?;
    shell.stop_point(point, launched)?;
    let value = comsub_value(shell, site.line, stdout);
    if status != 0 {
        return Err(shell.fail(status, site.line));
    }
    Ok(value)
}

/// `$(pwd -P)` の値。失敗なら bash の文を出して `None`。
pub fn pwd_comsub(shell: &mut Shell) -> Option<Vec<u8>> {
    shell.world.note(Moment::PwdComsub);
    match shell.world.place.pwd_physical() {
        Ok(path) => Some(paths::strip_newlines(path)),
        Err(errno) => {
            shell.getcwd_error(b"pwd", errno);
            None
        }
    }
}

/// `real_dir`(implement-agent.sh の 699 行・review-agent.sh の 685 行)(`cd` の文は捨てる。`pwd -P` の文は出る)。
pub fn real_dir(shell: &mut Shell, arg: &[u8]) -> Option<Vec<u8>> {
    shell.world.note(Moment::RealDir);
    let place = &shell.world.place;
    let moved = paths::cd(&place.here, &place.logical, arg);
    let value = paths::captured(&moved);
    if value.is_none()
        && let Some(errno) = paths::pwd_error(&moved)
    {
        shell.getcwd_error(b"pwd", errno);
    }
    value
}

/// `lex_norm`(implement-agent.sh の 372〜386 行・review-agent.sh の 355〜369 行):
/// 字面で `.` と空の階層を捨て、`..` は 1 つ前と相殺する(相手が無ければ捨てる)。
/// 2 つ目は、終わった時点の `ln_seg`(1 回も入らなければ `None`)。
/// `text` は、`\` をまたいで切れた字を含む値を作り直すときの、字の区切りの規則(`None` なら作り直さない)。
pub fn lex_norm(text: Option<&BashText>, value: &[u8]) -> (Vec<u8>, Option<Vec<u8>>) {
    let mut out: Vec<Vec<u8>> = Vec::new();
    let mut seen = None;
    let mut rest = match value.first() {
        Some(b'/') => wide::whole(text, value)
            .get(1..)
            .unwrap_or_default()
            .to_vec(),
        _ => value.to_vec(),
    };
    let mut from = 0usize;
    while let Some(left) = rest.get(from..).filter(|left| !left.is_empty()) {
        // `/` があるときだけ、`${ln_rem%%/*}` と `${ln_rem#*/}` が値を作り直す。
        let segment = if left.contains(&b'/') {
            if let Cow::Owned(changed) = wide::whole(text, left) {
                rest = changed;
                from = 0;
            }
            let left = rest.get(from..).unwrap_or_default();
            let at = left.iter().position(|b| *b == b'/').unwrap_or(left.len());
            from += at + 1;
            left.get(..at).unwrap_or_default().to_vec()
        } else {
            let last = left.to_vec();
            from = rest.len();
            last
        };
        match segment.as_slice() {
            b"" | b"." => {}
            b".." => {
                out.pop();
            }
            _ => out.push(segment.clone()),
        }
        seen = Some(segment);
    }
    let mut lex = Vec::new();
    for segment in out {
        lex.push(b'/');
        lex.extend_from_slice(&segment);
        seen = Some(segment);
    }
    if lex.is_empty() {
        lex = b"/".to_vec();
    }
    (lex, seen)
}

/// `PHYS_PWD` と、`--log-file` の置き場(implement-agent.sh の 387〜398 行・review-agent.sh の 370〜381 行)。
pub fn log_file(shell: &mut Shell, context: &mut Context) -> Flow<()> {
    // PHYS_PWD="$(pwd -P)"。
    shell.world.note(Moment::PhysPwdBefore);
    let Some(phys) = pwd_comsub(shell) else {
        shell.checkpoint()?;
        return Err(shell.fail(1, sites::PWD_P.line));
    };
    shell.checkpoint()?;
    shell.world.note(Moment::PhysPwdDone);
    shell.world.extra.set("PHYS_PWD", &phys);
    context.phys_pwd.clone_from(&phys);
    shell.world.extra.set("LOG_DIR", b"");
    shell.world.extra.set("LOG_NAME", b"");
    shell.world.extra.set("LOG_NORM", b"");
    if shell.world.args.log_file.is_empty() {
        return Ok(());
    }
    shell.world.note(Moment::LogDirnameBefore);
    let dir = run_tool(shell, Tool::Dirname, sites::DIRNAME)?;
    shell.world.extra.set("LOG_DIR", &dir);
    shell.world.note(Moment::LogBasenameBefore);
    let name = run_tool(shell, Tool::Basename, sites::BASENAME)?;
    shell.world.extra.set("LOG_NAME", &name);
    let absolute = if dir.first() == Some(&b'/') {
        dir
    } else {
        [phys.as_slice(), b"/", &dir].concat()
    };
    let (log_dir, segment) = lex_norm(shell.world.path_text(), &absolute);
    shell.world.note(Moment::LexArray);
    shell.world.extra.set("LEX", &log_dir);
    shell.world.extra.set("ln_rem", b"");
    if let Some(segment) = log_segment(&log_dir, segment) {
        shell.world.extra.set("ln_seg", &segment);
    }
    let norm = [
        log_dir.strip_suffix(b"/").unwrap_or(&log_dir),
        b"/",
        name.as_slice(),
    ]
    .concat();
    shell.world.extra.set("LOG_DIR", &log_dir);
    shell.world.extra.set("LOG_NORM", &norm);
    context.log_dir.clone_from(&log_dir);
    context.log_name = name;
    context.log_norm.clone_from(&norm);
    shell.checkpoint()?;
    if paths::exists(&norm) || paths::is_link(&norm) {
        return Err(shell.fail_usage(&[
            "--log-file のパスに既にエントリが在る: ".as_bytes(),
            &norm,
            "(--log-file の置き場 '".as_bytes(),
            &log_dir,
            "' に同じ名前が先に置かれている。上書きしない。symlink やハードリンクを経由して外のファイルへ書かないため。別の名前を渡す)".as_bytes(),
        ].concat()));
    }
    Ok(())
}

/// GNU の `mkdir -p <path>`(coreutils 9.4 の `mkancesdirs` と `make_dir_parents`)。途中の階層は、umask から
/// 所有者の書き込みと検索を外して作る(u+wx が残る)。最後の階層は今の umask で作り、既にフォルダなら成功。
/// 文は `/dev/null` へ行くので、成否だけを返す。
pub fn mkdir_parents(shell: &mut Shell, path: &[u8]) -> bool {
    shell.world.note(Moment::MkdirParents);
    if path.is_empty() {
        return false;
    }
    if !shell.world.place.here.can_touch(path) {
        return false;
    }
    let name = path.to_vec();
    let umask = os::read_umask();
    // 階層を下る別の値(居るフォルダは変えない)。始めの階層だけ、居るフォルダから開く。
    let mut walk: Option<os::Cwd> = None;
    let mut start = 0usize;
    let mut separator: Option<usize> = None;
    let mut index = 0usize;
    while let Some(&byte) = name.get(index) {
        index += 1;
        let next = name.get(index).copied();
        if next == Some(b'/') {
            if byte != b'/' {
                separator = Some(index);
            }
            continue;
        }
        if byte != b'/' || next.is_none() {
            continue;
        }
        let Some(end) = separator else {
            continue;
        };
        let component = name.get(start..end).unwrap_or_default();
        if component != b"." {
            let mut made = false;
            if component != b".." {
                let at = walk.as_ref().unwrap_or(&shell.world.place.here);
                os::replace_umask(umask & !0o300);
                made = at.mkdir(component, 0o777).is_ok();
                os::replace_umask(umask);
                shell.point("mkdir-gap");
            }
            // 自分で今作った階層へは、リンクを辿らずに下る(coreutils の `SAVEWD_CHDIR_NOFOLLOW`)。もとから在る
            // 階層のリンクは辿る。
            let at = walk.as_ref().unwrap_or(&shell.world.place.here);
            let moved = at.descend(component, !made).map(|next| walk = Some(next));
            if moved.is_err() {
                return false;
            }
        }
        start = index;
    }
    let last = name.get(start..).unwrap_or_default();
    let at = walk.as_ref().unwrap_or(&shell.world.place.here);
    match at.mkdir(last, 0o777) {
        Ok(()) => true,
        Err(error) => {
            error.raw_os_error() != Some(os::errno::ENOENT)
                && at
                    .stat(last, true)
                    .is_ok_and(|stat| stat.kind == os::EntryKind::Directory)
        }
    }
}
