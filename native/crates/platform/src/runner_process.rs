//! R4X-3専用。外部ランナーの起動・信号を取りこぼさない待ち・直接の子の一覧・信号の送信を、安全な関数として置く。
//!
//! - 起動(`start`): fork の前に引数・環境・信号の扱いを作る。子は cwd・fd 0〜2 を置き、旧版の 7・8・9 番を閉じ、信号の
//!   扱いと止めを決めてから exec する。exec の失敗の番号は、exec で閉じるパイプで親へ返す。
//! - 待ち: `has_ended`(回収せずに終わりを見る)と `pause`(信号でも戻る短い待ち)を、呼び出し側が繰り返す。信号の印を
//!   見てから `waitpid` で眠る形は、印を見た直後の信号を子が終わるまで見落とすので使わない。
//! - 子の代わり(`Worker`): 旧版の `sleep`・`cat` の代わりに、本体を fork した子を同じプロセスグループに置く。グループへの
//!   信号での死に方を、旧版の道具と同じにするため。子だけがパイプの書き口を持つので、終わると読み口がすぐ閉じる。
//! - `unsafe` と `libc` の呼出しは、このファイルの安全な関数の中だけに置く。各所に安全の理由を書く。
use crate::implement_agent::{
    ChildStatus, Cwd, Disposition, blocked_at_start, disposition, inherited_disposition,
    is_selectable_fifo, wait_once,
};
use crate::implement_guard;
use std::ffi::CString;
use std::io;
use std::os::fd::{AsFd, AsRawFd, BorrowedFd, FromRawFd, OwnedFd, RawFd};
use std::time::Duration;

/// 旧版が、出力の写しとログに使う番号(`exec 9>&1 8>&2`・`exec 7>`)。ランナーへ渡さない。
const SAVED: [RawFd; 3] = [7, 8, 9];

/// 起動の失敗を分ける番号。
pub mod errno {
    pub const ENOEXEC: i32 = libc::ENOEXEC;
    pub const E2BIG: i32 = libc::E2BIG;
    pub const ENOMEM: i32 = libc::ENOMEM;
}

/// 子の始めの cwd。
pub enum Directory<'a> {
    /// プロセスの cwd。
    Inherit,
    /// 開いたフォルダ。
    Fd(BorrowedFd<'a>),
    /// 読めないフォルダ(Mac だけ): 絶対パスと、入った先が同じ物かを照らす番号。
    Path(CString, (u64, u64)),
}

impl<'a> Directory<'a> {
    /// `cwd` を子の cwd にする指定。`path` は、読めないフォルダ(Mac)へ入り直すための絶対パス。
    pub fn of(cwd: &'a Cwd, path: &[u8]) -> io::Result<Self> {
        if cwd.is_stuck() || cwd.thread_moved() {
            return Err(io::Error::from_raw_os_error(libc::EPERM));
        }
        if cwd.held_by_text() {
            let stat = cwd.stat(b".", true)?;
            return Ok(Self::Path(c_string(path)?, (stat.dev, stat.ino)));
        }
        Ok(match cwd.at(b".")?.0 {
            Some(fd) => Self::Fd(fd),
            None => Self::Inherit,
        })
    }
}

/// 起動の指定。
pub struct Launch<'a> {
    /// exec するパス。無ければ、何も起動せずに `missing` の値で終わる子を作る(旧版の bash も、見つからないときは子の
    /// 中で文を出して終わる)。
    pub path: Option<&'a [u8]>,
    pub argv: &'a [Vec<u8>],
    /// `名前=値` の列。
    pub env: &'a [Vec<u8>],
    /// 子の fd 0〜2(無ければ親の物を受け継ぐ)。
    pub stdio: [Option<BorrowedFd<'a>>; 3],
    pub directory: Directory<'a>,
    /// 新しいプロセスグループの先頭にする(`set -m` の下の起動)。
    pub leader: bool,
    /// SIGINT・SIGQUIT を無視にする(ジョブ制御の無い bash の背景の子)。
    pub ignore_keys: bool,
    /// 7・8・9 番を閉じる。
    pub close_saved: bool,
    /// exec が `ENOEXEC` で失敗したときに代わりに exec する(パス, 引数)。
    pub script: Option<(&'a [u8], &'a [Vec<u8>])>,
    /// 起動に失敗したときの終了値(`path` が無い・`ENOENT`, `ENOEXEC`, ほか)。
    pub failure: [i32; 3],
}

/// 起動した子。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Started {
    pub pid: i32,
    /// exec の失敗の番号(子は、すぐに終わる)。
    pub failed: Option<i32>,
}

fn c_string(bytes: &[u8]) -> io::Result<CString> {
    CString::new(bytes).map_err(|_| io::Error::from_raw_os_error(libc::EINVAL))
}

fn c_strings(values: &[Vec<u8>]) -> io::Result<Vec<CString>> {
    values.iter().map(|value| c_string(value)).collect()
}

fn pointers(values: &[CString]) -> Vec<*const libc::c_char> {
    let mut out: Vec<*const libc::c_char> = values.iter().map(|value| value.as_ptr()).collect();
    out.push(std::ptr::null());
    out
}

/// 子へ渡す信号の扱い(番号ごと)と止め。起動時に受け継いだ値に戻す。`SIGCHLD` の止めは外す(bash と同じ)。
struct Signals {
    actions: [libc::sighandler_t; 32],
    mask: libc::sigset_t,
}

impl Signals {
    fn inherited(ignore_keys: bool) -> Self {
        let mut actions = [libc::SIG_DFL; 32];
        for (number, slot) in actions.iter_mut().enumerate().skip(1) {
            let number = number as i32;
            if number == libc::SIGKILL || number == libc::SIGSTOP {
                continue;
            }
            let value = inherited_disposition(number)
                .unwrap_or_else(|| disposition(number).unwrap_or(Disposition::Default));
            let keys = ignore_keys && (number == libc::SIGINT || number == libc::SIGQUIT);
            if value == Disposition::Ignore || keys {
                *slot = libc::SIG_IGN;
            }
        }
        let blocked = blocked_at_start() & !(1u64 << libc::SIGCHLD);
        // SAFETY: sigset_t を 0 で埋め、控えた番号だけを入れる。
        let mask = unsafe {
            let mut set: libc::sigset_t = std::mem::zeroed();
            libc::sigemptyset(&mut set);
            for number in 1..64 {
                if blocked & (1 << number) != 0 {
                    libc::sigaddset(&mut set, number);
                }
            }
            set
        };
        Self { actions, mask }
    }

    /// 子の中で当てる。
    ///
    /// # Safety
    /// fork の後の子だけが呼ぶ(非同期信号安全な呼出しだけを行う)。
    unsafe fn apply(&self) {
        // SAFETY: 0 で埋めた sigaction に、既定か無視だけを入れて渡す。
        unsafe {
            for (number, handler) in self.actions.iter().enumerate().skip(1) {
                let number = number as i32;
                if number == libc::SIGKILL || number == libc::SIGSTOP {
                    continue;
                }
                let mut action: libc::sigaction = std::mem::zeroed();
                action.sa_sigaction = *handler;
                libc::sigemptyset(&mut action.sa_mask);
                libc::sigaction(number, &action, std::ptr::null_mut());
            }
            libc::pthread_sigmask(libc::SIG_SETMASK, &self.mask, std::ptr::null_mut());
        }
    }
}

/// fork の間だけ全部の信号を止める(子が、信号の記録の処理を動かして信号を失わないように)。親に届いた信号は、戻した
/// ときに届く。
struct Blocked(libc::sigset_t);

