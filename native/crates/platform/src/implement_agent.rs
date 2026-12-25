//! R4X-1専用。implement-agent の検査専用入口が使う OS の操作を、安全な関数として置く。
//!
//! - 起動の前の記録(`remember_startup_state`)は、検査専用入口の初期化の表からだけ呼ばれる。
//!   製品の実行ファイルはこの関数を参照しないので、`main` の前に何も走らない。
//! - R4X-1 の OS の呼び出し(`libc` の関数と `unsafe`)は、このファイルの安全な関数の中だけに置く。
//!   例: 信号の扱いと mask・`raise`・fd の種類と書き込み(`fstat`・`fcntl`・`BorrowedFd::borrow_raw`)・
//!   環境の読み取り(`environ`)・利用者の番号とログインのシェル(`getuid`・`geteuid`・`getpwuid`)・
//!   `faccessat`・道具の起動(`fork`・`dup2`・`execve`・`waitpid`・`pipe`)・Mac の `newlocale`・`umask`・
//!   Mac のスレッドの cwd(`dlsym` で探す `pthread_chdir_np`・`pthread_fchdir_np`)。
//!   各所に安全の理由を書く。
#![deny(unsafe_op_in_unsafe_fn)]

use std::ffi::CString;
use std::io;
use std::os::fd::{AsRawFd, BorrowedFd, FromRawFd, OwnedFd, RawFd};
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU64, Ordering};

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
pub const SIGPIPE: i32 = libc::SIGPIPE;
pub const SIGXFSZ: i32 = libc::SIGXFSZ;
pub const SIGCHLD: i32 = libc::SIGCHLD;
pub const SIGKILL: i32 = libc::SIGKILL;
pub const SIGSTOP: i32 = libc::SIGSTOP;
pub const SIGQUIT: i32 = libc::SIGQUIT;

/// 旧版の罠の信号(517〜519 行。`trap 'on_signal TERM 143' TERM` など)の順。
pub const TRAP_SIGNALS: [i32; 3] = [libc::SIGTERM, libc::SIGHUP, libc::SIGINT];

/// bash 5.2.21 が EXIT の罠を置いたとき(152 行)に処理を置く終わりの信号のうち、罠の 3 つ(TERM・HUP・INT)を
/// 除いたもの(`sig.c` の `terminating_signals` の表の順。SIGPROF は表の中で `#if 0` なので入らない。SIGDANGER・
/// SIGLOST はこの OS に無い。Mac は SIGEMT も入る)。起動時に無視なら置かない。受けたら EXIT の罠を走らせてから、
/// その信号で終わる。
#[cfg(not(target_os = "macos"))]
pub const TERMINATING_SIGNALS: [i32; 14] = [
    libc::SIGILL,
    libc::SIGTRAP,
    libc::SIGABRT,
    libc::SIGFPE,
    libc::SIGBUS,
    libc::SIGSEGV,
    libc::SIGSYS,
    libc::SIGPIPE,
    libc::SIGALRM,
    libc::SIGXCPU,
    libc::SIGXFSZ,
    libc::SIGVTALRM,
    libc::SIGUSR1,
    libc::SIGUSR2,
];
#[cfg(target_os = "macos")]
pub const TERMINATING_SIGNALS: [i32; 15] = [
    libc::SIGILL,
    libc::SIGTRAP,
    libc::SIGABRT,
    libc::SIGEMT,
    libc::SIGFPE,
    libc::SIGBUS,
    libc::SIGSEGV,
    libc::SIGSYS,
    libc::SIGPIPE,
    libc::SIGALRM,
    libc::SIGXCPU,
    libc::SIGXFSZ,
    libc::SIGVTALRM,
    libc::SIGUSR1,
    libc::SIGUSR2,
];

/// 自分の誤りで届きうる信号(`termsig_sighandler` は、同じ信号を処理の前にもう一度受けたら、すぐに終わる)。
const FAULT_SIGNALS: [i32; 7] = [
    libc::SIGILL,
    libc::SIGTRAP,
    libc::SIGABRT,
    libc::SIGFPE,
    libc::SIGBUS,
    libc::SIGSEGV,
    libc::SIGSYS,
];

/// 呼び出し側が区別するエラー番号。
pub mod errno {
    pub const EINTR: i32 = libc::EINTR;
    pub const ENOENT: i32 = libc::ENOENT;
    pub const EACCES: i32 = libc::EACCES;
    pub const ENOTDIR: i32 = libc::ENOTDIR;
    pub const EIO: i32 = libc::EIO;
    pub const EEXIST: i32 = libc::EEXIST;
    pub const EISDIR: i32 = libc::EISDIR;
    pub const ENOTEMPTY: i32 = libc::ENOTEMPTY;
    pub const EPIPE: i32 = libc::EPIPE;
    pub const ENOSPC: i32 = libc::ENOSPC;
    pub const EFBIG: i32 = libc::EFBIG;
    pub const EBADF: i32 = libc::EBADF;
    pub const ENOEXEC: i32 = libc::ENOEXEC;
    pub const ENAMETOOLONG: i32 = libc::ENAMETOOLONG;
    pub const EINVAL: i32 = libc::EINVAL;
    pub const EILSEQ: i32 = libc::EILSEQ;
}

// ---- 起動の前の記録 ----

static RECORDED: AtomicBool = AtomicBool::new(false);
/// 起動時に無視されていた信号(ビット 1 << 番号。1〜31)。
static IGNORED_AT_START: AtomicU32 = AtomicU32::new(0);
/// 起動時の止め(ビット 1 << 番号。1〜63)。
static BLOCKED_AT_START: AtomicU64 = AtomicU64::new(0);

/// 引き継いだ信号の扱いと止めを記録する。Rust の実行時は `main` の前に `SIGPIPE` を無視にするので、
/// 検査専用入口の初期化の表(Linux は `.init_array`、Mac は `__DATA,__mod_init_func`)からだけ呼ぶ。
/// 確保もプロセス全体の変更もしない。
pub extern "C" fn remember_startup_state() {
    let mut ignored = 0u32;
    for number in 1..32 {
        if number == libc::SIGKILL || number == libc::SIGSTOP {
            continue;
        }
        // SAFETY: 受け取り先を 0 で埋め、今の扱いを読むだけ(新しい扱いは渡さない)。
        let mut old: libc::sigaction = unsafe { std::mem::zeroed() };
        // SAFETY: 新しい設定を渡さず、古い設定だけを受け取る。
        if unsafe { libc::sigaction(number, std::ptr::null(), &mut old) } == 0
            && old.sa_sigaction == libc::SIG_IGN
        {
            ignored |= 1 << number;
        }
    }
    IGNORED_AT_START.store(ignored, Ordering::SeqCst);
    BLOCKED_AT_START.store(current_mask(), Ordering::SeqCst);
    RECORDED.store(true, Ordering::SeqCst);
}

