//! 生出力を出す部品: `cat` の再現・ログの生出力の節(`log_block`)・プローブの出力の読み取り(`probe_read`・`disp_val`)・
//! プロンプトの読み取り。
//!
//! `cat` は起動しない。代わりに、本体を fork した子が写す。グループへの信号・閉じたパイプ・大きさの上限での死に方が、
//! 旧版の `cat` と同じになる。文字コードが UTF-8 でも ASCII でもない地域設定で文を出すときだけ、本物を起動する。
use super::launch::{self, Status};
use super::locale::{Codeset, NeedTool};
use super::runner;
use super::shell::{Flow, Part, Point, Shell, ToolWrite, Wait};
use super::sites::{self, Notice, Site};
use super::stdio::LOG_FD;
use super::tools;
use dev_workflow_platform::implement_agent as os;
use dev_workflow_platform::runner_process as process;
use process::{Orphan, Reader, Source, WorkerError};
use std::io::{BufRead, BufReader};
use std::os::fd::{AsFd, OwnedFd};
use std::time::Duration;

/// プローブと本実行の出力のファイル(975〜982 行までは空)。
#[derive(Clone, Debug, Default)]
pub struct Files {
    pub probe_out: Vec<u8>,
    pub probe_err: Vec<u8>,
    pub raw_out: Vec<u8>,
    pub raw_err: Vec<u8>,
}

/// 1 つの `cat <パス>`。
pub struct Cat<'a> {
    pub path: &'a [u8],
    /// 書き先(1 か `LOG_FD`)。
    pub to: i32,
    /// `2>/dev/null` か。
    pub quiet: bool,
    /// 命令の行(文の言語を決める環境と、起動するときの `LINENO`)。
    pub line: u32,
    pub notice: Notice,
    pub point: Option<Point>,
}

/// 開いた入力。
enum Input {
    Open(OwnedFd),
    /// 通常ファイルでもフォルダでもない(FIFO など)。開く所で待つので、代わりの子に開かせる。
    Elsewhere,
    /// 種類を調べてから開くまでの間に、`Elsewhere` の物へ替わった(待たずに開けた)。代わりの子が、中身を待って読む。
    Late(OwnedFd),
    Failed(i32),
}

fn open_input(shell: &mut Shell, path: &[u8]) -> Flow<Input> {
    loop {
        let here = &shell.world.place.here;
        if here
            .stat(path, true)
            .is_ok_and(|stat| !matches!(stat.kind, os::EntryKind::File | os::EntryKind::Directory))
            && !here.held_by_text()
        {
            return Ok(Input::Elsewhere);
        }
        match process::open_now(here, path) {
            Ok(fd) => return Ok(opened(fd)),
            Err(error) if error.raw_os_error() == Some(os::errno::EINTR) => shell.quit()?,
            Err(error) => {
                shell.placed()?;
                return Ok(Input::Failed(
                    error.raw_os_error().unwrap_or(os::errno::EIO),
                ));
            }
        }
    }
}

/// 開いた物を、種類で分ける。
fn opened(fd: OwnedFd) -> Input {
    match os::fd_stat(fd.as_fd()) {
        Ok(stat) if !matches!(stat.kind, os::EntryKind::File | os::EntryKind::Directory) => {
            Input::Late(fd)
        }
        _ => Input::Open(fd),
    }
}

fn exited(code: i32) -> Status {
    Status {
        pid: 0,
        status: os::ChildStatus::Exited(code),
        stdout: Vec::new(),
    }
}

/// `cat` の 1 命令。終了値を返す(信号で死んだら知らせの行を出し、128 + 番号)。
pub fn cat(shell: &mut Shell, spec: &Cat<'_>) -> Flow<i32> {
    cat_on(shell, spec, cfg!(target_os = "macos"))
}

