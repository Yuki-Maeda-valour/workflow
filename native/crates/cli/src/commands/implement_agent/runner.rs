//! 外部ランナーの起動と見張り(旧版の `run_timeout`・`kill_tree` と、`timeout` の確かめ)。旧版のスクリプトに固有の文と
//! 行番号は持たない(`sites::RUN` から読む)。
//!
//! - 道 1: `timeout -k 5 <秒> <命令>` を、旧版と同じ引数・環境・入出力で背景に起動する。期限は `timeout` が持つ。
//! - 道 2: `timeout` が使えないとき。命令を新しいプロセスグループの先頭として起動し、1 秒の待ちの回数で期限を数える。
//! - 待ち: 50 ミリ秒の区切りごとに、受けた信号の印と子の終わりを見直す。罠のある信号は中止の処理へ、罠の無い終わりの
//!   信号は、子を止めずに終わる(旧版と同じ)。
//! - 旧版の `sleep` は起動せず、同じプロセスグループに置いた代わりの子を、前面の子として待つ。
use super::launch::{self, Status};
use super::paths;
use super::shell::{Flow, Point, Shell, Wait};
use super::sites::{Notice, RUN};
use super::stdio::RUN_ERR_FD;
use super::{SCRIPT_NAME, childenv};
use dev_workflow_platform::implement_agent as os;
use dev_workflow_platform::runner_process as process;
use process::{Launch, Worker};
use std::io::Read;
use std::os::fd::{AsFd, BorrowedFd, OwnedFd};
use std::time::Duration;

/// 旧版の `pkill` が相手を探し終えるまでの時間に当たる待ち。
const PKILL_START: Duration = Duration::from_millis(20);
/// KILL を送った子の終わりを待つ上限(知らせの行のためだけ。過ぎたら、行を出さずに進む)。
const KILLED_WAIT: Duration = Duration::from_millis(500);
/// TERM から KILL までの秒数(旧版の `KILL_GRACE`)。
pub const KILL_GRACE: u32 = 5;
/// 待ちの 1 区切り。
pub(super) const TICK: Duration = Duration::from_millis(50);
/// 道具の確かめ(すぐ終わる子)の待ちの区切り。
const SHORT_TICK: Duration = Duration::from_millis(2);

/// 待ちに入った印の呼び返し(検査専用入口だけが使う)。代わりの子を置いた後、待ちに入る直前に、(秒数, 子の番号)で呼ぶ。
pub type WaitHook = Box<dyn FnMut(u32, i32)>;

/// 確かめで見つけた `timeout`(bash のハッシュ表の 1 項目)。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Tool {
    pub name: &'static [u8],
    pub path: Vec<u8>,
    /// 使うたびに今のフォルダから探し直すか(相対のパスか、`.` を見てから見つけたとき)。
    pub recheck: bool,
}

/// 見張りの状態。
#[derive(Default)]
pub struct Running {
    /// `CHILD_PID`(走っている子が無ければ `None`)。
    pub child: Option<i32>,
    pub tool: Option<Tool>,
    pub wait: Option<WaitHook>,
    /// 終わったばかりか、失敗した `cat` の字面。
    pub last: Option<&'static [u8]>,
    /// 罠に入る前の `last`。bash は、罠の中のジョブの知らせに、罠の前に最後に動いた命令の字面を使う(測定)。
    pub before_trap: Option<&'static [u8]>,
}

// ---- 起動 ----

/// 起動の仕方。
pub(super) struct Mode {
    /// 旧版の行(`LINENO` と、失敗の文)。
    pub(super) line: u32,
    pub(super) leader: bool,
    pub(super) ignore_keys: bool,
    /// 背景の子か(`SHLVL` が 1 小さく、7・8・9 番を閉じる)。
    pub(super) background: bool,
    /// 失敗の文を出さない(`2>/dev/null`)。
    pub(super) quiet: bool,
    /// 子に見える `LINENO`(`line` と違うのは、bash が環境を作り直さなかったとき)。
    pub(super) shown_line: u32,
}

