//! S3I-A専用。implement-guard の検査専用入口が使う OS の操作を、安全な関数として置く。
//!
//! - 起動の前の記録(`remember_startup_state`)は、検査専用入口の初期化の表からだけ呼ばれる。
//!   製品の実行ファイルはこの関数を参照しないので、`main` の前に何も走らない。
//! - 各関数は 1 回だけシステムコールを呼ぶ。`EINTR` の扱いは呼び出し側(cli の `implement_guard`)が
//!   旧 bash と同じに決める。
//! - S3I-A の OS の呼び出し(`libc` の関数と `unsafe`)は、このファイルの安全な関数の中だけに置く。
//!   例: 信号の扱いと mask・`raise`・umask・fd の差し替えと種類(`dup2`・`fstat`・`fcntl`・
//!   `BorrowedFd::borrow_raw`)・環境の読み取りと置き換え(`environ`・`clearenv`・`setenv`)・
//!   利用者の番号とログインのシェル(`getuid`・`geteuid`・`getpwuid`)・`faccessat`・`pthread_self`・
//!   Mac の `newlocale`。各所に安全の理由を書く(このほか、Mac の errno の文の `strerror_r` は
//!   R4R の `restore_taskmd.rs` の `strerror_text` にある)。
#![deny(unsafe_op_in_unsafe_fn)]

use std::ffi::CString;
use std::io;
use std::os::fd::{AsRawFd, BorrowedFd, OwnedFd, RawFd};
use std::sync::atomic::{AtomicBool, AtomicI32, AtomicU32, AtomicUsize, Ordering};

/// 信号の扱い。exec で受け継げるのは既定と無視だけ。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Disposition {
    Default,
    Ignore,
    Handler,
}

impl Disposition {
    fn from_raw(value: libc::sighandler_t) -> Self {
        if value == libc::SIG_DFL {
            Self::Default
        } else if value == libc::SIG_IGN {
            Self::Ignore
        } else {
            Self::Handler
        }
    }

    fn raw(self) -> libc::sighandler_t {
        match self {
            Self::Ignore => libc::SIG_IGN,
            Self::Default | Self::Handler => libc::SIG_DFL,
        }
    }
}

pub const SIGHUP: i32 = libc::SIGHUP;
pub const SIGINT: i32 = libc::SIGINT;
pub const SIGTERM: i32 = libc::SIGTERM;
pub const SIGKILL: i32 = libc::SIGKILL;
pub const SIGPIPE: i32 = libc::SIGPIPE;
pub const SIGXFSZ: i32 = libc::SIGXFSZ;
pub const SIGCHLD: i32 = libc::SIGCHLD;

/// 旧版の罠の信号(`trap on_signal TERM INT HUP`)。
pub const TRAP_SIGNALS: [i32; 3] = [libc::SIGTERM, libc::SIGINT, libc::SIGHUP];

/// bash 5.2.21 が EXIT の罠を置いたときに処理を置く終わりの信号(`sig.c` の `terminating_signals` のうち、
/// 罠の 3 つと、自分の誤りで届く信号〈SIGILL など〉を除いたもの。起動時に無視なら置かない)。
pub const TERMINATING_SIGNALS: [i32; 8] = [
    libc::SIGPIPE,
    libc::SIGALRM,
    libc::SIGXCPU,
    libc::SIGXFSZ,
    libc::SIGVTALRM,
    libc::SIGPROF,
    libc::SIGUSR1,
    libc::SIGUSR2,
];

/// 呼び出し側が区別するエラー番号。
pub mod errno {
    pub const EINTR: i32 = libc::EINTR;
    pub const ENOENT: i32 = libc::ENOENT;
    pub const EACCES: i32 = libc::EACCES;
    pub const EEXIST: i32 = libc::EEXIST;
    pub const ENOTDIR: i32 = libc::ENOTDIR;
    pub const EISDIR: i32 = libc::EISDIR;
    pub const ENOTEMPTY: i32 = libc::ENOTEMPTY;
    pub const EIO: i32 = libc::EIO;
    pub const EPIPE: i32 = libc::EPIPE;
    pub const ENOSPC: i32 = libc::ENOSPC;
    pub const EFBIG: i32 = libc::EFBIG;
    pub const EBADF: i32 = libc::EBADF;
    pub const ENAMETOOLONG: i32 = libc::ENAMETOOLONG;
    pub const ELOOP: i32 = libc::ELOOP;
    pub const EINVAL: i32 = libc::EINVAL;
    pub const EROFS: i32 = libc::EROFS;
    pub const EPERM: i32 = libc::EPERM;
    pub const ERANGE: i32 = libc::ERANGE;
    pub const EMLINK: i32 = libc::EMLINK;
    pub const EDQUOT: i32 = libc::EDQUOT;
    pub const ECHILD: i32 = libc::ECHILD;
    pub const ESRCH: i32 = libc::ESRCH;
    pub const EAGAIN: i32 = libc::EAGAIN;
    pub const EWOULDBLOCK: i32 = libc::EWOULDBLOCK;
    pub const EINPROGRESS: i32 = libc::EINPROGRESS;
    pub const EALREADY: i32 = libc::EALREADY;
    pub const ESHUTDOWN: i32 = libc::ESHUTDOWN;
    pub const ECONNABORTED: i32 = libc::ECONNABORTED;
    pub const ECONNRESET: i32 = libc::ECONNRESET;
    pub const ETIMEDOUT: i32 = libc::ETIMEDOUT;
    pub const ECONNREFUSED: i32 = libc::ECONNREFUSED;
}

// ---- 起動の前の記録 ----

const NOT_RECORDED: usize = usize::MAX;
static INHERITED_PIPE: AtomicUsize = AtomicUsize::new(NOT_RECORDED);

/// 引き継いだ `SIGPIPE` の扱いを記録する。Rust の実行時は `main` の前に `SIGPIPE` を無視にするので、
/// 検査専用入口の初期化の表(Linux は `.init_array`、Mac は `__DATA,__mod_init_func`)からだけ呼ぶ。
/// 確保もプロセス全体の変更もしない。
pub extern "C" fn remember_startup_state() {
    // SAFETY: 受け取り先を 0 で埋め、今の扱いを読むだけ(新しい扱いは渡さない)。
    let mut old: libc::sigaction = unsafe { std::mem::zeroed() };
    // SAFETY: 新しい設定を渡さず、古い設定だけを受け取る。
    if unsafe { libc::sigaction(libc::SIGPIPE, std::ptr::null(), &mut old) } == 0 {
        INHERITED_PIPE.store(old.sa_sigaction, Ordering::SeqCst);
    }
}

/// 製品の入口が `main` の前に控えた扱いを受け取る(D3)。製品は `implement-guard` の処理の最初に 1 回だけ呼ぶ。
/// 控えが無ければ(`None`)何も変えない。起動の直後の扱いは既定か無視だけなので、それ以外は既定とする。
pub fn adopt_inherited_pipe(value: Option<crate::environment_guard::Disposition>) {
    use crate::environment_guard::Disposition as Recorded;
    let raw = match value {
        None => return,
        Some(Recorded::Ignore) => libc::SIG_IGN,
        Some(Recorded::Default | Recorded::Handler) => libc::SIG_DFL,
    };
    INHERITED_PIPE.store(raw, Ordering::SeqCst);
}

/// 記録した `SIGPIPE` の扱い。記録が無ければ `None`。
pub fn inherited_pipe() -> Option<Disposition> {
    match INHERITED_PIPE.load(Ordering::SeqCst) {
        NOT_RECORDED => None,
        raw => Some(Disposition::from_raw(raw)),
    }
}

// ---- 信号 ----

fn set_action(number: libc::c_int, handler: libc::sighandler_t) -> io::Result<()> {
    // SAFETY: sigaction を 0 で埋めてから必要な欄だけ設定する。
    let mut action: libc::sigaction = unsafe { std::mem::zeroed() };
    action.sa_sigaction = handler;
    // bash 5.2.21 の sig.c の set_signal_handler と同じく、SA_RESTART を付けない(flags 0)。
    action.sa_flags = 0;
    // SAFETY: `action.sa_mask` は上で確保した有効な sigset_t。
    if unsafe { libc::sigemptyset(&mut action.sa_mask) } != 0 {
        return Err(io::Error::last_os_error());
    }
    // SAFETY: 有効な sigaction を渡し、古い設定は受け取らない。
    if unsafe { libc::sigaction(number, &action, std::ptr::null_mut()) } != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

/// 今の扱い。
pub fn disposition(number: i32) -> io::Result<Disposition> {
    // SAFETY: 受け取り先を 0 で埋め、今の扱いを読むだけ。
    let mut old: libc::sigaction = unsafe { std::mem::zeroed() };
    // SAFETY: 新しい設定を渡さず、古い設定だけを受け取る。
    if unsafe { libc::sigaction(number, std::ptr::null(), &mut old) } != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(Disposition::from_raw(old.sa_sigaction))
}

/// 扱いを既定か無視にする(`Handler` は既定として扱う)。
pub fn set_disposition(number: i32, disposition: Disposition) -> io::Result<()> {
    set_action(number, disposition.raw())
}

/// 罠で受けた信号の印(ビット 1 << 番号)。
static PENDING: AtomicU32 = AtomicU32::new(0);
/// 最初に受けた信号の番号。
static FIRST: AtomicI32 = AtomicI32::new(0);

extern "C" fn record_trap(number: libc::c_int) {
    if (0..32).contains(&number) {
        PENDING.fetch_or(1u32 << number, Ordering::SeqCst);
    }
    let _ = FIRST.compare_exchange(0, number, Ordering::SeqCst, Ordering::SeqCst);
}

/// 渡した信号に「受けたことを記録するだけ」の処理を設定する(R4R の記録とは別)。
pub fn install_trap(number: i32) -> io::Result<()> {
    let handler: extern "C" fn(libc::c_int) = record_trap;
    set_action(number, handler as libc::sighandler_t)
}

/// 罠で受けた信号の印。
pub fn pending_traps() -> u32 {
    PENDING.load(Ordering::SeqCst)
}

/// 最初に受けた信号の番号。
pub fn first_trap() -> Option<i32> {
    match FIRST.load(Ordering::SeqCst) {
        0 => None,
        number => Some(number),
    }
}

/// 渡した信号の記録だけを消す。
pub fn clear_trap(number: i32) {
    if (0..32).contains(&number) {
        PENDING.fetch_and(!(1u32 << number), Ordering::SeqCst);
    }
}

/// 罠の記録を消す。
pub fn clear_traps() {
    PENDING.store(0, Ordering::SeqCst);
    FIRST.store(0, Ordering::SeqCst);
}

/// 検査で、罠の信号を受けたことにする(差し込み点から使う)。
pub fn simulate_trap(number: i32) {
    record_trap(number);
}

/// 既定の扱いで自分へ信号を送って終わる(`SIGINT`・`SIGPIPE`・`SIGXFSZ` の再現)。止めていれば外す。
/// 信号で終わらなかったときだけ戻る(呼び出し側が終了値を決める)。
pub fn die_by_signal(number: i32) {
    let _ = set_action(number, libc::SIG_DFL);
    // SAFETY: sigset_t を 0 で埋め、その番号だけを入れて止めを外す。
    unsafe {
        let mut set: libc::sigset_t = std::mem::zeroed();
        if libc::sigemptyset(&mut set) == 0 && libc::sigaddset(&mut set, number) == 0 {
            libc::pthread_sigmask(libc::SIG_UNBLOCK, &set, std::ptr::null_mut());
        }
        libc::raise(number);
    }
}

/// 引き継いだ止めから `SIGCHLD` だけを外す(bash 5.2.21 の `initialize_shell_signals`)。
/// `SIGCHLD` の扱い(既定か無視)は変えない。旧版では、引き継いだ無視が旧 helper と cp の子まで
/// 残る(実測)。
pub fn unblock_child_signal() -> io::Result<()> {
    // SAFETY: sigset_t を 0 で埋め、SIGCHLD だけを入れて止めを外す。
    unsafe {
        let mut set: libc::sigset_t = std::mem::zeroed();
        if libc::sigemptyset(&mut set) != 0 || libc::sigaddset(&mut set, libc::SIGCHLD) != 0 {
            return Err(io::Error::last_os_error());
        }
        let code = libc::pthread_sigmask(libc::SIG_UNBLOCK, &set, std::ptr::null_mut());
        if code != 0 {
            return Err(io::Error::from_raw_os_error(code));
        }
    }
    Ok(())
}

/// 今止めている信号のうち、1〜31 番の印(ビット 1 << 番号)。
pub fn blocked_signals() -> io::Result<u32> {
    // SAFETY: sigset_t を 0 で埋め、今の mask だけを受け取る。
    unsafe {
        let mut set: libc::sigset_t = std::mem::zeroed();
        let code = libc::pthread_sigmask(libc::SIG_BLOCK, std::ptr::null(), &mut set);
        if code != 0 {
            return Err(io::Error::from_raw_os_error(code));
        }
        let mut bits = 0u32;
        for number in 1..32 {
            if libc::sigismember(&set, number) == 1 {
                bits |= 1 << number;
            }
        }
        Ok(bits)
    }
}

// ---- 起動の状態 ----

/// `exec </dev/null`。`/dev/null` を読み取り専用で開いて fd 0 へ移す(bash のリダイレクトと同じ
/// `O_RDONLY` の open と `dup2`。開いた元の fd は閉じる)。
pub fn redirect_stdin_to_dev_null() -> io::Result<()> {
    let path = c"/dev/null";
    // SAFETY: NUL で終わるパスを渡す。戻った fd はこの関数の中で閉じる。
    let fd = unsafe { libc::open(path.as_ptr(), libc::O_RDONLY) };
    if fd < 0 {
        return Err(io::Error::last_os_error());
    }
    if fd != 0 {
        // SAFETY: 開いた fd を 0 番へ複製する。
        let result = unsafe { libc::dup2(fd, 0) };
        let error = io::Error::last_os_error();
        // SAFETY: 上で開いた fd を閉じる(0 番とは別の番号)。
        unsafe { libc::close(fd) };
        if result < 0 {
            return Err(error);
        }
    }
    Ok(())
}

/// `umask 077`。
pub fn set_umask_077() {
    // SAFETY: umask は整数だけを使う。
    unsafe { libc::umask(0o077) };
}

/// fd の種類(`fstat`)。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum FdKind {
    Directory,
    Regular,
    Other,
}