impl Blocked {
    fn all() -> io::Result<Self> {
        // SAFETY: sigset_t を 0 で埋めてから使い、元の止めを受け取る。
        unsafe {
            let mut all: libc::sigset_t = std::mem::zeroed();
            let mut before: libc::sigset_t = std::mem::zeroed();
            libc::sigfillset(&mut all);
            let code = libc::pthread_sigmask(libc::SIG_SETMASK, &all, &mut before);
            if code != 0 {
                return Err(io::Error::from_raw_os_error(code));
            }
            Ok(Self(before))
        }
    }
}

impl Drop for Blocked {
    fn drop(&mut self) {
        // SAFETY: 受け取った元の止めへ戻す。
        unsafe { libc::pthread_sigmask(libc::SIG_SETMASK, &self.0, std::ptr::null_mut()) };
    }
}

/// exec で閉じるパイプ(読み口, 書き口)。どちらも 10 番以上に置く(子が 0〜9 番を置き換えても壊れない)。
fn high_pipe() -> io::Result<(OwnedFd, OwnedFd)> {
    let mut fds = [-1 as RawFd; 2];
    // SAFETY: 2 つの fd を受ける配列を渡す。成功したら、その 2 つを所有する。
    let ends = unsafe {
        if libc::pipe(fds.as_mut_ptr()) != 0 {
            return Err(io::Error::last_os_error());
        }
        (OwnedFd::from_raw_fd(fds[0]), OwnedFd::from_raw_fd(fds[1]))
    };
    Ok((raise(ends.0.as_fd())?, raise(ends.1.as_fd())?))
}

/// 10 番以上への、exec で閉じる複製。
fn raise(fd: BorrowedFd<'_>) -> io::Result<OwnedFd> {
    // SAFETY: 有効な fd を渡し、返った新しい fd を所有する。
    unsafe {
        let copy = libc::fcntl(fd.as_raw_fd(), libc::F_DUPFD_CLOEXEC, 10);
        if copy < 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(OwnedFd::from_raw_fd(copy))
    }
}

/// fork の後の子が、始めの cwd へ入る(入れなければ失敗の番号)。
///
/// # Safety
/// fork の後の子だけが呼ぶ(非同期信号安全な呼出しだけを行い、確保をしない)。
unsafe fn enter(directory: &Directory<'_>) -> Result<(), i32> {
    let failed = || {
        io::Error::last_os_error()
            .raw_os_error()
            .unwrap_or(libc::EIO)
    };
    // SAFETY: 開いている fd と、NUL で終わる字と、有効な受け取り先だけを渡す。
    unsafe {
        match directory {
            Directory::Inherit => Ok(()),
            Directory::Fd(fd) => match libc::fchdir(fd.as_raw_fd()) {
                0 => Ok(()),
                _ => Err(failed()),
            },
            Directory::Path(path, id) => {
                let mut info: libc::stat = std::mem::zeroed();
                if libc::chdir(path.as_ptr()) != 0 || libc::stat(c".".as_ptr(), &mut info) != 0 {
                    return Err(failed());
                }
                #[allow(clippy::unnecessary_cast)]
                if (info.st_dev as u64, info.st_ino as u64) != *id {
                    return Err(libc::ESTALE);
                }
                Ok(())
            }
        }
    }
}

/// 子を起動する。値が返った時点で、子は exec を終えたか、失敗を知らせている。`Err` は、子を作れなかったとき。
pub fn start(launch: &Launch<'_>) -> io::Result<Started> {
    let path = launch.path.map(c_string).transpose()?;
    let argv = c_strings(launch.argv)?;
    let env = c_strings(launch.env)?;
    let script = match launch.script {
        Some((path, argv)) => Some((c_string(path)?, c_strings(argv)?)),
        None => None,
    };
    let (argv_ptr, env_ptr) = (pointers(&argv), pointers(&env));
    let script_ptr = script.as_ref().map(|(_, argv)| pointers(argv));
    let signals = Signals::inherited(launch.ignore_keys);
    // 0〜2 番の置き換えで壊れないように、10 番以上の複製から置く。
    let mut stdio: [Option<OwnedFd>; 3] = [None, None, None];
    for (slot, fd) in stdio.iter_mut().zip(launch.stdio) {
        *slot = fd.map(raise).transpose()?;
    }
    let (read, write) = high_pipe()?;
    let write_fd = write.as_raw_fd();
    let blocked = Blocked::all()?;
    // SAFETY: このプロセスは、処理のためのスレッドを 1 つしか持たない。子は、非同期信号安全な呼出しだけを行い、確保を
    // しない(引数は上で用意した)。必ず exec か `_exit` で終わる。
    let pid = unsafe { libc::fork() };
    if pid == 0 {
        // SAFETY: 上のとおり。渡すポインタは、fork の前に作った、NULL で終わる配列。
        unsafe {
            let failed = |number: i32| -> ! {
                libc::write(write_fd, (&raw const number).cast(), size_of::<i32>());
                let [missing, format, other] = launch.failure;
                libc::_exit(match number {
                    libc::ENOENT => missing,
                    libc::ENOEXEC => format,
                    _ => other,
                })
            };
            if launch.leader {
                libc::setpgid(0, 0);
            }
            if let Err(number) = enter(&launch.directory) {
                failed(number);
            }
            for (target, fd) in stdio.iter().enumerate() {
                if let Some(fd) = fd {
                    libc::dup2(fd.as_raw_fd(), target as RawFd);
                }
            }
            if launch.close_saved {
                for fd in SAVED {
                    libc::close(fd);
                }
            }
            signals.apply();
            let Some(path) = &path else {
                libc::_exit(launch.failure[0]);
            };
            libc::execve(path.as_ptr(), argv_ptr.as_ptr(), env_ptr.as_ptr());
            let mut number = io::Error::last_os_error()
                .raw_os_error()
                .unwrap_or(libc::EIO);
            if number == libc::ENOEXEC
                && let (Some((path, _)), Some(argv)) = (&script, &script_ptr)
            {
                libc::execve(path.as_ptr(), argv.as_ptr(), env_ptr.as_ptr());
                number = io::Error::last_os_error()
                    .raw_os_error()
                    .unwrap_or(libc::EIO);
            }
            failed(number);
        }
    }
    let error = (pid < 0).then(io::Error::last_os_error);
    drop(blocked);
    if let Some(error) = error {
        return Err(error);
    }
    drop(write);
    // `read_to_end` は `EINTR` で読み続ける。exec できれば、書き口が閉じて空のまま終わる。
    let mut answer = Vec::new();
    io::Read::read_to_end(&mut std::fs::File::from(read), &mut answer)?;
    Ok(Started {
        pid,
        failed: answer.first_chunk::<4>().map(|n| i32::from_ne_bytes(*n)),
    })
}

// ---- 待ち ----

/// 子が終わったか(回収しない)。子が居なければ真。
pub fn has_ended(pid: i32) -> bool {
    let Ok(id) = libc::id_t::try_from(pid) else {
        return true;
    };
    // SAFETY: 0 で埋めた受け取り先を渡す。`WNOHANG` なので待たない。終わっていなければ、番号は 0 のまま。
    unsafe {
        let mut info: libc::siginfo_t = std::mem::zeroed();
        let flags = libc::WEXITED | libc::WNOWAIT | libc::WNOHANG;
        if libc::waitid(libc::P_PID, id, &mut info, flags) != 0 {
            return io::Error::last_os_error().raw_os_error() != Some(libc::EINTR);
        }
        info.si_pid() != 0
    }
}

