//! R4N(#546)専用の OS 部品。旧版 publish-guard.py(本家 CPython 3.10.11)と同じ OS の呼び出しを、1 回ずつ行う。
//!
//! - 単位 1: `os.path.isdir`(リンクを辿る `stat`)と、`shutil.get_terminal_size` が調べる標準出力の端末の幅。
//! - 単位 2: 旧 `subprocess.run`(Python 3.10)と同じ子の起動と待ち([`run`])。R4G の `r4g/process.rs` の非公開の
//!   部品(`fork_exec`・`Plan`・`SignalPlan`・`ChildArgs`・`c_strings`・`high`・`read_outputs`・`wait_with_timeout`・
//!   `kill_and_reap` など)の、旧 Python の経路だけを写し、次を足した(`r4g/process.rs` は変えない)。
//!   - 標準入力の本文(`subprocess.run(input=…)`。`select.PIPE_BUF` ずつ書く・空なら書かずに閉じる・`EPIPE` は捨てて閉じる)。
//!   - 実行するパスと `argv[0]` を分けて渡す口(確かめの子のため。PATH を探さない)。
//!   - 割込み(SIGINT)の印は、呼出元が渡す関数で読む(R4N は R4U の印 1 つを使う)。
//! - 単位 5: PR の本文の読み込み(旧版の `read_body`)の、開く・`fstat`・`read` の 1 回ずつ。順と文は cli の `body.rs` が持つ。
//! - 書込みは platform の `check_links::write`(libc の `write` を 1 回)を使い、ここには置かない。
//!   検査入口だけが当てる故障の規則は、cli の側の包みが持つ。
//! - fork の後の子は、確保も panic もせず、libc の呼出しだけで `execve` か `_exit` へ進む。

/// `os.path.isdir(path)`(genericpath.py:39-45)。リンクを辿る `stat` が失敗すれば、理由を問わず偽。
/// 旧版の引数は NUL を含まないが、含むときも `os.stat` の `ValueError` と同じく偽になる。
pub fn is_dir(path: &[u8]) -> bool {
    use std::os::unix::ffi::OsStrExt;
    rustix::fs::stat(std::ffi::OsStr::from_bytes(path)).is_ok_and(|stat| {
        rustix::fs::FileType::from_raw_mode(stat.st_mode) == rustix::fs::FileType::Directory
    })
}

/// `os.get_terminal_size(1)`(`ioctl(1, TIOCGWINSZ)`)の列の数。端末でない・取れないときは None。
/// 0 はそのまま返す(本家 3.10.11 の `shutil.get_terminal_size` も 0 のまま使う)。
pub fn stdout_terminal_columns() -> Option<u16> {
    rustix::termios::tcgetwinsize(std::io::stdout())
        .ok()
        .map(|size| size.ws_col)
}

// ---------------------------------------------------------------- 子の起動(旧 subprocess の写し)

pub use crate::r4g::Errno;
pub use crate::r4g::process::{
    Completed, ExecFailure, ExecStage, PythonEnviron, RunError, SpawnError, TimeoutStage,
    ValueError, python_executable_list,
};
use rustix::event::{PollFd, PollFlags, Timespec, poll};
use rustix::fd::{AsFd, AsRawFd, OwnedFd, RawFd};
use std::ffi::CString;
use std::os::raw::{c_char, c_int};
use std::time::{Duration, Instant};

/// 信号の数(Linux は `_NSIG`、Mac は `NSIG`)。
#[cfg(target_os = "linux")]
const SIGNAL_LIMIT: c_int = 65;
#[cfg(not(target_os = "linux"))]
const SIGNAL_LIMIT: c_int = 32;

/// `select.PIPE_BUF`(旧 `_communicate` が 1 回に書く本文の大きさ)。
#[cfg(target_os = "linux")]
pub const PIPE_BUF: usize = 4096;
#[cfg(not(target_os = "linux"))]
pub const PIPE_BUF: usize = 512;

/// 旧 `Popen._sigint_wait_secs`。
const SIGINT_WAIT_SECONDS: f64 = 0.25;

fn last_errno() -> Errno {
    Errno::from_raw_os_error(
        std::io::Error::last_os_error()
            .raw_os_error()
            .unwrap_or(libc::EIO),
    )
}

fn errno_value() -> c_int {
    last_errno().raw_os_error()
}

/// 子の終わり方(旧 `Popen.returncode`。信号で終わった子は負の数)。
fn returncode_of(raw: c_int) -> i32 {
    if libc::WIFSIGNALED(raw) {
        -libc::WTERMSIG(raw)
    } else {
        libc::WEXITSTATUS(raw)
    }
}

/// 起動した直接の子 1 個。`Drop` は回収しない(旧 Python の割込みの経路と同じく、残りうる)。
#[derive(Debug)]
pub struct Child {
    pid: libc::pid_t,
    returncode: Option<i32>,
}

impl Child {
    pub fn pid(&self) -> i32 {
        self.pid
    }

    fn waitpid(&mut self, options: c_int) -> Result<Option<i32>, Errno> {
        if let Some(code) = self.returncode {
            return Ok(Some(code));
        }
        let mut raw = 0;
        // SAFETY: 自分が起動した子の番号と、有効な出力先を渡す。
        let result = unsafe { libc::waitpid(self.pid, &mut raw, options) };
        if result == 0 {
            return Ok(None);
        }
        let code = if result < 0 {
            let error = last_errno();
            // 旧 `subprocess` は、回収できない子(SIGCHLD を無視した起動など)を終了値 0 とする。
            if error != Errno::CHILD {
                return Err(error);
            }
            0
        } else {
            returncode_of(raw)
        };
        self.returncode = Some(code);
        Ok(Some(code))
    }

    /// `waitpid(pid, WNOHANG)`。
    fn try_wait(&mut self) -> Result<Option<i32>, Errno> {
        self.waitpid(libc::WNOHANG)
    }

    /// `waitpid(pid, 0)`。信号で中断したら `Err(INTR)` を返し、呼出側に信号を確かめさせる。
    fn wait(&mut self) -> Result<i32, Errno> {
        self.waitpid(0).map(|code| code.expect("blocking waitpid"))
    }

    /// 旧 `Popen.send_signal`: まず回収を試み、終わっていなければ送る。`ESRCH` は無視する。
    fn send_signal(&mut self, signal: c_int) -> Result<(), Errno> {
        if self.try_wait()?.is_some() {
            return Ok(());
        }
        // SAFETY: 自分が起動し、まだ回収していない子の番号へ送る。
        if unsafe { libc::kill(self.pid, signal) } == 0 {
            return Ok(());
        }
        match last_errno() {
            Errno::SRCH => Ok(()),
            error => Err(error),
        }
    }
}

struct Plan {
    candidates: Vec<CString>,
    argv: Vec<CString>,
    envp: Vec<CString>,
    targets: [RawFd; 3],
}

enum ForkError {
    Os(Errno),
    Child(ExecFailure),
    /// 起動の報告を待つ間か、exec が済んだ直後に SIGINT の印が立った(子は止めず、待たず、回収しない)。
    Interrupted,
}

/// テスト専用の切替え。`close_range` が使えない経路(1)と、fd の列挙にも失敗する経路(2)を流す。
#[cfg(test)]
static TEST_CLOSE_PATH: std::sync::atomic::AtomicU8 = std::sync::atomic::AtomicU8::new(0);

#[cfg(test)]
fn test_close_path() -> u8 {
    TEST_CLOSE_PATH.load(std::sync::atomic::Ordering::SeqCst)
}

#[cfg(not(test))]
fn test_close_path() -> u8 {
    0
}

/// テスト専用。最後の起動で選んだ閉じ方(1: close_range・2: 列挙・3: 総当たり)。
#[cfg(test)]
static TEST_LAST_CLOSE: std::sync::atomic::AtomicU8 = std::sync::atomic::AtomicU8::new(0);

/// `close_range(CLOSE_RANGE_CLOEXEC)` が使えるか(Linux 5.11 以上)。親で 1 回だけ確かめる。
#[cfg(target_os = "linux")]
fn close_range_cloexec_works() -> bool {
    static WORKS: std::sync::OnceLock<bool> = std::sync::OnceLock::new();
    test_close_path() == 0
        && *WORKS.get_or_init(|| {
            // 開いていない最大の番号だけを範囲にするので、何も変わらない。
            // SAFETY: 引数の型を c_uint にそろえた、可変長の引数のシステムコール。
            unsafe {
                libc::syscall(
                    libc::SYS_close_range,
                    libc::c_uint::MAX,
                    libc::c_uint::MAX,
                    libc::CLOSE_RANGE_CLOEXEC,
                ) == 0
            }
        })
}

#[cfg(not(target_os = "linux"))]
fn close_range_cloexec_works() -> bool {
    false
}

/// 開いている fd の番号を親で列挙する(Linux は `/proc/self/fd`、Mac は `/dev/fd`)。
fn open_descriptors() -> Result<Vec<RawFd>, Errno> {
    if test_close_path() == 2 {
        return Err(Errno::NOENT);
    }
    let directory = if cfg!(target_os = "linux") {
        c"/proc/self/fd"
    } else {
        c"/dev/fd"
    };
    let fd = crate::r4g::fs::open_at(
        None,
        directory,
        rustix::fs::OFlags::RDONLY | rustix::fs::OFlags::DIRECTORY,
    )?;
    let mut list = Vec::new();
    crate::r4g::fs::scandir::<()>(fd.as_fd(), |name| {
        if let Some(number) = std::str::from_utf8(name)
            .ok()
            .and_then(|text| text.parse::<RawFd>().ok())
        {
            list.push(number);
        }
        Ok(())
    })
    .map_err(|error| match error {
        crate::r4g::fs::ScanError::Os(error) => error,
        crate::r4g::fs::ScanError::Stopped(()) => Errno::IO,
    })?;
    Ok(list)
}

/// 旧 Python の `safe_get_max_fd`: `sysconf(_SC_OPEN_MAX)`、取れなければ 256。
fn max_descriptor() -> RawFd {
    // SAFETY: 設定値を読むだけである。
    let limit = unsafe { libc::sysconf(libc::_SC_OPEN_MAX) };
    if limit < 0 {
        256
    } else {
        RawFd::try_from(limit).unwrap_or(RawFd::MAX)
    }
}