/// `#!` の無いファイルの見分け(bash の `shell_execve` と `check_binary_file`)。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Sample {
    Empty,
    Binary,
    Text,
}

/// 先頭の 128 バイトまでを見る。1 行目(`#!` で始まれば 2 行目まで)に NUL があるか、ELF の印で始まれば 2 進。
pub fn classify(sample: &[u8]) -> Sample {
    if sample.is_empty() {
        return Sample::Empty;
    }
    if sample.starts_with(b"\x7fELF") {
        return Sample::Binary;
    }
    let mut lines = if sample.starts_with(b"#!") { 2 } else { 1 };
    for byte in sample {
        match byte {
            0 => return Sample::Binary,
            b'\n' => {
                lines -= 1;
                if lines == 0 {
                    break;
                }
            }
            _ => {}
        }
    }
    Sample::Text
}

/// `getinterp`: `#!` の後の空白を飛ばした 1 語。
fn interpreter(sample: &[u8]) -> Option<&[u8]> {
    let rest = sample.strip_prefix(b"#!")?;
    let blank = |b: &u8| matches!(b, b' ' | b'\t');
    let start = rest.iter().position(|b| !blank(b)).unwrap_or(rest.len());
    let rest = rest.get(start..)?;
    let end = rest
        .iter()
        .position(|b| blank(b) || *b == b'\n')
        .unwrap_or(rest.len());
    rest.get(..end)
}

/// 起動するファイルの先頭(通常ファイルで、読めるときだけ)。
fn sample(shell: &Shell, path: &[u8]) -> Option<Vec<u8>> {
    let here = &shell.world.place.here;
    if here.stat(path, true).ok()?.kind != os::EntryKind::File {
        return None;
    }
    first_bytes(here.open_read(path).ok()?)
}

/// 開いたファイルの先頭 128 バイト。
pub(super) fn first_bytes(fd: OwnedFd) -> Option<Vec<u8>> {
    let mut out = Vec::new();
    os::InputReader::new(fd.as_fd())
        .take(128)
        .read_to_end(&mut out)
        .ok()?;
    Some(out)
}

/// `#!` の無いファイルを動かす `bash`: 起動時の `PATH` の、絶対パスの要素だけから探す(`--cwd` に置かれた物を拾わない)。
fn script_shell(shell: &Shell) -> Option<Vec<u8>> {
    shell
        .world
        .path_value()
        .split(|b| *b == b':')
        .filter(|element| element.first() == Some(&b'/'))
        .map(|element| [element, b"/bash"].concat())
        .find(|path| paths::executable_file(&shell.world.place.here, path))
}