/// fd の種類を返す。開いていなければ `None`。
pub fn fd_kind(fd: RawFd) -> Option<FdKind> {
    // SAFETY: 受け取り先を 0 で埋め、fstat の結果を受ける。
    let mut info: libc::stat = unsafe { std::mem::zeroed() };
    // SAFETY: 有効な受け取り先を渡す。
    if unsafe { libc::fstat(fd, &mut info) } != 0 {
        return None;
    }
    Some(match info.st_mode & libc::S_IFMT {
        libc::S_IFDIR => FdKind::Directory,
        libc::S_IFREG => FdKind::Regular,
        _ => FdKind::Other,
    })
}

/// fd の `st_blksize`(glibc の stdio の溜め場所の大きさを決める値)。
pub fn fd_blksize(fd: RawFd) -> Option<i64> {
    // SAFETY: 受け取り先を 0 で埋め、fstat の結果を受ける。
    let mut info: libc::stat = unsafe { std::mem::zeroed() };
    // SAFETY: 有効な受け取り先を渡す。
    if unsafe { libc::fstat(fd, &mut info) } != 0 {
        return None;
    }
    #[allow(clippy::unnecessary_cast)]
    Some(info.st_blksize as i64)
}

/// 1 回の `write`(`EINTR` も失敗として返す。glibc の stdio は `EINTR` を再試行しない)。
pub fn write_once(fd: BorrowedFd<'_>, data: &[u8]) -> io::Result<usize> {
    rustix::io::write(fd, data).map_err(|error| io::Error::from_raw_os_error(error.raw_os_error()))
}

/// `fd` 番の fd を、使う間だけ借りる。閉じた番号なら `None`。
pub fn borrow_fd(fd: RawFd) -> Option<BorrowedFd<'static>> {
    // SAFETY: 1・2 番は Rust の実行時が開いたままにする(閉じた 0〜2 は /dev/null で開き直す)。
    // この部品は 0〜2 番を閉じないので、プロセスの終わりまで有効。
    let borrowed = unsafe { BorrowedFd::borrow_raw(fd) };
    rustix::io::fcntl_getfd(borrowed).ok().map(|_| borrowed)
}

/// bash の `BASH_XTRACEFD` の確かめ: 開いていなければ `None`、開いているが書き込みで `fdopen` できない
/// (読み取り専用)なら `Some(false)`、使えるなら `Some(true)`。
pub fn xtrace_fd(fd: i32) -> Option<bool> {
    // SAFETY: fcntl は整数だけを使う。
    let flags = unsafe { libc::fcntl(fd, libc::F_GETFL) };
    if flags < 0 {
        return None;
    }
    Some(flags & libc::O_ACCMODE != libc::O_RDONLY)
}

/// 実の uid の利用者のログインシェル(`getpwuid`)。bash が PATH で自分を見つけられないときの `BASH`。
pub fn login_shell() -> Option<Vec<u8>> {
    // SAFETY: getpwuid は静的な領域を返す。ほかのスレッドが無い起動時に呼び、すぐ複製する。
    unsafe {
        let entry = libc::getpwuid(libc::getuid());
        if entry.is_null() || (*entry).pw_shell.is_null() {
            return None;
        }
        Some(
            std::ffi::CStr::from_ptr((*entry).pw_shell)
                .to_bytes()
                .to_vec(),
        )
    }
}

// ---- 環境 ----

/// プロセスの環境の項目を、並びのまま生のバイト列で返す(`=` の無い項目も含む)。
pub fn raw_environment() -> Vec<Vec<u8>> {
    let mut entries = Vec::new();
    // SAFETY: 起動直後(ほかのスレッドが環境を書き換えない時)に、NULL で終わる配列を読むだけ。
    unsafe {
        let mut cursor = environ_pointer();
        if cursor.is_null() {
            return entries;
        }
        while !(*cursor).is_null() {
            entries.push(std::ffi::CStr::from_ptr(*cursor).to_bytes().to_vec());
            cursor = cursor.add(1);
        }
    }
    entries
}

#[cfg(target_os = "macos")]
unsafe fn environ_pointer() -> *const *const libc::c_char {
    // SAFETY: _NSGetEnviron は常に有効なポインタを返す。
    unsafe { *libc::_NSGetEnviron() as *const *const libc::c_char }
}

#[cfg(not(target_os = "macos"))]
unsafe fn environ_pointer() -> *const *const libc::c_char {
    unsafe extern "C" {
        static environ: *const *const libc::c_char;
    }
    // SAFETY: libc が持つ環境の配列の先頭を読む。
    unsafe { environ }
}

/// プロセスの環境を、渡した項目(`名前=値`)の集合に置き換える。既存の名前を全部消してから足す。
/// 部品の開始時か exec の時点に 1 回だけ、ほかのスレッドが無い時に呼ぶ。
/// 名前の無い項目・`=` の無い項目は足さない(旧版の bash は子へ渡さない)。
pub fn replace_environment(entries: &[Vec<u8>]) -> io::Result<()> {
    // 置き換える前に、名前と値の C 文字列を全部用意する(途中で失敗して半端にしない)。
    let mut prepared = Vec::with_capacity(entries.len());
    for entry in entries {
        let Some(eq) = entry.iter().position(|b| *b == b'=') else {
            continue;
        };
        if eq == 0 {
            continue;
        }
        let name = CString::new(entry.get(..eq).unwrap_or_default())
            .map_err(|_| io::Error::from_raw_os_error(libc::EINVAL))?;
        let value = CString::new(entry.get(eq + 1..).unwrap_or_default())
            .map_err(|_| io::Error::from_raw_os_error(libc::EINVAL))?;
        prepared.push((name, value));
    }
    clear_environment()?;
    for (name, value) in &prepared {
        // SAFETY: 呼び出し側の前提(ほかのスレッドが環境を読み書きしない)。NUL で終わる名前と値を渡し、
        // 名前に `=` は無い。setenv は複製を持つ。
        if unsafe { libc::setenv(name.as_ptr(), value.as_ptr(), 1) } != 0 {
            return Err(io::Error::last_os_error());
        }
    }
    Ok(())
}

#[cfg(not(target_os = "macos"))]
fn clear_environment() -> io::Result<()> {
    // SAFETY: 呼び出し側の前提(ほかのスレッドが環境を読み書きしない)。
    if unsafe { libc::clearenv() } != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

#[cfg(target_os = "macos")]
fn clear_environment() -> io::Result<()> {
    // Mac には clearenv が無い。配列の先頭を NULL にして空にする(libc の配列は以後 setenv が作り直す)。
    // SAFETY: 呼び出し側の前提(ほかのスレッドが環境を読み書きしない)。_NSGetEnviron が指す配列の
    // 先頭の要素を書き換えるだけで、配列そのものは解放しない。
    unsafe {
        let pointer = *libc::_NSGetEnviron();
        if !pointer.is_null() {
            *pointer = std::ptr::null_mut();
        }
    }
    Ok(())
}

// ---- 確かめ ----

/// 実効の uid での読み取りの可否(bash の `test -r` と同じ `faccessat(AT_EACCESS)`)。
pub fn effective_readable(path: &[u8]) -> bool {
    effective_access(path, libc::R_OK)
}

/// 実効の uid での実行の可否(bash の `test -x`・`file_status` と同じ `faccessat(AT_EACCESS)`)。
pub fn effective_executable(path: &[u8]) -> bool {
    effective_access(path, libc::X_OK)
}

fn effective_access(path: &[u8], mode: libc::c_int) -> bool {
    let Ok(path) = CString::new(path) else {
        return false;
    };
    // SAFETY: NUL で終わるパスを渡す。
    unsafe { libc::faccessat(libc::AT_FDCWD, path.as_ptr(), mode, libc::AT_EACCESS) == 0 }
}

/// 今のスレッドの番号(`pthread_self`)。`Fatal Python error` の `Current thread` に出す値。
pub fn thread_id() -> u64 {
    // SAFETY: pthread_self は引数を取らず、失敗しない。
    #[allow(clippy::unnecessary_cast, clippy::useless_conversion)]
    let id = unsafe { libc::pthread_self() } as usize as u64;
    id
}

/// 実の uid と実効の uid。
pub fn user_ids() -> (u32, u32) {
    // SAFETY: getuid・geteuid は失敗しない。
    unsafe { (libc::getuid(), libc::geteuid()) }
}

/// fd が開いているか。
pub fn fd_is_open(fd: RawFd) -> bool {
    borrow_fd(fd).is_some()
}

/// 標準出力の fd の番号。
pub fn stdout_fd() -> RawFd {
    io::stdout().as_raw_fd()
}

// ---- 地域設定 ----

/// 旧 bash の `setlocale(LC_ALL, 値)` の結果。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Locale {
    /// 入っている(警告を出さない)。
    Found,
    /// 入っていない。`errno` は 0。
    Missing,
    /// 入っていない。この `errno` が残る(bash は `: strerror(errno)` を足す)。
    Failed(i32),
}

/// `setlocale(LC_ALL, name)`(空でない名前)の結果。Linux は glibc 2.39 の規則をファイルから読んで
/// 決める(musl の setlocale はどの名前も受け付けるので使わない)。Mac は `newlocale` で決め、
/// プロセスの地域設定を変えない。
pub fn lc_all(name: &[u8], locpath: Option<&[u8]>) -> Locale {
    locale::lc_all(name, locpath)
}