/// 子で 3 以上の fd に `FD_CLOEXEC` を付ける方法(旧 Python の `close_fds=True` と同じ結果)。
enum CloseInherited {
    /// `close_range`。失敗したら上限までの総当たりへ切り替える。
    CloseRange { limit: RawFd },
    /// 親で列挙した番号。
    Listed(Vec<RawFd>),
    /// 列挙にも失敗したときの、上限までの総当たり(旧 Python の `_close_range_brute_force`)。
    UpTo(RawFd),
}

/// 子の中で、失敗の段階とエラー番号を報告の pipe へ書き、終わる。確保をしない。
///
/// # Safety
///
/// fork の後の子の中でだけ呼ぶ。
unsafe fn child_fail(report: RawFd, stage: ExecStage, errno: c_int) -> ! {
    let mut record = [0u8; 5];
    record[0] = match stage {
        ExecStage::BeforeExec => 0,
        ExecStage::Exec => 1,
    };
    record[1..].copy_from_slice(&errno.to_le_bytes());
    let mut written = 0;
    while written < record.len() {
        // SAFETY: 有効な受け皿の残りを渡す。
        let count = unsafe {
            libc::write(
                report,
                record[written..].as_ptr().cast(),
                record.len() - written,
            )
        };
        if count > 0 {
            written += count as usize;
        } else if count < 0 && errno_value() == libc::EINTR {
            continue;
        } else {
            break;
        }
    }
    // 終了値は使わない(旧 Python の子と同じ 255)。
    // SAFETY: 子を終える。atexit の処理もバッファの flush もしない。
    unsafe { libc::_exit(255) }
}

struct ChildArgs<'a> {
    candidates: &'a [*const c_char],
    argv: *const *const c_char,
    envp: *const *const c_char,
    targets: [RawFd; 3],
    close: &'a CloseInherited,
}

/// 子で `sigaction` を 1 つ設定する。失敗は見ない(旧 Python の PyOS_setsig と同じ)。
///
/// # Safety
///
/// fork の後の子の中でだけ呼ぶ。
unsafe fn child_set_signal(signal: c_int, handler: libc::sighandler_t) {
    // SAFETY: zeroed の sigaction へ既定か無視を入れる。
    let mut action: libc::sigaction = unsafe { std::mem::zeroed() };
    action.sa_sigaction = handler;
    // SAFETY: 有効な sigaction を渡す。
    unsafe { libc::sigaction(signal, &action, std::ptr::null_mut()) };
}

/// 子で 3 以上の番号へ `FD_CLOEXEC` を付ける。閉じた番号の EBADF は無視する(旧 Python と同じ)。
///
/// # Safety
///
/// fork の後の子の中でだけ呼ぶ。
unsafe fn child_cloexec(fd: RawFd) {
    // SAFETY: 番号の印を付けるだけである。
    unsafe { libc::fcntl(fd, libc::F_SETFD, libc::FD_CLOEXEC) };
}

/// fork の後の子。確保・panic・ロックを使わず、libc の呼出しだけで進む。
///
/// # Safety
///
/// fork の直後の子の中でだけ呼ぶ。`args` の指す値は、fork の前に親が作って生かしたもの。
unsafe fn child_main(args: &ChildArgs<'_>, mask: &libc::sigset_t, report: RawFd) -> ! {
    // 1. 標準入出力。0〜2 にある元の fd は、上書きされないよう先に 3 以上へ移す。
    let mut targets = args.targets;
    for (index, target) in targets.iter_mut().enumerate() {
        if *target < 3 && *target != index as RawFd {
            // SAFETY: 開いた番号を複製するだけである。
            let moved = unsafe { libc::fcntl(*target, libc::F_DUPFD_CLOEXEC, 3) };
            if moved < 0 {
                // SAFETY: この関数は子の中でだけ動く。
                unsafe { child_fail(report, ExecStage::BeforeExec, errno_value()) };
            }
            *target = moved;
        }
    }
    for (index, source) in targets.iter().enumerate() {
        let index = index as RawFd;
        if *source == index {
            // dup2 が何もしない場合は、旧 Python と同じく FD_CLOEXEC を外す。
            // SAFETY: 番号の印を読み書きするだけである。
            let flags = unsafe { libc::fcntl(index, libc::F_GETFD) };
            if flags < 0
                || unsafe { libc::fcntl(index, libc::F_SETFD, flags & !libc::FD_CLOEXEC) } < 0
            {
                // SAFETY: この関数は子の中でだけ動く。
                unsafe { child_fail(report, ExecStage::BeforeExec, errno_value()) };
            }
        // SAFETY: 開いた番号を 0〜2 へ複製する。
        } else if unsafe { libc::dup2(*source, index) } < 0 {
            // SAFETY: この関数は子の中でだけ動く。
            unsafe { child_fail(report, ExecStage::BeforeExec, errno_value()) };
        }
    }
    // 2. 信号の扱い: SIGPIPE・SIGXFSZ を既定へ戻し、mask で止めていない信号の関数を既定へ戻す
    // (旧 Python の `_posixsubprocess` の restore_signals と reset_signal_handlers)。
    // SAFETY: 子の中である。
    unsafe {
        child_set_signal(libc::SIGPIPE, libc::SIG_DFL);
        child_set_signal(libc::SIGXFSZ, libc::SIG_DFL);
    }
    for signal in 1..SIGNAL_LIMIT {
        if signal == libc::SIGKILL || signal == libc::SIGSTOP {
            continue;
        }
        // SAFETY: mask は親が渡した有効な sigset_t である。
        if unsafe { libc::sigismember(mask, signal) } == 1 {
            continue;
        }
        // SAFETY: zeroed の sigaction は出力先として有効である。
        let mut old: libc::sigaction = unsafe { std::mem::zeroed() };
        // SAFETY: 読むだけの呼出し。内部用の信号では EINVAL になるので飛ばす。
        if unsafe { libc::sigaction(signal, std::ptr::null(), &mut old) } != 0 {
            continue;
        }
        if old.sa_sigaction == libc::SIG_DFL || old.sa_sigaction == libc::SIG_IGN {
            continue;
        }
        // SAFETY: 子の中である。
        unsafe { child_set_signal(signal, libc::SIG_DFL) };
    }
    // 3. 親が起動の前に持っていた mask へ戻す。
    // SAFETY: mask は親が渡した有効な sigset_t である。
    let result = unsafe { libc::pthread_sigmask(libc::SIG_SETMASK, mask, std::ptr::null_mut()) };
    if result != 0 {
        // SAFETY: この関数は子の中でだけ動く。
        unsafe { child_fail(report, ExecStage::BeforeExec, result) };
    }
    // 4. 3 以上の fd に FD_CLOEXEC を付ける。
    match args.close {
        CloseInherited::CloseRange { limit } => {
            #[cfg(target_os = "linux")]
            // SAFETY: 引数の型を c_uint にそろえた、可変長の引数のシステムコール。
            let done = unsafe {
                libc::syscall(
                    libc::SYS_close_range,
                    3 as libc::c_uint,
                    libc::c_uint::MAX,
                    libc::CLOSE_RANGE_CLOEXEC,
                )
            } == 0;
            #[cfg(not(target_os = "linux"))]
            let done = false;
            if !done {
                for fd in 3..*limit {
                    // SAFETY: 子の中である。
                    unsafe { child_cloexec(fd) };
                }
            }
        }
        CloseInherited::Listed(list) => {
            for fd in list.iter().filter(|fd| **fd >= 3) {
                // SAFETY: 子の中である。
                unsafe { child_cloexec(*fd) };
            }
        }
        CloseInherited::UpTo(limit) => {
            for fd in 3..*limit {
                // SAFETY: 子の中である。
                unsafe { child_cloexec(fd) };
            }
        }
    }
    // 5. 候補へ順に execve する。報告するのは、ENOENT・ENOTDIR でない最初の失敗か、最後の失敗。
    // ENOEXEC で sh に替えない(旧 Python の `_posixsubprocess` と同じ)。
    let mut saved = 0;
    let mut last = libc::ENOENT;
    for candidate in args.candidates {
        // SAFETY: 親が作った NUL 終端の文字列と、null で終わる並びを渡す。
        unsafe { libc::execve(*candidate, args.argv, args.envp) };
        last = errno_value();
        if last != libc::ENOENT && last != libc::ENOTDIR && saved == 0 {
            saved = last;
        }
    }
    let errno = if saved != 0 { saved } else { last };
    // SAFETY: この関数は子の中でだけ動く。
    unsafe { child_fail(report, ExecStage::Exec, errno) }
}

fn c_strings(items: &[Vec<u8>]) -> Option<Vec<CString>> {
    items
        .iter()
        .map(|item| CString::new(item.clone()).ok())
        .collect()
}

fn pointers(items: &[CString]) -> Vec<*const c_char> {
    items
        .iter()
        .map(|item| item.as_ptr())
        .chain(std::iter::once(std::ptr::null()))
        .collect()
}

/// 両端とも 3 以上で `FD_CLOEXEC` 付きの pipe。0〜2 が閉じた起動でも、標準入出力の番号を使わない。
fn pipe() -> Result<(OwnedFd, OwnedFd), Errno> {
    let (reader, writer) = std::io::pipe()
        .map_err(|error| Errno::from_raw_os_error(error.raw_os_error().unwrap_or(libc::EIO)))?;
    Ok((high(OwnedFd::from(reader))?, high(OwnedFd::from(writer))?))
}

fn high(fd: OwnedFd) -> Result<OwnedFd, Errno> {
    if fd.as_raw_fd() >= 3 {
        Ok(fd)
    } else {
        rustix::io::fcntl_dupfd_cloexec(&fd, 3)
    }
}