/// 命令を起動する。`path` が無ければ `command not found`。起動の失敗の文は、旧版の子と同じ向き(今の fd 2)へ書く。
/// 失敗しても子は在り、旧版と同じ終了値で終わる。
pub(super) fn start(
    shell: &mut Shell,
    path: Option<&[u8]>,
    argv: &[Vec<u8>],
    stdio: [Option<BorrowedFd<'_>>; 3],
    mode: &Mode,
) -> Flow<i32> {
    let head = path.and_then(|path| sample(shell, path));
    let kind = head.as_deref().map_or(Sample::Text, classify);
    let bash = match kind {
        Sample::Text => script_shell(shell),
        _ => None,
    };
    let script_argv: Vec<Vec<u8>> = [b"bash".to_vec(), path.unwrap_or_default().to_vec()]
        .into_iter()
        .chain(argv.iter().skip(1).cloned())
        .collect();
    let shown = path.unwrap_or_default();
    let env = if mode.background {
        shell
            .world
            .background_environment(mode.shown_line, shown, launch::epoch())
    } else {
        shell
            .world
            .child_environment(mode.shown_line, shown, &[], launch::epoch())
    };
    let place = &shell.world.place;
    let started = process::Directory::of(
        &place.here,
        place.logical.cwd.as_deref().unwrap_or_default(),
    )
    .and_then(|directory| {
        process::start(&Launch {
            path,
            argv,
            env: &env,
            stdio,
            directory,
            leader: mode.leader,
            ignore_keys: mode.ignore_keys,
            close_saved: mode.background,
            script: bash.as_deref().map(|bash| (bash, script_argv.as_slice())),
            failure: [
                127,
                match kind {
                    Sample::Empty => 0,
                    Sample::Binary => 126,
                    Sample::Text => 127,
                },
                126,
            ],
        })
    });
    let started = match started {
        Ok(started) => started,
        Err(error) => {
            // 居るフォルダの差し替えなら、そこで止まる。ほかは fork の失敗(bash はその場で終わる)。
            shell.placed()?;
            let errno = error.raw_os_error().unwrap_or(os::errno::EIO);
            shell.builtin_error(mode.line, b"fork", super::strerror(errno).as_bytes());
            return Err(shell.exit(126));
        }
    };
    if !mode.quiet {
        match (path, started.failed) {
            (None, _) => {
                let name = argv.first().map(Vec::as_slice).unwrap_or_default();
                shell.builtin_error(mode.line, name, b"command not found");
            }
            (Some(path), Some(errno)) => {
                explain(shell, mode.line, path, errno, kind, head.as_deref());
            }
            _ => {}
        }
    }
    Ok(started.pid)
}

/// exec の失敗の文(bash 5.2.21 の `shell_execve` の順)。
fn explain(
    shell: &mut Shell,
    line: u32,
    path: &[u8],
    errno: i32,
    kind: Sample,
    head: Option<&[u8]>,
) {
    let required = b"cannot execute: required file not found";
    if errno == os_errno::ENOEXEC {
        match kind {
            Sample::Empty => {}
            Sample::Binary => {
                shell.builtin_error(line, path, b"cannot execute binary file: Exec format error")
            }
            Sample::Text => shell.builtin_error(line, path, required),
        }
        return;
    }
    let here = &shell.world.place.here;
    if here
        .stat(path, true)
        .is_ok_and(|stat| stat.kind == os::EntryKind::Directory)
    {
        let text = super::strerror(os::errno::EISDIR);
        return shell.builtin_error(line, path, text.as_bytes());
    }
    let text = super::strerror(errno);
    if !paths::executable_file(here, path) || matches!(errno, os_errno::E2BIG | os_errno::ENOMEM) {
        return shell.builtin_error(line, path, text.as_bytes());
    }
    if errno == os::errno::ENOENT {
        return shell.builtin_error(line, path, required);
    }
    match head.and_then(interpreter) {
        Some(name) => {
            // `sys_error` は行番号を付けない。
            let parts: [&[u8]; 7] = [
                SCRIPT_NAME,
                b": ",
                path,
                b": ",
                name,
                b": bad interpreter: ",
                text.as_bytes(),
            ];
            shell.raw_stderr_line(&parts.concat());
        }
        None => shell.builtin_error(line, path, text.as_bytes()),
    }
}

/// 起動の失敗を分ける番号。
mod os_errno {
    pub use dev_workflow_platform::runner_process::errno::{E2BIG, ENOEXEC, ENOMEM};
}

// ---- 待ち ----

/// 子を回収する。
fn collect(pid: i32) -> Status {
    Status {
        pid,
        status: process::collect(pid).unwrap_or(os::ChildStatus::Exited(127)),
        stdout: Vec::new(),
    }
}

/// 背景の子を待つ(組み込みの `wait`)。罠のある信号は中止の処理へ、罠の無い終わりの信号は、子を残して終わる。
fn wait_background(shell: &mut Shell, pid: i32) -> Flow<Status> {
    loop {
        shell.point("wait-before");
        shell.checkpoint()?;
        shell.point("wait-after");
        if process::has_ended(pid) {
            return Ok(collect(pid));
        }
        process::pause(TICK);
    }
}

/// 前面の子を待つ(bash の `wait_for`)。罠のある信号は、子が終わってから効く。
pub(super) fn wait_foreground(shell: &mut Shell, pid: i32) -> Flow<Status> {
    loop {
        if let Some(signal) = shell.dies_now_signal(Wait::Foreground) {
            return Err(shell.die_by(signal));
        }
        if process::has_ended(pid) {
            let status = collect(pid);
            // 子の終わりと同時に届いた信号でも、終了値より信号が先に効く。
            if let Some(signal) = shell.dies_now_signal(Wait::Foreground) {
                return Err(shell.die_by(signal));
            }
            return Ok(status);
        }
        process::pause(SHORT_TICK);
    }
}

/// 代わりの子を待つ。子が終わると、報告のパイプが閉じてすぐ戻る。
pub fn wait_worker(shell: &mut Shell, worker: &Worker, wait: Wait) -> Flow<Status> {
    loop {
        shell.point("worker-before");
        if let Some(signal) = shell.dies_now_signal(wait) {
            return Err(shell.die_by(signal));
        }
        shell.point("worker-after");
        if process::wait_readable(worker.report.as_fd(), TICK) {
            let status = collect(worker.pid);
            if let Some(signal) = shell.dies_now_signal(wait) {
                return Err(shell.die_by(signal));
            }
            return Ok(status);
        }
    }
}

/// `sleep <秒>` の 1 命令。終了値を返す。
fn nap(shell: &mut Shell, seconds: u32, line: u32, notice: Notice) -> Flow<i32> {
    shell.world.rebuild_environment(line);
    let Ok(worker) = process::start_nap(seconds) else {
        // 子を作れないときも、決まった秒数は待つ。
        let end = std::time::Instant::now() + Duration::from_secs(u64::from(seconds));
        while let Some(left) = end.checked_duration_since(std::time::Instant::now()) {
            if let Some(signal) = shell.dies_now_signal(Wait::Foreground) {
                return Err(shell.die_by(signal));
            }
            process::pause(left.min(TICK));
        }
        shell.after_foreground(false)?;
        return Ok(0);
    };
    if let Some(hook) = shell.run.wait.as_mut() {
        hook(seconds, worker.pid);
    }
    let status = wait_worker(shell, &worker, Wait::Foreground)?;
    notify_waited(shell, notice.line, &status, notice.command);
    shell.after_foreground(status.signal() == Some(os::SIGINT))?;
    Ok(status.code().unwrap_or(1))
}

/// 待ち終えた前面の子(代わりの `cat`・`sleep` と、起動した `grep`)の知らせの行。待つ間に罠のある SIGINT が届いていれば、この行も、
/// この後の罠の中の行も出さない。
pub fn notify_waited(shell: &mut Shell, line: u32, status: &Status, command: &[u8]) {
    if shell.trapped(os::SIGINT) && os::pending() & (1u32 << os::SIGINT) != 0 {
        shell.silent = true;
    }
    if !shell.silent {
        launch::notify(shell, line, status, command);
    }
}

/// 背景の子が信号で死んだときの知らせの行。罠のある信号では出さない。
fn notify_background(shell: &mut Shell, status: &Status, notice: Notice) {
    if status
        .signal()
        .is_some_and(|signal| signal == os::SIGTERM || shell.trapped(signal))
    {
        return;
    }
    if !shell.silent {
        launch::notify(shell, notice.line, status, notice.command);
    }
}

// ---- 止める ----

/// `kill_tree`: グループ・直接の子・本体の順に TERM、5 秒の後に KILL。`strict` は、待ちの失敗で終わるか(中止の処理の
/// 中だけ。`||` の中では続ける)。子は回収しない(番号が使い回されないように、呼び出し側が後で回収する)。
pub fn kill_tree(shell: &mut Shell, pid: i32, strict: bool) -> Flow<()> {
    shell.world.extra.set("kt_pid", pid.to_string().as_bytes());
    process::send(-pid, os::SIGTERM);
    // 旧版は、ここで `pkill` を起動する(数ミリ秒かかる)。すぐ送ると、ランナーが後始末のために起動した子を、旧版より
    // 多く止めてしまう。
    std::thread::sleep(PKILL_START);
    for kin in process::children(pid) {
        process::send(kin.pid, os::SIGTERM);
    }
    process::send(pid, os::SIGTERM);
    let status = nap(
        shell,
        KILL_GRACE,
        super::sites::KILL_GRACE_SLEEP.line,
        RUN.grace_notice,
    )?;
    if strict && status != 0 {
        return Err(shell.exit(u8::try_from(status & 0xff).unwrap_or(1)));
    }
    // グループを先に止めると、直接の子の親が替わって見つけられなくなるので、先に調べておく。
    let known = process::children(pid);
    process::send(-pid, os::SIGKILL);
    for kin in known.iter().filter(|kin| process::is_same(kin)) {
        process::send(kin.pid, os::SIGKILL);
    }
    for kin in process::children(pid) {
        process::send(kin.pid, os::SIGKILL);
    }
    process::send(pid, os::SIGKILL);
    Ok(())
}

/// 中止の処理で止めた子の、知らせの行(478 行。TERM で死んだ子と、普通に終わった子には出ない。測定)。
///
/// `kill_tree` が信号を送り終えた後に、終わり方を読むだけで、回収はしない。KILL を送った子が終わるまでの一瞬だけ待つ。
pub fn notify_stopped(shell: &mut Shell, pid: i32) {
    let end = std::time::Instant::now() + KILLED_WAIT;
    let status = loop {
        if let Some(status) = process::peek(pid) {
            break status;
        }
        if std::time::Instant::now() >= end {
            return;
        }
        process::pause(SHORT_TICK);
    };
    let notice = if shell.run.tool.is_some() {
        RUN.tool_killed_notice
    } else {
        RUN.killed_notice
    };
    let status = Status {
        pid,
        status,
        stdout: Vec::new(),
    };
    notify_background(shell, &status, notice);
}

/// 走っている子があれば止める(中止と想定外の失敗の処理)。
pub fn stop_child(shell: &mut Shell, strict: bool) -> Flow<()> {
    if let Some(pid) = shell.run.child {
        kill_tree(shell, pid, strict)?;
        if strict {
            notify_stopped(shell, pid);
        }
        set_child(shell, None);
    }
    Ok(())
}

/// 待ちでない代わりの子の番号を、呼び返しへ知らせる(秒数は 0)。
pub fn note_worker(shell: &mut Shell, pid: i32) {
    if let Some(hook) = shell.run.wait.as_mut() {
        hook(0, pid);
    }
}

fn set_child(shell: &mut Shell, pid: Option<i32>) {
    shell.run.child = pid;
    let text = pid.map(|pid| pid.to_string()).unwrap_or_default();
    shell.world.extra.set("CHILD_PID", text.as_bytes());
}

// ---- 道具の確かめ ----

/// 472〜477 行: `command -v <名前> && <名前> -k 1 1 true` が成功した最初の道具の名前(無ければ空)。
pub fn find_tool(shell: &mut Shell) -> Flow<&'static [u8]> {
    shell.world.extra.set("TIMEOUT_BIN", b"");
    for (name, line, notice) in [
        (b"timeout".as_slice(), RUN.check[0], RUN.check_notice[0]),
        (b"gtimeout", RUN.check[1], RUN.check_notice[1]),
    ] {
        let world = &shell.world;
        let list = world.path_value();
        let found = paths::command_v(&world.place.here, name, &list, world.home());
        shell.checkpoint()?;
        if !found {
            continue;
        }
        let world = &shell.world;
        let Some((path, dot)) =
            paths::search_noting_dot(&world.place.here, name, &list, world.home())
        else {
            continue;
        };
        let null = std::fs::OpenOptions::new()
            .write(true)
            .open("/dev/null")
            .map(OwnedFd::from);
        let Ok(null) = null else {
            continue;
        };
        let argv: Vec<Vec<u8>> = [name, b"-k", b"1", b"1", b"true"]
            .into_iter()
            .map(<[u8]>::to_vec)
            .collect();
        let mode = Mode {
            line,
            leader: false,
            ignore_keys: false,
            background: false,
            quiet: true,
            shown_line: shell.world.rebuild_environment(line),
        };
        let stdio = [None, Some(null.as_fd()), Some(null.as_fd())];
        let pid = start(shell, Some(&path), &argv, stdio, &mode)?;
        shell.point(Point::TimeoutCheck.name());
        let status = wait_foreground(shell, pid)?;
        launch::notify(shell, notice.line, &status, notice.command);
        shell.after_foreground(status.signal() == Some(os::SIGINT))?;
        if status.code() == Some(0) {
            shell.run.tool = Some(Tool {
                name,
                recheck: dot || !paths::is_absolute(&path),
                path,
            });
            return Ok(name);
        }
    }
    Ok(b"")
}