#[cfg(target_os = "macos")]
mod locale {
    use super::Locale;
    pub fn lc_all(name: &[u8], _locpath: Option<&[u8]>) -> Locale {
        let Ok(name) = std::ffi::CString::new(name) else {
            return Locale::Missing;
        };
        // SAFETY: NUL で終わる名前と null の基を渡す。結果は下で解放する。errno を 0 にしてから呼ぶ。
        let found = unsafe {
            *libc::__error() = 0;
            libc::newlocale(libc::LC_ALL_MASK, name.as_ptr(), std::ptr::null_mut())
        };
        if found.is_null() {
            match std::io::Error::last_os_error().raw_os_error() {
                Some(0) | None => Locale::Missing,
                Some(code) => Locale::Failed(code),
            }
        } else {
            // SAFETY: 上の newlocale が返した値で、以後使わない。
            unsafe { libc::freelocale(found) };
            Locale::Found
        }
    }
}

#[cfg(not(target_os = "macos"))]
mod locale {
    //! glibc 2.39 の `setlocale` の判定(`setlocale.c`・`findlocale.c`・`loadarchive.c`・
    //! `l10nflist.c`・`explodename.c`・`localealias.c`)を、ファイルを読んで再現する。
    use super::Locale;
    use std::os::unix::ffi::OsStrExt;
    use std::path::Path;

    /// CI の Ubuntu 24.04 の glibc に組み込まれた場所。
    const DEFAULT_PATH: &[u8] = b"/usr/lib/locale";
    const ARCHIVE: &str = "/usr/lib/locale/locale-archive";
    const ALIAS: &str = "/usr/share/locale/locale.alias";
    const CATEGORIES: [&str; 12] = [
        "LC_CTYPE",
        "LC_NUMERIC",
        "LC_TIME",
        "LC_COLLATE",
        "LC_MONETARY",
        "LC_MESSAGES",
        "LC_PAPER",
        "LC_NAME",
        "LC_ADDRESS",
        "LC_TELEPHONE",
        "LC_MEASUREMENT",
        "LC_IDENTIFICATION",
    ];
    const XPG_NORM_CODESET: u8 = 1;
    const XPG_CODESET: u8 = 2;
    const XPG_TERRITORY: u8 = 4;
    const XPG_MODIFIER: u8 = 8;

    pub fn lc_all(name: &[u8], locpath: Option<&[u8]>) -> Locale {
        // setlocale.c: 空でない LOCPATH は、保管庫(archive)の代わりに既定のフォルダより先に探す。
        let dirs = match locpath.filter(|p| !p.is_empty()) {
            Some(p) => {
                let mut dirs: Vec<Vec<u8>> = p
                    .split(|b| *b == b':')
                    .filter(|d| !d.is_empty())
                    .map(<[u8]>::to_vec)
                    .collect();
                dirs.push(DEFAULT_PATH.to_vec());
                Some(dirs)
            }
            None => None,
        };
        if !name.contains(&b';') {
            return match find(name, dirs.as_deref()) {
                Ok(()) => Locale::Found,
                Err(code) => code.map_or(Locale::Missing, Locale::Failed),
            };
        }
        // `CATEGORY=値;…` の形は、全部の種類を名指す必要がある。
        let mut values: [Option<&[u8]>; 12] = [None; 12];
        let mut rest = name;
        while let Some(eq) = rest.iter().position(|b| *b == b'=') {
            let key = rest.get(..eq).unwrap_or_default();
            let Some(index) = CATEGORIES.iter().position(|c| c.as_bytes() == key) else {
                return Locale::Failed(libc::EINVAL);
            };
            let value = rest.get(eq + 1..).unwrap_or_default();
            let slot = match values.get_mut(index) {
                Some(slot) => slot,
                None => return Locale::Failed(libc::EINVAL),
            };
            match value.iter().position(|b| *b == b';') {
                Some(end) => {
                    *slot = Some(value.get(..end).unwrap_or_default());
                    rest = value.get(end + 1..).unwrap_or_default();
                }
                None => {
                    *slot = Some(value);
                    break;
                }
            }
        }
        if values.iter().any(Option::is_none) {
            return Locale::Failed(libc::EINVAL);
        }
        // setlocale.c と同じく、最後の種類から読み込む。
        for value in values.iter().rev().flatten() {
            if let Err(code) = find(value, dirs.as_deref()) {
                return Locale::Failed(code.unwrap_or(libc::ENOENT));
            }
        }
        Locale::Found
    }

    /// 各種類の `_nl_find_locale`。見つからなければ `Err(None)`(errno 0)、名前が不正なら
    /// `Err(Some(EINVAL))`。
    fn find(name: &[u8], dirs: Option<&[Vec<u8>]>) -> Result<(), Option<i32>> {
        if name.is_empty() || name == b"C" || name == b"POSIX" {
            return Ok(());
        }
        if !valid(name) {
            return Err(Some(libc::EINVAL));
        }
        let (dirs, loc_name) = match dirs {
            None => {
                if in_archive(name) {
                    return Ok(());
                }
                let alias = expand_alias(name);
                if alias.as_deref().is_some_and(in_archive) {
                    return Ok(());
                }
                (
                    vec![DEFAULT_PATH.to_vec()],
                    alias.unwrap_or_else(|| name.to_vec()),
                )
            }
            Some(dirs) => (
                dirs.to_vec(),
                expand_alias(name).unwrap_or_else(|| name.to_vec()),
            ),
        };
        let candidates = l10nflist(&loc_name);
        let found = CATEGORIES.iter().all(|category| {
            dirs.iter().any(|dir| {
                candidates.iter().any(|candidate| {
                    let mut path = dir.clone();
                    path.push(b'/');
                    path.extend_from_slice(candidate);
                    path.push(b'/');
                    path.extend_from_slice(category.as_bytes());
                    category_file(&path, category)
                })
            })
        });
        if found { Ok(()) } else { Err(None) }
    }

    /// `_nl_load_locale`: 種類のファイルか、フォルダの中の `SYS_<種類>`。
    fn category_file(path: &[u8], category: &str) -> bool {
        let path = Path::new(std::ffi::OsStr::from_bytes(path));
        match std::fs::metadata(path) {
            Ok(m) if m.is_file() => std::fs::File::open(path).is_ok(),
            Ok(m) if m.is_dir() => {
                let inner = path.join(format!("SYS_{category}"));
                std::fs::metadata(&inner).is_ok_and(|m| m.is_file())
                    && std::fs::File::open(&inner).is_ok()
            }
            _ => false,
        }
    }

    /// findlocale.c の `valid_locale_name`。
    fn valid(name: &[u8]) -> bool {
        let n = name.len();
        if n > 255 || name.windows(4).any(|w| w == b"/../") || name == b".." {
            return false;
        }
        if n >= 3 && (name.starts_with(b"../") || name.ends_with(b"/..")) {
            return false;
        }
        !(name.contains(&b'/') && name.first() != Some(&b'/'))
    }

    /// l10nflist.c の `_nl_normalize_codeset`。
    pub(super) fn normalize(codeset: &[u8]) -> Vec<u8> {
        let digits_only = codeset
            .iter()
            .filter(|b| b.is_ascii_alphanumeric())
            .all(u8::is_ascii_digit);
        let mut out = if digits_only { b"iso".to_vec() } else { vec![] };
        for b in codeset {
            if b.is_ascii_alphabetic() {
                out.push(b.to_ascii_lowercase());
            } else if b.is_ascii_digit() {
                out.push(*b);
            }
        }
        out
    }

    /// explodename.c と、`_nl_make_l10nflist` が試す名前。
    pub(super) fn l10nflist(name: &[u8]) -> Vec<Vec<u8>> {
        let stop = |b: &u8| matches!(b, b'_' | b'.' | b'@');
        let lang_end = name.iter().position(stop).unwrap_or(name.len());
        if lang_end == 0 {
            return vec![name.to_vec()];
        }
        let language = name.get(..lang_end).unwrap_or_default();
        let mut cp = lang_end;
        let mut mask = 0;
        let mut territory: &[u8] = b"";
        let mut codeset: &[u8] = b"";
        let mut normalized: Vec<u8> = vec![];
        let mut modifier: &[u8] = b"";
        if name.get(cp) == Some(&b'_') {
            let start = cp + 1;
            let rest = name.get(start..).unwrap_or_default();
            cp = start
                + rest
                    .iter()
                    .position(|b| matches!(b, b'.' | b'@'))
                    .unwrap_or(rest.len());
            territory = name.get(start..cp).unwrap_or_default();
            mask |= XPG_TERRITORY;
        }
        if name.get(cp) == Some(&b'.') {
            let start = cp + 1;
            let rest = name.get(start..).unwrap_or_default();
            cp = start + rest.iter().position(|b| *b == b'@').unwrap_or(rest.len());
            codeset = name.get(start..cp).unwrap_or_default();
            mask |= XPG_CODESET;
            if !codeset.is_empty() {
                normalized = normalize(codeset);
                // ここでの strcmp は、名前の終わりまでの文字列と比べる。
                if normalized != name.get(start..).unwrap_or_default() {
                    mask |= XPG_NORM_CODESET;
                }
            }
        }
        if name.get(cp) == Some(&b'@') {
            modifier = name.get(cp + 1..).unwrap_or_default();
            if !modifier.is_empty() {
                mask |= XPG_MODIFIER;
            }
        }
        if territory.is_empty() {
            mask &= !XPG_TERRITORY;
        }
        if codeset.is_empty() {
            mask &= !XPG_CODESET;
        }
        let mut out = vec![];
        for subset in (0..=mask).rev() {
            if subset & !mask != 0 || (subset & XPG_CODESET != 0 && subset & XPG_NORM_CODESET != 0)
            {
                continue;
            }
            let mut candidate = language.to_vec();
            if subset & XPG_TERRITORY != 0 {
                candidate.push(b'_');
                candidate.extend_from_slice(territory);
            }
            if subset & XPG_CODESET != 0 {
                candidate.push(b'.');
                candidate.extend_from_slice(codeset);
            }
            if subset & XPG_NORM_CODESET != 0 {
                candidate.push(b'.');
                candidate.extend_from_slice(&normalized);
            }
            if subset & XPG_MODIFIER != 0 {
                candidate.push(b'@');
                candidate.extend_from_slice(modifier);
            }
            out.push(candidate);
        }
        out
    }

    /// loadarchive.c: 文字コード名を正規化した名前が、名前の表にあるか。
    fn in_archive(name: &[u8]) -> bool {
        let mut name = name.to_vec();
        if let Some(dot) = name.iter().position(|b| *b == b'.')
            && !matches!(name.get(dot + 1), Some(b'@') | None)
        {
            let tail = name.get(dot + 1..).unwrap_or_default();
            let end = tail
                .iter()
                .position(|b| *b == b'@')
                .map_or(name.len(), |p| dot + 1 + p);
            let normalized = normalize(name.get(dot + 1..end).unwrap_or_default());
            name = [
                name.get(..=dot).unwrap_or_default(),
                &normalized[..],
                name.get(end..).unwrap_or_default(),
            ]
            .concat();
        }
        let Ok(data) = std::fs::read(ARCHIVE) else {
            return false;
        };
        let word = |at: usize| -> Option<usize> {
            data.get(at..at + 4)
                .map(|b| u32::from_ne_bytes([b[0], b[1], b[2], b[3]]) as usize)
        };
        // struct locarhead: magic, serial, namehash_offset, namehash_used, namehash_size, …
        if word(0) != Some(0xde02_0109) {
            return false;
        }
        let (Some(offset), Some(size)) = (word(8), word(16)) else {
            return false;
        };
        (0..size).any(|i| {
            // struct namehashent: hashval, name_offset, locrec_offset。
            let entry = offset + i * 12;
            match (word(entry + 4), word(entry + 8)) {
                (Some(at), Some(record)) if at != 0 && record != 0 => data
                    .get(at..)
                    .and_then(|s| s.iter().position(|b| *b == 0).and_then(|e| s.get(..e)))
                    .is_some_and(|stored| stored == name.as_slice()),
                _ => false,
            }
        })
    }