fn current_mask() -> u64 {
    // SAFETY: sigset_t を 0 で埋め、今の mask だけを受け取る。
    unsafe {
        let mut set: libc::sigset_t = std::mem::zeroed();
        if libc::pthread_sigmask(libc::SIG_BLOCK, std::ptr::null(), &mut set) != 0 {
            return 0;
        }
        let mut bits = 0u64;
        for number in 1..64 {
            if libc::sigismember(&set, number) == 1 {
                bits |= 1 << number;
            }
        }
        bits
    }
}

/// 記録した、起動時の扱い(記録が無ければ `None`。製品の実行ファイルなど)。
pub fn inherited_disposition(number: i32) -> Option<Disposition> {
    if !RECORDED.load(Ordering::SeqCst) || !(1..32).contains(&number) {
        return None;
    }
    if IGNORED_AT_START.load(Ordering::SeqCst) & (1 << number) != 0 {
        Some(Disposition::Ignore)
    } else {
        Some(Disposition::Default)
    }
}

/// 記録した起動時の止め(記録が無ければ今の止め)。
pub fn blocked_at_start() -> u64 {
    if RECORDED.load(Ordering::SeqCst) {
        BLOCKED_AT_START.load(Ordering::SeqCst)
    } else {
        current_mask()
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

/// 受けた信号の印(ビット 1 << 番号)。
static PENDING: AtomicU32 = AtomicU32::new(0);

extern "C" fn record_signal(number: libc::c_int) {
    if (0..32).contains(&number) {
        let before = PENDING.fetch_or(1u32 << number, Ordering::SeqCst);
        // bash の termsig_sighandler: 自分の誤りで届く信号を、処理の前にもう一度受けたら、すぐに終わる。
        if before & (1u32 << number) != 0 && FAULT_SIGNALS.contains(&number) {
            // SAFETY: sigaction は非同期信号安全。0 で埋めた構造に既定の扱いを入れて渡す。
            unsafe {
                let mut action: libc::sigaction = std::mem::zeroed();
                action.sa_sigaction = libc::SIG_DFL;
                libc::sigemptyset(&mut action.sa_mask);
                libc::sigaction(number, &action, std::ptr::null_mut());
            }
        }
    }
}

/// 渡した信号に「受けたことを記録するだけ」の処理を設定する。
pub fn install_recorder(number: i32) -> io::Result<()> {
    let handler: extern "C" fn(libc::c_int) = record_signal;
    set_action(number, handler as libc::sighandler_t)
}

/// 受けた信号の印。
pub fn pending() -> u32 {
    PENDING.load(Ordering::SeqCst)
}

/// 渡した信号の記録だけを消す。
pub fn clear_pending(number: i32) {
    if (0..32).contains(&number) {
        PENDING.fetch_and(!(1u32 << number), Ordering::SeqCst);
    }
}

/// 記録を全部消す。
pub fn clear_all_pending() {
    PENDING.store(0, Ordering::SeqCst);
}

/// 検査で、信号を受けたことにする(単体テストの差し込み点から使う)。
pub fn simulate_signal(number: i32) {
    record_signal(number);
}

/// 既定の扱いで自分へ信号を送って終わる。止めていれば外す。信号で終わらなかったときだけ戻る。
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

// ---- fd ----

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

/// 1 回の `read`(`EINTR` も失敗として返す)。
pub fn read_once(fd: BorrowedFd<'_>, data: &mut [u8]) -> io::Result<usize> {
    rustix::io::read(fd, data).map_err(|error| io::Error::from_raw_os_error(error.raw_os_error()))
}

/// `fd` 番の fd を、使う間だけ借りる。閉じた番号なら `None`。
pub fn borrow_fd(fd: RawFd) -> Option<BorrowedFd<'static>> {
    // SAFETY: 0〜2 番は Rust の実行時が開いたままにする(閉じた 0〜2 は /dev/null で開き直す)。
    // この部品は 0〜2 番を閉じないので、プロセスの終わりまで有効。ほかの番号は呼び出し側が
    // 開いたままにする fd だけを渡す。
    let borrowed = unsafe { BorrowedFd::borrow_raw(fd) };
    rustix::io::fcntl_getfd(borrowed).ok().map(|_| borrowed)
}

/// bash の `BASH_XTRACEFD` の確かめ: 開いていなければ `None`、読み取り専用なら `Some(false)`。
pub fn xtrace_fd(fd: i32) -> Option<bool> {
    // SAFETY: fcntl は整数だけを使う。
    let flags = unsafe { libc::fcntl(fd, libc::F_GETFL) };
    if flags < 0 {
        return None;
    }
    Some(flags & libc::O_ACCMODE != libc::O_RDONLY)
}

// ---- 利用者と環境 ----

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

/// 実の uid と実効の uid。
pub fn user_ids() -> (u32, u32) {
    // SAFETY: getuid・geteuid は失敗しない。
    unsafe { (libc::getuid(), libc::geteuid()) }
}

/// 自分の pid。
pub fn own_pid() -> i32 {
    // SAFETY: getpid は失敗しない。
    unsafe { libc::getpid() }
}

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

/// 実効の uid での可否(bash の `test -r`・`-w`・`-x` と同じ `faccessat(AT_EACCESS)`)。
pub fn effective_access(path: &[u8], mode: Access) -> bool {
    let Ok(path) = CString::new(path) else {
        return false;
    };
    // SAFETY: NUL で終わるパスを渡す。
    unsafe { libc::faccessat(libc::AT_FDCWD, path.as_ptr(), mode.raw(), libc::AT_EACCESS) == 0 }
}

/// `effective_access` の種類。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Access {
    Read,
    Write,
    Execute,
}

impl Access {
    fn raw(self) -> libc::c_int {
        match self {
            Self::Read => libc::R_OK,
            Self::Write => libc::W_OK,
            Self::Execute => libc::X_OK,
        }
    }
}

// ---- いま居るフォルダ(R4X-2) ----
//
// 旧版は `cd -P` で実際に移ってから、相対の名前で作り・開く。Rust はプロセスの cwd を移さず、いま居る
// フォルダを `Cwd` の値として持つ。中身は呼出側に見せない。
//
// - Linux: `O_PATH|O_DIRECTORY` の fd。検索の権限だけで開け、`fstatat(fd, ".")` で検索の権限を確かめる。
// - Mac: 処理するスレッドの cwd(`pthread_chdir_np`・`pthread_fchdir_np`。Apple の非公開のヘッダ `private.h` の
//   関数なので、強く結び付けずに実行時に探す)。フォルダを固定する間だけ移し、`release` か drop で必ず外す。

