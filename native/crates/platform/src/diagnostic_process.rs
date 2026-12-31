//! R4D-2b(#541)専用。診断の子の起動・信号・待ちと、一時フォルダの確かめの OS の操作。
//!
//! 旧版 `diagnostic-runtime.py` の `Runtime` と `diagnostic-output.py` が、本家 CPython 3.10 を通して行う OS の呼出しと、
//! 同じ状態・同じ errno にする。
//!
//! - 起動([`spawn`])は旧 `subprocess.Popen(…, close_fds=True)` と同じ状態で `execve` する。手順は R4G の
//!   `r4g/process.rs`(`fork_exec`・`child_main`)から写し、作業場所の移動と、標準出力・標準エラーの受け継ぎを足した。
//!   `/` の無い実行ファイル名の探索は移さない(呼出元は絶対パスだけを渡す)ので、`EINVAL` にする。
//! - 子([`Child`])は、落としても、止めも待ちもしない(旧 `Popen` と同じ。監督は呼出元の `Runtime` が行う)。
//! - 信号の処理の中で行うのは、停止の印を立てることか `_exit` だけである。
//!
//! 診断の `unsafe` は、このファイルだけに置く。

use rustix::fd::{AsRawFd, BorrowedFd, OwnedFd, RawFd};
use rustix::fs::{self as rfs, AtFlags, Mode, OFlags};
use rustix::io::Errno;
use std::ffi::CString;
use std::os::raw::{c_char, c_int};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicPtr, Ordering};
use std::time::{Duration, Instant};

/// よく使う errno の番号(この OS の値)。
pub const EAGAIN: i32 = Errno::AGAIN.raw_os_error();
pub const EINTR: i32 = Errno::INTR.raw_os_error();
pub const EPIPE: i32 = Errno::PIPE.raw_os_error();
pub const EEXIST: i32 = Errno::EXIST.raw_os_error();
pub const EINVAL: i32 = Errno::INVAL.raw_os_error();
pub const EIO: i32 = Errno::IO.raw_os_error();
pub const ELOOP: i32 = Errno::LOOP.raw_os_error();

/// 旧 `tempfile.TMP_MAX`(名前を作り直す回数の上限)。
pub const TMP_MAX: u32 = libc::TMP_MAX;

/// 信号の数(Linux は `_NSIG`、Mac は `NSIG`)。
#[cfg(target_os = "linux")]
const SIGNAL_LIMIT: c_int = 65;
#[cfg(not(target_os = "linux"))]
const SIGNAL_LIMIT: c_int = 32;

/// 停止の印を立てる 3 つの信号。
const STOP_SIGNALS: [c_int; 3] = [libc::SIGTERM, libc::SIGINT, libc::SIGHUP];

/// 直前の失敗の errno。確保をしないので、fork の後の子でも使える。
fn last_errno() -> i32 {
    std::io::Error::last_os_error()
        .raw_os_error()
        .unwrap_or(libc::EIO)
}

fn number(error: Errno) -> i32 {
    error.raw_os_error()
}

// ---------------------------------------------------------------- 起動

/// 起動の失敗。子はどれも残らない。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SpawnError {
    /// 旧版の `OSError`(パイプ・fork・作業場所・exec の失敗)。
    Os(i32),
    /// 引数・環境・作業場所に NUL がある(旧版の `ValueError`)。
    Nul,
    /// 環境の名前に `=` がある(旧版の `ValueError`)。
    EnvironmentName,
}

/// 子の環境。
#[derive(Clone, Copy, Debug)]
pub enum Environment<'a> {
    /// `env=<辞書>`。名前と値の並び。
    Exact(&'a [(Vec<u8>, Vec<u8>)]),
    /// `env=None`。起動した側の環境のバイト列をそのまま渡す(同じ名前の重複と `=` の無い項目も残る)。
    Inherit,
}

/// 子の標準の fd の渡し方。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Stdio {
    Pipe,
    Inherit,
}

/// 起動する内容。
#[derive(Clone, Copy, Debug)]
pub struct Command<'a> {
    /// 先頭が実行ファイルのパス(`/` を含むこと)で、子の `argv[0]` にもなる。
    pub args: &'a [Vec<u8>],
    pub env: Environment<'a>,
    /// `None` なら起動した側の作業場所。
    pub cwd: Option<&'a [u8]>,
    /// 標準入力・標準出力・標準エラー。
    pub stdio: [Stdio; 3],
}

/// 子で 3 以上の fd に `FD_CLOEXEC` を付ける方法(旧 Python の `close_fds=True` と同じ結果)。
enum CloseInherited {
    /// `close_range`。失敗したら、上限までの総当たりへ切り替える。
    Range { limit: RawFd },
    /// 親で列挙した番号。
    Listed(Vec<RawFd>),
    /// 列挙にも失敗したときの、上限までの総当たり。
    UpTo(RawFd),
}