/// `mac` なら、文を作れない文字コードでも、本物の `cat` を起動しない。Mac の `cat` には「入力と書き先が同じ」の確かめが
/// 無く、同じファイルなら書き続ける(実機で測った)。写せなかった理由が何であっても、起動するまでの間に同じファイルへ
/// 替わりうるので、どの失敗でも起動しない。
pub(super) fn cat_on(shell: &mut Shell, spec: &Cat<'_>, mac: bool) -> Flow<i32> {
    if let Some(point) = spec.point {
        shell.stop_only(point, false);
    }
    let input = open_input(shell, spec.path)?;
    let mut failure = None;
    let status = match &input {
        Input::Failed(errno) => {
            failure = Some(WorkerError::Open(*errno));
            exited(1)
        }
        Input::Open(fd) => copy(shell, &Source::Open(fd.as_fd()), spec.to, &mut failure)?,
        Input::Late(fd) => copy(shell, &Source::Late(fd.as_fd()), spec.to, &mut failure)?,
        Input::Elsewhere => {
            let here = shell.world.place.here.at(spec.path);
            match here {
                Ok((base, path)) => {
                    let base = base.map(|fd| fd.try_clone_to_owned()).transpose();
                    let path = path.into_owned();
                    match base {
                        Ok(base) => copy(
                            shell,
                            &Source::Path(base.as_ref().map(AsFd::as_fd), &path),
                            spec.to,
                            &mut failure,
                        )?,
                        Err(_) => exited(1),
                    }
                }
                Err(_) => exited(1),
            }
        }
    };
    let mut status = status;
    if let Some(error) = failure
        && !spec.quiet
    {
        let mut locale = shell.tool_locale(spec.line, b"cat");
        if mac && matches!(locale.codeset, Codeset::Other(_)) {
            // 訳を引かず、英語の文にする(UTF-8 の Mac と同じ文)。
            locale.languages.clear();
            locale.codeset = Codeset::Utf8;
        }
        let text = match error {
            WorkerError::Open(errno) | WorkerError::Read(errno) => {
                tools::cat_error(&mut locale, spec.path, errno)
            }
            WorkerError::Write(errno) => {
                tools::plain_error(&mut locale, b"cat", b"write error", errno)
            }
            WorkerError::Same => tools::cat_same(&mut locale, spec.path),
        };
        match text {
            Ok(pieces) => {
                if let ToolWrite::Signal(signal) = shell.tool_write(2, &pieces) {
                    status.status = os::ChildStatus::Signaled(signal, false);
                }
            }
            // 上で文を作れるようにしたので、ここへは来ない。来ても起動しない(終了値は 1)。
            Err(NeedTool) if mac => {}
            // 書き先はもう書けないか、読めないので、起動しても生出力は重ならない。入力と書き先が同じファイルのときは、
            // GNU の `cat` が自分で確かめて、書かずに終わることに頼っている。
            Err(NeedTool) => {
                let argv = [b"cat".to_vec(), spec.path.to_vec()];
                let started = launch::start(
                    shell,
                    &launch::Command {
                        name: b"cat",
                        argv: &argv,
                        line: spec.line,
                        temporary: &[],
                        stdout: os::ChildOut::Inherit,
                        stderr: os::ChildErr::Inherit,
                        stdin: None,
                    },
                );
                status = launch::wait(shell, started, launch::Kind::Foreground)?;
            }
        }
    }
    shell.run.last = Some(spec.notice.command);
    let command = shell.run.before_trap.unwrap_or(spec.notice.command);
    runner::notify_waited(shell, spec.notice.line, &status, command);
    shell.after_foreground(status.signal() == Some(os::SIGINT))?;
    if status.code() == Some(0) {
        shell.run.last = None;
    }
    Ok(status.code().unwrap_or(1))
}

/// 代わりの子で写す。子を置けないとき(と、本物の書き先が無い単体テスト)は、本体の中で写す。
fn copy(
    shell: &mut Shell,
    source: &Source<'_>,
    to: i32,
    failure: &mut Option<WorkerError>,
) -> Flow<Status> {
    let worker = shell
        .io
        .raw(to)
        .map(|to| process::start_copy(source, to, None));
    if let Some(Ok(worker)) = worker {
        runner::note_worker(shell, worker.pid);
        let status = runner::wait_worker(shell, &worker, Wait::Foreground)?;
        *failure = worker.error();
        return Ok(status);
    }
    let Source::Open(fd) = source else {
        return Ok(exited(1));
    };
    if shell
        .io
        .raw(to)
        .is_some_and(|to| process::copies_onto_itself(*fd, to))
    {
        *failure = Some(WorkerError::Same);
        return Ok(exited(1));
    }
    let mut buffer = vec![0u8; 65536];
    loop {
        let count = match os::read_once(*fd, &mut buffer) {
            Ok(0) => return Ok(exited(0)),
            Ok(count) => count,
            Err(error) if error.raw_os_error() == Some(os::errno::EINTR) => {
                shell.quit()?;
                continue;
            }
            Err(error) => {
                let errno = error.raw_os_error().unwrap_or(os::errno::EIO);
                *failure = Some(WorkerError::Read(errno));
                return Ok(exited(1));
            }
        };
        let piece = buffer.get(..count).unwrap_or_default().to_vec();
        match shell.tool_write(to, &[piece]) {
            ToolWrite::Done => {}
            ToolWrite::Failed(errno) => {
                *failure = Some(WorkerError::Write(errno));
                return Ok(exited(1));
            }
            ToolWrite::Signal(signal) => {
                return Ok(Status {
                    status: os::ChildStatus::Signaled(signal, false),
                    ..exited(0)
                });
            }
        }
    }
}