/// リンクを辿るかを選ぶ `fstatat` の結果。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct EntryStat {
    pub kind: EntryKind,
    pub mode: u32,
    pub size: u64,
    pub dev: u64,
    pub ino: u64,
}

/// エントリの種類。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum EntryKind {
    File,
    Directory,
    Symlink,
    Other,
}

// st_dev・st_ino・st_mode の型は OS ごとに違う。
#[allow(clippy::unnecessary_cast)]
fn entry_stat(stat: &rustix::fs::Stat) -> EntryStat {
    let kind = match rustix::fs::FileType::from_raw_mode(stat.st_mode as rustix::fs::RawMode) {
        rustix::fs::FileType::RegularFile => EntryKind::File,
        rustix::fs::FileType::Directory => EntryKind::Directory,
        rustix::fs::FileType::Symlink => EntryKind::Symlink,
        _ => EntryKind::Other,
    };
    EntryStat {
        kind,
        mode: stat.st_mode as u32 & 0o7777,
        size: u64::try_from(stat.st_size).unwrap_or(0),
        dev: stat.st_dev as u64,
        ino: stat.st_ino as u64,
    }
}

fn os_error(error: rustix::io::Errno) -> io::Error {
    io::Error::from_raw_os_error(error.raw_os_error())
}

/// 開いた fd の種類と番号。
pub fn fd_stat(fd: BorrowedFd<'_>) -> io::Result<EntryStat> {
    rustix::fs::fstat(fd)
        .map(|stat| entry_stat(&stat))
        .map_err(os_error)
}

/// 検査から起こす失敗(製品の経路では `None` のまま)。Mac の関数が無い場合と、外せない場合を、どの OS でも起こせる。
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum CwdFault {
    #[default]
    None,
    /// フォルダを固定する関数が見つからない。
    Missing,
    /// 起動時のフォルダへ戻せない。
    Stuck,
    /// 1 回目だけ、起動時のフォルダへ戻せない。
    StuckOnce,
}

#[derive(Debug)]
enum Place {
    /// 起動時の cwd(プロセスの cwd)。
    Startup,
    /// Linux: 入ったフォルダの fd。
    #[cfg(not(target_os = "macos"))]
    Held(OwnedFd),
    /// Mac: スレッドの cwd が移っている。
    #[cfg(target_os = "macos")]
    Thread,
    /// Mac: 固定していないが、起動時の cwd とは別のフォルダに居る(字面。861 行で戻った先が別物だったとき)。
    #[cfg(target_os = "macos")]
    At(Vec<u8>),
    /// Mac: `mkdir -p` の階層を下る別の値。開けたフォルダの fd と、読めずに開けなかった階層の字面(その fd から)。
    #[cfg(target_os = "macos")]
    Walk(Option<OwnedFd>, Vec<u8>),
}

/// いま居るフォルダ。
#[derive(Debug)]
pub struct Cwd {
    place: Place,
    /// 起動時の cwd の (デバイス番号, i ノード番号)。
    start: Option<(u64, u64)>,
    /// 外せなかった(以後は子を起動せず、相対のパスに触れない)。
    stuck: bool,
    fault: CwdFault,
}

/// 子の始めの cwd。
enum ChildDirectory {
    Inherit,
    #[cfg(not(target_os = "macos"))]
    Fd(RawFd),
    #[cfg(target_os = "macos")]
    Path(CString),
}

/// Mac のスレッドの cwd の関数(無ければ `None`)。
#[cfg(target_os = "macos")]
mod thread_cwd {
    use std::ffi::CStr;
    use std::io;

    type Chdir = unsafe extern "C" fn(*const libc::c_char) -> libc::c_int;
    type Fchdir = unsafe extern "C" fn(libc::c_int) -> libc::c_int;

    fn find(name: &CStr) -> Option<*mut libc::c_void> {
        // SAFETY: NUL で終わる名前を渡し、読み込み済みの部品から番地を探すだけ。
        let address = unsafe { libc::dlsym(libc::RTLD_DEFAULT, name.as_ptr()) };
        (!address.is_null()).then_some(address)
    }

    fn functions() -> Option<(Chdir, Fchdir)> {
        let chdir = find(c"pthread_chdir_np")?;
        let fchdir = find(c"pthread_fchdir_np")?;
        // SAFETY: private.h の宣言(int pthread_chdir_np(const char *)・int pthread_fchdir_np(int))と同じ型にする。
        Some(unsafe {
            (
                std::mem::transmute::<*mut libc::c_void, Chdir>(chdir),
                std::mem::transmute::<*mut libc::c_void, Fchdir>(fchdir),
            )
        })
    }

    pub fn available() -> bool {
        functions().is_some()
    }

    pub fn enter(name: &CStr) -> io::Result<()> {
        let (chdir, _) = functions().ok_or_else(|| io::Error::from_raw_os_error(libc::ENOTSUP))?;
        // SAFETY: NUL で終わるパスを渡す。変わるのは、このスレッドの cwd だけ。
        if unsafe { chdir(name.as_ptr()) } != 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(())
    }

    /// 外す(プロセスの cwd に戻る)。
    pub fn leave() -> io::Result<()> {
        let (_, fchdir) = functions().ok_or_else(|| io::Error::from_raw_os_error(libc::ENOTSUP))?;
        // SAFETY: -1 は、スレッドの cwd を外す決まりの値。
        if unsafe { fchdir(-1) } != 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(())
    }
}

impl Default for Cwd {
    fn default() -> Self {
        Self::startup()
    }
}

impl Cwd {
    /// 起動時の cwd。
    pub fn startup() -> Self {
        let start = rustix::fs::stat(".")
            .ok()
            .map(|stat| entry_stat(&stat))
            .map(|stat| (stat.dev, stat.ino));
        Self {
            place: Place::Startup,
            start,
            stuck: false,
            fault: CwdFault::None,
        }
    }

    /// 検査だけが使う。
    pub fn set_fault(&mut self, fault: CwdFault) {
        self.fault = fault;
    }

    /// フォルダを固定する手段があるか(Mac の関数が見つからなければ偽)。
    pub fn can_pin(&self) -> bool {
        if self.fault == CwdFault::Missing {
            return false;
        }
        #[cfg(target_os = "macos")]
        {
            thread_cwd::available()
        }
        #[cfg(not(target_os = "macos"))]
        {
            true
        }
    }

    /// 外せなかったか。
    pub fn is_stuck(&self) -> bool {
        self.stuck
    }

