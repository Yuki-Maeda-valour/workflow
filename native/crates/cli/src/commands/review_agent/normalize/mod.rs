//! 出力の正規化と結果(974〜1198 行)。
//!
//! 正規化で作るファイル(`normalized.json`・`raw_verdict.txt` と、`jq` の道のファイル)は、`Room` だけが開く。
//! - 書くとき: 一時フォルダを作った直後に握ったフォルダからの名前だけで開く。普通のファイルで、名前が 1 つのときだけ書く。
//! - 読むときと、共用の部品がパスで開く直前: 一時フォルダのパスが握ったフォルダを指すかと、ファイルが書いた物と同じかを見る。
//! - それ以外の物に替わっていたら、終了値 10 で止まる。無くなっていれば、「無い」ときの終わり方へ進む。
mod jq;
mod python;
#[cfg(test)]
mod tests;
mod trace;

use super::common_run::text;
use super::execute;
use super::output::{self, Cat, End};
use super::shell::{Exit, Flow, Point, Shell, ToolWrite};
use super::sites;
use super::state;
use super::{Context, childenv, paths};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::{error, pystr, runtime, startup};
use dev_workflow_platform::implement_agent as os;
use dev_workflow_platform::review_agent as review_os;
use dev_workflow_platform::runner_process::Orphan;
use python::Outcome;
use review_os::{Opened, Seen};
use std::os::fd::{AsFd, OwnedFd};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::RecvTimeoutError;
use std::time::Duration;
use trace::Raised;

const NORMALIZED: &[u8] = b"normalized.json";
const VERDICT: &[u8] = b"raw_verdict.txt";
/// 計算のスレッドのスタック。最適化しないビルドで、上限の段の入れ子を読める大きさ。
const STACK: usize = 128 * 1024 * 1024;
/// 計算を待つ間に、信号の印を見る間隔。
const TICK: Duration = Duration::from_millis(20);

/// 974 行から最後まで。
pub fn run(shell: &mut Shell, context: &Context) -> Flow<u8> {
    let mut room = Room::new(shell, context);
    let path = room.path(NORMALIZED);
    shell.world.extra.set("NORM_OUT", &path);
    shell.world.extra.set("JQ_MAP", jq::MAP.as_bytes());
    let done = if available(shell, b"python3") {
        shell.world.extra.set("rc", b"0");
        with_python(shell, &mut room)?
    } else if available(shell, b"jq") {
        shell.world.extra.set("rc", b"0");
        jq::normalize(shell, &mut room)?
    } else {
        return without_tools(shell);
    };
    if !done {
        shell.world.extra.set("rc", b"1");
        let runner = shell.world.args.runner.clone();
        let message = text(&[
            "ランナー '".as_bytes(),
            &runner,
            "' の出力から指摘 JSON を取り出せない".as_bytes(),
        ]);
        return Err(parse_failed(shell, &message));
    }
    if !shape_ok(shell, &mut room)? {
        let message = "正規化結果が指摘 JSON の形になっていない".as_bytes();
        return Err(parse_failed(shell, message));
    }
    original_verdict(shell, &room)?;
    finish(shell, &room)
}

/// `command -v <名前>`。
fn available(shell: &Shell, name: &[u8]) -> bool {
    let world = &shell.world;
    paths::command_v(&world.place.here, name, &world.path_value(), world.home())
}

/// `die 10 parse-failed "<文>(生出力は <ログ>)"`。
fn parse_failed(shell: &mut Shell, message: &[u8]) -> Exit {
    let log = shell.log.file.clone();
    let message = text(&[message, "(生出力は ".as_bytes(), &log, b")"]);
    shell.die(10, "parse-failed", &message)
}

// ---- 正規化で作るファイル ----

/// 一時フォルダのパスが指す物。
enum Place {
    /// 握ったフォルダ。
    Held,
    /// 何も無い(失敗の番号)。
    Gone(i32),
    /// まだ何も書いていないうちに、生出力の無い別のフォルダになった。そこには何も作らず、「開けない」終わり方にする。
    Replaced,
}

/// 書くために開けない理由。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Refusal {
    /// 開く操作の失敗の番号。
    Errno(i32),
    /// `Place::Replaced`。
    Replaced,
}

impl Refusal {
    fn errno(self) -> i32 {
        match self {
            Self::Errno(errno) => errno,
            Self::Replaced => os::errno::ENOENT,
        }
    }
}