/// 終わった子の終わり方を、回収せずに読む(番号は使い回されない)。終わっていないか、子でなければ `None`。
pub fn peek(pid: i32) -> Option<ChildStatus> {
    let id = libc::id_t::try_from(pid).ok()?;
    // SAFETY: 0 で埋めた受け取り先を渡す。`WNOHANG` なので待たない。欄を読むのは、終わった子の知らせを受けたときだけ。
    unsafe {
        let mut info: libc::siginfo_t = std::mem::zeroed();
        let flags = libc::WEXITED | libc::WNOWAIT | libc::WNOHANG;
        if libc::waitid(libc::P_PID, id, &mut info, flags) != 0 || info.si_pid() == 0 {
            return None;
        }
        let status = info.si_status();
        Some(match info.si_code {
            libc::CLD_KILLED => ChildStatus::Signaled(status, false),
            libc::CLD_DUMPED => ChildStatus::Signaled(status, true),
            _ => ChildStatus::Exited(status & 0xff),
        })
    }
}

/// 子を回収する(信号で戻っても待ち直す)。
pub fn collect(pid: i32) -> io::Result<ChildStatus> {
    loop {
        match wait_once(pid) {
            Err(error) if error.raw_os_error() == Some(libc::EINTR) => {}
            other => return other,
        }
    }
}

/// `limit` まで待つ。処理を置いた信号が届いたら、早く戻る。
pub fn pause(limit: Duration) {
    let time = libc::timespec {
        tv_sec: limit.as_secs() as libc::time_t,
        tv_nsec: limit.subsec_nanos().into(),
    };
    // SAFETY: 有効な時間を渡し、残りは受け取らない。
    unsafe { libc::nanosleep(&time, std::ptr::null_mut()) };
}

/// 読めるか、書き口が閉じるまで、`limit` まで待つ(どちらかなら真)。信号でも戻る。
pub fn wait_readable(fd: BorrowedFd<'_>, limit: Duration) -> bool {
    let mut entry = libc::pollfd {
        fd: fd.as_raw_fd(),
        events: libc::POLLIN,
        revents: 0,
    };
    let limit = libc::c_int::try_from(limit.as_millis()).unwrap_or(libc::c_int::MAX);
    // SAFETY: 1 つの有効な pollfd を渡す。
    let count = unsafe { libc::poll(&mut entry, 1, limit) };
    count > 0
}

// ---- 子の代わり ----

/// 本体を fork した、道具の代わりの子。
pub struct Worker {
    pub pid: i32,
    /// 失敗の報告。書き口は子だけが持つので、子が終わると閉じる。
    pub report: OwnedFd,
}

/// 代わりの子の失敗。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum WorkerError {
    Open(i32),
    Read(i32),
    Write(i32),
    /// 入力と書き先が同じファイル(`copies_onto_itself`)。
    Same,
}

impl Worker {
    /// 終わった子の報告(失敗が無いか、報告の前に死んだら `None`)。
    pub fn error(&self) -> Option<WorkerError> {
        let mut answer = [0u8; 5];
        let count = rustix::io::read(&self.report, &mut answer).ok()?;
        let [kind, number @ ..] = answer;
        let number = i32::from_ne_bytes(number);
        if count != answer.len() {
            return None;
        }
        Some(match kind {
            0 => WorkerError::Open(number),
            1 => WorkerError::Read(number),
            3 => WorkerError::Same,
            _ => WorkerError::Write(number),
        })
    }
}

/// 同じプロセスグループの子で `work` を行う。`work` は、fork の後に許される処理だけをして、終了値を返す。引数は、報告の
/// 書き口。`reader` は、子が書くパイプの読み口。子は exec しないので、読み口を自分で閉じる。持ったままだと、本体が先に
/// 死んでも書き込みが SIGPIPE にならず、子が残る。
fn fork_worker(
    reader: Option<BorrowedFd<'_>>,
    work: impl FnOnce(RawFd) -> i32,
) -> io::Result<Worker> {
    let signals = Signals::inherited(false);
    let (report, write) = high_pipe()?;
    let blocked = Blocked::all()?;
    // SAFETY: スレッドは 1 つ。子は、信号の扱いを戻し、`work` を呼び、`_exit` で終わる(Drop も終わりの処理も通らない)。
    let pid = unsafe { libc::fork() };
    if pid == 0 {
        // SAFETY: 上のとおり。
        unsafe {
            libc::close(report.as_raw_fd());
            if let Some(reader) = reader {
                libc::close(reader.as_raw_fd());
            }
            signals.apply();
            libc::_exit(work(write.as_raw_fd()));
        }
    }
    let error = (pid < 0).then(io::Error::last_os_error);
    drop(blocked);
    match error {
        Some(error) => Err(error),
        None => Ok(Worker { pid, report }),
    }
}

/// `sleep <秒>` の代わりの子。
pub fn start_nap(seconds: u32) -> io::Result<Worker> {
    fork_worker(None, |_| {
        // 旧版の `sleep` の標準入力は `/dev/null`。本体の標準入力を持ち続けると、本体が死んだ後も、その書き手が終わらない。
        // SAFETY: 子の中で、使わない fd 0 を閉じるだけ。
        unsafe { libc::close(0) };
        let mut left = libc::timespec {
            tv_sec: seconds as libc::time_t,
            tv_nsec: 0,
        };
        // SAFETY: 有効な時間と受け取り先を渡す。処理を置いた信号は無いが、割り込まれたら残りを待つ。
        unsafe {
            loop {
                let mut rest: libc::timespec = std::mem::zeroed();
                if libc::nanosleep(&left, &mut rest) == 0 {
                    break;
                }
                left = rest;
            }
        }
        0
    })
}

/// 写す元。
pub enum Source<'a> {
    /// 親が開いた fd。
    Open(BorrowedFd<'a>),
    /// 子が開くパス(FIFO。書き手が来るまで開く所で待つ)と、相対のパスの基点。
    Path(Option<BorrowedFd<'a>>, &'a [u8]),
    /// 親が `open_now` で開いた FIFO など。子が、中身か書き手の終わりが来るまで待ってから読む。
    Late(BorrowedFd<'a>),
}

/// 入力を開く(`<` と `cat <パス>`)。Linux では FIFO でも待たない(種類を調べた後に FIFO へ替わっても、本体が開く所で
/// 眠らない)。開いた物が通常ファイルでもフォルダでもなければ、`Source::Late` で読む。
pub fn open_now(cwd: &Cwd, name: &[u8]) -> io::Result<OwnedFd> {
    // Mac では、書き手が来るまで待つ開き方のままにする。書き手がまだ来ていない FIFO を、`select` でも終わりと区別できない
    // と推測するため。`poll` も使えない(Mac の FIFO では、データの数だけを見て、書き手が閉じたことを知らせない。#589 の
    // 実測)。
    #[cfg(not(target_os = "macos"))]
    if let Ok((base, path)) = cwd.at(name) {
        use rustix::fs::{Mode, OFlags};
        let flags = OFlags::RDONLY | OFlags::CLOEXEC;
        let base = base.unwrap_or(rustix::fs::CWD);
        match rustix::fs::openat(base, &*path, flags | OFlags::NONBLOCK, Mode::empty()) {
            Ok(fd) => {
                rustix::fs::fcntl_setfl(&fd, OFlags::RDONLY)?;
                return Ok(fd);
            }
            // ほかのプロセスがファイルの貸し出し(lease)を持つ。ふつうに開けば、返されるまで待つ。
            Err(rustix::io::Errno::WOULDBLOCK) => {}
            Err(error) => return Err(error.into()),
        }
    }
    cwd.open_read(name)
}

/// GNU cat 9.4 の「入力と書き先が同じ」の確かめ: 書き先が通常ファイルで、入力と装置・i ノードの番号が同じで、入力の読む
/// 位置が、その大きさより前。書き先の位置と追記かどうかは見ない。空のファイルは当たらない。写すと、書いた分をまた読んで
/// 終わらなくなる。
pub fn copies_onto_itself(from: BorrowedFd<'_>, to: BorrowedFd<'_>) -> bool {
    use rustix::fs::{FileType, fstat, tell};
    let (Ok(to), Ok(input)) = (fstat(to), fstat(from)) else {
        return false;
    };
    FileType::from_raw_mode(to.st_mode) == FileType::RegularFile
        && (to.st_dev, to.st_ino) == (input.st_dev, input.st_ino)
        && tell(from).is_ok_and(|at| u64::try_from(input.st_size).is_ok_and(|size| at < size))
}

/// 書き先のパイプの読み手(本体)が先に死んだときの、代わりの子の終わり方。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Orphan {
    /// 次の書き込みの SIGPIPE で死ぬ(`cat`)。
    Dies,
    /// 書くのをやめて、終わりまで読み捨てる(読み終わるまで何も書かない `wc` と、`wc` へ書く `tr`)。
    Drains,
}