    /// 固定している間か(Mac では、この間は子を起動しない)。
    pub fn thread_moved(&self) -> bool {
        #[cfg(target_os = "macos")]
        {
            matches!(self.place, Place::Thread)
        }
        #[cfg(not(target_os = "macos"))]
        {
            false
        }
    }

    /// 相対の名前を操作できるか(外せなかった後は、絶対のパスだけ)。
    pub fn can_touch(&self, name: &[u8]) -> bool {
        !self.stuck || name.first() == Some(&b'/')
    }

    /// OS へ渡す (フォルダ, 名前)。
    pub fn at<'a>(
        &'a self,
        name: &'a [u8],
    ) -> io::Result<(Option<BorrowedFd<'a>>, std::borrow::Cow<'a, [u8]>)> {
        if !self.can_touch(name) {
            return Err(io::Error::from_raw_os_error(libc::EPERM));
        }
        Ok(match &self.place {
            Place::Startup => (None, name.into()),
            #[cfg(not(target_os = "macos"))]
            Place::Held(fd) => (Some(std::os::fd::AsFd::as_fd(fd)), name.into()),
            #[cfg(target_os = "macos")]
            Place::Thread => (None, name.into()),
            #[cfg(target_os = "macos")]
            Place::At(base) => {
                if name.first() == Some(&b'/') || name.is_empty() {
                    (None, name.into())
                } else {
                    (None, [base.as_slice(), b"/", name].concat().into())
                }
            }
            #[cfg(target_os = "macos")]
            Place::Walk(dir, prefix) => {
                let dir = dir.as_ref().map(std::os::fd::AsFd::as_fd);
                if prefix.is_empty() || name.first() == Some(&b'/') || name.is_empty() {
                    (dir, name.into())
                } else {
                    (dir, [prefix.as_slice(), b"/", name].concat().into())
                }
            }
        })
    }

    /// 入る(旧版の `chdir`)。検索の権限だけが要る。失敗したら居る所は変わらない。
    pub fn enter(&mut self, name: &[u8]) -> io::Result<()> {
        #[cfg(not(target_os = "macos"))]
        {
            self.place = Place::Held(self.open_search(name, true)?);
            Ok(())
        }
        #[cfg(target_os = "macos")]
        {
            let path = {
                let (_, path) = self.at(name)?;
                c_string(&path)?
            };
            thread_cwd::enter(&path)?;
            self.place = Place::Thread;
            // Linux の経路と同じく、入った所の検索の権限を確かめる。
            rustix::fs::stat(".").map_err(os_error)?;
            Ok(())
        }
    }

    /// ここから 1 つ下った別の値を作る(`mkdir -p` の階層。居るフォルダは変えない)。`follow` が偽なら、名前が
    /// symlink のとき失敗する。Mac は、スレッドの cwd を移さない。
    pub fn descend(&self, name: &[u8], follow: bool) -> io::Result<Self> {
        #[cfg(not(target_os = "macos"))]
        let place = Place::Held(self.open_search(name, follow)?);
        #[cfg(target_os = "macos")]
        let place = self.walk(name, follow)?;
        Ok(Self {
            place,
            start: None,
            stuck: false,
            fault: CwdFault::None,
        })
    }

    /// Mac の `descend`: フォルダを開いて fd を持つ(後から上の階層を差し替えられても、下る先は変わらない)。
    /// 読み取り権限が無くて開けないときだけ、種類と検索の権限を確かめて字面で持つ。
    #[cfg(target_os = "macos")]
    fn walk(&self, name: &[u8], follow: bool) -> io::Result<Place> {
        let (dir, path) = self.at(name)?;
        let base = dir.unwrap_or(rustix::fs::CWD);
        let mut flags = rustix::fs::OFlags::RDONLY
            | rustix::fs::OFlags::DIRECTORY
            | rustix::fs::OFlags::CLOEXEC;
        if !follow {
            flags |= rustix::fs::OFlags::NOFOLLOW;
        }
        match rustix::fs::openat(base, &*path, flags, rustix::fs::Mode::empty()) {
            Ok(fd) => {
                rustix::fs::statat(&fd, ".", rustix::fs::AtFlags::empty()).map_err(os_error)?;
                Ok(Place::Walk(Some(fd), Vec::new()))
            }
            Err(rustix::io::Errno::ACCESS) => {
                let look = if follow {
                    rustix::fs::AtFlags::empty()
                } else {
                    rustix::fs::AtFlags::SYMLINK_NOFOLLOW
                };
                let stat = rustix::fs::statat(base, &*path, look).map_err(os_error)?;
                if entry_stat(&stat).kind != EntryKind::Directory {
                    return Err(io::Error::from_raw_os_error(libc::ENOTDIR));
                }
                let inside = [&*path, b"/."].concat();
                rustix::fs::statat(base, inside, rustix::fs::AtFlags::empty()).map_err(os_error)?;
                let dir = dir.map(|fd| fd.try_clone_to_owned()).transpose()?;
                Ok(Place::Walk(dir, path.into_owned()))
            }
            Err(error) => Err(os_error(error)),
        }
    }

    /// `O_PATH` で開き、検索の権限を確かめる(`O_PATH` の open は、開くフォルダ自身の検索の権限を見ない)。
    #[cfg(not(target_os = "macos"))]
    fn open_search(&self, name: &[u8], follow: bool) -> io::Result<OwnedFd> {
        let mut flags =
            rustix::fs::OFlags::PATH | rustix::fs::OFlags::DIRECTORY | rustix::fs::OFlags::CLOEXEC;
        if !follow {
            flags |= rustix::fs::OFlags::NOFOLLOW;
        }
        let (dir, path) = self.at(name)?;
        let fd = rustix::fs::openat(
            dir.unwrap_or(rustix::fs::CWD),
            &*path,
            flags,
            rustix::fs::Mode::empty(),
        )
        .map_err(os_error)?;
        rustix::fs::statat(&fd, ".", rustix::fs::AtFlags::empty()).map_err(os_error)?;
        Ok(fd)
    }

    /// `chdir` できるフォルダか(できれば OS へ渡す字面)。
    #[cfg(target_os = "macos")]
    fn searchable(&self, name: &[u8]) -> io::Result<Vec<u8>> {
        let (_, path) = self.at(name)?;
        let path = path.into_owned();
        let stat = rustix::fs::stat(path.as_slice()).map_err(os_error)?;
        if entry_stat(&stat).kind != EntryKind::Directory {
            return Err(io::Error::from_raw_os_error(libc::ENOTDIR));
        }
        // フォルダの中の `.` を調べられれば、検索の権限がある。
        rustix::fs::stat([path.as_slice(), b"/."].concat()).map_err(os_error)?;
        Ok(path)
    }

    /// 起動時の cwd へ戻る(861 行の `cd "$ORIG_PWD"` の `chdir`)。`name` が起動時のフォルダと別の物なら、
    /// そこに居ることにする(旧版と同じ)。固定は、どちらでも外す。外せなければ `is_stuck` が真になる。
    pub fn return_to(&mut self, name: &[u8]) -> io::Result<()> {
        #[cfg(not(target_os = "macos"))]
        {
            let fd = self.open_search(name, true)?;
            let stat = fd_stat(std::os::fd::AsFd::as_fd(&fd))?;
            self.release()?;
            if self.start != Some((stat.dev, stat.ino)) {
                self.place = Place::Held(fd);
            }
            Ok(())
        }
        #[cfg(target_os = "macos")]
        {
            let path = self.searchable(name)?;
            let stat = entry_stat(&rustix::fs::stat(path.as_slice()).map_err(os_error)?);
            self.release()?;
            if self.start != Some((stat.dev, stat.ino)) {
                self.place = Place::At(path);
            }
            Ok(())
        }
    }

    /// 固定を外す。外せなければ、以後は相対のパスに触れない。
    pub fn release(&mut self) -> io::Result<()> {
        #[cfg(target_os = "macos")]
        let left = if matches!(self.place, Place::Thread) {
            thread_cwd::leave()
        } else {
            Ok(())
        };
        #[cfg(not(target_os = "macos"))]
        let left: io::Result<()> = Ok(());
        let left = match self.fault {
            CwdFault::Stuck => Err(io::Error::from_raw_os_error(libc::EIO)),
            CwdFault::StuckOnce => {
                self.fault = CwdFault::None;
                Err(io::Error::from_raw_os_error(libc::EIO))
            }
            CwdFault::None | CwdFault::Missing => left,
        };
        if left.is_err() {
            self.stuck = true;
            return left;
        }
        self.place = Place::Startup;
        Ok(())
    }

    /// 起動時の cwd から離れているか。
    pub fn moved(&self) -> bool {
        !matches!(self.place, Place::Startup)
    }

    /// `getcwd`。
    pub fn path(&self) -> io::Result<Vec<u8>> {
        use std::os::unix::ffi::OsStrExt;
        if self.stuck {
            return Err(io::Error::from_raw_os_error(libc::EPERM));
        }
        match &self.place {
            #[cfg(not(target_os = "macos"))]
            Place::Held(fd) => {
                let stat = rustix::fs::fstat(fd).map_err(os_error)?;
                if stat.st_nlink == 0 {
                    return Err(io::Error::from_raw_os_error(libc::ENOENT));
                }
                std::fs::read_link(format!("/proc/self/fd/{}", fd.as_raw_fd()))
                    .map(|p| p.as_os_str().as_bytes().to_vec())
            }
            #[cfg(target_os = "macos")]
            Place::At(base) => std::fs::canonicalize(std::ffi::OsStr::from_bytes(base))
                .map(|p| p.as_os_str().as_bytes().to_vec()),
            #[cfg(target_os = "macos")]
            Place::Walk(..) => Err(io::Error::from_raw_os_error(libc::ENOTSUP)),
            _ => std::env::current_dir().map(|p| p.as_os_str().as_bytes().to_vec()),
        }
    }

    /// `stat`(`follow`)か `lstat`。
    pub fn stat(&self, name: &[u8], follow: bool) -> io::Result<EntryStat> {
        let (dir, path) = self.at(name)?;
        let flags = if follow {
            rustix::fs::AtFlags::empty()
        } else {
            rustix::fs::AtFlags::SYMLINK_NOFOLLOW
        };
        rustix::fs::statat(dir.unwrap_or(rustix::fs::CWD), &*path, flags)
            .map(|stat| entry_stat(&stat))
            .map_err(os_error)
    }

    /// 実効の uid での可否(`effective_access` と同じ)。
    pub fn access(&self, name: &[u8], mode: Access) -> bool {
        let Ok((dir, path)) = self.at(name) else {
            return false;
        };
        let Ok(path) = CString::new(&*path) else {
            return false;
        };
        let dir = dir.map_or(libc::AT_FDCWD, |fd| fd.as_raw_fd());
        // SAFETY: 開いているフォルダの fd か AT_FDCWD と、NUL で終わるパスを渡す。
        unsafe { libc::faccessat(dir, path.as_ptr(), mode.raw(), libc::AT_EACCESS) == 0 }
    }

    /// `mkdir`(umask が効く)。
    pub fn mkdir(&self, name: &[u8], mode: u32) -> io::Result<()> {
        let (dir, path) = self.at(name)?;
        rustix::fs::mkdirat(
            dir.unwrap_or(rustix::fs::CWD),
            &*path,
            rustix::fs::Mode::from_raw_mode(mode as rustix::fs::RawMode),
        )
        .map_err(os_error)
    }

    /// `chmod`(リンクを辿る)。
    pub fn chmod(&self, name: &[u8], mode: u32) -> io::Result<()> {
        let (dir, path) = self.at(name)?;
        rustix::fs::chmodat(
            dir.unwrap_or(rustix::fs::CWD),
            &*path,
            rustix::fs::Mode::from_raw_mode(mode as rustix::fs::RawMode),
            rustix::fs::AtFlags::empty(),
        )
        .map_err(os_error)
    }

    /// ログを開く(bash の `>` の `open`。`O_TRUNC` は付けない)。1 回だけ呼び、`EINTR` でもやり直さない
    /// (FIFO で読み手を待つ間の信号を、bash と同じに扱うため)。
    pub fn open_log(&self, name: &[u8], exclusive: bool) -> io::Result<OwnedFd> {
        let mut flags =
            rustix::fs::OFlags::WRONLY | rustix::fs::OFlags::CREATE | rustix::fs::OFlags::CLOEXEC;
        if exclusive {
            flags |= rustix::fs::OFlags::EXCL;
        }
        let (dir, path) = self.at(name)?;
        rustix::fs::openat(
            dir.unwrap_or(rustix::fs::CWD),
            &*path,
            flags,
            rustix::fs::Mode::from_raw_mode(0o666),
        )
        .map_err(os_error)
    }

    /// `< <パス>` の `open`。
    pub fn open_read(&self, name: &[u8]) -> io::Result<OwnedFd> {
        let (dir, path) = self.at(name)?;
        rustix::fs::openat(
            dir.unwrap_or(rustix::fs::CWD),
            &*path,
            rustix::fs::OFlags::RDONLY | rustix::fs::OFlags::CLOEXEC,
            rustix::fs::Mode::empty(),
        )
        .map_err(os_error)
    }

    /// 子の始めの cwd。スレッドの cwd を移している間と、外せなかった後は、起動させない。
    fn child_directory(&self) -> io::Result<ChildDirectory> {
        if self.stuck {
            return Err(io::Error::from_raw_os_error(libc::EPERM));
        }
        match &self.place {
            Place::Startup => Ok(ChildDirectory::Inherit),
            #[cfg(not(target_os = "macos"))]
            Place::Held(fd) => Ok(ChildDirectory::Fd(fd.as_raw_fd())),
            #[cfg(target_os = "macos")]
            Place::Thread => Err(io::Error::from_raw_os_error(libc::EPERM)),
            #[cfg(target_os = "macos")]
            Place::At(path) => Ok(ChildDirectory::Path(c_string(path)?)),
            #[cfg(target_os = "macos")]
            Place::Walk(..) => Err(io::Error::from_raw_os_error(libc::ENOTSUP)),
        }
    }
}