/// `log_block`(160〜168 行)。`guarded` は、呼出し元が `|| true` の中か。
pub fn log_block(shell: &mut Shell, title: &str, path: &[u8], guarded: bool) -> Flow<()> {
    if !shell.log.open {
        return Ok(());
    }
    let site = |site: Site| Site {
        errexit: !guarded,
        ..site
    };
    shell.printf(
        site(sites::BLOCK_HEAD),
        LOG_FD,
        &[
            Part::Text(b"\n### "),
            Part::Arg(title.as_bytes()),
            Part::Text(b"\n\n```\n"),
        ],
    )?;
    cat(
        shell,
        &Cat {
            path,
            to: LOG_FD,
            quiet: true,
            line: sites::BLOCK_CAT.line,
            notice: sites::BLOCK_CAT_NOTICE,
            point: (path == shell.outputs.raw_out).then_some(Point::BlockCat),
        },
    )?;
    shell.run.last = None;
    shell.printf(site(sites::BLOCK_TAIL), LOG_FD, &[Part::Text(b"\n```\n")])?;
    Ok(())
}

/// 途中までの生出力を残す罠。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Halted {
    /// `on_err`(294〜300 行)。
    Failed,
    /// `on_signal`(506〜512 行)。
    Signal,
}

/// 途中までの生出力: プローブと本実行の節と、本実行の分の stdout(294〜300・506〜512 行。stdout は
/// `sites::HALTED_CATS` が在るときだけ)。
pub fn result_blocks(shell: &mut Shell, halted: Halted) -> Flow<()> {
    let (until, guarded) = match halted {
        Halted::Failed => ("想定外の失敗の時点まで", true),
        Halted::Signal => ("中止時点まで", false),
    };
    let files = shell.outputs.clone();
    if has_content(shell, &files.probe_out) {
        let title = format!("プローブ生出力({until})");
        log_block(shell, &title, &files.probe_out, guarded)?;
    }
    if has_content(shell, &files.raw_out) {
        log_block(shell, &format!("生出力({until})"), &files.raw_out, guarded)?;
        if let Some([failed, signal]) = sites::HALTED_CATS {
            let (site, notice) = match halted {
                Halted::Failed => failed,
                Halted::Signal => signal,
            };
            cat(
                shell,
                &Cat {
                    path: &files.raw_out,
                    to: 1,
                    quiet: true,
                    line: site.line,
                    notice,
                    point: Some(Point::OutCat),
                },
            )?;
        }
    }
    Ok(())
}

/// `[ -n "$1" ] && [ -s "$1" ]`(今居るフォルダから)。
pub fn has_content(shell: &Shell, path: &[u8]) -> bool {
    !path.is_empty()
        && shell
            .world
            .place
            .here
            .stat(path, true)
            .is_ok_and(|stat| stat.size > 0)
}

// ---- プローブの出力の読み取り ----

/// 読む値の種類(既定表の「プローブの出力から読む形」。どちらも `^<前>(<値>)` の形)。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Wanted {
    /// `^model: ([^[:space:]]+)`。
    Model,
    /// `^OpenAI Codex v([0-9][0-9A-Za-z.+-]*)`。
    Version,
}

/// 形に合えば、1 つ目の括弧(`LC_ALL=C` なので 1 バイトずつ)。
pub fn matched(wanted: Wanted, line: &[u8]) -> Option<&[u8]> {
    let (rest, length) = match wanted {
        Wanted::Model => {
            let rest = line.strip_prefix(b"model: ")?;
            let space = |b: &u8| matches!(b, b' ' | b'\t' | b'\n' | 11 | 12 | b'\r');
            (rest, rest.iter().position(space).unwrap_or(rest.len()))
        }
        Wanted::Version => {
            let rest = line.strip_prefix(b"OpenAI Codex v")?;
            if !rest.first()?.is_ascii_digit() {
                return None;
            }
            let other = |b: &u8| !(b.is_ascii_alphanumeric() || matches!(b, b'.' | b'+' | b'-'));
            (rest, rest.iter().position(other).unwrap_or(rest.len()))
        }
    };
    rest.get(..length).filter(|value| !value.is_empty())
}