/// `close_range(CLOSE_RANGE_CLOEXEC)` が使えるか(Linux 5.11 以上)。親で 1 回だけ確かめる。
#[cfg(target_os = "linux")]
fn close_range_works() -> bool {
    static WORKS: std::sync::OnceLock<bool> = std::sync::OnceLock::new();
    *WORKS.get_or_init(|| {
        // SAFETY: 開いていない最大の番号だけを範囲にするので、何も変わらない。引数の型は c_uint にそろえた。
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
fn close_range_works() -> bool {
    false
}

/// 開いている fd の番号を親で列挙する(Linux は `/proc/self/fd`、Mac は `/dev/fd`)。
fn open_descriptors() -> std::io::Result<Vec<RawFd>> {
    let directory = if cfg!(target_os = "linux") {
        "/proc/self/fd"
    } else {
        "/dev/fd"
    };
    let mut list = Vec::new();
    for entry in std::fs::read_dir(directory)? {
        if let Some(fd) = entry?.file_name().to_str().and_then(|s| s.parse().ok()) {
            list.push(fd);
        }
    }
    Ok(list)
}

/// 旧 Python の `safe_get_max_fd`。
fn max_descriptor() -> RawFd {
    // SAFETY: 設定値を読むだけである。
    let limit = unsafe { libc::sysconf(libc::_SC_OPEN_MAX) };
    if limit < 0 {
        256
    } else {
        RawFd::try_from(limit).unwrap_or(RawFd::MAX)
    }
}

fn close_plan() -> CloseInherited {
    if close_range_works() {
        return CloseInherited::Range {
            limit: max_descriptor(),
        };
    }
    open_descriptors().map_or_else(
        |_| CloseInherited::UpTo(max_descriptor()),
        CloseInherited::Listed,
    )
}

struct ChildArgs<'a> {
    argv: *const *const c_char,
    envp: *const *const c_char,
    cwd: Option<*const c_char>,
    /// 0〜2 へ複製する fd(どれも 3 以上)。
    targets: [Option<RawFd>; 3],
    close: &'a CloseInherited,
}

/// 子の中で、errno を報告のパイプへ書いて終わる。
///
/// # Safety
///
/// fork の後の子の中でだけ呼ぶ。
unsafe fn child_fail(report: RawFd, errno: c_int) -> ! {
    let record = errno.to_le_bytes();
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
        } else if count < 0 && last_errno() == libc::EINTR {
            continue;
        } else {
            break;
        }
    }
    // SAFETY: 子を終える。atexit の処理もバッファの書き出しもしない(旧 Python の子と同じ 255)。
    unsafe { libc::_exit(255) }
}

/// `sigaction` を 1 つ設定する。確保をしない。
///
/// # Safety
///
/// `handler` は `SIG_DFL`・`SIG_IGN` か、信号の処理の中で安全な操作だけを行う関数である。
unsafe fn set_signal(signal: c_int, handler: libc::sighandler_t) -> c_int {
    // SAFETY: zeroed の sigaction(空の mask・旗なし。SA_RESTART は付けない)へ処理だけを入れる。
    unsafe {
        let mut action: libc::sigaction = std::mem::zeroed();
        action.sa_sigaction = handler;
        libc::sigemptyset(&mut action.sa_mask);
        libc::sigaction(signal, &action, std::ptr::null_mut())
    }
}

/// 今の処理を読む。内部用の信号などで読めなければ `None`。確保をしない。
fn signal_handler(signal: c_int) -> Option<libc::sighandler_t> {
    // SAFETY: zeroed の sigaction は出力先として有効で、読むだけの呼出しである。
    unsafe {
        let mut old: libc::sigaction = std::mem::zeroed();
        (libc::sigaction(signal, std::ptr::null(), &mut old) == 0).then_some(old.sa_sigaction)
    }
}

/// fork の後の子。確保・panic・ロックを使わず、libc の呼出しだけで進む。順番は旧 Python の `child_exec` と同じ。
///
/// # Safety
///
/// fork の直後の子の中でだけ呼ぶ。`args` の指す値は、fork の前に親が作って生かしたもの。
unsafe fn child_main(args: &ChildArgs<'_>, mask: &libc::sigset_t, report: RawFd) -> ! {
    // SAFETY: どれも信号の中でも安全な関数で、渡す値は親が fork の前に作ったものである。
    unsafe {
        // 1. 標準入出力。元の fd は 3 以上なので、互いに上書きしない。dup2 は FD_CLOEXEC を外す。
        let mut index = 0;
        while index < 3 {
            if let Some(source) = args.targets[index]
                && libc::dup2(source, index as RawFd) < 0
            {
                child_fail(report, last_errno());
            }
            index += 1;
        }
        // 2. 作業場所。
        if let Some(cwd) = args.cwd
            && libc::chdir(cwd) != 0
        {
            child_fail(report, last_errno());
        }
        // 3. 信号の扱い。SIGPIPE と SIGXFSZ を既定に戻し、処理を置いた信号を既定に戻す(無視は無視のまま)。
        set_signal(libc::SIGPIPE, libc::SIG_DFL);
        set_signal(libc::SIGXFSZ, libc::SIG_DFL);
        for signal in 1..SIGNAL_LIMIT {
            if signal == libc::SIGKILL
                || signal == libc::SIGSTOP
                || libc::sigismember(mask, signal) == 1
            {
                // mask で止めたまま execve を越える信号の処理は、カーネルが既定へ戻す。
                continue;
            }
            match signal_handler(signal) {
                None | Some(libc::SIG_DFL | libc::SIG_IGN) => {}
                Some(_) => {
                    set_signal(signal, libc::SIG_DFL);
                }
            }
        }
        // 4. 起動した側の mask へ戻す。
        let result = libc::pthread_sigmask(libc::SIG_SETMASK, mask, std::ptr::null_mut());
        if result != 0 {
            child_fail(report, result);
        }
        // 5. 3 以上の fd は、exec で閉じる。閉じた番号の EBADF は無視する。
        let cloexec = |fd: RawFd| {
            libc::fcntl(fd, libc::F_SETFD, libc::FD_CLOEXEC);
        };
        match args.close {
            CloseInherited::Range { limit } => {
                #[cfg(target_os = "linux")]
                let done = libc::syscall(
                    libc::SYS_close_range,
                    3 as libc::c_uint,
                    libc::c_uint::MAX,
                    libc::CLOSE_RANGE_CLOEXEC,
                ) == 0;
                #[cfg(not(target_os = "linux"))]
                let done = false;
                if !done {
                    (3..*limit).for_each(cloexec);
                }
            }
            CloseInherited::Listed(list) => {
                list.iter().copied().filter(|fd| *fd >= 3).for_each(cloexec);
            }
            CloseInherited::UpTo(limit) => (3..*limit).for_each(cloexec),
        }
        // 6. 実行する。
        libc::execve(*args.argv, args.argv, args.envp);
        child_fail(report, last_errno())
    }
}