#[cfg(target_os = "macos")]
impl Drop for Cwd {
    fn drop(&mut self) {
        // `release` を通らない抜け方でも、スレッドの cwd を残さない。
        if matches!(self.place, Place::Thread) {
            let _ = thread_cwd::leave();
        }
    }
}

/// 今の umask を読む(ほかのスレッドが無い所で呼ぶ)。
pub fn read_umask() -> u32 {
    let old = replace_umask(0o077);
    replace_umask(old);
    old
}

/// umask を替え、前の値を返す。
pub fn replace_umask(mask: u32) -> u32 {
    #[allow(clippy::unnecessary_cast)]
    {
        // SAFETY: umask は失敗せず、メモリに触れない。
        (unsafe { libc::umask(mask as libc::mode_t) }) as u32
    }
}

/// `mkdtemp` の名前のための乱数。
pub fn random_bytes(buffer: &mut [u8]) -> io::Result<()> {
    let mut done = 0usize;
    while let Some(rest) = buffer.get_mut(done..).filter(|rest| !rest.is_empty()) {
        #[cfg(target_os = "macos")]
        {
            // SAFETY: rest の長さ(256 バイトまで)だけを書かせる。
            let length = rest.len().min(256);
            if unsafe { libc::getentropy(rest.as_mut_ptr().cast(), length) } != 0 {
                return Err(io::Error::last_os_error());
            }
            done += length;
        }
        #[cfg(not(target_os = "macos"))]
        match rustix::rand::getrandom(rest, rustix::rand::GetRandomFlags::empty()) {
            Ok(count) => done += count,
            Err(rustix::io::Errno::INTR) => continue,
            Err(error) => return Err(os_error(error)),
        }
    }
    Ok(())
}