/// 子を起動し、exec の成否の報告を待つ。
///
/// 旧 Python の `Popen._execute_child` は、報告の pipe を `os.read` で待つ。その間か直後(`with` に入る前)の SIGINT は
/// `KeyboardInterrupt` になり、`Popen.__init__` から外へ出る(`run` の `with` に入らないので、子に SIGKILL を送らず、
/// 待たず、回収しない。子は残る)。同じく、待つ間の EINTR の後と、exec が済んだ直後に印を見て、立っていれば
/// `ForkError::Interrupted` を返す。
fn fork_exec(
    plan: &Plan,
    report: (OwnedFd, OwnedFd),
    interrupted: &mut dyn FnMut() -> bool,
) -> Result<Child, ForkError> {
    let candidates: Vec<*const c_char> = plan.candidates.iter().map(|c| c.as_ptr()).collect();
    let argv = pointers(&plan.argv);
    let envp = pointers(&plan.envp);
    let close = if close_range_cloexec_works() {
        CloseInherited::CloseRange {
            limit: max_descriptor(),
        }
    } else {
        match open_descriptors() {
            Ok(list) => CloseInherited::Listed(list),
            Err(_) => CloseInherited::UpTo(max_descriptor()),
        }
    };
    #[cfg(test)]
    TEST_LAST_CLOSE.store(
        match close {
            CloseInherited::CloseRange { .. } => 1,
            CloseInherited::Listed(_) => 2,
            CloseInherited::UpTo(_) => 3,
        },
        std::sync::atomic::Ordering::SeqCst,
    );
    let args = ChildArgs {
        candidates: &candidates,
        argv: argv.as_ptr(),
        envp: envp.as_ptr(),
        targets: plan.targets,
        close: &close,
    };
    let (report_read, report_write) = report;
    // 子が信号の関数を動かさないよう、fork の前後は全部の信号を止める(旧 Python の vfork と同じ)。
    // SAFETY: zeroed の sigset_t へ sigfillset で書く。
    let mut all: libc::sigset_t = unsafe { std::mem::zeroed() };
    // SAFETY: zeroed の sigset_t は出力先として有効である。
    let mut old: libc::sigset_t = unsafe { std::mem::zeroed() };
    // SAFETY: 有効な sigset_t を渡す。
    let result = unsafe {
        libc::sigfillset(&mut all);
        libc::pthread_sigmask(libc::SIG_BLOCK, &all, &mut old)
    };
    if result != 0 {
        return Err(ForkError::Os(Errno::from_raw_os_error(result)));
    }
    // SAFETY: 子は child_main へ進み、確保も panic もせずに execve か _exit で終わる。
    let pid = unsafe { libc::fork() };
    if pid == 0 {
        // SAFETY: fork の直後の子である。
        unsafe { child_main(&args, &old, report_write.as_raw_fd()) };
    }
    let fork_error = (pid < 0).then(last_errno);
    // SAFETY: 起動の前の mask へ戻す。
    unsafe { libc::pthread_sigmask(libc::SIG_SETMASK, &old, std::ptr::null_mut()) };
    drop(report_write);
    if let Some(error) = fork_error {
        return Err(ForkError::Os(error));
    }
    let mut child = Child {
        pid,
        returncode: None,
    };
    let mut record = [0u8; 5];
    let mut received = 0;
    while received < record.len() {
        match rustix::io::read(&report_read, &mut record[received..]) {
            Ok(0) => break,
            Ok(count) => received += count,
            Err(Errno::INTR) => {
                if interrupted() {
                    return Err(ForkError::Interrupted);
                }
            }
            Err(error) => return Err(ForkError::Os(error)),
        }
    }
    if received == 0 {
        if interrupted() {
            return Err(ForkError::Interrupted);
        }
        return Ok(child);
    }
    let failure = if received == record.len() {
        ExecFailure {
            stage: if record[0] == 1 {
                ExecStage::Exec
            } else {
                ExecStage::BeforeExec
            },
            errno: Errno::from_raw_os_error(i32::from_le_bytes([
                record[1], record[2], record[3], record[4],
            ])),
        }
    } else {
        ExecFailure {
            stage: ExecStage::BeforeExec,
            errno: Errno::IO,
        }
    };
    // 報告の後に終わった子を回収する。回収できない子(ECHILD)は、もう居ないので待たない。
    loop {
        match child.wait() {
            Ok(_) | Err(Errno::CHILD) => break,
            Err(Errno::INTR) => continue,
            Err(error) => return Err(ForkError::Os(error)),
        }
    }
    Err(ForkError::Child(failure))
}

/// 旧 `subprocess.run` へ渡す内容。
pub struct ChildCommand<'a> {
    /// `args`。先頭が子の `argv[0]`。
    pub args: &'a [Vec<u8>],
    pub env: &'a PythonEnviron,
    /// 実行するファイル。None なら旧 `subprocess` と同じく `args[0]` を子の環境の `PATH` で探す
    /// (`/` を含めばそのまま)。Some ならそのパスだけを `execve` する(確かめの子。PATH を探さない)。
    pub executable: Option<&'a [u8]>,
    /// 標準入力の本文(`input=`)。None なら標準入力は `/dev/null`。
    pub input: Option<&'a [u8]>,
}

/// 起動した子と、親の側の pipe の端。
struct Spawned {
    child: Child,
    stdin: Option<OwnedFd>,
    stdout: OwnedFd,
    stderr: OwnedFd,
}

/// 旧 `Popen(args, env=env, stdin=DEVNULL か PIPE, stdout=PIPE, stderr=PIPE)`。
/// `popen` の失敗(起動の失敗か、起動の報告を待つ間の SIGINT)。
enum PopenError {
    Spawn(SpawnError),
    Interrupted,
}

impl From<SpawnError> for PopenError {
    fn from(error: SpawnError) -> Self {
        Self::Spawn(error)
    }
}

fn popen(
    command: &ChildCommand<'_>,
    interrupted: &mut dyn FnMut() -> bool,
) -> Result<Spawned, PopenError> {
    // 旧 `_get_handles` の順: 標準入力・標準出力・標準エラー。
    let (stdin_read, stdin_write) = match command.input {
        None => {
            let devnull = crate::r4g::fs::open_at(None, c"/dev/null", rustix::fs::OFlags::RDWR)
                .map_err(SpawnError::DevNull)?;
            (high(devnull).map_err(SpawnError::DevNull)?, None)
        }
        Some(_) => {
            let (read, write) = pipe().map_err(SpawnError::Os)?;
            (read, Some(write))
        }
    };
    let (out_read, out_write) = pipe().map_err(SpawnError::Os)?;
    let (err_read, err_write) = pipe().map_err(SpawnError::Os)?;
    let report = pipe().map_err(SpawnError::Os)?;
    let mut envp = Vec::with_capacity(command.env.len());
    for (key, value) in command.env.iter() {
        if key.contains(&b'=') {
            return Err(SpawnError::Value(ValueError::IllegalEnvironmentName).into());
        }
        let mut entry = key.to_vec();
        entry.push(b'=');
        entry.extend_from_slice(value);
        envp.push(entry);
    }
    let candidates = match command.executable {
        Some(path) => vec![path.to_vec()],
        None => python_executable_list(
            command.args.first().map(Vec::as_slice).unwrap_or_default(),
            command.env,
        ),
    };
    let (Some(candidates), Some(argv), Some(envp)) = (
        c_strings(&candidates),
        c_strings(command.args),
        c_strings(&envp),
    ) else {
        return Err(SpawnError::Value(ValueError::EmbeddedNull).into());
    };
    let plan = Plan {
        candidates,
        argv,
        envp,
        targets: [
            stdin_read.as_raw_fd(),
            out_write.as_raw_fd(),
            err_write.as_raw_fd(),
        ],
    };
    let child = fork_exec(&plan, report, interrupted).map_err(|error| match error {
        ForkError::Os(error) => PopenError::Spawn(SpawnError::Os(error)),
        ForkError::Child(failure) => PopenError::Spawn(SpawnError::Child(failure)),
        ForkError::Interrupted => PopenError::Interrupted,
    })?;
    // 旧版の _close_pipe_fds と同じく、子の側の端を閉じる。
    drop((stdin_read, out_write, err_write));
    Ok(Spawned {
        child,
        stdin: stdin_write,
        stdout: out_read,
        stderr: err_read,
    })
}

fn seconds_until(deadline: Instant) -> f64 {
    let now = Instant::now();
    if now <= deadline {
        (deadline - now).as_secs_f64()
    } else {
        -(now - deadline).as_secs_f64()
    }
}

/// 信号で中断できる眠り(旧 `time.sleep`)。中断したら `false`。
fn sleep_interruptible(seconds: f64) -> bool {
    let duration = Duration::from_secs_f64(seconds.max(0.0));
    let Ok(timeout) = Timespec::try_from(duration) else {
        return true;
    };
    !matches!(poll(&mut [], Some(&timeout)), Err(Errno::INTR))
}

enum WaitOutcome {
    Done(i32),
    Timeout,
    /// 割込み。値は、その時点の待ちの期限までの残り秒数。
    Interrupted(f64),
}

/// 旧 `Popen._wait(timeout)` の、期限付きの待ち。眠る前と、眠りが中断した後に割込みを確かめる。
fn wait_with_timeout(
    child: &mut Child,
    timeout: f64,
    interrupted: &mut dyn FnMut() -> bool,
) -> Result<WaitOutcome, Errno> {
    let started = Instant::now();
    let remaining = |started: Instant| timeout - started.elapsed().as_secs_f64();
    let mut delay = 0.0005_f64;
    loop {
        if let Some(code) = child.try_wait()? {
            return Ok(WaitOutcome::Done(code));
        }
        let left = remaining(started);
        if left <= 0.0 {
            return Ok(WaitOutcome::Timeout);
        }
        delay = (delay * 2.0).min(left).min(0.05);
        if interrupted() || (!sleep_interruptible(delay) && interrupted()) {
            return Ok(WaitOutcome::Interrupted(remaining(started)));
        }
    }
}

/// 旧 `Popen.wait()`(期限なし)。待つ前と、待ちが中断した後に割込みを確かめる。
fn wait_blocking(
    child: &mut Child,
    interrupted: &mut dyn FnMut() -> bool,
) -> Result<WaitOutcome, Errno> {
    loop {
        if interrupted() {
            return Ok(WaitOutcome::Interrupted(f64::INFINITY));
        }
        match child.wait() {
            Ok(code) => return Ok(WaitOutcome::Done(code)),
            Err(Errno::INTR) => {
                if interrupted() {
                    return Ok(WaitOutcome::Interrupted(f64::INFINITY));
                }
            }
            Err(error) => return Err(error),
        }
    }
}