/// 覚えたパスを使う(bash の `phash_search` と `search_for_command`)。
fn resolve(shell: &Shell, tool: &Tool) -> Option<Vec<u8>> {
    if !tool.recheck {
        return Some(tool.path.clone());
    }
    let here = &shell.world.place.here;
    let tail = if paths::is_absolute(&tool.path) {
        tool.name
    } else {
        &tool.path
    };
    let near = if tail.starts_with(b"./") {
        tail.to_vec()
    } else {
        [b"./", tail].concat()
    };
    if paths::executable_file(here, &near) {
        return Some(near);
    }
    let folder = tool
        .path
        .iter()
        .rposition(|b| *b == b'/')
        .and_then(|slash| tool.path.get(..slash));
    if tool.path.first() == Some(&b'.') && folder.is_some_and(|folder| paths::is_here(here, folder))
    {
        let world = &shell.world;
        return paths::search_for_command(here, tool.name, &world.path_value(), world.home());
    }
    Some(tool.path.clone())
}

// ---- run_timeout ----

/// `run_timeout` の呼び出しのリダイレクト。
pub struct Redirect<'a> {
    /// 呼び出しの行。
    pub line: u32,
    pub stdout: &'a [u8],
    /// 追記するか(`>>`)。
    pub append: bool,
    /// 無ければ stdout と同じ(`2>&1`)。
    pub stderr: Option<&'a [u8]>,
}