fn c_strings(items: &[Vec<u8>]) -> Result<Vec<CString>, SpawnError> {
    items
        .iter()
        .map(|item| CString::new(item.as_slice()).map_err(|_| SpawnError::Nul))
        .collect()
}

fn pointers(items: &[CString]) -> Vec<*const c_char> {
    items
        .iter()
        .map(|item| item.as_ptr())
        .chain(std::iter::once(std::ptr::null()))
        .collect()
}

/// 旧 `Popen(args, env=…, cwd=…, stdin=…, stdout=…, stderr=…, close_fds=True)`。
pub fn spawn(command: &Command<'_>) -> Result<Child, SpawnError> {
    spawn_with(command, &close_plan())
}

fn spawn_with(command: &Command<'_>, close: &CloseInherited) -> Result<Child, SpawnError> {
    let entries = match command.env {
        Environment::Inherit => crate::r4g::process::environ_entries(),
        Environment::Exact(pairs) => pairs
            .iter()
            .map(|(name, value)| {
                if name.contains(&b'=') {
                    return Err(SpawnError::EnvironmentName);
                }
                Ok([name.as_slice(), b"=", value].concat())
            })
            .collect::<Result<_, _>>()?,
    };
    let argv = c_strings(command.args)?;
    let envp = c_strings(&entries)?;
    let cwd = command
        .cwd
        .map(|path| CString::new(path).map_err(|_| SpawnError::Nul))
        .transpose()?;
    if !command.args.first().is_some_and(|p| p.contains(&b'/')) {
        return Err(SpawnError::Os(EINVAL));
    }
    // 番号はどれも 3 以上で、FD_CLOEXEC が付いている。
    let pipe = || crate::r4g::process::pipe().map_err(|error| SpawnError::Os(number(error)));
    let mut ours: [Option<OwnedFd>; 3] = [None, None, None];
    let mut theirs: [Option<OwnedFd>; 3] = [None, None, None];
    for index in 0..3 {
        if command.stdio[index] == Stdio::Pipe {
            let (reader, writer) = pipe()?;
            let (our, their) = if index == 0 {
                (writer, reader)
            } else {
                (reader, writer)
            };
            ours[index] = Some(our);
            theirs[index] = Some(their);
        }
    }
    let (report_read, report_write) = pipe()?;
    let argv_pointers = pointers(&argv);
    let envp_pointers = pointers(&envp);
    let args = ChildArgs {
        argv: argv_pointers.as_ptr(),
        envp: envp_pointers.as_ptr(),
        cwd: cwd.as_ref().map(|path| path.as_ptr()),
        targets: [0, 1, 2].map(|index| theirs[index].as_ref().map(|fd| fd.as_raw_fd())),
        close,
    };
    // 子が親の信号の処理を動かさないよう、fork の前後は全部の信号を止める(旧 Python の vfork と同じ)。
    // SAFETY: zeroed の sigset_t は出力先として有効である。
    let (mut all, mut old): (libc::sigset_t, libc::sigset_t) = unsafe { std::mem::zeroed() };
    // SAFETY: 有効な sigset_t を渡す。
    let result = unsafe {
        libc::sigfillset(&mut all);
        libc::pthread_sigmask(libc::SIG_BLOCK, &all, &mut old)
    };
    if result != 0 {
        return Err(SpawnError::Os(result));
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
    if let Some(error) = fork_error {
        return Err(SpawnError::Os(error));
    }
    drop((report_write, theirs));
    let mut record = [0u8; 4];
    let mut received = 0;
    while received < record.len() {
        match rustix::io::read(&report_read, &mut record[received..]) {
            Ok(0) => break,
            Ok(count) => received += count,
            Err(Errno::INTR) => continue,
            Err(_) => {
                received = record.len();
                record = EIO.to_le_bytes();
            }
        }
    }
    if received == 0 {
        let [stdin, stdout, stderr] = ours;
        return Ok(Child {
            pid,
            status: None,
            stdin,
            stdout,
            stderr,
        });
    }
    // exec に失敗した子は、報告の後にすぐ終わる。回収してから返す。
    loop {
        // SAFETY: 自分が起動した子の番号と、使わない出力先(null)を渡す。
        let result = unsafe { libc::waitpid(pid, std::ptr::null_mut(), 0) };
        if result >= 0 || last_errno() != libc::EINTR {
            break;
        }
    }
    Err(SpawnError::Os(if received == record.len() {
        i32::from_le_bytes(record)
    } else {
        EIO
    }))
}

// ---------------------------------------------------------------- 子

/// 監督が送る信号。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum StopSignal {
    Term,
    Kill,
}

/// 起動した直接の子。落としても、止めも待ちもしない(パイプは閉じる)。
#[derive(Debug)]
pub struct Child {
    pid: libc::pid_t,
    status: Option<i32>,
    pub stdin: Option<OwnedFd>,
    pub stdout: Option<OwnedFd>,
    pub stderr: Option<OwnedFd>,
}

impl Child {
    pub fn id(&self) -> i32 {
        self.pid
    }