    /// localealias.c: 1 段だけ。別名は大文字と小文字を区別しない。
    fn expand_alias(name: &[u8]) -> Option<Vec<u8>> {
        let text = std::fs::read(ALIAS).ok()?;
        for line in text.split(|b| *b == b'\n') {
            let line = trim_start(line);
            if line.is_empty() || line.first() == Some(&b'#') {
                continue;
            }
            let end = line
                .iter()
                .position(|b| b.is_ascii_whitespace())
                .unwrap_or(line.len());
            let (alias, rest) = line.split_at(end);
            let rest = trim_start(rest);
            let value_end = rest
                .iter()
                .position(|b| b.is_ascii_whitespace())
                .unwrap_or(rest.len());
            let value = rest.get(..value_end).unwrap_or_default();
            if !value.is_empty() && alias.eq_ignore_ascii_case(name) {
                return Some(value.to_vec());
            }
        }
        None
    }

    fn trim_start(s: &[u8]) -> &[u8] {
        let start = s
            .iter()
            .position(|b| !b.is_ascii_whitespace())
            .unwrap_or(s.len());
        s.get(start..).unwrap_or_default()
    }
}

// ---- `rm -rf` の再現の走査(GNU rm 9.4 の fts と同じく、親の fd から辿る) ----

/// 走査で見つけた項目の種類(`d_type`)。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum TreeKind {
    Directory,
    Other,
    Unknown,
}

/// リンクを辿らない `fstatat`・`fstat` の結果(フォルダか・device・inode)。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct TreeStat {
    pub directory: bool,
    pub dev: u64,
    pub ino: u64,
}

fn tree_errno(error: rustix::io::Errno) -> io::Error {
    io::Error::from_raw_os_error(error.raw_os_error())
}

// st_dev・st_ino の型は OS ごとに違う(Mac の st_dev は i32)。
#[allow(clippy::unnecessary_cast)]
fn tree_stat_of(stat: &rustix::fs::Stat) -> TreeStat {
    TreeStat {
        directory: rustix::fs::FileType::from_raw_mode(stat.st_mode as rustix::fs::RawMode)
            == rustix::fs::FileType::Directory,
        dev: stat.st_dev as u64,
        ino: stat.st_ino as u64,
    }
}

/// 親の fd(無ければ現在のフォルダ)から、リンクを辿らずに種類と番号を得る。
pub fn tree_lstat(parent: Option<BorrowedFd<'_>>, name: &[u8]) -> io::Result<TreeStat> {
    let flags = rustix::fs::AtFlags::SYMLINK_NOFOLLOW;
    let stat = match parent {
        Some(fd) => rustix::fs::statat(fd, name, flags),
        None => rustix::fs::statat(rustix::fs::CWD, name, flags),
    }
    .map_err(tree_errno)?;
    Ok(tree_stat_of(&stat))
}

/// 開いたフォルダの種類と番号。
pub fn tree_fstat(fd: BorrowedFd<'_>) -> io::Result<TreeStat> {
    rustix::fs::fstat(fd)
        .map(|stat| tree_stat_of(&stat))
        .map_err(tree_errno)
}

/// 親の fd(無ければ現在のフォルダ)から、リンクを辿らずにフォルダを開く
/// (`O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC`)。
pub fn tree_open_dir(parent: Option<BorrowedFd<'_>>, name: &[u8]) -> io::Result<OwnedFd> {
    let flags = rustix::fs::OFlags::RDONLY
        | rustix::fs::OFlags::DIRECTORY
        | rustix::fs::OFlags::NOFOLLOW
        | rustix::fs::OFlags::CLOEXEC;
    let mode = rustix::fs::Mode::empty();
    match parent {
        Some(fd) => rustix::fs::openat(fd, name, flags, mode),
        None => rustix::fs::openat(rustix::fs::CWD, name, flags, mode),
    }
    .map_err(tree_errno)
}

/// 開いたフォルダの中身を、`readdir` の順に全部読む(`.` と `..` は除く)。開き直さずに、fd を複製して
/// 読む(`Dir::read_from` は `openat(fd, ".")` で開き直すので、読めるが検索できないフォルダ〈mode 400・600〉で
/// 失敗する。GNU rm の fts は開いた fd のまま読む)。複製は元の fd と読む位置を分け合うが、元の fd は
/// `fstatat`・`unlinkat` にしか使わない。
pub fn tree_list(fd: BorrowedFd<'_>) -> io::Result<Vec<(Vec<u8>, TreeKind)>> {
    let copy = fd.try_clone_to_owned()?;
    let dir = rustix::fs::Dir::new(copy).map_err(tree_errno)?;
    let mut out = Vec::new();
    for entry in dir {
        let entry = entry.map_err(tree_errno)?;
        let name = entry.file_name().to_bytes();
        if name == b"." || name == b".." {
            continue;
        }
        let kind = match entry.file_type() {
            rustix::fs::FileType::Directory => TreeKind::Directory,
            rustix::fs::FileType::Unknown => TreeKind::Unknown,
            _ => TreeKind::Other,
        };
        out.push((name.to_vec(), kind));
    }
    Ok(out)
}

/// 親の fd(無ければ現在のフォルダ)から消す(`unlinkat`。`directory` なら `AT_REMOVEDIR`)。
pub fn tree_unlink(parent: Option<BorrowedFd<'_>>, name: &[u8], directory: bool) -> io::Result<()> {
    let flags = if directory {
        rustix::fs::AtFlags::REMOVEDIR
    } else {
        rustix::fs::AtFlags::empty()
    };
    match parent {
        Some(fd) => rustix::fs::unlinkat(fd, name, flags),
        None => rustix::fs::unlinkat(rustix::fs::CWD, name, flags),
    }
    .map_err(tree_errno)
}

// ---- S3I-B: take の子の起動(bash 5.2.21 の子と同じ形) ----
//
// - 子は `fork` と `execve` で起動する(`std::process::Command` は子の止めを空にし、0〜2 番を決めるため
//   使わない)。fork の前に、子が使う物(argv・環境・文・sigaction)を全部用意し、子の中では確保しない。
// - 子の中では、親が処理を置いた信号を既定へ戻し、止めを「fork の前の止めから SIGCHLD を外したもの」に
//   して(bash 5.2.21 は起動時に SIGCHLD の止めを外し、子はその止めを継ぐ。実測)、fd を割り当て、`execve`
//   する。起動時に無視だった信号は、親が処理を置かないので無視のまま渡る(実測)。
// - 親の fd は、Rust が開いた物には CLOEXEC が付く(std と下の関数)。呼出元から受け継いだ fd は子へ渡る
//   (bash の子と同じ。実測)。

/// errno ごとの文(子の中で確保しないように、fork の前に作る)。
#[derive(Clone, Debug, Default)]
pub struct ErrnoText {
    /// (errno, 文)。文は改行で終わる。
    pub table: Vec<(i32, Vec<u8>)>,
    /// 表に無い errno の文。
    pub other: Vec<u8>,
}

impl ErrnoText {
    fn find(&self, errno: i32) -> &[u8] {
        for (number, text) in &self.table {
            if *number == errno {
                return text;
            }
        }
        &self.other
    }
}

/// 子の fd の割り当て(書いた順に行う)。
#[derive(Debug)]
pub enum ChildFd {
    /// 親の fd を子の `to` へ複製する(同じ番号なら CLOEXEC を外す)。
    Dup { from: RawFd, to: RawFd },
    /// 子の中で開いて `to` へ移す(裏のサブシェルが開く FIFO の書き口)。開けなければ、`failure` の文を
    /// その時の fd 2 へ書き、終了値 1 で終わる(bash のリダイレクトの失敗)。
    Open {
        path: CString,
        flags: i32,
        mode: u32,
        to: RawFd,
        failure: ErrnoText,
    },
    /// 子の中のリダイレクトが失敗した(差し込み点で起こした失敗)。`text` をその時の fd 2 へ書き、終了値 1 で
    /// 終わる。
    Fail { text: Vec<u8> },
}

/// 子の起動の指定。
#[derive(Debug)]
pub struct ChildSpec {
    /// `execve` に渡すパス(無ければ `not_found` の文を書いて 127)。
    pub program: Option<CString>,
    pub argv: Vec<CString>,
    pub env: Vec<CString>,
    pub fds: Vec<ChildFd>,
    /// `execve` の失敗の (errno, 文, 終了値)。
    pub exec_failure: Vec<(i32, Vec<u8>, i32)>,
    /// 表に無い errno の (文, 終了値)。
    pub exec_other: (Vec<u8>, i32),
    /// `program` が無いときの文(`command not found`)。
    pub not_found: Vec<u8>,
    /// 子で既定へ戻す信号(親が処理を置いた信号)。
    pub reset: Vec<i32>,
}

/// 子の終わり方。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ChildStatus {
    Exited(i32),
    Signaled(i32),
}

impl ChildStatus {
    /// bash の `$?`(信号なら 128 + 番号)。
    pub fn code(self) -> i32 {
        match self {
            Self::Exited(code) => code,
            Self::Signaled(signal) => 128 + signal,
        }
    }
}

/// 子の中で書く(全部書けるか失敗するまで。確保しない)。
fn child_write(fd: libc::c_int, data: &[u8]) {
    let mut done = 0usize;
    while done < data.len() {
        let rest = data.get(done..).unwrap_or_default();
        // SAFETY: 有効な領域と長さを渡す。fork の後の子でも async-signal-safe。
        let n = unsafe { libc::write(fd, rest.as_ptr().cast(), rest.len()) };
        if n <= 0 {
            if n < 0 && io::Error::last_os_error().raw_os_error() == Some(libc::EINTR) {
                continue;
            }
            return;
        }
        done += n as usize;
    }
}

fn child_errno() -> i32 {
    io::Error::last_os_error()
        .raw_os_error()
        .unwrap_or(libc::EIO)
}

/// fork の後の子の処理。戻らない。
///
/// # Safety
/// fork の直後の子からだけ呼ぶ。`argv`・`envp` は NULL で終わる有効な配列。
unsafe fn child_main(
    spec: &ChildSpec,
    argv: &[*const libc::c_char],
    envp: &[*const libc::c_char],
    default_action: &libc::sigaction,
    mask: &libc::sigset_t,
) -> ! {
    for &signal in &spec.reset {
        // SAFETY: fork の前に作った有効な sigaction を渡す。
        unsafe { libc::sigaction(signal, default_action, std::ptr::null_mut()) };
    }
    // SAFETY: fork の前に作った有効な sigset_t を渡す。
    unsafe { libc::sigprocmask(libc::SIG_SETMASK, mask, std::ptr::null_mut()) };
    // SAFETY: fork の直後の子。
    unsafe { child_fds(&spec.fds) };
    let Some(program) = spec.program.as_ref() else {
        child_write(2, &spec.not_found);
        // SAFETY: 子を終える。
        unsafe { libc::_exit(127) };
    };
    // SAFETY: NUL で終わるパスと、NULL で終わる配列を渡す。
    unsafe { libc::execve(program.as_ptr(), argv.as_ptr(), envp.as_ptr()) };
    let errno = child_errno();
    let mut text: &[u8] = &spec.exec_other.0;
    let mut code = spec.exec_other.1;
    for (number, message, exit) in &spec.exec_failure {
        if *number == errno {
            text = message;
            code = *exit;
            break;
        }
    }
    child_write(2, text);
    // SAFETY: 子を終える。
    unsafe { libc::_exit(code) }
}