/// 子が書くパイプ(親の作ったもの)の読み口と、読み手が先に死んだときの終わり方。
#[derive(Clone, Copy)]
pub struct Reader<'a> {
    pub fd: BorrowedFd<'a>,
    pub orphan: Orphan,
}

/// 代わりの子の中で、`fd` が読めるか終わるまで `select` で待つ(確保をしない)。割り込まれたら待ち直す。ほかの失敗なら
/// 待たずに戻り、続く `read` の失敗として報告させる。
fn wait_input(fd: RawFd) {
    while implement_guard::wait_readable(fd)
        .is_err_and(|error| error.raw_os_error() == Some(libc::EINTR))
    {}
}

/// `cat` の代わりの子: `source` を `to` へ全部写す。失敗したら(同じファイルへ写す形も)、報告して 1 で終わる。`to` が親の作ったパイプなら、その
/// 読み口を `reader` に渡す(子が閉じる)。
pub fn start_copy(
    source: &Source<'_>,
    to: BorrowedFd<'_>,
    reader: Option<Reader<'_>>,
) -> io::Result<Worker> {
    let late = matches!(source, Source::Late(_));
    let (fd, base, path) = match source {
        Source::Open(fd) | Source::Late(fd) => (fd.as_raw_fd(), libc::AT_FDCWD, None),
        Source::Path(base, path) => (
            -1,
            base.map_or(libc::AT_FDCWD, |fd| fd.as_raw_fd()),
            Some(c_string(path)?),
        ),
    };
    let to = to.as_raw_fd();
    let mut buffer = vec![0u8; 128 * 1024];
    let (start, size) = (buffer.as_mut_ptr(), buffer.len());
    let drains = reader.is_some_and(|reader| reader.orphan == Orphan::Drains);
    fork_worker(reader.map(|reader| reader.fd), move |report| {
        // SAFETY: fork の後の子。確保をせず、親が用意した置き場の中だけを読み書きする。fd は、親が開いた物の複製。
        unsafe {
            let failed = |kind: u8| -> i32 {
                let number = io::Error::last_os_error()
                    .raw_os_error()
                    .unwrap_or(libc::EIO);
                let mut answer = [kind, 0, 0, 0, 0];
                for (slot, byte) in answer.iter_mut().skip(1).zip(number.to_ne_bytes()) {
                    *slot = byte;
                }
                libc::write(report, answer.as_ptr().cast(), answer.len());
                1
            };
            if drains {
                // 読み手が死んでも、書き込みの失敗(EPIPE)として続ける。ほかの信号の扱いは変えない。
                libc::signal(libc::SIGPIPE, libc::SIG_IGN);
            }
            let mut alone = false;
            let mut from = fd;
            if let Some(path) = &path {
                from = libc::openat(base, path.as_ptr(), libc::O_RDONLY | libc::O_CLOEXEC);
                if from < 0 {
                    return failed(0);
                }
            }
            // FIFO は、`read` の中で待たない(Mac では、書き手が閉じても戻らないことがある。#589)。
            let fifo = is_selectable_fifo(BorrowedFd::borrow_raw(from));
            if late && implement_guard::selectable(from) {
                wait_input(from);
            } else if late {
                let mut wait = libc::pollfd {
                    fd: from,
                    events: libc::POLLIN,
                    revents: 0,
                };
                libc::poll(&mut wait, 1, -1);
            }
            if copies_onto_itself(BorrowedFd::borrow_raw(from), BorrowedFd::borrow_raw(to)) {
                return failed(3);
            }
            loop {
                if fifo {
                    wait_input(from);
                }
                let got = libc::read(from, start.cast(), size);
                if got == 0 {
                    return 0;
                }
                if got < 0 {
                    return failed(1);
                }
                let mut data = start.cast_const();
                let mut left = got as usize;
                while left > 0 && !alone {
                    let wrote = libc::write(to, data.cast(), left);
                    if wrote < 0 {
                        let error = io::Error::last_os_error().raw_os_error();
                        if drains && error == Some(libc::EPIPE) {
                            alone = true;
                            continue;
                        }
                        return failed(2);
                    }
                    data = data.wrapping_add(wrote as usize);
                    left = left.wrapping_sub(wrote as usize);
                }
            }
        }
    })
}

/// 子の出力を受けるパイプ(読み口, 書き口)。exec で閉じる。
pub fn pipe() -> io::Result<(OwnedFd, OwnedFd)> {
    high_pipe()
}

// ---- 出力のファイル ----

/// 出力の向き先を開く(bash の `>` と `>>`。開くのは `Cwd::open_log`)。
pub fn open_output(cwd: &Cwd, name: &[u8], append: bool) -> io::Result<OwnedFd> {
    let fd = cwd.open_log(name, false)?;
    let failed = |error: rustix::io::Errno| io::Error::from_raw_os_error(error.raw_os_error());
    if append {
        let flags = rustix::fs::fcntl_getfl(&fd).map_err(failed)?;
        rustix::fs::fcntl_setfl(&fd, flags | rustix::fs::OFlags::APPEND).map_err(failed)?;
    } else if rustix::fs::ftruncate(&fd, 0).is_err() {
        // 通常ファイルでなければ切り詰めない(`O_TRUNC` も働かない)。
    }
    Ok(fd)
}

// ---- 相手への信号 ----

/// 信号を送る。`target` が負なら、その番号のプロセスグループ。失敗は無視する(旧版の `2>/dev/null || true`)。
pub fn send(target: i32, signal: i32) {
    // 0(自分のグループ)と ±1(全部のプロセス・init)へは送らない。
    if target.unsigned_abs() > 1 {
        // SAFETY: kill は整数だけを使う。
        unsafe { libc::kill(target, signal) };
    }
}

/// プロセスの番号と、開始の時刻(番号が使い回されたことを見分ける)。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Kin {
    pub pid: i32,
    pub born: (u64, u64),
}

/// `/proc/<番号>/stat` の (親の番号, 開始の時刻)。
#[cfg(not(target_os = "macos"))]
fn describe(pid: i32) -> Option<(i32, (u64, u64))> {
    let text = std::fs::read(format!("/proc/{pid}/stat")).ok()?;
    // 名前は `)` を含みうるので、最後の `)` の後ろを読む(3 番目の欄から始まる)。
    let end = text.iter().rposition(|byte| *byte == b')')?;
    let rest = std::str::from_utf8(text.get(end + 1..)?).ok()?;
    let mut fields = rest.split_ascii_whitespace();
    let parent = fields.nth(1)?.parse().ok()?;
    let born = fields.nth(17)?.parse().ok()?;
    Some((parent, (born, 0)))
}