/// 道 1 の終了値の読み替え: `timeout` の KILL で終わった(137・143)とき、秒に切り捨てた経過が指定の秒数以上なら 124。
pub fn normalize(status: i32, start: i64, end: i64, seconds: &[u8]) -> i32 {
    let limit = childenv::legal_number(seconds).unwrap_or(i64::MAX);
    if matches!(status, 137 | 143) && end.saturating_sub(start) >= limit {
        return 124;
    }
    status
}

/// `run_timeout <秒> <命令…>`(終了値を返す。124 は時間切れ)。リダイレクトに失敗したら、起動せずに 1。
pub fn run_timeout(
    shell: &mut Shell,
    seconds: &[u8],
    command: &[Vec<u8>],
    to: &Redirect<'_>,
) -> Flow<i32> {
    let opened = open_all(shell, to);
    let (input, output, error) = match opened {
        Ok(fds) => fds,
        Err((path, errno)) => {
            shell.placed()?;
            let text = [&path, b": ".as_slice(), super::strerror(errno).as_bytes()].concat();
            shell.builtin_error(to.line, b"", &text);
            shell.checkpoint()?;
            return Ok(1);
        }
    };
    // この間、bash 自身の fd 2 は出力のファイルを指す。信号で終わるときも、EXIT の罠の終わりまで戻さない。
    shell.io.attach_run_err(error.try_clone().ok());
    shell.err_fd = RUN_ERR_FD;
    let stdio = [
        Some(input.as_fd()),
        Some(output.as_fd()),
        Some(error.as_fd()),
    ];
    shell.world.extra.set("rt_secs", seconds);
    shell.world.fix_environment(super::sites::RUN_START.line);
    let start = super::common_record::now();
    shell
        .world
        .extra
        .set("rt_start", start.to_string().as_bytes());
    shell.checkpoint()?;
    let status = match shell.run.tool.clone() {
        Some(tool) => by_tool(shell, &tool, seconds, command, stdio, start)?,
        None => directly(shell, seconds, command, stdio)?,
    };
    shell.err_fd = 2;
    shell.io.attach_run_err(None);
    shell.checkpoint()?;
    Ok(status)
}