// ---- 道具の起動 ----

/// 子の stdout の向き。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ChildOut {
    /// 親の fd 1 を受け継ぐ。
    Inherit,
    /// パイプへ向ける(コマンド置換)。
    Pipe,
}

/// 子の stderr の向き。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ChildErr {
    /// 親の fd 2 を受け継ぐ。
    Inherit,
    /// `2> /dev/null`(`O_WRONLY|O_CREAT|O_TRUNC`・0666)。
    DevNull,
}

/// 起動の指定(argv・環境はプログラムの外で作る)。
pub struct Spawn<'a> {
    /// execve に渡すパス。
    pub path: &'a [u8],
    pub argv: &'a [Vec<u8>],
    /// `名前=値` の列。
    pub env: &'a [Vec<u8>],
    pub stdout: ChildOut,
    pub stderr: ChildErr,
    /// 子の fd 0(`< <パス>`。無ければ親の fd 0 を受け継ぐ)。
    pub stdin: Option<BorrowedFd<'a>>,
    /// 子の cwd にするフォルダ(無ければプロセスの cwd)。
    pub directory: Option<&'a Cwd>,
}

/// 起動した子。
pub struct Child {
    pub pid: i32,
    /// `ChildOut::Pipe` のときの読み口。
    pub stdout: Option<OwnedFd>,
}

/// 子の終わり方。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ChildStatus {
    Exited(i32),
    /// (番号, core を残したか)。
    Signaled(i32, bool),
}

fn c_string(bytes: &[u8]) -> io::Result<CString> {
    CString::new(bytes).map_err(|_| io::Error::from_raw_os_error(libc::EINVAL))
}