/// `proc_pidinfo` の (親の番号, 開始の時刻)。
#[cfg(target_os = "macos")]
fn describe(pid: i32) -> Option<(i32, (u64, u64))> {
    let size = libc::c_int::try_from(size_of::<libc::proc_bsdinfo>()).ok()?;
    // SAFETY: 0 で埋めた受け取り先と、その大きさを渡す。
    let (got, info) = unsafe {
        let mut info: libc::proc_bsdinfo = std::mem::zeroed();
        let got = libc::proc_pidinfo(pid, libc::PROC_PIDTBSDINFO, 0, (&raw mut info).cast(), size);
        (got, info)
    };
    (got == size).then_some((
        i32::try_from(info.pbi_ppid).ok()?,
        (info.pbi_start_tvsec, info.pbi_start_tvusec),
    ))
}

/// 直接の子の番号。
#[cfg(not(target_os = "macos"))]
fn child_pids(parent: i32) -> Vec<i32> {
    let Ok(entries) = std::fs::read_dir("/proc") else {
        return Vec::new();
    };
    entries
        .flatten()
        .filter_map(|entry| entry.file_name().to_str()?.parse::<i32>().ok())
        .filter(|pid| describe(*pid).is_some_and(|(above, _)| above == parent))
        .collect()
}

/// 直接の子の番号(`proc_listpids` を親の番号で絞る)。
#[cfg(target_os = "macos")]
fn child_pids(parent: i32) -> Vec<i32> {
    /// `sys/proc_info.h` の `PROC_PPID_ONLY`(`libc` の crate に無い)。
    const PROC_PPID_ONLY: u32 = 6;
    let Ok(parent) = u32::try_from(parent) else {
        return Vec::new();
    };
    let mut room = 64usize;
    loop {
        let mut pids = vec![0 as libc::pid_t; room];
        let size = room * size_of::<libc::pid_t>();
        let Ok(bytes) = libc::c_int::try_from(size) else {
            return Vec::new();
        };
        // SAFETY: `size` バイトを書ける置き場を渡す。
        let got =
            unsafe { libc::proc_listpids(PROC_PPID_ONLY, parent, pids.as_mut_ptr().cast(), bytes) };
        let got = usize::try_from(got).unwrap_or(0);
        // 置き場がいっぱいなら、続きがあるかもしれないので広げる。
        if got >= size {
            room *= 2;
            continue;
        }
        pids.truncate(got / size_of::<libc::pid_t>());
        pids.retain(|pid| *pid > 0);
        return pids;
    }
}

/// 直接の子の一覧(`pkill -P <番号>` が選ぶ相手)。
pub fn children(parent: i32) -> Vec<Kin> {
    let own = crate::implement_agent::own_pid();
    child_pids(parent)
        .into_iter()
        .filter(|pid| *pid != own)
        .filter_map(|pid| {
            let (_, born) = describe(pid)?;
            Some(Kin { pid, born })
        })
        .collect()
}