/// 割込みの後の旧版の流れ(`communicate` の `except KeyboardInterrupt`)。
///
/// 最大 0.25 秒(待ちの期限の残りが短ければその分)子を待つ。待つ間の新しい割込み(2 回目の SIGINT)で、
/// 待ちを打ち切る。`extra_poll` なら、さらに 1 回だけ回収を試みる(`wait` の中の割込みが `communicate` へ
/// 伝わる経路)。`kill` なら、終わっていない子へ `SIGKILL` を送る(`run` の `except`)。回収はしない。
fn after_interrupt(
    child: &mut Child,
    limit: f64,
    extra_poll: bool,
    kill: bool,
    interrupted: &mut dyn FnMut() -> bool,
) -> RunError {
    let _ = wait_with_timeout(child, SIGINT_WAIT_SECONDS.min(limit), interrupted);
    if extra_poll {
        let _ = child.try_wait();
    }
    if kill {
        let _ = child.send_signal(libc::SIGKILL);
    }
    RunError::Interrupted
}

/// 期限切れか読取りの失敗の後の旧版の流れ: `SIGKILL` を送り(回収済みなら送らない)、回収する。
/// 回収を待つ間の割込みは、旧版と同じく 0.25 秒だけ待って、`SIGKILL` を送り直さずに返す。
fn kill_and_reap(
    child: &mut Child,
    interrupted: &mut dyn FnMut() -> bool,
    error: RunError,
) -> RunError {
    if let Err(kill_error) = child.send_signal(libc::SIGKILL) {
        return RunError::Os(kill_error);
    }
    match wait_blocking(child, interrupted) {
        Ok(WaitOutcome::Interrupted(limit)) => {
            after_interrupt(child, limit, false, false, interrupted)
        }
        Ok(_) => error,
        Err(wait_error) => RunError::Os(wait_error),
    }
}

enum Exchange {
    Done(Vec<u8>, Vec<u8>),
    Timeout(Vec<u8>, Vec<u8>),
    Interrupted,
    Os(Errno),
}

/// 旧 `Popen._communicate` の本文の書込みと出力の読取り(PollSelector・`PIPE_BUF` ずつの書込み・
/// 32768 バイトずつの読取り)。
///
/// 標準入力は、本文を書き終えたか子が閉じた(`EPIPE`)ときだけ、ここで閉じる。読み終えた pipe もここで閉じる。
/// 期限切れ・失敗・割込みのときは開いたまま返し、呼出側が旧版と同じ時点(回収の前か後)で閉じる。
/// 割込みは、待つ前と中断した後に確かめる。
fn exchange(
    stdin: &mut Option<OwnedFd>,
    input: &[u8],
    streams: &mut [Option<OwnedFd>; 2],
    deadline: Option<Instant>,
    interrupted: &mut dyn FnMut() -> bool,
) -> Exchange {
    let mut outputs = [Vec::new(), Vec::new()];
    let mut offset = 0;
    // 期限なし(`timeout=None`)では、旧 `_communicate` の `selector.select(None)` と同じく期限なしで待つ。
    let expired = |deadline: Option<Instant>| deadline.is_some_and(|at| seconds_until(at) < 0.0);
    while stdin.is_some() || streams.iter().any(Option::is_some) {
        if expired(deadline) {
            let [out, err] = outputs;
            return Exchange::Timeout(out, err);
        }
        if interrupted() {
            return Exchange::Interrupted;
        }
        // 旧版の PollSelector と同じく、ミリ秒へ切り上げる。
        let timeout = deadline.map(|at| {
            let milliseconds = (seconds_until(at) * 1e3).ceil();
            Timespec::try_from(Duration::from_millis(milliseconds as u64)).unwrap_or(Timespec {
                tv_sec: i64::MAX,
                tv_nsec: 0,
            })
        });
        // 旧版の登録の順(標準入力・標準出力・標準エラー)で、起きた物を扱う。
        let mut ready = [false; 3];
        {
            let mut fds = Vec::with_capacity(3);
            let mut indices = Vec::with_capacity(3);
            if let Some(stdin) = stdin.as_ref() {
                fds.push(PollFd::new(stdin, PollFlags::OUT));
                indices.push(0);
            }
            for (index, stream) in streams.iter().enumerate() {
                if let Some(stream) = stream {
                    fds.push(PollFd::new(stream, PollFlags::IN));
                    indices.push(index + 1);
                }
            }
            match poll(&mut fds, timeout.as_ref()) {
                Ok(_) => {}
                Err(Errno::INTR) => {
                    if interrupted() {
                        return Exchange::Interrupted;
                    }
                    continue;
                }
                Err(error) => return Exchange::Os(error),
            }
            for (fd, index) in fds.iter().zip(indices) {
                ready[index] = !fd.revents().is_empty();
            }
        }
        if expired(deadline) {
            let [out, err] = outputs;
            return Exchange::Timeout(out, err);
        }
        if ready[0] {
            let end = input.len().min(offset + PIPE_BUF);
            let pipe = stdin.as_ref().expect("ready stdin");
            loop {
                match rustix::io::write(pipe, &input[offset..end]) {
                    Ok(count) => {
                        offset += count;
                        if offset >= input.len() {
                            *stdin = None;
                        }
                        break;
                    }
                    // 子が標準入力を閉じた: BrokenPipeError を捨てて閉じる。
                    Err(Errno::PIPE) => {
                        *stdin = None;
                        break;
                    }
                    Err(Errno::INTR) => {
                        if interrupted() {
                            return Exchange::Interrupted;
                        }
                    }
                    Err(error) => return Exchange::Os(error),
                }
            }
        }
        for index in 0..2 {
            if !ready[index + 1] {
                continue;
            }
            let stream = streams[index].as_ref().expect("ready stream");
            let mut buffer = [0u8; 32768];
            let count = loop {
                match rustix::io::read(stream, &mut buffer) {
                    Ok(count) => break count,
                    Err(Errno::INTR) => {
                        if interrupted() {
                            return Exchange::Interrupted;
                        }
                    }
                    Err(error) => return Exchange::Os(error),
                }
            };
            if count == 0 {
                streams[index] = None;
            } else {
                outputs[index].extend_from_slice(&buffer[..count]);
            }
        }
    }
    let [out, err] = outputs;
    Exchange::Done(out, err)
}

/// 旧 `subprocess.run(args, input=…, stdin=…, stdout=PIPE, stderr=PIPE, env=env, timeout=timeout)`
/// (`text=True` の復号は呼出元が行う。ここは生のバイト列を返す)。
///
/// 期限は起動の後から数え、本文の書込みを含む。期限までは孫が持つ pipe の終わりも待ち、期限の後は待たない。
/// `timeout` が None なら旧版の `timeout=None` と同じく期限なしで待つ(確かめの子の中の origin の git)。
/// 時間切れでは、直接の子がまだ動いていれば `SIGKILL` を送って回収する(孫は止めない)。
///
/// `interrupted` は、旧 Python の「信号を受けた印」を読む関数。poll・眠り・回収の待ちの前と、それらが信号で
/// 中断した後に呼ぶ。真を返すときは印を消す(1 回の信号で 1 回だけ真を返す)。真なら旧版の `KeyboardInterrupt`
/// の流れへ進み(最大 0.25 秒待って `SIGKILL`。回収しない)、その 0.25 秒の待ちの間も呼ぶ(2 回目の印で待ちを
/// 打ち切る)。
pub fn run(
    command: &ChildCommand<'_>,
    timeout: Option<Duration>,
    interrupted: &mut dyn FnMut() -> bool,
) -> Result<Completed, RunError> {
    let Spawned {
        mut child,
        stdin,
        stdout,
        stderr,
    } = popen(command, interrupted).map_err(|error| match error {
        PopenError::Spawn(error) => RunError::Spawn(error),
        // `with` に入る前の KeyboardInterrupt: 子は止めず、待たず、回収しない。
        PopenError::Interrupted => RunError::Interrupted,
    })?;
    let deadline = timeout.map(|timeout| Instant::now() + timeout);
    // 期限の残りの秒(期限なしは無限)。
    let left = |deadline: Option<Instant>| deadline.map_or(f64::INFINITY, seconds_until);
    let input = command.input.unwrap_or_default();
    // 旧 `_communicate`: 本文が空なら、書かずに閉じる。
    let mut stdin = stdin.filter(|_| !input.is_empty());
    let mut streams = [Some(stdout), Some(stderr)];
    let (out, err) = match exchange(&mut stdin, input, &mut streams, deadline, interrupted) {
        Exchange::Done(out, err) => (out, err),
        Exchange::Timeout(stdout, stderr) => {
            // run の except TimeoutExpired: kill と wait の後に、__exit__ が pipe を閉じる。
            let error = RunError::Timeout {
                stage: TimeoutStage::Reading,
                stdout,
                stderr,
            };
            let error = kill_and_reap(&mut child, interrupted, error);
            drop((streams, stdin));
            return Err(error);
        }
        Exchange::Interrupted => {
            // communicate の except KeyboardInterrupt と run の kill の後に、__exit__ が閉じる。
            let limit = left(deadline);
            let error = after_interrupt(&mut child, limit, false, true, interrupted);
            drop((streams, stdin));
            return Err(error);
        }
        Exchange::Os(error) => {
            // run の except: kill の後、__exit__ が pipe を閉じてから wait する。
            if let Err(kill_error) = child.send_signal(libc::SIGKILL) {
                return Err(RunError::Os(kill_error));
            }
            drop((streams, stdin));
            return Err(match wait_blocking(&mut child, interrupted) {
                Ok(WaitOutcome::Interrupted(limit)) => {
                    after_interrupt(&mut child, limit, false, false, interrupted)
                }
                Ok(_) => RunError::Os(error),
                Err(wait_error) => RunError::Os(wait_error),
            });
        }
    };
    let remaining_seconds = left(deadline);
    // 期限なしは旧 `Popen.wait()`(`os.waitpid` で待つ)。期限ありは `_wait(timeout)` の眠りと確かめの繰り返し。
    let waited = if deadline.is_some() {
        wait_with_timeout(&mut child, remaining_seconds, interrupted)
    } else {
        wait_blocking(&mut child, interrupted)
    };
    match waited {
        Ok(WaitOutcome::Done(returncode)) => Ok(Completed {
            returncode,
            stdout: out,
            stderr: err,
        }),
        Ok(WaitOutcome::Timeout) => {
            let error = RunError::Timeout {
                stage: TimeoutStage::Waiting { remaining_seconds },
                stdout: out,
                stderr: err,
            };
            Err(kill_and_reap(&mut child, interrupted, error))
        }
        Ok(WaitOutcome::Interrupted(limit)) => {
            Err(after_interrupt(&mut child, limit, true, true, interrupted))
        }
        Err(error) => Err(kill_and_reap(&mut child, interrupted, RunError::Os(error))),
    }
}