    /// 旧 `Popen.poll()`。終わっていれば終了値(信号なら負の番号)。
    /// 回収できない子(ECHILD)は終了値 0。ほかの失敗は「まだ」。
    pub fn poll(&mut self) -> Option<i32> {
        if self.status.is_none() {
            let mut raw = 0;
            // SAFETY: 自分が起動し、まだ回収していない子の番号と、有効な出力先を渡す。
            let result = unsafe { libc::waitpid(self.pid, &mut raw, libc::WNOHANG) };
            if result == self.pid {
                self.status = Some(if libc::WIFSIGNALED(raw) {
                    -libc::WTERMSIG(raw)
                } else {
                    libc::WEXITSTATUS(raw)
                });
            } else if result < 0 && last_errno() == libc::ECHILD {
                self.status = Some(0);
            }
        }
        self.status
    }

    /// 旧 `Popen.send_signal()`。送る前に終わりを確かめ、終わっていれば送らない。ESRCH は成功と扱う。
    /// 値は、信号を送ろうとしたか。
    pub fn signal(&mut self, signal: StopSignal) -> Result<bool, i32> {
        if self.poll().is_some() {
            return Ok(false);
        }
        let signal = match signal {
            StopSignal::Term => libc::SIGTERM,
            StopSignal::Kill => libc::SIGKILL,
        };
        // SAFETY: 自分が起動し、まだ回収していない直接の子だけへ送る。
        if unsafe { libc::kill(self.pid, signal) } != 0 {
            let error = last_errno();
            if error != libc::ESRCH {
                return Err(error);
            }
        }
        Ok(true)
    }
}

// ---------------------------------------------------------------- パイプ

/// 自分の側の端を `O_NONBLOCK` にする。受け継いだ fd には使わない(旗は相手と共有される)。
pub fn set_nonblocking(fd: &OwnedFd) -> Result<(), i32> {
    let flags = rfs::fcntl_getfl(fd).map_err(number)?;
    rfs::fcntl_setfl(fd, flags | OFlags::NONBLOCK).map_err(number)
}

/// 1 回だけ読む。EINTR で呼び直さない。
pub fn read(fd: BorrowedFd<'_>, buffer: &mut [u8]) -> Result<usize, i32> {
    rustix::io::read(fd, buffer).map_err(number)
}

/// 1 回だけ書く。EINTR で呼び直さない。
pub fn write(fd: BorrowedFd<'_>, data: &[u8]) -> Result<usize, i32> {
    rustix::io::write(fd, data).map_err(number)
}

/// 待つ向き。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Interest {
    Read,
    Write,
}

/// `poll` に渡すミリ秒。切り上げる(旧 `selectors` と同じ。切り捨てると、期限の直前を 0 待ちで空回りする)。
fn milliseconds(seconds: f64) -> c_int {
    // 浮動小数から整数への変換は、範囲の外を端の値にし、NaN を 0 にする。
    (seconds * 1e3).ceil().max(0.0) as c_int
}