/// 番号が、控えたときと同じプロセスを指すか。
pub fn is_same(kin: &Kin) -> bool {
    describe(kin.pid).is_some_and(|(_, born)| born == kin.born)
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use std::collections::BTreeSet;
    use std::os::fd::AsFd;
    use std::os::unix::process::{CommandExt, ExitStatusExt};
    use std::process::Command;
    use std::sync::atomic::{AtomicI32, AtomicU64, Ordering};
    use std::time::Instant;

    fn until(what: &str, mut done: impl FnMut() -> bool) {
        let end = Instant::now() + Duration::from_secs(60);
        while !done() {
            assert!(Instant::now() < end, "{what}");
            std::thread::sleep(Duration::from_millis(5));
        }
    }

    #[test]
    fn nap_ends_by_itself_and_closes_the_report() {
        let begun = Instant::now();
        let worker = start_nap(1).unwrap();
        assert!(!wait_readable(
            worker.report.as_fd(),
            Duration::from_millis(1)
        ));
        until("待ちの子が終わらない", || {
            wait_readable(worker.report.as_fd(), Duration::from_secs(5))
        });
        assert!(begun.elapsed() >= Duration::from_secs(1));
        assert_eq!(worker.error(), None);
        assert_eq!(collect(worker.pid).unwrap(), ChildStatus::Exited(0));
    }

    #[test]
    fn nap_dies_by_a_signal_like_sleep() {
        let worker = start_nap(600).unwrap();
        send(worker.pid, libc::SIGTERM);
        until("待ちの子が残った", || has_ended(worker.pid));
        assert_eq!(
            collect(worker.pid).unwrap(),
            ChildStatus::Signaled(libc::SIGTERM, false)
        );
    }

    #[test]
    fn copy_moves_every_byte_and_reports_errors() {
        let (from, into) = pipe().unwrap();
        let (read, write) = pipe().unwrap();
        std::io::Write::write_all(&mut std::fs::File::from(into), b"a\0\xff\n").unwrap();
        let worker = start_copy(
            &Source::Open(from.as_fd()),
            write.as_fd(),
            Some(dies(&read)),
        )
        .unwrap();
        drop(write);
        let mut out = Vec::new();
        std::io::Read::read_to_end(&mut std::fs::File::from(read), &mut out).unwrap();
        assert_eq!(out, b"a\0\xff\n");
        assert_eq!(collect(worker.pid).unwrap(), ChildStatus::Exited(0));

        let folder = std::fs::File::open("/").unwrap();
        let (_read, write) = pipe().unwrap();
        let worker = start_copy(&Source::Open(folder.as_fd()), write.as_fd(), None).unwrap();
        assert_eq!(collect(worker.pid).unwrap(), ChildStatus::Exited(1));
        assert_eq!(worker.error(), Some(WorkerError::Read(libc::EISDIR)));
    }

    fn dies(read: &OwnedFd) -> Reader<'_> {
        Reader {
            fd: read.as_fd(),
            orphan: Orphan::Dies,
        }
    }

    /// テスト 1 つだけの実行物を起動して、その中で流す(ほかのテストが同時に起動した子が、パイプの端を受け継がないように)。
    /// 子の中なら真。
    fn alone(name: &str) -> bool {
        const ALONE: &str = "R4X3_COPY_ALONE";
        if std::env::var_os(ALONE).is_some() {
            return true;
        }
        let output = Command::new(std::env::current_exe().unwrap())
            .env(ALONE, "1")
            .args([
                &format!("runner_process::tests::{name}"),
                "--exact",
                "--nocapture",
                "--test-threads=1",
            ])
            .output()
            .unwrap();
        let text = String::from_utf8_lossy(&output.stdout);
        assert!(
            output.status.success() && text.contains("CHILD-OK"),
            "{text}\n{}",
            String::from_utf8_lossy(&output.stderr)
        );
        false
    }

    /// 本体が先に死ぬと、パイプの読み口は子の写しだけになる。子はそれを閉じているので、`cat` の段の子は、書き込みで
    /// 詰まっていても途中で終わる。
    #[test]
    fn copy_ends_when_the_reader_goes_away() {
        if !alone("copy_ends_when_the_reader_goes_away") {
            return;
        }
        let (read, write) = pipe().unwrap();
        // パイプに入り切らない中身。
        let endless = std::fs::File::open("/dev/zero").unwrap();
        let source = Source::Open(endless.as_fd());
        let worker = start_copy(&source, write.as_fd(), Some(dies(&read))).unwrap();
        drop(write);
        assert!(wait_readable(read.as_fd(), Duration::from_secs(60)));
        std::thread::sleep(Duration::from_millis(100));
        assert!(!has_ended(worker.pid));
        drop(read);
        let end = Instant::now() + Duration::from_secs(10);
        while !has_ended(worker.pid) && Instant::now() < end {
            std::thread::sleep(Duration::from_millis(5));
        }
        let ended = has_ended(worker.pid);
        send(worker.pid, libc::SIGKILL);
        let status = collect(worker.pid).unwrap();
        assert!(ended, "読み口を閉じても、写す子が残った");
        // SIGPIPE を無視して起動されていれば、書き込みの失敗で 1 になる(Rust の実行の部品は、無視にする)。
        assert!(
            [
                ChildStatus::Exited(1),
                ChildStatus::Signaled(libc::SIGPIPE, false)
            ]
            .contains(&status),
            "{status:?}"
        );
        println!("CHILD-OK");
    }

    /// `wc`・`tr` の段の子は、読み手が死んだ後も終わりまで読み捨てるので、書き手は最後まで書ける。読み手が居る間は、
    /// `cat` の段の子と同じく全部写す。TERM では、すぐ死ぬ。
    #[test]
    fn a_draining_copy_reads_to_the_end() {
        if !alone("a_draining_copy_reads_to_the_end") {
            return;
        }
        // Rust の実行物は SIGPIPE を無視にして始まる。子が自分で無視にすることを見るため、既定へ戻す。
        // SAFETY: このテストだけを流すプロセスの中で、信号の扱いを既定に戻すだけ。
        unsafe { libc::signal(libc::SIGPIPE, libc::SIG_DFL) };
        const SIZE: usize = 3_000_000;
        let start = |from: &OwnedFd, read: &OwnedFd, write: &OwnedFd| {
            let reader = Reader {
                fd: read.as_fd(),
                orphan: Orphan::Drains,
            };
            start_copy(&Source::Open(from.as_fd()), write.as_fd(), Some(reader)).unwrap()
        };
        let run = |reader_dies: bool| {
            // 書き手は別のプロセス(書き口を、写す子が受け継がない)。最後まで書けたら 0 で終わる。
            let mut writer = Command::new("head")
                .args(["-c", &SIZE.to_string(), "/dev/zero"])
                .stdout(std::process::Stdio::piped())
                .spawn()
                .unwrap();
            let from = OwnedFd::from(writer.stdout.take().unwrap());
            let (read, write) = pipe().unwrap();
            let worker = start(&from, &read, &write);
            drop((from, write));
            let mut out = Vec::new();
            if reader_dies {
                assert!(wait_readable(read.as_fd(), Duration::from_secs(60)));
                std::thread::sleep(Duration::from_millis(100));
                assert!(!has_ended(worker.pid));
                drop(read);
                let end = Instant::now() + Duration::from_secs(10);
                while !has_ended(worker.pid) && Instant::now() < end {
                    std::thread::sleep(Duration::from_millis(5));
                }
                if !has_ended(worker.pid) {
                    send(worker.pid, libc::SIGKILL);
                }
            } else {
                std::io::Read::read_to_end(&mut std::fs::File::from(read), &mut out).unwrap();
            }
            assert!(writer.wait().unwrap().success(), "書き手が最後まで書けない");
            (collect(worker.pid).unwrap(), out.len())
        };
        assert_eq!(run(false), (ChildStatus::Exited(0), SIZE));
        assert_eq!(run(true), (ChildStatus::Exited(0), 0));

        let (from, _into) = pipe().unwrap();
        let (read, write) = pipe().unwrap();
        let worker = start(&from, &read, &write);
        send(worker.pid, libc::SIGTERM);
        assert_eq!(
            collect(worker.pid).unwrap(),
            ChildStatus::Signaled(libc::SIGTERM, false)
        );
        println!("CHILD-OK");
    }

    fn scratch(tag: &str) -> std::path::PathBuf {
        let dir = std::env::temp_dir().join(format!("r4x3-{tag}-{}", std::process::id()));
        std::fs::create_dir(&dir).unwrap();
        dir
    }

    /// 入力と書き先が同じ通常ファイルなら、GNU cat 9.4 と同じ条件で、書かずに終わる(基準の容器で測った)。
    #[test]
    fn copy_refuses_its_own_output() {
        use std::io::{Seek, SeekFrom, Write};
        let dir = scratch("same");
        let path = dir.join("f");
        std::fs::write(&path, "").unwrap();
        std::os::unix::fs::symlink("f", dir.join("symlink")).unwrap();
        std::fs::hard_link(&path, dir.join("hard")).unwrap();
        std::fs::write(dir.join("other"), "abc").unwrap();
        // (入力, 書き先は追記か, 前の中身, 書き先の位置, 入力の位置, 断るか)
        for (name, append, before, to_at, from_at, same) in [
            ("f", true, "abc", 0, 0, true),
            ("symlink", true, "abc", 0, 0, true),
            ("hard", true, "abc", 0, 0, true),
            // 書き先の位置は見ない。
            ("f", false, "abc", 0, 0, true),
            ("f", false, "abc", 3, 0, true),
            ("f", true, "abc", 0, 2, true),
            ("f", true, "abc", 0, 3, false),
            ("f", true, "", 0, 0, false),
            ("other", true, "abc", 0, 0, false),
        ] {
            std::fs::write(&path, before).unwrap();
            let mut to = std::fs::OpenOptions::new()
                .write(true)
                .append(append)
                .open(&path)
                .unwrap();
            if !append {
                to.seek(SeekFrom::Start(to_at)).unwrap();
            }
            let mut from = std::fs::File::open(dir.join(name)).unwrap();
            from.seek(SeekFrom::Start(from_at)).unwrap();
            let label = format!("{name} {append} {before:?} {to_at} {from_at}");
            assert_eq!(
                copies_onto_itself(from.as_fd(), to.as_fd()),
                same,
                "{label}"
            );
            let name = dir.join(name).into_os_string().into_encoded_bytes();
            for by_path in [false, true] {
                if by_path && from_at != 0 {
                    continue;
                }
                let source = if by_path {
                    Source::Path(None, &name)
                } else {
                    Source::Open(from.as_fd())
                };
                let worker = start_copy(&source, to.as_fd(), None).unwrap();
                // 直しが無いと終わらない。大きくなったら止める。
                until("写す子が終わらない", || {
                    has_ended(worker.pid) || std::fs::metadata(&path).unwrap().len() > 1_000_000
                });
                send(worker.pid, libc::SIGKILL);
                let status = collect(worker.pid).unwrap();
                assert_eq!(status, ChildStatus::Exited(i32::from(same)), "{label}");
                assert_eq!(worker.error(), same.then_some(WorkerError::Same), "{label}");
                if same {
                    assert_eq!(std::fs::read_to_string(&path).unwrap(), before, "{label}");
                }
            }
            to.flush().unwrap();
        }
        // 書き先がパイプなら当たらない(`$(cat …)`・`wc`・`tr` の読み取り)。
        let from = std::fs::File::open(&path).unwrap();
        let (read, write) = pipe().unwrap();
        assert!(!copies_onto_itself(from.as_fd(), write.as_fd()));
        assert!(!copies_onto_itself(read.as_fd(), write.as_fd()));
        std::fs::remove_dir_all(dir).unwrap();
    }

    /// 種類を調べた後に FIFO へ替わっても、本体は開く所で眠らず、子は書き手が来るまで待つ。
    #[cfg(not(target_os = "macos"))]
    #[test]
    fn a_late_fifo_is_opened_without_waiting_and_read_by_the_child() {
        let dir = scratch("late");
        for data in [&b"abc"[..], b""] {
            let path = dir.join(format!("fifo{}", data.len()));
            let name = path.clone().into_os_string().into_encoded_bytes();
            crate::implement_guard::make_fifo(&name, 0o600).unwrap();
            // 眠る形に戻っても、テストが止まらないように、別のスレッドで開く。
            let (into, opened) = std::sync::mpsc::channel();
            std::thread::spawn(move || into.send(open_now(&Cwd::startup(), &name)));
            let fd = opened
                .recv_timeout(Duration::from_secs(60))
                .expect("書き手の居ない FIFO を開く所で眠った")
                .unwrap();
            let flags = rustix::fs::fcntl_getfl(&fd).unwrap();
            assert!(!flags.contains(rustix::fs::OFlags::NONBLOCK));
            let out = std::fs::File::create(dir.join("out")).unwrap();
            let worker = start_copy(&Source::Late(fd.as_fd()), out.as_fd(), None).unwrap();
            std::thread::sleep(Duration::from_millis(100));
            assert!(!has_ended(worker.pid), "書き手を待たずに終わった");
            // 書き手は別のプロセス(書き口を、ほかのテストの子が受け継がない)。
            let text = String::from_utf8(data.to_vec()).unwrap();
            let done = Command::new("/bin/sh")
                .args(["-c", "printf %s \"$1\" >\"$2\"", "x", &text])
                .arg(&path)
                .status()
                .unwrap();
            assert!(done.success());
            assert_eq!(collect(worker.pid).unwrap(), ChildStatus::Exited(0));
            assert_eq!(std::fs::read(dir.join("out")).unwrap(), data);
        }
        std::fs::remove_dir_all(dir).unwrap();
    }

    // ---- 書き手が閉じる FIFO(#599) ----

    /// 書き手のプロセスに、FIFO のパスと、書くかどうかを渡す環境変数。
    const FIFO_WRITER: &str = "R4X_FIFO_WRITER";
    const FIFO_WRITES: &str = "R4X_FIFO_WRITES";
    /// 読み終えた回の数。
    pub(crate) static FIFO_TURN: AtomicU64 = AtomicU64::new(0);
    /// 止まったときに終わらせる相手(代わりの子・書き手)。
    static FIFO_OTHERS: [AtomicI32; 2] = [AtomicI32::new(0), AtomicI32::new(0)];

    /// 繰り返す回数。環境変数 `R4X_FIFO_ROUNDS` で替える。
    pub(crate) fn fifo_rounds(default: u64) -> u64 {
        std::env::var("R4X_FIFO_ROUNDS").map_or(default, |text| text.parse().unwrap())
    }

    /// `round` 回目に書く中身。500 回に 1 回は、FIFO に入りきらない量にする(書き手が空きを待つ形も通す)。
    pub(crate) fn fifo_body(round: u64, writes: bool) -> Vec<u8> {
        let size = match (writes, round % 500) {
            (false, _) => 0,
            (true, 499) => 200_000,
            (true, _) => 13,
        };
        (0..size).map(|i| (i % 251) as u8).collect()
    }

    /// 書き手の 1 回分。閉じる時点を、回ごとにずらす。
    pub(crate) fn write_fifo(path: &std::path::Path, round: u64, writes: bool) {
        let mut file = std::fs::OpenOptions::new().write(true).open(path).unwrap();
        std::io::Write::write_all(&mut file, &fifo_body(round, writes)).unwrap();
        let start = Instant::now();
        while start.elapsed() < Duration::from_nanos((round * 7919) % 30_000) {}
    }

    /// 見張り: 30 秒進まなければ、代わりの子と書き手を終わらせ、何回目かを書いて、このプロセスを不合格で終わらせる。
    /// 代わりの子は fork しただけなので、残すとテストの出力のパイプを持ち続け、テストを起動した側も止まる。
    pub(crate) fn watch_fifo() {
        std::thread::spawn(|| {
            let mut last = u64::MAX;
            loop {
                let turn = FIFO_TURN.load(Ordering::SeqCst);
                if turn == last {
                    for other in &FIFO_OTHERS {
                        send(other.load(Ordering::SeqCst), libc::SIGKILL);
                    }
                    // テストの出力の取り込みを通さずに書く。
                    let text = format!("FIFO を待ったまま止まった({turn} 回目)\n");
                    let _ = std::io::Write::write_all(&mut std::io::stderr(), text.as_bytes());
                    std::process::exit(101);
                }
                last = turn;
                std::thread::sleep(Duration::from_secs(30));
            }
        });
    }

    /// 書き手のプロセス(環境変数があるときだけ動く)。標準入力の 1 バイトごとに、FIFO を開いて 1 回分を書く。
    #[test]
    fn fifo_writer_process() {
        let Some(path) = std::env::var_os(FIFO_WRITER) else {
            return;
        };
        let writes = std::env::var_os(FIFO_WRITES).is_some();
        let mut signal = [0u8; 1];
        for round in 0.. {
            if std::io::Read::read(&mut std::io::stdin(), &mut signal).unwrap() == 0 {
                return;
            }
            write_fifo(path.as_ref(), round, writes);
        }
    }

    /// 別のプロセスの書き手。代わりの子は fork だけで exec しないので、書き手が同じプロセスに居ると、子が書き口の複製を
    /// 持ち、終わりが来ない。
    struct FifoWriter(std::process::Child);

    impl FifoWriter {
        fn start(path: &std::path::Path, writes: bool) -> Self {
            let mut command = Command::new(std::env::current_exe().unwrap());
            command.env(FIFO_WRITER, path);
            if writes {
                command.env(FIFO_WRITES, "1");
            }
            let child = command
                .args(["runner_process::tests::fifo_writer_process", "--exact"])
                .stdin(std::process::Stdio::piped())
                .stdout(std::process::Stdio::null())
                .stderr(std::process::Stdio::null())
                .spawn()
                .unwrap();
            FIFO_OTHERS[1].store(child.id() as i32, Ordering::SeqCst);
            Self(child)
        }

        /// 次の 1 回分を書かせる。
        fn go(&mut self) {
            std::io::Write::write_all(self.0.stdin.as_mut().unwrap(), b"x").unwrap();
        }

        /// 書き終えて閉じるまで待つ。
        fn finish(mut self) {
            drop(self.0.stdin.take());
            assert!(self.0.wait().unwrap().success());
        }
    }

    /// 途中で不合格になっても、書き手を残さない。
    impl Drop for FifoWriter {
        fn drop(&mut self) {
            FIFO_OTHERS[1].store(0, Ordering::SeqCst);
            let _ = self.0.kill();
            let _ = self.0.wait();
        }
    }

    /// `source` を写す代わりの子を置き、`started` を呼んでから、写した物を読む。
    fn copied(source: &Source<'_>, started: impl FnOnce(&Worker)) -> Vec<u8> {
        let (read, write) = pipe().unwrap();
        let worker = start_copy(source, write.as_fd(), Some(dies(&read))).unwrap();
        FIFO_OTHERS[0].store(worker.pid, Ordering::SeqCst);
        drop(write);
        started(&worker);
        let mut out = Vec::new();
        std::io::Read::read_to_end(&mut std::fs::File::from(read), &mut out).unwrap();
        FIFO_OTHERS[0].store(0, Ordering::SeqCst);
        assert_eq!(collect(worker.pid).unwrap(), ChildStatus::Exited(0));
        out
    }

    /// 書き手が閉じる時点をずらしながら、代わりの子が終わりまで読めることを繰り返し確かめる。`read` や `poll` だけで
    /// 待つと、macOS では止まることがある(#589)。
    fn copy_many_fifos(name: &str, late: bool, writes: bool) {
        if !alone(name) {
            return;
        }
        let dir = scratch(name);
        let path = dir.join("fifo");
        let bytes = path.clone().into_os_string().into_encoded_bytes();
        crate::implement_guard::make_fifo(&bytes, 0o600).unwrap();
        let mut writer = FifoWriter::start(&path, writes);
        watch_fifo();
        for round in 0..fifo_rounds(4_000) {
            // Linux の `Source::Late` は、半分の回で、書き手が来る前から待つ。Mac の `open_now` は、書き手が来るまで開く所で待つ。
            let waits = late && cfg!(not(target_os = "macos")) && round % 2 == 1;
            if !waits {
                writer.go();
            }
            let opened = late.then(|| open_now(&Cwd::startup(), &bytes).unwrap());
            let source = match &opened {
                Some(fd) => Source::Late(fd.as_fd()),
                None => Source::Path(None, &bytes),
            };
            let out = copied(&source, |worker| {
                if waits {
                    // 何も書かない形では、待たずに終わっても中身が同じなので、ときどき、待っていることを見る。
                    if round % 500 == 1 {
                        std::thread::sleep(Duration::from_millis(20));
                        assert!(!has_ended(worker.pid), "書き手を待たずに終わった");
                    }
                    writer.go();
                }
            });
            assert!(
                out == fifo_body(round, writes),
                "{round} 回目: {} バイト",
                out.len()
            );
            drop(opened);
            FIFO_TURN.store(round + 1, Ordering::SeqCst);
        }
        writer.finish();
        std::fs::remove_dir_all(dir).unwrap();
        println!("CHILD-OK");
    }

    #[test]
    fn copy_by_path_ends_when_the_writer_closes_without_writing() {
        copy_many_fifos(
            "copy_by_path_ends_when_the_writer_closes_without_writing",
            false,
            false,
        );
    }

    #[test]
    fn copy_by_path_ends_when_the_writer_closes_after_writing() {
        copy_many_fifos(
            "copy_by_path_ends_when_the_writer_closes_after_writing",
            false,
            true,
        );
    }

    #[test]
    fn late_copy_ends_when_the_writer_closes_without_writing() {
        copy_many_fifos(
            "late_copy_ends_when_the_writer_closes_without_writing",
            true,
            false,
        );
    }

    #[test]
    fn late_copy_ends_when_the_writer_closes_after_writing() {
        copy_many_fifos(
            "late_copy_ends_when_the_writer_closes_after_writing",
            true,
            true,
        );
    }

    /// 1,024 以上の番号の複製。
    pub(crate) fn high_copy(fd: BorrowedFd<'_>) -> OwnedFd {
        // SAFETY: getrlimit・setrlimit には有効な置き場を渡し、fcntl は整数だけを使う。複製の持ち主は、返す値だけ。
        unsafe {
            let mut limit: libc::rlimit = std::mem::zeroed();
            assert_eq!(libc::getrlimit(libc::RLIMIT_NOFILE, &mut limit), 0);
            if limit.rlim_cur < 2_048 {
                limit.rlim_cur = 2_048;
                assert_eq!(
                    libc::setrlimit(libc::RLIMIT_NOFILE, &limit),
                    0,
                    "開けるファイルの数の上限を 2,048 へ上げられない: {}",
                    io::Error::last_os_error()
                );
            }
            let high = libc::fcntl(fd.as_raw_fd(), libc::F_DUPFD_CLOEXEC, 1_024);
            assert!(high >= 1_024, "{}", io::Error::last_os_error());
            OwnedFd::from_raw_fd(high)
        }
    }

    /// `select` で扱えない番号の入力も、代わりの子が終わりまで読む。
    #[test]
    fn high_numbers_are_copied_to_the_end() {
        if !alone("high_numbers_are_copied_to_the_end") {
            return;
        }
        let dir = scratch("high");
        watch_fifo();
        let want = fifo_body(0, true);
        let file = dir.join("file");
        std::fs::write(&file, &want).unwrap();
        let fifo = dir.join("fifo");
        let name = fifo.clone().into_os_string().into_encoded_bytes();
        crate::implement_guard::make_fifo(&name, 0o600).unwrap();
        for late in [false, true] {
            let read = |fd: OwnedFd| {
                let source = if late {
                    Source::Late(fd.as_fd())
                } else {
                    Source::Open(fd.as_fd())
                };
                copied(&source, |_| {})
            };
            let opened = std::fs::File::open(&file).unwrap();
            assert_eq!(read(high_copy(opened.as_fd())), want, "{late}");
            // 書き終えて閉じてから読み始める(Mac では、読む間に閉じると止まりうる)。
            let mut writer = FifoWriter::start(&fifo, true);
            writer.go();
            let opened = std::fs::File::open(&fifo).unwrap();
            writer.finish();
            assert_eq!(read(high_copy(opened.as_fd())), want, "{late}");
        }
        // Linux の `Source::Late` は、書き手も待つ。
        #[cfg(not(target_os = "macos"))]
        for writes in [false, true] {
            let mut writer = FifoWriter::start(&fifo, writes);
            let opened = open_now(&Cwd::startup(), &name).unwrap();
            let high = high_copy(opened.as_fd());
            drop(opened);
            let out = copied(&Source::Late(high.as_fd()), |worker| {
                std::thread::sleep(Duration::from_millis(200));
                assert!(!has_ended(worker.pid), "書き手を待たずに終わった");
                writer.go();
            });
            assert_eq!(out, fifo_body(0, writes));
            writer.finish();
        }
        std::fs::remove_dir_all(dir).unwrap();
        println!("CHILD-OK");
    }

    /// `peek` は終わり方を読むだけで、回収しない。
    #[test]
    fn peek_reads_the_end_without_reaping() {
        for (script, want) in [
            ("exit 3", ChildStatus::Exited(3)),
            ("kill -KILL $$", ChildStatus::Signaled(libc::SIGKILL, false)),
            ("kill -TERM $$", ChildStatus::Signaled(libc::SIGTERM, false)),
        ] {
            let mut child = Command::new("/bin/sh")
                .args(["-c", &format!("read go; {script}")])
                .stdin(std::process::Stdio::piped())
                .spawn()
                .unwrap();
            let pid = i32::try_from(child.id()).unwrap();
            assert_eq!(peek(pid), None);
            drop(child.stdin.take());
            until("子が終わらない", || peek(pid).is_some());
            assert_eq!(peek(pid), Some(want));
            assert!(child.wait().is_ok());
            assert_eq!(peek(pid), None);
        }
    }

    /// `children` は `pgrep -P` と同じ相手を選ぶ(直接の子・別のセッションの子・回収前の子を含み、孫は含まない)。
    #[test]
    fn children_are_the_ones_pgrep_selects() {
        let mut shell = Command::new("/bin/sh")
            .args([
                "-c",
                "sleep 600 & (sleep 600 & wait) & perl -e 'use POSIX; setsid(); exec \"sleep\", \"600\"' & true & exec sleep 600",
            ])
            .process_group(0)
            .spawn()
            .unwrap();
        let parent = i32::try_from(shell.id()).unwrap();
        let pgrep = || -> BTreeSet<i32> {
            let output = Command::new("pgrep")
                .args(["-P", &parent.to_string()])
                .output()
                .unwrap();
            String::from_utf8(output.stdout)
                .unwrap()
                .lines()
                .map(|line| line.trim().parse().unwrap())
                .collect()
        };
        let ours = || -> BTreeSet<i32> { children(parent).iter().map(|kin| kin.pid).collect() };
        // 孫までそろい、前後で変わらない所で比べる。
        until("子がそろわないか、pgrep と違う", || {
            let kin = ours();
            let below: usize = kin.iter().map(|pid| children(*pid).len()).sum();
            kin.len() >= 3 && below == 1 && kin == pgrep() && kin == ours()
        });
        let kin = children(parent);
        assert!(kin.iter().all(is_same));
        let grandchildren: BTreeSet<i32> = kin
            .iter()
            .flat_map(|kin| children(kin.pid))
            .map(|kin| kin.pid)
            .collect();
        assert_eq!(grandchildren.len(), 1);
        assert!(ours().is_disjoint(&grandchildren));
        for pid in grandchildren {
            send(pid, libc::SIGKILL);
        }
        for kin in &kin {
            send(kin.pid, libc::SIGKILL);
        }
        send(-parent, libc::SIGKILL);
        assert_eq!(shell.wait().unwrap().signal(), Some(libc::SIGKILL));
        let gone = Kin {
            pid: parent,
            ..kin[0]
        };
        assert!(!is_same(&gone));
        assert!(children(parent).is_empty());
    }
}