// ---------------------------------------------------------------- 本文の読み込み(旧版の read_body の OS の呼び出し)

/// 本文の `os.fstat` のうち、旧版が見る値。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct BodyStat {
    /// `stat.S_ISREG(st_mode)`。
    pub regular: bool,
    pub size: i128,
    pub mtime_ns: i128,
    pub ctime_ns: i128,
}

fn body_name(name: &[u8]) -> &std::ffi::OsStr {
    use std::os::unix::ffi::OsStrExt;
    std::ffi::OsStr::from_bytes(name)
}

/// 途中のフォルダの flags(`O_RDONLY|O_DIRECTORY|O_NOFOLLOW`。`O_CLOEXEC` は `os.open` が足す)。
fn body_directory_flags() -> rustix::fs::OFlags {
    use rustix::fs::OFlags;
    OFlags::RDONLY | OFlags::DIRECTORY | OFlags::NOFOLLOW | OFlags::CLOEXEC
}

/// `os.open(directory, O_RDONLY|O_DIRECTORY|O_NOFOLLOW)`。`openat` を 1 回だけ呼ぶ(EINTR もそのまま返す)。
pub fn open_body_root(directory: &[u8]) -> Result<OwnedFd, Errno> {
    rustix::fs::open(
        body_name(directory),
        body_directory_flags(),
        rustix::fs::Mode::empty(),
    )
}

/// `os.open(part, O_RDONLY|O_DIRECTORY|O_NOFOLLOW, dir_fd=parent)`。
pub fn open_body_directory(parent: &OwnedFd, name: &[u8]) -> Result<OwnedFd, Errno> {
    rustix::fs::openat(
        parent,
        body_name(name),
        body_directory_flags(),
        rustix::fs::Mode::empty(),
    )
}

/// `os.open(leaf, O_RDONLY|O_NONBLOCK|O_NOFOLLOW, dir_fd=parent)`。
pub fn open_body_file(parent: &OwnedFd, name: &[u8]) -> Result<OwnedFd, Errno> {
    use rustix::fs::OFlags;
    rustix::fs::openat(
        parent,
        body_name(name),
        OFlags::RDONLY | OFlags::NONBLOCK | OFlags::NOFOLLOW | OFlags::CLOEXEC,
        rustix::fs::Mode::empty(),
    )
}

/// 本文の `os.fstat`。
pub fn fstat_body(file: &OwnedFd) -> Result<BodyStat, Errno> {
    let stat = rustix::fs::fstat(file)?;
    let nanoseconds = |seconds: i128, rest: i128| seconds * 1_000_000_000 + rest;
    Ok(BodyStat {
        regular: rustix::fs::FileType::from_raw_mode(stat.st_mode)
            == rustix::fs::FileType::RegularFile,
        size: stat.st_size as i128,
        mtime_ns: nanoseconds(stat.st_mtime as i128, stat.st_mtime_nsec as i128),
        ctime_ns: nanoseconds(stat.st_ctime as i128, stat.st_ctime_nsec as i128),
    })
}

/// 本文の `os.read`(`read` を 1 回だけ呼ぶ。EINTR もそのまま返す)。
pub fn read_body(file: &OwnedFd, buffer: &mut [u8]) -> Result<usize, Errno> {
    rustix::io::read(file, buffer)
}

/// 開いている本文のファイルの末尾へ改行を 1 つ足す(検査入口の故障の規則 `read:change:N` だけが使う。
/// 旧版の側は `native/ci/r4n_fault_shim.c` の `append_newline`)。
pub fn append_newline_to_body(file: &OwnedFd) -> std::io::Result<()> {
    use std::io::Write;
    #[cfg(target_os = "macos")]
    let path = {
        use std::os::unix::ffi::OsStringExt;
        let path = rustix::fs::getpath(file).map_err(std::io::Error::from)?;
        std::path::PathBuf::from(std::ffi::OsString::from_vec(path.into_bytes()))
    };
    #[cfg(not(target_os = "macos"))]
    let path = std::fs::read_link(format!("/proc/self/fd/{}", file.as_raw_fd()))?;
    std::fs::OpenOptions::new()
        .append(true)
        .open(path)?
        .write_all(b"\n")
}