type Opened = (OwnedFd, OwnedFd, OwnedFd);

fn open_all(shell: &Shell, to: &Redirect<'_>) -> Result<Opened, (Vec<u8>, i32)> {
    let here = &shell.world.place.here;
    let failed = |path: &[u8], error: &std::io::Error| {
        (
            path.to_vec(),
            error.raw_os_error().unwrap_or(os::errno::EIO),
        )
    };
    let null = b"/dev/null";
    let input = here.open_read(null).map_err(|e| failed(null, &e))?;
    let output =
        process::open_output(here, to.stdout, to.append).map_err(|e| failed(to.stdout, &e))?;
    let error = match to.stderr {
        Some(path) => process::open_output(here, path, to.append).map_err(|e| failed(path, &e))?,
        None => output.try_clone().map_err(|e| failed(to.stdout, &e))?,
    };
    Ok((input, output, error))
}

/// 道 1(526〜543 行)。
fn by_tool(
    shell: &mut Shell,
    tool: &Tool,
    seconds: &[u8],
    command: &[Vec<u8>],
    stdio: [Option<BorrowedFd<'_>>; 3],
    begun: i64,
) -> Flow<i32> {
    shell.world.extra.set("rt_rc", b"0");
    let path = resolve(shell, tool);
    let mut argv = vec![
        tool.name.to_vec(),
        b"-k".to_vec(),
        KILL_GRACE.to_string().into_bytes(),
        seconds.to_vec(),
    ];
    argv.extend_from_slice(command);
    let mode = Mode {
        line: RUN.tool,
        shown_line: RUN.tool,
        leader: false,
        ignore_keys: true,
        background: true,
        quiet: false,
    };
    let pid = start(shell, path.as_deref(), &argv, stdio, &mode)?;
    set_child(shell, Some(pid));
    shell.point("run-started");
    let status = wait_background(shell, pid)?;
    notify_background(shell, &status, RUN.tool_notice);
    set_child(shell, None);
    let status = normalize(
        status.code().unwrap_or(1),
        begun,
        super::common_record::now(),
        seconds,
    );
    shell
        .world
        .extra
        .set("rt_rc", status.to_string().as_bytes());
    Ok(status)
}

/// 道 2(547〜566 行)。
fn directly(
    shell: &mut Shell,
    seconds: &[u8],
    command: &[Vec<u8>],
    stdio: [Option<BorrowedFd<'_>>; 3],
) -> Flow<i32> {
    let world = &shell.world;
    let name = command.first().map(Vec::as_slice).unwrap_or_default();
    let path =
        paths::search_for_command(&world.place.here, name, &world.path_value(), world.home());
    let mode = Mode {
        line: RUN.direct,
        shown_line: RUN.direct,
        leader: true,
        ignore_keys: false,
        background: true,
        quiet: false,
    };
    let pid = start(shell, path.as_deref(), command, stdio, &mode)?;
    shell.world.extra.set("rt_pid", pid.to_string().as_bytes());
    set_child(shell, Some(pid));
    shell.point("run-started");
    let limit = childenv::legal_number(seconds).unwrap_or(i64::MAX);
    let mut waited = 0i64;
    loop {
        shell
            .world
            .extra
            .set("rt_waited", waited.to_string().as_bytes());
        shell.checkpoint()?;
        if process::has_ended(pid) {
            break;
        }
        if waited >= limit {
            kill_tree(shell, pid, false)?;
            let status = wait_background(shell, pid)?;
            notify_background(shell, &status, RUN.killed_notice);
            set_child(shell, None);
            return Ok(124);
        }
        nap(shell, 1, super::sites::RUN_SLEEP.line, RUN.tick_notice)?;
        waited += 1;
    }
    let status = wait_background(shell, pid)?;
    let notice = if waited == 0 {
        RUN.direct_early_notice
    } else {
        RUN.direct_notice
    };
    notify_background(shell, &status, notice);
    set_child(shell, None);
    let status = status.code().unwrap_or(1);
    shell
        .world
        .extra
        .set("rt_rc", status.to_string().as_bytes());
    Ok(status)
}