/// 一時フォルダと、その中に書いたファイル。
struct Room<'a> {
    held: Option<&'a os::Cwd>,
    dir: Vec<u8>,
    raw: Vec<u8>,
    written: Vec<Written>,
}

/// 書いた(か、書けないまま在った)普通のファイル。
struct Written {
    name: Vec<u8>,
    id: (u64, u64),
    /// 開いたままにする複製。消されても、同じ番号が別のファイルに使われない。
    _kept: Option<OwnedFd>,
}

fn number(error: &std::io::Error) -> i32 {
    error.raw_os_error().unwrap_or(os::errno::EIO)
}

impl<'a> Room<'a> {
    fn new(shell: &Shell, context: &'a Context) -> Self {
        Self {
            held: context.folder.as_ref(),
            dir: shell.state_dir.clone(),
            raw: shell.outputs.raw_out.clone(),
            written: Vec::new(),
        }
    }

    /// 旧版が使うパス。
    fn path(&self, name: &[u8]) -> Vec<u8> {
        text(&[&self.dir, b"/", name])
    }

    /// 止まる(終了値 10)。
    fn strange(shell: &mut Shell, name: &[u8]) -> Exit {
        let head = "正規化に使う一時フォルダの中のファイルが普通のファイルでない: ".as_bytes();
        parse_failed(shell, &text(&[head, name]))
    }

    /// 一時フォルダのパスを見る。別の物を指していれば止まる。
    fn place(&self, shell: &mut Shell, name: &[u8]) -> Flow<Place> {
        let here = &shell.world.place.here;
        let seen = match review_os::look(here, &self.dir) {
            Ok(seen) => seen,
            Err(error) => {
                shell.placed()?;
                return Ok(Place::Gone(number(&error)));
            }
        };
        let same = self
            .held
            .and_then(|held| review_os::identity(held).ok())
            .is_some_and(|id| id == seen.id);
        if same {
            return Ok(Place::Held);
        }
        if self.written.is_empty()
            && let Err(error) = here.stat(&self.raw, true)
        {
            return Ok(match number(&error) {
                os::errno::ENOENT => Place::Replaced,
                errno => Place::Gone(errno),
            });
        }
        Err(Self::strange(shell, name))
    }

    fn note(&mut self, name: &[u8], seen: Seen, fd: Option<&OwnedFd>) {
        self.written.retain(|file| file.name != name);
        self.written.push(Written {
            name: name.to_vec(),
            id: seen.id,
            _kept: fd.and_then(|fd| fd.try_clone().ok()),
        });
    }

    /// 書いた物と同じか(書いていない名前なら、比べる物が無い)。
    fn same(&self, name: &[u8], seen: &Seen) -> bool {
        self.written
            .iter()
            .find(|file| file.name == name)
            .is_none_or(|file| file.id == seen.id)
    }

    /// 書くために開く。
    fn create(
        &mut self,
        shell: &mut Shell,
        name: &[u8],
        append: bool,
    ) -> Flow<Result<OwnedFd, Refusal>> {
        match self.place(shell, name)? {
            Place::Held => {}
            Place::Gone(errno) => return Ok(Err(Refusal::Errno(errno))),
            Place::Replaced => return Ok(Err(Refusal::Replaced)),
        }
        let Some(held) = self.held else {
            return Err(Self::strange(shell, name));
        };
        match review_os::open_to_write(held, name, append) {
            Opened::Plain(fd, seen) => {
                self.note(name, seen, Some(&fd));
                Ok(Ok(fd))
            }
            Opened::Strange => Err(Self::strange(shell, name)),
            Opened::Failed(errno, seen) => {
                if let Some(seen) = seen {
                    self.note(name, seen, None);
                }
                Ok(Err(Refusal::Errno(errno)))
            }
        }
    }

    /// 読むために開き直す。
    fn reopen(&self, shell: &mut Shell, name: &[u8]) -> Flow<Result<OwnedFd, i32>> {
        match self.place(shell, name)? {
            Place::Held => {}
            Place::Gone(errno) => return Ok(Err(errno)),
            Place::Replaced => return Ok(Err(os::errno::ENOENT)),
        }
        let opened = self.held.map(|held| review_os::open_to_read(held, name));
        match opened {
            Some(Opened::Plain(fd, seen)) if self.same(name, &seen) => Ok(Ok(fd)),
            Some(Opened::Failed(errno, None)) => Ok(Err(errno)),
            Some(Opened::Failed(errno, Some(seen))) if self.same(name, &seen) => Ok(Err(errno)),
            _ => Err(Self::strange(shell, name)),
        }
    }