/// bash の子の起動(`make_child` と `shell_execve`)。子では、起動時の信号の扱いと止め(`SIGCHLD` を除く)へ
/// 戻してから execve する。execve が失敗したら、`ENOENT` なら 127、ほかは 126 で終わる(bash の
/// `EX_NOTFOUND`・`EX_NOEXEC`)。fork の前に引数を全部 C の文字列にする(fork の後は確保しない)。
pub fn spawn(spec: &Spawn<'_>) -> io::Result<Child> {
    let directory = match spec.directory {
        Some(cwd) => cwd.child_directory()?,
        None => ChildDirectory::Inherit,
    };
    let stdin = spec.stdin.map(|fd| fd.as_raw_fd());
    let path = c_string(spec.path)?;
    let argv = spec
        .argv
        .iter()
        .map(|a| c_string(a))
        .collect::<io::Result<Vec<_>>>()?;
    let env = spec
        .env
        .iter()
        .map(|e| c_string(e))
        .collect::<io::Result<Vec<_>>>()?;
    let mut argv_ptr: Vec<*const libc::c_char> = argv.iter().map(|a| a.as_ptr()).collect();
    argv_ptr.push(std::ptr::null());
    let mut env_ptr: Vec<*const libc::c_char> = env.iter().map(|e| e.as_ptr()).collect();
    env_ptr.push(std::ptr::null());
    let dev_null = c"/dev/null";
    // 子へ渡す信号の扱いと止め(記録が無ければ今の値)。
    let mut defaults = [Disposition::Default; 32];
    for (number, slot) in defaults.iter_mut().enumerate() {
        let number = number as i32;
        if number == 0 || number == libc::SIGKILL || number == libc::SIGSTOP {
            continue;
        }
        *slot = inherited_disposition(number)
            .unwrap_or_else(|| disposition(number).unwrap_or(Disposition::Default));
        if *slot == Disposition::Handler {
            *slot = Disposition::Default;
        }
    }
    let mask = blocked_at_start() & !(1u64 << libc::SIGCHLD);
    // SAFETY: sigset_t を 0 で埋め、記録した番号を入れる。
    let child_mask = unsafe {
        let mut set: libc::sigset_t = std::mem::zeroed();
        libc::sigemptyset(&mut set);
        for number in 1..64 {
            if mask & (1 << number) != 0 {
                libc::sigaddset(&mut set, number);
            }
        }
        set
    };
    let mut pipe_fds = [-1 as libc::c_int; 2];
    if spec.stdout == ChildOut::Pipe {
        // SAFETY: 2 つの fd を受ける配列を渡す。
        if unsafe { libc::pipe(pipe_fds.as_mut_ptr()) } != 0 {
            return Err(io::Error::last_os_error());
        }
    }
    // SAFETY: このプロセスはスレッドを 1 つしか持たない。子は下の非同期信号安全な呼出しだけを行い、
    // 確保をしない(引数は fork の前に用意した)。
    let pid = unsafe { libc::fork() };
    if pid < 0 {
        let error = io::Error::last_os_error();
        if spec.stdout == ChildOut::Pipe {
            // SAFETY: 上で開いた 2 つの fd を閉じる。
            unsafe {
                libc::close(pipe_fds[0]);
                libc::close(pipe_fds[1]);
            }
        }
        return Err(error);
    }
    if pid == 0 {
        // SAFETY: fork の後の子。非同期信号安全な呼出しだけを行い、戻らない。
        unsafe {
            let entered = match &directory {
                ChildDirectory::Inherit => 0,
                #[cfg(not(target_os = "macos"))]
                ChildDirectory::Fd(fd) => libc::fchdir(*fd),
                #[cfg(target_os = "macos")]
                ChildDirectory::Path(path) => libc::chdir(path.as_ptr()),
            };
            if entered != 0 {
                libc::_exit(126);
            }
            if let Some(fd) = stdin {
                if fd == 0 {
                    libc::fcntl(0, libc::F_SETFD, 0);
                } else {
                    libc::dup2(fd, 0);
                }
            }
            if spec.stdout == ChildOut::Pipe {
                libc::close(pipe_fds[0]);
                if pipe_fds[1] != 1 {
                    libc::dup2(pipe_fds[1], 1);
                    libc::close(pipe_fds[1]);
                }
            }
            if spec.stderr == ChildErr::DevNull {
                let fd = libc::open(
                    dev_null.as_ptr(),
                    libc::O_WRONLY | libc::O_CREAT | libc::O_TRUNC,
                    0o666 as libc::c_uint,
                );
                if fd < 0 {
                    libc::_exit(1);
                }
                if fd != 2 {
                    libc::dup2(fd, 2);
                    libc::close(fd);
                }
            }
            for (number, value) in defaults.iter().enumerate() {
                let number = number as i32;
                if number == 0 || number == libc::SIGKILL || number == libc::SIGSTOP {
                    continue;
                }
                let mut action: libc::sigaction = std::mem::zeroed();
                action.sa_sigaction = value.raw();
                libc::sigemptyset(&mut action.sa_mask);
                libc::sigaction(number, &action, std::ptr::null_mut());
            }
            libc::pthread_sigmask(libc::SIG_SETMASK, &child_mask, std::ptr::null_mut());
            libc::execve(path.as_ptr(), argv_ptr.as_ptr(), env_ptr.as_ptr());
            let code = if errno_value() == libc::ENOENT {
                127
            } else {
                126
            };
            libc::_exit(code);
        }
    }
    let stdout = if spec.stdout == ChildOut::Pipe {
        // SAFETY: 書き口は子へ渡したので閉じ、読み口は所有する(上で開いた fd)。
        unsafe {
            libc::close(pipe_fds[1]);
            Some(OwnedFd::from_raw_fd(pipe_fds[0]))
        }
    } else {
        None
    };
    Ok(Child { pid, stdout })
}

#[cfg(target_os = "macos")]
fn errno_value() -> i32 {
    // SAFETY: __error はこのスレッドの errno の場所を返す。
    unsafe { *libc::__error() }
}

#[cfg(not(target_os = "macos"))]
fn errno_value() -> i32 {
    // SAFETY: __errno_location はこのスレッドの errno の場所を返す。
    unsafe { *libc::__errno_location() }
}

/// 1 回の `waitpid(pid, 0)`(`EINTR` はそのまま返す)。
pub fn wait_once(pid: i32) -> io::Result<ChildStatus> {
    let mut status: libc::c_int = 0;
    // SAFETY: 受け取り先を渡す。
    let result = unsafe { libc::waitpid(pid, &mut status, 0) };
    if result < 0 {
        return Err(io::Error::last_os_error());
    }
    if libc::WIFSIGNALED(status) {
        Ok(ChildStatus::Signaled(
            libc::WTERMSIG(status),
            libc::WCOREDUMP(status),
        ))
    } else {
        Ok(ChildStatus::Exited(libc::WEXITSTATUS(status)))
    }
}

/// 読み口を閉じる(所有を放す)。
pub fn close(fd: OwnedFd) {
    drop(fd);
}

/// 所有する fd の番号(表示用)。
pub fn raw(fd: &OwnedFd) -> RawFd {
    fd.as_raw_fd()
}

// ---- 地域設定(Mac) ----

#[cfg(target_os = "macos")]
unsafe extern "C" {
    /// libSystem の `nl_langinfo_l`(`libc` の crate に無いので宣言する)。
    fn nl_langinfo_l(item: libc::nl_item, locale: libc::locale_t) -> *mut libc::c_char;
}

/// Mac の `newlocale(LC_CTYPE_MASK, name)` と `nl_langinfo_l(CODESET)`。入っていなければ `None`。
#[cfg(target_os = "macos")]
pub fn mac_codeset(name: &[u8]) -> Option<Vec<u8>> {
    let name = CString::new(name).ok()?;
    // SAFETY: NUL で終わる名前と null の基を渡す。結果は下で解放する。
    let locale =
        unsafe { libc::newlocale(libc::LC_CTYPE_MASK, name.as_ptr(), std::ptr::null_mut()) };
    if locale.is_null() {
        return None;
    }
    // SAFETY: 有効な locale を渡す。戻り値はその locale の中の文字列で、解放の前に複製する。
    unsafe {
        let text = nl_langinfo_l(libc::CODESET, locale);
        let out = if text.is_null() {
            None
        } else {
            Some(std::ffi::CStr::from_ptr(text).to_bytes().to_vec())
        };
        libc::freelocale(locale);
        out
    }
}

#[cfg(test)]
mod tests {
    //! 信号・fd を変える検査は、このテスト実行物を子として起動し、その中だけで行う。
    use super::*;
    use std::process::Command;

    const CHILD: &str = "R4X1_PLATFORM_CHILD";