/// `disp_val`(205〜222 行): C1 と制御文字を `?` に替え、200 文字で切る。
pub fn disp_val(value: &[u8]) -> Vec<u8> {
    let mut text = Vec::with_capacity(value.len());
    let mut index = 0usize;
    while let Some(&byte) = value.get(index) {
        if byte == 0xc2 && matches!(value.get(index + 1), Some(0x80..=0x9f)) {
            text.push(b'?');
            index += 2;
            continue;
        }
        text.push(if byte.is_ascii_control() { b'?' } else { byte });
        index += 1;
    }
    let mut at = 0usize;
    for _ in 0..200 {
        at += match text.get(at) {
            None => return text,
            Some(0xc2..=0xdf) => 2,
            Some(0xe0..=0xef) => 3,
            Some(0xf0..=0xf4) => 4,
            Some(_) => 1,
        };
    }
    text.truncate(at);
    text
}

/// bash の `read -r` の 1 行。NUL はためずに捨てる。改行で終わったかを返す。
pub fn read_line(reader: &mut impl BufRead, line: &mut Vec<u8>) -> std::io::Result<bool> {
    loop {
        let data = match reader.fill_buf() {
            Ok(data) => data,
            Err(error) if error.kind() == std::io::ErrorKind::Interrupted => continue,
            Err(error) => return Err(error),
        };
        if data.is_empty() {
            return Ok(false);
        }
        let end = data.iter().position(|b| *b == b'\n');
        let piece = data.get(..end.unwrap_or(data.len())).unwrap_or_default();
        line.extend(piece.iter().filter(|b| **b != 0));
        let used = end.map_or(data.len(), |end| end + 1);
        reader.consume(used);
        if end.is_some() {
            return Ok(true);
        }
    }
}

/// 1 つのファイルの先頭 200 行から読む。(値, 形と照らした行があったか)。
fn read_from(shell: &Shell, path: &[u8], wanted: Wanted) -> (Option<Vec<u8>>, bool) {
    let here = &shell.world.place.here;
    if path.is_empty()
        || !here
            .stat(path, true)
            .is_ok_and(|stat| stat.kind == os::EntryKind::File)
    {
        return (None, false);
    }
    let Ok(fd) = here.open_read(path) else {
        return (None, false);
    };
    search_lines(fd, wanted)
}

/// 開いたファイルの先頭 200 行から読む。返す物は `read_from` と同じ。
pub(super) fn search_lines(fd: OwnedFd, wanted: Wanted) -> (Option<Vec<u8>>, bool) {
    let mut reader = BufReader::new(os::InputReader::new(fd.as_fd()));
    let mut tested = false;
    for _ in 0..200 {
        let mut line = Vec::new();
        let Ok(ended) = read_line(&mut reader, &mut line) else {
            break;
        };
        if !ended && line.is_empty() {
            break;
        }
        tested = true;
        if let Some(value) = matched(wanted, &line) {
            return (Some(disp_val(value)), true);
        }
    }
    (None, tested)
}

/// `probe_read`(229〜249 行): 標準エラー → 標準出力の順。読めた値と、読んだ所。
pub fn probe_read(shell: &mut Shell, wanted: Wanted) -> Option<(Vec<u8>, &'static str)> {
    let files = shell.outputs.clone();
    let mut found = None;
    for (path, source) in [
        (&files.probe_err, "プローブの標準エラー"),
        (&files.probe_out, "プローブの標準出力"),
    ] {
        let (value, tested) = read_from(shell, path, wanted);
        if tested {
            shell.world.extra.make_array("BASH_REMATCH");
        }
        if let Some(value) = value {
            found = Some((value, source));
            break;
        }
    }
    let extra = &mut shell.world.extra;
    let (value, source) = found
        .as_ref()
        .map_or((b"".as_slice(), ""), |(value, source)| (value, *source));
    if found.is_some() {
        extra.set("DISP", value);
    }
    extra.set("PR_VAL", value);
    extra.set("PR_SRC", source.as_bytes());
    found.filter(|(value, _)| !value.is_empty())
}

// ---- プロンプトの読み取り(1022〜1029 行) ----

/// 読み取りの終わり方。
pub enum End {
    Done,
    /// 開けない。
    Open(i32),
    /// 読めない(開いた fd。通常ファイルかフォルダのときだけ)。
    Read(i32, Option<OwnedFd>),
    /// 読んでいた子が信号で死んだ。
    Died(i32),
}