    /// `[ -s <パス> ]` と、共用の部品がパスで開く直前の照らし合わせ。無ければ偽。
    fn has_content(&self, shell: &mut Shell, name: &[u8]) -> Flow<bool> {
        if !matches!(self.place(shell, name)?, Place::Held) {
            return Ok(false);
        }
        match self.held.map(|held| review_os::look(held, name)) {
            Some(Ok(seen)) if seen.is_plain() && self.same(name, &seen) => Ok(seen.size > 0),
            Some(Err(_)) => Ok(false),
            _ => Err(Self::strange(shell, name)),
        }
    }
}

/// `file` の全部を読む。
fn read_all(file: &OwnedFd) -> Result<Vec<u8>, (Vec<u8>, i32)> {
    let mut data = Vec::new();
    let mut buffer = vec![0u8; 65536];
    loop {
        match os::read_once(file.as_fd(), &mut buffer) {
            Ok(0) => return Ok(data),
            Ok(count) => data.extend_from_slice(buffer.get(..count).unwrap_or_default()),
            Err(error) if number(&error) == os::errno::EINTR => {}
            Err(error) => return Err((data, number(&error))),
        }
    }
}

/// `data` の全部を書く。大きさの上限に当たって溜まった信号は、書いた道具の物なので消す。
fn write_all(file: &OwnedFd, mut data: &[u8]) -> bool {
    while !data.is_empty() {
        match os::write_once(file.as_fd(), data) {
            Ok(count) => data = data.get(count..).unwrap_or_default(),
            Err(error) if number(&error) == os::errno::EINTR => {}
            Err(_) => {
                os::clear_pending(os::SIGXFSZ);
                return false;
            }
        }
    }
    true
}

// ---- Python の道 ----

/// 計算だけのスレッドで `work` を行う。待つ間も、信号の印を見る。中止へ入ったら、計算の終わりを待たない(スレッドは、
/// ファイルにも標準の入出力にも触れない)。スレッドを作れなければ `None`。
fn compute<T: Send + 'static>(
    shell: &mut Shell,
    work: impl FnOnce(&AtomicBool) -> T + Send + 'static,
) -> Flow<Option<T>> {
    let cancelled = Arc::new(AtomicBool::new(false));
    let seen = Arc::clone(&cancelled);
    let (send, receive) = std::sync::mpsc::channel();
    let started = std::thread::Builder::new()
        .stack_size(STACK)
        .spawn(move || {
            let _ = send.send(work(&seen));
        });
    if started.is_err() {
        return Ok(None);
    }
    loop {
        match receive.recv_timeout(TICK) {
            Ok(value) => return Ok(Some(value)),
            Err(RecvTimeoutError::Disconnected) => return Ok(None),
            Err(RecvTimeoutError::Timeout) => {
                if let Err(exit) = shell.checkpoint() {
                    cancelled.store(true, Ordering::Relaxed);
                    return Err(exit);
                }
            }
        }
    }
}

/// `PYTHONINTMAXSTRDIGITS` の値。Python が起動で止まる設定なら、その文。
fn python_limits(shell: &Shell) -> Result<usize, &'static str> {
    let get = |name: &str| childenv::lookup(&shell.world.imported, name);
    if !startup::hash_seed_is_valid(get("PYTHONHASHSEED")) {
        return Err(startup::HASH_SEED_FATAL);
    }
    runtime::int_max_str_digits_from(get("PYTHONINTMAXSTRDIGITS"))
        .map_err(|()| runtime::INT_MAX_STR_DIGITS_FATAL)
}