/// 子を起動する(bash の子と同じ形)。戻り値は子の pid。
pub fn spawn_child(spec: &ChildSpec) -> io::Result<i32> {
    let mut argv: Vec<*const libc::c_char> = spec.argv.iter().map(|a| a.as_ptr()).collect();
    argv.push(std::ptr::null());
    let mut envp: Vec<*const libc::c_char> = spec.env.iter().map(|e| e.as_ptr()).collect();
    envp.push(std::ptr::null());
    // SAFETY: sigaction を 0 で埋め、既定の扱いにする。
    let mut default_action: libc::sigaction = unsafe { std::mem::zeroed() };
    default_action.sa_sigaction = libc::SIG_DFL;
    // SAFETY: 有効な sigset_t を渡す。
    unsafe { libc::sigemptyset(&mut default_action.sa_mask) };
    // 全部を止めて fork し(子が親の処理を走らせないように)、親はすぐ戻す。
    // SAFETY: sigset_t を 0 で埋めて全部を入れる。
    let mut all: libc::sigset_t = unsafe { std::mem::zeroed() };
    // SAFETY: sigset_t を 0 で埋める。
    let mut old: libc::sigset_t = unsafe { std::mem::zeroed() };
    // SAFETY: 有効な sigset_t を渡す。
    unsafe { libc::sigfillset(&mut all) };
    // SAFETY: 有効な sigset_t を渡し、古い止めを受け取る。
    let code = unsafe { libc::pthread_sigmask(libc::SIG_SETMASK, &all, &mut old) };
    if code != 0 {
        return Err(io::Error::from_raw_os_error(code));
    }
    let mut child_mask = old;
    // SAFETY: 有効な sigset_t を渡す。
    unsafe { libc::sigdelset(&mut child_mask, libc::SIGCHLD) };
    // SAFETY: 子は child_main だけを走らせ、確保しない(上で全部用意した)。
    let pid = unsafe { libc::fork() };
    if pid == 0 {
        // SAFETY: fork の直後の子。配列は NULL で終わる。
        unsafe { child_main(spec, &argv, &envp, &default_action, &child_mask) };
    }
    let error = io::Error::last_os_error();
    // SAFETY: 上で受け取った古い止めへ戻す。
    unsafe { libc::pthread_sigmask(libc::SIG_SETMASK, &old, std::ptr::null_mut()) };
    if pid < 0 {
        return Err(error);
    }
    Ok(pid)
}

/// `O_WRONLY|O_CREAT|O_TRUNC`(bash の `>` のリダイレクト。子が開く FIFO の書き口)。
pub fn open_flags_write_truncate() -> i32 {
    libc::O_WRONLY | libc::O_CREAT | libc::O_TRUNC
}

/// env を通す起動の指定(子の中で glibc の `execvp` と同じ順に候補を試す)。
#[derive(Debug)]
pub struct ExecvpSpec {
    pub argv: Vec<CString>,
    pub env: Vec<CString>,
    pub fds: Vec<ChildFd>,
    /// 試すパスの並び。
    pub candidates: Vec<CString>,
    pub reset: Vec<i32>,
}

/// env を通す起動。見つからなければ env と同じく 127(`EACCES` などは 126)で終わる(env の文は
/// どの地点も `2>/dev/null` なので書かない)。
pub fn spawn_execvp(spec: &ExecvpSpec) -> io::Result<i32> {
    let child = ChildSpec {
        program: None,
        argv: spec.argv.clone(),
        env: spec.env.clone(),
        fds: Vec::new(),
        exec_failure: Vec::new(),
        exec_other: (Vec::new(), 126),
        not_found: Vec::new(),
        reset: spec.reset.clone(),
    };
    let mut argv: Vec<*const libc::c_char> = child.argv.iter().map(|a| a.as_ptr()).collect();
    argv.push(std::ptr::null());
    let mut envp: Vec<*const libc::c_char> = child.env.iter().map(|e| e.as_ptr()).collect();
    envp.push(std::ptr::null());
    // SAFETY: sigaction を 0 で埋め、既定の扱いにする。
    let mut default_action: libc::sigaction = unsafe { std::mem::zeroed() };
    default_action.sa_sigaction = libc::SIG_DFL;
    // SAFETY: 有効な sigset_t を渡す。
    unsafe { libc::sigemptyset(&mut default_action.sa_mask) };
    // SAFETY: sigset_t を 0 で埋める。
    let mut all: libc::sigset_t = unsafe { std::mem::zeroed() };
    // SAFETY: sigset_t を 0 で埋める。
    let mut old: libc::sigset_t = unsafe { std::mem::zeroed() };
    // SAFETY: 有効な sigset_t を渡す。
    unsafe { libc::sigfillset(&mut all) };
    // SAFETY: 有効な sigset_t を渡し、古い止めを受け取る。
    let code = unsafe { libc::pthread_sigmask(libc::SIG_SETMASK, &all, &mut old) };
    if code != 0 {
        return Err(io::Error::from_raw_os_error(code));
    }
    let mut child_mask = old;
    // SAFETY: 有効な sigset_t を渡す。
    unsafe { libc::sigdelset(&mut child_mask, libc::SIGCHLD) };
    // SAFETY: 子は下の処理だけを走らせ、確保しない(上で全部用意した)。
    let pid = unsafe { libc::fork() };
    if pid == 0 {
        for &signal in &child.reset {
            // SAFETY: fork の前に作った有効な sigaction を渡す。
            unsafe { libc::sigaction(signal, &default_action, std::ptr::null_mut()) };
        }
        // SAFETY: fork の前に作った有効な sigset_t を渡す。
        unsafe { libc::sigprocmask(libc::SIG_SETMASK, &child_mask, std::ptr::null_mut()) };
        // SAFETY: fork の直後の子。
        unsafe { child_fds(&spec.fds) };
        let mut got_eacces = false;
        for candidate in &spec.candidates {
            // SAFETY: NUL で終わるパスと、NULL で終わる配列を渡す。
            unsafe { libc::execve(candidate.as_ptr(), argv.as_ptr(), envp.as_ptr()) };
            match child_errno() {
                libc::EACCES => got_eacces = true,
                libc::ENOENT | libc::ESTALE | libc::ENOTDIR | libc::ENODEV | libc::ETIMEDOUT => {}
                errno => {
                    let code = if errno == libc::ENOENT { 127 } else { 126 };
                    // SAFETY: 子を終える。
                    unsafe { libc::_exit(code) };
                }
            }
        }
        // SAFETY: 子を終える。
        unsafe { libc::_exit(if got_eacces { 126 } else { 127 }) };
    }
    let error = io::Error::last_os_error();
    // SAFETY: 上で受け取った古い止めへ戻す。
    unsafe { libc::pthread_sigmask(libc::SIG_SETMASK, &old, std::ptr::null_mut()) };
    if pid < 0 {
        return Err(error);
    }
    Ok(pid)
}

/// 起動する子の `SIGCHLD` を無視にするか(`wait_for_children` が決める)。
static CHILD_IGNORES_SIGCHLD: AtomicBool = AtomicBool::new(false);

/// bash 5.2.21 は起動時に自分の `SIGCHLD` の処理を置くので、無視を引き継いでも子の終わりを待てる。子には
/// 引き継いだ無視が渡る(実測)。無視のままだと `waitpid` は `ECHILD` になるので、自分は既定に戻す。
pub fn wait_for_children() -> io::Result<()> {
    if disposition(SIGCHLD)? == Disposition::Ignore {
        set_disposition(SIGCHLD, Disposition::Default)?;
        CHILD_IGNORES_SIGCHLD.store(true, Ordering::SeqCst);
    }
    Ok(())
}

/// 子の fd の割り当て(child_main と spawn_execvp で共通)。`SIGCHLD` の無視もここで戻す。
///
/// # Safety
/// fork の直後の子からだけ呼ぶ。
unsafe fn child_fds(fds: &[ChildFd]) {
    if CHILD_IGNORES_SIGCHLD.load(Ordering::SeqCst) {
        // SAFETY: 番号と扱いだけを渡す(async-signal-safe)。
        unsafe { libc::signal(libc::SIGCHLD, libc::SIG_IGN) };
    }
    for item in fds {
        match item {
            ChildFd::Dup { from, to } => {
                if from == to {
                    // SAFETY: 整数だけを使う。
                    let flags = unsafe { libc::fcntl(*from, libc::F_GETFD) };
                    if flags >= 0 {
                        // SAFETY: 整数だけを使う。
                        unsafe { libc::fcntl(*from, libc::F_SETFD, flags & !libc::FD_CLOEXEC) };
                    }
                } else {
                    // SAFETY: 整数だけを使う。
                    unsafe { libc::dup2(*from, *to) };
                }
            }
            ChildFd::Open {
                path,
                flags,
                mode,
                to,
                failure,
            } => {
                let fd = loop {
                    // SAFETY: NUL で終わるパスを渡す。
                    let fd = unsafe { libc::open(path.as_ptr(), *flags, *mode as libc::c_uint) };
                    if fd < 0 && child_errno() == libc::EINTR {
                        continue;
                    }
                    break fd;
                };
                if fd < 0 {
                    let errno = child_errno();
                    child_write(2, failure.find(errno));
                    // SAFETY: 子を終える。
                    unsafe { libc::_exit(1) };
                }
                if fd != *to {
                    // SAFETY: 整数だけを使う。
                    unsafe {
                        libc::dup2(fd, *to);
                        libc::close(fd);
                    }
                }
            }
            ChildFd::Fail { text } => {
                child_write(2, text);
                // SAFETY: 子を終える。
                unsafe { libc::_exit(1) };
            }
        }
    }
}

/// fd を 10 番以上へ CLOEXEC で複製する(bash がリダイレクトの前に元の fd を控える `F_DUPFD`)。
/// 開いていなければ `Ok(None)`。
pub fn save_fd(fd: RawFd) -> io::Result<Option<OwnedFd>> {
    // SAFETY: 整数だけを使う。
    let copy = unsafe { libc::fcntl(fd, libc::F_DUPFD_CLOEXEC, 10) };
    if copy < 0 {
        let error = io::Error::last_os_error();
        if error.raw_os_error() == Some(libc::EBADF) {
            return Ok(None);
        }
        return Err(error);
    }
    // SAFETY: 複製したばかりの fd の持ち主になる。
    Ok(Some(unsafe {
        <OwnedFd as std::os::fd::FromRawFd>::from_raw_fd(copy)
    }))
}

/// 自分で開いた fd を 10 番以上へ移す(低い番号を、bash と同じく呼出元の番号とリダイレクトに空ける)。
pub fn move_high(fd: OwnedFd) -> io::Result<OwnedFd> {
    if fd.as_raw_fd() >= 10 {
        return Ok(fd);
    }
    match save_fd(fd.as_raw_fd())? {
        Some(moved) => Ok(moved),
        None => Err(io::Error::from_raw_os_error(libc::EBADF)),
    }
}

/// `dup2(src, dst)`(bash のリダイレクト。dst に CLOEXEC は付かない)。
/// bash のリダイレクトと同じ fd の置き方。開いた fd が `target` と同じ番号なら、移さず閉じず、close-on-exec
/// だけを外す(dup2 で移したときと同じ扱い)。違う番号なら dup2 で移して、開いた fd を閉じる。
pub fn install_fd(fd: OwnedFd, target: RawFd) -> io::Result<()> {
    use std::os::fd::IntoRawFd;
    let raw = fd.as_raw_fd();
    if raw == target {
        // SAFETY: 整数だけを使う。
        let flags = unsafe { libc::fcntl(raw, libc::F_GETFD) };
        if flags < 0 {
            return Err(io::Error::last_os_error());
        }
        // SAFETY: 整数だけを使う。
        if unsafe { libc::fcntl(raw, libc::F_SETFD, flags & !libc::FD_CLOEXEC) } < 0 {
            return Err(io::Error::last_os_error());
        }
        let _ = fd.into_raw_fd();
        return Ok(());
    }
    dup_onto(raw, target)?;
    drop(fd);
    Ok(())
}