/// どれかの fd の準備ができるまで、最大 `seconds` 秒待つ。値は、fd ごとの「準備済み」。
/// HUP か ERR だけが立った fd も準備済みにする。EINTR は「何も無い」にする。
pub fn wait_ready(fds: &[(BorrowedFd<'_>, Interest)], seconds: f64) -> Result<Vec<bool>, i32> {
    let mut list: Vec<libc::pollfd> = fds
        .iter()
        .map(|(fd, interest)| libc::pollfd {
            fd: fd.as_raw_fd(),
            events: match interest {
                Interest::Read => libc::POLLIN,
                Interest::Write => libc::POLLOUT,
            },
            revents: 0,
        })
        .collect();
    poll(&mut list, seconds)?;
    Ok(list.iter().map(|item| item.revents != 0).collect())
}

/// `list` の `revents` を埋める。EINTR なら、どれも 0 にする。
fn poll(list: &mut [libc::pollfd], seconds: f64) -> Result<(), i32> {
    // SAFETY: 有効な並びと、その長さを渡す。開いていない番号は、OS が POLLNVAL にする。
    let result = unsafe {
        libc::poll(
            list.as_mut_ptr(),
            list.len() as libc::nfds_t,
            milliseconds(seconds),
        )
    };
    if result < 0 {
        let error = last_errno();
        if error != EINTR {
            return Err(error);
        }
        for item in list {
            item.revents = 0;
        }
    }
    Ok(())
}

/// 書く役が、送出先に書けるようになるまで、最大 `seconds` 秒待つ。
///
/// 旧版は `select` で待つ。Mac の `poll` は端末などの装置を扱えず、POLLNVAL をすぐ返すことがある。
/// そのときは待てていないので、残りの時間だけ眠る(待たずに書き直し続けることを防ぐ)。
pub fn wait_writable(fd: BorrowedFd<'_>, seconds: f64) -> Result<(), i32> {
    wait_writable_raw(fd.as_raw_fd(), seconds)
}

fn wait_writable_raw(fd: RawFd, seconds: f64) -> Result<(), i32> {
    let started = Instant::now();
    let mut list = [libc::pollfd {
        fd,
        events: libc::POLLOUT,
        revents: 0,
    }];
    poll(&mut list, seconds)?;
    if list[0].revents & libc::POLLNVAL != 0 {
        let wait = Duration::from_secs_f64(seconds.max(0.0));
        std::thread::sleep(wait.saturating_sub(started.elapsed()));
    }
    Ok(())
}

// ---------------------------------------------------------------- 自分の信号

/// 信号の処理が立てる停止の印。後から置いた印に替わる。
static STOP: AtomicPtr<AtomicBool> = AtomicPtr::new(std::ptr::null_mut());

extern "C" fn on_stop(_: c_int) {
    let flag = STOP.load(Ordering::SeqCst);
    if !flag.is_null() {
        // SAFETY: STOP に入れた印は解放しない(`install_stop`)。
        unsafe { &*flag }.store(true, Ordering::SeqCst);
    }
}

extern "C" fn on_interrupt(_: c_int) {
    // SAFETY: `_exit` は信号の処理の中でも安全である。
    unsafe { libc::_exit(20) }
}

fn install(signal: c_int, handler: libc::sighandler_t) -> Result<(), i32> {
    // SAFETY: 渡すのは SIG_IGN・`on_stop`・`on_interrupt` だけで、どれも信号の処理の中で安全である。
    if unsafe { set_signal(signal, handler) } == 0 {
        Ok(())
    } else {
        Err(last_errno())
    }
}

/// TERM・INT・HUP に、停止の印を立てるだけの処理を置く。受け継いだ無視の上にも置く。
/// 処理はプロセスに 1 つなので、前に置いた印はもう立たない。前の印は、処理が読む間に解放されないよう解放しない。
pub fn install_stop(flag: Arc<AtomicBool>) -> Result<(), i32> {
    STOP.store(Arc::into_raw(flag).cast_mut(), Ordering::SeqCst);
    let handler = on_stop as extern "C" fn(c_int);
    for signal in STOP_SIGNALS {
        install(signal, handler as libc::sighandler_t)?;
    }
    Ok(())
}

/// SIGPIPE と SIGXFSZ を無視にする(Python の起動時と同じ。書き込みの故障は EPIPE・EFBIG で返る)。
pub fn ignore_write_signals() -> Result<(), i32> {
    install(libc::SIGPIPE, libc::SIG_IGN)?;
    install(libc::SIGXFSZ, libc::SIG_IGN)
}

/// SIGINT が既定のときだけ、`_exit(20)` する処理を置く(書く役の子。無視を受け継いだら無視のまま)。
pub fn exit_on_interrupt() -> Result<(), i32> {
    if signal_handler(libc::SIGINT) != Some(libc::SIG_DFL) {
        return Ok(());
    }
    let handler = on_interrupt as extern "C" fn(c_int);
    install(libc::SIGINT, handler as libc::sighandler_t)
}

/// 止める前の信号の mask。
pub struct SavedMask(libc::sigset_t);

/// TERM・INT・HUP を、このスレッドで止める。
pub fn block_stop_signals() -> Result<SavedMask, i32> {
    // SAFETY: zeroed の sigset_t は出力先として有効で、有効な sigset_t だけを渡す。
    unsafe {
        let (mut set, mut old): (libc::sigset_t, libc::sigset_t) = std::mem::zeroed();
        libc::sigemptyset(&mut set);
        for signal in STOP_SIGNALS {
            libc::sigaddset(&mut set, signal);
        }
        match libc::pthread_sigmask(libc::SIG_BLOCK, &set, &mut old) {
            0 => Ok(SavedMask(old)),
            error => Err(error),
        }
    }
}

/// mask を戻す。
pub fn restore_mask(saved: &SavedMask) -> Result<(), i32> {
    // SAFETY: `block_stop_signals` が受け取った有効な sigset_t を渡す。
    match unsafe { libc::pthread_sigmask(libc::SIG_SETMASK, &saved.0, std::ptr::null_mut()) } {
        0 => Ok(()),
        error => Err(error),
    }
}

/// TERM・INT・HUP が、このスレッドで止まっているか(読むだけ)。
pub fn stop_signals_blocked() -> [bool; 3] {
    // SAFETY: zeroed の sigset_t は出力先として有効で、新しい mask は渡さない。
    unsafe {
        let mut now: libc::sigset_t = std::mem::zeroed();
        libc::pthread_sigmask(libc::SIG_BLOCK, std::ptr::null(), &mut now);
        STOP_SIGNALS.map(|signal| libc::sigismember(&now, signal) == 1)
    }
}

// ---------------------------------------------------------------- 道具の探索と、一時フォルダの確かめ

/// 旧 `os.access(path, os.F_OK | os.X_OK)`。
pub fn access_execute(path: &[u8]) -> bool {
    rfs::access(path, rfs::Access::EXEC_OK).is_ok()
}

/// 旧 `os.confstr('CS_PATH')`。
pub fn default_path() -> Option<Vec<u8>> {
    // SAFETY: 長さ 0 では何も書かず、要る長さ(NUL を含む)を返す。
    let length = unsafe { libc::confstr(libc::_CS_PATH, std::ptr::null_mut(), 0) };
    if length == 0 {
        return None;
    }
    let mut buffer = vec![0u8; length];
    // SAFETY: 受け皿と、その長さを渡す。
    let written = unsafe { libc::confstr(libc::_CS_PATH, buffer.as_mut_ptr().cast(), length) };
    if written == 0 {
        return None;
    }
    buffer.truncate(written.min(length) - 1);
    Some(buffer)
}

/// `os.open(name, O_CREAT|O_EXCL|O_RDWR|O_NOFOLLOW|O_CLOEXEC, 0o600, dir_fd=dir)`。
pub fn create_at(dir: BorrowedFd<'_>, name: &str) -> Result<OwnedFd, i32> {
    let flags = OFlags::CREATE | OFlags::EXCL | OFlags::RDWR | OFlags::NOFOLLOW | OFlags::CLOEXEC;
    rustix::io::retry_on_intr(|| rfs::openat(dir, name, flags, Mode::RUSR | Mode::WUSR))
        .map_err(number)
}

/// `os.open(path, O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW, 0o600)`(Python は `O_CLOEXEC` を足す)。R4D-3b(#544)が、
/// 専用の管理領域のファイルを作るために使う。
pub fn create_new(path: &[u8]) -> Result<OwnedFd, i32> {
    let flags = OFlags::WRONLY | OFlags::CREATE | OFlags::EXCL | OFlags::NOFOLLOW | OFlags::CLOEXEC;
    rustix::io::retry_on_intr(|| rfs::open(path, flags, Mode::RUSR | Mode::WUSR)).map_err(number)
}

/// `os.open(name, O_CREAT|O_EXCL|O_RDWR|O_NOFOLLOW, 0o600, dir_fd=dir)`(Python は `O_CLOEXEC` を足す)。R4D-4(#486)が、
/// 計画のファイルを作るために使う。名前は bytes のまま受ける(旗は [`create_at`] と同じ)。
pub fn create_new_at(dir: BorrowedFd<'_>, name: &[u8]) -> Result<OwnedFd, i32> {
    let flags = OFlags::CREATE | OFlags::EXCL | OFlags::RDWR | OFlags::NOFOLLOW | OFlags::CLOEXEC;
    rustix::io::retry_on_intr(|| rfs::openat(dir, name, flags, Mode::RUSR | Mode::WUSR))
        .map_err(number)
}

/// `os.fchmod(fd, mode)`。
pub fn fchmod(fd: BorrowedFd<'_>, mode: u32) -> Result<(), i32> {
    // Mac の `mode_t` は 16 bit。権限の 12 bit だけを渡すので、どの OS でも値は変わらない。
    let mode = Mode::from_raw_mode((mode & 0o7777) as rustix::fs::RawMode);
    rustix::io::retry_on_intr(|| rfs::fchmod(fd, mode)).map_err(number)
}

/// `os.fsync(fd)`。
pub fn fsync(fd: BorrowedFd<'_>) -> Result<(), i32> {
    rustix::io::retry_on_intr(|| rfs::fsync(fd)).map_err(number)
}

/// `os.lseek(fd, 0, 0)`。
pub fn rewind(fd: BorrowedFd<'_>) -> Result<(), i32> {
    rfs::seek(fd, rfs::SeekFrom::Start(0))
        .map(|_| ())
        .map_err(number)
}

/// `os.symlink(target, name, dir_fd=dir)`。
pub fn symlink_at(target: &str, dir: BorrowedFd<'_>, name: &str) -> Result<(), i32> {
    rfs::symlinkat(target, dir, name).map_err(number)
}

/// `os.readlink(name, dir_fd=dir)`。
pub fn readlink_at(dir: BorrowedFd<'_>, name: &str) -> Result<Vec<u8>, i32> {
    rfs::readlinkat(dir, name, Vec::new())
        .map(CString::into_bytes)
        .map_err(number)
}

/// `os.unlink(name, dir_fd=dir)`。
pub fn unlink_at(dir: BorrowedFd<'_>, name: &str) -> Result<(), i32> {
    rfs::unlinkat(dir, name, AtFlags::empty()).map_err(number)
}

/// ファイルの大きさの上限(`RLIMIT_FSIZE`)の弱い方だけを変え、前の値を返す(`None` は上限なし)。
/// 比較の駆動役が、書き込みの故障を作るために使う。
pub fn set_file_size_limit(limit: Option<u64>) -> Result<Option<u64>, i32> {
    let old = rustix::process::getrlimit(rustix::process::Resource::Fsize);
    let new = rustix::process::Rlimit {
        current: limit,
        maximum: old.maximum,
    };
    rustix::process::setrlimit(rustix::process::Resource::Fsize, new).map_err(number)?;
    Ok(old.current)
}

#[cfg(test)]
mod tests {
    use super::*;
    use rustix::fd::AsFd;
    use std::os::unix::fs::PermissionsExt;
    use std::path::PathBuf;

    const PIPES: [Stdio; 3] = [Stdio::Pipe; 3];

    fn shell(script: &str) -> Vec<Vec<u8>> {
        ["/bin/sh", "-c", script]
            .map(|item| item.as_bytes().to_vec())
            .to_vec()
    }

    fn command(args: &[Vec<u8>]) -> Command<'_> {
        Command {
            args,
            env: Environment::Exact(&[]),
            cwd: None,
            stdio: PIPES,
        }
    }

    fn finish(child: &mut Child) -> i32 {
        let end = Instant::now() + Duration::from_secs(60);
        loop {
            if let Some(status) = child.poll() {
                return status;
            }
            assert!(Instant::now() < end, "子が終わらない");
            std::thread::sleep(Duration::from_millis(5));
        }
    }

    struct Folder(PathBuf);
    impl Folder {
        fn new(name: &str) -> Self {
            let path =
                std::env::temp_dir().join(format!("r4d2b-platform-{}-{name}", std::process::id()));
            std::fs::create_dir(&path).unwrap();
            Self(path)
        }
        fn file(&self, name: &str, body: &[u8], mode: u32) -> Vec<u8> {
            let path = self.0.join(name);
            std::fs::write(&path, body).unwrap();
            std::fs::set_permissions(&path, std::fs::Permissions::from_mode(mode)).unwrap();
            path.into_os_string().into_encoded_bytes()
        }
    }
    impl Drop for Folder {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn new_files_are_private_and_never_replace_or_follow() {
        let folder = Folder::new("create-new");
        let at = |name: &str| folder.0.join(name).into_os_string().into_encoded_bytes();
        let file = create_new(&at("new")).unwrap();
        assert_eq!(write(file.as_fd(), b"ok"), Ok(2));
        // 書くためだけに開く。
        assert_eq!(read(file.as_fd(), &mut [0; 2]), Err(libc::EBADF));
        assert!(
            rustix::io::fcntl_getfd(&file)
                .unwrap()
                .contains(rustix::io::FdFlags::CLOEXEC)
        );
        let info = std::fs::symlink_metadata(folder.0.join("new")).unwrap();
        // umask が利用者の読み書きを落としていなければ 0600 になる。
        assert_eq!(info.permissions().mode() & 0o7777, 0o600);
        folder.file("old", b"old", 0o644);
        std::os::unix::fs::symlink("old", folder.0.join("link")).unwrap();
        std::os::unix::fs::symlink("missing", folder.0.join("dangling")).unwrap();
        for name in ["new", "old", "link", "dangling"] {
            assert_eq!(create_new(&at(name)).unwrap_err(), libc::EEXIST, "{name}");
        }
        assert!(!folder.0.join("missing").exists());
        assert_eq!(std::fs::read(folder.0.join("old")).unwrap(), b"old");
        assert_eq!(create_new(&at("none/new")).unwrap_err(), libc::ENOENT);
    }

    #[test]
    fn spawn_failures_are_told_apart() {
        let folder = Folder::new("errors");
        let plain = folder.file("plain", b"x", 0o644);
        let broken = folder.file("broken", b"no format\n", 0o755);
        let missing = [plain.as_slice(), b"-missing"].concat();
        for (path, error) in [
            (missing.clone(), libc::ENOENT),
            (plain.clone(), libc::EACCES),
            (broken, libc::ENOEXEC),
            (b"sh".to_vec(), libc::EINVAL),
        ] {
            let args = [path];
            assert_eq!(
                spawn(&command(&args)).unwrap_err(),
                SpawnError::Os(error),
                "{args:?}"
            );
        }
        assert_eq!(
            spawn(&command(&[])).unwrap_err(),
            SpawnError::Os(libc::EINVAL)
        );
        let args = shell("exit 0");
        for (cwd, error) in [
            (missing.as_slice(), SpawnError::Os(libc::ENOENT)),
            (plain.as_slice(), SpawnError::Os(libc::ENOTDIR)),
            (b"/a\0b", SpawnError::Nul),
        ] {
            let mut command = command(&args);
            command.cwd = Some(cwd);
            assert_eq!(spawn(&command).unwrap_err(), error);
        }
        for (name, value, error) in [
            ("A=B", "x", SpawnError::EnvironmentName),
            ("A", "x\0y", SpawnError::Nul),
        ] {
            let env = [(name.as_bytes().to_vec(), value.as_bytes().to_vec())];
            let mut command = command(&args);
            command.env = Environment::Exact(&env);
            assert_eq!(spawn(&command).unwrap_err(), error);
        }
        let args = shell("exit 0\0");
        assert_eq!(spawn(&command(&args)).unwrap_err(), SpawnError::Nul);
    }

    #[test]
    fn inherited_descriptors_are_closed_in_every_way() {
        // CLOEXEC の無い fd は、並んで流れるほかの検査が起動した子へ渡る。だから、この検査だけを別のプロセスで流す。
        const ALONE: &str = "R4D2B_PLATFORM_ALONE";
        const NAME: &str =
            "diagnostic_process::tests::inherited_descriptors_are_closed_in_every_way";
        if std::env::var_os(ALONE).is_none() {
            let output = std::process::Command::new(std::env::current_exe().unwrap())
                .args(["--exact", NAME, "--nocapture", "--test-threads=1"])
                .env(ALONE, "1")
                .output()
                .unwrap();
            let text = String::from_utf8_lossy(&output.stdout);
            let errors = String::from_utf8_lossy(&output.stderr);
            // 0 件を流して通ることを防ぐ。
            assert!(
                output.status.success() && text.contains("1 passed"),
                "{text}\n{errors}"
            );
            return;
        }
        let null = std::fs::File::open("/dev/null").unwrap();
        // exec を越える fd を 1 つ開く(F_DUPFD は FD_CLOEXEC を付けない)。
        // SAFETY: 開いた番号を複製するだけである。
        let kept = unsafe { libc::fcntl(null.as_raw_fd(), libc::F_DUPFD, 40) };
        assert!(kept >= 40);
        let args = shell(&format!("[ ! -e /dev/fd/{kept} ]"));
        let plans = [
            close_plan(),
            CloseInherited::Listed(open_descriptors().unwrap()),
            CloseInherited::UpTo(max_descriptor().min(kept + 1)),
        ];
        for plan in &plans {
            let mut child = spawn_with(&command(&args), plan).unwrap();
            assert_eq!(finish(&mut child), 0);
        }
        // 対照: 何も閉じなければ、子に残る。
        let mut child = spawn_with(&command(&args), &CloseInherited::Listed(vec![])).unwrap();
        assert_eq!(finish(&mut child), 1);
        // SAFETY: 上で複製した番号を 1 回だけ閉じる。
        unsafe { libc::close(kept) };
    }

    #[test]
    fn exit_values_and_pipes_reach_the_parent() {
        let args = shell("read line; printf '%s' \"$line\"; printf err >&2; exit 7");
        let mut child = spawn(&command(&args)).unwrap();
        let stdin = child.stdin.take().unwrap();
        assert_eq!(write(stdin.as_fd(), b"hello\n"), Ok(6));
        drop(stdin);
        assert_eq!(finish(&mut child), 7);
        let mut buffer = [0u8; 16];
        let stdout = child.stdout.take().unwrap();
        assert_eq!(read(stdout.as_fd(), &mut buffer), Ok(5));
        assert_eq!(&buffer[..5], b"hello");
        // 終わりだけの fd(HUP)も、準備済みと数える。
        assert_eq!(
            wait_ready(&[(stdout.as_fd(), Interest::Read)], 0.0),
            Ok(vec![true])
        );
        assert_eq!(read(stdout.as_fd(), &mut buffer), Ok(0));
        let stderr = child.stderr.take().unwrap();
        assert_eq!(read(stderr.as_fd(), &mut buffer), Ok(3));
        let args = shell("kill -9 $$");
        assert_eq!(finish(&mut spawn(&command(&args)).unwrap()), -9);
    }

    #[test]
    fn lost_children_end_with_zero_and_are_not_signalled() {
        let args = shell("exit 5");
        let mut child = spawn(&command(&args)).unwrap();
        loop {
            // SAFETY: 自分が起動した子を、部品の外で先に回収する。
            let result = unsafe { libc::waitpid(child.pid, std::ptr::null_mut(), 0) };
            if result == child.pid {
                break;
            }
            assert_eq!(last_errno(), libc::EINTR);
        }
        assert_eq!(child.signal(StopSignal::Kill), Ok(false));
        assert_eq!(child.poll(), Some(0));
        // 回収済みの子にも送らない。
        let args = shell("exit 5");
        let mut child = spawn(&command(&args)).unwrap();
        assert_eq!(finish(&mut child), 5);
        assert_eq!(child.signal(StopSignal::Term), Ok(false));
        // 対照: 動いている子には送る。
        let args = shell("while :; do sleep 60; done");
        let mut child = spawn(&command(&args)).unwrap();
        assert_eq!(child.signal(StopSignal::Kill), Ok(true));
        assert_eq!(finish(&mut child), -9);
    }

    #[test]
    fn writable_waits_sleep_when_poll_cannot_watch_the_descriptor() {
        // 開くことのない番号。閉じた番号と同じく POLLNVAL になる(並ぶ検査が開き直すことも無い)。
        let started = Instant::now();
        assert_eq!(wait_writable_raw(c_int::MAX, 0.05), Ok(()));
        assert!(started.elapsed() >= Duration::from_millis(50));
        // 待てる fd では眠らない。書ければすぐ戻り、詰まっていれば時間まで待つ。
        let (_reader, writer) = crate::r4g::process::pipe().unwrap();
        let started = Instant::now();
        assert_eq!(wait_writable(writer.as_fd(), 60.0), Ok(()));
        assert!(started.elapsed() < Duration::from_secs(30));
        set_nonblocking(&writer).unwrap();
        while write(writer.as_fd(), &[0; 4096]).is_ok() {}
        let started = Instant::now();
        assert_eq!(wait_writable(writer.as_fd(), 0.05), Ok(()));
        assert!(started.elapsed() >= Duration::from_millis(50));
    }

    #[test]
    fn waits_are_rounded_up_to_milliseconds() {
        for (seconds, expected) in [
            (0.0, 0),
            (-1.0, 0),
            (1e-9, 1),
            (0.0004, 1),
            (0.001, 1),
            (0.0011, 2),
            (0.05, 50),
            (1e12, c_int::MAX),
            (f64::NAN, 0),
        ] {
            assert_eq!(milliseconds(seconds), expected, "{seconds}");
        }
        let (reader, _writer) = crate::r4g::process::pipe().unwrap();
        let started = Instant::now();
        assert_eq!(
            wait_ready(&[(reader.as_fd(), Interest::Read)], 0.0304),
            Ok(vec![false])
        );
        assert!(started.elapsed() >= Duration::from_micros(30_400));
    }

    #[test]
    fn default_path_and_access_match_the_system() {
        let path = default_path().unwrap();
        assert!(path.split(|b| *b == b':').any(|part| part == b"/bin"));
        assert!(!path.contains(&0));
        assert!(access_execute(b"/bin/sh"));
        assert!(!access_execute(b"/dev/null"));
        assert!(!access_execute(b"/nonexistent-r4d2b"));
    }

    #[test]
    fn new_files_by_bytes_name_are_exclusive_and_never_follow_links() {
        let base = std::env::temp_dir().join(format!("dwf-r4d4-create-{}", std::process::id()));
        std::fs::create_dir(&base).unwrap();
        let dir = std::fs::File::open(&base).unwrap();
        let file = create_new_at(dir.as_fd(), b"new").unwrap();
        // 読み書きの両方で開いている(同じ fd で読み直せる)。
        assert_eq!(write(file.as_fd(), b"held"), Ok(4));
        rewind(file.as_fd()).unwrap();
        let mut buffer = [0; 8];
        assert_eq!(read(file.as_fd(), &mut buffer), Ok(4));
        let mode = |name: &str| base.join(name).metadata().unwrap().permissions().mode() & 0o7777;
        fchmod(file.as_fd(), 0o400).unwrap();
        assert_eq!(mode("new"), 0o400);
        fchmod(file.as_fd(), 0o600).unwrap();
        assert_eq!(mode("new"), 0o600);
        fsync(file.as_fd()).unwrap();
        fsync(dir.as_fd()).unwrap();
        std::os::unix::fs::symlink("new", base.join("link")).unwrap();
        std::os::unix::fs::symlink("absent", base.join("dangling")).unwrap();
        for name in ["new", "link", "dangling"] {
            let found = create_new_at(dir.as_fd(), name.as_bytes());
            assert_eq!(found.unwrap_err(), libc::EEXIST, "{name}");
        }
        assert!(!base.join("absent").exists());
        assert_eq!(std::fs::read(base.join("new")).unwrap(), b"held");
        assert_eq!(
            create_new_at(dir.as_fd(), b"none/new").unwrap_err(),
            libc::ENOENT
        );
        std::fs::remove_dir_all(&base).unwrap();
    }
}