/// 978 行。`normalized.json` を書けたか。
fn with_python(shell: &mut Shell, room: &mut Room<'_>) -> Flow<bool> {
    shell.stop_point(Point::Normalize, false)?;
    shell.world.rebuild_environment(sites::PYTHON_RUN.line);
    let output = match room.create(shell, NORMALIZED, false)? {
        Ok(output) => Some(output),
        // ここでは文を出さず、下の、生出力を開く所の失敗で終わる。
        Err(Refusal::Replaced) => None,
        Err(Refusal::Errno(errno)) => {
            let path = room.path(NORMALIZED);
            redirect_error(shell, sites::PYTHON_RUN.line, &path, errno);
            shell.checkpoint()?;
            return Ok(false);
        }
    };
    let limits = match python_limits(shell) {
        Ok(limits) => limits,
        Err(message) => return python_failed(shell, message.as_bytes()),
    };
    let raw = match read_raw(shell, &room.raw)? {
        Ok(raw) => raw,
        Err(error) => {
            let raised = Raised::new(error, &[trace::MODULE_OPEN]);
            return python_failed(shell, &raised.render());
        }
    };
    let work = move |cancelled: &AtomicBool| {
        python::normalize(&python::read_text(&raw), limits, cancelled)
    };
    let (verdict, json) = match compute(shell, work)? {
        Some(Outcome::Found { verdict, json }) => (verdict, json),
        Some(Outcome::Raised(raised)) => return python_failed(shell, &raised.render()),
        Some(Outcome::Missing) | None => return python_failed(shell, b""),
    };
    let Some(output) = output else {
        return python_failed(shell, b"");
    };
    // 書き込みの失敗の呼出履歴は出さない(2026-11-12 の決定)。
    let Ok(file) = room.create(shell, VERDICT, false)? else {
        return python_failed(shell, b"");
    };
    let raised = |error, frame| Raised::new(error, &[frame]).render();
    match python::encode_strict(&verdict) {
        Ok(data) => {
            if !write_all(&file, &data) {
                return python_failed(shell, b"");
            }
        }
        Err(error) => return python_failed(shell, &raised(error, trace::MODULE_VERDICT)),
    }
    drop(file);
    match pystr::encode_fs(&json) {
        Ok(mut data) => {
            data.push(b'\n');
            if !write_all(&output, &data) {
                return python_failed(shell, b"");
            }
        }
        Err(failure) => {
            let error = pystr::encode_error(&failure);
            return python_failed(shell, &raised(error, trace::MODULE_PRINT));
        }
    }
    shell.checkpoint()?;
    Ok(true)
}

/// Python が、文を出して(空なら出さずに)終了値 1 で終わる。
fn python_failed(shell: &mut Shell, message: &[u8]) -> Flow<bool> {
    if !message.is_empty() {
        // 書けなくても、終わり方は変わらない。
        let _ = shell.tool_write(2, &[message.to_vec()]);
    }
    shell.checkpoint()?;
    Ok(false)
}

/// リダイレクトの失敗の文: `review-agent.sh: line <行>: <パス>: <strerror>`。
fn redirect_error(shell: &mut Shell, line: u32, path: &[u8], errno: i32) {
    let message = text(&[path, b": ", super::strerror(errno).as_bytes()]);
    shell.builtin_error(line, b"", &message);
}

/// `open(sys.argv[1], …).read()`。
fn read_raw(shell: &mut Shell, path: &[u8]) -> Flow<Result<Vec<u8>, PyException>> {
    let mut data = Vec::new();
    let end = output::take(shell, path, None, Orphan::Dies, &mut |piece| {
        data.extend_from_slice(piece);
        true
    })?;
    let failed = |errno: i32, named: bool| {
        let name = named.then(|| pystr::decode_fs(path));
        let reason = error::strerror(errno);
        let message = error::os_error_message(errno, &reason, name.as_deref());
        PyException::with_cps(error::os_error_type(errno), message)
    };
    Ok(match end {
        End::Done => Ok(data),
        End::Open(errno) => Err(failed(errno, true)),
        // フォルダは、Python では開く所で落ちる。
        End::Read(errno, _) => Err(failed(errno, errno == os::errno::EISDIR)),
        // 読む子がグループへの信号で死んだ。本体の信号は、区切りで先に効く。
        End::Died(_) => {
            shell.checkpoint()?;
            Err(failed(os::errno::EINTR, false))
        }
    })
}

// ---- どちらも無い道 ----

/// 1163〜1168 行: 生出力をそのまま返す。
fn without_tools(shell: &mut Shell) -> Flow<u8> {
    shell.note_log_swap(false)?;
    shell.log_line("- 正規化: normalized:false(jq / python3 が無い)".as_bytes())?;
    shell.echo_err(
        sites::NO_TOOL_ECHO,
        "normalized:false (jq / python3 が無いため正規化を省略。生出力をそのまま返す)".as_bytes(),
    )?;
    let path = shell.outputs.raw_out.clone();
    shell.world.rebuild_environment(sites::OUT_CAT_RAW.line);
    let status = output::cat(
        shell,
        &Cat {
            path: &path,
            to: 1,
            quiet: false,
            line: sites::OUT_CAT_RAW.line,
            notice: sites::OUT_CAT_RAW_NOTICE,
            point: Some(Point::OutCat),
        },
    )?;
    shell.after(sites::OUT_CAT_RAW, status == 0, status)?;
    Err(shell.exit(0))
}