/// 自分を SIGSTOP で止める(検査入口の故障の規則 `read:pause:N` だけが使う。旧版の側は `raise(SIGSTOP)`)。
pub fn stop_self() {
    // SAFETY: 自分へ信号を送るだけで、メモリに触れない。
    unsafe {
        libc::raise(libc::SIGSTOP);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn is_dir_follows_links_and_treats_every_failure_as_false() {
        let base = std::env::temp_dir().join(format!("r4n-isdir-{}", std::process::id()));
        std::fs::create_dir_all(base.join("d")).unwrap();
        std::fs::write(base.join("f"), b"").unwrap();
        std::os::unix::fs::symlink(base.join("d"), base.join("link")).unwrap();
        std::os::unix::fs::symlink(base.join("none"), base.join("dangling")).unwrap();
        let path = |name: &str| {
            use std::os::unix::ffi::OsStrExt;
            base.join(name).as_os_str().as_bytes().to_vec()
        };
        assert!(is_dir(&path("d")));
        assert!(is_dir(&path("link")));
        assert!(!is_dir(&path("f")));
        assert!(!is_dir(&path("dangling")));
        assert!(!is_dir(&path("none")));
        assert!(!is_dir(b""));
        assert!(!is_dir(b"a\0b"));
        std::fs::remove_dir_all(&base).unwrap();
    }

    // ------------------------------------------------------------ 子の起動と待ち(旧 subprocess との照合)

    use std::os::unix::fs::PermissionsExt;
    use std::path::{Path, PathBuf};
    use std::process::Command;

    struct Tree(PathBuf);
    impl Tree {
        fn new(name: &str) -> Self {
            let path =
                std::env::temp_dir().join(format!("r4n-process-{}-{name}", std::process::id()));
            let _ = std::fs::remove_dir_all(&path);
            std::fs::create_dir(&path).unwrap();
            Self(path.canonicalize().unwrap())
        }
        fn file(&self, name: &str, body: &[u8], mode: u32) -> PathBuf {
            let path = self.0.join(name);
            std::fs::create_dir_all(path.parent().unwrap()).unwrap();
            std::fs::write(&path, body).unwrap();
            std::fs::set_permissions(&path, std::fs::Permissions::from_mode(mode)).unwrap();
            path
        }
    }
    impl Drop for Tree {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    /// テストを動かしている PATH の python3(CI では比較用の本家 3.10.11)。
    fn python3() -> PathBuf {
        let path = std::env::var_os("PATH").unwrap_or_default();
        std::env::split_paths(&path)
            .map(|dir| dir.join("python3"))
            .find(|candidate| candidate.is_file())
            .expect("PATH に python3 が無い")
    }

    fn never() -> bool {
        false
    }

    /// `SigBlk`・`SigIgn`・`SigCgt` の行から、libc の内部用の信号(32〜34)の印を消す(R4G と同じ)。
    fn mask_internal_signals(text: &str) -> String {
        text.split_inclusive('\n')
            .map(|line| {
                let Some((name, value)) = line.trim_end().split_once(":\t") else {
                    return line.to_string();
                };
                if !name.starts_with("Sig") {
                    return line.to_string();
                }
                let bits = u64::from_str_radix(value, 16).unwrap() & !(0b111 << 31);
                format!("{name}:\t{bits:016x}\n")
            })
            .collect()
    }

    const CHILD: &str = "R4N_PROCESS_CHILD";
    const REPORT: &str = "R4N_PROCESS_REPORT";
    const PROBES: &str = "R4N_PROCESS_PROBES";

    /// 比較元と子のテストを同じ状態で起動する(R4G と同じ形)。引数は SIGPIPE・SIGINT・SIGCHLD の扱い、
    /// SIGUSR1 を止めるか、fd 7 を開いて渡すか。その後に exec するコマンドが続く。
    const LAUNCHER: &str = "import os, signal, sys\n\
signal.signal(signal.SIGPIPE, getattr(signal, sys.argv[1]))\n\
signal.signal(signal.SIGXFSZ, signal.SIG_DFL)\n\
signal.signal(signal.SIGINT, getattr(signal, sys.argv[2]))\n\
signal.signal(signal.SIGCHLD, getattr(signal, sys.argv[3]))\n\
if sys.argv[4] == '1':\n    signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGUSR1})\n\
if sys.argv[5] == '1':\n    fd = os.open('/dev/null', os.O_RDONLY)\n    os.dup2(fd, 7)\n    os.close(fd)\n\
os.execvp(sys.argv[6], sys.argv[6:])\n";

    /// 旧 Python の比較元。各調べ方(実行ファイル・argv・本文)を subprocess.run で動かし、終了値・標準出力・
    /// 標準エラーを書く。実行ファイルが空でなければ `executable=` で渡す(argv[0] と分ける)。
    const PYTHON_ORACLE: &str = "import json, subprocess, sys\n\
out = open(sys.argv[1], 'wb')\n\
env = json.loads(sys.argv[2])\n\
for probe in json.loads(sys.argv[3]):\n    executable, args, body = probe\n    data = None if body is None else bytes.fromhex(body)\n    kwargs = {'stdin': subprocess.DEVNULL} if data is None else {'input': data}\n    r = subprocess.run(args, executable=executable or None, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30, **kwargs)\n    out.write(b'%d\\0' % r.returncode + r.stdout + b'\\0' + r.stderr + b'\\0')\n";

    /// 調べ方 1 つ(実行ファイル〈空なら PATH で探す〉・argv・本文の 16 進〈None は /dev/null〉)。
    type Probe = (String, Vec<String>, Option<String>);
    /// 子の環境(並びのまま)。
    type ProbeEnv = Vec<(String, String)>;

    /// 調べ方の一覧(実行ファイル・argv・本文の 16 進)。
    fn probes(tree: &Tree) -> (Vec<Probe>, ProbeEnv) {
        // 起動された時の状態の記録係(比較器の偽の道具と同じ。信号の扱い・mask・fd を、Linux と Mac が同じ経路で書く)。
        let recorder = tree.0.join("r4n_state_probe");
        let built = Command::new("cc")
            .args(["-O1", "-Wall", "-Wextra", "-Werror", "-o"])
            .arg(&recorder)
            .arg(concat!(
                env!("CARGO_MANIFEST_DIR"),
                "/../../ci/r4n_state_probe.c"
            ))
            .output()
            .expect("cc が無い(記録係を作れない)");
        assert!(built.status.success(), "{built:?}");
        // PATH の探し方: 先の候補は実行権の無いファイル(EACCES は覚えて次へ)と、フォルダ。
        tree.file("first/tool", b"#!/bin/sh\necho first\n", 0o644);
        std::fs::create_dir_all(tree.0.join("second/tool")).unwrap();
        tree.file("third/tool", b"#!/bin/sh\necho third \"$0\"\n", 0o755);
        let path = format!(
            "{}:{}:{}:/usr/bin:/bin",
            tree.0.join("first").display(),
            tree.0.join("second").display(),
            tree.0.join("third").display()
        );
        let env = vec![
            ("PATH".to_owned(), path),
            ("B".to_owned(), "2".to_owned()),
            ("A".to_owned(), "1".to_owned()),
            ("LC_ALL".to_owned(), "C".to_owned()),
        ];
        let words = |items: &[&str]| {
            items
                .iter()
                .map(|item| (*item).to_owned())
                .collect::<Vec<_>>()
        };
        let big: Vec<u8> = (0..(PIPE_BUF * 3 + 7))
            .map(|index| (index * 7 % 251) as u8)
            .collect();
        let hex = |data: &[u8]| {
            data.iter()
                .map(|byte| format!("{byte:02x}"))
                .collect::<String>()
        };
        let mut probes = vec![
            (
                String::new(),
                vec![recorder.display().to_string(), "-".to_owned()],
                None,
            ),
            (String::new(), words(&["ls", "/dev/fd"]), None),
            (String::new(), words(&["env"]), None),
            (
                String::new(),
                words(&["sh", "-c", "echo out; echo err >&2; exit 3"]),
                None,
            ),
            (String::new(), words(&["sh", "-c", "kill -TERM $$"]), None),
            (String::new(), words(&["tool"]), None),
            (
                "/bin/sh".to_owned(),
                words(&["renamed", "-c", "echo \"$0\""]),
                None,
            ),
            (String::new(), words(&["cat"]), Some(hex(b"body\n"))),
            (String::new(), words(&["cat"]), Some(String::new())),
            (String::new(), words(&["cat"]), Some(hex(&big))),
            (String::new(), words(&["head", "-c", "3"]), Some(hex(&big))),
            (
                String::new(),
                words(&["sh", "-c", "exec 0<&-; echo closed"]),
                Some(hex(&big)),
            ),
        ];
        if cfg!(target_os = "linux") {
            probes.push((
                String::new(),
                words(&["grep", "-E", "^(SigBlk|SigIgn|SigCgt)", "/proc/self/status"]),
                None,
            ));
            probes.push((String::new(), words(&["cat", "/proc/self/cmdline"]), None));
        }
        (probes, env)
    }

    /// 自分自身のテスト 1 件を、比較元と同じ起動の状態で動かす。
    fn launch_child(launcher: &[&str], action: &str, report: &Path, probes: &str) {
        let exe = std::env::current_exe().unwrap();
        let output = Command::new(python3())
            .args(["-I", "-c", LAUNCHER])
            .args(launcher)
            .arg(&exe)
            .args([
                "--exact",
                "publish_guard::tests::scenario_child",
                "--nocapture",
                "--test-threads=1",
            ])
            .env(CHILD, action)
            .env(REPORT, report)
            .env(PROBES, probes)
            .output()
            .unwrap();
        assert!(output.status.success(), "{action}: {output:?}");
    }

    #[test]
    fn scenario_child() {
        let Some(action) = std::env::var_os(CHILD) else {
            return;
        };
        let report = PathBuf::from(std::env::var_os(REPORT).unwrap());
        let action = action.to_str().unwrap().to_owned();
        if action.starts_with("sigint") {
            sigint_scenario(&action, &report);
            return;
        }
        if let Some(path) = action.strip_prefix("close-") {
            TEST_CLOSE_PATH.store(path.parse().unwrap(), std::sync::atomic::Ordering::SeqCst);
        }
        // 旧 Python は起動時に SIGPIPE と SIGXFSZ を無視する。
        crate::check_links::ignore_sigpipe_and_sigxfsz();
        let (probes, env): (Vec<Probe>, ProbeEnv) =
            serde_json::from_str(&std::env::var(PROBES).unwrap()).unwrap();
        let mut environ = PythonEnviron::default();
        for (key, value) in &env {
            environ.insert(key.as_bytes(), value.as_bytes());
        }
        let mut text = Vec::new();
        for (executable, args, body) in &probes {
            let args: Vec<Vec<u8>> = args.iter().map(|word| word.as_bytes().to_vec()).collect();
            let body = body.as_ref().map(|hex| {
                (0..hex.len())
                    .step_by(2)
                    .map(|at| u8::from_str_radix(&hex[at..at + 2], 16).unwrap())
                    .collect::<Vec<u8>>()
            });
            let result = run(
                &ChildCommand {
                    args: &args,
                    env: &environ,
                    executable: (!executable.is_empty()).then_some(executable.as_bytes()),
                    input: body.as_deref(),
                },
                Some(Duration::from_secs(30)),
                &mut never,
            )
            .unwrap();
            text.extend_from_slice(format!("{}\0", result.returncode).as_bytes());
            text.extend_from_slice(&result.stdout);
            text.push(0);
            text.extend_from_slice(&result.stderr);
            text.push(0);
        }
        std::fs::write(&report, text).unwrap();
        let kind = TEST_LAST_CLOSE.load(std::sync::atomic::Ordering::SeqCst);
        std::fs::write(report.with_extension("close"), kind.to_string()).unwrap();
    }

    #[test]
    fn run_matches_subprocess_for_fds_signals_env_argv_and_input() {
        let tree = Tree::new("scenarios");
        let (probes, env) = probes(&tree);
        let probes_json = serde_json::to_string(&(&probes, &env)).unwrap();
        let ordered_env = format!(
            "{{{}}}",
            env.iter()
                .map(|(key, value)| format!(
                    "{}:{}",
                    serde_json::to_string(key).unwrap(),
                    serde_json::to_string(value).unwrap()
                ))
                .collect::<Vec<_>>()
                .join(",")
        );
        let only_probes = serde_json::to_string(&probes).unwrap();
        for (launcher, action) in [
            (["SIG_DFL", "SIG_DFL", "SIG_DFL", "0", "0"], "plain"),
            (["SIG_IGN", "SIG_IGN", "SIG_DFL", "1", "1"], "plain"),
            (["SIG_DFL", "SIG_IGN", "SIG_IGN", "1", "0"], "plain"),
            (["SIG_DFL", "SIG_DFL", "SIG_DFL", "0", "1"], "close-1"),
            (["SIG_DFL", "SIG_DFL", "SIG_DFL", "0", "1"], "close-2"),
        ] {
            let oracle = tree
                .0
                .join(format!("oracle-{}-{action}", launcher.join("-")));
            let ours = tree.0.join(format!("ours-{}-{action}", launcher.join("-")));
            let output = Command::new(python3())
                .args(["-I", "-c", LAUNCHER])
                .args(launcher)
                .arg(python3())
                .args(["-I", "-c", PYTHON_ORACLE])
                .arg(&oracle)
                .arg(&ordered_env)
                .arg(&only_probes)
                .output()
                .unwrap();
            assert!(output.status.success(), "{output:?}");
            launch_child(&launcher, action, &ours, &probes_json);
            let expected =
                mask_internal_signals(&String::from_utf8_lossy(&std::fs::read(&oracle).unwrap()));
            let actual =
                mask_internal_signals(&String::from_utf8_lossy(&std::fs::read(&ours).unwrap()));
            assert_eq!(actual, expected, "{launcher:?} {action}");
            // 切替えが効いて、意図した閉じ方を通った(Mac は close_range が無く、いつも列挙)。
            let kind = std::fs::read_to_string(ours.with_extension("close")).unwrap();
            let expected_kind = match action {
                "close-1" => "2",
                "close-2" => "3",
                _ if cfg!(target_os = "linux") => "1",
                _ => "2",
            };
            assert_eq!(kind, expected_kind, "{action}");
            // 調べ方が空振りしていない(fd 7 を渡しても子には無い・環境の順・PATH の探し方・argv[0]・本文)。
            // 記録係が、継いだ SIGINT の扱いと mask を書いた(Mac も同じ経路。空振りしていない)。
            let sigint = if launcher[1] == "SIG_IGN" {
                "ign"
            } else {
                "dfl"
            };
            assert!(
                actual.starts_with(&format!("0\0{{\"signals\":[\"dfl\",\"{sigint}\"")),
                "{actual}"
            );
            let blocked = format!("\"mask\":[{}]", libc::SIGUSR1);
            assert_eq!(actual.contains(&blocked), launcher[3] == "1", "{actual}");
            let actual = actual
                .split_once('\0')
                .unwrap()
                .1
                .split_once('\0')
                .unwrap()
                .1;
            let actual = actual.split_once('\0').unwrap().1;
            assert!(actual.starts_with("0\0"), "{actual}");
            assert!(!actual.contains("\n7\n"), "{actual}");
            assert!(actual.contains("B=2\nA=1\nLC_ALL=C\n"), "{actual}");
            assert!(
                actual.contains(&format!(
                    "0\0third {}\n",
                    tree.0.join("third/tool").display()
                )),
                "{actual}"
            );
            assert!(actual.contains("0\0renamed\n\0"), "{actual}");
            assert!(actual.contains("0\0body\n\0\0"), "{actual}");
            assert!(actual.contains("0\0closed\n\0"), "{actual}");
        }
    }

    /// 旧 Python の比較元(時間切れ・割込み)。子の pid と孫の pid を印のファイルで受け取り、戻った後の
    /// 結果の種類と、割込みでは最初の SIGINT から戻るまでの秒を書く。
    const TIMING_ORACLE: &str = "import json, os, signal, subprocess, sys, threading, time\n\
report, mode, script, mark = sys.argv[1:5]\n\
first = []\n\
spawned = []\n\
if mode == 'sigint-exec':\n    original = subprocess.Popen._execute_child\n    def patched(self, *args, **kwargs):\n        original(self, *args, **kwargs)\n        spawned.append(self.pid)\n        first.append(time.monotonic())\n        raise KeyboardInterrupt\n    subprocess.Popen._execute_child = patched\n\
def send(count):\n    signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT})\n    while not os.path.exists(mark):\n        time.sleep(0.005)\n    for index in range(count):\n        if index:\n            time.sleep(0.05)\n        first.append(time.monotonic())\n        os.kill(os.getpid(), signal.SIGINT)\n\
outcome = 'done'\n\
if mode in ('sigint', 'sigint2', 'sigint-none'):\n    threading.Thread(target=send, args=(2 if mode == 'sigint2' else 1,), daemon=True).start()\n\
started = time.monotonic()\n\
try:\n    subprocess.run(['sh', '-c', script], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=None if mode == 'sigint-none' else float(mode[8:]) if mode.startswith('timeout-') else 30)\n\
except subprocess.TimeoutExpired:\n    outcome = 'timeout'\n\
except KeyboardInterrupt:\n    outcome = 'interrupted'\n\
ended = time.monotonic()\n\
state = ''\n\
if spawned:\n    pid, status = os.waitpid(spawned[0], os.WNOHANG)\n    state = 'alive' if pid == 0 else 'ended'\n    os.kill(spawned[0], signal.SIGKILL)\n    os.waitpid(spawned[0], 0)\n\
open(report, 'w').write(json.dumps([outcome, ended - (first[0] if first else started), state]))\n";

    /// 子と孫の状態(子: 呼出しの前に回収済みか・回収されずに終わったか〈終了値〉・生きているか。孫: 生きているか)。
    /// 調べた後に、子と孫を片付ける。
    fn residue(child: i32, grandchild: Option<i32>) -> (String, bool) {
        let mut raw = 0;
        // 送った SIGKILL が届くまでの短い間を待つ(届かずに 2 秒たてば、生きている)。
        let until = Instant::now() + Duration::from_secs(2);
        let reaped = loop {
            // SAFETY: 自分の子(または既に回収された番号)を WNOHANG で確かめるだけ。
            let reaped = unsafe { libc::waitpid(child, &mut raw, libc::WNOHANG) };
            if reaped != 0 || Instant::now() >= until {
                break reaped;
            }
            std::thread::sleep(Duration::from_millis(5));
        };
        let state = if reaped < 0 {
            "reaped".to_owned()
        } else if reaped == 0 {
            // SAFETY: 試験が作った子を止めて回収する。
            unsafe {
                libc::kill(child, libc::SIGKILL);
                libc::waitpid(child, &mut raw, 0);
            }
            "alive".to_owned()
        } else {
            format!("zombie:{}", returncode_of(raw))
        };
        let alive = grandchild.is_some_and(|pid| {
            // SAFETY: 番号へ 0 を送って有無を見る。
            let alive = unsafe { libc::kill(pid, 0) } == 0;
            // SAFETY: 試験が作った孫を止める。
            unsafe { libc::kill(pid, libc::SIGKILL) };
            alive
        });
        (state, alive)
    }

    fn read_pids(mark: &Path) -> (i32, Option<i32>) {
        let text = std::fs::read_to_string(mark).unwrap();
        let mut parts = text
            .split_whitespace()
            .map(|part| part.parse::<i32>().unwrap());
        (parts.next().unwrap(), parts.next())
    }

    fn run_oracle(mode: &str, script: &str, mark: &Path, report: &Path) -> (String, f64, String) {
        let script_text = script.replace("$MARK", &mark.display().to_string());
        let output = Command::new(python3())
            .args(["-I", "-c", TIMING_ORACLE])
            .arg(report)
            .arg(mode)
            .arg(&script_text)
            .arg(mark)
            .output()
            .unwrap();
        assert!(output.status.success(), "{output:?}");
        // exec の直後の割込みでは、比較元が子を止めて回収した後なので、印が無いこともある。
        if mark.exists() {
            let (_, grandchild) = read_pids(mark);
            if let Some(pid) = grandchild {
                // SAFETY: 比較元の試験が作った孫を止める。
                unsafe { libc::kill(pid, libc::SIGKILL) };
            }
        }
        serde_json::from_str(&std::fs::read_to_string(report).unwrap()).unwrap()
    }

    const SLEEPER: &str = "echo $$ > \"$MARK.tmp\"; mv \"$MARK.tmp\" \"$MARK\"; exec sleep 30";
    /// 割込みの照合(communicate の待ちの間)の子。印を書く前に少し眠る。比較元の Python が `Popen.__init__` を抜けて
    /// `communicate` の待ちに入ってから SIGINT を受けるようにするため(exec が済むまでと直後の SIGINT は、`with` に
    /// 入る前の KeyboardInterrupt で、子を止めずに戻る別の経路。その経路は sigint-exec の照合で別に比べる)。
    const LATE_SLEEPER: &str =
        "sleep 0.2; echo $$ > \"$MARK.tmp\"; mv \"$MARK.tmp\" \"$MARK\"; exec sleep 30";

    /// 子のプロセスで、SIGINT の印(R4U の 1 つ)を置き、別のスレッドから本当の SIGINT を送る。
    fn sigint_scenario(action: &str, report: &Path) {
        assert!(crate::check_links::install_sigint());
        let mark = report.with_extension("mark");
        if action == "sigint-exec" {
            // 起動の前に印を立てる: exec が済んだ直後に印を見て、子を止めず・待たず・回収せずに戻る。
            // SAFETY: 自分のスレッドへ SIGINT を送る(処理は印を立てるだけ)。
            unsafe { libc::raise(libc::SIGINT) };
            let script = SLEEPER.replace("$MARK", &mark.display().to_string());
            let args = vec![b"sh".to_vec(), b"-c".to_vec(), script.into_bytes()];
            let mut env = PythonEnviron::default();
            env.insert(b"PATH", b"/usr/bin:/bin");
            let started = Instant::now();
            let result = run(
                &ChildCommand {
                    args: &args,
                    env: &env,
                    executable: None,
                    input: None,
                },
                Some(Duration::from_secs(30)),
                &mut crate::check_links::take_interrupt,
            );
            let waited = started.elapsed().as_secs_f64();
            let outcome = match result {
                Err(RunError::Interrupted) => "interrupted",
                _ => "other",
            };
            let until = Instant::now() + Duration::from_secs(5);
            while !mark.exists() && Instant::now() < until {
                std::thread::sleep(Duration::from_millis(5));
            }
            let (child, _) = read_pids(&mark);
            let (state, _) = residue(child, None);
            std::fs::write(
                report,
                serde_json::to_string(&(outcome, waited, state)).unwrap(),
            )
            .unwrap();
            return;
        }
        let script = LATE_SLEEPER.replace("$MARK", &mark.display().to_string());
        let count = if action == "sigint2" { 2 } else { 1 };
        let first = std::sync::Arc::new(std::sync::Mutex::new(None::<Instant>));
        // 検査の枠(libtest)の別のスレッドに届かないよう、子を待つこのスレッドへ直接送る(本物の入口は
        // スレッドが 1 つなので、プロセスへ送った SIGINT は待っているスレッドに届く)。
        // SAFETY: 呼んだスレッドの識別子を返すだけ。
        let waiter = unsafe { libc::pthread_self() } as usize;
        let sender = {
            let first = std::sync::Arc::clone(&first);
            let mark = mark.clone();
            std::thread::spawn(move || {
                // SAFETY: このスレッドだけ SIGINT を止め、本処理のスレッドへ届ける。
                unsafe {
                    let mut set: libc::sigset_t = std::mem::zeroed();
                    libc::sigemptyset(&mut set);
                    libc::sigaddset(&mut set, libc::SIGINT);
                    libc::pthread_sigmask(libc::SIG_BLOCK, &set, std::ptr::null_mut());
                }
                while !mark.exists() {
                    std::thread::sleep(Duration::from_millis(5));
                }
                for index in 0..count {
                    if index > 0 {
                        std::thread::sleep(Duration::from_millis(50));
                    }
                    first.lock().unwrap().get_or_insert_with(Instant::now);
                    // SAFETY: 生きている待ちのスレッドへ SIGINT を送る(待ちのスレッドは join まで終わらない)。
                    unsafe { libc::pthread_kill(waiter as libc::pthread_t, libc::SIGINT) };
                }
            })
        };
        let args = vec![b"sh".to_vec(), b"-c".to_vec(), script.into_bytes()];
        let mut env = PythonEnviron::default();
        env.insert(b"PATH", b"/usr/bin:/bin");
        let result = run(
            &ChildCommand {
                args: &args,
                env: &env,
                executable: None,
                input: None,
            },
            // sigint-none は期限なし(旧 `subprocess.run(…)` の `timeout=None`。待ちは期限なしの poll と waitpid)。
            (action != "sigint-none").then_some(Duration::from_secs(30)),
            &mut crate::check_links::take_interrupt,
        );
        let ended = Instant::now();
        sender.join().unwrap();
        let outcome = match result {
            Err(RunError::Interrupted) => "interrupted",
            Err(RunError::Timeout { .. }) => "timeout",
            Ok(_) => "done",
            Err(_) => "error",
        };
        let waited = ended
            .duration_since(first.lock().unwrap().unwrap())
            .as_secs_f64();
        let (child, _) = read_pids(&mark);
        let (state, _) = residue(child, None);
        std::fs::write(
            report,
            serde_json::to_string(&(outcome, waited, state)).unwrap(),
        )
        .unwrap();
    }

    #[test]
    fn timeouts_match_subprocess() {
        // 子の形: 孫が出力を持ったまま子が終わる・子が眠る・子が出力を閉じてから眠る。
        let shapes = [
            (
                "holder",
                "sleep 30 & echo $$ $! > \"$MARK.tmp\"; mv \"$MARK.tmp\" \"$MARK\"",
            ),
            ("sleeper", SLEEPER),
            (
                "closed",
                "exec >/dev/null 2>&1; echo $$ > \"$MARK.tmp\"; mv \"$MARK.tmp\" \"$MARK\"; exec sleep 30",
            ),
        ];
        // 子が番号を書く前に上限が切れた回だけ、比較元と Rust の両方を、延ばした上限で流し直す(3 回まで。#618)。
        for (shape, script) in shapes {
            let mut reasons = Vec::new();
            for limit in [0.5, 2.5, 10.0] {
                match timeout_attempt(shape, script, limit) {
                    Ok(()) => break,
                    Err(reason) => {
                        remeasured(&reason);
                        reasons.push(reason);
                    }
                }
            }
            assert!(reasons.len() < 3, "{reasons:?}");
        }
    }

    /// 流し直したことを、合格のときも見えるように、標準エラーへ直に書く(`eprintln!` は、合格したテストの分が出ない)。
    fn remeasured(reason: &str) {
        use std::io::Write as _;
        let _ = std::io::stderr().write_all(format!("流し直す: {reason}\n").as_bytes());
    }

    /// 時間切れの 1 回の照合。結果の種類・時間・子の状態の違いは、その場で落ちる。子が番号を書けなかった回だけ Err(理由)。
    fn timeout_attempt(shape: &str, script: &str, limit: f64) -> Result<(), String> {
        let tree = Tree::new(&format!("timeout-{shape}-{limit}"));
        let oracle_mark = tree.0.join("oracle.mark");
        let (oracle, oracle_elapsed, _) = run_oracle(
            &format!("timeout-{limit}"),
            script,
            &oracle_mark,
            &tree.0.join("oracle.json"),
        );
        let mark = tree.0.join("ours.mark");
        let args = vec![
            b"sh".to_vec(),
            b"-c".to_vec(),
            script
                .replace("$MARK", &mark.display().to_string())
                .into_bytes(),
        ];
        let mut env = PythonEnviron::default();
        env.insert(b"PATH", b"/usr/bin:/bin");
        let started = Instant::now();
        let result = run(
            &ChildCommand {
                args: &args,
                env: &env,
                executable: None,
                input: None,
            },
            Some(Duration::from_secs_f64(limit)),
            &mut never,
        );
        let elapsed = started.elapsed().as_secs_f64();
        let stage = match result {
            Err(RunError::Timeout { stage, .. }) => stage,
            other => panic!("{shape}: {other:?}"),
        };
        assert_eq!(oracle, "timeout", "{shape}");
        let waiting = matches!(stage, TimeoutStage::Waiting { .. });
        assert!(!waiting || shape == "closed", "{shape}");
        let window = limit - 0.05..limit + 9.5;
        assert!(window.contains(&elapsed), "{elapsed}");
        assert!(window.contains(&oracle_elapsed), "{oracle_elapsed}");
        if !mark.exists() || !oracle_mark.exists() {
            return Err(format!(
                "{shape}: 上限 {limit} 秒の中で、子が番号を書けなかった(比較元 {}・Rust {})",
                oracle_mark.exists(),
                mark.exists()
            ));
        }
        // 出力を閉じた子は、読み終えた後の待ちで時間切れになる(番号を書くのは、出力を閉じた後)。
        assert_eq!(waiting, shape == "closed", "{shape}");
        let (child, grandchild) = read_pids(&mark);
        let (state, alive) = residue(child, grandchild);
        // 子は SIGKILL を受けて回収済み(か、先に終わって回収済み)。孫は残る。
        assert_eq!(state, "reaped", "{shape}");
        assert_eq!(alive, grandchild.is_some(), "{shape}");
        Ok(())
    }

    /// 1 回の照合(比較元と Rust)。時間の区分が負荷で崩れたときだけ Err(理由) を返す(結果の種類と子の状態は必ず比べる)。
    fn interrupt_attempt(mode: &str, attempt: usize) -> Result<(), String> {
        let tree = Tree::new(&format!("interrupt-{mode}-{attempt}"));
        let script = if mode == "sigint-exec" {
            SLEEPER
        } else {
            LATE_SLEEPER
        };
        let (oracle, oracle_waited, oracle_state) = run_oracle(
            mode,
            script,
            &tree.0.join("oracle.mark"),
            &tree.0.join("oracle.json"),
        );
        let report = tree.0.join("ours.json");
        launch_child(
            &["SIG_DFL", "SIG_DFL", "SIG_DFL", "0", "0"],
            mode,
            &report,
            "",
        );
        let (outcome, waited, state): (String, f64, String) =
            serde_json::from_str(&std::fs::read_to_string(&report).unwrap()).unwrap();
        assert_eq!(outcome, oracle, "{mode}");
        assert_eq!(outcome, "interrupted", "{mode}");
        let ok = if mode == "sigint-exec" {
            // exec が済んだ直後の SIGINT: `with` に入る前なので、子は止めず(生きて残る)、待たない。
            assert_eq!(state, "alive", "{mode}");
            assert_eq!(oracle_state, "alive", "{mode}");
            waited < 0.24 && oracle_waited < 0.24
        } else {
            // 子は SIGKILL を受け、回収されずに残る(旧 run の except は kill だけ。__exit__ も待たない)。
            assert_eq!(state, "zombie:-9", "{mode}");
            if mode == "sigint" || mode == "sigint-none" {
                // 1 回の SIGINT: 0.25 秒待ってから SIGKILL を送る(待ちすぎない。上限は 1 秒)。期限なしでも同じ。
                (0.24..1.0).contains(&waited) && (0.24..1.0).contains(&oracle_waited)
            } else {
                // 0.25 秒の間の 2 回目の SIGINT(0.05 秒後): 待ちを打ち切って、すぐに SIGKILL を送る。
                waited < 0.24 && oracle_waited < 0.24
            }
        };
        if ok {
            Ok(())
        } else {
            Err(format!(
                "{mode}: Rust {waited:.3} 秒・比較元 {oracle_waited:.3} 秒"
            ))
        }
    }

    #[test]
    fn run_without_a_timeout_waits_for_the_outputs_and_the_child() {
        // 期限なし(確かめの子の中の origin の git): 孫が出力を持つ間も待ち、子の終わりを waitpid で待つ。
        let args = vec![
            b"sh".to_vec(),
            b"-c".to_vec(),
            b"(sleep 0.3; printf late) & printf early; exit 3".to_vec(),
        ];
        let mut env = PythonEnviron::default();
        env.insert(b"PATH", b"/usr/bin:/bin");
        let started = Instant::now();
        let done = run(
            &ChildCommand {
                args: &args,
                env: &env,
                executable: None,
                input: None,
            },
            None,
            &mut || false,
        )
        .unwrap();
        assert!(started.elapsed() >= Duration::from_millis(250));
        assert_eq!(done.returncode, 3);
        assert_eq!(done.stdout, b"earlylate");
        assert_eq!(done.stderr, b"");
    }

    #[test]
    fn interrupts_match_subprocess() {
        // 時間の区分は、機械が混むと送る側のスレッドの眠りが延びて崩れうる(2 回目が 0.25 秒の後になるなど)。
        // そのときだけ、3 回まで流し直す(結果の種類と子の状態は毎回比べる)。
        for mode in ["sigint", "sigint2", "sigint-exec", "sigint-none"] {
            let mut reasons = Vec::new();
            for attempt in 0..3 {
                match interrupt_attempt(mode, attempt) {
                    Ok(()) => break,
                    Err(reason) => {
                        remeasured(&reason);
                        reasons.push(reason);
                    }
                }
            }
            assert!(reasons.len() < 3, "{reasons:?}");
        }
    }

    /// 単体検査ごとの一時フォルダ(成功でも失敗でも消す)。
    struct BodyFolder(std::path::PathBuf);

    impl BodyFolder {
        fn new(name: &str) -> Self {
            let path = std::env::temp_dir().join(format!("r4n-body-{name}-{}", std::process::id()));
            std::fs::create_dir(&path).unwrap();
            Self(path)
        }

        fn bytes(&self) -> &[u8] {
            use std::os::unix::ffi::OsStrExt;
            self.0.as_os_str().as_bytes()
        }
    }

    impl Drop for BodyFolder {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn body_opens_do_not_follow_links_and_do_not_wait_for_a_fifo() {
        let folder = BodyFolder::new("open");
        std::fs::create_dir(folder.0.join("d")).unwrap();
        std::fs::write(folder.0.join("d/file"), b"x").unwrap();
        std::os::unix::fs::symlink("d", folder.0.join("link")).unwrap();
        std::os::unix::fs::symlink("file", folder.0.join("d/leaf-link")).unwrap();
        let root = open_body_root(folder.bytes()).unwrap();
        assert!(open_body_directory(&root, b"link").is_err());
        assert_eq!(
            open_body_directory(&root, b"missing").unwrap_err(),
            Errno::NOENT
        );
        let directory = open_body_directory(&root, b"d").unwrap();
        assert_eq!(
            open_body_file(&directory, b"leaf-link").unwrap_err(),
            Errno::LOOP
        );
        assert!(fstat_body(&open_body_file(&directory, b"file").unwrap()).is_ok_and(|s| s.regular));
        let fifo = std::ffi::CString::new([folder.bytes(), b"/d/fifo"].concat()).unwrap();
        // SAFETY: NUL で終わるパスを渡すだけ。
        assert_eq!(unsafe { libc::mkfifo(fifo.as_ptr(), 0o600) }, 0);
        let opened = open_body_file(&directory, b"fifo").unwrap();
        assert!(!fstat_body(&opened).unwrap().regular);
        assert!(
            !fstat_body(&open_body_file(&root, b"d").unwrap())
                .unwrap()
                .regular
        );
    }

    #[test]
    fn body_reads_and_the_test_append_change_the_observed_size() {
        let folder = BodyFolder::new("read");
        std::fs::write(folder.0.join("file"), b"abc").unwrap();
        let root = open_body_root(folder.bytes()).unwrap();
        let file = open_body_file(&root, b"file").unwrap();
        let before = fstat_body(&file).unwrap();
        assert_eq!(before.size, 3);
        let mut buffer = [0_u8; 8];
        assert_eq!(read_body(&file, &mut buffer), Ok(3));
        assert_eq!(&buffer[..3], b"abc");
        append_newline_to_body(&file).unwrap();
        assert_eq!(read_body(&file, &mut buffer), Ok(1));
        assert_eq!(read_body(&file, &mut buffer), Ok(0));
        assert_eq!(fstat_body(&file).unwrap().size, 4);
    }
}