pub fn dup_onto(src: RawFd, dst: RawFd) -> io::Result<()> {
    // SAFETY: 整数だけを使う。
    if unsafe { libc::dup2(src, dst) } < 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

/// fd を閉じる(`exec 6<&-`)。
pub fn close_raw(fd: RawFd) {
    // SAFETY: 整数だけを使う。閉じた番号を Rust の持ち物として使わない。
    unsafe { libc::close(fd) };
}

/// `waitpid` を 1 回(`EINTR` はそのまま返す。待ち直すかは呼び出し側が決める)。
pub fn wait_child(pid: i32) -> io::Result<ChildStatus> {
    let mut status: libc::c_int = 0;
    // SAFETY: 有効な受け取り先を渡す。
    let found = unsafe { libc::waitpid(pid, &mut status, 0) };
    if found < 0 {
        return Err(io::Error::last_os_error());
    }
    if libc::WIFSIGNALED(status) {
        return Ok(ChildStatus::Signaled(libc::WTERMSIG(status)));
    }
    Ok(ChildStatus::Exited(libc::WEXITSTATUS(status)))
}

/// 子へ信号を送る(上限つきの読み取りで、読み口を開けない失敗の経路だけが使う。旧版の `kill "$writer"`)。
pub fn send_signal(pid: i32, signal: i32) -> io::Result<()> {
    // SAFETY: 整数だけを使う。
    if unsafe { libc::kill(pid, signal) } != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

/// `mkfifo`(2)(std に無い)。
pub fn make_fifo(path: &[u8], mode: u32) -> io::Result<()> {
    let path = CString::new(path).map_err(|_| io::Error::from_raw_os_error(libc::EINVAL))?;
    // SAFETY: NUL で終わるパスを渡す。
    if unsafe { libc::mkfifo(path.as_ptr(), mode as libc::mode_t) } != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

/// 読み取り専用で開く(FIFO なら書き手が開くまで待つ。`EINTR` はそのまま返す)。CLOEXEC を付ける。
pub fn open_read(path: &[u8]) -> io::Result<OwnedFd> {
    let path = CString::new(path).map_err(|_| io::Error::from_raw_os_error(libc::EINVAL))?;
    // SAFETY: NUL で終わるパスを渡す。
    let fd = unsafe { libc::open(path.as_ptr(), libc::O_RDONLY | libc::O_CLOEXEC) };
    if fd < 0 {
        return Err(io::Error::last_os_error());
    }
    // SAFETY: 開いたばかりの fd の持ち主になる。
    Ok(unsafe { <OwnedFd as std::os::fd::FromRawFd>::from_raw_fd(fd) })
}

/// bash のリダイレクトと同じ flags と mode 0666 で開く(CLOEXEC を付ける。子へは Dup で渡す)。
/// `EINTR` は開き直す(通常のファイルは割り込まれない)。
pub fn open_redirect(path: &[u8], kind: Redirect) -> io::Result<OwnedFd> {
    let path = CString::new(path).map_err(|_| io::Error::from_raw_os_error(libc::EINVAL))?;
    let flags = match kind {
        Redirect::Read => libc::O_RDONLY,
        Redirect::Write => libc::O_WRONLY | libc::O_CREAT | libc::O_TRUNC,
        Redirect::Append => libc::O_WRONLY | libc::O_CREAT | libc::O_APPEND,
    } | libc::O_CLOEXEC;
    loop {
        // SAFETY: NUL で終わるパスを渡す。
        let fd = unsafe { libc::open(path.as_ptr(), flags, 0o666 as libc::c_uint) };
        if fd < 0 {
            let error = io::Error::last_os_error();
            if error.raw_os_error() == Some(libc::EINTR) {
                continue;
            }
            return Err(error);
        }
        // SAFETY: 開いたばかりの fd の持ち主になる。
        return Ok(unsafe { <OwnedFd as std::os::fd::FromRawFd>::from_raw_fd(fd) });
    }
}

/// リダイレクトの種類(`<`・`>`・`>>`)。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Redirect {
    Read,
    Write,
    Append,
}

/// 子の書き口を受ける CLOEXEC のパイプ(読み口, 書き口)。
pub fn pipe_cloexec() -> io::Result<(OwnedFd, OwnedFd)> {
    let mut fds = [0 as libc::c_int; 2];
    #[cfg(target_os = "linux")]
    {
        // SAFETY: 2 個の int の領域を渡す。
        if unsafe { libc::pipe2(fds.as_mut_ptr(), libc::O_CLOEXEC) } != 0 {
            return Err(io::Error::last_os_error());
        }
    }
    #[cfg(not(target_os = "linux"))]
    {
        // SAFETY: 2 個の int の領域を渡す。
        if unsafe { libc::pipe(fds.as_mut_ptr()) } != 0 {
            return Err(io::Error::last_os_error());
        }
        for fd in fds {
            // SAFETY: 整数だけを使う。
            unsafe { libc::fcntl(fd, libc::F_SETFD, libc::FD_CLOEXEC) };
        }
    }
    // SAFETY: 開いたばかりの 2 つの fd の持ち主になる。
    unsafe {
        Ok((
            <OwnedFd as std::os::fd::FromRawFd>::from_raw_fd(fds[0]),
            <OwnedFd as std::os::fd::FromRawFd>::from_raw_fd(fds[1]),
        ))
    }
}

/// 1 回の `read`(`EINTR` はそのまま返す)。
pub fn read_once(fd: BorrowedFd<'_>, buffer: &mut [u8]) -> io::Result<usize> {
    rustix::io::read(fd, buffer).map_err(|error| io::Error::from_raw_os_error(error.raw_os_error()))
}

/// FIFO の読み口。待つのは `select` だけで行い、`read` の中では待たない(#589)。
///
/// macOS では、`read` の中で待つと、書き手が閉じても戻らないことがある(実機で再現した)。原因は、公開ソースから次の
/// とおりと推測する。カーネルの `soreceive` は、待つ直前に相手のソケットへ知らせる間、自分のロックを手放すことがある。
/// その間に最後の書き手が閉じると、終わりの印は付くが誰も起こされず、`read` は永久に待つ。`select` は、終わりの印と
/// データの有無を、待つ人の登録と同じロックの中で見るので、この間が無い。`poll` は使わない(macOS の FIFO では、
/// データの数だけを見て、書き手が閉じたことを知らせない)。
///
/// 終わりを 1 度読んだ後は、もう読まない。macOS は 0 バイトを返した後に終わりの印を消すので、次の `select` は
/// 待ち続ける。書き手が 1 回だけ開く FIFO に使う。
#[derive(Debug)]
pub struct FifoReader {
    fd: RawFd,
    ended: bool,
}

impl FifoReader {
    /// `fd` は持たない(閉じるのは呼出元)。
    pub fn new(fd: RawFd) -> Self {
        Self { fd, ended: false }
    }

    /// 1 回読む(終わりなら 0。`EINTR` はそのまま返す)。
    pub fn read_once(&mut self, buffer: &mut [u8]) -> io::Result<usize> {
        if self.ended || buffer.is_empty() {
            return Ok(0);
        }
        wait_readable(self.fd)?;
        let fd = borrow_fd(self.fd).ok_or_else(|| io::Error::from_raw_os_error(libc::EBADF))?;
        let n = read_once(fd, buffer)?;
        self.ended = n == 0;
        Ok(n)
    }
}

/// `select` で扱える番号か(0 以上 `FD_SETSIZE` 未満)。
pub(crate) fn selectable(fd: RawFd) -> bool {
    usize::try_from(fd).is_ok_and(|fd| fd < libc::FD_SETSIZE)
}

/// 読めるか終わるまで `select` で待つ(期限なし。`EINTR` はそのまま返す)。
pub(crate) fn wait_readable(fd: RawFd) -> io::Result<()> {
    if !selectable(fd) {
        return Err(io::Error::from_raw_os_error(libc::EBADF));
    }
    // SAFETY: fd_set を 0 で埋めて初期化し、範囲を確かめた fd だけを入れる。期限には NULL を渡す。
    let ready = unsafe {
        let mut set: libc::fd_set = std::mem::zeroed();
        libc::FD_ZERO(&mut set);
        libc::FD_SET(fd, &mut set);
        libc::select(
            fd + 1,
            &mut set,
            std::ptr::null_mut(),
            std::ptr::null_mut(),
            std::ptr::null_mut(),
        )
    };
    if ready < 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

/// fd の位置を決める(`lseek(SEEK_SET)`)。
pub fn seek_to(fd: BorrowedFd<'_>, offset: u64) -> io::Result<()> {
    rustix::fs::seek(fd, rustix::fs::SeekFrom::Start(offset))
        .map(|_| ())
        .map_err(|error| io::Error::from_raw_os_error(error.raw_os_error()))
}

/// 今の止め(1〜64 の番号のうち止めているもの)。
pub fn blocked_signal_numbers() -> io::Result<Vec<i32>> {
    // SAFETY: sigset_t を 0 で埋め、今の mask だけを受け取る。
    unsafe {
        let mut set: libc::sigset_t = std::mem::zeroed();
        let code = libc::pthread_sigmask(libc::SIG_BLOCK, std::ptr::null(), &mut set);
        if code != 0 {
            return Err(io::Error::from_raw_os_error(code));
        }
        let mut out = Vec::new();
        for number in 1..65 {
            if libc::sigismember(&set, number) == 1 {
                out.push(number);
            }
        }
        Ok(out)
    }
}

/// `link`(2)(フラグなしの `linkat`。名前が在れば何も作らずに失敗する)。
pub fn hard_link(from: &[u8], to: &[u8]) -> io::Result<()> {
    rustix::fs::linkat(
        rustix::fs::CWD,
        from,
        rustix::fs::CWD,
        to,
        rustix::fs::AtFlags::empty(),
    )
    .map_err(|error| io::Error::from_raw_os_error(error.raw_os_error()))
}

#[cfg(test)]
mod tests {
    //! 信号・環境・fd 0 を変える検査は、このテスト実行物を子として起動し、その中だけで行う。
    use super::*;
    use std::os::unix::ffi::OsStrExt;
    use std::process::Command;

    const CHILD: &str = "S3IA_PLATFORM_CHILD";

    fn in_child(name: &str, env: Option<&[&str]>) -> bool {
        if std::env::var(CHILD).as_deref() == Ok(name) {
            return true;
        }
        let binary = std::env::current_exe().expect("test binary");
        let filter = format!("implement_guard::tests::{name}");
        let tail = [
            filter.as_str(),
            "--exact",
            "--nocapture",
            "--test-threads=1",
        ];
        let mut command = match env {
            Some(entries) => {
                let mut command = Command::new("/usr/bin/env");
                command.arg("-i");
                command.args(entries);
                command.arg(format!("{CHILD}={name}"));
                command.arg(&binary);
                command
            }
            None => {
                let mut command = Command::new(&binary);
                command.env(CHILD, name);
                command
            }
        };
        command.args(tail);
        let output = command.output().expect("run child test");
        let stdout = String::from_utf8_lossy(&output.stdout);
        assert!(
            output.status.success() && stdout.contains("CHILD-OK"),
            "{name}: {stdout}\n{}",
            String::from_utf8_lossy(&output.stderr)
        );
        false
    }

    fn sigaction_of(number: libc::c_int) -> libc::sigaction {
        // SAFETY: 受け取り先を 0 で埋め、現在の設定だけを読む。
        let mut old: libc::sigaction = unsafe { std::mem::zeroed() };
        // SAFETY: 新しい設定を渡さず、古い設定を受け取る。
        assert_eq!(
            unsafe { libc::sigaction(number, std::ptr::null(), &mut old) },
            0
        );
        old
    }

    #[test]
    fn traps_record_without_restart_and_dispositions_return() {
        if !in_child("traps_record_without_restart_and_dispositions_return", None) {
            return;
        }
        clear_traps();
        for number in TRAP_SIGNALS {
            install_trap(number).unwrap();
            let action = sigaction_of(number);
            assert_ne!(action.sa_sigaction, libc::SIG_DFL);
            assert_ne!(action.sa_sigaction, libc::SIG_IGN);
            assert_eq!(action.sa_flags & libc::SA_RESTART, 0);
        }
        assert_eq!(pending_traps(), 0);
        // SAFETY: 自分へ信号を送る(処理は記録するだけ)。
        unsafe { libc::raise(libc::SIGHUP) };
        // SAFETY: 同上。
        unsafe { libc::raise(libc::SIGTERM) };
        assert_eq!(pending_traps(), (1 << SIGHUP) | (1 << SIGTERM));
        assert_eq!(first_trap(), Some(SIGHUP));
        clear_traps();
        assert_eq!(pending_traps(), 0);
        assert_eq!(first_trap(), None);
        simulate_trap(SIGINT);
        assert_eq!(pending_traps(), 1 << SIGINT);
        for number in TRAP_SIGNALS {
            set_disposition(number, Disposition::Ignore).unwrap();
            assert_eq!(disposition(number).unwrap(), Disposition::Ignore);
            set_disposition(number, Disposition::Default).unwrap();
            assert_eq!(disposition(number).unwrap(), Disposition::Default);
        }
        // SIGCHLD: 止めだけを外し、無視は残す。
        // SAFETY: この子のテスト実行物の中だけの設定。
        unsafe {
            libc::signal(libc::SIGCHLD, libc::SIG_IGN);
            let mut set: libc::sigset_t = std::mem::zeroed();
            libc::sigemptyset(&mut set);
            libc::sigaddset(&mut set, libc::SIGCHLD);
            libc::sigaddset(&mut set, libc::SIGUSR1);
            libc::pthread_sigmask(libc::SIG_BLOCK, &set, std::ptr::null_mut());
        }
        assert_ne!(blocked_signals().unwrap() & (1 << SIGCHLD), 0);
        unblock_child_signal().unwrap();
        assert_eq!(disposition(SIGCHLD).unwrap(), Disposition::Ignore);
        let blocked = blocked_signals().unwrap();
        assert_eq!(blocked & (1 << SIGCHLD), 0);
        assert_ne!(blocked & (1 << libc::SIGUSR1), 0);
        println!("CHILD-OK");
    }

    #[test]
    fn pipe_record_follows_inherited_disposition() {
        // 子は SIGPIPE を無視して起動する(env(1) は受け継いだ無視を保つ)。記録の関数を直接呼ぶ。
        if !in_child("pipe_record_follows_inherited_disposition", None) {
            return;
        }
        assert_eq!(inherited_pipe(), None);
        set_disposition(SIGPIPE, Disposition::Default).unwrap();
        remember_startup_state();
        assert_eq!(inherited_pipe(), Some(Disposition::Default));
        set_disposition(SIGPIPE, Disposition::Ignore).unwrap();
        remember_startup_state();
        assert_eq!(inherited_pipe(), Some(Disposition::Ignore));
        println!("CHILD-OK");
    }

    fn environment_now() -> Vec<Vec<u8>> {
        raw_environment()
            .into_iter()
            .filter(|entry| !entry.starts_with(CHILD.as_bytes()))
            .collect()
    }

    #[test]
    fn environment_is_replaced_as_a_whole() {
        if !in_child(
            "environment_is_replaced_as_a_whole",
            Some(&["A=1", "a-b=2", "A=3", "Z=4"]),
        ) {
            return;
        }
        // env(1) は同じ名前を setenv で置き換える(並びは最初の位置)。
        assert_eq!(
            environment_now(),
            [&b"A=3"[..], b"a-b=2", b"Z=4"]
                .iter()
                .map(|e| e.to_vec())
                .collect::<Vec<_>>()
        );
        replace_environment(&[
            b"B=x".to_vec(),
            b"no-equal".to_vec(),
            b"=empty-name".to_vec(),
            b"c-d=y=z".to_vec(),
            b"E=".to_vec(),
        ])
        .unwrap();
        let mut now = raw_environment();
        now.sort();
        assert_eq!(
            now,
            [&b"B=x"[..], b"E=", b"c-d=y=z"]
                .iter()
                .map(|e| e.to_vec())
                .collect::<Vec<_>>()
        );
        // 子へ渡る環境も同じ。
        let output = Command::new("/usr/bin/env").output().unwrap();
        let mut child: Vec<&[u8]> = output
            .stdout
            .split(|b| *b == b'\n')
            .filter(|l| !l.is_empty())
            .collect();
        child.sort();
        assert_eq!(child, [&b"B=x"[..], b"E=", b"c-d=y=z"]);
        println!("CHILD-OK");
    }

    #[test]
    fn stdin_moves_to_dev_null_and_umask() {
        if !in_child("stdin_moves_to_dev_null_and_umask", None) {
            return;
        }
        redirect_stdin_to_dev_null().unwrap();
        // fd 0 が /dev/null を指す(`/proc` と `/dev/fd` の見え方は OS で違うので、fd 0 そのものを fstat して、
        // /dev/null の stat と種類・rdev・ino・dev を比べる)。
        use std::os::fd::AsFd;
        let stdin = rustix::fs::fstat(std::io::stdin().as_fd()).unwrap();
        let null = rustix::fs::stat("/dev/null").unwrap();
        assert_eq!(
            rustix::fs::FileType::from_raw_mode(stdin.st_mode),
            rustix::fs::FileType::CharacterDevice
        );
        assert_eq!(
            (stdin.st_rdev, stdin.st_ino, stdin.st_dev),
            (null.st_rdev, null.st_ino, null.st_dev)
        );
        // 読み取り専用で開いた。
        // SAFETY: fcntl は整数だけを使う。
        let flags = unsafe { libc::fcntl(0, libc::F_GETFL) };
        assert_eq!(flags & libc::O_ACCMODE, libc::O_RDONLY);
        set_umask_077();
        // SAFETY: umask を読んで戻す。
        let mask = unsafe { libc::umask(0o022) };
        assert_eq!(mask, 0o077);
        assert_eq!(fd_kind(0), Some(FdKind::Other));
        println!("CHILD-OK");
    }

    /// 単体テスト用の新しいフォルダ。共有の /tmp を使わず HOME の下に、乱数の名前で作る(既にあれば失敗)。
    fn fresh_dir(tag: &str) -> std::path::PathBuf {
        use std::io::Read;
        let home = std::env::var_os("HOME").expect("HOME");
        let mut bytes = [0u8; 8];
        std::fs::File::open("/dev/urandom")
            .and_then(|mut f| f.read_exact(&mut bytes))
            .expect("/dev/urandom");
        let name: String = bytes.iter().map(|b| format!("{b:02x}")).collect();
        let dir = std::path::PathBuf::from(home).join(format!(".s3ia-{tag}-{name}"));
        std::fs::create_dir(&dir).expect("新しいフォルダを作れない(既にある)");
        dir
    }

    #[test]
    fn access_and_ids() {
        let dir = fresh_dir("platform");
        let file = dir.join("f");
        std::fs::write(&file, b"x").unwrap();
        std::fs::set_permissions(&file, std::os::unix::fs::PermissionsExt::from_mode(0o600))
            .unwrap();
        let path = file.as_os_str().as_bytes();
        let (uid, euid) = user_ids();
        assert_eq!(uid, euid);
        assert!(effective_readable(path));
        assert_eq!(effective_executable(path), euid == 0);
        assert!(!effective_readable(b"/nonexistent/s3ia"));
        assert_ne!(thread_id(), 0);
        assert!(fd_is_open(1));
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[cfg(not(target_os = "macos"))]
    #[test]
    fn locale_rules_follow_glibc() {
        use super::locale::{l10nflist, normalize};
        assert_eq!(normalize(b"UTF-8"), b"utf8");
        assert_eq!(normalize(b"8859-1"), b"iso88591");
        let names = l10nflist(b"xx_YY.UTF-8@m");
        assert_eq!(
            names.first().map(Vec::as_slice),
            Some(&b"xx_YY.UTF-8@m"[..])
        );
        assert!(names.iter().any(|n| n == b"xx_YY.utf8@m"));
        assert!(names.iter().any(|n| n == b"xx"));
        assert_eq!(lc_all(b"C", None), Locale::Found);
        assert_eq!(lc_all(b"POSIX", None), Locale::Found);
        assert_eq!(lc_all(b"xx_YY", None), Locale::Missing);
        assert_eq!(lc_all(b"a/b", None), Locale::Failed(libc::EINVAL));
        // LOCPATH の下に種類のファイルを全部置いた名前は入っている。
        let dir = fresh_dir("locpath");
        let named = dir.join("qq_QQ.utf8");
        std::fs::create_dir(&named).unwrap();
        for category in [
            "LC_CTYPE",
            "LC_NUMERIC",
            "LC_TIME",
            "LC_COLLATE",
            "LC_MONETARY",
            "LC_MESSAGES",
            "LC_PAPER",
            "LC_NAME",
            "LC_ADDRESS",
            "LC_TELEPHONE",
            "LC_MEASUREMENT",
            "LC_IDENTIFICATION",
        ] {
            std::fs::write(named.join(category), b"x").unwrap();
        }
        let locpath = dir.as_os_str().as_bytes();
        assert_eq!(lc_all(b"qq_QQ.UTF-8", Some(locpath)), Locale::Found);
        assert_eq!(lc_all(b"qq_QQ.utf8", Some(locpath)), Locale::Found);
        assert_eq!(lc_all(b"qq_QQ.UTF-8", None), Locale::Missing);
        std::fs::remove_dir_all(&dir).unwrap();
    }

    // ---- S3I-B: take の子の起動 ----

    fn c(text: &str) -> CString {
        CString::new(text).unwrap()
    }

    /// `/bin/sh -c <script>` を起動して、stdout と stderr(パイプ)と終わり方を返す。
    fn run_sh(
        script: &str,
        extra: Vec<ChildFd>,
        reset: Vec<i32>,
    ) -> (Vec<u8>, Vec<u8>, ChildStatus) {
        let (out_read, out_write) = pipe_cloexec().unwrap();
        let (err_read, err_write) = pipe_cloexec().unwrap();
        let mut fds = vec![
            ChildFd::Dup {
                from: out_write.as_raw_fd(),
                to: 1,
            },
            ChildFd::Dup {
                from: err_write.as_raw_fd(),
                to: 2,
            },
        ];
        fds.extend(extra);
        let spec = ChildSpec {
            program: Some(c("/bin/sh")),
            argv: vec![c("sh"), c("-c"), c(script)],
            env: vec![c("PATH=/usr/bin:/bin")],
            fds,
            exec_failure: Vec::new(),
            exec_other: (b"fail\n".to_vec(), 126),
            not_found: b"nf\n".to_vec(),
            reset,
        };
        let pid = spawn_child(&spec).unwrap();
        drop(out_write);
        drop(err_write);
        let read_all = |fd: OwnedFd| {
            let mut out = Vec::new();
            let mut buffer = [0u8; 4096];
            loop {
                match read_once(fd.as_fd(), &mut buffer) {
                    Ok(0) => break,
                    Ok(n) => out.extend_from_slice(&buffer[..n]),
                    Err(e) if e.raw_os_error() == Some(libc::EINTR) => continue,
                    Err(_) => break,
                }
            }
            out
        };
        let out = read_all(out_read);
        let err = read_all(err_read);
        let status = loop {
            match wait_child(pid) {
                Ok(status) => break status,
                Err(e) if e.raw_os_error() == Some(libc::EINTR) => continue,
                Err(e) => panic!("{e}"),
            }
        };
        (out, err, status)
    }

    use std::os::fd::AsFd;

    #[test]
    fn child_gets_the_fd_at_its_position_and_the_exit_code() {
        let dir = std::env::temp_dir().join(format!("s3ib-plat-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let file = dir.join("list.z");
        std::fs::write(&file, b"one\0two\0").unwrap();
        let reader = open_read(file.as_os_str().as_bytes()).unwrap();
        seek_to(reader.as_fd(), 4).unwrap();
        let (out, _, status) = run_sh(
            "cat <&3; exit 3",
            vec![ChildFd::Dup {
                from: reader.as_raw_fd(),
                to: 3,
            }],
            Vec::new(),
        );
        assert_eq!(out, b"two\0");
        assert_eq!(status, ChildStatus::Exited(3));
        assert_eq!(status.code(), 3);
        std::fs::remove_file(&file).unwrap();
        std::fs::remove_dir(&dir).unwrap();
    }

    #[test]
    fn exec_failure_writes_the_prepared_text_and_code() {
        let (err_read, err_write) = pipe_cloexec().unwrap();
        let spec = ChildSpec {
            program: Some(c("/nonexistent/s3ib-git")),
            argv: vec![c("git")],
            env: Vec::new(),
            fds: vec![ChildFd::Dup {
                from: err_write.as_raw_fd(),
                to: 2,
            }],
            exec_failure: vec![(
                libc::ENOENT,
                b"implement-guard.sh: line 1: x: No such file or directory\n".to_vec(),
                127,
            )],
            exec_other: (b"other\n".to_vec(), 126),
            not_found: Vec::new(),
            reset: Vec::new(),
        };
        let pid = spawn_child(&spec).unwrap();
        drop(err_write);
        let mut buffer = [0u8; 256];
        let n = read_once(err_read.as_fd(), &mut buffer).unwrap();
        assert_eq!(
            &buffer[..n],
            b"implement-guard.sh: line 1: x: No such file or directory\n"
        );
        assert_eq!(wait_child(pid).unwrap(), ChildStatus::Exited(127));
        // 探して見つからない(program が無い)ときは command not found の文と 127。
        let spec = ChildSpec {
            program: None,
            not_found: b"nf\n".to_vec(),
            ..spec
        };
        let pid = spawn_child(&spec).unwrap();
        assert_eq!(wait_child(pid).unwrap(), ChildStatus::Exited(127));
    }

    #[test]
    fn child_mask_drops_sigchld_and_keeps_others_and_ignored_signals_stay() {
        if !in_child(
            "child_mask_drops_sigchld_and_keeps_others_and_ignored_signals_stay",
            None,
        ) {
            return;
        }
        if !cfg!(target_os = "linux") {
            println!("CHILD-OK");
            return;
        }
        // SAFETY: このテストの子のプロセスの中だけで、止めと無視を決める。
        unsafe {
            let mut set: libc::sigset_t = std::mem::zeroed();
            libc::sigemptyset(&mut set);
            libc::sigaddset(&mut set, libc::SIGUSR1);
            libc::sigaddset(&mut set, libc::SIGCHLD);
            libc::pthread_sigmask(libc::SIG_BLOCK, &set, std::ptr::null_mut());
        }
        set_disposition(SIGINT, Disposition::Ignore).unwrap();
        install_trap(SIGTERM).unwrap();
        // シェルを通すと、シェルが止めを変えうるので、grep を直接起動する。
        let (out_read, out_write) = pipe_cloexec().unwrap();
        let spec = ChildSpec {
            program: Some(c("/bin/grep")),
            argv: vec![
                c("grep"),
                c("-E"),
                c("^Sig(Blk|Ign|Cgt):"),
                c("/proc/self/status"),
            ],
            env: Vec::new(),
            fds: vec![ChildFd::Dup {
                from: out_write.as_raw_fd(),
                to: 1,
            }],
            exec_failure: Vec::new(),
            exec_other: (Vec::new(), 126),
            not_found: Vec::new(),
            reset: vec![SIGTERM],
        };
        let pid = spawn_child(&spec).unwrap();
        drop(out_write);
        let mut out = Vec::new();
        let mut buffer = [0u8; 4096];
        loop {
            match read_once(out_read.as_fd(), &mut buffer) {
                Ok(0) => break,
                Ok(n) => out.extend_from_slice(&buffer[..n]),
                Err(e) if e.raw_os_error() == Some(libc::EINTR) => continue,
                Err(e) => panic!("{e}"),
            }
        }
        let status = wait_child(pid).unwrap();
        assert_eq!(status, ChildStatus::Exited(0));
        let text = String::from_utf8_lossy(&out).to_string();
        let field = |name: &str| -> u64 {
            let line = text.lines().find(|l| l.starts_with(name)).unwrap();
            u64::from_str_radix(line.split_whitespace().nth(1).unwrap(), 16).unwrap()
        };
        let bit = |n: i32| 1u64 << (n - 1);
        assert_ne!(field("SigBlk:") & bit(libc::SIGUSR1), 0);
        assert_eq!(field("SigBlk:") & bit(libc::SIGCHLD), 0);
        assert_ne!(field("SigIgn:") & bit(libc::SIGINT), 0);
        assert_eq!(field("SigCgt:") & bit(libc::SIGTERM), 0);
        println!("CHILD-OK");
    }

    #[test]
    fn foreground_wait_sees_eintr_and_waits_again() {
        if !in_child("foreground_wait_sees_eintr_and_waits_again", None) {
            return;
        }
        install_trap(SIGTERM).unwrap();
        // 待っているこのスレッドへ信号を送る(ほかのスレッドへ届くと waitpid は割り込まれない)。
        // SAFETY: 今のスレッドの番号を読むだけ。
        let me = unsafe { libc::pthread_self() } as usize;
        std::thread::spawn(move || {
            std::thread::sleep(std::time::Duration::from_millis(100));
            // SAFETY: 生きているスレッド(待っているテストのスレッド)へ信号を送る。
            unsafe { libc::pthread_kill(me as libc::pthread_t, libc::SIGTERM) };
        });
        let spec = ChildSpec {
            program: Some(c("/bin/sh")),
            argv: vec![c("sh"), c("-c"), c("sleep 0.4; exit 4")],
            env: vec![c("PATH=/usr/bin:/bin")],
            fds: Vec::new(),
            exec_failure: Vec::new(),
            exec_other: (Vec::new(), 126),
            not_found: Vec::new(),
            reset: vec![SIGTERM],
        };
        let pid = spawn_child(&spec).unwrap();
        let mut interrupted = 0;
        let status = loop {
            match wait_child(pid) {
                Ok(status) => break status,
                Err(e) if e.raw_os_error() == Some(libc::EINTR) => interrupted += 1,
                Err(e) => panic!("{e}"),
            }
        };
        assert_eq!(status, ChildStatus::Exited(4));
        assert!(interrupted >= 1, "待ちが EINTR で戻らなかった");
        assert_ne!(pending_traps() & (1 << SIGTERM), 0);
        println!("CHILD-OK");
    }

    #[test]
    fn install_fd_keeps_the_same_number_open_and_inheritable() {
        // fd の番号を確かめるので、ほかのテストのスレッドが fd を開かない子のプロセスで流す。
        if !in_child(
            "install_fd_keeps_the_same_number_open_and_inheritable",
            None,
        ) {
            return;
        }
        // 番号が同じなら閉じない(bash の `exec 6<` で開いた fd が 6 だった場合)。close-on-exec は外す。
        let fd = open_read(b"/dev/null").unwrap();
        let raw = fd.as_raw_fd();
        install_fd(fd, raw).unwrap();
        // SAFETY: 整数だけを使う。
        let flags = unsafe { libc::fcntl(raw, libc::F_GETFD) };
        assert!(flags >= 0, "fd が閉じた");
        assert_eq!(flags & libc::FD_CLOEXEC, 0);
        // 違う番号なら移して、元を閉じる。
        let other = open_read(b"/dev/null").unwrap();
        let from = other.as_raw_fd();
        // Mac の fd の上限の既定(256)より小さい番号にする。
        let target = 250;
        install_fd(other, target).unwrap();
        // SAFETY: 整数だけを使う。
        assert!(unsafe { libc::fcntl(target, libc::F_GETFD) } >= 0);
        // SAFETY: 整数だけを使う。
        assert!(unsafe { libc::fcntl(from, libc::F_GETFD) } < 0);
        close_raw(target);
        close_raw(raw);
        println!("CHILD-OK");
    }

    #[test]
    fn fifo_writer_opened_by_the_child_meets_the_reader() {
        let dir = std::env::temp_dir().join(format!("s3ib-fifo-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let fifo = dir.join("stream");
        make_fifo(fifo.as_os_str().as_bytes(), 0o666).unwrap();
        let spec = ChildSpec {
            program: Some(c("/bin/sh")),
            argv: vec![c("sh"), c("-c"), c("printf hello")],
            env: vec![c("PATH=/usr/bin:/bin")],
            fds: vec![ChildFd::Open {
                path: CString::new(fifo.as_os_str().as_bytes()).unwrap(),
                flags: open_flags_write_truncate(),
                mode: 0o666,
                to: 1,
                failure: ErrnoText::default(),
            }],
            exec_failure: Vec::new(),
            exec_other: (Vec::new(), 126),
            not_found: Vec::new(),
            reset: Vec::new(),
        };
        let pid = spawn_child(&spec).unwrap();
        let reader = open_read(fifo.as_os_str().as_bytes()).unwrap();
        let mut buffer = [0u8; 16];
        let n = read_once(reader.as_fd(), &mut buffer).unwrap();
        assert_eq!(&buffer[..n], b"hello");
        assert_eq!(wait_child(pid).unwrap(), ChildStatus::Exited(0));
        std::fs::remove_file(&fifo).unwrap();
        std::fs::remove_dir(&dir).unwrap();
    }

    /// 書き手が閉じる時点をずらしながら、終わりまで読めることを繰り返し確かめる(#589)。`read` だけで待つと、
    /// macOS ではまれに止まる。止まったら、番人が何回目かを出して、このテストのプロセスを終わらせる。
    #[test]
    fn fifo_reader_always_gets_the_end_when_the_writer_closes() {
        use std::io::Write;
        use std::sync::atomic::AtomicU64;
        use std::time::{Duration, Instant};
        const ROUNDS: u64 = 60_000;
        // 500 回に 1 回は、FIFO に入りきらない量を書く(書き手が空きを待つ形も通す)。
        fn body(round: u64) -> Vec<u8> {
            let size = if round % 500 == 499 { 200_000 } else { 13 };
            (0..size).map(|i| (i % 251) as u8).collect()
        }
        static TURN: AtomicU64 = AtomicU64::new(0);
        static OPENED: AtomicBool = AtomicBool::new(false);
        // ほかのテストのスレッドが無い子のプロセスで流す。並んで動くテストが fork すると、その子が exec までの間
        // 読み口のコピーを持ち、次の回の書き手が読み手を待たずに終わって、読み手の `open` が戻らなくなる。
        if !in_child(
            "fifo_reader_always_gets_the_end_when_the_writer_closes",
            None,
        ) {
            return;
        }
        let dir = std::env::temp_dir().join(format!("s589-fifo-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let fifo = dir.join("fifo");
        make_fifo(fifo.as_os_str().as_bytes(), 0o600).unwrap();
        let path = fifo.clone();
        let writer = std::thread::spawn(move || {
            for round in 0..ROUNDS {
                let mut file = std::fs::OpenOptions::new().write(true).open(&path).unwrap();
                file.write_all(&body(round)).unwrap();
                let start = Instant::now();
                while start.elapsed() < Duration::from_nanos((round * 7919) % 30_000) {}
                drop(file);
                // 読み手がこの回の FIFO を閉じるまで、次を開かない。
                while TURN.load(Ordering::SeqCst) <= round {
                    std::thread::yield_now();
                }
            }
        });
        std::thread::spawn(|| {
            let mut last = 0;
            loop {
                std::thread::sleep(Duration::from_secs(30));
                let turn = TURN.load(Ordering::SeqCst);
                if turn == ROUNDS {
                    return;
                }
                if turn == last {
                    // テストの出力の取り込みを通さずに書く(`eprintln!` の文は、下の exit で捨てられる)。
                    let place = if OPENED.load(Ordering::SeqCst) {
                        "FIFO の終わりを待ったまま"
                    } else {
                        "FIFO を開くのを待ったまま"
                    };
                    let text = format!("{place}止まった({turn} 回目)\n");
                    let _ = std::io::stderr().write_all(text.as_bytes());
                    std::process::exit(101);
                }
                last = turn;
            }
        });
        let mut buffer = vec![0u8; 65536];
        for round in 0..ROUNDS {
            let file = open_read(fifo.as_os_str().as_bytes()).unwrap();
            OPENED.store(true, Ordering::SeqCst);
            let mut reader = FifoReader::new(file.as_raw_fd());
            let mut got = Vec::new();
            loop {
                let n = reader.read_once(&mut buffer).unwrap();
                if n == 0 {
                    break;
                }
                got.extend_from_slice(&buffer[..n]);
            }
            assert!(got == body(round), "{round} 回目: {} バイト", got.len());
            // 終わりの後は、読まずに 0 を返す。
            assert_eq!(reader.read_once(&mut buffer).unwrap(), 0);
            drop(file);
            OPENED.store(false, Ordering::SeqCst);
            TURN.store(round + 1, Ordering::SeqCst);
        }
        writer.join().unwrap();
        std::fs::remove_file(&fifo).unwrap();
        std::fs::remove_dir(&dir).unwrap();
        println!("CHILD-OK");
    }

    #[test]
    fn fifo_reader_refuses_a_bad_descriptor() {
        let mut buffer = [0u8; 1];
        for fd in [-1, libc::FD_SETSIZE as i32] {
            let error = FifoReader::new(fd).read_once(&mut buffer).unwrap_err();
            assert_eq!(error.raw_os_error(), Some(libc::EBADF));
        }
    }
}