// ---- 形の確かめと結果 ----

/// `norm_shape_ok`(1173〜1182 行)。`python3` は、ここでもう一度探す。
fn shape_ok(shell: &mut Shell, room: &mut Room<'_>) -> Flow<bool> {
    shell.stop_point(Point::NormWritten, false)?;
    if !room.has_content(shell, NORMALIZED)? {
        return Ok(false);
    }
    if !available(shell, b"python3") {
        return jq::shape_ok(shell, room);
    }
    shell.world.rebuild_environment(sites::SHAPE_PYTHON_LINE);
    let Ok(file) = room.reopen(shell, NORMALIZED)? else {
        return Ok(false);
    };
    let (Ok(limits), Ok(data)) = (python_limits(shell), read_all(&file)) else {
        return Ok(false);
    };
    let shape = compute(shell, move |_| python::has_shape(&data, limits))?;
    shell.checkpoint()?;
    Ok(shape == Some(true))
}

/// 1187〜1193 行: 元の verdict が列挙値でなければ、記録に残す。
fn original_verdict(shell: &mut Shell, room: &Room<'_>) -> Flow<()> {
    shell.stop_point(Point::VerdictCat, false)?;
    if !room.has_content(shell, VERDICT)? {
        return Ok(());
    }
    let site = sites::RAW_VERDICT;
    let shown_line = shell.world.rebuild_environment(site.line);
    let (data, failed) = match room.reopen(shell, VERDICT)? {
        Ok(file) => match read_all(&file) {
            Ok(data) => (data, None),
            Err((data, errno)) => (data, Some(errno)),
        },
        Err(errno) => (Vec::new(), Some(errno)),
    };
    let (mut data, mut status) = (data, 0);
    if let Some(errno) = failed {
        let path = room.path(VERDICT);
        let mut locale = shell.tool_locale(shown_line, b"cat");
        status = match super::prompt::cat_error(&mut locale, &path, errno) {
            Ok(pieces) => match shell.tool_write(2, &pieces) {
                ToolWrite::Signal(signal) => 128 + signal,
                ToolWrite::Done | ToolWrite::Failed(_) => 1,
            },
            Err(_) => {
                let argv = [b"cat".to_vec(), path];
                let (status, out) = state::launch_captured(shell, shown_line, &argv, None)?;
                data = out;
                status
            }
        };
    }
    let value = state::comsub_value(shell, site.line, data);
    shell.world.extra.set("RAW_VERDICT", &value);
    shell.after(site, status == 0, status)?;
    shell.world.rebuild_environment(site.line + 1);
    // `tr '[:lower:]' '[:upper:]'` と同じく、ASCII だけを大文字にして比べる。
    if matches!(
        value.to_ascii_uppercase().as_slice(),
        b"APPROVED" | b"CHANGES_REQUESTED"
    ) {
        return shell.checkpoint();
    }
    shell.log_line(&text(&[
        "- 元の verdict: '".as_bytes(),
        &value,
        "'(列挙値ではないため issues の有無から導出した)".as_bytes(),
    ]))
}

/// 1194〜1198 行。
fn finish(shell: &mut Shell, room: &Room<'_>) -> Flow<u8> {
    let path = room.path(NORMALIZED);
    shell.stop_only(Point::NormCat, false);
    room.has_content(shell, NORMALIZED)?;
    execute::block(shell, "正規化後 JSON", &path)?;
    shell.note_log_swap(false)?;
    shell.log_line(b"")?;
    shell.log_line("**結果**: OK(正規化済み)".as_bytes())?;
    shell.stop_only(Point::OutCat, false);
    room.has_content(shell, NORMALIZED)?;
    shell.world.rebuild_environment(sites::OUT_CAT.line);
    let status = output::cat(
        shell,
        &Cat {
            path: &path,
            to: 1,
            quiet: false,
            line: sites::OUT_CAT.line,
            notice: sites::OUT_CAT_NOTICE,
            point: None,
        },
    )?;
    shell.after(sites::OUT_CAT, status == 0, status)?;
    Err(shell.exit(0))
}