    fn in_child(name: &str) -> bool {
        if std::env::var(CHILD).as_deref() == Ok(name) {
            return true;
        }
        let binary = std::env::current_exe().expect("test binary");
        let filter = format!("implement_agent::tests::{name}");
        let output = Command::new(&binary)
            .env(CHILD, name)
            .args([
                filter.as_str(),
                "--exact",
                "--nocapture",
                "--test-threads=1",
            ])
            .output()
            .expect("run child test");
        let stdout = String::from_utf8_lossy(&output.stdout);
        assert!(
            output.status.success() && stdout.contains("CHILD-OK"),
            "{name}: {stdout}\n{}",
            String::from_utf8_lossy(&output.stderr)
        );
        false
    }

    #[test]
    fn terminating_signals_follow_bash_sig_c() {
        // bash 5.2.21 の sig.c の terminating_signals の表から、罠の 3 つ(TERM・HUP・INT)を除いた順。
        // SIGPROF は表の中で #if 0 なので入らない。SIGQUIT・SIGCHLD は表に無い。
        let mut want = vec![libc::SIGILL, libc::SIGTRAP, libc::SIGABRT];
        #[cfg(target_os = "macos")]
        want.push(libc::SIGEMT);
        want.extend([
            libc::SIGFPE,
            libc::SIGBUS,
            libc::SIGSEGV,
            libc::SIGSYS,
            libc::SIGPIPE,
            libc::SIGALRM,
            libc::SIGXCPU,
            libc::SIGXFSZ,
            libc::SIGVTALRM,
            libc::SIGUSR1,
            libc::SIGUSR2,
        ]);
        assert_eq!(TERMINATING_SIGNALS.to_vec(), want);
        for signal in [libc::SIGPROF, libc::SIGQUIT, libc::SIGCHLD] {
            assert!(!TERMINATING_SIGNALS.contains(&signal), "{signal}");
        }
        for signal in TRAP_SIGNALS {
            assert!(!TERMINATING_SIGNALS.contains(&signal), "{signal}");
        }
    }

    #[test]
    fn recorder_marks_and_clears() {
        if !in_child("recorder_marks_and_clears") {
            return;
        }
        clear_all_pending();
        for number in TRAP_SIGNALS {
            install_recorder(number).unwrap();
        }
        // SAFETY: 自分へ信号を送る(処理は記録するだけ)。
        unsafe { libc::raise(libc::SIGHUP) };
        assert_eq!(pending(), 1 << SIGHUP);
        clear_pending(SIGHUP);
        assert_eq!(pending(), 0);
        simulate_signal(SIGINT);
        assert_eq!(pending(), 1 << SIGINT);
        clear_all_pending();
        println!("CHILD-OK");
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn spawned_child_gets_start_dispositions_and_exit_codes() {
        if !in_child("spawned_child_gets_start_dispositions_and_exit_codes") {
            return;
        }
        // 起動時の状態: SIGPIPE は既定、SIGUSR1 は止めていない。記録の後に変えても、子は記録した状態で始まる。
        set_disposition(SIGPIPE, Disposition::Default).unwrap();
        remember_startup_state();
        set_disposition(SIGPIPE, Disposition::Ignore).unwrap();
        install_recorder(libc::SIGUSR2).unwrap();
        // SAFETY: この子のテスト実行物の中だけで SIGUSR1 を止める。
        unsafe {
            let mut set: libc::sigset_t = std::mem::zeroed();
            libc::sigemptyset(&mut set);
            libc::sigaddset(&mut set, libc::SIGUSR1);
            libc::pthread_sigmask(libc::SIG_BLOCK, &set, std::ptr::null_mut());
        }
        // 子が自分の状態を読む(exec は扱いと止めを保つ)。sh が子を起動する間は sh の止めが一時的に全部に
        // なるので、sh の状態を別のプロセスから読まない。
        let argv = vec![
            b"sh".to_vec(),
            b"-c".to_vec(),
            b"exec grep -E '^Sig(Ign|Blk|Cgt)' /proc/self/status".to_vec(),
        ];
        let child = spawn(&Spawn {
            path: b"/bin/sh",
            argv: &argv,
            env: &[b"PATH=/usr/bin:/bin".to_vec()],
            stdout: ChildOut::Pipe,
            stderr: ChildErr::DevNull,
            stdin: None,
            directory: None,
        })
        .unwrap();
        let mut out = Vec::new();
        let read = child.stdout.as_ref().unwrap();
        let mut buffer = [0u8; 256];
        loop {
            match read_once(read.as_fd_borrowed(), &mut buffer) {
                Ok(0) => break,
                Ok(n) => out.extend_from_slice(&buffer[..n]),
                Err(error) if error.raw_os_error() == Some(errno::EINTR) => continue,
                Err(error) => panic!("{error}"),
            }
        }
        assert_eq!(wait_once(child.pid).unwrap(), ChildStatus::Exited(0));
        let text = String::from_utf8_lossy(&out).into_owned();
        let field = |name: &str| -> u64 {
            let line = text
                .lines()
                .find(|l| l.starts_with(name))
                .unwrap_or_else(|| panic!("{name}: {text}"));
            u64::from_str_radix(line.split_whitespace().nth(1).unwrap(), 16).unwrap()
        };
        assert_eq!(field("SigIgn:") & (1 << (SIGPIPE - 1)), 0, "{text}");
        assert_eq!(field("SigBlk:") & (1 << (libc::SIGUSR1 - 1)), 0, "{text}");
        let seven = vec![b"sh".to_vec(), b"-c".to_vec(), b"exit 7".to_vec()];
        let exited = spawn(&Spawn {
            path: b"/bin/sh",
            argv: &seven,
            env: &[],
            stdout: ChildOut::Inherit,
            stderr: ChildErr::DevNull,
            stdin: None,
            directory: None,
        })
        .unwrap();
        assert_eq!(wait_once(exited.pid).unwrap(), ChildStatus::Exited(7));
        let missing = spawn(&Spawn {
            path: b"/nonexistent/tool",
            argv: &argv,
            env: &[],
            stdout: ChildOut::Inherit,
            stderr: ChildErr::DevNull,
            stdin: None,
            directory: None,
        })
        .unwrap();
        assert_eq!(wait_once(missing.pid).unwrap(), ChildStatus::Exited(127));
        println!("CHILD-OK");
    }

    #[cfg(target_os = "linux")]
    trait AsFdBorrowed {
        fn as_fd_borrowed(&self) -> BorrowedFd<'_>;
    }

    #[cfg(target_os = "linux")]
    impl AsFdBorrowed for OwnedFd {
        fn as_fd_borrowed(&self) -> BorrowedFd<'_> {
            use std::os::fd::AsFd;
            self.as_fd()
        }
    }
}