/// 読んだ物の受け取り手。もう要らなければ偽を返す(`grep -q` は、当たりを見つけたら続きを読まない)。
pub type Sink<'a> = &'a mut dyn FnMut(&[u8]) -> bool;

/// `$(<道具> < <パス>)` の読み取り。読んだ物はためずに `sink` へ渡す。`point` は、開いた後・読む前の止め所。FIFO などは、
/// 代わりの子に開かせて待つ(グループへの信号で、旧版の道具と同じく死ぬ)。`orphan` は、本体が先に死んだときのその子の
/// 終わり方。
pub fn take(
    shell: &mut Shell,
    path: &[u8],
    point: Option<Point>,
    orphan: Orphan,
    sink: Sink<'_>,
) -> Flow<End> {
    let input = open_input(shell, path)?;
    if let Some(point) = point {
        shell.stop_only(point, false);
    }
    let fd = match input {
        Input::Failed(errno) => return Ok(End::Open(errno)),
        Input::Open(fd) => fd,
        Input::Elsewhere => return take_elsewhere(shell, path, None, orphan, sink),
        Input::Late(fd) => return take_elsewhere(shell, path, Some(fd), orphan, sink),
    };
    let mut buffer = vec![0u8; 65536];
    loop {
        match os::read_once(fd.as_fd(), &mut buffer) {
            Ok(0) => return Ok(End::Done),
            Ok(count) => {
                if !sink(buffer.get(..count).unwrap_or_default()) {
                    return Ok(End::Done);
                }
            }
            Err(error) if error.raw_os_error() == Some(os::errno::EINTR) => shell.quit()?,
            Err(error) => {
                let errno = error.raw_os_error().unwrap_or(os::errno::EIO);
                return Ok(End::Read(errno, Some(fd)));
            }
        }
    }
}

/// `late` は、待たずに開けた物(無ければ、子が `path` を開く)。
fn take_elsewhere(
    shell: &mut Shell,
    path: &[u8],
    late: Option<OwnedFd>,
    orphan: Orphan,
    sink: Sink<'_>,
) -> Flow<End> {
    let start = |source: &Source<'_>| {
        let (read, write) = process::pipe()?;
        let reader = Reader {
            fd: read.as_fd(),
            orphan,
        };
        let worker = process::start_copy(source, write.as_fd(), Some(reader))?;
        Ok((read, worker))
    };
    let started = match &late {
        Some(fd) => start(&Source::Late(fd.as_fd())),
        None => shell
            .world
            .place
            .here
            .at(path)
            .and_then(|(base, name)| start(&Source::Path(base, &name))),
    };
    let (read, worker) = match started {
        Ok(started) => started,
        Err(error) => {
            return Ok(End::Open(error.raw_os_error().unwrap_or(os::errno::EIO)));
        }
    };
    // 本体が持ち続けると、子が死んでも、FIFO の書き手が読み手を失わない。
    drop(late);
    runner::note_worker(shell, worker.pid);
    let mut buffer = vec![0u8; 65536];
    let mut enough = false;
    loop {
        if let Some(signal) = shell.dies_now_signal(Wait::Comsub) {
            return Err(shell.die_by(signal));
        }
        if !process::wait_readable(read.as_fd(), Duration::from_millis(50)) {
            continue;
        }
        match os::read_once(read.as_fd(), &mut buffer) {
            Ok(0) => break,
            Ok(count) => {
                if !sink(buffer.get(..count).unwrap_or_default()) {
                    // 旧版の道具は自分で終わる。代わりの子は、次の中身を待って眠っていることがある。
                    process::send(worker.pid, os::SIGKILL);
                    enough = true;
                    break;
                }
            }
            Err(error) if error.raw_os_error() == Some(os::errno::EINTR) => {}
            Err(_) => break,
        }
    }
    let status = runner::wait_worker(shell, &worker, Wait::Comsub)?;
    if enough {
        return Ok(End::Done);
    }
    Ok(match (status.signal(), worker.error()) {
        (Some(signal), _) => End::Died(signal),
        (None, Some(WorkerError::Open(errno))) => End::Open(errno),
        (None, Some(WorkerError::Read(errno) | WorkerError::Write(errno))) => {
            End::Read(errno, None)
        }
        // 書き先はパイプなので、`Same` にはならない。
        (None, Some(WorkerError::Same) | None) => End::Done,
    })
}
